#!/usr/bin/env python3
"""Wiggle one servo at a time so you can see which leg (and joint) each ID is.

Lay the robot flat, power the servos, then run:  python3 find_legs.py
For each ID, type the leg that moved plus h (hip: swings along the table) or
k (knee: lifts up/down), e.g. "fl h". Press Enter to wiggle it again, s to skip.
At the end it prints the map and lets the servos go loose again.
"""

import sys
import time

import serial

PORT = sys.argv[1] if len(sys.argv) > 1 else "/dev/ttyUSB0"
IDS = range(1, 9)
WIGGLE = 10  # degrees each way from where the servo is now
LEGS = ("fl", "fr", "bl", "br")


def packet(sid, cmd, params=b""):
    body = bytes((sid, len(params) + 3, cmd)) + params
    return b"\x55\x55" + body + bytes((~sum(body) & 0xFF,))


def read_angle(bus, sid):
    for _ in range(3):
        bus.reset_input_buffer()
        bus.write(packet(sid, 28))
        reply = bus.read(16)
        i = reply.find(bytes((0x55, 0x55, sid, 5, 28)))
        if i >= 0 and len(reply) >= i + 8:
            raw = int.from_bytes(reply[i + 5:i + 7], "little", signed=True)
            return (raw - 500) * 0.24
    return None


def move(bus, sid, angle, ms):
    angle = max(-118, min(118, angle))
    raw = round(500 + angle / 0.24)
    bus.write(packet(sid, 1, raw.to_bytes(2, "little") + ms.to_bytes(2, "little")))


def wiggle(bus, sid, start):
    for _ in range(2):
        for offset in (WIGGLE, 0, -WIGGLE, 0):
            move(bus, sid, start + offset, 250)
            time.sleep(0.3)


def main():
    found = {}
    with serial.Serial(PORT, 115200, timeout=0.05) as bus:
        for sid in IDS:
            start = read_angle(bus, sid)
            if start is None:
                print(f"ID {sid}: no answer (check wiring and battery)")
                continue
            while True:
                print(f"\nWiggling ID {sid} (now at {start:+.1f}°)...")
                wiggle(bus, sid, start)
                answer = input("Which leg and joint? (e.g. fl h, Enter = again, s = skip): ").lower().split()
                if not answer:
                    continue
                if answer[0] == "s":
                    break
                if answer[0] in LEGS:
                    joint = {"h": "hip", "k": "knee"}.get(answer[1] if len(answer) > 1 else "", "?")
                    found[sid] = (answer[0], joint)
                    break
                print("Type fl, fr, bl or br, then h or k.")
        for sid in IDS:  # let all servos go loose again
            bus.write(packet(sid, 31, b"\x00"))

    print("\nServo map:")
    for leg in LEGS:
        parts = [f"{joint} = ID {sid}" for sid, (l, joint) in sorted(found.items()) if l == leg]
        print(f"  {leg.upper()}: {', '.join(parts) or 'not found'}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")

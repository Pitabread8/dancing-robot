"""
Walking for a 4-leg SPIDER robot (legs spread in an X), 8 Hiwonder HTD-35H bus servos.

Each leg:
  hip  = swings the whole leg sideways (like a clock hand, seen from above)
  knee = lifts / lowers the outer half of the leg

    lying flat (servos at 0):      standing (knees pressed down):

    body ==== thigh ==== shin      body ==== thigh ===o
                                                       \\  shin
                                                        \\
                                                         * foot

To stand, every knee presses its foot down, lifting the body off the table.
To walk, a pair of legs lifts its feet, swings forward and puts them down,
while the other pair (feet on the ground) swings backward and pushes the body forward.

Run:  python3 spider_walk.py setzero   (robot lying flat: record the current pose as 0)
      python3 spider_walk.py check     (checks every joint moves the right way)
      python3 spider_walk.py stand     (stand up and stay)
      python3 spider_walk.py lie       (lie down flat)
      python3 spider_walk.py squat     (lie <-> stand, over and over)
      python3 spider_walk.py walk      (forward)     back / left / right also work
Ctrl+C stops any of them; the robot lies down gently before exiting.

The servo 0 position should be the "lying flat" pose in the photo: legs straight out in an X.
"""

import math
import sys
import time

# ======================= CONFIG =======================

PORT = "/dev/ttyUSB0"   # "/dev/serial0" if wired to the Pi's TX/RX pins
BAUD = 115200

# Tested servo IDs. hip_dir / knee_dir: flip to -1 if `check` says that joint goes the wrong way.
LEGS = {
    "FL": {"hip": 1, "knee": 2, "hip_dir": 1,  "knee_dir": 1},
    "FR": {"hip": 3, "knee": 4, "hip_dir": -1, "knee_dir": -1},
    "BL": {"hip": 7, "knee": 8, "hip_dir": 1,  "knee_dir": 1},
    "BR": {"hip": 5, "knee": 6, "hip_dir": -1, "knee_dir": -1},
}

# Servo positions (degrees) for the "zero" pose: legs slightly tilted down, which walks best.
# These are the tested values. `python3 spider_walk.py setzero` records new ones into
# flat_zero.json, which then takes priority over these.
TRIM = {
    1: -0.5,   # FL hip
    2: 86.9,   # FL knee
    3: -0.2,   # FR hip
    4: -49.9,  # FR knee
    5: -1.0,   # BR hip
    6: -48.0,  # BR knee
    7: -1.2,   # BL hip
    8: 48.2,   # BL knee
}

STAND_KNEE = 50.0   # degrees each knee presses down to stand. More = taller (and harder on the servos).
LIFT = 25.0         # degrees a knee raises its foot during a step
SWING = 20.0        # degrees each hip swings forward/back per step
CYCLE_TIME = 1.0    # seconds per full step cycle (smaller = faster)
STAND_TIME = 2.0    # seconds to stand up or lie down
RATE = 50           # servo updates per second

LOW_VOLTAGE_FRACTION = 0.85   # stop if voltage drops below 85% of what it was at startup
CHECK_EVERY = 3.0             # seconds between voltage/connection checks while moving
SERVO_LIMIT = 118             # never command a servo past this (its end stop is ~120)

# ======================================================

ALL_IDS = sorted(sid for l in LEGS.values() for sid in (l["hip"], l["knee"]))
ser = None


class RobotError(Exception):
    pass


# ---------------- Servo bus ----------------

def send(sid, cmd, params=()):
    length = len(params) + 3
    checksum = (~(sid + length + cmd + sum(params))) & 0xFF
    try:
        ser.write(bytes([0x55, 0x55, sid, length, cmd, *params, checksum]))
    except OSError as e:
        raise RobotError(f"Lost connection to the BusLinker: {e}") from e


def parse_reply(data, sid, cmd, n_params):
    want_len = n_params + 3
    i = 0
    while i + 5 <= len(data):
        if data[i] == 0x55 and data[i + 1] == 0x55:
            rid, length, c = data[i + 2], data[i + 3], data[i + 4]
            end = i + 2 + length
            if end < len(data) and rid == sid and c == cmd and length == want_len:
                params = data[i + 5:end]
                if (~(rid + length + c + sum(params))) & 0xFF == data[end]:
                    return params
        i += 1
    return None


def query(sid, cmd, n_params):
    for _ in range(3):
        try:
            ser.reset_input_buffer()
            send(sid, cmd)
            p = parse_reply(ser.read(64), sid, cmd, n_params)
        except OSError as e:
            raise RobotError(f"Lost connection to the BusLinker: {e}") from e
        if p is not None:
            return p
        time.sleep(0.02)
    return None


def read_voltage(sid):
    p = query(sid, 27, 2)
    return None if p is None else (p[0] | (p[1] << 8)) / 1000


ZERO_FILE = None   # set in setup_zeros


def setup_zeros(mode):
    """Use the robot's flat pose as 0 for every servo.
    Recorded from the current positions the first time (or with `setzero`), then reused,
    so starting the script while the robot is standing doesn't record the wrong pose."""
    import json
    import os
    global ZERO_FILE
    ZERO_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "flat_zero.json")

    if mode != "setzero" and os.path.exists(ZERO_FILE):
        try:
            with open(ZERO_FILE) as f:
                TRIM.update({int(k): float(v) for k, v in json.load(f).items()})
            print("Using saved flat pose as 0 (run 'setzero' while lying flat to re-record).")
            return
        except (ValueError, OSError) as e:
            print(f"Couldn't read {ZERO_FILE} ({e}), using the values built into this file.")
            return

    if mode != "setzero":
        print("Using the zero pose built into this file (run 'setzero' to record a new one).")
        return

    zeros = {}
    for sid in ALL_IDS:
        p = query(sid, 28, 2)
        if p is None:
            raise RobotError(f"Servo {sid} didn't answer, can't record the flat pose.")
        raw = p[0] | (p[1] << 8)
        zeros[sid] = round(((raw - 65536 if raw > 32767 else raw) - 500) * 0.24, 1)
    with open(ZERO_FILE, "w") as f:
        json.dump({str(k): v for k, v in zeros.items()}, f, indent=2)
    TRIM.update(zeros)
    print("Recorded the current pose as flat (0): "
          + ", ".join(f"ID {k} {v:+.1f}" for k, v in zeros.items()))
    far = [sid for sid, v in zeros.items() if abs(v) > 70]
    if far:
        print(f"Warning: servo(s) {far} are far from center, so they have less room to move one way.")


def check_connected():
    missing = [sid for sid in ALL_IDS if query(sid, 28, 2) is None]
    if missing:
        raise RobotError(f"Servo(s) not responding: {missing}. Check cables and power.")


# ---------------- Poses ----------------

def leg_targets(leg, swing, knee):
    """swing: degrees forward (+) / back (-) for this leg.  knee: degrees pressed down (+)."""
    l = LEGS[leg]
    return {
        l["hip"]: l["hip_dir"] * swing,
        l["knee"]: l["knee_dir"] * knee,
    }


def send_targets(targets, ms):
    for sid, deg in targets.items():
        total = max(-SERVO_LIMIT, min(SERVO_LIMIT, deg + TRIM.get(sid, 0)))
        pos = int(round(500 + total / 0.24))
        send(sid, 1, (pos & 0xFF, pos >> 8, ms & 0xFF, ms >> 8))


def all_legs(swing, knee):
    t = {}
    for leg in LEGS:
        t.update(leg_targets(leg, swing, knee))
    return t


def move_slowly(targets):
    """The servos glide there by themselves from wherever they are now."""
    send_targets(targets, int(STAND_TIME * 1000))
    time.sleep(STAND_TIME + 0.2)


def stand_up():
    move_slowly(all_legs(0, STAND_KNEE))


def lie_down():
    move_slowly(all_legs(0, 0))


# ---------------- Gait ----------------

# Diagonal pairs move together (trot).
PHASE = {"FL": 0.0, "BR": 0.0, "FR": 0.5, "BL": 0.5}

# Which way each leg's stance pushes, per command.
#   forward: everyone pushes back.  left turn: left legs push forward, right legs push back.
MOVES = {
    "walk":  {"FL": 1, "FR": 1, "BL": 1, "BR": 1},
    "back":  {"FL": -1, "FR": -1, "BL": -1, "BR": -1},
    "left":  {"FL": -1, "BL": -1, "FR": 1, "BR": 1},
    "right": {"FL": 1, "BL": 1, "FR": -1, "BR": -1},
}


def gait_frame(t, move):
    targets = {}
    for leg in LEGS:
        p = ((t / CYCLE_TIME) + PHASE[leg]) % 1.0
        m = MOVES[move][leg]
        if p < 0.5:   # foot on the ground, sweeping back (pushes the body)
            u = p / 0.5
            swing = m * SWING / 2 * (1 - 2 * u)
            knee = STAND_KNEE
        else:         # foot in the air, swinging forward
            u = (p - 0.5) / 0.5
            swing = m * SWING / 2 * (-1 + 2 * u)
            knee = STAND_KNEE - LIFT * math.sin(math.pi * u)
        targets.update(leg_targets(leg, swing, knee))
    return targets


def squat_frame(t):
    period = STAND_TIME * 2
    return all_legs(0, STAND_KNEE * (1 - math.cos(2 * math.pi * t / period)) / 2)


# ---------------- Loop + safety ----------------

start_voltage = None


def health_check():
    v = read_voltage(LEGS["FL"]["hip"])
    if v is None:
        check_connected()   # raises with the list of missing servos
        return
    if start_voltage and v < start_voltage * LOW_VOLTAGE_FRACTION:
        raise RobotError(f"Voltage dropped to {v:.2f} V (started at {start_voltage:.2f} V). "
                         f"Battery is low or overloaded.")


def run_loop(frame_fn, seconds=None):
    dt = 1.0 / RATE
    ms = int(dt * 1000 * 1.5)
    start = time.monotonic()
    next_t, next_check = start, start + CHECK_EVERY
    while seconds is None or time.monotonic() - start < seconds:
        now = time.monotonic()
        send_targets(frame_fn(now - start), ms)
        if now >= next_check:
            health_check()
            next_check = now + CHECK_EVERY
        next_t += dt
        time.sleep(max(0, next_t - time.monotonic()))


# ---------------- Direction check ----------------

def ask(q):
    while True:
        a = input(q + " [y/n]: ").strip().lower()
        if a in ("y", "n"):
            return a == "y"


def check():
    print("Direction check. Prop the robot up so the legs hang free.")
    input("Press Enter to put all legs in the flat (zero) pose...")
    send_targets(all_legs(0, 0), 1000)
    time.sleep(1.2)
    flips = []
    for leg in LEGS:
        l = LEGS[leg]
        print(f"\n--- {leg} leg ---")
        send_targets(leg_targets(leg, 20, 0), 800)
        time.sleep(1.0)
        if not ask(f"Did the {leg} leg swing TOWARD THE FRONT of the robot?"):
            flips.append(f'{leg} hip_dir -> {-l["hip_dir"]}')
        send_targets(leg_targets(leg, 0, 30), 800)
        time.sleep(1.0)
        if not ask(f"Did the {leg} foot move DOWN (toward the table)?"):
            flips.append(f'{leg} knee_dir -> {-l["knee_dir"]}')
        send_targets(leg_targets(leg, 0, 0), 800)
        time.sleep(1.0)

    print("\n========== Result ==========")
    if flips:
        print("Change these in LEGS near the top of spider_walk.py:")
        for f in flips:
            print("  " + f)
        print("Then run check again.")
    else:
        print("All joints move the right way. Try:  python3 spider_walk.py stand")


# ---------------- Sim ----------------

def simulate():
    lo, hi = {}, {}
    frames = [gait_frame(i / 50 * CYCLE_TIME, m) for i in range(50) for m in MOVES]
    frames += [squat_frame(i / 50 * STAND_TIME * 2) for i in range(50)]
    for f in frames:
        for sid, a in f.items():
            a += TRIM.get(sid, 0)
            lo[sid], hi[sid] = min(lo.get(sid, a), a), max(hi.get(sid, a), a)
    print("Servo positions used (limit -120 to +120):")
    for sid in sorted(lo):
        warn = "  !! OUT OF RANGE" if lo[sid] < -SERVO_LIMIT or hi[sid] > SERVO_LIMIT else ""
        print(f"  ID {sid}: {lo[sid]:+6.1f} to {hi[sid]:+6.1f}{warn}")


# ---------------- Main ----------------

def main():
    global ser, start_voltage
    mode = sys.argv[1] if len(sys.argv) > 1 else "walk"
    if mode == "sim":
        simulate()
        return
    if mode not in ("check", "stand", "lie", "squat", "setzero") and mode not in MOVES:
        print(__doc__)
        return

    import serial
    try:
        ser = serial.Serial(PORT, BAUD, timeout=0.05)
    except serial.SerialException as e:
        print(f"Can't open {PORT}: {e}")
        sys.exit(1)

    standing = False
    try:
        check_connected()
        setup_zeros(mode)
        if mode == "setzero":
            return
        start_voltage = read_voltage(LEGS["FL"]["hip"])
        if start_voltage:
            print(f"Servo voltage: {start_voltage:.2f} V")

        if mode == "check":
            check()
            return
        if mode == "lie":
            lie_down()
            return

        print("Standing up...")
        stand_up()
        standing = True
        if mode == "stand":
            print("Standing. Run 'python3 spider_walk.py lie' to lie down.")
            standing = False   # leave it standing
            return
        if mode == "squat":
            print("Squatting. Ctrl+C to stop.")
            run_loop(squat_frame)
        else:
            print(f"Moving: {mode}. Ctrl+C to stop.")
            run_loop(lambda t: gait_frame(t, mode))
    except KeyboardInterrupt:
        print("\nStopping.")
    except RobotError as e:
        print(f"\nERROR: {e}")
    finally:
        if standing:
            try:
                print("Lying down...")
                lie_down()
            except Exception:
                pass
        ser.close()


if __name__ == "__main__":
    main()

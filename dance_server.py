"""
Make the 4-leg spider robot dance to steps from Dance Dance Convolution (DDC).

  1. Start DDC (any machine):   docker run -p 8080:80 chrisdonahue/ddc:latest
                                 (on an Apple Silicon Mac add --platform linux/amd64)
  2. Start this server:          python3 dance_server.py            (on the robot's computer)
                                 python3 dance_server.py --no-robot (try the dashboard without the robot)
  3. Open http://<this computer>:8000, upload a song, press Dance.

DDC gives 4 arrow columns. Each arrow is one leg (left half of the pad = left legs):
    Left -> FL    Down -> BL    Up -> FR    Right -> BR
Busy parts of the song get spins, the rest stomps (see the CONFIG section).
Every move lands exactly on its note. If the robot is ahead of / behind the music,
use the "Robot delay" slider on the dashboard.

Before and after every dance the robot lies flat and stands up / lies down exactly like
spider_walk.py (same servo setup, same zero pose, same safety checks).
Set DDC_URL if DDC runs elsewhere:  DDC_URL=http://192.168.1.20:8080 python3 dance_server.py
"""

import bisect
import hashlib
import importlib.util
import io
import json
import math
import os
import re
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# ======================= CONFIG =======================

DDC_URL = os.environ.get("DDC_URL", "http://127.0.0.1:8080")
PORT = 8000

STEP_LEG = ["FL", "BL", "FR", "BR"]   # DDC columns: Left, Down, Up, Right

# The song is cut into phrases. Each phrase gets ONE kind of move, picked by how busy it is:
#   most phrases       -> "stomp": the arrow's leg lifts and stomps
#   busiest third      -> "spin":  turning steps on a steady beat (alternates left / right)
# Every move LANDS exactly on its note, and the body dips on each note, so it reads as rhythm.
PHRASE_BEATS = 16    # beats per phrase
STOMP_TIME = 0.35    # seconds a stomp takes before landing on its note
STOMP_LIFT = 35.0    # knee degrees a stomping leg lifts
KICK = 15.0          # hip degrees the leg kicks / waves
SPIN_TIME = 0.6
SPIN_SWING = 20.0    # hip degrees per half turn-step
SNAP = 0.12          # spin steps follow a steady beat, but lock onto a note this close (seconds)
DIP = 8.0            # knee degrees the body dips on each note
DIP_TIME = 0.15
LATENCY = 0.08       # seconds the servos lag behind (fine-tune sync with the dashboard slider)
LEAD = 0.5           # seconds between "robot ready" and the music starting

# ======================================================

HERE = os.path.dirname(os.path.abspath(__file__))
NO_ROBOT = "--no-robot" in sys.argv
DIAGONAL = {"FL": "BR", "BR": "FL", "FR": "BL", "BL": "FR"}


def load_spider_walk():
    for name in ("spider_walk.py", "spider_walk (1).py"):
        path = os.path.join(HERE, name)
        if os.path.exists(path):
            spec = importlib.util.spec_from_file_location("spider_walk", path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
    sys.exit("Put spider_walk.py in the same folder as this file.")


sw = load_spider_walk()


# ---------------- DDC ----------------

def ddc_chart(audio, filename, difficulty):
    """Send a song to DDC and return the .sm chart text (cached in charts/)."""
    os.makedirs(os.path.join(HERE, "charts"), exist_ok=True)
    cache = os.path.join(HERE, "charts", f"{hashlib.sha1(audio).hexdigest()[:12]}-{difficulty}.sm")
    if os.path.exists(cache):
        with open(cache, encoding="utf-8") as f:
            return f.read()

    stem, ext = os.path.splitext(filename)
    safe_name = "song" + re.sub(r"[^A-Za-z0-9.]", "", ext or ".mp3")
    b = uuid.uuid4().hex
    fields = {"diff_coarse": difficulty, "song_title": stem[:200], "song_artist": ""}
    body = b"".join(
        f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
        for k, v in fields.items())
    body += (f'--{b}\r\nContent-Disposition: form-data; name="audio_file"; filename="{safe_name}"\r\n'
             f"Content-Type: application/octet-stream\r\n\r\n").encode() + audio + f"\r\n--{b}--\r\n".encode()
    req = urllib.request.Request(DDC_URL.rstrip("/") + "/choreograph", data=body,
                                 headers={"Content-Type": f"multipart/form-data; boundary={b}"})
    try:
        with urllib.request.urlopen(req, timeout=900) as r:
            data = r.read()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"DDC said: {e.read().decode(errors='replace')[:200]}")
    except urllib.error.URLError as e:
        raise RuntimeError(f"Can't reach DDC at {DDC_URL} ({e.reason}). Is the docker container running?")

    with zipfile.ZipFile(io.BytesIO(data)) as z:
        text = z.read(next(n for n in z.namelist() if n.endswith(".sm"))).decode("utf-8", "replace")
    with open(cache, "w", encoding="utf-8") as f:
        f.write(text)
    return text


def parse_sm(text):
    """Return (bpm, [(seconds, [columns]), ...]) from the first dance-single chart."""
    def tag(name, default):
        m = re.search(rf"#{name}:([^;]*);", text)
        return m.group(1).strip() if m and m.group(1).strip() else default

    offset = float(tag("OFFSET", "0"))
    bpms = sorted((float(beat), float(bpm)) for beat, bpm in
                  (p.split("=") for p in tag("BPMS", "0=120").split(",") if "=" in p))

    def seconds(beat):
        t, (b0, bpm) = 0.0, bpms[0]
        for b1, bpm1 in bpms[1:]:
            if beat <= b1:
                break
            t, b0, bpm = t + (b1 - b0) * 60 / bpm, b1, bpm1
        return t + (beat - b0) * 60 / bpm - offset

    notes = next((f[5] for f in (m.group(1).split(":") for m in re.finditer(r"#NOTES:([^;]*);", text))
                  if len(f) >= 6 and f[0].strip() == "dance-single"), "")
    steps = []
    for i, measure in enumerate(notes.split(",")):
        rows = [r.strip() for r in measure.splitlines() if r.strip() and not r.strip().startswith("//")]
        for j, row in enumerate(rows):
            cols = [c for c, ch in enumerate(row[:4]) if ch in "124"]   # tap, hold start, roll start
            t = seconds(4 * i + 4 * j / len(rows))
            if cols and t >= 0:
                steps.append((t, cols))
    return bpms[0][1], steps


def plan_moves(steps, bpm):
    """Pick one move per note. The robot does one move at a time; notes that arrive
    while it is still busy are skipped (that's what keeps it from looking like a spasm)."""
    if not steps:
        return []
    phrase_len = PHRASE_BEATS * 60 / bpm
    count = {}
    for t, _ in steps:
        count[int(t // phrase_len)] = count.get(int(t // phrase_len), 0) + 1

    # Rank phrases by how many notes they have: the busiest third spin.
    ranked = sorted(count, key=lambda i: count[i])
    kind_of = {i: "spin" if r >= 2 * len(ranked) / 3 else "stomp" for r, i in enumerate(ranked)}
    # Stomps go on the notes. Spins go on a steady beat so they look deliberate.
    times = [t for t, _ in steps]
    beat = beat_length(times)
    every = beat * math.ceil((SPIN_TIME + DIP_TIME) / beat)   # 1, 2, ... beats per spin step
    candidates = [(t, kind_of[int(t // phrase_len)], cols, None) for t, cols in steps
                  if kind_of[int(t // phrase_len)] != "spin"]
    left = True
    for i in sorted(kind_of):
        if kind_of[i] == "spin":
            first = next(t for t in times if int(t // phrase_len) == i)
            direction, left = ("left" if left else "right"), not left
            candidates += [(t, "spin", None, direction)
                           for t in pulse_times(times, first, (i + 1) * phrase_len, every)]
    candidates.sort(key=lambda c: c[0])

    pre = {"stomp": STOMP_TIME, "spin": SPIN_TIME}
    moves, busy_until = [], 0.0
    for t, kind, cols, direction in candidates:
        if t - pre[kind] < busy_until:
            continue
        if kind == "spin":
            legs = list(sw.LEGS)
        else:
            legs = [STEP_LEG[cols[0]]]
            if any(STEP_LEG[c] == DIAGONAL[legs[0]] for c in cols[1:]):
                legs.append(DIAGONAL[legs[0]])           # jump: diagonal pair stomps together
        moves.append({"t": round(t, 3), "kind": kind, "legs": legs, "pre": pre[kind], "dir": direction})
        busy_until = t + DIP_TIME
    return moves


def beat_length(times):
    """Rough beat length of the song (0.4-0.8 s), from the most typical gap between notes."""
    gaps = []
    for a, b in zip(times, times[1:]):
        g = b - a
        if g < 0.2:
            continue
        while g >= 0.8:
            g /= 2
        while g < 0.4:
            g *= 2
        gaps.append(g)
    return sorted(gaps)[len(gaps) // 2] if gaps else 0.5


def pulse_times(times, start, end, every):
    """Steady pulse from start to end. Each pulse snaps onto a nearby note and
    the next one is counted from there, so it stays locked to the music."""
    out, t = [], start
    while t < end:
        i = bisect.bisect_left(times, t)
        near = min(times[max(0, i - 1):i + 1], key=lambda n: abs(n - t), default=None)
        if near is not None and abs(near - t) <= SNAP:
            t = near
        out.append(t)
        t += every
    return out


# ---------------- Robot ----------------

state = {"busy": False, "msg": "Idle" + (" (no robot mode)" if NO_ROBOT else "")}
stop = threading.Event()


def say(msg):
    state["msg"] = msg
    print("Robot:", msg, flush=True)


class Stopped(Exception):
    pass


class FakeSerial:
    def write(self, data): pass
    def read(self, n): return b""
    def reset_input_buffer(self): pass
    def close(self): pass


def ease(u):
    return (1 - math.cos(math.pi * u)) / 2


def apply_move(m, p, swing, knee):
    """Change swing/knee for move m, p = 0..1 from its start until it lands on its note."""
    if m["kind"] == "stomp":
        for leg in m["legs"]:
            knee[leg] -= STOMP_LIFT * math.sin(math.pi * p)
            swing[leg] = KICK * math.sin(math.pi * p)
    else:   # spin: one diagonal pair steps, then the other; all hips end back at 0
        first, second = ("FL", "BR"), ("FR", "BL")
        u = p * 2 if p < 0.5 else p * 2 - 1
        reach = ease(u) if p < 0.5 else 1 - ease(u)
        for leg in sw.LEGS:
            side = 1 if leg in first else -1
            swing[leg] = sw.MOVES[m["dir"]][leg] * SPIN_SWING * reach * side
        for leg in (first if p < 0.5 else second):
            knee[leg] -= sw.LIFT * math.sin(math.pi * u)


def dance_frame(moves, delay):
    """delay: seconds to hold the robot back (from the dashboard's sync slider)."""
    starts = [m["t"] - m["pre"] for m in moves]

    def frame(t):
        if stop.is_set():
            raise Stopped
        t += LATENCY - delay
        swing = {leg: 0.0 for leg in sw.LEGS}
        knee = {leg: sw.STAND_KNEE for leg in sw.LEGS}
        i = bisect.bisect_right(starts, t) - 1
        if i >= 0:
            m = moves[i]
            if t < m["t"]:
                apply_move(m, (t - starts[i]) / m["pre"], swing, knee)
            elif t < m["t"] + DIP_TIME:          # landed on the note: quick body dip
                for leg in knee:
                    knee[leg] -= DIP * math.sin(math.pi * (t - m["t"]) / DIP_TIME)
        targets = {}
        for leg in sw.LEGS:
            targets.update(sw.leg_targets(leg, swing[leg], knee[leg]))
        return targets
    return frame


def dance(moves, delay, ready):
    standing, msg = False, "Done. Robot is lying flat."
    try:
        if NO_ROBOT:
            sw.ser = FakeSerial()
            sw.health_check = lambda: None
        else:
            import serial
            sw.ser = serial.Serial(sw.PORT, sw.BAUD, timeout=0.05)
            sw.check_connected()
            sw.setup_zeros("dance")
            sw.start_voltage = sw.read_voltage(sw.LEGS["FL"]["hip"])
        say("Resetting to the flat pose...")
        sw.lie_down()
        say("Standing up...")
        standing = True
        sw.stand_up()
        if stop.is_set():
            raise Stopped
        ready["t0"] = time.monotonic() + LEAD
        ready["event"].set()
        say("Dancing!")
        time.sleep(LEAD)
        sw.run_loop(dance_frame(moves, delay), seconds=moves[-1]["t"] + DIP_TIME + max(0, delay) + 0.5)
    except Stopped:
        msg = "Stopped. Robot is lying flat."
    except Exception as e:
        msg = f"Error: {e}"
    finally:
        if standing:
            say("Lying down...")
            try:
                sw.lie_down()
            except Exception:
                pass
        if sw.ser:
            sw.ser.close()
            sw.ser = None
        say(msg)
        state["busy"] = False
        ready["event"].set()


# ---------------- Web server ----------------

class Handler(BaseHTTPRequestHandler):
    def reply(self, code, obj=None, body=None, ctype="application/json"):
        body = body if body is not None else json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/":
            with open(os.path.join(HERE, "dashboard.html"), "rb") as f:
                self.reply(200, body=f.read(), ctype="text/html; charset=utf-8")
        elif self.path == "/status":
            self.reply(200, state)
        else:
            self.reply(404, {"error": "not found"})

    def do_POST(self):
        data = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        try:
            if self.path == "/chart":
                diff = self.headers.get("X-Difficulty", "Easy")
                name = urllib.parse.unquote(self.headers.get("X-Filename", "song.mp3"))
                bpm, steps = parse_sm(ddc_chart(data, name, diff))
                moves = plan_moves(steps, bpm)
                kinds = {k: sum(m["kind"] == k for m in moves) for k in ("stomp", "spin")}
                print(f"{name} ({diff}): {len(steps)} notes -> {kinds}")
                self.reply(200, {"notes": len(steps), "kinds": kinds, "moves": moves, "dip": DIP_TIME})
            elif self.path == "/dance":
                req = json.loads(data)
                moves, delay = req["moves"], float(req.get("delay", 0))
                if state["busy"]:
                    return self.reply(409, {"error": "The robot is already dancing."})
                if not moves:
                    return self.reply(400, {"error": "No steps to dance."})
                stop.clear()
                state["busy"] = True
                ready = {"event": threading.Event()}
                threading.Thread(target=dance, args=(moves, delay, ready), daemon=True).start()
                ready["event"].wait(30)
                if "t0" not in ready:
                    return self.reply(500, {"error": state["msg"]})
                self.reply(200, {"lead": max(0.0, ready["t0"] - time.monotonic())})
            elif self.path == "/stop":
                stop.set()
                self.reply(200, {"ok": True})
            else:
                self.reply(404, {"error": "not found"})
        except Exception as e:
            self.reply(500, {"error": str(e)})

    def log_message(self, *args):
        pass


class DualStackServer(ThreadingHTTPServer):
    """Accepts both IPv4 and IPv6 (some phone hotspots only give out IPv6 addresses)."""
    address_family = socket.AF_INET6

    def server_bind(self):
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()


def lan_address(family, probe):
    """This computer's address on the local network (no data is actually sent)."""
    s = socket.socket(family, socket.SOCK_DGRAM)
    try:
        s.connect((probe, 1))
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


def main():
    try:
        server = DualStackServer(("::", PORT), Handler)
    except OSError:
        server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    v4 = lan_address(socket.AF_INET, "10.255.255.255")
    v6 = lan_address(socket.AF_INET6, "2001:db8::1")
    print("Open the dashboard from another computer at one of:")
    if v4:
        print(f"    http://{v4}:{PORT}")
    if v6:
        print(f"    http://[{v6}]:{PORT}")
    print(f"    http://{socket.gethostname()}.local:{PORT}")
    print(f"DDC at {DDC_URL}" + ("  (NO ROBOT mode)" if NO_ROBOT else ""))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        stop.set()
        print("\nStopping...")
        for _ in range(100):   # let the robot lie down before exiting
            if not state["busy"]:
                break
            time.sleep(0.1)


if __name__ == "__main__":
    main()

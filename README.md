## 1. Calibration

### a. Servo Mapping

1. Lay the robot flat.
3. Run `python3 find_legs.py`. It moves servos 1 to 8 one at a time. After each one, type the leg that moved and whether it was the hip or the knee:
   - **h (hip):** the leg swings sideways along the table
   - **k (knee):** the lower leg lifts up and down

   For example, type `fl h` for the front-left hip, or `br k` for the back-right knee. At the end it prints the map, for example `FL: hip = ID 1, knee = ID 2`.
4. Open `spider_walk.py` and find the `LEGS` table near the top:
   ```
   LEGS = {
       "FL": {"hip": 1, "knee": 2, "hip_dir": 1,  "knee_dir": 1},
       ...
   ```
   Change the `hip` and `knee` numbers to match the map. Leave `hip_dir` and `knee_dir` alone for now.

### b. Joint Turn Direction

1. Prop the robot up on a box so its legs hang free.
2. Run `python3 spider_walk.py check`. It moves each leg and asks whether it swung toward the front and whether the foot moved down. Answer `y` or `n`.
3. If anything was the wrong way, it prints which lines to change, for example `FR knee_dir -> -1`. Make those changes in `LEGS`, then run `check` again until it says everything moves the right way.

### c. Zeroing

1. Lay the robot flat.
3. Run `python3 spider_walk.py setzero`. This saves a file called `flat_zero.json`.
4. Test standing up and lying down:
   ```
   python3 spider_walk.py stand
   python3 spider_walk.py lie
   ```
   - **Too low, or the servos strain:** change `STAND_KNEE` near the top of `spider_walk.py`, which is how far the knees press down to stand (default 50). Raise it to stand taller, or lower it if the servos struggle.
   - **Stands crooked:** lay it flat and run `setzero` again, getting all four legs as even as you can.

## 2. Docker

1. Open Docker Desktop and wait until it says it's running.
2. In the Mac terminal, run `docker run -p 8080:80 --platform linux/amd64 chrisdonahue/ddc:latest`
4. Find the laptop's IP address via `ipconfig getifaddr en0`. It will look like `192.168.1.20`.

## 3. Tailscale?

Run this on the Pi with the laptop's IP: `ping 192.168.1.20`. If it doesn't work, use Tailscale.
1. Install it on the laptop and sign in.
2. On the Pi, run:
   ```
   curl -fsSL https://tailscale.com/install.sh | sh
   sudo tailscale up
   ```
   Open the link it prints and sign in with the same account.
3. Run `tailscale status` on the Pi. It lists each device with a `100.x.x.x` address. Use those addresses wherever this guide asks for an IP.

## 4. Run!

1. Use the laptop's IP from step 4, or its `100.x.x.x` Tailscale address:
```
DDC_URL=http://192.168.1.20:8080 python3 dance_server.py
```
- It prints the addresses where the dashboard can be opened, for example `http://192.168.1.42:8000`.
- To try the dashboard without the robot moving, add `--no-robot` to the end of the command.
2. On the laptop, open the address the Pi printed, for example `http://192.168.1.42:8000`. Keep the `http://` and `:8000`.
3. Choose a song file (.mp3) and set the difficulty to **Medium**.
4. As soon as the steps are ready, make the robot dance!

Robot delay slider:
- **Robot moves before the beat:** slide it right.
- **Robot moves after the beat:** slide it left.
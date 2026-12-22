# FPV RC Car: drive a real RC car from a sim-racing rig

Drive a physical RC car with a racing wheel, pedals and paddle shifters, watching live
first-person video from a phone mounted in the car, with a dashboard over the picture.
Select reverse and the view flips to the phone's rear-facing camera.

![Architecture](docs/architecture.svg)

## Every day

1. Turn on the wheel and the car.
2. Double-click **RC Car** on the desktop.
3. On the phone in the car: scan the code on the screen, tap **Start streaming**. (After the
   first time it starts by itself when you open the page.)

Right paddle = gear up, left paddle = gear down, both = neutral. Close the window to stop.

The start screen shows what's connected and what to do about anything that isn't.

## Settings

![Settings](docs/settings.png)

Click **Settings** (or press Esc). Everything applies immediately and is remembered.

| Tab | What's there |
|---|---|
| Driving | Beginner / Normal / Sport, top speed, reverse speed, pedal feel, steering sensitivity, brakes, gearbox |
| Controls | Live view of your wheel, change any button or pedal, straight-line trim, guided setup for a new wheel |
| Video | Quality, frame rate, lens, zoom, headlights (phone flash), rotate, mirror, brightness |
| Display and sound | Dashboard size and colour, engine sound, connection alarm, start in fullscreen |
| Connection | What's connected, **Find the problem**, restart, drive logs, phone certificate |

**A different wheel?** A Fanatec ClubSport V2.5 and a Logitech G29 (with shifter) work as they
are. Anything else starts the guided setup by itself: "pull the right paddle", "press the gas".

Keys: `Esc` settings, `F` fullscreen, `H` dashboard, `R` rotate, `M` mirror.

## When something doesn't work

1. Read the start screen: it says what to do.
2. Settings > Connection > **Find the problem**.
3. Double-click the RC Car icon again: that restarts everything.
4. Icon broken (e.g. after a Python update)? Run `RC Car.cmd` in this folder; it repairs itself.
5. [docs/troubleshooting.md](docs/troubleshooting.md)

To start over with factory settings, delete the `.rccar` folder.

## Install on another Windows PC

Install [Python 3.12+](https://www.python.org/downloads/), download this repo, double-click
`RC Car.cmd`. It installs what it needs and creates the desktop icon. Say yes if Windows
Firewall asks (Private networks), or the phone can't connect.

## How it works

Two independent paths meet on the laptop:

- **Control** (UDP): `rccar/wheel_reader.py` reads the wheel and sends a 50 Hz packet to the
  ESP32 in the car, which drives the servo and motor controller and sends telemetry back.
- **Video** (WebRTC): the phone streams straight to the cockpit window.
  `rccar/stream_server.py` only connects the two, serves the pages and holds the settings.

The car is found automatically on any network (last address, `rc-car.local`, broadcast), and
found again if it restarts. The phone gets the laptop's address from the QR code.

### Safety behaviour

- Always starts in neutral, and returns there if the wheel is unplugged or freezes.
- Leaving neutral needs the gas released. After the car has been gone for 1.5 s or more, the
  gas has to be released once before it moves again.
- Closing the window stops the car. If the laptop disappears, the car stops itself in 0.6 s.
- Only this laptop can change settings or controls; other devices on the WiFi can't.

### Files

```
RC Car.cmd               start + repair (the desktop icon does the same, minus repair)
launch.py                starts, watches and stops everything
rccar/
  settings.py            every setting in one table: add a line, get a control on the page
  controls.py            wheel mapping, gearbox, pedal and steering tuning
  setup_wizard.py        guided setup and re-learning single controls
  devices.py             reads the controllers
  wheel_reader.py        wheel -> car at 50 Hz, telemetry, drive logs
  stream_server.py       pages, video signaling, settings, status
  discovery.py mdns.py netinfo.py    finding the car, picking the right network
  certs.py protocol.py lifecycle.py config.py
  web/                   viewer.html + cockpit.js + settings.js (laptop), phone.html, vr.html
firmware/car_link_rx/    ESP32 sketch (see firmware/README.md)
tools/                   doctor, find_car, flash, analyze_log, sim_car (a pretend car)
tests/                   python -m unittest tests.test_controls ; python tests/e2e.py
docs/                    hardware, protocol, troubleshooting, history
.rccar/                  your settings, controls, certificates (never uploaded)
```

`/vr` is an experimental Quest page that shows the video on a big curved screen.

## The car's ESP32 has a dead USB port

It can only be flashed over WiFi, with `python tools/flash.py`.
Read [firmware/README.md](firmware/README.md) first.

MIT licence, see [LICENSE](LICENSE).

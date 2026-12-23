# FPV RC Car: drive a real RC car from a sim-racing rig

Drive a physical RC car with a racing wheel, pedals and paddle shifters, watching live
first-person video from a phone mounted in the car, with a dashboard over the picture.
Select reverse and the view flips to the phone's rear-facing camera.

![Architecture](docs/architecture.svg)

## Every day

1. Turn on the wheel and the car.
2. Double-click **RC Car** on the desktop.
3. Open **RC Car Camera** on the phone in the car. It finds the laptop and starts by itself.
   (No app on that phone? Scan the code on the laptop's screen.)

Right paddle = gear up, left paddle = gear down, both = neutral. There are five forward gears and
two reverse gears: R1 slow, R2 faster. Close the window to stop.

![What each wheel button does](docs/wheel.png)

The top right button on the wheel (or `B` on the keyboard) shows this picture while you drive, and
every button lights up on it when pressed. Pressing the right thumb stick opens the quick menu.
Photos and recordings land in *Videos > RC Car*.

**Your games are not affected.** While RC Car runs, a Fanatec wheel stops where the car's steering
stops, pulls back to straight, and shows the gear and the motor power. It uses no Fanatec profile and
saves nothing in the wheel: closing RC Car (even a crash) puts it back to 900 degrees without forces.

The start screen shows what's connected and what to do about anything that isn't, with live bars
to try the wheel and pedals.

## The phone app

**RC Car Camera** (Android 10+) shows the laptop's camera page without certificate warnings,
camera questions or codes. It finds the laptop on the WiFi, reconnects by itself (also when the
address changes), and picks the widest lens. The laptop warns when it gets hot.

**To save battery** it goes black after 30 s and draws nothing, runs the screen at 60 Hz, stops
other apps' background work, and switches off background WiFi and Bluetooth searching and
animations until you leave it. Picture quality is not reduced. Touch the screen to wake it.

- **Install it again, or on another phone:** scan the code on the laptop, tap *Install the RC Car
  Camera app*, and allow installing from that browser. Open it and allow the camera.
- **Build it:** `python tools/build_android.py` (needs a JDK and the Android SDK; `--install` puts it
  on a phone over adb). It trusts this laptop's certificate only. Another laptop: it asks once.
- **`--keep-debugging`** also lets it turn Android's wireless debugging back on after a restart or a
  WiFi drop. Undo: `adb shell pm revoke app.rccar.camera android.permission.WRITE_SECURE_SETTINGS`,
  or uninstall the app.

## Settings

![Settings](docs/settings.png)

Click **Settings** (or press Esc). Everything applies immediately and is remembered.

| Tab | What's there |
|---|---|
| Driving | Beginner / Normal / Sport, top speed, reverse speed, slow mode, pedal feel, steering, wheel force, brakes, gearbox |
| Controls | Live view of your wheel, change any button or pedal, straight-line trim, guided setup for a new wheel |
| Car | The car's own page: steering travel, motor power, its WiFi networks, what went wrong when, updates |
| Video | Quality, frame rate, lens, zoom, headlights (phone flash), rotate, mirror, brightness |
| Display and sound | Dashboard size and colour, engine sound, warning chime, horn sound, start in fullscreen |
| Connection | What's connected, **Find the problem**, start the laptop's hotspot automatically, restart, drive logs |

**A different wheel?** A Fanatec ClubSport V2.5 and a Logitech G29 (with shifter) work as they
are. Anything else starts the guided setup by itself: "pull the right paddle", "press the gas".

Keys: `Esc` settings, `Q` quick menu, `B` wheel buttons, `P` photo, `F` fullscreen, `H` dashboard, `R` rotate, `M` mirror.

**Batteries.** Both are on the dashboard, with a spoken warning at 20% and 10%. The phone's is exact.
The car can't measure its own, so the app counts what it uses: press **I charged the car** on the start
screen after charging, and set the size printed on the battery in Settings > Display and sound. It
gets better each time the battery runs down.

**Hold this speed:** a wheel button (see *Wheel buttons*). The brake, a gear change or the same button ends it.

**No wheel?** The arrow keys drive, at slow mode speed. Space brakes.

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
found again if it restarts. The phone app searches
the WiFi for the laptop; a browser gets the address from the QR code.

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
  wheel_feel.py fanatec.py    force, steering stop, display and lights of a Fanatec wheel
  stream_server.py       pages, video signaling, settings, status
  hotspot.py             starts the Windows hotspot
  discovery.py mdns.py netinfo.py    finding the car, picking the right network
  certs.py protocol.py lifecycle.py config.py
  web/                   viewer.html + cockpit.js + settings.js + wheel.js (laptop), phone.html, vr.html
android/                 the phone app (tools/build_android.py builds it)
firmware/car_link_rx/    ESP32 sketch (see firmware/README.md)
tools/                   doctor, find_car, flash, analyze_log, sim_car (a pretend car)
tests/                   python -m unittest tests.test_controls tests.test_firmware ; python tests/e2e.py
docs/                    hardware, protocol, troubleshooting, history
.rccar/                  your settings, controls, certificates (never uploaded)
```

`/vr` is an experimental Quest page that shows the video on a big curved screen.

## The car's ESP32 has a dead USB port

It can only be flashed over WiFi, with `python tools/flash.py`.
Read [firmware/README.md](firmware/README.md) first.

MIT licence, see [LICENSE](LICENSE).

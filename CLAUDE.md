# Notes for AI assistants working on this repo

FPV RC car: racing wheel (Fanatec ClubSport V2.5, paddles) → laptop (Python) → ESP32 in the car over UDP; phone camera →
laptop browser over WebRTC. Start with README.md; details in docs/ and firmware/README.md.

## Hard constraints

- **The car's ESP32 has a dead USB port. OTA is the only way to flash it.**
  Never remove or weaken the "OTA rollback protection" section of
  `firmware/car_link_rx/car_link_rx.ino` (`verifyRollbackLater`, `startRollbackGuard`,
  `confirmImageIfHealthy`) or safe mode. Anything that could stop the car from joining WiFi or
  running `ArduinoOTA.handle()` can brick it. Build with `python tools/flash.py
  --build-only` before proposing firmware changes. Never flash without the user's
  explicit go-ahead.
- **Public repo.** Never commit `secrets.h`, `.rccar/` (contains the CA private
  key), logs, or real SSIDs/passwords. `.gitignore` covers these; check
  `git status` before committing.
- The packet formats are shared between `rccar/protocol.py` and the firmware
  structs. Change both together (see docs/protocol.md).
- No hard-coded IPs. The car is discovered (rccar/discovery.py); the phone URL is
  chosen per network (rccar/netinfo.py).

- The owner is not a coder and uses this without help. Everything must work from the desktop
  icon; problems must be explained on screen in plain words, never only in a terminal.
- `rccar/wheel_feel.py` must always put the wheel back (900 degrees, no forces) and never write saved Fanatec
  settings or game profiles. Never add a position-dependent push from the laptop: it vibrates.
- Safety rules in `rccar/controls.py` and `wheel_reader.py` (neutral on trouble, untouched
  pedals = released, gas hold after a lost link) are tested. Keep them.
- New setting = one line in `rccar/settings.py` plus the code that uses it.

- The phone app is a thin shell around `rccar/web/phone.html` (opened with `?app=1`). Change the
  page, not the app, whenever possible: the page updates by itself.

## Environment (the owner's laptop)

- Windows 11, Python 3.14, `pygame-ce` (not `pygame`), aiohttp, cryptography, segno.
- arduino-cli: `C:\Program Files\Arduino IDE\resources\app\lib\backend\resources\arduino-cli.exe`;
  ESP32 core 3.3.10; espota under `%LOCALAPPDATA%\Arduino15\packages\esp32\hardware\esp32\3.3.10\tools\`.
- Android: JDK `D:\dev\tools\jdk-21`, SDK `D:\dev\android-sdk` (`JAVA_HOME`, `ANDROID_HOME`). No Gradle.
- GitHub CLI: `C:\Program Files\GitHub CLI\gh.exe` (not on the Git Bash PATH).

## Testing without hardware

- `python -m unittest tests.test_controls tests.test_firmware` (seconds): mapping, gearbox, setup wizard, tuning,
  what is sent to the wheel, and the car's `drive.h` (needs Visual Studio's C++ compiler).
- `python tests/e2e.py [screenshot folder]` (about 50 s, three parts side by side; one only: `--part driving`): the whole app with a pretend car,
  wheel and phone in headless Edge. Own ports and state folder, safe next to the real app.
- `python tools/sim_car.py` + the app: try the interface by hand.

# Firmware (ESP32, in the car)

`car_link_rx/` runs **in the car**. It receives control packets from the laptop over UDP, drives the
steering servo and motor controller, stops the car when the laptop goes quiet, looks after its own
WiFi, and has a small screen and web page.

> **⚠️ This board's USB port is dead. OTA over WiFi is the only way to flash it.**
> Anything that breaks WiFi or OTA would brick the car, so it carries
> rollback protection and a safe mode (below). Keep both in every future version, and always flash
> with `tools/flash.py`.

## Flashing (OTA)

From the repo root:

```bash
python tools/flash.py              # build, find the car, confirm, upload, verify
python tools/flash.py --build-only # compile only — nothing is sent
```

It compiles with the `arduino-cli` bundled in Arduino IDE 2, using the exact
board settings the car was first flashed with. Then it finds the car (same
discovery as the wheel reader), uploads with `espota`, waits for the car to come
back, and reports the firmware version it's running.

Before the first flash from this repo, create `car_link_rx/secrets.h` from
`secrets.h.example` with the **same** networks the car uses today. The original
lives in the old Arduino sketch folder (`Documents/Arduino/sketch_jun14a/secrets.h`).

### Rollback protection (firmware ≥ 2.0.0)

The ESP32 Arduino core's prebuilt bootloader has
`CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE=y`, and the bootloader on the car (flashed
over USB in June 2026, ESP-IDF 5.5.4) was built with it. So:

1. A newly flashed image boots as **PENDING_VERIFY**.
2. The sketch overrides `verifyRollbackLater()` so the core doesn't approve it
   automatically, and approves it itself (`esp_ota_mark_app_valid_cancel_rollback`)
   only once WiFi is connected, OTA is listening, and the loop has run for
   `ROLLBACK_CONFIRM_MS` (20 s).
3. If it resets before that (crash, watchdog, brownout), the bootloader boots the
   previous image. If it hangs, or can't join WiFi, a one-shot `esp_timer` forces
   the rollback at `ROLLBACK_DEADLINE_MS` (120 s). That timer runs on its own
   task, so it fires even if `setup()`/`loop()` is stuck.

The previous image is by definition one that could receive an OTA, so you can
always flash again. Verified at the binary level: in the linked ELF,
`verifyRollbackLater` is the sketch's strong symbol (returns 1), and
`initArduino()` calls it before its auto-approve path.

### Safe mode

Three crashes in a row (without a healthy minute in between) start the car in safe mode: only WiFi and
OTA run. The screen stays dark and it doesn't drive, but `tools/flash.py --ip <address>` works. Switch
the car off and on to leave it. This is what saved the car from 3.0.0.

### When it crashes

The chip writes a full crash record to its `coredump` partition. Reading that back over WiFi
(`esp_partition_read`, sent over UDP by a temporary build) and opening it with `xtensa-esp32-elf-gdb`
and the matching `.elf` shows the exact line. The record contains WiFi passwords: never publish it.

### OTA password (optional)

OTA is open to anyone on the WiFi by default. To require a password, add
`#define OTA_PASSWORD "..."` to `secrets.h`. `tools/flash.py` reads it and passes it
to espota. The car picks up the new password from the flash that includes it.

## Board & toolchain

- **Board:** ESP32 (generic "ESP32 Dev Module"), Arduino-ESP32 core 3.3.10.
- **Board options** (`FQBN` in `tools/flash.py`): 240 MHz, QIO 80 MHz, 4 MB,
  partition scheme **default** (two 1.25 MB OTA app slots + SPIFFS; needed for
  OTA and rollback), PSRAM off. The image is ~1.05 MB (84% of a slot).
- **Library** (Library Manager): `Adafruit GFX Library`. The rest comes with the core.
- Don't bring back `Wire` for the screen: the core's I2C driver can wait forever when the driving task
  interrupts it. `oled.h` drives the two pins itself. Don't bring back `ESP32Servo` either: its default
  is 10 bits, steps of 20 µs. `pulse.h` has steps of 0.3 µs.

## Wiring / pins

| Signal              | GPIO | Notes                                        |
|---------------------|------|----------------------------------------------|
| Steering servo (PWM)| 16   | `STEER_PIN`, 50 Hz, 1000–2000 µs, reversed   |
| ESC throttle (PWM)  | 17   | `ESC_PIN`, 50 Hz, neutral 1500 µs            |
| OLED SDA / SCL      | 21 / 22 | SSD1306 128×64 @ `0x3C`                  |
| BOOT button         | 0    | tap: menu and next line. Hold and let go: pick. |
| Extra button (optional) | any of 4 13 14 18 19 23 25 26 27 32 33 | to ground; works as "pick", found by itself |

Power, grounding and the brownout story: [../docs/hardware.md](../docs/hardware.md).

## How it is organised

| File | What |
|---|---|
| `drive.h` | commands → servo and motor. No Arduino code: tested on the PC by `tests/test_firmware.py` |
| `net.h` | WiFi: scan, join the strongest known network, repair, setup WiFi |
| `store.h` | settings, networks and history in flash; dip and crash counts in RTC memory |
| `web.h`, `page.h` | the car's web page |
| `screen.h`, `oled.h` | screen, menu, buttons |
| `pulse.h` | servo and motor signal |

Driving has its own task (priority 10, every 5 ms) that outranks everything else, so the screen, the web
page and WiFi trouble can't delay it. If the main loop freezes for 12 s that task restarts the car, but
only once it stands still.

## Driving behaviour

- **Laptop goes quiet:** after 250 ms hold everything, 350 ms later motor neutral and wheels straight.
  After 1.5 s of silence the gas has to be released before it moves again.
- **Gears:** 0 neutral, 1–5 forward, 6 and 7 reverse R1 and R2 (8 also works). From a version 2 laptop, `drive` is the exact
  motor power; the gear only gives the direction.
- **Reverse:** brushed-ESC style: a 120 ms tap back, an 80 ms pause, then reverse engages.
- **Brake after reverse or a stop** is ignored until you drive forward again: on a brushed ESC,
  "below neutral" from standstill means reverse.
- **Trim** ±2 µs per press, saved 2 s after the last change.

## WiFi

- Networks from `secrets.h`, plus up to six added on the car's page. The strongest one wins.
- Lost: rejoin at once, then scan again. Still nothing: a 0.2 s deep sleep, which also restarts the
  radio. Then it opens its own WiFi, **RC-Car**, with a QR code on the screen, so a phone can tell it
  about a new network. It keeps trying the known ones meanwhile.
- Transmit power follows the signal (11, 15 or 19.5 dBm). `rc-car.local`, and an mDNS service
  `_rccar._udp` with `fw=<version>`.

## The car's page

`http://rc-car.local`, or Settings > Car on the laptop: steering travel and direction, motor power,
WiFi networks, history, a steering test, update by file, undo update. Changes need the header `X-RC: 1`,
which other websites can't send. Anyone on the same WiFi can use the page, just as they could drive.

## Living with a weak supply

The servo, motor and WiFi peaking together can pull the board's 5 V down until it resets. Without new
parts, the firmware keeps those peaks smaller and apart: CPU at 160 MHz, WiFi power only as high as
needed, the servo starts after WiFi and rests when parked, motor power is eased in. After a power dip it
drives more gently, after the second it limits the motor to 70 %, after the third to 50 %, and gives a
step back after every three minutes without one. It can't fix a loose wire or a binding servo.

## Wire protocol

See [../docs/protocol.md](../docs/protocol.md). Keep `rccar/protocol.py` in sync.

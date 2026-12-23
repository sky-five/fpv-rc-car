# Wire protocol

All multi-byte fields are little-endian, structs are packed. Sources of truth:
`firmware/car_link_rx/car_link_rx.ino` (`DrivePacket`, `TelemetryPacket`) and
`rccar/protocol.py`. Change both together.

## Control: laptop → car (UDP 4210, 50 Hz)

`struct.pack("<BBIhhHHBB")`, 16 bytes.

| Field | Type | Range / meaning |
|---|---|---|
| magic | u8 | `0xA5` |
| version | u8 | `2` (`1` for a car older than 3.0) |
| seq | u32 | increments per packet; gaps count as `lost` on the car |
| steer | i16 | −1000 (left) … +1000 (right) |
| drive | i16 | −1000 … +1000, negative only in reverse gears. Version 2: exact motor power. Version 1: the car still multiplies by gear/5 (forward), 0.5 (gear 6) or 1 (gear 7) |
| brake | u16 | 0 … 1000 |
| handbrake | u16 | always 0 since December 2026 |
| gear | u8 | 0 N · 1–5 forward · 6 and 7 reverse R1 and R2 (firmware 3 also accepts 8) |
| flags | u8 | `0x01` unused · `0x02` trim left · `0x04` trim right · `0x08` trim reset · `0x10` the laptop hears the car (3.0.8: without it for about 3 s, the car restarts its radio) · `0x20` the laptop's app is closing |

The car treats any valid packet as "the controller is here": it resets the
failsafe timer and sends telemetry back to that packet's source address/port.
An **all-zero** packet (gear 0, no input) is the neutral packet. It's used when
stopping, when the wheel is unplugged, and as the **discovery probe**.

## Telemetry: car → laptop (UDP, 10 Hz, to the last sender)

`struct.pack("<BBIBBBBhhHHhHIbBHBBBBbIhB3B")`, 45 bytes, version 5 (firmware 3.0+). Version 4 (2.1)
ends after `upSec`, 39 bytes; version 3 (1.x and 2.0) after `freeHeapKb`, 30 bytes. The laptop
understands all three.

| Field | Type | Meaning |
|---|---|---|
| magic | u8 | `0x5A` |
| version | u8 | `5` (or `4`, `3`) |
| seq | u32 | telemetry sequence |
| gear | u8 | echo of the commanded gear |
| drvState | u8 | 0 neutral · 1 forward · 2 braking · 3 blocked ("x rev-armed") · 4 reverse |
| linkLive | u8 | 1 = receiving control packets (not in failsafe) |
| flags | u8 | echo of the last flags |
| steer | i16 | echo of the commanded steering |
| escOff | i16 | actual ESC output, µs from neutral (±500) |
| brake | u16 | echo |
| handbrake | u16 | echo |
| trimUs | i16 | steering trim, µs |
| pps | u16 | control packets received in the last second |
| lost | u32 | cumulative missed control packets (resets on reboot) |
| rssi | i8 | car WiFi RSSI in dBm, 0 = not connected (v3) |
| resetReason | u8 | `esp_reset_reason()` of the last boot (v3) |
| freeHeapKb | u16 | free heap in KB (v3). A steady decline would mean a leak. |
| dips | u8 | power dips (brownout resets) since the car was switched on (v4) |
| powerPct | u8 | motor power the car allows itself, %: 100, 70 or 50 (v4) |
| wifiDrops | u8 | WiFi connections lost since switched on (v4) |
| wifiReason | u8 | why the last working connection was lost, `wifi_err_reason_t` (v4) |
| txDbm | i8 | WiFi transmit power, dBm (v4) |
| upSec | u32 | seconds since this boot (v4) |
| steerOff | i16 | real servo position, µs from centre (v5) |
| bits | u8 | `1` ready to drive · `2` steering test · `4` setup WiFi on · `8` new version on trial · `16` fixed 6 Mbit/s sending speed (v5) |
| fw | 3 × u8 | firmware version (v5) |

History: v5 (December 2026) added `steerOff` to `fw`; v4 (December 2026) added `dips` to `upSec`; v3 (June 2026) added `rssi`, `resetReason` and `freeHeapKb` to v1.

## Laptop-internal: wheel reader <-> server (UDP 127.0.0.1:5055)

Reader to server: raw telemetry unchanged, plus JSON:

- `{"type":"car", "state":"live|failsafe|connecting|searching", "ip", "via", "wheelInfo", "notice", "gear", ...}`
  once a second and on every change
- `{"type":"setup", ...}` guided-setup screen, `{"type":"live", ...}` inputs for the Controls page
- `{"type":"action", "action":..., "down":bool}` wheel buttons, see `ACTIONS` in `controls.py`
- `{"type":"pressed", "list":[...]}` every button that is down, `{"type":"look", "x", "y"}` thumb stick

Server to reader (sent back to the reader's address): `settings` `{values}`,
`setup` `{cmd: start|learn:<control>|clear:<control>|confirm|skip|back|cancel|save|ping}`,
`trim` `{dir: left|right|reset}`, `live`, `menu` `{open}` (the D-pad steers the quick menu),
`show` `{text}` (on the wheel's display).

## Browser <-> server (WebSocket `/ws`, JSON)

| type | from -> to | purpose |
|---|---|---|
| `hello` `{role: phone or viewer}` | browser -> server | register; when both are present the phone gets `start` |
| `start` | server -> phone | make a fresh WebRTC offer |
| `offer` `answer` `ice` | phone <-> viewer | WebRTC signaling, relayed |
| `restart` | viewer -> server | video failed or froze, start again |
| `telemetry` `status` `settings` | server -> browsers | dashboard, what's connected, current settings |
| `lookback` `horn` `{down}` | server -> phone | show the rear camera / sound the horn while held |
| `gear` `{gear, name}` | server -> phone | only when it changes; the phone gets no telemetry, to save battery |
| `wheelbutton` `{action, down}` `pressed` `look` `said` | server -> viewer | wheel buttons, thumb stick, short messages |
| `menu` `{open}` | viewer -> server | quick menu opened or closed |
| `cam` `{lens}` / `camcaps` | viewer <-> phone | choose a lens / what the camera can do |
| `setup` `trim` `live` | viewer -> server | passed to the reader; accepted from this laptop only |
| `diag` `{msg}` | browser -> server | printed in the log |

HTTP, this laptop only: `/api/settings` (GET, POST `{values}`, `{preset}` or `{reset: tab}`),
`/api/doctor`, `/api/app` `{do: quit|restart|logs|media}`,
`POST /api/save?name=` (a photo, or the next piece of a recording).

## mDNS

- `rc-car.local` A record (ArduinoOTA, all firmware versions).
- `_rccar._udp` service on port 4210 with TXT `fw=<version>`, `proto=1`
  (firmware ≥ 2.0.0).

## OTA

ArduinoOTA on TCP/UDP 3232 (espota protocol), optional password. `tools/flash.py`.

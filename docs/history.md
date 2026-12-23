# Project history and roadmap

## Timeline

- **2026-06-14/15 — car firmware born.** Arduino sketch (`sketch_jun14a`) with
  UDP control, failsafe, OLED HUD and ArduinoOTA, first flashed over USB (the
  bootloader on the car dates from this flash). The board's USB port later died,
  so from then on OTA is the only way in.
- **2026-06-15 — first streaming prototype** (`rc_stream_v2`): phone camera →
  laptop over WebRTC, with a basic HUD.
- **2026-06-16 — firmware reliability pass** (on the car
  until 2026-12-23; built 19:49): modem power-save off, I²C at 400 kHz + slower OLED redraw,
  non-blocking WiFi recovery with network failover, max TX power, BOOT button
  toggles the OLED, 4 s task watchdog, telemetry v3 (RSSI, reset reason, free
  heap). Laptop side: `config.py`, `analyze_log.py`, per-drive CSV logs,
  `flash_ota.bat`.
- **2026-06-19 — web/HUD polish**: rear-lens picker (ultra-wide), zoom/torch,
  FILL/FIT, mirror/flip, H.264 preference, WiFi bars, collapsible telemetry.
  Long test drives.
- **2026-07-02 — `launch.py`**: one command for server + reader. Project moved to
  `D:\projects\rc`.
- **2026-07-04 — drives from a stray copy** in Downloads with a hard-coded IP.
  The kind of drift this repo now prevents.
- **2026-09-06/07 — the IP/network session.** The car, phone and laptop kept
  swapping addresses on the RC network. The laptop's Wi-Fi was sometimes
  disconnected, leaving it only on USB-C Ethernet (home network) and
  Tailscale, so the cockpit stayed black (phone and laptop weren't even on the
  same LAN). Diagnosed by hand with ipconfig, ARP and a ping sweep. Once
  everything was on one network, WebRTC signaling completed end-to-end.
- **2026-09-11 — crash:** WiFi dropped mid-session and `g29_reader.py` died
  with WinError 10051, taking the whole stack down.
- **2026-09-24 — consolidated into this repo** (GitHub `fpv-rc-car`):
  - Car discovery (cache / mDNS / resolver / broadcast). No more IPs anywhere.
  - Phone connects by QR code. Local CA so the certificate warning can go away for good.
  - Cockpit shows video state + stats, auto-recovers failed/frozen video.
  - Phone camera switching made robust (debounce, release-first, facing check, backoff).
  - Reader survives network drops, wheel hot-plug (neutral when unplugged),
    shows sent-vs-received input.
  - Launcher: restarts crashed parts, cleans up stale copies, opens the cockpit,
    UTF-8 console.
  - Tools: `flash.py` (build + OTA with discovery), `doctor.py`, `find_car.py`, `sim_car.py`.
  - Firmware 2.0.0 (built, verified, **not yet flashed**): OTA rollback
    protection, `_rccar._udp` mDNS service with the firmware version, version on
    the boot screen, OTA password read from `secrets.h`.
  - Every scattered copy (Downloads ×2, Arduino sketch folder, a Cowork backup)
    compared and merged; docs rewritten against the actual code.

- **2026-10-23 — driving on the home WiFi.** Fixed the half-pressed-pedal reading at start and
  moved wheel reading into its own process (a USB glitch used to freeze the car link for 9-24 s).
- **2026-12-22 — turned into an app.** Fanatec with paddle shifters instead of the G29.
  Desktop icon, own window, no terminal or certificate warning. Settings screen for
  everything, guided setup for any wheel, single controls can be re-learned. Start screen
  explains problems in plain words. Safety: neutral after any wheel trouble, gas must be
  released after a lost connection. End-to-end test with a pretend car, wheel and phone.
- **2026-12-23 — phone app.** RC Car Camera for Android: no certificate warning, no code to scan,
  finds the laptop by itself. The laptop can start its own hotspot, shows live wheel bars on the
  start screen, and warns about the car's power dips and the phone's battery and heat.
  Later that day, no new parts: **firmware 2.1.0 flashed over WiFi** (first 2.x on the car). Smaller
  current peaks, WiFi that recovers by restarting its radio, dip and drop counts, info page on the
  board's button. Telemetry v4. Fixed: a re-learned button took up to 2 s to save.
- **2026-12-23 — firmware 3.0, wheel cockpit, app 2.0.** Car: driving in its own task, web page, WiFi setup
  from a phone, history, menu on the board's button, 60× finer motor and steering signal. Laptop: picture of
  the wheel with every button's job, quick menu, look-around, guide lines, photos, recordings, two
  reverse gears, force and steering stop on Fanatec wheels; the handbrake is gone. Phone: draws nothing
  while driving, restarts itself on a new WiFi.
  - 3.0.0 froze within 20 s: the core's I2C driver waits forever when a more urgent task interrupts it. Safe
    mode kept the car reachable, its crash record showed the line. Fixed in 3.0.3 (`oled.h`).
  - "I drove it and it disconnected": only ever while the motor ran, at a strong signal. The network
    dropped the car and the car didn't notice, so it waited until it was switched off and on. 3.0.5 joins
    again after 5 s of silence and never uses the weakest radio power in gear.
  - Battery gauges, spoken warnings, speed hold, arrow keys as a backup, headlights by themselves.
  - Later that day, answers from the car still got lost while driving. The logs showed why: none lost when parked,
    but 7% at -54 dBm, 20-30% at -60 and 40% at -72 as soon as it moved, on two different networks, with the motor
    off too. The chip guesses a sending speed and learns too slowly from ten small messages a second. 3.0.8 always
    sends at 6 Mbit/s (`steadyRate` in `net.h`, bundling switched off through `build_opt.h`), and when the laptop
    can't hear it, it restarts its radio after 2 s instead of 30 (`quiet.h`).
    The hotspot's own numbers agreed: it heard the car at 72 Mbit/s, the fastest speed, among 25 other networks.
    Bundling is off in both directions: commands used to get stuck and then arrive 152 at once.
  - The wheel shook at every half-second gap, parked or not: 80 times in 50 minutes. Now only when the
    connection goes while the car is moving, and at most every 15 s. The dashboard shows how late the picture is.
  - Zoom happens on the laptop now (the phone's browser part doesn't offer it). Guide lines come from real
    measurements, and the phone's gyro learns the car's turning circle. Road feel, gear kick and crash jolt in the wheel,
    soft chimes, horn sounds, a view that glides, and a white phone screen as reversing light.
  - Centring the wheel from the laptop made it vibrate around the middle. Only the base's own spring is used.

## What the drive logs say

From `tools/analyze_log.py` over the June–September logs:

| Finding | Evidence | Status |
|---|---|---|
| Power sag reboots the car | `BROWNOUT` reset mid-drive on 2026-09-06; earlier `POWERON` reboots mid-drive | **Eased** by firmware 2.1 and later; still open: check the servo, then cap / UBEC (hardware.md) |
| No memory leak | free heap steady at 141–165 KB across multi-hour runs | fine |
| Car-side loop freezes | dozens of >1 s telemetry gaps + pps spikes in June logs; near zero by September | fixed by the June reliability pass |
| WiFi signal | car RSSI median −30 to −49 dBm; losses cluster at the weakest readings | fine up close; range-limited at the edges |
| "Laptop stall" | many late sends, mostly in multi-day runs (laptop asleep / throttled) | keep the laptop awake while driving |

## Roadmap

- [x] Rollback protection on the car (2.1.0, 2026-12-23).
- [ ] **Power fix** (hardware): 470–1000 µF + 0.1 µF at the ESP32 supply, or a
      separate 5 V UBEC. Confirmed needed by the brownout.
- [ ] Put the phone on 5 GHz / pin the 2.4 GHz channel to get video off the
      control link's airtime.
- [ ] Optional: set `OTA_PASSWORD` in `secrets.h` (anyone on the WiFi can flash today).
- [ ] If drops persist: control over ESP-NOW via a laptop-side ESP32 USB dongle
      (packet structs stay the same; video stays on WiFi).
- [ ] Photos / a cockpit screenshot in `docs/`.
- [ ] Optional write-up once it's photogenic.

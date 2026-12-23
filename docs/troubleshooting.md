# Troubleshooting

First: Settings > Connection > **Find the problem** (same as `python launch.py --doctor`).
Second: double-click the RC Car icon again, which restarts everything.
What the app printed last time is in `.rccar/last-run.log`.

| You see | Do this |
|---|---|
| "Wheel is off or unplugged" | Turn the wheel on, check USB, make sure it's in PC mode. |
| "Can't see the gas pedal" | Pedal cable. |
| A pedal or button does the wrong thing | Settings > Controls > Change next to it. |
| "Looking for it" next to Car | Restart the car, wait 30 s. If its screen says "WAIT" it can't find its WiFi: turn on the WiFi or hotspot it knows (2.4 GHz). |
| It stops answering while driving | Wait 10 seconds: it reconnects by itself (car software 3.0.8 and later). If it happens often, charge the car's battery. |
| The guide lines don't fit | Settings > Video > Guide lines: set the camera height and the car's width. The turning circle is measured while you drive bends; give it a minute. |
| The horn is silent | It comes from the phone. Turn up the phone's volume with its buttons. |
| Behind the car it's too dark | Switch the headlights on: in reverse the phone's screen turns bright white. |
| The warning sound annoys | Settings > Display and sound: choose another chime, change the volume, or switch it off. |
| It keeps switching itself off and on | The battery is low, or a power plug is loose. |
| No picture | Is WiFi on in the phone? The phone can be on the home WiFi or on the laptop's hotspot, and so can the car; they don't have to match. |
| Driving away from home, no internet | Works on the laptop's own hotspot. If it says it wouldn't start, join the laptop to any WiFi first, such as your phone's hotspot. |
| Teach the car a new WiFi | After a minute without WiFi its screen shows a code: scan it with a phone and pick the WiFi. (Or tap the board's BOOT button, *WiFi setup*.) |
| The car's screen is dark and it won't drive | It crashed three times and is in safe mode. Switch it off and on. |
| The car pulls to one side | D-pad left / right on the wheel while driving straight. |
| "Its power dipped and it restarted" | Charge the car's battery, check the power wires, then the steering servo. See [hardware.md](hardware.md). |
| "It limits the motor to 70%" (or 50%) | The car's power dipped more than once, so it protects itself. Switch it off and on for full power. |
| Hotspot is off after a restart | Settings > Connection > Start this laptop's hotspot automatically. |
| Car steers the wrong way | Settings > Driving > Reverse steering direction. |
| Car pulls to one side | Settings > Controls > Straight-line trim. At +-120 it's at the limit: re-seat the servo arm. |
| Picture sideways or upside down | Press R, or Settings > Video > Rotate. |
| Choppy picture | Settings > Video > 480p. |
| Phone app keeps saying "Looking for your laptop" | Is RC Car open on the laptop, and the phone on the home WiFi or on the laptop's hotspot? |
| Phone app says "New laptop found" | Normal on another laptop, or after deleting `.rccar`. Tap *Use this laptop*. |
| Phone screen went dark while streaming | Normal, it saves heat and battery. Touch it. |
| "Lift off the gas" and nothing moves | Safety: release the gas once. |
| Nothing opens at all | Run `RC Car.cmd` in the project folder. |
| This PC broke | Everything needed is in *Documents/RC Car backup* (made by `python tools/backup.py`); its READ ME says how. |

The rest of this page is background and older problems.

---

## The car isn't found ("searching for car…")

- **Is the laptop on the car's WiFi?** This has been the cause more than once.
  The laptop had Wi-Fi *disconnected* and was only on a USB-C Ethernet adapter
  (home network, 192.168.2.x) plus Tailscale (100.x). None of those can reach a
  car on the RC network (192.168.0.x). The doctor shows every interface; join the
  car's network with the Windows Wi-Fi menu.
- Is the car powered and on WiFi? Its OLED shows its IP in the top band, and WiFi
  bars / `--` if it isn't connected.
- The car's IP doesn't matter anymore. DHCP used to shuffle car/phone/laptop
  addresses between sessions (the car moved between .101, .102, …), which meant
  editing IPs every time. Discovery now uses last-known IP, mDNS, the Windows
  resolver and broadcast. Force one with `--car-ip` only if broadcasts are
  blocked (some guest/enterprise networks isolate clients; use a normal
  router or phone hotspot).

## Cockpit is black / "waiting for the phone"

The cockpit now says which step is missing (phone not connected / connecting /
no frames), and the launcher console logs every step (`[phone] connected`,
`[video] phone -> viewer: offer`, `[viewer] video connection: connected`, …).

| Console shows | Meaning / fix |
|---|---|
| no `[phone] connected` | The phone can't reach the laptop. Same WiFi? Scan the QR code instead of typing an old IP. The Windows network profile must be **Private** (a new network defaults to Public, which blocks inbound connections; the doctor checks this). Allow Python through Windows Firewall. |
| `[phone] connected` but no `offer` | The phone page is open but "Start streaming" wasn't tapped, or camera permission was denied (the phone page says so). |
| `offer`/`answer` but connection `failed` | Media (UDP) is blocked between phone and laptop: firewall, AP client isolation, or phone and laptop on different networks/bands that don't route to each other. The cockpit retries by itself every few seconds. |
| `connected` but "no frames" | Rare. The cockpit auto-restarts after 5 s of no frames. Reload the phone page if it persists. |

History: the "black screen" in September 2026 was the laptop not being on the
same LAN as the phone. Signaling never completed. Once the laptop joined the
right network, the full handshake went through.

## Certificate warnings

The first time, each browser warns about the certificate. Either tap
*Advanced → Proceed*, or install the local CA once so warnings never come back,
even when the laptop's IP changes:

- **Android phone:** open the cockpit's `/ca.crt` link on the phone (or
  `https://<laptop>:8443/ca.crt`), then Settings → Security → Encryption &
  credentials → Install a certificate → CA certificate.
- **The laptop** doesn't need it: the cockpit runs on a local address without a certificate.

The CA key lives only in `.rccar/certs/` on this laptop (gitignored). Delete that
folder to start over with a new CA.

## Wheel input doesn't reach the car

Settings > Controls shows what the wheel sends, live. If the bars move but the car doesn't,
it's the connection; if they don't move, it's the wheel (Change, or guided setup).
`.rccar/last-run.log` shows both sides on each line: `IN` = sent, `CAR` = what the car reports.

Throttle does nothing in **N**, and brake does nothing after reverse or after stopping (the
"x" state in the log): both are by design, see the firmware README.

**Fanatec note:** the base appears twice in Windows under one name. The one with 8 axes has
the wheel and pedals (axis 0 steering, 1 gas, 5 brake, 6 clutch; paddles are buttons 4 and 5).

## The launcher crashed with "unreachable network" (WinError 10051)

This happened when WiFi dropped mid-session and killed the whole stack
(2026-09-11). Fixed: network errors are now reported (`NETWORK: …`) and the reader
keeps retrying until WiFi is back.

## "Another program is using port ..."

Starting the app stops an older copy of itself first, so this means a different program.
Restart the laptop, or set `RC_HTTPS_PORT` / `RC_LOCAL_PORT`.

## The car reboots mid-drive

Run `python tools/analyze_log.py` on the drive log. It reports the reset reason:
`BROWNOUT` = power (seen 2026-09-06; see [hardware.md](hardware.md#power-read-this-the-logs-show-a-brownout)),
`TASK_WDT` = firmware hang (watchdog saved it), `PANIC` = crash.

## Glitches / lag while driving

`analyze_log.py` separates the causes: car-side loop freezes (telemetry gaps + pps
spikes), laptop send stalls (usually the laptop sleeping or throttling: use a
performance power plan and don't let it sleep), and RF (losses cluster at weak
RSSI). If RF, move the phone's video to 5 GHz (see hardware.md).

## Camera doesn't flip for reverse, or shows the wrong camera

The phone page switches once the gear has been stable for 250 ms, releases the
current camera before opening the other one (most phones can't open two), checks
the facing the browser reports, and waits 2 s before retrying after a failure.
The launcher console shows `[phone] camera switch … failed` with the reason.
Use Settings > Video > Lens to pick the right back lens (ultra-wide works best
portrait-mounted).

## OTA flash fails

- `tools/flash.py` must find the car first (same as the doctor).
- "No response from device" right after the invitation: the car answered but couldn't connect back to
  the laptop to fetch the file. Windows treats its own hotspot as a public network and blocks that.
  `flash.py` therefore listens on the app's port, TCP 8443, which needs its firewall rule
  ("RC stream 8443", any network).
- If you set `OTA_PASSWORD` in `secrets.h`, it must match what the car runs.
- A failed upload leaves the car on its current firmware. A bad image that
  uploads fine rolls back by itself (firmware ≥ 2.0.0).

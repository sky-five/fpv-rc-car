"""
Wire protocol between the laptop and the car. Keep in sync with
firmware/car_link_rx/car_link_rx.ino (DrivePacket / TelemetryPacket).
Full description: docs/protocol.md.
"""

import struct

# --- Control: laptop -> car, UDP port 4210, 50 Hz ---------------------------
DRIVE_MAGIC = 0xA5
DRIVE_VERSION = 2          # firmware 3+: "drive" is the exact motor power. 1: the car scales it by gear.
DRIVE_FMT = "<BBIhhHHBB"   # magic, ver, seq, steer, drive, brake, handbrake, gear, flags
DRIVE_SIZE = struct.calcsize(DRIVE_FMT)

FLAG_HB = 0x01         # not used any more
FLAG_TRIM_L = 0x02     # d-pad left: nudge steering trim left
FLAG_TRIM_R = 0x04     # d-pad right: nudge steering trim right
FLAG_TRIM_RST = 0x08   # d-pad down: reset steering trim
FLAG_HEARD = 0x10      # the laptop hears the car. Missing for a while: the car joins the WiFi again (3.0.6+)
FLAG_BYE = 0x20        # the laptop's app is closing: silence from now on is normal (3.0.8+)

# Gear codes: 0 neutral, 1-5 forward, 6-8 reverse R1 (slowest) to R3.
REVERSE_GEARS = (6, 7, 8)


def gear_name(gear):
    return {0: "N", 6: "R1", 7: "R2", 8: "R3"}.get(gear, str(gear))


def pack_drive(seq, steer, drive, brake, handbrake, gear, flags, version=DRIVE_VERSION):
    """steer/drive in -1000..1000, brake/handbrake in 0..1000. drive is the exact power wanted;
    for older cars (version 1), which multiply it by the gear, that is undone here."""
    if version == 1:
        if gear in REVERSE_GEARS:
            gear = 7                                     # their one reverse gear without scaling
        elif gear:
            drive = min(1000, round(drive * 5 / gear))
    return struct.pack(DRIVE_FMT, DRIVE_MAGIC, version, seq & 0xFFFFFFFF,
                       steer, drive, brake, handbrake, gear, flags)


def pack_neutral(seq, flags=0):
    """All-neutral packet: used on shutdown, when the wheel is unplugged, and as
    the discovery probe (the car answers any valid packet with telemetry)."""
    return pack_drive(seq, 0, 0, 0, 0, 0, flags, version=1)          # every firmware understands 1


# --- Telemetry: car -> laptop, 10 Hz, sent to whoever sent the last control packet
TELE_MAGIC = 0x5A
TELE_VERSION = 5
TELE_FMT_V3 = "<BBIBBBBhhHHhHIbBH"          # firmware 1.x and 2.0
TELE_FMT_V4 = TELE_FMT_V3 + "BBBBbI"        # firmware 2.1: power dips, power limit, WiFi drops...
TELE_FMT = TELE_FMT_V4 + "hB3B"             # firmware 3+: real steering output, state bits, version
TELE_SIZE = struct.calcsize(TELE_FMT)
TELE_SIZES = {3: struct.calcsize(TELE_FMT_V3), 4: struct.calcsize(TELE_FMT_V4), 5: TELE_SIZE}
BIT_ARMED, BIT_TESTING, BIT_SETUP_WIFI, BIT_CHECKING = 1, 2, 4, 8
BIT_STURDY = 16        # always sends at the sturdiest WiFi speed (3.0.8+)

DRV_NAMES = {0: "neutral", 1: "forward", 2: "braking", 3: "rev-armed", 4: "reverse"}
DRV_CODES = {0: "N", 1: "F", 2: "B", 3: "x", 4: "R"}

# esp_reset_reason() -> meaning (why the car last booted).
RESET_NAMES = {
    0: "UNKNOWN", 1: "POWERON (power/manual)", 2: "EXT", 3: "SW (sw reboot / OTA)",
    4: "PANIC (crash!)", 5: "INT_WDT (interrupt watchdog -> hang)",
    6: "TASK_WDT (task watchdog -> loop hang)", 7: "WDT (watchdog)",
    8: "WIFI_STUCK (WiFi was stuck, restarted itself)", 9: "BROWNOUT (power sag!)", 10: "SDIO",
}
FAULT_RESETS = {4, 5, 6, 7, 9}


def is_telemetry(data):
    return len(data) >= 2 and data[0] == TELE_MAGIC and TELE_SIZES.get(data[1]) == len(data)


def parse_telemetry(data):
    """Decode a telemetry datagram into a dict, or None if it isn't one."""
    if not is_telemetry(data):
        return None
    (_, _, seq, gear, drv, link, flags, steer, esc_off, brake, hb, trim, pps, lost,
     rssi, reset, heap) = struct.unpack_from(TELE_FMT_V3, data)
    out = {
        "ver": data[1],
        "seq": seq,
        "gear": gear,
        "drv": drv,
        "drvName": DRV_NAMES.get(drv, "?"),
        "link": bool(link),          # car is receiving control packets (not in failsafe)
        "flags": flags,
        "steer": steer,              # echo of the commanded steering, -1000..1000
        "escOff": esc_off,           # actual ESC output, microseconds from neutral (+-500)
        "brake": brake,
        "handbrake": hb,
        "trim": trim,                # steering trim, microseconds
        "pps": pps,                  # control packets/s the car is receiving
        "lost": lost,                # cumulative control packets the car missed
        "rssi": rssi,                # car WiFi RSSI in dBm; 0 = not connected
        "reset": reset,              # esp_reset_reason() of the last boot
        "heap": heap,                # free heap, KB
    }
    if data[1] >= 4:
        (out["dips"],                # power dips since the car was switched on
         out["power"],               # motor power the car allows itself now, %
         out["wifiDrops"], out["wifiReason"],   # WiFi connections lost, and why the last one was
         out["tx"],                  # WiFi transmit power, dBm
         out["up"]) = struct.unpack_from("<BBBBbI", data, TELE_SIZES[3])   # seconds since boot
    if data[1] >= 5:
        out["steerOff"], bits, *fw = struct.unpack_from("<hB3B", data, TELE_SIZES[4])
        out.update(armed=bool(bits & BIT_ARMED), testing=bool(bits & BIT_TESTING),
                   setupWifi=bool(bits & BIT_SETUP_WIFI), checking=bool(bits & BIT_CHECKING), sturdy=bool(bits & BIT_STURDY),
                   fw=".".join(map(str, fw)))
    return out


def health_note(t):
    """Short 'dips=1 wifi_drops=0 ...' for logs; empty for old firmware."""
    if "dips" not in t:
        return ""
    return (f" dips={t['dips']} power={t['power']}% wifi_drops={t['wifiDrops']}"
            f" wifi_reason={t['wifiReason']} tx={t['tx']}dBm up={t['up']}s")


def reset_name(code):
    try:
        return RESET_NAMES.get(int(code), f"code {int(code)}")
    except (TypeError, ValueError):
        return "?"

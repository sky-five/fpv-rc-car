"""
Wheel and pedals  ->  car, over UDP at 50 Hz.

Any wheel works: the mapping comes from the setup wizard (setup_wizard.py, controls.py).
Also finds the car automatically (discovery.py), forwards the car's telemetry to the
stream server for the cockpit HUD, and writes a per-drive diagnostic CSV.

Run via launch.py (recommended), or standalone for a full-screen terminal HUD:
    python -m rccar.wheel_reader
"""

import csv
import datetime
import json
import multiprocessing
import os
import queue
import signal
import socket
import sys
import time

from . import config, controls, protocol, settings, wheel_feel
from .discovery import CarFinder
from .lifecycle import StopSignal

# Set by launch.py: print a plain interleavable status line instead of the
# full-screen ANSI HUD (which assumes it owns the whole terminal).
LAUNCHER_MODE = os.environ.get("RC_LAUNCHER") == "1"

TELE_FORWARD = ("127.0.0.1", config.TELE_UDP_PORT)   # -> stream_server.py

REFRESH_HZ = 20        # standalone full-screen HUD redraw rate
STATUS_PERIOD_S = 1.0  # launch.py mode: status line rate while driving
SEARCH_PERIOD_S = 5.0  # launch.py mode: status line rate while searching / no wheel


NEUTRAL_FIELDS = (0, 0, 0, 0, 0, 0)
# If the wheel process hasn't produced a fresh reading for this long, send neutral.
# (It stalls for seconds while Windows re-enumerates a wheel that dropped off USB.)
INPUT_STALE_S = 0.2
# After the car has been silent this long, the gas must be released once before it drives
# again. Shorter WiFi blips just carry on.
GAS_HOLD_GAP_S = 1.5


class Inputs:
    """What we're sending, for display ('is my input reaching the car?')."""
    def __init__(self, f=NEUTRAL_FIELDS):
        self.steer, self.drive, self.brake = (v / 1000 for v in f[:3])
        self.gear = f[4]


def _input_name(b):
    """Short id of a button for the picture of the wheel: "b5", "left", ..."""
    if "btn" in b:
        return f"b{b['btn'] + 1}"
    return {(-1, 0): "left", (1, 0): "right", (0, 1): "up", (0, -1): "down"}[tuple(b["dir"])] if "hat" in b else ""


def _pressed(dev):
    if dev is None:
        return []
    out = [f"b{i + 1}" for i, on in enumerate(dev.buttons) if on]
    if dev.hats:
        x, y = dev.hats[0]
        out += [n for n, on in (("left", x < 0), ("right", x > 0), ("up", y > 0), ("down", y < 0)) if on]
    return out


def _is_formula(dev):
    """A ClubSport base with its full set of buttons: draw the Formula rim."""
    return dev is not None and controls.is_fanatec(dev) and len(dev.buttons) == 108


def input_worker(shared, stamp, events, commands, feel=None):
    """Separate process: read the controllers as fast as possible, run the setup wizard.

    Runs apart from the network loop because pygame/SDL can block for many seconds while
    Windows re-enumerates a wheel that dropped off USB (seen: 24 s). In one process that
    froze the 50 Hz sender, the car failsafed and got "lost". Now the network side keeps
    the link alive and sends neutral while this is stuck.

    shared: Array('i', 9) = packet fields, wheel_ok, raw steering, raw gas. stamp: time.monotonic() of the last
    reading. events: Queue of (kind, value) for the main process. commands: Queue of
    setup-wizard commands (str), new settings (dict) or the quick menu opening (bool) from the
    cockpit page. feel: shared with wheel_feel.py, to agree on the steering range.
    """
    import multiprocessing
    from . import fanatec
    from .devices import open_devices
    from .setup_wizard import Wizard

    for sig in ("SIGINT", "SIGBREAK"):           # the parent handles shutdown
        if hasattr(signal, sig):
            signal.signal(getattr(signal, sig), signal.SIG_IGN)
    parent = multiprocessing.parent_process()

    source = open_devices()
    profiles = controls.load_profiles()
    values = settings.load()
    wizard = Wizard()
    mapper, menu, holding = None, False, False
    last_status = last_notice = last_look = last_pressed = None
    last_cmd_t = last_loop = time.monotonic()
    next_parent_check = next_setup_msg = next_look = 0.0
    changed = True

    def wizard_done(was_active):
        """After every command and every reading: save a finished setup and close its window."""
        nonlocal profiles, changed, mapper
        if wizard.result:
            controls.save_profile(wizard.result)
            profiles, wizard.result = controls.load_profiles(), None
            events.put(("saved", profiles[0]["name"]))
            changed = True
        if was_active and not wizard.active:
            events.put(("setup", wizard.state()))
            changed, mapper = True, None

    while True:
        now = time.monotonic()
        if now >= next_parent_check:
            next_parent_check = now + 0.5
            if parent is not None and not parent.is_alive():
                return                               # orphaned: release the wheel

        while True:
            try:
                cmd = commands.get_nowait()
            except queue.Empty:
                break
            if isinstance(cmd, bool):
                menu = cmd
                continue
            if cmd is None:                          # the car went away: never drive on by itself after that
                if mapper is not None:
                    mapper.cruise = None
                continue
            if isinstance(cmd, dict):
                values = cmd
                if mapper is not None:
                    mapper.s = values
                continue
            last_cmd_t = now
            was = wizard.active
            wizard.command(cmd)
            wizard_done(was)
        if wizard.active and now - last_cmd_t > 10:  # the page was closed mid-setup
            wizard.command("cancel")
            wizard_done(True)

        if feel is not None:
            # Tell the wheel where to stop, and turn its reading back into "of 900 degrees",
            # which is what every saved setup is in.
            driving = mapper is not None and not wizard.active
            feel[wheel_feel.WANT] = (controls.lock_degrees(mapper.p, source.devs, values) if driving
                                     else fanatec.NORMAL_RANGE)
            source.scale = {k: feel[wheel_feel.HAVE] / fanatec.NORMAL_RANGE
                            for k, d in source.devs.items() if len(d.axes) == 8 and controls.is_fanatec(d)}
        changed = source.poll() or changed
        if now - last_loop > 0.5:                    # we were frozen: never resume in gear
            mapper = None
            changed = True
        last_loop = time.monotonic()

        if changed:
            changed = False
            profile, problem, needs_setup = controls.choose_profile(source.devs, profiles)
            wizard.current = profile
            if profile is None:
                mapper = None
            elif mapper is None or mapper.p != profile:
                mapper = controls.Mapper(profile, values=values)    # (re)start in neutral
            status = {"ok": profile is not None, "problem": problem, "needsSetup": needs_setup,
                      "name": profile["name"] if profile else "",
                      "bindings": {k: controls.describe(b, source.devs)
                                   for k, b in controls.bindings(profile).items()} if profile else {},
                      "inputs": {k: _input_name(b) for k, b in controls.bindings(profile).items() if b}
                      if profile else {},
                      "formula": bool(profile) and _is_formula(source.devs.get(profile["steer"]["dev"])),
                      "shifter": profile["shift"]["mode"] if profile else "",
                      "devices": sorted({d.name for d in source.devs.values()})}
            if status != last_status:
                last_status = status
                events.put(("wheel", status))

        fields, notice, raw = NEUTRAL_FIELDS, "", (0.0, 0.0)
        if wizard.active:
            wizard.feed(source.devs)
            wizard_done(True)
            if wizard.active and now >= next_setup_msg:
                next_setup_msg = now + 0.05
                events.put(("setup", wizard.state()))
        elif mapper is not None:
            try:
                mapper.menu = menu
                fields = mapper.read(source.devs)
                notice, raw = mapper.current_notice(), mapper.raw
                if bool(mapper.cruise) != holding:
                    holding = bool(mapper.cruise)
                    events.put(("cruise", holding))
                for action in mapper.take_actions():
                    events.put(("action", action))
                if mapper.look != last_look and now >= next_look:
                    last_look, next_look = mapper.look, now + 0.03
                    events.put(("look", last_look))
                pressed = _pressed(source.devs.get(mapper.p["steer"]["dev"]))
                if pressed != last_pressed:
                    last_pressed = pressed
                    events.put(("pressed", pressed))
            except (KeyError, IndexError):           # vanished between poll and read
                mapper, changed = None, True
        if notice != last_notice:
            last_notice = notice
            events.put(("notice", notice))
        with shared.get_lock():
            shared[:] = list(fields) + [1 if mapper is not None else 0,
                                          int(raw[0] * 1000), int(raw[1] * 1000)]
            stamp.value = time.monotonic()
        time.sleep(0.002)


# --- Terminal output ------------------------------------------------------------

def sbar(v, width=20):
    half = width // 2
    n = min(int(round(abs(v) * half)), half)
    if v >= 0:
        return "[" + " " * half + "|" + "#" * n + " " * (half - n) + "]"
    return "[" + " " * (half - n) + "#" * n + "|" + " " * half + "]"


def ubar(v, width=20):
    n = min(max(int(round(v * width)), 0), width)
    return "[" + "#" * n + " " * (width - n) + "]"


def wheel_state(wheel_ok, input_fresh):
    if not input_fresh:
        return "WHEEL NOT RESPONDING (sending neutral) | "
    return "" if wheel_ok else "NO WHEEL (sending neutral) | "


def status_line(finder, inp, tele, fresh, wheel_ok, input_fresh, net_err):
    """One plain line for launch.py's shared console."""
    wheel = wheel_state(wheel_ok, input_fresh)
    ins = (f"IN str {inp.steer * 100:+4.0f}% drv {inp.drive * 100:+4.0f}% "
           f"brk {inp.brake * 100:3.0f}% G{protocol.gear_name(inp.gear)}")
    if net_err:
        return f"{wheel}NETWORK: {net_err} — is the laptop on the car's WiFi? | {ins}"
    if not finder.locked:
        return f"{wheel}searching for car — {finder.describe_search()}"
    if tele is None or not fresh:
        return f"{wheel}car {finder.ip} ({finder.via}) — waiting for telemetry | {ins}"
    t = tele
    link = "live" if t["link"] else "FAILSAFE"
    return (f"{wheel}CAR {finder.ip} {link} {t['pps']:>2}pps lost {t['lost']} "
            f"{t['rssi']}dBm | {ins} | CAR str {t['steer'] / 10:+4.0f}% "
            f"esc {t['escOff'] / 5:+4.0f}% {protocol.DRV_CODES.get(t['drv'], '?')} "
            f"G{protocol.gear_name(t['gear'])} trim {t['trim']:+d}us")


def render(finder, inp, tele, fresh, wheel_ok, input_fresh, net_err):
    """Full-screen ANSI HUD for standalone runs."""
    out = ["\033[H"]

    def line(s=""):
        out.append(s + "\033[K")

    line("  RC CAR LINK  --  laptop mirror")
    line("  " + "-" * 60)
    if not input_fresh:
        line("  Wheel not responding (USB re-enumerating?) — car is held at neutral")
    elif not wheel_ok:
        line("  No wheel ready (car is held at neutral). First time? Run launch.py and do the setup.")
    if net_err:
        line(f"  NETWORK: {net_err}")
    if not finder.locked:
        line("  Searching for the car...")
        line("  " + finder.describe_search()[:110])
    elif tele is None or not fresh:
        line(f"  Car {finder.ip} (via {finder.via}) — waiting for telemetry")
    else:
        t = tele
        link = "live" if t["link"] else "NO SIGNAL (failsafe)"
        line(f"  CAR {finder.ip} via {finder.via}   GEAR {protocol.gear_name(t['gear'])}   "
             f"{t['pps']:>3} pps   LOST {t['lost']}   {t['rssi']} dBm   {link}")
        line(f"  drive state {protocol.DRV_NAMES.get(t['drv'], '?')}   trim {t['trim']:+d} us   "
             f"heap {t['heap']} KB   last boot: {protocol.reset_name(t['reset'])}{protocol.health_note(t)}")
        line()
        line("           sending                          car reports")
        line(f"  STR  {sbar(inp.steer)} {inp.steer * 100:+4.0f}%   {sbar(t['steer'] / 1000)} {t['steer'] / 10:+4.0f}%")
        line(f"  DRV  {sbar(inp.drive)} {inp.drive * 100:+4.0f}%   esc {sbar(t['escOff'] / 500)} {t['escOff'] / 5:+4.0f}%")
        line(f"  BRK  {ubar(inp.brake)} {inp.brake * 100:4.0f}%   {ubar(t['brake'] / 1000)} {t['brake'] / 10:4.0f}%")
    out.append("\033[J")
    sys.stdout.write("\n".join(out))
    sys.stdout.flush()


# --- Diagnostic logging ---------------------------------------------------------
LOG_ENABLED = True


class EventLogger:
    """Append-only CSV of control-link diagnostics (read it with tools/analyze_log.py).

    One 'tele' row per telemetry packet plus event rows (failsafe enter/exit, lost
    bursts, telemetry stalls/gaps, late sends, car found/lost, wheel lost...).
    """
    COLS = ["wall", "t_ms", "event", "rssi", "pps", "lost", "dlost",
            "link", "drv", "gear", "tele_gap_ms", "send_jit_ms", "reset", "heap", "note", "tx", "esc"]

    def __init__(self, path):
        self.path = path
        self.f = open(path, "w", newline="", encoding="utf-8")
        self.w = csv.writer(self.f)
        self.w.writerow(self.COLS)
        self._last_flush = time.perf_counter()

    def write(self, t_ms, event, rssi="", pps="", lost="", dlost="", link="",
              drv="", gear="", tele_gap_ms="", send_jit_ms="", reset="", heap="", note="", tx="", esc=""):
        gap = f"{tele_gap_ms:.0f}" if tele_gap_ms != "" else ""
        jit = f"{send_jit_ms:.1f}" if send_jit_ms != "" else ""
        self.w.writerow([f"{time.time():.3f}", f"{t_ms:.1f}", event, rssi, pps, lost,
                         dlost, link, drv, gear, gap, jit, reset, heap, note, tx, esc])
        now = time.perf_counter()
        if now - self._last_flush > 1.0:
            self.f.flush()
            self._last_flush = now

    def close(self):
        try:
            self.f.flush()
            self.f.close()
        except Exception:
            pass


def prune_logs(keep=100):
    """Drop the oldest drive logs so the folder can't grow forever."""
    try:
        logs = sorted(f for f in os.listdir(config.LOG_DIR)
                      if f.startswith("rc_log_") and f.endswith(".csv"))
        for f in logs[:-keep]:
            os.remove(os.path.join(config.LOG_DIR, f))
    except OSError:
        pass


def main():
    os.system("")  # enable ANSI escape handling on Windows terminals

    stop = StopSignal()      # launch.py asking us to finish, or launch.py gone

    # Windows' default timer granularity (~15 ms) would jitter the 20 ms send cadence.
    winmm = None
    if sys.platform == "win32":
        try:
            import ctypes
            winmm = ctypes.WinDLL("winmm")
            winmm.timeBeginPeriod(1)
        except Exception:
            winmm = None

    # Wheel input lives in its own process (see input_worker for why).
    ctx = multiprocessing.get_context("spawn")
    shared = ctx.Array("i", 9)
    input_stamp = ctx.Value("d", 0.0)
    events = ctx.Queue()
    commands = ctx.Queue()
    feel, feel_msgs = wheel_feel.make_shared(ctx), ctx.Queue()
    values = settings.load()
    feel[wheel_feel.FORCE] = values["wheel_force"]
    feel[wheel_feel.ROAD_FEEL] = values["road_feel"]
    road_until = 0.0
    loss = wheel_feel.LossWarning()

    def start_worker():
        p = ctx.Process(target=input_worker, args=(shared, input_stamp, events, commands, feel),
                        name="wheel-input", daemon=True)
        p.start()
        return p

    def start_feel():
        # Not a daemon: it must live on for a moment after us to put the wheel back to normal.
        p = ctx.Process(target=wheel_feel.run, args=(feel, feel_msgs), name="wheel-feel")
        p.start()
        return p

    worker, feeler = start_worker(), start_feel()

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("0.0.0.0", 0))
    sock.setblocking(False)
    fwd = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)   # <-> stream server
    fwd.bind(("127.0.0.1", 0))
    fwd.setblocking(False)
    finder = CarFinder(sock)
    finder.set_override(values["car_ip"])

    print(f"Looking for the car ('{config.CAR_HOSTNAME}.local' / broadcast on UDP {config.CAR_UDP_PORT})"
          + (f", starting with {config.CAR_IP_OVERRIDE}" if config.CAR_IP_OVERRIDE else ""))
    if not LAUNCHER_MODE:
        time.sleep(1.0)
        sys.stdout.write("\033[2J")

    logger = None
    if LOG_ENABLED:
        os.makedirs(config.LOG_DIR, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        prune_logs()
        logger = EventLogger(os.path.join(config.LOG_DIR, f"rc_log_{stamp}.csv"))
        print(f"Logging to {logger.path}")

    seq = 0
    send_period = 1.0 / config.SEND_HZ
    t0 = time.perf_counter()
    next_send = next_draw = next_status = t0
    last_line_t = 0.0
    tele, last_tele_time = None, 0.0
    net_err = None
    prev_lost = prev_link = prev_tele_t = prev_reset = None
    last_send_t, last_send_jit = None, ""
    stalled = False

    def log(event, **kw):
        if logger:
            logger.write((time.perf_counter() - t0) * 1000.0, event, **kw)

    log("start", note=f"search {config.CAR_HOSTNAME} send {config.SEND_HZ}Hz")

    fields, wheel_ok, input_fresh = NEUTRAL_FIELDS, False, False
    input_ever_fresh = False
    wheel_info = {"ok": False, "problem": "Starting…", "needsSetup": False, "name": ""}
    notice = ""
    # After (re)connecting to the car, hold the throttle at zero until the gas has been
    # released once: a car that comes back must not take off because a foot is down.
    gas_hold = True
    trim_flag, trim_until = 0, 0.0
    live_until = next_live = 0.0        # the Controls page is open: stream live inputs
    raw = (0, 0)

    def forward(obj):
        try:
            fwd.sendto(json.dumps(obj).encode(), TELE_FORWARD)
        except OSError:
            pass

    keys, keys_until, tune = {}, 0.0, settings.load()       # arrow keys on the cockpit page
    try:
        while not stop.is_set():
            # Messages from the wheel process.
            while True:
                try:
                    kind, text = events.get_nowait()
                except queue.Empty:
                    break
                if kind == "wheel":
                    wheel_info, next_status = text, 0.0
                    if text["ok"]:
                        print(f"Wheel ready: {text['name']}", flush=True)
                        log("wheel_found", note=text["name"])
                    else:
                        print(f"Wheel: {text['problem']} (car held at neutral)", flush=True)
                        log("wheel_lost", note=text["problem"])
                elif kind == "notice":
                    notice, next_status = text, 0.0
                    if text.startswith("Lift"):
                        feel_msgs.put(("buzz", 0.15))
                elif kind == "look":
                    forward({"type": "look", "x": text[0], "y": text[1]})
                elif kind == "pressed":
                    forward({"type": "pressed", "list": text})
                elif kind == "setup":
                    forward(text)
                elif kind == "action":
                    forward({"type": "action", "action": text[0], "down": text[1]})
                elif kind == "cruise":
                    forward({"type": "cruise", "on": text})
                elif kind == "saved":
                    print(f"Controls saved for {text}.", flush=True)
                    log("controls_saved", note=text)

            # Commands from the cockpit page (via the stream server).
            while True:
                try:
                    data, addr = fwd.recvfrom(8192)
                    cmd = json.loads(data)
                except (OSError, ValueError):
                    break
                if addr != TELE_FORWARD:
                    continue
                if cmd.get("type") == "setup":
                    commands.put(str(cmd.get("cmd")))
                elif cmd.get("type") == "settings":
                    commands.put(cmd["values"])
                    finder.set_override(cmd["values"].get("car_ip"))
                    feel[wheel_feel.FORCE] = cmd["values"]["wheel_force"]
                    feel[wheel_feel.ROAD_FEEL] = cmd["values"]["road_feel"]
                    tune = cmd["values"]
                elif cmd.get("type") == "keys":
                    keys, keys_until = cmd, time.perf_counter() + 0.25
                elif cmd.get("type") == "menu":
                    commands.put(bool(cmd.get("open")))
                elif cmd.get("type") == "bump":               # what the phone in the car feels, 10x a second while it's rough
                    feel[wheel_feel.ROAD] = max(0, min(100, int(cmd.get("v") or 0)))
                    road_until = time.perf_counter() + 0.3
                elif cmd.get("type") == "hit":
                    feel_msgs.put(("hit", max(0.3, min(1.0, float(cmd.get("g") or 0) / 6))))
                elif cmd.get("type") == "show":
                    feel_msgs.put(("show", str(cmd.get("text"))[:3]))
                elif cmd.get("type") == "live":
                    live_until = time.perf_counter() + 3
                elif cmd.get("type") == "trim":
                    trim_flag = {"left": protocol.FLAG_TRIM_L, "right": protocol.FLAG_TRIM_R,
                                 "reset": protocol.FLAG_TRIM_RST}.get(cmd.get("dir"), 0)
                    trim_until = time.perf_counter() + 0.07     # one nudge on the car

            if not worker.is_alive():
                print(f"Wheel input process exited (code {worker.exitcode}); restarting it.", flush=True)
                log("input_restart", note=f"exit {worker.exitcode}")
                worker = start_worker()
            if not feeler.is_alive():
                log("feel_restart", note=f"exit {feeler.exitcode}")
                feeler = start_feel()

            # Latest wheel reading — neutral if it's stale (worker stuck or starting).
            with shared.get_lock():
                snap, snap_t = shared[:], input_stamp.value
            fresh_now = snap_t > 0 and time.monotonic() - snap_t < INPUT_STALE_S
            if fresh_now != input_fresh and (fresh_now or input_ever_fresh):
                if fresh_now:
                    if input_ever_fresh:
                        print("Wheel input is back.", flush=True)
                        log("input_ok")
                else:
                    print("Wheel input stalled — sending neutral until it recovers.", flush=True)
                    log("input_stall")
            input_fresh = fresh_now
            input_ever_fresh = input_ever_fresh or fresh_now
            if input_fresh:
                fields, wheel_ok, raw = tuple(snap[:6]), bool(snap[6]), snap[7:9]
            else:
                fields, raw = NEUTRAL_FIELDS, (0, 0)
            now = time.perf_counter()
            by_keys = now < keys_until and not (input_fresh and wheel_ok)
            if by_keys:                                   # no wheel: the arrow keys drive
                fields = controls.keyboard_fields(keys, tune)
                raw = (fields[0], 1000 if keys.get("gas") else 0)
            if gas_hold:
                if (input_fresh and wheel_ok or by_keys) and raw[1] < 80:
                    gas_hold = False
                    next_status = 0.0
                fields = (fields[0], 0) + tuple(fields[2:])
            if now < trim_until:
                fields = tuple(fields[:5]) + (fields[5] | trim_flag,)
            inp = Inputs(fields)

            if finder.locked:
                if now >= next_send:
                    if last_send_t is not None:
                        interval = now - last_send_t
                        last_send_jit = (interval - send_period) * 1000.0
                        if interval > send_period * 1.5:
                            log("send_late", send_jit_ms=last_send_jit,
                                note=f"gap {interval * 1000:.0f}ms")
                    last_send_t = now
                    try:
                        version = 2 if tele and tele["ver"] >= 5 else 1
                        heard = protocol.FLAG_HEARD if now - last_tele_time < 0.6 else 0
                        sock.sendto(protocol.pack_drive(seq, *fields[:-1], fields[-1] | heard, version=version),
                                    (finder.ip, config.CAR_UDP_PORT))
                        if net_err:
                            log("net_ok")
                        net_err = None
                    except OSError as e:
                        # e.g. WinError 10051 when WiFi drops. Used to crash the
                        # whole stack; now we just report it and keep trying.
                        if not net_err:
                            log("net_error", note=str(e))
                        net_err = e.strerror or str(e)
                    seq += 1
                    next_send += send_period
                    if now - next_send > send_period:
                        next_send = now + send_period
            elif finder.probe(seq):
                seq += 1

            # Telemetry: from the main socket, plus answers to broadcast probes.
            incoming = []
            while True:
                try:
                    data, addr = sock.recvfrom(256)
                except (BlockingIOError, InterruptedError):
                    break
                except OSError:
                    break          # e.g. WinError 10054 (ICMP port unreachable) — ignore
                incoming.append((data, addr))
            incoming.extend(finder.drain_broadcast_replies())

            for data, addr in incoming:
                t = protocol.parse_telemetry(data)
                if t is None:
                    continue
                if not finder.locked:
                    finder.lock(addr[0])
                    gas_hold = True
                    last_tele_time = now
                    next_send = now
                    print(f"Found the car at {finder.ip} (via {finder.via}).", flush=True)
                    log("car_found", note=f"{finder.ip} via {finder.via}")
                elif addr[0] != finder.ip:
                    continue       # a stray reply from an old address
                try:
                    fwd.sendto(data, TELE_FORWARD)
                except OSError:
                    pass
                if now - last_tele_time > GAS_HOLD_GAP_S:
                    gas_hold = True
                tele, last_tele_time = t, now

                if logger:
                    t_ms = (now - t0) * 1000.0
                    gap = ((now - prev_tele_t) * 1000.0) if prev_tele_t is not None else 0.0
                    dlost = max(0, (t["lost"] - prev_lost) if prev_lost is not None else 0)
                    logger.write(t_ms, "tele", rssi=t["rssi"], pps=t["pps"], lost=t["lost"],
                                 dlost=dlost, link=int(t["link"]), drv=t["drv"], gear=t["gear"],
                                 tele_gap_ms=gap, send_jit_ms=last_send_jit,
                                 reset=t["reset"], heap=t["heap"], tx=t.get("tx", ""), esc=t["escOff"])
                    if prev_lost is not None and t["lost"] < prev_lost:
                        logger.write(t_ms, "car_reboot", rssi=t["rssi"], reset=t["reset"],
                                     heap=t["heap"], note=f"reset_reason={t['reset']}" + protocol.health_note(t))
                    if prev_reset is None or t["reset"] != prev_reset:
                        logger.write(t_ms, "boot_reason", reset=t["reset"], heap=t["heap"],
                                     note=f"reset_reason={t['reset']}" + protocol.health_note(t))
                    if prev_link and not t["link"]:
                        logger.write(t_ms, "FAILSAFE_enter", rssi=t["rssi"], pps=t["pps"], lost=t["lost"])
                    elif prev_link is not None and not prev_link and t["link"]:
                        logger.write(t_ms, "failsafe_exit", rssi=t["rssi"], pps=t["pps"])
                    if dlost > 0:
                        logger.write(t_ms, "lost", rssi=t["rssi"], pps=t["pps"], lost=t["lost"], dlost=dlost)
                    if gap > 300:
                        logger.write(t_ms, "tele_gap", rssi=t["rssi"], tele_gap_ms=gap)
                    if gap > 1000:
                        logger.write(t_ms, "car_freeze", rssi=t["rssi"], tele_gap_ms=gap,
                                     note="telemetry froze >1s (car loop stall / WiFi)")
                    prev_lost, prev_link, prev_tele_t = t["lost"], t["link"], now
                    prev_reset = t["reset"]
                    stalled = False

            if finder.locked and not stalled and last_tele_time and now - last_tele_time > 0.5:
                stalled = True
                log("tele_stall", note=f"no telemetry {(now - last_tele_time) * 1000:.0f}ms")

            if finder.locked and now - last_tele_time > config.CAR_LOST_S:
                print(f"Lost the car at {finder.ip} (no telemetry for {config.CAR_LOST_S:.0f}s) "
                      f"— searching again (it may have a new IP).", flush=True)
                log("car_lost", note=finder.ip)
                finder.unlock()
                tele = None
                prev_lost = prev_link = prev_tele_t = None

            fresh = (now - last_tele_time) < 0.5
            live = bool(fresh and tele and tele["link"])
            if loss.step(now, live, tele["escOff"] if tele else 0):
                feel_msgs.put(("buzz", 0.6))              # feel it, even while looking at the road
            if feel[wheel_feel.LIVE] and not live and last_tele_time:
                commands.put(None)
            if now > road_until:
                feel[wheel_feel.ROAD] = 0
            if live and inp.gear and inp.gear != feel[wheel_feel.GEAR]:
                feel_msgs.put(("gear", 1))
            feel[wheel_feel.LIVE], feel[wheel_feel.GEAR] = live, inp.gear
            feel[wheel_feel.POWER] = tele["escOff"] if live else 0

            if now >= next_status:            # tell the stream server what's going on
                next_status = now + 1.0
                status = {
                    "type": "car",
                    "state": ("live" if live else
                              "failsafe" if fresh and tele else
                              "connecting" if finder.locked else "searching"),
                    "ip": finder.ip, "via": finder.via,
                    "wheel": wheel_ok and input_fresh, "wheelInfo": wheel_info,
                    "wheelStuck": input_ever_fresh and not input_fresh,
                    "notice": "Lift off the gas to continue" if gas_hold and wheel_ok and input_fresh else notice,
                    "gear": inp.gear, "rssi": tele["rssi"] if live else 0,
                    "netError": net_err,
                    "search": None if finder.locked else finder.describe_search(),
                }
                forward(status)

            if now < live_until and now >= next_live:
                next_live = now + 0.05
                forward({"type": "live", "steer": raw[0], "gas": raw[1], "out": list(fields)})

            if LAUNCHER_MODE:
                driving = finder.locked and fresh and wheel_ok and input_fresh and not net_err
                period = STATUS_PERIOD_S if driving else SEARCH_PERIOD_S
                if now - last_line_t >= period:
                    last_line_t = now
                    print(status_line(finder, inp, tele, fresh, wheel_ok, input_fresh, net_err),
                          flush=True)
            elif now >= next_draw:
                render(finder, inp, tele, fresh, wheel_ok, input_fresh, net_err)
                next_draw = now + 1.0 / REFRESH_HZ

            time.sleep(0.001)
    except KeyboardInterrupt:
        pass
    finally:
        print("Stopping. Sending neutral.", flush=True)
        if finder.ip:
            for _ in range(3):
                try:
                    sock.sendto(protocol.pack_neutral(seq, protocol.FLAG_BYE), (finder.ip, config.CAR_UDP_PORT))
                except OSError:
                    pass
                seq += 1
        feel[wheel_feel.STOP] = 1
        if worker.is_alive():
            worker.terminate()
            worker.join(1.0)
        feeler.join(2.0)                 # the wheel is back to normal now
        finder.close()
        sock.close()
        fwd.close()
        if logger is not None:
            log("stop")
            logger.close()
            print(f"Log saved: {logger.path}")
        if winmm is not None:
            try:
                winmm.timeEndPeriod(1)
            except Exception:
                pass


if __name__ == "__main__":
    main()

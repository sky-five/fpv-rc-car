"""
Turns raw controller state into car commands, using a mapping learned by the setup
wizard (setup_wizard.py) and saved in .rccar/controls.json.

One profile per wheel; the first profile whose devices are all plugged in is used, so
switching between wheels needs no re-setup. A Fanatec ClubSport V2.5 with paddles and a
Logitech G29 with H-shifter work out of the box (built-in profiles).

Safety rules that live here:
  * a pedal that hasn't moved since it was plugged in counts as released
  * always start in neutral; any unplug or freeze goes back to neutral
  * leaving neutral (to 1 or R1) needs the gas released first
"""

import json
import os
import time

from . import config, fanatec, protocol, settings

PATH = os.path.join(config.STATE_DIR, "controls.json")

PEDAL_DEADZONE = 0.04      # ignore the first 4% of travel (sensor noise)
PEDAL_FULL = 0.96          # count 96% of travel as fully pressed
GAS_LIFTED = 0.08          # below this the gas counts as released
SHIFT_DEBOUNCE_S = 0.06

# Everything a wheel button can do besides driving. Acted on by stream_server.py.
ACTIONS = {
    "neutral": "Stop: neutral", "cruise": "Hold this speed", "look_back": "Look back (hold)", "slow": "Slow mode",
    "limit_down": "Speed limit down", "limit_up": "Speed limit up",
    "zoom_in": "Zoom in", "zoom_out": "Zoom out", "recentre": "Reset the view", "lens": "Next camera lens",
    "headlights": "Headlights", "horn": "Horn", "menu": "Quick menu", "legend": "Show the button guide",
    "guides": "Guide lines", "hud": "Hide dashboard", "photo": "Take a photo", "record": "Record video",
}
NAV = {"nav_left": (-1, 0), "nav_right": (1, 0), "nav_up": (0, 1), "nav_down": (0, -1)}
# Reverse gear -> the setting with its power. Below about 25 % this car's motor doesn't turn.
REVERSE = {6: "reverse_slow", 7: "reverse_fast"}
LOOK_DEADZONE = 0.15


def clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


# --- profiles on disk -----------------------------------------------------------------

def load_profiles():
    try:
        with open(PATH, encoding="utf-8") as f:
            data = json.load(f)
        return [p for p in data.get("profiles", []) if isinstance(p, dict) and "steer" in p]
    except (OSError, ValueError, AttributeError):
        return []


def save_profile(profile):
    """Put this profile first, replacing an older one for the same wheel."""
    others = [p for p in load_profiles() if p["steer"]["dev"] != profile["steer"]["dev"]]
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    tmp = PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"version": 1, "profiles": [profile] + others}, f, indent=2)
    os.replace(tmp, PATH)      # never leave a half-written file behind


def _parts(profile):
    """Every binding in a profile that must be present to drive (label, device key)."""
    out = [("wheel", profile["steer"]["dev"]), ("gas pedal", profile["gas"]["dev"]),
           ("brake pedal", profile["brake"]["dev"])]
    s = profile["shift"]
    if s["mode"] == "paddles":
        out += [("paddles", s["up"]["dev"]), ("paddles", s["down"]["dev"])]
    else:
        out.append(("shifter", s["dev"]))
    return out


def missing_parts(profile, devs):
    seen = []
    for label, key in _parts(profile):
        if key not in devs and label not in seen:
            seen.append(label)
    return seen


# ClubSport Formula rim, button numbers from its manual (the pictures are in rccar/web/wheel.js).
_FORMULA = {"photo": 1, "look_back": 2, "legend": 3, "record": 4, "headlights": 7, "cruise": 8, "guides": 9,
            "horn": 10, "slow": 11, "lens": 12, "neutral": 22, "limit_down": 23, "limit_up": 24,
            "menu": 25, "recentre": 26}


def is_fanatec(dev):
    return "fanatec" in dev.name.lower() and "wheel base" in dev.name.lower()


def fanatec_profile(devs):
    """Built-in mapping for a ClubSport V2.5 base with pedals plugged into it.

    Same numbers Assetto Corsa learned for this rig. The base shows up twice under one
    name; the one with 8 axes has the wheel and pedals. A quarter turn (of 900 degrees)
    each way is full steering.
    """
    base = next((d for d in devs.values() if "clubsport wheel base" in d.name.lower()
                 and len(d.axes) == 8), None)
    if base is None:
        return None
    k = base.key
    return {
        "name": base.name,
        "steer": {"dev": k, "axis": 0, "left": -0.2, "center": 0.0, "right": 0.2},
        "gas": {"dev": k, "axis": 1, "rest": 1.0, "full": -0.96},
        "brake": {"dev": k, "axis": 5, "rest": 1.0, "full": -0.6},
        "shift": {"mode": "paddles", "up": {"dev": k, "btn": 4}, "down": {"dev": k, "btn": 5}},
        "trim": {"left": {"dev": k, "hat": 0, "dir": [-1, 0]},
                 "right": {"dev": k, "hat": 0, "dir": [1, 0]}, "reset": None},
        "buttons": {**{a: {"dev": k, "btn": n - 1} for a, n in _FORMULA.items() if n <= len(base.buttons)},
                    "zoom_in": {"dev": k, "hat": 0, "dir": [0, 1]},
                    "zoom_out": {"dev": k, "hat": 0, "dir": [0, -1]}},
        "look": {"dev": k, "x": 2, "y": 3, "flip": True},      # the left thumb stick; its left is positive
    }


def g29_profile(devs):
    """Built-in mapping for the original Logitech G29 + H-shifter."""
    wheel = next((d for d in devs.values() if "driving force" in d.name.lower()), None)
    if wheel is None or len(wheel.axes) < 3 or len(wheel.buttons) < 19:
        return None
    k = wheel.key
    return {
        "name": wheel.name,
        "steer": {"dev": k, "axis": 0, "left": -0.98, "center": -0.016, "right": 0.95},
        "gas": {"dev": k, "axis": 1, "rest": 1.0, "full": -1.0},
        "brake": {"dev": k, "axis": 2, "rest": 1.0, "full": -1.0},
        "shift": {"mode": "h", "dev": k,
                  "gates": {"12": 1, "13": 2, "14": 3, "15": 4, "16": 5, "17": 6, "18": 7}},
        "trim": {"left": {"dev": k, "hat": 0, "dir": [-1, 0]},
                 "right": {"dev": k, "hat": 0, "dir": [1, 0]},
                 "reset": {"dev": k, "hat": 0, "dir": [0, -1]}},
    }


def builtin_profile(devs):
    return fanatec_profile(devs) or g29_profile(devs)


def lock_degrees(profile, devs, s):
    """How far a Fanatec base should let the wheel turn, end to end, so that it stops exactly
    where the car's steering stops. NORMAL_RANGE = leave it alone (any other wheel)."""
    d = devs.get(profile["steer"]["dev"])
    if d is None or not is_fanatec(d) or not s["wheel_stop"]:
        return fanatec.NORMAL_RANGE
    b = profile["steer"]
    full = abs(b["right"] - b["left"]) / 2 * fanatec.NORMAL_RANGE / (s["steer_sens"] / 100)
    return int(clamp(full, fanatec.MIN_RANGE, fanatec.NORMAL_RANGE))


def describe(b, devs):
    """Human name of a binding for the Controls page."""
    if not b:
        return ""
    if "axis" in b:
        text = f"Axis {b['axis'] + 1}"
    elif "hat" in b:
        text = "D-pad " + {(-1, 0): "left", (1, 0): "right", (0, 1): "up", (0, -1): "down"}[tuple(b["dir"])]
    else:
        text = f"Button {b['btn'] + 1}"
    return text if b["dev"] in devs else text + " (unplugged)"


def bindings(p):
    """action -> binding, for every remappable control in a profile."""
    s, trim, extra = p["shift"], p.get("trim") or {}, p.get("buttons") or {}
    out = {"steer": p["steer"], "gas": p["gas"], "brake": p["brake"], "up": s.get("up"), "down": s.get("down")}
    out.update({"trim_" + k: trim.get(k) for k in ("left", "right", "reset")})
    out.update({k: extra.get(k) for k in ACTIONS})
    return out


def from_bindings(b, name, shift=None, look=None):
    """The reverse of bindings(). shift: keep this shifter if no paddles are bound."""
    if b.get("up") and b.get("down"):
        shift = {"mode": "paddles", "up": b["up"], "down": b["down"]}
    s = b["steer"]
    return {"name": name, "steer": {k: s[k] for k in ("dev", "axis", "left", "center", "right")},
            "gas": b["gas"], "brake": b["brake"], "shift": shift, "look": look,
            "trim": {k: b.get("trim_" + k) for k in ("left", "right", "reset")},
            "buttons": {k: b.get(k) for k in ACTIONS}}


def choose_profile(devs, profiles):
    """Returns (profile or None, problem text or "", needs_setup)."""
    for p in profiles:
        if not missing_parts(p, devs):
            return p, "", False
    builtin = builtin_profile(devs)
    if builtin:
        return builtin, "", False
    if not devs:
        return None, "Wheel is off or unplugged.", False
    if not profiles:
        if any(d.axes for d in devs.values()):
            return None, "New wheel: it needs a one-time setup.", True
        return None, "Wheel is off or unplugged.", False
    p = min(profiles, key=lambda p: len(missing_parts(p, devs)))
    gone = missing_parts(p, devs)
    if "wheel" in gone:
        return None, "Wheel is off or unplugged.", False
    return None, f"Can't see the {' and '.join(gone)}. Check the cable.", False


# --- reading values --------------------------------------------------------------------

def read_pedal(b, devs):
    """0..1. Untouched since plug-in = released (see Dev.first)."""
    if not b:
        return 0.0
    d = devs.get(b["dev"])
    if d is None or not d.moved(b["axis"]):
        return 0.0
    v = (d.axes[b["axis"]] - b["rest"]) / (b["full"] - b["rest"])
    return clamp((v - PEDAL_DEADZONE) / (PEDAL_FULL - PEDAL_DEADZONE), 0.0, 1.0)


def read_steer(b, devs, sens=1.0):
    """-1 (left) .. +1 (right), before tuning."""
    d = devs.get(b["dev"])
    if d is None or not d.moved(b["axis"]):
        return 0.0
    v, c = d.axes[b["axis"]], b["center"]
    to_left = (v - c) * (b["left"] - c) > 0
    end = b["left"] if to_left else b["right"]
    out = clamp((v - c) / (end - c) * sens, 0.0, 1.0)
    return -out if to_left else out


def tune_steer(x, s):
    dz, e = s["steer_deadzone"] / 100, s["steer_expo"] / 100
    m = clamp((abs(x) - dz) / (1.0 - dz), 0.0, 1.0)
    m = ((1 - e) * m + e * m ** 3) * s["steer_limit"] / 100
    return -m if (x < 0) != s["steer_invert"] else m


def tune_gas(x, s):
    return {"gentle": 0.4 * x + 0.6 * x ** 3, "sharp": x ** 0.6}.get(s["throttle_curve"], x)


def read_button(b, devs):
    if not b:
        return False
    d = devs.get(b["dev"])
    if d is None:
        return False
    if "hat" in b:
        if b["hat"] >= len(d.hats):
            return False
        h, want = d.hats[b["hat"]], b["dir"]
        return (want[0] != 0 and h[0] == want[0]) or (want[1] != 0 and h[1] == want[1])
    return b["btn"] < len(d.buttons) and d.buttons[b["btn"]]


def keyboard_fields(k, s):
    """Backup when there is no wheel: arrow keys on the laptop. k: steer -1..1, gas -1..1, brake 0/1."""
    try:
        steer, gas = clamp(float(k.get("steer", 0)), -1, 1), clamp(float(k.get("gas", 0)), -1, 1)
    except (TypeError, ValueError):
        steer = gas = 0.0
    if k.get("brake"):
        return (int(tune_steer(steer, s) * 1000), 0, int(s["brake_strength"] * 10), 0, 6 if gas < 0 else 1, 0)
    limit = s["reverse_slow"] if gas < 0 else min(s["slow_speed"], s["top_speed"])
    return (int(tune_steer(steer, s) * 1000), int(gas * limit * 10), 0, 0, 6 if gas < 0 else 1 if gas else 0, 0)


class Gearbox:
    """Sequential gears for paddles: R2 <- R1 <- N -> 1 -> 2 -> 3 -> 4 -> 5, or R N D."""

    def __init__(self):
        self.gear = 0

    @staticmethod
    def sequence(s):
        return [6, 0, 5] if s["gearbox"] == "auto" else [7, 6, 0, 1, 2, 3, 4, 5]

    def shift(self, step, gas, s):
        """step +1/-1. Returns a message for the driver if the shift was refused."""
        seq = self.sequence(s)
        if self.gear not in seq:             # the gearbox setting changed under us
            self.gear = 0
        i = seq.index(self.gear) + step
        if not 0 <= i < len(seq):
            return ""
        if self.gear == 0 and gas > GAS_LIFTED and s["lift_to_shift"]:
            return "Lift off the gas to leave neutral"
        self.gear = seq[i]
        return ""


class Mapper:
    """A profile + its live state (gear, paddle edges, throttle ramp)."""

    def __init__(self, profile, clock=time.monotonic, values=None):
        self.p = profile
        self.clock = clock
        self.s = values or dict(settings.DEFAULTS)
        self.box = Gearbox()
        self.prev = None                 # (up, down) last time; None = just (re)started
        self.last_edge = {"up": -1.0, "down": -1.0}
        self.held = None                 # action buttons currently down
        self.actions = []                # (action, pressed) since last asked
        self.cruise_pressed = False
        self.menu = False                # quick menu open: the D-pad steers the menu, not the trim
        self.look = (0.0, 0.0)           # thumb stick, right and down positive
        self.power, self.power_t = 0.0, clock()
        self.cruise = None               # (gear, power) while holding a speed
        self.raw = (0.0, 0.0)            # steering and gas before tuning, for display
        self.notice = ""
        self.notice_until = 0.0

    def _say(self, text, now):
        if text:
            self.notice, self.notice_until = text, now + 2.0

    def _gear(self, devs, gas, now):
        s = self.p["shift"]
        if s["mode"] == "h":
            d = devs[s["dev"]]
            for btn, gear in s["gates"].items():
                if int(btn) < len(d.buttons) and d.buttons[int(btn)]:
                    return gear
            return 0
        up, down = read_button(s["up"], devs), read_button(s["down"], devs)
        if self.prev is None:
            self.prev = (up, down)       # a paddle held at start-up is not a shift
        was_up, was_down = self.prev
        self.prev = (up, down)
        if up and down:
            self.box.gear = 0            # both paddles together = neutral, always
            return 0
        for name, is_on, was_on, step in (("up", up, was_up, 1), ("down", down, was_down, -1)):
            if is_on and not was_on and now - self.last_edge[name] > SHIFT_DEBOUNCE_S:
                self._say(self.box.shift(step, gas, self.s), now)
            if is_on != was_on:
                self.last_edge[name] = now
        if self.box.gear not in self.box.sequence(self.s):
            self.box.gear = 0
        return self.box.gear

    def _buttons(self, devs):
        extra = self.p.get("buttons") or {}
        held = {a for a in ACTIONS if not (self.menu and "hat" in (extra.get(a) or ()))
                and read_button(extra.get(a), devs)}
        if self.menu:
            pad = self.p["steer"]["dev"]
            held |= {a for a, d in NAV.items() if read_button({"dev": pad, "hat": 0, "dir": d}, devs)}
        if self.held is not None:
            for a in held ^ self.held:
                if a == "cruise":
                    self.cruise_pressed = self.cruise_pressed or a in held
                else:
                    self.actions.append((a, a in held))
        self.held = held
        return held

    def take_actions(self):
        out, self.actions = self.actions, []
        return out

    def _cruise(self, gear, power, brake, now):
        """Hold the power of this moment. Brake, a gear change, neutral or the button again ends it."""
        pressed, self.cruise_pressed = self.cruise_pressed, False
        if self.cruise and (pressed or brake > 0.05 or gear != self.cruise[0]):
            self.cruise = None
            self._say("Speed hold off", now)
        elif pressed and 1 <= gear <= 5 and power > 0.03:
            self.cruise = (gear, power)
        elif pressed:
            self._say("Speed hold: drive forward first", now)
        return max(power, min(self.cruise[1], self.power_limit(gear))) if self.cruise else power

    def _look(self, devs):
        b = self.p.get("look")
        d = devs.get(b["dev"]) if b else None

        def axis(a):
            v = d.axes[a] if a < len(d.axes) and d.moved(a) else 0.0
            return 0.0 if abs(v) < LOOK_DEADZONE else clamp((abs(v) - LOOK_DEADZONE) / 0.8, 0, 1) * (1 if v > 0 else -1)
        right = -1 if b and b.get("flip") else 1
        self.look = (round(axis(b["x"]) * right, 2) + 0.0, round(axis(b["y"]), 2)) if d else (0.0, 0.0)

    def power_limit(self, gear):
        """The most power this gear may use, 0..1."""
        s = self.s
        if gear in REVERSE:
            return s[REVERSE[gear]] / 100
        top = min(s["top_speed"], s["slow_speed"]) if s["slow_mode"] else s["top_speed"]
        return top / 100 * gear / 5

    def _ramp(self, want, now):
        """Limit how fast power builds up; releasing the gas always acts at once."""
        ramp = self.s["throttle_ramp"]
        dt, self.power_t = max(0.0, now - self.power_t), now
        self.power = min(want, self.power + dt / ramp) if ramp else want
        return self.power

    def read(self, devs):
        """(steer, drive, brake, 0, gear, flags) as packet integers. drive = exact motor power."""
        now, s = self.clock(), self.s
        gas = read_pedal(self.p["gas"], devs)
        gear = self._gear(devs, gas, now)
        if "neutral" in self._buttons(devs) and self.p["shift"]["mode"] == "paddles":
            gear = self.box.gear = 0
        if gear == 0:
            drive = self._ramp(0.0, now)
            if gas > 0.3 and now >= self.notice_until:
                self._say("Neutral: right paddle to go" if self.p["shift"]["mode"] == "paddles"
                          else "Neutral: pick a gear", now)
        else:
            drive = self._ramp(tune_gas(gas, s), now) * self.power_limit(gear)
            if gear in protocol.REVERSE_GEARS:
                drive = -drive
        brake = read_pedal(self.p["brake"], devs)
        drive = self._cruise(gear, drive, brake, now)
        steer = read_steer(self.p["steer"], devs, s["steer_sens"] / 100)
        self.raw = (steer, gas)
        self._look(devs)
        trim = {} if self.menu else self.p.get("trim") or {}
        flags = ((protocol.FLAG_TRIM_L if read_button(trim.get("left"), devs) else 0)
                 | (protocol.FLAG_TRIM_R if read_button(trim.get("right"), devs) else 0)
                 | (protocol.FLAG_TRIM_RST if read_button(trim.get("reset"), devs) else 0))
        return (int(round(tune_steer(steer, s) * 1000)), int(round(drive * 1000)),
                int(round(brake * s["brake_strength"] * 10)), 0, gear, flags)

    def current_notice(self):
        return self.notice if self.clock() < self.notice_until else ""

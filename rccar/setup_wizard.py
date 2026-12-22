"""
"Pull this, press that": learns any wheel in about a minute. No axis numbers.

Pure logic: feed() it controller state many times a second, send it commands from the
cockpit page, and render state(). It runs inside the wheel process (wheel_reader.py);
the car is held at neutral the whole time.

Paddles are learned first, so they can confirm the steering steps without letting go
of the wheel.
"""

import time

from . import controls

STEPS = {
    "up": ("Pull the RIGHT paddle", "This will be gear up."),
    "down": ("Pull the LEFT paddle", "This will be gear down."),
    "left": ("Turn the wheel LEFT, hold it, and pull a paddle",
             "Turn as far as you want for full steering on the car. A quarter turn (90°) feels "
             "good; you don't need to go to the end stop."),
    "right": ("Now turn RIGHT the same amount, hold it, and pull a paddle", ""),
    "center": ("Straighten the wheel and pull a paddle", ""),
    "gas": ("Press the GAS all the way down, then let go", ""),
    "brake": ("Press the BRAKE hard, then let go", "As hard as you'd brake while driving."),
    "handbrake": ("Pull the HANDBRAKE all the way, then let go", "No handbrake? Pull a paddle to skip."),
    "trim_left": ("Press a button for TRIM LEFT",
                  "Trim fixes a car that drifts to one side. The D-pad works well. Pull a paddle to skip."),
    "trim_right": ("Press a button for TRIM RIGHT", "Pull a paddle to skip."),
    "trim_reset": ("Press a button for TRIM RESET", "Pull a paddle to skip."),
    "neutral": ("Press a button for NEUTRAL", "Jumps straight to neutral from any gear."),
    "look_back": ("Press a button for LOOK BACK", "Hold it to see behind the car."),
    "headlights": ("Press a button for HEADLIGHTS", "Turns the phone's flash on and off."),
    "hud": ("Press a button for HIDE DASHBOARD", ""),
    "test": ("Try it out", "Press the gas and the brake once each, then save. "
                           "The car won't move during setup."),
}
FULL = ["up", "down", "left", "right", "center", "gas", "brake", "handbrake",
        "trim_left", "trim_right", "trim_reset", "test"]
OPTIONAL = {"handbrake", "trim_left", "trim_right", "trim_reset"}
BUTTONS = {"up", "down", "trim_left", "trim_right", "trim_reset", *controls.ACTIONS}
STEERING = {"left", "right", "center"}

MIN_STEER_TURN = 0.04      # of the axis range -1..1, each way
MIN_PEDAL_TRAVEL = {"gas": 0.3, "brake": 0.15, "handbrake": 0.3}
SETTLED_S = 0.4


class Wizard:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.active = False
        self.result = None         # finished profile, for the caller to save
        self.current = None        # the profile in use, kept up to date by the caller
        self.devs = {}
        self.plan = FULL
        self._reset()

    def _reset(self):
        self.i = 0
        self.bound = {}
        if self.plan is not FULL and self.current:
            self.bound = {k: v for k, v in controls.bindings(self.current).items() if v}
        self.error = ""
        self.mapper = None
        self.gas_candidates = {}
        self.prev = None
        self._begin_step()

    @property
    def step(self):
        return self.plan[self.i]

    # --- commands from the page ----------------------------------------------------------
    def command(self, cmd):
        """start | learn:<control> | clear:<control> | confirm | back | skip | restart |
        cancel | save"""
        verb, _, what = cmd.partition(":")
        if verb == "start":
            self.plan = FULL
            self.active, self.result = True, None
            self._reset()
        elif verb == "learn" and self.current:
            plan = ["left", "right", "center"] if what == "steer" else [what]
            if all(p in STEPS and p != "test" for p in plan):
                self.plan = plan
                self.active, self.result = True, None
                self._reset()
        elif verb == "clear" and self.current and not self.active:
            if what in OPTIONAL or what in controls.ACTIONS:
                b = controls.bindings(self.current)
                b[what] = None
                self.result = controls.from_bindings(b, self.current["name"], self.current["shift"])
        elif not self.active:
            return
        elif verb == "cancel":
            self.active = False
        elif verb == "restart":
            self._reset()
        elif verb == "confirm" and self.step in STEERING:
            getattr(self, "_do_" + self.step)([], True, self.clock())
        elif verb == "back" and self.i > 0:
            self._go(self.i - 1)
        elif verb == "skip" and self.step in OPTIONAL and self.plan is FULL:
            self._skip()
        elif verb == "save" and self.step == "test" and self.can_save():
            self.result = self.profile()
            self.active = False

    def _go(self, i):
        self.i, self.error = i, ""
        self._begin_step()

    def _next(self):
        if self.i + 1 < len(self.plan):
            self._go(self.i + 1)
        else:                      # re-learned a single control: done
            self.result = self.profile()
            self.active = False

    def _skip(self):
        if self.step.startswith("trim"):
            for k in ("trim_left", "trim_right", "trim_reset"):
                self.bound.pop(k, None)          # all three or none
            self._go(self.plan.index("test"))
        else:
            self.bound.pop(self.step, None)
            self._next()

    def _begin_step(self):
        self.track = {}            # (dev, axis) -> movement seen during this step
        self.alive = None
        self.fields = (0, 0, 0, 0, 0, 0)
        self.at_rest = False
        self.seen = {"gas": False, "brake": False}
        if self.step == "test":
            self.mapper = controls.Mapper(self.profile(), self.clock)

    # --- input ------------------------------------------------------------------------------
    def feed(self, devs):
        if not self.active:
            return
        self.devs = devs
        now = self.clock()
        pressed = self._pressed(devs)
        self._track_axes(devs, now)
        if self.bound.get("up"):
            paddle = any(p == self.bound.get(k) for p in pressed for k in ("up", "down"))
        else:
            paddle = bool(pressed) and self.step in STEERING     # no paddles: any button
        if self.step in BUTTONS:
            self._do_button(pressed, paddle)
        else:
            getattr(self, "_do_" + self.step)(pressed, paddle, now)

    def _pressed(self, devs):
        """Buttons / d-pad directions that just went down, device with most buttons first
        (a Fanatec base can report one press on both of its controllers)."""
        cur = {}
        for d in devs.values():
            for b, on in enumerate(d.buttons):
                if on:
                    cur[(d.key, "btn", b)] = {"dev": d.key, "btn": b}
            for h, (x, y) in enumerate(d.hats):
                if x:
                    cur[(d.key, "hat", h, x, 0)] = {"dev": d.key, "hat": h, "dir": [x, 0]}
                if y:
                    cur[(d.key, "hat", h, 0, y)] = {"dev": d.key, "hat": h, "dir": [0, y]}
        before, self.prev = self.prev, set(cur)
        if before is None:
            return []              # things already held down don't count
        new = [v for k, v in cur.items() if k not in before]
        return sorted(new, key=lambda b: -len(devs[b["dev"]].buttons))

    def _track_axes(self, devs, now):
        if self.alive is None:     # axes that had already moved before this step
            self.alive = {(d.key, a) for d in devs.values() for a in d.first}
        for d in devs.values():
            for a, v in enumerate(d.axes):
                if not d.moved(a):
                    continue
                t = self.track.get((d.key, a))
                if t is None:
                    # First sight in this step. If the axis only just came alive, its first
                    # reported value is closer to "at rest" than the current one.
                    start = v if (d.key, a) in self.alive else d.first[a]
                    t = self.track[(d.key, a)] = {"start": start, "min": min(v, start),
                                                  "max": max(v, start), "last": v, "t": now}
                t["min"], t["max"] = min(t["min"], v), max(t["max"], v)
                if abs(v - t["last"]) > 0.01:
                    t["last"], t["t"] = v, now

    # --- steps ---------------------------------------------------------------------------------
    def _do_button(self, pressed, paddle):
        if not pressed:
            return
        step, new = self.step, pressed[0]
        if paddle and step.startswith("trim") and self.plan is FULL:
            self._skip()
            return
        clash = next((k for k in BUTTONS if k != step and self.bound.get(k) == new), None)
        if clash in ("up", "down"):
            self.error = ("That's the same paddle. Pull the LEFT one." if step == "down" else
                          "That's a gear paddle. Pick another button.")
            return
        if clash and self.plan is FULL:
            self.error = "That button is already used. Pick another one."
            return
        if clash:
            self.bound.pop(clash)        # re-learning one control: it takes the button over
        self.bound[step] = new
        self._next()

    def _do_left(self, pressed, paddle, now):
        if not paddle:
            return
        best = max(self.track.items(), default=None,
                   key=lambda kv: abs(kv[1]["last"] - kv[1]["start"]))
        if best is None or abs(best[1]["last"] - best[1]["start"]) < MIN_STEER_TURN:
            self.error = "Didn't see the wheel turn. Turn it further, then pull a paddle."
            return
        (dev, axis), t = best
        self.bound["steer"] = {"dev": dev, "axis": axis, "left": self.devs[dev].axes[axis],
                               "start": t["start"]}
        self._next()

    def _steer_value(self):
        s = self.bound["steer"]
        d = self.devs.get(s["dev"])
        return d.axes[s["axis"]] if d else None

    def _do_right(self, pressed, paddle, now):
        if not paddle:
            return
        s, v = self.bound["steer"], self._steer_value()
        if v is None:
            return
        if (v - s["start"]) * (s["left"] - s["start"]) >= 0 or abs(v - s["start"]) < MIN_STEER_TURN:
            self.error = "That isn't to the right of centre. Turn RIGHT, then pull a paddle."
            return
        s["right"] = v
        self._next()

    def _do_center(self, pressed, paddle, now):
        if not paddle:
            return
        s, v = self.bound["steer"], self._steer_value()
        if v is None:
            return
        pos = (v - s["left"]) / (s["right"] - s["left"])
        if not 0.25 <= pos <= 0.75:
            self.error = "That's not near the middle. Straighten the wheel, then pull a paddle."
            return
        s["center"] = v
        self._next()

    def _taken(self, *names):
        return {(self.bound[n]["dev"], self.bound[n]["axis"]) for n in names if self.bound.get(n)}

    def _pedal(self, name, taken, now):
        """An axis that travelled away and came back. Returns (key, track) or None."""
        moving = {k: t for k, t in self.track.items() if k not in taken
                  and t["max"] - t["min"] >= MIN_PEDAL_TRAVEL[name]}
        if not moving:
            return None
        key, t = max(moving.items(), key=lambda kv: kv[1]["max"] - kv[1]["min"])
        travel = t["max"] - t["min"]
        if abs(t["last"] - t["start"]) > 0.15 * travel or now - t["t"] < SETTLED_S:
            return None            # still pressed or still moving
        return key, t, moving

    @staticmethod
    def _binding(key, t, reach):
        rest = t["last"]
        far = t["max"] if t["max"] - rest > rest - t["min"] else t["min"]
        return {"dev": key[0], "axis": key[1], "rest": rest, "full": rest + (far - rest) * reach}

    def _do_gas(self, pressed, paddle, now):
        others = () if self.plan is FULL else ("brake", "handbrake")
        hit = self._pedal("gas", self._taken("steer", *others), now)
        if hit:
            key, t, moving = hit
            self.bound["gas"] = self._binding(key, t, 0.98)
            self.gas_candidates = {k: self._binding(k, m, 0.98) for k, m in moving.items()}
            self._next()

    def _do_brake(self, pressed, paddle, now):
        # Fanatec bases also report a "combined pedals" axis that BOTH pedals move. If gas
        # got bound to an axis the brake moves too, use its other candidate; never bind the
        # brake to an axis the gas moved.
        gas_key = (self.bound["gas"]["dev"], self.bound["gas"]["axis"])
        shared = {k for k, t in self.track.items() if k in self.gas_candidates
                  and t["max"] - t["min"] >= MIN_PEDAL_TRAVEL["brake"]}
        hit = self._pedal("brake", self._taken("steer", "gas") | set(self.gas_candidates)
                          | (set() if self.plan is FULL else self._taken("handbrake")), now)
        if hit:
            if gas_key in shared:
                other = [b for k, b in self.gas_candidates.items() if k not in shared]
                if not other:
                    self.error = "The gas moved too. Press ONLY the brake."
                    self._begin_step()
                    return
                self.bound["gas"] = other[0]
            key, t, _ = hit
            self.bound["brake"] = self._binding(key, t, 0.9)   # full brake without straining
            self._next()
        elif shared and all(now - self.track[k]["t"] > 1.5 for k in shared):
            self.error = ("Only saw a pedal axis shared with the gas. If you pressed the gas, "
                          "press the BRAKE instead.")

    def _do_handbrake(self, pressed, paddle, now):
        if paddle and self.plan is FULL:
            self._skip()
            return
        hit = self._pedal("handbrake", self._taken("steer", "gas", "brake")
                          | set(self.gas_candidates), now)
        if hit:
            self.bound["handbrake"] = self._binding(hit[0], hit[1], 0.98)
            self._next()

    def _do_test(self, pressed, paddle, now):
        _, _, brake, _, _, _ = self.fields = self.mapper.read(self.devs)
        gas = controls.read_pedal(self.bound["gas"], self.devs)
        self.seen["gas"] = self.seen["gas"] or gas > 0.8
        self.seen["brake"] = self.seen["brake"] or brake > 600
        self.at_rest = gas == 0 and brake == 0

    # --- output ---------------------------------------------------------------------------------
    def can_save(self):
        return self.seen["gas"] and self.seen["brake"] and self.at_rest

    def profile(self):
        wheel = self.devs.get(self.bound["steer"]["dev"])
        return controls.from_bindings(self.bound, wheel.name if wheel else "wheel",
                                      self.current["shift"] if self.current else None)

    def state(self):
        """What the setup page shows."""
        if not self.active:
            return {"type": "setup", "active": False}
        sid = self.step
        title, hint = STEPS[sid]
        out = {"type": "setup", "active": True, "step": sid, "i": self.i, "n": len(self.plan),
               "full": self.plan is FULL, "canConfirm": sid in STEERING,
               "title": title, "hint": hint, "error": self.error, "canSkip": sid in OPTIONAL and self.plan is FULL,
               "canSave": sid == "test" and self.can_save(),
               "devices": [d.name for d in self.devs.values()]}
        travel = max((t["max"] - t["min"] for k, t in self.track.items()
                      if k not in (self._taken("steer") if sid in MIN_PEDAL_TRAVEL else ())),
                     default=0.0)
        out["movement"] = round(min(1.0, travel / 2.0), 3)
        if self.plan is not FULL:
            out["hint"] = hint.replace(" Pull a paddle to skip.", "").replace("Pull a paddle to skip.", "") \
                .replace("No handbrake? ", "")
        if sid == "test":
            st, _, br, hb, gear, flags = self.fields
            out["live"] = {"steer": st / 1000, "brake": br / 1000, "handbrake": hb / 1000,
                           "gas": controls.read_pedal(self.bound["gas"], self.devs),
                           "gear": gear, "trim": flags, "gasOk": self.seen["gas"],
                           "brakeOk": self.seen["brake"], "notice": self.mapper.current_notice()}
        return out

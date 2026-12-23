"""
How full is the car's battery? Nothing in the car can measure it, so this counts what it uses:
a little all the time, much more when the motor works. It's an estimate, and is shown as one.

It starts counting when you say "I charged the car", and corrects itself: if the car starts cutting
out before the count reaches empty the battery is smaller than thought, and if it carries on after
that it's bigger.
"""

import json
import os
import time

from . import config

PATH = os.path.join(config.STATE_DIR, "battery.json")
IDLE_A, FULL_A = 0.25, 8.0          # electronics; the motor on top of that at full power
POWER_ON, BROWNOUT = 1, 9           # reset reasons
CUT_OUT_S = 90                      # off and on again this soon wasn't somebody charging it


class CarBattery:
    def __init__(self, path=PATH):
        self.path = path
        self.d = {"used": 0.0, "learned": 1.0, "known": False, "up": 0, "seen": 0.0}
        try:
            with open(path, encoding="utf-8") as f:
                self.d.update({k: v for k, v in json.load(f).items() if k in self.d})
        except (OSError, ValueError, AttributeError):
            pass
        self.last = None                # monotonic time of the last packet
        self.amps = IDLE_A * 2          # recent average
        self.cuts = []                  # when it restarted without being asked
        self.saved = 0.0

    def update(self, t, now=None, wall=None):
        """One telemetry packet (10 a second)."""
        now = time.monotonic() if now is None else now
        wall = time.time() if wall is None else wall
        up, gap = t.get("up", 0), None if self.last is None else now - self.last
        if gap is None or gap > 1 or up < self.d["up"]:         # it was away, or it restarted
            restarted = up < self.d["up"]
            self.d["used"] += IDLE_A * max(0, up if restarted else min(up - self.d["up"], 6 * 3600)) / 3.6
            away = wall - self.d["seen"] - up
            if restarted and (t.get("reset") == BROWNOUT or t.get("reset") == POWER_ON and away < CUT_OUT_S):
                self.cuts.append(wall)
        else:
            motor = abs(t.get("escOff", 0)) / 500 if t.get("drv") in (1, 4) else 0
            amps = IDLE_A + FULL_A * motor
            self.d["used"] += amps * gap / 3.6
            self.amps += (amps - self.amps) * min(1, gap / 120)
        self.last = now
        self.d["up"], self.d["seen"] = up, wall
        self.cuts = [c for c in self.cuts if wall - c < 600]
        if now - self.saved > 30:
            self.save()

    @property
    def weak(self):
        """It keeps switching off by itself: empty, whatever the count says."""
        return len(self.cuts) >= 2

    def charged(self, size):
        if self.d["known"] and self.weak and self.d["used"] > size * 0.2:
            self.d["learned"] = max(0.2, min(4.0, self.d["used"] / size))
        self.d.update(used=0.0, known=True)
        self.cuts = []
        self.save()

    def status(self, size):
        full = size * self.d["learned"]
        if self.d["known"] and not self.weak and self.d["used"] > full * 0.95:
            self.d["learned"] = self.d["used"] / 0.95 / size         # still going: it's bigger than we thought
            full = size * self.d["learned"]
        left = max(0.0, full - self.d["used"])
        return {"known": self.d["known"], "weak": self.weak,
                "percent": 0 if self.weak else round(left / full * 20) * 5,
                "minutes": round(left / self.amps * 0.06 / 5) * 5}

    def save(self):
        self.saved = self.last or 0.0
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.d, f)
            os.replace(tmp, self.path)
        except OSError:
            pass

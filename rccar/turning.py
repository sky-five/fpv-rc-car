"""
Learns how tightly the car really turns, for the guide lines.

The phone in the car feels how fast it turns (w, rad/s) and how hard it is pulled towards the
inside of the bend (a, m/s2). On a circle a = w * w * radius, so every steady bend gives the
radius. With the wheel only part of the way round the circle is wider by that much.
"""

from collections import deque
from statistics import median

MIN_STEER = 0.3            # gentler bends say little
MIN_TURN = 0.8             # rad/s: slower than this the pull drowns in the bumps
STEADY = 0.15              # the wheel must hold still
ENOUGH, EVERY = 12, 6      # half seconds of steady bend before the first answer, and between answers


class TurnLearner:
    def __init__(self):
        self.steer = deque(maxlen=8)          # the last 0.8 s, -1..1
        self.gear = 0
        self.radii = deque(maxlen=60)
        self.fresh = 0

    def telemetry(self, t):
        self.gear = t["gear"] if t.get("link") else 0
        if not self.gear:
            self.steer.clear()
        else:
            self.steer.append(t["steer"] / 1000)

    def bend(self, w, a):
        """w: how fast it turns. a: pull to the right, negative to the left. Returns the radius
        of the tightest circle in metres (middle of the rear axle) when there is news, else None."""
        s = self.steer
        if len(s) < s.maxlen or max(s) - min(s) > STEADY or w < MIN_TURN:
            return None
        mean = sum(s) / len(s)
        if abs(mean) < MIN_STEER:
            return None
        self.radii.append(a * mean / (w * w))                # noise may make one negative; the median copes
        self.fresh += 1
        if len(self.radii) < ENOUGH or self.fresh < EVERY:
            return None
        self.fresh = 0
        r = median(self.radii)
        return r if 0.1 < r < 5 else None

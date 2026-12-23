"""
What the driver feels and sees on a Fanatec wheel: it stops where the car's steering stops,
pulls back to straight, shakes when something is wrong, shows the gear on its little display
and the motor power on its rev lights.

Runs as its own small process that outlives a crash of the app: whatever happens, the wheel
goes back to normal within a moment, so games never notice RC Car was here.
"""

import multiprocessing
import queue
import signal
import time

from . import fanatec, protocol

# Slots of the shared array (plain ints, written by one side only).
WANT, HAVE, GEAR, POWER, LIVE, FORCE, STOP, ROAD, ROAD_FEEL = range(9)      # ROAD: how rough it is right now, 0..100
SIZE = 9

OPEN_EVERY_S = 2.0         # looking for a wheel that is off
REPEAT_S = 3.0             # say everything again: a wheel that was switched off forgets it
BUZZ_HZ = 30
ROAD_MAX, KICK, HIT = 45, 40, 80      # of 127, at full road feel. Gentle: it must never fight the driver


def make_shared(ctx):
    a = ctx.Array("i", SIZE, lock=False)
    a[WANT] = a[HAVE] = fanatec.NORMAL_RANGE
    return a


class LossWarning:
    """Shake the wheel when the connection goes? Only while the car is really moving, and not over and over:
    with a shaky connection the wheel used to vibrate every few seconds, even with the car parked."""
    MOVED_S, AGAIN_S = 1.5, 15.0

    def __init__(self):
        self.live, self.moved, self.warned = False, -1e9, -1e9

    def step(self, now, live, power):
        lost, self.live = self.live and not live, live
        if live and abs(power) > 10:              # microseconds from neutral
            self.moved = now
        if not lost or now - self.moved > self.MOVED_S or now - self.warned < self.AGAIN_S:
            return False
        self.warned = now
        return True


class Feel:
    """Keeps one open base up to date, sending only what changed."""

    def __init__(self, base, shared):
        self.base, self.s = base, shared
        self.sent = {}                       # what -> (value, when)
        self.born = None
        self.buzz_until = self.show_until = 0.0
        self.kick_from, self.kick_s, self.kick = 0.0, 0.0, 0
        self.show = ""

    def _put(self, what, value, now, send):
        old = self.sent.get(what)
        if old is None or old[0] != value or now - old[1] > REPEAT_S:
            self.sent[what] = (value, now)
            send(value)

    def message(self, msg, now):
        kind, value = msg
        if kind == "buzz":
            self.buzz_until = now + value
        elif kind in ("gear", "hit"):        # there and back once, so the wheel ends up where it was
            size, self.kick_s = (KICK, 0.06) if kind == "gear" else (HIT * value, 0.16)
            self.kick_from, self.kick = now, round(size * self.s[ROAD_FEEL] / 100)
        elif kind == "show":
            self.show, self.show_until = str(value), now + 1.5

    def step(self, now):
        s, b = self.s, self.base
        want = s[WANT]
        self._put("range", want, now, b.range)
        s[HAVE] = want if b.ok else fanatec.NORMAL_RANGE

        live, power = bool(s[LIVE]), min(1.0, abs(s[POWER]) / 500)
        text = self.show if now < self.show_until else protocol.gear_name(s[GEAR]) if live else "---"
        self._put("text", text, now, b.display)
        blink = 9 if int(now * 3) % 2 else 0
        self._put("lights", round(power * 9) if live else blink, now, b.lights)

        # Comes in over a second and a half: the wheel must never jerk by itself.
        if self.born is None:
            self.born = now
        force = s[FORCE] / 100 * round(min(1.0, (now - self.born) / 1.5), 1)
        self._put("spring", (force, round(power, 1)), now, lambda v: b.spring(*v))
        # Only the base's own spring centres the wheel. Pushing from here as well, depending on where
        # the wheel is, arrives too late and makes it vibrate around the middle (tried 2026-12-23).
        shake = 0
        if now < self.buzz_until and force:
            shake = round((25 + 45 * force) * (1 if int(now * BUZZ_HZ * 2) % 2 else -1))
        elif live and self.kick and now - self.kick_from < self.kick_s:
            shake = self.kick if now - self.kick_from < self.kick_s / 2 else -self.kick
        elif live and s[GEAR] and s[ROAD] and s[ROAD_FEEL]:
            # A rumble of equal pushes both ways. How strong depends on the road only, never on the wheel's position.
            shake = round(ROAD_MAX * s[ROAD] / 100 * s[ROAD_FEEL] / 100) * (1 if int(now * BUZZ_HZ * 2) % 2 else -1)
        self._put("push", shake, now, b.push)
        return b.ok

    def restore(self):
        self.s[HAVE] = fanatec.NORMAL_RANGE
        self.base.normal()
        self.base.close()


def run(shared, messages):
    for sig in ("SIGINT", "SIGBREAK"):
        if hasattr(signal, sig):
            signal.signal(getattr(signal, sig), signal.SIG_IGN)
    parent = multiprocessing.parent_process()
    feel, next_open = None, 0.0
    try:
        while not shared[STOP] and (parent is None or parent.is_alive()):
            now = time.monotonic()
            if feel is None and now >= next_open:
                next_open = now + OPEN_EVERY_S
                base = fanatec.open_base()
                feel = Feel(base, shared) if base else None
            while True:
                try:
                    msg = messages.get_nowait()
                except queue.Empty:
                    break
                if feel:
                    feel.message(msg, now)
            if feel and not feel.step(now):          # switched off or unplugged
                feel.base.close()
                feel, shared[HAVE] = None, fanatec.NORMAL_RANGE
            time.sleep(0.015 if feel else 0.1)
    finally:
        if feel:
            feel.restore()

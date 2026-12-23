"""
Game controllers as plain data, so the mapping code (controls.py, setup_wizard.py)
never touches pygame and can be tested without hardware.

A device is identified by its GUID plus its axis/button/hat counts: a Fanatec base
shows up as TWO controllers with the same name, and only the counts tell them apart.
"""

import os

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
# The cockpit window has the focus, not us.
os.environ.setdefault("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", "1")


class Dev:
    """One controller's current state."""

    def __init__(self, key, name, axes, buttons, hats):
        self.key = key
        self.name = name
        self.axes = [0.0] * axes
        self.buttons = [False] * buttons
        self.hats = [(0, 0)] * hats
        # axis -> first value the hardware actually reported. Until an axis has moved,
        # SDL returns a placeholder 0.0, which on a pedal means HALF PRESSED.
        self.first = {}

    def moved(self, axis):
        return axis in self.first


class PygameDevices:
    def __init__(self):
        import pygame
        self.pg = pygame
        pygame.init()
        pygame.joystick.init()
        self.devs = {}          # key -> Dev
        self._js = {}           # key -> pygame Joystick
        self._first = {}        # (instance id, axis) -> first reported value
        self.scale = {}         # key -> factor for its steering axis (see wheel_feel.py)
        self._rescan()

    def _rescan(self):
        pg = self.pg
        js, devs = {}, {}
        for i in range(pg.joystick.get_count()):
            try:
                j = pg.joystick.Joystick(i)
                base = f"{j.get_guid()}|{j.get_numaxes()}|{j.get_numbuttons()}|{j.get_numhats()}"
                key, n = base, 2
                while key in devs:
                    key, n = f"{base}#{n}", n + 1
                devs[key] = Dev(key, j.get_name(), j.get_numaxes(), j.get_numbuttons(), j.get_numhats())
                js[key] = j
            except pg.error:
                continue        # unplugged while we were looking
        self.devs, self._js = devs, js

    def poll(self):
        """Update all devices. Returns True if something was plugged in or removed."""
        pg, changed = self.pg, False
        for ev in pg.event.get():
            if ev.type == pg.JOYAXISMOTION:
                self._first.setdefault((ev.instance_id, ev.axis), ev.value)
            elif ev.type in (pg.JOYDEVICEADDED, pg.JOYDEVICEREMOVED):
                changed = True
        if changed:
            self._rescan()
        for key, j in list(self._js.items()):
            d = self.devs[key]
            try:
                iid = j.get_instance_id()
                for a in range(len(d.axes)):
                    d.axes[a] = j.get_axis(a)
                    if a not in d.first and (iid, a) in self._first:
                        d.first[a] = self._first[(iid, a)]
                if key in self.scale and d.axes:
                    d.axes[0] *= self.scale[key]
                d.buttons = [bool(j.get_button(b)) for b in range(len(d.buttons))]
                d.hats = [tuple(j.get_hat(h)) for h in range(len(d.hats))]
            except pg.error:
                self.devs.pop(key, None)
                self._js.pop(key, None)
                changed = True
        return changed


def open_devices():
    """The real controllers, or a scripted fake one for tests (RC_FAKE_WHEEL=file.json)."""
    fake = os.environ.get("RC_FAKE_WHEEL")
    if fake:
        from tests.fake_wheel import FileDevices
        return FileDevices(fake)
    return PygameDevices()

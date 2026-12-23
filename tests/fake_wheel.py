"""Scripted controllers for tests: no hardware, no pygame.

FileDevices re-reads a JSON file: [{"key","name","axes":[..],"buttons":n,"hats":n,
"down":[btn..],"hat":[x,y],"moved":[axis..]}], so another process can "drive" it.
"""
import json
import os

from rccar.devices import Dev


def make(key="base|7|19|1", name="FANATEC ClubSport Wheel Base V2.5", axes=7, buttons=19, hats=1):
    return Dev(key, name, axes, buttons, hats)


def set_axis(dev, axis, value):
    dev.axes[axis] = value
    dev.first.setdefault(axis, value)


class FileDevices:
    def __init__(self, path):
        self.path, self.devs, self._mtime = path, {}, None
        self.scale = {}              # ignored: the file always speaks in 900 degrees

    def poll(self):
        try:
            m = os.stat(self.path).st_mtime_ns
            if m == self._mtime:
                return False
            with open(self.path, encoding="utf-8") as f:
                rows = json.load(f)
            self._mtime = m
        except (OSError, ValueError):
            return False
        old, self.devs = self.devs, {}
        for r in rows:
            d = old.get(r["key"]) or Dev(r["key"], r["name"], len(r["axes"]), r["buttons"], r["hats"])
            for a, v in enumerate(r["axes"]):
                if a in r["moved"]:
                    set_axis(d, a, v)
            d.buttons = [b in r["down"] for b in range(r["buttons"])]
            d.hats = [tuple(r["hat"])] * r["hats"]
            self.devs[r["key"]] = d
        return set(old) != set(self.devs)

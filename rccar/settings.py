"""
Every user setting in one table. The cockpit's Settings screen is generated from it, so
adding a line here adds the control to the page. Saved in .rccar/settings.json.

Changes apply live: the stream server owns the file and forwards new values to the wheel
reader (driving), the cockpit (picture, HUD, sound) and the phone (camera).
"""

import json
import os

from . import config

PATH = os.path.join(config.STATE_DIR, "settings.json")


def _slider(key, label, default, lo, hi, step, unit, help=""):
    return {"key": key, "label": label, "type": "slider", "default": default,
            "min": lo, "max": hi, "step": step, "unit": unit, "help": help}


def _toggle(key, label, default, help=""):
    return {"key": key, "label": label, "type": "toggle", "default": default, "help": help}


def _choice(key, label, default, options, help=""):
    return {"key": key, "label": label, "type": "choice", "default": default,
            "options": [{"value": v, "label": t} for v, t in options], "help": help}


SCHEMA = [
    {"tab": "driving", "title": "Speed", "items": [
        _slider("top_speed", "Top speed", 100, 10, 100, 5, "%", "Limits every forward gear."),
        _slider("reverse_slow", "Reverse R1", 35, 20, 100, 5, "%", "Slow, for parking. Too low and the motor won't turn."),
        _slider("reverse_fast", "Reverse R2", 50, 20, 100, 5, "%", "The faster reverse gear."),
        _toggle("slow_mode", "Slow mode", False, "A quick speed limit you can switch from the wheel."),
        _slider("slow_speed", "Slow mode speed", 40, 10, 80, 5, "%"),
        _choice("throttle_curve", "Gas pedal feel", "normal",
                [("gentle", "Gentle"), ("normal", "Normal"), ("sharp", "Sharp")],
                "Gentle gives finer control at low speed."),
        _slider("throttle_ramp", "Smooth acceleration", 0, 0, 2, 0.1, "s",
                "Time to reach full power. 0 = instant. Letting go always cuts power at once."),
    ]},
    {"tab": "driving", "title": "Steering", "items": [
        _slider("steer_sens", "Steering sensitivity", 100, 40, 300, 10, "%",
                "Higher = less turning of the wheel for the same steering on the car."),
        _slider("steer_limit", "Maximum steering", 100, 30, 100, 5, "%",
                "Lower it if the car flips or spins in tight turns."),
        _slider("steer_expo", "Calm centre", 0, 0, 100, 5, "%",
                "Softer around straight ahead, same full lock."),
        _slider("steer_deadzone", "Centre deadzone", 3, 0, 15, 1, "%",
                "Raise it if the car wanders when you aren't steering."),
        _toggle("steer_invert", "Reverse steering direction", False),
    ]},
    {"tab": "driving", "title": "Feel in the wheel (Fanatec)", "items": [
        _toggle("wheel_stop", "Wheel stops where the car's steering stops", True,
                "Only while RC Car runs. Your games and their Fanatec profiles stay as they are."),
        _slider("wheel_force", "Force", 50, 0, 100, 5, "%",
                "Pulls the wheel back to straight, firmer at speed, and shakes when something is wrong."),
        _slider("road_feel", "Road feel", 40, 0, 100, 5, "%",
                "Bumps and knocks, felt by the phone in the car, and a small kick when you change gear. 0 is off."),
    ]},
    {"tab": "driving", "title": "Brakes", "items": [
        _slider("brake_strength", "Brake strength", 100, 10, 100, 5, "%"),
    ]},
    {"tab": "driving", "title": "Gears", "items": [
        _choice("gearbox", "Gearbox", "manual",
                [("manual", "5 gears"), ("auto", "Simple: R - N - D")],
                "5 gears also has two reverse gears. Simple has one each way."),
        _toggle("lift_to_shift", "Must lift the gas to leave neutral", True,
                "Safety: stops the car taking off when you select a gear."),
        _toggle("keys", "Arrow keys drive when the wheel is off", True,
                "Up, down, left, right, and space to brake. At slow mode speed."),
    ]},
    {"tab": "video", "title": "Camera on the car", "items": [
        _choice("quality", "Quality", "720",
                [("480", "480p"), ("720", "720p"), ("1080", "1080p")],
                "Lower is smoother when the signal is weak."),
        _choice("fps", "Frame rate", "30", [("30", "30 fps"), ("60", "60 fps")],
                "60 only works if the phone's camera supports it."),
        _toggle("reverse_camera", "Rear view in reverse", True,
                "Switches to the phone's selfie camera when you select reverse."),
        _toggle("headlights", "Headlights (phone flash)", False,
                "In reverse the phone's screen turns bright white, so you can see behind the car."),
        _toggle("auto_lights", "Headlights by themselves in the dark", False),
        _slider("zoom", "Zoom", 1, 0.5, 5, 0.1, "x"),
    ]},
    {"tab": "video", "title": "Picture on this screen", "items": [
        _choice("rotation", "Rotate", "0", [("0", "0°"), ("90", "90°"), ("180", "180°"), ("270", "270°")]),
        _choice("fit", "Fill the screen", "fill", [("fill", "Fill (crop edges)"), ("fit", "Show everything")]),
        _toggle("mirror", "Mirror left/right", False),
        _slider("brightness", "Brightness", 100, 50, 200, 5, "%"),
        _slider("contrast", "Contrast", 100, 50, 200, 5, "%"),
        _toggle("look_flip", "Swap left and right when looking around", False),
    ]},
    {"tab": "video", "title": "Guide lines", "items": [
        _toggle("guides", "Guide lines", False, "Shows where the car will go, like a parking camera."),
        _slider("guide_height", "Camera height", 20, 3, 80, 1, "cm", "From the floor to the phone's camera."),
        _slider("guide_width", "Car width", 20, 5, 80, 1, "cm", "Outside of the wheels."),
        _toggle("guide_learn", "Learn how tightly the car turns", True,
                "Measured by the phone while you drive bends. Sets the next slider by itself."),
        _slider("guide_turn", "Tightest circle", 250, 30, 1000, 10, "cm",
                "How wide a full circle is with the wheel turned all the way. Lines bend too much: raise it."),
        _slider("guide_tilt", "Move the lines up or down", 0, -20, 20, 0.5, "°"),
    ]},
    {"tab": "display", "title": "Dashboard", "items": [
        _toggle("hud", "Show dashboard", True),
        _slider("hud_size", "Size", 100, 60, 200, 10, "%"),
        _slider("hud_opacity", "Opacity", 100, 20, 100, 5, "%"),
        _toggle("hud_gear", "Gear", True),
        _toggle("hud_bars", "Steering and pedal bars", True),
        _toggle("hud_signal", "Signal and video info", True),
        _toggle("hud_battery", "Batteries", True),
        _choice("accent", "Colour", "blue",
                [("blue", "Blue"), ("amber", "Amber"), ("green", "Green"), ("red", "Red"), ("white", "White")]),
    ]},
    {"tab": "display", "title": "Sound", "items": [
        _slider("engine_volume", "Engine sound", 0, 0, 100, 5, "%"),
        _choice("chime", "Warning sound", "gong",
                [("gong", "Soft gong"), ("notes", "Three notes"), ("bell", "Seat-belt bell"), ("beep", "Beep"), ("off", "Off")],
                "Once, when the car is lost or something needs you. Pick one to hear it."),
        _slider("chime_volume", "Warning volume", 40, 5, 100, 5, "%"),
        _choice("horn", "Horn (from the phone)", "car",
                [("car", "Car"), ("truck", "Truck"), ("siren", "Police siren"), ("cucaracha", "La Cucaracha"), ("clown", "Clown"), ("laser", "Laser")],
                "Loud enough? Use the volume buttons on the phone."),
        _toggle("voice", "Say warnings out loud", True, "Low battery, weak signal, lost connection."),
    ]},
    {"tab": "display", "title": "The car's battery", "items": [
        _slider("battery_mah", "Battery size", 1500, 300, 8000, 100, "mAh",
                "Printed on the battery. The car can't measure its battery, so this app counts what it uses. "
                "Press \"I charged the car\" on the start screen after charging."),
    ]},
    {"tab": "display", "title": "Window", "items": [
        _toggle("fullscreen", "Start in fullscreen", False, "Takes effect next time. F11 switches any time."),
    ]},
    {"tab": "connection", "title": "Laptop hotspot", "items": [
        _toggle("hotspot", "Start this laptop's hotspot automatically", False,
                "For when the car and phone connect straight to the laptop. "
                "Uses the name and password from Windows Settings, Mobile hotspot."),
    ]},
    {"tab": "connection", "title": "Advanced", "items": [
        {"key": "car_ip", "label": "Car address", "type": "text", "default": "",
         "placeholder": "automatic",
         "help": "Leave empty: the car is found automatically. Only fill in if it never is."},
    ]},
]

PRESETS = {
    "beginner": {"label": "Beginner", "help": "Slow and forgiving", "values": {
        "top_speed": 35, "reverse_slow": 35, "reverse_fast": 40, "throttle_curve": "gentle", "throttle_ramp": 0.8,
        "steer_expo": 40, "steer_limit": 80}},
    "normal": {"label": "Normal", "help": "Everyday driving", "values": {
        "top_speed": 100, "reverse_slow": 35, "reverse_fast": 50, "throttle_curve": "normal", "throttle_ramp": 0,
        "steer_expo": 0, "steer_limit": 100}},
    "sport": {"label": "Sport", "help": "Fast reactions", "values": {
        "top_speed": 100, "reverse_slow": 40, "reverse_fast": 70, "throttle_curve": "sharp", "throttle_ramp": 0,
        "steer_expo": 0, "steer_limit": 100}},
}

ITEMS = {i["key"]: i for g in SCHEMA for i in g["items"]}
DEFAULTS = {k: i["default"] for k, i in ITEMS.items()}


def _valid_ip(v):
    parts = v.split(".")
    return len(parts) == 4 and all(p.isdigit() and int(p) < 256 for p in parts)


def clean(key, value):
    """A safe value for this setting; raises ValueError for nonsense."""
    item = ITEMS.get(key)
    if item is None:
        raise ValueError(f"unknown setting {key!r}")
    t = item["type"]
    if t == "toggle":
        if not isinstance(value, bool):
            raise ValueError(f"{key} must be on or off")
        return value
    if t == "choice":
        if value not in [o["value"] for o in item["options"]]:
            raise ValueError(f"{key}: not one of the options")
        return value
    if t == "text":
        value = str(value).strip()
        if value and not _valid_ip(value):
            raise ValueError("That isn't an address like 192.168.2.118")
        return value
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        raise ValueError(f"{key} must be a number")
    return round(min(item["max"], max(item["min"], value)), 3)


def load():
    values = dict(DEFAULTS)
    try:
        with open(PATH, encoding="utf-8") as f:
            for k, v in json.load(f).items():
                try:
                    values[k] = clean(k, v)
                except ValueError:
                    pass                # from another version: keep the default
    except (OSError, ValueError, AttributeError):
        pass
    return values


def save(values):
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    tmp = PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(values, f, indent=2)
    os.replace(tmp, PATH)

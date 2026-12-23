"""
Talks to a Fanatec ClubSport base directly: steering range, force feedback, the little
display and the rev lights on the rim. Nothing is stored in the wheel, in the Fanatec app or in any game profile:
these are the same live commands a game sends, and NORMAL_RANGE puts the wheel back.

Commands from the open-source Linux driver (github.com/gotzl/hid-fanatecff).
"""

import os
import sys

VENDOR = "vid_0eb7"
# Bases whose range works this way. Newer direct-drive bases use another method.
BASES = ("pid_0001", "pid_0004", "pid_0005", "pid_0e03", "pid_0011", "pid_0197")
NORMAL_RANGE = 900         # ClubSport V2.5 on "AUTO": what every game expects to find
MIN_RANGE = 90
LEDS = 9

_SEG = {" ": 0, "-": 64, "_": 8, "0": 63, "1": 6, "2": 91, "3": 79, "4": 102, "5": 109, "6": 125,
        "7": 7, "8": 127, "9": 103, "n": 84, "r": 80, "o": 92, "f": 113, "s": 109, "t": 120, "p": 115}


def segments(text):
    """Up to 3 characters, right-aligned; one character sits in the middle."""
    text = str(text).lower()[:3]
    text = f" {text} " if len(text) == 1 else text.rjust(3)
    return [_SEG.get(c, 0) for c in text]


def led_bits(n):
    """The first n of the 9 lights; the leftmost light is the highest bit."""
    n = max(0, min(LEDS, n))
    return ((1 << n) - 1) << (LEDS - n)


class Base:
    """The open base. Every call returns False (never raises) once the wheel is gone."""

    def __init__(self, write, close):
        self._write, self._close = write, close
        self.ok = True

    def send(self, *data):
        self.ok = self.ok and self._write(bytes([1, *data] + [0] * (7 - len(data))))
        return self.ok

    def range(self, degrees):
        d = int(max(MIN_RANGE, min(NORMAL_RANGE, degrees)))
        return self.send(0xF8, 0x81, d & 0xFF, d >> 8)

    def display(self, text):
        return self.send(0xF8, 0x09, 0x01, 0x02, *segments(text))

    def lights(self, n):
        b = led_bits(n)
        return self.send(0xF8, 0x09, 0x08, b >> 8, b & 0xFF)

    def spring(self, force, speed=0.0):
        """Pull back to straight. force and speed 0..1; firmer the faster the car goes."""
        if force <= 0:
            return self.send(0x13, 0x0B) and self.send(0x23, 0x0C, 0, 0, 0, 0, 0xFF)
        k = round(3 + 12 * force)
        clip = round(255 * min(1.0, force * (0.7 + 0.5 * speed)))
        d = round(1 + 4 * force)                         # damping, so it doesn't swing past straight
        return (self.send(0x11, 0x0B, 0x80, 0x80, k << 4 | k, 0, clip)
                and self.send(0x21, 0x0C, d, 0, d, 0, clip))

    def push(self, level):
        """Constant force, -127..127. 0 = off."""
        return self.send(0x01, 0x08, 0x80 + max(-127, min(127, level))) if level else self.send(0x03, 0x08)

    def normal(self):
        """Exactly as a game expects to find it."""
        return (self.push(0) and self.spring(0) and self.send(0xF3) and self.range(NORMAL_RANGE)
                and self.display("") and self.lights(0))

    def close(self):
        self.ok = False
        self._close()


def open_base():
    """A Base, or None if there isn't one we know how to talk to."""
    if os.environ.get("RC_FAKE_WHEEL"):                  # tests: write down what would be sent
        log = open(os.environ["RC_FAKE_WHEEL"] + ".sent", "a", buffering=1)
        return Base(lambda data: bool(log.write(data.hex() + "\n")), log.close)
    if sys.platform != "win32":
        return None
    try:
        path = next((p for p in _hid_paths() if VENDOR in p and any(b in p for b in BASES)
                     and ("&col01" in p or "&col" not in p)), None)
        return _open(path) if path else None
    except OSError:
        return None


# --- Windows plumbing ---------------------------------------------------------------------

def _hid_paths():
    import ctypes as C
    import ctypes.wintypes as W

    class GUID(C.Structure):
        _fields_ = [("a", W.DWORD), ("b", W.WORD), ("c", W.WORD), ("d", C.c_ubyte * 8)]

    class IFACE(C.Structure):
        _fields_ = [("cb", W.DWORD), ("g", GUID), ("flags", W.DWORD), ("res", C.c_void_p)]

    hid, sa = C.WinDLL("hid"), C.WinDLL("setupapi")
    hid.HidD_GetHidGuid.argtypes = [C.c_void_p]
    sa.SetupDiGetClassDevsW.restype = C.c_void_p
    sa.SetupDiGetClassDevsW.argtypes = [C.c_void_p, C.c_void_p, C.c_void_p, W.DWORD]
    sa.SetupDiEnumDeviceInterfaces.argtypes = [C.c_void_p, C.c_void_p, C.c_void_p, W.DWORD, C.c_void_p]
    sa.SetupDiGetDeviceInterfaceDetailW.argtypes = [C.c_void_p] * 3 + [W.DWORD, C.c_void_p, C.c_void_p]
    sa.SetupDiDestroyDeviceInfoList.argtypes = [C.c_void_p]
    guid = GUID()
    hid.HidD_GetHidGuid(C.byref(guid))
    h = sa.SetupDiGetClassDevsW(C.byref(guid), None, None, 0x12)     # present, with an interface
    out, i = [], 0
    while True:
        d = IFACE()
        d.cb = C.sizeof(d)
        if not sa.SetupDiEnumDeviceInterfaces(h, None, C.byref(guid), i, C.byref(d)):
            break
        i += 1
        need = W.DWORD()
        sa.SetupDiGetDeviceInterfaceDetailW(h, C.byref(d), None, 0, C.byref(need), None)
        buf = C.create_string_buffer(need.value or 8)
        C.cast(buf, C.POINTER(W.DWORD))[0] = 8 if C.sizeof(C.c_void_p) == 8 else 6
        if sa.SetupDiGetDeviceInterfaceDetailW(h, C.byref(d), buf, need, None, None):
            out.append(C.wstring_at(C.addressof(buf) + 4).lower())
    sa.SetupDiDestroyDeviceInfoList(h)
    return out


def _open(path):
    import ctypes as C
    import ctypes.wintypes as W
    k = C.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = C.c_void_p
    k.CreateFileW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, C.c_void_p, W.DWORD, W.DWORD, C.c_void_p]
    k.WriteFile.argtypes = [C.c_void_p, C.c_void_p, W.DWORD, C.c_void_p, C.c_void_p]
    k.CloseHandle.argtypes = [C.c_void_p]
    h = k.CreateFileW(path, 0x40000000, 3, None, 3, 0, None)          # write only, shared
    if h in (None, C.c_void_p(-1).value):
        return None

    def write(data):
        done = W.DWORD()
        return bool(k.WriteFile(h, data, len(data), C.byref(done), None))

    return Base(write, lambda: k.CloseHandle(h))

"""
The RC car app. Double-click "RC Car" on the desktop, or:

    python launch.py                 # app window; closing it stops everything
    python launch.py --console       # same, with live output in this terminal
    python launch.py --no-browser    # don't open the cockpit
    python launch.py --only server   # one component (or: --only reader)
    python launch.py --car-ip X      # try this car address first
    python launch.py --doctor        # find problems
    python launch.py --install       # (re)create the desktop + Start menu icons

Starts the stream server (rccar/stream_server.py) and the wheel reader
(rccar/wheel_reader.py), restarts either one if it crashes, and keeps the laptop awake.
Clicking the icon again restarts the app. Everything printed also goes to
.rccar/last-run.log.
"""
import argparse
import ctypes
import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)
from rccar import config, settings  # noqa: E402
from rccar.lifecycle import StopSignal, stop_file  # noqa: E402

WIN = sys.platform == "win32"
NO_WINDOW = subprocess.CREATE_NO_WINDOW if WIN else 0
EXIT_PORT_IN_USE, EXIT_QUIT, EXIT_RESTART = 3, 10, 11
RUN_FILE = os.path.join(config.STATE_DIR, "run.json")
LOG_FILE = os.path.join(config.STATE_DIR, "last-run.log")
NEEDS = {"aiohttp": "aiohttp", "cryptography": "cryptography", "pygame": "pygame-ce", "segno": "segno"}

# (tag, module, ANSI color)
CHILDREN = {
    "server": ("SERVER", "rccar.stream_server", "36"),   # cyan
    "reader": ("WHEEL", "rccar.wheel_reader", "33"),     # yellow
}

_lock = threading.Lock()
_log = None
_procs = {}


def emit(text):
    """To the terminal (if there is one) and to last-run.log."""
    with _lock:
        if sys.stdout is not None:
            try:
                sys.stdout.write(text + "\n")
                sys.stdout.flush()
            except OSError:
                pass
        if _log:
            _log.write(time.strftime("%H:%M:%S ") + re.sub(r"\033\[\d*m", "", text) + "\n")
            _log.flush()


def say(msg):
    emit(f"\033[1m[launch]\033[0m {msg}")


def alert(text):
    """Something the user must see, even with no terminal."""
    say(text)
    if WIN and sys.stdout is None:
        ctypes.windll.user32.MessageBoxW(None, text, "RC Car", 0x30 | 0x10000)   # warning, on top


# --- first run / repairs ---------------------------------------------------------------

def python_exe():
    """python.exe even when we run under pythonw.exe: that's the one Windows Firewall
    already lets the phone reach."""
    exe = os.path.join(os.path.dirname(sys.executable), "python.exe")
    return exe if WIN and os.path.exists(exe) else sys.executable


def missing_packages():
    return [pip for mod, pip in NEEDS.items() if importlib.util.find_spec(mod) is None]


def ensure_packages():
    """Reinstall Python packages if they've gone missing (e.g. Python was upgraded)."""
    gone = missing_packages()
    if not gone:
        return True
    say(f"Installing missing parts: {', '.join(gone)} ...")
    for req in ("requirements.lock", "requirements.txt"):     # known-good versions first
        subprocess.run([python_exe(), "-m", "pip", "install", "--user", "-r",
                        os.path.join(BASE_DIR, req)],
                       creationflags=subprocess.CREATE_NEW_CONSOLE if WIN and sys.stdout is None else 0)
        importlib.invalidate_caches()
        check = subprocess.run([python_exe(), "-c", "import " + ",".join(NEEDS)],
                               capture_output=True, creationflags=NO_WINDOW)
        if check.returncode == 0:
            return True
    alert("Some parts couldn't be installed. Check the internet connection and try again.\n\n"
          f"Missing: {', '.join(gone)}")
    return False


def install_shortcuts():
    """Desktop and Start menu icons."""
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    ps = """
$sh = New-Object -ComObject WScript.Shell
foreach ($dir in [Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs')) {
  $l = $sh.CreateShortcut((Join-Path $dir 'RC Car.lnk'))
  $l.TargetPath = $env:RC_PYW; $l.Arguments = '"' + $env:RC_LAUNCH + '"'
  $l.WorkingDirectory = $env:RC_DIR; $l.IconLocation = $env:RC_ICON
  $l.Description = 'Drive the RC car'; $l.Save(); $l.FullName
}"""
    env = dict(os.environ, RC_PYW=pyw, RC_LAUNCH=os.path.join(BASE_DIR, "launch.py"), RC_DIR=BASE_DIR,
               RC_ICON=os.path.join(config.WEB_DIR, "icon.ico"))
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], env=env, capture_output=True,
                       text=True, creationflags=NO_WINDOW)
    say("Icons created:\n" + r.stdout.strip() if r.returncode == 0 else "Couldn't create icons: " + r.stderr)
    return r.returncode


# --- one instance at a time --------------------------------------------------------------

def _start_time(pid):
    """Creation time of a live process, or None. Guards against reused process ids."""
    if not WIN:
        return None
    k = ctypes.windll.kernel32
    k.OpenProcess.restype = ctypes.c_void_p
    h = k.OpenProcess(0x1000, False, pid)             # QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        t = [ctypes.c_ulonglong() for _ in range(4)]
        code = ctypes.c_ulong()
        k.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))
        if code.value != 259 or not k.GetProcessTimes(ctypes.c_void_p(h), *map(ctypes.byref, t)):
            return None                               # 259 = still running
        return t[0].value
    finally:
        k.CloseHandle(ctypes.c_void_p(h))


def stop_previous():
    """Clicking the icon again restarts: ask the old copy to stop, insist if it won't."""
    try:
        with open(RUN_FILE, encoding="utf-8") as f:
            old = json.load(f)
        pid, started = int(old["pid"]), old["started"]
    except (OSError, ValueError, KeyError, TypeError):
        return
    if pid == os.getpid() or _start_time(pid) != started:
        return
    say("Already running: restarting it.")
    open(stop_file(pid), "w").close()
    deadline = time.time() + 6
    while time.time() < deadline and _start_time(pid) == started:
        time.sleep(0.1)
    if _start_time(pid) == started:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True,
                       creationflags=NO_WINDOW)
    _forget(stop_file(pid))


def _forget(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _port_busy(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def ports_free():
    """The ports can take a moment to come free after a restart."""
    for _ in range(15):
        busy = [p for p in (config.LOCAL_PORT, config.HTTPS_PORT) if _port_busy(p)]
        if not busy:
            return True
        time.sleep(0.2)
    alert(f"Another program is using port {busy[0]}, so the RC car app can't start.\n\n"
          "Restarting the laptop usually fixes this.")
    return False


# --- running ---------------------------------------------------------------------------------

def _pump(name, color, stream):
    for line in iter(stream.readline, ""):
        emit(f"\033[{color}m[{name}]\033[0m {line.rstrip()}")
    stream.close()


def start(key, extra_env):
    name, module, color = CHILDREN[key]
    env = dict(os.environ, **extra_env)
    env.update(PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8", RC_LAUNCHER="1",
               RC_LAUNCHER_PID=str(os.getpid()))
    proc = subprocess.Popen(
        [python_exe(), "-u", "-m", module], cwd=BASE_DIR, env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
        errors="replace", bufsize=1,
        creationflags=(NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP) if WIN else 0)
    threading.Thread(target=_pump, args=(name, color, proc.stdout), daemon=True).start()
    return proc


def stop_all(reason):
    """Children see the stop file and finish cleanly: the reader sends neutral first."""
    say(f"{reason}. Stopping...")
    open(stop_file(os.getpid()), "w").close()
    deadline = time.time() + 4
    for proc in _procs.values():
        try:
            proc.wait(timeout=max(0.0, deadline - time.time()))
        except subprocess.TimeoutExpired:
            say("A part didn't stop in time; closing it.")
            proc.kill()
    _forget(stop_file(os.getpid()))
    say("Stopped.")


def open_window(app_mode):
    """The cockpit as its own window (Edge or Chrome), else a normal browser tab."""
    url = f"http://127.0.0.1:{config.LOCAL_PORT}/"
    for _ in range(60):
        if _port_busy(config.LOCAL_PORT):
            break
        time.sleep(0.25)
    pf, pf86, local = (os.environ.get(v, "") for v in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"))
    browsers = [os.path.join(pf86, r"Microsoft\Edge\Application\msedge.exe"),
                os.path.join(pf, r"Microsoft\Edge\Application\msedge.exe"),
                os.path.join(pf, r"Google\Chrome\Application\chrome.exe"),
                os.path.join(local, r"Google\Chrome\Application\chrome.exe"), shutil.which("msedge")]
    exe = next((b for b in browsers if b and os.path.exists(b)), None)
    if app_mode and exe:
        size = "--start-fullscreen" if settings.load()["fullscreen"] else "--start-maximized"
        try:
            subprocess.Popen([exe, f"--app={url}", size,
                              f"--user-data-dir={os.path.join(config.STATE_DIR, 'browser')}",
                              "--no-first-run", "--no-default-browser-check", "--disable-sync",
                              "--autoplay-policy=no-user-gesture-required"])
            return
        except OSError as e:
            say(f"Couldn't open {exe}: {e}")
    webbrowser.open(url)


def keep_awake():
    """Steering isn't keyboard or mouse activity: without this the screen goes dark."""
    if WIN:
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x1 | 0x2)


def main():
    global _log
    ap = argparse.ArgumentParser(description="FPV RC car")
    ap.add_argument("--console", action="store_true", help="show live output here")
    ap.add_argument("--no-browser", action="store_true", help="don't open the cockpit")
    ap.add_argument("--only", choices=sorted(CHILDREN), help="run just one component")
    ap.add_argument("--car-ip", help="try this car address first (discovery still runs)")
    ap.add_argument("--doctor", action="store_true", help="find problems")
    ap.add_argument("--install", action="store_true", help="create desktop and Start menu icons")
    args = ap.parse_args()

    os.makedirs(config.STATE_DIR, exist_ok=True)
    if sys.stdout is not None:
        os.system("")  # enable ANSI escapes on classic Windows consoles
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    if args.install:
        return install_shortcuts() if ensure_packages() else 1
    if args.doctor:
        return subprocess.call([python_exe(), os.path.join(BASE_DIR, "tools", "doctor.py")])

    stop_previous()
    _log = open(LOG_FILE, "w", encoding="utf-8")
    say("RC car starting. Close the cockpit window (or press Ctrl+C here) to stop.")
    if not ensure_packages() or not ports_free():
        return 1
    with open(RUN_FILE, "w", encoding="utf-8") as f:
        json.dump({"pid": os.getpid(), "started": _start_time(os.getpid())}, f)
    _forget(stop_file(os.getpid()))
    keep_awake()

    keys = [args.only] if args.only else ["server", "reader"]
    app_mode = not args.no_browser and "server" in keys
    env = {"RC_CAR_IP": args.car_ip} if args.car_ip else {}
    if app_mode:
        env["RC_APP"] = "1"
    for key in keys:
        _procs[key] = start(key, env)
    if app_mode:
        threading.Thread(target=open_window, args=(True,), daemon=True).start()

    os.environ["RC_LAUNCHER_PID"] = str(os.getpid())
    asked = StopSignal()                 # a newer copy of the app wants our place
    crashes = {k: [] for k in keys}
    again = False
    try:
        while True:
            if asked.is_set():
                stop_all("Replaced by a new copy")
                break
            finished = False
            for key in keys:
                code = _procs[key].poll()
                if code is None:
                    continue
                name = CHILDREN[key][0]
                if code in (EXIT_QUIT, EXIT_RESTART):
                    again = code == EXIT_RESTART
                    stop_all("Restart requested" if again else "Window closed")
                    finished = True
                    break
                now = time.time()
                crashes[key] = [t for t in crashes[key] if now - t < 60] + [now]
                if code == EXIT_PORT_IN_USE or len(crashes[key]) > 5:
                    stop_all(f"{name} can't run")
                    alert(f"The {name.lower()} part keeps stopping.\n\nTry restarting the laptop. "
                          f"Details are in:\n{LOG_FILE}")
                    finished = True
                    break
                delay = min(10, 2 ** (len(crashes[key]) - 1))
                say(f"{name} stopped (code {code}); restarting in {delay}s...")
                time.sleep(delay)
                _procs[key] = start(key, env)
            if finished:
                break
            time.sleep(0.2)
    except KeyboardInterrupt:
        stop_all("Ctrl+C")
    _forget(RUN_FILE)
    if again:
        flags = subprocess.DETACHED_PROCESS if WIN and sys.stdout is None else 0
        subprocess.Popen([sys.executable, os.path.abspath(__file__)] + sys.argv[1:], cwd=BASE_DIR,
                         creationflags=flags)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:                       # never fail silently behind an icon
        import traceback
        emit(traceback.format_exc())
        alert(f"The RC car app hit a problem: {e}\n\nDetails are in:\n{LOG_FILE}")
        sys.exit(1)

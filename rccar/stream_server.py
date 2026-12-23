"""
Stream server: pages + WebRTC signaling + telemetry fan-out + settings.

  http://127.0.0.1:8480/         cockpit on this laptop (local only, no certificate needed)
  https://<laptop>:8443/phone    phone camera page (scan the QR code)
  https://<laptop>:8443/vr       Quest / WebXR cockpit (takes the video from the laptop page)
  /ws                            WebSocket: signaling relay, telemetry, status, commands
  /ca.crt                        local CA: install on the phone once to silence cert warnings

The video itself goes phone -> browser directly (WebRTC P2P); this server only brokers
the connection. Telemetry arrives from wheel_reader.py on 127.0.0.1:5055, and commands
(settings, setup wizard, trim) go back the same way.

Anything that changes how the car drives is accepted from this laptop only.

Run via launch.py, or standalone:  python -m rccar.stream_server
"""

import asyncio
import io
import json
import os
import re
import ssl
import subprocess
import sys
import time
from urllib.parse import urlsplit

try:
    import aiohttp
    from aiohttp import web, WSMsgType
    import segno
except ImportError as e:
    sys.exit(f"Missing dependency ({e.name}). Run:  pip install -r requirements.txt")

from . import battery, certs, config, hotspot, netinfo, protocol, settings, turning
from .lifecycle import StopSignal

EXIT_PORT_IN_USE = 3
EXIT_QUIT = 10              # the user closed the cockpit window or pressed Quit
EXIT_RESTART = 11
APP_MODE = os.environ.get("RC_APP") == "1"
WINDOW_GONE_S = 2.5           # app mode: stop this long after the cockpit window closes


# Wheel buttons that change a setting. action -> (setting, step, name, unit)
STEPS = {"limit_up": ("top_speed", 5, "Speed limit", "%"), "limit_down": ("top_speed", -5, "Speed limit", "%"),
         "zoom_in": ("zoom", 0.1, "Zoom", "x"), "zoom_out": ("zoom", -0.1, "Zoom", "x")}
SWITCHES = {"headlights": "headlights", "hud": "hud", "guides": "guides", "slow": "slow_mode"}
SWITCH_NAMES = {"headlights": "Headlights", "hud": "Dashboard", "guides": "Guide lines", "slow": "Slow mode"}
MEDIA_DIR = os.environ.get("RC_MEDIA_DIR") or os.path.join(os.path.expanduser("~"), "Videos", "RC Car")


class Hub:
    """Shared state: who's connected, what the car is doing."""

    def __init__(self):
        self.clients = set()
        self.roles = {"phone": None, "viewer": None}
        self.addrs = {}
        self.car = None                # latest status from wheel_reader
        self.car_seen = 0.0
        self.phone_urls = []           # [(url, iface label)] best first
        self._printed_url = None
        self.values = settings.load()
        self.reader = None             # (sendto function, address) of wheel_reader
        self.hotspot = ""              # why the laptop hotspot isn't on, if it should be
        self.exit_code = None
        self.stop = asyncio.Event()
        self.camcaps = {}                  # the phone's lenses and which one is in use
        self.tilt = None                   # how the phone's camera is tilted
        self.turns = turning.TurnLearner()
        self.battery = battery.CarBattery()
        self.gear = 0
        self.repeat = {}                   # wheel button held down -> its repeating task

    def open_menu(self, is_open):
        """The quick menu borrows the wheel's D-pad while it's open."""
        self.to_reader({"type": "menu", "open": is_open})

    def finish(self, code):
        if self.exit_code is None:
            self.exit_code = code
        self.stop.set()

    def to_reader(self, obj):
        if self.reader:
            send, addr = self.reader
            send(json.dumps(obj).encode(), addr)

    async def change_settings(self, changes):
        """Validate, save, and tell everyone who cares."""
        self.values.update({k: settings.clean(k, v) for k, v in changes.items()})
        settings.save(self.values)
        self.to_reader({"type": "settings", "values": self.values})
        await self.broadcast({"type": "settings", "values": self.values})

    async def on_action(self, action, down):
        """A wheel button that isn't about driving."""
        old = self.repeat.pop(action, None)
        if old:
            old.cancel()
        if action == "look_back":
            await self.send_to("phone", {"type": "lookback", "down": down})
        elif action == "horn":
            await self.send_to("phone", {"type": "horn", "down": down})
        elif action in STEPS:
            if down:
                self.repeat[action] = asyncio.create_task(self.keep_stepping(action))
        elif down and action in SWITCHES:
            on = not self.values[SWITCHES[action]]
            await self.change_settings({SWITCHES[action]: on})
            await self.say(f"{SWITCH_NAMES[action]} {'on' if on else 'off'}")
        elif down and action == "lens":
            await self.next_lens()
        else:                                     # menu, photo, record...: the cockpit page does it
            await self.send_to("viewer", {"type": "wheelbutton", "action": action, "down": down})

    async def keep_stepping(self, action):
        """One step per press; holding the button keeps going."""
        key, step, name, unit = STEPS[action]
        wait = 0.4
        while True:
            value = settings.clean(key, round(self.values[key] + step, 2))
            await self.change_settings({key: value})
            await self.say(f"{name} {value:g}{unit}")
            if key == "top_speed":
                self.to_reader({"type": "show", "text": f"{value:g}"})
            await asyncio.sleep(wait)
            wait = 0.12

    async def next_lens(self):
        lenses = self.camcaps.get("lenses") or []
        if len(lenses) > 1:
            ids = [x["id"] for x in lenses]
            now = self.camcaps.get("lens")
            new = lenses[(ids.index(now) + 1) % len(ids) if now in ids else 0]
            await self.send_to("phone", {"type": "cam", "lens": new["id"]})
            await self.say(f"Lens: {new.get('name') or 'next'}")

    async def on_telemetry(self, t):
        """To the screens. The phone only needs to know the gear: every message costs battery."""
        self.battery.update(t)
        self.turns.telemetry(t)
        phone = self.roles["phone"]
        for ws in [w for w in self.clients if w is not phone]:
            await self.send(ws, t)
        if t["gear"] != self.gear:
            self.gear = t["gear"]
            await self.tell_gear()

    async def on_bend(self, w, a):
        radius = self.turns.bend(w, a) if self.values["guide_learn"] else None
        if radius is None:
            return
        circle = settings.clean("guide_turn", round(radius * 200 + self.values["guide_width"], -1))
        if abs(circle - self.values["guide_turn"]) > self.values["guide_turn"] * 0.05:
            print(f"[guide] measured: the car's tightest circle is {circle:.0f} cm", flush=True)
            await self.change_settings({"guide_turn": circle})

    async def tell_gear(self):
        await self.send_to("phone", {"type": "gear", "gear": self.gear, "name": protocol.gear_name(self.gear)})

    async def say(self, text):
        await self.send_to("viewer", {"type": "said", "text": text})

    # --- sending -----------------------------------------------------------------
    async def send(self, ws, obj):
        try:
            await ws.send_str(json.dumps(obj))
        except Exception:
            self.clients.discard(ws)

    async def broadcast(self, obj):
        msg = json.dumps(obj)
        for ws in list(self.clients):
            try:
                await ws.send_str(msg)
            except Exception:
                self.clients.discard(ws)

    def local_clients(self):
        return [ws for ws in self.clients if self.addrs.get(ws) in ("127.0.0.1", "::1")]

    async def broadcast_local(self, obj):
        for ws in self.local_clients():
            await self.send(ws, obj)

    async def send_to(self, role, obj):
        ws = self.roles.get(role)
        if ws is not None:
            await self.send(ws, obj)

    # --- status ------------------------------------------------------------------
    def status(self):
        car = self.car if (self.car and time.monotonic() - self.car_seen < 3) else None
        return {
            "type": "status",
            "phone": self.roles["phone"] is not None,
            "phoneAddr": self.addrs.get(self.roles["phone"]),
            "car": car,
            "phoneUrls": [{"url": u, "iface": lbl} for u, lbl in self.phone_urls],
            "readerRunning": car is not None,
            "hotspot": self.hotspot if self.values["hotspot"] else "",
            "battery": self.battery.status(self.values["battery_mah"]),
        }

    async def push_status(self):
        viewer = self.roles["viewer"]
        if viewer is not None:
            await self.send(viewer, self.status())

    def refresh_phone_urls(self):
        car_ip = (self.car or {}).get("ip")
        self.phone_urls = [(f"https://{i.ip}:{config.HTTPS_PORT}/phone", i.label())
                           for i in netinfo.phone_candidates(car_ip)]
        best = self.phone_urls[0][0] if self.phone_urls else None
        if best != self._printed_url:
            self._printed_url = best
            print_phone_banner(self.phone_urls)
            return True
        return False


def print_phone_banner(urls):
    if not urls:
        print("  Phone: no LAN connection — join the laptop to the car's WiFi.", flush=True)
        return
    best, label = urls[0]
    print(f"  Phone camera -> {best}   ({label})", flush=True)
    print(f"  Quest / VR   -> {best[:-len('/phone')]}/vr", flush=True)
    for u, lbl in urls[1:]:
        print(f"                  {u}   ({lbl})", flush=True)
    buf = io.StringIO()
    segno.make(best, error="l").terminal(out=buf, compact=True, border=2)
    print("  Scan with the phone (or use the QR code on the cockpit page):", flush=True)
    for row in buf.getvalue().splitlines():
        print("  " + row, flush=True)


hub = Hub()


# --- HTTP routes -----------------------------------------------------------------

def _no_cache(resp):
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _page(name):
    async def handler(request):
        return _no_cache(web.FileResponse(os.path.join(config.WEB_DIR, name)))
    return handler


def is_local(request):
    """This laptop, and not a random website open in its browser talking to us."""
    names = ("127.0.0.1", "localhost")
    origin = request.headers.get("Origin")
    return (request.remote in ("127.0.0.1", "::1")
            and urlsplit("//" + request.host).hostname in names
            and (origin is None or urlsplit(origin).hostname in names))


def local_only(handler):
    async def wrapped(request):
        if not is_local(request):
            raise web.HTTPForbidden(text="Only available on the laptop itself.")
        return _no_cache(await handler(request))
    return wrapped


@local_only
async def api_settings(request):
    if request.method == "POST":
        body = await request.json()
        try:
            if "preset" in body:
                changes = settings.PRESETS[body["preset"]]["values"]
            elif "reset" in body:
                changes = {i["key"]: i["default"] for g in settings.SCHEMA
                           if g["tab"] == body["reset"] for i in g["items"]}
            else:
                changes = dict(body.get("values", {}))
                if "guide_turn" in changes:                  # set by hand: keep it
                    changes.setdefault("guide_learn", False)
            await hub.change_settings(changes)
        except (KeyError, TypeError, AttributeError):
            return web.json_response({"error": "bad request"}, status=400)
        except ValueError as e:
            return web.json_response({"error": str(e)}, status=400)
        except OSError as e:
            return web.json_response({"error": f"Couldn't save: {e.strerror}"}, status=500)
    return web.json_response({"schema": settings.SCHEMA, "presets": settings.PRESETS,
                              "defaults": settings.DEFAULTS, "values": hub.values})


@local_only
async def api_doctor(request):
    """Run the problem finder and return its report as text."""
    proc = await asyncio.create_subprocess_exec(
        sys.executable, os.path.join(config.REPO_ROOT, "tools", "doctor.py"),
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT, cwd=config.REPO_ROOT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), 60)
    except asyncio.TimeoutError:
        proc.kill()
        return web.json_response({"text": "The check took too long. Restart the app and try again."})
    return web.json_response({"text": out.decode("utf-8", "replace")})


@local_only
async def api_app(request):
    """Quit / restart / open the logs folder."""
    what = (await request.json()).get("do")
    if what in ("quit", "restart"):
        await hub.broadcast_local({"type": "bye", "restart": what == "restart"})
        hub.finish(EXIT_QUIT if what == "quit" else EXIT_RESTART)
    elif what == "charged":
        hub.battery.charged(hub.values["battery_mah"])
        await hub.push_status()
    elif what in ("logs", "media") and sys.platform == "win32":
        folder = config.LOG_DIR if what == "logs" else MEDIA_DIR
        os.makedirs(folder, exist_ok=True)
        os.startfile(folder)
    else:
        raise web.HTTPBadRequest()
    return web.json_response({"ok": True})


@local_only
async def api_save(request):
    """A photo, or the next piece of a recording, from the cockpit page."""
    name = request.query.get("name", "")
    if not re.fullmatch(r"RC Car [\d-]{10} [\d.]{8}\.(jpg|webm|mp4)", name):
        raise web.HTTPBadRequest()
    os.makedirs(MEDIA_DIR, exist_ok=True)
    with open(os.path.join(MEDIA_DIR, name), "ab") as f:
        f.write(await request.read())
    return web.json_response({"folder": MEDIA_DIR})


async def ca_cert(request):
    return web.Response(body=certs.ca_der(), content_type="application/x-x509-ca-cert",
                        headers={"Content-Disposition": 'attachment; filename="rc-fpv-ca.crt"'})


async def phone_app(request):
    """The Android app, if it has been built on this laptop (HEAD tells the page whether it was)."""
    if not os.path.exists(config.PHONE_APP):
        raise web.HTTPNotFound()
    return _no_cache(web.FileResponse(config.PHONE_APP, headers={
        "Content-Type": "application/vnd.android.package-archive",
        "Content-Disposition": 'attachment; filename="rc-car-camera.apk"'}))


async def api_status(request):
    hub.refresh_phone_urls()
    return _no_cache(web.json_response(hub.status()))


async def qr_svg(request):
    """QR code for one of the phone URLs (?i=index). Only our own URLs, not arbitrary text."""
    try:
        url = hub.phone_urls[int(request.query.get("i", "0"))][0]
    except (ValueError, IndexError):
        raise web.HTTPNotFound()
    buf = io.BytesIO()
    segno.make(url, error="m").save(buf, kind="svg", scale=8, border=2,
                                    dark="#000000", light="#ffffff")
    return _no_cache(web.Response(body=buf.getvalue(), content_type="image/svg+xml"))


async def ws_handler(request):
    origin = request.headers.get("Origin")
    if origin and urlsplit(origin).netloc != request.host:
        raise web.HTTPForbidden(text="wrong origin")
    local = is_local(request)
    ws = web.WebSocketResponse(heartbeat=20)
    await ws.prepare(request)
    hub.clients.add(ws)
    hub.addrs[ws] = request.remote
    role = None
    try:
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            try:
                data = json.loads(msg.data)
            except ValueError:
                continue
            t = data.get("type")
            if t == "hello":
                role = data.get("role")
                if role in hub.roles:
                    replaced = hub.roles[role] is not None
                    hub.roles[role] = ws
                    print(f"[{role}] connected from {request.remote}"
                          + (" (replaced an older one)" if replaced else ""), flush=True)
                if role == "viewer":
                    hub.refresh_phone_urls()
                    if hub.tilt:
                        await hub.send(ws, hub.tilt)
                elif role == "phone":
                    await hub.tell_gear()
                await hub.send(ws, {"type": "settings", "values": hub.values})
                if hub.roles["phone"] and hub.roles["viewer"]:
                    print("[video] phone + cockpit both here -> starting WebRTC", flush=True)
                    await hub.send_to("phone", {"type": "start"})
                await hub.push_status()
            elif t in ("offer", "answer", "ice", "cam", "camcaps", "phoneinfo", "tilt"):
                target = "viewer" if role == "phone" else "phone"
                if t in ("offer", "answer"):
                    ok = hub.roles.get(target) is not None
                    print(f"[video] {role} -> {target}: {t}" + ("" if ok else " (nobody there!)"),
                          flush=True)
                if t == "camcaps" and role == "phone":
                    hub.camcaps = data
                elif t == "tilt" and role == "phone":
                    hub.tilt = data
                await hub.send_to(target, data)
            elif t == "turn" and role == "phone":
                try:
                    await hub.on_bend(abs(float(data["w"])), float(data["a"]))
                except (KeyError, TypeError, ValueError):
                    pass
            elif t in ("bump", "hit") and role == "phone":
                try:
                    data = {"type": t, "v": min(100, max(0, int(data.get("v") or 0))), "g": round(min(20.0, max(0.0, float(data.get("g") or 0))), 1)}
                except (TypeError, ValueError):
                    continue
                hub.to_reader(data)
                if t == "hit":
                    await hub.send_to("viewer", data)
            elif t == "menu" and local:
                hub.open_menu(bool(data.get("open")))
            elif t in ("setup", "trim", "live", "keys") and local:
                if t != "keys" or hub.values["keys"]:
                    hub.to_reader(data)
            elif t == "restart" and hub.roles.get("viewer") is ws:
                # Only the current viewer: a cockpit that was replaced (e.g. by the
                # headset) sees frozen video and would otherwise keep stealing it back.
                print("[video] cockpit asked for a fresh video connection", flush=True)
                await hub.send_to("phone", {"type": "start"})
            elif t == "diag":
                print(f"[{role or '?'}] {str(data.get('msg', ''))[:200]}", flush=True)
    finally:
        hub.clients.discard(ws)
        hub.addrs.pop(ws, None)
        if role and hub.roles.get(role) is ws:
            hub.roles[role] = None
            if role == "viewer":
                hub.open_menu(False)
            print(f"[{role}] disconnected", flush=True)
            await hub.push_status()
    return ws


# --- telemetry and status from wheel_reader.py ------------------------------------------

class ReaderProtocol(asyncio.DatagramProtocol):
    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        t = protocol.parse_telemetry(data)
        if t is not None:
            t["type"] = "telemetry"
            asyncio.create_task(hub.on_telemetry(t))
            return
        try:
            msg = json.loads(data)
            kind = msg.get("type")
        except (ValueError, AttributeError):
            return
        if kind == "car":
            hub.reader = (self.transport.sendto, addr)
            moved = (hub.car or {}).get("ip") != msg.get("ip")
            hub.car, hub.car_seen = msg, time.monotonic()
            if moved:
                hub.refresh_phone_urls()
            asyncio.create_task(hub.push_status())
        elif kind in ("setup", "live", "pressed", "look", "cruise"):
            asyncio.create_task(hub.broadcast_local(msg))
        elif kind == "action":
            asyncio.create_task(hub.on_action(msg.get("action"), bool(msg.get("down"))))

    def error_received(self, exc):
        pass                # the reader restarted; its next message brings a new address


# --- main ------------------------------------------------------------------------------

def _cert_ips():
    return [i.ip for i in netinfo.interfaces() if i.kind in ("lan", "vpn")]


async def _watch_network(ssl_ctx):
    """Every few seconds: new IP? re-issue the cert (live) and update the phone URL."""
    while True:
        await asyncio.sleep(5)
        try:
            cert, key, reissued = certs.ensure(_cert_ips())
            if reissued:
                ssl_ctx.load_cert_chain(cert, key)   # new handshakes use the new cert
                print("Network changed: certificate re-issued for the new address.", flush=True)
        except (OSError, ValueError) as e:
            print(f"Couldn't renew the certificate: {e}", flush=True)
        if hub.refresh_phone_urls():
            await hub.push_status()


async def _keep_hotspot():
    """Settings > Connection > hotspot: on at start, and again if Windows switched it off.
    The car and the phone may each be on the home WiFi or on the hotspot, so as long as either
    is missing the hotspot has to be there for it."""
    while True:
        car = hub.car or {}
        if hub.values["hotspot"] and (car.get("state") != "live" or not hub.roles["phone"]):
            was = hub.hotspot
            hub.hotspot = await asyncio.to_thread(hotspot.ensure_on)
            if hub.hotspot != was:
                print(hub.hotspot or "Hotspot is on.", flush=True)
                await hub.push_status()
            wait = 60
        else:
            wait = 2
        for _ in range(wait):
            on = hub.values["hotspot"]
            await asyncio.sleep(1)
            if hub.values["hotspot"] != on:
                break


async def _better_wifi():
    """Move a parked car from a weak home WiFi to this laptop's hotspot."""
    drove, asked = time.monotonic(), -1e9
    while True:
        await asyncio.sleep(3)
        now, car = time.monotonic(), hub.car or {}
        if car.get("gear") or car.get("state") != "live":
            drove = now
        up = hub.values["hotspot"] and any(i.ip == hotspot.HOTSPOT_IP for i in netinfo.interfaces())
        if not hotspot.car_should_move(car, up, now - drove, now - asked):
            continue
        asked = now
        print(f"The car's WiFi is weak ({car['rssi']} dBm): asking it to pick the strongest one.", flush=True)
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=4)) as http:
                await http.post(f"http://{car['ip']}/api/do", data={"what": "wifi"}, headers={"X-RC": "1"})
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
            pass                       # older car software, or it moved already


async def _watch_window():
    """App mode: closing the cockpit window stops everything."""
    gone_since = None
    ever = False
    while True:
        await asyncio.sleep(0.5)
        if hub.local_clients():
            ever, gone_since = True, None
        elif ever:
            gone_since = gone_since or time.monotonic()
            if time.monotonic() - gone_since > WINDOW_GONE_S:
                print("Cockpit window closed.", flush=True)
                hub.finish(EXIT_QUIT)


async def _watch_launcher():
    signal = StopSignal()
    while not signal.is_set():
        await asyncio.sleep(0.2)
    await hub.broadcast_local({"type": "bye"})
    hub.finish(0)


async def _listen(runner, host, port, **kw):
    try:
        await web.TCPSite(runner, host, port, **kw).start()
    except OSError as e:
        print(f"ERROR: port {port} is already in use ({e.strerror}). Close the other program, or "
              f"set RC_HTTPS_PORT / RC_LOCAL_PORT.", flush=True)
        await runner.cleanup()
        sys.exit(EXIT_PORT_IN_USE)


async def main():
    cert, key, reissued = certs.ensure(_cert_ips())
    if reissued:
        print("Issued a new HTTPS certificate (local CA in .rccar/certs).", flush=True)

    app = web.Application(client_max_size=64 * 2 ** 20)          # pieces of a recording
    app.router.add_get("/", _page("viewer.html"))
    app.router.add_get("/phone", _page("phone.html"))
    app.router.add_get("/vr", _page("vr.html"))
    app.router.add_static("/static", config.WEB_DIR)
    app.router.add_route("*", "/api/settings", api_settings)
    app.router.add_post("/api/doctor", api_doctor)
    app.router.add_post("/api/app", api_app)
    app.router.add_post("/api/save", api_save)
    app.router.add_get("/ws", ws_handler)
    app.router.add_get("/ca.crt", ca_cert)
    app.router.add_get("/app.apk", phone_app)
    app.router.add_get("/api/status", api_status)
    app.router.add_get("/qr.svg", qr_svg)

    ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ssl_ctx.load_cert_chain(cert, key)

    runner = web.AppRunner(app, access_log=None, shutdown_timeout=1)
    await runner.setup()
    await _listen(runner, "127.0.0.1", config.LOCAL_PORT)
    await _listen(runner, "0.0.0.0", config.HTTPS_PORT, ssl_context=ssl_ctx)

    loop = asyncio.get_running_loop()
    try:
        await loop.create_datagram_endpoint(
            ReaderProtocol, local_addr=("127.0.0.1", config.TELE_UDP_PORT))
    except OSError as e:
        print(f"WARNING: can't listen for telemetry on UDP {config.TELE_UDP_PORT} ({e.strerror}); "
              f"the HUD will stay empty. Set RC_TELE_PORT to a free port.", flush=True)

    print("=" * 64, flush=True)
    print(f"  Cockpit (this laptop): http://127.0.0.1:{config.LOCAL_PORT}/", flush=True)
    hub.refresh_phone_urls()
    print("=" * 64, flush=True)

    tasks = [asyncio.create_task(t) for t in
             [_watch_network(ssl_ctx), _watch_launcher(), _keep_hotspot(), _better_wifi()] + ([_watch_window()] if APP_MODE else [])]
    await hub.stop.wait()
    hub.battery.save()
    await asyncio.sleep(0.2)               # let the goodbye reach the page
    for t in tasks:
        t.cancel()
    await runner.cleanup()
    return hub.exit_code


def run():
    try:
        sys.exit(asyncio.run(main()))
    except KeyboardInterrupt:
        print("Server stopped.")


if __name__ == "__main__":
    run()

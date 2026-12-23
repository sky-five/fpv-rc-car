"""
End-to-end check with no hardware: fake car + fake wheel + two real (headless) browsers,
one of them playing the phone with a fake camera. Uses its own ports and state folder, so
it can run next to the real app.      python tests/e2e.py [screenshot folder]
Its three parts run side by side, each with its own app, car and ports. One only:
python tests/e2e.py --part driving
"""
import asyncio
import base64
import json
import os
import subprocess
import sys
import tempfile
import time

import aiohttp

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
BASE, TWIN = "g|8|108|1", "g|12|63|4"
NAME = "FANATEC ClubSport Wheel Base V2.5"
NOWIN = subprocess.CREATE_NO_WINDOW
PARTS = ["driving", "settings", "backup"]
PART = sys.argv[sys.argv.index("--part") + 1] if "--part" in sys.argv else None
SHIFT = PARTS.index(PART) * 10 if PART else 0


# A drawn camera. Edge's own fake device sometimes ends by itself after a second.
CAMERA = """navigator.mediaDevices.getUserMedia = async (c) => {
  const k = document.createElement('canvas'), g = k.getContext('2d'); k.width = 1280; k.height = 720; let n = 0;
  setInterval(() => { g.fillStyle = '#4b6b4f'; g.fillRect(0, 300, 1280, 420); g.fillStyle = '#8fb4cc'; g.fillRect(0, 0, 1280, 300);
    g.fillStyle = '#54585c'; g.beginPath(); g.moveTo(560, 300); g.lineTo(720, 300); g.lineTo(1150, 720); g.lineTo(130, 720); g.fill();
    g.fillStyle = '#eee'; for (let i = 0; i < 6; i++) { const y = 300 + ((i * 70 + n * 6) % 420), w = 2 + (y - 300) / 30; g.fillRect(640 - w / 2, y, w, w * 3); } n++; }, 33);
  return k.captureStream(30); }; 0"""


class Wheel:
    def __init__(self, path):
        self.path, self.axes, self.down, self.hat = path, [0.0, 1, 0, 0, 1, 1, 1, 0], [], [0, 0]
        self.moved, self.on, self.name = [1, 4, 5, 6], True, NAME
        self.write()

    def write(self):
        rows = [{"key": TWIN, "name": self.name, "axes": [0.0] * 12, "buttons": 63, "hats": 4, "down": [],
                 "hat": [0, 1], "moved": []},
                {"key": BASE, "name": self.name, "axes": self.axes, "buttons": 108, "hats": 1,
                 "down": self.down, "hat": self.hat, "moved": self.moved}] if self.on else []
        with open(self.path + ".t", "w") as f:
            json.dump(rows, f)
        for _ in range(50):
            try:
                os.replace(self.path + ".t", self.path); return
            except PermissionError:
                time.sleep(0.005)
        raise RuntimeError("fake wheel file stayed busy: this press never happened, run the test again")

    async def axis(self, a, *values):
        for v in values:
            start = self.axes[a]
            for i in range(1, 7):
                self.axes[a] = start + (v - start) * i / 6
                if a not in self.moved:
                    self.moved.append(a)
                self.write(); await asyncio.sleep(0.03)

    async def press(self, b, hold=0.12):
        self.down = [b]; self.write(); await asyncio.sleep(hold)
        self.down = []; self.write(); await asyncio.sleep(0.15)

    async def pad(self, x, y):
        self.hat = [x, y]; self.write(); await asyncio.sleep(0.12)
        self.hat = [0, 0]; self.write(); await asyncio.sleep(0.15)

    def ranges(self):
        """Every steering range sent to the wheel, in degrees."""
        with open(self.path + ".sent") as f:
            sent = [bytes.fromhex(x) for x in f.read().split()]
        return [d[3] | d[4] << 8 for d in sent if d[1:3] == b"\xf8\x81"]


class Page:
    """Just enough of the Chrome DevTools protocol."""
    def __init__(self, ws):
        self.ws, self.n, self.wait, self.errors = ws, 0, {}, []
        self.task = asyncio.create_task(self.read())

    async def read(self):
        async for m in self.ws:
            d = json.loads(m.data)
            if d.get("id") in self.wait:
                self.wait.pop(d["id"]).set_result(d)
            elif d.get("method") == "Runtime.exceptionThrown":
                e = d["params"]["exceptionDetails"]
                self.errors.append(e.get("exception", {}).get("description", e["text"]))

    async def cmd(self, method, **params):
        self.n += 1
        f = self.wait[self.n] = asyncio.get_running_loop().create_future()
        await self.ws.send_json({"id": self.n, "method": method, "params": params})
        return (await asyncio.wait_for(f, 15)).get("result", {})

    async def js(self, code):
        r = await self.cmd("Runtime.evaluate", expression=code, awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in r:
            raise RuntimeError(r["exceptionDetails"]["exception"].get("description"))
        return r["result"].get("value")

    async def until(self, code, what, seconds=12):
        end, last = time.time() + seconds, ""
        while time.time() < end:
            try:
                if await self.js(code):
                    print("  ok   ", what); return
            except RuntimeError as e:         # page still loading
                last = e
            await asyncio.sleep(0.1)
        try:
            state = await self.js("typeof look==='undefined' ? '' : JSON.stringify({look,eyes,gliding,now:performance.now(),hidden:document.hidden,video:[v.videoWidth,v.videoHeight,v.readyState],box:v.getBoundingClientRect(),toast:$('toast').textContent})")
        except Exception as e:
            state = e
        raise AssertionError(f"never happened: {what} {last} {state}")

    async def shot(self, path):
        r = await self.cmd("Page.captureScreenshot", format="png")
        with open(path, "wb") as f:
            f.write(base64.b64decode(r["data"]))


async def browser(session, tmp, port, url, *flags):
    p = subprocess.Popen([EDGE, "--headless=new", f"--remote-debugging-port={port}", "--window-size=1600,900",
                          f"--user-data-dir={tmp}/b{port}", "--no-first-run", "--ignore-certificate-errors",
                          "--autoplay-policy=no-user-gesture-required", "--disable-backgrounding-occluded-windows",
                          "--disable-renderer-backgrounding", "--disable-features=CalculateNativeWinOcclusion", *flags, url],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(80):
        try:
            async with session.get(f"http://127.0.0.1:{port}/json") as r:
                t = next(t for t in await r.json() if t["type"] == "page" and url.split("://")[1] in t["url"])
                page = Page(await session.ws_connect(t["webSocketDebuggerUrl"], max_msg_size=0))
                await page.cmd("Runtime.enable")
                await page.cmd("Emulation.setFocusEmulationEnabled", enabled=True)
                return p, page
        except (aiohttp.ClientError, StopIteration):
            await asyncio.sleep(0.15)
    raise RuntimeError("browser didn't start")


async def main(shots):
    procs = []
    tmp = tempfile.mkdtemp(prefix="rc-e2e-")
    wheel = Wheel(os.path.join(tmp, "wheel.json"))
    env = dict(os.environ, RC_CAR_PORT=str(4299 + SHIFT), RC_TELE_PORT=str(5099 + SHIFT), RC_HTTPS_PORT=str(8499 + SHIFT), RC_LOCAL_PORT=str(8498 + SHIFT),
               RC_STATE_DIR=os.path.join(tmp, "state"), RC_LOG_DIR=os.path.join(tmp, "logs"),
               RC_MEDIA_DIR=os.path.join(tmp, "media"), RC_FAKE_WHEEL=wheel.path, RC_CAR_IP="127.0.0.1", PYTHONIOENCODING="utf-8")
    log = open(os.path.join(tmp, "app.log"), "w", encoding="utf-8")

    def run(*a):
        p = subprocess.Popen([sys.executable, *a], cwd=REPO, env=env, stdout=log, stderr=log, creationflags=NOWIN)
        procs.append(p)
        return p
    car = run("tools/sim_car.py")
    app = run("launch.py", "--no-browser")
    try:
        async with aiohttp.ClientSession() as s:
            for _ in range(80):
                try:
                    async with s.get(f"http://127.0.0.1:{8498 + SHIFT}/api/status") as r:
                        await r.json(); break
                except aiohttp.ClientError:
                    await asyncio.sleep(0.1)
            p, ui = await browser(s, tmp, 9331 + SHIFT, f"http://127.0.0.1:{8498 + SHIFT}/"); procs.append(p)
            shot = (lambda n: ui.shot(os.path.join(shots, n + ".png"))) if shots else (lambda n: asyncio.sleep(0))

            print("first start")
            await ui.until("checks()[0][1]==='ok' && checks()[1][1]==='ok'", "wheel and car ready with no setup")
            await wheel.axis(5, -1)
            await ui.until("!$('try').classList.contains('hidden') && parseFloat($('y_brake').style.width)>90", "start screen shows the pedals moving")
            await asyncio.sleep(0.4); await shot("1-start"); await wheel.axis(5, 1)
            p, ph = await browser(s, tmp, 9332 + SHIFT, f"https://127.0.0.1:{8499 + SHIFT}/phone"); procs.append(p)
            await ph.until("typeof goBtn==='object' && document.readyState==='complete'", "phone page")
            await ph.js(CAMERA)
            await ph.js("goBtn.click(); goBtn.click()")      # an impatient double tap
            await ph.until("document.getElementById('gate').classList.contains('hidden')", "phone streaming")
            await ui.until("videoPlaying && !document.querySelector('#start:not(.hidden)')", "video on the cockpit", 20)

            await ph.js("LENSES[2]='Wide'; LENSES[0]='Normal'")
            assert await ph.js("lensName({label:'camera2 2, facing back'},0)+lensName({label:'camera2 7, facing back'},3)") == "WideLens 4"
            assert await ph.js("guessUltraWide([{label:'camera2 0, facing back',deviceId:'a'},{label:'camera2 2, facing back',deviceId:'b'}])") == "b"
            print("  ok    lenses named, widest chosen")
            await ph.js("phoneInfo({battery:9,charging:false,temp:31})")
            await ui.until("/battery is low: about 9%/.test($('toast').textContent)", "warns when the phone's battery is low")
            await ph.js("phoneInfo({battery:80,charging:false,temp:31})")
            await ui.until("$('toast').classList.contains('hidden')", "and stops when it's fine")
            await ui.until("/Phone 80%/.test($('batt_phone').textContent) && /Car \\?/.test($('batt_car').textContent)", "both batteries on the dashboard, the car's not known yet")
            await ui.js("$('b_charged').click()")
            await ui.until("/Car ~100%/.test($('batt_car').textContent)", "after charging it counts from full")

            if PART == "driving":
                print("driving")
                await wheel.press(4)
                await ui.until("$('gear').textContent==='1'", "right paddle: 1st gear")
                await wheel.press(4); await wheel.axis(1, -1); await wheel.axis(0, 0.1)
                await ui.until("tele.gear===2 && tele.escOff===200 && tele.steer>450", "2nd gear, full gas, half steering reach the car")
                await shot("2-driving")
                await wheel.axis(1, 1); await wheel.axis(0, 0)
                for _ in range(3): await wheel.press(5)
                await ui.until("$('gear').textContent==='R1'", "left paddle down to reverse")
                await ph.until("curFacing==='user'", "phone flips to the rear view")
                await ph.js("window.rcPhone={light:(on)=>{window.lampSaid=on}}; dim(true)"); await ui.js("set('headlights',true)")
                await ph.until("lampSaid===true && document.elementFromPoint(50,50).id==='lamp'", "headlights on: the dark phone turns bright white in reverse")
                await ui.js("set('headlights',false)"); await ph.until("lampSaid===false && getComputedStyle(document.getElementById('lamp')).display==='none'", "headlights off: dark again")
                await ui.js("set('headlights',true)"); await ph.until("lampSaid===true", "and on")
                await wheel.axis(1, -1); await ui.until("tele.escOff===-175", "R1 is 35%")
                await wheel.press(5)
                await ui.until("$('gear').textContent==='R2' && tele.escOff===-250", "R2 is faster: 50%")
                await wheel.axis(1, 1)
                for _ in range(2): await wheel.press(4)
                await ph.until("curFacing==='environment' && lampSaid===false", "and back to the front view, screen dark"); await ui.js("set('headlights',false)"); await ph.js("dim(false)")
                await wheel.axis(1, -1); await wheel.press(4)
                await ui.until("/Lift off/.test($('toast').textContent)", "refuses 1st gear with the gas down, and says why")
                await wheel.axis(1, 1)
                assert wheel.ranges()[-1] == 180, wheel.ranges()
                print("  ok    the wheel stops at 180 degrees while driving")

                print("wheel buttons")
                await wheel.press(2); await ui.until("!$('legend').classList.contains('hidden') && document.querySelectorAll('.rim .lab').length>=20", "button guide opens")
                wheel.down = [6]; wheel.write(); await ui.until("document.querySelectorAll('.rim .on').length===2", "a pressed button lights up")
                await shot("8-guide"); wheel.down = []; wheel.write()
                await ui.until("S.headlights===true", "and does its job"); await wheel.press(6)
                await wheel.press(2); await ui.until("$('legend').classList.contains('hidden')", "guide closes")
                await wheel.press(22); await ui.until("S.top_speed===95 && /95%/.test($('said').textContent)", "speed limit from the wheel")
                await wheel.press(23); await ui.until("S.top_speed===100", "and back up")
                await wheel.pad(1, 0); await ui.until("tele.trim===2", "D-pad trims the steering"); await wheel.pad(-1, 0)
                await wheel.press(24); await ui.until("menuOpen && !$('menu').classList.contains('hidden')", "quick menu opens")
                await asyncio.sleep(0.2); await wheel.pad(0, -1); await ui.until("menuAt===2", "D-pad moves in the menu")
                await wheel.pad(1, 0); await ui.until("S.reverse_slow===40 && tele.trim===0", "changes a value, and doesn't trim"); await shot("9-menu")
                await wheel.pad(-1, 0); await wheel.press(24); await ui.until("!menuOpen", "menu closes")
                await ui.cmd("Page.bringToFront"); await ui.until("!document.hidden", "the window is in front")      # Edge likes to open a tab of its own
                await wheel.axis(2, 1); await ui.until("look.x===-1 && Math.abs(v.getBoundingClientRect().left)<2 && v.getBoundingClientRect().right>innerWidth*1.45", "thumb stick looks left, up to the picture's edge"); await wheel.axis(2, 0)
                await ui.until("eyes.x===0 && Math.abs(v.getBoundingClientRect().left)<1", "and glides back without zoom");
                await ui.js("look={x:0,y:0}; Object.defineProperty(v,'videoWidth',{value:720,configurable:true}); Object.defineProperty(v,'videoHeight',{value:1280,configurable:true}); placeVideo(); window.w0=v.getBoundingClientRect().width; emit('look',{x:0,y:1})")
                await ui.until("eyes.y===1 && v.getBoundingClientRect().width===w0 && Math.abs(v.getBoundingClientRect().bottom-innerHeight)<2", "phone upright: looks down without any zoom")
                await ui.js("delete v.videoWidth; delete v.videoHeight; emit('look',{x:0,y:0})"); await ui.until("eyes.y===0", "back again"); await ui.js("window.w1=v.getBoundingClientRect().width; set('zoom',2)")
                await ui.until("Math.abs(v.getBoundingClientRect().width/w1-2)<.01 && $('lines').style.width===v.style.width", "zoom, and the guide lines zoom along"); await ui.js("set('zoom',0.5)")
                await ui.until("Math.abs(Math.min(v.getBoundingClientRect().width/innerWidth, v.getBoundingClientRect().height/innerHeight)-1)>=0 && v.getBoundingClientRect().height<=innerHeight+1", "zoomed out: the whole picture"); await ui.js("set('zoom',1)")
                await wheel.press(4); await wheel.axis(1, -1); await ui.until("tele.escOff===100", "1st gear, full gas")
                await wheel.press(7); await wheel.axis(1, 1); await asyncio.sleep(0.4)
                await ui.until("tele.escOff===100 && $('gearsub').textContent==='holding speed'", "speed hold: keeps going without the gas"); await shot("11-hold")
                await wheel.axis(5, -0.4); await ui.until("tele.escOff<=0 && $('gearsub').textContent!=='holding speed'", "the brake ends it"); await wheel.axis(5, 1)
                await asyncio.sleep(0.4); assert await ui.js("tele.escOff") == 0, "stays off"
                await wheel.press(5)
                await wheel.press(8); await ph.js("up=[0,9.77,.855]; sendTilt()"); await ui.until("S.guides && $('ln_l').getAttribute('d') && tilt.pitch===5 && !tilt.front", "guide lines, with the camera's real tilt")
                near = lambda got, want: all(abs(a - b) < .1 for a, b in zip(got, want))
                cam = "{w:1280,h:720,height:.2,view:90,pitch:%d,roll:%d}"
                assert near(await ui.js("floorToPicture(.1,1," + cam % (0, 0) + ")"), (704, 488)) and near(await ui.js("floorToPicture(0,1," + cam % (0, 90) + ")"), (512, 360))
                assert near(await ui.js("floorToPicture(0,1e6," + cam % (10, 0) + ")"), (640, 247.2)), "looking down puts the horizon higher"
                r = await ui.js("rolling(0,.5,1,0)"); assert abs(r[0] - .1224) < .001 and abs(r[1] - .4794) < .001, r
                ends = "['ln_l','ln_r'].map((i)=>$(i).getAttribute('d').split(/[ML]/).filter(Boolean).map((p)=>p.trim().split(' ').map(Number)))"
                l, r = await ui.js(ends); assert abs(l[0][0] + r[0][0] - 1280) < 60 and l[0][0] < l[-1][0] < r[-1][0] < r[0][0], (l[0], r[0], l[-1], r[-1])
                await shot("10-lines"); await wheel.axis(0, .1); await ui.until(f"gx>.45 && {ends}[0].at(-1)[0]>700", "and they bend with the wheel"); await shot("10-lines-right"); await wheel.axis(0, 0); print("  ok    drawn where the wheels will roll"); await wheel.press(8)
                await wheel.press(10); await ui.until("S.slow_mode", "slow mode"); await wheel.press(10)
                wheel.down = [9]; wheel.write(); await ph.until("!!hornOn", "horn sounds on the phone"); wheel.down = []; wheel.write(); await ph.until("!hornOn", "and stops")
                assert await ph.js("Object.keys(HORNS).every((k)=>{hornSound=k; horn(true); const ok=!!hornOn; horn(false); return ok && !hornOn})"); print("  ok    every horn sound starts and stops")
                pushes = lambda: open(wheel.path + ".sent").read().count("0108")
                await wheel.press(4); await ph.until("feeling && gear===1", "in gear: the phone feels the road"); n = pushes()
                await ph.js("""window.shake=setInterval(()=>{const e=new Event('devicemotion'); e.accelerationIncludingGravity={x:Math.random()*12-6,y:9.8+Math.random()*12-6,z:0}; dispatchEvent(e)},16); 0""")
                await asyncio.sleep(1.2); assert pushes() - n > 15, pushes() - n; print("  ok    bumps reach the steering wheel")
                await ph.js("clearInterval(shake); 0"); await wheel.axis(0, .1); await asyncio.sleep(1); lock = await ui.js("tele.steer") / 1000      # a steady bend, turning circle 3.2 m
                await ph.js("up=[0,9.81,0]; window.shake=setInterval(()=>{const e=new Event('devicemotion'); e.accelerationIncludingGravity={x:%f,y:9.81,z:0}; e.rotationRate={alpha:0,beta:114.6,gamma:0}; dispatchEvent(e)},16); 0" % (1.5 * 4 / lock))
                await ui.until("S.guide_turn>=310 && S.guide_turn<=330", "guide lines learn the car's real turning circle", 14)
                await ui.js("set('guide_turn',200)"); await ui.until("S.guide_learn===false", "set by hand: learning stops"); await wheel.axis(0, 0)
                await ph.js("clearInterval(shake); send({type:'hit',g:4.2})"); await ui.until("/Hit! 4.2 g/.test($('toast').textContent)", "a crash is announced")
                await wheel.press(5); await ph.until("!feeling", "parked: not listening, saves battery"); await asyncio.sleep(.5); n = pushes(); await asyncio.sleep(.6); assert pushes() == n; print("  ok    and the wheel is quiet")
                await wheel.press(0); await wheel.press(3); await ui.until("!!recorder", "recording")
                await asyncio.sleep(2.5); await wheel.press(3); await ui.until("!recorder && /Video saved/.test($('said').textContent)", "recording saved")
                media = {os.path.splitext(n)[1]: os.path.getsize(os.path.join(tmp, "media", n)) for n in os.listdir(os.path.join(tmp, "media"))}
                assert media.get(".jpg", 0) > 5000 and max(media.get(".mp4", 0), media.get(".webm", 0)) > 20000, media
                print("  ok    photo and video files are there", media)
                await wheel.press(4); await wheel.press(21); await ui.until("$('gear').textContent==='N'", "stop button: neutral")
                await ph.js("dim(true)"); await asyncio.sleep(1.5)
                await ui.until("videoPlaying && frozenSince===0", "phone draws nothing, picture keeps coming"); await ph.js("dim(false)")
                assert await ph.js("!!preview.srcObject"), "preview back"

            if PART == "settings":
                print("settings")
                await ui.js("openSettings('driving')")
                await ui.until("document.querySelectorAll('.set').length>=14", "settings page built")
                await asyncio.sleep(0.3); await shot("3-settings-driving")
                await ui.js("[...document.querySelectorAll('.modes button')][0].click()")
                await ui.until("S.top_speed===35 && document.querySelector('.modes button').getAttribute('aria-pressed')==='true'", "Beginner mode")
                await wheel.press(4); await wheel.axis(1, -1)
                await ui.until("tele.gear===1 && tele.escOff===35", "speed limit reaches the car", 5)
                await wheel.axis(1, 1); await wheel.press(5)
                for t in ("car", "video", "display", "connection", "controls"):
                    await ui.js(f"openSettings('{t}')"); await asyncio.sleep(0.4); await shot("4-settings-" + t)
                await ui.js("set('quality','480'); set('headlights',true)")
                await ph.until("curQuality==='480' && desiredTorch===true", "camera settings reach the phone")

                print("controls")
                await wheel.axis(5, -0.6)
                await ui.until("parseFloat([...document.querySelectorAll('#page .fill')][2].style.width)>90", "live brake bar")
                await wheel.axis(5, 1)
                await ui.js("setup('learn:headlights')")
                await ui.until("!$('wizard').classList.contains('hidden')", "asks for a button")
                await wheel.press(20)
                await ui.until("status.car.wheelInfo.bindings.headlights==='Button 21'", "button learned")
                await wheel.press(20); await ui.until("S.headlights===false", "and it works")
                await ui.js("setup('start')")
                script = [("up", wheel.press(4)), ("down", wheel.press(5)), ("left", wheel.axis(0, -0.3)), (None, wheel.press(4)),
                          ("right", wheel.axis(0, 0.3)), (None, wheel.press(4)), ("center", wheel.axis(0, 0)), (None, wheel.press(4)),
                          ("gas", wheel.axis(1, -1, 1)), ("brake", wheel.axis(5, -0.4, 1)), ("trim_left", wheel.press(4))]
                for step, act in script:
                    if step:
                        await ui.until(f"wz && wz.step==='{step}'", "setup: " + step)
                        if step == "left": await shot("5-setup-left")
                    await act
                await ui.until("wz && wz.step==='test'", "setup: test")
                await wheel.axis(1, -1); await shot("6-setup-test"); await wheel.axis(1, 1); await wheel.axis(5, -0.4, 1)
                await ui.until("!$('wz_save').disabled", "save unlocks after trying both pedals")
                await ui.js("$('wz_save').click()")
                await ui.until("!wz && status.car.wheel", "saved and driving again")

            if PART == "backup":
                print("things going wrong")
                await ui.js("closeSettings()")
                await wheel.press(4); await ui.until("$('gear').textContent==='1'", "in gear")
                wheel.on = False; wheel.write()
                await ui.until("/Wheel is off/.test($('banner').textContent) && tele.gear===0", "wheel unplugged: warning, car in neutral")
                await ui.cmd("Emulation.setFocusEmulationEnabled", enabled=True)
                key = lambda t, k: ui.cmd("Input.dispatchKeyEvent", type=t, key=k, code=k)
                await key("keyDown", "ArrowUp"); await key("keyDown", "ArrowLeft")
                await ui.until("tele.gear===1 && tele.escOff===200 && tele.steer===-1000", "arrow keys drive when the wheel is off"); await shot("12-keys")
                await key("keyUp", "ArrowUp"); await key("keyUp", "ArrowLeft"); await ui.until("tele.escOff===0 && tele.steer===0", "let go: stops")
                await key("keyDown", "ArrowDown"); await ui.until("tele.gear===6 && tele.escOff===-175", "and backwards")
                await ui.js("dispatchEvent(new Event('blur'))"); await ui.until("tele.escOff===0", "another window in front: stops"); await key("keyUp", "ArrowDown")
                wheel.on = True; wheel.write()
                await ui.until("$('banner').classList.contains('hidden') && status.car.gear===0", "wheel back, stays in neutral")
                await wheel.press(4); await wheel.axis(1, -1); await ui.until("tele.escOff===100", "driving again"); await wheel.press(7); await wheel.axis(1, 1)
                await ui.until("cruise && tele.escOff===100", "holding speed when the connection goes")
                await ui.js("window.rings=0; window.realChime=chime; chime=()=>{rings++; return realChime()}; 0")
                car.kill()
                await ui.until("/Lost the car/.test($('banner').textContent)", "car lost: warning"); await shot("7-car-lost")
                await asyncio.sleep(6); assert await ui.js("rings") == 1, await ui.js("rings"); print("  ok    one soft chime, not again and again")
                car = run("tools/sim_car.py")
                await ui.until("status.car.state==='live' && tele.gear===1", "car back"); await asyncio.sleep(1)
                assert await ui.js("tele.escOff===0 && !cruise"), "speed hold must not survive a lost car"
                print("  ok    speed hold is off after that: it stays put")
                car.kill(); await ui.until("/Lost the car/.test($('banner').textContent)", "lost once more")
                await wheel.axis(1, -1)
                await asyncio.sleep(1.2)
                car = run("tools/sim_car.py", "--dips", "2")
                await ui.until("status.car.state==='live' && tele.gear===1", "car back by itself")
                await ui.until("/limits the motor to 70%/.test(checks()[1][2])", "explains the power dips and the motor limit")
                await asyncio.sleep(0.5)
                assert await ui.js("tele.escOff") == 0, "car must not take off with the gas already down"
                print("  ok    no take-off: gas has to be released first")
                await ui.until("/Lift off/.test($('toast').textContent)", "and it says so")
                await wheel.axis(1, 1, -1); await ui.until("tele.escOff>0", "then it drives")

            print("phone app download")
            async with s.head(f"https://127.0.0.1:{8499 + SHIFT}/app.apk", ssl=False) as r:
                have = os.path.exists(os.path.join(REPO, "build", "android", "rc-car-camera.apk"))
                assert r.status == (200 if have else 404), r.status
                print("  ok    offered" if have else "  ok    not built here, not offered")

            print("leaving")
            async with s.post(f"http://127.0.0.1:{8498 + SHIFT}/api/app", json={"do": "quit"}, headers={"Origin": "http://evil.example"}) as r:
                assert r.status == 403; print("  ok    other websites can't control it")
            async with s.get(f"https://127.0.0.1:{8499 + SHIFT}/api/settings", ssl=False, headers={"Host": f"192.168.2.146:{8499 + SHIFT}"}) as r:
                assert r.status == 403
            await ui.js("$('b_quit').click()")
            t = time.time()
            while app.poll() is None and time.time() - t < 8:
                await asyncio.sleep(0.1)
            assert app.poll() == 0, "app didn't quit"
            assert wheel.ranges()[-1] == 900, wheel.ranges()[-3:]
            print("  ok    the wheel is back to normal for your games")
            print(f"  ok    Quit stops everything ({time.time() - t:.1f}s)")
            assert not ui.errors and not ph.errors, (ui.errors, ph.errors)
            print("  ok    no script errors\nALL GOOD")
    except BaseException:
        log.flush()
        print(open(log.name, encoding="utf-8").read()[-3500:])
        try: print("page:", await ui.js("JSON.stringify([checks(), S.top_speed, tele, wz, $('banner').textContent])"), ui.errors)
        except Exception: pass
        raise
    finally:
        for p in procs:
            if p.poll() is None:
                subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)


def all_parts(out):
    """Every part at the same time; prints what each did, one after the other."""
    t, runs = time.time(), []
    for part in PARTS:
        f = tempfile.TemporaryFile("w+", encoding="utf-8")
        runs.append((part, f, subprocess.Popen([sys.executable, __file__, *([out] if out else []), "--part", part], stdout=f, stderr=f)))
    bad = []
    for part, f, p in runs:
        if p.wait():
            bad.append(part)
        f.seek(0)
        print(f"===== {part}\n{f.read()}")
    print(f"FAILED: {', '.join(bad)}" if bad else f"ALL PARTS GOOD ({time.time() - t:.0f} s)")
    return len(bad)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    out = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("--") else None
    if out:
        os.makedirs(out, exist_ok=True)
    if PART:
        asyncio.run(main(out))
    else:
        sys.exit(all_parts(out))

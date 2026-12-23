// The driver's side of the cockpit: button guide (a picture of the wheel that lights up),
// quick menu, look-around, guide lines, photos and recordings. Loaded after cockpit.js.
const WHEEL_NAMES = {
  up:"Gear up", down:"Gear down", trim_left:"Trim left", trim_right:"Trim right", trim_reset:"Trim reset",
  neutral:"Stop: neutral", cruise:"Hold this speed", look_back:"Look back (hold)", slow:"Slow mode", limit_down:"Speed limit −", limit_up:"Speed limit +",
  zoom_in:"Zoom in", zoom_out:"Zoom out", recentre:"Reset the view", lens:"Next camera lens", headlights:"Headlights", horn:"Horn",
  menu:"Quick menu", legend:"This guide", guides:"Guide lines", hud:"Hide dashboard", photo:"Photo", record:"Record video",
};
const svg = (tag, attrs, text) => { const e = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const k in attrs) e.setAttribute(k, attrs[k]); if (text != null) e.textContent = text; return e; };

// ClubSport Formula rim, laid out like the drawing in its manual. id -> [x, y, radius]
const RIM = { b7:[236,60,13], b12:[203,66,13], b8:[170,74,13], b1:[464,60,13], b4:[497,66,13], b3:[530,74,13],
  b11:[272,134,13], b2:[428,134,13], b9:[320,236,13], b22:[350,206,13], b10:[380,236,13] };
// Labels: [input(s), side, y, line drawn to x,y]
const LABELS = [
  [["b7"], "l", 14, 236, 60], [["b12"], "l", 40, 203, 66], [["b8"], "l", 66, 170, 74],
  [["b11"], "l", 118, 272, 134], [["look", "b26"], "l", 152, 236, 166], [["b6"], "l", 212, 214, 212], [["b9"], "l", 262, 320, 236],
  [["b1"], "r", 14, 464, 60], [["b4"], "r", 40, 497, 66], [["b3"], "r", 66, 530, 74],
  [["b2"], "r", 104, 428, 134], [["up", "down", "left", "right", "b25", "b23", "b24"], "r", 130, 464, 166],
  [["b5"], "r", 268, 486, 212], [["b10"], "r", 296, 380, 236], [["b22"], "c", 336, 350, 206],
];
const PART = { b26:"press", b25:"press", b23:"turn left", b24:"turn right", up:"up", down:"down", left:"left", right:"right" };

function wheelPicture(box) {
  const w = status && status.car && status.car.wheelInfo;
  const inputs = (w && w.inputs) || {}, does = {};
  for (const a in inputs) if (WHEEL_NAMES[a]) does[inputs[a]] = WHEEL_NAMES[a];
  does.look = "Look around";
  box.replaceChildren();
  if (!w || !w.ok) { box.textContent = "Turn the wheel on to see its buttons."; return; }
  if (!w.formula) {                                    // some other wheel: a plain list
    const list = document.createElement("div"); list.className = "wlist";
    Object.entries(inputs).filter(([a]) => WHEEL_NAMES[a]).forEach(([a, i]) => { const d = document.createElement("div"), b = document.createElement("b");
      b.textContent = w.bindings[a]; b.dataset.i = i; d.append(b, " " + WHEEL_NAMES[a]); list.append(d); });
    box.append(list); return;
  }
  const s = svg("svg", { viewBox:"-190 -8 1080 360", class:"rim", role:"img", "aria-label":"Your wheel and what each button does" });
  s.append(svg("path", { class:"body", d:"M140 62 Q350 -4 560 62 L584 112 Q596 196 552 286 Q528 326 486 308 Q456 292 464 258 Q350 236 236 258 Q244 292 214 308 Q172 326 148 286 Q104 196 116 112 Z" }));
  for (const d of ["M160 112 Q205 84 246 104 Q262 122 236 138 Q206 134 194 148 Q168 144 160 112 Z", "M174 214 Q206 180 246 196 Q258 212 246 236 Q222 252 206 256 Q176 242 174 214 Z",
                   "M540 112 Q495 84 454 104 Q438 122 464 138 Q494 134 506 148 Q532 144 540 112 Z", "M526 214 Q494 180 454 196 Q442 212 454 236 Q478 252 494 256 Q524 242 526 214 Z"])
    s.append(svg("path", { class:"hole", d }));
  s.append(svg("rect", { class:"key", x:200, y:198, width:28, height:28, rx:5, "data-i":"b6" }), svg("rect", { class:"key", x:472, y:198, width:28, height:28, rx:5, "data-i":"b5" }));
  for (let i = 0; i < 9; i++) s.append(svg("circle", { class:"led", cx:298 + i * 13, cy:44, r:4 }));
  s.append(svg("rect", { class:"screen", x:316, y:56, width:68, height:32, rx:4 }), svg("text", { class:"seg", x:350, y:79, "text-anchor":"middle", id:"" }, gearName(status.car.gear)));
  for (const [id, [x, y, r]] of Object.entries(RIM)) s.append(svg("circle", { class:"key", cx:x, cy:y, r, "data-i":id }));
  for (const [x, ids, mid] of [[236, [], "b26"], [464, ["up", "down", "left", "right"], "b25"]]) {
    s.append(svg("circle", { class:"key", cx:x, cy:166, r:20, "data-i":x === 236 ? "look" : "b23 b24" }), svg("circle", { class:"key", cx:x, cy:166, r:9, "data-i":mid }));
    ids.forEach((d) => { const [dx, dy] = { up:[0, -1], down:[0, 1], left:[-1, 0], right:[1, 0] }[d];
      s.append(svg("circle", { class:"key", cx:x + dx * 14.5, cy:166 + dy * 14.5, r:3.6, "data-i":d })); });
  }
  for (const [ids, side, y, x2, y2] of LABELS) {
    const lines = ids.filter((i) => does[i]).map((i) => [i, (PART[i] ? PART[i] + ": " : i === "look" ? "stick: " : "") + does[i]]);
    if (!lines.length) continue;
    const x = side === "l" ? 60 : side === "r" ? 640 : 350, edge = side === "l" ? x + 8 : x - 8;
    s.append(svg("polyline", { class:"lead", points:side === "c" ? `350,${y - 14} 350,220` : `${edge},${y - 4} ${side === "l" ? Math.min(x2 - 24, 128) : Math.max(x2 + 24, 572)},${y - 4} ${x2},${y2}` }));
    lines.forEach(([i, text], n) => s.append(svg("text", { class:"lab", x, y:y + n * 19, "text-anchor":side === "l" ? "end" : side === "r" ? "start" : "middle", "data-i":i }, text)));
  }
  box.append(s);
}

let pressedNow = [];
function lightUp() {
  document.querySelectorAll("[data-i]").forEach((e) => e.classList.toggle("on", e.dataset.i.split(" ").some((i) => pressedNow.includes(i))));
}
on("pressed", (d) => { pressedNow = d.list; lightUp(); });

let guideFor = "";
function showGuide(open) {
  show("legend", open);
  if (open) { guideFor = ""; drawGuide(); }
}
function drawGuide() {
  if ($("legend").classList.contains("hidden")) return;
  const key = JSON.stringify([status && status.car && status.car.wheelInfo, status && status.car && status.car.gear]);
  if (key !== guideFor) { guideFor = key; wheelPicture($("legend_pic")); lightUp(); }
}
on("status", drawGuide);
$("b_guide").onclick = () => showGuide($("legend").classList.contains("hidden"));
$("legend").onclick = () => showGuide(false);

// ---------------------------------------------------------------- short messages: "Zoom 1.4x"
let saidTimer;
function said(text) { $("said").textContent = text; show("said", true); clearTimeout(saidTimer); saidTimer = setTimeout(() => show("said", false), 1500); }
on("said", (d) => said(d.text));

// ---------------------------------------------------------------- quick menu, driven by the wheel's D-pad
const MENU = ["CHARGED", "top_speed", "reverse_slow", "reverse_fast", "slow_mode", "TRIM", "steer_sens", "wheel_force", "zoom", "brightness", "headlights", "guides", "quality", "hud"];
let menuAt = 1, sure = false, menuOpen = false, menuTimer, menuHold;
function openMenu(open) {
  if (open && !META) return;
  menuOpen = open; show("menu", open); send({ type:"menu", open });
  clearInterval(menuHold); clearTimeout(menuTimer);
  if (open) { showGuide(false); menuStay(); drawMenu(); }
}
const menuStay = () => { clearTimeout(menuTimer); menuTimer = setTimeout(() => openMenu(false), 12000); };
const menuItem = (key) => META.schema.flatMap((g) => g.items).find((i) => i.key === key);
function menuValue(i) {
  return i.type === "toggle" ? (S[i.key] ? "On" : "Off") : i.type === "choice" ? i.options.find((o) => o.value === S[i.key]).label
    : i.unit === "%" ? S[i.key] + "%" : S[i.key] + " " + i.unit;
}
function drawMenu() {
  if (!menuOpen) return;
  const b = status && status.battery;
  $("menu_list").replaceChildren(...MENU.map((key, n) => {
    const i = key === "TRIM" ? { label:"Straight-line trim" } : key === "CHARGED" ? { label:sure ? "Just charged? Once more" : "Car's battery" } : menuItem(key), li = document.createElement("li"), v = document.createElement("b");
    v.textContent = key === "CHARGED" ? (!b ? "" : b.weak ? "charge it" : b.known ? `about ${b.percent}%` : "?") : key === "TRIM" ? (tele ? (tele.trim > 0 ? "+" : "") + tele.trim : "no car") : menuValue(i);
    li.className = n === menuAt ? "at" : ""; li.append(i.label, v);
    li.onclick = () => { menuAt = n; menuMove(1); }; return li;
  }));
}
function menuMove(dir) {
  menuStay();
  const key = MENU[menuAt];
  if (key === "CHARGED") {                 // two presses, so a slip doesn't reset the count
    if (sure) { sure = false; api("/api/app", { do:"charged" }).then(() => said("Car's battery: counting from full")).catch(() => {}); }
    else { sure = true; setTimeout(() => { sure = false; drawMenu(); }, 4000); }
    drawMenu(); return;
  }
  if (key === "TRIM") { send({ type:"trim", dir:dir > 0 ? "right" : "left" }); setTimeout(drawMenu, 250); return; }
  const i = menuItem(key);
  if (i.type === "toggle") set(key, !S[key]);
  else if (i.type === "choice") { const v = i.options.map((o) => o.value); set(key, v[Math.max(0, Math.min(v.length - 1, v.indexOf(S[key]) + dir))]); }
  else set(key, Math.round(Math.max(i.min, Math.min(i.max, S[key] + dir * i.step)) * 100) / 100);
  drawMenu();
}
on("settings", drawMenu);
$("b_menu_close").onclick = () => openMenu(false);

on("wheelbutton", ({ action, down }) => {
  if (action.startsWith("nav_")) {
    clearInterval(menuHold);
    if (!down || !menuOpen) return;
    const go = { nav_up:() => { menuAt = (menuAt + MENU.length - 1) % MENU.length; menuStay(); drawMenu(); }, nav_down:() => { menuAt = (menuAt + 1) % MENU.length; menuStay(); drawMenu(); },
      nav_left:() => menuMove(-1), nav_right:() => menuMove(1) }[action];
    go(); menuHold = setInterval(go, 220); return;
  }
  if (!down) return;
  if (action === "menu") openMenu(!menuOpen);
  else if (action === "legend") showGuide($("legend").classList.contains("hidden"));
  else if (action === "photo") takePhoto();
  else if (action === "record") recorder ? stopRecording() : startRecording();
  else if (action === "recentre") { set("zoom", 1); said("Zoom 1x"); }
});

// ---------------------------------------------------------------- look around with the thumb stick
on("look", ({ x, y }) => { look = { x, y }; if (!gliding) { gliding = performance.now(); requestAnimationFrame(glide); } });

// ---------------------------------------------------------------- guide lines
// Where the wheels will roll, worked out on the floor in metres and then drawn into the picture:
// the car turns around a point beside its rear axle, and the phone measures how its camera is tilted.
const VIEW = { Wide:106, Normal:67, Zoom:27 }, REAR_AXLE = .15;      // degrees across the long side; metres behind the camera
function floorToPicture(x, y, cam) {                                 // x right, y ahead of the camera; null if behind it
  const p = cam.pitch * Math.PI / 180, r = cam.roll * Math.PI / 180, f = Math.max(cam.w, cam.h) / 2 / Math.tan(cam.view * Math.PI / 360);
  const deep = y * Math.cos(p) + cam.height * Math.sin(p); if (deep < .04) return null;
  const a = f * x / deep, b = f * (cam.height * Math.cos(p) - y * Math.sin(p)) / deep;
  return [cam.w / 2 + a * Math.cos(r) - b * Math.sin(r), cam.h / 2 + a * Math.sin(r) + b * Math.cos(r)];
}
function rolling(side, go, bend, axle) {                             // one wheel's place after rolling `go` metres
  if (Math.abs(bend) < .001) return [side, go - axle];
  const c = 1 / bend; return [c - (c - side) * Math.cos(bend * go), (c - side) * Math.sin(bend * go) - axle];
}
let gx = 0;
function drawLines() {
  const on = S.guides && videoPlaying;
  show("lines", !!on);
  if (!on) return;
  const g = status && status.car ? status.car.gear : 0, back = tilt ? tilt.front : S.reverse_camera && g >= 6;
  gx += ((tele ? tele.steer / 1000 : 0) - gx) * .35;
  const lens = (camcaps.lenses || []).find((l) => l.id === camcaps.lens), half = S.guide_width / 200, axle = back ? -REAR_AXLE : REAR_AXLE;
  const cam = { w:v.videoWidth, h:v.videoHeight, height:S.guide_height / 100, view:back ? VIEW.Normal : VIEW[lens && lens.name] || VIEW.Normal,
    pitch:(tilt ? tilt.pitch : 0) + S.guide_tilt, roll:tilt ? tilt.roll : 0 };
  const bend = gx / Math.max(.1, S.guide_turn / 200 - half) * (back ? -1 : 1), at = (side, go) => floorToPicture(...rolling(side, go, bend, axle), cam);
  const path = (points) => points.filter(Boolean).map((p, i) => `${i ? "L" : "M"}${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join(" ");
  const track = (side) => { const all = []; for (let d = .1; d <= 2.5 && Math.abs(bend * d) < 1.5; d += .1) all.push(at(side, d + Math.min(0, axle))); return path(all); };
  $("ln_l").setAttribute("d", track(-half)); $("ln_r").setAttribute("d", track(half));
  $("ln_t").setAttribute("d", [.5, 1, 2].filter((d) => Math.abs(bend * d) < 1.5).map((d) => path([at(-half, d + axle), at(half, d + axle)])).join(" "));   // half a metre, one, two
}
setInterval(() => { if (S.guides || !$("lines").classList.contains("hidden")) drawLines(); }, 33);

// ---------------------------------------------------------------- photos and recordings
const fileName = (ext) => { const d = new Date(Date.now() - new Date().getTimezoneOffset() * 6e4).toISOString(); return `RC Car ${d.slice(0, 10)} ${d.slice(11, 19).replaceAll(":", ".")}.${ext}`; };
const save = async (name, blob) => { const r = await fetch("/api/save?name=" + encodeURIComponent(name), { method:"POST", body:blob }); if (!r.ok) throw new Error("Couldn't save"); };
function takePhoto() {
  if (!videoPlaying) return said("No picture to save yet");
  const c = document.createElement("canvas"), side = S.rotation === "90" || S.rotation === "270";
  c.width = side ? v.videoHeight : v.videoWidth; c.height = side ? v.videoWidth : v.videoHeight;
  const g = c.getContext("2d"); g.translate(c.width / 2, c.height / 2); g.scale(S.mirror ? -1 : 1, 1); g.rotate(S.rotation * Math.PI / 180);
  g.drawImage(v, -v.videoWidth / 2, -v.videoHeight / 2);
  c.toBlob((b) => save(fileName("jpg"), b).then(() => said("Photo saved in Videos, RC Car"), (e) => said(e.message)), "image/jpeg", .93);
}
let recorder = null, recSince = 0;
function startRecording() {
  if (!videoPlaying) return said("No picture to record yet");
  const type = ["video/mp4;codecs=avc1.640028", "video/webm;codecs=h264", "video/webm"].find((t) => MediaRecorder.isTypeSupported(t));
  const name = fileName(type.startsWith("video/mp4") ? "mp4" : "webm");
  let queue = Promise.resolve();
  const r = recorder = new MediaRecorder(v.srcObject, { mimeType:type, videoBitsPerSecond:8e6 });
  r.ondataavailable = (e) => { if (e.data.size) queue = queue.then(() => save(name, e.data)).catch((x) => { said(x.message); stopRecording(); }); };
  r.onstop = () => { if (recorder === r) recorder = null; show("rec", false); queue.then(() => said("Video saved in Videos, RC Car")); };
  r.start(1000); recSince = Date.now(); show("rec", true); said("Recording");
}
function stopRecording() { if (recorder && recorder.state !== "inactive") recorder.stop(); }
setInterval(() => { if (recorder) { const t = Math.floor((Date.now() - recSince) / 1000); $("rec_t").textContent = `${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}`; } }, 500);

// ---------------------------------------------------------------- speed hold
on("cruise", (d) => { cruise = d.on; if (d.on) said("Holding this speed. Brake to stop."); drawGear(status && status.car ? status.car.gear : 0); });

// ---------------------------------------------------------------- arrow keys drive when there is no wheel
const KEYS = { ArrowUp:0, ArrowDown:0, ArrowLeft:0, ArrowRight:0, " ":0 };
let keySteer = 0;
const wheelOff = () => S.keys && status && status.car && !status.car.wheel && $("settings").classList.contains("hidden") && $("wizard").classList.contains("hidden");
addEventListener("keydown", (e) => { if (e.key in KEYS && wheelOff()) { KEYS[e.key] = 1; e.preventDefault(); if (document.activeElement) document.activeElement.blur(); } });
addEventListener("keyup", (e) => { if (e.key in KEYS) KEYS[e.key] = 0; });
const letGo = () => { for (const k in KEYS) KEYS[k] = 0; };
addEventListener("blur", letGo); document.addEventListener("visibilitychange", letGo);
setInterval(() => {
  if (!wheelOff() || !document.hasFocus()) { keySteer = 0; return; }
  const want = KEYS.ArrowRight - KEYS.ArrowLeft;                    // about a third of a second to full lock
  keySteer += Math.max(-.16, Math.min(.16, want - keySteer));
  send({ type:"keys", steer:Math.round(keySteer * 100) / 100, gas:KEYS.ArrowUp - KEYS.ArrowDown, brake:KEYS[" "] });
}, 50);

// ---------------------------------------------------------------- headlights by themselves
const eye = document.createElement("canvas"); eye.width = 32; eye.height = 18;
let darkFor = 0, brightFor = 0;
const brightness = () => { const g = eye.getContext("2d", { willReadFrequently:true }); g.drawImage(v, 0, 0, 32, 18);
  const p = g.getImageData(0, 0, 32, 18).data; let sum = 0; for (let i = 0; i < p.length; i += 4) sum += p[i] * .3 + p[i + 1] * .59 + p[i + 2] * .11; return sum / (p.length / 4); };
setInterval(() => {
  const g = status && status.car ? status.car.gear : 0;
  if (!S.auto_lights || !videoPlaying || g >= 6 || !camcaps.torch) { darkFor = brightFor = 0; return; }
  const b = brightness();
  darkFor = b < 38 ? darkFor + 1 : 0; brightFor = b > 125 ? brightFor + 1 : 0;       // far apart: its own light must not switch it off
  if (darkFor >= 3 && !S.headlights) { set("headlights", true); said("Headlights on"); darkFor = 0; }
  if (brightFor >= 6 && S.headlights) { set("headlights", false); said("Headlights off"); brightFor = 0; }
}, 1000);

// The cockpit: video, dashboard, start screen, warnings. Settings and setup: settings.js.
const $ = (id) => document.getElementById(id);
const show = (id, on) => $(id).classList.toggle("hidden", !on);
const v = $("v");

let ws, S = {}, status = null, camcaps = {};
let hideStart = false, forcePhone = false, videoPlaying = false, stopped = false;
let lastTele = 0, tele = null, videoText = "", phoneInfo = null, dipUntil = 0;
let tilt = null;                    // the phone's camera: pitch down and roll in degrees, front camera or not
let cruise = false, warnText = "", warnUntil = 0;
const POWER_DIP = 9;               // the car's board restarted because its voltage dropped
let look = { x:0, y:0 }, eyes = { x:0, y:0 };       // looking around with the thumb stick
const listeners = { setup: [], live: [], settings: [], status: [], camcaps: [], pressed: [], look: [], said: [], wheelbutton: [], cruise: [] };
const on = (type, fn) => listeners[type].push(fn);
const emit = (type, d) => listeners[type].forEach((fn) => fn(d));

function send(o) { if (ws && ws.readyState === 1) ws.send(JSON.stringify(o)); }
function diag(msg) { send({ type:"diag", msg }); }
async function api(path, body) {
  const r = await fetch(path, body ? { method:"POST", headers:{ "Content-Type":"application/json" }, body:JSON.stringify(body) } : {});
  const d = await r.json();
  if (!r.ok) throw new Error(d.error || "That didn't work.");
  return d;
}

// ---------------------------------------------------------------- connection to the app
function connect() {
  ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
  ws.onopen = () => send({ type:"hello", role:"viewer" });
  ws.onclose = () => { if (stopped) return; status = null; refresh(); setTimeout(connect, 700); };
  ws.onmessage = async (ev) => {
    const d = JSON.parse(ev.data);
    if (d.type === "offer") await answer(d.sdp);
    else if (d.type === "ice") {
      if (pc && pc.remoteDescription) { try { await pc.addIceCandidate(d.candidate); } catch (e) {} }
      else pendingIce.push(d.candidate);
    }
    else if (d.type === "telemetry") onTelemetry(d);
    else if (d.type === "status") { status = d; emit("status", d); refresh(); }
    else if (d.type === "settings") { S = d.values; applySettings(); emit("settings", S); }
    else if (d.type === "camcaps") { camcaps = d; emit("camcaps", d); }
    else if (d.type === "phoneinfo") { phoneInfo = d; refresh(); }
    else if (d.type === "tilt") tilt = d;
    else if (d.type === "hit") { warnText = `Hit! ${d.g} g`; warnUntil = performance.now() + 2500; refresh(); }
    else if (d.type === "bye") bye(d.restart);
    else if (listeners[d.type]) emit(d.type, d);
  };
}

function bye(restart) {
  stopped = true;
  if (pc) pc.close();
  if (restart) { $("bye_t").textContent = "Restarting…"; $("bye_p").textContent = "A new window opens in a moment."; }
  show("bye", true);
  engine(0);
  setTimeout(() => window.close(), 600);
}

// ---------------------------------------------------------------- video (WebRTC)
let pc, pendingIce = [], restartTimer = null, lastRestartAt = -9999;
let lastFrames = 0, frozenSince = 0, lastBytes = 0, lastStatsAt = 0;
let lastWait = 0, lastOut = 0, lastWork = 0, slow = 0;        // how late the picture is

function requestRestart(reason, delay) {
  if (restartTimer) return;
  restartTimer = setTimeout(() => {
    restartTimer = null;
    if (pc && pc.connectionState === "connected" && !frozenSince) return;
    lastRestartAt = performance.now();
    diag("video restart: " + reason);
    send({ type:"restart" });
  }, Math.max(delay, lastRestartAt + 4000 - performance.now(), 0));
}

async function answer(offer) {
  if (pc) pc.close();
  pendingIce = []; lastFrames = 0; frozenSince = 0; lastBytes = 0;
  setVideo(false, "Connecting…");
  const me = pc = new RTCPeerConnection({ iceServers: [] });
  pc.onicecandidate = (e) => { if (e.candidate) send({ type:"ice", candidate:e.candidate }); };
  pc.ontrack = (e) => {
    v.srcObject = e.streams[0] || new MediaStream([e.track]);
    try { e.receiver.playoutDelayHint = 0; e.receiver.jitterBufferTarget = 0; } catch (err) {}
  };
  pc.onconnectionstatechange = () => {
    if (pc !== me) return;
    const s = pc.connectionState;
    diag("video connection: " + s);
    if (s === "failed") { setVideo(false, "Couldn't connect. Trying again…"); requestRestart("connection failed", 500); }
    else if (s === "disconnected") { videoText = "Interrupted…"; refresh(); requestRestart("disconnected", 4000); }
  };
  await pc.setRemoteDescription(offer);
  for (const c of pendingIce) { try { await pc.addIceCandidate(c); } catch (e) {} }
  pendingIce = [];
  await pc.setLocalDescription(await pc.createAnswer());
  send({ type:"answer", sdp:pc.localDescription });
}

function setVideo(playing, text) { videoPlaying = playing; videoText = text; refresh(); }

setInterval(async () => {          // "connected" isn't enough: frames must keep arriving
  if (!pc || pc.connectionState !== "connected") return;
  let r = null, trip = 0;
  try { (await pc.getStats()).forEach((x) => {
    if (x.type === "inbound-rtp" && x.kind === "video") r = x;
    else if (x.type === "candidate-pair" && x.nominated && x.currentRoundTripTime) trip = x.currentRoundTripTime * 500;      // one way, ms
  }); } catch (e) { return; }
  r = r || { bytesReceived:0 };                 // connected but nothing sent yet counts as frozen
  const now = performance.now(), frames = r.framesDecoded || 0;
  const mbps = lastStatsAt ? (r.bytesReceived - lastBytes) * 8 / (now - lastStatsAt) / 1000 : 0;
  lastBytes = r.bytesReceived; lastStatsAt = now;
  if (frames > lastFrames) {
    frozenSince = 0;
    const wait = r.jitterBufferDelay || 0, out = r.jitterBufferEmittedCount || 0, work = r.totalDecodeTime || 0;
    const late = Math.round(trip + 1000 * (wait - lastWait) / Math.max(1, out - lastOut) + 1000 * (work - lastWork) / (frames - lastFrames));
    lastWait = wait; lastOut = out; lastWork = work;
    setVideo(true, `${Math.round(r.framesPerSecond || 0)} fps · ${mbps.toFixed(1)} Mbps · ${r.frameHeight || "?"}p · ${late} ms`);
    slow = late > 200 ? slow + 1 : 0;                                          // for the log: when, and why
    if (slow === 3 || slow && slow % 30 === 0) send({ type:"diag", msg:`video is ${late} ms late (network ${Math.round(trip)} ms), ${videoText}` });
  } else {
    frozenSince = frozenSince || now;
    if (now - frozenSince > 5000) { setVideo(false, frames ? "Picture froze. Reconnecting…" : "The phone isn't sending a picture. Check its screen is on."); requestRestart("no frames for 5 s", 0); }
  }
  lastFrames = frames;
}, 1000);

// ---------------------------------------------------------------- dashboard
const mid = (el, x) => { x = Math.max(-1, Math.min(1, x)); el.style.left = (x < 0 ? 50 + x * 50 : 50) + "%"; el.style.width = Math.abs(x) * 50 + "%"; };
const bar = (el, x) => { el.style.width = Math.max(0, Math.min(1, x)) * 100 + "%"; };
const gearName = (g) => g === 0 ? "N" : g >= 6 ? (S.gearbox === "auto" ? "R" : "R" + (g - 5)) : S.gearbox === "auto" ? "D" : String(g);

function drawGear(g) {
  $("gear").textContent = gearName(g);
  $("gear").classList.toggle("rev", g >= 6);
  $("gearsub").textContent = g === 0 ? "neutral" : g >= 6 ? "reverse" : cruise ? "holding speed" : S.slow_mode ? `slow, ${Math.min(S.slow_speed, S.top_speed)}%` : S.top_speed < 100 ? `limit ${S.top_speed}%` : "forward";
}

function onTelemetry(d) {
  if (d.reset === POWER_DIP && (!tele || tele.reset !== POWER_DIP || d.seq < tele.seq)) dipUntil = performance.now() + 12000;
  tele = d; lastTele = performance.now();
  mid($("f_steer"), d.steer / 1000); mid($("f_power"), d.escOff / 500);
  bar($("f_brake"), d.brake / 1000);
  const lvl = !d.link || !d.rssi ? 0 : d.rssi >= -55 ? 4 : d.rssi >= -65 ? 3 : d.rssi >= -75 ? 2 : 1;
  $("wifibars").className = "wifi l" + lvl;
  engine(Math.abs(d.escOff) / 500);
}

// The picture is sized here, not by the browser, so zoom, looking around and the guide lines agree.
// Zoom happens on this side: the phone's browser doesn't let a page zoom its camera.
function placeVideo() {
  const side = S.rotation === "90" || S.rotation === "270", vw = v.videoWidth || 16, vh = v.videoHeight || 9;
  const w = side ? vh : vw, h = side ? vw : vh, fits = Math.min(innerWidth / w, innerHeight / h), fills = Math.max(innerWidth / w, innerHeight / h);
  // Looking aside needs picture beyond the screen's edge. Enlarge only if there isn't enough, and only as far as you look.
  const room = (screen, size, much) => much ? screen * (1 + .5 * Math.abs(much)) / size : 0;
  const k = Math.max(fits, (S.fit === "fit" ? fits : fills) * (S.zoom || 1), room(innerWidth, w, eyes.x), room(innerHeight, h, eyes.y));
  const x = eyes.x * (S.look_flip ? -1 : 1) * Math.max(0, w * k - innerWidth) / 2, y = eyes.y * Math.max(0, h * k - innerHeight) / 2;
  for (const e of [v, $("lines")]) {
    e.style.width = vw * k + "px"; e.style.height = vh * k + "px";
    e.style.transform = `translate(-50%,-50%) translate(${-x}px,${-y}px) scale(${S.mirror ? -1 : 1},1) rotate(${S.rotation || 0}deg)`;
  }
  $("lines").setAttribute("viewBox", `0 0 ${vw} ${vh}`);
}
let gliding = 0;
function glide(now) {                        // the eyes follow the stick in about a fifth of a second
  const part = 1 - Math.exp(-Math.max(1, Math.min(50, now - gliding)) / 70); gliding = now;
  for (const a of ["x", "y"]) eyes[a] = Math.abs(look[a] - eyes[a]) < .004 ? look[a] : eyes[a] + (look[a] - eyes[a]) * part;
  placeVideo();
  if (eyes.x !== look.x || eyes.y !== look.y) requestAnimationFrame(glide); else gliding = 0;
}
v.addEventListener("resize", placeVideo); addEventListener("resize", placeVideo);

function applySettings() {
  placeVideo();
  v.style.filter = S.brightness === 100 && S.contrast === 100 ? "" : `brightness(${S.brightness}%) contrast(${S.contrast}%)`;
  const root = document.documentElement.style;
  root.setProperty("--hud", S.hud_size / 100); root.setProperty("--hud-o", S.hud_opacity / 100);
  root.setProperty("--accent", { blue:"#38bdf8", amber:"#f5c518", green:"#4ade80", red:"#ff6b61", white:"#f1f5f7" }[S.accent]);
  show("p_gear", S.hud_gear); show("p_bars", S.hud_bars); show("p_signal", S.hud_signal);
  refresh();
}

// ---------------------------------------------------------------- what's wrong, in plain words
function checks() {
  const c = status && status.car, w = c && c.wheelInfo;
  const urls = (status && status.phoneUrls) || [];
  const net = urls.length ? urls[0].url.match(/\/\/(\d+\.\d+\.\d+)\./)[1] : null;
  const wheel = !c ? ["wait", "Starting…"]
    : c.wheelStuck ? ["bad", "Not responding. Turn the wheel off and on again."]
    : w.ok ? ["ok", w.name] : ["bad", w.problem + (w.needsSetup ? "" : " Turn it on, and check it's in PC mode.")];
  const car = !c ? ["wait", "Starting…"]
    : c.netError ? ["bad", "This laptop has no network. Join your home WiFi."]
    : c.state === "live" ? ["ok", `Connected${tele && tele.rssi > -72 ? "" : ", weak signal"}. ${carBattery()}${carPower()}`]
    : c.state === "failsafe" ? ["wait", "Found it, connecting…"]
    : status.hotspot ? ["bad", status.hotspot]
    : ["wait", net ? "Looking for it. Switch the car on and wait 30 seconds. If its little screen stays on “WAIT”, it can't find a WiFi it knows. Your home WiFi and this laptop's hotspot both work."
                   : "This laptop isn't on a network. Join your home WiFi."];
  const i = status && status.phone && phoneInfo;
  const phone = status && status.phone ? ["ok", i ? `Connected, battery ${i.battery}%${i.charging ? ", charging" : ""}${phoneTrouble() ? ". " + phoneTrouble() : ""}` : "Connected"]
    : ["wait", "Open RC Car Camera on the phone in the car, with its WiFi on. Your home WiFi and this laptop's hotspot both work."];
  const video = videoPlaying ? ["ok", videoText] : ["wait", status && status.phone ? videoText || "Starting…" : "Waiting for the phone"];
  return [["Wheel and pedals", ...wheel], ["Car", ...car], ["Phone camera", ...phone], ["Video", ...video]];
}

// After repeated power dips the car limits its own motor for a while.
function carPower() {
  if (!tele) return "";
  if (tele.power < 100) return `. Its power dipped ${tele.dips} times, so it limits the motor to ${tele.power}%. ` +
    (tele.ver >= 5 ? "It gives the power back step by step when it stays steady." : "Switch the car off and on for full power.");
  return tele.reset === POWER_DIP ? ". Its power dipped and it restarted. If it keeps happening, check the power wires and that the steering moves freely." : "";
}

function phoneTrouble() {
  const i = status && status.phone && phoneInfo;
  return !i ? "" : i.heat >= 4 || i.temp >= 46 ? `The phone is hot (${Math.round(i.temp)}°C): let it cool down` : i.battery <= 20 && !i.charging ? `The phone's battery is low (${i.battery}%)` : "";
}

// ---------------------------------------------------------------- batteries and spoken warnings
let lostTold = -1e9, lostSaid = false, saidLost = -1;                  // -1 connected, 0 announced, else since when it's gone
function say(text) {
  if (!S.voice || !window.speechSynthesis) return;
  speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(text); u.lang = "en-US"; u.rate = 1.05; speechSynthesis.speak(u);
}
function warn(text, spoken) { warnText = text; warnUntil = performance.now() + 8000; alertDriver(spoken || text); }
function alertDriver(text) { setTimeout(() => say(text), chime()); }

function drawBattery(id, percent, text) {
  const e = $(id), icon = e.firstElementChild;
  show(id, S.hud_battery && text);
  icon.className = "batt" + (percent == null || percent > 40 ? "" : percent > 20 ? " mid" : " low");
  icon.firstElementChild.style.width = (percent || 0) + "%";
  e.lastElementChild.textContent = text;
}
const lasts = (min) => min >= 90 ? `${Math.round(min / 30) / 2} h` : `${min} min`;
function carBattery() {
  const b = status && status.battery;
  return !b ? "" : b.weak ? "It keeps switching off by itself: charge its battery" : b.known ? `Battery about ${b.percent}%, ${lasts(b.minutes)} left` : "Battery unknown: press “I charged the car” after charging it";
}
const told = {};
function lowBattery(name, percent, spoken) {           // once at 20, again at 10 and 5
  const at = percent == null ? 100 : percent <= 5 ? 5 : percent <= 10 ? 10 : percent <= 20 ? 20 : 100;
  if (at < (told[name] || 100)) warn(`${spoken}: about ${percent}% left`);
  if (at < (told[name] || 100) || percent > 25) told[name] = at;
}
let weakSince = 0, weakTold = -1e9, cutTold = false;
function watchLevels(live) {
  const i = status && status.phone && phoneInfo, b = status && status.battery, now = performance.now();
  drawBattery("batt_phone", i ? i.battery : null, i ? `Phone ${i.battery}%${i.charging ? ", charging" : i.hours ? ` · ${lasts(i.hours * 60)}` : ""}` : "");
  drawBattery("batt_car", b && b.known ? b.percent : null, !b ? "" : b.weak ? "Car: charge it" : b.known ? `Car ~${b.percent}% · ${lasts(b.minutes)}` : "Car ?");
  lowBattery("phone", i && !i.charging ? i.battery : null, "Phone battery is low");
  lowBattery("car", b && b.known && !b.weak ? b.percent : null, "Car battery is low");
  if (b && b.weak && !cutTold) warn("The car keeps switching off by itself. Charge its battery.");
  cutTold = !!(b && b.weak);
  if (!live || !tele || !tele.rssi || tele.rssi > -78) weakSince = 0;
  else if (!weakSince) weakSince = now;
  else if (now - weakSince > 2500 && now - weakTold > 30000) { weakTold = now; warn("Weak signal. Turn back.", "Weak signal"); }
}
$("b_charged").onclick = () => api("/api/app", { do:"charged" }).then(() => { $("b_charged").textContent = "Counting from full"; setTimeout(() => $("b_charged").textContent = "I charged the car", 3000); }).catch(() => {});

let wasLive = false, lastDraw = "";
function refresh() {
  if (stopped) return;
  const list = checks(), c = status && status.car;
  const driving = videoPlaying || hideStart;
  show("start", !driving || forcePhone);
  show("hud", driving && S.hud && !forcePhone);
  drawGear(c ? c.gear : 0);
  $("vstat").textContent = videoPlaying ? videoText : "no video";
  $("linktxt").textContent = c && c.state === "live" ? (tele ? tele.rssi + " dBm" : "car") : "no car";
  const html = JSON.stringify(list);
  if (html !== lastDraw) {
    lastDraw = html;
    $("checks").replaceChildren(...list.map(([name, st, text]) => {
      const li = document.createElement("li"), dot = document.createElement("span"), box = document.createElement("div");
      dot.className = "dot " + st;
      const b = document.createElement("b"); b.textContent = name;
      const p = document.createElement("div"); p.className = "dim"; p.textContent = text;
      box.append(b, p); li.append(dot, box); return li;
    }));
    const left = list.slice(0, 3).filter((x) => x[1] !== "ok").length;
    $("s_title").textContent = left === 0 ? "All connected" : left === 1 ? "Almost ready" : "Getting ready";
  }
  if (!status || !status.phone) phoneInfo = null;
  const u = status && status.phoneUrls && status.phoneUrls[0] && status.phoneUrls[0].url;
  $("purl").textContent = u || "no network";
  if (u && $("qr").dataset.u !== u) { $("qr").dataset.u = u; $("qr").src = "/qr.svg?i=0&t=" + Date.now(); }
  show("qrbox", !!u);
  const trying = !$("start").classList.contains("hidden") && list[0][1] === "ok" && ["127.0.0.1", "localhost"].includes(location.hostname);
  show("try", trying);
  if (trying) send({ type:"live" });           // ask for live wheel input for the next few seconds

  // one red banner for whatever stops you driving, one yellow hint for the driver
  const bad = driving && !status ? "Lost contact with the RC Car app. Reconnecting…"
    : driving && list[0][1] === "bad" ? (/^Wheel/.test(list[0][2]) ? "" : "Wheel: ") + list[0][2] + (S.keys && c && c.state === "live" ? " Until then the arrow keys drive." : "")
    : driving && list[1][1] !== "ok" ? (wasLive ? "Lost the car. Reconnecting…" : "Car not connected yet") : "";
  $("banner").textContent = bad; const menu = !$("settings").classList.contains("hidden") || !$("wizard").classList.contains("hidden");
  show("banner", !!bad && !menu);
  const live = !!(c && c.state === "live");
  if (!live) cruise = false;                 // every other ending is announced; the gear in here can be a second old
  watchLevels(live);
  const hint = live && c.notice || live && performance.now() < dipUntil && "The car's power dipped and it restarted." + (tele && tele.power < 100 ? ` Motor limited to ${tele.power}%.` : "") || performance.now() < warnUntil && warnText || phoneInfo && phoneInfo.battery > 20 && phoneTrouble();
  $("toast").textContent = hint || ""; show("toast", !!hint && driving && !menu);
  if (wasLive && !live && saidLost < 0) saidLost = performance.now();
  if (saidLost >= 0 && live) { if (lostSaid) say("Car connected"); lostSaid = false; saidLost = -1; }
  if (saidLost > 0 && performance.now() - saidLost > 1500) { saidLost = 0;                       // once per loss, and not again and again while it comes and goes
    if (performance.now() - lostTold > 30000) { lostTold = performance.now(); lostSaid = true; alertDriver("Lost the car"); } }
  if (live) wasLive = true; else if (!c) wasLive = false;
  if (!live) engine(0);
}

// ---------------------------------------------------------------- sound
let ac, eng;
function audio() { ac = ac || new AudioContext(); if (ac.state === "suspended") ac.resume(); return ac; }
// Like a car's own chimes: struck notes that ring out. [start, pitch] in seconds and Hz.
const CHIMES = {
  gong:  { notes:[[0, 659], [.42, 523]], ring:1.5, tone:[[1, 1], [2, .28], [3.01, .08]] },
  notes: { notes:[[0, 523], [.17, 659], [.34, 784]], ring:1.1, tone:[[1, 1], [4, .1]] },
  bell:  { notes:[[0, 988], [.5, 988], [1, 988]], ring:.6, tone:[[1, 1], [2.76, .18]] },
  beep:  { notes:[[0, 880], [.22, 880]], ring:.13, tone:[[1, .7]] },
};
function chime() {                          // returns how long to wait before speaking
  const c = CHIMES[S.chime]; if (!c) return 0;
  try {
    const a = audio(), out = a.createGain(), soft = a.createBiquadFilter(), t0 = a.currentTime + .02;
    out.gain.value = Math.pow(S.chime_volume / 100, 1.5) * .6; soft.type = "lowpass"; soft.frequency.value = 3200; soft.connect(out); out.connect(a.destination);
    for (const [at, hz] of c.notes) for (const [times, loud] of c.tone) {
      const o = a.createOscillator(), g = a.createGain(), t = t0 + at, end = t + c.ring / Math.sqrt(times);
      o.frequency.value = hz * times; g.gain.setValueAtTime(0, t); g.gain.linearRampToValueAtTime(loud, t + .012); g.gain.exponentialRampToValueAtTime(.0005, end);
      o.connect(g); g.connect(soft); o.start(t); o.stop(end + .02);
    }
  } catch (e) {}
  return (c.notes[c.notes.length - 1][0] + Math.min(.7, c.ring)) * 1000;
}
function engine(power) {
  const vol = (S.engine_volume || 0) / 100;
  if (!vol) { if (eng) eng.g.gain.value = 0; return; }
  if (!eng) {
    if (!power) return;
    const a = audio(), g = a.createGain(), f = a.createBiquadFilter(), o = a.createOscillator(), o2 = a.createOscillator();
    o.type = "sawtooth"; o2.type = "square"; f.type = "lowpass"; f.frequency.value = 500; g.gain.value = 0;
    o.connect(f); o2.connect(f); f.connect(g); g.connect(a.destination); o.start(); o2.start(); eng = { g, f, o, o2 };
  }
  const t = ac.currentTime, hz = 45 + power * 130;
  eng.o.frequency.setTargetAtTime(hz, t, .08); eng.o2.frequency.setTargetAtTime(hz / 2, t, .08);
  eng.f.frequency.setTargetAtTime(300 + power * 1500, t, .08);
  eng.g.gain.setTargetAtTime(vol * (.05 + power * .15), t, .08);
}

// ---------------------------------------------------------------- buttons and keys
const fullscreen = () => document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen().catch(() => {});
$("b_full").onclick = fullscreen;
$("b_novideo").onclick = () => { if (forcePhone) forcePhone = false; else hideStart = true; refresh(); };
$("b_phone").onclick = () => { if (videoPlaying) forcePhone = !forcePhone; else hideStart = !hideStart; refresh(); };
$("b_fix").onclick = () => { openSettings("connection"); setTimeout(() => $("b_find").click(), 100); };
on("live", (d) => { mid($("y_steer"), d.steer / 1000); bar($("y_gas"), d.gas / 1000); bar($("y_brake"), d.out[2] / 1000); $("y_gear").textContent = gearName(status && status.car ? status.car.gear : 0); });
$("b_quit").onclick = () => api("/api/app", { do:"quit" }).catch(() => {});
let idle;
function awake() { document.body.classList.remove("idle"); clearTimeout(idle);
  idle = setTimeout(() => { if ((videoPlaying || hideStart) && $("settings").classList.contains("hidden") && !forcePhone) document.body.classList.add("idle"); }, 3000); }
["mousemove", "mousedown", "keydown"].forEach((e) => addEventListener(e, awake)); awake();

setInterval(refresh, 1000);
connect();

// Settings screen (built from the schema in rccar/settings.py) and the guided setup.
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
const btn = (text, fn, cls) => { const b = el("button", cls, text); b.onclick = fn; return b; };

const TABS = [["driving", "Driving"], ["controls", "Controls"], ["car", "Car"], ["video", "Video"], ["display", "Display and sound"], ["connection", "Connection"]];
const CONTROLS = [
  ["Driving", [["steer", "Steering"], ["gas", "Gas"], ["brake", "Brake"], ["up", "Gear up"], ["down", "Gear down"], ["neutral", "Stop: neutral"], ["cruise", "Hold this speed"], ["slow", "Slow mode"], ["limit_down", "Speed limit down"], ["limit_up", "Speed limit up"], ["trim_left", "Trim left"], ["trim_right", "Trim right"], ["trim_reset", "Trim reset"]]],
  ["Camera", [["look_back", "Look back (hold)"], ["zoom_in", "Zoom in"], ["zoom_out", "Zoom out"], ["recentre", "Reset the view"], ["lens", "Next camera lens"], ["headlights", "Headlights"], ["horn", "Horn (from the phone)"], ["photo", "Take a photo"], ["record", "Record video"]]],
  ["Screen", [["menu", "Quick menu"], ["legend", "Show the button guide"], ["guides", "Guide lines"], ["hud", "Hide dashboard"]]],
];
const MUST_HAVE = ["steer", "gas", "brake", "up", "down"];

let META = null, tab = "driving", updaters = [], liveTimer = null, autoSetupDone = false;
const meta = api("/api/settings").then((d) => { META = d; S = d.values; applySettings(); }).catch(() => {});

const pending = {}; let sendTimer = null;
function set(key, value) {                       // apply at once, save a moment later
  S[key] = value; pending[key] = value; applySettings(); updaters.forEach((f) => f());
  clearTimeout(sendTimer);
  sendTimer = setTimeout(() => {
    const values = { ...pending }; for (const k in pending) delete pending[k];
    api("/api/settings", { values }).catch((e) => fail(e.message));
  }, 120);
}
function fail(msg) { const p = $("page").querySelector(".err") || $("page").insertBefore(el("p", "err note"), $("page").firstChild); p.textContent = msg; p.scrollIntoView({ block:"nearest" }); }

function row(name, help, control) {
  const r = el("div", "set"), left = el("div");
  left.append(el("div", "name", name)); if (help) left.append(el("div", "help", help));
  r.append(left, control); return r;
}

function item(i) {
  const c = el("div", "ctl"); let update;
  if (i.type === "slider") {
    const s = el("input"), o = el("output");
    Object.assign(s, { type:"range", min:i.min, max:i.max, step:i.step }); s.setAttribute("aria-label", i.label);
    s.oninput = () => set(i.key, +s.value);
    if (i.key === "chime_volume") s.onchange = () => chime();
    c.append(s, o);
    update = () => { if (document.activeElement !== s || +s.value !== S[i.key]) s.value = S[i.key]; o.textContent = `${S[i.key]}${i.unit === "%" ? "%" : " " + i.unit}`; };
  } else if (i.type === "toggle") {
    const b = btn("", () => set(i.key, !S[i.key]), "switch"); b.setAttribute("role", "switch"); b.setAttribute("aria-label", i.label);
    c.append(b); update = () => b.setAttribute("aria-checked", S[i.key]);
  } else if (i.type === "choice") {
    const g = el("div", "seg"), bs = i.options.map((o) => { const b = btn(o.label, () => { set(i.key, o.value); if (i.key === "chime") chime(); }); g.append(b); return [b, o.value]; });
    c.append(g); update = () => bs.forEach(([b, val]) => b.setAttribute("aria-pressed", S[i.key] === val));
  } else {
    const t = el("input"); t.type = "text"; t.placeholder = i.placeholder || ""; t.setAttribute("aria-label", i.label);
    t.onchange = () => set(i.key, t.value.trim()); c.append(t); update = () => { if (document.activeElement !== t) t.value = S[i.key]; };
  }
  const r = row(i.label, i.help, c);
  const all = () => { update(); r.classList.toggle("changed", S[i.key] !== META.defaults[i.key]); };
  updaters.push(all); all();
  return r;
}

function groups(page, name) {
  META.schema.filter((g) => g.tab === name).forEach((g) => { page.append(el("h3", "", g.title), ...g.items.map(item)); });
}
const resetButton = (name) => { const d = el("div", "row"); d.append(btn("Reset this page", () => api("/api/settings", { reset:name }).then((r) => { S = r.values; applySettings(); updaters.forEach((f) => f()); }).catch((e) => fail(e.message)))); return d; };

const PAGES = {
  driving(page) {
    page.append(el("h3", "", "Driving mode"));
    const m = el("div", "modes"), list = Object.entries(META.presets).map(([k, p]) => {
      const b = btn(p.label, () => api("/api/settings", { preset:k }).then((r) => { S = r.values; updaters.forEach((f) => f()); }).catch((e) => fail(e.message)));
      b.append(el("small", "", p.help)); m.append(b); return [b, p.values];
    });
    page.append(m);
    updaters.push(() => list.forEach(([b, vals]) => b.setAttribute("aria-pressed", Object.entries(vals).every(([k, x]) => S[k] === x))));
    groups(page, "driving"); page.append(resetButton("driving"));
  },
  controls(page) {
    const top = el("p", "note"), body = el("div"); page.append(el("h3", "", "Your wheel"), top);
    const bars = {};
    [["steer", "Steer", 1], ["gas", "Gas"], ["brake", "Brake"]].forEach(([k, name, m]) => {
      const g = el("div", "g"), t = el("div", "track" + (m ? " mid" : "")), f = el("div", "fill" + (k === "gas" || m ? "" : " red"));
      g.style.gridTemplateColumns = "90px 1fr"; t.append(f); g.append(el("span", "", name), t); page.append(g); bars[k] = f;
    });
    const pic = el("div"); page.append(pic, el("p", "note", "Press things: the bars should follow and the buttons light up. To change one, click Change below."), body);
    onLive = (d) => { mid(bars.steer, d.steer / 1000); bar(bars.gas, d.gas / 1000); bar(bars.brake, d.out[2] / 1000); };
    let drawn = null;
    const draw = () => {
      const w = status && status.car && status.car.wheelInfo, key = JSON.stringify(w || null);
      if (key === drawn) return; drawn = key;
      top.textContent = !w ? "Starting…" : w.ok ? w.name : w.problem;
      wheelPicture(pic); lightUp();
      body.replaceChildren();
      if (w && w.ok) CONTROLS.forEach(([title, rows]) => {
        body.append(el("h3", "", title));
        rows.filter(([k]) => w.shifter !== "h" || !["up", "down", "neutral"].includes(k)).forEach(([k, name]) => {
          const c = el("div", "ctl"), now = w.bindings[k];
          c.append(el("span", now ? "" : "dim", now || "not set"));
          if (now && !MUST_HAVE.includes(k)) c.append(btn("Clear", () => setup("clear:" + k), "quiet"));
          c.append(btn(now ? "Change" : "Set", () => setup("learn:" + k)));
          body.append(row(name, "", c));
        });
      });
      const d = el("div", "row"), b = btn("Set up everything again", () => setup("start"), w && w.ok ? "" : "primary");
      b.disabled = !w || !w.devices.length; d.append(b);
      body.append(el("h3", "", "New wheel?"), el("p", "note", "Guided setup takes about a minute and works with any wheel."), d);
    };
    updaters.push(draw);
    const trim = el("div", "ctl"), val = el("output");
    trim.append(btn("◀ Left", () => send({ type:"trim", dir:"left" })), val, btn("Right ▶", () => send({ type:"trim", dir:"right" })), btn("Reset", () => send({ type:"trim", dir:"reset" }), "quiet"));
    page.append(el("h3", "", "Straight-line trim"), row("Car pulls to one side?", "Nudge it until it drives straight. The car remembers this.", trim));
    updaters.push(() => { val.textContent = tele && status && status.car && status.car.state === "live" ? (tele.trim > 0 ? "+" : "") + tele.trim : "no car"; });
    const live = () => send({ type:"live" }); live(); liveTimer = setInterval(live, 1000);
  },
  car(page) {
    page.append(el("h3", "", "The car's own settings"));
    const box = el("div"); page.append(box); let shown = null;
    updaters.push(() => {
      const c = status && status.car, ip = c && c.state === "live" && tele && tele.ver >= 5 ? c.ip : c && c.state === "live" ? "old" : "";
      if (ip === shown) return; shown = ip; box.replaceChildren();
      if (!ip || ip === "old") { box.append(el("p", "note", ip ? "This car runs older software without its own settings page." : "Shows here as soon as the car is connected.")); return; }
      const f = el("iframe"); f.id = "carpage"; f.title = "Car settings"; f.src = `http://${ip}/`; box.append(f);
    });
  },
  video(page) {
    groups(page, "video");
    const lens = el("div", "seg"), r = row("Lens", "Widest usually feels best.", lens);
    page.insertBefore(r, page.children[1]);
    const draw = () => { const l = camcaps.lenses || []; r.classList.toggle("hidden", l.length < 2);
      lens.replaceChildren(...l.map((x, n) => { const b = btn(x.name || `Lens ${n + 1}`, () => send({ type:"cam", lens:x.id })); b.title = x.name; b.setAttribute("aria-pressed", x.id === camcaps.lens); return b; })); };
    onCaps = draw; draw(); page.append(resetButton("video"));
  },
  display(page) { groups(page, "display"); page.append(resetButton("display")); },
  connection(page) {
    page.append(el("h3", "", "Right now"));
    const list = el("ul", "checks"); page.append(list);
    updaters.push(() => list.replaceChildren(...checks().map(([n, st, t]) => { const li = el("li"), b = el("div"); b.append(el("b", "", n), el("div", "dim", t)); li.append(el("span", "dot " + st), b); return li; })));
    page.append(el("h3", "", "Something not working?"));
    const rep = el("div", "hidden"); rep.id = "report";
    const go = btn("Find the problem", async () => { go.disabled = true; go.textContent = "Checking… about 20 seconds";
      try { rep.textContent = (await api("/api/doctor", {})).text; } catch (e) { rep.textContent = e.message; }
      rep.classList.remove("hidden"); go.disabled = false; go.textContent = "Check again"; }, "primary"); go.id = "b_find";
    const d = el("div", "row"); d.style.margin = "8px 0 16px"; d.append(go, btn("Restart the app", () => api("/api/app", { do:"restart" }).catch(() => {})), btn("Open drive logs", () => api("/api/app", { do:"logs" }).catch((e) => fail(e.message))), btn("Open photos and videos", () => api("/api/app", { do:"media" }).catch((e) => fail(e.message))));
    page.append(d, rep, el("h3", "", "Phone"), el("p", "note", "Use the RC Car Camera app on the phone: no codes, no warnings. In a browser instead, you can stop the certificate warning: open this address on the phone once and install the file (Settings, Security, Install a certificate, CA certificate):"));
    const ca = el("p"); page.append(ca); updaters.push(() => { const u = status && status.phoneUrls && status.phoneUrls[0]; ca.textContent = u ? u.url.replace("/phone", "/ca.crt") : "no network"; });
    groups(page, "connection");
  },
};

let onLive = null, onCaps = null;
on("live", (d) => onLive && onLive(d)); on("camcaps", () => onCaps && onCaps());
on("settings", () => updaters.forEach((f) => f())); on("status", () => updaters.forEach((f) => f()));

function openSettings(name) {
  if (!META) { meta.then(() => META && openSettings(name)); return; }
  tab = name || tab; updaters = []; onLive = onCaps = null; clearInterval(liveTimer);
  show("settings", true); document.body.classList.remove("idle");
  $("tabs").replaceChildren(...TABS.map(([k, t]) => { const b = btn(t, () => openSettings(k)); b.setAttribute("role", "tab"); b.setAttribute("aria-selected", k === tab); return b; }));
  $("page").replaceChildren(); $("page").scrollTop = 0; PAGES[tab]($("page")); updaters.forEach((f) => f()); refresh();
}
function closeSettings() { show("settings", false); updaters = []; onLive = onCaps = null; clearInterval(liveTimer); refresh(); }
$("b_set").onclick = () => openSettings(); $("b_done").onclick = closeSettings;
$("settings").onclick = (e) => { if (e.target === $("settings")) closeSettings(); };

// ---------------------------------------------------------------- guided setup
let wz = null, ping = null;
const setup = (cmd) => send({ type:"setup", cmd });
on("setup", (d) => {
  const was = wz; wz = d.active ? d : null;
  show("wizard", d.active);
  if (d.active && !ping) ping = setInterval(() => setup("ping"), 2000);
  if (!d.active) { clearInterval(ping); ping = null; if (was) refresh(); return; }
  $("wz_steps").textContent = d.full ? `Step ${d.i + 1} of ${d.n}` : "Change control";
  $("wz_title").textContent = d.title; $("wz_hint").textContent = d.hint; $("wz_err").textContent = d.error;
  const t = d.step === "test"; show("wz_test", t); show("wz_move", ["left", "right", "center", "gas", "brake"].includes(d.step));
  bar($("wz_move").firstElementChild, d.movement);
  show("wz_ok", d.canConfirm); show("wz_save", t); $("wz_save").disabled = !d.canSave; show("wz_skip", d.canSkip); show("wz_back", d.i > 0);
  if (t) { const l = d.live; mid($("t_steer"), l.steer); bar($("t_gas"), l.gas); bar($("t_brake"), l.brake); $("t_gear").textContent = gearName(l.gear);
    $("t_gasok").textContent = l.gasOk ? "✓" : ""; $("t_brakeok").textContent = l.brakeOk ? "✓" : ""; $("wz_err").textContent = l.notice || ""; }
});
$("wz_ok").onclick = () => setup("confirm"); $("wz_save").onclick = () => setup("save"); $("wz_skip").onclick = () => setup("skip");
$("wz_back").onclick = () => setup("back"); $("wz_cancel").onclick = () => setup("cancel");
on("status", (d) => {              // a wheel we've never seen: start the setup by itself, once
  if (d.car && d.car.wheelInfo.needsSetup && !autoSetupDone && !wz) { autoSetupDone = true; setup("start"); }
});

addEventListener("keydown", (e) => {
  if (e.metaKey || e.ctrlKey || e.altKey || /^(INPUT|TEXTAREA)$/.test(e.target.tagName) && e.key !== "Escape") return;
  const inMenu = !$("settings").classList.contains("hidden");
  if (e.key === "Escape") { if (wz) setup("cancel"); else if (menuOpen) openMenu(false); else if (!$("legend").classList.contains("hidden")) showGuide(false); else if (inMenu) closeSettings(); else openSettings(); }
  else if (wz || inMenu) return;
  else if (menuOpen && e.key.startsWith("Arrow")) { const a = "nav_" + e.key.slice(5).toLowerCase(); emit("wheelbutton", { action:a, down:true }); emit("wheelbutton", { action:a, down:false }); }
  else if (e.key === "q") openMenu(!menuOpen); else if (e.key === "b") showGuide($("legend").classList.contains("hidden")); else if (e.key === "p") takePhoto();
  else if (e.key === "f") fullscreen(); else if (e.key === "h") set("hud", !S.hud);
  else if (e.key === "r") set("rotation", String((+S.rotation + 90) % 360)); else if (e.key === "m") set("mirror", !S.mirror);
  else return;
  e.preventDefault();
});

// The car's own web page. tools/sim_car.py serves this same text, so it can be worked on without the car.
#pragma once
static const char PAGE[] PROGMEM = R"HTML(<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>RC Car</title><style>
:root{color-scheme:dark;--bg:#0b0f12;--raise:#1a2127;--line:#2c363e;--ink:#f1f5f7;--dim:#a3b1ba;--accent:#38bdf8;--red:#ff5147;--amber:#f5c518;--green:#4ade80}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.45 "Segoe UI",system-ui,sans-serif}
main{max-width:680px;margin:0 auto;padding:22px 20px 60px}h1{font-size:24px;margin:0 0 4px}h2{font-size:18px;margin:32px 0 6px}
p{margin:0 0 10px}.dim{color:var(--dim)}.small{font-size:14px}.bad{color:var(--red)}.warn{color:var(--amber)}
button,input,select{font:inherit;color:var(--ink);background:var(--raise);border:1px solid var(--line);border-radius:8px;padding:9px 14px}
button{cursor:pointer}button:hover{border-color:#4a5963}button.go{background:var(--accent);border-color:var(--accent);color:#04202e;font-weight:650}
button:disabled{opacity:.45;cursor:default}:focus-visible{outline:3px solid var(--accent);outline-offset:2px}
.row{display:grid;grid-template-columns:1fr 250px;gap:6px 20px;align-items:center;padding:12px 0;border-bottom:1px solid var(--line)}
.row small{display:block;color:var(--dim);font-size:14px}.c{display:flex;gap:10px;align-items:center;justify-content:flex-end}
input[type=range]{flex:1;min-width:0;padding:0;accent-color:var(--accent);height:28px}output{min-width:58px;text-align:right;font-variant-numeric:tabular-nums}
.sw{width:54px;height:30px;border-radius:15px;padding:0;position:relative;background:#39454e;border:0}
.sw::after{content:"";position:absolute;top:4px;left:4px;width:22px;height:22px;border-radius:50%;background:#fff}
.sw[aria-checked=true]{background:var(--accent)}.sw[aria-checked=true]::after{left:28px}
ul{list-style:none;margin:0;padding:0}li{display:flex;gap:12px;justify-content:space-between;align-items:center;padding:9px 0;border-bottom:1px solid var(--line)}
.btns{display:flex;flex-wrap:wrap;gap:10px;margin-top:12px}#msg{position:fixed;left:50%;bottom:20px;transform:translateX(-50%);background:var(--amber);color:#241b00;font-weight:600;padding:11px 18px;border-radius:9px;max-width:92vw}
#msg:empty{display:none}@media(max-width:560px){.row{grid-template-columns:1fr}.c{justify-content:flex-start}}
</style></head><body><main>
<h1 id="head">RC Car</h1><p id="sub" class="dim">Connecting...</p><p id="alert" class="warn"></p>
<section id="wifi"><h2>WiFi</h2><p class="dim small">The car joins the strongest of these by itself.</p><ul id="nets"></ul>
<div class="btns"><button id="scan">Add a WiFi</button></div><div id="add" hidden><p class="btns"><select id="ssid" aria-label="WiFi name"></select>
<input id="other" placeholder="WiFi name" aria-label="WiFi name" maxlength="32" hidden><input id="pass" type="password" placeholder="Password" aria-label="Password" maxlength="64" autocomplete="off">
<button id="save" class="go">Save</button></p><p class="dim small">2.4 GHz only: the car can't see 5 GHz networks.</p></div></section>
<section id="sets"><h2>Steering</h2><div id="g1"></div><div class="btns"><button id="test">Test the steering</button></div>
<p class="dim small">Sweeps left and right twice while parked. It should move freely, without buzzing or stopping.</p>
<h2>Motor</h2><div id="g2"></div><h2>Saving power</h2><div id="g3"></div></section>
<section><h2>What happened</h2><ul id="log"></ul></section>
<section><h2>Car software</h2><p id="ver" class="dim"></p><div class="btns"><button id="restart">Restart the car</button><button id="undo">Go back to the previous version</button>
<button id="reset">Reset car settings</button></div><details style="margin-top:14px"><summary class="dim">Install an update file</summary><p class="btns"><input type="file" id="file" accept=".bin"><button id="up">Install</button></p></details></section>
</main><div id="msg" role="status"></div><script>
const $=i=>document.getElementById(i),E=(t,x)=>{const e=document.createElement(t);if(x!=null)e.textContent=x;return e};
const SETS=[["g1","trim","Straight ahead","If it pulls to one side.",-200,200,2,""],["g1","travelL","Full left","How far the wheels turn. Lower it if the servo buzzes at the end.",100,500,10,""],
["g1","travelR","Full right","",100,500,10,""],["g1","steerFlip","Swap left and right","If it steers the wrong way."],
["g2","power","Most power ever","A hard limit, whatever the laptop asks.",10,100,5,"%"],["g2","ramp","Time to full power","Longer is gentler on the battery.",0,3000,100," ms"],
["g2","motorMin","Motor starts at","Raise it until the car just creeps at the lightest touch of gas.",0,150,5,""],["g2","brake","Brake strength","",10,100,5,"%"],
["g3","rest","Rest the steering when parked","Lets go of the servo after a moment."],["g3","dimScreen","Screen sleeps while driving",""]];
let msgT,V={},st=null,busy={};
const say=t=>{$("msg").textContent=t;clearTimeout(msgT);msgT=setTimeout(()=>$("msg").textContent="",5000)};
async function api(p,b){const o=b?{method:"POST",headers:{"X-RC":"1"},body:new URLSearchParams(b)}:{};const c=new AbortController(),t=setTimeout(()=>c.abort(),7000);
try{const r=await fetch(p,{...o,signal:c.signal});const d=await r.json();if(!r.ok)throw Error(d.error||"That didn't work.");return d}catch(e){throw Error(e.name==="AbortError"||e instanceof TypeError?"The car isn't answering.":e.message)}finally{clearTimeout(t)}}
const up={};SETS.forEach(([g,k,n,h,lo,hi,step,u])=>{const r=E("div");r.className="row";const l=E("div",n);if(h)l.append(E("small",h));const c=E("div");c.className="c";
if(lo==null){const b=E("button");b.className="sw";b.setAttribute("role","switch");b.setAttribute("aria-label",n);b.onclick=()=>put(k,V[k]?0:1);c.append(b);up[k]=()=>b.setAttribute("aria-checked",!!V[k])}
else{const s=E("input"),o=E("output");Object.assign(s,{type:"range",min:lo,max:hi,step});s.setAttribute("aria-label",n);s.oninput=()=>{o.textContent=s.value+u;V[k]=+s.value;clearTimeout(busy[k]);busy[k]=setTimeout(()=>{busy[k]=0;put(k,+s.value)},180)};
c.append(s,o);up[k]=()=>{if(!busy[k]){s.value=V[k];o.textContent=V[k]+u}}}r.append(l,c);$(g).append(r)});
async function put(k,v){try{V=(await api("/api/settings",{[k]:v}));draw()}catch(e){say(e.message)}}
const draw=()=>Object.values(up).forEach(f=>f());
const ago=s=>s<90?Math.round(s)+" s ago":s<5400?Math.round(s/60)+" min ago":s<129600?Math.round(s/3600)+" h ago":Math.round(s/86400)+" days ago";
const EV=["","Switched on","Power dipped and it restarted","Software crashed, restarted","Software froze, restarted","Restarted","WiFi was stuck, switched it off and on","Joined WiFi","Lost WiFi","Laptop connected","Lost the laptop (WiFi was fine)","Setup WiFi opened","Updated","Went back to the previous version","Safe mode: crashed 3 times"];
async function log(){const d=await api("/api/log");$("log").replaceChildren(...d.events.slice(0,14).map(e=>{const l=E("li"),a=E("span",EV[e.c]+(e.why?": "+e.why:"")+(e.rssi?" ("+e.rssi+" dBm)":""));if([2,3,4,14].includes(e.c))a.className="bad";
const w=e.b===d.boot?ago(d.up-e.up):e.t?ago(d.now?d.now-e.t:Date.now()/1000-e.t):"earlier";const t=E("span",w);t.className="dim small";l.append(a,t);return l}));if(!d.events.length)$("log").append(E("li","Nothing yet"))}
async function tick(){try{const s=st=await api("/api/status");$("head").textContent=s.laptop?"Ready to drive":s.wifi?"Car is online":"Car needs WiFi";
$("sub").textContent=[s.wifi&&s.wifi+" ("+s.rssi+" dBm)",s.ip,"on for "+(s.up<120?s.up+" s":Math.round(s.up/60)+" min")].filter(Boolean).join(", ");
$("alert").textContent=s.power<100?"Its power dipped "+s.dips+" times, so the motor is limited to "+s.power+"% for a few minutes.":s.dips?"Its power has dipped "+s.dips+(s.dips>1?" times":" time")+" since it was switched on.":!s.wifi&&s.problem?"Last try: "+s.problem:"";
$("ver").textContent="Version "+s.fw+(s.pending?", checking itself":"")+". Buttons: tap BOOT for the menu, hold to pick."+(s.pin?" Extra button found on pin "+s.pin+".":"");$("undo").disabled=!s.undo||s.pending;$("test").disabled=s.moving;
$("nets").replaceChildren(...s.nets.map(n=>{const l=E("li"),a=E("span",n.n+(n.n===s.wifi?" (connected)":""));l.append(a);if(n.s){const b=E("button","Forget");b.onclick=()=>confirm("Forget "+n.n+"?")&&api("/api/wifi",{forget:n.n}).then(tick,e=>say(e.message));l.append(b)}else l.append(E("span","built in"));return l}));
}catch(e){$("sub").textContent=e.message+" Trying again..."}}
$("scan").onclick=async()=>{$("add").hidden=false;$("scan").disabled=true;const d=await api("/api/seen").catch(()=>({seen:[]}));const s=$("ssid");s.replaceChildren(...d.seen.map(x=>{const o=E("option",x.n+(x.r>-60?"  strong":x.r>-75?"":"  weak"));o.value=x.n;return o}));const o=E("option","Another name...");o.value="";s.append(o);s.onchange();$("scan").disabled=false};
$("ssid").onchange=()=>{$("other").hidden=!!$("ssid").value};
$("save").onclick=async()=>{const n=$("ssid").value||$("other").value.trim();try{await api("/api/wifi",{ssid:n,pass:$("pass").value});$("pass").value="";$("add").hidden=true;say("Saved. The car is joining "+n+" now. Put this device back on your own WiFi.")}catch(e){say(e.message)}};
const act=(id,q,t)=>$(id).onclick=()=>{if(!q||confirm(q))api("/api/do",{what:id}).then(()=>say(t),e=>say(e.message))};
act("test","","Testing for 6 seconds");act("restart","","Restarting, back in about 10 seconds");act("undo","Go back to the previous car software?","Going back, about 15 seconds");act("reset","Reset steering and motor settings to standard? WiFi is kept.","Done");
$("reset").addEventListener("click",()=>setTimeout(load,600));
$("up").onclick=async()=>{const f=$("file").files[0];if(!f)return say("Choose the .bin file first");const d=new FormData();d.append("f",f);$("up").disabled=true;say("Installing, don't switch the car off");
try{const r=await fetch("/update",{method:"POST",headers:{"X-RC":"1"},body:d});const j=await r.json();say(r.ok?"Installed. The car is restarting.":j.error)}catch(e){say("The connection dropped. The car keeps its current version.")}$("up").disabled=false};
const load=async()=>{try{V=await api("/api/settings");draw()}catch(e){}};
(async()=>{await tick();await load();log().catch(()=>{});setInterval(tick,3000);setInterval(()=>log().catch(()=>{}),15000)})();
</script></body></html>)HTML";

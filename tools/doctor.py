"""
Problem finder: checks everything between the laptop, the car, the phone and the wheel,
and says what to fix. In the app: Settings > Connection > Find the problem. Or:

    python launch.py --doctor        (or: python tools/doctor.py)

It only looks (and sends neutral probe packets, which the car ignores safely);
it changes nothing.
"""

import json
import os
import subprocess
import sys
import time
import urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
from rccar import config, controls, discovery, mdns, netinfo, protocol  # noqa: E402

problems = []


def head(title):
    print(f"\n== {title} " + "=" * max(0, 60 - len(title)))


def ok(msg):
    print(f"  ok    {msg}")


def warn(msg, fix=None):
    print(f"  WARN  {msg}")
    if fix:
        print(f"        -> {fix}")
        problems.append(fix)


def info(msg):
    print(f"        {msg}")


def network_profiles():
    """Windows network category per interface (Public blocks inbound connections)."""
    if sys.platform != "win32":
        return {}
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-NetConnectionProfile | Select-Object InterfaceAlias,NetworkCategory,Name "
             "| ConvertTo-Json -Compress"],
            capture_output=True, text=True, timeout=20,
            creationflags=subprocess.CREATE_NO_WINDOW).stdout
        rows = json.loads(out) if out.strip() else []
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}
    if isinstance(rows, dict):
        rows = [rows]
    cat = {0: "Public", 1: "Private", 2: "DomainAuthenticated"}
    return {r["InterfaceAlias"]: cat.get(r["NetworkCategory"], str(r["NetworkCategory"]))
            for r in rows}


def app_status():
    """What the running app knows, or None if it isn't running."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{config.LOCAL_PORT}/api/status", timeout=3) as r:
            return json.load(r)
    except (OSError, ValueError):
        return None


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    print("RC car: checking everything")
    app = app_status()

    head("Laptop network interfaces")
    ifaces = netinfo.interfaces(max_age=0)
    profiles = network_profiles()
    for i in ifaces:
        prof = profiles.get(i.name)
        info(f"{i.kind:9} {i.name or '?':24} {i.ip}/{i.network.prefixlen}"
             + (f"   [{prof} network]" if prof else ""))
    lans = netinfo.lan_interfaces()
    if not lans:
        warn("No LAN connection at all.", "Connect the laptop's Wi-Fi to the car's network.")
    if any(i.kind == "vpn" for i in ifaces):
        info("(VPN/virtual adapters are ignored for the car and phone — that's expected.)")

    head("Car")
    cached = discovery.load_cached_ip()
    info(f"last known address: {cached or 'none yet'}")
    via_mdns = mdns.resolve_host(config.CAR_HOSTNAME, timeout=2.0)
    info(f"mDNS {config.CAR_HOSTNAME}.local: {', '.join(via_mdns) or 'no answer'}")
    car = (app or {}).get("car") or {}
    if car.get("ip"):
        # The app is talking to it right now. A second controller sending probes could
        # disturb the drive, so just report what the app sees.
        ip, via, tele = car["ip"], car.get("via"), None
        info(f"the app is connected to it: {car.get('state')}")
    else:
        ip, via, tele = discovery.find_car(timeout=8)
    if not ip:
        warn("The car did not answer (tried last-known IP, mDNS, OS resolver, broadcast).",
             "Switch the car off and on, and wait 30 seconds. Its little screen should show an address"
             + (" starting with " + " or ".join(f"{i.ip.rsplit('.', 1)[0]}.x" for i in lans) + "." if lans else ".")
             + " Still says 'Looking for WiFi' = it can't find its WiFi: turn on the WiFi or hotspot it"
             " knows (2.4 GHz). A different address = it joined another WiFi: connect this laptop to that one."
             " Dark screen or restarting = car battery/power.")
    else:
        ok(f"car answered at {ip} (found via {via})")
        iface = netinfo.iface_for(ip)
        if iface:
            ok(f"laptop reaches it through {iface.label()}")
        else:
            warn(f"no laptop interface is on the car's subnet ({ip}); traffic goes via a router",
                 "Join the laptop to the same WiFi as the car.")
        if tele:
            info(f"link {'live' if tele['link'] else 'idle/failsafe (normal when nothing is driving)'}, "
                 f"car WiFi {tele['rssi']} dBm, heap {tele['heap']} KB, "
                 f"last boot: {protocol.reset_name(tele['reset'])}")
            if tele["reset"] in protocol.FAULT_RESETS:
                warn(f"the car's last reboot was a fault: {protocol.reset_name(tele['reset'])}",
                     "Check power (brownout) / run tools/analyze_log.py on the latest drive log.")
            if tele.get("dips"):
                warn(f"{tele['dips']} power dip(s) since the car was switched on; motor limited to {tele['power']}%",
                     "Switch the car off and on for full power. Steering that binds, buzzes or gets hot is the first suspect.")
            if tele.get("wifiDrops"):
                info(f"car lost its WiFi {tele['wifiDrops']} time(s) since switched on (last reason {tele['wifiReason']})")
            if tele["rssi"] and tele["rssi"] < -75:
                warn(f"weak car WiFi ({tele['rssi']} dBm)", "Move the car/router closer, or add an antenna.")
        svc = mdns.car_service(2.0)
        fw = next((s["txt"].get("fw") for s in svc if s["txt"].get("fw")), None)
        info(f"firmware: {fw or '1.x (no version advertised; 2.x adds rollback protection)'}")
        if not via_mdns:
            info(f"(mDNS didn't answer, but {via} did — fine, discovery tries all of them.)")

    head("Phone")
    cands = netinfo.phone_candidates(ip)
    if cands:
        best = cands[0]
        ok(f"phone should open  https://{best.ip}:{config.HTTPS_PORT}/phone   ({best.label()})")
        prof = profiles.get(best.name)
        if prof == "Public":
            warn(f"Windows treats '{best.name}' as a PUBLIC network, which blocks the phone from "
                 f"reaching this laptop.",
                 f"Settings -> Network & internet -> {best.name} -> Network profile type: Private "
                 f"(or allow Python through Windows Firewall on Public networks).")
    else:
        warn("no LAN address for the phone to reach", "Connect the laptop to the car's WiFi.")

    head("App")
    if app is None:
        info("not running: start it with the RC Car icon")
    else:
        ok("running")
        info(f"phone connected: {'yes (' + str(app.get('phoneAddr')) + ')' if app.get('phone') else 'no'}")
        if not app.get("phone"):
            warn("the phone isn't connected", "On the phone in the car: join the same WiFi and "
                                              "open RC Car Camera.")

    head("Wheel")
    try:
        from rccar.devices import open_devices
        src = open_devices()
        for _ in range(20):
            src.poll()
            time.sleep(0.02)
        for d in src.devs.values():
            info(f"{d.name}: {len(d.axes)} axes, {len(d.buttons)} buttons")
        profile, problem, setup = controls.choose_profile(src.devs, controls.load_profiles())
        if profile:
            ok(f"ready: {profile['name']}")
        elif setup:
            warn(problem, "Open Settings > Controls and run the guided setup.")
        else:
            warn(problem, "Turn the wheel on, check its USB and pedal cables, and make sure it's in PC mode.")
    except Exception as e:
        warn(f"couldn't read controllers: {e}", "Restart the laptop.")

    head("Summary")
    if problems:
        for p in dict.fromkeys(problems):
            print(f"  * {p}")
    else:
        print("  Nothing wrong found.")


if __name__ == "__main__":
    main()

// Runs the car's real driving code (firmware/car_link_rx/drive.h) on this PC, in simulated time.
// Built and run by tests/test_firmware.py.
#include "../firmware/car_link_rx/drive.h"
#include "../firmware/car_link_rx/quiet.h"
#include <stdio.h>

static int failures = 0;
#define CHECK(what, cond) do { if (!(cond)) { failures++; printf("FAIL %s (line %d)\n", what, __LINE__); } } while (0)

struct Rig {
  Drive d; uint32_t t = 1000, seq = 0; DrivePacket p = {}; bool sending = true; DriveOut o = {};
  int minEsc = 1500, maxEsc = 1500;
  Rig(int version = 2) { p.magic = DRIVE_MAGIC; p.version = (uint8_t)version; }
  void run(int ms) {
    minEsc = maxEsc = d.escUs;
    for (int i = 0; i < ms; i++, t++) {
      if (sending && t % 20 == 0) { p.seq = ++seq; d.packet(p, t, true); }
      o = d.step(t); o = d.step(t);                     // twice per ms: must not double the ramps
      if (o.escUs < minEsc) minEsc = o.escUs;
      if (o.escUs > maxEsc) maxEsc = o.escUs;
      if (o.escUs < 1000 || o.escUs > 2000 || o.steerUs < 1000 || o.steerUs > 2000) { CHECK("pulse in range", false); return; }
    }
  }
  void set(int gear, int drive, int brake = 0, int steer = 0) { p.gear = (uint8_t)gear; p.drive = (int16_t)drive; p.brake = (uint16_t)brake; p.steer = (int16_t)steer; }
};

int main() {
  { Rig r; r.run(500); CHECK("starts neutral", r.o.escUs == 1500);
    r.set(3, 600); r.run(100); CHECK("eases in", r.o.escUs > 1560 && r.o.escUs < 1650);
    r.run(600); CHECK("exact power in v2", r.o.escUs == 1800);
    r.set(3, 0); r.run(90); CHECK("letting go is quick", r.o.escUs == 1500); }

  { Rig r(1); r.run(100); r.set(1, 1000); r.run(800); CHECK("v1 1st gear is a fifth", r.o.escUs == 1600);
    r.set(5, 1000); r.run(800); CHECK("v1 5th gear is full", r.o.escUs == 2000);
    r.set(0, 0); r.run(500); r.set(6, -1000); r.run(1200); CHECK("v1 reverse is half", r.o.escUs == 1250); }

  { Rig r; r.set(5, 1000); r.run(800); CHECK("gas down at start: stays put", r.maxEsc == 1500 && !r.d.armed);
    r.set(5, 0); r.run(60); r.set(5, 1000); r.run(800); CHECK("released once: drives", r.o.escUs == 2000);
    r.sending = false; r.run(240); CHECK("short gap: carries on", r.o.escUs == 2000);
    r.run(300); CHECK("still holding", r.o.escUs == 2000);
    r.run(250); CHECK("failsafe: neutral", r.o.escUs == 1500 && r.d.state == DRV_BLOCKED);
    r.sending = true; r.run(700); CHECK("back within 1.5 s: drives on", r.o.escUs > 1900);
    r.sending = false; r.run(3000); r.sending = true; r.run(800);
    CHECK("long gap with the gas down: stays put", r.o.escUs == 1500 && r.maxEsc == 1500); }

  { Rig r; r.run(100); r.set(6, -100); r.run(90); CHECK("reverse tap", r.minEsc == 1300);
    r.run(110); r.run(300); CHECK("slow reverse", r.o.escUs == 1450 && r.minEsc >= 1450);
    r.set(6, -30); r.run(200); CHECK("very fine reverse", r.o.escUs == 1485);
    r.set(8, -350); r.run(500); CHECK("third reverse, no new tap", r.o.escUs == 1325 && r.minEsc == 1325);
    r.set(6, -350, 800); r.run(200); CHECK("brake in reverse: neutral", r.o.escUs == 1500 && r.maxEsc == 1500); }

  { Rig r; r.run(100); r.set(2, 500); r.run(700); r.set(2, 0, 1000); r.run(300); CHECK("brakes", r.o.escUs == 1100);
    r.set(2, 0, 0); r.run(200); r.set(2, 0, 1000); r.run(300); CHECK("second press can't reverse the car", r.minEsc == 1500);
    r.set(2, 500, 1000); r.run(300); CHECK("brake beats gas", r.maxEsc == 1500);
    r.set(2, 500); r.run(700); r.set(2, 500, 1000); r.run(300); CHECK("brakes again after driving", r.o.escUs == 1100); }

  { Rig r; r.d.s.motorMin = 60; r.d.s.power = 50; r.run(100); r.set(1, 1000); r.run(900);
    CHECK("power limit with motor minimum", r.o.escUs == 1500 + 60 + 500 * 440 / 1000);
    r.set(1, 10); r.run(300); CHECK("smallest pedal already turns the motor", r.o.escUs >= 1560 && r.o.escUs < 1570);
    r.d.dipPower = 50; r.set(1, 1000); r.run(900); CHECK("dip limit on top", r.o.escUs == 1500 + 60 + 250 * 440 / 1000); }

  { Rig a, b; b.d.gentle = true; a.run(100); b.run(100); a.set(5, 1000); b.set(5, 1000); a.run(200); b.run(200);
    CHECK("half as fast after a dip", b.o.escUs - 1500 < (a.o.escUs - 1500) * 6 / 10 && b.o.escUs > 1550);
    Rig c; c.run(100); c.set(5, 1000, 0, 1000); c.run(100); Rig e; e.run(100); e.set(5, 1000); e.run(100);
    CHECK("slower while the servo moves", c.o.escUs < e.o.escUs); }

  { Rig r; r.run(100); r.set(1, 0, 0, 1000); r.run(400); CHECK("right is a lower pulse when flipped", r.o.steerUs == 1100);
    r.run(900); CHECK("eases off at full lock", r.o.steerUs == 1140 && r.o.servoOn);
    r.d.s.travelR = 200; r.run(300); CHECK("less travel to the right", r.d.steerUs == 1300);
    r.set(1, 0, 0, -1000); r.run(400); CHECK("left unchanged", r.d.steerUs == 1900);
    r.d.s.steerFlip = 0; r.run(500); CHECK("other way round", r.d.steerUs == 1100); }

  { Rig r; r.run(300); CHECK("servo on at first", r.o.servoOn); r.run(1800); CHECK("rests when parked", !r.o.servoOn);
    r.set(0, 0, 0, 300); r.run(60); CHECK("wakes to steer", r.o.servoOn); r.run(1800); CHECK("rests again", !r.o.servoOn);
    r.set(1, 0, 0, 300); r.run(2500); CHECK("never rests in gear", r.o.servoOn);
    r.d.s.rest = 0; r.set(0, 0); r.run(4000); CHECK("can be switched off", r.o.servoOn); }

  { Rig r; r.run(100); r.p.flags = FLAG_TRIM_R; r.run(40); r.p.flags = 0; r.run(40); CHECK("one press, one step", r.d.s.trim == 2 && r.d.trimChanged);
    r.p.flags = FLAG_TRIM_L; r.run(20000); CHECK("trim stops at its limit", r.d.s.trim == -200);
    r.p.flags = FLAG_TRIM_RST; r.run(60); CHECK("trim reset", r.d.s.trim == 0); }

  { Rig r; r.run(100); r.d.startSteeringTest(r.t); int lo = 1500, hi = 1500;
    for (int i = 0; i < 6100; i++) { r.run(1); if (r.o.steerUs < lo) lo = r.o.steerUs; if (r.o.steerUs > hi) hi = r.o.steerUs; }
    CHECK("steering test sweeps both ways", lo < 1130 && hi > 1870 && !r.d.testing(r.t)); CHECK("ends straight", abs(r.d.steerUs - 1500) < 30);
    r.set(1, 500); r.run(500); r.d.startSteeringTest(r.t); CHECK("no test while driving", !r.d.testing(r.t));
    r.set(0, 0); r.run(500); r.d.startSteeringTest(r.t); r.run(200); r.set(1, 500); r.run(100); CHECK("driving off ends the test", !r.d.testing(r.t)); }

  { Rig r; r.run(200); CHECK("older laptop software: hearing it is enough", r.d.heard(r.t));
    r.p.flags = FLAG_HEARD; r.run(200); CHECK("we hear each other", r.d.heard(r.t) && r.d.s.trim == 0);
    r.p.flags = 0; r.run(800); CHECK("a hiccup is fine", r.d.heard(r.t));
    r.run(400); CHECK("notices that only one side hears", r.d.live(r.t) && !r.d.heard(r.t));
    r.run(300000); CHECK("and doesn't get used to it", !r.d.heard(r.t));
    r.p.flags = FLAG_HEARD; r.run(60); CHECK("both again", r.d.heard(r.t));
    r.sending = false; r.run(2000); CHECK("silence is not heard", !r.d.heard(r.t)); }

  { Rig r; r.run(100); r.p.flags = FLAG_BYE; r.run(40); CHECK("hears the goodbye", r.d.bye); r.p.flags = 0; r.run(40); CHECK("and the next hello", !r.d.bye); }

  { // the laptop goes silent
    struct Q { Quiet q; uint32_t t = 100000, joined = 5000; bool here = true, unheard = false, seen = true, may = true;
      int run(uint32_t ms, QuietDo want) {               // ms until it does something; -1: nothing. want: what it should be
        for (uint32_t i = 0; i < ms; i += 10, t += 10) { QuietDo d = q.step(t, joined, here, unheard, seen, may); if (d != QUIET_WAIT) { joined = t; return d == want ? (int)i : -2; } }
        return -1; } };
    { Q q; CHECK("all well: does nothing", q.run(600000, QUIET_REJOIN) == -1);
      q.here = false; q.unheard = true; int ms = q.run(60000, QUIET_RADIO); CHECK("can't make itself heard: radio restart within 2 s", ms >= 1400 && ms <= 2000); }
    { Q q; q.run(1000, QUIET_WAIT); q.here = false; int ms = q.run(60000, QUIET_REJOIN); CHECK("silence: joins again", ms >= 2900 && ms <= 3100);
      ms = q.run(60000, QUIET_RADIO); CHECK("still silent: radio restart", ms >= 5900 && ms <= 6100);
      q.may = false; ms = q.run(60000, QUIET_REJOIN); CHECK("then patiently", ms >= 29900); ms = q.run(200000, QUIET_REJOIN); CHECK("and more so", ms >= 119900); }
    { Q q; q.run(1000, QUIET_WAIT); q.here = q.may = false; CHECK("app closed: joins again", q.run(60000, QUIET_REJOIN) > 0); CHECK("but no restart", q.run(60000, QUIET_REJOIN) > 0); }
    { Q q; q.run(1000, QUIET_WAIT); q.here = q.may = false; for (int i = 0; i < 5; i++) q.run(200000, QUIET_REJOIN);
      q.may = q.unheard = true; CHECK("app opened again: time to say hello", q.run(1000, QUIET_RADIO) == -1);
      q.here = true; q.unheard = false; CHECK("met", q.run(1000, QUIET_WAIT) == -1); }
    { Q q; q.run(1000, QUIET_WAIT); q.here = false; q.unheard = true; q.t = 0xFFFFFC00u; q.q.since = q.q.muteMs = q.t; q.joined = q.t - 9000; int ms = q.run(60000, QUIET_RADIO); CHECK("clock wrap", ms >= 1400 && ms <= 2000); }
    { Q q; q.seen = q.here = false; q.joined = q.t; CHECK("never met a laptop: every two minutes", q.run(110000, QUIET_REJOIN) == -1); } }

  { Rig r; r.run(100); r.t = 0xFFFFFF00u; r.sending = true; r.d.packet(r.p, r.t, true); r.set(2, 400); r.run(100); r.set(2, 0); r.run(100); r.set(2, 400); r.run(900);
    CHECK("clock wrapping after 49 days", r.o.escUs == 1700); }

  { CarSettings s; CHECK("limits", changeSetting(s, "power", 900) && s.power == 100 && changeSetting(s, "trim", -999) && s.trim == -200 && !changeSetting(s, "nope", 1));
    s.ramp = 32000; s.travelL = -5; cleanSettings(s); CHECK("bad saved values repaired", s.ramp == 3000 && s.travelL == 100); }

  { Rig r; r.run(200); uint32_t was = r.d.lost; r.seq += 5; r.run(40); CHECK("counts missed packets", r.d.lost == was + 5);
    DrivePacket q = r.p; q.seq = 900000; r.d.packet(q, r.t, false); CHECK("another sender isn't loss", r.d.lost == was + 5); r.run(1100); CHECK("rate", r.d.pps >= 48 && r.d.pps <= 52); }

  printf(failures ? "%d failed\n" : "driving code ok\n", failures);
  return failures ? 1 : 0;
}

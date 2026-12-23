// How the car drives: laptop commands in, servo and motor pulses out.
//
// Plain C++ with no Arduino or WiFi in it, so tests/firmware_test.cpp runs the very same code on
// a PC. Everything that can hurt the car or a finger is decided here.
#pragma once
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

// ---- wire format, shared with rccar/protocol.py ----
#pragma pack(push, 1)
struct DrivePacket {
  uint8_t magic;        // 0xA5
  uint8_t version;      // 1: the car scales drive by gear. 2: drive is the exact power wanted.
  uint32_t seq;
  int16_t steer;        // -1000 left .. 1000 right
  int16_t drive;        // -1000 .. 1000, negative only in reverse gears
  uint16_t brake;       // 0 .. 1000
  uint16_t handbrake;   // not used any more, still obeyed
  uint8_t gear;         // 0 N, 1-5 forward, 6-8 reverse (R1 R2 R3)
  uint8_t flags;
};
#pragma pack(pop)

enum : uint8_t { FLAG_HB = 1, FLAG_TRIM_L = 2, FLAG_TRIM_R = 4, FLAG_TRIM_RST = 8, FLAG_HEARD = 16, FLAG_BYE = 32 };
static const uint8_t DRIVE_MAGIC = 0xA5;

// ---- settings kept on the car, changed from its web page ----
struct CarSettings {
  int16_t trim = 0;            // us, straight ahead
  int16_t travelL = 400;       // us from straight to full left / right
  int16_t travelR = 400;
  int16_t steerFlip = 1;       // servo mounted the other way round
  int16_t power = 100;         // % of full motor power, ever
  int16_t ramp = 400;          // ms from standstill to full power
  int16_t motorMin = 0;        // us the motor needs before it moves at all
  int16_t brake = 100;         // %
  int16_t rest = 1;            // let go of the steering servo when parked
  int16_t dimScreen = 1;       // screen sleeps while driving
};

struct SettingInfo { const char* key; int16_t CarSettings::*field; int16_t lo, hi; };
static const SettingInfo SETTINGS[] = {
  { "trim", &CarSettings::trim, -200, 200 },         { "travelL", &CarSettings::travelL, 100, 500 },
  { "travelR", &CarSettings::travelR, 100, 500 },    { "steerFlip", &CarSettings::steerFlip, 0, 1 },
  { "power", &CarSettings::power, 10, 100 },         { "ramp", &CarSettings::ramp, 0, 3000 },
  { "motorMin", &CarSettings::motorMin, 0, 150 },    { "brake", &CarSettings::brake, 10, 100 },
  { "rest", &CarSettings::rest, 0, 1 },              { "dimScreen", &CarSettings::dimScreen, 0, 1 },
};
static const int NUM_SETTINGS = sizeof(SETTINGS) / sizeof(SETTINGS[0]);

inline int clampi(int v, int lo, int hi) { return v < lo ? lo : v > hi ? hi : v; }

inline void cleanSettings(CarSettings& s) {
  for (const SettingInfo& i : SETTINGS) s.*(i.field) = (int16_t)clampi(s.*(i.field), i.lo, i.hi);
}
inline bool changeSetting(CarSettings& s, const char* key, int value) {
  for (const SettingInfo& i : SETTINGS)
    if (!strcmp(i.key, key)) { s.*(i.field) = (int16_t)clampi(value, i.lo, i.hi); return true; }
  return false;
}

enum DriveState : uint8_t { DRV_NEUTRAL, DRV_FORWARD, DRV_BRAKING, DRV_BLOCKED, DRV_REVERSE };

struct DriveOut { int steerUs; bool servoOn; int escUs; };

class Drive {
 public:
  static const int CENTER = 1500, SERVO_LO = 1000, SERVO_HI = 2000;
  static const int NEUTRAL = 1500, SPAN = 500, BRAKE_SPAN = 400;
  static const int THRESHOLD = 50;                 // pedal travel that counts as pressed
  static const uint32_t FAILSAFE_MS = 250;         // no packet for this long: hold...
  static const uint32_t HOLD_MS = 350;             // ...then neutral and straight after this much more
  static const uint32_t REARM_MS = 1500;           // silent longer than this: gas must be released first
  static const uint32_t TAP_MS = 120, GAP_MS = 80; // brushed ESC: tap back, pause, then reverse engages
  static const int TAP_US = 1300;
  static const int STEER_RATE = 3500, ESC_RATE = 4000;             // us per second
  static const uint32_t REST_MS = 1500, LOCK_MS = 700;
  static const int WAKE_US = 12, LOCK_RELIEF_US = 40;
  static const uint32_t STEP_MS = 5;
  static const uint32_t TEST_MS = 6000;

  CarSettings s;
  int dipPower = 100;          // % allowed after power dips
  bool gentle = false;         // after a dip: build power half as fast
  bool trimChanged = false;    // for the caller to save

  // status, for telemetry and the screen
  DrivePacket last = {};
  DriveState state = DRV_NEUTRAL;
  uint16_t pps = 0;
  uint32_t lost = 0;
  bool armed = false;
  bool bye = false;            // the laptop said goodbye: it isn't lost, it's off
  int steerUs = CENTER, escUs = NEUTRAL;

  void packet(const DrivePacket& p, uint32_t now, bool sameSender) {
    if (sameSender && got_ && p.seq > last.seq + 1) lost += p.seq - last.seq - 1;
    if (!got_ || now - lastMs_ > REARM_MS) armed = false;
    last = p; lastMs_ = now; got_ = true; count_++;
    if (abs(p.drive) <= THRESHOLD) armed = true;
    if (p.flags & FLAG_HEARD) { twoWay_ = true; heardMs_ = now; }
    bye = p.flags & FLAG_BYE;
  }

  bool live(uint32_t now) const { return got_ && now - lastMs_ < FAILSAFE_MS; }
  // Does the laptop hear us too? It says so in every message. (Older laptop software doesn't: then hearing it must do.)
  bool heard(uint32_t now) const { return live(now) && (!twoWay_ || now - heardMs_ < 1000); }
  bool parked() const { return escUs == NEUTRAL && parked_; }
  bool testing(uint32_t now) const { return testing_ && now - testMs_ < TEST_MS; }
  void startSteeringTest(uint32_t now) { if (parked()) { testing_ = true; testMs_ = now; } }

  // Call often. Moves the outputs in fixed small steps.
  DriveOut step(uint32_t now) {
    if (now - rateMs_ >= 1000) { pps = (uint16_t)count_; count_ = 0; rateMs_ = now; }
    if (now - stepMs_ < STEP_MS) return out_;
    int dt = (int)clampi((int)(now - stepMs_), 0, 50);
    stepMs_ = now;

    bool on = live(now);
    int steer = CENTER + s.trim, esc = NEUTRAL;
    if (on) {
      updateTrim(now, last.flags);
      steer = steerTarget(last.steer);
      esc = escTarget(now);
    } else {
      padL_ = padR_ = padX_ = false;
      if (got_ && now - lastMs_ < FAILSAFE_MS + HOLD_MS) {       // a WiFi hiccup: carry on as we were
        steer = steerTarget(last.steer);
        esc = escUs;
      } else {
        rvs_ = RVS_IDLE;
        state = DRV_BLOCKED;
      }
    }
    parked_ = esc == NEUTRAL && (!on || last.gear == 0);
    if (testing(now)) {
      if (!parked_ || (on && abs(last.steer) > 200)) testing_ = false;       // the driver wins
      else steer = steerTarget(testAngle(now - testMs_));
    }

    bool steering = abs(steer - steerUs) > 25;
    steerUs = toward(steerUs, steer, STEER_RATE * dt / 1000);
    escUs = toward(escUs, esc, escStep(esc, dt, steering));
    out_.escUs = escUs;
    servo(now);
    return out_;
  }

 private:
  enum Rvs : uint8_t { RVS_IDLE, RVS_TAP, RVS_GAP, RVS_ACTIVE };
  Rvs rvs_ = RVS_IDLE;
  uint32_t rvsMs_ = 0, lastMs_ = 0, rateMs_ = 0, stepMs_ = 0, count_ = 0, testMs_ = 0, heardMs_ = 0;
  uint32_t trimStepMs_ = 0, movedMs_ = 0, lockMs_ = 0;
  bool got_ = false, parked_ = true, testing_ = false, twoWay_ = false;
  bool padL_ = false, padR_ = false, padX_ = false;
  int heldUs_ = 0;
  DriveOut out_ = { CENTER, false, NEUTRAL };

  static int toward(int cur, int target, int step) {
    if (step < 1) step = 1;
    return target > cur ? (cur + step > target ? target : cur + step)
                        : (cur - step < target ? target : cur - step);
  }

  int steerTarget(int v) const {
    v = clampi(v, -1000, 1000);
    int us = v * (v < 0 ? s.travelL : s.travelR) / 1000;
    return clampi(CENTER + s.trim + (s.steerFlip ? -us : us), SERVO_LO, SERVO_HI);
  }

  // A slow sweep: nothing, full left, full right, straight. Shows binding or a tired servo.
  static int testAngle(uint32_t t) {
    int q = (int)(t % 3000);
    if (q < 750) return -q * 1000 / 750;
    if (q < 2250) return -1000 + (q - 750) * 2000 / 1500;
    return 1000 - (q - 2250) * 1000 / 750;
  }

  void updateTrim(uint32_t now, uint8_t f) {
    bool l = f & FLAG_TRIM_L, r = f & FLAG_TRIM_R, x = f & FLAG_TRIM_RST;
    int was = s.trim;
    if (x && !padX_) s.trim = 0;
    bool fresh = (l && !padL_) || (r && !padR_);
    if (fresh || ((l || r) && now - trimStepMs_ >= 120)) {
      trimStepMs_ = now;
      s.trim = (int16_t)clampi(s.trim + (r ? 2 : 0) - (l ? 2 : 0), -200, 200);
    }
    padL_ = l; padR_ = r; padX_ = x;
    if (s.trim != was) { trimChanged = true; movedMs_ = now; heldUs_ = 0; }
  }

  // Wanted power 0..1000 -> us from neutral, skipping the part where the motor only hums.
  int powerUs(int want) const {
    want = clampi(want, 0, 1000) * s.power / 100 * dipPower / 100;
    return want < 5 ? 0 : s.motorMin + want * (SPAN - s.motorMin) / 1000;
  }

  int wanted() const {                       // 0..1000, exact power
    int d = clampi(abs(last.drive), 0, 1000);
    if (last.version >= 2) return d;
    if (last.gear >= 1 && last.gear <= 5) return d * last.gear / 5;
    return last.gear == 7 ? d : d / 2;
  }

  int reverseTarget(uint32_t now, bool braking) {
    if (braking) { rvs_ = RVS_IDLE; return NEUTRAL; }
    bool go = last.drive < 0 && (last.version >= 2 ? last.drive < -5 : last.drive < -THRESHOLD) && armed;
    switch (rvs_) {
      case RVS_IDLE:
        if (!go) return NEUTRAL;
        rvs_ = RVS_TAP; rvsMs_ = now; return TAP_US;
      case RVS_TAP:
        if (now - rvsMs_ < TAP_MS) return TAP_US;
        rvs_ = RVS_GAP; rvsMs_ = now; return NEUTRAL;
      case RVS_GAP:
        if (now - rvsMs_ >= GAP_MS) rvs_ = RVS_ACTIVE;
        return NEUTRAL;
      default:
        return go ? NEUTRAL - powerUs(wanted()) : NEUTRAL;
    }
  }

  int escTarget(uint32_t now) {
    int brake = last.brake > last.handbrake ? last.brake : last.handbrake;
    bool braking = brake > THRESHOLD;
    if (last.gear >= 6 && last.gear <= 8) {
      state = DRV_REVERSE;
      return reverseTarget(now, braking);
    }
    if (state == DRV_REVERSE) { state = DRV_BLOCKED; rvs_ = RVS_IDLE; }

    if (last.gear >= 1 && last.gear <= 5 && last.drive > 0 && armed && !braking) {
      state = DRV_FORWARD;
      return NEUTRAL + powerUs(wanted());
    }
    if (braking) {
      // Below neutral only brakes while rolling forward. From standstill it would mean reverse.
      if (state == DRV_BLOCKED) return NEUTRAL;
      state = DRV_BRAKING;
      return NEUTRAL - clampi(brake, 0, 1000) * BRAKE_SPAN / 1000 * s.brake / 100;
    }
    if (state == DRV_BRAKING) state = DRV_BLOCKED;
    else if (state == DRV_FORWARD) state = DRV_NEUTRAL;
    return NEUTRAL;
  }

  // Power builds up gently and slower still while the servo is moving, so their current peaks
  // don't land together. Letting go, braking and the reverse tap are always quick.
  int escStep(int target, int dt, bool steering) const {
    bool harder = (state == DRV_FORWARD && target > escUs && target > NEUTRAL) ||
                  (state == DRV_REVERSE && rvs_ == RVS_ACTIVE && target < escUs && target < NEUTRAL);
    if (!harder) return ESC_RATE * dt / 1000;
    int ms = s.ramp * (gentle ? 2 : 1) * (steering ? 2 : 1);
    return ms <= 0 ? SPAN : SPAN * dt / ms;
  }

  void servo(uint32_t now) {
    int us = steerUs;
    int full = us < CENTER + s.trim ? CENTER + s.trim - steerEnd(true) : steerEnd(false) - CENTER - s.trim;
    bool lock = full > 60 && abs(us - CENTER - s.trim) > full - 20;
    if (!lock) lockMs_ = 0;
    else if (!lockMs_) lockMs_ = now ? now : 1;
    else if (now - lockMs_ > LOCK_MS) us += us > CENTER + s.trim ? -LOCK_RELIEF_US : LOCK_RELIEF_US;

    if (abs(us - heldUs_) > WAKE_US) { heldUs_ = us; movedMs_ = now; }
    out_.steerUs = us;
    out_.servoOn = !(s.rest && parked_ && escUs == NEUTRAL && !testing(now) && now - movedMs_ > REST_MS);
  }
  int steerEnd(bool low) const {
    int a = steerTarget(-1000), b = steerTarget(1000);
    return low ? (a < b ? a : b) : (a < b ? b : a);
  }
};

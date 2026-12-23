// Steering and motor signal: a pulse of 1000-2000 us, 50 times a second.
// 16 bits, so steps of 0.3 us. (The servo library used before 3.0.3 had steps of 20 us: only 25
// between standing still and full power.)
#pragma once
#include <Arduino.h>

class Pulse {
 public:
  explicit Pulse(uint8_t pin) : pin(pin) {}
  bool begin() { return on = ledcAttach(pin, 50, 16); }
  bool ready() const { return on; }
  void write(int us) { put((uint32_t)constrain(us, 1000, 2000) * 65536 / 20000); }
  void rest() { put(0); }                              // no signal: a servo goes limp
 private:
  void put(uint32_t duty) { if (on && duty != last) { last = duty; ledcWrite(pin, duty); } }
  uint8_t pin;
  bool on = false;
  uint32_t last = UINT32_MAX;
};

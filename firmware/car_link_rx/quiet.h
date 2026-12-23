// What to do when the laptop goes silent although our WiFi looks fine.
// No Arduino in here: tests/firmware_test.cpp runs it on a PC.
#pragma once
#include <stdint.h>

enum QuietDo : uint8_t { QUIET_WAIT, QUIET_REJOIN, QUIET_RADIO };

struct Quiet {
  uint8_t tries = 0;                  // since we last heard each other
  uint32_t since = 0, muteMs = 0;

  // joinedMs: on this WiFi since. here: we hear each other. unheard: we hear the laptop, but it doesn't hear us.
  // seen: we met since the car was switched on. mayRestart: switching the radio off and on is allowed.
  QuietDo step(uint32_t now, uint32_t joinedMs, bool here, bool unheard, bool seen, bool mayRestart) {
    if (!unheard) muteMs = now;
    if (here) { tries = 0; since = now; return QUIET_WAIT; }
    static const uint32_t WAIT[] = { 3000, 6000, 30000, 120000 };
    uint32_t from = (int32_t)(joinedMs - since) > 0 ? joinedMs : since;
    // Our sending is broken: joining again failed every time (23 Dec 2026), a radio restart always helped.
    bool mute = unheard && mayRestart && now - muteMs >= 1500 && now - joinedMs >= 1500;
    if (!mute && now - from < (seen ? WAIT[tries] : 120000)) return QUIET_WAIT;
    bool radio = seen && mayRestart && (mute || tries == 1);
    if (tries < 3) tries++;
    return radio ? QUIET_RADIO : QUIET_REJOIN;
  }
};

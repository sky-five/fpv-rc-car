// What the car remembers: settings, WiFi networks, and a history of what went wrong.
//
//   flash (survives switching off): settings, networks, setup code, history
//   RTC memory (survives restarts, not switching off): dip and drop counts, crash streak
#pragma once
#include <Arduino.h>
#include <Preferences.h>
#include <time.h>
#include "drive.h"
#if __has_include("secrets.h")
#include "secrets.h"      // optional built-in WiFi networks and OTA_PASSWORD. Gitignored.
#endif

Preferences prefs;

// The main loop says "still alive". If it stays silent for WDT_SECONDS the driving task restarts the
// car, but not before it stands still: a frozen screen or web page must never stop a drive.
volatile uint32_t loopBeat = 0;
inline void alive() { loopBeat = millis(); }

// ---- since the car was switched on ----
struct SinceOn {
  uint32_t magic;
  uint8_t dips;            // power dips (brownout resets)
  uint8_t level;           // 0 fine, 1 gentle, 2 = 70 %, 3 = 50 %. Eases again by itself.
  uint8_t wifiDrops, wifiReason, radioRestarts;
  uint8_t crashes;         // in a row, without a healthy minute in between
  uint8_t planned;         // the restart we are about to do is on purpose
  uint8_t quietRestarts;   // radio restarts because the laptop couldn't hear us, until it does for a while
};
RTC_NOINIT_ATTR SinceOn sinceOn;
static const uint32_t SINCE_ON_MAGIC = 0x52434334;

inline int dipPower() { return sinceOn.level >= 3 ? 50 : sinceOn.level == 2 ? 70 : 100; }

// ---- history ----
enum EventCode : uint8_t {
  EV_NONE, EV_ON, EV_DIP, EV_CRASH, EV_FROZE, EV_RESTART, EV_RADIO, EV_WIFI_UP, EV_WIFI_LOST,
  EV_LAPTOP, EV_LAPTOP_LOST, EV_SETUP, EV_UPDATED, EV_UNDONE, EV_SAFE
};
struct Event {
  uint32_t when;           // unix time, 0 if the car didn't know it
  uint32_t up;             // seconds since that start
  uint16_t boot;           // which start it was
  uint8_t code, arg;       // arg: WiFi reason
  int8_t rssi;
};
static const int LOG_SIZE = 40;
struct History { uint16_t boots; uint8_t head; Event e[LOG_SIZE]; };
History history;
bool historyDirty = false;
uint32_t historyDirtyMs = 0;

inline uint32_t unixTime() { time_t t = time(nullptr); return t > 1700000000 ? (uint32_t)t : 0; }

void note(EventCode code, uint8_t arg = 0, int8_t rssi = 0) {
  Event& e = history.e[history.head];
  e = { unixTime(), (uint32_t)(millis() / 1000), history.boots, code, arg, rssi };
  history.head = (history.head + 1) % LOG_SIZE;
  historyDirty = true;
  historyDirtyMs = millis();
}

// The clock arrives from the internet a while after the start: fill in what we wrote before that.
void dateHistory() {
  static bool done = false;
  uint32_t t = unixTime();
  if (done || !t) return;
  done = true;
  for (Event& e : history.e)
    if (e.code && !e.when && e.boot == history.boots) { e.when = t - millis() / 1000 + e.up; historyDirty = true; }
}

// Flash writes stall the chip for a moment, so only while the car isn't driving.
void saveHistory(bool idle) {
  if (!historyDirty || !idle || millis() - historyDirtyMs < 1000) return;
  historyDirty = false;
  prefs.putBytes("history", &history, sizeof(history));
}

// ---- settings ----
CarSettings settings;

void loadSettings() {
  settings.trim = (int16_t)prefs.getInt("steerTrim", 0);        // same place as firmware 1.x and 2.x
  for (const SettingInfo& i : SETTINGS)
    if (i.field != &CarSettings::trim) settings.*(i.field) = (int16_t)prefs.getShort(i.key, settings.*(i.field));
  cleanSettings(settings);
}
void saveSettings() {
  if (prefs.getInt("steerTrim", 0) != settings.trim) prefs.putInt("steerTrim", settings.trim);
  for (const SettingInfo& i : SETTINGS)
    if (i.field != &CarSettings::trim && prefs.getShort(i.key, -32000) != settings.*(i.field)) prefs.putShort(i.key, settings.*(i.field));
}

// ---- WiFi networks ----
struct WifiNet { char ssid[33]; char pass[65]; };
static const int MAX_SAVED = 6;
struct SavedNetworks { uint8_t count; WifiNet n[MAX_SAVED]; };
SavedNetworks saved;

static const WifiNet BUILT_IN[] = {
#ifdef WIFI_SSID_1
  { WIFI_SSID_1, WIFI_PASS_1 },
#endif
#ifdef WIFI_SSID_2
  { WIFI_SSID_2, WIFI_PASS_2 },
#endif
  { "", "" }
};
static const int NUM_BUILT_IN = sizeof(BUILT_IN) / sizeof(BUILT_IN[0]) - 1;

// Saved ones first; a built-in one with the same name is hidden by it.
int knownCount() { return saved.count + NUM_BUILT_IN; }
const WifiNet* known(int i) {
  if (i < saved.count) return &saved.n[i];
  const WifiNet* n = &BUILT_IN[i - saved.count];
  for (int k = 0; k < saved.count; k++) if (!strcmp(saved.n[k].ssid, n->ssid)) return nullptr;
  return n->ssid[0] ? n : nullptr;
}

void loadNetworks() {
  if (prefs.getBytesLength("networks") != sizeof(saved) || prefs.getBytes("networks", &saved, sizeof(saved)) != sizeof(saved)) memset(&saved, 0, sizeof(saved));
  if (saved.count > MAX_SAVED) saved.count = 0;
  for (WifiNet& n : saved.n) { n.ssid[32] = 0; n.pass[64] = 0; }
}
void saveNetworks() { prefs.putBytes("networks", &saved, sizeof(saved)); }

bool forgetNetwork(const char* ssid) {
  for (int i = 0; i < saved.count; i++) if (!strcmp(saved.n[i].ssid, ssid)) {
    for (int k = i; k + 1 < saved.count; k++) saved.n[k] = saved.n[k + 1];
    memset(&saved.n[--saved.count], 0, sizeof(WifiNet));
    saveNetworks();
    return true;
  }
  return false;
}
bool addNetwork(const char* ssid, const char* pass) {
  size_t s = strlen(ssid), p = strlen(pass);
  if (s < 1 || s > 32 || p > 64 || (p > 0 && p < 8)) return false;
  forgetNetwork(ssid);
  if (saved.count == MAX_SAVED) forgetNetwork(saved.n[MAX_SAVED - 1].ssid);     // drop the oldest
  for (int i = saved.count; i > 0; i--) saved.n[i] = saved.n[i - 1];
  memset(&saved.n[0], 0, sizeof(WifiNet));
  strcpy(saved.n[0].ssid, ssid);
  strcpy(saved.n[0].pass, pass);
  saved.count++;
  saveNetworks();
  return true;
}

// Password of the car's own setup WiFi: made once, shown on its screen.
char setupCode[9];
void loadSetupCode() {
  if (prefs.getString("code", setupCode, sizeof(setupCode)) == 9) return;     // counts the final zero
  snprintf(setupCode, sizeof(setupCode), "%08lu", (unsigned long)(esp_random() % 100000000UL));
  prefs.putString("code", setupCode);
}

// ---- at every start ----
bool safeMode = false;     // crashed 3 times in a row: only WiFi and updates run

void loadStore() {
  esp_reset_reason_t why = esp_reset_reason();
  if (why == ESP_RST_POWERON || sinceOn.magic != SINCE_ON_MAGIC) {
    memset(&sinceOn, 0, sizeof(sinceOn));
    sinceOn.magic = SINCE_ON_MAGIC;
  }
  prefs.begin("carlink", false);
  if (prefs.getBytesLength("history") != sizeof(history) || prefs.getBytes("history", &history, sizeof(history)) != sizeof(history)) memset(&history, 0, sizeof(history));
  history.head %= LOG_SIZE;
  history.boots++;

  bool crash = why == ESP_RST_PANIC || why == ESP_RST_INT_WDT || why == ESP_RST_TASK_WDT || why == ESP_RST_WDT;
  if (why == ESP_RST_BROWNOUT) {
    if (sinceOn.dips < 255) sinceOn.dips++;
    if (sinceOn.level < 3) sinceOn.level++;
    note(EV_DIP);
  } else if (crash) {
    note(why == ESP_RST_PANIC ? EV_CRASH : EV_FROZE);
  } else if (sinceOn.planned) {
    note((EventCode)sinceOn.planned);
  } else {
    note(why == ESP_RST_SW ? EV_RESTART : EV_ON);
  }
  sinceOn.planned = 0;
  sinceOn.crashes = crash ? sinceOn.crashes + 1 : 0;
  safeMode = sinceOn.crashes >= 3;
  if (safeMode) note(EV_SAFE);

  loadSettings();
  loadNetworks();
  loadSetupCode();
}

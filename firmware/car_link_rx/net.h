// WiFi that looks after itself. Never blocks, never gives up.
//
//   scan -> join the strongest network we know -> up
//   lost: rejoin the same one at once, then scan again
//   the laptop goes quiet although our WiFi looks fine: join again (the network may have dropped us
//   without us hearing it; happens when the motor drowns out the radio)
//   nothing works for a while: switch the radio off and on (short deep sleep), then open our own
//   setup WiFi so a phone can tell the car about a new network, while still trying the known ones
#pragma once
#include <WiFi.h>
#include <DNSServer.h>
#include "esp_sleep.h"
#include "esp_wifi.h"
#include "esp_private/wifi.h"
#include "store.h"
#include "quiet.h"

#define CAR_NAME "rc-car"             // rc-car.local; must match CAR_HOSTNAME in rccar/config.py
#define SETUP_SSID "RC-Car"
#define BTN_BOOT 0

// Low transmit power means smaller current peaks, but only when very close: at -64 dBm with 15 dBm
// the home router dropped the car as "not heard from".
#define TX_WEAK_RSSI -60
#define TX_OK_RSSI -50

enum NetState : uint8_t { NET_SCAN, NET_JOIN, NET_UP, NET_LOST };
NetState netState = NET_SCAN;
char ipStr[16] = "";
char netName[33] = "";                // the network we're on or trying
volatile int netRssi = 0;             // refreshed twice a second; 0 = not connected
bool setupOn = false;                 // our own setup WiFi is up
bool setupByHand = false;
bool netInGear = false;               // driving: motor noise needs a stronger signal
bool netUnheard = false;              // we hear the laptop but it doesn't hear us
bool holdRestarts = false;            // unconfirmed new image: a restart would undo it
wifi_power_t txPower = WIFI_POWER_15dBm;

struct Seen { char ssid[33]; int8_t rssi; bool open; };
Seen seen[16];
int numSeen = 0;

static DNSServer dns;
static volatile uint8_t joinFail = 0;       // latest failure since the last attempt
static uint8_t problem = 0;                 // latest failure, for people
static volatile bool wasUp = false;
static int order[MAX_SAVED + 4], numOrder = 0, orderAt = 0;
static uint32_t stateMs = 0, attemptMs = 0, downMs = 0, setupMs = 0, setupUsedMs = 0;
static uint8_t rounds = 0, authFails = 0;
static bool sawKnown = false;
static Quiet quiet;
int netRate = 0;                            // the fixed sending speed in Mbit/s; 0 = the chip chooses

// The chip guesses a sending speed and corrects it with experience. We send ten small messages a second and move:
// it never catches up, and at -60 dBm a third of them got lost (none when parked). So always the sturdiest speed.
// That only works without bundling, which Arduino switches on: build_opt.h sends its esp_wifi_init here.
#ifndef esp_wifi_init
#error "build_opt.h is missing: it belongs next to car_link_rx.ino"
#endif
#undef esp_wifi_init
extern "C" esp_err_t esp_wifi_init(const wifi_init_config_t* config);
extern "C" esp_err_t car_wifi_init(const wifi_init_config_t* config) {
  wifi_init_config_t c = *config;
  c.ampdu_tx_enable = 0;
  c.ampdu_rx_enable = 0;               // with it, one lost message held back all the next: 26 in one second, then 152 at once
  return esp_wifi_init(&c);
}
static void steadyRate() { netRate = esp_wifi_internal_set_fix_rate(WIFI_IF_STA, true, WIFI_PHY_RATE_6M) == ESP_OK ? 6 : 0; }

const char* wifiReasonText(uint8_t r) {
  switch (r) {
    case 0:   return "";
    case 201: case 210: case 211: case 212: return "not found";
    case 2: case 15: case 202: case 204: return "wrong password";
    case 200: return "signal lost";
    case 4: return "router stopped hearing the car";
    case 3: case 8: return "network switched off";
    default:  return "refused";
  }
}
const char* netProblem() { return wifiReasonText(problem); }

static void onWifiEvent(WiFiEvent_t, WiFiEventInfo_t info) {
  uint8_t r = info.wifi_sta_disconnected.reason;
  if (r == WIFI_REASON_ASSOC_LEAVE && !wasUp) return;       // that was us, switching network
  joinFail = r ? r : 1;
  if (wasUp) { sinceOn.wifiReason = r; wasUp = false; }
}

bool setTx(wifi_power_t p) {
  if (!WiFi.setTxPower(p)) return false;
  txPower = p;
  return true;
}

static void watchSignal(uint32_t now, bool fresh) {
  static uint32_t lastMs = 0;
  static float avg = 0;
  if (fresh) avg = 0;
  if (now - lastMs < 500 && !fresh) return;
  lastMs = now;
  int rssi = WiFi.RSSI();
  if (rssi >= 0) return;
  netRssi = rssi;
  avg = (avg == 0 || rssi < avg - 8) ? rssi : avg * 0.8f + rssi * 0.2f;     // quick to raise, slow to lower
  int weak = TX_WEAK_RSSI + (txPower == WIFI_POWER_19_5dBm ? 3 : 0);
  int okay = TX_OK_RSSI + (txPower == WIFI_POWER_11dBm ? 0 : 3);
  bool loud = netUnheard || (netInGear && !sinceOn.level);                  // unless the power supply is struggling
  wifi_power_t want = avg < weak || loud ? WIFI_POWER_19_5dBm : avg < okay || setupOn || netInGear ? WIFI_POWER_15dBm : WIFI_POWER_11dBm;
  if (want != txPower) setTx(want);
}

// Restart that also powers the radio down, which a normal restart doesn't.
bool restartWithRadio() {
  if (holdRestarts || digitalRead(BTN_BOOT) == LOW) return false;    // BOOT held = would wake into USB upload
  if (sinceOn.radioRestarts < 255) sinceOn.radioRestarts++;
  sinceOn.planned = EV_RADIO;
  prefs.putBytes("history", &history, sizeof(history));
  esp_sleep_enable_timer_wakeup(200000ULL);
  esp_deep_sleep_start();
  return true;
}

static void enter(NetState s, uint32_t now) { netState = s; stateMs = now; }

static void startScan(uint32_t now) {
  WiFi.disconnect();
  WiFi.scanDelete();
  WiFi.scanNetworks(true, false, false, 120);
  enter(NET_SCAN, now);
}

static void attempt(uint32_t now) {
  const WifiNet* n = known(order[orderAt]);
  attemptMs = now;
  joinFail = 0;
  if (!n) return;
  strlcpy(netName, n->ssid, sizeof(netName));
  WiFi.disconnect();
  steadyRate();                        // again each time: switching our setup WiFi on or off resets it
  WiFi.begin(n->ssid, n->pass);
}

static void joinNext(uint32_t now) { authFails = 0; attempt(now); enter(NET_JOIN, now); }

// Strongest first. If none of ours is in sight try them all anyway: they may be hidden.
static void planJoin(int found) {
  numSeen = numOrder = orderAt = 0;
  sawKnown = false;
  int8_t best[MAX_SAVED + 4];
  for (int i = 0; i < found; i++) {
    String ssid = WiFi.SSID(i);
    int rssi = WiFi.RSSI(i);
    if (!ssid.length()) continue;
    int at = -1;
    for (int k = 0; k < numSeen; k++) if (ssid == seen[k].ssid) at = k;
    if (at < 0 && numSeen < 16) {
      at = numSeen++;
      strlcpy(seen[at].ssid, ssid.c_str(), sizeof(seen[at].ssid));
      seen[at].rssi = -127;
      seen[at].open = WiFi.encryptionType(i) == WIFI_AUTH_OPEN;
    }
    if (at >= 0 && rssi > seen[at].rssi) seen[at].rssi = (int8_t)rssi;
  }
  for (int i = 0; i < knownCount(); i++) {
    const WifiNet* n = known(i);
    if (!n) continue;
    int rssi = -128;
    for (int k = 0; k < found; k++) if (WiFi.SSID(k) == n->ssid && WiFi.RSSI(k) > rssi) rssi = WiFi.RSSI(k);
    if (rssi > -128) sawKnown = true;
    int at = numOrder++;
    while (at > 0 && best[at - 1] < rssi) { best[at] = best[at - 1]; order[at] = order[at - 1]; at--; }
    best[at] = (int8_t)rssi;
    order[at] = i;
  }
  if (sawKnown) while (numOrder && best[numOrder - 1] == -128) numOrder--;
}

void openSetup(bool byHand, uint32_t now) {
  setupByHand = setupByHand || byHand;
  setupUsedMs = now;
  if (setupOn) return;
  WiFi.mode(WIFI_AP_STA);
  WiFi.softAP(SETUP_SSID, setupCode);
  setTx(WIFI_POWER_15dBm);
  dns.setErrorReplyCode(DNSReplyCode::NoError);
  dns.start(53, "*", WiFi.softAPIP());
  setupOn = true;
  setupMs = now;
  note(EV_SETUP);
}
void closeSetup() {
  if (!setupOn) return;
  dns.stop();
  WiFi.softAPdisconnect(true);
  WiFi.mode(WIFI_STA);
  setupOn = setupByHand = false;
}

void netBegin() {
  if (sinceOn.level) txPower = WIFI_POWER_11dBm;       // the supply is struggling: rejoin quietly
  WiFi.persistent(false);
  WiFi.onEvent(onWifiEvent, ARDUINO_EVENT_WIFI_STA_DISCONNECTED);
  WiFi.setHostname(CAR_NAME);
  WiFi.setAutoReconnect(false);                        // netLoop decides
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);                                // modem sleep causes delays
  setTx(txPower);
  downMs = millis();
  startScan(downMs);
}

// A network was added or removed: try again from the start.
void netRetry() { rounds = 0; wasUp = false; downMs = millis(); startScan(downMs); }

// Called while our WiFi looks fine. here: the laptop and we hear each other. seen: we did since the start.
// A hotspot can drop us without us noticing: its broadcasts still arrive, so hearing the laptop proves nothing.
// bye: the laptop said goodbye, so its silence is no reason to restart.
void netQuiet(uint32_t now, bool here, bool seen, bool bye) {
  static uint32_t hereMs = 0;
  if (!here) hereMs = now;
  else if (now - hereMs > 20000) sinceOn.quietRestarts = 0;            // all is well again
  bool may = !bye && sinceOn.quietRestarts < 2;
  QuietDo what = quiet.step(now, stateMs, here, netUnheard, seen || sinceOn.quietRestarts, may);
  if (what == QUIET_WAIT) return;
  if (what == QUIET_RADIO) { sinceOn.quietRestarts++; if (restartWithRadio()) return; }
  setTx(WIFI_POWER_19_5dBm);
  netRetry();
}

static void joined(uint32_t now) {
  strlcpy(ipStr, WiFi.localIP().toString().c_str(), sizeof(ipStr));
  wasUp = true;
  problem = 0;
  rounds = 0;
  sinceOn.radioRestarts = 0;
  watchSignal(now, true);
  if (quiet.tries < 2) note(EV_WIFI_UP, 0, (int8_t)netRssi);      // the later ones are routine
  static bool clock = false;
  if (!clock) { clock = true; configTime(0, 0, "pool.ntp.org", "time.google.com"); }
  enter(NET_UP, now);
}

static void roundFailed(uint32_t now) {
  if (rounds < 255) rounds++;
  setTx(WIFI_POWER_19_5dBm);
  if (rounds >= (quiet.tries ? 1 : 2)) {                  // it worked a moment ago: don't waste time
    // Other networks are there but not ours: the radio is fine, so ask for a new network.
    bool radioFine = numSeen > 0 && !sawKnown;
    if (radioFine || sinceOn.radioRestarts >= 2 || !restartWithRadio()) openSetup(false, now);
  }
  startScan(now);
}

void netLoop(uint32_t now) {
  bool up = WiFi.status() == WL_CONNECTED;
  switch (netState) {
    case NET_SCAN: {
      int n = WiFi.scanComplete();
      if (n == WIFI_SCAN_RUNNING && now - stateMs < 9000) break;
      planJoin(n > 0 ? n : 0);
      WiFi.scanDelete();
      if (numOrder) { joinNext(now); break; }
      // No networks known at all: only a phone can help.
      openSetup(false, now);
      enter(NET_JOIN, now);
      break;
    }
    case NET_JOIN: {
      if (up) { joined(now); break; }
      if (!numOrder) { if (now - stateMs > 20000) startScan(now); break; }
      if (joinFail && now - attemptMs > 600) {
        problem = joinFail;
        bool auth = !strcmp(wifiReasonText(joinFail), "wrong password");
        if (auth) authFails++;
        if (authFails < 3 && now - stateMs < 7000) { attempt(now); break; }
      } else if (now - stateMs < 9000) break;
      // Somebody is typing on the setup page: scanning would keep throwing them off.
      if (setupOn && WiFi.softAPgetStationNum() > 0 && now - setupUsedMs < 120000 && orderAt + 1 >= numOrder) {
        if (now - stateMs > 30000) startScan(now);
        break;
      }
      if (++orderAt < numOrder) joinNext(now); else roundFailed(now);
      break;
    }
    case NET_UP:
      if (up) { watchSignal(now, false); break; }
      if (sinceOn.wifiDrops < 255) sinceOn.wifiDrops++;
      note(EV_WIFI_LOST, sinceOn.wifiReason, (int8_t)netRssi);
      netRssi = 0;
      ipStr[0] = 0;
      wasUp = false;
      downMs = now;
      setTx(WIFI_POWER_19_5dBm);
      attempt(now);
      enter(NET_LOST, now);
      break;
    case NET_LOST:
      if (up) { joined(now); break; }
      if (now - stateMs > 5000) startScan(now);
      else if (joinFail && now - attemptMs > 700) { problem = joinFail; attempt(now); }
      break;
  }

  if (setupOn) {
    dns.processNextRequest();
    if (WiFi.softAPgetStationNum() > 0) setupUsedMs = now;
    bool unused = now - setupUsedMs > (setupByHand ? 300000UL : 15000UL);
    if (netState == NET_UP && unused) closeSetup();
  }
}

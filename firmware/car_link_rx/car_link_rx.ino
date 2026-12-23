// FPV RC car: the software on the car's ESP32 board. See firmware/README.md.
//
// !! This board's USB port is dead: WiFi (OTA) is the ONLY way to flash it. !!
// What keeps a bad version from locking us out, and must stay in every future one:
//   * bootloader rollback: a new image that can't get WiFi + OTA going is undone by itself
//   * safe mode: three crashes in a row and only WiFi + OTA run, nothing else (it saved us with 3.0.0)
//
//   drive.h   commands -> servo and motor (tested on a PC)     net.h     WiFi that repairs itself
//   store.h   settings, networks, history                      web.h     the car's web page
//   screen.h  menu, buttons, what's on the screen (oled.h)     page.h    that page's text
//   pulse.h   the signal to servo and motor
//
// Driving runs in its own task that outranks everything else here, so the screen, the web page and
// WiFi troubles can't delay it.

#define FW_VERSION "3.0.7"
#define FW_MAJOR 3
#define FW_MINOR 0
#define FW_PATCH 7

#include <WiFi.h>
#include <ArduinoOTA.h>
#include <ESPmDNS.h>
#include <atomic>
#include "esp_task_wdt.h"
#include "esp_ota_ops.h"
#include "esp_timer.h"
#include "lwip/sockets.h"
#include "drive.h"
#include "pulse.h"

struct DriveStatus { bool live, armed, testing; uint8_t gear, state; uint16_t pps; int escUs; bool heard; };

#include "store.h"
#include "net.h"
#include "screen.h"
#include "web.h"

#define UDP_PORT 4210
#define STEER_PIN 16
#define ESC_PIN 17
#define TELE_MS 100
#define WDT_SECONDS 12              // the web server may wait 5 s for a slow phone
#define ROLLBACK_CONFIRM_MS 20000   // new image must run this long with WiFi + OTA up...
#define ROLLBACK_DEADLINE_MS 120000 // ...or it is undone this long after the start

struct __attribute__((packed)) TelemetryPacket {      // rccar/protocol.py must match
  uint8_t magic, version;
  uint32_t seq;
  uint8_t gear, state, live, flags;
  int16_t steer, escOff;
  uint16_t brake, handbrake;
  int16_t trim;
  uint16_t pps;
  uint32_t lost;
  int8_t rssi;
  uint8_t reset;
  uint16_t heapKb;
  uint8_t dips, power, wifiDrops, wifiReason;         // version 4
  int8_t txDbm;
  uint32_t upSec;
  int16_t steerOff;                                   // version 5: real servo position, us from centre
  uint8_t bits;                                       // 1 armed, 2 testing, 4 setup WiFi on, 8 checking an update
  uint8_t fw[3];
};
static const uint8_t TELE_MAGIC = 0x5A, TELE_VERSION = 5;

// ---- driving task -----------------------------------------------------------------
static Pulse steerServo(STEER_PIN), esc(ESC_PIN);
static Drive drive;                                    // only the driving task touches it...
static portMUX_TYPE mux = portMUX_INITIALIZER_UNLOCKED;
static CarSettings newSettings;                        // ...others hand things over under mux
static DriveStatus shared = {};
static volatile bool haveNewSettings = false, wantTest = false, trimMoved = false;
static volatile int16_t trimNow = 0;
static std::atomic<bool> holdOutputs{false}, servoAllowed{false};
static std::atomic<uint32_t> driveBeat{0};
bool otaPendingVerify = false;

static void sendTelemetry(int fd, const sockaddr_in& to, uint32_t now) {
  static uint32_t seq = 0;
  TelemetryPacket t = {};
  t.magic = TELE_MAGIC; t.version = TELE_VERSION; t.seq = seq++;
  t.gear = drive.last.gear; t.state = drive.state; t.live = drive.live(now); t.flags = drive.last.flags;
  t.steer = drive.last.steer; t.escOff = (int16_t)(drive.escUs - Drive::NEUTRAL);
  t.brake = drive.last.brake; t.handbrake = drive.last.handbrake; t.trim = drive.s.trim;
  t.pps = drive.pps; t.lost = drive.lost;
  t.rssi = (int8_t)netRssi; t.reset = (uint8_t)esp_reset_reason(); t.heapKb = (uint16_t)(esp_get_free_heap_size() / 1024);
  t.dips = sinceOn.dips; t.power = (uint8_t)dipPower(); t.wifiDrops = sinceOn.wifiDrops; t.wifiReason = sinceOn.wifiReason;
  t.txDbm = (int8_t)((int)txPower / 4); t.upSec = now / 1000;
  t.steerOff = (int16_t)(drive.steerUs - Drive::CENTER);
  t.bits = (uint8_t)((drive.armed ? 1 : 0) | (drive.testing(now) ? 2 : 0) | (setupOn ? 4 : 0) | (otaPendingVerify ? 8 : 0));
  t.fw[0] = FW_MAJOR; t.fw[1] = FW_MINOR; t.fw[2] = FW_PATCH;
  sendto(fd, &t, sizeof(t), MSG_DONTWAIT, (const sockaddr*)&to, sizeof(to));
}

static int openSocket() {
  int fd = socket(AF_INET, SOCK_DGRAM, 0);
  if (fd < 0) return -1;
  sockaddr_in a = {};
  a.sin_family = AF_INET; a.sin_port = htons(UDP_PORT); a.sin_addr.s_addr = INADDR_ANY;
  timeval wait = { 0, 5000 };
  setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &wait, sizeof(wait));
  // Our answers take WiFi's "voice" lane. The normal one sends bundles that the hotspot must confirm, and that
  // jammed for 1.3 s at a time: we heard the laptop, but it heard nothing. The voice lane never bundles.
  int voice = 6 << 5;
  setsockopt(fd, IPPROTO_IP, IP_TOS, &voice, sizeof(voice));
  if (bind(fd, (sockaddr*)&a, sizeof(a)) < 0) { close(fd); return -1; }
  return fd;
}

static void driveTask(void*) {
  esp_task_wdt_add(nullptr);
  int fd = -1;
  sockaddr_in from = {}, sender = {};
  uint32_t lastTele = 0;
  for (;;) {
    esp_task_wdt_reset();
    if (fd < 0 && (fd = openSocket()) < 0) vTaskDelay(5);

    uint8_t buf[64];
    for (int i = 0; fd >= 0 && i < 40; i++) {           // wait up to 5 ms for the first, then empty the queue
      socklen_t len = sizeof(from);
      int n = recvfrom(fd, buf, sizeof(buf), i ? MSG_DONTWAIT : 0, (sockaddr*)&from, &len);
      if (n < 0) { if (errno != EAGAIN && errno != EWOULDBLOCK) vTaskDelay(5); break; }
      DrivePacket p;
      if (n != (int)sizeof(p)) continue;
      memcpy(&p, buf, sizeof(p));
      if (p.magic != DRIVE_MAGIC || p.version < 1 || p.version > 2) continue;
      bool same = from.sin_port == sender.sin_port && from.sin_addr.s_addr == sender.sin_addr.s_addr;
      drive.packet(p, millis(), same);
      sender = from;
    }

    uint32_t now = millis();
    portENTER_CRITICAL(&mux);
    if (haveNewSettings) { drive.s = newSettings; haveNewSettings = false; }
    bool test = wantTest;
    wantTest = false;
    portEXIT_CRITICAL(&mux);
    if (test) drive.startSteeringTest(now);
    drive.dipPower = dipPower();
    drive.gentle = sinceOn.level > 0;

    DriveOut o = drive.step(now);
    bool hold = holdOutputs;
    esc.write(hold ? Drive::NEUTRAL : o.escUs);
    // The servo joins once WiFi is up, so its start-up jolt never adds to the WiFi start-up peak.
    if (!steerServo.ready() && servoAllowed) steerServo.begin();
    if (o.servoOn && !hold) steerServo.write(o.steerUs); else steerServo.rest();

    portENTER_CRITICAL(&mux);
    shared = { drive.live(now), drive.armed, drive.testing(now), drive.last.gear, (uint8_t)drive.state, drive.pps, hold ? Drive::NEUTRAL : o.escUs, drive.heard(now) };
    if (drive.trimChanged) { drive.trimChanged = false; trimNow = drive.s.trim; trimMoved = true; }
    portEXIT_CRITICAL(&mux);

    if (sender.sin_port && now - lastTele >= TELE_MS) { lastTele = now; sendTelemetry(fd, sender, now); }
    driveBeat = now;
    if (now > loopBeat + WDT_SECONDS * 1000 && o.escUs == Drive::NEUTRAL) abort();      // leaves a crash record
  }
}

static DriveStatus status() { portENTER_CRITICAL(&mux); DriveStatus s = shared; portEXIT_CRITICAL(&mux); return s; }
static void handOverSettings() { portENTER_CRITICAL(&mux); newSettings = settings; haveNewSettings = true; portEXIT_CRITICAL(&mux); }
static bool settingsDirty = false;
static uint32_t settingsMs = 0;
static void applySettings() { cleanSettings(settings); handOverSettings(); settingsDirty = true; settingsMs = millis(); }

// ---- undoing a bad update -----------------------------------------------------------
// The bootloader starts a freshly installed image once, "on trial". We approve it only after WiFi and
// OTA have worked for ROLLBACK_CONFIRM_MS. If it resets before that, the bootloader goes back to the
// previous image. If it hangs or can't join WiFi, a timer that runs apart from setup() and loop() does.
// The previous image is the one that installed this one over WiFi, so we can always flash again.

extern "C" bool verifyRollbackLater() { return true; }    // tells the Arduino core not to approve it for us
static esp_timer_handle_t rollbackTimer = nullptr;
static void rollbackDeadline(void*) { esp_ota_mark_app_invalid_rollback_and_reboot(); }

void startRollbackGuard() {
  esp_ota_img_states_t st;
  if (esp_ota_get_state_partition(esp_ota_get_running_partition(), &st) != ESP_OK || st != ESP_OTA_IMG_PENDING_VERIFY) return;
  otaPendingVerify = holdRestarts = true;
  esp_timer_create_args_t a = {};
  a.callback = &rollbackDeadline;
  a.name = "rollback";
  if (esp_timer_create(&a, &rollbackTimer) == ESP_OK) esp_timer_start_once(rollbackTimer, ROLLBACK_DEADLINE_MS * 1000ULL);
}

void confirmImageIfHealthy(uint32_t now, bool healthy) {
  static uint32_t since = 0;
  if (!otaPendingVerify) return;
  if (!healthy) { since = 0; return; }
  if (!since) since = now ? now : 1;
  if (now - since < ROLLBACK_CONFIRM_MS) return;
  if (esp_ota_mark_app_valid_cancel_rollback() != ESP_OK) return;
  otaPendingVerify = holdRestarts = false;
  if (rollbackTimer) { esp_timer_stop(rollbackTimer); esp_timer_delete(rollbackTimer); rollbackTimer = nullptr; }
}

// ---- updates over WiFi -----------------------------------------------------------------
static int updatePct = -1;
static void drawNow() {
  if (safeMode) return;
  DriveStatus d = status();
  View v = { d.live, d.armed, updatePct >= 0, otaPendingVerify, d.testing, d.gear, d.state, d.escUs, updatePct };
  screenDraw(v, millis());
}
static void progress(int pct) {
  int was = updatePct;
  updatePct = pct;
  if (pct / 4 != was / 4 || (pct < 0) != (was < 0)) drawNow();
}
static void setHold(bool on) { holdOutputs = on; }

void setupOTA() {
  ArduinoOTA.setHostname(CAR_NAME);
#ifdef OTA_PASSWORD
  ArduinoOTA.setPassword(OTA_PASSWORD);
#endif
  ArduinoOTA.onStart([]() { setHold(true); sinceOn.planned = EV_UPDATED; progress(0); });
  ArduinoOTA.onProgress([](unsigned int done, unsigned int total) { alive(); if (safeMode) esp_task_wdt_reset(); progress(total ? (int)(done * 100ULL / total) : 0); });
  ArduinoOTA.onError([](ota_error_t) { setHold(false); sinceOn.planned = 0; progress(-1); });
  ArduinoOTA.begin();                                  // also starts mDNS
  MDNS.addService("rccar", "udp", UDP_PORT);
  MDNS.addServiceTxt("rccar", "udp", "fw", FW_VERSION);
  MDNS.addService("http", "tcp", 80);
}

static void restartCar(uint8_t why) {
  setHold(true);
  sinceOn.planned = why;
  delay(60);
  ESP.restart();
}

void setup() {
  startRollbackGuard();             // first: covers everything below, even a hang
  setCpuFrequencyMhz(160);          // plenty, and smaller current peaks than 240
  esc.begin();
  esc.write(Drive::NEUTRAL);
  loadStore();
  buttonsBegin();

  esp_task_wdt_config_t cfg = { .timeout_ms = WDT_SECONDS * 1000, .idle_core_mask = 0, .trigger_panic = true };
  esp_task_wdt_reconfigure(&cfg);
  esp_task_wdt_add(nullptr);          // until the driving task watches over us

  if (!safeMode) { screenBegin(); drawNow(); }
  netBegin();
  if (!safeMode) {
    handOverSettings();
    alive();
    xTaskCreatePinnedToCore(driveTask, "drive", 6144, nullptr, 10, nullptr, 1);
    webBegin({ status, applySettings, []() { wantTest = true; }, setHold, progress, []() { return otaPendingVerify; } });
    esp_task_wdt_delete(nullptr);      // from here on: loopBeat
  }
}

void loop() {
  uint32_t now = millis();
  alive();
  if (safeMode) esp_task_wdt_reset();
  netLoop(now);

  static bool services = false;
  if (!services && (netState == NET_UP || setupOn)) { services = true; setupOTA(); }
  if (services) ArduinoOTA.handle();
  bool up = netState == NET_UP;
  now = millis();                                      // the lines above can take a while
  bool driving = safeMode || now - driveBeat < 1000 || driveBeat > now;
  confirmImageIfHealthy(now, up && services && driving);
  if (safeMode) { delay(5); return; }

  if (up || now > 60000) servoAllowed = true;
  if (now > 5000 && !driving && !holdOutputs) restartCar(EV_FROZE);
  webLoop(now);

  switch (buttonsLoop(now)) {
    case PICK_SETUP: openSetup(true, now); break;
    case PICK_TEST: wantTest = true; break;
    case PICK_RESTART: restartAt = now; restartWhy = EV_RESTART; break;
    case PICK_UNDO: if (!otaPendingVerify && Update.rollBack()) { restartAt = now; restartWhy = EV_UNDONE; } break;
    default: break;
  }
  DriveStatus d = status();
  bool still = d.escUs == Drive::NEUTRAL;
  if (restartWhy && still && (int32_t)(now - restartAt) >= 0) restartCar(restartWhy);

  // history: did the laptop go quiet while our WiFi was fine?
  static bool laptop = false;
  static uint32_t quietMs = 0;
  if (d.heard) { if (!laptop) note(EV_LAPTOP, 0, (int8_t)netRssi); laptop = true; quietMs = now; }
  netUnheard = d.live && !d.heard;
  if (!d.heard && laptop && now - quietMs > 3000) { laptop = false; if (up) note(EV_LAPTOP_LOST, 0, (int8_t)netRssi); }

  static uint32_t gearMs = 0;
  if (d.live && d.gear) gearMs = now ? now : 1;
  netInGear = gearMs && now - gearMs < 10000;
  bool busy = updatePct >= 0 || otaPendingVerify || setupOn || (webUsedMs && now - webUsedMs < 30000);
  if (up && still && !busy) netQuiet(now, d.heard, quietMs != 0);

  // a healthy minute forgives crashes; three without a dip give some motor power back
  static uint32_t easedMs = 0;
  if (now > 60000) sinceOn.crashes = 0;
  if (sinceOn.level && now - easedMs > 180000) { easedMs = now; sinceOn.level--; }

  if (trimMoved) { trimMoved = false; settings.trim = trimNow; settingsDirty = true; settingsMs = now; }
  if (settingsDirty && still && now - settingsMs > 2000) { settingsDirty = false; saveSettings(); }
  dateHistory();
  saveHistory(still);

  static uint32_t drawn = 0;
  if (now - drawn >= 200) { drawn = now; drawNow(); }
  delay(2);
}

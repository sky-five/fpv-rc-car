// The little screen and the board's buttons.
//
// Screen: one big word for the state, then what to do about it. While driving it sleeps (a small
// moving dot shows it's alive): nobody can see it, and it saves power.
// Buttons: BOOT steps through the menu, holding it picks. Any other button wired between a free
// pin and ground works too, as "pick", without being told about it.
#pragma once
#include "qrcode.h"
#include "oled.h"
#include "net.h"

Oled oled;

// What the main program tells the screen.
struct View {
  bool laptop, armed, updating, pending, testing;
  uint8_t gear, drive;          // DriveState
  int escUs, updatePct;
};

enum Pick : uint8_t { PICK_NONE, PICK_SETUP, PICK_TEST, PICK_RESTART, PICK_UNDO };
enum Page : uint8_t { PAGE_HOME, PAGE_MENU, PAGE_INFO, PAGE_WHY, PAGE_SETUP, PAGE_SURE };

static Page page = PAGE_HOME;
static uint8_t menuAt = 0, sureFor = PICK_NONE;
static uint32_t pageMs = 0, stirMs = 0;
static const char* MENU[] = { "Info", "WiFi setup", "Test steering", "Why it stopped", "Restart", "Undo update", "Close" };
static const int MENU_LEN = 7;

// ---- buttons ----
static const uint8_t EXTRA_PINS[] = { 4, 13, 14, 18, 19, 23, 25, 26, 27, 32, 33 };
static uint16_t extraReady = 0;            // pins that read "not pressed" at the start
uint8_t lastExtraPin = 0;                  // for the web page: which extra button was found

void buttonsBegin() {
  pinMode(BTN_BOOT, INPUT_PULLUP);
  for (uint8_t p : EXTRA_PINS) pinMode(p, INPUT_PULLUP);
  delay(5);
  for (unsigned i = 0; i < sizeof(EXTRA_PINS); i++) if (digitalRead(EXTRA_PINS[i]) == HIGH) extraReady |= 1 << i;
}

// 0 nothing, 1 next (BOOT tapped), 2 pick (BOOT held and let go, or another button).
// Acts when the button is released: restarting with BOOT down would wait for a USB upload.
static bool bootHeld = false;
static uint8_t readButtons(uint32_t now) {
  static uint32_t downMs = 0, extraMs = 0;
  static int extraAt = -1;
  uint8_t out = 0;
  if (digitalRead(BTN_BOOT) == LOW) {
    if (!downMs) downMs = now ? now : 1;
    bootHeld = now - downMs > 600;
  } else if (downMs) {
    uint32_t held = now - downMs;
    downMs = 0;
    bootHeld = false;
    if (held > 600) out = 2; else if (held > 30) out = 1;
  }
  int at = -1;
  for (unsigned i = 0; i < sizeof(EXTRA_PINS); i++) if ((extraReady >> i & 1) && digitalRead(EXTRA_PINS[i]) == LOW) { at = i; break; }
  if (at != extraAt) {
    if (at < 0 && now - extraMs > 30 && now - extraMs < 5000) { out = 2; lastExtraPin = EXTRA_PINS[extraAt]; }
    extraAt = at;
    extraMs = now;
  }
  return out;
}

static void go(Page p, uint32_t now) { page = p; pageMs = now; }

Pick buttonsLoop(uint32_t now) {
  uint8_t b = readButtons(now);
  if (page != PAGE_HOME && page != PAGE_SETUP && now - pageMs > 20000) go(PAGE_HOME, now);
  if (!b) return PICK_NONE;
  stirMs = pageMs = now;
  if (page == PAGE_HOME || page == PAGE_SETUP) { menuAt = 0; go(PAGE_MENU, now); return PICK_NONE; }
  if (page == PAGE_INFO || page == PAGE_WHY) { go(PAGE_MENU, now); return PICK_NONE; }
  if (page == PAGE_SURE) {
    Pick p = b == 2 ? (Pick)sureFor : PICK_NONE;
    go(PAGE_HOME, now);
    return p;
  }
  if (b == 1) { menuAt = (menuAt + 1) % MENU_LEN; return PICK_NONE; }
  switch (menuAt) {
    case 0: go(PAGE_INFO, now); break;
    case 1: go(PAGE_SETUP, now); return PICK_SETUP;
    case 2: go(PAGE_HOME, now); return PICK_TEST;
    case 3: go(PAGE_WHY, now); break;
    case 4: go(PAGE_HOME, now); return PICK_RESTART;
    case 5: sureFor = PICK_UNDO; go(PAGE_SURE, now); break;
    default: go(PAGE_HOME, now);
  }
  return PICK_NONE;
}

// ---- drawing ----
static void say(int x, int y, const char* text, int size = 1) {
  oled.setTextSize(size);
  oled.setCursor(x, y);
  oled.print(text);
}
static void headline(const char* text) {
  oled.clearDisplay();
  oled.setTextColor(OLED_WHITE);
  say(0, 0, text, 2);
  if (strlen(text) > 9) return;
  int level = !netRssi ? 0 : netRssi >= -55 ? 4 : netRssi >= -65 ? 3 : netRssi >= -75 ? 2 : 1;
  for (int i = 0; i < 4; i++) {
    int h = 4 + i * 3, x = 113 + i * 4;
    if (i < level) oled.fillRect(x, 14 - h, 3, h, OLED_WHITE); else oled.drawFastHLine(x, 13, 3, OLED_WHITE);
  }
}

const char* eventText(uint8_t code) {
  static const char* T[] = { "", "Switched on", "POWER DIP", "Crashed", "Froze", "Restarted", "WiFi was stuck",
                             "Joined WiFi", "Lost WiFi", "Laptop found", "Lost laptop", "Setup opened", "Updated", "Update undone", "Safe mode" };
  return code < sizeof(T) / sizeof(T[0]) ? T[code] : "?";
}

static void drawQr(esp_qrcode_handle_t q) {
  int n = esp_qrcode_get_size(q), px = n * 2 + 4 <= 64 ? 2 : 1, side = n * px + 4;
  int top = (64 - side) / 2;
  oled.fillRect(0, top, side, side, OLED_WHITE);
  for (int y = 0; y < n; y++) for (int x = 0; x < n; x++)
    if (esp_qrcode_get_module(q, x, y)) oled.fillRect(2 + x * px, top + 2 + y * px, px, px, OLED_BLACK);
}

static void drawSetup() {
  oled.clearDisplay();
  oled.setTextColor(OLED_WHITE);
  if (WiFi.softAPgetStationNum() > 0) {
    say(0, 0, "ON PHONE", 2);
    say(0, 20, "Open in its browser:");
    say(4, 34, "192.168.4.1", 1);
    say(0, 52, "Pick your WiFi there.");
    return;
  }
  char text[64];
  snprintf(text, sizeof(text), "WIFI:T:WPA;S:%s;P:%s;;", SETUP_SSID, setupCode);
  esp_qrcode_config_t cfg = { drawQr, 4, ESP_QRCODE_ECC_LOW };
  esp_qrcode_generate(&cfg, text);
  say(70, 0, "Scan with");
  say(70, 9, "a phone");
  say(70, 24, "or WiFi");
  say(70, 33, SETUP_SSID);
  say(70, 45, "code");
  say(70, 54, setupCode);
}

static void drawWhy() {
  headline("HISTORY");
  int y = 18;
  for (int i = 1; i <= LOG_SIZE && y < 60; i++) {
    const Event& e = history.e[(history.head + LOG_SIZE - i) % LOG_SIZE];
    if (!e.code || e.code == EV_LAPTOP || e.code == EV_WIFI_UP) continue;
    char line[24];
    uint32_t min = e.up / 60;
    if (e.boot == history.boots) min = (millis() / 1000 - e.up) / 60;
    snprintf(line, sizeof(line), e.boot == history.boots ? "%-15s-%lum" : "%-15s*%lum", eventText(e.code), (unsigned long)min);
    say(0, y, line);
    y += 9;
  }
}

static const char* gearText(uint8_t g) {
  static const char* T[] = { "N", "1", "2", "3", "4", "5", "R1", "R2", "R3" };
  return g < 9 ? T[g] : "?";
}

static void drawHome(const View& v) {
  char line[24];
  if (v.updating) {
    headline("UPDATING");
    snprintf(line, sizeof(line), "%d%%", v.updatePct);
    say(0, 22, line, 2);
    oled.drawRect(0, 44, 128, 12, OLED_WHITE);
    oled.fillRect(2, 46, 124 * clampi(v.updatePct, 0, 100) / 100, 8, OLED_WHITE);
    return;
  }
  if (netState != NET_UP) {
    headline(setupOn && WiFi.softAPgetStationNum() == 0 ? "NO WIFI" : "WAIT");
    say(0, 18, "Looking for");
    say(0, 28, netState == NET_SCAN || !netName[0] ? "your WiFi..." : netName);
    say(0, 40, netProblem());
    say(0, 54, "Button: menu");
    return;
  }
  if (!v.laptop) {
    headline("NO LAPTOP");
    say(0, 18, "Start RC Car on it.");
    say(0, 32, "WiFi:");  say(32, 32, netName);
    say(0, 42, "I am:");  say(32, 42, ipStr);
    say(0, 54, v.pending ? "Checking new version" : "Button: menu");
    return;
  }
  headline(v.testing ? "TESTING" : !v.armed && v.gear ? "LIFT GAS" : v.drive == DRV_BRAKING ? "BRAKE" : v.escUs == 1500 ? "READY" : v.escUs > 1500 ? "DRIVING" : "REVERSE");
  const char* g = gearText(v.gear);
  say(0, 21, g, g[1] ? 3 : 5);
  say(48, 20, netName);
  say(48, 31, netRssi >= -60 ? "Strong signal" : netRssi >= -72 ? "OK signal" : "WEAK signal");
  if (dipPower() < 100) { snprintf(line, sizeof(line), "Motor max %d%%", dipPower()); say(48, 42, line); }
  else if (sinceOn.dips) { snprintf(line, sizeof(line), "Power dips: %d", sinceOn.dips); say(48, 42, line); }
  say(48, 54, v.pending ? "New version" : ipStr);
}

void screenBegin() {
  oled.begin();
  oled.setTextWrap(false);
  oled.clearDisplay();
  oled.display();
}

void screenDraw(const View& v, uint32_t now) {
  // anything new worth looking at wakes it
  static uint32_t lastKey = 0;
  uint32_t key = v.laptop | v.updating << 1 | (uint32_t)netState << 2 | setupOn << 5 | (uint32_t)sinceOn.dips << 8 | v.pending << 16;
  if (key != lastKey) { lastKey = key; stirMs = now; }

  if (setupOn && page == PAGE_HOME && netState != NET_UP) go(PAGE_SETUP, now);
  if (!setupOn && page == PAGE_SETUP) go(PAGE_HOME, now);

  if (page == PAGE_HOME && settings.dimScreen && v.laptop && !v.updating && !v.testing && now - stirMs > 30000) {
    oled.contrast(1);
    oled.clearDisplay();
    oled.fillRect((now / 2000 * 13) % 124, 20 + (now / 2000 * 7) % 40, 2, 2, OLED_WHITE);
    oled.display();
    return;
  }
  oled.contrast(0x60);
  char line[28];
  switch (page) {
    case PAGE_MENU:
      headline("MENU");
      for (int i = 0; i < 4; i++) {
        int k = (menuAt + i) % MENU_LEN, y = 18 + i * 11;
        oled.setTextColor(i ? OLED_WHITE : OLED_BLACK);
        if (!i) oled.fillRect(0, y - 1, 128, 10, OLED_WHITE);
        say(4, y, MENU[k]);
      }
      oled.setTextColor(OLED_WHITE);
      say(56, 0, bootHeld ? "let go" : "tap: next");
      say(56, 8, bootHeld ? "to pick" : "hold:pick");
      break;
    case PAGE_INFO:
      headline("INFO");
      snprintf(line, sizeof(line), "Version %s", FW_VERSION);  say(0, 18, line);
      snprintf(line, sizeof(line), "WiFi %.16s", netName);     say(0, 27, line);
      snprintf(line, sizeof(line), "%s  %d dBm", ipStr, netRssi); say(0, 36, line);
      snprintf(line, sizeof(line), "Power dips %d", sinceOn.dips); say(0, 45, line);
      snprintf(line, sizeof(line), "WiFi drops %d", sinceOn.wifiDrops); say(0, 54, line);
      break;
    case PAGE_WHY: drawWhy(); break;
    case PAGE_SETUP: drawSetup(); break;
    case PAGE_SURE:
      headline("SURE?");
      say(0, 20, "Go back to the");
      say(0, 30, "previous version?");
      say(0, 46, bootHeld ? "Let go: yes" : "Hold: yes   Tap: no");
      break;
    default: drawHome(v);
  }
  oled.display();
}

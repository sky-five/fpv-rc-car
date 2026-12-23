// The car's web page and its small API: http://rc-car.local, or the address on the car's screen.
// The laptop app shows the same page under Settings > Car.
//
// Changing anything needs the header "X-RC: 1". Another website open in the same browser can't
// send that, so it can't touch the car. Like driving itself, it trusts whoever is on the WiFi.
#pragma once
#include <WebServer.h>
#include <Update.h>
#include "net.h"
#include "page.h"

WebServer web(80);

// Filled in by the main program.
struct WebHooks {
  DriveStatus (*status)();
  void (*applySettings)();
  void (*steeringTest)();
  void (*holdOutputs)(bool);
  void (*progress)(int percent);     // -1: not updating
  bool (*pending)();
};
static WebHooks hook;
static uint32_t restartAt = 0;       // restart a moment later, so the answer still gets out
static uint8_t restartWhy = 0;
static bool retryNet = false;
static uint32_t retryNetAt = 0;
uint32_t webUsedMs = 0;              // someone is looking at the page: don't change WiFi under them

static String quoted(const char* s) {
  String o = "\"";
  for (; *s; s++) {
    unsigned char c = *s;
    if (c == '"' || c == '\\') { o += '\\'; o += (char)c; }
    else if (c < 32) { char b[8]; snprintf(b, sizeof(b), "\\u%04x", c); o += b; }
    else o += (char)c;
  }
  return o + "\"";
}
static void reply(int code, const String& body) {
  web.sendHeader("Cache-Control", "no-store");
  web.send(code, "application/json", body);
}
static void refuse(int code, const char* why) { reply(code, String("{\"error\":") + quoted(why) + "}"); }

// Only answer to our own address: stops a web page from reaching us under its own name.
static bool ourName() {
  String h = web.hostHeader();
  int colon = h.indexOf(':');
  if (colon >= 0) h = h.substring(0, colon);
  if (h.equalsIgnoreCase(CAR_NAME ".local") || h.equalsIgnoreCase(CAR_NAME)) return true;
  IPAddress ip;
  return ip.fromString(h);
}
static bool allowed() {
  if (!ourName()) { refuse(403, "wrong address"); return false; }
  webUsedMs = millis();
  if (web.method() == HTTP_POST && web.header("X-RC") != "1") { refuse(403, "not from the car's page"); return false; }
  return true;
}

static void sendSettings() {
  String o = "{";
  for (const SettingInfo& i : SETTINGS) { if (o.length() > 1) o += ','; o += '"'; o += i.key; o += "\":"; o += settings.*(i.field); }
  reply(200, o + "}");
}

static void sendStatus() {
  DriveStatus d = hook.status();
  char b[420];
  snprintf(b, sizeof(b),
           "{\"fw\":\"%s\",\"up\":%lu,\"ip\":\"%s\",\"rssi\":%d,\"laptop\":%s,\"pps\":%u,\"gear\":%u,\"moving\":%s,\"dips\":%u,\"power\":%d,"
           "\"drops\":%u,\"reset\":%d,\"heap\":%lu,\"tx\":%d,\"rate\":%d,\"pin\":%u,\"setup\":%s,\"pending\":%s,\"undo\":%s,\"safe\":%s,\"problem\":",
           FW_VERSION, (unsigned long)(millis() / 1000), netState == NET_UP ? ipStr : "192.168.4.1", netRssi, d.live ? "true" : "false", d.pps, d.gear,
           d.escUs != 1500 ? "true" : "false", sinceOn.dips, dipPower(), sinceOn.wifiDrops, (int)esp_reset_reason(), (unsigned long)esp_get_free_heap_size(),
           (int)txPower / 4, netRate, lastExtraPin, setupOn ? "true" : "false", hook.pending() ? "true" : "false", Update.canRollBack() ? "true" : "false", safeMode ? "true" : "false");
  String o = String(b) + quoted(netProblem()) + ",\"wifi\":" + quoted(netState == NET_UP ? netName : "") + ",\"nets\":[";
  bool first = true;
  for (int i = 0; i < knownCount(); i++) {
    const WifiNet* n = known(i);
    if (!n) continue;
    if (!first) o += ',';
    first = false;
    o += String("{\"n\":") + quoted(n->ssid) + ",\"s\":" + (i < saved.count ? "1}" : "0}");
  }
  reply(200, o + "]}");
}

static void sendLog() {
  String o = String("{\"boot\":") + history.boots + ",\"up\":" + (unsigned long)(millis() / 1000) + ",\"now\":" + unixTime() + ",\"events\":[";
  bool first = true;
  for (int i = 1; i <= LOG_SIZE; i++) {
    const Event& e = history.e[(history.head + LOG_SIZE - i) % LOG_SIZE];
    if (!e.code) break;
    if (!first) o += ',';
    first = false;
    o += String("{\"c\":") + e.code + ",\"t\":" + e.when + ",\"up\":" + e.up + ",\"b\":" + e.boot + ",\"rssi\":" + e.rssi + ",\"why\":" + quoted(e.code == EV_WIFI_LOST ? wifiReasonText(e.arg) : "") + "}";
  }
  reply(200, o + "]}");
}

static void postSettings() {
  bool any = false;
  for (int i = 0; i < web.args(); i++) {
    if (web.argName(i) == "plain") continue;
    if (!changeSetting(settings, web.argName(i).c_str(), web.arg(i).toInt())) { refuse(400, "unknown setting"); return; }
    any = true;
  }
  if (any) hook.applySettings();
  sendSettings();
}

static void postWifi() {
  if (web.hasArg("forget")) {
    if (!forgetNetwork(web.arg("forget").c_str())) { refuse(400, "That one is built in or unknown."); return; }
  } else if (!addNetwork(web.arg("ssid").c_str(), web.arg("pass").c_str())) {
    refuse(400, web.arg("ssid").length() ? "A WiFi password has at least 8 characters." : "Type the WiFi name.");
    return;
  } else { retryNet = true; retryNetAt = millis() + 1200; }
  reply(200, "{\"ok\":true}");
}

static void postDo() {
  String w = web.arg("what");
  DriveStatus d = hook.status();
  if (d.escUs != 1500) { refuse(409, "Stop the car first."); return; }
  if (w == "test") hook.steeringTest();
  else if (w == "wifi") { retryNet = true; retryNetAt = millis() + 300; }        // join the strongest one
  else if (w == "restart") { restartAt = millis() + 400; restartWhy = EV_RESTART; }
  else if (w == "undo") {
    if (hook.pending() || !Update.rollBack()) { refuse(409, "There is no previous version to go back to."); return; }
    restartAt = millis() + 400; restartWhy = EV_UNDONE;
  } else if (w == "reset") { settings = CarSettings(); hook.applySettings(); }
  else { refuse(400, "unknown"); return; }
  reply(200, "{\"ok\":true}");
}

// ---- update by file ----
static String uploadError;
static void uploadChunk() {
  HTTPUpload& u = web.upload();
  alive();
  if (u.status == UPLOAD_FILE_START) {
    uploadError = "";
    if (!ourName() || web.header("X-RC") != "1") uploadError = "not from the car's page";
    else if (hook.status().escUs != 1500) uploadError = "Stop the car first.";
    else if (hook.pending()) uploadError = "Still checking the last update. Try again in a minute.";
    if (uploadError.length()) return;
    hook.holdOutputs(true);
    if (!Update.begin(UPDATE_SIZE_UNKNOWN)) uploadError = Update.errorString();
  } else if (u.status == UPLOAD_FILE_WRITE) {
    if (uploadError.length()) return;
    if (Update.write(u.buf, u.currentSize) != u.currentSize) uploadError = Update.errorString();
    hook.progress(web.clientContentLength() ? (int)(100ULL * u.totalSize / web.clientContentLength()) : 0);
  } else if (u.status == UPLOAD_FILE_END) {
    if (!uploadError.length() && !Update.end(true)) uploadError = String("That isn't car software: ") + Update.errorString();
  } else {
    Update.abort();
    uploadError = "interrupted";
    hook.holdOutputs(false);
    hook.progress(-1);
  }
}
static void uploadDone() {
  if (!uploadError.length() && !Update.isFinished()) uploadError = "No file arrived.";
  if (uploadError.length()) { Update.abort(); hook.holdOutputs(false); hook.progress(-1); refuse(400, uploadError.c_str()); return; }
  restartAt = millis() + 500; restartWhy = EV_UPDATED;
  reply(200, "{\"ok\":true}");
}

template <void (*Handler)()> static void guarded() { if (allowed()) Handler(); }

void webBegin(const WebHooks& h) {
  hook = h;
  static const char* want[] = { "X-RC" };
  web.collectHeaders(want, 1);
  web.on("/", HTTP_GET, []() {
    web.sendHeader("Content-Security-Policy", "frame-ancestors 'self' http://127.0.0.1:* http://localhost:*");
    web.sendHeader("Cache-Control", "no-cache");
    web.send_P(200, "text/html", PAGE);
  });
  web.on("/api/status", HTTP_GET, guarded<sendStatus>);
  web.on("/api/log", HTTP_GET, guarded<sendLog>);
  web.on("/api/settings", HTTP_GET, guarded<sendSettings>);
  web.on("/api/settings", HTTP_POST, guarded<postSettings>);
  web.on("/api/seen", HTTP_GET, []() {
    if (!allowed()) return;
    String o = "{\"seen\":[";
    for (int i = 0; i < numSeen; i++) o += String(i ? "," : "") + "{\"n\":" + quoted(seen[i].ssid) + ",\"r\":" + seen[i].rssi + "}";
    reply(200, o + "]}");
  });
  web.on("/api/wifi", HTTP_POST, guarded<postWifi>);
  web.on("/api/do", HTTP_POST, guarded<postDo>);
  web.on("/update", HTTP_POST, uploadDone, uploadChunk);
  web.onNotFound([]() {               // phones check for a sign-in page: send them to ours
    if (!setupOn) { web.send(404, "text/plain", "not here"); return; }
    web.sendHeader("Location", "http://192.168.4.1/");
    web.send(302, "text/plain", "");
  });
  web.begin();
}

void webLoop(uint32_t now) {
  web.handleClient();
  if (retryNet && (int32_t)(now - retryNetAt) >= 0) { retryNet = false; netRetry(); }
}

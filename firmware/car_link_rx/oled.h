// The 128x64 screen (SSD1306 on pins 21 and 22), driven by hand instead of by the chip's I2C unit.
// That driver waits forever when a more urgent task interrupts it at the wrong moment, which froze
// the car within 20 seconds (3.0.0). This can't wait for anything: no answer = no screen, carry on.
#pragma once
#include <Arduino.h>
#include <Adafruit_GFX.h>
#include "driver/gpio.h"

#define OLED_BLACK 0
#define OLED_WHITE 1

class Oled : public GFXcanvas1 {
 public:
  Oled() : GFXcanvas1(128, 64) {}

  void begin() {
    gpio_config_t c = {};
    c.pin_bit_mask = 1ULL << SDA_PIN | 1ULL << SCL_PIN;
    c.mode = GPIO_MODE_INPUT_OUTPUT_OD;
    c.pull_up_en = GPIO_PULLUP_ENABLE;
    gpio_config(&c);
    start();
  }
  void clearDisplay() { fillScreen(OLED_BLACK); }
  void contrast(uint8_t v) { if (v != bright) { bright = v; const uint8_t c[] = { 0x81, v }; commands(c, 2); } }

  // Sends only the lines that changed.
  void display() {
    if (!found) { if (millis() - triedMs < 5000) return; start(); if (!found) return; }
    const uint8_t* px = getBuffer();
    for (int page = 0; page < 8; page++) {
      uint8_t row[128];
      for (int x = 0; x < 128; x++) {
        uint8_t b = 0;
        for (int y = 0; y < 8; y++) if (px[(page * 8 + y) * 16 + x / 8] & (0x80 >> (x & 7))) b |= 1 << y;
        row[x] = b;
      }
      if (sentAll && !memcmp(row, sent[page], 128)) continue;
      const uint8_t c[] = { 0x22, (uint8_t)page, (uint8_t)page, 0x21, 0, 127 };
      if (!commands(c, sizeof(c)) || !send(0x40, row, 128)) { found = false; triedMs = millis(); return; }
      memcpy(sent[page], row, 128);
    }
    sentAll = true;
  }

 private:
  static const gpio_num_t SDA_PIN = GPIO_NUM_21, SCL_PIN = GPIO_NUM_22;
  static const uint8_t ADDRESS = 0x3C;
  uint8_t sent[8][128] = {};
  uint8_t bright = 0xCF;
  bool found = false, sentAll = false;
  uint32_t triedMs = 0;

  void start() {
    triedMs = millis();
    for (int i = 0; i < 9; i++) { scl(0); scl(1); }     // a screen interrupted by a restart may hold the line
    const uint8_t c[] = { 0xAE, 0xD5, 0x80, 0xA8, 63, 0xD3, 0, 0x40, 0x8D, 0x14, 0x20, 0, 0xA1, 0xC8, 0xDA, 0x12,
                          0x81, bright, 0xD9, 0xF1, 0xDB, 0x40, 0xA4, 0xA6, 0x2E, 0xAF };
    found = commands(c, sizeof(c));
    sentAll = false;
  }
  bool commands(const uint8_t* c, int n) { return send(0x00, c, n); }

  static void sda(int v) { gpio_set_level(SDA_PIN, v); delayMicroseconds(1); }
  static void scl(int v) { gpio_set_level(SCL_PIN, v); delayMicroseconds(1); }
  static bool put(uint8_t b) {
    for (int i = 0; i < 8; i++, b <<= 1) { sda(b >> 7); scl(1); scl(0); }
    sda(1); scl(1);
    bool ok = !gpio_get_level(SDA_PIN);
    scl(0);
    return ok;
  }
  static bool send(uint8_t kind, const uint8_t* d, int n) {
    sda(1); scl(1); sda(0); scl(0);
    bool ok = put(ADDRESS << 1) && put(kind);
    for (int i = 0; ok && i < n; i++) ok = put(d[i]);
    sda(0); scl(1); sda(1);
    return ok;
  }
};

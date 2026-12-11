// stm32_oled_test — minimal Blue Pill (STM32F103C8T6) + SSD1306 128x64 I2C check.
//
// Core:    STM32duino ("STM32 MCU based boards")
// Board:   Generic STM32F1 series -> BluePill F103C8 (or F103CB for 128K clones)
// Library: U8g2 (Library Manager)
//
// Wiring (I2C1):
//   OLED VCC -> 3.3V
//   OLED GND -> GND
//   OLED SCL -> PB6
//   OLED SDA -> PB7
//
// What it does:
//   - LED on PC13 blinks once per second (heartbeat, works even without OLED)
//   - OLED shows uptime as HH:MM:SS plus a seconds counter
//   - Serial (USART1: PA9 TX, PA10 RX, 115200; Arduino IDE USB support: None) prints the same once per second
//   - If no device answers at 0x3C/0x3D, LED blinks fast and Serial reports it

#include <Wire.h>
#include <U8g2lib.h>

#define LED_PIN   PC13      // onboard LED, active LOW
#define I2C_SCL   PB6
#define I2C_SDA   PB7

// Full frame buffer (1 KB RAM) — fine on STM32
U8G2_SSD1306_128X64_NONAME_F_HW_I2C u8g2(U8G2_R0, U8X8_PIN_NONE);

static uint8_t oledAddr = 0;   // 7-bit address found on the bus, 0 = none

// Probe one I2C address, true if a device ACKs
static bool i2cProbe(uint8_t addr) {
  Wire.beginTransmission(addr);
  return Wire.endTransmission() == 0;
}

void setup() {
  pinMode(LED_PIN, OUTPUT);
  digitalWrite(LED_PIN, HIGH);   // LED off

  Serial.begin(115200);

  Wire.setSCL(I2C_SCL);
  Wire.setSDA(I2C_SDA);
  Wire.begin();
  Wire.setClock(400000);

  if (i2cProbe(0x3C))      oledAddr = 0x3C;
  else if (i2cProbe(0x3D)) oledAddr = 0x3D;

  if (oledAddr) {
    u8g2.setI2CAddress(oledAddr << 1);   // U8g2 expects 8-bit address
    u8g2.begin();
    u8g2.setContrast(255);
  }
}

void loop() {
  static uint32_t lastTick = 0;
  static uint32_t lastBlink = 0;
  uint32_t now = millis();

  // No display: fast blink + periodic message, nothing else
  if (!oledAddr) {
    if (now - lastBlink >= 100) {
      lastBlink = now;
      digitalWrite(LED_PIN, !digitalRead(LED_PIN));
    }
    if (now - lastTick >= 1000) {
      lastTick = now;
      Serial.println("OLED not found at 0x3C/0x3D, check wiring");
    }
    return;
  }

  // Short LED flash at the start of every second
  digitalWrite(LED_PIN, (now % 1000) < 50 ? LOW : HIGH);

  if (now - lastTick < 1000) return;
  lastTick += 1000;

  uint32_t secs = now / 1000;
  char hms[12];
  char cnt[24];
  snprintf(hms, sizeof(hms), "%02lu:%02lu:%02lu",
           (unsigned long)(secs / 3600),
           (unsigned long)(secs / 60 % 60),
           (unsigned long)(secs % 60));
  snprintf(cnt, sizeof(cnt), "sec: %lu", (unsigned long)secs);

  u8g2.clearBuffer();

  u8g2.setFont(u8g2_font_6x10_tf);
  u8g2.drawStr(0, 10, "Wall-E started :-)");
  u8g2.drawHLine(0, 13, 128);

  u8g2.setFont(u8g2_font_logisoso24_tn);   // digits and ':' only
  u8g2.drawStr((128 - u8g2.getStrWidth(hms)) / 2, 44, hms);

  u8g2.setFont(u8g2_font_6x10_tf);
  u8g2.drawStr(0, 62, cnt);
  char addr[8];
  snprintf(addr, sizeof(addr), "0x%02X", oledAddr);
  u8g2.drawStr(128 - u8g2.getStrWidth(addr), 62, addr);

  uint32_t t0 = micros();
  u8g2.sendBuffer();
  uint32_t dt = micros() - t0;

  Serial.print(hms);
  Serial.print("  frame ");
  Serial.print(dt);
  Serial.println(" us");
}

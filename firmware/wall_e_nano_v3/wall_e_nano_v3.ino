// tank_fw.ino — tracked chassis motor firmware
// Board  : Arduino Nano V3 (ATmega328P, 16 MHz)
// Drivers: 2x BTS7960 (IBT-2), motors: 2x GB37-3540 (no encoders)
// Host   : Raspberry Pi over USB serial, line-based ASCII protocol (see README.md)
//
// Timer usage:
//   Timer0 - Arduino millis(); its COMPA interrupt is borrowed as the ~976 Hz control tick
//   Timer1 - PWM for LEFT motor  (D9 = OC1A, D10 = OC1B)
//   Timer2 - PWM for RIGHT motor (D3 = OC2B, D11 = OC2A)
// Consequences: no analogWrite() on D3/D5/D6/D9/D10/D11, no Servo lib (Timer1), no tone() (Timer2).
//
// ADC: battery voltage on A6 via divider, internal 1.1 V reference, driven directly
// (non-blocking) from loop(). Do not call analogRead() - it would change the reference/channel.

#include <Arduino.h>
#include <EEPROM.h>
#include <util/atomic.h>
#include <stdlib.h>
#include <string.h>

#define FW_VERSION "0.4.0"

// ---------------------------------------------------------------------------
// Configuration
// ---------------------------------------------------------------------------

// PWM frequency:
//   1 -> ~31.4 kHz (inaudible, slightly above the 25 kHz BTS7960 datasheet figure)
//   8 -> ~3.9 kHz  (audible whine, well within spec)
#define PWM_PRESCALER 8

static const uint32_t SERIAL_BAUD = 115200;

// R_EN and L_EN of each BTS7960 are tied together and driven by one pin
static const uint8_t PIN_EN_LEFT  = 7;
static const uint8_t PIN_EN_RIGHT = 8;

// Motors on a tank are mounted mirrored: flip one so that +speed means "forward" for both
static const bool INVERT_LEFT  = false;
static const bool INVERT_RIGHT = true;

// Defaults (all can be changed at runtime via the protocol)
static const uint16_t DEFAULT_ACCEL      = 2000;  // permille per second (0 -> 100% in 0.5 s)
static const uint16_t DEFAULT_DECEL      = 3000;  // permille per second
static const uint8_t  DEFAULT_MIN_DUTY   = 0;     // duty for the smallest non-zero speed (deadband)
// Duty at 100%: limits average motor voltage. Pack is LiFePO4 4S (resting full ~13.4 V,
// 14.6 V only while charging), motors are 12 V: 255 * 12 / 13.4 ~= 228
static const uint8_t  DEFAULT_MAX_DUTY   = 228;
static const uint16_t DEFAULT_TIMEOUT_MS = 500;   // failsafe: stop if host is silent this long (0 = off)

static const int16_t SPEED_MAX = 1000;            // protocol speed range: -1000..+1000

// Battery measurement: BAT+ -- R1 --+-- R2 -- GND, midpoint to A6 (+100 nF to GND)
static const uint8_t  BAT_ADC_CHANNEL = 6;        // A6 (analog-only pin on Nano)
static const uint32_t BAT_R1          = 150000;   // ohm, 1 %
static const uint32_t BAT_R2          = 10000;    // ohm, 1 %
static const uint16_t BAT_VREF_MV     = 1100;     // nominal internal bandgap (real chip: 1.0..1.2 V -> calibrate!)
static const uint8_t  BAT_OVERSAMPLE  = 64;       // samples per block (64 * 1023 fits uint16)
static const uint8_t  BAT_FILTER_SHIFT = 4;       // IIR alpha = 1/16 per block (~7 ms) -> tau ~110 ms
// Nominal scale in Q16: mV = (sum * scale) >> 16; with 64 samples 1024*64 = 65536,
// so scale = Vref_mV * (R1 + R2) / R2  (= 17600 for 150k/10k)
static const uint16_t BAT_SCALE_NOMINAL = (uint16_t)(BAT_VREF_MV * (BAT_R1 + BAT_R2) / BAT_R2);

// Low-battery protection, LiFePO4 4S. Thresholds apply to the filtered voltage *under load*:
// the pack sags under motor current, so they sit above the BMS cutoff (2.5 V/cell = 10.0 V).
// A level must hold continuously for BAT_TRIP_MS to trip, so start-up current spikes do not.
// Both states are latched: they clear only on reset or "B CLR" (a rested LiFePO4 rebounds
// almost to nominal, so recovery by voltage would oscillate drive -> cut -> rebound -> drive).
static const uint16_t DEFAULT_BAT_WARN_MV = 12000;  // 3.00 V/cell: warn, motors keep running
static const uint16_t DEFAULT_BAT_CUT_MV  = 11200;  // 2.80 V/cell: smooth stop, M refused
static const uint16_t BAT_TRIP_MS         = 2000;
static const uint16_t BAT_PRESENT_MV      = 5000;   // below this: divider absent (USB-only bench), no protection

// Duty compensation: duty *= ref / Vbat, so the motor sees the voltage it would at ref.
// Off by default (ref = 0); "B CMP 13400" matches DEFAULT_MAX_DUTY (228 ~= 12 V at 13.4 V).
static const uint16_t DEFAULT_BAT_COMP_REF_MV = 0;
static const uint16_t BAT_COMP_MIN_Q8   = 192;      // factor limits: 0.75 .. 1.50
static const uint16_t BAT_COMP_MAX_Q8   = 384;
static const uint16_t BAT_COMP_PERIOD_MS = 100;     // factor update rate (filter tau is ~110 ms)

static const uint16_t EEPROM_MAGIC = 0x7B02;
static const int      EEPROM_ADDR  = 0;

// Timer0 tick: 16 MHz / 64 / 256 = 976.5625 Hz -> 1.024 ms per tick

// ---------------------------------------------------------------------------
// Shared state (main loop <-> ISR)
// ---------------------------------------------------------------------------

struct Motor {
  volatile int16_t target;   // permille, written by main, read by ISR
  volatile int32_t cur_q8;   // current speed, permille << 8 (Q8 fixed point)
  bool invert;
};

static Motor motL = {0, 0, INVERT_LEFT};
static Motor motR = {0, 0, INVERT_RIGHT};

static volatile int32_t  accelStepQ8;     // Q8 permille per tick
static volatile int32_t  decelStepQ8;
static volatile uint8_t  minDuty = DEFAULT_MIN_DUTY;
static volatile uint8_t  maxDuty = DEFAULT_MAX_DUTY;
static volatile uint16_t compQ8  = 256;   // duty compensation factor, Q8 (256 = 1.0)

static volatile uint16_t tickCount;       // free-running tick counter
static volatile uint16_t lastCmdTick;     // tick of the last valid host command
static volatile uint16_t timeoutTicks;    // 0 = failsafe disabled
static volatile bool     failsafe;        // set by ISR when the host went silent

static uint16_t cfgAccel   = DEFAULT_ACCEL;
static uint16_t cfgDecel   = DEFAULT_DECEL;
static uint16_t cfgTimeout = DEFAULT_TIMEOUT_MS;

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

// permille/s -> Q8 permille per tick: rate * 256 * 1.024 / 1000 = rate * 32768 / 125000
static int32_t rateToStepQ8(uint32_t rate) {
  int32_t step = (int32_t)((rate * 32768UL) / 125000UL);
  return step < 1 ? 1 : step;
}

// ms -> ticks: ms / 1.024 = ms * 125 / 128
static uint16_t msToTicks(uint32_t ms) {
  return (uint16_t)((ms * 125UL) / 128UL);
}

// |speed| (0..1000) -> duty (0 or minDuty..maxDuty). Called from ISR, so no division:
// x / 1000 ~= (x * 4195) >> 22 (error +0.02%, still floors to exact span at 1000)
static inline uint8_t speedToDuty(uint16_t mag) {
  if (mag == 0) return 0;
  uint8_t lo = minDuty, hi = maxDuty;
  uint32_t span = (uint32_t)(hi - lo);
  uint16_t d = lo + (uint8_t)((span * mag * 4195UL) >> 22);
  d = (uint16_t)(((uint32_t)d * compQ8) >> 8);
  return d > 255 ? 255 : (uint8_t)d;
}

// Write PWM registers for both motors from current speeds (call with interrupts disabled or from ISR)
static inline void applyOutputs() {
  int16_t sl = (int16_t)(motL.cur_q8 / 256);  // truncate toward zero
  int16_t sr = (int16_t)(motR.cur_q8 / 256);
  if (motL.invert) sl = -sl;
  if (motR.invert) sr = -sr;

  uint8_t dl = speedToDuty(sl >= 0 ? sl : -sl);
  uint8_t dr = speedToDuty(sr >= 0 ? sr : -sr);

  // One half-bridge PWMs, the other is held low -> off-time = low-side brake (slow decay).
  // Both OCRs of a timer are double-buffered and latch together at TOP, so no glitch on reversal.
  if (sl >= 0) { OCR1A = dl; OCR1B = 0; } else { OCR1A = 0; OCR1B = dl; }
  if (sr >= 0) { OCR2B = dr; OCR2A = 0; } else { OCR2B = 0; OCR2A = dr; }
}

// Linear (trapezoidal) ramp of one motor toward its target
static inline void rampMotor(Motor &m, int32_t accel, int32_t decel) {
  int32_t cur = m.cur_q8;
  int32_t tgt = (int32_t)m.target << 8;
  if (cur == tgt) return;

  // Moving toward zero (|speed| shrinks) uses decel, away from zero uses accel.
  // A reversal (+500 -> -500) therefore decelerates to 0, then accelerates the other way.
  bool towardZero = (cur > 0 && tgt < cur) || (cur < 0 && tgt > cur);
  int32_t step = towardZero ? decel : accel;

  if (cur < tgt) { cur += step; if (cur > tgt) cur = tgt; }
  else           { cur -= step; if (cur < tgt) cur = tgt; }

  // Do not overshoot zero with the decel step: stop exactly at 0 for one tick
  if (towardZero && ((m.cur_q8 > 0 && cur < 0) || (m.cur_q8 < 0 && cur > 0))) cur = 0;

  m.cur_q8 = cur;
}

// ---------------------------------------------------------------------------
// Control tick (~976 Hz)
// ---------------------------------------------------------------------------

ISR(TIMER0_COMPA_vect) {
  uint16_t now = ++tickCount;

  // Failsafe: host silent -> smooth stop with the decel ramp
  if (timeoutTicks && !failsafe && (uint16_t)(now - lastCmdTick) > timeoutTicks) {
    failsafe = true;
    motL.target = 0;
    motR.target = 0;
  }

  int32_t a = accelStepQ8, d = decelStepQ8;
  rampMotor(motL, a, d);
  rampMotor(motR, a, d);
  applyOutputs();
}

// ---------------------------------------------------------------------------
// Hardware setup
// ---------------------------------------------------------------------------

static void setupPwmTimers() {
  // Outputs low before connecting compare units
  pinMode(9, OUTPUT);  pinMode(10, OUTPUT);
  pinMode(3, OUTPUT);  pinMode(11, OUTPUT);
  digitalWrite(9, LOW); digitalWrite(10, LOW);
  digitalWrite(3, LOW); digitalWrite(11, LOW);

  ATOMIC_BLOCK(ATOMIC_RESTORESTATE) {
    // Timer1: mode 1, phase-correct 8-bit (TOP=0xFF), non-inverting on A and B.
    // Phase-correct gives clean 0% (constant low) and 100% (constant high).
    TCCR1A = 0; TCCR1B = 0; TCNT1 = 0;
    OCR1A = 0; OCR1B = 0;
    TCCR1A = _BV(COM1A1) | _BV(COM1B1) | _BV(WGM10);
#if PWM_PRESCALER == 1
    TCCR1B = _BV(CS10);
#elif PWM_PRESCALER == 8
    TCCR1B = _BV(CS11);
#else
#error "PWM_PRESCALER must be 1 or 8"
#endif

    // Timer2: mode 1, phase-correct 8-bit, non-inverting on A and B, same frequency as Timer1
    TCCR2A = 0; TCCR2B = 0; TCNT2 = 0;
    OCR2A = 0; OCR2B = 0;
    TCCR2A = _BV(COM2A1) | _BV(COM2B1) | _BV(WGM20);
#if PWM_PRESCALER == 1
    TCCR2B = _BV(CS20);
#else
    TCCR2B = _BV(CS21);
#endif
  }
}

static void setupControlTick() {
  // Timer0 is already running for millis(); add a compare-match interrupt mid-period.
  OCR0A = 0x80;
  TIMSK0 |= _BV(OCIE0A);
}

// ---------------------------------------------------------------------------
// Battery voltage (non-blocking ADC, polled from loop)
// ---------------------------------------------------------------------------

struct BatCal {
  uint16_t magic;
  uint16_t scale;     // Q16 mV per sum-LSB
  uint16_t scaleInv;  // ~scale, integrity check
};

static uint16_t batScale = BAT_SCALE_NOMINAL;
static uint16_t adcSum;
static uint8_t  adcCount;
static uint8_t  adcDiscardBlocks = 3;   // let the 1.1 V reference settle after switching
static bool     adcRunning;
static int32_t  batFiltQ4;             // filtered mV << 4
static uint16_t batLastBlockMv;        // last unfiltered block, mV
static bool     batValid;

static void loadBatCal() {
  BatCal c;
  EEPROM.get(EEPROM_ADDR, c);
  // UL: int is 16-bit on AVR, 17600 * 5 would overflow
  if (c.magic == EEPROM_MAGIC && (uint16_t)~c.scale == c.scaleInv &&
      c.scale > BAT_SCALE_NOMINAL * 3UL / 4 && c.scale < BAT_SCALE_NOMINAL * 5UL / 4) {
    batScale = c.scale;
  } else {
    batScale = BAT_SCALE_NOMINAL;
  }
}

static void saveBatCal() {
  BatCal c = {EEPROM_MAGIC, batScale, (uint16_t)~batScale};
  EEPROM.put(EEPROM_ADDR, c);  // put() only rewrites bytes that changed
}

static void setupAdc() {
  // Internal 1.1 V reference, right-adjusted, channel A6
  ADMUX  = _BV(REFS1) | _BV(REFS0) | (BAT_ADC_CHANNEL & 0x0F);
  // Enable, prescaler 128 -> 125 kHz ADC clock (~104 us per conversion)
  ADCSRA = _BV(ADEN) | _BV(ADPS2) | _BV(ADPS1) | _BV(ADPS0);
  adcRunning = false;
}

static uint16_t sumToMv(uint16_t sum) {
  return (uint16_t)(((uint32_t)sum * batScale) >> 16);
}

static void batteryBlockDone(uint16_t sum) {
  if (adcDiscardBlocks) { adcDiscardBlocks--; return; }
  uint16_t mv = sumToMv(sum);
  batLastBlockMv = mv;
  int32_t sample = (int32_t)mv << 4;
  if (!batValid) {
    batFiltQ4 = sample;
    batValid = true;
  } else {
    batFiltQ4 += (sample - batFiltQ4) >> BAT_FILTER_SHIFT;
  }
}

// Call often from loop(): collects one conversion per call when ready, never blocks
static void pollBattery() {
  if (adcRunning) {
    if (ADCSRA & _BV(ADSC)) return;   // conversion still in progress
    adcSum += ADC;
    if (++adcCount >= BAT_OVERSAMPLE) {
      batteryBlockDone(adcSum);
      adcSum = 0;
      adcCount = 0;
    }
  }
  ADCSRA |= _BV(ADSC);
  adcRunning = true;
}

static uint16_t batteryMv() {
  return (uint16_t)((batFiltQ4 + 8) >> 4);
}

// ---------------------------------------------------------------------------
// Low-battery protection and duty compensation (main loop only)
// ---------------------------------------------------------------------------

enum BatState : uint8_t { BAT_OK = 0, BAT_LOW = 1, BAT_CRIT = 2 };

static uint16_t batWarnMv  = DEFAULT_BAT_WARN_MV;
static uint16_t batCutMv   = DEFAULT_BAT_CUT_MV;    // 0 = cutoff disabled
static uint16_t batCompRef = DEFAULT_BAT_COMP_REF_MV;
static uint8_t  batState   = BAT_OK;
static uint32_t batBelowWarnSince, batBelowCutSince;
static bool     batBelowWarn, batBelowCut;

static bool batPresent() {
  return batValid && batteryMv() >= BAT_PRESENT_MV;
}

static void batEvent(const __FlashStringHelper *what, uint16_t mv) {
  Serial.print(F("EV BAT "));
  Serial.print(what);
  Serial.print(' ');
  Serial.println(mv);
}

static void batCutoff() {
  ATOMIC_BLOCK(ATOMIC_RESTORESTATE) { motL.target = 0; motR.target = 0; }  // decel ramp
}

// True while `cond` has held continuously for BAT_TRIP_MS
static bool held(bool cond, bool &active, uint32_t &since, uint32_t now) {
  if (!cond) { active = false; return false; }
  if (!active) { active = true; since = now; }
  return (uint32_t)(now - since) >= BAT_TRIP_MS;
}

static void updateCompensation() {
  uint16_t q8 = 256;
  if (batCompRef && batPresent()) {
    uint32_t f = ((uint32_t)batCompRef << 8) / batteryMv();
    if (f < BAT_COMP_MIN_Q8) f = BAT_COMP_MIN_Q8;
    if (f > BAT_COMP_MAX_Q8) f = BAT_COMP_MAX_Q8;
    q8 = (uint16_t)f;
  }
  ATOMIC_BLOCK(ATOMIC_RESTORESTATE) { compQ8 = q8; }
}

// Call from loop()
static void pollBatteryState() {
  uint32_t now = millis();

  static uint32_t lastComp;
  if ((uint32_t)(now - lastComp) >= BAT_COMP_PERIOD_MS) {
    lastComp = now;
    updateCompensation();
  }

  if (!batPresent()) {                     // no reading: timers restart once one appears
    batBelowWarn = batBelowCut = false;
    return;
  }
  uint16_t mv = batteryMv();

  if (batState != BAT_CRIT && batCutMv &&
      held(mv < batCutMv, batBelowCut, batBelowCutSince, now)) {
    batState = BAT_CRIT;
    batCutoff();
    batEvent(F("CRIT"), mv);
    return;
  }
  if (batState == BAT_OK && held(mv < batWarnMv, batBelowWarn, batBelowWarnSince, now)) {
    batState = BAT_LOW;
    batEvent(F("LOW"), mv);
  }
}

// Forget the latched state; it is re-evaluated from scratch (with the trip delay)
static void batClear() {
  batState = BAT_OK;
  batBelowWarn = batBelowCut = false;
}

// ---------------------------------------------------------------------------
// Protocol
// ---------------------------------------------------------------------------

static const uint8_t LINE_MAX = 40;

static void reply(const __FlashStringHelper *s) { Serial.println(s); }

// Parse one signed integer, advancing p. Returns false if no number is present.
static bool parseLong(char *&p, long &out) {
  while (*p == ' ' || *p == '\t') p++;
  char *end;
  out = strtol(p, &end, 10);
  if (end == p) return false;
  p = end;
  return true;
}

// True if only whitespace remains
static bool atEnd(char *p) {
  while (*p == ' ' || *p == '\t') p++;
  return *p == '\0';
}

// Match a keyword (followed by space or end), advancing p on success
static bool parseWord(char *&p, const char *word) {
  while (*p == ' ' || *p == '\t') p++;
  size_t n = strlen(word);
  if (strncmp(p, word, n) != 0) return false;
  if (p[n] != '\0' && p[n] != ' ' && p[n] != '\t') return false;
  p += n;
  return true;
}

static void handleBattery(char *p) {
  if (atEnd(p)) {                        // B -> BAT <filtered_mV> <last_block_mV> <state>
    if (!batValid) { reply(F("ERR NODATA")); return; }
    Serial.print(F("BAT "));
    Serial.print(batteryMv()); Serial.print(' ');
    Serial.print(batLastBlockMv); Serial.print(' ');
    Serial.println(batState);
    return;
  }

  long mv, mv2;
  if (parseWord(p, "LIM")) {             // B LIM [<warn_mV> <cut_mV>] : protection thresholds
    if (atEnd(p)) {
      Serial.print(F("BLIM "));
      Serial.print(batWarnMv); Serial.print(' ');
      Serial.println(batCutMv);
      return;
    }
    if (!parseLong(p, mv) || !parseLong(p, mv2) || !atEnd(p)) { reply(F("ERR ARGS")); return; }
    // cut = 0 disables the cutoff; otherwise both 9000..15000 with warn > cut
    if (mv < 9000 || mv > 15000 || (mv2 != 0 && (mv2 < 9000 || mv2 >= mv))) {
      reply(F("ERR RANGE"));
      return;
    }
    batWarnMv = (uint16_t)mv;
    batCutMv  = (uint16_t)mv2;
    batBelowWarn = batBelowCut = false;  // restart trip timers against the new levels
    reply(F("OK"));
    return;
  }

  if (parseWord(p, "CLR")) {             // B CLR : clear latched LOW/CRIT
    if (!atEnd(p)) { reply(F("ERR ARGS")); return; }
    batClear();
    reply(F("OK"));
    return;
  }

  if (parseWord(p, "CMP")) {             // B CMP [<ref_mV>] : duty compensation, 0 = off
    if (atEnd(p)) {
      uint16_t q8;
      ATOMIC_BLOCK(ATOMIC_RESTORESTATE) { q8 = compQ8; }
      Serial.print(F("BCMP "));
      Serial.print(batCompRef); Serial.print(' ');
      Serial.println((uint16_t)(((uint32_t)q8 * 1000UL + 128) >> 8));  // factor, permille
      return;
    }
    if (!parseLong(p, mv) || !atEnd(p)) { reply(F("ERR ARGS")); return; }
    if (mv != 0 && (mv < 9000 || mv > 15000)) { reply(F("ERR RANGE")); return; }
    batCompRef = (uint16_t)mv;
    updateCompensation();
    reply(F("OK"));
    return;
  }

  if (parseWord(p, "CAL")) {             // B CAL <actual_mV> : calibrate against a multimeter
    if (!parseLong(p, mv) || !atEnd(p)) { reply(F("ERR ARGS")); return; }
    if (mv < 5000 || mv > 20000) { reply(F("ERR RANGE")); return; }
    if (!batValid) { reply(F("ERR NODATA")); return; }
    uint16_t measured = batteryMv();
    if (measured < 1000) { reply(F("ERR NODATA")); return; }   // divider not connected
    uint32_t newScale = (uint32_t)batScale * (uint32_t)mv / measured;
    if (newScale <= BAT_SCALE_NOMINAL * 3UL / 4 || newScale >= BAT_SCALE_NOMINAL * 5UL / 4) {
      reply(F("ERR RANGE"));             // >25 % off nominal: wiring/divider problem, not calibration
      return;
    }
    batScale = (uint16_t)newScale;
    batFiltQ4 = (int32_t)mv << 4;         // re-seed filter in the new scale
    saveBatCal();
    reply(F("OK"));
    return;
  }

  if (parseWord(p, "RST")) {             // B RST : back to nominal (computed from R1/R2/Vref)
    if (!atEnd(p)) { reply(F("ERR ARGS")); return; }
    batScale = BAT_SCALE_NOMINAL;
    batValid = false;
    saveBatCal();
    reply(F("OK"));
    return;
  }

  if (parseWord(p, "SCL")) {             // B SCL : current scale (Q16), for diagnostics
    if (!atEnd(p)) { reply(F("ERR ARGS")); return; }
    Serial.print(F("BSCL "));
    Serial.print(batScale); Serial.print(' ');
    Serial.println(BAT_SCALE_NOMINAL);
    return;
  }

  reply(F("ERR ARGS"));
}

static void touchHost() {
  ATOMIC_BLOCK(ATOMIC_RESTORESTATE) { lastCmdTick = tickCount; }
}


static void sendStatus() {
  int16_t tl, tr; int32_t cl, cr; bool fs;
  ATOMIC_BLOCK(ATOMIC_RESTORESTATE) {
    tl = motL.target; tr = motR.target;
    cl = motL.cur_q8; cr = motR.cur_q8;
    fs = failsafe;
  }
  Serial.print(F("ST "));
  Serial.print(tl); Serial.print(' ');
  Serial.print(tr); Serial.print(' ');
  Serial.print((int16_t)(cl / 256)); Serial.print(' ');
  Serial.print((int16_t)(cr / 256)); Serial.print(' ');
  Serial.print(fs ? 1 : 0); Serial.print(' ');
  Serial.println(batState);
}

static void sendConfig() {
  Serial.print(F("CFG "));
  Serial.print(cfgAccel);   Serial.print(' ');
  Serial.print(cfgDecel);   Serial.print(' ');
  Serial.print(minDuty);    Serial.print(' ');
  Serial.print(maxDuty);    Serial.print(' ');
  Serial.println(cfgTimeout);
}

static void handleLine(char *line) {
  char cmd = line[0];
  char *p = line + 1;
  long a, b;

  switch (cmd) {
    case 'M': {  // M <left> <right> : ramped target speeds, -1000..1000
      if (!parseLong(p, a) || !parseLong(p, b) || !atEnd(p)) { reply(F("ERR ARGS")); return; }
      if (a < -SPEED_MAX || a > SPEED_MAX || b < -SPEED_MAX || b > SPEED_MAX) { reply(F("ERR RANGE")); return; }
      touchHost();
      if (batState == BAT_CRIT && (a != 0 || b != 0)) { reply(F("ERR LOWBAT")); return; }
      ATOMIC_BLOCK(ATOMIC_RESTORESTATE) {
        motL.target = (int16_t)a;
        motR.target = (int16_t)b;
        failsafe = false;
      }
      reply(F("OK"));
      return;
    }

    case 'S':  // smooth stop
      if (!atEnd(p)) { reply(F("ERR ARGS")); return; }
      ATOMIC_BLOCK(ATOMIC_RESTORESTATE) { motL.target = 0; motR.target = 0; }
      touchHost();
      reply(F("OK"));
      return;

    case 'X':  // emergency stop: zero speed immediately, both motors braked
      if (!atEnd(p)) { reply(F("ERR ARGS")); return; }
      ATOMIC_BLOCK(ATOMIC_RESTORESTATE) {
        motL.target = 0; motR.target = 0;
        motL.cur_q8 = 0; motR.cur_q8 = 0;
        applyOutputs();
      }
      touchHost();
      reply(F("OK"));
      return;

    case 'A': {  // A <accel> <decel> : permille per second, 1..20000
      if (!parseLong(p, a) || !parseLong(p, b) || !atEnd(p)) { reply(F("ERR ARGS")); return; }
      if (a < 1 || a > 20000 || b < 1 || b > 20000) { reply(F("ERR RANGE")); return; }
      cfgAccel = (uint16_t)a; cfgDecel = (uint16_t)b;
      int32_t sa = rateToStepQ8(cfgAccel), sd = rateToStepQ8(cfgDecel);
      ATOMIC_BLOCK(ATOMIC_RESTORESTATE) { accelStepQ8 = sa; decelStepQ8 = sd; }
      touchHost();
      reply(F("OK"));
      return;
    }

    case 'D': {  // D <min> <max> : duty limits 0..255, min < max
      if (!parseLong(p, a) || !parseLong(p, b) || !atEnd(p)) { reply(F("ERR ARGS")); return; }
      if (a < 0 || b > 255 || a >= b) { reply(F("ERR RANGE")); return; }
      ATOMIC_BLOCK(ATOMIC_RESTORESTATE) { minDuty = (uint8_t)a; maxDuty = (uint8_t)b; }
      touchHost();
      reply(F("OK"));
      return;
    }

    case 'T': {  // T <ms> : failsafe timeout, 0 = off, else 50..30000
      if (!parseLong(p, a) || !atEnd(p)) { reply(F("ERR ARGS")); return; }
      if (a != 0 && (a < 50 || a > 30000)) { reply(F("ERR RANGE")); return; }
      cfgTimeout = (uint16_t)a;
      uint16_t t = msToTicks(cfgTimeout);
      ATOMIC_BLOCK(ATOMIC_RESTORESTATE) { timeoutTicks = t; lastCmdTick = tickCount; }
      reply(F("OK"));
      return;
    }

    case 'Q':  // status
      if (!atEnd(p)) { reply(F("ERR ARGS")); return; }
      touchHost();
      sendStatus();
      return;

    case 'C':  // config
      if (!atEnd(p)) { reply(F("ERR ARGS")); return; }
      touchHost();
      sendConfig();
      return;

    case 'P':  // ping / keepalive
      if (!atEnd(p)) { reply(F("ERR ARGS")); return; }
      touchHost();
      reply(F("PONG"));
      return;

    case 'B':  // battery: B | B CAL <mV> | B RST | B SCL | B LIM [..] | B CLR | B CMP [..]
      touchHost();
      handleBattery(p);
      return;

    case 'V':
      if (!atEnd(p)) { reply(F("ERR ARGS")); return; }
      touchHost();
      Serial.println(F("VER tank_fw " FW_VERSION));
      return;

    default:
      reply(F("ERR CMD"));
      return;
  }
}

static void pollSerial() {
  static char buf[LINE_MAX];
  static uint8_t len = 0;
  static bool overflow = false;

  while (Serial.available()) {
    char c = (char)Serial.read();
    if (c == '\r') continue;
    if (c == '\n') {
      if (overflow)      reply(F("ERR LEN"));
      else if (len > 0) { buf[len] = '\0'; handleLine(buf); }
      len = 0;
      overflow = false;
      continue;
    }
    if (len < LINE_MAX - 1) buf[len++] = c;
    else overflow = true;
  }
}

// ---------------------------------------------------------------------------

void setup() {
  // Drivers disabled while timers are being configured
  pinMode(PIN_EN_LEFT, OUTPUT);
  pinMode(PIN_EN_RIGHT, OUTPUT);
  digitalWrite(PIN_EN_LEFT, LOW);
  digitalWrite(PIN_EN_RIGHT, LOW);

  accelStepQ8  = rateToStepQ8(DEFAULT_ACCEL);
  decelStepQ8  = rateToStepQ8(DEFAULT_DECEL);
  timeoutTicks = msToTicks(DEFAULT_TIMEOUT_MS);

  setupPwmTimers();
  setupControlTick();
  loadBatCal();
  setupAdc();

  // Enable both half-bridges; with 0% duty both low-sides are on -> motors braked
  digitalWrite(PIN_EN_LEFT, HIGH);
  digitalWrite(PIN_EN_RIGHT, HIGH);

  Serial.begin(SERIAL_BAUD);
  touchHost();
  Serial.println(F("EV BOOT tank_fw " FW_VERSION));
}

void loop() {
  pollSerial();
  pollBattery();
  pollBatteryState();

  // Report failsafe transitions (the ISR only sets the flag)
  static bool fsReported = false;
  bool fs;
  ATOMIC_BLOCK(ATOMIC_RESTORESTATE) { fs = failsafe; }
  if (fs && !fsReported) Serial.println(F("EV FAILSAFE"));
  fsReported = fs;
}

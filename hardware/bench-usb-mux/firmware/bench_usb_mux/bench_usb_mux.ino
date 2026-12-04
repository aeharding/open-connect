// Open Connect Bench USB 2.0 Matrix & Isolated 12V ACC Controller (Rev 2.0)
// Target: TZT Arduino Nano 3.0 (ATmega328P, CH340 USB, 16MHz, 5V)
//
// Flashing note: Remove jumper J7 (RUN/FLASH) to allow avrdude DTR auto-reset.
// Reinstall J7 during normal operation so opening /dev/cu.usbserial-* never resets the Nano!

#include <Arduino.h>
#include "mux_core.h"

using namespace bench_mux;

static MuxController g_mux;
static char g_line_buf[MAX_CMD_LINE_LEN + 1];
static size_t g_line_len = 0;
static bool g_line_overflow = false;
static char g_reply_buf[256];

static bool g_hw_initialized = false;
static bool g_hw_sel0 = false;
static bool g_hw_sel1 = false;
static bool g_hw_host_sel = false;

static void write_hardware_outputs(const GpioOutputs& o) {
  const bool addr_changing =
      (!g_hw_initialized) || (o.usb_sel0 != g_hw_sel0) || (o.usb_sel1 != g_hw_sel1) ||
      (o.host_sel != g_hw_host_sel);

  // Always blank data muxes (U4/U5) and decoder enable (U2) BEFORE mutating address bits
  // SEL0/SEL1 or HOST_SEL, eliminating any transient CD74HC238 / CH442E / SN74CB3Q3253 glitch!
  if (o.mux_oe_n || addr_changing) {
    digitalWrite(PIN_MUX_OE_N, HIGH);
  }
  if (!o.usb_en || addr_changing) {
    digitalWrite(PIN_USB_EN, LOW);
  }
  if (addr_changing) {
    digitalWrite(PIN_USB_SEL0, o.usb_sel0 ? HIGH : LOW);
    digitalWrite(PIN_USB_SEL1, o.usb_sel1 ? HIGH : LOW);
    digitalWrite(PIN_HOST_SEL, o.host_sel ? HIGH : LOW);
    g_hw_sel0 = o.usb_sel0;
    g_hw_sel1 = o.usb_sel1;
    g_hw_host_sel = o.host_sel;
    g_hw_initialized = true;
    delayMicroseconds(20);  // Settling time for CD74HC238, CH442E & SN74CB3Q3253 address inputs
  }
  digitalWrite(PIN_KAC_BLEED, o.kac_bleed ? HIGH : LOW);
  digitalWrite(PIN_ACC_CTL, o.acc_ctl ? HIGH : LOW);
  if (o.usb_en) {
    digitalWrite(PIN_USB_EN, HIGH);
  }
  if (!o.mux_oe_n) {
    digitalWrite(PIN_MUX_OE_N, LOW);
  }
  digitalWrite(PIN_LED_KAC, o.led_kac ? HIGH : LOW);
  digitalWrite(PIN_LED_STAT, o.led_stat ? HIGH : LOW);
}

void setup() {
  // Pre-load fail-safe output latches BEFORE switching pinMode to OUTPUT (zero power-on glitches!)
  digitalWrite(PIN_MUX_OE_N, HIGH);
  digitalWrite(PIN_USB_EN, LOW);
  digitalWrite(PIN_USB_SEL0, LOW);
  digitalWrite(PIN_USB_SEL1, LOW);
  digitalWrite(PIN_HOST_SEL, LOW);
  digitalWrite(PIN_KAC_BLEED, LOW);
  digitalWrite(PIN_ACC_CTL, LOW);
  digitalWrite(PIN_LED_KAC, HIGH);
  digitalWrite(PIN_LED_STAT, LOW);

  pinMode(PIN_MUX_OE_N, OUTPUT);
  pinMode(PIN_USB_EN, OUTPUT);
  pinMode(PIN_USB_SEL0, OUTPUT);
  pinMode(PIN_USB_SEL1, OUTPUT);
  pinMode(PIN_HOST_SEL, OUTPUT);
  pinMode(PIN_KAC_BLEED, OUTPUT);
  pinMode(PIN_ACC_CTL, OUTPUT);
  pinMode(PIN_LED_KAC, OUTPUT);
  pinMode(PIN_LED_STAT, OUTPUT);

  pinMode(PIN_BTN_USB, INPUT_PULLUP);
  pinMode(PIN_BTN_ACC, INPUT_PULLUP);
  pinMode(PIN_BTN_HOST, INPUT_PULLUP);

  g_mux.reset(millis());
  write_hardware_outputs(g_mux.outputs());

  Serial.begin(115200);
}

void loop() {
  uint32_t now = millis();

  while (Serial.available() > 0) {
    int ch = Serial.read();
    if (ch < 0) break;
    if (ch == '\n' || ch == '\r') {
      if (g_line_overflow) {
        Serial.println(F("{\"ok\":false,\"error\":\"line_too_long\"}"));
        g_line_overflow = false;
        g_line_len = 0;
      } else if (g_line_len > 0) {
        g_line_buf[g_line_len] = '\0';
        g_mux.handle_command(g_line_buf, now, g_reply_buf, sizeof(g_reply_buf));
        write_hardware_outputs(g_mux.outputs());
        Serial.println(g_reply_buf);
        g_line_len = 0;
      }
    } else if (g_line_len < MAX_CMD_LINE_LEN) {
      g_line_buf[g_line_len++] = (char)ch;
    } else {
      g_line_overflow = true;
    }
  }

  bool btn_usb = (digitalRead(PIN_BTN_USB) == HIGH);
  bool btn_acc = (digitalRead(PIN_BTN_ACC) == HIGH);
  bool btn_host = (digitalRead(PIN_BTN_HOST) == HIGH);
  g_mux.tick(now, btn_usb, btn_acc, btn_host);
  write_hardware_outputs(g_mux.outputs());
}

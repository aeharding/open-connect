#pragma once
// Open Connect Bench USB 2.0 Matrix & Isolated 12V ACC Controller
// Pure C++11/17 state machine & serial protocol core (shared between Arduino Nano AVR & host tests)

#include <stdint.h>
#include <stdio.h>
#include <string.h>

namespace bench_mux {

// Exact pin mapping matching hardware/bench-usb-mux/bench-usb-mux.kicad_sch (Rev 1.0)
static constexpr uint8_t PIN_USB_SEL0 = 2;   // D2 -> U2.1 (A0), U5.1, U6.1 (10k PD)
static constexpr uint8_t PIN_USB_SEL1 = 3;   // D3 -> U2.2 (A1), U4.1       (10k PD)
static constexpr uint8_t PIN_USB_EN   = 4;   // D4 -> U2.6 (E3)             (10k PD)
static constexpr uint8_t PIN_MUX_OE_N = 5;   // D5 -> U4/5/6.9 (~EN)        (10k PU)
static constexpr uint8_t PIN_KAC_BLEED = 6;  // D6 -> U3.5 (I5 -> K4)       (10k PD)
static constexpr uint8_t PIN_ACC_CTL  = 7;   // D7 -> U3.4 (I4 -> K5)       (10k PD)
static constexpr uint8_t PIN_BTN_USB  = 8;   // D8 -> SW1 (active-LOW, INPUT_PULLUP + 100nF)
static constexpr uint8_t PIN_BTN_ACC  = 9;   // D9 -> SW2 (active-LOW, INPUT_PULLUP + 100nF)
static constexpr uint8_t PIN_LED_KAC  = 10;  // D10 -> D8 (Yellow/Amber KAC enabled LED)
static constexpr uint8_t PIN_LED_STAT = 11;  // D11 -> D9 (Green heartbeat / serial activity LED)

// Break-before-make timing constants (verified by ngspice vbus_bleed.cir & power_inrush.cir)
static constexpr uint32_t DATA_DISCONNECT_MS = 20;   // Hi-Z D+/D- before opening VBUS relay
static constexpr uint32_t VBUS_BLEED_MS      = 250;  // 100R bleed to 0.000V (<0.5V in 23ms)
static constexpr uint32_t VBUS_SETTLE_MS     = 25;   // Relay bounce + VBUS rise before D+/D- connect
static constexpr uint32_t BTN_DEBOUNCE_MS    = 35;   // Software debounce on top of 100nF HW cap
static constexpr size_t   MAX_CMD_LINE_LEN   = 95;   // Matches bench_usb_mux.ino g_line_buf[96]

enum class UsbChannel : uint8_t {
  OFF  = 0,  // SEL=00 (all relays OFF, CH442E Hi-Z)
  DEV0 = 1,  // SEL=01 (iPhone SE)
  DEV1 = 2,  // SEL=10 (Pixel 7a)
  DEV2 = 3,  // SEL=11 (USB Flash Drive)
};

enum class UsbPhase : uint8_t {
  IDLE = 0,
  DISCONNECT_DATA,  // MUX_OE_N=1 for DATA_DISCONNECT_MS before opening VBUS relay
  BLEED_VBUS,       // USB_EN=0, KAC_BLEED=1 for VBUS_BLEED_MS (true 0.0V unplug)
  SETTLE_VBUS,      // USB_SEL=target, USB_EN=1, KAC_BLEED=1 held until relay settles on CMU_5V
};

enum class ControlSource : uint8_t {
  BOOT        = 0,
  HOST_SERIAL = 1,
  BUTTON      = 2,
};

struct GpioOutputs {
  bool usb_sel0;
  bool usb_sel1;
  bool usb_en;
  bool mux_oe_n;   // active-LOW (true = Hi-Z / disconnected)
  bool kac_bleed;  // true = K4 energized -> KAC_BUS bled through 100R to 0.0V
  bool acc_ctl;    // true = K5 energized -> 12V ACC ON
  bool led_kac;
  bool led_stat;
};

struct DebouncedButton {
  bool raw_last = true;       // pull-up idle HIGH
  bool stable = true;         // debounced state (true=released, false=pressed)
  uint32_t changed_ms = 0;

  // Returns true exactly once on a debounced HIGH -> LOW press edge
  bool update(bool raw_level, uint32_t now_ms) {
    if (raw_level != raw_last) {
      raw_last = raw_level;
      changed_ms = now_ms;
    }
    if ((uint32_t)(now_ms - changed_ms) >= BTN_DEBOUNCE_MS && stable != raw_last) {
      stable = raw_last;
      if (!stable) {
        return true;  // press edge!
      }
    }
    return false;
  }
};

class MuxController {
 public:
  MuxController() { reset(0); }

  void reset(uint32_t now_ms) {
    current_usb_ = UsbChannel::OFF;
    target_usb_ = UsbChannel::OFF;
    usb_phase_ = UsbPhase::IDLE;
    phase_start_ms_ = now_ms;
    kac_enabled_ = true;  // Keep-Alive Charge ON by default for idle phones
    acc_on_ = false;      // 12V ACC fail-safe OFF
    acc_cycle_active_ = false;
    acc_cycle_start_ms_ = now_ms;
    acc_cycle_dur_ms_ = 0;
    source_ = ControlSource::BOOT;
    last_activity_ms_ = now_ms;
    apply_outputs(now_ms);
  }

  // Request a strictly break-before-make USB channel transition with guaranteed 250ms 0.0V bleed.
  // Safe to invoke at ANY phase (IDLE, DISCONNECT_DATA, BLEED_VBUS, or SETTLE_VBUS):
  // - Never aborts an active BLEED_VBUS
  // - Never hot-switches relays from SETTLE_VBUS while USB_EN=1
  // - Bleeds idle phones from KAC_5V -> 0.0V before attaching to CMU_5V when kac_enabled_ is true
  void set_usb(UsbChannel ch, ControlSource src, uint32_t now_ms, bool force_unplug = false) {
    source_ = src;
    last_activity_ms_ = now_ms;

    if (!force_unplug && usb_phase_ == UsbPhase::IDLE && current_usb_ == ch) {
      apply_outputs(now_ms);
      return;
    }

    if (usb_phase_ == UsbPhase::DISCONNECT_DATA) {
      // Already dropping D+/D- before BLEED_VBUS; just update final destination.
      target_usb_ = ch;
      apply_outputs(now_ms);
      return;
    }

    if (usb_phase_ == UsbPhase::BLEED_VBUS) {
      // Never abort an in-progress 250ms 0.0V bleed; just update target (restart timer if force_unplug).
      target_usb_ = ch;
      if (force_unplug) {
        phase_start_ms_ = now_ms;
      }
      apply_outputs(now_ms);
      return;
    }

    if (usb_phase_ == UsbPhase::SETTLE_VBUS) {
      // A VBUS relay (target_usb_) is ALREADY energized (USB_EN=1, MUX_OE_N=1)!
      // If requested target is unchanged and not force_unplug, let settle finish.
      if (!force_unplug && target_usb_ == ch) {
        apply_outputs(now_ms);
        return;
      }
      // Otherwise MUST release relay (USB_EN=0) and run full 250ms BLEED_VBUS first
      // so two relays can NEVER overlap on CMU_5V!
      current_usb_ = UsbChannel::OFF;
      target_usb_ = ch;
      usb_phase_ = UsbPhase::BLEED_VBUS;
      phase_start_ms_ = now_ms;
      apply_outputs(now_ms);
      return;
    }

    // usb_phase_ == UsbPhase::IDLE
    target_usb_ = ch;
    if (current_usb_ != UsbChannel::OFF) {
      // Active device -> drop D+/D- first (20ms), then open VBUS + bleed 0.0V (250ms)
      usb_phase_ = UsbPhase::DISCONNECT_DATA;
      phase_start_ms_ = now_ms;
    } else if (force_unplug || (target_usb_ != UsbChannel::OFF && kac_enabled_)) {
      // Idle device sitting on KAC_5V (or forced unplug): bleed KAC_BUS to 0.0V (250ms)
      // so the phone sees a real physical cable unplug before attaching to CMU_5V!
      usb_phase_ = UsbPhase::BLEED_VBUS;
      phase_start_ms_ = now_ms;
    } else if (target_usb_ != UsbChannel::OFF) {
      // Already at 0.0V (kac_enabled_ == false): energize VBUS first, then D+/D- after settle
      usb_phase_ = UsbPhase::SETTLE_VBUS;
      phase_start_ms_ = now_ms;
    } else {
      usb_phase_ = UsbPhase::IDLE;
    }
    apply_outputs(now_ms);
  }

  void set_kac(bool enabled, ControlSource src, uint32_t now_ms) {
    kac_enabled_ = enabled;
    source_ = src;
    last_activity_ms_ = now_ms;
    apply_outputs(now_ms);
  }

  void set_acc(bool on, ControlSource src, uint32_t now_ms) {
    acc_on_ = on;
    acc_cycle_active_ = false;
    source_ = src;
    last_activity_ms_ = now_ms;
    apply_outputs(now_ms);
  }

  void cycle_acc(uint32_t off_ms, ControlSource src, uint32_t now_ms) {
    if (off_ms < 200) off_ms = 200;
    if (off_ms > 300000UL) off_ms = 300000UL;
    acc_on_ = false;
    acc_cycle_active_ = true;
    acc_cycle_start_ms_ = now_ms;
    acc_cycle_dur_ms_ = off_ms;
    source_ = src;
    last_activity_ms_ = now_ms;
    apply_outputs(now_ms);
  }

  void tick(uint32_t now_ms, bool btn_usb_raw, bool btn_acc_raw) {
    // 1. Manual override pushbuttons (yield seamlessly to serial commands and vice versa)
    if (btn_usb_.update(btn_usb_raw, now_ms)) {
      uint8_t next = (static_cast<uint8_t>(target_usb_) + 1) % 4;
      set_usb(static_cast<UsbChannel>(next), ControlSource::BUTTON, now_ms, false);
    }
    if (btn_acc_.update(btn_acc_raw, now_ms)) {
      set_acc(!acc_on_, ControlSource::BUTTON, now_ms);
    }

    // 2. Non-blocking break-before-make USB sequence
    uint32_t elapsed = (uint32_t)(now_ms - phase_start_ms_);
    switch (usb_phase_) {
      case UsbPhase::IDLE:
        break;
      case UsbPhase::DISCONNECT_DATA:
        if (elapsed >= DATA_DISCONNECT_MS) {
          current_usb_ = UsbChannel::OFF;
          usb_phase_ = UsbPhase::BLEED_VBUS;
          phase_start_ms_ = now_ms;
        }
        break;
      case UsbPhase::BLEED_VBUS:
        if (elapsed >= VBUS_BLEED_MS) {
          if (target_usb_ != UsbChannel::OFF) {
            usb_phase_ = UsbPhase::SETTLE_VBUS;
            phase_start_ms_ = now_ms;
          } else {
            usb_phase_ = UsbPhase::IDLE;
          }
        }
        break;
      case UsbPhase::SETTLE_VBUS:
        if (elapsed >= VBUS_SETTLE_MS) {
          current_usb_ = target_usb_;
          usb_phase_ = UsbPhase::IDLE;
        }
        break;
    }

    // 3. Non-blocking ACC power-cycle timer
    if (acc_cycle_active_ && (uint32_t)(now_ms - acc_cycle_start_ms_) >= acc_cycle_dur_ms_) {
      acc_cycle_active_ = false;
      acc_on_ = true;
    }

    apply_outputs(now_ms);
  }

  // Parse a single newline-stripped ASCII command and write a single-line JSON reply into `out`.
  void handle_command(const char* line, uint32_t now_ms, char* out, size_t out_cap) {
    char cmd[MAX_CMD_LINE_LEN + 1];
    size_t len = 0;
    while (*line == ' ' || *line == '\t' || *line == '\r' || *line == '\n') ++line;
    while (*line) {
      char c = *line++;
      if (c == '\r' || c == '\n') break;
      if (len >= MAX_CMD_LINE_LEN) {
        snprintf(out, out_cap, "{\"ok\":false,\"error\":\"line_too_long\"}");
        return;
      }
      if (c >= 'a' && c <= 'z') c = (char)(c - 'a' + 'A');
      cmd[len++] = c;
    }
    while (len > 0 && (cmd[len - 1] == ' ' || cmd[len - 1] == '\t')) --len;
    cmd[len] = '\0';

    if (len == 0) {
      snprintf(out, out_cap, "{\"ok\":false,\"error\":\"empty\"}");
      return;
    }
    if (strcmp(cmd, "PING") == 0) {
      snprintf(out, out_cap, "{\"ok\":true,\"pong\":true,\"proto\":1,\"fw\":\"bench-usb-mux-1.0\"}");
      return;
    }
    if (strcmp(cmd, "STATUS") == 0) {
      format_status(now_ms, out, out_cap, true, nullptr);
      return;
    }
    if (strcmp(cmd, "RESET") == 0) {
      reset(now_ms);
      format_status(now_ms, out, out_cap, true, nullptr);
      return;
    }
    if (strcmp(cmd, "USB OFF") == 0) {
      set_usb(UsbChannel::OFF, ControlSource::HOST_SERIAL, now_ms, false);
      format_status(now_ms, out, out_cap, true, nullptr);
      return;
    }
    if (strcmp(cmd, "USB UNPLUG") == 0) {
      set_usb(UsbChannel::OFF, ControlSource::HOST_SERIAL, now_ms, true);
      format_status(now_ms, out, out_cap, true, nullptr);
      return;
    }
    if (strcmp(cmd, "USB 0") == 0 || strcmp(cmd, "USB DEV0") == 0) {
      set_usb(UsbChannel::DEV0, ControlSource::HOST_SERIAL, now_ms, false);
      format_status(now_ms, out, out_cap, true, nullptr);
      return;
    }
    if (strcmp(cmd, "USB 1") == 0 || strcmp(cmd, "USB DEV1") == 0) {
      set_usb(UsbChannel::DEV1, ControlSource::HOST_SERIAL, now_ms, false);
      format_status(now_ms, out, out_cap, true, nullptr);
      return;
    }
    if (strcmp(cmd, "USB 2") == 0 || strcmp(cmd, "USB DEV2") == 0) {
      set_usb(UsbChannel::DEV2, ControlSource::HOST_SERIAL, now_ms, false);
      format_status(now_ms, out, out_cap, true, nullptr);
      return;
    }
    if (strcmp(cmd, "KAC ON") == 0) {
      set_kac(true, ControlSource::HOST_SERIAL, now_ms);
      format_status(now_ms, out, out_cap, true, nullptr);
      return;
    }
    if (strcmp(cmd, "KAC OFF") == 0) {
      set_kac(false, ControlSource::HOST_SERIAL, now_ms);
      format_status(now_ms, out, out_cap, true, nullptr);
      return;
    }
    if (strcmp(cmd, "ACC ON") == 0) {
      set_acc(true, ControlSource::HOST_SERIAL, now_ms);
      format_status(now_ms, out, out_cap, true, nullptr);
      return;
    }
    if (strcmp(cmd, "ACC OFF") == 0) {
      set_acc(false, ControlSource::HOST_SERIAL, now_ms);
      format_status(now_ms, out, out_cap, true, nullptr);
      return;
    }
    if (strncmp(cmd, "ACC CYCLE", 9) == 0 && (cmd[9] == '\0' || cmd[9] == ' ')) {
      uint32_t off_sec = 5;
      if (cmd[9] == ' ') {
        const char* p = cmd + 10;
        while (*p == ' ') ++p;
        if (*p == '\0') {
          format_status(now_ms, out, out_cap, false, "invalid_cycle_seconds");
          return;
        }
        uint32_t val = 0;
        while (*p >= '0' && *p <= '9') {
          val = val * 10 + (uint32_t)(*p - '0');
          if (val > 300) break;
          ++p;
        }
        if (*p != '\0' || val < 1 || val > 300) {
          format_status(now_ms, out, out_cap, false, "invalid_cycle_seconds");
          return;
        }
        off_sec = val;
      }
      cycle_acc(off_sec * 1000UL, ControlSource::HOST_SERIAL, now_ms);
      format_status(now_ms, out, out_cap, true, nullptr);
      return;
    }

    format_status(now_ms, out, out_cap, false, "unknown_command");
  }

  const GpioOutputs& outputs() const { return out_; }
  UsbChannel usb_current() const { return current_usb_; }
  UsbChannel usb_target() const { return target_usb_; }
  UsbPhase usb_phase() const { return usb_phase_; }
  bool usb_busy() const { return usb_phase_ != UsbPhase::IDLE; }
  bool kac_enabled() const { return kac_enabled_; }
  bool acc_on() const { return acc_on_; }
  bool acc_cycling() const { return acc_cycle_active_; }
  ControlSource source() const { return source_; }

  static const char* usb_name(UsbChannel ch) {
    switch (ch) {
      case UsbChannel::OFF:  return "off";
      case UsbChannel::DEV0: return "dev0";
      case UsbChannel::DEV1: return "dev1";
      case UsbChannel::DEV2: return "dev2";
    }
    return "off";
  }

  static const char* source_name(ControlSource src) {
    switch (src) {
      case ControlSource::BOOT:        return "boot";
      case ControlSource::HOST_SERIAL: return "serial";
      case ControlSource::BUTTON:      return "button";
    }
    return "boot";
  }

  void format_status(uint32_t now_ms, char* out, size_t out_cap, bool ok, const char* err) const {
    if (err) {
      snprintf(out, out_cap, "{\"ok\":false,\"error\":\"%s\"}", err);
      return;
    }
    snprintf(
        out,
        out_cap,
        "{\"ok\":%s,\"proto\":1,\"usb\":\"%s\",\"usb_target\":\"%s\",\"usb_busy\":%s,"
        "\"kac\":%s,\"bleeding\":%s,\"acc\":%s,\"acc_cycling\":%s,\"source\":\"%s\",\"uptime_ms\":%lu}",
        ok ? "true" : "false",
        usb_name(current_usb_),
        usb_name(target_usb_),
        usb_busy() ? "true" : "false",
        kac_enabled_ ? "true" : "false",
        out_.kac_bleed ? "true" : "false",
        acc_on_ ? "true" : "false",
        acc_cycle_active_ ? "true" : "false",
        source_name(source_),
        (unsigned long)now_ms);
  }

 private:
  void apply_outputs(uint32_t now_ms) {
    // Hardware-safe output mapping:
    // - DISCONNECT_DATA: keep previous VBUS relay on briefly while MUX_OE_N=1 (D+/D- Hi-Z)
    // - BLEED_VBUS: USB_EN=0, MUX_OE_N=1, KAC_BLEED=1 (forces KAC_BUS -> 100R -> 0.0V!)
    // - SETTLE_VBUS: SEL=target, USB_EN=1, MUX_OE_N=1, AND KAC_BLEED=1 held until K_target
    //                has settled on CMU_5V so K4 never glitches KAC_5V onto the target device!
    // - IDLE: SEL=current, USB_EN=(current!=OFF), MUX_OE_N=(current==OFF), KAC_BLEED=!kac_enabled_
    UsbChannel sel_ch = UsbChannel::OFF;
    bool usb_en = false;
    bool mux_oe_n = true;
    bool bleed = !kac_enabled_;

    switch (usb_phase_) {
      case UsbPhase::IDLE:
        sel_ch = current_usb_;
        usb_en = (current_usb_ != UsbChannel::OFF);
        mux_oe_n = (current_usb_ == UsbChannel::OFF);
        break;
      case UsbPhase::DISCONNECT_DATA:
        sel_ch = current_usb_;
        usb_en = (current_usb_ != UsbChannel::OFF);
        mux_oe_n = true;  // Data disconnects FIRST
        break;
      case UsbPhase::BLEED_VBUS:
        sel_ch = UsbChannel::OFF;
        usb_en = false;   // VBUS relay released to KAC_BUS
        mux_oe_n = true;
        bleed = true;     // Force 100R bleed to 0.0V regardless of kac_enabled_!
        break;
      case UsbPhase::SETTLE_VBUS:
        sel_ch = target_usb_;
        usb_en = (target_usb_ != UsbChannel::OFF);  // VBUS connects FIRST
        mux_oe_n = true;                            // Data still Hi-Z until settled
        bleed = true;     // Hold K4 on bleed until K_target settles (zero K4-vs-K1..3 race!)
        break;
    }

    uint8_t bits = static_cast<uint8_t>(sel_ch);
    out_.usb_sel0 = (bits & 0x01) != 0;
    out_.usb_sel1 = (bits & 0x02) != 0;
    out_.usb_en = usb_en;
    out_.mux_oe_n = mux_oe_n;
    out_.kac_bleed = bleed;
    out_.acc_ctl = acc_on_;
    out_.led_kac = kac_enabled_ && !bleed;
    bool recent = (uint32_t)(now_ms - last_activity_ms_) < 150;
    out_.led_stat = recent || ((now_ms % 1000UL) < 80UL);
  }

  UsbChannel current_usb_ = UsbChannel::OFF;
  UsbChannel target_usb_ = UsbChannel::OFF;
  UsbPhase usb_phase_ = UsbPhase::IDLE;
  uint32_t phase_start_ms_ = 0;
  bool kac_enabled_ = true;
  bool acc_on_ = false;
  bool acc_cycle_active_ = false;
  uint32_t acc_cycle_start_ms_ = 0;
  uint32_t acc_cycle_dur_ms_ = 0;
  ControlSource source_ = ControlSource::BOOT;
  uint32_t last_activity_ms_ = 0;
  DebouncedButton btn_usb_{};
  DebouncedButton btn_acc_{};
  GpioOutputs out_{};
};

}  // namespace bench_mux

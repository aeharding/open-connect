#pragma once
// Open Connect Bench USB 2.0 Matrix & Isolated 12V ACC Controller (Rev 2.0)
// Pure C++11/17 state machine & serial protocol core (shared between Arduino Nano AVR & host tests)

#include <stdint.h>
#include <stdio.h>
#include <string.h>

namespace bench_mux {

// Exact pin mapping matching hardware/bench-usb-mux/bench-usb-mux.kicad_sch (Rev 2.0)
static constexpr uint8_t PIN_USB_SEL0  = 2;   // D2  -> U2.1 (A0), U5.14 (S0)       (10k PD R3)
static constexpr uint8_t PIN_USB_SEL1  = 3;   // D3  -> U2.2 (A1), U5.2  (S1)       (10k PD R4)
static constexpr uint8_t PIN_USB_EN    = 4;   // D4  -> U2.6 (E3)                   (10k PD R5)
static constexpr uint8_t PIN_MUX_OE_N  = 5;   // D5  -> U4.9 (~EN), U5.1/15 (~OE)   (10k PU R6)
static constexpr uint8_t PIN_KAC_BLEED = 6;   // D6  -> U3.5 (I5 -> K4)             (10k PD R7)
static constexpr uint8_t PIN_ACC_CTL   = 7;   // D7  -> U3.4 (I4 -> K5)             (10k PD R8)
static constexpr uint8_t PIN_BTN_USB   = 8;   // D8  -> SW1 (active-LOW, INPUT_PULLUP + 100nF C7)
static constexpr uint8_t PIN_BTN_ACC   = 9;   // D9  -> SW2 (active-LOW, INPUT_PULLUP + 100nF C8)
static constexpr uint8_t PIN_HOST_SEL  = 10;  // D10 -> U4.1 (IN), U3.6 (I6 -> K6)  (10k PD R17: 0=CMU, 1=MINI)
static constexpr uint8_t PIN_LED_KAC   = 11;  // D11 -> D8 (Green KAC enabled LED)
static constexpr uint8_t PIN_LED_STAT  = 12;  // D12 -> D9 (White heartbeat / serial activity LED)
static constexpr uint8_t PIN_BTN_HOST  = 14;  // A0  -> SW3 (active-LOW, INPUT_PULLUP + 100nF C11)

// Break-before-make timing constants (verified by ngspice vbus_bleed.cir & power_inrush.cir)
static constexpr uint32_t DATA_DISCONNECT_MS = 20;   // Hi-Z D+/D- before opening VBUS relay
static constexpr uint32_t VBUS_BLEED_MS      = 250;  // 100R bleed to 0.000V (<0.5V in 23ms)
static constexpr uint32_t VBUS_SETTLE_MS     = 25;   // Relay bounce + VBUS rise before D+/D- connect
static constexpr uint32_t BTN_DEBOUNCE_MS    = 35;   // Software debounce on top of 100nF HW cap
static constexpr size_t   MAX_CMD_LINE_LEN   = 95;   // Matches bench_usb_mux.ino g_line_buf[96]

enum class UsbHost : uint8_t {
  CMU  = 0,  // HOST_SEL=0 (power-on default): Mazda CMU Port 1 (J1)
  MINI = 1,  // HOST_SEL=1: Mac mini wired USB host (J9)
};

enum class UsbChannel : uint8_t {
  OFF  = 0,  // SEL=00 (all device relays OFF, U4/U5 Hi-Z)
  DEV0 = 1,  // SEL=01 (iPhone SE, J2)
  DEV1 = 2,  // SEL=10 (Pixel 7a, J3)
  DEV2 = 3,  // SEL=11 (USB Installer Flash Drive, J4)
};

enum class UsbPhase : uint8_t {
  IDLE = 0,
  DISCONNECT_DATA,  // MUX_OE_N=1 for DATA_DISCONNECT_MS before opening VBUS relay
  BLEED_VBUS,       // USB_EN=0, KAC_BLEED=1 for VBUS_BLEED_MS (true 0.0V unplug + dry K6 switch)
  SETTLE_VBUS,      // USB_SEL=target, USB_EN=1, KAC_BLEED=1 held until relay settles on ACTIVE_HOST_5V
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
  bool host_sel;   // false = CMU (J1), true = Mac mini (J9)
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
    current_host_ = UsbHost::CMU;
    target_host_ = UsbHost::CMU;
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

  // Request a strictly break-before-make USB device + upstream host transition.
  // Hardware safety invariants:
  // - K6 (HOST_SEL) NEVER switches while USB_EN=1 or MUX_OE_N=0 (100% zero-load dry switch)
  // - K6 ALWAYS gets >= VBUS_SETTLE_MS (25ms) to settle before any device relay K1..K3 closes
  // - Never aborts an active 250ms 0.0V BLEED_VBUS
  // - Never hot-switches device relays from SETTLE_VBUS while USB_EN=1
  void set_usb_and_host(
      UsbChannel ch,
      UsbHost host,
      ControlSource src,
      uint32_t now_ms,
      bool force_unplug = false) {
    source_ = src;
    last_activity_ms_ = now_ms;

    if (!force_unplug && usb_phase_ == UsbPhase::IDLE && current_usb_ == ch &&
        current_host_ == host) {
      apply_outputs(now_ms);
      return;
    }

    if (usb_phase_ == UsbPhase::DISCONNECT_DATA) {
      // Already dropping D+/D- before BLEED_VBUS; keep current_host_ until BLEED_VBUS opens USB_EN!
      target_usb_ = ch;
      target_host_ = host;
      apply_outputs(now_ms);
      return;
    }

    if (usb_phase_ == UsbPhase::BLEED_VBUS) {
      // USB_EN=0 and MUX_OE_N=1 right now -> safe to mutate K6 dry during bleed!
      bool host_changed = (current_host_ != host);
      target_usb_ = ch;
      target_host_ = host;
      current_host_ = host;
      if (force_unplug) {
        phase_start_ms_ = now_ms;
      } else if (host_changed) {
        // Ensure K6 always gets >= VBUS_SETTLE_MS (25ms) to settle before entering SETTLE_VBUS
        uint32_t elapsed = (uint32_t)(now_ms - phase_start_ms_);
        if (elapsed > VBUS_BLEED_MS - VBUS_SETTLE_MS) {
          phase_start_ms_ = now_ms - (VBUS_BLEED_MS - VBUS_SETTLE_MS);
        }
      }
      apply_outputs(now_ms);
      return;
    }

    if (usb_phase_ == UsbPhase::SETTLE_VBUS) {
      // A VBUS relay (target_usb_) is ALREADY energized (USB_EN=1, MUX_OE_N=1)!
      if (!force_unplug && target_usb_ == ch && current_host_ == host) {
        apply_outputs(now_ms);
        return;
      }
      // MUST release device relay (USB_EN=0) and run full BLEED_VBUS before switching device or host!
      current_usb_ = UsbChannel::OFF;
      target_usb_ = ch;
      target_host_ = host;
      current_host_ = host;
      usb_phase_ = UsbPhase::BLEED_VBUS;
      phase_start_ms_ = now_ms;
      apply_outputs(now_ms);
      return;
    }

    // usb_phase_ == UsbPhase::IDLE
    target_usb_ = ch;
    target_host_ = host;
    if (current_usb_ != UsbChannel::OFF) {
      // Active device -> drop D+/D- first (20ms), then open VBUS + switch host dry + bleed 0.0V (250ms)
      usb_phase_ = UsbPhase::DISCONNECT_DATA;
      phase_start_ms_ = now_ms;
    } else if (ch == UsbChannel::OFF && !force_unplug) {
      // No device connected (USB_EN=0, MUX_OE_N=1) -> safe immediate dry switch of K6!
      current_host_ = host;
      usb_phase_ = UsbPhase::IDLE;
    } else if (force_unplug || kac_enabled_ || current_host_ != host) {
      // Bleed KAC_BUS to 0.0V (250ms) AND/OR let K6 settle completely dry while USB_EN=0!
      current_host_ = host;
      usb_phase_ = UsbPhase::BLEED_VBUS;
      phase_start_ms_ = now_ms;
    } else {
      // Already at 0.0V (kac_enabled_ == false) and host unchanged: energize VBUS then D+/D-
      usb_phase_ = UsbPhase::SETTLE_VBUS;
      phase_start_ms_ = now_ms;
    }
    apply_outputs(now_ms);
  }

  void set_usb(UsbChannel ch, ControlSource src, uint32_t now_ms, bool force_unplug = false) {
    set_usb_and_host(ch, target_host_, src, now_ms, force_unplug);
  }

  void set_host(UsbHost host, ControlSource src, uint32_t now_ms) {
    set_usb_and_host(target_usb_, host, src, now_ms, false);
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

  void tick(uint32_t now_ms, bool btn_usb_raw, bool btn_acc_raw, bool btn_host_raw = true) {
    // 1. Manual override pushbuttons (yield seamlessly to serial commands and vice versa)
    if (btn_usb_.update(btn_usb_raw, now_ms)) {
      uint8_t next = (static_cast<uint8_t>(target_usb_) + 1) % 4;
      set_usb(static_cast<UsbChannel>(next), ControlSource::BUTTON, now_ms, false);
    }
    if (btn_host_.update(btn_host_raw, now_ms)) {
      UsbHost next_host = (target_host_ == UsbHost::CMU) ? UsbHost::MINI : UsbHost::CMU;
      set_host(next_host, ControlSource::BUTTON, now_ms);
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
          current_host_ = target_host_;  // Safe dry switch of K6 as USB_EN drops to 0!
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
      snprintf(
          out,
          out_cap,
          "{\"ok\":true,\"pong\":true,\"proto\":2,\"hw_rev\":\"2.0\",\"fw\":\"bench-usb-mux-2.0\"}");
      return;
    }
    if (strcmp(cmd, "STATUS") == 0 || strcmp(cmd, "HOST?") == 0) {
      format_status(now_ms, out, out_cap, true, nullptr);
      return;
    }
    if (strcmp(cmd, "RESET") == 0) {
      reset(now_ms);
      format_status(now_ms, out, out_cap, true, nullptr);
      return;
    }
    if (strcmp(cmd, "HOST CMU") == 0) {
      set_host(UsbHost::CMU, ControlSource::HOST_SERIAL, now_ms);
      format_status(now_ms, out, out_cap, true, nullptr);
      return;
    }
    if (strcmp(cmd, "HOST MINI") == 0) {
      set_host(UsbHost::MINI, ControlSource::HOST_SERIAL, now_ms);
      format_status(now_ms, out, out_cap, true, nullptr);
      return;
    }
    if (strncmp(cmd, "USB ", 4) == 0) {
      const char* p = cmd + 4;
      while (*p == ' ' || *p == '\t') ++p;
      char tok1[16];
      char tok2[16];
      size_t n1 = 0;
      size_t n2 = 0;
      while (*p && *p != ' ' && *p != '\t' && n1 + 1 < sizeof(tok1)) tok1[n1++] = *p++;
      tok1[n1] = '\0';
      while (*p == ' ' || *p == '\t') ++p;
      while (*p && *p != ' ' && *p != '\t' && n2 + 1 < sizeof(tok2)) tok2[n2++] = *p++;
      tok2[n2] = '\0';
      while (*p == ' ' || *p == '\t') ++p;
      if (*p != '\0') {
        format_status(now_ms, out, out_cap, false, "unknown_command");
        return;
      }

      UsbChannel ch = UsbChannel::OFF;
      bool force_unplug = false;
      bool ch_ok = true;
      if (strcmp(tok1, "OFF") == 0) {
        ch = UsbChannel::OFF;
      } else if (strcmp(tok1, "UNPLUG") == 0) {
        ch = UsbChannel::OFF;
        force_unplug = true;
      } else if (strcmp(tok1, "0") == 0 || strcmp(tok1, "DEV0") == 0) {
        ch = UsbChannel::DEV0;
      } else if (strcmp(tok1, "1") == 0 || strcmp(tok1, "DEV1") == 0) {
        ch = UsbChannel::DEV1;
      } else if (strcmp(tok1, "2") == 0 || strcmp(tok1, "DEV2") == 0) {
        ch = UsbChannel::DEV2;
      } else {
        ch_ok = false;
      }

      if (ch_ok) {
        UsbHost host = target_host_;
        if (n2 > 0) {
          if (strcmp(tok2, "CMU") == 0) {
            host = UsbHost::CMU;
          } else if (strcmp(tok2, "MINI") == 0) {
            host = UsbHost::MINI;
          } else {
            format_status(now_ms, out, out_cap, false, "invalid_host");
            return;
          }
        }
        set_usb_and_host(ch, host, ControlSource::HOST_SERIAL, now_ms, force_unplug);
        format_status(now_ms, out, out_cap, true, nullptr);
        return;
      }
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
  UsbHost host_current() const { return current_host_; }
  UsbHost host_target() const { return target_host_; }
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

  static const char* host_name(UsbHost h) {
    switch (h) {
      case UsbHost::CMU:  return "cmu";
      case UsbHost::MINI: return "mini";
    }
    return "cmu";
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
        "{\"ok\":%s,\"proto\":2,\"hw_rev\":\"2.0\",\"host\":\"%s\",\"host_target\":\"%s\","
        "\"usb\":\"%s\",\"usb_target\":\"%s\",\"usb_busy\":%s,"
        "\"kac\":%s,\"bleeding\":%s,\"acc\":%s,\"acc_cycling\":%s,\"source\":\"%s\",\"uptime_ms\":%lu}",
        ok ? "true" : "false",
        host_name(current_host_),
        host_name(target_host_),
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
    // Hardware-safe output mapping (Rev 2.0):
    // - DISCONNECT_DATA: keep previous VBUS relay & host on briefly while MUX_OE_N=1 (D+/D- Hi-Z)
    // - BLEED_VBUS: USB_EN=0, MUX_OE_N=1, KAC_BLEED=1 (forces KAC_BUS -> 100R -> 0.0V & K6 dry switch!)
    // - SETTLE_VBUS: SEL=target, USB_EN=1, MUX_OE_N=1, KAC_BLEED=1 held until K_target settles on ACTIVE_HOST_5V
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
        usb_en = false;   // VBUS relay released to KAC_BUS; K6 settles dry!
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
    out_.host_sel = (current_host_ == UsbHost::MINI);
    out_.kac_bleed = bleed;
    out_.acc_ctl = acc_on_;
    out_.led_kac = kac_enabled_ && !bleed;
    bool recent = (uint32_t)(now_ms - last_activity_ms_) < 150;
    out_.led_stat = recent || ((now_ms % 1000UL) < 80UL);
  }

  UsbChannel current_usb_ = UsbChannel::OFF;
  UsbChannel target_usb_ = UsbChannel::OFF;
  UsbHost current_host_ = UsbHost::CMU;
  UsbHost target_host_ = UsbHost::CMU;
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
  DebouncedButton btn_host_{};
  DebouncedButton btn_acc_{};
  GpioOutputs out_{};
};

}  // namespace bench_mux

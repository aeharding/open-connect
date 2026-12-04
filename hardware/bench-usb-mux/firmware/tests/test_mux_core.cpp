// Host C++17 unit test suite for bench_usb_mux firmware state machine & serial protocol.
// Compiled with -Wall -Wextra -Werror -fsanitize=address,undefined

#include <assert.h>
#include <stdio.h>
#include <string.h>

#include "mux_core.h"

using namespace bench_mux;

static void test_boot_failsafe() {
  MuxController m;
  const auto& o = m.outputs();
  assert(!o.usb_en);
  assert(o.mux_oe_n);       // D+/D- Hi-Z
  assert(!o.usb_sel0 && !o.usb_sel1);
  assert(!o.kac_bleed);     // Keep-alive charging ON by default
  assert(!o.acc_ctl);       // 12V ACC fail-safe OFF
  assert(o.led_kac);
  assert(m.usb_current() == UsbChannel::OFF);
  assert(!m.usb_busy());
}

static void test_plug_from_kac_bleeds_first_and_holds_bleed_through_settle() {
  MuxController m;
  char reply[256];

  // With KAC ON (default), OFF -> DEV0 MUST bleed KAC_BUS to 0.0V (250ms) first so
  // idle phones see a true physical detach before CMU_5V attaches!
  m.handle_command("USB 0", 1000, reply, sizeof(reply));
  assert(strstr(reply, "\"ok\":true") != nullptr);
  assert(m.usb_phase() == UsbPhase::BLEED_VBUS);
  assert(!m.outputs().usb_en);
  assert(m.outputs().mux_oe_n);
  assert(m.outputs().kac_bleed);

  m.tick(1249, true, true);
  assert(m.usb_phase() == UsbPhase::BLEED_VBUS);

  // At 1250ms: enters SETTLE_VBUS -> USB_EN=1, MUX_OE_N=1, AND KAC_BLEED STILL HELD TRUE
  // so K4 never races K1 back to KAC_5V!
  m.tick(1250, true, true);
  assert(m.usb_phase() == UsbPhase::SETTLE_VBUS);
  assert(m.outputs().usb_en == true);
  assert(m.outputs().mux_oe_n == true);
  assert(m.outputs().kac_bleed == true);  // Held through settle!
  assert(m.outputs().usb_sel0 == true && m.outputs().usb_sel1 == false);

  m.tick(1274, true, true);
  assert(m.outputs().mux_oe_n == true);

  // At 1275ms: IDLE -> D+/D- connected and K4 releases back to KAC_5V for idle phones!
  m.tick(1275, true, true);
  assert(!m.usb_busy());
  assert(m.usb_current() == UsbChannel::DEV0);
  assert(m.outputs().usb_en == true);
  assert(m.outputs().mux_oe_n == false);
  assert(m.outputs().kac_bleed == false);
}

static void test_mid_transition_races_never_hot_switch_or_abort_bleed() {
  MuxController m;
  char reply[256];

  // Turn KAC OFF so OFF -> DEV0 enters SETTLE_VBUS immediately
  m.handle_command("KAC OFF", 100, reply, sizeof(reply));
  m.handle_command("USB 0", 200, reply, sizeof(reply));
  assert(m.usb_phase() == UsbPhase::SETTLE_VBUS);
  assert(m.outputs().usb_en == true);

  // Mid-SETTLE_VBUS (10ms later): switch to DEV1!
  // MUST drop USB_EN=0 and enter BLEED_VBUS (NEVER hot-switch with USB_EN=1!)
  m.handle_command("USB 1", 210, reply, sizeof(reply));
  assert(m.usb_phase() == UsbPhase::BLEED_VBUS);
  assert(m.outputs().usb_en == false);
  assert(m.outputs().mux_oe_n == true);
  assert(m.outputs().kac_bleed == true);

  // Mid-BLEED_VBUS (100ms later): switch target to DEV2!
  // MUST NOT abort the ongoing 250ms bleed!
  m.handle_command("USB 2", 310, reply, sizeof(reply));
  assert(m.usb_phase() == UsbPhase::BLEED_VBUS);
  assert(m.usb_target() == UsbChannel::DEV2);
  assert(m.outputs().usb_en == false);
  assert(m.outputs().kac_bleed == true);

  m.tick(459, true, true);
  assert(m.usb_phase() == UsbPhase::BLEED_VBUS);
  m.tick(460, true, true);  // 210 + 250ms -> SETTLE_VBUS for DEV2!
  assert(m.usb_phase() == UsbPhase::SETTLE_VBUS);
  assert(m.outputs().usb_sel0 == true && m.outputs().usb_sel1 == true);
  assert(m.outputs().usb_en == true && m.outputs().mux_oe_n == true);
  m.tick(485, true, true);
  assert(m.usb_current() == UsbChannel::DEV2);
  assert(!m.usb_busy());
  assert(m.outputs().mux_oe_n == false);
}

static void test_switch_dev0_to_dev1_full_sequence() {
  MuxController m;
  char reply[256];
  m.handle_command("KAC OFF", 0, reply, sizeof(reply));
  m.handle_command("USB 0", 10, reply, sizeof(reply));
  m.tick(35, true, true);
  assert(m.usb_current() == UsbChannel::DEV0);

  m.handle_command("usb dev1", 2000, reply, sizeof(reply));
  assert(m.usb_phase() == UsbPhase::DISCONNECT_DATA);
  assert(m.outputs().mux_oe_n == true);
  assert(m.outputs().usb_en == true);

  m.tick(2020, true, true);
  assert(m.usb_phase() == UsbPhase::BLEED_VBUS);
  assert(!m.outputs().usb_en && m.outputs().mux_oe_n && m.outputs().kac_bleed);

  m.tick(2270, true, true);
  assert(m.usb_phase() == UsbPhase::SETTLE_VBUS);
  assert(m.outputs().usb_en && m.outputs().mux_oe_n && m.outputs().kac_bleed);

  m.tick(2295, true, true);
  assert(!m.usb_busy());
  assert(m.usb_current() == UsbChannel::DEV1);
  assert(m.outputs().usb_en && !m.outputs().mux_oe_n && m.outputs().kac_bleed);
}

static void test_millis_uint32_wraparound() {
  MuxController m;
  char reply[256];
  uint32_t t0 = 0xFFFFFFF0UL;  // 16ms before 32-bit millis() wraparound!
  m.handle_command("USB 0", t0, reply, sizeof(reply));
  assert(m.usb_phase() == UsbPhase::BLEED_VBUS);
  m.tick(t0 + 249, true, true);
  assert(m.usb_phase() == UsbPhase::BLEED_VBUS);
  m.tick(t0 + 250, true, true);
  assert(m.usb_phase() == UsbPhase::SETTLE_VBUS);
  m.tick(t0 + 275, true, true);
  assert(m.usb_current() == UsbChannel::DEV0);
  assert(!m.usb_busy());
}

static void test_manual_buttons_and_serial_override() {
  MuxController m;
  char reply[256];

  m.tick(100, true, false);
  m.tick(120, true, false);
  assert(!m.acc_on());
  m.tick(136, true, false);
  assert(m.acc_on());
  assert(m.outputs().acc_ctl == true);
  assert(m.source() == ControlSource::BUTTON);
  m.tick(200, true, true);
  m.tick(240, true, true);

  m.handle_command("ACC OFF", 300, reply, sizeof(reply));
  assert(strstr(reply, "\"acc\":false") != nullptr);
  assert(strstr(reply, "\"source\":\"serial\"") != nullptr);
  assert(!m.acc_on());

  m.tick(400, false, true);
  m.tick(440, false, true);
  assert(m.usb_target() == UsbChannel::DEV0);
  m.tick(500, true, true);
  m.tick(550, true, true);
  m.tick(600, false, true);
  m.tick(640, false, true);
  assert(m.usb_target() == UsbChannel::DEV1);

  m.handle_command("USB OFF", 700, reply, sizeof(reply));
  assert(m.usb_target() == UsbChannel::OFF);
  assert(m.source() == ControlSource::HOST_SERIAL);
}

static void test_acc_cycle_and_overflow_rejection() {
  MuxController m;
  char reply[256];

  m.handle_command("ACC ON", 1000, reply, sizeof(reply));
  assert(m.acc_on());
  m.handle_command("ACC CYCLE 5", 2000, reply, sizeof(reply));
  assert(!m.acc_on() && m.acc_cycling());
  m.tick(6999, true, true);
  assert(!m.acc_on());
  m.tick(7000, true, true);
  assert(m.acc_on() && !m.acc_cycling());

  // Oversized command (>95 chars) MUST return line_too_long instead of executing prefix!
  char huge[120];
  memset(huge, 'A', sizeof(huge) - 1);
  memcpy(huge, "ACC OFF ", 8);
  huge[sizeof(huge) - 1] = '\0';
  m.handle_command(huge, 7500, reply, sizeof(reply));
  assert(strstr(reply, "line_too_long") != nullptr);
  assert(m.acc_on());  // Must NOT have executed truncated "ACC OFF"!

  m.handle_command("PING", 8030, reply, sizeof(reply));
  assert(strstr(reply, "\"pong\":true") != nullptr);
}

int main() {
  test_boot_failsafe();
  test_plug_from_kac_bleeds_first_and_holds_bleed_through_settle();
  test_mid_transition_races_never_hot_switch_or_abort_bleed();
  test_switch_dev0_to_dev1_full_sequence();
  test_millis_uint32_wraparound();
  test_manual_buttons_and_serial_override();
  test_acc_cycle_and_overflow_rejection();
  printf("  [PASS] All host C++17 firmware unit tests passed (ASan/UBSan clean)!\n");
  return 0;
}

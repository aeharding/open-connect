// Host C++17 unit test suite for Rev 2.0 bench_usb_mux firmware state machine & serial protocol.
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
  assert(!o.host_sel);      // CMU default (0)
  assert(!o.kac_bleed);     // Keep-alive charging ON by default
  assert(!o.acc_ctl);       // 12V ACC fail-safe OFF
  assert(o.led_kac);
  assert(m.usb_current() == UsbChannel::OFF);
  assert(m.host_current() == UsbHost::CMU);
  assert(!m.usb_busy());
}

static void test_plug_from_kac_bleeds_first_and_holds_bleed_through_settle() {
  MuxController m;
  char reply[256];

  m.handle_command("USB 0", 1000, reply, sizeof(reply));
  assert(strstr(reply, "\"ok\":true") != nullptr);
  assert(strstr(reply, "\"host\":\"cmu\"") != nullptr);
  assert(m.usb_phase() == UsbPhase::BLEED_VBUS);
  assert(!m.outputs().usb_en);
  assert(m.outputs().mux_oe_n);
  assert(m.outputs().kac_bleed);

  m.tick(1249, true, true, true);
  assert(m.usb_phase() == UsbPhase::BLEED_VBUS);

  m.tick(1250, true, true, true);
  assert(m.usb_phase() == UsbPhase::SETTLE_VBUS);
  assert(m.outputs().usb_en == true);
  assert(m.outputs().mux_oe_n == true);
  assert(m.outputs().kac_bleed == true);  // Held through settle!
  assert(m.outputs().usb_sel0 == true && m.outputs().usb_sel1 == false);

  m.tick(1274, true, true, true);
  assert(m.outputs().mux_oe_n == true);

  m.tick(1275, true, true, true);
  assert(!m.usb_busy());
  assert(m.usb_current() == UsbChannel::DEV0);
  assert(m.outputs().usb_en == true);
  assert(m.outputs().mux_oe_n == false);
  assert(m.outputs().kac_bleed == false);
}

static void test_host_switch_zero_overlap_and_settle_host_guard() {
  MuxController m;
  char reply[256];

  // 1. While USB=OFF & KAC=OFF, HOST MINI enters SETTLE_HOST (usb_busy=true for 25ms)
  //    so a back-to-back USB 1 CANNOT close K2 while K6 is mid-flight!
  m.handle_command("KAC OFF", 50, reply, sizeof(reply));
  m.handle_command("HOST MINI", 100, reply, sizeof(reply));
  assert(strstr(reply, "\"ok\":true") != nullptr);
  assert(strstr(reply, "\"host\":\"mini\"") != nullptr);
  assert(strstr(reply, "\"usb_busy\":true") != nullptr);
  assert(m.usb_phase() == UsbPhase::SETTLE_HOST);
  assert(m.outputs().host_sel == true);
  assert(!m.outputs().usb_en && m.outputs().mux_oe_n);

  // Back-to-back USB 1 arriving 5ms later MUST stay in SETTLE_HOST with USB_EN=0 until 125ms!
  m.handle_command("USB 1", 105, reply, sizeof(reply));
  assert(m.usb_phase() == UsbPhase::SETTLE_HOST);
  assert(m.outputs().usb_en == false);  // K2 MUST NOT close while K6 is mid-flight!
  m.tick(124, true, true, true);
  assert(m.usb_phase() == UsbPhase::SETTLE_HOST && !m.outputs().usb_en);
  m.tick(125, true, true, true);        // K6 settled (25ms) -> now safe to close K2!
  assert(m.usb_phase() == UsbPhase::SETTLE_VBUS && m.outputs().usb_en);
  m.tick(150, true, true, true);
  assert(!m.usb_busy());
  assert(m.usb_current() == UsbChannel::DEV1);
  assert(m.host_current() == UsbHost::MINI);

  // 2. Switch host MINI -> CMU while DEV1 is active:
  //    DISCONNECT_DATA (20ms, K6 stays MINI) -> BLEED_VBUS opens USB_EN=0,
  //    AND K6 MUST STILL STAY MINI FOR >=20ms (RELAY_RELEASE_MS) so K2 is 100% open
  //    before K6 flips at 1040ms, leaving 230ms dry settle before SETTLE_VBUS at 1270ms!
  m.handle_command("HOST CMU", 1000, reply, sizeof(reply));
  assert(m.usb_phase() == UsbPhase::DISCONNECT_DATA);
  assert(m.outputs().mux_oe_n == true && m.outputs().usb_en == true && m.outputs().host_sel == true);

  m.tick(1020, true, true, true);
  assert(m.usb_phase() == UsbPhase::BLEED_VBUS);
  assert(m.outputs().usb_en == false);
  assert(m.outputs().host_sel == true);   // MUST hold MINI while K2 mechanically releases!

  m.tick(1039, true, true, true);
  assert(m.outputs().host_sel == true);   // Still within 20ms release guard!

  m.tick(1040, true, true, true);
  assert(m.outputs().host_sel == false);  // K2 100% open -> K6 flips cleanly dry to CMU!

  m.tick(1270, true, true, true);
  assert(m.usb_phase() == UsbPhase::SETTLE_VBUS);
  assert(m.outputs().usb_en == true && m.outputs().mux_oe_n == true && !m.outputs().host_sel);

  m.tick(1295, true, true, true);
  assert(!m.usb_busy());
  assert(m.usb_current() == UsbChannel::DEV1);
  assert(m.host_current() == UsbHost::CMU);

  // 3. Atomic USB + HOST command ("USB DEV2 MINI") obeys exact same 20ms release guard
  m.handle_command("USB DEV2 MINI", 2000, reply, sizeof(reply));
  assert(m.usb_phase() == UsbPhase::DISCONNECT_DATA && !m.outputs().host_sel);
  m.tick(2020, true, true, true);
  assert(m.usb_phase() == UsbPhase::BLEED_VBUS && !m.outputs().usb_en && !m.outputs().host_sel);
  m.tick(2040, true, true, true);
  assert(m.outputs().host_sel == true);   // Flips dry after 20ms release!
  m.tick(2270, true, true, true);
  assert(m.usb_phase() == UsbPhase::SETTLE_VBUS);
  m.tick(2295, true, true, true);
  assert(!m.usb_busy() && m.usb_current() == UsbChannel::DEV2 && m.host_current() == UsbHost::MINI);

  // 4. Safe RESET while DEV2 is active on MINI MUST break-before-make (zero K6 hot-switch!)
  m.handle_command("RESET", 3000, reply, sizeof(reply));
  assert(m.usb_phase() == UsbPhase::DISCONNECT_DATA && m.outputs().host_sel == true);
  assert(!m.acc_on() && m.kac_enabled());
  m.tick(3020, true, true, true);
  assert(m.usb_phase() == UsbPhase::BLEED_VBUS && !m.outputs().usb_en && m.outputs().host_sel == true);
  m.tick(3040, true, true, true);
  assert(m.outputs().host_sel == false);
  m.tick(3270, true, true, true);
  assert(!m.usb_busy() && m.usb_current() == UsbChannel::OFF && m.host_current() == UsbHost::CMU);

  // 5. Invalid host suffix rejected cleanly
  m.handle_command("USB 0 BOGUS", 3500, reply, sizeof(reply));
  assert(strstr(reply, "\"error\":\"invalid_host\"") != nullptr);
}

static void test_mid_transition_races_never_hot_switch_or_abort_bleed() {
  MuxController m;
  char reply[256];

  m.handle_command("KAC OFF", 100, reply, sizeof(reply));
  m.handle_command("USB 0", 200, reply, sizeof(reply));
  assert(m.usb_phase() == UsbPhase::SETTLE_VBUS);
  assert(m.outputs().usb_en == true);

  // Mid-SETTLE_VBUS (10ms later): switch to DEV1 on MINI!
  // MUST drop USB_EN=0 AND hold K6=CMU for 20ms while K1 mechanically releases!
  m.handle_command("USB 1 MINI", 210, reply, sizeof(reply));
  assert(m.usb_phase() == UsbPhase::BLEED_VBUS);
  assert(m.outputs().usb_en == false);
  assert(m.outputs().host_sel == false);  // Held for 20ms release!
  m.tick(230, true, true, true);
  assert(m.outputs().host_sel == true);   // Dry flip after K1 open!

  // Mid-BLEED_VBUS (at 450ms — only 10ms left): flip host back to CMU!
  // MUST guarantee >= 25ms remaining dry settle time for K6 before SETTLE_VBUS!
  m.handle_command("USB 2 CMU", 450, reply, sizeof(reply));
  assert(m.usb_phase() == UsbPhase::BLEED_VBUS);
  assert(m.outputs().host_sel == false);
  m.tick(474, true, true, true);
  assert(m.usb_phase() == UsbPhase::BLEED_VBUS);
  m.tick(475, true, true, true);
  assert(m.usb_phase() == UsbPhase::SETTLE_VBUS);
  assert(m.outputs().usb_sel0 == true && m.outputs().usb_sel1 == true);
  assert(m.outputs().usb_en == true && m.outputs().mux_oe_n == true && !m.outputs().host_sel);
  m.tick(500, true, true, true);
  assert(m.usb_current() == UsbChannel::DEV2);
  assert(m.host_current() == UsbHost::CMU);
  assert(!m.usb_busy());
  assert(m.outputs().mux_oe_n == false);
}

static void test_millis_uint32_wraparound() {
  MuxController m;
  char reply[256];
  uint32_t t0 = 0xFFFFFFF0UL;
  m.handle_command("USB 0", t0, reply, sizeof(reply));
  assert(m.usb_phase() == UsbPhase::BLEED_VBUS);
  m.tick(t0 + 249, true, true, true);
  assert(m.usb_phase() == UsbPhase::BLEED_VBUS);
  m.tick(t0 + 250, true, true, true);
  assert(m.usb_phase() == UsbPhase::SETTLE_VBUS);
  m.tick(t0 + 275, true, true, true);
  assert(m.usb_current() == UsbChannel::DEV0);
  assert(!m.usb_busy());
}

static void test_manual_buttons_and_serial_override() {
  MuxController m;
  char reply[256];

  m.tick(100, true, false, true);
  m.tick(136, true, false, true);
  assert(m.acc_on() && m.source() == ControlSource::BUTTON);
  m.tick(200, true, true, true);
  m.tick(240, true, true, true);

  m.handle_command("ACC OFF", 300, reply, sizeof(reply));
  assert(!m.acc_on() && m.source() == ControlSource::HOST_SERIAL);

  // SW3 (HOST toggle CMU -> MINI) enters SETTLE_HOST for 25ms
  m.tick(350, true, true, false);
  m.tick(390, true, true, false);
  assert(m.host_current() == UsbHost::MINI && m.usb_phase() == UsbPhase::SETTLE_HOST);
  m.tick(415, true, true, true);
  assert(!m.usb_busy());
  m.tick(460, true, true, true);

  // SW1 (USB channel cycle)
  m.tick(500, false, true, true);
  m.tick(540, false, true, true);
  assert(m.usb_target() == UsbChannel::DEV0);
  m.handle_command("USB OFF CMU", 800, reply, sizeof(reply));
  assert(m.usb_target() == UsbChannel::OFF && m.host_target() == UsbHost::CMU);
}

static void test_acc_cycle_and_overflow_rejection() {
  MuxController m;
  char reply[256];

  m.handle_command("ACC ON", 1000, reply, sizeof(reply));
  assert(m.acc_on());
  m.handle_command("ACC CYCLE 5", 2000, reply, sizeof(reply));
  assert(!m.acc_on() && m.acc_cycling());
  m.tick(6999, true, true, true);
  assert(!m.acc_on());
  m.tick(7000, true, true, true);
  assert(m.acc_on() && !m.acc_cycling());

  char huge[120];
  memset(huge, 'A', sizeof(huge) - 1);
  memcpy(huge, "ACC OFF ", 8);
  huge[sizeof(huge) - 1] = '\0';
  m.handle_command(huge, 7500, reply, sizeof(reply));
  assert(strstr(reply, "line_too_long") != nullptr);
  assert(m.acc_on());

  m.handle_command("PING", 8030, reply, sizeof(reply));
  assert(strstr(reply, "\"pong\":true") != nullptr);
  assert(strstr(reply, "\"hw_rev\":\"2.0\"") != nullptr);
}

int main() {
  test_boot_failsafe();
  test_plug_from_kac_bleeds_first_and_holds_bleed_through_settle();
  test_host_switch_zero_overlap_and_settle_host_guard();
  test_mid_transition_races_never_hot_switch_or_abort_bleed();
  test_millis_uint32_wraparound();
  test_manual_buttons_and_serial_override();
  test_acc_cycle_and_overflow_rejection();
  printf("  [PASS] All Rev 2.0 host C++17 firmware unit tests passed (ASan/UBSan clean)!\n");
  return 0;
}

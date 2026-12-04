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

static void test_plug_and_break_before_make_switch() {
  MuxController m;
  char reply[256];

  // 1. Plug DEV0 from OFF: VBUS must close FIRST (USB_EN=1, MUX_OE_N=1), then D+/D- after 25ms
  m.handle_command("USB 0", 1000, reply, sizeof(reply));
  assert(strstr(reply, "\"ok\":true") != nullptr);
  assert(m.usb_phase() == UsbPhase::SETTLE_VBUS);
  assert(m.outputs().usb_en == true);
  assert(m.outputs().mux_oe_n == true);   // Data MUST still be Hi-Z during VBUS settle!
  assert(m.outputs().usb_sel0 == true && m.outputs().usb_sel1 == false);

  m.tick(1024, true, true);
  assert(m.outputs().mux_oe_n == true);   // Still settling at 24ms

  m.tick(1025, true, true);
  assert(!m.usb_busy());
  assert(m.usb_current() == UsbChannel::DEV0);
  assert(m.outputs().usb_en == true);
  assert(m.outputs().mux_oe_n == false);  // Data NOW connected!

  // 2. Switch DEV0 -> DEV1: MUST drop D+/D- first (20ms), then open VBUS + bleed 0.0V (250ms),
  //    then close DEV1 VBUS (25ms), then enable DEV1 D+/D-!
  m.handle_command("usb dev1", 2000, reply, sizeof(reply));
  assert(m.usb_phase() == UsbPhase::DISCONNECT_DATA);
  assert(m.outputs().mux_oe_n == true);   // Data drops immediately!
  assert(m.outputs().usb_en == true);     // VBUS still held for 20ms

  m.tick(2020, true, true);
  assert(m.usb_phase() == UsbPhase::BLEED_VBUS);
  assert(m.outputs().usb_en == false);    // VBUS relay released!
  assert(m.outputs().mux_oe_n == true);
  assert(m.outputs().kac_bleed == true);  // 100R bleed active for 250ms!

  m.tick(2269, true, true);
  assert(m.usb_phase() == UsbPhase::BLEED_VBUS);
  assert(m.outputs().kac_bleed == true);

  m.tick(2270, true, true);
  assert(m.usb_phase() == UsbPhase::SETTLE_VBUS);
  assert(m.outputs().kac_bleed == false); // Restored KAC for idle phones!
  assert(m.outputs().usb_en == true);     // DEV1 VBUS now on CMU_5V
  assert(m.outputs().usb_sel0 == false && m.outputs().usb_sel1 == true);
  assert(m.outputs().mux_oe_n == true);   // Data still Hi-Z until 25ms settle!

  m.tick(2295, true, true);
  assert(!m.usb_busy());
  assert(m.usb_current() == UsbChannel::DEV1);
  assert(m.outputs().mux_oe_n == false);
  assert(m.outputs().usb_en == true);
}

static void test_kac_off_persists_through_unplug() {
  MuxController m;
  char reply[256];
  m.handle_command("KAC OFF", 100, reply, sizeof(reply));
  assert(m.outputs().kac_bleed == true);
  assert(!m.outputs().led_kac);

  m.handle_command("USB 2", 200, reply, sizeof(reply));
  m.tick(230, true, true);
  assert(m.usb_current() == UsbChannel::DEV2);
  assert(m.outputs().usb_sel0 == true && m.outputs().usb_sel1 == true);
  assert(m.outputs().kac_bleed == true);  // Idle phones still NOT charging

  m.handle_command("USB UNPLUG", 500, reply, sizeof(reply));
  m.tick(525, true, true);
  m.tick(800, true, true);
  assert(m.usb_current() == UsbChannel::OFF);
  assert(m.outputs().kac_bleed == true);  // Still OFF after unplug!

  m.handle_command("KAC ON", 900, reply, sizeof(reply));
  assert(m.outputs().kac_bleed == false);
  assert(m.outputs().led_kac == true);
}

static void test_manual_buttons_and_serial_override() {
  MuxController m;
  char reply[256];

  // Press ACC button (active-LOW for 40ms -> debounce fires at 35ms)
  m.tick(100, true, false);
  m.tick(120, true, false);
  assert(!m.acc_on());  // Not debounced yet
  m.tick(136, true, false);
  assert(m.acc_on());
  assert(m.outputs().acc_ctl == true);
  assert(m.source() == ControlSource::BUTTON);
  m.tick(200, true, true);  // Release button
  m.tick(240, true, true);

  // Software over serial takes back control immediately (never stuck!)
  m.handle_command("ACC OFF", 300, reply, sizeof(reply));
  assert(strstr(reply, "\"acc\":false") != nullptr);
  assert(strstr(reply, "\"source\":\"serial\"") != nullptr);
  assert(!m.acc_on());

  // USB button cycles OFF -> DEV0 -> DEV1 -> DEV2 -> OFF
  m.tick(400, false, true);
  m.tick(440, false, true);
  assert(m.usb_target() == UsbChannel::DEV0);
  m.tick(500, true, true);
  m.tick(550, true, true);
  m.tick(600, false, true);
  m.tick(640, false, true);
  assert(m.usb_target() == UsbChannel::DEV1);
  // Serial immediately overrides back to OFF
  m.handle_command("USB OFF", 700, reply, sizeof(reply));
  assert(m.usb_target() == UsbChannel::OFF);
  assert(m.source() == ControlSource::HOST_SERIAL);
}

static void test_acc_cycle_and_errors() {
  MuxController m;
  char reply[256];

  m.handle_command("ACC ON", 1000, reply, sizeof(reply));
  assert(m.acc_on());

  m.handle_command("ACC CYCLE 5", 2000, reply, sizeof(reply));
  assert(!m.acc_on());
  assert(m.acc_cycling());
  m.tick(6999, true, true);
  assert(!m.acc_on());
  m.tick(7000, true, true);
  assert(m.acc_on());
  assert(!m.acc_cycling());

  // Error handling
  m.handle_command("BOGUS CMD", 8000, reply, sizeof(reply));
  assert(strstr(reply, "\"ok\":false") != nullptr);
  m.handle_command("ACC CYCLE 0", 8010, reply, sizeof(reply));
  assert(strstr(reply, "invalid_cycle_seconds") != nullptr);
  m.handle_command("ACC CYCLE 999", 8020, reply, sizeof(reply));
  assert(strstr(reply, "invalid_cycle_seconds") != nullptr);
  m.handle_command("PING", 8030, reply, sizeof(reply));
  assert(strstr(reply, "\"pong\":true") != nullptr);
}

int main() {
  test_boot_failsafe();
  test_plug_and_break_before_make_switch();
  test_kac_off_persists_through_unplug();
  test_manual_buttons_and_serial_override();
  test_acc_cycle_and_errors();
  printf("  [PASS] All host C++17 firmware unit tests passed (ASan/UBSan clean)!\n");
  return 0;
}

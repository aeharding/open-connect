"""Check the Android Auto multi-touch interposer ELF contract and host behavior."""

import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
READELF = shutil.which("llvm-readelf") or next(
    (
        p
        for p in ("/opt/homebrew/opt/llvm/bin/llvm-readelf", "/usr/bin/readelf")
        if Path(p).exists()
    ),
    None,
)
OBJDUMP = shutil.which("llvm-objdump") or next(
    (
        p
        for p in ("/opt/homebrew/opt/llvm/bin/llvm-objdump", "/usr/bin/objdump")
        if Path(p).exists()
    ),
    None,
)


class AATouchInterposer(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name).resolve()

    @unittest.skipUnless(READELF and shutil.which("ld.lld"), "LLVM tools required")
    def test_release_elf_layout_zero_relcount_and_package_budget(self):
        subprocess.run(
            ["make", "release", "OUT=" + str(self.folder / "build")],
            cwd=ROOT,
            check=True,
            capture_output=True,
            timeout=45,
        )
        folder = self.folder / "build"
        shim = folder / "aa.so"
        self.assertLessEqual(shim.stat().st_size, 32768)
        report = subprocess.check_output(
            [READELF, "-l", "-S", "-d", "-r", "--dyn-syms", shim],
            text=True,
        )
        loads = re.findall(r"^\s+LOAD\s+.*$", report, re.M)
        self.assertEqual(len(loads), 2)
        self.assertRegex(loads[0], r"R E 0x1000$")
        self.assertRegex(loads[1], r"RW  0x1000$")
        self.assertIn("BIND_NOW", report)
        self.assertNotIn("GNU_RELRO", report)
        self.assertNotIn("RELCOUNT", report)
        self.assertNotIn("R_ARM_RELATIVE", report)
        self.assertNotIn(".init_array", report)
        self.assertIn("Library rpath: [/jci/aapa:/jci/lib:/usr/lib]", report)
        self.assertEqual(
            re.findall(r"Shared library: \[([^\]]+)\]", report),
            [
                "blmjciaapa.so",
                "libaap_interface.so",
                "libdevmgr_interface.so",
                "libdbus-1.so.3",
                "librt.so.1",
                "libdl.so.2",
                "libpthread.so.0",
                "libc.so.6",
            ],
        )
        exports = set(
            re.findall(r"FUNC\s+GLOBAL\s+DEFAULT\s+\d+\s+(\S+)", report),
        )
        self.assertEqual(
            exports,
            {
                "JCIDBUS_signal_create",
                "aap_create_session",
                "aap_start_session",
                "aap_stop_session",
                "aap_destroy_session",
                "aap_send_stream_focus_state",
                "aap_send_touch_input",
                "eDevMgrRegisterProcess",
                "eDevMgrGetDeviceSettings",
            },
        )
        undefs = set(
            re.findall(r"\S+\s+(?:GLOBAL|WEAK)\s+DEFAULT\s+UND\s+(\S+)", report),
        )
        self.assertEqual(
            undefs,
            {
                "__errno_location",
                "clock_gettime",
                "close",
                "dbus_bus_add_match",
                "dbus_bus_get_unique_name",
                "dbus_bus_register",
                "dbus_connection_close",
                "dbus_connection_flush",
                "dbus_connection_get_is_connected",
                "dbus_connection_get_unix_fd",
                "dbus_connection_open_private",
                "dbus_connection_pop_message",
                "dbus_connection_read_write",
                "dbus_connection_send",
                "dbus_connection_send_with_reply_and_block",
                "dbus_connection_unref",
                "dbus_error_free",
                "dbus_error_init",
                "dbus_error_is_set",
                "dbus_message_get_sender",
                "dbus_message_is_signal",
                "dbus_message_iter_append_basic",
                "dbus_message_iter_append_fixed_array",
                "dbus_message_iter_close_container",
                "dbus_message_iter_get_arg_type",
                "dbus_message_iter_get_basic",
                "dbus_message_iter_get_fixed_array",
                "dbus_message_iter_init",
                "dbus_message_iter_init_append",
                "dbus_message_iter_next",
                "dbus_message_iter_open_container",
                "dbus_message_iter_recurse",
                "dbus_message_new_method_call",
                "dbus_message_new_signal",
                "dbus_message_unref",
                "dlsym",
                "fcntl",
                "ioctl",
                "open",
                "pipe",
                "poll",
                "pthread_create",
                "pthread_join",
                "pthread_mutex_init",
                "pthread_mutex_lock",
                "pthread_mutex_unlock",
                "read",
                "rename",
                "unlink",
                "write",
            },
        )
        if OBJDUMP:
            dis = subprocess.check_output([OBJDUMP, "-d", shim], text=True)
            m = re.search(r"<aap_create_session>:(.*?pop\s+\{[^}]*pc\})", dis, re.S)
            self.assertIsNotNone(m)
            # prepare_touch_xml must remain noinline so aap_create_session never holds an
            # 8 KiB+ buffer on the caller's stack while calling OEM aap_create_session.
            for imm in re.findall(r"sub\s+sp,\s*sp,\s*#(\d+)", m.group(1)):
                self.assertLess(int(imm), 1024, m.group(1))

    @unittest.skipUnless(shutil.which("clang"), "clang required")
    def test_host_behavioral_xml_splice_multitouch_focus_gating_and_teardown(self):
        harness = self.folder / "harness.c"
        harness.write_text(
            r"""
#include <assert.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

typedef struct {
    uint32_t tv_sec;
    uint32_t tv_usec;
    uint16_t type;
    uint16_t code;
    int32_t value;
} test_ev_t;

typedef struct {
    uint32_t device_type;
    uint32_t finger_count;
    uint32_t x[10];
    uint32_t y[10];
    uint32_t pointer_id[10];
    uint32_t action;
    uint32_t action_index;
} test_aap_touch_t;

extern int aap_create_session(const char *xml, void *a1, void *cbs, void *handle_out);
extern int aap_stop_session(void *handle);
extern int aap_destroy_session(void *handle);
extern int aap_send_stream_focus_state(void *handle, uint32_t stype, uint32_t sstate, uint8_t u);
extern int aap_send_touch_input(void *handle, const test_aap_touch_t *evt);

static char g_xml_in[256];
static char g_xml_out[256];
static char g_xml_tmp[256];
static char g_seen_xml[256];
static int g_create_rc = 0;

static pthread_mutex_t g_dev_mu = PTHREAD_MUTEX_INITIALIZER;
static int g_next_read_fd = -1;

static pthread_mutex_t g_ev_mu = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t g_ev_cv = PTHREAD_COND_INITIALIZER;
static test_aap_touch_t g_events[64];
static int g_ev_count = 0;

int mock_open_touch_dev(void) {
    pthread_mutex_lock(&g_dev_mu);
    int fd = g_next_read_fd;
    g_next_read_fd = -1;
    pthread_mutex_unlock(&g_dev_mu);
    return fd;
}
const char *mock_xml_out_path(void) { return g_xml_out; }
const char *mock_xml_tmp_path(void) { return g_xml_tmp; }
int mock_xml_in_allowed(const char *path) { return path && strcmp(path, g_xml_in) == 0; }

static int make_touch_pipe(void) {
    int fds[2];
    assert(pipe(fds) == 0);
    assert(fcntl(fds[0], F_SETFL, O_NONBLOCK) == 0);
    pthread_mutex_lock(&g_dev_mu);
    if (g_next_read_fd >= 0) close(g_next_read_fd);
    g_next_read_fd = fds[0];
    pthread_mutex_unlock(&g_dev_mu);
    return fds[1];
}

int mock_aap_create_session(const char *xml, void *a1, void *cbs, void *handle_out) {
    (void)a1; (void)cbs;
    snprintf(g_seen_xml, sizeof(g_seen_xml), "%s", xml ? xml : "");
    if (g_create_rc != 0) return g_create_rc;
    *(uintptr_t *)handle_out = 0x12345678u;
    return 0;
}
int mock_aap_stop_session(void *handle) { (void)handle; return 0; }
int mock_aap_destroy_session(void *handle) { (void)handle; return 0; }
int mock_aap_send_stream_focus_state(void *handle, uint32_t stype, uint32_t sstate, uint8_t u) {
    (void)handle; (void)stype; (void)sstate; (void)u;
    return 0;
}
int mock_aap_send_touch_input(void *handle, const test_aap_touch_t *evt) {
    assert(handle != NULL);
    pthread_mutex_lock(&g_ev_mu);
    assert(g_ev_count < 64);
    g_events[g_ev_count++] = *evt;
    pthread_cond_broadcast(&g_ev_cv);
    pthread_mutex_unlock(&g_ev_mu);
    return 0;
}

static void emit(int fd, uint16_t type, uint16_t code, int32_t val) {
    test_ev_t e = {0, 0, type, code, val};
    ssize_t w = write(fd, &e, sizeof(e));
    assert(w == (ssize_t)sizeof(e));
}

static void wait_events_at(int want, int line) {
    pthread_mutex_lock(&g_ev_mu);
    for (int i = 0; i < 200 && g_ev_count < want; ++i) {
        pthread_mutex_unlock(&g_ev_mu);
        usleep(10000);
        pthread_mutex_lock(&g_ev_mu);
    }
    if (g_ev_count != want) {
        fprintf(stderr, "line %d: expected %d events, got %d\n", line, want, g_ev_count);
    }
    assert(g_ev_count == want);
    pthread_mutex_unlock(&g_ev_mu);
}
#define wait_events(w) wait_events_at((w), __LINE__)

static void reset_events(void) {
    pthread_mutex_lock(&g_ev_mu);
    g_ev_count = 0;
    pthread_mutex_unlock(&g_ev_mu);
}

static void write_file_str(const char *path, const char *s) {
    FILE *f = fopen(path, "wb");
    assert(f != NULL);
    assert(fwrite(s, 1, strlen(s), f) == strlen(s));
    fclose(f);
}

int main(int argc, char **argv) {
    assert(argc == 2);
    snprintf(g_xml_in, sizeof(g_xml_in), "%s/stock.xml", argv[1]);
    snprintf(g_xml_out, sizeof(g_xml_out), "%s/aa.xml", argv[1]);
    snprintf(g_xml_tmp, sizeof(g_xml_tmp), "%s/aa.xml.tmp", argv[1]);

    /* XML with commented-out <touch_screen> and commented-out <input_devices> must splice
     * into the REAL <input_devices>, ignoring comments. */
    write_file_str(
        g_xml_in,
        "<aap_attributes><!-- <touch_screen/> <input_devices> -->"
        "<head_unit><input_devices>\n<key_codes/></input_devices></head_unit></aap_attributes>\n");

    int fifo_fd = make_touch_pipe();

    /* 1. aap_create_session error return does not start session/reader. */
    uintptr_t handle = 0, bogus_handle = 0xdeadbeefu;
    g_create_rc = 0x101;
    assert(aap_create_session(g_xml_in, NULL, NULL, &handle) == 0x101);
    g_create_rc = 0;

    /* 2. aap_create_session splices <touch_screen> with use_internally=FALSE and starts reader. */
    assert(aap_create_session(g_xml_in, NULL, NULL, &handle) == 0);
    assert(strcmp(g_seen_xml, g_xml_out) == 0);
    FILE *out = fopen(g_xml_out, "rb");
    assert(out != NULL);
    char xmlbuf[1024] = {0};
    size_t n = fread(xmlbuf, 1, sizeof(xmlbuf) - 1, out);
    fclose(out);
    assert(n > 0);
    assert(strstr(xmlbuf, "<head_unit><input_devices>\n            <touch_screen>") != NULL);
    assert(strstr(xmlbuf, "<use_internally>FALSE</use_internally>") != NULL);
    assert(strstr(xmlbuf, "<type>AAP_TOUCH_SCREEN_TYPE_CAPACITIVE</type>") != NULL);
    assert(strstr(xmlbuf, "<as_secondary_input>FALSE</as_secondary_input>") != NULL);

    /* 3. Touch while unfocused is suppressed AND sets wait_release so gaining focus mid-touch
     *    does not leak a phantom tap into Android Auto. */
    emit(fifo_fd, 3, 0x2f, 0);
    emit(fifo_fd, 3, 0x39, 10);
    emit(fifo_fd, 3, 0x35, 2049);
    emit(fifo_fd, 3, 0x36, 2049);
    emit(fifo_fd, 0, 0, 0);
    usleep(50000);
    assert(g_ev_count == 0);

    /* Stale/mismatched handle cannot grant focus. */
    assert(aap_send_stream_focus_state(&bogus_handle, 0x0a00u, 0x0907u, 0) == 0);

    /* Gain video focus (0x0a00, 0x0907) while finger 10 is still down: move still suppressed! */
    assert(aap_send_stream_focus_state(&handle, 0x0a00u, 0x0907u, 0) == 0);
    emit(fifo_fd, 3, 0x35, 2100);
    emit(fifo_fd, 0, 0, 0);
    /* Lift finger 10 -> clears wait_release, still 0 events sent. */
    emit(fifo_fd, 3, 0x39, -1);
    emit(fifo_fd, 0, 0, 0);
    usleep(50000);
    assert(g_ev_count == 0);

    /* 4. Clean 1-finger tap + drag + 2-finger pinch with tracking_id >= 32 (pointer_id must use slot 0..9 <= 31!). */
    emit(fifo_fd, 3, 0x2f, 0);
    emit(fifo_fd, 3, 0x39, 40); /* > 31! */
    emit(fifo_fd, 3, 0x35, 2049);
    emit(fifo_fd, 3, 0x36, 2049);
    emit(fifo_fd, 0, 0, 0);
    wait_events(1);
    assert(g_events[0].device_type == 1 && g_events[0].action == 1 && g_events[0].finger_count == 1);
    assert(g_events[0].x[0] == 399 && g_events[0].y[0] == 239 && g_events[0].pointer_id[0] == 0);

    /* Drag finger 0 to (4099, 0) -> (799, 0) */
    emit(fifo_fd, 3, 0x35, 4099);
    emit(fifo_fd, 3, 0x36, 0);
    emit(fifo_fd, 0, 0, 0);
    wait_events(2);
    assert(g_events[1].action == 3 && g_events[1].finger_count == 1);
    assert(g_events[1].x[0] == 799 && g_events[1].y[0] == 0 && g_events[1].pointer_id[0] == 0);

    /* Duplicate PROJECTED (1 -> 1) focus notification mid-drag must NOT stall MOVE or orphan UP! */
    assert(aap_send_stream_focus_state(&handle, 0x0a00u, 0x0907u, 1) == 0);
    emit(fifo_fd, 3, 0x35, 3000);
    emit(fifo_fd, 0, 0, 0);
    wait_events(3);
    assert(g_events[2].action == 3 && g_events[2].finger_count == 1);

    /* Second finger (slot 1, tracking_id 41) lands at (0, 4099) + simultaneous move on slot 0! */
    emit(fifo_fd, 3, 0x2f, 0);
    emit(fifo_fd, 3, 0x35, 2049);
    emit(fifo_fd, 3, 0x2f, 1);
    emit(fifo_fd, 3, 0x39, 41);
    emit(fifo_fd, 3, 0x35, 0);
    emit(fifo_fd, 3, 0x36, 4099);
    emit(fifo_fd, 0, 0, 0);
    wait_events(5); /* PTR_DOWN + MOVE */
    assert(g_events[3].action == 4 && g_events[3].finger_count == 2 && g_events[3].action_index == 1);
    assert(g_events[3].x[1] == 0 && g_events[3].y[1] == 479 && g_events[3].pointer_id[1] == 1);
    assert(g_events[4].action == 3 && g_events[4].finger_count == 2 && g_events[4].x[0] == 399);

    /* Stale/mismatched handle cannot drop focus or release active pointers. */
    assert(aap_send_stream_focus_state(&bogus_handle, 0x0a00u, 0x0908u, 0) == 0);
    assert(aap_stop_session(&bogus_handle) == 0);
    assert(aap_destroy_session(&bogus_handle) == 0);
    assert(g_ev_count == 5);

    /* 5. Focus loss mid-gesture (2 fingers down) immediately synthesizes PTR_UP + UP before returning! */
    assert(aap_send_stream_focus_state(&handle, 0x0a00u, 0x0908u, 0) == 0);
    wait_events(7);
    assert(g_events[5].action == 5 && g_events[5].finger_count == 2 && g_events[5].action_index == 1);
    assert(g_events[6].action == 2 && g_events[6].finger_count == 1 && g_events[6].action_index == 0);

    /* Lift both fingers while unfocused, then regain focus (0 -> 1 -> 0 -> 1 idle bounce).
     * Next fresh tap MUST NOT be swallowed! */
    emit(fifo_fd, 3, 0x2f, 0);
    emit(fifo_fd, 3, 0x39, -1);
    emit(fifo_fd, 3, 0x2f, 1);
    emit(fifo_fd, 3, 0x39, -1);
    emit(fifo_fd, 0, 0, 0);
    usleep(50000);
    assert(aap_send_stream_focus_state(&handle, 0x0a00u, 0x0907u, 0) == 0);
    assert(aap_send_stream_focus_state(&handle, 0x0a00u, 0x0909u, 0) == 0);
    assert(aap_send_stream_focus_state(&handle, 0x0a00u, 0x0907u, 0) == 0);

    reset_events();
    emit(fifo_fd, 3, 0x2f, 0);
    emit(fifo_fd, 3, 0x39, 50);
    emit(fifo_fd, 3, 0x35, 1025);
    emit(fifo_fd, 3, 0x36, 1025);
    emit(fifo_fd, 0, 0, 0);
    wait_events(1);
    assert(g_events[0].action == 1 && g_events[0].finger_count == 1 && g_events[0].pointer_id[0] == 0);

    /* 6. SYN_DROPPED while finger is down: immediately releases active pointer (UP),
     *    ignores trailing partial events up to and including the next SYN_REPORT,
     *    then cleanly delivers the next fresh tap! */
    emit(fifo_fd, 0, 3, 0);      /* SYN_DROPPED */
    emit(fifo_fd, 3, 0x35, 3000); /* trailing partial event before SYN_REPORT: must be ignored! */
    emit(fifo_fd, 0, 0, 0);      /* SYN_REPORT closing the drop */
    wait_events(2);
    assert(g_events[1].action == 2 && g_events[1].finger_count == 1);
    usleep(50000);
    assert(g_ev_count == 2);

    /* Fresh tap after SYN_DROPPED works cleanly. */
    emit(fifo_fd, 3, 0x2f, 0);
    emit(fifo_fd, 3, 0x39, 51);
    emit(fifo_fd, 3, 0x35, 2049);
    emit(fifo_fd, 3, 0x36, 2049);
    emit(fifo_fd, 0, 0, 0);
    wait_events(3);
    assert(g_events[2].action == 1 && g_events[2].finger_count == 1);
    emit(fifo_fd, 3, 0x39, -1);
    emit(fifo_fd, 0, 0, 0);
    wait_events(4);
    assert(g_events[3].action == 2);

    /* 7. Re-session (aap_create_session without prior destroy) restarts reader cleanly
     *    and single-touch fallback (ABS_X/ABS_Y/BTN_TOUCH without ABS_MT_*) works. */
    close(fifo_fd);
    fifo_fd = make_touch_pipe();
    assert(aap_create_session(g_xml_in, NULL, NULL, &handle) == 0);
    assert(aap_send_stream_focus_state(&handle, 0x0a00u, 0x0907u, 0) == 0);
    reset_events();
    emit(fifo_fd, 3, 0x00, 2049); /* ABS_X */
    emit(fifo_fd, 3, 0x01, 2049); /* ABS_Y */
    emit(fifo_fd, 1, 0x14a, 1);   /* BTN_TOUCH=1 */
    emit(fifo_fd, 0, 0, 0);
    wait_events(1);
    assert(g_events[0].action == 1 && g_events[0].x[0] == 399 && g_events[0].y[0] == 239 && g_events[0].pointer_id[0] == 0);
    /* SYN_DROPPED in single-touch mode must release pointer AND clear st_down so next SYN_REPORT does not phantom-DOWN. */
    emit(fifo_fd, 0, 3, 0);
    emit(fifo_fd, 0, 0, 0);
    wait_events(2);
    assert(g_events[1].action == 2);
    emit(fifo_fd, 3, 0x00, 1000);
    emit(fifo_fd, 0, 0, 0);
    usleep(50000);
    assert(g_ev_count == 2);

    /* 8. ev_fd EOF (e.g. devices restart) releases active pointer & re-opens FIFO cleanly! */
    emit(fifo_fd, 3, 0x00, 2049);
    emit(fifo_fd, 3, 0x01, 2049);
    emit(fifo_fd, 1, 0x14a, 1);
    emit(fifo_fd, 0, 0, 0);
    wait_events(3);
    assert(g_events[2].action == 1);
    close(fifo_fd); /* triggers EOF on reader */
    wait_events(4);
    assert(g_events[3].action == 2);
    fifo_fd = make_touch_pipe();
    emit(fifo_fd, 3, 0x2f, 0);
    emit(fifo_fd, 3, 0x39, 60);
    emit(fifo_fd, 3, 0x35, 2049);
    emit(fifo_fd, 3, 0x36, 2049);
    emit(fifo_fd, 0, 0, 0);
    wait_events(5);
    assert(g_events[4].action == 1);

    /* 9. Duplicate blmjciaapa.so TUI aap_send_touch_input calls for active session are suppressed;
     *    non-owned handles pass through cleanly. */
    {
        test_aap_touch_t dup = {0};
        dup.device_type = 1;
        dup.finger_count = 1;
        dup.action = 1;
        int before = g_ev_count;
        assert(aap_send_touch_input(&handle, &dup) == 0);
        assert(g_ev_count == before);
        uintptr_t other_handle = 0x9999u;
        assert(aap_send_touch_input(&other_handle, &dup) == 0);
        assert(g_ev_count == before + 1);
    }

    /* 9b. Gesture starting on slot 1 -> adding slot 0 allocates pointer_id 0 then 1 (never 1 then 0),
     *     preventing aap_service's pointer_id[i] - g_first_pointer_id underflow! */
    emit(fifo_fd, 3, 0x2f, 0);
    emit(fifo_fd, 3, 0x39, -1);
    emit(fifo_fd, 0, 0, 0);
    wait_events(7); /* UP for slot 0 from step 8 */
    reset_events();
    /* Press slot 1 first -> must get pointer_id[0] == 0 on ACTION_DOWN. */
    emit(fifo_fd, 3, 0x2f, 1);
    emit(fifo_fd, 3, 0x39, 71);
    emit(fifo_fd, 3, 0x35, 1000);
    emit(fifo_fd, 3, 0x36, 1000);
    emit(fifo_fd, 0, 0, 0);
    wait_events(1);
    assert(g_events[0].action == 1 && g_events[0].finger_count == 1 && g_events[0].pointer_id[0] == 0);
    /* Press slot 0 second -> must get pointer_id == 1 on ACTION_POINTER_DOWN (with slot 1 still 0). */
    emit(fifo_fd, 3, 0x2f, 0);
    emit(fifo_fd, 3, 0x39, 72);
    emit(fifo_fd, 3, 0x35, 3000);
    emit(fifo_fd, 3, 0x36, 3000);
    emit(fifo_fd, 0, 0, 0);
    wait_events(2);
    assert(g_events[1].action == 4 && g_events[1].finger_count == 2);
    assert(g_events[1].pointer_id[0] == 0 && g_events[1].pointer_id[1] == 1);
    assert(g_events[1].action_index == 1);
    /* Move slot 0 -> slot 0 keeps pid 1, slot 1 keeps pid 0 (sorted by slot). */
    emit(fifo_fd, 3, 0x2f, 0);
    emit(fifo_fd, 3, 0x35, 3200);
    emit(fifo_fd, 0, 0, 0);
    wait_events(3);
    assert(g_events[2].action == 3 && g_events[2].finger_count == 2);
    assert(g_events[2].pointer_id[0] == 1 && g_events[2].pointer_id[1] == 0);
    /* Lift slot 1 -> PTR_UP at index 1 (pid 0), leaving slot 0 (pid 1). */
    emit(fifo_fd, 3, 0x2f, 1);
    emit(fifo_fd, 3, 0x39, -1);
    emit(fifo_fd, 0, 0, 0);
    wait_events(4);
    assert(g_events[3].action == 5 && g_events[3].finger_count == 2);
    assert(g_events[3].action_index == 1 && g_events[3].pointer_id[1] == 0);

    /* 9c. Clean stop + destroy teardown releases remaining active pointer (pid 1) and joins reader thread. */
    assert(aap_stop_session(&handle) == 0);
    wait_events(5);
    assert(g_events[4].action == 2 && g_events[4].finger_count == 1 && g_events[4].pointer_id[0] == 1);
    assert(aap_destroy_session(&handle) == 0);
    close(fifo_fd);

    /* 10. XML fail-closed paths: disallowed path, already-patched, missing <input_devices>, oversized XML. */
    char other_xml[256];
    snprintf(other_xml, sizeof(other_xml), "%s/other.xml", argv[1]);
    write_file_str(other_xml, "<aap_attributes><input_devices/></aap_attributes>\n");
    assert(aap_create_session(other_xml, NULL, NULL, &handle) == 0);
    assert(strcmp(g_seen_xml, other_xml) == 0);
    assert(aap_destroy_session(&handle) == 0);

    write_file_str(g_xml_in, "<aap_attributes><input_devices><touch_screen/></input_devices></aap_attributes>\n");
    assert(aap_create_session(g_xml_in, NULL, NULL, &handle) == 0);
    assert(strcmp(g_seen_xml, g_xml_in) == 0);
    assert(aap_destroy_session(&handle) == 0);

    write_file_str(g_xml_in, "<aap_attributes><no_devices/></aap_attributes>\n");
    assert(aap_create_session(g_xml_in, NULL, NULL, &handle) == 0);
    assert(strcmp(g_seen_xml, g_xml_in) == 0);
    assert(aap_destroy_session(&handle) == 0);

    char big[9000];
    memset(big, ' ', sizeof(big) - 1);
    big[sizeof(big) - 1] = 0;
    memcpy(big, "<input_devices>", 15);
    write_file_str(g_xml_in, big);
    assert(aap_create_session(g_xml_in, NULL, NULL, &handle) == 0);
    assert(strcmp(g_seen_xml, g_xml_in) == 0);
    assert(aap_destroy_session(&handle) == 0);

    puts("AA_TOUCH_HOST_OK");
    return 0;
}
"""
        )
        exe = self.folder / "aa_touch_host"
        cmd = [
            "clang",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-DOC_AA_TOUCH_HOST_TEST",
            "-fsanitize=address,undefined",
            str(ROOT / "cmu/features/aa/touch.c"),
            str(harness),
            "-pthread",
            "-o",
            str(exe),
        ]
        if sys.platform == "darwin":
            cmd.append("-fno-omit-frame-pointer")
        subprocess.run(cmd, check=True, capture_output=True, timeout=30)
        res = subprocess.run(
            [str(exe), str(self.folder)],
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(res.stdout.strip(), "AA_TOUCH_HOST_OK")

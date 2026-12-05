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
LLD = shutil.which("ld.lld") or next(
    (p for p in ("/opt/homebrew/opt/lld/bin/ld.lld",) if Path(p).exists()),
    None,
)


class AATouchInterposer(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name).resolve()

    @unittest.skipUnless(READELF and LLD, "LLVM tools required")
    def test_release_elf_layout_and_zero_relcount(self):
        subprocess.run(
            ["make", "release", "OUT=" + str(self.folder / "build")],
            cwd=ROOT,
            check=True,
            capture_output=True,
            timeout=45,
        )
        folder = self.folder / "build"
        shim = folder / "aa.so"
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
                "libjcidbus.so",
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
                "JCIDBUS_add_boolean_param",
                "JCIDBUS_signal_create",
                "JCIDBUS_signal_free",
                "JCIDBUS_signal_send",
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
                "bind",
                "clock_gettime",
                "close",
                "dbus_connection_close",
                "dbus_connection_get_is_connected",
                "dbus_connection_get_unix_fd",
                "dbus_connection_has_messages_to_send",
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
                "dbus_message_get_type",
                "dbus_message_is_method_call",
                "dbus_message_is_signal",
                "dbus_message_iter_abandon_container",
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
                "pthread_attr_destroy",
                "pthread_attr_init",
                "pthread_attr_setdetachstate",
                "pthread_attr_setstacksize",
                "pthread_create",
                "pthread_equal",
                "pthread_join",
                "pthread_mutex_init",
                "pthread_mutex_lock",
                "pthread_mutex_unlock",
                "pthread_self",
                "read",
                "recv",
                "rename",
                "sendto",
                "socket",
                "syscall",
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
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

typedef struct {
    uint32_t tv_sec;
    uint32_t tv_usec;
    uint16_t type;
    uint16_t code;
    int32_t value;
} test_ev_t;

typedef struct oc_aap_touch_event {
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
extern uint32_t oc_test_touch_dispatched(void);
extern int oc_aa_parse_dirent64_buf(const uint8_t *buf, size_t limit,
                                    int (*cb)(const char *, void *), void *ctx);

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

static int g_mock_ioctl_mode = 0; /* 0: ENOTTY, 1: all-zero ABS_MT_SLOT (3.0.35 ST), 2: MT + BTN_TOUCH=1 (no MTSLOTS) */

int mock_ioctl(int fd, unsigned long req, void *arg) {
    (void)fd;
    if (g_mock_ioctl_mode == 1) {
        if (req == 0x8018456fu) { /* EVIOCGABS(ABS_MT_SLOT) */
            memset(arg, 0, 24);
            return 0;
        }
        return -1;
    }
    if (g_mock_ioctl_mode == 2) {
        if (req == 0x8018456fu) { /* EVIOCGABS(ABS_MT_SLOT) */
            int32_t *ai = (int32_t *)arg;
            memset(ai, 0, 24);
            ai[2] = 9; /* maximum = 9 */
            return 0;
        }
        if (req == 0x80404518u) { /* EVIOCGKEY(64) with BTN_TOUCH (0x14a) set */
            uint8_t *kb = (uint8_t *)arg;
            memset(kb, 0, 64);
            kb[0x14a >> 3] = (uint8_t)(1u << (0x14a & 7));
            return 0;
        }
        return -1; /* EVIOCGMTSLOTS unsupported (Linux 3.0.35) */
    }
    return -1;
}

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

static int g_create_calls;
static char g_require_file[256];

int mock_aap_create_session(const char *xml, void *a1, void *cbs, void *handle_out) {
    (void)a1; (void)cbs;
    ++g_create_calls;
    if (g_require_file[0]) {
        int fd = open(g_require_file, O_RDONLY);
        assert(fd >= 0);
        close(fd);
    }
    snprintf(g_seen_xml, sizeof(g_seen_xml), "%s", xml ? xml : "");
    if (g_create_rc != 0) return g_create_rc;
    if (handle_out) *(uintptr_t *)handle_out = 0x12345678u;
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

static void wait_dispatched(uint32_t want, int line) {
    for (int i = 0; i < 4000; ++i) {
        if (oc_test_touch_dispatched() >= want) return;
        usleep(1000);
    }
    fprintf(stderr, "line %d: expected dispatched >= %u, got %u\n",
            line, want, oc_test_touch_dispatched());
    assert(0);
}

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

static void *delayed_thread_100_fn(void *arg) {
    const char *path = (const char *)arg;
    usleep(80000);
    write_file_str(path, "THREAD_100\n");
    return NULL;
}

static void mk_dir_ok(const char *path) {
    assert(mkdir(path, 0700) == 0);
}

typedef struct {
    int count;
    char last[32];
    const char *match;
} dirent_cb_ctx_t;

static int test_dirent_cb(const char *name, void *arg) {
    dirent_cb_ctx_t *c = (dirent_cb_ctx_t *)arg;
    ++c->count;
    snprintf(c->last, sizeof(c->last), "%s", name);
    return c->match && strcmp(name, c->match) == 0;
}

static size_t append_dirent64(uint8_t *buf, size_t pos, size_t cap,
                              const char *name, int add_nul) {
    size_t nlen = strlen(name) + (add_nul ? 1u : 0u);
    size_t reclen = (19u + nlen + 7u) & ~7u;
    assert(pos + reclen <= cap);
    memset(buf + pos, 0, reclen);
    buf[pos + 16u] = (uint8_t)(reclen & 0xffu);
    buf[pos + 17u] = (uint8_t)((reclen >> 8) & 0xffu);
    memcpy(buf + pos + 19u, name, strlen(name));
    if (!add_nul) {
        /* Fill trailing padding with non-NUL bytes to simulate missing NUL. */
        memset(buf + pos + 19u + strlen(name), '9', reclen - 19u - strlen(name));
    }
    return pos + reclen;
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
    wait_dispatched(1u, __LINE__);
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
    wait_dispatched(3u, __LINE__);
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

    /* Second finger (slot 1, tracking_id 41) lands at (0, 4099) + simultaneous move on slot 0:
     * atomic PTR_DOWN carries fresh coordinates for BOTH fingers with no redundant 0 ms MOVE! */
    emit(fifo_fd, 3, 0x2f, 0);
    emit(fifo_fd, 3, 0x35, 2049);
    emit(fifo_fd, 3, 0x2f, 1);
    emit(fifo_fd, 3, 0x39, 41);
    emit(fifo_fd, 3, 0x35, 0);
    emit(fifo_fd, 3, 0x36, 4099);
    emit(fifo_fd, 0, 0, 0);
    wait_events(4); /* atomic PTR_DOWN with fresh slot 0 + slot 1 coords */
    assert(g_events[3].action == 4 && g_events[3].finger_count == 2 && g_events[3].action_index == 1);
    assert(g_events[3].x[0] == 399 && g_events[3].y[0] == 0 && g_events[3].pointer_id[0] == 0);
    assert(g_events[3].x[1] == 0 && g_events[3].y[1] == 479 && g_events[3].pointer_id[1] == 1);

    /* Stale/mismatched handle cannot drop focus or release active pointers. */
    assert(aap_send_stream_focus_state(&bogus_handle, 0x0a00u, 0x0908u, 0) == 0);
    assert(aap_stop_session(&bogus_handle) == 0);
    assert(aap_destroy_session(&bogus_handle) == 0);
    assert(g_ev_count == 4);

    /* 5. Focus loss mid-gesture (2 fingers down) immediately synthesizes PTR_UP + UP before returning! */
    assert(aap_send_stream_focus_state(&handle, 0x0a00u, 0x0908u, 0) == 0);
    wait_events(6);
    assert(g_events[4].action == 5 && g_events[4].finger_count == 2 && g_events[4].action_index == 1);
    assert(g_events[5].action == 2 && g_events[5].finger_count == 1 && g_events[5].action_index == 0);

    /* Lift both fingers while unfocused, then regain focus (0 -> 1 -> 0 -> 1 idle bounce).
     * Next fresh tap MUST NOT be swallowed! */
    wait_dispatched(7u, __LINE__);
    emit(fifo_fd, 3, 0x2f, 0);
    emit(fifo_fd, 3, 0x39, -1);
    emit(fifo_fd, 3, 0x2f, 1);
    emit(fifo_fd, 3, 0x39, -1);
    emit(fifo_fd, 0, 0, 0);
    wait_dispatched(8u, __LINE__);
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

    /* 9c. Fresh coords on normal UP lift, prev coords preserved on same-slot ID swap,
     *     and evdev-buffer pure-MOVE backlog collapse in a single read() batch. */
    emit(fifo_fd, 3, 0x2f, 0);
    emit(fifo_fd, 3, 0x35, 3400); /* final X update in same SYN_REPORT as lift */
    emit(fifo_fd, 3, 0x39, -1);
    emit(fifo_fd, 0, 0, 0);
    wait_events(5);
    assert(g_events[4].action == 2 && g_events[4].finger_count == 1 && g_events[4].x[0] == 663);

    reset_events();
    /* Press slot 0 at (1025, 1025), then replace tracking_id in same slot at (3075, 3075):
     * UP must carry old (200, 120), DOWN must carry new (600, 360). */
    emit(fifo_fd, 3, 0x2f, 0);
    emit(fifo_fd, 3, 0x39, 80);
    emit(fifo_fd, 3, 0x35, 1025);
    emit(fifo_fd, 3, 0x36, 1025);
    emit(fifo_fd, 0, 0, 0);
    wait_events(1);
    emit(fifo_fd, 3, 0x39, 81);
    emit(fifo_fd, 3, 0x35, 3075);
    emit(fifo_fd, 3, 0x36, 3075);
    emit(fifo_fd, 0, 0, 0);
    wait_events(3);
    assert(g_events[1].action == 2 && g_events[1].x[0] == 200 && g_events[1].y[0] == 120);
    assert(g_events[2].action == 1 && g_events[2].x[0] == 600 && g_events[2].y[0] == 360);

    /* Write 3 back-to-back pure-MOVE frames in one atomic pipe write: must collapse to 1 MOVE! */
    {
        test_ev_t batch[6] = {
            {0, 0, 3, 0x35, 2049}, {0, 0, 0, 0, 0},
            {0, 0, 3, 0x35, 2500}, {0, 0, 0, 0, 0},
            {0, 0, 3, 0x35, 3587}, {0, 0, 0, 0, 0},
        };
        assert(write(fifo_fd, batch, sizeof(batch)) == (ssize_t)sizeof(batch));
    }
    wait_events(4);
    usleep(30000);
    assert(g_ev_count == 4);
    assert(g_events[3].action == 3 && g_events[3].x[0] == 700);

    /* Write 2 pure-MOVE frames + UP in one atomic pipe write: collapses MOVEs to 1 + emits UP! */
    {
        test_ev_t batch[6] = {
            {0, 0, 3, 0x35, 3700}, {0, 0, 0, 0, 0},
            {0, 0, 3, 0x35, 4099}, {0, 0, 0, 0, 0},
            {0, 0, 3, 0x39, -1},   {0, 0, 0, 0, 0},
        };
        assert(write(fifo_fd, batch, sizeof(batch)) == (ssize_t)sizeof(batch));
    }
    wait_events(6);
    assert(g_events[4].action == 3 && g_events[4].x[0] == 799);
    assert(g_events[5].action == 2 && g_events[5].x[0] == 799);

    /* 9c2. Two-finger pure-MOVE batch collapse + simultaneous PTR_UP with surviving-finger move. */
    reset_events();
    emit(fifo_fd, 3, 0x2f, 0);
    emit(fifo_fd, 3, 0x39, 90);
    emit(fifo_fd, 3, 0x35, 1025);
    emit(fifo_fd, 3, 0x36, 1025);
    emit(fifo_fd, 0, 0, 0);
    wait_events(1);
    emit(fifo_fd, 3, 0x2f, 1);
    emit(fifo_fd, 3, 0x39, 91);
    emit(fifo_fd, 3, 0x35, 3075);
    emit(fifo_fd, 3, 0x36, 3075);
    emit(fifo_fd, 0, 0, 0);
    wait_events(2);
    {
        /* 2 back-to-back 2-finger MOVEs in one atomic batch -> collapse to 1 MOVE! */
        test_ev_t batch[8] = {
            {0, 0, 3, 0x2f, 0}, {0, 0, 3, 0x35, 1500}, {0, 0, 0, 0, 0},
            {0, 0, 3, 0x2f, 0}, {0, 0, 3, 0x35, 2049}, {0, 0, 3, 0x2f, 1}, {0, 0, 3, 0x35, 3587}, {0, 0, 0, 0, 0},
        };
        assert(write(fifo_fd, batch, sizeof(batch)) == (ssize_t)sizeof(batch));
    }
    wait_events(3);
    usleep(30000);
    assert(g_ev_count == 3);
    assert(g_events[2].action == 3 && g_events[2].finger_count == 2 &&
           g_events[2].x[0] == 399 && g_events[2].x[1] == 700);
    /* Lift slot 1 while slot 0 moves in the same SYN_REPORT: atomic PTR_UP carries fresh slot 0 X=500! */
    emit(fifo_fd, 3, 0x2f, 0);
    emit(fifo_fd, 3, 0x35, 2562);
    emit(fifo_fd, 3, 0x2f, 1);
    emit(fifo_fd, 3, 0x39, -1);
    emit(fifo_fd, 0, 0, 0);
    wait_events(4);
    usleep(30000);
    assert(g_ev_count == 4);
    assert(g_events[3].action == 5 && g_events[3].finger_count == 2 &&
           g_events[3].action_index == 1 && g_events[3].x[0] == 500);

    /* 9c3. Pure-MOVE followed by SYN_DROPPED in the same read() batch: discards stale MOVE, releases active finger. */
    {
        test_ev_t batch[6] = {
            {0, 0, 3, 0x2f, 0}, {0, 0, 3, 0x35, 3075}, {0, 0, 0, 0, 0},
            {0, 0, 0, 3, 0},    /* SYN_DROPPED */
            {0, 0, 0, 0, 0},    /* SYN_REPORT exits in_drop */
            {0, 0, 3, 0x39, -1},
        };
        assert(write(fifo_fd, batch, sizeof(batch)) == (ssize_t)sizeof(batch));
    }
    wait_events(5);
    usleep(30000);
    assert(g_ev_count == 5);
    /* Event 4 must be UP at pre-drop X=500 (stale MOVE at X=600 was discarded on SYN_DROPPED). */
    assert(g_events[4].action == 2 && g_events[4].finger_count == 1 && g_events[4].x[0] == 500);

    /* Re-press slot 0 (pid 0) so step 9d verifies clean stop + destroy teardown release. */
    emit(fifo_fd, 3, 0x2f, 0);
    emit(fifo_fd, 3, 0x39, 82);
    emit(fifo_fd, 3, 0x35, 2049);
    emit(fifo_fd, 3, 0x36, 2049);
    emit(fifo_fd, 0, 0, 0);
    wait_events(6);

    /* 9d. Clean stop + destroy teardown releases remaining active pointer and joins reader thread. */
    assert(aap_stop_session(&handle) == 0);
    wait_events(7);
    assert(g_events[6].action == 2 && g_events[6].finger_count == 1 && g_events[6].pointer_id[0] == 0);
    assert(aap_destroy_session(&handle) == 0);
    close(fifo_fd);

    /* 9e. Linux 3.0.35 mt_sync_kernel ioctl coverage:
     *     (a) all-zero EVIOCGABS(ABS_MT_SLOT) (maximum==0) must NOT misclassify ST device as MT;
     *     (b) EVIOCGKEY(BTN_TOUCH=1) without EVIOCGMTSLOTS holds wait_btn_up across a partial MT lift
     *         until BTN_TOUCH=0 arrives. */
    reset_events();
    g_mock_ioctl_mode = 1;
    fifo_fd = make_touch_pipe();
    assert(aap_create_session(g_xml_in, NULL, NULL, &handle) == 0);
    assert(aap_send_stream_focus_state(&handle, 0x0a00u, 0x0907u, 0) == 0);
    emit(fifo_fd, 3, 0x00, 2049); /* ABS_X */
    emit(fifo_fd, 3, 0x01, 2049); /* ABS_Y */
    emit(fifo_fd, 1, 0x14a, 1);   /* BTN_TOUCH=1 */
    emit(fifo_fd, 0, 0, 0);
    wait_events(1);
    assert(g_events[0].action == 1 && g_events[0].x[0] == 399 && g_events[0].y[0] == 239);
    emit(fifo_fd, 1, 0x14a, 0);
    emit(fifo_fd, 0, 0, 0);
    wait_events(2);
    assert(g_events[1].action == 2);
    assert(aap_stop_session(&handle) == 0);
    assert(aap_destroy_session(&handle) == 0);
    close(fifo_fd);

    reset_events();
    g_mock_ioctl_mode = 2;
    fifo_fd = make_touch_pipe();
    assert(aap_create_session(g_xml_in, NULL, NULL, &handle) == 0);
    assert(aap_send_stream_focus_state(&handle, 0x0a00u, 0x0907u, 0) == 0);
    /* Partial MT lift (slot 1 -> -1) while BTN_TOUCH is still 1 must NOT clear wait_btn_up! */
    uint32_t d_btn = oc_test_touch_dispatched();
    emit(fifo_fd, 3, 0x2f, 1);
    emit(fifo_fd, 3, 0x39, -1);
    emit(fifo_fd, 0, 0, 0);
    emit(fifo_fd, 3, 0x2f, 0);
    emit(fifo_fd, 3, 0x39, 95);
    emit(fifo_fd, 3, 0x35, 1025);
    emit(fifo_fd, 3, 0x36, 1025);
    emit(fifo_fd, 0, 0, 0);
    wait_dispatched(d_btn + 2u, __LINE__);
    assert(g_ev_count == 0);
    /* BTN_TOUCH=0 clears wait_btn_up; next fresh finger tap is delivered cleanly. */
    emit(fifo_fd, 3, 0x2f, 0);
    emit(fifo_fd, 3, 0x39, -1);
    emit(fifo_fd, 1, 0x14a, 0);
    emit(fifo_fd, 0, 0, 0);
    emit(fifo_fd, 3, 0x2f, 0);
    emit(fifo_fd, 3, 0x39, 96);
    emit(fifo_fd, 3, 0x35, 3075);
    emit(fifo_fd, 3, 0x36, 3075);
    emit(fifo_fd, 1, 0x14a, 1);
    emit(fifo_fd, 0, 0, 0);
    wait_events(1);
    assert(g_events[0].action == 1 && g_events[0].x[0] == 600 && g_events[0].y[0] == 360);
    assert(aap_stop_session(&handle) == 0);
    wait_events(2);
    assert(aap_destroy_session(&handle) == 0);
    close(fifo_fd);
    g_mock_ioctl_mode = 0;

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

    /* 11. aap_service startup IPC race guard: wait for THREAD_100 + dirent64 parser tests. */
    char fake_proc[256], p_other[256], p_other_task[256], p_other_tid[256];
    char p_aap[256], p_aap_task[256], p_aap_tid[256], p_aap_comm[256], p_t100_comm[256];
    snprintf(fake_proc, sizeof(fake_proc), "%s/fake_proc", argv[1]);
    mk_dir_ok(fake_proc);
    /* Wrong process with THREAD_100 must NOT satisfy the readiness check. */
    snprintf(p_other, sizeof(p_other), "%s/100", fake_proc);
    snprintf(p_other_task, sizeof(p_other_task), "%s/task", p_other);
    snprintf(p_other_tid, sizeof(p_other_tid), "%s/101", p_other_task);
    mk_dir_ok(p_other);
    mk_dir_ok(p_other_task);
    mk_dir_ok(p_other_tid);
    snprintf(p_aap_comm, sizeof(p_aap_comm), "%s/comm", p_other);
    write_file_str(p_aap_comm, "other_proc\n");
    snprintf(p_t100_comm, sizeof(p_t100_comm), "%s/comm", p_other_tid);
    write_file_str(p_t100_comm, "THREAD_100\n");

    /* Real aap_service process exists, but THREAD_100 has not spawned yet (mid-IPC_RMID race). */
    snprintf(p_aap, sizeof(p_aap), "%s/200", fake_proc);
    snprintf(p_aap_task, sizeof(p_aap_task), "%s/task", p_aap);
    snprintf(p_aap_tid, sizeof(p_aap_tid), "%s/205", p_aap_task);
    mk_dir_ok(p_aap);
    mk_dir_ok(p_aap_task);
    mk_dir_ok(p_aap_tid);
    snprintf(p_aap_comm, sizeof(p_aap_comm), "%s/comm", p_aap);
    write_file_str(p_aap_comm, "aap_service\n");
    snprintf(p_t100_comm, sizeof(p_t100_comm), "%s/comm", p_aap_tid);

    assert(setenv("OC_AA_TEST_PROC_ROOT", fake_proc, 1) == 0);
    assert(setenv("OC_AA_TEST_AAP_WAIT_MS", "150", 1) == 0);

    /* 11a. Absent THREAD_100 times out cleanly without hanging and forwards once. */
    g_create_calls = 0;
    g_create_rc = 0x106;
    g_require_file[0] = '\0';
    assert(aap_create_session(other_xml, NULL, NULL, &handle) == 0x106);
    assert(g_create_calls == 1);
    g_create_rc = 0;

    /* 11b. handle_out == NULL must NOT wait for aap_service readiness. */
    assert(setenv("OC_AA_TEST_AAP_WAIT_MS", "5000", 1) == 0);
    struct timespec t_null0, t_null1;
    assert(clock_gettime(CLOCK_MONOTONIC, &t_null0) == 0);
    g_create_calls = 0;
    g_create_rc = 0x101;
    assert(aap_create_session(other_xml, NULL, NULL, NULL) == 0x101);
    assert(clock_gettime(CLOCK_MONOTONIC, &t_null1) == 0);
    assert(g_create_calls == 1);
    long null_ms = (t_null1.tv_sec - t_null0.tv_sec) * 1000L +
                   (t_null1.tv_nsec - t_null0.tv_nsec) / 1000000L;
    assert(null_ms < 500L);
    g_create_rc = 0;

    /* 11c. Delayed THREAD_100 creation (80 ms): aap_create_session MUST wait until THREAD_100 exists. */
    assert(setenv("OC_AA_TEST_AAP_WAIT_MS", "1500", 1) == 0);
    g_create_calls = 0;
    snprintf(g_require_file, sizeof(g_require_file), "%s", p_t100_comm);
    pthread_t spawn_thr;
    assert(pthread_create(&spawn_thr, NULL, delayed_thread_100_fn, p_t100_comm) == 0);
    assert(aap_create_session(other_xml, NULL, NULL, &handle) == 0);
    assert(pthread_join(spawn_thr, NULL) == 0);
    assert(g_create_calls == 1);
    assert(aap_destroy_session(&handle) == 0);

    /* 11d. OEM 0x106 is returned directly (no unverified blind retry). */
    g_create_calls = 0;
    g_create_rc = 0x106;
    assert(aap_create_session(other_xml, NULL, NULL, &handle) == 0x106);
    assert(g_create_calls == 1);
    g_create_rc = 0;
    g_require_file[0] = '\0';
    assert(unsetenv("OC_AA_TEST_PROC_ROOT") == 0);
    assert(unsetenv("OC_AA_TEST_AAP_WAIT_MS") == 0);

    /* 11e. Target linux_dirent64 parser under ASan+UBSan (valid, non-numeric, truncated, bad reclen, missing NUL, >15 digits). */
    uint8_t dbuf[256];
    size_t dpos = 0;
    dpos = append_dirent64(dbuf, dpos, sizeof(dbuf), ".", 1);
    dpos = append_dirent64(dbuf, dpos, sizeof(dbuf), "self", 1);
    dpos = append_dirent64(dbuf, dpos, sizeof(dbuf), "1234567890123456", 1); /* 16 digits: rejected */
    dpos = append_dirent64(dbuf, dpos, sizeof(dbuf), "2312", 1);
    dpos = append_dirent64(dbuf, dpos, sizeof(dbuf), "9999", 1);
    dirent_cb_ctx_t dctx = {0, "", "2312"};
    assert(oc_aa_parse_dirent64_buf(dbuf, dpos, test_dirent_cb, &dctx) == 1);
    assert(dctx.count == 1 && strcmp(dctx.last, "2312") == 0);

    /* Truncated trailing record must stop cleanly without OOB read. */
    memset(&dctx, 0, sizeof(dctx));
    assert(oc_aa_parse_dirent64_buf(dbuf, dpos - 3u, test_dirent_cb, &dctx) == 0);
    assert(dctx.count == 1 && strcmp(dctx.last, "2312") == 0);

    /* Malformed reclen == 0 or reclen < 20 must terminate immediately (no infinite loop). */
    uint8_t bad_reclen[32];
    memset(bad_reclen, 0, sizeof(bad_reclen));
    memset(&dctx, 0, sizeof(dctx));
    assert(oc_aa_parse_dirent64_buf(bad_reclen, sizeof(bad_reclen), test_dirent_cb, &dctx) == 0);
    assert(dctx.count == 0);
    bad_reclen[16] = 19;
    assert(oc_aa_parse_dirent64_buf(bad_reclen, sizeof(bad_reclen), test_dirent_cb, &dctx) == 0);
    assert(dctx.count == 0);

    /* Record without NUL terminator inside reclen - 19 must be ignored without OOB read. */
    uint8_t no_nul[64];
    size_t nn_pos = append_dirent64(no_nul, 0, sizeof(no_nul), "1234", 0);
    memset(&dctx, 0, sizeof(dctx));
    assert(oc_aa_parse_dirent64_buf(no_nul, nn_pos, test_dirent_cb, &dctx) == 0);
    assert(dctx.count == 0);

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
            "-fno-sanitize-recover=all",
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

    @unittest.skipUnless(shutil.which("clang"), "clang required")
    def test_host_touch_diag_atomic_counters_rate_limit_and_teardown(self):
        harness = self.folder / "diag_harness.c"
        harness.write_text(
            r"""
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

typedef struct {
    uint32_t tv_sec;
    uint32_t tv_usec;
    uint16_t type;
    uint16_t code;
    int32_t value;
} test_ev_t;

typedef struct oc_aap_touch_event {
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
extern void oc_test_touch_set_diag_paths(const char *path, const char *tmp_path);
extern uint32_t oc_test_touch_diag_writes(void);
extern uint32_t oc_test_touch_dispatched(void);
extern void oc_test_touch_advance_mono_ms(uint32_t delta_ms);
extern void oc_test_touch_freeze_mono(int freeze);
extern void oc_test_touch_reset_diag(void);
extern size_t oc_test_touch_format_max(char buf[512]);

static char g_xml_in[256];
static char g_xml_out[256];
static char g_xml_tmp[256];
static int g_create_rc = 0;

static pthread_mutex_t g_dev_mu = PTHREAD_MUTEX_INITIALIZER;
static int g_next_read_fd = -1;
static int g_open_ok_calls = 0;
static int g_open_err_calls = 0;
static int g_mock_ioctl_mode = 0;

static pthread_mutex_t g_ev_mu = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t g_ev_cv = PTHREAD_COND_INITIALIZER;
static int g_ev_count = 0;
static int g_touch_rc = 0;
static int g_touch_delay_ms = 0;
static uint32_t g_touch_fake_ms = 0;

static void set_mock_ioctl_mode(int mode) {
    pthread_mutex_lock(&g_dev_mu);
    g_mock_ioctl_mode = mode;
    pthread_mutex_unlock(&g_dev_mu);
}

int mock_ioctl(int fd, unsigned long req, void *arg) {
    (void)fd;
    pthread_mutex_lock(&g_dev_mu);
    int mode = g_mock_ioctl_mode;
    pthread_mutex_unlock(&g_dev_mu);
    if (mode == 2) {
        if (req == 0x8018456fu) {
            int32_t *ai = (int32_t *)arg;
            memset(ai, 0, 24);
            ai[2] = 9;
            return 0;
        }
        if (req == 0x80404518u) {
            uint8_t *kb = (uint8_t *)arg;
            memset(kb, 0, 64);
            kb[0x14a >> 3] = (uint8_t)(1u << (0x14a & 7));
            return 0;
        }
    }
    return -1;
}

int mock_open_touch_dev(void) {
    pthread_mutex_lock(&g_dev_mu);
    int fd = g_next_read_fd;
    g_next_read_fd = -1;
    if (fd >= 0) g_open_ok_calls++;
    else g_open_err_calls++;
    pthread_mutex_unlock(&g_dev_mu);
    return fd;
}
const char *mock_xml_out_path(void) { return g_xml_out; }
const char *mock_xml_tmp_path(void) { return g_xml_tmp; }
int mock_xml_in_allowed(const char *path) { return path && strcmp(path, g_xml_in) == 0; }

int mock_aap_create_session(const char *xml, void *a1, void *cbs, void *handle_out) {
    (void)xml; (void)a1; (void)cbs;
    if (g_create_rc != 0) return g_create_rc;
    if (handle_out) *(uintptr_t *)handle_out = 0x55aa1234u;
    return 0;
}
int mock_aap_stop_session(void *handle) { (void)handle; return 0; }
int mock_aap_destroy_session(void *handle) { (void)handle; return 0; }
int mock_aap_send_stream_focus_state(void *handle, uint32_t stype, uint32_t sstate, uint8_t u) {
    (void)handle; (void)stype; (void)sstate; (void)u;
    return 0;
}

static void sleep_ms(uint32_t ms) {
    struct timespec req, rem;
    req.tv_sec = (time_t)(ms / 1000u);
    req.tv_nsec = (long)(ms % 1000u) * 1000000L;
    while (nanosleep(&req, &rem) != 0 && errno == EINTR) {
        req = rem;
    }
}

int mock_aap_send_touch_input(void *handle, const test_aap_touch_t *evt) {
    (void)handle; (void)evt;
    pthread_mutex_lock(&g_ev_mu);
    int delay = g_touch_delay_ms;
    uint32_t fake_ms = g_touch_fake_ms;
    int rc = g_touch_rc;
    pthread_mutex_unlock(&g_ev_mu);
    if (fake_ms > 0u) oc_test_touch_advance_mono_ms(fake_ms);
    if (delay > 0) sleep_ms((uint32_t)delay);
    pthread_mutex_lock(&g_ev_mu);
    g_ev_count++;
    pthread_cond_broadcast(&g_ev_cv);
    pthread_mutex_unlock(&g_ev_mu);
    return rc;
}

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

static void emit(int fd, uint16_t type, uint16_t code, int32_t val) {
    test_ev_t e = {0, 0, type, code, val};
    assert(write(fd, &e, sizeof(e)) == (ssize_t)sizeof(e));
}

static void emit_events(int fd, const test_ev_t *evs, size_t n) {
    size_t bytes = n * sizeof(*evs);
    assert(write(fd, evs, bytes) == (ssize_t)bytes);
}

static void wait_ev_count(int want, int line) {
    struct timespec dl;
    assert(clock_gettime(CLOCK_REALTIME, &dl) == 0);
    dl.tv_sec += 4;
    pthread_mutex_lock(&g_ev_mu);
    while (g_ev_count < want) {
        int rc = pthread_cond_timedwait(&g_ev_cv, &g_ev_mu, &dl);
        if (rc != 0) {
            assert(rc == ETIMEDOUT);
            break;
        }
    }
    int cur = g_ev_count;
    pthread_mutex_unlock(&g_ev_mu);
    if (cur < want) {
        fprintf(stderr, "line %d: expected ev_count >= %d, got %d\n", line, want, cur);
        assert(0);
    }
}

static void wait_writes(uint32_t want, int line) {
    for (int i = 0; i < 2000; ++i) {
        if (oc_test_touch_diag_writes() >= want) return;
        usleep(2000);
    }
    fprintf(stderr, "line %d: expected diag_writes >= %u, got %u\n",
            line, want, oc_test_touch_diag_writes());
    assert(0);
}

static void wait_dispatched(uint32_t want, int line) {
    for (int i = 0; i < 4000; ++i) {
        if (oc_test_touch_dispatched() >= want) return;
        usleep(1000);
    }
    fprintf(stderr, "line %d: expected dispatched >= %u, got %u\n",
            line, want, oc_test_touch_dispatched());
    assert(0);
}

static void wait_open_ok(int want, int line) {
    int last = 0;
    for (int i = 0; i < 2000; ++i) {
        pthread_mutex_lock(&g_dev_mu);
        last = g_open_ok_calls;
        pthread_mutex_unlock(&g_dev_mu);
        if (last >= want) return;
        usleep(2000);
    }
    fprintf(stderr, "line %d: expected open_ok >= %d, got %d\n", line, want, last);
    assert(0);
}

static void wait_open_err(int want, int line) {
    int last = 0;
    for (int i = 0; i < 2000; ++i) {
        pthread_mutex_lock(&g_dev_mu);
        last = g_open_err_calls;
        pthread_mutex_unlock(&g_dev_mu);
        if (last >= want) return;
        usleep(2000);
    }
    fprintf(stderr, "line %d: expected open_err_calls >= %d, got %d\n", line, want, last);
    assert(0);
}

static void read_file_str(const char *path, char *buf, size_t cap) {
    FILE *f = fopen(path, "rb");
    assert(f != NULL);
    size_t n = fread(buf, 1, cap - 1, f);
    buf[n] = '\0';
    fclose(f);
}

static uint32_t parse_u32_field(const char *text, const char *key) {
    char pat[32];
    snprintf(pat, sizeof(pat), "%s=", key);
    const char *p = strstr(text, pat);
    if (!p) {
        fprintf(stderr, "missing field '%s' in: %s\n", key, text);
        assert(0);
    }
    p += strlen(pat);
    char *end = NULL;
    unsigned long v = strtoul(p, &end, 10);
    assert(end != p);
    return (uint32_t)v;
}

static void wait_diag_field_eq(const char *path, const char *key, uint32_t want,
                               char *buf, size_t cap, int line) {
    for (int i = 0; i < 2000; ++i) {
        read_file_str(path, buf, cap);
        if (parse_u32_field(buf, key) == want) return;
        usleep(2000);
    }
    fprintf(stderr, "line %d: expected %s == %u in: %s\n", line, key, want, buf);
    assert(0);
}

static void write_file_str(const char *path, const char *s) {
    FILE *f = fopen(path, "wb");
    assert(f != NULL);
    assert(fwrite(s, 1, strlen(s), f) == strlen(s));
    fclose(f);
}

static void *delayed_t100(void *arg) {
    sleep_ms(200u);
    write_file_str((const char *)arg, "THREAD_100\n");
    return NULL;
}

int main(int argc, char **argv) {
    assert(argc == 2);
    snprintf(g_xml_in, sizeof(g_xml_in), "%s/stock.xml", argv[1]);
    snprintf(g_xml_out, sizeof(g_xml_out), "%s/aa.xml", argv[1]);
    snprintf(g_xml_tmp, sizeof(g_xml_tmp), "%s/aa.xml.tmp", argv[1]);
    write_file_str(g_xml_in, "<aap_attributes><input_devices/></aap_attributes>\n");

    char diag_path[256], diag_tmp[256], buf[1024];
    snprintf(diag_path, sizeof(diag_path), "%s/touch-aa.diag", argv[1]);
    snprintf(diag_tmp, sizeof(diag_tmp), "%s/touch-aa.diag.tmp", argv[1]);

    /* 1. Worst-case formatted string length must be strictly <= 511 bytes. */
    char max_buf[512];
    size_t max_len = oc_test_touch_format_max(max_buf);
    assert(max_len > 0 && max_len <= 511u);
    assert(max_buf[max_len - 1u] == '\n');
    assert(strstr(max_buf, "open_ok=4294967295") != NULL);
    assert(strstr(max_buf, "b50=4294967295 b100=4294967295 b100p=4294967295") != NULL);
    assert(strstr(max_buf, "ready_ok=1 ts_ms=4294967295\n") != NULL);

    /* 2. O_NOFOLLOW protection: symlink at .tmp must NEVER overwrite target canary. */
    char canary_path[256];
    snprintf(canary_path, sizeof(canary_path), "%s/canary.txt", argv[1]);
    write_file_str(canary_path, "UNTOUCHED");
    assert(symlink(canary_path, diag_tmp) == 0);
    oc_test_touch_set_diag_paths(diag_path, diag_tmp);
    uintptr_t handle = 0;
    g_create_rc = 0x101;
    assert(aap_create_session(g_xml_in, NULL, NULL, &handle) == 0x101);
    g_create_rc = 0;
    assert(oc_test_touch_diag_writes() == 0u);
    read_file_str(canary_path, buf, sizeof(buf));
    assert(strcmp(buf, "UNTOUCHED") == 0);
    assert(unlink(diag_tmp) == 0);

    /* 3. wait_for_aap_service_ready timeout (ready_ok=0) + delayed success (ready_ok=1, ready_ms). */
    char fake_proc[256], p_aap[256], p_task[256], p_tid[256], p_comm[256], p_t100[256];
    snprintf(fake_proc, sizeof(fake_proc), "%s/proc", argv[1]);
    snprintf(p_aap, sizeof(p_aap), "%s/200", fake_proc);
    snprintf(p_task, sizeof(p_task), "%s/task", p_aap);
    snprintf(p_tid, sizeof(p_tid), "%s/205", p_task);
    snprintf(p_comm, sizeof(p_comm), "%s/comm", p_aap);
    snprintf(p_t100, sizeof(p_t100), "%s/comm", p_tid);
    assert(mkdir(fake_proc, 0700) == 0);
    assert(mkdir(p_aap, 0700) == 0);
    assert(mkdir(p_task, 0700) == 0);
    assert(mkdir(p_tid, 0700) == 0);
    write_file_str(p_comm, "aap_service\n");

    oc_test_touch_reset_diag();
    oc_test_touch_set_diag_paths(diag_path, diag_tmp);
    assert(setenv("OC_AA_TEST_PROC_ROOT", fake_proc, 1) == 0);
    assert(setenv("OC_AA_TEST_AAP_WAIT_MS", "70", 1) == 0);
    g_create_rc = 0x106;
    assert(aap_create_session(g_xml_in, NULL, NULL, &handle) == 0x106);
    g_create_rc = 0;
    assert(access(diag_path, F_OK) == 0);
    assert(access(diag_tmp, F_OK) != 0);
    read_file_str(diag_path, buf, sizeof(buf));
    assert(strlen(buf) <= 511u);
    assert(parse_u32_field(buf, "ready_ok") == 0u);
    assert(parse_u32_field(buf, "ready_ms") >= 50u);

    /* Delayed THREAD_100 arrival -> ready_ok=1, ready_ms >= 20, plus open_err rate limiting. */
    assert(setenv("OC_AA_TEST_AAP_WAIT_MS", "2000", 1) == 0);
    oc_test_touch_reset_diag();
    pthread_t thr;
    assert(pthread_create(&thr, NULL, delayed_t100, p_t100) == 0);
    assert(aap_create_session(g_xml_in, NULL, NULL, &handle) == 0);
    assert(pthread_join(thr, NULL) == 0);
    assert(unsetenv("OC_AA_TEST_PROC_ROOT") == 0);
    assert(unsetenv("OC_AA_TEST_AAP_WAIT_MS") == 0);

    /* Reader has no ev_fd yet -> first open_err flushes immediately, repeats rate-limited.
     * Wait for 4 open_err attempts (~300 ms, well below PERIOD_MS=600 ms) so at least 3
     * touch_diag_maybe_flush() calls have completed before asserting w_open_err <= 2u. */
    wait_writes(1u, __LINE__);
    wait_open_err(4, __LINE__);
    uint32_t w_open_err = oc_test_touch_diag_writes();
    assert(w_open_err >= 1u && w_open_err <= 2u);
    read_file_str(diag_path, buf, sizeof(buf));
    assert(parse_u32_field(buf, "ready_ok") == 1u);
    assert(parse_u32_field(buf, "ready_ms") >= 20u);
    assert(parse_u32_field(buf, "open_err") >= 1u);
    assert(parse_u32_field(buf, "open_ok") == 0u);

    /* Provide pipe -> reader recovers, open_ok=1 flushes immediately. */
    uint32_t w_before_open = oc_test_touch_diag_writes();
    int fifo_fd = make_touch_pipe();
    wait_diag_field_eq(diag_path, "open_ok", 1u, buf, sizeof(buf), __LINE__);
    assert(oc_test_touch_diag_writes() >= w_before_open + 1u);
    assert(parse_u32_field(buf, "open_ok") == 1u);
    assert(parse_u32_field(buf, "open_err") >= 2u);
    assert(access(diag_tmp, F_OK) != 0);

    /* 4. wait_rel, frames, dedup, coal, sent, send_err, ipc_sum/max, buckets, tui_supp, syn_drop, dev_err. */
    /* Unfocused finger -> focus gain -> move & lift suppressed by wait_rel (2 frames). */
    emit(fifo_fd, 3, 0x2f, 0);
    emit(fifo_fd, 3, 0x39, 10);
    emit(fifo_fd, 3, 0x35, 2045);
    emit(fifo_fd, 3, 0x36, 2045);
    emit(fifo_fd, 0, 0, 0);
    wait_dispatched(1u, __LINE__);
    assert(aap_send_stream_focus_state(&handle, 0x0a00u, 0x0907u, 0) == 0);
    emit(fifo_fd, 3, 0x35, 2100);
    emit(fifo_fd, 0, 0, 0);
    emit(fifo_fd, 3, 0x39, -1);
    emit(fifo_fd, 0, 0, 0);
    wait_dispatched(3u, __LINE__);
    assert(g_ev_count == 0);

    /* Fast DOWN (b10) + sub-pixel dedup MOVE + 3-frame coalesced MOVE (coal=2) + latency buckets + send_err. */
    emit(fifo_fd, 3, 0x2f, 0);
    emit(fifo_fd, 3, 0x39, 20);
    emit(fifo_fd, 3, 0x35, 2045); /* scaled X = 399 */
    emit(fifo_fd, 3, 0x36, 2045); /* scaled Y = 239 */
    emit(fifo_fd, 0, 0, 0);
    wait_ev_count(1, __LINE__);
    wait_dispatched(4u, __LINE__);

    /* Sub-pixel raw move 2045 -> 2046 still scales to (399, 239) -> dedup++ (0 sends).
     * Wait for full dispatch completion (has_pending_move cleared) before writing batch[6]
     * so this MOVE can never coalesce into the 3-frame batch under heavy CPU load. */
    emit(fifo_fd, 3, 0x35, 2046);
    emit(fifo_fd, 0, 0, 0);
    wait_dispatched(5u, __LINE__);
    assert(g_ev_count == 1);

    /* 3 back-to-back pure-MOVE frames in one atomic write -> coal += 2, sent += 1 (b25 via 11 ms clock step).
     * Freeze the test monotonic base across the three bounded bucket probes (b25/b50/b100) so OS preemption
     * between t0 and t1 can never overflow a bucket, then unfreeze before the real 110 ms b100p sleep. */
    oc_test_touch_freeze_mono(1);
    pthread_mutex_lock(&g_ev_mu);
    g_touch_fake_ms = 11u;
    pthread_mutex_unlock(&g_ev_mu);
    {
        test_ev_t batch[6] = {
            {0, 0, 3, 0x35, 2200}, {0, 0, 0, 0, 0},
            {0, 0, 3, 0x35, 2400}, {0, 0, 0, 0, 0},
            {0, 0, 3, 0x35, 2600}, {0, 0, 0, 0, 0},
        };
        emit_events(fifo_fd, batch, 6u);
    }
    wait_ev_count(2, __LINE__);
    wait_dispatched(6u, __LINE__);

    /* 26 ms MOVE -> b50 (deterministic monotonic step avoids CI usleep overshoot into b100). */
    pthread_mutex_lock(&g_ev_mu);
    g_touch_fake_ms = 26u;
    pthread_mutex_unlock(&g_ev_mu);
    emit(fifo_fd, 3, 0x35, 2800);
    emit(fifo_fd, 0, 0, 0);
    wait_ev_count(3, __LINE__);
    wait_dispatched(7u, __LINE__);

    /* 51 ms MOVE -> b100. */
    pthread_mutex_lock(&g_ev_mu);
    g_touch_fake_ms = 51u;
    pthread_mutex_unlock(&g_ev_mu);
    emit(fifo_fd, 3, 0x35, 2900);
    emit(fifo_fd, 0, 0, 0);
    wait_ev_count(4, __LINE__);
    wait_dispatched(8u, __LINE__);
    oc_test_touch_freeze_mono(0);

    /* 110 ms real sleep MOVE -> b100p + exercises real clock_gettime(CLOCK_MONOTONIC) math. */
    pthread_mutex_lock(&g_ev_mu);
    g_touch_fake_ms = 0u;
    g_touch_delay_ms = 110;
    pthread_mutex_unlock(&g_ev_mu);
    emit(fifo_fd, 3, 0x35, 3000);
    emit(fifo_fd, 0, 0, 0);
    wait_ev_count(5, __LINE__);
    wait_dispatched(9u, __LINE__);

    /* Failed aap_send_touch_input (rc = 0x106) -> send_err++ (NOT sent++). */
    pthread_mutex_lock(&g_ev_mu);
    g_touch_delay_ms = 0;
    g_touch_rc = 0x106;
    pthread_mutex_unlock(&g_ev_mu);
    emit(fifo_fd, 3, 0x35, 3200);
    emit(fifo_fd, 0, 0, 0);
    wait_ev_count(6, __LINE__);
    wait_dispatched(10u, __LINE__);

    pthread_mutex_lock(&g_ev_mu);
    g_touch_rc = 0;
    pthread_mutex_unlock(&g_ev_mu);

    /* TUI suppression counter: 2 owned calls suppressed, 1 foreign call passed through.
     * Run before SYN_DROPPED so the SYN_DROPPED error flush captures tui_supp=2 and leaves
     * ds.dirty == 0 as a clean settled boundary before Section 5. */
    test_aap_touch_t dup = {0};
    dup.device_type = 1;
    dup.finger_count = 1;
    dup.action = 1;
    assert(aap_send_touch_input(&handle, &dup) == 0);
    assert(aap_send_touch_input(&handle, &dup) == 0);
    uintptr_t foreign_h = 0x9999u;
    assert(aap_send_touch_input(&foreign_h, &dup) == 0);
    wait_ev_count(7, __LINE__);

    /* SYN_DROPPED releases active finger (sent++) and bumps syn_drop + err_seq -> flushes cleanly. */
    {
        test_ev_t drop[2] = {
            {0, 0, 0, 3, 0},
            {0, 0, 0, 0, 0},
        };
        emit_events(fifo_fd, drop, 2u);
    }
    wait_ev_count(8, __LINE__);
    wait_diag_field_eq(diag_path, "syn_drop", 1u, buf, sizeof(buf), __LINE__);
    assert(parse_u32_field(buf, "tui_supp") == 2u);

    /* 5. Rate-limiting during sustained drag + periodic refresh + gesture-end flush. */
    uint32_t w_drag0 = oc_test_touch_diag_writes();
    emit(fifo_fd, 3, 0x2f, 0);
    emit(fifo_fd, 3, 0x39, 30);
    emit(fifo_fd, 3, 0x35, 500);
    emit(fifo_fd, 3, 0x36, 500);
    emit(fifo_fd, 0, 0, 0);
    wait_ev_count(9, __LINE__);
    wait_dispatched(11u, __LINE__);
    /* Burst of 6 rapid MOVEs over ~60 ms (< PERIOD_MS=600 ms) must NOT spam diag writes. */
    for (int k = 0; k < 6; ++k) {
        emit(fifo_fd, 3, 0x35, 600 + k * 200);
        emit(fifo_fd, 0, 0, 0);
        wait_ev_count(10 + k, __LINE__);
        wait_dispatched(12u + (uint32_t)k, __LINE__);
        sleep_ms(10u);
    }
    assert(oc_test_touch_diag_writes() == w_drag0);
    /* Wait past PERIOD_MS=600 ms -> periodic refresh flushes mid-drag! */
    wait_writes(w_drag0 + 1u, __LINE__);

    /* Gesture-end lift after UP_DEBOUNCE_MS=80 ms triggers immediate flush! */
    sleep_ms(100u);
    uint32_t w_before_up = oc_test_touch_diag_writes();
    emit(fifo_fd, 3, 0x39, -1);
    emit(fifo_fd, 0, 0, 0);
    wait_ev_count(16, __LINE__);
    wait_dispatched(18u, __LINE__);
    wait_writes(w_before_up + 1u, __LINE__);

    /* 5b. Isolated tap after >= PERIOD_MS (600 ms in test, 5 s prod) idle must NOT flush
     *     on DOWN or MOVE, and must write strictly ONCE on gesture-end UP debounce. */
    sleep_ms(650u);
    uint32_t w_idle = oc_test_touch_diag_writes();
    emit(fifo_fd, 3, 0x2f, 0);
    emit(fifo_fd, 3, 0x39, 35);
    emit(fifo_fd, 3, 0x35, 1200);
    emit(fifo_fd, 3, 0x36, 1200);
    emit(fifo_fd, 0, 0, 0);
    wait_ev_count(17, __LINE__);
    wait_dispatched(19u, __LINE__);
    sleep_ms(20u);
    assert(oc_test_touch_diag_writes() == w_idle);
    emit(fifo_fd, 3, 0x35, 1400);
    emit(fifo_fd, 0, 0, 0);
    wait_ev_count(18, __LINE__);
    wait_dispatched(20u, __LINE__);
    sleep_ms(20u);
    assert(oc_test_touch_diag_writes() == w_idle);
    emit(fifo_fd, 3, 0x39, -1);
    emit(fifo_fd, 0, 0, 0);
    wait_ev_count(19, __LINE__);
    wait_writes(w_idle + 1u, __LINE__);
    sleep_ms(120u); /* settle past UP_DEBOUNCE_MS=80 ms; must stay at exactly 1 write */
    assert(oc_test_touch_diag_writes() == w_idle + 1u);

    /* Close ev_fd -> triggers dev_err++; provide new pipe with wait_btn_up (ioctl mode 2). */
    set_mock_ioctl_mode(2);
    uint32_t w_before_err = oc_test_touch_diag_writes();
    close(fifo_fd);
    wait_writes(w_before_err + 1u, __LINE__);
    fifo_fd = make_touch_pipe();
    wait_open_ok(2, __LINE__);
    emit(fifo_fd, 3, 0x2f, 0);
    emit(fifo_fd, 3, 0x39, 40);
    emit(fifo_fd, 3, 0x35, 1000);
    emit(fifo_fd, 0, 0, 0);
    emit(fifo_fd, 3, 0x35, 1500);
    emit(fifo_fd, 0, 0, 0);
    /* Clear wait_btn_up and send one clean tap so we deterministically know both wait_btn frames ran. */
    emit(fifo_fd, 3, 0x39, -1);
    emit(fifo_fd, 1, 0x14a, 0);
    emit(fifo_fd, 0, 0, 0);
    emit(fifo_fd, 3, 0x39, 41);
    emit(fifo_fd, 3, 0x35, 2000);
    emit(fifo_fd, 3, 0x36, 2000);
    emit(fifo_fd, 1, 0x14a, 1);
    emit(fifo_fd, 0, 0, 0);
    wait_ev_count(20, __LINE__);

    /* Final TUI suppress right before destroy -> synchronous teardown flush MUST capture it! */
    assert(aap_send_touch_input(&handle, &dup) == 0);
    assert(aap_destroy_session(&handle) == 0);
    close(fifo_fd);
    set_mock_ioctl_mode(0);

    assert(access(diag_path, F_OK) == 0);
    assert(access(diag_tmp, F_OK) != 0);
    read_file_str(diag_path, buf, sizeof(buf));
    assert(strlen(buf) <= 511u);

    uint32_t open_ok = parse_u32_field(buf, "open_ok");
    uint32_t open_err = parse_u32_field(buf, "open_err");
    uint32_t dev_err = parse_u32_field(buf, "dev_err");
    uint32_t syn_drop = parse_u32_field(buf, "syn_drop");
    uint32_t wait_rel = parse_u32_field(buf, "wait_rel");
    uint32_t wait_btn = parse_u32_field(buf, "wait_btn");
    uint32_t frames = parse_u32_field(buf, "frames");
    uint32_t coal = parse_u32_field(buf, "coal");
    uint32_t dedup = parse_u32_field(buf, "dedup");
    uint32_t sent = parse_u32_field(buf, "sent");
    uint32_t send_err = parse_u32_field(buf, "send_err");
    uint32_t ipc_sum = parse_u32_field(buf, "ipc_sum");
    uint32_t ipc_max = parse_u32_field(buf, "ipc_max");
    uint32_t b10 = parse_u32_field(buf, "b10");
    uint32_t b25 = parse_u32_field(buf, "b25");
    uint32_t b50 = parse_u32_field(buf, "b50");
    uint32_t b100 = parse_u32_field(buf, "b100");
    uint32_t b100p = parse_u32_field(buf, "b100p");
    uint32_t tui_supp = parse_u32_field(buf, "tui_supp");
    uint32_t ready_ms = parse_u32_field(buf, "ready_ms");
    uint32_t ready_ok = parse_u32_field(buf, "ready_ok");
    uint32_t ts_ms = parse_u32_field(buf, "ts_ms");

    assert(open_ok == 2u);
    assert(open_err >= 2u);
    assert(dev_err == 1u);
    assert(syn_drop == 1u);
    assert(wait_rel == 2u);
    assert(wait_btn == 2u);
    assert(frames >= 24u);
    assert(coal == 2u);
    assert(dedup == 1u);
    assert(sent == 19u); /* +1 b100 MOVE, +3 isolated tap, +1 wait_btn sync tap, +1 destroy UP */
    assert(send_err == 1u);
    assert(b10 + b25 + b50 + b100 + b100p == sent);
    assert(b10 >= 10u);
    assert(b25 >= 1u);
    assert(b50 >= 1u);
    assert(b100 >= 1u);
    assert(b100p >= 1u);
    assert(ipc_max >= 100u);
    assert(ipc_sum >= ipc_max);
    assert(tui_supp == 3u);
    assert(ready_ok == 1u);
    assert(ready_ms >= 20u);
    assert(ts_ms > 0u);

    /* 6. Unwritable diag directory must never block touch dispatch. */
    oc_test_touch_set_diag_paths("/nonexistent_oc_dir/touch-aa.diag",
                                 "/nonexistent_oc_dir/touch-aa.diag.tmp");
    fifo_fd = make_touch_pipe();
    assert(aap_create_session(g_xml_in, NULL, NULL, &handle) == 0);
    assert(aap_send_stream_focus_state(&handle, 0x0a00u, 0x0907u, 0) == 0);
    int ev_before = g_ev_count;
    emit(fifo_fd, 3, 0x2f, 0);
    emit(fifo_fd, 3, 0x39, 50);
    emit(fifo_fd, 3, 0x35, 1000);
    emit(fifo_fd, 3, 0x36, 1000);
    emit(fifo_fd, 0, 0, 0);
    wait_ev_count(ev_before + 1, __LINE__);
    assert(aap_destroy_session(&handle) == 0);
    close(fifo_fd);
    oc_test_touch_set_diag_paths(NULL, NULL);

    puts("AA_TOUCH_DIAG_OK");
    return 0;
}
"""
        )
        exe = self.folder / "aa_touch_diag_host"
        cmd = [
            "clang",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-DOC_AA_TOUCH_HOST_TEST",
            "-DOC_AA_TOUCH_DIAG_PERIOD_MS=600u",
            "-DOC_AA_TOUCH_DIAG_UP_DEBOUNCE_MS=80u",
            "-fsanitize=address,undefined",
            "-fno-sanitize-recover=all",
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
            timeout=20,
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(res.stdout.strip(), "AA_TOUCH_DIAG_OK")

    @unittest.skipUnless(shutil.which("clang"), "clang required")
    def test_host_behavioral_aa_density_xml_splicing_and_invariants(self):
        harness = self.folder / "density_harness.c"
        harness.write_text(
            r"""
#include <assert.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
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

typedef struct oc_aap_touch_event {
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

static char g_xml_in[256];
static char g_xml_out[256];
static char g_xml_tmp[256];
static char g_seen_xml[256];
static int g_touch_on = 0;
static int g_hud_on = 0;
static const char *g_density_str = NULL;
static const char *g_density_path = NULL;
static int g_touch_open_calls = 0;

static pthread_mutex_t g_dev_mu = PTHREAD_MUTEX_INITIALIZER;
static int g_next_read_fd = -1;

static pthread_mutex_t g_ev_mu = PTHREAD_MUTEX_INITIALIZER;
static test_aap_touch_t g_events[32];
static int g_ev_count = 0;

int mock_touch_enabled(void) { return g_touch_on; }
const char *mock_aa_density_dpi(void) { return g_density_str; }
const char *mock_aa_density_flag_path(void) { return g_density_path; }

int oc_aa_hud_enabled(void) { return g_hud_on; }
void *oc_aa_hud_wrap_cbs(void *cbs, void *buf[19], void **prev_cb_out) {
    (void)buf;
    if (prev_cb_out) *prev_cb_out = NULL;
    return cbs;
}
void oc_aa_hud_restore_cb(void *prev_cb) { (void)prev_cb; }
void oc_aa_hud_after_create(void *handle) { (void)handle; }
void oc_aa_hud_on_stop(void *handle) { (void)handle; }
void oc_aa_hud_before_destroy(void *handle) { (void)handle; }

int mock_ioctl(int fd, unsigned long req, void *arg) {
    (void)fd;
    (void)req;
    (void)arg;
    return -1;
}
int mock_open_touch_dev(void) {
    pthread_mutex_lock(&g_dev_mu);
    ++g_touch_open_calls;
    int fd = g_next_read_fd;
    g_next_read_fd = -1;
    pthread_mutex_unlock(&g_dev_mu);
    return fd;
}
const char *mock_xml_out_path(void) { return g_xml_out; }
const char *mock_xml_tmp_path(void) { return g_xml_tmp; }
int mock_xml_in_allowed(const char *path) { return path && strcmp(path, g_xml_in) == 0; }

int mock_aap_create_session(const char *xml, void *a1, void *cbs, void *handle_out) {
    (void)a1;
    (void)cbs;
    snprintf(g_seen_xml, sizeof(g_seen_xml), "%s", xml ? xml : "");
    if (handle_out) *(uintptr_t *)handle_out = 0x5555u;
    return 0;
}
int mock_aap_stop_session(void *handle) { (void)handle; return 0; }
int mock_aap_destroy_session(void *handle) { (void)handle; return 0; }
int mock_aap_send_stream_focus_state(void *handle, uint32_t stype, uint32_t sstate, uint8_t u) {
    (void)handle;
    (void)stype;
    (void)sstate;
    (void)u;
    return 0;
}
int mock_aap_send_touch_input(void *handle, const test_aap_touch_t *evt) {
    assert(handle != NULL);
    pthread_mutex_lock(&g_ev_mu);
    assert(g_ev_count < 32);
    g_events[g_ev_count++] = *evt;
    pthread_mutex_unlock(&g_ev_mu);
    return 0;
}

static void write_file_bytes(const char *path, const void *data, size_t len) {
    FILE *f = fopen(path, "wb");
    assert(f != NULL);
    if (len > 0) assert(fwrite(data, 1, len, f) == len);
    assert(fclose(f) == 0);
}

static void write_file_str(const char *path, const char *s) {
    write_file_bytes(path, s, strlen(s));
}

static void read_file_str(const char *path, char *buf, size_t cap) {
    FILE *f = fopen(path, "rb");
    assert(f != NULL);
    size_t n = fread(buf, 1, cap - 1u, f);
    fclose(f);
    buf[n] = '\0';
}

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

static void emit(int fd, uint16_t type, uint16_t code, int32_t val) {
    test_ev_t e = {0, 0, type, code, val};
    assert(write(fd, &e, sizeof(e)) == (ssize_t)sizeof(e));
}

static void wait_events(int want) {
    for (int i = 0; i < 200; ++i) {
        pthread_mutex_lock(&g_ev_mu);
        int cur = g_ev_count;
        pthread_mutex_unlock(&g_ev_mu);
        if (cur >= want) return;
        usleep(10000);
    }
    assert(0);
}

int main(int argc, char **argv) {
    assert(argc == 2);
    snprintf(g_xml_in, sizeof(g_xml_in), "%s/stock.xml", argv[1]);
    snprintf(g_xml_out, sizeof(g_xml_out), "%s/aa.xml", argv[1]);
    snprintf(g_xml_tmp, sizeof(g_xml_tmp), "%s/aa.xml.tmp", argv[1]);

    char flag_file[256], flag_link[256], flag_dir[256], xmlbuf[4096];
    snprintf(flag_file, sizeof(flag_file), "%s/aa-density", argv[1]);
    snprintf(flag_link, sizeof(flag_link), "%s/aa-density-link", argv[1]);
    snprintf(flag_dir, sizeof(flag_dir), "%s/aa-density-dir", argv[1]);
    assert(mkdir(flag_dir, 0700) == 0);

    static const char kStockWcp[] =
        "<aap_attributes>\n"
        "  <!-- <resolution><value>800x480</value><density>999</density></resolution> -->\n"
        "  <head_unit>\n"
        "    <video_config>\n"
        "      <resolution>\n"
        "        <!-- <density>888</density> -->\n"
        "        <value>800x480</value>\n"
        "        <density>141</density>\n"
        "      </resolution>\n"
        "    </video_config>\n"
        "    <input_devices>\n"
        "      <key_codes/>\n"
        "    </input_devices>\n"
        "    <subscription_list>\n"
        "      <navigation><subscribe>FALSE</subscribe></navigation>\n"
        "    </subscription_list>\n"
        "  </head_unit>\n"
        "</aap_attributes>\n";

    static const char kStockUcp[] =
        "<aap_attributes>\n"
        "  <head_unit>\n"
        "    <subscription_list>\n"
        "      <navigation><subscribe>FALSE</subscribe></navigation>\n"
        "    </subscription_list>\n"
        "    <input_devices>\n"
        "      <key_codes/>\n"
        "    </input_devices>\n"
        "    <video_config>\n"
        "      <resolution>\n"
        "        <value>800x480</value>\n"
        "        <density>141</density>\n"
        "      </resolution>\n"
        "    </video_config>\n"
        "  </head_unit>\n"
        "</aap_attributes>\n";

    uintptr_t handle = 0;

    /* 1. All disabled: orig_path passed straight through, aa.xml not created, no touch reader. */
    write_file_str(g_xml_in, kStockWcp);
    (void)unlink(g_xml_out);
    g_touch_on = 0;
    g_hud_on = 0;
    g_density_str = NULL;
    g_density_path = NULL;
    assert(aap_create_session(g_xml_in, NULL, NULL, &handle) == 0);
    assert(strcmp(g_seen_xml, g_xml_in) == 0);
    assert(access(g_xml_out, F_OK) != 0);
    assert(g_touch_open_calls == 0);
    assert(aap_destroy_session(&handle) == 0);

    /* 2. aa-density alone (120 and 110, with/without trailing LF): splices complete
     *    <resolution> child set (<density>, <real_density>, <fps>, <par>,
     *    <decoder_additional_depth>), skips XML comments, keeps <value>800x480</value>,
     *    does NOT add <touch_screen> or <navigation>, and does NOT spawn touch reader. */
    const char *valid_inputs[4] = {"120", "120\n", "110", "110\n"};
    const char *want_tags[4] = {
        "<density>120</density>",
        "<density>120</density>",
        "<density>110</density>",
        "<density>110</density>",
    };
    const char *want_real_tags[4] = {
        "<real_density>120</real_density>",
        "<real_density>120</real_density>",
        "<real_density>110</real_density>",
        "<real_density>110</real_density>",
    };
    for (int i = 0; i < 4; ++i) {
        (void)unlink(g_xml_out);
        g_density_str = valid_inputs[i];
        assert(aap_create_session(g_xml_in, NULL, NULL, &handle) == 0);
        assert(strcmp(g_seen_xml, g_xml_out) == 0);
        read_file_str(g_xml_out, xmlbuf, sizeof(xmlbuf));
        assert(strstr(xmlbuf, want_tags[i]) != NULL);
        assert(strstr(xmlbuf, want_real_tags[i]) != NULL);
        assert(strstr(xmlbuf, "<fps>60</fps>") != NULL);
        assert(strstr(xmlbuf, "<par>10000</par>") != NULL);
        assert(strstr(xmlbuf, "<decoder_additional_depth>3</decoder_additional_depth>") != NULL);
        assert(strstr(xmlbuf, "<density>141</density>") == NULL);
        assert(strstr(xmlbuf, "<!-- <density>888</density> -->") != NULL);
        assert(strstr(xmlbuf, "<!-- <resolution><value>800x480</value><density>999</density></resolution> -->") != NULL);
        assert(strstr(xmlbuf, "<value>800x480</value>") != NULL);
        assert(strstr(xmlbuf, "<touch_screen>") == NULL);
        assert(strstr(xmlbuf, "<subscribe>TRUE</subscribe>") == NULL);
        assert(g_touch_open_calls == 0);
        assert(aap_destroy_session(&handle) == 0);
    }

    /* 3. Malformed/disallowed mock_aa_density_dpi() strings fail closed to disabled. */
    const char *bad_strs[] = {
        "", "141", "141\n", "100", "160", "120\n\n", "120\r\n",
        " 120", "120 ", "0120", "120</density><x>", "abc", "12"
    };
    for (size_t i = 0; i < sizeof(bad_strs) / sizeof(bad_strs[0]); ++i) {
        (void)unlink(g_xml_out);
        g_density_str = bad_strs[i];
        assert(aap_create_session(g_xml_in, NULL, NULL, &handle) == 0);
        assert(strcmp(g_seen_xml, g_xml_in) == 0);
        assert(access(g_xml_out, F_OK) != 0);
        assert(aap_destroy_session(&handle) == 0);
    }
    g_density_str = NULL;

    /* 4. Real file reader (read_aa_density_file) validation: valid files, invalid bytes,
     *    embedded NUL, oversized file, directory, missing file, and O_NOFOLLOW symlink refusal. */
    g_density_path = flag_file;
    (void)unlink(flag_file);
    assert(aap_create_session(g_xml_in, NULL, NULL, &handle) == 0);
    assert(strcmp(g_seen_xml, g_xml_in) == 0);
    assert(aap_destroy_session(&handle) == 0);

    write_file_str(flag_file, "120\n");
    assert(aap_create_session(g_xml_in, NULL, NULL, &handle) == 0);
    assert(strcmp(g_seen_xml, g_xml_out) == 0);
    read_file_str(g_xml_out, xmlbuf, sizeof(xmlbuf));
    assert(strstr(xmlbuf, "<density>120</density>") != NULL);
    assert(aap_destroy_session(&handle) == 0);

    write_file_str(flag_file, "110\n");
    assert(aap_create_session(g_xml_in, NULL, NULL, &handle) == 0);
    assert(strcmp(g_seen_xml, g_xml_out) == 0);
    read_file_str(g_xml_out, xmlbuf, sizeof(xmlbuf));
    assert(strstr(xmlbuf, "<density>110</density>") != NULL);
    assert(aap_destroy_session(&handle) == 0);

    /* Embedded NUL after "120" -> 6 bytes total -> fail closed. */
    write_file_bytes(flag_file, "120\0x\n", 6u);
    assert(aap_create_session(g_xml_in, NULL, NULL, &handle) == 0);
    assert(strcmp(g_seen_xml, g_xml_in) == 0);
    assert(aap_destroy_session(&handle) == 0);

    /* Oversized (> 16 bytes) -> fail closed. */
    write_file_str(flag_file, "12000000000000000000\n");
    assert(aap_create_session(g_xml_in, NULL, NULL, &handle) == 0);
    assert(strcmp(g_seen_xml, g_xml_in) == 0);
    assert(aap_destroy_session(&handle) == 0);

    /* Directory -> fail closed. */
    g_density_path = flag_dir;
    assert(aap_create_session(g_xml_in, NULL, NULL, &handle) == 0);
    assert(strcmp(g_seen_xml, g_xml_in) == 0);
    assert(aap_destroy_session(&handle) == 0);

    /* Symlink to valid "120\n" file -> O_NOFOLLOW fails closed! */
    write_file_str(flag_file, "120\n");
    (void)unlink(flag_link);
    assert(symlink(flag_file, flag_link) == 0);
    g_density_path = flag_link;
    assert(aap_create_session(g_xml_in, NULL, NULL, &handle) == 0);
    assert(strcmp(g_seen_xml, g_xml_in) == 0);
    assert(aap_destroy_session(&handle) == 0);
    g_density_path = NULL;

    /* 5. <density> outside <resolution> or unclosed <density> inside <resolution> fails closed. */
    write_file_str(
        g_xml_in,
        "<aap_attributes><other><density>141</density></other>"
        "<resolution><value>800x480</value></resolution></aap_attributes>\n");
    g_density_str = "120";
    assert(aap_create_session(g_xml_in, NULL, NULL, &handle) == 0);
    assert(strcmp(g_seen_xml, g_xml_in) == 0);
    assert(aap_destroy_session(&handle) == 0);

    write_file_str(
        g_xml_in,
        "<aap_attributes><resolution><value>800x480</value><density>141</resolution>"
        "<other></density></other></aap_attributes>\n");
    assert(aap_create_session(g_xml_in, NULL, NULL, &handle) == 0);
    assert(strcmp(g_seen_xml, g_xml_in) == 0);
    assert(aap_destroy_session(&handle) == 0);

    /* 5b. Malformed overlapping <navigation> and <resolution>/<density> ranges fail closed. */
    (void)unlink(g_xml_out);
    write_file_str(
        g_xml_in,
        "<aap_attributes><navigation><resolution><value>800x480</value>"
        "<density>141</density></resolution></navigation></aap_attributes>\n");
    g_touch_on = 0;
    g_hud_on = 1;
    g_density_str = "120";
    assert(aap_create_session(g_xml_in, NULL, NULL, &handle) == 0);
    assert(strcmp(g_seen_xml, g_xml_in) == 0);
    assert(access(g_xml_out, F_OK) != 0);
    assert(aap_destroy_session(&handle) == 0);
    g_hud_on = 0;

    /* 6. Combined 3-edit splice (aa-touch + hud-nav + aa-density) in BOTH WCP order
     *    (resolution -> input_devices -> navigation) AND UCP reverse order
     *    (navigation -> input_devices -> resolution), PLUS touch coordinate invariance
     *    (physical 800x480 pixels unchanged at 110 DPI). */
    const char *xmls[2] = {kStockWcp, kStockUcp};
    const char *dpis[2] = {"120", "110"};
    const char *expect_d[2] = {"<density>120</density>", "<density>110</density>"};
    const char *expect_rd[2] = {"<real_density>120</real_density>", "<real_density>110</real_density>"};
    for (int i = 0; i < 2; ++i) {
        write_file_str(g_xml_in, xmls[i]);
        g_touch_on = 1;
        g_hud_on = 1;
        g_density_str = dpis[i];
        int fifo_fd = make_touch_pipe();
        assert(aap_create_session(g_xml_in, NULL, NULL, &handle) == 0);
        assert(strcmp(g_seen_xml, g_xml_out) == 0);
        read_file_str(g_xml_out, xmlbuf, sizeof(xmlbuf));
        assert(strstr(xmlbuf, expect_d[i]) != NULL);
        assert(strstr(xmlbuf, expect_rd[i]) != NULL);
        assert(strstr(xmlbuf, "<fps>60</fps>") != NULL);
        assert(strstr(xmlbuf, "<par>10000</par>") != NULL);
        assert(strstr(xmlbuf, "<decoder_additional_depth>3</decoder_additional_depth>") != NULL);
        assert(strstr(xmlbuf, "<density>141</density>") == NULL);
        assert(strstr(xmlbuf, "<touch_screen>") != NULL);
        assert(strstr(xmlbuf, "<use_internally>FALSE</use_internally>") != NULL);
        assert(strstr(xmlbuf, "<subscribe>TRUE</subscribe>") != NULL);
        assert(strstr(xmlbuf, "<cluster_type>ENUM</cluster_type>") != NULL);

        /* Verify touch coordinates stay in physical 800x480 px at non-141 DPI! */
        pthread_mutex_lock(&g_ev_mu);
        g_ev_count = 0;
        pthread_mutex_unlock(&g_ev_mu);
        assert(aap_send_stream_focus_state(&handle, 0x0a00u, 0x0907u, 0) == 0);
        emit(fifo_fd, 3, 0x2f, 0);
        emit(fifo_fd, 3, 0x39, 10 + i);
        emit(fifo_fd, 3, 0x35, 0);
        emit(fifo_fd, 3, 0x36, 0);
        emit(fifo_fd, 0, 0, 0);
        wait_events(1);
        assert(g_events[0].x[0] == 0 && g_events[0].y[0] == 0);

        emit(fifo_fd, 3, 0x35, 2049);
        emit(fifo_fd, 3, 0x36, 2049);
        emit(fifo_fd, 0, 0, 0);
        wait_events(2);
        assert(g_events[1].x[0] == 399 && g_events[1].y[0] == 239);

        emit(fifo_fd, 3, 0x35, 4099);
        emit(fifo_fd, 3, 0x36, 4099);
        emit(fifo_fd, 0, 0, 0);
        wait_events(3);
        assert(g_events[2].x[0] == 799 && g_events[2].y[0] == 479);

        emit(fifo_fd, 3, 0x39, -1);
        emit(fifo_fd, 0, 0, 0);
        wait_events(4);
        assert(aap_stop_session(&handle) == 0);
        assert(aap_destroy_session(&handle) == 0);
        close(fifo_fd);
    }

    puts("AA_DENSITY_OK");
    return 0;
}
"""
        )
        exe = self.folder / "aa_density_host"
        cmd = [
            "clang",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-DOC_AA_TOUCH_HOST_TEST",
            "-DOC_AA_HUD_HOST_TEST",
            "-fsanitize=address,undefined",
            "-fno-sanitize-recover=all",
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
            timeout=20,
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(res.stdout.strip(), "AA_DENSITY_OK")

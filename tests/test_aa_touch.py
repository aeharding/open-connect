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
        shim = folder / "aa-touch.so"
        self.assertLessEqual(shim.stat().st_size, 16384)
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
                "aap_create_session",
                "aap_stop_session",
                "aap_destroy_session",
                "aap_send_stream_focus_state",
            },
        )
        undefs = set(
            re.findall(r"\S+\s+(?:GLOBAL|WEAK)\s+DEFAULT\s+UND\s+(\S+)", report),
        )
        self.assertEqual(
            undefs,
            {
                "__errno_location",
                "close",
                "dlsym",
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

static char g_dev_path[256];
static char g_xml_in[256];
static char g_xml_out[256];
static char g_xml_tmp[256];
static char g_seen_xml[256];

static pthread_mutex_t g_ev_mu = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t g_ev_cv = PTHREAD_COND_INITIALIZER;
static test_aap_touch_t g_events[32];
static int g_ev_count = 0;

const char *mock_touch_dev_path(void) { return g_dev_path; }
const char *mock_xml_out_path(void) { return g_xml_out; }
const char *mock_xml_tmp_path(void) { return g_xml_tmp; }
int mock_xml_in_allowed(const char *path) { return path && strcmp(path, g_xml_in) == 0; }

int mock_aap_create_session(const char *xml, void *a1, void *cbs, void *handle_out) {
    (void)a1; (void)cbs;
    snprintf(g_seen_xml, sizeof(g_seen_xml), "%s", xml ? xml : "");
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
    assert(g_ev_count < 32);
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

static void wait_events(int want) {
    pthread_mutex_lock(&g_ev_mu);
    for (int i = 0; i < 200 && g_ev_count < want; ++i) {
        pthread_mutex_unlock(&g_ev_mu);
        usleep(10000);
        pthread_mutex_lock(&g_ev_mu);
    }
    assert(g_ev_count == want);
    pthread_mutex_unlock(&g_ev_mu);
}

int main(int argc, char **argv) {
    assert(argc == 2);
    snprintf(g_dev_path, sizeof(g_dev_path), "%s/touch.fifo", argv[1]);
    snprintf(g_xml_in, sizeof(g_xml_in), "%s/stock.xml", argv[1]);
    snprintf(g_xml_out, sizeof(g_xml_out), "%s/aa.xml", argv[1]);
    snprintf(g_xml_tmp, sizeof(g_xml_tmp), "%s/aa.xml.tmp", argv[1]);
    assert(mkfifo(g_dev_path, 0600) == 0);

    FILE *f = fopen(g_xml_in, "wb");
    assert(f != NULL);
    fputs("<aap_attributes><head_unit><input_devices>\n<key_codes/></input_devices></head_unit></aap_attributes>\n", f);
    fclose(f);

    /* Keep FIFO open RDWR so reader open() never blocks and writer can feed frames. */
    int fifo_fd = open(g_dev_path, O_RDWR);
    assert(fifo_fd >= 0);

    /* 1. aap_create_session splices <touch_screen> with use_internally=FALSE and starts reader. */
    uintptr_t handle = 0;
    assert(aap_create_session(g_xml_in, NULL, NULL, &handle) == 0);
    assert(strcmp(g_seen_xml, g_xml_out) == 0);
    FILE *out = fopen(g_xml_out, "rb");
    assert(out != NULL);
    char xmlbuf[1024] = {0};
    size_t n = fread(xmlbuf, 1, sizeof(xmlbuf) - 1, out);
    fclose(out);
    assert(n > 0);
    assert(strstr(xmlbuf, "<use_internally>FALSE</use_internally>") != NULL);
    assert(strstr(xmlbuf, "<type>AAP_TOUCH_SCREEN_TYPE_CAPACITIVE</type>") != NULL);
    assert(strstr(xmlbuf, "<as_secondary_input>FALSE</as_secondary_input>") != NULL);

    /* 2. Touch while unfocused is suppressed AND sets wait_release so gaining focus mid-touch
     *    does not leak a phantom tap into Android Auto. */
    emit(fifo_fd, 3, 0x2f, 0);
    emit(fifo_fd, 3, 0x39, 10);
    emit(fifo_fd, 3, 0x35, 2049);
    emit(fifo_fd, 3, 0x36, 2049);
    emit(fifo_fd, 0, 0, 0);
    usleep(50000);
    assert(g_ev_count == 0);

    /* Gain video focus (0x0a00, 0x0907) while finger 10 is still down: move still suppressed! */
    assert(aap_send_stream_focus_state(&handle, 0x0a00u, 0x0907u, 0) == 0);
    emit(fifo_fd, 3, 0x35, 2100);
    emit(fifo_fd, 0, 0, 0);
    /* Lift finger 10 -> clears wait_release, still 0 events sent. */
    emit(fifo_fd, 3, 0x39, -1);
    emit(fifo_fd, 0, 0, 0);
    usleep(50000);
    assert(g_ev_count == 0);

    /* 3. Clean 1-finger tap + drag + 2-finger pinch + lifts. */
    /* Finger 0 down at (2049, 2049) -> scaled (399, 239) */
    emit(fifo_fd, 3, 0x2f, 0);
    emit(fifo_fd, 3, 0x39, 11);
    emit(fifo_fd, 3, 0x35, 2049);
    emit(fifo_fd, 3, 0x36, 2049);
    emit(fifo_fd, 0, 0, 0);
    wait_events(1);
    assert(g_events[0].device_type == 1 && g_events[0].action == 1 && g_events[0].finger_count == 1);
    assert(g_events[0].x[0] == 399 && g_events[0].y[0] == 239 && g_events[0].pointer_id[0] == 11);

    /* Drag finger 0 to (4099, 0) -> (799, 0) */
    emit(fifo_fd, 3, 0x35, 4099);
    emit(fifo_fd, 3, 0x36, 0);
    emit(fifo_fd, 0, 0, 0);
    wait_events(2);
    assert(g_events[1].action == 3 && g_events[1].finger_count == 1);
    assert(g_events[1].x[0] == 799 && g_events[1].y[0] == 0);

    /* Second finger (slot 1, id 12) lands at (0, 4099) -> POINTER_DOWN (action=4, idx=1, n=2) */
    emit(fifo_fd, 3, 0x2f, 1);
    emit(fifo_fd, 3, 0x39, 12);
    emit(fifo_fd, 3, 0x35, 0);
    emit(fifo_fd, 3, 0x36, 4099);
    emit(fifo_fd, 0, 0, 0);
    wait_events(3);
    assert(g_events[2].action == 4 && g_events[2].finger_count == 2 && g_events[2].action_index == 1);
    assert(g_events[2].x[1] == 0 && g_events[2].y[1] == 479 && g_events[2].pointer_id[1] == 12);

    /* Lift slot 0 (id 11) -> POINTER_UP (action=5, idx=0, n=2), then lift slot 1 -> UP (action=2, idx=0, n=1) */
    emit(fifo_fd, 3, 0x2f, 0);
    emit(fifo_fd, 3, 0x39, -1);
    emit(fifo_fd, 0, 0, 0);
    wait_events(4);
    assert(g_events[3].action == 5 && g_events[3].finger_count == 2 && g_events[3].action_index == 0);

    emit(fifo_fd, 3, 0x2f, 1);
    emit(fifo_fd, 3, 0x39, -1);
    emit(fifo_fd, 0, 0, 0);
    wait_events(5);
    assert(g_events[4].action == 2 && g_events[4].finger_count == 1 && g_events[4].action_index == 0);
    assert(g_events[4].pointer_id[0] == 12);

    /* 4. Losing focus (0x0908 NATIVE) suppresses further touches. */
    assert(aap_send_stream_focus_state(&handle, 0x0a00u, 0x0908u, 0) == 0);
    emit(fifo_fd, 3, 0x2f, 0);
    emit(fifo_fd, 3, 0x39, 13);
    emit(fifo_fd, 3, 0x35, 1000);
    emit(fifo_fd, 3, 0x36, 1000);
    emit(fifo_fd, 0, 0, 0);
    usleep(50000);
    assert(g_ev_count == 5);

    /* 5. Clean teardown joins reader thread; disallowed XML path passes through untouched. */
    assert(aap_stop_session(&handle) == 0);
    assert(aap_destroy_session(&handle) == 0);
    close(fifo_fd);

    /* Already-patched XML falls back to orig_path cleanly. */
    f = fopen(g_xml_in, "wb");
    assert(f != NULL);
    fputs("<aap_attributes><input_devices><touch_screen/></input_devices></aap_attributes>\n", f);
    fclose(f);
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

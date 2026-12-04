"""Check carplay-dialog.so ELF contracts and ASan/UBSan host behavior (#300)."""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
READELF = shutil.which("llvm-readelf") or "/opt/homebrew/opt/llvm/bin/llvm-readelf"


@unittest.skipUnless(shutil.which("clang"), "Clang required")
class CarPlayDialogInterposer(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name).resolve()

    @unittest.skipUnless(Path(READELF).is_file(), "llvm-readelf required")
    def test_release_elf_layout_and_zero_relcount(self):
        out = self.folder / "build"
        subprocess.run(
            ["make", "release", "OUT=" + str(out)],
            cwd=ROOT,
            check=True,
            capture_output=True,
            timeout=45,
        )
        shim = out / "carplay-dialog.so"
        self.assertTrue(shim.is_file())

        phdr = subprocess.check_output([READELF, "-l", str(shim)], text=True)
        loads = [ln for ln in phdr.splitlines() if ln.strip().startswith("LOAD ")]
        self.assertEqual(len(loads), 2, phdr)
        self.assertNotIn("GNU_RELRO", phdr)

        sec = subprocess.check_output([READELF, "-S", str(shim)], text=True)
        self.assertNotIn(".rel.dyn", sec)
        self.assertNotIn(".init_array", sec)
        self.assertNotIn(".fini_array", sec)

        dyn = subprocess.check_output([READELF, "-d", str(shim)], text=True)
        needed = [
            ln.split("[", 1)[1].split("]", 1)[0]
            for ln in dyn.splitlines()
            if "(NEEDED)" in ln and "[" in ln
        ]
        self.assertEqual(
            needed,
            [
                "blmjcicarplay.so",
                "libjcidbus.so",
                "libdevmgr_interface.so",
                "libCarPlayClient.so",
                "libdbus-1.so.3",
                "librt.so.1",
                "libdl.so.2",
                "libpthread.so.0",
                "libc.so.6",
            ],
        )
        self.assertIn("(RPATH)", dyn)
        self.assertNotIn("(RUNPATH)", dyn)
        self.assertIn("[/tmp/open-connect/feature:/jci/carplay:/jci/lib:/usr/lib]", dyn)
        self.assertIn("BIND_NOW", dyn)
        self.assertNotIn("INIT_ARRAY", dyn)
        self.assertNotIn("RELCOUNT", dyn)
        self.assertNotIn("TEXTREL", dyn)

        rel = subprocess.check_output([READELF, "-r", str(shim)], text=True)
        self.assertNotIn("R_ARM_RELATIVE", rel)

        syms = subprocess.check_output([READELF, "--dyn-syms", str(shim)], text=True)
        self.assertNotIn("__aeabi_", syms)
        exported = set()
        for ln in syms.splitlines():
            parts = ln.split()
            if len(parts) >= 8 and parts[4] == "GLOBAL" and parts[6] != "UND":
                exported.add(parts[7].split("@", 1)[0])
        self.assertEqual(
            exported,
            {
                "JCIDBUS_signal_create",
                "JCIDBUS_add_ui32_param",
                "JCIDBUS_signal_send",
                "JCIDBUS_signal_free",
                "eDevMgrRegisterProcess",
                "eDevMgrRegisterMirroringCallback",
                "eDevMgrOpenDevice",
                "eDevMgrSessionStatusUpdate",
                "eDevMgrCloseDevice",
                "eDevMgrDeRegisterProcess",
                "CarPlayCreate",
                "CarPlayStart",
                "CarPlayInputSetLimitedUI",
                "SerialID_BufGetWCP",
                "_ZNKSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4sizeEv",
                "_ZNSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4pushERKS0_",
            },
        )

    def test_host_behavioral_suppress_noteonuse_dbus_wire_and_concurrency(self):
        harness = self.folder / "harness.c"
        harness.write_text(
            r"""
#include <assert.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

extern void *JCIDBUS_signal_create(const char *path, const char *iface, const char *name);
extern int JCIDBUS_add_ui32_param(void *container, uint32_t val);
extern int JCIDBUS_signal_send(void *conn, void *sig);
extern void JCIDBUS_signal_free(void *sig);

typedef struct DBusConnection {
    int fd;
    int closed;
} DBusConnection;

typedef struct DBusMessage {
    char dest[64];
    char path[64];
    char iface[64];
    char method[64];
    int struct_opened;
    int struct_closed;
    int appended_u32;
    uint32_t u32_val;
} DBusMessage;

typedef struct {
    void *p[16];
} oc_dbus_error_t;

typedef struct {
    void *p[16];
    uint32_t u[16];
} oc_dbus_iter_t;

static pthread_mutex_t g_mu = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t g_cv = PTHREAD_COND_INITIALIZER;

static int g_warn = 0;
static int g_send_calls = 0;
static int g_free_calls = 0;
static int g_add_rc = 0;
static int g_spawn_fail = 0;
static int g_create_null = 0;
static int g_sleep_calls = 0;
static int g_first_sleep_ms = 0;

/* Real D-Bus wire-path mock state (exercising carplay_send_agree_once / thread). */
static int g_pipe_fds[2];
static int g_dbus_open_calls = 0;
static int g_dbus_hello_calls = 0;
static int g_dbus_agree_calls = 0;
static int g_dbus_fail_open_left = 0;
static int g_dbus_fail_send_left = 0;
static int g_dbus_fail_append = 0;
static int g_dbus_fail_close = 0;
static int g_dbus_empty_close_seen = 0;
static int g_dbus_bad_send_seen = 0;
static uint32_t g_last_agree_val = 99u;
static char g_last_agree_dest[64];
static char g_last_agree_path[64];
static char g_last_agree_method[64];
static int g_dbus_hold_agree = 0;
static int g_dbus_in_agree = 0;

static int g_sig_pool[32];
static int g_sig_next = 0;
static int g_struct_container_dummy;

int mock_warning_enabled(void) {
    pthread_mutex_lock(&g_mu);
    int v = g_warn;
    pthread_mutex_unlock(&g_mu);
    return v;
}
int mock_spawn_fail(void) {
    pthread_mutex_lock(&g_mu);
    int v = g_spawn_fail;
    pthread_mutex_unlock(&g_mu);
    return v;
}
void mock_sleep_ms(int ms) {
    pthread_mutex_lock(&g_mu);
    if (g_sleep_calls == 0) g_first_sleep_ms = ms;
    ++g_sleep_calls;
    pthread_mutex_unlock(&g_mu);
}
void *mock_jcidbus_signal_create(const char *path, const char *iface, const char *name) {
    (void)path; (void)iface; (void)name;
    pthread_mutex_lock(&g_mu);
    if (g_create_null) {
        pthread_mutex_unlock(&g_mu);
        return NULL;
    }
    int idx = g_sig_next++ % 32;
    pthread_mutex_unlock(&g_mu);
    return &g_sig_pool[idx];
}
int mock_jcidbus_add_ui32_param(void *container, uint32_t val) {
    (void)container; (void)val;
    pthread_mutex_lock(&g_mu);
    int rc = g_add_rc;
    pthread_mutex_unlock(&g_mu);
    return rc;
}
int mock_jcidbus_signal_send(void *conn, void *sig) {
    (void)conn; (void)sig;
    pthread_mutex_lock(&g_mu);
    ++g_send_calls;
    pthread_mutex_unlock(&g_mu);
    return 0;
}
void mock_jcidbus_signal_free(void *sig) {
    (void)sig;
    pthread_mutex_lock(&g_mu);
    ++g_free_calls;
    pthread_mutex_unlock(&g_mu);
}

void dbus_error_init(oc_dbus_error_t *err) { memset(err, 0, sizeof(*err)); }
void dbus_error_free(oc_dbus_error_t *err) { memset(err, 0, sizeof(*err)); }
uint32_t dbus_error_is_set(const oc_dbus_error_t *err) { return err && err->p[0] != NULL ? 1u : 0u; }

DBusConnection *dbus_connection_open_private(const char *addr, oc_dbus_error_t *err) {
    assert(strcmp(addr, "unix:path=/tmp/dbus_hmi_socket") == 0);
    pthread_mutex_lock(&g_mu);
    ++g_dbus_open_calls;
    if (g_dbus_fail_open_left > 0) {
        --g_dbus_fail_open_left;
        err->p[0] = (void *)"open_failed";
        pthread_mutex_unlock(&g_mu);
        return NULL;
    }
    static DBusConnection conn;
    conn.fd = g_pipe_fds[1]; /* always writable pipe write end */
    conn.closed = 0;
    pthread_mutex_unlock(&g_mu);
    return &conn;
}
uint32_t dbus_connection_get_unix_fd(DBusConnection *conn, int *fd) {
    if (!conn || !fd) return 0u;
    *fd = conn->fd;
    return 1u;
}
void dbus_connection_close(DBusConnection *conn) { if (conn) conn->closed = 1; }
void dbus_connection_unref(DBusConnection *conn) { (void)conn; }

static DBusMessage g_msg_slots[8];
static int g_msg_idx = 0;

DBusMessage *dbus_message_new_method_call(const char *dest, const char *path,
                                          const char *iface, const char *method) {
    pthread_mutex_lock(&g_mu);
    DBusMessage *m = &g_msg_slots[g_msg_idx++ % 8];
    memset(m, 0, sizeof(*m));
    snprintf(m->dest, sizeof(m->dest), "%s", dest);
    snprintf(m->path, sizeof(m->path), "%s", path);
    snprintf(m->iface, sizeof(m->iface), "%s", iface);
    snprintf(m->method, sizeof(m->method), "%s", method);
    pthread_mutex_unlock(&g_mu);
    return m;
}
void dbus_message_unref(DBusMessage *msg) { (void)msg; }
void dbus_message_iter_init_append(DBusMessage *msg, oc_dbus_iter_t *iter) {
    memset(iter, 0, sizeof(*iter));
    iter->p[0] = msg;
}
uint32_t dbus_message_iter_open_container(oc_dbus_iter_t *iter, int type,
                                          const char *sig, oc_dbus_iter_t *sub) {
    (void)sig;
    assert(type == (int)'r');
    DBusMessage *m = (DBusMessage *)iter->p[0];
    m->struct_opened = 1;
    memset(sub, 0, sizeof(*sub));
    sub->p[0] = m;
    return 1u;
}
uint32_t dbus_message_iter_append_basic(oc_dbus_iter_t *iter, int type, const void *val) {
    assert(type == (int)'u');
    pthread_mutex_lock(&g_mu);
    if (g_dbus_fail_append) {
        pthread_mutex_unlock(&g_mu);
        return 0u;
    }
    DBusMessage *m = (DBusMessage *)iter->p[0];
    m->appended_u32 = 1;
    m->u32_val = *(const uint32_t *)val;
    pthread_mutex_unlock(&g_mu);
    return 1u;
}
uint32_t dbus_message_iter_close_container(oc_dbus_iter_t *iter, oc_dbus_iter_t *sub) {
    (void)sub;
    DBusMessage *m = (DBusMessage *)iter->p[0];
    pthread_mutex_lock(&g_mu);
    if (!m->appended_u32) g_dbus_empty_close_seen = 1;
    if (g_dbus_fail_close) {
        pthread_mutex_unlock(&g_mu);
        return 0u;
    }
    m->struct_closed = 1;
    pthread_mutex_unlock(&g_mu);
    return 1u;
}
DBusMessage *dbus_connection_send_with_reply_and_block(DBusConnection *conn, DBusMessage *msg,
                                                       int timeout_ms, oc_dbus_error_t *err) {
    (void)conn; (void)timeout_ms;
    pthread_mutex_lock(&g_mu);
    if (strcmp(msg->method, "Hello") == 0) {
        ++g_dbus_hello_calls;
        static DBusMessage hrep;
        pthread_mutex_unlock(&g_mu);
        return &hrep;
    }
    if (!msg->struct_opened || !msg->appended_u32 || !msg->struct_closed) {
        g_dbus_bad_send_seen = 1;
    }
    if (g_dbus_hold_agree) {
        g_dbus_in_agree = 1;
        pthread_cond_broadcast(&g_cv);
        while (g_dbus_hold_agree) pthread_cond_wait(&g_cv, &g_mu);
    }
    if (g_dbus_fail_send_left > 0) {
        --g_dbus_fail_send_left;
        err->p[0] = (void *)"send_failed";
        pthread_mutex_unlock(&g_mu);
        return NULL;
    }
    ++g_dbus_agree_calls;
    g_last_agree_val = msg->u32_val;
    snprintf(g_last_agree_dest, sizeof(g_last_agree_dest), "%s", msg->dest);
    snprintf(g_last_agree_path, sizeof(g_last_agree_path), "%s", msg->path);
    snprintf(g_last_agree_method, sizeof(g_last_agree_method), "%s", msg->method);
    pthread_cond_broadcast(&g_cv);
    static DBusMessage rep;
    pthread_mutex_unlock(&g_mu);
    return &rep;
}

static void wait_agree_calls(int target) {
    pthread_mutex_lock(&g_mu);
    for (int i = 0; i < 200 && g_dbus_agree_calls < target; ++i) {
        pthread_mutex_unlock(&g_mu);
        usleep(5000);
        pthread_mutex_lock(&g_mu);
    }
    assert(g_dbus_agree_calls == target);
    pthread_mutex_unlock(&g_mu);
}

static void wait_open_calls(int target) {
    pthread_mutex_lock(&g_mu);
    for (int i = 0; i < 200 && g_dbus_open_calls < target; ++i) {
        pthread_mutex_unlock(&g_mu);
        usleep(5000);
        pthread_mutex_lock(&g_mu);
    }
    assert(g_dbus_open_calls == target);
    pthread_mutex_unlock(&g_mu);
}

static pthread_mutex_t g_bar_mu = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t g_bar_cv = PTHREAD_COND_INITIALIZER;
static int g_bar_cnt = 0;

static void barrier_wait_6(void) {
    pthread_mutex_lock(&g_bar_mu);
    ++g_bar_cnt;
    if (g_bar_cnt >= 6) pthread_cond_broadcast(&g_bar_cv);
    while (g_bar_cnt < 6) pthread_cond_wait(&g_bar_cv, &g_bar_mu);
    pthread_mutex_unlock(&g_bar_mu);
}

static void *overflow_worker(void *arg) {
    int idx = *(int *)arg;
    void *s = JCIDBUS_signal_create("/com/jci/carplay", "com.jci.carplay", "DisplayDialogSignal");
    assert(JCIDBUS_add_ui32_param(&g_struct_container_dummy, 1u) == 0);
    /* Synchronize all 6 threads so >4 slots are simultaneously live. */
    barrier_wait_6();
    assert(JCIDBUS_signal_send((void *)1, s) == 0);
    JCIDBUS_signal_free(s);
    (void)idx;
    return NULL;
}

int main(void) {
    assert(pipe(g_pipe_fds) == 0);

    /* 1. warning=0: DisplayDialogSignal(dialogType=1) passes straight through. */
    g_warn = 0;
    void *s1 = JCIDBUS_signal_create("/com/jci/carplay", "com.jci.carplay", "DisplayDialogSignal");
    assert(JCIDBUS_add_ui32_param(&g_struct_container_dummy, 1u) == 0);
    assert(JCIDBUS_signal_send((void *)1, s1) == 0);
    JCIDBUS_signal_free(s1);
    assert(g_send_calls == 1 && g_free_calls == 1 && g_dbus_agree_calls == 0);

    /* 2. warning=1, dialogType=1 with distinct struct container pointer + transient open/send
     *    failures: suppressed, waits 20 ms post-send settle, retries cleanly, sends ((uint32 0)). */
    g_warn = 1;
    g_dbus_fail_open_left = 1;
    g_dbus_fail_send_left = 1;
    void *s2 = JCIDBUS_signal_create("/com/jci/carplay", "com.jci.carplay", "DisplayDialogSignal");
    assert(JCIDBUS_add_ui32_param(&g_struct_container_dummy, 1u) == 0);
    assert(JCIDBUS_signal_send((void *)1, s2) == 0);
    JCIDBUS_signal_free(s2);
    wait_agree_calls(1);
    assert(g_send_calls == 1 && g_free_calls == 2);
    assert(g_first_sleep_ms == 20);
    assert(g_dbus_open_calls == 3 && g_dbus_hello_calls == 2);
    assert(g_last_agree_val == 0u);
    assert(strcmp(g_last_agree_dest, "com.jci.carplay") == 0);
    assert(strcmp(g_last_agree_path, "/com/jci/carplay") == 0);
    assert(strcmp(g_last_agree_method, "DisplayDialogResponse") == 0);
    assert(!g_dbus_empty_close_seen && !g_dbus_bad_send_seen);

    /* 3. B3 OOM short-circuit: append_basic failure MUST NOT close empty struct or send. */
    g_dbus_fail_append = 1;
    int opens_oom = g_dbus_open_calls;
    void *s_oom = JCIDBUS_signal_create("/com/jci/carplay", "com.jci.carplay", "DisplayDialogSignal");
    assert(JCIDBUS_add_ui32_param(&g_struct_container_dummy, 1u) == 0);
    assert(JCIDBUS_signal_send((void *)1, s_oom) == 0);
    JCIDBUS_signal_free(s_oom);
    wait_open_calls(opens_oom + 3);
    usleep(20000);
    assert(!g_dbus_empty_close_seen && !g_dbus_bad_send_seen && g_dbus_agree_calls == 1);
    g_dbus_fail_append = 0;

    /* 3b. B3 close_container failure MUST NOT transmit malformed message. */
    g_dbus_fail_close = 1;
    int opens_cls = g_dbus_open_calls;
    void *s_cls = JCIDBUS_signal_create("/com/jci/carplay", "com.jci.carplay", "DisplayDialogSignal");
    assert(JCIDBUS_add_ui32_param(&g_struct_container_dummy, 1u) == 0);
    assert(JCIDBUS_signal_send((void *)1, s_cls) == 0);
    JCIDBUS_signal_free(s_cls);
    wait_open_calls(opens_cls + 3);
    usleep(20000);
    assert(!g_dbus_bad_send_seen && g_dbus_agree_calls == 1);
    g_dbus_fail_close = 0;

    /* 4. Single-flight guard: duplicate NoteOnUseData burst while first agree is in flight
     *    does not spawn a second D-Bus agree thread (M1). */
    pthread_mutex_lock(&g_mu);
    g_dbus_hold_agree = 1;
    g_dbus_in_agree = 0;
    pthread_mutex_unlock(&g_mu);
    void *sb1 = JCIDBUS_signal_create("/com/jci/carplay", "com.jci.carplay", "DisplayDialogSignal");
    assert(JCIDBUS_add_ui32_param(&g_struct_container_dummy, 1u) == 0);
    assert(JCIDBUS_signal_send((void *)1, sb1) == 0);
    JCIDBUS_signal_free(sb1);
    pthread_mutex_lock(&g_mu);
    while (!g_dbus_in_agree) pthread_cond_wait(&g_cv, &g_mu);
    int opens_burst = g_dbus_open_calls;
    pthread_mutex_unlock(&g_mu);
    void *sb2 = JCIDBUS_signal_create("/com/jci/carplay", "com.jci.carplay", "DisplayDialogSignal");
    assert(JCIDBUS_add_ui32_param(&g_struct_container_dummy, 1u) == 0);
    assert(JCIDBUS_signal_send((void *)1, sb2) == 0);
    JCIDBUS_signal_free(sb2);
    pthread_mutex_lock(&g_mu);
    g_dbus_hold_agree = 0;
    pthread_cond_broadcast(&g_cv);
    pthread_mutex_unlock(&g_mu);
    wait_agree_calls(2);
    usleep(20000);
    assert(g_dbus_open_calls == opens_burst && g_dbus_agree_calls == 2);

    /* 5. CancelDialog (dialogType=0), unknown dialogType=2, missing param, failed add_ui32_param,
     *    wrong iface/name, and NULL pointers all pass through untouched. */
    int sends_before = g_send_calls;
    void *s3 = JCIDBUS_signal_create("/com/jci/carplay", "com.jci.carplay", "DisplayDialogSignal");
    assert(JCIDBUS_add_ui32_param(&g_struct_container_dummy, 0u) == 0);
    assert(JCIDBUS_signal_send((void *)1, s3) == 0);
    JCIDBUS_signal_free(s3);

    void *s_unk = JCIDBUS_signal_create("/com/jci/carplay", "com.jci.carplay", "DisplayDialogSignal");
    assert(JCIDBUS_add_ui32_param(&g_struct_container_dummy, 2u) == 0);
    assert(JCIDBUS_signal_send((void *)1, s_unk) == 0);
    JCIDBUS_signal_free(s_unk);

    void *s_nop = JCIDBUS_signal_create("/com/jci/carplay", "com.jci.carplay", "DisplayDialogSignal");
    assert(JCIDBUS_signal_send((void *)1, s_nop) == 0);
    JCIDBUS_signal_free(s_nop);

    g_add_rc = -1;
    void *s_addf = JCIDBUS_signal_create("/com/jci/carplay", "com.jci.carplay", "DisplayDialogSignal");
    assert(JCIDBUS_add_ui32_param(&g_struct_container_dummy, 1u) == -1);
    assert(JCIDBUS_signal_send((void *)1, s_addf) == 0);
    JCIDBUS_signal_free(s_addf);
    g_add_rc = 0;

    void *s4 = JCIDBUS_signal_create("/com/jci/carplay", "com.jci.carplay", "OtherCarPlayDeviceConnectedSignal");
    assert(JCIDBUS_add_ui32_param(&g_struct_container_dummy, 1u) == 0);
    assert(JCIDBUS_signal_send((void *)1, s4) == 0);
    JCIDBUS_signal_free(s4);

    void *s_null_meta = JCIDBUS_signal_create("/com/jci/carplay", NULL, NULL);
    assert(JCIDBUS_signal_send((void *)1, s_null_meta) == 0);
    JCIDBUS_signal_free(s_null_meta);

    g_create_null = 1;
    assert(JCIDBUS_signal_create("/com/jci/carplay", "com.jci.carplay", "DisplayDialogSignal") == NULL);
    g_create_null = 0;
    assert(JCIDBUS_signal_send((void *)1, NULL) == 0);
    JCIDBUS_signal_free(NULL);
    assert(g_send_calls == sends_before + 7 && g_dbus_agree_calls == 2);

    /* 6. Spawn failure fails open and forwards the stock dialog signal. */
    g_spawn_fail = 1;
    int sends_sf = g_send_calls;
    void *s5 = JCIDBUS_signal_create("/com/jci/carplay", "com.jci.carplay", "DisplayDialogSignal");
    assert(JCIDBUS_add_ui32_param(&g_struct_container_dummy, 1u) == 0);
    assert(JCIDBUS_signal_send((void *)1, s5) == 0);
    JCIDBUS_signal_free(s5);
    assert(g_send_calls == sends_sf + 1 && g_dbus_agree_calls == 2);
    g_spawn_fail = 0;

    /* 7. Unsent signal freed cleanly does not leak slots across 10 calls. */
    int frees_before = g_free_calls;
    for (int i = 0; i < 10; ++i) {
        void *sx = JCIDBUS_signal_create("/com/jci/carplay", "com.jci.carplay", "DisplayDialogSignal");
        assert(JCIDBUS_add_ui32_param(&g_struct_container_dummy, 1u) == 0);
        JCIDBUS_signal_free(sx);
    }
    assert(g_free_calls == frees_before + 10);
    void *s6 = JCIDBUS_signal_create("/com/jci/carplay", "com.jci.carplay", "DisplayDialogSignal");
    assert(JCIDBUS_add_ui32_param(&g_struct_container_dummy, 1u) == 0);
    assert(JCIDBUS_signal_send((void *)1, s6) == 0);
    JCIDBUS_signal_free(s6);
    wait_agree_calls(3);

    /* 8. >4 concurrent threads: 4 tracked slots suppress, remaining 2 fail open cleanly. */
    int sends_mt = g_send_calls;
    g_bar_cnt = 0;
    pthread_t th[6];
    int ids[6];
    for (int i = 0; i < 6; ++i) {
        ids[i] = i;
        assert(pthread_create(&th[i], NULL, overflow_worker, &ids[i]) == 0);
    }
    for (int i = 0; i < 6; ++i) assert(pthread_join(th[i], NULL) == 0);
    assert(g_send_calls == sends_mt + 2);
    usleep(30000);

    close(g_pipe_fds[0]);
    close(g_pipe_fds[1]);
    puts("CARPLAY_DIALOG_OK");
    return 0;
}
"""
        )
        exe = self.folder / "carplay_dialog_host"
        cmd = [
            "clang",
            "-O1",
            "-g",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-fsanitize=address,undefined",
            "-DOC_CARPLAY_DIALOG_HOST_TEST",
            str(ROOT / "cmu/features/carplay/dialog.c"),
            str(harness),
            "-lpthread",
            "-o",
            str(exe),
        ]
        if sys.platform == "darwin":
            cmd.append("-fno-omit-frame-pointer")
        subprocess.run(cmd, check=True, capture_output=True, text=True)
        res = subprocess.run([str(exe)], check=True, capture_output=True, text=True, timeout=15)
        self.assertIn("CARPLAY_DIALOG_OK", res.stdout)


if __name__ == "__main__":
    unittest.main()

"""Check Wireless Android Auto ELF contracts (aa-nms.so) and ASan/UBSan host behavior."""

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
LLD = shutil.which("ld.lld") or next(
    (p for p in ("/opt/homebrew/opt/lld/bin/ld.lld",) if Path(p).exists()),
    None,
)


class AAWirelessInterposer(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name).resolve()

    @unittest.skipUnless(READELF and LLD, "LLVM tools required")
    def test_aa_nms_elf_layout_and_zero_relcount(self):
        subprocess.run(
            ["make", "release", "OUT=" + str(self.folder / "build")],
            cwd=ROOT,
            check=True,
            capture_output=True,
            timeout=45,
        )
        shim = self.folder / "build/aa-nms.so"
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
        self.assertIn("Library rpath: [/jci/nms:/jci/lib:/usr/lib]", report)
        self.assertEqual(
            re.findall(r"Shared library: \[([^\]]+)\]", report),
            ["blm_nms.so", "libdl.so.2"],
        )
        exports = set(re.findall(r"FUNC\s+GLOBAL\s+DEFAULT\s+\d+\s+(\S+)", report))
        self.assertEqual(exports, {"BLM_NMS_InterfaceWiFiModeChanged"})
        undefs = set(re.findall(r"\S+\s+(?:GLOBAL|WEAK)\s+DEFAULT\s+UND\s+(\S+)", report))
        self.assertEqual(undefs, {"dlsym"})

    @unittest.skipUnless(shutil.which("clang"), "clang required")
    def test_aa_nms_host_suppresses_ap_mode_only(self):
        harness = self.folder / "nms_harness.c"
        harness.write_text(
            r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

extern int BLM_NMS_InterfaceWiFiModeChanged(void *conn, const char *dest,
                                            int32_t ifc_id, int32_t mode);

static int g_calls = 0;
static void *g_last_conn = NULL;
static const char *g_last_dest = NULL;
static int32_t g_last_ifc = -1;
static int32_t g_last_mode = -1;

int mock_blm_nms_wifi_mode_changed(void *conn, const char *dest,
                                   int32_t ifc_id, int32_t mode) {
    ++g_calls;
    g_last_conn = conn;
    g_last_dest = dest;
    g_last_ifc = ifc_id;
    g_last_mode = mode;
    return 42;
}

int main(void) {
    int dummy = 7;
    /* AP mode (2) must be suppressed cleanly with return 0. */
    assert(BLM_NMS_InterfaceWiFiModeChanged(&dummy, NULL, 100, 2) == 0);
    assert(g_calls == 0);

    /* Off (0) and Client (1) pass straight through with exact args. */
    assert(BLM_NMS_InterfaceWiFiModeChanged(&dummy, "com.jci.mmui", 100, 0) == 42);
    assert(g_calls == 1 && g_last_conn == &dummy && strcmp(g_last_dest, "com.jci.mmui") == 0);
    assert(g_last_ifc == 100 && g_last_mode == 0);

    assert(BLM_NMS_InterfaceWiFiModeChanged(&dummy, NULL, 100, 1) == 42);
    assert(g_calls == 2 && g_last_dest == NULL && g_last_ifc == 100 && g_last_mode == 1);

    puts("AA_NMS_HOST_OK");
    return 0;
}
"""
        )
        exe = self.folder / "aa_nms_host"
        cmd = [
            "clang",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-DOC_AA_NMS_HOST_TEST",
            "-fsanitize=address,undefined",
            "-fno-sanitize-recover=all",
            str(ROOT / "cmu/features/aa/nms.c"),
            str(harness),
            "-o",
            str(exe),
        ]
        if sys.platform == "darwin":
            cmd.append("-fno-omit-frame-pointer")
        subprocess.run(cmd, check=True, capture_output=True, timeout=30)
        res = subprocess.run([str(exe)], capture_output=True, text=True, timeout=10)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(res.stdout.strip(), "AA_NMS_HOST_OK")

    @unittest.skipUnless(shutil.which("clang"), "clang required")
    def test_aa_wireless_host_rfcomm_ap_session_wired_precedence_and_teardown(self):
        harness = self.folder / "wireless_harness.c"
        harness.write_text(
            r"""
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

typedef struct oc_aap_update_info {
    uint32_t type;
    char ip_address[128];
    uint32_t port;
    char bssid[128];
    char ssid[128];
    char passphrase[256];
    uint32_t security_mode;
    uint32_t num_channels;
    uint32_t channels[10];
    uint32_t tcp_recv_wind;
} test_aap_update_info_t;

typedef struct oc_ap_creds {
    char ssid[128];
    char passphrase[256];
    char bssid[32];
    uint32_t freq_mhz;
    int ready;
} test_ap_creds_t;

typedef struct oc_bds_event {
    uint32_t msg_type;
    uint8_t bd_addr[6];
    char bd_addr_str[18];
    uint32_t device_id;
    uint32_t service_id;
    uint32_t service_type;
    uint32_t status;
    char pty_path[24];
    char serial[64];
} test_bds_event_t;

struct oc_aap_touch_event;

typedef void (*status_cb_t)(void *ctx, const uint32_t *info);
typedef void (*dm_en_cb_t)(void *dm_h, const void *dev_info, void *ctx);
typedef void (*dm_dis_cb_t)(void *dm_h, const void *dev_info, const void *cause, void *ctx);

extern int aap_create_session(const char *xml, void *a1, void *cbs, void *handle_out);
extern int aap_start_session(void *handle, void *start_info);
extern int aap_stop_session(void *handle);
extern int aap_destroy_session(void *handle);
extern int aap_send_stream_focus_state(void *handle, uint32_t stype, uint32_t sstate, uint8_t u);
extern int eDevMgrRegisterProcess(void **out_handle, uint32_t cap, void *cb_struct, void *ctx);
extern int eDevMgrGetDeviceSettings(void *dm_handle, void *dev_handle, uint32_t *settings);
extern void *JCIDBUS_signal_create(const char *path, const char *iface, const char *name);
extern int oc_test_bds_parse_event(uint32_t expected_type, const uint8_t *buf, size_t len,
                                   test_bds_event_t *out);
extern int oc_test_cdrp_parse_set_device_settings(uint32_t idx, test_bds_event_t *out);
extern int oc_test_cdrp_parse_connected_device(uint32_t idx, const char *serial,
                                               test_bds_event_t *out);
extern uint32_t oc_test_channel_to_freq_mhz(uint32_t ch);
extern void oc_test_handle_rfcomm_not_ready(int pty_fd);
extern int oc_test_stop_pipe_ready(void);
extern int oc_test_subscribe_service_dbus(void *conn);

static int g_wireless_on = 1;
static pthread_mutex_t g_mu = PTHREAD_MUTEX_INITIALIZER;

/* Touch mocks (touch disabled via disallowed XML path + closed dev fd). */
int mock_open_touch_dev(void) { return -1; }
int mock_ioctl(int fd, unsigned long req, void *arg) { (void)fd; (void)req; (void)arg; return -1; }
const char *mock_xml_out_path(void) { return "/nonexistent/aa.xml"; }
const char *mock_xml_tmp_path(void) { return "/nonexistent/aa.xml.tmp"; }
int mock_xml_in_allowed(const char *path) { (void)path; return 0; }
int mock_aap_send_touch_input(void *h, const struct oc_aap_touch_event *ev) {
    (void)h; (void)ev; return 0;
}

static status_cb_t g_captured_status_cb = NULL;
static int g_orig_status_calls = 0;
static uint32_t g_orig_last_status = 0;
static void orig_status_cb(void *ctx, const uint32_t *info) {
    (void)ctx;
    pthread_mutex_lock(&g_mu);
    ++g_orig_status_calls;
    g_orig_last_status = info ? info[0] : 0;
    pthread_mutex_unlock(&g_mu);
}

static int g_create_rc = 0;
int mock_aap_create_session(const char *xml, void *a1, void *cbs, void *handle_out) {
    (void)xml; (void)a1;
    if (g_create_rc != 0) return g_create_rc;
    void **arr = (void **)cbs;
    pthread_mutex_lock(&g_mu);
    g_captured_status_cb = arr ? (status_cb_t)arr[1] : NULL;
    pthread_mutex_unlock(&g_mu);
    *(uintptr_t *)handle_out = 0x55aa0001u;
    return 0;
}
int mock_aap_stop_session(void *h) { (void)h; return 0; }
int mock_aap_destroy_session(void *h) { (void)h; return 0; }
int mock_aap_send_stream_focus_state(void *h, uint32_t t, uint32_t s, uint8_t u) {
    (void)h; (void)t; (void)s; (void)u; return 0;
}

static uint32_t g_last_start_transport = 0;
int mock_aap_start_session(void *handle, void *start_info) {
    (void)handle;
    pthread_mutex_lock(&g_mu);
    memcpy(&g_last_start_transport, (const uint8_t *)start_info + 20, 4);
    pthread_mutex_unlock(&g_mu);
    return 0;
}

static int g_update_calls = 0;
static test_aap_update_info_t g_last_update;
int mock_aap_update_info(void *handle, const test_aap_update_info_t *info) {
    assert(handle != NULL);
    pthread_mutex_lock(&g_mu);
    ++g_update_calls;
    g_last_update = *info;
    pthread_mutex_unlock(&g_mu);
    return 0;
}

static void **g_retained_cb_struct = NULL;
static void **g_retained_tbl = NULL;
static dm_en_cb_t g_reg_en_cb = NULL;
static dm_dis_cb_t g_reg_dis_cb = NULL;
static void *g_reg_ctx = NULL;
static void *g_dm_fake_handle = (void *)(uintptr_t)0xdead0001u;

int mock_dm_register_process(void **out_handle, uint32_t cap, void *cb_struct, void *ctx) {
    assert(cap == 8u);
    void **cb = (void **)cb_struct;
    void **tbl = (void **)cb[3];
    pthread_mutex_lock(&g_mu);
    g_retained_cb_struct = cb;
    g_retained_tbl = tbl;
    g_reg_en_cb = (dm_en_cb_t)tbl[0];
    g_reg_dis_cb = (dm_dis_cb_t)tbl[1];
    g_reg_ctx = ctx;
    pthread_mutex_unlock(&g_mu);
    *out_handle = g_dm_fake_handle;
    return 1;
}

static int g_dm_settings_passthrough = 0;
int mock_dm_get_device_settings(void *dm_h, void *dev_h, uint32_t *settings) {
    (void)dm_h; (void)dev_h;
    pthread_mutex_lock(&g_mu);
    ++g_dm_settings_passthrough;
    pthread_mutex_unlock(&g_mu);
    settings[0] = 9; settings[1] = 8; settings[2] = 7;
    return 1;
}

static int g_now_calls = 0;
static int g_now_at_ap_start = 0;
static int g_now_at_ap_get = 0;
static int g_ap_started = 0;
static int g_ap_start_calls = 0;
static int g_ap_start_fail = 0;
static int g_ap_allow_prewarm = 0;
static int g_ap_start_attach_wired = 0;
static uint8_t g_ap_hook_wired_info[2184];
int mock_nms_should_prewarm_ap(void) {
    pthread_mutex_lock(&g_mu);
    int allow = g_ap_allow_prewarm;
    pthread_mutex_unlock(&g_mu);
    return allow;
}
int mock_nms_start_ap(void) {
    pthread_mutex_lock(&g_mu);
    ++g_ap_start_calls;
    g_now_at_ap_start = g_now_calls;
    int fail = g_ap_start_fail;
    int attach = g_ap_start_attach_wired;
    g_ap_start_attach_wired = 0;
    if (!fail) g_ap_started = 1;
    pthread_mutex_unlock(&g_mu);
    if (attach) {
        g_reg_en_cb(g_dm_fake_handle, g_ap_hook_wired_info, g_reg_ctx);
    }
    return fail ? 0 : 1;
}

static int g_ap_get_calls = 0;
int mock_nms_get_ap_creds(test_ap_creds_t *out) {
    pthread_mutex_lock(&g_mu);
    ++g_ap_get_calls;
    g_now_at_ap_get = g_now_calls;
    int on = g_ap_started;
    pthread_mutex_unlock(&g_mu);
    memset(out, 0, sizeof(*out));
    if (!on) return 0;
    snprintf(out->ssid, sizeof(out->ssid), "Mazda-test01");
    snprintf(out->passphrase, sizeof(out->passphrase), "pass12345678");
    snprintf(out->bssid, sizeof(out->bssid), "0C:D9:C1:8D:89:38");
    out->freq_mhz = 2437u;
    out->ready = 1;
    return 1;
}

static int g_bds_connect_calls = 0;
static uint8_t g_last_bds_req[44];
int mock_bds_send_connect(const uint8_t payload[44]) {
    pthread_mutex_lock(&g_mu);
    ++g_bds_connect_calls;
    memcpy(g_last_bds_req, payload, 44);
    pthread_mutex_unlock(&g_mu);
    return 1;
}

static int g_bds_disconnect_calls = 0;
static uint8_t g_last_bds_disc[44];
int mock_bds_send_disconnect(const uint8_t payload[44]) {
    pthread_mutex_lock(&g_mu);
    ++g_bds_disconnect_calls;
    memcpy(g_last_bds_disc, payload, 44);
    pthread_mutex_unlock(&g_mu);
    return 1;
}

static int g_bds_filter_enable_calls = 0;
static int g_bds_filter_clear_calls = 0;
static int g_bds_filter_fail = 0;
static int g_bds_filter_fail_calls = 0;
static uint8_t g_last_bds_filter[184];
static const test_bds_event_t *g_filter_clear_silent_push = NULL;
static const test_bds_event_t *g_filter_clear_silent_push2 = NULL;
static const test_bds_event_t *g_filter_clear_silent_push3 = NULL;
static const test_bds_event_t *g_filter_enable_silent_push = NULL;
static void push_bds_event_silent(const test_bds_event_t *ev);
int mock_bds_send_connect_filter(const uint8_t payload[184]) {
    pthread_mutex_lock(&g_mu);
    if (g_bds_filter_fail) {
        ++g_bds_filter_fail_calls;
        pthread_mutex_unlock(&g_mu);
        return 0;
    }
    memcpy(g_last_bds_filter, payload, 184);
    const test_bds_event_t *push1 = NULL;
    const test_bds_event_t *push2 = NULL;
    const test_bds_event_t *push3 = NULL;
    if (payload[0x0c] > 0) {
        ++g_bds_filter_enable_calls;
        push1 = g_filter_enable_silent_push;
        g_filter_enable_silent_push = NULL;
    } else {
        ++g_bds_filter_clear_calls;
        push1 = g_filter_clear_silent_push;
        push2 = g_filter_clear_silent_push2;
        push3 = g_filter_clear_silent_push3;
        g_filter_clear_silent_push = NULL;
        g_filter_clear_silent_push2 = NULL;
        g_filter_clear_silent_push3 = NULL;
    }
    pthread_mutex_unlock(&g_mu);
    if (push1) push_bds_event_silent(push1);
    if (push2) push_bds_event_silent(push2);
    if (push3) push_bds_event_silent(push3);
    return 1;
}

static pthread_cond_t g_cb_cv = PTHREAD_COND_INITIALIZER;
static void push_bds_event(const test_bds_event_t *ev);

typedef struct {
    int id;
    int subscribe;
    int connected;
} mock_dbus_conn_t;

static mock_dbus_conn_t g_dbus_conns[128];
static int g_dbus_next_conn = 0;
static mock_dbus_conn_t *g_dbus_cur_conn = NULL;
static int g_dbus_open_sub_calls = 0;
static int g_dbus_open_sendonly_calls = 0;
static int g_dbus_close_calls = 0;
static int g_dbus_open_fail = 0;

static int g_bca_lock_calls = 0;
static int g_bca_unlock_calls = 0;
static int g_bca_lock_state = 0; /* simulated jciBCA gs_isADDLock receiver state */
/* 0=normal(1), 1=fail(0), 2=ambiguous lock drop(-1, receiver=1),
 * 3=fail unlock once then succeed, 4=fail unlock once + inject CarPlay lock on subscribed conn */
static int g_bca_lock_mode = 0;
static int g_bca_lock_fail_calls = 0;
static int g_lock_pause = 0;
static int g_lock_in_flight = 0;
static void *g_detach_on_unlock_info = NULL;
static int g_detach_on_unlock_done = 0;

int mock_bca_set_add_lock(void *conn_v, int lock) {
    mock_dbus_conn_t *c = (mock_dbus_conn_t *)conn_v;
    pthread_mutex_lock(&g_mu);
    if (!lock && g_detach_on_unlock_info) {
        void *info = g_detach_on_unlock_info;
        g_detach_on_unlock_info = NULL;
        pthread_mutex_unlock(&g_mu);
        uint8_t cause[8] = {0};
        g_reg_dis_cb(g_dm_fake_handle, info, cause, g_reg_ctx);
        pthread_mutex_lock(&g_mu);
        g_detach_on_unlock_done = 1;
    }
    if (!c || !c->connected) {
        ++g_bca_lock_fail_calls;
        pthread_mutex_unlock(&g_mu);
        return 0;
    }
    int mode = g_bca_lock_mode;
    if (mode == 1) {
        ++g_bca_lock_fail_calls;
        pthread_mutex_unlock(&g_mu);
        return 0;
    }
    if (mode == 2) {
        if (lock) {
            ++g_bca_lock_calls;
            g_bca_lock_state = 1;
            pthread_mutex_unlock(&g_mu);
            return -1;
        }
        ++g_bca_lock_fail_calls;
        pthread_mutex_unlock(&g_mu);
        return 0;
    }
    if (mode == 3 && !lock) {
        ++g_bca_lock_fail_calls;
        g_bca_lock_mode = 0;
        pthread_mutex_unlock(&g_mu);
        return 0;
    }
    if (mode == 4 && !lock) {
        ++g_bca_lock_fail_calls;
        g_bca_lock_mode = 0;
        g_bca_lock_state = 1; /* stock CarPlay acquired the shared lock */
        pthread_mutex_unlock(&g_mu);
        test_bds_event_t cp = {0};
        cp.msg_type = 1001u;
        push_bds_event(&cp);
        return 0;
    }
    if (lock) ++g_bca_lock_calls;
    else ++g_bca_unlock_calls;
    g_bca_lock_state = lock ? 1 : 0;
    if (lock && g_lock_pause) {
        g_lock_in_flight = 1;
        pthread_cond_broadcast(&g_cb_cv);
        while (g_lock_pause) {
            pthread_cond_wait(&g_cb_cv, &g_mu);
        }
        g_lock_in_flight = 0;
    }
    pthread_mutex_unlock(&g_mu);
    return 1;
}

static int g_sig_dummy = 0;
static int g_sig_pool[16];
static int g_sig_pool_idx = 0;
static int g_sig_pause = 0;
static int g_sig_in_flight = 0;
void *mock_jcidbus_signal_create(const char *path, const char *iface, const char *name) {
    (void)path;
    (void)iface;
    pthread_mutex_lock(&g_mu);
    if (g_sig_pause && name && strcmp(name, "NotifyBTConnectionComplete") == 0) {
        g_sig_in_flight = 1;
        pthread_cond_broadcast(&g_cb_cv);
        while (g_sig_pause) {
            pthread_cond_wait(&g_cb_cv, &g_mu);
        }
        g_sig_in_flight = 0;
    }
    void *ret = (name && strcmp(name, "MDModeDisplayFirstDialog") == 0)
                    ? (void *)&g_sig_pool[g_sig_pool_idx++ % 16]
                    : (void *)&g_sig_dummy;
    pthread_mutex_unlock(&g_mu);
    return ret;
}

static int g_aa_warn_on = 0;
static int g_aa_agree_calls = 0;
static int g_aa_agree_fail = 0;
static int g_sig_send_calls = 0;
static int g_sig_free_calls = 0;
static int g_sig_add_bool_rc = 0;
int mock_aa_warning_enabled(void) {
    pthread_mutex_lock(&g_mu);
    int v = g_aa_warn_on;
    pthread_mutex_unlock(&g_mu);
    return v;
}
int mock_aa_send_agree(void) {
    pthread_mutex_lock(&g_mu);
    if (g_aa_agree_fail) {
        pthread_mutex_unlock(&g_mu);
        return 0;
    }
    ++g_aa_agree_calls;
    pthread_mutex_unlock(&g_mu);
    return 1;
}
int mock_jcidbus_add_boolean_param(void *container, int val) {
    (void)container;
    (void)val;
    pthread_mutex_lock(&g_mu);
    int rc = g_sig_add_bool_rc;
    pthread_mutex_unlock(&g_mu);
    return rc;
}
int mock_jcidbus_signal_send(void *conn, void *sig) {
    (void)conn;
    (void)sig;
    pthread_mutex_lock(&g_mu);
    ++g_sig_send_calls;
    pthread_mutex_unlock(&g_mu);
    return 0;
}
void mock_jcidbus_signal_free(void *sig) {
    (void)sig;
    pthread_mutex_lock(&g_mu);
    ++g_sig_free_calls;
    pthread_mutex_unlock(&g_mu);
}

static int g_pty_pair[2] = {-1, -1};
static int g_pty_open_calls = 0;
static int g_carplay_active = 0;
static int g_cp_active_pause = 0;
static int g_cp_active_in_flight = 0;
static const test_bds_event_t *g_cp_active_silent_push = NULL;
static void push_bds_event_silent(const test_bds_event_t *ev);

int mock_carplay_is_active(void) {
    pthread_mutex_lock(&g_mu);
    const test_bds_event_t *silent = g_cp_active_silent_push;
    g_cp_active_silent_push = NULL;
    if (g_cp_active_pause) {
        g_cp_active_in_flight = 1;
        pthread_cond_broadcast(&g_cb_cv);
        while (g_cp_active_pause) {
            pthread_cond_wait(&g_cb_cv, &g_mu);
        }
        g_cp_active_in_flight = 0;
    }
    int v = g_carplay_active;
    pthread_mutex_unlock(&g_mu);
    if (silent) {
        push_bds_event_silent(silent);
    }
    return v;
}

int mock_open_pty(const char *path) {
    assert(strncmp(path, "/dev/pts/", 9) == 0);
    pthread_mutex_lock(&g_mu);
    ++g_pty_open_calls;
    int fd = g_pty_pair[0];
    g_pty_pair[0] = -1;
    pthread_mutex_unlock(&g_mu);
    return fd;
}

static int g_dbus_pipe[2] = {-1, -1};
#define TEST_BDS_Q_CAP 128
static test_bds_event_t g_bds_q[TEST_BDS_Q_CAP];
static int g_bds_head = 0, g_bds_tail = 0;
static const test_bds_event_t *g_pop_empty_silent_push = NULL;
static int g_close_q_remaining = -1;
static const char *g_add_match_fail_substr = NULL;
static int g_add_match_fail_once = 0;

int mock_dbus_add_match(void *conn_v, const char *rule, int timeout_ms) {
    (void)conn_v;
    (void)timeout_ms;
    pthread_mutex_lock(&g_mu);
    int fail = 0;
    if (g_add_match_fail_substr && rule && strstr(rule, g_add_match_fail_substr) != NULL) {
        fail = 1;
        if (g_add_match_fail_once) {
            g_add_match_fail_substr = NULL;
            g_add_match_fail_once = 0;
        }
    }
    pthread_mutex_unlock(&g_mu);
    return fail ? 0 : 1;
}

void *mock_dbus_open(int subscribe, int *fd_out) {
    pthread_mutex_lock(&g_mu);
    if (fd_out) *fd_out = -1;
    if (g_dbus_open_fail) {
        pthread_mutex_unlock(&g_mu);
        return NULL;
    }
    assert(g_dbus_next_conn < 128);
    mock_dbus_conn_t *c = &g_dbus_conns[g_dbus_next_conn++];
    c->id = g_dbus_next_conn;
    c->subscribe = subscribe;
    c->connected = 1;
    if (subscribe) ++g_dbus_open_sub_calls;
    else ++g_dbus_open_sendonly_calls;
    g_dbus_cur_conn = c;
    if (fd_out) *fd_out = g_dbus_pipe[0];
    pthread_mutex_unlock(&g_mu);
    return c;
}

int mock_dbus_is_connected(void *conn_v) {
    mock_dbus_conn_t *c = (mock_dbus_conn_t *)conn_v;
    pthread_mutex_lock(&g_mu);
    int ok = (c && c->connected) ? 1 : 0;
    pthread_mutex_unlock(&g_mu);
    return ok;
}

void mock_dbus_close(void *conn_v) {
    mock_dbus_conn_t *c = (mock_dbus_conn_t *)conn_v;
    pthread_mutex_lock(&g_mu);
    if (c) {
        c->connected = 0;
        if (g_dbus_cur_conn == c) g_dbus_cur_conn = NULL;
        g_close_q_remaining = (g_bds_tail - g_bds_head + TEST_BDS_Q_CAP) % TEST_BDS_Q_CAP;
        ++g_dbus_close_calls;
    }
    pthread_mutex_unlock(&g_mu);
}

int mock_dbus_pop_bds_event(void *conn_v, test_bds_event_t *out) {
    mock_dbus_conn_t *c = (mock_dbus_conn_t *)conn_v;
    pthread_mutex_lock(&g_mu);
    if (!c || !c->subscribe) {
        pthread_mutex_unlock(&g_mu);
        return 0;
    }
    if (g_bds_head == g_bds_tail) {
        char drain[16];
        while (read(g_dbus_pipe[0], drain, sizeof(drain)) > 0) {}
        const test_bds_event_t *delayed = g_pop_empty_silent_push;
        g_pop_empty_silent_push = NULL;
        if (delayed) {
            int next = (g_bds_tail + 1) % TEST_BDS_Q_CAP;
            assert(next != g_bds_head);
            g_bds_q[g_bds_tail] = *delayed;
            g_bds_tail = next;
        }
        pthread_mutex_unlock(&g_mu);
        return 0;
    }
    *out = g_bds_q[g_bds_head];
    g_bds_head = (g_bds_head + 1) % TEST_BDS_Q_CAP;
    if (g_bds_head == g_bds_tail) {
        char drain[16];
        while (read(g_dbus_pipe[0], drain, sizeof(drain)) > 0) {}
    }
    pthread_mutex_unlock(&g_mu);
    return 1;
}

static void push_bds_event_silent(const test_bds_event_t *ev) {
    /* Enqueue without signaling g_dbus_pipe[1], simulating libdbus buffering an
     * arriving signal into userspace during a synchronous RPC so poll() won't wake. */
    pthread_mutex_lock(&g_mu);
    int next = (g_bds_tail + 1) % TEST_BDS_Q_CAP;
    assert(next != g_bds_head);
    g_bds_q[g_bds_tail] = *ev;
    g_bds_tail = next;
    pthread_mutex_unlock(&g_mu);
}

static void push_bds_event(const test_bds_event_t *ev) {
    push_bds_event_silent(ev);
    char b = 1;
    assert(write(g_dbus_pipe[1], &b, 1) == 1);
}

static uint32_t g_clock_ms = 1000u;
uint32_t mock_now_ms(void) {
    pthread_mutex_lock(&g_mu);
    ++g_now_calls;
    uint32_t v = g_clock_ms;
    pthread_mutex_unlock(&g_mu);
    return v;
}
int mock_aa_wireless_enabled(void) { return g_wireless_on; }

/* Captured DevMgr callbacks delivered to blmjciaapa. */
static int g_en_calls = 0;
static int g_dis_calls = 0;
static void *g_en_handles[256];
static int g_en_bca_locked[256];
static void *g_dis_handles[256];
static int g_dis_bca_locked[256];
static uint8_t g_last_en_info[2184];

/* Synchronization hooks for deterministic concurrency tests (R2 Findings #1 & #2). */
static int g_en_pause = 0;
static int g_en_in_flight = 0;
static int g_dis_pause = 0;
static int g_dis_hook_mode = 0; /* 1 = inject 0x0300, 2 = signal & wait for destroy */
static int g_dis_in_flight = 0;

static void blm_enabled_cb(void *dm_h, const void *dev_info, void *ctx) {
    assert(dm_h == g_dm_fake_handle);
    (void)ctx;
    void *h = NULL;
    if (dev_info) memcpy(&h, (const uint8_t *)dev_info + 4, sizeof(h));
    pthread_mutex_lock(&g_mu);
    assert(g_en_calls < 256);
    g_en_bca_locked[g_en_calls] = g_bca_lock_state;
    g_en_handles[g_en_calls++] = h;
    if (dev_info) memcpy(g_last_en_info, dev_info, sizeof(g_last_en_info));
    if (g_en_pause) {
        g_en_in_flight = 1;
        pthread_cond_broadcast(&g_cb_cv);
        while (g_en_pause) {
            pthread_cond_wait(&g_cb_cv, &g_mu);
        }
        g_en_in_flight = 0;
    }
    pthread_mutex_unlock(&g_mu);
}

static void blm_disabled_cb(void *dm_h, const void *dev_info, const void *cause, void *ctx) {
    assert(dm_h == g_dm_fake_handle);
    (void)cause; (void)ctx;
    void *h = NULL;
    if (dev_info) memcpy(&h, (const uint8_t *)dev_info + 4, sizeof(h));
    pthread_mutex_lock(&g_mu);
    assert(g_dis_calls < 256);
    g_dis_bca_locked[g_dis_calls] = g_bca_lock_state;
    g_dis_handles[g_dis_calls++] = h;
    int hook = g_dis_hook_mode;
    g_dis_hook_mode = 0;
    if (hook == 2) {
        g_dis_in_flight = 1;
        pthread_cond_broadcast(&g_cb_cv);
    }
    if (g_dis_pause) {
        g_dis_in_flight = 1;
        pthread_cond_broadcast(&g_cb_cv);
        while (g_dis_pause) {
            pthread_cond_wait(&g_cb_cv, &g_mu);
        }
        g_dis_in_flight = 0;
    }
    pthread_mutex_unlock(&g_mu);
    if (hook == 1) {
        uint32_t tcp_disc[2] = {0x0300u, 0u};
        g_captured_status_cb(NULL, tcp_disc);
    } else if (hook == 2) {
        /* Give main thread time to enter stop_supervisor_life_locked() and wait in join. */
        usleep(60000);
    }
}

static int read_frame(int fd, uint16_t *msg_id, uint8_t *payload, size_t cap, size_t *plen_out) {
    uint8_t hdr[4];
    size_t got = 0;
    for (int tries = 0; tries < 200 && got < 4; ++tries) {
        ssize_t r = read(fd, hdr + got, 4 - got);
        if (r > 0) { got += (size_t)r; continue; }
        if (r < 0 && (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR)) {
            usleep(10000);
            continue;
        }
        return 0;
    }
    if (got != 4) return 0;
    uint16_t plen = (uint16_t)(((uint16_t)hdr[0] << 8) | hdr[1]);
    *msg_id = (uint16_t)(((uint16_t)hdr[2] << 8) | hdr[3]);
    assert(plen <= cap);
    got = 0;
    for (int tries = 0; tries < 200 && got < plen; ++tries) {
        ssize_t r = read(fd, payload + got, plen - got);
        if (r > 0) { got += (size_t)r; continue; }
        if (r < 0 && (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR)) {
            usleep(10000);
            continue;
        }
        return 0;
    }
    assert(got == plen);
    *plen_out = plen;
    return 1;
}

static void write_frame(int fd, uint16_t msg_id, const uint8_t *payload, uint16_t plen) {
    uint8_t hdr[4] = {
        (uint8_t)(plen >> 8), (uint8_t)(plen & 0xff),
        (uint8_t)(msg_id >> 8), (uint8_t)(msg_id & 0xff)
    };
    assert(write(fd, hdr, 4) == 4);
    if (plen > 0) assert(write(fd, payload, plen) == plen);
}

static void *bt_done_thread(void *arg) {
    (void)arg;
    assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete") ==
           &g_sig_dummy);
    return NULL;
}

static void *destroy_thread(void *arg) {
    assert(aap_destroy_session(arg) == 0);
    return NULL;
}

static void wait_cond(int *counter, int want, int line) {
    for (int i = 0; i < 250; ++i) {
        pthread_mutex_lock(&g_mu);
        int cur = *counter;
        pthread_mutex_unlock(&g_mu);
        if (cur >= want) return;
        usleep(10000);
    }
    fprintf(stderr, "line %d: timed out waiting for %d (got %d)\n", line, want, *counter);
    assert(0);
}

int main(int argc, char **argv) {
    assert(argc == 2);
    assert(pipe(g_dbus_pipe) == 0);
    assert(fcntl(g_dbus_pipe[0], F_SETFL, O_NONBLOCK) == 0);

    void *dm_tbl[3] = {(void *)blm_enabled_cb, (void *)blm_disabled_cb, NULL};
    void *dm_cbs[5] = {NULL, NULL, NULL, dm_tbl, NULL};
    void *dm_h = NULL;

    if (strcmp(argv[1], "disabled") == 0) {
        g_wireless_on = 0;
        assert(eDevMgrRegisterProcess(&dm_h, 8u, dm_cbs, NULL) == 1);
        /* Disabled mode passes original callbacks directly without wrapping. */
        assert(g_reg_en_cb == blm_enabled_cb && g_reg_dis_cb == blm_disabled_cb);
        uint32_t s[3] = {0};
        assert(eDevMgrGetDeviceSettings(dm_h, (void *)(uintptr_t)0xaa02u, s) == 1);
        assert(g_dm_settings_passthrough == 1 && s[0] == 9);
        uint8_t start_info[64] = {0};
        uint32_t usb_t = 1u;
        memcpy(start_info + 20, &usb_t, 4);
        assert(aap_start_session((void *)1, start_info) == 0);
        assert(g_last_start_transport == 1u);

        /* Unit-test channel_to_freq_mhz and bds_parse_event (52B disconnect + 72B connect + bounds). */
        assert(oc_test_channel_to_freq_mhz(1u) == 2412u);
        assert(oc_test_channel_to_freq_mhz(6u) == 2437u);
        assert(oc_test_channel_to_freq_mhz(11u) == 2462u);
        assert(oc_test_channel_to_freq_mhz(14u) == 2484u);
        assert(oc_test_channel_to_freq_mhz(36u) == 5180u);
        assert(oc_test_channel_to_freq_mhz(149u) == 5745u);
        assert(oc_test_channel_to_freq_mhz(0u) == 2437u);

        uint8_t bds_raw[72] = {0};
        uint32_t u32 = 130u; memcpy(bds_raw + 0x00, &u32, 4);
        uint8_t addr[6] = {0x74, 0x74, 0x46, 0xB0, 0xED, 0x51};
        memcpy(bds_raw + 0x08, addr, 6);
        memcpy(bds_raw + 0x0e, "74:74:46:B0:ED:51", 17);
        u32 = 3u; memcpy(bds_raw + 0x20, &u32, 4);
        u32 = 15u; memcpy(bds_raw + 0x24, &u32, 4);
        u32 = 0x4000u; memcpy(bds_raw + 0x28, &u32, 4);
        u32 = 100u; memcpy(bds_raw + 0x2c, &u32, 4);
        memcpy(bds_raw + 0x30, "/dev/pts/0", 10);
        test_bds_event_t parsed = {0};
        assert(oc_test_bds_parse_event(130u, bds_raw, 72u, &parsed) == 1);
        assert(parsed.device_id == 3u && parsed.service_id == 15u && parsed.service_type == 0x4000u);
        assert(parsed.status == 100u && strcmp(parsed.pty_path, "/dev/pts/0") == 0);
        assert(strcmp(parsed.bd_addr_str, "74:74:46:B0:ED:51") == 0);
        /* Truncated & mismatched payloads must fail closed. */
        assert(oc_test_bds_parse_event(130u, bds_raw, 40u, &parsed) == 0);
        assert(oc_test_bds_parse_event(131u, bds_raw, 72u, &parsed) == 0);
        /* 52-byte SignalDisconnected_cb (zeroed tail at 0x30) parses cleanly. */
        memset(bds_raw + 0x30, 0, 20);
        u32 = 131u; memcpy(bds_raw + 0x00, &u32, 4);
        assert(oc_test_bds_parse_event(131u, bds_raw, 52u, &parsed) == 1);
        assert(parsed.msg_type == 131u && parsed.service_id == 15u && parsed.pty_path[0] == '\0');

        /* CDRP parser helpers: SetDeviceSettings(1,4) and ConnectedDeviceSignal(0,1). */
        assert(oc_test_cdrp_parse_set_device_settings(1u, &parsed) == 1);
        assert(parsed.msg_type == 1003u && parsed.status == 1u);
        assert(oc_test_cdrp_parse_set_device_settings(4u, &parsed) == 1);
        assert(parsed.msg_type == 1003u && parsed.status == 4u);
        assert(oc_test_cdrp_parse_set_device_settings(0u, &parsed) == 0);
        assert(oc_test_cdrp_parse_set_device_settings(2u, &parsed) == 0);
        assert(oc_test_cdrp_parse_set_device_settings(3u, &parsed) == 0);
        assert(oc_test_cdrp_parse_set_device_settings(1u, NULL) == 0);

        assert(oc_test_cdrp_parse_connected_device(1u, "IPHONE_SER_1", &parsed) == 1);
        assert(parsed.msg_type == 1008u && parsed.status == 1u &&
               strcmp(parsed.serial, "IPHONE_SER_1") == 0);
        assert(oc_test_cdrp_parse_connected_device(0u, "IPHONE_SER_1", &parsed) == 1);
        assert(parsed.msg_type == 1008u && parsed.status == 0u &&
               strcmp(parsed.serial, "IPHONE_SER_1") == 0);
        assert(oc_test_cdrp_parse_connected_device(0u, "", &parsed) == 1);
        assert(parsed.msg_type == 1008u && parsed.status == 0u && parsed.serial[0] == '\0');
        assert(oc_test_cdrp_parse_connected_device(2u, "IAP_DEV", &parsed) == 0);
        assert(oc_test_cdrp_parse_connected_device(3u, "AA_DEV", &parsed) == 0);
        assert(oc_test_cdrp_parse_connected_device(4u, "MTP_DEV", &parsed) == 0);
        assert(oc_test_cdrp_parse_connected_device(1u, NULL, &parsed) == 0);
        assert(oc_test_cdrp_parse_connected_device(0u, "SER", NULL) == 0);

        /* WifiInfoRequest arriving before AP creds are ready writes nothing (R2 Finding #6). */
        int sp_nr[2] = {-1, -1};
        assert(socketpair(AF_UNIX, SOCK_STREAM, 0, sp_nr) == 0);
        assert(fcntl(sp_nr[1], F_SETFL, O_NONBLOCK) == 0);
        oc_test_handle_rfcomm_not_ready(sp_nr[0]);
        uint8_t nr_byte = 0;
        assert(read(sp_nr[1], &nr_byte, 1) < 0 && (errno == EAGAIN || errno == EWOULDBLOCK));
        close(sp_nr[0]);
        close(sp_nr[1]);

        /* M4: subscribe_service_dbus requires OpenConnectCtl AddMatch, while CDRP SetDeviceSettings
         * eavesdrop remains best-effort. */
        g_add_match_fail_substr = "OpenConnectCtl";
        g_add_match_fail_once = 0;
        assert(oc_test_subscribe_service_dbus((void *)1) == 0);
        g_add_match_fail_substr = "SetDeviceSettings";
        assert(oc_test_subscribe_service_dbus((void *)1) == 1);
        g_add_match_fail_substr = NULL;
        assert(oc_test_subscribe_service_dbus((void *)1) == 1);

        puts("AA_WIRELESS_DISABLED_OK");
        return 0;
    }

    g_wireless_on = 1;
    {
        void *dm_tbl_tmp[3] = {(void *)blm_enabled_cb, (void *)blm_disabled_cb, NULL};
        void *dm_cbs_tmp[5] = {NULL, NULL, NULL, dm_tbl_tmp, NULL};
        assert(eDevMgrRegisterProcess(&dm_h, 8u, dm_cbs_tmp, (void *)0x1234) == 1);
    }
    /* Verify pointer retention past caller stack scope (Major #7): retained pointers stay valid! */
    assert(g_retained_cb_struct != NULL && g_retained_cb_struct[3] == g_retained_tbl);
    assert((dm_en_cb_t)g_retained_tbl[0] == g_reg_en_cb && g_reg_en_cb != blm_enabled_cb);
    assert((dm_dis_cb_t)g_retained_tbl[1] == g_reg_dis_cb && g_reg_dis_cb != blm_disabled_cb);

    void *aap_cbs[19] = {0};
    aap_cbs[1] = (void *)orig_status_cb;
    uintptr_t aap_h = 0;
    assert(aap_create_session("/etc/aap_system_attributes.xml", NULL, aap_cbs, &aap_h) == 0);
    assert(g_captured_status_cb != NULL && g_captured_status_cb != orig_status_cb);

    /* Failed aap_create_session must restore prior status_cb (Minor #13). */
    void *bad_cbs[19] = {0};
    uintptr_t bad_h = 0;
    g_create_rc = 0x101;
    assert(aap_create_session("/etc/aap_system_attributes.xml", NULL, bad_cbs, &bad_h) == 0x101);
    g_create_rc = 0;

    /* 1. HFP connect schedules outbound BDS_SIGIN_CONNECT after 1500 ms;
     *    cross-profile A2DP disconnect must NOT cancel HFP's pending connect (Nit #19). */
    test_bds_event_t hfp = {0};
    hfp.msg_type = 130u;
    uint8_t mac[6] = {0x74, 0x74, 0x46, 0xB0, 0xED, 0x51};
    memcpy(hfp.bd_addr, mac, 6);
    snprintf(hfp.bd_addr_str, sizeof(hfp.bd_addr_str), "74:74:46:B0:ED:51");
    hfp.device_id = 3u;
    hfp.service_id = 1u;
    hfp.service_type = 0x100u;
    hfp.status = 100u;
    push_bds_event(&hfp);
    test_bds_event_t a2dp_disc = hfp;
    a2dp_disc.msg_type = 131u;
    a2dp_disc.service_id = 2u;
    push_bds_event(&a2dp_disc);
    usleep(50000);
    pthread_mutex_lock(&g_mu);
    g_clock_ms = 3000u;
    pthread_mutex_unlock(&g_mu);
    wait_cond(&g_bds_connect_calls, 1, __LINE__);
    assert(memcmp(g_last_bds_req + 0x08, mac, 6) == 0);
    assert(strcmp((const char *)(g_last_bds_req + 0x0e), "74:74:46:B0:ED:51") == 0);
    uint32_t req_dev = 0, req_svc = 0, req_type = 0;
    memcpy(&req_dev, g_last_bds_req + 0x20, 4);
    memcpy(&req_svc, g_last_bds_req + 0x24, 4);
    memcpy(&req_type, g_last_bds_req + 0x28, 4);
    assert(req_dev == 3u && req_svc == 15u && req_type == 0x4000u);

    /* 2a. AP start failure aborts cleanly without opening PTY or calling aap_update_info,
     *     and clears the early WPP A2DP pre-block filter (#320). */
    test_bds_event_t spp = hfp;
    spp.service_id = 15u;
    spp.service_type = 0x4000u;
    snprintf(spp.pty_path, sizeof(spp.pty_path), "/dev/pts/0");
    pthread_mutex_lock(&g_mu);
    g_ap_start_fail = 1;
    pthread_mutex_unlock(&g_mu);
    test_bds_event_t flt_echo = {0};
    flt_echo.msg_type = 127u;
    push_bds_event(&spp);
    wait_cond(&g_ap_start_calls, 1, __LINE__);
    wait_cond(&g_bds_filter_enable_calls, 1, __LINE__);
    wait_cond(&g_bds_filter_clear_calls, 1, __LINE__);
    push_bds_event(&flt_echo);
    push_bds_event(&flt_echo);
    usleep(30000);
    assert(g_update_calls == 0 && g_pty_open_calls == 0);
    pthread_mutex_lock(&g_mu);
    g_ap_start_fail = 0;
    g_ap_start_calls = 0;
    pthread_mutex_unlock(&g_mu);

    /* 2. BDS_SIGOUT_CONNECTED(service=15, /dev/pts/0) immediately installs the early A2DP
     *    blocklist (#320), starts AP, pushes aap_update_info, and runs WPP handshake
     *    (WifiStartRequest, WifiVersionResponse, WifiInfoResponse). */
    assert(socketpair(AF_UNIX, SOCK_STREAM, 0, g_pty_pair) == 0);
    assert(fcntl(g_pty_pair[0], F_SETFL, O_NONBLOCK) == 0);
    assert(fcntl(g_pty_pair[1], F_SETFL, O_NONBLOCK) == 0);
    int phone_fd = g_pty_pair[1];

    push_bds_event(&spp);

    wait_cond(&g_bds_filter_enable_calls, 2, __LINE__);
    push_bds_event(&flt_echo);
    wait_cond(&g_update_calls, 1, __LINE__);
    assert(g_ap_start_calls == 1);
    assert(g_last_update.type == 1u);
    assert(strcmp(g_last_update.ip_address, "192.168.100.1") == 0);
    assert(g_last_update.port == 5277u);
    assert(strcmp(g_last_update.ssid, "Mazda-test01") == 0);
    assert(strcmp(g_last_update.passphrase, "pass12345678") == 0);
    assert(strcmp(g_last_update.bssid, "0C:D9:C1:8D:89:38") == 0);
    assert(g_last_update.security_mode == 8u);
    assert(g_last_update.num_channels == 1u && g_last_update.channels[0] == 2437u);
    assert(g_last_update.tcp_recv_wind == 262144u);

    /* Read WifiStartRequest (msg_id=1). */
    uint16_t mid = 0;
    uint8_t buf[512];
    size_t plen = 0;
    assert(read_frame(phone_fd, &mid, buf, sizeof(buf), &plen));
    assert(mid == 1u && plen > 0);
    assert(memmem(buf, plen, "192.168.100.1", 13) != NULL);

    /* Send WifiVersionRequest (msg_id=4) fragmented 1 byte at a time -> expect WifiVersionResponse. */
    uint8_t vreq[4] = {0x00, 0x00, 0x00, 0x04};
    for (int i = 0; i < 4; ++i) {
        assert(write(phone_fd, &vreq[i], 1) == 1);
        usleep(5000);
    }
    assert(read_frame(phone_fd, &mid, buf, sizeof(buf), &plen));
    assert(mid == 5u && plen == 6u);

    /* Send WifiInfoRequest (msg_id=2) -> expect WifiInfoResponse (msg_id=3) with SSID/pass/BSSID. */
    write_frame(phone_fd, 2u, NULL, 0);
    assert(read_frame(phone_fd, &mid, buf, sizeof(buf), &plen));
    assert(mid == 3u && plen > 30u);
    assert(memmem(buf, plen, "Mazda-test01", 12) != NULL);
    assert(memmem(buf, plen, "pass12345678", 12) != NULL);
    assert(memmem(buf, plen, "0C:D9:C1:8D:89:38", 17) != NULL);

    /* Oversized frame (plen=600 > 512) closes PTY cleanly without crash. */
    uint8_t bad_hdr[4] = {0x02, 0x58, 0x00, 0x02};
    assert(write(phone_fd, bad_hdr, 4) == 4);
    for (int i = 0; i < 100; ++i) {
        uint8_t z;
        ssize_t r = read(phone_fd, &z, 1);
        if (r == 0) break;
        usleep(10000);
    }
    close(phone_fd);

    /* 2b. Wired USB attaching during ensure_ap_and_push_info suppresses PTY open (R2 Finding #4). */
    void *hook_wired_h = (void *)(uintptr_t)0x2468u;
    memset(g_ap_hook_wired_info, 0, sizeof(g_ap_hook_wired_info));
    memcpy(g_ap_hook_wired_info + 4, &hook_wired_h, sizeof(hook_wired_h));
    int pty_before_hook = g_pty_open_calls;
    pthread_mutex_lock(&g_mu);
    g_ap_started = 0;
    g_ap_start_attach_wired = 1;
    pthread_mutex_unlock(&g_mu);
    push_bds_event(&spp);
    wait_cond(&g_ap_start_calls, 2, __LINE__);
    usleep(30000);
    assert(g_pty_open_calls == pty_before_hook);
    assert(g_en_calls == 1 && g_en_handles[0] == hook_wired_h);
    uint8_t hook_cause[8] = {0};
    g_reg_dis_cb(dm_h, g_ap_hook_wired_info, hook_cause, g_reg_ctx);
    assert(g_dis_calls == 1 && g_dis_handles[0] == hook_wired_h);
    /* Wired attach during 2b cleared the early A2DP pre-block filter. */
    wait_cond(&g_bds_filter_clear_calls, 2, __LINE__);
    push_bds_event(&flt_echo);
    usleep(20000);
    pthread_mutex_lock(&g_mu);
    g_en_calls = 0;
    g_dis_calls = 0;
    g_bds_filter_enable_calls = 0;
    g_bds_filter_clear_calls = 0;
    pthread_mutex_unlock(&g_mu);

    /* 3. TCP connect (0x303) triggers synthetic DevMgrEnabledCapCb(0xaa02) +
     *    known-allowed eDevMgrGetDeviceSettings + AAP_TRANSPORT_WIFI rewrite +
     *    BlueGo AVDTP (A2DP) blocklist for the active peer + A2DP disconnect if active. */
    test_bds_event_t a2dp_conn = hfp;
    a2dp_conn.service_id = 2u;
    a2dp_conn.service_type = 0x10u;
    push_bds_event(&a2dp_conn);
    usleep(30000);
    /* SPP happened at t=3000ms -> HFP/A2DP within 15s cooldown must NOT trigger extra outbound connect! */
    assert(g_bds_connect_calls == 1);
    /* jciBCA ADD lock must NOT fire before Wireless AA TCP session is active (boot HFP needs it). */
    assert(g_bca_lock_calls == 0 && g_bca_unlock_calls == 0 && g_bca_lock_state == 0);

    uint32_t tcp_conn[2] = {0x0303u, 0u};
    g_captured_status_cb(NULL, tcp_conn);
    wait_cond(&g_en_calls, 1, __LINE__);
    wait_cond(&g_bds_filter_enable_calls, 1, __LINE__);
    wait_cond(&g_bds_disconnect_calls, 1, __LINE__);
    /* jciBCA ADD lock MUST stay unlocked until aap_start_session() has started the
     * wireless session AND ActivateAapSession() emits NotifyBTConnectionComplete, so
     * a stale completion from an older session or pre-start noise cannot stall jciBCA. */
    assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "AOASessionStatus") == &g_sig_dummy);
    assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete") ==
           &g_sig_dummy);
    usleep(40000);
    assert(g_bca_lock_calls == 0 && g_bca_lock_state == 0);

    uint8_t start_info[64] = {0};
    uint32_t usb_t = 1u;
    uintptr_t bogus_aap = 0x9999u;
    memcpy(start_info + 20, &usb_t, 4);
    /* Wrong handle must not rewrite transport (Major #9). */
    assert(aap_start_session(&bogus_aap, start_info) == 0);
    assert(g_last_start_transport == 1u);
    /* Matching handle rewrites to Wi-Fi (2) AND restores caller buffer to 1! */
    assert(aap_start_session(&aap_h, start_info) == 0);
    assert(g_last_start_transport == 2u);
    uint32_t restored_t = 0;
    memcpy(&restored_t, start_info + 20, 4);
    assert(restored_t == 1u);
    /* Retry while wireless is still active continues to use Wi-Fi (2). */
    assert(aap_start_session(&aap_h, start_info) == 0);
    assert(g_last_start_transport == 2u);

    assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete") ==
           &g_sig_dummy);
    wait_cond(&g_bca_lock_calls, 1, __LINE__);
    assert(g_bca_lock_state == 1 && g_bca_unlock_calls == 0);
    {
        uint32_t f_cmd = 0, f_len = 0, f_mode = 99, f_svctype = 0;
        memcpy(&f_cmd, g_last_bds_filter + 0x00, 4);
        memcpy(&f_len, g_last_bds_filter + 0x04, 4);
        memcpy(&f_mode, g_last_bds_filter + 0x08, 4);
        memcpy(&f_svctype, g_last_bds_filter + 0x1c, 4);
        assert(f_cmd == 26u && f_len == 184u && f_mode == 0u);
        assert(g_last_bds_filter[0x0c] == 1u);
        assert(memcmp(g_last_bds_filter + 0x10, mac, 6) == 0);
        assert(g_last_bds_filter[0x16] == 1u && g_last_bds_filter[0x18] == 2u);
        assert(f_svctype == 16u);

        uint32_t d_cmd = 0, d_len = 0, d_dev = 0, d_svc = 0;
        memcpy(&d_cmd, g_last_bds_disc + 0x00, 4);
        memcpy(&d_len, g_last_bds_disc + 0x04, 4);
        memcpy(&d_dev, g_last_bds_disc + 0x20, 4);
        memcpy(&d_svc, g_last_bds_disc + 0x24, 4);
        assert(d_cmd == 31u && d_len == 44u && d_dev == 3u && d_svc == 2u);
    }

    /* Own SignalDeviceSetConnectFilter_cb (127) echo must NOT trigger a reapply loop. */
    test_bds_event_t flt_sig = {0};
    flt_sig.msg_type = 127u;
    push_bds_event(&flt_sig);
    usleep(40000);
    assert(g_bds_filter_enable_calls == 1);

    /* External SignalDeviceSetConnectFilter_cb within 500 ms cooldown must wait until +500 ms. */
    push_bds_event(&flt_sig);
    usleep(40000);
    assert(g_bds_filter_enable_calls == 1);
    pthread_mutex_lock(&g_mu);
    g_clock_ms = 3600u;
    pthread_mutex_unlock(&g_mu);
    wait_cond(&g_bds_filter_enable_calls, 2, __LINE__);

    /* External CarPlay UnlockAddSignal (1002) while Wireless AA is locked waits for the 2000 ms
     * ADD reapply cooldown (armed at t=3000 -> expires at t=5000) before re-locking. */
    test_bds_event_t cp_unlock = {0};
    cp_unlock.msg_type = 1002u;
    push_bds_event(&cp_unlock);
    usleep(40000);
    assert(g_bca_lock_calls == 1);
    pthread_mutex_lock(&g_mu);
    g_clock_ms = 5100u;
    pthread_mutex_unlock(&g_mu);
    wait_cond(&g_bca_lock_calls, 2, __LINE__);
    assert(g_bca_lock_state == 1);

    /* Pending self-ack expires after 3000 ms TTL so a dropped BDS echo cannot swallow a later
     * external filter clear; also verify failed reapply backs off instead of busy-spinning. */
    pthread_mutex_lock(&g_mu);
    g_clock_ms = 7000u; /* > 3600 + 3000 ms ack TTL */
    g_bds_filter_fail = 1;
    g_bds_filter_fail_calls = 0;
    pthread_mutex_unlock(&g_mu);
    push_bds_event(&flt_sig);
    wait_cond(&g_bds_filter_fail_calls, 1, __LINE__);
    usleep(60000);
    /* Must NOT spin-loop while failing within 500 ms cooldown! */
    assert(g_bds_filter_fail_calls == 1);
    pthread_mutex_lock(&g_mu);
    g_bds_filter_fail = 0;
    g_clock_ms = 7600u;
    pthread_mutex_unlock(&g_mu);
    wait_cond(&g_bds_filter_enable_calls, 3, __LINE__);
    push_bds_event(&flt_sig);
    usleep(30000);
    assert(g_bds_filter_enable_calls == 3);

    /* Late inbound A2DP connect for active peer while Wireless AA is active immediately disconnects A2DP. */
    push_bds_event(&a2dp_conn);
    wait_cond(&g_bds_disconnect_calls, 2, __LINE__);

    /* Foreign phone HFP/A2DP and SPP connects while Wireless AA is active must NOT clobber
     * active peer or open a foreign PTY. */
    test_bds_event_t foreign_hfp = hfp;
    foreign_hfp.device_id = 7u;
    uint8_t foreign_mac[6] = {0xAA, 0xBB, 0xCC, 0xDD, 0xEE, 0xFF};
    memcpy(foreign_hfp.bd_addr, foreign_mac, 6);
    snprintf(foreign_hfp.bd_addr_str, sizeof(foreign_hfp.bd_addr_str), "AA:BB:CC:DD:EE:FF");
    push_bds_event(&foreign_hfp);
    test_bds_event_t foreign_spp = foreign_hfp;
    foreign_spp.service_id = 15u;
    foreign_spp.service_type = 0x4000u;
    snprintf(foreign_spp.pty_path, sizeof(foreign_spp.pty_path), "/dev/pts/9");
    int pty_before_foreign = g_pty_open_calls;
    push_bds_event(&foreign_spp);
    usleep(40000);
    assert(g_pty_open_calls == pty_before_foreign);
    assert(memcmp(g_last_bds_filter + 0x10, mac, 6) == 0);

    assert(g_en_handles[0] == (void *)(uintptr_t)0xaa02u);
    uint32_t dtype = 0, vid = 0, pid = 0;
    memcpy(&dtype, g_last_en_info + 0x00, 4);
    memcpy(&vid, g_last_en_info + 0x14, 4);
    memcpy(&pid, g_last_en_info + 0x18, 4);
    assert(dtype == 0xb01fu && vid == 0x18d1u && pid == 0x2d01u);
    assert(strcmp((const char *)(g_last_en_info + 0x1c), "wireless") == 0);
    assert(strcmp((const char *)(g_last_en_info + 0x328), "74:74:46:B0:ED:51") == 0);

    uint32_t settings[3] = {0};
    assert(eDevMgrGetDeviceSettings(dm_h, (void *)(uintptr_t)0xaa02u, settings) == 1);
    assert(settings[0] == 1u && settings[1] == 0u && settings[2] == 0x8000u);
    assert(g_dm_settings_passthrough == 0);

    /* 4. TCP disconnect (0x300) forwards to orig_status_cb, emits DevMgrDisabledCapCb(0xaa02),
     *    clears the BlueGo AVDTP connect filter (filterDeviceNumber == 0), and unlocks jciBCA ADD.
     *    Verify bus-drop unlock failure retries cleanly once bus recovers (Astra R1 Blocker #2). */
    int flt_clears_before = g_bds_filter_clear_calls;
    int bca_unlocks_before = g_bca_unlock_calls;
    assert(g_bca_lock_calls == 2 && g_bca_lock_state == 1);
    pthread_mutex_lock(&g_mu);
    g_bca_lock_mode = 1;
    g_bca_lock_fail_calls = 0;
    pthread_mutex_unlock(&g_mu);
    uint32_t tcp_disc[2] = {0x0300u, 0u};
    g_captured_status_cb(NULL, tcp_disc);
    wait_cond(&g_dis_calls, 1, __LINE__);
    wait_cond(&g_bds_filter_clear_calls, flt_clears_before + 1, __LINE__);
    wait_cond(&g_bca_lock_fail_calls, 1, __LINE__);
    assert(g_bca_unlock_calls == bca_unlocks_before && g_bca_lock_state == 1);
    /* Bus recovers -> supervisor immediately reconciles pending unlock! */
    pthread_mutex_lock(&g_mu);
    g_bca_lock_mode = 0;
    pthread_mutex_unlock(&g_mu);
    wait_cond(&g_bca_unlock_calls, bca_unlocks_before + 1, __LINE__);
    assert(g_last_bds_filter[0x0c] == 0u);
    assert(g_bca_lock_state == 0);
    assert(g_orig_status_calls == 1 && g_orig_last_status == 0x0300u);
    assert(g_dis_handles[0] == (void *)(uintptr_t)0xaa02u);

    /* 4a. Simultaneous stock CarPlay LockAddSignal (1001) + 0x0300 disconnect while supervisor
     *     is waking (Astra R2 Blocker #1): D-Bus drain runs before unlock so CarPlay's lock is
     *     preserved with zero UnlockAddSignal emitted. */
    g_captured_status_cb(NULL, tcp_conn);
    wait_cond(&g_en_calls, 2, __LINE__);
    assert(aap_start_session(&aap_h, start_info) == 0);
    pthread_mutex_lock(&g_mu);
    g_lock_pause = 1;
    g_lock_in_flight = 0;
    pthread_mutex_unlock(&g_mu);
    assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete") ==
           &g_sig_dummy);
    pthread_mutex_lock(&g_mu);
    while (!g_lock_in_flight) pthread_cond_wait(&g_cb_cv, &g_mu);
    pthread_mutex_unlock(&g_mu);
    assert(g_bca_lock_calls == 3 && g_bca_lock_state == 1);
    int bca_unlocks_cp = g_bca_unlock_calls;
    test_bds_event_t cp_lock = {0};
    cp_lock.msg_type = 1001u;
    /* Queue BOTH CarPlay LockAddSignal on D-Bus AND 0x0300 disconnect while supervisor is frozen! */
    push_bds_event(&cp_lock);
    g_captured_status_cb(NULL, tcp_disc);
    pthread_mutex_lock(&g_mu);
    g_lock_pause = 0;
    pthread_cond_broadcast(&g_cb_cv);
    pthread_mutex_unlock(&g_mu);
    wait_cond(&g_dis_calls, 2, __LINE__);
    usleep(50000);
    /* Must NOT send UnlockAddSignal while CarPlay owns the lock! */
    assert(g_bca_unlock_calls == bca_unlocks_cp && g_bca_lock_state == 1);
    /* CarPlay finishes and emits UnlockAddSignal (1002); AA must NOT re-lock ADD. */
    int bca_locks_cp = g_bca_lock_calls;
    push_bds_event(&cp_unlock);
    usleep(30000);
    assert(g_bca_lock_calls == bca_locks_cp);
    pthread_mutex_lock(&g_mu);
    g_bca_lock_state = 0;
    pthread_mutex_unlock(&g_mu);
    /* CarPlay connect attempt completes/cancels -> clears yield for next test. */
    {
        test_bds_event_t cp_done = {0};
        cp_done.msg_type = 1005u; /* OC_CARPLAY_SIG_WIRELESS_STATE */
        cp_done.status = 1u;
        push_bds_event(&cp_done);
        usleep(20000);
    }

    /* 4a2. Ambiguous lock flush drop (rc == -1 while receiver applied gs_isADDLock = 1;
     *      Astra R2 Blocker #2): disconnect MUST still unlock receiver back to 0. */
    g_captured_status_cb(NULL, tcp_conn);
    wait_cond(&g_en_calls, 3, __LINE__);
    assert(aap_start_session(&aap_h, start_info) == 0);
    pthread_mutex_lock(&g_mu);
    g_bca_lock_mode = 2; /* ambiguous lock drop: returns -1 while receiver becomes 1 */
    pthread_mutex_unlock(&g_mu);
    int lk_ambig = g_bca_lock_calls;
    int unlk_ambig = g_bca_unlock_calls;
    assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete") ==
           &g_sig_dummy);
    wait_cond(&g_bca_lock_calls, lk_ambig + 1, __LINE__);
    assert(g_bca_lock_state == 1);
    pthread_mutex_lock(&g_mu);
    g_bca_lock_mode = 0;
    pthread_mutex_unlock(&g_mu);
    g_captured_status_cb(NULL, tcp_disc);
    wait_cond(&g_dis_calls, 3, __LINE__);
    wait_cond(&g_bca_unlock_calls, unlk_ambig + 1, __LINE__);
    assert(g_bca_lock_state == 0);

    /* 4a3. Paused/stale NotifyBTConnectionComplete across replacement session AND across
     *      aap_stop_session (Astra R2 Blocker #3) must NEVER lock the new/stopped session. */
    g_captured_status_cb(NULL, tcp_conn);
    wait_cond(&g_en_calls, 4, __LINE__);
    assert(aap_start_session(&aap_h, start_info) == 0);
    int lk_stale = g_bca_lock_calls;
    pthread_mutex_lock(&g_mu);
    g_sig_pause = 1;
    g_sig_in_flight = 0;
    pthread_mutex_unlock(&g_mu);
    pthread_t sig_tid;
    assert(pthread_create(&sig_tid, NULL, bt_done_thread, NULL) == 0);
    pthread_mutex_lock(&g_mu);
    while (!g_sig_in_flight) pthread_cond_wait(&g_cb_cv, &g_mu);
    pthread_mutex_unlock(&g_mu);
    /* Disconnect session A, connect replacement session B, and start B while A's signal is paused! */
    g_captured_status_cb(NULL, tcp_disc);
    wait_cond(&g_dis_calls, 4, __LINE__);
    g_captured_status_cb(NULL, tcp_conn);
    wait_cond(&g_en_calls, 5, __LINE__);
    assert(aap_start_session(&aap_h, start_info) == 0);
    pthread_mutex_lock(&g_mu);
    g_sig_pause = 0;
    pthread_cond_broadcast(&g_cb_cv);
    pthread_mutex_unlock(&g_mu);
    assert(pthread_join(sig_tid, NULL) == 0);
    usleep(50000);
    assert(g_bca_lock_calls == lk_stale && g_bca_lock_state == 0);
    /* Same paused completion racing aap_stop_session must also NOT lock. */
    pthread_mutex_lock(&g_mu);
    g_sig_pause = 1;
    g_sig_in_flight = 0;
    pthread_mutex_unlock(&g_mu);
    assert(pthread_create(&sig_tid, NULL, bt_done_thread, NULL) == 0);
    pthread_mutex_lock(&g_mu);
    while (!g_sig_in_flight) pthread_cond_wait(&g_cb_cv, &g_mu);
    pthread_mutex_unlock(&g_mu);
    assert(aap_stop_session(&aap_h) == 0);
    pthread_mutex_lock(&g_mu);
    g_sig_pause = 0;
    pthread_cond_broadcast(&g_cb_cv);
    pthread_mutex_unlock(&g_mu);
    assert(pthread_join(sig_tid, NULL) == 0);
    usleep(50000);
    assert(g_bca_lock_calls == lk_stale && g_bca_lock_state == 0);
    g_captured_status_cb(NULL, tcp_disc);
    wait_cond(&g_dis_calls, 5, __LINE__);

    /* 4a4. OC_WEV_RECONN while AA's ADD lock is held MUST unlock jciBCA BEFORE invoking
     *      replacement blm_enabled_cb (Astra R2 Blocker #4). */
    g_captured_status_cb(NULL, tcp_conn);
    wait_cond(&g_en_calls, 6, __LINE__);
    assert(aap_start_session(&aap_h, start_info) == 0);
    pthread_mutex_lock(&g_mu);
    g_lock_pause = 1;
    g_lock_in_flight = 0;
    pthread_mutex_unlock(&g_mu);
    assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete") ==
           &g_sig_dummy);
    pthread_mutex_lock(&g_mu);
    while (!g_lock_in_flight) pthread_cond_wait(&g_cb_cv, &g_mu);
    pthread_mutex_unlock(&g_mu);
    assert(g_bca_lock_state == 1);
    int unlk_reconn = g_bca_unlock_calls;
    /* Queue 0x0300 -> 0x0303 (OC_WEV_RECONN) while lock is held! */
    g_captured_status_cb(NULL, tcp_disc);
    g_captured_status_cb(NULL, tcp_conn);
    pthread_mutex_lock(&g_mu);
    g_lock_pause = 0;
    pthread_cond_broadcast(&g_cb_cv);
    pthread_mutex_unlock(&g_mu);
    wait_cond(&g_en_calls, 7, __LINE__);
    assert(g_en_bca_locked[6] == 0); /* receiver was ALREADY unlocked when replacement en_cb ran! */
    assert(g_bca_unlock_calls >= unlk_reconn + 1 && g_bca_lock_state == 0);
    /* 4b. Rapid 0x0303 -> 0x0300 before wakeup must NOT emit a zombie en_cb (Blocker #3).
     *     Pause inside blm_disabled_cb (holding g_dm_cb_lock) so both callbacks are
     *     guaranteed to coalesce before the supervisor loops back to read g_pending_ev. */
    pthread_mutex_lock(&g_mu);
    g_dis_pause = 1;
    g_dis_in_flight = 0;
    pthread_mutex_unlock(&g_mu);
    g_captured_status_cb(NULL, tcp_disc);
    pthread_mutex_lock(&g_mu);
    while (!g_dis_in_flight) pthread_cond_wait(&g_cb_cv, &g_mu);
    pthread_mutex_unlock(&g_mu);
    wait_cond(&g_dis_calls, 7, __LINE__);
    int en_4b = g_en_calls;
    int dis_4b = g_dis_calls;
    g_captured_status_cb(NULL, tcp_conn);
    g_captured_status_cb(NULL, tcp_disc);
    pthread_mutex_lock(&g_mu);
    g_dis_pause = 0;
    pthread_cond_broadcast(&g_cb_cv);
    pthread_mutex_unlock(&g_mu);
    usleep(80000);
    assert(g_en_calls == en_4b && g_dis_calls == dis_4b);

    /* 4c. After 15 s SPP cooldown expires, HFP connect schedules outbound BDS_SIGIN_CONNECT again. */
    pthread_mutex_lock(&g_mu);
    g_clock_ms = 25000u; /* > 3000 + 15000 ms SPP cooldown */
    pthread_mutex_unlock(&g_mu);
    push_bds_event(&hfp);
    usleep(40000);
    pthread_mutex_lock(&g_mu);
    g_clock_ms = 27000u;
    pthread_mutex_unlock(&g_mu);
    wait_cond(&g_bds_connect_calls, 2, __LINE__);

    /* 5. Wired USB precedence + dual-port USB tracking (Minor #10 & #12) + A2DP filter clear +
     *    ADD unlock BEFORE wired blm_enabled_cb runs (Astra R2 Blocker #4). */
    int flt_en_wired = g_bds_filter_enable_calls;
    int flt_clr_wired = g_bds_filter_clear_calls;
    int bca_lk_wired = g_bca_lock_calls;
    int bca_unlk_wired = g_bca_unlock_calls;
    int en_5 = g_en_calls;
    int dis_5 = g_dis_calls;
    g_captured_status_cb(NULL, tcp_conn);
    wait_cond(&g_en_calls, en_5 + 1, __LINE__);
    wait_cond(&g_bds_filter_enable_calls, flt_en_wired + 1, __LINE__);
    assert(aap_start_session(&aap_h, start_info) == 0);
    assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete") ==
           &g_sig_dummy);
    wait_cond(&g_bca_lock_calls, bca_lk_wired + 1, __LINE__);
    assert(g_bca_lock_state == 1);
    uint8_t wired_info[2184] = {0};
    void *wired_h = (void *)(uintptr_t)0x1234u;
    memcpy(wired_info + 4, &wired_h, sizeof(wired_h));
    g_reg_en_cb(dm_h, wired_info, g_reg_ctx);
    assert(g_dis_calls == dis_5 + 1 && g_dis_handles[dis_5] == (void *)(uintptr_t)0xaa02u);
    assert(g_en_calls == en_5 + 2 && g_en_handles[en_5 + 1] == wired_h);
    assert(g_en_bca_locked[en_5 + 1] == 0); /* jciBCA was ALREADY unlocked before wired en_cb! */
    wait_cond(&g_bds_filter_clear_calls, flt_clr_wired + 1, __LINE__);
    assert(g_bca_unlock_calls == bca_unlk_wired + 1);
    assert(g_last_bds_filter[0x0c] == 0u);
    assert(g_bca_lock_state == 0);
    /* NotifyBTConnectionComplete during wired USB session must NOT lock jciBCA. */
    assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete") ==
           &g_sig_dummy);
    usleep(30000);
    assert(g_bca_lock_calls == bca_lk_wired + 1 && g_bca_lock_state == 0);

    /* Second wired USB phone attaches and detaches; first phone keeps wired active! */
    uint8_t wired_info2[2184] = {0};
    void *wired_h2 = (void *)(uintptr_t)0x5678u;
    memcpy(wired_info2 + 4, &wired_h2, sizeof(wired_h2));
    g_reg_en_cb(dm_h, wired_info2, g_reg_ctx);
    uint8_t cause[8] = {0};
    g_reg_dis_cb(dm_h, wired_info2, cause, g_reg_ctx);
    assert(g_en_calls == en_5 + 3 && g_dis_calls == dis_5 + 2);

    /* Inbound RFCOMM while wired is active must NOT open PTY or push AP (Minor #10). */
    int pty_before = g_pty_open_calls;
    push_bds_event(&spp);
    usleep(50000);
    assert(g_pty_open_calls == pty_before);

    /* TCP connect while wired is active must NOT fire wireless DevMgrEnabledCapCb. */
    g_captured_status_cb(NULL, tcp_conn);
    usleep(50000);
    assert(g_en_calls == en_5 + 3);
    memcpy(start_info + 20, &usb_t, 4);
    assert(aap_start_session(&aap_h, start_info) == 0);
    assert(g_last_start_transport == 1u);

    /* Unplug first wired phone -> wireless can connect again. */
    g_reg_dis_cb(dm_h, wired_info, cause, g_reg_ctx);
    assert(g_dis_calls == dis_5 + 3 && g_dis_handles[dis_5 + 2] == wired_h);
    g_captured_status_cb(NULL, tcp_conn);
    wait_cond(&g_en_calls, en_5 + 4, __LINE__);
    assert(g_en_handles[en_5 + 3] == (void *)(uintptr_t)0xaa02u);

    /* 5b. Null dev_info must NOT preempt active wireless (R2 Finding #3). */
    g_reg_en_cb(dm_h, NULL, g_reg_ctx);
    g_reg_dis_cb(dm_h, NULL, cause, g_reg_ctx);
    assert(g_en_calls == en_5 + 5 && g_en_handles[en_5 + 4] == NULL);
    assert(g_dis_calls == dis_5 + 4 && g_dis_handles[dis_5 + 3] == NULL);
    memcpy(start_info + 20, &usb_t, 4);
    assert(aap_start_session(&aap_h, start_info) == 0);
    assert(g_last_start_transport == 2u);

    /* 5c. OC_WEV_RECONN with 0x0300 arriving in-flight during dis_cb must NOT emit a zombie
     *     en_cb (R2 Finding #1). First pause inside blm_enabled_cb on a reconnect, queue
     *     0x0300 -> 0x0303 (upgrading g_pending_ev to OC_WEV_RECONN), then inject 0x0300
     *     inside blm_disabled_cb while dis_cb runs. */
    int en_base = g_en_calls;
    int dis_base = g_dis_calls;
    pthread_mutex_lock(&g_mu);
    g_en_pause = 1;
    g_en_in_flight = 0;
    pthread_mutex_unlock(&g_mu);
    g_captured_status_cb(NULL, tcp_conn);
    pthread_mutex_lock(&g_mu);
    while (!g_en_in_flight) pthread_cond_wait(&g_cb_cv, &g_mu);
    pthread_mutex_unlock(&g_mu);
    /* Supervisor is inside en_cb holding g_dm_cb_lock with g_wifi_active == 1.
     * Queue 0x0300 (OC_WEV_DISC) then 0x0303 (OC_WEV_RECONN), and arm dis_cb hook. */
    g_captured_status_cb(NULL, tcp_disc);
    g_captured_status_cb(NULL, tcp_conn);
    pthread_mutex_lock(&g_mu);
    g_dis_hook_mode = 1;
    g_en_pause = 0;
    pthread_cond_broadcast(&g_cb_cv);
    pthread_mutex_unlock(&g_mu);
    /* Expect 1 dis_cb for the first back-to-back reconnect + 1 dis_cb for OC_WEV_RECONN,
     * and only 1 en_cb (the paused one), NEVER a zombie second en_cb after 0x0300! */
    wait_cond(&g_dis_calls, dis_base + 2, __LINE__);
    usleep(60000);
    assert(g_en_calls == en_base + 1);
    assert(g_dis_calls == dis_base + 2);

    /* 5d. aap_destroy_session racing in-flight handle_wake_events must suppress en_cb and
     *     leave zero stale g_wifi_active (R2 Finding #2). */
    g_captured_status_cb(NULL, tcp_conn);
    wait_cond(&g_en_calls, en_base + 2, __LINE__);
    int en_before_destroy = g_en_calls;
    int dis_before_destroy = g_dis_calls;
    pthread_mutex_lock(&g_mu);
    g_dis_hook_mode = 2;
    g_dis_in_flight = 0;
    pthread_mutex_unlock(&g_mu);
    /* Back-to-back 0x0303 enters dis_cb with want_en == 1 and g_tcp_connected == 1. */
    g_captured_status_cb(NULL, tcp_conn);
    pthread_mutex_lock(&g_mu);
    while (!g_dis_in_flight) pthread_cond_wait(&g_cb_cv, &g_mu);
    pthread_mutex_unlock(&g_mu);
    /* Call aap_destroy_session while supervisor is inside dis_cb! */
    assert(aap_destroy_session(&aap_h) == 0);
    assert(g_dis_calls == dis_before_destroy + 1);
    assert(g_en_calls == en_before_destroy);

    /* Re-create session, establish peer + active wireless (with transient ADD lock failure retry),
     * verify teardown unlock failure persists g_bt_add_unlock_pending across supervisor restarts
     * (Astra R1 Blocker #3), verify teardown one-shot retry (Astra R2 Major #5), verify
     * simultaneous CarPlay LockAddSignal + destroy (Astra R2 Blocker #1), and verify normal stop. */
    assert(aap_create_session("/etc/aap_system_attributes.xml", NULL, aap_cbs, &aap_h) == 0);
    int flt_en_td = g_bds_filter_enable_calls;
    int flt_clr_td = g_bds_filter_clear_calls;
    int bca_lk_td = g_bca_lock_calls;
    int bca_unlk_td = g_bca_unlock_calls;
    pthread_mutex_lock(&g_mu);
    g_bca_lock_mode = 1;
    g_bca_lock_fail_calls = 0;
    pthread_mutex_unlock(&g_mu);
    push_bds_event(&hfp);
    usleep(30000);
    g_captured_status_cb(NULL, tcp_conn);
    wait_cond(&g_en_calls, en_before_destroy + 1, __LINE__);
    wait_cond(&g_bds_filter_enable_calls, flt_en_td + 1, __LINE__);
    assert(aap_start_session(&aap_h, start_info) == 0);
    assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete") ==
           &g_sig_dummy);
    wait_cond(&g_bca_lock_fail_calls, 1, __LINE__);
    assert(g_bca_lock_state == 0);
    pthread_mutex_lock(&g_mu);
    g_bca_lock_mode = 0;
    pthread_mutex_unlock(&g_mu);
    wait_cond(&g_bca_lock_calls, bca_lk_td + 1, __LINE__);
    assert(g_bca_lock_state == 1);
    assert(g_dis_calls == dis_before_destroy + 1);

    /* 6a. Teardown while bus unlock fails persists g_bt_add_unlock_pending so the next supervisor
     *     reconciles and unlocks jciBCA immediately once the bus is back! */
    pthread_mutex_lock(&g_mu);
    g_bca_lock_mode = 1;
    g_bca_lock_fail_calls = 0;
    pthread_mutex_unlock(&g_mu);
    assert(aap_destroy_session(&aap_h) == 0);
    assert(g_bds_filter_clear_calls == flt_clr_td + 1);
    assert(g_last_bds_filter[0x0c] == 0u);
    assert(g_bca_lock_fail_calls >= 2); /* initial try + one-shot retry */
    assert(g_bca_unlock_calls == bca_unlk_td && g_bca_lock_state == 1);
    pthread_mutex_lock(&g_mu);
    g_bca_lock_mode = 0;
    pthread_mutex_unlock(&g_mu);
    assert(aap_create_session("/etc/aap_system_attributes.xml", NULL, aap_cbs, &aap_h) == 0);
    wait_cond(&g_bca_unlock_calls, bca_unlk_td + 1, __LINE__);
    assert(g_bca_lock_state == 0);

    /* 6a2. Teardown one-shot unlock retry closes stale conn, opens send-only conn, and recovers
     *      immediately on second attempt (Astra R2 Major #5 / R3 Major #6). */
    g_captured_status_cb(NULL, tcp_conn);
    wait_cond(&g_en_calls, en_before_destroy + 2, __LINE__);
    assert(aap_start_session(&aap_h, start_info) == 0);
    assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete") ==
           &g_sig_dummy);
    wait_cond(&g_bca_lock_calls, bca_lk_td + 2, __LINE__);
    assert(g_bca_lock_state == 1);
    int sendonly_before = g_dbus_open_sendonly_calls;
    int close_before = g_dbus_close_calls;
    pthread_mutex_lock(&g_mu);
    g_bca_lock_mode = 3; /* fail first unlock, succeed on send-only retry */
    g_bca_lock_fail_calls = 0;
    pthread_mutex_unlock(&g_mu);
    assert(aap_destroy_session(&aap_h) == 0);
    assert(g_bca_lock_fail_calls == 1);
    assert(g_dbus_open_sendonly_calls == sendonly_before + 1);
    assert(g_dbus_close_calls >= close_before + 2); /* subscribed conn + send-only retry conn */
    assert(g_bca_unlock_calls == bca_unlk_td + 2 && g_bca_lock_state == 0);

    /* 6a2b. CarPlay LockAddSignal arriving during failed first teardown unlock is drained before
     *       closing subscribed conn, suppressing send-only retry and preserving CarPlay's lock
     *       (Astra R3 Blocker #2). */
    assert(aap_create_session("/etc/aap_system_attributes.xml", NULL, aap_cbs, &aap_h) == 0);
    g_captured_status_cb(NULL, tcp_conn);
    wait_cond(&g_en_calls, en_before_destroy + 3, __LINE__);
    assert(aap_start_session(&aap_h, start_info) == 0);
    assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete") ==
           &g_sig_dummy);
    wait_cond(&g_bca_lock_calls, bca_lk_td + 3, __LINE__);
    assert(g_bca_lock_state == 1);
    int unlk_cp_retry = g_bca_unlock_calls;
    int sendonly_cp_retry = g_dbus_open_sendonly_calls;
    int dis_cp_retry = g_dis_calls;
    pthread_mutex_lock(&g_mu);
    g_bca_lock_mode = 4; /* fail first unlock + push CarPlay LockAddSignal onto subscribed conn */
    g_bca_lock_fail_calls = 0;
    pthread_mutex_unlock(&g_mu);
    assert(aap_destroy_session(&aap_h) == 0);
    assert(g_bca_lock_fail_calls == 1);
    assert(g_dbus_open_sendonly_calls == sendonly_cp_retry); /* retry suppressed! */
    assert(g_bca_unlock_calls == unlk_cp_retry && g_bca_lock_state == 1);
    /* allow_yield == 0 during teardown drain: no extra yield dis_cb beyond normal teardown! */
    assert(g_dis_calls == dis_cp_retry);
    pthread_mutex_lock(&g_mu);
    g_bca_lock_state = 0;
    pthread_mutex_unlock(&g_mu);

    /* 6a2c. Teardown with non-NULL-but-disconnected conn closes stale conn, opens send-only conn,
     *       and unlocks jciBCA cleanly. */
    assert(aap_create_session("/etc/aap_system_attributes.xml", NULL, aap_cbs, &aap_h) == 0);
    g_captured_status_cb(NULL, tcp_conn);
    wait_cond(&g_en_calls, en_before_destroy + 4, __LINE__);
    assert(aap_start_session(&aap_h, start_info) == 0);
    assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete") ==
           &g_sig_dummy);
    wait_cond(&g_bca_lock_calls, bca_lk_td + 4, __LINE__);
    assert(g_bca_lock_state == 1);
    int sendonly_disc = g_dbus_open_sendonly_calls;
    int unlk_disc = g_bca_unlock_calls;
    pthread_mutex_lock(&g_mu);
    assert(g_dbus_cur_conn != NULL);
    g_dbus_cur_conn->connected = 0; /* drop live conn right before teardown */
    pthread_mutex_unlock(&g_mu);
    assert(aap_destroy_session(&aap_h) == 0);
    assert(g_dbus_open_sendonly_calls == sendonly_disc + 1);
    assert(g_bca_unlock_calls == unlk_disc + 1 && g_bca_lock_state == 0);

    /* 6a3. Simultaneous CarPlay LockAddSignal + aap_destroy_session preserves CarPlay's lock
     *      (Astra R2 Blocker #1 teardown path), synchronized directly on stop_fd readiness. */
    assert(aap_create_session("/etc/aap_system_attributes.xml", NULL, aap_cbs, &aap_h) == 0);
    g_captured_status_cb(NULL, tcp_conn);
    wait_cond(&g_en_calls, en_before_destroy + 5, __LINE__);
    assert(aap_start_session(&aap_h, start_info) == 0);
    pthread_mutex_lock(&g_mu);
    g_lock_pause = 1;
    g_lock_in_flight = 0;
    pthread_mutex_unlock(&g_mu);
    assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete") ==
           &g_sig_dummy);
    pthread_mutex_lock(&g_mu);
    while (!g_lock_in_flight) pthread_cond_wait(&g_cb_cv, &g_mu);
    pthread_mutex_unlock(&g_mu);
    assert(g_bca_lock_state == 1);
    int unlk_td_cp = g_bca_unlock_calls;
    int dis_td_cp = g_dis_calls;
    push_bds_event(&cp_lock);
    pthread_t td_tid;
    assert(pthread_create(&td_tid, NULL, destroy_thread, &aap_h) == 0);
    for (int i = 0; i < 200 && !oc_test_stop_pipe_ready(); ++i) {
        usleep(1000);
    }
    assert(oc_test_stop_pipe_ready()); /* stop_fd AND dbus_fd are BOTH ready! */
    pthread_mutex_lock(&g_mu);
    g_lock_pause = 0;
    pthread_cond_broadcast(&g_cb_cv);
    pthread_mutex_unlock(&g_mu);
    assert(pthread_join(td_tid, NULL) == 0);
    assert(g_bca_unlock_calls == unlk_td_cp && g_bca_lock_state == 1);
    /* allow_yield == 0 during teardown drain: no spurious yield dis_cb! */
    assert(g_dis_calls == dis_td_cp);
    pthread_mutex_lock(&g_mu);
    g_bca_lock_state = 0;
    pthread_mutex_unlock(&g_mu);

    /* 6a4. Wireless OC_WEV_RECONN + Wired USB preemption when unlock fails MUST defer en_cb
     *      until AA's ADD lock releases, and wired detach during wait MUST cancel en_cb cleanly
     *      without out-of-order enable after disable (Astra R3 Blocker #1 & Major #4). */
    assert(aap_create_session("/etc/aap_system_attributes.xml", NULL, aap_cbs, &aap_h) == 0);
    int en_r3 = g_en_calls;
    int dis_r3 = g_dis_calls;
    int lk_r3 = g_bca_lock_calls;
    int unlk_r3 = g_bca_unlock_calls;
    g_captured_status_cb(NULL, tcp_conn);
    wait_cond(&g_en_calls, en_r3 + 1, __LINE__);
    assert(aap_start_session(&aap_h, start_info) == 0);
    assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete") ==
           &g_sig_dummy);
    wait_cond(&g_bca_lock_calls, lk_r3 + 1, __LINE__);
    assert(g_bca_lock_state == 1);
    /* Fail unlock -> trigger OC_WEV_RECONN -> replacement en_cb must stay deferred while locked! */
    pthread_mutex_lock(&g_mu);
    g_bca_lock_mode = 1;
    g_bca_lock_fail_calls = 0;
    pthread_mutex_unlock(&g_mu);
    g_captured_status_cb(NULL, tcp_disc);
    g_captured_status_cb(NULL, tcp_conn);
    wait_cond(&g_dis_calls, dis_r3 + 1, __LINE__);
    wait_cond(&g_bca_lock_fail_calls, 1, __LINE__);
    usleep(60000);
    assert(g_en_calls == en_r3 + 1 && g_bca_lock_state == 1); /* NEVER enabled while locked! */
    /* Recover bus -> supervisor unlocks, then delivers deferred wireless en_cb with lock == 0! */
    pthread_mutex_lock(&g_mu);
    g_bca_lock_mode = 0;
    pthread_mutex_unlock(&g_mu);
    wait_cond(&g_en_calls, en_r3 + 2, __LINE__);
    assert(g_en_bca_locked[en_r3 + 1] == 0 && g_bca_unlock_calls == unlk_r3 + 1);

    /* Re-lock, then fail unlock during wired preemption -> wired en_cb stays deferred until unlock! */
    assert(aap_start_session(&aap_h, start_info) == 0);
    assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete") ==
           &g_sig_dummy);
    wait_cond(&g_bca_lock_calls, lk_r3 + 2, __LINE__);
    assert(g_bca_lock_state == 1);
    pthread_mutex_lock(&g_mu);
    g_bca_lock_mode = 1;
    g_bca_lock_fail_calls = 0;
    pthread_mutex_unlock(&g_mu);
    g_reg_en_cb(dm_h, wired_info, g_reg_ctx);
    assert(g_dis_calls == dis_r3 + 2); /* wireless disabled */
    assert(g_en_calls == en_r3 + 2 && g_bca_lock_state == 1); /* wired NOT enabled while locked! */
    pthread_mutex_lock(&g_mu);
    g_bca_lock_mode = 0;
    pthread_mutex_unlock(&g_mu);
    wait_cond(&g_en_calls, en_r3 + 3, __LINE__);
    assert(g_en_handles[en_r3 + 2] == wired_h && g_en_bca_locked[en_r3 + 2] == 0);
    g_reg_dis_cb(dm_h, wired_info, cause, g_reg_ctx);
    assert(g_dis_calls == dis_r3 + 3 && g_dis_handles[dis_r3 + 2] == wired_h);

    /* Wired detach arriving during unlock wait cancels pending en_cb cleanly (zero out-of-order en_cb)! */
    g_captured_status_cb(NULL, tcp_conn);
    wait_cond(&g_en_calls, en_r3 + 4, __LINE__);
    assert(aap_start_session(&aap_h, start_info) == 0);
    assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete") ==
           &g_sig_dummy);
    wait_cond(&g_bca_lock_calls, lk_r3 + 3, __LINE__);
    assert(g_bca_lock_state == 1);
    int en_det = g_en_calls;
    int dis_det = g_dis_calls;
    pthread_mutex_lock(&g_mu);
    g_detach_on_unlock_info = wired_info;
    g_detach_on_unlock_done = 0;
    pthread_mutex_unlock(&g_mu);
    g_reg_en_cb(dm_h, wired_info, g_reg_ctx);
    wait_cond(&g_detach_on_unlock_done, 1, __LINE__);
    usleep(50000);
    assert(g_en_calls == en_det);       /* detached wired handle was NEVER enabled! */
    assert(g_dis_calls == dis_det + 1); /* only wireless dis_cb ran; canceled wired dis_cb skipped! */
    assert(g_bca_lock_state == 0);

    /* 6a5. Subscription gap while CarPlay owns lock: conn drops & reconnects -> AA must NOT
     *      re-lock underneath stale carplay_add_locked (Astra R3 Blocker #2 inverse case). */
    g_captured_status_cb(NULL, tcp_conn);
    wait_cond(&g_en_calls, en_det + 1, __LINE__);
    assert(aap_start_session(&aap_h, start_info) == 0);
    int lk_gap = g_bca_lock_calls;
    assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete") ==
           &g_sig_dummy);
    wait_cond(&g_bca_lock_calls, lk_gap + 1, __LINE__);
    assert(g_bca_lock_state == 1);
    push_bds_event(&cp_lock);
    wait_cond(&g_dis_calls, dis_det + 2, __LINE__);
    int open_sub_gap = g_dbus_open_sub_calls;
    int lk_after_cp = g_bca_lock_calls;
    pthread_mutex_lock(&g_mu);
    assert(g_dbus_cur_conn != NULL);
    g_dbus_cur_conn->connected = 0; /* force reconnect across subscription gap */
    pthread_mutex_unlock(&g_mu);
    /* Wake supervisor to observe drop & reconnect */
    push_bds_event(&flt_sig);
    wait_cond(&g_dbus_open_sub_calls, open_sub_gap + 1, __LINE__);
    usleep(50000);
    assert(g_bca_lock_calls == lk_after_cp); /* AA did NOT re-lock while CarPlay owns lock! */
    push_bds_event(&cp_unlock);
    usleep(30000);
    pthread_mutex_lock(&g_mu);
    g_bca_lock_state = 0;
    pthread_mutex_unlock(&g_mu);
    {
        test_bds_event_t cp_done = {0};
        cp_done.msg_type = 1005u; /* OC_CARPLAY_SIG_WIRELESS_STATE */
        cp_done.status = 1u;
        push_bds_event(&cp_done);
        usleep(20000);
    }

    /* 6b. aap_stop_session while active & locked unlocks jciBCA immediately, then clean destroy + stress. */
    int en_6b = g_en_calls;
    int lk_6b = g_bca_lock_calls;
    int unlk_6b = g_bca_unlock_calls;
    g_captured_status_cb(NULL, tcp_conn);
    wait_cond(&g_en_calls, en_6b + 1, __LINE__);
    assert(aap_start_session(&aap_h, start_info) == 0);
    assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete") ==
           &g_sig_dummy);
    wait_cond(&g_bca_lock_calls, lk_6b + 1, __LINE__);
    assert(g_bca_lock_state == 1);
    assert(aap_stop_session(&aap_h) == 0);
    wait_cond(&g_bca_unlock_calls, unlk_6b + 1, __LINE__);
    assert(g_bca_lock_state == 0);
    {
        int dis_6b = g_dis_calls;
        g_captured_status_cb(NULL, tcp_disc);
        wait_cond(&g_dis_calls, dis_6b + 1, __LINE__);
    }

    /* 6c. #320: WPP RFCOMM startup installs A2DP blocklist immediately before TCP :5277,
     *     ignores foreign-phone HFP/A2DP and own A2DP disconnect during preblock (I1, I2),
     *     clears immediately on PTY open failure (I3), and auto-clears on 20 s preblock TTL. */
    {
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 50000u;
        pthread_mutex_unlock(&g_mu);
        int flt_en_6c = g_bds_filter_enable_calls;
        int flt_cl_6c = g_bds_filter_clear_calls;
        int pty_6c = g_pty_open_calls;
        int disc_6c = g_bds_disconnect_calls;
        assert(socketpair(AF_UNIX, SOCK_STREAM, 0, g_pty_pair) == 0);
        assert(fcntl(g_pty_pair[0], F_SETFL, O_NONBLOCK) == 0);
        assert(fcntl(g_pty_pair[1], F_SETFL, O_NONBLOCK) == 0);
        int pfd_6c = g_pty_pair[1];
        push_bds_event(&spp);
        wait_cond(&g_bds_filter_enable_calls, flt_en_6c + 1, __LINE__);
        wait_cond(&g_pty_open_calls, pty_6c + 1, __LINE__);
        /* Wait for WifiStartRequest before closing pfd_6c (no SIGPIPE race). */
        uint16_t mid_6c = 0;
        uint8_t pbuf_6c[64];
        size_t plen_6c = 0;
        assert(read_frame(pfd_6c, &mid_6c, pbuf_6c, sizeof(pbuf_6c), &plen_6c) && mid_6c == 1u);
        push_bds_event(&flt_echo);

        /* I1: Own A2DP disconnect during preblock must NOT self-cancel preblock. */
        test_bds_event_t a2dp_disc_6c = {0};
        a2dp_disc_6c.msg_type = 131u;
        a2dp_disc_6c.device_id = 3u;
        a2dp_disc_6c.service_id = 2u;
        push_bds_event(&a2dp_disc_6c);

        /* I2: Foreign phone A2DP during preblock must NOT hijack peer or disconnect foreign A2DP. */
        test_bds_event_t foreign_a2dp = {0};
        foreign_a2dp.msg_type = 130u;
        memcpy(foreign_a2dp.bd_addr, (uint8_t[]){0x58,0xE2,0x8F,0x45,0x90,0xA9}, 6);
        strcpy(foreign_a2dp.bd_addr_str, "58:E2:8F:45:90:A9");
        foreign_a2dp.device_id = 1u;
        foreign_a2dp.service_id = 2u;
        foreign_a2dp.status = 100u;
        push_bds_event(&foreign_a2dp);
        usleep(40000);
        assert(g_bds_filter_clear_calls == flt_cl_6c);
        assert(g_bds_disconnect_calls == disc_6c);

        close(pfd_6c);
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 71000u; /* > 50000 + 20000 ms preblock TTL */
        pthread_mutex_unlock(&g_mu);
        wait_cond(&g_bds_filter_clear_calls, flt_cl_6c + 1, __LINE__);
        push_bds_event(&flt_echo);

        /* I3: PTY open failure (g_pty_pair[0] == -1) clears preblock immediately. */
        g_pty_pair[0] = -1;
        push_bds_event(&spp);
        wait_cond(&g_bds_filter_enable_calls, flt_en_6c + 2, __LINE__);
        wait_cond(&g_bds_filter_clear_calls, flt_cl_6c + 2, __LINE__);
        push_bds_event(&flt_echo);
        push_bds_event(&flt_echo);
    }

    /* 6d. #326: Explicit CarPlay yield (CDRP SetDeviceSettings index=4) releases A2DP filter
     *     and unlocks jciBCA BEFORE DevMgrDisabledCapCb (B4), ignores passive CarPlay search
     *     while AA is active (I4), prevents passive Pixel arrival from clobbering active
     *     CarPlay (via GetConnectDeviceInfo), and recovers immediately when CarPlay ends. */
    {
        int en_6d = g_en_calls;
        int dis_6d = g_dis_calls;
        int lk_6d = g_bca_lock_calls;
        int unlk_6d = g_bca_unlock_calls;
        int flt_cl_6d = g_bds_filter_clear_calls;
        g_captured_status_cb(NULL, tcp_conn);
        wait_cond(&g_en_calls, en_6d + 1, __LINE__);
        assert(aap_start_session(&aap_h, start_info) == 0);
        assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete") ==
               &g_sig_dummy);
        wait_cond(&g_bca_lock_calls, lk_6d + 1, __LINE__);
        assert(g_bca_lock_state == 1);

        /* I4: Passive WirelessDeviceStatusSignal(2) while AA is active must NOT unlock or yield AA. */
        test_bds_event_t cp_w = {0};
        cp_w.msg_type = 1005u; /* OC_CARPLAY_SIG_WIRELESS_STATE */
        cp_w.status = 2u;
        push_bds_event(&cp_w);
        usleep(30000);
        assert(g_dis_calls == dis_6d && g_bca_lock_state == 1);

        test_bds_event_t reset_aa = {0};
        reset_aa.msg_type = 1003u; /* OC_CDRP_REQ_RESET_AA */
        reset_aa.status = 4u;
        push_bds_event(&reset_aa);
        wait_cond(&g_dis_calls, dis_6d + 1, __LINE__);
        wait_cond(&g_bds_filter_clear_calls, flt_cl_6d + 1, __LINE__);
        wait_cond(&g_bca_unlock_calls, unlk_6d + 1, __LINE__);
        assert(g_dis_bca_locked[dis_6d] == 0); /* B4: jciBCA unlocked BEFORE blm_disabled_cb! */
        assert(g_bca_lock_state == 0);

        /* CarPlay starts (WirelessDeviceStatusSignal state=2 -> active state=3 with
         * GetConnectDeviceInfo isActiveCPSession == true). */
        cp_w.status = 2u;
        push_bds_event(&cp_w);
        pthread_mutex_lock(&g_mu);
        g_carplay_active = 1;
        pthread_mutex_unlock(&g_mu);
        cp_w.status = 3u;
        push_bds_event(&cp_w);
        usleep(30000);

        /* Passive Pixel HFP, SPP, and TCP :5277 must NOT clobber active CarPlay. */
        int conn_before_cp = g_bds_connect_calls;
        int pty_before_cp = g_pty_open_calls;
        int en_before_cp = g_en_calls;
        push_bds_event(&hfp);
        push_bds_event(&spp);
        g_captured_status_cb(NULL, tcp_conn);
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 90000u;
        pthread_mutex_unlock(&g_mu);
        usleep(50000);
        assert(g_bds_connect_calls == conn_before_cp);
        assert(g_pty_open_calls == pty_before_cp);
        assert(g_en_calls == en_before_cp);

        /* CarPlay disconnects (GetConnectDeviceInfo -> false) -> Wireless AA recovers immediately
         * on next TCP connect without waiting for any yield timer. */
        pthread_mutex_lock(&g_mu);
        g_carplay_active = 0;
        pthread_mutex_unlock(&g_mu);
        g_captured_status_cb(NULL, tcp_conn);
        wait_cond(&g_en_calls, en_before_cp + 1, __LINE__);
        g_captured_status_cb(NULL, tcp_disc);
        wait_cond(&g_dis_calls, dis_6d + 2, __LINE__);

        /* CarPlay start cancelled/failed (state=2 then state=1) clears yield immediately. */
        cp_w.status = 2u;
        push_bds_event(&cp_w);
        cp_w.status = 1u;
        push_bds_event(&cp_w);
        usleep(30000);
        g_captured_status_cb(NULL, tcp_conn);
        wait_cond(&g_en_calls, en_before_cp + 2, __LINE__);
        g_captured_status_cb(NULL, tcp_disc);
        wait_cond(&g_dis_calls, dis_6d + 3, __LINE__);

        /* 45 s yield TTL auto-clears if CarPlay never finishes starting. */
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 100000u;
        pthread_mutex_unlock(&g_mu);
        cp_w.status = 2u;
        push_bds_event(&cp_w);
        usleep(20000);
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 146000u; /* > 100000 + 45000 ms yield TTL */
        pthread_mutex_unlock(&g_mu);
        g_captured_status_cb(NULL, tcp_conn);
        wait_cond(&g_en_calls, en_before_cp + 3, __LINE__);
        g_captured_status_cb(NULL, tcp_disc);
        wait_cond(&g_dis_calls, dis_6d + 4, __LINE__);
    }

    /* 6e. #343: Manual Wireless CarPlay Connect (BLM_CARPLAY LockAddSignal -> UnlockAddSignal)
     *     while Wireless AA is active yields Wireless AA immediately WITHOUT unlocking
     *     underneath CarPlay and WITHOUT re-locking on UnlockAddSignal; CDRP SetDeviceSettings
     *     index=1 also yields cleanly with jciBCA unlocked before dis_cb. */
    {
        int en_6e = g_en_calls;
        int dis_6e = g_dis_calls;
        int lk_6e = g_bca_lock_calls;
        int unlk_6e = g_bca_unlock_calls;
        int flt_cl_6e = g_bds_filter_clear_calls;

        g_captured_status_cb(NULL, tcp_conn);
        wait_cond(&g_en_calls, en_6e + 1, __LINE__);
        assert(aap_start_session(&aap_h, start_info) == 0);
        assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete") ==
               &g_sig_dummy);
        wait_cond(&g_bca_lock_calls, lk_6e + 1, __LINE__);
        assert(g_bca_lock_state == 1);

        /* BLM_CARPLAY sends LockAddSignal on user Connect/Enable/Add New Device. */
        test_bds_event_t cp_lk = {0};
        cp_lk.msg_type = 1001u; /* OC_CARPLAY_SIG_LOCK_ADD */
        push_bds_event(&cp_lk);
        wait_cond(&g_dis_calls, dis_6e + 1, __LINE__);
        wait_cond(&g_bds_filter_clear_calls, flt_cl_6e + 1, __LINE__);
        usleep(30000);
        /* Must NOT emit UnlockAddSignal underneath CarPlay! */
        assert(g_bca_unlock_calls == unlk_6e && g_bca_lock_state == 1);

        /* CarPlay releases LockAddSignal 50 ms later (carplay_connect_device_cb) so jciBCA
         * can start WcpConnectRequest: AA must NOT re-emit LockAddSignal! */
        test_bds_event_t cp_unlk = {0};
        cp_unlk.msg_type = 1002u; /* OC_CARPLAY_SIG_UNLOCK_ADD */
        pthread_mutex_lock(&g_mu);
        g_bca_lock_state = 0;
        pthread_mutex_unlock(&g_mu);
        push_bds_event(&cp_unlk);
        usleep(40000);
        assert(g_bca_lock_calls == lk_6e + 1 && g_bca_lock_state == 0);

        /* Passive Pixel TCP :5277 reconnect during CarPlay handshake is suppressed. */
        g_captured_status_cb(NULL, tcp_conn);
        usleep(30000);
        assert(g_en_calls == en_6e + 1);

        /* CarPlay connect cancelled/failed clears yield -> Wireless AA recovers. */
        test_bds_event_t cp_fail = {0};
        cp_fail.msg_type = 1005u;
        cp_fail.status = 1u;
        push_bds_event(&cp_fail);
        usleep(20000);
        g_captured_status_cb(NULL, tcp_conn);
        wait_cond(&g_en_calls, en_6e + 2, __LINE__);
        assert(aap_start_session(&aap_h, start_info) == 0);
        assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete") ==
               &g_sig_dummy);
        wait_cond(&g_bca_lock_calls, lk_6e + 2, __LINE__);

        /* CDRP SetDeviceSettings(index=1) also yields cleanly with jciBCA unlocked before dis_cb. */
        test_bds_event_t cdrp_en = {0};
        cdrp_en.msg_type = 1003u; /* OC_CDRP_REQ_RESET_AA */
        cdrp_en.status = 1u;
        push_bds_event(&cdrp_en);
        wait_cond(&g_dis_calls, dis_6e + 2, __LINE__);
        wait_cond(&g_bca_unlock_calls, unlk_6e + 1, __LINE__);
        assert(g_dis_bca_locked[dis_6e + 1] == 0 && g_bca_lock_state == 0);

        /* Unrelated USB disconnect (carplay_usb_attached == 0) must NOT clear wireless yield. */
        test_bds_event_t usb_other = {0};
        usb_other.msg_type = 1008u; /* OC_CDRP_SIG_CONNECTED_DEVICE */
        usb_other.status = 0u;
        strcpy(usb_other.serial, "USB_STICK");
        push_bds_event(&usb_other);
        usleep(20000);
        g_captured_status_cb(NULL, tcp_conn);
        usleep(30000);
        assert(g_en_calls == en_6e + 2);

        push_bds_event(&cp_fail);
        usleep(20000);

        /* M1 + R2-M1: Batched [SetDeviceSettings(index=1), UNLOCK_ADD, LOCK_ADD] AND
         * [ConnectedDeviceSignal(1), LOCK_ADD] landing in the same D-Bus read burst yield
         * AA WITHOUT unlocking underneath CarPlay. */
        g_captured_status_cb(NULL, tcp_conn);
        wait_cond(&g_en_calls, en_6e + 3, __LINE__);
        assert(aap_start_session(&aap_h, start_info) == 0);
        pthread_mutex_lock(&g_mu);
        g_lock_pause = 1;
        g_lock_in_flight = 0;
        pthread_mutex_unlock(&g_mu);
        assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete") ==
               &g_sig_dummy);
        pthread_mutex_lock(&g_mu);
        while (!g_lock_in_flight) pthread_cond_wait(&g_cb_cv, &g_mu);
        pthread_mutex_unlock(&g_mu);
        assert(g_bca_lock_state == 1);
        int unlk_m1 = g_bca_unlock_calls;
        int lk_m1 = g_bca_lock_calls;
        /* Queue [SetDeviceSettings(1), UNLOCK_ADD, LOCK_ADD] while supervisor is paused! */
        push_bds_event(&cdrp_en);
        push_bds_event(&cp_unlk);
        push_bds_event(&cp_lk);
        pthread_mutex_lock(&g_mu);
        g_lock_pause = 0;
        pthread_cond_broadcast(&g_cb_cv);
        pthread_mutex_unlock(&g_mu);
        wait_cond(&g_dis_calls, dis_6e + 3, __LINE__);
        usleep(40000);
        assert(g_bca_unlock_calls == unlk_m1 && g_bca_lock_state == 1);
        pthread_mutex_lock(&g_mu);
        g_bca_lock_state = 0;
        pthread_mutex_unlock(&g_mu);
        push_bds_event(&cp_unlk);
        usleep(20000);
        assert(g_bca_lock_calls == lk_m1);

        /* R2-B2: Signal buffered into libdbus userspace during a <8-event dispatch_dbus_batch
         * synchronous RPC (without POLLIN on dbus_fd) is drained before drain_dbus_signals returns! */
        push_bds_event(&cp_fail);
        usleep(20000);
        g_captured_status_cb(NULL, tcp_conn);
        wait_cond(&g_en_calls, en_6e + 4, __LINE__);
        assert(aap_start_session(&aap_h, start_info) == 0);
        int lk_b2 = g_bca_lock_calls;
        assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete") ==
               &g_sig_dummy);
        wait_cond(&g_bca_lock_calls, lk_b2 + 1, __LINE__);
        assert(g_bca_lock_state == 1);
        int unlk_b2 = g_bca_unlock_calls;
        /* Trigger HFP (batch size 1 < 8) which calls mock_carplay_is_active(); inside that
         * RPC, silently enqueue cp_lk (no pipe write!). Next loop iteration must drain it! */
        pthread_mutex_lock(&g_mu);
        g_cp_active_silent_push = &cp_lk;
        pthread_mutex_unlock(&g_mu);
        push_bds_event(&hfp);
        wait_cond(&g_dis_calls, dis_6e + 4, __LINE__);
        assert(g_bca_unlock_calls == unlk_b2 && g_bca_lock_state == 1);
        pthread_mutex_lock(&g_mu);
        g_bca_lock_state = 0;
        pthread_mutex_unlock(&g_mu);
        push_bds_event(&cp_unlk);
        usleep(20000);

        /* R2-B1: Teardown stop_fd firing while dispatch_dbus_batch is inside batch[0] MUST NOT
         * discard already-popped batch[1] = OC_CARPLAY_SIG_LOCK_ADD (teardown must keep CarPlay lock). */
        push_bds_event(&cp_fail);
        usleep(20000);
        g_captured_status_cb(NULL, tcp_conn);
        wait_cond(&g_en_calls, en_6e + 5, __LINE__);
        assert(aap_start_session(&aap_h, start_info) == 0);
        int lk_b1 = g_bca_lock_calls;
        assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete") ==
               &g_sig_dummy);
        wait_cond(&g_bca_lock_calls, lk_b1 + 1, __LINE__);
        assert(g_bca_lock_state == 1);
        int unlk_b1 = g_bca_unlock_calls;
        /* Pause inside mock_carplay_is_active (called by batch[0] = hfp), queue [hfp, cp_lk]
         * in one burst while g_lock_pause? Even simpler: pause inside mock_carplay_is_active
         * after queueing BOTH hfp and cp_lk together! */
        pthread_mutex_lock(&g_mu);
        g_cp_active_pause = 1;
        g_cp_active_in_flight = 0;
        /* Push both into queue before waking pipe so drain_dbus_signals pops both into g_dbus_q! */
        g_bds_q[g_bds_tail] = hfp;
        g_bds_tail = (g_bds_tail + 1) % TEST_BDS_Q_CAP;
        g_bds_q[g_bds_tail] = cp_lk;
        g_bds_tail = (g_bds_tail + 1) % TEST_BDS_Q_CAP;
        pthread_mutex_unlock(&g_mu);
        {
            char b1_wake = 1;
            assert(write(g_dbus_pipe[1], &b1_wake, 1) == 1);
        }
        pthread_mutex_lock(&g_mu);
        while (!g_cp_active_in_flight) pthread_cond_wait(&g_cb_cv, &g_mu);
        pthread_mutex_unlock(&g_mu);
        /* Both hfp (batch[0]) and cp_lk (batch[1]) are popped; fire aap_destroy_session NOW! */
        pthread_t b1_td;
        assert(pthread_create(&b1_td, NULL, destroy_thread, &aap_h) == 0);
        for (int i = 0; i < 200 && !oc_test_stop_pipe_ready(); ++i) usleep(1000);
        assert(oc_test_stop_pipe_ready());
        pthread_mutex_lock(&g_mu);
        g_cp_active_pause = 0;
        pthread_cond_broadcast(&g_cb_cv);
        pthread_mutex_unlock(&g_mu);
        assert(pthread_join(b1_td, NULL) == 0);
        /* Teardown MUST have processed batch[1] = cp_lk and preserved CarPlay's lock! */
        assert(g_bca_unlock_calls == unlk_b1 && g_bca_lock_state == 1);
        pthread_mutex_lock(&g_mu);
        g_bca_lock_state = 0;
        pthread_mutex_unlock(&g_mu);
        assert(aap_create_session("/etc/aap_system_attributes.xml", NULL, aap_cbs, &aap_h) == 0);
        push_bds_event(&hfp);
        usleep(20000);
        /* Re-arm yield via LockAddSignal -> UnlockAddSignal to test 45 s TTL & OC_AA_CTL_CONNECT recovery. */
        push_bds_event(&cp_lk);
        push_bds_event(&cp_unlk);
        usleep(20000);

        /* Recovery after LockAddSignal -> UnlockAddSignal via 45 s yield TTL expiry. */
        pthread_mutex_lock(&g_mu);
        g_clock_ms += 46000u;
        pthread_mutex_unlock(&g_mu);
        g_captured_status_cb(NULL, tcp_conn);
        wait_cond(&g_en_calls, en_6e + 6, __LINE__);
        /* Re-yield via LockAddSignal -> UnlockAddSignal, then recover via OC_AA_CTL_CONNECT. */
        push_bds_event(&cp_lk);
        wait_cond(&g_dis_calls, dis_6e + 5, __LINE__);
        push_bds_event(&cp_unlk);
        usleep(20000);
        int conn_6e_ctl = g_bds_connect_calls;
        test_bds_event_t ctl_rec = {0};
        ctl_rec.msg_type = 1007u; /* OC_AA_CTL_CONNECT */
        ctl_rec.device_id = 3u;
        push_bds_event(&ctl_rec);
        wait_cond(&g_bds_connect_calls, conn_6e_ctl + 1, __LINE__);
        /* Clear active connect_tries before 6f. */
        g_captured_status_cb(NULL, tcp_conn);
        wait_cond(&g_en_calls, en_6e + 7, __LINE__);
        g_captured_status_cb(NULL, tcp_disc);
        wait_cond(&g_dis_calls, dis_6e + 6, __LINE__);
    }

    /* 6f. #342: Wired CarPlay USB attach (CDRP ConnectedDeviceSignal index=1) while Wireless AA
     *     is active yields AA immediately (before SessionActiveCP), isolates USB yield from
     *     wireless state signals (B1a/B1b), rejects empty-serial detach wildcards (B2),
     *     clears WPP preblock if wired CarPlay arrives before TCP :5277, and clears yield
     *     immediately when the matching wired CarPlay device unplugs. */
    {
        int en_6f = g_en_calls;
        int dis_6f = g_dis_calls;
        int lk_6f = g_bca_lock_calls;
        int unlk_6f = g_bca_unlock_calls;
        int flt_cl_6f = g_bds_filter_clear_calls;

        g_captured_status_cb(NULL, tcp_conn);
        wait_cond(&g_en_calls, en_6f + 1, __LINE__);
        assert(aap_start_session(&aap_h, start_info) == 0);
        assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete") ==
               &g_sig_dummy);
        wait_cond(&g_bca_lock_calls, lk_6f + 1, __LINE__);
        assert(g_bca_lock_state == 1);

        /* Wired CarPlay iPhone attached on USB Port 1 (DevEnableCapsCb -> index=1). */
        test_bds_event_t cp_usb_in = {0};
        cp_usb_in.msg_type = 1008u; /* OC_CDRP_SIG_CONNECTED_DEVICE */
        cp_usb_in.status = 1u;
        strcpy(cp_usb_in.serial, "IPHONE_GUEST_1");
        push_bds_event(&cp_usb_in);
        wait_cond(&g_dis_calls, dis_6f + 1, __LINE__);
        wait_cond(&g_bds_filter_clear_calls, flt_cl_6f + 1, __LINE__);
        wait_cond(&g_bca_unlock_calls, unlk_6f + 1, __LINE__);
        assert(g_dis_bca_locked[dis_6f] == 0 && g_bca_lock_state == 0);

        /* Passive Pixel TCP :5277 reconnect is suppressed while wired CarPlay starts. */
        g_captured_status_cb(NULL, tcp_conn);
        usleep(30000);
        assert(g_en_calls == en_6f + 1);

        /* B1a: WirelessDeviceStatusSignal(1) during wired CarPlay startup yield MUST NOT
         * clear carplay_usb_yield_active! */
        test_bds_event_t cp_w_cancel = {0};
        cp_w_cancel.msg_type = 1005u; /* OC_CARPLAY_SIG_WIRELESS_STATE */
        cp_w_cancel.status = 1u;
        push_bds_event(&cp_w_cancel);
        usleep(20000);
        g_captured_status_cb(NULL, tcp_conn);
        usleep(30000);
        assert(g_en_calls == en_6f + 1);

        /* Unplugging a different USB device (Port 2 flash drive) does NOT clear wired CarPlay yield. */
        test_bds_event_t usb_port2_out = {0};
        usb_port2_out.msg_type = 1008u;
        usb_port2_out.status = 0u;
        strcpy(usb_port2_out.serial, "FLASH_PORT2");
        push_bds_event(&usb_port2_out);
        usleep(20000);
        g_captured_status_cb(NULL, tcp_conn);
        usleep(30000);
        assert(g_en_calls == en_6f + 1);

        /* B2: Empty serial on ConnectedDeviceSignal(0, "") MUST NOT wildcard-clear USB yield! */
        test_bds_event_t usb_empty_out = {0};
        usb_empty_out.msg_type = 1008u;
        usb_empty_out.status = 0u;
        usb_empty_out.serial[0] = '\0';
        push_bds_event(&usb_empty_out);
        usleep(20000);
        g_captured_status_cb(NULL, tcp_conn);
        usleep(30000);
        assert(g_en_calls == en_6f + 1);

        /* Unplugging the wired CarPlay iPhone clears yield immediately -> AA recovers. */
        test_bds_event_t cp_usb_out = {0};
        cp_usb_out.msg_type = 1008u;
        cp_usb_out.status = 0u;
        strcpy(cp_usb_out.serial, "IPHONE_GUEST_1");
        push_bds_event(&cp_usb_out);
        usleep(20000);
        g_captured_status_cb(NULL, tcp_conn);
        wait_cond(&g_en_calls, en_6f + 2, __LINE__);
        g_captured_status_cb(NULL, tcp_disc);
        wait_cond(&g_dis_calls, dis_6f + 2, __LINE__);

        /* B1b: Stale carplay_usb_attached == 1 (after USB yield TTL expiry) + later wireless
         * CarPlay yield + ConnectedDeviceSignal(0, "IPHONE_GUEST_1") MUST NOT clear wireless yield! */
        push_bds_event(&cp_usb_in);
        usleep(20000);
        pthread_mutex_lock(&g_mu);
        g_clock_ms += 46000u; /* expire carplay_usb_yield_active while carplay_usb_attached stays 1 */
        pthread_mutex_unlock(&g_mu);
        test_bds_event_t cp_lk_b1b = {0};
        cp_lk_b1b.msg_type = 1001u; /* arm wireless carplay_yield_active */
        push_bds_event(&cp_lk_b1b);
        usleep(20000);
        push_bds_event(&cp_usb_out); /* detaching stale USB device must NOT clear wireless yield */
        usleep(20000);
        g_captured_status_cb(NULL, tcp_conn);
        usleep(30000);
        assert(g_en_calls == en_6f + 2);
        test_bds_event_t cp_unlk_b1b = {0};
        cp_unlk_b1b.msg_type = 1002u;
        push_bds_event(&cp_unlk_b1b);
        push_bds_event(&cp_w_cancel);
        usleep(20000);

        /* ConnectedDeviceSignal(1) during active WPP preblock (before TCP :5277) clears preblock! */
        int flt_en_pre = g_bds_filter_enable_calls;
        int flt_cl_pre = g_bds_filter_clear_calls;
        int pty_pre = g_pty_open_calls;
        assert(socketpair(AF_UNIX, SOCK_STREAM, 0, g_pty_pair) == 0);
        assert(fcntl(g_pty_pair[0], F_SETFL, O_NONBLOCK) == 0);
        assert(fcntl(g_pty_pair[1], F_SETFL, O_NONBLOCK) == 0);
        int pfd_pre = g_pty_pair[1];
        push_bds_event(&spp);
        wait_cond(&g_bds_filter_enable_calls, flt_en_pre + 1, __LINE__);
        wait_cond(&g_pty_open_calls, pty_pre + 1, __LINE__);
        push_bds_event(&flt_echo);
        push_bds_event(&cp_usb_in);
        wait_cond(&g_bds_filter_clear_calls, flt_cl_pre + 1, __LINE__);
        push_bds_event(&flt_echo);
        close(pfd_pre);
        push_bds_event(&cp_usb_out);
        usleep(20000);
    }

    assert(aap_destroy_session(&aap_h) == 0);

    /* 7. Boot AP pre-warm (#321):
     *    7a. Standalone wireless=0 starts AP and pushes aap_update_info proactively.
     *    7b. Coexistence wireless=1 never calls start_ap, yet pushes aap_update_info
     *        once AP becomes ready, and subsequent WPP reuses pushed_ap without
     *        calling aap_update_info again.
     *    7c. Wired AA attaching while pre-warm is armed retires pre-warm cleanly
     *        (no busy-spin / no further credential probes).
     *    7d. CarPlay active at boot skips pre-warm.
     *    7e. Retry exhaustion (OC_AP_PREWARM_MAX_TRIES = 20) stops polling. */
    {
        /* 7a: standalone wireless=0 */
        pthread_mutex_lock(&g_mu);
        g_ap_started = 0;
        g_ap_allow_prewarm = 1;
        g_carplay_active = 0;
        g_clock_ms = 200000u;
        int ap_starts_before = g_ap_start_calls;
        int updates_before = g_update_calls;
        pthread_mutex_unlock(&g_mu);

        assert(aap_create_session("/etc/aap_system_attributes.xml", NULL, aap_cbs, &aap_h) == 0);
        wait_cond(&g_ap_start_calls, ap_starts_before + 1, __LINE__);
        pthread_mutex_lock(&g_mu);
        int snap_start = g_now_at_ap_start;
        pthread_mutex_unlock(&g_mu);
        wait_cond(&g_now_calls, snap_start + 1, __LINE__);
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 202000u;
        pthread_mutex_unlock(&g_mu);
        {
            char wb = 1;
            assert(write(g_dbus_pipe[1], &wb, 1) == 1);
        }
        wait_cond(&g_update_calls, updates_before + 1, __LINE__);
        pthread_mutex_lock(&g_mu);
        assert(g_ap_started == 1);
        pthread_mutex_unlock(&g_mu);
        assert(aap_destroy_session(&aap_h) == 0);

        /* 7b: wireless=1 (g_ap_allow_prewarm == 0) + post-prewarm WPP fast path */
        pthread_mutex_lock(&g_mu);
        g_ap_started = 0;
        g_ap_allow_prewarm = 0;
        g_carplay_active = 0;
        g_clock_ms = 210000u;
        ap_starts_before = g_ap_start_calls;
        updates_before = g_update_calls;
        int gets_before = g_ap_get_calls;
        pthread_mutex_unlock(&g_mu);

        assert(aap_create_session("/etc/aap_system_attributes.xml", NULL, aap_cbs, &aap_h) == 0);
        wait_cond(&g_ap_get_calls, gets_before + 1, __LINE__);
        pthread_mutex_lock(&g_mu);
        int snap_get = g_now_at_ap_get;
        pthread_mutex_unlock(&g_mu);
        wait_cond(&g_now_calls, snap_get + 1, __LINE__);
        usleep(20000);
        pthread_mutex_lock(&g_mu);
        assert(g_ap_start_calls == ap_starts_before);
        assert(g_update_calls == updates_before);
        g_ap_started = 1;
        g_clock_ms = 212000u;
        pthread_mutex_unlock(&g_mu);
        {
            char wb = 1;
            assert(write(g_dbus_pipe[1], &wb, 1) == 1);
        }
        wait_cond(&g_update_calls, updates_before + 1, __LINE__);
        /* Now WPP connects and must reuse pushed_ap without another aap_update_info. */
        assert(socketpair(AF_UNIX, SOCK_STREAM, 0, g_pty_pair) == 0);
        test_bds_event_t spp7 = {0};
        spp7.msg_type = 130u;
        spp7.status = 100u;
        spp7.service_id = 15u;
        spp7.service_type = 0x4000u;
        spp7.device_id = 1u;
        memcpy(spp7.bd_addr, (uint8_t[6]){0xaa, 0xbb, 0xcc, 0xdd, 0xee, 0xff}, 6);
        snprintf(spp7.pty_path, sizeof(spp7.pty_path), "/dev/pts/7");
        int pty_before_7 = g_pty_open_calls;
        push_bds_event(&spp7);
        wait_cond(&g_pty_open_calls, pty_before_7 + 1, __LINE__);
        uint8_t start_req[128];
        ssize_t n_start = read(g_pty_pair[1], start_req, sizeof(start_req));
        assert(n_start >= 6);
        close(g_pty_pair[1]);
        g_pty_pair[1] = -1;
        pthread_mutex_lock(&g_mu);
        assert(g_update_calls == updates_before + 1);
        assert(g_ap_start_calls == ap_starts_before);
        pthread_mutex_unlock(&g_mu);
        assert(aap_destroy_session(&aap_h) == 0);

        /* 7c: wired AA attaching while ap_prewarm_armed == 1 retires pre-warm (no busy-spin) */
        pthread_mutex_lock(&g_mu);
        g_ap_started = 0;
        g_ap_allow_prewarm = 0;
        g_carplay_active = 0;
        g_clock_ms = 220000u;
        gets_before = g_ap_get_calls;
        int en_before_7c = g_en_calls;
        pthread_mutex_unlock(&g_mu);

        assert(aap_create_session("/etc/aap_system_attributes.xml", NULL, aap_cbs, &aap_h) == 0);
        wait_cond(&g_ap_get_calls, gets_before + 1, __LINE__);
        pthread_mutex_lock(&g_mu);
        snap_get = g_now_at_ap_get;
        pthread_mutex_unlock(&g_mu);
        wait_cond(&g_now_calls, snap_get + 1, __LINE__);
        /* Attach wired AA (handle at dev_info + 4) while ap_prewarm_armed == 1,
         * then advance clock past retry and wake poll(). Must retire cleanly without
         * spinning poll(..., 0) or probing AP creds again. */
        uint8_t wired7[2184] = {0};
        void *wired7_h = (void *)(uintptr_t)0x7777u;
        memcpy(wired7 + 4, &wired7_h, sizeof(wired7_h));
        g_reg_en_cb(dm_h, wired7, g_reg_ctx);
        wait_cond(&g_en_calls, en_before_7c + 1, __LINE__);
        pthread_mutex_lock(&g_mu);
        int gets_after_wired = g_ap_get_calls;
        int now_after_wired = g_now_calls;
        g_clock_ms = 225000u;
        pthread_mutex_unlock(&g_mu);
        {
            char wb = 1;
            assert(write(g_dbus_pipe[1], &wb, 1) == 1);
        }
        usleep(40000);
        pthread_mutex_lock(&g_mu);
        assert(g_ap_get_calls == gets_after_wired);
        assert(g_now_calls - now_after_wired < 50);
        pthread_mutex_unlock(&g_mu);
        /* Detach wired AA and wake past another retry window: pre-warm stays retired. */
        uint8_t wired7_cause[8] = {0};
        g_reg_dis_cb(dm_h, wired7, wired7_cause, g_reg_ctx);
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 230000u;
        pthread_mutex_unlock(&g_mu);
        {
            char wb = 1;
            assert(write(g_dbus_pipe[1], &wb, 1) == 1);
        }
        usleep(40000);
        pthread_mutex_lock(&g_mu);
        assert(g_ap_get_calls == gets_after_wired);
        pthread_mutex_unlock(&g_mu);
        assert(aap_destroy_session(&aap_h) == 0);

        /* 7d: CarPlay active at boot skips pre-warm */
        pthread_mutex_lock(&g_mu);
        g_ap_started = 0;
        g_ap_allow_prewarm = 1;
        g_carplay_active = 1;
        g_clock_ms = 235000u;
        ap_starts_before = g_ap_start_calls;
        updates_before = g_update_calls;
        pthread_mutex_unlock(&g_mu);

        assert(aap_create_session("/etc/aap_system_attributes.xml", NULL, aap_cbs, &aap_h) == 0);
        usleep(40000);
        pthread_mutex_lock(&g_mu);
        assert(g_ap_start_calls == ap_starts_before);
        assert(g_update_calls == updates_before);
        pthread_mutex_unlock(&g_mu);
        assert(aap_destroy_session(&aap_h) == 0);

        /* 7e: retry exhaustion (OC_AP_PREWARM_MAX_TRIES == 20) stops polling */
        pthread_mutex_lock(&g_mu);
        g_ap_started = 0;
        g_ap_allow_prewarm = 0;
        g_carplay_active = 0;
        g_clock_ms = 240000u;
        gets_before = g_ap_get_calls;
        pthread_mutex_unlock(&g_mu);

        assert(aap_create_session("/etc/aap_system_attributes.xml", NULL, aap_cbs, &aap_h) == 0);
        for (int t = 1; t <= 20; ++t) {
            wait_cond(&g_ap_get_calls, gets_before + t, __LINE__);
            if (t < 20) {
                pthread_mutex_lock(&g_mu);
                int snap_t = g_now_at_ap_get;
                pthread_mutex_unlock(&g_mu);
                wait_cond(&g_now_calls, snap_t + 1, __LINE__);
            }
            pthread_mutex_lock(&g_mu);
            g_clock_ms = 240000u + (uint32_t)t * 1500u;
            pthread_mutex_unlock(&g_mu);
            char wb = 1;
            assert(write(g_dbus_pipe[1], &wb, 1) == 1);
        }
        usleep(40000);
        pthread_mutex_lock(&g_mu);
        assert(g_ap_get_calls == gets_before + 20);
        g_ap_allow_prewarm = 0;
        g_carplay_active = 0;
        pthread_mutex_unlock(&g_mu);
        assert(aap_destroy_session(&aap_h) == 0);

        /* 7f: A17 wired AA detach -> immediate Wireless AA fallback after 1.5 s settle delay. */
        pthread_mutex_lock(&g_mu);
        g_ap_started = 1;
        g_ap_allow_prewarm = 0;
        g_carplay_active = 0;
        g_clock_ms = 270000u;
        int bds_before_7f = g_bds_connect_calls;
        int en_before_7f = g_en_calls;
        int dis_before_7f = g_dis_calls;
        int now_before_7f = g_now_calls;
        pthread_mutex_unlock(&g_mu);

        assert(aap_create_session("/etc/aap_system_attributes.xml", NULL, aap_cbs, &aap_h) == 0);

        /* 7f-1: Multi-wired (2 handles) + HFP peer: detaching 1st handle must NOT arm;
         *       detaching 2nd handle arms at +1500 ms (not earlier) and sends exact payload. */
        uint8_t wired7f[2184] = {0};
        uint8_t wired7f_b[2184] = {0};
        void *wired7f_h = (void *)(uintptr_t)0x7f01u;
        void *wired7f_bh = (void *)(uintptr_t)0x7f02u;
        memcpy(wired7f + 4, &wired7f_h, sizeof(wired7f_h));
        memcpy(wired7f_b + 4, &wired7f_bh, sizeof(wired7f_bh));
        g_reg_en_cb(dm_h, wired7f, g_reg_ctx);
        g_reg_en_cb(dm_h, wired7f_b, g_reg_ctx);
        wait_cond(&g_en_calls, en_before_7f + 2, __LINE__);

        test_bds_event_t hfp7f = {0};
        hfp7f.msg_type = 130u;
        hfp7f.status = 100u;
        hfp7f.service_id = 1u;
        hfp7f.device_id = 3u;
        memcpy(hfp7f.bd_addr, (uint8_t[6]){0x02, 0x11, 0x22, 0x33, 0x44, 0x55}, 6);
        snprintf(hfp7f.bd_addr_str, sizeof(hfp7f.bd_addr_str), "02:11:22:33:44:55");
        push_bds_event(&hfp7f);
        wait_cond(&g_now_calls, now_before_7f + 1, __LINE__);
        pthread_mutex_lock(&g_mu);
        assert(g_bds_connect_calls == bds_before_7f);
        now_before_7f = g_now_calls;
        pthread_mutex_unlock(&g_mu);

        /* Detaching 1st of 2 wired handles must NOT arm A17. */
        uint8_t wired7f_cause[8] = {0};
        g_reg_dis_cb(dm_h, wired7f, wired7f_cause, g_reg_ctx);
        wait_cond(&g_dis_calls, dis_before_7f + 1, __LINE__);
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 272000u;
        pthread_mutex_unlock(&g_mu);
        {
            char wb = 1;
            assert(write(g_dbus_pipe[1], &wb, 1) == 1);
        }
        wait_cond(&g_now_calls, now_before_7f + 1, __LINE__);
        pthread_mutex_lock(&g_mu);
        assert(g_bds_connect_calls == bds_before_7f);
        g_clock_ms = 275000u;
        now_before_7f = g_now_calls;
        pthread_mutex_unlock(&g_mu);

        /* Detach 2nd (last) wired handle: supervisor drains at t=275000 ms -> armed for 276500 ms. */
        g_reg_dis_cb(dm_h, wired7f_b, wired7f_cause, g_reg_ctx);
        wait_cond(&g_dis_calls, dis_before_7f + 2, __LINE__);
        /* Wait deterministically for supervisor to call now_ms() inside maybe_rearm_after_wired_detach. */
        wait_cond(&g_now_calls, now_before_7f + 2, __LINE__);
        pthread_mutex_lock(&g_mu);
        assert(g_bds_connect_calls == bds_before_7f);
        g_clock_ms = 276000u; /* +1000 ms < 1500 ms */
        now_before_7f = g_now_calls;
        pthread_mutex_unlock(&g_mu);
        {
            char wb = 1;
            assert(write(g_dbus_pipe[1], &wb, 1) == 1);
        }
        wait_cond(&g_now_calls, now_before_7f + 1, __LINE__);
        pthread_mutex_lock(&g_mu);
        assert(g_bds_connect_calls == bds_before_7f);
        /* Advance past 1500 ms settle window -> outbound WPP RFCOMM fires with exact peer payload! */
        g_clock_ms = 276600u;
        pthread_mutex_unlock(&g_mu);
        {
            char wb = 1;
            assert(write(g_dbus_pipe[1], &wb, 1) == 1);
        }
        wait_cond(&g_bds_connect_calls, bds_before_7f + 1, __LINE__);
        pthread_mutex_lock(&g_mu);
        uint32_t req_dev_id = 0u;
        memcpy(&req_dev_id, g_last_bds_req + 32, sizeof(req_dev_id));
        assert(req_dev_id == 3u);
        assert(memcmp(g_last_bds_req + 8, (uint8_t[6]){0x02, 0x11, 0x22, 0x33, 0x44, 0x55}, 6) == 0);
        pthread_mutex_unlock(&g_mu);

        /* 7f-2: Wired detach while CarPlay is live must NOT arm A17 (proven by clearing
         *       g_carplay_active=0 BEFORE advancing clock past 1500 ms!). */
        pthread_mutex_lock(&g_mu);
        g_carplay_active = 1;
        g_clock_ms = 285000u;
        bds_before_7f = g_bds_connect_calls;
        en_before_7f = g_en_calls;
        dis_before_7f = g_dis_calls;
        pthread_mutex_unlock(&g_mu);
        g_reg_en_cb(dm_h, wired7f, g_reg_ctx);
        wait_cond(&g_en_calls, en_before_7f + 1, __LINE__);
        pthread_mutex_lock(&g_mu);
        now_before_7f = g_now_calls;
        pthread_mutex_unlock(&g_mu);
        g_reg_dis_cb(dm_h, wired7f, wired7f_cause, g_reg_ctx);
        wait_cond(&g_dis_calls, dis_before_7f + 1, __LINE__);
        wait_cond(&g_now_calls, now_before_7f + 1, __LINE__);
        /* Now CarPlay ends; advance clock +2000 ms -> STILL zero connect because A17 never armed! */
        pthread_mutex_lock(&g_mu);
        g_carplay_active = 0;
        g_clock_ms = 287000u;
        now_before_7f = g_now_calls;
        pthread_mutex_unlock(&g_mu);
        {
            char wb = 1;
            assert(write(g_dbus_pipe[1], &wb, 1) == 1);
        }
        wait_cond(&g_now_calls, now_before_7f + 1, __LINE__);
        pthread_mutex_lock(&g_mu);
        assert(g_bds_connect_calls == bds_before_7f);
        pthread_mutex_unlock(&g_mu);

        /* 7f-3: Manual disconnect (OC_AA_CTL_DISCONNECT) during wired AA blocks A17 on detach. */
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 290000u;
        bds_before_7f = g_bds_connect_calls;
        en_before_7f = g_en_calls;
        dis_before_7f = g_dis_calls;
        pthread_mutex_unlock(&g_mu);
        g_reg_en_cb(dm_h, wired7f, g_reg_ctx);
        wait_cond(&g_en_calls, en_before_7f + 1, __LINE__);
        pthread_mutex_lock(&g_mu);
        now_before_7f = g_now_calls;
        pthread_mutex_unlock(&g_mu);
        /* Let wired_seen_clear_manual drain, then send manual disconnect before unplug. */
        {
            char wb = 1;
            assert(write(g_dbus_pipe[1], &wb, 1) == 1);
        }
        wait_cond(&g_now_calls, now_before_7f + 1, __LINE__);
        test_bds_event_t disc7f = {0};
        disc7f.msg_type = 1006u; /* OC_AA_CTL_DISCONNECT */
        disc7f.device_id = 3u;
        push_bds_event(&disc7f);
        usleep(20000);
        pthread_mutex_lock(&g_mu);
        now_before_7f = g_now_calls;
        pthread_mutex_unlock(&g_mu);
        g_reg_dis_cb(dm_h, wired7f, wired7f_cause, g_reg_ctx);
        wait_cond(&g_dis_calls, dis_before_7f + 1, __LINE__);
        wait_cond(&g_now_calls, now_before_7f + 1, __LINE__);
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 292000u;
        now_before_7f = g_now_calls;
        pthread_mutex_unlock(&g_mu);
        {
            char wb = 1;
            assert(write(g_dbus_pipe[1], &wb, 1) == 1);
        }
        wait_cond(&g_now_calls, now_before_7f + 1, __LINE__);
        pthread_mutex_lock(&g_mu);
        assert(g_bds_connect_calls == bds_before_7f);
        pthread_mutex_unlock(&g_mu);

        /* 7f-4: carplay_add_locked (LockAddSignal) blocks A17 even after UnlockAddSignal. */
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 295000u;
        bds_before_7f = g_bds_connect_calls;
        en_before_7f = g_en_calls;
        dis_before_7f = g_dis_calls;
        pthread_mutex_unlock(&g_mu);
        g_reg_en_cb(dm_h, wired7f, g_reg_ctx);
        wait_cond(&g_en_calls, en_before_7f + 1, __LINE__);
        test_bds_event_t lock7f = {0};
        lock7f.msg_type = 1001u; /* OC_CARPLAY_SIG_LOCK_ADD */
        push_bds_event(&lock7f);
        usleep(20000);
        pthread_mutex_lock(&g_mu);
        now_before_7f = g_now_calls;
        pthread_mutex_unlock(&g_mu);
        g_reg_dis_cb(dm_h, wired7f, wired7f_cause, g_reg_ctx);
        wait_cond(&g_dis_calls, dis_before_7f + 1, __LINE__);
        wait_cond(&g_now_calls, now_before_7f + 1, __LINE__);
        test_bds_event_t unlock7f = {0};
        unlock7f.msg_type = 1002u; /* OC_CARPLAY_SIG_UNLOCK_ADD */
        push_bds_event(&unlock7f);
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 297000u;
        now_before_7f = g_now_calls;
        pthread_mutex_unlock(&g_mu);
        {
            char wb = 1;
            assert(write(g_dbus_pipe[1], &wb, 1) == 1);
        }
        wait_cond(&g_now_calls, now_before_7f + 1, __LINE__);
        pthread_mutex_lock(&g_mu);
        assert(g_bds_connect_calls == bds_before_7f);
        pthread_mutex_unlock(&g_mu);

        /* 7f-5: A2DP-only peer (HFP disconnected, only A2DP bit 2 set) must NOT arm A17. */
        test_bds_event_t hfp_disc7f = {0};
        hfp_disc7f.msg_type = 131u; /* OC_BDS_SIG_DISCONNECTED */
        hfp_disc7f.service_id = 1u;
        hfp_disc7f.device_id = 3u;
        push_bds_event(&hfp_disc7f);
        test_bds_event_t a2dp7f = {0};
        a2dp7f.msg_type = 130u;
        a2dp7f.status = 100u;
        a2dp7f.service_id = 2u; /* A2DP only */
        a2dp7f.device_id = 3u;
        memcpy(a2dp7f.bd_addr, (uint8_t[6]){0x02, 0x11, 0x22, 0x33, 0x44, 0x55}, 6);
        snprintf(a2dp7f.bd_addr_str, sizeof(a2dp7f.bd_addr_str), "02:11:22:33:44:55");
        push_bds_event(&a2dp7f);
        usleep(20000);
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 350000u; /* past any CarPlay yield from 7f-4 */
        bds_before_7f = g_bds_connect_calls;
        en_before_7f = g_en_calls;
        dis_before_7f = g_dis_calls;
        pthread_mutex_unlock(&g_mu);
        g_reg_en_cb(dm_h, wired7f, g_reg_ctx);
        wait_cond(&g_en_calls, en_before_7f + 1, __LINE__);
        pthread_mutex_lock(&g_mu);
        now_before_7f = g_now_calls;
        pthread_mutex_unlock(&g_mu);
        g_reg_dis_cb(dm_h, wired7f, wired7f_cause, g_reg_ctx);
        wait_cond(&g_dis_calls, dis_before_7f + 1, __LINE__);
        wait_cond(&g_now_calls, now_before_7f + 1, __LINE__);
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 352000u;
        now_before_7f = g_now_calls;
        pthread_mutex_unlock(&g_mu);
        {
            char wb = 1;
            assert(write(g_dbus_pipe[1], &wb, 1) == 1);
        }
        wait_cond(&g_now_calls, now_before_7f + 1, __LINE__);
        pthread_mutex_lock(&g_mu);
        assert(g_bds_connect_calls == bds_before_7f);
        pthread_mutex_unlock(&g_mu);

        assert(aap_destroy_session(&aap_h) == 0);
    }

    /* 8. Native Android Auto NoteOnUseData bypass (#300): gated strictly on warning=1
     *    (even when aa-wireless=0 / wired AA), suppresses enable=true and calls agree,
     *    passes through enable=false (cancel) and warning=0, and fails open on spawn error. */
    {
        extern int JCIDBUS_add_boolean_param(void *container, int val);
        extern int JCIDBUS_signal_send(void *conn, void *sig);
        extern void JCIDBUS_signal_free(void *sig);

        /* warning=0: passes through */
        g_aa_warn_on = 0;
        g_sig_send_calls = 0;
        g_sig_free_calls = 0;
        g_aa_agree_calls = 0;
        void *s0 = JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "MDModeDisplayFirstDialog");
        assert(JCIDBUS_add_boolean_param((void *)0xdead, 1) == 0);
        assert(JCIDBUS_signal_send((void *)1, s0) == 0);
        JCIDBUS_signal_free(s0);
        assert(g_sig_send_calls == 1 && g_sig_free_calls == 1 && g_aa_agree_calls == 0);

        /* warning=1, enable=1: suppressed + agree sent (even with g_wireless_on=0) */
        g_wireless_on = 0;
        g_aa_warn_on = 1;
        void *s1 = JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "MDModeDisplayFirstDialog");
        assert(JCIDBUS_add_boolean_param((void *)0xdead, 1) == 0);
        assert(JCIDBUS_signal_send((void *)1, s1) == 0);
        JCIDBUS_signal_free(s1);
        assert(g_sig_send_calls == 1 && g_sig_free_calls == 2 && g_aa_agree_calls == 1);

        /* warning=1, enable=0 (cancel): passes through */
        void *s2 = JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "MDModeDisplayFirstDialog");
        assert(JCIDBUS_add_boolean_param((void *)0xdead, 0) == 0);
        assert(JCIDBUS_signal_send((void *)1, s2) == 0);
        JCIDBUS_signal_free(s2);
        assert(g_sig_send_calls == 2 && g_sig_free_calls == 3 && g_aa_agree_calls == 1);

        /* Missing param, failed add_boolean_param, and non-dialog bool signal all pass through. */
        void *s_nop = JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "MDModeDisplayFirstDialog");
        assert(JCIDBUS_signal_send((void *)1, s_nop) == 0);
        JCIDBUS_signal_free(s_nop);

        g_sig_add_bool_rc = -1;
        void *s_addf = JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "MDModeDisplayFirstDialog");
        assert(JCIDBUS_add_boolean_param((void *)0xdead, 1) == -1);
        assert(JCIDBUS_signal_send((void *)1, s_addf) == 0);
        JCIDBUS_signal_free(s_addf);
        g_sig_add_bool_rc = 0;

        void *s_other = JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "StatusMenuInfo");
        assert(JCIDBUS_add_boolean_param((void *)0xdead, 1) == 0);
        assert(JCIDBUS_signal_send((void *)1, s_other) == 0);
        JCIDBUS_signal_free(s_other);
        assert(g_sig_send_calls == 5 && g_sig_free_calls == 6 && g_aa_agree_calls == 1);

        /* Unsent signals freed cleanly do not leak slots across >4 calls. */
        for (int i = 0; i < 8; ++i) {
            void *su = JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "MDModeDisplayFirstDialog");
            assert(JCIDBUS_add_boolean_param((void *)0xdead, 1) == 0);
            JCIDBUS_signal_free(su);
        }
        assert(g_sig_free_calls == 14);
        void *s_after = JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "MDModeDisplayFirstDialog");
        assert(JCIDBUS_add_boolean_param((void *)0xdead, 1) == 0);
        assert(JCIDBUS_signal_send((void *)1, s_after) == 0);
        JCIDBUS_signal_free(s_after);
        assert(g_sig_send_calls == 5 && g_sig_free_calls == 15 && g_aa_agree_calls == 2);

        /* warning=1 active alongside NotifyBTConnectionComplete keeps both paths independent. */
        g_wireless_on = 1;
        void *s_bt = JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete");
        assert(s_bt == &g_sig_dummy);
        assert(JCIDBUS_signal_send((void *)1, s_bt) == 0);
        JCIDBUS_signal_free(s_bt);
        assert(g_sig_send_calls == 6 && g_sig_free_calls == 16 && g_aa_agree_calls == 2);

        /* spawn failure fails open */
        g_aa_agree_fail = 1;
        void *s3 = JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "MDModeDisplayFirstDialog");
        assert(JCIDBUS_add_boolean_param((void *)0xdead, 1) == 0);
        assert(JCIDBUS_signal_send((void *)1, s3) == 0);
        JCIDBUS_signal_free(s3);
        assert(g_sig_send_calls == 7 && g_sig_free_calls == 17 && g_aa_agree_calls == 2);
        g_aa_agree_fail = 0;
        g_aa_warn_on = 0;
    }

    /* 9. OpenConnectCtl ("disconnect" / "connect") signal handling (#322):
     *    OC_AA_CTL_DISCONNECT (1006) tears down active Wireless AA and arms cooldown;
     *    OC_AA_CTL_CONNECT (1007) clears cooldown and initiates outbound WPP RFCOMM immediately. */
    {
        pthread_mutex_lock(&g_mu);
        g_ap_started = 1;
        g_ap_allow_prewarm = 0;
        g_carplay_active = 0;
        g_clock_ms = 300000u;
        int en_before = g_en_calls;
        int dis_before = g_dis_calls;
        int conn_before = g_bds_connect_calls;
        pthread_mutex_unlock(&g_mu);

        assert(aap_create_session("/etc/aap_system_attributes.xml", NULL, aap_cbs, &aap_h) == 0);
        test_bds_event_t hfp8 = {0};
        hfp8.msg_type = 130u;
        hfp8.status = 100u;
        hfp8.service_id = 1u;
        hfp8.service_type = 0x100u;
        hfp8.device_id = 3u;
        memcpy(hfp8.bd_addr, (uint8_t[6]){0x74, 0x74, 0x46, 0xb0, 0xed, 0x51}, 6);
        snprintf(hfp8.bd_addr_str, sizeof(hfp8.bd_addr_str), "74:74:46:B0:ED:51");
        push_bds_event(&hfp8);
        uint32_t tcp8_conn[2] = {0x0303u, 0u};
        g_captured_status_cb(NULL, tcp8_conn);
        wait_cond(&g_en_calls, en_before + 1, __LINE__);

        /* Manual disconnect tears down AA and blocks passive reconnect during cooldown. */
        test_bds_event_t ctl_disc = {0};
        ctl_disc.msg_type = 1006u;
        push_bds_event(&ctl_disc);
        wait_cond(&g_dis_calls, dis_before + 1, __LINE__);

        /* Passive TCP reconnect during cooldown is suppressed. */
        g_captured_status_cb(NULL, tcp8_conn);
        usleep(30000);
        pthread_mutex_lock(&g_mu);
        assert(g_en_calls == en_before + 1);
        pthread_mutex_unlock(&g_mu);

        /* Manual connect with mismatched device_id or zero device_id MUST NOT dial stale peer
         * AND MUST preserve the active yield cooldown against passive TCP reconnect (B5, R2-I1). */
        test_bds_event_t ctl_zero = {0};
        ctl_zero.msg_type = 1007u;
        ctl_zero.device_id = 0u;
        push_bds_event(&ctl_zero);
        test_bds_event_t ctl_mismatch = {0};
        ctl_mismatch.msg_type = 1007u;
        ctl_mismatch.device_id = 7u;
        push_bds_event(&ctl_mismatch);
        usleep(30000);
        g_captured_status_cb(NULL, tcp8_conn);
        usleep(30000);
        pthread_mutex_lock(&g_mu);
        assert(g_bds_connect_calls == conn_before);
        assert(g_en_calls == en_before + 1);
        pthread_mutex_unlock(&g_mu);

        /* Manual connect with matching device_id clears cooldown and triggers outbound WPP connect. */
        test_bds_event_t ctl_conn = {0};
        ctl_conn.msg_type = 1007u;
        ctl_conn.device_id = 3u;
        push_bds_event(&ctl_conn);
        wait_cond(&g_bds_connect_calls, conn_before + 1, __LINE__);
        g_captured_status_cb(NULL, tcp8_conn);
        wait_cond(&g_en_calls, en_before + 2, __LINE__);
        uint32_t tcp8_disc[2] = {0x0300u, 0u};
        g_captured_status_cb(NULL, tcp8_disc);
        wait_cond(&g_dis_calls, dis_before + 2, __LINE__);
        assert(aap_destroy_session(&aap_h) == 0);

        /* Manual connect with has_peer == 0 + authoritative MAC populates peer and dials (B5). */
        pthread_mutex_lock(&g_mu);
        g_carplay_active = 1;
        int conn_cp = g_bds_connect_calls;
        pthread_mutex_unlock(&g_mu);
        assert(aap_create_session("/etc/aap_system_attributes.xml", NULL, aap_cbs, &aap_h) == 0);
        test_bds_event_t ctl_mac = {0};
        ctl_mac.msg_type = 1007u;
        ctl_mac.device_id = 5u;
        ctl_mac.status = 1u;
        memcpy(ctl_mac.bd_addr, (uint8_t[6]){0xaa, 0xbb, 0xcc, 0xdd, 0xee, 0x05}, 6);
        snprintf(ctl_mac.bd_addr_str, sizeof(ctl_mac.bd_addr_str), "AA:BB:CC:DD:EE:05");
        /* While CarPlay active, manual connect is ignored without dialing (M5). */
        push_bds_event(&ctl_mac);
        usleep(30000);
        pthread_mutex_lock(&g_mu);
        assert(g_bds_connect_calls == conn_cp);
        g_carplay_active = 0;
        pthread_mutex_unlock(&g_mu);
        /* Once CarPlay inactive, manual connect with MAC populates peer and dials even with has_peer == 0. */
        push_bds_event(&ctl_mac);
        wait_cond(&g_bds_connect_calls, conn_cp + 1, __LINE__);
        assert(aap_destroy_session(&aap_h) == 0);
    }

    /* 10. Regression tests for H5, M4, M5, L1 handoff races: */
    {
        test_bds_event_t hfp10 = {0};
        hfp10.msg_type = 130u;
        hfp10.status = 100u;
        hfp10.service_id = 1u;
        hfp10.service_type = 0x100u;
        hfp10.device_id = 3u;
        memcpy(hfp10.bd_addr, (uint8_t[6]){0x74, 0x74, 0x46, 0xb0, 0xed, 0x51}, 6);
        snprintf(hfp10.bd_addr_str, sizeof(hfp10.bd_addr_str), "74:74:46:B0:ED:51");
        uint32_t tcp10_conn[2] = {0x0303u, 0u};
        uint32_t tcp10_disc[2] = {0x0300u, 0u};
        test_bds_event_t cp_lk10 = {0};
        cp_lk10.msg_type = 1001u;
        test_bds_event_t cp_unlk10 = {0};
        cp_unlk10.msg_type = 1002u;
        test_bds_event_t cdrp_en10 = {0};
        cdrp_en10.msg_type = 1003u;
        cdrp_en10.status = 1u;
        test_bds_event_t cp_w10 = {0};
        cp_w10.msg_type = 1005u;
        test_bds_event_t ctl_disc10 = {0};
        ctl_disc10.msg_type = 1006u;
        test_bds_event_t ctl_conn10 = {0};
        ctl_conn10.msg_type = 1007u;
        ctl_conn10.device_id = 3u;

        /* 10a. M4: Transient OpenConnectCtl AddMatch failure at boot closes connection and
         *      reconnects on next iteration instead of leaving OpenConnectCtl unsubscribed. */
        pthread_mutex_lock(&g_mu);
        g_ap_started = 1;
        g_ap_allow_prewarm = 0;
        g_carplay_active = 0;
        g_clock_ms = 400000u;
        g_add_match_fail_substr = "OpenConnectCtl";
        g_add_match_fail_once = 1;
        int open_m4 = g_dbus_open_sub_calls;
        int close_m4 = g_dbus_close_calls;
        int en_m4 = g_en_calls;
        int dis_m4 = g_dis_calls;
        pthread_mutex_unlock(&g_mu);

        assert(aap_create_session("/etc/aap_system_attributes.xml", NULL, aap_cbs, &aap_h) == 0);
        wait_cond(&g_dbus_open_sub_calls, open_m4 + 2, __LINE__);
        assert(g_dbus_close_calls >= close_m4 + 1);
        /* Reconnected session receives OpenConnectCtl cleanly. */
        push_bds_event(&hfp10);
        usleep(20000);
        g_captured_status_cb(NULL, tcp10_conn);
        wait_cond(&g_en_calls, en_m4 + 1, __LINE__);

        /* 10b-1. H5: Manual AA Disconnect cooldown is isolated from WirelessDeviceStatusSignal
         *        (1/3/4), suppresses passive TCP reconnect until TTL or OC_AA_CTL_CONNECT, and
         *        TTL expiry does NOT trigger L1 auto-reconnect even while HFP stays connected. */
        int conn_h5_1 = g_bds_connect_calls;
        push_bds_event(&ctl_disc10);
        wait_cond(&g_dis_calls, dis_m4 + 1, __LINE__);
        cp_w10.status = 1u;
        push_bds_event(&cp_w10);
        cp_w10.status = 4u;
        push_bds_event(&cp_w10);
        cp_w10.status = 3u;
        push_bds_event(&cp_w10);
        usleep(30000);
        /* Passive TCP reconnect MUST remain blocked! */
        g_captured_status_cb(NULL, tcp10_conn);
        usleep(30000);
        assert(g_en_calls == en_m4 + 1);
        /* Advance past 1.5 s and 45 s TTL: manual disconnect expiry MUST NOT re-arm L1! */
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 446000u;
        pthread_mutex_unlock(&g_mu);
        {
            char wb = 1;
            assert(write(g_dbus_pipe[1], &wb, 1) == 1);
        }
        usleep(30000);
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 450000u;
        pthread_mutex_unlock(&g_mu);
        {
            char wb = 1;
            assert(write(g_dbus_pipe[1], &wb, 1) == 1);
        }
        usleep(40000);
        assert(g_bds_connect_calls == conn_h5_1);
        /* Manual disconnect holds indefinitely (never auto-expires after 45 s) until
         * explicit OC_AA_CTL_CONNECT or wired USB AA attach. */
        g_captured_status_cb(NULL, tcp10_conn);
        usleep(30000);
        assert(g_en_calls == en_m4 + 1);
        /* Explicit OC_AA_CTL_CONNECT clears manual disconnect hold immediately. */
        push_bds_event(&ctl_conn10);
        wait_cond(&g_bds_connect_calls, conn_h5_1 + 1, __LINE__);
        g_captured_status_cb(NULL, tcp10_conn);
        wait_cond(&g_en_calls, en_m4 + 2, __LINE__);

        /* 10b-2. H5: WirelessDeviceStatusSignal(1) while carplay_add_locked == 1 MUST NOT clear
         *        carplay_yield_active (prevents background search cancel from breaking manual CP). */
        int dis_h5_2 = g_dis_calls;
        int en_h5_2 = g_en_calls;
        int conn_h5_2 = g_bds_connect_calls;
        push_bds_event(&cp_lk10);
        wait_cond(&g_dis_calls, dis_h5_2 + 1, __LINE__);
        /* Background search emits CancelConnecting(1) while carplay_add_locked is still 1. */
        cp_w10.status = 1u;
        push_bds_event(&cp_w10);
        usleep(30000);
        /* Passive TCP :5277 must STILL be suppressed! */
        g_captured_status_cb(NULL, tcp10_conn);
        usleep(30000);
        assert(g_en_calls == en_h5_2);
        /* CarPlay releases ADD lock -> carplay_yield_active STILL holds until CP completes/fails. */
        push_bds_event(&cp_unlk10);
        usleep(20000);
        g_captured_status_cb(NULL, tcp10_conn);
        usleep(30000);
        assert(g_en_calls == en_h5_2);
        assert(g_bds_connect_calls == conn_h5_2);

        /* 10b-3. H5: WirelessDeviceStatusSignal(3) while GetConnectDeviceInfo lags (returns 0)
         *        does NOT zero carplay_yield_active immediately; clamps to 5 s grace period. */
        pthread_mutex_lock(&g_mu);
        g_carplay_active = 0;
        g_clock_ms = 460000u;
        pthread_mutex_unlock(&g_mu);
        cp_w10.status = 3u;
        push_bds_event(&cp_w10);
        usleep(20000);
        /* At t+1000 ms (inside 5 s grace): passive TCP :5277 MUST still be blocked! */
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 461000u;
        pthread_mutex_unlock(&g_mu);
        g_captured_status_cb(NULL, tcp10_conn);
        usleep(30000);
        assert(g_en_calls == en_h5_2);
        /* GetConnectDeviceInfo catches up (g_carplay_active = 1) before 5 s grace expires ->
         * advancing past 5 s grace + 1.5 s L1 delay MUST keep blocking TCP and NOT dial AA! */
        pthread_mutex_lock(&g_mu);
        g_carplay_active = 1;
        g_clock_ms = 466000u; /* > 460000 + 5000 ms grace */
        pthread_mutex_unlock(&g_mu);
        {
            char wb = 1;
            assert(write(g_dbus_pipe[1], &wb, 1) == 1);
        }
        usleep(30000);
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 468000u; /* > 466000 + 1500 ms L1 delay */
        pthread_mutex_unlock(&g_mu);
        g_captured_status_cb(NULL, tcp10_conn);
        usleep(40000);
        assert(g_en_calls == en_h5_2);
        assert(g_bds_connect_calls == conn_h5_2);
        /* CarPlay ends -> Wireless AA recovers cleanly. */
        pthread_mutex_lock(&g_mu);
        g_carplay_active = 0;
        pthread_mutex_unlock(&g_mu);
        g_captured_status_cb(NULL, tcp10_conn);
        wait_cond(&g_en_calls, en_h5_2 + 1, __LINE__);

        /* Also verify grace expiry (<45 s) recovers if status=3 arrived with permanently-0 CP. */
        cp_w10.status = 2u;
        g_captured_status_cb(NULL, tcp10_disc);
        wait_cond(&g_dis_calls, dis_h5_2 + 2, __LINE__);
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 470000u;
        pthread_mutex_unlock(&g_mu);
        push_bds_event(&cp_w10);
        usleep(20000);
        cp_w10.status = 3u;
        push_bds_event(&cp_w10);
        usleep(20000);
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 476000u; /* +6 s (> 5 s grace, << 45 s full yield TTL) */
        pthread_mutex_unlock(&g_mu);
        g_captured_status_cb(NULL, tcp10_conn);
        wait_cond(&g_en_calls, en_h5_2 + 2, __LINE__);

        /* 10c-1. M5: Cross-batch burst (>8 events) with SetDeviceSettings(1) at index 7 and
         *        LockAddSignal at index 8 MUST NOT unlock jciBCA underneath CarPlay! */
        assert(aap_start_session(&aap_h, start_info) == 0);
        pthread_mutex_lock(&g_mu);
        g_lock_pause = 1;
        g_lock_in_flight = 0;
        pthread_mutex_unlock(&g_mu);
        assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete") ==
               &g_sig_dummy);
        pthread_mutex_lock(&g_mu);
        while (!g_lock_in_flight) pthread_cond_wait(&g_cb_cv, &g_mu);
        pthread_mutex_unlock(&g_mu);
        assert(g_bca_lock_state == 1);
        int unlk_m5_1 = g_bca_unlock_calls;
        int dis_m5_1 = g_dis_calls;
        test_bds_event_t flt_m5 = {0};
        flt_m5.msg_type = 127u;
        /* 7 benign events + SetDeviceSettings(1) (#8) + LockAddSignal (#9) in one burst! */
        for (int k = 0; k < 7; ++k) push_bds_event(&flt_m5);
        push_bds_event(&cdrp_en10);
        push_bds_event(&cp_lk10);
        pthread_mutex_lock(&g_mu);
        g_lock_pause = 0;
        pthread_cond_broadcast(&g_cb_cv);
        pthread_mutex_unlock(&g_mu);
        wait_cond(&g_dis_calls, dis_m5_1 + 1, __LINE__);
        usleep(40000);
        assert(g_bca_unlock_calls == unlk_m5_1 && g_bca_lock_state == 1);
        pthread_mutex_lock(&g_mu);
        g_bca_lock_state = 0;
        pthread_mutex_unlock(&g_mu);
        push_bds_event(&cp_unlk10);
        cp_w10.status = 1u;
        push_bds_event(&cp_w10);
        usleep(20000);

        /* 10c-2. M5: Just-in-time LockAddSignal arriving right before send_bca_add_lock(0)
         *        inside yield_wifi_for_carplay (injected when A2DP filter clears) MUST be
         *        detected by lookahead scan without losing trailing events! */
        int en_m5_2 = g_en_calls;
        int dis_m5_2 = g_dis_calls;
        int lk_m5_2 = g_bca_lock_calls;
        g_captured_status_cb(NULL, tcp10_conn);
        wait_cond(&g_en_calls, en_m5_2 + 1, __LINE__);
        assert(aap_start_session(&aap_h, start_info) == 0);
        assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete") ==
               &g_sig_dummy);
        wait_cond(&g_bca_lock_calls, lk_m5_2 + 1, __LINE__);
        assert(g_bca_lock_state == 1);
        int unlk_m5_2 = g_bca_unlock_calls;
        /* When yield_wifi_for_carplay -> sync_a2dp_policy clears A2DP filter, silently inject
         * [LockAddSignal, UnlockAddSignal] right before send_bca_add_lock(0)! */
        pthread_mutex_lock(&g_mu);
        g_filter_clear_silent_push = &cp_lk10;
        g_filter_clear_silent_push2 = &cp_unlk10;
        pthread_mutex_unlock(&g_mu);
        push_bds_event(&cdrp_en10);
        wait_cond(&g_dis_calls, dis_m5_2 + 1, __LINE__);
        usleep(40000);
        /* AA MUST NOT have called send_bca_add_lock(0) underneath CarPlay! */
        assert(g_bca_unlock_calls == unlk_m5_2 && g_bca_lock_state == 1);
        /* Trailing UnlockAddSignal was NOT lost (carplay_add_locked returned to 0), so
         * WirelessDeviceStatusSignal(1) now clears carplay_yield_active! */
        pthread_mutex_lock(&g_mu);
        g_bca_lock_state = 0;
        pthread_mutex_unlock(&g_mu);
        cp_w10.status = 1u;
        push_bds_event(&cp_w10);
        usleep(20000);

        /* 10c-3a. B1: LockAddSignal silently pulled by sync_a2dp_policy() on the wake_fd
         *         (OC_WEV_CONN) path while AA is active MUST drain before handle_wake_events(),
         *         suppressing spurious en_cb / dis_cb->en_cb->dis_cb churn and keeping CarPlay's
         *         ADD lock intact. */
        int en_b1a = g_en_calls;
        int lk_b1a = g_bca_lock_calls;
        g_captured_status_cb(NULL, tcp10_conn);
        wait_cond(&g_en_calls, en_b1a + 1, __LINE__);
        assert(aap_start_session(&aap_h, start_info) == 0);
        assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete") ==
               &g_sig_dummy);
        wait_cond(&g_bca_lock_calls, lk_b1a + 1, __LINE__);
        assert(g_bca_lock_state == 1);
        usleep(30000); /* settle into fresh 500 ms poll() sleep */
        int en_b1a_now = g_en_calls;
        int dis_b1a = g_dis_calls;
        int unlk_b1a = g_bca_unlock_calls;
        pthread_mutex_lock(&g_mu);
        g_pop_empty_silent_push = &cp_lk10;
        pthread_mutex_unlock(&g_mu);
        g_captured_status_cb(NULL, tcp10_conn);
        wait_cond(&g_dis_calls, dis_b1a + 1, __LINE__);
        usleep(40000);
        assert(g_en_calls == en_b1a_now);
        assert(g_dis_calls == dis_b1a + 1);
        assert(g_bca_unlock_calls == unlk_b1a && g_bca_lock_state == 1);
        pthread_mutex_lock(&g_mu);
        assert(g_pop_empty_silent_push == NULL);
        g_bca_lock_state = 0;
        pthread_mutex_unlock(&g_mu);
        push_bds_event(&cp_unlk10);
        cp_w10.status = 1u;
        push_bds_event(&cp_w10);
        usleep(20000);

        /* 10c-3b. B1: WirelessDeviceStatusSignal(2) silently pulled by sync_a2dp_policy() on
         *         the wake_fd (OC_WEV_CONN) path while AA is idle with bt_add_need_unlock == 1
         *         MUST drain before handle_wake_events() so AA does NOT enable ahead of CarPlay
         *         and status=2 is NOT silently dropped. */
        int en_b1b = g_en_calls;
        int lk_b1b = g_bca_lock_calls;
        g_captured_status_cb(NULL, tcp10_conn);
        wait_cond(&g_en_calls, en_b1b + 1, __LINE__);
        assert(aap_start_session(&aap_h, start_info) == 0);
        assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete") ==
               &g_sig_dummy);
        wait_cond(&g_bca_lock_calls, lk_b1b + 1, __LINE__);
        assert(g_bca_lock_state == 1);
        int dis_b1b = g_dis_calls;
        int fail_b1b = g_bca_lock_fail_calls;
        pthread_mutex_lock(&g_mu);
        g_bca_lock_mode = 1; /* keep bt_add_need_unlock == 1 after disconnect */
        pthread_mutex_unlock(&g_mu);
        g_captured_status_cb(NULL, tcp10_disc);
        wait_cond(&g_dis_calls, dis_b1b + 1, __LINE__);
        usleep(30000); /* settle into fresh 500 ms poll() sleep with bt_add_need_unlock == 1 */
        assert(g_bca_lock_fail_calls > fail_b1b);
        int en_b1b_now = g_en_calls;
        int unlk_b1b = g_bca_unlock_calls;
        test_bds_event_t cp_w2_b1b = {0};
        cp_w2_b1b.msg_type = 1005u;
        cp_w2_b1b.status = 2u;
        pthread_mutex_lock(&g_mu);
        g_bca_lock_mode = 0;
        g_pop_empty_silent_push = &cp_w2_b1b;
        pthread_mutex_unlock(&g_mu);
        g_captured_status_cb(NULL, tcp10_conn);
        wait_cond(&g_bca_unlock_calls, unlk_b1b + 1, __LINE__);
        usleep(40000);
        assert(g_en_calls == en_b1b_now && g_bca_lock_state == 0);
        pthread_mutex_lock(&g_mu);
        assert(g_pop_empty_silent_push == NULL);
        pthread_mutex_unlock(&g_mu);
        /* Subsequent passive TCP :5277 MUST remain blocked (status=2 armed carplay_yield_active). */
        g_captured_status_cb(NULL, tcp10_conn);
        usleep(30000);
        assert(g_en_calls == en_b1b_now);
        cp_w10.status = 1u;
        push_bds_event(&cp_w10);
        usleep(20000);

        /* 10c-4. NB2: Non-LockAddSignal events (WirelessDeviceStatusSignal & OC_BDS_SIG_CONNECTED)
         *        pulled during scan_pending_carplay_lock() are preserved in strict FIFO order
         *        (neither lost nor reordered). */
        int en_nb2 = g_en_calls;
        int lk_nb2 = g_bca_lock_calls;
        g_captured_status_cb(NULL, tcp10_conn);
        wait_cond(&g_en_calls, en_nb2 + 1, __LINE__);
        assert(aap_start_session(&aap_h, start_info) == 0);
        assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete") ==
               &g_sig_dummy);
        wait_cond(&g_bca_lock_calls, lk_nb2 + 1, __LINE__);
        assert(g_bca_lock_state == 1);
        test_bds_event_t cp_w1_nb2 = {0};
        cp_w1_nb2.msg_type = 1005u;
        cp_w1_nb2.status = 1u;
        test_bds_event_t cp_w2_nb2 = {0};
        cp_w2_nb2.msg_type = 1005u;
        cp_w2_nb2.status = 2u;
        int en_nb2a = g_en_calls;
        int dis_nb2a = g_dis_calls;
        int conn_nb2a = g_bds_connect_calls;
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 480000u;
        /* Pull [status=1, status=2] during scan_pending_carplay_lock(): FIFO leaves yield ARMED
         * and connect_tries == 0 (LIFO or dropping status=2 would leave yield cleared!). */
        g_filter_clear_silent_push = &cp_w1_nb2;
        g_filter_clear_silent_push2 = &cp_w2_nb2;
        pthread_mutex_unlock(&g_mu);
        push_bds_event(&cdrp_en10);
        wait_cond(&g_dis_calls, dis_nb2a + 1, __LINE__);
        usleep(30000);
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 482000u;
        pthread_mutex_unlock(&g_mu);
        {
            char wb = 1;
            assert(write(g_dbus_pipe[1], &wb, 1) == 1);
        }
        usleep(30000);
        assert(g_bds_connect_calls == conn_nb2a);
        g_captured_status_cb(NULL, tcp10_conn);
        usleep(30000);
        assert(g_en_calls == en_nb2a);
        push_bds_event(&cp_w1_nb2);
        usleep(20000);

        /* Also verify [OC_BDS_SIG_CONNECTED(dev 7), OC_BDS_SIG_CONNECTED(dev 8), status=1] pulled
         * during scan_pending_carplay_lock() dispatches in exact FIFO order (L1 dials dev 8). */
        int lk_nb2b = g_bca_lock_calls;
        g_captured_status_cb(NULL, tcp10_conn);
        wait_cond(&g_en_calls, en_nb2a + 1, __LINE__);
        assert(aap_start_session(&aap_h, start_info) == 0);
        assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete") ==
               &g_sig_dummy);
        wait_cond(&g_bca_lock_calls, lk_nb2b + 1, __LINE__);
        test_bds_event_t hfp_nb2_7 = hfp10;
        hfp_nb2_7.device_id = 7u;
        memcpy(hfp_nb2_7.bd_addr, (uint8_t[6]){0xaa, 0xbb, 0xcc, 0xdd, 0xee, 0x07}, 6);
        snprintf(hfp_nb2_7.bd_addr_str, sizeof(hfp_nb2_7.bd_addr_str), "AA:BB:CC:DD:EE:07");
        test_bds_event_t hfp_nb2_8 = hfp10;
        hfp_nb2_8.device_id = 8u;
        memcpy(hfp_nb2_8.bd_addr, (uint8_t[6]){0xaa, 0xbb, 0xcc, 0xdd, 0xee, 0x08}, 6);
        snprintf(hfp_nb2_8.bd_addr_str, sizeof(hfp_nb2_8.bd_addr_str), "AA:BB:CC:DD:EE:08");
        int dis_nb2b = g_dis_calls;
        int conn_nb2b = g_bds_connect_calls;
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 485000u;
        g_filter_clear_silent_push = &hfp_nb2_7;
        g_filter_clear_silent_push2 = &hfp_nb2_8;
        g_filter_clear_silent_push3 = &cp_w1_nb2;
        pthread_mutex_unlock(&g_mu);
        push_bds_event(&cdrp_en10);
        wait_cond(&g_dis_calls, dis_nb2b + 1, __LINE__);
        usleep(30000);
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 487000u;
        pthread_mutex_unlock(&g_mu);
        {
            char wb = 1;
            assert(write(g_dbus_pipe[1], &wb, 1) == 1);
        }
        wait_cond(&g_bds_connect_calls, conn_nb2b + 1, __LINE__);
        uint32_t dialed_dev = 0;
        memcpy(&dialed_dev, g_last_bds_req + 0x20, 4);
        assert(dialed_dev == 8u);
        assert(strcmp((const char *)(g_last_bds_req + 0x0e), "AA:BB:CC:DD:EE:08") == 0);
        /* Restore dev_id=3 HFP peer for subsequent tests. */
        push_bds_event(&hfp10);
        usleep(20000);

        /* 10c-5. NB1: WPP SPP connect whose sync_a2dp_policy() pulls LockAddSignal or
         *        WirelessDeviceStatusSignal(2) into g_dbus_q MUST NOT open PTY / send
         *        WifiStartRequest, and MUST dispatch the queued CarPlay signal in FIFO order. */
        test_bds_event_t spp10 = hfp10;
        spp10.service_id = 15u;
        spp10.service_type = 0x4000u;
        snprintf(spp10.pty_path, sizeof(spp10.pty_path), "/dev/pts/3");
        for (int kind = 0; kind < 2; ++kind) {
            int en_nb1 = g_en_calls;
            int lk_nb1 = g_bca_lock_calls;
            g_captured_status_cb(NULL, tcp10_conn);
            wait_cond(&g_en_calls, en_nb1 + 1, __LINE__);
            assert(aap_start_session(&aap_h, start_info) == 0);
            assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa",
                                         "NotifyBTConnectionComplete") == &g_sig_dummy);
            wait_cond(&g_bca_lock_calls, lk_nb1 + 1, __LINE__);
            assert(g_bca_lock_state == 1);
            int dis_nb1 = g_dis_calls;
            pthread_mutex_lock(&g_mu);
            g_bca_lock_mode = 1; /* leave bt_add_need_unlock == 1 after disconnect */
            pthread_mutex_unlock(&g_mu);
            g_captured_status_cb(NULL, tcp10_disc);
            wait_cond(&g_dis_calls, dis_nb1 + 1, __LINE__);
            usleep(30000);
            assert(socketpair(AF_UNIX, SOCK_STREAM, 0, g_pty_pair) == 0);
            assert(fcntl(g_pty_pair[0], F_SETFL, O_NONBLOCK) == 0);
            assert(fcntl(g_pty_pair[1], F_SETFL, O_NONBLOCK) == 0);
            int pty_nb1 = g_pty_open_calls;
            int flt_cl_nb1 = g_bds_filter_clear_calls;
            int unlk_nb1 = g_bca_unlock_calls;
            int en_nb1_now = g_en_calls;
            pthread_mutex_lock(&g_mu);
            g_bca_lock_mode = 0;
            g_filter_enable_silent_push = (kind == 0) ? &cp_lk10 : &cp_w2_nb2;
            pthread_mutex_unlock(&g_mu);
            push_bds_event(&spp10);
            wait_cond(&g_bds_filter_clear_calls, flt_cl_nb1 + 1, __LINE__);
            usleep(30000);
            assert(g_pty_open_calls == pty_nb1);
            if (kind == 0) {
                assert(g_bca_unlock_calls == unlk_nb1 && g_bca_lock_state == 1);
            } else {
                assert(g_bca_unlock_calls == unlk_nb1 + 1 && g_bca_lock_state == 0);
            }
            /* Queued CarPlay signal was preserved and dispatched -> TCP :5277 is blocked. */
            g_captured_status_cb(NULL, tcp10_conn);
            usleep(30000);
            assert(g_en_calls == en_nb1_now);
            close(g_pty_pair[0]);
            close(g_pty_pair[1]);
            g_pty_pair[0] = g_pty_pair[1] = -1;
            if (kind == 0) {
                pthread_mutex_lock(&g_mu);
                g_bca_lock_state = 0;
                pthread_mutex_unlock(&g_mu);
                push_bds_event(&cp_unlk10);
            }
            push_bds_event(&cp_w1_nb2);
            usleep(20000);
        }

        /* 10c-6. M1: Disconnected D-Bus peer with >64 buffered events defers sup_dbus_close()
         *        until remaining buffered events (event #65 = LockAddSignal) are drained. */
        int en_m1 = g_en_calls;
        g_captured_status_cb(NULL, tcp10_conn);
        wait_cond(&g_en_calls, en_m1 + 1, __LINE__);
        assert(aap_start_session(&aap_h, start_info) == 0);
        pthread_mutex_lock(&g_mu);
        g_lock_pause = 1;
        g_lock_in_flight = 0;
        pthread_mutex_unlock(&g_mu);
        assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa", "NotifyBTConnectionComplete") ==
               &g_sig_dummy);
        pthread_mutex_lock(&g_mu);
        while (!g_lock_in_flight) pthread_cond_wait(&g_cb_cv, &g_mu);
        int dis_m1 = g_dis_calls;
        int unlk_m1 = g_bca_unlock_calls;
        int close_m1 = g_dbus_close_calls;
        int open_m1 = g_dbus_open_sub_calls;
        g_dbus_open_fail = 1; /* block reconnect so #65 MUST come from the closing conn */
        g_close_q_remaining = -1;
        for (int k = 0; k < 64; ++k) {
            int next = (g_bds_tail + 1) % TEST_BDS_Q_CAP;
            assert(next != g_bds_head);
            g_bds_q[g_bds_tail] = flt_m5;
            g_bds_tail = next;
        }
        {
            int next = (g_bds_tail + 1) % TEST_BDS_Q_CAP;
            assert(next != g_bds_head);
            g_bds_q[g_bds_tail] = cp_lk10;
            g_bds_tail = next;
        }
        assert(g_dbus_cur_conn != NULL);
        g_dbus_cur_conn->connected = 0;
        {
            char wb = 1;
            assert(write(g_dbus_pipe[1], &wb, 1) == 1);
        }
        g_lock_pause = 0;
        pthread_cond_broadcast(&g_cb_cv);
        pthread_mutex_unlock(&g_mu);
        wait_cond(&g_dis_calls, dis_m1 + 1, __LINE__);
        wait_cond(&g_dbus_close_calls, close_m1 + 1, __LINE__);
        usleep(30000);
        assert(g_close_q_remaining == 0);
        assert(g_bca_unlock_calls == unlk_m1 && g_bca_lock_state == 1);
        pthread_mutex_lock(&g_mu);
        g_dbus_open_fail = 0;
        g_bca_lock_state = 0;
        pthread_mutex_unlock(&g_mu);
        wait_cond(&g_dbus_open_sub_calls, open_m1 + 1, __LINE__);
        push_bds_event(&cp_unlk10);
        push_bds_event(&cp_w1_nb2);
        push_bds_event(&hfp10);
        usleep(20000);

        /* 10d-1. L1: Aborted wireless CarPlay takeover re-arms connect_tries = 2 after 1.5 s
         *        when Pixel HFP stayed connected. */
        int en_l1 = g_en_calls;
        int dis_l1 = g_dis_calls;
        g_captured_status_cb(NULL, tcp10_conn);
        wait_cond(&g_en_calls, en_l1 + 1, __LINE__);
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 500000u;
        pthread_mutex_unlock(&g_mu);
        push_bds_event(&cp_lk10);
        wait_cond(&g_dis_calls, dis_l1 + 1, __LINE__);
        push_bds_event(&cp_unlk10);
        int conn_l1 = g_bds_connect_calls;
        cp_w10.status = 1u;
        push_bds_event(&cp_w10);
        usleep(30000); /* ensure cp_w10 is processed at g_clock_ms == 500000u */
        /* At +500 ms: MUST NOT fire yet (respects 1.5 s delay). */
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 500500u;
        pthread_mutex_unlock(&g_mu);
        usleep(30000);
        assert(g_bds_connect_calls == conn_l1);
        /* At +1600 ms: first L1 outbound WPP connect fires automatically! */
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 501600u;
        pthread_mutex_unlock(&g_mu);
        wait_cond(&g_bds_connect_calls, conn_l1 + 1, __LINE__);
        /* At +5200 ms (+3600 ms retry interval): second L1 try fires! */
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 505200u;
        pthread_mutex_unlock(&g_mu);
        wait_cond(&g_bds_connect_calls, conn_l1 + 2, __LINE__);
        /* At +10000 ms: strictly 2 tries total (no third dial). */
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 510000u;
        pthread_mutex_unlock(&g_mu);
        usleep(40000);
        assert(g_bds_connect_calls == conn_l1 + 2);

        /* 10d-2. L1: Aborted wired USB CarPlay takeover (attach then quick unplug) re-arms
         *        connect_tries = 2 after 1.5 s when Pixel HFP stayed connected. */
        g_captured_status_cb(NULL, tcp10_conn);
        wait_cond(&g_en_calls, en_l1 + 2, __LINE__);
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 520000u;
        pthread_mutex_unlock(&g_mu);
        test_bds_event_t usb_in10 = {0};
        usb_in10.msg_type = 1008u;
        usb_in10.status = 1u;
        strcpy(usb_in10.serial, "GUEST_IPHONE_L1");
        push_bds_event(&usb_in10);
        wait_cond(&g_dis_calls, dis_l1 + 2, __LINE__);
        int conn_l1_usb = g_bds_connect_calls;
        test_bds_event_t usb_out10 = {0};
        usb_out10.msg_type = 1008u;
        usb_out10.status = 0u;
        strcpy(usb_out10.serial, "GUEST_IPHONE_L1");
        push_bds_event(&usb_out10);
        usleep(20000);
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 521600u;
        pthread_mutex_unlock(&g_mu);
        wait_cond(&g_bds_connect_calls, conn_l1_usb + 1, __LINE__);

        /* 10d-3. L1: If Pixel HFP disconnected, clearing CarPlay yield MUST NOT re-arm connect. */
        test_bds_event_t hfp_disc10 = hfp10;
        hfp_disc10.msg_type = 131u;
        push_bds_event(&hfp_disc10);
        usleep(20000);
        int conn_l1_nohfp = g_bds_connect_calls;
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 530000u;
        pthread_mutex_unlock(&g_mu);
        cp_w10.status = 2u;
        push_bds_event(&cp_w10);
        cp_w10.status = 1u;
        push_bds_event(&cp_w10);
        usleep(20000);
        pthread_mutex_lock(&g_mu);
        g_clock_ms = 532000u;
        pthread_mutex_unlock(&g_mu);
        usleep(40000);
        assert(g_bds_connect_calls == conn_l1_nohfp);

        assert(aap_destroy_session(&aap_h) == 0);
    }

    for (int i = 0; i < 20; ++i) {
        assert(aap_create_session("/etc/aap_system_attributes.xml", NULL, aap_cbs, &aap_h) == 0);
        assert(aap_destroy_session(&aap_h) == 0);
    }
    close(g_dbus_pipe[0]);
    close(g_dbus_pipe[1]);

    puts("AA_WIRELESS_ENABLED_OK");
    return 0;
}
"""
        )
        exe = self.folder / "aa_wireless_host"
        cmd = [
            "clang",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-DOC_AA_TOUCH_HOST_TEST",
            "-DOC_AA_WIRELESS_HOST_TEST",
            "-fsanitize=address,undefined",
            "-fno-sanitize-recover=all",
            str(ROOT / "cmu/features/aa/touch.c"),
            str(ROOT / "cmu/features/aa/wireless.c"),
            str(harness),
            "-pthread",
            "-o",
            str(exe),
        ]
        if sys.platform == "darwin":
            cmd.append("-fno-omit-frame-pointer")
        subprocess.run(cmd, check=True, capture_output=True, timeout=30)

        res_dis = subprocess.run([str(exe), "disabled"], capture_output=True, text=True, timeout=10)
        self.assertEqual(res_dis.returncode, 0, res_dis.stdout + res_dis.stderr)
        self.assertEqual(res_dis.stdout.strip(), "AA_WIRELESS_DISABLED_OK")

        res_en = subprocess.run([str(exe), "enabled"], capture_output=True, text=True, timeout=15)
        self.assertEqual(res_en.returncode, 0, res_en.stdout + res_en.stderr)
        self.assertEqual(res_en.stdout.strip(), "AA_WIRELESS_ENABLED_OK")

    @unittest.skipUnless(shutil.which("clang"), "clang required")
    def test_aa_wireless_diag_atomic_handoff_yield_and_add_match_fail(self):
        harness = self.folder / "wireless_diag_harness.c"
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
#include <unistd.h>

typedef struct oc_aap_update_info {
    uint32_t type;
    char ip_address[128];
    uint32_t port;
    char bssid[128];
    char ssid[128];
    char passphrase[256];
    uint32_t security_mode;
    uint32_t num_channels;
    uint32_t channels[10];
    uint32_t tcp_recv_wind;
} test_aap_update_info_t;

typedef struct oc_ap_creds {
    char ssid[128];
    char passphrase[256];
    char bssid[32];
    uint32_t freq_mhz;
    int ready;
} test_ap_creds_t;

typedef struct oc_bds_event {
    uint32_t msg_type;
    uint8_t bd_addr[6];
    char bd_addr_str[18];
    uint32_t device_id;
    uint32_t service_id;
    uint32_t service_type;
    uint32_t status;
    char pty_path[24];
    char serial[64];
} test_bds_event_t;

struct oc_aap_touch_event;

typedef void (*status_cb_t)(void *ctx, const uint32_t *info);
typedef void (*dm_en_cb_t)(void *dm_h, const void *dev_info, void *ctx);
typedef void (*dm_dis_cb_t)(void *dm_h, const void *dev_info, const void *cause, void *ctx);

extern int aap_create_session(const char *xml, void *a1, void *cbs, void *handle_out);
extern int aap_start_session(void *handle, void *start_info);
extern int aap_stop_session(void *handle);
extern int aap_destroy_session(void *handle);
extern int eDevMgrRegisterProcess(void **out_handle, uint32_t cap, void *cb_struct, void *ctx);
extern void *JCIDBUS_signal_create(const char *path, const char *iface, const char *name);
extern void oc_test_wireless_set_diag_paths(const char *path, const char *tmp_path);
extern uint32_t oc_test_wireless_diag_writes(void);
extern void oc_test_wireless_reset_diag(void);
extern size_t oc_test_wireless_format_max(char buf[512]);

static pthread_mutex_t g_mu = PTHREAD_MUTEX_INITIALIZER;

/* Touch mocks (touch disabled). */
int mock_open_touch_dev(void) { return -1; }
int mock_ioctl(int fd, unsigned long req, void *arg) { (void)fd; (void)req; (void)arg; return -1; }
const char *mock_xml_out_path(void) { return "/nonexistent/aa.xml"; }
const char *mock_xml_tmp_path(void) { return "/nonexistent/aa.xml.tmp"; }
int mock_xml_in_allowed(const char *path) { (void)path; return 0; }
int mock_aap_send_touch_input(void *h, const struct oc_aap_touch_event *ev) {
    (void)h; (void)ev; return 0;
}

int mock_aa_wireless_enabled(void) { return 1; }
int mock_aa_warning_enabled(void) { return 0; }

static status_cb_t g_status_cb = NULL;
static void orig_status_cb(void *ctx, const uint32_t *info) { (void)ctx; (void)info; }

int mock_aap_create_session(const char *xml, void *a1, void *cbs, void *handle_out) {
    (void)xml; (void)a1;
    void **arr = (void **)cbs;
    pthread_mutex_lock(&g_mu);
    g_status_cb = arr ? (status_cb_t)arr[1] : NULL;
    pthread_mutex_unlock(&g_mu);
    *(uintptr_t *)handle_out = 0x55aa1001u;
    return 0;
}
int mock_aap_start_session(void *h, void *si) { (void)h; (void)si; return 0; }
int mock_aap_stop_session(void *h) { (void)h; return 0; }
int mock_aap_destroy_session(void *h) { (void)h; return 0; }
int mock_aap_send_stream_focus_state(void *h, uint32_t t, uint32_t s, uint8_t u) {
    (void)h; (void)t; (void)s; (void)u; return 0;
}
int mock_aap_update_info(void *h, const test_aap_update_info_t *info) {
    (void)h; (void)info; return 0;
}

static dm_en_cb_t g_wrapped_en = NULL;
static dm_dis_cb_t g_wrapped_dis = NULL;
static void *g_dm_ctx_saved = NULL;
static void *g_dm_handle_val = (void *)(uintptr_t)0xdd000001u;
static void orig_dm_en(void *dm_h, const void *info, void *ctx) { (void)dm_h; (void)info; (void)ctx; }
static void orig_dm_dis(void *dm_h, const void *info, const void *c, void *ctx) {
    (void)dm_h; (void)info; (void)c; (void)ctx;
}

int mock_dm_register_process(void **out_handle, uint32_t cap, void *cb_struct, void *ctx) {
    (void)cap;
    void **cb = (void **)cb_struct;
    void **tbl = (void **)cb[3];
    pthread_mutex_lock(&g_mu);
    g_wrapped_en = (dm_en_cb_t)tbl[0];
    g_wrapped_dis = (dm_dis_cb_t)tbl[1];
    g_dm_ctx_saved = ctx;
    pthread_mutex_unlock(&g_mu);
    if (out_handle) *out_handle = g_dm_handle_val;
    return 1;
}
int mock_dm_get_device_settings(void *dm_h, void *dev_h, uint32_t *s) {
    (void)dm_h; (void)dev_h; (void)s; return 1;
}

static int g_sig_dummy = 0;
void *mock_jcidbus_signal_create(const char *path, const char *iface, const char *name) {
    (void)path; (void)iface; (void)name; return &g_sig_dummy;
}
int mock_aa_send_agree(void) { return 1; }
int mock_jcidbus_add_boolean_param(void *container, int val) {
    (void)container; (void)val; return 0;
}
int mock_jcidbus_signal_send(void *conn, void *sig) {
    (void)conn; (void)sig; return 0;
}
void mock_jcidbus_signal_free(void *sig) { (void)sig; }

static int g_prewarm_should_start = 0;
static int g_ap_creds_ready = 0;
int mock_nms_should_prewarm_ap(void) {
    pthread_mutex_lock(&g_mu);
    int v = g_prewarm_should_start;
    pthread_mutex_unlock(&g_mu);
    return v;
}
int mock_nms_start_ap(void) { return 1; }
int mock_nms_get_ap_creds(test_ap_creds_t *out) {
    pthread_mutex_lock(&g_mu);
    int r = g_ap_creds_ready;
    pthread_mutex_unlock(&g_mu);
    if (!r) {
        memset(out, 0, sizeof(*out));
        return 0;
    }
    memset(out, 0, sizeof(*out));
    strcpy(out->ssid, "MazdaDiagAP");
    strcpy(out->passphrase, "DiagSecret123");
    strcpy(out->bssid, "02:11:22:33:44:55");
    out->freq_mhz = 5180u;
    out->ready = 1;
    return 1;
}

int mock_bds_send_connect(const uint8_t p[44]) { (void)p; return 1; }
int mock_bds_send_disconnect(const uint8_t p[44]) { (void)p; return 1; }
int mock_bds_send_connect_filter(const uint8_t p[184]) { (void)p; return 1; }
int mock_bca_set_add_lock(void *conn, int lock) { (void)conn; (void)lock; return 1; }

static int g_cp_active = 0;
int mock_carplay_is_active(void) {
    pthread_mutex_lock(&g_mu);
    int v = g_cp_active;
    pthread_mutex_unlock(&g_mu);
    return v;
}
int mock_open_pty(const char *path) { (void)path; return -1; }

static uint32_t g_clock_ms = 10000u;
uint32_t mock_now_ms(void) {
    pthread_mutex_lock(&g_mu);
    uint32_t v = g_clock_ms;
    pthread_mutex_unlock(&g_mu);
    return v;
}

static int g_dbus_pipe[2] = {-1, -1};
static int g_dbus_token = 1;
static int g_fail_ctl_match = 0;
static int g_fail_eavesdrop_match = 0;

#define QCAP 64
static test_bds_event_t g_q[QCAP];
static int g_q_head = 0;
static int g_q_tail = 0;

static void push_ev_batch(const test_bds_event_t *ev, int count) {
    assert(count > 0);
    pthread_mutex_lock(&g_mu);
    for (int i = 0; i < count; ++i) {
        int next = (g_q_tail + 1) % QCAP;
        assert(next != g_q_head);
        g_q[g_q_tail] = *ev;
        g_q_tail = next;
    }
    pthread_mutex_unlock(&g_mu);
    char b = 1;
    assert(write(g_dbus_pipe[1], &b, 1) == 1);
}

static void push_ev(const test_bds_event_t *ev) {
    push_ev_batch(ev, 1);
}

void *mock_dbus_open(int subscribe, int *fd_out) {
    if (fd_out) *fd_out = subscribe ? g_dbus_pipe[0] : -1;
    return &g_dbus_token;
}
int mock_dbus_add_match(void *conn, const char *rule, int timeout_ms) {
    (void)conn; (void)timeout_ms;
    pthread_mutex_lock(&g_mu);
    int fail_ctl = g_fail_ctl_match;
    int fail_eav = g_fail_eavesdrop_match;
    pthread_mutex_unlock(&g_mu);
    if (fail_ctl && strstr(rule, "OpenConnectCtl")) return 0;
    if (fail_eav && strstr(rule, "SetDeviceSettings")) return 0;
    return 1;
}
int mock_dbus_is_connected(void *conn) { return conn != NULL; }
void mock_dbus_close(void *conn) { (void)conn; }
int mock_dbus_pop_bds_event(void *conn, test_bds_event_t *out) {
    (void)conn;
    char drain[64];
    while (read(g_dbus_pipe[0], drain, sizeof(drain)) > 0) {}
    pthread_mutex_lock(&g_mu);
    if (g_q_head == g_q_tail) {
        pthread_mutex_unlock(&g_mu);
        return 0;
    }
    *out = g_q[g_q_head];
    g_q_head = (g_q_head + 1) % QCAP;
    pthread_mutex_unlock(&g_mu);
    return 1;
}

typedef struct {
    uint32_t wifi, wired, bt_ready, add_held;
    uint32_t cp_add_lock, cp_yield, cp_usb_yield, man_disc;
    uint32_t a2dp_blk, prewarm;
    uint32_t lock_add, unlock_add;
    uint32_t wdev_1, wdev_2, wdev_3, wdev_4;
    uint32_t cdrp_1, cdrp_0, ctl_conn, ctl_disc, deauth, add_match_fail, ts_ms;
} diag_vals_t;

static int parse_diag_str(const char *s, size_t len, diag_vals_t *v) {
    if (len == 0 || len > 511 || s[len - 1] != '\n') return 0;
    memset(v, 0, sizeof(*v));
    int n = sscanf(
        s,
        "wifi=%u wired=%u bt_ready=%u add_held=%u cp_add_lock=%u cp_yield=%u "
        "cp_usb_yield=%u man_disc=%u a2dp_blk=%u prewarm=%u lock_add=%u unlock_add=%u "
        "wdev_1=%u wdev_2=%u wdev_3=%u wdev_4=%u cdrp_1=%u cdrp_0=%u ctl_conn=%u "
        "ctl_disc=%u deauth=%u add_match_fail=%u ts_ms=%u\n",
        &v->wifi, &v->wired, &v->bt_ready, &v->add_held,
        &v->cp_add_lock, &v->cp_yield, &v->cp_usb_yield, &v->man_disc,
        &v->a2dp_blk, &v->prewarm,
        &v->lock_add, &v->unlock_add,
        &v->wdev_1, &v->wdev_2, &v->wdev_3, &v->wdev_4,
        &v->cdrp_1, &v->cdrp_0, &v->ctl_conn, &v->ctl_disc, &v->deauth,
        &v->add_match_fail, &v->ts_ms);
    return n == 23;
}

static int read_diag_file(const char *path, diag_vals_t *v, char raw[512]) {
    int fd = open(path, O_RDONLY);
    if (fd < 0) return 0;
    ssize_t n = read(fd, raw, 511);
    close(fd);
    if (n <= 0) return 0;
    raw[n] = '\0';
    return parse_diag_str(raw, (size_t)n, v);
}

static void assert_no_tmp(const char *tmp_path) {
    struct stat st;
    assert(lstat(tmp_path, &st) != 0 && errno == ENOENT);
}

static void wait_diag(const char *path, const char *tmp_path,
                      int (*pred)(const diag_vals_t *), diag_vals_t *out, int line) {
    char raw[512];
    raw[0] = '\0';
    for (int i = 0; i < 400; ++i) {
        if (read_diag_file(path, out, raw) && pred(out)) {
            assert_no_tmp(tmp_path);
            return;
        }
        usleep(10000);
    }
    fprintf(stderr, "wait_diag timeout at line %d, last='%s'\n", line, raw);
    abort();
}

static int pred_amf_ge1(const diag_vals_t *v) { return v->add_match_fail >= 1u; }
static int pred_amf_ge2(const diag_vals_t *v) { return v->add_match_fail >= 2u; }
static int pred_prewarm1(const diag_vals_t *v) { return v->prewarm == 1u; }
static int pred_prewarm2(const diag_vals_t *v) { return v->prewarm == 2u; }
static int pred_wifi_active(const diag_vals_t *v) { return v->wifi == 1u && v->a2dp_blk == 1u; }
static int pred_bt_locked(const diag_vals_t *v) {
    return v->wifi == 1u && v->bt_ready == 1u && v->add_held == 1u && v->lock_add == 1u;
}
static int pred_disc_unlocked(const diag_vals_t *v) {
    return v->wifi == 0u && v->bt_ready == 0u && v->add_held == 0u &&
           v->a2dp_blk == 0u && v->unlock_add == 1u;
}
static int pred_bt_locked2(const diag_vals_t *v) {
    return v->wifi == 1u && v->bt_ready == 1u && v->add_held == 1u && v->lock_add == 2u;
}
static int pred_cp_lock_yield(const diag_vals_t *v) {
    return v->wifi == 0u && v->cp_add_lock == 1u && v->cp_yield == 1u && v->add_held == 0u;
}
static int pred_cp_unlock(const diag_vals_t *v) {
    return v->cp_add_lock == 0u && v->cp_yield == 1u;
}
static int pred_wdev_all(const diag_vals_t *v) {
    return v->wdev_1 == 1u && v->wdev_2 == 3u && v->wdev_3 == 1u && v->wdev_4 == 1u &&
           v->cp_yield == 0u;
}
static int pred_wdev1_burst(const diag_vals_t *v) { return v->wdev_1 == 6u; }
static int pred_wifi_only(const diag_vals_t *v) { return v->wifi == 1u; }
static int pred_cdrp_yield(const diag_vals_t *v) {
    return v->wifi == 0u && v->cp_usb_yield == 1u && v->cdrp_1 == 1u;
}
static int pred_cdrp_clear(const diag_vals_t *v) {
    return v->cp_usb_yield == 0u && v->cdrp_0 == 1u;
}
static int pred_man_disc(const diag_vals_t *v) {
    return v->wifi == 0u && v->man_disc == 1u && v->ctl_disc >= 1u;
}
static int pred_ctl_conn(const diag_vals_t *v) {
    return v->man_disc == 0u && v->ctl_conn == 1u;
}
static int pred_wired_on(const diag_vals_t *v) { return v->wired == 1u; }
static int pred_wired_off(const diag_vals_t *v) { return v->wired == 0u; }
static int pred_bt_locked3(const diag_vals_t *v) {
    return v->wifi == 1u && v->bt_ready == 1u && v->add_held == 1u && v->lock_add == 3u;
}

int main(int argc, char **argv) {
    assert(argc == 2);
    const char *dir = argv[1];
    assert(pipe(g_dbus_pipe) == 0);
    assert(fcntl(g_dbus_pipe[0], F_SETFL, O_NONBLOCK) == 0);
    assert(fcntl(g_dbus_pipe[1], F_SETFL, O_NONBLOCK) == 0);

    /* 1. Worst-case formatted string strictly <= 511 B and parses all 23 fields. */
    char maxbuf[512];
    size_t maxn = oc_test_wireless_format_max(maxbuf);
    assert(maxn > 0 && maxn <= 511);
    assert(maxbuf[maxn - 1] == '\n');
    diag_vals_t mv;
    assert(parse_diag_str(maxbuf, maxn, &mv));
    assert(mv.wifi == 1u && mv.wired == 1u && mv.bt_ready == 1u && mv.add_held == 1u);
    assert(mv.cp_add_lock == 1u && mv.cp_yield == 1u && mv.cp_usb_yield == 1u);
    assert(mv.man_disc == 1u && mv.a2dp_blk == 1u && mv.prewarm == 2u);
    assert(mv.lock_add == 0xffffffffu && mv.unlock_add == 0xffffffffu);
    assert(mv.wdev_1 == 0xffffffffu && mv.wdev_4 == 0xffffffffu);
    assert(mv.cdrp_1 == 0xffffffffu && mv.cdrp_0 == 0xffffffffu);
    assert(mv.ctl_conn == 0xffffffffu && mv.ctl_disc == 0xffffffffu && mv.deauth == 0xffffffffu);
    assert(mv.add_match_fail == 0xffffffffu && mv.ts_ms == 0xffffffffu);

    void *dm_tbl[3] = {(void *)orig_dm_en, (void *)orig_dm_dis, NULL};
    void *dm_cb[5] = {NULL, NULL, NULL, dm_tbl, NULL};
    void *dm_h = NULL;
    assert(eDevMgrRegisterProcess(&dm_h, 8u, dm_cb, (void *)(uintptr_t)0x1234u) == 1);
    assert(g_wrapped_en != NULL && g_wrapped_dis != NULL);

    void *aap_cbs[19] = {0};
    aap_cbs[1] = (void *)orig_status_cb;
    void *aap_h = NULL;

    /* 2. O_NOFOLLOW symlink rejection on .tmp without clobbering canary or blocking. */
    char canary[256], sym_tmp[256], sym_diag[256];
    snprintf(canary, sizeof(canary), "%s/canary.txt", dir);
    snprintf(sym_tmp, sizeof(sym_tmp), "%s/sym.diag.tmp", dir);
    snprintf(sym_diag, sizeof(sym_diag), "%s/sym.diag", dir);
    {
        int cfd = open(canary, O_WRONLY | O_CREAT | O_TRUNC, 0644);
        assert(cfd >= 0);
        assert(write(cfd, "SAFE", 4) == 4);
        close(cfd);
    }
    assert(symlink(canary, sym_tmp) == 0);
    oc_test_wireless_reset_diag();
    oc_test_wireless_set_diag_paths(sym_diag, sym_tmp);
    assert(aap_create_session("/etc/aap_system_attributes.xml", NULL, aap_cbs, &aap_h) == 0);
    usleep(50000);
    assert(aap_destroy_session(&aap_h) == 0);
    assert(oc_test_wireless_diag_writes() == 0u);
    {
        struct stat st;
        assert(lstat(sym_diag, &st) != 0 && errno == ENOENT);
        char cbuf[16] = {0};
        int cfd = open(canary, O_RDONLY);
        assert(cfd >= 0);
        assert(read(cfd, cbuf, sizeof(cbuf)) == 4);
        close(cfd);
        assert(memcmp(cbuf, "SAFE", 4) == 0);
    }
    unlink(sym_tmp);

    /* 3. Unwritable/nonexistent directory never blocks supervisor start/stop. */
    oc_test_wireless_set_diag_paths("/nonexistent_oc_wdiag_dir/aa-wireless.diag",
                                    "/nonexistent_oc_wdiag_dir/aa-wireless.diag.tmp");
    assert(aap_create_session("/etc/aap_system_attributes.xml", NULL, aap_cbs, &aap_h) == 0);
    usleep(30000);
    assert(aap_destroy_session(&aap_h) == 0);
    assert(oc_test_wireless_diag_writes() == 0u);

    /* 4. AddMatch failures (required OpenConnectCtl + best-effort SetDeviceSettings) & recovery. */
    char dpath[256], dtmp[256];
    snprintf(dpath, sizeof(dpath), "%s/aa-wireless.diag", dir);
    snprintf(dtmp, sizeof(dtmp), "%s/aa-wireless.diag.tmp", dir);
    oc_test_wireless_reset_diag();
    oc_test_wireless_set_diag_paths(dpath, dtmp);
    pthread_mutex_lock(&g_mu);
    g_fail_ctl_match = 1;
    g_fail_eavesdrop_match = 1;
    g_prewarm_should_start = 1;
    g_ap_creds_ready = 0;
    pthread_mutex_unlock(&g_mu);

    assert(aap_create_session("/etc/aap_system_attributes.xml", NULL, aap_cbs, &aap_h) == 0);
    diag_vals_t dv;
    wait_diag(dpath, dtmp, pred_amf_ge1, &dv, __LINE__);
    uint32_t ts_first = dv.ts_ms;
    assert(ts_first > 0u);
    uint32_t amf_before_recover = dv.add_match_fail;
    assert(amf_before_recover >= 1u);

    /* Allow required rules to succeed while eavesdrop rule still fails -> +1 add_match_fail. */
    pthread_mutex_lock(&g_mu);
    g_fail_ctl_match = 0;
    pthread_mutex_unlock(&g_mu);
    wait_diag(dpath, dtmp, pred_amf_ge2, &dv, __LINE__);
    assert(dv.add_match_fail >= amf_before_recover + 1u);
    uint32_t amf_total = dv.add_match_fail;

    /* 5. AP prewarm transitions: prewarm 0 -> 1 (AP start) -> 2 (creds pushed). */
    wait_diag(dpath, dtmp, pred_prewarm1, &dv, __LINE__);
    pthread_mutex_lock(&g_mu);
    g_ap_creds_ready = 1;
    g_clock_ms += 1500u;
    pthread_mutex_unlock(&g_mu);
    {
        char wb = 1;
        assert(write(g_dbus_pipe[1], &wb, 1) == 1);
    }
    wait_diag(dpath, dtmp, pred_prewarm2, &dv, __LINE__);
    assert(dv.prewarm == 2u);

    /* 6. Wireless AA activation, A2DP block, bt_ready, lock_add, normal disconnect unlock_add. */
    test_bds_event_t hfp = {0};
    hfp.msg_type = 130u;
    hfp.device_id = 3u;
    hfp.service_id = 1u;
    hfp.status = 100u;
    memcpy(hfp.bd_addr, (uint8_t[6]){0xaa, 0xbb, 0xcc, 0xdd, 0xee, 0x01}, 6);
    strcpy(hfp.bd_addr_str, "AA:BB:CC:DD:EE:01");
    push_ev(&hfp);
    usleep(20000);

    uint32_t tcp_conn[2] = {0x0303u, 0u};
    uint32_t tcp_disc[2] = {0x0300u, 0u};
    uint8_t start_info[64] = {0};

    g_status_cb(NULL, tcp_conn);
    wait_diag(dpath, dtmp, pred_wifi_active, &dv, __LINE__);
    assert(dv.bt_ready == 0u && dv.add_held == 0u && dv.lock_add == 0u && dv.unlock_add == 0u);

    assert(aap_start_session(&aap_h, start_info) == 0);
    assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa",
                                 "NotifyBTConnectionComplete") == &g_sig_dummy);
    wait_diag(dpath, dtmp, pred_bt_locked, &dv, __LINE__);
    assert(dv.lock_add == 1u && dv.unlock_add == 0u && dv.a2dp_blk == 1u);

    g_status_cb(NULL, tcp_disc);
    wait_diag(dpath, dtmp, pred_disc_unlocked, &dv, __LINE__);
    assert(dv.lock_add == 1u && dv.unlock_add == 1u);

    /* 7. CarPlay wireless handoff & yield: LockAdd drops add_held WITHOUT calling unlock_add. */
    g_status_cb(NULL, tcp_conn);
    wait_diag(dpath, dtmp, pred_wifi_active, &dv, __LINE__);
    assert(aap_start_session(&aap_h, start_info) == 0);
    assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa",
                                 "NotifyBTConnectionComplete") == &g_sig_dummy);
    wait_diag(dpath, dtmp, pred_bt_locked2, &dv, __LINE__);

    test_bds_event_t cp_lk = {0};
    cp_lk.msg_type = 1001u;
    push_ev(&cp_lk);
    wait_diag(dpath, dtmp, pred_cp_lock_yield, &dv, __LINE__);
    assert(dv.unlock_add == 1u); /* MUST NOT unlock jciBCA underneath CarPlay */
    assert(dv.a2dp_blk == 0u);

    test_bds_event_t cp_unlk = {0};
    cp_unlk.msg_type = 1002u;
    push_ev(&cp_unlk);
    wait_diag(dpath, dtmp, pred_cp_unlock, &dv, __LINE__);

    /* wdev_2 -> wdev_3 (with active CarPlay) -> wdev_2 -> wdev_4 -> wdev_2 -> wdev_1 */
    test_bds_event_t wdev = {0};
    wdev.msg_type = 1005u;
    wdev.status = 2u;
    push_ev(&wdev);
    pthread_mutex_lock(&g_mu);
    g_cp_active = 1;
    pthread_mutex_unlock(&g_mu);
    wdev.status = 3u;
    push_ev(&wdev);
    usleep(20000);
    pthread_mutex_lock(&g_mu);
    g_cp_active = 0;
    pthread_mutex_unlock(&g_mu);
    wdev.status = 2u;
    push_ev(&wdev);
    wdev.status = 4u;
    push_ev(&wdev);
    wdev.status = 2u;
    push_ev(&wdev);
    wdev.status = 1u;
    push_ev(&wdev);
    wait_diag(dpath, dtmp, pred_wdev_all, &dv, __LINE__);

    /* 8. Rapid counter-only burst is throttled/coalesced cleanly. */
    uint32_t writes_before_burst = oc_test_wireless_diag_writes();
    wdev.status = 1u;
    push_ev_batch(&wdev, 5);
    wait_diag(dpath, dtmp, pred_wdev1_burst, &dv, __LINE__);
    uint32_t burst_writes = oc_test_wireless_diag_writes() - writes_before_burst;
    assert(burst_writes >= 1u && burst_writes <= 2u);

    /* 9. Wired USB CarPlay yield (cdrp_1 -> cp_usb_yield=1, cdrp_0 -> cp_usb_yield=0). */
    g_status_cb(NULL, tcp_conn);
    wait_diag(dpath, dtmp, pred_wifi_only, &dv, __LINE__);
    test_bds_event_t cdrp = {0};
    cdrp.msg_type = 1008u;
    cdrp.status = 1u;
    strcpy(cdrp.serial, "IPHONE_DIAG");
    push_ev(&cdrp);
    wait_diag(dpath, dtmp, pred_cdrp_yield, &dv, __LINE__);
    cdrp.status = 0u;
    push_ev(&cdrp);
    wait_diag(dpath, dtmp, pred_cdrp_clear, &dv, __LINE__);

    /* 10. Manual disconnect & connect control (ctl_disc -> man_disc=1, ctl_conn -> man_disc=0). */
    g_status_cb(NULL, tcp_conn);
    wait_diag(dpath, dtmp, pred_wifi_only, &dv, __LINE__);
    test_bds_event_t ctl = {0};
    ctl.msg_type = 1006u;
    push_ev(&ctl);
    wait_diag(dpath, dtmp, pred_man_disc, &dv, __LINE__);

    memset(&ctl, 0, sizeof(ctl));
    ctl.msg_type = 1007u;
    ctl.device_id = 3u;
    ctl.status = 1u;
    memcpy(ctl.bd_addr, hfp.bd_addr, 6);
    strcpy(ctl.bd_addr_str, hfp.bd_addr_str);
    push_ev(&ctl);
    wait_diag(dpath, dtmp, pred_ctl_conn, &dv, __LINE__);

    /* 11. Wired USB AA attach & detach (wired=1 -> 0); wired attach also clears manual disconnect. */
    uint8_t wired_info[2184] = {0};
    void *wired_h = (void *)(uintptr_t)0xdeadbeefu;
    memcpy(wired_info + 4, &wired_h, sizeof(wired_h));
    uint8_t detach_cause[8] = {0};
    memset(&ctl, 0, sizeof(ctl));
    ctl.msg_type = 1006u;
    push_ev(&ctl);
    wait_diag(dpath, dtmp, pred_man_disc, &dv, __LINE__);
    g_wrapped_en(dm_h, wired_info, g_dm_ctx_saved);
    wait_diag(dpath, dtmp, pred_wired_on, &dv, __LINE__);
    assert(dv.man_disc == 0u);
    g_wrapped_dis(dm_h, wired_info, detach_cause, g_dm_ctx_saved);
    wait_diag(dpath, dtmp, pred_wired_off, &dv, __LINE__);

    /* 12. Shutdown flush on aap_destroy_session writes final clean state synchronously. */
    g_status_cb(NULL, tcp_conn);
    wait_diag(dpath, dtmp, pred_wifi_active, &dv, __LINE__);
    assert(aap_start_session(&aap_h, start_info) == 0);
    assert(JCIDBUS_signal_create("/com/jci/aapa", "com.jci.aapa",
                                 "NotifyBTConnectionComplete") == &g_sig_dummy);
    wait_diag(dpath, dtmp, pred_bt_locked3, &dv, __LINE__);

    uint32_t writes_before_stop = oc_test_wireless_diag_writes();
    assert(aap_destroy_session(&aap_h) == 0);
    assert(oc_test_wireless_diag_writes() > writes_before_stop);
    assert_no_tmp(dtmp);

    char final_raw[512];
    assert(read_diag_file(dpath, &dv, final_raw));
    assert(dv.wifi == 0u && dv.wired == 0u && dv.bt_ready == 0u && dv.add_held == 0u);
    assert(dv.cp_add_lock == 0u && dv.cp_yield == 0u && dv.cp_usb_yield == 0u);
    assert(dv.man_disc == 0u && dv.a2dp_blk == 0u && dv.prewarm == 2u);
    assert(dv.lock_add == 3u && dv.unlock_add == 2u);
    assert(dv.wdev_1 == 6u && dv.wdev_2 == 3u && dv.wdev_3 == 1u && dv.wdev_4 == 1u);
    assert(dv.cdrp_1 == 1u && dv.cdrp_0 == 1u);
    assert(dv.ctl_conn == 1u && dv.ctl_disc == 2u);
    assert(dv.add_match_fail == amf_total);
    assert(dv.ts_ms > 0u);
    assert((int32_t)(dv.ts_ms - ts_first) >= 0);

    close(g_dbus_pipe[0]);
    close(g_dbus_pipe[1]);
    puts("AA_WIRELESS_DIAG_OK");
    return 0;
}
"""
        )
        exe = self.folder / "aa_wireless_diag_host"
        cmd = [
            "clang",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-DOC_AA_TOUCH_HOST_TEST",
            "-DOC_AA_WIRELESS_HOST_TEST",
            "-DOC_AA_WIRELESS_DIAG_THROTTLE_MS=300u",
            "-fsanitize=address,undefined",
            "-fno-sanitize-recover=all",
            str(ROOT / "cmu/features/aa/touch.c"),
            str(ROOT / "cmu/features/aa/wireless.c"),
            str(harness),
            "-pthread",
            "-o",
            str(exe),
        ]
        if sys.platform == "darwin":
            cmd.append("-fno-omit-frame-pointer")
        subprocess.run(cmd, check=True, capture_output=True, timeout=30)

        res = subprocess.run(
            [str(exe), str(self.folder)], capture_output=True, text=True, timeout=20
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(res.stdout.strip(), "AA_WIRELESS_DIAG_OK")

    def test_aa_transport_state_file(self):
        """Verify atomic /tmp/open-connect/aa-transport writes across wired, wireless, preemption, stop, reset, and symlink rejection (#392)."""
        harness = self.folder / "aa_transport_harness.c"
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
#include <unistd.h>

struct oc_aap_touch_event;
typedef struct {
    uint32_t type;
    char ip_address[128];
    uint32_t port;
    char bssid[128];
    char ssid[128];
    char passphrase[256];
    uint32_t security_mode;
    uint32_t num_channels;
    uint32_t channels[10];
    uint32_t tcp_recv_wind;
} test_aap_update_info_t;

typedef struct {
    char ssid[128];
    char passphrase[256];
    char bssid[32];
    uint32_t freq_mhz;
    int ready;
} test_ap_creds_t;

typedef struct {
    uint32_t msg_type;
    uint8_t bd_addr[6];
    char bd_addr_str[18];
    uint32_t device_id;
    uint32_t service_id;
    uint32_t service_type;
    uint32_t status;
    char pty_path[24];
    char serial[64];
} test_bds_event_t;

extern int aap_create_session(const char *xml, void *a1, void *cbs, void *handle_out);
extern int aap_start_session(void *handle, void *start_info);
extern int aap_stop_session(void *handle);
extern int aap_destroy_session(void *handle);
extern int eDevMgrRegisterProcess(void **out_handle, uint32_t cap, void *cb_struct, void *ctx);
extern void oc_test_wireless_set_transport_paths(const char *path, const char *tmp_path);
extern uint32_t oc_test_wireless_transport_writes(void);

typedef void (*status_cb_t)(void *ctx, const uint32_t *info);
typedef void (*dm_en_cb_t)(void *dm_h, const void *info, void *ctx);
typedef void (*dm_dis_cb_t)(void *dm_h, const void *info, const void *cause, void *ctx);

static pthread_mutex_t g_mu = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t g_cv = PTHREAD_COND_INITIALIZER;
static int g_wireless_on = 1;
static int g_start_rc = 0;
static uint32_t g_last_start_transport = 0;
static status_cb_t g_status_cb = NULL;
static dm_en_cb_t g_wrapped_en = NULL;
static dm_dis_cb_t g_wrapped_dis = NULL;
static void *g_dm_ctx = NULL;
static int g_en_calls = 0;
static int g_dis_calls = 0;
static int g_dbus_pipe[2] = {-1, -1};
static int g_dbus_tok = 1;
static uint32_t g_clock_ms = 10000u;

static void orig_status_cb(void *ctx, const uint32_t *info) { (void)ctx; (void)info; }
static void orig_dm_en(void *dm_h, const void *info, void *ctx) {
    (void)dm_h; (void)info; (void)ctx;
    pthread_mutex_lock(&g_mu);
    ++g_en_calls;
    pthread_cond_broadcast(&g_cv);
    pthread_mutex_unlock(&g_mu);
}
static void orig_dm_dis(void *dm_h, const void *info, const void *c, void *ctx) {
    (void)dm_h; (void)info; (void)c; (void)ctx;
    pthread_mutex_lock(&g_mu);
    ++g_dis_calls;
    pthread_cond_broadcast(&g_cv);
    pthread_mutex_unlock(&g_mu);
}

int mock_open_touch_dev(void) { return -1; }
int mock_ioctl(int fd, unsigned long req, void *arg) { (void)fd; (void)req; (void)arg; return -1; }
const char *mock_xml_out_path(void) { return "/nonexistent/aa.xml"; }
const char *mock_xml_tmp_path(void) { return "/nonexistent/aa.xml.tmp"; }
int mock_xml_in_allowed(const char *path) { (void)path; return 0; }
int mock_aap_send_touch_input(void *h, const struct oc_aap_touch_event *ev) { (void)h; (void)ev; return 0; }
int mock_aa_wireless_enabled(void) { return g_wireless_on; }
int mock_aa_warning_enabled(void) { return 0; }
int mock_aap_create_session(const char *xml, void *a1, void *cbs, void *handle_out) {
    (void)xml; (void)a1;
    void **arr = (void **)cbs;
    pthread_mutex_lock(&g_mu);
    g_status_cb = arr ? (status_cb_t)arr[1] : NULL;
    pthread_mutex_unlock(&g_mu);
    *(uintptr_t *)handle_out = 0x55aa2001u;
    return 0;
}
int mock_aap_start_session(void *h, void *si) {
    (void)h;
    uint32_t tr = 0;
    memcpy(&tr, (const uint8_t *)si + 20, sizeof(tr));
    pthread_mutex_lock(&g_mu);
    g_last_start_transport = tr;
    int rc = g_start_rc;
    pthread_mutex_unlock(&g_mu);
    return rc;
}
int mock_aap_stop_session(void *h) { (void)h; return 0; }
int mock_aap_destroy_session(void *h) { (void)h; return 0; }
int mock_aap_send_stream_focus_state(void *h, uint32_t t, uint32_t s, uint8_t u) {
    (void)h; (void)t; (void)s; (void)u; return 0;
}
int mock_aap_update_info(void *h, const test_aap_update_info_t *info) { (void)h; (void)info; return 0; }
int mock_dm_register_process(void **out_handle, uint32_t cap, void *cb_struct, void *ctx) {
    (void)cap;
    void **cb = (void **)cb_struct;
    void **tbl = (void **)cb[3];
    g_wrapped_en = (dm_en_cb_t)tbl[0];
    g_wrapped_dis = (dm_dis_cb_t)tbl[1];
    g_dm_ctx = ctx;
    if (out_handle) *out_handle = (void *)(uintptr_t)0xdd000002u;
    return 1;
}
int mock_dm_get_device_settings(void *dm_h, void *dev_h, uint32_t *s) { (void)dm_h; (void)dev_h; (void)s; return 1; }
static int g_sig_dummy = 0;
void *mock_jcidbus_signal_create(const char *p, const char *i, const char *n) { (void)p; (void)i; (void)n; return &g_sig_dummy; }
int mock_aa_send_agree(void) { return 1; }
int mock_jcidbus_add_boolean_param(void *c, int v) { (void)c; (void)v; return 0; }
int mock_jcidbus_signal_send(void *c, void *s) { (void)c; (void)s; return 0; }
void mock_jcidbus_signal_free(void *s) { (void)s; }
int mock_nms_should_prewarm_ap(void) { return 0; }
int mock_nms_start_ap(void) { return 1; }
int mock_nms_get_ap_creds(test_ap_creds_t *out) { memset(out, 0, sizeof(*out)); return 0; }
int mock_bds_send_connect(const uint8_t p[44]) { (void)p; return 1; }
int mock_bds_send_disconnect(const uint8_t p[44]) { (void)p; return 1; }
int mock_bds_send_connect_filter(const uint8_t p[184]) { (void)p; return 1; }
int mock_bca_set_add_lock(void *c, int l) { (void)c; (void)l; return 1; }
int mock_carplay_is_active(void) { return 0; }
int mock_open_pty(const char *p) { (void)p; return -1; }
uint32_t mock_now_ms(void) {
    pthread_mutex_lock(&g_mu);
    uint32_t t = g_clock_ms;
    pthread_mutex_unlock(&g_mu);
    return t;
}
void *mock_dbus_open(int subscribe, int *fd_out) {
    if (fd_out) *fd_out = subscribe ? g_dbus_pipe[0] : -1;
    return &g_dbus_tok;
}
int mock_dbus_add_match(void *c, const char *r, int t) { (void)c; (void)r; (void)t; return 1; }
int mock_dbus_is_connected(void *c) { (void)c; return 1; }
void mock_dbus_close(void *c) { (void)c; }
int mock_dbus_pop_bds_event(void *c, test_bds_event_t *out) {
    (void)c; (void)out;
    char drain[16];
    while (read(g_dbus_pipe[0], drain, sizeof(drain)) > 0) {}
    return 0;
}

static void read_exact(const char *path, char out[128]) {
    int fd = open(path, O_RDONLY);
    assert(fd >= 0);
    ssize_t n = read(fd, out, 127);
    close(fd);
    assert(n > 0);
    out[n] = '\0';
}

static void assert_no_file(const char *path) {
    struct stat st;
    assert(lstat(path, &st) != 0 && errno == ENOENT);
}

static void wait_int(int *counter, int target) {
    struct timespec ts;
    clock_gettime(CLOCK_REALTIME, &ts);
    ts.tv_sec += 3;
    pthread_mutex_lock(&g_mu);
    while (*counter < target) {
        int rc = pthread_cond_timedwait(&g_cv, &g_mu, &ts);
        assert(rc == 0);
    }
    pthread_mutex_unlock(&g_mu);
}

int main(int argc, char **argv) {
    assert(argc == 2);
    const char *dir = argv[1];
    assert(pipe(g_dbus_pipe) == 0);
    fcntl(g_dbus_pipe[0], F_SETFL, O_NONBLOCK);

    void *dm_tbl[3] = {(void *)orig_dm_en, (void *)orig_dm_dis, NULL};
    void *dm_cb[5] = {NULL, NULL, NULL, dm_tbl, NULL};
    void *dm_h = NULL;
    assert(eDevMgrRegisterProcess(&dm_h, 8u, dm_cb, (void *)(uintptr_t)0x5678u) == 1);

    void *aap_cbs[19] = {0};
    aap_cbs[1] = (void *)orig_status_cb;
    void *aap_h = NULL;

    char tpath[256], ttmp[256], buf[128];
    snprintf(tpath, sizeof(tpath), "%s/aa-transport", dir);
    snprintf(ttmp, sizeof(ttmp), "%s/aa-transport.tmp", dir);
    oc_test_wireless_set_transport_paths(tpath, ttmp);

    /* 1. after_create resets aa-transport atomically to active=0 transport=unknown gen=0. */
    assert(aap_create_session("/etc/aap_system_attributes.xml", NULL, aap_cbs, &aap_h) == 0);
    assert(oc_test_wireless_transport_writes() == 1u);
    read_exact(tpath, buf);
    assert(strcmp(buf, "active=0 transport=unknown gen=0\n") == 0);
    assert_no_file(ttmp);

    /* 2. Failed aap_start_session (rc != 0) does NOT update aa-transport. */
    uint8_t start_info[64] = {0};
    uint32_t usb_tr = 1u;
    memcpy(start_info + 20, &usb_tr, sizeof(usb_tr));
    g_start_rc = 0x101;
    assert(aap_start_session(&aap_h, start_info) == 0x101);
    assert(oc_test_wireless_transport_writes() == 1u);
    read_exact(tpath, buf);
    assert(strcmp(buf, "active=0 transport=unknown gen=0\n") == 0);

    /* 3. Unmatched handle does NOT write aa-transport. */
    g_start_rc = 0;
    void *other_h = NULL;
    assert(aap_start_session(&other_h, start_info) == 0);
    assert(oc_test_wireless_transport_writes() == 1u);

    /* 4. Successful wired aap_start_session writes active=1 transport=wired gen=1. */
    assert(aap_start_session(&aap_h, start_info) == 0);
    assert(g_last_start_transport == 1u);
    assert(oc_test_wireless_transport_writes() == 2u);
    read_exact(tpath, buf);
    assert(strcmp(buf, "active=1 transport=wired gen=1\n") == 0);
    assert_no_file(ttmp);

    /* 5. aap_stop_session sets active=0 while preserving last transport & gen. */
    assert(aap_stop_session(&aap_h) == 0);
    assert(oc_test_wireless_transport_writes() == 3u);
    read_exact(tpath, buf);
    assert(strcmp(buf, "active=0 transport=wired gen=1\n") == 0);
    assert_no_file(ttmp);

    /* 6. Wireless session (TCP 0x0303 -> aap_start_session) writes active=1 transport=wireless gen=2. */
    uint32_t tcp_conn[2] = {0x0303u, 0u};
    g_status_cb(NULL, tcp_conn);
    wait_int(&g_en_calls, 1);
    assert(aap_start_session(&aap_h, start_info) == 0);
    assert(g_last_start_transport == 2u);
    assert(oc_test_wireless_transport_writes() == 4u);
    read_exact(tpath, buf);
    assert(strcmp(buf, "active=1 transport=wireless gen=2\n") == 0);
    assert_no_file(ttmp);

    /* 7. Failed wireless aap_start_session leaves previous aa-transport intact. */
    g_start_rc = 0x102;
    assert(aap_start_session(&aap_h, start_info) == 0x102);
    assert(oc_test_wireless_transport_writes() == 4u);
    read_exact(tpath, buf);
    assert(strcmp(buf, "active=1 transport=wireless gen=2\n") == 0);
    g_start_rc = 0;

    /* 8. Wired USB preemption stops wireless and starts wired -> gen bumps to 3. */
    uint8_t wired_info[2184] = {0};
    void *wired_h = (void *)(uintptr_t)0xdead0001u;
    memcpy(wired_info + 4, &wired_h, sizeof(wired_h));
    g_wrapped_en(dm_h, wired_info, g_dm_ctx);
    wait_int(&g_dis_calls, 1);
    wait_int(&g_en_calls, 2);
    assert(aap_stop_session(&aap_h) == 0);
    read_exact(tpath, buf);
    assert(strcmp(buf, "active=0 transport=wireless gen=2\n") == 0);
    assert(aap_start_session(&aap_h, start_info) == 0);
    assert(g_last_start_transport == 1u);
    read_exact(tpath, buf);
    assert(strcmp(buf, "active=1 transport=wired gen=3\n") == 0);
    uint8_t detach_cause[8] = {0};
    g_wrapped_dis(dm_h, wired_info, detach_cause, g_dm_ctx);
    assert(aap_destroy_session(&aap_h) == 0);

    /* 9. Fresh aap_create_session resets transport to unknown gen=0. */
    assert(aap_create_session("/etc/aap_system_attributes.xml", NULL, aap_cbs, &aap_h) == 0);
    read_exact(tpath, buf);
    assert(strcmp(buf, "active=0 transport=unknown gen=0\n") == 0);
    assert(aap_destroy_session(&aap_h) == 0);

    /* 10. O_NOFOLLOW symlink rejection on .tmp never clobbers canary or creates destination. */
    char canary[256], sym_tmp[256], sym_tr[256];
    snprintf(canary, sizeof(canary), "%s/tr-canary.txt", dir);
    snprintf(sym_tmp, sizeof(sym_tmp), "%s/sym-tr.tmp", dir);
    snprintf(sym_tr, sizeof(sym_tr), "%s/sym-tr", dir);
    {
        int cfd = open(canary, O_WRONLY | O_CREAT | O_TRUNC, 0644);
        assert(cfd >= 0 && write(cfd, "KEEP", 4) == 4);
        close(cfd);
    }
    assert(symlink(canary, sym_tmp) == 0);
    oc_test_wireless_set_transport_paths(sym_tr, sym_tmp);
    assert(aap_create_session("/etc/aap_system_attributes.xml", NULL, aap_cbs, &aap_h) == 0);
    assert(aap_start_session(&aap_h, start_info) == 0);
    assert(oc_test_wireless_transport_writes() == 0u);
    assert_no_file(sym_tr);
    {
        char cbuf[8] = {0};
        int cfd = open(canary, O_RDONLY);
        assert(cfd >= 0 && read(cfd, cbuf, sizeof(cbuf)) == 4);
        close(cfd);
        assert(memcmp(cbuf, "KEEP", 4) == 0);
    }
    assert(aap_destroy_session(&aap_h) == 0);
    unlink(sym_tmp);

    /* 11. wireless_enabled() == 0 performs zero aa-transport writes. */
    g_wireless_on = 0;
    oc_test_wireless_set_transport_paths(tpath, ttmp);
    unlink(tpath);
    assert(aap_create_session("/etc/aap_system_attributes.xml", NULL, aap_cbs, &aap_h) == 0);
    assert(aap_start_session(&aap_h, start_info) == 0);
    assert(aap_stop_session(&aap_h) == 0);
    assert(aap_destroy_session(&aap_h) == 0);
    assert(oc_test_wireless_transport_writes() == 0u);
    assert_no_file(tpath);

    close(g_dbus_pipe[0]);
    close(g_dbus_pipe[1]);
    puts("AA_TRANSPORT_OK");
    return 0;
}
"""
        )
        exe = self.folder / "aa_transport_host"
        cmd = [
            "clang",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-DOC_AA_TOUCH_HOST_TEST",
            "-DOC_AA_WIRELESS_HOST_TEST",
            "-fsanitize=address,undefined",
            "-fno-sanitize-recover=all",
            str(ROOT / "cmu/features/aa/touch.c"),
            str(ROOT / "cmu/features/aa/wireless.c"),
            str(harness),
            "-pthread",
            "-o",
            str(exe),
        ]
        if sys.platform == "darwin":
            cmd.append("-fno-omit-frame-pointer")
        subprocess.run(cmd, check=True, capture_output=True, timeout=30)

        res = subprocess.run(
            [str(exe), str(self.folder)], capture_output=True, text=True, timeout=20
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(res.stdout.strip(), "AA_TRANSPORT_OK")

    @unittest.skipUnless(shutil.which("clang"), "clang required")
    def test_aa_wireless_host_wlan0_sta_deauth(self):
        sock_dir_obj = tempfile.TemporaryDirectory(prefix="oc-hd-", dir="/tmp")
        self.addCleanup(sock_dir_obj.cleanup)
        sock_dir = Path(sock_dir_obj.name).resolve()

        harness = self.folder / "deauth_harness.c"
        harness.write_text(
            r"""
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

typedef struct test_aap_update_info {
    uint32_t type;
    char ip_address[128];
    uint32_t port;
    char bssid[128];
    char ssid[128];
    char passphrase[256];
    uint32_t security_mode;
    uint32_t num_channels;
    uint32_t channels[10];
    uint32_t tcp_recv_wind;
} test_aap_update_info_t;

typedef struct test_ap_creds {
    char ssid[128];
    char passphrase[256];
    char bssid[32];
    uint32_t freq_mhz;
    int ready;
} test_ap_creds_t;

typedef struct test_bds_event {
    uint32_t msg_type;
    uint8_t bd_addr[6];
    char bd_addr_str[18];
    uint32_t device_id;
    uint32_t service_id;
    uint32_t service_type;
    uint32_t status;
    char pty_path[24];
    char serial[64];
} test_bds_event_t;

struct oc_aap_touch_event;

extern int aap_create_session(const char *xml, void *ctx, void *cbs, void *out);
extern int aap_start_session(void *handle, void *start_info);
extern int aap_stop_session(void *handle);
extern int aap_destroy_session(void *handle);
extern int eDevMgrRegisterProcess(void **out, uint32_t cap, void *cbs, void *ctx);
extern void oc_test_wireless_set_diag_paths(const char *path, const char *tmp_path);
extern void oc_test_wireless_reset_diag(void);
extern void oc_test_wireless_set_deauth_paths(const char *tcp_path, const char *arp_path,
                                              const char *hostapd_sock, const char *client_sock);
extern int oc_test_resolve_aa_peer_wifi_mac(char mac_out[18]);
extern int oc_test_hostapd_deauth_wlan0_sta(const char *mac);

typedef void (*status_cb_t)(void *ctx, const uint32_t *info);
typedef void (*dm_en_cb_t)(void *dm_h, const void *info, void *ctx);
typedef void (*dm_dis_cb_t)(void *dm_h, const void *info, const void *cause, void *ctx);

static pthread_mutex_t g_mu = PTHREAD_MUTEX_INITIALIZER;
static status_cb_t g_status_cb = NULL;
static dm_en_cb_t g_wrapped_en = NULL;
static dm_dis_cb_t g_wrapped_dis = NULL;
static void *g_dm_ctx = NULL;
static int g_en_calls = 0;
static int g_dis_calls = 0;
static int g_dbus_pipe[2] = {-1, -1};
static int g_dbus_tok = 1;
static uint32_t g_clock_ms = 10000u;
static test_bds_event_t g_ev_q[16];
static int g_ev_head = 0;
static int g_ev_tail = 0;

static int g_hapd_fd = -1;
static volatile int g_hapd_stop = 0;
static int g_hapd_mode = 0; /* 0="OK\n", 1="FAIL\n", 2=drop */
static int g_hapd_rx_count = 0;
static char g_hapd_last_cmd[64];

static void *mock_hostapd_thread(void *arg) {
    (void)arg;
    while (!__atomic_load_n(&g_hapd_stop, __ATOMIC_ACQUIRE)) {
        struct pollfd pfd = {g_hapd_fd, POLLIN, 0};
        int pr = poll(&pfd, 1, 20);
        if (pr <= 0 || !(pfd.revents & POLLIN)) continue;
        char buf[64];
        struct sockaddr_un peer;
        socklen_t plen = sizeof(peer);
        ssize_t n = recvfrom(g_hapd_fd, buf, sizeof(buf) - 1u, 0,
                             (struct sockaddr *)&peer, &plen);
        if (n > 0) {
            buf[n] = '\0';
            pthread_mutex_lock(&g_mu);
            g_hapd_rx_count++;
            snprintf(g_hapd_last_cmd, sizeof(g_hapd_last_cmd), "%s", buf);
            int mode = g_hapd_mode;
            pthread_mutex_unlock(&g_mu);
            if (mode == 0) {
                (void)sendto(g_hapd_fd, "OK\n", 3, 0, (struct sockaddr *)&peer, plen);
            } else if (mode == 1) {
                (void)sendto(g_hapd_fd, "FAIL\n", 5, 0, (struct sockaddr *)&peer, plen);
            }
        }
    }
    return NULL;
}

static void push_bds_ev(const test_bds_event_t *ev) {
    pthread_mutex_lock(&g_mu);
    g_ev_q[g_ev_tail++ & 15] = *ev;
    pthread_mutex_unlock(&g_mu);
    char b = 1;
    (void)write(g_dbus_pipe[1], &b, 1);
}

static void wait_int_at(const char *tag, int *var, int want) {
    for (int i = 0; i < 400; ++i) {
        pthread_mutex_lock(&g_mu);
        int v = *var;
        pthread_mutex_unlock(&g_mu);
        if (v >= want) return;
        usleep(5000);
    }
    fprintf(stderr, "timeout %s: en=%d dis=%d hapd=%d\n", tag, g_en_calls, g_dis_calls, g_hapd_rx_count);
    assert(0 && "timed out waiting for counter");
}
#define wait_int(var, want) wait_int_at(#var, (var), (want))

static void write_file_str(const char *path, const char *s) {
    int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    assert(fd >= 0);
    size_t n = strlen(s);
    assert(write(fd, s, n) == (ssize_t)n);
    close(fd);
}

static void read_file_str(const char *path, char *buf, size_t cap) {
    int fd = open(path, O_RDONLY);
    assert(fd >= 0);
    ssize_t n = read(fd, buf, cap - 1u);
    assert(n > 0);
    buf[n] = '\0';
    close(fd);
}

int mock_aa_touch_enabled(void) { return 0; }
int mock_aa_warning_enabled(void) { return 0; }
int mock_aa_wireless_enabled(void) { return 1; }
int mock_aa_touch_is_active(void) { return 0; }
int mock_aa_get_video_caps(uint32_t *w, uint32_t *h) { (void)w; (void)h; return 0; }
int mock_open_touch_dev(void) { return -1; }
int mock_ioctl(int fd, unsigned long req, void *arg) { (void)fd; (void)req; (void)arg; return -1; }
int mock_xml_in_allowed(const char *p) { (void)p; return 0; }
const char *mock_xml_out_path(void) { return NULL; }
const char *mock_xml_tmp_path(void) { return NULL; }
int mock_aap_send_touch_input(void *h, const struct oc_aap_touch_event *e) { (void)h; (void)e; return 0; }
int mock_aap_create_session(const char *x, void *c, void *cbs, void *out) {
    (void)x; (void)c;
    void **words = (void **)cbs;
    g_status_cb = (status_cb_t)words[1];
    if (out) *(void **)out = (void *)(uintptr_t)0xaa000010u;
    return 0;
}
int mock_aap_start_session(void *h, void *si) { (void)h; (void)si; return 0; }
int mock_aap_stop_session(void *h) { (void)h; return 0; }
int mock_aap_destroy_session(void *h) { (void)h; return 0; }
int mock_aap_send_stream_focus_state(void *h, uint32_t t, uint32_t s, uint8_t u) {
    (void)h; (void)t; (void)s; (void)u; return 0;
}
int mock_aap_update_info(void *h, const test_aap_update_info_t *i) { (void)h; (void)i; return 0; }
int mock_dm_register_process(void **out, uint32_t cap, void *cbs, void *ctx) {
    (void)cap;
    void **cb = (void **)cbs;
    void **tbl = (void **)cb[3];
    g_wrapped_en = (dm_en_cb_t)tbl[0];
    g_wrapped_dis = (dm_dis_cb_t)tbl[1];
    g_dm_ctx = ctx;
    if (out) *out = (void *)(uintptr_t)0xdd000010u;
    return 1;
}
int mock_dm_get_device_settings(void *d, void *h, uint32_t *s) { (void)d; (void)h; (void)s; return 1; }
static int g_sig_dummy = 0;
void *mock_jcidbus_signal_create(const char *p, const char *i, const char *n) { (void)p; (void)i; (void)n; return &g_sig_dummy; }
int mock_aa_send_agree(void) { return 1; }
int mock_jcidbus_add_boolean_param(void *c, int v) { (void)c; (void)v; return 0; }
int mock_jcidbus_signal_send(void *c, void *s) { (void)c; (void)s; return 0; }
void mock_jcidbus_signal_free(void *s) { (void)s; }
int mock_nms_should_prewarm_ap(void) { return 0; }
int mock_nms_start_ap(void) { return 1; }
int mock_nms_get_ap_creds(test_ap_creds_t *out) { memset(out, 0, sizeof(*out)); return 0; }
int mock_bds_send_connect(const uint8_t p[44]) { (void)p; return 1; }
int mock_bds_send_disconnect(const uint8_t p[44]) { (void)p; return 1; }
int mock_bds_send_connect_filter(const uint8_t p[184]) { (void)p; return 1; }
int mock_bca_set_add_lock(void *c, int l) { (void)c; (void)l; return 1; }
int mock_carplay_is_active(void) { return 0; }
int mock_open_pty(const char *p) { (void)p; return -1; }
uint32_t mock_now_ms(void) {
    pthread_mutex_lock(&g_mu);
    uint32_t t = g_clock_ms;
    pthread_mutex_unlock(&g_mu);
    return t;
}
void *mock_dbus_open(int subscribe, int *fd_out) {
    if (fd_out) *fd_out = subscribe ? g_dbus_pipe[0] : -1;
    return &g_dbus_tok;
}
int mock_dbus_add_match(void *c, const char *r, int t) { (void)c; (void)r; (void)t; return 1; }
int mock_dbus_is_connected(void *c) { (void)c; return 1; }
void mock_dbus_close(void *c) { (void)c; }
int mock_dbus_pop_bds_event(void *c, test_bds_event_t *out) {
    (void)c;
    char drain[16];
    while (read(g_dbus_pipe[0], drain, sizeof(drain)) > 0) {}
    pthread_mutex_lock(&g_mu);
    int has = (g_ev_head != g_ev_tail);
    if (has) *out = g_ev_q[g_ev_head++ & 15];
    pthread_mutex_unlock(&g_mu);
    return has;
}

static void fake_orig_status_cb(void *ctx, const uint32_t *info) { (void)ctx; (void)info; }
static void fake_dm_en(void *d, const void *i, void *c) {
    (void)d; (void)i; (void)c;
    pthread_mutex_lock(&g_mu); g_en_calls++; pthread_mutex_unlock(&g_mu);
}
static void fake_dm_dis(void *d, const void *i, const void *k, void *c) {
    (void)d; (void)i; (void)k; (void)c;
    pthread_mutex_lock(&g_mu); g_dis_calls++; pthread_mutex_unlock(&g_mu);
}

int main(int argc, char **argv) {
    assert(argc == 3);
    const char *work_dir = argv[1];
    const char *sock_dir = argv[2];
    char tcp_path[256], arp_path[256], diag_path[256], diag_tmp[256], hapd_sock[96], cli_sock[96];
    snprintf(tcp_path, sizeof(tcp_path), "%s/proc_tcp", work_dir);
    snprintf(arp_path, sizeof(arp_path), "%s/proc_arp", work_dir);
    snprintf(diag_path, sizeof(diag_path), "%s/aa-wireless.diag", work_dir);
    snprintf(diag_tmp, sizeof(diag_tmp), "%s/aa-wireless.diag.tmp", work_dir);
    snprintf(hapd_sock, sizeof(hapd_sock), "%s/s", sock_dir);
    snprintf(cli_sock, sizeof(cli_sock), "%s/c", sock_dir);

    /* 1. Unit-test /proc/net/tcp + /proc/net/arp parsing and edge cases. */
    oc_test_wireless_set_deauth_paths(tcp_path, arp_path, hapd_sock, cli_sock);
    oc_test_wireless_set_diag_paths(diag_path, diag_tmp);
    oc_test_wireless_reset_diag();

    /* 1a. >255 B overflow line + missing trailing LF + earlier non-wlan0 :5277 entry +
     *     loopback 127.0.0.2 + CarPlay iPhone 192.168.100.101 + real wlan0 AA peer .100. */
    const char *base_tcp =
        "  sl  local_address rem_address   st tx_queue rx_queue\n"
        "   0: 00000000:149D 00000000:0000 0A 00000000:00000000\n"
        "   1: 0164A8C0:1B58 6564A8C0:C001 01 00000000:00000000\n"
        "   2: 0200007F:149D 0200007F:9999 01 00000000:00000000\n"
        "   3: 0164A8C0:149D 6664A8C0:B800 01 00000000:00000000\n"
        "   4: 0164A8C0:149D 6464A8C0:B832 01 00000000:00000000";
    char big_tcp[1024];
    snprintf(big_tcp, sizeof(big_tcp),
        "  sl  local_address rem_address   st tx_queue rx_queue "
        "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
        "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
        "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef\n%s",
        base_tcp + 55);
    write_file_str(tcp_path, big_tcp);

    const char *base_arp =
        "IP address       HW type     Flags       HW address            Mask     Device\n"
        "192.168.100.100  0x1         0x0         00:00:00:00:00:00     *        wlan0\n"
        "192.168.100.100  0x1         0x1         aa:bb:cc:dd:ee:99     *        wlan0\n"
        "192.168.100.102  0x1         0x2         de:ad:be:ef:00:99     *        usb0\n"
        "192.168.100.101  0x1         0x2         12:22:33:44:55:66     *        wlan0\n"
        "192.168.100.100  0x1         0x2         AA:BB:CC:DD:EE:11     *        wlan0";
    write_file_str(arp_path, base_arp);

    char mac[18] = "stale";
    assert(oc_test_resolve_aa_peer_wifi_mac(mac) == 1);
    assert(strcmp(mac, "aa:bb:cc:dd:ee:11") == 0);

    /* 1b. Duplicate :5277 connections for the SAME wlan0 MAC succeed. */
    write_file_str(tcp_path,
        "  sl  local_address rem_address   st\n"
        "   0: 0164A8C0:149D 6464A8C0:B832 01\n"
        "   1: 0164A8C0:149D 6464A8C0:B833 01\n");
    assert(oc_test_resolve_aa_peer_wifi_mac(mac) == 1);
    assert(strcmp(mac, "aa:bb:cc:dd:ee:11") == 0);

    /* 1c. Two :5277 peers mapping to DIFFERENT wlan0 MACs fail closed (ambiguous). */
    write_file_str(tcp_path,
        "  sl  local_address rem_address   st\n"
        "   0: 0164A8C0:149D 6464A8C0:B832 01\n"
        "   1: 0164A8C0:149D 6564A8C0:B833 01\n");
    snprintf(mac, sizeof(mac), "stale");
    assert(oc_test_resolve_aa_peer_wifi_mac(mac) == 0);
    assert(mac[0] == '\0');

    /* 1d. Multicast MAC and non-ATF_COM (0x01) ARP entries fail closed & clear out[0]. */
    write_file_str(tcp_path,
        "  sl  local_address rem_address   st\n"
        "   0: 0164A8C0:149D 6464A8C0:B832 01\n");
    write_file_str(arp_path,
        "IP address       HW type     Flags       HW address            Mask     Device\n"
        "192.168.100.100  0x1         0x2         01:00:5e:00:00:01     *        wlan0\n");
    snprintf(mac, sizeof(mac), "stale");
    assert(oc_test_resolve_aa_peer_wifi_mac(mac) == 0);
    assert(mac[0] == '\0');

    write_file_str(arp_path,
        "IP address       HW type     Flags       HW address            Mask     Device\n"
        "192.168.100.100  0x1         0x1         aa:bb:cc:dd:ee:11     *        wlan0\n");
    snprintf(mac, sizeof(mac), "stale");
    assert(oc_test_resolve_aa_peer_wifi_mac(mac) == 0);
    assert(mac[0] == '\0');

    /* Restore valid AA peer (.100 -> aa:bb:cc:dd:ee:11) + CarPlay iPhone (.101 -> 11:22:33:44:55:66). */
    write_file_str(tcp_path, base_tcp);
    write_file_str(arp_path, base_arp);

    /* Broadcast, zero, multicast MACs and missing socket fail safely. */
    assert(oc_test_hostapd_deauth_wlan0_sta("ff:ff:ff:ff:ff:ff") == 0);
    assert(oc_test_hostapd_deauth_wlan0_sta("00:00:00:00:00:00") == 0);
    assert(oc_test_hostapd_deauth_wlan0_sta("01:00:5e:00:00:01") == 0);
    assert(oc_test_hostapd_deauth_wlan0_sta("aa:bb:cc:dd:ee:11") == 0); /* No server yet */

    /* 2. Start real AF_UNIX SOCK_DGRAM mock hostapd server. */
    g_hapd_fd = socket(AF_UNIX, SOCK_DGRAM, 0);
    assert(g_hapd_fd >= 0);
    struct sockaddr_un sa;
    memset(&sa, 0, sizeof(sa));
    sa.sun_family = AF_UNIX;
    snprintf(sa.sun_path, sizeof(sa.sun_path), "%s", hapd_sock);
    unlink(hapd_sock);
    assert(bind(g_hapd_fd, (struct sockaddr *)&sa, sizeof(sa)) == 0);
    pthread_t hapd_thr;
    assert(pthread_create(&hapd_thr, NULL, mock_hostapd_thread, NULL) == 0);

    /* Direct helper tests: OK, FAIL, and timeout (unresponsive server). */
    assert(oc_test_hostapd_deauth_wlan0_sta("AA:BB:CC:DD:EE:11") == 1);
    pthread_mutex_lock(&g_mu);
    assert(g_hapd_rx_count == 1);
    assert(strcmp(g_hapd_last_cmd, "DEAUTHENTICATE aa:bb:cc:dd:ee:11") == 0);
    g_hapd_mode = 1; /* FAIL\n */
    pthread_mutex_unlock(&g_mu);
    assert(oc_test_hostapd_deauth_wlan0_sta("AA:BB:CC:DD:EE:11") == 0);

    pthread_mutex_lock(&g_mu);
    g_hapd_mode = 2; /* unresponsive -> ~200ms timeout */
    pthread_mutex_unlock(&g_mu);
    assert(oc_test_hostapd_deauth_wlan0_sta("AA:BB:CC:DD:EE:11") == 0);

    pthread_mutex_lock(&g_mu);
    g_hapd_mode = 0;
    g_hapd_rx_count = 0;
    g_hapd_last_cmd[0] = '\0';
    pthread_mutex_unlock(&g_mu);

    /* 3. Supervisor integration:
     *    a) Manual disconnect (1006) -> DEAUTHENTICATE Android MAC only (count=1)
     *    b) CarPlay ResetAA (1003) when was_wifi==0 -> ZERO DEAUTHENTICATE
     *    c) CarPlay ResetAA (1003) while Wireless AA active -> DEAUTHENTICATE Android MAC only (count=2)
     *    d) CarPlay ConnectedDevice(1) (1008) while Wireless AA active -> DEAUTHENTICATE Android MAC only (count=3)
     *    e) OC_WEV_DISC (0x300) clears cached MAC so subsequent CarPlay ResetAA sends ZERO DEAUTHENTICATE
     *    f) Wired USB preemption -> DEAUTHENTICATE Android MAC (count=4)
     *    g) P1.1 quick-unplug + wireless reconnect with new peer MAC does NOT deauth new peer! */
    assert(pipe(g_dbus_pipe) == 0);
    fcntl(g_dbus_pipe[0], F_SETFL, O_NONBLOCK);
    void *dm_tbl[3] = {(void *)fake_dm_en, (void *)fake_dm_dis, NULL};
    void *dm_cbs[5] = {NULL, NULL, NULL, dm_tbl, NULL};
    void *dm_h = NULL;
    assert(eDevMgrRegisterProcess(&dm_h, 8u, dm_cbs, (void *)0x55) == 1);
    void *aap_cbs[19] = {0};
    aap_cbs[1] = (void *)fake_orig_status_cb;
    void *aap_h = NULL;
    assert(aap_create_session("/etc/aap_system_attributes.xml", NULL, aap_cbs, &aap_h) == 0);

    /* 3a. Activate Wireless AA (0x303) -> manual disconnect (1006u). */
    uint32_t ev_wifi_conn = 0x303u;
    uint32_t ev_wifi_disc = 0x300u;
    g_status_cb(NULL, &ev_wifi_conn);
    wait_int(&g_en_calls, 1);

    test_bds_event_t ev;
    memset(&ev, 0, sizeof(ev));
    ev.msg_type = 1006u;
    push_bds_ev(&ev);
    wait_int(&g_dis_calls, 1);
    wait_int(&g_hapd_rx_count, 1);
    pthread_mutex_lock(&g_mu);
    assert(strcmp(g_hapd_last_cmd, "DEAUTHENTICATE aa:bb:cc:dd:ee:11") == 0);
    pthread_mutex_unlock(&g_mu);

    /* 3b. CarPlay ResetAA (1003u) while Wireless AA is NOT active -> ZERO DEAUTHENTICATE! */
    memset(&ev, 0, sizeof(ev));
    ev.msg_type = 1003u;
    ev.status = 4u;
    push_bds_ev(&ev);
    usleep(50000);
    pthread_mutex_lock(&g_mu);
    assert(g_hapd_rx_count == 1);
    pthread_mutex_unlock(&g_mu);

    /* 3c. Clear manual disconnect (1007u), bring Wireless AA back up, then CarPlay ResetAA (1003u)
     *     while concurrent CarPlay iPhone (.101) is in /proc/net/tcp+/proc/net/arp -> deauth Android only! */
    memset(&ev, 0, sizeof(ev));
    ev.msg_type = 1007u;
    ev.device_id = 1u;
    ev.status = 1u;
    snprintf(ev.bd_addr_str, sizeof(ev.bd_addr_str), "AA:BB:CC:DD:EE:11");
    push_bds_ev(&ev);
    usleep(30000);
    g_status_cb(NULL, &ev_wifi_conn);
    wait_int(&g_en_calls, 2);

    memset(&ev, 0, sizeof(ev));
    ev.msg_type = 1003u;
    ev.status = 4u;
    push_bds_ev(&ev);
    wait_int(&g_dis_calls, 2);
    wait_int(&g_hapd_rx_count, 2);
    pthread_mutex_lock(&g_mu);
    assert(strcmp(g_hapd_last_cmd, "DEAUTHENTICATE aa:bb:cc:dd:ee:11") == 0);
    pthread_mutex_unlock(&g_mu);

    /* 3d. Clear CarPlay yield (advance past yield window + 1008u status=0), reconnect
     *     Wireless AA, then CarPlay ConnectedDevice(1) (1008u) -> deauth Android only! */
    pthread_mutex_lock(&g_mu);
    g_clock_ms += 50000u;
    pthread_mutex_unlock(&g_mu);
    memset(&ev, 0, sizeof(ev));
    ev.msg_type = 1008u;
    ev.status = 0u;
    push_bds_ev(&ev);
    usleep(30000);
    g_status_cb(NULL, &ev_wifi_conn);
    wait_int(&g_en_calls, 3);
    memset(&ev, 0, sizeof(ev));
    ev.msg_type = 1008u;
    ev.status = 1u;
    snprintf(ev.serial, sizeof(ev.serial), "IPHONE_SER");
    push_bds_ev(&ev);
    wait_int(&g_dis_calls, 3);
    wait_int(&g_hapd_rx_count, 3);
    pthread_mutex_lock(&g_mu);
    assert(strcmp(g_hapd_last_cmd, "DEAUTHENTICATE aa:bb:cc:dd:ee:11") == 0);
    pthread_mutex_unlock(&g_mu);

    /* Clear CarPlay ConnectedDevice(0) + advance past yield window before next Wireless AA session. */
    pthread_mutex_lock(&g_mu);
    g_clock_ms += 50000u;
    pthread_mutex_unlock(&g_mu);
    memset(&ev, 0, sizeof(ev));
    ev.msg_type = 1008u;
    ev.status = 0u;
    push_bds_ev(&ev);
    usleep(30000);

    /* 3e. OC_WEV_DISC (0x300) clears cached MAC -> subsequent ResetAA sends ZERO deauth. */
    g_status_cb(NULL, &ev_wifi_conn);
    wait_int(&g_en_calls, 4);
    g_status_cb(NULL, &ev_wifi_disc);
    wait_int(&g_dis_calls, 4);
    usleep(30000);
    memset(&ev, 0, sizeof(ev));
    ev.msg_type = 1003u;
    ev.status = 4u;
    push_bds_ev(&ev);
    usleep(50000);
    pthread_mutex_lock(&g_mu);
    assert(g_hapd_rx_count == 3);
    pthread_mutex_unlock(&g_mu);

    /* 3f. Clear CarPlay yield, reconnect Wireless AA, start session (bumping g_wifi_gen),
     *     then wired USB preemption MUST still send DEAUTHENTICATE (count=4). */
    pthread_mutex_lock(&g_mu);
    g_clock_ms += 50000u;
    pthread_mutex_unlock(&g_mu);
    memset(&ev, 0, sizeof(ev));
    ev.msg_type = 1008u;
    ev.status = 0u;
    push_bds_ev(&ev);
    usleep(30000);
    g_status_cb(NULL, &ev_wifi_conn);
    wait_int(&g_en_calls, 5);

    uint8_t start_info[64] = {0};
    uint32_t usb_tr = 1u;
    memcpy(start_info + 20, &usb_tr, sizeof(usb_tr));
    assert(aap_start_session(&aap_h, start_info) == 0);

    uint8_t wired_info[2184] = {0};
    void *wired_h = (void *)(uintptr_t)0xdead0009u;
    memcpy(wired_info + 4, &wired_h, sizeof(wired_h));
    g_wrapped_en(dm_h, wired_info, g_dm_ctx);
    wait_int(&g_dis_calls, 5);
    wait_int(&g_hapd_rx_count, 4);
    pthread_mutex_lock(&g_mu);
    assert(strcmp(g_hapd_last_cmd, "DEAUTHENTICATE aa:bb:cc:dd:ee:11") == 0);
    pthread_mutex_unlock(&g_mu);

    uint8_t detach_cause[8] = {0};
    g_wrapped_dis(dm_h, wired_info, detach_cause, g_dm_ctx);

    /* 3g. P1.1 quick wired plug/unplug + new peer wireless reconnect never deauths new peer! */
    g_status_cb(NULL, &ev_wifi_conn);
    wait_int(&g_en_calls, 7); /* en=6 was wired attach, en=7 is wireless */
    assert(aap_start_session(&aap_h, start_info) == 0);
    write_file_str(arp_path,
        "IP address       HW type     Flags       HW address            Mask     Device\n"
        "192.168.100.100  0x1         0x2         aa:bb:cc:dd:ee:22     *        wlan0\n");
    g_wrapped_en(dm_h, wired_info, g_dm_ctx);
    g_wrapped_dis(dm_h, wired_info, detach_cause, g_dm_ctx);
    g_status_cb(NULL, &ev_wifi_conn);
    wait_int(&g_en_calls, 9); /* en=8 was wired, en=9 is new wireless peer :22 */
    usleep(50000);
    pthread_mutex_lock(&g_mu);
    /* Must NEVER have deauthed the newly reconnected :22 peer! */
    assert(strstr(g_hapd_last_cmd, "aa:bb:cc:dd:ee:22") == NULL);
    int deauth_total = g_hapd_rx_count;
    pthread_mutex_unlock(&g_mu);
    assert(deauth_total == 4 || deauth_total == 5);

    /* Verify aa-wireless.diag reflects exact deauth= counter. */
    char diag_buf[512] = {0};
    char expect_kv[32];
    snprintf(expect_kv, sizeof(expect_kv), "deauth=%d", deauth_total);
    for (int i = 0; i < 60; ++i) {
        if (access(diag_path, F_OK) == 0) {
            read_file_str(diag_path, diag_buf, sizeof(diag_buf));
            if (strstr(diag_buf, expect_kv) != NULL) break;
        }
        usleep(20000);
    }
    assert(strstr(diag_buf, expect_kv) != NULL);

    assert(aap_destroy_session(&aap_h) == 0);

    __atomic_store_n(&g_hapd_stop, 1, __ATOMIC_RELEASE);
    pthread_join(hapd_thr, NULL);
    close(g_hapd_fd);
    unlink(hapd_sock);
    close(g_dbus_pipe[0]);
    close(g_dbus_pipe[1]);
    puts("AA_DEAUTH_OK");
    return 0;
}
"""
        )
        exe = self.folder / "aa_deauth_host"
        cmd = [
            "clang",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-DOC_AA_TOUCH_HOST_TEST",
            "-DOC_AA_WIRELESS_HOST_TEST",
            "-fsanitize=address,undefined",
            "-fno-sanitize-recover=all",
            str(ROOT / "cmu/features/aa/touch.c"),
            str(ROOT / "cmu/features/aa/wireless.c"),
            str(harness),
            "-pthread",
            "-o",
            str(exe),
        ]
        if sys.platform == "darwin":
            cmd.append("-fno-omit-frame-pointer")
        subprocess.run(cmd, check=True, capture_output=True, timeout=30)

        res = subprocess.run(
            [str(exe), str(self.folder), str(sock_dir)],
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(res.stdout.strip(), "AA_DEAUTH_OK")

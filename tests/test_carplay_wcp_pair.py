"""Verify Wireless CarPlay pairing preservation & auto-heal (#414) under ASan/UBSan and TSan."""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which("clang"), "Clang required")
class CarPlayWcpPairTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name).resolve()

    def _run_harness(self, sanitizer):
        harness = self.folder / f"wcp_pair_{sanitizer}.c"
        harness.write_text(
            r"""
#include <assert.h>
#include <pthread.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

extern char *SerialID_BufGetWCP(
    char *buf,
    char *serial_id, uint32_t *serial_len,
    char *bt_mac, uint32_t *bt_mac_len,
    char *wf_mac, uint32_t *wf_mac_len,
    char *friendly_name, uint32_t *friendly_name_len,
    uint32_t *connect_mode, uint32_t *last_video,
    uint32_t *last_audio, uint32_t *connected_wcp);
extern int CarPlayCreate(void *handle_out, void *config, void *callbacks);

typedef struct DBusConnection {
    int fd;
    int closed;
} DBusConnection;

typedef struct DBusMessage {
    char dest[64];
    char path[64];
    char iface[64];
    char method[64];
    int in_struct;
    int struct_closed;
    int str_count;
    char strs[4][64];
    int unrefed;
} DBusMessage;

typedef struct {
    void *p[16];
} oc_wp_dbus_error_t;

typedef struct {
    void *p[16];
    uint32_t u[16];
} oc_wp_dbus_iter_t;

static pthread_mutex_t g_mu = PTHREAD_MUTEX_INITIALIZER;
static int g_wireless_on = 1;
static char g_cmdline[128];
static size_t g_cmdline_len = 0;
static int g_create_rc = 0;
static int g_spawn_fail = 0;
static int g_fail_oob_remaining = 0;
static int g_pipe_fds[2] = {-1, -1};

static void *g_registered_cb = NULL;
static int g_orig_cb_calls = 0;
static uint32_t g_orig_last_ev = 0;
static int g_oob_calls = 0;
static char g_oob_last_mac[64];
static char g_oob_last_name[64];
static int g_sleep_total_ms = 0;

typedef struct {
    char serial[64];
    char bt_mac[32];
    char wf_mac[32];
    uint32_t connected_wcp;
} mock_slot_t;

static mock_slot_t g_slots[14];

int mock_wcp_wireless_enabled(void) { return __atomic_load_n(&g_wireless_on, __ATOMIC_ACQUIRE); }

size_t mock_wcp_read_cmdline(char *buf, size_t cap) {
    pthread_mutex_lock(&g_mu);
    size_t n = g_cmdline_len < cap ? g_cmdline_len : cap;
    if (n) memcpy(buf, g_cmdline, n);
    pthread_mutex_unlock(&g_mu);
    return n;
}

int mock_wcp_spawn_fail(void) { return __atomic_load_n(&g_spawn_fail, __ATOMIC_ACQUIRE); }

void mock_wcp_sleep_ms(int ms) {
    __atomic_add_fetch(&g_sleep_total_ms, ms, __ATOMIC_RELAXED);
    usleep(2000);
}

static char g_buf_base[14 * 16];

char *mock_wcp_SerialID_BufGetWCP(
    char *buf,
    char *serial_id, uint32_t *serial_len,
    char *bt_mac, uint32_t *bt_mac_len,
    char *wf_mac, uint32_t *wf_mac_len,
    char *friendly_name, uint32_t *friendly_name_len,
    uint32_t *connect_mode, uint32_t *last_video,
    uint32_t *last_audio, uint32_t *connected_wcp) {
    if (!buf) return NULL;
    ptrdiff_t off = buf - g_buf_base;
    if (off < 0 || (off % 16) != 0 || (off / 16) >= 14) return NULL;
    int idx = (int)(off / 16);
    pthread_mutex_lock(&g_mu);
    mock_slot_t s = g_slots[idx];
    pthread_mutex_unlock(&g_mu);
    if (serial_id && serial_len) {
        strcpy(serial_id, s.serial);
        *serial_len = (uint32_t)strlen(s.serial);
    }
    if (bt_mac && bt_mac_len) {
        strcpy(bt_mac, s.bt_mac);
        *bt_mac_len = (uint32_t)strlen(s.bt_mac);
    }
    if (wf_mac && wf_mac_len) {
        strcpy(wf_mac, s.wf_mac);
        *wf_mac_len = (uint32_t)strlen(s.wf_mac);
    }
    if (friendly_name && friendly_name_len) {
        friendly_name[0] = '\0';
        *friendly_name_len = 0u;
    }
    if (connect_mode) *connect_mode = 1u;
    if (last_video) *last_video = 0u;
    if (last_audio) *last_audio = 0u;
    if (connected_wcp) *connected_wcp = s.connected_wcp;
    return buf + 16;
}

int mock_wcp_CarPlayCreate(void *handle_out, void *config, void *callbacks) {
    (void)handle_out;
    (void)config;
    void **slots = (void **)callbacks;
    g_registered_cb = slots ? slots[1] : NULL;
    return g_create_rc;
}

void dbus_error_init(oc_wp_dbus_error_t *err) { memset(err, 0, sizeof(*err)); }
void dbus_error_free(oc_wp_dbus_error_t *err) { memset(err, 0, sizeof(*err)); }
uint32_t dbus_error_is_set(const oc_wp_dbus_error_t *err) { return err->p[0] != NULL; }

DBusConnection *dbus_connection_open_private(const char *addr, oc_wp_dbus_error_t *err) {
    assert(strcmp(addr, "unix:path=/tmp/dbus_hmi_socket") == 0);
    (void)err;
    DBusConnection *c = (DBusConnection *)calloc(1, sizeof(*c));
    assert(c != NULL);
    c->fd = g_pipe_fds[1];
    return c;
}

uint32_t dbus_connection_get_unix_fd(DBusConnection *conn, int *fd) {
    *fd = conn->fd;
    return 1u;
}

void dbus_connection_close(DBusConnection *conn) { conn->closed = 1; }
void dbus_connection_unref(DBusConnection *conn) {
    assert(conn->closed == 1);
    free(conn);
}

DBusMessage *dbus_message_new_method_call(
    const char *dest, const char *path, const char *iface, const char *method) {
    DBusMessage *m = (DBusMessage *)calloc(1, sizeof(*m));
    assert(m != NULL);
    snprintf(m->dest, sizeof(m->dest), "%s", dest);
    snprintf(m->path, sizeof(m->path), "%s", path);
    snprintf(m->iface, sizeof(m->iface), "%s", iface);
    snprintf(m->method, sizeof(m->method), "%s", method);
    return m;
}

void dbus_message_unref(DBusMessage *msg) { free(msg); }

void dbus_message_iter_init_append(DBusMessage *msg, oc_wp_dbus_iter_t *iter) {
    memset(iter, 0, sizeof(*iter));
    iter->p[0] = msg;
}

uint32_t dbus_message_iter_open_container(
    oc_wp_dbus_iter_t *iter, int type, const char *sig, oc_wp_dbus_iter_t *sub) {
    assert(type == 'r');
    assert(sig == NULL);
    DBusMessage *m = (DBusMessage *)iter->p[0];
    m->in_struct = 1;
    memset(sub, 0, sizeof(*sub));
    sub->p[0] = m;
    return 1u;
}

uint32_t dbus_message_iter_append_basic(
    oc_wp_dbus_iter_t *iter, int type, const void *val) {
    assert(type == 's');
    DBusMessage *m = (DBusMessage *)iter->p[0];
    assert(m->in_struct == 1 && m->str_count < 4);
    const char *s = *(const char *const *)val;
    snprintf(m->strs[m->str_count++], 64, "%s", s ? s : "");
    return 1u;
}

uint32_t dbus_message_iter_close_container(oc_wp_dbus_iter_t *iter, oc_wp_dbus_iter_t *sub) {
    (void)iter;
    DBusMessage *m = (DBusMessage *)sub->p[0];
    m->struct_closed = 1;
    return 1u;
}

DBusMessage *dbus_connection_send_with_reply_and_block(
    DBusConnection *conn, DBusMessage *msg, int timeout_ms, oc_wp_dbus_error_t *err) {
    (void)conn;
    (void)timeout_ms;
    (void)err;
    if (strcmp(msg->method, "Hello") == 0) {
        return dbus_message_new_method_call("r", "/r", "r", "HelloReply");
    }
    assert(strcmp(msg->dest, "com.jci.carplay") == 0);
    assert(strcmp(msg->path, "/com/jci/carplay") == 0);
    assert(strcmp(msg->iface, "com.jci.carplay") == 0);
    assert(strcmp(msg->method, "OutOfBandPairedNotify") == 0);
    assert(msg->struct_closed == 1 && msg->str_count == 2);
    pthread_mutex_lock(&g_mu);
    if (g_fail_oob_remaining > 0) {
        g_fail_oob_remaining--;
        pthread_mutex_unlock(&g_mu);
        return NULL;
    }
    g_oob_calls++;
    snprintf(g_oob_last_mac, sizeof(g_oob_last_mac), "%s", msg->strs[0]);
    snprintf(g_oob_last_name, sizeof(g_oob_last_name), "%s", msg->strs[1]);
    pthread_mutex_unlock(&g_mu);
    return dbus_message_new_method_call("r", "/r", "r", "OobReply");
}

static void orig_notify(void *ctx, uint64_t client_id, uint32_t event_type, const void *info) {
    (void)ctx;
    (void)client_id;
    (void)info;
    pthread_mutex_lock(&g_mu);
    g_orig_cb_calls++;
    g_orig_last_ev = event_type;
    pthread_mutex_unlock(&g_mu);
}

static void run_bufget_scan(uint32_t out_wcp[14]) {
    char *p = g_buf_base;
    for (int i = 0; i < 14; ++i) {
        char ser[64] = {0}, bt[32] = {0}, wf[32] = {0}, fn[64] = {0};
        uint32_t sl = 0, bl = 0, wl = 0, fl = 0, cm = 0, lv = 0, la = 0, cw = 0;
        p = SerialID_BufGetWCP(p, ser, &sl, bt, &bl, wf, &wl, fn, &fl, &cm, &lv, &la, &cw);
        assert(p != NULL);
        out_wcp[i] = cw;
    }
}

static void wait_oob_calls(int target) {
    for (int i = 0; i < 400; ++i) {
        pthread_mutex_lock(&g_mu);
        int cur = g_oob_calls;
        pthread_mutex_unlock(&g_mu);
        if (cur >= target) return;
        usleep(5000);
    }
    assert(0 && "timed out waiting for OutOfBandPairedNotify");
}

typedef void (*notify_fn)(void *, uint64_t, uint32_t, const void *);

static void fill_client_info(uint8_t raw[128], uint32_t mask, uint32_t ctype,
                             const uint8_t bt[6], const char *name) {
    memset(raw, 0, 128);
    memcpy(raw + 0, &mask, 4);
    memcpy(raw + 4, &ctype, 4);
    if (bt) memcpy(raw + 8, bt, 6);
    if (name) snprintf((char *)(raw + 26), 64, "%s", name);
}

int main(void) {
    assert(pipe(g_pipe_fds) == 0);

    /* 1. SerialID_BufGetWCP heals corrupted wf_mac!="" + connected_wcp==0 -> 3,
     *    while leaving USB-only (wf_mac=="") at 0 and already-paired (4) untouched. */
    memset(g_slots, 0, sizeof(g_slots));
    strcpy(g_slots[0].serial, "SER-CORRUPT");
    strcpy(g_slots[0].bt_mac, "11:22:33:44:55:66");
    strcpy(g_slots[0].wf_mac, "AA:BB:CC:DD:EE:01");
    g_slots[0].connected_wcp = 0u;
    strcpy(g_slots[1].serial, "SER-USB-ONLY");
    strcpy(g_slots[1].bt_mac, "22:33:44:55:66:77");
    g_slots[1].connected_wcp = 0u;
    strcpy(g_slots[2].serial, "SER-PAIRED");
    strcpy(g_slots[2].bt_mac, "33:44:55:66:77:88");
    g_slots[2].connected_wcp = 4u;

    uint32_t wcp_vals[14];
    run_bufget_scan(wcp_vals);
    assert(wcp_vals[0] == 3u);
    assert(wcp_vals[1] == 0u);
    assert(wcp_vals[2] == 4u);

    /* 2. CarPlayCreate restores callbacks[1] on error, wraps cleanly on success. */
    void *cbs[4] = {(void *)0x1, (void *)orig_notify, (void *)0x2, (void *)0x3};
    g_create_rc = -1;
    assert(CarPlayCreate(NULL, NULL, cbs) == -1);
    assert(cbs[1] == (void *)orig_notify);

    g_create_rc = 0;
    assert(CarPlayCreate(NULL, NULL, cbs) == 0);
    assert(cbs[1] != (void *)orig_notify && g_registered_cb == cbs[1]);
    notify_fn wrapped = (notify_fn)g_registered_cb;

    /* 3. Pure USB ClientConnected (clientType=1, no wifiMac) does NOT trigger OOB heal. */
    uint8_t info[128];
    const uint8_t bt_usb[6] = {0x22, 0x33, 0x44, 0x55, 0x66, 0x77};
    fill_client_info(info, 0x04u | 0x08u, 1u, bt_usb, "Alex USB iPhone");
    wrapped(NULL, 100ULL, 1u, info);
    usleep(30000);
    assert(g_orig_cb_calls == 1 && g_oob_calls == 0);

    /* 4. Already-paired wireless phone (33:44:55:66:77:88) does NOT spam OOB heal. */
    const uint8_t bt_paired[6] = {0x33, 0x44, 0x55, 0x66, 0x77, 0x88};
    fill_client_info(info, 0x04u | 0x08u | 0x20u, 2u, bt_paired, "Paired iPhone");
    wrapped(NULL, 101ULL, 1u, info);
    usleep(30000);
    assert(g_orig_cb_calls == 2 && g_oob_calls == 0);

    /* 5. USB-first phone upgraded over Wi-Fi via ClientUpdated (eventType=3, clientType=3):
     *    transient first D-Bus failure retries and succeeds with uppercase BT MAC + name. */
    pthread_mutex_lock(&g_mu);
    g_fail_oob_remaining = 1;
    pthread_mutex_unlock(&g_mu);
    fill_client_info(info, 0x04u | 0x08u | 0x20u, 3u, bt_usb, "Alex iPhone 17");
    wrapped(NULL, 100ULL, 3u, info);
    wait_oob_calls(1);
    pthread_mutex_lock(&g_mu);
    assert(strcmp(g_oob_last_mac, "22:33:44:55:66:77") == 0);
    assert(strcmp(g_oob_last_name, "Alex iPhone 17") == 0);
    pthread_mutex_unlock(&g_mu);

    /* 6. Repeat SessionActiveNotify (eventType=4) for already-healed phone is deduped. */
    wrapped(NULL, 100ULL, 4u, info);
    usleep(30000);
    assert(g_oob_calls == 1);

    /* 7. RemoveDevice (device vanishes from 14-slot BufGetWCP scan) prunes healed cache,
     *    so re-pairing the same phone later in the same boot heals cleanly again. */
    memset(&g_slots[1], 0, sizeof(g_slots[1]));
    run_bufget_scan(wcp_vals);
    wrapped(NULL, 102ULL, 1u, info);
    wait_oob_calls(2);

    /* 8. Zero BT MAC and DeviceDisconnected (eventType=2) are ignored cleanly. */
    const uint8_t bt_zero[6] = {0, 0, 0, 0, 0, 0};
    fill_client_info(info, 0x04u | 0x08u | 0x20u, 2u, bt_zero, "ZeroMac");
    wrapped(NULL, 103ULL, 1u, info);
    fill_client_info(info, 0x04u | 0x08u | 0x20u, 2u, bt_usb, "Disc");
    wrapped(NULL, 104ULL, 2u, info);
    usleep(30000);
    assert(g_oob_calls == 2);

    /* 9. Spawn failure resets queue cleanly without permanently wedging worker. */
    const uint8_t bt_new[6] = {0xde, 0xad, 0xbe, 0xef, 0x00, 0x01};
    fill_client_info(info, 0x04u | 0x08u | 0x20u, 2u, bt_new, "Guest WiFi");
    __atomic_store_n(&g_spawn_fail, 1, __ATOMIC_RELEASE);
    wrapped(NULL, 105ULL, 1u, info);
    __atomic_store_n(&g_spawn_fail, 0, __ATOMIC_RELEASE);
    wrapped(NULL, 105ULL, 3u, info);
    wait_oob_calls(3);
    pthread_mutex_lock(&g_mu);
    assert(strcmp(g_oob_last_mac, "DE:AD:BE:EF:00:01") == 0);
    pthread_mutex_unlock(&g_mu);

    close(g_pipe_fds[0]);
    close(g_pipe_fds[1]);
    puts("WCP_PAIR_OK");
    return 0;
}
"""
        )
        san_flags = (
            ["-O1", "-g", "-fsanitize=address,undefined", "-fno-sanitize-recover=all"]
            if sanitizer == "asan"
            else ["-O1", "-g", "-fsanitize=thread"]
        )
        if sanitizer == "asan" and sys.platform == "darwin":
            san_flags.append("-fno-omit-frame-pointer")
        prog = self.folder / f"wcp_pair_{sanitizer}"
        subprocess.run(
            [
                "clang",
                "-Wall",
                "-Wextra",
                "-Werror",
                *san_flags,
                "-DOC_CARPLAY_WCP_PAIR_HOST_TEST",
                str(ROOT / "cmu/features/carplay/wcp-pair.c"),
                str(harness),
                "-lpthread",
                "-o",
                str(prog),
            ],
            check=True,
        )
        res = subprocess.run([str(prog)], capture_output=True, text=True, timeout=20)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("WCP_PAIR_OK", res.stdout)

    def test_host_asan_ubsan(self):
        self._run_harness("asan")

    def test_host_tsan(self):
        self._run_harness("tsan")


if __name__ == "__main__":
    unittest.main()

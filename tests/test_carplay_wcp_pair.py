"""ARMv7 ELF hygiene and ASan/UBSan/TSan host tests for Wireless CarPlay OOB pairing auto-heal (#414)."""

import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "cmu/features/carplay/wcp-pair.c"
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


HARNESS_C = r"""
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
extern int CarPlayCreate(void **out, const void *config, const void *callbacks);
extern void oc_wcp_test_reset(void);
extern int oc_wcp_test_worker_active(void);
extern uint32_t oc_wcp_test_paired_count(void);
extern uint32_t oc_wcp_test_healed_count(void);

typedef void (*client_notify_fn)(void *ctx, uint64_t client_id,
                                 uint32_t event_type, const void *info);

typedef struct DBusConnection {
    int fd;
    int closed;
} DBusConnection;

typedef struct DBusMessage {
    char dest[64];
    char path[64];
    char iface[64];
    char method[64];
    int is_reply;
    int32_t reply_code;
    int bad_reply_type;
    int struct_opened;
    int struct_closed;
    int struct_abandoned;
    int str_count;
    char strs[2][128];
} DBusMessage;

typedef struct {
    void *p[16];
} oc_wp_dbus_error_t;

typedef struct {
    void *p[16];
    uint32_t u[16];
} oc_wp_dbus_iter_t;

typedef struct {
    const char *serial;
    const char *bt;
    const char *wf;
    uint32_t connected_wcp;
    int force_null;
} mock_slot_t;

static pthread_mutex_t g_mu = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t g_cv = PTHREAD_COND_INITIALIZER;

static int g_pipe_fds[2];
static int g_flag_on = 1;
static char g_cmdline[128];
static size_t g_cmdline_len = 0;
static int g_spawn_fail = 0;
static int g_spawn_fail_checked = 0;
static int g_create_rc = 0;
static int g_create_calls = 0;
static client_notify_fn g_captured_cb = NULL;
static int g_orig_cb_calls = 0;
static uint64_t g_orig_cb_last_id = 0;
static uint32_t g_orig_cb_last_ev = 0;

static int g_dbus_open_fail = 0;
static int g_dbus_hello_fail = 0;
static int g_dbus_append_fail_at = 0; /* 1 = first string, 2 = second string */
static int g_dbus_abandon_calls = 0;
static int g_dbus_oob_fail_left = 0;
static int g_dbus_oob_nonzero_left = 0;
static int g_dbus_oob_bad_reply_left = 0;
static int g_oob_calls = 0;
static int g_sleep_hold = 0;
static int g_sleep_entered = 0;
static char g_last_bus[64];
static char g_last_mac[64];
static char g_last_name[128];

static int g_live_conns = 0;
static int g_live_msgs = 0;

static mock_slot_t g_slots[14];
static uint32_t g_slot_cursor = 0;

int mock_wcp_flag_enabled(void) {
    pthread_mutex_lock(&g_mu);
    int v = g_flag_on;
    pthread_mutex_unlock(&g_mu);
    return v;
}

size_t mock_wcp_read_cmdline(char *buf, size_t cap) {
    pthread_mutex_lock(&g_mu);
    size_t n = g_cmdline_len < cap ? g_cmdline_len : cap;
    if (n > 0) memcpy(buf, g_cmdline, n);
    pthread_mutex_unlock(&g_mu);
    return n;
}

void mock_wcp_sleep_ms(int ms) {
    (void)ms;
    pthread_mutex_lock(&g_mu);
    if (g_sleep_hold) {
        g_sleep_entered = 1;
        pthread_cond_broadcast(&g_cv);
        while (g_sleep_hold) {
            pthread_cond_wait(&g_cv, &g_mu);
        }
    }
    pthread_mutex_unlock(&g_mu);
}

int mock_wcp_spawn_fail(void) {
    pthread_mutex_lock(&g_mu);
    g_spawn_fail_checked++;
    int v = g_spawn_fail;
    pthread_mutex_unlock(&g_mu);
    return v;
}

void dbus_error_init(oc_wp_dbus_error_t *err) { memset(err, 0, sizeof(*err)); }
void dbus_error_free(oc_wp_dbus_error_t *err) { memset(err, 0, sizeof(*err)); }
uint32_t dbus_error_is_set(const oc_wp_dbus_error_t *err) { return err->p[0] != NULL; }

DBusConnection *dbus_connection_open_private(const char *addr, oc_wp_dbus_error_t *err) {
    pthread_mutex_lock(&g_mu);
    snprintf(g_last_bus, sizeof(g_last_bus), "%s", addr ? addr : "");
    int fail = g_dbus_open_fail;
    if (!fail) g_live_conns++;
    pthread_mutex_unlock(&g_mu);
    if (fail) {
        if (err) err->p[0] = (void *)1;
        return NULL;
    }
    DBusConnection *c = (DBusConnection *)calloc(1, sizeof(*c));
    c->fd = g_pipe_fds[1];
    return c;
}

uint32_t dbus_connection_get_is_connected(DBusConnection *conn) { return conn && !conn->closed; }
void dbus_connection_close(DBusConnection *conn) { if (conn) conn->closed = 1; }
void dbus_connection_unref(DBusConnection *conn) {
    if (conn) {
        pthread_mutex_lock(&g_mu);
        g_live_conns--;
        pthread_mutex_unlock(&g_mu);
        free(conn);
    }
}
uint32_t dbus_connection_has_messages_to_send(DBusConnection *conn) { (void)conn; return 0u; }
uint32_t dbus_connection_read_write(DBusConnection *conn, int timeout_ms) {
    (void)conn; (void)timeout_ms; return 1u;
}
uint32_t dbus_connection_get_unix_fd(DBusConnection *conn, int *fd) {
    if (!conn || !fd) return 0u;
    *fd = conn->fd;
    return 1u;
}

DBusMessage *dbus_message_new_method_call(
    const char *dest, const char *path, const char *iface, const char *method) {
    DBusMessage *m = (DBusMessage *)calloc(1, sizeof(*m));
    snprintf(m->dest, sizeof(m->dest), "%s", dest ? dest : "");
    snprintf(m->path, sizeof(m->path), "%s", path ? path : "");
    snprintf(m->iface, sizeof(m->iface), "%s", iface ? iface : "");
    snprintf(m->method, sizeof(m->method), "%s", method ? method : "");
    pthread_mutex_lock(&g_mu);
    g_live_msgs++;
    pthread_mutex_unlock(&g_mu);
    return m;
}

void dbus_message_unref(DBusMessage *msg) {
    if (msg) {
        pthread_mutex_lock(&g_mu);
        g_live_msgs--;
        pthread_mutex_unlock(&g_mu);
        free(msg);
    }
}

uint32_t dbus_message_iter_init(DBusMessage *msg, oc_wp_dbus_iter_t *iter) {
    memset(iter, 0, sizeof(*iter));
    if (!msg || !msg->is_reply) return 0u;
    iter->p[0] = msg;
    iter->u[0] = 0u; /* 0 = outer struct, 1 = inner int32 */
    return 1u;
}

int dbus_message_iter_get_arg_type(oc_wp_dbus_iter_t *iter) {
    DBusMessage *m = (DBusMessage *)iter->p[0];
    if (!m) return 0;
    if (iter->u[0] == 0u) return m->bad_reply_type ? (int)'s' : (int)'r';
    return (int)'i';
}

void dbus_message_iter_recurse(oc_wp_dbus_iter_t *iter, oc_wp_dbus_iter_t *sub) {
    memset(sub, 0, sizeof(*sub));
    sub->p[0] = iter->p[0];
    sub->u[0] = 1u;
}

void dbus_message_iter_get_basic(oc_wp_dbus_iter_t *iter, void *val) {
    DBusMessage *m = (DBusMessage *)iter->p[0];
    if (m && val) *(int32_t *)val = m->reply_code;
}

void dbus_message_iter_init_append(DBusMessage *msg, oc_wp_dbus_iter_t *iter) {
    memset(iter, 0, sizeof(*iter));
    iter->p[0] = msg;
}

uint32_t dbus_message_iter_open_container(
    oc_wp_dbus_iter_t *iter, int type, const char *sig, oc_wp_dbus_iter_t *sub) {
    (void)sig;
    DBusMessage *m = (DBusMessage *)iter->p[0];
    if (!m || type != (int)'r') return 0u;
    m->struct_opened = 1;
    memset(sub, 0, sizeof(*sub));
    sub->p[0] = m;
    return 1u;
}

uint32_t dbus_message_iter_append_basic(
    oc_wp_dbus_iter_t *iter, int type, const void *val) {
    DBusMessage *m = (DBusMessage *)iter->p[0];
    if (!m || type != (int)'s' || !val || m->str_count >= 2) return 0u;
    pthread_mutex_lock(&g_mu);
    int fail_at = g_dbus_append_fail_at;
    pthread_mutex_unlock(&g_mu);
    if (fail_at == m->str_count + 1) return 0u;
    const char *s = *(const char *const *)val;
    /* Mirror libdbus strict UTF-8 validity check. */
    const uint8_t *u = (const uint8_t *)s;
    for (size_t i = 0; u[i] != 0u;) {
        if (u[i] < 0x80u) {
            i += 1u;
        } else if (u[i] >= 0xc2u && u[i] <= 0xdfu) {
            assert((u[i + 1u] & 0xc0u) == 0x80u);
            i += 2u;
        } else if (u[i] >= 0xe0u && u[i] <= 0xefu) {
            assert((u[i + 1u] & 0xc0u) == 0x80u && (u[i + 2u] & 0xc0u) == 0x80u);
            assert(!(u[i] == 0xe0u && u[i + 1u] < 0xa0u));
            assert(!(u[i] == 0xedu && u[i + 1u] >= 0xa0u));
            i += 3u;
        } else if (u[i] >= 0xf0u && u[i] <= 0xf4u) {
            assert((u[i + 1u] & 0xc0u) == 0x80u && (u[i + 2u] & 0xc0u) == 0x80u &&
                   (u[i + 3u] & 0xc0u) == 0x80u);
            assert(!(u[i] == 0xf0u && u[i + 1u] < 0x90u));
            assert(!(u[i] == 0xf4u && u[i + 1u] > 0x8fu));
            i += 4u;
        } else {
            assert(0 && "invalid UTF-8 passed to DBUS_TYPE_STRING");
        }
    }
    snprintf(m->strs[m->str_count++], 128, "%s", s ? s : "");
    return 1u;
}

uint32_t dbus_message_iter_close_container(oc_wp_dbus_iter_t *iter, oc_wp_dbus_iter_t *sub) {
    (void)sub;
    DBusMessage *m = (DBusMessage *)iter->p[0];
    if (!m || !m->struct_opened) return 0u;
    m->struct_closed = 1;
    return 1u;
}

void dbus_message_iter_abandon_container(oc_wp_dbus_iter_t *iter, oc_wp_dbus_iter_t *sub) {
    (void)sub;
    DBusMessage *m = (DBusMessage *)iter->p[0];
    if (m) m->struct_abandoned = 1;
    pthread_mutex_lock(&g_mu);
    g_dbus_abandon_calls++;
    pthread_mutex_unlock(&g_mu);
}

DBusMessage *dbus_connection_send_with_reply_and_block(
    DBusConnection *conn, DBusMessage *msg, int timeout_ms, oc_wp_dbus_error_t *err) {
    (void)conn; (void)timeout_ms;
    if (strcmp(msg->method, "Hello") == 0) {
        pthread_mutex_lock(&g_mu);
        int hfail = g_dbus_hello_fail;
        pthread_mutex_unlock(&g_mu);
        if (hfail) {
            if (err) err->p[0] = (void *)1;
            return NULL;
        }
        DBusMessage *rep = dbus_message_new_method_call("", "", "", "HelloReply");
        rep->is_reply = 1;
        return rep;
    }
    assert(strcmp(msg->dest, "com.jci.carplay") == 0);
    assert(strcmp(msg->path, "/com/jci/carplay") == 0);
    assert(strcmp(msg->iface, "com.jci.carplay") == 0);
    assert(strcmp(msg->method, "OutOfBandPairedNotify") == 0);
    assert(msg->struct_opened == 1 && msg->struct_closed == 1 && msg->str_count == 2);

    pthread_mutex_lock(&g_mu);
    g_oob_calls++;
    snprintf(g_last_mac, sizeof(g_last_mac), "%s", msg->strs[0]);
    snprintf(g_last_name, sizeof(g_last_name), "%s", msg->strs[1]);
    int fail = 0;
    int nonzero = 0;
    int bad_type = 0;
    if (g_dbus_oob_fail_left > 0) {
        g_dbus_oob_fail_left--;
        fail = 1;
    } else if (g_dbus_oob_nonzero_left > 0) {
        g_dbus_oob_nonzero_left--;
        nonzero = 1;
    } else if (g_dbus_oob_bad_reply_left > 0) {
        g_dbus_oob_bad_reply_left--;
        bad_type = 1;
    }
    pthread_cond_broadcast(&g_cv);
    pthread_mutex_unlock(&g_mu);

    if (fail) {
        if (err) err->p[0] = (void *)1;
        return NULL;
    }
    DBusMessage *rep = dbus_message_new_method_call("", "", "", "OobReply");
    rep->is_reply = 1;
    rep->reply_code = nonzero ? 1 : 0;
    rep->bad_reply_type = bad_type;
    return rep;
}

char *mock_SerialID_BufGetWCP(
    char *buf,
    char *serial_id, uint32_t *serial_len,
    char *bt_mac, uint32_t *bt_mac_len,
    char *wf_mac, uint32_t *wf_mac_len,
    char *friendly_name, uint32_t *friendly_name_len,
    uint32_t *connect_mode, uint32_t *last_video,
    uint32_t *last_audio, uint32_t *connected_wcp) {
    (void)friendly_name; (void)friendly_name_len;
    (void)connect_mode; (void)last_video; (void)last_audio;
    if (!buf) return NULL;
    pthread_mutex_lock(&g_mu);
    uint32_t idx = g_slot_cursor % 14u;
    g_slot_cursor++;
    mock_slot_t s = g_slots[idx];
    pthread_mutex_unlock(&g_mu);
    if (s.force_null) {
        /* Deliberately leave caller out-params uninitialized / untouched. */
        return NULL;
    }
    if (serial_id && serial_len) {
        if (s.serial) {
            size_t n = strlen(s.serial);
            memcpy(serial_id, s.serial, n + 1);
            *serial_len = (uint32_t)n;
        } else {
            serial_id[0] = '\0';
            *serial_len = 0u;
        }
    }
    if (bt_mac && bt_mac_len) {
        if (s.bt) {
            size_t n = strlen(s.bt);
            memcpy(bt_mac, s.bt, n + 1);
            *bt_mac_len = (uint32_t)n;
        } else {
            bt_mac[0] = '\0';
            *bt_mac_len = 0u;
        }
    }
    if (wf_mac && wf_mac_len) {
        if (s.wf) {
            size_t n = strlen(s.wf);
            memcpy(wf_mac, s.wf, n + 1);
            *wf_mac_len = (uint32_t)n;
        } else {
            wf_mac[0] = '\0';
            *wf_mac_len = 0u;
        }
    }
    if (connected_wcp) *connected_wcp = s.connected_wcp;
    return buf + 1;
}

int mock_CarPlayCreate(void **out, const void *config, const void *callbacks) {
    (void)config;
    pthread_mutex_lock(&g_mu);
    g_create_calls++;
    int rc = g_create_rc;
    if (callbacks) {
        const void *const *slots = (const void *const *)callbacks;
        g_captured_cb = (client_notify_fn)(uintptr_t)slots[1];
    } else {
        g_captured_cb = NULL;
    }
    pthread_mutex_unlock(&g_mu);
    if (rc == 0 && out) *out = (void *)0x1234;
    return rc;
}

static void orig_client_notify(void *ctx, uint64_t client_id,
                               uint32_t event_type, const void *info) {
    (void)ctx;
    (void)info;
    pthread_mutex_lock(&g_mu);
    g_orig_cb_calls++;
    g_orig_cb_last_id = client_id;
    g_orig_cb_last_ev = event_type;
    pthread_mutex_unlock(&g_mu);
}

static void put_le32(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)(v & 0xffu);
    p[1] = (uint8_t)((v >> 8) & 0xffu);
    p[2] = (uint8_t)((v >> 16) & 0xffu);
    p[3] = (uint8_t)((v >> 24) & 0xffu);
}

static void fill_client_info(uint8_t buf[352], uint32_t mask, uint32_t ctype,
                             const uint8_t bt[6], const uint8_t wf[6],
                             const char *name) {
    memset(buf, 0, 352);
    put_le32(buf + 0, mask);
    put_le32(buf + 4, ctype);
    if (bt) memcpy(buf + 8, bt, 6);
    if (wf) memcpy(buf + 20, wf, 6);
    if (name) {
        size_t n = strlen(name);
        if (n > 255u) n = 255u;
        memcpy(buf + 26, name, n);
    }
}

static void wait_worker_idle(void) {
    for (int i = 0; i < 4000; ++i) {
        if (!oc_wcp_test_worker_active()) return;
        usleep(1000);
    }
    assert(0 && "timed out waiting for wp_heal_worker to finish");
}

static int get_oob_calls(void) {
    pthread_mutex_lock(&g_mu);
    int n = g_oob_calls;
    pthread_mutex_unlock(&g_mu);
    return n;
}

static int get_orig_cb_calls(void) {
    pthread_mutex_lock(&g_mu);
    int n = g_orig_cb_calls;
    pthread_mutex_unlock(&g_mu);
    return n;
}

static void run_14_slot_scan(char buf[32], uint32_t out_cw[14]) {
    pthread_mutex_lock(&g_mu);
    g_slot_cursor = 0;
    pthread_mutex_unlock(&g_mu);
    char *cur = buf;
    for (int i = 0; i < 14; ++i) {
        char ser[64], bt[32], wf[32], fn[64];
        uint32_t sl = 0, bl = 0, wl = 0, fl = 0, cm = 0, lv = 0, la = 0, cw = 0;
        cur = SerialID_BufGetWCP(cur, ser, &sl, bt, &bl, wf, &wl, fn, &fl, &cm, &lv, &la, &cw);
        assert(cur != NULL);
        if (out_cw) out_cw[i] = cw;
    }
}

typedef struct {
    const char *bt;
    const char *wf;
    int iters;
} scan_thr_arg_t;

static void *concurrent_scan_thread(void *arg) {
    scan_thr_arg_t *a = (scan_thr_arg_t *)arg;
    char local_buf[32];
    for (int iter = 0; iter < a->iters; ++iter) {
        char *cur = local_buf;
        for (int i = 0; i < 14; ++i) {
            char ser[64], bt[32], wf[32], fn[64];
            uint32_t sl = 0, bl = 0, wl = 0, fl = 0, cm = 0, lv = 0, la = 0, cw = 0;
            cur = SerialID_BufGetWCP(cur, ser, &sl, bt, &bl, wf, &wl, fn, &fl, &cm, &lv, &la, &cw);
            assert(cur != NULL);
        }
    }
    (void)a->bt; (void)a->wf;
    return NULL;
}

typedef struct {
    client_notify_fn wrapped;
    int tid;
} notify_thr_arg_t;

static void *concurrent_notify_thread(void *arg) {
    notify_thr_arg_t *a = (notify_thr_arg_t *)arg;
    uint8_t info[352];
    uint8_t bt[6] = {0xaa, 0xbb, 0xcc, 0xdd, 0x00, (uint8_t)(0x10 + a->tid)};
    uint8_t wf[6] = {0xaa, 0xbb, 0xcc, 0xdd, 0x01, (uint8_t)(0x10 + a->tid)};
    fill_client_info(info, 0x2cu, 2u, bt, wf, "Stress Phone");
    for (int i = 0; i < 20; ++i) {
        a->wrapped((void *)0x9, (uint64_t)(100 + a->tid), (i & 1) ? 3u : 1u, info);
    }
    return NULL;
}

int main(void) {
    assert(pipe(g_pipe_fds) == 0);

    /* 0. Disabled fail-open (wireless.on absent and no '-a wcp' in cmdline). */
    oc_wcp_test_reset();
    g_flag_on = 0;
    memcpy(g_cmdline, "sm_svclauncher\0-a\0other\0wcp\0", 28);
    g_cmdline_len = 28;
    memset(g_slots, 0, sizeof(g_slots));
    g_slots[0].serial = "SER-0";
    g_slots[0].bt = "AA:BB:CC:DD:EE:01";
    g_slots[0].wf = "AA:BB:CC:DD:EE:02";
    g_slots[0].connected_wcp = 0u;
    char scan_buf[32];
    uint32_t out_cw[14];
    run_14_slot_scan(scan_buf, out_cw);
    assert(out_cw[0] == 0u); /* Must NOT mutate when disabled */
    assert(oc_wcp_test_paired_count() == 0u);

    const void *const_cbs_ro[14] = {NULL, (const void *)(uintptr_t)orig_client_notify};
    void *cp_h = NULL;
    assert(CarPlayCreate(&cp_h, NULL, const_cbs_ro) == 0);
    assert(g_captured_cb == orig_client_notify);

    /* 0b. Factory '-a wcp' cmdline activates even when wireless.on == 0. */
    oc_wcp_test_reset();
    g_flag_on = 0;
    memcpy(g_cmdline, "sm_svclauncher\0-a\0wcp\0", 22);
    g_cmdline_len = 22;
    run_14_slot_scan(scan_buf, out_cw);
    assert(out_cw[0] == 3u); /* Promoted in memory */
    /* Persisted table must NOT contain slot 0 because disk connectedWCP was 0! */
    assert(oc_wcp_test_paired_count() == 0u);

    /* 1. SerialID_BufGetWCP null/error safety (must not dereference uninit out-params)
     *    and strict validation (serial + non-zero/non-broadcast bt + wf). */
    oc_wcp_test_reset();
    g_flag_on = 1;
    g_cmdline_len = 0;
    {
        /* Pass NULL out-params and force NULL return — must never crash or corrupt. */
        assert(SerialID_BufGetWCP(NULL, NULL, NULL, NULL, NULL, NULL, NULL,
                                  NULL, NULL, NULL, NULL, NULL, NULL) == NULL);
        memset(g_slots, 0, sizeof(g_slots));
        g_slots[0].force_null = 1;
        g_slot_cursor = 0;
        char u_ser[8], u_bt[8], u_wf[8];
        uint32_t u_sl, u_bl, u_wl, u_cw;
        /* Deliberately uninitialized u_sl/u_bl/u_wl/u_cw: P0 #2 guarantees not read when next==NULL. */
        assert(SerialID_BufGetWCP(scan_buf, u_ser, &u_sl, u_bt, &u_bl, u_wf, &u_wl,
                                  NULL, NULL, NULL, NULL, NULL, &u_cw) == NULL);
    }

    memset(g_slots, 0, sizeof(g_slots));
    /* Slot 0: missing serial -> must NOT promote. */
    g_slots[0] = (mock_slot_t){NULL, "11:22:33:44:55:01", "11:22:33:44:55:02", 0u, 0};
    /* Slot 1: all-zero wf_mac -> must NOT promote. */
    g_slots[1] = (mock_slot_t){"SER1", "11:22:33:44:55:11", "00:00:00:00:00:00", 0u, 0};
    /* Slot 2: broadcast bt_mac -> must NOT promote. */
    g_slots[2] = (mock_slot_t){"SER2", "FF:FF:FF:FF:FF:FF", "11:22:33:44:55:22", 0u, 0};
    /* Slot 3: valid bt+wf+serial with disk connectedWCP==0 -> promote 0->3 in memory,
     *         but do NOT mark as persisted-paired so disk heal still fires! */
    g_slots[3] = (mock_slot_t){"SER3", "aa:bb:cc:dd:ee:01", "aa:bb:cc:dd:ee:02", 0u, 0};
    /* Slot 4: already persisted paired (connectedWCP==4) -> stays 4 & enters g_wp_paired. */
    g_slots[4] = (mock_slot_t){"SER4", "11:22:33:44:55:66", "11:22:33:44:55:67", 4u, 0};
    /* Slot 5: wired-only (no wf_mac) -> stays 0. */
    g_slots[5] = (mock_slot_t){"SER5", "22:33:44:55:66:77", NULL, 0u, 0};
    run_14_slot_scan(scan_buf, out_cw);
    assert(out_cw[0] == 0u);
    assert(out_cw[1] == 0u);
    assert(out_cw[2] == 0u);
    assert(out_cw[3] == 3u);
    assert(out_cw[4] == 4u);
    assert(out_cw[5] == 0u);
    assert(oc_wcp_test_paired_count() == 1u); /* Only slot 4 was persisted-paired */

    /* 2. CarPlayCreate: NULL callbacks, NULL slot[1], const callbacks non-mutation,
     *    rollback on failure, and idempotent re-wrap. */
    assert(CarPlayCreate(&cp_h, NULL, NULL) == 0);
    assert(g_captured_cb == NULL);
    void *null_slot1[14] = {0};
    assert(CarPlayCreate(&cp_h, NULL, null_slot1) == 0);
    assert(g_captured_cb == NULL);

    /* First install orig_client_notify cleanly without mutating const_cbs_ro. */
    assert(CarPlayCreate(&cp_h, NULL, const_cbs_ro) == 0);
    assert(const_cbs_ro[1] == (const void *)(uintptr_t)orig_client_notify);
    client_notify_fn wrapped = g_captured_cb;
    assert(wrapped != NULL && wrapped != orig_client_notify);

    /* Failing CarPlayCreate with a different callback must restore g_wp_orig_notify. */
    void *other_cbs[14] = {NULL, (void *)0xdeadbeef};
    g_create_rc = -6700;
    assert(CarPlayCreate(&cp_h, NULL, other_cbs) == -6700);
    assert(other_cbs[1] == (void *)0xdeadbeef);
    g_create_rc = 0;

    /* Idempotent re-wrap if caller passes already-wrapped pointer. */
    void *already_wrapped[14] = {NULL, (void *)(uintptr_t)wrapped};
    assert(CarPlayCreate(&cp_h, NULL, already_wrapped) == 0);
    assert(g_captured_cb == wrapped);

    /* 3. Already persisted-paired phone (11:22:33:44:55:66) -> forwards to orig, 0 OOB calls. */
    uint8_t info[352];
    uint8_t bt_paired[6] = {0x11, 0x22, 0x33, 0x44, 0x55, 0x66};
    uint8_t wf_paired[6] = {0x11, 0x22, 0x33, 0x44, 0x55, 0x67};
    fill_client_info(info, 0x2cu, 2u, bt_paired, wf_paired, "Paired Phone");
    wrapped((void *)0x1, 0x1122334455667788ULL, 1u, info);
    wait_worker_idle();
    assert(get_orig_cb_calls() == 1);
    assert(g_orig_cb_last_id == 0x1122334455667788ULL && g_orig_cb_last_ev == 1u);
    assert(get_oob_calls() == 0);

    /* 4. Wired-only phone (client_type=1, no wifi_mac or zero wifi_mac) -> 0 OOB calls. */
    uint8_t bt_wired[6] = {0x33, 0x44, 0x55, 0x66, 0x77, 0x88};
    uint8_t wf_zero[6] = {0, 0, 0, 0, 0, 0};
    fill_client_info(info, 0x2cu, 1u, bt_wired, wf_zero, "Wired Phone");
    wrapped((void *)0x2, 2ULL, 1u, info);
    wait_worker_idle();
    assert(get_oob_calls() == 0);

    /* 4b. Broadcast BT MAC or all-zero BT MAC -> rejected cleanly, 0 OOB calls. */
    uint8_t bt_bcast[6] = {0xff, 0xff, 0xff, 0xff, 0xff, 0xff};
    fill_client_info(info, 0x2cu, 2u, bt_bcast, wf_paired, "Bad MAC");
    wrapped((void *)0x2, 3ULL, 1u, info);
    wait_worker_idle();
    assert(get_oob_calls() == 0);

    /* 5. In-memory promoted phone (AA:BB:CC:DD:EE:01, disk connectedWCP==0) MUST STILL heal
     *    persistently over /tmp/dbus_service_socket AND sanitize multi-byte UTF-8 boundary! */
    uint8_t bt_mem_only[6] = {0xaa, 0xbb, 0xcc, 0xdd, 0xee, 0x01};
    uint8_t wf_mem_only[6] = {0xaa, 0xbb, 0xcc, 0xdd, 0xee, 0x02};
    /* 61 ASCII 'A's + 3-byte U+2019 right single quotation mark (\xe2\x80\x99) = 64 bytes ->
     * must truncate cleanly to 61 bytes (before the 3-byte codepoint), NOT mid-codepoint! */
    char long_utf8[80];
    memset(long_utf8, 'A', 61);
    long_utf8[61] = (char)0xe2;
    long_utf8[62] = (char)0x80;
    long_utf8[63] = (char)0x99;
    long_utf8[64] = '\0';
    fill_client_info(info, 0x2cu, 3u, bt_mem_only, wf_mem_only, long_utf8);
    wrapped((void *)0x3, 4ULL, 3u, info); /* WClientUpdated */
    wait_worker_idle();
    assert(get_oob_calls() == 1);
    assert(strcmp(g_last_bus, "unix:path=/tmp/dbus_service_socket") == 0);
    assert(strcmp(g_last_mac, "AA:BB:CC:DD:EE:01") == 0);
    assert(strlen(g_last_name) == 61u);

    /* 5b. Invalid UTF-8 byte stops copy safely; missing friendly_name mask sends "". */
    uint8_t bt_utf8[6] = {0xaa, 0xbb, 0xcc, 0xdd, 0xee, 0x03};
    char bad_utf8[16] = {'O', 'K', (char)0xe2, (char)0x80, (char)0x99, (char)0xff, 'X', '\0'};
    fill_client_info(info, 0x2cu, 2u, bt_utf8, wf_mem_only, bad_utf8);
    wrapped((void *)0x3, 5ULL, 1u, info);
    wait_worker_idle();
    assert(get_oob_calls() == 2);
    assert(strcmp(g_last_mac, "AA:BB:CC:DD:EE:03") == 0);
    assert(strlen(g_last_name) == 5u); /* "OK" + valid 3-byte U+2019, stopped before 0xff */

    uint8_t bt_noname[6] = {0xaa, 0xbb, 0xcc, 0xdd, 0xee, 0x04};
    fill_client_info(info, 0x28u, 2u, bt_noname, wf_mem_only, "ShouldIgnore");
    wrapped((void *)0x3, 6ULL, 4u, info); /* WSessionActiveNotify without FRIENDLY_NAME bit */
    wait_worker_idle();
    assert(get_oob_calls() == 3);
    assert(strcmp(g_last_mac, "AA:BB:CC:DD:EE:04") == 0);
    assert(strcmp(g_last_name, "") == 0);

    /* 6. In-flight burst dedup + empty-name backfill + RemoveDevice mid-flight skips stale writeback. */
    uint8_t bt_burst[6] = {0xde, 0xad, 0xbe, 0xef, 0x00, 0x01};
    uint8_t bt_q2[6] = {0xde, 0xad, 0xbe, 0xef, 0x00, 0x02};
    pthread_mutex_lock(&g_mu);
    g_sleep_hold = 1;
    g_sleep_entered = 0;
    pthread_mutex_unlock(&g_mu);

    fill_client_info(info, 0x2cu, 2u, bt_burst, wf_mem_only, "BurstPhone");
    wrapped((void *)0x4, 7ULL, 1u, info);
    pthread_mutex_lock(&g_mu);
    while (!g_sleep_entered) pthread_cond_wait(&g_cv, &g_mu);
    pthread_mutex_unlock(&g_mu);

    /* Duplicate event for same in-flight MAC must be deduped (zero duplicate D-Bus calls!). */
    wrapped((void *)0x4, 7ULL, 3u, info);
    wrapped((void *)0x4, 7ULL, 4u, info);

    /* Queue second device with empty name first, then backfill real name while still queued! */
    fill_client_info(info, 0x28u, 2u, bt_q2, wf_mem_only, "");
    wrapped((void *)0x4, 8ULL, 1u, info);
    fill_client_info(info, 0x2cu, 2u, bt_q2, wf_mem_only, "Backfilled iPhone");
    wrapped((void *)0x4, 8ULL, 3u, info);

    pthread_mutex_lock(&g_mu);
    g_sleep_hold = 0;
    pthread_cond_broadcast(&g_cv);
    pthread_mutex_unlock(&g_mu);
    wait_worker_idle();
    assert(get_oob_calls() == 5); /* Exactly 1 for bt_burst + 1 for bt_q2 */
    assert(strcmp(g_last_mac, "DE:AD:BE:EF:00:02") == 0);
    assert(strcmp(g_last_name, "Backfilled iPhone") == 0);

    /* Mid-flight 14-slot reload (RemoveDevice) prevents stale cache writeback. */
    uint8_t bt_rm[6] = {0xde, 0xad, 0xbe, 0xef, 0x00, 0x03};
    pthread_mutex_lock(&g_mu);
    g_sleep_hold = 1;
    g_sleep_entered = 0;
    pthread_mutex_unlock(&g_mu);
    fill_client_info(info, 0x2cu, 2u, bt_rm, wf_mem_only, "RemovedMidFlight");
    wrapped((void *)0x4, 9ULL, 1u, info);
    pthread_mutex_lock(&g_mu);
    while (!g_sleep_entered) pthread_cond_wait(&g_cv, &g_mu);
    pthread_mutex_unlock(&g_mu);

    /* Reload empty settings mid-flight -> bumps g_wp_table_gen. */
    memset(g_slots, 0, sizeof(g_slots));
    run_14_slot_scan(scan_buf, NULL);
    pthread_mutex_lock(&g_mu);
    g_sleep_hold = 0;
    pthread_cond_broadcast(&g_cv);
    pthread_mutex_unlock(&g_mu);
    wait_worker_idle();
    assert(get_oob_calls() == 6);
    assert(oc_wcp_test_healed_count() == 0u); /* Must NOT have cached stale MAC */
    assert(oc_wcp_test_paired_count() == 0u);

    /* Re-connecting bt_rm after re-pairing MUST heal again. */
    wrapped((void *)0x4, 10ULL, 1u, info);
    wait_worker_idle();
    assert(get_oob_calls() == 7);
    assert(oc_wcp_test_healed_count() == 1u);

    /* 7. Transient D-Bus error + non-zero reply code + bad reply type trigger retries;
     *    3-retry exhaustion does NOT cache healed. */
    uint8_t bt_retry[6] = {0xca, 0xfe, 0xba, 0xbe, 0x00, 0x01};
    pthread_mutex_lock(&g_mu);
    g_dbus_oob_fail_left = 1;
    g_dbus_oob_nonzero_left = 1;
    pthread_mutex_unlock(&g_mu);
    fill_client_info(info, 0x2cu, 2u, bt_retry, wf_mem_only, "RetryPhone");
    wrapped((void *)0x5, 11ULL, 1u, info);
    wait_worker_idle();
    assert(get_oob_calls() == 10); /* 1 fail + 1 nonzero + 1 ok = 3 attempts */

    uint8_t bt_exhaust[6] = {0xca, 0xfe, 0xba, 0xbe, 0x00, 0x02};
    pthread_mutex_lock(&g_mu);
    g_dbus_oob_bad_reply_left = 3;
    pthread_mutex_unlock(&g_mu);
    fill_client_info(info, 0x2cu, 2u, bt_exhaust, wf_mem_only, "ExhaustPhone");
    wrapped((void *)0x5, 12ULL, 1u, info);
    wait_worker_idle();
    assert(get_oob_calls() == 13); /* 3 failed attempts, NOT cached */
    wrapped((void *)0x5, 12ULL, 1u, info);
    wait_worker_idle();
    assert(get_oob_calls() == 14); /* Succeeded on next connect */

    /* 8. D-Bus open failure, Hello failure, and append_basic failure (calls abandon_container). */
    uint8_t bt_err[6] = {0xca, 0xfe, 0xba, 0xbe, 0x00, 0x03};
    fill_client_info(info, 0x2cu, 2u, bt_err, wf_mem_only, "ErrPhone");
    pthread_mutex_lock(&g_mu);
    g_dbus_open_fail = 1;
    pthread_mutex_unlock(&g_mu);
    wrapped((void *)0x5, 13ULL, 1u, info);
    wait_worker_idle();
    assert(get_oob_calls() == 14);

    pthread_mutex_lock(&g_mu);
    g_dbus_open_fail = 0;
    g_dbus_hello_fail = 1;
    pthread_mutex_unlock(&g_mu);
    wrapped((void *)0x5, 13ULL, 1u, info);
    wait_worker_idle();
    assert(get_oob_calls() == 14);

    pthread_mutex_lock(&g_mu);
    g_dbus_hello_fail = 0;
    g_dbus_append_fail_at = 2; /* Fail on friendlyName after mac succeeded */
    g_dbus_abandon_calls = 0;
    pthread_mutex_unlock(&g_mu);
    wrapped((void *)0x5, 13ULL, 1u, info);
    wait_worker_idle();
    assert(get_oob_calls() == 14);
    pthread_mutex_lock(&g_mu);
    assert(g_dbus_abandon_calls == 3); /* 3 attempts each abandoned container cleanly */
    g_dbus_append_fail_at = 0;
    pthread_mutex_unlock(&g_mu);

    /* 9. Queue full (>4 distinct MACs while worker blocked) drops overflow cleanly. */
    pthread_mutex_lock(&g_mu);
    g_sleep_hold = 1;
    g_sleep_entered = 0;
    pthread_mutex_unlock(&g_mu);
    for (int i = 0; i < 6; ++i) {
        uint8_t bt_q[6] = {0x99, 0x88, 0x77, 0x66, 0x55, (uint8_t)(0x10 + i)};
        fill_client_info(info, 0x2cu, 2u, bt_q, wf_mem_only, "QPhone");
        wrapped((void *)0x6, (uint64_t)(20 + i), 1u, info);
        if (i == 0) {
            pthread_mutex_lock(&g_mu);
            while (!g_sleep_entered) pthread_cond_wait(&g_cv, &g_mu);
            pthread_mutex_unlock(&g_mu);
        }
    }
    pthread_mutex_lock(&g_mu);
    g_sleep_hold = 0;
    pthread_cond_broadcast(&g_cv);
    pthread_mutex_unlock(&g_mu);
    wait_worker_idle();
    assert(get_oob_calls() == 19); /* 1 inflight + 4 queued = 5 (6th dropped cleanly) */

    /* 10. >14-device list eviction works cleanly without OOB writes. */
    for (int i = 0; i < 16; ++i) {
        uint8_t bt_ev[6] = {0x77, 0x66, 0x55, 0x44, 0x33, (uint8_t)(0x10 + i)};
        fill_client_info(info, 0x2cu, 2u, bt_ev, wf_mem_only, "EvictPhone");
        wrapped((void *)0x7, (uint64_t)(40 + i), 1u, info);
        wait_worker_idle();
    }
    assert(oc_wcp_test_healed_count() == 14u);
    assert(oc_wcp_test_paired_count() == 14u);

    /* 11. Spawn failure cleans up g_wp_worker_active so subsequent heals still work. */
    uint8_t bt_sf[6] = {0xbe, 0xef, 0x00, 0x00, 0x00, 0x01};
    fill_client_info(info, 0x2cu, 2u, bt_sf, wf_mem_only, "SpawnFail");
    pthread_mutex_lock(&g_mu);
    g_spawn_fail = 1;
    g_spawn_fail_checked = 0;
    pthread_mutex_unlock(&g_mu);
    int before_sf = get_oob_calls();
    wrapped((void *)0x8, 99ULL, 1u, info);
    wait_worker_idle();
    pthread_mutex_lock(&g_mu);
    assert(g_spawn_fail_checked == 1);
    g_spawn_fail = 0;
    pthread_mutex_unlock(&g_mu);
    assert(get_oob_calls() == before_sf);
    wrapped((void *)0x8, 99ULL, 1u, info);
    wait_worker_idle();
    assert(get_oob_calls() == before_sf + 1);

    /* 12. Real multithreaded concurrency stress: 2 concurrent SerialID_BufGetWCP threads
     *     + 4 concurrent oc_wcp_client_notify threads under ASan/UBSan & TSan. */
    memset(g_slots, 0, sizeof(g_slots));
    g_slots[0] = (mock_slot_t){"S0", "AA:00:00:00:00:01", "AA:00:00:00:00:02", 4u, 0};
    pthread_t sthr[2], nthr[4];
    scan_thr_arg_t sargs[2] = {{"", "", 15}, {"", "", 15}};
    notify_thr_arg_t nargs[4];
    for (int t = 0; t < 2; ++t) {
        assert(pthread_create(&sthr[t], NULL, concurrent_scan_thread, &sargs[t]) == 0);
    }
    for (int t = 0; t < 4; ++t) {
        nargs[t].wrapped = wrapped;
        nargs[t].tid = t;
        assert(pthread_create(&nthr[t], NULL, concurrent_notify_thread, &nargs[t]) == 0);
    }
    for (int t = 0; t < 2; ++t) assert(pthread_join(sthr[t], NULL) == 0);
    for (int t = 0; t < 4; ++t) assert(pthread_join(nthr[t], NULL) == 0);
    wait_worker_idle();

    /* Verify zero leaked mock D-Bus connections or messages before exit (LSan clean). */
    pthread_mutex_lock(&g_mu);
    assert(g_live_conns == 0 && g_live_msgs == 0);
    pthread_mutex_unlock(&g_mu);

    close(g_pipe_fds[0]);
    close(g_pipe_fds[1]);
    puts("WCP_PAIR_HOST_OK");
    return 0;
}
"""


class CarPlayWcpPairTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name).resolve()

    @unittest.skipUnless(READELF and LLD, "LLVM tools required")
    def test_armv7_object_elf_hygiene(self):
        out_dir = self.folder / "build"
        subprocess.run(
            ["make", "release", f"OUT={out_dir}"],
            cwd=ROOT,
            check=True,
            capture_output=True,
            timeout=60,
        )
        obj = out_dir / "carplay-wcp-pair.o"
        self.assertTrue(obj.is_file())
        secs = subprocess.check_output([READELF, "-S", "-r", "--syms", str(obj)], text=True)
        self.assertNotIn(".init_array", secs)
        self.assertNotIn(".fini_array", secs)
        self.assertNotIn("R_ARM_RELATIVE", secs)
        self.assertNotIn("R_ARM_TLS_", secs)
        exports = set(re.findall(r"FUNC\s+GLOBAL\s+DEFAULT\s+\d+\s+(\S+)", secs))
        self.assertEqual(exports, {"CarPlayCreate", "SerialID_BufGetWCP"})

    def _run_host(self, sanitizer_flags):
        harness = self.folder / "harness.c"
        harness.write_text(HARNESS_C)
        exe = self.folder / ("wcp_pair_" + sanitizer_flags.replace(",", "_"))
        cmd = [
            "clang",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-DOC_CARPLAY_WCP_PAIR_HOST_TEST",
            f"-fsanitize={sanitizer_flags}",
            "-fno-sanitize-recover=all",
            str(SRC),
            str(harness),
            "-pthread",
            "-o",
            str(exe),
        ]
        if sys.platform == "darwin":
            cmd.append("-fno-omit-frame-pointer")
        subprocess.run(cmd, check=True, capture_output=True, timeout=30)
        res = subprocess.run([str(exe)], capture_output=True, text=True, timeout=30)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(res.stdout.strip(), "WCP_PAIR_HOST_OK")

    @unittest.skipUnless(shutil.which("clang"), "clang required")
    def test_wcp_pair_host_asan_ubsan(self):
        self._run_host("address,undefined")

    @unittest.skipUnless(shutil.which("clang"), "clang required")
    def test_wcp_pair_host_tsan(self):
        self._run_host("thread")


if __name__ == "__main__":
    unittest.main()

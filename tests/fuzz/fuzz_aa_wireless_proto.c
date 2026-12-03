/* SPDX-License-Identifier: AGPL-3.0-or-later */
/*
 * libFuzzer harness for cmu/features/aa/wireless.c protocol, RFCOMM framing,
 * BDS binary payload, CDRP, protobuf encoder, and config/XML parsers:
 *   - bds_parse_event(), valid_pty_path(), channel_to_freq_mhz()
 *   - cdrp_parse_set_device_settings(), cdrp_parse_connected_device()
 *   - pump_pty_rx(), handle_rfcomm_frame(), waa_encode_frame(),
 *     waa_build_start_req(), waa_build_version_resp(), waa_build_info_resp(),
 *     pb_put_varint(), pb_put_uint32(), pb_put_string()
 *   - handle_bds_event(), sync_a2dp_policy(), expire_timers(),
 *     format_wireless_diag(), format_aa_transport()
 */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>

#include "../../cmu/features/aa/aa-internal.h"

/* In-memory PTY / poll mocks so pump_pty_rx + write_pty_all run with zero syscalls. */
static const uint8_t *g_pty_rx;
static size_t g_pty_rx_len;
static size_t g_pty_rx_pos;
static uint8_t g_pty_chunk_mask;
static unsigned g_pty_io_tick;
static int g_pty_fail_write;
static uint32_t g_fuzz_now_ms;
static int g_fuzz_ap_ready;
static int g_fuzz_carplay_active;
static int g_fuzz_bca_rc = 1;

static ssize_t fuzz_pty_read(int fd, void *buf, size_t count) {
    (void)fd;
    if (!buf || count == 0u) return 0;
    ++g_pty_io_tick;
    if ((g_pty_chunk_mask & 0x80u) && (g_pty_io_tick % 11u) == 0u) {
        errno = EINTR;
        return -1;
    }
    if (g_pty_rx_pos >= g_pty_rx_len) {
        if (g_pty_chunk_mask & 0x40u) {
            errno = EAGAIN;
            return -1;
        }
        return 0;
    }
    size_t rem = g_pty_rx_len - g_pty_rx_pos;
    size_t take = rem < count ? rem : count;
    size_t chunk = (size_t)(g_pty_chunk_mask & 0x3fu);
    if (chunk > 0u && take > chunk) take = chunk;
    memcpy(buf, g_pty_rx + g_pty_rx_pos, take);
    g_pty_rx_pos += take;
    return (ssize_t)take;
}

static ssize_t fuzz_pty_write(int fd, const void *buf, size_t count) {
    (void)fd;
    if (!buf || count == 0u) return 0;
    ++g_pty_io_tick;
    if (g_pty_fail_write) {
        errno = EPIPE;
        return -1;
    }
    if ((g_pty_chunk_mask & 0x80u) && (g_pty_io_tick % 9u) == 0u) {
        errno = EAGAIN;
        return -1;
    }
    /* Return partial write on some iterations to stress write_pty_all loop. */
    if ((g_pty_chunk_mask & 0x20u) && count > 3u) return 3;
    return (ssize_t)count;
}

static int fuzz_pty_close(int fd) {
    (void)fd;
    return 0;
}

static int fuzz_pty_poll(struct pollfd *fds, nfds_t nfds, int timeout) {
    (void)fds;
    (void)nfds;
    (void)timeout;
    return 0;
}

/* Provide freestanding helpers normally supplied by aa/touch.c. */
void oc_aa_zero(void *dst, size_t n) { memset(dst, 0, n); }
void oc_aa_copy(void *dst, const void *src, size_t n) {
    uint8_t *d = (uint8_t *)dst;
    const uint8_t *s = (const uint8_t *)src;
    for (size_t i = 0u; i < n; ++i) d[i] = s[i];
}
size_t oc_aa_strlen(const char *s) { return strlen(s); }
int oc_aa_streq(const char *a, const char *b) {
    if (!a || !b) return 0;
    return strcmp(a, b) == 0;
}
void oc_aa_strlcpy(char *dst, const char *src, size_t cap) {
    if (!dst || cap == 0u) return;
    size_t i = 0u;
    if (src) {
        while (i + 1u < cap && src[i] != '\0') {
            dst[i] = src[i];
            ++i;
        }
    }
    dst[i] = '\0';
}
size_t oc_aa_diag_str(char *dst, size_t cap, size_t pos, const char *s) {
    while (*s && pos + 1u < cap) dst[pos++] = *s++;
    if (pos < cap) dst[pos] = '\0';
    return pos;
}
size_t oc_aa_diag_u32(char *dst, size_t cap, size_t pos, uint32_t v) {
    static const uint32_t p10[10] = {
        1000000000u, 100000000u, 10000000u, 1000000u, 100000u,
        10000u, 1000u, 100u, 10u, 1u
    };
    int started = 0;
    for (unsigned i = 0u; i < 10u; ++i) {
        unsigned d = 0u;
        while (v >= p10[i]) {
            v -= p10[i];
            ++d;
        }
        if (d || started || i == 9u) {
            started = 1;
            if (pos + 1u < cap) dst[pos++] = (char)('0' + d);
        }
    }
    if (pos < cap) dst[pos] = '\0';
    return pos;
}
size_t oc_aa_diag_kv(char *dst, size_t cap, size_t pos, const char *k, uint32_t v) {
    if (pos > 0u) pos = oc_aa_diag_str(dst, cap, pos, " ");
    pos = oc_aa_diag_str(dst, cap, pos, k);
    pos = oc_aa_diag_str(dst, cap, pos, "=");
    return oc_aa_diag_u32(dst, cap, pos, v);
}
int oc_aa_write_atomic_file(const char *tmp_path, const char *dst_path,
                            const char *buf, size_t len) {
    (void)tmp_path;
    (void)dst_path;
    (void)buf;
    (void)len;
    return 1;
}

#define read fuzz_pty_read
#define write fuzz_pty_write
#define close fuzz_pty_close
#define poll fuzz_pty_poll

#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wunused-function"
#include "../../cmu/features/aa/wireless.c"
#pragma clang diagnostic pop

#undef poll
#undef close
#undef write
#undef read

static oc_ap_creds_t g_fuzz_ap_creds;

/* Host test mocks required by OC_AA_WIRELESS_HOST_TEST. */
int mock_aa_wireless_enabled(void) { return 1; }
int mock_aa_warning_enabled(void) { return 0; }
int mock_aa_send_agree(void) { return 1; }
int mock_aap_start_session(void *handle, void *start_info) {
    (void)handle;
    (void)start_info;
    return 0;
}
int mock_aap_update_info(void *handle, const oc_aap_update_info_t *info) {
    (void)handle;
    (void)info;
    return 0;
}
int mock_dm_register_process(void **out_handle, uint32_t cap, void *cb_struct, void *ctx) {
    (void)cap;
    (void)cb_struct;
    (void)ctx;
    if (out_handle) *out_handle = (void *)(uintptr_t)0x3000u;
    return OC_DEVMGR_OK;
}
int mock_dm_get_device_settings(void *dm_handle, void *dev_handle, uint32_t *settings) {
    (void)dm_handle;
    (void)dev_handle;
    (void)settings;
    return OC_DEVMGR_OK;
}
void *mock_jcidbus_signal_create(const char *path, const char *iface, const char *name) {
    (void)path;
    (void)iface;
    (void)name;
    return NULL;
}
int mock_jcidbus_add_boolean_param(void *container, int val) {
    (void)container;
    (void)val;
    return 0;
}
int mock_jcidbus_signal_send(void *conn, void *sig) {
    (void)conn;
    (void)sig;
    return 0;
}
void mock_jcidbus_signal_free(void *sig) { (void)sig; }
int mock_nms_get_ap_creds(oc_ap_creds_t *out) {
    if (!g_fuzz_ap_ready || !out) return 0;
    *out = g_fuzz_ap_creds;
    return 1;
}
int mock_nms_start_ap(void) { return 0; }
int mock_nms_should_prewarm_ap(void) { return 0; }
int mock_bds_send_connect(const uint8_t payload[44]) {
    (void)payload;
    return 1;
}
int mock_bds_send_disconnect(const uint8_t payload[44]) {
    (void)payload;
    return 1;
}
int mock_bds_send_connect_filter(const uint8_t payload[184]) {
    (void)payload;
    return 1;
}
int mock_bca_set_add_lock(void *conn, int lock) {
    (void)conn;
    (void)lock;
    return g_fuzz_bca_rc;
}
int mock_carplay_is_active(void) { return g_fuzz_carplay_active; }
int mock_open_pty(const char *path) {
    assert(path != NULL && valid_pty_path(path));
    return 42;
}
void *mock_dbus_open(int subscribe, int *fd_out) {
    (void)subscribe;
    if (fd_out) *fd_out = -1;
    return NULL;
}
int mock_dbus_add_match(void *conn, const char *rule, int timeout_ms) {
    (void)conn;
    (void)rule;
    (void)timeout_ms;
    return 1;
}
int mock_dbus_is_connected(void *conn) {
    (void)conn;
    return 1;
}
void mock_dbus_close(void *conn) { (void)conn; }
int mock_dbus_pop_bds_event(void *conn, oc_bds_event_t *out) {
    (void)conn;
    (void)out;
    return 0;
}
uint32_t mock_now_ms(void) { return g_fuzz_now_ms; }

static uint16_t r_u16(const uint8_t *p) {
    return (uint16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8));
}

static uint32_t r_u32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static void reset_wireless_globals(void) {
    ensure_wsync();
    pthread_mutex_lock(&g_wlock);
    g_aap_handle = (void *)(uintptr_t)0x55aa0001u;
    g_orig_status_cb = NULL;
    g_dm_handle = NULL;
    g_dm_ctx = NULL;
    g_dm_enabled_cb = NULL;
    g_dm_disabled_cb = NULL;
    g_wired_active = 0;
    g_wired_count = 0u;
    g_tcp_connected = 0;
    g_wifi_active = 0;
    g_wifi_pending_start = 0;
    g_wifi_eligible = 0;
    g_wifi_bt_ready = 0;
    g_wifi_gen = 0u;
    g_bt_add_held = 0;
    g_bt_add_unlock_pending = 0;
    g_pending_ev = OC_WEV_NONE;
    g_last_bt_mac[0] = '\0';
    g_wake_pipe[0] = -1;
    g_wake_pipe[1] = -1;
    g_wstop_pipe[0] = -1;
    g_wstop_pipe[1] = -1;
    pthread_mutex_unlock(&g_wlock);
    oc_test_wireless_reset_diag();
}

static void fuzz_bds_payload_mode(const uint8_t *data, size_t size) {
    /* Exact-size buffer with no trailing slack for ASan OOB detection. */
    uint8_t *exact = (uint8_t *)malloc(size);
    if (size > 0u) {
        if (!exact) abort();
        memcpy(exact, data, size);
    }

    oc_bds_event_t ev;
    uint32_t exp = (size >= 4u) ? r_u32(exact) : OC_BDS_SIG_CONNECTED;
    if (bds_parse_event(exp, size > 0u ? exact : NULL, size, &ev)) {
        assert(ev.msg_type == exp);
        assert(ev.bd_addr_str[17] == '\0');
        assert(ev.pty_path[23] == '\0');
        (void)valid_pty_path(ev.pty_path);
    }
    (void)bds_parse_event(OC_BDS_SIG_CONNECTED, size > 0u ? exact : NULL, size, &ev);
    (void)bds_parse_event(OC_BDS_SIG_DISCONNECTED, size > 0u ? exact : NULL, size, &ev);

    /* Fuzz valid_pty_path directly on NUL-terminated copy. */
    char *s = (char *)malloc(size + 1u);
    if (!s) abort();
    if (size > 0u) memcpy(s, data, size);
    s[size] = '\0';
    (void)valid_pty_path(s);
    (void)cdrp_parse_connected_device(size > 0u ? (uint32_t)(data[0] % 5u) : 0u, s, &ev);
    (void)cdrp_parse_set_device_settings(size > 0u ? (uint32_t)(data[0] % 8u) : 0u, &ev);
    free(s);
    free(exact);
}

static void fuzz_rfcomm_stream_mode(const uint8_t *data, size_t size) {
    oc_sup_state_t st;
    memset(&st, 0, sizeof(st));
    st.pty_fd = 42;
    st.ap.ready = (size > 0u && (data[0] & 1u)) ? 1 : 0;
    st.ap.freq_mhz = 5180u;
    oc_aa_strlcpy(st.ap.ssid, "MazdaAP", sizeof(st.ap.ssid));
    oc_aa_strlcpy(st.ap.passphrase, "Passphrase1234", sizeof(st.ap.passphrase));
    oc_aa_strlcpy(st.ap.bssid, "AA:BB:CC:DD:EE:FF", sizeof(st.ap.bssid));

    g_pty_chunk_mask = (size > 1u) ? data[1] : 0u;
    g_pty_fail_write = (size > 0u && (data[0] & 2u)) ? 1 : 0;
    g_pty_io_tick = 0u;
    g_pty_rx = (size > 2u) ? (data + 2u) : data;
    g_pty_rx_len = (size > 2u) ? (size - 2u) : 0u;
    g_pty_rx_pos = 0u;

    /* Pump until PTY closes or all fuzzed RFCOMM bytes are consumed. */
    unsigned guard = 0u;
    while (st.pty_fd >= 0 && g_pty_rx_pos < g_pty_rx_len && guard < 128u) {
        ++guard;
        pump_pty_rx(&st, 99);
    }
    if (st.pty_fd >= 0) {
        pump_pty_rx(&st, 99);
        close_pty(&st);
    }
}

static void fuzz_proto_encoders_mode(const uint8_t *data, size_t size) {
    /* Split fuzz bytes into ssid / passphrase / bssid and test protobuf + BDS builders. */
    oc_ap_creds_t ap;
    memset(&ap, 0, sizeof(ap));
    ap.ready = 1;

    size_t s1 = size / 3u;
    size_t s2 = size / 3u;
    size_t s3 = size - s1 - s2;
    if (s1 >= sizeof(ap.ssid)) s1 = sizeof(ap.ssid) - 1u;
    if (s2 >= sizeof(ap.passphrase)) s2 = sizeof(ap.passphrase) - 1u;
    if (s3 >= sizeof(ap.bssid)) s3 = sizeof(ap.bssid) - 1u;
    if (s1 > 0u) memcpy(ap.ssid, data, s1);
    if (s2 > 0u) memcpy(ap.passphrase, data + (size / 3u), s2);
    if (s3 > 0u) memcpy(ap.bssid, data + (size / 3u) * 2u, s3);

    uint8_t frame[600];
    size_t cap = (size > 0u) ? ((size_t)data[0] * 3u) : sizeof(frame);
    if (cap > sizeof(frame)) cap = sizeof(frame);

    size_t n1 = waa_build_start_req(frame, cap);
    assert(n1 <= cap);
    size_t n2 = waa_build_version_resp(frame, cap);
    assert(n2 <= cap);
    size_t n3 = waa_build_info_resp(frame, cap, &ap);
    assert(n3 <= cap);
    size_t n4 = waa_encode_frame(frame, cap, size >= 2u ? r_u16(data) : 0u, data, size);
    assert(n4 <= cap);

    if (size >= 6u) {
        uint8_t req44[44];
        uint8_t req184[184];
        bds_build_connect_req(req44, data, ap.bssid, r_u32(data + 2u));
        bds_build_disconnect_req(req44, r_u32(data + 2u), (uint32_t)data[0]);
        bds_build_a2dp_filter_req(req184, data, data[1] & 1);
        uint32_t freq = channel_to_freq_mhz(r_u32(data + 2u));
        assert(freq >= 2412u && freq <= 5825u);
    }

    oc_wdiag_snap_t snap;
    memset(&snap, 0, sizeof(snap));
    if (size > 0u) {
        size_t cp = size < sizeof(snap) ? size : sizeof(snap);
        memcpy(&snap, data, cp);
    }
    char dbuf[512];
    size_t dpos = format_wireless_diag(dbuf, &snap, size >= 4u ? r_u32(data) : 0u);
    assert(dpos < sizeof(dbuf));
    assert(dbuf[dpos] == '\0');

    char tbuf[96];
    size_t tpos = format_aa_transport(tbuf, size > 0u ? (data[0] & 1u) : 0u,
                                      size > 1u ? (data[1] % 4u) : 0u,
                                      size >= 6u ? r_u32(data + 2u) : 0u);
    assert(tpos < sizeof(tbuf));
    assert(tbuf[tpos] == '\0');
}

static void fuzz_bds_state_machine_mode(const uint8_t *data, size_t size) {
    reset_wireless_globals();

    oc_sup_state_t st;
    memset(&st, 0, sizeof(st));
    st.pty_fd = -1;

    g_fuzz_now_ms = 1000u;
    g_fuzz_ap_ready = 1;
    memset(&g_fuzz_ap_creds, 0, sizeof(g_fuzz_ap_creds));
    g_fuzz_ap_creds.ready = 1;
    g_fuzz_ap_creds.freq_mhz = 5180u;
    oc_aa_strlcpy(g_fuzz_ap_creds.ssid, "MazdaAP", sizeof(g_fuzz_ap_creds.ssid));
    oc_aa_strlcpy(g_fuzz_ap_creds.passphrase, "SecretPass", sizeof(g_fuzz_ap_creds.passphrase));
    oc_aa_strlcpy(g_fuzz_ap_creds.bssid, "11:22:33:44:55:66", sizeof(g_fuzz_ap_creds.bssid));
    g_fuzz_carplay_active = 0;
    g_fuzz_bca_rc = 1;
    g_pty_fail_write = 0;
    g_pty_chunk_mask = 0u;

    size_t pos = 0u;
    unsigned steps = 0u;
    while (pos < size && steps < 48u) {
        ++steps;
        uint8_t op = data[pos++];
        oc_bds_event_t ev;
        memset(&ev, 0, sizeof(ev));

        switch (op & 7u) {
        case 0u: { /* Parse arbitrary BDS event from payload and dispatch */
            size_t avail = size - pos;
            if (avail < 0x30u) {
                pos = size;
                break;
            }
            size_t take = avail > 0x48u ? 0x48u : avail;
            uint32_t exp = (op & 0x08u) ? OC_BDS_SIG_DISCONNECTED : OC_BDS_SIG_CONNECTED;
            if (bds_parse_event(exp, data + pos, take, &ev)) {
                handle_bds_event(&st, NULL, 99, &ev, 1);
            }
            pos += take;
            break;
        }
        case 1u: { /* Synthesize valid-shape BDS HFP/A2DP/SPP event */
            if (pos + 4u > size) {
                pos = size;
                break;
            }
            ev.msg_type = (op & 0x08u) ? OC_BDS_SIG_DISCONNECTED : OC_BDS_SIG_CONNECTED;
            ev.status = OC_BDS_STATUS_OK;
            ev.device_id = (uint32_t)(data[pos] % 4u) + 1u;
            uint8_t svc = data[pos + 1u] % 3u;
            ev.service_id = (svc == 0u) ? OC_BDS_SVC_HFP :
                            (svc == 1u) ? OC_BDS_SVC_A2DP : OC_BDS_SVC_AA_WIRELESS;
            ev.service_type = (svc == 2u) ? OC_BDS_SVCTYPE_SPP : 0u;
            ev.bd_addr[0] = data[pos + 2u];
            oc_aa_strlcpy(ev.bd_addr_str, "AA:BB:CC:DD:EE:01", sizeof(ev.bd_addr_str));
            oc_aa_strlcpy(ev.pty_path, "/dev/pts/3", sizeof(ev.pty_path));
            g_fuzz_ap_ready = (data[pos + 3u] & 1u) ? 1 : 0;
            g_fuzz_carplay_active = (data[pos + 3u] & 2u) ? 1 : 0;
            pos += 4u;
            handle_bds_event(&st, NULL, 99, &ev, 1);
            break;
        }
        case 2u: { /* CarPlay / CDRP / AA-Ctl control signals */
            uint8_t kind = (pos < size) ? data[pos++] : 0u;
            static const uint32_t kTypes[7] = {
                OC_CARPLAY_SIG_LOCK_ADD, OC_CARPLAY_SIG_UNLOCK_ADD,
                OC_CDRP_REQ_RESET_AA, OC_CARPLAY_SIG_WIRELESS_STATE,
                OC_AA_CTL_DISCONNECT, OC_AA_CTL_CONNECT, OC_CDRP_SIG_CONNECTED_DEVICE
            };
            ev.msg_type = kTypes[kind % 7u];
            ev.status = (uint32_t)((kind >> 3) % 5u);
            ev.device_id = 1u;
            oc_aa_strlcpy(ev.bd_addr_str, "AA:BB:CC:DD:EE:01", sizeof(ev.bd_addr_str));
            oc_aa_strlcpy(ev.serial, "IPHONE-01", sizeof(ev.serial));
            handle_bds_event(&st, NULL, 99, &ev, 1);
            break;
        }
        case 3u: { /* Advance virtual clock and sync A2DP/ADD policy */
            if (pos + 2u <= size) {
                g_fuzz_now_ms += (uint32_t)r_u16(data + pos) * 10u;
                pos += 2u;
            }
            g_fuzz_bca_rc = (op & 0x10u) ? -1 : ((op & 0x20u) ? 0 : 1);
            sync_a2dp_policy(&st, NULL, 99);
            maybe_send_outbound_connect(&st, NULL);
            break;
        }
        case 4u: { /* SessionStatusCb TCP connect/disconnect */
            uint32_t info[2] = {
                (op & 0x08u) ? OC_AAP_STATUS_TCP_CONN : OC_AAP_STATUS_DISCONNECTED, 0u
            };
            oc_session_status_wrap(NULL, info);
            pthread_mutex_lock(&g_wlock);
            g_wifi_active = (op & 0x10u) ? 1 : 0;
            g_wifi_bt_ready = (op & 0x20u) ? 1 : 0;
            g_wired_active = (op & 0x40u) ? 1 : 0;
            pthread_mutex_unlock(&g_wlock);
            break;
        }
        default: { /* BDS filter ack + timer expiration */
            ev.msg_type = OC_BDS_SIG_SET_FILTER;
            handle_bds_event(&st, NULL, 99, &ev, 1);
            expire_timers(&st, g_fuzz_now_ms);
            break;
        }
        }
    }
    close_pty(&st);
    reset_wireless_globals();
}

int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size) {
    if (size == 0u) {
        fuzz_bds_payload_mode(data, 0u);
        fuzz_rfcomm_stream_mode(data, 0u);
        fuzz_proto_encoders_mode(data, 0u);
        fuzz_bds_state_machine_mode(data, 0u);
        return 0;
    }

    if (size > 32768u) size = 32768u;
    uint8_t sel = data[0];
    const uint8_t *payload = data + 1u;
    size_t plen = size - 1u;

    switch (sel & 3u) {
    case 0u:
        fuzz_bds_payload_mode(payload, plen);
        break;
    case 1u:
        fuzz_rfcomm_stream_mode(payload, plen);
        break;
    case 2u:
        fuzz_proto_encoders_mode(payload, plen);
        break;
    default:
        fuzz_bds_state_machine_mode(payload, plen);
        break;
    }
    return 0;
}

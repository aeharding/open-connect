/* SPDX-License-Identifier: AGPL-3.0-or-later */
/*
 * libFuzzer harness for cmu/features/aa/hud.c and cmu/features/hud/vbs-hud.h:
 *   - AA NavigationStatus (0x500), NavigationNextTurn (0x501),
 *     NavigationNextTurnDistance (0x502) event decoder & state machine
 *   - map_aa_turn(), map_aa_distance(), oc_hud_roundabout_icon()
 *   - oc_hud_copy_utf8() RFC 3629 + libdbus UTF-8 validator/truncator
 *   - oc_hud_div_u32(), oc_hud_mod_u32() exact arithmetic
 *   - hdbus_inspect_msg(), hud_emit_frame(), format_hud_diag()
 */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include <assert.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include "../../cmu/features/aa/aa-internal.h"
#include "../../cmu/features/hud/vbs-hud.h"

/* Minimal freestanding helpers normally supplied by aa/touch.c. */
void oc_aa_zero(void *dst, size_t n) {
    memset(dst, 0, n);
}

void oc_aa_copy(void *dst, const void *src, size_t n) {
    uint8_t *d = (uint8_t *)dst;
    const uint8_t *s = (const uint8_t *)src;
    for (size_t i = 0u; i < n; ++i) d[i] = s[i];
}

size_t oc_aa_strlen(const char *s) {
    return strlen(s);
}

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

/* Mock D-Bus structs and hooks required by OC_AA_HUD_HOST_TEST. */
struct DBusConnection {
    int connected;
    int fd;
    int has_outgoing;
};

struct DBusMessage {
    int mtype;
    int arg_type;
    uint8_t u8;
    uint32_t u32;
    int32_t i32;
};

static int fuzz_hud_clock_gettime(clockid_t clk, struct timespec *ts) {
    (void)clk;
    if (ts) {
        ts->tv_sec = 1;
        ts->tv_nsec = 0;
    }
    return 0;
}

#define clock_gettime fuzz_hud_clock_gettime

#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wunused-function"
#include "../../cmu/features/aa/hud.c"
#pragma clang diagnostic pop

#undef clock_gettime

uint32_t dbus_connection_get_is_connected(DBusConnection *conn) {
    return (conn && conn->connected) ? 1u : 0u;
}
uint32_t dbus_connection_has_messages_to_send(DBusConnection *conn) {
    return (conn && conn->has_outgoing) ? 1u : 0u;
}
uint32_t dbus_connection_read_write(DBusConnection *conn, int timeout_ms) {
    (void)timeout_ms;
    if (!conn || !conn->connected) return 0u;
    conn->has_outgoing = 0;
    return 1u;
}
DBusMessage *dbus_connection_pop_message(DBusConnection *conn) {
    (void)conn;
    return NULL;
}
uint32_t dbus_connection_get_unix_fd(DBusConnection *conn, int *fd) {
    if (!conn || !fd) return 0u;
    *fd = conn->fd;
    return 1u;
}
int dbus_message_get_type(DBusMessage *msg) {
    return msg ? msg->mtype : 0;
}
void dbus_message_unref(DBusMessage *msg) {
    (void)msg;
}
uint32_t dbus_message_iter_init(DBusMessage *msg, oc_hdbus_iter_t *iter) {
    memset(iter, 0, sizeof(*iter));
    iter->p[0] = msg;
    return (msg && msg->arg_type != 0) ? 1u : 0u;
}
int dbus_message_iter_get_arg_type(oc_hdbus_iter_t *iter) {
    DBusMessage *m = (DBusMessage *)iter->p[0];
    return m ? m->arg_type : 0;
}
void dbus_message_iter_get_basic(oc_hdbus_iter_t *iter, void *val) {
    DBusMessage *m = (DBusMessage *)iter->p[0];
    if (!m || !val) return;
    if (m->arg_type == OC_HDBUS_TYPE_BYTE) *(uint8_t *)val = m->u8;
    else if (m->arg_type == OC_HDBUS_TYPE_UINT32) *(uint32_t *)val = m->u32;
    else if (m->arg_type == OC_HDBUS_TYPE_INT32) *(int32_t *)val = m->i32;
}

static int g_mock_send1_rc = 1;
static int g_mock_send2_rc = 1;

int mock_hud_enabled(void) { return 1; }

int mock_hud_send_msg1(uint32_t maneuver, uint16_t dist_tenths, uint8_t dist_unit,
                       uint16_t speed_limit, uint8_t speed_unit, uint8_t sync_bit) {
    (void)dist_tenths;
    (void)speed_limit;
    (void)speed_unit;
    assert(maneuver <= 60u);
    assert(dist_unit <= 5u);
    assert(sync_bit <= 7u);
    return g_mock_send1_rc;
}

int mock_hud_send_msg2(const char *street, uint8_t sync_bit) {
    assert(street != NULL);
    assert(sync_bit <= 7u);
    return g_mock_send2_rc;
}

/* Strict RFC 3629 + libdbus-1 UTF-8 postcondition checker for oc_hud_copy_utf8. */
static void assert_valid_hud_street(const char dst[OC_HUD_STREET_CAP]) {
    size_t len = 0u;
    while (len < OC_HUD_STREET_CAP && dst[len] != '\0') ++len;
    assert(len < OC_HUD_STREET_CAP);

    size_t pos = 0u;
    while (pos < len) {
        uint8_t b0 = (uint8_t)dst[pos];
        if (b0 < 0x80u) {
            assert(b0 >= 0x20u && b0 != 0x7fu);
            ++pos;
        } else if (b0 >= 0xC2u && b0 <= 0xDFu) {
            assert(pos + 1u < len);
            uint8_t b1 = (uint8_t)dst[pos + 1u];
            assert((b1 & 0xC0u) == 0x80u);
            pos += 2u;
        } else if (b0 >= 0xE0u && b0 <= 0xEFu) {
            assert(pos + 2u < len);
            uint8_t b1 = (uint8_t)dst[pos + 1u];
            uint8_t b2 = (uint8_t)dst[pos + 2u];
            assert((b1 & 0xC0u) == 0x80u && (b2 & 0xC0u) == 0x80u);
            uint32_t cp = ((uint32_t)(b0 & 0x0Fu) << 12) |
                          ((uint32_t)(b1 & 0x3Fu) << 6) |
                          (uint32_t)(b2 & 0x3Fu);
            assert(cp >= 0x800u);
            assert(!(cp >= 0xD800u && cp <= 0xDFFFu));
            assert(!(cp >= 0xFDD0u && cp <= 0xFDEFu));
            assert((cp & 0xFFFEu) != 0xFFFEu);
            pos += 3u;
        } else if (b0 >= 0xF0u && b0 <= 0xF4u) {
            assert(pos + 3u < len);
            uint8_t b1 = (uint8_t)dst[pos + 1u];
            uint8_t b2 = (uint8_t)dst[pos + 2u];
            uint8_t b3 = (uint8_t)dst[pos + 3u];
            assert((b1 & 0xC0u) == 0x80u && (b2 & 0xC0u) == 0x80u && (b3 & 0xC0u) == 0x80u);
            uint32_t cp = ((uint32_t)(b0 & 0x07u) << 18) |
                          ((uint32_t)(b1 & 0x3Fu) << 12) |
                          ((uint32_t)(b2 & 0x3Fu) << 6) |
                          (uint32_t)(b3 & 0x3Fu);
            assert(cp >= 0x10000u && cp <= 0x10FFFFu);
            assert((cp & 0xFFFEu) != 0xFFFEu);
            pos += 4u;
        } else {
            assert(0 && "invalid UTF-8 lead byte emitted by oc_hud_copy_utf8");
        }
    }
}

static uint32_t r_u32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static void reset_aa_hud_state(void) {
    hud_ensure_sync();
    pthread_mutex_lock(&g_hud_lock);
    g_orig_nav_cb = NULL;
    g_hud_handle = NULL;
    g_hud_wake_pipe[0] = -1;
    g_hud_wake_pipe[1] = -1;
    g_nav_active = 0;
    g_have_turn = 0;
    g_have_dist = 0;
    g_waiting_dist = 0;
    g_wait_dist_until_ms = 0u;
    g_desired_maneuver = OC_HUD_ICON_NONE;
    g_desired_dist_tenths = 0u;
    g_desired_dist_unit = OC_HUD_UNIT_NONE;
    g_desired_street[0] = '\0';
    g_desired_seq = 0u;
    g_hud_ever_sent = 0;
    __atomic_store_n(&g_diag_wrap_cnt, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_sess_cnt, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_ev_status, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_ev_turn, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_ev_dist, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_last_status, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_turn_ev, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_side, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_angle, -1, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_num, -1, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_road_len, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_dist_m, -1, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_dist_e3, -1, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_aa_unit, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_vbs_ok, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_vbs_err, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_vbs_derr, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_vbs_rc, -1, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_vbs_rc_err, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_last_icon, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_last_dist, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_last_unit, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_last_sync, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_test_hud_diag_writes, 0u, __ATOMIC_RELAXED);
    g_mock_send1_rc = 1;
    g_mock_send2_rc = 1;
    pthread_mutex_unlock(&g_hud_lock);
}

static void fuzz_utf8_mode(const uint8_t *data, size_t size) {
    /* Exact-size non-NUL-terminated buffer to catch 1-byte over-reads. */
    char *exact = (char *)malloc(size);
    if (size > 0u) {
        if (!exact) abort();
        memcpy(exact, data, size);
    }
    char dst[OC_HUD_STREET_CAP];
    memset(dst, 0xAA, sizeof(dst));
    oc_hud_copy_utf8(dst, size > 0u ? exact : NULL, (uint32_t)size);
    assert_valid_hud_street(dst);

    if (size > 0u) {
        memset(dst, 0x55, sizeof(dst));
        oc_hud_copy_utf8(dst, exact, 0u);
        assert(dst[0] == '\0');
    }
    free(exact);
}

static void fuzz_mapping_and_math_mode(const uint8_t *data, size_t size) {
    size_t pos = 0u;
    while (pos + 16u <= size) {
        uint32_t a = r_u32(data + pos);
        uint32_t b = r_u32(data + pos + 4u);
        int32_t c = (int32_t)r_u32(data + pos + 8u);
        int32_t d = (int32_t)r_u32(data + pos + 12u);
        pos += 16u;

        uint32_t icon = map_aa_turn(a, b, c, d);
        assert(icon <= 60u);
        uint32_t icon_small = map_aa_turn(a % 20u, b % 5u, c % 400, d % 10);
        assert(icon_small <= 60u);

        uint16_t tenths = 0u;
        uint8_t unit = 0u;
        map_aa_distance(c, d, a, &tenths, &unit);
        assert(unit <= 5u);
        map_aa_distance(c, d, a % 9u, &tenths, &unit);
        assert(unit <= 5u);

        uint32_t rbt = oc_hud_roundabout_icon((int)(a & 1u), c, d);
        assert(rbt >= 37u && rbt <= 60u);

        /* Verify soft unsigned division/modulo against native hardware arithmetic. */
        if (b != 0u) {
            assert(oc_hud_div_u32(a, b) == a / b);
            assert(oc_hud_mod_u32(a, b) == a % b);
        } else {
            assert(oc_hud_div_u32(a, 0u) == 0u);
            assert(oc_hud_mod_u32(a, 0u) == 0u);
        }
    }
}

static void fuzz_nav_event_stream_mode(const uint8_t *data, size_t size) {
    reset_aa_hud_state();

    void *conn = NULL;
    int retry_pending = 0;
    uint32_t retry_at = 0u;
    int has_sent = 0;
    int last_valid = 0;
    uint8_t sync_counter = 0u;
    oc_hud_frame_t last_sent;
    memset(&last_sent, 0, sizeof(last_sent));

    size_t pos = 0u;
    unsigned steps = 0u;
    while (pos < size && steps < 64u) {
        ++steps;
        uint8_t tag = data[pos++];
        oc_aap_nav_data_t ev;
        memset(&ev, 0, sizeof(ev));

        switch (tag & 7u) {
        case 0u: { /* NavigationStatus 0x0500 */
            ev.status.event_type = OC_AAP_NAV_EV_STATUS;
            ev.status.status = (pos < size) ? (uint32_t)(data[pos++] % 4u) : 0u;
            oc_aa_nav_cb(NULL, &ev);
            break;
        }
        case 1u: { /* NavigationNextTurn 0x0501 */
            if (pos + 12u > size) {
                pos = size;
                break;
            }
            ev.turn.event_type = OC_AAP_NAV_EV_TURN;
            ev.turn.turn_event = data[pos] % 22u;
            ev.turn.turn_side = data[pos + 1u] % 5u;
            ev.turn.turn_angle = (int32_t)r_u32(data + pos + 2u);
            ev.turn.turn_number = (int32_t)r_u32(data + pos + 6u);
            uint16_t want_len = (uint16_t)((uint16_t)data[pos + 10u] |
                                           ((uint16_t)(data[pos + 11u] & 1u) << 8));
            pos += 12u;
            size_t avail = size - pos;
            size_t rlen = want_len < avail ? (size_t)want_len : avail;
            char *road = NULL;
            if ((tag & 0x80u) && rlen > 0u) {
                /* Exercise NULL road pointer with non-zero road_len. */
                ev.turn.road = NULL;
                ev.turn.road_len = (uint32_t)rlen;
            } else {
                if (rlen > 0u) {
                    road = (char *)malloc(rlen);
                    if (!road) abort();
                    memcpy(road, data + pos, rlen);
                }
                ev.turn.road = road;
                ev.turn.road_len = (uint32_t)rlen;
            }
            pos += rlen;
            oc_aa_nav_cb(NULL, &ev);
            free(road);
            break;
        }
        case 2u: { /* NavigationNextTurnDistance 0x0502 */
            if (pos + 13u > size) {
                pos = size;
                break;
            }
            ev.dist.event_type = OC_AAP_NAV_EV_DISTANCE;
            ev.dist.distance_meters = (int32_t)r_u32(data + pos);
            ev.dist.time_to_turn_sec = (int32_t)r_u32(data + pos + 4u);
            ev.dist.display_distance_e3 = (int32_t)r_u32(data + pos + 8u);
            ev.dist.display_distance_unit = data[pos + 12u] % 10u;
            pos += 13u;
            oc_aa_nav_cb(NULL, &ev);
            break;
        }
        case 3u: { /* Emit current HUD frame */
            g_mock_send1_rc = (tag & 0x10u) ? 0 : 1;
            g_mock_send2_rc = (tag & 0x20u) ? 0 : 1;
            pthread_mutex_lock(&g_hud_lock);
            int active = g_nav_active;
            int have_turn = g_have_turn;
            uint32_t maneuver = g_desired_maneuver;
            uint16_t dist_t = g_desired_dist_tenths;
            uint8_t dist_u = g_desired_dist_unit;
            char street[OC_HUD_STREET_CAP];
            oc_aa_strlcpy(street, g_desired_street, sizeof(street));
            pthread_mutex_unlock(&g_hud_lock);

            assert_valid_hud_street(street);
            retry_pending = 0;
            hud_emit_frame(&conn, &retry_pending, &retry_at, &has_sent, &last_valid, &last_sent,
                           &sync_counter, (!active || !have_turn) ? OC_HUD_ICON_NONE : maneuver,
                           (!active || !have_turn) ? 0u : dist_t,
                           (!active || !have_turn) ? OC_HUD_UNIT_NONE : dist_u,
                           (!active || !have_turn) ? "" : street,
                           (!active || !have_turn) ? 1 : 0);
            break;
        }
        case 4u: /* Disconnect / stop clear */
            oc_aa_hud_on_disconnect();
            break;
        case 5u: /* NULL event */
            oc_aa_nav_cb(NULL, NULL);
            break;
        default: { /* Arbitrary unknown event_type */
            if (pos + 4u <= size) {
                ev.event_type = r_u32(data + pos);
                pos += 4u;
                if (ev.event_type != OC_AAP_NAV_EV_TURN) {
                    oc_aa_nav_cb(NULL, &ev);
                }
            }
            break;
        }
        }
    }
    reset_aa_hud_state();
}

static void fuzz_dbus_and_diag_mode(const uint8_t *data, size_t size) {
    reset_aa_hud_state();
    size_t pos = 0u;
    while (pos + 8u <= size) {
        DBusMessage msg;
        memset(&msg, 0, sizeof(msg));
        uint8_t mt = data[pos] % 5u;
        msg.mtype = (mt == 0u) ? OC_HDBUS_MSG_ERROR :
                    (mt == 1u) ? OC_HDBUS_MSG_METHOD_RETURN : (int)mt;
        uint8_t at = data[pos + 1u] % 5u;
        msg.arg_type = (at == 0u) ? OC_HDBUS_TYPE_BYTE :
                       (at == 1u) ? OC_HDBUS_TYPE_UINT32 :
                       (at == 2u) ? OC_HDBUS_TYPE_INT32 :
                       (at == 3u) ? OC_HDBUS_TYPE_STRING : 0;
        msg.u8 = data[pos + 2u];
        msg.u32 = r_u32(data + pos + 4u);
        msg.i32 = (int32_t)msg.u32;
        pos += 8u;
        hdbus_inspect_msg(&msg);
    }

    oc_aa_hud_diag_snap_t snap;
    memset(&snap, 0, sizeof(snap));
    if (size > 0u) {
        size_t cp = size < sizeof(snap) ? size : sizeof(snap);
        memcpy(&snap, data, cp);
    }
    char buf[512];
    size_t out_len = format_hud_diag(buf, &snap);
    assert(out_len < sizeof(buf));
    assert(buf[out_len] == '\0');
    reset_aa_hud_state();
}

int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size) {
    if (size == 0u) {
        fuzz_utf8_mode(data, 0u);
        fuzz_mapping_and_math_mode(data, 0u);
        fuzz_nav_event_stream_mode(data, 0u);
        fuzz_dbus_and_diag_mode(data, 0u);
        return 0;
    }

    if (size > 32768u) size = 32768u;
    uint8_t sel = data[0];
    const uint8_t *payload = data + 1u;
    size_t plen = size - 1u;

    switch (sel & 3u) {
    case 0u:
        fuzz_utf8_mode(payload, plen);
        break;
    case 1u:
        fuzz_mapping_and_math_mode(payload, plen);
        break;
    case 2u:
        fuzz_nav_event_stream_mode(payload, plen);
        break;
    default:
        fuzz_dbus_and_diag_mode(payload, plen);
        break;
    }
    return 0;
}

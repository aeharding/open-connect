/* SPDX-License-Identifier: AGPL-3.0-or-later */
/*
 * libFuzzer harness for cmu/features/carplay/hud.c:
 *   - parse_disp_tenths() / map_cp_distance() (ASCII/UTF-8 whitespace, NBSP,
 *     NNBSP, Unicode fractions, ASCII fractions, US/EU thousands & decimal parser)
 *   - map_cp_maneuver() / map_cp_roundabout() (all iAP2 ManeuverType & angles)
 *   - oc_cp_nav_maneuver_cb() & oc_cp_nav_guidance_cb() (812 B ManeuverUpdate &
 *     1600 B GuidanceUpdate decoders, 256-slot tiered LRU cache eviction, delta state)
 *   - oc_cp_disabled_cap_cb(), oc_cp_device_notify_cb(), cp_emit_frame(),
 *     chdbus_inspect_msg(), format_cp_diag()
 */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include <assert.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include "../../cmu/features/hud/vbs-hud.h"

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

#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wunused-function"
#include "../../cmu/features/carplay/hud.c"
#pragma clang diagnostic pop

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
uint32_t dbus_message_iter_init(DBusMessage *msg, oc_chdbus_iter_t *iter) {
    memset(iter, 0, sizeof(*iter));
    iter->p[0] = msg;
    return (msg && msg->arg_type != 0) ? 1u : 0u;
}
int dbus_message_iter_get_arg_type(oc_chdbus_iter_t *iter) {
    DBusMessage *m = (DBusMessage *)iter->p[0];
    return m ? m->arg_type : 0;
}
void dbus_message_iter_get_basic(oc_chdbus_iter_t *iter, void *val) {
    DBusMessage *m = (DBusMessage *)iter->p[0];
    if (!m || !val) return;
    if (m->arg_type == OC_CHDBUS_TYPE_BYTE) *(uint8_t *)val = m->u8;
    else if (m->arg_type == OC_CHDBUS_TYPE_UINT32) *(uint32_t *)val = m->u32;
    else if (m->arg_type == OC_CHDBUS_TYPE_INT32) *(int32_t *)val = m->i32;
}

static int g_cp_send1_rc = 1;
static int g_cp_send2_rc = 1;

int mock_cp_hud_enabled(void) { return 1; }
int mock_devmgr_register_process(void **proc_h_out, uint32_t svc_type, const void *svc_cbs,
                                 void *user_ctx) {
    (void)svc_type;
    (void)svc_cbs;
    (void)user_ctx;
    if (proc_h_out) *proc_h_out = (void *)(uintptr_t)0x1000u;
    return OC_DEVMGR_OK;
}
int mock_devmgr_register_mirroring(void *proc_h, void *cbs, void *user_ctx) {
    (void)proc_h;
    (void)cbs;
    (void)user_ctx;
    return OC_DEVMGR_OK;
}
int mock_devmgr_open_device(void *proc_h, void *dev_h) {
    (void)proc_h;
    (void)dev_h;
    return OC_DEVMGR_OK;
}
int mock_devmgr_session_status(void *proc_h, void *dev_h, const void *status) {
    (void)proc_h;
    (void)dev_h;
    (void)status;
    return OC_DEVMGR_OK;
}
int mock_devmgr_close_device(void *proc_h, void *dev_h) {
    (void)proc_h;
    (void)dev_h;
    return OC_DEVMGR_OK;
}
int mock_devmgr_deregister_process(void *proc_h, uint32_t type) {
    (void)proc_h;
    (void)type;
    return OC_DEVMGR_OK;
}
int mock_devmgr_start_navi(void *proc_h, void *dev_h, uint32_t comp_id) {
    (void)proc_h;
    (void)dev_h;
    (void)comp_id;
    return OC_DEVMGR_OK;
}

int mock_cp_hud_send_msg1(uint32_t maneuver, uint16_t dist_tenths, uint8_t dist_unit,
                          uint16_t speed_limit, uint8_t speed_unit, uint8_t sync_bit) {
    (void)dist_tenths;
    (void)speed_limit;
    (void)speed_unit;
    assert(maneuver <= 60u);
    assert(dist_unit <= 5u);
    assert(sync_bit <= 7u);
    return g_cp_send1_rc;
}

int mock_cp_hud_send_msg2(const char *street, uint8_t sync_bit) {
    assert(street != NULL);
    assert(sync_bit <= 7u);
    return g_cp_send2_rc;
}

static uint16_t r_u16(const uint8_t *p) {
    return (uint16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8));
}

static uint32_t r_u32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static void assert_valid_utf8_street(const char s[OC_HUD_STREET_CAP]) {
    size_t len = 0u;
    while (len < OC_HUD_STREET_CAP && s[len] != '\0') ++len;
    assert(len < OC_HUD_STREET_CAP);
    size_t pos = 0u;
    while (pos < len) {
        uint8_t b0 = (uint8_t)s[pos];
        if (b0 < 0x80u) {
            assert(b0 >= 0x20u && b0 != 0x7fu);
            ++pos;
        } else if (b0 >= 0xC2u && b0 <= 0xDFu) {
            assert(pos + 1u < len);
            uint8_t b1 = (uint8_t)s[pos + 1u];
            assert((b1 & 0xC0u) == 0x80u);
            pos += 2u;
        } else if (b0 >= 0xE0u && b0 <= 0xEFu) {
            assert(pos + 2u < len);
            uint8_t b1 = (uint8_t)s[pos + 1u];
            uint8_t b2 = (uint8_t)s[pos + 2u];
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
            uint8_t b1 = (uint8_t)s[pos + 1u];
            uint8_t b2 = (uint8_t)s[pos + 2u];
            uint8_t b3 = (uint8_t)s[pos + 3u];
            assert((b1 & 0xC0u) == 0x80u && (b2 & 0xC0u) == 0x80u && (b3 & 0xC0u) == 0x80u);
            uint32_t cp = ((uint32_t)(b0 & 0x07u) << 18) |
                          ((uint32_t)(b1 & 0x3Fu) << 12) |
                          ((uint32_t)(b2 & 0x3Fu) << 6) |
                          (uint32_t)(b3 & 0x3Fu);
            assert(cp >= 0x10000u && cp <= 0x10FFFFu);
            assert((cp & 0xFFFEu) != 0xFFFEu);
            pos += 4u;
        } else {
            assert(0 && "invalid UTF-8 byte in CarPlay HUD street");
        }
    }
}

static void reset_cp_hud_state(void *proc_h, void *dev_h) {
    static int mono_frozen_once = 0;
    if (!mono_frozen_once) {
        oc_test_cp_hud_freeze_mono(1);
        __atomic_store_n(&g_test_cp_mono_frozen_ms, 1000u, __ATOMIC_RELEASE);
        mono_frozen_once = 1;
    }
    __atomic_store_n(&g_test_cp_mono_offset_ms, 0u, __ATOMIC_RELEASE);

    cp_ensure_sync();
    pthread_mutex_lock(&g_cp_hud_lock);
    g_orig_disabled_cb = NULL;
    g_orig_notify_cb = NULL;
    g_orig_guidance_cb = NULL;
    g_orig_maneuver_cb = NULL;
    g_cp_wake_pipe[0] = -1;
    g_cp_wake_pipe[1] = -1;
    g_hud_proc = proc_h;
    g_mirroring_registered = 1;
    cp_reset_session_fields_locked();
    g_active_dev = dev_h;
    g_desired_seq = 0u;
    __atomic_store_n(&g_diag_reg_proc, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_reg_mirror, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_open_ok, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_open_miss, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_start_rc, -999, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_detach, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_guid_cnt, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_guid_drop, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_man_cnt, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_man_drop, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_rg_valid, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_rg_state, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_comp_id, -1, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_active_idx, -1, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_mlcnt, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_cache_miss, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_mn_valid, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_mn_type, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_raw_units, -1, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_parse_fail, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_vbs_ok, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_vbs_err, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_vbs_derr, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_vbs_rc, -1, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_vbs_rc_err, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_last_icon, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_last_dist, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_last_unit, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_last_sync, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_test_cp_diag_writes, 0u, __ATOMIC_RELAXED);
    g_cp_send1_rc = 1;
    g_cp_send2_rc = 1;
    pthread_mutex_unlock(&g_cp_hud_lock);
}

static void fuzz_distance_parser_mode(const uint8_t *data, size_t size) {
    reset_cp_hud_state(NULL, NULL);
    /* First 6 bytes configure flags/meters/unit; remainder is exact-size non-NUL string. */
    uint8_t flags = (size > 0u) ? data[0] : 0u;
    uint32_t meters = (size >= 5u) ? r_u32(data + 1u) : 0u;
    uint32_t iap2_unit = (size >= 6u) ? (uint32_t)(data[5] % 7u) : 0u;
    const uint8_t *sbytes = (size > 6u) ? (data + 6u) : data;
    size_t slen = (size > 6u) ? (size - 6u) : size;
    if (slen > 300u) slen = 300u;

    /* Exact-size heap copy with NO trailing NUL to catch any 1-byte over-read. */
    char *exact = (char *)malloc(slen);
    if (slen > 0u) {
        if (!exact) abort();
        memcpy(exact, sbytes, slen);
    }

    uint16_t parsed = 0u;
    (void)parse_disp_tenths(slen > 0u ? exact : NULL, (uint16_t)slen, &parsed);

    uint16_t tenths = 0u;
    uint8_t unit = 0u;
    int parse_failed = 0;
    map_cp_distance((flags & 1u) ? 1 : 0, meters, (flags & 2u) ? 1 : 0,
                    slen > 0u ? exact : NULL, (uint16_t)slen, (flags & 4u) ? 1 : 0,
                    iap2_unit, &tenths, &unit, &parse_failed);
    assert(unit <= 5u);

    /* Also call directly on raw full payload (makes string-level fuzzing even faster). */
    size_t flen = size > 260u ? 260u : size;
    char *full = (char *)malloc(flen);
    if (flen > 0u) {
        if (!full) abort();
        memcpy(full, data, flen);
    }
    (void)parse_disp_tenths(flen > 0u ? full : NULL, (uint16_t)flen, &parsed);
    free(full);
    free(exact);
}

static void fuzz_maneuver_mapping_mode(const uint8_t *data, size_t size) {
    size_t pos = 0u;
    while (pos + 8u <= size) {
        uint32_t mtype = r_u32(data + pos);
        uint32_t drive = data[pos + 4u] & 3u;
        int has_eang = (data[pos + 5u] & 1u) ? 1 : 0;
        int16_t eang = (int16_t)r_u16(data + pos + 6u);
        pos += 8u;

        uint32_t icon1 = map_cp_maneuver(mtype, drive, has_eang, eang);
        assert(icon1 <= 60u);
        uint32_t icon2 = map_cp_maneuver(mtype % 60u, drive, has_eang, eang);
        assert(icon2 <= 60u);
    }
}

static void fuzz_iap2_event_stream_mode(const uint8_t *data, size_t size) {
    void *proc_h = (void *)(uintptr_t)0x1000u;
    void *dev_h = (void *)(uintptr_t)0x2000u;
    reset_cp_hud_state(proc_h, dev_h);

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
    while (pos < size && steps < 300u) {
        ++steps;
        uint8_t tag = data[pos++];

        switch (tag & 7u) {
        case 0u: { /* Compact RouteManeuverUpdate */
            if (pos + 16u > size) {
                pos = size;
                break;
            }
            oc_cp_maneuver_update_t m;
            memset(&m, 0, sizeof(m));
            m.valid_info = r_u32(data + pos);
            m.component_id = r_u16(data + pos + 4u);
            m.index = r_u16(data + pos + 6u);
            m.maneuver_type = data[pos + 8u] % 60u;
            m.drive_side = data[pos + 9u] & 3u;
            m.exit_angle = (int16_t)r_u16(data + pos + 10u);
            uint16_t rlen = data[pos + 12u];
            uint16_t dlen = data[pos + 13u];
            /* Allow testing length clamping > 256 as well. */
            m.after_road_len = (data[pos + 14u] & 1u) ? (uint16_t)(rlen + 256u) : rlen;
            m.maneuver_desc_len = (data[pos + 15u] & 1u) ? (uint16_t)(dlen + 256u) : dlen;
            pos += 16u;
            size_t take_r = (size - pos < rlen) ? (size - pos) : (size_t)rlen;
            if (take_r > 0u) memcpy(m.after_road, data + pos, take_r);
            pos += take_r;
            size_t take_d = (size - pos < dlen) ? (size - pos) : (size_t)dlen;
            if (take_d > 0u) memcpy(m.maneuver_desc, data + pos, take_d);
            pos += take_d;
            oc_cp_nav_maneuver_cb(proc_h, dev_h, NULL, &m);
            break;
        }
        case 1u: { /* Compact RouteGuidanceUpdate */
            if (pos + 16u > size) {
                pos = size;
                break;
            }
            oc_cp_guidance_update_t g;
            memset(&g, 0, sizeof(g));
            g.valid_info = r_u32(data + pos);
            g.route_state = data[pos + 4u] % 9u;
            g.dist_to_next = r_u32(data + pos + 5u);
            g.dist_to_next_units = data[pos + 9u] % 7u;
            uint8_t slen = data[pos + 10u];
            uint8_t dlen = data[pos + 11u];
            uint16_t mlcnt = data[pos + 12u];
            g.dist_to_next_str_len = (data[pos + 13u] & 1u) ? (uint16_t)(slen + 256u) : slen;
            g.dest_name_len = (data[pos + 14u] & 1u) ? (uint16_t)(dlen + 256u) : dlen;
            g.maneuver_list_count = (data[pos + 15u] & 1u) ? (uint16_t)(mlcnt + 255u) : mlcnt;
            pos += 16u;

            size_t take_s = (size - pos < slen) ? (size - pos) : (size_t)slen;
            if (take_s > 0u) memcpy(g.dist_to_next_str, data + pos, take_s);
            pos += take_s;

            size_t take_d = (size - pos < dlen) ? (size - pos) : (size_t)dlen;
            if (take_d > 0u) memcpy(g.dest_name, data + pos, take_d);
            pos += take_d;

            size_t ml_entries = mlcnt < 255u ? mlcnt : 255u;
            for (size_t i = 0u; i < ml_entries && pos + 2u <= size; ++i) {
                g.maneuver_list[i] = r_u16(data + pos);
                pos += 2u;
            }
            oc_cp_nav_guidance_cb(proc_h, dev_h, NULL, &g);
            break;
        }
        case 2u: { /* Emit HUD frame and check street UTF-8 invariant */
            g_cp_send1_rc = (tag & 0x10u) ? 0 : 1;
            g_cp_send2_rc = (tag & 0x20u) ? 0 : 1;
            pthread_mutex_lock(&g_cp_hud_lock);
            int active = g_nav_active;
            int have_turn = g_have_turn;
            uint32_t maneuver = g_desired_maneuver;
            uint16_t dist_t = g_desired_dist_tenths;
            uint8_t dist_u = g_desired_dist_unit;
            char street[OC_HUD_STREET_CAP];
            cp_strlcpy(street, g_desired_street, sizeof(street));
            pthread_mutex_unlock(&g_cp_hud_lock);

            assert_valid_utf8_street(street);
            retry_pending = 0;
            cp_emit_frame(&conn, &retry_pending, &retry_at, &has_sent, &last_valid, &last_sent,
                          &sync_counter, (!active || !have_turn) ? OC_HUD_ICON_NONE : maneuver,
                          (!active || !have_turn) ? 0u : dist_t,
                          (!active || !have_turn) ? OC_HUD_UNIT_NONE : dist_u,
                          (!active || !have_turn) ? "" : street,
                          (!active || !have_turn) ? 1 : 0);
            break;
        }
        case 3u: { /* Fill maneuver cache past 256 to hammer cp_cache_pick_victim_locked */
            uint16_t base_idx = (pos + 2u <= size) ? r_u16(data + pos) : 0u;
            if (pos + 2u <= size) pos += 2u;
            oc_cp_maneuver_update_t m;
            memset(&m, 0, sizeof(m));
            m.valid_info = OC_IAP2_MN_BIT_INDEX | OC_IAP2_MN_BIT_TYPE | OC_IAP2_MN_BIT_AFTER_ROAD;
            m.maneuver_type = 1u;
            memcpy(m.after_road, "Main St", 7u);
            m.after_road_len = 7u;
            for (uint16_t k = 0u; k < 16u; ++k) {
                m.index = (uint16_t)(base_idx + k);
                oc_cp_nav_maneuver_cb(proc_h, dev_h, NULL, &m);
            }
            break;
        }
        case 4u: { /* Device notify / detach / re-attach */
            uint8_t devinfo[0x84cu];
            memset(devinfo, 0, sizeof(devinfo));
            memcpy(devinfo + OC_DEVMGR_DEVINFO_DEVH_OFF, &dev_h, sizeof(dev_h));
            uint32_t st = (tag & 0x08u) ? OC_DEVMGR_NOTIFY_DEACTIVATED : OC_DEVMGR_NOTIFY_ACTIVATED;
            memcpy(devinfo + OC_DEVMGR_DEVINFO_NOTIFY_OFF, &st, sizeof(st));
            oc_cp_device_notify_cb(proc_h, devinfo, 0u, NULL);
            if (tag & 0x10u) {
                oc_cp_disabled_cap_cb(proc_h, devinfo, NULL, NULL);
            }
            /* Re-arm active device for subsequent events in the same trace. */
            pthread_mutex_lock(&g_cp_hud_lock);
            g_active_dev = dev_h;
            pthread_mutex_unlock(&g_cp_hud_lock);
            break;
        }
        default: /* NULL payload / wrong handle drop paths */
            oc_cp_nav_maneuver_cb(proc_h, dev_h, NULL, NULL);
            oc_cp_nav_guidance_cb(proc_h, dev_h, NULL, NULL);
            break;
        }
    }
    reset_cp_hud_state(NULL, NULL);
}

static void fuzz_raw_structs_and_diag_mode(const uint8_t *data, size_t size) {
    void *proc_h = (void *)(uintptr_t)0x1000u;
    void *dev_h = (void *)(uintptr_t)0x2000u;
    reset_cp_hud_state(proc_h, dev_h);

    oc_cp_maneuver_update_t m;
    memset(&m, 0, sizeof(m));
    if (size > 0u) {
        size_t cp = size < sizeof(m) ? size : sizeof(m);
        memcpy(&m, data, cp);
    }
    oc_cp_nav_maneuver_cb(proc_h, dev_h, NULL, &m);

    oc_cp_guidance_update_t g;
    memset(&g, 0, sizeof(g));
    if (size > 0u) {
        size_t cp = size < sizeof(g) ? size : sizeof(g);
        memcpy(&g, data, cp);
    }
    oc_cp_nav_guidance_cb(proc_h, dev_h, NULL, &g);

    oc_cp_diag_snap_t snap;
    memset(&snap, 0, sizeof(snap));
    if (size > 0u) {
        size_t cp = size < sizeof(snap) ? size : sizeof(snap);
        memcpy(&snap, data, cp);
    }
    char buf[768];
    size_t pos = format_cp_diag(buf, &snap);
    assert(pos < sizeof(buf));
    assert(buf[pos] == '\0');

    DBusMessage dmsg;
    memset(&dmsg, 0, sizeof(dmsg));
    if (size >= 6u) {
        dmsg.mtype = (data[0] & 1u) ? OC_CHDBUS_MSG_METHOD_RETURN : OC_CHDBUS_MSG_ERROR;
        dmsg.arg_type = (data[1] % 4u == 0u) ? OC_CHDBUS_TYPE_BYTE :
                        (data[1] % 4u == 1u) ? OC_CHDBUS_TYPE_UINT32 :
                        (data[1] % 4u == 2u) ? OC_CHDBUS_TYPE_INT32 : 0;
        dmsg.u8 = data[2];
        dmsg.u32 = r_u32(data + 2u);
        dmsg.i32 = (int32_t)dmsg.u32;
        chdbus_inspect_msg(&dmsg);
    }

    reset_cp_hud_state(NULL, NULL);
}

int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size) {
    if (size == 0u) {
        fuzz_distance_parser_mode(data, 0u);
        fuzz_maneuver_mapping_mode(data, 0u);
        fuzz_iap2_event_stream_mode(data, 0u);
        fuzz_raw_structs_and_diag_mode(data, 0u);
        return 0;
    }

    if (size > 32768u) size = 32768u;
    uint8_t sel = data[0];
    const uint8_t *payload = data + 1u;
    size_t plen = size - 1u;

    switch (sel & 3u) {
    case 0u:
        fuzz_distance_parser_mode(payload, plen);
        break;
    case 1u:
        fuzz_maneuver_mapping_mode(payload, plen);
        break;
    case 2u:
        fuzz_iap2_event_stream_mode(payload, plen);
        break;
    default:
        fuzz_raw_structs_and_diag_mode(payload, plen);
        break;
    }
    return 0;
}

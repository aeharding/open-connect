"""ASan/UBSan host behavioral tests for Android Auto HUD navigation (hud.c + touch.c)."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class AAHudNavigation(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name).resolve()

    @unittest.skipUnless(shutil.which("clang"), "clang required")
    def test_host_mapping_xml_splice_coalescing_syncbit_and_lifecycle(self):
        harness = self.folder / "harness.c"
        harness.write_text(
            r"""
#define _POSIX_C_SOURCE 200809L
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include "aa-internal.h"
#include "../hud/vbs-hud.h"

/* Exposed under OC_AA_HUD_HOST_TEST by hud.c */
extern uint32_t oc_test_hud_map_turn(uint32_t turn_event, uint32_t turn_side,
                                     int32_t turn_angle, int32_t turn_number);
extern void oc_test_hud_map_distance(int32_t dist_meters, int32_t dist_e3, uint32_t aa_unit,
                                     uint16_t *tenths_out, uint8_t *unit_out);
extern void oc_test_hud_copy_road(char dst[OC_HUD_STREET_CAP], const char *src, uint32_t len);
extern uint32_t oc_test_hud_worker_iters(void);
extern void oc_test_hud_set_diag_paths(const char *path, const char *tmp_path);
extern uint32_t oc_test_hud_diag_writes(void);
extern void oc_test_hud_diag_write(void);
extern size_t oc_test_hud_format_max(char buf[512]);

typedef struct DBusConnection {
    int connected;
    int fd;
    int has_outgoing;
} DBusConnection;

typedef struct DBusMessage {
    int mtype;
    int arg_type;
    uint8_t u8;
    uint32_t u32;
    int32_t i32;
} DBusMessage;

typedef struct {
    void *p[16];
    uint32_t u[16];
} t_dbus_iter_t;

extern int oc_test_hud_flush_bounded(DBusConnection *conn, int timeout_ms);

static DBusMessage g_dbus_q[16];
static int g_dbus_q_head;
static int g_dbus_q_tail;
static int g_dbus_unrefs;

static void dbus_mock_reset(void) {
    g_dbus_q_head = 0;
    g_dbus_q_tail = 0;
    g_dbus_unrefs = 0;
}

static void dbus_mock_push(int mtype, int arg_type, uint8_t u8, uint32_t u32, int32_t i32) {
    assert(g_dbus_q_tail < 16);
    DBusMessage *m = &g_dbus_q[g_dbus_q_tail++];
    m->mtype = mtype;
    m->arg_type = arg_type;
    m->u8 = u8;
    m->u32 = u32;
    m->i32 = i32;
}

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
    if (g_dbus_q_head >= g_dbus_q_tail) return NULL;
    return &g_dbus_q[g_dbus_q_head++];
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
    if (msg) ++g_dbus_unrefs;
}
uint32_t dbus_message_iter_init(DBusMessage *msg, t_dbus_iter_t *iter) {
    memset(iter, 0, sizeof(*iter));
    iter->p[0] = msg;
    return (msg && msg->arg_type != 0) ? 1u : 0u;
}
int dbus_message_iter_get_arg_type(t_dbus_iter_t *iter) {
    DBusMessage *m = (DBusMessage *)iter->p[0];
    return m ? m->arg_type : 0;
}
void dbus_message_iter_get_basic(t_dbus_iter_t *iter, void *val) {
    DBusMessage *m = (DBusMessage *)iter->p[0];
    assert(m != NULL && val != NULL);
    assert(m->arg_type == (int)'y' || m->arg_type == (int)'u' || m->arg_type == (int)'i');
    if (m->arg_type == (int)'y') *(uint8_t *)val = m->u8;
    else if (m->arg_type == (int)'u') *(uint32_t *)val = m->u32;
    else if (m->arg_type == (int)'i') *(int32_t *)val = m->i32;
}

/* Public symbols exported by touch.c */
extern int aap_create_session(const char *xml, void *a1, void *cbs, void *handle_out);
extern int aap_stop_session(void *handle);
extern int aap_destroy_session(void *handle);

/* Mock wireless callback wrapper (tests combined in-place cbs_buf wrapping + rollback) */
static int g_wireless_wrap_on = 0;
static void *g_wireless_saved_cb = NULL;
static int g_wireless_restore_calls = 0;
static void *g_wireless_restored_val = NULL;
static void mock_wireless_status_cb(void *ctx, uint32_t st) { (void)ctx; (void)st; }

void *oc_aa_wireless_wrap_cbs(void *cbs, void *buf[OC_AAP_CBS_WORDS], void **prev_cb_out) {
    if (prev_cb_out) *prev_cb_out = NULL;
    if (!cbs || !g_wireless_wrap_on) return cbs;
    if (cbs != (void *)buf) memcpy(buf, cbs, OC_AAP_CBS_WORDS * sizeof(void *));
    if (prev_cb_out) *prev_cb_out = g_wireless_saved_cb;
    g_wireless_saved_cb = buf[0];
    buf[0] = (void *)mock_wireless_status_cb;
    return (void *)buf;
}
void oc_aa_wireless_restore_cb(void *prev_cb) {
    ++g_wireless_restore_calls;
    g_wireless_restored_val = prev_cb;
    g_wireless_saved_cb = prev_cb;
}
void oc_aa_wireless_after_create(void *handle) { (void)handle; }
void oc_aa_wireless_on_stop(void *handle) { (void)handle; }
void oc_aa_wireless_before_destroy(void *handle) { (void)handle; }

/* Stubs required by touch.c under OC_AA_HOST_TEST */
static int g_touch_on = 0;
static int g_hud_on = 1;
static char g_xml_in[256];
static char g_xml_out[256];
static char g_xml_tmp[256];
static char g_seen_xml[256];
static int g_create_rc = 0;
static void *g_captured_cbs[OC_AAP_CBS_WORDS];

int mock_touch_enabled(void) { return g_touch_on; }
int mock_hud_enabled(void) { return g_hud_on; }
int mock_open_touch_dev(void) { return -1; }
int mock_ioctl(int fd, unsigned long req, void *arg) {
    (void)fd; (void)req; (void)arg;
    return -1;
}
const char *mock_xml_out_path(void) { return g_xml_out; }
const char *mock_xml_tmp_path(void) { return g_xml_tmp; }
int mock_xml_in_allowed(const char *path) { return path && strcmp(path, g_xml_in) == 0; }

int mock_aap_create_session(const char *xml, void *a1, void *cbs, void *handle_out) {
    (void)a1;
    snprintf(g_seen_xml, sizeof(g_seen_xml), "%s", xml ? xml : "");
    memset(g_captured_cbs, 0, sizeof(g_captured_cbs));
    if (cbs) memcpy(g_captured_cbs, cbs, sizeof(g_captured_cbs));
    if (g_create_rc != 0) return g_create_rc;
    if (handle_out) *(uintptr_t *)handle_out = 0xCAFEBABEu;
    return 0;
}
int mock_aap_stop_session(void *handle) { (void)handle; return 0; }
int mock_aap_destroy_session(void *handle) { (void)handle; return 0; }
int mock_aap_send_stream_focus_state(void *h, uint32_t t, uint32_t s, uint8_t u) {
    (void)h; (void)t; (void)s; (void)u;
    return 0;
}
int mock_aap_send_touch_input(void *h, const void *e) {
    (void)h; (void)e;
    return 0;
}

/* Mock VBS HUD D-Bus recorder */
typedef struct {
    int kind; /* 1 = Msg1, 2 = Msg2 */
    uint32_t maneuver;
    uint16_t dist_tenths;
    uint8_t dist_unit;
    uint16_t speed_limit;
    uint8_t speed_unit;
    uint8_t sync_bit;
    char street[OC_HUD_STREET_CAP];
} hud_rec_t;

static pthread_mutex_t g_rec_mu = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t g_rec_cv = PTHREAD_COND_INITIALIZER;
static hud_rec_t g_recs[128];
static int g_rec_count = 0;
static int g_fail_msg1 = 0;
static int g_fail_msg2 = 0;

int mock_hud_send_msg1(uint32_t maneuver, uint16_t dist_tenths, uint8_t dist_unit,
                       uint16_t speed_limit, uint8_t speed_unit, uint8_t sync_bit) {
    pthread_mutex_lock(&g_rec_mu);
    if (g_fail_msg1 > 0) {
        --g_fail_msg1;
        pthread_mutex_unlock(&g_rec_mu);
        return 0;
    }
    assert(g_rec_count < 128);
    hud_rec_t *r = &g_recs[g_rec_count++];
    memset(r, 0, sizeof(*r));
    r->kind = 1;
    r->maneuver = maneuver;
    r->dist_tenths = dist_tenths;
    r->dist_unit = dist_unit;
    r->speed_limit = speed_limit;
    r->speed_unit = speed_unit;
    r->sync_bit = sync_bit;
    pthread_cond_broadcast(&g_rec_cv);
    pthread_mutex_unlock(&g_rec_mu);
    return 1;
}

int mock_hud_send_msg2(const char *street, uint8_t sync_bit) {
    pthread_mutex_lock(&g_rec_mu);
    if (g_fail_msg2 > 0) {
        --g_fail_msg2;
        pthread_mutex_unlock(&g_rec_mu);
        return 0;
    }
    assert(g_rec_count < 128);
    hud_rec_t *r = &g_recs[g_rec_count++];
    memset(r, 0, sizeof(*r));
    r->kind = 2;
    r->sync_bit = sync_bit;
    snprintf(r->street, sizeof(r->street), "%s", street ? street : "");
    pthread_cond_broadcast(&g_rec_cv);
    pthread_mutex_unlock(&g_rec_mu);
    return 1;
}

static void reset_recs(void) {
    pthread_mutex_lock(&g_rec_mu);
    g_rec_count = 0;
    g_fail_msg1 = 0;
    g_fail_msg2 = 0;
    pthread_mutex_unlock(&g_rec_mu);
}

static int wait_recs(int target, int timeout_ms) {
    struct timespec dl;
    clock_gettime(CLOCK_REALTIME, &dl);
    dl.tv_sec += timeout_ms / 1000;
    dl.tv_nsec += (long)(timeout_ms % 1000) * 1000000L;
    if (dl.tv_nsec >= 1000000000L) {
        dl.tv_sec += 1;
        dl.tv_nsec -= 1000000000L;
    }
    pthread_mutex_lock(&g_rec_mu);
    while (g_rec_count < target) {
        if (pthread_cond_timedwait(&g_rec_cv, &g_rec_mu, &dl) != 0) break;
    }
    int n = g_rec_count;
    pthread_mutex_unlock(&g_rec_mu);
    return n;
}

static void sleep_ms(int ms) {
    struct timespec ts = { ms / 1000, (long)(ms % 1000) * 1000000L };
    nanosleep(&ts, NULL);
}

static void read_file_str(const char *path, char *buf, size_t cap) {
    FILE *f = fopen(path, "rb");
    assert(f != NULL);
    size_t n = fread(buf, 1, cap - 1, f);
    buf[n] = '\0';
    fclose(f);
}

static void write_file_str(const char *path, const char *s) {
    FILE *f = fopen(path, "wb");
    assert(f != NULL);
    assert(fwrite(s, 1, strlen(s), f) == strlen(s));
    fclose(f);
}

/* Mirror exact AAP_NavData structs used in hud.c */
typedef struct {
    uint32_t event_type;
    uint32_t status;
} t_nav_status_t;

typedef struct {
    uint32_t event_type;
    const char *road;
    uint32_t road_len;
    uint32_t turn_side;
    uint32_t turn_event;
    const uint8_t *image;
    uint32_t image_len;
    int32_t turn_angle;
    int32_t turn_number;
} t_nav_turn_t;

typedef struct {
    uint32_t event_type;
    int32_t distance_meters;
    int32_t time_to_turn_sec;
    int32_t display_distance_e3;
    uint32_t display_distance_unit;
} t_nav_dist_t;

typedef void (*nav_cb_fn)(void *ctx, const void *data);

static int g_orig_nav_calls = 0;
static void orig_nav_cb(void *ctx, const void *data) {
    (void)ctx; (void)data;
    ++g_orig_nav_calls;
}

static void test_turn_and_distance_mapping(void) {
    /* Verify every AA NextTurnEnum x TurnSide mapping. */
    assert(oc_test_hud_map_turn(0, 3, -1, -1) == OC_HUD_ICON_NONE);
    assert(oc_test_hud_map_turn(1, 3, -1, -1) == OC_HUD_ICON_STRAIGHT);
    assert(oc_test_hud_map_turn(2, 3, -1, -1) == OC_HUD_ICON_STRAIGHT);
    assert(oc_test_hud_map_turn(14, 3, -1, -1) == OC_HUD_ICON_STRAIGHT);

    assert(oc_test_hud_map_turn(3, 1, -1, -1) == OC_HUD_ICON_SLIGHT_LEFT);
    assert(oc_test_hud_map_turn(3, 2, -1, -1) == OC_HUD_ICON_SLIGHT_RIGHT);
    assert(oc_test_hud_map_turn(3, 3, -1, -1) == OC_HUD_ICON_STRAIGHT);

    assert(oc_test_hud_map_turn(4, 1, -1, -1) == OC_HUD_ICON_TURN_LEFT);
    assert(oc_test_hud_map_turn(4, 2, -1, -1) == OC_HUD_ICON_TURN_RIGHT);
    assert(oc_test_hud_map_turn(4, 3, -1, -1) == OC_HUD_ICON_STRAIGHT);

    assert(oc_test_hud_map_turn(5, 1, -1, -1) == OC_HUD_ICON_SHARP_LEFT);
    assert(oc_test_hud_map_turn(5, 2, -1, -1) == OC_HUD_ICON_SHARP_RIGHT);
    assert(oc_test_hud_map_turn(5, 3, -1, -1) == OC_HUD_ICON_STRAIGHT);

    assert(oc_test_hud_map_turn(6, 1, -1, -1) == OC_HUD_ICON_UTURN_LEFT);
    assert(oc_test_hud_map_turn(6, 2, -1, -1) == OC_HUD_ICON_UTURN_RIGHT);
    assert(oc_test_hud_map_turn(6, 3, -1, -1) == OC_HUD_ICON_UTURN_LEFT);

    assert(oc_test_hud_map_turn(7, 1, -1, -1) == OC_HUD_ICON_ENTER_HWY_LEFT);
    assert(oc_test_hud_map_turn(7, 2, -1, -1) == OC_HUD_ICON_ENTER_HWY_RIGHT);
    assert(oc_test_hud_map_turn(7, 3, -1, -1) == OC_HUD_ICON_ENTER_HWY);

    assert(oc_test_hud_map_turn(8, 1, -1, -1) == OC_HUD_ICON_EXIT_HWY_LEFT);
    assert(oc_test_hud_map_turn(8, 2, -1, -1) == OC_HUD_ICON_EXIT_HWY_RIGHT);
    assert(oc_test_hud_map_turn(8, 3, -1, -1) == OC_HUD_ICON_EXIT_HWY_RIGHT);

    assert(oc_test_hud_map_turn(9, 1, -1, -1) == OC_HUD_ICON_FORK_LEFT);
    assert(oc_test_hud_map_turn(9, 2, -1, -1) == OC_HUD_ICON_FORK_RIGHT);
    assert(oc_test_hud_map_turn(9, 3, -1, -1) == OC_HUD_ICON_STRAIGHT);

    assert(oc_test_hud_map_turn(10, 1, -1, -1) == OC_HUD_ICON_MERGE_LEFT);
    assert(oc_test_hud_map_turn(10, 2, -1, -1) == OC_HUD_ICON_MERGE_RIGHT);
    assert(oc_test_hud_map_turn(10, 3, -1, -1) == OC_HUD_ICON_STRAIGHT);

    assert(oc_test_hud_map_turn(15, 3, -1, -1) == OC_HUD_ICON_FERRY_ENTER);
    assert(oc_test_hud_map_turn(16, 3, -1, -1) == OC_HUD_ICON_TRAIN_ENTER);
    assert(oc_test_hud_map_turn(17, 1, -1, -1) == OC_HUD_ICON_DEST_LEFT);
    assert(oc_test_hud_map_turn(17, 2, -1, -1) == OC_HUD_ICON_DEST_RIGHT);
    assert(oc_test_hud_map_turn(17, 3, -1, -1) == OC_HUD_ICON_DEST);
    assert(oc_test_hud_map_turn(99, 3, -1, -1) == OC_HUD_ICON_STRAIGHT);

    /* Roundabout angles: RHT (turn_side=2) -> 37..48, LHT (turn_side=1) -> 49..60. */
    assert(oc_test_hud_map_turn(13, 2, 90, 1) == 37u + 3u);
    assert(oc_test_hud_map_turn(13, 2, 180, 2) == 37u + 6u);
    assert(oc_test_hud_map_turn(13, 2, 270, 3) == 37u + 9u);
    assert(oc_test_hud_map_turn(13, 2, 360, 4) == 37u + 0u);
    assert(oc_test_hud_map_turn(13, 2, 350, -1) == 37u + 0u);
    assert(oc_test_hud_map_turn(13, 1, 90, 1) == 49u + 3u);
    assert(oc_test_hud_map_turn(13, 1, 270, 3) == 49u + 9u);
    /* Fallback to exit number when angle missing */
    assert(oc_test_hud_map_turn(11, 2, -1, 1) == 37u + 3u);
    assert(oc_test_hud_map_turn(12, 2, -1, 2) == 37u + 6u);
    assert(oc_test_hud_map_turn(13, 2, -1, 3) == 37u + 9u);
    assert(oc_test_hud_map_turn(13, 2, -1, 4) == 37u + 0u);
    /* Both missing -> 12 o'clock straight */
    assert(oc_test_hud_map_turn(13, 2, -1, -1) == 37u + 6u);
    assert(oc_test_hud_map_turn(13, 1, 0, 0) == 49u + 6u);

    /* Distance mappings (fixed-point x10 for all Mazda units). */
    uint16_t d = 0;
    uint8_t u = 0;
    /* 0.4 mi (400 e3) -> 4 tenths MI */
    oc_test_hud_map_distance(643, 400, 5, &d, &u);
    assert(d == 4u && u == OC_HUD_UNIT_MI);
    /* 1.25 km (1250 e3) -> rounds to 13 tenths KM */
    oc_test_hud_map_distance(1250, 1250, 3, &d, &u);
    assert(d == 13u && u == OC_HUD_UNIT_KM);
    /* 500 ft (500000 e3) -> 5000 tenths FT */
    oc_test_hud_map_distance(152, 500000, 6, &d, &u);
    assert(d == 5000u && u == OC_HUD_UNIT_FT);
    /* 300 yd (300000 e3) -> 3000 tenths YD */
    oc_test_hud_map_distance(274, 300000, 7, &d, &u);
    assert(d == 3000u && u == OC_HUD_UNIT_YD);
    /* 250 m (250000 e3) -> 2500 tenths M */
    oc_test_hud_map_distance(250, 250000, 1, &d, &u);
    assert(d == 2500u && u == OC_HUD_UNIT_M);
    /* Clamp uint16_t overflow */
    oc_test_hud_map_distance(99999, 2000000000, 1, &d, &u);
    assert(d == 65535u && u == OC_HUD_UNIT_M);
    /* Fallback to distance_meters when unit unknown or dist_e3 < 0 */
    oc_test_hud_map_distance(450, -1, 0, &d, &u);
    assert(d == 4500u && u == OC_HUD_UNIT_M);
    oc_test_hud_map_distance(1250, -1, 0, &d, &u);
    assert(d == 13u && u == OC_HUD_UNIT_KM);
    /* Both invalid -> None */
    oc_test_hud_map_distance(-1, -1, 0, &d, &u);
    assert(d == 0u && u == OC_HUD_UNIT_NONE);

    /* oc_hud_div_u32 high-bit divisors (>= 0x80000000u) */
    assert(oc_hud_div_u32(0x7fffffffu, 0x80000000u) == 0u);
    assert(oc_hud_div_u32(0x80000000u, 0x80000000u) == 1u);
    assert(oc_hud_div_u32(0xffffffffu, 0x80000000u) == 1u);
    assert(oc_hud_div_u32(0xfffffffeu, 0xffffffffu) == 0u);
    assert(oc_hud_div_u32(0xffffffffu, 0xffffffffu) == 1u);
}

static void assert_valid_dbus_utf8(const char *s) {
    const unsigned char *p = (const unsigned char *)s;
    size_t n = strlen(s);
    assert(n < OC_HUD_STREET_CAP);
    size_t i = 0;
    while (i < n) {
        unsigned char b0 = p[i];
        assert(b0 >= 0x20u && b0 != 0x7fu);
        if (b0 < 0x80u) {
            ++i;
        } else if (b0 >= 0xC2u && b0 <= 0xDFu) {
            assert(i + 1 < n && (p[i + 1] & 0xC0u) == 0x80u);
            i += 2;
        } else if (b0 >= 0xE0u && b0 <= 0xEFu) {
            assert(i + 2 < n && (p[i + 1] & 0xC0u) == 0x80u && (p[i + 2] & 0xC0u) == 0x80u);
            uint32_t cp = ((uint32_t)(b0 & 0x0Fu) << 12) |
                          ((uint32_t)(p[i + 1] & 0x3Fu) << 6) |
                          (uint32_t)(p[i + 2] & 0x3Fu);
            assert(cp >= 0x800u && !(cp >= 0xD800u && cp <= 0xDFFFu) &&
                   !(cp >= 0xFDD0u && cp <= 0xFDEFu) && (cp & 0xFFFEu) != 0xFFFEu);
            i += 3;
        } else if (b0 >= 0xF0u && b0 <= 0xF4u) {
            assert(i + 3 < n && (p[i + 1] & 0xC0u) == 0x80u &&
                   (p[i + 2] & 0xC0u) == 0x80u && (p[i + 3] & 0xC0u) == 0x80u);
            uint32_t cp = ((uint32_t)(b0 & 0x07u) << 18) |
                          ((uint32_t)(p[i + 1] & 0x3Fu) << 12) |
                          ((uint32_t)(p[i + 2] & 0x3Fu) << 6) |
                          (uint32_t)(p[i + 3] & 0x3Fu);
            assert(cp >= 0x10000u && cp <= 0x10FFFFu && (cp & 0xFFFEu) != 0xFFFEu);
            i += 4;
        } else {
            assert(0 && "invalid UTF-8 lead byte");
        }
    }
}

static void test_utf8_and_control_sanitization(void) {
    char dst[OC_HUD_STREET_CAP];

    /* 2-byte UTF-8 ('é' = C3 A9) straddling byte 63: 62 'a' + 2-byte 'é' -> truncates to 62 'a' */
    char *b2 = (char *)malloc(64);
    assert(b2 != NULL);
    memset(b2, 'a', 62);
    b2[62] = (char)0xC3;
    b2[63] = (char)0xA9;
    oc_test_hud_copy_road(dst, b2, 64u);
    free(b2);
    assert_valid_dbus_utf8(dst);
    assert(strlen(dst) == 62u);

    /* 3-byte UTF-8 (en-dash E2 80 93) straddling byte 63: 61 'b' + 3 bytes -> truncates to 61 */
    char *b3 = (char *)malloc(64);
    assert(b3 != NULL);
    memset(b3, 'b', 61);
    b3[61] = (char)0xE2;
    b3[62] = (char)0x80;
    b3[63] = (char)0x93;
    oc_test_hud_copy_road(dst, b3, 64u);
    free(b3);
    assert_valid_dbus_utf8(dst);
    assert(strlen(dst) == 61u);

    /* 3-byte UTF-8 fitting exact 63 bytes: 60 'b' + 3 bytes -> keeps all 63 bytes */
    char *b3_fit = (char *)malloc(63);
    assert(b3_fit != NULL);
    memset(b3_fit, 'b', 60);
    b3_fit[60] = (char)0xE2;
    b3_fit[61] = (char)0x80;
    b3_fit[62] = (char)0x99;
    oc_test_hud_copy_road(dst, b3_fit, 63u);
    free(b3_fit);
    assert_valid_dbus_utf8(dst);
    assert(strlen(dst) == 63u);

    /* 4-byte UTF-8 (F0 9F 9A 97) straddling byte 63: 60 'c' + 4 bytes -> truncates to 60 */
    char *b4 = (char *)malloc(64);
    assert(b4 != NULL);
    memset(b4, 'c', 60);
    b4[60] = (char)0xF0;
    b4[61] = (char)0x9F;
    b4[62] = (char)0x9A;
    b4[63] = (char)0x97;
    oc_test_hud_copy_road(dst, b4, 64u);
    free(b4);
    assert_valid_dbus_utf8(dst);
    assert(strlen(dst) == 60u);

    /* Malformed sequences: overlongs, surrogates, >U+10FFFF, noncharacters, stray continuations */
    const unsigned char bad[] = {
        'O', 'k',
        0xC0, 0xAF,                   /* overlong 2-byte */
        0xE0, 0x80, 0xAF,             /* overlong 3-byte */
        0xF0, 0x80, 0x80, 0xAF,       /* overlong 4-byte */
        0xED, 0xA0, 0x80,             /* UTF-16 high surrogate U+D800 */
        0xED, 0xBF, 0xBF,             /* UTF-16 low surrogate U+DFFF */
        0xF4, 0x90, 0x80, 0x80,       /* > U+10FFFF */
        0xEF, 0xB7, 0x90,             /* noncharacter U+FDD0 */
        0xEF, 0xBF, 0xBE,             /* noncharacter U+FFFE */
        0x80, 0xBF, 0xFE, 0xFF,       /* stray continuations & invalid leads */
        '-', 0xC3, 0xA9,              /* valid 'é' */
        0xE2, 0x80                    /* truncated 3-byte at buffer end */
    };
    char *bad_heap = (char *)malloc(sizeof(bad));
    assert(bad_heap != NULL);
    memcpy(bad_heap, bad, sizeof(bad));
    oc_test_hud_copy_road(dst, bad_heap, (uint32_t)sizeof(bad));
    free(bad_heap);
    assert_valid_dbus_utf8(dst);
    assert(strcmp(dst, "Ok-\xC3\xA9") == 0);

    /* Control characters: leading/trailing/repeated \r\n\t collapsed; other controls stripped */
    const char *ctrl = "\n\r\tMain\r\n\t St\x07\x1b\x7f!\r\n";
    oc_test_hud_copy_road(dst, ctrl, (uint32_t)strlen(ctrl));
    assert_valid_dbus_utf8(dst);
    assert(strcmp(dst, "Main St!") == 0);
}

static void test_xml_splicing_matrix(const char *dir) {
    snprintf(g_xml_in, sizeof(g_xml_in), "%s/stock.xml", dir);
    snprintf(g_xml_out, sizeof(g_xml_out), "%s/aa.xml", dir);
    snprintf(g_xml_tmp, sizeof(g_xml_tmp), "%s/aa.xml.tmp", dir);

    const char *stock_xml =
        "<?xml version=\"1.0\"?>\n"
        "<aap_attributes><application>\n"
        "  <!-- <navigation><subscribe>FALSE</subscribe></navigation> -->\n"
        "  <subscription_list>\n"
        "    <navigation>\n"
        "      <subscribe>FALSE</subscribe>\n"
        "      <cluster_type>IMAGE</cluster_type>\n"
        "      <min_interval>1000</min_interval>\n"
        "    </navigation>\n"
        "  </subscription_list>\n"
        "  <input_devices>\n"
        "    <key_codes><key>1</key></key_codes>\n"
        "  </input_devices>\n"
        "</application></aap_attributes>\n";
    write_file_str(g_xml_in, stock_xml);

    void *cbs[OC_AAP_CBS_WORDS];
    memset(cbs, 0, sizeof(cbs));
    cbs[10] = (void *)orig_nav_cb;
    cbs[18] = (void *)(uintptr_t)0x11223344u; /* user_ctx must stay untouched! */
    void *h = NULL;
    char out[4096];

    /* 1. hud=1, touch=0: replaces real <navigation>, preserves comment, no <touch_screen> */
    g_hud_on = 1;
    g_touch_on = 0;
    assert(aap_create_session(g_xml_in, NULL, cbs, &h) == 0);
    assert(strcmp(g_seen_xml, g_xml_out) == 0);
    read_file_str(g_xml_out, out, sizeof(out));
    assert(strstr(out, "<!-- <navigation><subscribe>FALSE</subscribe></navigation> -->") != NULL);
    assert(strstr(out, "<subscribe>TRUE</subscribe>") != NULL);
    assert(strstr(out, "<cluster_type>ENUM</cluster_type>") != NULL);
    assert(strstr(out, "<min_interval>500</min_interval>") != NULL);
    assert(strstr(out, "<cluster_type>IMAGE</cluster_type>") == NULL);
    assert(strstr(out, "<touch_screen>") == NULL);
    assert(aap_destroy_session(&h) == 0);

    /* 2. hud=1, touch=1: BOTH <navigation> AND <touch_screen> present */
    g_hud_on = 1;
    g_touch_on = 1;
    h = NULL;
    assert(aap_create_session(g_xml_in, NULL, cbs, &h) == 0);
    assert(strcmp(g_seen_xml, g_xml_out) == 0);
    read_file_str(g_xml_out, out, sizeof(out));
    assert(strstr(out, "<subscribe>TRUE</subscribe>") != NULL);
    assert(strstr(out, "<cluster_type>ENUM</cluster_type>") != NULL);
    assert(strstr(out, "<touch_screen>") != NULL);
    assert(strstr(out, "AAP_TOUCH_SCREEN_TYPE_CAPACITIVE") != NULL);
    assert(aap_destroy_session(&h) == 0);

    /* 3. hud=0, touch=0: passes stock XML path untouched and does NOT wrap nav_cb */
    g_hud_on = 0;
    g_touch_on = 0;
    h = NULL;
    assert(aap_create_session(g_xml_in, NULL, cbs, &h) == 0);
    assert(strcmp(g_seen_xml, g_xml_in) == 0);
    assert(g_captured_cbs[10] == (void *)orig_nav_cb);
    assert(g_captured_cbs[18] == (void *)(uintptr_t)0x11223344u);
    assert(aap_destroy_session(&h) == 0);

    /* 4. Reversed element order (<input_devices> before <navigation>) still splices both */
    const char *rev_xml =
        "<aap_attributes><input_devices><key_codes/></input_devices>"
        "<subscription_list><navigation><subscribe>FALSE</subscribe></navigation></subscription_list>"
        "</aap_attributes>\n";
    write_file_str(g_xml_in, rev_xml);
    g_hud_on = 1;
    g_touch_on = 1;
    h = NULL;
    assert(aap_create_session(g_xml_in, NULL, cbs, &h) == 0);
    assert(strcmp(g_seen_xml, g_xml_out) == 0);
    read_file_str(g_xml_out, out, sizeof(out));
    assert(strstr(out, "<touch_screen>") != NULL);
    assert(strstr(out, "<cluster_type>ENUM</cluster_type>") != NULL);
    assert(aap_destroy_session(&h) == 0);
    write_file_str(g_xml_in, stock_xml);

    /* 5. Failed aap_create_session rolls back nav_cb cleanly */
    g_hud_on = 1;
    g_touch_on = 0;
    g_create_rc = -1;
    h = NULL;
    assert(aap_create_session(g_xml_in, NULL, cbs, &h) == -1);
    g_create_rc = 0;
}

static void test_nav_cb_lifecycle_coalescing_and_asan_road(void) {
    void *cbs[OC_AAP_CBS_WORDS];
    memset(cbs, 0, sizeof(cbs));
    cbs[10] = (void *)orig_nav_cb;
    cbs[18] = (void *)(uintptr_t)0x11223344u; /* user_ctx must stay untouched! */
    g_hud_on = 1;
    g_touch_on = 0;
    g_orig_nav_calls = 0;
    reset_recs();

    void *h = NULL;
    assert(aap_create_session(g_xml_in, NULL, cbs, &h) == 0);
    nav_cb_fn wrapped = (nav_cb_fn)g_captured_cbs[10];
    assert(wrapped != NULL && wrapped != orig_nav_cb);
    assert(g_captured_cbs[18] == (void *)(uintptr_t)0x11223344u);

    /* 1. NavStatus ACTIVE alone does not spam HUD before a turn arrives */
    t_nav_status_t st = { 0x0500u, 1u };
    wrapped(NULL, &st);
    assert(g_orig_nav_calls == 1);
    sleep_ms(30);
    assert(wait_recs(1, 10) == 0);

    /* 2. Turn with exact-size NON-NUL-terminated heap road (ASan catches any 1-byte overread!)
     *    paired quickly with Distance -> coalesced into 1 Msg1 + 1 Msg2 (no zero-distance flash!) */
    char *raw_road = (char *)malloc(7);
    assert(raw_road != NULL);
    memcpy(raw_road, "Main St", 7); /* NO NUL terminator! */
    t_nav_turn_t turn = { 0x0501u, raw_road, 7u, 1u, 4u, NULL, 0u, -1, -1 }; /* TURN LEFT */
    t_nav_dist_t dist = { 0x0502u, 643, 30, 400, 5u }; /* 0.4 mi */
    wrapped(NULL, &turn);
    free(raw_road); /* verify hud.c copied road synchronously and never retains pointer */
    wrapped(NULL, &dist);

    assert(wait_recs(2, 1000) == 2);
    assert(g_recs[0].kind == 1 && g_recs[0].maneuver == OC_HUD_ICON_TURN_LEFT &&
           g_recs[0].dist_tenths == 4u && g_recs[0].dist_unit == OC_HUD_UNIT_MI &&
           g_recs[0].sync_bit == 1u);
    assert(g_recs[1].kind == 2 && strcmp(g_recs[1].street, "Main St") == 0 &&
           g_recs[1].sync_bit == 1u);

    /* 3. Duplicate distance is deduplicated (zero extra D-Bus traffic) */
    wrapped(NULL, &dist);
    sleep_ms(40);
    assert(wait_recs(3, 10) == 2);

    /* 4. Distance update on same street sends ONLY Msg1 with same SyncBit=1 (no redundant Msg2) */
    t_nav_dist_t dist2 = { 0x0502u, 152, 10, 500000, 6u }; /* 500 ft */
    wrapped(NULL, &dist2);
    assert(wait_recs(3, 1000) == 3);
    assert(g_recs[2].kind == 1 && g_recs[2].maneuver == OC_HUD_ICON_TURN_LEFT &&
           g_recs[2].dist_tenths == 5000u && g_recs[2].dist_unit == OC_HUD_UNIT_FT &&
           g_recs[2].sync_bit == 1u);

    /* 5. Street name changes cycle SyncBit 2..7 -> wraps back to 1 (never 0 while non-empty) */
    const char *streets[7] = { "2nd Ave", "3rd Ave", "4th Ave", "5th Ave", "6th Ave", "7th Ave", "8th Ave" };
    uint8_t expect_sync[7] = { 2u, 3u, 4u, 5u, 6u, 7u, 1u };
    int base = 3;
    for (int i = 0; i < 7; ++i) {
        t_nav_turn_t nt = { 0x0501u, streets[i], (uint32_t)strlen(streets[i]), 2u, 4u, NULL, 0u, -1, -1 };
        t_nav_dist_t nd = { 0x0502u, 300, 15, 300000, 1u };
        wrapped(NULL, &nt);
        wrapped(NULL, &nd);
        assert(wait_recs(base + 2, 1000) == base + 2);
        assert(g_recs[base].kind == 1 && g_recs[base].sync_bit == expect_sync[i]);
        assert(g_recs[base + 1].kind == 2 && strcmp(g_recs[base + 1].street, streets[i]) == 0 &&
               g_recs[base + 1].sync_bit == expect_sync[i]);
        base += 2;
    }

    /* 6. Turn with NO paired distance flushes after 50 ms coalescing timeout */
    t_nav_turn_t solo = { 0x0501u, "Solo Way", 8u, 2u, 17u, NULL, 0u, -1, -1 }; /* DEST_RIGHT */
    wrapped(NULL, &solo);
    assert(wait_recs(base + 2, 1000) == base + 2);
    assert(g_recs[base].kind == 1 && g_recs[base].maneuver == OC_HUD_ICON_DEST_RIGHT &&
           g_recs[base].dist_tenths == 0u && g_recs[base].dist_unit == OC_HUD_UNIT_NONE &&
           g_recs[base].sync_bit == 2u);
    assert(g_recs[base + 1].kind == 2 && strcmp(g_recs[base + 1].street, "Solo Way") == 0);
    base += 2;

    /* 7. NavStatus INACTIVE clears HUD once (0, 0, 0, 0, 0, 0 + empty Msg2) */
    t_nav_status_t stop_st = { 0x0500u, 2u };
    wrapped(NULL, &stop_st);
    assert(wait_recs(base + 2, 1000) == base + 2);
    assert(g_recs[base].kind == 1 && g_recs[base].maneuver == 0u &&
           g_recs[base].dist_tenths == 0u && g_recs[base].dist_unit == 0u &&
           g_recs[base].sync_bit == 0u);
    assert(g_recs[base + 1].kind == 2 && g_recs[base + 1].street[0] == '\0' &&
           g_recs[base + 1].sync_bit == 0u);
    base += 2;

    /* 8. Second INACTIVE does not spam duplicate clears */
    wrapped(NULL, &stop_st);
    sleep_ms(40);
    assert(wait_recs(base + 1, 10) == base);

    /* 9. Wireless disconnect clears active HUD */
    t_nav_turn_t t_disc = { 0x0501u, "Elm St", 6u, 1u, 3u, NULL, 0u, -1, -1 };
    t_nav_dist_t d_disc = { 0x0502u, 200, 10, 200000, 1u };
    wrapped(NULL, &t_disc);
    wrapped(NULL, &d_disc);
    assert(wait_recs(base + 2, 1000) == base + 2);
    base += 2;
    oc_aa_hud_on_disconnect();
    assert(wait_recs(base + 2, 1000) == base + 2);
    assert(g_recs[base].kind == 1 && g_recs[base].maneuver == 0u && g_recs[base].sync_bit == 0u);
    base += 2;

    /* 10. aap_stop_session clears active HUD */
    wrapped(NULL, &t_disc);
    wrapped(NULL, &d_disc);
    assert(wait_recs(base + 2, 1000) == base + 2);
    base += 2;
    assert(aap_stop_session(&h) == 0);
    assert(wait_recs(base + 2, 1000) == base + 2);
    assert(g_recs[base].kind == 1 && g_recs[base].maneuver == 0u && g_recs[base].sync_bit == 0u);
    base += 2;

    /* 11. Overlong (>63 B) non-NUL road truncates cleanly at 63 chars under ASan */
    char *long_road = (char *)malloc(100);
    assert(long_road != NULL);
    memset(long_road, 'A', 100);
    t_nav_turn_t t_long = { 0x0501u, long_road, 100u, 2u, 4u, NULL, 0u, -1, -1 };
    wrapped(NULL, &t_long);
    free(long_road);
    wrapped(NULL, &d_disc);
    assert(wait_recs(base + 2, 1000) == base + 2);
    assert(g_recs[base + 1].kind == 2 && strlen(g_recs[base + 1].street) == OC_HUD_STREET_CAP - 1u);
    base += 2;

    /* 12. aap_destroy_session clears HUD synchronously before returning */
    assert(aap_destroy_session(&h) == 0);
    assert(g_rec_count == base + 2);
    assert(g_recs[base].kind == 1 && g_recs[base].maneuver == 0u && g_recs[base].sync_bit == 0u);
    assert(g_recs[base + 1].kind == 2 && g_recs[base + 1].street[0] == '\0');
}

static void orig_status_cb(void *ctx, uint32_t st) { (void)ctx; (void)st; }
static int g_other_nav_calls = 0;
static void other_nav_cb(void *ctx, const void *data) {
    (void)ctx; (void)data;
    ++g_other_nav_calls;
}

static void test_combined_wireless_hud_wrap_and_rollback(void) {
    void *cbs[OC_AAP_CBS_WORDS];
    memset(cbs, 0, sizeof(cbs));
    cbs[0] = (void *)orig_status_cb;
    cbs[10] = (void *)orig_nav_cb;
    cbs[18] = (void *)(uintptr_t)0x55667788u;

    g_wireless_wrap_on = 1;
    g_wireless_saved_cb = (void *)(uintptr_t)0x1111u;
    g_wireless_restore_calls = 0;
    g_wireless_restored_val = NULL;
    g_hud_on = 1;
    g_touch_on = 0;

    /* Both wireless (slot 0) and HUD (slot 10) wrap in-place on cbs_buf; slot 18 preserved */
    void *h = NULL;
    assert(aap_create_session(g_xml_in, NULL, cbs, &h) == 0);
    assert(g_captured_cbs[0] == (void *)mock_wireless_status_cb);
    nav_cb_fn wrapped_nav = (nav_cb_fn)g_captured_cbs[10];
    assert(wrapped_nav != NULL && wrapped_nav != orig_nav_cb);
    assert(g_captured_cbs[18] == (void *)(uintptr_t)0x55667788u);

    /* Failed aap_create_session with distinct cbs[10] rolls back BOTH wireless and HUD callbacks */
    void *cbs_fail[OC_AAP_CBS_WORDS];
    memcpy(cbs_fail, cbs, sizeof(cbs_fail));
    cbs_fail[10] = (void *)other_nav_cb;
    void *prev_w = g_wireless_saved_cb;
    g_wireless_restore_calls = 0;
    g_create_rc = -1;
    void *h_fail = NULL;
    assert(aap_create_session(g_xml_in, NULL, cbs_fail, &h_fail) == -1);
    assert(g_wireless_restore_calls == 1);
    assert(g_wireless_restored_val == prev_w);
    g_create_rc = 0;
    g_wireless_wrap_on = 0;

    int prev_orig_calls = g_orig_nav_calls;
    g_other_nav_calls = 0;
    wrapped_nav(NULL, NULL);
    assert(g_orig_nav_calls == prev_orig_calls + 1);
    assert(g_other_nav_calls == 0);
    assert(aap_destroy_session(&h) == 0);
}

static void test_retry_backoff_partial_emit_and_edge_cases(void) {
    void *cbs[OC_AAP_CBS_WORDS];
    memset(cbs, 0, sizeof(cbs));
    cbs[10] = (void *)orig_nav_cb;
    g_hud_on = 1;
    g_touch_on = 0;
    reset_recs();

    void *h = NULL;
    assert(aap_create_session(g_xml_in, NULL, cbs, &h) == 0);
    nav_cb_fn wrapped = (nav_cb_fn)g_captured_cbs[10];

    /* 1. g_fail_msg1=1 triggers backoff retry without advancing SyncBit past 1 */
    pthread_mutex_lock(&g_rec_mu);
    g_fail_msg1 = 1;
    pthread_mutex_unlock(&g_rec_mu);
    t_nav_turn_t t1 = { 0x0501u, "Retry Rd", 8u, 1u, 4u, NULL, 0u, -1, -1 };
    t_nav_dist_t d1 = { 0x0502u, 400, 20, 400000, 1u };
    wrapped(NULL, &t1);
    wrapped(NULL, &d1);
    assert(wait_recs(2, 1000) == 2);
    assert(g_recs[0].kind == 1 && g_recs[0].maneuver == OC_HUD_ICON_TURN_LEFT &&
           g_recs[0].sync_bit == 1u);
    assert(g_recs[1].kind == 2 && strcmp(g_recs[1].street, "Retry Rd") == 0 &&
           g_recs[1].sync_bit == 1u);

    /* 2. Non-empty -> empty street clears street with SyncBit=0 + Msg2("", 0) */
    t_nav_turn_t t_empty = { 0x0501u, "", 0u, 2u, 4u, NULL, 0u, -1, -1 };
    wrapped(NULL, &t_empty);
    wrapped(NULL, &d1);
    assert(wait_recs(4, 1000) == 4);
    assert(g_recs[2].kind == 1 && g_recs[2].maneuver == OC_HUD_ICON_TURN_RIGHT &&
           g_recs[2].sync_bit == 0u);
    assert(g_recs[3].kind == 2 && g_recs[3].street[0] == '\0' && g_recs[3].sync_bit == 0u);

    /* 3. Handle mismatch on stop/destroy must NOT clear or stop active session */
    void *other = (void *)(uintptr_t)0xDEADBEEFu;
    assert(aap_stop_session(&other) == 0);
    assert(aap_destroy_session(&other) == 0);
    sleep_ms(30);
    assert(wait_recs(5, 10) == 4);

    /* 4. Re-create session without prior destroy cleanly clears old HUD and restarts */
    void *h2 = NULL;
    assert(aap_create_session(g_xml_in, NULL, cbs, &h2) == 0);
    assert(wait_recs(6, 1000) == 6);
    assert(g_recs[4].kind == 1 && g_recs[4].maneuver == 0u && g_recs[4].sync_bit == 0u);
    assert(g_recs[5].kind == 2 && g_recs[5].street[0] == '\0');
    wrapped = (nav_cb_fn)g_captured_cbs[10];

    /* 5. M3: Initial 0x0502 ahead of first 0x0501 preserves distance immediately;
     *    subsequent 0x0501 (had_turn == 1) still drops stale distance and coalesces. */
    t_nav_status_t st_act = { 0x0500u, 1u };
    wrapped(NULL, &st_act);
    wrapped(NULL, &d1);
    sleep_ms(20);
    assert(wait_recs(7, 10) == 6);
    wrapped(NULL, &t1);
    assert(wait_recs(8, 1000) == 8);
    assert(g_recs[6].kind == 1 && g_recs[6].maneuver == OC_HUD_ICON_TURN_LEFT &&
           g_recs[6].dist_tenths == 4000u && g_recs[6].dist_unit == OC_HUD_UNIT_M &&
           g_recs[6].sync_bit == 1u);
    assert(g_recs[7].kind == 2 && strcmp(g_recs[7].street, "Retry Rd") == 0);
    /* Subsequent turn without paired 0x0502 clears stale 400 m and flushes after coalesce */
    t_nav_turn_t t2 = { 0x0501u, "Second Rd", 9u, 2u, 4u, NULL, 0u, -1, -1 };
    wrapped(NULL, &t2);
    assert(wait_recs(10, 1000) == 10);
    assert(g_recs[8].kind == 1 && g_recs[8].maneuver == OC_HUD_ICON_TURN_RIGHT &&
           g_recs[8].dist_tenths == 0u && g_recs[8].dist_unit == OC_HUD_UNIT_NONE &&
           g_recs[8].sync_bit == 2u);
    assert(g_recs[9].kind == 2 && strcmp(g_recs[9].street, "Second Rd") == 0);
    assert(aap_destroy_session(&h2) == 0);
    assert(g_rec_count == 12);

    /* 6. Partial emit failure on FIRST maneuver (msg1 succeeds, msg2 fails):
     *    immediate aap_destroy_session BEFORE retry expires MUST still emit zero-clear! */
    reset_recs();
    void *h3 = NULL;
    assert(aap_create_session(g_xml_in, NULL, cbs, &h3) == 0);
    wrapped = (nav_cb_fn)g_captured_cbs[10];
    pthread_mutex_lock(&g_rec_mu);
    g_fail_msg2 = 1;
    pthread_mutex_unlock(&g_rec_mu);
    wrapped(NULL, &t1);
    wrapped(NULL, &d1);
    assert(wait_recs(1, 1000) == 1); /* msg1 succeeded, msg2 failed */
    assert(g_recs[0].kind == 1 && g_recs[0].maneuver == OC_HUD_ICON_TURN_LEFT);
    assert(aap_destroy_session(&h3) == 0);
    assert(g_rec_count == 3);
    assert(g_recs[1].kind == 1 && g_recs[1].maneuver == 0u && g_recs[1].sync_bit == 0u);
    assert(g_recs[2].kind == 2 && g_recs[2].street[0] == '\0' && g_recs[2].sync_bit == 0u);

    /* 7. Partial emit failure followed by NavStatus(INACTIVE) clears once retry expires */
    reset_recs();
    void *h4 = NULL;
    assert(aap_create_session(g_xml_in, NULL, cbs, &h4) == 0);
    wrapped = (nav_cb_fn)g_captured_cbs[10];
    pthread_mutex_lock(&g_rec_mu);
    g_fail_msg2 = 1;
    pthread_mutex_unlock(&g_rec_mu);
    wrapped(NULL, &t1);
    wrapped(NULL, &d1);
    assert(wait_recs(1, 1000) == 1);
    t_nav_status_t st_off = { 0x0500u, 2u };
    wrapped(NULL, &st_off);
    assert(wait_recs(3, 1000) == 3);
    assert(g_recs[1].kind == 1 && g_recs[1].maneuver == 0u && g_recs[1].sync_bit == 0u);
    assert(g_recs[2].kind == 2 && g_recs[2].street[0] == '\0' && g_recs[2].sync_bit == 0u);

    /* 8. All-zero turn (UNKNOWN + empty street + no dist) followed by INACTIVE resets has_sent */
    t_nav_turn_t t_zero = { 0x0501u, "", 0u, 3u, 0u, NULL, 0u, -1, -1 };
    wrapped(NULL, &t_zero);
    assert(wait_recs(5, 1000) == 5);
    wrapped(NULL, &st_off);
    sleep_ms(30);
    assert(aap_destroy_session(&h4) == 0);
    assert(g_rec_count == 5); /* already zero on HUD -> no redundant teardown clear */

    /* 9. Regression (R2 Finding #1): emit(A) ok -> emit(B) fail_msg1 -> revert to A
     *    must clear retry_pending on dedup hit and go idle (no 1000 Hz busy-spin). */
    reset_recs();
    void *h5 = NULL;
    assert(aap_create_session(g_xml_in, NULL, cbs, &h5) == 0);
    wrapped = (nav_cb_fn)g_captured_cbs[10];
    t_nav_dist_t d_a = { 0x0502u, 152, 10, 500000, 6u }; /* 500 ft */
    t_nav_dist_t d_b = { 0x0502u, 122, 8, 400000, 6u };  /* 400 ft */
    wrapped(NULL, &t1);
    wrapped(NULL, &d_a);
    assert(wait_recs(2, 1000) == 2);
    pthread_mutex_lock(&g_rec_mu);
    g_fail_msg1 = 1;
    pthread_mutex_unlock(&g_rec_mu);
    wrapped(NULL, &d_b);
    sleep_ms(20); /* d_b failed msg1 -> retry_pending=1, last_valid=1 (last_sent=A) */
    wrapped(NULL, &d_a); /* revert to A -> hits dedup, MUST clear retry_pending */
    sleep_ms(120); /* past OC_HUD_RECONNECT_MS (80 ms) */
    uint32_t iters_before = oc_test_hud_worker_iters();
    sleep_ms(120);
    uint32_t iters_after = oc_test_hud_worker_iters();
    assert(iters_after - iters_before <= 2u); /* idle in poll(-1), NOT spinning at 1000 Hz */
    assert(g_rec_count == 2); /* zero extra sends */
    assert(aap_destroy_session(&h5) == 0);
}

static uint32_t parse_diag_u32(const char *buf, const char *key) {
    const char *p = strstr(buf, key);
    assert(p != NULL);
    p += strlen(key);
    uint32_t val = 0u;
    assert(*p >= '0' && *p <= '9');
    while (*p >= '0' && *p <= '9') {
        val = val * 10u + (uint32_t)(*p - '0');
        ++p;
    }
    return val;
}

static int wait_diag_contains(const char *path, uint32_t min_writes, const char *needle,
                              char *buf, size_t cap, int timeout_ms) {
    uint32_t waited = 0u;
    for (;;) {
        uint32_t w = oc_test_hud_diag_writes();
        if (w >= min_writes && access(path, F_OK) == 0) {
            read_file_str(path, buf, cap);
            if (!needle || strstr(buf, needle) != NULL) return 1;
        }
        if (waited >= (uint32_t)timeout_ms) return 0;
        sleep_ms(2);
        waited += 2u;
    }
}

static void test_l2_d1_d3_atomic_diag_throttle_and_teardown(const char *dir) {
    char max_buf[512];
    size_t max_len = oc_test_hud_format_max(max_buf);
    assert(max_len > 0u && max_len <= 511u);
    assert(max_buf[max_len - 1u] == '\n');
    assert(strstr(max_buf, "sync=4294967295 ts_ms=4294967295\n") != NULL);

    char diag_path[256];
    char diag_tmp[256];
    char diag_buf[1024];
    snprintf(diag_path, sizeof(diag_path), "%s/hud-aa.diag", dir);
    snprintf(diag_tmp, sizeof(diag_tmp), "%s/hud-aa.diag.tmp", dir);
    oc_test_hud_set_diag_paths(diag_path, diag_tmp);

    void *cbs[OC_AAP_CBS_WORDS];
    memset(cbs, 0, sizeof(cbs));
    cbs[10] = (void *)orig_nav_cb;
    g_hud_on = 1;
    g_touch_on = 0;
    reset_recs();

    /* 1. Early wrap/create failure flushes atomic hud-aa.diag immediately */
    g_create_rc = -1;
    void *h_fail = NULL;
    assert(aap_create_session(g_xml_in, NULL, cbs, &h_fail) == -1);
    g_create_rc = 0;
    assert(access(diag_path, F_OK) == 0);
    assert(access(diag_tmp, F_OK) != 0);
    read_file_str(diag_path, diag_buf, sizeof(diag_buf));
    assert(strstr(diag_buf, "en=1 wrap=") != NULL);
    uint32_t ts_first = parse_diag_u32(diag_buf, "ts_ms=");
    assert(ts_first > 0u);

    /* 2. D1: hdbus_flush_bounded inspects BYTE/UINT32/INT32/ERROR and ignores SIGNAL/empty/'s' */
    DBusConnection fake_conn = { 1, -1, 0 };
    dbus_mock_reset();
    dbus_mock_push(4, 0, 0u, 0u, 0);               /* SIGNAL -> ignored */
    dbus_mock_push(2, (int)'y', 100u, 0u, 0);      /* METHOD_RETURN byte 100 (VBS_OK) */
    dbus_mock_push(2, 0, 0u, 0u, 0);               /* empty METHOD_RETURN -> ignored */
    dbus_mock_push(2, (int)'s', 0u, 0u, 0);        /* non-integer METHOD_RETURN -> ignored */
    dbus_mock_push(2, (int)'y', 7u, 0u, 0);        /* non-100 -> vbs_rc=7, vbs_rc_err=1 */
    dbus_mock_push(3, 0, 0u, 0u, 0);               /* ERROR -> vbs_derr=1 */
    dbus_mock_push(2, (int)'y', 0u, 0u, 0);        /* non-100 -> vbs_rc=0, vbs_rc_err=2 */
    dbus_mock_push(3, 0, 0u, 0u, 0);               /* ERROR -> vbs_derr=2 */
    assert(oc_test_hud_flush_bounded(&fake_conn, 50) == 1);
    assert(g_dbus_unrefs == 8);
    oc_test_hud_diag_write();
    assert(access(diag_tmp, F_OK) != 0);
    read_file_str(diag_path, diag_buf, sizeof(diag_buf));
    assert(strstr(diag_buf, "vbs_derr=2 vbs_rc=0 vbs_rc_err=2") != NULL);

    /* UINT32 ('u') ok & >255 clamping */
    dbus_mock_reset();
    dbus_mock_push(2, (int)'u', 0u, 100u, 0);      /* UINT32 100 -> vbs_rc=100, vbs_rc_err=2 */
    dbus_mock_push(2, (int)'u', 0u, 500u, 0);      /* UINT32 >255 -> clamped 255, vbs_rc_err=3 */
    assert(oc_test_hud_flush_bounded(&fake_conn, 50) == 1);
    assert(g_dbus_unrefs == 2);
    oc_test_hud_diag_write();
    read_file_str(diag_path, diag_buf, sizeof(diag_buf));
    assert(strstr(diag_buf, "vbs_derr=2 vbs_rc=255 vbs_rc_err=3") != NULL);

    /* INT32 ('i') ok, <0 clamping, >255 clamping, valid non-100, and trailing 's' ignored */
    dbus_mock_reset();
    dbus_mock_push(2, (int)'i', 0u, 0u, 100);      /* INT32 100 -> vbs_rc=100, vbs_rc_err=3 */
    assert(oc_test_hud_flush_bounded(&fake_conn, 50) == 1);
    oc_test_hud_diag_write();
    read_file_str(diag_path, diag_buf, sizeof(diag_buf));
    assert(strstr(diag_buf, "vbs_derr=2 vbs_rc=100 vbs_rc_err=3") != NULL);

    dbus_mock_reset();
    dbus_mock_push(2, (int)'i', 0u, 0u, -5);       /* INT32 <0 -> clamped 255, vbs_rc_err=4 */
    assert(oc_test_hud_flush_bounded(&fake_conn, 50) == 1);
    oc_test_hud_diag_write();
    read_file_str(diag_path, diag_buf, sizeof(diag_buf));
    assert(strstr(diag_buf, "vbs_derr=2 vbs_rc=255 vbs_rc_err=4") != NULL);

    dbus_mock_reset();
    dbus_mock_push(2, (int)'i', 0u, 0u, 300);      /* INT32 >255 -> clamped 255, vbs_rc_err=5 */
    dbus_mock_push(2, (int)'i', 0u, 0u, 42);       /* INT32 42 -> vbs_rc=42, vbs_rc_err=6 */
    dbus_mock_push(2, (int)'s', 0u, 0u, 0);        /* non-integer -> ignored, leaves vbs_rc=42 */
    assert(oc_test_hud_flush_bounded(&fake_conn, 50) == 1);
    assert(g_dbus_unrefs == 3);
    oc_test_hud_diag_write();
    read_file_str(diag_path, diag_buf, sizeof(diag_buf));
    assert(strstr(diag_buf, "vbs_derr=2 vbs_rc=42 vbs_rc_err=6") != NULL);

    DBusConnection dead_conn = { 0, -1, 0 };
    assert(oc_test_hud_flush_bounded(&dead_conn, 50) == 0);

    /* 3. D3 + L2 throttling: roundabout turn + rapid distance ticks */
    void *h = NULL;
    assert(aap_create_session(g_xml_in, NULL, cbs, &h) == 0);
    nav_cb_fn wrapped = (nav_cb_fn)g_captured_cbs[10];
    uint32_t w_turn = oc_test_hud_diag_writes();
    t_nav_status_t st_act = { 0x0500u, 1u };
    t_nav_turn_t tn = { 0x0501u, "Oak Ave", 7u, 2u, 13u, NULL, 0u, 270, 3 };
    t_nav_dist_t ds = { 0x0502u, 250, 15, 250000, 1u };
    wrapped(NULL, &st_act);
    wrapped(NULL, &tn);
    wrapped(NULL, &ds);
    assert(wait_recs(2, 1000) == 2);
    assert(wait_diag_contains(diag_path, w_turn + 1u, "icon=46 dist=2500 unit=1 sync=1", diag_buf,
                              sizeof(diag_buf), 1000));
    assert(access(diag_tmp, F_OK) != 0);
    assert(strstr(diag_buf, "turn_ev=13 side=2 angle=270 num=3 road_len=7 ") != NULL);
    assert(strstr(diag_buf, "dist_m=250 dist_e3=250000 aa_unit=1") != NULL);

    uint32_t writes_before = oc_test_hud_diag_writes();
    for (int i = 0; i < 5; ++i) {
        t_nav_dist_t tick = { 0x0502u, 240 - i * 10, 10, (240 - i * 10) * 1000, 1u };
        wrapped(NULL, &tick);
        assert(wait_recs(2 + i + 1, 1000) == 2 + i + 1);
    }
    uint32_t writes_after_burst = oc_test_hud_diag_writes();
    assert(writes_after_burst - writes_before <= 1u); /* throttled! */
    assert(wait_diag_contains(diag_path, writes_before + 1u, "dist=2000 unit=1 ", diag_buf,
                              sizeof(diag_buf), 1000));

    /* Regression: 1.2 mi -> 1.0 mi (-2 dist_tenths drop alongside +1 ev_dist +1 vbs_ok)
     * must NOT cancel out in tick change detection; delayed .diag flush must land! */
    uint32_t w_mi = oc_test_hud_diag_writes();
    t_nav_dist_t ds_12 = { 0x0502u, 1931, 60, 1200, 5u }; /* 1.2 mi -> dist=12 unit=2 */
    wrapped(NULL, &ds_12);
    assert(wait_recs(8, 1000) == 8);
    assert(wait_diag_contains(diag_path, w_mi + 1u, "dist=12 unit=2 ", diag_buf, sizeof(diag_buf),
                              1000));

    uint32_t w_drop = oc_test_hud_diag_writes();
    t_nav_dist_t ds_10 = { 0x0502u, 1609, 50, 1000, 5u }; /* 1.0 mi -> dist=10 unit=2 */
    wrapped(NULL, &ds_10);
    assert(wait_recs(9, 1000) == 9);
    assert(wait_diag_contains(diag_path, w_drop + 1u, "dist=10 unit=2 ", diag_buf, sizeof(diag_buf),
                              1000));

    /* 4. Post-loop teardown zero-clear flushes atomic hud-aa.diag before returning */
    assert(aap_destroy_session(&h) == 0);
    assert(access(diag_tmp, F_OK) != 0);
    read_file_str(diag_path, diag_buf, sizeof(diag_buf));
    assert(strstr(diag_buf, "icon=0 dist=0 unit=0 sync=0") != NULL);
    uint32_t ts_last = parse_diag_u32(diag_buf, "ts_ms=");
    assert(ts_last > 0u);
    assert((int32_t)(ts_last - ts_first) >= 0);

    oc_test_hud_set_diag_paths(NULL, NULL);
}

int main(int argc, char **argv) {
    assert(argc == 2);
    test_turn_and_distance_mapping();
    test_utf8_and_control_sanitization();
    test_xml_splicing_matrix(argv[1]);
    test_nav_cb_lifecycle_coalescing_and_asan_road();
    test_combined_wireless_hud_wrap_and_rollback();
    test_retry_backoff_partial_emit_and_edge_cases();
    test_l2_d1_d3_atomic_diag_throttle_and_teardown(argv[1]);
    puts("AA HUD host tests PASSED");
    return 0;
}
""",
            encoding="utf-8",
        )
        exe = self.folder / "test_aa_hud"
        subprocess.run(
            [
                "clang",
                "-O1",
                "-g",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-fsanitize=address,undefined",
                "-DOC_AA_TOUCH_HOST_TEST",
                "-DOC_AA_WIRELESS_HOST_TEST",
                "-DOC_AA_HUD_HOST_TEST",
                "-DOC_HUD_RECONNECT_MS=80u",
                "-DOC_HUD_DIAG_THROTTLE_MS=250u",
                f"-I{ROOT / 'cmu/features/aa'}",
                str(harness),
                str(ROOT / "cmu/features/aa/hud.c"),
                str(ROOT / "cmu/features/aa/touch.c"),
                "-pthread",
                "-o",
                str(exe),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
        res = subprocess.run(
            [str(exe), str(self.folder)],
            check=True,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertIn("AA HUD host tests PASSED", res.stdout)


if __name__ == "__main__":
    unittest.main()

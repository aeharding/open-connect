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

/* Public symbols exported by touch.c */
extern int aap_create_session(const char *xml, void *a1, void *cbs, void *handle_out);
extern int aap_stop_session(void *handle);
extern int aap_destroy_session(void *handle);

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

int main(int argc, char **argv) {
    assert(argc == 2);
    test_turn_and_distance_mapping();
    test_xml_splicing_matrix(argv[1]);
    test_nav_cb_lifecycle_coalescing_and_asan_road();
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
                "-DOC_AA_HUD_HOST_TEST",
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

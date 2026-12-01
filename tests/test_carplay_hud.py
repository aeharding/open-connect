"""ASan/UBSan host behavioral tests for Apple CarPlay HUD navigation (carplay/hud.c)."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class CarPlayHudNavigation(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name).resolve()

    @unittest.skipUnless(shutil.which("clang"), "clang required")
    def test_host_mapping_distance_parser_cache_lifecycle_and_recovery(self):
        harness = self.folder / "harness.c"
        harness.write_text(
            r"""
#define _POSIX_C_SOURCE 200809L
#include <assert.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include "../hud/vbs-hud.h"

/* Exposed under OC_CARPLAY_HUD_HOST_TEST by carplay/hud.c */
extern uint32_t oc_test_cp_hud_map_maneuver(uint32_t maneuver_type, uint32_t drive_side,
                                            int has_exit_angle, int16_t exit_angle);
extern void oc_test_cp_hud_map_distance(int has_meters, uint32_t dist_meters, int has_str,
                                        const char *str, uint16_t str_len, int has_units,
                                        uint32_t iap2_unit, uint16_t *tenths_out,
                                        uint8_t *unit_out);
extern uint32_t oc_test_cp_hud_worker_iters(void);

/* Public interposed DevMgr symbols exported by carplay/hud.c */
extern int eDevMgrRegisterMirroringCallback(void *proc_h, void *cbs, void *user_ctx);
extern int eDevMgrSessionStatusUpdate(void *proc_h, void *dev_h, const void *status);
extern int eDevMgrCloseDevice(void *proc_h, void *dev_h);
extern int eDevMgrDeRegisterProcess(void *proc_h, uint32_t type);

typedef void (*nav_cb_fn)(void *proc_h, void *dev_h, void *user_ctx, const void *data);

/* Mirror exact ARMv7 ABI structs verified in carplay/hud.c */
typedef struct {
    uint32_t session_type;
    uint32_t event;
    uint32_t reserved;
    uint32_t info;
} t_session_status_t;

typedef struct {
    uint32_t valid_info;
    uint16_t component_id;
    uint16_t index;
    char maneuver_desc[256];
    uint16_t maneuver_desc_len;
    uint16_t _pad0;
    uint32_t maneuver_type;
    char after_road[256];
    uint16_t after_road_len;
    uint16_t _pad1;
    uint32_t dist_between;
    char dist_between_str[256];
    uint16_t dist_between_str_len;
    uint16_t _pad2;
    uint32_t dist_between_units;
    uint32_t drive_side;
    uint32_t junction_type;
    int16_t junction_angle;
    int16_t exit_angle;
} t_maneuver_t;

typedef struct {
    uint32_t valid_info;
    uint16_t component_id;
    uint16_t _pad0;
    uint32_t route_state;
    uint32_t maneuver_state;
    char curr_road[256];
    uint16_t curr_road_len;
    char dest_name[256];
    uint16_t dest_name_len;
    uint32_t est_time_of_arr[2];
    uint32_t time_remain[2];
    uint32_t dist_remain;
    char dist_remain_str[256];
    uint16_t dist_remain_str_len;
    uint16_t _pad1;
    uint32_t dist_remain_units;
    uint32_t dist_to_next;
    char dist_to_next_str[256];
    uint16_t dist_to_next_str_len;
    uint16_t _pad2;
    uint32_t dist_to_next_units;
    uint16_t maneuver_list[255];
    uint16_t maneuver_list_count;
    uint16_t maneuver_count;
    uint8_t visible_in_app;
    uint8_t _pad3;
} t_guidance_t;

_Static_assert(sizeof(t_maneuver_t) == 812u, "t_maneuver_t size");
_Static_assert(sizeof(t_guidance_t) == 1600u, "t_guidance_t size");

static int g_hud_on = 1;
static int g_reg_rc = 1;
static void *g_captured_cbs[13];
static void *g_captured_ctx = NULL;

static pthread_mutex_t g_mu = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t g_cv = PTHREAD_COND_INITIALIZER;

static int g_start_calls = 0;
static int g_stop_calls = 0;
static int g_start_fail_count = 0;
static uint32_t g_last_comp_id = 0u;
static int g_close_calls = 0;
static int g_dereg_calls = 0;
static void *g_closed_dev = NULL;
static int g_used_closed_dev = 0;

typedef struct {
    int kind; /* 1 = Msg1, 2 = Msg2 */
    uint32_t maneuver;
    uint16_t dist_tenths;
    uint8_t dist_unit;
    uint8_t sync_bit;
    char street[OC_HUD_STREET_CAP];
} hud_rec_t;

static hud_rec_t g_recs[128];
static int g_rec_count = 0;
static int g_fail_msg1 = 0;
static int g_fail_msg2 = 0;
static int g_msg1_failures_seen = 0;

int mock_cp_hud_enabled(void) { return g_hud_on; }

int mock_devmgr_register_mirroring(void *proc_h, void *cbs, void *user_ctx) {
    (void)proc_h;
    memset(g_captured_cbs, 0, sizeof(g_captured_cbs));
    if (cbs) memcpy(g_captured_cbs, cbs, sizeof(g_captured_cbs));
    g_captured_ctx = user_ctx;
    return g_reg_rc;
}

int mock_devmgr_session_status(void *proc_h, void *dev_h, const void *status) {
    (void)proc_h; (void)dev_h; (void)status;
    return 1;
}

int mock_devmgr_close_device(void *proc_h, void *dev_h) {
    (void)proc_h;
    pthread_mutex_lock(&g_mu);
    ++g_close_calls;
    g_closed_dev = dev_h;
    pthread_cond_broadcast(&g_cv);
    pthread_mutex_unlock(&g_mu);
    return 1;
}

int mock_devmgr_deregister_process(void *proc_h, uint32_t type) {
    (void)proc_h; (void)type;
    pthread_mutex_lock(&g_mu);
    ++g_dereg_calls;
    pthread_mutex_unlock(&g_mu);
    return 1;
}

int mock_devmgr_start_navi(void *proc_h, void *dev_h, uint32_t comp_id) {
    (void)proc_h;
    pthread_mutex_lock(&g_mu);
    if (dev_h && dev_h == g_closed_dev) g_used_closed_dev = 1;
    ++g_start_calls;
    g_last_comp_id = comp_id;
    int rc = 1;
    if (g_start_fail_count > 0) {
        --g_start_fail_count;
        rc = 0;
    }
    pthread_cond_broadcast(&g_cv);
    pthread_mutex_unlock(&g_mu);
    return rc;
}

int mock_devmgr_stop_navi(void *proc_h, void *dev_h, uint32_t comp_id) {
    (void)proc_h;
    pthread_mutex_lock(&g_mu);
    if (dev_h && dev_h == g_closed_dev) g_used_closed_dev = 1;
    ++g_stop_calls;
    g_last_comp_id = comp_id;
    pthread_cond_broadcast(&g_cv);
    pthread_mutex_unlock(&g_mu);
    return 1;
}

int mock_cp_hud_send_msg1(uint32_t maneuver, uint16_t dist_tenths, uint8_t dist_unit,
                          uint16_t speed_limit, uint8_t speed_unit, uint8_t sync_bit) {
    (void)speed_limit; (void)speed_unit;
    pthread_mutex_lock(&g_mu);
    if (g_fail_msg1 > 0) {
        --g_fail_msg1;
        ++g_msg1_failures_seen;
        pthread_cond_broadcast(&g_cv);
        pthread_mutex_unlock(&g_mu);
        return 0;
    }
    assert(g_rec_count < 128);
    hud_rec_t *r = &g_recs[g_rec_count++];
    memset(r, 0, sizeof(*r));
    r->kind = 1;
    r->maneuver = maneuver;
    r->dist_tenths = dist_tenths;
    r->dist_unit = dist_unit;
    r->sync_bit = sync_bit;
    pthread_cond_broadcast(&g_cv);
    pthread_mutex_unlock(&g_mu);
    return 1;
}

int mock_cp_hud_send_msg2(const char *street, uint8_t sync_bit) {
    pthread_mutex_lock(&g_mu);
    if (g_fail_msg2 > 0) {
        --g_fail_msg2;
        pthread_cond_broadcast(&g_cv);
        pthread_mutex_unlock(&g_mu);
        return 0;
    }
    assert(g_rec_count < 128);
    hud_rec_t *r = &g_recs[g_rec_count++];
    memset(r, 0, sizeof(*r));
    r->kind = 2;
    r->sync_bit = sync_bit;
    snprintf(r->street, sizeof(r->street), "%s", street ? street : "");
    pthread_cond_broadcast(&g_cv);
    pthread_mutex_unlock(&g_mu);
    return 1;
}

static void reset_mocks(void) {
    pthread_mutex_lock(&g_mu);
    g_rec_count = 0;
    g_fail_msg1 = 0;
    g_fail_msg2 = 0;
    g_msg1_failures_seen = 0;
    g_start_calls = 0;
    g_stop_calls = 0;
    g_start_fail_count = 0;
    g_last_comp_id = 0u;
    g_closed_dev = NULL;
    g_used_closed_dev = 0;
    pthread_mutex_unlock(&g_mu);
}

static struct timespec make_deadline(int timeout_ms) {
    struct timespec dl;
    clock_gettime(CLOCK_REALTIME, &dl);
    dl.tv_sec += timeout_ms / 1000;
    dl.tv_nsec += (long)(timeout_ms % 1000) * 1000000L;
    if (dl.tv_nsec >= 1000000000L) {
        dl.tv_sec += 1;
        dl.tv_nsec -= 1000000000L;
    }
    return dl;
}

static int wait_recs(int target, int timeout_ms) {
    struct timespec dl = make_deadline(timeout_ms);
    pthread_mutex_lock(&g_mu);
    while (g_rec_count < target) {
        if (pthread_cond_timedwait(&g_cv, &g_mu, &dl) != 0) break;
    }
    int n = g_rec_count;
    pthread_mutex_unlock(&g_mu);
    return n;
}

static int wait_start_calls(int target, int timeout_ms) {
    struct timespec dl = make_deadline(timeout_ms);
    pthread_mutex_lock(&g_mu);
    while (g_start_calls < target) {
        if (pthread_cond_timedwait(&g_cv, &g_mu, &dl) != 0) break;
    }
    int n = g_start_calls;
    pthread_mutex_unlock(&g_mu);
    return n;
}

static int wait_stop_calls(int target, int timeout_ms) {
    struct timespec dl = make_deadline(timeout_ms);
    pthread_mutex_lock(&g_mu);
    while (g_stop_calls < target) {
        if (pthread_cond_timedwait(&g_cv, &g_mu, &dl) != 0) break;
    }
    int n = g_stop_calls;
    pthread_mutex_unlock(&g_mu);
    return n;
}

static int wait_msg1_failures(int target, int timeout_ms) {
    struct timespec dl = make_deadline(timeout_ms);
    pthread_mutex_lock(&g_mu);
    while (g_msg1_failures_seen < target) {
        if (pthread_cond_timedwait(&g_cv, &g_mu, &dl) != 0) break;
    }
    int n = g_msg1_failures_seen;
    pthread_mutex_unlock(&g_mu);
    return n;
}

static void sleep_ms(int ms) {
    struct timespec ts = { ms / 1000, (long)(ms % 1000) * 1000000L };
    nanosleep(&ts, NULL);
}

static void test_maneuver_and_distance_mapping(void) {
    /* Core iAP2 ManeuverType 0..53 mappings */
    assert(oc_test_cp_hud_map_maneuver(0, 0, 0, 0) == OC_HUD_ICON_STRAIGHT);
    assert(oc_test_cp_hud_map_maneuver(1, 0, 0, 0) == OC_HUD_ICON_TURN_LEFT);
    assert(oc_test_cp_hud_map_maneuver(2, 0, 0, 0) == OC_HUD_ICON_TURN_RIGHT);
    assert(oc_test_cp_hud_map_maneuver(3, 0, 0, 0) == OC_HUD_ICON_STRAIGHT);
    assert(oc_test_cp_hud_map_maneuver(4, 0, 0, 0) == OC_HUD_ICON_UTURN_LEFT);
    assert(oc_test_cp_hud_map_maneuver(4, 1, 0, 0) == OC_HUD_ICON_UTURN_RIGHT);
    assert(oc_test_cp_hud_map_maneuver(5, 0, 0, 0) == OC_HUD_ICON_STRAIGHT);
    assert(oc_test_cp_hud_map_maneuver(8, 0, 0, 0) == OC_HUD_ICON_EXIT_HWY_RIGHT);
    assert(oc_test_cp_hud_map_maneuver(8, 1, 0, 0) == OC_HUD_ICON_EXIT_HWY_LEFT);
    assert(oc_test_cp_hud_map_maneuver(9, 0, 0, 0) == OC_HUD_ICON_ENTER_HWY);
    assert(oc_test_cp_hud_map_maneuver(10, 0, 0, 0) == OC_HUD_ICON_DEST);
    assert(oc_test_cp_hud_map_maneuver(12, 0, 0, 0) == OC_HUD_ICON_DEST);
    assert(oc_test_cp_hud_map_maneuver(13, 0, 0, 0) == OC_HUD_ICON_FORK_LEFT);
    assert(oc_test_cp_hud_map_maneuver(14, 0, 0, 0) == OC_HUD_ICON_FORK_RIGHT);
    assert(oc_test_cp_hud_map_maneuver(15, 0, 0, 0) == OC_HUD_ICON_FERRY_ENTER);
    assert(oc_test_cp_hud_map_maneuver(16, 0, 0, 0) == OC_HUD_ICON_FERRY_EXIT);
    assert(oc_test_cp_hud_map_maneuver(17, 0, 0, 0) == OC_HUD_ICON_FERRY_ENTER);
    assert(oc_test_cp_hud_map_maneuver(18, 0, 0, 0) == OC_HUD_ICON_UTURN_LEFT);
    assert(oc_test_cp_hud_map_maneuver(19, 0, 0, 0) == 37u + 0u);
    assert(oc_test_cp_hud_map_maneuver(19, 1, 0, 0) == 49u + 0u);
    assert(oc_test_cp_hud_map_maneuver(20, 0, 0, 0) == OC_HUD_ICON_TURN_LEFT);
    assert(oc_test_cp_hud_map_maneuver(21, 0, 0, 0) == OC_HUD_ICON_TURN_RIGHT);
    assert(oc_test_cp_hud_map_maneuver(22, 0, 0, 0) == OC_HUD_ICON_EXIT_HWY_LEFT);
    assert(oc_test_cp_hud_map_maneuver(23, 0, 0, 0) == OC_HUD_ICON_EXIT_HWY_RIGHT);
    assert(oc_test_cp_hud_map_maneuver(24, 0, 0, 0) == OC_HUD_ICON_DEST_LEFT);
    assert(oc_test_cp_hud_map_maneuver(25, 0, 0, 0) == OC_HUD_ICON_DEST_RIGHT);
    assert(oc_test_cp_hud_map_maneuver(47, 0, 0, 0) == OC_HUD_ICON_SHARP_LEFT);
    assert(oc_test_cp_hud_map_maneuver(48, 0, 0, 0) == OC_HUD_ICON_SHARP_RIGHT);
    assert(oc_test_cp_hud_map_maneuver(49, 0, 0, 0) == OC_HUD_ICON_SLIGHT_LEFT);
    assert(oc_test_cp_hud_map_maneuver(50, 0, 0, 0) == OC_HUD_ICON_SLIGHT_RIGHT);
    assert(oc_test_cp_hud_map_maneuver(51, 0, 0, 0) == OC_HUD_ICON_ENTER_HWY);
    assert(oc_test_cp_hud_map_maneuver(52, 0, 0, 0) == OC_HUD_ICON_ENTER_HWY_LEFT);
    assert(oc_test_cp_hud_map_maneuver(53, 0, 0, 0) == OC_HUD_ICON_ENTER_HWY_RIGHT);

    /* Roundabout exitAngle (-180..180, 0=straight, +right, -left) */
    assert(oc_test_cp_hud_map_maneuver(6, 0, 1, 90) == 37u + 3u);   /* RHT right (3h) */
    assert(oc_test_cp_hud_map_maneuver(6, 0, 1, 0) == 37u + 6u);    /* RHT straight (12h) */
    assert(oc_test_cp_hud_map_maneuver(6, 0, 1, -90) == 37u + 9u);  /* RHT left (9h) */
    assert(oc_test_cp_hud_map_maneuver(6, 0, 1, 180) == 37u + 0u);  /* RHT U-turn (6h) */
    assert(oc_test_cp_hud_map_maneuver(6, 0, 1, -180) == 37u + 0u); /* RHT U-turn (6h) */
    assert(oc_test_cp_hud_map_maneuver(6, 1, 1, -90) == 49u + 3u);  /* LHT left (9h) */
    assert(oc_test_cp_hud_map_maneuver(6, 1, 1, 0) == 49u + 6u);    /* LHT straight (12h) */
    assert(oc_test_cp_hud_map_maneuver(6, 1, 1, 90) == 49u + 9u);   /* LHT right (3h) */
    /* ROUNDABOUT_EXIT_1..4 fallback when exitAngle absent */
    assert(oc_test_cp_hud_map_maneuver(28, 0, 0, 0) == 37u + 3u);
    assert(oc_test_cp_hud_map_maneuver(29, 0, 0, 0) == 37u + 6u);
    assert(oc_test_cp_hud_map_maneuver(30, 0, 0, 0) == 37u + 9u);
    assert(oc_test_cp_hud_map_maneuver(31, 0, 0, 0) == 37u + 0u);

    /* Distance parser: US/UK/EU localized strings + rounding + thousands + meter fallback */
    uint16_t d = 0;
    uint8_t u = 0;
    oc_test_cp_hud_map_distance(1, 643, 1, "0.4", 3, 1, 1, &d, &u);
    assert(d == 4u && u == OC_HUD_UNIT_MI);
    oc_test_cp_hud_map_distance(1, 1250, 1, "1.25", 4, 1, 0, &d, &u);
    assert(d == 13u && u == OC_HUD_UNIT_KM);
    oc_test_cp_hud_map_distance(1, 152, 1, "500", 3, 1, 4, &d, &u);
    assert(d == 5000u && u == OC_HUD_UNIT_FT);
    oc_test_cp_hud_map_distance(1, 366, 1, "1,200", 5, 1, 4, &d, &u);
    assert(d == 12000u && u == OC_HUD_UNIT_FT);
    oc_test_cp_hud_map_distance(1, 800, 1, "0,8", 3, 1, 0, &d, &u);
    assert(d == 8u && u == OC_HUD_UNIT_KM);
    oc_test_cp_hud_map_distance(1, 1200, 1, "1.200", 5, 1, 2, &d, &u);
    assert(d == 12000u && u == OC_HUD_UNIT_M);
    oc_test_cp_hud_map_distance(1, 1234, 1, "1.234,5", 7, 1, 0, &d, &u);
    assert(d == 12345u && u == OC_HUD_UNIT_KM);
    oc_test_cp_hud_map_distance(1, 274, 1, "300", 3, 1, 3, &d, &u);
    assert(d == 3000u && u == OC_HUD_UNIT_YD);
    oc_test_cp_hud_map_distance(1, 99999, 1, "99999", 5, 1, 2, &d, &u);
    assert(d == 65535u && u == OC_HUD_UNIT_M);
    /* Fallback to dist_meters when string absent or non-numeric */
    oc_test_cp_hud_map_distance(1, 450, 0, NULL, 0, 0, 0, &d, &u);
    assert(d == 4500u && u == OC_HUD_UNIT_M);
    oc_test_cp_hud_map_distance(1, 1250, 1, "---", 3, 1, 1, &d, &u);
    assert(d == 13u && u == OC_HUD_UNIT_KM);
    oc_test_cp_hud_map_distance(1, 0xffffffffu, 0, NULL, 0, 0, 0, &d, &u);
    assert(d == 0u && u == OC_HUD_UNIT_NONE);
}

static int g_orig_g_calls = 0;
static int g_orig_m_calls = 0;
static void orig_guidance_cb(void *p, void *d, void *c, const void *data) {
    (void)p; (void)d; (void)c; (void)data;
    ++g_orig_g_calls;
}
static void orig_maneuver_cb(void *p, void *d, void *c, const void *data) {
    (void)p; (void)d; (void)c; (void)data;
    ++g_orig_m_calls;
}

static void test_lifecycle_cache_and_recovery(void) {
    void *proc = (void *)(uintptr_t)0x1000u;
    void *dev = (void *)(uintptr_t)0x2000u;
    void *ctx = (void *)(uintptr_t)0x3000u;

    void *cbs[13];
    memset(cbs, 0, sizeof(cbs));
    cbs[8] = (void *)orig_guidance_cb;
    cbs[9] = (void *)orig_maneuver_cb;

    /* 1. Disabled hud-nav passes through untouched */
    g_hud_on = 0;
    assert(eDevMgrRegisterMirroringCallback(proc, cbs, ctx) == 1);
    assert(g_captured_cbs[8] == (void *)orig_guidance_cb);
    assert(g_captured_cbs[9] == (void *)orig_maneuver_cb);
    assert(g_captured_ctx == ctx);

    /* 2. Enabled hud-nav wraps [8]/[9], rolls back on failure */
    g_hud_on = 1;
    g_reg_rc = 0;
    assert(eDevMgrRegisterMirroringCallback(proc, cbs, ctx) == 0);
    g_reg_rc = 1;
    reset_mocks();
    assert(eDevMgrRegisterMirroringCallback(proc, cbs, ctx) == 1);
    nav_cb_fn g_cb = (nav_cb_fn)g_captured_cbs[8];
    nav_cb_fn m_cb = (nav_cb_fn)g_captured_cbs[9];
    assert(g_cb != NULL && g_cb != orig_guidance_cb);
    assert(m_cb != NULL && m_cb != orig_maneuver_cb);

    /* 3. Session Started triggers async StartNaviRouteGuidenceUpdates(0x5555) with retry */
    pthread_mutex_lock(&g_mu);
    g_start_fail_count = 1;
    pthread_mutex_unlock(&g_mu);
    t_session_status_t st_start = { 0u, 2u, 1u, 0u };
    assert(eDevMgrSessionStatusUpdate(proc, dev, &st_start) == 1);
    assert(wait_start_calls(2, 1000) == 2);
    assert(g_last_comp_id == 0x5555u);

    /* 4. Maneuver arrives BEFORE Guidance (cached by index=1), then Guidance selects [1] */
    t_maneuver_t mn1;
    memset(&mn1, 0, sizeof(mn1));
    mn1.valid_info = (1u << 1) | (1u << 3) | (1u << 4);
    mn1.index = 1u;
    mn1.maneuver_type = 1u; /* LEFT_TURN */
    memcpy(mn1.after_road, "Main\r\n St", 9);
    mn1.after_road_len = 9u;
    m_cb(proc, dev, ctx, &mn1);
    assert(g_orig_m_calls == 1);
    sleep_ms(20);
    assert(wait_recs(1, 10) == 0);

    t_guidance_t rg1;
    memset(&rg1, 0, sizeof(rg1));
    rg1.valid_info = (1u << 1) | (1u << 10) | (1u << 11) | (1u << 12) | (1u << 13);
    rg1.route_state = 1u; /* RouteSet */
    rg1.dist_to_next = 643u;
    memcpy(rg1.dist_to_next_str, "0.4", 3);
    rg1.dist_to_next_str_len = 3u;
    rg1.dist_to_next_units = 1u; /* mi */
    rg1.maneuver_list[0] = 1u;
    rg1.maneuver_list_count = 1u;
    g_cb(proc, dev, ctx, &rg1);
    assert(g_orig_g_calls == 1);

    assert(wait_recs(2, 1000) == 2);
    assert(g_recs[0].kind == 1 && g_recs[0].maneuver == OC_HUD_ICON_TURN_LEFT &&
           g_recs[0].dist_tenths == 4u && g_recs[0].dist_unit == OC_HUD_UNIT_MI &&
           g_recs[0].sync_bit == 1u);
    assert(g_recs[1].kind == 2 && strcmp(g_recs[1].street, "Main St") == 0 &&
           g_recs[1].sync_bit == 1u);

    /* 5. Distance-only update sends ONLY Msg1 with same SyncBit=1 */
    memcpy(rg1.dist_to_next_str, "500", 3);
    rg1.dist_to_next_str_len = 3u;
    rg1.dist_to_next_units = 4u; /* ft */
    g_cb(proc, dev, ctx, &rg1);
    assert(wait_recs(3, 1000) == 3);
    assert(g_recs[2].kind == 1 && g_recs[2].dist_tenths == 5000u &&
           g_recs[2].dist_unit == OC_HUD_UNIT_FT && g_recs[2].sync_bit == 1u);

    /* 6. Guidance selects uncached maneuver index=2 first, then Maneuver 2 arrives with UTF-8 + dest fallback */
    t_guidance_t rg2;
    memset(&rg2, 0, sizeof(rg2));
    rg2.valid_info = (1u << 1) | (1u << 4) | (1u << 11) | (1u << 12) | (1u << 13);
    rg2.route_state = 2u; /* Arrived */
    memcpy(rg2.dest_name, "Caf\xC3\xA9", 5);
    rg2.dest_name_len = 5u;
    memcpy(rg2.dist_to_next_str, "100", 3);
    rg2.dist_to_next_str_len = 3u;
    rg2.dist_to_next_units = 4u; /* ft */
    rg2.maneuver_list[0] = 2u;
    rg2.maneuver_list_count = 1u;
    g_cb(proc, dev, ctx, &rg2);
    /* Clears prior maneuver 1 while waiting for maneuver 2 */
    assert(wait_recs(5, 1000) == 5);
    assert(g_recs[3].kind == 1 && g_recs[3].maneuver == 0u);

    t_maneuver_t mn2;
    memset(&mn2, 0, sizeof(mn2));
    mn2.valid_info = (1u << 1) | (1u << 3);
    mn2.index = 2u;
    mn2.maneuver_type = 25u; /* ARRIVE_AT_DESTINATION_RIGHT, empty road -> dest_name fallback */
    m_cb(proc, dev, ctx, &mn2);
    assert(wait_recs(7, 1000) == 7);
    assert(g_recs[5].kind == 1 && g_recs[5].maneuver == OC_HUD_ICON_DEST_RIGHT &&
           g_recs[5].dist_tenths == 1000u && g_recs[5].dist_unit == OC_HUD_UNIT_FT &&
           g_recs[5].sync_bit == 1u);
    assert(g_recs[6].kind == 2 && strcmp(g_recs[6].street, "Caf\xC3\xA9") == 0);

    /* 7. Dedup-revert idle regression: emit(A) ok -> emit(B) fail_msg1 -> revert to A -> idle */
    pthread_mutex_lock(&g_mu);
    g_fail_msg1 = 1;
    pthread_mutex_unlock(&g_mu);
    memcpy(rg2.dist_to_next_str, "200", 3);
    g_cb(proc, dev, ctx, &rg2);
    assert(wait_msg1_failures(1, 1000) == 1);
    memcpy(rg2.dist_to_next_str, "100", 3);
    g_cb(proc, dev, ctx, &rg2);
    sleep_ms(120);
    uint32_t it_before = oc_test_cp_hud_worker_iters();
    sleep_ms(120);
    uint32_t it_after = oc_test_cp_hud_worker_iters();
    assert(it_after - it_before <= 2u);
    pthread_mutex_lock(&g_mu);
    int cur_recs = g_rec_count;
    pthread_mutex_unlock(&g_mu);
    assert(cur_recs == 7);

    /* 8. NoRouteSet clears HUD cleanly */
    t_guidance_t rg_off;
    memset(&rg_off, 0, sizeof(rg_off));
    rg_off.valid_info = (1u << 1);
    rg_off.route_state = 0u;
    g_cb(proc, dev, ctx, &rg_off);
    assert(wait_recs(9, 1000) == 9);
    assert(g_recs[7].kind == 1 && g_recs[7].maneuver == 0u && g_recs[7].sync_bit == 0u);
    assert(g_recs[8].kind == 2 && g_recs[8].street[0] == '\0');

    /* 9. Partial emit failure (msg1 ok, msg2 fail) followed by Session Stopped still clears & calls StopNavi */
    reset_mocks();
    pthread_mutex_lock(&g_mu);
    g_fail_msg2 = 1;
    pthread_mutex_unlock(&g_mu);
    m_cb(proc, dev, ctx, &mn1);
    g_cb(proc, dev, ctx, &rg1);
    assert(wait_recs(1, 1000) == 1);
    t_session_status_t st_stop = { 0u, 3u, 1u, 0u };
    assert(eDevMgrSessionStatusUpdate(proc, dev, &st_stop) == 1);
    assert(wait_stop_calls(1, 1000) == 1);
    assert(wait_recs(3, 1000) == 3);
    assert(g_recs[1].kind == 1 && g_recs[1].maneuver == 0u && g_recs[1].sync_bit == 0u);
    assert(g_recs[2].kind == 2 && g_recs[2].street[0] == '\0');

    /* 10. CloseDevice fences dev_h (never used after close) and clears active HUD */
    reset_mocks();
    assert(eDevMgrSessionStatusUpdate(proc, dev, &st_start) == 1);
    assert(wait_start_calls(1, 1000) == 1);
    m_cb(proc, dev, ctx, &mn1);
    g_cb(proc, dev, ctx, &rg1);
    assert(wait_recs(2, 1000) == 2);
    assert(eDevMgrCloseDevice(proc, dev) == 1);
    assert(wait_recs(4, 1000) == 4);
    assert(g_recs[2].kind == 1 && g_recs[2].maneuver == 0u);
    assert(g_used_closed_dev == 0);

    /* 11. DeRegisterProcess synchronously clears active HUD and joins worker */
    reset_mocks();
    m_cb(proc, dev, ctx, &mn1);
    g_cb(proc, dev, ctx, &rg1);
    assert(wait_recs(2, 1000) == 2);
    assert(eDevMgrDeRegisterProcess(proc, 8u) == 1);
    assert(g_rec_count == 4);
    assert(g_recs[2].kind == 1 && g_recs[2].maneuver == 0u);
    assert(g_recs[3].kind == 2 && g_recs[3].street[0] == '\0');
}

int main(void) {
    test_maneuver_and_distance_mapping();
    test_lifecycle_cache_and_recovery();
    puts("CarPlay HUD host tests PASSED");
    return 0;
}
""",
            encoding="utf-8",
        )
        exe = self.folder / "test_carplay_hud"
        subprocess.run(
            [
                "clang",
                "-O1",
                "-g",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-fsanitize=address,undefined",
                "-DOC_CARPLAY_HUD_HOST_TEST",
                "-DOC_CP_HUD_RECONNECT_MS=80u",
                "-DOC_CP_HUD_START_RETRY_MS=40u",
                f"-I{ROOT / 'cmu/features/carplay'}",
                str(harness),
                str(ROOT / "cmu/features/carplay/hud.c"),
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
            [str(exe)],
            check=True,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertIn("CarPlay HUD host tests PASSED", res.stdout)


if __name__ == "__main__":
    unittest.main()

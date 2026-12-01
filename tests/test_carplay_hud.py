"""Host ASan/UBSan behavioral tests for Apple CarPlay HUD navigation."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which("clang"), "Clang required")
class CarPlayHudNavigation(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name).resolve()

    def test_host_mapping_distance_parser_cache_lifecycle_and_recovery(self):
        harness = self.folder / "test_carplay_hud.c"
        harness.write_text(
            r"""
#include <assert.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include "../hud/vbs-hud.h"

typedef void (*nav_cb_fn)(void *proc_h, void *dev_h, void *user_ctx, const void *data);
typedef void (*en_cb_fn)(void *proc_h, void *dev_info, void *user_ctx);
typedef void (*dis_cb_fn)(void *proc_h, void *dev_info, void *detach_cause, void *user_ctx);
typedef void (*ntf_cb_fn)(void *proc_h, void *dev_info, uint32_t update_info, void *user_ctx);

typedef struct {
    en_cb_fn enabled_cb;
    dis_cb_fn disabled_cb;
    ntf_cb_fn notify_cb;
} t_mirror_svc_cbs_t;

typedef struct {
    void *svc0;
    void *svc1;
    void *svc2;
    t_mirror_svc_cbs_t *mirroring;
} t_svc_cbs_t;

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

_Static_assert(sizeof(t_maneuver_t) == 812u, "mn size");
_Static_assert(sizeof(t_guidance_t) == 1600u, "rg size");

extern uint32_t oc_test_cp_hud_map_maneuver(uint32_t maneuver_type, uint32_t drive_side,
                                            int has_exit_angle, int16_t exit_angle);
extern void oc_test_cp_hud_map_distance(int has_meters, uint32_t dist_meters, int has_str,
                                        const char *str, uint16_t str_len, int has_units,
                                        uint32_t iap2_unit, uint16_t *tenths_out,
                                        uint8_t *unit_out);
extern uint32_t oc_test_cp_hud_worker_iters(void);

extern int eDevMgrRegisterProcess(void **proc_h_out, uint32_t svc_type, const void *svc_cbs,
                                  void *user_ctx);
extern int eDevMgrRegisterMirroringCallback(void *proc_h, void *cbs, void *user_ctx);
extern int eDevMgrOpenDevice(void *proc_h, void *dev_h);
extern int eDevMgrSessionStatusUpdate(void *proc_h, void *dev_h, const void *status);
extern int eDevMgrCloseDevice(void *proc_h, void *dev_h);
extern int eDevMgrDeRegisterProcess(void *proc_h, uint32_t type);

typedef struct {
    int kind; /* 1=msg1, 2=msg2 */
    uint32_t maneuver;
    uint16_t dist_tenths;
    uint8_t dist_unit;
    uint8_t sync_bit;
    char street[OC_HUD_STREET_CAP];
} rec_t;

static pthread_mutex_t g_mu = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t g_cv = PTHREAD_COND_INITIALIZER;
static int g_hud_on = 1;
static int g_reg_proc_rc = 1;
static int g_reg_mirror_rc = 1;
static int g_open_rc = 1;
static void *g_proc_to_return = (void *)(uintptr_t)0x1000u;
static t_mirror_svc_cbs_t g_captured_svc_mirror;
static void *g_captured_cbs[13];
static void *g_captured_ctx;
static int g_start_calls;
static int g_start_rc = 1;
static uint32_t g_last_comp_id;
static void *g_opened_dev;
static int g_start_called_before_open;
static int g_fail_msg1;
static int g_fail_msg2;
static int g_msg1_failures_seen;
static rec_t g_recs[128];
static int g_rec_count;

int mock_cp_hud_enabled(void) { return g_hud_on; }

int mock_devmgr_register_process(void **proc_h_out, uint32_t svc_type, const void *svc_cbs,
                                 void *user_ctx) {
    (void)user_ctx;
    if (svc_cbs && (svc_type & 8u)) {
        const t_svc_cbs_t *s = (const t_svc_cbs_t *)svc_cbs;
        if (s->mirroring) g_captured_svc_mirror = *s->mirroring;
    }
    if (g_reg_proc_rc == 1 && proc_h_out) {
        *proc_h_out = g_proc_to_return;
    }
    return g_reg_proc_rc;
}

int mock_devmgr_register_mirroring(void *proc_h, void *cbs, void *user_ctx) {
    (void)proc_h;
    if (cbs) memcpy(g_captured_cbs, cbs, sizeof(g_captured_cbs));
    g_captured_ctx = user_ctx;
    return g_reg_mirror_rc;
}

int mock_devmgr_open_device(void *proc_h, void *dev_h) {
    (void)proc_h;
    if (g_open_rc == 1) {
        pthread_mutex_lock(&g_mu);
        g_opened_dev = dev_h;
        pthread_mutex_unlock(&g_mu);
    }
    return g_open_rc;
}

int mock_devmgr_session_status(void *proc_h, void *dev_h, const void *status) {
    (void)proc_h; (void)dev_h; (void)status;
    return 1;
}

int mock_devmgr_close_device(void *proc_h, void *dev_h) {
    (void)proc_h;
    pthread_mutex_lock(&g_mu);
    if (g_opened_dev == dev_h) g_opened_dev = NULL;
    pthread_mutex_unlock(&g_mu);
    return 1;
}

int mock_devmgr_deregister_process(void *proc_h, uint32_t type) {
    (void)proc_h; (void)type;
    return 1;
}

int mock_devmgr_start_navi(void *proc_h, void *dev_h, uint32_t comp_id) {
    (void)proc_h;
    pthread_mutex_lock(&g_mu);
    if (g_opened_dev != dev_h) g_start_called_before_open = 1;
    ++g_start_calls;
    g_last_comp_id = comp_id;
    int rc = g_start_rc;
    pthread_cond_broadcast(&g_cv);
    pthread_mutex_unlock(&g_mu);
    return rc;
}

int mock_cp_hud_send_msg1(uint32_t maneuver, uint16_t dist_tenths, uint8_t dist_unit,
                          uint16_t speed_limit, uint8_t speed_unit, uint8_t sync_bit) {
    assert(speed_limit == 0u && speed_unit == 0u);
    pthread_mutex_lock(&g_mu);
    if (g_fail_msg1) {
        ++g_msg1_failures_seen;
        pthread_cond_broadcast(&g_cv);
        pthread_mutex_unlock(&g_mu);
        return 0;
    }
    if (g_rec_count < 128) {
        rec_t *r = &g_recs[g_rec_count++];
        memset(r, 0, sizeof(*r));
        r->kind = 1;
        r->maneuver = maneuver;
        r->dist_tenths = dist_tenths;
        r->dist_unit = dist_unit;
        r->sync_bit = sync_bit;
    }
    pthread_cond_broadcast(&g_cv);
    pthread_mutex_unlock(&g_mu);
    return 1;
}

int mock_cp_hud_send_msg2(const char *street, uint8_t sync_bit) {
    pthread_mutex_lock(&g_mu);
    if (g_fail_msg2) {
        g_fail_msg2 = 0;
        pthread_mutex_unlock(&g_mu);
        return 0;
    }
    if (g_rec_count < 128) {
        rec_t *r = &g_recs[g_rec_count++];
        memset(r, 0, sizeof(*r));
        r->kind = 2;
        r->sync_bit = sync_bit;
        if (street) {
            strncpy(r->street, street, sizeof(r->street) - 1u);
            r->street[sizeof(r->street) - 1u] = '\0';
        }
    }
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
    g_start_rc = 1;
    g_last_comp_id = 0u;
    g_start_called_before_open = 0;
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

static void make_dev_info(uint8_t buf[0x84c], void *dev_h, uint32_t notify_state) {
    memset(buf, 0, 0x84c);
    memcpy(buf + 4u, &dev_h, sizeof(dev_h));
    memcpy(buf + 0x848u, &notify_state, sizeof(notify_state));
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
    assert(oc_test_cp_hud_map_maneuver(20, 0, 0, 0) == OC_HUD_ICON_T_LEFT);
    assert(oc_test_cp_hud_map_maneuver(21, 0, 0, 0) == OC_HUD_ICON_T_RIGHT);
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
    /* ROUNDABOUT_EXIT_1..5 fallback when exitAngle absent */
    assert(oc_test_cp_hud_map_maneuver(28, 0, 0, 0) == 37u + 3u);
    assert(oc_test_cp_hud_map_maneuver(29, 0, 0, 0) == 37u + 6u);
    assert(oc_test_cp_hud_map_maneuver(30, 0, 0, 0) == 37u + 9u);
    assert(oc_test_cp_hud_map_maneuver(31, 0, 0, 0) == 37u + 0u);
    assert(oc_test_cp_hud_map_maneuver(32, 0, 0, 0) == 37u + 0u); /* EXIT_5 -> full loop */

    /* Distance parser: US/UK/EU localized strings, fractions, punctuation, 3-dec, fallback */
    uint16_t d = 0;
    uint8_t u = 0;
    oc_test_cp_hud_map_distance(1, 643, 1, "0.4", 3, 1, 1, &d, &u);
    assert(d == 4u && u == OC_HUD_UNIT_MI);
    oc_test_cp_hud_map_distance(1, 643, 1, "0.4 mi.", 7, 1, 1, &d, &u);
    assert(d == 4u && u == OC_HUD_UNIT_MI);
    oc_test_cp_hud_map_distance(1, 1500, 1, "1.5 km.", 7, 1, 0, &d, &u);
    assert(d == 15u && u == OC_HUD_UNIT_KM);
    oc_test_cp_hud_map_distance(1, 402, 1, "0.250", 5, 1, 1, &d, &u);
    assert(d == 3u && u == OC_HUD_UNIT_MI);
    oc_test_cp_hud_map_distance(1, 805, 1, "1/2", 3, 1, 1, &d, &u);
    assert(d == 5u && u == OC_HUD_UNIT_MI);
    oc_test_cp_hud_map_distance(1, 402, 1, "1/4 mi", 6, 1, 1, &d, &u);
    assert(d == 3u && u == OC_HUD_UNIT_MI);
    oc_test_cp_hud_map_distance(1, 1207, 1, "3/4", 3, 1, 1, &d, &u);
    assert(d == 8u && u == OC_HUD_UNIT_MI);
    oc_test_cp_hud_map_distance(1, 2414, 1, "1 1/2 mi", 8, 1, 1, &d, &u);
    assert(d == 15u && u == OC_HUD_UNIT_MI);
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
    oc_test_cp_hud_map_distance(1, 1234, 1, "1,234.5", 7, 1, 0, &d, &u);
    assert(d == 12345u && u == OC_HUD_UNIT_KM);
    oc_test_cp_hud_map_distance(1, 274, 1, "300", 3, 1, 3, &d, &u);
    assert(d == 3000u && u == OC_HUD_UNIT_YD);
    oc_test_cp_hud_map_distance(1, 99999, 1, "99999", 5, 1, 2, &d, &u);
    assert(d == 65535u && u == OC_HUD_UNIT_M);
    /* Malformed, space/NBSP/NNBSP/apostrophe-grouped, and mixed-sep strings fall back to dist_meters */
    oc_test_cp_hud_map_distance(1, 450, 1, "1/0", 3, 1, 1, &d, &u);
    assert(d == 4500u && u == OC_HUD_UNIT_M);
    oc_test_cp_hud_map_distance(1, 450, 1, "1/2/3", 5, 1, 1, &d, &u);
    assert(d == 4500u && u == OC_HUD_UNIT_M);
    oc_test_cp_hud_map_distance(1, 450, 1, "1/2 3", 5, 1, 1, &d, &u);
    assert(d == 4500u && u == OC_HUD_UNIT_M);
    oc_test_cp_hud_map_distance(1, 450, 1, "1.2.3", 5, 1, 1, &d, &u);
    assert(d == 4500u && u == OC_HUD_UNIT_M);
    oc_test_cp_hud_map_distance(1, 1500, 1, "1 500 m", 7, 1, 2, &d, &u);
    assert(d == 15u && u == OC_HUD_UNIT_KM);
    oc_test_cp_hud_map_distance(1, 1500, 1, "1\xc2\xa0" "500 m", 8, 1, 2, &d, &u);
    assert(d == 15u && u == OC_HUD_UNIT_KM);
    oc_test_cp_hud_map_distance(1, 1500, 1, "1\xe2\x80\xaf" "500 m", 9, 1, 2, &d, &u);
    assert(d == 15u && u == OC_HUD_UNIT_KM);
    oc_test_cp_hud_map_distance(1, 1500, 1, "1'500 m", 7, 1, 2, &d, &u);
    assert(d == 15u && u == OC_HUD_UNIT_KM);
    oc_test_cp_hud_map_distance(1, 450, 1, "1..5", 4, 1, 1, &d, &u);
    assert(d == 4500u && u == OC_HUD_UNIT_M);
    oc_test_cp_hud_map_distance(1, 450, 1, "1,.5", 4, 1, 1, &d, &u);
    assert(d == 4500u && u == OC_HUD_UNIT_M);
    oc_test_cp_hud_map_distance(1, 450, 1, "1,234.567.890", 13, 1, 1, &d, &u);
    assert(d == 4500u && u == OC_HUD_UNIT_M);
    oc_test_cp_hud_map_distance(1, 450, 0, NULL, 0, 0, 0, &d, &u);
    assert(d == 4500u && u == OC_HUD_UNIT_M);
    oc_test_cp_hud_map_distance(1, 1250, 1, "---", 3, 1, 1, &d, &u);
    assert(d == 13u && u == OC_HUD_UNIT_KM);
    oc_test_cp_hud_map_distance(1, 0xffffffffu, 0, NULL, 0, 0, 0, &d, &u);
    assert(d == 0u && u == OC_HUD_UNIT_NONE);
}

static int g_orig_g_calls = 0;
static int g_orig_m_calls = 0;
static int g_orig_dis_calls = 0;
static int g_orig_ntf_calls = 0;
static void orig_guidance_cb(void *p, void *d, void *c, const void *data) {
    (void)p; (void)d; (void)c; (void)data;
    ++g_orig_g_calls;
}
static void orig_maneuver_cb(void *p, void *d, void *c, const void *data) {
    (void)p; (void)d; (void)c; (void)data;
    ++g_orig_m_calls;
}
static void orig_enabled_cb(void *p, void *di, void *c) { (void)p; (void)di; (void)c; }
static void orig_disabled_cb(void *p, void *di, void *dc, void *c) {
    (void)p; (void)di; (void)dc; (void)c;
    ++g_orig_dis_calls;
}
static void orig_notify_cb(void *p, void *di, uint32_t u, void *c) {
    (void)p; (void)di; (void)u; (void)c;
    ++g_orig_ntf_calls;
}

static void test_lifecycle_cache_and_recovery(void) {
    void *proc = NULL;
    void *other_proc = (void *)(uintptr_t)0x9999u;
    void *dev = (void *)(uintptr_t)0x2000u;
    void *other_dev = (void *)(uintptr_t)0x2004u;
    void *ctx = (void *)(uintptr_t)0x3000u;

    t_mirror_svc_cbs_t mirror_svc = { orig_enabled_cb, orig_disabled_cb, orig_notify_cb };
    t_svc_cbs_t svc_cbs = { NULL, NULL, NULL, &mirror_svc };

    void *cbs[13];
    memset(cbs, 0, sizeof(cbs));
    cbs[8] = (void *)orig_guidance_cb;
    cbs[9] = (void *)orig_maneuver_cb;

    /* 1. Disabled hud-nav passes RegisterProcess & RegisterMirroringCallback untouched */
    g_hud_on = 0;
    assert(eDevMgrRegisterProcess(&proc, 8u, &svc_cbs, ctx) == 1);
    assert(proc == g_proc_to_return);
    assert(g_captured_svc_mirror.disabled_cb == orig_disabled_cb);
    assert(g_captured_svc_mirror.notify_cb == orig_notify_cb);
    assert(eDevMgrRegisterMirroringCallback(proc, cbs, ctx) == 1);
    assert(g_captured_cbs[8] == (void *)orig_guidance_cb);
    assert(g_captured_cbs[9] == (void *)orig_maneuver_cb);
    assert(g_captured_ctx == ctx);

    /* 2. Enabled hud-nav wraps RegisterProcess (DisabledCap/DeviceNotify) & RegisterMirroringCallback ([8]/[9])
     *    with rollback on failure. */
    g_hud_on = 1;
    g_reg_proc_rc = 0;
    proc = NULL;
    assert(eDevMgrRegisterProcess(&proc, 8u, &svc_cbs, ctx) == 0);
    g_reg_proc_rc = 1;
    assert(eDevMgrRegisterProcess(&proc, 8u, &svc_cbs, ctx) == 1);
    assert(proc == g_proc_to_return);
    dis_cb_fn dis_cb = g_captured_svc_mirror.disabled_cb;
    ntf_cb_fn ntf_cb = g_captured_svc_mirror.notify_cb;
    assert(dis_cb != NULL && dis_cb != orig_disabled_cb);
    assert(ntf_cb != NULL && ntf_cb != orig_notify_cb);
    assert(g_captured_svc_mirror.enabled_cb == orig_enabled_cb);

    g_reg_mirror_rc = 0;
    assert(eDevMgrRegisterMirroringCallback(proc, cbs, ctx) == 0);
    g_reg_mirror_rc = 1;
    reset_mocks();
    assert(eDevMgrRegisterMirroringCallback(proc, cbs, ctx) == 1);
    nav_cb_fn g_cb = (nav_cb_fn)g_captured_cbs[8];
    nav_cb_fn m_cb = (nav_cb_fn)g_captured_cbs[9];
    assert(g_cb != NULL && g_cb != orig_guidance_cb);
    assert(m_cb != NULL && m_cb != orig_maneuver_cb);

    /* 3. Real Wireless CarPlay connect sequence:
     *    SessionStatusUpdate(STARTED, dev_h=NULL) fires first -> must NOT subscribe yet;
     *    later SessionActive::EnableCap calls eDevMgrOpenDevice(proc, dev) -> synchronously
     *    subscribes StartNaviRouteGuidenceUpdates(proc, dev, 0x5555) AFTER real_open succeeds! */
    t_session_status_t st_start = { 0u, 2u, 1u, 0u };
    assert(eDevMgrSessionStatusUpdate(proc, NULL, &st_start) == 1);
    assert(g_start_calls == 0);

    /* Failed OpenDevice must NOT subscribe */
    g_open_rc = 0;
    assert(eDevMgrOpenDevice(proc, dev) == 0);
    assert(g_start_calls == 0);
    g_open_rc = 1;

    /* Successful OpenDevice subscribes synchronously after real_open */
    assert(eDevMgrOpenDevice(proc, dev) == 1);
    assert(g_start_calls == 1 && g_last_comp_id == 0x5555u && g_start_called_before_open == 0);

    /* 4. Callbacks for wrong proc_h or wrong dev_h are ignored (forwarded to orig only) */
    t_maneuver_t mn1;
    memset(&mn1, 0, sizeof(mn1));
    mn1.valid_info = (1u << 1) | (1u << 3) | (1u << 4);
    mn1.index = 1u;
    mn1.maneuver_type = 1u; /* LEFT_TURN */
    memcpy(mn1.after_road, "Main\r\n St", 9);
    mn1.after_road_len = 9u;
    m_cb(other_proc, dev, ctx, &mn1);
    m_cb(proc, other_dev, ctx, &mn1);
    assert(g_orig_m_calls == 2);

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
    g_cb(proc, other_dev, ctx, &rg1);
    assert(g_orig_g_calls == 1);
    sleep_ms(20);
    assert(wait_recs(1, 10) == 0);

    /* 5. Real active session: Maneuver 1 arrives before Guidance 1 -> emits Turn Left 0.4 mi "Main St" */
    m_cb(proc, dev, ctx, &mn1);
    g_cb(proc, dev, ctx, &rg1);
    assert(wait_recs(2, 1000) == 2);
    assert(g_recs[0].kind == 1 && g_recs[0].maneuver == OC_HUD_ICON_TURN_LEFT &&
           g_recs[0].dist_tenths == 4u && g_recs[0].dist_unit == OC_HUD_UNIT_MI &&
           g_recs[0].sync_bit == 1u);
    assert(g_recs[1].kind == 2 && strcmp(g_recs[1].street, "Main St") == 0 &&
           g_recs[1].sync_bit == 1u);

    /* 6. Distance-only update sends ONLY Msg1 with same SyncBit=1 */
    memcpy(rg1.dist_to_next_str, "500", 3);
    rg1.dist_to_next_str_len = 3u;
    rg1.dist_to_next_units = 4u; /* ft */
    g_cb(proc, dev, ctx, &rg1);
    assert(wait_recs(3, 1000) == 3);
    assert(g_recs[2].kind == 1 && g_recs[2].dist_tenths == 5000u &&
           g_recs[2].dist_unit == OC_HUD_UNIT_FT && g_recs[2].sync_bit == 1u);

    /* 7. Uncached maneuver transition coalescing (NO blanking zero-clear flash when Maneuver 2
     *    arrives within the 50 ms coalesce window after Guidance 2!) */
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
    sleep_ms(10); /* well inside 60 ms test coalesce window */

    t_maneuver_t mn2;
    memset(&mn2, 0, sizeof(mn2));
    mn2.valid_info = (1u << 1) | (1u << 3);
    mn2.index = 2u;
    mn2.maneuver_type = 25u; /* ARRIVE_AT_DESTINATION_RIGHT -> dest_name fallback */
    m_cb(proc, dev, ctx, &mn2);
    assert(wait_recs(5, 1000) == 5);
    /* Directly transitioned to Destination Right with SyncBit=2, ZERO intermediate clear! */
    assert(g_recs[3].kind == 1 && g_recs[3].maneuver == OC_HUD_ICON_DEST_RIGHT &&
           g_recs[3].dist_tenths == 1000u && g_recs[3].dist_unit == OC_HUD_UNIT_FT &&
           g_recs[3].sync_bit == 2u);
    assert(g_recs[4].kind == 2 && strcmp(g_recs[4].street, "Caf\xC3\xA9") == 0 &&
           g_recs[4].sync_bit == 2u);

    /* 8. If paired Maneuver never arrives within coalesce window, worker eventually clears cleanly */
    t_guidance_t rg_miss = rg2;
    rg_miss.maneuver_list[0] = 99u; /* uncached, never delivered */
    g_cb(proc, dev, ctx, &rg_miss);
    assert(wait_recs(7, 1000) == 7);
    assert(g_recs[5].kind == 1 && g_recs[5].maneuver == 0u && g_recs[5].sync_bit == 0u);
    assert(g_recs[6].kind == 2 && g_recs[6].street[0] == '\0');

    /* Restore maneuver 2 for dedup-revert idle test */
    g_cb(proc, dev, ctx, &rg2);
    assert(wait_recs(9, 1000) == 9);
    assert(g_recs[7].kind == 1 && g_recs[7].maneuver == OC_HUD_ICON_DEST_RIGHT);

    /* 9. Dedup-revert idle regression: emit(A) ok -> emit(B) fail_msg1 -> revert to A -> idle */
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
    g_fail_msg1 = 0;
    pthread_mutex_unlock(&g_mu);
    assert(cur_recs == 9);

    /* 10. Wired USB disconnect via DisabledCap_Callback (NO SessionStopped, NO CloseDevice):
     *     Unrelated other_dev does NOT clear; active dev clears immediately AND late queued
     *     callbacks after detach do NOT resurrect a ghost HUD frame! */
    uint8_t di_other[0x84c];
    uint8_t di_active[0x84c];
    make_dev_info(di_other, other_dev, 9u);
    make_dev_info(di_active, dev, 9u);
    dis_cb(proc, di_other, NULL, ctx);
    assert(g_orig_dis_calls == 1);
    sleep_ms(20);
    assert(wait_recs(10, 10) == 9); /* still active */

    dis_cb(proc, di_active, NULL, ctx);
    assert(g_orig_dis_calls == 2);
    assert(wait_recs(11, 1000) == 11);
    assert(g_recs[9].kind == 1 && g_recs[9].maneuver == 0u && g_recs[9].sync_bit == 0u);
    assert(g_recs[10].kind == 2 && g_recs[10].street[0] == '\0');

    /* Late queued callbacks after DisabledCap must NOT resurrect HUD */
    m_cb(proc, dev, ctx, &mn1);
    g_cb(proc, dev, ctx, &rg1);
    sleep_ms(30);
    assert(wait_recs(12, 10) == 11);

    /* 11. Handle reuse across sessions: reopening the SAME dev pointer clears prior session's
     *     maneuver cache (index=1 is no longer cached) and dest_name, and re-subscribes cleanly. */
    reset_mocks();
    assert(eDevMgrOpenDevice(proc, dev) == 1);
    assert(g_start_calls == 1);
    /* Guidance referencing old index=1 without new Maneuver 1 must NOT paint stale Main St! */
    g_cb(proc, dev, ctx, &rg1);
    sleep_ms(80);
    assert(wait_recs(1, 10) == 0);
    /* New Maneuver 1 + Guidance 1 works fresh */
    m_cb(proc, dev, ctx, &mn1);
    assert(wait_recs(2, 1000) == 2);
    assert(g_recs[0].kind == 1 && g_recs[0].maneuver == OC_HUD_ICON_TURN_LEFT);
    assert(g_recs[1].kind == 2 && strcmp(g_recs[1].street, "Main St") == 0);

    /* 12. DeviceNotify_Callback: Activated (8) does NOT clear; Deactivated (9) clears immediately */
    uint8_t di_act[0x84c];
    make_dev_info(di_act, dev, 8u);
    ntf_cb(proc, di_act, 0u, ctx);
    assert(g_orig_ntf_calls == 1);
    sleep_ms(20);
    assert(wait_recs(3, 10) == 2);

    ntf_cb(proc, di_active, 0u, ctx);
    assert(g_orig_ntf_calls == 2);
    assert(wait_recs(4, 1000) == 4);
    assert(g_recs[2].kind == 1 && g_recs[2].maneuver == 0u);
    assert(g_recs[3].kind == 2 && g_recs[3].street[0] == '\0');

    /* 13. Wireless disconnect via SessionStatusUpdate(STOPPED, dev_h=NULL) clears active HUD
     *     even after partial emit failure (msg1 ok, msg2 fail), and never calls StopNavi. */
    reset_mocks();
    assert(eDevMgrOpenDevice(proc, dev) == 1);
    pthread_mutex_lock(&g_mu);
    g_fail_msg2 = 1;
    pthread_mutex_unlock(&g_mu);
    m_cb(proc, dev, ctx, &mn1);
    g_cb(proc, dev, ctx, &rg1);
    assert(wait_recs(1, 1000) == 1);
    t_session_status_t st_stop = { 0u, 3u, 1u, 0u };
    assert(eDevMgrSessionStatusUpdate(proc, NULL, &st_stop) == 1);
    assert(wait_recs(3, 1000) == 3);
    assert(g_recs[1].kind == 1 && g_recs[1].maneuver == 0u && g_recs[1].sync_bit == 0u);
    assert(g_recs[2].kind == 2 && g_recs[2].street[0] == '\0');
    /* Late callbacks after SessionStopped ignored */
    g_cb(proc, dev, ctx, &rg1);
    sleep_ms(30);
    assert(wait_recs(4, 10) == 3);

    /* 14. CloseDevice clears active HUD and blocks late callbacks */
    reset_mocks();
    assert(eDevMgrOpenDevice(proc, dev) == 1);
    m_cb(proc, dev, ctx, &mn1);
    g_cb(proc, dev, ctx, &rg1);
    assert(wait_recs(2, 1000) == 2);
    assert(eDevMgrCloseDevice(proc, dev) == 1);
    assert(wait_recs(4, 1000) == 4);
    assert(g_recs[2].kind == 1 && g_recs[2].maneuver == 0u);
    g_cb(proc, dev, ctx, &rg1);
    sleep_ms(30);
    assert(wait_recs(5, 10) == 4);

    /* 15. DeRegisterProcess synchronously clears active HUD and joins worker */
    reset_mocks();
    assert(eDevMgrOpenDevice(proc, dev) == 1);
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
                "-DOC_CP_HUD_COALESCE_MS=60u",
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

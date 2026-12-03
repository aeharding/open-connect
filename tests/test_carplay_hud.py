"""Host ASan/UBSan behavioral tests for Apple CarPlay HUD navigation."""

import shutil
import subprocess
import sys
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
#include <errno.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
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
extern uint32_t oc_test_cp_hud_worker_done(void);
extern uint32_t oc_test_cp_hud_worker_seq(void);
extern uint32_t oc_test_cp_hud_desired_seq(void);
extern void oc_test_cp_hud_advance_mono_ms(uint32_t delta_ms);
extern void oc_test_cp_hud_freeze_mono(int freeze);
extern void oc_test_cp_hud_set_diag_paths(const char *path, const char *tmp_path);
extern uint32_t oc_test_cp_hud_diag_writes(void);
extern void oc_test_cp_hud_diag_write(void);
extern size_t oc_test_cp_hud_format_max(char buf[768]);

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

extern int oc_test_cp_hud_flush_bounded(DBusConnection *conn, int timeout_ms);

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
static int g_msg2_failures_seen;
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
        ++g_msg2_failures_seen;
        pthread_cond_broadcast(&g_cv);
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
    g_msg2_failures_seen = 0;
    g_start_calls = 0;
    g_start_rc = 1;
    g_last_comp_id = 0u;
    g_start_called_before_open = 0;
    pthread_mutex_unlock(&g_mu);
}

static uint64_t host_mono_ms(void) {
    struct timespec ts;
    assert(clock_gettime(CLOCK_MONOTONIC, &ts) == 0);
    return (uint64_t)ts.tv_sec * 1000ULL + (uint64_t)ts.tv_nsec / 1000000ULL;
}

static struct timespec make_deadline(int timeout_ms) {
    struct timespec dl;
    assert(clock_gettime(CLOCK_REALTIME, &dl) == 0);
    dl.tv_sec += timeout_ms / 1000;
    dl.tv_nsec += (long)(timeout_ms % 1000) * 1000000L;
    if (dl.tv_nsec >= 1000000000L) {
        dl.tv_sec += 1;
        dl.tv_nsec -= 1000000000L;
    }
    return dl;
}

static int get_rec_count(void) {
    pthread_mutex_lock(&g_mu);
    int n = g_rec_count;
    pthread_mutex_unlock(&g_mu);
    return n;
}

static int wait_recs(int target, int timeout_ms) {
    struct timespec dl = make_deadline(timeout_ms);
    pthread_mutex_lock(&g_mu);
    while (g_rec_count < target) {
        int rc = pthread_cond_timedwait(&g_cv, &g_mu, &dl);
        if (rc == ETIMEDOUT) break;
        assert(rc == 0 || rc == EINTR);
    }
    int n = g_rec_count;
    pthread_mutex_unlock(&g_mu);
    return n;
}

static void wait_recs_eq(int target, int line) {
    int n = wait_recs(target, 4000);
    if (n != target) {
        fprintf(stderr, "line %d: expected rec_count == %d, got %d\n", line, target, n);
        assert(n == target);
    }
}

static void wait_msg1_failures_ge(int target, int line) {
    struct timespec dl = make_deadline(4000);
    pthread_mutex_lock(&g_mu);
    while (g_msg1_failures_seen < target) {
        int rc = pthread_cond_timedwait(&g_cv, &g_mu, &dl);
        if (rc == ETIMEDOUT) break;
        assert(rc == 0 || rc == EINTR);
    }
    int n = g_msg1_failures_seen;
    pthread_mutex_unlock(&g_mu);
    if (n < target) {
        fprintf(stderr, "line %d: expected msg1_failures >= %d, got %d\n", line, target, n);
        assert(n >= target);
    }
}

static void wait_msg2_failures_ge(int target, int line) {
    struct timespec dl = make_deadline(4000);
    pthread_mutex_lock(&g_mu);
    while (g_msg2_failures_seen < target) {
        int rc = pthread_cond_timedwait(&g_cv, &g_mu, &dl);
        if (rc == ETIMEDOUT) break;
        assert(rc == 0 || rc == EINTR);
    }
    int n = g_msg2_failures_seen;
    pthread_mutex_unlock(&g_mu);
    if (n < target) {
        fprintf(stderr, "line %d: expected msg2_failures >= %d, got %d\n", line, target, n);
        assert(n >= target);
    }
}

static void sleep_ms(uint32_t ms) {
    struct timespec req, rem;
    req.tv_sec = (time_t)(ms / 1000u);
    req.tv_nsec = (long)(ms % 1000u) * 1000000L;
    while (nanosleep(&req, &rem) != 0 && errno == EINTR) {
        req = rem;
    }
}

static void wait_worker_settled(int line) {
    uint32_t target = oc_test_cp_hud_desired_seq();
    uint64_t start = host_mono_ms();
    for (;;) {
        uint32_t cur = oc_test_cp_hud_worker_seq();
        if ((int32_t)(cur - target) >= 0) return;
        if (host_mono_ms() - start >= 4000ULL) {
            fprintf(stderr, "line %d: worker did not settle to seq %u (cur=%u)\n",
                    line, target, cur);
            assert(0);
        }
        sleep_ms(1u);
    }
}

static void wait_worker_done(uint32_t target, int line) {
    uint64_t start = host_mono_ms();
    for (;;) {
        uint32_t cur = oc_test_cp_hud_worker_done();
        if ((int32_t)(cur - target) >= 0) return;
        if (host_mono_ms() - start >= 4000ULL) {
            fprintf(stderr, "line %d: worker done did not reach %u (cur=%u)\n",
                    line, target, cur);
            assert(0);
        }
        sleep_ms(1u);
    }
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

    /* M1: Unicode fractions (¼ C2 BC, ½ C2 BD, ¾ C2 BE) standalone & mixed, NBSP/NNBSP */
    oc_test_cp_hud_map_distance(1, 402, 1, "\xc2\xbc", 2, 1, 1, &d, &u);
    assert(d == 3u && u == OC_HUD_UNIT_MI);
    oc_test_cp_hud_map_distance(1, 805, 1, "\xc2\xbd", 2, 1, 1, &d, &u);
    assert(d == 5u && u == OC_HUD_UNIT_MI);
    oc_test_cp_hud_map_distance(1, 1207, 1, "\xc2\xbe", 2, 1, 1, &d, &u);
    assert(d == 8u && u == OC_HUD_UNIT_MI);
    oc_test_cp_hud_map_distance(1, 805, 1, "\xc2\xbd mi", 5, 1, 1, &d, &u);
    assert(d == 5u && u == OC_HUD_UNIT_MI);
    oc_test_cp_hud_map_distance(1, 402, 1, "\xc2\xa0\xc2\xbc\xc2\xa0mi", 8, 1, 1, &d, &u);
    assert(d == 3u && u == OC_HUD_UNIT_MI);
    oc_test_cp_hud_map_distance(1, 1207, 1, "\xc2\xbe\xe2\x80\xafmi", 7, 1, 1, &d, &u);
    assert(d == 8u && u == OC_HUD_UNIT_MI);
    oc_test_cp_hud_map_distance(1, 2414, 1, "1\xc2\xbd", 3, 1, 1, &d, &u);
    assert(d == 15u && u == OC_HUD_UNIT_MI);
    oc_test_cp_hud_map_distance(1, 2414, 1, "1 \xc2\xbd mi", 7, 1, 1, &d, &u);
    assert(d == 15u && u == OC_HUD_UNIT_MI);
    oc_test_cp_hud_map_distance(1, 2012, 1, "1\xc2\xbc mi", 6, 1, 1, &d, &u);
    assert(d == 13u && u == OC_HUD_UNIT_MI);
    oc_test_cp_hud_map_distance(1, 4425, 1, "2\xc2\xa0\xc2\xbe\xc2\xa0mi", 9, 1, 1, &d, &u);
    assert(d == 28u && u == OC_HUD_UNIT_MI);
    oc_test_cp_hud_map_distance(1, 2414, 1, "1\xe2\x80\xaf\xc2\xbd\xe2\x80\xafmi", 11, 1, 1, &d, &u);
    assert(d == 15u && u == OC_HUD_UNIT_MI);
    oc_test_cp_hud_map_distance(1, 99999, 1, "6554\xc2\xbd", 6, 1, 1, &d, &u);
    assert(d == 65535u && u == OC_HUD_UNIT_MI);
    /* NBSP/NNBSP mixed ASCII fractions & NBSP/NNBSP unit separator */
    oc_test_cp_hud_map_distance(1, 2414, 1, "1\xc2\xa0" "1/2 mi", 9, 1, 1, &d, &u);
    assert(d == 15u && u == OC_HUD_UNIT_MI);
    oc_test_cp_hud_map_distance(1, 2816, 1, "1\xe2\x80\xaf" "3/4 mi", 10, 1, 1, &d, &u);
    assert(d == 18u && u == OC_HUD_UNIT_MI);
    oc_test_cp_hud_map_distance(1, 500, 1, "500\xc2\xa0m", 6, 1, 2, &d, &u);
    assert(d == 5000u && u == OC_HUD_UNIT_M);
    oc_test_cp_hud_map_distance(1, 800, 1, "0,8\xe2\x80\xafkm", 8, 1, 0, &d, &u);
    assert(d == 8u && u == OC_HUD_UNIT_KM);
    /* Unknown non-ASCII trailing digits/fractions must REJECT (fallback to meters, NOT truncate!) */
    oc_test_cp_hud_map_distance(1, 2140, 1, "1\xe2\x85\x93", 4, 1, 1, &d, &u); /* 1⅓ -> 2.1 km */
    assert(d == 21u && u == OC_HUD_UNIT_KM);
    oc_test_cp_hud_map_distance(1, 2140, 1, "1 \xe2\x85\x93 mi", 8, 1, 1, &d, &u); /* 1 ⅓ mi */
    assert(d == 21u && u == OC_HUD_UNIT_KM);
    oc_test_cp_hud_map_distance(1, 450, 1, "1\xc3\xa9", 3, 1, 1, &d, &u);
    assert(d == 4500u && u == OC_HUD_UNIT_M);
    oc_test_cp_hud_map_distance(1, 450, 1, "1\xc2\xb2", 3, 1, 1, &d, &u);
    assert(d == 4500u && u == OC_HUD_UNIT_M);
    oc_test_cp_hud_map_distance(1, 450, 1, "1\xc2\xbd\xc2\xbd", 5, 1, 1, &d, &u);
    assert(d == 4500u && u == OC_HUD_UNIT_M);
    oc_test_cp_hud_map_distance(1, 450, 1, "1.5\xc2\xbd", 5, 1, 1, &d, &u);
    assert(d == 4500u && u == OC_HUD_UNIT_M);
    oc_test_cp_hud_map_distance(1, 450, 1, "\xc2\xbd/2", 4, 1, 1, &d, &u);
    assert(d == 4500u && u == OC_HUD_UNIT_M);
    oc_test_cp_hud_map_distance(1, 450, 1, "\xc2\xbd 3", 4, 1, 1, &d, &u);
    assert(d == 4500u && u == OC_HUD_UNIT_M);
    oc_test_cp_hud_map_distance(1, 450, 1, "1\xe2\x81\x84" "2", 5, 1, 1, &d, &u);
    assert(d == 4500u && u == OC_HUD_UNIT_M);

    /* Exact-size heap-allocated truncated UTF-8 & 256-byte non-NUL inputs under ASan */
    const struct {
        const char *bytes;
        uint16_t len;
        uint16_t expect_d;
        uint8_t expect_u;
    } trunc_utf8[] = {
        { "\xc2", 1u, 4500u, OC_HUD_UNIT_M },
        { "\xe2\x80", 2u, 4500u, OC_HUD_UNIT_M },
        { "1\xc2", 2u, 4500u, OC_HUD_UNIT_M },
        { "1\xe2\x80", 3u, 4500u, OC_HUD_UNIT_M },
        { "\xc2\xa0", 2u, 4500u, OC_HUD_UNIT_M },
        { "1 \xc2", 3u, 10u, OC_HUD_UNIT_MI },
        { "1 \xe2\x80", 4u, 10u, OC_HUD_UNIT_MI },
    };
    for (size_t i = 0u; i < sizeof(trunc_utf8) / sizeof(trunc_utf8[0]); ++i) {
        char *heap = (char *)malloc(trunc_utf8[i].len);
        assert(heap != NULL);
        memcpy(heap, trunc_utf8[i].bytes, trunc_utf8[i].len);
        oc_test_cp_hud_map_distance(1, 450, 1, heap, trunc_utf8[i].len, 1, 1, &d, &u);
        free(heap);
        assert(d == trunc_utf8[i].expect_d && u == trunc_utf8[i].expect_u);
    }

    char *s256 = (char *)malloc(256u);
    assert(s256 != NULL);
    memset(s256, ' ', 256u);
    memcpy(s256, "0.4", 3u);
    oc_test_cp_hud_map_distance(1, 643, 1, s256, 256u, 1, 1, &d, &u);
    assert(d == 4u && u == OC_HUD_UNIT_MI);
    memset(s256, ' ', 256u);
    oc_test_cp_hud_map_distance(1, 450, 1, s256, 256u, 1, 1, &d, &u);
    assert(d == 4500u && u == OC_HUD_UNIT_M);
    free(s256);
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
    sleep_ms(20u);
    assert(wait_recs(1, 10) == 0);

    /* 5. Real active session: Maneuver 1 arrives before Guidance 1 -> emits Turn Left 0.4 mi "Main St" */
    m_cb(proc, dev, ctx, &mn1);
    g_cb(proc, dev, ctx, &rg1);
    wait_recs_eq(2, __LINE__);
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
    wait_recs_eq(3, __LINE__);
    assert(g_recs[2].kind == 1 && g_recs[2].dist_tenths == 5000u &&
           g_recs[2].dist_unit == OC_HUD_UNIT_FT && g_recs[2].sync_bit == 1u);

    /* 7. Uncached maneuver transition coalescing (NO blanking zero-clear flash when Maneuver 2
     *    arrives within the coalesce window after Guidance 2!) */
    oc_test_cp_hud_freeze_mono(1);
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
    wait_worker_settled(__LINE__);
    /* Advance halfway into the 60 ms coalesce window; worker must keep holding without clearing. */
    uint32_t d_hold = oc_test_cp_hud_worker_done();
    oc_test_cp_hud_advance_mono_ms(30u);
    wait_worker_done(d_hold + 1u, __LINE__);
    assert(get_rec_count() == 3);

    t_maneuver_t mn2;
    memset(&mn2, 0, sizeof(mn2));
    mn2.valid_info = (1u << 1) | (1u << 3);
    mn2.index = 2u;
    mn2.maneuver_type = 25u; /* ARRIVE_AT_DESTINATION_RIGHT -> dest_name fallback */
    m_cb(proc, dev, ctx, &mn2);
    oc_test_cp_hud_freeze_mono(0);
    wait_recs_eq(5, __LINE__);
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
    wait_recs_eq(7, __LINE__);
    assert(g_recs[5].kind == 1 && g_recs[5].maneuver == 0u && g_recs[5].sync_bit == 0u);
    assert(g_recs[6].kind == 2 && g_recs[6].street[0] == '\0');

    /* Restore maneuver 2 for dedup-revert idle test */
    g_cb(proc, dev, ctx, &rg2);
    wait_recs_eq(9, __LINE__);
    assert(g_recs[7].kind == 1 && g_recs[7].maneuver == OC_HUD_ICON_DEST_RIGHT);

    /* 9. Dedup-revert idle regression: emit(A) ok -> emit(B) fail_msg1 -> revert to A -> idle */
    oc_test_cp_hud_freeze_mono(1);
    pthread_mutex_lock(&g_mu);
    g_fail_msg1 = 1;
    pthread_mutex_unlock(&g_mu);
    memcpy(rg2.dist_to_next_str, "200", 3);
    g_cb(proc, dev, ctx, &rg2);
    wait_msg1_failures_ge(1, __LINE__);
    wait_worker_settled(__LINE__);
    memcpy(rg2.dist_to_next_str, "100", 3);
    g_cb(proc, dev, ctx, &rg2);
    wait_worker_settled(__LINE__);
    uint32_t d_unfreeze = oc_test_cp_hud_worker_done();
    oc_test_cp_hud_freeze_mono(0);
    wait_worker_done(d_unfreeze + 1u, __LINE__);
    uint32_t it_before = oc_test_cp_hud_worker_iters();
    sleep_ms(180u); /* > 2x RECONNECT_MS (80 ms): leaked retry_pending would busy-spin */
    uint32_t it_after = oc_test_cp_hud_worker_iters();
    if (it_after - it_before > 3u) {
        fprintf(stderr, "line %d: worker not idle after dedup-revert (iters delta=%u)\n",
                __LINE__, it_after - it_before);
        assert(it_after - it_before <= 3u);
    }
    pthread_mutex_lock(&g_mu);
    int cur_recs = g_rec_count;
    int fails_seen = g_msg1_failures_seen;
    g_fail_msg1 = 0;
    pthread_mutex_unlock(&g_mu);
    assert(cur_recs == 9);
    assert(fails_seen == 1);

    /* 10. Wired USB disconnect via DisabledCap_Callback (NO SessionStopped, NO CloseDevice):
     *     Unrelated other_dev does NOT clear; active dev clears immediately AND late queued
     *     callbacks after detach do NOT resurrect a ghost HUD frame! */
    uint8_t di_other[0x84c];
    uint8_t di_active[0x84c];
    make_dev_info(di_other, other_dev, 9u);
    make_dev_info(di_active, dev, 9u);
    dis_cb(proc, di_other, NULL, ctx);
    assert(g_orig_dis_calls == 1);
    sleep_ms(20u);
    assert(wait_recs(10, 10) == 9); /* still active */

    dis_cb(proc, di_active, NULL, ctx);
    assert(g_orig_dis_calls == 2);
    wait_recs_eq(11, __LINE__);
    assert(g_recs[9].kind == 1 && g_recs[9].maneuver == 0u && g_recs[9].sync_bit == 0u);
    assert(g_recs[10].kind == 2 && g_recs[10].street[0] == '\0');

    /* Late queued callbacks after DisabledCap must NOT resurrect HUD */
    m_cb(proc, dev, ctx, &mn1);
    g_cb(proc, dev, ctx, &rg1);
    sleep_ms(30u);
    assert(wait_recs(12, 10) == 11);

    /* 11. Handle reuse across sessions: reopening the SAME dev pointer clears prior session's
     *     maneuver cache (index=1 is no longer cached) and dest_name, and re-subscribes cleanly. */
    reset_mocks();
    assert(eDevMgrOpenDevice(proc, dev) == 1);
    assert(g_start_calls == 1);
    /* Guidance referencing old index=1 without new Maneuver 1 must NOT paint stale Main St! */
    g_cb(proc, dev, ctx, &rg1);
    wait_worker_settled(__LINE__);
    sleep_ms(80u);
    assert(wait_recs(1, 10) == 0);
    /* New Maneuver 1 + Guidance 1 works fresh */
    m_cb(proc, dev, ctx, &mn1);
    wait_recs_eq(2, __LINE__);
    assert(g_recs[0].kind == 1 && g_recs[0].maneuver == OC_HUD_ICON_TURN_LEFT);
    assert(g_recs[1].kind == 2 && strcmp(g_recs[1].street, "Main St") == 0);

    /* 12. DeviceNotify_Callback: Activated (8) does NOT clear; Deactivated (9) clears immediately */
    uint8_t di_act[0x84c];
    make_dev_info(di_act, dev, 8u);
    ntf_cb(proc, di_act, 0u, ctx);
    assert(g_orig_ntf_calls == 1);
    sleep_ms(20u);
    assert(wait_recs(3, 10) == 2);

    ntf_cb(proc, di_active, 0u, ctx);
    assert(g_orig_ntf_calls == 2);
    wait_recs_eq(4, __LINE__);
    assert(g_recs[2].kind == 1 && g_recs[2].maneuver == 0u);
    assert(g_recs[3].kind == 2 && g_recs[3].street[0] == '\0');

    /* 13. Wireless disconnect via SessionStatusUpdate(STOPPED, dev_h=NULL) clears active HUD
     *     even after partial emit failure (msg1 ok, msg2 fail), and never calls StopNavi. */
    reset_mocks();
    assert(eDevMgrOpenDevice(proc, dev) == 1);
    oc_test_cp_hud_freeze_mono(1);
    pthread_mutex_lock(&g_mu);
    g_fail_msg2 = 1;
    pthread_mutex_unlock(&g_mu);
    m_cb(proc, dev, ctx, &mn1);
    g_cb(proc, dev, ctx, &rg1);
    wait_msg2_failures_ge(1, __LINE__);
    wait_worker_settled(__LINE__);
    assert(get_rec_count() == 1);
    t_session_status_t st_stop = { 0u, 3u, 1u, 0u };
    assert(eDevMgrSessionStatusUpdate(proc, NULL, &st_stop) == 1);
    oc_test_cp_hud_freeze_mono(0);
    wait_recs_eq(3, __LINE__);
    assert(g_recs[1].kind == 1 && g_recs[1].maneuver == 0u && g_recs[1].sync_bit == 0u);
    assert(g_recs[2].kind == 2 && g_recs[2].street[0] == '\0');
    /* Late callbacks after SessionStopped ignored */
    g_cb(proc, dev, ctx, &rg1);
    sleep_ms(30u);
    assert(wait_recs(4, 10) == 3);

    /* 14. CloseDevice clears active HUD and blocks late callbacks */
    reset_mocks();
    assert(eDevMgrOpenDevice(proc, dev) == 1);
    m_cb(proc, dev, ctx, &mn1);
    g_cb(proc, dev, ctx, &rg1);
    wait_recs_eq(2, __LINE__);
    assert(eDevMgrCloseDevice(proc, dev) == 1);
    wait_recs_eq(4, __LINE__);
    assert(g_recs[2].kind == 1 && g_recs[2].maneuver == 0u);
    g_cb(proc, dev, ctx, &rg1);
    sleep_ms(30u);
    assert(wait_recs(5, 10) == 4);

    /* 15. DeRegisterProcess synchronously clears active HUD and joins worker */
    reset_mocks();
    assert(eDevMgrOpenDevice(proc, dev) == 1);
    m_cb(proc, dev, ctx, &mn1);
    g_cb(proc, dev, ctx, &rg1);
    wait_recs_eq(2, __LINE__);
    assert(eDevMgrDeRegisterProcess(proc, 8u) == 1);
    assert(get_rec_count() == 4);
    assert(g_recs[2].kind == 1 && g_recs[2].maneuver == 0u);
    assert(g_recs[3].kind == 2 && g_recs[3].street[0] == '\0');
}

static void make_mn(t_maneuver_t *mn, uint16_t idx, uint32_t mtype, const char *road) {
    memset(mn, 0, sizeof(*mn));
    mn->valid_info = (1u << 0) | (1u << 1) | (1u << 3) | (1u << 4);
    mn->component_id = 0x5555u;
    mn->index = idx;
    mn->maneuver_type = mtype;
    size_t len = strlen(road);
    assert(len < sizeof(mn->after_road));
    memcpy(mn->after_road, road, len);
    mn->after_road_len = (uint16_t)len;
}

static void read_file_str(const char *path, char *buf, size_t cap) {
    FILE *f = fopen(path, "rb");
    assert(f != NULL);
    size_t n = fread(buf, 1, cap - 1u, f);
    buf[n] = '\0';
    fclose(f);
}

static void test_h1_maneuver_cache_capacity_lru_and_eviction(void) {
    void *proc = NULL;
    void *dev = (void *)(uintptr_t)0x2100u;
    void *ctx = (void *)(uintptr_t)0x3100u;
    t_mirror_svc_cbs_t mirror_svc = { orig_enabled_cb, orig_disabled_cb, orig_notify_cb };
    t_svc_cbs_t svc_cbs = { NULL, NULL, NULL, &mirror_svc };
    void *cbs[13];
    memset(cbs, 0, sizeof(cbs));
    cbs[8] = (void *)orig_guidance_cb;
    cbs[9] = (void *)orig_maneuver_cb;

    g_hud_on = 1;
    g_reg_proc_rc = 1;
    g_reg_mirror_rc = 1;
    g_open_rc = 1;
    reset_mocks();
    assert(eDevMgrRegisterProcess(&proc, 8u, &svc_cbs, ctx) == 1);
    assert(eDevMgrRegisterMirroringCallback(proc, cbs, ctx) == 1);
    nav_cb_fn g_cb = (nav_cb_fn)g_captured_cbs[8];
    nav_cb_fn m_cb = (nav_cb_fn)g_captured_cbs[9];
    assert(eDevMgrOpenDevice(proc, dev) == 1);

    /* A. >16 maneuvers (40 turns pre-sent up front) all hit cache with zero eviction */
    for (uint16_t i = 0u; i < 40u; ++i) {
        t_maneuver_t mn;
        char road[32];
        snprintf(road, sizeof(road), "Turn %u", (unsigned)i);
        make_mn(&mn, i, (i & 1u) ? 2u : 1u, road);
        m_cb(proc, dev, ctx, &mn);
    }
    const uint16_t check_idxs[4] = { 0u, 1u, 16u, 39u };
    for (int k = 0; k < 4; ++k) {
        t_guidance_t rg;
        memset(&rg, 0, sizeof(rg));
        rg.valid_info = (1u << 1) | (1u << 11) | (1u << 12) | (1u << 13);
        rg.route_state = 1u;
        memcpy(rg.dist_to_next_str, "100", 3);
        rg.dist_to_next_str_len = 3u;
        rg.dist_to_next_units = 4u;
        rg.maneuver_list[0] = check_idxs[k];
        rg.maneuver_list_count = 1u;
        g_cb(proc, dev, ctx, &rg);
        wait_recs_eq((k + 1) * 2, __LINE__);
        char expect_road[32];
        snprintf(expect_road, sizeof(expect_road), "Turn %u", (unsigned)check_idxs[k]);
        assert(g_recs[k * 2].kind == 1 &&
               g_recs[k * 2].maneuver ==
                   ((check_idxs[k] & 1u) ? OC_HUD_ICON_TURN_RIGHT : OC_HUD_ICON_TURN_LEFT));
        assert(g_recs[k * 2 + 1].kind == 2 && strcmp(g_recs[k * 2 + 1].street, expect_road) == 0);
    }

    /* B. >256 maneuvers (270 turns) pre-sent before Guidance: earliest turns 0, 1, 200 survive */
    assert(eDevMgrCloseDevice(proc, dev) == 1);
    wait_recs_eq(10, __LINE__);
    reset_mocks();
    assert(eDevMgrOpenDevice(proc, dev) == 1);
    for (uint16_t i = 0u; i < 270u; ++i) {
        t_maneuver_t mn;
        char road[32];
        snprintf(road, sizeof(road), "Long %u", (unsigned)i);
        make_mn(&mn, i, 1u, road);
        m_cb(proc, dev, ctx, &mn);
    }
    const uint16_t early_idxs[3] = { 0u, 1u, 200u };
    for (int k = 0; k < 3; ++k) {
        t_guidance_t rg;
        memset(&rg, 0, sizeof(rg));
        rg.valid_info = (1u << 1) | (1u << 13);
        rg.route_state = 1u;
        rg.maneuver_list[0] = early_idxs[k];
        rg.maneuver_list_count = 1u;
        g_cb(proc, dev, ctx, &rg);
        wait_recs_eq((k + 1) * 2, __LINE__);
        char expect_road[32];
        snprintf(expect_road, sizeof(expect_road), "Long %u", (unsigned)early_idxs[k]);
        assert(g_recs[k * 2 + 1].kind == 2 && strcmp(g_recs[k * 2 + 1].street, expect_road) == 0);
    }

    /* C. True LRU on hit + evicting already-passed (< g_active_idx) before upcoming turns */
    assert(eDevMgrCloseDevice(proc, dev) == 1);
    wait_recs_eq(8, __LINE__);
    reset_mocks();
    assert(eDevMgrOpenDevice(proc, dev) == 1);
    for (uint16_t i = 0u; i < 256u; ++i) {
        t_maneuver_t mn;
        char road[32];
        snprintf(road, sizeof(road), "Step %u", (unsigned)i);
        make_mn(&mn, i, 1u, road);
        m_cb(proc, dev, ctx, &mn);
    }
    /* Hit 0, then 2, then 1, then 0 again -> ticks among 0..9: 3..9 oldest, then 2, 1, 0 newest */
    const uint16_t hits[4] = { 0u, 2u, 1u, 0u };
    for (int k = 0; k < 4; ++k) {
        t_guidance_t rg;
        memset(&rg, 0, sizeof(rg));
        rg.valid_info = (1u << 1) | (1u << 13);
        rg.route_state = 1u;
        rg.maneuver_list[0] = hits[k];
        rg.maneuver_list_count = 1u;
        g_cb(proc, dev, ctx, &rg);
        wait_recs_eq((k + 1) * 2, __LINE__);
    }
    /* Advance active turn to 10 with maneuver_list = [10, 11, 12] */
    t_guidance_t rg10;
    memset(&rg10, 0, sizeof(rg10));
    rg10.valid_info = (1u << 1) | (1u << 13);
    rg10.route_state = 1u;
    rg10.maneuver_list[0] = 10u;
    rg10.maneuver_list[1] = 11u;
    rg10.maneuver_list[2] = 12u;
    rg10.maneuver_list_count = 3u;
    g_cb(proc, dev, ctx, &rg10);
    wait_recs_eq(10, __LINE__);
    assert(strcmp(g_recs[9].street, "Step 10") == 0);

    /* Insert 9 new maneuvers (256..264): must evict 3..9 (7) then 2 (1) then 1 (1), leaving 0! */
    for (uint16_t i = 256u; i < 265u; ++i) {
        t_maneuver_t mn;
        char road[32];
        snprintf(road, sizeof(road), "Step %u", (unsigned)i);
        make_mn(&mn, i, 2u, road);
        m_cb(proc, dev, ctx, &mn);
    }
    /* Verify 0 (LRU-refreshed!) is still cached (immediate hit, zero clear) */
    reset_mocks();
    t_guidance_t rg0;
    memset(&rg0, 0, sizeof(rg0));
    rg0.valid_info = (1u << 1) | (1u << 13);
    rg0.route_state = 1u;
    rg0.maneuver_list[0] = 0u;
    rg0.maneuver_list_count = 1u;
    g_cb(proc, dev, ctx, &rg0);
    wait_recs_eq(2, __LINE__);
    assert(g_recs[0].maneuver == OC_HUD_ICON_TURN_LEFT && strcmp(g_recs[1].street, "Step 0") == 0);

    /* Verify 2 (older passed turn) WAS evicted (coalesce expires -> zero clear) */
    t_guidance_t rg2 = rg0;
    rg2.maneuver_list[0] = 2u;
    g_cb(proc, dev, ctx, &rg2);
    wait_recs_eq(4, __LINE__);
    assert(g_recs[2].kind == 1 && g_recs[2].maneuver == 0u);

    /* Restore active 10 [10, 11, 12], push 10 more turns 265..274 -> 10, 11, 12, 13 all survive! */
    reset_mocks();
    g_cb(proc, dev, ctx, &rg10);
    wait_recs_eq(2, __LINE__);
    assert(strcmp(g_recs[1].street, "Step 10") == 0);
    for (uint16_t i = 265u; i < 275u; ++i) {
        t_maneuver_t mn;
        char road[32];
        snprintf(road, sizeof(road), "Step %u", (unsigned)i);
        make_mn(&mn, i, 2u, road);
        m_cb(proc, dev, ctx, &mn);
    }
    const uint16_t keep_idxs[3] = { 11u, 12u, 13u };
    for (int k = 0; k < 3; ++k) {
        t_guidance_t rg = rg0;
        rg.maneuver_list[0] = keep_idxs[k];
        g_cb(proc, dev, ctx, &rg);
        wait_recs_eq(2 + (k + 1) * 2, __LINE__);
        char expect_road[32];
        snprintf(expect_road, sizeof(expect_road), "Step %u", (unsigned)keep_idxs[k]);
        assert(strcmp(g_recs[2 + k * 2 + 1].street, expect_road) == 0);
    }

    assert(eDevMgrDeRegisterProcess(proc, 8u) == 1);
}

static void test_h2_delta_distance_and_unit_semantics(void) {
    void *proc = NULL;
    void *dev = (void *)(uintptr_t)0x2200u;
    void *ctx = (void *)(uintptr_t)0x3200u;
    t_mirror_svc_cbs_t mirror_svc = { orig_enabled_cb, orig_disabled_cb, orig_notify_cb };
    t_svc_cbs_t svc_cbs = { NULL, NULL, NULL, &mirror_svc };
    void *cbs[13];
    memset(cbs, 0, sizeof(cbs));
    cbs[8] = (void *)orig_guidance_cb;
    cbs[9] = (void *)orig_maneuver_cb;

    g_hud_on = 1;
    reset_mocks();
    assert(eDevMgrRegisterProcess(&proc, 8u, &svc_cbs, ctx) == 1);
    assert(eDevMgrRegisterMirroringCallback(proc, cbs, ctx) == 1);
    nav_cb_fn g_cb = (nav_cb_fn)g_captured_cbs[8];
    nav_cb_fn m_cb = (nav_cb_fn)g_captured_cbs[9];
    assert(eDevMgrOpenDevice(proc, dev) == 1);

    t_maneuver_t mn1, mn2, mn3;
    make_mn(&mn1, 1u, 1u, "Oak St");
    make_mn(&mn2, 2u, 2u, "Pine St");
    make_mn(&mn3, 3u, 49u, "Cedar St");
    m_cb(proc, dev, ctx, &mn1);
    m_cb(proc, dev, ctx, &mn2);
    m_cb(proc, dev, ctx, &mn3);

    /* 1. Initial full packet: 500 ft (152 m) -> 5000 FT */
    t_guidance_t rg;
    memset(&rg, 0, sizeof(rg));
    rg.valid_info = (1u << 1) | (1u << 10) | (1u << 11) | (1u << 12) | (1u << 13);
    rg.route_state = 1u;
    rg.dist_to_next = 152u;
    memcpy(rg.dist_to_next_str, "500", 3);
    rg.dist_to_next_str_len = 3u;
    rg.dist_to_next_units = 4u; /* FT */
    rg.maneuver_list[0] = 1u;
    rg.maneuver_list_count = 1u;
    g_cb(proc, dev, ctx, &rg);
    wait_recs_eq(2, __LINE__);
    assert(g_recs[0].dist_tenths == 5000u && g_recs[0].dist_unit == OC_HUD_UNIT_FT);

    /* 2. Delta omitting unchanged DIST_UNITS (only DIST_NEXT + DIST_STR): stays FT, NOT 122 m! */
    memset(&rg, 0, sizeof(rg));
    rg.valid_info = (1u << 10) | (1u << 11);
    rg.dist_to_next = 122u;
    memcpy(rg.dist_to_next_str, "400", 3);
    rg.dist_to_next_str_len = 3u;
    g_cb(proc, dev, ctx, &rg);
    wait_recs_eq(3, __LINE__);
    assert(g_recs[2].kind == 1 && g_recs[2].dist_tenths == 4000u &&
           g_recs[2].dist_unit == OC_HUD_UNIT_FT);

    /* 3. DIST_STR-only delta (omits DIST_UNITS and DIST_NEXT): stays FT, does NOT blank! */
    memset(&rg, 0, sizeof(rg));
    rg.valid_info = (1u << 11);
    memcpy(rg.dist_to_next_str, "300", 3);
    rg.dist_to_next_str_len = 3u;
    g_cb(proc, dev, ctx, &rg);
    wait_recs_eq(4, __LINE__);
    assert(g_recs[3].kind == 1 && g_recs[3].dist_tenths == 3000u &&
           g_recs[3].dist_unit == OC_HUD_UNIT_FT);

    /* 4. DIST_UNITS-only delta (FT -> YD) applies cached "300" with YD */
    memset(&rg, 0, sizeof(rg));
    rg.valid_info = (1u << 12);
    rg.dist_to_next_units = 3u; /* YD */
    g_cb(proc, dev, ctx, &rg);
    wait_recs_eq(5, __LINE__);
    assert(g_recs[4].kind == 1 && g_recs[4].dist_tenths == 3000u &&
           g_recs[4].dist_unit == OC_HUD_UNIT_YD);

    /* 5. Imperial "0.5 mi" active, then DIST_NEXT-only tick (780 m) MUST NOT flip to 780 m! */
    memset(&rg, 0, sizeof(rg));
    rg.valid_info = (1u << 10) | (1u << 11) | (1u << 12);
    rg.dist_to_next = 805u;
    memcpy(rg.dist_to_next_str, "0.5", 3);
    rg.dist_to_next_str_len = 3u;
    rg.dist_to_next_units = 1u; /* MI */
    g_cb(proc, dev, ctx, &rg);
    wait_recs_eq(6, __LINE__);
    assert(g_recs[5].kind == 1 && g_recs[5].dist_tenths == 5u &&
           g_recs[5].dist_unit == OC_HUD_UNIT_MI);

    memset(&rg, 0, sizeof(rg));
    rg.valid_info = (1u << 10);
    rg.dist_to_next = 780u;
    g_cb(proc, dev, ctx, &rg);
    sleep_ms(30u);
    assert(wait_recs(7, 10) == 6); /* no metric flip, no extra send! */

    /* 6. Cross-turn idx_changed keeps cached MI unit while clearing prior turn's dist_str */
    memset(&rg, 0, sizeof(rg));
    rg.valid_info = (1u << 11) | (1u << 13);
    memcpy(rg.dist_to_next_str, "0.3", 3);
    rg.dist_to_next_str_len = 3u;
    rg.maneuver_list[0] = 2u;
    rg.maneuver_list_count = 1u;
    g_cb(proc, dev, ctx, &rg);
    wait_recs_eq(8, __LINE__);
    assert(g_recs[6].kind == 1 && g_recs[6].maneuver == OC_HUD_ICON_TURN_RIGHT &&
           g_recs[6].dist_tenths == 3u && g_recs[6].dist_unit == OC_HUD_UNIT_MI);
    assert(g_recs[7].kind == 2 && strcmp(g_recs[7].street, "Pine St") == 0);

    /* 7. idx_changed with NO distance bits clears distance; subsequent DIST_STR-only reuses MI */
    memset(&rg, 0, sizeof(rg));
    rg.valid_info = (1u << 13);
    rg.maneuver_list[0] = 3u;
    rg.maneuver_list_count = 1u;
    g_cb(proc, dev, ctx, &rg);
    wait_recs_eq(10, __LINE__);
    assert(g_recs[8].kind == 1 && g_recs[8].dist_tenths == 0u &&
           g_recs[8].dist_unit == OC_HUD_UNIT_NONE);
    memset(&rg, 0, sizeof(rg));
    rg.valid_info = (1u << 11);
    memcpy(rg.dist_to_next_str, "0.2", 3);
    rg.dist_to_next_str_len = 3u;
    g_cb(proc, dev, ctx, &rg);
    wait_recs_eq(11, __LINE__);
    assert(g_recs[10].kind == 1 && g_recs[10].dist_tenths == 2u &&
           g_recs[10].dist_unit == OC_HUD_UNIT_MI);

    /* 8. NO_ROUTE clears cached unit too: next route without DIST_UNITS falls back to meters */
    memset(&rg, 0, sizeof(rg));
    rg.valid_info = (1u << 1);
    rg.route_state = 0u; /* NO_ROUTE */
    g_cb(proc, dev, ctx, &rg);
    wait_recs_eq(13, __LINE__);
    assert(g_recs[11].maneuver == 0u);

    m_cb(proc, dev, ctx, &mn1);
    memset(&rg, 0, sizeof(rg));
    rg.valid_info = (1u << 1) | (1u << 10) | (1u << 11) | (1u << 13);
    rg.route_state = 1u;
    rg.dist_to_next = 152u;
    memcpy(rg.dist_to_next_str, "500", 3);
    rg.dist_to_next_str_len = 3u;
    rg.maneuver_list[0] = 1u;
    rg.maneuver_list_count = 1u;
    g_cb(proc, dev, ctx, &rg);
    wait_recs_eq(15, __LINE__);
    assert(g_recs[13].dist_tenths == 1520u && g_recs[13].dist_unit == OC_HUD_UNIT_M);

    /* 9. 256-byte non-NUL dist_to_next_str parsed cleanly & preserved across DIST_UNITS delta */
    memset(&rg, 0, sizeof(rg));
    rg.valid_info = (1u << 11) | (1u << 12);
    memset(rg.dist_to_next_str, ' ', sizeof(rg.dist_to_next_str));
    memcpy(rg.dist_to_next_str, "0.6", 3u);
    rg.dist_to_next_str_len = 256u;
    rg.dist_to_next_units = 1u; /* MI */
    g_cb(proc, dev, ctx, &rg);
    wait_recs_eq(16, __LINE__);
    assert(g_recs[15].kind == 1 && g_recs[15].dist_tenths == 6u &&
           g_recs[15].dist_unit == OC_HUD_UNIT_MI);

    memset(&rg, 0, sizeof(rg));
    rg.valid_info = (1u << 12);
    rg.dist_to_next_units = 0u; /* KM */
    g_cb(proc, dev, ctx, &rg);
    wait_recs_eq(17, __LINE__);
    assert(g_recs[16].kind == 1 && g_recs[16].dist_tenths == 6u &&
           g_recs[16].dist_unit == OC_HUD_UNIT_KM);

    assert(eDevMgrDeRegisterProcess(proc, 8u) == 1);
}

static void test_m2_reroute_clears_stale_maneuver_cache(void) {
    void *proc = NULL;
    void *dev = (void *)(uintptr_t)0x2300u;
    void *ctx = (void *)(uintptr_t)0x3300u;
    t_mirror_svc_cbs_t mirror_svc = { orig_enabled_cb, orig_disabled_cb, orig_notify_cb };
    t_svc_cbs_t svc_cbs = { NULL, NULL, NULL, &mirror_svc };
    void *cbs[13];
    memset(cbs, 0, sizeof(cbs));
    cbs[8] = (void *)orig_guidance_cb;
    cbs[9] = (void *)orig_maneuver_cb;

    g_hud_on = 1;
    reset_mocks();
    assert(eDevMgrRegisterProcess(&proc, 8u, &svc_cbs, ctx) == 1);
    assert(eDevMgrRegisterMirroringCallback(proc, cbs, ctx) == 1);
    nav_cb_fn g_cb = (nav_cb_fn)g_captured_cbs[8];
    nav_cb_fn m_cb = (nav_cb_fn)g_captured_cbs[9];
    assert(eDevMgrOpenDevice(proc, dev) == 1);

    /* Active route paints maneuver 0 = "Old St" */
    t_maneuver_t mn_old, mn_new;
    make_mn(&mn_old, 0u, 1u, "Old St");
    make_mn(&mn_new, 0u, 2u, "New Ave");
    m_cb(proc, dev, ctx, &mn_old);
    t_guidance_t rg;
    memset(&rg, 0, sizeof(rg));
    rg.valid_info = (1u << 1) | (1u << 13);
    rg.route_state = 1u; /* SET */
    rg.maneuver_list[0] = 0u;
    rg.maneuver_list_count = 1u;
    g_cb(proc, dev, ctx, &rg);
    wait_recs_eq(2, __LINE__);
    assert(strcmp(g_recs[1].street, "Old St") == 0);

    /* Transition SET -> REROUTING clears HUD AND clears stale g_mn_cache! */
    t_guidance_t rg_rr;
    memset(&rg_rr, 0, sizeof(rg_rr));
    rg_rr.valid_info = (1u << 1);
    rg_rr.route_state = 5u; /* REROUTING */
    g_cb(proc, dev, ctx, &rg_rr);
    wait_recs_eq(4, __LINE__);
    assert(g_recs[2].maneuver == 0u);

    /* New route Guidance(SET, maneuver_list=[0]) arrives ahead of Maneuver(0):
     * must NOT flash stale "Old St"! Waits in coalesce until "New Ave" arrives. */
    oc_test_cp_hud_freeze_mono(1);
    g_cb(proc, dev, ctx, &rg);
    wait_worker_settled(__LINE__);
    uint32_t d_rr = oc_test_cp_hud_worker_done();
    oc_test_cp_hud_advance_mono_ms(15u);
    wait_worker_done(d_rr + 1u, __LINE__);
    assert(get_rec_count() == 4); /* still holding, did NOT flash Old St! */
    m_cb(proc, dev, ctx, &mn_new);
    oc_test_cp_hud_freeze_mono(0);
    wait_recs_eq(6, __LINE__);
    assert(g_recs[4].maneuver == OC_HUD_ICON_TURN_RIGHT);
    assert(strcmp(g_recs[5].street, "New Ave") == 0);

    /* Second transition SET -> LOADING clears cache; new maneuver sent DURING LOADING
     * survives a repeated LOADING packet! */
    t_guidance_t rg_ld;
    memset(&rg_ld, 0, sizeof(rg_ld));
    rg_ld.valid_info = (1u << 1);
    rg_ld.route_state = 3u; /* LOADING */
    g_cb(proc, dev, ctx, &rg_ld);
    wait_recs_eq(8, __LINE__);
    assert(g_recs[6].maneuver == 0u);

    t_maneuver_t mn_fresh;
    make_mn(&mn_fresh, 0u, 48u, "Fresh Blvd");
    m_cb(proc, dev, ctx, &mn_fresh);
    /* Repeated LOADING packet must NOT wipe mn_fresh */
    g_cb(proc, dev, ctx, &rg_ld);
    g_cb(proc, dev, ctx, &rg);
    wait_recs_eq(10, __LINE__);
    assert(g_recs[8].maneuver == OC_HUD_ICON_SHARP_RIGHT);
    assert(strcmp(g_recs[9].street, "Fresh Blvd") == 0);

    /* Third transition: SET (active idx=0 with distance 500 ft) -> REROUTING carrying
     * MANEUVER_LST=[0] WITHOUT fresh Maneuver 0 must invalidate active turn & distance and
     * clear HUD once coalesce expires (never leave stale Fresh Blvd / 500 ft painted!). */
    t_guidance_t rg_dist;
    memset(&rg_dist, 0, sizeof(rg_dist));
    rg_dist.valid_info = (1u << 1) | (1u << 11) | (1u << 12) | (1u << 13);
    rg_dist.route_state = 1u; /* SET */
    memcpy(rg_dist.dist_to_next_str, "500", 3u);
    rg_dist.dist_to_next_str_len = 3u;
    rg_dist.dist_to_next_units = 4u; /* FT */
    rg_dist.maneuver_list[0] = 0u;
    rg_dist.maneuver_list_count = 1u;
    g_cb(proc, dev, ctx, &rg_dist);
    wait_recs_eq(11, __LINE__);
    assert(g_recs[10].kind == 1 && g_recs[10].dist_tenths == 5000u &&
           g_recs[10].dist_unit == OC_HUD_UNIT_FT);

    t_guidance_t rg_rr_m0;
    memset(&rg_rr_m0, 0, sizeof(rg_rr_m0));
    rg_rr_m0.valid_info = (1u << 1) | (1u << 13);
    rg_rr_m0.route_state = 5u; /* REROUTING */
    rg_rr_m0.maneuver_list[0] = 0u;
    rg_rr_m0.maneuver_list_count = 1u;
    g_cb(proc, dev, ctx, &rg_rr_m0);
    wait_recs_eq(13, __LINE__);
    assert(g_recs[11].kind == 1 && g_recs[11].maneuver == 0u &&
           g_recs[11].dist_tenths == 0u && g_recs[11].dist_unit == OC_HUD_UNIT_NONE &&
           g_recs[11].sync_bit == 0u);
    assert(g_recs[12].kind == 2 && g_recs[12].street[0] == '\0');
    /* Subsequent SET with MANEUVER_LST=[0] and no fresh Maneuver 0 stays cleared */
    uint32_t d_stay = oc_test_cp_hud_worker_done();
    g_cb(proc, dev, ctx, &rg);
    wait_worker_done(d_stay + 1u, __LINE__);
    sleep_ms(80u);
    assert(wait_recs(14, 10) == 13);

    /* Fourth transition: SET (active idx=0 with distance 400 ft) -> REROUTING carrying
     * MANEUVER_LST=[0] followed quickly by fresh Maneuver 0 (no new distance yet) paints the
     * new turn with cleared distance (0 / NONE), NOT stale 400 ft! */
    t_maneuver_t mn_pre, mn_post;
    make_mn(&mn_pre, 0u, 1u, "Pre Reroute");
    make_mn(&mn_post, 0u, 2u, "Post Reroute");
    m_cb(proc, dev, ctx, &mn_pre);
    t_guidance_t rg_pre = rg_dist;
    memcpy(rg_pre.dist_to_next_str, "400", 3u);
    g_cb(proc, dev, ctx, &rg_pre);
    wait_recs_eq(15, __LINE__);
    assert(g_recs[13].kind == 1 && g_recs[13].maneuver == OC_HUD_ICON_TURN_LEFT &&
           g_recs[13].dist_tenths == 4000u && g_recs[13].dist_unit == OC_HUD_UNIT_FT);
    assert(g_recs[14].kind == 2 && strcmp(g_recs[14].street, "Pre Reroute") == 0);

    oc_test_cp_hud_freeze_mono(1);
    g_cb(proc, dev, ctx, &rg_rr_m0);
    wait_worker_settled(__LINE__);
    assert(get_rec_count() == 15); /* holding in coalesce, no premature zero-clear */
    m_cb(proc, dev, ctx, &mn_post);
    oc_test_cp_hud_freeze_mono(0);
    wait_recs_eq(17, __LINE__);
    assert(g_recs[15].kind == 1 && g_recs[15].maneuver == OC_HUD_ICON_TURN_RIGHT &&
           g_recs[15].dist_tenths == 0u && g_recs[15].dist_unit == OC_HUD_UNIT_NONE);
    assert(g_recs[16].kind == 2 && strcmp(g_recs[16].street, "Post Reroute") == 0);

    /* Repeated REROUTING omitting MANEUVER_LST clears g_last_mlist_count so previously listed
     * index 255 does not stay Tier-2 protected over lower index 254 during cache eviction. */
    t_guidance_t rg_rr_m255 = rg_rr_m0;
    rg_rr_m255.maneuver_list[0] = 255u;
    g_cb(proc, dev, ctx, &rg_rr_m255);
    g_cb(proc, dev, ctx, &rg_rr);
    wait_recs_eq(19, __LINE__);
    assert(g_recs[17].kind == 1 && g_recs[17].maneuver == 0u);
    for (uint16_t i = 0u; i < 257u; ++i) {
        t_maneuver_t mn;
        char road[32];
        snprintf(road, sizeof(road), "RR %u", (unsigned)i);
        make_mn(&mn, i, 1u, road);
        m_cb(proc, dev, ctx, &mn);
    }
    t_guidance_t rg_254 = rg;
    rg_254.maneuver_list[0] = 254u;
    g_cb(proc, dev, ctx, &rg_254);
    wait_recs_eq(21, __LINE__);
    assert(strcmp(g_recs[20].street, "RR 254") == 0);
    t_guidance_t rg_255 = rg;
    rg_255.maneuver_list[0] = 255u;
    g_cb(proc, dev, ctx, &rg_255);
    wait_recs_eq(23, __LINE__);
    assert(g_recs[21].kind == 1 && g_recs[21].maneuver == 0u);

    assert(eDevMgrDeRegisterProcess(proc, 8u) == 1);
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

static void wait_diag_contains_at(const char *path, uint32_t min_writes, const char *needle,
                                  char *buf, size_t cap, int timeout_ms, int line) {
    uint64_t start = host_mono_ms();
    buf[0] = '\0';
    uint32_t last_w = 0u;
    for (;;) {
        last_w = oc_test_cp_hud_diag_writes();
        if (last_w >= min_writes && access(path, F_OK) == 0) {
            read_file_str(path, buf, cap);
            if (!needle || strstr(buf, needle) != NULL) return;
        }
        if (host_mono_ms() - start >= (uint64_t)timeout_ms) break;
        sleep_ms(2u);
    }
    fprintf(stderr,
            "line %d: wait_diag_contains timed out after %d ms "
            "(writes=%u want>=%u needle=%s)\ndiag_buf:\n%s\n",
            line, timeout_ms, last_w, min_writes, needle ? needle : "(null)", buf);
    assert(0);
}
#define wait_diag_contains(p, mw, nd, b, c, t) \
    wait_diag_contains_at((p), (mw), (nd), (b), (c), (t), __LINE__)

static void test_l2_d1_d3_atomic_diag_throttle_and_teardown(const char *dir) {
    char max_buf[768];
    size_t max_len = oc_test_cp_hud_format_max(max_buf);
    assert(max_len > 512u && max_len <= 767u);
    assert(max_buf[max_len - 1u] == '\n');
    assert(strstr(max_buf, "sync=4294967295 ts_ms=4294967295\n") != NULL);

    char diag_path[256];
    char diag_tmp[256];
    char diag_buf[1024];
    snprintf(diag_path, sizeof(diag_path), "%s/hud-cp.diag", dir);
    snprintf(diag_tmp, sizeof(diag_tmp), "%s/hud-cp.diag.tmp", dir);
    oc_test_cp_hud_set_diag_paths(diag_path, diag_tmp);

    void *proc = NULL;
    void *other_proc = (void *)(uintptr_t)0x9876u;
    void *dev = (void *)(uintptr_t)0x2400u;
    void *ctx = (void *)(uintptr_t)0x3400u;
    t_mirror_svc_cbs_t mirror_svc = { orig_enabled_cb, orig_disabled_cb, orig_notify_cb };
    t_svc_cbs_t svc_cbs = { NULL, NULL, NULL, &mirror_svc };
    void *cbs[13];
    memset(cbs, 0, sizeof(cbs));
    cbs[8] = (void *)orig_guidance_cb;
    cbs[9] = (void *)orig_maneuver_cb;

    /* 1. Early open_miss before RegisterMirroringCallback flushes atomic .diag immediately */
    g_hud_on = 1;
    g_open_rc = 1;
    reset_mocks();
    assert(eDevMgrOpenDevice(other_proc, dev) == 1);
    assert(access(diag_path, F_OK) == 0);
    assert(access(diag_tmp, F_OK) != 0);
    read_file_str(diag_path, diag_buf, sizeof(diag_buf));
    assert(strstr(diag_buf, "open_miss=1") != NULL);
    uint32_t ts_first = parse_diag_u32(diag_buf, "ts_ms=");
    assert(ts_first > 0u);
    uint32_t cache_miss_before = parse_diag_u32(diag_buf, "cache_miss=");
    uint32_t detach_before = parse_diag_u32(diag_buf, "detach=");
    uint32_t parse_fail_before = parse_diag_u32(diag_buf, "parse_fail=");

    /* 2. D1: chdbus_flush_bounded inspects BYTE/UINT32/INT32/ERROR and ignores SIGNAL/empty/'s' */
    DBusConnection fake_conn = { 1, -1, 0 };
    dbus_mock_reset();
    dbus_mock_push(4, 0, 0u, 0u, 0);               /* SIGNAL (NameAcquired) -> ignored */
    dbus_mock_push(2, (int)'y', 100u, 0u, 0);      /* METHOD_RETURN byte 100 (VBS_OK) */
    dbus_mock_push(2, 0, 0u, 0u, 0);               /* empty METHOD_RETURN -> ignored */
    dbus_mock_push(2, (int)'s', 0u, 0u, 0);        /* non-integer METHOD_RETURN -> ignored */
    dbus_mock_push(2, (int)'y', 42u, 0u, 0);       /* non-100 -> vbs_rc=42, vbs_rc_err=1 */
    dbus_mock_push(3, 0, 0u, 0u, 0);               /* ERROR -> vbs_derr=1 */
    dbus_mock_push(2, (int)'y', 0u, 0u, 0);        /* non-100 -> vbs_rc=0, vbs_rc_err=2 */
    dbus_mock_push(3, 0, 0u, 0u, 0);               /* ERROR -> vbs_derr=2 */
    assert(oc_test_cp_hud_flush_bounded(&fake_conn, 50) == 1);
    assert(g_dbus_unrefs == 8);
    oc_test_cp_hud_diag_write();
    assert(access(diag_tmp, F_OK) != 0);
    read_file_str(diag_path, diag_buf, sizeof(diag_buf));
    assert(strstr(diag_buf, "vbs_derr=2 vbs_rc=0 vbs_rc_err=2") != NULL);

    /* UINT32 ('u') ok & >255 clamping */
    dbus_mock_reset();
    dbus_mock_push(2, (int)'u', 0u, 100u, 0);      /* UINT32 100 -> vbs_rc=100, vbs_rc_err=2 */
    dbus_mock_push(2, (int)'u', 0u, 500u, 0);      /* UINT32 >255 -> clamped 255, vbs_rc_err=3 */
    assert(oc_test_cp_hud_flush_bounded(&fake_conn, 50) == 1);
    assert(g_dbus_unrefs == 2);
    oc_test_cp_hud_diag_write();
    read_file_str(diag_path, diag_buf, sizeof(diag_buf));
    assert(strstr(diag_buf, "vbs_derr=2 vbs_rc=255 vbs_rc_err=3") != NULL);

    /* INT32 ('i') ok, <0 clamping, >255 clamping, valid non-100, and trailing 's' ignored */
    dbus_mock_reset();
    dbus_mock_push(2, (int)'i', 0u, 0u, 100);      /* INT32 100 -> vbs_rc=100, vbs_rc_err=3 */
    assert(oc_test_cp_hud_flush_bounded(&fake_conn, 50) == 1);
    oc_test_cp_hud_diag_write();
    read_file_str(diag_path, diag_buf, sizeof(diag_buf));
    assert(strstr(diag_buf, "vbs_derr=2 vbs_rc=100 vbs_rc_err=3") != NULL);

    dbus_mock_reset();
    dbus_mock_push(2, (int)'i', 0u, 0u, -5);       /* INT32 <0 -> clamped 255, vbs_rc_err=4 */
    assert(oc_test_cp_hud_flush_bounded(&fake_conn, 50) == 1);
    oc_test_cp_hud_diag_write();
    read_file_str(diag_path, diag_buf, sizeof(diag_buf));
    assert(strstr(diag_buf, "vbs_derr=2 vbs_rc=255 vbs_rc_err=4") != NULL);

    dbus_mock_reset();
    dbus_mock_push(2, (int)'i', 0u, 0u, 300);      /* INT32 >255 -> clamped 255, vbs_rc_err=5 */
    dbus_mock_push(2, (int)'i', 0u, 0u, 7);        /* INT32 7 -> vbs_rc=7, vbs_rc_err=6 */
    dbus_mock_push(2, (int)'s', 0u, 0u, 0);        /* non-integer -> ignored, leaves vbs_rc=7 */
    assert(oc_test_cp_hud_flush_bounded(&fake_conn, 50) == 1);
    assert(g_dbus_unrefs == 3);
    oc_test_cp_hud_diag_write();
    read_file_str(diag_path, diag_buf, sizeof(diag_buf));
    assert(strstr(diag_buf, "vbs_derr=2 vbs_rc=7 vbs_rc_err=6") != NULL);

    /* Disconnected connection returns 0 cleanly */
    DBusConnection dead_conn = { 0, -1, 0 };
    assert(oc_test_cp_hud_flush_bounded(&dead_conn, 50) == 0);

    /* 3. D3 + L2 throttling: active turn with comp_id, active_idx, mlcnt, raw_units, parse_fail */
    assert(eDevMgrRegisterProcess(&proc, 8u, &svc_cbs, ctx) == 1);
    assert(eDevMgrRegisterMirroringCallback(proc, cbs, ctx) == 1);
    nav_cb_fn g_cb = (nav_cb_fn)g_captured_cbs[8];
    nav_cb_fn m_cb = (nav_cb_fn)g_captured_cbs[9];
    assert(eDevMgrOpenDevice(proc, dev) == 1);

    /* Uncached maneuver 7 -> increments cache_miss, then maneuver 7 arrives.
     * Freeze the test monotonic clock across the turn flush and 5-tick burst so OS preemption
     * cannot span the 250 ms throttle window mid-burst, then unfreeze to verify the real
     * live-clock delayed throttle flush. */
    oc_test_cp_hud_freeze_mono(1);
    uint32_t w_turn = oc_test_cp_hud_diag_writes();
    t_guidance_t rg;
    memset(&rg, 0, sizeof(rg));
    rg.valid_info = (1u << 0) | (1u << 1) | (1u << 10) | (1u << 11) | (1u << 12) | (1u << 13);
    rg.component_id = 0x5555u;
    rg.route_state = 1u;
    rg.dist_to_next = 152u;
    memcpy(rg.dist_to_next_str, "1\xe2\x85\x93", 4); /* unparseable -> parse_fail +1 */
    rg.dist_to_next_str_len = 4u;
    rg.dist_to_next_units = 4u; /* FT */
    rg.maneuver_list[0] = 7u;
    rg.maneuver_list[1] = 8u;
    rg.maneuver_list_count = 2u;
    g_cb(proc, dev, ctx, &rg);
    t_maneuver_t mn7;
    make_mn(&mn7, 7u, 1u, "Diag Rd");
    m_cb(proc, dev, ctx, &mn7);
    wait_recs_eq(2, __LINE__);
    wait_diag_contains(diag_path, w_turn + 1u, "icon=2 ", diag_buf, sizeof(diag_buf), 4000);
    wait_worker_settled(__LINE__);
    assert(access(diag_tmp, F_OK) != 0);
    assert(strstr(diag_buf, "comp_id=21845") != NULL);
    assert(strstr(diag_buf, "active_idx=7") != NULL);
    assert(strstr(diag_buf, "mlcnt=2") != NULL);
    assert(strstr(diag_buf, "raw_units=4") != NULL);
    assert(parse_diag_u32(diag_buf, "parse_fail=") == parse_fail_before + 1u);
    assert(parse_diag_u32(diag_buf, "cache_miss=") == cache_miss_before + 1u);

    /* Rapid distance ticks on same turn are throttled (< 250 ms test throttle) */
    uint32_t writes_before = oc_test_cp_hud_diag_writes();
    const char *ticks[5] = { "500", "450", "400", "350", "200" };
    for (int i = 0; i < 5; ++i) {
        t_guidance_t tick;
        memset(&tick, 0, sizeof(tick));
        tick.valid_info = (1u << 11);
        memcpy(tick.dist_to_next_str, ticks[i], 3);
        tick.dist_to_next_str_len = 3u;
        g_cb(proc, dev, ctx, &tick);
        wait_recs_eq(2 + i + 1, __LINE__);
    }
    wait_worker_settled(__LINE__);
    uint32_t writes_after_burst = oc_test_cp_hud_diag_writes();
    if (writes_after_burst != writes_before) {
        fprintf(stderr, "line %d: rapid burst was not throttled (before=%u after=%u)\n",
                __LINE__, writes_before, writes_after_burst);
        assert(writes_after_burst == writes_before);
    }
    oc_test_cp_hud_freeze_mono(0);
    wait_diag_contains(diag_path, writes_before + 1u, "dist=2000 unit=5 ", diag_buf,
                       sizeof(diag_buf), 4000);

    /* Regression: 1.2 mi -> 1.0 mi (-2 dist_tenths drop alongside +1 guid_cnt +1 vbs_ok)
     * must NOT cancel out in tick change detection; delayed .diag flush must land! */
    uint32_t w_mi = oc_test_cp_hud_diag_writes();
    t_guidance_t rg_mi;
    memset(&rg_mi, 0, sizeof(rg_mi));
    rg_mi.valid_info = (1u << 11) | (1u << 12);
    memcpy(rg_mi.dist_to_next_str, "1.2", 3u);
    rg_mi.dist_to_next_str_len = 3u;
    rg_mi.dist_to_next_units = 1u; /* MI */
    g_cb(proc, dev, ctx, &rg_mi);
    wait_recs_eq(8, __LINE__);
    wait_diag_contains(diag_path, w_mi + 1u, "dist=12 unit=2 ", diag_buf, sizeof(diag_buf), 4000);

    uint32_t w_drop = oc_test_cp_hud_diag_writes();
    memset(&rg_mi, 0, sizeof(rg_mi));
    rg_mi.valid_info = (1u << 11);
    memcpy(rg_mi.dist_to_next_str, "1.0", 3u);
    rg_mi.dist_to_next_str_len = 3u;
    g_cb(proc, dev, ctx, &rg_mi);
    wait_recs_eq(9, __LINE__);
    wait_diag_contains(diag_path, w_drop + 1u, "dist=10 unit=2 ", diag_buf, sizeof(diag_buf), 4000);

    /* Error-counter increments (parse_fail with unchanged fallback, man_drop, guid_drop)
     * must wake an idle worker immediately regardless of callback count modulo 16. */
    uint32_t w_m = oc_test_cp_hud_diag_writes();
    t_guidance_t rg_m;
    memset(&rg_m, 0, sizeof(rg_m));
    rg_m.valid_info = (1u << 10) | (1u << 11) | (1u << 12);
    rg_m.dist_to_next = 450u;
    memcpy(rg_m.dist_to_next_str, "450", 3u);
    rg_m.dist_to_next_str_len = 3u;
    rg_m.dist_to_next_units = 2u; /* M */
    g_cb(proc, dev, ctx, &rg_m);
    wait_recs_eq(10, __LINE__);
    wait_diag_contains(diag_path, w_m + 1u, "dist=4500 unit=1 ", diag_buf, sizeof(diag_buf), 4000);

    uint32_t pf0 = parse_diag_u32(diag_buf, "parse_fail=");
    uint32_t md0 = parse_diag_u32(diag_buf, "man_drop=");
    uint32_t gd0 = parse_diag_u32(diag_buf, "guid_drop=");
    for (uint32_t k = 1u; k <= 2u; ++k) {
        uint32_t w_err = oc_test_cp_hud_diag_writes();
        t_guidance_t rg_bad = rg_m;
        memcpy(rg_bad.dist_to_next_str, "bad", 3u); /* fallback 450 m == current -> changed=0 */
        g_cb(proc, dev, ctx, &rg_bad);
        char expect[32];
        snprintf(expect, sizeof(expect), "parse_fail=%u\n", pf0 + k);
        wait_diag_contains(diag_path, w_err + 1u, expect, diag_buf, sizeof(diag_buf), 4000);
    }
    for (uint32_t k = 1u; k <= 2u; ++k) {
        uint32_t w_err = oc_test_cp_hud_diag_writes();
        m_cb(other_proc, dev, ctx, &mn7);
        char expect[32];
        snprintf(expect, sizeof(expect), "man_drop=%u ", md0 + k);
        wait_diag_contains(diag_path, w_err + 1u, expect, diag_buf, sizeof(diag_buf), 4000);
    }
    for (uint32_t k = 1u; k <= 2u; ++k) {
        uint32_t w_err = oc_test_cp_hud_diag_writes();
        g_cb(other_proc, dev, ctx, &rg_m);
        char expect[32];
        snprintf(expect, sizeof(expect), "guid_drop=%u ", gd0 + k);
        wait_diag_contains(diag_path, w_err + 1u, expect, diag_buf, sizeof(diag_buf), 4000);
    }

    /* 4. Detach increments detach and flushes immediately; post-loop teardown flushes zero-clear */
    uint32_t w_close = oc_test_cp_hud_diag_writes();
    assert(eDevMgrCloseDevice(proc, dev) == 1);
    wait_recs_eq(12, __LINE__);
    wait_diag_contains(diag_path, w_close + 1u, "icon=0 dist=0 unit=0 sync=0", diag_buf,
                       sizeof(diag_buf), 4000);
    assert(parse_diag_u32(diag_buf, "detach=") == detach_before + 1u);

    /* Active frame torn down directly by DeRegisterProcess flushes post-loop teardown zero-clear
     * with active_idx=-1 and mlcnt=0 reset before the final .diag write. */
    assert(eDevMgrOpenDevice(proc, dev) == 1);
    m_cb(proc, dev, ctx, &mn7);
    memset(&rg, 0, sizeof(rg));
    rg.valid_info = (1u << 1) | (1u << 11) | (1u << 12) | (1u << 13);
    rg.route_state = 1u;
    memcpy(rg.dist_to_next_str, "300", 3);
    rg.dist_to_next_str_len = 3u;
    rg.dist_to_next_units = 4u;
    rg.maneuver_list[0] = 7u;
    rg.maneuver_list_count = 1u;
    g_cb(proc, dev, ctx, &rg);
    wait_recs_eq(14, __LINE__);
    assert(eDevMgrDeRegisterProcess(proc, 8u) == 1);
    assert(access(diag_tmp, F_OK) != 0);
    read_file_str(diag_path, diag_buf, sizeof(diag_buf));
    assert(strstr(diag_buf, "active_idx=-1 mlcnt=0") != NULL);
    assert(strstr(diag_buf, "icon=0 dist=0 unit=0 sync=0") != NULL);
    uint32_t ts_last = parse_diag_u32(diag_buf, "ts_ms=");
    assert(ts_last > 0u);
    assert((int32_t)(ts_last - ts_first) >= 0);

    oc_test_cp_hud_set_diag_paths(NULL, NULL);
}

int main(int argc, char **argv) {
    assert(argc == 2);
    test_maneuver_and_distance_mapping();
    test_lifecycle_cache_and_recovery();
    test_h1_maneuver_cache_capacity_lru_and_eviction();
    test_h2_delta_distance_and_unit_semantics();
    test_m2_reroute_clears_stale_maneuver_cache();
    test_l2_d1_d3_atomic_diag_throttle_and_teardown(argv[1]);
    puts("CarPlay HUD host tests PASSED");
    return 0;
}
""",
            encoding="utf-8",
        )
        exe = self.folder / "test_carplay_hud"
        cmd = [
            "clang",
            "-O1",
            "-g",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-fsanitize=address,undefined",
            "-fno-sanitize-recover=all",
            "-DOC_CARPLAY_HUD_HOST_TEST",
            "-DOC_CP_HUD_RECONNECT_MS=80u",
            "-DOC_CP_HUD_COALESCE_MS=60u",
            "-DOC_CP_HUD_DIAG_THROTTLE_MS=250u",
            f"-I{ROOT / 'cmu/features/carplay'}",
            str(harness),
            str(ROOT / "cmu/features/carplay/hud.c"),
            "-pthread",
            "-o",
            str(exe),
        ]
        if sys.platform == "darwin":
            cmd.append("-fno-omit-frame-pointer")
        build = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(
            build.returncode,
            0,
            f"clang failed (exit={build.returncode}):\n"
            f"stdout:\n{build.stdout}\nstderr:\n{build.stderr}",
        )
        res = subprocess.run(
            [str(exe), str(self.folder)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(
            res.returncode,
            0,
            f"test_carplay_hud failed (exit={res.returncode}):\n"
            f"stdout:\n{res.stdout}\nstderr:\n{res.stderr}",
        )
        self.assertIn("CarPlay HUD host tests PASSED", res.stdout)


if __name__ == "__main__":
    unittest.main()

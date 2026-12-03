/* SPDX-License-Identifier: AGPL-3.0-or-later */
/*
 * Android Auto Turn-by-Turn Navigation -> Mazda Active Driving Display (HUD).
 *
 * Linked into aa.so alongside touch.c and wireless.c. Works identically over
 * both Wired USB Android Auto and Wireless Android Auto:
 *
 *   1. touch.c splices <navigation><subscribe>TRUE</subscribe>
 *      <cluster_type>ENUM</cluster_type><min_interval>500</min_interval>
 *      </navigation> into /tmp/open-connect/feature/aa.xml when hud-nav is on.
 *   2. aap_create_session copies AAP_CallbackStruct to handle+0x20; slot 10
 *      (cbs+0x28 -> handle+0x48, nav_cb) receives NavigationStatus (0x500),
 *      NavigationNextTurn (0x501), and NavigationNextTurnDistance (0x502)
 *      from libaap_interface.so (slot 18 / handle+0x68 is user_ctx).
 *   3. nav_cb translates events into a compact oc_hud_frame_t under a leaf
 *      mutex (< 1 us, never blocks libaap_interface.so's THREAD_700) and wakes
 *      a dedicated worker thread via a non-blocking pipe.
 *   4. The worker thread maintains a private bounded connection to Mazda's
 *      /tmp/dbus_service_socket and emits com.jci.vbs.navi.SetHUDDisplayMsgReq
 *      (uqyqyy) + com.jci.vbs.navi.tmc.SetHUD_Display_Msg2 (sy), clearing the
 *      HUD cleanly on nav stop, session stop, wireless disconnect, or destroy.
 *
 * ELF constraint for Mazda v74 glibc 2.13:
 *   Zero .init_array, zero R_ARM_RELATIVE, zero __aeabi_* helpers, and zero
 *   new external library symbols beyond aa.so's existing libdbus/libc set.
 */
#include "aa-internal.h"
#include "../hud/vbs-hud.h"

#ifdef OC_AA_HUD_HOST_TEST
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <stdio.h>
#include <time.h>
#include <unistd.h>
#define OC_HERRNO errno
#define OC_HO_RDONLY O_RDONLY
#define OC_HO_WRONLY O_WRONLY
#define OC_HO_CREAT O_CREAT
#define OC_HO_TRUNC O_TRUNC
#define OC_HO_NOFOLLOW O_NOFOLLOW
#define OC_HO_CLOEXEC O_CLOEXEC
#define OC_HF_GETFL F_GETFL
#define OC_HF_SETFL F_SETFL
#define OC_HF_SETFD F_SETFD
#define OC_HO_NONBLOCK O_NONBLOCK
#define OC_HFD_CLOEXEC FD_CLOEXEC
#define OC_HPOLLIN POLLIN
#define OC_HPOLLOUT POLLOUT
#define OC_HPOLLERR POLLERR
#define OC_HPOLLHUP POLLHUP
#define OC_HPOLLNVAL POLLNVAL
#define OC_HEINTR EINTR
#define OC_HCLOCK_MONOTONIC CLOCK_MONOTONIC
typedef pthread_mutex_t oc_hmutex_t;
typedef pthread_attr_t oc_hattr_t;
typedef pthread_t oc_hthread_t;
typedef struct pollfd oc_hpollfd_t;
typedef struct timespec oc_htimespec_t;
typedef ssize_t oc_hssize_t;
#else
#define OC_HO_RDONLY 0
#define OC_HO_WRONLY 01
#define OC_HO_CREAT 0100
#define OC_HO_TRUNC 01000
#define OC_HO_NOFOLLOW 0100000
#define OC_HO_CLOEXEC 02000000
#define OC_HF_SETFD 2
#define OC_HF_GETFL 3
#define OC_HF_SETFL 4
#define OC_HO_NONBLOCK 04000
#define OC_HFD_CLOEXEC 1
#define OC_HPOLLIN 0x0001
#define OC_HPOLLOUT 0x0004
#define OC_HPOLLERR 0x0008
#define OC_HPOLLHUP 0x0010
#define OC_HPOLLNVAL 0x0020
#define OC_HEINTR 4
#define OC_HCLOCK_MONOTONIC 1

typedef struct {
    long long opaque[16];
} oc_hmutex_t;

typedef struct {
    long long opaque[16];
} oc_hattr_t;

typedef unsigned long oc_hthread_t;

typedef struct {
    int fd;
    short events;
    short revents;
} oc_hpollfd_t;

typedef struct {
    long tv_sec;
    long tv_nsec;
} oc_htimespec_t;

typedef long oc_hssize_t;

extern int *__errno_location(void);
#define OC_HERRNO (*__errno_location())

extern int pthread_mutex_init(oc_hmutex_t *m, const void *attr);
extern int pthread_mutex_lock(oc_hmutex_t *m);
extern int pthread_mutex_unlock(oc_hmutex_t *m);
extern int pthread_attr_init(oc_hattr_t *attr);
extern int pthread_attr_setstacksize(oc_hattr_t *attr, size_t stacksize);
extern int pthread_attr_destroy(oc_hattr_t *attr);
extern int pthread_create(oc_hthread_t *t, const oc_hattr_t *attr, void *(*fn)(void *), void *arg);
extern int pthread_join(oc_hthread_t t, void **retval);

extern int open(const char *path, int flags, ...);
extern int close(int fd);
extern int fcntl(int fd, int cmd, ...);
extern oc_hssize_t read(int fd, void *buf, size_t count);
extern oc_hssize_t write(int fd, const void *buf, size_t count);
extern int rename(const char *oldpath, const char *newpath);
extern int unlink(const char *path);
extern int pipe(int fds[2]);
extern int poll(oc_hpollfd_t *fds, unsigned long nfds, int timeout);
extern int clock_gettime(int clk_id, oc_htimespec_t *tp);
#endif

/* Minimal libdbus-1.so.3 ABI declarations (same subset already in aa.so). */
typedef struct DBusConnection DBusConnection;
typedef struct DBusMessage DBusMessage;

typedef struct {
    const char *name;
    const char *message;
    unsigned int dummy1;
    void *padding1;
} oc_hdbus_error_t;

typedef struct {
    void *p[16];
    uint32_t u[16];
} oc_hdbus_iter_t;

#define OC_HDBUS_TYPE_BYTE   ((int)'y')
#define OC_HDBUS_TYPE_INT32  ((int)'i')
#define OC_HDBUS_TYPE_UINT16 ((int)'q')
#define OC_HDBUS_TYPE_UINT32 ((int)'u')
#define OC_HDBUS_TYPE_STRING ((int)'s')
#define OC_HDBUS_TYPE_STRUCT ((int)'r')

#define OC_HDBUS_MSG_METHOD_RETURN 2
#define OC_HDBUS_MSG_ERROR         3
#define OC_VBS_OK                  100u

extern uint32_t dbus_connection_get_is_connected(DBusConnection *conn);
extern uint32_t dbus_connection_has_messages_to_send(DBusConnection *conn);
extern uint32_t dbus_connection_read_write(DBusConnection *conn, int timeout_ms);
extern DBusMessage *dbus_connection_pop_message(DBusConnection *conn);
extern uint32_t dbus_connection_get_unix_fd(DBusConnection *conn, int *fd);
extern int dbus_message_get_type(DBusMessage *msg);
extern void dbus_message_unref(DBusMessage *msg);
extern uint32_t dbus_message_iter_init(DBusMessage *msg, oc_hdbus_iter_t *iter);
extern int dbus_message_iter_get_arg_type(oc_hdbus_iter_t *iter);
extern void dbus_message_iter_get_basic(oc_hdbus_iter_t *iter, void *val);

#ifndef OC_AA_HUD_HOST_TEST
extern void dbus_error_init(oc_hdbus_error_t *err);
extern void dbus_error_free(oc_hdbus_error_t *err);
extern uint32_t dbus_error_is_set(const oc_hdbus_error_t *err);
extern DBusConnection *dbus_connection_open_private(const char *addr, oc_hdbus_error_t *err);
extern void dbus_connection_close(DBusConnection *conn);
extern void dbus_connection_unref(DBusConnection *conn);
extern uint32_t dbus_connection_send(DBusConnection *conn, DBusMessage *msg, uint32_t *serial);
extern DBusMessage *dbus_connection_send_with_reply_and_block(
    DBusConnection *conn, DBusMessage *msg, int timeout_ms, oc_hdbus_error_t *err);
extern DBusMessage *dbus_message_new_method_call(
    const char *dest, const char *path, const char *iface, const char *method);
extern void dbus_message_iter_init_append(DBusMessage *msg, oc_hdbus_iter_t *iter);
extern uint32_t dbus_message_iter_append_basic(oc_hdbus_iter_t *iter, int type, const void *val);
extern uint32_t dbus_message_iter_open_container(
    oc_hdbus_iter_t *iter, int type, const char *sig, oc_hdbus_iter_t *sub);
extern uint32_t dbus_message_iter_close_container(oc_hdbus_iter_t *iter, oc_hdbus_iter_t *sub);
extern void dbus_message_iter_abandon_container(oc_hdbus_iter_t *iter, oc_hdbus_iter_t *sub);
#endif

#define OC_HPOLL_STOP (OC_HPOLLIN | OC_HPOLLHUP | OC_HPOLLERR | OC_HPOLLNVAL)
#define OC_HUD_COALESCE_MS 50u
#ifndef OC_HUD_RECONNECT_MS
#define OC_HUD_RECONNECT_MS 2000u
#endif
#ifndef OC_HUD_DIAG_THROTTLE_MS
#define OC_HUD_DIAG_THROTTLE_MS 3000u
#endif

/* Verified Mazda v74 libaap_interface.so nav_cb event IDs (0x500..0x502). */
enum {
    OC_AAP_NAV_EV_STATUS   = 0x0500u,
    OC_AAP_NAV_EV_TURN     = 0x0501u,
    OC_AAP_NAV_EV_DISTANCE = 0x0502u
};

/* Verified NavigationStatus_NavigationStatusEnum from aap_service .rodata. */
enum {
    OC_AAP_NAV_UNAVAILABLE = 0u,
    OC_AAP_NAV_ACTIVE      = 1u,
    OC_AAP_NAV_INACTIVE    = 2u
};

/* Verified NavigationNextTurnEvent_TurnSide from aap_service .rodata. */
enum {
    OC_AAP_SIDE_LEFT        = 1u,
    OC_AAP_SIDE_RIGHT       = 2u,
    OC_AAP_SIDE_UNSPECIFIED = 3u
};

/* Verified aap_service NavCallbacks::navigationNextTurnCallback (0x3cf50..0x3cffc)
 * remapped NextTurnEnum values delivered to libaap_interface.so (protobuf 16/17/19
 * are compacted to 15/16/17). */
enum {
    OC_AAP_TURN_UNKNOWN                   = 0u,
    OC_AAP_TURN_DEPART                    = 1u,
    OC_AAP_TURN_NAME_CHANGE               = 2u,
    OC_AAP_TURN_SLIGHT                    = 3u,
    OC_AAP_TURN_NORMAL                    = 4u,
    OC_AAP_TURN_SHARP                     = 5u,
    OC_AAP_TURN_UTURN                     = 6u,
    OC_AAP_TURN_ON_RAMP                   = 7u,
    OC_AAP_TURN_OFF_RAMP                  = 8u,
    OC_AAP_TURN_FORK                      = 9u,
    OC_AAP_TURN_MERGE                     = 10u,
    OC_AAP_TURN_ROUNDABOUT_ENTER          = 11u,
    OC_AAP_TURN_ROUNDABOUT_EXIT           = 12u,
    OC_AAP_TURN_ROUNDABOUT_ENTER_AND_EXIT = 13u,
    OC_AAP_TURN_STRAIGHT                  = 14u,
    OC_AAP_TURN_FERRY_BOAT                = 15u,
    OC_AAP_TURN_FERRY_TRAIN               = 16u,
    OC_AAP_TURN_DESTINATION               = 17u
};

/* Verified NavigationNextTurnDistanceEvent_DistanceUnits from aap_service .rodata. */
enum {
    OC_AAP_UNIT_UNKNOWN       = 0u,
    OC_AAP_UNIT_METERS        = 1u,
    OC_AAP_UNIT_KILOMETERS    = 2u,
    OC_AAP_UNIT_KILOMETERS_P1 = 3u,
    OC_AAP_UNIT_MILES         = 4u,
    OC_AAP_UNIT_MILES_P1      = 5u,
    OC_AAP_UNIT_FEET          = 6u,
    OC_AAP_UNIT_YARDS         = 7u
};

/*
 * Verified 36-byte ARMv7 AAP_NavData union passed to aap_cbs[10] (cbs+0x28,
 * copied to handle+0x48 by aap_create_session at 0x17978) by libaap_interface.so
 * (provide_callback_to_application case 12, 0x14cb0..0x14f84) and packed by
 * aap_service (NavCallbacks 0x3cb34..0x3d244).
 */
typedef struct {
    uint32_t event_type;
    uint32_t status;
} oc_aap_nav_status_t;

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
} oc_aap_nav_turn_t;

typedef struct {
    uint32_t event_type;
    int32_t distance_meters;
    int32_t time_to_turn_sec;
    int32_t display_distance_e3;
    uint32_t display_distance_unit;
} oc_aap_nav_dist_t;

typedef union {
    uint32_t event_type;
    oc_aap_nav_status_t status;
    oc_aap_nav_turn_t turn;
    oc_aap_nav_dist_t dist;
} oc_aap_nav_data_t;

#ifndef OC_AA_HUD_HOST_TEST
_Static_assert(sizeof(oc_aap_nav_turn_t) == 36u, "ARMv7 AAP_NavTurn layout must be 36 B");
_Static_assert(__builtin_offsetof(oc_aap_nav_turn_t, road) == 0x04u, "road offset");
_Static_assert(__builtin_offsetof(oc_aap_nav_turn_t, road_len) == 0x08u, "road_len offset");
_Static_assert(__builtin_offsetof(oc_aap_nav_turn_t, turn_side) == 0x0cu, "turn_side offset");
_Static_assert(__builtin_offsetof(oc_aap_nav_turn_t, turn_event) == 0x10u, "turn_event offset");
_Static_assert(__builtin_offsetof(oc_aap_nav_turn_t, image) == 0x14u, "image offset");
_Static_assert(__builtin_offsetof(oc_aap_nav_turn_t, image_len) == 0x18u, "image_len offset");
_Static_assert(__builtin_offsetof(oc_aap_nav_turn_t, turn_angle) == 0x1cu, "turn_angle offset");
_Static_assert(__builtin_offsetof(oc_aap_nav_turn_t, turn_number) == 0x20u, "turn_number offset");
_Static_assert(__builtin_offsetof(oc_aap_nav_dist_t, distance_meters) == 0x04u, "dist_m offset");
_Static_assert(__builtin_offsetof(oc_aap_nav_dist_t, display_distance_e3) == 0x0cu, "e3 offset");
_Static_assert(__builtin_offsetof(oc_aap_nav_dist_t, display_distance_unit) == 0x10u, "unit offset");
#endif

typedef void (*aap_nav_cb_t)(void *ctx, const void *data);

#ifdef OC_AA_HUD_HOST_TEST
extern int mock_hud_enabled(void);
extern int mock_hud_send_msg1(uint32_t maneuver, uint16_t dist_tenths, uint8_t dist_unit,
                              uint16_t speed_limit, uint8_t speed_unit, uint8_t sync_bit);
extern int mock_hud_send_msg2(const char *street, uint8_t sync_bit);
#endif

/*
 * Lock order:
 *   g_hud_life_lock — outer mutex serializing worker start/stop/join.
 *   g_hud_lock      — strict inner leaf mutex protecting desired HUD state,
 *                     original callback pointer, and wake pipe write fd.
 *                     NEVER held across D-Bus I/O, file I/O, OEM callbacks, or join.
 *   g_hud_diag_lock — standalone leaf mutex serializing .diag snapshots and atomic
 *                     .diag.tmp writes; NEVER acquired while holding g_hud_lock or
 *                     g_hud_life_lock.
 */
static oc_hmutex_t g_hud_life_lock;
static oc_hmutex_t g_hud_lock;
static oc_hmutex_t g_hud_diag_lock;
static int g_hud_sync_state;
static int g_hud_enabled_cache;

static aap_nav_cb_t g_orig_nav_cb;
static void *g_hud_handle;
static int g_hud_thread_alive;
static oc_hthread_t g_hud_thread;
static int g_hud_stop_pipe[2] = {-1, -1};
static int g_hud_wake_pipe[2] = {-1, -1};

/* Desired HUD state maintained by nav_cb (read by worker thread). */
static int g_nav_active;
static int g_have_turn;
static int g_have_dist;
static int g_waiting_dist;
static uint32_t g_wait_dist_until_ms;
static uint32_t g_desired_maneuver;
static uint16_t g_desired_dist_tenths;
static uint8_t g_desired_dist_unit;
static char g_desired_street[OC_HUD_STREET_CAP];
static uint32_t g_desired_seq;
static int g_hud_ever_sent;

/* Lightweight runtime diagnostic counters written to /tmp/open-connect/hud-aa.diag. */
static uint32_t g_diag_wrap_cnt;
static uint32_t g_diag_sess_cnt;
static uint32_t g_diag_ev_status;
static uint32_t g_diag_ev_turn;
static uint32_t g_diag_ev_dist;
static uint32_t g_diag_last_status;
static uint32_t g_diag_turn_ev;
static uint32_t g_diag_side;
static int32_t g_diag_angle = -1;
static int32_t g_diag_num = -1;
static uint32_t g_diag_road_len;
static int32_t g_diag_dist_m = -1;
static int32_t g_diag_dist_e3 = -1;
static uint32_t g_diag_aa_unit;
static uint32_t g_diag_vbs_ok;
static uint32_t g_diag_vbs_err;
static uint32_t g_diag_vbs_derr;
static int32_t g_diag_vbs_rc = -1;
static uint32_t g_diag_vbs_rc_err;
static uint32_t g_diag_last_icon;
static uint32_t g_diag_last_dist;
static uint32_t g_diag_last_unit;
static uint32_t g_diag_last_sync;
int oc_aa_hud_enabled(void);
static void hud_ensure_sync(void);
static uint32_t hud_now_ms(void);

typedef struct {
    uint32_t en;
    uint32_t wrap;
    uint32_t sess;
    uint32_t ev_st;
    uint32_t last_st;
    uint32_t ev_tn;
    uint32_t ev_ds;
    uint32_t turn_ev;
    uint32_t side;
    int32_t angle;
    int32_t num;
    uint32_t road_len;
    int32_t dist_m;
    int32_t dist_e3;
    uint32_t aa_unit;
    uint32_t vbs_ok;
    uint32_t vbs_err;
    uint32_t vbs_derr;
    int32_t vbs_rc;
    uint32_t vbs_rc_err;
    uint32_t icon;
    uint32_t dist;
    uint32_t unit;
    uint32_t sync;
    uint32_t ts_ms;
} oc_aa_hud_diag_snap_t;

static size_t format_hud_diag(char buf[512], const oc_aa_hud_diag_snap_t *s) {
    size_t pos = 0u;
    oc_hud_buf_str(buf, 512u, &pos, "en=");
    oc_hud_buf_u32(buf, 512u, &pos, s->en);
    oc_hud_buf_str(buf, 512u, &pos, " wrap=");
    oc_hud_buf_u32(buf, 512u, &pos, s->wrap);
    oc_hud_buf_str(buf, 512u, &pos, " sess=");
    oc_hud_buf_u32(buf, 512u, &pos, s->sess);
    oc_hud_buf_str(buf, 512u, &pos, "\nev_st=");
    oc_hud_buf_u32(buf, 512u, &pos, s->ev_st);
    oc_hud_buf_str(buf, 512u, &pos, " last_st=");
    oc_hud_buf_u32(buf, 512u, &pos, s->last_st);
    oc_hud_buf_str(buf, 512u, &pos, " ev_tn=");
    oc_hud_buf_u32(buf, 512u, &pos, s->ev_tn);
    oc_hud_buf_str(buf, 512u, &pos, " ev_ds=");
    oc_hud_buf_u32(buf, 512u, &pos, s->ev_ds);
    oc_hud_buf_str(buf, 512u, &pos, "\nturn_ev=");
    oc_hud_buf_u32(buf, 512u, &pos, s->turn_ev);
    oc_hud_buf_str(buf, 512u, &pos, " side=");
    oc_hud_buf_u32(buf, 512u, &pos, s->side);
    oc_hud_buf_str(buf, 512u, &pos, " angle=");
    oc_hud_buf_i32(buf, 512u, &pos, s->angle);
    oc_hud_buf_str(buf, 512u, &pos, " num=");
    oc_hud_buf_i32(buf, 512u, &pos, s->num);
    oc_hud_buf_str(buf, 512u, &pos, " road_len=");
    oc_hud_buf_u32(buf, 512u, &pos, s->road_len);
    oc_hud_buf_str(buf, 512u, &pos, " dist_m=");
    oc_hud_buf_i32(buf, 512u, &pos, s->dist_m);
    oc_hud_buf_str(buf, 512u, &pos, " dist_e3=");
    oc_hud_buf_i32(buf, 512u, &pos, s->dist_e3);
    oc_hud_buf_str(buf, 512u, &pos, " aa_unit=");
    oc_hud_buf_u32(buf, 512u, &pos, s->aa_unit);
    oc_hud_buf_str(buf, 512u, &pos, "\nvbs_ok=");
    oc_hud_buf_u32(buf, 512u, &pos, s->vbs_ok);
    oc_hud_buf_str(buf, 512u, &pos, " vbs_err=");
    oc_hud_buf_u32(buf, 512u, &pos, s->vbs_err);
    oc_hud_buf_str(buf, 512u, &pos, " vbs_derr=");
    oc_hud_buf_u32(buf, 512u, &pos, s->vbs_derr);
    oc_hud_buf_str(buf, 512u, &pos, " vbs_rc=");
    oc_hud_buf_i32(buf, 512u, &pos, s->vbs_rc);
    oc_hud_buf_str(buf, 512u, &pos, " vbs_rc_err=");
    oc_hud_buf_u32(buf, 512u, &pos, s->vbs_rc_err);
    oc_hud_buf_str(buf, 512u, &pos, " icon=");
    oc_hud_buf_u32(buf, 512u, &pos, s->icon);
    oc_hud_buf_str(buf, 512u, &pos, " dist=");
    oc_hud_buf_u32(buf, 512u, &pos, s->dist);
    oc_hud_buf_str(buf, 512u, &pos, " unit=");
    oc_hud_buf_u32(buf, 512u, &pos, s->unit);
    oc_hud_buf_str(buf, 512u, &pos, " sync=");
    oc_hud_buf_u32(buf, 512u, &pos, s->sync);
    oc_hud_buf_str(buf, 512u, &pos, " ts_ms=");
    oc_hud_buf_u32(buf, 512u, &pos, s->ts_ms);
    oc_hud_buf_str(buf, 512u, &pos, "\n");
    return pos;
}

#ifdef OC_AA_HUD_HOST_TEST
static char g_test_hud_diag_path[256];
static char g_test_hud_diag_tmp[256];
static uint32_t g_test_hud_diag_writes;

void oc_test_hud_set_diag_paths(const char *path, const char *tmp_path) {
    hud_ensure_sync();
    pthread_mutex_lock(&g_hud_diag_lock);
    oc_aa_strlcpy(g_test_hud_diag_path, path ? path : "", sizeof(g_test_hud_diag_path));
    oc_aa_strlcpy(g_test_hud_diag_tmp, tmp_path ? tmp_path : "", sizeof(g_test_hud_diag_tmp));
    __atomic_store_n(&g_test_hud_diag_writes, 0u, __ATOMIC_RELEASE);
    pthread_mutex_unlock(&g_hud_diag_lock);
}

uint32_t oc_test_hud_diag_writes(void) {
    return __atomic_load_n(&g_test_hud_diag_writes, __ATOMIC_ACQUIRE);
}

size_t oc_test_hud_format_max(char buf[512]) {
    oc_aa_hud_diag_snap_t s;
    s.en = 1u;
    s.wrap = 0xffffffffu;
    s.sess = 0xffffffffu;
    s.ev_st = 0xffffffffu;
    s.last_st = 0xffffffffu;
    s.ev_tn = 0xffffffffu;
    s.ev_ds = 0xffffffffu;
    s.turn_ev = 0xffffffffu;
    s.side = 0xffffffffu;
    s.angle = -2147483647 - 1;
    s.num = -2147483647 - 1;
    s.road_len = 0xffffffffu;
    s.dist_m = -2147483647 - 1;
    s.dist_e3 = -2147483647 - 1;
    s.aa_unit = 0xffffffffu;
    s.vbs_ok = 0xffffffffu;
    s.vbs_err = 0xffffffffu;
    s.vbs_derr = 0xffffffffu;
    s.vbs_rc = -2147483647 - 1;
    s.vbs_rc_err = 0xffffffffu;
    s.icon = 0xffffffffu;
    s.dist = 0xffffffffu;
    s.unit = 0xffffffffu;
    s.sync = 0xffffffffu;
    s.ts_ms = 0xffffffffu;
    return format_hud_diag(buf, &s);
}
#endif

static int hud_write_atomic_file(const char *tmp_path, const char *dst_path,
                                 const char *buf, size_t len) {
    int fd = open(tmp_path,
                  OC_HO_WRONLY | OC_HO_CREAT | OC_HO_TRUNC | OC_HO_NOFOLLOW | OC_HO_NONBLOCK |
                      OC_HO_CLOEXEC,
                  0644);
    if (fd < 0) return 0;
    size_t off = 0u;
    int ok = 1;
    while (off < len) {
        oc_hssize_t n = write(fd, buf + off, len - off);
        if (n < 0 && OC_HERRNO == OC_HEINTR) continue;
        if (n <= 0) {
            ok = 0;
            break;
        }
        off += (size_t)n;
    }
    if (close(fd) < 0) ok = 0;
    if (!ok || rename(tmp_path, dst_path) != 0) {
        (void)unlink(tmp_path);
        return 0;
    }
    return 1;
}

static void hud_diag_write(void) {
    hud_ensure_sync();
    pthread_mutex_lock(&g_hud_diag_lock);
    oc_aa_hud_diag_snap_t s;
    s.en = oc_aa_hud_enabled() ? 1u : 0u;
    s.wrap = __atomic_load_n(&g_diag_wrap_cnt, __ATOMIC_RELAXED);
    s.sess = __atomic_load_n(&g_diag_sess_cnt, __ATOMIC_RELAXED);
    s.ev_st = __atomic_load_n(&g_diag_ev_status, __ATOMIC_RELAXED);
    s.last_st = __atomic_load_n(&g_diag_last_status, __ATOMIC_RELAXED);
    s.ev_tn = __atomic_load_n(&g_diag_ev_turn, __ATOMIC_RELAXED);
    s.ev_ds = __atomic_load_n(&g_diag_ev_dist, __ATOMIC_RELAXED);
    s.turn_ev = __atomic_load_n(&g_diag_turn_ev, __ATOMIC_RELAXED);
    s.side = __atomic_load_n(&g_diag_side, __ATOMIC_RELAXED);
    s.angle = __atomic_load_n(&g_diag_angle, __ATOMIC_RELAXED);
    s.num = __atomic_load_n(&g_diag_num, __ATOMIC_RELAXED);
    s.road_len = __atomic_load_n(&g_diag_road_len, __ATOMIC_RELAXED);
    s.dist_m = __atomic_load_n(&g_diag_dist_m, __ATOMIC_RELAXED);
    s.dist_e3 = __atomic_load_n(&g_diag_dist_e3, __ATOMIC_RELAXED);
    s.aa_unit = __atomic_load_n(&g_diag_aa_unit, __ATOMIC_RELAXED);
    s.vbs_ok = __atomic_load_n(&g_diag_vbs_ok, __ATOMIC_RELAXED);
    s.vbs_err = __atomic_load_n(&g_diag_vbs_err, __ATOMIC_RELAXED);
    s.vbs_derr = __atomic_load_n(&g_diag_vbs_derr, __ATOMIC_RELAXED);
    s.vbs_rc = __atomic_load_n(&g_diag_vbs_rc, __ATOMIC_RELAXED);
    s.vbs_rc_err = __atomic_load_n(&g_diag_vbs_rc_err, __ATOMIC_RELAXED);
    s.icon = __atomic_load_n(&g_diag_last_icon, __ATOMIC_RELAXED);
    s.dist = __atomic_load_n(&g_diag_last_dist, __ATOMIC_RELAXED);
    s.unit = __atomic_load_n(&g_diag_last_unit, __ATOMIC_RELAXED);
    s.sync = __atomic_load_n(&g_diag_last_sync, __ATOMIC_RELAXED);
    s.ts_ms = hud_now_ms();
    char buf[512];
    size_t pos = format_hud_diag(buf, &s);

#ifdef OC_AA_HUD_HOST_TEST
    if (g_test_hud_diag_path[0] && g_test_hud_diag_tmp[0]) {
        if (hud_write_atomic_file(g_test_hud_diag_tmp, g_test_hud_diag_path, buf, pos)) {
            __atomic_add_fetch(&g_test_hud_diag_writes, 1u, __ATOMIC_RELEASE);
        }
    }
#else
    static const char kDiag[] = "/tmp/open-connect/hud-aa.diag";
    static const char kDiagTmp[] = "/tmp/open-connect/hud-aa.diag.tmp";
    (void)hud_write_atomic_file(kDiagTmp, kDiag, buf, pos);
#endif
    pthread_mutex_unlock(&g_hud_diag_lock);
}

static void hud_ensure_sync(void) {
    if (__atomic_load_n(&g_hud_sync_state, __ATOMIC_ACQUIRE) == 2) return;
    int expected = 0;
    if (__atomic_compare_exchange_n(&g_hud_sync_state, &expected, 1, 0,
                                    __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
        pthread_mutex_init(&g_hud_life_lock, NULL);
        pthread_mutex_init(&g_hud_lock, NULL);
        pthread_mutex_init(&g_hud_diag_lock, NULL);
        __atomic_store_n(&g_hud_sync_state, 2, __ATOMIC_RELEASE);
    } else {
        while (__atomic_load_n(&g_hud_sync_state, __ATOMIC_ACQUIRE) != 2) {}
    }
}

static uint32_t hud_now_ms(void) {
    oc_htimespec_t ts;
    if (clock_gettime(OC_HCLOCK_MONOTONIC, &ts) != 0) return 0u;
    uint32_t ns = (ts.tv_nsec >= 0 && ts.tv_nsec < 1000000000L) ? (uint32_t)ts.tv_nsec : 0u;
    uint32_t ms = (uint32_t)(((uint64_t)ns * 1125899907ULL) >> 50);
    return (uint32_t)ts.tv_sec * 1000u + ms;
}

static int hud_time_reached(uint32_t now, uint32_t target) {
    return (int32_t)(now - target) >= 0;
}

int oc_aa_hud_enabled(void) {
#ifdef OC_AA_HUD_HOST_TEST
    (void)g_hud_enabled_cache;
    return mock_hud_enabled();
#else
    int s = __atomic_load_n(&g_hud_enabled_cache, __ATOMIC_ACQUIRE);
    if (s != 0) return s == 2;
    static const char kFlag[] = "/tmp/open-connect/feature/hud-nav.on";
    int fd = open(kFlag, OC_HO_RDONLY | OC_HO_CLOEXEC, 0);
    if (fd >= 0) {
        close(fd);
        __atomic_store_n(&g_hud_enabled_cache, 2, __ATOMIC_RELEASE);
        return 1;
    }
    __atomic_store_n(&g_hud_enabled_cache, 1, __ATOMIC_RELEASE);
    return 0;
#endif
}

/* Pure AA NextTurnEvent -> Mazda HUD nextManeuverInfo (0..60). */
static uint32_t map_aa_turn(uint32_t turn_event, uint32_t turn_side,
                            int32_t turn_angle, int32_t turn_number) {
    int left = (turn_side == OC_AAP_SIDE_LEFT);
    int right = (turn_side == OC_AAP_SIDE_RIGHT);

    switch (turn_event) {
    case OC_AAP_TURN_UNKNOWN:
        return OC_HUD_ICON_NONE;
    case OC_AAP_TURN_DEPART:
    case OC_AAP_TURN_NAME_CHANGE:
    case OC_AAP_TURN_STRAIGHT:
        return OC_HUD_ICON_STRAIGHT;
    case OC_AAP_TURN_SLIGHT:
        if (left) return OC_HUD_ICON_SLIGHT_LEFT;
        if (right) return OC_HUD_ICON_SLIGHT_RIGHT;
        return OC_HUD_ICON_STRAIGHT;
    case OC_AAP_TURN_NORMAL:
        if (left) return OC_HUD_ICON_TURN_LEFT;
        if (right) return OC_HUD_ICON_TURN_RIGHT;
        return OC_HUD_ICON_STRAIGHT;
    case OC_AAP_TURN_SHARP:
        if (left) return OC_HUD_ICON_SHARP_LEFT;
        if (right) return OC_HUD_ICON_SHARP_RIGHT;
        return OC_HUD_ICON_STRAIGHT;
    case OC_AAP_TURN_UTURN:
        return right ? OC_HUD_ICON_UTURN_RIGHT : OC_HUD_ICON_UTURN_LEFT;
    case OC_AAP_TURN_ON_RAMP:
        if (left) return OC_HUD_ICON_ENTER_HWY_LEFT;
        if (right) return OC_HUD_ICON_ENTER_HWY_RIGHT;
        return OC_HUD_ICON_ENTER_HWY;
    case OC_AAP_TURN_OFF_RAMP:
        return left ? OC_HUD_ICON_EXIT_HWY_LEFT : OC_HUD_ICON_EXIT_HWY_RIGHT;
    case OC_AAP_TURN_FORK:
        if (left) return OC_HUD_ICON_FORK_LEFT;
        if (right) return OC_HUD_ICON_FORK_RIGHT;
        return OC_HUD_ICON_STRAIGHT;
    case OC_AAP_TURN_MERGE:
        if (left) return OC_HUD_ICON_MERGE_LEFT;
        if (right) return OC_HUD_ICON_MERGE_RIGHT;
        return OC_HUD_ICON_STRAIGHT;
    case OC_AAP_TURN_ROUNDABOUT_ENTER:
    case OC_AAP_TURN_ROUNDABOUT_EXIT:
    case OC_AAP_TURN_ROUNDABOUT_ENTER_AND_EXIT:
        return oc_hud_roundabout_icon(left, turn_angle, turn_number);
    case OC_AAP_TURN_FERRY_BOAT:
        return OC_HUD_ICON_FERRY_ENTER;
    case OC_AAP_TURN_FERRY_TRAIN:
        return OC_HUD_ICON_TRAIN_ENTER;
    case OC_AAP_TURN_DESTINATION:
        if (left) return OC_HUD_ICON_DEST_LEFT;
        if (right) return OC_HUD_ICON_DEST_RIGHT;
        return OC_HUD_ICON_DEST;
    default:
        return OC_HUD_ICON_STRAIGHT;
    }
}

/* Pure AA NextTurnDistanceEvent -> Mazda HUD fixed-point tenths + unit (0..5). */
static void map_aa_distance(int32_t dist_meters, int32_t dist_e3, uint32_t aa_unit,
                            uint16_t *tenths_out, uint8_t *unit_out) {
    uint8_t m_unit = OC_HUD_UNIT_NONE;
    switch (aa_unit) {
    case OC_AAP_UNIT_METERS:        m_unit = OC_HUD_UNIT_M; break;
    case OC_AAP_UNIT_KILOMETERS:
    case OC_AAP_UNIT_KILOMETERS_P1: m_unit = OC_HUD_UNIT_KM; break;
    case OC_AAP_UNIT_MILES:
    case OC_AAP_UNIT_MILES_P1:      m_unit = OC_HUD_UNIT_MI; break;
    case OC_AAP_UNIT_FEET:          m_unit = OC_HUD_UNIT_FT; break;
    case OC_AAP_UNIT_YARDS:         m_unit = OC_HUD_UNIT_YD; break;
    default:                        m_unit = OC_HUD_UNIT_NONE; break;
    }

    if (m_unit != OC_HUD_UNIT_NONE && dist_e3 >= 0) {
        uint32_t e3 = (uint32_t)dist_e3;
        uint32_t tenths = (e3 <= 0xffffff9bu) ? oc_hud_div_u32(e3 + 50u, 100u) : 65535u;
        if (tenths > 65535u) tenths = 65535u;
        *tenths_out = (uint16_t)tenths;
        *unit_out = m_unit;
        return;
    }

    if (dist_meters >= 0) {
        uint32_t m = (uint32_t)dist_meters;
        if (m >= 1000u) {
            uint32_t km10 = (m <= 0xffffff9bu) ? oc_hud_div_u32(m + 50u, 100u) : 65535u;
            if (km10 > 65535u) km10 = 65535u;
            *tenths_out = (uint16_t)km10;
            *unit_out = OC_HUD_UNIT_KM;
        } else {
            *tenths_out = (uint16_t)(m * 10u);
            *unit_out = OC_HUD_UNIT_M;
        }
        return;
    }

    *tenths_out = 0u;
    *unit_out = OC_HUD_UNIT_NONE;
}

#ifdef OC_AA_HUD_HOST_TEST
static void copy_road_bounded(char dst[OC_HUD_STREET_CAP], const char *src, uint32_t len);
uint32_t oc_test_hud_map_turn(uint32_t turn_event, uint32_t turn_side,
                              int32_t turn_angle, int32_t turn_number) {
    return map_aa_turn(turn_event, turn_side, turn_angle, turn_number);
}
void oc_test_hud_map_distance(int32_t dist_meters, int32_t dist_e3, uint32_t aa_unit,
                              uint16_t *tenths_out, uint8_t *unit_out) {
    map_aa_distance(dist_meters, dist_e3, aa_unit, tenths_out, unit_out);
}
void oc_test_hud_copy_road(char dst[OC_HUD_STREET_CAP], const char *src, uint32_t len) {
    copy_road_bounded(dst, src, len);
}
#endif

static void hud_wake_locked(void) {
    if (g_hud_wake_pipe[1] >= 0) {
        char b = 1;
        (void)write(g_hud_wake_pipe[1], &b, 1);
    }
}

static void hud_clear_state_locked(void) {
    g_nav_active = 0;
    g_have_turn = 0;
    g_have_dist = 0;
    g_waiting_dist = 0;
    g_desired_maneuver = OC_HUD_ICON_NONE;
    g_desired_dist_tenths = 0u;
    g_desired_dist_unit = OC_HUD_UNIT_NONE;
    g_desired_street[0] = '\0';
    ++g_desired_seq;
    hud_wake_locked();
}

static void copy_road_bounded(char dst[OC_HUD_STREET_CAP], const char *src, uint32_t len) {
    oc_hud_copy_utf8(dst, src, len);
}

static void oc_aa_nav_cb(void *ctx, const void *data) {
    hud_ensure_sync();
    pthread_mutex_lock(&g_hud_lock);
    aap_nav_cb_t orig = g_orig_nav_cb;
    pthread_mutex_unlock(&g_hud_lock);

    if (orig) orig(ctx, data);
    if (!data) return;

    const oc_aap_nav_data_t *ev = (const oc_aap_nav_data_t *)data;
    uint32_t now = hud_now_ms();

    pthread_mutex_lock(&g_hud_lock);
    if (ev->event_type == OC_AAP_NAV_EV_STATUS) {
        uint32_t sc = __atomic_add_fetch(&g_diag_ev_status, 1u, __ATOMIC_RELAXED);
        __atomic_store_n(&g_diag_last_status, ev->status.status, __ATOMIC_RELAXED);
        if (ev->status.status == OC_AAP_NAV_ACTIVE) {
            g_nav_active = 1;
            if (sc == 1u || (sc & 15u) == 0u) hud_wake_locked();
        } else {
            hud_clear_state_locked();
            if (sc == 1u || (sc & 15u) == 0u) hud_wake_locked();
        }
    } else if (ev->event_type == OC_AAP_NAV_EV_TURN) {
        __atomic_add_fetch(&g_diag_ev_turn, 1u, __ATOMIC_RELAXED);
        __atomic_store_n(&g_diag_turn_ev, ev->turn.turn_event, __ATOMIC_RELAXED);
        __atomic_store_n(&g_diag_side, ev->turn.turn_side, __ATOMIC_RELAXED);
        __atomic_store_n(&g_diag_angle, ev->turn.turn_angle, __ATOMIC_RELAXED);
        __atomic_store_n(&g_diag_num, ev->turn.turn_number, __ATOMIC_RELAXED);
        __atomic_store_n(&g_diag_road_len, ev->turn.road_len, __ATOMIC_RELAXED);
        uint32_t icon = map_aa_turn(ev->turn.turn_event, ev->turn.turn_side,
                                    ev->turn.turn_angle, ev->turn.turn_number);
        char new_street[OC_HUD_STREET_CAP];
        copy_road_bounded(new_street, ev->turn.road, ev->turn.road_len);

        int had_turn = g_have_turn;
        int changed = (!g_have_turn || icon != g_desired_maneuver ||
                       !oc_aa_streq(new_street, g_desired_street));
        g_nav_active = 1;
        g_have_turn = 1;
        g_desired_maneuver = icon;
        oc_aa_strlcpy(g_desired_street, new_street, sizeof(g_desired_street));
        if (changed) {
            if (had_turn || !g_have_dist) {
                /* New maneuver: drop stale distance from prior step and wait briefly
                 * (50 ms) for the paired 0x502 distance event so HUD updates atomically. */
                g_have_dist = 0;
                g_desired_dist_tenths = 0u;
                g_desired_dist_unit = OC_HUD_UNIT_NONE;
                g_waiting_dist = 1;
                g_wait_dist_until_ms = now + OC_HUD_COALESCE_MS;
            } else {
                /* Initial 0x0502 arrived ahead of the first 0x0501: preserve it and
                 * emit immediately without blanking distance. */
                g_waiting_dist = 0;
            }
            ++g_desired_seq;
            hud_wake_locked();
        }
    } else if (ev->event_type == OC_AAP_NAV_EV_DISTANCE) {
        __atomic_add_fetch(&g_diag_ev_dist, 1u, __ATOMIC_RELAXED);
        __atomic_store_n(&g_diag_dist_m, ev->dist.distance_meters, __ATOMIC_RELAXED);
        __atomic_store_n(&g_diag_dist_e3, ev->dist.display_distance_e3, __ATOMIC_RELAXED);
        __atomic_store_n(&g_diag_aa_unit, ev->dist.display_distance_unit, __ATOMIC_RELAXED);
        uint16_t tenths = 0u;
        uint8_t unit = OC_HUD_UNIT_NONE;
        map_aa_distance(ev->dist.distance_meters, ev->dist.display_distance_e3,
                        ev->dist.display_distance_unit, &tenths, &unit);
        if (g_nav_active || g_have_turn) {
            int changed = (!g_have_dist || g_waiting_dist ||
                           tenths != g_desired_dist_tenths || unit != g_desired_dist_unit);
            g_have_dist = 1;
            g_waiting_dist = 0;
            g_desired_dist_tenths = tenths;
            g_desired_dist_unit = unit;
            if (changed) {
                ++g_desired_seq;
                hud_wake_locked();
            }
        }
    }
    pthread_mutex_unlock(&g_hud_lock);
}

static int hdbus_wait_writable(DBusConnection *conn, int timeout_ms) {
    if (!conn || !dbus_connection_get_is_connected(conn)) return 0;
    int fd = -1;
    if (!dbus_connection_get_unix_fd(conn, &fd) || fd < 0) return 0;
    uint32_t deadline = hud_now_ms() + (uint32_t)timeout_ms;
    for (;;) {
        uint32_t now = hud_now_ms();
        if (hud_time_reached(now, deadline)) return 0;
        int rem = (int)(deadline - now);
        oc_hpollfd_t pfd;
        pfd.fd = fd;
        pfd.events = OC_HPOLLOUT;
        pfd.revents = 0;
        int r = poll(&pfd, 1, rem);
        if (r < 0) {
            if (OC_HERRNO == OC_HEINTR) continue;
            return 0;
        }
        if (r == 0) return 0;
        if (pfd.revents & (OC_HPOLLERR | OC_HPOLLHUP | OC_HPOLLNVAL)) return 0;
        if (pfd.revents & OC_HPOLLOUT) return 1;
    }
}

static void hdbus_inspect_msg(DBusMessage *in) {
    int mtype = dbus_message_get_type(in);
    if (mtype == OC_HDBUS_MSG_ERROR) {
        __atomic_add_fetch(&g_diag_vbs_derr, 1u, __ATOMIC_RELAXED);
    } else if (mtype == OC_HDBUS_MSG_METHOD_RETURN) {
        oc_hdbus_iter_t it;
        if (dbus_message_iter_init(in, &it)) {
            int arg_t = dbus_message_iter_get_arg_type(&it);
            int have_rc = 0;
            uint8_t rc = 0u;
            if (arg_t == OC_HDBUS_TYPE_BYTE) {
                dbus_message_iter_get_basic(&it, &rc);
                have_rc = 1;
            } else if (arg_t == OC_HDBUS_TYPE_UINT32) {
                uint32_t rc32 = 0u;
                dbus_message_iter_get_basic(&it, &rc32);
                rc = (rc32 <= 255u) ? (uint8_t)rc32 : 255u;
                have_rc = 1;
            } else if (arg_t == OC_HDBUS_TYPE_INT32) {
                int32_t rci = 0;
                dbus_message_iter_get_basic(&it, &rci);
                rc = (rci >= 0 && rci <= 255) ? (uint8_t)rci : 255u;
                have_rc = 1;
            }
            if (have_rc) {
                __atomic_store_n(&g_diag_vbs_rc, (int32_t)rc, __ATOMIC_RELAXED);
                if (rc != OC_VBS_OK) {
                    __atomic_add_fetch(&g_diag_vbs_rc_err, 1u, __ATOMIC_RELAXED);
                }
            }
        }
    }
}

static int hdbus_flush_bounded(DBusConnection *conn, int timeout_ms) {
    if (!conn || !dbus_connection_get_is_connected(conn)) return 0;
    uint32_t deadline = hud_now_ms() + (uint32_t)timeout_ms;
    while (dbus_connection_has_messages_to_send(conn)) {
        if (!dbus_connection_get_is_connected(conn)) return 0;
        uint32_t now = hud_now_ms();
        if (hud_time_reached(now, deadline)) return 0;
        if (!hdbus_wait_writable(conn, (int)(deadline - now))) return 0;
        if (!dbus_connection_read_write(conn, 0)) return 0;
    }
    /* Drain any queued replies so libdbus memory stays O(1) over long drives. */
    if (!dbus_connection_read_write(conn, 0)) return 0;
    for (;;) {
        DBusMessage *in = dbus_connection_pop_message(conn);
        if (!in) break;
        hdbus_inspect_msg(in);
        dbus_message_unref(in);
    }
    return dbus_connection_get_is_connected(conn) ? 1 : 0;
}

#ifdef OC_AA_HUD_HOST_TEST
int oc_test_hud_flush_bounded(DBusConnection *conn, int timeout_ms) {
    return hdbus_flush_bounded(conn, timeout_ms);
}
void oc_test_hud_diag_write(void) {
    hud_diag_write();
}
#endif

#ifndef OC_AA_HUD_HOST_TEST

static DBusConnection *hdbus_open(void) {
    static const char kAddr[] = "unix:path=/tmp/dbus_service_socket";
    static const char kDbus[] = "org.freedesktop.DBus";
    static const char kPath[] = "/org/freedesktop/DBus";
    static const char kHello[] = "Hello";

    oc_hdbus_error_t err;
    dbus_error_init(&err);
    DBusConnection *c = dbus_connection_open_private(kAddr, &err);
    if (!c || dbus_error_is_set(&err)) {
        dbus_error_free(&err);
        if (c) {
            dbus_connection_close(c);
            dbus_connection_unref(c);
        }
        return NULL;
    }
    dbus_error_free(&err);

    DBusMessage *msg = dbus_message_new_method_call(kDbus, kPath, kDbus, kHello);
    if (!msg || !hdbus_wait_writable(c, 1000)) {
        if (msg) dbus_message_unref(msg);
        dbus_connection_close(c);
        dbus_connection_unref(c);
        return NULL;
    }
    dbus_error_init(&err);
    DBusMessage *reply = dbus_connection_send_with_reply_and_block(c, msg, 1000, &err);
    dbus_message_unref(msg);
    if (!reply || dbus_error_is_set(&err)) {
        dbus_error_free(&err);
        if (reply) dbus_message_unref(reply);
        dbus_connection_close(c);
        dbus_connection_unref(c);
        return NULL;
    }
    dbus_error_free(&err);
    dbus_message_unref(reply);
    return c;
}

static int hdbus_send_msg1(DBusConnection *conn, uint32_t maneuver, uint16_t dist_tenths,
                           uint8_t dist_unit, uint8_t sync_bit) {
    static const char kDest[] = "com.jci.vbs.navi";
    static const char kPath[] = "/com/jci/vbs/navi";
    static const char kMethod[] = "SetHUDDisplayMsgReq";

    DBusMessage *msg = dbus_message_new_method_call(kDest, kPath, kDest, kMethod);
    if (!msg) return 0;
    uint16_t spd = 0u;
    uint8_t spd_unit = 0u;
    oc_hdbus_iter_t it, st;
    dbus_message_iter_init_append(msg, &it);
    int ok = 0;
    if (dbus_message_iter_open_container(&it, OC_HDBUS_TYPE_STRUCT, NULL, &st)) {
        ok = dbus_message_iter_append_basic(&st, OC_HDBUS_TYPE_UINT32, &maneuver) &&
             dbus_message_iter_append_basic(&st, OC_HDBUS_TYPE_UINT16, &dist_tenths) &&
             dbus_message_iter_append_basic(&st, OC_HDBUS_TYPE_BYTE, &dist_unit) &&
             dbus_message_iter_append_basic(&st, OC_HDBUS_TYPE_UINT16, &spd) &&
             dbus_message_iter_append_basic(&st, OC_HDBUS_TYPE_BYTE, &spd_unit) &&
             dbus_message_iter_append_basic(&st, OC_HDBUS_TYPE_BYTE, &sync_bit);
        if (ok) {
            ok = dbus_message_iter_close_container(&it, &st) ? 1 : 0;
        } else {
            dbus_message_iter_abandon_container(&it, &st);
        }
    }
    if (ok) {
        ok = dbus_connection_send(conn, msg, NULL) ? 1 : 0;
        if (ok) ok = hdbus_flush_bounded(conn, 500);
    }
    dbus_message_unref(msg);
    return ok;
}

static int hdbus_send_msg2(DBusConnection *conn, const char *street, uint8_t sync_bit) {
    static const char kDest[] = "com.jci.vbs.navi";
    static const char kPath[] = "/com/jci/vbs/navi";
    static const char kIface[] = "com.jci.vbs.navi.tmc";
    static const char kMethod[] = "SetHUD_Display_Msg2";

    DBusMessage *msg = dbus_message_new_method_call(kDest, kPath, kIface, kMethod);
    if (!msg) return 0;
    const char *s = street ? street : "";
    oc_hdbus_iter_t it, st;
    dbus_message_iter_init_append(msg, &it);
    int ok = 0;
    if (dbus_message_iter_open_container(&it, OC_HDBUS_TYPE_STRUCT, NULL, &st)) {
        ok = dbus_message_iter_append_basic(&st, OC_HDBUS_TYPE_STRING, &s) &&
             dbus_message_iter_append_basic(&st, OC_HDBUS_TYPE_BYTE, &sync_bit);
        if (ok) {
            ok = dbus_message_iter_close_container(&it, &st) ? 1 : 0;
        } else {
            dbus_message_iter_abandon_container(&it, &st);
        }
    }
    if (ok) {
        ok = dbus_connection_send(conn, msg, NULL) ? 1 : 0;
        if (ok) ok = hdbus_flush_bounded(conn, 500);
    }
    dbus_message_unref(msg);
    return ok;
}
#endif

static int hud_stop_requested(int stop_fd) {
    oc_hpollfd_t pfd;
    pfd.fd = stop_fd;
    pfd.events = OC_HPOLLIN;
    pfd.revents = 0;
    for (;;) {
        int r = poll(&pfd, 1, 0);
        if (r < 0 && OC_HERRNO == OC_HEINTR) continue;
        return r > 0 && (pfd.revents & OC_HPOLL_STOP);
    }
}

static void hud_drain_pipe(int fd) {
    char buf[32];
    for (;;) {
        oc_hssize_t r = read(fd, buf, sizeof(buf));
        if (r > 0) continue;
        if (r < 0 && OC_HERRNO == OC_HEINTR) continue;
        break;
    }
}

typedef struct {
    int stop_fd;
    int wake_fd;
} oc_hud_worker_arg_t;

static oc_hud_worker_arg_t g_hud_worker_arg;

static int hud_retry_timeout_ms(int retry_pending, uint32_t retry_at) {
    if (!retry_pending) return -1;
    int32_t rem = (int32_t)(retry_at - hud_now_ms());
    return (rem > 0) ? (int)rem : 1;
}

static void hud_emit_frame(void **conn_io, int *retry_pending_io, uint32_t *retry_at_io,
                           int *has_sent_io, int *last_valid_io, oc_hud_frame_t *last_sent,
                           uint8_t *sync_counter, uint32_t maneuver, uint16_t dist_tenths,
                           uint8_t dist_unit, const char street[OC_HUD_STREET_CAP], int is_clear) {
    if (is_clear && !(*has_sent_io)) return;

    int street_changed = (!(*last_valid_io) || !oc_aa_streq(last_sent->street, street));
    uint8_t next_sync = *sync_counter;
    uint8_t sync_bit = 0u;
    if (!is_clear && street[0]) {
        if (street_changed || next_sync == 0u) {
            next_sync = (next_sync >= 7u) ? 1u : (uint8_t)(next_sync + 1u);
        }
        sync_bit = next_sync;
    } else if (is_clear) {
        next_sync = 0u;
        sync_bit = 0u;
    }

    if (*last_valid_io && last_sent->maneuver == maneuver &&
        last_sent->dist_tenths == dist_tenths && last_sent->dist_unit == dist_unit &&
        last_sent->sync_bit == sync_bit && !street_changed) {
        *retry_pending_io = 0;
        if (is_clear) {
            *sync_counter = 0u;
            *has_sent_io = 0;
            *last_valid_io = 0;
            pthread_mutex_lock(&g_hud_lock);
            g_hud_ever_sent = 0;
            pthread_mutex_unlock(&g_hud_lock);
        }
        return;
    }

    uint32_t now = hud_now_ms();
    if (*retry_pending_io && !hud_time_reached(now, *retry_at_io)) return;

#ifdef OC_AA_HUD_HOST_TEST
    (void)conn_io;
    int ok1 = mock_hud_send_msg1(maneuver, dist_tenths, dist_unit, 0u, 0u, sync_bit);
    int ok2 = 1;
    if (ok1 && (street_changed || is_clear)) {
        ok2 = mock_hud_send_msg2(street, sync_bit);
    }
    if (ok1 && ok2) {
        __atomic_add_fetch(&g_diag_vbs_ok, 1u, __ATOMIC_RELAXED);
        __atomic_store_n(&g_diag_last_icon, maneuver, __ATOMIC_RELAXED);
        __atomic_store_n(&g_diag_last_dist, dist_tenths, __ATOMIC_RELAXED);
        __atomic_store_n(&g_diag_last_unit, dist_unit, __ATOMIC_RELAXED);
        __atomic_store_n(&g_diag_last_sync, sync_bit, __ATOMIC_RELAXED);
        *retry_pending_io = 0;
        *sync_counter = next_sync;
        last_sent->maneuver = maneuver;
        last_sent->dist_tenths = dist_tenths;
        last_sent->dist_unit = dist_unit;
        last_sent->sync_bit = sync_bit;
        oc_aa_strlcpy(last_sent->street, street, sizeof(last_sent->street));
        *has_sent_io = is_clear ? 0 : 1;
        *last_valid_io = is_clear ? 0 : 1;
        pthread_mutex_lock(&g_hud_lock);
        g_hud_ever_sent = *has_sent_io;
        pthread_mutex_unlock(&g_hud_lock);
    } else {
        __atomic_add_fetch(&g_diag_vbs_err, 1u, __ATOMIC_RELAXED);
        if (ok1 && !is_clear) {
            *has_sent_io = 1;
            *last_valid_io = 0;
            pthread_mutex_lock(&g_hud_lock);
            g_hud_ever_sent = 1;
            pthread_mutex_unlock(&g_hud_lock);
        } else if (ok1 && is_clear) {
            *last_valid_io = 0;
        }
        *retry_pending_io = 1;
        *retry_at_io = hud_now_ms() + OC_HUD_RECONNECT_MS;
    }
#else
    DBusConnection *c = (DBusConnection *)(*conn_io);
    if (!c || !dbus_connection_get_is_connected(c)) {
        if (c) {
            dbus_connection_close(c);
            dbus_connection_unref(c);
            *conn_io = NULL;
            c = NULL;
        }
        c = hdbus_open();
        if (!c) {
            __atomic_add_fetch(&g_diag_vbs_err, 1u, __ATOMIC_RELAXED);
            *retry_pending_io = 1;
            *retry_at_io = hud_now_ms() + OC_HUD_RECONNECT_MS;
            return;
        }
        *conn_io = c;
    }

    int ok1 = hdbus_send_msg1(c, maneuver, dist_tenths, dist_unit, sync_bit);
    int ok2 = 1;
    if (ok1 && (street_changed || is_clear)) {
        ok2 = hdbus_send_msg2(c, street, sync_bit);
    }
    if (!ok1 || !ok2) {
        __atomic_add_fetch(&g_diag_vbs_err, 1u, __ATOMIC_RELAXED);
        if (ok1 && !is_clear) {
            *has_sent_io = 1;
            *last_valid_io = 0;
            pthread_mutex_lock(&g_hud_lock);
            g_hud_ever_sent = 1;
            pthread_mutex_unlock(&g_hud_lock);
        } else if (ok1 && is_clear) {
            *last_valid_io = 0;
        }
        dbus_connection_close(c);
        dbus_connection_unref(c);
        *conn_io = NULL;
        *retry_pending_io = 1;
        *retry_at_io = hud_now_ms() + OC_HUD_RECONNECT_MS;
        return;
    }
    __atomic_add_fetch(&g_diag_vbs_ok, 1u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_last_icon, maneuver, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_last_dist, dist_tenths, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_last_unit, dist_unit, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_last_sync, sync_bit, __ATOMIC_RELAXED);
    *retry_pending_io = 0;
    *sync_counter = next_sync;
    last_sent->maneuver = maneuver;
    last_sent->dist_tenths = dist_tenths;
    last_sent->dist_unit = dist_unit;
    last_sent->sync_bit = sync_bit;
    oc_aa_strlcpy(last_sent->street, street, sizeof(last_sent->street));
    *has_sent_io = is_clear ? 0 : 1;
    *last_valid_io = is_clear ? 0 : 1;
    pthread_mutex_lock(&g_hud_lock);
    g_hud_ever_sent = *has_sent_io;
    pthread_mutex_unlock(&g_hud_lock);
#endif
}

#ifdef OC_AA_HUD_HOST_TEST
static uint32_t g_test_hud_worker_iters;
uint32_t oc_test_hud_worker_iters(void) {
    return __atomic_load_n(&g_test_hud_worker_iters, __ATOMIC_ACQUIRE);
}
#endif

static int hud_min_timeout(int cur, int cand) {
    if (cand < 0) return cur;
    if (cur < 0 || cand < cur) return cand;
    return cur;
}

static void *hud_worker_main(void *arg) {
    const oc_hud_worker_arg_t *wa = (const oc_hud_worker_arg_t *)arg;
    int stop_fd = wa->stop_fd;
    int wake_fd = wa->wake_fd;

    void *conn = NULL;
    int retry_pending = 0;
    uint32_t retry_at = 0u;
    int has_sent = 0;
    int last_valid = 0;
    uint8_t sync_counter = 0u;
    oc_hud_frame_t last_sent;
    oc_aa_zero(&last_sent, sizeof(last_sent));
    uint32_t seen_seq = 0u;

    int diag_written = 0;
    uint32_t diag_last_ms = 0u;
    int diag_dirty = 0;
    int diag_prev_active = 0;
    int diag_prev_have_turn = 0;
    int diag_prev_has_sent = 0;
    uint32_t diag_prev_icon = 0u;
    uint16_t diag_prev_dist = 0u;
    uint8_t diag_prev_unit = 0u;
    char diag_prev_street[OC_HUD_STREET_CAP];
    diag_prev_street[0] = '\0';
    uint32_t diag_prev_status = 0u;
    uint32_t diag_prev_err_sum = 0u;
    uint32_t diag_prev_tick_sum = 0u;

    while (!hud_stop_requested(stop_fd)) {
#ifdef OC_AA_HUD_HOST_TEST
        __atomic_add_fetch(&g_test_hud_worker_iters, 1u, __ATOMIC_RELEASE);
#endif
        uint32_t now = hud_now_ms();
        int active = 0, have_turn = 0, waiting_dist = 0;
        uint32_t wait_until = 0u, maneuver = 0u, seq = 0u;
        uint16_t dist_tenths = 0u;
        uint8_t dist_unit = 0u;
        char street[OC_HUD_STREET_CAP];
        street[0] = '\0';

        pthread_mutex_lock(&g_hud_lock);
        active = g_nav_active;
        have_turn = g_have_turn;
        waiting_dist = g_waiting_dist;
        wait_until = g_wait_dist_until_ms;
        maneuver = g_desired_maneuver;
        dist_tenths = g_desired_dist_tenths;
        dist_unit = g_desired_dist_unit;
        oc_aa_strlcpy(street, g_desired_street, sizeof(street));
        seq = g_desired_seq;
        pthread_mutex_unlock(&g_hud_lock);

        int timeout_ms = -1;
        if (!active || !have_turn) {
            if (has_sent) {
                char empty[OC_HUD_STREET_CAP];
                empty[0] = '\0';
                hud_emit_frame(&conn, &retry_pending, &retry_at, &has_sent, &last_valid,
                               &last_sent, &sync_counter, OC_HUD_ICON_NONE, 0u,
                               OC_HUD_UNIT_NONE, empty, 1);
                if (has_sent && retry_pending) {
                    timeout_ms = hud_retry_timeout_ms(retry_pending, retry_at);
                }
            }
            if (!has_sent) {
                retry_pending = 0;
                seen_seq = seq;
            }
        } else if (waiting_dist && !hud_time_reached(now, wait_until)) {
            int32_t rem = (int32_t)(wait_until - now);
            timeout_ms = (rem > 0) ? (int)rem : 1;
        } else if (seq != seen_seq || !has_sent || !last_valid || waiting_dist || retry_pending) {
            hud_emit_frame(&conn, &retry_pending, &retry_at, &has_sent, &last_valid,
                           &last_sent, &sync_counter, maneuver, dist_tenths, dist_unit,
                           street, 0);
            if (waiting_dist) {
                pthread_mutex_lock(&g_hud_lock);
                if (g_desired_seq == seq) g_waiting_dist = 0;
                pthread_mutex_unlock(&g_hud_lock);
            }
            if (!retry_pending) {
                seen_seq = seq;
            } else {
                timeout_ms = hud_retry_timeout_ms(retry_pending, retry_at);
            }
        }

        {
            uint32_t cur_status = __atomic_load_n(&g_diag_last_status, __ATOMIC_RELAXED);
            uint32_t cur_err_sum =
                __atomic_load_n(&g_diag_vbs_err, __ATOMIC_RELAXED) +
                __atomic_load_n(&g_diag_vbs_derr, __ATOMIC_RELAXED) +
                __atomic_load_n(&g_diag_vbs_rc_err, __ATOMIC_RELAXED);
            uint32_t cur_tick_sum =
                __atomic_load_n(&g_diag_ev_status, __ATOMIC_RELAXED) +
                __atomic_load_n(&g_diag_ev_turn, __ATOMIC_RELAXED) +
                __atomic_load_n(&g_diag_ev_dist, __ATOMIC_RELAXED) +
                __atomic_load_n(&g_diag_vbs_ok, __ATOMIC_RELAXED);
            int tick_changed = (cur_tick_sum != diag_prev_tick_sum ||
                                last_sent.dist_tenths != diag_prev_dist ||
                                last_sent.dist_unit != diag_prev_unit);
            int immediate = (!diag_written || active != diag_prev_active ||
                             have_turn != diag_prev_have_turn || has_sent != diag_prev_has_sent ||
                             last_sent.maneuver != diag_prev_icon ||
                             !oc_aa_streq(last_sent.street, diag_prev_street) ||
                             cur_status != diag_prev_status ||
                             cur_err_sum != diag_prev_err_sum);
            uint32_t now_d = hud_now_ms();
            if (immediate || diag_dirty || tick_changed) {
                if (immediate ||
                    (int32_t)(now_d - diag_last_ms) >= (int32_t)OC_HUD_DIAG_THROTTLE_MS) {
                    hud_diag_write();
                    diag_written = 1;
                    diag_dirty = 0;
                    diag_last_ms = now_d;
                    diag_prev_active = active;
                    diag_prev_have_turn = have_turn;
                    diag_prev_has_sent = has_sent;
                    diag_prev_icon = last_sent.maneuver;
                    diag_prev_dist = last_sent.dist_tenths;
                    diag_prev_unit = last_sent.dist_unit;
                    oc_aa_strlcpy(diag_prev_street, last_sent.street, sizeof(diag_prev_street));
                    diag_prev_status = cur_status;
                    diag_prev_err_sum = cur_err_sum;
                    diag_prev_tick_sum = cur_tick_sum;
                } else {
                    diag_dirty = 1;
                    int32_t rem = (int32_t)(diag_last_ms + OC_HUD_DIAG_THROTTLE_MS - now_d);
                    timeout_ms = hud_min_timeout(timeout_ms, (rem > 0) ? (int)rem : 1);
                }
            }
        }

        oc_hpollfd_t pfds[2];
        pfds[0].fd = stop_fd;
        pfds[0].events = OC_HPOLLIN;
        pfds[0].revents = 0;
        pfds[1].fd = wake_fd;
        pfds[1].events = OC_HPOLLIN;
        pfds[1].revents = 0;
        int pr = poll(pfds, 2, timeout_ms);
        if (pr < 0) {
            if (OC_HERRNO == OC_HEINTR) continue;
            break;
        }
        if (pfds[0].revents & OC_HPOLL_STOP) break;
        if (pfds[1].revents & OC_HPOLLIN) {
            hud_drain_pipe(wake_fd);
        }
    }

    /* Always clear HUD on session teardown if we ever displayed turn-by-turn. */
    if (has_sent) {
        char empty[OC_HUD_STREET_CAP];
        empty[0] = '\0';
        retry_pending = 0;
        hud_emit_frame(&conn, &retry_pending, &retry_at, &has_sent, &last_valid,
                       &last_sent, &sync_counter, OC_HUD_ICON_NONE, 0u,
                       OC_HUD_UNIT_NONE, empty, 1);
    }
    hud_diag_write();
#ifndef OC_AA_HUD_HOST_TEST
    if (conn) {
        dbus_connection_close((DBusConnection *)conn);
        dbus_connection_unref((DBusConnection *)conn);
    }
#endif
    return NULL;
}

static void set_pipe_flags(int fds[2]) {
    for (int i = 0; i < 2; ++i) {
        (void)fcntl(fds[i], OC_HF_SETFD, OC_HFD_CLOEXEC);
        int fl = fcntl(fds[i], OC_HF_GETFL, 0);
        if (fl >= 0) (void)fcntl(fds[i], OC_HF_SETFL, fl | OC_HO_NONBLOCK);
    }
}

static void stop_hud_worker_locked(void) {
    if (!g_hud_thread_alive) return;
    int sw = g_hud_stop_pipe[1];
    if (sw >= 0) {
        char b = 1;
        (void)write(sw, &b, 1);
        close(sw);
        g_hud_stop_pipe[1] = -1;
    }
    oc_hthread_t tid = g_hud_thread;
    g_hud_thread_alive = 0;
    (void)pthread_join(tid, NULL);
    pthread_mutex_lock(&g_hud_lock);
    if (g_hud_stop_pipe[0] >= 0) {
        close(g_hud_stop_pipe[0]);
        g_hud_stop_pipe[0] = -1;
    }
    if (g_hud_wake_pipe[0] >= 0) {
        close(g_hud_wake_pipe[0]);
        g_hud_wake_pipe[0] = -1;
    }
    if (g_hud_wake_pipe[1] >= 0) {
        close(g_hud_wake_pipe[1]);
        g_hud_wake_pipe[1] = -1;
    }
    g_hud_handle = NULL;
    g_nav_active = 0;
    g_have_turn = 0;
    g_have_dist = 0;
    g_waiting_dist = 0;
    g_desired_maneuver = OC_HUD_ICON_NONE;
    g_desired_dist_tenths = 0u;
    g_desired_dist_unit = OC_HUD_UNIT_NONE;
    g_desired_street[0] = '\0';
    g_hud_ever_sent = 0;
    pthread_mutex_unlock(&g_hud_lock);
}

void *oc_aa_hud_wrap_cbs(void *cbs, void *buf[OC_AAP_CBS_WORDS], void **prev_cb_out) {
    hud_ensure_sync();
    if (prev_cb_out) *prev_cb_out = NULL;
    if (!oc_aa_hud_enabled()) return cbs;
    if (!cbs) {
        hud_diag_write();
        return cbs;
    }

    if (cbs != (void *)buf) {
        oc_aa_copy(buf, cbs, OC_AAP_CBS_WORDS * sizeof(void *));
    }
    aap_nav_cb_t orig = (aap_nav_cb_t)buf[10];
    pthread_mutex_lock(&g_hud_lock);
    if (prev_cb_out) *prev_cb_out = (void *)g_orig_nav_cb;
    g_orig_nav_cb = orig;
    pthread_mutex_unlock(&g_hud_lock);

    buf[10] = (void *)oc_aa_nav_cb;
    __atomic_add_fetch(&g_diag_wrap_cnt, 1u, __ATOMIC_RELAXED);
    return (void *)buf;
}

void oc_aa_hud_restore_cb(void *prev_cb) {
    hud_ensure_sync();
    pthread_mutex_lock(&g_hud_lock);
    g_orig_nav_cb = (aap_nav_cb_t)prev_cb;
    pthread_mutex_unlock(&g_hud_lock);
    if (oc_aa_hud_enabled()) {
        hud_diag_write();
    }
}

void oc_aa_hud_after_create(void *handle) {
    hud_ensure_sync();
    if (!handle || !oc_aa_hud_enabled()) return;
    __atomic_add_fetch(&g_diag_sess_cnt, 1u, __ATOMIC_RELAXED);

    pthread_mutex_lock(&g_hud_life_lock);
    stop_hud_worker_locked();

    int sp[2] = {-1, -1};
    int wp[2] = {-1, -1};
    if (pipe(sp) != 0) {
        pthread_mutex_unlock(&g_hud_life_lock);
        hud_diag_write();
        return;
    }
    if (pipe(wp) != 0) {
        close(sp[0]);
        close(sp[1]);
        pthread_mutex_unlock(&g_hud_life_lock);
        hud_diag_write();
        return;
    }
    set_pipe_flags(sp);
    set_pipe_flags(wp);

    pthread_mutex_lock(&g_hud_lock);
    g_hud_stop_pipe[0] = sp[0];
    g_hud_stop_pipe[1] = sp[1];
    g_hud_wake_pipe[0] = wp[0];
    g_hud_wake_pipe[1] = wp[1];
    g_hud_handle = handle;
    g_nav_active = 0;
    g_have_turn = 0;
    g_have_dist = 0;
    g_waiting_dist = 0;
    g_desired_maneuver = OC_HUD_ICON_NONE;
    g_desired_dist_tenths = 0u;
    g_desired_dist_unit = OC_HUD_UNIT_NONE;
    g_desired_street[0] = '\0';
    g_hud_ever_sent = 0;
    g_hud_worker_arg.stop_fd = sp[0];
    g_hud_worker_arg.wake_fd = wp[0];
    pthread_mutex_unlock(&g_hud_lock);

    oc_hattr_t attr;
    int have_attr = (pthread_attr_init(&attr) == 0);
    if (have_attr) (void)pthread_attr_setstacksize(&attr, 131072u);
    int rc = pthread_create(&g_hud_thread, have_attr ? &attr : NULL, hud_worker_main,
                            &g_hud_worker_arg);
    if (have_attr) (void)pthread_attr_destroy(&attr);
    int failed = 0;
    if (rc == 0) {
        g_hud_thread_alive = 1;
    } else {
        failed = 1;
        pthread_mutex_lock(&g_hud_lock);
        close(sp[0]);
        close(sp[1]);
        close(wp[0]);
        close(wp[1]);
        g_hud_stop_pipe[0] = -1;
        g_hud_stop_pipe[1] = -1;
        g_hud_wake_pipe[0] = -1;
        g_hud_wake_pipe[1] = -1;
        g_hud_handle = NULL;
        pthread_mutex_unlock(&g_hud_lock);
    }
    pthread_mutex_unlock(&g_hud_life_lock);
    if (failed) hud_diag_write();
}

void oc_aa_hud_on_stop(void *handle) {
    hud_ensure_sync();
    if (!handle) return;
    pthread_mutex_lock(&g_hud_lock);
    if (g_hud_handle == handle) {
        hud_clear_state_locked();
    }
    pthread_mutex_unlock(&g_hud_lock);
}

void oc_aa_hud_on_disconnect(void) {
    hud_ensure_sync();
    pthread_mutex_lock(&g_hud_lock);
    if (g_nav_active || g_have_turn || g_hud_ever_sent) {
        hud_clear_state_locked();
    }
    pthread_mutex_unlock(&g_hud_lock);
}

void oc_aa_hud_before_destroy(void *handle) {
    hud_ensure_sync();
    if (!handle) return;
    pthread_mutex_lock(&g_hud_life_lock);
    pthread_mutex_lock(&g_hud_lock);
    int match = (g_hud_handle == handle);
    pthread_mutex_unlock(&g_hud_lock);
    if (match) {
        stop_hud_worker_locked();
    }
    pthread_mutex_unlock(&g_hud_life_lock);
}

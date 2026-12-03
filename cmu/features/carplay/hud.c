/* SPDX-License-Identifier: AGPL-3.0-or-later */
/*
 * Apple CarPlay Turn-by-Turn Navigation -> Mazda Active Driving Display (HUD).
 *
 * Linked into carplay-dialog.so alongside dialog.c inside jciCARPLAY. Works
 * identically over both Wired USB CarPlay and Wireless CarPlay:
 *
 *   1. wireless.sh + wireless-device.awk flips NaviSupported=TRUE and rewrites
 *      NaviCompId to decimal 21845 (fixing Mazda's stock 0x5555 parsed via
 *      base-10 strtol(..., 10) -> 0) in /tmp/devmgr_config_edit.xml when
 *      /tmp/open-connect/feature/hud-nav.on is staged, so ipoddev_full_auth
 *      advertises RouteGuidanceDisplayComponent (NaviCompId 0x5555) during
 *      iAP2 identification.
 *   2. Interposes eDevMgrRegisterProcess (wraps mirroring service callbacks
 *      DisabledCap and DeviceNotify for Wired USB and Wireless detach clearing),
 *      eDevMgrRegisterMirroringCallback (13-slot callback struct, slots [8] =
 *      RouteGuidanceUpdate 0x8058 and [9] = RouteManeuverUpdate 0x8059),
 *      eDevMgrOpenDevice (calls eDevMgriPodStartNaviRouteGuidenceUpdates(0x5555)
 *      synchronously right after real open succeeds inside SessionActive::EnableCap,
 *      matching stock iPodStartCallStateUpdates for both Wired & Wireless),
 *      eDevMgrSessionStatusUpdate (clears HUD on Wireless STOPPED),
 *      eDevMgrCloseDevice, and eDevMgrDeRegisterProcess (synchronous worker
 *      shutdown + HUD clear). Never issues async StopNavi after disconnect
 *      (libdevmgr_interface.so's msgrcv has no timeout if ipoddev_full_auth
 *      has already detached the client).
 *   3. Translates Apple iAP2 RouteGuidance + Maneuver updates into Mazda's
 *      com.jci.vbs.navi.SetHUDDisplayMsgReq (uqyqyy) and
 *      com.jci.vbs.navi.tmc.SetHUD_Display_Msg2 (sy) on a dedicated worker
 *      thread with bounded D-Bus I/O, never blocking blmjcicarplay.so or
 *      libdevmgr_interface.so's event dispatch thread.
 *
 * ELF constraint for Mazda v74 glibc 2.13:
 *   Zero .init_array, zero R_ARM_RELATIVE (DT_RELCOUNT == 0), zero __aeabi_*
 *   helpers, and zero libraries beyond blmjcicarplay.so's existing DT_NEEDED.
 */
#include "../hud/vbs-hud.h"

#ifdef OC_CARPLAY_HUD_HOST_TEST
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <stdio.h>
#include <time.h>
#include <unistd.h>
#define OC_CHERRNO errno
#define OC_CHO_RDONLY O_RDONLY
#define OC_CHO_WRONLY O_WRONLY
#define OC_CHO_CREAT O_CREAT
#define OC_CHO_TRUNC O_TRUNC
#define OC_CHO_NOFOLLOW O_NOFOLLOW
#define OC_CHO_CLOEXEC O_CLOEXEC
#define OC_CHF_GETFL F_GETFL
#define OC_CHF_SETFL F_SETFL
#define OC_CHF_SETFD F_SETFD
#define OC_CHO_NONBLOCK O_NONBLOCK
#define OC_CHFD_CLOEXEC FD_CLOEXEC
#define OC_CHPOLLIN POLLIN
#define OC_CHPOLLOUT POLLOUT
#define OC_CHPOLLERR POLLERR
#define OC_CHPOLLHUP POLLHUP
#define OC_CHPOLLNVAL POLLNVAL
#define OC_CHEINTR EINTR
#define OC_CHCLOCK_MONOTONIC CLOCK_MONOTONIC
typedef pthread_mutex_t oc_chmutex_t;
typedef pthread_attr_t oc_chattr_t;
typedef pthread_t oc_chthread_t;
typedef struct pollfd oc_chpollfd_t;
typedef struct timespec oc_chtimespec_t;
typedef ssize_t oc_chssize_t;
#else
#define RTLD_NEXT ((void *)-1)
#define OC_CHO_RDONLY 0
#define OC_CHO_WRONLY 01
#define OC_CHO_CREAT 0100
#define OC_CHO_TRUNC 01000
#define OC_CHO_NOFOLLOW 0100000
#define OC_CHO_CLOEXEC 02000000
#define OC_CHF_SETFD 2
#define OC_CHF_GETFL 3
#define OC_CHF_SETFL 4
#define OC_CHO_NONBLOCK 04000
#define OC_CHFD_CLOEXEC 1
#define OC_CHPOLLIN 0x0001
#define OC_CHPOLLOUT 0x0004
#define OC_CHPOLLERR 0x0008
#define OC_CHPOLLHUP 0x0010
#define OC_CHPOLLNVAL 0x0020
#define OC_CHEINTR 4
#define OC_CHCLOCK_MONOTONIC 1

typedef struct {
    long long opaque[16];
} oc_chmutex_t;

typedef struct {
    long long opaque[16];
} oc_chattr_t;

typedef unsigned long oc_chthread_t;

typedef struct {
    int fd;
    short events;
    short revents;
} oc_chpollfd_t;

typedef struct {
    long tv_sec;
    long tv_nsec;
} oc_chtimespec_t;

typedef long oc_chssize_t;

extern int *__errno_location(void);
#define OC_CHERRNO (*__errno_location())

extern void *dlsym(void *handle, const char *symbol);
extern int pthread_mutex_init(oc_chmutex_t *m, const void *attr);
extern int pthread_mutex_lock(oc_chmutex_t *m);
extern int pthread_mutex_unlock(oc_chmutex_t *m);
extern int pthread_attr_init(oc_chattr_t *attr);
extern int pthread_attr_setstacksize(oc_chattr_t *attr, size_t stacksize);
extern int pthread_attr_destroy(oc_chattr_t *attr);
extern int pthread_create(oc_chthread_t *t, const oc_chattr_t *attr, void *(*fn)(void *), void *arg);
extern int pthread_join(oc_chthread_t t, void **retval);

extern int open(const char *path, int flags, ...);
extern int close(int fd);
extern int fcntl(int fd, int cmd, ...);
extern oc_chssize_t read(int fd, void *buf, size_t count);
extern oc_chssize_t write(int fd, const void *buf, size_t count);
extern int rename(const char *oldpath, const char *newpath);
extern int unlink(const char *path);
extern int pipe(int fds[2]);
extern int poll(oc_chpollfd_t *fds, unsigned long nfds, int timeout);
extern int clock_gettime(int clk_id, oc_chtimespec_t *tp);
#endif

/* Minimal libdbus-1.so.3 ABI declarations (same subset already in carplay-dialog.so). */
typedef struct DBusConnection DBusConnection;
typedef struct DBusMessage DBusMessage;

typedef struct {
    const char *name;
    const char *message;
    unsigned int dummy1;
    void *padding1;
} oc_chdbus_error_t;

typedef struct {
    void *p[16];
    uint32_t u[16];
} oc_chdbus_iter_t;

#define OC_CHDBUS_TYPE_BYTE   ((int)'y')
#define OC_CHDBUS_TYPE_INT32  ((int)'i')
#define OC_CHDBUS_TYPE_UINT16 ((int)'q')
#define OC_CHDBUS_TYPE_UINT32 ((int)'u')
#define OC_CHDBUS_TYPE_STRING ((int)'s')
#define OC_CHDBUS_TYPE_STRUCT ((int)'r')

#define OC_CHDBUS_MSG_METHOD_RETURN 2
#define OC_CHDBUS_MSG_ERROR         3
#define OC_VBS_OK                   100u

extern uint32_t dbus_connection_get_is_connected(DBusConnection *conn);
extern uint32_t dbus_connection_has_messages_to_send(DBusConnection *conn);
extern uint32_t dbus_connection_read_write(DBusConnection *conn, int timeout_ms);
extern DBusMessage *dbus_connection_pop_message(DBusConnection *conn);
extern uint32_t dbus_connection_get_unix_fd(DBusConnection *conn, int *fd);
extern int dbus_message_get_type(DBusMessage *msg);
extern void dbus_message_unref(DBusMessage *msg);
extern uint32_t dbus_message_iter_init(DBusMessage *msg, oc_chdbus_iter_t *iter);
extern int dbus_message_iter_get_arg_type(oc_chdbus_iter_t *iter);
extern void dbus_message_iter_get_basic(oc_chdbus_iter_t *iter, void *val);

#ifndef OC_CARPLAY_HUD_HOST_TEST
extern void dbus_error_init(oc_chdbus_error_t *err);
extern void dbus_error_free(oc_chdbus_error_t *err);
extern uint32_t dbus_error_is_set(const oc_chdbus_error_t *err);
extern DBusConnection *dbus_connection_open_private(const char *addr, oc_chdbus_error_t *err);
extern void dbus_connection_close(DBusConnection *conn);
extern void dbus_connection_unref(DBusConnection *conn);
extern uint32_t dbus_connection_send(DBusConnection *conn, DBusMessage *msg, uint32_t *serial);
extern DBusMessage *dbus_connection_send_with_reply_and_block(
    DBusConnection *conn, DBusMessage *msg, int timeout_ms, oc_chdbus_error_t *err);
extern DBusMessage *dbus_message_new_method_call(
    const char *dest, const char *path, const char *iface, const char *method);
extern void dbus_message_iter_init_append(DBusMessage *msg, oc_chdbus_iter_t *iter);
extern uint32_t dbus_message_iter_append_basic(oc_chdbus_iter_t *iter, int type, const void *val);
extern uint32_t dbus_message_iter_open_container(
    oc_chdbus_iter_t *iter, int type, const char *sig, oc_chdbus_iter_t *sub);
extern uint32_t dbus_message_iter_close_container(oc_chdbus_iter_t *iter, oc_chdbus_iter_t *sub);
extern void dbus_message_iter_abandon_container(oc_chdbus_iter_t *iter, oc_chdbus_iter_t *sub);
#endif

#define OC_CHPOLL_STOP (OC_CHPOLLIN | OC_CHPOLLHUP | OC_CHPOLLERR | OC_CHPOLLNVAL)
#define OC_CP_MIRROR_CBS_WORDS 13u
#define OC_CP_NAVI_COMP_ID 0x5555u
#define OC_CP_MANEUVER_CACHE_CAP 256u

#ifndef OC_CP_HUD_RECONNECT_MS
#define OC_CP_HUD_RECONNECT_MS 2000u
#endif
#ifndef OC_CP_HUD_COALESCE_MS
#define OC_CP_HUD_COALESCE_MS 50u
#endif
#ifndef OC_CP_HUD_DIAG_THROTTLE_MS
#define OC_CP_HUD_DIAG_THROTTLE_MS 3000u
#endif

/* Verified libdevmgr_interface.so / blmjcicarplay.so constants. */
enum {
    OC_DEVMGR_OK                 = 1,
    OC_DEVMGR_SVC_MIRRORING      = 8u,
    OC_DEVMGR_SESSION_STARTING   = 1u,
    OC_DEVMGR_SESSION_STARTED    = 2u,
    OC_DEVMGR_SESSION_STOPPED    = 3u,
    OC_DEVMGR_NOTIFY_ACTIVATED   = 8u,
    OC_DEVMGR_NOTIFY_DEACTIVATED = 9u
};

/* Verified sDevMgrDeviceInfo (0x84c B) field offsets from blmjcicarplay.so 0xc3880/0xc3914. */
enum {
    OC_DEVMGR_DEVINFO_DEVH_OFF   = 4u,
    OC_DEVMGR_DEVINFO_NOTIFY_OFF = 0x848u
};

/* Verified Apple iAP2 RouteGuidanceState values. */
enum {
    OC_IAP2_ROUTE_NO_ROUTE         = 0u,
    OC_IAP2_ROUTE_SET              = 1u,
    OC_IAP2_ROUTE_ARRIVED          = 2u,
    OC_IAP2_ROUTE_LOADING          = 3u,
    OC_IAP2_ROUTE_LOCATING         = 4u,
    OC_IAP2_ROUTE_REROUTING        = 5u,
    OC_IAP2_ROUTE_PROCEED_TO_ROUTE = 6u
};

/* Verified Apple iAP2 DistanceDisplayUnits values. */
enum {
    OC_IAP2_UNIT_KM = 0u,
    OC_IAP2_UNIT_MI = 1u,
    OC_IAP2_UNIT_M  = 2u,
    OC_IAP2_UNIT_YD = 3u,
    OC_IAP2_UNIT_FT = 4u
};

/* Verified ipoddev_full_auth validInfo bitmasks (1u << iAP2_param_id). */
enum {
    OC_IAP2_RG_BIT_COMP_ID      = (1u << 0),
    OC_IAP2_RG_BIT_ROUTE_STATE  = (1u << 1),
    OC_IAP2_RG_BIT_MANEUVER_ST  = (1u << 2),
    OC_IAP2_RG_BIT_CURR_ROAD    = (1u << 3),
    OC_IAP2_RG_BIT_DEST_NAME    = (1u << 4),
    OC_IAP2_RG_BIT_DIST_NEXT    = (1u << 10),
    OC_IAP2_RG_BIT_DIST_STR     = (1u << 11),
    OC_IAP2_RG_BIT_DIST_UNITS   = (1u << 12),
    OC_IAP2_RG_BIT_MANEUVER_LST = (1u << 13),
    OC_IAP2_RG_BIT_MANEUVER_CNT = (1u << 14),
    OC_IAP2_RG_BIT_VISIBLE      = (1u << 15)
};

enum {
    OC_IAP2_MN_BIT_COMP_ID      = (1u << 0),
    OC_IAP2_MN_BIT_INDEX        = (1u << 1),
    OC_IAP2_MN_BIT_DESC         = (1u << 2),
    OC_IAP2_MN_BIT_TYPE         = (1u << 3),
    OC_IAP2_MN_BIT_AFTER_ROAD   = (1u << 4),
    OC_IAP2_MN_BIT_DRIVE_SIDE   = (1u << 8),
    OC_IAP2_MN_BIT_JUNCTION_TYP = (1u << 9),
    OC_IAP2_MN_BIT_JUNCTION_ANG = (1u << 10),
    OC_IAP2_MN_BIT_EXIT_ANGLE   = (1u << 11)
};

/*
 * Verified blmjcicarplay.so RaceDeviceManager::SessionStatusUpdate (0xc8678)
 * 16-byte status struct passed to eDevMgrSessionStatusUpdate(proc_h, dev_h, st).
 */
typedef struct {
    uint32_t session_type;
    uint32_t event;
    uint32_t reserved;
    uint32_t info;
} oc_cp_session_status_t;

/*
 * Verified 812-byte DevMgr_NavRouteManeuverUpdate_t produced by ipoddev_full_auth
 * viAP2NavRouteManeuverUpdate (0x39a74) and delivered to mirror_cbs[9] (0x8059).
 */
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
} oc_cp_maneuver_update_t;

/*
 * Verified 1600-byte DevMgr_NavRouteGuidanceUpdate_t produced by ipoddev_full_auth
 * viAP2NavRouteGuidanceUpdate (0x39fa4) and delivered to mirror_cbs[8] (0x8058).
 */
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
} oc_cp_guidance_update_t;

_Static_assert(sizeof(oc_cp_maneuver_update_t) == 812u, "ManeuverUpdate size must be 812 B");
_Static_assert(__builtin_offsetof(oc_cp_maneuver_update_t, index) == 0x006u, "mn.index");
_Static_assert(__builtin_offsetof(oc_cp_maneuver_update_t, maneuver_desc) == 0x008u, "mn.desc");
_Static_assert(__builtin_offsetof(oc_cp_maneuver_update_t, maneuver_desc_len) == 0x108u, "mn.dlen");
_Static_assert(__builtin_offsetof(oc_cp_maneuver_update_t, maneuver_type) == 0x10cu, "mn.type");
_Static_assert(__builtin_offsetof(oc_cp_maneuver_update_t, after_road) == 0x110u, "mn.road");
_Static_assert(__builtin_offsetof(oc_cp_maneuver_update_t, after_road_len) == 0x210u, "mn.rlen");
_Static_assert(__builtin_offsetof(oc_cp_maneuver_update_t, dist_between) == 0x214u, "mn.dist");
_Static_assert(__builtin_offsetof(oc_cp_maneuver_update_t, dist_between_str) == 0x218u, "mn.dstr");
_Static_assert(__builtin_offsetof(oc_cp_maneuver_update_t, dist_between_str_len) == 0x318u, "mn.dslen");
_Static_assert(__builtin_offsetof(oc_cp_maneuver_update_t, dist_between_units) == 0x31cu, "mn.units");
_Static_assert(__builtin_offsetof(oc_cp_maneuver_update_t, drive_side) == 0x320u, "mn.drive");
_Static_assert(__builtin_offsetof(oc_cp_maneuver_update_t, junction_type) == 0x324u, "mn.jtype");
_Static_assert(__builtin_offsetof(oc_cp_maneuver_update_t, junction_angle) == 0x328u, "mn.jang");
_Static_assert(__builtin_offsetof(oc_cp_maneuver_update_t, exit_angle) == 0x32au, "mn.eang");

_Static_assert(sizeof(oc_cp_guidance_update_t) == 1600u, "GuidanceUpdate size must be 1600 B");
_Static_assert(__builtin_offsetof(oc_cp_guidance_update_t, route_state) == 0x008u, "rg.state");
_Static_assert(__builtin_offsetof(oc_cp_guidance_update_t, maneuver_state) == 0x00cu, "rg.mstate");
_Static_assert(__builtin_offsetof(oc_cp_guidance_update_t, curr_road) == 0x010u, "rg.croad");
_Static_assert(__builtin_offsetof(oc_cp_guidance_update_t, curr_road_len) == 0x110u, "rg.clen");
_Static_assert(__builtin_offsetof(oc_cp_guidance_update_t, dest_name) == 0x112u, "rg.dest");
_Static_assert(__builtin_offsetof(oc_cp_guidance_update_t, dest_name_len) == 0x212u, "rg.dlen");
_Static_assert(__builtin_offsetof(oc_cp_guidance_update_t, est_time_of_arr) == 0x214u, "rg.eta");
_Static_assert(__builtin_offsetof(oc_cp_guidance_update_t, dist_remain) == 0x224u, "rg.drem");
_Static_assert(__builtin_offsetof(oc_cp_guidance_update_t, dist_remain_str) == 0x228u, "rg.drstr");
_Static_assert(__builtin_offsetof(oc_cp_guidance_update_t, dist_remain_units) == 0x32cu, "rg.drunit");
_Static_assert(__builtin_offsetof(oc_cp_guidance_update_t, dist_to_next) == 0x330u, "rg.dnext");
_Static_assert(__builtin_offsetof(oc_cp_guidance_update_t, dist_to_next_str) == 0x334u, "rg.dnstr");
_Static_assert(__builtin_offsetof(oc_cp_guidance_update_t, dist_to_next_str_len) == 0x434u, "rg.dnslen");
_Static_assert(__builtin_offsetof(oc_cp_guidance_update_t, dist_to_next_units) == 0x438u, "rg.dnunit");
_Static_assert(__builtin_offsetof(oc_cp_guidance_update_t, maneuver_list) == 0x43cu, "rg.mlist");
_Static_assert(__builtin_offsetof(oc_cp_guidance_update_t, maneuver_list_count) == 0x63au, "rg.mlcnt");
_Static_assert(__builtin_offsetof(oc_cp_guidance_update_t, maneuver_count) == 0x63cu, "rg.mcnt");
_Static_assert(__builtin_offsetof(oc_cp_guidance_update_t, visible_in_app) == 0x63eu, "rg.vis");

/*
 * Verified libdevmgr_interface.so vAssignServiceType (0x2d918..0x2da48)
 * service callback tables passed to eDevMgrRegisterProcess when service_type & 8.
 */
typedef void (*oc_devmgr_enabled_cb_t)(void *proc_h, void *dev_info, void *user_ctx);
typedef void (*oc_devmgr_disabled_cb_t)(void *proc_h, void *dev_info, void *detach_cause,
                                        void *user_ctx);
typedef void (*oc_devmgr_notify_cb_t)(void *proc_h, void *dev_info, uint32_t update_info,
                                      void *user_ctx);

typedef struct {
    oc_devmgr_enabled_cb_t enabled_cb;
    oc_devmgr_disabled_cb_t disabled_cb;
    oc_devmgr_notify_cb_t notify_cb;
} oc_devmgr_mirror_svc_cbs_t;

typedef struct {
    void *svc0;
    void *svc1;
    void *svc2;
    oc_devmgr_mirror_svc_cbs_t *mirroring;
} oc_devmgr_svc_cbs_t;

_Static_assert(__builtin_offsetof(oc_devmgr_mirror_svc_cbs_t, disabled_cb) == sizeof(void *),
               "ms.dis");
_Static_assert(__builtin_offsetof(oc_devmgr_mirror_svc_cbs_t, notify_cb) == 2u * sizeof(void *),
               "ms.ntf");
_Static_assert(__builtin_offsetof(oc_devmgr_svc_cbs_t, mirroring) == 3u * sizeof(void *),
               "svc.mirroring");

typedef void (*oc_devmgr_nav_cb_t)(void *proc_h, void *dev_h, void *user_ctx, const void *data);
typedef int (*oc_reg_proc_fn)(void **proc_h_out, uint32_t svc_type, const void *svc_cbs,
                              void *user_ctx);
typedef int (*oc_reg_mirror_fn)(void *proc_h, void *cbs, void *user_ctx);
typedef int (*oc_open_dev_fn)(void *proc_h, void *dev_h);
typedef int (*oc_sess_status_fn)(void *proc_h, void *dev_h, const void *status);
typedef int (*oc_close_dev_fn)(void *proc_h, void *dev_h);
typedef int (*oc_dereg_proc_fn)(void *proc_h, uint32_t type);
typedef int (*oc_start_nav_fn)(void *proc_h, void *dev_h, uint32_t comp_id);

#ifdef OC_CARPLAY_HUD_HOST_TEST
extern int mock_cp_hud_enabled(void);
extern int mock_devmgr_register_process(void **proc_h_out, uint32_t svc_type, const void *svc_cbs,
                                        void *user_ctx);
extern int mock_devmgr_register_mirroring(void *proc_h, void *cbs, void *user_ctx);
extern int mock_devmgr_open_device(void *proc_h, void *dev_h);
extern int mock_devmgr_session_status(void *proc_h, void *dev_h, const void *status);
extern int mock_devmgr_close_device(void *proc_h, void *dev_h);
extern int mock_devmgr_deregister_process(void *proc_h, uint32_t type);
extern int mock_devmgr_start_navi(void *proc_h, void *dev_h, uint32_t comp_id);
extern int mock_cp_hud_send_msg1(uint32_t maneuver, uint16_t dist_tenths, uint8_t dist_unit,
                                 uint16_t speed_limit, uint8_t speed_unit, uint8_t sync_bit);
extern int mock_cp_hud_send_msg2(const char *street, uint8_t sync_bit);
#else
static oc_reg_proc_fn g_real_reg_proc;
static oc_reg_mirror_fn g_real_reg_mirror;
static oc_open_dev_fn g_real_open_dev;
static oc_sess_status_fn g_real_sess_status;
static oc_close_dev_fn g_real_close_dev;
static oc_dereg_proc_fn g_real_dereg_proc;
static oc_start_nav_fn g_real_start_nav;
#endif

static void cp_zero(void *dst, size_t n) {
    uint8_t *p = (uint8_t *)dst;
    for (size_t i = 0u; i < n; ++i) p[i] = 0u;
}

static void cp_copy(void *dst, const void *src, size_t n) {
    uint8_t *d = (uint8_t *)dst;
    const uint8_t *s = (const uint8_t *)src;
    for (size_t i = 0u; i < n; ++i) d[i] = s[i];
}

static int cp_streq(const char *a, const char *b) {
    if (!a || !b) return 0;
    while (*a && *b) {
        if (*a != *b) return 0;
        ++a;
        ++b;
    }
    return *a == *b;
}

static void cp_strlcpy(char *dst, const char *src, size_t cap) {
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

/*
 * Lock order (strictly acyclic):
 *   1. g_cp_life_lock — serializes worker thread start/stop/join.
 *   2. g_cp_hud_lock  — strict leaf mutex protecting desired HUD state,
 *                       maneuver cache, active handles, callbacks, and wake pipe.
 *                       NEVER held across D-Bus, DevMgr IPC, file I/O, or callbacks.
 *   g_cp_diag_lock    — standalone leaf mutex serializing .diag snapshots and atomic
 *                       .diag.tmp writes; NEVER acquired while holding g_cp_hud_lock
 *                       or g_cp_life_lock.
 */
static oc_chmutex_t g_cp_life_lock;
static oc_chmutex_t g_cp_hud_lock;
static oc_chmutex_t g_cp_diag_lock;
static int g_cp_sync_state;
static int g_cp_hud_enabled_cache;

static oc_devmgr_disabled_cb_t g_orig_disabled_cb;
static oc_devmgr_notify_cb_t g_orig_notify_cb;
static oc_devmgr_nav_cb_t g_orig_guidance_cb;
static oc_devmgr_nav_cb_t g_orig_maneuver_cb;
static void *g_hud_proc;
static int g_mirroring_registered;
static void *g_active_dev;

static int g_cp_thread_alive;
static oc_chthread_t g_cp_thread;
static int g_cp_stop_pipe[2] = {-1, -1};
static int g_cp_wake_pipe[2] = {-1, -1};

typedef struct {
    int used;
    uint16_t index;
    uint32_t tick;
    uint32_t icon;
    int is_dest;
    char street[OC_HUD_STREET_CAP];
} oc_cp_mn_entry_t;

static oc_cp_mn_entry_t g_mn_cache[OC_CP_MANEUVER_CACHE_CAP];
static uint32_t g_mn_tick;
static uint16_t g_last_mlist[255];
static uint16_t g_last_mlist_count;

static int g_nav_active;
static uint32_t g_route_state;
static int g_have_active_idx;
static uint16_t g_active_idx;
static int g_have_turn;
static int g_mn_coalesce_pending;
static uint32_t g_mn_coalesce_deadline;
static uint32_t g_desired_maneuver;
static uint16_t g_desired_dist_tenths;
static uint8_t g_desired_dist_unit;
static char g_desired_street[OC_HUD_STREET_CAP];
static char g_dest_name[OC_HUD_STREET_CAP];
static uint32_t g_desired_seq;

/* Cached iAP2 delta distance fields (protected by g_cp_hud_lock). */
static int g_have_last_iap2_unit;
static uint32_t g_last_iap2_unit;
static int g_have_last_dist_str;
static char g_last_dist_str[256];
static uint16_t g_last_dist_str_len;
static int g_have_last_dist_meters;
static uint32_t g_last_dist_meters;

/* Lightweight runtime diagnostic counters written to /tmp/open-connect/hud-cp.diag. */
static uint32_t g_diag_reg_proc;
static uint32_t g_diag_reg_mirror;
static uint32_t g_diag_open_ok;
static uint32_t g_diag_open_miss;
static int32_t g_diag_start_rc = -999;
static uint32_t g_diag_detach;
static uint32_t g_diag_guid_cnt;
static uint32_t g_diag_guid_drop;
static uint32_t g_diag_man_cnt;
static uint32_t g_diag_man_drop;
static uint32_t g_diag_rg_valid;
static uint32_t g_diag_rg_state;
static int32_t g_diag_comp_id = -1;
static int32_t g_diag_active_idx = -1;
static uint32_t g_diag_mlcnt;
static uint32_t g_diag_cache_miss;
static uint32_t g_diag_mn_valid;
static uint32_t g_diag_mn_type;
static int32_t g_diag_raw_units = -1;
static uint32_t g_diag_parse_fail;
static uint32_t g_diag_vbs_ok;
static uint32_t g_diag_vbs_err;
static uint32_t g_diag_vbs_derr;
static int32_t g_diag_vbs_rc = -1;
static uint32_t g_diag_vbs_rc_err;
static uint32_t g_diag_last_icon;
static uint32_t g_diag_last_dist;
static uint32_t g_diag_last_unit;
static uint32_t g_diag_last_sync;
static int cp_hud_enabled(void);
static void cp_ensure_sync(void);
static uint32_t cp_now_ms(void);

typedef struct {
    uint32_t en;
    uint32_t reg_p;
    uint32_t reg_m;
    uint32_t open_ok;
    uint32_t open_miss;
    int32_t start_rc;
    uint32_t detach;
    uint32_t guid;
    uint32_t guid_drop;
    uint32_t rg_v;
    uint32_t rg_st;
    int32_t comp_id;
    int32_t active_idx;
    uint32_t mlcnt;
    uint32_t cache_miss;
    uint32_t man;
    uint32_t man_drop;
    uint32_t mn_v;
    uint32_t mn_t;
    int32_t raw_units;
    uint32_t parse_fail;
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
} oc_cp_diag_snap_t;

static size_t format_cp_diag(char buf[768], const oc_cp_diag_snap_t *s) {
    size_t pos = 0u;
    oc_hud_buf_str(buf, 768u, &pos, "en=");
    oc_hud_buf_u32(buf, 768u, &pos, s->en);
    oc_hud_buf_str(buf, 768u, &pos, " reg_p=");
    oc_hud_buf_u32(buf, 768u, &pos, s->reg_p);
    oc_hud_buf_str(buf, 768u, &pos, " reg_m=");
    oc_hud_buf_u32(buf, 768u, &pos, s->reg_m);
    oc_hud_buf_str(buf, 768u, &pos, " open_ok=");
    oc_hud_buf_u32(buf, 768u, &pos, s->open_ok);
    oc_hud_buf_str(buf, 768u, &pos, " open_miss=");
    oc_hud_buf_u32(buf, 768u, &pos, s->open_miss);
    oc_hud_buf_str(buf, 768u, &pos, " start_rc=");
    oc_hud_buf_i32(buf, 768u, &pos, s->start_rc);
    oc_hud_buf_str(buf, 768u, &pos, " detach=");
    oc_hud_buf_u32(buf, 768u, &pos, s->detach);
    oc_hud_buf_str(buf, 768u, &pos, "\nguid=");
    oc_hud_buf_u32(buf, 768u, &pos, s->guid);
    oc_hud_buf_str(buf, 768u, &pos, " guid_drop=");
    oc_hud_buf_u32(buf, 768u, &pos, s->guid_drop);
    oc_hud_buf_str(buf, 768u, &pos, " rg_v=");
    oc_hud_buf_hex(buf, 768u, &pos, s->rg_v);
    oc_hud_buf_str(buf, 768u, &pos, " rg_st=");
    oc_hud_buf_u32(buf, 768u, &pos, s->rg_st);
    oc_hud_buf_str(buf, 768u, &pos, " comp_id=");
    oc_hud_buf_i32(buf, 768u, &pos, s->comp_id);
    oc_hud_buf_str(buf, 768u, &pos, " active_idx=");
    oc_hud_buf_i32(buf, 768u, &pos, s->active_idx);
    oc_hud_buf_str(buf, 768u, &pos, " mlcnt=");
    oc_hud_buf_u32(buf, 768u, &pos, s->mlcnt);
    oc_hud_buf_str(buf, 768u, &pos, " cache_miss=");
    oc_hud_buf_u32(buf, 768u, &pos, s->cache_miss);
    oc_hud_buf_str(buf, 768u, &pos, "\nman=");
    oc_hud_buf_u32(buf, 768u, &pos, s->man);
    oc_hud_buf_str(buf, 768u, &pos, " man_drop=");
    oc_hud_buf_u32(buf, 768u, &pos, s->man_drop);
    oc_hud_buf_str(buf, 768u, &pos, " mn_v=");
    oc_hud_buf_hex(buf, 768u, &pos, s->mn_v);
    oc_hud_buf_str(buf, 768u, &pos, " mn_t=");
    oc_hud_buf_u32(buf, 768u, &pos, s->mn_t);
    oc_hud_buf_str(buf, 768u, &pos, " raw_units=");
    oc_hud_buf_i32(buf, 768u, &pos, s->raw_units);
    oc_hud_buf_str(buf, 768u, &pos, " parse_fail=");
    oc_hud_buf_u32(buf, 768u, &pos, s->parse_fail);
    oc_hud_buf_str(buf, 768u, &pos, "\nvbs_ok=");
    oc_hud_buf_u32(buf, 768u, &pos, s->vbs_ok);
    oc_hud_buf_str(buf, 768u, &pos, " vbs_err=");
    oc_hud_buf_u32(buf, 768u, &pos, s->vbs_err);
    oc_hud_buf_str(buf, 768u, &pos, " vbs_derr=");
    oc_hud_buf_u32(buf, 768u, &pos, s->vbs_derr);
    oc_hud_buf_str(buf, 768u, &pos, " vbs_rc=");
    oc_hud_buf_i32(buf, 768u, &pos, s->vbs_rc);
    oc_hud_buf_str(buf, 768u, &pos, " vbs_rc_err=");
    oc_hud_buf_u32(buf, 768u, &pos, s->vbs_rc_err);
    oc_hud_buf_str(buf, 768u, &pos, " icon=");
    oc_hud_buf_u32(buf, 768u, &pos, s->icon);
    oc_hud_buf_str(buf, 768u, &pos, " dist=");
    oc_hud_buf_u32(buf, 768u, &pos, s->dist);
    oc_hud_buf_str(buf, 768u, &pos, " unit=");
    oc_hud_buf_u32(buf, 768u, &pos, s->unit);
    oc_hud_buf_str(buf, 768u, &pos, " sync=");
    oc_hud_buf_u32(buf, 768u, &pos, s->sync);
    oc_hud_buf_str(buf, 768u, &pos, " ts_ms=");
    oc_hud_buf_u32(buf, 768u, &pos, s->ts_ms);
    oc_hud_buf_str(buf, 768u, &pos, "\n");
    return pos;
}

#ifdef OC_CARPLAY_HUD_HOST_TEST
static char g_test_cp_diag_path[256];
static char g_test_cp_diag_tmp[256];
static uint32_t g_test_cp_diag_writes;
static uint32_t g_test_cp_mono_offset_ms;
static uint32_t g_test_cp_mono_frozen;
static uint32_t g_test_cp_mono_frozen_ms;

void oc_test_cp_hud_set_diag_paths(const char *path, const char *tmp_path) {
    cp_ensure_sync();
    pthread_mutex_lock(&g_cp_diag_lock);
    cp_strlcpy(g_test_cp_diag_path, path ? path : "", sizeof(g_test_cp_diag_path));
    cp_strlcpy(g_test_cp_diag_tmp, tmp_path ? tmp_path : "", sizeof(g_test_cp_diag_tmp));
    __atomic_store_n(&g_test_cp_diag_writes, 0u, __ATOMIC_RELEASE);
    pthread_mutex_unlock(&g_cp_diag_lock);
}

uint32_t oc_test_cp_hud_diag_writes(void) {
    cp_ensure_sync();
    pthread_mutex_lock(&g_cp_diag_lock);
    uint32_t n = __atomic_load_n(&g_test_cp_diag_writes, __ATOMIC_ACQUIRE);
    pthread_mutex_unlock(&g_cp_diag_lock);
    return n;
}

size_t oc_test_cp_hud_format_max(char buf[768]) {
    oc_cp_diag_snap_t s;
    s.en = 1u;
    s.reg_p = 0xffffffffu;
    s.reg_m = 0xffffffffu;
    s.open_ok = 0xffffffffu;
    s.open_miss = 0xffffffffu;
    s.start_rc = -2147483647 - 1;
    s.detach = 0xffffffffu;
    s.guid = 0xffffffffu;
    s.guid_drop = 0xffffffffu;
    s.rg_v = 0xffffffffu;
    s.rg_st = 0xffffffffu;
    s.comp_id = -2147483647 - 1;
    s.active_idx = -2147483647 - 1;
    s.mlcnt = 0xffffffffu;
    s.cache_miss = 0xffffffffu;
    s.man = 0xffffffffu;
    s.man_drop = 0xffffffffu;
    s.mn_v = 0xffffffffu;
    s.mn_t = 0xffffffffu;
    s.raw_units = -2147483647 - 1;
    s.parse_fail = 0xffffffffu;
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
    return format_cp_diag(buf, &s);
}
#endif

static int cp_write_atomic_file(const char *tmp_path, const char *dst_path,
                                const char *buf, size_t len) {
    int fd = open(tmp_path,
                  OC_CHO_WRONLY | OC_CHO_CREAT | OC_CHO_TRUNC | OC_CHO_NOFOLLOW | OC_CHO_NONBLOCK |
                      OC_CHO_CLOEXEC,
                  0644);
    if (fd < 0) return 0;
    size_t off = 0u;
    int ok = 1;
    while (off < len) {
        oc_chssize_t n = write(fd, buf + off, len - off);
        if (n < 0 && OC_CHERRNO == OC_CHEINTR) continue;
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

static void cp_diag_write(void) {
    cp_ensure_sync();
    pthread_mutex_lock(&g_cp_diag_lock);
    oc_cp_diag_snap_t s;
    s.en = cp_hud_enabled() ? 1u : 0u;
    s.reg_p = __atomic_load_n(&g_diag_reg_proc, __ATOMIC_RELAXED);
    s.reg_m = __atomic_load_n(&g_diag_reg_mirror, __ATOMIC_RELAXED);
    s.open_ok = __atomic_load_n(&g_diag_open_ok, __ATOMIC_RELAXED);
    s.open_miss = __atomic_load_n(&g_diag_open_miss, __ATOMIC_RELAXED);
    s.start_rc = __atomic_load_n(&g_diag_start_rc, __ATOMIC_RELAXED);
    s.detach = __atomic_load_n(&g_diag_detach, __ATOMIC_RELAXED);
    s.guid = __atomic_load_n(&g_diag_guid_cnt, __ATOMIC_RELAXED);
    s.guid_drop = __atomic_load_n(&g_diag_guid_drop, __ATOMIC_RELAXED);
    s.rg_v = __atomic_load_n(&g_diag_rg_valid, __ATOMIC_RELAXED);
    s.rg_st = __atomic_load_n(&g_diag_rg_state, __ATOMIC_RELAXED);
    s.comp_id = __atomic_load_n(&g_diag_comp_id, __ATOMIC_RELAXED);
    s.active_idx = __atomic_load_n(&g_diag_active_idx, __ATOMIC_RELAXED);
    s.mlcnt = __atomic_load_n(&g_diag_mlcnt, __ATOMIC_RELAXED);
    s.cache_miss = __atomic_load_n(&g_diag_cache_miss, __ATOMIC_RELAXED);
    s.man = __atomic_load_n(&g_diag_man_cnt, __ATOMIC_RELAXED);
    s.man_drop = __atomic_load_n(&g_diag_man_drop, __ATOMIC_RELAXED);
    s.mn_v = __atomic_load_n(&g_diag_mn_valid, __ATOMIC_RELAXED);
    s.mn_t = __atomic_load_n(&g_diag_mn_type, __ATOMIC_RELAXED);
    s.raw_units = __atomic_load_n(&g_diag_raw_units, __ATOMIC_RELAXED);
    s.parse_fail = __atomic_load_n(&g_diag_parse_fail, __ATOMIC_RELAXED);
    s.vbs_ok = __atomic_load_n(&g_diag_vbs_ok, __ATOMIC_RELAXED);
    s.vbs_err = __atomic_load_n(&g_diag_vbs_err, __ATOMIC_RELAXED);
    s.vbs_derr = __atomic_load_n(&g_diag_vbs_derr, __ATOMIC_RELAXED);
    s.vbs_rc = __atomic_load_n(&g_diag_vbs_rc, __ATOMIC_RELAXED);
    s.vbs_rc_err = __atomic_load_n(&g_diag_vbs_rc_err, __ATOMIC_RELAXED);
    s.icon = __atomic_load_n(&g_diag_last_icon, __ATOMIC_RELAXED);
    s.dist = __atomic_load_n(&g_diag_last_dist, __ATOMIC_RELAXED);
    s.unit = __atomic_load_n(&g_diag_last_unit, __ATOMIC_RELAXED);
    s.sync = __atomic_load_n(&g_diag_last_sync, __ATOMIC_RELAXED);
    s.ts_ms = cp_now_ms();
    char buf[768];
    size_t pos = format_cp_diag(buf, &s);

#ifdef OC_CARPLAY_HUD_HOST_TEST
    if (g_test_cp_diag_path[0] && g_test_cp_diag_tmp[0]) {
        if (cp_write_atomic_file(g_test_cp_diag_tmp, g_test_cp_diag_path, buf, pos)) {
            __atomic_add_fetch(&g_test_cp_diag_writes, 1u, __ATOMIC_RELEASE);
        }
    }
#else
    static const char kDiag[] = "/tmp/open-connect/hud-cp.diag";
    static const char kDiagTmp[] = "/tmp/open-connect/hud-cp.diag.tmp";
    (void)cp_write_atomic_file(kDiagTmp, kDiag, buf, pos);
#endif
    pthread_mutex_unlock(&g_cp_diag_lock);
}

static void cp_ensure_sync(void) {
    if (__atomic_load_n(&g_cp_sync_state, __ATOMIC_ACQUIRE) == 2) return;
    int expected = 0;
    if (__atomic_compare_exchange_n(&g_cp_sync_state, &expected, 1, 0,
                                    __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
        pthread_mutex_init(&g_cp_life_lock, NULL);
        pthread_mutex_init(&g_cp_hud_lock, NULL);
        pthread_mutex_init(&g_cp_diag_lock, NULL);
        __atomic_store_n(&g_cp_sync_state, 2, __ATOMIC_RELEASE);
    } else {
        while (__atomic_load_n(&g_cp_sync_state, __ATOMIC_ACQUIRE) != 2) {
            __asm__ volatile("" ::: "memory");
        }
    }
}

static uint32_t cp_now_ms(void) {
#ifdef OC_CARPLAY_HUD_HOST_TEST
    if (__atomic_load_n(&g_test_cp_mono_frozen, __ATOMIC_ACQUIRE)) {
        return __atomic_load_n(&g_test_cp_mono_frozen_ms, __ATOMIC_ACQUIRE) +
               __atomic_load_n(&g_test_cp_mono_offset_ms, __ATOMIC_ACQUIRE);
    }
#endif
    oc_chtimespec_t ts;
    if (clock_gettime(OC_CHCLOCK_MONOTONIC, &ts) != 0) return 0u;
    uint32_t ns = (ts.tv_nsec >= 0 && ts.tv_nsec < 1000000000L) ? (uint32_t)ts.tv_nsec : 0u;
    uint32_t ms = (uint32_t)(((uint64_t)ns * 1125899907ULL) >> 50);
#ifdef OC_CARPLAY_HUD_HOST_TEST
    return (uint32_t)ts.tv_sec * 1000u + ms +
           __atomic_load_n(&g_test_cp_mono_offset_ms, __ATOMIC_ACQUIRE);
#else
    return (uint32_t)ts.tv_sec * 1000u + ms;
#endif
}

static int cp_time_reached(uint32_t now, uint32_t target) {
    return (int32_t)(now - target) >= 0;
}

static int cp_hud_enabled(void) {
#ifdef OC_CARPLAY_HUD_HOST_TEST
    (void)g_cp_hud_enabled_cache;
    return mock_cp_hud_enabled() ? 1 : 0;
#else
    int s = __atomic_load_n(&g_cp_hud_enabled_cache, __ATOMIC_ACQUIRE);
    if (s != 0) return s == 2;
    static const char kFlag[] = "/tmp/open-connect/feature/hud-nav.on";
    int fd = open(kFlag, OC_CHO_RDONLY | OC_CHO_CLOEXEC, 0);
    if (fd >= 0) {
        close(fd);
        __atomic_store_n(&g_cp_hud_enabled_cache, 2, __ATOMIC_RELEASE);
        return 1;
    }
    __atomic_store_n(&g_cp_hud_enabled_cache, 1, __ATOMIC_RELEASE);
    return 0;
#endif
}

/* Convert Apple iAP2 JunctionElementExitAngle (-180..180, 0=straight, +right, -left)
 * into oc_hud_roundabout_icon()'s 1..360 deg angle from 6 o'clock entry. */
static uint32_t map_cp_roundabout(int is_lht, int has_exit_angle, int16_t exit_angle,
                                  int32_t exit_num) {
    int32_t deg = -1;
    if (has_exit_angle && exit_angle >= -180 && exit_angle <= 180) {
        deg = is_lht ? (180 + (int32_t)exit_angle) : (180 - (int32_t)exit_angle);
        if (deg <= 0) deg += 360;
        if (deg > 360) deg -= 360;
    }
    return oc_hud_roundabout_icon(is_lht, deg, exit_num);
}

static int is_dest_maneuver(uint32_t maneuver_type) {
    return maneuver_type == 10u || maneuver_type == 12u || maneuver_type == 24u ||
           maneuver_type == 25u || maneuver_type == 27u;
}

/* Pure Apple iAP2 ManeuverType (0..53) -> Mazda HUD nextManeuverInfo (0..60). */
static uint32_t map_cp_maneuver(uint32_t maneuver_type, uint32_t drive_side,
                                int has_exit_angle, int16_t exit_angle) {
    int is_lht = (drive_side == 1u);
    if (maneuver_type >= 28u && maneuver_type <= 46u) {
        return map_cp_roundabout(is_lht, has_exit_angle, exit_angle,
                                 (int32_t)(maneuver_type - 27u));
    }
    switch (maneuver_type) {
    case 0u:  /* NO_TURN */
    case 3u:  /* STRAIGHT_AHEAD */
    case 5u:  /* FOLLOW_ROAD */
    case 11u: /* START_ROUTE */
        return OC_HUD_ICON_STRAIGHT;
    case 1u:  /* LEFT_TURN */
        return OC_HUD_ICON_TURN_LEFT;
    case 2u:  /* RIGHT_TURN */
        return OC_HUD_ICON_TURN_RIGHT;
    case 20u: /* LEFT_TURN_AT_END */
        return OC_HUD_ICON_T_LEFT;
    case 21u: /* RIGHT_TURN_AT_END */
        return OC_HUD_ICON_T_RIGHT;
    case 4u:  /* U_TURN */
    case 18u: /* START_ROUTE_WITH_U_TURN */
    case 26u: /* U_TURN_WHEN_POSSIBLE */
        return is_lht ? OC_HUD_ICON_UTURN_RIGHT : OC_HUD_ICON_UTURN_LEFT;
    case 6u:  /* ENTER_ROUNDABOUT */
    case 7u:  /* EXIT_ROUNDABOUT */
        return map_cp_roundabout(is_lht, has_exit_angle, exit_angle, -1);
    case 8u:  /* OFF_RAMP */
        return is_lht ? OC_HUD_ICON_EXIT_HWY_LEFT : OC_HUD_ICON_EXIT_HWY_RIGHT;
    case 9u:  /* ON_RAMP */
    case 51u: /* CHANGE_HIGHWAY */
        return OC_HUD_ICON_ENTER_HWY;
    case 10u: /* ARRIVE_END_OF_NAVIGATION */
    case 12u: /* ARRIVE_AT_DESTINATION */
    case 27u: /* ARRIVE_END_OF_DIRECTIONS */
        return OC_HUD_ICON_DEST;
    case 13u: /* KEEP_LEFT */
        return OC_HUD_ICON_FORK_LEFT;
    case 14u: /* KEEP_RIGHT */
        return OC_HUD_ICON_FORK_RIGHT;
    case 15u: /* ENTER_FERRY */
    case 17u: /* CHANGE_FERRY */
        return OC_HUD_ICON_FERRY_ENTER;
    case 16u: /* EXIT_FERRY */
        return OC_HUD_ICON_FERRY_EXIT;
    case 19u: /* U_TURN_AT_ROUNDABOUT */
        return oc_hud_roundabout_icon(is_lht, 360, -1);
    case 22u: /* HIGHWAY_OFF_RAMP_LEFT */
        return OC_HUD_ICON_EXIT_HWY_LEFT;
    case 23u: /* HIGHWAY_OFF_RAMP_RIGHT */
        return OC_HUD_ICON_EXIT_HWY_RIGHT;
    case 24u: /* ARRIVE_AT_DESTINATION_LEFT */
        return OC_HUD_ICON_DEST_LEFT;
    case 25u: /* ARRIVE_AT_DESTINATION_RIGHT */
        return OC_HUD_ICON_DEST_RIGHT;
    case 47u: /* SHARP_LEFT_TURN */
        return OC_HUD_ICON_SHARP_LEFT;
    case 48u: /* SHARP_RIGHT_TURN */
        return OC_HUD_ICON_SHARP_RIGHT;
    case 49u: /* SLIGHT_LEFT_TURN */
        return OC_HUD_ICON_SLIGHT_LEFT;
    case 50u: /* SLIGHT_RIGHT_TURN */
        return OC_HUD_ICON_SLIGHT_RIGHT;
    case 52u: /* CHANGE_HIGHWAY_LEFT */
        return OC_HUD_ICON_ENTER_HWY_LEFT;
    case 53u: /* CHANGE_HIGHWAY_RIGHT */
        return OC_HUD_ICON_ENTER_HWY_RIGHT;
    default:
        return OC_HUD_ICON_STRAIGHT;
    }
}

static int cp_is_digit(char c) {
    return c >= '0' && c <= '9';
}

static size_t cp_ws_len(const char *str, size_t pos, size_t end) {
    if (pos >= end) return 0u;
    uint8_t b0 = (uint8_t)str[pos];
    if (b0 == ' ' || b0 == '\t' || b0 == '\r' || b0 == '\n') return 1u;
    if (b0 == 0xC2u && pos + 1u < end && (uint8_t)str[pos + 1u] == 0xA0u) return 2u; /* NBSP */
    if (b0 == 0xE2u && pos + 2u < end && (uint8_t)str[pos + 1u] == 0x80u &&
        (uint8_t)str[pos + 2u] == 0xAFu) {
        return 3u; /* NNBSP */
    }
    return 0u;
}

static size_t cp_skip_ws(const char *str, size_t pos, size_t end) {
    while (pos < end) {
        size_t w = cp_ws_len(str, pos, end);
        if (w == 0u) break;
        pos += w;
    }
    return pos;
}

/* Decode UTF-8 ¼ (C2 BC -> 3 tenths), ½ (C2 BD -> 5), ¾ (C2 BE -> 8). */
static size_t cp_unicode_frac_tenths(const char *str, size_t pos, size_t end,
                                     uint32_t *tenths_out) {
    if (pos + 1u >= end || (uint8_t)str[pos] != 0xC2u) return 0u;
    uint8_t b1 = (uint8_t)str[pos + 1u];
    if (b1 == 0xBCu) {
        *tenths_out = 3u;
        return 2u;
    }
    if (b1 == 0xBDu) {
        *tenths_out = 5u;
        return 2u;
    }
    if (b1 == 0xBEu) {
        *tenths_out = 8u;
        return 2u;
    }
    return 0u;
}

static int cp_has_digit_or_ufrac_in(const char *str, size_t start, size_t end) {
    for (size_t i = start; i < end; ++i) {
        uint8_t b0 = (uint8_t)str[i];
        if (cp_is_digit((char)b0)) return 1;
        if (b0 == 0xC2u && i + 1u < end) {
            uint8_t b1 = (uint8_t)str[i + 1u];
            if ((b1 >= 0xBCu && b1 <= 0xBEu) || b1 == 0xB2u || b1 == 0xB3u || b1 == 0xB9u) {
                return 1;
            }
        } else if (b0 == 0xE2u && i + 2u < end) {
            uint8_t b1 = (uint8_t)str[i + 1u];
            uint8_t b2 = (uint8_t)str[i + 2u];
            if ((b1 == 0x81u && b2 == 0x84u) ||
                (b1 == 0x85u && b2 >= 0x90u && b2 <= 0x9Fu) ||
                (b1 == 0x86u && b2 == 0x89u)) {
                return 1;
            }
        }
    }
    return 0;
}

static int cp_bad_frac_tail(const char *str, size_t fpos, size_t actual) {
    if (fpos < actual) {
        char c = str[fpos];
        if (cp_is_digit(c) || c == '/' || c == '.' || c == ',') return 1;
        if ((uint8_t)c >= 0x80u && cp_ws_len(str, fpos, actual) == 0u) return 1;
    }
    return cp_has_digit_or_ufrac_in(str, fpos, actual);
}

/*
 * Strictly parse a leading numeric distance token ("0.4", "0.4 mi.", "0.250",
 * "500", "1,200", "0,8", "1.234,5", "1/2", "1/4", "1 1/2", "½", "1½", "1 ½")
 * into fixed-point tenths clamped to 65535. Returns 1 on strict match, 0 to
 * fall back to meters.
 */
static int parse_disp_tenths(const char *str, uint16_t len, uint16_t *tenths_out) {
    if (!str || len == 0u) return 0;
    size_t lim = (len < 256u) ? (size_t)len : 256u;
    size_t actual = 0u;
    while (actual < lim && str[actual] != '\0') ++actual;

    size_t pos = cp_skip_ws(str, 0u, actual);
    if (pos >= actual) return 0;

    /* Standalone UTF-8 Unicode fraction ("¼", "½", "¾", "½ mi"). */
    uint32_t ufrac = 0u;
    size_t uflen = cp_unicode_frac_tenths(str, pos, actual, &ufrac);
    if (uflen > 0u) {
        if (cp_bad_frac_tail(str, pos + uflen, actual)) return 0;
        *tenths_out = (uint16_t)ufrac;
        return 1;
    }

    if (!cp_is_digit(str[pos])) return 0;

    /* Scan pure leading digits to detect imperial fractions ("1/2", "1 1/2", "1½", "1 ½"). */
    size_t d_end = pos;
    uint32_t lead_val = 0u;
    int lead_ovf = 0;
    while (d_end < actual && cp_is_digit(str[d_end])) {
        uint32_t d = (uint32_t)(str[d_end] - '0');
        if (lead_val > 6553u) lead_ovf = 1;
        else lead_val = lead_val * 10u + d;
        ++d_end;
    }

    if (d_end < actual && str[d_end] == '/') {
        size_t fpos = d_end + 1u;
        if (fpos >= actual || !cp_is_digit(str[fpos])) return 0;
        uint32_t den = 0u;
        while (fpos < actual && cp_is_digit(str[fpos])) {
            if (den > 100000u) return 0;
            den = den * 10u + (uint32_t)(str[fpos] - '0');
            ++fpos;
        }
        if (den == 0u || cp_bad_frac_tail(str, fpos, actual)) {
            return 0;
        }
        if (lead_ovf || lead_val > 6553u) return 0;
        uint32_t num10 = lead_val * 10u + (den >> 1);
        uint32_t tenths = oc_hud_div_u32(num10, den);
        if (tenths > 65535u) tenths = 65535u;
        *tenths_out = (uint16_t)tenths;
        return 1;
    }

    /* Check mixed Unicode ("1½", "1 ½", "1\u00a0½") and mixed ASCII ("1 1/2", "1\u00a01/2") fractions. */
    size_t sp_end = cp_skip_ws(str, d_end, actual);
    uflen = cp_unicode_frac_tenths(str, sp_end, actual, &ufrac);
    if (uflen > 0u) {
        if (cp_bad_frac_tail(str, sp_end + uflen, actual)) return 0;
        if (lead_ovf) {
            *tenths_out = 65535u;
            return 1;
        }
        uint32_t tenths = lead_val * 10u + ufrac;
        if (tenths > 65535u) tenths = 65535u;
        *tenths_out = (uint16_t)tenths;
        return 1;
    }

    if (sp_end > d_end && sp_end < actual && cp_is_digit(str[sp_end])) {
        size_t npos = sp_end;
        uint32_t num = 0u;
        while (npos < actual && cp_is_digit(str[npos])) {
            if (num > 6553u) return 0;
            num = num * 10u + (uint32_t)(str[npos] - '0');
            ++npos;
        }
        if (npos < actual && str[npos] == '/') {
            size_t fpos = npos + 1u;
            if (fpos >= actual || !cp_is_digit(str[fpos])) return 0;
            uint32_t den = 0u;
            while (fpos < actual && cp_is_digit(str[fpos])) {
                if (den > 100000u) return 0;
                den = den * 10u + (uint32_t)(str[fpos] - '0');
                ++fpos;
            }
            if (den == 0u || cp_bad_frac_tail(str, fpos, actual)) {
                return 0;
            }
            if (lead_ovf) {
                *tenths_out = 65535u;
                return 1;
            }
            uint32_t frac_t = oc_hud_div_u32(num * 10u + (den >> 1), den);
            uint32_t tenths = lead_val * 10u + frac_t;
            if (tenths > 65535u) tenths = 65535u;
            *tenths_out = (uint16_t)tenths;
            return 1;
        }
    }

    /* Scan strict leading decimal/thousands numeric token; stop before units/punctuation. */
    size_t tok_start = pos;
    size_t tok_end = pos;
    size_t last_sep = actual;
    char last_sep_ch = '\0';
    int sep_count = 0;
    size_t first_sep = actual;
    while (tok_end < actual) {
        char c = str[tok_end];
        if (cp_is_digit(c)) {
            ++tok_end;
        } else if ((c == '.' || c == ',') && tok_end + 1u < actual &&
                   cp_is_digit(str[tok_end + 1u])) {
            if (sep_count == 0) first_sep = tok_end;
            last_sep = tok_end;
            last_sep_ch = c;
            ++sep_count;
            ++tok_end;
        } else {
            break;
        }
    }
    /* Reject trailing '/', unknown non-ASCII byte immediately trailing digits, or any
     * remaining ASCII digits / Unicode fractions (e.g. "1 500 m", "1\xc2\xa0500 m",
     * "1'500 m", "1..5", "1,.5", "1⅓") so caller falls back cleanly to exact dist_meters. */
    if (tok_end < actual) {
        if (str[tok_end] == '/' ||
            ((uint8_t)str[tok_end] >= 0x80u && cp_ws_len(str, tok_end, actual) == 0u)) {
            return 0;
        }
    }
    if (cp_has_digit_or_ufrac_in(str, tok_end, actual)) {
        return 0;
    }

    size_t dec_pos = tok_end;
    if (sep_count > 0) {
        int same_sep_before = 0;
        for (size_t i = tok_start; i < last_sep; ++i) {
            if (str[i] == last_sep_ch) ++same_sep_before;
        }
        size_t digits_before_first = first_sep - tok_start;
        size_t digits_after_last = tok_end - (last_sep + 1u);

        if (same_sep_before == 0) {
            /* Single separator with 3 trailing digits and 1..3 non-zero leading digits
             * (e.g. "1,500", "1.500") is a thousands separator; "0.250" is decimal. */
            int is_thousands = (sep_count == 1 && digits_after_last == 3u &&
                                digits_before_first >= 1u && digits_before_first <= 3u &&
                                !(digits_before_first == 1u && str[tok_start] == '0'));
            if (!is_thousands) {
                dec_pos = last_sep;
            }
        }
        /* Validate every thousands-group before dec_pos uses a consistent separator
         * and has exactly 3 digits (rejects "1.2.3", "1,234.567.890"). */
        size_t grp_digits = 0u;
        int seen_grp_sep = 0;
        char grp_sep_ch = '\0';
        for (size_t i = tok_start; i < dec_pos; ++i) {
            char c = str[i];
            if (cp_is_digit(c)) {
                ++grp_digits;
            } else {
                if (seen_grp_sep) {
                    if (c != grp_sep_ch || grp_digits != 3u) return 0;
                } else {
                    if (grp_digits == 0u || grp_digits > 3u) return 0;
                    grp_sep_ch = c;
                    seen_grp_sep = 1;
                }
                grp_digits = 0u;
            }
        }
        if (seen_grp_sep && grp_digits != 3u) return 0;
    }

    uint32_t whole = 0u;
    int whole_overflow = 0;
    for (size_t i = tok_start; i < dec_pos; ++i) {
        char c = str[i];
        if (cp_is_digit(c)) {
            uint32_t d = (uint32_t)(c - '0');
            if (whole > 6553u) {
                whole_overflow = 1;
            } else {
                whole = whole * 10u + d;
            }
        }
    }

    uint32_t frac1 = 0u;
    uint32_t frac2 = 0u;
    if (dec_pos < tok_end) {
        size_t fidx = 0u;
        for (size_t i = dec_pos + 1u; i < tok_end; ++i) {
            char c = str[i];
            if (cp_is_digit(c)) {
                if (fidx == 0u) frac1 = (uint32_t)(c - '0');
                else if (fidx == 1u) frac2 = (uint32_t)(c - '0');
                ++fidx;
            }
        }
    }

    if (whole_overflow) {
        *tenths_out = 65535u;
        return 1;
    }
    uint32_t tenths = whole * 10u + frac1 + ((frac2 >= 5u) ? 1u : 0u);
    if (tenths > 65535u) tenths = 65535u;
    *tenths_out = (uint16_t)tenths;
    return 1;
}

static void map_cp_distance(int has_meters, uint32_t dist_meters, int has_str, const char *str,
                            uint16_t str_len, int has_units, uint32_t iap2_unit,
                            uint16_t *tenths_out, uint8_t *unit_out, int *parse_failed_out) {
    if (parse_failed_out) *parse_failed_out = 0;
    uint8_t m_unit = OC_HUD_UNIT_NONE;
    if (has_units) {
        switch (iap2_unit) {
        case OC_IAP2_UNIT_KM: m_unit = OC_HUD_UNIT_KM; break;
        case OC_IAP2_UNIT_MI: m_unit = OC_HUD_UNIT_MI; break;
        case OC_IAP2_UNIT_M:  m_unit = OC_HUD_UNIT_M; break;
        case OC_IAP2_UNIT_YD: m_unit = OC_HUD_UNIT_YD; break;
        case OC_IAP2_UNIT_FT: m_unit = OC_HUD_UNIT_FT; break;
        default:              m_unit = OC_HUD_UNIT_NONE; break;
        }
    }

    uint16_t parsed = 0u;
    if (m_unit != OC_HUD_UNIT_NONE && has_str) {
        if (parse_disp_tenths(str, str_len, &parsed)) {
            *tenths_out = parsed;
            *unit_out = m_unit;
            return;
        }
        if (parse_failed_out && str && str_len > 0u && str[0] != '\0') {
            *parse_failed_out = 1;
        }
    }

    if (has_meters && dist_meters != 0xffffffffu) {
        if (dist_meters >= 1000u) {
            uint32_t km10 = (dist_meters <= 0xffffff9bu)
                                ? oc_hud_div_u32(dist_meters + 50u, 100u)
                                : 65535u;
            if (km10 > 65535u) km10 = 65535u;
            *tenths_out = (uint16_t)km10;
            *unit_out = OC_HUD_UNIT_KM;
        } else {
            *tenths_out = (uint16_t)(dist_meters * 10u);
            *unit_out = OC_HUD_UNIT_M;
        }
        return;
    }

    *tenths_out = 0u;
    *unit_out = OC_HUD_UNIT_NONE;
}

#ifdef OC_CARPLAY_HUD_HOST_TEST
uint32_t oc_test_cp_hud_map_maneuver(uint32_t maneuver_type, uint32_t drive_side,
                                     int has_exit_angle, int16_t exit_angle) {
    return map_cp_maneuver(maneuver_type, drive_side, has_exit_angle, exit_angle);
}
void oc_test_cp_hud_map_distance(int has_meters, uint32_t dist_meters, int has_str,
                                 const char *str, uint16_t str_len, int has_units,
                                 uint32_t iap2_unit, uint16_t *tenths_out, uint8_t *unit_out) {
    map_cp_distance(has_meters, dist_meters, has_str, str, str_len, has_units, iap2_unit,
                    tenths_out, unit_out, NULL);
}
#endif

static void cp_wake_locked(void) {
    if (g_cp_wake_pipe[1] >= 0) {
        char b = 1;
        (void)write(g_cp_wake_pipe[1], &b, 1);
    }
}

static void cp_clear_cache_locked(void) {
    for (size_t i = 0u; i < OC_CP_MANEUVER_CACHE_CAP; ++i) {
        g_mn_cache[i].used = 0;
        g_mn_cache[i].index = 0u;
        g_mn_cache[i].tick = 0u;
        g_mn_cache[i].icon = OC_HUD_ICON_NONE;
        g_mn_cache[i].is_dest = 0;
        g_mn_cache[i].street[0] = '\0';
    }
    g_mn_tick = 0u;
    g_last_mlist_count = 0u;
}

static void cp_clear_dist_turn_locked(void) {
    g_have_last_dist_str = 0;
    g_last_dist_str[0] = '\0';
    g_last_dist_str_len = 0u;
    g_have_last_dist_meters = 0;
    g_last_dist_meters = 0u;
}

static void cp_clear_dist_all_locked(void) {
    cp_clear_dist_turn_locked();
    g_have_last_iap2_unit = 0;
    g_last_iap2_unit = 0u;
}

static void cp_clear_state_locked(void) {
    g_nav_active = 0;
    g_route_state = OC_IAP2_ROUTE_NO_ROUTE;
    g_have_active_idx = 0;
    g_active_idx = 0u;
    g_have_turn = 0;
    g_mn_coalesce_pending = 0;
    g_mn_coalesce_deadline = 0u;
    g_desired_maneuver = OC_HUD_ICON_NONE;
    g_desired_dist_tenths = 0u;
    g_desired_dist_unit = OC_HUD_UNIT_NONE;
    g_desired_street[0] = '\0';
    g_dest_name[0] = '\0';
    cp_clear_dist_all_locked();
    cp_clear_cache_locked();
    __atomic_store_n(&g_diag_active_idx, -1, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_mlcnt, 0u, __ATOMIC_RELAXED);
    ++g_desired_seq;
    cp_wake_locked();
}

static void cp_detach_device(void *proc_h, void *dev_h, int match_any_dev) {
    if (!proc_h) return;
    pthread_mutex_lock(&g_cp_hud_lock);
    if (g_hud_proc == proc_h && g_active_dev != NULL &&
        (match_any_dev || g_active_dev == dev_h)) {
        g_active_dev = NULL;
        __atomic_add_fetch(&g_diag_detach, 1u, __ATOMIC_RELAXED);
        cp_clear_state_locked();
    }
    pthread_mutex_unlock(&g_cp_hud_lock);
}

static int cp_mlist_pos_locked(uint16_t idx) {
    for (uint16_t i = 0u; i < g_last_mlist_count; ++i) {
        if (g_last_mlist[i] == idx) return (int)i;
    }
    return -1;
}

static const oc_cp_mn_entry_t *cp_cache_find_locked(uint16_t idx) {
    for (size_t i = 0u; i < OC_CP_MANEUVER_CACHE_CAP; ++i) {
        if (g_mn_cache[i].used && g_mn_cache[i].index == idx) {
            g_mn_cache[i].tick = ++g_mn_tick;
            return &g_mn_cache[i];
        }
    }
    return NULL;
}

/*
 * Pick the best eviction slot when g_mn_cache is full:
 *   - Never evict g_active_idx if any other slot exists.
 *   - Tier 0 (evict first): already passed (< g_active_idx) and absent from g_last_mlist,
 *     ordered by true LRU (oldest tick).
 *   - Tier 1: absent from g_last_mlist (or g_last_mlist empty), ordered by largest index
 *     (protecting earliest upcoming turns), then oldest tick.
 *   - Tier 2 (evict last): present in g_last_mlist, ordered by largest list position
 *     (protecting earliest upcoming turns), then oldest tick.
 */
static size_t cp_cache_pick_victim_locked(void) {
    size_t best_slot = 0u;
    int best_active = 1;
    int best_tier = 3;
    int best_pos = -1;
    uint16_t best_idx = 0u;
    uint32_t best_tick = 0u;
    int have_best = 0;

    for (size_t i = 0u; i < OC_CP_MANEUVER_CACHE_CAP; ++i) {
        if (!g_mn_cache[i].used) return i;
        uint16_t idx = g_mn_cache[i].index;
        uint32_t tick = g_mn_cache[i].tick;
        int is_active = (g_have_active_idx && idx == g_active_idx) ? 1 : 0;
        int pos = cp_mlist_pos_locked(idx);
        int tier = (pos >= 0) ? 2 : ((g_have_active_idx && idx < g_active_idx) ? 0 : 1);

        int better = 0;
        if (!have_best) {
            better = 1;
        } else if (is_active != best_active) {
            better = !is_active;
        } else if (tier != best_tier) {
            better = (tier < best_tier);
        } else if (tier == 0) {
            better = ((int32_t)(tick - best_tick) < 0);
        } else if (tier == 2) {
            if (pos != best_pos) better = (pos > best_pos);
            else better = ((int32_t)(tick - best_tick) < 0);
        } else {
            if (idx != best_idx) better = (idx > best_idx);
            else better = ((int32_t)(tick - best_tick) < 0);
        }

        if (better) {
            have_best = 1;
            best_slot = i;
            best_active = is_active;
            best_tier = tier;
            best_pos = pos;
            best_idx = idx;
            best_tick = tick;
        }
    }
    return best_slot;
}

static void cp_apply_maneuver_locked(const oc_cp_mn_entry_t *e, int *changed_io) {
    char street[OC_HUD_STREET_CAP];
    if (e->street[0]) {
        cp_strlcpy(street, e->street, sizeof(street));
    } else if (e->is_dest && g_dest_name[0]) {
        cp_strlcpy(street, g_dest_name, sizeof(street));
    } else {
        street[0] = '\0';
    }
    if (g_mn_coalesce_pending) {
        g_mn_coalesce_pending = 0;
        g_mn_coalesce_deadline = 0u;
    }
    if (!g_have_turn || g_desired_maneuver != e->icon || !cp_streq(g_desired_street, street)) {
        g_have_turn = 1;
        g_desired_maneuver = e->icon;
        cp_strlcpy(g_desired_street, street, sizeof(g_desired_street));
        *changed_io = 1;
    }
}

static void oc_cp_disabled_cap_cb(void *proc_h, void *dev_info, void *detach_cause,
                                  void *user_ctx) {
    cp_ensure_sync();
    pthread_mutex_lock(&g_cp_hud_lock);
    oc_devmgr_disabled_cb_t orig = g_orig_disabled_cb;
    pthread_mutex_unlock(&g_cp_hud_lock);

    void *dev_h = NULL;
    if (dev_info) {
        cp_copy(&dev_h, (const uint8_t *)dev_info + OC_DEVMGR_DEVINFO_DEVH_OFF, sizeof(dev_h));
    }
    cp_detach_device(proc_h, dev_h, dev_h == NULL);

    if (orig) orig(proc_h, dev_info, detach_cause, user_ctx);
}

static void oc_cp_device_notify_cb(void *proc_h, void *dev_info, uint32_t update_info,
                                   void *user_ctx) {
    cp_ensure_sync();
    pthread_mutex_lock(&g_cp_hud_lock);
    oc_devmgr_notify_cb_t orig = g_orig_notify_cb;
    pthread_mutex_unlock(&g_cp_hud_lock);

    if (dev_info) {
        uint32_t notify_state = 0u;
        cp_copy(&notify_state, (const uint8_t *)dev_info + OC_DEVMGR_DEVINFO_NOTIFY_OFF,
                sizeof(notify_state));
        if (notify_state == OC_DEVMGR_NOTIFY_DEACTIVATED) {
            void *dev_h = NULL;
            cp_copy(&dev_h, (const uint8_t *)dev_info + OC_DEVMGR_DEVINFO_DEVH_OFF, sizeof(dev_h));
            cp_detach_device(proc_h, dev_h, dev_h == NULL);
        }
    }

    if (orig) orig(proc_h, dev_info, update_info, user_ctx);
}

static void oc_cp_nav_maneuver_cb(void *proc_h, void *dev_h, void *user_ctx, const void *data) {
    cp_ensure_sync();
    pthread_mutex_lock(&g_cp_hud_lock);
    oc_devmgr_nav_cb_t orig = g_orig_maneuver_cb;
    pthread_mutex_unlock(&g_cp_hud_lock);

    if (orig) orig(proc_h, dev_h, user_ctx, data);
    if (!data) return;

    const oc_cp_maneuver_update_t *m = (const oc_cp_maneuver_update_t *)data;
    uint32_t mc = __atomic_add_fetch(&g_diag_man_cnt, 1u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_mn_valid, m->valid_info, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_mn_type, m->maneuver_type, __ATOMIC_RELAXED);
    if (m->valid_info & OC_IAP2_MN_BIT_COMP_ID) {
        __atomic_store_n(&g_diag_comp_id, (int32_t)m->component_id, __ATOMIC_RELAXED);
    }
    if (!(m->valid_info & OC_IAP2_MN_BIT_INDEX)) {
        __atomic_add_fetch(&g_diag_man_drop, 1u, __ATOMIC_RELAXED);
        pthread_mutex_lock(&g_cp_hud_lock);
        cp_wake_locked();
        pthread_mutex_unlock(&g_cp_hud_lock);
        return;
    }

    uint32_t mtype = (m->valid_info & OC_IAP2_MN_BIT_TYPE) ? m->maneuver_type : 0u;
    uint32_t drive = (m->valid_info & OC_IAP2_MN_BIT_DRIVE_SIDE) ? m->drive_side : 0u;
    int has_eang = (m->valid_info & OC_IAP2_MN_BIT_EXIT_ANGLE) ? 1 : 0;
    uint32_t icon = map_cp_maneuver(mtype, drive, has_eang, m->exit_angle);
    int is_dest = is_dest_maneuver(mtype);

    char street[OC_HUD_STREET_CAP];
    street[0] = '\0';
    if ((m->valid_info & OC_IAP2_MN_BIT_AFTER_ROAD) && m->after_road_len > 0u) {
        uint32_t rlen = (m->after_road_len <= 256u) ? (uint32_t)m->after_road_len : 256u;
        oc_hud_copy_utf8(street, m->after_road, rlen);
    }
    if (!street[0] && (m->valid_info & OC_IAP2_MN_BIT_DESC) && m->maneuver_desc_len > 0u) {
        uint32_t dlen = (m->maneuver_desc_len <= 256u) ? (uint32_t)m->maneuver_desc_len : 256u;
        oc_hud_copy_utf8(street, m->maneuver_desc, dlen);
    }

    pthread_mutex_lock(&g_cp_hud_lock);
    if (!g_hud_proc || proc_h != g_hud_proc || !g_active_dev || dev_h != g_active_dev) {
        __atomic_add_fetch(&g_diag_man_drop, 1u, __ATOMIC_RELAXED);
        cp_wake_locked();
        pthread_mutex_unlock(&g_cp_hud_lock);
        return;
    }

    size_t slot = OC_CP_MANEUVER_CACHE_CAP;
    size_t free_slot = OC_CP_MANEUVER_CACHE_CAP;
    for (size_t i = 0u; i < OC_CP_MANEUVER_CACHE_CAP; ++i) {
        if (g_mn_cache[i].used && g_mn_cache[i].index == m->index) {
            slot = i;
            break;
        }
        if (!g_mn_cache[i].used && free_slot == OC_CP_MANEUVER_CACHE_CAP) {
            free_slot = i;
        }
    }
    if (slot == OC_CP_MANEUVER_CACHE_CAP) {
        slot = (free_slot < OC_CP_MANEUVER_CACHE_CAP) ? free_slot : cp_cache_pick_victim_locked();
    }
    g_mn_cache[slot].used = 1;
    g_mn_cache[slot].index = m->index;
    g_mn_cache[slot].tick = ++g_mn_tick;
    g_mn_cache[slot].icon = icon;
    g_mn_cache[slot].is_dest = is_dest;
    cp_strlcpy(g_mn_cache[slot].street, street, sizeof(g_mn_cache[slot].street));

    int changed = 0;
    if (g_nav_active && g_have_active_idx && g_active_idx == m->index) {
        cp_apply_maneuver_locked(&g_mn_cache[slot], &changed);
    }
    if (changed) {
        ++g_desired_seq;
        cp_wake_locked();
    } else if (mc == 1u || (mc & 15u) == 0u) {
        cp_wake_locked();
    }
    pthread_mutex_unlock(&g_cp_hud_lock);
}

static void oc_cp_nav_guidance_cb(void *proc_h, void *dev_h, void *user_ctx, const void *data) {
    cp_ensure_sync();
    pthread_mutex_lock(&g_cp_hud_lock);
    oc_devmgr_nav_cb_t orig = g_orig_guidance_cb;
    pthread_mutex_unlock(&g_cp_hud_lock);

    if (orig) orig(proc_h, dev_h, user_ctx, data);
    if (!data) return;

    const oc_cp_guidance_update_t *g = (const oc_cp_guidance_update_t *)data;
    uint32_t v = g->valid_info;
    uint32_t gc = __atomic_add_fetch(&g_diag_guid_cnt, 1u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_rg_valid, v, __ATOMIC_RELAXED);
    if (v & OC_IAP2_RG_BIT_COMP_ID) {
        __atomic_store_n(&g_diag_comp_id, (int32_t)g->component_id, __ATOMIC_RELAXED);
    }
    if (v & OC_IAP2_RG_BIT_ROUTE_STATE) {
        __atomic_store_n(&g_diag_rg_state, g->route_state, __ATOMIC_RELAXED);
    }

    char dest_buf[OC_HUD_STREET_CAP];
    int have_dest_update = 0;
    if (v & OC_IAP2_RG_BIT_DEST_NAME) {
        have_dest_update = 1;
        uint32_t dlen = (g->dest_name_len <= 256u) ? (uint32_t)g->dest_name_len : 256u;
        oc_hud_copy_utf8(dest_buf, g->dest_name, dlen);
    }

    int have_dist_update = (v & (OC_IAP2_RG_BIT_DIST_NEXT | OC_IAP2_RG_BIT_DIST_STR |
                                 OC_IAP2_RG_BIT_DIST_UNITS))
                               ? 1
                               : 0;

    pthread_mutex_lock(&g_cp_hud_lock);
    if (!g_hud_proc || proc_h != g_hud_proc || !g_active_dev || dev_h != g_active_dev) {
        __atomic_add_fetch(&g_diag_guid_drop, 1u, __ATOMIC_RELAXED);
        cp_wake_locked();
        pthread_mutex_unlock(&g_cp_hud_lock);
        return;
    }

    if ((v & OC_IAP2_RG_BIT_ROUTE_STATE) && g->route_state == OC_IAP2_ROUTE_NO_ROUTE) {
        cp_clear_state_locked();
        pthread_mutex_unlock(&g_cp_hud_lock);
        return;
    }

    int changed = 0;
    int diag_wake = 0;
    int reroute_cleared = 0;
    int cache_cleared = 0;
    if (v & OC_IAP2_RG_BIT_ROUTE_STATE) {
        uint32_t prev_state = g_route_state;
        g_route_state = g->route_state;
        if (g->route_state == OC_IAP2_ROUTE_SET || g->route_state == OC_IAP2_ROUTE_ARRIVED ||
            g->route_state == OC_IAP2_ROUTE_PROCEED_TO_ROUTE) {
            g_nav_active = 1;
        } else if (g->route_state == OC_IAP2_ROUTE_REROUTING ||
                   g->route_state == OC_IAP2_ROUTE_LOADING ||
                   g->route_state == OC_IAP2_ROUTE_LOCATING) {
            if (prev_state == OC_IAP2_ROUTE_SET || prev_state == OC_IAP2_ROUTE_ARRIVED ||
                prev_state == OC_IAP2_ROUTE_PROCEED_TO_ROUTE) {
                cp_clear_cache_locked();
                cache_cleared = 1;
            }
            if (!(v & OC_IAP2_RG_BIT_MANEUVER_LST) || g->maneuver_list_count == 0u) {
                reroute_cleared = 1;
                g_last_mlist_count = 0u;
                cp_clear_dist_turn_locked();
                __atomic_store_n(&g_diag_active_idx, -1, __ATOMIC_RELAXED);
                __atomic_store_n(&g_diag_mlcnt, 0u, __ATOMIC_RELAXED);
                if (g_have_turn || g_have_active_idx || g_mn_coalesce_pending) {
                    g_have_turn = 0;
                    g_have_active_idx = 0;
                    g_mn_coalesce_pending = 0;
                    g_mn_coalesce_deadline = 0u;
                    g_desired_maneuver = OC_HUD_ICON_NONE;
                    g_desired_dist_tenths = 0u;
                    g_desired_dist_unit = OC_HUD_UNIT_NONE;
                    g_desired_street[0] = '\0';
                    changed = 1;
                }
            }
        }
    }

    if (have_dest_update) {
        cp_strlcpy(g_dest_name, dest_buf, sizeof(g_dest_name));
    }

    if (v & OC_IAP2_RG_BIT_MANEUVER_LST) {
        uint16_t mlcnt = (g->maneuver_list_count <= 255u) ? g->maneuver_list_count : 255u;
        for (uint16_t i = 0u; i < mlcnt; ++i) {
            g_last_mlist[i] = g->maneuver_list[i];
        }
        g_last_mlist_count = mlcnt;
        __atomic_store_n(&g_diag_mlcnt, (uint32_t)mlcnt, __ATOMIC_RELAXED);

        if (mlcnt > 0u) {
            uint16_t idx = g->maneuver_list[0];
            int idx_changed = (cache_cleared || !g_have_active_idx || g_active_idx != idx);
            g_nav_active = 1;
            g_have_active_idx = 1;
            g_active_idx = idx;
            __atomic_store_n(&g_diag_active_idx, (int32_t)idx, __ATOMIC_RELAXED);
            if (idx_changed) {
                cp_clear_dist_turn_locked();
            }
            const oc_cp_mn_entry_t *e = cp_cache_find_locked(idx);
            if (e) {
                cp_apply_maneuver_locked(e, &changed);
            } else {
                __atomic_add_fetch(&g_diag_cache_miss, 1u, __ATOMIC_RELAXED);
                diag_wake = 1;
                if (idx_changed) {
                    /* Hold emission briefly for the paired RouteManeuverUpdate instead of
                     * flashing a blank HUD frame on every uncached maneuver transition. */
                    g_have_turn = 0;
                    g_mn_coalesce_pending = 1;
                    g_mn_coalesce_deadline = cp_now_ms() + OC_CP_HUD_COALESCE_MS;
                    changed = 1;
                }
            }
            if (idx_changed && !have_dist_update) {
                g_desired_dist_tenths = 0u;
                g_desired_dist_unit = OC_HUD_UNIT_NONE;
                changed = 1;
            }
        } else if (g_route_state != OC_IAP2_ROUTE_ARRIVED) {
            cp_clear_dist_turn_locked();
            __atomic_store_n(&g_diag_active_idx, -1, __ATOMIC_RELAXED);
            if (g_have_turn || g_have_active_idx || g_mn_coalesce_pending) {
                g_have_turn = 0;
                g_have_active_idx = 0;
                g_mn_coalesce_pending = 0;
                g_mn_coalesce_deadline = 0u;
                g_desired_maneuver = OC_HUD_ICON_NONE;
                g_desired_dist_tenths = 0u;
                g_desired_dist_unit = OC_HUD_UNIT_NONE;
                g_desired_street[0] = '\0';
                changed = 1;
            }
        }
    } else if (have_dest_update && g_have_active_idx) {
        const oc_cp_mn_entry_t *e = cp_cache_find_locked(g_active_idx);
        if (e) cp_apply_maneuver_locked(e, &changed);
    }

    if (have_dist_update) {
        if (v & OC_IAP2_RG_BIT_DIST_UNITS) {
            g_have_last_iap2_unit = 1;
            g_last_iap2_unit = g->dist_to_next_units;
            __atomic_store_n(&g_diag_raw_units, (int32_t)g->dist_to_next_units, __ATOMIC_RELAXED);
        }
        if (!reroute_cleared) {
            if (v & OC_IAP2_RG_BIT_DIST_STR) {
                uint16_t slen =
                    (g->dist_to_next_str_len <= 256u) ? g->dist_to_next_str_len : 256u;
                if (slen > 0u && g->dist_to_next_str[0] != '\0') {
                    g_have_last_dist_str = 1;
                    g_last_dist_str_len = slen;
                    cp_copy(g_last_dist_str, g->dist_to_next_str, slen);
                    if (slen < 256u) g_last_dist_str[slen] = '\0';
                } else {
                    g_have_last_dist_str = 0;
                    g_last_dist_str[0] = '\0';
                    g_last_dist_str_len = 0u;
                }
            }
            if (v & OC_IAP2_RG_BIT_DIST_NEXT) {
                g_have_last_dist_meters = 1;
                g_last_dist_meters = g->dist_to_next;
            }
            if (g_nav_active || g_have_turn) {
                uint16_t tenths = 0u;
                uint8_t unit = OC_HUD_UNIT_NONE;
                int parse_failed = 0;
                map_cp_distance(g_have_last_dist_meters, g_last_dist_meters,
                                g_have_last_dist_str, g_last_dist_str, g_last_dist_str_len,
                                g_have_last_iap2_unit, g_last_iap2_unit, &tenths, &unit,
                                &parse_failed);
                if (parse_failed &&
                    (v & (OC_IAP2_RG_BIT_DIST_STR | OC_IAP2_RG_BIT_DIST_UNITS))) {
                    __atomic_add_fetch(&g_diag_parse_fail, 1u, __ATOMIC_RELAXED);
                    diag_wake = 1;
                }
                if (g_desired_dist_tenths != tenths || g_desired_dist_unit != unit) {
                    g_desired_dist_tenths = tenths;
                    g_desired_dist_unit = unit;
                    changed = 1;
                }
            }
        }
    }

    if (changed) {
        ++g_desired_seq;
        cp_wake_locked();
    } else if (diag_wake || gc == 1u || (gc & 15u) == 0u) {
        cp_wake_locked();
    }
    pthread_mutex_unlock(&g_cp_hud_lock);
}

static int chdbus_wait_writable(DBusConnection *conn, int timeout_ms) {
    if (!conn || !dbus_connection_get_is_connected(conn)) return 0;
    int fd = -1;
    if (!dbus_connection_get_unix_fd(conn, &fd) || fd < 0) return 0;
    uint32_t deadline = cp_now_ms() + (uint32_t)timeout_ms;
    for (;;) {
        uint32_t now = cp_now_ms();
        if (cp_time_reached(now, deadline)) return 0;
        int rem = (int)(deadline - now);
        oc_chpollfd_t pfd;
        pfd.fd = fd;
        pfd.events = OC_CHPOLLOUT;
        pfd.revents = 0;
        int r = poll(&pfd, 1, rem);
        if (r < 0) {
            if (OC_CHERRNO == OC_CHEINTR) continue;
            return 0;
        }
        if (r == 0) return 0;
        if (pfd.revents & (OC_CHPOLLERR | OC_CHPOLLHUP | OC_CHPOLLNVAL)) return 0;
        if (pfd.revents & OC_CHPOLLOUT) return 1;
    }
}

static void chdbus_inspect_msg(DBusMessage *in) {
    int mtype = dbus_message_get_type(in);
    if (mtype == OC_CHDBUS_MSG_ERROR) {
        __atomic_add_fetch(&g_diag_vbs_derr, 1u, __ATOMIC_RELAXED);
    } else if (mtype == OC_CHDBUS_MSG_METHOD_RETURN) {
        oc_chdbus_iter_t it;
        if (dbus_message_iter_init(in, &it)) {
            int arg_t = dbus_message_iter_get_arg_type(&it);
            int have_rc = 0;
            uint8_t rc = 0u;
            if (arg_t == OC_CHDBUS_TYPE_BYTE) {
                dbus_message_iter_get_basic(&it, &rc);
                have_rc = 1;
            } else if (arg_t == OC_CHDBUS_TYPE_UINT32) {
                uint32_t rc32 = 0u;
                dbus_message_iter_get_basic(&it, &rc32);
                rc = (rc32 <= 255u) ? (uint8_t)rc32 : 255u;
                have_rc = 1;
            } else if (arg_t == OC_CHDBUS_TYPE_INT32) {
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

static int chdbus_flush_bounded(DBusConnection *conn, int timeout_ms) {
    if (!conn || !dbus_connection_get_is_connected(conn)) return 0;
    uint32_t deadline = cp_now_ms() + (uint32_t)timeout_ms;
    while (dbus_connection_has_messages_to_send(conn)) {
        if (!dbus_connection_get_is_connected(conn)) return 0;
        uint32_t now = cp_now_ms();
        if (cp_time_reached(now, deadline)) return 0;
        if (!chdbus_wait_writable(conn, (int)(deadline - now))) return 0;
        if (!dbus_connection_read_write(conn, 0)) return 0;
    }
    if (!dbus_connection_read_write(conn, 0)) return 0;
    for (;;) {
        DBusMessage *in = dbus_connection_pop_message(conn);
        if (!in) break;
        chdbus_inspect_msg(in);
        dbus_message_unref(in);
    }
    return dbus_connection_get_is_connected(conn) ? 1 : 0;
}

#ifdef OC_CARPLAY_HUD_HOST_TEST
int oc_test_cp_hud_flush_bounded(DBusConnection *conn, int timeout_ms) {
    return chdbus_flush_bounded(conn, timeout_ms);
}
void oc_test_cp_hud_diag_write(void) {
    cp_diag_write();
}
#endif

#ifndef OC_CARPLAY_HUD_HOST_TEST

static DBusConnection *chdbus_open(void) {
    static const char kAddr[] = "unix:path=/tmp/dbus_service_socket";
    static const char kDbus[] = "org.freedesktop.DBus";
    static const char kPath[] = "/org/freedesktop/DBus";
    static const char kHello[] = "Hello";

    oc_chdbus_error_t err;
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
    if (!msg || !chdbus_wait_writable(c, 1000)) {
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

static int chdbus_send_msg1(DBusConnection *conn, uint32_t maneuver, uint16_t dist_tenths,
                            uint8_t dist_unit, uint8_t sync_bit) {
    static const char kDest[] = "com.jci.vbs.navi";
    static const char kPath[] = "/com/jci/vbs/navi";
    static const char kMethod[] = "SetHUDDisplayMsgReq";

    DBusMessage *msg = dbus_message_new_method_call(kDest, kPath, kDest, kMethod);
    if (!msg) return 0;
    uint16_t spd = 0u;
    uint8_t spd_unit = 0u;
    oc_chdbus_iter_t it, st;
    dbus_message_iter_init_append(msg, &it);
    int ok = 0;
    if (dbus_message_iter_open_container(&it, OC_CHDBUS_TYPE_STRUCT, NULL, &st)) {
        ok = dbus_message_iter_append_basic(&st, OC_CHDBUS_TYPE_UINT32, &maneuver) &&
             dbus_message_iter_append_basic(&st, OC_CHDBUS_TYPE_UINT16, &dist_tenths) &&
             dbus_message_iter_append_basic(&st, OC_CHDBUS_TYPE_BYTE, &dist_unit) &&
             dbus_message_iter_append_basic(&st, OC_CHDBUS_TYPE_UINT16, &spd) &&
             dbus_message_iter_append_basic(&st, OC_CHDBUS_TYPE_BYTE, &spd_unit) &&
             dbus_message_iter_append_basic(&st, OC_CHDBUS_TYPE_BYTE, &sync_bit);
        if (ok) {
            ok = dbus_message_iter_close_container(&it, &st) ? 1 : 0;
        } else {
            dbus_message_iter_abandon_container(&it, &st);
        }
    }
    if (ok) {
        ok = dbus_connection_send(conn, msg, NULL) ? 1 : 0;
        if (ok) ok = chdbus_flush_bounded(conn, 500);
    }
    dbus_message_unref(msg);
    return ok;
}

static int chdbus_send_msg2(DBusConnection *conn, const char *street, uint8_t sync_bit) {
    static const char kDest[] = "com.jci.vbs.navi";
    static const char kPath[] = "/com/jci/vbs/navi";
    static const char kIface[] = "com.jci.vbs.navi.tmc";
    static const char kMethod[] = "SetHUD_Display_Msg2";

    DBusMessage *msg = dbus_message_new_method_call(kDest, kPath, kIface, kMethod);
    if (!msg) return 0;
    const char *s = street ? street : "";
    oc_chdbus_iter_t it, st;
    dbus_message_iter_init_append(msg, &it);
    int ok = 0;
    if (dbus_message_iter_open_container(&it, OC_CHDBUS_TYPE_STRUCT, NULL, &st)) {
        ok = dbus_message_iter_append_basic(&st, OC_CHDBUS_TYPE_STRING, &s) &&
             dbus_message_iter_append_basic(&st, OC_CHDBUS_TYPE_BYTE, &sync_bit);
        if (ok) {
            ok = dbus_message_iter_close_container(&it, &st) ? 1 : 0;
        } else {
            dbus_message_iter_abandon_container(&it, &st);
        }
    }
    if (ok) {
        ok = dbus_connection_send(conn, msg, NULL) ? 1 : 0;
        if (ok) ok = chdbus_flush_bounded(conn, 500);
    }
    dbus_message_unref(msg);
    return ok;
}
#endif

static int cp_stop_requested(int stop_fd) {
    oc_chpollfd_t pfd;
    pfd.fd = stop_fd;
    pfd.events = OC_CHPOLLIN;
    pfd.revents = 0;
    for (;;) {
        int r = poll(&pfd, 1, 0);
        if (r < 0 && OC_CHERRNO == OC_CHEINTR) continue;
        return r > 0 && (pfd.revents & OC_CHPOLL_STOP);
    }
}

static void cp_drain_pipe(int fd) {
    char buf[32];
    for (;;) {
        oc_chssize_t r = read(fd, buf, sizeof(buf));
        if (r > 0) continue;
        if (r < 0 && OC_CHERRNO == OC_CHEINTR) continue;
        break;
    }
}

static int cp_min_timeout(int cur, int cand) {
    if (cand < 0) return cur;
    if (cur < 0 || cand < cur) return cand;
    return cur;
}

static int cp_retry_timeout_ms(int pending, uint32_t target) {
    if (!pending) return -1;
    int32_t rem = (int32_t)(target - cp_now_ms());
    return (rem > 0) ? (int)rem : 1;
}

static void cp_emit_frame(void **conn_io, int *retry_pending_io, uint32_t *retry_at_io,
                          int *has_sent_io, int *last_valid_io, oc_hud_frame_t *last_sent,
                          uint8_t *sync_counter, uint32_t maneuver, uint16_t dist_tenths,
                          uint8_t dist_unit, const char street[OC_HUD_STREET_CAP], int is_clear) {
    if (is_clear && !(*has_sent_io)) return;

    int street_changed = (!(*last_valid_io) || !cp_streq(last_sent->street, street));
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
        }
        return;
    }

    uint32_t now = cp_now_ms();
    if (*retry_pending_io && !cp_time_reached(now, *retry_at_io)) return;

#ifdef OC_CARPLAY_HUD_HOST_TEST
    (void)conn_io;
    int ok1 = mock_cp_hud_send_msg1(maneuver, dist_tenths, dist_unit, 0u, 0u, sync_bit);
    int ok2 = 1;
    if (ok1 && (street_changed || is_clear)) {
        ok2 = mock_cp_hud_send_msg2(street, sync_bit);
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
        cp_strlcpy(last_sent->street, street, sizeof(last_sent->street));
        *has_sent_io = is_clear ? 0 : 1;
        *last_valid_io = is_clear ? 0 : 1;
    } else {
        __atomic_add_fetch(&g_diag_vbs_err, 1u, __ATOMIC_RELAXED);
        if (ok1 && !is_clear) {
            *has_sent_io = 1;
            *last_valid_io = 0;
        } else if (ok1 && is_clear) {
            *last_valid_io = 0;
        }
        *retry_pending_io = 1;
        *retry_at_io = cp_now_ms() + OC_CP_HUD_RECONNECT_MS;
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
        c = chdbus_open();
        if (!c) {
            __atomic_add_fetch(&g_diag_vbs_err, 1u, __ATOMIC_RELAXED);
            *retry_pending_io = 1;
            *retry_at_io = cp_now_ms() + OC_CP_HUD_RECONNECT_MS;
            return;
        }
        *conn_io = c;
    }

    int ok1 = chdbus_send_msg1(c, maneuver, dist_tenths, dist_unit, sync_bit);
    int ok2 = 1;
    if (ok1 && (street_changed || is_clear)) {
        ok2 = chdbus_send_msg2(c, street, sync_bit);
    }
    if (!ok1 || !ok2) {
        __atomic_add_fetch(&g_diag_vbs_err, 1u, __ATOMIC_RELAXED);
        if (ok1 && !is_clear) {
            *has_sent_io = 1;
            *last_valid_io = 0;
        } else if (ok1 && is_clear) {
            *last_valid_io = 0;
        }
        dbus_connection_close(c);
        dbus_connection_unref(c);
        *conn_io = NULL;
        *retry_pending_io = 1;
        *retry_at_io = cp_now_ms() + OC_CP_HUD_RECONNECT_MS;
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
    cp_strlcpy(last_sent->street, street, sizeof(last_sent->street));
    *has_sent_io = is_clear ? 0 : 1;
    *last_valid_io = is_clear ? 0 : 1;
#endif
}

static int call_start_navi(void *proc_h, void *dev_h) {
#ifdef OC_CARPLAY_HUD_HOST_TEST
    return mock_devmgr_start_navi(proc_h, dev_h, OC_CP_NAVI_COMP_ID);
#else
    oc_start_nav_fn fn = __atomic_load_n(&g_real_start_nav, __ATOMIC_ACQUIRE);
    if (!fn) {
        fn = (oc_start_nav_fn)dlsym(RTLD_NEXT, "eDevMgriPodStartNaviRouteGuidenceUpdates");
        if (!fn) return 0;
        __atomic_store_n(&g_real_start_nav, fn, __ATOMIC_RELEASE);
    }
    return fn(proc_h, dev_h, OC_CP_NAVI_COMP_ID);
#endif
}

typedef struct {
    int stop_fd;
    int wake_fd;
} oc_cp_worker_arg_t;

static oc_cp_worker_arg_t g_cp_worker_arg;

#ifdef OC_CARPLAY_HUD_HOST_TEST
static uint32_t g_test_cp_worker_iters;
static uint32_t g_test_cp_worker_done;
static uint32_t g_test_cp_worker_seq;

uint32_t oc_test_cp_hud_worker_iters(void) {
    return __atomic_load_n(&g_test_cp_worker_iters, __ATOMIC_ACQUIRE);
}
uint32_t oc_test_cp_hud_worker_done(void) {
    return __atomic_load_n(&g_test_cp_worker_done, __ATOMIC_ACQUIRE);
}
uint32_t oc_test_cp_hud_worker_seq(void) {
    return __atomic_load_n(&g_test_cp_worker_seq, __ATOMIC_ACQUIRE);
}
uint32_t oc_test_cp_hud_desired_seq(void) {
    cp_ensure_sync();
    pthread_mutex_lock(&g_cp_hud_lock);
    uint32_t s = g_desired_seq;
    pthread_mutex_unlock(&g_cp_hud_lock);
    return s;
}
void oc_test_cp_hud_advance_mono_ms(uint32_t delta_ms) {
    __atomic_add_fetch(&g_test_cp_mono_offset_ms, delta_ms, __ATOMIC_ACQ_REL);
    cp_ensure_sync();
    pthread_mutex_lock(&g_cp_hud_lock);
    cp_wake_locked();
    pthread_mutex_unlock(&g_cp_hud_lock);
}
void oc_test_cp_hud_freeze_mono(int freeze) {
    if (freeze) {
        if (__atomic_load_n(&g_test_cp_mono_frozen, __ATOMIC_ACQUIRE)) return;
        uint32_t now = cp_now_ms();
        uint32_t off = __atomic_load_n(&g_test_cp_mono_offset_ms, __ATOMIC_ACQUIRE);
        __atomic_store_n(&g_test_cp_mono_frozen_ms, now - off, __ATOMIC_RELEASE);
        __atomic_store_n(&g_test_cp_mono_frozen, 1u, __ATOMIC_RELEASE);
    } else {
        __atomic_store_n(&g_test_cp_mono_frozen, 0u, __ATOMIC_RELEASE);
        cp_ensure_sync();
        pthread_mutex_lock(&g_cp_hud_lock);
        cp_wake_locked();
        pthread_mutex_unlock(&g_cp_hud_lock);
    }
}
#endif

static void *cp_hud_worker_main(void *arg) {
    const oc_cp_worker_arg_t *wa = (const oc_cp_worker_arg_t *)arg;
    int stop_fd = wa->stop_fd;
    int wake_fd = wa->wake_fd;

    void *conn = NULL;
    int retry_pending = 0;
    uint32_t retry_at = 0u;
    int has_sent = 0;
    int last_valid = 0;
    uint8_t sync_counter = 0u;
    oc_hud_frame_t last_sent;
    cp_zero(&last_sent, sizeof(last_sent));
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
    uint32_t diag_prev_rg_state = 0u;
    int32_t diag_prev_start_rc = -999;
    uint32_t diag_prev_open_ok = 0u;
    int32_t diag_prev_comp_id = -1;
    uint32_t diag_prev_err_sum = 0u;
    uint32_t diag_prev_tick_sum = 0u;

    while (!cp_stop_requested(stop_fd)) {
#ifdef OC_CARPLAY_HUD_HOST_TEST
        __atomic_add_fetch(&g_test_cp_worker_iters, 1u, __ATOMIC_RELEASE);
#endif
        int timeout_ms = -1;
        int active = 0, have_turn = 0, coal_pending = 0;
        uint32_t maneuver = 0u, seq = 0u, coal_deadline = 0u;
        uint16_t dist_tenths = 0u;
        uint8_t dist_unit = 0u;
        char street[OC_HUD_STREET_CAP];
        street[0] = '\0';

        pthread_mutex_lock(&g_cp_hud_lock);
        active = g_nav_active;
        have_turn = g_have_turn;
        coal_pending = g_mn_coalesce_pending;
        coal_deadline = g_mn_coalesce_deadline;
        maneuver = g_desired_maneuver;
        dist_tenths = g_desired_dist_tenths;
        dist_unit = g_desired_dist_unit;
        cp_strlcpy(street, g_desired_street, sizeof(street));
        seq = g_desired_seq;
        pthread_mutex_unlock(&g_cp_hud_lock);

        int hold_for_maneuver = 0;
        if (active && !have_turn && coal_pending) {
            uint32_t now = cp_now_ms();
            if (!cp_time_reached(now, coal_deadline)) {
                hold_for_maneuver = 1;
                timeout_ms = cp_min_timeout(timeout_ms, cp_retry_timeout_ms(1, coal_deadline));
            } else {
                pthread_mutex_lock(&g_cp_hud_lock);
                if (g_desired_seq == seq) {
                    g_mn_coalesce_pending = 0;
                    g_mn_coalesce_deadline = 0u;
                }
                pthread_mutex_unlock(&g_cp_hud_lock);
            }
        }

        if (!hold_for_maneuver) {
            if (!active || !have_turn) {
                if (has_sent) {
                    char empty[OC_HUD_STREET_CAP];
                    empty[0] = '\0';
                    cp_emit_frame(&conn, &retry_pending, &retry_at, &has_sent, &last_valid,
                                  &last_sent, &sync_counter, OC_HUD_ICON_NONE, 0u,
                                  OC_HUD_UNIT_NONE, empty, 1);
                    if (has_sent && retry_pending) {
                        timeout_ms =
                            cp_min_timeout(timeout_ms, cp_retry_timeout_ms(1, retry_at));
                    }
                }
                if (!has_sent) {
                    retry_pending = 0;
                    seen_seq = seq;
                }
            } else if (seq != seen_seq || !has_sent || !last_valid || retry_pending) {
                cp_emit_frame(&conn, &retry_pending, &retry_at, &has_sent, &last_valid,
                              &last_sent, &sync_counter, maneuver, dist_tenths, dist_unit,
                              street, 0);
                if (!retry_pending) {
                    seen_seq = seq;
                } else {
                    timeout_ms = cp_min_timeout(timeout_ms, cp_retry_timeout_ms(1, retry_at));
                }
            }
        }

        {
            uint32_t cur_rg_state = __atomic_load_n(&g_diag_rg_state, __ATOMIC_RELAXED);
            int32_t cur_start_rc = __atomic_load_n(&g_diag_start_rc, __ATOMIC_RELAXED);
            uint32_t cur_open_ok = __atomic_load_n(&g_diag_open_ok, __ATOMIC_RELAXED);
            int32_t cur_comp_id = __atomic_load_n(&g_diag_comp_id, __ATOMIC_RELAXED);
            uint32_t cur_err_sum =
                __atomic_load_n(&g_diag_open_miss, __ATOMIC_RELAXED) +
                __atomic_load_n(&g_diag_guid_drop, __ATOMIC_RELAXED) +
                __atomic_load_n(&g_diag_man_drop, __ATOMIC_RELAXED) +
                __atomic_load_n(&g_diag_vbs_err, __ATOMIC_RELAXED) +
                __atomic_load_n(&g_diag_vbs_derr, __ATOMIC_RELAXED) +
                __atomic_load_n(&g_diag_vbs_rc_err, __ATOMIC_RELAXED) +
                __atomic_load_n(&g_diag_cache_miss, __ATOMIC_RELAXED) +
                __atomic_load_n(&g_diag_parse_fail, __ATOMIC_RELAXED) +
                __atomic_load_n(&g_diag_detach, __ATOMIC_RELAXED);
            uint32_t cur_tick_sum =
                __atomic_load_n(&g_diag_guid_cnt, __ATOMIC_RELAXED) +
                __atomic_load_n(&g_diag_man_cnt, __ATOMIC_RELAXED) +
                __atomic_load_n(&g_diag_vbs_ok, __ATOMIC_RELAXED);
            int tick_changed = (cur_tick_sum != diag_prev_tick_sum ||
                                last_sent.dist_tenths != diag_prev_dist ||
                                last_sent.dist_unit != diag_prev_unit);
            int immediate = (!diag_written || active != diag_prev_active ||
                             have_turn != diag_prev_have_turn || has_sent != diag_prev_has_sent ||
                             last_sent.maneuver != diag_prev_icon ||
                             !cp_streq(last_sent.street, diag_prev_street) ||
                             cur_rg_state != diag_prev_rg_state ||
                             cur_start_rc != diag_prev_start_rc ||
                             cur_open_ok != diag_prev_open_ok ||
                             cur_comp_id != diag_prev_comp_id ||
                             cur_err_sum != diag_prev_err_sum);
            uint32_t now_d = cp_now_ms();
            if (immediate || diag_dirty || tick_changed) {
                if (immediate ||
                    (int32_t)(now_d - diag_last_ms) >= (int32_t)OC_CP_HUD_DIAG_THROTTLE_MS) {
                    cp_diag_write();
                    diag_written = 1;
                    diag_dirty = 0;
                    diag_last_ms = now_d;
                    diag_prev_active = active;
                    diag_prev_have_turn = have_turn;
                    diag_prev_has_sent = has_sent;
                    diag_prev_icon = last_sent.maneuver;
                    diag_prev_dist = last_sent.dist_tenths;
                    diag_prev_unit = last_sent.dist_unit;
                    cp_strlcpy(diag_prev_street, last_sent.street, sizeof(diag_prev_street));
                    diag_prev_rg_state = cur_rg_state;
                    diag_prev_start_rc = cur_start_rc;
                    diag_prev_open_ok = cur_open_ok;
                    diag_prev_comp_id = cur_comp_id;
                    diag_prev_err_sum = cur_err_sum;
                    diag_prev_tick_sum = cur_tick_sum;
                } else {
                    diag_dirty = 1;
                    int32_t rem = (int32_t)(diag_last_ms + OC_CP_HUD_DIAG_THROTTLE_MS - now_d);
                    timeout_ms = cp_min_timeout(timeout_ms, (rem > 0) ? (int)rem : 1);
                }
            }
        }

#ifdef OC_CARPLAY_HUD_HOST_TEST
        __atomic_add_fetch(&g_test_cp_worker_done, 1u, __ATOMIC_RELEASE);
        __atomic_store_n(&g_test_cp_worker_seq, seq, __ATOMIC_RELEASE);
#endif
        oc_chpollfd_t pfds[2];
        pfds[0].fd = stop_fd;
        pfds[0].events = OC_CHPOLLIN;
        pfds[0].revents = 0;
        pfds[1].fd = wake_fd;
        pfds[1].events = OC_CHPOLLIN;
        pfds[1].revents = 0;
        int pr = poll(pfds, 2, timeout_ms);
        if (pr < 0) {
            if (OC_CHERRNO == OC_CHEINTR) continue;
            break;
        }
        if (pfds[0].revents & OC_CHPOLL_STOP) break;
        if (pfds[1].revents & OC_CHPOLLIN) {
            cp_drain_pipe(wake_fd);
        }
    }

    if (has_sent) {
        char empty[OC_HUD_STREET_CAP];
        empty[0] = '\0';
        retry_pending = 0;
        cp_emit_frame(&conn, &retry_pending, &retry_at, &has_sent, &last_valid,
                      &last_sent, &sync_counter, OC_HUD_ICON_NONE, 0u,
                      OC_HUD_UNIT_NONE, empty, 1);
    }
    cp_diag_write();
#ifndef OC_CARPLAY_HUD_HOST_TEST
    if (conn) {
        dbus_connection_close((DBusConnection *)conn);
        dbus_connection_unref((DBusConnection *)conn);
    }
#endif
    return NULL;
}

static void cp_set_pipe_flags(int fds[2]) {
    for (int i = 0; i < 2; ++i) {
        (void)fcntl(fds[i], OC_CHF_SETFD, OC_CHFD_CLOEXEC);
        int fl = fcntl(fds[i], OC_CHF_GETFL, 0);
        if (fl >= 0) (void)fcntl(fds[i], OC_CHF_SETFL, fl | OC_CHO_NONBLOCK);
    }
}

static void cp_reset_session_fields_locked(void) {
    g_active_dev = NULL;
    g_nav_active = 0;
    g_route_state = OC_IAP2_ROUTE_NO_ROUTE;
    g_have_active_idx = 0;
    g_active_idx = 0u;
    g_have_turn = 0;
    g_mn_coalesce_pending = 0;
    g_mn_coalesce_deadline = 0u;
    g_desired_maneuver = OC_HUD_ICON_NONE;
    g_desired_dist_tenths = 0u;
    g_desired_dist_unit = OC_HUD_UNIT_NONE;
    g_desired_street[0] = '\0';
    g_dest_name[0] = '\0';
    cp_clear_dist_all_locked();
    cp_clear_cache_locked();
    __atomic_store_n(&g_diag_active_idx, -1, __ATOMIC_RELAXED);
    __atomic_store_n(&g_diag_mlcnt, 0u, __ATOMIC_RELAXED);
}

static void cp_stop_worker_locked(void) {
    pthread_mutex_lock(&g_cp_hud_lock);
    g_hud_proc = NULL;
    g_mirroring_registered = 0;
    cp_reset_session_fields_locked();
    pthread_mutex_unlock(&g_cp_hud_lock);

    if (g_cp_thread_alive) {
        int sw = g_cp_stop_pipe[1];
        if (sw >= 0) {
            char b = 1;
            (void)write(sw, &b, 1);
            close(sw);
            g_cp_stop_pipe[1] = -1;
        }
        oc_chthread_t tid = g_cp_thread;
        g_cp_thread_alive = 0;
        (void)pthread_join(tid, NULL);
    }

    pthread_mutex_lock(&g_cp_hud_lock);
    if (g_cp_stop_pipe[0] >= 0) {
        close(g_cp_stop_pipe[0]);
        g_cp_stop_pipe[0] = -1;
    }
    if (g_cp_stop_pipe[1] >= 0) {
        close(g_cp_stop_pipe[1]);
        g_cp_stop_pipe[1] = -1;
    }
    if (g_cp_wake_pipe[0] >= 0) {
        close(g_cp_wake_pipe[0]);
        g_cp_wake_pipe[0] = -1;
    }
    if (g_cp_wake_pipe[1] >= 0) {
        close(g_cp_wake_pipe[1]);
        g_cp_wake_pipe[1] = -1;
    }
    pthread_mutex_unlock(&g_cp_hud_lock);
}

static void cp_start_worker(void *proc_h) {
    pthread_mutex_lock(&g_cp_life_lock);
    cp_stop_worker_locked();

    int sp[2] = {-1, -1};
    int wp[2] = {-1, -1};
    if (pipe(sp) != 0) {
        pthread_mutex_unlock(&g_cp_life_lock);
        cp_diag_write();
        return;
    }
    if (pipe(wp) != 0) {
        close(sp[0]);
        close(sp[1]);
        pthread_mutex_unlock(&g_cp_life_lock);
        cp_diag_write();
        return;
    }
    cp_set_pipe_flags(sp);
    cp_set_pipe_flags(wp);

    pthread_mutex_lock(&g_cp_hud_lock);
    g_cp_stop_pipe[0] = sp[0];
    g_cp_stop_pipe[1] = sp[1];
    g_cp_wake_pipe[0] = wp[0];
    g_cp_wake_pipe[1] = wp[1];
    g_hud_proc = proc_h;
    g_mirroring_registered = 1;
    cp_reset_session_fields_locked();
    g_cp_worker_arg.stop_fd = sp[0];
    g_cp_worker_arg.wake_fd = wp[0];
    pthread_mutex_unlock(&g_cp_hud_lock);

    oc_chattr_t attr;
    int have_attr = (pthread_attr_init(&attr) == 0);
    if (have_attr) (void)pthread_attr_setstacksize(&attr, 131072u);
    int rc = pthread_create(&g_cp_thread, have_attr ? &attr : NULL, cp_hud_worker_main,
                            &g_cp_worker_arg);
    if (have_attr) (void)pthread_attr_destroy(&attr);
    int failed = 0;
    if (rc == 0) {
        g_cp_thread_alive = 1;
    } else {
        failed = 1;
        pthread_mutex_lock(&g_cp_hud_lock);
        close(sp[0]);
        close(sp[1]);
        close(wp[0]);
        close(wp[1]);
        g_cp_stop_pipe[0] = -1;
        g_cp_stop_pipe[1] = -1;
        g_cp_wake_pipe[0] = -1;
        g_cp_wake_pipe[1] = -1;
        g_hud_proc = NULL;
        g_mirroring_registered = 0;
        pthread_mutex_unlock(&g_cp_hud_lock);
    }
    pthread_mutex_unlock(&g_cp_life_lock);
    if (failed) cp_diag_write();
}

__attribute__((visibility("default")))
int eDevMgrRegisterProcess(void **proc_h_out, uint32_t svc_type, const void *svc_cbs,
                           void *user_ctx) {
    cp_ensure_sync();
    oc_reg_proc_fn real_fn = NULL;
#ifdef OC_CARPLAY_HUD_HOST_TEST
    real_fn = mock_devmgr_register_process;
#else
    real_fn = __atomic_load_n(&g_real_reg_proc, __ATOMIC_ACQUIRE);
    if (!real_fn) {
        real_fn = (oc_reg_proc_fn)dlsym(RTLD_NEXT, "eDevMgrRegisterProcess");
        if (!real_fn) return 0;
        __atomic_store_n(&g_real_reg_proc, real_fn, __ATOMIC_RELEASE);
    }
#endif

    if (!cp_hud_enabled() || !(svc_type & OC_DEVMGR_SVC_MIRRORING)) {
        return real_fn(proc_h_out, svc_type, svc_cbs, user_ctx);
    }
    if (!svc_cbs) {
        cp_diag_write();
        return real_fn(proc_h_out, svc_type, svc_cbs, user_ctx);
    }

    const oc_devmgr_svc_cbs_t *in_svc = (const oc_devmgr_svc_cbs_t *)svc_cbs;
    if (!in_svc->mirroring) {
        cp_diag_write();
        return real_fn(proc_h_out, svc_type, svc_cbs, user_ctx);
    }

    oc_devmgr_mirror_svc_cbs_t wrapped_mirror;
    cp_copy(&wrapped_mirror, in_svc->mirroring, sizeof(wrapped_mirror));
    oc_devmgr_svc_cbs_t wrapped_svc;
    cp_copy(&wrapped_svc, in_svc, sizeof(wrapped_svc));
    wrapped_svc.mirroring = &wrapped_mirror;

    pthread_mutex_lock(&g_cp_hud_lock);
    oc_devmgr_disabled_cb_t prev_dis = g_orig_disabled_cb;
    oc_devmgr_notify_cb_t prev_ntf = g_orig_notify_cb;
    g_orig_disabled_cb = wrapped_mirror.disabled_cb;
    g_orig_notify_cb = wrapped_mirror.notify_cb;
    pthread_mutex_unlock(&g_cp_hud_lock);

    wrapped_mirror.disabled_cb = oc_cp_disabled_cap_cb;
    wrapped_mirror.notify_cb = oc_cp_device_notify_cb;

    int rc = real_fn(proc_h_out, svc_type, &wrapped_svc, user_ctx);
    if (rc != OC_DEVMGR_OK) {
        pthread_mutex_lock(&g_cp_hud_lock);
        g_orig_disabled_cb = prev_dis;
        g_orig_notify_cb = prev_ntf;
        pthread_mutex_unlock(&g_cp_hud_lock);
        cp_diag_write();
        return rc;
    }

    if (proc_h_out && *proc_h_out) {
        pthread_mutex_lock(&g_cp_hud_lock);
        g_hud_proc = *proc_h_out;
        pthread_mutex_unlock(&g_cp_hud_lock);
        __atomic_add_fetch(&g_diag_reg_proc, 1u, __ATOMIC_RELAXED);
    }
    return rc;
}

__attribute__((visibility("default")))
int eDevMgrRegisterMirroringCallback(void *proc_h, void *cbs, void *user_ctx) {
    cp_ensure_sync();
    oc_reg_mirror_fn real_fn = NULL;
#ifdef OC_CARPLAY_HUD_HOST_TEST
    real_fn = mock_devmgr_register_mirroring;
#else
    real_fn = __atomic_load_n(&g_real_reg_mirror, __ATOMIC_ACQUIRE);
    if (!real_fn) {
        real_fn = (oc_reg_mirror_fn)dlsym(RTLD_NEXT, "eDevMgrRegisterMirroringCallback");
        if (!real_fn) return 0;
        __atomic_store_n(&g_real_reg_mirror, real_fn, __ATOMIC_RELEASE);
    }
#endif

    if (!cp_hud_enabled()) {
        return real_fn(proc_h, cbs, user_ctx);
    }
    if (!cbs) {
        cp_diag_write();
        return real_fn(proc_h, cbs, user_ctx);
    }

    void *buf[OC_CP_MIRROR_CBS_WORDS];
    cp_copy(buf, cbs, sizeof(buf));
    oc_devmgr_nav_cb_t orig_g = (oc_devmgr_nav_cb_t)buf[8];
    oc_devmgr_nav_cb_t orig_m = (oc_devmgr_nav_cb_t)buf[9];

    pthread_mutex_lock(&g_cp_hud_lock);
    oc_devmgr_nav_cb_t prev_g = g_orig_guidance_cb;
    oc_devmgr_nav_cb_t prev_m = g_orig_maneuver_cb;
    g_orig_guidance_cb = orig_g;
    g_orig_maneuver_cb = orig_m;
    pthread_mutex_unlock(&g_cp_hud_lock);

    buf[8] = (void *)oc_cp_nav_guidance_cb;
    buf[9] = (void *)oc_cp_nav_maneuver_cb;

    int rc = real_fn(proc_h, buf, user_ctx);
    if (rc != OC_DEVMGR_OK) {
        pthread_mutex_lock(&g_cp_hud_lock);
        g_orig_guidance_cb = prev_g;
        g_orig_maneuver_cb = prev_m;
        pthread_mutex_unlock(&g_cp_hud_lock);
        cp_diag_write();
        return rc;
    }

    __atomic_add_fetch(&g_diag_reg_mirror, 1u, __ATOMIC_RELAXED);
    cp_start_worker(proc_h);
    return rc;
}

__attribute__((visibility("default")))
int eDevMgrOpenDevice(void *proc_h, void *dev_h) {
    cp_ensure_sync();
    oc_open_dev_fn real_fn = NULL;
#ifdef OC_CARPLAY_HUD_HOST_TEST
    real_fn = mock_devmgr_open_device;
#else
    real_fn = __atomic_load_n(&g_real_open_dev, __ATOMIC_ACQUIRE);
    if (!real_fn) {
        real_fn = (oc_open_dev_fn)dlsym(RTLD_NEXT, "eDevMgrOpenDevice");
        if (!real_fn) return 0;
        __atomic_store_n(&g_real_open_dev, real_fn, __ATOMIC_RELEASE);
    }
#endif

    int rc = real_fn(proc_h, dev_h);
    if (rc != OC_DEVMGR_OK || !cp_hud_enabled() || !proc_h || !dev_h) return rc;

    int should_start = 0;
    pthread_mutex_lock(&g_cp_hud_lock);
    if (g_hud_proc == proc_h && g_mirroring_registered) {
        cp_clear_state_locked();
        g_active_dev = dev_h;
        should_start = 1;
    }
    pthread_mutex_unlock(&g_cp_hud_lock);

    if (should_start) {
        __atomic_add_fetch(&g_diag_open_ok, 1u, __ATOMIC_RELAXED);
        /* Invoke synchronously right after real_open inside SessionActive::EnableCap
         * (matching stock iPodStartCallStateUpdates for both Wired & Wireless CarPlay)
         * while device->open_clients is guaranteed live in ipoddev_full_auth. */
        int nav_rc = call_start_navi(proc_h, dev_h);
        __atomic_store_n(&g_diag_start_rc, (int32_t)nav_rc, __ATOMIC_RELAXED);
    } else {
        __atomic_add_fetch(&g_diag_open_miss, 1u, __ATOMIC_RELAXED);
        cp_diag_write();
    }
    pthread_mutex_lock(&g_cp_hud_lock);
    cp_wake_locked();
    pthread_mutex_unlock(&g_cp_hud_lock);
    return rc;
}

__attribute__((visibility("default")))
int eDevMgrSessionStatusUpdate(void *proc_h, void *dev_h, const void *status) {
    cp_ensure_sync();
    if (cp_hud_enabled() && proc_h && status) {
        uint32_t ev = ((const oc_cp_session_status_t *)status)->event;
        if (ev == OC_DEVMGR_SESSION_STOPPED) {
            cp_detach_device(proc_h, dev_h, dev_h == NULL);
        }
    }

#ifdef OC_CARPLAY_HUD_HOST_TEST
    return mock_devmgr_session_status(proc_h, dev_h, status);
#else
    oc_sess_status_fn real_fn = __atomic_load_n(&g_real_sess_status, __ATOMIC_ACQUIRE);
    if (!real_fn) {
        real_fn = (oc_sess_status_fn)dlsym(RTLD_NEXT, "eDevMgrSessionStatusUpdate");
        if (!real_fn) return 0;
        __atomic_store_n(&g_real_sess_status, real_fn, __ATOMIC_RELEASE);
    }
    return real_fn(proc_h, dev_h, status);
#endif
}

__attribute__((visibility("default")))
int eDevMgrCloseDevice(void *proc_h, void *dev_h) {
    cp_ensure_sync();
    if (cp_hud_enabled() && proc_h && dev_h) {
        cp_detach_device(proc_h, dev_h, 0);
    }

#ifdef OC_CARPLAY_HUD_HOST_TEST
    return mock_devmgr_close_device(proc_h, dev_h);
#else
    oc_close_dev_fn real_fn = __atomic_load_n(&g_real_close_dev, __ATOMIC_ACQUIRE);
    if (!real_fn) {
        real_fn = (oc_close_dev_fn)dlsym(RTLD_NEXT, "eDevMgrCloseDevice");
        if (!real_fn) return 0;
        __atomic_store_n(&g_real_close_dev, real_fn, __ATOMIC_RELEASE);
    }
    return real_fn(proc_h, dev_h);
#endif
}

__attribute__((visibility("default")))
int eDevMgrDeRegisterProcess(void *proc_h, uint32_t type) {
    cp_ensure_sync();
    int matched = 0;
    if (cp_hud_enabled() && proc_h) {
        pthread_mutex_lock(&g_cp_life_lock);
        pthread_mutex_lock(&g_cp_hud_lock);
        matched = (g_hud_proc == proc_h);
        pthread_mutex_unlock(&g_cp_hud_lock);
        if (matched) {
            cp_stop_worker_locked();
        }
        pthread_mutex_unlock(&g_cp_life_lock);
    }

    int rc = 0;
#ifdef OC_CARPLAY_HUD_HOST_TEST
    rc = mock_devmgr_deregister_process(proc_h, type);
#else
    oc_dereg_proc_fn real_fn = __atomic_load_n(&g_real_dereg_proc, __ATOMIC_ACQUIRE);
    if (!real_fn) {
        real_fn = (oc_dereg_proc_fn)dlsym(RTLD_NEXT, "eDevMgrDeRegisterProcess");
        if (!real_fn) return 0;
        __atomic_store_n(&g_real_dereg_proc, real_fn, __ATOMIC_RELEASE);
    }
    rc = real_fn(proc_h, type);
#endif

    if (matched) {
        pthread_mutex_lock(&g_cp_hud_lock);
        if (!g_hud_proc) {
            g_orig_disabled_cb = NULL;
            g_orig_notify_cb = NULL;
            g_orig_guidance_cb = NULL;
            g_orig_maneuver_cb = NULL;
        }
        pthread_mutex_unlock(&g_cp_hud_lock);
    }
    return rc;
}

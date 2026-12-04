/* SPDX-License-Identifier: AGPL-3.0-or-later */
/*
 * Boot-scoped Wireless Android Auto integration for Mazda v74 jciAAPA.
 *
 * Linked with touch.c into unified aa.so and gated independently by
 * /tmp/open-connect/feature/aa-wireless.on.
 *
 * Architecture:
 *  - Composed /jci/bds/BdsConfiguration.xml (bind-mounted by wireless.sh from
 *    /tmp/open-connect/feature/BdsConfiguration.xml -> composed/<pkg>/)
 *    registers <serialPort id="15"> with Google's AA Wireless RFCOMM UUID
 *    (4de17a00-52cb-11e6-bdf4-0800200c9a66). bds handles SDP + RFCOMM and
 *    exposes connected sessions via com.jci.bds D-Bus signals and /dev/pts/N.
 *  - A single supervisor thread owns a private libdbus-1 connection to
 *    unix:path=/tmp/dbus_service_socket, listens for com.jci.bds connect /
 *    disconnect signals, initiates outbound BDS_SIGIN_CONNECT when a paired
 *    phone connects HFP/A2DP, starts Mazda's wlan0 AP on demand via
 *    com.jci.blm_nms.WIFI_SetMode(100, 2) + com.jci.nms.AP_WIFI_GetCredentials,
 *    pushes AP info to stock aap_service via aap_update_info(), and performs
 *    the AA Wireless RFCOMM protobuf handshake on the raw PTY.
 *  - When the phone connects to aap_service's TCP listener on 192.168.100.1:5277,
 *    libaap_interface.so delivers SessionStatusCb event 0x303. The supervisor
 *    notifies blmjciaapa.so via its saved DevMgrEnabledCapCb with a synthetic
 *    device handle (0xaa02), forces AAP_TRANSPORT_WIFI (2) in aap_start_session,
 *    and marks the handle as known-allowed in eDevMgrGetDeviceSettings.
 *  - Wired USB Android Auto always takes precedence over wireless sessions.
 *
 * ELF constraint for Mazda v74 glibc 2.13:
 *  - No __attribute__((constructor)) / .init_array, no static initialized
 *    pointer tables (DT_RELCOUNT == 0, zero R_ARM_RELATIVE), no __aeabi_*
 *    runtime helpers.
 */
#include "aa-internal.h"

#ifdef OC_AA_WIRELESS_HOST_TEST
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>
#define OC_ERRNO errno
#define OC_AF_UNIX AF_UNIX
#define OC_SOCK_DGRAM SOCK_DGRAM
#define OC_SOCKADDR_CAST(p) ((const struct sockaddr *)(p))
typedef struct sockaddr_un oc_sockaddr_un_t;
#define OC_O_RDONLY O_RDONLY
#define OC_O_RDWR O_RDWR
#define OC_O_NOCTTY O_NOCTTY
#define OC_O_NONBLOCK O_NONBLOCK
#define OC_O_CLOEXEC O_CLOEXEC
#define OC_F_SETFD F_SETFD
#define OC_FD_CLOEXEC FD_CLOEXEC
#define OC_F_GETFL F_GETFL
#define OC_F_SETFL F_SETFL
#define OC_POLLIN POLLIN
#define OC_POLLOUT POLLOUT
#define OC_POLLERR POLLERR
#define OC_POLLHUP POLLHUP
#define OC_POLLNVAL POLLNVAL
#define OC_EINTR EINTR
#define OC_EAGAIN EAGAIN
#define OC_EWOULDBLOCK EWOULDBLOCK
typedef pthread_mutex_t oc_wmutex_t;
typedef pthread_t oc_wthread_t;
typedef struct pollfd oc_wpollfd_t;
typedef ssize_t oc_wssize_t;
#else
#define RTLD_NEXT ((void *)-1)
#define OC_O_RDONLY 0
#define OC_O_RDWR 2
#define OC_O_NOCTTY 0400
#define OC_O_NONBLOCK 04000
#define OC_O_CLOEXEC 02000000
#define OC_F_SETFD 2
#define OC_F_GETFL 3
#define OC_F_SETFL 4
#define OC_FD_CLOEXEC 1
#define OC_POLLIN 0x0001
#define OC_POLLOUT 0x0004
#define OC_POLLERR 0x0008
#define OC_POLLHUP 0x0010
#define OC_POLLNVAL 0x0020
#define OC_EINTR 4
#define OC_EAGAIN 11
#define OC_EWOULDBLOCK 11

/* Linux ARMv7 termios ABI (36-byte kernel struct prefix; 60 bytes covers glibc too). */
#define OC_TCGETS 0x5401UL
#define OC_TCSETS 0x5402UL
#define OC_IGNBRK 0000001u
#define OC_BRKINT 0000002u
#define OC_PARMRK 0000010u
#define OC_ISTRIP 0000040u
#define OC_INLCR  0000100u
#define OC_IGNCR  0000200u
#define OC_ICRNL  0000400u
#define OC_IXON   0002000u
#define OC_IXOFF  0010000u
#define OC_OPOST  0000001u
#define OC_CSIZE  0000060u
#define OC_PARENB 0000400u
#define OC_CS8    0000060u
#define OC_ISIG   0000001u
#define OC_ICANON 0000002u
#define OC_ECHO   0000010u
#define OC_ECHONL 0000100u
#define OC_IEXTEN 0100000u
#define OC_VTIME  5
#define OC_VMIN   6

typedef struct {
    uint32_t c_iflag;
    uint32_t c_oflag;
    uint32_t c_cflag;
    uint32_t c_lflag;
    uint8_t c_line;
    uint8_t c_cc[32];
    uint32_t c_ispeed;
    uint32_t c_ospeed;
} oc_termios_t;

typedef struct {
    long long opaque[16];
} oc_wmutex_t;

typedef unsigned long oc_wthread_t;

typedef struct {
    int fd;
    short events;
    short revents;
} oc_wpollfd_t;

typedef struct {
    long tv_sec;
    long tv_nsec;
} oc_timespec_t;

typedef long oc_wssize_t;

#define OC_AF_UNIX 1
#define OC_SOCK_DGRAM 2
#define OC_SOCKADDR_CAST(p) ((const void *)(p))
typedef struct {
    uint16_t sun_family;
    char sun_path[108];
} oc_sockaddr_un_t;

extern void *dlsym(void *handle, const char *symbol);
extern int *__errno_location(void);
#define OC_ERRNO (*__errno_location())

extern int pthread_mutex_init(oc_wmutex_t *m, const void *attr);
extern int pthread_mutex_lock(oc_wmutex_t *m);
extern int pthread_mutex_unlock(oc_wmutex_t *m);
extern oc_wthread_t pthread_self(void);
extern int pthread_equal(oc_wthread_t a, oc_wthread_t b);
typedef struct {
    long long opaque[16];
} oc_wattr_t;
#define OC_PTHREAD_CREATE_DETACHED 1
extern int pthread_attr_init(oc_wattr_t *attr);
extern int pthread_attr_setdetachstate(oc_wattr_t *attr, int state);
extern int pthread_attr_setstacksize(oc_wattr_t *attr, size_t stacksize);
extern int pthread_attr_destroy(oc_wattr_t *attr);
extern int pthread_create(oc_wthread_t *t, const void *attr, void *(*fn)(void *), void *arg);
extern int pthread_join(oc_wthread_t t, void **retval);

extern int open(const char *path, int flags, ...);
extern int close(int fd);
extern int fcntl(int fd, int cmd, ...);
extern oc_wssize_t read(int fd, void *buf, size_t count);
extern oc_wssize_t write(int fd, const void *buf, size_t count);
extern int pipe(int fds[2]);
extern int poll(oc_wpollfd_t *fds, unsigned long nfds, int timeout);
extern int ioctl(int fd, unsigned long req, ...);
extern int socket(int domain, int type, int protocol);
extern int bind(int fd, const void *addr, uint32_t addrlen);
extern oc_wssize_t sendto(int fd, const void *buf, size_t len, int flags,
                          const void *dest_addr, uint32_t addrlen);
extern oc_wssize_t recv(int fd, void *buf, size_t len, int flags);
extern int unlink(const char *pathname);
extern int clock_gettime(int clk_id, oc_timespec_t *tp);
#define OC_CLOCK_MONOTONIC 1

/* Public libdbus-1.so.3 ABI declarations (opaque stack buffers generously sized). */
typedef struct DBusConnection DBusConnection;
typedef struct DBusMessage DBusMessage;

typedef struct {
    void *p[16];
} oc_dbus_error_t;

typedef struct {
    void *p[16];
    uint32_t u[16];
} oc_dbus_iter_t;

#define OC_DBUS_TYPE_BYTE    ((int)'y')
#define OC_DBUS_TYPE_BOOLEAN ((int)'b')
#define OC_DBUS_TYPE_INT32   ((int)'i')
#define OC_DBUS_TYPE_UINT32  ((int)'u')
#define OC_DBUS_TYPE_STRING  ((int)'s')
#define OC_DBUS_TYPE_ARRAY   ((int)'a')
#define OC_DBUS_TYPE_STRUCT  ((int)'r')

extern void dbus_error_init(oc_dbus_error_t *err);
extern void dbus_error_free(oc_dbus_error_t *err);
extern uint32_t dbus_error_is_set(const oc_dbus_error_t *err);
extern DBusConnection *dbus_connection_open_private(const char *addr, oc_dbus_error_t *err);
extern uint32_t dbus_connection_get_is_connected(DBusConnection *conn);
extern void dbus_connection_close(DBusConnection *conn);
extern void dbus_connection_unref(DBusConnection *conn);
extern uint32_t dbus_connection_send(DBusConnection *conn, DBusMessage *msg, uint32_t *serial);
extern DBusMessage *dbus_connection_send_with_reply_and_block(
    DBusConnection *conn, DBusMessage *msg, int timeout_ms, oc_dbus_error_t *err);
extern uint32_t dbus_connection_has_messages_to_send(DBusConnection *conn);
extern uint32_t dbus_connection_read_write(DBusConnection *conn, int timeout_ms);
extern DBusMessage *dbus_connection_pop_message(DBusConnection *conn);
extern uint32_t dbus_connection_get_unix_fd(DBusConnection *conn, int *fd);
extern DBusMessage *dbus_message_new_method_call(
    const char *dest, const char *path, const char *iface, const char *method);
extern DBusMessage *dbus_message_new_signal(
    const char *path, const char *iface, const char *name);
extern const char *dbus_message_get_sender(DBusMessage *msg);
extern void dbus_message_unref(DBusMessage *msg);
extern uint32_t dbus_message_is_signal(DBusMessage *msg, const char *iface, const char *name);
extern uint32_t dbus_message_is_method_call(DBusMessage *msg, const char *iface, const char *method);
extern uint32_t dbus_message_iter_init(DBusMessage *msg, oc_dbus_iter_t *iter);
extern void dbus_message_iter_init_append(DBusMessage *msg, oc_dbus_iter_t *iter);
extern uint32_t dbus_message_iter_append_basic(oc_dbus_iter_t *iter, int type, const void *val);
extern uint32_t dbus_message_iter_open_container(
    oc_dbus_iter_t *iter, int type, const char *sig, oc_dbus_iter_t *sub);
extern uint32_t dbus_message_iter_close_container(oc_dbus_iter_t *iter, oc_dbus_iter_t *sub);
extern uint32_t dbus_message_iter_append_fixed_array(
    oc_dbus_iter_t *iter, int elem_type, const void *val, int n_elems);
extern int dbus_message_iter_get_arg_type(oc_dbus_iter_t *iter);
extern void dbus_message_iter_get_basic(oc_dbus_iter_t *iter, void *val);
extern void dbus_message_iter_recurse(oc_dbus_iter_t *iter, oc_dbus_iter_t *sub);
extern uint32_t dbus_message_iter_next(oc_dbus_iter_t *iter);
extern void dbus_message_iter_get_fixed_array(oc_dbus_iter_t *iter, void *val, int *n_elems);
#endif /* OC_AA_WIRELESS_HOST_TEST */

#define OC_WPOLL_STOP (OC_POLLIN | OC_POLLHUP | OC_POLLERR | OC_POLLNVAL)

#ifndef OC_AA_WIRELESS_DIAG_PATH
#define OC_AA_WIRELESS_DIAG_PATH "/tmp/open-connect/aa-wireless.diag"
#endif
#ifndef OC_AA_WIRELESS_DIAG_TMP_PATH
#define OC_AA_WIRELESS_DIAG_TMP_PATH "/tmp/open-connect/aa-wireless.diag.tmp"
#endif
#ifndef OC_AA_TRANSPORT_PATH
#define OC_AA_TRANSPORT_PATH "/tmp/open-connect/aa-transport"
#endif
#ifndef OC_AA_TRANSPORT_TMP_PATH
#define OC_AA_TRANSPORT_TMP_PATH "/tmp/open-connect/aa-transport.tmp"
#endif
#ifndef OC_AA_WIRELESS_DIAG_THROTTLE_MS
#define OC_AA_WIRELESS_DIAG_THROTTLE_MS 1000u
#endif

/* Verified stock Mazda v74 constants and ABI layouts. */
#define OC_AA_PORT                 5277u
#define OC_AA_SECURITY_WPA2_PSK    8u
#define OC_AA_AP_TYPE_STATIC       0u
#define OC_AA_TCP_RECV_WIND        262144u

#define OC_AAP_STATUS_DISCONNECTED 0x0300u
#define OC_AAP_STATUS_TCP_CONN     0x0303u
#define OC_AAP_TRANSPORT_WIFI      2u

#define OC_DEVMGR_CAP_AA           8u
#define OC_DEVMGR_OK               1
#define OC_DEVMGR_DEV_TYPE_AA      0x0000b01fu
#define OC_DEVMGR_SETTINGS_KNOWN   0x00008000u
#define OC_DEVMGR_DEV_INFO_SIZE    2184u
#define OC_WIFI_DEV_HANDLE         ((void *)(uintptr_t)0x0000aa02u)

#define OC_BDS_CMD_SET_FILTER      26u
#define OC_BDS_CMD_CONNECT         29u
#define OC_BDS_CMD_DISCONNECT      31u
#define OC_BDS_SIG_SET_FILTER      127u
#define OC_BDS_SIG_CONNECTED       130u
#define OC_BDS_SIG_DISCONNECTED    131u
#define OC_CARPLAY_SIG_LOCK_ADD       1001u
#define OC_CARPLAY_SIG_UNLOCK_ADD     1002u
#define OC_CDRP_REQ_RESET_AA          1003u
#define OC_CARPLAY_SIG_WIRELESS_STATE 1005u
#define OC_AA_CTL_DISCONNECT          1006u
#define OC_AA_CTL_CONNECT             1007u
#define OC_CDRP_SIG_CONNECTED_DEVICE  1008u
#define OC_BDS_SVC_HFP                1u
#define OC_BDS_SVC_A2DP               2u
#define OC_BDS_SVC_AA_WIRELESS        15u
#define OC_BDS_SVCTYPE_SPP            0x4000u
#define OC_BDS_FILTER_SVC_A2DP        16u
#define OC_BDS_STATUS_OK              100u

#define OC_SPP_COOLDOWN_MS             15000u
#define OC_A2DP_REAPPLY_COOLDOWN_MS    500u
#define OC_A2DP_ACK_TTL_MS             3000u
#define OC_A2DP_PREBLOCK_MS            20000u
#define OC_BT_ADD_REAPPLY_COOLDOWN_MS  2000u
#define OC_CARPLAY_YIELD_MS            45000u
#define OC_CARPLAY_ACTIVE_GRACE_MS     5000u
#define OC_WIRED_DETACH_REARM_MS       1500u
#define OC_DBUS_QUEUE_CAP              64u
#define OC_AP_PREWARM_RETRY_MS         1000u
#define OC_AP_PREWARM_WAIT_HANDLE_MS   500u
#define OC_AP_PREWARM_MAX_TRIES        20

enum {
    OC_YIELD_CARPLAY_WIRELESS  = 0,
    OC_YIELD_CARPLAY_USB       = 1,
    OC_YIELD_MANUAL_DISCONNECT = 2
};

/* AA Wireless RFCOMM message IDs. */
enum {
    OC_WAA_MSG_WIFI_START_REQ    = 1,
    OC_WAA_MSG_WIFI_INFO_REQ     = 2,
    OC_WAA_MSG_WIFI_INFO_RESP    = 3,
    OC_WAA_MSG_WIFI_VERSION_REQ  = 4,
    OC_WAA_MSG_WIFI_VERSION_RESP = 5,
    OC_WAA_MSG_WIFI_CONN_STATUS  = 6,
    OC_WAA_MSG_WIFI_START_RESP   = 7
};

/* Ordered wake event states posted from SessionStatusCb to the supervisor thread. */
enum {
    OC_WEV_NONE   = 0u,
    OC_WEV_DISC   = 1u,
    OC_WEV_CONN   = 2u,
    OC_WEV_RECONN = 3u
};

#define OC_MAX_WIRED_HANDLES 4u

/* Verified 700-byte AAP_UpdateInfo struct for aap_update_info(). */
typedef struct oc_aap_update_info {
    uint32_t type;
    char ip_address[128];
    uint32_t port;
    char bssid[128];
    char ssid[128];
    char passphrase[256];
    uint32_t security_mode;
    uint32_t num_channels;
    uint32_t channels[10];
    uint32_t tcp_recv_wind;
} oc_aap_update_info_t;

typedef struct oc_ap_creds {
    char ssid[128];
    char passphrase[256];
    char bssid[32];
    uint32_t freq_mhz;
    int ready;
} oc_ap_creds_t;

typedef struct oc_bds_event {
    uint32_t msg_type;
    uint8_t bd_addr[6];
    char bd_addr_str[18];
    uint32_t device_id;
    uint32_t service_id;
    uint32_t service_type;
    uint32_t status;
    char pty_path[24];
    char serial[64];
} oc_bds_event_t;

typedef void (*oc_session_status_cb_t)(void *ctx, const uint32_t *info);
typedef void (*oc_dm_enabled_cb_t)(void *dm_handle, const void *dev_info, void *ctx);
typedef void (*oc_dm_disabled_cb_t)(void *dm_handle, const void *dev_info,
                                    const void *detach_cause, void *ctx);

typedef int (*oc_aap_start_fn)(void *handle, void *start_info);
typedef int (*oc_aap_update_fn)(void *handle, const oc_aap_update_info_t *info);
typedef int (*oc_dm_reg_fn)(void **out_handle, uint32_t cap, void *cb_struct, void *ctx);
typedef int (*oc_dm_get_settings_fn)(void *dm_handle, void *dev_handle, uint32_t *settings);
typedef void *(*oc_jcidbus_sig_create_fn)(const char *path, const char *iface, const char *name);

#ifdef OC_AA_WIRELESS_HOST_TEST
extern int mock_aa_wireless_enabled(void);
extern int mock_aap_start_session(void *handle, void *start_info);
extern int mock_aap_update_info(void *handle, const oc_aap_update_info_t *info);
extern int mock_dm_register_process(void **out_handle, uint32_t cap, void *cb_struct, void *ctx);
extern int mock_dm_get_device_settings(void *dm_handle, void *dev_handle, uint32_t *settings);
extern void *mock_jcidbus_signal_create(const char *path, const char *iface, const char *name);
extern int mock_nms_get_ap_creds(oc_ap_creds_t *out);
extern int mock_nms_start_ap(void);
extern int mock_nms_should_prewarm_ap(void);
extern int mock_bds_send_connect(const uint8_t payload[44]);
extern int mock_bds_send_disconnect(const uint8_t payload[44]);
extern int mock_bds_send_connect_filter(const uint8_t payload[184]);
extern int mock_bca_set_add_lock(void *conn, int lock);
extern int mock_carplay_is_active(void);
extern int mock_open_pty(const char *path);
extern void *mock_dbus_open(int subscribe, int *fd_out);
extern int mock_dbus_add_match(void *conn, const char *rule, int timeout_ms);
extern int mock_dbus_is_connected(void *conn);
extern void mock_dbus_close(void *conn);
extern int mock_dbus_pop_bds_event(void *conn, oc_bds_event_t *out);
extern uint32_t mock_now_ms(void);
#endif

static void *real_aap_start;
static void *real_aap_update;
static void *real_dm_register;
static void *real_dm_get_settings;
static void *real_jcidbus_sig_create;

enum {
    OC_AA_TR_UNKNOWN  = 0u,
    OC_AA_TR_WIRED    = 1u,
    OC_AA_TR_WIRELESS = 2u
};

/*
 * Lock order (strictly acyclic):
 *   g_sup_life_lock -> g_dm_cb_lock -> g_wlock
 *   g_sup_life_lock -> (join) -> g_wdiag_lock
 *   g_sup_life_lock -> g_tr_lock
 * g_wdiag_lock and g_tr_lock are leaf mutexes serializing atomic state-file
 * writes (aa-wireless.diag and aa-transport); NEVER acquired while holding
 * g_dm_cb_lock or g_wlock, and never nested with each other. g_wlock is NEVER
 * held across I/O.
 */
static oc_wmutex_t g_sup_life_lock;
static oc_wmutex_t g_dm_cb_lock;
static oc_wmutex_t g_wdiag_lock;
static oc_wmutex_t g_tr_lock;
static oc_wmutex_t g_wlock;
static int g_wsync_state; /* 0 = uninit, 1 = initing, 2 = ready */
#ifndef OC_AA_WIRELESS_HOST_TEST
static int g_w_enabled;   /* 0 = unchecked, 1 = disabled, 2 = enabled */
#endif

typedef struct {
    uint32_t wifi;
    uint32_t wired;
    uint32_t bt_ready;
    uint32_t add_held;
    uint32_t cp_add_lock;
    uint32_t cp_yield;
    uint32_t cp_usb_yield;
    uint32_t man_disc;
    uint32_t a2dp_blk;
    uint32_t prewarm;
    uint32_t lock_add;
    uint32_t unlock_add;
    uint32_t wdev_1;
    uint32_t wdev_2;
    uint32_t wdev_3;
    uint32_t wdev_4;
    uint32_t cdrp_1;
    uint32_t cdrp_0;
    uint32_t ctl_conn;
    uint32_t ctl_disc;
    uint32_t deauth;
    uint32_t add_match_fail;
} oc_wdiag_snap_t;

static uint32_t g_wdiag_lock_add;
static uint32_t g_wdiag_unlock_add;
static uint32_t g_wdiag_wdev_1;
static uint32_t g_wdiag_wdev_2;
static uint32_t g_wdiag_wdev_3;
static uint32_t g_wdiag_wdev_4;
static uint32_t g_wdiag_cdrp_1;
static uint32_t g_wdiag_cdrp_0;
static uint32_t g_wdiag_ctl_conn;
static uint32_t g_wdiag_ctl_disc;
static uint32_t g_wdiag_deauth;
static uint32_t g_wdiag_add_match_fail;

static uint32_t g_tr_kind;
static uint32_t g_tr_gen;

#ifdef OC_AA_WIRELESS_HOST_TEST
static char g_test_wdiag_path[256];
static char g_test_wdiag_tmp[256];
static uint32_t g_test_wdiag_writes;
static char g_test_tr_path[256];
static char g_test_tr_tmp[256];
static uint32_t g_test_tr_writes;
static char g_test_proc_tcp_path[256];
static char g_test_proc_arp_path[256];
static char g_test_hostapd_sock_path[256];
static char g_test_hostapd_client_path[256];
#endif

static void *g_aap_handle;
static oc_session_status_cb_t g_orig_status_cb;

static void *g_dm_handle;
static void *g_dm_ctx;
static oc_dm_enabled_cb_t g_dm_enabled_cb;
static oc_dm_disabled_cb_t g_dm_disabled_cb;
static void *g_dm_cb_copy[5];
static void *g_dm_tbl_copy[3];

static int g_wired_active;
static int g_wired_seen_clear_manual;
static int g_wired_detached_rearm;
static uint32_t g_pending_wifi_deauth_gen;
static void *g_wired_handles[OC_MAX_WIRED_HANDLES];
static uint32_t g_wired_count;
static int g_tcp_connected;
static int g_wifi_active;
static int g_wifi_pending_start;
static int g_wifi_eligible;
static int g_wifi_bt_ready;
static uint32_t g_wifi_gen;
static uint32_t g_wifi_session_id;
static int g_bt_add_held;
static int g_bt_add_unlock_pending;
static uint32_t g_pending_ev;
static char g_last_bt_mac[18];

typedef struct {
    int stop_fd;
    int wake_fd;
} oc_sup_args_t;

static int g_sup_alive;
static oc_wthread_t g_sup_thread;
static oc_sup_args_t g_sup_args;
static int g_wstop_pipe[2] = {-1, -1};
static int g_wake_pipe[2] = {-1, -1};

/* Guarded exclusively by g_dm_cb_lock. */
static uint8_t g_wifi_dev_info[OC_DEVMGR_DEV_INFO_SIZE];
static uint8_t g_wired_deliver_info[OC_DEVMGR_DEV_INFO_SIZE];

/* Wired USB attachments deferred while AA's jciBCA ADD lock is still held.
 * Guarded by g_wlock; delivered strictly under g_dm_cb_lock after unlock,
 * or canceled under g_dm_cb_lock by oc_dm_disabled_wrap if unplugged first. */
#define OC_MAX_WIRED_PENDING 4u
typedef struct {
    void *handle;
    void *dm_handle;
    void *ctx;
    uint8_t dev_info[OC_DEVMGR_DEV_INFO_SIZE];
} oc_wired_pending_t;
static oc_wired_pending_t g_wired_pending[OC_MAX_WIRED_PENDING];
static uint32_t g_wired_pending_count;

/* Pending D-Bus event ring buffer owned exclusively by the single supervisor thread. */
_Static_assert(OC_DBUS_QUEUE_CAP > 0u &&
                   (OC_DBUS_QUEUE_CAP & (OC_DBUS_QUEUE_CAP - 1u)) == 0u,
               "OC_DBUS_QUEUE_CAP must be a power of 2");
static oc_bds_event_t g_dbus_q[OC_DBUS_QUEUE_CAP];

static void ensure_wsync(void) {
    if (__atomic_load_n(&g_wsync_state, __ATOMIC_ACQUIRE) == 2) return;
    int expected = 0;
    if (__atomic_compare_exchange_n(&g_wsync_state, &expected, 1, 0,
                                    __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
        pthread_mutex_init(&g_sup_life_lock, NULL);
        pthread_mutex_init(&g_dm_cb_lock, NULL);
        pthread_mutex_init(&g_wdiag_lock, NULL);
        pthread_mutex_init(&g_tr_lock, NULL);
        pthread_mutex_init(&g_wlock, NULL);
        __atomic_store_n(&g_wsync_state, 2, __ATOMIC_RELEASE);
        return;
    }
    while (__atomic_load_n(&g_wsync_state, __ATOMIC_ACQUIRE) != 2) {
        __asm__ volatile("" ::: "memory");
    }
}

static uint32_t wdiag_now_ms(void) {
#ifdef OC_AA_WIRELESS_HOST_TEST
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) return 0u;
    return (uint32_t)((uint64_t)ts.tv_sec * 1000u + (uint64_t)ts.tv_nsec / 1000000u);
#else
    oc_timespec_t ts;
    if (clock_gettime(OC_CLOCK_MONOTONIC, &ts) != 0) return 0u;
    uint32_t ns = (ts.tv_nsec >= 0 && ts.tv_nsec < 1000000000L) ? (uint32_t)ts.tv_nsec : 0u;
    uint32_t ms = (uint32_t)(((uint64_t)ns * 1125899907ULL) >> 50);
    return (uint32_t)ts.tv_sec * 1000u + ms;
#endif
}

static size_t format_wireless_diag(char buf[512], const oc_wdiag_snap_t *s, uint32_t ts_ms) {
    size_t pos = 0u;
    pos = oc_aa_diag_kv(buf, 512u, pos, "wifi", s->wifi);
    pos = oc_aa_diag_kv(buf, 512u, pos, "wired", s->wired);
    pos = oc_aa_diag_kv(buf, 512u, pos, "bt_ready", s->bt_ready);
    pos = oc_aa_diag_kv(buf, 512u, pos, "add_held", s->add_held);
    pos = oc_aa_diag_kv(buf, 512u, pos, "cp_add_lock", s->cp_add_lock);
    pos = oc_aa_diag_kv(buf, 512u, pos, "cp_yield", s->cp_yield);
    pos = oc_aa_diag_kv(buf, 512u, pos, "cp_usb_yield", s->cp_usb_yield);
    pos = oc_aa_diag_kv(buf, 512u, pos, "man_disc", s->man_disc);
    pos = oc_aa_diag_kv(buf, 512u, pos, "a2dp_blk", s->a2dp_blk);
    pos = oc_aa_diag_kv(buf, 512u, pos, "prewarm", s->prewarm);
    pos = oc_aa_diag_kv(buf, 512u, pos, "lock_add", s->lock_add);
    pos = oc_aa_diag_kv(buf, 512u, pos, "unlock_add", s->unlock_add);
    pos = oc_aa_diag_kv(buf, 512u, pos, "wdev_1", s->wdev_1);
    pos = oc_aa_diag_kv(buf, 512u, pos, "wdev_2", s->wdev_2);
    pos = oc_aa_diag_kv(buf, 512u, pos, "wdev_3", s->wdev_3);
    pos = oc_aa_diag_kv(buf, 512u, pos, "wdev_4", s->wdev_4);
    pos = oc_aa_diag_kv(buf, 512u, pos, "cdrp_1", s->cdrp_1);
    pos = oc_aa_diag_kv(buf, 512u, pos, "cdrp_0", s->cdrp_0);
    pos = oc_aa_diag_kv(buf, 512u, pos, "ctl_conn", s->ctl_conn);
    pos = oc_aa_diag_kv(buf, 512u, pos, "ctl_disc", s->ctl_disc);
    pos = oc_aa_diag_kv(buf, 512u, pos, "deauth", s->deauth);
    pos = oc_aa_diag_kv(buf, 512u, pos, "add_match_fail", s->add_match_fail);
    pos = oc_aa_diag_kv(buf, 512u, pos, "ts_ms", ts_ms);
    pos = oc_aa_diag_str(buf, 512u, pos, "\n");
    return pos;
}

__attribute__((noinline))
static void wireless_diag_write_snap(const oc_wdiag_snap_t *s, uint32_t ts_ms) {
    ensure_wsync();
    pthread_mutex_lock(&g_wdiag_lock);
    char buf[512];
    size_t pos = format_wireless_diag(buf, s, ts_ms);
#ifdef OC_AA_WIRELESS_HOST_TEST
    if (g_test_wdiag_path[0] && g_test_wdiag_tmp[0]) {
        if (oc_aa_write_atomic_file(g_test_wdiag_tmp, g_test_wdiag_path, buf, pos)) {
            __atomic_add_fetch(&g_test_wdiag_writes, 1u, __ATOMIC_RELEASE);
        }
    }
#else
    static const char kDiag[] = OC_AA_WIRELESS_DIAG_PATH;
    static const char kDiagTmp[] = OC_AA_WIRELESS_DIAG_TMP_PATH;
    (void)oc_aa_write_atomic_file(kDiagTmp, kDiag, buf, pos);
#endif
    pthread_mutex_unlock(&g_wdiag_lock);
}

static const char *aa_transport_name(uint32_t kind) {
    if (kind == OC_AA_TR_WIRED) return "wired";
    if (kind == OC_AA_TR_WIRELESS) return "wireless";
    return "unknown";
}

static size_t format_aa_transport(char buf[96], uint32_t active, uint32_t kind, uint32_t gen) {
    size_t pos = 0u;
    pos = oc_aa_diag_kv(buf, 96u, pos, "active", active ? 1u : 0u);
    pos = oc_aa_diag_str(buf, 96u, pos, " transport=");
    pos = oc_aa_diag_str(buf, 96u, pos, aa_transport_name(kind));
    pos = oc_aa_diag_kv(buf, 96u, pos, "gen", gen);
    pos = oc_aa_diag_str(buf, 96u, pos, "\n");
    return pos;
}

__attribute__((noinline))
static void aa_transport_write_locked(uint32_t active) {
    char buf[96];
    size_t pos = format_aa_transport(buf, active, g_tr_kind, g_tr_gen);
#ifdef OC_AA_WIRELESS_HOST_TEST
    if (g_test_tr_path[0] && g_test_tr_tmp[0]) {
        if (oc_aa_write_atomic_file(g_test_tr_tmp, g_test_tr_path, buf, pos)) {
            __atomic_add_fetch(&g_test_tr_writes, 1u, __ATOMIC_RELEASE);
        }
    }
#else
    static const char kTrPath[] = OC_AA_TRANSPORT_PATH;
    static const char kTrTmp[] = OC_AA_TRANSPORT_TMP_PATH;
    (void)oc_aa_write_atomic_file(kTrTmp, kTrPath, buf, pos);
#endif
}

static void aa_transport_set_active(uint32_t kind) {
    ensure_wsync();
    pthread_mutex_lock(&g_tr_lock);
    g_tr_kind = kind;
    if (++g_tr_gen == 0u) g_tr_gen = 1u;
    aa_transport_write_locked(1u);
    pthread_mutex_unlock(&g_tr_lock);
}

static void aa_transport_mark_inactive(void) {
    ensure_wsync();
    pthread_mutex_lock(&g_tr_lock);
    aa_transport_write_locked(0u);
    pthread_mutex_unlock(&g_tr_lock);
}

static void aa_transport_reset(void) {
    ensure_wsync();
    pthread_mutex_lock(&g_tr_lock);
    g_tr_kind = OC_AA_TR_UNKNOWN;
    g_tr_gen = 0u;
    aa_transport_write_locked(0u);
    pthread_mutex_unlock(&g_tr_lock);
}

#ifdef OC_AA_WIRELESS_HOST_TEST
void oc_test_wireless_set_transport_paths(const char *path, const char *tmp_path) {
    ensure_wsync();
    pthread_mutex_lock(&g_tr_lock);
    oc_aa_strlcpy(g_test_tr_path, path ? path : "", sizeof(g_test_tr_path));
    oc_aa_strlcpy(g_test_tr_tmp, tmp_path ? tmp_path : "", sizeof(g_test_tr_tmp));
    g_tr_kind = OC_AA_TR_UNKNOWN;
    g_tr_gen = 0u;
    __atomic_store_n(&g_test_tr_writes, 0u, __ATOMIC_RELEASE);
    pthread_mutex_unlock(&g_tr_lock);
}

uint32_t oc_test_wireless_transport_writes(void) {
    ensure_wsync();
    pthread_mutex_lock(&g_tr_lock);
    uint32_t n = __atomic_load_n(&g_test_tr_writes, __ATOMIC_ACQUIRE);
    pthread_mutex_unlock(&g_tr_lock);
    return n;
}

void oc_test_wireless_set_diag_paths(const char *path, const char *tmp_path) {
    ensure_wsync();
    pthread_mutex_lock(&g_wdiag_lock);
    oc_aa_strlcpy(g_test_wdiag_path, path ? path : "", sizeof(g_test_wdiag_path));
    oc_aa_strlcpy(g_test_wdiag_tmp, tmp_path ? tmp_path : "", sizeof(g_test_wdiag_tmp));
    __atomic_store_n(&g_test_wdiag_writes, 0u, __ATOMIC_RELEASE);
    pthread_mutex_unlock(&g_wdiag_lock);
}

uint32_t oc_test_wireless_diag_writes(void) {
    ensure_wsync();
    pthread_mutex_lock(&g_wdiag_lock);
    uint32_t n = __atomic_load_n(&g_test_wdiag_writes, __ATOMIC_ACQUIRE);
    pthread_mutex_unlock(&g_wdiag_lock);
    return n;
}

void oc_test_wireless_reset_diag(void) {
    ensure_wsync();
    pthread_mutex_lock(&g_wdiag_lock);
    __atomic_store_n(&g_wdiag_lock_add, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_wdiag_unlock_add, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_wdiag_wdev_1, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_wdiag_wdev_2, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_wdiag_wdev_3, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_wdiag_wdev_4, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_wdiag_cdrp_1, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_wdiag_cdrp_0, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_wdiag_ctl_conn, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_wdiag_ctl_disc, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_wdiag_deauth, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_wdiag_add_match_fail, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_test_wdiag_writes, 0u, __ATOMIC_RELEASE);
    pthread_mutex_unlock(&g_wdiag_lock);
}

void oc_test_wireless_set_deauth_paths(const char *tcp_path, const char *arp_path,
                                       const char *hostapd_sock, const char *client_sock) {
    ensure_wsync();
    pthread_mutex_lock(&g_wdiag_lock);
    oc_aa_strlcpy(g_test_proc_tcp_path, tcp_path ? tcp_path : "", sizeof(g_test_proc_tcp_path));
    oc_aa_strlcpy(g_test_proc_arp_path, arp_path ? arp_path : "", sizeof(g_test_proc_arp_path));
    oc_aa_strlcpy(g_test_hostapd_sock_path, hostapd_sock ? hostapd_sock : "",
                  sizeof(g_test_hostapd_sock_path));
    oc_aa_strlcpy(g_test_hostapd_client_path, client_sock ? client_sock : "",
                  sizeof(g_test_hostapd_client_path));
    pthread_mutex_unlock(&g_wdiag_lock);
}

size_t oc_test_wireless_format_max(char buf[512]) {
    oc_wdiag_snap_t s;
    s.wifi = 1u;
    s.wired = 1u;
    s.bt_ready = 1u;
    s.add_held = 1u;
    s.cp_add_lock = 1u;
    s.cp_yield = 1u;
    s.cp_usb_yield = 1u;
    s.man_disc = 1u;
    s.a2dp_blk = 1u;
    s.prewarm = 2u;
    s.lock_add = 0xffffffffu;
    s.unlock_add = 0xffffffffu;
    s.wdev_1 = 0xffffffffu;
    s.wdev_2 = 0xffffffffu;
    s.wdev_3 = 0xffffffffu;
    s.wdev_4 = 0xffffffffu;
    s.cdrp_1 = 0xffffffffu;
    s.cdrp_0 = 0xffffffffu;
    s.ctl_conn = 0xffffffffu;
    s.ctl_disc = 0xffffffffu;
    s.deauth = 0xffffffffu;
    s.add_match_fail = 0xffffffffu;
    return format_wireless_diag(buf, &s, 0xffffffffu);
}
#endif

static int wireless_enabled(void) {
#ifdef OC_AA_WIRELESS_HOST_TEST
    return mock_aa_wireless_enabled();
#else
    int s = __atomic_load_n(&g_w_enabled, __ATOMIC_ACQUIRE);
    if (s != 0) return s == 2;
    static const char kFlag[] = "/tmp/open-connect/feature/aa-wireless.on";
    int fd = open(kFlag, OC_O_RDONLY | OC_O_CLOEXEC, 0);
    if (fd >= 0) {
        close(fd);
        __atomic_store_n(&g_w_enabled, 2, __ATOMIC_RELEASE);
        return 1;
    }
    __atomic_store_n(&g_w_enabled, 1, __ATOMIC_RELEASE);
    return 0;
#endif
}

#ifndef OC_AA_WIRELESS_HOST_TEST
static void *resolve_wnext(void **slot, const char *name) {
    void *fn = __atomic_load_n(slot, __ATOMIC_ACQUIRE);
    if (!fn) {
        fn = dlsym(RTLD_NEXT, name);
        if (fn) __atomic_store_n(slot, fn, __ATOMIC_RELEASE);
    }
    return fn;
}
#endif

static oc_aap_start_fn get_aap_start(void) {
#ifdef OC_AA_WIRELESS_HOST_TEST
    (void)real_aap_start;
    return mock_aap_start_session;
#else
    return (oc_aap_start_fn)resolve_wnext(&real_aap_start, "aap_start_session");
#endif
}

static oc_aap_update_fn get_aap_update(void) {
#ifdef OC_AA_WIRELESS_HOST_TEST
    (void)real_aap_update;
    return mock_aap_update_info;
#else
    return (oc_aap_update_fn)resolve_wnext(&real_aap_update, "aap_update_info");
#endif
}

static oc_dm_reg_fn get_dm_register(void) {
#ifdef OC_AA_WIRELESS_HOST_TEST
    (void)real_dm_register;
    return mock_dm_register_process;
#else
    return (oc_dm_reg_fn)resolve_wnext(&real_dm_register, "eDevMgrRegisterProcess");
#endif
}

static oc_dm_get_settings_fn get_dm_settings(void) {
#ifdef OC_AA_WIRELESS_HOST_TEST
    (void)real_dm_get_settings;
    return mock_dm_get_device_settings;
#else
    return (oc_dm_get_settings_fn)resolve_wnext(&real_dm_get_settings,
                                                "eDevMgrGetDeviceSettings");
#endif
}

static oc_jcidbus_sig_create_fn get_jcidbus_sig_create(void) {
#ifdef OC_AA_WIRELESS_HOST_TEST
    (void)real_jcidbus_sig_create;
    return mock_jcidbus_signal_create;
#else
    return (oc_jcidbus_sig_create_fn)resolve_wnext(&real_jcidbus_sig_create,
                                                   "JCIDBUS_signal_create");
#endif
}

static uint32_t read_le32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static void write_le32(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)(v & 0xffu);
    p[1] = (uint8_t)((v >> 8) & 0xffu);
    p[2] = (uint8_t)((v >> 16) & 0xffu);
    p[3] = (uint8_t)((v >> 24) & 0xffu);
}

static uint32_t now_ms(void) {
#ifdef OC_AA_WIRELESS_HOST_TEST
    return mock_now_ms();
#else
    oc_timespec_t ts;
    if (clock_gettime(OC_CLOCK_MONOTONIC, &ts) != 0) return 0;
    /* Approximate ts.tv_nsec / 1000000 without libgcc division (exact for 0..999999999). */
    uint32_t ns = (uint32_t)ts.tv_nsec;
    uint32_t ms = (uint32_t)(((uint64_t)ns * 1125899907ULL) >> 50);
    return (uint32_t)ts.tv_sec * 1000u + ms;
#endif
}

static int time_reached(uint32_t now, uint32_t target) {
    return (int32_t)(now - target) >= 0;
}

static void wake_supervisor_locked(void) {
    int wfd = g_wake_pipe[1];
    if (wfd >= 0) {
        char b = 1;
        (void)write(wfd, &b, 1);
    }
}

static void drain_fd(int fd) {
    char buf[32];
    for (;;) {
        oc_wssize_t r = read(fd, buf, sizeof(buf));
        if (r > 0) continue;
        if (r < 0 && OC_ERRNO == OC_EINTR) continue;
        break;
    }
}

static int wstop_requested(int stop_fd) {
    if (stop_fd < 0) return 1;
    oc_wpollfd_t pfd;
    pfd.fd = stop_fd;
    pfd.events = OC_POLLIN;
    pfd.revents = 0;
    for (;;) {
        int r = poll(&pfd, 1, 0);
        if (r < 0 && OC_ERRNO == OC_EINTR) continue;
        return r > 0 && (pfd.revents & OC_WPOLL_STOP);
    }
}

static int wwait_stop_ms(int stop_fd, int ms) {
    if (stop_fd < 0) return 1;
    oc_wpollfd_t pfd;
    pfd.fd = stop_fd;
    pfd.events = OC_POLLIN;
    pfd.revents = 0;
    for (;;) {
        int r = poll(&pfd, 1, ms);
        if (r < 0 && OC_ERRNO == OC_EINTR) continue;
        return r > 0 && (pfd.revents & OC_WPOLL_STOP);
    }
}

/* ---------- Minimal protobuf encoder for AA Wireless RFCOMM frames ---------- */
static size_t pb_put_varint(uint8_t *dst, size_t cap, size_t pos, uint32_t v) {
    do {
        if (pos >= cap) return cap + 1u;
        uint8_t b = (uint8_t)(v & 0x7fu);
        v >>= 7;
        if (v) b |= 0x80u;
        dst[pos++] = b;
    } while (v);
    return pos;
}

static size_t pb_put_uint32(uint8_t *dst, size_t cap, size_t pos, uint32_t field, uint32_t v) {
    pos = pb_put_varint(dst, cap, pos, (field << 3) | 0u);
    return pb_put_varint(dst, cap, pos, v);
}

static size_t pb_put_string(uint8_t *dst, size_t cap, size_t pos, uint32_t field, const char *s) {
    size_t len = oc_aa_strlen(s);
    pos = pb_put_varint(dst, cap, pos, (field << 3) | 2u);
    pos = pb_put_varint(dst, cap, pos, (uint32_t)len);
    if (pos + len > cap) return cap + 1u;
    oc_aa_copy(dst + pos, s, len);
    return pos + len;
}

/* Exposed for host unit tests via static-friendly helper. */
static size_t waa_encode_frame(uint8_t *out, size_t cap, uint16_t msg_id,
                               const uint8_t *payload, size_t plen) {
    if (plen > 512u || plen + 4u > cap) return 0;
    out[0] = (uint8_t)((plen >> 8) & 0xffu);
    out[1] = (uint8_t)(plen & 0xffu);
    out[2] = (uint8_t)((msg_id >> 8) & 0xffu);
    out[3] = (uint8_t)(msg_id & 0xffu);
    if (plen > 0) oc_aa_copy(out + 4, payload, plen);
    return plen + 4u;
}

static size_t waa_build_start_req(uint8_t *out, size_t cap) {
    static const char kIp[] = "192.168.100.1";
    uint8_t pb[64];
    size_t n = 0;
    n = pb_put_string(pb, sizeof(pb), n, 1u, kIp);
    n = pb_put_uint32(pb, sizeof(pb), n, 2u, OC_AA_PORT);
    if (n > sizeof(pb)) return 0;
    return waa_encode_frame(out, cap, OC_WAA_MSG_WIFI_START_REQ, pb, n);
}

static size_t waa_build_version_resp(uint8_t *out, size_t cap) {
    uint8_t pb[32];
    size_t n = 0;
    n = pb_put_uint32(pb, sizeof(pb), n, 1u, 1u); /* major_version = 1 */
    n = pb_put_uint32(pb, sizeof(pb), n, 2u, 1u); /* minor_version = 1 */
    n = pb_put_uint32(pb, sizeof(pb), n, 3u, 0u); /* status = STATUS_SUCCESS */
    if (n > sizeof(pb)) return 0;
    return waa_encode_frame(out, cap, OC_WAA_MSG_WIFI_VERSION_RESP, pb, n);
}

static size_t waa_build_info_resp(uint8_t *out, size_t cap, const oc_ap_creds_t *ap) {
    uint8_t pb[512];
    size_t n = 0;
    n = pb_put_string(pb, sizeof(pb), n, 1u, ap->ssid);
    n = pb_put_string(pb, sizeof(pb), n, 2u, ap->passphrase);
    n = pb_put_string(pb, sizeof(pb), n, 3u, ap->bssid);
    n = pb_put_uint32(pb, sizeof(pb), n, 4u, OC_AA_SECURITY_WPA2_PSK);
    n = pb_put_uint32(pb, sizeof(pb), n, 5u, OC_AA_AP_TYPE_STATIC);
    if (n > sizeof(pb)) return 0;
    return waa_encode_frame(out, cap, OC_WAA_MSG_WIFI_INFO_RESP, pb, n);
}

/* ---------- BDS binary payload codec ---------- */
static int bds_parse_event(uint32_t expected_type, const uint8_t *buf, size_t len,
                           oc_bds_event_t *ev) {
    if (!buf || !ev || len < 0x30u) return 0;
    oc_aa_zero(ev, sizeof(*ev));
    ev->msg_type = read_le32(buf + 0x00);
    if (ev->msg_type != expected_type) return 0;
    oc_aa_copy(ev->bd_addr, buf + 0x08, 6u);
    size_t slen = 0;
    while (slen < 17u && buf[0x0e + slen] != 0) {
        uint8_t c = buf[0x0e + slen];
        if ((c >= '0' && c <= '9') || (c >= 'A' && c <= 'F') ||
            (c >= 'a' && c <= 'f') || c == ':') {
            ev->bd_addr_str[slen++] = (char)c;
        } else {
            break;
        }
    }
    ev->bd_addr_str[slen] = '\0';
    ev->device_id = read_le32(buf + 0x20);
    ev->service_id = read_le32(buf + 0x24);
    ev->service_type = read_le32(buf + 0x28);
    ev->status = read_le32(buf + 0x2c);
    if (len > 0x30u) {
        size_t max_p = len - 0x30u;
        if (max_p > 21u) max_p = 21u;
        size_t plen = 0;
        while (plen < max_p && buf[0x30 + plen] != 0) {
            uint8_t c = buf[0x30 + plen];
            if (c < 0x20u || c >= 0x7fu) break;
            ev->pty_path[plen++] = (char)c;
        }
        ev->pty_path[plen] = '\0';
    }
    return 1;
}

static void bds_build_connect_req(uint8_t out[44], const uint8_t bd_addr[6],
                                  const char *bd_addr_str, uint32_t device_id) {
    oc_aa_zero(out, 44u);
    write_le32(out + 0x00, OC_BDS_CMD_CONNECT);
    write_le32(out + 0x04, 44u);
    oc_aa_copy(out + 0x08, bd_addr, 6u);
    oc_aa_strlcpy((char *)(out + 0x0e), bd_addr_str, 18u);
    write_le32(out + 0x20, device_id);
    write_le32(out + 0x24, OC_BDS_SVC_AA_WIRELESS);
    write_le32(out + 0x28, OC_BDS_SVCTYPE_SPP);
}

/* v74 bds matches BDS_SIGIN_DISCONNECT solely by device_id + service_id (matching jciBCA). */
static void bds_build_disconnect_req(uint8_t out[44], uint32_t device_id,
                                     uint32_t service_id) {
    oc_aa_zero(out, 44u);
    write_le32(out + 0x00, OC_BDS_CMD_DISCONNECT);
    write_le32(out + 0x04, 44u);
    write_le32(out + 0x20, device_id);
    write_le32(out + 0x24, service_id);
}

/*
 * Build 184-byte BDS_SIGIN_DEVICE_SET_CONNECT_FILTER payload.
 * mode = 0 (BLOCKLIST) at 0x08; filterDeviceNumber at 0x0c.
 * Entry 0 at 0x10: bd_addr[6], serviceIdListNumber=1 (0x16),
 * serviceId=2 (A2DP, 0x18), serviceType=16 (AVDTP, 0x1c).
 * BlueGo maps this to AvdtpSigMgrConnectFilterSet(blocklist, peer) while
 * leaving RfConnectFilterSet disabled (HFP/PBAP/MAP/SPP remain open).
 */
static void bds_build_a2dp_filter_req(uint8_t out[184], const uint8_t bd_addr[6], int enable) {
    oc_aa_zero(out, 184u);
    write_le32(out + 0x00, OC_BDS_CMD_SET_FILTER);
    write_le32(out + 0x04, 184u);
    if (enable && bd_addr) {
        out[0x0c] = 1u;
        oc_aa_copy(out + 0x10, bd_addr, 6u);
        out[0x16] = 1u;
        out[0x18] = (uint8_t)OC_BDS_SVC_A2DP;
        write_le32(out + 0x1c, OC_BDS_FILTER_SVC_A2DP);
    }
}

static int valid_pty_path(const char *p) {
    static const char kPref[] = "/dev/pts/";
    size_t i = 0;
    for (; i < 9u; ++i) {
        if (p[i] != kPref[i]) return 0;
    }
    if (p[i] < '0' || p[i] > '9') return 0;
    while (p[i]) {
        if (p[i] < '0' || p[i] > '9') return 0;
        ++i;
        if (i >= 20u) return 0;
    }
    return 1;
}

static uint32_t channel_to_freq_mhz(uint32_t ch) {
    if (ch >= 1u && ch <= 13u) return 2407u + ch * 5u;
    if (ch == 14u) return 2484u;
    if (ch >= 36u && ch <= 165u) return 5000u + ch * 5u;
    return 2437u;
}

static int cdrp_parse_set_device_settings(uint32_t idx, oc_bds_event_t *out) {
    /* Cdrp::ResetAAconnection (blmjcicarplay.so 0x16c4b0) calls
     * CDRP_SetDeviceSettings(index=4) on explicit TerminateAASession, and
     * Cdrp::SetDeviceSettings(true) calls index=1 solely on explicit user
     * CarPlay enable/connect/iAP-reset (index=2 is disable CarPlay). */
    if (!out || (idx != 4u && idx != 1u)) return 0;
    oc_aa_zero(out, sizeof(*out));
    out->msg_type = OC_CDRP_REQ_RESET_AA;
    out->status = idx;
    return 1;
}

static int cdrp_parse_connected_device(uint32_t idx, const char *serial, oc_bds_event_t *out) {
    /* CCdrp::SendSignal_ConnectedDevice (svcjcicdrp.so 0x5c8b8) emits flat
     * (u s u): 0=Disconnect, 1=CARPLAY (DevEnableCapsCb / DevCtlGetDeviceList,
     * 2-4 s before carplayd SessionActiveCP), 2=IAP, 3=AA, 4=MTP. */
    if (!out || !serial || (idx != 1u && idx != 0u)) return 0;
    oc_aa_zero(out, sizeof(*out));
    out->msg_type = OC_CDRP_SIG_CONNECTED_DEVICE;
    out->status = idx;
    if (serial[0]) {
        oc_aa_strlcpy(out->serial, serial, sizeof(out->serial));
    }
    return 1;
}

#ifdef OC_AA_WIRELESS_HOST_TEST
int oc_test_bds_parse_event(uint32_t expected_type, const uint8_t *buf, size_t len,
                            oc_bds_event_t *out) {
    return bds_parse_event(expected_type, buf, len, out);
}
int oc_test_cdrp_parse_set_device_settings(uint32_t idx, oc_bds_event_t *out) {
    return cdrp_parse_set_device_settings(idx, out);
}
int oc_test_cdrp_parse_connected_device(uint32_t idx, const char *serial, oc_bds_event_t *out) {
    return cdrp_parse_connected_device(idx, serial, out);
}
uint32_t oc_test_channel_to_freq_mhz(uint32_t ch) {
    return channel_to_freq_mhz(ch);
}
#endif

/* ---------- Target D-Bus + sysfs helpers ---------- */
#ifndef OC_AA_WIRELESS_HOST_TEST
static int read_wlan0_bssid(char out[32]) {
    static const char kAddr[] = "/sys/class/net/wlan0/address";
    int fd = open(kAddr, OC_O_RDONLY | OC_O_CLOEXEC, 0);
    if (fd < 0) return 0;
    char buf[32];
    oc_wssize_t n;
    do {
        n = read(fd, buf, sizeof(buf) - 1u);
    } while (n < 0 && OC_ERRNO == OC_EINTR);
    close(fd);
    if (n < 17) return 0;
    for (int i = 0; i < 17; ++i) {
        char c = buf[i];
        if (c >= 'a' && c <= 'f') c = (char)(c - ('a' - 'A'));
        if ((i == 2 || i == 5 || i == 8 || i == 11 || i == 14) ? (c != ':')
            : !((c >= '0' && c <= '9') || (c >= 'A' && c <= 'F'))) {
            return 0;
        }
        out[i] = c;
    }
    out[17] = '\0';
    return 1;
}

static int dbus_wait_writable(DBusConnection *conn, int timeout_ms) {
    int fd = -1;
    if (!conn || !dbus_connection_get_is_connected(conn) ||
        !dbus_connection_get_unix_fd(conn, &fd) || fd < 0) {
        return 0;
    }
    uint32_t deadline = now_ms() + (uint32_t)timeout_ms;
    for (;;) {
        uint32_t now = now_ms();
        if (time_reached(now, deadline)) return 0;
        int rem = (int)(deadline - now);
        oc_wpollfd_t pfd = {fd, OC_POLLOUT, 0};
        int pr = poll(&pfd, 1, rem);
        if (pr < 0) {
            if (OC_ERRNO == OC_EINTR) continue;
            return 0;
        }
        if (pr == 0) return 0;
        if (pfd.revents & (OC_POLLERR | OC_POLLHUP | OC_POLLNVAL)) return 0;
        if (pfd.revents & OC_POLLOUT) return 1;
    }
}

static int dbus_flush_bounded(DBusConnection *conn, int timeout_ms) {
    if (!conn || !dbus_connection_get_is_connected(conn)) return 0;
    uint32_t deadline = now_ms() + (uint32_t)timeout_ms;
    while (dbus_connection_has_messages_to_send(conn)) {
        if (!dbus_connection_get_is_connected(conn)) return 0;
        uint32_t now = now_ms();
        if (time_reached(now, deadline)) return 0;
        if (!dbus_wait_writable(conn, (int)(deadline - now))) return 0;
        if (!dbus_connection_read_write(conn, 0)) return 0;
    }
    return dbus_connection_get_is_connected(conn) ? 1 : 0;
}

/*
 * Drain queued outgoing messages and verify socket writability within timeout_ms
 * before calling dbus_connection_send_with_reply_and_block, so libdbus 1.6's
 * initial flush cannot block indefinitely under Unix socket backpressure.
 */
static DBusMessage *dbus_send_reply_bounded(DBusConnection *conn, DBusMessage *msg,
                                            int timeout_ms) {
    if (!dbus_flush_bounded(conn, timeout_ms) || !dbus_wait_writable(conn, timeout_ms)) {
        return NULL;
    }
    oc_dbus_error_t err;
    dbus_error_init(&err);
    DBusMessage *reply = dbus_connection_send_with_reply_and_block(conn, msg, timeout_ms, &err);
    if (!reply || dbus_error_is_set(&err)) {
        dbus_error_free(&err);
        if (reply) dbus_message_unref(reply);
        return NULL;
    }
    dbus_error_free(&err);
    return reply;
}

static int dbus_get_ap_creds(DBusConnection *conn, oc_ap_creds_t *out, int timeout_ms) {
    static const char kDest[] = "com.jci.nms";
    static const char kPath[] = "/com/jci/nms";
    static const char kIface[] = "com.jci.nms";
    static const char kMethod[] = "AP_WIFI_GetCredentials";

    oc_aa_zero(out, sizeof(*out));
    if (!conn) return 0;

    DBusMessage *msg = dbus_message_new_method_call(kDest, kPath, kIface, kMethod);
    if (!msg) return 0;

    DBusMessage *rep = dbus_send_reply_bounded(conn, msg, timeout_ms);
    dbus_message_unref(msg);
    if (!rep) return 0;

    oc_dbus_iter_t it, st;
    int ok = 0;
    if (dbus_message_iter_init(rep, &it) &&
        dbus_message_iter_get_arg_type(&it) == OC_DBUS_TYPE_INT32) {
        int32_t rc = -1;
        dbus_message_iter_get_basic(&it, &rc);
        if (rc == 0 && dbus_message_iter_next(&it) &&
            dbus_message_iter_get_arg_type(&it) == OC_DBUS_TYPE_STRUCT) {
            dbus_message_iter_recurse(&it, &st);
            const char *ssid = NULL;
            const char *pass = NULL;
            int32_t status = 0;
            uint32_t ch = 6u;
            int idx = 0;
            do {
                int t = dbus_message_iter_get_arg_type(&st);
                if (idx == 0 && t == OC_DBUS_TYPE_STRING) {
                    dbus_message_iter_get_basic(&st, &ssid);
                } else if (idx == 1 && t == OC_DBUS_TYPE_STRING) {
                    dbus_message_iter_get_basic(&st, &pass);
                } else if (idx == 6 && t == OC_DBUS_TYPE_INT32) {
                    dbus_message_iter_get_basic(&st, &status);
                } else if (idx == 9 && t == OC_DBUS_TYPE_UINT32) {
                    dbus_message_iter_get_basic(&st, &ch);
                }
                ++idx;
            } while (dbus_message_iter_next(&st));

            if (ssid && ssid[0] && pass && pass[0] && status == 4) {
                oc_aa_strlcpy(out->ssid, ssid, sizeof(out->ssid));
                oc_aa_strlcpy(out->passphrase, pass, sizeof(out->passphrase));
                out->freq_mhz = channel_to_freq_mhz(ch);
                if (read_wlan0_bssid(out->bssid)) {
                    out->ready = 1;
                    ok = 1;
                }
            }
        }
    }
    dbus_message_unref(rep);
    return ok;
}

static int dbus_start_ap_async(DBusConnection *conn) {
    static const char kDest[] = "com.jci.blm_nms";
    static const char kPath[] = "/com/jci/blm_nms";
    static const char kIface[] = "com.jci.blm_nms";
    static const char kMethod[] = "WIFI_SetMode";

    if (!conn) return 0;
    DBusMessage *msg = dbus_message_new_method_call(kDest, kPath, kIface, kMethod);
    if (!msg) return 0;

    oc_dbus_iter_t it;
    dbus_message_iter_init_append(msg, &it);
    int32_t mode = 100;
    int32_t sub = 2;
    int ok = dbus_message_iter_append_basic(&it, OC_DBUS_TYPE_INT32, &mode) &&
             dbus_message_iter_append_basic(&it, OC_DBUS_TYPE_INT32, &sub) &&
             dbus_connection_send(conn, msg, NULL);
    if (ok) ok = dbus_flush_bounded(conn, 500);
    dbus_message_unref(msg);
    return ok ? 1 : 0;
}

static int dbus_bds_send_cmd(DBusConnection *conn, uint32_t cmd,
                             const uint8_t *payload, int len) {
    static const char kDest[] = "com.jci.bds";
    static const char kPath[] = "/com/jci/bds";
    static const char kIface[] = "com.jci.bds";
    static const char kMethod[] = "SendCommand";

    if (!conn || !payload || len <= 0) return 0;
    DBusMessage *msg = dbus_message_new_method_call(kDest, kPath, kIface, kMethod);
    if (!msg) return 0;

    oc_dbus_iter_t it, st, arr;
    dbus_message_iter_init_append(msg, &it);
    int ok = 0;
    if (dbus_message_iter_append_basic(&it, OC_DBUS_TYPE_UINT32, &cmd) &&
        dbus_message_iter_open_container(&it, OC_DBUS_TYPE_STRUCT, NULL, &st)) {
        if (dbus_message_iter_open_container(&st, OC_DBUS_TYPE_ARRAY, "y", &arr)) {
            const uint8_t *p = payload;
            ok = dbus_message_iter_append_fixed_array(&arr, OC_DBUS_TYPE_BYTE, &p, len) ? 1 : 0;
            if (!dbus_message_iter_close_container(&st, &arr)) ok = 0;
        }
        if (!dbus_message_iter_close_container(&it, &st)) ok = 0;
    }
    if (ok) {
        ok = dbus_connection_send(conn, msg, NULL) ? 1 : 0;
        if (ok) ok = dbus_flush_bounded(conn, 500);
    }
    dbus_message_unref(msg);
    return ok;
}

static int dbus_call_hello(DBusConnection *conn, int timeout_ms, char unique_out[64]) {
    static const char kDest[] = "org.freedesktop.DBus";
    static const char kPath[] = "/org/freedesktop/DBus";
    static const char kMethod[] = "Hello";

    unique_out[0] = '\0';
    DBusMessage *msg = dbus_message_new_method_call(kDest, kPath, kDest, kMethod);
    if (!msg) return 0;
    DBusMessage *reply = dbus_send_reply_bounded(conn, msg, timeout_ms);
    dbus_message_unref(msg);
    if (!reply) return 0;
    oc_dbus_iter_t it;
    int ok = 0;
    if (dbus_message_iter_init(reply, &it) &&
        dbus_message_iter_get_arg_type(&it) == OC_DBUS_TYPE_STRING) {
        const char *name = NULL;
        dbus_message_iter_get_basic(&it, &name);
        if (name && name[0]) {
            oc_aa_strlcpy(unique_out, name, 64u);
            ok = 1;
        }
    }
    dbus_message_unref(reply);
    return ok;
}

static int dbus_call_add_match(DBusConnection *conn, const char *rule, int timeout_ms) {
    static const char kDest[] = "org.freedesktop.DBus";
    static const char kPath[] = "/org/freedesktop/DBus";
    static const char kMethod[] = "AddMatch";

    DBusMessage *msg = dbus_message_new_method_call(kDest, kPath, kDest, kMethod);
    if (!msg) return 0;
    oc_dbus_iter_t it;
    dbus_message_iter_init_append(msg, &it);
    if (!dbus_message_iter_append_basic(&it, OC_DBUS_TYPE_STRING, &rule)) {
        dbus_message_unref(msg);
        return 0;
    }
    DBusMessage *reply = dbus_send_reply_bounded(conn, msg, timeout_ms);
    dbus_message_unref(msg);
    if (!reply) return 0;
    dbus_message_unref(reply);
    return 1;
}

static int dbus_call_daemon_sync(DBusConnection *conn, int timeout_ms) {
    static const char kDest[] = "org.freedesktop.DBus";
    static const char kPath[] = "/org/freedesktop/DBus";
    static const char kMethod[] = "GetId";

    DBusMessage *msg = dbus_message_new_method_call(kDest, kPath, kDest, kMethod);
    if (!msg) return 0;
    DBusMessage *reply = dbus_send_reply_bounded(conn, msg, timeout_ms);
    dbus_message_unref(msg);
    if (!reply) return 0;
    dbus_message_unref(reply);
    return 1;
}

/*
 * End-to-end FIFO barrier with com.jci.bca on /tmp/dbus_service_socket (#319):
 * jciBCA reads UnlockAddSignal -> BCA_UnlockAddSignal_cb -> BCA_PostMessage(67)
 * on its single service-bus thread before processing a subsequent Introspect
 * call on the same connection. Waiting for Introspect guarantees msg 67
 * (gs_isADDLock = 0) is already queued ahead of any AAPA_BTPairingRequest
 * emitted on blmjciaapa.so's separate D-Bus connection.
 */
static int dbus_call_bca_sync(DBusConnection *conn, int timeout_ms) {
    static const char kDest[] = "com.jci.bca";
    static const char kPath[] = "/com/jci/bca";
    static const char kIface[] = "org.freedesktop.DBus.Introspectable";
    static const char kMethod[] = "Introspect";

    DBusMessage *msg = dbus_message_new_method_call(kDest, kPath, kIface, kMethod);
    if (!msg) return 0;
    DBusMessage *reply = dbus_send_reply_bounded(conn, msg, timeout_ms);
    dbus_message_unref(msg);
    if (!reply) return 0;
    dbus_message_unref(reply);
    return 1;
}

/*
 * Check whether bus name `name` currently has an owner on dbus-daemon.
 * Returns: 1 = owned (service alive), 0 = no owner (service absent), -1 = error.
 */
static int dbus_name_has_owner(DBusConnection *conn, const char *name, int timeout_ms) {
    static const char kDest[] = "org.freedesktop.DBus";
    static const char kPath[] = "/org/freedesktop/DBus";
    static const char kMethod[] = "NameHasOwner";

    DBusMessage *msg = dbus_message_new_method_call(kDest, kPath, kDest, kMethod);
    if (!msg) return -1;
    oc_dbus_iter_t it;
    dbus_message_iter_init_append(msg, &it);
    if (!dbus_message_iter_append_basic(&it, OC_DBUS_TYPE_STRING, &name)) {
        dbus_message_unref(msg);
        return -1;
    }
    DBusMessage *reply = dbus_send_reply_bounded(conn, msg, timeout_ms);
    dbus_message_unref(msg);
    if (!reply) return -1;
    int res = -1;
    if (dbus_message_iter_init(reply, &it) &&
        dbus_message_iter_get_arg_type(&it) == OC_DBUS_TYPE_BOOLEAN) {
        uint32_t v = 0;
        dbus_message_iter_get_basic(&it, &v);
        res = v ? 1 : 0;
    }
    dbus_message_unref(reply);
    return res;
}

/*
 * Authoritative query to com.jci.carplay.GetConnectDeviceInfo on
 * /tmp/dbus_service_socket (#326). Reply struct is ((su)(ssuusss)bb) where
 * field 2 is isActiveCPSession (true for any active wired or wireless CarPlay
 * session; verified in blmjcicarplay.so CarPlaySMList::GetConnectDeviceInfo
 * 0x13d0e8). Fail-open (0) if com.jci.carplay is unavailable.
 */
static int dbus_carplay_is_active(DBusConnection *conn, int timeout_ms) {
    static const char kDest[] = "com.jci.carplay";
    static const char kPath[] = "/com/jci/carplay";
    static const char kMethod[] = "GetConnectDeviceInfo";

    if (!conn || !dbus_connection_get_is_connected(conn)) return 0;
    DBusMessage *msg = dbus_message_new_method_call(kDest, kPath, kDest, kMethod);
    if (!msg) return 0;
    DBusMessage *rep = dbus_send_reply_bounded(conn, msg, timeout_ms);
    dbus_message_unref(msg);
    if (!rep) return 0;

    int active = 0;
    oc_dbus_iter_t it, st;
    if (dbus_message_iter_init(rep, &it) &&
        dbus_message_iter_get_arg_type(&it) == OC_DBUS_TYPE_STRUCT) {
        dbus_message_iter_recurse(&it, &st);
        if (dbus_message_iter_get_arg_type(&st) == OC_DBUS_TYPE_STRUCT &&
            dbus_message_iter_next(&st) &&
            dbus_message_iter_get_arg_type(&st) == OC_DBUS_TYPE_STRUCT &&
            dbus_message_iter_next(&st) &&
            dbus_message_iter_get_arg_type(&st) == OC_DBUS_TYPE_BOOLEAN) {
            uint32_t v = 0;
            dbus_message_iter_get_basic(&st, &v);
            active = v ? 1 : 0;
        }
    }
    dbus_message_unref(rep);
    return active;
}

/*
 * Pause/resume jciBCA background auto-connect polling (ADD) for other paired
 * devices via its stock /com/jci/carplay LockAddSignal / UnlockAddSignal
 * subscription on /tmp/dbus_service_socket (gs_isADDLock in svcjcibca.so).
 *
 * Returns:
 *   1 : sent and confirmed (lock: bounded flush on live conn; unlock: bounded
 *       flush + FIFO Introspect reply from com.jci.bca proving jciBCA queued
 *       BCA_PostMessage(67) before returning, with daemon GetId fallback if
 *       com.jci.bca is unavailable)
 *  -1 : ambiguous (lock only: queued on socket before bounded flush timed out
 *       or observed disconnect; jciBCA may have applied the lock, so caller
 *       must retain unlock obligation)
 *   0 : not sent / unconfirmed
 */
static int dbus_bca_set_add_lock(DBusConnection *conn, int lock) {
    static const char kPath[] = "/com/jci/carplay";
    static const char kIface[] = "com.jci.carplay";
    static const char kLock[] = "LockAddSignal";
    static const char kUnlock[] = "UnlockAddSignal";

    if (!conn || !dbus_connection_get_is_connected(conn)) return 0;
    DBusMessage *msg = dbus_message_new_signal(kPath, kIface, lock ? kLock : kUnlock);
    if (!msg) return 0;
    int queued = dbus_connection_send(conn, msg, NULL) ? 1 : 0;
    dbus_message_unref(msg);
    if (!queued) return 0;
    if (lock) {
        return dbus_flush_bounded(conn, 500) ? 1 : -1;
    }
    if (dbus_call_bca_sync(conn, 500)) return 1;
    /* Only fall back to daemon GetId when com.jci.bca has no bus owner; if
     * com.jci.bca is live and timed out under load, leave unlock pending so
     * we never report confirmed before jciBCA drains UnlockAddSignal (#319). */
    static const char kBcaName[] = "com.jci.bca";
    if (dbus_name_has_owner(conn, kBcaName, 500) == 0) {
        return dbus_call_daemon_sync(conn, 500) ? 1 : 0;
    }
    return 0;
}

static int subscribe_service_dbus(void *conn);

static DBusConnection *open_service_dbus(int subscribe, int *fd_out, char unique_out[64]) {
    static const char kBusAddr[] = "unix:path=/tmp/dbus_service_socket";

    *fd_out = -1;
    unique_out[0] = '\0';
    oc_dbus_error_t err;
    dbus_error_init(&err);
    DBusConnection *conn = dbus_connection_open_private(kBusAddr, &err);
    if (!conn || dbus_error_is_set(&err)) {
        dbus_error_free(&err);
        if (conn) {
            dbus_connection_close(conn);
            dbus_connection_unref(conn);
        }
        return NULL;
    }
    dbus_error_free(&err);

    int ok = dbus_call_hello(conn, 1000, unique_out);
    if (ok && subscribe) {
        ok = subscribe_service_dbus(conn);
    }
    int fd = -1;
    if (!ok || !dbus_connection_get_is_connected(conn) ||
        !dbus_connection_get_unix_fd(conn, &fd) || fd < 0) {
        unique_out[0] = '\0';
        dbus_connection_close(conn);
        dbus_connection_unref(conn);
        return NULL;
    }
    *fd_out = fd;
    return conn;
}

static int dbus_parse_bds_signal(const char *self_name, DBusMessage *msg, oc_bds_event_t *out) {
    static const char kIface[] = "com.jci.bds";
    static const char kConn[] = "SignalConnected_cb";
    static const char kDisc[] = "SignalDisconnected_cb";
    static const char kFilter[] = "SignalDeviceSetConnectFilter_cb";
    static const char kCpIface[] = "com.jci.carplay";
    static const char kCpLock[] = "LockAddSignal";
    static const char kCpUnlock[] = "UnlockAddSignal";
    static const char kCpWdev[] = "WirelessDeviceStatusSignal";
    static const char kCdrpIface[] = "com.jci.cdrp";
    static const char kCdrpSetDev[] = "SetDeviceSettings";
    static const char kCdrpConnDev[] = "ConnectedDeviceSignal";
    static const char kAaIface[] = "com.jci.aapa";
    static const char kAaCtl[] = "OpenConnectCtl";

    if (dbus_message_is_signal(msg, kAaIface, kAaCtl)) {
        oc_dbus_iter_t it;
        if (!dbus_message_iter_init(msg, &it) ||
            dbus_message_iter_get_arg_type(&it) != OC_DBUS_TYPE_STRING) return 0;
        const char *act = NULL;
        dbus_message_iter_get_basic(&it, &act);
        if (!act) return 0;
        static const char kDiscAct[] = "disconnect";
        static const char kConnAct[] = "connect";
        oc_aa_zero(out, sizeof(*out));
        if (oc_aa_streq(act, kDiscAct)) out->msg_type = OC_AA_CTL_DISCONNECT;
        else if (oc_aa_streq(act, kConnAct)) out->msg_type = OC_AA_CTL_CONNECT;
        else return 0;
        if (dbus_message_iter_next(&it) &&
            dbus_message_iter_get_arg_type(&it) == OC_DBUS_TYPE_UINT32) {
            dbus_message_iter_get_basic(&it, &out->device_id);
        }
        if (dbus_message_iter_next(&it) &&
            dbus_message_iter_get_arg_type(&it) == OC_DBUS_TYPE_STRING) {
            const char *mac = NULL;
            dbus_message_iter_get_basic(&it, &mac);
            if (mac && mac[0]) {
                uint8_t addr[6];
                int ok_mac = 1;
                for (unsigned b = 0; b < 6u; ++b) {
                    char c0 = mac[b * 3u];
                    if (!c0) {
                        ok_mac = 0;
                        break;
                    }
                    char c1 = mac[b * 3u + 1u];
                    int h0 = (c0 >= '0' && c0 <= '9') ? (c0 - '0')
                           : (c0 >= 'A' && c0 <= 'F') ? (c0 - 'A' + 10)
                           : (c0 >= 'a' && c0 <= 'f') ? (c0 - 'a' + 10) : -1;
                    int h1 = (c1 >= '0' && c1 <= '9') ? (c1 - '0')
                           : (c1 >= 'A' && c1 <= 'F') ? (c1 - 'A' + 10)
                           : (c1 >= 'a' && c1 <= 'f') ? (c1 - 'a' + 10) : -1;
                    if (h0 < 0 || h1 < 0 || (b < 5u ? mac[b * 3u + 2u] != ':' : mac[17] != '\0')) {
                        ok_mac = 0;
                        break;
                    }
                    addr[b] = (uint8_t)((h0 << 4) | h1);
                }
                if (ok_mac) {
                    oc_aa_copy(out->bd_addr, addr, 6u);
                    oc_aa_strlcpy(out->bd_addr_str, mac, sizeof(out->bd_addr_str));
                    out->status = 1u;
                }
            }
        }
        return 1;
    }

    if (dbus_message_is_method_call(msg, kCdrpIface, kCdrpSetDev)) {
        oc_dbus_iter_t it;
        if (!dbus_message_iter_init(msg, &it) ||
            dbus_message_iter_get_arg_type(&it) != OC_DBUS_TYPE_UINT32) return 0;
        uint32_t idx = 0;
        dbus_message_iter_get_basic(&it, &idx);
        return cdrp_parse_set_device_settings(idx, out);
    }

    if (dbus_message_is_signal(msg, kCdrpIface, kCdrpConnDev)) {
        oc_dbus_iter_t it;
        if (!dbus_message_iter_init(msg, &it) ||
            dbus_message_iter_get_arg_type(&it) != OC_DBUS_TYPE_UINT32) return 0;
        uint32_t idx = 0;
        dbus_message_iter_get_basic(&it, &idx);
        if (!dbus_message_iter_next(&it) ||
            dbus_message_iter_get_arg_type(&it) != OC_DBUS_TYPE_STRING) return 0;
        const char *ser = NULL;
        dbus_message_iter_get_basic(&it, &ser);
        return cdrp_parse_connected_device(idx, ser, out);
    }

    if (dbus_message_is_signal(msg, kCpIface, kCpLock) ||
        dbus_message_is_signal(msg, kCpIface, kCpUnlock)) {
        const char *sender = dbus_message_get_sender(msg);
        if (!self_name || !self_name[0] || !sender || oc_aa_streq(sender, self_name)) return 0;
        oc_aa_zero(out, sizeof(*out));
        out->msg_type = dbus_message_is_signal(msg, kCpIface, kCpLock)
                            ? OC_CARPLAY_SIG_LOCK_ADD
                            : OC_CARPLAY_SIG_UNLOCK_ADD;
        return 1;
    }

    if (dbus_message_is_signal(msg, kCpIface, kCpWdev)) {
        oc_dbus_iter_t it, st;
        if (!dbus_message_iter_init(msg, &it) ||
            dbus_message_iter_get_arg_type(&it) != OC_DBUS_TYPE_STRUCT) return 0;
        dbus_message_iter_recurse(&it, &st);
        if (dbus_message_iter_get_arg_type(&st) != OC_DBUS_TYPE_STRING) return 0;
        if (!dbus_message_iter_next(&st) ||
            dbus_message_iter_get_arg_type(&st) != OC_DBUS_TYPE_UINT32) return 0;
        uint32_t s = 0;
        dbus_message_iter_get_basic(&st, &s);
        oc_aa_zero(out, sizeof(*out));
        out->msg_type = OC_CARPLAY_SIG_WIRELESS_STATE;
        out->status = s;
        return 1;
    }

    uint32_t want = 0;
    if (dbus_message_is_signal(msg, kIface, kConn)) want = OC_BDS_SIG_CONNECTED;
    else if (dbus_message_is_signal(msg, kIface, kDisc)) want = OC_BDS_SIG_DISCONNECTED;
    else if (dbus_message_is_signal(msg, kIface, kFilter)) want = OC_BDS_SIG_SET_FILTER;
    else return 0;

    oc_dbus_iter_t it, st, arr;
    if (!dbus_message_iter_init(msg, &it) ||
        dbus_message_iter_get_arg_type(&it) != OC_DBUS_TYPE_UINT32) return 0;
    uint32_t sig_type = 0;
    dbus_message_iter_get_basic(&it, &sig_type);
    if (sig_type != want) return 0;
    if (want == OC_BDS_SIG_SET_FILTER) {
        oc_aa_zero(out, sizeof(*out));
        out->msg_type = OC_BDS_SIG_SET_FILTER;
        return 1;
    }
    if (!dbus_message_iter_next(&it) ||
        dbus_message_iter_get_arg_type(&it) != OC_DBUS_TYPE_STRUCT) return 0;
    dbus_message_iter_recurse(&it, &st);
    if (dbus_message_iter_get_arg_type(&st) != OC_DBUS_TYPE_ARRAY) return 0;
    dbus_message_iter_recurse(&st, &arr);
    if (dbus_message_iter_get_arg_type(&arr) != OC_DBUS_TYPE_BYTE) return 0;
    const uint8_t *bytes = NULL;
    int n_bytes = 0;
    dbus_message_iter_get_fixed_array(&arr, &bytes, &n_bytes);
    if (!bytes || n_bytes < 0x30) return 0;
    return bds_parse_event(want, bytes, (size_t)n_bytes, out);
}

static int open_raw_pty(const char *path) {
    int fd = open(path, OC_O_RDWR | OC_O_NOCTTY | OC_O_NONBLOCK | OC_O_CLOEXEC, 0);
    if (fd < 0) return -1;
    oc_termios_t tio;
    oc_aa_zero(&tio, sizeof(tio));
    if (ioctl(fd, OC_TCGETS, &tio) == 0) {
        tio.c_iflag &= ~(OC_IGNBRK | OC_BRKINT | OC_PARMRK | OC_ISTRIP |
                         OC_INLCR | OC_IGNCR | OC_ICRNL | OC_IXON | OC_IXOFF);
        tio.c_oflag &= ~OC_OPOST;
        tio.c_lflag &= ~(OC_ECHO | OC_ECHONL | OC_ICANON | OC_ISIG | OC_IEXTEN);
        tio.c_cflag = (tio.c_cflag & ~(OC_CSIZE | OC_PARENB)) | OC_CS8;
        tio.c_cc[OC_VMIN] = 1;
        tio.c_cc[OC_VTIME] = 0;
        (void)ioctl(fd, OC_TCSETS, &tio);
    }
    return fd;
}
#endif /* !OC_AA_WIRELESS_HOST_TEST */

static int call_add_match_rule(void *conn, const char *rule, int timeout_ms) {
#ifdef OC_AA_WIRELESS_HOST_TEST
    int ok = mock_dbus_add_match(conn, rule, timeout_ms);
#else
    int ok = dbus_call_add_match((DBusConnection *)conn, rule, timeout_ms);
#endif
    if (!ok) {
        __atomic_add_fetch(&g_wdiag_add_match_fail, 1u, __ATOMIC_RELAXED);
    }
    return ok;
}

static int subscribe_service_dbus(void *conn) {
    static const char kMatchBds[] = "type='signal',interface='com.jci.bds'";
    static const char kMatchCarPlay[] = "type='signal',interface='com.jci.carplay'";
    static const char kMatchCdrpReset[] =
        "eavesdrop='true',type='method_call',interface='com.jci.cdrp',member='SetDeviceSettings'";
    static const char kMatchCdrpConn[] =
        "type='signal',interface='com.jci.cdrp',member='ConnectedDeviceSignal'";
    static const char kMatchAaCtl[] =
        "type='signal',interface='com.jci.aapa',member='OpenConnectCtl'";

    int ok = call_add_match_rule(conn, kMatchBds, 1000) &&
             call_add_match_rule(conn, kMatchCarPlay, 1000) &&
             call_add_match_rule(conn, kMatchCdrpConn, 1000) &&
             call_add_match_rule(conn, kMatchAaCtl, 1000);
    if (ok) {
        /* Best-effort eavesdrop on CDRP SetDeviceSettings (index=4 ResetAAconnection
         * and index=1 explicit CarPlay enable/connect) permitted by
         * /etc/dbus-1/service.d/jci_service.conf. */
        (void)call_add_match_rule(conn, kMatchCdrpReset, 1000);
    }
    return ok;
}

#ifdef OC_AA_WIRELESS_HOST_TEST
int oc_test_subscribe_service_dbus(void *conn) {
    return subscribe_service_dbus(conn);
}
#endif

static int write_pty_all(int fd, int stop_fd, const uint8_t *buf, size_t len) {
    size_t off = 0;
    int spins = 0;
    while (off < len) {
        oc_wssize_t w = write(fd, buf + off, len - off);
        if (w < 0) {
            int e = OC_ERRNO;
            if (e == OC_EINTR) continue;
            if (e == OC_EAGAIN || e == OC_EWOULDBLOCK) {
                if (++spins > 50 || wwait_stop_ms(stop_fd, 20)) return 0;
                continue;
            }
            return 0;
        }
        if (w == 0) return 0;
        off += (size_t)w;
        spins = 0;
    }
    return 1;
}

static int ap_creds_equal(const oc_ap_creds_t *a, const oc_ap_creds_t *b) {
    return a->ready && b->ready &&
           a->freq_mhz == b->freq_mhz &&
           oc_aa_streq(a->ssid, b->ssid) &&
           oc_aa_streq(a->passphrase, b->passphrase) &&
           oc_aa_streq(a->bssid, b->bssid);
}

static int push_ap_info_if_needed(oc_ap_creds_t *pushed_ap, const oc_ap_creds_t *ap) {
    if (!ap || !ap->ready) return 0;
    if (ap_creds_equal(pushed_ap, ap)) return 1;

    pthread_mutex_lock(&g_wlock);
    void *aap = g_aap_handle;
    pthread_mutex_unlock(&g_wlock);

    oc_aap_update_fn fn = get_aap_update();
    if (!aap || !fn) return 0;

    static const char kIp[] = "192.168.100.1";
    oc_aap_update_info_t info;
    oc_aa_zero(&info, sizeof(info));
    info.type = 1u;
    oc_aa_strlcpy(info.ip_address, kIp, sizeof(info.ip_address));
    info.port = OC_AA_PORT;
    oc_aa_strlcpy(info.bssid, ap->bssid, sizeof(info.bssid));
    oc_aa_strlcpy(info.ssid, ap->ssid, sizeof(info.ssid));
    oc_aa_strlcpy(info.passphrase, ap->passphrase, sizeof(info.passphrase));
    info.security_mode = OC_AA_SECURITY_WPA2_PSK;
    info.num_channels = 1u;
    info.channels[0] = ap->freq_mhz;
    info.tcp_recv_wind = OC_AA_TCP_RECV_WIND;

    if (fn(aap, &info) != 0) return 0;
    oc_aa_copy(pushed_ap, ap, sizeof(*pushed_ap));
    return 1;
}

static int ensure_ap_and_push_info(void *dbus_conn, int stop_fd,
                                   oc_ap_creds_t *pushed_ap, oc_ap_creds_t *ap_out) {
#ifdef OC_AA_WIRELESS_HOST_TEST
    (void)dbus_conn;
    int have = mock_nms_get_ap_creds(ap_out);
    if (!have) {
        if (!mock_nms_start_ap()) return 0;
        for (int tries = 0; tries < 40 && !wstop_requested(stop_fd); ++tries) {
            if (mock_nms_get_ap_creds(ap_out)) {
                have = 1;
                break;
            }
            if (wwait_stop_ms(stop_fd, 250)) return 0;
        }
    }
#else
    DBusConnection *conn = (DBusConnection *)dbus_conn;
    int have = dbus_get_ap_creds(conn, ap_out, 1500);
    if (!have) {
        if (!dbus_start_ap_async(conn)) return 0;
        for (int tries = 0; tries < 40 && !wstop_requested(stop_fd); ++tries) {
            if (wwait_stop_ms(stop_fd, 250)) return 0;
            if (dbus_get_ap_creds(conn, ap_out, 1500)) {
                have = 1;
                break;
            }
        }
    }
#endif
    if (!have || !ap_out->ready) return 0;
    return push_ap_info_if_needed(pushed_ap, ap_out);
}

static void build_wifi_dev_info(const char *bt_mac) {
    static const char kDevPath[] = "wireless";
    static const char kFallbackSerial[] = "OC_WIRELESS_AA";

    oc_aa_zero(g_wifi_dev_info, sizeof(g_wifi_dev_info));
    write_le32(g_wifi_dev_info + 0x00, OC_DEVMGR_DEV_TYPE_AA);
    void *h = OC_WIFI_DEV_HANDLE;
    oc_aa_copy(g_wifi_dev_info + 0x04, &h, sizeof(h));
    write_le32(g_wifi_dev_info + 0x14, 0x18d1u);
    write_le32(g_wifi_dev_info + 0x18, 0x2d01u);
    oc_aa_strlcpy((char *)(g_wifi_dev_info + 0x1c), kDevPath, 64u);
    const char *ser = (bt_mac && bt_mac[0]) ? bt_mac : kFallbackSerial;
    oc_aa_strlcpy((char *)(g_wifi_dev_info + 0x328), ser, 64u);
}

typedef struct {
    int pty_fd;
    uint8_t rx_buf[1024];
    size_t rx_len;
    oc_ap_creds_t ap;
    oc_ap_creds_t pushed_ap;
    int has_peer;
    uint8_t peer_addr[6];
    char peer_str[18];
    uint32_t peer_dev_id;
    uint32_t peer_profiles; /* bit 0 = HFP, bit 1 = A2DP */
    int has_last_spp;
    uint32_t last_spp_dev_id;
    uint32_t last_spp_until_ms;
    int a2dp_blocked;
    int a2dp_need_reapply;
    int a2dp_cooldown_armed;
    int a2dp_preblock_active;
    uint8_t a2dp_blocked_addr[6];
    uint32_t a2dp_filter_acks;
    uint32_t a2dp_ack_expire_ms;
    uint32_t a2dp_reapply_ms;
    uint32_t a2dp_preblock_until_ms;
    int bt_add_locked;
    int bt_add_maybe_locked;
    int bt_add_need_reapply;
    int bt_add_need_unlock;
    int bt_add_cooldown_armed;
    uint32_t bt_add_reapply_ms;
    int carplay_add_locked;
    int carplay_yield_active;
    uint32_t carplay_yield_until_ms;
    int carplay_usb_yield_active;
    uint32_t carplay_usb_yield_until_ms;
    int manual_disconnect_active;
    char aa_peer_wifi_mac[18];
    uint32_t aa_peer_wifi_gen;
    int carplay_usb_attached;
    char carplay_usb_serial[64];
    char dbus_unique_name[64];
    uint32_t dbus_q_head;
    uint32_t dbus_q_count;
    int connect_tries;
    uint32_t connect_at_ms;
    int ap_prewarm_done;
    int ap_prewarm_started;
    int ap_prewarm_pushed;
    int ap_prewarm_armed;
    int ap_prewarm_tries;
    int ap_prewarm_allow;
    uint32_t ap_prewarm_at_ms;
} oc_sup_state_t;

/* Must be called without holding g_dm_cb_lock or g_wlock (may perform a
 * bounded D-Bus query to com.jci.carplay.GetConnectDeviceInfo). */
static int sup_carplay_live_active(void *dbus_conn) {
#ifdef OC_AA_WIRELESS_HOST_TEST
    (void)dbus_conn;
    return mock_carplay_is_active() ? 1 : 0;
#else
    return dbus_carplay_is_active((DBusConnection *)dbus_conn, 300);
#endif
}

static int sup_any_yield_active(const oc_sup_state_t *st) {
    return st->carplay_yield_active || st->carplay_usb_yield_active ||
           st->manual_disconnect_active;
}

static int sup_carplay_busy(const oc_sup_state_t *st, void *dbus_conn) {
    if (sup_any_yield_active(st)) return 1;
    return sup_carplay_live_active(dbus_conn);
}

/* Re-arm outbound WPP RFCOMM after an aborted CarPlay yield window clears (and
 * NOT after a manual AA disconnect), so a phone whose HFP stayed connected is
 * not left stranded if it stopped passive TCP :5277 retries (L1). */
static void maybe_rearm_after_carplay_yield(oc_sup_state_t *st, uint32_t now) {
    if (sup_any_yield_active(st) || st->carplay_add_locked) return;
    if (!st->has_peer || !(st->peer_profiles & 1u) || !st->peer_str[0]) return;
    if (st->pty_fd >= 0 || st->connect_tries > 0) return;
    pthread_mutex_lock(&g_wlock);
    int busy = g_wired_active || g_wifi_active;
    pthread_mutex_unlock(&g_wlock);
    if (busy) return;
    st->connect_tries = 2;
    st->connect_at_ms = now + 1500u;
}

static void expire_timers(oc_sup_state_t *st, uint32_t now) {
    if (st->has_last_spp && time_reached(now, st->last_spp_until_ms)) {
        st->has_last_spp = 0;
    }
    if (st->a2dp_cooldown_armed && time_reached(now, st->a2dp_reapply_ms)) {
        st->a2dp_cooldown_armed = 0;
    }
    if (st->a2dp_filter_acks > 0u && time_reached(now, st->a2dp_ack_expire_ms)) {
        st->a2dp_filter_acks = 0u;
    }
    if (st->a2dp_preblock_active && time_reached(now, st->a2dp_preblock_until_ms)) {
        st->a2dp_preblock_active = 0;
    }
    if (st->bt_add_cooldown_armed && time_reached(now, st->bt_add_reapply_ms)) {
        st->bt_add_cooldown_armed = 0;
    }
    int manual_was_active = st->manual_disconnect_active;
    int cp_yield_cleared = 0;
    if (st->carplay_yield_active && time_reached(now, st->carplay_yield_until_ms)) {
        st->carplay_yield_active = 0;
        cp_yield_cleared = 1;
    }
    if (st->carplay_usb_yield_active && time_reached(now, st->carplay_usb_yield_until_ms)) {
        st->carplay_usb_yield_active = 0;
        cp_yield_cleared = 1;
    }
    /* Manual Disconnect holds idle until explicit OpenConnectCtl("connect"),
     * physical wired USB AA plug-in, or ACC/boot cycle (never auto-expires). */
    if (cp_yield_cleared && !manual_was_active) {
        maybe_rearm_after_carplay_yield(st, now);
    }
}

static int addr_equal(const uint8_t a[6], const uint8_t b[6]) {
    for (int i = 0; i < 6; ++i) {
        if (a[i] != b[i]) return 0;
    }
    return 1;
}

static int send_bds_a2dp_filter(void *dbus_conn, const uint8_t bd_addr[6], int enable) {
    uint8_t req[184];
    bds_build_a2dp_filter_req(req, bd_addr, enable);
#ifdef OC_AA_WIRELESS_HOST_TEST
    (void)dbus_conn;
    return mock_bds_send_connect_filter(req);
#else
    return dbus_bds_send_cmd((DBusConnection *)dbus_conn, OC_BDS_CMD_SET_FILTER, req, 184);
#endif
}

static void send_bds_a2dp_disconnect(void *dbus_conn, uint32_t device_id) {
    uint8_t req[44];
    bds_build_disconnect_req(req, device_id, OC_BDS_SVC_A2DP);
#ifdef OC_AA_WIRELESS_HOST_TEST
    (void)dbus_conn;
    (void)mock_bds_send_disconnect(req);
#else
    (void)dbus_bds_send_cmd((DBusConnection *)dbus_conn, OC_BDS_CMD_DISCONNECT, req, 44);
#endif
}

static int send_bca_add_lock(void *dbus_conn, int lock) {
#ifdef OC_AA_WIRELESS_HOST_TEST
    int rc = mock_bca_set_add_lock(dbus_conn, lock);
#else
    int rc = dbus_bca_set_add_lock((DBusConnection *)dbus_conn, lock);
#endif
    if (lock && rc != 0) {
        __atomic_add_fetch(&g_wdiag_lock_add, 1u, __ATOMIC_RELAXED);
    } else if (!lock && rc == 1) {
        __atomic_add_fetch(&g_wdiag_unlock_add, 1u, __ATOMIC_RELAXED);
    }
    return rc;
}

static void record_carplay_add_lock(oc_sup_state_t *st) {
    /* Stock CarPlay owns the shared gs_isADDLock; drop AA's lock tracking so
     * AA neither re-locks across a reconnect gap nor unlocks underneath CarPlay. */
    st->carplay_add_locked = 1;
    st->bt_add_locked = 0;
    st->bt_add_maybe_locked = 0;
    st->bt_add_need_reapply = 0;
    st->bt_add_need_unlock = 0;
    st->bt_add_cooldown_armed = 0;
    pthread_mutex_lock(&g_wlock);
    g_bt_add_held = 0;
    g_bt_add_unlock_pending = 0;
    pthread_mutex_unlock(&g_wlock);
}

static int pull_dbus_events(oc_sup_state_t *st, void *conn, int stop_fd, int carplay_only) {
    if (!conn) return 1;
#ifdef OC_AA_WIRELESS_HOST_TEST
    while (st->dbus_q_count < OC_DBUS_QUEUE_CAP) {
        if (!carplay_only && wstop_requested(stop_fd)) {
            carplay_only = 1;
        }
        oc_bds_event_t ev;
        if (!mock_dbus_pop_bds_event(conn, &ev)) break;
        if (!carplay_only || ev.msg_type == OC_CARPLAY_SIG_LOCK_ADD ||
            ev.msg_type == OC_CARPLAY_SIG_UNLOCK_ADD) {
            uint32_t tail = (st->dbus_q_head + st->dbus_q_count) & (OC_DBUS_QUEUE_CAP - 1u);
            oc_aa_copy(&g_dbus_q[tail], &ev, sizeof(ev));
            ++st->dbus_q_count;
        }
    }
    return mock_dbus_is_connected(conn) ? 1 : 0;
#else
    DBusConnection *c = (DBusConnection *)conn;
    int rw_ok = dbus_connection_read_write(c, 0) ? 1 : 0;
    while (st->dbus_q_count < OC_DBUS_QUEUE_CAP) {
        if (!carplay_only && wstop_requested(stop_fd)) {
            carplay_only = 1;
        }
        DBusMessage *msg = dbus_connection_pop_message(c);
        if (!msg) break;
        oc_bds_event_t ev;
        if (dbus_parse_bds_signal(st->dbus_unique_name, msg, &ev)) {
            if (!carplay_only || ev.msg_type == OC_CARPLAY_SIG_LOCK_ADD ||
                ev.msg_type == OC_CARPLAY_SIG_UNLOCK_ADD) {
                uint32_t tail = (st->dbus_q_head + st->dbus_q_count) & (OC_DBUS_QUEUE_CAP - 1u);
                oc_aa_copy(&g_dbus_q[tail], &ev, sizeof(ev));
                ++st->dbus_q_count;
            }
        }
        dbus_message_unref(msg);
    }
    return (rw_ok && dbus_connection_get_is_connected(c)) ? 1 : 0;
#endif
}

/* Non-blocking D-Bus read + lookahead scan across all queued events for a
 * pending stock CarPlay LockAddSignal so AA never unlocks jciBCA underneath
 * CarPlay across batch boundaries or just-in-time arrivals (M5). */
static void scan_pending_carplay_lock(oc_sup_state_t *st, void *dbus_conn, int stop_fd) {
    if (dbus_conn) {
        (void)pull_dbus_events(st, dbus_conn, stop_fd, 0);
    }
    for (uint32_t k = 0u; k < st->dbus_q_count; ++k) {
        uint32_t idx = (st->dbus_q_head + k) & (OC_DBUS_QUEUE_CAP - 1u);
        if (g_dbus_q[idx].msg_type == OC_CARPLAY_SIG_LOCK_ADD) {
            record_carplay_add_lock(st);
            break;
        }
    }
}

static int is_yielding_dbus_event(const oc_bds_event_t *ev) {
    return ev->msg_type == OC_CDRP_REQ_RESET_AA || ev->msg_type == OC_AA_CTL_DISCONNECT ||
           (ev->msg_type == OC_CDRP_SIG_CONNECTED_DEVICE && ev->status == 1u);
}

static int dbus_queue_has_pending_yield(const oc_sup_state_t *st, int wifi_active) {
    for (uint32_t k = 0u; k < st->dbus_q_count; ++k) {
        uint32_t idx = (st->dbus_q_head + k) & (OC_DBUS_QUEUE_CAP - 1u);
        const oc_bds_event_t *qev = &g_dbus_q[idx];
        if (qev->msg_type == OC_CARPLAY_SIG_LOCK_ADD ||
            is_yielding_dbus_event(qev) ||
            (!wifi_active && qev->msg_type == OC_CARPLAY_SIG_WIRELESS_STATE &&
             qev->status == 2u)) {
            return 1;
        }
    }
    return 0;
}

/*
 * Keep BlueGo's inbound AVDTP (A2DP) blocklist and jciBCA's background ADD
 * auto-connect lock aligned with active Wireless AA.
 *  - Blocks only inbound A2DP for the active peer while leaving HFP/PBAP/MAP/SPP
 *    open, preventing Android's PhonePolicy A2DP auto-reconnect from popping up
 *    "Bluetooth Audio Connected" and saturating the shared 2.4 GHz radio.
 *  - Pauses jciBCA's background auto-connect polling of other paired devices so
 *    absent or nearby passenger phones are not paged every ~10 s and cannot
 *    unexpectedly auto-connect A2DP/Wireless iAP during Wireless AA.
 */
static void sync_a2dp_policy(oc_sup_state_t *st, void *dbus_conn, int stop_fd) {
    uint32_t now = now_ms();
    expire_timers(st, now);

    pthread_mutex_lock(&g_wlock);
    int wired = g_wired_active;
    int wifi_only = g_wifi_active && !wired;
    int bt_ready = g_wifi_bt_ready;
    pthread_mutex_unlock(&g_wlock);

    int carplay_busy = sup_any_yield_active(st);
    if (wired || wifi_only || carplay_busy) {
        st->a2dp_preblock_active = 0;
    }
    int want_block = !wired && !carplay_busy && st->has_peer &&
                     (wifi_only || st->a2dp_preblock_active);

    if (want_block) {
        int peer_changed = st->a2dp_blocked && !addr_equal(st->a2dp_blocked_addr, st->peer_addr);
        if (!st->a2dp_blocked || peer_changed) {
            if (send_bds_a2dp_filter(dbus_conn, st->peer_addr, 1)) {
                st->a2dp_blocked = 1;
                st->a2dp_need_reapply = 0;
                oc_aa_copy(st->a2dp_blocked_addr, st->peer_addr, 6u);
                if (st->a2dp_filter_acks < 16u) ++st->a2dp_filter_acks;
                st->a2dp_ack_expire_ms = now + OC_A2DP_ACK_TTL_MS;
                st->a2dp_cooldown_armed = 1;
                st->a2dp_reapply_ms = now + OC_A2DP_REAPPLY_COOLDOWN_MS;
                if (st->peer_profiles & 2u) {
                    send_bds_a2dp_disconnect(dbus_conn, st->peer_dev_id);
                }
            }
        } else if (st->a2dp_need_reapply && !st->a2dp_cooldown_armed) {
            st->a2dp_cooldown_armed = 1;
            st->a2dp_reapply_ms = now + OC_A2DP_REAPPLY_COOLDOWN_MS;
            if (send_bds_a2dp_filter(dbus_conn, st->peer_addr, 1)) {
                st->a2dp_need_reapply = 0;
                oc_aa_copy(st->a2dp_blocked_addr, st->peer_addr, 6u);
                if (st->a2dp_filter_acks < 16u) ++st->a2dp_filter_acks;
                st->a2dp_ack_expire_ms = now + OC_A2DP_ACK_TTL_MS;
            }
        }
    } else if (st->a2dp_blocked) {
        if (send_bds_a2dp_filter(dbus_conn, NULL, 0)) {
            st->a2dp_blocked = 0;
            st->a2dp_need_reapply = 0;
            st->a2dp_cooldown_armed = 0;
            if (st->a2dp_filter_acks < 16u) ++st->a2dp_filter_acks;
            st->a2dp_ack_expire_ms = now + OC_A2DP_ACK_TTL_MS;
        }
    }

    /*
     * Only engage jciBCA's ADD lock after jciAAPA finishes ActivateAapSession()
     * (NotifyBTConnectionComplete). Locking earlier stalls jciBCA's internal
     * incoming-connection timer inside bca_IdleConnectibleState_EventHandler,
     * preventing bca_disconnectProfileForAndroidAuto from sending
     * BTPairingResult(true) and leaving the Mazda Home screen AA icon hidden.
     */
    int want_add_lock = wifi_only && bt_ready && !st->carplay_add_locked && !carplay_busy;
    if (want_add_lock &&
        (!st->bt_add_locked || (st->bt_add_need_reapply && !st->bt_add_cooldown_armed))) {
        pthread_mutex_lock(&g_wlock);
        want_add_lock = g_wifi_active && !g_wired_active && g_wifi_bt_ready;
        if (want_add_lock) g_bt_add_held = 1;
        pthread_mutex_unlock(&g_wlock);
    }

    if (want_add_lock) {
        if (!st->bt_add_locked) {
            int rc = send_bca_add_lock(dbus_conn, 1);
            if (rc == 1) {
                st->bt_add_locked = 1;
                st->bt_add_maybe_locked = 1;
                st->bt_add_need_reapply = 0;
                st->bt_add_need_unlock = 0;
                st->bt_add_cooldown_armed = 1;
                st->bt_add_reapply_ms = now + OC_BT_ADD_REAPPLY_COOLDOWN_MS;
                pthread_mutex_lock(&g_wlock);
                g_bt_add_unlock_pending = 0;
                pthread_mutex_unlock(&g_wlock);
            } else if (rc < 0) {
                /* Ambiguous post-send flush drop: jciBCA may have applied the lock. */
                st->bt_add_maybe_locked = 1;
                st->bt_add_need_reapply = 1;
            }
        } else if (st->bt_add_need_reapply && !st->bt_add_cooldown_armed) {
            st->bt_add_cooldown_armed = 1;
            st->bt_add_reapply_ms = now + OC_BT_ADD_REAPPLY_COOLDOWN_MS;
            int rc = send_bca_add_lock(dbus_conn, 1);
            if (rc == 1) {
                st->bt_add_need_reapply = 0;
                st->bt_add_maybe_locked = 1;
            } else if (rc < 0) {
                st->bt_add_maybe_locked = 1;
            }
        }
    } else if (st->bt_add_locked || st->bt_add_maybe_locked || st->bt_add_need_unlock) {
        if (!st->carplay_add_locked) {
            scan_pending_carplay_lock(st, dbus_conn, stop_fd);
        }
        if (st->carplay_add_locked) {
            /* Stock CarPlay owns the shared gs_isADDLock; do not unlock underneath it. */
            st->bt_add_locked = 0;
            st->bt_add_maybe_locked = 0;
            st->bt_add_need_reapply = 0;
            st->bt_add_need_unlock = 0;
            st->bt_add_cooldown_armed = 0;
            pthread_mutex_lock(&g_wlock);
            g_bt_add_unlock_pending = 0;
            pthread_mutex_unlock(&g_wlock);
        } else {
            st->bt_add_locked = 0;
            st->bt_add_need_reapply = 0;
            st->bt_add_cooldown_armed = 0;
            if (send_bca_add_lock(dbus_conn, 0) == 1) {
                st->bt_add_maybe_locked = 0;
                st->bt_add_need_unlock = 0;
                pthread_mutex_lock(&g_wlock);
                g_bt_add_unlock_pending = 0;
                pthread_mutex_unlock(&g_wlock);
            } else {
                st->bt_add_maybe_locked = 1;
                st->bt_add_need_unlock = 1;
            }
        }
    }

    int held = (st->bt_add_locked || st->bt_add_maybe_locked || st->bt_add_need_unlock) &&
               !st->carplay_add_locked;
    pthread_mutex_lock(&g_wlock);
    g_bt_add_held = held;
    pthread_mutex_unlock(&g_wlock);
}

static void close_pty(oc_sup_state_t *st) {
    if (st->pty_fd >= 0) {
        close(st->pty_fd);
        st->pty_fd = -1;
    }
    st->rx_len = 0;
}

static void handle_rfcomm_frame(oc_sup_state_t *st, int stop_fd, uint16_t msg_id) {
    uint8_t frame[600];
    size_t n = 0;
    if (msg_id == OC_WAA_MSG_WIFI_VERSION_REQ) {
        n = waa_build_version_resp(frame, sizeof(frame));
    } else if (msg_id == OC_WAA_MSG_WIFI_INFO_REQ && st->ap.ready) {
        n = waa_build_info_resp(frame, sizeof(frame), &st->ap);
    }
    if (n > 0 && st->pty_fd >= 0) {
        if (!write_pty_all(st->pty_fd, stop_fd, frame, n)) {
            close_pty(st);
        }
    }
}

#ifdef OC_AA_WIRELESS_HOST_TEST
void oc_test_handle_rfcomm_not_ready(int pty_fd) {
    oc_sup_state_t st;
    oc_aa_zero(&st, sizeof(st));
    st.pty_fd = pty_fd;
    st.ap.ready = 0;
    handle_rfcomm_frame(&st, -1, OC_WAA_MSG_WIFI_INFO_REQ);
}
#endif

static void pump_pty_rx(oc_sup_state_t *st, int stop_fd) {
    for (;;) {
        if (st->pty_fd < 0) return;
        size_t avail = sizeof(st->rx_buf) - st->rx_len;
        if (avail == 0) {
            close_pty(st);
            return;
        }
        oc_wssize_t r = read(st->pty_fd, st->rx_buf + st->rx_len, avail);
        if (r < 0) {
            int e = OC_ERRNO;
            if (e == OC_EINTR) continue;
            if (e == OC_EAGAIN || e == OC_EWOULDBLOCK) break;
            close_pty(st);
            return;
        }
        if (r == 0) {
            close_pty(st);
            return;
        }
        st->rx_len += (size_t)r;

        while (st->rx_len >= 4u) {
            uint16_t plen = (uint16_t)(((uint16_t)st->rx_buf[0] << 8) | st->rx_buf[1]);
            uint16_t msg_id = (uint16_t)(((uint16_t)st->rx_buf[2] << 8) | st->rx_buf[3]);
            if (plen > 512u) {
                close_pty(st);
                return;
            }
            size_t total = (size_t)plen + 4u;
            if (st->rx_len < total) break;
            size_t rem = st->rx_len - total;
            if (rem > 0) {
                oc_aa_copy(st->rx_buf, st->rx_buf + total, rem);
            }
            st->rx_len = rem;
            handle_rfcomm_frame(st, stop_fd, msg_id);
            if (st->pty_fd < 0) return;
        }
    }
}

/*
 * Resolve the active Wireless AA phone's wlan0 Wi-Fi MAC strictly from the
 * established TCP :5277 socket in /proc/net/tcp joined with /proc/net/arp on
 * wlan0, so targeted STA deauth can never kick an incoming CarPlay iPhone.
 */
static int oc_hex_val(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return 10 + (c - 'a');
    if (c >= 'A' && c <= 'F') return 10 + (c - 'A');
    return -1;
}

static int oc_parse_hex_u32(const char *s, size_t n, uint32_t *out) {
    uint32_t v = 0u;
    for (size_t i = 0u; i < n; ++i) {
        int d = oc_hex_val(s[i]);
        if (d < 0) return 0;
        v = (v << 4) | (uint32_t)d;
    }
    *out = v;
    return 1;
}

static int oc_normalize_wlan_mac(const char *in, char out[18]) {
    if (out) out[0] = '\0';
    if (!in || !out) return 0;
    int all_zero = 1;
    int all_ff = 1;
    for (int i = 0; i < 17; ++i) {
        char c = in[i];
        if (i == 2 || i == 5 || i == 8 || i == 11 || i == 14) {
            if (c != ':') {
                out[0] = '\0';
                return 0;
            }
            out[i] = ':';
        } else {
            if (c >= 'A' && c <= 'F') c = (char)(c + ('a' - 'A'));
            if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) {
                out[0] = '\0';
                return 0;
            }
            if (c != '0') all_zero = 0;
            if (c != 'f') all_ff = 0;
            out[i] = c;
        }
    }
    if (in[17] != '\0' || all_zero || all_ff) {
        out[0] = '\0';
        return 0;
    }
    /* Reject multicast/group STA MACs (LSB of first octet == 1). */
    int hi = oc_hex_val(out[0]);
    int lo = oc_hex_val(out[1]);
    if (hi < 0 || lo < 0 || ((((uint32_t)hi << 4) | (uint32_t)lo) & 1u) != 0u) {
        out[0] = '\0';
        return 0;
    }
    out[17] = '\0';
    return 1;
}

static size_t oc_split_ws(const char *line, const char *tok[8], size_t tlen[8], size_t max_tok) {
    size_t count = 0u;
    const char *p = line;
    while (*p && count < max_tok) {
        while (*p == ' ' || *p == '\t' || *p == '\r') ++p;
        if (!*p) break;
        const char *start = p;
        while (*p && *p != ' ' && *p != '\t' && *p != '\r') ++p;
        tok[count] = start;
        tlen[count] = (size_t)(p - start);
        ++count;
    }
    return count;
}

static int parse_proc_net_tcp_line(const char *line, char ip_out[16]) {
    const char *tok[8];
    size_t tlen[8];
    if (oc_split_ws(line, tok, tlen, 4u) < 4u) return 0;
    /* tok[1] = local_address (HHHHHHHH:PPPP), tok[2] = rem_address, tok[3] = st */
    if (tlen[1] != 13u || tok[1][8] != ':' || tlen[2] != 13u || tok[2][8] != ':' ||
        tlen[3] != 2u) {
        return 0;
    }
    uint32_t local_port = 0u;
    uint32_t rem_ip = 0u;
    uint32_t st = 0u;
    if (!oc_parse_hex_u32(tok[1] + 9u, 4u, &local_port) || local_port != OC_AA_PORT) return 0;
    if (!oc_parse_hex_u32(tok[3], 2u, &st) || st != 0x01u) return 0;
    if (!oc_parse_hex_u32(tok[2], 8u, &rem_ip)) return 0;
    /* Reject 0.0.0.0 and 127.0.0.0/8 loopback (little-endian low byte == 127). */
    if (rem_ip == 0u || (rem_ip & 0xffu) == 127u) return 0;
    size_t pos = 0u;
    pos = oc_aa_diag_u32(ip_out, 16u, pos, rem_ip & 0xffu);
    pos = oc_aa_diag_str(ip_out, 16u, pos, ".");
    pos = oc_aa_diag_u32(ip_out, 16u, pos, (rem_ip >> 8) & 0xffu);
    pos = oc_aa_diag_str(ip_out, 16u, pos, ".");
    pos = oc_aa_diag_u32(ip_out, 16u, pos, (rem_ip >> 16) & 0xffu);
    pos = oc_aa_diag_str(ip_out, 16u, pos, ".");
    (void)oc_aa_diag_u32(ip_out, 16u, pos, (rem_ip >> 24) & 0xffu);
    return 1;
}

static int parse_proc_net_arp_line(const char *line, const char *target_ip, char mac_out[18]) {
    const char *tok[8];
    size_t tlen[8];
    if (oc_split_ws(line, tok, tlen, 6u) < 6u) return 0;
    size_t ip_len = oc_aa_strlen(target_ip);
    if (tlen[0] != ip_len) return 0;
    for (size_t i = 0u; i < ip_len; ++i) {
        if (tok[0][i] != target_ip[i]) return 0;
    }
    /* Parse hex ARP flags (0x...) and require ATF_COM (0x2). */
    if (tlen[2] < 3u || tlen[2] > 10u || tok[2][0] != '0' ||
        (tok[2][1] != 'x' && tok[2][1] != 'X')) {
        return 0;
    }
    uint32_t arp_flags = 0u;
    if (!oc_parse_hex_u32(tok[2] + 2u, tlen[2] - 2u, &arp_flags) || (arp_flags & 0x2u) == 0u) {
        return 0;
    }
    if (tlen[5] != 5u || tok[5][0] != 'w' || tok[5][1] != 'l' || tok[5][2] != 'a' ||
        tok[5][3] != 'n' || tok[5][4] != '0') {
        return 0;
    }
    if (tlen[3] != 17u) return 0;
    char raw_mac[18];
    oc_aa_copy(raw_mac, tok[3], 17u);
    raw_mac[17] = '\0';
    return oc_normalize_wlan_mac(raw_mac, mac_out);
}

static int find_wlan0_arp_mac(const char *arp_path, const char *target_ip, char mac_out[18]) {
    mac_out[0] = '\0';
    if (!arp_path || !arp_path[0] || !target_ip || !target_ip[0]) return 0;
    int fd = open(arp_path, OC_O_RDONLY | OC_O_CLOEXEC, 0);
    if (fd < 0) return 0;

    char chunk[512];
    char line[256];
    size_t lpos = 0u;
    int overflow = 0;
    uint32_t line_no = 0u;
    int found = 0;

    for (;;) {
        oc_wssize_t n = read(fd, chunk, sizeof(chunk));
        if (n < 0) {
            if (OC_ERRNO == OC_EINTR) continue;
            break;
        }
        if (n == 0) {
            if (lpos > 0u && !overflow && line_no > 0u) {
                line[lpos] = '\0';
                if (parse_proc_net_arp_line(line, target_ip, mac_out)) found = 1;
            }
            break;
        }
        for (oc_wssize_t i = 0; i < n; ++i) {
            char c = chunk[i];
            if (c == '\n') {
                if (!overflow && line_no > 0u) {
                    line[lpos] = '\0';
                    if (parse_proc_net_arp_line(line, target_ip, mac_out)) {
                        found = 1;
                        break;
                    }
                }
                lpos = 0u;
                overflow = 0;
                ++line_no;
            } else if (!overflow) {
                if (lpos + 1u < sizeof(line)) line[lpos++] = c;
                else overflow = 1;
            }
        }
        if (found) break;
    }
    close(fd);
    return found;
}

static void match_tcp_line_against_wlan0_arp(const char *line, const char *arp_path,
                                             int *found, int *ambiguous, char mac_out[18]) {
    char ip[16];
    if (!parse_proc_net_tcp_line(line, ip)) return;
    char cand[18];
    if (!find_wlan0_arp_mac(arp_path, ip, cand)) return;
    if (!(*found)) {
        oc_aa_strlcpy(mac_out, cand, 18u);
        *found = 1;
    } else if (!oc_aa_streq(mac_out, cand)) {
        *ambiguous = 1;
    }
}

static int resolve_aa_peer_wifi_mac(char mac_out[18]) {
    mac_out[0] = '\0';
#ifdef OC_AA_WIRELESS_HOST_TEST
    char tcp_path[256];
    char arp_path[256];
    pthread_mutex_lock(&g_wdiag_lock);
    oc_aa_strlcpy(tcp_path, g_test_proc_tcp_path, sizeof(tcp_path));
    oc_aa_strlcpy(arp_path, g_test_proc_arp_path, sizeof(arp_path));
    pthread_mutex_unlock(&g_wdiag_lock);
    if (!tcp_path[0] || !arp_path[0]) return 0;
#else
    static const char tcp_path[] = "/proc/net/tcp";
    static const char arp_path[] = "/proc/net/arp";
#endif
    int fd = open(tcp_path, OC_O_RDONLY | OC_O_CLOEXEC, 0);
    if (fd < 0) return 0;

    char chunk[512];
    char line[256];
    size_t lpos = 0u;
    int overflow = 0;
    uint32_t line_no = 0u;
    int found = 0;
    int ambiguous = 0;

    for (;;) {
        oc_wssize_t n = read(fd, chunk, sizeof(chunk));
        if (n < 0) {
            if (OC_ERRNO == OC_EINTR) continue;
            break;
        }
        if (n == 0) {
            if (lpos > 0u && !overflow && line_no > 0u && !ambiguous) {
                line[lpos] = '\0';
                match_tcp_line_against_wlan0_arp(line, arp_path, &found, &ambiguous, mac_out);
            }
            break;
        }
        for (oc_wssize_t i = 0; i < n; ++i) {
            char c = chunk[i];
            if (c == '\n') {
                if (!overflow && line_no > 0u) {
                    line[lpos] = '\0';
                    match_tcp_line_against_wlan0_arp(line, arp_path, &found, &ambiguous, mac_out);
                    if (ambiguous) break;
                }
                lpos = 0u;
                overflow = 0;
                ++line_no;
            } else if (!overflow) {
                if (lpos + 1u < sizeof(line)) line[lpos++] = c;
                else overflow = 1;
            }
        }
        if (ambiguous) break;
    }
    close(fd);
    if (!found || ambiguous) {
        mac_out[0] = '\0';
        return 0;
    }
    return 1;
}

/*
 * Send targeted `DEAUTHENTICATE <mac>` to Mazda's running hostapd control
 * socket (/var/run/hostapd-wlan0/wlan0) via AF_UNIX SOCK_DGRAM (bounded
 * <= 200 ms, interrupts immediately on stop_fd, zero fork/exec, never restarts
 * hostapd). Frees WL1285Q's 3 hardware BA_RX slots immediately when Wireless
 * AA tears down or yields.
 */
static int hostapd_deauth_wlan0_sta(const char *mac, int stop_fd) {
    char norm[18];
    if (!oc_normalize_wlan_mac(mac, norm)) return 0;

#ifdef OC_AA_WIRELESS_HOST_TEST
    char sock_path[256];
    char client_path[256];
    pthread_mutex_lock(&g_wdiag_lock);
    oc_aa_strlcpy(sock_path, g_test_hostapd_sock_path, sizeof(sock_path));
    oc_aa_strlcpy(client_path, g_test_hostapd_client_path, sizeof(client_path));
    pthread_mutex_unlock(&g_wdiag_lock);
    if (!sock_path[0] || !client_path[0]) return 0;
#else
    static const char sock_path[] = "/var/run/hostapd-wlan0/wlan0";
    static const char client_path[] = "/tmp/open-connect/hapd-aa.sock";
#endif

    size_t dst_len_s = oc_aa_strlen(sock_path);
    size_t cli_len_s = oc_aa_strlen(client_path);
    if (dst_len_s == 0u || dst_len_s >= sizeof(((oc_sockaddr_un_t *)0)->sun_path) ||
        cli_len_s == 0u || cli_len_s >= sizeof(((oc_sockaddr_un_t *)0)->sun_path)) {
        return 0;
    }

    int fd = socket(OC_AF_UNIX, OC_SOCK_DGRAM, 0);
    if (fd < 0) return 0;
    (void)fcntl(fd, OC_F_SETFD, OC_FD_CLOEXEC);
    int fl = fcntl(fd, OC_F_GETFL, 0);
    if (fl >= 0) (void)fcntl(fd, OC_F_SETFL, fl | OC_O_NONBLOCK);

    oc_sockaddr_un_t local;
    oc_aa_zero(&local, sizeof(local));
    local.sun_family = OC_AF_UNIX;
    oc_aa_copy(local.sun_path, client_path, cli_len_s + 1u);
    uint32_t local_len = (uint32_t)(offsetof(oc_sockaddr_un_t, sun_path) + cli_len_s + 1u);

    (void)unlink(client_path);
    if (bind(fd, OC_SOCKADDR_CAST(&local), local_len) != 0) {
        close(fd);
        return 0;
    }

    oc_sockaddr_un_t dst;
    oc_aa_zero(&dst, sizeof(dst));
    dst.sun_family = OC_AF_UNIX;
    oc_aa_copy(dst.sun_path, sock_path, dst_len_s + 1u);
    uint32_t dst_len = (uint32_t)(offsetof(oc_sockaddr_un_t, sun_path) + dst_len_s + 1u);

    char cmd[40];
    size_t cmd_len = 0u;
    cmd_len = oc_aa_diag_str(cmd, sizeof(cmd), cmd_len, "DEAUTHENTICATE ");
    cmd_len = oc_aa_diag_str(cmd, sizeof(cmd), cmd_len, norm);

    oc_wssize_t sent;
    do {
        sent = sendto(fd, cmd, cmd_len, 0, OC_SOCKADDR_CAST(&dst), dst_len);
    } while (sent < 0 && OC_ERRNO == OC_EINTR);

    int ok = 0;
    if (sent == (oc_wssize_t)cmd_len) {
        uint32_t deadline = wdiag_now_ms() + 200u;
        for (;;) {
            uint32_t now = wdiag_now_ms();
            if (time_reached(now, deadline)) break;
            int rem = (int)(deadline - now);
            oc_wpollfd_t pfds[2];
            unsigned long nfds = 1u;
            pfds[0].fd = fd;
            pfds[0].events = OC_POLLIN;
            pfds[0].revents = 0;
            if (stop_fd >= 0) {
                pfds[1].fd = stop_fd;
                pfds[1].events = OC_POLLIN;
                pfds[1].revents = 0;
                nfds = 2u;
            }
            int pr = poll(pfds, nfds, rem);
            if (pr < 0) {
                if (OC_ERRNO == OC_EINTR) continue;
                break;
            }
            if (pr == 0) break;
            if (nfds == 2u && (pfds[1].revents & OC_WPOLL_STOP)) break;
            if (pfds[0].revents & (OC_POLLERR | OC_POLLHUP | OC_POLLNVAL)) break;
            if (pfds[0].revents & OC_POLLIN) {
                char rep[32];
                oc_wssize_t rn;
                do {
                    rn = recv(fd, rep, sizeof(rep) - 1u, 0);
                } while (rn < 0 && OC_ERRNO == OC_EINTR);
                if (rn < 0 && (OC_ERRNO == OC_EAGAIN || OC_ERRNO == OC_EWOULDBLOCK)) {
                    continue;
                }
                if (rn >= 2 && rep[0] == 'O' && rep[1] == 'K') ok = 1;
                break;
            }
        }
    }

    close(fd);
    (void)unlink(client_path);
    return ok;
}

static void refresh_aa_peer_wifi_mac(oc_sup_state_t *st, int clear_first) {
    if (!st) return;
    if (clear_first) {
        st->aa_peer_wifi_mac[0] = '\0';
        st->aa_peer_wifi_gen = 0u;
    }
    char mac[18];
    if (resolve_aa_peer_wifi_mac(mac)) {
        oc_aa_strlcpy(st->aa_peer_wifi_mac, mac, sizeof(st->aa_peer_wifi_mac));
    }
}

static void deauth_cached_aa_peer(oc_sup_state_t *st, int stop_fd) {
    if (!st || !st->aa_peer_wifi_mac[0]) return;
    char mac[18];
    oc_aa_strlcpy(mac, st->aa_peer_wifi_mac, sizeof(mac));
    st->aa_peer_wifi_mac[0] = '\0';
    st->aa_peer_wifi_gen = 0u;
    if (hostapd_deauth_wlan0_sta(mac, stop_fd)) {
        __atomic_add_fetch(&g_wdiag_deauth, 1u, __ATOMIC_RELAXED);
    }
}

static void drain_wired_side_effects(oc_sup_state_t *st, int stop_fd) {
    if (__atomic_exchange_n(&g_wired_seen_clear_manual, 0, __ATOMIC_ACQ_REL)) {
        st->manual_disconnect_active = 0;
        st->connect_tries = 0;
        st->has_last_spp = 0;
    }
    uint32_t pgen = __atomic_exchange_n(&g_pending_wifi_deauth_gen, 0u, __ATOMIC_ACQ_REL);
    if (pgen != 0u) {
        pthread_mutex_lock(&g_wlock);
        int still_wifi = g_wifi_active;
        pthread_mutex_unlock(&g_wlock);
        if (!still_wifi && st->aa_peer_wifi_gen == pgen) {
            deauth_cached_aa_peer(st, stop_fd);
        }
    }
}

#ifdef OC_AA_WIRELESS_HOST_TEST
int oc_test_resolve_aa_peer_wifi_mac(char mac_out[18]) {
    return resolve_aa_peer_wifi_mac(mac_out);
}
int oc_test_hostapd_deauth_wlan0_sta(const char *mac) {
    return hostapd_deauth_wlan0_sta(mac, -1);
}
#endif

/*
 * Cleanly yield an active Wireless AA session for explicit CarPlay activation
 * (CDRP SetDeviceSettings index=4/1, BLM_CARPLAY LockAddSignal, wired USB
 * CarPlay ConnectedDeviceSignal index=1) or manual AA disconnect. Releases the
 * A2DP filter and (unless CarPlay already owns gs_isADDLock) unlocks jciBCA
 * BEFORE invoking DevMgrDisabledCapCb so blmjciaapa.so emits
 * AOASessionStatus(false) cleanly ahead of CarPlay startup.
 */
static void yield_wifi_for_carplay(oc_sup_state_t *st, void *dbus_conn, int stop_fd, int kind) {
    uint32_t until = now_ms() + OC_CARPLAY_YIELD_MS;
    if (kind == OC_YIELD_CARPLAY_USB) {
        st->carplay_usb_yield_active = 1;
        st->carplay_usb_yield_until_ms = until;
    } else if (kind == OC_YIELD_MANUAL_DISCONNECT) {
        st->manual_disconnect_active = 1;
    } else {
        st->carplay_yield_active = 1;
        st->carplay_yield_until_ms = until;
    }
    st->a2dp_preblock_active = 0;
    st->connect_tries = 0;
    close_pty(st);

    /* Clear A2DP filter & unlock jciBCA before disabling AA so CarPlay's
     * LockAddSignal never races AA's unlock (Neon R1 B4 / M5). */
    sync_a2dp_policy(st, dbus_conn, stop_fd);

    /* Only fall back to /proc lookup if connect-time MAC was not yet cached,
     * keeping the connect-time MAC authoritative against DHCP/ARP IP reuse. */
    pthread_mutex_lock(&g_wlock);
    int wifi_pre = g_wifi_active;
    pthread_mutex_unlock(&g_wlock);
    if (wifi_pre && !st->aa_peer_wifi_mac[0]) {
        refresh_aa_peer_wifi_mac(st, 0);
    }

    pthread_mutex_lock(&g_dm_cb_lock);
    pthread_mutex_lock(&g_wlock);
    int was_wifi = g_wifi_active;
    void *dm_h = g_dm_handle;
    void *dm_ctx = g_dm_ctx;
    oc_dm_disabled_cb_t dis_cb = g_dm_disabled_cb;
    g_wifi_active = 0;
    g_wifi_pending_start = 0;
    g_wifi_eligible = 0;
    g_wifi_bt_ready = 0;
    g_tcp_connected = 0;
    g_pending_ev = OC_WEV_NONE;
    ++g_wifi_gen;
    pthread_mutex_unlock(&g_wlock);

    if (was_wifi && dis_cb && dm_h) {
        oc_aa_hud_on_disconnect();
        uint8_t detach[8];
        oc_aa_zero(detach, sizeof(detach));
        dis_cb(dm_h, g_wifi_dev_info, detach, dm_ctx);
    }
    pthread_mutex_unlock(&g_dm_cb_lock);

    if (was_wifi) {
        deauth_cached_aa_peer(st, stop_fd);
    } else {
        st->aa_peer_wifi_mac[0] = '\0';
        st->aa_peer_wifi_gen = 0u;
    }
}

static void handle_bds_event(oc_sup_state_t *st, void *dbus_conn, int stop_fd,
                             const oc_bds_event_t *ev, int allow_yield) {
    expire_timers(st, now_ms());
    if (ev->msg_type == OC_CDRP_REQ_RESET_AA) {
        if (allow_yield) {
            yield_wifi_for_carplay(st, dbus_conn, stop_fd, OC_YIELD_CARPLAY_WIRELESS);
        }
        return;
    }
    if (ev->msg_type == OC_AA_CTL_DISCONNECT) {
        __atomic_add_fetch(&g_wdiag_ctl_disc, 1u, __ATOMIC_RELAXED);
        if (allow_yield) {
            yield_wifi_for_carplay(st, dbus_conn, stop_fd, OC_YIELD_MANUAL_DISCONNECT);
        }
        return;
    }
    if (ev->msg_type == OC_CDRP_SIG_CONNECTED_DEVICE) {
        if (ev->status == 1u) {
            __atomic_add_fetch(&g_wdiag_cdrp_1, 1u, __ATOMIC_RELAXED);
            /* Wired USB CarPlay capability enabled (CCdrp::DevEnableCapsCb):
             * yield active Wireless AA immediately so SessionDeactiveAA
             * reaches MMUI_CARPLAY 2-4 s before carplayd SessionActiveCP (#342). */
            st->carplay_usb_attached = 1;
            oc_aa_strlcpy(st->carplay_usb_serial, ev->serial, sizeof(st->carplay_usb_serial));
            if (allow_yield) {
                yield_wifi_for_carplay(st, dbus_conn, stop_fd, OC_YIELD_CARPLAY_USB);
            }
        } else if (ev->status == 0u) {
            __atomic_add_fetch(&g_wdiag_cdrp_0, 1u, __ATOMIC_RELAXED);
            if (st->carplay_usb_attached &&
                (!st->carplay_usb_serial[0] ||
                 (ev->serial[0] && oc_aa_streq(st->carplay_usb_serial, ev->serial)))) {
                int was_usb_yield = st->carplay_usb_yield_active;
                st->carplay_usb_attached = 0;
                st->carplay_usb_serial[0] = '\0';
                st->carplay_usb_yield_active = 0;
                if (was_usb_yield) {
                    maybe_rearm_after_carplay_yield(st, now_ms());
                }
            }
        }
        return;
    }
    if (ev->msg_type == OC_AA_CTL_CONNECT) {
        __atomic_add_fetch(&g_wdiag_ctl_conn, 1u, __ATOMIC_RELAXED);
        if (ev->device_id == 0u || st->pty_fd >= 0) return;
        pthread_mutex_lock(&g_wlock);
        int busy = g_wired_active || g_wifi_active;
        pthread_mutex_unlock(&g_wlock);
        if (busy) return;
        if (ev->status != 1u && (!st->has_peer || st->peer_dev_id != ev->device_id || !st->peer_str[0])) {
            return;
        }
        if (sup_carplay_live_active(dbus_conn)) return;

        st->carplay_yield_active = 0;
        st->carplay_usb_yield_active = 0;
        st->manual_disconnect_active = 0;
        st->has_last_spp = 0;
        if (ev->status == 1u) {
            if (!st->has_peer || st->peer_dev_id != ev->device_id) {
                st->peer_profiles = 0u;
            }
            oc_aa_copy(st->peer_addr, ev->bd_addr, 6u);
            oc_aa_strlcpy(st->peer_str, ev->bd_addr_str, sizeof(st->peer_str));
            st->peer_dev_id = ev->device_id;
            st->has_peer = 1;
        }
        if (st->has_peer && st->peer_str[0]) {
            pthread_mutex_lock(&g_wlock);
            oc_aa_strlcpy(g_last_bt_mac, st->peer_str, sizeof(g_last_bt_mac));
            pthread_mutex_unlock(&g_wlock);
            st->connect_tries = 3;
            st->connect_at_ms = now_ms();
        }
        return;
    }
    if (ev->msg_type == OC_CARPLAY_SIG_WIRELESS_STATE) {
        /* carplayWirelesDeviceState_e (verified in blmjcicarplay.so):
         *   2 = CarPlayReady::CarPlaySessionStart (starting Wi-Fi handshake)
         *   3 = SessionActiveNotify / start result (active; GetConnectDeviceInfo
         *       now authoritatively reports isActiveCPSession == true)
         *   1 = CancelConnecting / NotFound / Failed / error
         *   4 = DisplayDialogResult declined */
        if (ev->status == 2u) {
            __atomic_add_fetch(&g_wdiag_wdev_2, 1u, __ATOMIC_RELAXED);
            /* Ignore passive wireless CarPlay search while AA is already active;
             * active AA yields only on explicit CarPlay triggers (LockAddSignal,
             * CDRP SetDeviceSettings index=4/1, or wired CarPlay USB attach). */
            pthread_mutex_lock(&g_wlock);
            int wifi = g_wifi_active;
            pthread_mutex_unlock(&g_wlock);
            if (!wifi) {
                st->carplay_yield_active = 1;
                st->carplay_yield_until_ms = now_ms() + OC_CARPLAY_YIELD_MS;
                st->connect_tries = 0;
                st->a2dp_preblock_active = 0;
                close_pty(st);
            }
        } else if (ev->status == 1u) {
            __atomic_add_fetch(&g_wdiag_wdev_1, 1u, __ATOMIC_RELAXED);
            /* Never clear carplay_yield_active while CarPlay holds ADD lock
             * (CancelConnecting from background search races manual Connect, H5). */
            if (!st->carplay_add_locked && st->carplay_yield_active) {
                st->carplay_yield_active = 0;
                maybe_rearm_after_carplay_yield(st, now_ms());
            }
        } else if (ev->status == 4u) {
            __atomic_add_fetch(&g_wdiag_wdev_4, 1u, __ATOMIC_RELAXED);
            if (st->carplay_yield_active) {
                st->carplay_yield_active = 0;
                maybe_rearm_after_carplay_yield(st, now_ms());
            }
        } else if (ev->status == 3u) {
            __atomic_add_fetch(&g_wdiag_wdev_3, 1u, __ATOMIC_RELAXED);
            /* Only clear immediately once GetConnectDeviceInfo confirms
             * isActiveCPSession == true; otherwise clamp to a brief grace
             * period so AA cannot hijack before GetConnectDeviceInfo catches up (H5). */
            if (st->carplay_yield_active) {
                if (sup_carplay_live_active(dbus_conn)) {
                    st->carplay_yield_active = 0;
                } else {
                    uint32_t grace = now_ms() + OC_CARPLAY_ACTIVE_GRACE_MS;
                    if (!time_reached(grace, st->carplay_yield_until_ms)) {
                        st->carplay_yield_until_ms = grace;
                    }
                }
            }
        }
        return;
    }
    if (ev->msg_type == OC_CARPLAY_SIG_LOCK_ADD) {
        /* BLM_CARPLAY emits LockAddSignal solely from
         * WirelessSearchStatusChange(enable=false), called only on explicit
         * user CarPlay Settings actions (Connect, Enable CarPlay ON, Add New
         * Device). Record CarPlay's ADD lock first, then yield Wireless AA
         * cleanly so AA never unlocks underneath CarPlay or re-locks on
         * CarPlay's subsequent UnlockAddSignal (#343). */
        record_carplay_add_lock(st);
        if (allow_yield) {
            yield_wifi_for_carplay(st, dbus_conn, stop_fd, OC_YIELD_CARPLAY_WIRELESS);
        }
        return;
    }
    if (ev->msg_type == OC_CARPLAY_SIG_UNLOCK_ADD) {
        st->carplay_add_locked = 0;
        if (st->bt_add_locked && !sup_any_yield_active(st)) {
            st->bt_add_need_reapply = 1;
        }
        return;
    }
    if (ev->msg_type == OC_BDS_SIG_SET_FILTER) {
        if (st->a2dp_filter_acks > 0u) {
            --st->a2dp_filter_acks;
        } else if (st->a2dp_blocked) {
            st->a2dp_need_reapply = 1;
        }
        return;
    }
    if (ev->msg_type == OC_BDS_SIG_CONNECTED && ev->status == OC_BDS_STATUS_OK) {
        if (ev->service_id == OC_BDS_SVC_AA_WIRELESS &&
            ev->service_type == OC_BDS_SVCTYPE_SPP) {
            int cp_busy = sup_carplay_busy(st, dbus_conn) || st->carplay_add_locked;
            pthread_mutex_lock(&g_wlock);
            int wired = g_wired_active;
            int wifi = g_wifi_active;
            int foreign_active = (wifi || st->a2dp_preblock_active) && !wired &&
                                 st->has_peer && st->peer_dev_id != ev->device_id;
            if (!cp_busy && dbus_queue_has_pending_yield(st, wifi)) {
                cp_busy = 1;
            }
            if (!wired && !foreign_active && !cp_busy && ev->bd_addr_str[0]) {
                oc_aa_strlcpy(g_last_bt_mac, ev->bd_addr_str, sizeof(g_last_bt_mac));
            }
            pthread_mutex_unlock(&g_wlock);
            if (foreign_active) return;
            st->connect_tries = 0;
            if (wired || cp_busy) {
                close_pty(st);
                return;
            }
            if (!st->has_peer || st->peer_dev_id != ev->device_id) {
                st->peer_profiles = 0u;
            }
            oc_aa_copy(st->peer_addr, ev->bd_addr, 6u);
            oc_aa_strlcpy(st->peer_str, ev->bd_addr_str, sizeof(st->peer_str));
            st->peer_dev_id = ev->device_id;
            st->has_peer = 1;
            /* Install AVDTP (A2DP) blocklist immediately on WPP RFCOMM startup
             * (#320) before AP bringup/TCP :5277 so jciBCA never flashes
             * "Bluetooth Audio Connected" -> "Audio Disconnected". */
            st->a2dp_preblock_active = 1;
            st->a2dp_preblock_until_ms = now_ms() + OC_A2DP_PREBLOCK_MS;
            sync_a2dp_policy(st, dbus_conn, stop_fd);
            pthread_mutex_lock(&g_wlock);
            wifi = g_wifi_active;
            pthread_mutex_unlock(&g_wlock);
            if (!valid_pty_path(ev->pty_path) || st->carplay_add_locked ||
                dbus_queue_has_pending_yield(st, wifi) || wstop_requested(stop_fd)) {
                st->a2dp_preblock_active = 0;
                sync_a2dp_policy(st, dbus_conn, stop_fd);
                return;
            }
            close_pty(st);
            if (!ensure_ap_and_push_info(dbus_conn, stop_fd, &st->pushed_ap, &st->ap)) {
                st->a2dp_preblock_active = 0;
                sync_a2dp_policy(st, dbus_conn, stop_fd);
                return;
            }
            pthread_mutex_lock(&g_wlock);
            wired = g_wired_active;
            wifi = g_wifi_active;
            pthread_mutex_unlock(&g_wlock);
            int bail = wired || st->carplay_add_locked ||
                       dbus_queue_has_pending_yield(st, wifi) || wstop_requested(stop_fd);
            if (!bail && sup_carplay_busy(st, dbus_conn)) {
                bail = 1;
            }
            if (!bail && dbus_conn && !wstop_requested(stop_fd)) {
                (void)pull_dbus_events(st, dbus_conn, stop_fd, 0);
                pthread_mutex_lock(&g_wlock);
                wired = g_wired_active;
                wifi = g_wifi_active;
                pthread_mutex_unlock(&g_wlock);
                bail = wired || st->carplay_add_locked ||
                       dbus_queue_has_pending_yield(st, wifi) || wstop_requested(stop_fd);
            }
            if (bail) {
                st->a2dp_preblock_active = 0;
                sync_a2dp_policy(st, dbus_conn, stop_fd);
                return;
            }
#ifdef OC_AA_WIRELESS_HOST_TEST
            st->pty_fd = mock_open_pty(ev->pty_path);
#else
            st->pty_fd = open_raw_pty(ev->pty_path);
#endif
            if (st->pty_fd < 0) {
                st->a2dp_preblock_active = 0;
                sync_a2dp_policy(st, dbus_conn, stop_fd);
                return;
            }
            uint8_t frame[96];
            size_t n = waa_build_start_req(frame, sizeof(frame));
            if (n == 0 || !write_pty_all(st->pty_fd, stop_fd, frame, n)) {
                close_pty(st);
                st->a2dp_preblock_active = 0;
                sync_a2dp_policy(st, dbus_conn, stop_fd);
                return;
            }
            /* Re-arm full 20 s preblock TTL after AP bringup + WifiStartRequest
             * succeed so slow AP startup never shortens the Wi-Fi join window. */
            st->a2dp_preblock_until_ms = now_ms() + OC_A2DP_PREBLOCK_MS;
            st->has_last_spp = 1;
            st->last_spp_dev_id = ev->device_id;
            st->last_spp_until_ms = now_ms() + OC_SPP_COOLDOWN_MS;
        } else if (ev->service_id == OC_BDS_SVC_HFP || ev->service_id == OC_BDS_SVC_A2DP) {
            int cp_busy = sup_carplay_busy(st, dbus_conn);
            pthread_mutex_lock(&g_wlock);
            int wired = g_wired_active;
            int wifi = g_wifi_active;
            int foreign_active = (wifi || st->a2dp_preblock_active) && !wired &&
                                 st->has_peer && st->peer_dev_id != ev->device_id;
            if (!foreign_active && !cp_busy && ev->bd_addr_str[0]) {
                oc_aa_strlcpy(g_last_bt_mac, ev->bd_addr_str, sizeof(g_last_bt_mac));
            }
            pthread_mutex_unlock(&g_wlock);
            if (foreign_active) return;

            uint32_t pbit = (ev->service_id == OC_BDS_SVC_HFP) ? 1u : 2u;
            if (!st->has_peer || st->peer_dev_id != ev->device_id) {
                st->peer_profiles = 0u;
                st->connect_tries = 0;
            }
            oc_aa_copy(st->peer_addr, ev->bd_addr, 6u);
            oc_aa_strlcpy(st->peer_str, ev->bd_addr_str, sizeof(st->peer_str));
            st->peer_dev_id = ev->device_id;
            st->peer_profiles |= pbit;
            st->has_peer = 1;

            if (!wired && (wifi || st->a2dp_preblock_active) && ev->service_id == OC_BDS_SVC_A2DP) {
                if (st->a2dp_blocked) {
                    send_bds_a2dp_disconnect(dbus_conn, st->peer_dev_id);
                    st->a2dp_need_reapply = 1;
                }
            } else if (!wired && !wifi && !cp_busy && st->pty_fd < 0 &&
                       st->connect_tries == 0) {
                int cooling = st->has_last_spp && st->last_spp_dev_id == ev->device_id;
                if (!cooling) {
                    st->connect_tries = 2;
                    st->connect_at_ms = now_ms() + 1500u;
                }
            }
        }
    } else if (ev->msg_type == OC_BDS_SIG_DISCONNECTED) {
        if (ev->service_id == OC_BDS_SVC_AA_WIRELESS &&
            ev->service_type == OC_BDS_SVCTYPE_SPP) {
            close_pty(st);
        } else if ((ev->service_id == OC_BDS_SVC_HFP || ev->service_id == OC_BDS_SVC_A2DP) &&
                   st->has_peer && ev->device_id == st->peer_dev_id) {
            uint32_t pbit = (ev->service_id == OC_BDS_SVC_HFP) ? 1u : 2u;
            st->peer_profiles &= ~pbit;
            if (st->peer_profiles == 0u) {
                st->connect_tries = 0;
                /* Do not let our own A2DP disconnect self-cancel preblock on an
                 * A2DP-only peer or when HFP connected before L_jciAAPA started
                 * (Neon R1 I1); only clear preblock on HFP disconnect. */
                if (ev->service_id == OC_BDS_SVC_HFP) {
                    st->a2dp_preblock_active = 0;
                }
            }
        }
    }
}

static int sup_should_start_ap_for_prewarm(oc_sup_state_t *st, void *dbus_conn) {
#ifdef OC_AA_WIRELESS_HOST_TEST
    (void)st;
    (void)dbus_conn;
    return mock_nms_should_prewarm_ap() ? 1 : 0;
#else
    static const char kWirelessFlag[] = "/tmp/open-connect/feature/wireless.on";
    static const char kBlmNms[] = "com.jci.blm_nms";
    if (st->ap_prewarm_allow == 0) {
        int fd = open(kWirelessFlag, OC_O_RDONLY | OC_O_CLOEXEC, 0);
        if (fd >= 0) {
            close(fd);
            /* Stock Wireless CarPlay (wireless=1) owns boot AP startup via blm_nms. */
            st->ap_prewarm_allow = -1;
        } else {
            st->ap_prewarm_allow = 1;
        }
    }
    if (st->ap_prewarm_allow < 0) return 0;
    return dbus_name_has_owner((DBusConnection *)dbus_conn, kBlmNms, 200) == 1 ? 1 : 0;
#endif
}

/*
 * Non-blocking boot AP pre-warm (#321):
 * - In standalone Wireless AA mode (wireless=0), request wlan0 AP startup as
 *   soon as com.jci.blm_nms owns its D-Bus name instead of waiting until the
 *   phone connects WPP RFCOMM (+3-5 s saved).
 * - In both wireless=0 and wireless=1 modes, push AP credentials into stock
 *   aap_service as soon as AP is ready so the WPP critical path avoids a
 *   blocking aap_update_info() call.
 * Returns 1 if any synchronous D-Bus call executed (caller must drain queued
 * signals before poll), 0 otherwise.
 */
static int maybe_prewarm_ap(oc_sup_state_t *st, void *dbus_conn, int stop_fd) {
    if (!dbus_conn || st->ap_prewarm_done || st->pushed_ap.ready || st->pty_fd >= 0) return 0;

    uint32_t now = now_ms();
    if (st->ap_prewarm_armed && !time_reached(now, st->ap_prewarm_at_ms)) return 0;

    pthread_mutex_lock(&g_wlock);
    int busy = g_wired_active || g_wifi_active;
    void *aap = g_aap_handle;
    pthread_mutex_unlock(&g_wlock);
    if (busy) {
        /* Retire boot pre-warm cleanly while a wired/wireless AA session is active
         * (on-demand ensure_ap_and_push_info() still covers any later WPP attach). */
        st->ap_prewarm_done = 1;
        st->ap_prewarm_armed = 0;
        return 0;
    }
    if (!aap) {
        st->ap_prewarm_armed = 1;
        st->ap_prewarm_at_ms = now + OC_AP_PREWARM_WAIT_HANDLE_MS;
        return 0;
    }
    if (wstop_requested(stop_fd)) return 0;
    if (sup_carplay_busy(st, dbus_conn)) {
        st->ap_prewarm_done = 1;
        st->ap_prewarm_armed = 0;
        return 1;
    }
    if (wstop_requested(stop_fd)) return 1;

    oc_ap_creds_t ap;
#ifdef OC_AA_WIRELESS_HOST_TEST
    int have = mock_nms_get_ap_creds(&ap);
#else
    int have = dbus_get_ap_creds((DBusConnection *)dbus_conn, &ap, 300);
#endif
    if (wstop_requested(stop_fd)) return 1;

    if (have && ap.ready) {
        if (push_ap_info_if_needed(&st->pushed_ap, &ap)) {
            oc_aa_copy(&st->ap, &ap, sizeof(st->ap));
            st->ap_prewarm_pushed = 1;
            st->ap_prewarm_done = 1;
            st->ap_prewarm_armed = 0;
            return 1;
        }
    } else if (!st->ap_prewarm_started && sup_should_start_ap_for_prewarm(st, dbus_conn)) {
        if (wstop_requested(stop_fd)) return 1;
#ifdef OC_AA_WIRELESS_HOST_TEST
        if (mock_nms_start_ap()) st->ap_prewarm_started = 1;
#else
        if (dbus_start_ap_async((DBusConnection *)dbus_conn)) st->ap_prewarm_started = 1;
#endif
    }

    if (++st->ap_prewarm_tries >= OC_AP_PREWARM_MAX_TRIES) {
        st->ap_prewarm_done = 1;
        st->ap_prewarm_armed = 0;
    } else {
        st->ap_prewarm_armed = 1;
        st->ap_prewarm_at_ms = now_ms() + OC_AP_PREWARM_RETRY_MS;
    }
    return 1;
}

static void maybe_send_outbound_connect(oc_sup_state_t *st, void *dbus_conn) {
    if (!st->has_peer || st->connect_tries <= 0 || st->pty_fd >= 0) return;
    pthread_mutex_lock(&g_wlock);
    int busy = g_wired_active || g_wifi_active;
    pthread_mutex_unlock(&g_wlock);
    if (busy) {
        st->connect_tries = 0;
        return;
    }
    uint32_t now = now_ms();
    if (!time_reached(now, st->connect_at_ms)) return;
    if (sup_carplay_busy(st, dbus_conn)) {
        st->connect_tries = 0;
        return;
    }

    uint8_t req[44];
    bds_build_connect_req(req, st->peer_addr, st->peer_str, st->peer_dev_id);
#ifdef OC_AA_WIRELESS_HOST_TEST
    (void)dbus_conn;
    (void)mock_bds_send_connect(req);
#else
    (void)dbus_bds_send_cmd((DBusConnection *)dbus_conn, OC_BDS_CMD_CONNECT, req, 44);
#endif
    --st->connect_tries;
    if (st->connect_tries > 0) {
        st->connect_at_ms = now + 3500u;
    }
}

static void *sup_dbus_open(int subscribe, int *fd_out, char unique_out[64]) {
#ifdef OC_AA_WIRELESS_HOST_TEST
    unique_out[0] = '\0';
    void *conn = mock_dbus_open(subscribe, fd_out);
    if (conn && subscribe && !subscribe_service_dbus(conn)) {
        mock_dbus_close(conn);
        if (fd_out) *fd_out = -1;
        return NULL;
    }
    return conn;
#else
    return (void *)open_service_dbus(subscribe, fd_out, unique_out);
#endif
}

static int sup_dbus_is_connected(void *conn, int *fd_out) {
    if (!conn) return 0;
#ifdef OC_AA_WIRELESS_HOST_TEST
    (void)fd_out;
    return mock_dbus_is_connected(conn);
#else
    int fd = -1;
    if (!dbus_connection_get_is_connected((DBusConnection *)conn) ||
        !dbus_connection_get_unix_fd((DBusConnection *)conn, &fd) || fd < 0) {
        return 0;
    }
    if (fd_out) *fd_out = fd;
    return 1;
#endif
}

static void sup_dbus_close(void **conn_io, int *fd_io, char unique_out[64]) {
    if (*conn_io) {
#ifdef OC_AA_WIRELESS_HOST_TEST
        mock_dbus_close(*conn_io);
#else
        dbus_connection_close((DBusConnection *)(*conn_io));
        dbus_connection_unref((DBusConnection *)(*conn_io));
#endif
        *conn_io = NULL;
    }
    if (fd_io) *fd_io = -1;
    unique_out[0] = '\0';
}

static void dispatch_dbus_queue(oc_sup_state_t *st, void *dbus_conn, int stop_fd,
                                int carplay_only) {
    while (st->dbus_q_count > 0u) {
        oc_bds_event_t ev;
        oc_aa_copy(&ev, &g_dbus_q[st->dbus_q_head], sizeof(ev));
        st->dbus_q_head = (st->dbus_q_head + 1u) & (OC_DBUS_QUEUE_CAP - 1u);
        --st->dbus_q_count;
        if (!carplay_only && wstop_requested(stop_fd)) {
            /* Do not discard already-popped CarPlay ADD-lock transitions during
             * teardown; finish scanning the prefetched queue in carplay_only mode. */
            carplay_only = 1;
        }
        if (carplay_only) {
            if (ev.msg_type == OC_CARPLAY_SIG_LOCK_ADD ||
                ev.msg_type == OC_CARPLAY_SIG_UNLOCK_ADD) {
                handle_bds_event(st, dbus_conn, stop_fd, &ev, 0);
            }
            continue;
        }
        /* If a yielding event and CarPlay LockAddSignal landed in the same or
         * adjacent D-Bus read burst (e.g. Enable CarPlay ON), pull any freshly
         * arrived messages and record CarPlay's ADD lock before yielding so AA
         * never unlocks underneath CarPlay (Neon R1 M1 / R2 M1 / M5). */
        if (is_yielding_dbus_event(&ev)) {
            scan_pending_carplay_lock(st, dbus_conn, stop_fd);
        }
        handle_bds_event(st, dbus_conn, stop_fd, &ev, 1);
    }
}

static void drain_dbus_signals(oc_sup_state_t *st, void **conn_io, int *dbus_fd_io,
                               int stop_fd, int carplay_only) {
    for (;;) {
        if (*conn_io) {
            if (!pull_dbus_events(st, *conn_io, stop_fd, carplay_only) &&
                st->dbus_q_count < OC_DBUS_QUEUE_CAP) {
                sup_dbus_close(conn_io, dbus_fd_io, st->dbus_unique_name);
            }
        }
        if (st->dbus_q_count == 0u) break;
        dispatch_dbus_queue(st, *conn_io, stop_fd, carplay_only);
    }
}

static void sync_a2dp_and_drain(oc_sup_state_t *st, void **conn_io, int *dbus_fd_io,
                                int stop_fd) {
    for (int pass = 0; pass < 4; ++pass) {
        sync_a2dp_policy(st, *conn_io, stop_fd);
        if (wstop_requested(stop_fd) || st->dbus_q_count == 0u) break;
        drain_dbus_signals(st, conn_io, dbus_fd_io, stop_fd, 0);
        if (wstop_requested(stop_fd)) break;
    }
}

static int sup_bt_add_held(const oc_sup_state_t *st) {
    return (st->bt_add_locked || st->bt_add_maybe_locked || st->bt_add_need_unlock) &&
           !st->carplay_add_locked;
}

static void flush_pending_wired(const oc_sup_state_t *st) {
    if (sup_bt_add_held(st)) return;
    for (;;) {
        pthread_mutex_lock(&g_dm_cb_lock);
        oc_dm_enabled_cb_t en_cb = NULL;
        void *dm_h = NULL;
        void *ctx = NULL;
        int have = 0;

        pthread_mutex_lock(&g_wlock);
        if (g_wired_pending_count > 0u) {
            have = 1;
            en_cb = g_dm_enabled_cb;
            dm_h = g_wired_pending[0].dm_handle;
            ctx = g_wired_pending[0].ctx;
            oc_aa_copy(g_wired_deliver_info, g_wired_pending[0].dev_info,
                       sizeof(g_wired_deliver_info));
            for (uint32_t i = 1u; i < g_wired_pending_count; ++i) {
                oc_aa_copy(&g_wired_pending[i - 1u], &g_wired_pending[i],
                           sizeof(g_wired_pending[0]));
            }
            --g_wired_pending_count;
        }
        pthread_mutex_unlock(&g_wlock);

        if (!have) {
            pthread_mutex_unlock(&g_dm_cb_lock);
            break;
        }
        if (en_cb) en_cb(dm_h, g_wired_deliver_info, ctx);
        pthread_mutex_unlock(&g_dm_cb_lock);
    }
}

static void handle_wake_events(oc_sup_state_t *st, void **conn_io, int *dbus_fd_io, int stop_fd) {
    for (;;) {
        pthread_mutex_lock(&g_dm_cb_lock);

        uint32_t ev = OC_WEV_NONE;
        void *dm_h = NULL;
        void *dm_ctx = NULL;
        oc_dm_enabled_cb_t en_cb = NULL;
        oc_dm_disabled_cb_t dis_cb = NULL;
        int wired = 0;
        int was_wifi = 0;
        int want_en = 0;
        int need_dis = 0;
        char mac[18];

        pthread_mutex_lock(&g_wlock);
        ev = g_pending_ev;
        g_pending_ev = OC_WEV_NONE;
        dm_h = g_dm_handle;
        dm_ctx = g_dm_ctx;
        en_cb = g_dm_enabled_cb;
        dis_cb = g_dm_disabled_cb;
        wired = g_wired_active;
        was_wifi = g_wifi_active;
        oc_aa_strlcpy(mac, g_last_bt_mac, sizeof(mac));
        want_en = (ev == OC_WEV_CONN || ev == OC_WEV_RECONN) && !wired &&
                  g_aap_handle && g_tcp_connected && en_cb && dm_h;
        need_dis = was_wifi && dis_cb && dm_h &&
                   (ev == OC_WEV_DISC || ev == OC_WEV_RECONN || (ev == OC_WEV_CONN && want_en));
        if (need_dis || want_en || ev == OC_WEV_DISC || ev == OC_WEV_RECONN) {
            g_wifi_active = 0;
            g_wifi_pending_start = 0;
            g_wifi_eligible = 0;
            g_wifi_bt_ready = 0;
            ++g_wifi_gen;
        }
        pthread_mutex_unlock(&g_wlock);

        if (ev == OC_WEV_NONE) {
            pthread_mutex_unlock(&g_dm_cb_lock);
            break;
        }

        if (need_dis) {
            uint8_t detach[8];
            oc_aa_zero(detach, sizeof(detach));
            dis_cb(dm_h, g_wifi_dev_info, detach, dm_ctx);
        }

        if (want_en) {
            /* Release AA's previous jciBCA ADD lock and check CarPlay active
             * state AFTER draining D-Bus signals (Neon R1 B2.2) so a CarPlay
             * takeover arriving during unlock cannot be clobbered. Drop
             * g_dm_cb_lock around all D-Bus I/O. */
            pthread_mutex_unlock(&g_dm_cb_lock);
            if (sup_bt_add_held(st)) {
                drain_dbus_signals(st, conn_io, dbus_fd_io, stop_fd, 0);
                if (!wstop_requested(stop_fd)) {
                    if (!(*conn_io)) {
                        *conn_io = sup_dbus_open(1, dbus_fd_io, st->dbus_unique_name);
                        if (*conn_io) {
                            st->a2dp_filter_acks = 0u;
                            if (st->a2dp_blocked) st->a2dp_need_reapply = 1;
                        }
                    }
                    sync_a2dp_and_drain(st, conn_io, dbus_fd_io, stop_fd);
                }
            }
            if (st->dbus_q_count > 0u && !wstop_requested(stop_fd)) {
                drain_dbus_signals(st, conn_io, dbus_fd_io, stop_fd, 0);
            }
            int cp_busy = sup_carplay_busy(st, *conn_io);
            char conn_mac[18];
            conn_mac[0] = '\0';
            if (!cp_busy) {
                (void)resolve_aa_peer_wifi_mac(conn_mac);
            }
            drain_wired_side_effects(st, stop_fd);
            pthread_mutex_lock(&g_dm_cb_lock);
            if (cp_busy) {
                pthread_mutex_lock(&g_wlock);
                g_tcp_connected = 0;
                pthread_mutex_unlock(&g_wlock);
                pthread_mutex_unlock(&g_dm_cb_lock);
                continue;
            }
            if (sup_bt_add_held(st)) {
                /* Unlock did not succeed yet: keep the replacement enable pending
                 * until AA's ADD lock releases (or TCP disconnects / wired preempts). */
                pthread_mutex_lock(&g_wlock);
                if (!g_wired_active && g_aap_handle && g_tcp_connected &&
                    g_pending_ev == OC_WEV_NONE && !wstop_requested(stop_fd)) {
                    g_pending_ev = OC_WEV_CONN;
                }
                pthread_mutex_unlock(&g_wlock);
                pthread_mutex_unlock(&g_dm_cb_lock);
                break;
            }
            build_wifi_dev_info(mac);
            uint32_t active_sid = 0u;
            pthread_mutex_lock(&g_wlock);
            if (!g_wired_active && g_aap_handle && g_tcp_connected && !wstop_requested(stop_fd)) {
                g_wifi_pending_start = 1;
                g_wifi_active = 1;
                g_wifi_eligible = 0;
                g_wifi_bt_ready = 0;
                ++g_wifi_gen;
                active_sid = ++g_wifi_session_id;
                if (active_sid == 0u) active_sid = ++g_wifi_session_id;
            } else {
                en_cb = NULL;
            }
            pthread_mutex_unlock(&g_wlock);
            int activated = 0;
            if (en_cb) {
                st->connect_tries = 0;
                st->aa_peer_wifi_gen = active_sid;
                oc_aa_strlcpy(st->aa_peer_wifi_mac, conn_mac, sizeof(st->aa_peer_wifi_mac));
                en_cb(dm_h, g_wifi_dev_info, dm_ctx);
                activated = 1;
            }
            pthread_mutex_unlock(&g_dm_cb_lock);
            if (activated && !st->aa_peer_wifi_mac[0]) {
                refresh_aa_peer_wifi_mac(st, 0);
            }
            continue;
        }

        pthread_mutex_unlock(&g_dm_cb_lock);
        if (ev == OC_WEV_DISC) {
            drain_wired_side_effects(st, stop_fd);
            st->aa_peer_wifi_mac[0] = '\0';
            st->aa_peer_wifi_gen = 0u;
        }
    }
}

static void wdiag_snapshot(const oc_sup_state_t *st, oc_wdiag_snap_t *out) {
    pthread_mutex_lock(&g_wlock);
    out->wifi = g_wifi_active ? 1u : 0u;
    out->wired = g_wired_active ? 1u : 0u;
    out->bt_ready = g_wifi_bt_ready ? 1u : 0u;
    out->add_held = st ? (sup_bt_add_held(st) ? 1u : 0u) : (g_bt_add_held ? 1u : 0u);
    pthread_mutex_unlock(&g_wlock);

    out->cp_add_lock = (st && st->carplay_add_locked) ? 1u : 0u;
    out->cp_yield = (st && st->carplay_yield_active) ? 1u : 0u;
    out->cp_usb_yield = (st && st->carplay_usb_yield_active) ? 1u : 0u;
    out->man_disc = (st && st->manual_disconnect_active) ? 1u : 0u;
    out->a2dp_blk = (st && st->a2dp_blocked) ? 1u : 0u;
    /* prewarm state: 0 = idle, 1 = AP start requested, 2 = AP creds pushed. */
    out->prewarm = (st && st->ap_prewarm_pushed) ? 2u
                 : ((st && st->ap_prewarm_started) ? 1u : 0u);

    out->lock_add = __atomic_load_n(&g_wdiag_lock_add, __ATOMIC_RELAXED);
    out->unlock_add = __atomic_load_n(&g_wdiag_unlock_add, __ATOMIC_RELAXED);
    out->wdev_1 = __atomic_load_n(&g_wdiag_wdev_1, __ATOMIC_RELAXED);
    out->wdev_2 = __atomic_load_n(&g_wdiag_wdev_2, __ATOMIC_RELAXED);
    out->wdev_3 = __atomic_load_n(&g_wdiag_wdev_3, __ATOMIC_RELAXED);
    out->wdev_4 = __atomic_load_n(&g_wdiag_wdev_4, __ATOMIC_RELAXED);
    out->cdrp_1 = __atomic_load_n(&g_wdiag_cdrp_1, __ATOMIC_RELAXED);
    out->cdrp_0 = __atomic_load_n(&g_wdiag_cdrp_0, __ATOMIC_RELAXED);
    out->ctl_conn = __atomic_load_n(&g_wdiag_ctl_conn, __ATOMIC_RELAXED);
    out->ctl_disc = __atomic_load_n(&g_wdiag_ctl_disc, __ATOMIC_RELAXED);
    out->deauth = __atomic_load_n(&g_wdiag_deauth, __ATOMIC_RELAXED);
    out->add_match_fail = __atomic_load_n(&g_wdiag_add_match_fail, __ATOMIC_RELAXED);
}

static int wdiag_state_differs(const oc_wdiag_snap_t *a, const oc_wdiag_snap_t *b) {
    return a->wifi != b->wifi || a->wired != b->wired || a->bt_ready != b->bt_ready ||
           a->add_held != b->add_held || a->cp_add_lock != b->cp_add_lock ||
           a->cp_yield != b->cp_yield || a->cp_usb_yield != b->cp_usb_yield ||
           a->man_disc != b->man_disc || a->a2dp_blk != b->a2dp_blk ||
           a->prewarm != b->prewarm ||
           (a->add_match_fail == 0u && b->add_match_fail > 0u);
}

static int wdiag_counters_differ(const oc_wdiag_snap_t *a, const oc_wdiag_snap_t *b) {
    return a->lock_add != b->lock_add || a->unlock_add != b->unlock_add ||
           a->wdev_1 != b->wdev_1 || a->wdev_2 != b->wdev_2 ||
           a->wdev_3 != b->wdev_3 || a->wdev_4 != b->wdev_4 ||
           a->cdrp_1 != b->cdrp_1 || a->cdrp_0 != b->cdrp_0 ||
           a->ctl_conn != b->ctl_conn || a->ctl_disc != b->ctl_disc ||
           a->deauth != b->deauth || a->add_match_fail != b->add_match_fail;
}

/* A17: when the last wired AA phone detaches while a paired HFP peer is still
 * connected (and neither manual-disconnect hold nor CarPlay is active), arm
 * outbound WPP RFCOMM after a 1.5 s USB-teardown settle delay. Runs once per
 * supervisor iteration after D-Bus/wake/prewarm/timer processing so it never
 * calls synchronous D-Bus RPCs on stale state or leaves libdbus undrained. */
static void maybe_rearm_after_wired_detach(oc_sup_state_t *st, void **conn_io,
                                           int *dbus_fd_io, int stop_fd) {
    if (!__atomic_exchange_n(&g_wired_detached_rearm, 0, __ATOMIC_ACQ_REL)) return;
    if (wstop_requested(stop_fd)) return;

    st->has_last_spp = 0;
    expire_timers(st, now_ms());

    pthread_mutex_lock(&g_wlock);
    int busy = g_wired_active || g_wifi_active;
    pthread_mutex_unlock(&g_wlock);
    if (busy || st->manual_disconnect_active || st->carplay_add_locked ||
        sup_any_yield_active(st) || dbus_queue_has_pending_yield(st, 0) ||
        st->pty_fd >= 0 || !st->has_peer || (st->peer_profiles & 1u) == 0u ||
        !st->peer_str[0]) {
        return;
    }

    int cp_live = sup_carplay_live_active(*conn_io);
    if (wstop_requested(stop_fd)) return;

    /* Drain any BDS/CarPlay signals buffered in libdbus during the synchronous
     * GetConnectDeviceInfo RPC before deciding or re-entering poll(). */
    drain_dbus_signals(st, conn_io, dbus_fd_io, stop_fd, 0);
    if (wstop_requested(stop_fd)) return;
    sync_a2dp_and_drain(st, conn_io, dbus_fd_io, stop_fd);
    if (wstop_requested(stop_fd)) return;
    flush_pending_wired(st);
    if (wstop_requested(stop_fd)) return;
    drain_wired_side_effects(st, stop_fd);
    if (wstop_requested(stop_fd)) return;

    if (cp_live) return;

    pthread_mutex_lock(&g_wlock);
    busy = g_wired_active || g_wifi_active;
    pthread_mutex_unlock(&g_wlock);
    if (busy || st->manual_disconnect_active || st->carplay_add_locked ||
        sup_any_yield_active(st) || dbus_queue_has_pending_yield(st, 0) ||
        st->pty_fd >= 0 || !st->has_peer || (st->peer_profiles & 1u) == 0u ||
        !st->peer_str[0]) {
        return;
    }

    st->connect_tries = 2;
    st->connect_at_ms = now_ms() + OC_WIRED_DETACH_REARM_MS;
}

static void *wireless_supervisor_main(void *arg) {
    const oc_sup_args_t *sa = (const oc_sup_args_t *)arg;
    int stop_fd = sa ? sa->stop_fd : -1;
    int wake_fd = sa ? sa->wake_fd : -1;
    if (stop_fd < 0 || wake_fd < 0) return NULL;

    oc_sup_state_t st;
    oc_aa_zero(&st, sizeof(st));
    st.pty_fd = -1;
    __atomic_store_n(&g_wired_seen_clear_manual, 0, __ATOMIC_RELEASE);
    __atomic_store_n(&g_wired_detached_rearm, 0, __ATOMIC_RELEASE);
    __atomic_store_n(&g_pending_wifi_deauth_gen, 0u, __ATOMIC_RELEASE);
    pthread_mutex_lock(&g_wlock);
    st.bt_add_need_unlock = g_bt_add_unlock_pending;
    g_bt_add_held = st.bt_add_need_unlock ? 1 : 0;
    pthread_mutex_unlock(&g_wlock);

    oc_wdiag_snap_t diag_prev;
    oc_aa_zero(&diag_prev, sizeof(diag_prev));
    int diag_written = 0;
    int diag_dirty = 0;
    uint32_t diag_last_ms = 0u;

    void *conn = NULL;
    int dbus_fd = -1;

    while (!wstop_requested(stop_fd)) {
        if (!conn) {
            conn = sup_dbus_open(1, &dbus_fd, st.dbus_unique_name);
            if (conn) {
                st.a2dp_filter_acks = 0u;
                if (st.a2dp_blocked) st.a2dp_need_reapply = 1;
                if (!st.carplay_add_locked && (st.bt_add_locked || st.bt_add_maybe_locked)) {
                    st.bt_add_need_reapply = 1;
                    st.bt_add_cooldown_armed = 0;
                }
            }
        } else if (!sup_dbus_is_connected(conn, &dbus_fd)) {
            sup_dbus_close(&conn, &dbus_fd, st.dbus_unique_name);
        }

        drain_wired_side_effects(&st, stop_fd);
        if (wstop_requested(stop_fd)) break;
        drain_dbus_signals(&st, &conn, &dbus_fd, stop_fd, 0);
        if (wstop_requested(stop_fd)) break;
        drain_wired_side_effects(&st, stop_fd);
        sync_a2dp_and_drain(&st, &conn, &dbus_fd, stop_fd);
        if (wstop_requested(stop_fd)) break;
        flush_pending_wired(&st);
        if (wstop_requested(stop_fd)) break;
        drain_wired_side_effects(&st, stop_fd);
        handle_wake_events(&st, &conn, &dbus_fd, stop_fd);
        if (wstop_requested(stop_fd)) break;
        drain_wired_side_effects(&st, stop_fd);
        drain_dbus_signals(&st, &conn, &dbus_fd, stop_fd, 0);
        if (wstop_requested(stop_fd)) break;
        drain_wired_side_effects(&st, stop_fd);
        sync_a2dp_and_drain(&st, &conn, &dbus_fd, stop_fd);
        if (wstop_requested(stop_fd)) break;
        flush_pending_wired(&st);
        if (wstop_requested(stop_fd)) break;
        if (maybe_prewarm_ap(&st, conn, stop_fd)) {
            if (wstop_requested(stop_fd)) break;
            /* Drain any BDS/CarPlay signals buffered in libdbus during the
             * synchronous pre-warm D-Bus round-trips before entering poll(). */
            drain_dbus_signals(&st, &conn, &dbus_fd, stop_fd, 0);
            if (wstop_requested(stop_fd)) break;
            sync_a2dp_and_drain(&st, &conn, &dbus_fd, stop_fd);
            if (wstop_requested(stop_fd)) break;
            flush_pending_wired(&st);
        }
        if (wstop_requested(stop_fd)) break;
        maybe_rearm_after_wired_detach(&st, &conn, &dbus_fd, stop_fd);
        if (wstop_requested(stop_fd)) break;
        maybe_send_outbound_connect(&st, conn);

        {
            oc_wdiag_snap_t diag_cur;
            wdiag_snapshot(&st, &diag_cur);
            int st_chg = !diag_written || wdiag_state_differs(&diag_prev, &diag_cur);
            int cnt_chg = wdiag_counters_differ(&diag_prev, &diag_cur);
            if (st_chg || cnt_chg || diag_dirty) {
                uint32_t dnow = wdiag_now_ms();
                if (st_chg ||
                    (int32_t)(dnow - diag_last_ms) >= (int32_t)OC_AA_WIRELESS_DIAG_THROTTLE_MS) {
                    wireless_diag_write_snap(&diag_cur, dnow);
                    oc_aa_copy(&diag_prev, &diag_cur, sizeof(diag_prev));
                    diag_written = 1;
                    diag_dirty = 0;
                    diag_last_ms = dnow;
                } else {
                    diag_dirty = 1;
                }
            }
        }

        oc_wpollfd_t pfds[4];
        unsigned long nfds = 0;
        pfds[nfds].fd = stop_fd;
        pfds[nfds].events = OC_POLLIN;
        pfds[nfds].revents = 0;
        ++nfds;

        pfds[nfds].fd = wake_fd;
        pfds[nfds].events = OC_POLLIN;
        pfds[nfds].revents = 0;
        ++nfds;

        int dbus_idx = -1;
        if (dbus_fd >= 0) {
            dbus_idx = (int)nfds;
            pfds[nfds].fd = dbus_fd;
            pfds[nfds].events = OC_POLLIN;
            pfds[nfds].revents = 0;
            ++nfds;
        }

        int pty_idx = -1;
        if (st.pty_fd >= 0) {
            pty_idx = (int)nfds;
            pfds[nfds].fd = st.pty_fd;
            pfds[nfds].events = OC_POLLIN;
            pfds[nfds].revents = 0;
            ++nfds;
        }

        int timeout_ms = 500;
        if (st.dbus_q_count > 0u) {
            timeout_ms = 0;
        }
        if (st.has_peer && st.connect_tries > 0 && st.pty_fd < 0) {
            uint32_t now = now_ms();
            int32_t diff = (int32_t)(st.connect_at_ms - now);
            if (diff <= 0) timeout_ms = 0;
            else if (diff < timeout_ms) timeout_ms = (int)diff;
        }
        if (dbus_fd >= 0 && st.a2dp_blocked && st.a2dp_need_reapply && st.a2dp_cooldown_armed) {
            uint32_t now = now_ms();
            int32_t diff = (int32_t)(st.a2dp_reapply_ms - now);
            if (diff <= 0) timeout_ms = 0;
            else if (diff < timeout_ms) timeout_ms = (int)diff;
        }
        if (dbus_fd >= 0 && st.bt_add_locked && st.bt_add_need_reapply &&
            st.bt_add_cooldown_armed) {
            uint32_t now = now_ms();
            int32_t diff = (int32_t)(st.bt_add_reapply_ms - now);
            if (diff <= 0) timeout_ms = 0;
            else if (diff < timeout_ms) timeout_ms = (int)diff;
        }
        if (st.a2dp_preblock_active) {
            uint32_t now = now_ms();
            int32_t diff = (int32_t)(st.a2dp_preblock_until_ms - now);
            if (diff <= 0) timeout_ms = 0;
            else if (diff < timeout_ms) timeout_ms = (int)diff;
        }
        if (st.carplay_yield_active) {
            uint32_t now = now_ms();
            int32_t diff = (int32_t)(st.carplay_yield_until_ms - now);
            if (diff <= 0) timeout_ms = 0;
            else if (diff < timeout_ms) timeout_ms = (int)diff;
        }
        if (st.carplay_usb_yield_active) {
            uint32_t now = now_ms();
            int32_t diff = (int32_t)(st.carplay_usb_yield_until_ms - now);
            if (diff <= 0) timeout_ms = 0;
            else if (diff < timeout_ms) timeout_ms = (int)diff;
        }
        if (dbus_fd >= 0 && !st.ap_prewarm_done && !st.pushed_ap.ready && st.pty_fd < 0 &&
            st.ap_prewarm_armed) {
            uint32_t now = now_ms();
            int32_t diff = (int32_t)(st.ap_prewarm_at_ms - now);
            if (diff <= 0) timeout_ms = 0;
            else if (diff < timeout_ms) timeout_ms = (int)diff;
        }
        if (diag_dirty) {
            int32_t rem = (int32_t)(diag_last_ms + (uint32_t)OC_AA_WIRELESS_DIAG_THROTTLE_MS -
                                    wdiag_now_ms());
            if (rem <= 0) timeout_ms = 0;
            else if (rem < timeout_ms) timeout_ms = (int)rem;
        }

        int pr = poll(pfds, nfds, timeout_ms);
        if (pr < 0) {
            if (OC_ERRNO == OC_EINTR) continue;
            break;
        }
        /* Always drain queued D-Bus signals before stop/wake so a queued stock
         * CarPlay LockAddSignal is observed before AA decides to unlock. */
        if (dbus_idx >= 0 && (pfds[dbus_idx].revents & OC_WPOLL_STOP)) {
            int stop_now = (pfds[0].revents & OC_WPOLL_STOP) ? 1 : 0;
            if (!stop_now) drain_wired_side_effects(&st, stop_fd);
            if (pfds[dbus_idx].revents & OC_POLLNVAL) {
                sup_dbus_close(&conn, &dbus_fd, st.dbus_unique_name);
            } else {
                drain_dbus_signals(&st, &conn, &dbus_fd, stop_fd, stop_now);
            }
        }
        if (pfds[0].revents & OC_WPOLL_STOP) break;
        if (pfds[1].revents & OC_POLLIN) {
            drain_fd(wake_fd);
            drain_wired_side_effects(&st, stop_fd);
            if (wstop_requested(stop_fd)) break;
            drain_dbus_signals(&st, &conn, &dbus_fd, stop_fd, 0);
            if (wstop_requested(stop_fd)) break;
            drain_wired_side_effects(&st, stop_fd);
            sync_a2dp_and_drain(&st, &conn, &dbus_fd, stop_fd);
            if (wstop_requested(stop_fd)) break;
            flush_pending_wired(&st);
            if (wstop_requested(stop_fd)) break;
            drain_wired_side_effects(&st, stop_fd);
            handle_wake_events(&st, &conn, &dbus_fd, stop_fd);
            if (wstop_requested(stop_fd)) break;
            drain_wired_side_effects(&st, stop_fd);
            drain_dbus_signals(&st, &conn, &dbus_fd, stop_fd, 0);
            if (wstop_requested(stop_fd)) break;
            drain_wired_side_effects(&st, stop_fd);
            sync_a2dp_and_drain(&st, &conn, &dbus_fd, stop_fd);
            if (wstop_requested(stop_fd)) break;
            flush_pending_wired(&st);
        }
        if (pty_idx >= 0 && (pfds[pty_idx].revents & OC_WPOLL_STOP)) {
            if (pfds[pty_idx].revents & OC_POLLNVAL) {
                st.pty_fd = -1;
                st.rx_len = 0;
            } else {
                pump_pty_rx(&st, stop_fd);
            }
        }
    }

    close_pty(&st);
    drain_dbus_signals(&st, &conn, &dbus_fd, stop_fd, 1);
    if (conn && !sup_dbus_is_connected(conn, NULL)) {
        sup_dbus_close(&conn, &dbus_fd, st.dbus_unique_name);
    }
    if (!conn && st.a2dp_blocked) {
        conn = sup_dbus_open(0, &dbus_fd, st.dbus_unique_name);
    }
    if (st.a2dp_blocked) {
        (void)send_bds_a2dp_filter(conn, NULL, 0);
        st.a2dp_blocked = 0;
    }
    drain_dbus_signals(&st, &conn, &dbus_fd, stop_fd, 1);
    if (sup_bt_add_held(&st)) {
        int unlocked = (conn != NULL) ? (send_bca_add_lock(conn, 0) == 1) : 0;
        if (!unlocked) {
            /* Drain any CarPlay LockAddSignal that arrived on the subscribed
             * connection during the failed attempt before closing & retrying. */
            if (conn) {
                drain_dbus_signals(&st, &conn, &dbus_fd, stop_fd, 1);
            }
            if (st.carplay_add_locked) {
                unlocked = 1;
            } else {
                sup_dbus_close(&conn, &dbus_fd, st.dbus_unique_name);
                conn = sup_dbus_open(0, &dbus_fd, st.dbus_unique_name);
                if (conn) unlocked = (send_bca_add_lock(conn, 0) == 1);
            }
        }
        st.bt_add_locked = 0;
        st.bt_add_maybe_locked = 0;
        st.bt_add_need_unlock = unlocked ? 0 : 1;
        pthread_mutex_lock(&g_wlock);
        g_bt_add_held = unlocked ? 0 : 1;
        g_bt_add_unlock_pending = unlocked ? 0 : 1;
        pthread_mutex_unlock(&g_wlock);
    } else {
        st.bt_add_locked = 0;
        st.bt_add_maybe_locked = 0;
        st.bt_add_need_unlock = 0;
        pthread_mutex_lock(&g_wlock);
        g_bt_add_held = 0;
        g_bt_add_unlock_pending = 0;
        pthread_mutex_unlock(&g_wlock);
    }
    flush_pending_wired(&st);
    sup_dbus_close(&conn, &dbus_fd, st.dbus_unique_name);
    {
        oc_wdiag_snap_t diag_final;
        wdiag_snapshot(&st, &diag_final);
        wireless_diag_write_snap(&diag_final, wdiag_now_ms());
    }
    return NULL;
}

/* Caller must hold g_sup_life_lock. */
static void start_supervisor_life_locked(void) {
    if (g_sup_alive) return;
    int sp[2] = {-1, -1};
    int wp[2] = {-1, -1};
    if (pipe(sp) != 0) return;
    if (pipe(wp) != 0) {
        close(sp[0]);
        close(sp[1]);
        return;
    }
    (void)fcntl(sp[0], OC_F_SETFD, OC_FD_CLOEXEC);
    (void)fcntl(sp[1], OC_F_SETFD, OC_FD_CLOEXEC);
    (void)fcntl(wp[0], OC_F_SETFD, OC_FD_CLOEXEC);
    (void)fcntl(wp[1], OC_F_SETFD, OC_FD_CLOEXEC);
    int fl = fcntl(wp[0], OC_F_GETFL, 0);
    if (fl >= 0) (void)fcntl(wp[0], OC_F_SETFL, fl | OC_O_NONBLOCK);
    fl = fcntl(wp[1], OC_F_GETFL, 0);
    if (fl >= 0) (void)fcntl(wp[1], OC_F_SETFL, fl | OC_O_NONBLOCK);

    pthread_mutex_lock(&g_wlock);
    g_wstop_pipe[0] = sp[0];
    g_wstop_pipe[1] = sp[1];
    g_wake_pipe[0] = wp[0];
    g_wake_pipe[1] = wp[1];
    g_sup_args.stop_fd = sp[0];
    g_sup_args.wake_fd = wp[0];
    pthread_mutex_unlock(&g_wlock);

    if (pthread_create(&g_sup_thread, NULL, wireless_supervisor_main, &g_sup_args) != 0) {
        pthread_mutex_lock(&g_wlock);
        g_wstop_pipe[0] = g_wstop_pipe[1] = -1;
        g_wake_pipe[0] = g_wake_pipe[1] = -1;
        g_sup_args.stop_fd = g_sup_args.wake_fd = -1;
        pthread_mutex_unlock(&g_wlock);
        close(sp[0]);
        close(sp[1]);
        close(wp[0]);
        close(wp[1]);
        return;
    }
    pthread_mutex_lock(&g_wlock);
    g_sup_alive = 1;
    pthread_mutex_unlock(&g_wlock);
}

#ifdef OC_AA_WIRELESS_HOST_TEST
int oc_test_stop_pipe_ready(void) {
    pthread_mutex_lock(&g_wlock);
    int fd = g_sup_args.stop_fd;
    pthread_mutex_unlock(&g_wlock);
    return (fd >= 0) ? wstop_requested(fd) : 0;
}
#endif

/* Caller must hold g_sup_life_lock. */
static void stop_supervisor_life_locked(void) {
    oc_wthread_t tid = 0;
    int alive = 0;
    int sr = -1, sw = -1, wr = -1, ww = -1;

    pthread_mutex_lock(&g_wlock);
    if (g_sup_alive) {
        alive = 1;
        tid = g_sup_thread;
        sr = g_wstop_pipe[0];
        sw = g_wstop_pipe[1];
        wr = g_wake_pipe[0];
        ww = g_wake_pipe[1];
        g_sup_alive = 0;
        g_wstop_pipe[0] = g_wstop_pipe[1] = -1;
        g_wake_pipe[0] = g_wake_pipe[1] = -1;
    }
    g_aap_handle = NULL;
    g_tcp_connected = 0;
    g_wifi_active = 0;
    g_wifi_pending_start = 0;
    g_wifi_eligible = 0;
    g_wifi_bt_ready = 0;
    ++g_wifi_gen;
    g_pending_ev = OC_WEV_NONE;
    pthread_mutex_unlock(&g_wlock);

    if (alive) {
        char b = 1;
        for (int tries = 0; tries < 8; ++tries) {
            oc_wssize_t w = write(sw, &b, 1);
            if (w == 1 || (w < 0 && OC_ERRNO != OC_EINTR)) break;
        }
        close(sw);
        (void)pthread_join(tid, NULL);
        close(sr);
        close(wr);
        close(ww);
    }
    pthread_mutex_lock(&g_wlock);
    g_bt_add_held = g_bt_add_unlock_pending ? 1 : 0;
    pthread_mutex_unlock(&g_wlock);
}

/* ---------- Callback wrappers & internal hooks from touch.c ---------- */
static void oc_session_status_wrap(void *ctx, const uint32_t *info) {
    ensure_wsync();
    pthread_mutex_lock(&g_wlock);
    oc_session_status_cb_t orig = g_orig_status_cb;
    pthread_mutex_unlock(&g_wlock);

    if (info && info[0] == OC_AAP_STATUS_TCP_CONN) {
        pthread_mutex_lock(&g_wlock);
        g_tcp_connected = 1;
        g_wifi_eligible = 0;
        g_wifi_bt_ready = 0;
        ++g_wifi_gen;
        if (g_pending_ev == OC_WEV_DISC) {
            g_pending_ev = OC_WEV_RECONN;
        } else {
            g_pending_ev = OC_WEV_CONN;
        }
        wake_supervisor_locked();
        pthread_mutex_unlock(&g_wlock);
        return;
    }

    if (orig) orig(ctx, info);

    if (info && info[0] == OC_AAP_STATUS_DISCONNECTED) {
        pthread_mutex_lock(&g_wlock);
        g_tcp_connected = 0;
        g_wifi_eligible = 0;
        g_wifi_bt_ready = 0;
        ++g_wifi_gen;
        if (g_wifi_active) {
            g_pending_ev = OC_WEV_DISC;
            wake_supervisor_locked();
        } else if (g_pending_ev == OC_WEV_CONN || g_pending_ev == OC_WEV_RECONN) {
            g_pending_ev = OC_WEV_NONE;
        }
        pthread_mutex_unlock(&g_wlock);
        oc_aa_hud_on_disconnect();
    }
}

static void wired_add_locked(void *h) {
    if (!h) return;
    for (uint32_t i = 0; i < g_wired_count; ++i) {
        if (g_wired_handles[i] == h) return;
    }
    if (g_wired_count < OC_MAX_WIRED_HANDLES) {
        g_wired_handles[g_wired_count++] = h;
    }
    g_wired_active = 1;
    __atomic_store_n(&g_wired_seen_clear_manual, 1, __ATOMIC_RELEASE);
}

static void wired_remove_locked(void *h) {
    if (!h) return;
    for (uint32_t i = 0; i < g_wired_count; ++i) {
        if (g_wired_handles[i] == h) {
            g_wired_handles[i] = g_wired_handles[g_wired_count - 1u];
            g_wired_handles[g_wired_count - 1u] = NULL;
            --g_wired_count;
            break;
        }
    }
    g_wired_active = (g_wired_count > 0u) ? 1 : 0;
}

static int wired_pending_has_locked(void *h) {
    for (uint32_t i = 0u; i < g_wired_pending_count; ++i) {
        if (g_wired_pending[i].handle == h) return 1;
    }
    return 0;
}

static int wired_pending_enqueue_locked(void *h, void *dm_handle, const void *dev_info,
                                        void *ctx) {
    if (!h || !dev_info) return 0;
    for (uint32_t i = 0u; i < g_wired_pending_count; ++i) {
        if (g_wired_pending[i].handle == h) {
            g_wired_pending[i].dm_handle = dm_handle;
            g_wired_pending[i].ctx = ctx;
            oc_aa_copy(g_wired_pending[i].dev_info, dev_info, sizeof(g_wired_pending[i].dev_info));
            return 1;
        }
    }
    if (g_wired_pending_count >= OC_MAX_WIRED_PENDING) return 0;
    oc_wired_pending_t *slot = &g_wired_pending[g_wired_pending_count++];
    slot->handle = h;
    slot->dm_handle = dm_handle;
    slot->ctx = ctx;
    oc_aa_copy(slot->dev_info, dev_info, sizeof(slot->dev_info));
    return 1;
}

static int wired_pending_cancel_locked(void *h) {
    for (uint32_t i = 0u; i < g_wired_pending_count; ++i) {
        if (g_wired_pending[i].handle == h) {
            for (uint32_t j = i + 1u; j < g_wired_pending_count; ++j) {
                oc_aa_copy(&g_wired_pending[j - 1u], &g_wired_pending[j],
                           sizeof(g_wired_pending[0]));
            }
            --g_wired_pending_count;
            return 1;
        }
    }
    return 0;
}

static void oc_dm_enabled_wrap(void *dm_handle, const void *dev_info, void *ctx) {
    ensure_wsync();
    void *real_h = NULL;
    if (dev_info) oc_aa_copy(&real_h, (const uint8_t *)dev_info + 0x04, sizeof(real_h));

    pthread_mutex_lock(&g_dm_cb_lock);

    oc_dm_enabled_cb_t en_cb = NULL;
    oc_dm_disabled_cb_t dis_cb = NULL;
    int had_wifi = 0;
    int deferred = 0;

    pthread_mutex_lock(&g_wlock);
    en_cb = g_dm_enabled_cb;
    dis_cb = g_dm_disabled_cb;
    if (real_h && real_h != OC_WIFI_DEV_HANDLE) {
        __atomic_store_n(&g_wired_detached_rearm, 0, __ATOMIC_RELEASE);
        wired_add_locked(real_h);
        had_wifi = g_wifi_active;
        if (had_wifi && g_wifi_session_id != 0u) {
            __atomic_store_n(&g_pending_wifi_deauth_gen, g_wifi_session_id, __ATOMIC_RELEASE);
        }
        g_wifi_active = 0;
        g_wifi_pending_start = 0;
        g_wifi_eligible = 0;
        g_wifi_bt_ready = 0;
        ++g_wifi_gen;
        g_pending_ev = OC_WEV_NONE;
        if (en_cb && ((g_bt_add_held || g_bt_add_unlock_pending) || g_wired_pending_count > 0u)) {
            deferred = wired_pending_enqueue_locked(real_h, dm_handle, dev_info, ctx);
        }
        /* Always wake supervisor on wired attach so any active WPP A2DP
         * preblock clears immediately without waiting for the 500 ms poll. */
        wake_supervisor_locked();
    }
    pthread_mutex_unlock(&g_wlock);

    if (had_wifi && dis_cb && dm_handle) {
        uint8_t detach[8];
        oc_aa_zero(detach, sizeof(detach));
        dis_cb(dm_handle, g_wifi_dev_info, detach, ctx);
    }
    if (!deferred) {
        if (en_cb) en_cb(dm_handle, dev_info, ctx);
        pthread_mutex_unlock(&g_dm_cb_lock);
        return;
    }

    /* Release g_dm_cb_lock so the supervisor can unlock jciBCA and deliver
     * en_cb strictly under g_dm_cb_lock (or oc_dm_disabled_wrap can cancel it
     * cleanly if the USB phone detaches first). Wait up to 500 ms so normal
     * attaches complete synchronously, without ever forwarding en_cb while
     * AA's ADD lock is still held. */
    pthread_mutex_unlock(&g_dm_cb_lock);
    uint32_t deadline = now_ms() + 500u;
    for (int i = 0; i < 100; ++i) {
        pthread_mutex_lock(&g_wlock);
        int still_pending = wired_pending_has_locked(real_h) && g_sup_alive;
        pthread_mutex_unlock(&g_wlock);
        if (!still_pending || time_reached(now_ms(), deadline)) break;
        (void)poll(NULL, 0, 5);
    }
}

static void oc_dm_disabled_wrap(void *dm_handle, const void *dev_info,
                                const void *detach_cause, void *ctx) {
    ensure_wsync();
    void *real_h = NULL;
    if (dev_info) oc_aa_copy(&real_h, (const uint8_t *)dev_info + 0x04, sizeof(real_h));

    pthread_mutex_lock(&g_dm_cb_lock);

    oc_dm_disabled_cb_t dis_cb = NULL;
    int canceled_pending = 0;
    pthread_mutex_lock(&g_wlock);
    dis_cb = g_dm_disabled_cb;
    if (real_h && real_h != OC_WIFI_DEV_HANDLE) {
        int was_wired = g_wired_active;
        wired_remove_locked(real_h);
        canceled_pending = wired_pending_cancel_locked(real_h);
        if (was_wired && !g_wired_active) {
            __atomic_store_n(&g_wired_detached_rearm, 1, __ATOMIC_RELEASE);
            wake_supervisor_locked();
        }
    }
    pthread_mutex_unlock(&g_wlock);

    if (!canceled_pending && dis_cb) dis_cb(dm_handle, dev_info, detach_cause, ctx);

    pthread_mutex_unlock(&g_dm_cb_lock);
}

void *oc_aa_wireless_wrap_cbs(void *cbs, void *buf[OC_AAP_CBS_WORDS], void **prev_cb_out) {
    ensure_wsync();
    if (prev_cb_out) *prev_cb_out = NULL;
    if (!cbs || !wireless_enabled()) return cbs;
    oc_aa_copy(buf, cbs, OC_AAP_CBS_WORDS * sizeof(void *));
    pthread_mutex_lock(&g_wlock);
    if (prev_cb_out) *prev_cb_out = (void *)g_orig_status_cb;
    g_orig_status_cb = (oc_session_status_cb_t)buf[1];
    pthread_mutex_unlock(&g_wlock);
    buf[1] = (void *)oc_session_status_wrap;
    return buf;
}

void oc_aa_wireless_restore_cb(void *prev_cb) {
    ensure_wsync();
    if (!wireless_enabled()) return;
    pthread_mutex_lock(&g_wlock);
    g_orig_status_cb = (oc_session_status_cb_t)prev_cb;
    pthread_mutex_unlock(&g_wlock);
}

void oc_aa_wireless_after_create(void *handle) {
    ensure_wsync();
    if (!handle || !wireless_enabled()) return;
    pthread_mutex_lock(&g_sup_life_lock);
    stop_supervisor_life_locked();
    pthread_mutex_lock(&g_wlock);
    g_aap_handle = handle;
    pthread_mutex_unlock(&g_wlock);
    aa_transport_reset();
    start_supervisor_life_locked();
    pthread_mutex_unlock(&g_sup_life_lock);
}

void oc_aa_wireless_on_stop(void *handle) {
    ensure_wsync();
    if (!handle || !wireless_enabled()) return;
    int match = 0;
    pthread_mutex_lock(&g_wlock);
    if (g_aap_handle == handle) {
        match = 1;
        int was_locked = g_wifi_bt_ready || g_bt_add_held;
        g_wifi_pending_start = 0;
        g_wifi_eligible = 0;
        g_wifi_bt_ready = 0;
        ++g_wifi_gen;
        if (was_locked) {
            wake_supervisor_locked();
        }
    }
    pthread_mutex_unlock(&g_wlock);
    if (match) {
        aa_transport_mark_inactive();
    }
}

void oc_aa_wireless_before_destroy(void *handle) {
    ensure_wsync();
    if (!handle || !wireless_enabled()) return;
    pthread_mutex_lock(&g_sup_life_lock);
    pthread_mutex_lock(&g_wlock);
    int match = (g_aap_handle == handle);
    pthread_mutex_unlock(&g_wlock);
    if (match) {
        stop_supervisor_life_locked();
        aa_transport_mark_inactive();
    }
    pthread_mutex_unlock(&g_sup_life_lock);
}

/* ---------- Public interposed symbols for blmjciaapa.so ---------- */
__attribute__((visibility("default")))
int aap_start_session(void *handle, void *start_info) {
    ensure_wsync();
    oc_aap_start_fn fn = get_aap_start();
    if (!fn) return 0x103;
    int patched = 0;
    int track_transport = 0;
    uint32_t saved_transport = 0;
    uint32_t start_gen = 0;
    if (wireless_enabled() && handle && start_info) {
        int use_wifi = 0;
        pthread_mutex_lock(&g_wlock);
        if (handle == g_aap_handle) {
            track_transport = 1;
            if ((g_wifi_active || g_wifi_pending_start) && !g_wired_active) {
                use_wifi = 1;
                g_wifi_pending_start = 0;
                g_wifi_eligible = 1;
                g_wifi_bt_ready = 0;
                start_gen = ++g_wifi_gen;
            }
        }
        pthread_mutex_unlock(&g_wlock);
        if (use_wifi) {
            uint32_t transport = OC_AAP_TRANSPORT_WIFI;
            oc_aa_copy(&saved_transport, (const uint8_t *)start_info + 20, sizeof(saved_transport));
            oc_aa_copy((uint8_t *)start_info + 20, &transport, sizeof(transport));
            patched = 1;
        }
    }
    int rc = fn(handle, start_info);
    if (patched) {
        oc_aa_copy((uint8_t *)start_info + 20, &saved_transport, sizeof(saved_transport));
        if (rc != 0) {
            pthread_mutex_lock(&g_wlock);
            if (g_wifi_gen == start_gen) {
                g_wifi_eligible = 0;
                g_wifi_bt_ready = 0;
                ++g_wifi_gen;
            }
            pthread_mutex_unlock(&g_wlock);
        }
    }
    if (rc == 0 && track_transport) {
        aa_transport_set_active(patched ? OC_AA_TR_WIRELESS : OC_AA_TR_WIRED);
    }
    return rc;
}

__attribute__((visibility("default")))
int eDevMgrRegisterProcess(void **out_handle, uint32_t cap, void *cb_struct, void *ctx) {
    ensure_wsync();
    oc_dm_reg_fn fn = get_dm_register();
    if (!fn) return 0;
    if (!wireless_enabled() || cap != OC_DEVMGR_CAP_AA || !cb_struct) {
        return fn(out_handle, cap, cb_struct, ctx);
    }

    void *cb_local[5];
    void *tbl_local[3];
    oc_aa_copy(cb_local, cb_struct, sizeof(cb_local));
    void *orig_tbl = cb_local[3];
    if (!orig_tbl) return fn(out_handle, cap, cb_struct, ctx);
    oc_aa_copy(tbl_local, orig_tbl, sizeof(tbl_local));

    oc_dm_enabled_cb_t orig_en = (oc_dm_enabled_cb_t)tbl_local[0];
    oc_dm_disabled_cb_t orig_dis = (oc_dm_disabled_cb_t)tbl_local[1];

    pthread_mutex_lock(&g_wlock);
    oc_aa_copy(g_dm_cb_copy, cb_local, sizeof(g_dm_cb_copy));
    oc_aa_copy(g_dm_tbl_copy, tbl_local, sizeof(g_dm_tbl_copy));
    g_dm_tbl_copy[0] = (void *)oc_dm_enabled_wrap;
    g_dm_tbl_copy[1] = (void *)oc_dm_disabled_wrap;
    g_dm_cb_copy[3] = g_dm_tbl_copy;
    g_dm_enabled_cb = orig_en;
    g_dm_disabled_cb = orig_dis;
    g_dm_ctx = ctx;
    pthread_mutex_unlock(&g_wlock);

    int rc = fn(out_handle, cap, g_dm_cb_copy, ctx);
    if (rc == OC_DEVMGR_OK && out_handle) {
        pthread_mutex_lock(&g_wlock);
        g_dm_handle = *out_handle;
        pthread_mutex_unlock(&g_wlock);
    }
    return rc;
}

__attribute__((visibility("default")))
int eDevMgrGetDeviceSettings(void *dm_handle, void *dev_handle, uint32_t *settings) {
    ensure_wsync();
    if (wireless_enabled() && dev_handle == OC_WIFI_DEV_HANDLE && settings) {
        settings[0] = 1u;
        settings[1] = 0u;
        settings[2] = OC_DEVMGR_SETTINGS_KNOWN;
        return OC_DEVMGR_OK;
    }
    oc_dm_get_settings_fn fn = get_dm_settings();
    if (!fn) return 0;
    return fn(dm_handle, dev_handle, settings);
}

/*
 * Observe blmjciaapa.so's NotifyBTConnectionComplete signal creation (its sole
 * caller is the end of AapConnectionManager::ActivateAapSession at 0x79094,
 * after jciBCA sends BTPairingResult(true) and NotifyStatusMenuInfo(true) has
 * been emitted at 0x78fa0 when the menu icon was not already visible). Gating
 * LockAddSignal on this keeps jciBCA unlocked through the AA BT pairing
 * handshake so the Home screen Android Auto icon always appears.
 *
 * Serialization proof from 74.00.324A NA blmjciaapa.so: the binary constructs
 * one single CWorkThread<WorkersData> (0x62f4c), and all worker jobs including
 * DevMgrEnabledCapCb (0x72334 -> WReceiveDevMgrEnabledCap -> StartSession
 * 0x742b4 -> aap_start_session 0x8dc00), DevMgrDisabledCapCb, and
 * AAPA_BTPairingResult_svc (0x5b404 -> WReceivePairingResult ->
 * NotifyBtPairingResult 0x7c820 [m_state == 2 guard at +0xdc] ->
 * ActivateAapSession 0x78db4 -> NotifyBTConnectionComplete 0x79094) run
 * serially via Worker::PostWorker (0x6f4b0) on that single worker thread.
 * Snapshotting g_wifi_eligible and g_wifi_gen before forwarding additionally
 * fences any concurrent 0x0300 disconnect, wired preemption, or aap_stop_session.
 */
/*
 * Native Android Auto NoteOnUseData bypass (#300):
 * When /tmp/open-connect/feature/warning.on is present (independent of
 * aa-wireless.on so both wired and wireless AA benefit), intercepts
 * com.jci.aapa.MDModeDisplayFirstDialog(enable=true), suppresses the HMI
 * signal so Opera never flashes the disclaimer, and asynchronously calls
 * com.jci.aapa.MDSettingModeData(uint32 1) (AAPA_SelectMode_e = 1 = Agree /
 * Enable Android Auto; verified at blmjciaapa.so 0x7d540) on
 * /tmp/dbus_hmi_socket. Cancel signals (enable=false) pass through untouched.
 */
static int aa_warning_enabled(void) {
#ifdef OC_AA_WIRELESS_HOST_TEST
    extern int mock_aa_warning_enabled(void);
    return mock_aa_warning_enabled() ? 1 : 0;
#else
    static int cached;
    int v = __atomic_load_n(&cached, __ATOMIC_ACQUIRE);
    if (v != 0) return v > 0 ? 1 : 0;
    static const char kWarnFlag[] = "/tmp/open-connect/feature/warning.on";
    int fd = open(kWarnFlag, OC_O_RDONLY | OC_O_CLOEXEC, 0);
    if (fd >= 0) {
        close(fd);
        __atomic_store_n(&cached, 1, __ATOMIC_RELEASE);
        return 1;
    }
    __atomic_store_n(&cached, -1, __ATOMIC_RELEASE);
    return 0;
#endif
}

typedef struct {
    int used;
    int has_enable;
    int enable;
    oc_wthread_t tid;
    void *sig;
} oc_aa_dlg_slot_t;

#define OC_AA_DLG_SLOTS 4
static int g_aa_dlg_active;
#ifndef OC_AA_WIRELESS_HOST_TEST
static int g_aa_agree_inflight;
#endif
static oc_aa_dlg_slot_t g_aa_dlg_slots[OC_AA_DLG_SLOTS];

static void aa_dlg_track(void *sig) {
    ensure_wsync();
    oc_wthread_t self = pthread_self();
    pthread_mutex_lock(&g_wlock);
    int free_idx = -1;
    for (int i = 0; i < OC_AA_DLG_SLOTS; ++i) {
        if (g_aa_dlg_slots[i].used && pthread_equal(g_aa_dlg_slots[i].tid, self)) {
            g_aa_dlg_slots[i].sig = sig;
            g_aa_dlg_slots[i].has_enable = 0;
            g_aa_dlg_slots[i].enable = 0;
            pthread_mutex_unlock(&g_wlock);
            return;
        }
        if (!g_aa_dlg_slots[i].used && free_idx < 0) free_idx = i;
    }
    if (free_idx >= 0) {
        g_aa_dlg_slots[free_idx].used = 1;
        g_aa_dlg_slots[free_idx].has_enable = 0;
        g_aa_dlg_slots[free_idx].enable = 0;
        g_aa_dlg_slots[free_idx].tid = self;
        g_aa_dlg_slots[free_idx].sig = sig;
        __atomic_add_fetch(&g_aa_dlg_active, 1, __ATOMIC_RELEASE);
    }
    pthread_mutex_unlock(&g_wlock);
}

/* Note: AAPA_MDModeDisplayFirstDialog (blmjciaapa.so 0x58ea8) passes
 * JCIDBUS_signal_type(sig) rather than sig itself to JCIDBUS_add_boolean_param,
 * so correlation uses the emitting thread ID (cleared on send/free). */
static void aa_dlg_record_bool(int val) {
    if (__atomic_load_n(&g_aa_dlg_active, __ATOMIC_ACQUIRE) == 0) return;
    oc_wthread_t self = pthread_self();
    pthread_mutex_lock(&g_wlock);
    for (int i = 0; i < OC_AA_DLG_SLOTS; ++i) {
        if (g_aa_dlg_slots[i].used && !g_aa_dlg_slots[i].has_enable &&
            pthread_equal(g_aa_dlg_slots[i].tid, self)) {
            g_aa_dlg_slots[i].enable = val ? 1 : 0;
            g_aa_dlg_slots[i].has_enable = 1;
            break;
        }
    }
    pthread_mutex_unlock(&g_wlock);
}

static int aa_dlg_take(void *sig, int *enable_out) {
    if (!sig || __atomic_load_n(&g_aa_dlg_active, __ATOMIC_ACQUIRE) == 0) return 0;
    int found = 0;
    pthread_mutex_lock(&g_wlock);
    for (int i = 0; i < OC_AA_DLG_SLOTS; ++i) {
        if (g_aa_dlg_slots[i].used && g_aa_dlg_slots[i].sig == sig) {
            if (g_aa_dlg_slots[i].has_enable) {
                found = 1;
                if (enable_out) *enable_out = g_aa_dlg_slots[i].enable;
            }
            g_aa_dlg_slots[i].used = 0;
            g_aa_dlg_slots[i].sig = NULL;
            g_aa_dlg_slots[i].has_enable = 0;
            g_aa_dlg_slots[i].enable = 0;
            __atomic_sub_fetch(&g_aa_dlg_active, 1, __ATOMIC_RELEASE);
            break;
        }
    }
    pthread_mutex_unlock(&g_wlock);
    return found;
}

static void aa_dlg_drop(void *sig) {
    if (!sig || __atomic_load_n(&g_aa_dlg_active, __ATOMIC_ACQUIRE) == 0) return;
    pthread_mutex_lock(&g_wlock);
    for (int i = 0; i < OC_AA_DLG_SLOTS; ++i) {
        if (g_aa_dlg_slots[i].used && g_aa_dlg_slots[i].sig == sig) {
            g_aa_dlg_slots[i].used = 0;
            g_aa_dlg_slots[i].sig = NULL;
            g_aa_dlg_slots[i].has_enable = 0;
            g_aa_dlg_slots[i].enable = 0;
            __atomic_sub_fetch(&g_aa_dlg_active, 1, __ATOMIC_RELEASE);
            break;
        }
    }
    pthread_mutex_unlock(&g_wlock);
}

#ifndef OC_AA_WIRELESS_HOST_TEST
static int aa_send_agree_once(void) {
    static const char kHmiBus[] = "unix:path=/tmp/dbus_hmi_socket";
    static const char kDest[] = "com.jci.aapa";
    static const char kPath[] = "/com/jci/aapa";
    static const char kMethod[] = "MDSettingModeData";

    oc_dbus_error_t err;
    dbus_error_init(&err);
    DBusConnection *conn = dbus_connection_open_private(kHmiBus, &err);
    if (!conn || dbus_error_is_set(&err)) {
        dbus_error_free(&err);
        if (conn) {
            dbus_connection_close(conn);
            dbus_connection_unref(conn);
        }
        return 0;
    }
    dbus_error_free(&err);

    int ok = 0;
    char unique[64];
    if (dbus_call_hello(conn, 1000, unique)) {
        DBusMessage *msg = dbus_message_new_method_call(kDest, kPath, kDest, kMethod);
        if (msg) {
            /* AAPA_SelectMode_e = 1 = Agree / Enable Android Auto (2 = Disagree/MTP). */
            uint32_t agree_mode = 1u;
            oc_dbus_iter_t it;
            dbus_message_iter_init_append(msg, &it);
            if (dbus_message_iter_append_basic(&it, OC_DBUS_TYPE_UINT32, &agree_mode)) {
                DBusMessage *rep = dbus_send_reply_bounded(conn, msg, 1500);
                if (rep) {
                    dbus_message_unref(rep);
                    ok = 1;
                }
            }
            dbus_message_unref(msg);
        }
    }

    dbus_connection_close(conn);
    dbus_connection_unref(conn);
    return ok;
}

static void *aa_agree_thread(void *arg) {
    (void)arg;
    /* Let AapConnectionManager::{SelectConnectMode,NotifyDriveLevel}
     * (blmjciaapa.so 0x74c04, 0x7cfe4) finish writing m_firstDialogState = 2
     * after AAPA_MDModeDisplayFirstDialog returns before MDSettingModeData(1)
     * arrives on /tmp/dbus_hmi_socket. */
    (void)poll(NULL, 0, 20);
    for (int attempt = 0; attempt < 3; ++attempt) {
        if (aa_send_agree_once()) break;
        if (attempt < 2) (void)poll(NULL, 0, 50);
    }
    __atomic_store_n(&g_aa_agree_inflight, 0, __ATOMIC_RELEASE);
    return NULL;
}
#endif

static int aa_spawn_agree(void) {
#ifdef OC_AA_WIRELESS_HOST_TEST
    extern int mock_aa_send_agree(void);
    return mock_aa_send_agree() ? 1 : 0;
#else
    int expected = 0;
    if (!__atomic_compare_exchange_n(&g_aa_agree_inflight, &expected, 1, 0,
                                     __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
        return 1; /* Agree already in flight; suppress duplicate burst cleanly. */
    }
    oc_wattr_t attr;
    if (pthread_attr_init(&attr) != 0) {
        __atomic_store_n(&g_aa_agree_inflight, 0, __ATOMIC_RELEASE);
        return 0;
    }
    (void)pthread_attr_setdetachstate(&attr, OC_PTHREAD_CREATE_DETACHED);
    (void)pthread_attr_setstacksize(&attr, 65536u);
    oc_wthread_t tid = 0;
    int rc = pthread_create(&tid, &attr, aa_agree_thread, NULL);
    (void)pthread_attr_destroy(&attr);
    if (rc != 0) {
        __atomic_store_n(&g_aa_agree_inflight, 0, __ATOMIC_RELEASE);
        return 0;
    }
    return 1;
#endif
}

typedef int (*oc_jcidbus_add_bool_fn)(void *, int);
typedef int (*oc_jcidbus_sig_send_fn)(void *, void *);
typedef void (*oc_jcidbus_sig_free_fn)(void *);
#ifndef OC_AA_WIRELESS_HOST_TEST
static void *real_jcidbus_add_bool;
static void *real_jcidbus_sig_send;
static void *real_jcidbus_sig_free;
#endif

__attribute__((visibility("default")))
void *JCIDBUS_signal_create(const char *path, const char *iface, const char *name) {
    oc_jcidbus_sig_create_fn fn = get_jcidbus_sig_create();
    if (!fn) return NULL;
    static const char kAapaIface[] = "com.jci.aapa";
    int track_bt_done = 0;
    uint32_t gen_before = 0;
    if (wireless_enabled() && iface && name) {
        static const char kBtDone[] = "NotifyBTConnectionComplete";
        if (oc_aa_streq(iface, kAapaIface) && oc_aa_streq(name, kBtDone)) {
            ensure_wsync();
            pthread_mutex_lock(&g_wlock);
            if (g_wifi_active && g_wifi_eligible && !g_wired_active) {
                track_bt_done = 1;
                gen_before = g_wifi_gen;
            }
            pthread_mutex_unlock(&g_wlock);
        }
    }
    void *sig = fn(path, iface, name);
    if (sig && track_bt_done) {
        pthread_mutex_lock(&g_wlock);
        if (g_wifi_active && g_wifi_eligible && !g_wired_active && g_wifi_gen == gen_before) {
            g_wifi_bt_ready = 1;
            wake_supervisor_locked();
        }
        pthread_mutex_unlock(&g_wlock);
    }
    if (sig && aa_warning_enabled() && iface && name) {
        static const char kFirstDlg[] = "MDModeDisplayFirstDialog";
        if (oc_aa_streq(iface, kAapaIface) && oc_aa_streq(name, kFirstDlg)) {
            aa_dlg_track(sig);
        }
    }
    return sig;
}

__attribute__((visibility("default")))
int JCIDBUS_add_boolean_param(void *container, int val) {
    int rc;
#ifdef OC_AA_WIRELESS_HOST_TEST
    extern int mock_jcidbus_add_boolean_param(void *container, int val);
    rc = mock_jcidbus_add_boolean_param(container, val);
#else
    oc_jcidbus_add_bool_fn fn =
        (oc_jcidbus_add_bool_fn)resolve_wnext(&real_jcidbus_add_bool, "JCIDBUS_add_boolean_param");
    if (!fn) return -1;
    rc = fn(container, val);
#endif
    if (rc == 0) aa_dlg_record_bool(val);
    return rc;
}

__attribute__((visibility("default")))
int JCIDBUS_signal_send(void *conn, void *sig) {
    int enable = 0;
    if (sig && aa_dlg_take(sig, &enable) && enable) {
        if (aa_spawn_agree()) {
            return 0;
        }
    }
#ifdef OC_AA_WIRELESS_HOST_TEST
    extern int mock_jcidbus_signal_send(void *conn, void *sig);
    return mock_jcidbus_signal_send(conn, sig);
#else
    oc_jcidbus_sig_send_fn fn =
        (oc_jcidbus_sig_send_fn)resolve_wnext(&real_jcidbus_sig_send, "JCIDBUS_signal_send");
    if (!fn) return -1;
    return fn(conn, sig);
#endif
}

__attribute__((visibility("default")))
void JCIDBUS_signal_free(void *sig) {
    aa_dlg_drop(sig);
#ifdef OC_AA_WIRELESS_HOST_TEST
    extern void mock_jcidbus_signal_free(void *sig);
    mock_jcidbus_signal_free(sig);
#else
    oc_jcidbus_sig_free_fn fn =
        (oc_jcidbus_sig_free_fn)resolve_wnext(&real_jcidbus_sig_free, "JCIDBUS_signal_free");
    if (!fn) return;
    fn(sig);
#endif
}

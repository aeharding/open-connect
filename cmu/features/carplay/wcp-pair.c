/* SPDX-License-Identifier: AGPL-3.0-or-later */
/*
 * Wireless CarPlay OOB pairing preservation & auto-heal (#414) for Mazda v74
 * (74.00.324A NA), linked into /tmp/open-connect/feature/carplay-dialog.so.
 *
 * Root cause in stock blmjcicarplay.so:
 *  - CarPlaySMList::ClientConnected (0x136c6c) calls ValidateDeviceInfo(),
 *    which promotes connectedWCP (0 -> 3) when a device has both btMac and
 *    wfMac. However, CarPlaySMList::ClientUpdated (0x1370a4 — fired when
 *    carplayd merges Wi-Fi onto an already-known USB device) never calls
 *    ValidateDeviceInfo().
 *  - CarPlaySMList::OutOfBandPairedNotify (0x156770) calls
 *    Settings::SetConnectedWCPInfo(NULL, btMac, 4), which fails with
 *    "SetConnectedWCPInfo not found" if the CP_DeviceSettings_s record does
 *    not yet exist in jciBLMSettings.
 *  - As a result, a Wireless CarPlay iPhone can work over Wi-Fi while its
 *    persisted connectedWCP stays 0, hiding it from Mazda's CarPlay Settings
 *    (GetDeviceList filters on connectedWCP != 0) and causing jciUSBMGR to
 *    skip auto-reconnect.
 *
 * Two-part mitigation (active only when Wireless CarPlay is enabled via
 * /tmp/open-connect/feature/wireless.on or factory '-a wcp' in cmdline):
 *  1) Interpose SerialID_BufGetWCP() to promote connectedWCP (0 -> 3) in
 *     memory whenever a valid WirelessCarPlay01..14 slot already has a
 *     non-empty serial_id and valid non-zero/non-broadcast btMac + wfMac.
 *     Only slots that were ALREADY persisted with connectedWCP != 0 are
 *     added to the known-persisted-paired table, so slots promoted only in
 *     memory still trigger persistent on-disk healing on wireless connect.
 *  2) Interpose CarPlayCreate() to wrap RaceCarPlay::ClientNotificationFuncCallback
 *     (callbacks->slots[1], copied by value inside libCarPlayClient.so
 *     CarPlayCreate 0x5924..0x5944 without mutating caller memory). On
 *     WClientConnected (1) / WClientUpdated (3) / WSessionActiveNotify (4)
 *     for a wireless client whose btMac is not persisted-paired, spawn a
 *     detached helper thread that waits briefly (150 ms) for WClientConnected
 *     to persist CP_DeviceSettings_s and calls com.jci.carplay.OutOfBandPairedNotify
 *     struct (ss) on /tmp/dbus_service_socket (matching
 *     Bluetooth::GetServiceDbusConnection() 0x73d54 and
 *     CARPLAY_OutOfBandPairedNotify_reply_svc 0x81b68, reply struct (i) == 0).
 *     OutOfBandPairedNotify updates only connectedWCP = 4 and never alters
 *     connectMode (Always/Once/Never).
 *
 * ELF constraint for Mazda v74 glibc 2.13:
 *  - No __attribute__((constructor)) / .init_array, no static initialized
 *    pointer tables (DT_RELCOUNT == 0, zero R_ARM_RELATIVE), no __aeabi_*
 *    runtime helpers, and zero new DT_NEEDED entries.
 */
#include <stddef.h>
#include <stdint.h>

#ifdef OC_CARPLAY_WCP_PAIR_HOST_TEST
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <time.h>
#include <unistd.h>

#define OC_WP_ERRNO errno
#define OC_WP_EINTR EINTR
#define OC_WP_O_RDONLY O_RDONLY
#define OC_WP_O_CLOEXEC O_CLOEXEC
#define OC_WP_O_NOFOLLOW O_NOFOLLOW
#define OC_WP_POLLOUT POLLOUT
#define OC_WP_POLLERR POLLERR
#define OC_WP_POLLHUP POLLHUP
#define OC_WP_POLLNVAL POLLNVAL
#define OC_WP_PTHREAD_CREATE_DETACHED PTHREAD_CREATE_DETACHED

typedef pthread_mutex_t oc_wp_mutex_t;
typedef pthread_t oc_wp_thread_t;
typedef pthread_attr_t oc_wp_attr_t;
typedef struct pollfd oc_wp_pollfd_t;
#define OC_WP_TID_EQ(a, b) pthread_equal((a), (b))

typedef struct DBusConnection DBusConnection;
typedef struct DBusMessage DBusMessage;

typedef struct {
    void *p[16];
} oc_wp_dbus_error_t;

typedef struct {
    void *p[16];
    uint32_t u[16];
} oc_wp_dbus_iter_t;

#define OC_WP_DBUS_TYPE_INT32  ((int)'i')
#define OC_WP_DBUS_TYPE_STRING ((int)'s')
#define OC_WP_DBUS_TYPE_STRUCT ((int)'r')

extern void dbus_error_init(oc_wp_dbus_error_t *err);
extern void dbus_error_free(oc_wp_dbus_error_t *err);
extern uint32_t dbus_error_is_set(const oc_wp_dbus_error_t *err);
extern DBusConnection *dbus_connection_open_private(const char *addr, oc_wp_dbus_error_t *err);
extern uint32_t dbus_connection_get_is_connected(DBusConnection *conn);
extern void dbus_connection_close(DBusConnection *conn);
extern void dbus_connection_unref(DBusConnection *conn);
extern DBusMessage *dbus_connection_send_with_reply_and_block(
    DBusConnection *conn, DBusMessage *msg, int timeout_ms, oc_wp_dbus_error_t *err);
extern uint32_t dbus_connection_has_messages_to_send(DBusConnection *conn);
extern uint32_t dbus_connection_read_write(DBusConnection *conn, int timeout_ms);
extern uint32_t dbus_connection_get_unix_fd(DBusConnection *conn, int *fd);
extern DBusMessage *dbus_message_new_method_call(
    const char *dest, const char *path, const char *iface, const char *method);
extern void dbus_message_unref(DBusMessage *msg);
extern uint32_t dbus_message_iter_init(DBusMessage *msg, oc_wp_dbus_iter_t *iter);
extern int dbus_message_iter_get_arg_type(oc_wp_dbus_iter_t *iter);
extern void dbus_message_iter_recurse(oc_wp_dbus_iter_t *iter, oc_wp_dbus_iter_t *sub);
extern void dbus_message_iter_get_basic(oc_wp_dbus_iter_t *iter, void *val);
extern void dbus_message_iter_init_append(DBusMessage *msg, oc_wp_dbus_iter_t *iter);
extern uint32_t dbus_message_iter_open_container(
    oc_wp_dbus_iter_t *iter, int type, const char *sig, oc_wp_dbus_iter_t *sub);
extern uint32_t dbus_message_iter_close_container(
    oc_wp_dbus_iter_t *iter, oc_wp_dbus_iter_t *sub);
extern void dbus_message_iter_abandon_container(
    oc_wp_dbus_iter_t *iter, oc_wp_dbus_iter_t *sub);
extern uint32_t dbus_message_iter_append_basic(
    oc_wp_dbus_iter_t *iter, int type, const void *val);

extern int mock_wcp_flag_enabled(void);
extern size_t mock_wcp_read_cmdline(char *buf, size_t cap);
extern void mock_wcp_sleep_ms(int ms);
extern int mock_wcp_spawn_fail(void);
extern char *mock_SerialID_BufGetWCP(
    char *buf,
    char *serial_id, uint32_t *serial_len,
    char *bt_mac, uint32_t *bt_mac_len,
    char *wf_mac, uint32_t *wf_mac_len,
    char *friendly_name, uint32_t *friendly_name_len,
    uint32_t *connect_mode, uint32_t *last_video,
    uint32_t *last_audio, uint32_t *connected_wcp);
extern int mock_CarPlayCreate(void **out, const void *config, const void *callbacks);

#else /* Target ARMv7 Mazda v74 */

#define RTLD_NEXT ((void *)-1)
#define OC_WP_EINTR 4
#define OC_WP_O_RDONLY 0
#define OC_WP_O_NOFOLLOW 0100000
#define OC_WP_O_CLOEXEC 02000000
#define OC_WP_POLLOUT 0x0004
#define OC_WP_POLLERR 0x0008
#define OC_WP_POLLHUP 0x0010
#define OC_WP_POLLNVAL 0x0020
#define OC_WP_CLOCK_MONOTONIC 1
#define OC_WP_PTHREAD_CREATE_DETACHED 1

typedef struct {
    long long opaque[16];
} oc_wp_mutex_t;

typedef struct {
    long long opaque[16];
} oc_wp_attr_t;

typedef unsigned long oc_wp_thread_t;
#define OC_WP_TID_EQ(a, b) ((a) == (b))

typedef struct {
    int fd;
    short events;
    short revents;
} oc_wp_pollfd_t;

typedef struct {
    long tv_sec;
    long tv_nsec;
} oc_wp_timespec_t;

typedef struct DBusConnection DBusConnection;
typedef struct DBusMessage DBusMessage;

typedef struct {
    void *p[16];
} oc_wp_dbus_error_t;

typedef struct {
    void *p[16];
    uint32_t u[16];
} oc_wp_dbus_iter_t;

#define OC_WP_DBUS_TYPE_INT32  ((int)'i')
#define OC_WP_DBUS_TYPE_STRING ((int)'s')
#define OC_WP_DBUS_TYPE_STRUCT ((int)'r')

extern void *dlsym(void *handle, const char *symbol);
extern int *__errno_location(void);
#define OC_WP_ERRNO (*__errno_location())
extern int open(const char *path, int flags, ...);
extern int close(int fd);
extern long read(int fd, void *buf, size_t count);
extern int poll(oc_wp_pollfd_t *fds, unsigned long nfds, int timeout);
extern int clock_gettime(int clk_id, oc_wp_timespec_t *tp);

extern int pthread_mutex_lock(oc_wp_mutex_t *m);
extern int pthread_mutex_unlock(oc_wp_mutex_t *m);
extern oc_wp_thread_t pthread_self(void);
extern int pthread_attr_init(oc_wp_attr_t *attr);
extern int pthread_attr_setdetachstate(oc_wp_attr_t *attr, int state);
extern int pthread_attr_setstacksize(oc_wp_attr_t *attr, size_t stacksize);
extern int pthread_attr_destroy(oc_wp_attr_t *attr);
extern int pthread_create(oc_wp_thread_t *t, const oc_wp_attr_t *attr,
                          void *(*fn)(void *), void *arg);

extern void dbus_error_init(oc_wp_dbus_error_t *err);
extern void dbus_error_free(oc_wp_dbus_error_t *err);
extern uint32_t dbus_error_is_set(const oc_wp_dbus_error_t *err);
extern DBusConnection *dbus_connection_open_private(const char *addr, oc_wp_dbus_error_t *err);
extern uint32_t dbus_connection_get_is_connected(DBusConnection *conn);
extern void dbus_connection_close(DBusConnection *conn);
extern void dbus_connection_unref(DBusConnection *conn);
extern DBusMessage *dbus_connection_send_with_reply_and_block(
    DBusConnection *conn, DBusMessage *msg, int timeout_ms, oc_wp_dbus_error_t *err);
extern uint32_t dbus_connection_has_messages_to_send(DBusConnection *conn);
extern uint32_t dbus_connection_read_write(DBusConnection *conn, int timeout_ms);
extern uint32_t dbus_connection_get_unix_fd(DBusConnection *conn, int *fd);
extern DBusMessage *dbus_message_new_method_call(
    const char *dest, const char *path, const char *iface, const char *method);
extern void dbus_message_unref(DBusMessage *msg);
extern uint32_t dbus_message_iter_init(DBusMessage *msg, oc_wp_dbus_iter_t *iter);
extern int dbus_message_iter_get_arg_type(oc_wp_dbus_iter_t *iter);
extern void dbus_message_iter_recurse(oc_wp_dbus_iter_t *iter, oc_wp_dbus_iter_t *sub);
extern void dbus_message_iter_get_basic(oc_wp_dbus_iter_t *iter, void *val);
extern void dbus_message_iter_init_append(DBusMessage *msg, oc_wp_dbus_iter_t *iter);
extern uint32_t dbus_message_iter_open_container(
    oc_wp_dbus_iter_t *iter, int type, const char *sig, oc_wp_dbus_iter_t *sub);
extern uint32_t dbus_message_iter_close_container(
    oc_wp_dbus_iter_t *iter, oc_wp_dbus_iter_t *sub);
extern void dbus_message_iter_abandon_container(
    oc_wp_dbus_iter_t *iter, oc_wp_dbus_iter_t *sub);
extern uint32_t dbus_message_iter_append_basic(
    oc_wp_dbus_iter_t *iter, int type, const void *val);

#endif /* OC_CARPLAY_WCP_PAIR_HOST_TEST */

/* Verified in blmjcicarplay.so Bluetooth::GetServiceDbusConnection (0x73d54)
 * and CARPLAY_OutOfBandPairedNotify_reply_svc (0x81b68). */
#define OC_WP_DBUS_ADDR "unix:path=/tmp/dbus_service_socket"
#define OC_WP_UNKNOWN_ERR (-6700)

#define OC_WP_SLOTS 14u
#define OC_WP_STAGE_STREAMS 4u
#define OC_WP_MAC_STR_CAP 18u
#define OC_WP_NAME_CAP 64u
#define OC_WP_QUEUE_MAX 4u
#define OC_WP_SETTLE_MS 150
#define OC_WP_RETRY_MS 500
#define OC_WP_DBUS_TIMEOUT_MS 1500
#define OC_WP_MAX_ATTEMPTS 3

/*
 * Stock libCarPlayClient.so CarPlayCreate (0x5924..0x5944) copies 14 pointer
 * words (56 bytes on ARMv7) by value from callbacks into its internal object.
 * RaceCarPlay::Create (blmjcicarplay.so 0xb09c0) places
 * RaceCarPlay::ClientNotificationFuncCallback (0xb35e4) at slots[1] (+0x04).
 */
typedef struct {
    void *slots[14];
} oc_wp_carplay_cbs_t;

_Static_assert(sizeof(oc_wp_carplay_cbs_t) == 14u * sizeof(void *),
               "oc_wp_carplay_cbs_t must match 14-word CarPlayCreate callback table");

/*
 * Stock sCarPlayClientInfo layout verified in blmjcicarplay.so:
 *   WClientConnected::WClientConnected (0xbdca4): memcpy(..., 352)
 *   WClientConnected::GetBluetoothId   (0xbdd64..0xbdd88): valid_mask & 0x08, +0x08 (6 B)
 *   WClientConnected::GetWifiMacaddress(0xbde44..0xbde64): valid_mask & 0x20, +0x14 (6 B)
 *   WClientConnected::GetFriendlyName  (0xbdf20..0xbdf34): valid_mask & 0x04, +0x1a (256 B)
 *   WClientConnected::GetIpAddress     (0xbdff4..0xbe00c): valid_mask & 0x80, +0x11a (70 B)
 */
typedef struct {
    uint32_t valid_mask;
    uint32_t client_type;
    uint8_t bt_mac[6];
    uint8_t reserved_0e[6];
    uint8_t wifi_mac[6];
    char friendly_name[256];
    char ip_address[70];
} oc_wp_client_info_t;

_Static_assert(offsetof(oc_wp_client_info_t, valid_mask) == 0x00u, "valid_mask offset");
_Static_assert(offsetof(oc_wp_client_info_t, client_type) == 0x04u, "client_type offset");
_Static_assert(offsetof(oc_wp_client_info_t, bt_mac) == 0x08u, "bt_mac offset");
_Static_assert(offsetof(oc_wp_client_info_t, wifi_mac) == 0x14u, "wifi_mac offset");
_Static_assert(offsetof(oc_wp_client_info_t, friendly_name) == 0x1au, "friendly_name offset");
_Static_assert(offsetof(oc_wp_client_info_t, ip_address) == 0x11au, "ip_address offset");
_Static_assert(sizeof(oc_wp_client_info_t) == 352u, "sCarPlayClientInfo size");

/* RaceCarPlay::ClientNotificationFuncCallback (0xb35e4) 1-based event types. */
#define OC_WP_EV_CLIENT_CONNECTED 1u
#define OC_WP_EV_CLIENT_UPDATED 3u
#define OC_WP_EV_SESSION_ACTIVE 4u

/* sCarPlayClientInfo.valid_mask bits. */
#define OC_WP_MASK_FRIENDLY_NAME 0x04u
#define OC_WP_MASK_BT_MAC 0x08u
#define OC_WP_MASK_WIFI_MAC 0x20u

/* sCarPlayClientInfo.client_type values: 1=USB, 2=WiFi, 3=USB+WiFi. */
#define OC_WP_CLIENT_WIFI 2u
#define OC_WP_CLIENT_USB_WIFI 3u

typedef char *(*oc_wp_bufget_fn)(
    char *, char *, uint32_t *, char *, uint32_t *, char *, uint32_t *,
    char *, uint32_t *, uint32_t *, uint32_t *, uint32_t *, uint32_t *);
typedef int (*oc_wp_carplay_create_fn)(void **, const void *, const void *);
typedef void (*oc_wp_client_notify_fn)(void *ctx, uint64_t client_id,
                                       uint32_t event_type, const void *info);

typedef struct {
    int used;
    char mac[OC_WP_MAC_STR_CAP];
    char name[OC_WP_NAME_CAP];
} oc_wp_heal_req_t;

typedef struct {
    int used;
    oc_wp_thread_t tid;
    uintptr_t expected_next;
    uint32_t slot;
    uint32_t count;
    char macs[OC_WP_SLOTS][OC_WP_MAC_STR_CAP];
} oc_wp_stage_stream_t;

#ifdef OC_CARPLAY_WCP_PAIR_HOST_TEST
static oc_wp_mutex_t g_wp_lock = PTHREAD_MUTEX_INITIALIZER;
#else
/* Zero-initialized BSS state (PTHREAD_MUTEX_INITIALIZER is all-zeros on glibc ARMv7). */
static oc_wp_mutex_t g_wp_lock;
#endif

static int g_wp_enabled_state; /* 0 = unchecked, 1 = enabled, -1 = disabled */

/* Paired BT MACs persisted with connectedWCP != 0 in jciBLMSettings (guarded by g_wp_lock). */
static char g_wp_paired[OC_WP_SLOTS][OC_WP_MAC_STR_CAP];
static uint32_t g_wp_paired_count;
static uint32_t g_wp_table_gen;

/* Per-thread staging streams for SerialID_BufGetWCP 14-slot scans (guarded by g_wp_lock). */
static oc_wp_stage_stream_t g_wp_streams[OC_WP_STAGE_STREAMS];
static uint32_t g_wp_stream_evict;

/* BT MACs successfully healed in this boot (guarded by g_wp_lock). */
static char g_wp_healed[OC_WP_SLOTS][OC_WP_MAC_STR_CAP];
static uint32_t g_wp_healed_count;

/* Pending heal requests & single detached worker state (guarded by g_wp_lock). */
static oc_wp_heal_req_t g_wp_queue[OC_WP_QUEUE_MAX];
static char g_wp_inflight_mac[OC_WP_MAC_STR_CAP];
static int g_wp_worker_active;

static oc_wp_client_notify_fn g_wp_orig_notify;
#ifndef OC_CARPLAY_WCP_PAIR_HOST_TEST
static oc_wp_bufget_fn g_wp_real_bufget;
static oc_wp_carplay_create_fn g_wp_real_carplay_create;
#endif

static int wp_streq(const char *a, const char *b) {
    size_t i = 0;
    if (!a || !b) return 0;
    while (a[i] && b[i]) {
        if (a[i] != b[i]) return 0;
        ++i;
    }
    return a[i] == b[i];
}

static void wp_copy_str(char *dst, size_t cap, const char *src, size_t max_len) {
    size_t i = 0;
    if (!dst || cap == 0) return;
    if (src) {
        while (i + 1u < cap && i < max_len && src[i]) {
            dst[i] = src[i];
            ++i;
        }
    }
    dst[i] = '\0';
}

/*
 * Copy strictly valid RFC 3629 UTF-8 from src (scanning at most max_src bytes)
 * into dst[cap], stopping on NUL, any malformed sequence, or before a multi-byte
 * codepoint that would exceed cap - 1 bytes. Guarantees dbus_message_iter_append_basic
 * (DBUS_TYPE_STRING) never receives truncated or invalid UTF-8.
 */
static void wp_copy_utf8(char *dst, size_t cap, const char *src, size_t max_src) {
    if (!dst || cap == 0u) return;
    if (!src) {
        dst[0] = '\0';
        return;
    }
    const uint8_t *s = (const uint8_t *)src;
    size_t i = 0u;
    size_t out = 0u;
    size_t limit = cap - 1u;
    while (i < max_src && s[i] != 0u) {
        uint8_t b0 = s[i];
        size_t need = 0u;
        if (b0 < 0x80u) {
            need = 1u;
        } else if (b0 >= 0xc2u && b0 <= 0xdfu) {
            if (i + 1u >= max_src || (s[i + 1u] & 0xc0u) != 0x80u) break;
            need = 2u;
        } else if (b0 >= 0xe0u && b0 <= 0xefu) {
            if (i + 2u >= max_src) break;
            uint8_t b1 = s[i + 1u], b2 = s[i + 2u];
            if ((b1 & 0xc0u) != 0x80u || (b2 & 0xc0u) != 0x80u) break;
            if (b0 == 0xe0u && b1 < 0xa0u) break; /* overlong */
            if (b0 == 0xedu && b1 >= 0xa0u) break; /* UTF-16 surrogate */
            need = 3u;
        } else if (b0 >= 0xf0u && b0 <= 0xf4u) {
            if (i + 3u >= max_src) break;
            uint8_t b1 = s[i + 1u], b2 = s[i + 2u], b3 = s[i + 3u];
            if ((b1 & 0xc0u) != 0x80u || (b2 & 0xc0u) != 0x80u ||
                (b3 & 0xc0u) != 0x80u) {
                break;
            }
            if (b0 == 0xf0u && b1 < 0x90u) break; /* overlong */
            if (b0 == 0xf4u && b1 > 0x8fu) break; /* > U+10FFFF */
            need = 4u;
        } else {
            break;
        }
        if (out + need > limit) break;
        for (size_t k = 0u; k < need; ++k) dst[out++] = (char)s[i + k];
        i += need;
    }
    dst[out] = '\0';
}

static uint32_t wp_now_ms(void) {
#ifdef OC_CARPLAY_WCP_PAIR_HOST_TEST
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) return 0u;
    return (uint32_t)((uint64_t)ts.tv_sec * 1000u + (uint64_t)ts.tv_nsec / 1000000u);
#else
    oc_wp_timespec_t ts;
    ts.tv_sec = 0;
    ts.tv_nsec = 0;
    if (clock_gettime(OC_WP_CLOCK_MONOTONIC, &ts) != 0) return 0u;
    uint32_t ns = (ts.tv_nsec >= 0 && ts.tv_nsec < 1000000000L) ? (uint32_t)ts.tv_nsec : 0u;
    uint32_t ms = (uint32_t)(((uint64_t)ns * 1125899907ULL) >> 50);
    return (uint32_t)ts.tv_sec * 1000u + ms;
#endif
}

static int wp_time_reached(uint32_t now, uint32_t target) {
    return (int32_t)(now - target) >= 0;
}

static void wp_sleep_ms(int ms) {
    if (ms <= 0) return;
#ifdef OC_CARPLAY_WCP_PAIR_HOST_TEST
    mock_wcp_sleep_ms(ms);
#else
    uint32_t deadline = wp_now_ms() + (uint32_t)ms;
    for (;;) {
        uint32_t now = wp_now_ms();
        if (wp_time_reached(now, deadline)) break;
        int rem = (int)(deadline - now);
        int pr = poll(NULL, 0, rem);
        if (pr == 0) break;
        if (pr < 0 && OC_WP_ERRNO == OC_WP_EINTR) continue;
        break;
    }
#endif
}

static int wp_cmdline_has_wcp(const char *buf, size_t len) {
    size_t pos = 0;
    int prev_dash_a = 0;
    while (pos < len) {
        const char *tok = buf + pos;
        size_t tlen = 0;
        while (pos + tlen < len && buf[pos + tlen] != '\0') ++tlen;
        if (prev_dash_a && tlen == 3u && tok[0] == 'w' && tok[1] == 'c' && tok[2] == 'p') {
            return 1;
        }
        prev_dash_a = (tlen == 2u && tok[0] == '-' && tok[1] == 'a');
        pos += tlen + 1u;
    }
    return 0;
}

static int wp_enabled(void) {
    int st = __atomic_load_n(&g_wp_enabled_state, __ATOMIC_ACQUIRE);
    if (st != 0) return st > 0;
    int saved_errno = OC_WP_ERRNO;
    int on = 0;
#ifdef OC_CARPLAY_WCP_PAIR_HOST_TEST
    on = mock_wcp_flag_enabled() ? 1 : 0;
    if (!on) {
        char buf[512];
        size_t n = mock_wcp_read_cmdline(buf, sizeof(buf));
        if (n > 0 && wp_cmdline_has_wcp(buf, n)) on = 1;
    }
#else
    static const char kFlag[] = "/tmp/open-connect/feature/wireless.on";
    int fd;
    do {
        fd = open(kFlag, OC_WP_O_RDONLY | OC_WP_O_NOFOLLOW | OC_WP_O_CLOEXEC, 0);
    } while (fd < 0 && OC_WP_ERRNO == OC_WP_EINTR);
    if (fd >= 0) {
        close(fd);
        on = 1;
    } else {
        int cfd;
        do {
            cfd = open("/proc/self/cmdline", OC_WP_O_RDONLY | OC_WP_O_CLOEXEC, 0);
        } while (cfd < 0 && OC_WP_ERRNO == OC_WP_EINTR);
        if (cfd >= 0) {
            char buf[512];
            long n;
            do {
                n = read(cfd, buf, sizeof(buf));
            } while (n < 0 && OC_WP_ERRNO == OC_WP_EINTR);
            close(cfd);
            if (n > 0 && wp_cmdline_has_wcp(buf, (size_t)n)) on = 1;
        }
    }
#endif
    OC_WP_ERRNO = saved_errno;
    __atomic_store_n(&g_wp_enabled_state, on ? 1 : -1, __ATOMIC_RELEASE);
    return on;
}

/* Format 6 raw MAC bytes as uppercase XX:XX:XX:XX:XX:XX; reject all-zero & broadcast. */
static int wp_mac_bytes_valid(const uint8_t b[6]) {
    uint8_t or_all = 0;
    uint8_t and_all = 0xffu;
    for (int i = 0; i < 6; ++i) {
        or_all |= b[i];
        and_all &= b[i];
    }
    return (or_all != 0u && and_all != 0xffu) ? 1 : 0;
}

static int wp_format_mac(const uint8_t b[6], char out[OC_WP_MAC_STR_CAP]) {
    static const char kHex[] = "0123456789ABCDEF";
    if (!wp_mac_bytes_valid(b)) return 0;
    size_t pos = 0;
    for (int i = 0; i < 6; ++i) {
        if (i > 0) out[pos++] = ':';
        out[pos++] = kHex[(b[i] >> 4) & 0xfu];
        out[pos++] = kHex[b[i] & 0xfu];
    }
    out[pos] = '\0';
    return 1;
}

/* Normalize "aa:bb:cc:dd:ee:ff" -> uppercase "AA:BB:CC:DD:EE:FF"; reject zero/broadcast. */
static int wp_normalize_mac_str(const char *in, size_t len, char out[OC_WP_MAC_STR_CAP]) {
    if (!in || len < 17u) return 0;
    int all_zero = 1;
    int all_ff = 1;
    for (size_t i = 0; i < 17u; ++i) {
        char c = in[i];
        if (i == 2u || i == 5u || i == 8u || i == 11u || i == 14u) {
            if (c != ':') return 0;
            out[i] = ':';
        } else {
            if (c >= 'a' && c <= 'f') c = (char)(c - ('a' - 'A'));
            if (!((c >= '0' && c <= '9') || (c >= 'A' && c <= 'F'))) return 0;
            if (c != '0') all_zero = 0;
            if (c != 'F') all_ff = 0;
            out[i] = c;
        }
    }
    if (len > 17u && in[17] != '\0') return 0;
    if (all_zero || all_ff) return 0;
    out[17] = '\0';
    return 1;
}

static int wp_list_contains_locked(char list[OC_WP_SLOTS][OC_WP_MAC_STR_CAP],
                                   uint32_t count, const char *mac) {
    for (uint32_t i = 0; i < count && i < OC_WP_SLOTS; ++i) {
        if (wp_streq(list[i], mac)) return 1;
    }
    return 0;
}

static void wp_list_add_locked(char list[OC_WP_SLOTS][OC_WP_MAC_STR_CAP],
                               uint32_t *count, const char *mac) {
    if (!mac || !mac[0]) return;
    if (wp_list_contains_locked(list, *count, mac)) return;
    if (*count < OC_WP_SLOTS) {
        wp_copy_str(list[*count], OC_WP_MAC_STR_CAP, mac, OC_WP_MAC_STR_CAP - 1u);
        (*count)++;
    } else {
        for (uint32_t i = 1u; i < OC_WP_SLOTS; ++i) {
            wp_copy_str(list[i - 1u], OC_WP_MAC_STR_CAP, list[i], OC_WP_MAC_STR_CAP - 1u);
        }
        wp_copy_str(list[OC_WP_SLOTS - 1u], OC_WP_MAC_STR_CAP, mac, OC_WP_MAC_STR_CAP - 1u);
    }
}

static int wp_dbus_wait_writable(DBusConnection *conn, int timeout_ms) {
    int fd = -1;
    if (!conn || !dbus_connection_get_is_connected(conn) ||
        !dbus_connection_get_unix_fd(conn, &fd) || fd < 0) {
        return 0;
    }
    uint32_t deadline = wp_now_ms() + (uint32_t)timeout_ms;
    for (;;) {
        uint32_t now = wp_now_ms();
        if (wp_time_reached(now, deadline)) return 0;
        int rem = (int)(deadline - now);
        oc_wp_pollfd_t pfd = {fd, OC_WP_POLLOUT, 0};
        int pr = poll(&pfd, 1, rem);
        if (pr < 0) {
            if (OC_WP_ERRNO == OC_WP_EINTR) continue;
            return 0;
        }
        if (pr == 0) return 0;
        if (pfd.revents & (OC_WP_POLLERR | OC_WP_POLLHUP | OC_WP_POLLNVAL)) return 0;
        if (pfd.revents & OC_WP_POLLOUT) return 1;
    }
}

static int wp_dbus_flush_bounded(DBusConnection *conn, int timeout_ms) {
    if (!conn || !dbus_connection_get_is_connected(conn)) return 0;
    uint32_t deadline = wp_now_ms() + (uint32_t)timeout_ms;
    while (dbus_connection_has_messages_to_send(conn)) {
        if (!dbus_connection_get_is_connected(conn)) return 0;
        uint32_t now = wp_now_ms();
        if (wp_time_reached(now, deadline)) return 0;
        if (!wp_dbus_wait_writable(conn, (int)(deadline - now))) return 0;
        if (!dbus_connection_read_write(conn, 0)) return 0;
    }
    return dbus_connection_get_is_connected(conn) ? 1 : 0;
}

static DBusMessage *wp_dbus_send_reply_bounded(DBusConnection *conn, DBusMessage *msg,
                                               int timeout_ms) {
    if (!wp_dbus_flush_bounded(conn, timeout_ms) ||
        !wp_dbus_wait_writable(conn, timeout_ms)) {
        return NULL;
    }
    oc_wp_dbus_error_t err;
    dbus_error_init(&err);
    DBusMessage *rep = dbus_connection_send_with_reply_and_block(conn, msg, timeout_ms, &err);
    if (!rep || dbus_error_is_set(&err)) {
        dbus_error_free(&err);
        if (rep) dbus_message_unref(rep);
        return NULL;
    }
    dbus_error_free(&err);
    return rep;
}

/*
 * Send com.jci.carplay.OutOfBandPairedNotify((mac, name)) over a fresh private
 * connection to /tmp/dbus_service_socket (matching Bluetooth::GetServiceDbusConnection
 * 0x73d54 and CARPLAY_OutOfBandPairedNotify_reply_svc 0x81b68). Verifies the
 * reply carries struct (i) with CARPLAY_RESULT_OK == 0.
 */
static int wp_send_oob_paired_once(const char *mac, const char *name) {
    static const char kBus[] = OC_WP_DBUS_ADDR;
    static const char kDBusDest[] = "org.freedesktop.DBus";
    static const char kDBusPath[] = "/org/freedesktop/DBus";
    static const char kHello[] = "Hello";
    static const char kCpDest[] = "com.jci.carplay";
    static const char kCpPath[] = "/com/jci/carplay";
    static const char kOobMethod[] = "OutOfBandPairedNotify";

    oc_wp_dbus_error_t err;
    dbus_error_init(&err);
    DBusConnection *conn = dbus_connection_open_private(kBus, &err);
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
    DBusMessage *hello = dbus_message_new_method_call(kDBusDest, kDBusPath, kDBusDest, kHello);
    if (hello) {
        DBusMessage *hrep = wp_dbus_send_reply_bounded(conn, hello, OC_WP_DBUS_TIMEOUT_MS);
        dbus_message_unref(hello);
        if (hrep) {
            dbus_message_unref(hrep);
            DBusMessage *msg = dbus_message_new_method_call(kCpDest, kCpPath, kCpDest, kOobMethod);
            if (msg) {
                oc_wp_dbus_iter_t it, st;
                const char *mac_arg = mac;
                const char *name_arg = name ? name : "";
                dbus_message_iter_init_append(msg, &it);
                int built = 0;
                if (dbus_message_iter_open_container(&it, OC_WP_DBUS_TYPE_STRUCT, NULL, &st)) {
                    if (dbus_message_iter_append_basic(&st, OC_WP_DBUS_TYPE_STRING, &mac_arg) &&
                        dbus_message_iter_append_basic(&st, OC_WP_DBUS_TYPE_STRING, &name_arg)) {
                        built = dbus_message_iter_close_container(&it, &st) ? 1 : 0;
                    } else {
                        dbus_message_iter_abandon_container(&it, &st);
                    }
                }
                if (built) {
                    DBusMessage *rep = wp_dbus_send_reply_bounded(conn, msg, OC_WP_DBUS_TIMEOUT_MS);
                    if (rep) {
                        oc_wp_dbus_iter_t rit, rst;
                        if (dbus_message_iter_init(rep, &rit) &&
                            dbus_message_iter_get_arg_type(&rit) == OC_WP_DBUS_TYPE_STRUCT) {
                            dbus_message_iter_recurse(&rit, &rst);
                            if (dbus_message_iter_get_arg_type(&rst) == OC_WP_DBUS_TYPE_INT32) {
                                int32_t res = -1;
                                dbus_message_iter_get_basic(&rst, &res);
                                if (res == 0) ok = 1;
                            }
                        }
                        dbus_message_unref(rep);
                    }
                }
                dbus_message_unref(msg);
            }
        }
    }

    dbus_connection_close(conn);
    dbus_connection_unref(conn);
    return ok;
}

static void *wp_heal_worker(void *arg) {
    (void)arg;
    for (;;) {
        char mac[OC_WP_MAC_STR_CAP];
        char name[OC_WP_NAME_CAP];
        uint32_t gen_before = 0u;
        int found = 0;

        pthread_mutex_lock(&g_wp_lock);
        for (uint32_t i = 0; i < OC_WP_QUEUE_MAX; ++i) {
            if (!g_wp_queue[i].used) continue;
            wp_copy_str(mac, sizeof(mac), g_wp_queue[i].mac, OC_WP_MAC_STR_CAP - 1u);
            wp_copy_str(name, sizeof(name), g_wp_queue[i].name, OC_WP_NAME_CAP - 1u);
            g_wp_queue[i].used = 0;
            g_wp_queue[i].mac[0] = '\0';
            g_wp_queue[i].name[0] = '\0';
            if (wp_list_contains_locked(g_wp_paired, g_wp_paired_count, mac) ||
                wp_list_contains_locked(g_wp_healed, g_wp_healed_count, mac)) {
                continue;
            }
            wp_copy_str(g_wp_inflight_mac, sizeof(g_wp_inflight_mac), mac,
                        OC_WP_MAC_STR_CAP - 1u);
            gen_before = g_wp_table_gen;
            found = 1;
            break;
        }
        if (!found) {
            g_wp_inflight_mac[0] = '\0';
            g_wp_worker_active = 0;
            pthread_mutex_unlock(&g_wp_lock);
            return NULL;
        }
        pthread_mutex_unlock(&g_wp_lock);

        /* Let WClientConnected finish persisting CP_DeviceSettings_s first. */
        wp_sleep_ms(OC_WP_SETTLE_MS);

        int ok = 0;
        for (int attempt = 0; attempt < OC_WP_MAX_ATTEMPTS; ++attempt) {
            if (attempt > 0) wp_sleep_ms(OC_WP_RETRY_MS);
            if (wp_send_oob_paired_once(mac, name)) {
                ok = 1;
                break;
            }
        }

        pthread_mutex_lock(&g_wp_lock);
        g_wp_inflight_mac[0] = '\0';
        /* Skip caching if a 14-slot settings reload happened mid-flight (e.g.
         * RemoveDevice), so a re-paired device is never blocked from healing. */
        if (ok && g_wp_table_gen == gen_before) {
            wp_list_add_locked(g_wp_healed, &g_wp_healed_count, mac);
            wp_list_add_locked(g_wp_paired, &g_wp_paired_count, mac);
        }
        pthread_mutex_unlock(&g_wp_lock);
    }
}

static void wp_schedule_heal(const char *mac, const char *name) {
    if (!mac || !mac[0]) return;
    int need_spawn = 0;
    int queued_idx = -1;

    pthread_mutex_lock(&g_wp_lock);
    if (wp_list_contains_locked(g_wp_paired, g_wp_paired_count, mac) ||
        wp_list_contains_locked(g_wp_healed, g_wp_healed_count, mac) ||
        wp_streq(g_wp_inflight_mac, mac)) {
        pthread_mutex_unlock(&g_wp_lock);
        return;
    }
    for (uint32_t i = 0; i < OC_WP_QUEUE_MAX; ++i) {
        if (g_wp_queue[i].used && wp_streq(g_wp_queue[i].mac, mac)) {
            if (!g_wp_queue[i].name[0] && name && name[0]) {
                wp_copy_str(g_wp_queue[i].name, OC_WP_NAME_CAP, name, OC_WP_NAME_CAP - 1u);
            }
            pthread_mutex_unlock(&g_wp_lock);
            return;
        }
    }
    for (uint32_t i = 0; i < OC_WP_QUEUE_MAX; ++i) {
        if (!g_wp_queue[i].used) {
            g_wp_queue[i].used = 1;
            wp_copy_str(g_wp_queue[i].mac, OC_WP_MAC_STR_CAP, mac, OC_WP_MAC_STR_CAP - 1u);
            wp_copy_str(g_wp_queue[i].name, OC_WP_NAME_CAP, name ? name : "",
                        OC_WP_NAME_CAP - 1u);
            queued_idx = (int)i;
            break;
        }
    }
    if (queued_idx < 0) {
        pthread_mutex_unlock(&g_wp_lock);
        return;
    }
    if (!g_wp_worker_active) {
        g_wp_worker_active = 1;
        need_spawn = 1;
    }
    pthread_mutex_unlock(&g_wp_lock);

    if (!need_spawn) return;

    int rc = -1;
#ifdef OC_CARPLAY_WCP_PAIR_HOST_TEST
    if (!mock_wcp_spawn_fail()) {
        oc_wp_attr_t attr;
        if (pthread_attr_init(&attr) == 0) {
            (void)pthread_attr_setdetachstate(&attr, OC_WP_PTHREAD_CREATE_DETACHED);
            oc_wp_thread_t tid;
            rc = pthread_create(&tid, &attr, wp_heal_worker, NULL);
            (void)pthread_attr_destroy(&attr);
        }
    }
#else
    oc_wp_attr_t attr;
    if (pthread_attr_init(&attr) == 0) {
        (void)pthread_attr_setdetachstate(&attr, OC_WP_PTHREAD_CREATE_DETACHED);
        (void)pthread_attr_setstacksize(&attr, 65536u);
        oc_wp_thread_t tid;
        rc = pthread_create(&tid, &attr, wp_heal_worker, NULL);
        (void)pthread_attr_destroy(&attr);
    }
#endif
    if (rc != 0) {
        pthread_mutex_lock(&g_wp_lock);
        g_wp_worker_active = 0;
        for (uint32_t i = 0; i < OC_WP_QUEUE_MAX; ++i) {
            g_wp_queue[i].used = 0;
            g_wp_queue[i].mac[0] = '\0';
            g_wp_queue[i].name[0] = '\0';
        }
        pthread_mutex_unlock(&g_wp_lock);
    }
}

static void oc_wcp_client_notify(void *ctx, uint64_t client_id,
                                 uint32_t event_type, const void *info) {
    /* Parse sCarPlayClientInfo fields into stack locals BEFORE calling orig()
     * so orig() cannot mutate or invalidate info before inspection. */
    int want_heal = 0;
    char bt_mac[OC_WP_MAC_STR_CAP];
    char friendly[OC_WP_NAME_CAP];
    bt_mac[0] = '\0';
    friendly[0] = '\0';

    if (wp_enabled() && info &&
        (event_type == OC_WP_EV_CLIENT_CONNECTED ||
         event_type == OC_WP_EV_CLIENT_UPDATED ||
         event_type == OC_WP_EV_SESSION_ACTIVE)) {
        const oc_wp_client_info_t *ci = (const oc_wp_client_info_t *)info;
        uint32_t valid_mask = ci->valid_mask;
        uint32_t client_type = ci->client_type;
        int has_valid_wifi = ((valid_mask & OC_WP_MASK_WIFI_MAC) != 0u) &&
                             wp_mac_bytes_valid(ci->wifi_mac);
        int is_wireless = (client_type == OC_WP_CLIENT_WIFI ||
                           client_type == OC_WP_CLIENT_USB_WIFI ||
                           has_valid_wifi);
        if (is_wireless && (valid_mask & OC_WP_MASK_BT_MAC) != 0u &&
            wp_format_mac(ci->bt_mac, bt_mac)) {
            if (valid_mask & OC_WP_MASK_FRIENDLY_NAME) {
                wp_copy_utf8(friendly, sizeof(friendly), ci->friendly_name,
                             sizeof(ci->friendly_name));
            }
            want_heal = 1;
        }
    }

    oc_wp_client_notify_fn orig = __atomic_load_n(&g_wp_orig_notify, __ATOMIC_ACQUIRE);
    if (orig) orig(ctx, client_id, event_type, info);

    if (want_heal) wp_schedule_heal(bt_mac, friendly);
}

static oc_wp_stage_stream_t *wp_find_or_alloc_stream_locked(oc_wp_thread_t self) {
    for (uint32_t i = 0; i < OC_WP_STAGE_STREAMS; ++i) {
        if (g_wp_streams[i].used && OC_WP_TID_EQ(g_wp_streams[i].tid, self)) {
            return &g_wp_streams[i];
        }
    }
    for (uint32_t i = 0; i < OC_WP_STAGE_STREAMS; ++i) {
        if (!g_wp_streams[i].used) {
            g_wp_streams[i].used = 1;
            g_wp_streams[i].tid = self;
            g_wp_streams[i].expected_next = 0u;
            g_wp_streams[i].slot = 0u;
            g_wp_streams[i].count = 0u;
            return &g_wp_streams[i];
        }
    }
    uint32_t idx = g_wp_stream_evict;
    g_wp_stream_evict = (g_wp_stream_evict + 1u) % OC_WP_STAGE_STREAMS;
    g_wp_streams[idx].used = 1;
    g_wp_streams[idx].tid = self;
    g_wp_streams[idx].expected_next = 0u;
    g_wp_streams[idx].slot = 0u;
    g_wp_streams[idx].count = 0u;
    return &g_wp_streams[idx];
}

static void wp_commit_stage_locked(const oc_wp_stage_stream_t *s) {
    uint32_t cnt = (s->count <= OC_WP_SLOTS) ? s->count : OC_WP_SLOTS;
    for (uint32_t i = 0; i < cnt; ++i) {
        wp_copy_str(g_wp_paired[i], OC_WP_MAC_STR_CAP, s->macs[i], OC_WP_MAC_STR_CAP - 1u);
    }
    g_wp_paired_count = cnt;
    g_wp_table_gen++;
    /* Drop any previously healed MAC no longer present (e.g. RemoveDevice). */
    uint32_t kept = 0;
    for (uint32_t i = 0; i < g_wp_healed_count && i < OC_WP_SLOTS; ++i) {
        if (wp_list_contains_locked(g_wp_paired, g_wp_paired_count, g_wp_healed[i])) {
            if (kept != i) {
                wp_copy_str(g_wp_healed[kept], OC_WP_MAC_STR_CAP, g_wp_healed[i],
                            OC_WP_MAC_STR_CAP - 1u);
            }
            kept++;
        }
    }
    g_wp_healed_count = kept;
}

__attribute__((visibility("default")))
char *SerialID_BufGetWCP(
    char *buf,
    char *serial_id, uint32_t *serial_len,
    char *bt_mac, uint32_t *bt_mac_len,
    char *wf_mac, uint32_t *wf_mac_len,
    char *friendly_name, uint32_t *friendly_name_len,
    uint32_t *connect_mode, uint32_t *last_video,
    uint32_t *last_audio, uint32_t *connected_wcp) {
#ifdef OC_CARPLAY_WCP_PAIR_HOST_TEST
    char *next = mock_SerialID_BufGetWCP(
        buf, serial_id, serial_len, bt_mac, bt_mac_len, wf_mac, wf_mac_len,
        friendly_name, friendly_name_len, connect_mode, last_video, last_audio,
        connected_wcp);
#else
    oc_wp_bufget_fn fn = __atomic_load_n(&g_wp_real_bufget, __ATOMIC_ACQUIRE);
    if (!fn) {
        fn = (oc_wp_bufget_fn)dlsym(RTLD_NEXT, "SerialID_BufGetWCP");
        if (!fn) return NULL;
        __atomic_store_n(&g_wp_real_bufget, fn, __ATOMIC_RELEASE);
    }
    char *next = fn(
        buf, serial_id, serial_len, bt_mac, bt_mac_len, wf_mac, wf_mac_len,
        friendly_name, friendly_name_len, connect_mode, last_video, last_audio,
        connected_wcp);
#endif

    if (!wp_enabled()) return next;

    oc_wp_thread_t self = pthread_self();
    if (!buf || !next) {
        pthread_mutex_lock(&g_wp_lock);
        for (uint32_t i = 0; i < OC_WP_STAGE_STREAMS; ++i) {
            if (g_wp_streams[i].used && OC_WP_TID_EQ(g_wp_streams[i].tid, self)) {
                g_wp_streams[i].used = 0;
                g_wp_streams[i].expected_next = 0u;
                g_wp_streams[i].slot = 0u;
                g_wp_streams[i].count = 0u;
                break;
            }
        }
        pthread_mutex_unlock(&g_wp_lock);
        return next;
    }

    int has_serial = (serial_id && serial_len && *serial_len > 0u && serial_id[0] != '\0');
    char norm_bt[OC_WP_MAC_STR_CAP];
    char norm_wf[OC_WP_MAC_STR_CAP];
    int has_valid_bt = (bt_mac && bt_mac_len &&
                        wp_normalize_mac_str(bt_mac, *bt_mac_len, norm_bt));
    int has_valid_wf = (wf_mac && wf_mac_len &&
                        wp_normalize_mac_str(wf_mac, *wf_mac_len, norm_wf));
    /* Snapshot persisted state BEFORE in-memory promotion so unhealed disk
     * entries (connectedWCP == 0) still schedule persistent OutOfBandPairedNotify
     * healing when the phone next connects over Wi-Fi. */
    int was_persisted_paired = (connected_wcp && *connected_wcp != 0u);

    if (has_serial && has_valid_bt && has_valid_wf &&
        connected_wcp && *connected_wcp == 0u) {
        *connected_wcp = 3u;
    }

    uintptr_t buf_addr = (uintptr_t)buf;
    uintptr_t next_addr = (uintptr_t)next;

    pthread_mutex_lock(&g_wp_lock);
    oc_wp_stage_stream_t *s = wp_find_or_alloc_stream_locked(self);
    if (buf_addr != s->expected_next || s->slot >= OC_WP_SLOTS) {
        s->count = 0u;
        s->slot = 0u;
    }
    if (has_valid_bt && was_persisted_paired) {
        wp_list_add_locked(s->macs, &s->count, norm_bt);
    }
    s->slot++;
    s->expected_next = next_addr;
    if (s->slot == OC_WP_SLOTS) {
        wp_commit_stage_locked(s);
        s->used = 0;
        s->count = 0u;
        s->slot = 0u;
        s->expected_next = 0u;
    }
    pthread_mutex_unlock(&g_wp_lock);
    return next;
}

__attribute__((visibility("default")))
int CarPlayCreate(void **out, const void *config, const void *callbacks) {
#ifdef OC_CARPLAY_WCP_PAIR_HOST_TEST
    oc_wp_carplay_create_fn fn = mock_CarPlayCreate;
#else
    oc_wp_carplay_create_fn fn = __atomic_load_n(&g_wp_real_carplay_create, __ATOMIC_ACQUIRE);
    if (!fn) {
        fn = (oc_wp_carplay_create_fn)dlsym(RTLD_NEXT, "CarPlayCreate");
        if (!fn) return OC_WP_UNKNOWN_ERR;
        __atomic_store_n(&g_wp_real_carplay_create, fn, __ATOMIC_RELEASE);
    }
#endif

    if (!wp_enabled() || !callbacks) {
        return fn(out, config, callbacks);
    }

    const oc_wp_carplay_cbs_t *cb_in = (const oc_wp_carplay_cbs_t *)callbacks;
    void *orig = cb_in->slots[1];
    if (!orig || orig == (void *)oc_wcp_client_notify) {
        return fn(out, config, callbacks);
    }

    oc_wp_carplay_cbs_t cb_copy;
    for (size_t i = 0u; i < 14u; ++i) {
        cb_copy.slots[i] = cb_in->slots[i];
        __asm__ volatile("" ::: "memory");
    }
    cb_copy.slots[1] = (void *)oc_wcp_client_notify;
    oc_wp_client_notify_fn prev_orig = __atomic_exchange_n(
        &g_wp_orig_notify, (oc_wp_client_notify_fn)(uintptr_t)orig, __ATOMIC_ACQ_REL);

    int rc = fn(out, config, &cb_copy);
    if (rc != 0) {
        __atomic_store_n(&g_wp_orig_notify, prev_orig, __ATOMIC_RELEASE);
    }
    return rc;
}

#ifdef OC_CARPLAY_WCP_PAIR_HOST_TEST
void oc_wcp_test_reset(void) {
    pthread_mutex_lock(&g_wp_lock);
    __atomic_store_n(&g_wp_enabled_state, 0, __ATOMIC_RELEASE);
    g_wp_paired_count = 0u;
    g_wp_table_gen = 0u;
    g_wp_healed_count = 0u;
    g_wp_stream_evict = 0u;
    g_wp_inflight_mac[0] = '\0';
    g_wp_worker_active = 0;
    for (uint32_t i = 0; i < OC_WP_STAGE_STREAMS; ++i) {
        g_wp_streams[i].used = 0;
        g_wp_streams[i].expected_next = 0u;
        g_wp_streams[i].slot = 0u;
        g_wp_streams[i].count = 0u;
    }
    for (uint32_t i = 0; i < OC_WP_QUEUE_MAX; ++i) {
        g_wp_queue[i].used = 0;
        g_wp_queue[i].mac[0] = '\0';
        g_wp_queue[i].name[0] = '\0';
    }
    __atomic_store_n(&g_wp_orig_notify, NULL, __ATOMIC_RELEASE);
    pthread_mutex_unlock(&g_wp_lock);
}

int oc_wcp_test_worker_active(void) {
    pthread_mutex_lock(&g_wp_lock);
    int a = g_wp_worker_active;
    pthread_mutex_unlock(&g_wp_lock);
    return a;
}

uint32_t oc_wcp_test_paired_count(void) {
    pthread_mutex_lock(&g_wp_lock);
    uint32_t n = g_wp_paired_count;
    pthread_mutex_unlock(&g_wp_lock);
    return n;
}

uint32_t oc_wcp_test_healed_count(void) {
    pthread_mutex_lock(&g_wp_lock);
    uint32_t n = g_wp_healed_count;
    pthread_mutex_unlock(&g_wp_lock);
    return n;
}
#endif

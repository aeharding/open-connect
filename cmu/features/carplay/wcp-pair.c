/* SPDX-License-Identifier: AGPL-3.0-or-later */
/*
 * Boot-scoped Wireless CarPlay pairing state preservation & auto-heal (#414)
 * for Mazda v74 jciCARPLAY.
 *
 * Linked into carplay-dialog.so alongside dialog.c, hud.c, limited-ui.c, and
 * iap-idle.c inside L_jciCARPLAY. 100% region-agnostic with zero hardcoded
 * binary offsets.
 *
 * Root cause in stock blmjcicarplay.so:
 *   1. CarPlaySMList::GetDeviceList reports isPaired = (entry.connectedWCP != 0),
 *      and carplayApp.js disables Connect whenever (!usbConnected || usbSerial
 *      != serialId) && isPaired == false.
 *   2. When an iPhone pairs via USB first (creating CP_DeviceSettings_s with
 *      connectedWCP == 0) and later connects over Wi-Fi (carplayd merges the
 *      wireless endpoint and emits ClientUpdated, eventType == 3), stock
 *      CarPlaySMList::ClientUpdated NEVER calls ValidateDeviceInfo() to promote
 *      connectedWCP from 0 (UNKNOWN) to 3 (PAIRED). Similarly, if Bluetooth
 *      sends OutOfBandPairedNotify before CP_DeviceSettings_s exists,
 *      Settings::SetConnectedWCPInfo returns not-found and drops it.
 *
 * Fix (active when /tmp/open-connect/feature/wireless.on exists or '-a wcp' is
 * present in /proc/self/cmdline):
 *   1. SerialID_BufGetWCP(): tracks the 14-slot WCP device table on load; if
 *      any persisted entry already has a non-empty Wi-Fi MAC but connectedWCP
 *      == 0, promotes *connected_wcp = 3 (CARPLAY_WCP_PAIRED) in place.
 *   2. CarPlayCreate(): wraps RaceCarPlay::ClientNotificationFuncCallback
 *      (callbacks[1], offset +0x04) in place. Whenever carplayd reports a live
 *      wireless client (ClientConnected=1, ClientUpdated=3, or
 *      SessionActiveNotify=4 with clientType 2=WIFI / 3=USB+WIFI or valid
 *      wifiMac flag 0x20) carrying a valid non-zero Bluetooth MAC (flag 0x08)
 *      not yet marked paired in the WCP table, asynchronously sends
 *      com.jci.carplay.OutOfBandPairedNotify((btMac, friendlyName)) on
 *      /tmp/dbus_hmi_socket after a 150 ms settle delay (never overriding
 *      connectMode / "Never Enable" user choices).
 *
 * ELF constraint for Mazda v74 glibc 2.13:
 *   Zero .init_array, zero R_ARM_RELATIVE (DT_RELCOUNT == 0), zero
 *   R_ARM_TLS_*, zero __aeabi_* runtime helpers, and zero libraries beyond
 *   carplay-dialog.so's existing DT_NEEDED.
 */
#include <stddef.h>
#include <stdint.h>

#ifdef OC_CARPLAY_WCP_PAIR_HOST_TEST
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <unistd.h>
typedef pthread_mutex_t oc_wpmutex_t;
typedef pthread_attr_t oc_wpattr_t;
typedef pthread_t oc_wpthread_t;
typedef struct pollfd oc_wppollfd_t;
#define OC_WP_POLLOUT POLLOUT
#define OC_WP_DETACHED PTHREAD_CREATE_DETACHED
typedef struct DBusConnection DBusConnection;
typedef struct DBusMessage DBusMessage;
typedef struct {
    void *p[16];
} oc_wp_dbus_error_t;
typedef struct {
    void *p[16];
    uint32_t u[16];
} oc_wp_dbus_iter_t;
#define OC_WP_DBUS_TYPE_STRING ((int)'s')
#define OC_WP_DBUS_TYPE_STRUCT ((int)'r')

extern int mock_wcp_wireless_enabled(void);
extern size_t mock_wcp_read_cmdline(char *buf, size_t cap);
extern char *mock_wcp_SerialID_BufGetWCP(
    char *buf,
    char *serial_id, uint32_t *serial_len,
    char *bt_mac, uint32_t *bt_mac_len,
    char *wf_mac, uint32_t *wf_mac_len,
    char *friendly_name, uint32_t *friendly_name_len,
    uint32_t *connect_mode, uint32_t *last_video,
    uint32_t *last_audio, uint32_t *connected_wcp);
extern int mock_wcp_CarPlayCreate(void *handle_out, void *config, void *callbacks);
extern int mock_wcp_spawn_fail(void);
extern void mock_wcp_sleep_ms(int ms);
extern void dbus_error_init(oc_wp_dbus_error_t *err);
extern void dbus_error_free(oc_wp_dbus_error_t *err);
extern uint32_t dbus_error_is_set(const oc_wp_dbus_error_t *err);
extern DBusConnection *dbus_connection_open_private(const char *addr, oc_wp_dbus_error_t *err);
extern uint32_t dbus_connection_get_unix_fd(DBusConnection *conn, int *fd);
extern void dbus_connection_close(DBusConnection *conn);
extern void dbus_connection_unref(DBusConnection *conn);
extern DBusMessage *dbus_connection_send_with_reply_and_block(
    DBusConnection *conn, DBusMessage *msg, int timeout_ms, oc_wp_dbus_error_t *err);
extern DBusMessage *dbus_message_new_method_call(
    const char *dest, const char *path, const char *iface, const char *method);
extern void dbus_message_unref(DBusMessage *msg);
extern void dbus_message_iter_init_append(DBusMessage *msg, oc_wp_dbus_iter_t *iter);
extern uint32_t dbus_message_iter_open_container(
    oc_wp_dbus_iter_t *iter, int type, const char *sig, oc_wp_dbus_iter_t *sub);
extern uint32_t dbus_message_iter_close_container(
    oc_wp_dbus_iter_t *iter, oc_wp_dbus_iter_t *sub);
extern uint32_t dbus_message_iter_append_basic(
    oc_wp_dbus_iter_t *iter, int type, const void *val);
#else
#define RTLD_NEXT ((void *)-1)
#define OC_WP_O_RDONLY 0
#define OC_WP_O_CLOEXEC 02000000
#define OC_WP_DETACHED 1
#define OC_WP_POLLOUT 0x0004
#define OC_WP_EINTR 4

typedef struct {
    int fd;
    short events;
    short revents;
} oc_wppollfd_t;

typedef struct {
    long long opaque[16];
} oc_wpmutex_t;

typedef struct {
    long long opaque[16];
} oc_wpattr_t;

typedef unsigned long oc_wpthread_t;

typedef struct DBusConnection DBusConnection;
typedef struct DBusMessage DBusMessage;

typedef struct {
    void *p[16];
} oc_wp_dbus_error_t;

typedef struct {
    void *p[16];
    uint32_t u[16];
} oc_wp_dbus_iter_t;

#define OC_WP_DBUS_TYPE_STRING ((int)'s')
#define OC_WP_DBUS_TYPE_STRUCT ((int)'r')

extern void *dlsym(void *handle, const char *symbol);
extern int *__errno_location(void);
extern int open(const char *path, int flags, ...);
extern long read(int fd, void *buf, size_t count);
extern int close(int fd);
extern int poll(oc_wppollfd_t *fds, unsigned long nfds, int timeout);
extern int pthread_mutex_init(oc_wpmutex_t *m, const void *attr);
extern int pthread_mutex_lock(oc_wpmutex_t *m);
extern int pthread_mutex_unlock(oc_wpmutex_t *m);
extern int pthread_attr_init(oc_wpattr_t *attr);
extern int pthread_attr_setdetachstate(oc_wpattr_t *attr, int state);
extern int pthread_attr_setstacksize(oc_wpattr_t *attr, size_t stacksize);
extern int pthread_attr_destroy(oc_wpattr_t *attr);
extern int pthread_create(oc_wpthread_t *t, const oc_wpattr_t *attr,
                          void *(*fn)(void *), void *arg);

extern void dbus_error_init(oc_wp_dbus_error_t *err);
extern void dbus_error_free(oc_wp_dbus_error_t *err);
extern uint32_t dbus_error_is_set(const oc_wp_dbus_error_t *err);
extern DBusConnection *dbus_connection_open_private(const char *addr, oc_wp_dbus_error_t *err);
extern uint32_t dbus_connection_get_unix_fd(DBusConnection *conn, int *fd);
extern void dbus_connection_close(DBusConnection *conn);
extern void dbus_connection_unref(DBusConnection *conn);
extern DBusMessage *dbus_connection_send_with_reply_and_block(
    DBusConnection *conn, DBusMessage *msg, int timeout_ms, oc_wp_dbus_error_t *err);
extern DBusMessage *dbus_message_new_method_call(
    const char *dest, const char *path, const char *iface, const char *method);
extern void dbus_message_unref(DBusMessage *msg);
extern void dbus_message_iter_init_append(DBusMessage *msg, oc_wp_dbus_iter_t *iter);
extern uint32_t dbus_message_iter_open_container(
    oc_wp_dbus_iter_t *iter, int type, const char *sig, oc_wp_dbus_iter_t *sub);
extern uint32_t dbus_message_iter_close_container(
    oc_wp_dbus_iter_t *iter, oc_wp_dbus_iter_t *sub);
extern uint32_t dbus_message_iter_append_basic(
    oc_wp_dbus_iter_t *iter, int type, const void *val);
#endif

#define OC_WP_SLOTS 14u
#define OC_WP_MAC_CAP 24u
#define OC_WP_NAME_CAP 64u
#define OC_WP_HEAL_QUEUE 4u

/* RaceCarPlay::ClientNotificationFuncCallback eventType (1-based switch in blmjcicarplay.so). */
#define OC_WP_EV_CLIENT_CONNECTED 1u
#define OC_WP_EV_CLIENT_UPDATED 3u
#define OC_WP_EV_SESSION_ACTIVE 4u

/* sCarPlayClientInfo bitmask & clientType (verified in blmjcicarplay.so WClientConnected). */
#define OC_WP_MASK_FRIENDLY_NAME 0x04u
#define OC_WP_MASK_BT_MAC 0x08u
#define OC_WP_MASK_WIFI_MAC 0x20u
#define OC_WP_TYPE_WIFI 2u
#define OC_WP_TYPE_USB_WIFI 3u

#define OC_WP_PAIRED_WCP 3u

typedef char *(*oc_wp_bufget_fn)(
    char *, char *, uint32_t *, char *, uint32_t *, char *, uint32_t *,
    char *, uint32_t *, uint32_t *, uint32_t *, uint32_t *, uint32_t *);
typedef int (*oc_wp_create_fn)(void *, void *, void *);
typedef void (*oc_wp_client_notify_fn)(void *, uint64_t, uint32_t, const void *);

typedef struct {
    char mac[OC_WP_MAC_CAP];
    char name[OC_WP_NAME_CAP];
    int used;
} oc_wp_heal_req_t;

static int g_wp_sync_state;
static oc_wpmutex_t g_wp_lock;

#ifndef OC_CARPLAY_WCP_PAIR_HOST_TEST
static int g_wp_enabled_state; /* 0 = unknown, 1 = on, -1 = off */
#endif

static char g_wp_paired[OC_WP_SLOTS][OC_WP_MAC_CAP];
static uint32_t g_wp_paired_count;
static char g_wp_stage[OC_WP_SLOTS][OC_WP_MAC_CAP];
static uint32_t g_wp_stage_count;
static uint32_t g_wp_stage_slot;
static char *g_wp_expected_next;

static char g_wp_healed[OC_WP_SLOTS][OC_WP_MAC_CAP];
static uint32_t g_wp_healed_count;

static oc_wp_heal_req_t g_wp_queue[OC_WP_HEAL_QUEUE];
static int g_wp_worker_active;

static oc_wp_client_notify_fn g_wp_orig_notify;
#ifndef OC_CARPLAY_WCP_PAIR_HOST_TEST
static oc_wp_bufget_fn g_wp_real_bufget;
static oc_wp_create_fn g_wp_real_create;
#endif

static void wp_ensure_lock(void) {
    if (__atomic_load_n(&g_wp_sync_state, __ATOMIC_ACQUIRE) == 2) return;
    int expected = 0;
    if (__atomic_compare_exchange_n(&g_wp_sync_state, &expected, 1, 0,
                                    __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
        pthread_mutex_init(&g_wp_lock, NULL);
        __atomic_store_n(&g_wp_sync_state, 2, __ATOMIC_RELEASE);
        return;
    }
    while (__atomic_load_n(&g_wp_sync_state, __ATOMIC_ACQUIRE) != 2) {
        __asm__ volatile("" ::: "memory");
    }
}

static void wp_sleep_ms(int ms) {
#ifdef OC_CARPLAY_WCP_PAIR_HOST_TEST
    mock_wcp_sleep_ms(ms);
#else
    (void)poll(NULL, 0, ms);
#endif
}

static char wp_toupper(char c) {
    return (c >= 'a' && c <= 'z') ? (char)(c - ('a' - 'A')) : c;
}

static int wp_streq_ci(const char *a, const char *b) {
    if (!a || !b) return 0;
    size_t i = 0;
    while (a[i] && b[i]) {
        if (wp_toupper(a[i]) != wp_toupper(b[i])) return 0;
        ++i;
    }
    return a[i] == b[i];
}

static void wp_copy_str(char *dst, size_t cap, const char *src, size_t max_len) {
    if (!dst || cap == 0u) return;
    size_t i = 0;
    if (src) {
        while (i + 1u < cap && i < max_len && src[i]) {
            dst[i] = src[i];
            ++i;
        }
    }
    dst[i] = '\0';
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

static int wp_proc_has_wcp(void) {
    char buf[512];
#ifdef OC_CARPLAY_WCP_PAIR_HOST_TEST
    size_t n = mock_wcp_read_cmdline(buf, sizeof(buf));
    return n > 0u ? wp_cmdline_has_wcp(buf, n) : 0;
#else
    int fd = open("/proc/self/cmdline", OC_WP_O_RDONLY | OC_WP_O_CLOEXEC, 0);
    if (fd < 0) return 0;
    long n;
    do {
        n = read(fd, buf, sizeof(buf));
    } while (n < 0 && (*__errno_location()) == OC_WP_EINTR);
    close(fd);
    return n > 0 ? wp_cmdline_has_wcp(buf, (size_t)n) : 0;
#endif
}

static int wp_enabled(void) {
#ifdef OC_CARPLAY_WCP_PAIR_HOST_TEST
    if (mock_wcp_wireless_enabled()) return 1;
    return wp_proc_has_wcp();
#else
    int v = __atomic_load_n(&g_wp_enabled_state, __ATOMIC_ACQUIRE);
    if (v != 0) return v > 0 ? 1 : 0;
    int on = 0;
    static const char kFlag[] = "/tmp/open-connect/feature/wireless.on";
    int fd = open(kFlag, OC_WP_O_RDONLY | OC_WP_O_CLOEXEC, 0);
    if (fd >= 0) {
        close(fd);
        on = 1;
    } else if (wp_proc_has_wcp()) {
        on = 1;
    }
    __atomic_store_n(&g_wp_enabled_state, on ? 1 : -1, __ATOMIC_RELEASE);
    return on;
#endif
}

static int wp_list_contains_locked(const char list[OC_WP_SLOTS][OC_WP_MAC_CAP],
                                   uint32_t count, const char *mac) {
    for (uint32_t i = 0; i < count && i < OC_WP_SLOTS; ++i) {
        if (list[i][0] && wp_streq_ci(list[i], mac)) return 1;
    }
    return 0;
}

static void wp_list_add_locked(char list[OC_WP_SLOTS][OC_WP_MAC_CAP],
                               uint32_t *count, const char *mac) {
    if (!mac || !mac[0]) return;
    if (wp_list_contains_locked(list, *count, mac)) return;
    if (*count < OC_WP_SLOTS) {
        wp_copy_str(list[*count], OC_WP_MAC_CAP, mac, OC_WP_MAC_CAP - 1u);
        (*count)++;
    } else {
        /* Shift oldest out so bounded cache never stalls on >14 phones over a long uptime. */
        for (uint32_t i = 1u; i < OC_WP_SLOTS; ++i) {
            wp_copy_str(list[i - 1u], OC_WP_MAC_CAP, list[i], OC_WP_MAC_CAP - 1u);
        }
        wp_copy_str(list[OC_WP_SLOTS - 1u], OC_WP_MAC_CAP, mac, OC_WP_MAC_CAP - 1u);
    }
}

static int wp_format_mac(const uint8_t bytes[6], char out[OC_WP_MAC_CAP]) {
    static const char kHex[] = "0123456789ABCDEF";
    int nonzero = 0;
    for (unsigned i = 0u; i < 6u; ++i) {
        if (bytes[i] != 0u) nonzero = 1;
    }
    if (!nonzero) return 0;
    unsigned pos = 0u;
    for (unsigned i = 0u; i < 6u; ++i) {
        if (i > 0u) out[pos++] = ':';
        out[pos++] = kHex[(bytes[i] >> 4) & 0x0fu];
        out[pos++] = kHex[bytes[i] & 0x0fu];
    }
    out[pos] = '\0';
    return 1;
}

static DBusMessage *wp_dbus_send_reply_bounded(DBusConnection *conn, DBusMessage *msg,
                                               int timeout_ms) {
    int fd = -1;
    if (!dbus_connection_get_unix_fd(conn, &fd) || fd < 0) return NULL;
    oc_wppollfd_t pfd;
    pfd.fd = fd;
    pfd.events = OC_WP_POLLOUT;
    pfd.revents = 0;
    int pr = poll(&pfd, 1, timeout_ms > 500 ? 500 : timeout_ms);
    if (pr <= 0 || !(pfd.revents & OC_WP_POLLOUT)) return NULL;
    oc_wp_dbus_error_t err;
    dbus_error_init(&err);
    DBusMessage *rep = dbus_connection_send_with_reply_and_block(conn, msg, timeout_ms, &err);
    int failed = (rep == NULL || dbus_error_is_set(&err));
    dbus_error_free(&err);
    if (failed) {
        if (rep) dbus_message_unref(rep);
        return NULL;
    }
    return rep;
}

static int wp_send_oob_paired_once(const char *bt_mac, const char *friendly_name) {
    static const char kHmiBus[] = "unix:path=/tmp/dbus_hmi_socket";
    static const char kDbusName[] = "org.freedesktop.DBus";
    static const char kDbusPath[] = "/org/freedesktop/DBus";
    static const char kHello[] = "Hello";
    static const char kDest[] = "com.jci.carplay";
    static const char kPath[] = "/com/jci/carplay";
    static const char kMethod[] = "OutOfBandPairedNotify";

    oc_wp_dbus_error_t err;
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
    DBusMessage *hello = dbus_message_new_method_call(kDbusName, kDbusPath, kDbusName, kHello);
    if (hello) {
        DBusMessage *hrep = wp_dbus_send_reply_bounded(conn, hello, 1000);
        dbus_message_unref(hello);
        if (hrep) {
            dbus_message_unref(hrep);
            DBusMessage *msg = dbus_message_new_method_call(kDest, kPath, kDest, kMethod);
            if (msg) {
                oc_wp_dbus_iter_t it, st;
                const char *mac_arg = bt_mac;
                const char *name_arg = friendly_name ? friendly_name : "";
                dbus_message_iter_init_append(msg, &it);
                if (dbus_message_iter_open_container(&it, OC_WP_DBUS_TYPE_STRUCT, NULL, &st) &&
                    dbus_message_iter_append_basic(&st, OC_WP_DBUS_TYPE_STRING, &mac_arg) &&
                    dbus_message_iter_append_basic(&st, OC_WP_DBUS_TYPE_STRING, &name_arg) &&
                    dbus_message_iter_close_container(&it, &st)) {
                    DBusMessage *rep = wp_dbus_send_reply_bounded(conn, msg, 1500);
                    if (rep) {
                        dbus_message_unref(rep);
                        ok = 1;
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
        char mac[OC_WP_MAC_CAP];
        char name[OC_WP_NAME_CAP];
        int found = 0;

        pthread_mutex_lock(&g_wp_lock);
        for (uint32_t i = 0u; i < OC_WP_HEAL_QUEUE; ++i) {
            if (g_wp_queue[i].used) {
                wp_copy_str(mac, sizeof(mac), g_wp_queue[i].mac, OC_WP_MAC_CAP - 1u);
                wp_copy_str(name, sizeof(name), g_wp_queue[i].name, OC_WP_NAME_CAP - 1u);
                g_wp_queue[i].used = 0;
                g_wp_queue[i].mac[0] = '\0';
                g_wp_queue[i].name[0] = '\0';
                found = 1;
                break;
            }
        }
        if (!found) {
            g_wp_worker_active = 0;
            pthread_mutex_unlock(&g_wp_lock);
            return NULL;
        }
        pthread_mutex_unlock(&g_wp_lock);

        /* Let blmjcicarplay.so's Worker thread finish WClientConnected / WClientUpdated
         * -> Settings::SetNewDeviceInfo before invoking OutOfBandPairedNotify. */
        wp_sleep_ms(150);
        int ok = 0;
        for (int attempt = 0; attempt < 3; ++attempt) {
            if (wp_send_oob_paired_once(mac, name)) {
                ok = 1;
                break;
            }
            if (attempt < 2) wp_sleep_ms(100);
        }
        if (ok) {
            pthread_mutex_lock(&g_wp_lock);
            wp_list_add_locked(g_wp_healed, &g_wp_healed_count, mac);
            wp_list_add_locked(g_wp_paired, &g_wp_paired_count, mac);
            pthread_mutex_unlock(&g_wp_lock);
        }
    }
}

static void wp_schedule_heal(const char *bt_mac, const char *friendly_name) {
    wp_ensure_lock();
    int need_spawn = 0;
    pthread_mutex_lock(&g_wp_lock);
    if (wp_list_contains_locked(g_wp_paired, g_wp_paired_count, bt_mac) ||
        wp_list_contains_locked(g_wp_healed, g_wp_healed_count, bt_mac)) {
        pthread_mutex_unlock(&g_wp_lock);
        return;
    }
    int already_queued = 0;
    int free_idx = -1;
    for (uint32_t i = 0u; i < OC_WP_HEAL_QUEUE; ++i) {
        if (g_wp_queue[i].used) {
            if (wp_streq_ci(g_wp_queue[i].mac, bt_mac)) {
                already_queued = 1;
                break;
            }
        } else if (free_idx < 0) {
            free_idx = (int)i;
        }
    }
    if (!already_queued && free_idx >= 0) {
        g_wp_queue[free_idx].used = 1;
        wp_copy_str(g_wp_queue[free_idx].mac, OC_WP_MAC_CAP, bt_mac, OC_WP_MAC_CAP - 1u);
        wp_copy_str(g_wp_queue[free_idx].name, OC_WP_NAME_CAP,
                    friendly_name ? friendly_name : "", OC_WP_NAME_CAP - 1u);
        if (!g_wp_worker_active) {
            g_wp_worker_active = 1;
            need_spawn = 1;
        }
    }
    pthread_mutex_unlock(&g_wp_lock);

    if (!need_spawn) return;

#ifdef OC_CARPLAY_WCP_PAIR_HOST_TEST
    if (mock_wcp_spawn_fail()) {
        pthread_mutex_lock(&g_wp_lock);
        g_wp_worker_active = 0;
        for (uint32_t i = 0u; i < OC_WP_HEAL_QUEUE; ++i) {
            g_wp_queue[i].used = 0;
        }
        pthread_mutex_unlock(&g_wp_lock);
        return;
    }
#endif
    oc_wpattr_t attr;
    if (pthread_attr_init(&attr) != 0) {
        pthread_mutex_lock(&g_wp_lock);
        g_wp_worker_active = 0;
        for (uint32_t i = 0u; i < OC_WP_HEAL_QUEUE; ++i) g_wp_queue[i].used = 0;
        pthread_mutex_unlock(&g_wp_lock);
        return;
    }
    (void)pthread_attr_setdetachstate(&attr, OC_WP_DETACHED);
    (void)pthread_attr_setstacksize(&attr, 65536u);
    oc_wpthread_t tid = 0;
    int rc = pthread_create(&tid, &attr, wp_heal_worker, NULL);
    (void)pthread_attr_destroy(&attr);
    if (rc != 0) {
        pthread_mutex_lock(&g_wp_lock);
        g_wp_worker_active = 0;
        for (uint32_t i = 0u; i < OC_WP_HEAL_QUEUE; ++i) g_wp_queue[i].used = 0;
        pthread_mutex_unlock(&g_wp_lock);
    }
}

static void oc_wcp_client_notify(void *ctx, uint64_t client_id, uint32_t event_type,
                                 const void *info) {
    oc_wp_client_notify_fn orig = __atomic_load_n(&g_wp_orig_notify, __ATOMIC_ACQUIRE);
    if (orig) {
        orig(ctx, client_id, event_type, info);
    }
    if (!info || !wp_enabled()) return;
    if (event_type != OC_WP_EV_CLIENT_CONNECTED &&
        event_type != OC_WP_EV_CLIENT_UPDATED &&
        event_type != OC_WP_EV_SESSION_ACTIVE) {
        return;
    }

    const uint8_t *raw = (const uint8_t *)info;
    uint32_t valid_mask = 0u;
    uint32_t client_type = 0u;
    for (unsigned i = 0u; i < 4u; ++i) {
        valid_mask |= ((uint32_t)raw[i]) << (i * 8u);
        client_type |= ((uint32_t)raw[4u + i]) << (i * 8u);
    }
    int is_wireless = (client_type == OC_WP_TYPE_WIFI ||
                       client_type == OC_WP_TYPE_USB_WIFI ||
                       (valid_mask & OC_WP_MASK_WIFI_MAC) != 0u);
    if (!is_wireless || (valid_mask & OC_WP_MASK_BT_MAC) == 0u) return;

    char bt_mac[OC_WP_MAC_CAP];
    if (!wp_format_mac(raw + 8u, bt_mac)) return;

    char friendly[OC_WP_NAME_CAP];
    friendly[0] = '\0';
    if ((valid_mask & OC_WP_MASK_FRIENDLY_NAME) != 0u) {
        wp_copy_str(friendly, sizeof(friendly), (const char *)(raw + 26u), OC_WP_NAME_CAP - 1u);
    }

    wp_schedule_heal(bt_mac, friendly);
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
    char *next = mock_wcp_SerialID_BufGetWCP(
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

    int has_wf = (wf_mac && wf_mac_len && *wf_mac_len > 0u && wf_mac[0]);
    int has_bt = (bt_mac && bt_mac_len && *bt_mac_len > 0u && bt_mac[0]);
    /* Self-heal persisted WCP entry that already has a Wi-Fi MAC but connectedWCP == 0. */
    if (buf && next && has_wf && connected_wcp && *connected_wcp == 0u) {
        *connected_wcp = OC_WP_PAIRED_WCP;
    }

    wp_ensure_lock();
    pthread_mutex_lock(&g_wp_lock);
    if (!buf || !next) {
        g_wp_stage_count = 0u;
        g_wp_stage_slot = 0u;
        g_wp_expected_next = NULL;
        pthread_mutex_unlock(&g_wp_lock);
        return next;
    }
    if (buf != g_wp_expected_next || g_wp_stage_slot >= OC_WP_SLOTS) {
        g_wp_stage_count = 0u;
        g_wp_stage_slot = 0u;
    }
    if (has_bt && connected_wcp && *connected_wcp != 0u && g_wp_stage_count < OC_WP_SLOTS) {
        uint32_t blen = *bt_mac_len;
        if (blen >= OC_WP_MAC_CAP) blen = OC_WP_MAC_CAP - 1u;
        wp_copy_str(g_wp_stage[g_wp_stage_count], OC_WP_MAC_CAP, bt_mac, blen);
        g_wp_stage_count++;
    }
    g_wp_stage_slot++;
    g_wp_expected_next = next;
    if (g_wp_stage_slot == OC_WP_SLOTS) {
        for (uint32_t i = 0u; i < g_wp_stage_count && i < OC_WP_SLOTS; ++i) {
            wp_copy_str(g_wp_paired[i], OC_WP_MAC_CAP, g_wp_stage[i], OC_WP_MAC_CAP - 1u);
        }
        g_wp_paired_count = g_wp_stage_count;
        /* Prune g_wp_healed entries no longer present in the loaded WCP table so
         * RemoveDevice + re-pair in the same boot can heal again cleanly. */
        uint32_t kept = 0u;
        for (uint32_t i = 0u; i < g_wp_healed_count && i < OC_WP_SLOTS; ++i) {
            if (wp_list_contains_locked(g_wp_paired, g_wp_paired_count, g_wp_healed[i])) {
                if (kept != i) {
                    wp_copy_str(g_wp_healed[kept], OC_WP_MAC_CAP,
                                g_wp_healed[i], OC_WP_MAC_CAP - 1u);
                }
                kept++;
            }
        }
        g_wp_healed_count = kept;
        g_wp_stage_count = 0u;
        g_wp_stage_slot = 0u;
        g_wp_expected_next = NULL;
    }
    pthread_mutex_unlock(&g_wp_lock);
    return next;
}

__attribute__((visibility("default")))
int CarPlayCreate(void *handle_out, void *config, void *callbacks) {
    void **cb_slots = (void **)callbacks;
    void *saved_cb = NULL;
    int wrapped = 0;
    if (wp_enabled() && cb_slots && cb_slots[1] &&
        cb_slots[1] != (void *)(uintptr_t)oc_wcp_client_notify) {
        saved_cb = cb_slots[1];
        __atomic_store_n(&g_wp_orig_notify,
                         (oc_wp_client_notify_fn)(uintptr_t)saved_cb,
                         __ATOMIC_RELEASE);
        cb_slots[1] = (void *)(uintptr_t)oc_wcp_client_notify;
        wrapped = 1;
    }

#ifdef OC_CARPLAY_WCP_PAIR_HOST_TEST
    int rc = mock_wcp_CarPlayCreate(handle_out, config, callbacks);
#else
    oc_wp_create_fn fn = __atomic_load_n(&g_wp_real_create, __ATOMIC_ACQUIRE);
    if (!fn) {
        fn = (oc_wp_create_fn)dlsym(RTLD_NEXT, "CarPlayCreate");
        if (!fn) {
            if (wrapped) cb_slots[1] = saved_cb;
            return -1;
        }
        __atomic_store_n(&g_wp_real_create, fn, __ATOMIC_RELEASE);
    }
    int rc = fn(handle_out, config, callbacks);
#endif
    if (rc != 0 && wrapped) {
        cb_slots[1] = saved_cb;
    }
    return rc;
}

/* SPDX-License-Identifier: AGPL-3.0-or-later */
/*
 * Boot-scoped jciUSBMGR interposer for "Prefer wireless over USB" (#340)
 * on Mazda v74 (74.00.324A NA).
 *
 * Loaded directly by Service Manager in place of /jci/usbmgr/svcjciusbmgr.so
 * (DT_NEEDED pulls in svcjciusbmgr.so so sm_svclauncher resolves
 * GetServiceInterfaces transparently, identical to aa.so and aa-nms.so).
 *
 * Policy (controlled independently by boot-staged flag files):
 *  - /tmp/open-connect/feature/prefer-wireless-cp.on (or '-a wcp' cmdline):
 *      Tracks Mazda's live WirelessCarPlay01..14 settings by interposing
 *      SerialID_BufGetWCP(). When a USB Apple mobile device (05ac:1290..12af)
 *      whose USB serial matches a paired Wireless CarPlay entry attaches,
 *      drops its libudev attach/child/remove events so jciUSBMGR treats USB
 *      as charge-only (no FlexConnect role-switch, no WirelessConnectCheck
 *      <Fail>). Unpaired guest iPhones pass through for wired CarPlay.
 *  - /tmp/open-connect/feature/prefer-wireless-aa.on:
 *      Probes non-Apple, non-hub, non-pure-Mass-Storage USB devices with a
 *      read-only AOA_GET_PROTOCOL (0xC0, 51) control transfer (accepting
 *      only AOA v1/v2). AOA-capable Android phones (and already-AOA
 *      18d1:2d00..2d05 devices) are dropped from libudev before jciUSBMGR
 *      can issue AOA_START or trigger checkNotSupportDevice() port recovery.
 *      Pure USB flash drives, SD readers, hubs, FlexConnect bridge, and USB
 *      Ethernet adapters pass through.
 *
 * ELF constraint for Mazda v74 glibc 2.13:
 *  - No __attribute__((constructor)) / .init_array, no static initialized
 *    pointer tables (DT_RELCOUNT == 0, zero R_ARM_RELATIVE), no __aeabi_*
 *    runtime helpers.
 */
#include <stddef.h>
#include <stdint.h>

#ifdef OC_USBMGR_HOST_TEST
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <sys/ioctl.h>
#include <unistd.h>
#define OC_ERRNO errno
#define OC_ENOENT ENOENT
#define OC_EINTR EINTR
#define OC_ENXIO ENXIO
#define OC_EAGAIN EAGAIN
#define OC_EBUSY EBUSY
#define OC_EPIPE EPIPE
#define OC_ETIMEDOUT ETIMEDOUT
typedef pthread_mutex_t oc_umutex_t;
typedef pthread_t oc_tid_t;
#define OC_TID_EQ(a, b) pthread_equal((a), (b))
struct udev;
struct udev_monitor;
struct udev_device;

extern int oc_test_flag_cp(void);
extern int oc_test_flag_aa(void);
extern size_t oc_test_read_cmdline(char *buf, size_t cap);
extern int oc_test_probe_aoa(const char *devnode, uint16_t *proto_out, int *err_out);
extern int oc_test_classify_interfaces(const char *syspath);
extern void oc_test_usleep(unsigned usec);

extern char *mock_SerialID_BufGetWCP(
    char *buf,
    char *serial_id, uint32_t *serial_len,
    char *bt_mac, uint32_t *bt_mac_len,
    char *wf_mac, uint32_t *wf_mac_len,
    char *friendly_name, uint32_t *friendly_name_len,
    uint32_t *connect_mode, uint32_t *last_video,
    uint32_t *last_audio, uint32_t *connected_wcp);
extern struct udev_device *mock_udev_monitor_receive_device(struct udev_monitor *mon);
extern struct udev_device *mock_udev_device_new_from_syspath(struct udev *udev,
                                                             const char *syspath);
extern struct udev_device *udev_device_unref(struct udev_device *dev);
extern const char *udev_device_get_syspath(struct udev_device *dev);
extern const char *udev_device_get_subsystem(struct udev_device *dev);
extern const char *udev_device_get_devtype(struct udev_device *dev);
extern const char *udev_device_get_action(struct udev_device *dev);
extern const char *udev_device_get_devnode(struct udev_device *dev);
extern const char *udev_device_get_sysattr_value(struct udev_device *dev, const char *attr);
extern struct udev_device *udev_device_get_parent_with_subsystem_devtype(
    struct udev_device *dev, const char *subsystem, const char *devtype);

#else /* Target ARMv7 Mazda v74 */

#define RTLD_NEXT ((void *)-1)
#define OC_F_OK 0
#define OC_O_RDONLY 0
#define OC_O_RDWR 2
#define OC_O_CLOEXEC 02000000
#define OC_O_DIRECTORY 040000
#define OC_SYS_GETDENTS64 217L
#define OC_ENOENT 2
#define OC_EINTR 4
#define OC_ENXIO 6
#define OC_EAGAIN 11
#define OC_EBUSY 16
#define OC_EPIPE 32
#define OC_ETIMEDOUT 110

typedef struct {
    long long opaque[16];
} oc_umutex_t;
typedef unsigned long oc_tid_t;
#define OC_TID_EQ(a, b) ((a) == (b))

struct udev;
struct udev_monitor;
struct udev_device;

extern void *dlsym(void *handle, const char *symbol);
extern int *__errno_location(void);
#define OC_ERRNO (*__errno_location())
extern int access(const char *path, int mode);
extern int open(const char *path, int flags, ...);
extern int close(int fd);
extern long read(int fd, void *buf, size_t count);
extern int ioctl(int fd, unsigned long req, ...);
extern long syscall(long number, ...);
extern int usleep(unsigned usec);
extern int pthread_mutex_lock(oc_umutex_t *m);
extern int pthread_mutex_unlock(oc_umutex_t *m);
extern oc_tid_t pthread_self(void);

extern struct udev_device *udev_device_unref(struct udev_device *dev);
extern const char *udev_device_get_syspath(struct udev_device *dev);
extern const char *udev_device_get_subsystem(struct udev_device *dev);
extern const char *udev_device_get_devtype(struct udev_device *dev);
extern const char *udev_device_get_action(struct udev_device *dev);
extern const char *udev_device_get_devnode(struct udev_device *dev);
extern const char *udev_device_get_sysattr_value(struct udev_device *dev, const char *attr);
extern struct udev_device *udev_device_get_parent_with_subsystem_devtype(
    struct udev_device *dev, const char *subsystem, const char *devtype);

#endif /* OC_USBMGR_HOST_TEST */

/* Linux <linux/usbdevice_fs.h> usbdevfs_ctrltransfer (16 B on 32-bit ARMv7). */
typedef struct {
    uint8_t bRequestType;
    uint8_t bRequest;
    uint16_t wValue;
    uint16_t wIndex;
    uint16_t wLength;
    uint32_t timeout;
    void *data;
} oc_usb_ctrl_t;

#ifndef OC_USBMGR_HOST_TEST
_Static_assert(sizeof(oc_usb_ctrl_t) == 16u, "ARMv7 usbdevfs_ctrltransfer must be 16 bytes");
#endif

#define OC_USBDEVFS_CONTROL \
    ((3UL << 30) | ((unsigned long)sizeof(oc_usb_ctrl_t) << 16) | ((unsigned long)'U' << 8) | 0UL)

#define OC_WCP_SLOTS 14u
#define OC_SERIAL_MAX 104u
#define OC_CACHE_MAX 8u
#define OC_SYSPATH_MAX 256u
#define OC_REENTER_MAX 8u
#define OC_WCP_WAIT_ITERS 75u
#define OC_WCP_WAIT_USEC 20000u
#define OC_WCP_WAIT_IDLE 0
#define OC_WCP_WAIT_ACTIVE 1
#define OC_WCP_WAIT_DONE 2
#define OC_IFACE_RETRY_ITERS 3u
#define OC_IFACE_RETRY_USEC 15000u
#define OC_AOA_PROBE_RETRIES 2u
#define OC_AOA_RETRY_USEC 20000u
#define OC_AOA_TRANSIENT_BUDGET 2u
#define OC_DT_UNKNOWN 0u
#define OC_DT_DIR 4u

#define OC_IFACE_PROBE 0
#define OC_IFACE_PURE_MSC 1
#define OC_IFACE_UNREADY -1
#ifdef OC_USBMGR_HOST_TEST
#define OC_IFACE_MOCK_REAL -2
#endif

typedef char *(*oc_wcp_bufget_fn)(
    char *, char *, uint32_t *, char *, uint32_t *, char *, uint32_t *,
    char *, uint32_t *, uint32_t *, uint32_t *, uint32_t *, uint32_t *);
typedef struct udev_device *(*oc_udev_recv_fn)(struct udev_monitor *);
typedef struct udev_device *(*oc_udev_syspath_fn)(struct udev *, const char *);

#ifdef OC_USBMGR_HOST_TEST
/* macOS PTHREAD_MUTEX_INITIALIZER sets a non-zero signature; ARMv7 glibc is all-zeros. */
static oc_umutex_t g_lock = PTHREAD_MUTEX_INITIALIZER;
#else
/* Zero-initialized BSS state (PTHREAD_MUTEX_INITIALIZER is all-zeros on glibc ARMv7). */
static oc_umutex_t g_lock;
#endif

static int g_flags_init;
static int g_cp_enabled;
static int g_aa_enabled;

static char g_wcp_serials[OC_WCP_SLOTS][OC_SERIAL_MAX];
static uint32_t g_wcp_count;
static uint32_t g_wcp_gen;
static int g_wcp_loaded;
static int g_wcp_wait_state;

static char g_wcp_stage[OC_WCP_SLOTS][OC_SERIAL_MAX];
static uint32_t g_wcp_stage_count;
static uint32_t g_wcp_stage_slot;
static char *g_wcp_expected_next;

static char g_suppressed[OC_CACHE_MAX][OC_SYSPATH_MAX];
static uint32_t g_suppressed_next;

static char g_allowed[OC_CACHE_MAX][OC_SYSPATH_MAX];
static uint32_t g_allowed_next;

/* Root usb_syspaths whose attach was already exposed to jciUSBMGR during the
 * current physical plug session (never inserted into g_suppressed; remove is
 * always delivered cleanly so the next attach suppresses from add..remove). */
static char g_exposed[OC_CACHE_MAX][OC_SYSPATH_MAX];
static uint32_t g_exposed_next;

/* Bounded per-usb_syspath transient AOA probe failure counter so persistent
 * timeouts/errors fail open into g_allowed after OC_AOA_TRANSIENT_BUDGET tries. */
static char g_aoa_fail_paths[OC_CACHE_MAX][OC_SYSPATH_MAX];
static uint8_t g_aoa_fail_counts[OC_CACHE_MAX];
static uint32_t g_aoa_fail_next;

static oc_tid_t g_reenter_tids[OC_REENTER_MAX];
static uint8_t g_reenter_depth[OC_REENTER_MAX];

#ifndef OC_USBMGR_HOST_TEST
static oc_wcp_bufget_fn g_real_wcp_bufget;
static oc_udev_recv_fn g_real_udev_recv;
static oc_udev_syspath_fn g_real_udev_syspath;
#endif

static size_t oc_strlen(const char *s) {
    size_t n = 0;
    if (!s) return 0;
    while (s[n]) ++n;
    return n;
}

static int oc_streq(const char *a, const char *b) {
    size_t i = 0;
    if (!a || !b) return 0;
    while (a[i] && b[i]) {
        if (a[i] != b[i]) return 0;
        ++i;
    }
    return a[i] == b[i];
}

static char oc_tolower(char c) {
    return (c >= 'A' && c <= 'Z') ? (char)(c + ('a' - 'A')) : c;
}

static int oc_streq_ci(const char *a, const char *b) {
    size_t i = 0;
    if (!a || !b) return 0;
    while (a[i] && b[i]) {
        if (oc_tolower(a[i]) != oc_tolower(b[i])) return 0;
        ++i;
    }
    return a[i] == b[i];
}

/* Case-insensitive serial match ignoring '-' so post-2018 hyphenated iPhone UDIDs
 * (XXXXXXXX-XXXXXXXXXXXXXXXX) match USB iSerialNumber (XXXXXXXXXXXXXXXXXXXXXXXX). */
static int oc_streq_serial_ci(const char *a, const char *b) {
    size_t i = 0, j = 0;
    size_t matched = 0;
    if (!a || !b) return 0;
    for (;;) {
        while (a[i] == '-') ++i;
        while (b[j] == '-') ++j;
        if (!a[i] || !b[j]) break;
        if (oc_tolower(a[i]) != oc_tolower(b[j])) return 0;
        ++i;
        ++j;
        ++matched;
    }
    return matched > 0 && a[i] == '\0' && b[j] == '\0';
}

static void oc_copy_str(char *dst, size_t dst_cap, const char *src, size_t max_len) {
    size_t i = 0;
    if (!dst || dst_cap == 0) return;
    if (src) {
        while (i + 1 < dst_cap && i < max_len && src[i]) {
            dst[i] = src[i];
            ++i;
        }
    }
    dst[i] = '\0';
}

static int oc_hex_nibble(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return 10 + (c - 'a');
    if (c >= 'A' && c <= 'F') return 10 + (c - 'A');
    return -1;
}

static int oc_parse_hex16(const char *s, uint16_t *out) {
    uint16_t v = 0;
    int i;
    if (!s) return 0;
    for (i = 0; i < 4; ++i) {
        int d = oc_hex_nibble(s[i]);
        if (d < 0) return 0;
        v = (uint16_t)((v << 4) | (uint16_t)d);
    }
    if (s[4] != '\0') return 0;
    *out = v;
    return 1;
}

static int is_apple_mobile_pid(const char *pid_str) {
    uint16_t pid = 0;
    if (!oc_parse_hex16(pid_str, &pid)) return 0;
    /* iPhone / iPad / iPod Touch USB PIDs (0x1290..0x12af, incl. 0x12a8).
     * Explicitly excludes Apple USB Ethernet Adapter (0x1402) and hubs. */
    return pid >= 0x1290u && pid <= 0x12afu;
}

static int is_aoa_pid(const char *vid_str, const char *pid_str) {
    uint16_t pid = 0;
    if (!oc_streq_ci(vid_str, "18d1")) return 0;
    if (!oc_parse_hex16(pid_str, &pid)) return 0;
    /* Google AOA PIDs 0x2d00..0x2d05 (accessory, accessory+adb, audio, etc.). */
    return pid >= 0x2d00u && pid <= 0x2d05u;
}

static int is_syspath_match_or_child(const char *root, const char *path) {
    size_t rlen;
    if (!root || !root[0] || !path || !path[0]) return 0;
    rlen = oc_strlen(root);
    for (size_t i = 0; i < rlen; ++i) {
        if (path[i] != root[i]) return 0;
    }
    return path[rlen] == '\0' || path[rlen] == '/';
}

static int oc_cmdline_has_wcp(const char *buf, size_t len) {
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

static long oc_read_retry_eintr(int fd, void *buf, size_t cap) {
    long n;
    do {
        n = read(fd, buf, cap);
    } while (n < 0 && OC_ERRNO == OC_EINTR);
    return n;
}

static int proc_cmdline_has_wcp(void) {
    char buf[512];
#ifdef OC_USBMGR_HOST_TEST
    size_t n = oc_test_read_cmdline(buf, sizeof(buf));
    return n > 0 ? oc_cmdline_has_wcp(buf, n) : 0;
#else
    int fd = open("/proc/self/cmdline", OC_O_RDONLY | OC_O_CLOEXEC, 0);
    if (fd < 0) return 0;
    long n = oc_read_retry_eintr(fd, buf, sizeof(buf));
    close(fd);
    return n > 0 ? oc_cmdline_has_wcp(buf, (size_t)n) : 0;
#endif
}

static void init_flags(void) {
    if (__atomic_load_n(&g_flags_init, __ATOMIC_ACQUIRE)) return;
#ifdef OC_USBMGR_HOST_TEST
    int cp = oc_test_flag_cp() ? 1 : 0;
    int aa = oc_test_flag_aa() ? 1 : 0;
#else
    int cp = access("/tmp/open-connect/feature/prefer-wireless-cp.on", OC_F_OK) == 0 ? 1 : 0;
    int aa = access("/tmp/open-connect/feature/prefer-wireless-aa.on", OC_F_OK) == 0 ? 1 : 0;
#endif
    /* Factory-WCP CMUs run sm_WCP.conf (passing '-a wcp' to sm_svclauncher) even
     * when Open Connect's wireless=0, so treat '-a wcp' as CP-active for coldplug. */
    if (!cp && proc_cmdline_has_wcp()) {
        cp = 1;
    }
    __atomic_store_n(&g_cp_enabled, cp, __ATOMIC_RELAXED);
    __atomic_store_n(&g_aa_enabled, aa, __ATOMIC_RELAXED);
    __atomic_store_n(&g_flags_init, 1, __ATOMIC_RELEASE);
}

/* Per-thread reentrancy guard (no TLS relocations) so libudev's internal
 * udev_device_new_from_syspath() inside udev_device_get_parent_with_subsystem_devtype()
 * passes straight through to libudev without suppressing/corrupting parent pointers. */
static void reenter_enter(void) {
    oc_tid_t self = pthread_self();
    pthread_mutex_lock(&g_lock);
    for (uint32_t i = 0; i < OC_REENTER_MAX; ++i) {
        if (g_reenter_depth[i] > 0 && OC_TID_EQ(g_reenter_tids[i], self)) {
            if (g_reenter_depth[i] < 255u) g_reenter_depth[i]++;
            pthread_mutex_unlock(&g_lock);
            return;
        }
    }
    for (uint32_t i = 0; i < OC_REENTER_MAX; ++i) {
        if (g_reenter_depth[i] == 0) {
            g_reenter_tids[i] = self;
            g_reenter_depth[i] = 1u;
            break;
        }
    }
    pthread_mutex_unlock(&g_lock);
}

static void reenter_leave(void) {
    oc_tid_t self = pthread_self();
    pthread_mutex_lock(&g_lock);
    for (uint32_t i = 0; i < OC_REENTER_MAX; ++i) {
        if (g_reenter_depth[i] > 0 && OC_TID_EQ(g_reenter_tids[i], self)) {
            g_reenter_depth[i]--;
            break;
        }
    }
    pthread_mutex_unlock(&g_lock);
}

static int reenter_active(void) {
    oc_tid_t self = pthread_self();
    int active = 0;
    pthread_mutex_lock(&g_lock);
    for (uint32_t i = 0; i < OC_REENTER_MAX; ++i) {
        if (g_reenter_depth[i] > 0 && OC_TID_EQ(g_reenter_tids[i], self)) {
            active = 1;
            break;
        }
    }
    pthread_mutex_unlock(&g_lock);
    return active;
}

static void cache_add_locked(char table[OC_CACHE_MAX][OC_SYSPATH_MAX],
                             uint32_t *next_idx, const char *syspath) {
    if (!syspath || !syspath[0]) return;
    /* Reject overly long syspaths rather than truncating into a broken prefix. */
    size_t len = oc_strlen(syspath);
    if (len >= OC_SYSPATH_MAX) return;
    for (uint32_t i = 0; i < OC_CACHE_MAX; ++i) {
        if (oc_streq(table[i], syspath)) return;
    }
    for (uint32_t i = 0; i < OC_CACHE_MAX; ++i) {
        if (!table[i][0]) {
            oc_copy_str(table[i], OC_SYSPATH_MAX, syspath, len);
            return;
        }
    }
    oc_copy_str(table[*next_idx], OC_SYSPATH_MAX, syspath, len);
    *next_idx = (*next_idx + 1u) % OC_CACHE_MAX;
}

static int cache_contains_locked(char table[OC_CACHE_MAX][OC_SYSPATH_MAX],
                                 const char *syspath, int erase_exact) {
    if (!syspath || !syspath[0]) return 0;
    for (uint32_t i = 0; i < OC_CACHE_MAX; ++i) {
        if (!table[i][0]) continue;
        if (is_syspath_match_or_child(table[i], syspath)) {
            if (erase_exact && oc_streq(table[i], syspath)) {
                table[i][0] = '\0';
            }
            return 1;
        }
    }
    return 0;
}

static int cache_contains_exact_locked(char table[OC_CACHE_MAX][OC_SYSPATH_MAX],
                                       const char *syspath) {
    if (!syspath || !syspath[0]) return 0;
    for (uint32_t i = 0; i < OC_CACHE_MAX; ++i) {
        if (table[i][0] && oc_streq(table[i], syspath)) return 1;
    }
    return 0;
}

static void cache_erase_exact_locked(char table[OC_CACHE_MAX][OC_SYSPATH_MAX],
                                     const char *syspath) {
    if (!syspath || !syspath[0]) return;
    for (uint32_t i = 0; i < OC_CACHE_MAX; ++i) {
        if (table[i][0] && oc_streq(table[i], syspath)) {
            table[i][0] = '\0';
        }
    }
}

static void cache_clear_locked(char table[OC_CACHE_MAX][OC_SYSPATH_MAX], uint32_t *next_idx) {
    for (uint32_t i = 0; i < OC_CACHE_MAX; ++i) {
        table[i][0] = '\0';
    }
    *next_idx = 0;
}

static uint8_t aoa_fail_record_locked(const char *syspath, int reset_first) {
    if (!syspath || !syspath[0]) return 0;
    size_t len = oc_strlen(syspath);
    if (len >= OC_SYSPATH_MAX) return 0;
    for (uint32_t i = 0; i < OC_CACHE_MAX; ++i) {
        if (oc_streq(g_aoa_fail_paths[i], syspath)) {
            uint8_t next = reset_first ? 1u
                                       : (g_aoa_fail_counts[i] < 255u
                                              ? (uint8_t)(g_aoa_fail_counts[i] + 1u)
                                              : 255u);
            g_aoa_fail_counts[i] = next;
            return next;
        }
    }
    for (uint32_t i = 0; i < OC_CACHE_MAX; ++i) {
        if (!g_aoa_fail_paths[i][0]) {
            oc_copy_str(g_aoa_fail_paths[i], OC_SYSPATH_MAX, syspath, len);
            g_aoa_fail_counts[i] = 1u;
            return 1u;
        }
    }
    oc_copy_str(g_aoa_fail_paths[g_aoa_fail_next], OC_SYSPATH_MAX, syspath, len);
    g_aoa_fail_counts[g_aoa_fail_next] = 1u;
    g_aoa_fail_next = (g_aoa_fail_next + 1u) % OC_CACHE_MAX;
    return 1u;
}

static void aoa_fail_erase_exact_locked(const char *syspath) {
    if (!syspath || !syspath[0]) return;
    for (uint32_t i = 0; i < OC_CACHE_MAX; ++i) {
        if (g_aoa_fail_paths[i][0] && oc_streq(g_aoa_fail_paths[i], syspath)) {
            g_aoa_fail_paths[i][0] = '\0';
            g_aoa_fail_counts[i] = 0;
        }
    }
}

static void oc_usleep(unsigned usec) {
#ifdef OC_USBMGR_HOST_TEST
    oc_test_usleep(usec);
#else
    usleep(usec);
#endif
}

static void wcp_commit_stage_locked(void) {
    for (uint32_t i = 0; i < g_wcp_stage_count && i < OC_WCP_SLOTS; ++i) {
        oc_copy_str(g_wcp_serials[i], OC_SERIAL_MAX, g_wcp_stage[i], OC_SERIAL_MAX - 1);
    }
    g_wcp_count = g_wcp_stage_count;
    g_wcp_gen++;
    /* Invalidate g_allowed whenever the paired WCP table commits/updates so an
     * iPhone allowed during a coldplug timeout or paired mid-drive cannot stay
     * permanently cached as allowed. */
    cache_clear_locked(g_allowed, &g_allowed_next);
    __atomic_store_n(&g_wcp_loaded, 1, __ATOMIC_RELEASE);
}

static int wcp_serial_lookup(const char *serial, int *loaded_out, uint32_t *gen_out) {
    int found = 0;
    int loaded = 0;
    uint32_t gen = 0;
    if (!serial || !serial[0]) {
        if (loaded_out) *loaded_out = __atomic_load_n(&g_wcp_loaded, __ATOMIC_ACQUIRE);
        if (gen_out) *gen_out = 0;
        return 0;
    }
    pthread_mutex_lock(&g_lock);
    loaded = __atomic_load_n(&g_wcp_loaded, __ATOMIC_ACQUIRE);
    gen = g_wcp_gen;
    for (uint32_t i = 0; i < g_wcp_count && i < OC_WCP_SLOTS; ++i) {
        if (oc_streq_serial_ci(g_wcp_serials[i], serial)) {
            found = 1;
            break;
        }
    }
    pthread_mutex_unlock(&g_lock);
    if (loaded_out) *loaded_out = loaded;
    if (gen_out) *gen_out = gen;
    return found;
}

/* Returns: 1 = Mass Storage (08), 0 = valid non-MSC class, -1 = unreadable/unsettled. */
static int read_interface_class_msc(const char *usb_syspath, size_t ulen,
                                    const char *name, size_t nlen) {
    const char *suf = "/bInterfaceClass";
    const size_t slen = 16;
    char path[384];
    if (ulen + 1u + nlen + slen + 1u >= sizeof(path)) return -1;
    size_t p = 0;
    for (size_t i = 0; i < ulen; ++i) path[p++] = usb_syspath[i];
    path[p++] = '/';
    for (size_t i = 0; i < nlen; ++i) path[p++] = name[i];
    for (size_t i = 0; i < slen; ++i) path[p++] = suf[i];
    path[p] = '\0';

#ifdef OC_USBMGR_HOST_TEST
    int fd = open(path, O_RDONLY | O_CLOEXEC, 0);
#else
    int fd = open(path, OC_O_RDONLY | OC_O_CLOEXEC, 0);
#endif
    if (fd < 0) return -1;
    char buf[8];
    long n = oc_read_retry_eintr(fd, buf, sizeof(buf));
    close(fd);
    if (n < 2 || n >= (long)sizeof(buf)) return -1;
    if (oc_hex_nibble(buf[0]) < 0 || oc_hex_nibble(buf[1]) < 0) return -1;
    for (size_t i = 2u; i < (size_t)n; ++i) {
        if (buf[i] != '\n' && buf[i] != '\r' && buf[i] != ' ' && buf[i] != '\t') return -1;
    }
    return (buf[0] == '0' && buf[1] == '8') ? 1 : 0;
}

/* Optional sysfs bNumInterfaces count (returns 1..255, or 0 if absent/empty/invalid). */
static uint32_t read_num_interfaces(const char *usb_syspath, size_t ulen) {
    const char *suf = "/bNumInterfaces";
    const size_t slen = 15;
    char path[384];
    if (ulen + slen + 1u >= sizeof(path)) return 0;
    size_t p = 0;
    for (size_t i = 0; i < ulen; ++i) path[p++] = usb_syspath[i];
    for (size_t i = 0; i < slen; ++i) path[p++] = suf[i];
    path[p] = '\0';

#ifdef OC_USBMGR_HOST_TEST
    int fd = open(path, O_RDONLY | O_CLOEXEC, 0);
#else
    int fd = open(path, OC_O_RDONLY | OC_O_CLOEXEC, 0);
#endif
    if (fd < 0) return 0;
    char buf[16];
    long n = oc_read_retry_eintr(fd, buf, sizeof(buf));
    close(fd);
    if (n <= 0 || n >= (long)sizeof(buf)) return 0;
    size_t i = 0;
    while (i < (size_t)n && (buf[i] == ' ' || buf[i] == '\t')) ++i;
    uint32_t val = 0;
    int digits = 0;
    while (i < (size_t)n && buf[i] >= '0' && buf[i] <= '9') {
        val = val * 10u + (uint32_t)(buf[i] - '0');
        if (val > 255u) return 0;
        digits = 1;
        ++i;
    }
    if (!digits) return 0;
    while (i < (size_t)n) {
        if (buf[i] != '\n' && buf[i] != '\r' && buf[i] != ' ' && buf[i] != '\t') return 0;
        ++i;
    }
    return val;
}

typedef struct {
    uint32_t total_ifaces;
    uint32_t msc_ifaces;
    uint32_t non_msc_ifaces;
    uint32_t unknown_ifaces;
} oc_iface_counts_t;

static size_t syspath_trim_and_basename(const char *usb_syspath, size_t *ulen_out,
                                        const char **base_out) {
    size_t ulen = oc_strlen(usb_syspath);
    while (ulen > 1u && usb_syspath[ulen - 1u] == '/') --ulen;
    size_t start = ulen;
    while (start > 0u && usb_syspath[start - 1u] != '/') --start;
    *ulen_out = ulen;
    *base_out = usb_syspath + start;
    return ulen - start;
}

/* Require exact "<devname>:" prefix (e.g. "1-1.4:1.0") so legacy sysfs entries
 * like "usb_device:usbdev1.2" or "usb_endpoint:..." are ignored cleanly. */
static int is_usb_iface_dir_name(const char *base, size_t blen,
                                 const char *name, size_t nlen) {
    if (blen == 0u || nlen <= blen + 1u) return 0;
    for (size_t i = 0; i < blen; ++i) {
        if (name[i] != base[i]) return 0;
    }
    return name[blen] == ':';
}

static void record_iface_class(const char *usb_syspath, size_t ulen,
                               const char *name, size_t nlen,
                               oc_iface_counts_t *counts) {
    counts->total_ifaces++;
    int cls = read_interface_class_msc(usb_syspath, ulen, name, nlen);
    if (cls > 0) {
        counts->msc_ifaces++;
    } else if (cls == 0) {
        counts->non_msc_ifaces++;
    } else {
        counts->unknown_ifaces++;
    }
}

static int finalize_iface_classification(const char *usb_syspath, size_t ulen,
                                         const oc_iface_counts_t *counts) {
    /* 0 interfaces: usb_device add raced usb_set_configuration(); wait for usb_interface. */
    if (counts->total_ifaces == 0u) return OC_IFACE_UNREADY;
    /* Any non-MSC interface (e.g. MTP/ADB alongside a virtual CD-ROM) -> probe AOA. */
    if (counts->non_msc_ifaces > 0u) return OC_IFACE_PROBE;
    /* Interface class attribute still settling -> skip probe, do not cache_allow. */
    if (counts->unknown_ifaces > 0u) return OC_IFACE_UNREADY;
    /* If bNumInterfaces reports more interfaces than currently present, wait for them. */
    uint32_t expected_ifaces = read_num_interfaces(usb_syspath, ulen);
    if (expected_ifaces > counts->total_ifaces) return OC_IFACE_UNREADY;
    /* All present interfaces are Mass Storage (08) -> pure flash drive / SD reader. */
    return (counts->msc_ifaces == counts->total_ifaces) ? OC_IFACE_PURE_MSC : OC_IFACE_PROBE;
}

/* Parse one Linux getdents64 buffer (bytes [0, dn)) and accumulate interface counts.
 * Returns 0 on valid buffer, -1 on truncated/malformed record. */
static int parse_getdents64_buf(const uint8_t *dbuf, size_t dn,
                                const char *usb_syspath, size_t ulen,
                                const char *base, size_t blen,
                                oc_iface_counts_t *counts) {
    size_t pos = 0;
    while (pos < dn) {
        if (pos + 20u > dn) return -1;
        uint16_t reclen = (uint16_t)dbuf[pos + 16u] |
                          (uint16_t)((uint16_t)dbuf[pos + 17u] << 8);
        if (reclen < 20u || pos + reclen > dn) return -1;
        uint8_t dtype = dbuf[pos + 18u];
        const char *name = (const char *)(dbuf + pos + 19u);
        size_t max_name = (size_t)reclen - 19u;
        size_t nlen = 0;
        while (nlen < max_name && name[nlen] != '\0') ++nlen;
        pos += reclen;
        if (nlen >= max_name) return -1;
        if (dtype != OC_DT_DIR && dtype != OC_DT_UNKNOWN) continue;
        if (!is_usb_iface_dir_name(base, blen, name, nlen)) continue;
        record_iface_class(usb_syspath, ulen, name, nlen, counts);
    }
    return 0;
}

static int classify_usb_interfaces(const char *usb_syspath) {
#ifdef OC_USBMGR_HOST_TEST
    int mocked = oc_test_classify_interfaces(usb_syspath);
    if (mocked != OC_IFACE_MOCK_REAL) return mocked;
    if (!usb_syspath || !usb_syspath[0]) return OC_IFACE_UNREADY;
    size_t ulen = 0;
    const char *base = NULL;
    size_t blen = syspath_trim_and_basename(usb_syspath, &ulen, &base);
    if (blen == 0u) return OC_IFACE_UNREADY;
    DIR *dir = opendir(usb_syspath);
    if (!dir) return OC_IFACE_UNREADY;
    oc_iface_counts_t counts;
    counts.total_ifaces = 0;
    counts.msc_ifaces = 0;
    counts.non_msc_ifaces = 0;
    counts.unknown_ifaces = 0;
    struct dirent *de;
    while ((de = readdir(dir)) != NULL) {
        if (de->d_type != DT_DIR && de->d_type != DT_UNKNOWN) continue;
        const char *name = de->d_name;
        size_t nlen = oc_strlen(name);
        if (!is_usb_iface_dir_name(base, blen, name, nlen)) continue;
        record_iface_class(usb_syspath, ulen, name, nlen, &counts);
    }
    closedir(dir);
    return finalize_iface_classification(usb_syspath, ulen, &counts);
#else
    if (!usb_syspath || !usb_syspath[0]) return OC_IFACE_UNREADY;
    size_t ulen = 0;
    const char *base = NULL;
    size_t blen = syspath_trim_and_basename(usb_syspath, &ulen, &base);
    if (blen == 0u) return OC_IFACE_UNREADY;
    int dfd = open(usb_syspath, OC_O_RDONLY | OC_O_DIRECTORY | OC_O_CLOEXEC, 0);
    if (dfd < 0) return OC_IFACE_UNREADY;
    uint8_t dbuf[1024] __attribute__((aligned(8)));
    oc_iface_counts_t counts;
    counts.total_ifaces = 0;
    counts.msc_ifaces = 0;
    counts.non_msc_ifaces = 0;
    counts.unknown_ifaces = 0;
    int read_err = 0;
    for (;;) {
        long dn = syscall(OC_SYS_GETDENTS64, dfd, dbuf, sizeof(dbuf));
        if (dn < 0) {
            if (OC_ERRNO == OC_EINTR) continue;
            read_err = 1;
            break;
        }
        if (dn == 0) break;
        if ((size_t)dn > sizeof(dbuf) ||
            parse_getdents64_buf(dbuf, (size_t)dn, usb_syspath, ulen, base, blen, &counts) < 0) {
            read_err = 1;
            break;
        }
    }
    close(dfd);
    if (read_err) return OC_IFACE_UNREADY;
    return finalize_iface_classification(usb_syspath, ulen, &counts);
#endif
}

static int is_valid_aoa_proto(uint16_t proto) {
    /* Android Open Accessory defines only protocol versions 1 and 2. */
    return (proto == 1u || proto == 2u) ? 1 : 0;
}

#ifndef OC_USBMGR_HOST_TEST
/* Returns: 1 = >=2 B proto read, 0 = short reply (<2 B), -1 = open() failed, -2 = ioctl() failed. */
static int aoa_open_and_ctrl(const char *devnode, uint16_t *proto_out, int *err_out) {
    int fd = open(devnode, OC_O_RDWR | OC_O_CLOEXEC, 0);
    if (fd < 0) {
        *err_out = OC_ERRNO;
        return -1;
    }
    uint8_t ver[2];
    ver[0] = 0;
    ver[1] = 0;
    oc_usb_ctrl_t ctrl;
    ctrl.bRequestType = 0xC0u; /* USB_DIR_IN | USB_TYPE_VENDOR | USB_RECIP_DEVICE */
    ctrl.bRequest = 51u;       /* AOA_GET_PROTOCOL (read-only) */
    ctrl.wValue = 0u;
    ctrl.wIndex = 0u;
    ctrl.wLength = 2u;
    ctrl.timeout = 200u;
    ctrl.data = ver;
    int rc = ioctl(fd, OC_USBDEVFS_CONTROL, &ctrl);
    int io_err = (rc < 0) ? OC_ERRNO : 0;
    close(fd);
    if (rc < 0) {
        *err_out = io_err;
        return -2;
    }
    if (rc < 2) {
        *err_out = 0;
        return 0;
    }
    *proto_out = (uint16_t)((uint16_t)ver[0] | ((uint16_t)ver[1] << 8));
    *err_out = 0;
    return 1;
}
#endif

static int aoa_is_fast_transient_open_err(int err) {
    return err == OC_ENOENT || err == OC_ENXIO ||
           err == OC_EINTR || err == OC_EBUSY || err == OC_EAGAIN;
}

static int aoa_is_fast_transient_ioctl_err(int err) {
    return err == OC_EINTR || err == OC_EBUSY || err == OC_EAGAIN;
}

/* Single AOA_GET_PROTOCOL attempt:
 *   1  = AOA v1/v2 confirmed
 *   0  = definite non-AOA (EPIPE STALL, short reply, protocol < 1 or > 2, non-transient error)
 *  -1  = fast-failing transient error (open ENOENT/ENXIO/EINTR/EBUSY/EAGAIN, ioctl EINTR/EBUSY/EAGAIN)
 *  -2  = slow transient error (ioctl ETIMEDOUT: already blocked 200 ms, do NOT multiply in-event)
 */
static int probe_aoa_protocol_once(const char *devnode) {
    uint16_t proto = 0;
    int err = 0;
#ifdef OC_USBMGR_HOST_TEST
    int raw = oc_test_probe_aoa(devnode, &proto, &err);
#else
    int raw = aoa_open_and_ctrl(devnode, &proto, &err);
#endif
    if (raw == 1) return is_valid_aoa_proto(proto) ? 1 : 0;
    if (raw == 0) return 0;
    if (raw == -1) return aoa_is_fast_transient_open_err(err) ? -1 : 0;
    if (raw == -2) {
        if (err == OC_ETIMEDOUT) return -2;
        return aoa_is_fast_transient_ioctl_err(err) ? -1 : 0;
    }
    return 0;
}

/* Tri-state AOA probe with brief 20 ms retries strictly on fast-failing transient errors:
 *   1  = AOA v1/v2 confirmed
 *   0  = definite non-AOA
 *  -1  = unresolved transient error (incl. devnode NULL or ETIMEDOUT)
 */
static int probe_aoa_protocol(const char *devnode) {
    if (!devnode || !devnode[0]) return -1;
    int rc = probe_aoa_protocol_once(devnode);
    for (uint32_t retry = 0; rc == -1 && retry < OC_AOA_PROBE_RETRIES; ++retry) {
        oc_usleep(OC_AOA_RETRY_USEC);
        rc = probe_aoa_protocol_once(devnode);
    }
    return (rc < 0) ? -1 : rc;
}

static int should_suppress_udev_device(struct udev_device *dev) {
    init_flags();
    int cp_on = __atomic_load_n(&g_cp_enabled, __ATOMIC_RELAXED);
    int aa_on = __atomic_load_n(&g_aa_enabled, __ATOMIC_RELAXED);
    int wcp_ready = __atomic_load_n(&g_wcp_loaded, __ATOMIC_ACQUIRE);
    /* Factory-WCP CMUs launch usbmgr.so with args="wcp" even when wireless=0;
     * SerialID_BufGetWCP is only ever invoked when jciUSBMGR has WCP enabled. */
    int cp_active = cp_on || wcp_ready;
    if (!cp_active && !aa_on) return 0;
    if (!dev) return 0;

    const char *syspath = udev_device_get_syspath(dev);
    if (!syspath || !syspath[0]) return 0;

    const char *action = udev_device_get_action(dev);
    if (action && oc_streq(action, "remove")) {
        int matched = 0;
        pthread_mutex_lock(&g_lock);
        int exposed = cache_contains_locked(g_exposed, syspath, 1);
        if (exposed) {
            cache_erase_exact_locked(g_suppressed, syspath);
            matched = 0;
        } else {
            matched = cache_contains_locked(g_suppressed, syspath, 1);
        }
        cache_erase_exact_locked(g_allowed, syspath);
        aoa_fail_erase_exact_locked(syspath);
        pthread_mutex_unlock(&g_lock);
        return matched;
    }

    const char *subsys = udev_device_get_subsystem(dev);
    const char *devtype = udev_device_get_devtype(dev);
    if (subsys && oc_streq(subsys, "block")) return 0;

    int is_usb_root = (subsys && devtype &&
                       oc_streq(subsys, "usb") && oc_streq(devtype, "usb_device"));
    /* Only hotplug 'add' on a root usb_device represents a new physical attach that
     * must bypass prior port caches; coldplug (!action), 'change', and child events
     * reuse active caches cleanly. */
    int is_fresh_root = is_usb_root && action && oc_streq(action, "add");
    int is_root_attach = is_usb_root && (!action || oc_streq(action, "add"));

    /* For child events and root 'change'/coldplug events, consult active caches on
     * syspath BEFORE calling udev_device_get_parent_with_subsystem_devtype(). */
    if (!is_fresh_root) {
        pthread_mutex_lock(&g_lock);
        int sup = cache_contains_locked(g_suppressed, syspath, 0);
        int exp = sup ? 0 : cache_contains_locked(g_exposed, syspath, 0);
        int alw = (sup || exp) ? 0 : cache_contains_locked(g_allowed, syspath, 0);
        if (alw && is_root_attach) {
            cache_add_locked(g_exposed, &g_exposed_next, syspath);
        }
        pthread_mutex_unlock(&g_lock);
        if (sup) return 1;
        if (exp || alw) return 0;
    }

    struct udev_device *usb_dev = NULL;
    if (is_usb_root) {
        usb_dev = dev;
    } else {
        reenter_enter();
        usb_dev = udev_device_get_parent_with_subsystem_devtype(dev, "usb", "usb_device");
        reenter_leave();
    }
    if (!usb_dev) return 0;

    const char *usb_syspath = udev_device_get_syspath(usb_dev);
    if (!usb_syspath || !usb_syspath[0]) return 0;

    if (!is_fresh_root) {
        pthread_mutex_lock(&g_lock);
        int sup = cache_contains_locked(g_suppressed, usb_syspath, 0);
        int exp = sup ? 0 : cache_contains_locked(g_exposed, usb_syspath, 0);
        int alw = (sup || exp) ? 0 : cache_contains_locked(g_allowed, usb_syspath, 0);
        if (alw && is_root_attach) {
            cache_add_locked(g_exposed, &g_exposed_next, usb_syspath);
        }
        pthread_mutex_unlock(&g_lock);
        if (sup) return 1;
        if (exp || alw) return 0;
    }

    /* Evaluate freshly BEFORE mutating caches so concurrent child/remove events
     * during an AOA probe or coldplug wait never see a transient cache hole.
     * Never insert hubs/bridges/incomplete devices into g_allowed or g_exposed,
     * because both match descendants by syspath prefix. */
    int suppress = 0;
    int cache_allow = 0;
    int track_exposed = 0;
    int aoa_transient_fail = 0;
    int check_wcp_gen = 0;
    uint32_t seen_wcp_gen = 0;

    /* Never touch USB hubs, root hubs, Mazda hub, or Microchip bridge/SD reader. */
    const char *dev_class = udev_device_get_sysattr_value(usb_dev, "bDeviceClass");
    if (dev_class && oc_streq(dev_class, "09")) goto commit_verdict;

    const char *vid = udev_device_get_sysattr_value(usb_dev, "idVendor");
    const char *pid = udev_device_get_sysattr_value(usb_dev, "idProduct");
    if (!vid || !pid) goto commit_verdict;
    if (oc_streq_ci(vid, "1d6b") || oc_streq_ci(vid, "0508") || oc_streq_ci(vid, "0424")) {
        goto commit_verdict;
    }
    track_exposed = 1;

    /* 1) Apple mobile device: match paired Wireless CarPlay USB serial (UDID). */
    if (oc_streq_ci(vid, "05ac")) {
        if (!cp_active || !is_apple_mobile_pid(pid)) {
            cache_allow = 1;
            if (!cp_active && is_apple_mobile_pid(pid)) {
                check_wcp_gen = 1;
                seen_wcp_gen = 0;
            }
            goto commit_verdict;
        }
        const char *serial = udev_device_get_sysattr_value(usb_dev, "serial");
        if (!serial || !serial[0]) goto commit_verdict;
        /* One-shot bounded coldplug wait (at most once per boot) in case an iPhone
         * is already plugged at boot before SerialID_BufGetWCP arrives. 3-state
         * atomic lets concurrent threads share the same 1.5 s deadline cleanly. */
        if (cp_on && !__atomic_load_n(&g_wcp_loaded, __ATOMIC_ACQUIRE)) {
            int expected = OC_WCP_WAIT_IDLE;
            if (__atomic_compare_exchange_n(&g_wcp_wait_state, &expected, OC_WCP_WAIT_ACTIVE,
                                            0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
                for (uint32_t i = 0; i < OC_WCP_WAIT_ITERS; ++i) {
                    if (__atomic_load_n(&g_wcp_loaded, __ATOMIC_ACQUIRE)) break;
                    oc_usleep(OC_WCP_WAIT_USEC);
                }
                __atomic_store_n(&g_wcp_wait_state, OC_WCP_WAIT_DONE, __ATOMIC_RELEASE);
            } else if (expected == OC_WCP_WAIT_ACTIVE) {
                for (uint32_t i = 0; i < OC_WCP_WAIT_ITERS; ++i) {
                    if (__atomic_load_n(&g_wcp_loaded, __ATOMIC_ACQUIRE) ||
                        __atomic_load_n(&g_wcp_wait_state, __ATOMIC_ACQUIRE) == OC_WCP_WAIT_DONE) {
                        break;
                    }
                    oc_usleep(OC_WCP_WAIT_USEC);
                }
            }
        }
        int wcp_loaded_now = 0;
        uint32_t wcp_gen_now = 0;
        if (wcp_serial_lookup(serial, &wcp_loaded_now, &wcp_gen_now)) {
            suppress = 1;
        } else if (wcp_loaded_now) {
            cache_allow = 1;
            check_wcp_gen = 1;
            seen_wcp_gen = wcp_gen_now;
        }
        goto commit_verdict;
    }

    /* 2) Android AOA device: suppress before jciUSBMGR can issue AOA_START. */
    if (!aa_on) {
        cache_allow = 1;
        goto commit_verdict;
    }
    if (is_aoa_pid(vid, pid)) {
        suppress = 1;
        goto commit_verdict;
    }
    int if_cls = classify_usb_interfaces(usb_syspath);
    if (if_cls == OC_IFACE_UNREADY && is_fresh_root) {
        /* Brief bounded wait (<= 45 ms) so racing usb_set_configuration()
         * interfaces settle before exposing usb_device add to jciUSBMGR. */
        for (uint32_t retry = 0; retry < OC_IFACE_RETRY_ITERS; ++retry) {
            oc_usleep(OC_IFACE_RETRY_USEC);
            if_cls = classify_usb_interfaces(usb_syspath);
            if (if_cls != OC_IFACE_UNREADY) break;
        }
    }
    if (if_cls == OC_IFACE_PURE_MSC) {
        cache_allow = 1;
        goto commit_verdict;
    }
    if (if_cls == OC_IFACE_UNREADY) {
        /* Still unready after brief retry: skip AOA probe and leave cache_allow=0. */
        goto commit_verdict;
    }
    const char *devnode = udev_device_get_devnode(usb_dev);
    int aoa = probe_aoa_protocol(devnode);
    if (aoa > 0) {
        suppress = 1;
    } else if (aoa == 0) {
        cache_allow = 1;
    } else {
        aoa_transient_fail = 1;
    }

commit_verdict:
    pthread_mutex_lock(&g_lock);
    int already_exposed = (!is_fresh_root && track_exposed)
                              ? cache_contains_exact_locked(g_exposed, usb_syspath)
                              : 0;
    if (already_exposed) {
        /* Root attach was already exposed to jciUSBMGR during this physical plug
         * session: never insert into g_suppressed or break an active session so
         * remove is delivered cleanly and the next attach suppresses cleanly. */
        suppress = 0;
    }
    if (suppress) {
        cache_erase_exact_locked(g_allowed, usb_syspath);
        cache_erase_exact_locked(g_exposed, usb_syspath);
        aoa_fail_erase_exact_locked(usb_syspath);
        cache_add_locked(g_suppressed, &g_suppressed_next, usb_syspath);
    } else {
        cache_erase_exact_locked(g_suppressed, usb_syspath);
        if (aoa_transient_fail) {
            uint8_t fails = aoa_fail_record_locked(usb_syspath, is_fresh_root);
            if (fails >= OC_AOA_TRANSIENT_BUDGET) {
                cache_allow = 1;
                aoa_fail_erase_exact_locked(usb_syspath);
            }
        } else {
            aoa_fail_erase_exact_locked(usb_syspath);
        }
        if (cache_allow && (!check_wcp_gen || seen_wcp_gen == g_wcp_gen)) {
            cache_add_locked(g_allowed, &g_allowed_next, usb_syspath);
        } else {
            cache_erase_exact_locked(g_allowed, usb_syspath);
        }
        if (is_root_attach && track_exposed) {
            cache_add_locked(g_exposed, &g_exposed_next, usb_syspath);
        } else if (is_fresh_root) {
            cache_erase_exact_locked(g_exposed, usb_syspath);
        }
    }
    pthread_mutex_unlock(&g_lock);
    return suppress;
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
#ifdef OC_USBMGR_HOST_TEST
    char *next = mock_SerialID_BufGetWCP(
        buf, serial_id, serial_len, bt_mac, bt_mac_len, wf_mac, wf_mac_len,
        friendly_name, friendly_name_len, connect_mode, last_video, last_audio,
        connected_wcp);
#else
    oc_wcp_bufget_fn fn = __atomic_load_n(&g_real_wcp_bufget, __ATOMIC_ACQUIRE);
    if (!fn) {
        fn = (oc_wcp_bufget_fn)dlsym(RTLD_NEXT, "SerialID_BufGetWCP");
        if (!fn) return NULL;
        __atomic_store_n(&g_real_wcp_bufget, fn, __ATOMIC_RELEASE);
    }
    char *next = fn(
        buf, serial_id, serial_len, bt_mac, bt_mac_len, wf_mac, wf_mac_len,
        friendly_name, friendly_name_len, connect_mode, last_video, last_audio,
        connected_wcp);
#endif

    pthread_mutex_lock(&g_lock);
    if (!buf || !next) {
        /* Failed/truncated decode: discard partial stage without clobbering prior table. */
        g_wcp_stage_count = 0;
        g_wcp_stage_slot = 0;
        g_wcp_expected_next = NULL;
        pthread_mutex_unlock(&g_lock);
        return next;
    }
    if (buf != g_wcp_expected_next || g_wcp_stage_slot >= OC_WCP_SLOTS) {
        /* Discard any interrupted prior scan rather than committing partial data. */
        g_wcp_stage_count = 0;
        g_wcp_stage_slot = 0;
    }
    if (serial_id && serial_len && *serial_len > 0 && serial_id[0]) {
        uint32_t slen = *serial_len;
        int has_wcp_macs =
            (bt_mac && bt_mac_len && *bt_mac_len > 0 && bt_mac[0]) &&
            (wf_mac && wf_mac_len && *wf_mac_len > 0 && wf_mac[0]);
        int has_last_wcp = (connected_wcp && *connected_wcp != 0);
        if ((has_wcp_macs || has_last_wcp) && g_wcp_stage_count < OC_WCP_SLOTS) {
            if (slen >= OC_SERIAL_MAX) slen = OC_SERIAL_MAX - 1;
            oc_copy_str(g_wcp_stage[g_wcp_stage_count], OC_SERIAL_MAX, serial_id, slen);
            g_wcp_stage_count++;
        }
    }
    g_wcp_stage_slot++;
    g_wcp_expected_next = next;
    if (g_wcp_stage_slot == OC_WCP_SLOTS) {
        wcp_commit_stage_locked();
        g_wcp_stage_count = 0;
        g_wcp_stage_slot = 0;
        g_wcp_expected_next = NULL;
    }
    pthread_mutex_unlock(&g_lock);

    return next;
}

__attribute__((visibility("default")))
struct udev_device *udev_monitor_receive_device(struct udev_monitor *mon) {
#ifdef OC_USBMGR_HOST_TEST
    struct udev_device *dev = mock_udev_monitor_receive_device(mon);
#else
    oc_udev_recv_fn fn = __atomic_load_n(&g_real_udev_recv, __ATOMIC_ACQUIRE);
    if (!fn) {
        fn = (oc_udev_recv_fn)dlsym(RTLD_NEXT, "udev_monitor_receive_device");
        if (!fn) return NULL;
        __atomic_store_n(&g_real_udev_recv, fn, __ATOMIC_RELEASE);
    }
    struct udev_device *dev = fn(mon);
#endif
    if (dev && should_suppress_udev_device(dev)) {
        udev_device_unref(dev);
        return NULL;
    }
    return dev;
}

__attribute__((visibility("default")))
struct udev_device *udev_device_new_from_syspath(struct udev *udev, const char *syspath) {
#ifdef OC_USBMGR_HOST_TEST
    struct udev_device *dev = mock_udev_device_new_from_syspath(udev, syspath);
#else
    oc_udev_syspath_fn fn = __atomic_load_n(&g_real_udev_syspath, __ATOMIC_ACQUIRE);
    if (!fn) {
        fn = (oc_udev_syspath_fn)dlsym(RTLD_NEXT, "udev_device_new_from_syspath");
        if (!fn) return NULL;
        __atomic_store_n(&g_real_udev_syspath, fn, __ATOMIC_RELEASE);
    }
    struct udev_device *dev = fn(udev, syspath);
#endif
    if (dev && !reenter_active() && should_suppress_udev_device(dev)) {
        udev_device_unref(dev);
        return NULL;
    }
    return dev;
}

#ifdef OC_USBMGR_HOST_TEST
int oc_usbmgr_test_parse_getdents64(const uint8_t *dbuf, size_t dn, const char *usb_syspath) {
    if (!usb_syspath || !usb_syspath[0]) return OC_IFACE_UNREADY;
    size_t ulen = 0;
    const char *base = NULL;
    size_t blen = syspath_trim_and_basename(usb_syspath, &ulen, &base);
    if (blen == 0u) return OC_IFACE_UNREADY;
    oc_iface_counts_t counts;
    counts.total_ifaces = 0;
    counts.msc_ifaces = 0;
    counts.non_msc_ifaces = 0;
    counts.unknown_ifaces = 0;
    if (parse_getdents64_buf(dbuf, dn, usb_syspath, ulen, base, blen, &counts) < 0) {
        return OC_IFACE_UNREADY;
    }
    return finalize_iface_classification(usb_syspath, ulen, &counts);
}

void oc_usbmgr_test_reset(void) {
    pthread_mutex_lock(&g_lock);
    g_flags_init = 0;
    g_cp_enabled = 0;
    g_aa_enabled = 0;
    g_wcp_count = 0;
    g_wcp_gen = 0;
    g_wcp_loaded = 0;
    g_wcp_wait_state = OC_WCP_WAIT_IDLE;
    g_wcp_stage_count = 0;
    g_wcp_stage_slot = 0;
    g_wcp_expected_next = NULL;
    g_suppressed_next = 0;
    g_allowed_next = 0;
    g_exposed_next = 0;
    g_aoa_fail_next = 0;
    for (uint32_t i = 0; i < OC_WCP_SLOTS; ++i) {
        g_wcp_serials[i][0] = '\0';
        g_wcp_stage[i][0] = '\0';
    }
    for (uint32_t i = 0; i < OC_CACHE_MAX; ++i) {
        g_suppressed[i][0] = '\0';
        g_allowed[i][0] = '\0';
        g_exposed[i][0] = '\0';
        g_aoa_fail_paths[i][0] = '\0';
        g_aoa_fail_counts[i] = 0;
    }
    for (uint32_t i = 0; i < OC_REENTER_MAX; ++i) {
        g_reenter_depth[i] = 0;
    }
    pthread_mutex_unlock(&g_lock);
}
#endif

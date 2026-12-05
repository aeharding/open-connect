/* SPDX-License-Identifier: AGPL-3.0-or-later */
/*
 * Boot-scoped Android Auto multi-touch interposer for Mazda v74 jciAAPA.
 *
 * Loaded directly by Service Manager in place of /jci/aapa/blmjciaapa.so
 * (DT_NEEDED pulls in blmjciaapa.so so sm_svclauncher resolves
 * GetServiceInterfaces transparently, identical to touch-disable.so).
 *
 * Interposes only public C symbols from libaap_interface.so (no private C++
 * ABI offsets, no /etc bind mounts, no wrapper scripts):
 *
 * Verified stock v74 libaap_interface.so ABI:
 *    All session APIs take AAP_SessionHandle* (a pointer to the caller's
 *    session handle slot, e.g. &RaceAap::m_handle at this+4).
 *    libaap_interface.so dereferences *handle_ptr internally on every call
 *    (aap_create_session, aap_send_stream_focus_state, aap_send_touch_input,
 *    aap_stop_session, aap_destroy_session).
 *
 * 1. aap_create_session:
 *    Splices <touch_screen> (use_internally=FALSE, CAPACITIVE), optional HUD
 *    <navigation> subscription, and optional <resolution><density> override
 *    (120/110 DPI via /tmp/open-connect/feature/aa-density) into a private RAM
 *    copy of /etc/aap_system_attributes*.xml so aap_service advertises them to
 *    the phone without /etc bind mounts or spawning an unfocused reader thread.
 *    Starts our dedicated evdev Type-B multi-touch reader thread on
 *    /dev/input/filtered-touchscreen0 when aa-touch.on is staged.
 *
 * 2. aap_send_stream_focus_state / aap_stop_session:
 *    Tracks AAP_STREAM_VIDEO (0x0a00) focus transitions (0x907 projected vs
 *    0x908/0x909 native) for the active session handle. Releases any in-flight
 *    pointers cleanly (PTR_UP/UP) before handing focus back to native Mazda UI,
 *    and ignores an in-progress finger held across focus entry until release.
 *
 * 3. aap_destroy_session:
 *    Releases any active pointers, signals and closes the stop pipe before
 *    joining the reader thread, and clears session state for the matching
 *    handle before tearing down the OEM session.
 *
 * ELF constraint for Mazda v74 glibc 2.13:
 *    Do NOT use __attribute__((constructor)) / .init_array. Combined with
 *    -z now (BIND_NOW), glibc 2.13's ELF_DYNAMIC_DO_REL misapplies DT_RELCOUNT
 *    across DT_JMPREL and skips binding rel.plt[0]. Keep DT_RELCOUNT == 0 and
 *    initialize synchronization primitives lazily via atomics.
 */
#include "aa-internal.h"

#ifdef OC_AA_TOUCH_HOST_TEST
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <stdlib.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>
#include <stdio.h>
#define OC_ERRNO errno
#define OC_O_RDONLY O_RDONLY
#define OC_O_WRONLY O_WRONLY
#define OC_O_CREAT O_CREAT
#define OC_O_EXCL O_EXCL
#define OC_O_TRUNC O_TRUNC
#define OC_O_NONBLOCK O_NONBLOCK
#define OC_O_NOFOLLOW O_NOFOLLOW
#define OC_O_CLOEXEC O_CLOEXEC
#define OC_F_SETFD F_SETFD
#define OC_FD_CLOEXEC FD_CLOEXEC
#define OC_POLLIN POLLIN
#define OC_POLLERR POLLERR
#define OC_POLLHUP POLLHUP
#define OC_POLLNVAL POLLNVAL
#define OC_EAGAIN EAGAIN
#define OC_EINTR EINTR
#define OC_EWOULDBLOCK EWOULDBLOCK
#define OC_CLOCK_MONOTONIC CLOCK_MONOTONIC
typedef pthread_mutex_t oc_mutex_t;
typedef pthread_t oc_thread_t;
typedef struct pollfd oc_pollfd_t;
typedef struct timespec oc_timespec_t;
typedef ssize_t oc_ssize_t;
#else
#define RTLD_NEXT ((void *)-1)
#define OC_O_RDONLY 0
#define OC_O_WRONLY 1
#define OC_O_CREAT 0100
#define OC_O_EXCL 0200
#define OC_O_TRUNC 01000
#define OC_O_NONBLOCK 04000
#define OC_O_NOFOLLOW 0100000
#define OC_O_CLOEXEC 02000000
#define OC_F_SETFD 2
#define OC_FD_CLOEXEC 1
#define OC_POLLIN 0x0001
#define OC_POLLERR 0x0008
#define OC_POLLHUP 0x0010
#define OC_POLLNVAL 0x0020
#define OC_EINTR 4
#define OC_EAGAIN 11
#define OC_EWOULDBLOCK 11
#define OC_CLOCK_MONOTONIC 1
#define OC_SYS_GETDENTS64 217

typedef struct {
    long long opaque[16];
} oc_mutex_t;

typedef unsigned long oc_thread_t;

typedef struct {
    int fd;
    short events;
    short revents;
} oc_pollfd_t;

typedef struct {
    long tv_sec;
    long tv_nsec;
} oc_timespec_t;

typedef long oc_ssize_t;

extern void *dlsym(void *handle, const char *symbol);
extern int *__errno_location(void);
#define OC_ERRNO (*__errno_location())

extern int pthread_mutex_init(oc_mutex_t *m, const void *attr);
extern int pthread_mutex_lock(oc_mutex_t *m);
extern int pthread_mutex_unlock(oc_mutex_t *m);
extern int pthread_create(oc_thread_t *t, const void *attr, void *(*fn)(void *), void *arg);
extern int pthread_join(oc_thread_t t, void **retval);

extern int open(const char *path, int flags, ...);
extern int close(int fd);
extern int fcntl(int fd, int cmd, ...);
extern oc_ssize_t read(int fd, void *buf, size_t count);
extern oc_ssize_t write(int fd, const void *buf, size_t count);
extern int pipe(int fds[2]);
extern int poll(oc_pollfd_t *fds, unsigned long nfds, int timeout);
extern int ioctl(int fd, unsigned long req, ...);
extern int unlink(const char *path);
extern int rename(const char *oldpath, const char *newpath);
extern int clock_gettime(int clk_id, oc_timespec_t *tp);
extern long syscall(long num, ...);
#endif

#define OC_POLL_STOP (OC_POLLIN | OC_POLLHUP | OC_POLLERR | OC_POLLNVAL)

#ifndef OC_AA_TOUCH_DIAG_PATH
#define OC_AA_TOUCH_DIAG_PATH "/tmp/open-connect/touch-aa.diag"
#endif
#ifndef OC_AA_TOUCH_DIAG_TMP_PATH
#define OC_AA_TOUCH_DIAG_TMP_PATH "/tmp/open-connect/touch-aa.diag.tmp"
#endif
#ifndef OC_AA_TOUCH_DIAG_PERIOD_MS
#define OC_AA_TOUCH_DIAG_PERIOD_MS 5000u
#endif
#ifndef OC_AA_TOUCH_DIAG_UP_DEBOUNCE_MS
#define OC_AA_TOUCH_DIAG_UP_DEBOUNCE_MS 250u
#endif

/* Linux ARMv7 32-bit evdev wire format (16 bytes) and constants. */
typedef struct {
    uint32_t tv_sec;
    uint32_t tv_usec;
    uint16_t type;
    uint16_t code;
    int32_t value;
} oc_input_event_t;

typedef struct {
    int32_t value;
    int32_t minimum;
    int32_t maximum;
    int32_t fuzz;
    int32_t flat;
    int32_t resolution;
} oc_absinfo_t;

enum {
    OC_EV_SYN = 0x00,
    OC_EV_KEY = 0x01,
    OC_EV_ABS = 0x03,
    OC_SYN_REPORT = 0,
    OC_SYN_DROPPED = 3,
    OC_BTN_TOUCH = 0x14a,
    OC_ABS_X = 0x00,
    OC_ABS_Y = 0x01,
    OC_ABS_MT_SLOT = 0x2f,
    OC_ABS_MT_POSITION_X = 0x35,
    OC_ABS_MT_POSITION_Y = 0x36,
    OC_ABS_MT_TRACKING_ID = 0x39
};

#define OC_EVIOCGKEY_64 0x80404518UL
#define OC_EVIOCGABS_MT_SLOT 0x8018456fUL
#define OC_EVIOCGMTSLOTS_10 0x802c450aUL

/* Mazda v74 AAP_TouchEvent wire layout (136 bytes, verified against aap_service). */
#define OC_MAX_FINGERS 10
#define OC_DISPLAY_W 800u
#define OC_DISPLAY_H 480u
#define OC_RAW_DIV 4099u

typedef struct oc_aap_touch_event {
    uint32_t device_type;
    uint32_t finger_count;
    uint32_t x[OC_MAX_FINGERS];
    uint32_t y[OC_MAX_FINGERS];
    uint32_t pointer_id[OC_MAX_FINGERS];
    uint32_t action;
    uint32_t action_index;
} oc_aap_touch_event_t;

enum {
    OC_AAP_TOUCH_DOWN = 1,
    OC_AAP_TOUCH_UP = 2,
    OC_AAP_TOUCH_MOVE = 3,
    OC_AAP_TOUCH_PTR_DOWN = 4,
    OC_AAP_TOUCH_PTR_UP = 5
};

enum {
    OC_AAP_STREAM_VIDEO = 0x0a00u,
    OC_AAP_VIDEO_PROJECTED = 0x0907u,
    OC_AAP_VIDEO_NATIVE = 0x0908u,
    OC_AAP_VIDEO_NATIVE_TRANSIENT = 0x0909u
};

typedef int (*aap_create_fn)(const char *xml, void *a1, void *cbs, void *handle_out);
typedef int (*aap_stop_fn)(void *handle);
typedef int (*aap_destroy_fn)(void *handle);
typedef int (*aap_focus_fn)(void *handle, uint32_t stream_type, uint32_t stream_state,
                            uint8_t unsolicited);
typedef int (*aap_touch_fn)(void *handle, const oc_aap_touch_event_t *evt);

#ifdef OC_AA_TOUCH_HOST_TEST
extern int mock_aap_create_session(const char *xml, void *a1, void *cbs, void *handle_out);
extern int mock_aap_stop_session(void *handle);
extern int mock_aap_destroy_session(void *handle);
extern int mock_aap_send_stream_focus_state(void *handle, uint32_t stream_type,
                                            uint32_t stream_state, uint8_t unsolicited);
extern int mock_aap_send_touch_input(void *handle, const oc_aap_touch_event_t *evt);
extern int mock_open_touch_dev(void);
extern const char *mock_xml_out_path(void);
extern const char *mock_xml_tmp_path(void);
extern int mock_xml_in_allowed(const char *path);
#endif

typedef struct {
    int32_t id;
    int32_t x;
    int32_t y;
    int32_t pid;
} oc_finger_t;

typedef struct {
    oc_finger_t slots[OC_MAX_FINGERS];
    int n_active;
} oc_mt_state_t;

typedef struct {
    int slot;
    oc_finger_t fg;
} oc_snap_entry_t;

static aap_create_fn real_aap_create;
static aap_stop_fn real_aap_stop;
static aap_destroy_fn real_aap_destroy;
static aap_focus_fn real_aap_focus;
static aap_touch_fn real_aap_touch;

/*
 * Lock order (strictly acyclic):
 *   g_xml_lock  — standalone leaf mutex for XML splice temp-file creation.
 *   g_send_lock — outer mutex serializing aap_send_touch_input calls and
 *                 focus-loss / stop / destroy pointer releases.
 *   g_diag_lock — standalone outer mutex serializing touch-aa.diag snapshots
 *                 and atomic .tmp -> rename() writes; NEVER acquired while
 *                 holding g_send_lock, g_lock, or g_xml_lock.
 *   g_lock      — strict inner leaf mutex for session/focus/thread/g_sent/g_diag
 *                 state; NEVER held across OEM calls, file I/O, or pthread_join.
 */
static oc_mutex_t g_xml_lock;
static oc_mutex_t g_send_lock;
static oc_mutex_t g_diag_lock;
static oc_mutex_t g_lock;
static int g_sync_state; /* 0 = uninit, 1 = initing, 2 = ready */
static int g_touch_enabled; /* 0 = unchecked, 1 = disabled, 2 = enabled */
static int g_density_mode; /* 0 = unchecked, 1 = disabled, 2 = 120, 3 = 110 */

static void *g_session;
static int g_video_focus;
static uint32_t g_focus_gen;
static oc_mt_state_t g_sent;
static int g_thread_alive;
static oc_thread_t g_thread;
static int g_stop_pipe[2] = {-1, -1};

typedef struct {
    uint32_t open_ok;
    uint32_t open_err;
    uint32_t dev_err;
    uint32_t syn_drop;
    uint32_t wait_rel;
    uint32_t wait_btn;
    uint32_t frames;
    uint32_t coal;
    uint32_t dedup;
    uint32_t sent;
    uint32_t send_err;
    uint32_t ipc_sum;
    uint32_t ipc_max;
    uint32_t b10;
    uint32_t b25;
    uint32_t b50;
    uint32_t b100;
    uint32_t b100p;
    uint32_t tui_supp;
    uint32_t ready_ms;
    uint32_t ready_ok;
} oc_aa_touch_diag_t;

static oc_aa_touch_diag_t g_diag;
static uint32_t g_diag_seq;
static uint32_t g_diag_err_seq;

#ifdef OC_AA_TOUCH_HOST_TEST
static char g_test_touch_diag_path[256];
static char g_test_touch_diag_tmp[256];
static uint32_t g_test_touch_diag_writes;
static uint32_t g_test_touch_dispatched;
static uint32_t g_test_touch_mono_offset_ms;
static uint32_t g_test_touch_mono_frozen;
static uint32_t g_test_touch_mono_frozen_ms;
#endif

void oc_aa_zero(void *dst, size_t n) {
    uint8_t *p = (uint8_t *)dst;
    for (size_t i = 0; i < n; ++i) p[i] = 0;
}

void oc_aa_copy(void *dst, const void *src, size_t n) {
    uint8_t *d = (uint8_t *)dst;
    const uint8_t *s = (const uint8_t *)src;
    for (size_t i = 0; i < n; ++i) d[i] = s[i];
}

size_t oc_aa_strlen(const char *s) {
    size_t n = 0;
    while (s[n]) ++n;
    return n;
}

int oc_aa_streq(const char *a, const char *b) {
    if (!a || !b) return 0;
    while (*a && *b && *a == *b) {
        ++a;
        ++b;
    }
    return *a == 0 && *b == 0;
}

void oc_aa_strlcpy(char *dst, const char *src, size_t cap) {
    if (!dst || cap == 0) return;
    size_t i = 0;
    if (src) {
        while (i + 1u < cap && src[i]) {
            dst[i] = src[i];
            ++i;
        }
    }
    dst[i] = '\0';
}

size_t oc_aa_diag_str(char *dst, size_t cap, size_t pos, const char *s) {
    while (*s && pos + 1u < cap) dst[pos++] = *s++;
    if (pos < cap) dst[pos] = '\0';
    return pos;
}

size_t oc_aa_diag_u32(char *dst, size_t cap, size_t pos, uint32_t v) {
    static const uint32_t p10[10] = {
        1000000000u, 100000000u, 10000000u, 1000000u, 100000u,
        10000u, 1000u, 100u, 10u, 1u
    };
    int started = 0;
    for (unsigned i = 0; i < 10u; ++i) {
        unsigned d = 0u;
        while (v >= p10[i]) {
            v -= p10[i];
            ++d;
        }
        if (d || started || i == 9u) {
            started = 1;
            if (pos + 1u < cap) dst[pos++] = (char)('0' + d);
        }
    }
    if (pos < cap) dst[pos] = '\0';
    return pos;
}

size_t oc_aa_diag_kv(char *dst, size_t cap, size_t pos, const char *k, uint32_t v) {
    if (pos > 0u) pos = oc_aa_diag_str(dst, cap, pos, " ");
    pos = oc_aa_diag_str(dst, cap, pos, k);
    pos = oc_aa_diag_str(dst, cap, pos, "=");
    return oc_aa_diag_u32(dst, cap, pos, v);
}

int oc_aa_write_atomic_file(const char *tmp_path, const char *dst_path,
                            const char *buf, size_t len) {
    int fd = open(tmp_path,
                  OC_O_WRONLY | OC_O_CREAT | OC_O_TRUNC | OC_O_NOFOLLOW | OC_O_NONBLOCK |
                      OC_O_CLOEXEC,
                  0644);
    if (fd < 0) return 0;
    size_t off = 0u;
    int ok = 1;
    while (off < len) {
        oc_ssize_t n = write(fd, buf + off, len - off);
        if (n < 0 && OC_ERRNO == OC_EINTR) continue;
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

#define zero_mem oc_aa_zero
#define copy_mem oc_aa_copy
#define str_len  oc_aa_strlen
#define str_eq   oc_aa_streq

#ifdef OC_AA_TOUCH_HOST_TEST
#ifdef OC_AA_HUD_HOST_TEST
extern int mock_touch_enabled(void);
#else
__attribute__((weak)) int mock_touch_enabled(void) { return 1; }
#endif
__attribute__((weak)) const char *mock_aa_density_dpi(void) { return NULL; }
__attribute__((weak)) const char *mock_aa_density_flag_path(void) { return NULL; }
#endif

static int touch_enabled(void) {
#ifdef OC_AA_TOUCH_HOST_TEST
    (void)g_touch_enabled;
    return mock_touch_enabled();
#else
    int s = __atomic_load_n(&g_touch_enabled, __ATOMIC_ACQUIRE);
    if (s != 0) return s == 2;
    static const char kFlag[] = "/tmp/open-connect/feature/aa-touch.on";
    int fd = open(kFlag, OC_O_RDONLY | OC_O_CLOEXEC, 0);
    if (fd >= 0) {
        close(fd);
        __atomic_store_n(&g_touch_enabled, 2, __ATOMIC_RELEASE);
        return 1;
    }
    __atomic_store_n(&g_touch_enabled, 1, __ATOMIC_RELEASE);
    return 0;
#endif
}

static int parse_aa_density_dpi(const char *s, size_t n) {
    if (n == 4u && s[3] == '\n') n = 3u;
    if (n != 3u) return 0;
    if (s[0] == '1' && s[1] == '2' && s[2] == '0') return 120;
    if (s[0] == '1' && s[1] == '1' && s[2] == '0') return 110;
    return 0;
}

static int read_aa_density_file(const char *path) {
    int fd = open(path, OC_O_RDONLY | OC_O_NOFOLLOW | OC_O_NONBLOCK | OC_O_CLOEXEC, 0);
    if (fd < 0) return 0;
    char buf[16];
    zero_mem(buf, sizeof(buf));
    size_t total = 0;
    int ok = 1;
    for (;;) {
        if (total >= sizeof(buf)) {
            ok = 0;
            break;
        }
        oc_ssize_t r = read(fd, buf + total, sizeof(buf) - total);
        if (r < 0) {
            if (OC_ERRNO == OC_EINTR) continue;
            ok = 0;
            break;
        }
        if (r == 0) break;
        total += (size_t)r;
    }
    if (close(fd) < 0) ok = 0;
    return ok ? parse_aa_density_dpi(buf, total) : 0;
}

static int aa_density_dpi(void) {
#ifdef OC_AA_TOUCH_HOST_TEST
    (void)g_density_mode;
    const char *flag_path = mock_aa_density_flag_path();
    if (flag_path) return read_aa_density_file(flag_path);
    const char *s = mock_aa_density_dpi();
    if (!s) return 0;
    return parse_aa_density_dpi(s, str_len(s));
#else
    int s = __atomic_load_n(&g_density_mode, __ATOMIC_ACQUIRE);
    if (s != 0) return s == 2 ? 120 : (s == 3 ? 110 : 0);
    static const char kFlag[] = "/tmp/open-connect/feature/aa-density";
    int dpi = read_aa_density_file(kFlag);
    int mode = (dpi == 120) ? 2 : ((dpi == 110) ? 3 : 1);
    __atomic_store_n(&g_density_mode, mode, __ATOMIC_RELEASE);
    return dpi;
#endif
}

static int match_at(const char *hay, size_t hlen, size_t pos, const char *needle, size_t nlen) {
    if (pos + nlen > hlen) return 0;
    for (size_t j = 0; j < nlen; ++j) {
        if (hay[pos + j] != needle[j]) return 0;
    }
    return 1;
}

/* Substring search skipping XML comments (<!-- ... -->). Unclosed comment stops scan. */
static const char *find_xml_sub(const char *hay, size_t hlen, const char *needle) {
    size_t nlen = str_len(needle);
    if (!nlen || nlen > hlen) return NULL;
    size_t i = 0;
    while (i + nlen <= hlen) {
        if (match_at(hay, hlen, i, "<!--", 4)) {
            size_t j = i + 4;
            int closed = 0;
            while (j + 3 <= hlen) {
                if (match_at(hay, hlen, j, "-->", 3)) {
                    i = j + 3;
                    closed = 1;
                    break;
                }
                ++j;
            }
            if (!closed) return NULL;
            continue;
        }
        if (match_at(hay, hlen, i, needle, nlen)) return hay + i;
        ++i;
    }
    return NULL;
}

static void mt_init(oc_mt_state_t *s) {
    for (int i = 0; i < OC_MAX_FINGERS; ++i) {
        s->slots[i].id = -1;
        s->slots[i].x = 0;
        s->slots[i].y = 0;
        s->slots[i].pid = -1;
    }
    s->n_active = 0;
}

static int32_t alloc_pointer_id(const oc_snap_entry_t *live, int n_live) {
    for (int32_t pid = 0; pid < OC_MAX_FINGERS; ++pid) {
        int used = 0;
        for (int j = 0; j < n_live; ++j) {
            if (live[j].fg.pid == pid) {
                used = 1;
                break;
            }
        }
        if (!used) return pid;
    }
    return 0;
}

static void mt_recount(oc_mt_state_t *s) {
    int n = 0;
    for (int i = 0; i < OC_MAX_FINGERS; ++i) {
        if (s->slots[i].id >= 0) ++n;
    }
    s->n_active = n;
}

static void ensure_sync(void) {
    if (__atomic_load_n(&g_sync_state, __ATOMIC_ACQUIRE) == 2) return;
    int expected = 0;
    if (__atomic_compare_exchange_n(&g_sync_state, &expected, 1, 0,
                                    __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
        pthread_mutex_init(&g_xml_lock, NULL);
        pthread_mutex_init(&g_send_lock, NULL);
        pthread_mutex_init(&g_diag_lock, NULL);
        pthread_mutex_init(&g_lock, NULL);
        mt_init(&g_sent);
        __atomic_store_n(&g_sync_state, 2, __ATOMIC_RELEASE);
        return;
    }
    while (__atomic_load_n(&g_sync_state, __ATOMIC_ACQUIRE) != 2) {
        __asm__ volatile("" ::: "memory");
    }
}

static int touch_mono_ms(uint32_t *out) {
#ifdef OC_AA_TOUCH_HOST_TEST
    if (__atomic_load_n(&g_test_touch_mono_frozen, __ATOMIC_ACQUIRE)) {
        *out = __atomic_load_n(&g_test_touch_mono_frozen_ms, __ATOMIC_ACQUIRE)
               + __atomic_load_n(&g_test_touch_mono_offset_ms, __ATOMIC_ACQUIRE);
        return 1;
    }
#endif
    oc_timespec_t ts;
    if (clock_gettime(OC_CLOCK_MONOTONIC, &ts) != 0) return 0;
    /* Exact for 0..999999999 without pulling in libgcc division helpers. */
    uint32_t ns = (ts.tv_nsec >= 0 && ts.tv_nsec < 1000000000L) ? (uint32_t)ts.tv_nsec : 0u;
    uint32_t ms = (uint32_t)(((uint64_t)ns * 1125899907ULL) >> 50);
    *out = (uint32_t)ts.tv_sec * 1000u + ms;
#ifdef OC_AA_TOUCH_HOST_TEST
    *out += __atomic_load_n(&g_test_touch_mono_offset_ms, __ATOMIC_ACQUIRE);
#endif
    return 1;
}

static size_t format_touch_diag(char buf[512], const oc_aa_touch_diag_t *d, uint32_t ts_ms) {
    size_t pos = 0u;
    pos = oc_aa_diag_kv(buf, 512u, pos, "open_ok", d->open_ok);
    pos = oc_aa_diag_kv(buf, 512u, pos, "open_err", d->open_err);
    pos = oc_aa_diag_kv(buf, 512u, pos, "dev_err", d->dev_err);
    pos = oc_aa_diag_kv(buf, 512u, pos, "syn_drop", d->syn_drop);
    pos = oc_aa_diag_kv(buf, 512u, pos, "wait_rel", d->wait_rel);
    pos = oc_aa_diag_kv(buf, 512u, pos, "wait_btn", d->wait_btn);
    pos = oc_aa_diag_kv(buf, 512u, pos, "frames", d->frames);
    pos = oc_aa_diag_kv(buf, 512u, pos, "coal", d->coal);
    pos = oc_aa_diag_kv(buf, 512u, pos, "dedup", d->dedup);
    pos = oc_aa_diag_kv(buf, 512u, pos, "sent", d->sent);
    pos = oc_aa_diag_kv(buf, 512u, pos, "send_err", d->send_err);
    pos = oc_aa_diag_kv(buf, 512u, pos, "ipc_sum", d->ipc_sum);
    pos = oc_aa_diag_kv(buf, 512u, pos, "ipc_max", d->ipc_max);
    pos = oc_aa_diag_kv(buf, 512u, pos, "b10", d->b10);
    pos = oc_aa_diag_kv(buf, 512u, pos, "b25", d->b25);
    pos = oc_aa_diag_kv(buf, 512u, pos, "b50", d->b50);
    pos = oc_aa_diag_kv(buf, 512u, pos, "b100", d->b100);
    pos = oc_aa_diag_kv(buf, 512u, pos, "b100p", d->b100p);
    pos = oc_aa_diag_kv(buf, 512u, pos, "tui_supp", d->tui_supp);
    pos = oc_aa_diag_kv(buf, 512u, pos, "ready_ms", d->ready_ms);
    pos = oc_aa_diag_kv(buf, 512u, pos, "ready_ok", d->ready_ok);
    pos = oc_aa_diag_kv(buf, 512u, pos, "ts_ms", ts_ms);
    pos = oc_aa_diag_str(buf, 512u, pos, "\n");
    return pos;
}

__attribute__((noinline))
static void touch_diag_flush(uint32_t *seq_out, uint32_t *err_seq_out) {
    ensure_sync();
    pthread_mutex_lock(&g_diag_lock);

    oc_aa_touch_diag_t d;
    uint32_t seq = 0u, eseq = 0u;
    pthread_mutex_lock(&g_lock);
    copy_mem(&d, &g_diag, sizeof(d));
    seq = g_diag_seq;
    eseq = g_diag_err_seq;
    pthread_mutex_unlock(&g_lock);

    uint32_t now = 0u;
    (void)touch_mono_ms(&now);

    char buf[512];
    size_t pos = format_touch_diag(buf, &d, now);

#ifdef OC_AA_TOUCH_HOST_TEST
    if (g_test_touch_diag_path[0] && g_test_touch_diag_tmp[0]) {
        if (oc_aa_write_atomic_file(g_test_touch_diag_tmp, g_test_touch_diag_path, buf, pos)) {
            __atomic_add_fetch(&g_test_touch_diag_writes, 1u, __ATOMIC_RELEASE);
        }
    }
#else
    static const char kDiag[] = OC_AA_TOUCH_DIAG_PATH;
    static const char kDiagTmp[] = OC_AA_TOUCH_DIAG_TMP_PATH;
    (void)oc_aa_write_atomic_file(kDiagTmp, kDiag, buf, pos);
#endif

    pthread_mutex_unlock(&g_diag_lock);
    if (seq_out) *seq_out = seq;
    if (err_seq_out) *err_seq_out = eseq;
}

#ifdef OC_AA_TOUCH_HOST_TEST
void oc_test_touch_set_diag_paths(const char *path, const char *tmp_path) {
    ensure_sync();
    pthread_mutex_lock(&g_diag_lock);
    oc_aa_strlcpy(g_test_touch_diag_path, path ? path : "", sizeof(g_test_touch_diag_path));
    oc_aa_strlcpy(g_test_touch_diag_tmp, tmp_path ? tmp_path : "", sizeof(g_test_touch_diag_tmp));
    __atomic_store_n(&g_test_touch_diag_writes, 0u, __ATOMIC_RELEASE);
    pthread_mutex_unlock(&g_diag_lock);
}

uint32_t oc_test_touch_diag_writes(void) {
    ensure_sync();
    pthread_mutex_lock(&g_diag_lock);
    uint32_t n = __atomic_load_n(&g_test_touch_diag_writes, __ATOMIC_ACQUIRE);
    pthread_mutex_unlock(&g_diag_lock);
    return n;
}

uint32_t oc_test_touch_dispatched(void) {
    return __atomic_load_n(&g_test_touch_dispatched, __ATOMIC_ACQUIRE);
}

void oc_test_touch_advance_mono_ms(uint32_t delta_ms) {
    __atomic_add_fetch(&g_test_touch_mono_offset_ms, delta_ms, __ATOMIC_ACQ_REL);
}

void oc_test_touch_freeze_mono(int freeze) {
    if (freeze) {
        __atomic_store_n(&g_test_touch_mono_frozen, 0u, __ATOMIC_RELEASE);
        uint32_t now = 0u;
        (void)touch_mono_ms(&now);
        uint32_t off = __atomic_load_n(&g_test_touch_mono_offset_ms, __ATOMIC_ACQUIRE);
        __atomic_store_n(&g_test_touch_mono_frozen_ms, now - off, __ATOMIC_RELEASE);
        __atomic_store_n(&g_test_touch_mono_frozen, 1u, __ATOMIC_RELEASE);
    } else {
        __atomic_store_n(&g_test_touch_mono_frozen, 0u, __ATOMIC_RELEASE);
    }
}

void oc_test_touch_reset_diag(void) {
    ensure_sync();
    pthread_mutex_lock(&g_diag_lock);
    pthread_mutex_lock(&g_lock);
    zero_mem(&g_diag, sizeof(g_diag));
    g_diag_seq = 0u;
    g_diag_err_seq = 0u;
    pthread_mutex_unlock(&g_lock);
    __atomic_store_n(&g_test_touch_diag_writes, 0u, __ATOMIC_RELEASE);
    __atomic_store_n(&g_test_touch_dispatched, 0u, __ATOMIC_RELEASE);
    __atomic_store_n(&g_test_touch_mono_offset_ms, 0u, __ATOMIC_RELEASE);
    __atomic_store_n(&g_test_touch_mono_frozen, 0u, __ATOMIC_RELEASE);
    __atomic_store_n(&g_test_touch_mono_frozen_ms, 0u, __ATOMIC_RELEASE);
    pthread_mutex_unlock(&g_diag_lock);
}

size_t oc_test_touch_format_max(char buf[512]) {
    oc_aa_touch_diag_t d;
    d.open_ok = 0xffffffffu;
    d.open_err = 0xffffffffu;
    d.dev_err = 0xffffffffu;
    d.syn_drop = 0xffffffffu;
    d.wait_rel = 0xffffffffu;
    d.wait_btn = 0xffffffffu;
    d.frames = 0xffffffffu;
    d.coal = 0xffffffffu;
    d.dedup = 0xffffffffu;
    d.sent = 0xffffffffu;
    d.send_err = 0xffffffffu;
    d.ipc_sum = 0xffffffffu;
    d.ipc_max = 0xffffffffu;
    d.b10 = 0xffffffffu;
    d.b25 = 0xffffffffu;
    d.b50 = 0xffffffffu;
    d.b100 = 0xffffffffu;
    d.b100p = 0xffffffffu;
    d.tui_supp = 0xffffffffu;
    d.ready_ms = 0xffffffffu;
    d.ready_ok = 1u;
    return format_touch_diag(buf, &d, 0xffffffffu);
}
#endif

#ifndef OC_AA_TOUCH_HOST_TEST
static void *resolve_next(void **slot, const char *name) {
    void *fn = __atomic_load_n(slot, __ATOMIC_ACQUIRE);
    if (!fn) {
        fn = dlsym(RTLD_NEXT, name);
        if (fn) __atomic_store_n(slot, fn, __ATOMIC_RELEASE);
    }
    return fn;
}
#endif

static aap_create_fn get_create(void) {
#ifdef OC_AA_TOUCH_HOST_TEST
    (void)real_aap_create;
    return mock_aap_create_session;
#else
    return (aap_create_fn)resolve_next((void **)&real_aap_create, "aap_create_session");
#endif
}

static aap_stop_fn get_stop(void) {
#ifdef OC_AA_TOUCH_HOST_TEST
    (void)real_aap_stop;
    return mock_aap_stop_session;
#else
    return (aap_stop_fn)resolve_next((void **)&real_aap_stop, "aap_stop_session");
#endif
}

static aap_destroy_fn get_destroy(void) {
#ifdef OC_AA_TOUCH_HOST_TEST
    (void)real_aap_destroy;
    return mock_aap_destroy_session;
#else
    return (aap_destroy_fn)resolve_next((void **)&real_aap_destroy, "aap_destroy_session");
#endif
}

static aap_focus_fn get_focus(void) {
#ifdef OC_AA_TOUCH_HOST_TEST
    (void)real_aap_focus;
    return mock_aap_send_stream_focus_state;
#else
    return (aap_focus_fn)resolve_next((void **)&real_aap_focus, "aap_send_stream_focus_state");
#endif
}

static aap_touch_fn get_touch(void) {
#ifdef OC_AA_TOUCH_HOST_TEST
    (void)real_aap_touch;
    return mock_aap_send_touch_input;
#else
    return (aap_touch_fn)resolve_next((void **)&real_aap_touch, "aap_send_touch_input");
#endif
}

static int write_all_fd(int fd, const char *buf, size_t len) {
    size_t off = 0;
    while (off < len) {
        oc_ssize_t w = write(fd, buf + off, len - off);
        if (w < 0) {
            if (OC_ERRNO == OC_EINTR) continue;
            return 0;
        }
        if (w == 0) return 0;
        off += (size_t)w;
    }
    return 1;
}

/*
 * Kept noinline so its 8 KiB read buffer is popped before calling OEM
 * aap_create_session (stock WCP/UCP XML files are ~3.6 KiB).
 */
__attribute__((noinline))
static const char *prepare_aa_xml(const char *orig_path, int add_touch, int add_hud,
                                  int density_dpi) {
    static const char kStockWcp[] = "/etc/aap_system_attributes.xml";
    static const char kStockUcp[] = "/etc/aap_system_attributes_UCP.xml";
    static const char kAnchor[] = "<input_devices>";
    static const char kTouchTag[] = "<touch_screen";
    static const char kTouchInsert[] =
        "\n            <touch_screen>\n"
        "                <use_internally>FALSE</use_internally>\n"
        "                <type>AAP_TOUCH_SCREEN_TYPE_CAPACITIVE</type>\n"
        "                <as_secondary_input>FALSE</as_secondary_input>\n"
        "            </touch_screen>";
    static const char kNavOpen[] = "<navigation>";
    static const char kNavClose[] = "</navigation>";
    static const char kNavReplace[] =
        "<navigation>\n"
        "                <subscribe>TRUE</subscribe>\n"
        "                <cluster_type>ENUM</cluster_type>\n"
        "                <min_interval>500</min_interval>\n"
        "            </navigation>";
    static const char kResOpen[] = "<resolution>";
    static const char kResClose[] = "</resolution>";
    static const char kDensOpen[] = "<density>";
    static const char kDensClose[] = "</density>";
    /*
     * Stock Mazda /etc/aap_system_attributes{,_UCP}.xml places <fps>, <par>,
     * and <decoder_additional_depth> outside <resolution>, so stock aap_service
     * never commits video_res_count++ (which fires only on
     * /aap_attributes/application/video/resolution/decoder_additional_depth)
     * and silently falls back to 480p RealDensity=160, Density=160, Fps=60,
     * PAR=10000, DecAddDep=3. Emit the complete <resolution> child set so
     * aap_service commits the requested density + real_density while preserving
     * stock 60 fps, 10000 PAR, and decoder_additional_depth 3.
     */
    static const char kDens120[] =
        "<density>120</density>\n"
        "                <real_density>120</real_density>\n"
        "                <fps>60</fps>\n"
        "                <par>10000</par>\n"
        "                <decoder_additional_depth>3</decoder_additional_depth>";
    static const char kDens110[] =
        "<density>110</density>\n"
        "                <real_density>110</real_density>\n"
        "                <fps>60</fps>\n"
        "                <par>10000</par>\n"
        "                <decoder_additional_depth>3</decoder_additional_depth>";

    if (!orig_path || (!add_touch && !add_hud && !density_dpi)) return orig_path;
#ifdef OC_AA_TOUCH_HOST_TEST
    if (!mock_xml_in_allowed(orig_path)) return orig_path;
    const char *dst_path = mock_xml_out_path();
    const char *tmp_path = mock_xml_tmp_path();
#else
    if (!str_eq(orig_path, kStockWcp) && !str_eq(orig_path, kStockUcp)) return orig_path;
    static const char dst_path[] = "/tmp/open-connect/feature/aa.xml";
    static const char tmp_path[] = "/tmp/open-connect/feature/aa.xml.tmp";
#endif
    (void)kStockWcp;
    (void)kStockUcp;

    int in_fd = open(orig_path, OC_O_RDONLY | OC_O_CLOEXEC, 0);
    if (in_fd < 0) {
        return orig_path;
    }

    char buf[8192];
    size_t total = 0;
    for (;;) {
        if (total >= sizeof(buf)) {
            close(in_fd);
            return orig_path;
        }
        oc_ssize_t r = read(in_fd, buf + total, sizeof(buf) - total);
        if (r < 0) {
            if (OC_ERRNO == OC_EINTR) continue;
            close(in_fd);
            return orig_path;
        }
        if (r == 0) break;
        total += (size_t)r;
    }
    close(in_fd);

    if (total == 0) {
        return orig_path;
    }

    size_t s_start[4] = {0, 0, 0, 0};
    size_t s_end[4] = {0, 0, 0, 0};
    const char *s_rep[4] = {NULL, NULL, NULL, NULL};
    size_t s_rlen[4] = {0, 0, 0, 0};
    int n_edits = 0;

    if (add_touch && !find_xml_sub(buf, total, kTouchTag)) {
        const char *pos = find_xml_sub(buf, total, kAnchor);
        if (pos) {
            size_t at = (size_t)(pos - buf) + str_len(kAnchor);
            s_start[n_edits] = at;
            s_end[n_edits] = at;
            s_rep[n_edits] = kTouchInsert;
            s_rlen[n_edits] = str_len(kTouchInsert);
            ++n_edits;
        }
    }
    if (add_hud) {
        const char *ns = find_xml_sub(buf, total, kNavOpen);
        if (ns) {
            size_t off = (size_t)(ns - buf);
            const char *ne = find_xml_sub(buf + off, total - off, kNavClose);
            if (ne) {
                s_start[n_edits] = off;
                s_end[n_edits] = (size_t)(ne - buf) + str_len(kNavClose);
                s_rep[n_edits] = kNavReplace;
                s_rlen[n_edits] = str_len(kNavReplace);
                ++n_edits;
            }
        }
    }
    if (density_dpi == 120 || density_dpi == 110) {
        const char *rs = find_xml_sub(buf, total, kResOpen);
        if (rs) {
            size_t roff = (size_t)(rs - buf) + str_len(kResOpen);
            const char *re = find_xml_sub(buf + roff, total - roff, kResClose);
            if (re) {
                size_t rlen = (size_t)(re - (buf + roff));
                const char *ds = find_xml_sub(buf + roff, rlen, kDensOpen);
                if (ds) {
                    size_t doff = (size_t)(ds - buf);
                    size_t drem = (size_t)(re - ds);
                    const char *de = find_xml_sub(ds, drem, kDensClose);
                    if (de) {
                        const char *rep = (density_dpi == 120) ? kDens120 : kDens110;
                        s_start[n_edits] = doff;
                        s_end[n_edits] = (size_t)(de - buf) + str_len(kDensClose);
                        s_rep[n_edits] = rep;
                        s_rlen[n_edits] = str_len(rep);
                        ++n_edits;
                    }
                }
            }
        }
    }

    if (n_edits == 0) {
        return orig_path;
    }
    /* Order edits ascending by start offset and reject any overlap. */
    for (int i = 1; i < n_edits; ++i) {
        size_t ks = s_start[i], ke = s_end[i], kl = s_rlen[i];
        const char *kr = s_rep[i];
        int j = i - 1;
        while (j >= 0 && s_start[j] > ks) {
            s_start[j + 1] = s_start[j];
            s_end[j + 1] = s_end[j];
            s_rep[j + 1] = s_rep[j];
            s_rlen[j + 1] = s_rlen[j];
            --j;
        }
        s_start[j + 1] = ks;
        s_end[j + 1] = ke;
        s_rep[j + 1] = kr;
        s_rlen[j + 1] = kl;
    }
    for (int i = 0; i + 1 < n_edits; ++i) {
        if (s_end[i] > s_start[i + 1]) {
            return orig_path;
        }
    }

    pthread_mutex_lock(&g_xml_lock);
    (void)unlink(tmp_path);
    int out_fd = open(tmp_path, OC_O_WRONLY | OC_O_CREAT | OC_O_EXCL | OC_O_CLOEXEC, 0600);
    if (out_fd < 0) {
        pthread_mutex_unlock(&g_xml_lock);
        return orig_path;
    }

    int ok = 1;
    size_t cur = 0;
    for (int i = 0; i < n_edits && ok; ++i) {
        if (s_start[i] > cur) {
            ok = write_all_fd(out_fd, buf + cur, s_start[i] - cur);
        }
        if (ok) ok = write_all_fd(out_fd, s_rep[i], s_rlen[i]);
        cur = s_end[i];
    }
    if (ok && total > cur) {
        ok = write_all_fd(out_fd, buf + cur, total - cur);
    }
    if (close(out_fd) != 0) ok = 0;
    if (!ok || rename(tmp_path, dst_path) != 0) {
        (void)unlink(tmp_path);
        pthread_mutex_unlock(&g_xml_lock);
        return orig_path;
    }

    pthread_mutex_unlock(&g_xml_lock);
    return dst_path;
}

/* Exact (raw * dim) / 4099 without libgcc division helpers (0 <= raw <= 4099). */
static uint32_t scale_coord(int32_t raw, uint32_t dim) {
    if (raw <= 0) return 0;
    if ((uint32_t)raw >= OC_RAW_DIV) return dim - 1u;
    uint32_t n = (uint32_t)raw * dim;
    uint32_t q = n >> 12;
    while (q > 0 && q * OC_RAW_DIV > n) --q;
    while ((q + 1u) * OC_RAW_DIV <= n) ++q;
    return q >= dim ? dim - 1u : q;
}

#ifdef OC_AA_TOUCH_HOST_TEST
extern int mock_ioctl(int fd, unsigned long req, void *arg);
#define OC_TOUCH_IOCTL(fd, req, arg) mock_ioctl((fd), (req), (arg))
#else
#define OC_TOUCH_IOCTL(fd, req, arg) ioctl((fd), (req), (arg))
#endif

/*
 * Sync evdev state on open or after SYN_DROPPED.
 * Linux 3.0.35 (Mazda v74) predates EVIOCGMTSLOTS (Linux 3.7):
 * - Always preserve EVIOCGABS(ABS_MT_SLOT) when available.
 * - Use EVIOCGMTSLOTS when supported (Linux >= 3.7 / host tests).
 * - Otherwise probe EVIOCGKEY(BTN_TOUCH) so an already-held finger sets
 *   *wait_btn_up without losing active_slot.
 */
static void mt_sync_kernel(int fd, oc_mt_state_t *state, int *active_slot,
                           int *seen_mt, int *wait_release, int *wait_btn_up) {
    mt_init(state);
    *active_slot = 0;
    *wait_release = 0;
    *wait_btn_up = 0;

    oc_absinfo_t abs_slot;
    zero_mem(&abs_slot, sizeof(abs_slot));
    /* Linux 3.0.35 returns 0 with all-zero absinfo for unpopulated EV_ABS codes;
     * require maximum > 0 so single-touch devices are not misclassified as MT. */
    int have_slot = (OC_TOUCH_IOCTL(fd, OC_EVIOCGABS_MT_SLOT, &abs_slot) >= 0 &&
                     abs_slot.minimum == 0 && abs_slot.maximum > 0);
    if (have_slot) {
        *seen_mt = 1;
        *active_slot = (abs_slot.value >= 0 && abs_slot.value < OC_MAX_FINGERS)
                           ? abs_slot.value
                           : -1;
        oc_mt_state_t cur;
        mt_init(&cur);
        static const int32_t codes[3] = {
            OC_ABS_MT_TRACKING_ID, OC_ABS_MT_POSITION_X, OC_ABS_MT_POSITION_Y
        };
        int have_slots = 1;
        for (int c = 0; c < 3; ++c) {
            int32_t vals[OC_MAX_FINGERS + 1];
            zero_mem(vals, sizeof(vals));
            vals[0] = codes[c];
            if (OC_TOUCH_IOCTL(fd, OC_EVIOCGMTSLOTS_10, vals) < 0) {
                have_slots = 0;
                break;
            }
            for (int i = 0; i < OC_MAX_FINGERS && i <= abs_slot.maximum; ++i) {
                if (c == 0) cur.slots[i].id = vals[i + 1];
                else if (c == 1) cur.slots[i].x = vals[i + 1];
                else cur.slots[i].y = vals[i + 1];
            }
        }
        if (have_slots) {
            mt_recount(&cur);
            copy_mem(state, &cur, sizeof(cur));
            *wait_release = (cur.n_active > 0);
            return;
        }
    }

    uint8_t keybits[64];
    zero_mem(keybits, sizeof(keybits));
    if (OC_TOUCH_IOCTL(fd, OC_EVIOCGKEY_64, keybits) >= 0) {
        if ((keybits[OC_BTN_TOUCH >> 3] & (uint8_t)(1u << (OC_BTN_TOUCH & 7))) != 0) {
            *wait_btn_up = 1;
        }
    }
}

/* Called with g_send_lock held and g_lock NOT held. */
static int send_aap_touch_direct(aap_touch_fn fn, void *sess,
                                 const oc_snap_entry_t *entries, int n,
                                 uint32_t action, int action_index) {
    if (!fn || !sess || n <= 0 || n > OC_MAX_FINGERS) return 0;

    oc_aap_touch_event_t evt;
    zero_mem(&evt, sizeof(evt));
    evt.device_type = 1u;
    evt.finger_count = (uint32_t)n;
    evt.action = action;
    evt.action_index = (uint32_t)action_index;
    for (int i = 0; i < n; ++i) {
        evt.x[i] = scale_coord(entries[i].fg.x, OC_DISPLAY_W);
        evt.y[i] = scale_coord(entries[i].fg.y, OC_DISPLAY_H);
        /* Per-gesture pointer_id in 0..9 starting at 0 on ACTION_DOWN so
         * aap_service's g_first_pointer_id subtraction never underflows. */
        evt.pointer_id[i] = (entries[i].fg.pid >= 0) ? (uint32_t)entries[i].fg.pid
                                                     : (uint32_t)entries[i].slot;
    }
    uint32_t t0 = 0u, t1 = 0u;
    int have_t0 = touch_mono_ms(&t0);
    int rc = fn(sess, &evt);
    int have_t1 = have_t0 ? touch_mono_ms(&t1) : 0;

    pthread_mutex_lock(&g_lock);
    if (rc == 0) {
        uint32_t dt = 0u;
        if (have_t0 && have_t1) {
            int32_t diff = (int32_t)(t1 - t0);
            if (diff > 0) dt = (uint32_t)diff;
        }
        g_diag.sent++;
        g_diag.ipc_sum += dt;
        if (dt > g_diag.ipc_max) g_diag.ipc_max = dt;
        /* Latency buckets: <10 ms, 10..24 ms, 25..49 ms, 50..99 ms, >=100 ms. */
        if (dt < 10u) g_diag.b10++;
        else if (dt < 25u) g_diag.b25++;
        else if (dt < 50u) g_diag.b50++;
        else if (dt < 100u) g_diag.b100++;
        else g_diag.b100p++;
    } else {
        g_diag.send_err++;
        g_diag_err_seq++;
    }
    g_diag_seq++;
    pthread_mutex_unlock(&g_lock);
    return rc;
}

/* Release all active pointers in `sent` via PTR_UP -> UP. Called with g_send_lock held. */
static void emit_release_all(aap_touch_fn fn, void *sess, const oc_mt_state_t *sent) {
    oc_snap_entry_t live[OC_MAX_FINGERS];
    int n_live = 0;
    for (int i = 0; i < OC_MAX_FINGERS; ++i) {
        if (sent->slots[i].id >= 0) {
            live[n_live].slot = i;
            copy_mem(&live[n_live].fg, &sent->slots[i], sizeof(oc_finger_t));
            ++n_live;
        }
    }
    while (n_live > 1) {
        (void)send_aap_touch_direct(fn, sess, live, n_live, OC_AAP_TOUCH_PTR_UP, n_live - 1);
        --n_live;
    }
    if (n_live == 1) {
        (void)send_aap_touch_direct(fn, sess, live, 1, OC_AAP_TOUCH_UP, 0);
    }
}

/*
 * Release any pointers currently held down in Android Auto.
 * - If match_handle != NULL, acts only when match_handle == g_session.
 * - If drop_focus != 0, clears g_video_focus and bumps g_focus_gen.
 * - If clear_session != 0, also clears g_session.
 * Returns 2 if matched and pointers were released, 1 if matched with no active
 * pointers, 0 if match_handle did not match g_session.
 */
static int release_sent_pointers(void *match_handle, int drop_focus, int clear_session) {
    aap_touch_fn fn = get_touch();
    oc_mt_state_t sent;
    void *sess = NULL;

    pthread_mutex_lock(&g_send_lock);
    pthread_mutex_lock(&g_lock);
    if (match_handle && match_handle != g_session) {
        pthread_mutex_unlock(&g_lock);
        pthread_mutex_unlock(&g_send_lock);
        return 0;
    }
    sess = g_session;
    copy_mem(&sent, &g_sent, sizeof(sent));
    mt_init(&g_sent);
    if (drop_focus) {
        g_video_focus = 0;
        ++g_focus_gen;
    }
    if (clear_session) {
        g_session = NULL;
        g_video_focus = 0;
        ++g_focus_gen;
    }
    pthread_mutex_unlock(&g_lock);

    int released = 0;
    if (sess && sent.n_active > 0) {
        emit_release_all(fn, sess, &sent);
        released = 1;
    }
    pthread_mutex_unlock(&g_send_lock);
    return released ? 2 : 1;
}

static int find_entry_slot(const oc_snap_entry_t *list, int n, int slot) {
    for (int i = 0; i < n; ++i) {
        if (list[i].slot == slot) return i;
    }
    return -1;
}

static void dispatch_mt_frame(const oc_mt_state_t *cur, int prev_kernel_active,
                              int *wait_release, int *wait_btn_up, uint32_t *seen_gen) {
    aap_touch_fn fn = get_touch();

    pthread_mutex_lock(&g_send_lock);
    pthread_mutex_lock(&g_lock);
    void *sess = g_session;
    int focused = g_video_focus;
    uint32_t gen = g_focus_gen;
    oc_mt_state_t prev;
    copy_mem(&prev, &g_sent, sizeof(prev));
    pthread_mutex_unlock(&g_lock);

    if (!sess || !focused || !fn) {
        *seen_gen = gen;
        *wait_release = (cur->n_active > 0);
        pthread_mutex_unlock(&g_send_lock);
        return;
    }

    if (gen != *seen_gen) {
        *seen_gen = gen;
        /* Suppress only if a finger was already down BEFORE this frame arrived
         * and no gesture is already live in g_sent. */
        if (prev.n_active == 0 && prev_kernel_active > 0) {
            *wait_release = 1;
        }
    }

    if (*wait_btn_up) {
        pthread_mutex_lock(&g_lock);
        g_diag.wait_btn++;
        g_diag_seq++;
        pthread_mutex_unlock(&g_lock);
        pthread_mutex_unlock(&g_send_lock);
        return;
    }

    if (*wait_release) {
        if (cur->n_active == 0) {
            *wait_release = 0;
        }
        pthread_mutex_lock(&g_lock);
        g_diag.wait_rel++;
        g_diag_seq++;
        pthread_mutex_unlock(&g_lock);
        pthread_mutex_unlock(&g_send_lock);
        return;
    }

    oc_snap_entry_t live[OC_MAX_FINGERS];
    int n_live = 0;
    int has_transition = 0;
    for (int i = 0; i < OC_MAX_FINGERS; ++i) {
        if (prev.slots[i].id != cur->slots[i].id &&
            (prev.slots[i].id >= 0 || cur->slots[i].id >= 0)) {
            has_transition = 1;
        }
        if (prev.slots[i].id >= 0) {
            live[n_live].slot = i;
            copy_mem(&live[n_live].fg, &prev.slots[i], sizeof(oc_finger_t));
            /* Normal lifts (id < 0) carry fresh coordinates from this SYN_REPORT;
             * same-slot tracking-ID replacements keep prev coords (cur holds new finger). */
            if (cur->slots[i].id < 0) {
                live[n_live].fg.x = cur->slots[i].x;
                live[n_live].fg.y = cur->slots[i].y;
            }
            ++n_live;
        }
    }
    /* During PTR_UP/PTR_DOWN transitions, surviving fingers also carry fresh coords
     * so we avoid emitting a redundant 0 ms follow-up MOVE. */
    if (has_transition) {
        for (int j = 0; j < n_live; ++j) {
            int slot = live[j].slot;
            if (cur->slots[slot].id == prev.slots[slot].id) {
                live[j].fg.x = cur->slots[slot].x;
                live[j].fg.y = cur->slots[slot].y;
            }
        }
    }

    /* 1. Lifts first (slots that ended or changed tracking_id). */
    for (int i = 0; i < OC_MAX_FINGERS; ++i) {
        if (prev.slots[i].id >= 0 && cur->slots[i].id != prev.slots[i].id) {
            int idx = find_entry_slot(live, n_live, i);
            if (idx >= 0) {
                if (n_live == 1) {
                    send_aap_touch_direct(fn, sess, live, 1, OC_AAP_TOUCH_UP, 0);
                    n_live = 0;
                } else {
                    send_aap_touch_direct(fn, sess, live, n_live, OC_AAP_TOUCH_PTR_UP, idx);
                    for (int k = idx; k + 1 < n_live; ++k) {
                        copy_mem(&live[k], &live[k + 1], sizeof(oc_snap_entry_t));
                    }
                    --n_live;
                }
            }
        }
    }

    /* 2. Presses next (slots that started or changed tracking_id). */
    for (int i = 0; i < OC_MAX_FINGERS; ++i) {
        if (cur->slots[i].id >= 0 && cur->slots[i].id != prev.slots[i].id) {
            if (n_live < OC_MAX_FINGERS) {
                int idx = n_live;
                live[n_live].slot = i;
                copy_mem(&live[n_live].fg, &cur->slots[i], sizeof(oc_finger_t));
                live[n_live].fg.pid = alloc_pointer_id(live, n_live);
                ++n_live;
                if (n_live == 1) {
                    send_aap_touch_direct(fn, sess, live, 1, OC_AAP_TOUCH_DOWN, 0);
                } else {
                    send_aap_touch_direct(fn, sess, live, n_live, OC_AAP_TOUCH_PTR_DOWN, idx);
                }
            }
        }
    }

    /* 3. Moves for any surviving fingers whose scaled coordinates changed. */
    int moved = 0;
    for (int j = 0; j < n_live; ++j) {
        int slot = live[j].slot;
        int32_t keep_pid = live[j].fg.pid;
        oc_finger_t nf;
        copy_mem(&nf, &cur->slots[slot], sizeof(oc_finger_t));
        if (scale_coord(live[j].fg.x, OC_DISPLAY_W) != scale_coord(nf.x, OC_DISPLAY_W) ||
            scale_coord(live[j].fg.y, OC_DISPLAY_H) != scale_coord(nf.y, OC_DISPLAY_H)) {
            moved = 1;
        }
        copy_mem(&live[j].fg, &nf, sizeof(oc_finger_t));
        live[j].fg.pid = keep_pid;
    }
    if (moved && n_live > 0) {
        (void)send_aap_touch_direct(fn, sess, live, n_live, OC_AAP_TOUCH_MOVE, 0);
    }

    oc_mt_state_t next_sent;
    copy_mem(&next_sent, cur, sizeof(next_sent));
    for (int i = 0; i < OC_MAX_FINGERS; ++i) next_sent.slots[i].pid = -1;
    for (int j = 0; j < n_live; ++j) {
        next_sent.slots[live[j].slot].pid = live[j].fg.pid;
    }

    pthread_mutex_lock(&g_lock);
    copy_mem(&g_sent, &next_sent, sizeof(g_sent));
    if (!has_transition && n_live > 0 && !moved) {
        g_diag.dedup++;
        g_diag_seq++;
    }
    pthread_mutex_unlock(&g_lock);

    pthread_mutex_unlock(&g_send_lock);
}

static int stop_requested(int stop_fd) {
    oc_pollfd_t pfd;
    pfd.fd = stop_fd;
    pfd.events = OC_POLLIN;
    pfd.revents = 0;
    for (;;) {
        int r = poll(&pfd, 1, 0);
        if (r < 0 && OC_ERRNO == OC_EINTR) continue;
        return r > 0 && (pfd.revents & OC_POLL_STOP);
    }
}

static int wait_stop_ms(int stop_fd, int ms) {
    oc_pollfd_t pfd;
    pfd.fd = stop_fd;
    pfd.events = OC_POLLIN;
    pfd.revents = 0;
    for (;;) {
        int r = poll(&pfd, 1, ms);
        if (r < 0 && OC_ERRNO == OC_EINTR) continue;
        return r > 0 && (pfd.revents & OC_POLL_STOP);
    }
}

static int is_pure_move_frame(const oc_mt_state_t *prev, const oc_mt_state_t *cur) {
    if (prev->n_active <= 0 || cur->n_active != prev->n_active) return 0;
    for (int i = 0; i < OC_MAX_FINGERS; ++i) {
        if (prev->slots[i].id != cur->slots[i].id) return 0;
    }
    return 1;
}

typedef struct {
    int written;
    int dirty;
    int open_err_reported;
    uint32_t last_ms;
    uint32_t dirty_since_ms;
    uint32_t deadline_ms;
    uint32_t flushed_seq;
    uint32_t flushed_err_seq;
} oc_touch_diag_sched_t;

static void touch_diag_maybe_flush(oc_touch_diag_sched_t *ds, int force_now, int gesture_end) {
    uint32_t seq = 0u, eseq = 0u;
    pthread_mutex_lock(&g_lock);
    seq = g_diag_seq;
    eseq = g_diag_err_seq;
    pthread_mutex_unlock(&g_lock);

    uint32_t now = 0u;
    (void)touch_mono_ms(&now);
    int has_new = (seq != ds->flushed_seq);
    int err_changed = (eseq != ds->flushed_err_seq);

    if (!force_now && !ds->written) force_now = 1;
    if (!force_now && !ds->dirty && !has_new && !err_changed) return;

    int was_dirty = ds->dirty;
    if (!was_dirty && (has_new || err_changed)) {
        ds->dirty_since_ms = now;
    }

    int32_t since_last = ds->written ? (int32_t)(now - ds->last_ms)
                                     : (int32_t)OC_AA_TOUCH_DIAG_PERIOD_MS;
    int32_t since_dirty = (was_dirty || has_new || err_changed)
                              ? (int32_t)(now - ds->dirty_since_ms)
                              : 0;
    int due_now = force_now ||
                  (since_dirty >= (int32_t)OC_AA_TOUCH_DIAG_PERIOD_MS) ||
                  (was_dirty && (int32_t)(now - ds->deadline_ms) >= 0) ||
                  ((gesture_end || err_changed) &&
                   since_last >= (int32_t)OC_AA_TOUCH_DIAG_UP_DEBOUNCE_MS);
    if (due_now) {
        touch_diag_flush(&ds->flushed_seq, &ds->flushed_err_seq);
        ds->written = 1;
        ds->dirty = 0;
        ds->last_ms = now;
        return;
    }

    uint32_t target = (gesture_end || err_changed)
                          ? (ds->last_ms + (uint32_t)OC_AA_TOUCH_DIAG_UP_DEBOUNCE_MS)
                          : (ds->dirty_since_ms + (uint32_t)OC_AA_TOUCH_DIAG_PERIOD_MS);
    if (!was_dirty || (int32_t)(target - ds->deadline_ms) < 0) {
        ds->deadline_ms = target;
    }
    ds->dirty = 1;
}

static void *touch_reader_main(void *arg) {
    int stop_fd = (int)(intptr_t)arg;
#ifndef OC_AA_TOUCH_HOST_TEST
    static const char dev_path[] = "/dev/input/filtered-touchscreen0";
#endif

    uint32_t seen_gen = 0;
    pthread_mutex_lock(&g_lock);
    seen_gen = g_focus_gen;
    pthread_mutex_unlock(&g_lock);

    oc_touch_diag_sched_t ds;
    zero_mem(&ds, sizeof(ds));

    while (!stop_requested(stop_fd)) {
#ifdef OC_AA_TOUCH_HOST_TEST
        int ev_fd = mock_open_touch_dev();
#else
        int ev_fd = open(dev_path, OC_O_RDONLY | OC_O_NONBLOCK | OC_O_CLOEXEC, 0);
#endif
        if (ev_fd < 0) {
            int first_open_err = !ds.open_err_reported;
            pthread_mutex_lock(&g_lock);
            g_diag.open_err++;
            g_diag_seq++;
            if (first_open_err) g_diag_err_seq++;
            pthread_mutex_unlock(&g_lock);
            ds.open_err_reported = 1;
            touch_diag_maybe_flush(&ds, first_open_err, 0);
            if (wait_stop_ms(stop_fd, 100)) break;
            continue;
        }

        int recovered = ds.open_err_reported;
        ds.open_err_reported = 0;
        pthread_mutex_lock(&g_lock);
        g_diag.open_ok++;
        g_diag_seq++;
        pthread_mutex_unlock(&g_lock);
        touch_diag_maybe_flush(&ds, !ds.written || recovered, 0);

        oc_mt_state_t cur, last_dispatched, pending_move;
        int active_slot = 0;
        int seen_mt = 0;
        int wait_release = 0;
        int wait_btn_up = 0;
        int in_drop = 0;
        int st_x = 0, st_y = 0, st_down = 0;
        int has_pending_move = 0;

        mt_sync_kernel(ev_fd, &cur, &active_slot, &seen_mt, &wait_release, &wait_btn_up);
        copy_mem(&last_dispatched, &cur, sizeof(last_dispatched));

        int dev_err = 0;
        while (!dev_err && !stop_requested(stop_fd)) {
            int timeout_ms = -1;
            if (ds.dirty) {
                uint32_t now = 0u;
                (void)touch_mono_ms(&now);
                int32_t rem = (int32_t)(ds.deadline_ms - now);
                if (rem <= 0) {
                    touch_diag_maybe_flush(&ds, 1, 0);
                } else {
                    timeout_ms = (int)rem;
                }
            }

            oc_pollfd_t pfds[2];
            pfds[0].fd = stop_fd;
            pfds[0].events = OC_POLLIN;
            pfds[0].revents = 0;
            pfds[1].fd = ev_fd;
            pfds[1].events = OC_POLLIN;
            pfds[1].revents = 0;

            int pr = poll(pfds, 2, timeout_ms);
            if (pr < 0) {
                if (OC_ERRNO == OC_EINTR) continue;
                dev_err = 1;
                break;
            }
            if (pr == 0) {
                if (ds.dirty) touch_diag_maybe_flush(&ds, 0, 0);
                continue;
            }
            if (pfds[0].revents & OC_POLL_STOP) break;
            if (!(pfds[1].revents & OC_POLLIN)) {
                if (pfds[1].revents & (OC_POLLERR | OC_POLLHUP | OC_POLLNVAL)) {
                    dev_err = 1;
                    break;
                }
                continue;
            }

            oc_input_event_t evs[32];
            int batch_gesture_end = 0;
            for (;;) {
                oc_ssize_t n = read(ev_fd, evs, sizeof(evs));
                if (n < 0) {
                    int e = OC_ERRNO;
                    if (e == OC_EINTR) continue;
                    if (e == OC_EAGAIN || e == OC_EWOULDBLOCK) break;
                    dev_err = 1;
                    break;
                }
                if (n == 0) {
                    dev_err = 1;
                    break;
                }
                size_t count = (size_t)n / sizeof(oc_input_event_t);
                for (size_t i = 0; i < count; ++i) {
                    uint16_t t = evs[i].type;
                    uint16_t c = evs[i].code;
                    int32_t v = evs[i].value;

                    if (t == OC_EV_SYN && c == OC_SYN_DROPPED) {
                        in_drop = 1;
                        st_down = 0;
                        has_pending_move = 0;
                        mt_init(&cur);
                        mt_init(&last_dispatched);
                        pthread_mutex_lock(&g_lock);
                        g_diag.syn_drop++;
                        g_diag_err_seq++;
                        g_diag_seq++;
                        pthread_mutex_unlock(&g_lock);
                        (void)release_sent_pointers(NULL, 0, 0);
                        continue;
                    }
                    if (in_drop) {
                        if (t == OC_EV_SYN && c == OC_SYN_REPORT) {
                            in_drop = 0;
                            st_down = 0;
                            mt_sync_kernel(ev_fd, &cur, &active_slot, &seen_mt,
                                           &wait_release, &wait_btn_up);
                            copy_mem(&last_dispatched, &cur, sizeof(last_dispatched));
                        }
                        continue;
                    }

                    if (t == OC_EV_ABS) {
                        if (c == OC_ABS_MT_SLOT) {
                            seen_mt = 1;
                            active_slot = (v >= 0 && v < OC_MAX_FINGERS) ? v : -1;
                        } else if (c == OC_ABS_MT_TRACKING_ID) {
                            seen_mt = 1;
                            if (active_slot >= 0 && active_slot < OC_MAX_FINGERS) {
                                cur.slots[active_slot].id = v;
                            }
                        } else if (c == OC_ABS_MT_POSITION_X) {
                            seen_mt = 1;
                            if (active_slot >= 0 && active_slot < OC_MAX_FINGERS) {
                                cur.slots[active_slot].x = v;
                            }
                        } else if (c == OC_ABS_MT_POSITION_Y) {
                            seen_mt = 1;
                            if (active_slot >= 0 && active_slot < OC_MAX_FINGERS) {
                                cur.slots[active_slot].y = v;
                            }
                        } else if (!seen_mt && c == OC_ABS_X) {
                            st_x = v;
                        } else if (!seen_mt && c == OC_ABS_Y) {
                            st_y = v;
                        }
                    } else if (t == OC_EV_KEY && c == OC_BTN_TOUCH) {
                        /* BTN_TOUCH=0 is the sole wait_btn_up clear path: on Linux 3.0.35
                         * without EVIOCGMTSLOTS, a 1-of-2 finger lift cannot prove all contacts
                         * are up. */
                        if (v == 0) wait_btn_up = 0;
                        if (!seen_mt) st_down = (v != 0);
                    } else if (t == OC_EV_SYN && c == OC_SYN_REPORT) {
                        if (!seen_mt) {
                            cur.slots[0].id = st_down ? 1 : -1;
                            cur.slots[0].x = st_x;
                            cur.slots[0].y = st_y;
                        }
                        mt_recount(&cur);
                        int is_move = (!wait_release && !wait_btn_up &&
                                       is_pure_move_frame(&last_dispatched, &cur));
                        int coal_inc = (is_move && has_pending_move) ? 1 : 0;
                        pthread_mutex_lock(&g_lock);
                        g_diag.frames++;
                        if (coal_inc) g_diag.coal++;
                        g_diag_seq++;
                        pthread_mutex_unlock(&g_lock);

                        if (is_move) {
                            /* Collapse consecutive pure-MOVE frames already queued in ev_fd
                             * after any local IPC/scheduler stall; normal un-stalled frames
                             * flush immediately at EAGAIN with 0 ms added latency. */
                            copy_mem(&pending_move, &cur, sizeof(pending_move));
                            has_pending_move = 1;
                        } else {
                            if (has_pending_move) {
                                dispatch_mt_frame(&pending_move, last_dispatched.n_active,
                                                  &wait_release, &wait_btn_up, &seen_gen);
                                copy_mem(&last_dispatched, &pending_move,
                                         sizeof(last_dispatched));
                                has_pending_move = 0;
#ifdef OC_AA_TOUCH_HOST_TEST
                                __atomic_add_fetch(&g_test_touch_dispatched, 1u, __ATOMIC_RELEASE);
#endif
                            }
                            int prev_active = last_dispatched.n_active;
                            dispatch_mt_frame(&cur, prev_active,
                                              &wait_release, &wait_btn_up, &seen_gen);
                            copy_mem(&last_dispatched, &cur, sizeof(last_dispatched));
#ifdef OC_AA_TOUCH_HOST_TEST
                            __atomic_add_fetch(&g_test_touch_dispatched, 1u, __ATOMIC_RELEASE);
#endif
                            if (prev_active > 0 && cur.n_active == 0) {
                                batch_gesture_end = 1;
                            }
                        }
                    }
                }
            }
            if (!dev_err && has_pending_move) {
                dispatch_mt_frame(&pending_move, last_dispatched.n_active,
                                  &wait_release, &wait_btn_up, &seen_gen);
                copy_mem(&last_dispatched, &pending_move, sizeof(last_dispatched));
                has_pending_move = 0;
#ifdef OC_AA_TOUCH_HOST_TEST
                __atomic_add_fetch(&g_test_touch_dispatched, 1u, __ATOMIC_RELEASE);
#endif
            }
            if (!dev_err) {
                touch_diag_maybe_flush(&ds, 0, batch_gesture_end);
            }
        }

        close(ev_fd);
        if (dev_err) {
            pthread_mutex_lock(&g_lock);
            g_diag.dev_err++;
            g_diag_err_seq++;
            g_diag_seq++;
            pthread_mutex_unlock(&g_lock);
            (void)release_sent_pointers(NULL, 0, 0);
            touch_diag_maybe_flush(&ds, 0, 1);
            if (wait_stop_ms(stop_fd, 100)) break;
        }
    }

    touch_diag_flush(NULL, NULL);
    return NULL;
}

static void start_reader_locked(void) {
    if (g_thread_alive) return;
    if (pipe(g_stop_pipe) != 0) {
        g_stop_pipe[0] = -1;
        g_stop_pipe[1] = -1;
        return;
    }
    (void)fcntl(g_stop_pipe[0], OC_F_SETFD, OC_FD_CLOEXEC);
    (void)fcntl(g_stop_pipe[1], OC_F_SETFD, OC_FD_CLOEXEC);
    if (pthread_create(&g_thread, NULL, touch_reader_main,
                       (void *)(intptr_t)g_stop_pipe[0]) != 0) {
        close(g_stop_pipe[0]);
        close(g_stop_pipe[1]);
        g_stop_pipe[0] = -1;
        g_stop_pipe[1] = -1;
        return;
    }
    g_thread_alive = 1;
}

static int stop_reader(void) {
    oc_thread_t tid = 0;
    int alive = 0;
    int rfd = -1, wfd = -1;

    pthread_mutex_lock(&g_lock);
    if (g_thread_alive) {
        alive = 1;
        tid = g_thread;
        rfd = g_stop_pipe[0];
        wfd = g_stop_pipe[1];
        g_thread_alive = 0;
        g_stop_pipe[0] = -1;
        g_stop_pipe[1] = -1;
    }
    pthread_mutex_unlock(&g_lock);

    if (alive) {
        char b = 1;
        for (int tries = 0; tries < 8; ++tries) {
            oc_ssize_t w = write(wfd, &b, 1);
            if (w == 1 || (w < 0 && OC_ERRNO != OC_EINTR)) break;
        }
        /* Closing wfd before pthread_join guarantees POLLHUP even if write failed. */
        close(wfd);
        (void)pthread_join(tid, NULL);
        close(rfd);
    }
    return alive;
}

/*
 * Mazda v74 startup IPC race guard:
 *
 * Service Manager marks aap_service STARTED right after exec(), before
 * aap_service finishes aap_util_ipc_connect(). During aap_util_ipc_connect(),
 * aap_service unconditionally closes (IPC_RMID) and recreates SysV message
 * queues 300 and 100, and ONLY THEN spawns THREAD_100 to service requests.
 * On ~30% of boots, jciAAPA calls aap_create_session() before THREAD_100
 * exists; aap_service destroys the queues out from under jciAAPA's THREAD_700,
 * causing aap_create_session() to time out with 0x106 (which RaceAap::Init
 * does not retry), leaving Android Auto dead for the entire boot.
 *
 * Waiting (bounded well below SM's 30 s ping watchdog) until an aap_service
 * process exposes THREAD_100 guarantees both queues are already recreated and
 * listening before libaap_interface.so connects.
 */
#define OC_AAP_READY_WAIT_MS 3000u
#define OC_AAP_READY_POLL_MS 20u

static int is_ascii_pid(const char *s) {
    if (!s || !s[0]) return 0;
    size_t n = 0;
    while (s[n]) {
        if (s[n] < '0' || s[n] > '9' || n >= 15u) return 0;
        ++n;
    }
    return 1;
}

static int join_path4(char *dst, size_t cap, const char *a, const char *b,
                      const char *c, const char *d) {
    const char *parts[4] = {a, b, c, d};
    size_t pos = 0;
    for (int i = 0; i < 4; ++i) {
        const char *s = parts[i];
        if (!s) continue;
        while (*s) {
            if (pos + 1u >= cap) return 0;
            dst[pos++] = *s++;
        }
    }
    dst[pos] = '\0';
    return 1;
}

static int read_comm_eq(const char *path, const char *want) {
    int fd = open(path, OC_O_RDONLY | OC_O_CLOEXEC, 0);
    if (fd < 0) return 0;
    char buf[32];
    oc_ssize_t r;
    do {
        r = read(fd, buf, sizeof(buf) - 1u);
    } while (r < 0 && OC_ERRNO == OC_EINTR);
    close(fd);
    if (r <= 0) return 0;
    if (buf[r - 1] == '\n') --r;
    buf[r] = '\0';
    return str_eq(buf, want);
}

typedef int (*oc_num_entry_cb)(const char *name, void *ctx);

#ifdef OC_AA_TOUCH_HOST_TEST
int oc_aa_parse_dirent64_buf(const uint8_t *buf, size_t limit, oc_num_entry_cb cb, void *ctx)
#else
static int parse_dirent64_buf(const uint8_t *buf, size_t limit, oc_num_entry_cb cb, void *ctx)
#endif
{
    size_t pos = 0;
    while (pos + 20u <= limit) {
        uint16_t reclen = (uint16_t)buf[pos + 16u] |
                          (uint16_t)((uint16_t)buf[pos + 17u] << 8);
        if (reclen < 20u || pos + reclen > limit) break;
        const char *name = (const char *)(buf + pos + 19u);
        size_t max_name = (size_t)reclen - 19u;
        size_t nul = 0;
        while (nul < max_name && name[nul] != '\0') ++nul;
        if (nul < max_name && is_ascii_pid(name) && cb(name, ctx)) {
            return 1;
        }
        pos += reclen;
    }
    return 0;
}

static int scan_numeric_dir(const char *dir_path, oc_num_entry_cb cb, void *ctx) {
#ifdef OC_AA_TOUCH_HOST_TEST
    DIR *dir = opendir(dir_path);
    if (!dir) return 0;
    int found = 0;
    struct dirent *de;
    while ((de = readdir(dir)) != NULL) {
        if (is_ascii_pid(de->d_name) && cb(de->d_name, ctx)) {
            found = 1;
            break;
        }
    }
    closedir(dir);
    return found;
#else
    int fd = open(dir_path, OC_O_RDONLY | OC_O_CLOEXEC, 0);
    if (fd < 0) return 0;
    uint8_t buf[1024] __attribute__((aligned(8)));
    int found = 0;
    for (;;) {
        long n = syscall(OC_SYS_GETDENTS64, fd, buf, sizeof(buf));
        if (n < 0 && OC_ERRNO == OC_EINTR) continue;
        if (n <= 0 || (size_t)n > sizeof(buf)) break;
        if (parse_dirent64_buf(buf, (size_t)n, cb, ctx)) {
            found = 1;
            break;
        }
    }
    close(fd);
    return found;
#endif
}

static int check_task_thread_100(const char *tid, void *ctx) {
    const char *task_dir = (const char *)ctx;
    char path[256];
    if (!join_path4(path, sizeof(path), task_dir, "/", tid, "/comm")) return 0;
    return read_comm_eq(path, "THREAD_100");
}

static int check_proc_aap_service(const char *pid, void *ctx) {
    const char *proc_root = (const char *)ctx;
    char path[256];
    if (!join_path4(path, sizeof(path), proc_root, "/", pid, "/comm")) return 0;
    if (!read_comm_eq(path, "aap_service")) return 0;
    if (!join_path4(path, sizeof(path), proc_root, "/", pid, "/task")) return 0;
    return scan_numeric_dir(path, check_task_thread_100, path);
}

__attribute__((noinline))
static int wait_for_aap_service_ready(uint32_t *elapsed_out) {
    if (elapsed_out) *elapsed_out = 0u;
    const char *proc_root = "/proc";
    uint32_t wait_ms = OC_AAP_READY_WAIT_MS;
#ifdef OC_AA_TOUCH_HOST_TEST
    proc_root = getenv("OC_AA_TEST_PROC_ROOT");
    if (!proc_root || !proc_root[0]) return 1;
    const char *wait_env = getenv("OC_AA_TEST_AAP_WAIT_MS");
    if (wait_env && wait_env[0]) {
        long parsed = strtol(wait_env, NULL, 10);
        if (parsed >= 0 && parsed <= 10000) wait_ms = (uint32_t)parsed;
    }
#endif
    uint32_t t0 = 0;
    int has_clock = touch_mono_ms(&t0);
    uint32_t fallback_iters = (wait_ms / OC_AAP_READY_POLL_MS) + 2u;
    uint32_t iter = 0;
    int ready = 0;
    for (;;) {
        if (scan_numeric_dir(proc_root, check_proc_aap_service, (void *)proc_root)) {
            ready = 1;
            break;
        }
        if (wait_ms == 0u) break;
        uint32_t slice = OC_AAP_READY_POLL_MS;
        uint32_t now = 0;
        if (has_clock && touch_mono_ms(&now)) {
            uint32_t elapsed = now - t0;
            if (elapsed >= wait_ms) break;
            uint32_t rem = wait_ms - elapsed;
            if (rem < slice) slice = rem;
        } else {
            has_clock = 0;
            if (++iter >= fallback_iters) break;
        }
        /* Sleep one bounded slice; EINTR wakes early without burning a clock-mode cap. */
        (void)poll(NULL, 0, (int)slice);
    }
    if (elapsed_out && has_clock) {
        uint32_t t1 = 0u;
        if (touch_mono_ms(&t1)) {
            int32_t diff = (int32_t)(t1 - t0);
            *elapsed_out = (diff > 0) ? (uint32_t)diff : 0u;
        }
    }
    return ready;
}

__attribute__((visibility("default")))
int aap_create_session(const char *xml_path, void *arg1, void *cbs, void *handle_out) {
    ensure_sync();
    aap_create_fn fn = get_create();
    if (!fn) return 0x103;

    int t_on = touch_enabled();
    int h_on = oc_aa_hud_enabled();
    int d_dpi = aa_density_dpi();

    /* If caller is re-creating into the same handle slot without destroy, stop
     * any active threads first so OEM create cannot race on *handle_out. */
    if (handle_out) {
        oc_aa_wireless_before_destroy(handle_out);
        oc_aa_hud_before_destroy(handle_out);
        if (t_on && release_sent_pointers(handle_out, 1, 1)) {
            (void)stop_reader();
        }
        uint32_t ready_ms = 0u;
        int ready_ok = wait_for_aap_service_ready(&ready_ms);
        pthread_mutex_lock(&g_lock);
        g_diag.ready_ms = ready_ms;
        g_diag.ready_ok = ready_ok ? 1u : 0u;
        if (!ready_ok) g_diag_err_seq++;
        g_diag_seq++;
        pthread_mutex_unlock(&g_lock);
    }

    const char *use_xml = (t_on || h_on || d_dpi)
                              ? prepare_aa_xml(xml_path, t_on, h_on, d_dpi)
                              : xml_path;
    void *cbs_buf[OC_AAP_CBS_WORDS];
    void *prev_wcb = NULL;
    void *prev_ncb = NULL;
    void *after_w = oc_aa_wireless_wrap_cbs(cbs, cbs_buf, &prev_wcb);
    int w_wrapped = (after_w != cbs);
    void *use_cbs = oc_aa_hud_wrap_cbs(after_w, cbs_buf, &prev_ncb);
    int h_wrapped = (h_on && after_w != NULL);
    int rc = fn(use_xml, arg1, use_cbs, handle_out);
    if (rc == 0 && handle_out) {
        if (t_on) {
            (void)release_sent_pointers(NULL, 1, 1);
            (void)stop_reader();
            int started = 0;
            pthread_mutex_lock(&g_lock);
            g_session = handle_out;
            g_video_focus = 0;
            ++g_focus_gen;
            mt_init(&g_sent);
            start_reader_locked();
            started = g_thread_alive;
            pthread_mutex_unlock(&g_lock);
            if (!started) touch_diag_flush(NULL, NULL);
        }
        oc_aa_wireless_after_create(handle_out);
        oc_aa_hud_after_create(handle_out);
    } else {
        if (h_wrapped) oc_aa_hud_restore_cb(prev_ncb);
        if (w_wrapped) oc_aa_wireless_restore_cb(prev_wcb);
        if (t_on) touch_diag_flush(NULL, NULL);
    }
    return rc;
}

__attribute__((visibility("default")))
int aap_stop_session(void *handle) {
    ensure_sync();
    if (handle) {
        if (touch_enabled() && release_sent_pointers(handle, 1, 0)) {
            touch_diag_flush(NULL, NULL);
        }
        oc_aa_wireless_on_stop(handle);
        oc_aa_hud_on_stop(handle);
    }
    aap_stop_fn fn = get_stop();
    if (!fn) return 0x103;
    return fn(handle);
}

__attribute__((visibility("default")))
int aap_destroy_session(void *handle) {
    ensure_sync();
    if (handle) {
        oc_aa_wireless_before_destroy(handle);
        oc_aa_hud_before_destroy(handle);
        if (touch_enabled() && release_sent_pointers(handle, 1, 1)) {
            if (!stop_reader()) {
                touch_diag_flush(NULL, NULL);
            }
        }
    }
    aap_destroy_fn fn = get_destroy();
    if (!fn) return 0x103;
    return fn(handle);
}

__attribute__((visibility("default")))
int aap_send_stream_focus_state(void *handle, uint32_t stream_type, uint32_t stream_state,
                                uint8_t unsolicited) {
    ensure_sync();
    int t_on = touch_enabled();
    if (t_on && handle && stream_type == OC_AAP_STREAM_VIDEO &&
        stream_state != OC_AAP_VIDEO_PROJECTED) {
        if (release_sent_pointers(handle, 1, 0) > 1) {
            touch_diag_flush(NULL, NULL);
        }
    }
    aap_focus_fn fn = get_focus();
    if (!fn) return 0x103;
    int rc = fn(handle, stream_type, stream_state, unsolicited);
    if (t_on && rc == 0 && handle && stream_type == OC_AAP_STREAM_VIDEO &&
        stream_state == OC_AAP_VIDEO_PROJECTED) {
        pthread_mutex_lock(&g_lock);
        if (g_session == handle && !g_video_focus) {
            g_video_focus = 1;
            ++g_focus_gen;
        }
        pthread_mutex_unlock(&g_lock);
    }
    return rc;
}

/*
 * Suppress stock blmjciaapa.so's duplicate TUI single-touch calls while our
 * evdev multi-touch reader owns touch for the active session. Without this,
 * splicing <touch_screen> into aa.xml enables both HMIEventHandler::InputTouchScreen
 * (sending TUI contact_ids) and our evdev reader simultaneously, interleaving
 * conflicting DOWN/MOVE/UP streams and corrupting aap_service's g_first_pointer_id.
 */
__attribute__((visibility("default")))
int aap_send_touch_input(void *handle, const oc_aap_touch_event_t *evt) {
    ensure_sync();
    if (touch_enabled() && handle) {
        pthread_mutex_lock(&g_lock);
        int owned = (handle == g_session);
        if (owned) {
            g_diag.tui_supp++;
            g_diag_seq++;
        }
        pthread_mutex_unlock(&g_lock);
        if (owned) return 0;
    }
    aap_touch_fn fn = get_touch();
    if (!fn) return 0x103;
    return fn(handle, evt);
}

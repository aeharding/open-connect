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
 * 1. aap_create_session:
 *    Splices <touch_screen> (use_internally=FALSE, CAPACITIVE) into a private
 *    RAM copy of /etc/aap_system_attributes*.xml so aap_service advertises
 *    capacitive touch to the phone without spawning an unfocused reader thread.
 *    Starts our dedicated evdev Type-B multi-touch reader thread on
 *    /dev/input/filtered-touchscreen0.
 *
 * 2. aap_send_stream_focus_state / aap_stop_session:
 *    Tracks AAP_STREAM_VIDEO (0x0a00) focus transitions (0x907 projected vs
 *    0x908/0x909 native) so touches are forwarded only while Android Auto owns
 *    the display, and an in-progress touch from tapping into AA is ignored
 *    until all fingers lift.
 *
 * 3. aap_destroy_session:
 *    Signals the stop pipe, joins the reader thread cleanly, and clears
 *    session/focus state before tearing down the OEM session.
 *
 * ELF constraint for Mazda v74 glibc 2.13:
 *    Do NOT use __attribute__((constructor)) / .init_array. Combined with
 *    -z now (BIND_NOW), glibc 2.13's ELF_DYNAMIC_DO_REL misapplies DT_RELCOUNT
 *    across DT_JMPREL and skips binding rel.plt[0]. Keep DT_RELCOUNT == 0 and
 *    initialize synchronization primitives lazily via atomics.
 */
#include <stddef.h>
#include <stdint.h>

#ifdef OC_AA_TOUCH_HOST_TEST
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <sys/ioctl.h>
#include <unistd.h>
#include <stdio.h>
#define OC_ERRNO errno
#define OC_O_RDONLY O_RDONLY
#define OC_O_WRONLY O_WRONLY
#define OC_O_CREAT O_CREAT
#define OC_O_EXCL O_EXCL
#define OC_O_TRUNC O_TRUNC
#define OC_O_NONBLOCK O_NONBLOCK
#define OC_O_CLOEXEC O_CLOEXEC
#define OC_POLLIN POLLIN
#define OC_EAGAIN EAGAIN
#define OC_EINTR EINTR
#define OC_EWOULDBLOCK EWOULDBLOCK
typedef pthread_mutex_t oc_mutex_t;
typedef pthread_t oc_thread_t;
typedef struct pollfd oc_pollfd_t;
typedef ssize_t oc_ssize_t;
#else
#define RTLD_NEXT ((void *)-1)
#define OC_O_RDONLY 0
#define OC_O_WRONLY 1
#define OC_O_CREAT 0100
#define OC_O_EXCL 0200
#define OC_O_TRUNC 01000
#define OC_O_NONBLOCK 04000
#define OC_O_CLOEXEC 02000000
#define OC_POLLIN 0x0001
#define OC_EINTR 4
#define OC_EAGAIN 11
#define OC_EWOULDBLOCK 11

typedef struct {
    long long opaque[16];
} oc_mutex_t;

typedef unsigned long oc_thread_t;

typedef struct {
    int fd;
    short events;
    short revents;
} oc_pollfd_t;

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
extern oc_ssize_t read(int fd, void *buf, size_t count);
extern oc_ssize_t write(int fd, const void *buf, size_t count);
extern int pipe(int fds[2]);
extern int poll(oc_pollfd_t *fds, unsigned long nfds, int timeout);
extern int ioctl(int fd, unsigned long req, ...);
extern int unlink(const char *path);
extern int rename(const char *oldpath, const char *newpath);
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

#define OC_EVIOCGABS_MT_SLOT 0x8018456fUL
#define OC_EVIOCGMTSLOTS_10 0x802c450aUL

/* Mazda v74 AAP_TouchEvent wire layout (136 bytes, verified against aap_service). */
#define OC_MAX_FINGERS 10
#define OC_DISPLAY_W 800u
#define OC_DISPLAY_H 480u
#define OC_RAW_DIV 4099u

typedef struct {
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
extern const char *mock_touch_dev_path(void);
extern const char *mock_xml_out_path(void);
extern const char *mock_xml_tmp_path(void);
extern int mock_xml_in_allowed(const char *path);
#endif

static aap_create_fn real_aap_create;
static aap_stop_fn real_aap_stop;
static aap_destroy_fn real_aap_destroy;
static aap_focus_fn real_aap_focus;
static aap_touch_fn real_aap_touch;

static oc_mutex_t g_lock;
static int g_sync_state; /* 0 = uninit, 1 = initing, 2 = ready */

static void *g_session;
static int g_video_focus;
static int g_thread_alive;
static oc_thread_t g_thread;
static int g_stop_pipe[2] = {-1, -1};

static void zero_mem(void *dst, size_t n) {
    uint8_t *p = (uint8_t *)dst;
    for (size_t i = 0; i < n; ++i) p[i] = 0;
}

static void copy_mem(void *dst, const void *src, size_t n) {
    uint8_t *d = (uint8_t *)dst;
    const uint8_t *s = (const uint8_t *)src;
    for (size_t i = 0; i < n; ++i) d[i] = s[i];
}

static size_t str_len(const char *s) {
    size_t n = 0;
    while (s[n]) ++n;
    return n;
}

#ifndef OC_AA_TOUCH_HOST_TEST
static int str_eq(const char *a, const char *b) {
    if (!a || !b) return 0;
    while (*a && *b && *a == *b) {
        ++a;
        ++b;
    }
    return *a == 0 && *b == 0;
}
#endif

static const char *find_sub(const char *hay, size_t hlen, const char *needle) {
    size_t nlen = str_len(needle);
    if (!nlen || nlen > hlen) return NULL;
    for (size_t i = 0; i + nlen <= hlen; ++i) {
        size_t j = 0;
        while (j < nlen && hay[i + j] == needle[j]) ++j;
        if (j == nlen) return hay + i;
    }
    return NULL;
}

static void ensure_sync(void) {
    if (__atomic_load_n(&g_sync_state, __ATOMIC_ACQUIRE) == 2) return;
    int expected = 0;
    if (__atomic_compare_exchange_n(&g_sync_state, &expected, 1, 0,
                                    __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
        pthread_mutex_init(&g_lock, NULL);
        __atomic_store_n(&g_sync_state, 2, __ATOMIC_RELEASE);
        return;
    }
    while (__atomic_load_n(&g_sync_state, __ATOMIC_ACQUIRE) != 2) {
        __asm__ volatile("" ::: "memory");
    }
}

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

static const char *prepare_touch_xml(const char *orig_path) {
    static const char kStockWcp[] = "/etc/aap_system_attributes.xml";
    static const char kStockUcp[] = "/etc/aap_system_attributes_UCP.xml";
    static const char kAnchor[] = "<input_devices>";
    static const char kTouchTag[] = "<touch_screen";
    static const char kInsert[] =
        "\n            <touch_screen>\n"
        "                <use_internally>FALSE</use_internally>\n"
        "                <type>AAP_TOUCH_SCREEN_TYPE_CAPACITIVE</type>\n"
        "                <as_secondary_input>FALSE</as_secondary_input>\n"
        "            </touch_screen>";

    if (!orig_path) return orig_path;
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
    if (in_fd < 0) return orig_path;

    char buf[16384];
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

    if (total == 0 || find_sub(buf, total, kTouchTag)) return orig_path;
    const char *pos = find_sub(buf, total, kAnchor);
    if (!pos) return orig_path;

    size_t pre_len = (size_t)(pos - buf) + str_len(kAnchor);
    size_t ins_len = str_len(kInsert);
    size_t tail_len = total - pre_len;

    (void)unlink(tmp_path);
    int out_fd = open(tmp_path, OC_O_WRONLY | OC_O_CREAT | OC_O_EXCL | OC_O_TRUNC | OC_O_CLOEXEC,
                      0600);
    if (out_fd < 0) return orig_path;

    int ok = write_all_fd(out_fd, buf, pre_len) &&
             write_all_fd(out_fd, kInsert, ins_len) &&
             write_all_fd(out_fd, buf + pre_len, tail_len);
    if (close(out_fd) != 0) ok = 0;
    if (!ok || rename(tmp_path, dst_path) != 0) {
        (void)unlink(tmp_path);
        return orig_path;
    }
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

typedef struct {
    int32_t id;
    int32_t x;
    int32_t y;
} oc_finger_t;

typedef struct {
    oc_finger_t slots[OC_MAX_FINGERS];
    int n_active;
} oc_mt_state_t;

static void mt_init(oc_mt_state_t *s) {
    for (int i = 0; i < OC_MAX_FINGERS; ++i) {
        s->slots[i].id = -1;
        s->slots[i].x = 0;
        s->slots[i].y = 0;
    }
    s->n_active = 0;
}

static void mt_recount(oc_mt_state_t *s) {
    int n = 0;
    for (int i = 0; i < OC_MAX_FINGERS; ++i) {
        if (s->slots[i].id >= 0) ++n;
    }
    s->n_active = n;
}

static int mt_sync_kernel(int fd, oc_mt_state_t *state, int *active_slot) {
    oc_absinfo_t abs_slot;
    zero_mem(&abs_slot, sizeof(abs_slot));
    if (ioctl(fd, OC_EVIOCGABS_MT_SLOT, &abs_slot) < 0 ||
        abs_slot.minimum != 0 || abs_slot.maximum < 0) {
        return 0;
    }
    oc_mt_state_t cur;
    mt_init(&cur);
    static const int32_t codes[3] = {
        OC_ABS_MT_TRACKING_ID, OC_ABS_MT_POSITION_X, OC_ABS_MT_POSITION_Y
    };
    for (int c = 0; c < 3; ++c) {
        int32_t vals[OC_MAX_FINGERS + 1];
        zero_mem(vals, sizeof(vals));
        vals[0] = codes[c];
        if (ioctl(fd, OC_EVIOCGMTSLOTS_10, vals) < 0) return 0;
        for (int i = 0; i < OC_MAX_FINGERS && i <= abs_slot.maximum; ++i) {
            if (c == 0) cur.slots[i].id = vals[i + 1];
            else if (c == 1) cur.slots[i].x = vals[i + 1];
            else cur.slots[i].y = vals[i + 1];
        }
    }
    mt_recount(&cur);
    copy_mem(state, &cur, sizeof(cur));
    *active_slot = (abs_slot.value >= 0 && abs_slot.value < OC_MAX_FINGERS) ? abs_slot.value : 0;
    return 1;
}

typedef struct {
    int slot;
    oc_finger_t fg;
} oc_snap_entry_t;

static void send_aap_touch(const oc_snap_entry_t *entries, int n,
                           uint32_t action, int action_index) {
    if (n <= 0 || n > OC_MAX_FINGERS) return;
    aap_touch_fn fn = get_touch();
    if (!fn) return;

    oc_aap_touch_event_t evt;
    zero_mem(&evt, sizeof(evt));
    evt.device_type = 1u;
    evt.finger_count = (uint32_t)n;
    evt.action = action;
    evt.action_index = (uint32_t)action_index;
    for (int i = 0; i < n; ++i) {
        evt.x[i] = scale_coord(entries[i].fg.x, OC_DISPLAY_W);
        evt.y[i] = scale_coord(entries[i].fg.y, OC_DISPLAY_H);
        evt.pointer_id[i] = (uint32_t)entries[i].fg.id;
    }

    pthread_mutex_lock(&g_lock);
    void *sess = g_session;
    int focused = g_video_focus;
    if (sess && focused) {
        (void)fn(sess, &evt);
    }
    pthread_mutex_unlock(&g_lock);
}

static int find_entry_slot(const oc_snap_entry_t *list, int n, int slot) {
    for (int i = 0; i < n; ++i) {
        if (list[i].slot == slot) return i;
    }
    return -1;
}

static void dispatch_mt_diff(oc_mt_state_t *prev, const oc_mt_state_t *cur, int *wait_release) {
    int focused = __atomic_load_n(&g_video_focus, __ATOMIC_ACQUIRE);
    if (!focused) {
        mt_init(prev);
        *wait_release = (cur->n_active > 0);
        return;
    }
    if (*wait_release) {
        if (cur->n_active == 0) {
            *wait_release = 0;
            mt_init(prev);
        }
        return;
    }

    oc_snap_entry_t live[OC_MAX_FINGERS];
    int n_live = 0;
    for (int i = 0; i < OC_MAX_FINGERS; ++i) {
        if (prev->slots[i].id >= 0) {
            live[n_live].slot = i;
            copy_mem(&live[n_live].fg, &prev->slots[i], sizeof(oc_finger_t));
            ++n_live;
        }
    }

    /* 1. Lifts first (slots that ended or changed tracking_id). */
    for (int i = 0; i < OC_MAX_FINGERS; ++i) {
        if (prev->slots[i].id >= 0 && cur->slots[i].id != prev->slots[i].id) {
            int idx = find_entry_slot(live, n_live, i);
            if (idx >= 0) {
                if (n_live == 1) {
                    send_aap_touch(live, 1, OC_AAP_TOUCH_UP, 0);
                    n_live = 0;
                } else {
                    send_aap_touch(live, n_live, OC_AAP_TOUCH_PTR_UP, idx);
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
        if (cur->slots[i].id >= 0 && cur->slots[i].id != prev->slots[i].id) {
            if (n_live < OC_MAX_FINGERS) {
                int idx = n_live;
                live[n_live].slot = i;
                copy_mem(&live[n_live].fg, &cur->slots[i], sizeof(oc_finger_t));
                ++n_live;
                if (n_live == 1) {
                    send_aap_touch(live, 1, OC_AAP_TOUCH_DOWN, 0);
                } else {
                    send_aap_touch(live, n_live, OC_AAP_TOUCH_PTR_DOWN, idx);
                }
            }
        }
    }

    /* 3. Moves for any surviving fingers whose scaled coordinates changed. */
    int moved = 0;
    for (int j = 0; j < n_live; ++j) {
        int slot = live[j].slot;
        oc_finger_t nf;
        copy_mem(&nf, &cur->slots[slot], sizeof(oc_finger_t));
        if (scale_coord(live[j].fg.x, OC_DISPLAY_W) != scale_coord(nf.x, OC_DISPLAY_W) ||
            scale_coord(live[j].fg.y, OC_DISPLAY_H) != scale_coord(nf.y, OC_DISPLAY_H)) {
            moved = 1;
        }
        copy_mem(&live[j].fg, &nf, sizeof(oc_finger_t));
    }
    if (moved && n_live > 0) {
        send_aap_touch(live, n_live, OC_AAP_TOUCH_MOVE, 0);
    }

    copy_mem(prev, cur, sizeof(oc_mt_state_t));
}

static int stop_requested(int stop_fd) {
    oc_pollfd_t pfd;
    pfd.fd = stop_fd;
    pfd.events = OC_POLLIN;
    pfd.revents = 0;
    return poll(&pfd, 1, 0) > 0 && (pfd.revents & OC_POLLIN);
}

static int wait_stop_ms(int stop_fd, int ms) {
    oc_pollfd_t pfd;
    pfd.fd = stop_fd;
    pfd.events = OC_POLLIN;
    pfd.revents = 0;
    for (;;) {
        int r = poll(&pfd, 1, ms);
        if (r < 0 && OC_ERRNO == OC_EINTR) continue;
        return r > 0 && (pfd.revents & OC_POLLIN);
    }
}

static void *touch_reader_main(void *arg) {
    int stop_fd = (int)(intptr_t)arg;
#ifdef OC_AA_TOUCH_HOST_TEST
    const char *dev_path = mock_touch_dev_path();
#else
    static const char dev_path[] = "/dev/input/filtered-touchscreen0";
#endif

    int ev_fd = -1;
    for (int attempt = 0; attempt < 60 && !stop_requested(stop_fd); ++attempt) {
        ev_fd = open(dev_path, OC_O_RDONLY | OC_O_NONBLOCK | OC_O_CLOEXEC, 0);
        if (ev_fd >= 0) break;
        if (wait_stop_ms(stop_fd, 500)) break;
    }
    if (ev_fd < 0) return NULL;

    oc_mt_state_t cur, prev;
    mt_init(&cur);
    mt_init(&prev);
    int active_slot = 0;
    int seen_mt = 0;
    int wait_release = 0;
    int st_x = 0, st_y = 0, st_down = 0;

    if (mt_sync_kernel(ev_fd, &cur, &active_slot)) {
        seen_mt = 1;
        if (cur.n_active > 0) wait_release = 1;
    }

    while (!stop_requested(stop_fd)) {
        oc_pollfd_t pfds[2];
        pfds[0].fd = stop_fd;
        pfds[0].events = OC_POLLIN;
        pfds[0].revents = 0;
        pfds[1].fd = ev_fd;
        pfds[1].events = OC_POLLIN;
        pfds[1].revents = 0;

        int pr = poll(pfds, 2, -1);
        if (pr < 0) {
            if (OC_ERRNO == OC_EINTR) continue;
            break;
        }
        if (pfds[0].revents & OC_POLLIN) break;
        if (!(pfds[1].revents & OC_POLLIN)) {
            if (pfds[1].revents != 0) break;
            continue;
        }

        oc_input_event_t evs[32];
        for (;;) {
            oc_ssize_t n = read(ev_fd, evs, sizeof(evs));
            if (n < 0) {
                int e = OC_ERRNO;
                if (e == OC_EINTR) continue;
                if (e == OC_EAGAIN || e == OC_EWOULDBLOCK) break;
                close(ev_fd);
                return NULL;
            }
            if (n == 0) {
                close(ev_fd);
                return NULL;
            }
            size_t count = (size_t)n / sizeof(oc_input_event_t);
            for (size_t i = 0; i < count; ++i) {
                uint16_t t = evs[i].type;
                uint16_t c = evs[i].code;
                int32_t v = evs[i].value;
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
                } else if (t == OC_EV_KEY && !seen_mt && c == OC_BTN_TOUCH) {
                    st_down = (v != 0);
                } else if (t == OC_EV_SYN && c == OC_SYN_DROPPED) {
                    if (!mt_sync_kernel(ev_fd, &cur, &active_slot)) {
                        mt_init(&cur);
                        active_slot = 0;
                    }
                    mt_init(&prev);
                    wait_release = (cur.n_active > 0);
                } else if (t == OC_EV_SYN && c == OC_SYN_REPORT) {
                    if (!seen_mt) {
                        cur.slots[0].id = st_down ? 1 : -1;
                        cur.slots[0].x = st_x;
                        cur.slots[0].y = st_y;
                    }
                    mt_recount(&cur);
                    dispatch_mt_diff(&prev, &cur, &wait_release);
                }
            }
        }
    }

    close(ev_fd);
    return NULL;
}

static void start_reader_locked(void) {
    if (g_thread_alive) return;
    if (pipe(g_stop_pipe) != 0) {
        g_stop_pipe[0] = -1;
        g_stop_pipe[1] = -1;
        return;
    }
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

static void stop_reader(void) {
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
    g_session = NULL;
    __atomic_store_n(&g_video_focus, 0, __ATOMIC_RELEASE);
    pthread_mutex_unlock(&g_lock);

    if (alive) {
        char b = 1;
        (void)write(wfd, &b, 1);
        (void)pthread_join(tid, NULL);
        close(rfd);
        close(wfd);
    }
}

__attribute__((visibility("default")))
int aap_create_session(const char *xml_path, void *arg1, void *cbs, void *handle_out) {
    ensure_sync();
    aap_create_fn fn = get_create();
    if (!fn) return 0x103;

    const char *use_xml = prepare_touch_xml(xml_path);
    int rc = fn(use_xml, arg1, cbs, handle_out);
    if (rc == 0 && handle_out) {
        pthread_mutex_lock(&g_lock);
        g_session = handle_out;
        __atomic_store_n(&g_video_focus, 0, __ATOMIC_RELEASE);
        start_reader_locked();
        pthread_mutex_unlock(&g_lock);
    }
    return rc;
}

__attribute__((visibility("default")))
int aap_stop_session(void *handle) {
    ensure_sync();
    pthread_mutex_lock(&g_lock);
    __atomic_store_n(&g_video_focus, 0, __ATOMIC_RELEASE);
    pthread_mutex_unlock(&g_lock);
    aap_stop_fn fn = get_stop();
    if (!fn) return 0x103;
    return fn(handle);
}

__attribute__((visibility("default")))
int aap_destroy_session(void *handle) {
    ensure_sync();
    stop_reader();
    aap_destroy_fn fn = get_destroy();
    if (!fn) return 0x103;
    return fn(handle);
}

__attribute__((visibility("default")))
int aap_send_stream_focus_state(void *handle, uint32_t stream_type, uint32_t stream_state,
                                uint8_t unsolicited) {
    ensure_sync();
    if (stream_type == OC_AAP_STREAM_VIDEO &&
        (stream_state == OC_AAP_VIDEO_NATIVE || stream_state == OC_AAP_VIDEO_NATIVE_TRANSIENT)) {
        pthread_mutex_lock(&g_lock);
        __atomic_store_n(&g_video_focus, 0, __ATOMIC_RELEASE);
        pthread_mutex_unlock(&g_lock);
    }
    aap_focus_fn fn = get_focus();
    if (!fn) return 0x103;
    int rc = fn(handle, stream_type, stream_state, unsolicited);
    if (rc == 0 && stream_type == OC_AAP_STREAM_VIDEO && stream_state == OC_AAP_VIDEO_PROJECTED) {
        pthread_mutex_lock(&g_lock);
        if (g_session) __atomic_store_n(&g_video_focus, 1, __ATOMIC_RELEASE);
        pthread_mutex_unlock(&g_lock);
    }
    return rc;
}

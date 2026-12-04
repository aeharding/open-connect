/* SPDX-License-Identifier: AGPL-3.0-or-later */
/*
 * Cross-region LD_PRELOAD interposer for CarPlay touchscreen HID reports.
 *
 * Interposes public CoreUtils / AirPlayReceiver dynamic symbols on stock
 * /usr/bin/carplayd without binary patching or hardcoded binary/struct offsets:
 *
 * 1. HIDDeviceSetProperty / HIDDeregisterDevice:
 *    Identifies the virtual touchscreen HIDDeviceRef from its standard USB HID
 *    Report Descriptor (Usage Page 0x0D Digitizers, Usage 0x04 Touch Screen)
 *    and whether it uses 12-byte multi-touch (Usage 0x38 Transducer Index) or
 *    5-byte single-touch reports.
 *
 * 2. HIDDevicePostReport:
 *    - Repairs stock carplayd's 1-finger multi-touch bug (when multi-touch is
 *      active and count==1, stock carplayd emits a 5-byte single-touch report;
 *      expand it to the 12-byte multi-touch report with finger-1 ID = 1).
 *    - Resamples Mazda's 50 Hz LVDS touch stream to 60 Hz via shared fixed-point
 *      PWL-EMA + wait-free video-frame PLL (cmu/features/common/touch-resample.h)
 *      to eliminate the 10 Hz beat against the 60 Hz display while preserving
 *      drag-start latency and flick velocity, waking immediately on g_rs_cond
 *      whenever an in-flight wireless command completes after a missed tick.
 *    - When resampling is disabled, coalesces pure finger-move reports whenever
 *      an earlier touch command is still in flight over the stop-and-wait
 *      reverse HTTP/1.1 channel, without dropping transitions.
 *
 * 3. AirPlayReceiverSessionSendCommand / AirPlayReceiverSessionSetDelegate:
 *    - Attaches a lightweight completion callback to touch hidSendReport
 *      commands. libAirPlay.so retains the session until completion and
 *      libCoreUtils.so guarantees the completion fires once on HTTP 200 OK or
 *      disconnect/invalidation.
 *    - When the link drains to idle, a background flusher thread immediately
 *      drains any held latest move (serialized behind g_post_lock so an UP
 *      transition can never reorder ahead of a flushed MOVE).
 *    - Resets coalescer/resampler state and bumps the session generation on
 *      every new session delegate registration so reconnects (even at a
 *      recycled session pointer) start clean and ignore stale completions.
 *
 * 4. SocketReadData / SocketTransportRead / NetSocket_ReadInternal / SocketWriteData:
 *    - Performs a one-shot Linux TCP_QUICKACK flush (setsockopt 1 then 0) via
 *      direct ARM EABI setsockopt(294) after positive CoreUtils reads: the 1
 *      immediately flushes any trailing odd-segment delayed ACK (preventing
 *      Linux 3.0.35's 40 ms delayed ACK vs iOS's TLP), and the 0 restores
 *      pingpong=1 so bulk multi-segment video frames use 1:2 ACK decimation
 *      instead of flooding half-duplex 2.4 GHz Wi-Fi with 1:1 ACKs.
 *    - On SocketWriteData for the CarPlay reverse-HTTP HID command socket
 *      (non-loopback IPv4, local port != 7000, currently untagged DSCP 0),
 *      tags IP_TOS = 0xC0 (DSCP 48 -> WMM AC_VO) while preserving ECN bits,
 *      eliminating AC_BE starvation and MAC TX drops behind AC_VI video bursts
 *      without touching the video stream or requiring iptables.
 *
 * 5. ScreenStreamProcessData:
 *    - Lock-free video frame-pacing telemetry (inter-frame gaps in [25,40),
 *      [40,70), [70,150), [150,250) ms during active motion plus max decode
 *      call duration) and 60 Hz PLL phase observation published into
 *      touch-cp.diag without altering playback.
 *
 * ELF constraint for Mazda v74 glibc 2.13:
 *    Do NOT use __attribute__((constructor)) / .init_array here. Combined with
 *    -z now (BIND_NOW), glibc 2.13's ELF_DYNAMIC_DO_REL misapplies DT_RELCOUNT
 *    across DT_JMPREL and skips binding rel.plt[0]. Keep DT_RELCOUNT == 0 and
 *    initialize synchronization primitives lazily via atomics instead.
 */
#include <stddef.h>
#include <stdint.h>
#include "../common/touch-resample.h"

#ifdef OC_CARPLAY_TOUCH_HOST_TEST
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <unistd.h>
#endif

#ifndef OC_TOUCH_DIAG_PATH
#define OC_TOUCH_DIAG_PATH "/tmp/open-connect/touch-cp.diag"
#endif
#ifndef OC_TOUCH_DIAG_TMP_PATH
#define OC_TOUCH_DIAG_TMP_PATH "/tmp/open-connect/touch-cp.diag.tmp"
#endif
#ifndef OC_TOUCH_DIAG_PERIOD_MS
#define OC_TOUCH_DIAG_PERIOD_MS 5000
#endif
#ifndef OC_TOUCH_DIAG_STALL_MS
#define OC_TOUCH_DIAG_STALL_MS 1000
#endif
#ifndef OC_TOUCH_DIAG_UP_DEBOUNCE_MS
#define OC_TOUCH_DIAG_UP_DEBOUNCE_MS 250
#endif
#define OC_TOUCH_DIAG_BUF_CAP 768u

#define RTLD_NEXT ((void *)-1)

/* Opaque 128-byte aligned storage fits glibc ARMv7, Linux x86_64, and macOS. */
typedef struct {
    long long opaque[16];
} oc_mutex_t;

typedef struct {
    long long opaque[16];
} oc_cond_t;

typedef unsigned long oc_thread_t;

extern void *dlsym(void *handle, const char *symbol);

extern int pthread_mutex_init(oc_mutex_t *m, const void *attr);
extern int pthread_mutex_lock(oc_mutex_t *m);
extern int pthread_mutex_unlock(oc_mutex_t *m);
extern int pthread_cond_init(oc_cond_t *c, const void *attr);
extern int pthread_cond_wait(oc_cond_t *c, oc_mutex_t *m);
extern int pthread_cond_signal(oc_cond_t *c);
extern int pthread_create(oc_thread_t *t, const void *attr, void *(*fn)(void *), void *arg);
extern int pthread_detach(oc_thread_t t);
extern oc_thread_t pthread_self(void);
extern int pthread_equal(oc_thread_t a, oc_thread_t b);

extern unsigned long CFGetTypeID(const void *cf);
extern unsigned long CFDataGetTypeID(void);
extern const uint8_t *CFDataGetBytePtr(const void *data);
extern long CFDataGetLength(const void *data);

typedef int (*hid_set_prop_fn)(void *dev, void *prop, void *qual, void *val);
typedef int (*hid_deregister_fn)(void *dev);
typedef int (*hid_post_report_fn)(void *dev, const void *report, size_t len);
typedef void (*ap_cmd_completion_fn)(int status, void *resp, void *ctx);
typedef int (*ap_send_cmd_fn)(void *session, void *cmd, ap_cmd_completion_fn done, void *ctx);
typedef void (*ap_set_delegate_fn)(void *session, const void *delegate);
typedef int (*socket_read_data_fn)(int fd, void *buf, size_t len, size_t *io_offset);
typedef int (*socket_write_data_fn)(int fd, void *io_array, int *io_count);
typedef int (*socket_transport_read_fn)(void *buf, size_t max_len, size_t *out_len, void *ctx);
typedef int (*netsocket_read_internal_fn)(void *sock, size_t min_len, size_t max_len, void *buf,
                                          size_t *out_len, int flags, int32_t timeout_secs);
typedef int (*netsocket_get_native_fn)(void *sock);
typedef int (*screen_stream_process_data_fn)(void *me, const void *data, size_t len,
                                             uint64_t display_ticks, void *options,
                                             void *completion, void *ctx);

static hid_set_prop_fn real_hid_set_prop;
static hid_deregister_fn real_hid_deregister;
static hid_post_report_fn real_hid_post_report;
static ap_send_cmd_fn real_ap_send_cmd;
static ap_set_delegate_fn real_ap_set_delegate;
static socket_read_data_fn real_socket_read_data;
static socket_write_data_fn real_socket_write_data;
static socket_transport_read_fn real_socket_transport_read;
static netsocket_read_internal_fn real_netsocket_read_internal;
static netsocket_get_native_fn real_netsocket_get_native;
static screen_stream_process_data_fn real_screen_stream_process_data;

/*
 * Strict lock hierarchy (acyclic):
 *   1. g_post_lock  (serializes touch HIDDevicePostReport & HIDDeregisterDevice)
 *   2. libAirPlay httpQueue (entered inside real_ap_send_cmd)
 *   3. g_lock       (leaf mutex: state updates & condvar only; never calls AirPlay)
 *   Independent leaf mutex:
 *   - g_tos_lock    (guards g_tos_cache & AC_VO socket tagging; never nested with g_lock)
 */
static oc_mutex_t g_post_lock;
static oc_mutex_t g_lock;
static oc_mutex_t g_tos_lock;
static oc_cond_t g_cond;
static oc_cond_t g_rs_cond;
static int g_sync_state; /* 0 = uninit, 1 = initializing, 2 = ready */

static void *g_touch_dev;
static int g_touch_is_mt;
static uint16_t g_touch_max_x = 800u;
static uint16_t g_touch_max_y = 480u;
static uint32_t g_generation;
static uint32_t g_inflight;
static uint8_t g_prev_tip_mask;
static uint8_t g_has_pending;
static uint8_t g_pending_len;
static uint8_t g_pending_report[12];
static uint8_t g_has_last_sent;
static uint8_t g_last_sent_len;
static uint8_t g_last_sent_report[12];
static int g_flusher_started;

static int g_posting_active;
static oc_thread_t g_posting_tid;
static uint32_t g_posting_gen;
static uint8_t g_posting_record_last;
static uint8_t g_posting_len;
static uint8_t g_posting_report[12];

/* Runtime touch-pipeline telemetry: counters update under g_lock; file I/O runs only in flusher_main. */
typedef struct {
    int is_mt;
    uint32_t gen;
    uint32_t inflight;
    uint32_t max_inflight;
    uint32_t calls;
    uint32_t sent;
    uint32_t coalesced;
    uint32_t dedup;
    uint32_t flushes;
    uint32_t downs;
    uint32_t ups;
    uint32_t send_errs;
    uint32_t done_errs;
    uint32_t done_cnt;
    uint32_t rtt_cnt;
    uint32_t rtt_sum_ms;
    uint32_t rtt_max_ms;
    uint32_t rtt_last_ms;
    uint32_t rtt1_cnt;
    uint32_t rtt1_sum_ms;
    uint32_t rtt1_max_ms;
    uint32_t b_lt10;
    uint32_t b_10_25;
    uint32_t b_25_50;
    uint32_t b_50_100;
    uint32_t b_100_250;
    uint32_t b_gt250;
    uint32_t in_gap_max_ms;
    uint32_t in_gap_gt50;
    uint32_t quickack_ok;
    uint32_t tos_vo_ok;
    uint32_t vf_count;
    uint32_t vf_25;
    uint32_t vf_40;
    uint32_t vf_70;
    uint32_t vf_150;
    uint32_t vf_gap_max;
    uint32_t vf_proc_max;
    uint32_t ts_ms;
    uint32_t rs_on;
    uint32_t rs_emit;
    uint32_t rs_skif;
    uint32_t rs_skdd;
    uint32_t rs_upcl;
    uint32_t pll_locked;
} oc_touch_diag_t;

#define OC_SEND_TS_CAP 64u
#define OC_SEND_TS_MASK (OC_SEND_TS_CAP - 1u)
#define OC_RS_DEFAULT_LATENCY_US 10000
#define OC_RS_DEFAULT_PHASE_US   12000u
#define OC_RS_DEFAULT_MAX_PRED_US 10000

#define OC_TOS_CACHE_CAP 8u
#define OC_TOS_RECHECK_HITS 256u
typedef struct {
    int fd;
    uint16_t hits;
} oc_tos_cache_entry_t;

static oc_touch_diag_t g_diag;
static uint32_t g_quickack_ok;
static uint32_t g_tos_vo_ok;
static uint32_t g_tos_epoch;
static uint32_t g_tos_cache_epoch;
static uint32_t g_tos_cache_count;
static oc_tos_cache_entry_t g_tos_cache[OC_TOS_CACHE_CAP];
static uint32_t g_vf_count;
static uint32_t g_vf_25;
static uint32_t g_vf_40;
static uint32_t g_vf_70;
static uint32_t g_vf_150;
static uint32_t g_vf_gap_max;
static uint32_t g_vf_proc_max;
static uint32_t g_vf_last_state; /* 0u = unset, (enter_ms << 1) | 1u = valid */

/* Shared 60 Hz PWL-EMA resampler + video-frame PLL (cmu/features/common/touch-resample.h). */
static oc_rs_pll_t g_rs_pll;
static int g_resampler_started;
static int g_rs_enabled;
static int32_t g_rs_latency_us;
static uint32_t g_rs_phase_us;
static int32_t g_rs_max_pred_us;
static uint8_t g_rs_active;
static uint8_t g_rs_tip_mask;
static uint8_t g_rs_len;
static uint8_t g_rs_template[12];
static uint8_t g_rs_missed;
static uint8_t g_rs_idle_wait;
static uint64_t g_rs_next_tick_us;
static uint64_t g_rs_last_emit_us;
static oc_rs_finger_t g_rs_slots[2];
static uint32_t g_rs_emits;
static uint32_t g_rs_skip_inflight;
static uint32_t g_rs_skip_dedup;
static uint32_t g_rs_up_clamped;
static uint32_t g_send_ts[OC_SEND_TS_CAP];
static uint8_t g_send_unqueued[OC_SEND_TS_CAP];
static uint32_t g_ts_head;
static uint32_t g_ts_tail;
static uint32_t g_last_in_ms;
static uint8_t g_in_move;
static uint8_t g_diag_dirty;
static uint8_t g_diag_written;
static uint32_t g_diag_last_ms;
static uint32_t g_diag_last_in;

static void copy_bytes(uint8_t *dst, const uint8_t *src, size_t n) {
    for (size_t i = 0; i < n; ++i) dst[i] = src[i];
}

static void zero_bytes(uint8_t *dst, size_t n) {
    for (size_t i = 0; i < n; ++i) dst[i] = 0;
}

static int bytes_equal(const uint8_t *a, const uint8_t *b, size_t n) {
    for (size_t i = 0; i < n; ++i) {
        if (a[i] != b[i]) return 0;
    }
    return 1;
}

#if defined(__arm__) && defined(__ARM_EABI__) && !defined(__thumb__) && !defined(OC_CARPLAY_TOUCH_HOST_TEST)
static long touch_sys3(long nr, long a0, long a1, long a2) {
    register long r7 __asm__("r7") = nr;
    register long r0 __asm__("r0") = a0;
    register long r1 __asm__("r1") = a1;
    register long r2 __asm__("r2") = a2;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory", "cc");
    return r0;
}

static long touch_sys5(long nr, long a0, long a1, long a2, long a3, long a4) {
    register long r7 __asm__("r7") = nr;
    register long r0 __asm__("r0") = a0;
    register long r1 __asm__("r1") = a1;
    register long r2 __asm__("r2") = a2;
    register long r3 __asm__("r3") = a3;
    register long r4 __asm__("r4") = a4;
    __asm__ volatile("svc #0"
                     : "+r"(r0)
                     : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r7)
                     : "memory", "cc");
    return r0;
}

static int touch_set_quickack(int fd) {
    int one = 1;
    int zero = 0;
    /*
     * ARM EABI __NR_setsockopt = 294, IPPROTO_TCP = 6, TCP_QUICKACK = 12.
     * Setting 1 immediately flushes any pending trailing delayed ACK (avoiding
     * Linux 3.0.35's 40 ms delayed ACK vs iOS's TLP), then immediately setting
     * 0 restores pingpong=1 so multi-segment video frames use 1:2 ACK
     * decimation instead of flooding half-duplex 2.4 GHz Wi-Fi with 1:1 ACKs.
     */
    if (touch_sys5(294, (long)fd, 6L, 12L, (long)&one, (long)sizeof(one)) != 0) {
        return -1;
    }
    (void)touch_sys5(294, (long)fd, 6L, 12L, (long)&zero, (long)sizeof(zero));
    return 0;
}

static int touch_tag_ac_vo(int fd) {
    /*
     * Tag only the reverse-HTTP CarPlay HID TCP socket (SOCK_STREAM, non-loopback,
     * non-link-local IPv4 or IPv4-mapped IPv6, local port != 7000, currently
     * untagged DSCP 0) with DSCP 48 (0xC0 -> WMM AC_VO) while preserving ECN bits.
     * Returns: 1 = newly tagged AC_VO, 2 = already tagged AC_VO, 0 = skipped
     * (ineligible), -1 = syscall error.
     */
    int stype = 0;
    uint32_t tlen = (uint32_t)sizeof(stype);
    if (touch_sys5(295 /* __NR_getsockopt */, (long)fd, 1L /* SOL_SOCKET */,
                   3L /* SO_TYPE */, (long)&stype, (long)&tlen) != 0) {
        return -1;
    }
    if (stype != 1 /* SOCK_STREAM */) {
        return 0;
    }
    union {
        uint16_t family;
        struct {
            uint16_t sin_family;
            uint8_t sin_port[2];
            uint8_t sin_addr[4];
            uint8_t sin_zero[8];
        } v4;
        struct {
            uint16_t sin6_family;
            uint8_t sin6_port[2];
            uint32_t sin6_flowinfo;
            uint8_t sin6_addr[16];
            uint32_t sin6_scope_id;
        } v6;
    } sa;
    zero_bytes((uint8_t *)&sa, sizeof(sa));
    uint32_t slen = (uint32_t)sizeof(sa);
    if (touch_sys3(286 /* __NR_getsockname */, (long)fd, (long)&sa, (long)&slen) != 0) {
        return -1;
    }
    uint8_t ip4[4];
    uint16_t lport = 0u;
    if (sa.family == 2u /* AF_INET */ && slen >= 8u) {
        copy_bytes(ip4, sa.v4.sin_addr, 4u);
        lport = (uint16_t)(((uint16_t)sa.v4.sin_port[0] << 8) | (uint16_t)sa.v4.sin_port[1]);
    } else if (sa.family == 10u /* AF_INET6 */ && slen >= 24u) {
        /* Accept only IPv4-mapped IPv6 (::ffff:a.b.c.d); skip native IPv6 / USB fe80::. */
        int mapped = (sa.v6.sin6_addr[10] == 0xffu && sa.v6.sin6_addr[11] == 0xffu);
        for (int i = 0; i < 10 && mapped; ++i) {
            if (sa.v6.sin6_addr[i] != 0u) mapped = 0;
        }
        if (!mapped) return 0;
        copy_bytes(ip4, sa.v6.sin6_addr + 12, 4u);
        lport = (uint16_t)(((uint16_t)sa.v6.sin6_port[0] << 8) | (uint16_t)sa.v6.sin6_port[1]);
    } else {
        return 0;
    }
    /* Skip loopback (127.0.0.0/8), USB link-local (169.254.0.0/16), and RTSP port 7000. */
    if (ip4[0] == 127u || (ip4[0] == 169u && ip4[1] == 254u) || lport == 7000u) {
        return 0;
    }
    int cur = 0;
    uint32_t olen = (uint32_t)sizeof(cur);
    if (touch_sys5(295 /* __NR_getsockopt */, (long)fd, 0L /* IPPROTO_IP */,
                   1L /* IP_TOS */, (long)&cur, (long)&olen) != 0) {
        return -1;
    }
    if ((cur & 0xFC) == 0xC0) {
        return 2;
    }
    if ((cur & 0xFC) != 0) {
        return 0;
    }
    int tos = 0xC0 | (cur & 0x03);
    if (touch_sys5(294 /* __NR_setsockopt */, (long)fd, 0L /* IPPROTO_IP */,
                   1L /* IP_TOS */, (long)&tos, (long)sizeof(tos)) != 0) {
        return -1;
    }
    return 1;
}

static uint32_t touch_now_ms(void) {
    struct {
        long tv_sec;
        long tv_nsec;
    } ts = {0, 0};
    if (touch_sys3(263 /* __NR_clock_gettime */, 1 /* CLOCK_MONOTONIC */, (long)&ts, 0) != 0) {
        return 0u;
    }
    uint32_t nsec = (ts.tv_nsec >= 0 && ts.tv_nsec < 1000000000L) ? (uint32_t)ts.tv_nsec : 0u;
    uint32_t ms_part = 0u;
    static const uint32_t steps[3] = {100000000u, 10000000u, 1000000u};
    static const uint32_t mults[3] = {100u, 10u, 1u};
    for (unsigned i = 0; i < 3u; ++i) {
        while (nsec >= steps[i]) {
            nsec -= steps[i];
            ms_part += mults[i];
        }
    }
    return (uint32_t)ts.tv_sec * 1000u + ms_part;
}

static uint64_t touch_now_us(void) {
    struct {
        long tv_sec;
        long tv_nsec;
    } ts = {0, 0};
    if (touch_sys3(263 /* __NR_clock_gettime */, 1 /* CLOCK_MONOTONIC */, (long)&ts, 0) != 0) {
        return 0u;
    }
    uint32_t nsec = (ts.tv_nsec >= 0 && ts.tv_nsec < 1000000000L) ? (uint32_t)ts.tv_nsec : 0u;
    uint32_t us_part = (uint32_t)oc_rs_udiv64_u32((uint64_t)nsec, 1000u, NULL);
    return (uint64_t)(uint32_t)ts.tv_sec * 1000000ULL + (uint64_t)us_part;
}

static void touch_sleep_until_us(uint64_t target_us) {
    uint32_t rem_us = 0u;
    uint64_t sec = oc_rs_udiv64_u32(target_us, 1000000u, &rem_us);
    struct {
        long tv_sec;
        long tv_nsec;
    } ts;
    ts.tv_sec = (long)sec;
    ts.tv_nsec = (long)(rem_us * 1000u);
    /* __NR_clock_nanosleep = 265, CLOCK_MONOTONIC = 1, TIMER_ABSTIME = 1 */
    while (touch_sys5(265, 1L, 1L, (long)&ts, 0L, 0L) == -4 /* -EINTR */) {
    }
}

static void touch_write_file(const char *buf, size_t len) {
    /* ARM32 O_WRONLY|O_CREAT|O_TRUNC|O_NOFOLLOW|O_NONBLOCK|O_CLOEXEC */
    const long flags = 01 | 0100 | 01000 | 0100000 | 04000 | 02000000;
    long fd = touch_sys3(5 /* __NR_open */, (long)OC_TOUCH_DIAG_TMP_PATH, flags, 0644);
    if (fd < 0) return;
    size_t off = 0;
    int ok = 1;
    while (off < len) {
        long n = touch_sys3(4 /* __NR_write */, fd, (long)(buf + off), (long)(len - off));
        if (n == -4) continue; /* EINTR */
        if (n <= 0) {
            ok = 0;
            break;
        }
        off += (size_t)n;
    }
    if (touch_sys3(6 /* __NR_close */, fd, 0, 0) < 0) ok = 0;
    if (!ok || touch_sys3(38 /* __NR_rename */, (long)OC_TOUCH_DIAG_TMP_PATH,
                          (long)OC_TOUCH_DIAG_PATH, 0) < 0) {
        (void)touch_sys3(10 /* __NR_unlink */, (long)OC_TOUCH_DIAG_TMP_PATH, 0, 0);
    }
}
#else
static int touch_set_quickack(int fd) {
#ifdef OC_CARPLAY_TOUCH_HOST_TEST
    extern int oc_test_set_quickack(int fd, int val);
    if (oc_test_set_quickack(fd, 1) != 0) return -1;
    (void)oc_test_set_quickack(fd, 0);
    return 0;
#else
    (void)fd;
    return -1;
#endif
}

static int touch_tag_ac_vo(int fd) {
#ifdef OC_CARPLAY_TOUCH_HOST_TEST
    extern int oc_test_tag_touch_tos(int fd);
    return oc_test_tag_touch_tos(fd);
#else
    (void)fd;
    return -1;
#endif
}

static uint32_t touch_now_ms(void) {
#ifdef OC_CARPLAY_TOUCH_HOST_TEST
    extern uint32_t oc_test_now_ms(void);
    return oc_test_now_ms();
#else
    return 0u;
#endif
}

static uint64_t touch_now_us(void) {
#ifdef OC_CARPLAY_TOUCH_HOST_TEST
    extern uint64_t oc_test_now_us(void);
    return oc_test_now_us();
#else
    return (uint64_t)touch_now_ms() * 1000ULL;
#endif
}

static void touch_sleep_until_us(uint64_t target_us) {
#ifdef OC_CARPLAY_TOUCH_HOST_TEST
    extern void oc_test_sleep_until_us(uint64_t target_us);
    oc_test_sleep_until_us(target_us);
#else
    (void)target_us;
#endif
}

static void touch_write_file(const char *buf, size_t len) {
#ifdef OC_CARPLAY_TOUCH_HOST_TEST
    int fd = open(OC_TOUCH_DIAG_TMP_PATH,
                  O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC, 0644);
    if (fd < 0) return;
    size_t off = 0;
    int ok = 1;
    while (off < len) {
        ssize_t n = write(fd, buf + off, len - off);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) {
            ok = 0;
            break;
        }
        off += (size_t)n;
    }
    if (close(fd) < 0) ok = 0;
    if (!ok || rename(OC_TOUCH_DIAG_TMP_PATH, OC_TOUCH_DIAG_PATH) != 0) {
        (void)unlink(OC_TOUCH_DIAG_TMP_PATH);
    }
#else
    (void)buf;
    (void)len;
#endif
}
#endif

static size_t diag_append_str(char *dst, size_t cap, size_t pos, const char *s) {
    while (*s && pos + 1u < cap) dst[pos++] = *s++;
    return pos;
}

static size_t diag_append_u32(char *dst, size_t cap, size_t pos, uint32_t v) {
    static const uint32_t p10[10] = {
        1000000000u, 100000000u, 10000000u, 1000000u, 100000u,
        10000u, 1000u, 100u, 10u, 1u
    };
    int started = 0;
    for (unsigned i = 0; i < 10u; ++i) {
        unsigned d = 0u;
        while (v >= p10[i]) {
            v -= p10[i];
            d++;
        }
        if (d || started || i == 9u) {
            started = 1;
            if (pos + 1u < cap) dst[pos++] = (char)('0' + d);
        }
    }
    return pos;
}

static size_t diag_append_kv(char *dst, size_t cap, size_t pos, const char *k, uint32_t v) {
    if (pos > 0u) pos = diag_append_str(dst, cap, pos, " ");
    pos = diag_append_str(dst, cap, pos, k);
    pos = diag_append_str(dst, cap, pos, "=");
    return diag_append_u32(dst, cap, pos, v);
}

static size_t format_touch_diag(char *buf, size_t cap, const oc_touch_diag_t *d) {
    size_t pos = 0;
    pos = diag_append_kv(buf, cap, pos, "mt", d->is_mt ? 1u : 0u);
    pos = diag_append_kv(buf, cap, pos, "gen", d->gen);
    pos = diag_append_kv(buf, cap, pos, "in", d->inflight);
    pos = diag_append_kv(buf, cap, pos, "max_in", d->max_inflight);
    pos = diag_append_kv(buf, cap, pos, "calls", d->calls);
    pos = diag_append_kv(buf, cap, pos, "sent", d->sent);
    pos = diag_append_kv(buf, cap, pos, "coal", d->coalesced);
    pos = diag_append_kv(buf, cap, pos, "dedup", d->dedup);
    pos = diag_append_kv(buf, cap, pos, "flush", d->flushes);
    pos = diag_append_kv(buf, cap, pos, "down", d->downs);
    pos = diag_append_kv(buf, cap, pos, "up", d->ups);
    pos = diag_append_kv(buf, cap, pos, "serr", d->send_errs);
    pos = diag_append_kv(buf, cap, pos, "derr", d->done_errs);
    pos = diag_append_kv(buf, cap, pos, "done", d->done_cnt);
    pos = diag_append_kv(buf, cap, pos, "rtt_cnt", d->rtt_cnt);
    pos = diag_append_kv(buf, cap, pos, "rtt_sum", d->rtt_sum_ms);
    pos = diag_append_kv(buf, cap, pos, "rtt_max", d->rtt_max_ms);
    pos = diag_append_kv(buf, cap, pos, "rtt_last", d->rtt_last_ms);
    pos = diag_append_kv(buf, cap, pos, "rtt1_cnt", d->rtt1_cnt);
    pos = diag_append_kv(buf, cap, pos, "rtt1_sum", d->rtt1_sum_ms);
    pos = diag_append_kv(buf, cap, pos, "rtt1_max", d->rtt1_max_ms);
    pos = diag_append_kv(buf, cap, pos, "b10", d->b_lt10);
    pos = diag_append_kv(buf, cap, pos, "b25", d->b_10_25);
    pos = diag_append_kv(buf, cap, pos, "b50", d->b_25_50);
    pos = diag_append_kv(buf, cap, pos, "b100", d->b_50_100);
    pos = diag_append_kv(buf, cap, pos, "b250", d->b_100_250);
    pos = diag_append_kv(buf, cap, pos, "b250p", d->b_gt250);
    pos = diag_append_kv(buf, cap, pos, "gap_max", d->in_gap_max_ms);
    pos = diag_append_kv(buf, cap, pos, "gap50", d->in_gap_gt50);
    pos = diag_append_kv(buf, cap, pos, "qa", d->quickack_ok);
    pos = diag_append_kv(buf, cap, pos, "vo", d->tos_vo_ok);
    pos = diag_append_kv(buf, cap, pos, "vf", d->vf_count);
    pos = diag_append_kv(buf, cap, pos, "vf25", d->vf_25);
    pos = diag_append_kv(buf, cap, pos, "vf40", d->vf_40);
    pos = diag_append_kv(buf, cap, pos, "vf70", d->vf_70);
    pos = diag_append_kv(buf, cap, pos, "vf150", d->vf_150);
    pos = diag_append_kv(buf, cap, pos, "vfgap", d->vf_gap_max);
    pos = diag_append_kv(buf, cap, pos, "vpmax", d->vf_proc_max);
    pos = diag_append_kv(buf, cap, pos, "ts_ms", d->ts_ms);
    pos = diag_append_kv(buf, cap, pos, "rs_on", d->rs_on ? 1u : 0u);
    pos = diag_append_kv(buf, cap, pos, "rs_emit", d->rs_emit);
    pos = diag_append_kv(buf, cap, pos, "rs_skif", d->rs_skif);
    pos = diag_append_kv(buf, cap, pos, "rs_skdd", d->rs_skdd);
    pos = diag_append_kv(buf, cap, pos, "rs_upcl", d->rs_upcl);
    pos = diag_append_kv(buf, cap, pos, "pll", d->pll_locked ? 1u : 0u);
    if (pos + 1u < cap) buf[pos++] = '\n';
    if (cap > 0u) buf[pos] = '\0';
    return pos;
}

static void write_touch_diag_snapshot(const oc_touch_diag_t *d) {
    char buf[OC_TOUCH_DIAG_BUF_CAP];
    size_t pos = format_touch_diag(buf, sizeof(buf), d);
    touch_write_file(buf, pos);
}

#ifdef OC_CARPLAY_TOUCH_HOST_TEST
__attribute__((visibility("default")))
size_t oc_test_carplay_touch_format_max(char buf[OC_TOUCH_DIAG_BUF_CAP]) {
    oc_touch_diag_t d;
    d.is_mt = 1;
    d.gen = 0xffffffffu;
    d.inflight = 0xffffffffu;
    d.max_inflight = 0xffffffffu;
    d.calls = 0xffffffffu;
    d.sent = 0xffffffffu;
    d.coalesced = 0xffffffffu;
    d.dedup = 0xffffffffu;
    d.flushes = 0xffffffffu;
    d.downs = 0xffffffffu;
    d.ups = 0xffffffffu;
    d.send_errs = 0xffffffffu;
    d.done_errs = 0xffffffffu;
    d.done_cnt = 0xffffffffu;
    d.rtt_cnt = 0xffffffffu;
    d.rtt_sum_ms = 0xffffffffu;
    d.rtt_max_ms = 0xffffffffu;
    d.rtt_last_ms = 0xffffffffu;
    d.rtt1_cnt = 0xffffffffu;
    d.rtt1_sum_ms = 0xffffffffu;
    d.rtt1_max_ms = 0xffffffffu;
    d.b_lt10 = 0xffffffffu;
    d.b_10_25 = 0xffffffffu;
    d.b_25_50 = 0xffffffffu;
    d.b_50_100 = 0xffffffffu;
    d.b_100_250 = 0xffffffffu;
    d.b_gt250 = 0xffffffffu;
    d.in_gap_max_ms = 0xffffffffu;
    d.in_gap_gt50 = 0xffffffffu;
    d.quickack_ok = 0xffffffffu;
    d.tos_vo_ok = 0xffffffffu;
    d.vf_count = 0xffffffffu;
    d.vf_25 = 0xffffffffu;
    d.vf_40 = 0xffffffffu;
    d.vf_70 = 0xffffffffu;
    d.vf_150 = 0xffffffffu;
    d.vf_gap_max = 0xffffffffu;
    d.vf_proc_max = 0xffffffffu;
    d.ts_ms = 0xffffffffu;
    d.rs_on = 1u;
    d.rs_emit = 0xffffffffu;
    d.rs_skif = 0xffffffffu;
    d.rs_skdd = 0xffffffffu;
    d.rs_upcl = 0xffffffffu;
    d.pll_locked = 1u;
    return format_touch_diag(buf, OC_TOUCH_DIAG_BUF_CAP, &d);
}
#endif

static void *resolve_next(void **slot, const char *name) {
    void *fn = __atomic_load_n(slot, __ATOMIC_ACQUIRE);
    if (!fn) {
        fn = dlsym(RTLD_NEXT, name);
        __atomic_store_n(slot, fn, __ATOMIC_RELEASE);
    }
    if (!fn) __builtin_trap();
    return fn;
}

static void oc_carplay_touch_init(void) {
    if (__atomic_load_n(&g_sync_state, __ATOMIC_ACQUIRE) == 2) return;
    int expected = 0;
    if (__atomic_compare_exchange_n(&g_sync_state, &expected, 1, 0,
                                    __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
        (void)pthread_mutex_init(&g_post_lock, NULL);
        (void)pthread_mutex_init(&g_lock, NULL);
        (void)pthread_mutex_init(&g_tos_lock, NULL);
        (void)pthread_cond_init(&g_cond, NULL);
        (void)pthread_cond_init(&g_rs_cond, NULL);
        g_touch_max_x = 800u;
        g_touch_max_y = 480u;
        g_rs_latency_us = OC_RS_DEFAULT_LATENCY_US;
        g_rs_phase_us = OC_RS_DEFAULT_PHASE_US;
        g_rs_max_pred_us = OC_RS_DEFAULT_MAX_PRED_US;
#ifdef OC_CARPLAY_TOUCH_HOST_TEST
        g_rs_enabled = 0;
#else
        g_rs_enabled = 1;
#endif
        __atomic_store_n(&g_sync_state, 2, __ATOMIC_RELEASE);
    } else {
        while (__atomic_load_n(&g_sync_state, __ATOMIC_ACQUIRE) != 2) {
            __asm__ volatile("" ::: "memory");
        }
    }
}

/*
 * Standard USB HID Touch Screen descriptor check:
 *   05 0D       Usage Page (Digitizers)
 *   09 04       Usage (Touch Screen)
 * Walks USB HID short/long item boundaries tracking the active Usage Page,
 * and classifies as 12-byte multi-touch only when Usage (Transducer Index = 0x38)
 * appears under Usage Page 0x0D (Digitizers).
 */
static int classify_touch_descriptor(const uint8_t *desc, long len, int *is_mt,
                                     uint16_t *max_x_out, uint16_t *max_y_out) {
    if (!desc || len < 16) return 0;
    if (desc[0] != 0x05u || desc[1] != 0x0Du || desc[2] != 0x09u || desc[3] != 0x04u) {
        return 0;
    }
    uint16_t usage_page = 0x0Du;
    uint32_t logical_max = 0u;
    uint16_t max_x = 0u;
    uint16_t max_y = 0u;
    int seen_x = 0;
    int seen_y = 0;
    int mt = 0;
    long i = 4;
    while (i < len) {
        uint8_t tag = desc[i];
        long step;
        if (tag == 0xFEu) {
            if (i + 2 >= len) break;
            step = 3 + (long)desc[i + 1];
        } else {
            uint8_t sz = (tag & 3u) == 3u ? 4u : (uint8_t)(tag & 3u);
            step = 1 + (long)sz;
            if (i + step > len) break;
            uint8_t prefix = (uint8_t)(tag & 0xFCu);
            if (prefix == 0x04u) {
                /* Global item: Usage Page */
                if (sz == 1u) {
                    usage_page = desc[i + 1];
                } else if (sz == 2u) {
                    usage_page = (uint16_t)(desc[i + 1] | ((uint16_t)desc[i + 2] << 8));
                }
            } else if (prefix == 0x24u) {
                /* Global item: Logical Maximum */
                uint32_t val = 0u;
                if (sz == 1u) {
                    val = (uint32_t)desc[i + 1];
                } else if (sz == 2u) {
                    val = (uint32_t)desc[i + 1] | ((uint32_t)desc[i + 2] << 8);
                } else if (sz == 4u) {
                    val = (uint32_t)desc[i + 1] | ((uint32_t)desc[i + 2] << 8) |
                          ((uint32_t)desc[i + 3] << 16) | ((uint32_t)desc[i + 4] << 24);
                }
                logical_max = val;
            } else if (prefix == 0x08u && sz == 1u) {
                if (usage_page == 0x0Du && desc[i + 1] == 0x38u) {
                    /* Local item: Usage (Transducer Index) under Digitizers */
                    mt = 1;
                } else if (usage_page == 0x01u && desc[i + 1] == 0x30u) {
                    seen_x = 1;
                } else if (usage_page == 0x01u && desc[i + 1] == 0x31u) {
                    seen_y = 1;
                }
            } else if ((tag & 0x0Cu) == 0x00u) {
                /* Main item (Input/Output/Feature/Collection/End Collection) */
                if (prefix == 0x80u && logical_max > 0u) {
                    uint16_t lmax16 = (logical_max > 0xffffu) ? 0xffffu : (uint16_t)logical_max;
                    if (seen_x && max_x == 0u) max_x = lmax16;
                    if (seen_y && max_y == 0u) max_y = lmax16;
                }
                seen_x = 0;
                seen_y = 0;
            }
        }
        i += step;
    }
    *is_mt = mt;
    if (max_x_out) *max_x_out = (max_x != 0u) ? max_x : 800u;
    if (max_y_out) *max_y_out = (max_y != 0u) ? max_y : 480u;
    return 1;
}

static int post_touch_report_serialized(hid_post_report_fn post_fn, void *dev,
                                        const uint8_t *buf, size_t len,
                                        int stamp_move_exit, int record_last_sent) {
    oc_thread_t self = pthread_self();
    (void)pthread_mutex_lock(&g_lock);
    g_posting_tid = self;
    g_posting_active = 1;
    g_posting_gen = g_generation;
    if (record_last_sent && len > 0u && len <= sizeof(g_posting_report)) {
        g_posting_record_last = 1u;
        g_posting_len = (uint8_t)len;
        copy_bytes(g_posting_report, buf, len);
    } else {
        g_posting_record_last = 0u;
        g_posting_len = 0u;
    }
    g_has_last_sent = 0u;
    g_last_sent_len = 0u;
    (void)pthread_mutex_unlock(&g_lock);

    int rc = post_fn(dev, buf, len);

    (void)pthread_mutex_lock(&g_lock);
    g_posting_active = 0;
    g_posting_record_last = 0u;
    g_posting_len = 0u;
    if (rc != 0) {
        g_has_last_sent = 0u;
        g_last_sent_len = 0u;
    }
    if (stamp_move_exit && g_in_move) {
        g_last_in_ms = touch_now_ms();
    }
    (void)pthread_mutex_unlock(&g_lock);
    return rc;
}

static void *flusher_main(void *arg) {
    (void)arg;
    for (;;) {
        int do_flush = 0;
        int want_diag = 0;
        oc_touch_diag_t snap;
        (void)pthread_mutex_lock(&g_lock);
        while (!((g_has_pending && g_inflight == 0u && g_touch_dev != NULL) || g_diag_dirty)) {
            (void)pthread_cond_wait(&g_cond, &g_lock);
        }
        /* Always prioritize flushing a held MOVE ahead of diag file I/O. */
        if (g_has_pending && g_inflight == 0u && g_touch_dev != NULL) {
            do_flush = 1;
        } else if (g_diag_dirty != 0u) {
            uint32_t now = touch_now_ms();
            copy_bytes((uint8_t *)&snap, (const uint8_t *)&g_diag, sizeof(snap));
            snap.is_mt = g_touch_is_mt;
            snap.gen = g_generation;
            snap.inflight = g_inflight;
            snap.quickack_ok = __atomic_load_n(&g_quickack_ok, __ATOMIC_RELAXED);
            snap.tos_vo_ok = __atomic_load_n(&g_tos_vo_ok, __ATOMIC_RELAXED);
            snap.vf_count = __atomic_load_n(&g_vf_count, __ATOMIC_RELAXED);
            snap.vf_25 = __atomic_load_n(&g_vf_25, __ATOMIC_RELAXED);
            snap.vf_40 = __atomic_load_n(&g_vf_40, __ATOMIC_RELAXED);
            snap.vf_70 = __atomic_load_n(&g_vf_70, __ATOMIC_RELAXED);
            snap.vf_150 = __atomic_load_n(&g_vf_150, __ATOMIC_RELAXED);
            snap.vf_gap_max = __atomic_load_n(&g_vf_gap_max, __ATOMIC_RELAXED);
            snap.vf_proc_max = __atomic_load_n(&g_vf_proc_max, __ATOMIC_RELAXED);
            snap.ts_ms = now;
            snap.rs_on = g_rs_enabled ? 1u : 0u;
            snap.rs_emit = g_rs_emits;
            snap.rs_skif = g_rs_skip_inflight;
            snap.rs_skdd = g_rs_skip_dedup;
            snap.rs_upcl = g_rs_up_clamped;
            snap.pll_locked = (uint32_t)oc_rs_pll_is_locked(&g_rs_pll);
            g_diag_dirty = 0u;
            g_diag_last_ms = now;
            g_diag_last_in = g_inflight;
            g_diag_written = 1u;
            want_diag = 1;
        }
        (void)pthread_mutex_unlock(&g_lock);

        if (do_flush) {
            /* Acquire g_post_lock first to preserve strict lock order and FIFO delivery. */
            (void)pthread_mutex_lock(&g_post_lock);
            void *dev = NULL;
            uint8_t flush_buf[12];
            size_t flush_len = 0;
            (void)pthread_mutex_lock(&g_lock);
            if (g_has_pending && g_inflight == 0u && g_touch_dev != NULL) {
                dev = g_touch_dev;
                flush_len = g_pending_len;
                copy_bytes(flush_buf, g_pending_report, flush_len);
                g_has_pending = 0;
                g_diag.flushes++;
            }
            (void)pthread_mutex_unlock(&g_lock);

            if (dev != NULL) {
                hid_post_report_fn post_fn = (hid_post_report_fn)resolve_next(
                    (void **)&real_hid_post_report, "HIDDevicePostReport");
                (void)post_touch_report_serialized(post_fn, dev, flush_buf, flush_len, 0, 1);
            }
            (void)pthread_mutex_unlock(&g_post_lock);
        } else if (want_diag) {
            write_touch_diag_snapshot(&snap);
        }
    }
    return NULL;
}

static void oc_read_slot_xy(const uint8_t *buf, size_t len, int slot, uint16_t *x, uint16_t *y) {
    if (len == 5u) {
        *x = (uint16_t)((uint16_t)buf[1] | ((uint16_t)buf[2] << 8));
        *y = (uint16_t)((uint16_t)buf[3] | ((uint16_t)buf[4] << 8));
    } else {
        size_t off = (slot == 0) ? 2u : 8u;
        *x = (uint16_t)((uint16_t)buf[off] | ((uint16_t)buf[off + 1u] << 8));
        *y = (uint16_t)((uint16_t)buf[off + 2u] | ((uint16_t)buf[off + 3u] << 8));
    }
}

static void oc_write_slot_xy(uint8_t *buf, size_t len, int slot, uint16_t x, uint16_t y) {
    if (len == 5u) {
        buf[1] = (uint8_t)(x & 0xffu);
        buf[2] = (uint8_t)(x >> 8);
        buf[3] = (uint8_t)(y & 0xffu);
        buf[4] = (uint8_t)(y >> 8);
    } else {
        size_t off = (slot == 0) ? 2u : 8u;
        buf[off] = (uint8_t)(x & 0xffu);
        buf[off + 1u] = (uint8_t)(x >> 8);
        buf[off + 2u] = (uint8_t)(y & 0xffu);
        buf[off + 3u] = (uint8_t)(y >> 8);
    }
}

#ifdef OC_CARPLAY_TOUCH_HOST_TEST
__attribute__((visibility("default")))
void oc_test_carplay_touch_set_resample(int enabled, int32_t latency_us,
                                        uint32_t phase_us, int32_t max_pred_us) {
    oc_carplay_touch_init();
    (void)pthread_mutex_lock(&g_lock);
    g_rs_enabled = enabled ? 1 : 0;
    g_rs_latency_us = latency_us;
    g_rs_phase_us = (phase_us > 16666u) ? 16666u : phase_us;
    g_rs_max_pred_us = (max_pred_us < 0) ? 0 : max_pred_us;
    if (!g_rs_enabled) {
        g_rs_active = 0u;
        g_rs_missed = 0u;
        g_rs_idle_wait = 0u;
    }
    (void)pthread_cond_signal(&g_rs_cond);
    (void)pthread_mutex_unlock(&g_lock);
}
#endif

static void *resampler_main(void *arg) {
    (void)arg;
    for (;;) {
        uint64_t target_us = 0u;
        int immediate = 0;
        (void)pthread_mutex_lock(&g_lock);
        while (!g_rs_active || !g_rs_enabled || g_touch_dev == NULL ||
               g_rs_idle_wait || (g_rs_missed && g_inflight > 0u)) {
            (void)pthread_cond_wait(&g_rs_cond, &g_lock);
        }
        if (g_rs_missed && g_inflight == 0u) {
            immediate = 1;
        } else {
            target_us = g_rs_next_tick_us;
        }
        (void)pthread_mutex_unlock(&g_lock);

        if (!immediate) {
            uint64_t now0 = touch_now_us();
            if (target_us > now0) {
                uint64_t sleep_to = (target_us - now0 > 25000ULL) ? (now0 + 25000ULL) : target_us;
                touch_sleep_until_us(sleep_to);
            }
        }

        /* Strict lock order: g_post_lock -> g_lock. */
        (void)pthread_mutex_lock(&g_post_lock);
        void *dev = NULL;
        uint8_t out_buf[12];
        size_t out_len = 0u;
        uint32_t snap_gen = 0u;
        uint64_t emit_ts_us = 0u;
        uint16_t cand_x[2] = {0u, 0u};
        uint16_t cand_y[2] = {0u, 0u};
        uint8_t cand_mask = 0u;
        uint8_t clear_dirty[2] = {0u, 0u};
        (void)pthread_mutex_lock(&g_lock);
        if (g_rs_active && g_rs_enabled && g_touch_dev != NULL) {
            uint64_t now_us = touch_now_us();
            if (g_rs_missed && g_inflight == 0u) immediate = 1;
            if (immediate || now_us + 500ULL >= g_rs_next_tick_us) {
                int any_streaming = 0;
                int any_dirty = 0;
                for (int s = 0; s < 2; ++s) {
                    if ((g_rs_tip_mask & (1u << s)) && g_rs_slots[s].active) {
                        if (oc_rs_finger_is_streaming(&g_rs_slots[s], now_us)) any_streaming = 1;
                        if (g_rs_slots[s].dirty) any_dirty = 1;
                    }
                }
                if (!any_streaming && !any_dirty) {
                    g_rs_idle_wait = 1u;
                    g_rs_missed = 0u;
                } else {
                    g_rs_next_tick_us = oc_rs_pll_next_tick_us(&g_rs_pll, now_us + 6000ULL,
                                                               g_rs_phase_us);
                    int allow_emit = immediate || (!any_streaming && any_dirty) ||
                                     g_rs_last_emit_us == 0u ||
                                     (now_us + 500ULL >= g_rs_last_emit_us + 6000ULL);
                    if (allow_emit) {
                        if (g_inflight > 0u) {
                            g_rs_skip_inflight++;
                            g_rs_missed = 1u;
                        } else {
                            out_len = g_rs_len;
                            copy_bytes(out_buf, g_rs_template, out_len);
                            cand_mask = g_rs_tip_mask;
                            for (int s = 0; s < 2; ++s) {
                                if ((g_rs_tip_mask & (1u << s)) && g_rs_slots[s].active) {
                                    uint16_t ex = g_rs_slots[s].emit_x;
                                    uint16_t ey = g_rs_slots[s].emit_y;
                                    if (g_rs_slots[s].count >= 2u) {
                                        int streaming = oc_rs_finger_is_streaming(
                                            &g_rs_slots[s], now_us);
                                        int32_t eff_pred = streaming ? g_rs_max_pred_us : 0;
                                        oc_rs_finger_eval(&g_rs_slots[s], now_us,
                                                          g_rs_latency_us, eff_pred,
                                                          g_touch_max_x, g_touch_max_y, &ex, &ey);
                                        int64_t t_eval = (int64_t)now_us - (int64_t)g_rs_latency_us;
                                        if (!streaming ||
                                            t_eval >= (int64_t)g_rs_slots[s].t_us[g_rs_slots[s].head]) {
                                            clear_dirty[s] = 1u;
                                        }
                                    } else {
                                        ex = g_rs_slots[s].x[g_rs_slots[s].head];
                                        ey = g_rs_slots[s].y[g_rs_slots[s].head];
                                        clear_dirty[s] = 1u;
                                    }
                                    oc_write_slot_xy(out_buf, out_len, s, ex, ey);
                                    cand_x[s] = ex;
                                    cand_y[s] = ey;
                                }
                            }
                            if (g_has_last_sent && g_last_sent_len == out_len &&
                                bytes_equal(out_buf, g_last_sent_report, out_len)) {
                                g_rs_skip_dedup++;
                                g_rs_missed = 0u;
                                for (int s = 0; s < 2; ++s) {
                                    if (clear_dirty[s]) g_rs_slots[s].dirty = 0u;
                                }
                            } else {
                                dev = g_touch_dev;
                                snap_gen = g_generation;
                                emit_ts_us = now_us;
                            }
                        }
                    }
                }
            }
        }
        (void)pthread_mutex_unlock(&g_lock);

        if (dev != NULL) {
            hid_post_report_fn post_fn = (hid_post_report_fn)resolve_next(
                (void **)&real_hid_post_report, "HIDDevicePostReport");
            int rc = post_touch_report_serialized(post_fn, dev, out_buf, out_len, 0, 1);
            (void)pthread_mutex_lock(&g_lock);
            if (g_generation == snap_gen) {
                if (rc == 0) {
                    for (int s = 0; s < 2; ++s) {
                        if ((cand_mask & (1u << s)) && g_rs_slots[s].active) {
                            g_rs_slots[s].emit_x = cand_x[s];
                            g_rs_slots[s].emit_y = cand_y[s];
                            g_rs_slots[s].has_emitted = 1u;
                            if (clear_dirty[s]) g_rs_slots[s].dirty = 0u;
                        }
                    }
                    g_rs_emits++;
                    g_rs_missed = 0u;
                    g_rs_last_emit_us = emit_ts_us;
                } else {
                    for (int s = 0; s < 2; ++s) {
                        g_rs_slots[s].dirty = 0u;
                    }
                    g_rs_missed = 0u;
                    g_rs_idle_wait = 1u;
                }
            }
            (void)pthread_mutex_unlock(&g_lock);
        }
        (void)pthread_mutex_unlock(&g_post_lock);
    }
    return NULL;
}

/* Called under g_post_lock only (never under leaf mutex g_lock). */
static void ensure_flusher_under_post_lock(void) {
    if (!__atomic_load_n(&g_flusher_started, __ATOMIC_ACQUIRE)) {
        oc_thread_t tid = 0;
        if (pthread_create(&tid, NULL, flusher_main, NULL) == 0) {
            (void)pthread_detach(tid);
            __atomic_store_n(&g_flusher_started, 1, __ATOMIC_RELEASE);
        }
    }
    if (!__atomic_load_n(&g_resampler_started, __ATOMIC_ACQUIRE)) {
        oc_thread_t tid = 0;
        if (pthread_create(&tid, NULL, resampler_main, NULL) == 0) {
            (void)pthread_detach(tid);
            __atomic_store_n(&g_resampler_started, 1, __ATOMIC_RELEASE);
        }
    }
}

static void maybe_signal_diag_locked_check(void) {
    if (__atomic_load_n(&g_sync_state, __ATOMIC_ACQUIRE) == 2 &&
        __atomic_load_n(&g_flusher_started, __ATOMIC_ACQUIRE)) {
        (void)pthread_mutex_lock(&g_lock);
        if (!g_diag_dirty) {
            g_diag_dirty = 1u;
            (void)pthread_cond_signal(&g_cond);
        }
        (void)pthread_mutex_unlock(&g_lock);
    }
}

/*
 * One-shot Linux TCP_QUICKACK flush after completed CoreUtils reads: setting 1
 * flushes any trailing odd-segment delayed ACK immediately (avoiding Linux
 * 3.0.35's 40 ms delayed ACK vs iOS's TLP), then setting 0 restores pingpong=1
 * so multi-segment video bursts use 1:2 ACK decimation over half-duplex Wi-Fi.
 */
static void arm_tcp_quickack(int fd) {
    if (fd < 0) return;
    if (touch_set_quickack(fd) == 0) {
        uint32_t n = __atomic_add_fetch(&g_quickack_ok, 1u, __ATOMIC_RELAXED);
        if (n == 1u || (n & 1023u) == 0u) {
            maybe_signal_diag_locked_check();
        }
    }
}

static void invalidate_tos_cache(void) {
    (void)__atomic_add_fetch(&g_tos_epoch, 1u, __ATOMIC_RELEASE);
}

static void evict_tos_cache_fd(int fd) {
    if (fd < 0 || __atomic_load_n(&g_sync_state, __ATOMIC_ACQUIRE) != 2) return;
    (void)pthread_mutex_lock(&g_tos_lock);
    for (uint32_t i = 0u; i < g_tos_cache_count; ++i) {
        if (g_tos_cache[i].fd == fd) {
            g_tos_cache_count--;
            g_tos_cache[i] = g_tos_cache[g_tos_cache_count];
            break;
        }
    }
    (void)pthread_mutex_unlock(&g_tos_lock);
}

static void maybe_tag_touch_ac_vo(int fd) {
    if (fd < 0 || __atomic_load_n(&g_touch_dev, __ATOMIC_ACQUIRE) == NULL) return;
    oc_carplay_touch_init();
    int signal_diag = 0;
    (void)pthread_mutex_lock(&g_tos_lock);
    uint32_t ep = __atomic_load_n(&g_tos_epoch, __ATOMIC_ACQUIRE);
    if (ep != g_tos_cache_epoch) {
        g_tos_cache_count = 0u;
        g_tos_cache_epoch = ep;
    }
    int slot = -1;
    for (uint32_t i = 0u; i < g_tos_cache_count; ++i) {
        if (g_tos_cache[i].fd == fd) {
            slot = (int)i;
            break;
        }
    }
    if (slot >= 0 && g_tos_cache[slot].hits < OC_TOS_RECHECK_HITS) {
        g_tos_cache[slot].hits++;
        (void)pthread_mutex_unlock(&g_tos_lock);
        return;
    }
    int rc = touch_tag_ac_vo(fd);
    if (rc == 1 || rc == 0) {
        if (slot >= 0) {
            g_tos_cache[slot].hits = 0u;
        } else {
            uint32_t idx = (g_tos_cache_count < OC_TOS_CACHE_CAP)
                ? g_tos_cache_count++
                : (OC_TOS_CACHE_CAP - 1u);
            g_tos_cache[idx].fd = fd;
            g_tos_cache[idx].hits = 0u;
        }
        if (rc == 1) {
            uint32_t n = __atomic_add_fetch(&g_tos_vo_ok, 1u, __ATOMIC_RELAXED);
            if (n == 1u || (n & 63u) == 0u) signal_diag = 1;
        }
    } else if (rc == 2 && slot >= 0) {
        /* Revalidated already-tagged fd in cache; do NOT cache unseen rc==2 fds (avoids old-fd reuse). */
        g_tos_cache[slot].hits = 0u;
    }
    (void)pthread_mutex_unlock(&g_tos_lock);
    if (signal_diag) {
        maybe_signal_diag_locked_check();
    }
}

__attribute__((visibility("default")))
int SocketReadData(int fd, void *buf, size_t len, size_t *io_offset) {
    socket_read_data_fn fn = (socket_read_data_fn)resolve_next(
        (void **)&real_socket_read_data, "SocketReadData");
    size_t before = io_offset ? *io_offset : 0u;
    int rc = fn(fd, buf, len, io_offset);
    if (fd >= 0 && io_offset && *io_offset > before) {
        arm_tcp_quickack(fd);
    }
    return rc;
}

__attribute__((visibility("default")))
int SocketWriteData(int fd, void *io_array, int *io_count) {
    socket_write_data_fn fn = (socket_write_data_fn)resolve_next(
        (void **)&real_socket_write_data, "SocketWriteData");
    if (fd >= 0 && io_count && *io_count > 0) {
        maybe_tag_touch_ac_vo(fd);
    }
    int rc = fn(fd, io_array, io_count);
    /* Ignore normal non-blocking EAGAIN (11) / CoreUtils kWouldBlockErr (-6722); evict only failed fd. */
    if (rc != 0 && rc != 11 && rc != -6722 && fd >= 0) {
        evict_tos_cache_fd(fd);
    }
    return rc;
}

__attribute__((visibility("default")))
int SocketTransportRead(void *buf, size_t max_len, size_t *out_len, void *ctx) {
    socket_transport_read_fn fn = (socket_transport_read_fn)resolve_next(
        (void **)&real_socket_transport_read, "SocketTransportRead");
    int rc = fn(buf, max_len, out_len, ctx);
    if (rc == 0 && out_len && *out_len > 0u) {
        arm_tcp_quickack((int)(intptr_t)ctx);
    }
    return rc;
}

__attribute__((visibility("default")))
int NetSocket_ReadInternal(void *sock, size_t min_len, size_t max_len, void *buf,
                           size_t *out_len, int flags, int32_t timeout_secs) {
    netsocket_read_internal_fn fn = (netsocket_read_internal_fn)resolve_next(
        (void **)&real_netsocket_read_internal, "NetSocket_ReadInternal");
    netsocket_get_native_fn get_fd = (netsocket_get_native_fn)resolve_next(
        (void **)&real_netsocket_get_native, "NetSocket_GetNative");
    int rc = fn(sock, min_len, max_len, buf, out_len, flags, timeout_secs);
    if (sock != NULL &&
        ((out_len != NULL && *out_len > 0u) || (out_len == NULL && rc == 0 && min_len > 0u))) {
        arm_tcp_quickack(get_fd(sock));
    }
    return rc;
}

static void atomic_max_u32(uint32_t *slot, uint32_t val) {
    uint32_t cur = __atomic_load_n(slot, __ATOMIC_RELAXED);
    while (val > cur &&
           !__atomic_compare_exchange_n(slot, &cur, val, 1,
                                        __ATOMIC_RELAXED, __ATOMIC_RELAXED)) {
    }
}

__attribute__((visibility("default")))
int ScreenStreamProcessData(void *me, const void *data, size_t len,
                            uint64_t display_ticks, void *options,
                            void *completion, void *ctx) {
    screen_stream_process_data_fn fn = (screen_stream_process_data_fn)resolve_next(
        (void **)&real_screen_stream_process_data, "ScreenStreamProcessData");
    if (data == NULL || len == 0u) {
        return fn(me, data, len, display_ticks, options, completion, ctx);
    }
    uint64_t enter_us = touch_now_us();
    uint32_t enter_ms = (uint32_t)oc_rs_udiv64_u32(enter_us, 1000u, NULL);
    oc_rs_pll_observe_frame(&g_rs_pll, enter_us);
    uint32_t cur_state = (enter_ms << 1) | 1u;
    uint32_t prev_state = __atomic_exchange_n(&g_vf_last_state, cur_state, __ATOMIC_RELAXED);
    if ((prev_state & 1u) != 0u) {
        uint32_t gap = (cur_state - prev_state) >> 1;
        if (gap > 0u && gap < 250u) {
            atomic_max_u32(&g_vf_gap_max, gap);
            if (gap >= 150u) __atomic_add_fetch(&g_vf_150, 1u, __ATOMIC_RELAXED);
            else if (gap >= 70u) __atomic_add_fetch(&g_vf_70, 1u, __ATOMIC_RELAXED);
            else if (gap >= 40u) __atomic_add_fetch(&g_vf_40, 1u, __ATOMIC_RELAXED);
            else if (gap >= 25u) __atomic_add_fetch(&g_vf_25, 1u, __ATOMIC_RELAXED);
        }
    }
    int rc = fn(me, data, len, display_ticks, options, completion, ctx);
    uint32_t exit_ms = touch_now_ms();
    int32_t proc_diff = (int32_t)(exit_ms - enter_ms);
    if (proc_diff > 0) {
        atomic_max_u32(&g_vf_proc_max, (uint32_t)proc_diff);
    }
    uint32_t n = __atomic_add_fetch(&g_vf_count, 1u, __ATOMIC_RELAXED);
    if (n == 1u || (n & 255u) == 0u) {
        maybe_signal_diag_locked_check();
    }
    return rc;
}

static void on_touch_command_done(int status, void *resp, void *ctx) {
    (void)resp;
    uint32_t gen = (uint32_t)(uintptr_t)ctx;
    (void)pthread_mutex_lock(&g_lock);
    if (gen == g_generation) {
        uint32_t now = touch_now_ms();
        if (g_inflight > 0u) g_inflight--;
        int have_ts = 0;
        uint32_t send_ms = 0u;
        uint8_t unqueued = 0u;
        if (g_ts_head != g_ts_tail) {
            uint32_t slot = g_ts_head & OC_SEND_TS_MASK;
            send_ms = g_send_ts[slot];
            unqueued = g_send_unqueued[slot];
            g_ts_head++;
            have_ts = 1;
        }
        if (status == 0) {
            g_diag.done_cnt++;
            if (have_ts) {
                int32_t diff = (int32_t)(now - send_ms);
                uint32_t rtt = (diff > 0) ? (uint32_t)diff : 0u;
                g_diag.rtt_cnt++;
                g_diag.rtt_sum_ms += rtt;
                g_diag.rtt_last_ms = rtt;
                if (rtt > g_diag.rtt_max_ms) g_diag.rtt_max_ms = rtt;
                if (unqueued) {
                    g_diag.rtt1_cnt++;
                    g_diag.rtt1_sum_ms += rtt;
                    if (rtt > g_diag.rtt1_max_ms) g_diag.rtt1_max_ms = rtt;
                }
                if (rtt < 10u) g_diag.b_lt10++;
                else if (rtt < 25u) g_diag.b_10_25++;
                else if (rtt < 50u) g_diag.b_25_50++;
                else if (rtt < 100u) g_diag.b_50_100++;
                else if (rtt < 250u) g_diag.b_100_250++;
                else g_diag.b_gt250++;
            }
            int signal_flusher = 0;
            if (g_inflight == 0u && g_has_pending && g_touch_dev != NULL) {
                signal_flusher = 1;
            }
            if (g_inflight == 0u && g_rs_active && g_rs_enabled && g_rs_missed &&
                g_touch_dev != NULL) {
                (void)pthread_cond_signal(&g_rs_cond);
            }
            int32_t since_diag = (int32_t)(now - g_diag_last_ms);
            int periodic_due = (!g_diag_written ||
                                since_diag >= (int32_t)(OC_TOUCH_DIAG_PERIOD_MS));
            int gesture_end_due = (g_inflight == 0u && !g_has_pending &&
                                   g_prev_tip_mask == 0u &&
                                   (!g_diag_written || g_diag_last_in > 0u ||
                                    since_diag >= (int32_t)(OC_TOUCH_DIAG_UP_DEBOUNCE_MS)));
            if ((periodic_due || gesture_end_due) && !g_diag_dirty) {
                g_diag_dirty = 1u;
                signal_flusher = 1;
            }
            if (signal_flusher) {
                (void)pthread_cond_signal(&g_cond);
            }
        } else {
            /* Drop held move and last-sent cache on disconnect/error; transitions remain unaffected. */
            g_has_pending = 0;
            g_has_last_sent = 0u;
            g_last_sent_len = 0u;
            invalidate_tos_cache();
            g_diag.done_errs++;
            g_diag_dirty = 1u;
            if (g_inflight == 0u && g_rs_active && g_rs_enabled && g_rs_missed &&
                g_touch_dev != NULL) {
                (void)pthread_cond_signal(&g_rs_cond);
            }
            (void)pthread_cond_signal(&g_cond);
        }
    }
    (void)pthread_mutex_unlock(&g_lock);
}

__attribute__((visibility("default")))
int HIDDeviceSetProperty(void *dev, void *prop, void *qual, void *val) {
    oc_carplay_touch_init();
    hid_set_prop_fn fn = (hid_set_prop_fn)resolve_next(
        (void **)&real_hid_set_prop, "HIDDeviceSetProperty");
    int rc = fn(dev, prop, qual, val);
    if (rc == 0 && dev != NULL && prop != NULL && val != NULL &&
        CFGetTypeID(val) == CFDataGetTypeID()) {
        int is_mt = 0;
        uint16_t max_x = 800u, max_y = 480u;
        if (classify_touch_descriptor(CFDataGetBytePtr(val), CFDataGetLength(val),
                                      &is_mt, &max_x, &max_y)) {
            (void)pthread_mutex_lock(&g_post_lock);
            ensure_flusher_under_post_lock();
            (void)pthread_mutex_lock(&g_lock);
            __atomic_store_n(&g_touch_dev, dev, __ATOMIC_RELEASE);
            g_touch_is_mt = is_mt;
            g_touch_max_x = max_x;
            g_touch_max_y = max_y;
            g_prev_tip_mask = 0;
            g_has_pending = 0;
            g_has_last_sent = 0u;
            g_last_sent_len = 0u;
            g_in_move = 0u;
            g_rs_active = 0u;
            g_rs_missed = 0u;
            g_rs_idle_wait = 0u;
            g_rs_slots[0].active = 0u;
            g_rs_slots[1].active = 0u;
            invalidate_tos_cache();
            __atomic_store_n(&g_vf_last_state, 0u, __ATOMIC_RELAXED);
            oc_rs_pll_reset(&g_rs_pll);
            g_diag_dirty = 1u;
            (void)pthread_cond_signal(&g_cond);
            (void)pthread_mutex_unlock(&g_lock);
            (void)pthread_mutex_unlock(&g_post_lock);
        }
    }
    return rc;
}

__attribute__((visibility("default")))
int HIDDeregisterDevice(void *dev) {
    oc_carplay_touch_init();
    hid_deregister_fn fn = (hid_deregister_fn)resolve_next(
        (void **)&real_hid_deregister, "HIDDeregisterDevice");
    if (dev != NULL && dev == __atomic_load_n(&g_touch_dev, __ATOMIC_ACQUIRE)) {
        (void)pthread_mutex_lock(&g_post_lock);
        (void)pthread_mutex_lock(&g_lock);
        if (g_touch_dev == dev) {
            __atomic_store_n(&g_touch_dev, (void *)NULL, __ATOMIC_RELEASE);
            g_touch_is_mt = 0;
            g_touch_max_x = 800u;
            g_touch_max_y = 480u;
            g_prev_tip_mask = 0;
            g_has_pending = 0;
            g_has_last_sent = 0u;
            g_last_sent_len = 0u;
            g_generation++;
            g_inflight = 0;
            g_ts_head = 0u;
            g_ts_tail = 0u;
            g_in_move = 0u;
            g_rs_active = 0u;
            g_rs_missed = 0u;
            g_rs_idle_wait = 0u;
            g_rs_slots[0].active = 0u;
            g_rs_slots[1].active = 0u;
            invalidate_tos_cache();
            __atomic_store_n(&g_vf_last_state, 0u, __ATOMIC_RELAXED);
            oc_rs_pll_reset(&g_rs_pll);
            g_diag_dirty = 1u;
            (void)pthread_cond_signal(&g_cond);
        }
        (void)pthread_mutex_unlock(&g_lock);
        (void)pthread_mutex_unlock(&g_post_lock);
    }
    return fn(dev);
}

__attribute__((visibility("default")))
void AirPlayReceiverSessionSetDelegate(void *session, const void *delegate) {
    oc_carplay_touch_init();
    ap_set_delegate_fn fn = (ap_set_delegate_fn)resolve_next(
        (void **)&real_ap_set_delegate, "AirPlayReceiverSessionSetDelegate");
    (void)pthread_mutex_lock(&g_lock);
    g_generation++;
    g_inflight = 0;
    g_prev_tip_mask = 0;
    g_has_pending = 0;
    g_has_last_sent = 0u;
    g_last_sent_len = 0u;
    g_ts_head = 0u;
    g_ts_tail = 0u;
    g_in_move = 0u;
    g_rs_active = 0u;
    g_rs_missed = 0u;
    g_rs_idle_wait = 0u;
    g_rs_slots[0].active = 0u;
    g_rs_slots[1].active = 0u;
    invalidate_tos_cache();
    __atomic_store_n(&g_vf_last_state, 0u, __ATOMIC_RELAXED);
    oc_rs_pll_reset(&g_rs_pll);
    g_diag_dirty = 1u;
    (void)pthread_cond_signal(&g_cond);
    (void)pthread_mutex_unlock(&g_lock);
    fn(session, delegate);
}

__attribute__((visibility("default")))
int AirPlayReceiverSessionSendCommand(void *session, void *cmd,
                                      ap_cmd_completion_fn done, void *ctx) {
    oc_carplay_touch_init();
    ap_send_cmd_fn fn = (ap_send_cmd_fn)resolve_next(
        (void **)&real_ap_send_cmd, "AirPlayReceiverSessionSendCommand");
    if (done == NULL) {
        int attach = 0;
        int pushed_ts = 0;
        uint32_t gen = 0;
        oc_thread_t self = pthread_self();
        (void)pthread_mutex_lock(&g_lock);
        if (g_posting_active && pthread_equal(self, g_posting_tid)) {
            attach = 1;
            gen = g_generation;
            /*
             * Maintain strict FIFO-prefix invariant on g_send_ts: push only when every
             * currently in-flight command already has a timestamp and a slot is free.
             * Once >64 commands are in flight, pause pushing until g_inflight drains to 0.
             */
            if ((uint32_t)(g_ts_tail - g_ts_head) == g_inflight && g_inflight < OC_SEND_TS_CAP) {
                uint32_t slot = g_ts_tail & OC_SEND_TS_MASK;
                g_send_ts[slot] = touch_now_ms();
                g_send_unqueued[slot] = (g_inflight == 0u) ? 1u : 0u;
                g_ts_tail++;
                pushed_ts = 1;
            }
            if (g_posting_record_last && g_generation == g_posting_gen) {
                copy_bytes(g_last_sent_report, g_posting_report, g_posting_len);
                g_last_sent_len = g_posting_len;
                g_has_last_sent = 1u;
            }
            g_inflight++;
            if (g_inflight > g_diag.max_inflight) g_diag.max_inflight = g_inflight;
            g_diag.sent++;
        }
        (void)pthread_mutex_unlock(&g_lock);
        if (attach) {
            int rc = fn(session, cmd, on_touch_command_done, (void *)(uintptr_t)gen);
            if (rc != 0) {
                (void)pthread_mutex_lock(&g_lock);
                if (g_generation == gen) {
                    if (g_inflight > 0u) g_inflight--;
                    if (pushed_ts && g_ts_tail != g_ts_head) g_ts_tail--;
                    g_has_last_sent = 0u;
                    g_last_sent_len = 0u;
                    invalidate_tos_cache();
                    g_diag.send_errs++;
                    g_diag_dirty = 1u;
                    if (g_inflight == 0u && g_rs_active && g_rs_enabled && g_rs_missed &&
                        g_touch_dev != NULL) {
                        (void)pthread_cond_signal(&g_rs_cond);
                    }
                    (void)pthread_cond_signal(&g_cond);
                }
                (void)pthread_mutex_unlock(&g_lock);
            }
            return rc;
        }
    }
    return fn(session, cmd, done, ctx);
}

static void maybe_dirty_stall_diag_locked(uint32_t now) {
    if (g_inflight > 0u && !g_diag_dirty &&
        (!g_diag_written ||
         (int32_t)(now - g_diag_last_ms) >= (int32_t)(OC_TOUCH_DIAG_STALL_MS))) {
        g_diag_dirty = 1u;
        (void)pthread_cond_signal(&g_cond);
    }
}

__attribute__((visibility("default")))
int HIDDevicePostReport(void *dev, const void *report, size_t len) {
    oc_carplay_touch_init();
    hid_post_report_fn post_fn = (hid_post_report_fn)resolve_next(
        (void **)&real_hid_post_report, "HIDDevicePostReport");

    if (dev == NULL || report == NULL ||
        dev != __atomic_load_n(&g_touch_dev, __ATOMIC_ACQUIRE)) {
        return post_fn(dev, report, len);
    }

    uint32_t enter_ms = touch_now_ms();
    (void)pthread_mutex_lock(&g_post_lock);
    (void)pthread_mutex_lock(&g_lock);
    if (dev != g_touch_dev) {
        (void)pthread_mutex_unlock(&g_lock);
        (void)pthread_mutex_unlock(&g_post_lock);
        return post_fn(dev, report, len);
    }

    const uint8_t *in = (const uint8_t *)report;
    uint8_t buf[12];
    size_t out_len = 0;
    zero_bytes(buf, sizeof(buf));
    if (g_touch_is_mt && len == 5u) {
        /* Stock carplayd emits 5-byte single-touch on count==1 even in MT mode. */
        buf[0] = 0u;
        copy_bytes(buf + 1, in, 5u);
        buf[6] = 1u;
        out_len = 12u;
    } else if (g_touch_is_mt && len == 12u) {
        copy_bytes(buf, in, 12u);
        if (buf[0] == 0u && buf[6] == 0u) buf[6] = 1u;
        out_len = 12u;
    } else if (!g_touch_is_mt && len == 5u) {
        copy_bytes(buf, in, 5u);
        out_len = 5u;
    } else {
        (void)pthread_mutex_unlock(&g_lock);
        (void)pthread_mutex_unlock(&g_post_lock);
        return post_fn(dev, report, len);
    }

    g_diag.calls++;
    uint8_t tip_mask = (out_len == 12u)
        ? (uint8_t)((buf[1] & 1u) | ((buf[7] & 1u) << 1))
        : (uint8_t)(buf[0] & 1u);

    int is_pure_move = (tip_mask != 0u && tip_mask == g_prev_tip_mask);
    uint64_t now_us = touch_now_us();
    int rs_live = (g_rs_enabled && __atomic_load_n(&g_resampler_started, __ATOMIC_ACQUIRE));
    int rs_commit_trans = 0;
    uint32_t rs_trans_gen = 0u;
    uint16_t rs_trans_x[2] = {0u, 0u};
    uint16_t rs_trans_y[2] = {0u, 0u};

    if (rs_live) {
        if (is_pure_move) {
            int start_move = 0;
            int any_dirty = 0;
            uint16_t cand_x[2] = {0u, 0u};
            uint16_t cand_y[2] = {0u, 0u};
            for (int s = 0; s < 2; ++s) {
                if (tip_mask & (1u << s)) {
                    uint16_t rx = 0u, ry = 0u;
                    oc_read_slot_xy(buf, out_len, s, &rx, &ry);
                    if (oc_rs_finger_move(&g_rs_slots[s], rx, ry, now_us)) {
                        start_move = 1;
                    }
                    if (g_rs_slots[s].dirty) any_dirty = 1;
                    cand_x[s] = rx;
                    cand_y[s] = ry;
                }
            }
            copy_bytes(g_rs_template, buf, out_len);
            g_rs_len = (uint8_t)out_len;
            g_rs_tip_mask = tip_mask;
            if (start_move || any_dirty) {
                if (g_in_move) {
                    int32_t diff = (int32_t)(enter_ms - g_last_in_ms);
                    if (diff > 0) {
                        uint32_t gap = (uint32_t)diff;
                        if (gap > g_diag.in_gap_max_ms) g_diag.in_gap_max_ms = gap;
                        if (gap >= 50u) g_diag.in_gap_gt50++;
                    }
                }
                g_in_move = 1u;
            }
            uint32_t lock_ms = touch_now_ms();
            if (g_in_move) {
                g_last_in_ms = lock_ms;
            }

            if (start_move && g_inflight == 0u) {
                uint32_t snap_gen = g_generation;
                maybe_dirty_stall_diag_locked(lock_ms);
                (void)pthread_mutex_unlock(&g_lock);
                int rc_first = post_touch_report_serialized(post_fn, dev, buf, out_len, 1, 1);
                (void)pthread_mutex_lock(&g_lock);
                if (g_generation == snap_gen) {
                    if (rc_first == 0) {
                        for (int s = 0; s < 2; ++s) {
                            if ((tip_mask & (1u << s)) && g_rs_slots[s].active) {
                                g_rs_slots[s].emit_x = cand_x[s];
                                g_rs_slots[s].emit_y = cand_y[s];
                                g_rs_slots[s].has_emitted = 1u;
                                g_rs_slots[s].dirty = 0u;
                            }
                        }
                        g_rs_last_emit_us = now_us;
                        g_rs_next_tick_us = oc_rs_pll_next_tick_us(&g_rs_pll, now_us + 6000ULL,
                                                                   g_rs_phase_us);
                        g_rs_missed = 0u;
                        g_rs_idle_wait = 0u;
                        (void)pthread_cond_signal(&g_rs_cond);
                    } else {
                        for (int s = 0; s < 2; ++s) {
                            g_rs_slots[s].dirty = 0u;
                        }
                        g_rs_missed = 0u;
                        g_rs_idle_wait = 1u;
                    }
                }
                (void)pthread_mutex_unlock(&g_lock);
                (void)pthread_mutex_unlock(&g_post_lock);
                return rc_first;
            }
            if (start_move) {
                g_rs_missed = 1u;
                g_rs_idle_wait = 0u;
                (void)pthread_cond_signal(&g_rs_cond);
            } else if (any_dirty && g_rs_idle_wait) {
                g_rs_idle_wait = 0u;
                g_rs_next_tick_us = oc_rs_pll_next_tick_us(&g_rs_pll, now_us + 6000ULL,
                                                           g_rs_phase_us);
                (void)pthread_cond_signal(&g_rs_cond);
            }
            maybe_dirty_stall_diag_locked(lock_ms);
            (void)pthread_mutex_unlock(&g_lock);
            (void)pthread_mutex_unlock(&g_post_lock);
            return 0;
        }

        if (tip_mask != 0u) {
            if (g_prev_tip_mask == 3u && tip_mask == 1u && len == 5u) {
                /*
                 * 5B single-touch expansion on 2 -> 1 lift: match remaining finger
                 * to the closest prior slot so lifting Finger 0 never injects a
                 * bogus cross-finger velocity spike into slot 0.
                 */
                uint16_t rx = 0u, ry = 0u;
                oc_read_slot_xy(buf, out_len, 0, &rx, &ry);
                int32_t d0 = 0x7fffffff;
                int32_t d1 = 0x7fffffff;
                if (g_rs_slots[0].active) {
                    int32_t dx = (int32_t)rx - (int32_t)g_rs_slots[0].emit_x;
                    int32_t dy = (int32_t)ry - (int32_t)g_rs_slots[0].emit_y;
                    d0 = (dx < 0 ? -dx : dx) + (dy < 0 ? -dy : dy);
                }
                if (g_rs_slots[1].active) {
                    int32_t dx = (int32_t)rx - (int32_t)g_rs_slots[1].emit_x;
                    int32_t dy = (int32_t)ry - (int32_t)g_rs_slots[1].emit_y;
                    d1 = (dx < 0 ? -dx : dx) + (dy < 0 ? -dy : dy);
                }
                if (g_rs_slots[1].active && d1 < d0) {
                    copy_bytes((uint8_t *)&g_rs_slots[0], (const uint8_t *)&g_rs_slots[1],
                               sizeof(g_rs_slots[0]));
                    d0 = d1;
                }
                g_rs_slots[1].active = 0u;
                if (!g_rs_slots[0].active || d0 > 120) {
                    oc_rs_finger_down(&g_rs_slots[0], rx, ry, now_us);
                } else {
                    (void)oc_rs_finger_move(&g_rs_slots[0], rx, ry, now_us);
                    if (g_rs_slots[0].has_emitted && g_rs_slots[0].count >= 2u) {
                        uint32_t li = g_rs_slots[0].head;
                        uint32_t pi = oc_rs_hist_idx(&g_rs_slots[0], 1u);
                        int64_t rdx = (int64_t)((int32_t)g_rs_slots[0].x[li] -
                                                (int32_t)g_rs_slots[0].x[pi]);
                        int64_t rdy = (int64_t)((int32_t)g_rs_slots[0].y[li] -
                                                (int32_t)g_rs_slots[0].y[pi]);
                        int64_t cdx = (int64_t)((int32_t)rx - (int32_t)g_rs_slots[0].emit_x);
                        int64_t cdy = (int64_t)((int32_t)ry - (int32_t)g_rs_slots[0].emit_y);
                        if (cdx * rdx + cdy * rdy < 0) {
                            rx = g_rs_slots[0].emit_x;
                            ry = g_rs_slots[0].emit_y;
                            oc_write_slot_xy(buf, out_len, 0, rx, ry);
                        }
                    }
                }
                rs_trans_x[0] = rx;
                rs_trans_y[0] = ry;
            } else {
                for (int s = 0; s < 2; ++s) {
                    if (tip_mask & (1u << s)) {
                        uint16_t rx = 0u, ry = 0u;
                        oc_read_slot_xy(buf, out_len, s, &rx, &ry);
                        if (!(g_prev_tip_mask & (1u << s))) {
                            oc_rs_finger_down(&g_rs_slots[s], rx, ry, now_us);
                        } else {
                            (void)oc_rs_finger_move(&g_rs_slots[s], rx, ry, now_us);
                            if (g_rs_slots[s].has_emitted && g_rs_slots[s].count >= 2u) {
                                uint32_t li = g_rs_slots[s].head;
                                uint32_t pi = oc_rs_hist_idx(&g_rs_slots[s], 1u);
                                int64_t rdx = (int64_t)((int32_t)g_rs_slots[s].x[li] -
                                                        (int32_t)g_rs_slots[s].x[pi]);
                                int64_t rdy = (int64_t)((int32_t)g_rs_slots[s].y[li] -
                                                        (int32_t)g_rs_slots[s].y[pi]);
                                int64_t cdx = (int64_t)((int32_t)rx -
                                                        (int32_t)g_rs_slots[s].emit_x);
                                int64_t cdy = (int64_t)((int32_t)ry -
                                                        (int32_t)g_rs_slots[s].emit_y);
                                if (cdx * rdx + cdy * rdy < 0) {
                                    rx = g_rs_slots[s].emit_x;
                                    ry = g_rs_slots[s].emit_y;
                                    oc_write_slot_xy(buf, out_len, s, rx, ry);
                                }
                            }
                        }
                        rs_trans_x[s] = rx;
                        rs_trans_y[s] = ry;
                    } else {
                        if (out_len == 12u && (g_prev_tip_mask & (1u << s)) &&
                            g_rs_slots[s].active) {
                            uint16_t ux = 0u, uy = 0u, out_x = 0u, out_y = 0u;
                            oc_read_slot_xy(buf, out_len, s, &ux, &uy);
                            oc_rs_finger_up(&g_rs_slots[s], ux, uy, now_us,
                                            g_rs_latency_us, g_rs_max_pred_us,
                                            g_touch_max_x, g_touch_max_y, &out_x, &out_y);
                            if (out_x != ux || out_y != uy) {
                                oc_write_slot_xy(buf, out_len, s, out_x, out_y);
                                g_rs_up_clamped++;
                            }
                        }
                        g_rs_slots[s].active = 0u;
                    }
                }
            }
            int trans_need_tick = 0;
            for (int s = 0; s < 2; ++s) {
                if ((tip_mask & (1u << s)) && g_rs_slots[s].active &&
                    (oc_rs_finger_is_streaming(&g_rs_slots[s], now_us) || g_rs_slots[s].dirty)) {
                    trans_need_tick = 1;
                }
            }
            copy_bytes(g_rs_template, buf, out_len);
            g_rs_len = (uint8_t)out_len;
            g_rs_tip_mask = tip_mask;
            g_rs_missed = 0u;
            g_rs_idle_wait = trans_need_tick ? 0u : 1u;
            g_rs_next_tick_us = oc_rs_pll_next_tick_us(&g_rs_pll, now_us + 6000ULL,
                                                       g_rs_phase_us);
            g_rs_active = 1u;
            rs_commit_trans = 1;
            rs_trans_gen = g_generation;
            if (!g_rs_idle_wait) {
                (void)pthread_cond_signal(&g_rs_cond);
            }
        } else {
            for (int s = 0; s < 2; ++s) {
                if ((g_prev_tip_mask & (1u << s)) && g_rs_slots[s].active) {
                    uint16_t ux = 0u, uy = 0u, out_x = 0u, out_y = 0u;
                    oc_read_slot_xy(buf, out_len, s, &ux, &uy);
                    oc_rs_finger_up(&g_rs_slots[s], ux, uy, now_us,
                                    g_rs_latency_us, g_rs_max_pred_us,
                                    g_touch_max_x, g_touch_max_y, &out_x, &out_y);
                    if (out_x != ux || out_y != uy) {
                        oc_write_slot_xy(buf, out_len, s, out_x, out_y);
                        g_rs_up_clamped++;
                    }
                }
                g_rs_slots[s].active = 0u;
            }
            g_rs_active = 0u;
            g_rs_missed = 0u;
            g_rs_idle_wait = 0u;
        }
    }

    /*
     * Idle stationary pure MOVE bit-identical to the last sent report:
     * suppress redundant HTTP/1.1 traffic without arming g_in_move or
     * polluting MOVE -> MOVE gap telemetry, while refreshing g_last_in_ms
     * if already mid-drag so resumed movement sees only the real gap.
     */
    if (is_pure_move && g_inflight == 0u && !g_has_pending &&
        g_has_last_sent && g_last_sent_len == out_len &&
        bytes_equal(buf, g_last_sent_report, out_len)) {
        g_diag.dedup++;
        if (g_in_move) {
            g_last_in_ms = touch_now_ms();
        }
        (void)pthread_mutex_unlock(&g_lock);
        (void)pthread_mutex_unlock(&g_post_lock);
        return 0;
    }

    if (is_pure_move) {
        if (g_in_move) {
            int32_t diff = (int32_t)(enter_ms - g_last_in_ms);
            if (diff > 0) {
                uint32_t gap = (uint32_t)diff;
                if (gap > g_diag.in_gap_max_ms) g_diag.in_gap_max_ms = gap;
                if (gap >= 50u) g_diag.in_gap_gt50++;
            }
        }
        g_in_move = 1u;
    } else {
        g_in_move = 0u;
    }

    /* Pure MOVE while an earlier touch report is in flight -> coalesce to latest. */
    if (is_pure_move && g_inflight > 0u) {
        copy_bytes(g_pending_report, buf, out_len);
        g_pending_len = (uint8_t)out_len;
        g_has_pending = 1u;
        g_diag.coalesced++;
        uint32_t done_ms = touch_now_ms();
        g_last_in_ms = done_ms;
        maybe_dirty_stall_diag_locked(done_ms);
        (void)pthread_mutex_unlock(&g_lock);
        (void)pthread_mutex_unlock(&g_post_lock);
        return 0;
    }

    /*
     * Transition (DOWN / UP / finger-count change): flush any pending MOVE
     * strictly ahead of the transition.
     * Idle pure MOVE (g_inflight == 0): buf strictly supersedes any unconsumed
     * pending MOVE (e.g. if we acquired g_post_lock ahead of flusher_main), so
     * discard g_has_pending and send only buf.
     */
    int do_flush = 0;
    uint8_t flush_buf[12];
    size_t flush_len = 0;
    if (g_has_pending) {
        if (!is_pure_move) {
            flush_len = g_pending_len;
            copy_bytes(flush_buf, g_pending_report, flush_len);
            do_flush = 1;
            g_diag.flushes++;
        }
        g_has_pending = 0u;
    }
    if (g_prev_tip_mask == 0u && tip_mask != 0u) g_diag.downs++;
    else if (g_prev_tip_mask != 0u && tip_mask == 0u) g_diag.ups++;
    g_prev_tip_mask = tip_mask;
    maybe_dirty_stall_diag_locked(touch_now_ms());
    (void)pthread_mutex_unlock(&g_lock);

    if (do_flush) {
        (void)post_touch_report_serialized(post_fn, dev, flush_buf, flush_len, 0, 1);
    }
    int rc = post_touch_report_serialized(post_fn, dev, buf, out_len, is_pure_move,
                                          tip_mask != 0u);
    if (rs_commit_trans) {
        (void)pthread_mutex_lock(&g_lock);
        if (rc == 0 && g_generation == rs_trans_gen) {
            for (int s = 0; s < 2; ++s) {
                if ((tip_mask & (1u << s)) && g_rs_slots[s].active) {
                    g_rs_slots[s].emit_x = rs_trans_x[s];
                    g_rs_slots[s].emit_y = rs_trans_y[s];
                    g_rs_slots[s].has_emitted = 1u;
                    g_rs_slots[s].dirty = 0u;
                }
            }
            g_rs_last_emit_us = now_us;
        }
        (void)pthread_mutex_unlock(&g_lock);
    }
    (void)pthread_mutex_unlock(&g_post_lock);
    return rc;
}

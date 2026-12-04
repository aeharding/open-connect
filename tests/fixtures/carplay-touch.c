/* SPDX-License-Identifier: AGPL-3.0-or-later */
/* Host multi-threaded behavioral fixture for cmu/features/carplay/touch.c. */
#include <assert.h>
#include <dlfcn.h>
#include <errno.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include "../../cmu/features/common/touch-resample.h"

typedef int (*hid_set_prop_fn)(void *, void *, void *, void *);
typedef int (*hid_deregister_fn)(void *);
typedef int (*hid_post_report_fn)(void *, const void *, size_t);
typedef void (*ap_cmd_completion_fn)(int, void *, void *);
typedef int (*ap_send_cmd_fn)(void *, void *, ap_cmd_completion_fn, void *);
typedef void (*ap_set_delegate_fn)(void *, const void *);
typedef int (*socket_read_data_fn)(int, void *, size_t, size_t *);
typedef int (*socket_write_data_fn)(int, void *, int *);
typedef int (*socket_transport_read_fn)(void *, size_t, size_t *, void *);
typedef int (*netsocket_read_internal_fn)(void *, size_t, size_t, void *, size_t *, int, int32_t);
typedef int (*screen_stream_process_data_fn)(void *, const void *, size_t, uint64_t, void *, void *, void *);
typedef size_t (*format_max_fn)(char buf[768]);
typedef void (*set_resample_fn)(int, int32_t, uint32_t, int32_t);

/* Exported mock CoreFoundation Data helpers resolved by carplay-touch.so */
struct MockCFData {
    unsigned long type_id;
    const uint8_t *bytes;
    long len;
};

#define MOCK_CFDATA_TYPE 42ul

unsigned long CFGetTypeID(const void *cf) {
    return ((const struct MockCFData *)cf)->type_id;
}
unsigned long CFDataGetTypeID(void) {
    return MOCK_CFDATA_TYPE;
}
const uint8_t *CFDataGetBytePtr(const void *data) {
    return ((const struct MockCFData *)data)->bytes;
}
long CFDataGetLength(const void *data) {
    return ((const struct MockCFData *)data)->len;
}

/* Mock AirPlay / CoreUtils state — all mutable fields guarded by g_m */
static pthread_mutex_t g_m = PTHREAD_MUTEX_INITIALIZER;
static void *g_session_ptr = (void *)0x1000;
static hid_post_report_fn g_sym_post;
static ap_send_cmd_fn g_sym_send_cmd;
static hid_set_prop_fn g_sym_set_prop;
static hid_deregister_fn g_sym_dereg;
static ap_set_delegate_fn g_sym_set_del;
static socket_read_data_fn g_sym_socket_read_data;
static socket_write_data_fn g_sym_socket_write_data;
static socket_transport_read_fn g_sym_socket_transport_read;
static netsocket_read_internal_fn g_sym_netsocket_read_internal;
static screen_stream_process_data_fn g_sym_screen_process;
static format_max_fn g_sym_format_max;
static set_resample_fn g_sym_set_resample;

static int g_quickack_rc;
static int g_quickack_calls;
static int g_quickack_one_calls;
static int g_quickack_zero_calls;
static int g_quickack_last_fd = -999;
static int g_quickack_last_val = -999;
static int g_tos_rc_by_fd[64];
static int g_tos_calls;
static int g_tos_last_fd = -999;
static int g_swd_rc;
static int g_swd_calls;
static int g_srd_rc;
static size_t g_srd_delta;
static int g_str_rc;
static size_t g_str_out;
static int g_nsr_rc;
static size_t g_nsr_out;
static int g_ns_native_fd = -1;
static int g_fake_clock_enabled;
static uint32_t g_fake_clock_ms;
static int g_screen_rc;
static uint32_t g_screen_advance_ms;
static int g_screen_calls;
static void *g_screen_last_me;
static const void *g_screen_last_data;
static size_t g_screen_last_len;
static uint64_t g_screen_last_ticks;
static void *g_screen_last_opts;
static void *g_screen_last_comp;
static void *g_screen_last_ctx;

uint32_t oc_test_now_ms(void) {
    if (__atomic_load_n(&g_fake_clock_enabled, __ATOMIC_ACQUIRE) != 0) {
        return __atomic_load_n(&g_fake_clock_ms, __ATOMIC_ACQUIRE);
    }
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) return 0u;
    return (uint32_t)((uint64_t)ts.tv_sec * 1000u + (uint64_t)ts.tv_nsec / 1000000u);
}

uint64_t oc_test_now_us(void) {
    if (__atomic_load_n(&g_fake_clock_enabled, __ATOMIC_ACQUIRE) != 0) {
        return (uint64_t)__atomic_load_n(&g_fake_clock_ms, __ATOMIC_ACQUIRE) * 1000ULL;
    }
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) return 0u;
    return (uint64_t)ts.tv_sec * 1000000ULL + (uint64_t)ts.tv_nsec / 1000ULL;
}

void oc_test_sleep_until_us(uint64_t target_us) {
    uint64_t now = oc_test_now_us();
    if (target_us > now) {
        uint64_t dt = target_us - now;
        if (dt > 25000ULL) dt = 25000ULL;
        usleep((useconds_t)dt);
    }
}

int oc_test_tag_touch_tos(int fd) {
    pthread_mutex_lock(&g_m);
    g_tos_calls++;
    g_tos_last_fd = fd;
    int rc = (fd >= 0 && fd < 64) ? g_tos_rc_by_fd[fd] : -1;
    pthread_mutex_unlock(&g_m);
    return rc;
}

static int mock_socket_write_data(int fd, void *io_array, int *io_count) {
    (void)fd; (void)io_array; (void)io_count;
    pthread_mutex_lock(&g_m);
    int rc = g_swd_rc;
    g_swd_calls++;
    pthread_mutex_unlock(&g_m);
    return rc;
}

int oc_test_set_quickack(int fd, int val) {
    pthread_mutex_lock(&g_m);
    int rc = g_quickack_rc;
    g_quickack_calls++;
    if (val == 1) g_quickack_one_calls++;
    else if (val == 0) g_quickack_zero_calls++;
    g_quickack_last_fd = fd;
    g_quickack_last_val = val;
    pthread_mutex_unlock(&g_m);
    return rc;
}

static int mock_socket_read_data(int fd, void *buf, size_t len, size_t *io_offset) {
    (void)fd; (void)buf; (void)len;
    pthread_mutex_lock(&g_m);
    int rc = g_srd_rc;
    size_t delta = g_srd_delta;
    pthread_mutex_unlock(&g_m);
    if (io_offset != NULL) *io_offset += delta;
    return rc;
}

static int mock_socket_transport_read(void *buf, size_t max_len, size_t *out_len, void *ctx) {
    (void)buf; (void)max_len; (void)ctx;
    pthread_mutex_lock(&g_m);
    int rc = g_str_rc;
    size_t out = g_str_out;
    pthread_mutex_unlock(&g_m);
    if (rc == 0 && out_len != NULL) *out_len = out;
    return rc;
}

static int mock_netsocket_read_internal(void *sock, size_t min_len, size_t max_len, void *buf,
                                        size_t *out_len, int flags, int32_t timeout_secs) {
    (void)sock; (void)min_len; (void)max_len; (void)buf; (void)flags; (void)timeout_secs;
    pthread_mutex_lock(&g_m);
    int rc = g_nsr_rc;
    size_t out = g_nsr_out;
    pthread_mutex_unlock(&g_m);
    if (out_len != NULL) *out_len = out;
    return rc;
}

static int mock_netsocket_get_native(void *sock) {
    (void)sock;
    pthread_mutex_lock(&g_m);
    int fd = g_ns_native_fd;
    pthread_mutex_unlock(&g_m);
    return fd;
}

static int mock_screen_stream_process_data(void *me, const void *data, size_t len,
                                           uint64_t display_ticks, void *options,
                                           void *completion, void *ctx) {
    pthread_mutex_lock(&g_m);
    int rc = g_screen_rc;
    uint32_t adv_ms = g_screen_advance_ms;
    g_screen_advance_ms = 0u;
    g_screen_calls++;
    g_screen_last_me = me;
    g_screen_last_data = data;
    g_screen_last_len = len;
    g_screen_last_ticks = display_ticks;
    g_screen_last_opts = options;
    g_screen_last_comp = completion;
    g_screen_last_ctx = ctx;
    pthread_mutex_unlock(&g_m);
    if (adv_ms > 0u) {
        (void)__atomic_add_fetch(&g_fake_clock_ms, adv_ms, __ATOMIC_ACQ_REL);
    }
    return rc;
}

static int g_set_prop_calls;
static int g_dereg_calls;
static int g_set_del_calls;
static int g_send_cmd_rc;
static int g_auto_complete; /* 1 = complete synchronously; 0 = hold completion */
static int g_auto_comp_status;

struct PostedReport {
    void *dev;
    size_t len;
    uint8_t data[12];
};
static struct PostedReport g_posted[128];
static int g_nposted;

struct PendingComp {
    ap_cmd_completion_fn fn;
    void *ctx;
};
static struct PendingComp g_comps[128];
static int g_ncomps;
static int g_non_touch_done_preserved;

static pthread_cond_t g_post_cond = PTHREAD_COND_INITIALIZER;
static int g_post_delay_ms;
static int g_post_entered;

static void reset_counts(void) {
    pthread_mutex_lock(&g_m);
    g_nposted = 0;
    g_ncomps = 0;
    pthread_mutex_unlock(&g_m);
}

static int get_nposted(void) {
    pthread_mutex_lock(&g_m);
    int v = g_nposted;
    pthread_mutex_unlock(&g_m);
    return v;
}

static int get_ncomps(void) {
    pthread_mutex_lock(&g_m);
    int v = g_ncomps;
    pthread_mutex_unlock(&g_m);
    return v;
}

static void set_send_mode(int rc, int auto_comp) {
    pthread_mutex_lock(&g_m);
    g_send_cmd_rc = rc;
    g_auto_complete = auto_comp;
    g_auto_comp_status = 0;
    pthread_mutex_unlock(&g_m);
}

static void set_send_mode_status(int rc, int auto_comp, int auto_status) {
    pthread_mutex_lock(&g_m);
    g_send_cmd_rc = rc;
    g_auto_complete = auto_comp;
    g_auto_comp_status = auto_status;
    pthread_mutex_unlock(&g_m);
}

static int mock_hid_set_prop(void *dev, void *prop, void *qual, void *val) {
    (void)dev; (void)prop; (void)qual; (void)val;
    pthread_mutex_lock(&g_m);
    g_set_prop_calls++;
    pthread_mutex_unlock(&g_m);
    return 0;
}

static int mock_hid_deregister(void *dev) {
    (void)dev;
    pthread_mutex_lock(&g_m);
    g_dereg_calls++;
    pthread_mutex_unlock(&g_m);
    return 0;
}

static void mock_ap_set_delegate(void *session, const void *del) {
    (void)session; (void)del;
    pthread_mutex_lock(&g_m);
    g_set_del_calls++;
    pthread_mutex_unlock(&g_m);
}

static int mock_ap_send_cmd(void *session, void *cmd, ap_cmd_completion_fn done, void *ctx) {
    (void)session; (void)cmd;
    pthread_mutex_lock(&g_m);
    int rc = g_send_cmd_rc;
    int auto_comp = g_auto_complete;
    int auto_status = g_auto_comp_status;
    if (rc == 0 && done != NULL && !auto_comp) {
        assert(g_ncomps < 128);
        g_comps[g_ncomps].fn = done;
        g_comps[g_ncomps].ctx = ctx;
        g_ncomps++;
    }
    pthread_mutex_unlock(&g_m);
    if (rc != 0) return rc;
    if (done != NULL && auto_comp) {
        done(auto_status, NULL, ctx);
    }
    return 0;
}

/* Mirrors real libCoreUtils.so::HIDDevicePostReport -> AirPlayReceiverSessionSendCommand.
 * Record g_posted AFTER g_sym_send_cmd returns so g_ncomps is always visible once g_nposted advances. */
static int mock_hid_post_report(void *dev, const void *report, size_t len) {
    int delay_ms = 0;
    pthread_mutex_lock(&g_m);
    if (g_post_delay_ms > 0) {
        delay_ms = g_post_delay_ms;
        g_post_delay_ms = 0;
        g_post_entered = 1;
        pthread_cond_broadcast(&g_post_cond);
    }
    pthread_mutex_unlock(&g_m);
    if (delay_ms > 0) {
        usleep((useconds_t)delay_ms * 1000u);
    }
    int rc = g_sym_send_cmd(g_session_ptr, (void *)0x2000, NULL, NULL);
    pthread_mutex_lock(&g_m);
    assert(g_nposted < 128);
    g_posted[g_nposted].dev = dev;
    g_posted[g_nposted].len = len;
    memset(g_posted[g_nposted].data, 0, 12);
    memcpy(g_posted[g_nposted].data, report, len <= 12 ? len : 12);
    g_nposted++;
    pthread_mutex_unlock(&g_m);
    return rc;
}

void *cp_lookup(void *handle, const char *name) {
    (void)handle;
    if (strcmp(name, "HIDDeviceSetProperty") == 0) return (void *)mock_hid_set_prop;
    if (strcmp(name, "HIDDeregisterDevice") == 0) return (void *)mock_hid_deregister;
    if (strcmp(name, "HIDDevicePostReport") == 0) return (void *)mock_hid_post_report;
    if (strcmp(name, "AirPlayReceiverSessionSendCommand") == 0) return (void *)mock_ap_send_cmd;
    if (strcmp(name, "AirPlayReceiverSessionSetDelegate") == 0) return (void *)mock_ap_set_delegate;
    if (strcmp(name, "SocketReadData") == 0) return (void *)mock_socket_read_data;
    if (strcmp(name, "SocketWriteData") == 0) return (void *)mock_socket_write_data;
    if (strcmp(name, "SocketTransportRead") == 0) return (void *)mock_socket_transport_read;
    if (strcmp(name, "NetSocket_ReadInternal") == 0) return (void *)mock_netsocket_read_internal;
    if (strcmp(name, "NetSocket_GetNative") == 0) return (void *)mock_netsocket_get_native;
    if (strcmp(name, "ScreenStreamProcessData") == 0) return (void *)mock_screen_stream_process_data;
    return NULL;
}

static void complete_one(int idx, int status) {
    ap_cmd_completion_fn fn;
    void *ctx;
    pthread_mutex_lock(&g_m);
    assert(idx < g_ncomps);
    fn = g_comps[idx].fn;
    ctx = g_comps[idx].ctx;
    pthread_mutex_unlock(&g_m);
    fn(status, NULL, ctx);
}

struct CompThreadArg {
    int idx;
    int status;
};

static void *complete_thread(void *arg) {
    struct CompThreadArg *a = (struct CompThreadArg *)arg;
    complete_one(a->idx, a->status);
    return NULL;
}

static void dummy_non_touch_done(int status, void *resp, void *ctx) {
    (void)status; (void)resp;
    if (ctx == (void *)0xCAFE) {
        pthread_mutex_lock(&g_m);
        g_non_touch_done_preserved = 1;
        pthread_mutex_unlock(&g_m);
    }
}

static void wait_posted_and_comps(int want_posted, int want_comps, int timeout_ms) {
    for (int i = 0; i < timeout_ms; ++i) {
        pthread_mutex_lock(&g_m);
        int np = g_nposted, nc = g_ncomps;
        pthread_mutex_unlock(&g_m);
        if (np >= want_posted && nc >= want_comps) return;
        usleep(1000);
    }
    pthread_mutex_lock(&g_m);
    int np = g_nposted, nc = g_ncomps;
    pthread_mutex_unlock(&g_m);
    assert(np >= want_posted && nc >= want_comps);
}

static int read_diag_text(const char *diag_path, const char *diag_tmp, char *buf, size_t cap) {
    if (access(diag_tmp, F_OK) == 0) return 0;
    FILE *fp = fopen(diag_path, "r");
    if (!fp) return 0;
    size_t n = fread(buf, 1, cap - 1, fp);
    buf[n] = '\0';
    fclose(fp);
    return n > 0;
}

static int parse_diag_u32(const char *buf, const char *key, uint32_t *out) {
    size_t klen = strlen(key);
    const char *p = buf;
    while (*p) {
        while (*p == ' ' || *p == '\n') p++;
        if (!*p) break;
        if (strncmp(p, key, klen) == 0 && p[klen] == '=') {
            char *end = NULL;
            unsigned long v = strtoul(p + klen + 1, &end, 10);
            if (end != p + klen + 1 && (*end == ' ' || *end == '\n' || *end == '\0')) {
                *out = (uint32_t)v;
                return 1;
            }
        }
        while (*p && *p != ' ' && *p != '\n') p++;
    }
    return 0;
}

static uint32_t must_diag_u32(const char *buf, const char *key) {
    uint32_t v = 0;
    assert(parse_diag_u32(buf, key, &v));
    return v;
}

static void wait_diag_kv(const char *diag_path, const char *diag_tmp,
                         const char *key, uint32_t want, int timeout_ms,
                         char *buf, size_t cap) {
    buf[0] = '\0';
    for (int i = 0; i < timeout_ms / 5; ++i) {
        if (read_diag_text(diag_path, diag_tmp, buf, cap)) {
            uint32_t v = 0;
            if (parse_diag_u32(buf, key, &v) && v == want) return;
        }
        usleep(5000);
    }
    fprintf(stderr, "wait_diag_kv timeout waiting for %s=%u, got: %s\n", key, want, buf);
    assert(0 && "timed out waiting for diag kv");
}

static void register_st_device(void *dev) {
    static const uint8_t st_desc[24] = {
        0x05,0x0d, 0x09,0x04, 0xa1,0x01,
        0x05,0x0d, 0x09,0x22, 0xa1,0x02,
        0x09,0x33, 0x15,0x00, 0x25,0x01,
        0x75,0x08, 0x95,0x01, 0x81,0x02
    };
    struct MockCFData cf_st = { MOCK_CFDATA_TYPE, st_desc, sizeof(st_desc) };
    assert(g_sym_set_prop(dev, (void *)0xB001, NULL, &cf_st) == 0);
}

static void register_mt_device(void *dev) {
    static const uint8_t mt_desc[24] = {
        0x05,0x0d,0x09,0x04,0xa1,0x01,0x05,0x0d,0x09,0x22,0xa1,0x02,
        0x05,0x0d,0x09,0x38,0x75,0x08,0x95,0x01,0x81,0x02,0x09,0x33
    };
    struct MockCFData cf_mt = { MOCK_CFDATA_TYPE, mt_desc, sizeof(mt_desc) };
    assert(g_sym_set_prop(dev, (void *)0xB001, NULL, &cf_mt) == 0);
}

static void assert_diag_max_len_fits(void) {
    char max_buf[768];
    memset(max_buf, 0x5A, sizeof(max_buf));
    size_t max_len = g_sym_format_max(max_buf);
    assert(max_len > 0u && max_len <= 767u);
    assert(max_buf[max_len - 1u] == '\n');
    assert(max_buf[max_len] == '\0');
    assert(strlen(max_buf) == max_len);
    assert(strstr(max_buf, "mt=1 ") != NULL);
    assert(strstr(max_buf, " dedup=4294967295 ") != NULL);
    assert(strstr(max_buf, " rtt1_cnt=4294967295 rtt1_sum=4294967295 rtt1_max=4294967295 ") != NULL);
    assert(strstr(max_buf,
                  " qa=4294967295 vo=4294967295 vf=4294967295 vf25=4294967295 vf40=4294967295 "
                  "vf70=4294967295 vf150=4294967295 vfgap=4294967295 vpmax=4294967295 "
                  "ts_ms=4294967295 rs_on=1 rs_emit=4294967295 rs_skif=4294967295 "
                  "rs_skdd=4294967295 rs_upcl=4294967295 pll=1\n") != NULL);
}

static void run_rtt1_separation(const char *diag_path, const char *diag_tmp) {
    void *st_dev = (void *)0xA105;
    uint8_t down[5] = { 1, 10, 0, 20, 0 };
    uint8_t m1[5] = { 1, 20, 0, 20, 0 };
    uint8_t up[5] = { 0, 30, 0, 20, 0 };
    char buf[768];

    assert_diag_max_len_fits();
    set_send_mode(0, 0);
    register_st_device(st_dev);
    wait_diag_kv(diag_path, diag_tmp, "calls", 0u, 1000, buf, sizeof(buf));

    /* Phase 1: Unqueued DOWN (~25ms) + queued transition flush (MOVE1 + UP, ~110ms).
     * Queued completions must increment rtt_cnt/rtt_max/rtt_sum but NOT rtt1_cnt/rtt1_max/rtt1_sum. */
    usleep(260000);
    reset_counts();
    assert(g_sym_post(st_dev, down, 5) == 0); /* in_at_send == 0 -> unqueued (comp[0]) */
    assert(g_sym_post(st_dev, m1, 5) == 0);   /* coalesced while DOWN is in flight */
    usleep(25000);
    assert(g_sym_post(st_dev, up, 5) == 0);   /* flushes m1 (in==1) then sends up (in==2) */
    assert(get_nposted() == 3 && get_ncomps() == 3);
    complete_one(0, 0);                       /* unqueued DOWN completes (~25ms) */
    usleep(110000);
    complete_one(1, 0);                       /* queued flushed MOVE1 completes (~110ms) */
    complete_one(2, 0);                       /* queued UP completes (~110ms) */
    wait_diag_kv(diag_path, diag_tmp, "up", 1u, 1000, buf, sizeof(buf));
    uint32_t rtt_cnt1 = must_diag_u32(buf, "rtt_cnt");
    uint32_t rtt_sum1 = must_diag_u32(buf, "rtt_sum");
    uint32_t rtt_max1 = must_diag_u32(buf, "rtt_max");
    uint32_t rtt1_cnt1 = must_diag_u32(buf, "rtt1_cnt");
    uint32_t rtt1_sum1 = must_diag_u32(buf, "rtt1_sum");
    uint32_t rtt1_max1 = must_diag_u32(buf, "rtt1_max");
    assert(must_diag_u32(buf, "done") == 3u);
    assert(rtt_cnt1 == 3u);
    assert(rtt1_cnt1 == 1u);
    assert(rtt_max1 >= 100u);
    assert(rtt1_max1 >= 18u && rtt1_max1 < 90u);
    assert(rtt1_sum1 == rtt1_max1);
    assert(rtt_sum1 > rtt1_sum1);

    /* Phase 2: Unqueued flusher-driven MOVE (~60ms) + unqueued UP update rtt1_cnt and rtt1_max. */
    usleep(260000);
    reset_counts();
    assert(g_sym_post(st_dev, down, 5) == 0); /* unqueued (comp[0]) */
    assert(g_sym_post(st_dev, m1, 5) == 0);   /* coalesced */
    complete_one(0, 0);                       /* fast unqueued DOWN -> wakes flusher_main */
    wait_posted_and_comps(2, 2, 500);         /* flusher sends m1 with in_at_send == 0 (comp[1]) */
    usleep(60000);
    complete_one(1, 0);                       /* unqueued flushed MOVE1 (~60ms) */
    assert(g_sym_post(st_dev, up, 5) == 0);   /* unqueued UP (comp[2]) */
    complete_one(2, 0);
    wait_diag_kv(diag_path, diag_tmp, "up", 2u, 1000, buf, sizeof(buf));
    uint32_t rtt_cnt2 = must_diag_u32(buf, "rtt_cnt");
    uint32_t rtt_sum2 = must_diag_u32(buf, "rtt_sum");
    uint32_t rtt_max2 = must_diag_u32(buf, "rtt_max");
    uint32_t rtt1_cnt2 = must_diag_u32(buf, "rtt1_cnt");
    uint32_t rtt1_sum2 = must_diag_u32(buf, "rtt1_sum");
    uint32_t rtt1_max2 = must_diag_u32(buf, "rtt1_max");
    assert(must_diag_u32(buf, "done") == 6u);
    assert(rtt_cnt2 == 6u);
    assert(rtt1_cnt2 == 4u);
    assert(rtt1_max2 >= 50u && rtt1_max2 < rtt_max2);
    assert(rtt1_sum2 > rtt1_sum1);
    assert(rtt_sum2 > rtt1_sum2);

    /* Phase 3: Immediate send error and non-OK async completion on unqueued sends must NOT
     * increment rtt1_cnt/rtt1_sum/rtt1_max, and subsequent unqueued sends resume cleanly. */
    usleep(260000);
    reset_counts();
    set_send_mode(-6700, 0);
    assert(g_sym_post(st_dev, down, 5) == -6700);
    set_send_mode(0, 0);
    assert(g_sym_post(st_dev, up, 5) == 0);   /* unqueued (comp[0]) */
    usleep(120000);
    complete_one(0, -6722);                   /* non-OK completion must not touch rtt1 */
    wait_diag_kv(diag_path, diag_tmp, "derr", 1u, 1000, buf, sizeof(buf));
    assert(must_diag_u32(buf, "serr") == 1u);
    assert(must_diag_u32(buf, "done") == 6u);
    assert(must_diag_u32(buf, "rtt_cnt") == 6u);
    assert(must_diag_u32(buf, "rtt1_cnt") == 4u);
    assert(must_diag_u32(buf, "rtt1_sum") == rtt1_sum2);
    assert(must_diag_u32(buf, "rtt1_max") == rtt1_max2);

    usleep(260000);
    reset_counts();
    assert(g_sym_post(st_dev, down, 5) == 0);
    complete_one(0, 0);
    assert(g_sym_post(st_dev, up, 5) == 0);
    complete_one(1, 0);
    wait_diag_kv(diag_path, diag_tmp, "done", 8u, 1000, buf, sizeof(buf));
    assert(must_diag_u32(buf, "in") == 0u);
    assert(must_diag_u32(buf, "rtt_cnt") == 8u);
    assert(must_diag_u32(buf, "rtt1_cnt") == 6u);

    printf("rtt1_separation passed\n");
}

static void run_idle_dedup(const char *diag_path, const char *diag_tmp) {
    void *st_dev = (void *)0xA106;
    void *mt_dev = (void *)0xA107;
    uint8_t down[5] = { 1, 10, 0, 20, 0 };
    uint8_t m1[5] = { 1, 20, 0, 20, 0 };
    uint8_t m2[5] = { 1, 30, 0, 20, 0 };
    uint8_t m3[5] = { 1, 25, 0, 20, 0 };
    uint8_t up_m2[5] = { 0, 30, 0, 20, 0 };
    uint8_t up_down[5] = { 0, 10, 0, 20, 0 };
    char buf[768];

    assert_diag_max_len_fits();
    set_send_mode(0, 0);
    register_st_device(st_dev);
    wait_diag_kv(diag_path, diag_tmp, "calls", 0u, 1000, buf, sizeof(buf));

    /* Phase 1: Idle stationary MOVEs are suppressed without distorting MOVE gaps;
     * non-identical MOVEs, DOWNs, and UPs are never suppressed. */
    usleep(260000);
    reset_counts();
    assert(g_sym_post(st_dev, down, 5) == 0);
    complete_one(0, 0);
    assert(get_nposted() == 1);
    usleep(70000);
    assert(g_sym_post(st_dev, down, 5) == 0); /* stationary pure MOVE -> dedup #1 */
    usleep(70000);
    assert(g_sym_post(st_dev, down, 5) == 0); /* stationary pure MOVE -> dedup #2 */
    assert(get_nposted() == 1 && get_ncomps() == 1);

    assert(g_sym_post(st_dev, m1, 5) == 0);   /* non-identical MOVE -> sent */
    complete_one(1, 0);
    assert(get_nposted() == 2 && get_ncomps() == 2);
    usleep(70000);
    assert(g_sym_post(st_dev, m1, 5) == 0);   /* stationary mid-drag MOVE -> dedup #3 */
    assert(get_nposted() == 2 && get_ncomps() == 2);
    assert(g_sym_post(st_dev, m2, 5) == 0);   /* resumed non-identical MOVE -> sent */
    complete_one(2, 0);
    assert(get_nposted() == 3 && get_ncomps() == 3);

    assert(g_sym_post(st_dev, up_m2, 5) == 0); /* UP -> sent */
    complete_one(3, 0);
    wait_diag_kv(diag_path, diag_tmp, "done", 4u, 1000, buf, sizeof(buf));
    assert(g_sym_post(st_dev, up_m2, 5) == 0); /* consecutive UP -> NEVER suppressed */
    complete_one(4, 0);
    assert(g_sym_post(st_dev, down, 5) == 0);  /* fresh DOWN at same coords -> NEVER suppressed */
    complete_one(5, 0);
    assert(g_sym_post(st_dev, up_down, 5) == 0);
    complete_one(6, 0);
    assert(g_sym_post(st_dev, down, 5) == 0);  /* second fresh DOWN -> NEVER suppressed */
    complete_one(7, 0);
    usleep(260000);
    assert(g_sym_post(st_dev, up_down, 5) == 0);
    complete_one(8, 0);
    assert(get_nposted() == 9 && get_ncomps() == 9);
    wait_diag_kv(diag_path, diag_tmp, "done", 9u, 1000, buf, sizeof(buf));
    assert(must_diag_u32(buf, "dedup") == 3u);
    assert(must_diag_u32(buf, "sent") == 9u);
    assert(must_diag_u32(buf, "calls") == 12u);
    assert(must_diag_u32(buf, "gap50") == 0u);
    assert(must_diag_u32(buf, "gap_max") < 50u);
    assert(must_diag_u32(buf, "in") == 0u);

    /* Phase 2: Coalesced MOVE while busy does NOT dedup; once flusher sends and completes it,
     * an idle stationary MOVE matching the flushed report IS deduplicated. */
    usleep(260000);
    reset_counts();
    assert(g_sym_post(st_dev, down, 5) == 0); /* inflight=1 */
    assert(g_sym_post(st_dev, m1, 5) == 0);   /* coalesced */
    assert(g_sym_post(st_dev, m1, 5) == 0);   /* coalesced (busy, not dedup) */
    assert(get_nposted() == 1);
    complete_one(0, 0);                       /* flusher sends m1 */
    wait_posted_and_comps(2, 2, 500);
    complete_one(1, 0);                       /* link idle, last_sent == m1 */
    assert(g_sym_post(st_dev, m1, 5) == 0);   /* idle stationary MOVE -> dedup #4 */
    assert(get_nposted() == 2);
    assert(g_sym_post(st_dev, up_m2, 5) == 0);
    complete_one(2, 0);
    wait_diag_kv(diag_path, diag_tmp, "dedup", 4u, 1000, buf, sizeof(buf));
    assert(must_diag_u32(buf, "coal") == 2u);

    /* Phase 3: Immediate send error, async non-OK completion, and synchronous non-OK completion
     * must invalidate last-sent cache so subsequent identical MOVEs are NEVER suppressed. */
    usleep(260000);
    reset_counts();
    set_send_mode(-6700, 0);
    assert(g_sym_post(st_dev, down, 5) == -6700);
    assert(get_nposted() == 1 && get_ncomps() == 0);
    set_send_mode(0, 0);
    assert(g_sym_post(st_dev, down, 5) == 0); /* identical to failed DOWN -> MUST send! */
    assert(get_nposted() == 2 && get_ncomps() == 1);
    complete_one(0, -6722);                   /* async non-OK completion invalidates cache */
    assert(g_sym_post(st_dev, down, 5) == 0); /* identical to failed report -> MUST send! */
    assert(get_nposted() == 3 && get_ncomps() == 2);
    complete_one(1, 0);                       /* succeeds -> cache now valid */
    assert(g_sym_post(st_dev, down, 5) == 0); /* now dedup #5 */
    assert(get_nposted() == 3 && get_ncomps() == 2);

    /* Synchronous non-OK completion inside AirPlayReceiverSessionSendCommand must also clear cache. */
    set_send_mode_status(0, 1, -6722);
    assert(g_sym_post(st_dev, m3, 5) == 0);
    assert(get_nposted() == 4);
    wait_diag_kv(diag_path, diag_tmp, "derr", 2u, 1000, buf, sizeof(buf));
    set_send_mode(0, 0);
    assert(g_sym_post(st_dev, m3, 5) == 0);   /* identical to sync-failed MOVE -> MUST send! */
    assert(get_nposted() == 5 && get_ncomps() == 3);
    complete_one(2, 0);
    usleep(260000);
    assert(g_sym_post(st_dev, up_down, 5) == 0);
    complete_one(3, 0);
    wait_diag_kv(diag_path, diag_tmp, "done", 15u, 1000, buf, sizeof(buf));
    assert(must_diag_u32(buf, "dedup") == 5u);
    assert(must_diag_u32(buf, "serr") == 1u);
    assert(must_diag_u32(buf, "derr") == 2u);

    /* Phase 4: Session reset (AirPlayReceiverSessionSetDelegate) invalidates cache. */
    reset_counts();
    assert(g_sym_post(st_dev, down, 5) == 0);
    complete_one(0, 0);
    g_sym_set_del(g_session_ptr, (const void *)0xD099);
    wait_diag_kv(diag_path, diag_tmp, "gen", 1u, 1000, buf, sizeof(buf));
    usleep(260000);
    assert(g_sym_post(st_dev, down, 5) == 0); /* fresh session -> MUST send */
    assert(get_nposted() == 2 && get_ncomps() == 2);
    complete_one(1, 0);
    assert(g_sym_post(st_dev, down, 5) == 0); /* dedup #6 in new session */
    assert(get_nposted() == 2 && get_ncomps() == 2);
    assert(g_sym_post(st_dev, up_down, 5) == 0);
    complete_one(2, 0);
    wait_diag_kv(diag_path, diag_tmp, "dedup", 6u, 1000, buf, sizeof(buf));

    /* Phase 5: Multi-touch 12B mode — 5B-to-12B normalized dedup, 2-finger stationary dedup,
     * and finger-count transitions are NEVER suppressed. */
    register_mt_device(mt_dev);
    wait_diag_kv(diag_path, diag_tmp, "mt", 1u, 1000, buf, sizeof(buf));
    usleep(260000);
    reset_counts();
    uint8_t f1_5b[5] = { 1, 100, 0, 200, 0 };
    uint8_t f1_12b_norm[12] = { 0, 1, 100, 0, 200, 0, 0, 0, 0, 0, 0, 0 };
    uint8_t f2_12b[12] = { 0, 1, 100, 0, 200, 0, 1, 1, 44, 1, 200, 0 };
    uint8_t f2_12b_move[12] = { 0, 1, 100, 0, 200, 0, 1, 1, 45, 1, 200, 0 };
    uint8_t f1_up[5] = { 0, 100, 0, 200, 0 };
    assert(g_sym_post(mt_dev, f1_5b, 5) == 0); /* expands to 12B with buf[6]=1 */
    complete_one(0, 0);
    assert(g_sym_post(mt_dev, f1_5b, 5) == 0);       /* identical 5B -> dedup #7 */
    assert(g_sym_post(mt_dev, f1_12b_norm, 12) == 0); /* normalized 12B matches -> dedup #8 */
    assert(get_nposted() == 1 && get_ncomps() == 1);
    assert(g_sym_post(mt_dev, f2_12b, 12) == 0);      /* 1 -> 2 finger transition -> MUST send */
    complete_one(1, 0);
    assert(get_nposted() == 2 && get_ncomps() == 2);
    assert(g_sym_post(mt_dev, f2_12b, 12) == 0);      /* identical 2-finger MOVE -> dedup #9 */
    assert(get_nposted() == 2 && get_ncomps() == 2);
    assert(g_sym_post(mt_dev, f2_12b_move, 12) == 0); /* changed 2-finger MOVE -> MUST send */
    complete_one(2, 0);
    assert(g_sym_post(mt_dev, f1_5b, 5) == 0);        /* 2 -> 1 finger transition -> MUST send */
    complete_one(3, 0);
    assert(g_sym_post(mt_dev, f1_up, 5) == 0);        /* 1 -> 0 UP -> MUST send */
    complete_one(4, 0);
    assert(get_nposted() == 5 && get_ncomps() == 5);
    wait_diag_kv(diag_path, diag_tmp, "dedup", 9u, 1000, buf, sizeof(buf));
    uint32_t ts_before_hold = must_diag_u32(buf, "ts_ms");

    /* Phase 6: Idle stationary MOVEs past OC_TOUCH_DIAG_STALL_MS (200ms in this scenario)
     * must NOT falsely trigger a live stall diag write while in == 0. */
    reset_counts();
    assert(g_sym_post(mt_dev, f1_5b, 5) == 0);
    complete_one(0, 0);
    usleep(260000);
    for (int i = 0; i < 5; ++i) {
        assert(g_sym_post(mt_dev, f1_5b, 5) == 0); /* dedup #10..#14 */
    }
    assert(get_nposted() == 1 && get_ncomps() == 1);
    usleep(50000);
    assert(read_diag_text(diag_path, diag_tmp, buf, sizeof(buf)));
    assert(must_diag_u32(buf, "in") == 0u);
    assert(must_diag_u32(buf, "ts_ms") == ts_before_hold);

    assert(g_sym_post(mt_dev, f1_up, 5) == 0);
    complete_one(1, 0);
    wait_diag_kv(diag_path, diag_tmp, "dedup", 14u, 1000, buf, sizeof(buf));
    assert(must_diag_u32(buf, "in") == 0u);
    assert(must_diag_u32(buf, "gap50") == 0u);

    printf("idle_dedup passed\n");
}

static void run_move_gap(const char *diag_path, const char *diag_tmp) {
    void *st_dev = (void *)0xA101;
    uint8_t down[5] = { 1, 10, 0, 20, 0 };
    uint8_t m1[5] = { 1, 20, 0, 20, 0 };
    uint8_t m2[5] = { 1, 30, 0, 20, 0 };
    uint8_t m3[5] = { 1, 40, 0, 20, 0 };
    uint8_t up[5] = { 0, 40, 0, 20, 0 };
    char buf[768];

    set_send_mode(0, 0);
    register_st_device(st_dev);
    wait_diag_kv(diag_path, diag_tmp, "calls", 0u, 1000, buf, sizeof(buf));

    /* Phase A: Normal tap (DOWN -> 70ms dwell -> UP) must NOT pollute gap_max / gap50. */
    usleep(260000);
    reset_counts();
    assert(g_sym_post(st_dev, down, 5) == 0);
    usleep(70000);
    assert(g_sym_post(st_dev, up, 5) == 0);
    complete_one(0, 0);
    complete_one(1, 0);
    wait_diag_kv(diag_path, diag_tmp, "up", 1u, 1000, buf, sizeof(buf));
    assert(must_diag_u32(buf, "gap_max") == 0u);
    assert(must_diag_u32(buf, "gap50") == 0u);

    /* Phase B: Press-and-hold + single slip (DOWN -> 70ms dwell -> MOVE1 -> UP) must NOT pollute. */
    usleep(260000);
    reset_counts();
    assert(g_sym_post(st_dev, down, 5) == 0);
    usleep(70000);
    assert(g_sym_post(st_dev, m1, 5) == 0);
    assert(g_sym_post(st_dev, up, 5) == 0);
    assert(get_ncomps() == 3);
    for (int i = 0; i < 3; ++i) complete_one(i, 0);
    wait_diag_kv(diag_path, diag_tmp, "up", 2u, 1000, buf, sizeof(buf));
    assert(must_diag_u32(buf, "gap_max") == 0u);
    assert(must_diag_u32(buf, "gap50") == 0u);

    /* Phase C: g_post_lock blocking inside flusher_main must NOT pollute MOVE -> MOVE gap. */
    usleep(260000);
    reset_counts();
    assert(g_sym_post(st_dev, down, 5) == 0);
    assert(g_sym_post(st_dev, m1, 5) == 0); /* coalesced; arms g_in_move */
    pthread_mutex_lock(&g_m);
    g_post_delay_ms = 80;
    g_post_entered = 0;
    pthread_mutex_unlock(&g_m);
    complete_one(0, 0); /* wakes flusher_main to flush m1 with 80ms delay under g_post_lock */
    pthread_mutex_lock(&g_m);
    while (!g_post_entered) {
        pthread_cond_wait(&g_post_cond, &g_m);
    }
    pthread_mutex_unlock(&g_m);
    /* Call m2 immediately while flusher_main holds g_post_lock for ~80ms, then m3 immediately
     * after m2 returns to verify g_last_in_ms was stamped on exit rather than pre-lock entry. */
    assert(g_sym_post(st_dev, m2, 5) == 0);
    assert(g_sym_post(st_dev, m3, 5) == 0);
    assert(g_sym_post(st_dev, up, 5) == 0);
    assert(get_ncomps() == 4);
    for (int i = 1; i < 4; ++i) complete_one(i, 0);
    wait_diag_kv(diag_path, diag_tmp, "up", 3u, 1000, buf, sizeof(buf));
    assert(must_diag_u32(buf, "gap50") == 0u);
    assert(must_diag_u32(buf, "gap_max") < 50u);

    /* Phase C2: Uncoalesced MOVE blocking 80ms inside post_fn must NOT pollute next MOVE gap. */
    usleep(260000);
    reset_counts();
    assert(g_sym_post(st_dev, down, 5) == 0);
    complete_one(0, 0); /* drain to idle (g_inflight == 0) so m1 takes uncoalesced send path */
    pthread_mutex_lock(&g_m);
    g_post_delay_ms = 80;
    g_post_entered = 0;
    pthread_mutex_unlock(&g_m);
    assert(g_sym_post(st_dev, m1, 5) == 0); /* blocks 80ms inside mock_hid_post_report */
    pthread_mutex_lock(&g_m);
    assert(g_post_entered == 1);
    pthread_mutex_unlock(&g_m);
    assert(g_sym_post(st_dev, m2, 5) == 0); /* immediately after m1 returns */
    assert(g_sym_post(st_dev, up, 5) == 0);
    assert(get_ncomps() == 4);
    for (int i = 1; i < 4; ++i) complete_one(i, 0);
    wait_diag_kv(diag_path, diag_tmp, "up", 4u, 1000, buf, sizeof(buf));
    assert(must_diag_u32(buf, "gap50") == 0u);
    assert(must_diag_u32(buf, "gap_max") < 50u);

    /* Phase D: Genuine MOVE -> MOVE stall (>= 50ms) IS recorded in gap_max and gap50. */
    usleep(260000);
    reset_counts();
    assert(g_sym_post(st_dev, down, 5) == 0);
    assert(g_sym_post(st_dev, m1, 5) == 0);
    usleep(75000);
    assert(g_sym_post(st_dev, m2, 5) == 0);
    assert(g_sym_post(st_dev, up, 5) == 0);
    assert(get_ncomps() == 3);
    for (int i = 0; i < 3; ++i) complete_one(i, 0);
    wait_diag_kv(diag_path, diag_tmp, "up", 5u, 1000, buf, sizeof(buf));
    assert(must_diag_u32(buf, "gap_max") >= 65u);
    assert(must_diag_u32(buf, "gap50") == 1u);

    printf("move_gap passed\n");
}

static void run_overflow_done(const char *diag_path, const char *diag_tmp) {
    void *st_dev = (void *)0xA102;
    uint8_t down[5] = { 1, 10, 0, 20, 0 };
    uint8_t up[5] = { 0, 10, 0, 20, 0 };
    char buf[768];

    set_send_mode(0, 0);
    register_st_device(st_dev);
    wait_diag_kv(diag_path, diag_tmp, "calls", 0u, 1000, buf, sizeof(buf));

    /* Part 1: Exercise tail RTT buckets b250 ([100, 250)) and b250p (>= 250). */
    reset_counts();
    assert(g_sym_post(st_dev, down, 5) == 0);
    usleep(120000);
    complete_one(0, 0);
    assert(g_sym_post(st_dev, up, 5) == 0);
    usleep(270000);
    complete_one(1, 0);
    wait_diag_kv(diag_path, diag_tmp, "done", 2u, 1000, buf, sizeof(buf));
    assert(must_diag_u32(buf, "rtt_cnt") == 2u);
    assert(must_diag_u32(buf, "b250") >= 1u);
    assert(must_diag_u32(buf, "b250p") >= 1u);
    assert(must_diag_u32(buf, "rtt_max") >= 250u);

    /* Part 2: Overflow the 64-slot g_send_ts ring (peak 69 in flight) and verify done_cnt
     * still counts every status == 0 completion while rtt_cnt tracks timestamped samples only. */
    reset_counts();
    for (int i = 0; i < 34; ++i) {
        assert(g_sym_post(st_dev, down, 5) == 0);
        assert(g_sym_post(st_dev, up, 5) == 0);
    }
    assert(get_nposted() == 68 && get_ncomps() == 68);
    complete_one(0, 0); /* 67 remain in flight; #68/#69 must NOT push into g_send_ts */
    assert(g_sym_post(st_dev, down, 5) == 0);
    assert(g_sym_post(st_dev, up, 5) == 0);
    assert(get_nposted() == 70 && get_ncomps() == 70);
    for (int i = 1; i < 68; ++i) complete_one(i, 0);
    complete_one(68, -6722);
    complete_one(69, 0);

    /* Wait for error/drain diag writes to finish before starting the 250ms UP debounce sleep. */
    wait_diag_kv(diag_path, diag_tmp, "done", 71u, 1000, buf, sizeof(buf));

    /* Post-drain fresh tap: timestamping must resume cleanly after full drain. */
    usleep(260000);
    reset_counts();
    assert(g_sym_post(st_dev, down, 5) == 0);
    assert(g_sym_post(st_dev, up, 5) == 0);
    complete_one(0, 0);
    complete_one(1, 0);

    wait_diag_kv(diag_path, diag_tmp, "done", 73u, 1000, buf, sizeof(buf));
    assert(must_diag_u32(buf, "in") == 0u);
    assert(must_diag_u32(buf, "max_in") == 69u);
    assert(must_diag_u32(buf, "sent") == 74u);
    assert(must_diag_u32(buf, "serr") == 0u);
    assert(must_diag_u32(buf, "derr") == 1u);
    assert(must_diag_u32(buf, "done") == 73u);
    assert(must_diag_u32(buf, "rtt_cnt") == 68u);
    uint32_t buckets = must_diag_u32(buf, "b10") + must_diag_u32(buf, "b25") +
                       must_diag_u32(buf, "b50") + must_diag_u32(buf, "b100") +
                       must_diag_u32(buf, "b250") + must_diag_u32(buf, "b250p");
    assert(buckets == 68u);

    printf("overflow_done passed\n");
}

static void run_live_stall(const char *diag_path, const char *diag_tmp) {
    void *st_dev = (void *)0xA103;
    uint8_t down[5] = { 1, 10, 0, 20, 0 };
    uint8_t m1[5] = { 1, 20, 0, 20, 0 };
    uint8_t m2[5] = { 1, 30, 0, 20, 0 };
    uint8_t up[5] = { 0, 30, 0, 20, 0 };
    char buf[768];

    set_send_mode(0, 0);
    register_st_device(st_dev);
    wait_diag_kv(diag_path, diag_tmp, "calls", 0u, 1000, buf, sizeof(buf));

    /* Part 1: UP gesture-end diag write is debounced (>= 250ms since last write). */
    usleep(270000);
    reset_counts();
    assert(g_sym_post(st_dev, down, 5) == 0);
    assert(g_sym_post(st_dev, up, 5) == 0);
    complete_one(0, 0);
    complete_one(1, 0);
    wait_diag_kv(diag_path, diag_tmp, "up", 1u, 1000, buf, sizeof(buf));
    uint32_t ts1 = must_diag_u32(buf, "ts_ms");

    /* Rapid second tap within debounce window must NOT trigger a rewrite. */
    reset_counts();
    assert(g_sym_post(st_dev, down, 5) == 0);
    assert(g_sym_post(st_dev, up, 5) == 0);
    complete_one(0, 0);
    complete_one(1, 0);
    usleep(70000);
    assert(read_diag_text(diag_path, diag_tmp, buf, sizeof(buf)));
    assert(must_diag_u32(buf, "up") == 1u);
    assert(must_diag_u32(buf, "ts_ms") == ts1);

    /* Third tap after >= 250ms triggers a fresh write. */
    usleep(210000);
    reset_counts();
    assert(g_sym_post(st_dev, down, 5) == 0);
    assert(g_sym_post(st_dev, up, 5) == 0);
    complete_one(0, 0);
    complete_one(1, 0);
    wait_diag_kv(diag_path, diag_tmp, "up", 3u, 1000, buf, sizeof(buf));
    uint32_t ts2 = must_diag_u32(buf, "ts_ms");
    assert((uint32_t)(ts2 - ts1) >= 250u);

    /* Part 2: Live reverse-HTTP stall (g_inflight > 0, no completions for >= 1000ms)
     * must publish touch-cp.diag with live in > 0 from HIDDevicePostReport. */
    reset_counts();
    assert(g_sym_post(st_dev, down, 5) == 0); /* stays in flight */
    assert(g_sym_post(st_dev, m1, 5) == 0);   /* coalesced before 1000ms */
    usleep(80000);
    assert(read_diag_text(diag_path, diag_tmp, buf, sizeof(buf)));
    assert(must_diag_u32(buf, "in") == 0u);
    assert(must_diag_u32(buf, "ts_ms") == ts2);

    usleep(970000); /* >= 1050ms since ts2 while DOWN is still uncompleted */
    assert(g_sym_post(st_dev, m2, 5) == 0); /* coalesced; triggers live stall diag write */
    wait_diag_kv(diag_path, diag_tmp, "in", 1u, 1000, buf, sizeof(buf));
    uint32_t ts3 = must_diag_u32(buf, "ts_ms");
    assert((uint32_t)(ts3 - ts2) >= 1000u);
    assert(must_diag_u32(buf, "coal") >= 2u);

    /* Part 3: Recovering from a live stall clears in back to 0 promptly on UP. */
    complete_one(0, 0);
    wait_posted_and_comps(2, 2, 500);
    assert(g_sym_post(st_dev, up, 5) == 0);
    assert(get_ncomps() == 3);
    complete_one(1, 0);
    complete_one(2, 0);
    wait_diag_kv(diag_path, diag_tmp, "in", 0u, 1000, buf, sizeof(buf));
    assert(must_diag_u32(buf, "up") == 4u);
    uint32_t ts4 = must_diag_u32(buf, "ts_ms");
    uint32_t coal4 = must_diag_u32(buf, "coal");

    /* Part 4: Non-coalesced transition (UP) during a live reverse-HTTP stall
     * must also publish touch-cp.diag with in > 0 via maybe_dirty_stall_diag_locked. */
    reset_counts();
    assert(g_sym_post(st_dev, down, 5) == 0); /* stays in flight; no MOVEs posted */
    usleep(1050000); /* >= 1000ms since ts4 while DOWN is still uncompleted */
    assert(g_sym_post(st_dev, up, 5) == 0); /* non-coalesced UP triggers live stall diag write */
    assert(get_ncomps() == 2);
    wait_diag_kv(diag_path, diag_tmp, "up", 5u, 1000, buf, sizeof(buf));
    uint32_t ts5 = must_diag_u32(buf, "ts_ms");
    assert((uint32_t)(ts5 - ts4) >= 1000u);
    assert(must_diag_u32(buf, "in") >= 1u);
    assert(must_diag_u32(buf, "coal") == coal4);
    complete_one(0, 0);
    complete_one(1, 0);
    wait_diag_kv(diag_path, diag_tmp, "in", 0u, 1000, buf, sizeof(buf));
    assert(must_diag_u32(buf, "up") == 5u);

    printf("live_stall passed\n");
}

static void run_sustained_drag(const char *diag_path, const char *diag_tmp) {
    void *st_dev = (void *)0xA104;
    uint8_t down[5] = { 1, 10, 0, 20, 0 };
    uint8_t m1[5] = { 1, 20, 0, 20, 0 };
    uint8_t m2[5] = { 1, 30, 0, 20, 0 };
    uint8_t up[5] = { 0, 30, 0, 20, 0 };
    char buf[768];

    set_send_mode(0, 0);
    register_st_device(st_dev);
    wait_diag_kv(diag_path, diag_tmp, "calls", 0u, 1000, buf, sizeof(buf));
    uint32_t ts0 = must_diag_u32(buf, "ts_ms");

    /* Cycle 1: Complete DOWN while g_has_pending == 1 after periodic threshold (200ms in test).
     * flusher_main must flush MOVE1 AHEAD of writing diag, so diag observes flush=1 sent=2 in=1. */
    reset_counts();
    assert(g_sym_post(st_dev, down, 5) == 0);
    assert(g_sym_post(st_dev, m1, 5) == 0); /* coalesced: g_has_pending == 1 */
    usleep(240000);
    complete_one(0, 0);
    wait_diag_kv(diag_path, diag_tmp, "done", 1u, 1000, buf, sizeof(buf));
    uint32_t ts1 = must_diag_u32(buf, "ts_ms");
    assert(get_nposted() == 2);
    assert((uint32_t)(ts1 - ts0) >= 200u);
    assert(must_diag_u32(buf, "flush") == 1u);
    assert(must_diag_u32(buf, "sent") == 2u);
    assert(must_diag_u32(buf, "in") == 1u);
    assert(must_diag_u32(buf, "up") == 0u);

    /* Cycle 2: Periodic refresh continues ticking across ongoing coalesced drag. */
    assert(g_sym_post(st_dev, m2, 5) == 0); /* coalesced while MOVE1 is in flight */
    usleep(240000);
    complete_one(1, 0);
    wait_diag_kv(diag_path, diag_tmp, "done", 2u, 1000, buf, sizeof(buf));
    uint32_t ts2 = must_diag_u32(buf, "ts_ms");
    assert(get_nposted() == 3);
    assert((uint32_t)(ts2 - ts1) >= 200u);
    assert(must_diag_u32(buf, "flush") == 2u);
    assert(must_diag_u32(buf, "sent") == 3u);
    assert(must_diag_u32(buf, "in") == 1u);
    assert(must_diag_u32(buf, "up") == 0u);

    /* End drag cleanly. */
    assert(g_sym_post(st_dev, up, 5) == 0);
    assert(get_ncomps() == 4);
    complete_one(2, 0);
    complete_one(3, 0);
    wait_diag_kv(diag_path, diag_tmp, "in", 0u, 1000, buf, sizeof(buf));
    assert(must_diag_u32(buf, "up") == 1u);

    printf("sustained_drag passed\n");
}

struct QuickAckThreadArg {
    int kind;
    int iters;
};

static void *quickack_reader_thread(void *arg) {
    struct QuickAckThreadArg *a = (struct QuickAckThreadArg *)arg;
    uint8_t local_buf[16];
    void *fake_sock = (void *)0x50C0;
    for (int i = 0; i < a->iters; ++i) {
        if (a->kind == 0) {
            size_t off = 0;
            assert(g_sym_socket_read_data(17, local_buf, sizeof(local_buf), &off) == 0);
        } else if (a->kind == 1) {
            size_t out = 0;
            assert(g_sym_socket_transport_read(local_buf, sizeof(local_buf), &out, (void *)(intptr_t)23) == 0);
        } else {
            size_t out = 0;
            assert(g_sym_netsocket_read_internal(fake_sock, 4, sizeof(local_buf), local_buf, &out, 0, 5) == 0);
        }
    }
    return NULL;
}

static void run_tcp_quickack(const char *diag_path, const char *diag_tmp) {
    void *st_dev = (void *)0xA108;
    void *fake_sock = (void *)0x50C0;
    uint8_t io_buf[64];
    char buf[768];
    size_t off = 0;
    size_t out_len = 0;

    assert_diag_max_len_fits();

    /* Phase 1: Pre-init non-TCP read (val=1 fails -> val=0 skipped) must be safe. */
    pthread_mutex_lock(&g_m);
    g_quickack_rc = -1;
    g_quickack_calls = 0;
    g_quickack_one_calls = 0;
    g_quickack_zero_calls = 0;
    g_quickack_last_fd = -999;
    g_quickack_last_val = -999;
    g_srd_rc = 11; /* stock libCoreUtils.so SocketReadData returns EAGAIN (11) on partial read */
    g_srd_delta = 8;
    pthread_mutex_unlock(&g_m);
    off = 0;
    errno = ENOENT;
    assert(g_sym_socket_read_data(11, io_buf, sizeof(io_buf), &off) == 11);
    assert(errno == ENOENT);
    pthread_mutex_lock(&g_m);
    assert(g_quickack_calls == 1 && g_quickack_one_calls == 1 && g_quickack_zero_calls == 0 &&
           g_quickack_last_fd == 11 && g_quickack_last_val == 1);
    pthread_mutex_unlock(&g_m);

    /* Register device so flusher_main starts and publishes initial touch-cp.diag with qa=0. */
    set_send_mode(0, 0);
    register_st_device(st_dev);
    wait_diag_kv(diag_path, diag_tmp, "qa", 0u, 1000, buf, sizeof(buf));

    /* Phase 2: Post-init n == 1u wakeup via partial SocketReadData (EAGAIN = 11) flushes (1 then 0). */
    pthread_mutex_lock(&g_m);
    g_quickack_rc = 0;
    g_srd_rc = 11;
    g_srd_delta = 16;
    pthread_mutex_unlock(&g_m);
    off = 4;
    errno = EAGAIN;
    assert(g_sym_socket_read_data(17, io_buf, sizeof(io_buf), &off) == 11);
    assert(errno == EAGAIN);
    assert(off == 20);
    wait_diag_kv(diag_path, diag_tmp, "qa", 1u, 1000, buf, sizeof(buf));
    pthread_mutex_lock(&g_m);
    assert(g_quickack_calls == 3 && g_quickack_one_calls == 2 && g_quickack_zero_calls == 1 &&
           g_quickack_last_fd == 17 && g_quickack_last_val == 0);
    pthread_mutex_unlock(&g_m);

    /* Phase 3: Positive reads across SocketTransportRead and NetSocket_ReadInternal (full, partial-err,
     * and out_len == NULL) each issue one-shot (1 then 0). */
    pthread_mutex_lock(&g_m);
    g_str_rc = 0;
    g_str_out = 24;
    pthread_mutex_unlock(&g_m);
    out_len = 0;
    assert(g_sym_socket_transport_read(io_buf, sizeof(io_buf), &out_len, (void *)(intptr_t)23) == 0);
    assert(out_len == 24);
    pthread_mutex_lock(&g_m);
    assert(g_quickack_calls == 5 && g_quickack_one_calls == 3 && g_quickack_zero_calls == 2 &&
           g_quickack_last_fd == 23 && g_quickack_last_val == 0);
    pthread_mutex_unlock(&g_m);

    pthread_mutex_lock(&g_m);
    g_nsr_rc = 0;
    g_nsr_out = 32;
    g_ns_native_fd = 31;
    pthread_mutex_unlock(&g_m);
    out_len = 0;
    assert(g_sym_netsocket_read_internal(fake_sock, 4, sizeof(io_buf), io_buf, &out_len, 0, 5) == 0);
    assert(out_len == 32);
    pthread_mutex_lock(&g_m);
    assert(g_quickack_calls == 7 && g_quickack_one_calls == 4 && g_quickack_zero_calls == 3 &&
           g_quickack_last_fd == 31 && g_quickack_last_val == 0);
    pthread_mutex_unlock(&g_m);

    /* Partial read before EOF/error (rc != 0, out_len != NULL, *out_len > 0) still flushes quickack. */
    pthread_mutex_lock(&g_m);
    g_nsr_rc = -6700;
    g_nsr_out = 10;
    g_ns_native_fd = 33;
    pthread_mutex_unlock(&g_m);
    out_len = 0;
    assert(g_sym_netsocket_read_internal(fake_sock, 16, sizeof(io_buf), io_buf, &out_len, 0, 5) == -6700);
    assert(out_len == 10);
    pthread_mutex_lock(&g_m);
    assert(g_quickack_calls == 9 && g_quickack_one_calls == 5 && g_quickack_zero_calls == 4 &&
           g_quickack_last_fd == 33 && g_quickack_last_val == 0);
    pthread_mutex_unlock(&g_m);

    /* NetSocket_ReadInternal with out_len == NULL, rc == 0, min_len > 0 still flushes quickack. */
    pthread_mutex_lock(&g_m);
    g_nsr_rc = 0;
    g_ns_native_fd = 37;
    pthread_mutex_unlock(&g_m);
    assert(g_sym_netsocket_read_internal(fake_sock, 4, sizeof(io_buf), io_buf, NULL, 0, 5) == 0);
    pthread_mutex_lock(&g_m);
    assert(g_quickack_calls == 11 && g_quickack_one_calls == 6 && g_quickack_zero_calls == 5 &&
           g_quickack_last_fd == 37 && g_quickack_last_val == 0);
    pthread_mutex_unlock(&g_m);

    /* Phase 4: Zero-byte, error, NULL, and negative-fd calls must NOT flush quickack. */
    pthread_mutex_lock(&g_m);
    g_srd_rc = 11;
    g_srd_delta = 0;
    pthread_mutex_unlock(&g_m);
    off = 8;
    assert(g_sym_socket_read_data(17, io_buf, sizeof(io_buf), &off) == 11);
    assert(g_sym_socket_read_data(17, io_buf, sizeof(io_buf), NULL) == 11);
    pthread_mutex_lock(&g_m);
    g_srd_rc = 0;
    g_srd_delta = 8;
    pthread_mutex_unlock(&g_m);
    assert(g_sym_socket_read_data(-1, io_buf, sizeof(io_buf), &off) == 0);

    pthread_mutex_lock(&g_m);
    g_str_rc = 11;
    g_str_out = 10;
    pthread_mutex_unlock(&g_m);
    out_len = 99;
    assert(g_sym_socket_transport_read(io_buf, sizeof(io_buf), &out_len, (void *)(intptr_t)23) == 11);
    pthread_mutex_lock(&g_m);
    g_str_rc = 0;
    g_str_out = 0;
    pthread_mutex_unlock(&g_m);
    assert(g_sym_socket_transport_read(io_buf, sizeof(io_buf), &out_len, (void *)(intptr_t)23) == 0);
    assert(g_sym_socket_transport_read(io_buf, sizeof(io_buf), NULL, (void *)(intptr_t)23) == 0);
    pthread_mutex_lock(&g_m);
    g_str_out = 12;
    pthread_mutex_unlock(&g_m);
    assert(g_sym_socket_transport_read(io_buf, sizeof(io_buf), &out_len, (void *)(intptr_t)-1) == 0);

    pthread_mutex_lock(&g_m);
    g_nsr_rc = 0;
    g_nsr_out = 16;
    g_ns_native_fd = 31;
    pthread_mutex_unlock(&g_m);
    assert(g_sym_netsocket_read_internal(NULL, 4, sizeof(io_buf), io_buf, &out_len, 0, 5) == 0);
    pthread_mutex_lock(&g_m);
    g_nsr_out = 0;
    pthread_mutex_unlock(&g_m);
    assert(g_sym_netsocket_read_internal(fake_sock, 4, sizeof(io_buf), io_buf, &out_len, 0, 5) == 0);
    assert(g_sym_netsocket_read_internal(fake_sock, 0, sizeof(io_buf), io_buf, NULL, 0, 5) == 0);
    pthread_mutex_lock(&g_m);
    g_nsr_rc = -6700;
    pthread_mutex_unlock(&g_m);
    assert(g_sym_netsocket_read_internal(fake_sock, 4, sizeof(io_buf), io_buf, NULL, 0, 5) == -6700);
    pthread_mutex_lock(&g_m);
    g_nsr_rc = 0;
    g_nsr_out = 12;
    g_ns_native_fd = -1;
    pthread_mutex_unlock(&g_m);
    assert(g_sym_netsocket_read_internal(fake_sock, 4, sizeof(io_buf), io_buf, &out_len, 0, 5) == 0);

    pthread_mutex_lock(&g_m);
    assert(g_quickack_calls == 11 && g_quickack_one_calls == 6 && g_quickack_zero_calls == 5);
    pthread_mutex_unlock(&g_m);

    /* Phase 5: Non-TCP socket failure (setsockopt(1) returns -1) must skip setsockopt(0) and not increment qa. */
    pthread_mutex_lock(&g_m);
    g_quickack_rc = -1;
    g_srd_rc = 0;
    g_srd_delta = 10;
    pthread_mutex_unlock(&g_m);
    off = 0;
    errno = ENOENT;
    assert(g_sym_socket_read_data(41, io_buf, sizeof(io_buf), &off) == 0);
    assert(errno == ENOENT);
    pthread_mutex_lock(&g_m);
    assert(g_quickack_calls == 12 && g_quickack_one_calls == 7 && g_quickack_zero_calls == 5 &&
           g_quickack_last_fd == 41 && g_quickack_last_val == 1);
    pthread_mutex_unlock(&g_m);

    /* Phase 6: Concurrent reader threads racing all 3 entry points with touch posts + periodic
     * (n & 1023) == 0 diag wakeup (5 existing + 3 * 339 + 2 = 1024). */
    pthread_mutex_lock(&g_m);
    g_quickack_rc = 0;
    g_srd_rc = 0;
    g_srd_delta = 1;
    g_str_rc = 0;
    g_str_out = 1;
    g_nsr_rc = 0;
    g_nsr_out = 1;
    g_ns_native_fd = 31;
    pthread_mutex_unlock(&g_m);

    pthread_t threads[3];
    struct QuickAckThreadArg args[3] = {
        { 0, 339 }, { 1, 339 }, { 2, 339 }
    };
    for (int i = 0; i < 3; ++i) {
        assert(pthread_create(&threads[i], NULL, quickack_reader_thread, &args[i]) == 0);
    }
    /* Interleave live touch traffic concurrently under TSan while readers hammer arm_tcp_quickack. */
    set_send_mode(0, 1);
    uint8_t down[5] = { 1, 10, 0, 20, 0 };
    uint8_t up[5] = { 0, 10, 0, 20, 0 };
    assert(g_sym_post(st_dev, down, 5) == 0);
    assert(g_sym_post(st_dev, up, 5) == 0);
    for (int i = 0; i < 3; ++i) {
        assert(pthread_join(threads[i], NULL) == 0);
    }
    /* Cross n == 1024 deterministically after join (5 + 1017 + 2 = 1024) so qa=1024 captures calls=2. */
    off = 0;
    assert(g_sym_socket_read_data(17, io_buf, sizeof(io_buf), &off) == 0);
    out_len = 0;
    assert(g_sym_netsocket_read_internal(fake_sock, 4, sizeof(io_buf), io_buf, &out_len, 0, 5) == 0);
    wait_diag_kv(diag_path, diag_tmp, "qa", 1024u, 1000, buf, sizeof(buf));
    assert(must_diag_u32(buf, "calls") == 2u);
    assert(must_diag_u32(buf, "in") == 0u);
    pthread_mutex_lock(&g_m);
    assert(g_quickack_one_calls == 1026 && g_quickack_zero_calls == 1024);
    pthread_mutex_unlock(&g_m);

    printf("tcp_quickack passed\n");
}

struct VideoBurstArg {
    const uint8_t *frame;
    size_t len;
    int count;
};

static void *video_burst_thread(void *arg) {
    struct VideoBurstArg *a = (struct VideoBurstArg *)arg;
    for (int i = 0; i < a->count; ++i) {
        assert(g_sym_screen_process((void *)0x5001, a->frame, a->len,
                                    (uint64_t)(i + 1), NULL, NULL, NULL) == 0);
    }
    return NULL;
}

static void run_video_preinit(const char *diag_path, const char *diag_tmp) {
    void *st_dev = (void *)0xA108;
    static const uint8_t frame[16] = { 0, 0, 0, 1, 0x65, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11 };
    char buf[768];

    /* Pre-init call before HIDDeviceSetProperty / flusher_main must forward cleanly
     * with exact 7-arg preservation (including 64-bit display_ticks) and no crash. */
    __atomic_store_n(&g_fake_clock_ms, 0u, __ATOMIC_RELEASE); /* also exercises enter_ms == 0 */
    __atomic_store_n(&g_fake_clock_enabled, 1, __ATOMIC_RELEASE);
    pthread_mutex_lock(&g_m);
    g_screen_rc = 42;
    g_screen_advance_ms = 0u;
    g_screen_calls = 0;
    pthread_mutex_unlock(&g_m);
    assert(g_sym_screen_process((void *)0x1111, frame, sizeof(frame),
                                0x1122334455667788ULL, (void *)0x2222,
                                (void *)0x3333, (void *)0x4444) == 42);
    pthread_mutex_lock(&g_m);
    assert(g_screen_calls == 1);
    assert(g_screen_last_me == (void *)0x1111);
    assert(g_screen_last_data == frame);
    assert(g_screen_last_len == sizeof(frame));
    assert(g_screen_last_ticks == 0x1122334455667788ULL);
    assert(g_screen_last_opts == (void *)0x2222);
    assert(g_screen_last_comp == (void *)0x3333);
    assert(g_screen_last_ctx == (void *)0x4444);
    g_screen_rc = 0;
    pthread_mutex_unlock(&g_m);

    /* Second pre-init frame at +30ms tests enter_ms==0 -> 30ms gap (0 does not collide with unset). */
    __atomic_store_n(&g_fake_clock_ms, 30u, __ATOMIC_RELEASE);
    assert(g_sym_screen_process((void *)0x1111, frame, sizeof(frame),
                                1ULL, NULL, NULL, NULL) == 0);

    set_send_mode(0, 1);
    register_st_device(st_dev);
    wait_diag_kv(diag_path, diag_tmp, "vf", 2u, 1000, buf, sizeof(buf));
    assert(must_diag_u32(buf, "vf25") == 1u);
    assert(must_diag_u32(buf, "vfgap") == 30u);
    __atomic_store_n(&g_fake_clock_enabled, 0, __ATOMIC_RELEASE);

    printf("video_preinit passed\n");
}

static void run_video_pacing(const char *diag_path, const char *diag_tmp) {
    void *st_dev = (void *)0xA109;
    static const uint8_t frame[16] = { 0, 0, 0, 1, 0x65, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11 };
    char buf[768];

    assert_diag_max_len_fits();

    /* Phase 1: Start flusher_main first, then verify n == 1 wakes live flusher_main directly
     * (no HIDDeviceSetProperty / SetDelegate call after frame 1) while preserving 7 args. */
    __atomic_store_n(&g_fake_clock_ms, 1000u, __ATOMIC_RELEASE);
    __atomic_store_n(&g_fake_clock_enabled, 1, __ATOMIC_RELEASE);
    set_send_mode(0, 1);
    register_st_device(st_dev);
    wait_diag_kv(diag_path, diag_tmp, "calls", 0u, 1000, buf, sizeof(buf));
    assert(must_diag_u32(buf, "vf") == 0u);

    /* NULL data or len==0 must forward untouched without incrementing vf. */
    pthread_mutex_lock(&g_m);
    g_screen_rc = 0;
    g_screen_advance_ms = 0u;
    g_screen_calls = 0;
    pthread_mutex_unlock(&g_m);
    assert(g_sym_screen_process((void *)0x1111, NULL, 16u, 1ULL, NULL, NULL, NULL) == 0);
    assert(g_sym_screen_process((void *)0x1111, frame, 0u, 2ULL, NULL, NULL, NULL) == 0);
    pthread_mutex_lock(&g_m);
    assert(g_screen_calls == 2);
    g_screen_rc = 42;
    pthread_mutex_unlock(&g_m);

    /* Frame 1 (n == 1) establishes baseline and wakes flusher_main -> touch-cp.diag updates to vf=1. */
    assert(g_sym_screen_process((void *)0x1111, frame, sizeof(frame),
                                0x1122334455667788ULL, (void *)0x2222,
                                (void *)0x3333, (void *)0x4444) == 42);
    pthread_mutex_lock(&g_m);
    assert(g_screen_calls == 3);
    assert(g_screen_last_me == (void *)0x1111);
    assert(g_screen_last_data == frame);
    assert(g_screen_last_len == sizeof(frame));
    assert(g_screen_last_ticks == 0x1122334455667788ULL);
    assert(g_screen_last_opts == (void *)0x2222);
    assert(g_screen_last_comp == (void *)0x3333);
    assert(g_screen_last_ctx == (void *)0x4444);
    g_screen_rc = 0;
    pthread_mutex_unlock(&g_m);
    wait_diag_kv(diag_path, diag_tmp, "vf", 1u, 1000, buf, sizeof(buf));

    /* Phase 2: Exact boundary tests via deterministic monotonic clock (baseline already set at vf=1):
     *   +0ms (diff==0 ignored) -> +24ms (smooth) -> +25ms & +39ms (vf25=2)
     *   -> +40ms & +69ms (vf40=2) -> +70ms & +149ms (vf70=2)
     *   -> +150ms & +249ms (vf150=2, vfgap=249) -> +250ms (idle pause ignored). */
    static const uint32_t deltas[] = { 0u, 24u, 25u, 39u, 40u, 69u, 70u, 149u, 150u, 249u, 250u };
    for (size_t i = 0; i < sizeof(deltas) / sizeof(deltas[0]); ++i) {
        (void)__atomic_add_fetch(&g_fake_clock_ms, deltas[i], __ATOMIC_ACQ_REL);
        assert(g_sym_screen_process((void *)0x1111, frame, sizeof(frame),
                                    (uint64_t)(10u + i), NULL, NULL, NULL) == 0);
    }
    /* vf is now 12. Test negative diff (backward clock step -5ms -> ignored). */
    (void)__atomic_sub_fetch(&g_fake_clock_ms, 5u, __ATOMIC_ACQ_REL);
    assert(g_sym_screen_process((void *)0x1111, frame, sizeof(frame), 21ULL, NULL, NULL, NULL) == 0); /* vf=13 */

    /* Phase 3: 31-bit wraparound (0x7ffffff0 -> 0x80000010, +32ms -> vf25=3) and
     * 32-bit wraparound (0xffffffe0 -> 0x00000010, +48ms -> vf40=3) + slow decode across 32-bit wrap
     * (0xfffffff0 -> 0x0000001e, +46ms -> vpmax=46). */
    g_sym_set_del(g_session_ptr, (const void *)0xD054);
    __atomic_store_n(&g_fake_clock_ms, 0x7ffffff0u, __ATOMIC_RELEASE);
    assert(g_sym_screen_process((void *)0x1111, frame, sizeof(frame), 22ULL, NULL, NULL, NULL) == 0); /* vf=14, baseline */
    __atomic_store_n(&g_fake_clock_ms, 0x80000010u, __ATOMIC_RELEASE);
    assert(g_sym_screen_process((void *)0x1111, frame, sizeof(frame), 23ULL, NULL, NULL, NULL) == 0); /* vf=15, +32ms -> vf25=3 */

    g_sym_set_del(g_session_ptr, (const void *)0xD055);
    __atomic_store_n(&g_fake_clock_ms, 0xffffffe0u, __ATOMIC_RELEASE);
    assert(g_sym_screen_process((void *)0x1111, frame, sizeof(frame), 24ULL, NULL, NULL, NULL) == 0); /* vf=16, baseline */
    __atomic_store_n(&g_fake_clock_ms, 0x00000010u, __ATOMIC_RELEASE);
    assert(g_sym_screen_process((void *)0x1111, frame, sizeof(frame), 25ULL, NULL, NULL, NULL) == 0); /* vf=17, +48ms -> vf40=3 */

    /* Slow decode across 32-bit wrap (0xfffffff0 -> 0x0000001e = 46ms -> vpmax=46). */
    g_sym_set_del(g_session_ptr, (const void *)0xD056);
    __atomic_store_n(&g_fake_clock_ms, 0xfffffff0u, __ATOMIC_RELEASE);
    pthread_mutex_lock(&g_m);
    g_screen_advance_ms = 46u;
    pthread_mutex_unlock(&g_m);
    assert(g_sym_screen_process((void *)0x1111, frame, sizeof(frame), 26ULL, NULL, NULL, NULL) == 0); /* vf=18 */

    /* Phase 4: Reconnect resets (AirPlayReceiverSessionSetDelegate & HIDDeregisterDevice)
     * prevent measuring +60ms gaps across teardown/reconnect. */
    g_sym_set_del(g_session_ptr, (const void *)0xD057);
    wait_diag_kv(diag_path, diag_tmp, "gen", 4u, 1000, buf, sizeof(buf));
    assert(must_diag_u32(buf, "vf") == 18u);
    assert(must_diag_u32(buf, "vf25") == 3u);
    assert(must_diag_u32(buf, "vf40") == 3u);
    assert(must_diag_u32(buf, "vf70") == 2u);
    assert(must_diag_u32(buf, "vf150") == 2u);
    assert(must_diag_u32(buf, "vfgap") == 249u);
    assert(must_diag_u32(buf, "vpmax") == 46u);

    (void)__atomic_add_fetch(&g_fake_clock_ms, 60u, __ATOMIC_ACQ_REL);
    assert(g_sym_screen_process((void *)0x1111, frame, sizeof(frame), 27ULL, NULL, NULL, NULL) == 0); /* vf=19, post-SetDelegate baseline */

    /* HIDDeregisterDevice resets g_vf_last_state so +60ms gap after deregister is NOT counted. */
    assert(g_sym_dereg(st_dev) == 0);
    (void)__atomic_add_fetch(&g_fake_clock_ms, 60u, __ATOMIC_ACQ_REL);
    assert(g_sym_screen_process((void *)0x1111, frame, sizeof(frame), 28ULL, NULL, NULL, NULL) == 0); /* vf=20, post-dereg baseline */
    register_st_device(st_dev);

    /* Phase 5: Concurrent burst up to vf=256 (triggers (n & 255) == 0 periodic diag publish)
     * interleaved with touch events under TSan. */
    pthread_t vt;
    struct VideoBurstArg vba = { frame, sizeof(frame), 235 };
    assert(pthread_create(&vt, NULL, video_burst_thread, &vba) == 0);
    uint8_t down[5] = { 1, 10, 0, 20, 0 };
    uint8_t up[5] = { 0, 10, 0, 20, 0 };
    assert(g_sym_post(st_dev, down, 5) == 0);
    assert(g_sym_post(st_dev, up, 5) == 0);
    assert(pthread_join(vt, NULL) == 0);
    /* 20 + 235 + 1 = 256 -> hits (n & 255u) == 0u deterministically after join. */
    assert(g_sym_screen_process((void *)0x1111, frame, sizeof(frame), 29ULL, NULL, NULL, NULL) == 0);
    wait_diag_kv(diag_path, diag_tmp, "vf", 256u, 1000, buf, sizeof(buf));
    assert(must_diag_u32(buf, "vf25") == 3u);
    assert(must_diag_u32(buf, "vf40") == 3u);
    assert(must_diag_u32(buf, "vf70") == 2u);
    assert(must_diag_u32(buf, "vf150") == 2u);
    assert(must_diag_u32(buf, "vfgap") == 249u);
    assert(must_diag_u32(buf, "vpmax") == 46u);
    assert(must_diag_u32(buf, "calls") == 2u);
    assert(must_diag_u32(buf, "in") == 0u);
    __atomic_store_n(&g_fake_clock_enabled, 0, __ATOMIC_RELEASE);

    printf("video_pacing passed\n");
}

static void *concurrent_pll_acvo_worker(void *arg) {
    (void)arg;
    uint8_t frame[16] = { 0x67 };
    int ioc = 1;
    void *iov = (void *)0x1234;
    for (int i = 0; i < 40; ++i) {
        (void)g_sym_screen_process((void *)0x1111, frame, sizeof(frame), (uint64_t)(i + 1),
                                   NULL, NULL, NULL);
        (void)g_sym_socket_write_data(11, iov, &ioc);
        (void)g_sym_socket_write_data(10, iov, &ioc);
        if ((i % 13) == 12) {
            g_sym_set_del(g_session_ptr, (const void *)(uintptr_t)(0xD100 + i));
        }
        usleep(1000);
    }
    return NULL;
}

static void run_resample_math(void) {
    /* 1. Division & signed-shift helpers (positive, negative, zero, INT64_MIN, 64-bit). */
    uint32_t rem = 99u;
    assert(oc_rs_udiv64_u32(100000000000ULL, 16667u, &rem) == 5999880ULL);
    assert(rem == 40ULL);
    assert(oc_rs_udiv64_u32(42ULL, 0u, &rem) == 0ULL && rem == 0u);
    assert(oc_rs_sdiv64_u32(-123456789LL, 1000u) == -123456LL);
    assert(oc_rs_sdiv64_u32(123456789LL, 1000u) == 123456LL);
    assert(oc_rs_sdiv64_u32(INT64_MIN, 1u) == INT64_MIN);
    assert(oc_rs_sar4(-32) == -2);
    assert(oc_rs_sar4(32) == 2);
    assert(oc_rs_sar4(INT64_MIN) == -(1LL << 59));
    assert(oc_rs_sar8(-512) == -2);
    assert(oc_rs_sar8(512) == 2);
    assert(oc_rs_sar8(INT64_MIN) == -(1LL << 55));

    /* 2. PWL interpolation strictly between real samples (positive & negative directions). */
    oc_rs_finger_t f;
    memset(&f, 0, sizeof(f));
    oc_rs_finger_down(&f, 400u, 240u, 100000ULL);
    /* Stationary pre-move repeat refreshes anchor timestamp without setting moved. */
    assert(oc_rs_finger_move(&f, 400u, 240u, 120000ULL) == 0);
    assert(f.moved == 0u && f.count == 1u && f.t_us[f.head] == 120000ULL);
    /* First movement returns start_move = 1 and marks dirty. */
    assert(oc_rs_finger_move(&f, 360u, 200u, 140000ULL) == 1);
    assert(f.moved == 1u && f.count == 2u && f.dirty == 1u);
    assert(oc_rs_finger_move(&f, 320u, 160u, 160000ULL) == 0);
    assert(f.count == 3u);

    /* Evaluate at now=160000, L=10000 -> t_eval=150000 = midpoint (340, 180). */
    uint16_t ox = 0u, oy = 0u;
    oc_rs_finger_eval(&f, 160000ULL, 10000, 10000, 800u, 480u, &ox, &oy);
    assert(ox == 340u && oy == 180u);
    f.emit_x = ox;
    f.emit_y = oy;

    /* now_us < latency_us must clamp cleanly to oldest sample without unsigned underflow. */
    oc_rs_finger_eval(&f, 5000ULL, 10000, 10000, 800u, 480u, &ox, &oy);
    assert(ox == 340u && oy == 180u); /* monotonicity keeps emit_x/y */

    /* 3. Bounded extrapolation capped to min(max_pred=10ms, 0.6*dt_last=12ms) = 10ms. */
    oc_rs_finger_eval(&f, 185000ULL, 10000, 10000, 800u, 480u, &ox, &oy);
    assert(ox == 300u && oy == 140u);
    f.emit_x = ox;
    f.emit_y = oy;

    /* 3b. Mid-drag stationary repeat after overshoot: zeroes velocity & never snaps backward. */
    assert(oc_rs_finger_move(&f, 320u, 160u, 180000ULL) == 0);
    assert(f.vx_q12 == 0 && f.vy_q12 == 0);
    oc_rs_finger_eval(&f, 195000ULL, 10000, 10000, 800u, 480u, &ox, &oy);
    assert(ox == 300u && oy == 140u); /* held at 300,140: zero forward drift, zero backward snap */

    /* 3c. Mid-drag stationary repeat while lagging behind real coord: catches up to exact rest. */
    oc_rs_finger_t fl;
    memset(&fl, 0, sizeof(fl));
    oc_rs_finger_down(&fl, 100u, 100u, 100000ULL);
    assert(oc_rs_finger_move(&fl, 200u, 100u, 120000ULL) == 1);
    assert(oc_rs_finger_move(&fl, 300u, 100u, 140000ULL) == 0);
    fl.emit_x = 270u;
    fl.emit_y = 100u;
    assert(oc_rs_finger_move(&fl, 300u, 100u, 160000ULL) == 0);
    assert(fl.vx_q12 == 0 && fl.vy_q12 == 0);
    oc_rs_finger_eval(&fl, 165000ULL, 10000, 10000, 800u, 480u, &ox, &oy);
    assert(ox == 300u && oy == 100u); /* catches up to exact 300, zero overshoot */

    /* 3d. Burst sample with dt_us < 2000 updates latest coordinate in place without velocity spike. */
    int32_t prev_vx = fl.vx_q12;
    assert(oc_rs_finger_move(&fl, 308u, 102u, 140500ULL) == 0);
    assert(fl.x[fl.head] == 308u && fl.y[fl.head] == 102u && fl.vx_q12 == prev_vx && fl.dirty == 1u);
    assert(oc_rs_finger_move(&fl, 312u, 104u, 140000ULL) == 0); /* dt_us <= 0 */
    assert(fl.x[fl.head] == 312u && fl.y[fl.head] == 104u);

    /* 4. Chromium monotonicity invariant: decelerating flick must NEVER snap backward. */
    assert(oc_rs_finger_move(&f, 305u, 145u, 180000ULL) == 0);
    oc_rs_finger_eval(&f, 180000ULL, 10000, 10000, 800u, 480u, &ox, &oy);
    assert(ox == 300u && oy == 140u);

    /* 5. UP resolution: repeat of last raw within 24ms, >24ms, and raw != last (forward & backward). */
    oc_rs_finger_up(&f, 305u, 145u, 190000ULL, 10000, 10000, 800u, 480u, &ox, &oy);
    assert(ox <= 300u && oy <= 140u);
    oc_rs_finger_up(&f, 305u, 145u, 220000ULL, 10000, 10000, 800u, 480u, &ox, &oy);
    assert(ox == 300u && oy == 140u);
    /* raw != last moving further leftward (forward along chord) -> accepted. */
    oc_rs_finger_up(&f, 290u, 135u, 190000ULL, 10000, 10000, 800u, 480u, &ox, &oy);
    assert(ox == 290u && oy == 135u);
    /* raw != last reversing rightward (against leftward chord) -> clamped to emit. */
    oc_rs_finger_up(&f, 315u, 155u, 190000ULL, 10000, 10000, 800u, 480u, &ox, &oy);
    assert(ox == 300u && oy == 140u);

    /* 6. Long hold (>60ms) re-anchors cleanly without velocity spike. */
    assert(oc_rs_finger_move(&f, 310u, 150u, 260000ULL) == 1);
    assert(f.count == 1u && f.vx_q12 == 0 && f.vy_q12 == 0 && f.dirty == 1u);

    /* 7. 60 Hz PLL: now_us == 0 first frame, outlier gating, base >= min_us, 32-bit wrap, reset wrap. */
    oc_rs_pll_t pll;
    memset(&pll, 0, sizeof(pll));
    assert(oc_rs_pll_is_locked(&pll) == 0);
    /* Unlocked fallback paces at true 60 Hz (now_us + 16667), never adding min_gap_us. */
    assert(oc_rs_pll_next_tick_us(&pll, 50000ULL, 6000ULL, 12000u) == 50000ULL + OC_RS_FRAME_US);
    oc_rs_pll_observe_frame(&pll, 0ULL);
    assert(oc_rs_pll_is_locked(&pll) == 0);
    oc_rs_pll_observe_frame(&pll, 16667ULL);
    assert(oc_rs_pll_is_locked(&pll) == 1);
    /* base >= min_us branch: anchor=16667, phase=12000 -> base=28667 >= now+6000=20000. */
    assert(oc_rs_pll_next_tick_us(&pll, 14000ULL, 6000ULL, 12000u) == 28667ULL);

    /* Reset wraparound across 0xfffffffe -> 0x00000000 never collides with unlocked sentinel. */
    pll.reset_gen = 0xfffffffeu;
    oc_rs_pll_observe_frame(&pll, 500000ULL);
    oc_rs_pll_observe_frame(&pll, 516667ULL);
    assert(oc_rs_pll_is_locked(&pll) == 1 && pll.locked_gen == 0xffffffffu);
    oc_rs_pll_reset(&pll);
    assert(pll.reset_gen == 0u && oc_rs_pll_is_locked(&pll) == 0);
    oc_rs_pll_observe_frame(&pll, 1000000ULL);
    assert(oc_rs_pll_is_locked(&pll) == 0);
    /* Burst (<14ms) and stall (>19ms) must NOT lock PLL. */
    oc_rs_pll_observe_frame(&pll, 1005000ULL);
    assert(oc_rs_pll_is_locked(&pll) == 0);
    oc_rs_pll_observe_frame(&pll, 1050000ULL);
    assert(oc_rs_pll_is_locked(&pll) == 0);
    /* Clean 16.667ms frame locks PLL. */
    oc_rs_pll_observe_frame(&pll, 1066667ULL);
    assert(oc_rs_pll_is_locked(&pll) == 1);
    uint64_t next_tick = oc_rs_pll_next_tick_us(&pll, 1064000ULL, 6000ULL, 12000u);
    assert(next_tick == 1066667ULL + 12000ULL);
    /* 32-bit anchor_lo wraparound (~71.58 min uptime). */
    oc_rs_pll_reset(&pll);
    oc_rs_pll_observe_frame(&pll, 0x00000000fffff000ULL);
    oc_rs_pll_observe_frame(&pll, 0x000000010000311bULL); /* +16667 us across 2^32 boundary */
    assert(oc_rs_pll_is_locked(&pll) == 1);
    uint64_t wrap_tick = oc_rs_pll_next_tick_us(&pll, 0x0000000100002890ULL, 6000ULL, 12000u);
    assert(wrap_tick == 0x000000010000311bULL + 12000ULL);

    printf("resample_math passed\n");
}

static void register_hd_mt_device(void *dev) {
    /* MT descriptor with Generic Desktop X Logical Maximum = 1024 (0x0400), Y = 608 (0x0260). */
    static const uint8_t hd_desc[] = {
        0x05,0x0d, 0x09,0x04, 0xa1,0x01,
        0x05,0x0d, 0x09,0x22, 0xa1,0x02,
        0x09,0x38, 0x09,0x33, 0x15,0x00, 0x25,0x01, 0x75,0x08, 0x95,0x02, 0x81,0x02,
        0x05,0x01, 0x09,0x30, 0x26,0x00,0x04, 0x75,0x10, 0x95,0x01, 0x81,0x02,
        0x09,0x31, 0x26,0x60,0x02, 0x75,0x10, 0x95,0x01, 0x81,0x02,
        0xc0, 0xc0
    };
    struct MockCFData cf_hd = { MOCK_CFDATA_TYPE, hd_desc, (long)sizeof(hd_desc) };
    assert(g_sym_set_prop(dev, (void *)0xB009, NULL, &cf_hd) == 0);
}

static void run_resample_live(const char *diag_path, const char *diag_tmp) {
    run_resample_math();
    g_sym_set_resample(1, 10000, 12000u, 10000);
    set_send_mode(0, 1); /* auto-complete */

    /* Phase A: HD 1024x608 descriptor parses Logical Maximum dynamically (no 800x480 clamping). */
    void *hd_dev = (void *)0xA10A;
    register_hd_mt_device(hd_dev);
    reset_counts();
    uint8_t hd_dn[12] = { 0, 1, 0x84, 0x03, 0x12, 0x02, 1, 0, 0, 0, 0, 0 }; /* (900, 530) */
    assert(g_sym_post(hd_dev, hd_dn, 12) == 0);
    usleep(18000);
    uint8_t hd_m1[12] = { 0, 1, 0x98, 0x03, 0x1c, 0x02, 1, 0, 0, 0, 0, 0 }; /* (920, 540) */
    assert(g_sym_post(hd_dev, hd_m1, 12) == 0);
    usleep(18000);
    uint8_t hd_m2[12] = { 0, 1, 0xb6, 0x03, 0x26, 0x02, 1, 0, 0, 0, 0, 0 }; /* (950, 550) */
    assert(g_sym_post(hd_dev, hd_m2, 12) == 0);
    /* Bounded poll so TSan/CI scheduler jitter cannot flake before resampler flushes (950, 550). */
    uint16_t max_hd_x = 0u, max_hd_y = 0u;
    for (int tries = 0; tries < 100; ++tries) {
        pthread_mutex_lock(&g_m);
        max_hd_x = 0u;
        max_hd_y = 0u;
        for (int i = 0; i < g_nposted; ++i) {
            uint16_t x = (uint16_t)((uint16_t)g_posted[i].data[2] | ((uint16_t)g_posted[i].data[3] << 8));
            uint16_t y = (uint16_t)((uint16_t)g_posted[i].data[4] | ((uint16_t)g_posted[i].data[5] << 8));
            if (x > max_hd_x) max_hd_x = x;
            if (y > max_hd_y) max_hd_y = y;
        }
        int n_now = g_nposted;
        pthread_mutex_unlock(&g_m);
        if (n_now >= 3 && max_hd_x >= 950u && max_hd_y >= 550u) break;
        usleep(5000);
    }
    assert(get_nposted() >= 3);
    assert(max_hd_x >= 950u && max_hd_x <= 1024u);
    assert(max_hd_y >= 550u && max_hd_y <= 608u);
    uint8_t hd_up[12] = { 0, 0, 0xb6, 0x03, 0x26, 0x02, 1, 0, 0, 0, 0, 0 };
    assert(g_sym_post(hd_dev, hd_up, 12) == 0);

    /* Phase B: Concurrent TSan stress (video PLL + SetDelegate + SocketWriteData vs HID/resampler). */
    pthread_t worker;
    assert(pthread_create(&worker, NULL, concurrent_pll_acvo_worker, NULL) == 0);
    for (int k = 0; k < 5; ++k) {
        uint8_t d[12] = { 0, 1, (uint8_t)(100 + k * 5), 0, 100, 0, 1, 0, 0, 0, 0, 0 };
        assert(g_sym_post(hd_dev, d, 12) == 0);
        usleep(4000);
        uint8_t m[12] = { 0, 1, (uint8_t)(120 + k * 5), 0, 100, 0, 1, 0, 0, 0, 0, 0 };
        assert(g_sym_post(hd_dev, m, 12) == 0);
        usleep(4000);
        uint8_t u[12] = { 0, 0, (uint8_t)(120 + k * 5), 0, 100, 0, 1, 0, 0, 0, 0, 0 };
        assert(g_sym_post(hd_dev, u, 12) == 0);
    }
    assert(pthread_join(worker, NULL) == 0);

    /* Phase 1: Register 800x480 MT device, wait deterministically for SetDelegate gen=4,
     * lock 60 Hz PLL, and run 50 Hz -> 60 Hz 2-finger drag. */
    void *mt_dev = (void *)0xA109;
    register_mt_device(mt_dev);
    g_sym_set_del(g_session_ptr, (const void *)0xD090);
    reset_counts();
    set_send_mode(0, 1); /* auto-complete */
    char buf[768];
    /* Phase B invoked SetDelegate 3 times (i=12,25,38) + 1 here -> gen == 4u deterministically. */
    wait_diag_kv(diag_path, diag_tmp, "gen", 4u, 1000, buf, sizeof(buf));
    uint32_t up_base = must_diag_u32(buf, "up");

    /* Feed real-time ~15 ms video frames (4 ms slack below 19 ms PLL gate) to lock the 60 Hz PLL. */
    uint8_t frame[16] = { 0x67 };
    for (int i = 0; i < 8; ++i) {
        assert(g_sym_screen_process((void *)0x1111, frame, sizeof(frame), (uint64_t)(i + 1),
                                    NULL, NULL, NULL) == 0);
        usleep(15000);
    }

    uint8_t f2_down[12] = { 0, 1, 100, 0, 100, 0, 1, 1, 200, 0, 200, 0 };
    assert(g_sym_post(mt_dev, f2_down, 12) == 0);
    assert(get_nposted() == 1);

    for (int i = 1; i <= 6; ++i) {
        usleep(18000);
        uint16_t x0 = (uint16_t)(100 + i * 20);
        uint16_t x1 = (uint16_t)(200 + i * 20);
        uint8_t mv[12] = {
            0, 1, (uint8_t)(x0 & 0xffu), (uint8_t)(x0 >> 8), 100, 0,
            1, 1, (uint8_t)(x1 & 0xffu), (uint8_t)(x1 >> 8), 200, 0
        };
        assert(g_sym_post(mt_dev, mv, 12) == 0);
    }
    usleep(40000); /* allow final resting point to settle and resampler_main to park cleanly */
    int n_after_drag = get_nposted();
    assert(n_after_drag >= 5);

    /* Check monotonic x0 across emitted 2-finger reports and exact final resting flush (220). */
    pthread_mutex_lock(&g_m);
    uint16_t prev_x0 = 0u;
    for (int i = 0; i < n_after_drag; ++i) {
        assert(g_posted[i].len == 12);
        uint16_t x0 = (uint16_t)((uint16_t)g_posted[i].data[2] | ((uint16_t)g_posted[i].data[3] << 8));
        assert(x0 >= prev_x0);
        prev_x0 = x0;
    }
    assert(prev_x0 >= 220u);
    pthread_mutex_unlock(&g_m);

    /* Phase 1b: 2 -> 1 5B slot shift (Finger 0 lifts, Finger 1 at x=320,y=200 shifts to slot 0).
     * Must NOT inject a cross-finger velocity spike from slot 0 (220,100) -> (320,200)! */
    reset_counts();
    uint8_t f1_shift[5] = { 1, 68, 1, 200, 0 }; /* x=324, y=200 (near Finger 1 at 320,200) */
    assert(g_sym_post(mt_dev, f1_shift, 5) == 0);
    assert(get_nposted() == 1);
    usleep(18000);
    uint8_t f1_next[5] = { 1, 72, 1, 200, 0 }; /* x=328, y=200 (+4 px only) */
    assert(g_sym_post(mt_dev, f1_next, 5) == 0);
    usleep(40000);
    pthread_mutex_lock(&g_m);
    for (int i = 0; i < g_nposted; ++i) {
        uint16_t x0 = (uint16_t)((uint16_t)g_posted[i].data[2] | ((uint16_t)g_posted[i].data[3] << 8));
        assert(x0 >= 320u && x0 <= 345u); /* no +100px bogus extrapolation spike! */
    }
    pthread_mutex_unlock(&g_m);
    uint8_t f1_up[5] = { 0, 72, 1, 200, 0 };
    assert(g_sym_post(mt_dev, f1_up, 5) == 0);

    /* Phase 2: Hold an in-flight command across >30 ms (exceeding 23 ms streaming cutoff) so
     * both rs_skif >= 1 AND drag-and-hold dirty final-position flush are verified cleanly.
     * Starting from UP ensures resampler_main is parked -> zero race with set_send_mode/reset_counts! */
    set_send_mode(0, 0); /* hold completions */
    reset_counts();
    uint8_t d2[12] = { 0, 1, 100, 0, 100, 0, 1, 1, 200, 0, 200, 0 };
    assert(g_sym_post(mt_dev, d2, 12) == 0); /* DOWN #0, leaves g_inflight == 1 */
    wait_posted_and_comps(1, 1, 500);
    /* Send start_move while g_inflight == 1 after >40 ms dwell (re-anchors with count=1, dirty=1). */
    usleep(45000);
    uint8_t m_busy[12] = { 0, 1, 130, 0, 100, 0, 1, 1, 230, 0, 200, 0 };
    assert(g_sym_post(mt_dev, m_busy, 12) == 0);
    assert(get_nposted() == 1);
    complete_one(0, 0); /* drain inflight -> resampler_main wakes immediately and flushes (130,230)! */
    wait_posted_and_comps(2, 2, 500);
    pthread_mutex_lock(&g_m);
    uint16_t flushed_x0 = (uint16_t)((uint16_t)g_posted[1].data[2] | ((uint16_t)g_posted[1].data[3] << 8));
    assert(flushed_x0 == 130u);
    pthread_mutex_unlock(&g_m);

    /* Now keep g_inflight == 1 (comp #1 held) across 30 ms of moves -> triggers rs_skif >= 1,
     * then wait 30 ms (> 23 ms cutoff) before completing #1 -> dirty resting coordinate 160 MUST flush! */
    for (int j = 1; j <= 3; ++j) {
        usleep(10000);
        uint16_t x0 = (uint16_t)(130 + j * 10);
        uint16_t x1 = (uint16_t)(230 + j * 10);
        uint8_t mvj[12] = {
            0, 1, (uint8_t)(x0 & 0xffu), (uint8_t)(x0 >> 8), 100, 0,
            1, 1, (uint8_t)(x1 & 0xffu), (uint8_t)(x1 >> 8), 200, 0
        };
        assert(g_sym_post(mt_dev, mvj, 12) == 0);
    }
    usleep(30000); /* > 23 ms streaming cutoff! */
    assert(get_nposted() == 2);
    complete_one(1, 0);
    wait_posted_and_comps(3, 3, 500);
    pthread_mutex_lock(&g_m);
    uint16_t rest_x0 = (uint16_t)((uint16_t)g_posted[2].data[2] | ((uint16_t)g_posted[2].data[3] << 8));
    assert(rest_x0 == 160u); /* drag-and-hold final resting coordinate preserved! */
    pthread_mutex_unlock(&g_m);
    complete_one(2, 0);

    /* Phase 3: 12B 2 -> 1 transition lifts slot 1 cleanly, then final UP after >260 ms debounce margin. */
    set_send_mode(0, 1);
    uint8_t lift_s1[12] = { 0, 1, 160, 0, 100, 0, 1, 0, 4, 1, 200, 0 }; /* slot 1 lifts at x=260 */
    assert(g_sym_post(mt_dev, lift_s1, 12) == 0);
    usleep(270000); /* clear OC_TOUCH_DIAG_UP_DEBOUNCE_MS (250 ms) with ample CI/TSan margin */
    uint8_t f2_up[12] = { 0, 0, 160, 0, 100, 0, 1, 0, 4, 1, 200, 0 };
    assert(g_sym_post(mt_dev, f2_up, 12) == 0);

    wait_diag_kv(diag_path, diag_tmp, "up", up_base + 2u, 1000, buf, sizeof(buf));
    assert(must_diag_u32(buf, "rs_on") == 1u);
    assert(must_diag_u32(buf, "pll") == 1u);
    assert(must_diag_u32(buf, "rs_emit") >= 3u);
    assert(must_diag_u32(buf, "rs_skif") >= 1u);
    assert(must_diag_u32(buf, "gap_max") >= 10u);
    assert(must_diag_u32(buf, "in") == 0u);

    /* Phase 3b: Immediate send error (rc == -6700) must NOT busy-spin resampler_main! */
    set_send_mode(-6700, 0);
    reset_counts();
    uint8_t err_dn[12] = { 0, 1, 100, 0, 100, 0, 1, 0, 0, 0, 0, 0 };
    uint8_t err_m1[12] = { 0, 1, 130, 0, 100, 0, 1, 0, 0, 0, 0, 0 };
    uint8_t err_m2[12] = { 0, 1, 160, 0, 100, 0, 1, 0, 0, 0, 0, 0 };
    assert(g_sym_post(mt_dev, err_dn, 12) == -6700);
    usleep(18000);
    assert(g_sym_post(mt_dev, err_m1, 12) == -6700); /* start_move fails -> must NOT spin */
    usleep(18000);
    assert(g_sym_post(mt_dev, err_m2, 12) == 0); /* streaming tick fails once -> parks cleanly */
    usleep(60000);
    /* Bounded calls: err_dn + err_m1 + at most 1-2 paced ticks (zero tight spin!). */
    assert(get_nposted() <= 4);
    set_send_mode(0, 1);
    usleep(270000); /* clear OC_TOUCH_DIAG_UP_DEBOUNCE_MS (250 ms) */
    uint8_t err_up[12] = { 0, 0, 160, 0, 100, 0, 1, 0, 0, 0, 0, 0 };
    assert(g_sym_post(mt_dev, err_up, 12) == 0);
    wait_diag_kv(diag_path, diag_tmp, "up", up_base + 3u, 1000, buf, sizeof(buf));
    g_sym_set_resample(0, 10000, 12000u, 10000);

    printf("resample_live passed\n");
}

static void run_touch_ac_vo(const char *diag_path, const char *diag_tmp) {
    void *st_dev = (void *)0xA110;
    int ioc = 1;
    void *iov = (void *)0x1234;

    pthread_mutex_lock(&g_m);
    for (int i = 0; i < 64; ++i) g_tos_rc_by_fd[i] = 0;
    g_tos_rc_by_fd[10] = 0;  /* ineligible (e.g. loopback / port 7000 / video DSCP) -> cached */
    g_tos_rc_by_fd[11] = 1;  /* eligible CarPlay HID command socket -> tags 0xC0 & cached */
    g_tos_rc_by_fd[12] = 2;  /* unseen already-tagged 0xC0 -> NOT cached (avoids old-fd reuse) */
    g_tos_rc_by_fd[13] = -1; /* syscall error -> NOT cached */
    g_tos_calls = 0;
    g_swd_calls = 0;
    g_swd_rc = 0;
    pthread_mutex_unlock(&g_m);

    /* 1. Before HIDDeviceSetProperty (g_touch_dev == NULL): never attempts tagging. */
    assert(g_sym_socket_write_data(11, iov, &ioc) == 0);
    pthread_mutex_lock(&g_m);
    assert(g_tos_calls == 0 && g_swd_calls == 1);
    pthread_mutex_unlock(&g_m);

    /* 2. Register touchscreen -> flusher starts with vo=0. */
    register_st_device(st_dev);
    char buf[768];
    wait_diag_kv(diag_path, diag_tmp, "mt", 0u, 1000, buf, sizeof(buf));
    assert(must_diag_u32(buf, "vo") == 0u);

    /* Zero io_count or negative fd: skipped cleanly. */
    int zero_ioc = 0;
    assert(g_sym_socket_write_data(11, iov, &zero_ioc) == 0);
    assert(g_sym_socket_write_data(-1, iov, &ioc) == 0);
    pthread_mutex_lock(&g_m);
    assert(g_tos_calls == 0);
    pthread_mutex_unlock(&g_m);

    /* 3. Ineligible fd 10 (cached on first miss -> 2nd write skips syscall) and error fd 13 (not cached). */
    assert(g_sym_socket_write_data(10, iov, &ioc) == 0);
    assert(g_sym_socket_write_data(10, iov, &ioc) == 0);
    assert(g_sym_socket_write_data(13, iov, &ioc) == 0);
    assert(g_sym_socket_write_data(13, iov, &ioc) == 0);
    pthread_mutex_lock(&g_m);
    assert(g_tos_calls == 3 && g_tos_last_fd == 13);
    pthread_mutex_unlock(&g_m);

    /* 4. Eligible fd 11: tagged once (vo=1) and cached -> next 5 writes skip syscall! */
    assert(g_sym_socket_write_data(11, iov, &ioc) == 0);
    wait_diag_kv(diag_path, diag_tmp, "vo", 1u, 1000, buf, sizeof(buf));
    for (int i = 0; i < 5; ++i) {
        assert(g_sym_socket_write_data(11, iov, &ioc) == 0);
    }
    pthread_mutex_lock(&g_m);
    assert(g_tos_calls == 4 && g_tos_last_fd == 11);
    pthread_mutex_unlock(&g_m);

    /* 5. Unseen already-tagged fd 12 does NOT increment vo and does NOT evict fd 11 from cache. */
    assert(g_sym_socket_write_data(12, iov, &ioc) == 0);
    assert(g_sym_socket_write_data(11, iov, &ioc) == 0);
    pthread_mutex_lock(&g_m);
    assert(g_tos_calls == 5 && g_tos_last_fd == 12);
    pthread_mutex_unlock(&g_m);

    /* 6. Normal non-blocking EAGAIN (11) must NOT evict cache; real SocketWriteData errors
     * (-6722 kTimeoutErr / -1) evict ONLY the failed fd (leaving fd 10 cached!). */
    pthread_mutex_lock(&g_m);
    g_swd_rc = 11; /* EAGAIN */
    pthread_mutex_unlock(&g_m);
    assert(g_sym_socket_write_data(11, iov, &ioc) == 11);
    pthread_mutex_lock(&g_m);
    g_swd_rc = 0;
    pthread_mutex_unlock(&g_m);
    assert(g_sym_socket_write_data(11, iov, &ioc) == 0); /* still cached! */
    pthread_mutex_lock(&g_m);
    assert(g_tos_calls == 5);
    g_swd_rc = -6722; /* CoreUtils kTimeoutErr on fd 11 -> evicts ONLY fd 11 */
    pthread_mutex_unlock(&g_m);
    assert(g_sym_socket_write_data(11, iov, &ioc) == -6722);
    pthread_mutex_lock(&g_m);
    g_swd_rc = 0;
    pthread_mutex_unlock(&g_m);
    assert(g_sym_socket_write_data(10, iov, &ioc) == 0); /* fd 10 MUST remain cached! */
    assert(g_sym_socket_write_data(11, iov, &ioc) == 0); /* fd 11 evicted -> re-tags (vo=2) */
    pthread_mutex_lock(&g_m);
    assert(g_tos_calls == 6 && g_tos_last_fd == 11);
    pthread_mutex_unlock(&g_m);

    /* 7. Reconnect (SetDelegate) resets cache; trailing old fd 12 (rc==2) must NOT poison reuse
     * of fd 12 as a fresh IP_TOS==0 socket -> re-tags (vo=3), flushed cleanly on dereg (gen=2). */
    g_sym_set_del(g_session_ptr, (const void *)0xD091);
    assert(g_sym_socket_write_data(12, iov, &ioc) == 0); /* trailing old fd (rc==2), NOT cached */
    pthread_mutex_lock(&g_m);
    g_tos_rc_by_fd[12] = 1; /* new session reuses fd 12 with IP_TOS==0 */
    pthread_mutex_unlock(&g_m);
    assert(g_sym_socket_write_data(12, iov, &ioc) == 0); /* MUST tag -> vo=3! */

    /* 8. HIDDeregisterDevice flushes diag (gen=2) strictly after vo=3 is atomic-stored, then stops tagging. */
    assert(g_sym_dereg(st_dev) == 0);
    wait_diag_kv(diag_path, diag_tmp, "gen", 2u, 1000, buf, sizeof(buf));
    assert(must_diag_u32(buf, "vo") == 3u);
    assert(g_sym_socket_write_data(11, iov, &ioc) == 0);
    pthread_mutex_lock(&g_m);
    assert(g_tos_calls == 8);
    pthread_mutex_unlock(&g_m);

    printf("touch_ac_vo passed\n");
}

int main(int argc, char **argv) {
    assert(argc == 2 || argc == 4 || argc == 5);
    void *so = dlopen(argv[1], RTLD_NOW | RTLD_LOCAL);
    assert(so != NULL);

    g_sym_set_prop = (hid_set_prop_fn)dlsym(so, "HIDDeviceSetProperty");
    g_sym_dereg = (hid_deregister_fn)dlsym(so, "HIDDeregisterDevice");
    g_sym_post = (hid_post_report_fn)dlsym(so, "HIDDevicePostReport");
    g_sym_send_cmd = (ap_send_cmd_fn)dlsym(so, "AirPlayReceiverSessionSendCommand");
    g_sym_set_del = (ap_set_delegate_fn)dlsym(so, "AirPlayReceiverSessionSetDelegate");
    g_sym_socket_read_data = (socket_read_data_fn)dlsym(so, "SocketReadData");
    g_sym_socket_write_data = (socket_write_data_fn)dlsym(so, "SocketWriteData");
    g_sym_socket_transport_read = (socket_transport_read_fn)dlsym(so, "SocketTransportRead");
    g_sym_netsocket_read_internal = (netsocket_read_internal_fn)dlsym(so, "NetSocket_ReadInternal");
    g_sym_screen_process = (screen_stream_process_data_fn)dlsym(so, "ScreenStreamProcessData");
    g_sym_format_max = (format_max_fn)dlsym(so, "oc_test_carplay_touch_format_max");
    g_sym_set_resample = (set_resample_fn)dlsym(so, "oc_test_carplay_touch_set_resample");
    assert(g_sym_set_prop && g_sym_dereg && g_sym_post && g_sym_send_cmd && g_sym_set_del &&
           g_sym_socket_read_data && g_sym_socket_write_data && g_sym_socket_transport_read &&
           g_sym_netsocket_read_internal &&
           g_sym_screen_process && g_sym_format_max && g_sym_set_resample);

    if (argc == 5 && strcmp(argv[4], "all") != 0) {
        if (strcmp(argv[4], "move_gap") == 0) {
            run_move_gap(argv[2], argv[3]);
            return 0;
        }
        if (strcmp(argv[4], "overflow_done") == 0) {
            run_overflow_done(argv[2], argv[3]);
            return 0;
        }
        if (strcmp(argv[4], "live_stall") == 0) {
            run_live_stall(argv[2], argv[3]);
            return 0;
        }
        if (strcmp(argv[4], "sustained_drag") == 0) {
            run_sustained_drag(argv[2], argv[3]);
            return 0;
        }
        if (strcmp(argv[4], "rtt1_separation") == 0) {
            run_rtt1_separation(argv[2], argv[3]);
            return 0;
        }
        if (strcmp(argv[4], "idle_dedup") == 0) {
            run_idle_dedup(argv[2], argv[3]);
            return 0;
        }
        if (strcmp(argv[4], "tcp_quickack") == 0) {
            run_tcp_quickack(argv[2], argv[3]);
            return 0;
        }
        if (strcmp(argv[4], "video_preinit") == 0) {
            run_video_preinit(argv[2], argv[3]);
            return 0;
        }
        if (strcmp(argv[4], "video_pacing") == 0) {
            run_video_pacing(argv[2], argv[3]);
            return 0;
        }
        if (strcmp(argv[4], "resample_math") == 0) {
            run_resample_math();
            return 0;
        }
        if (strcmp(argv[4], "resample_live") == 0) {
            run_resample_live(argv[2], argv[3]);
            return 0;
        }
        if (strcmp(argv[4], "touch_ac_vo") == 0) {
            run_touch_ac_vo(argv[2], argv[3]);
            return 0;
        }
        assert(0 && "unknown scenario mode");
    }

    assert_diag_max_len_fits();

    void *knob_dev = (void *)0xA001;
    void *pad_dev = (void *)0xA002;
    void *touch_dev = (void *)0xA003;
    void *prop_key = (void *)0xB001;

    /* 1. Register knob (05 01) and touchpad (05 0D 09 05) — must NOT be classified as touchscreen */
    static const uint8_t knob_desc[16] = {
        0x05,0x01,0x09,0x06,0xa1,0x01,0x05,0x07,0x19,0x00,0x29,0x01,0x75,0x08,0x95,0x01
    };
    static const uint8_t pad_desc[16] = {
        0x05,0x0d,0x09,0x05,0xa1,0x01,0x05,0x0d,0x09,0x22,0xa1,0x02,0x05,0x0d,0x09,0x33
    };
    struct MockCFData cf_knob = { MOCK_CFDATA_TYPE, knob_desc, sizeof(knob_desc) };
    struct MockCFData cf_pad = { MOCK_CFDATA_TYPE, pad_desc, sizeof(pad_desc) };
    assert(g_sym_set_prop(knob_dev, prop_key, NULL, &cf_knob) == 0);
    assert(g_sym_set_prop(pad_dev, prop_key, NULL, &cf_pad) == 0);

    uint8_t krep[2] = { 0x01, 0x02 };
    set_send_mode(0, 0);
    assert(g_sym_post(knob_dev, krep, 2) == 0);
    assert(get_nposted() == 1 && g_posted[0].dev == knob_dev && g_posted[0].len == 2);
    assert(get_ncomps() == 0); /* non-touch never attaches touch completion! */

    /* Non-touch AirPlayReceiverSessionSendCommand preserves caller completion */
    set_send_mode(0, 1);
    assert(g_sym_send_cmd(g_session_ptr, (void *)0x3000, dummy_non_touch_done, (void *)0xCAFE) == 0);
    assert(g_non_touch_done_preserved == 1);

    /* 2. Register multi-touch touchscreen (05 0D 09 04 ... 09 38 under Usage Page 0x0D) */
    static const uint8_t mt_desc[24] = {
        0x05,0x0d,0x09,0x04,0xa1,0x01,0x05,0x0d,0x09,0x22,0xa1,0x02,
        0x05,0x0d,0x09,0x38,0x75,0x08,0x95,0x01,0x81,0x02,0x09,0x33
    };
    struct MockCFData cf_mt = { MOCK_CFDATA_TYPE, mt_desc, sizeof(mt_desc) };
    assert(g_sym_set_prop(touch_dev, prop_key, NULL, &cf_mt) == 0);
    g_sym_set_del(g_session_ptr, (const void *)0xD001);
    assert(g_set_del_calls == 1);

    /* 3. Stock carplayd 1-finger 5B report -> expanded to 12B MT report with buf[6]=1 */
    reset_counts();
    set_send_mode(0, 0);
    uint8_t f1_down[5] = { 1, 100, 0, 200, 0 };
    assert(g_sym_post(touch_dev, f1_down, 5) == 0);
    assert(get_nposted() == 1 && get_ncomps() == 1);
    assert(g_posted[0].len == 12 && g_posted[0].data[0] == 0 && g_posted[0].data[1] == 1 &&
           g_posted[0].data[2] == 100 && g_posted[0].data[4] == 200 && g_posted[0].data[6] == 1);

    /* 4. Busy pure MOVEs coalesce to latest, and 200 OK completion auto-flushes held MOVE! */
    uint8_t f1_m1[5] = { 1, 120, 0, 200, 0 };
    uint8_t f1_m2[5] = { 1, 140, 0, 200, 0 };
    assert(g_sym_post(touch_dev, f1_m1, 5) == 0);
    assert(g_sym_post(touch_dev, f1_m2, 5) == 0);
    assert(get_nposted() == 1); /* coalesced while DOWN is in flight */

    /* Complete DOWN on a separate thread (simulating libAirPlay httpQueue) -> flusher wakes! */
    pthread_t ct;
    struct CompThreadArg cta = { 0, 0 };
    assert(pthread_create(&ct, NULL, complete_thread, &cta) == 0);
    assert(pthread_join(ct, NULL) == 0);
    wait_posted_and_comps(2, 2, 500);
    assert(g_posted[1].len == 12 && g_posted[1].data[2] == 140 && g_posted[1].data[6] == 1);

    /* 5. Transitions (pinch 1 -> 3 -> 1 -> 0) flush pending MOVE strictly BEFORE transition */
    uint8_t f1_m3[5] = { 1, 150, 0, 200, 0 };
    assert(g_sym_post(touch_dev, f1_m3, 5) == 0); /* coalesced while f1_m2 is in flight */
    assert(get_nposted() == 2);
    uint8_t f2_down[12] = { 0, 1, 150, 0, 200, 0, 1, 1, 44, 1, 200, 0 }; /* x1=300 */
    assert(g_sym_post(touch_dev, f2_down, 12) == 0); /* flushes 150 THEN sends 2-finger */
    assert(get_nposted() == 4);
    assert(g_posted[2].data[1] == 1 && g_posted[2].data[7] == 0 && g_posted[2].data[2] == 150);
    assert(g_posted[3].data[1] == 1 && g_posted[3].data[7] == 1 && g_posted[3].data[8] == 44);
    uint8_t f1_up[5] = { 0, 150, 0, 200, 0 };
    assert(g_sym_post(touch_dev, f1_up, 5) == 0);
    assert(get_nposted() == 5 && g_posted[4].data[1] == 0 && g_posted[4].data[7] == 0);

    /* Drain remaining completions */
    int total_c = get_ncomps();
    for (int i = 1; i < total_c; ++i) complete_one(i, 0);

    /* 6. Immediate AirPlayReceiverSessionSendCommand error decrements inflight back (no wedge) */
    reset_counts();
    set_send_mode(-6700, 0);
    assert(g_sym_post(touch_dev, f1_down, 5) == -6700);
    set_send_mode(0, 0);
    /* Subsequent pure MOVE must NOT think link is stuck busy (g_inflight == 0)! */
    assert(g_sym_post(touch_dev, f1_m1, 5) == 0);
    assert(get_nposted() == 2 && get_ncomps() == 1);

    /* 7. Disconnect error (status != 0) drops stale pending move without flushing */
    assert(g_sym_post(touch_dev, f1_m2, 5) == 0); /* coalesced */
    assert(get_nposted() == 2);
    complete_one(0, -6722); /* socket closed */
    usleep(30000);
    assert(get_nposted() == 2); /* must NOT flush onto dead socket! */

    /* 8. Same-pointer reconnect bumps generation; late old-session completion is ignored */
    reset_counts();
    assert(g_sym_post(touch_dev, f1_down, 5) == 0); /* gen N, comp[0] */
    assert(g_sym_post(touch_dev, f1_m1, 5) == 0);   /* pending on gen N */
    g_sym_set_del(g_session_ptr, (const void *)0xD002); /* reconnect same ptr -> gen N+1! */
    uint8_t s2_down[5] = { 1, 77, 0, 88, 0 };
    assert(g_sym_post(touch_dev, s2_down, 5) == 0); /* gen N+1, comp[1], inflight=1 */
    uint8_t s2_move[5] = { 1, 88, 0, 88, 0 };
    assert(g_sym_post(touch_dev, s2_move, 5) == 0); /* coalesced on gen N+1 */
    assert(get_nposted() == 2);
    /* Stale gen N completion arrives late -> MUST NOT decrement gen N+1 inflight or flush! */
    complete_one(0, 0);
    usleep(30000);
    assert(get_nposted() == 2);
    /* Real gen N+1 completion arrives -> auto-flushes s2_move (x=88)! */
    complete_one(1, 0);
    wait_posted_and_comps(3, 3, 500);
    assert(g_posted[2].data[2] == 88);
    complete_one(2, 0);

    /* 9. HIDDeregisterDevice clears touchscreen tracking; subsequent posts passthrough */
    assert(g_sym_dereg(touch_dev) == 0 && g_dereg_calls == 1);
    reset_counts();
    assert(g_sym_post(touch_dev, f1_down, 5) == 0);
    assert(get_nposted() == 1 && g_posted[0].len == 5 && get_ncomps() == 0);

    /* 10. Single-touch 5B descriptor with false-positive 09 38 bytes (data payload + Usage Page 0x01 Wheel)
     *     MUST still be classified as single-touch (5B), coalesce, and auto-flush cleanly. */
    static const uint8_t st_tricky_desc[32] = {
        0x05,0x0d, 0x09,0x04, 0xa1,0x01,             /* Digitizers, Touch Screen, App Collection */
        0x05,0x0d, 0x09,0x22, 0xa1,0x02,             /* Digitizers, Finger, Logical Collection */
        0x09,0x33, 0x15,0x00, 0x25,0x01,             /* Touch, Logical Min 0, Max 1 */
        0x05,0x01, 0x09,0x38,                        /* Generic Desktop (0x01) Usage 0x38 (Wheel!) */
        0x26,0x09,0x38,                              /* Logical Max = 0x3809 (payload bytes 09 38!) */
        0x75,0x08, 0x95,0x01, 0x81,0x02, 0xc0
    };
    struct MockCFData cf_st = { MOCK_CFDATA_TYPE, st_tricky_desc, sizeof(st_tricky_desc) };
    void *st_dev = (void *)0xA004;
    assert(g_sym_set_prop(st_dev, prop_key, NULL, &cf_st) == 0);
    reset_counts();
    uint8_t st1[5] = { 1, 55, 0, 66, 0 };
    uint8_t st2[5] = { 1, 77, 0, 88, 0 };
    uint8_t st3[5] = { 1, 99, 0, 88, 0 };
    assert(g_sym_post(st_dev, st1, 5) == 0);
    assert(g_sym_post(st_dev, st2, 5) == 0);
    assert(g_sym_post(st_dev, st3, 5) == 0);
    assert(get_nposted() == 1 && g_posted[0].len == 5 && g_posted[0].data[1] == 55);
    complete_one(0, 0);
    wait_posted_and_comps(2, 2, 500);
    assert(g_posted[1].len == 5 && g_posted[1].data[1] == 99);
    complete_one(1, 0);
    /* End Group 10 cleanly with finger UP and drain. */
    uint8_t st_up[5] = { 0, 99, 0, 88, 0 };
    assert(g_sym_post(st_dev, st_up, 5) == 0);
    wait_posted_and_comps(3, 3, 500);
    complete_one(2, 0);

    /* 11. 19 peak in-flight transitions (within 64-slot g_send_ts capacity; >64 overflow is
     *     covered by run_overflow_done) + error-completion separation + settled diag write.
     *     Verifies all 19 in-flight transitions fit in g_send_ts (done=31, rtt_cnt=31) and
     *     that status != 0 completions increment derr without polluting done/RTT. */
    reset_counts();
    for (int i = 0; i < 9; ++i) {
        assert(g_sym_post(st_dev, st1, 5) == 0);
        assert(g_sym_post(st_dev, st_up, 5) == 0);
    }
    assert(get_nposted() == 18 && get_ncomps() == 18);
    /* Complete #0 while 17 remain in flight, then enqueue #18 (DOWN) and #19 (UP) for
     * peak 19 in flight (all fitting in the 64-slot g_send_ts ring). */
    complete_one(0, 0);
    assert(g_sym_post(st_dev, st1, 5) == 0);
    assert(g_sym_post(st_dev, st_up, 5) == 0);
    assert(get_nposted() == 20 && get_ncomps() == 20);
    for (int i = 1; i < 18; ++i) complete_one(i, 0);
    complete_one(18, -6722);
    complete_one(19, 0);
    if (argc >= 4) {
        char pre_buf[768];
        wait_diag_kv(argv[2], argv[3], "done", 29u, 1000, pre_buf, sizeof(pre_buf));
    }
    /* Final fresh tap after full drain (past 250ms UP debounce) to verify settled diag write. */
    usleep(260000);
    reset_counts();
    assert(g_sym_post(st_dev, st1, 5) == 0);
    assert(g_sym_post(st_dev, st_up, 5) == 0);
    assert(get_nposted() == 2 && get_ncomps() == 2);
    complete_one(0, 0);
    complete_one(1, 0);

    pthread_mutex_lock(&g_m);
    int sp_calls = g_set_prop_calls;
    pthread_mutex_unlock(&g_m);
    assert(sp_calls == 4);

    /* Wait for detached flusher_main to finish writing settled touch-cp.diag (if path passed). */
    if (argc >= 4) {
        const char *diag_path = argv[2];
        const char *diag_tmp = argv[3];
        int settled = 0;
        for (int tries = 0; tries < 200; ++tries) {
            if (access(diag_tmp, F_OK) != 0) {
                FILE *fp = fopen(diag_path, "r");
                if (fp) {
                    char buf[768];
                    size_t n = fread(buf, 1, sizeof(buf) - 1, fp);
                    buf[n] = '\0';
                    fclose(fp);
                    if (strstr(buf, " in=0 ") && strstr(buf, " max_in=19 ") &&
                        strstr(buf, " sent=35 ") && strstr(buf, " derr=2 ") &&
                        strstr(buf, " done=31 ") && strstr(buf, " rtt_cnt=31 ")) {
                        settled = 1;
                        break;
                    }
                }
            }
            usleep(5000);
        }
        assert(settled);
    }

    printf("carplay-touch.so host behavioral tests: all 11 groups passed\n");
    return 0;
}

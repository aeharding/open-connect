/* SPDX-License-Identifier: AGPL-3.0-or-later */
/* Host multi-threaded behavioral fixture for cmu/features/carplay/touch.c. */
#include <assert.h>
#include <dlfcn.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

typedef int (*hid_set_prop_fn)(void *, void *, void *, void *);
typedef int (*hid_deregister_fn)(void *);
typedef int (*hid_post_report_fn)(void *, const void *, size_t);
typedef void (*ap_cmd_completion_fn)(int, void *, void *);
typedef int (*ap_send_cmd_fn)(void *, void *, ap_cmd_completion_fn, void *);
typedef void (*ap_set_delegate_fn)(void *, const void *);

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

static int g_set_prop_calls;
static int g_dereg_calls;
static int g_set_del_calls;
static int g_send_cmd_rc;
static int g_auto_complete; /* 1 = complete synchronously; 0 = hold completion */

struct PostedReport {
    void *dev;
    size_t len;
    uint8_t data[12];
};
static struct PostedReport g_posted[64];
static int g_nposted;

struct PendingComp {
    ap_cmd_completion_fn fn;
    void *ctx;
};
static struct PendingComp g_comps[32];
static int g_ncomps;
static int g_non_touch_done_preserved;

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
    if (rc == 0 && done != NULL && !auto_comp) {
        assert(g_ncomps < 32);
        g_comps[g_ncomps].fn = done;
        g_comps[g_ncomps].ctx = ctx;
        g_ncomps++;
    }
    pthread_mutex_unlock(&g_m);
    if (rc != 0) return rc;
    if (done != NULL && auto_comp) {
        done(0, NULL, ctx);
    }
    return 0;
}

/* Mirrors real libCoreUtils.so::HIDDevicePostReport -> AirPlayReceiverSessionSendCommand.
 * Record g_posted AFTER g_sym_send_cmd returns so g_ncomps is always visible once g_nposted advances. */
static int mock_hid_post_report(void *dev, const void *report, size_t len) {
    int rc = g_sym_send_cmd(g_session_ptr, (void *)0x2000, NULL, NULL);
    pthread_mutex_lock(&g_m);
    assert(g_nposted < 64);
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

int main(int argc, char **argv) {
    assert(argc == 2 || argc == 4);
    void *so = dlopen(argv[1], RTLD_NOW | RTLD_LOCAL);
    assert(so != NULL);

    g_sym_set_prop = (hid_set_prop_fn)dlsym(so, "HIDDeviceSetProperty");
    g_sym_dereg = (hid_deregister_fn)dlsym(so, "HIDDeregisterDevice");
    g_sym_post = (hid_post_report_fn)dlsym(so, "HIDDevicePostReport");
    g_sym_send_cmd = (ap_send_cmd_fn)dlsym(so, "AirPlayReceiverSessionSendCommand");
    g_sym_set_del = (ap_set_delegate_fn)dlsym(so, "AirPlayReceiverSessionSetDelegate");
    assert(g_sym_set_prop && g_sym_dereg && g_sym_post && g_sym_send_cmd && g_sym_set_del);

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

    /* 11. >16 in-flight transitions + error-completion separation + settled diag write.
     *     Verifies strict FIFO-prefix timestamp ring (no desync/wraparound on overflow)
     *     and that status != 0 completions increment derr without polluting done/RTT. */
    reset_counts();
    for (int i = 0; i < 9; ++i) {
        assert(g_sym_post(st_dev, st1, 5) == 0);
        assert(g_sym_post(st_dev, st_up, 5) == 0);
    }
    assert(get_nposted() == 18 && get_ncomps() == 18);
    /* Complete #0 while 17 remain in flight, then enqueue #18 (DOWN) and #19 (UP) so #18/#19
     * must NOT push into g_send_ts behind un-timestamped #16/#17. */
    complete_one(0, 0);
    assert(g_sym_post(st_dev, st1, 5) == 0);
    assert(g_sym_post(st_dev, st_up, 5) == 0);
    assert(get_nposted() == 20 && get_ncomps() == 20);
    for (int i = 1; i < 18; ++i) complete_one(i, 0);
    complete_one(18, -6722);
    complete_one(19, 0);
    /* Final fresh tap after full drain to verify timestamping resumes cleanly. */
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
                    char buf[512];
                    size_t n = fread(buf, 1, sizeof(buf) - 1, fp);
                    buf[n] = '\0';
                    fclose(fp);
                    if (strstr(buf, " in=0 ") && strstr(buf, " max_in=19 ") &&
                        strstr(buf, " sent=35 ") && strstr(buf, " derr=2 ") &&
                        strstr(buf, " done=28 ")) {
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

/* SPDX-License-Identifier: AGPL-3.0-or-later */
/* Host behavioral and TSan concurrency fixture for cmu/features/aa/tcp.c. */
#include <assert.h>
#include <dlfcn.h>
#include <errno.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>

typedef ssize_t (*recv_fn)(int fd, void *buf, size_t len, int flags);

struct ThreadPlan {
    int expected_fd;
    void *expected_buf;
    size_t expected_len;
    int expected_flags;
    ssize_t ret_val;
    int set_errno;
    int qa_rc;
    int qa_rc2;
    uint8_t fill_byte;
    int recv_calls;
    int qa_calls;
    int qa_last_fd;
    int qa_fds[4];
    int qa_vals[4];
};

static _Thread_local struct ThreadPlan g_plan;

static int g_return_null_lookup;
static int g_lookup_calls;

static pthread_mutex_t g_barrier_mu = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t g_barrier_cv = PTHREAD_COND_INITIALIZER;
static int g_barrier_arrived;
static int g_barrier_target;

static void barrier_wait(void) {
    pthread_mutex_lock(&g_barrier_mu);
    g_barrier_arrived++;
    if (g_barrier_arrived >= g_barrier_target) {
        pthread_cond_broadcast(&g_barrier_cv);
    } else {
        while (g_barrier_arrived < g_barrier_target) {
            pthread_cond_wait(&g_barrier_cv, &g_barrier_mu);
        }
    }
    pthread_mutex_unlock(&g_barrier_mu);
}

int oc_test_aap_setsockopt_quickack(int fd, int val) {
    int idx = g_plan.qa_calls;
    if (idx < 4) {
        g_plan.qa_fds[idx] = fd;
        g_plan.qa_vals[idx] = val;
    }
    g_plan.qa_calls++;
    g_plan.qa_last_fd = fd;
    return (idx == 0) ? g_plan.qa_rc : g_plan.qa_rc2;
}

static ssize_t mock_recv(int fd, void *buf, size_t len, int flags) {
    assert(fd == g_plan.expected_fd);
    assert(buf == g_plan.expected_buf);
    assert(len == g_plan.expected_len);
    assert(flags == g_plan.expected_flags);
    g_plan.recv_calls++;
    if (g_plan.ret_val > 0 && buf != NULL) {
        size_t n = (size_t)g_plan.ret_val;
        assert(n <= len);
        memset(buf, g_plan.fill_byte, n);
    }
    if (g_plan.set_errno != 0) {
        errno = g_plan.set_errno;
    }
    return g_plan.ret_val;
}

void *aa_tcp_lookup(void *handle, const char *symbol) {
    assert(handle == (void *)-1);
    assert(symbol != NULL && strcmp(symbol, "recv") == 0);
    __atomic_fetch_add(&g_lookup_calls, 1, __ATOMIC_RELAXED);
    if (__atomic_load_n(&g_return_null_lookup, __ATOMIC_ACQUIRE)) {
        return NULL;
    }
    return (void *)mock_recv;
}

static void run_basic(recv_fn sym_recv) {
    uint8_t buf[256];

    /* 1. Positive recv on fd > 0 calls quickack(fd), forwards all args, preserves errno. */
    memset(buf, 0, sizeof(buf));
    g_plan = (struct ThreadPlan){
        .expected_fd = 17,
        .expected_buf = buf,
        .expected_len = sizeof(buf),
        .expected_flags = 0x40,
        .ret_val = 96,
        .set_errno = 0,
        .qa_rc = 0,
        .fill_byte = 0xA5,
        .qa_last_fd = -999,
    };
    errno = ENOENT;
    ssize_t n = sym_recv(17, buf, sizeof(buf), 0x40);
    assert(n == 96);
    assert(errno == ENOENT);
    assert(g_plan.recv_calls == 1);
    assert(g_plan.qa_calls == 2);
    assert(g_plan.qa_vals[0] == 1 && g_plan.qa_vals[1] == 0);
    assert(g_plan.qa_fds[0] == 17 && g_plan.qa_fds[1] == 17);
    assert(g_plan.qa_last_fd == 17);
    for (size_t i = 0; i < 96; ++i) assert(buf[i] == 0xA5);
    assert(buf[96] == 0);

    /* 2. fd == 0 boundary still triggers quickack(0) when n > 0. */
    g_plan = (struct ThreadPlan){
        .expected_fd = 0,
        .expected_buf = buf,
        .expected_len = 16,
        .expected_flags = 0,
        .ret_val = 4,
        .set_errno = 0,
        .qa_rc = 0,
        .fill_byte = 0x5A,
        .qa_last_fd = -999,
    };
    errno = EEXIST;
    assert(sym_recv(0, buf, 16, 0) == 4);
    assert(errno == EEXIST);
    assert(g_plan.qa_calls == 2 && g_plan.qa_vals[0] == 1 && g_plan.qa_vals[1] == 0 &&
           g_plan.qa_last_fd == 0);

    /* 3. Non-TCP socket: quickack returning -1 (EOPNOTSUPP) leaves n and errno untouched. */
    g_plan = (struct ThreadPlan){
        .expected_fd = 23,
        .expected_buf = buf,
        .expected_len = 128,
        .expected_flags = 2,
        .ret_val = 42,
        .set_errno = 0,
        .qa_rc = -1,
        .fill_byte = 0x3C,
        .qa_last_fd = -999,
    };
    errno = EPIPE;
    assert(sym_recv(23, buf, 128, 2) == 42);
    assert(errno == EPIPE);
    assert(g_plan.qa_calls == 1 && g_plan.qa_vals[0] == 1 && g_plan.qa_last_fd == 23);

    /* 3b. First quickack(1) succeeds (0) while trailing quickack(0) fails (-1): preserves n & errno. */
    g_plan = (struct ThreadPlan){
        .expected_fd = 24,
        .expected_buf = buf,
        .expected_len = 64,
        .expected_flags = 0,
        .ret_val = 19,
        .set_errno = 0,
        .qa_rc = 0,
        .qa_rc2 = -1,
        .fill_byte = 0x77,
        .qa_last_fd = -999,
    };
    errno = EAGAIN;
    assert(sym_recv(24, buf, 64, 0) == 19);
    assert(errno == EAGAIN);
    assert(g_plan.qa_calls == 2 && g_plan.qa_vals[0] == 1 && g_plan.qa_vals[1] == 0 &&
           g_plan.qa_fds[0] == 24 && g_plan.qa_fds[1] == 24);

    /* 4. EOF (n == 0) does NOT call quickack and preserves errno. */
    g_plan = (struct ThreadPlan){
        .expected_fd = 17,
        .expected_buf = buf,
        .expected_len = 64,
        .expected_flags = 0,
        .ret_val = 0,
        .set_errno = 0,
        .qa_rc = 0,
        .qa_last_fd = -999,
    };
    errno = EINVAL;
    assert(sym_recv(17, buf, 64, 0) == 0);
    assert(errno == EINVAL);
    assert(g_plan.recv_calls == 1);
    assert(g_plan.qa_calls == 0);

    /* 5. Zero-length recv returning 0 does NOT call quickack. */
    g_plan = (struct ThreadPlan){
        .expected_fd = 17,
        .expected_buf = buf,
        .expected_len = 0,
        .expected_flags = 0,
        .ret_val = 0,
        .set_errno = 0,
        .qa_rc = 0,
        .qa_last_fd = -999,
    };
    errno = ENOSPC;
    assert(sym_recv(17, buf, 0, 0) == 0);
    assert(errno == ENOSPC);
    assert(g_plan.qa_calls == 0);

    /* 6. Error returns (n < 0) do NOT call quickack and preserve exact errno. */
    const int errs[3] = {EAGAIN, EINTR, ECONNRESET};
    for (size_t i = 0; i < 3; ++i) {
        g_plan = (struct ThreadPlan){
            .expected_fd = 17,
            .expected_buf = buf,
            .expected_len = 64,
            .expected_flags = 0,
            .ret_val = -1,
            .set_errno = errs[i],
            .qa_rc = 0,
            .qa_last_fd = -999,
        };
        errno = 0;
        assert(sym_recv(17, buf, 64, 0) == -1);
        assert(errno == errs[i]);
        assert(g_plan.recv_calls == 1);
        assert(g_plan.qa_calls == 0);
    }

    /* 7. Negative fd does NOT call quickack (both n < 0 EBADF and synthetic n > 0). */
    g_plan = (struct ThreadPlan){
        .expected_fd = -1,
        .expected_buf = buf,
        .expected_len = 32,
        .expected_flags = 0,
        .ret_val = -1,
        .set_errno = EBADF,
        .qa_rc = 0,
        .qa_last_fd = -999,
    };
    errno = 0;
    assert(sym_recv(-1, buf, 32, 0) == -1);
    assert(errno == EBADF);
    assert(g_plan.qa_calls == 0);

    g_plan = (struct ThreadPlan){
        .expected_fd = -5,
        .expected_buf = buf,
        .expected_len = 32,
        .expected_flags = 0,
        .ret_val = 8,
        .set_errno = 0,
        .qa_rc = 0,
        .fill_byte = 0x11,
        .qa_last_fd = -999,
    };
    errno = EPERM;
    assert(sym_recv(-5, buf, 32, 0) == 8);
    assert(errno == EPERM);
    assert(g_plan.qa_calls == 0);

    /* 8. Cached lookup: 100 more calls must not invoke dlsym again. */
    assert(__atomic_load_n(&g_lookup_calls, __ATOMIC_RELAXED) == 1);
    for (int i = 0; i < 100; ++i) {
        g_plan = (struct ThreadPlan){
            .expected_fd = 40 + (i % 4),
            .expected_buf = buf,
            .expected_len = 16,
            .expected_flags = 0,
            .ret_val = 16,
            .set_errno = 0,
            .qa_rc = 0,
            .fill_byte = (uint8_t)i,
            .qa_last_fd = -999,
        };
        assert(sym_recv(40 + (i % 4), buf, 16, 0) == 16);
        assert(g_plan.qa_calls == 2 && g_plan.qa_vals[0] == 1 && g_plan.qa_vals[1] == 0 &&
               g_plan.qa_last_fd == 40 + (i % 4));
    }
    assert(__atomic_load_n(&g_lookup_calls, __ATOMIC_RELAXED) == 1);

    printf("aa-tcp basic passed\n");
}

struct WorkerArg {
    recv_fn sym_recv;
    int tid;
    int iters;
};

static void *worker_main(void *arg) {
    struct WorkerArg *w = (struct WorkerArg *)arg;
    uint8_t buf[128];
    const int err_table[3] = {EAGAIN, EINTR, ECONNRESET};

    /* Release all 4 threads simultaneously into cold-start lazy dlsym resolution. */
    barrier_wait();

    for (int i = 0; i < w->iters; ++i) {
        int kind = (i + w->tid) % 5;
        int fd = 10 + w->tid * 10 + kind;
        if (kind == 0) {
            /* Positive TCP read: quickack succeeds, errno preserved. */
            g_plan = (struct ThreadPlan){
                .expected_fd = fd,
                .expected_buf = buf,
                .expected_len = sizeof(buf),
                .expected_flags = w->tid,
                .ret_val = 64,
                .set_errno = 0,
                .qa_rc = 0,
                .fill_byte = (uint8_t)(0x20 + w->tid),
                .qa_last_fd = -999,
            };
            errno = ENOENT;
            assert(w->sym_recv(fd, buf, sizeof(buf), w->tid) == 64);
            assert(errno == ENOENT);
            assert(g_plan.qa_calls == 2 && g_plan.qa_vals[0] == 1 && g_plan.qa_vals[1] == 0 &&
                   g_plan.qa_last_fd == fd);
            assert(buf[0] == (uint8_t)(0x20 + w->tid) && buf[63] == (uint8_t)(0x20 + w->tid));
        } else if (kind == 1) {
            /* Positive non-TCP read: quickack returns -1, n and errno untouched. */
            g_plan = (struct ThreadPlan){
                .expected_fd = fd,
                .expected_buf = buf,
                .expected_len = sizeof(buf),
                .expected_flags = w->tid,
                .ret_val = 32,
                .set_errno = 0,
                .qa_rc = -1,
                .fill_byte = (uint8_t)(0x40 + w->tid),
                .qa_last_fd = -999,
            };
            errno = EPIPE;
            assert(w->sym_recv(fd, buf, sizeof(buf), w->tid) == 32);
            assert(errno == EPIPE);
            assert(g_plan.qa_calls == 1 && g_plan.qa_vals[0] == 1 && g_plan.qa_last_fd == fd);
        } else if (kind == 2) {
            /* EOF: no quickack. */
            g_plan = (struct ThreadPlan){
                .expected_fd = fd,
                .expected_buf = buf,
                .expected_len = sizeof(buf),
                .expected_flags = 0,
                .ret_val = 0,
                .set_errno = 0,
                .qa_rc = 0,
                .qa_last_fd = -999,
            };
            errno = EINVAL;
            assert(w->sym_recv(fd, buf, sizeof(buf), 0) == 0);
            assert(errno == EINVAL);
            assert(g_plan.qa_calls == 0);
        } else if (kind == 3) {
            /* Error: no quickack, errno preserved. */
            int err = err_table[(i + w->tid) % 3];
            g_plan = (struct ThreadPlan){
                .expected_fd = fd,
                .expected_buf = buf,
                .expected_len = sizeof(buf),
                .expected_flags = 0,
                .ret_val = -1,
                .set_errno = err,
                .qa_rc = 0,
                .qa_last_fd = -999,
            };
            errno = 0;
            assert(w->sym_recv(fd, buf, sizeof(buf), 0) == -1);
            assert(errno == err);
            assert(g_plan.qa_calls == 0);
        } else {
            /* Negative fd: no quickack. */
            g_plan = (struct ThreadPlan){
                .expected_fd = -1,
                .expected_buf = buf,
                .expected_len = sizeof(buf),
                .expected_flags = 0,
                .ret_val = -1,
                .set_errno = EBADF,
                .qa_rc = 0,
                .qa_last_fd = -999,
            };
            errno = 0;
            assert(w->sym_recv(-1, buf, sizeof(buf), 0) == -1);
            assert(errno == EBADF);
            assert(g_plan.qa_calls == 0);
        }
    }
    return NULL;
}

static void run_concurrent(recv_fn sym_recv) {
    enum { NTHREADS = 4, ITERS = 2000 };
    pthread_t threads[NTHREADS];
    struct WorkerArg args[NTHREADS];
    g_barrier_arrived = 0;
    g_barrier_target = NTHREADS;

    for (int t = 0; t < NTHREADS; ++t) {
        args[t].sym_recv = sym_recv;
        args[t].tid = t;
        args[t].iters = ITERS;
        assert(pthread_create(&threads[t], NULL, worker_main, &args[t]) == 0);
    }
    for (int t = 0; t < NTHREADS; ++t) {
        assert(pthread_join(threads[t], NULL) == 0);
    }
    int lookups = __atomic_load_n(&g_lookup_calls, __ATOMIC_RELAXED);
    assert(lookups >= 1 && lookups <= NTHREADS);
    printf("aa-tcp concurrent passed (%d threads x %d iters, lookups=%d)\n",
           NTHREADS, ITERS, lookups);
}

int main(int argc, char **argv) {
    assert(argc == 3);
    const char *shim_path = argv[1];
    const char *mode = argv[2];

    if (strcmp(mode, "missing") == 0) {
        __atomic_store_n(&g_return_null_lookup, 1, __ATOMIC_RELEASE);
    }

    void *lib = dlopen(shim_path, RTLD_NOW | RTLD_LOCAL);
    assert(lib != NULL);
    recv_fn sym_recv = (recv_fn)dlsym(lib, "recv");
    assert(sym_recv != NULL);

    if (strcmp(mode, "basic") == 0) {
        run_basic(sym_recv);
    } else if (strcmp(mode, "concurrent") == 0) {
        run_concurrent(sym_recv);
    } else if (strcmp(mode, "missing") == 0) {
        uint8_t b[8];
        (void)sym_recv(3, b, sizeof(b), 0);
        return 42;
    } else {
        fprintf(stderr, "unknown mode: %s\n", mode);
        return 2;
    }

    assert(dlclose(lib) == 0);
    return 0;
}

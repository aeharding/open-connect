/* SPDX-License-Identifier: AGPL-3.0-or-later */
/*
 * Tiny freestanding LD_PRELOAD interposer for stock /usr/bin/aap_service
 * (Wireless Android Auto TCP :5277).
 *
 * Stock /usr/bin/aap_service sets TCP_NODELAY=1 and uses OpenSSL BIO_s_mem
 * (not SSL_set_fd), routing every TCP read through recv@plt without ever
 * setting TCP_QUICKACK. On Linux 3.0.35, 40 ms delayed ACKs stall
 * unidirectional video/audio reads and trigger spurious phone retransmissions
 * that head-of-line block the multiplexed AA connection.
 *
 * Because aap_service imports pthread_cancel@GLIBC_2.4, recv() forwards to
 * real glibc/libpthread recv() via dlsym(RTLD_NEXT, "recv") (preserving
 * pthread cancellation points and errno), then performs a one-shot Linux
 * TCP_QUICKACK flush (setsockopt 1 then 0) via direct ARM EABI svc #0
 * setsockopt(294) on positive reads without clobbering errno or importing
 * libc setsockopt(): setting 1 immediately flushes any pending trailing
 * delayed ACK, and setting 0 restores pingpong=1 so bulk multi-segment frames
 * use 1:2 ACK decimation instead of flooding half-duplex 2.4 GHz Wi-Fi with
 * 1:1 ACKs (matching carplay-touch.so). Compiling with -fno-unwind-tables
 * (EXIDX_CANTUNWIND) matches stock ales_osal_socket_recieve_without_retry's
 * unwind behavior while keeping .dynsym free of __aeabi_unwind_cpp_pr0 for
 * system() children.
 *
 * ELF constraint for Mazda v74 glibc 2.13:
 *   Do NOT use __attribute__((constructor)) / .init_array or initialized
 *   static pointer tables. Keep DT_RELCOUNT == 0 and R_ARM_RELATIVE == 0 so
 *   glibc 2.13's BIND_NOW loader binds rel.plt[0] cleanly.
 */
#include <stddef.h>

#ifdef OC_AA_TCP_HOST_TEST
#include <sys/types.h>
typedef ssize_t oc_aa_tcp_ssize_t;
#else
typedef long oc_aa_tcp_ssize_t;
#endif

#define RTLD_NEXT ((void *)-1)

extern void *dlsym(void *handle, const char *symbol);

typedef oc_aa_tcp_ssize_t (*oc_recv_fn)(int fd, void *buf, size_t len, int flags);

static oc_recv_fn g_real_recv;

#if defined(__arm__) && defined(__ARM_EABI__) && !defined(__thumb__) && !defined(OC_AA_TCP_HOST_TEST)
static long aap_sys5(long nr, long a0, long a1, long a2, long a3, long a4) {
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

static int aap_set_quickack_val(int fd, int val) {
    /* ARM EABI __NR_setsockopt = 294, IPPROTO_TCP = 6, TCP_QUICKACK = 12 */
    return aap_sys5(294L, (long)fd, 6L, 12L, (long)&val, (long)sizeof(val)) == 0 ? 0 : -1;
}
#else
static int aap_set_quickack_val(int fd, int val) {
#ifdef OC_AA_TCP_HOST_TEST
    extern int oc_test_aap_setsockopt_quickack(int fd, int val);
    return oc_test_aap_setsockopt_quickack(fd, val);
#else
    (void)fd;
    (void)val;
    return -1;
#endif
}
#endif

static int aap_set_quickack(int fd) {
    if (aap_set_quickack_val(fd, 1) != 0) {
        return -1;
    }
    (void)aap_set_quickack_val(fd, 0);
    return 0;
}

static oc_recv_fn resolve_recv(void) {
    oc_recv_fn fn = __atomic_load_n(&g_real_recv, __ATOMIC_ACQUIRE);
    if (!fn) {
        fn = (oc_recv_fn)dlsym(RTLD_NEXT, "recv");
        if (!fn) __builtin_trap();
        __atomic_store_n(&g_real_recv, fn, __ATOMIC_RELEASE);
    }
    return fn;
}

__attribute__((visibility("default")))
oc_aa_tcp_ssize_t recv(int fd, void *buf, size_t len, int flags) {
    oc_recv_fn real_recv = resolve_recv();
    oc_aa_tcp_ssize_t n = real_recv(fd, buf, len, flags);
    if (n > 0 && fd >= 0) {
        (void)aap_set_quickack(fd);
    }
    return n;
}

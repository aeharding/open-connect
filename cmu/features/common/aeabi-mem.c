/* SPDX-License-Identifier: AGPL-3.0-or-later */
/*
 * Hidden freestanding ARM EABI memory-clear/set helpers for feature .so shims.
 *
 * Under --target=armv7-none-eabi, -ftrivial-auto-var-init=zero lowers large
 * stack-aggregate zeroing (@llvm.memset) into __aeabi_memclr{,4,8} calls.
 * Mazda v74 feature shims must not emit __aeabi_* or libc memset imports in
 * .dynsym (and several shims do not link libc.so.6). Linking this object
 * lazily via ld.lld --start-lib/--end-lib resolves every compiler-emitted
 * memclr/memset call locally with hidden visibility and zero dynamic symbols
 * or relocations.
 */
#include <stddef.h>
#include <stdint.h>

__attribute__((visibility("hidden"), noinline))
void __aeabi_memclr(void *dst, size_t n);
__attribute__((visibility("hidden")))
void __aeabi_memclr4(void *dst, size_t n);
__attribute__((visibility("hidden")))
void __aeabi_memclr8(void *dst, size_t n);
__attribute__((visibility("hidden"), noinline))
void __aeabi_memset(void *dst, size_t n, int c);
__attribute__((visibility("hidden")))
void __aeabi_memset4(void *dst, size_t n, int c);
__attribute__((visibility("hidden")))
void __aeabi_memset8(void *dst, size_t n, int c);
__attribute__((visibility("hidden")))
void *memset(void *dst, int c, size_t n);

__attribute__((visibility("hidden"), noinline))
void __aeabi_memclr(void *dst, size_t n) {
    volatile uint8_t *d = (volatile uint8_t *)dst;
    while (n--) *d++ = 0u;
}

__attribute__((visibility("hidden")))
void __aeabi_memclr4(void *dst, size_t n) {
    __aeabi_memclr(dst, n);
}

__attribute__((visibility("hidden")))
void __aeabi_memclr8(void *dst, size_t n) {
    __aeabi_memclr(dst, n);
}

/* ARM RTABI 4.3.4: __aeabi_memset argument order is (dest, n, c). */
__attribute__((visibility("hidden"), noinline))
void __aeabi_memset(void *dst, size_t n, int c) {
    volatile uint8_t *d = (volatile uint8_t *)dst;
    uint8_t b = (uint8_t)c;
    while (n--) *d++ = b;
}

__attribute__((visibility("hidden")))
void __aeabi_memset4(void *dst, size_t n, int c) {
    __aeabi_memset(dst, n, c);
}

__attribute__((visibility("hidden")))
void __aeabi_memset8(void *dst, size_t n, int c) {
    __aeabi_memset(dst, n, c);
}

__attribute__((visibility("hidden")))
void *memset(void *dst, int c, size_t n) {
    __aeabi_memset(dst, n, c);
    return dst;
}

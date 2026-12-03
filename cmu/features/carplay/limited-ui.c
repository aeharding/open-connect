/* SPDX-License-Identifier: AGPL-3.0-or-later */
/*
 * Boot-scoped Apple CarPlay LimitedUI unlock while moving for Mazda v74
 * jciCARPLAY (#365).
 *
 * Linked into carplay-dialog.so alongside dialog.c and hud.c inside
 * jciCARPLAY. When /tmp/open-connect/feature/cp-unlimited-ui.on is staged
 * (touch=3, "Always enabled (menus & nav)"), interposes the two
 * libCarPlayClient.so PLT imports used by blmjcicarplay.so to report
 * speed-restricted LimitedUI state to carplayd:
 *
 *   1. CarPlayStart(void *handle, uint64_t dev_id, const void *start_info,
 *                   void *cb, void *ctx)
 *      - ARMv7 EABI: r0=handle, {r2,r3}=dev_id (8-byte aligned),
 *        [sp+0]=start_info, [sp+4]=cb, [sp+8]=ctx.
 *      - sCarPlayStartInfo is 36 bytes (9 x 4 bytes):
 *          +0x00: int32_t nightMode (-1 unknown, 0 false, 1 true)
 *          +0x04: int32_t limitedUI (-1 unknown, 0 false, 1 true)
 *          +0x08..+0x23: remaining 28 bytes (preserved verbatim).
 *      - When enabled and start_info != NULL, copies all 36 bytes into a local
 *        stack buffer, forces limitedUI = 0 without mutating the caller's
 *        buffer, and forwards the copy to real CarPlayStart.
 *
 *   2. CarPlayInputSetLimitedUI(void *handle, int limited_ui)
 *      - Called by RaceCarPlay::SetLimitedUI(bool) on ExceedSpeed/UnderSpeed.
 *      - When enabled and limited_ui != 0, returns 0 (kNoErr) immediately
 *        without notifying carplayd; limited_ui == 0 still forwards normally.
 *
 * ELF constraint for Mazda v74 glibc 2.13:
 *   Zero .init_array, zero R_ARM_RELATIVE (DT_RELCOUNT == 0), zero __aeabi_*
 *   runtime helpers, and no libc imports (flag check uses raw ARM EABI svc #0
 *   open/close without touching errno).
 */
#include <stddef.h>
#include <stdint.h>

#define OC_CP_START_INFO_BYTES 36u
#define OC_CP_START_INFO_WORDS 9u
#define OC_CP_START_INFO_LIMITED_UI_WORD 1u
#define OC_CP_ERR_UNKNOWN (-6700)

_Static_assert(sizeof(uint32_t[OC_CP_START_INFO_WORDS]) == OC_CP_START_INFO_BYTES,
               "sCarPlayStartInfo size must be 36 B");

typedef int (*oc_cp_start_fn)(void *handle, uint64_t dev_id, const void *start_info,
                              void *cb, void *ctx);
typedef int (*oc_cp_set_limited_ui_fn)(void *handle, int limited_ui);

#ifdef OC_CARPLAY_LIMITED_UI_HOST_TEST
extern int mock_cp_unlimited_ui_enabled(void);
extern oc_cp_start_fn mock_resolve_carplay_start(void);
extern oc_cp_set_limited_ui_fn mock_resolve_carplay_set_limited_ui(void);

static int cp_unlimited_ui_enabled(void) {
    return mock_cp_unlimited_ui_enabled() ? 1 : 0;
}

static oc_cp_start_fn resolve_carplay_start(void) {
    return mock_resolve_carplay_start();
}

static oc_cp_set_limited_ui_fn resolve_set_limited_ui(void) {
    return mock_resolve_carplay_set_limited_ui();
}
#else
#if !defined(__arm__) || !defined(__ARM_EABI__) || defined(__thumb__)
#error "Target requires 32-bit ARM mode EABI"
#endif

#define RTLD_NEXT ((void *)-1)

extern void *dlsym(void *handle, const char *symbol);

static oc_cp_start_fn g_real_carplay_start;
static oc_cp_set_limited_ui_fn g_real_set_limited_ui;

static long cp_lu_sys3(long nr, long a0, long a1, long a2) {
    register long r7 __asm__("r7") = nr;
    register long r0 __asm__("r0") = a0;
    register long r1 __asm__("r1") = a1;
    register long r2 __asm__("r2") = a2;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory", "cc");
    return r0;
}

static int cp_unlimited_ui_enabled(void) {
    static int cached;
    int v = __atomic_load_n(&cached, __ATOMIC_ACQUIRE);
    if (v != 0) return v > 0 ? 1 : 0;
    static const char kFlag[] = "/tmp/open-connect/feature/cp-unlimited-ui.on";
    /* ARM EABI __NR_open = 5; O_RDONLY (0) | O_NOFOLLOW (0100000) | O_CLOEXEC (02000000) */
    long fd;
    do {
        fd = cp_lu_sys3(5L, (long)kFlag, (long)(0100000 | 02000000), 0L);
    } while (fd == -4L /* -EINTR */);
    if (fd >= 0L) {
        (void)cp_lu_sys3(6L /* __NR_close */, fd, 0L, 0L);
        __atomic_store_n(&cached, 1, __ATOMIC_RELEASE);
        return 1;
    }
    __atomic_store_n(&cached, -1, __ATOMIC_RELEASE);
    return 0;
}

static oc_cp_start_fn resolve_carplay_start(void) {
    oc_cp_start_fn fn = __atomic_load_n(&g_real_carplay_start, __ATOMIC_ACQUIRE);
    if (!fn) {
        fn = (oc_cp_start_fn)dlsym(RTLD_NEXT, "CarPlayStart");
        if (!fn) return NULL;
        __atomic_store_n(&g_real_carplay_start, fn, __ATOMIC_RELEASE);
    }
    return fn;
}

static oc_cp_set_limited_ui_fn resolve_set_limited_ui(void) {
    oc_cp_set_limited_ui_fn fn = __atomic_load_n(&g_real_set_limited_ui, __ATOMIC_ACQUIRE);
    if (!fn) {
        fn = (oc_cp_set_limited_ui_fn)dlsym(RTLD_NEXT, "CarPlayInputSetLimitedUI");
        if (!fn) return NULL;
        __atomic_store_n(&g_real_set_limited_ui, fn, __ATOMIC_RELEASE);
    }
    return fn;
}
#endif

static uint32_t cp_lu_load_u32(const uint8_t *s, size_t word_idx) {
    size_t off = word_idx * 4u;
    return (uint32_t)s[off] | ((uint32_t)s[off + 1u] << 8) |
           ((uint32_t)s[off + 2u] << 16) | ((uint32_t)s[off + 3u] << 24);
}

__attribute__((visibility("default")))
int CarPlayStart(void *handle, uint64_t dev_id, const void *start_info, void *cb, void *ctx) {
    oc_cp_start_fn real_fn = resolve_carplay_start();
    if (!real_fn) return OC_CP_ERR_UNKNOWN;
    if (cp_unlimited_ui_enabled() && start_info != NULL) {
        _Static_assert(OC_CP_START_INFO_WORDS == 9u && OC_CP_START_INFO_LIMITED_UI_WORD == 1u,
                       "CarPlayStart copy initializer assumes 9 words with limitedUI at word 1");
        const uint8_t *s = (const uint8_t *)start_info;
        uint32_t copy[OC_CP_START_INFO_WORDS] = {
            [0] = cp_lu_load_u32(s, 0u),
            [OC_CP_START_INFO_LIMITED_UI_WORD] = 0u,
            [2] = cp_lu_load_u32(s, 2u),
            [3] = cp_lu_load_u32(s, 3u),
            [4] = cp_lu_load_u32(s, 4u),
            [5] = cp_lu_load_u32(s, 5u),
            [6] = cp_lu_load_u32(s, 6u),
            [7] = cp_lu_load_u32(s, 7u),
            [8] = cp_lu_load_u32(s, 8u),
        };
        return real_fn(handle, dev_id, copy, cb, ctx);
    }
    return real_fn(handle, dev_id, start_info, cb, ctx);
}

__attribute__((visibility("default")))
int CarPlayInputSetLimitedUI(void *handle, int limited_ui) {
    if (cp_unlimited_ui_enabled() && limited_ui != 0) {
        return 0; /* kNoErr */
    }
    oc_cp_set_limited_ui_fn real_fn = resolve_set_limited_ui();
    if (!real_fn) return OC_CP_ERR_UNKNOWN;
    return real_fn(handle, limited_ui);
}

/* SPDX-License-Identifier: AGPL-3.0-or-later */
/*
 * Boot-scoped lock-free futex idle wait for Mazda v74 jciCARPLAY
 * WifiTransportReadServer::run() (#397).
 *
 * Linked into carplay-dialog.so alongside dialog.c, hud.c, and limited-ui.c
 * inside jciCARPLAY. 100% region-agnostic with zero hardcoded binary offsets.
 *
 * Root cause in stock blmjcicarplay.so:
 *   WifiTransportReadServer::run() runs at nice=-15 on CPU1 during Wireless
 *   CarPlay. Its main loop locks the static iAP2 queue mutex, calls
 *   std::queue<carplayIAPDataSet_s>::size()@plt, and when empty unlocks the
 *   mutex and calls usleep@plt(1000) (~800 Hz busy-poll, ~8% CPU on CPU1).
 *   Producer WifiTransportReadServer::AddToIAPDataList() locks the same mutex
 *   and calls std::queue<carplayIAPDataSet_s>::push(const carplayIAPDataSet_s&)@plt.
 *
 * Interposition mechanism:
 *   1. carplay-dialog.so is loaded via dlopen() by sm_svclauncher AFTER
 *      libc.so.6 is already in the global symbol scope, with blmjcicarplay.so
 *      as carplay-dialog.so's first DT_NEEDED.
 *   2. Consequently, carplay-dialog.so directly interposes the two queue
 *      methods (defined only in blmjcicarplay.so) and resolves the real
 *      implementations via dlsym(RTLD_NEXT, ...).
 *   3. Because libc.so.6 precedes carplay-dialog.so in global scope, plain
 *      exporting of usleep cannot interpose blmjcicarplay.so's usleep@GLIBC_2.4.
 *      Instead, on the first queue::size() call (serialized once via atomic
 *      CAS), we locate blmjcicarplay.so via dl_iterate_phdr, strictly
 *      bounds-check its PT_DYNAMIC / DT_JMPREL / DT_SYMTAB / DT_STRTAB tables,
 *      verify its usleep R_ARM_JUMP_SLOT GOT entry lies in a writable PT_LOAD
 *      segment outside PT_GNU_RELRO, resolve real_usleep via
 *      dlsym(RTLD_DEFAULT, "usleep") FIRST (fail-open if NULL), and atomically
 *      store oc_iap_usleep into that single GOT slot.
 *   4. On queue::size() == 0, we snapshot g_iap_push_seq BEFORE reading size
 *      and arm a per-TID entry in an 8-slot lock-free CAS table (using raw
 *      ARM EABI SYS_gettid, zero TLS / R_ARM_TLS_*). When oc_iap_usleep(1000)
 *      runs on that TID, it disarms the slot and executes raw ARM EABI
 *      SYS_futex FUTEX_WAIT_PRIVATE(&g_iap_push_seq, snap, 50 ms).
 *      queue::push() increments g_iap_push_seq (__ATOMIC_RELEASE) and calls
 *      FUTEX_WAKE_PRIVATE(&g_iap_push_seq, 1).
 *   5. Non-empty queue::size() > 0 disarms the slot so post-WriteCpToDm
 *      usleep(1000) pacing and all other usleep(N) callers forward untouched
 *      to real_usleep.
 *
 * ELF constraint for Mazda v74 glibc 2.13:
 *   Zero .init_array, zero R_ARM_RELATIVE (DT_RELCOUNT == 0), zero
 *   R_ARM_TLS_*, zero __aeabi_* runtime helpers, and zero libraries beyond
 *   carplay-dialog.so's existing DT_NEEDED.
 */
#include <stddef.h>
#include <stdint.h>

#define OC_IAP_SLOTS 8u
#define OC_IAP_TARGET_USEC 1000u
#define OC_IAP_WAIT_TIMEOUT_MS 50u
#define OC_IAP_WAIT_TIMEOUT_NS 50000000L

#define OC_PT_LOAD 1u
#define OC_PT_DYNAMIC 2u
#define OC_PT_GNU_RELRO 0x6474e552u
#define OC_PF_W 2u
#define OC_PF_R 4u

#define OC_DT_NULL 0
#define OC_DT_PLTRELSZ 2
#define OC_DT_STRTAB 5
#define OC_DT_SYMTAB 6
#define OC_DT_STRSZ 10
#define OC_DT_SYMENT 11
#define OC_DT_REL 17
#define OC_DT_PLTREL 20
#define OC_DT_JMPREL 23

#define OC_R_ARM_JUMP_SLOT 22u

typedef size_t (*oc_iap_queue_size_fn)(const void *q);
typedef void (*oc_iap_queue_push_fn)(void *q, const void *item);
typedef int (*oc_iap_usleep_fn)(unsigned int usec);

#ifdef OC_CARPLAY_IAP_IDLE_HOST_TEST
typedef uintptr_t oc_elf_addr_t;

typedef struct {
    uint32_t p_type;
    uint32_t p_flags;
    oc_elf_addr_t p_offset;
    oc_elf_addr_t p_vaddr;
    oc_elf_addr_t p_paddr;
    oc_elf_addr_t p_filesz;
    oc_elf_addr_t p_memsz;
    oc_elf_addr_t p_align;
} oc_elf_phdr_t;

typedef struct {
    intptr_t d_tag;
    union {
        oc_elf_addr_t d_val;
        oc_elf_addr_t d_ptr;
    } d_un;
} oc_elf_dyn_t;

typedef struct {
    oc_elf_addr_t r_offset;
    oc_elf_addr_t r_info;
} oc_elf_rel_t;

typedef struct {
    uint32_t st_name;
    uint8_t st_info;
    uint8_t st_other;
    uint16_t st_shndx;
    oc_elf_addr_t st_value;
    oc_elf_addr_t st_size;
} oc_elf_sym_t;

typedef struct {
    oc_elf_addr_t dlpi_addr;
    const char *dlpi_name;
    const oc_elf_phdr_t *dlpi_phdr;
    uint16_t dlpi_phnum;
} oc_dl_phdr_info_t;

#define OC_ELF_R_TYPE(info) ((uint32_t)((info) & 0xffu))
#define OC_ELF_R_SYM(info) ((size_t)((info) >> 8))

extern oc_iap_queue_size_fn mock_iap_resolve_queue_size(void);
extern oc_iap_queue_push_fn mock_iap_resolve_queue_push(void);
extern oc_iap_usleep_fn mock_iap_resolve_usleep(void);
extern int mock_iap_dl_iterate_phdr(int (*cb)(oc_dl_phdr_info_t *info, size_t size, void *data),
                                    void *data);
extern int32_t mock_iap_gettid(void);
extern long mock_iap_futex_wait(const uint32_t *uaddr, uint32_t expected, uint32_t timeout_ms);
extern long mock_iap_futex_wake(const uint32_t *uaddr, uint32_t count);

static oc_iap_queue_size_fn cp_iap_resolve_size(void) {
    return mock_iap_resolve_queue_size();
}

static oc_iap_queue_push_fn cp_iap_resolve_push(void) {
    return mock_iap_resolve_queue_push();
}

static oc_iap_usleep_fn cp_iap_resolve_usleep(void) {
    return mock_iap_resolve_usleep();
}

static int cp_iap_dl_iterate_phdr(int (*cb)(oc_dl_phdr_info_t *info, size_t size, void *data),
                                  void *data) {
    return mock_iap_dl_iterate_phdr(cb, data);
}

static int32_t cp_iap_gettid(void) {
    return mock_iap_gettid();
}

static long cp_iap_futex_wait(const uint32_t *uaddr, uint32_t expected) {
    return mock_iap_futex_wait(uaddr, expected, OC_IAP_WAIT_TIMEOUT_MS);
}

static void cp_iap_futex_wake(const uint32_t *uaddr) {
    (void)mock_iap_futex_wake(uaddr, 1u);
}
#else
#if !defined(__arm__) || !defined(__ARM_EABI__) || defined(__thumb__)
#error "Target requires 32-bit ARM mode EABI"
#endif

#define RTLD_DEFAULT ((void *)0)
#define RTLD_NEXT ((void *)-1)

#define OC_SYS_GETTID 224L
#define OC_SYS_FUTEX 240L
#define OC_FUTEX_WAIT_PRIVATE 128L
#define OC_FUTEX_WAKE_PRIVATE 129L

typedef uint32_t oc_elf_addr_t;

typedef struct {
    uint32_t p_type;
    uint32_t p_offset;
    uint32_t p_vaddr;
    uint32_t p_paddr;
    uint32_t p_filesz;
    uint32_t p_memsz;
    uint32_t p_flags;
    uint32_t p_align;
} oc_elf_phdr_t;

typedef struct {
    int32_t d_tag;
    union {
        uint32_t d_val;
        uint32_t d_ptr;
    } d_un;
} oc_elf_dyn_t;

typedef struct {
    uint32_t r_offset;
    uint32_t r_info;
} oc_elf_rel_t;

typedef struct {
    uint32_t st_name;
    uint32_t st_value;
    uint32_t st_size;
    uint8_t st_info;
    uint8_t st_other;
    uint16_t st_shndx;
} oc_elf_sym_t;

typedef struct {
    uint32_t dlpi_addr;
    const char *dlpi_name;
    const oc_elf_phdr_t *dlpi_phdr;
    uint16_t dlpi_phnum;
} oc_dl_phdr_info_t;

typedef struct {
    long tv_sec;
    long tv_nsec;
} oc_iap_timespec_t;

_Static_assert(sizeof(oc_elf_phdr_t) == 32u, "Elf32_Phdr must be 32 B");
_Static_assert(sizeof(oc_elf_dyn_t) == 8u, "Elf32_Dyn must be 8 B");
_Static_assert(sizeof(oc_elf_rel_t) == 8u, "Elf32_Rel must be 8 B");
_Static_assert(sizeof(oc_elf_sym_t) == 16u, "Elf32_Sym must be 16 B");
_Static_assert(sizeof(oc_iap_timespec_t) == 8u, "ARM32 Linux timespec must be 8 B");

#define OC_ELF_R_TYPE(info) ((uint32_t)((info) & 0xffu))
#define OC_ELF_R_SYM(info) ((size_t)((info) >> 8))

extern void *dlsym(void *handle, const char *symbol);
extern int dl_iterate_phdr(int (*cb)(oc_dl_phdr_info_t *info, size_t size, void *data), void *data);

static oc_iap_queue_size_fn g_real_queue_size;
static oc_iap_queue_push_fn g_real_queue_push;

static long cp_iap_sys0(long nr) {
    register long r7 __asm__("r7") = nr;
    register long r0 __asm__("r0");
    __asm__ volatile("svc #0" : "=r"(r0) : "r"(r7) : "memory", "cc");
    return r0;
}

static long cp_iap_sys4(long nr, long a0, long a1, long a2, long a3) {
    register long r7 __asm__("r7") = nr;
    register long r0 __asm__("r0") = a0;
    register long r1 __asm__("r1") = a1;
    register long r2 __asm__("r2") = a2;
    register long r3 __asm__("r3") = a3;
    __asm__ volatile("svc #0"
                     : "+r"(r0)
                     : "r"(r1), "r"(r2), "r"(r3), "r"(r7)
                     : "memory", "cc");
    return r0;
}

static int32_t cp_iap_gettid(void) {
    return (int32_t)cp_iap_sys0(OC_SYS_GETTID);
}

static long cp_iap_futex_wait(const uint32_t *uaddr, uint32_t expected) {
    oc_iap_timespec_t ts;
    ts.tv_sec = 0L;
    ts.tv_nsec = OC_IAP_WAIT_TIMEOUT_NS;
    return cp_iap_sys4(OC_SYS_FUTEX, (long)(uintptr_t)uaddr, OC_FUTEX_WAIT_PRIVATE,
                       (long)expected, (long)(uintptr_t)&ts);
}

static void cp_iap_futex_wake(const uint32_t *uaddr) {
    (void)cp_iap_sys4(OC_SYS_FUTEX, (long)(uintptr_t)uaddr, OC_FUTEX_WAKE_PRIVATE, 1L, 0L);
}

static oc_iap_queue_size_fn cp_iap_resolve_size(void) {
    oc_iap_queue_size_fn fn = __atomic_load_n(&g_real_queue_size, __ATOMIC_ACQUIRE);
    if (!fn) {
        static const char kSym[] =
            "_ZNKSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4sizeEv";
        fn = (oc_iap_queue_size_fn)(uintptr_t)dlsym(RTLD_NEXT, kSym);
        if (!fn) return NULL;
        __atomic_store_n(&g_real_queue_size, fn, __ATOMIC_RELEASE);
    }
    return fn;
}

static oc_iap_queue_push_fn cp_iap_resolve_push(void) {
    oc_iap_queue_push_fn fn = __atomic_load_n(&g_real_queue_push, __ATOMIC_ACQUIRE);
    if (!fn) {
        static const char kSym[] =
            "_ZNSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4pushERKS0_";
        fn = (oc_iap_queue_push_fn)(uintptr_t)dlsym(RTLD_NEXT, kSym);
        if (!fn) return NULL;
        __atomic_store_n(&g_real_queue_push, fn, __ATOMIC_RELEASE);
    }
    return fn;
}

static oc_iap_usleep_fn cp_iap_resolve_usleep(void) {
    static const char kSym[] = "usleep";
    return (oc_iap_usleep_fn)(uintptr_t)dlsym(RTLD_DEFAULT, kSym);
}

static int cp_iap_dl_iterate_phdr(int (*cb)(oc_dl_phdr_info_t *info, size_t size, void *data),
                                  void *data) {
    return dl_iterate_phdr(cb, data);
}
#endif

/*
 * Lock-free 3-state per-TID armed slot table (zero TLS / zero mutexes):
 *   tid ==  0 : free slot
 *   tid == -1 : transiently locked by one thread updating/reading seq
 *   tid  >  0 : armed for that Linux TID (queue::size() returned 0)
 */
typedef struct {
    int32_t tid;
    uint32_t seq;
} oc_iap_slot_t;

static oc_iap_slot_t g_iap_slots[OC_IAP_SLOTS];
static uint32_t g_iap_evict_cursor;
static uint32_t g_iap_push_seq;

static int g_got_patch_state;
static oc_iap_usleep_fn g_real_usleep;
static void **g_usleep_got_slot;

static void cp_iap_arm(int32_t self, uint32_t snap) {
    if (self <= 0) return;

    /* Pass 1: update existing armed slot for this TID. */
    for (uint32_t i = 0u; i < OC_IAP_SLOTS; ++i) {
        int32_t t = __atomic_load_n(&g_iap_slots[i].tid, __ATOMIC_ACQUIRE);
        if (t == self) {
            if (__atomic_compare_exchange_n(&g_iap_slots[i].tid, &t, -1, 0, __ATOMIC_ACQ_REL,
                                            __ATOMIC_RELAXED)) {
                g_iap_slots[i].seq = snap;
                __atomic_store_n(&g_iap_slots[i].tid, self, __ATOMIC_RELEASE);
                return;
            }
        }
    }

    /* Pass 2: claim a free slot. */
    for (uint32_t i = 0u; i < OC_IAP_SLOTS; ++i) {
        int32_t expected = 0;
        if (__atomic_compare_exchange_n(&g_iap_slots[i].tid, &expected, -1, 0, __ATOMIC_ACQ_REL,
                                        __ATOMIC_RELAXED)) {
            g_iap_slots[i].seq = snap;
            __atomic_store_n(&g_iap_slots[i].tid, self, __ATOMIC_RELEASE);
            return;
        }
    }

    /* Pass 3: table full (e.g. threads exited after draining queue at stop).
     * Evict a slot round-robin without ever touching an in-flight (-1) slot. */
    uint32_t start = __atomic_fetch_add(&g_iap_evict_cursor, 1u, __ATOMIC_RELAXED) &
                     (OC_IAP_SLOTS - 1u);
    for (uint32_t step = 0u; step < OC_IAP_SLOTS; ++step) {
        uint32_t idx = (start + step) & (OC_IAP_SLOTS - 1u);
        int32_t t = __atomic_load_n(&g_iap_slots[idx].tid, __ATOMIC_ACQUIRE);
        if (t < 0) continue;
        if (__atomic_compare_exchange_n(&g_iap_slots[idx].tid, &t, -1, 0, __ATOMIC_ACQ_REL,
                                        __ATOMIC_RELAXED)) {
            g_iap_slots[idx].seq = snap;
            __atomic_store_n(&g_iap_slots[idx].tid, self, __ATOMIC_RELEASE);
            return;
        }
    }
}

static void cp_iap_disarm(int32_t self) {
    if (self <= 0) return;
    for (uint32_t i = 0u; i < OC_IAP_SLOTS; ++i) {
        int32_t t = __atomic_load_n(&g_iap_slots[i].tid, __ATOMIC_ACQUIRE);
        if (t == self) {
            (void)__atomic_compare_exchange_n(&g_iap_slots[i].tid, &t, 0, 0, __ATOMIC_ACQ_REL,
                                              __ATOMIC_RELAXED);
            return;
        }
    }
}

static int cp_iap_take(int32_t self, uint32_t *snap_out) {
    if (self <= 0) return 0;
    for (uint32_t i = 0u; i < OC_IAP_SLOTS; ++i) {
        int32_t t = __atomic_load_n(&g_iap_slots[i].tid, __ATOMIC_ACQUIRE);
        if (t == self) {
            if (__atomic_compare_exchange_n(&g_iap_slots[i].tid, &t, -1, 0, __ATOMIC_ACQ_REL,
                                            __ATOMIC_RELAXED)) {
                *snap_out = g_iap_slots[i].seq;
                __atomic_store_n(&g_iap_slots[i].tid, 0, __ATOMIC_RELEASE);
                return 1;
            }
        }
    }
    return 0;
}

static int oc_iap_usleep(unsigned int usec) {
    if (usec == OC_IAP_TARGET_USEC) {
        uint32_t snap = 0u;
        if (cp_iap_take(cp_iap_gettid(), &snap)) {
            long rc = cp_iap_futex_wait(&g_iap_push_seq, snap);
            /* -ENOSYS (-38) falls through to stock usleep; 0, -EAGAIN (-11),
             * -ETIMEDOUT (-110), and -EINTR (-4) all return cleanly. */
            if (rc != -38L) return 0;
        }
    }
    oc_iap_usleep_fn real_fn = __atomic_load_n(&g_real_usleep, __ATOMIC_ACQUIRE);
    if (!real_fn) return 0;
    return real_fn(usec);
}

static int cp_iap_is_target_dso(const char *path) {
    if (!path || !*path) return 0;
    const char *base = path;
    for (const char *p = path; *p != '\0'; ++p) {
        if (*p == '/') base = p + 1;
    }
    static const char kTarget[] = "blmjcicarplay.so";
    for (size_t i = 0u;; ++i) {
        if (base[i] != kTarget[i]) return 0;
        if (kTarget[i] == '\0') return 1;
    }
}

static int cp_iap_find_load_seg(const oc_dl_phdr_info_t *info, uintptr_t addr, size_t len,
                                uint32_t req_flags, uintptr_t *seg_end_out) {
    if (len == 0u || addr > UINTPTR_MAX - len) return 0;
    uintptr_t end = addr + len;
    uintptr_t base = (uintptr_t)info->dlpi_addr;
    for (uint16_t i = 0u; i < info->dlpi_phnum; ++i) {
        const oc_elf_phdr_t *ph = &info->dlpi_phdr[i];
        if (ph->p_type != OC_PT_LOAD) continue;
        if ((ph->p_flags & req_flags) != req_flags) continue;
        uintptr_t memsz = (uintptr_t)ph->p_memsz;
        if (memsz == 0u) continue;
        uintptr_t seg_start = base + (uintptr_t)ph->p_vaddr;
        if (seg_start > UINTPTR_MAX - memsz) continue;
        uintptr_t seg_end = seg_start + memsz;
        if (addr >= seg_start && end <= seg_end) {
            if (seg_end_out) *seg_end_out = seg_end;
            return 1;
        }
    }
    return 0;
}

static int cp_iap_overlaps_relro(const oc_dl_phdr_info_t *info, uintptr_t addr, size_t len) {
    if (len == 0u || addr > UINTPTR_MAX - len) return 1;
    uintptr_t end = addr + len;
    uintptr_t base = (uintptr_t)info->dlpi_addr;
    for (uint16_t i = 0u; i < info->dlpi_phnum; ++i) {
        const oc_elf_phdr_t *ph = &info->dlpi_phdr[i];
        if (ph->p_type != OC_PT_GNU_RELRO) continue;
        uintptr_t memsz = (uintptr_t)ph->p_memsz;
        if (memsz == 0u) continue;
        uintptr_t seg_start = base + (uintptr_t)ph->p_vaddr;
        if (seg_start > UINTPTR_MAX - memsz) continue;
        uintptr_t seg_end = seg_start + memsz;
        if (addr < seg_end && end > seg_start) return 1;
    }
    return 0;
}

/*
 * Resolve a DT_* pointer value from PT_DYNAMIC.
 * glibc (including Mazda v74 glibc 2.13) relocates DT_STRTAB / DT_SYMTAB /
 * DT_JMPREL in-place inside PT_DYNAMIC (adding dlpi_addr); other loaders leave
 * link-time vaddrs. Accept raw directly when [raw, raw + len) lies inside a
 * readable PT_LOAD segment, otherwise rebase by dlpi_addr.
 */
static uintptr_t cp_iap_resolve_dyn_ptr(const oc_dl_phdr_info_t *info, uintptr_t raw, size_t len,
                                        uintptr_t *seg_end_out) {
    if (raw == 0u) return 0u;
    if (cp_iap_find_load_seg(info, raw, len, OC_PF_R, seg_end_out)) return raw;
    uintptr_t rebased = (uintptr_t)info->dlpi_addr + raw;
    if (rebased != raw && cp_iap_find_load_seg(info, rebased, len, OC_PF_R, seg_end_out)) {
        return rebased;
    }
    return 0u;
}

static int cp_iap_sym_is_usleep(const char *strtab, size_t strsz, uint32_t off) {
    if ((size_t)off > strsz || (strsz - (size_t)off) < 7u) return 0;
    const char *s = strtab + off;
    return s[0] == 'u' && s[1] == 's' && s[2] == 'l' && s[3] == 'e' && s[4] == 'e' &&
           s[5] == 'p' && s[6] == '\0';
}

typedef struct {
    void **got_slot;
} oc_iap_phdr_ctx_t;

static int cp_iap_phdr_cb(oc_dl_phdr_info_t *info, size_t size, void *data) {
    if (!info || !data || size < sizeof(oc_dl_phdr_info_t)) return 0;
    if (!info->dlpi_phdr || info->dlpi_phnum == 0u) return 0;
    if (!cp_iap_is_target_dso(info->dlpi_name)) return 0;

    uintptr_t dyn_addr = 0u;
    size_t dyn_sz = 0u;
    for (uint16_t i = 0u; i < info->dlpi_phnum; ++i) {
        const oc_elf_phdr_t *ph = &info->dlpi_phdr[i];
        if (ph->p_type == OC_PT_DYNAMIC) {
            dyn_addr = (uintptr_t)info->dlpi_addr + (uintptr_t)ph->p_vaddr;
            dyn_sz = (size_t)ph->p_memsz;
            break;
        }
    }
    if (dyn_addr == 0u || dyn_sz < sizeof(oc_elf_dyn_t)) return 0;
    if ((dyn_addr & (__alignof__(oc_elf_dyn_t) - 1u)) != 0u) return 0;
    if (!cp_iap_find_load_seg(info, dyn_addr, dyn_sz, OC_PF_R, NULL)) return 0;

    const oc_elf_dyn_t *dyn = (const oc_elf_dyn_t *)dyn_addr;
    size_t max_dyn = dyn_sz / sizeof(oc_elf_dyn_t);

    uintptr_t raw_strtab = 0u;
    uintptr_t raw_symtab = 0u;
    uintptr_t raw_jmprel = 0u;
    size_t strsz = 0u;
    size_t syment = 0u;
    size_t pltrelsz = 0u;
    uintptr_t pltrel = 0u;

    for (size_t i = 0u; i < max_dyn; ++i) {
        intptr_t tag = (intptr_t)dyn[i].d_tag;
        if (tag == OC_DT_NULL) break;
        switch (tag) {
        case OC_DT_STRTAB:
            raw_strtab = (uintptr_t)dyn[i].d_un.d_ptr;
            break;
        case OC_DT_SYMTAB:
            raw_symtab = (uintptr_t)dyn[i].d_un.d_ptr;
            break;
        case OC_DT_STRSZ:
            strsz = (size_t)dyn[i].d_un.d_val;
            break;
        case OC_DT_SYMENT:
            syment = (size_t)dyn[i].d_un.d_val;
            break;
        case OC_DT_JMPREL:
            raw_jmprel = (uintptr_t)dyn[i].d_un.d_ptr;
            break;
        case OC_DT_PLTRELSZ:
            pltrelsz = (size_t)dyn[i].d_un.d_val;
            break;
        case OC_DT_PLTREL:
            pltrel = (uintptr_t)dyn[i].d_un.d_val;
            break;
        default:
            break;
        }
    }

    if (raw_strtab == 0u || raw_symtab == 0u || raw_jmprel == 0u) return 0;
    if (strsz < 7u || syment != sizeof(oc_elf_sym_t)) return 0;
    if (pltrel != OC_DT_REL || pltrelsz < sizeof(oc_elf_rel_t)) return 0;
    if ((pltrelsz & (sizeof(oc_elf_rel_t) - 1u)) != 0u) return 0;

    uintptr_t strtab_addr = cp_iap_resolve_dyn_ptr(info, raw_strtab, strsz, NULL);
    uintptr_t jmprel_addr = cp_iap_resolve_dyn_ptr(info, raw_jmprel, pltrelsz, NULL);
    uintptr_t sym_seg_end = 0u;
    uintptr_t symtab_addr =
        cp_iap_resolve_dyn_ptr(info, raw_symtab, sizeof(oc_elf_sym_t), &sym_seg_end);

    if (strtab_addr == 0u || jmprel_addr == 0u || symtab_addr == 0u) return 0;
    if ((jmprel_addr & (__alignof__(oc_elf_rel_t) - 1u)) != 0u) return 0;
    if ((symtab_addr & (__alignof__(oc_elf_sym_t) - 1u)) != 0u) return 0;
    if (sym_seg_end <= symtab_addr) return 0;

    const char *strtab = (const char *)strtab_addr;
    const oc_elf_rel_t *rels = (const oc_elf_rel_t *)jmprel_addr;
    const oc_elf_sym_t *syms = (const oc_elf_sym_t *)symtab_addr;
    size_t rel_count = pltrelsz / sizeof(oc_elf_rel_t);
    size_t max_syms = (size_t)(sym_seg_end - symtab_addr) / sizeof(oc_elf_sym_t);

    for (size_t i = 0u; i < rel_count; ++i) {
        if (OC_ELF_R_TYPE(rels[i].r_info) != OC_R_ARM_JUMP_SLOT) continue;
        size_t sym_idx = OC_ELF_R_SYM(rels[i].r_info);
        if (sym_idx >= max_syms) continue;
        if (!cp_iap_sym_is_usleep(strtab, strsz, syms[sym_idx].st_name)) continue;

        uintptr_t got_addr = (uintptr_t)info->dlpi_addr + (uintptr_t)rels[i].r_offset;
        if ((got_addr & (sizeof(void *) - 1u)) != 0u) return 0;
        if (!cp_iap_find_load_seg(info, got_addr, sizeof(void *), OC_PF_R | OC_PF_W, NULL)) {
            return 0;
        }
        if (cp_iap_overlaps_relro(info, got_addr, sizeof(void *))) return 0;

        ((oc_iap_phdr_ctx_t *)data)->got_slot = (void **)got_addr;
        return 1;
    }

    return 0;
}

static void cp_iap_ensure_got_patched(void) {
    if (__atomic_load_n(&g_got_patch_state, __ATOMIC_ACQUIRE) == 2) return;
    int expected = 0;
    if (!__atomic_compare_exchange_n(&g_got_patch_state, &expected, 1, 0, __ATOMIC_ACQ_REL,
                                     __ATOMIC_ACQUIRE)) {
        return;
    }

    oc_iap_usleep_fn real_fn = cp_iap_resolve_usleep();
    if (!real_fn) {
        __atomic_store_n(&g_got_patch_state, 2, __ATOMIC_RELEASE);
        return;
    }
    __atomic_store_n(&g_real_usleep, real_fn, __ATOMIC_RELEASE);

    oc_iap_phdr_ctx_t ctx;
    ctx.got_slot = NULL;
    (void)cp_iap_dl_iterate_phdr(cp_iap_phdr_cb, &ctx);
    if (ctx.got_slot) {
        __atomic_store_n(&g_usleep_got_slot, ctx.got_slot, __ATOMIC_RELEASE);
        __atomic_store_n(ctx.got_slot, (void *)(uintptr_t)oc_iap_usleep, __ATOMIC_RELEASE);
    }

    __atomic_store_n(&g_got_patch_state, 2, __ATOMIC_RELEASE);
}

#ifdef OC_CARPLAY_IAP_IDLE_HOST_TEST
void oc_test_iap_idle_reset(void) {
    for (uint32_t i = 0u; i < OC_IAP_SLOTS; ++i) {
        __atomic_store_n(&g_iap_slots[i].tid, 0, __ATOMIC_RELAXED);
        g_iap_slots[i].seq = 0u;
    }
    __atomic_store_n(&g_iap_evict_cursor, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_iap_push_seq, 0u, __ATOMIC_RELAXED);
    __atomic_store_n(&g_usleep_got_slot, NULL, __ATOMIC_RELAXED);
    __atomic_store_n(&g_real_usleep, NULL, __ATOMIC_RELAXED);
    __atomic_store_n(&g_got_patch_state, 0, __ATOMIC_SEQ_CST);
}

void **oc_test_iap_idle_got_slot(void) {
    return __atomic_load_n(&g_usleep_got_slot, __ATOMIC_ACQUIRE);
}
#endif

__attribute__((visibility("default")))
size_t _ZNKSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4sizeEv(const void *q) {
    cp_iap_ensure_got_patched();
    oc_iap_queue_size_fn real_fn = cp_iap_resolve_size();
    if (!real_fn) return 0u;

    uint32_t snap = __atomic_load_n(&g_iap_push_seq, __ATOMIC_ACQUIRE);
    size_t sz = real_fn(q);
    int32_t self = cp_iap_gettid();
    if (sz == 0u) {
        void **slot = __atomic_load_n(&g_usleep_got_slot, __ATOMIC_ACQUIRE);
        if (slot) {
            void *want = (void *)(uintptr_t)oc_iap_usleep;
            if (__atomic_load_n(slot, __ATOMIC_RELAXED) != want) {
                __atomic_store_n(slot, want, __ATOMIC_RELEASE);
            }
            cp_iap_arm(self, snap);
        }
    } else {
        cp_iap_disarm(self);
    }
    return sz;
}

__attribute__((visibility("default")))
void _ZNSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4pushERKS0_(void *q, const void *item) {
    oc_iap_queue_push_fn real_fn = cp_iap_resolve_push();
    if (!real_fn) return;
    real_fn(q, item);
    __atomic_add_fetch(&g_iap_push_seq, 1u, __ATOMIC_RELEASE);
    cp_iap_futex_wake(&g_iap_push_seq);
}

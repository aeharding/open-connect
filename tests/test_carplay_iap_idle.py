"""ASan/UBSan/TSan behavioral and ARMv7 ELF tests for CarPlay iAP2 futex idle wait (#397)."""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
READELF = shutil.which("llvm-readelf") or "/opt/homebrew/opt/llvm/bin/llvm-readelf"

QUEUE_SIZE_SYM = "_ZNKSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4sizeEv"
QUEUE_PUSH_SYM = "_ZNSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4pushERKS0_"

HOST_COMMON_C = r"""
#include <assert.h>
#include <errno.h>
#include <pthread.h>
#include <sched.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

extern size_t _ZNKSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4sizeEv(const void *q);
extern void _ZNSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4pushERKS0_(
    void *q, const void *item);
extern void oc_test_iap_idle_reset(void);
extern void **oc_test_iap_idle_got_slot(void);

typedef size_t (*oc_iap_queue_size_fn)(const void *q);
typedef void (*oc_iap_queue_push_fn)(void *q, const void *item);
typedef int (*oc_iap_usleep_fn)(unsigned int usec);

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

#define PT_LOAD 1u
#define PT_DYNAMIC 2u
#define PT_GNU_RELRO 0x6474e552u
#define PF_W 2u
#define PF_R 4u

#define DT_NULL 0
#define DT_PLTRELSZ 2
#define DT_STRTAB 5
#define DT_SYMTAB 6
#define DT_STRSZ 10
#define DT_SYMENT 11
#define DT_REL 17
#define DT_PLTREL 20
#define DT_JMPREL 23
#define R_ARM_JUMP_SLOT 22u

typedef struct {
    /* Read-only segment (PT_LOAD #0) */
    uint8_t ro_pad[64];
    oc_elf_sym_t syms[4];
    char strtab[64];
    oc_elf_rel_t rels[3];
    /* Read-write segment (PT_LOAD #1) */
    oc_elf_dyn_t dyn[10];
    void *got[4];
} mock_dso_image_t;

static mock_dso_image_t g_dso_img;
static oc_elf_phdr_t g_dso_phdrs[4];
static uint16_t g_dso_phnum;
static const char *g_dso_name = "/tmp/open-connect/feature/blmjcicarplay.so";
static int g_dso_present = 1;

static int g_missing_usleep = 0;
static int g_force_enosys = 0;
static int g_stock_usleep_rc = 0;

static pthread_mutex_t g_stat_mu = PTHREAD_MUTEX_INITIALIZER;
static int g_stock_usleep_calls = 0;
__attribute__((unused)) static unsigned int g_last_stock_usec = 0u;

static pthread_mutex_t g_futex_mu = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t g_futex_cv = PTHREAD_COND_INITIALIZER;
static pthread_cond_t g_park_cv = PTHREAD_COND_INITIALIZER;
__attribute__((unused)) static int g_waiter_parked = 0;
static int g_futex_wait_calls = 0;
static int g_futex_eagain_calls = 0;
static int g_futex_timeout_calls = 0;
static int g_futex_woken_calls = 0;
__attribute__((unused)) static int g_futex_wake_calls = 0;

static pthread_mutex_t g_tid_mu = PTHREAD_MUTEX_INITIALIZER;
static int32_t g_tid_override = 0;
static int32_t g_next_tid = 100;
static struct {
    int used;
    pthread_t pt;
    int32_t tid;
} g_tid_map[32];

static int32_t get_or_assign_tid(void) {
    pthread_mutex_lock(&g_tid_mu);
    if (g_tid_override > 0) {
        int32_t v = g_tid_override;
        pthread_mutex_unlock(&g_tid_mu);
        return v;
    }
    pthread_t self = pthread_self();
    for (int i = 0; i < 32; ++i) {
        if (g_tid_map[i].used && pthread_equal(g_tid_map[i].pt, self)) {
            int32_t v = g_tid_map[i].tid;
            pthread_mutex_unlock(&g_tid_mu);
            return v;
        }
    }
    int32_t assigned = ++g_next_tid;
    for (int i = 0; i < 32; ++i) {
        if (!g_tid_map[i].used) {
            g_tid_map[i].used = 1;
            g_tid_map[i].pt = self;
            g_tid_map[i].tid = assigned;
            break;
        }
    }
    pthread_mutex_unlock(&g_tid_mu);
    return assigned;
}

int32_t mock_iap_gettid(void) {
    return get_or_assign_tid();
}

static int stock_usleep(unsigned int usec) {
    pthread_mutex_lock(&g_stat_mu);
    ++g_stock_usleep_calls;
    g_last_stock_usec = usec;
    int rc = g_stock_usleep_rc;
    pthread_mutex_unlock(&g_stat_mu);
    return rc;
}

static int call_got_usleep(unsigned int usec) {
    void *fn = __atomic_load_n(&g_dso_img.got[1], __ATOMIC_ACQUIRE);
    return ((oc_iap_usleep_fn)(uintptr_t)fn)(usec);
}

static void setup_mock_dso(const char *name, int relocated_dptr, int rw_got, int add_relro,
                           int bad_pltrel, int bad_syment, int bad_strtab_oob,
                           int non_nul_strtab) {
    memset(&g_dso_img, 0, sizeof(g_dso_img));
    memset(g_dso_phdrs, 0, sizeof(g_dso_phdrs));
    g_dso_name = name;
    g_dso_present = 1;

    uintptr_t base = (uintptr_t)&g_dso_img;
    size_t ro_size = offsetof(mock_dso_image_t, dyn);
    size_t rw_off = offsetof(mock_dso_image_t, dyn);
    size_t rw_size = sizeof(mock_dso_image_t) - rw_off;

    /* Strings: [0]="\0", [1]="foo\0", [5]="usleep_other\0", [18]="usleep\0" */
    if (non_nul_strtab) {
        memset(g_dso_img.strtab, 'x', sizeof(g_dso_img.strtab));
        memcpy(g_dso_img.strtab + 58, "usleep", 6); /* missing NUL at end of 64-B table */
    } else {
        memcpy(g_dso_img.strtab + 1, "foo", 4);
        memcpy(g_dso_img.strtab + 5, "usleep_other", 13);
        memcpy(g_dso_img.strtab + 18, "usleep", 7);
    }

    g_dso_img.syms[0].st_name = 0u;
    g_dso_img.syms[1].st_name = 1u;
    g_dso_img.syms[2].st_name = 5u;
    if (bad_strtab_oob) {
        g_dso_img.syms[3].st_name = 1000u;
    } else if (non_nul_strtab) {
        g_dso_img.syms[3].st_name = 58u;
    } else {
        g_dso_img.syms[3].st_name = 18u;
    }

    /* Reloc 0: decoy JUMP_SLOT for "usleep_other" */
    g_dso_img.rels[0].r_offset = (oc_elf_addr_t)offsetof(mock_dso_image_t, got[0]);
    g_dso_img.rels[0].r_info = ((oc_elf_addr_t)2u << 8) | R_ARM_JUMP_SLOT;
    /* Reloc 1: wrong reloc type (21 = R_ARM_GLOB_DAT) for "usleep" */
    g_dso_img.rels[1].r_offset = (oc_elf_addr_t)offsetof(mock_dso_image_t, got[2]);
    g_dso_img.rels[1].r_info = ((oc_elf_addr_t)3u << 8) | 21u;
    /* Reloc 2: real R_ARM_JUMP_SLOT for "usleep" -> got[1] */
    g_dso_img.rels[2].r_offset = (oc_elf_addr_t)offsetof(mock_dso_image_t, got[1]);
    g_dso_img.rels[2].r_info = ((oc_elf_addr_t)3u << 8) | R_ARM_JUMP_SLOT;

    uintptr_t str_off = offsetof(mock_dso_image_t, strtab);
    uintptr_t sym_off = offsetof(mock_dso_image_t, syms);
    uintptr_t rel_off = offsetof(mock_dso_image_t, rels);
    uintptr_t bias = relocated_dptr ? base : 0u;

    g_dso_img.dyn[0].d_tag = DT_STRTAB;
    g_dso_img.dyn[0].d_un.d_ptr = bias + str_off;
    g_dso_img.dyn[1].d_tag = DT_STRSZ;
    g_dso_img.dyn[1].d_un.d_val = sizeof(g_dso_img.strtab);
    g_dso_img.dyn[2].d_tag = DT_SYMTAB;
    g_dso_img.dyn[2].d_un.d_ptr = bias + sym_off;
    g_dso_img.dyn[3].d_tag = DT_SYMENT;
    g_dso_img.dyn[3].d_un.d_val = bad_syment ? (sizeof(oc_elf_sym_t) + 4u) : sizeof(oc_elf_sym_t);
    g_dso_img.dyn[4].d_tag = DT_JMPREL;
    g_dso_img.dyn[4].d_un.d_ptr = bias + rel_off;
    g_dso_img.dyn[5].d_tag = DT_PLTRELSZ;
    g_dso_img.dyn[5].d_un.d_val = sizeof(g_dso_img.rels);
    g_dso_img.dyn[6].d_tag = DT_PLTREL;
    g_dso_img.dyn[6].d_un.d_val = bad_pltrel ? 7u /* DT_RELA */ : DT_REL;
    g_dso_img.dyn[7].d_tag = DT_NULL;

    g_dso_img.got[0] = (void *)(uintptr_t)stock_usleep;
    g_dso_img.got[1] = (void *)(uintptr_t)stock_usleep;
    g_dso_img.got[2] = (void *)(uintptr_t)stock_usleep;

    /* PT_LOAD #0: R */
    g_dso_phdrs[0].p_type = PT_LOAD;
    g_dso_phdrs[0].p_flags = PF_R;
    g_dso_phdrs[0].p_vaddr = 0u;
    g_dso_phdrs[0].p_memsz = ro_size;

    /* PT_LOAD #1: R|W (or R only when testing non-writable GOT fail-open) */
    g_dso_phdrs[1].p_type = PT_LOAD;
    g_dso_phdrs[1].p_flags = rw_got ? (PF_R | PF_W) : PF_R;
    g_dso_phdrs[1].p_vaddr = rw_off;
    g_dso_phdrs[1].p_memsz = rw_size;

    /* PT_DYNAMIC */
    g_dso_phdrs[2].p_type = PT_DYNAMIC;
    g_dso_phdrs[2].p_flags = PF_R | PF_W;
    g_dso_phdrs[2].p_vaddr = offsetof(mock_dso_image_t, dyn);
    g_dso_phdrs[2].p_memsz = sizeof(g_dso_img.dyn);

    g_dso_phnum = 3u;
    if (add_relro) {
        g_dso_phdrs[3].p_type = PT_GNU_RELRO;
        g_dso_phdrs[3].p_flags = PF_R;
        g_dso_phdrs[3].p_vaddr = offsetof(mock_dso_image_t, got);
        g_dso_phdrs[3].p_memsz = sizeof(g_dso_img.got);
        g_dso_phnum = 4u;
    }
}

int mock_iap_dl_iterate_phdr(int (*cb)(oc_dl_phdr_info_t *info, size_t size, void *data),
                             void *data) {
    /* Decoy entries with non-matching basenames must be ignored safely. */
    const char *decoys[] = {
        NULL,
        "",
        "/",
        "/lib/libc.so.6",
        "/jci/carplay/blmjcicarplay.so.bak",
        "/jci/carplay/libblmjcicarplay.so",
    };
    for (size_t i = 0u; i < sizeof(decoys) / sizeof(decoys[0]); ++i) {
        oc_dl_phdr_info_t d;
        memset(&d, 0, sizeof(d));
        d.dlpi_addr = (oc_elf_addr_t)(uintptr_t)&g_dso_img;
        d.dlpi_name = decoys[i];
        d.dlpi_phdr = g_dso_phdrs;
        d.dlpi_phnum = g_dso_phnum;
        if (cb(&d, sizeof(d), data) != 0) return 1;
    }
    if (!g_dso_present) return 0;

    oc_dl_phdr_info_t info;
    memset(&info, 0, sizeof(info));
    info.dlpi_addr = (oc_elf_addr_t)(uintptr_t)&g_dso_img;
    info.dlpi_name = g_dso_name;
    info.dlpi_phdr = g_dso_phdrs;
    info.dlpi_phnum = g_dso_phnum;
    return cb(&info, sizeof(info), data);
}

oc_iap_usleep_fn mock_iap_resolve_usleep(void) {
    return g_missing_usleep ? NULL : stock_usleep;
}

long mock_iap_futex_wait(const uint32_t *uaddr, uint32_t expected, uint32_t timeout_ms) {
    if (__atomic_load_n(&g_force_enosys, __ATOMIC_ACQUIRE)) return -38L;
    pthread_mutex_lock(&g_futex_mu);
    ++g_futex_wait_calls;
    if (__atomic_load_n(uaddr, __ATOMIC_ACQUIRE) != expected) {
        ++g_futex_eagain_calls;
        pthread_mutex_unlock(&g_futex_mu);
        return -11L; /* -EAGAIN */
    }
    struct timespec ts;
    clock_gettime(CLOCK_REALTIME, &ts);
    ts.tv_sec += (time_t)(timeout_ms / 1000u);
    ts.tv_nsec += (long)(timeout_ms % 1000u) * 1000000L;
    if (ts.tv_nsec >= 1000000000L) {
        ts.tv_sec += 1;
        ts.tv_nsec -= 1000000000L;
    }
    g_waiter_parked = 1;
    pthread_cond_broadcast(&g_park_cv);
    int timed_out = 0;
    while (__atomic_load_n(uaddr, __ATOMIC_ACQUIRE) == expected) {
        int rc = pthread_cond_timedwait(&g_futex_cv, &g_futex_mu, &ts);
        if (rc == ETIMEDOUT) {
            timed_out = 1;
            break;
        }
    }
    g_waiter_parked = 0;
    if (timed_out) {
        ++g_futex_timeout_calls;
        pthread_mutex_unlock(&g_futex_mu);
        return -110L; /* -ETIMEDOUT */
    }
    ++g_futex_woken_calls;
    pthread_mutex_unlock(&g_futex_mu);
    return 0L;
}

long mock_iap_futex_wake(const uint32_t *uaddr, uint32_t count) {
    (void)uaddr;
    (void)count;
    pthread_mutex_lock(&g_futex_mu);
    ++g_futex_wake_calls;
    pthread_cond_broadcast(&g_futex_cv);
    pthread_mutex_unlock(&g_futex_mu);
    return 1L;
}

static uint64_t mono_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000ULL + (uint64_t)(ts.tv_nsec / 1000000L);
}
"""

BEHAVIORAL_MAIN_C = r"""
typedef struct {
    size_t count;
    uint32_t items[128];
    size_t head;
    size_t tail;
} mock_queue_t;

static mock_queue_t g_q;
static int g_missing_size = 0;
static int g_missing_push = 0;

static size_t fake_queue_size(const void *q) {
    const mock_queue_t *mq = (const mock_queue_t *)q;
    return mq->count;
}

static void fake_queue_push(void *q, const void *item) {
    mock_queue_t *mq = (mock_queue_t *)q;
    mq->items[mq->tail % 128u] = *(const uint32_t *)item;
    ++mq->tail;
    ++mq->count;
}

oc_iap_queue_size_fn mock_iap_resolve_queue_size(void) {
    return g_missing_size ? NULL : fake_queue_size;
}

oc_iap_queue_push_fn mock_iap_resolve_queue_push(void) {
    return g_missing_push ? NULL : fake_queue_push;
}

static void *delayed_push_worker(void *arg) {
    (void)arg;
    pthread_mutex_lock(&g_futex_mu);
    while (!g_waiter_parked) pthread_cond_wait(&g_park_cv, &g_futex_mu);
    pthread_mutex_unlock(&g_futex_mu);
    uint32_t item = 0x42u;
    _ZNSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4pushERKS0_(&g_q, &item);
    return NULL;
}

int main(void) {
    /* 1. Relocated glibc-style d_ptr: first size() patches GOT slot and empty queue sleeps 50 ms. */
    oc_test_iap_idle_reset();
    memset(&g_q, 0, sizeof(g_q));
    setup_mock_dso("/tmp/open-connect/feature/blmjcicarplay.so", 1, 1, 0, 0, 0, 0, 0);
    assert(g_dso_img.got[1] == (void *)(uintptr_t)stock_usleep);
    assert(_ZNKSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4sizeEv(&g_q) == 0u);
    assert(oc_test_iap_idle_got_slot() == &g_dso_img.got[1]);
    assert(g_dso_img.got[1] != (void *)(uintptr_t)stock_usleep);
    assert(g_dso_img.got[0] == (void *)(uintptr_t)stock_usleep); /* decoy untouched */
    assert(g_dso_img.got[2] == (void *)(uintptr_t)stock_usleep); /* non-JUMP_SLOT untouched */

    uint64_t t0 = mono_ms();
    assert(call_got_usleep(1000u) == 0);
    uint64_t dt_idle = mono_ms() - t0;
    assert(dt_idle >= 35ULL); /* 50 ms idle timeout instead of 1 ms spin */
    assert(g_futex_wait_calls == 1 && g_futex_timeout_calls == 1);
    assert(g_stock_usleep_calls == 0);

    /* Consumed slot: immediate second usleep(1000) without size()==0 (e.g. paused flag) forwards. */
    assert(call_got_usleep(1000u) == 0);
    assert(g_stock_usleep_calls == 1 && g_last_stock_usec == 1000u);
    assert(g_futex_wait_calls == 1);

    /* 2. Push arriving WHILE blocked in usleep(1000) wakes immediately (< 25 ms vs 50 ms). */
    assert(_ZNKSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4sizeEv(&g_q) == 0u);
    pthread_t pusher;
    assert(pthread_create(&pusher, NULL, delayed_push_worker, NULL) == 0);
    uint64_t t1 = mono_ms();
    assert(call_got_usleep(1000u) == 0);
    uint64_t dt_wake = mono_ms() - t1;
    assert(pthread_join(pusher, NULL) == 0);
    assert(g_futex_woken_calls == 1);
    assert(g_futex_timeout_calls == 1); /* did NOT time out */
    assert(dt_wake < 40ULL);
    assert(g_q.count == 1u);

    /* 3. Non-empty size() > 0 disarms and forwards post-WriteCpToDm usleep(1000) to stock. */
    assert(_ZNKSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4sizeEv(&g_q) == 1u);
    int stock_before = g_stock_usleep_calls;
    assert(call_got_usleep(1000u) == 0);
    assert(g_stock_usleep_calls == stock_before + 1 && g_last_stock_usec == 1000u);
    assert(g_futex_wait_calls == 2); /* unchanged */

    /* 4. Lost-wakeup race: push() AFTER size()==0 and BEFORE usleep(1000) -> EAGAIN, zero stall! */
    g_q.count = 0u;
    assert(_ZNKSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4sizeEv(&g_q) == 0u);
    uint32_t race_item = 0x99u;
    _ZNSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4pushERKS0_(&g_q, &race_item);
    uint64_t t2 = mono_ms();
    assert(call_got_usleep(1000u) == 0);
    uint64_t dt_race = mono_ms() - t2;
    assert(g_futex_eagain_calls == 1);
    assert(g_futex_timeout_calls == 1);
    assert(dt_race < 20ULL);

    /* 5. Other usleep(N) (N != 1000) always forwards straight to stock usleep(N). */
    g_q.count = 0u;
    assert(_ZNKSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4sizeEv(&g_q) == 0u);
    g_stock_usleep_rc = -1;
    assert(call_got_usleep(2000u) == -1);
    assert(g_last_stock_usec == 2000u);
    g_stock_usleep_rc = 0;
    assert(call_got_usleep(100u) == 0);
    assert(g_last_stock_usec == 100u);
    assert(call_got_usleep(10000u) == 0);
    assert(g_last_stock_usec == 10000u);
    /* Still armed for usleep(1000), disarm cleanly via non-empty size(). */
    g_q.count = 1u;
    assert(_ZNKSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4sizeEv(&g_q) == 1u);
    stock_before = g_stock_usleep_calls;
    assert(call_got_usleep(1000u) == 0);
    assert(g_stock_usleep_calls == stock_before + 1);

    /* 6. Lazy PLT overwrite self-healing: restoring stock_usleep is healed on next size()==0. */
    __atomic_store_n(&g_dso_img.got[1], (void *)(uintptr_t)stock_usleep, __ATOMIC_RELEASE);
    g_q.count = 0u;
    assert(_ZNKSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4sizeEv(&g_q) == 0u);
    assert(g_dso_img.got[1] != (void *)(uintptr_t)stock_usleep);
    _ZNSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4pushERKS0_(&g_q, &race_item);
    assert(call_got_usleep(1000u) == 0);
    assert(g_futex_eagain_calls == 2);

    /* 7. Slot table eviction across >8 reconnects / exited threads never leaks or degrades. */
    g_q.count = 0u;
    for (int32_t tid = 500; tid < 520; ++tid) {
        g_tid_override = tid;
        assert(_ZNKSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4sizeEv(&g_q) == 0u);
    }
    g_tid_override = 600;
    assert(_ZNKSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4sizeEv(&g_q) == 0u);
    _ZNSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4pushERKS0_(&g_q, &race_item);
    assert(call_got_usleep(1000u) == 0);
    assert(g_futex_eagain_calls == 3);
    g_tid_override = 0;

    /* 8. -ENOSYS from futex_wait falls back cleanly to stock usleep(1000). */
    g_q.count = 0u;
    g_force_enosys = 1;
    stock_before = g_stock_usleep_calls;
    assert(_ZNKSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4sizeEv(&g_q) == 0u);
    assert(call_got_usleep(1000u) == 0);
    assert(g_stock_usleep_calls == stock_before + 1 && g_last_stock_usec == 1000u);
    g_force_enosys = 0;

    /* 9. Unrelocated link-time offset d_ptr + stock path /jci/carplay/blmjcicarplay.so. */
    oc_test_iap_idle_reset();
    g_q.count = 0u;
    setup_mock_dso("/jci/carplay/blmjcicarplay.so", 0, 1, 0, 0, 0, 0, 0);
    assert(_ZNKSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4sizeEv(&g_q) == 0u);
    assert(oc_test_iap_idle_got_slot() == &g_dso_img.got[1]);
    assert(g_dso_img.got[1] != (void *)(uintptr_t)stock_usleep);

    /* Exact basename "blmjcicarplay.so" (no slash). */
    oc_test_iap_idle_reset();
    setup_mock_dso("blmjcicarplay.so", 1, 1, 0, 0, 0, 0, 0);
    assert(_ZNKSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4sizeEv(&g_q) == 0u);
    assert(oc_test_iap_idle_got_slot() == &g_dso_img.got[1]);

    /* 10. Fail-open guards: NULL usleep, RELRO GOT, read-only GOT, bad DT_PLTREL, bad DT_SYMENT,
     *     OOB st_name, non-NUL dynstr, missing DSO, missing queue symbols. */
    oc_test_iap_idle_reset();
    g_missing_usleep = 1;
    setup_mock_dso("/jci/carplay/blmjcicarplay.so", 1, 1, 0, 0, 0, 0, 0);
    assert(_ZNKSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4sizeEv(&g_q) == 0u);
    assert(oc_test_iap_idle_got_slot() == NULL);
    assert(g_dso_img.got[1] == (void *)(uintptr_t)stock_usleep);
    g_missing_usleep = 0;

    /* RELRO covers GOT -> fail open */
    oc_test_iap_idle_reset();
    setup_mock_dso("/jci/carplay/blmjcicarplay.so", 1, 1, 1, 0, 0, 0, 0);
    assert(_ZNKSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4sizeEv(&g_q) == 0u);
    assert(oc_test_iap_idle_got_slot() == NULL);
    assert(g_dso_img.got[1] == (void *)(uintptr_t)stock_usleep);

    /* Overflowing PT_GNU_RELRO segment bounds -> fail closed (refuse GOT patch) */
    oc_test_iap_idle_reset();
    setup_mock_dso("/jci/carplay/blmjcicarplay.so", 1, 1, 1, 0, 0, 0, 0);
    g_dso_phdrs[3].p_memsz = ~(oc_elf_addr_t)0u;
    assert(_ZNKSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4sizeEv(&g_q) == 0u);
    assert(oc_test_iap_idle_got_slot() == NULL);
    assert(g_dso_img.got[1] == (void *)(uintptr_t)stock_usleep);

    /* Non-writable GOT PT_LOAD -> fail open */
    oc_test_iap_idle_reset();
    setup_mock_dso("/jci/carplay/blmjcicarplay.so", 1, 0, 0, 0, 0, 0, 0);
    assert(_ZNKSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4sizeEv(&g_q) == 0u);
    assert(oc_test_iap_idle_got_slot() == NULL);

    /* Wrong DT_PLTREL -> fail open */
    oc_test_iap_idle_reset();
    setup_mock_dso("/jci/carplay/blmjcicarplay.so", 1, 1, 0, 1, 0, 0, 0);
    assert(_ZNKSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4sizeEv(&g_q) == 0u);
    assert(oc_test_iap_idle_got_slot() == NULL);

    /* Wrong DT_SYMENT -> fail open */
    oc_test_iap_idle_reset();
    setup_mock_dso("/jci/carplay/blmjcicarplay.so", 1, 1, 0, 0, 1, 0, 0);
    assert(_ZNKSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4sizeEv(&g_q) == 0u);
    assert(oc_test_iap_idle_got_slot() == NULL);

    /* Out-of-bounds st_name -> fail open without ASan OOB read */
    oc_test_iap_idle_reset();
    setup_mock_dso("/jci/carplay/blmjcicarplay.so", 1, 1, 0, 0, 0, 1, 0);
    assert(_ZNKSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4sizeEv(&g_q) == 0u);
    assert(oc_test_iap_idle_got_slot() == NULL);

    /* Non-NUL-terminated dynstr at table end -> fail open without ASan OOB read */
    oc_test_iap_idle_reset();
    setup_mock_dso("/jci/carplay/blmjcicarplay.so", 1, 1, 0, 0, 0, 0, 1);
    assert(_ZNKSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4sizeEv(&g_q) == 0u);
    assert(oc_test_iap_idle_got_slot() == NULL);

    /* DSO absent -> fail open */
    oc_test_iap_idle_reset();
    setup_mock_dso("/jci/carplay/blmjcicarplay.so", 1, 1, 0, 0, 0, 0, 0);
    g_dso_present = 0;
    assert(_ZNKSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4sizeEv(&g_q) == 0u);
    assert(oc_test_iap_idle_got_slot() == NULL);
    g_dso_present = 1;

    /* Missing queue::size / queue::push real symbols -> safe no-op */
    g_missing_size = 1;
    g_missing_push = 1;
    assert(_ZNKSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4sizeEv(&g_q) == 0u);
    _ZNSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4pushERKS0_(&g_q, &race_item);

    puts("CARPLAY_IAP_IDLE_ASAN_OK");
    return 0;
}
"""

TSAN_MAIN_C = r"""
#define TOTAL_ITEMS 10000u
#define RING_CAP 1024u

typedef struct {
    uint32_t buf[RING_CAP];
    size_t head;
    size_t tail;
    size_t count;
} tsan_queue_t;

static pthread_mutex_t g_q_mu = PTHREAD_MUTEX_INITIALIZER;
static tsan_queue_t g_q;
static int g_stop_bg = 0;

static size_t fake_queue_size(const void *q) {
    return ((const tsan_queue_t *)q)->count;
}

static void fake_queue_push(void *q, const void *item) {
    tsan_queue_t *tq = (tsan_queue_t *)q;
    assert(tq->count < RING_CAP);
    tq->buf[tq->tail % RING_CAP] = *(const uint32_t *)item;
    ++tq->tail;
    ++tq->count;
}

oc_iap_queue_size_fn mock_iap_resolve_queue_size(void) { return fake_queue_size; }
oc_iap_queue_push_fn mock_iap_resolve_queue_push(void) { return fake_queue_push; }

/* Simulates WifiTransportReadServer::run() main loop verbatim:
 *   lock -> size() -> if 0: unlock -> usleep(1000)
 *                   -> else: front/pop -> unlock -> usleep(1000) */
static void *reader_thread(void *arg) {
    (void)arg;
    uint32_t expected = 0u;
    while (expected < TOTAL_ITEMS) {
        pthread_mutex_lock(&g_q_mu);
        size_t sz = _ZNKSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4sizeEv(&g_q);
        if (sz == 0u) {
            pthread_mutex_unlock(&g_q_mu);
            assert(call_got_usleep(1000u) == 0);
            continue;
        }
        uint32_t val = g_q.buf[g_q.head % RING_CAP];
        ++g_q.head;
        --g_q.count;
        pthread_mutex_unlock(&g_q_mu);
        assert(val == expected);
        ++expected;
        /* Post-WriteCpToDm usleep(1000) must pass through to stock_usleep (unarmed). */
        assert(call_got_usleep(1000u) == 0);
    }
    return NULL;
}

/* Simulates WifiTransportReadServer::AddToIAPDataList() pushing 10,000 items with
 * varied pacing so both futex-wake (parked) and EAGAIN (raced) paths fire heavily. */
static void *producer_thread(void *arg) {
    (void)arg;
    for (uint32_t i = 0u; i < TOTAL_ITEMS; ++i) {
        for (;;) {
            pthread_mutex_lock(&g_q_mu);
            if (g_q.count < RING_CAP - 1u) {
                _ZNSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4pushERKS0_(&g_q, &i);
                pthread_mutex_unlock(&g_q_mu);
                break;
            }
            pthread_mutex_unlock(&g_q_mu);
            sched_yield();
        }
        if ((i & 0x7fu) == 0u) {
            /* Brief nap lets reader drain the queue and hit FUTEX_WAIT + EAGAIN paths. */
            usleep(100);
        }
    }
    return NULL;
}

/* Simulates unrelated blmjcicarplay.so threads (IntervalThread, WriteServer, etc.)
 * hammering the same patched usleep GOT slot concurrently under TSan. */
static void *bg_usleep_thread(void *arg) {
    (void)arg;
    while (!__atomic_load_n(&g_stop_bg, __ATOMIC_ACQUIRE)) {
        assert(call_got_usleep(1000u) == 0);
        assert(call_got_usleep(2000u) == 0);
        sched_yield();
    }
    return NULL;
}

int main(void) {
    oc_test_iap_idle_reset();
    memset(&g_q, 0, sizeof(g_q));
    setup_mock_dso("/tmp/open-connect/feature/blmjcicarplay.so", 1, 1, 0, 0, 0, 0, 0);

    /* Prime GOT patch before spawning background usleep callers (also races cleanly if concurrent). */
    pthread_t rd, pr, bg1, bg2;
    uint64_t t0 = mono_ms();
    assert(pthread_create(&rd, NULL, reader_thread, NULL) == 0);
    assert(pthread_create(&pr, NULL, producer_thread, NULL) == 0);
    assert(pthread_create(&bg1, NULL, bg_usleep_thread, NULL) == 0);
    assert(pthread_create(&bg2, NULL, bg_usleep_thread, NULL) == 0);

    assert(pthread_join(pr, NULL) == 0);
    assert(pthread_join(rd, NULL) == 0);
    __atomic_store_n(&g_stop_bg, 1, __ATOMIC_RELEASE);
    assert(pthread_join(bg1, NULL) == 0);
    assert(pthread_join(bg2, NULL) == 0);
    uint64_t elapsed = mono_ms() - t0;

    assert(oc_test_iap_idle_got_slot() == &g_dso_img.got[1]);
    assert(g_q.count == 0u);
    assert(g_futex_wake_calls == (int)TOTAL_ITEMS);
    /* Zero lost wakeups: 10,000 push/pop cycles must exercise futex wait/wake
     * without accumulating 50 ms stalls (allow <= 5 timeouts under heavy CI load). */
    assert(g_futex_wait_calls > 0);
    assert(g_futex_woken_calls + g_futex_eagain_calls > 0);
    assert(g_futex_timeout_calls <= 5);
    assert(elapsed < 5000ULL);
    assert(g_stock_usleep_calls >= (int)TOTAL_ITEMS);

    printf("CARPLAY_IAP_IDLE_TSAN_OK waits=%d woken=%d eagain=%d timeouts=%d ms=%llu\n",
           g_futex_wait_calls, g_futex_woken_calls, g_futex_eagain_calls, g_futex_timeout_calls,
           (unsigned long long)elapsed);
    return 0;
}
"""


@unittest.skipUnless(shutil.which("clang"), "Clang required")
class CarPlayIapIdleFutex(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name).resolve()

    @unittest.skipUnless(Path(READELF).is_file(), "llvm-readelf required")
    def test_armv7_object_and_linked_so_elf_constraints(self):
        obj = self.folder / "carplay-iap-idle.o"
        cmd = [
            "clang",
            "--target=armv7-none-eabi",
            "-march=armv7-a",
            "-marm",
            "-mfloat-abi=hard",
            "-mfpu=vfpv3",
            "-Oz",
            "-ffreestanding",
            "-fno-builtin",
            "-fPIC",
            "-fvisibility=hidden",
            "-fno-unwind-tables",
            "-fno-asynchronous-unwind-tables",
            "-fno-stack-protector",
            "-ftrivial-auto-var-init=zero",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-Wshadow",
            "-Wformat=2",
            "-Wundef",
            "-Wstrict-prototypes",
            "-Wold-style-definition",
            "-Wnull-dereference",
            "-Wimplicit-fallthrough",
            "-Wdouble-promotion",
            "-Wpointer-arith",
            "-Wconditional-uninitialized",
            "-c",
            str(ROOT / "cmu/features/carplay/iap-idle.c"),
            "-o",
            str(obj),
        ]
        subprocess.run(cmd, check=True, capture_output=True, text=True)

        sec = subprocess.check_output([READELF, "-S", str(obj)], text=True)
        self.assertNotIn(".init_array", sec)
        self.assertNotIn(".fini_array", sec)
        self.assertNotIn(" .data ", sec)

        rel_obj = subprocess.check_output([READELF, "-r", str(obj)], text=True)
        self.assertNotIn("R_ARM_TLS_", rel_obj)

        syms = subprocess.check_output([READELF, "-s", str(obj)], text=True)
        defined_globals = set()
        undefined_globals = set()
        for ln in syms.splitlines():
            parts = ln.split()
            if len(parts) >= 8 and parts[4] == "GLOBAL":
                name = parts[7]
                if parts[6] == "UND":
                    undefined_globals.add(name)
                else:
                    defined_globals.add(name)
        self.assertEqual(defined_globals, {QUEUE_SIZE_SYM, QUEUE_PUSH_SYM})
        self.assertEqual(undefined_globals, {"dlsym", "dl_iterate_phdr"})
        self.assertNotIn("__aeabi_", syms)

        # Build the full linked carplay-dialog.so and verify all Mazda glibc 2.13 ELF invariants.
        out = self.folder / "build"
        shim = out / "carplay-dialog.so"
        subprocess.run(
            ["make", f"OUT={out}", str(shim)],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertTrue(shim.is_file())

        so_sec = subprocess.check_output([READELF, "-S", str(shim)], text=True)
        self.assertNotIn(".rel.dyn", so_sec)
        self.assertNotIn(".init_array", so_sec)
        self.assertNotIn(".fini_array", so_sec)

        so_dyn = subprocess.check_output([READELF, "-d", str(shim)], text=True)
        self.assertNotIn("RELCOUNT", so_dyn)
        self.assertNotIn("TEXTREL", so_dyn)
        self.assertNotIn("INIT_ARRAY", so_dyn)
        self.assertIn("BIND_NOW", so_dyn)

        so_rel = subprocess.check_output([READELF, "-r", str(shim)], text=True)
        self.assertNotIn("R_ARM_RELATIVE", so_rel)
        self.assertNotIn("R_ARM_TLS_", so_rel)

        so_syms = subprocess.check_output([READELF, "--dyn-syms", str(shim)], text=True)
        self.assertNotIn("__aeabi_", so_syms)
        exported = set()
        for ln in so_syms.splitlines():
            parts = ln.split()
            if len(parts) >= 8 and parts[4] == "GLOBAL" and parts[6] != "UND":
                exported.add(parts[7].split("@", 1)[0])
        self.assertIn(QUEUE_SIZE_SYM, exported)
        self.assertIn(QUEUE_PUSH_SYM, exported)
        self.assertNotIn("oc_iap_usleep", exported)

    def test_host_asan_ubsan_behavioral_got_patching_and_lost_wakeup(self):
        harness = self.folder / "harness_asan.c"
        harness.write_text(HOST_COMMON_C + BEHAVIORAL_MAIN_C)
        exe = self.folder / "carplay_iap_idle_asan"
        cmd = [
            "clang",
            "-O1",
            "-g",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-fsanitize=address,undefined",
            "-DOC_CARPLAY_IAP_IDLE_HOST_TEST",
            str(ROOT / "cmu/features/carplay/iap-idle.c"),
            str(harness),
            "-lpthread",
            "-o",
            str(exe),
        ]
        if sys.platform == "darwin":
            cmd.append("-fno-omit-frame-pointer")
        comp = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(comp.returncode, 0, comp.stdout + comp.stderr)
        res = subprocess.run([str(exe)], capture_output=True, text=True, timeout=15)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("CARPLAY_IAP_IDLE_ASAN_OK", res.stdout)

    def test_host_tsan_multithreaded_10k_stress_zero_races_zero_lost_wakeups(self):
        harness = self.folder / "harness_tsan.c"
        harness.write_text(HOST_COMMON_C + TSAN_MAIN_C)
        exe = self.folder / "carplay_iap_idle_tsan"
        cmd = [
            "clang",
            "-O1",
            "-g",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-fsanitize=thread",
            "-DOC_CARPLAY_IAP_IDLE_HOST_TEST",
            str(ROOT / "cmu/features/carplay/iap-idle.c"),
            str(harness),
            "-lpthread",
            "-o",
            str(exe),
        ]
        if sys.platform == "darwin":
            cmd.append("-fno-omit-frame-pointer")
        comp = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(comp.returncode, 0, comp.stdout + comp.stderr)
        res = subprocess.run([str(exe)], capture_output=True, text=True, timeout=20)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("CARPLAY_IAP_IDLE_TSAN_OK", res.stdout, res.stderr)


if __name__ == "__main__":
    unittest.main()

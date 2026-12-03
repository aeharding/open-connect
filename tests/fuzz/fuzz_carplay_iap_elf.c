/* SPDX-License-Identifier: AGPL-3.0-or-later */
/*
 * libFuzzer harness for cmu/features/carplay/iap-idle.c's ELF PT_LOAD /
 * PT_DYNAMIC / PT_GNU_RELRO / DT_JMPREL / DT_SYMTAB / DT_STRTAB GOT parser
 * and lock-free per-TID slot state machine.
 */
#include <assert.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wunused-function"
#include "../../cmu/features/carplay/iap-idle.c"
#pragma clang diagnostic pop

/* Mock callbacks required by OC_CARPLAY_IAP_IDLE_HOST_TEST. */
static oc_dl_phdr_info_t g_fuzz_phdr_info;
static size_t g_fuzz_phdr_size;
static int g_fuzz_dso_present;
static size_t g_fuzz_queue_len;
static int32_t g_fuzz_tid = 101;
static long g_fuzz_futex_rc = 0;

static size_t fuzz_real_queue_size(const void *q) {
    (void)q;
    return g_fuzz_queue_len;
}

static void fuzz_real_queue_push(void *q, const void *item) {
    (void)q;
    (void)item;
}

static int fuzz_real_usleep(unsigned int usec) {
    (void)usec;
    return 0;
}

oc_iap_queue_size_fn mock_iap_resolve_queue_size(void) { return fuzz_real_queue_size; }
oc_iap_queue_push_fn mock_iap_resolve_queue_push(void) { return fuzz_real_queue_push; }
oc_iap_usleep_fn mock_iap_resolve_usleep(void) { return fuzz_real_usleep; }

int mock_iap_dl_iterate_phdr(int (*cb)(oc_dl_phdr_info_t *info, size_t size, void *data),
                             void *data) {
    if (!g_fuzz_dso_present || !cb) return 0;
    return cb(&g_fuzz_phdr_info, g_fuzz_phdr_size, data);
}

int32_t mock_iap_gettid(void) { return g_fuzz_tid; }

long mock_iap_futex_wait(const uint32_t *uaddr, uint32_t expected, uint32_t timeout_ms) {
    (void)uaddr;
    (void)expected;
    (void)timeout_ms;
    return g_fuzz_futex_rc;
}

long mock_iap_futex_wake(const uint32_t *uaddr, uint32_t count) {
    (void)uaddr;
    (void)count;
    return 1;
}

static uint32_t r_le32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static uint64_t r_le64(const uint8_t *p) {
    return (uint64_t)r_le32(p) | ((uint64_t)r_le32(p + 4u) << 32);
}

/*
 * Wire format for fuzz inputs:
 *   byte 0: flags
 *     bit 0..1: name mode (0=blmjcicarplay.so, 1=/jci/carplay/blmjcicarplay.so,
 *                          2=other.so, 3=fuzz string)
 *     bit 2:    relocate in-bounds DT_STRTAB/DT_SYMTAB/DT_JMPREL d_ptr by dlpi_addr
 *     bit 3:    non-zero vaddr bias (tests ELF modular dlpi_addr + p_vaddr arithmetic)
 *     bit 4:    invoke full queue::size / GOT patch / usleep / queue::push lifecycle
 *     bit 5:    use raw 64-bit vaddr/memsz for non-PT_LOAD phdrs (tests overflow paths)
 *   byte 1: phnum (0..12)
 *   bytes 2..2+phnum*10: compact phdr descriptors:
 *     [0] type_sel: 0=PT_LOAD, 1=PT_DYNAMIC, 2=PT_GNU_RELRO, 3=other
 *     [1] p_flags
 *     [2..5] vaddr_lo (u32)
 *     [6..9] memsz_lo (u32)
 *   remaining bytes: backing ELF image buffer (allocated to exact size for ASan redzones).
 */
int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size) {
    if (size > 65536u) size = 65536u;

    /* Always exercise cp_iap_is_target_dso on a NUL-terminated copy of prefix. */
    size_t nlen = size < 64u ? size : 64u;
    char *fuzz_name = (char *)malloc(nlen + 1u);
    if (!fuzz_name) abort();
    if (nlen > 0u) memcpy(fuzz_name, data, nlen);
    fuzz_name[nlen] = '\0';
    (void)cp_iap_is_target_dso(fuzz_name);

    if (size < 2u) {
        oc_iap_phdr_ctx_t ctx = {NULL};
        oc_dl_phdr_info_t empty = {0u, "blmjcicarplay.so", NULL, 0u};
        (void)cp_iap_phdr_cb(&empty, sizeof(empty), &ctx);
        (void)cp_iap_phdr_cb(&empty, 0u, &ctx);
        (void)cp_iap_phdr_cb(NULL, sizeof(empty), &ctx);
        free(fuzz_name);
        return 0;
    }

    uint8_t flags = data[0];
    uint16_t phnum = (uint16_t)(data[1] % 13u);
    size_t hdr_bytes = 2u + (size_t)phnum * 10u;
    if (hdr_bytes > size) {
        phnum = (uint16_t)((size - 2u) / 10u);
        hdr_bytes = 2u + (size_t)phnum * 10u;
    }

    size_t img_len = size - hdr_bytes;
    uint8_t *img = (uint8_t *)malloc(img_len);
    uint8_t dummy = 0u;
    if (img_len > 0u) {
        if (!img) abort();
        memcpy(img, data + hdr_bytes, img_len);
    }
    uintptr_t img_base = (uintptr_t)(img ? img : &dummy);

    /* Optional link-time vaddr bias: dlpi_addr = img_base - bias (standard ELF ABI). */
    uintptr_t vaddr_bias = (flags & 0x08u) ? (uintptr_t)0x40000000u : 0u;
    uintptr_t dlpi_addr = img_base - vaddr_bias;

    oc_elf_phdr_t *phdrs = NULL;
    if (phnum > 0u) {
        phdrs = (oc_elf_phdr_t *)calloc(phnum, sizeof(oc_elf_phdr_t));
        if (!phdrs) abort();
    }

    size_t dyn_off_in_img = 0u;
    size_t dyn_len_in_img = 0u;
    int have_inbounds_dyn = 0;

    for (uint16_t i = 0u; i < phnum; ++i) {
        const uint8_t *d = data + 2u + (size_t)i * 10u;
        uint8_t tsel = d[0] & 3u;
        uint32_t pflags = d[1] & 7u;
        uint32_t raw_v = r_le32(d + 2u);
        uint32_t raw_m = r_le32(d + 6u);

        if (tsel == 0u) {
            /* PT_LOAD truthfully describes mapped slices of img [0, img_len]. */
            phdrs[i].p_type = OC_PT_LOAD;
            phdrs[i].p_flags = pflags;
            if (img_len > 0u) {
                size_t off = (size_t)(raw_v % (uint32_t)(img_len + 1u));
                size_t max_m = img_len - off;
                size_t msz = (raw_m == 0u) ? 0u : (size_t)(raw_m % (uint32_t)(max_m + 1u));
                phdrs[i].p_vaddr = (oc_elf_addr_t)(vaddr_bias + off);
                phdrs[i].p_memsz = (oc_elf_addr_t)msz;
                phdrs[i].p_filesz = (oc_elf_addr_t)msz;
            }
        } else {
            if (tsel == 1u) phdrs[i].p_type = OC_PT_DYNAMIC;
            else if (tsel == 2u) phdrs[i].p_type = OC_PT_GNU_RELRO;
            else phdrs[i].p_type = 0x12340000u + d[0];
            phdrs[i].p_flags = pflags;

            if ((flags & 0x20u) && (d[0] & 0x80u)) {
                /* Extreme/overflowing address & size edge cases (e.g. near UINTPTR_MAX). */
                uint64_t big_v = (d[0] & 0x40u) ? (UINT64_MAX - (uint64_t)(raw_v & 0xffffu))
                                                : (uint64_t)raw_v;
                uint64_t big_m = (d[0] & 0x20u) ? (UINT64_MAX - (uint64_t)(raw_m & 0xffffu))
                                                : (uint64_t)raw_m;
                phdrs[i].p_vaddr = (oc_elf_addr_t)big_v;
                phdrs[i].p_memsz = (oc_elf_addr_t)big_m;
            } else if (img_len > 0u && !(d[0] & 0x10u)) {
                /* In-bounds offset into img so PT_DYNAMIC / PT_GNU_RELRO hit deep parsing. */
                size_t off = (size_t)(raw_v % (uint32_t)(img_len + 1u));
                size_t max_m = img_len - off;
                size_t msz = (size_t)(raw_m % (uint32_t)(max_m + 1u));
                phdrs[i].p_vaddr = (oc_elf_addr_t)(vaddr_bias + off);
                phdrs[i].p_memsz = (oc_elf_addr_t)msz;
                if (tsel == 1u && !have_inbounds_dyn && msz >= sizeof(oc_elf_dyn_t)) {
                    dyn_off_in_img = off;
                    dyn_len_in_img = msz;
                    have_inbounds_dyn = 1;
                }
            } else {
                phdrs[i].p_vaddr = (oc_elf_addr_t)raw_v;
                phdrs[i].p_memsz = (oc_elf_addr_t)raw_m;
            }
        }
    }

    /* Optional glibc-style in-place relocation of DT_STRTAB/DT_SYMTAB/DT_JMPREL. */
    if ((flags & 0x04u) && have_inbounds_dyn && img != NULL &&
        ((img_base + dyn_off_in_img) & (__alignof__(oc_elf_dyn_t) - 1u)) == 0u) {
        oc_elf_dyn_t *dyn = (oc_elf_dyn_t *)(img + dyn_off_in_img);
        size_t n_dyn = dyn_len_in_img / sizeof(oc_elf_dyn_t);
        for (size_t i = 0u; i < n_dyn; ++i) {
            if (dyn[i].d_tag == OC_DT_NULL) break;
            if (dyn[i].d_tag == OC_DT_STRTAB || dyn[i].d_tag == OC_DT_SYMTAB ||
                dyn[i].d_tag == OC_DT_JMPREL) {
                uintptr_t v = (uintptr_t)dyn[i].d_un.d_ptr;
                if (v > 0u && v < img_len) {
                    dyn[i].d_un.d_ptr = (oc_elf_addr_t)(img_base + v);
                }
            }
        }
    }

    const char *dso_name = "blmjcicarplay.so";
    if ((flags & 3u) == 1u) dso_name = "/tmp/open-connect/feature/blmjcicarplay.so";
    else if ((flags & 3u) == 2u) dso_name = "/usr/lib/libc.so.6";
    else if ((flags & 3u) == 3u) dso_name = fuzz_name;

    oc_dl_phdr_info_t info;
    info.dlpi_addr = (oc_elf_addr_t)dlpi_addr;
    info.dlpi_name = dso_name;
    info.dlpi_phdr = phdrs;
    info.dlpi_phnum = phnum;

    oc_iap_phdr_ctx_t ctx = {NULL};
    int found = cp_iap_phdr_cb(&info, sizeof(info), &ctx);
    if (found) {
        /* Postcondition: any accepted GOT slot MUST lie strictly inside writable img,
         * MUST be pointer-aligned, and MUST fail closed if any PT_GNU_RELRO overlaps
         * or has an overflowing address range. */
        assert(ctx.got_slot != NULL);
        uintptr_t gaddr = (uintptr_t)ctx.got_slot;
        assert((gaddr & (sizeof(void *) - 1u)) == 0u);
        assert(img != NULL && img_len >= sizeof(void *));
        assert(gaddr >= img_base && gaddr <= img_base + img_len - sizeof(void *));
        assert(!cp_iap_overlaps_relro(&info, gaddr, sizeof(void *)));
        for (uint16_t i = 0u; i < phnum; ++i) {
            if (phdrs[i].p_type == OC_PT_GNU_RELRO && phdrs[i].p_memsz > 0u) {
                uintptr_t rs = dlpi_addr + (uintptr_t)phdrs[i].p_vaddr;
                assert(rs <= UINTPTR_MAX - (uintptr_t)phdrs[i].p_memsz);
                uintptr_t re = rs + (uintptr_t)phdrs[i].p_memsz;
                assert(!(gaddr < re && gaddr + sizeof(void *) > rs));
            }
        }
    }

    /* Also exercise full GOT patch + queue::size / oc_iap_usleep / queue::push lifecycle. */
    if (flags & 0x10u) {
        oc_test_iap_idle_reset();
        g_fuzz_phdr_info = info;
        g_fuzz_phdr_size = sizeof(info);
        g_fuzz_dso_present = 1;
        g_fuzz_queue_len = (flags & 0x40u) ? 1u : 0u;
        g_fuzz_tid = (int32_t)((flags & 0x0fu) + 1);
        g_fuzz_futex_rc = (flags & 0x80u) ? -38L : 0L;

        int dummy_q = 0;
        (void)_ZNKSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4sizeEv(&dummy_q);
        void **slot = oc_test_iap_idle_got_slot();
        if (slot) {
            uintptr_t saddr = (uintptr_t)slot;
            assert(img != NULL && saddr >= img_base && saddr <= img_base + img_len - sizeof(void *));
            oc_iap_usleep_fn fn = (oc_iap_usleep_fn)(uintptr_t)(*slot);
            assert(fn == oc_iap_usleep);
            (void)fn(OC_IAP_TARGET_USEC);
            (void)fn(500u);
            _ZNSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4pushERKS0_(&dummy_q, &dummy_q);
        }
        oc_test_iap_idle_reset();
    }

    /* Direct helper fuzzing with arbitrary 64-bit inputs (from unmutated data, independent of ASLR). */
    if (img_len >= 16u) {
        uintptr_t raw_a = (uintptr_t)r_le64(data + hdr_bytes);
        size_t raw_l = (size_t)r_le64(data + hdr_bytes + 8u);
        (void)cp_iap_find_load_seg(&info, raw_a, raw_l, OC_PF_R, NULL);
        (void)cp_iap_overlaps_relro(&info, raw_a, raw_l);
    }

    free(phdrs);
    free(img);
    free(fuzz_name);
    return 0;
}

/* SPDX-License-Identifier: AGPL-3.0-or-later */
/*
 * libFuzzer harness for Open Connect installer core parsers:
 *   - oc-manifest.c: oc_manifest, oc_fields, oc_fields_line, oc_one_line,
 *                    oc_key, oc_leaf, oc_hex, oc_uuid, oc_decimal, oc_join
 *   - oc-config.c:   oc_config, oc_prefs_parse, oc_prefs_write, oc_catalog_load,
 *                    oc_access, oc_metadata_mode, oc_lookup_vui_pin
 *   - oc-root.c:     oc_prefs_preset_apply, oc_prefs_preset_write
 *   - oc-record.c:   oc_record_parse_any
 *   - oc-plan.c:     oc_meta_parse, oc_meta_text, oc_plan_parent,
 *                    oc_plan_absent_fields, oc_plan_rows
 *   - oc-guard.c:    oc_mounts_next, oc_version_region_text
 *   - oc-aa-ctl.c:   aa_parse_paired_resp, aa_find_bool_tri
 *   - api.c:         HTTP POST /control, body fields, aa_transport_reply, media_offer
 */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include "../../cmu/installer/core/oc-core.h"

#include <assert.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wunused-function"
#include "../../cmu/installer/core/oc-record.c"
#include "../../cmu/installer/core/oc-plan.c"
#include "../../cmu/installer/core/oc-aa-ctl.c"
#pragma clang diagnostic pop

extern int fuzz_installer_http_run(const uint8_t *data, size_t size, int mode);

static char *dup_cstr(const uint8_t *data, size_t size) {
    char *buf = (char *)malloc(size + 1u);
    if (!buf) abort();
    if (size > 0u) memcpy(buf, data, size);
    buf[size] = '\0';
    return buf;
}

static char g_plan_fixture_dir[128];
static int g_plan_dir_fd = -1;

static void cleanup_plan_fixture(void) {
    if (g_plan_dir_fd >= 0) {
        close(g_plan_dir_fd);
        g_plan_dir_fd = -1;
    }
    if (g_plan_fixture_dir[0]) {
        char fpath[160];
        size_t n = strlen(g_plan_fixture_dir);
        if (n + 3u < sizeof(fpath)) {
            memcpy(fpath, g_plan_fixture_dir, n);
            fpath[n] = '/';
            fpath[n + 1u] = 'f';
            fpath[n + 2u] = '\0';
            (void)unlink(fpath);
        }
        (void)rmdir(g_plan_fixture_dir);
        g_plan_fixture_dir[0] = '\0';
    }
}

static int get_plan_fixture_dir(void) {
    if (g_plan_dir_fd >= 0) return g_plan_dir_fd;
    char tmpl[] = "/tmp/oc-fuzz-plan-XXXXXX";
    if (!mkdtemp(tmpl)) return -1;
    size_t n = strlen(tmpl);
    if (n >= sizeof(g_plan_fixture_dir)) return -1;
    memcpy(g_plan_fixture_dir, tmpl, n + 1u);

    int dfd = open(g_plan_fixture_dir, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (dfd < 0) {
        (void)rmdir(g_plan_fixture_dir);
        g_plan_fixture_dir[0] = '\0';
        return -1;
    }
    int ffd = openat(dfd, "f", O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
    if (ffd >= 0) {
        ssize_t wr = write(ffd, "ok\n", 3u);
        (void)wr;
        close(ffd);
    }
    g_plan_dir_fd = dfd;
    atexit(cleanup_plan_fixture);
    return g_plan_dir_fd;
}

static void init_fixed_catalog(char cat_storage[512], OcCatalog *cat) {
    static const char kCatalog[] =
        "android-auto|Android Auto|1|AA_SVC|enable aa|disable aa\n"
        "pandora|Pandora|1|PANDORA_SVC|enable p|disable p\n"
        "siriusxm|SiriusXM|1|SXM_SVC|enable s|disable s\n";
    size_t n = sizeof(kCatalog) - 1u;
    memcpy(cat_storage, kCatalog, n + 1u);
    int ok = oc_catalog_load(cat_storage, (unsigned)n, cat);
    assert(ok == 1);
}

static void fuzz_manifest_mode(const uint8_t *data, size_t size) {
    char *b0 = dup_cstr(data, size);
    OcManifest mf;
    if (oc_manifest(b0, &mf, 0)) {
        assert(mf.count > 0u && mf.count <= OC_MEMBERS);
        for (unsigned i = 0u; i < mf.count; ++i) {
            assert(oc_digest(&mf, mf.rows[i].name) == mf.rows[i].digest);
        }
    }
    free(b0);

    char *b1 = dup_cstr(data, size);
    if (oc_manifest(b1, &mf, 1)) {
        assert(mf.count > 0u && mf.count <= OC_MEMBERS);
        (void)oc_digest(&mf, "root/manager.so");
    }
    free(b1);

    char *b2 = dup_cstr(data, size);
    (void)oc_key(b2);
    (void)oc_leaf(b2);
    (void)oc_uuid(b2);
    (void)oc_hex(b2, 64u);
    (void)oc_hex(b2, 32u);
    oc_u64 dec = 0u;
    if (oc_decimal(b2, &dec)) {
        char dec_buf[24];
        oc_u64_dec(dec, dec_buf);
        oc_u64 dec2 = 0u;
        assert(oc_decimal(dec_buf, &dec2) && dec2 == dec);
    }
    free(b2);
}

static void fuzz_config_active_mode(const uint8_t *data, size_t size) {
    char *b0 = dup_cstr(data, size);
    char *f[OC_CONFIG_FLAGS];
    char svc_digest[65];
    (void)oc_config(b0, f, 1, svc_digest);
    free(b0);

    char *b1 = dup_cstr(data, size);
    OcPrefs prefs;
    if (oc_prefs_parse(b1, NULL, 1, &prefs)) {
        assert(prefs.is_oc2 == 1);
        assert(prefs.svc_count >= 1u && prefs.svc_count <= 16u);
        /* Build a synthetic matching catalog to exercise oc_prefs_write round-trip. */
        OcCatalog cat;
        cat.count = prefs.svc_count;
        for (unsigned i = 0u; i < prefs.svc_count; ++i) {
            cat.rows[i].id = prefs.svc_ids[i];
            cat.rows[i].label = "lbl";
            cat.rows[i].def = "1";
            cat.rows[i].enable = "e";
            cat.rows[i].disable = "d";
        }
        char out[1024];
        if (oc_prefs_write(&cat, &prefs, out, sizeof(out))) {
            OcPrefs prefs2;
            assert(oc_prefs_parse(out, &cat, 1, &prefs2) == 1);
        }
    }
    free(b1);
}

static void fuzz_config_baseline_access_mode(const uint8_t *data, size_t size) {
    char *b0 = dup_cstr(data, size);
    char *f[OC_CONFIG_FLAGS];
    (void)oc_config(b0, f, 0, NULL);
    free(b0);

    char *b1 = dup_cstr(data, size);
    char *af[6];
    (void)oc_access(b1, af);
    free(b1);

    char *b2 = dup_cstr(data, size);
    unsigned mode = 0u, uid = 0u, gid = 0u;
    (void)oc_metadata_mode(b2, &mode, &uid, &gid);
    free(b2);
}

static void fuzz_catalog_mode(const uint8_t *data, size_t size) {
    char *b0 = dup_cstr(data, size);
    OcCatalog cat;
    int ok = oc_catalog_load(b0, (unsigned)size, &cat);
    if (ok) {
        assert(cat.count >= 1u && cat.count <= 16u);
    }
    free(b0);

    /* Also test catalog + OC2 prefs split on first NUL byte if present. */
    const uint8_t *nul = (size > 0u) ? (const uint8_t *)memchr(data, 0, size) : NULL;
    if (nul) {
        size_t clen = (size_t)(nul - data);
        size_t plen = size - clen - 1u;
        char *cb = dup_cstr(data, clen);
        OcCatalog cat2;
        if (oc_catalog_load(cb, (unsigned)clen, &cat2)) {
            char *pb = dup_cstr(nul + 1, plen);
            OcPrefs prefs;
            if (oc_prefs_parse(pb, &cat2, 1, &prefs)) {
                char out[1024];
                (void)oc_prefs_write(&cat2, &prefs, out, sizeof(out));
            }
            free(pb);
        }
        free(cb);
    }
}

static void fuzz_preset_mode(const uint8_t *data, size_t size) {
    char cat_storage[512];
    OcCatalog cat;
    init_fixed_catalog(cat_storage, &cat);

    OcPrefs prefs;
    memset(&prefs, 0, sizeof(prefs));
    prefs.is_oc2 = 1;
    prefs.package = "0000000000000000000000000000000000000000000000000000000000000000";
    prefs.touch = "0";
    prefs.warning = "0";
    prefs.nvram = "absent";
    prefs.metadata = "0755:0:0";
    prefs.base = "0";
    prefs.wireless = "0";
    prefs.aa_density = "0";
    prefs.aa_touch = "0";
    prefs.aa_wireless = "0";
    prefs.aa_svc = "1";
    prefs.autoshow = "0";
    prefs.carplay_enhanced = "0";
    prefs.carplay_hd = "0";
    prefs.source_order = "0";
    prefs.menu_loop = "0";
    prefs.hold_scroll = "0";
    prefs.hud_nav = "0";
    prefs.prefer_wireless = "0";
    prefs.pandora = "1";
    prefs.svc_count = cat.count;
    for (unsigned i = 0u; i < cat.count; ++i) {
        prefs.svc_ids[i] = cat.rows[i].id;
        prefs.svc_vals[i] = "1";
    }

    char *b0 = dup_cstr(data, size);
    unsigned changed = 0u;
    if (oc_prefs_preset_apply(b0, (unsigned)size, &cat, &prefs, &changed)) {
        char out[1024];
        assert(oc_prefs_preset_write(&cat, &prefs, out, sizeof(out)) == 1);
        /* Round-trip: applying exported preset onto itself must succeed with changed == 0. */
        unsigned changed2 = 999u;
        assert(oc_prefs_preset_apply(out, oc_length(out), &cat, &prefs, &changed2) == 1);
        assert(changed2 == 0u);
    }
    free(b0);
}

static void fuzz_record_mode(const uint8_t *data, size_t size) {
    char *b0 = dup_cstr(data, size);
    char *f[13];
    (void)oc_record_parse_any(b0, f);
    free(b0);
}

static void fuzz_plan_mode(const uint8_t *data, size_t size) {
    /* 1. Direct field/meta/parent parsing on arbitrary line input. */
    char *b0 = dup_cstr(data, size);
    char *f[13];
    if (oc_fields(b0, f, 13u) == 13u) {
        int parent = -1;
        const char *rel = NULL;
        (void)oc_plan_parent(1, 2, f[1], &parent, &rel);
        (void)oc_plan_absent_fields(f);
        OcMeta meta;
        if (oc_meta_parse(f + 3, &meta)) {
            char mtext[131];
            unsigned n = oc_meta_text(mtext, &meta);
            assert(n > 0u && n < sizeof(mtext));
        }
    }
    free(b0);

    /* 2. Full oc_plan_rows() over bounded pipe against read-only fixture dir. */
    if (size > 0u && size <= 4096u) {
        int dfd = get_plan_fixture_dir();
        if (dfd >= 0) {
            int pfd[2] = {-1, -1};
            if (pipe(pfd) == 0) {
                (void)fcntl(pfd[1], F_SETFL, O_NONBLOCK);
                ssize_t wr = write(pfd[1], data, size);
                (void)wr;
                close(pfd[1]);
                (void)oc_plan_rows(dfd, dfd, pfd[0], -1, 0);
                close(pfd[0]);
            }
        }
    }
}

static void fuzz_guard_vui_mode(const uint8_t *data, size_t size) {
    char *b0 = dup_cstr(data, size);
    char *cur = b0;
    char *f[6];
    int mr = 0;
    while ((mr = oc_mounts_next(&cur, f)) > 0) {
        (void)oc_equal(f[0], "/dev/ffx01p1");
    }
    free(b0);

    char *b1 = dup_cstr(data, size);
    OcRegion reg = oc_version_region_text(b1);
    (void)oc_region_name(reg);
    free(b1);

    char *b2 = dup_cstr(data, size);
    char pin[65];
    (void)oc_lookup_vui_pin(b2, "vui_plugin_audio.so", pin);
    free(b2);
}

static void fuzz_aa_ctl_mode(const uint8_t *data, size_t size) {
    char *b0 = dup_cstr(data, size);
    OcAaDev devs[12];
    int n = aa_parse_paired_resp(b0, devs, 12u);
    if (n >= 0) {
        assert(n <= 12);
        for (int i = 0; i < n; ++i) {
            assert(devs[i].id > 0u && devs[i].id < 100u);
            assert(devs[i].mac[17] == '\0');
        }
    }
    (void)aa_find_bool_tri(b0);
    free(b0);
}

static void fuzz_misc_primitives_mode(const uint8_t *data, size_t size) {
    /* Chunked SHA-256 vs one-shot SHA-256 equivalence. */
    OcHash h1, h2;
    char d1[65], d2[65];
    oc_hash_init(&h1);
    oc_hash_add(&h1, data, (unsigned)size);
    oc_hash_finish(&h1, d1);

    oc_hash_init(&h2);
    size_t pos = 0u;
    size_t step = 1u;
    while (pos < size) {
        size_t take = (size - pos < step) ? (size - pos) : step;
        oc_hash_add(&h2, data + pos, (unsigned)take);
        pos += take;
        step = (step * 3u + 1u) & 127u;
        if (step == 0u) step = 1u;
    }
    oc_hash_finish(&h2, d2);
    assert(oc_equal(d1, d2) == 1);

    char *b0 = dup_cstr(data, size);
    (void)oc_no_cntrl(b0);
    char *f[8];
    (void)oc_fields_line(b0, f, 8u);
    free(b0);

    char *b1 = dup_cstr(data, size);
    char out[64];
    unsigned at = 0u;
    out[0] = '\0';
    (void)oc_append(out, sizeof(out), &at, b1);
    (void)oc_join(out, sizeof(out), b1, "/tail");
    free(b1);
}

int LLVMFuzzerInitialize(int *argc, char ***argv) {
    (void)argc;
    (void)argv;
    (void)get_plan_fixture_dir();
    return 0;
}

int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size) {
    if (size == 0u) {
        static const uint8_t empty[1] = {0};
        fuzz_manifest_mode(empty, 0u);
        fuzz_config_active_mode(empty, 0u);
        fuzz_config_baseline_access_mode(empty, 0u);
        fuzz_catalog_mode(empty, 0u);
        fuzz_preset_mode(empty, 0u);
        fuzz_record_mode(empty, 0u);
        fuzz_plan_mode(empty, 0u);
        fuzz_guard_vui_mode(empty, 0u);
        fuzz_aa_ctl_mode(empty, 0u);
        (void)fuzz_installer_http_run(empty, 0u, 0);
        (void)fuzz_installer_http_run(empty, 0u, 2);
        fuzz_misc_primitives_mode(empty, 0u);
        return 0;
    }

    if (size > 65536u) size = 65536u;
    uint8_t sel = data[0];
    const uint8_t *payload = data + 1u;
    size_t plen = size - 1u;

    switch (sel % 12u) {
    case 0u:
        fuzz_manifest_mode(payload, plen);
        break;
    case 1u:
        fuzz_config_active_mode(payload, plen);
        break;
    case 2u:
        fuzz_config_baseline_access_mode(payload, plen);
        break;
    case 3u:
        fuzz_catalog_mode(payload, plen);
        break;
    case 4u:
        fuzz_preset_mode(payload, plen);
        break;
    case 5u:
        fuzz_record_mode(payload, plen);
        break;
    case 6u:
        fuzz_plan_mode(payload, plen);
        break;
    case 7u:
        fuzz_guard_vui_mode(payload, plen);
        break;
    case 8u:
        fuzz_aa_ctl_mode(payload, plen);
        break;
    case 9u:
        (void)fuzz_installer_http_run(payload, plen, 0);
        break;
    case 10u:
        (void)fuzz_installer_http_run(payload, plen, 1);
        break;
    default:
        (void)fuzz_installer_http_run(payload, plen, 2);
        fuzz_misc_primitives_mode(payload, plen);
        break;
    }
    return 0;
}

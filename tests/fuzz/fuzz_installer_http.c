/* SPDX-License-Identifier: AGPL-3.0-or-later */
/*
 * In-memory harness wrapper for cmu/installer/api.c's HTTP/control request,
 * aa_transport_reply, and media_offer parsers.
 *
 * Isolates all fd/filesystem syscalls inside api.c so fuzz_installer_parsers
 * exercises the exact unmodified HTTP & control-body parser in memory with
 * zero disk I/O or subprocess spawns.
 */
#include "../../cmu/installer/core/oc-core.h"

#include <stddef.h>
#include <stdint.h>
#include <string.h>

enum {
    FUZZ_FD_TOKEN = 100,
    FUZZ_FD_OFFER = 101,
    FUZZ_FD_TRANSPORT = 102,
    FUZZ_FD_DIR = 103
};

static const uint8_t *g_http_in;
static size_t g_http_len;
static size_t g_http_pos;
static int g_http_chunked;
static unsigned g_http_eintr_tick;

static const uint8_t *g_aux_buf;
static size_t g_aux_len;
static size_t g_aux_pos;
static int g_aux_mode; /* 0 = fixed valid token/offer, 1 = fuzz transport, 2 = fuzz offer */

static size_t g_tok_pos;
static const char kFuzzToken[34] = "0123456789abcdef0123456789abcdef\n";
static const char kFuzzOffer[49] = "session-abc123|0123456789abcdef0123456789abcdef\n";
static const char kFuzzSession[] = "/tmp/open-connect/sessions/session-abc123";
static const char kFuzzTokPath[] = "/tmp/open-connect/sessions/session-abc123/token";

static long fuzz_http_oc_openat(int parent, const char *path, unsigned options, unsigned mode) {
    (void)parent;
    (void)mode;
    if (!path) return -2;
    if (options & OC_DIRECTORY) return FUZZ_FD_DIR;
    if (strcmp(path, kFuzzTokPath) == 0) {
        g_tok_pos = 0u;
        return FUZZ_FD_TOKEN;
    }
    if (strcmp(path, "/tmp/open-connect/sessions/session-abc123/offer") == 0) {
        g_aux_pos = 0u;
        return FUZZ_FD_OFFER;
    }
    if (strcmp(path, "/tmp/open-connect/aa-transport") == 0) {
        g_aux_pos = 0u;
        return FUZZ_FD_TRANSPORT;
    }
    return -2;
}

static long fuzz_http_oc_read(int fd, void *p, unsigned n) {
    if (!p || n == 0u) return 0;
    if (fd == 0) {
        if (g_http_chunked && (++g_http_eintr_tick % 7u) == 0u) {
            return -4; /* EINTR */
        }
        if (g_http_pos >= g_http_len) return 0;
        size_t rem = g_http_len - g_http_pos;
        size_t take = rem < (size_t)n ? rem : (size_t)n;
        if (g_http_chunked) {
            size_t cap = (size_t)((g_http_eintr_tick % 7u) + 1u);
            if (take > cap) take = cap;
        }
        memcpy(p, g_http_in + g_http_pos, take);
        g_http_pos += take;
        return (long)take;
    }
    if (fd == FUZZ_FD_TOKEN) {
        size_t total = 33u;
        if (g_tok_pos >= total) return 0;
        size_t rem = total - g_tok_pos;
        size_t take = rem < (size_t)n ? rem : (size_t)n;
        memcpy(p, kFuzzToken + g_tok_pos, take);
        g_tok_pos += take;
        return (long)take;
    }
    if (fd == FUZZ_FD_OFFER) {
        const uint8_t *src = (g_aux_mode == 2 && g_aux_buf) ? g_aux_buf : (const uint8_t *)kFuzzOffer;
        size_t total = (g_aux_mode == 2 && g_aux_buf) ? g_aux_len : 48u;
        if (g_aux_pos >= total) return 0;
        size_t rem = total - g_aux_pos;
        size_t take = rem < (size_t)n ? rem : (size_t)n;
        memcpy(p, src + g_aux_pos, take);
        g_aux_pos += take;
        return (long)take;
    }
    if (fd == FUZZ_FD_TRANSPORT) {
        if (!g_aux_buf || g_aux_pos >= g_aux_len) return 0;
        size_t rem = g_aux_len - g_aux_pos;
        size_t take = rem < (size_t)n ? rem : (size_t)n;
        memcpy(p, g_aux_buf + g_aux_pos, take);
        g_aux_pos += take;
        return (long)take;
    }
    return -9;
}

static long fuzz_http_oc_close(int fd) {
    (void)fd;
    return 0;
}

static long fuzz_http_oc_metadata(int fd, const char *path, OcMeta *m) {
    (void)fd;
    if (!m) return -22;
    memset(m, 0, sizeof(*m));
    if (path && strcmp(path, "closed") == 0) return -2;
    if (path && strcmp(path, "/tmp/open-connect/feature/aa-wireless.on") == 0) {
        m->mode = OC_REGULAR | 0600u;
        return 0;
    }
    if (!path && fd == FUZZ_FD_TRANSPORT) {
        m->mode = OC_REGULAR | 0600u;
        m->uid = 1000u;
        m->gid = 1000u;
        m->size = (oc_u64)g_aux_len;
        return 0;
    }
    return -2;
}

static long fuzz_http_oc_readlink(int folder, const char *name, char *out, unsigned capacity) {
    (void)folder;
    if (!name || !out || capacity == 0u) return -22;
    if (strcmp(name, "/tmp/open-connect/runtime") == 0 ||
        strcmp(name, "/tmp/open-connect/usb-runtime") == 0) {
        size_t n = strlen(kFuzzSession);
        if (n > (size_t)capacity) n = (size_t)capacity;
        memcpy(out, kFuzzSession, n);
        return (long)n;
    }
    return -2;
}

static int fuzz_http_oc_text_fd(int fd, char *out, unsigned capacity) {
    if (!out || capacity == 0u) return -1;
    unsigned used = 0u;
    while (used + 1u < capacity) {
        long r = fuzz_http_oc_read(fd, out + used, capacity - 1u - used);
        if (r < 0) return -1;
        if (r == 0) break;
        used += (unsigned)r;
    }
    out[used] = '\0';
    return (int)used;
}

static long fuzz_http_oc_owner(void) { return 1000L; }
static long fuzz_http_oc_group(void) { return 1000L; }

static int fuzz_http_oc_write_all(int fd, const void *input, unsigned n) {
    (void)fd;
    (void)input;
    (void)n;
    return 1;
}

static int fuzz_http_oc_api_handle(const char *token_path, const char *rev, const char *op,
                                   const char *arg, const char *exp, const char *des) {
    (void)token_path;
    (void)rev;
    (void)op;
    (void)arg;
    (void)exp;
    (void)des;
    return OC_API_DONE;
}

static int fuzz_http_oc_aa_ctl_handle(const char *token_path, const char *action, const char *id_str) {
    (void)token_path;
    (void)action;
    (void)id_str;
    return 1;
}

static int fuzz_http_oc_api_cli(int argc, char **argv) {
    (void)argc;
    (void)argv;
    return 0;
}

#define oc_openat fuzz_http_oc_openat
#define oc_read fuzz_http_oc_read
#define oc_close fuzz_http_oc_close
#define oc_metadata fuzz_http_oc_metadata
#define oc_readlink fuzz_http_oc_readlink
#define oc_text_fd fuzz_http_oc_text_fd
#define oc_owner fuzz_http_oc_owner
#define oc_group fuzz_http_oc_group
#define oc_write_all fuzz_http_oc_write_all
#define oc_api_handle fuzz_http_oc_api_handle
#define oc_aa_ctl_handle fuzz_http_oc_aa_ctl_handle
#define oc_api_cli fuzz_http_oc_api_cli
#define oc_stat(fd, m) fuzz_http_oc_metadata((fd), 0, (m))
#define main fuzz_http_api_main_unused

#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wunused-function"
#include "../../cmu/installer/api.c"
#pragma clang diagnostic pop

#undef main
#undef oc_stat
#undef oc_api_cli
#undef oc_aa_ctl_handle
#undef oc_api_handle
#undef oc_write_all
#undef oc_group
#undef oc_owner
#undef oc_text_fd
#undef oc_readlink
#undef oc_metadata
#undef oc_close
#undef oc_read
#undef oc_openat

int fuzz_installer_http_run(const uint8_t *data, size_t size, int mode) {
    g_http_in = data;
    g_http_len = size;
    g_http_pos = 0u;
    g_http_chunked = (mode == 1);
    g_http_eintr_tick = 0u;

    if (mode == 2) {
        /* Directly fuzz aa_transport_reply() and media_offer() parsers. */
        g_aux_buf = data;
        g_aux_len = size;
        g_aux_pos = 0u;
        g_aux_mode = 1;
        aa_transport_reply(kFuzzTokPath);

        g_aux_pos = 0u;
        g_aux_mode = 2;
        media_offer(kFuzzTokPath);
        return 0;
    }

    g_aux_buf = data;
    g_aux_len = size;
    g_aux_pos = 0u;
    g_aux_mode = 0;

    char prog[] = "api";
    char tok_arg[64];
    memcpy(tok_arg, kFuzzTokPath, sizeof(kFuzzTokPath));
    char *argv[3] = {prog, tok_arg, NULL};
    (void)run(2, argv);
    return 0;
}

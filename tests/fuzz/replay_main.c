/* SPDX-License-Identifier: AGPL-3.0-or-later */
/*
 * Deterministic standalone corpus replay driver for libFuzzer targets.
 *
 * Compiles with plain `clang -fsanitize=address,undefined` (no libFuzzer
 * runtime required) on both Ubuntu CI and macOS so every checked-in corpus
 * input and synthetic edge case is replayed under ASan + UBSan.
 */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

extern int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size);

static int replay_file(const char *path) {
    FILE *fp = fopen(path, "rb");
    if (!fp) {
        fprintf(stderr, "replay_main: failed to open %s\n", path);
        return 1;
    }
    if (fseek(fp, 0, SEEK_END) != 0) {
        fprintf(stderr, "replay_main: fseek failed for %s\n", path);
        fclose(fp);
        return 1;
    }
    long raw_size = ftell(fp);
    if (raw_size < 0) {
        fprintf(stderr, "replay_main: ftell failed for %s\n", path);
        fclose(fp);
        return 1;
    }
    if (fseek(fp, 0, SEEK_SET) != 0) {
        fprintf(stderr, "replay_main: rewind failed for %s\n", path);
        fclose(fp);
        return 1;
    }

    size_t size = (size_t)raw_size;
    /* Allocate exact size (including 0) so ASan places a tight redzone
     * immediately after the buffer to catch 1-byte over-reads. */
    uint8_t *buf = (uint8_t *)malloc(size);
    uint8_t dummy = 0u;
    const uint8_t *input = buf;
    if (size > 0u) {
        if (!buf) {
            fprintf(stderr, "replay_main: OOM allocating %zu bytes for %s\n", size, path);
            fclose(fp);
            return 1;
        }
        size_t got = fread(buf, 1u, size, fp);
        if (got != size) {
            fprintf(stderr, "replay_main: short read (%zu/%zu) for %s\n", got, size, path);
            free(buf);
            fclose(fp);
            return 1;
        }
    } else if (!buf) {
        input = &dummy;
    }
    fclose(fp);

    int rc = LLVMFuzzerTestOneInput(input, size);
    free(buf);
    if (rc != 0) {
        fprintf(stderr, "replay_main: target returned %d for %s\n", rc, path);
        return 1;
    }
    return 0;
}

int main(int argc, char **argv) {
    if (argc < 2) {
        fprintf(stderr, "usage: %s <corpus-file> [<corpus-file> ...]\n", argv[0]);
        return 2;
    }
    for (int i = 1; i < argc; ++i) {
        if (replay_file(argv[i]) != 0) {
            return 1;
        }
    }
    return 0;
}

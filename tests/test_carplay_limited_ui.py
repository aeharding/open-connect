"""Host ASan/UBSan behavioral and ARMv7 object ABI tests for CarPlay LimitedUI unlock (#365)."""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
READELF = shutil.which("llvm-readelf") or "/opt/homebrew/opt/llvm/bin/llvm-readelf"


@unittest.skipUnless(shutil.which("clang"), "Clang required")
class CarPlayLimitedUiUnlock(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name).resolve()

    @unittest.skipUnless(Path(READELF).is_file(), "llvm-readelf required")
    def test_armv7_object_exports_and_zero_libc_imports(self):
        obj = self.folder / "carplay-limited-ui.o"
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
            str(ROOT / "cmu/features/carplay/limited-ui.c"),
            "-o",
            str(obj),
        ]
        subprocess.run(cmd, check=True, capture_output=True, text=True)

        sec = subprocess.check_output([READELF, "-S", str(obj)], text=True)
        self.assertNotIn(".init_array", sec)
        self.assertNotIn(".fini_array", sec)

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
        self.assertEqual(defined_globals, {"CarPlayStart", "CarPlayInputSetLimitedUI"})
        self.assertEqual(undefined_globals, {"dlsym"})
        self.assertNotIn("__aeabi_", syms)

    def test_host_behavioral_passthrough_override_suppression_and_null_safety(self):
        harness = self.folder / "harness.c"
        harness.write_text(
            r"""
#include <assert.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

extern int CarPlayStart(void *handle, uint64_t dev_id, const void *start_info,
                        void *cb, void *ctx);
extern int CarPlayInputSetLimitedUI(void *handle, int limited_ui);

typedef int (*oc_cp_start_fn)(void *handle, uint64_t dev_id, const void *start_info,
                              void *cb, void *ctx);
typedef int (*oc_cp_set_limited_ui_fn)(void *handle, int limited_ui);

typedef struct {
    int32_t night_mode;
    int32_t limited_ui;
    uint32_t rest[7];
} start_info_t;

_Static_assert(sizeof(start_info_t) == 36u, "start_info_t must be 36 B");

static int g_enabled = 0;
static int g_start_missing = 0;
static int g_set_missing = 0;

static int g_start_calls = 0;
static int g_start_rc = 0;
static void *g_start_handle = NULL;
static uint64_t g_start_dev_id = 0u;
static const void *g_start_info_ptr = NULL;
static int g_start_had_info = 0;
static uint8_t g_start_info_bytes[36];
static void *g_start_cb = NULL;
static void *g_start_ctx = NULL;

static int g_set_calls = 0;
static int g_set_rc = 0;
static void *g_set_handle = NULL;
static int g_set_val = -999;

static int fake_carplay_start(void *handle, uint64_t dev_id, const void *start_info,
                              void *cb, void *ctx) {
    ++g_start_calls;
    g_start_handle = handle;
    g_start_dev_id = dev_id;
    g_start_info_ptr = start_info;
    g_start_cb = cb;
    g_start_ctx = ctx;
    if (start_info != NULL) {
        assert(((uintptr_t)start_info % 4u) == 0u || !g_enabled);
        g_start_had_info = 1;
        memcpy(g_start_info_bytes, start_info, sizeof(g_start_info_bytes));
    } else {
        g_start_had_info = 0;
        memset(g_start_info_bytes, 0xaa, sizeof(g_start_info_bytes));
    }
    return g_start_rc;
}

static int fake_set_limited_ui(void *handle, int limited_ui) {
    ++g_set_calls;
    g_set_handle = handle;
    g_set_val = limited_ui;
    return g_set_rc;
}

int mock_cp_unlimited_ui_enabled(void) { return g_enabled; }
oc_cp_start_fn mock_resolve_carplay_start(void) {
    return g_start_missing ? NULL : fake_carplay_start;
}
oc_cp_set_limited_ui_fn mock_resolve_carplay_set_limited_ui(void) {
    return g_set_missing ? NULL : fake_set_limited_ui;
}

static start_info_t make_info(int32_t night_mode, int32_t limited_ui) {
    start_info_t info;
    info.night_mode = night_mode;
    info.limited_ui = limited_ui;
    for (uint32_t i = 0u; i < 7u; ++i) {
        info.rest[i] = 0x10203040u + (i * 0x01010101u);
    }
    return info;
}

int main(void) {
    void *const kHandle = (void *)(uintptr_t)0x12340000u;
    void *const kCb = (void *)(uintptr_t)0x56780000u;
    void *const kCtx = (void *)(uintptr_t)0x9abc0000u;
    const uint64_t kDevId = 0x1122334455667788ULL;

    /* 1. Flag OFF: CarPlayStart forwards exact pointer and bytes unchanged. */
    g_enabled = 0;
    const int32_t lvals[3] = {1, -1, 0};
    const int32_t nvals[3] = {1, -1, 0};
    for (int i = 0; i < 3; ++i) {
        start_info_t info = make_info(nvals[i], lvals[i]);
        start_info_t snap = info;
        g_start_rc = (i == 1) ? -6705 : 0;
        int rc = CarPlayStart(kHandle, kDevId, &info, kCb, kCtx);
        assert(rc == g_start_rc);
        assert(g_start_calls == i + 1);
        assert(g_start_handle == kHandle);
        assert(g_start_dev_id == kDevId);
        assert(g_start_info_ptr == &info);
        assert(g_start_cb == kCb);
        assert(g_start_ctx == kCtx);
        assert(g_start_had_info == 1);
        assert(memcmp(g_start_info_bytes, &snap, 36u) == 0);
        assert(memcmp(&info, &snap, 36u) == 0);
    }

    /* 2. Flag OFF: NULL start_info and CarPlayInputSetLimitedUI pass straight through. */
    g_start_rc = 0;
    assert(CarPlayStart(kHandle, kDevId, NULL, kCb, kCtx) == 0);
    assert(g_start_calls == 4 && g_start_info_ptr == NULL && g_start_had_info == 0);

    g_set_rc = 0;
    assert(CarPlayInputSetLimitedUI(kHandle, 1) == 0);
    assert(g_set_calls == 1 && g_set_handle == kHandle && g_set_val == 1);
    g_set_rc = -6718;
    assert(CarPlayInputSetLimitedUI(kHandle, -1) == -6718);
    assert(g_set_calls == 2 && g_set_val == -1);
    g_set_rc = 0;
    assert(CarPlayInputSetLimitedUI(kHandle, 0) == 0);
    assert(g_set_calls == 3 && g_set_val == 0);

    /* 3. Flag ON: CarPlayStart forces limitedUI (1, -1, 0) -> 0 without mutating caller,
     *    preserving nightMode (+0x00) and all remaining 28 bytes (+0x08..+0x23) verbatim. */
    g_enabled = 1;
    for (int i = 0; i < 3; ++i) {
        start_info_t info = make_info(nvals[i], lvals[i]);
        start_info_t snap = info;
        start_info_t expected = info;
        expected.limited_ui = 0;
        g_start_rc = (i == 2) ? -6709 : 0;
        int prev_calls = g_start_calls;
        int rc = CarPlayStart(kHandle, kDevId ^ (uint64_t)i, &info, kCb, kCtx);
        assert(rc == g_start_rc);
        assert(g_start_calls == prev_calls + 1);
        assert(g_start_handle == kHandle);
        assert(g_start_dev_id == (kDevId ^ (uint64_t)i));
        assert(g_start_cb == kCb);
        assert(g_start_ctx == kCtx);
        assert(g_start_info_ptr != NULL && g_start_info_ptr != &info);
        assert(g_start_had_info == 1);
        assert(memcmp(g_start_info_bytes, &expected, 36u) == 0);
        assert(memcmp(&info, &snap, 36u) == 0);
    }

    /* 4. Flag ON: NULL start_info stays NULL without crashing. */
    g_start_rc = 0;
    int calls_before_null = g_start_calls;
    assert(CarPlayStart(kHandle, kDevId, NULL, kCb, kCtx) == 0);
    assert(g_start_calls == calls_before_null + 1);
    assert(g_start_info_ptr == NULL && g_start_had_info == 0);

    /* 5. Flag ON: unaligned start_info copies cleanly into aligned stack buffer under UBSan. */
    uint8_t raw_buf[40];
    memset(raw_buf, 0x55, sizeof(raw_buf));
    start_info_t src_unaligned = make_info(1, 1);
    start_info_t exp_unaligned = src_unaligned;
    exp_unaligned.limited_ui = 0;
    memcpy(raw_buf + 1, &src_unaligned, 36u);
    uint8_t raw_snap[40];
    memcpy(raw_snap, raw_buf, sizeof(raw_buf));
    g_start_rc = 0;
    assert(CarPlayStart(kHandle, kDevId, raw_buf + 1, kCb, kCtx) == 0);
    assert(g_start_info_ptr != (const void *)(raw_buf + 1));
    assert(((uintptr_t)g_start_info_ptr % 4u) == 0u);
    assert(memcmp(g_start_info_bytes, &exp_unaligned, 36u) == 0);
    assert(memcmp(raw_buf, raw_snap, sizeof(raw_buf)) == 0);

    /* 6. Flag ON: CarPlayInputSetLimitedUI suppresses non-zero (returning 0) and forwards 0. */
    int set_before = g_set_calls;
    g_set_rc = -999;
    assert(CarPlayInputSetLimitedUI(kHandle, 1) == 0);
    assert(CarPlayInputSetLimitedUI(kHandle, -1) == 0);
    assert(CarPlayInputSetLimitedUI(kHandle, 2) == 0);
    assert(g_set_calls == set_before);

    g_set_rc = 0;
    assert(CarPlayInputSetLimitedUI(kHandle, 0) == 0);
    assert(g_set_calls == set_before + 1 && g_set_handle == kHandle && g_set_val == 0);
    g_set_rc = -6718;
    assert(CarPlayInputSetLimitedUI(kHandle, 0) == -6718);
    assert(g_set_calls == set_before + 2 && g_set_val == 0);

    /* 7. Missing real symbols (dlsym NULL) return -6700 cleanly without crashing,
     *    while suppressed limited_ui != 0 when flag ON still returns 0. */
    g_start_missing = 1;
    g_set_missing = 1;
    start_info_t info_miss = make_info(0, 1);
    assert(CarPlayStart(kHandle, kDevId, &info_miss, kCb, kCtx) == -6700);
    assert(CarPlayInputSetLimitedUI(kHandle, 1) == 0);
    assert(CarPlayInputSetLimitedUI(kHandle, 0) == -6700);
    g_enabled = 0;
    assert(CarPlayStart(kHandle, kDevId, &info_miss, kCb, kCtx) == -6700);
    assert(CarPlayInputSetLimitedUI(kHandle, 1) == -6700);
    assert(CarPlayInputSetLimitedUI(kHandle, 0) == -6700);

    puts("CARPLAY_LIMITED_UI_OK");
    return 0;
}
"""
        )
        exe = self.folder / "carplay_limited_ui_host"
        cmd = [
            "clang",
            "-O1",
            "-g",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-fsanitize=address,undefined",
            "-DOC_CARPLAY_LIMITED_UI_HOST_TEST",
            str(ROOT / "cmu/features/carplay/limited-ui.c"),
            str(harness),
            "-o",
            str(exe),
        ]
        if sys.platform == "darwin":
            cmd.append("-fno-omit-frame-pointer")
        subprocess.run(cmd, check=True, capture_output=True, text=True)
        res = subprocess.run([str(exe)], check=True, capture_output=True, text=True, timeout=15)
        self.assertIn("CARPLAY_LIMITED_UI_OK", res.stdout)


if __name__ == "__main__":
    unittest.main()

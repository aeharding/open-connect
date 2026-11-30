"""Check carplay-dialog.so ELF contracts and ASan/UBSan host behavior (#300)."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
READELF = shutil.which("llvm-readelf") or "/opt/homebrew/opt/llvm/bin/llvm-readelf"


@unittest.skipUnless(shutil.which("clang"), "Clang required")
class CarPlayDialogInterposer(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name).resolve()

    def test_release_elf_layout_zero_relcount_and_page_budget(self):
        out = self.folder / "build"
        subprocess.run(
            ["make", "release", "OUT=" + str(out)],
            cwd=ROOT,
            check=True,
            capture_output=True,
            timeout=45,
        )
        shim = out / "carplay-dialog.so"
        self.assertTrue(shim.is_file())
        self.assertLessEqual(shim.stat().st_size, 8192)
        if Path(READELF).exists():
            dyn = subprocess.check_output([READELF, "-d", shim], text=True)
            self.assertIn("blmjcicarplay.so", dyn)
            self.assertIn("libjcidbus.so", dyn)
            self.assertIn("libdbus-1.so.3", dyn)
            self.assertIn("BIND_NOW", dyn)
            self.assertNotIn("INIT_ARRAY", dyn)
            self.assertNotIn("RELCOUNT", dyn)
            self.assertIn("/tmp/open-connect/feature:/jci/carplay:/jci/lib:/usr/lib", dyn)
            rel = subprocess.check_output([READELF, "-r", shim], text=True)
            self.assertNotIn("R_ARM_RELATIVE", rel)
            syms = subprocess.check_output([READELF, "--dyn-syms", shim], text=True)
            self.assertNotIn("__aeabi_", syms)
            self.assertIn("JCIDBUS_signal_create", syms)
            self.assertIn("JCIDBUS_add_ui32_param", syms)
            self.assertIn("JCIDBUS_signal_send", syms)
            self.assertIn("JCIDBUS_signal_free", syms)

    def test_host_behavioral_suppress_noteonuse_and_preserve_cancel(self):
        harness = self.folder / "harness.c"
        harness.write_text(
            r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>

extern void *JCIDBUS_signal_create(const char *path, const char *iface, const char *name);
extern int JCIDBUS_add_ui32_param(void *container, uint32_t val);
extern int JCIDBUS_signal_send(void *conn, void *sig);
extern void JCIDBUS_signal_free(void *sig);

static int g_warn = 0;
static int g_send_calls = 0;
static int g_free_calls = 0;
static int g_agree_calls = 0;
static int g_agree_fail = 0;
static int g_sig_a, g_sig_b, g_sig_c;

int mock_warning_enabled(void) { return g_warn; }
void *mock_jcidbus_signal_create(const char *path, const char *iface, const char *name) {
    (void)path; (void)iface; (void)name;
    static int idx = 0;
    ++idx;
    if (idx % 3 == 1) return &g_sig_a;
    if (idx % 3 == 2) return &g_sig_b;
    return &g_sig_c;
}
int mock_jcidbus_add_ui32_param(void *container, uint32_t val) { (void)container; (void)val; return 0; }
int mock_jcidbus_signal_send(void *conn, void *sig) { (void)conn; (void)sig; ++g_send_calls; return 0; }
void mock_jcidbus_signal_free(void *sig) { (void)sig; ++g_free_calls; }
int mock_send_carplay_agree(void) {
    if (g_agree_fail) return 0;
    ++g_agree_calls;
    return 1;
}

int main(void) {
    /* 1. warning=0: DisplayDialogSignal(dialogType=1) passes straight through. */
    g_warn = 0;
    void *s1 = JCIDBUS_signal_create("/com/jci/carplay", "com.jci.carplay", "DisplayDialogSignal");
    assert(JCIDBUS_add_ui32_param(s1, 1u) == 0);
    assert(JCIDBUS_signal_send((void *)1, s1) == 0);
    JCIDBUS_signal_free(s1);
    assert(g_send_calls == 1 && g_agree_calls == 0);

    /* 2. warning=1, dialogType=1 (NoteOnUseData/WCP): suppressed + agree sent. */
    g_warn = 1;
    void *s2 = JCIDBUS_signal_create("/com/jci/carplay", "com.jci.carplay", "DisplayDialogSignal");
    assert(JCIDBUS_add_ui32_param(s2, 1u) == 0);
    assert(JCIDBUS_signal_send((void *)1, s2) == 0);
    JCIDBUS_signal_free(s2);
    assert(g_send_calls == 1 && g_agree_calls == 1);

    /* 3. warning=1, dialogType=0 (CancelDialog): NEVER suppressed! */
    void *s3 = JCIDBUS_signal_create("/com/jci/carplay", "com.jci.carplay", "DisplayDialogSignal");
    assert(JCIDBUS_add_ui32_param(s3, 0u) == 0);
    assert(JCIDBUS_signal_send((void *)1, s3) == 0);
    JCIDBUS_signal_free(s3);
    assert(g_send_calls == 2 && g_agree_calls == 1);

    /* 4. warning=1, OtherCarPlayDeviceConnectedSignal: untouched. */
    void *s4 = JCIDBUS_signal_create("/com/jci/carplay", "com.jci.carplay", "OtherCarPlayDeviceConnectedSignal");
    assert(JCIDBUS_add_ui32_param(s4, 1u) == 0);
    assert(JCIDBUS_signal_send((void *)1, s4) == 0);
    JCIDBUS_signal_free(s4);
    assert(g_send_calls == 3 && g_agree_calls == 1);

    /* 5. Spawn failure fails open and forwards the stock dialog signal. */
    g_agree_fail = 1;
    void *s5 = JCIDBUS_signal_create("/com/jci/carplay", "com.jci.carplay", "DisplayDialogSignal");
    assert(JCIDBUS_add_ui32_param(s5, 1u) == 0);
    assert(JCIDBUS_signal_send((void *)1, s5) == 0);
    JCIDBUS_signal_free(s5);
    assert(g_send_calls == 4 && g_agree_calls == 1);
    g_agree_fail = 0;

    /* 6. Unsent signal freed cleanly does not leak slots across repeated calls. */
    for (int i = 0; i < 10; ++i) {
        void *sx = JCIDBUS_signal_create("/com/jci/carplay", "com.jci.carplay", "DisplayDialogSignal");
        assert(JCIDBUS_add_ui32_param(sx, 1u) == 0);
        JCIDBUS_signal_free(sx);
    }
    void *s6 = JCIDBUS_signal_create("/com/jci/carplay", "com.jci.carplay", "DisplayDialogSignal");
    assert(JCIDBUS_add_ui32_param(s6, 1u) == 0);
    assert(JCIDBUS_signal_send((void *)1, s6) == 0);
    JCIDBUS_signal_free(s6);
    assert(g_send_calls == 4 && g_agree_calls == 2);

    puts("CARPLAY_DIALOG_OK");
    return 0;
}
"""
        )
        exe = self.folder / "carplay_dialog_host"
        subprocess.run(
            [
                "clang",
                "-O1",
                "-g",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-fsanitize=address,undefined",
                "-DOC_CARPLAY_DIALOG_HOST_TEST",
                str(ROOT / "cmu/features/carplay/dialog.c"),
                str(harness),
                "-lpthread",
                "-o",
                str(exe),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        res = subprocess.run([str(exe)], check=True, capture_output=True, text=True, timeout=15)
        self.assertIn("CARPLAY_DIALOG_OK", res.stdout)


if __name__ == "__main__":
    unittest.main()

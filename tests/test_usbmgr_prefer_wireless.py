"""Release ARM ELF hygiene and host behavioral tests for usbmgr.so (#340)."""

import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "cmu/features/usbmgr/prefer-wireless.c"
READELF = shutil.which("llvm-readelf") or (
    "/opt/homebrew/opt/llvm/bin/llvm-readelf"
    if Path("/opt/homebrew/opt/llvm/bin/llvm-readelf").exists()
    else None
)

HOST_HARNESS = textwrap.dedent(
    r"""
    #include <assert.h>
    #include <pthread.h>
    #include <stddef.h>
    #include <stdint.h>
    #include <stdio.h>
    #include <string.h>

    struct udev { int dummy; };
    struct udev_monitor { int dummy; };
    struct udev_device {
        const char *syspath;
        const char *subsystem;
        const char *devtype;
        const char *action;
        const char *devnode;
        const char *vid;
        const char *pid;
        const char *serial;
        const char *devclass;
        struct udev_device *parent;
        int unref_count;
    };

    /* Functions under test (compiled from prefer-wireless.c with -DOC_USBMGR_HOST_TEST). */
    extern char *SerialID_BufGetWCP(
        char *buf,
        char *serial_id, uint32_t *serial_len,
        char *bt_mac, uint32_t *bt_mac_len,
        char *wf_mac, uint32_t *wf_mac_len,
        char *friendly_name, uint32_t *friendly_name_len,
        uint32_t *connect_mode, uint32_t *last_video,
        uint32_t *last_audio, uint32_t *connected_wcp);
    extern struct udev_device *udev_monitor_receive_device(struct udev_monitor *mon);
    extern struct udev_device *udev_device_new_from_syspath(struct udev *udev, const char *syspath);
    extern void oc_usbmgr_test_reset(void);

    static int g_flag_cp = 0;
    static int g_flag_aa = 0;
    static const char *g_cmdline = NULL;
    static size_t g_cmdline_len = 0;
    static int g_aoa_result = 0;
    static int g_aoa_calls = 0;
    static int g_mass_storage = 0;
    static int g_usleep_calls = 0;
    static struct udev_device *g_next_dev = NULL;

    /* Simulated 14-slot WCP table decoded by mock_SerialID_BufGetWCP. */
    typedef struct {
        const char *serial;
        const char *bt_mac;
        const char *wf_mac;
        uint32_t connected_wcp;
    } mock_wcp_slot_t;
    static mock_wcp_slot_t g_slots[14];
    static char g_wcp_buf[15];

    /* Optional callback invoked on the Nth oc_test_usleep to simulate async D-Bus arrival. */
    static void (*g_on_usleep)(int call_idx) = NULL;

    int oc_test_flag_cp(void) { return g_flag_cp; }
    int oc_test_flag_aa(void) { return g_flag_aa; }
    size_t oc_test_read_cmdline(char *buf, size_t cap) {
        if (!g_cmdline || g_cmdline_len == 0) return 0;
        size_t n = g_cmdline_len < cap ? g_cmdline_len : cap;
        memcpy(buf, g_cmdline, n);
        return n;
    }
    int oc_test_probe_aoa(const char *devnode) {
        (void)devnode;
        g_aoa_calls++;
        return g_aoa_result;
    }
    int oc_test_has_mass_storage(const char *syspath) {
        (void)syspath;
        return g_mass_storage;
    }
    void oc_test_usleep(unsigned usec) {
        (void)usec;
        g_usleep_calls++;
        if (g_on_usleep) g_on_usleep(g_usleep_calls);
    }

    char *mock_SerialID_BufGetWCP(
        char *buf,
        char *serial_id, uint32_t *serial_len,
        char *bt_mac, uint32_t *bt_mac_len,
        char *wf_mac, uint32_t *wf_mac_len,
        char *friendly_name, uint32_t *friendly_name_len,
        uint32_t *connect_mode, uint32_t *last_video,
        uint32_t *last_audio, uint32_t *connected_wcp) {
        ptrdiff_t idx = buf - g_wcp_buf;
        assert(idx >= 0 && idx < 14);
        mock_wcp_slot_t *s = &g_slots[idx];
        if (s->serial && s->serial[0]) {
            strncpy(serial_id, s->serial, 103);
            serial_id[103] = '\0';
            *serial_len = (uint32_t)strlen(serial_id);
        } else {
            serial_id[0] = '\0';
            *serial_len = 0;
        }
        if (s->bt_mac && s->bt_mac[0]) {
            strncpy(bt_mac, s->bt_mac, 19);
            bt_mac[19] = '\0';
            *bt_mac_len = (uint32_t)strlen(bt_mac);
        } else {
            bt_mac[0] = '\0';
            *bt_mac_len = 0;
        }
        if (s->wf_mac && s->wf_mac[0]) {
            strncpy(wf_mac, s->wf_mac, 19);
            wf_mac[19] = '\0';
            *wf_mac_len = (uint32_t)strlen(wf_mac);
        } else {
            wf_mac[0] = '\0';
            *wf_mac_len = 0;
        }
        friendly_name[0] = '\0';
        *friendly_name_len = 0;
        *connect_mode = 1;
        *last_video = 0;
        *last_audio = 0;
        *connected_wcp = s->connected_wcp;
        return buf + 1;
    }

    struct udev_device *mock_udev_monitor_receive_device(struct udev_monitor *mon) {
        (void)mon;
        return g_next_dev;
    }
    struct udev_device *mock_udev_device_new_from_syspath(struct udev *udev, const char *syspath) {
        (void)udev;
        (void)syspath;
        return g_next_dev;
    }
    struct udev_device *udev_device_unref(struct udev_device *dev) {
        if (dev) dev->unref_count++;
        return NULL;
    }
    const char *udev_device_get_syspath(struct udev_device *dev) { return dev ? dev->syspath : NULL; }
    const char *udev_device_get_subsystem(struct udev_device *dev) { return dev ? dev->subsystem : NULL; }
    const char *udev_device_get_devtype(struct udev_device *dev) { return dev ? dev->devtype : NULL; }
    const char *udev_device_get_action(struct udev_device *dev) { return dev ? dev->action : NULL; }
    const char *udev_device_get_devnode(struct udev_device *dev) { return dev ? dev->devnode : NULL; }
    const char *udev_device_get_sysattr_value(struct udev_device *dev, const char *attr) {
        if (!dev || !attr) return NULL;
        if (strcmp(attr, "idVendor") == 0) return dev->vid;
        if (strcmp(attr, "idProduct") == 0) return dev->pid;
        if (strcmp(attr, "serial") == 0) return dev->serial;
        if (strcmp(attr, "bDeviceClass") == 0) return dev->devclass;
        return NULL;
    }
    struct udev_device *udev_device_get_parent_with_subsystem_devtype(
        struct udev_device *dev, const char *subsystem, const char *devtype) {
        (void)subsystem;
        (void)devtype;
        return dev ? dev->parent : NULL;
    }

    static void deliver_wcp_table(void) {
        char *cur = g_wcp_buf;
        for (int i = 0; i < 14; ++i) {
            char sid[104], bmac[20], wmac[20], fname[256];
            uint32_t slen = 0, blen = 0, wlen = 0, flen = 0, cm = 0, lv = 0, la = 0, cw = 0;
            cur = SerialID_BufGetWCP(cur, sid, &slen, bmac, &blen, wmac, &wlen, fname, &flen, &cm, &lv, &la, &cw);
        }
    }

    static void async_deliver_on_3rd_wait(int call_idx) {
        if (call_idx == 3) {
            deliver_wcp_table();
        }
    }

    static void reset_all(int cp, int aa) {
        oc_usbmgr_test_reset();
        g_flag_cp = cp;
        g_flag_aa = aa;
        g_cmdline = NULL;
        g_cmdline_len = 0;
        g_aoa_result = 0;
        g_aoa_calls = 0;
        g_mass_storage = 0;
        g_usleep_calls = 0;
        g_on_usleep = NULL;
        g_next_dev = NULL;
        memset(g_slots, 0, sizeof(g_slots));
    }

    int main(void) {
        struct udev u = {0};
        struct udev_monitor m = {0};

        /* 1. Paired WCP iPhone suppressed; wired-only & unpaired guest iPhones pass through. */
        reset_all(1, 0);
        g_slots[0].serial = "4aa23c7224012d49991cabaf0ba031c4b6a70dc9";
        g_slots[0].bt_mac = "58:E2:8F:45:90:A9";
        g_slots[0].wf_mac = "58:E2:8F:45:90:A8";
        g_slots[0].connected_wcp = 0; /* Even if not last WCP, bt+wf MACs mark it paired WCP. */
        g_slots[1].serial = "wiredonly0000000000000000000000000000000";
        g_slots[1].connected_wcp = 0;
        deliver_wcp_table();

        struct udev_device iphone_a = {
            .syspath = "/sys/devices/platform/fsl-ehci.0/usb1/1-1/1-1.1",
            .subsystem = "usb", .devtype = "usb_device", .action = "add",
            .devnode = "/dev/bus/usb/001/010",
            .vid = "05ac", .pid = "12a8",
            .serial = "4AA23C7224012D49991CABAF0BA031C4B6A70DC9", /* case-insensitive check */
            .devclass = "00",
        };
        g_next_dev = &iphone_a;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(iphone_a.unref_count == 1);

        /* Child hidraw + remove of suppressed iPhone A are also suppressed. */
        struct udev_device iphone_a_hid = {
            .syspath = "/sys/devices/platform/fsl-ehci.0/usb1/1-1/1-1.1/1-1.1:1.3/hidraw/hidraw0",
            .subsystem = "hidraw", .devtype = NULL, .action = "add",
            .parent = &iphone_a,
        };
        g_next_dev = &iphone_a_hid;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(iphone_a_hid.unref_count == 1);

        /* Even if remove was missed, plugging guest iPhone B on the SAME port 1-1.1 passes through! */
        struct udev_device iphone_b = {
            .syspath = "/sys/devices/platform/fsl-ehci.0/usb1/1-1/1-1.1",
            .subsystem = "usb", .devtype = "usb_device", .action = "add",
            .devnode = "/dev/bus/usb/001/011",
            .vid = "05ac", .pid = "12a8",
            .serial = "guest00000000000000000000000000000000000",
            .devclass = "00",
        };
        g_next_dev = &iphone_b;
        assert(udev_monitor_receive_device(&m) == &iphone_b);
        assert(iphone_b.unref_count == 0);

        /* Wired-only iPhone in WCP table (no bt/wf MACs, connectedWCP=0) passes through. */
        struct udev_device iphone_wired_only = iphone_b;
        iphone_wired_only.serial = "wiredonly0000000000000000000000000000000";
        g_next_dev = &iphone_wired_only;
        assert(udev_monitor_receive_device(&m) == &iphone_wired_only);

        /* Re-suppress iPhone A, verify child remove then parent remove both suppressed & cleared. */
        iphone_a.unref_count = 0;
        g_next_dev = &iphone_a;
        assert(udev_monitor_receive_device(&m) == NULL);
        iphone_a_hid.action = "remove";
        iphone_a_hid.unref_count = 0;
        g_next_dev = &iphone_a_hid;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(iphone_a_hid.unref_count == 1);
        iphone_a.action = "remove";
        iphone_a.unref_count = 0;
        g_next_dev = &iphone_a;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(iphone_a.unref_count == 1);
        /* Subsequent remove for non-suppressed port passes through. */
        iphone_a.unref_count = 0;
        g_next_dev = &iphone_a;
        assert(udev_monitor_receive_device(&m) == &iphone_a);

        /* Unpairing iPhone A in next WCP settings refresh allows wired CarPlay again. */
        memset(g_slots, 0, sizeof(g_slots));
        deliver_wcp_table();
        iphone_a.action = "add";
        iphone_a.unref_count = 0;
        g_next_dev = &iphone_a;
        assert(udev_monitor_receive_device(&m) == &iphone_a);
        assert(iphone_a.unref_count == 0);

        /* 2. Coldplug race: iPhone A already plugged before first SerialID_BufGetWCP arrives. */
        reset_all(1, 0);
        g_slots[0].serial = "4aa23c7224012d49991cabaf0ba031c4b6a70dc9";
        g_slots[0].connected_wcp = 1;
        g_on_usleep = async_deliver_on_3rd_wait;
        iphone_a.action = NULL; /* coldplug from udev_device_new_from_syspath */
        iphone_a.unref_count = 0;
        g_next_dev = &iphone_a;
        assert(udev_device_new_from_syspath(&u, iphone_a.syspath) == NULL);
        assert(g_usleep_calls == 3);
        assert(iphone_a.unref_count == 1);

        /* 3. Factory-WCP mode: cp flag off, '-a wcp' in /proc/self/cmdline -> coldplug waits too! */
        reset_all(0, 0);
        static const char wcp_cmdline[] =
            "/jci/sm/sm_svclauncher\0-l\0jciUSBMGR\0/tmp/open-connect/feature/usbmgr.so\0""0\0-a\0wcp\0";
        g_cmdline = wcp_cmdline;
        g_cmdline_len = sizeof(wcp_cmdline) - 1;
        g_slots[0].serial = "4aa23c7224012d49991cabaf0ba031c4b6a70dc9";
        g_slots[0].connected_wcp = 1;
        g_on_usleep = async_deliver_on_3rd_wait;
        iphone_a.action = NULL;
        iphone_a.unref_count = 0;
        g_next_dev = &iphone_a;
        assert(udev_device_new_from_syspath(&u, iphone_a.syspath) == NULL);
        assert(g_usleep_calls == 3);
        assert(iphone_a.unref_count == 1);

        /* Non-WCP cmdline (no '-a wcp') does NOT enable CP wait when cp flag is off. */
        reset_all(0, 1);
        static const char non_wcp_cmdline[] =
            "/jci/sm/sm_svclauncher\0-l\0jciUSBMGR\0/tmp/open-connect/feature/usbmgr.so\0""0\0";
        g_cmdline = non_wcp_cmdline;
        g_cmdline_len = sizeof(non_wcp_cmdline) - 1;
        iphone_a.action = NULL;
        iphone_a.unref_count = 0;
        g_next_dev = &iphone_a;
        assert(udev_device_new_from_syspath(&u, iphone_a.syspath) == &iphone_a);
        assert(g_usleep_calls == 0);

        /* 4. Apple USB Ethernet Adapter (05ac:1402) is NEVER suppressed. */
        reset_all(1, 1);
        g_aoa_result = 1;
        struct udev_device apple_eth = {
            .syspath = "/sys/devices/platform/fsl-ehci.1/usb2/2-1/2-1.3",
            .subsystem = "usb", .devtype = "usb_device", .action = "add",
            .devnode = "/dev/bus/usb/002/004",
            .vid = "05ac", .pid = "1402", .serial = "3A7287", .devclass = "ff",
        };
        g_next_dev = &apple_eth;
        assert(udev_monitor_receive_device(&m) == &apple_eth);
        assert(g_aoa_calls == 0);

        /* 5. Android AOA phone suppressed when aa_on=1; passes through when aa_on=0. */
        reset_all(0, 1);
        g_aoa_result = 1;
        struct udev_device pixel = {
            .syspath = "/sys/devices/platform/fsl-ehci.0/usb1/1-1/1-1.1",
            .subsystem = "usb", .devtype = "usb_device", .action = "add",
            .devnode = "/dev/bus/usb/001/006",
            .vid = "18d1", .pid = "4ee7", .serial = "31311JEHN16502", .devclass = "00",
        };
        g_next_dev = &pixel;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(g_aoa_calls == 1);
        assert(pixel.unref_count == 1);

        /* Already-AOA Android device (18d1:2d01) suppressed without even probing AOA_GET_PROTOCOL. */
        g_aoa_calls = 0;
        g_aoa_result = 0;
        pixel.pid = "2d01";
        pixel.unref_count = 0;
        g_next_dev = &pixel;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(g_aoa_calls == 0);
        assert(pixel.unref_count == 1);

        /* Non-AOA USB device passes through when aa_on=1. */
        struct udev_device non_aoa = {
            .syspath = "/sys/devices/platform/fsl-ehci.0/usb1/1-1/1-1.3",
            .subsystem = "usb", .devtype = "usb_device", .action = "add",
            .devnode = "/dev/bus/usb/001/008",
            .vid = "0403", .pid = "6001", .serial = "A9048JM0", .devclass = "00",
        };
        g_aoa_calls = 0;
        g_aoa_result = 0;
        g_next_dev = &non_aoa;
        assert(udev_monitor_receive_device(&m) == &non_aoa);
        assert(g_aoa_calls == 1);

        /* USB flash drive (Mass Storage bInterfaceClass=08) NEVER probed and NEVER suppressed! */
        g_aoa_calls = 0;
        g_aoa_result = 1;
        g_mass_storage = 1;
        struct udev_device flash = {
            .syspath = "/sys/devices/platform/fsl-ehci.0/usb1/1-1/1-1.1",
            .subsystem = "usb", .devtype = "usb_device", .action = "add",
            .devnode = "/dev/bus/usb/001/009",
            .vid = "0781", .pid = "5583", .serial = "SANDISK123", .devclass = "00",
        };
        g_next_dev = &flash;
        assert(udev_monitor_receive_device(&m) == &flash);
        assert(g_aoa_calls == 0);

        /* Hubs, root hubs, Mazda hub, Microchip bridge/SD reader NEVER probed or suppressed. */
        g_mass_storage = 0;
        g_aoa_result = 1;
        const char *exempt_vids[] = {"1d6b", "0508", "0424"};
        for (int i = 0; i < 3; ++i) {
            struct udev_device ex = flash;
            ex.vid = exempt_vids[i];
            g_aoa_calls = 0;
            g_next_dev = &ex;
            assert(udev_monitor_receive_device(&m) == &ex);
            assert(g_aoa_calls == 0);
        }
        struct udev_device hub = flash;
        hub.vid = "1234";
        hub.devclass = "09";
        g_aoa_calls = 0;
        g_next_dev = &hub;
        assert(udev_monitor_receive_device(&m) == &hub);
        assert(g_aoa_calls == 0);

        /* When aa_on=1 and cp_on=0 (and SerialID_BufGetWCP never fired), iPhone passes through! */
        reset_all(0, 1);
        g_aoa_result = 1;
        iphone_a.action = "add";
        iphone_a.unref_count = 0;
        g_next_dev = &iphone_a;
        assert(udev_monitor_receive_device(&m) == &iphone_a);
        assert(g_aoa_calls == 0);

        /* When cp_on=1 and aa_on=0, Android AOA phone passes through! */
        reset_all(1, 0);
        g_aoa_result = 1;
        pixel.pid = "4ee7";
        pixel.unref_count = 0;
        g_next_dev = &pixel;
        assert(udev_monitor_receive_device(&m) == &pixel);
        assert(g_aoa_calls == 0);

        printf("ALL_USBMGR_TESTS_OK\n");
        return 0;
    }
    """
)


@unittest.skipUnless(shutil.which("clang"), "Clang required")
class UsbmgrPreferWirelessTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name).resolve()

    def test_host_behavior(self):
        harness = self.folder / "harness.c"
        harness.write_text(HOST_HARNESS)
        exe = self.folder / "test_usbmgr"
        subprocess.run(
            [
                "clang",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-DOC_USBMGR_HOST_TEST",
                str(SRC),
                str(harness),
                "-lpthread",
                "-o",
                str(exe),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
        res = subprocess.run([str(exe)], check=True, capture_output=True, text=True, timeout=10)
        self.assertIn("ALL_USBMGR_TESTS_OK", res.stdout)

    @unittest.skipUnless(READELF and shutil.which("ld.lld"), "LLVM tools required")
    def test_arm_elf_hygiene(self):
        out = self.folder / "build"
        subprocess.run(
            ["make", f"OUT={out}", str(out / "usbmgr.so")],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
        dso = out / "usbmgr.so"
        self.assertTrue(dso.is_file())
        self.assertLessEqual(dso.stat().st_size, 16384)
        info = subprocess.run(
            [READELF, "-h", "-d", "-r", "-S", "--dyn-syms", str(dso)],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout
        self.assertIn("DYN (Shared object file)", info)
        self.assertIn("ARM", info)
        for lib in (
            "svcjciusbmgr.so",
            "libudev.so.0",
            "libjcisettings_client.so",
            "libdl.so.2",
            "libpthread.so.0",
            "libc.so.6",
        ):
            self.assertIn(f"Shared library: [{lib}]", info)
        self.assertIn("Library rpath: [/jci/usbmgr:/jci/lib:/usr/lib]", info)
        self.assertNotIn("R_ARM_RELATIVE", info)
        self.assertNotIn(".init_array", info)
        self.assertNotIn("__aeabi_", info)
        for sym in (
            "SerialID_BufGetWCP",
            "udev_monitor_receive_device",
            "udev_device_new_from_syspath",
        ):
            self.assertRegex(info, rf"\bFUNC\s+GLOBAL\s+DEFAULT\s+\d+\s+{re.escape(sym)}\b")


if __name__ == "__main__":
    unittest.main()

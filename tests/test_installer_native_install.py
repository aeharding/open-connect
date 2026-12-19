"""Exercise native cold USB install, composition, upgrade, and --boot-recover under ASan+UBSan."""

import fcntl
import hashlib
import json
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.host_bins import (
    copy_host_api,
    copy_host_boot_select,
    copy_host_flush,
    copy_host_ignition,
    copy_host_install,
)

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "cmu/installer"
BOOT = "12345678-1234-1234-1234-123456789abc"
TOKEN = "a" * 32


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@unittest.skipUnless(shutil.which("clang"), "Clang required")
class NativeInstall(unittest.TestCase):
    """End-to-end ASan+UBSan tests for native install.c, oc-compose.c, oc-render.c, and oc_boot_recover."""

    def _build_fixture(self, root: Path):
        ram = root / "tmp/open-connect"
        usb_sess = ram / "sessions/session-usb100"
        data_parent = root / "tmp/mnt/data_persist"
        data = data_parent / "open-connect"
        for d in (
            ram,
            usb_sess,
            data_parent,
            root / "proc/self",
            root / "proc/sys/kernel/random",
            root / "sys/class/gpio/ACC_Sense",
            root / "sys/class/nvram/nv-config/keys",
            root / "dev",
            root / "usr/bin",
            root / "usr/sbin",
            root / "etc/ssh",
            root / "jci/sm",
            root / "jci/scripts",
            root / "jci/mmui/uia",
            root / "jci/gui/apps/system/js",
            root / "jci/gui/apps/syssettings/js",
            root / "jci/gui/framework/js",
            root / "jci/gui/common/js",
            root / "jci/lib",
            root / "jci/vbs/modules",
            root / "jci/devicemanager",
            root / "jci/lvds",
            root / "jci/vui/plugins",
            root / "jci/devices",
            root / "jci/carplay",
            root / "jci/nms",
            root / "jci/bds",
            root / "lib/firmware/ti-connectivity",
            root / "config/common/log",
        ):
            d.mkdir(parents=True, exist_ok=True)
        for d in (ram, ram / "sessions", usb_sess):
            d.chmod(0o700)
        (root / "dev/urandom").write_bytes(os.urandom(8192))
        (root / "proc/uptime").write_text("120.50 10.00\n")
        (root / "proc/sys/kernel/random/boot_id").write_text(BOOT + "\n")
        (root / "proc/self/mounts").write_text(
            "rootfs / rootfs rw 0 0\n"
            "/dev/ffx01p1 / relfs ro,noatime 0 0\n"
            "/dev/mmcblk0p2 /tmp/mnt/data_persist relfs rw,noatime 0 0\n"
        )
        (root / "proc/mounts").symlink_to("self/mounts")
        (root / "sys/class/gpio/ACC_Sense/value").write_text("1\n")
        nv_dir = root / "sys/class/nvram/nv-config"
        for ctl in ("add", "remove", "commit"):
            (nv_dir / ctl).write_text("")
        (root / "jci/version.ini").write_text(
            'JCI_SW_VER="MAZ_CMU-150_74.00.324"\nJCI_SW_VER_PATCH="A"\nJCI_SW_FLAVOR="cmu150_NA"\n'
        )
        (ram / "lock").write_bytes(b"")
        (ram / "lock").chmod(0o600)
        (ram / "usb-runtime").symlink_to(usb_sess)

        # Synthetic stock firmware files matching every composition anchor & binary layout offset.
        autostart_bytes = (
            b"#!/bin/sh\n"
            b"if true; then\n"
            b"        echo $MESSAGE_NORMALMODE\n"
            b"                sleep 1\n"
            b"                $(/jci/scripts/get_board_type.sh)\n"
            b"fi\n"
        )
        from tests.test_installer_preferences import InstallerPreferences

        def stock_sm(wcp: bool) -> bytes:
            txt = (
                InstallerPreferences()
                .profile(wcp)
                .replace(
                    'name="jciMMUI" autorun="yes" reset_board="yes" path="/tmp/open-connect/feature/mmui.so"',
                    'name="jciMMUI" path="/jci/mmui/svcjcimmui.so" autorun="yes" reset_board="yes"',
                    1,
                )
            )
            inject = '  <service type="process" name="jciGUI" path="/jci/opera/opera_dir/userjs/opera" args="-u /jci/gui/index.html" autorun="yes"/>\n'
            return txt.replace("<services>\n", "<services>\n" + inject, 1).encode()

        sm_normal = stock_sm(False)
        sm_wcp = stock_sm(True)
        index_html = (
            b"<!DOCTYPE html>\n<html>\n<head>\n"
            b'  <script type="text/javascript" src="common/js/logDefaults.js"></script>\n'
            b"</head>\n<body>\n"
            b"  <!-- stock comment -->\n"
            b"  <script>\n"
            b"  var baseApp = new BaseApp(); // trailing\n"
            b"  framework.init();\n"
            b"  </script>\n"
            b"</body>\n</html>\n"
        )
        mmui_xml = (ROOT / "tests/fixtures/ui-profile.xml").read_bytes()
        vui_xml = b'<vui><PluginsFolder value="/jci/vui/plugins"/></vui>\n'
        uia_so = bytes(674047)
        mmui_so = bytes(20000)
        vui_so = bytearray(95537)
        vui_so[68196 : 68196 + 24] = b"/jci/vui/vui_config.xml\x00"
        vui_so_bytes = bytes(vui_so)
        vui_path_blob = b"/tmp/open-connect/v.xml\x00"
        vui_expected = bytearray(vui_so_bytes)
        vui_expected[68196 : 68196 + 24] = vui_path_blob

        cp_so = bytearray(0x1A8654 + 64)
        cp_so[0x1A8654 : 0x1A8654 + 39] = b"/jci/carplay/carplay_config_create.xml\x00"
        cp_so_bytes = bytes(cp_so)
        cp_so_exp = bytearray(cp_so_bytes)
        for off, rep in (
            (0xCD79C, bytes.fromhex("270ca0e3")),
            (0xD045C, bytes.fromhex("0000a0e1")),
            (0xD1B4C, bytes.fromhex("0000a0e1")),
            (0x11A110, bytes.fromhex("0230a0e3")),
            (0x11A3C0, bytes.fromhex("0000a0e1")),
            (0x11A3D0, bytes.fromhex("010053e3")),
            (0x11A3E8, bytes.fromhex("0000a0e10000a0e1")),
            (0x1A8654, b"/tmp/open-connect/feature/carplay.xml\x00\x00"),
        ):
            cp_so_exp[off : off + len(rep)] = rep
        cp_d_bytes = bytes(0xE620)
        cp_xml_bytes = (
            b'<carplay><hid lowFidelity="TRUE" multiTouch="FALSE"/>'
            b'<screen heightPixel="480" widthPixel="800"/></carplay>\n'
        )
        wl_fw = bytearray(b"\xaa" * 262144)
        wl_fw_bytes = bytes(wl_fw)
        wl_fw_exp = bytearray(wl_fw_bytes)
        for off, rep in (
            (0x3F372, b"\x03"),
            (0x3F37C, b"\x64\x24"),
            (0x3F380, b"\x03"),
            (0x3F382, b"\x03"),
            (0x3F386, b"\x03"),
            (0x3F388, b"\x03"),
            (0x3F395, b"\x30"),
            (0x3F3A1, b"\x30"),
        ):
            wl_fw_exp[off : off + len(rep)] = rep
        ap_block = (
            "<wpa_pairwise>2</wpa_pairwise>\n"
            "<logger_syslog_level>2</logger_syslog_level>\n"
            "<logger_stdout_level>2</logger_stdout_level>\n"
            "<beacon_int>100</beacon_int>\n"
            "<ht_capab>[SMPS-STATIC][GF][SHORT-GI-20][RX-STBC1]</ht_capab>\n"
        )
        ap_xml_bytes = f"<AP_PROFILES>\n<AP_SETTINGS_WPA>\n{ap_block}</AP_SETTINGS_WPA>\n</AP_PROFILES>\n".encode()
        ap_tuned_block = (
            "<wpa_pairwise>4</wpa_pairwise>\n"
            "<logger_syslog_level>4</logger_syslog_level>\n"
            "<logger_stdout_level>4</logger_stdout_level>\n"
            "<beacon_int>40</beacon_int>\n"
            "<ht_capab>[SHORT-GI-20][RX-STBC1]</ht_capab>\n"
        )
        ap_xml_exp = f"<AP_PROFILES>\n<AP_SETTINGS_WPA>\n{ap_tuned_block}</AP_SETTINGS_WPA>\n</AP_PROFILES>\n".encode()
        start_wifi_bytes = (
            b"#!/bin/sh\n"
            b"insmod /lib/modules/3.0.35/kernel/drivers/net/wireless/wl12xx/wl12xx.ko\n"
            b"ifconfig wlan0 up\n"
            b"touch /var/run/start_wifi_ready\n"
        )
        start_wifi_legacy_dscp = (
            b"#!/bin/sh\n"
            b"insmod /lib/modules/3.0.35/kernel/drivers/net/wireless/wl12xx/wl12xx.ko ap_ch_is_dominant=1\n"
            b"ifconfig wlan0 up\n"
            b"insmod /lib/modules/3.0.35/kernel/net/ipv4/netfilter/iptable_mangle.ko 2>/dev/null || :\n"
            b"insmod /lib/modules/3.0.35/kernel/net/netfilter/xt_DSCP.ko 2>/dev/null || :\n"
            b"/usr/sbin/iptables -t mangle -A POSTROUTING -o wlan0 -j DSCP --set-dscp-class EF 2>/dev/null || :\n"
            b"touch /var/run/start_wifi_ready\n"
        )
        start_wifi_exp = (
            b"#!/bin/sh\n"
            b"insmod /lib/modules/3.0.35/kernel/drivers/net/wireless/wl12xx/wl12xx.ko ap_ch_is_dominant=1\n"
            b"ifconfig wlan0 up\n"
            b"oc_dbg_mounted=0\n"
            b"oc_dbg_ready=0\n"
            b"if /bin/busybox grep -Fq ' /sys/kernel/debug debugfs ' /proc/self/mounts 2>/dev/null; then\n"
            b"    oc_dbg_ready=1\n"
            b"elif test -d /sys/kernel/debug && test ! -L /sys/kernel/debug && /bin/busybox mount -i -n -t debugfs none /sys/kernel/debug 2>/dev/null; then\n"
            b"    oc_dbg_mounted=1\n"
            b"    oc_dbg_ready=1\n"
            b"fi\n"
            b'if test "$oc_dbg_ready" = 1; then\n'
            b"    oc_elp_try=0\n"
            b'    while test "$oc_elp_try" -lt 20; do\n'
            b"        oc_elp_ok=0\n"
            b"        for oc_elp in /sys/kernel/debug/ieee80211/phy*/wl12xx/elp_timeout; do\n"
            b'            if test -w "$oc_elp"; then\n'
            b"                { printf '1000\\n' > \"$oc_elp\"; } 2>/dev/null && oc_elp_ok=1 || :\n"
            b"            fi\n"
            b"        done\n"
            b'        if test "$oc_elp_ok" = 1; then\n'
            b"            break\n"
            b"        fi\n"
            b"        oc_elp_try=$((oc_elp_try + 1))\n"
            b"        /bin/busybox usleep 50000 2>/dev/null || break\n"
            b"    done\n"
            b'    if test "$oc_dbg_mounted" = 1; then\n'
            b"        /bin/busybox umount -n /sys/kernel/debug 2>/dev/null || /bin/busybox umount -n -l /sys/kernel/debug 2>/dev/null || :\n"
            b"    fi\n"
            b"fi\n"
            b"touch /var/run/start_wifi_ready\n"
        )
        bds_xml_bytes = (
            b"<bds>\n"
            b'  <btRadio enableRoleSwitch="false" MasterRole="false"/>\n'
            b"  <serviceConfiguration>\n"
            b'    <serialPort id="14" name="Existing"/>\n'
            b"  </serviceConfiguration>\n"
            b"</bds>\n"
        )
        bds_xml_exp = (
            b"<bds>\n"
            b'  <btRadio enableRoleSwitch="true" MasterRole="false"/>\n'
            b"  <serviceConfiguration>\n"
            b'    <serialPort id="14" name="Existing"/>\n'
            b'       <serialPort id="15" name="Android Auto Wireless" noOfInstances="1"'
            b' critical="false" enabled="true" uuidServer="4DE17A0052CB11E6BDF40800200C9A66"'
            b' uuidClient="4DE17A0052CB11E6BDF40800200C9A66" writeDelay="3"/>\n'
            b"  </serviceConfiguration>\n"
            b"</bds>\n"
        )
        jci_fw_bytes = (
            b"#!/bin/sh\n"
            b'if [ "WCP" == "$1" ]; then\n'
            b"    $IPTABLES -N wcp_packets\n"
            b"else\n"
            b'    echo "No chain for WCP packets"\n'
            b"fi\n"
            b"$IPTABLES -A INPUT -p tcp -i wlan0 --dport 53 -m state --state NEW -j ACCEPT\n"
        )
        jci_fw_exp = (
            b"#!/bin/sh\n"
            b'if [ "WCP" == "$1" ]; then\n'
            b"    $IPTABLES -N wcp_packets\n"
            b"else\n"
            b'    echo "No chain for WCP packets"\n'
            b"        $IPTABLES -N wcp_packets\n"
            b"fi\n"
            b"$IPTABLES -A INPUT -p tcp -i wlan0 --dport 53 -m state --state NEW -j ACCEPT\n"
            b"    $IPTABLES -A INPUT -p tcp -i wlan0 -s 192.168.100.0/24 --dport 5277"
            b" -m state --state NEW -j ACCEPT\n"
        )

        stock_files = {
            "originals/autostart": ("usr/bin/autostart", autostart_bytes, 0o755),
            "root/sm.conf": ("jci/sm/sm.conf", sm_normal, 0o644),
            "root/sm_WCP.conf": ("jci/sm/sm_WCP.conf", sm_wcp, 0o644),
            "root/board.sh": ("jci/scripts/get_board_type.sh", b"#!/bin/sh\nexit 1\n", 0o755),
            "root/mmui.so": ("jci/mmui/svcjcimmui.so", mmui_so, 0o755),
            "root/mmui.xml": ("jci/mmui/mmui_config.xml", mmui_xml, 0o644),
            "root/uia.so": ("jci/mmui/uia/libjciuiasystem.so", uia_so, 0o755),
            "root/index.html": ("jci/gui/index.html", index_html, 0o644),
            "root/system-app.js": ("jci/gui/apps/system/js/systemApp.js", b"// sys\n", 0o644),
            "root/settings-app.js": (
                "jci/gui/apps/syssettings/js/syssettingsApp.js",
                b"// set\n",
                0o644,
            ),
            "root/base-app.js": ("jci/gui/framework/js/BaseApp.js", b"// base\n", 0o644),
            "root/manager.so": ("jci/lib/libjciuiamgr.so", b"stock manager\n", 0o755),
            "root/device-master.xml": ("etc/devmgr_config_master.xml", b"<dm/>\n", 0o644),
            "root/eem.so": ("jci/vbs/modules/libjcimod_eem.so", b"eem\n", 0o755),
            "root/device-manager.so": (
                "jci/devicemanager/libdevicemanager.so",
                b"devmgr\n",
                0o755,
            ),
            "root/rungetty": ("usr/bin/rungetty", b"rungetty\n", 0o755),
            "root/sshd": ("usr/sbin/sshd", b"sshd\n", 0o755),
            "root/ssh-keygen": ("usr/bin/ssh-keygen", b"ssh-keygen\n", 0o755),
            "root/framework.js": ("jci/gui/framework/js/GuiFramework.js", b"// fw\n", 0o644),
            "root/lvds-service": ("jci/lvds/lvds_service", b"lvds\n", 0o755),
            "root/runlogin": ("usr/bin/runlogin", b"stock runlogin\n", 0o755),
            "base/settings.txt": (
                "config/common/log/settings.txt",
                b"COMMON_LOG_LEVEL=Info\n",
                0o644,
            ),
            "base/libjcicommon.so": ("jci/lib/libjcicommon.so", b"libjcicommon\n", 0o755),
            "base/log-defaults.js": ("jci/gui/common/js/logDefaults.js", b"// log\n", 0o644),
            "base/vui/vui.so": ("jci/vui/svcjcivui.so", vui_so_bytes, 0o755),
            "base/vui/vui.xml": ("jci/vui/vui_config.xml", vui_xml, 0o644),
            "touch/devices/svc": (
                "jci/devices/svc-com-jci-cpp-devices.so",
                b"devices svc\n",
                0o755,
            ),
            "touch/devices/lib": ("jci/lib/libjcidevices.so", b"devices lib\n", 0o755),
            "carplay/blmjcicarplay.so": ("jci/carplay/blmjcicarplay.so", cp_so_bytes, 0o755),
            "carplay/carplayd": ("usr/bin/carplayd", cp_d_bytes, 0o755),
            "carplay/carplay.xml": ("jci/carplay/carplay_config_create.xml", cp_xml_bytes, 0o644),
            "wireless/wl128x-fw-4-sr.bin": (
                "lib/firmware/ti-connectivity/wl128x-fw-4-sr.bin",
                wl_fw_bytes,
                0o644,
            ),
            "wireless/ap_profiles.xml": ("jci/nms/ap_profiles.xml", ap_xml_bytes, 0o644),
            "wireless/start_wifi.sh": ("jci/scripts/start_wifi.sh", start_wifi_bytes, 0o755),
            "wireless/BdsConfiguration.xml": ("jci/bds/BdsConfiguration.xml", bds_xml_bytes, 0o644),
            "wireless/jci-fw.sh": ("jci/scripts/jci-fw.sh", jci_fw_bytes, 0o755),
        }
        pin_lines = []
        for pin_key, (rel, content, mode) in stock_files.items():
            p = root / rel
            p.write_bytes(content)
            p.chmod(mode)
            pin_lines.append(f"{pin_key}={sha(content)}\n")
        (root / "etc/passwd").write_text("cmu:x:0:0:CMU:/home/cmu:/bin/sh\n")
        (root / "etc/passwd").chmod(0o644)
        (root / "etc/ssh/sshd_config").write_text(
            "Port 36000\n"
            "AuthorizedKeysFile /config-mfg/authorized_keys /owner/keys.%u\n"
            "PasswordAuthentication no\n"
        )
        (root / "etc/ssh/sshd_config").chmod(0o644)
        pin_lines.append(f"originals/mmui.xml={sha(mmui_xml)}\n")
        pin_lines.append(f"composed/vui.so={sha(bytes(vui_expected))}\n")
        pin_lines.append(f"composed/blmjcicarplay.so={sha(bytes(cp_so_exp))}\n")
        pin_lines.append(f"composed/wl128x-fw-4-sr.bin={sha(bytes(wl_fw_exp))}\n")
        pin_lines.append(f"composed/ap_profiles.xml={sha(ap_xml_exp)}\n")
        self._start_wifi_legacy_dscp = start_wifi_legacy_dscp
        self._start_wifi_exp = start_wifi_exp
        pin_lines.append(f"composed/start_wifi.sh={sha(start_wifi_exp)}\n")
        pin_lines.append(f"composed/start_wifi.sh.legacy={sha(start_wifi_legacy_dscp)}\n")
        pin_lines.append(f"composed/BdsConfiguration.xml={sha(bds_xml_exp)}\n")
        pin_lines.append(f"composed/jci-fw.sh={sha(jci_fw_exp)}\n")
        pins_file = root / "pins.txt"
        pins_file.write_text("".join(pin_lines))

        # Populate USB session directory with real host-compiled binaries + real static files + synthetic blobs.
        for name in (
            "run.sh",
            "session.sh",
            "service.sh",
            "usb-service.sh",
            "loader.js",
            "runtime.js",
            "maintenance.js",
            "dialog.js",
            "settings.js",
            "carplay.js",
            "console.sh",
            "startup-hook.sh",
            "startup-join.sh",
            "carplayd-wrap.sh",
            "aap-service-wrap.sh",
            "nng-speed.sh",
            "system-hook.js",
            "base-logging.js",
            "defer-gap2.sh",
            "defer-nav.sh",
            "ui-profile.awk",
            "ui-modules.tsv",
            "wireless.sh",
            "wireless-device.awk",
            "preferences.awk",
            "services.tsv",
            "sm-profile.awk",
            "VERSION",
            "KENATIA-LICENSE",
        ):
            shutil.copyfile(ASSETS / name, usb_sess / name)
            (usb_sess / name).chmod(0o600)
        copy_host_api(usb_sess / "api")
        copy_host_install(usb_sess / "install")
        copy_host_flush(usb_sess / "flush")
        copy_host_boot_select(usb_sess / "boot-select")
        copy_host_ignition(usb_sess / "ignition")
        (usb_sess / "touch-disable.so").write_bytes(b"touch-shim\n")
        (usb_sess / "touch-disable.so").chmod(0o600)
        (usb_sess / "carplay-touch.so").write_bytes(b"carplay-touch-shim\n")
        (usb_sess / "carplay-touch.so").chmod(0o600)
        (usb_sess / "carplay-dialog.so").write_bytes(b"carplay-dialog-shim\n")
        (usb_sess / "carplay-dialog.so").chmod(0o600)
        (usb_sess / "aa.so").write_bytes(b"aa-shim\n")
        (usb_sess / "aa.so").chmod(0o600)
        (usb_sess / "aa-nms.so").write_bytes(b"aa-nms-shim\n")
        (usb_sess / "aa-nms.so").chmod(0o600)
        (usb_sess / "aa-tcp.so").write_bytes(b"aa-tcp-shim\n")
        (usb_sess / "aa-tcp.so").chmod(0o600)
        (usb_sess / "usbmgr.so").write_bytes(b"usbmgr-shim\n")
        (usb_sess / "usbmgr.so").chmod(0o600)
        (usb_sess / "native.bin").write_bytes(b"\x01\x02\x03\x04" * 16)
        (usb_sess / "branch.bin").write_bytes(b"\xeb\x00\x00\x00")
        (usb_sess / "sizes.bin").write_bytes(struct.pack("<II", 0x6F79C + 64, 0x6F79C + 64))
        (usb_sess / "layout.bin").write_bytes(struct.pack("<II", 0x11223344, 0x55667788))
        (usb_sess / "layout.txt").write_text("40 0\n44 4\n")
        (usb_sess / "vui-path.bin").write_bytes(vui_path_blob)
        (usb_sess / "mmui-path.bin").write_bytes(b"/tmp/open-connect/feature/mmui.xml\x00")
        (usb_sess / "mmui-sizes.bin").write_bytes(struct.pack("<II", 15847, 15847))
        (usb_sess / "mmui-length.bin").write_bytes(struct.pack("<I", 0xE3A02023))
        (usb_sess / "mmui-pointer.bin").write_bytes(struct.pack("<I", 0x00001400))
        (usb_sess / "mmui-count-pointer.bin").write_bytes(struct.pack("<I", 0x000021F8))
        for p in usb_sess.iterdir():
            if p.name not in ("api", "install", "flush", "boot-select", "ignition"):
                p.chmod(0o600)
        mf = "".join(f"{sha(p.read_bytes())}  {p.name}\n" for p in sorted(usb_sess.iterdir()))
        (usb_sess / "files.sha256").write_text(mf)
        (usb_sess / "files.sha256").chmod(0o600)
        (usb_sess / "token").write_text(TOKEN + "\n")
        (usb_sess / "token").chmod(0o600)

        fake_sshd = root / "fake-sshd"
        fake_sshd.write_text("#!/bin/sh\nexit 0\n")
        fake_sshd.chmod(0o700)
        env = {
            **os.environ,
            "OC_HOST_ROOT": str(root),
            "OC_HOST_NONROOT": "1",
            "OC_HOST_PINS": str(pins_file),
            "OC_HOST_SSHD": str(fake_sshd),
            "OC_HOST_WIRELESS_FILE": str(root / "no-wireless"),
        }
        return ram, data, usb_sess, env

    def _call_api(
        self, api_bin: Path, sess: Path, rev: str, op: str, arg="-", exp="-", des="-", *, env
    ):
        (Path(env["OC_HOST_ROOT"]) / "dev/urandom").write_bytes(os.urandom(8192))
        proc = subprocess.run(
            [str(api_bin), "--handle", str(sess), rev, op, arg, exp, des],
            env=env,
            capture_output=True,
            text=True,
            timeout=45,
        )
        return proc, json.loads(proc.stdout)

    def test_fresh_usb_install_upgrade_and_gc_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            ram, data, usb_sess, env = self._build_fixture(root)
            api_bin = usb_sess / "api"

            # 1) Fresh cold USB install via native api -> install binary.
            proc, res = self._call_api(api_bin, usb_sess, "-", "install", env=env)
            self.assertEqual(proc.returncode, 0, (res, proc.stderr))
            self.assertTrue(res["ok"], res)
            self.assertTrue(res["installed"])
            self.assertEqual(res["notice"], "installed")
            self.assertEqual(res["touch"], 1)
            self.assertEqual(res["warning"], 1)
            self.assertEqual(res["base"], 0)
            self.assertEqual(res["carplayAutoshow"], 0)

            rec = (data / "record").read_text().strip().split("|")
            self.assertEqual(rec[1], "active")
            self.assertEqual(rec[9], "3")
            self.assertEqual(rec[12], "installed")
            pkg1 = rec[3]
            snap1 = rec[5]

            # Verify composed outputs: uia.so (+32768 gap + layout patches), mmui.so, vui.so, autostart, index, sm.conf.
            comp1 = data / "composed" / pkg1
            uia_out = (comp1 / "uia.so").read_bytes()
            self.assertEqual(len(uia_out), 674047 + 32768)
            self.assertEqual(uia_out[456604 : 456604 + 64], b"\x01\x02\x03\x04" * 16)
            self.assertEqual(uia_out[49076 : 49076 + 4], b"\xeb\x00\x00\x00")
            self.assertEqual(struct.unpack_from("<II", uia_out, 40), (0x11223344, 0x55667788))
            mmui_out = (comp1 / "mmui.so").read_bytes()
            self.assertEqual(
                mmui_out[15812 : 15812 + 35], b"/tmp/open-connect/feature/mmui.xml\x00"
            )
            vui_out = (comp1 / "vui.so").read_bytes()
            self.assertEqual(vui_out[68196 : 68196 + 24], b"/tmp/open-connect/v.xml\x00")
            self.assertIn("open-connect-boot-select", (root / "usr/bin/autostart").read_text())
            self.assertTrue((root / "usr/bin/open-connect-boot-select").is_file())
            self.assertEqual(
                (root / "sys/class/nvram/nv-config/keys/lvds_speed_restriction").read_text(),
                "disable\n",
            )
            self.assertTrue((data / "snapshots" / snap1 / "boot.plan").is_file())
            self.assertTrue((usb_sess / "admitted").is_symlink())
            self.assertEqual(list(data.glob(".open-connect-initial-*")), [])

            # 2) Boot once via real native boot-select so Settings session can toggle preferences.
            bs_res = subprocess.run(
                [str(root / "usr/bin/open-connect-boot-select"), "select", str(root)],
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(bs_res.returncode, 0, bs_res.stderr)
            self.assertEqual((ram / "selected").read_text().strip(), snap1)

            # Mount a pinned Settings session for pkg1 and toggle touch=0 & carplay-autoshow=1.
            set_sess = ram / "sessions/session-set100"
            set_sess.mkdir(mode=0o700)
            for nm in ("files.sha256", "api", "VERSION"):
                shutil.copyfile(data / "packages" / pkg1 / nm, set_sess / nm)
                (set_sess / nm).chmod(0o700 if nm == "api" else 0o600)
            (ram / "runtime").symlink_to(set_sess)

            p_t0, r_t0 = self._call_api(api_bin, set_sess, snap1, "set", "touch", "1", "0", env=env)
            self.assertEqual(p_t0.returncode, 0, (r_t0, p_t0.stderr))
            self.assertEqual(r_t0["sourceOrder"], 0)
            self.assertEqual(r_t0["sourceOrderCurrent"], 0)
            self.assertEqual(r_t0["menuLoop"], 0)
            self.assertEqual(r_t0["menuLoopCurrent"], 0)
            self.assertEqual(r_t0["holdScroll"], 0)
            self.assertEqual(r_t0["holdScrollCurrent"], 0)
            self.assertNotIn(
                "reorderSources", (data / "snapshots" / snap1 / "index.html").read_text()
            )
            self.assertNotIn("installNav", (data / "snapshots" / snap1 / "index.html").read_text())
            p_as, r_as = self._call_api(
                api_bin, set_sess, r_t0["revision"], "set", "carplay-autoshow", "0", "1", env=env
            )
            self.assertEqual(p_as.returncode, 0, (r_as, p_as.stderr))
            no_awk_env = dict(env, OC_HOST_AWK="/nonexistent/awk")
            p_so, r_so = self._call_api(
                api_bin,
                set_sess,
                r_as["revision"],
                "set",
                "source-order",
                "0",
                "1",
                env=no_awk_env,
            )
            self.assertEqual(p_so.returncode, 0, (r_so, p_so.stderr))
            self.assertEqual(r_so["sourceOrder"], 1)
            self.assertEqual(r_so["sourceOrderCurrent"], 0)
            self.assertTrue(r_so["restart"])
            p_ml, r_ml = self._call_api(
                api_bin,
                set_sess,
                r_so["revision"],
                "set",
                "menu-loop",
                "0",
                "1",
                env=no_awk_env,
            )
            self.assertEqual(p_ml.returncode, 0, (r_ml, p_ml.stderr))
            self.assertEqual(r_ml["menuLoop"], 1)
            self.assertEqual(r_ml["menuLoopCurrent"], 0)
            self.assertTrue(r_ml["restart"])
            p_hs, r_hs = self._call_api(
                api_bin,
                set_sess,
                r_ml["revision"],
                "set",
                "hold-scroll",
                "0",
                "1",
                env=no_awk_env,
            )
            self.assertEqual(p_hs.returncode, 0, (r_hs, p_hs.stderr))
            self.assertEqual(r_hs["holdScroll"], 1)
            self.assertEqual(r_hs["holdScrollCurrent"], 0)
            self.assertTrue(r_hs["restart"])
            # Fresh install defaults Enhanced CarPlay On (1), High-resolution CarPlay Off (0), and Android Auto touchscreen On (1).
            self.assertEqual(r_hs["carplayEnhanced"], 1)
            self.assertEqual(r_hs["carplayEnhancedCurrent"], 1)
            self.assertEqual(r_hs["carplayHd"], 0)
            self.assertEqual(r_hs["carplayHdCurrent"], 0)
            self.assertEqual(r_hs["aaDensity"], 0)
            self.assertEqual(r_hs["aaDensityCurrent"], 0)
            self.assertEqual(r_hs["aaTouch"], 1)
            self.assertEqual(r_hs["aaTouchCurrent"], 1)
            self.assertTrue(
                (data / "snapshots" / snap1 / "config")
                .read_text()
                .startswith("OC2\naa-density=0\n")
            )
            comp_dir = data / "composed" / pkg1
            self.assertIn('lowFidelity="FALSE"', (comp_dir / "carplay-e.xml").read_text())
            self.assertIn('multiTouch="TRUE"', (comp_dir / "carplay-e.xml").read_text())
            self.assertIn('widthPixel="1024"', (comp_dir / "carplay-h.xml").read_text())
            self.assertIn('heightPixel="608"', (comp_dir / "carplay-h.xml").read_text())
            self.assertIn('lowFidelity="FALSE"', (comp_dir / "carplay-eh.xml").read_text())
            self.assertIn('widthPixel="1024"', (comp_dir / "carplay-eh.xml").read_text())
            init_sm = (data / "snapshots" / snap1 / "sm-normal.conf").read_text()
            # Default install enables warning=1 (carplay-dialog.so loads composed blmjcicarplay.so via RPATH).
            self.assertIn('path="/tmp/open-connect/feature/carplay-dialog.so"', init_sm)
            self.assertIn('path="/tmp/open-connect/feature/carplayd"', init_sm)
            self.assertIn('path="/tmp/open-connect/feature/aa.so"', init_sm)
            p_ce, r_ce = self._call_api(
                api_bin, set_sess, r_hs["revision"], "set", "carplay-enhanced", "1", "0", env=env
            )
            self.assertEqual(p_ce.returncode, 0, (r_ce, p_ce.stderr))
            self.assertEqual(r_ce["carplayEnhanced"], 0)
            self.assertEqual(r_ce["carplayEnhancedCurrent"], 1)
            p_ch, r_ch = self._call_api(
                api_bin, set_sess, r_ce["revision"], "set", "carplay-hd", "0", "1", env=env
            )
            self.assertEqual(p_ch.returncode, 0, (r_ch, p_ch.stderr))
            self.assertEqual(r_ch["carplayHd"], 1)
            self.assertEqual(r_ch["carplayHdCurrent"], 0)
            p_aa, r_aa = self._call_api(
                api_bin, set_sess, r_ch["revision"], "set", "aa-touch", "1", "0", env=env
            )
            self.assertEqual(p_aa.returncode, 0, (r_aa, p_aa.stderr))
            self.assertEqual(r_aa["aaTouch"], 0)
            self.assertEqual(r_aa["aaTouchCurrent"], 1)
            snap_mod = r_aa["revision"]
            snap_sm = (data / "snapshots" / snap_mod / "sm-normal.conf").read_text()
            self.assertIn('path="/tmp/open-connect/feature/carplay-dialog.so"', snap_sm)
            self.assertIn('path="/usr/bin/carplayd"', snap_sm)
            # warning=1 keeps aa.so active for native NoteOnUseData bypass (#300) even when aa-touch=0.
            self.assertIn('path="/tmp/open-connect/feature/aa.so"', snap_sm)
            snap_idx = (data / "snapshots" / snap_mod / "index.html").read_text()
            self.assertIn("reorderSources", snap_idx)
            self.assertIn("installNav", snap_idx)
            self.assertIn(",1,1,1]));", snap_idx)
            self.assertNotIn("_ocAaWireless", snap_idx)
            self.assertNotIn("patchNetmgmt", snap_idx)

            # Toggling aa-wireless 0 -> 1 and 1 -> 0 MUST re-render index.html (B3)
            # with syntactically valid JS and zero leaked markers in both states (B2).
            p_waa_on, r_waa_on = self._call_api(
                api_bin, set_sess, snap_mod, "set", "aa-wireless", "0", "1", env=env
            )
            self.assertEqual(p_waa_on.returncode, 0, (r_waa_on, p_waa_on.stderr))
            self.assertEqual(r_waa_on["aaWireless"], 1)
            snap_waa_on = r_waa_on["revision"]
            idx_waa_on = (data / "snapshots" / snap_waa_on / "index.html").read_text()
            self.assertIn("fw._ocAaWireless = 1;", idx_waa_on)
            self.assertIn("patchNetmgmt", idx_waa_on)
            self.assertNotIn("OPEN_CONNECT_WAA", idx_waa_on)
            self.assertIn(
                'path="/tmp/open-connect/feature/aap_service"',
                (data / "snapshots" / snap_waa_on / "sm-normal.conf").read_text(),
            )

            # Toggling prefer-wireless 0 -> 1 and 1 -> 0 with aa-wireless=1 MUST regenerate
            # sm-normal.conf / sm-wcp.conf with usbmgr.so and restore stock svcjciusbmgr.so.
            p_pw_on, r_pw_on = self._call_api(
                api_bin, set_sess, snap_waa_on, "set", "prefer-wireless", "0", "1", env=env
            )
            self.assertEqual(p_pw_on.returncode, 0, (r_pw_on, p_pw_on.stderr))
            self.assertEqual(r_pw_on["preferWireless"], 1)
            self.assertEqual(r_pw_on["preferWirelessCurrent"], 0)
            self.assertTrue(r_pw_on["restart"])
            snap_pw_on = r_pw_on["revision"]
            for prof in ("sm-normal.conf", "sm-wcp.conf"):
                self.assertIn(
                    "/tmp/open-connect/feature/usbmgr.so",
                    (data / "snapshots" / snap_pw_on / prof).read_text(),
                )
            p_pw_off, r_pw_off = self._call_api(
                api_bin, set_sess, snap_pw_on, "set", "prefer-wireless", "1", "0", env=env
            )
            self.assertEqual(p_pw_off.returncode, 0, (r_pw_off, p_pw_off.stderr))
            self.assertEqual(r_pw_off["preferWireless"], 0)
            snap_waa_on = r_pw_off["revision"]
            for prof in ("sm-normal.conf", "sm-wcp.conf"):
                self.assertNotIn(
                    "/tmp/open-connect/feature/usbmgr.so",
                    (data / "snapshots" / snap_waa_on / prof).read_text(),
                )

            p_waa_off, r_waa_off = self._call_api(
                api_bin, set_sess, snap_waa_on, "set", "aa-wireless", "1", "0", env=env
            )
            self.assertEqual(p_waa_off.returncode, 0, (r_waa_off, p_waa_off.stderr))
            self.assertEqual(r_waa_off["aaWireless"], 0)
            snap_mod = r_waa_off["revision"]
            idx_waa_off = (data / "snapshots" / snap_mod / "index.html").read_text()
            self.assertNotIn("_ocAaWireless", idx_waa_off)
            self.assertNotIn("patchNetmgmt", idx_waa_off)
            self.assertNotIn("OPEN_CONNECT_WAA", idx_waa_off)
            self.assertIn(
                'path="/usr/bin/aap_service"',
                (data / "snapshots" / snap_mod / "sm-normal.conf").read_text(),
            )

            # With wireless=0 and aa-wireless=0, toggling prefer-wireless 0 -> 1 -> 0 updates
            # ONLY sm-wcp.conf (factory WCP) while leaving sm-normal.conf on stock svcjciusbmgr.so.
            p_pw0_on, r_pw0_on = self._call_api(
                api_bin, set_sess, snap_mod, "set", "prefer-wireless", "0", "1", env=env
            )
            self.assertEqual(p_pw0_on.returncode, 0, (r_pw0_on, p_pw0_on.stderr))
            self.assertEqual(r_pw0_on["preferWireless"], 1)
            snap_pw0_on = r_pw0_on["revision"]
            self.assertIn(
                "/tmp/open-connect/feature/usbmgr.so",
                (data / "snapshots" / snap_pw0_on / "sm-wcp.conf").read_text(),
            )
            self.assertNotIn(
                "/tmp/open-connect/feature/usbmgr.so",
                (data / "snapshots" / snap_pw0_on / "sm-normal.conf").read_text(),
            )
            p_pw0_off, r_pw0_off = self._call_api(
                api_bin, set_sess, snap_pw0_on, "set", "prefer-wireless", "1", "0", env=env
            )
            self.assertEqual(p_pw0_off.returncode, 0, (r_pw0_off, p_pw0_off.stderr))
            self.assertEqual(r_pw0_off["preferWireless"], 0)
            snap_mod = r_pw0_off["revision"]
            self.assertNotIn(
                "/tmp/open-connect/feature/usbmgr.so",
                (data / "snapshots" / snap_mod / "sm-wcp.conf").read_text(),
            )

            # Mode 2 (Wireless only) wraps usbmgr.so in BOTH sm-normal.conf and sm-wcp.conf
            # even when wireless=0 and aa-wireless=0; 1 -> 2 -> 1 and 2 -> 2 (no-op) work cleanly;
            # invalid value 3 is rejected.
            p_pw2_on, r_pw2_on = self._call_api(
                api_bin, set_sess, snap_mod, "set", "prefer-wireless", "0", "2", env=env
            )
            self.assertEqual(p_pw2_on.returncode, 0, (r_pw2_on, p_pw2_on.stderr))
            self.assertEqual(r_pw2_on["preferWireless"], 2)
            self.assertEqual(r_pw2_on["preferWirelessCurrent"], 0)
            self.assertTrue(r_pw2_on["restart"])
            snap_pw2_on = r_pw2_on["revision"]
            for prof in ("sm-normal.conf", "sm-wcp.conf"):
                self.assertIn(
                    "/tmp/open-connect/feature/usbmgr.so",
                    (data / "snapshots" / snap_pw2_on / prof).read_text(),
                )
            p_pw2_noop, r_pw2_noop = self._call_api(
                api_bin, set_sess, snap_pw2_on, "set", "prefer-wireless", "2", "2", env=env
            )
            self.assertEqual(p_pw2_noop.returncode, 0, (r_pw2_noop, p_pw2_noop.stderr))
            self.assertEqual(r_pw2_noop["preferWireless"], 2)
            self.assertEqual(r_pw2_noop["revision"], snap_pw2_on)
            p_pw2_to1, r_pw2_to1 = self._call_api(
                api_bin, set_sess, snap_pw2_on, "set", "prefer-wireless", "2", "1", env=env
            )
            self.assertEqual(p_pw2_to1.returncode, 0, (r_pw2_to1, p_pw2_to1.stderr))
            self.assertEqual(r_pw2_to1["preferWireless"], 1)
            snap_pw2_1 = r_pw2_to1["revision"]
            self.assertNotIn(
                "/tmp/open-connect/feature/usbmgr.so",
                (data / "snapshots" / snap_pw2_1 / "sm-normal.conf").read_text(),
            )
            self.assertIn(
                "/tmp/open-connect/feature/usbmgr.so",
                (data / "snapshots" / snap_pw2_1 / "sm-wcp.conf").read_text(),
            )
            p_pw1_to2, r_pw1_to2 = self._call_api(
                api_bin, set_sess, snap_pw2_1, "set", "prefer-wireless", "1", "2", env=env
            )
            self.assertEqual(p_pw1_to2.returncode, 0, (r_pw1_to2, p_pw1_to2.stderr))
            self.assertEqual(r_pw1_to2["preferWireless"], 2)
            snap_pw2_on = r_pw1_to2["revision"]
            self.assertIn(
                "/tmp/open-connect/feature/usbmgr.so",
                (data / "snapshots" / snap_pw2_on / "sm-normal.conf").read_text(),
            )
            p_pw_bad, _ = self._call_api(
                api_bin, set_sess, snap_pw2_on, "set", "prefer-wireless", "2", "3", env=env
            )
            self.assertNotEqual(p_pw_bad.returncode, 0)
            p_pw2_off, r_pw2_off = self._call_api(
                api_bin, set_sess, snap_pw2_on, "set", "prefer-wireless", "2", "0", env=env
            )
            self.assertEqual(p_pw2_off.returncode, 0, (r_pw2_off, p_pw2_off.stderr))
            self.assertEqual(r_pw2_off["preferWireless"], 0)
            self.assertEqual(r_pw2_off["preferWirelessCurrent"], 0)
            snap_mod = r_pw2_off["revision"]
            for prof in ("sm-normal.conf", "sm-wcp.conf"):
                self.assertNotIn(
                    "/tmp/open-connect/feature/usbmgr.so",
                    (data / "snapshots" / snap_mod / prof).read_text(),
                )

            # Toggling hud-nav 0 -> 1 -> 0 updates config and reports hudNav/hudNavCurrent.
            p_hn_on, r_hn_on = self._call_api(
                api_bin, set_sess, snap_mod, "set", "hud-nav", "0", "1", env=env
            )
            self.assertEqual(p_hn_on.returncode, 0, (r_hn_on, p_hn_on.stderr))
            self.assertEqual(r_hn_on["hudNav"], 1)
            self.assertEqual(r_hn_on["hudNavCurrent"], 0)
            self.assertTrue(r_hn_on["restart"])
            snap_hn_on = r_hn_on["revision"]
            self.assertIn("hud-nav=1\n", (data / "snapshots" / snap_hn_on / "config").read_text())
            p_hn_off, r_hn_off = self._call_api(
                api_bin, set_sess, snap_hn_on, "set", "hud-nav", "1", "0", env=env
            )
            self.assertEqual(p_hn_off.returncode, 0, (r_hn_off, p_hn_off.stderr))
            self.assertEqual(r_hn_off["hudNav"], 0)
            snap_mod = r_hn_off["revision"]
            self.assertIn("hud-nav=0\n", (data / "snapshots" / snap_mod / "config").read_text())

            # With warning=0 and all other AA features off (aa-touch=0, aa-wireless=0, hud-nav=0),
            # toggling aa-density 0 -> 1 -> 2 -> 2 (no-op) -> 0 MUST flip aa_any in both
            # sm-normal.conf and sm-wcp.conf (need_sm + oc_seal_publish same_aa lockstep),
            # and reject invalid values 3 and 120.
            p_w_off, r_w_off = self._call_api(
                api_bin, set_sess, snap_mod, "set", "warning", "1", "0", env=env
            )
            self.assertEqual(p_w_off.returncode, 0, (r_w_off, p_w_off.stderr))
            snap_aad0 = r_w_off["revision"]
            for prof in ("sm-normal.conf", "sm-wcp.conf"):
                self.assertIn(
                    'path="/jci/aapa/blmjciaapa.so"',
                    (data / "snapshots" / snap_aad0 / prof).read_text(),
                )
            p_aad1, r_aad1 = self._call_api(
                api_bin, set_sess, snap_aad0, "set", "aa-density", "0", "1", env=env
            )
            self.assertEqual(p_aad1.returncode, 0, (r_aad1, p_aad1.stderr))
            self.assertEqual(r_aad1["aaDensity"], 1)
            self.assertEqual(r_aad1["aaDensityCurrent"], 0)
            self.assertTrue(r_aad1["restart"])
            snap_aad1 = r_aad1["revision"]
            self.assertTrue(
                (data / "snapshots" / snap_aad1 / "config")
                .read_text()
                .startswith("OC2\naa-density=1\n")
            )
            for prof in ("sm-normal.conf", "sm-wcp.conf"):
                self.assertIn(
                    'path="/tmp/open-connect/feature/aa.so"',
                    (data / "snapshots" / snap_aad1 / prof).read_text(),
                )
            p_aad2, r_aad2 = self._call_api(
                api_bin, set_sess, snap_aad1, "set", "aa-density", "1", "2", env=env
            )
            self.assertEqual(p_aad2.returncode, 0, (r_aad2, p_aad2.stderr))
            self.assertEqual(r_aad2["aaDensity"], 2)
            self.assertEqual(r_aad2["aaDensityCurrent"], 0)
            snap_aad2 = r_aad2["revision"]
            self.assertTrue(
                (data / "snapshots" / snap_aad2 / "config")
                .read_text()
                .startswith("OC2\naa-density=2\n")
            )
            p_aad2_noop, r_aad2_noop = self._call_api(
                api_bin, set_sess, snap_aad2, "set", "aa-density", "2", "2", env=env
            )
            self.assertEqual(p_aad2_noop.returncode, 0, (r_aad2_noop, p_aad2_noop.stderr))
            self.assertEqual(r_aad2_noop["aaDensity"], 2)
            self.assertEqual(r_aad2_noop["revision"], snap_aad2)
            for bad_val in ("3", "120"):
                p_aad_bad, _ = self._call_api(
                    api_bin, set_sess, snap_aad2, "set", "aa-density", "2", bad_val, env=env
                )
                self.assertNotEqual(p_aad_bad.returncode, 0)
            p_aad_off, r_aad_off = self._call_api(
                api_bin, set_sess, snap_aad2, "set", "aa-density", "2", "0", env=env
            )
            self.assertEqual(p_aad_off.returncode, 0, (r_aad_off, p_aad_off.stderr))
            self.assertEqual(r_aad_off["aaDensity"], 0)
            self.assertEqual(r_aad_off["aaDensityCurrent"], 0)
            snap_aad_back = r_aad_off["revision"]
            for prof in ("sm-normal.conf", "sm-wcp.conf"):
                self.assertIn(
                    'path="/jci/aapa/blmjciaapa.so"',
                    (data / "snapshots" / snap_aad_back / prof).read_text(),
                )
            p_w_on, r_w_on = self._call_api(
                api_bin, set_sess, snap_aad_back, "set", "warning", "0", "1", env=env
            )
            self.assertEqual(p_w_on.returncode, 0, (r_w_on, p_w_on.stderr))
            snap_mod = r_w_on["revision"]
            if shutil.which("node"):
                for html in (snap_idx, idx_waa_on, idx_waa_off):
                    script = html.split("<script>", 1)[1].split("</script>", 1)[0]
                    subprocess.run(
                        ["node", "-e", "new (require('node:vm').Script)(process.argv[1])", script],
                        check=True,
                        timeout=5,
                    )

            # 3) Upgrade from active via a second USB session (different VERSION) -> preserves touch=0, carplay-autoshow=1, source-order=1, menu-loop=1 & hold-scroll=1!
            usb2 = ram / "sessions/session-usb200"
            shutil.copytree(
                usb_sess, usb2, symlinks=False, ignore=shutil.ignore_patterns("admitted")
            )
            usb2.chmod(0o700)
            (usb2 / "VERSION").write_text("0.4.0-upgrade\n")
            (usb2 / "files.sha256").unlink()
            (usb2 / "token").unlink()
            mf2 = "".join(f"{sha(p.read_bytes())}  {p.name}\n" for p in sorted(usb2.iterdir()))
            (usb2 / "files.sha256").write_text(mf2)
            (usb2 / "files.sha256").chmod(0o600)
            (usb2 / "token").write_text(TOKEN + "\n")
            (usb2 / "token").chmod(0o600)
            (ram / "usb-runtime").unlink()
            (ram / "usb-runtime").symlink_to(usb2)

            p_up, r_up = self._call_api(usb2 / "api", usb2, snap_mod, "install", env=env)
            self.assertEqual(p_up.returncode, 0, (r_up, p_up.stderr))
            self.assertTrue(r_up["ok"], r_up)
            self.assertEqual(r_up["touch"], 0)
            self.assertEqual(r_up["carplayAutoshow"], 1)
            self.assertEqual(r_up["carplayEnhanced"], 0)
            self.assertEqual(r_up["carplayHd"], 1)
            self.assertEqual(r_up["aaTouch"], 0)
            self.assertEqual(r_up["sourceOrder"], 1)
            self.assertEqual(r_up["menuLoop"], 1)
            self.assertEqual(r_up["holdScroll"], 1)
            rec_up = (data / "record").read_text().strip().split("|")
            self.assertNotEqual(rec_up[3], pkg1)
            self.assertEqual(rec_up[1], "active")
            self.assertFalse(
                (root / "sys/class/nvram/nv-config/keys/lvds_speed_restriction").exists()
            )

    def test_fresh_install_fail_closed_and_cleans_initial_staging_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            _, data, usb_sess, env = self._build_fixture(root)
            api_bin = usb_sess / "api"

            # Tampered stock dependency -> unsupported_original & no leftover data or .open-connect-initial-*
            mgr = root / "jci/lib/libjciuiamgr.so"
            orig_mgr = mgr.read_bytes()
            mgr.write_bytes(b"corrupted manager\n")
            proc, err = self._call_api(api_bin, usb_sess, "-", "install", env=env)
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(err["error"], "unsupported_original")
            self.assertFalse(data.exists())
            self.assertEqual(list(data.parent.glob(".open-connect-initial-*")), [])
            mgr.write_bytes(orig_mgr)

            # Tampered install binary in USB session -> incomplete_maintenance_bundle
            orig_inst = (usb_sess / "install").read_bytes()
            (usb_sess / "install").write_bytes(b"corrupt")
            (usb_sess / "install").chmod(0o700)
            proc2, err2 = self._call_api(api_bin, usb_sess, "-", "install", env=env)
            self.assertNotEqual(proc2.returncode, 0)
            self.assertEqual(err2["error"], "incomplete_maintenance_bundle")
            (usb_sess / "install").write_bytes(orig_inst)
            (usb_sess / "install").chmod(0o700)

    def test_boot_recover_reconciles_pending_nvram_budget_reseal_and_removed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            ram, data, usb_sess, env = self._build_fixture(root)
            api_bin = usb_sess / "api"
            bs_bin = root / "usr/bin/open-connect-boot-select"

            # Fresh install first so we have a real valid state directory & package.
            proc, res = self._call_api(api_bin, usb_sess, "-", "install", env=env)
            self.assertEqual(proc.returncode, 0, (res, proc.stderr))
            rec = (data / "record").read_text().strip().split("|")
            pkg_id, base_id = rec[3], rec[4]
            pkg_dir = data / "packages" / pkg_id
            rec_exec = ram / ".recover-test"
            rec_exec.mkdir(mode=0o700)
            inst_ram = rec_exec / "install"
            shutil.copyfile(pkg_dir / "install", inst_ram)
            inst_ram.chmod(0o700)

            def cold_ram():
                for child in ram.iterdir():
                    if child.name in ("lock", ".recover-test"):
                        continue
                    if child.is_dir() and not child.is_symlink():
                        shutil.rmtree(child)
                    else:
                        child.unlink()

            # 1) budget==0 with touch=1 (nvram=disable): boot-select returns 95,
            #    install --boot-recover reverts NVRAM to base (absent), then boot-select exits 2 (stock)!
            cold_ram()
            rec[9] = "0"
            (data / "record").write_text("|".join(rec) + "\n")
            bs0 = subprocess.run([str(bs_bin), "select", str(root)], env=env, capture_output=True)
            self.assertEqual(bs0.returncode, 95)
            br0 = subprocess.run(
                [str(inst_ram), "--boot-recover", str(pkg_dir), str(rec_exec)],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(br0.returncode, 0, br0.stdout + br0.stderr)
            self.assertFalse(
                (root / "sys/class/nvram/nv-config/keys/lvds_speed_restriction").exists()
            )
            bs_stock = subprocess.run(
                [str(bs_bin), "select", str(root)], env=env, capture_output=True
            )
            self.assertEqual(bs_stock.returncode, 2, bs_stock.stderr)

            # 2) Post-ACC-off replenishment (rec[10] != boot, even on door-open ACC_Sense=0):
            #    budget replenishes to 3, touch=1 needs nvram=disable again -> boot-select returns 95 ->
            #    install --boot-recover re-applies NVRAM=disable -> boot-select exits 0!
            (root / "sys/class/gpio/ACC_Sense/value").write_text("0\n")
            rec2 = (data / "record").read_text().strip().split("|")
            rec2[10] = rec2[11]  # mark previous boot as clean ACC-off
            (data / "record").write_text("|".join(rec2) + "\n")
            cold_ram()
            bs1 = subprocess.run([str(bs_bin), "select", str(root)], env=env, capture_output=True)
            self.assertEqual(bs1.returncode, 95)
            br1 = subprocess.run(
                [str(inst_ram), "--boot-recover", str(pkg_dir), str(rec_exec)],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(br1.returncode, 0, br1.stdout + br1.stderr)
            self.assertEqual(
                (root / "sys/class/nvram/nv-config/keys/lvds_speed_restriction").read_text(),
                "disable\n",
            )
            bs_ok = subprocess.run([str(bs_bin), "select", str(root)], env=env, capture_output=True)
            self.assertEqual(bs_ok.returncode, 0, bs_ok.stderr)
            self.assertEqual((data / "record").read_text().strip().split("|")[9:11], ["2", "-"])

            # 2b) Same-kernel rec[10] == boot under ACC_Sense=0 with budget=0 must NOT replenish:
            #     boot-select returns 95 (nvram=disable needs revert), --boot-recover reverts NVRAM
            #     to absent and keeps budget=0, and boot-select then exits 2 (OC_STOCK).
            rec2b = (data / "record").read_text().strip().split("|")
            same_boot = "11111111-1234-1234-1234-123456789abc"
            rec2b[9] = "0"
            rec2b[10] = same_boot
            rec2b[11] = "-"
            (data / "record").write_text("|".join(rec2b) + "\n")
            cold_ram()
            (ram / "boot-id").symlink_to(same_boot)
            bs2b = subprocess.run([str(bs_bin), "select", str(root)], env=env, capture_output=True)
            self.assertEqual(bs2b.returncode, 95)
            br2b = subprocess.run(
                [str(inst_ram), "--boot-recover", str(pkg_dir), str(rec_exec)],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(br2b.returncode, 0, br2b.stdout + br2b.stderr)
            self.assertFalse(
                (root / "sys/class/nvram/nv-config/keys/lvds_speed_restriction").exists()
            )
            self.assertEqual(
                (data / "record").read_text().strip().split("|")[9:11], ["0", same_boot]
            )
            bs2b_stock = subprocess.run(
                [str(bs_bin), "select", str(root)], env=env, capture_output=True
            )
            self.assertEqual(bs2b_stock.returncode, 2, bs2b_stock.stderr)
            self.assertEqual((data / "record").read_text().strip().split("|")[9:11], ["0", "-"])

            # 2c) Missing/corrupt ACC_Sense with prior-boot rec[10] != boot keeps boot-select and
            #     --boot-recover in sync (replenishes NVRAM=disable and budget).
            acc_path = root / "sys/class/gpio/ACC_Sense/value"
            acc_path.unlink()
            rec2c = (data / "record").read_text().strip().split("|")
            rec2c[10] = rec2c[11]  # mark previous boot as clean ACC-off
            (data / "record").write_text("|".join(rec2c) + "\n")
            cold_ram()
            bs2c = subprocess.run([str(bs_bin), "select", str(root)], env=env, capture_output=True)
            self.assertEqual(bs2c.returncode, 95)
            br2c = subprocess.run(
                [str(inst_ram), "--boot-recover", str(pkg_dir), str(rec_exec)],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(br2c.returncode, 0, br2c.stdout + br2c.stderr)
            self.assertEqual(
                (root / "sys/class/nvram/nv-config/keys/lvds_speed_restriction").read_text(),
                "disable\n",
            )
            bs2c_ok = subprocess.run(
                [str(bs_bin), "select", str(root)], env=env, capture_output=True
            )
            self.assertEqual(bs2c_ok.returncode, 0, bs2c_ok.stderr)
            self.assertEqual((data / "record").read_text().strip().split("|")[9:11], ["2", "-"])
            acc_path.write_text("1\n")

            # 3) D/reseal hint -> recheck + reseal + unlink D/reseal -> boot-select exits 0!
            rec3 = (data / "record").read_text().strip().split("|")
            cold_ram()
            (data / "reseal").write_text(rec3[5] + "\n")
            (data / "reseal").chmod(0o600)
            br2 = subprocess.run(
                [str(inst_ram), "--boot-recover", str(pkg_dir), str(rec_exec)],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(br2.returncode, 0, br2.stdout + br2.stderr)
            self.assertFalse((data / "reseal").exists())
            bs_ok2 = subprocess.run(
                [str(bs_bin), "select", str(root)], env=env, capture_output=True
            )
            self.assertEqual(bs_ok2.returncode, 0, bs_ok2.stderr)

            # 4) Stale valid owned 0600 D/reseal (superseded snapshot ID) is retired by --boot-recover.
            cold_ram()
            (data / "reseal").write_text(("a" * 64) + "\n")
            (data / "reseal").chmod(0o600)
            br_stale = subprocess.run(
                [str(inst_ram), "--boot-recover", str(pkg_dir), str(rec_exec)],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(br_stale.returncode, 0, br_stale.stdout + br_stale.stderr)
            self.assertFalse((data / "reseal").exists())

            # 4b) Tampered D/reseal (bad mode) -> fails closed!
            cold_ram()
            (data / "reseal").write_text(rec3[5] + "\n")
            (data / "reseal").chmod(0o644)
            br_bad = subprocess.run(
                [str(inst_ram), "--boot-recover", str(pkg_dir), str(rec_exec)],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertNotEqual(br_bad.returncode, 0)
            (data / "reseal").unlink()

            # 5) Pending uninstall -> install --boot-recover reconciles, restores stock autostart,
            #    removes open-connect-boot-select & data dir, returns 1 so startup-hook boots stock!
            rec4 = (data / "record").read_text().strip().split("|")
            rec4[1] = "uninstall"
            rec4[6] = rec4[5]
            rec4[7] = base_id
            (data / "record").write_text("|".join(rec4) + "\n")
            br_un = subprocess.run(
                [str(inst_ram), "--boot-recover", str(pkg_dir), str(rec_exec)],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertNotEqual(br_un.returncode, 0)
            self.assertFalse(data.exists())
            self.assertFalse(bs_bin.exists())
            self.assertNotIn("open-connect-boot-select", (root / "usr/bin/autostart").read_text())
            self.assertFalse(
                (root / "sys/class/nvram/nv-config/keys/lvds_speed_restriction").exists()
            )

    def test_r1_regressions_purge_recover_dvd_upgrade_touch2_drift_fence_and_reinstall(self):
        """Cover PR #222 R1 findings: H1 (purge/empty D recover w/ live Settings), M1 (retired dvd
        catalog upgrade), M2 (unpinned legacy backend.sh fence), M3 (Step-3 rotated reseal cleanup
        & OCBP1 header check), M4 (touch=2 drift pre-prepare refusal), and reinstall from removed."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            ram, data, usb_sess, env = self._build_fixture(root)
            api_bin = usb_sess / "api"
            bs_bin = root / "usr/bin/open-connect-boot-select"

            # Fresh install + boot once so Settings session is live.
            proc, res = self._call_api(api_bin, usb_sess, "-", "install", env=env)
            self.assertEqual(proc.returncode, 0, (res, proc.stderr))
            rec = (data / "record").read_text().strip().split("|")
            pkg1, base_id, snap1 = rec[3], rec[4], rec[5]
            self.assertEqual(
                subprocess.run(
                    [str(bs_bin), "select", str(root)], env=env, capture_output=True
                ).returncode,
                0,
            )
            set_sess = ram / "sessions/session-setr1"
            set_sess.mkdir(mode=0o700)
            for nm in ("files.sha256", "api", "VERSION"):
                shutil.copyfile(data / "packages" / pkg1 / nm, set_sess / nm)
                (set_sess / nm).chmod(0o700 if nm == "api" else 0o600)
            (ram / "runtime").symlink_to(set_sess)

            # (M4) Switch to touch=2, drift touch pin -> USB upgrade must fail pre-prepare with touch_inputs_changed!
            p_t2, r_t2 = self._call_api(api_bin, set_sess, snap1, "set", "touch", "1", "2", env=env)
            self.assertEqual(p_t2.returncode, 0, (r_t2, p_t2.stderr))
            t2_snap = r_t2["revision"]
            dev_svc = root / "jci/devices/svc-com-jci-cpp-devices.so"
            orig_dev = dev_svc.read_bytes()
            dev_svc.write_bytes(b"drifted devices svc\n")
            before_rec = (data / "record").read_bytes()
            p_dr, r_dr = self._call_api(api_bin, usb_sess, t2_snap, "install", env=env)
            self.assertNotEqual(p_dr.returncode, 0)
            self.assertEqual(r_dr["error"], "touch_inputs_changed")
            self.assertEqual((data / "record").read_bytes(), before_rec)
            dev_svc.write_bytes(orig_dev)
            # Switch back to touch=1 for subsequent tests.
            p_t1, r_t1 = self._call_api(
                api_bin, set_sess, t2_snap, "set", "touch", "2", "1", env=env
            )
            self.assertEqual(p_t1.returncode, 0, (r_t1, p_t1.stderr))
            cur_snap = r_t1["revision"]

            # (M1) Upgrade from active snapshot containing retired service.dvd=0 succeeds and drops dvd.
            dvd_work = data / "snapshots/.new-dvd"
            shutil.copytree(data / "snapshots" / cur_snap, dvd_work)
            dvd_work.chmod(0o700)
            dvd_cfg = (
                (dvd_work / "config")
                .read_text()
                .replace(
                    "service-ids=android-auto,pandora,siriusxm\n",
                    "service-ids=android-auto,dvd,pandora,siriusxm\n",
                )
                .replace(
                    "service.pandora=1\n",
                    "service.dvd=0\nservice.pandora=0\n",
                )
            )
            (dvd_work / "config").write_text(dvd_cfg)
            (dvd_work / "config").chmod(0o600)
            (dvd_work / "files.sha256").unlink()
            (dvd_work / "boot.plan").unlink(missing_ok=True)
            dvd_mf = "".join(
                f"{sha(p.read_bytes())}  {p.name}\n" for p in sorted(dvd_work.iterdir())
            )
            (dvd_work / "files.sha256").write_text(dvd_mf)
            (dvd_work / "files.sha256").chmod(0o600)
            dvd_snap = sha(dvd_mf.encode())
            dvd_work.rename(data / "snapshots" / dvd_snap)
            dvd_rec = (data / "record").read_text().strip().split("|")
            dvd_rec[5] = dvd_snap
            (data / "record").write_text("|".join(dvd_rec) + "\n")

            p_dvd, r_dvd = self._call_api(api_bin, usb_sess, dvd_snap, "install", env=env)
            self.assertEqual(p_dvd.returncode, 0, (r_dvd, p_dvd.stderr))
            self.assertTrue(r_dvd["ok"], r_dvd)
            self.assertEqual(r_dvd["pandora"], 0)
            new_rec = (data / "record").read_text().strip().split("|")
            new_cfg_txt = (data / "snapshots" / new_rec[5] / "config").read_text()
            self.assertNotIn("service.dvd=", new_cfg_txt)
            self.assertIn("service.pandora=0\n", new_cfg_txt)

            # (M2) Unpinned (or substring-spoofed) legacy backend.sh is refused by oc_usb_fence(),
            # while a genuine whole-line pinned backend.sh passes oc_usb_fence().
            def make_legacy_pkg_snap(tag: str, backend_text: str):
                lp_w = data / f"packages/.leg-{tag}"
                shutil.copytree(data / "packages" / new_rec[3], lp_w)
                lp_w.chmod(0o700)
                (lp_w / "backend.sh").write_text(backend_text)
                (lp_w / "backend.sh").chmod(0o600)
                (lp_w / "files.sha256").unlink()
                lmf = "".join(f"{sha(p.read_bytes())}  {p.name}\n" for p in sorted(lp_w.iterdir()))
                (lp_w / "files.sha256").write_text(lmf)
                (lp_w / "files.sha256").chmod(0o600)
                lp_id = sha(lmf.encode())
                lp_w.rename(data / "packages" / lp_id)
                ls_w = data / f"snapshots/.legsnap-{tag}"
                shutil.copytree(data / "snapshots" / new_rec[5], ls_w)
                ls_w.chmod(0o700)
                lcfg = new_cfg_txt.replace(f"package={new_rec[3]}\n", f"package={lp_id}\n", 1)
                (ls_w / "config").write_text(lcfg)
                (ls_w / "config").chmod(0o600)
                (ls_w / "files.sha256").unlink()
                (ls_w / "boot.plan").unlink(missing_ok=True)
                lsmf = "".join(f"{sha(p.read_bytes())}  {p.name}\n" for p in sorted(ls_w.iterdir()))
                (ls_w / "files.sha256").write_text(lsmf)
                (ls_w / "files.sha256").chmod(0o600)
                ls_id = sha(lsmf.encode())
                ls_w.rename(data / "snapshots" / ls_id)
                return lp_id, ls_id

            saved_sel = (ram / "selected").read_bytes()
            for tag, body in (
                ("unpinned", "#!/bin/sh\n# unpinned legacy dev.22\n"),
                ("substring", "#!/bin/sh\n# spoof # Open Connect pinned Settings 1\n"),
                ("suffix", "#!/bin/sh\n# Open Connect pinned Settings 10\n"),
            ):
                lp_id, ls_id = make_legacy_pkg_snap(tag, body)
                (ram / "selected").write_text(ls_id + "\n")
                shutil.copyfile(
                    data / "packages" / lp_id / "files.sha256", set_sess / "files.sha256"
                )
                shutil.copyfile(data / "packages" / lp_id / "backend.sh", set_sess / "backend.sh")
                p_unp, r_unp = self._call_api(api_bin, usb_sess, new_rec[5], "recover", env=env)
                self.assertNotEqual(p_unp.returncode, 0, tag)
                self.assertEqual(r_unp["error"], "invalid_legacy_runtime", tag)
            lp_pin, ls_pin = make_legacy_pkg_snap(
                "pinned", "#!/bin/sh\n# Open Connect pinned Settings 1\n"
            )
            (ram / "selected").write_text(ls_pin + "\n")
            shutil.copyfile(data / "packages" / lp_pin / "files.sha256", set_sess / "files.sha256")
            shutil.copyfile(data / "packages" / lp_pin / "backend.sh", set_sess / "backend.sh")
            p_pin, r_pin = self._call_api(api_bin, usb_sess, new_rec[5], "recover", env=env)
            self.assertEqual(p_pin.returncode, 0, (r_pin, p_pin.stderr))
            self.assertTrue(r_pin["ok"], r_pin)
            (set_sess / "backend.sh").unlink()
            shutil.copyfile(data / "packages" / pkg1 / "files.sha256", set_sess / "files.sha256")
            (ram / "selected").write_bytes(saved_sel)

            # (M3) oc_boot_recover unlinks D/reseal even if Step 3 NVRAM apply rotates rec[5].
            pkg_now = data / "packages" / new_rec[3]
            rec_exec = ram / ".recover-r1"
            rec_exec.mkdir(mode=0o700)
            inst_ram = rec_exec / "install"
            shutil.copyfile(pkg_now / "install", inst_ram)
            inst_ram.chmod(0o700)
            for child in list(ram.iterdir()):
                if child.name not in ("lock", ".recover-r1", "sessions", "usb-runtime"):
                    if child.is_dir() and not child.is_symlink():
                        shutil.rmtree(child)
                    else:
                        child.unlink()
            m3_rec = list(new_rec)
            m3_rec[9] = "0"
            (data / "record").write_text("|".join(m3_rec) + "\n")
            (data / "reseal").write_text(m3_rec[5] + "\n")
            (data / "reseal").chmod(0o600)
            br_m3 = subprocess.run(
                [str(inst_ram), "--boot-recover", str(pkg_now), str(rec_exec)],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(br_m3.returncode, 0, br_m3.stdout + br_m3.stderr)
            self.assertFalse((data / "reseal").exists())

            # (M3b) Wrong OCBP1 header in a hash-valid snapshot with matching D/reseal must be
            # refused at Step 4 (after Step 2 passes and writes ram/boot-id)!
            m3b_rec_raw = (data / "record").read_text()
            m3b_rec = m3b_rec_raw.strip().split("|")
            bad_bp_w = data / "snapshots/.badbp"
            shutil.copytree(data / "snapshots" / m3b_rec[5], bad_bp_w)
            bad_bp_w.chmod(0o700)
            orig_bp = (bad_bp_w / "boot.plan").read_bytes()
            (bad_bp_w / "boot.plan").write_bytes(orig_bp.replace(m3b_rec[4].encode(), b"f" * 64, 1))
            (bad_bp_w / "boot.plan").chmod(0o600)
            (bad_bp_w / "files.sha256").unlink()
            bad_mf = "".join(
                f"{sha(p.read_bytes())}  {p.name}\n" for p in sorted(bad_bp_w.iterdir())
            )
            (bad_bp_w / "files.sha256").write_text(bad_mf)
            (bad_bp_w / "files.sha256").chmod(0o600)
            bad_bp_id = sha(bad_mf.encode())
            bad_bp_w.rename(data / "snapshots" / bad_bp_id)
            m3b_mut = list(m3b_rec)
            m3b_mut[5] = bad_bp_id
            (data / "record").write_text("|".join(m3b_mut) + "\n")
            (data / "reseal").write_text(bad_bp_id + "\n")
            (data / "reseal").chmod(0o600)
            for child in list(ram.iterdir()):
                if child.name not in ("lock", ".recover-r1", "sessions", "usb-runtime"):
                    if child.is_dir() and not child.is_symlink():
                        shutil.rmtree(child)
                    else:
                        child.unlink()
            br_m3b = subprocess.run(
                [str(inst_ram), "--boot-recover", str(pkg_now), str(rec_exec)],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertNotEqual(br_m3b.returncode, 0)
            self.assertTrue((ram / "boot-id").is_symlink())
            self.assertTrue((data / "reseal").exists())
            (data / "record").write_text(m3b_rec_raw)
            shutil.rmtree(data / "snapshots" / bad_bp_id)
            (data / "reseal").unlink()

            # (H2) Verify oc_handle_completion shell invocation passes non-empty cur_boot via B=$2.
            h2_boot = "12345678-1234-1234-1234-123456789abc"
            h2_cmd = (
                'P=$1; B=$2; . "$P/service.sh"; current_boot_id() { printf "%s\\n" "$B"; }; '
                "current_boot_id"
            )
            h2_out = subprocess.check_output(
                ["sh", "-c", h2_cmd, "observe", str(usb_sess), h2_boot], text=True, timeout=5
            )
            self.assertEqual(h2_out, h2_boot + "\n")

            # (L6) Reinstall from phase=removed succeeds cleanly.
            rec_un = (data / "record").read_text().strip().split("|")
            # Restore stock autostart/removed state by uninstalling cleanly first, then simulate phase=removed.
            (ram / "runtime").symlink_to(set_sess)
            (ram / "selected").write_bytes(saved_sel)
            # Re-enable live Settings runtime pointing to current pkg for uninstall fence check.
            shutil.copyfile(pkg_now / "files.sha256", set_sess / "files.sha256")
            shutil.copyfile(pkg_now / "api", set_sess / "api")
            (set_sess / "api").chmod(0o700)
            (ram / "selected").write_text(rec_un[5] + "\n")
            # Run uninstall via api -> completes and removes data.
            p_un, r_un = self._call_api(api_bin, usb_sess, rec_un[5], "uninstall", env=env)
            self.assertEqual(p_un.returncode, 0, (r_un, p_un.stderr))
            self.assertFalse(data.exists())

            # (H1) Interrupted uninstall_cleanup: phase=purge (no snapshots/packages) AND empty D
            # both recover cleanly via USB even when Settings R/runtime is still live!
            for mode in ("purge", "empty"):
                with self.subTest(h1_mode=mode):
                    data.mkdir(mode=0o700, exist_ok=True)
                    if mode == "purge":
                        nonce = "9" * 32
                        (data / "record").write_text(
                            f"OC1|purge|{nonce}|{pkg1}|{base_id}|{base_id}|-|-|-|0|-|-|removed\n"
                        )
                        (data / "record").chmod(0o600)
                        rev_arg = nonce
                    else:
                        rev_arg = "-"
                    p_rec, r_rec = self._call_api(api_bin, usb_sess, rev_arg, "recover", env=env)
                    self.assertEqual(p_rec.returncode, 0, (mode, r_rec, p_rec.stderr))
                    self.assertTrue(r_rec["ok"], r_rec)
                    self.assertFalse(data.exists())

            # (L6) Fresh install followed by simulated phase=removed -> reinstall succeeds!
            (ram / "runtime").unlink()
            (ram / "selected").unlink()
            p_i1, r_i1 = self._call_api(api_bin, usb_sess, "-", "install", env=env)
            self.assertEqual(p_i1.returncode, 0, (r_i1, p_i1.stderr))
            rec_i1 = (data / "record").read_text().strip().split("|")
            # Reconcile pending uninstall to reach settled phase=removed, then reinstall from removed!
            rec_rem = list(rec_i1)
            rec_rem[1] = "uninstall"
            rec_rem[6] = rec_i1[5]
            rec_rem[7] = rec_i1[4]
            (data / "record").write_text("|".join(rec_rem) + "\n")
            # Directly invoke uninstall_reconcile by restoring stock targets via api recover (wait: recover purges removed),
            # so test settled phase=removed directly by restoring stock autostart/nvram/selector to match base!
            shutil.copyfile(data / "originals/autostart", root / "usr/bin/autostart")
            (root / "usr/bin/autostart").chmod(0o755)
            bs_bin.unlink()
            (root / "sys/class/nvram/nv-config/keys/lvds_speed_restriction").unlink(missing_ok=True)
            rec_rem[1] = "removed"
            rec_rem[5] = rec_i1[4]
            rec_rem[6] = "-"
            rec_rem[7] = "-"
            rec_rem[9] = "0"
            (data / "record").write_text("|".join(rec_rem) + "\n")
            p_re, r_re = self._call_api(api_bin, usb_sess, rec_i1[4], "install", env=env)
            self.assertEqual(p_re.returncode, 0, (r_re, p_re.stderr))
            self.assertTrue(r_re["ok"] and r_re["installed"], r_re)
            self.assertEqual((data / "record").read_text().strip().split("|")[1], "active")

    @unittest.skipUnless(shutil.which("ssh-keygen"), "ssh-keygen required")
    def test_upgrade_preserves_base_uart_ssh_and_imported_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            ram, data, usb_sess, env = self._build_fixture(root)
            env = {**env, "OC_HOST_SSH_KEYGEN": shutil.which("ssh-keygen")}
            api_bin = usb_sess / "api"

            # Populate synthetic VUI plugins matching ui-modules.tsv so base=1 pins validate.
            vui_dir = root / "jci/vui/plugins"
            ui_lines = (usb_sess / "ui-modules.tsv").read_text().splitlines()
            patched_ui = []
            for ln in ui_lines:
                if ln.startswith("vui\t"):
                    parts = ln.split("\t")
                    blob = b"vui-plugin-" + parts[1].encode() + b"\n"
                    (vui_dir / parts[1]).write_bytes(blob)
                    (vui_dir / parts[1]).chmod(0o755)
                    parts[3] = sha(blob)
                    patched_ui.append("\t".join(parts))
                else:
                    patched_ui.append(ln)
            (usb_sess / "ui-modules.tsv").write_text("\n".join(patched_ui) + "\n")
            (usb_sess / "ui-modules.tsv").chmod(0o600)
            (usb_sess / "files.sha256").unlink()
            (usb_sess / "token").unlink()
            mf0 = "".join(f"{sha(p.read_bytes())}  {p.name}\n" for p in sorted(usb_sess.iterdir()))
            (usb_sess / "files.sha256").write_text(mf0)
            (usb_sess / "files.sha256").chmod(0o600)
            (usb_sess / "token").write_text(TOKEN + "\n")
            (usb_sess / "token").chmod(0o600)

            # Add a mounted vfat USB volume carrying a valid ECDSA public key.
            vol = root / "tmp/mnt/sda1"
            vol.mkdir(parents=True, mode=0o700)
            (root / "proc/self/mounts").write_text(
                (root / "proc/self/mounts").read_text() + "/dev/sda1 /tmp/mnt/sda1 vfat rw 0 0\n"
            )
            key_path = root / "test_ecdsa"
            subprocess.run(
                ["ssh-keygen", "-q", "-t", "ecdsa", "-b", "256", "-N", "", "-f", str(key_path)],
                check=True,
            )
            (vol / "open-connect.pub").write_bytes(key_path.with_suffix(".pub").read_bytes())

            # Fresh install, boot once so Settings session is active, then enable base=1,
            # import SSH key, enable uart=1 and ssh=1 via Settings session.
            p0, r0 = self._call_api(api_bin, usb_sess, "-", "install", env=env)
            self.assertEqual(p0.returncode, 0, (r0, p0.stderr))
            rec0 = (data / "record").read_text().strip().split("|")
            bs_bin = root / "usr/bin/open-connect-boot-select"
            self.assertEqual(
                subprocess.run(
                    [str(bs_bin), "select", str(root)], env=env, capture_output=True
                ).returncode,
                0,
            )
            set_sess = ram / "sessions/session-setkey"
            set_sess.mkdir(mode=0o700)
            for nm in ("files.sha256", "api", "console.sh", "VERSION"):
                shutil.copyfile(data / "packages" / rec0[3] / nm, set_sess / nm)
                (set_sess / nm).chmod(0o700 if nm == "api" else 0o600)
            (ram / "runtime").symlink_to(set_sess)

            rev = r0["revision"]
            p_b, r_b = self._call_api(api_bin, set_sess, rev, "set", "base", "0", "1", env=env)
            self.assertEqual(p_b.returncode, 0, (r_b, p_b.stderr))
            rev = r_b["revision"]
            p_k, r_k = self._call_api(api_bin, set_sess, rev, "import", env=env)
            self.assertEqual(p_k.returncode, 0, (r_k, p_k.stderr))
            rev = r_k["revision"]
            imported_key = r_k["key"]
            self.assertEqual(len(imported_key), 64)
            p_u, r_u = self._call_api(api_bin, set_sess, rev, "set", "uart", "0", "1", env=env)
            self.assertEqual(p_u.returncode, 0, (r_u, p_u.stderr))
            rev = r_u["revision"]
            p_s, r_s = self._call_api(api_bin, set_sess, rev, "set", "ssh", "0", "1", env=env)
            self.assertEqual(p_s.returncode, 0, (r_s, p_s.stderr))
            rev = r_s["revision"]
            self.assertEqual((r_s["base"], r_s["uart"], r_s["ssh"]), (1, 1, 1))

            # Upgrade to a fresh package revision and assert base=1, uart=1, ssh=1, and key survive.
            (usb_sess / "VERSION").write_text("0.3.0-dev.99\n")
            (usb_sess / "VERSION").chmod(0o600)
            for meta_nm in ("files.sha256", "token", "admitted", "closed"):
                (usb_sess / meta_nm).unlink(missing_ok=True)
            mf = "".join(
                f"{sha(p.read_bytes())}  {p.name}\n"
                for p in sorted(usb_sess.iterdir())
                if not p.is_symlink() and p.is_file()
            )
            (usb_sess / "files.sha256").write_text(mf)
            (usb_sess / "files.sha256").chmod(0o600)
            (usb_sess / "token").write_text(TOKEN + "\n")
            (usb_sess / "token").chmod(0o600)

            p_up, r_up = self._call_api(api_bin, usb_sess, rev, "install", env=env)
            self.assertEqual(p_up.returncode, 0, (r_up, p_up.stderr))
            self.assertTrue(r_up["ok"] and r_up["installed"], r_up)
            self.assertEqual((r_up["base"], r_up["uart"], r_up["ssh"]), (1, 1, 1))
            self.assertEqual(r_up["key"], imported_key)
            self.assertTrue((data / "keys" / f"{imported_key}.cmu").is_file())
            rec_up = (data / "record").read_text().strip().split("|")
            self.assertEqual(rec_up[1], "active")
            self.assertNotEqual(rec_up[3], rec0[3])

    def test_usb_failure_diagnostic_log_and_safety_guards(self):
        """Issue #220: sanitized USB diagnostic log on install/uninstall/recover failures & strict safety guards."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            ram, data, usb_sess, env = self._build_fixture(root)
            api_bin = usb_sess / "api"

            # Add an extra non-allowlisted line in version.ini to verify strict allowlist filtering.
            # Add an unallowlisted line + realistic ~15 KiB padding (real v74 version.ini is
            # 14,625 B > 8 KiB oc_mscratch) to verify version_ini: is captured without secret leak.
            (root / "jci/version.ini").write_text(
                (root / "jci/version.ini").read_text()
                + "SECRET_OEM_LINE=DO_NOT_LOG\n"
                + ("# padding line to exceed 8 KiB scratch buffer on real v74 CMU\n" * 240)
            )

            # Mount a verified rw vfat USB volume + real Mazda /tmp/mnt/sd_nav (must NOT be logged).
            vol = root / "tmp/mnt/sda1"
            (vol / "open-connect").mkdir(parents=True)
            shutil.copyfile(usb_sess / "run.sh", vol / "open-connect/run.sh")
            shutil.copyfile(usb_sess / "files.sha256", vol / "open-connect/files.sha256")
            base_mounts = (
                root / "proc/self/mounts"
            ).read_text() + "/dev/mmcblk1p1 /tmp/mnt/sd_nav vfat ro,fmask=0022 0 0\n"
            (root / "proc/self/mounts").write_text(
                base_mounts + "/dev/sda1 /tmp/mnt/sda1 vfat rw,fmask=0022 0 0\n"
            )
            log_file = vol / "open-connect-error.log"

            # 1) Cold USB install failure (tampered OEM file -> unsupported_original) writes detailed log
            #    while api holds LOCK_EX (via DIAG| stdout forwarding -> install --log-failure).
            idx = root / "jci/gui/index.html"
            orig_idx = idx.read_bytes()
            tampered_idx = b"tampered index\n"
            idx.write_bytes(tampered_idx)
            p_fail, r_fail = self._call_api(api_bin, usb_sess, "-", "install", env=env)
            self.assertNotEqual(p_fail.returncode, 0)
            self.assertEqual(r_fail["error"], "unsupported_original")
            self.assertTrue(log_file.is_file())
            txt = log_file.read_text()
            self.assertLessEqual(len(txt.encode()), 4096)
            self.assertIn("operation=install\n", txt)
            self.assertIn("error=unsupported_original\n", txt)
            self.assertIn("step=stock_dependencies\n", txt)
            self.assertIn("path=/jci/gui/index.html\n", txt)
            self.assertIn("reason=sha256_mismatch\n", txt)
            self.assertIn(f"expected={sha(orig_idx)}\n", txt)
            self.assertIn(f"actual={sha(tampered_idx)}\n", txt)
            self.assertIn('JCI_SW_VER="MAZ_CMU-150_74.00.324"', txt)
            self.assertNotIn("SECRET_OEM_LINE", txt)
            self.assertNotIn("/tmp/mnt/sd_nav", txt)
            self.assertNotIn(TOKEN, txt)

            # 1b) Transient/lifecycle rejections (`busy` and `session_closed`) must NOT clobber
            #     an existing open-connect-error.log!
            sentinel_log = txt
            with (ram / "lock").open("r+b") as lf:
                fcntl.flock(lf.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                try:
                    p_busy, r_busy = self._call_api(api_bin, usb_sess, "-", "install", env=env)
                    self.assertNotEqual(p_busy.returncode, 0)
                    self.assertEqual(r_busy["error"], "busy")
                    self.assertEqual(log_file.read_text(), sentinel_log)
                finally:
                    fcntl.flock(lf.fileno(), fcntl.LOCK_UN)
            (usb_sess / "closed").write_text("1\n")
            (usb_sess / "closed").chmod(0o600)
            p_cl, r_cl = self._call_api(api_bin, usb_sess, "-", "install", env=env)
            self.assertNotEqual(p_cl.returncode, 0)
            self.assertEqual(r_cl["error"], "session_closed")
            self.assertEqual(log_file.read_text(), sentinel_log)
            (usb_sess / "closed").unlink()

            idx.write_bytes(orig_idx)
            log_file.unlink()

            # 2) Pre-install api firmware_guard failure writes log + enforces <=4095 B & printable ASCII.
            orig_ver = (root / "jci/version.ini").read_text()
            (root / "jci/version.ini").write_text(
                'JCI_SW_VER="MAZ_CMU-150_70.00.100\x01\x7f' + ("X" * 5000) + '"\n'
            )
            p_fw, r_fw = self._call_api(api_bin, usb_sess, "-", "install", env=env)
            self.assertNotEqual(p_fw.returncode, 0)
            self.assertEqual(r_fw["error"], "unsupported_firmware")
            raw_fw = log_file.read_bytes()
            self.assertLessEqual(len(raw_fw), 4095)
            self.assertTrue(all(b == 10 or (32 <= b < 127) for b in raw_fw))
            txt_fw = raw_fw.decode()
            self.assertIn("operation=install\n", txt_fw)
            self.assertIn("error=unsupported_firmware\n", txt_fw)
            self.assertIn("step=firmware_guard\n", txt_fw)
            self.assertIn("path=/jci/version.ini\n", txt_fw)
            self.assertIn("reason=version_mismatch\n", txt_fw)
            (root / "jci/version.ini").write_text(orig_ver)
            log_file.unlink()

            # 3) Clean install succeeds and writes NO error log; boot once so Settings session is ready.
            p_ok, r_ok = self._call_api(api_bin, usb_sess, "-", "install", env=env)
            self.assertEqual(p_ok.returncode, 0, (r_ok, p_ok.stderr))
            self.assertFalse(log_file.exists())
            rec = (data / "record").read_text().strip().split("|")
            nonce_secret = rec[2]
            bs_bin = root / "usr/bin/open-connect-boot-select"
            self.assertEqual(
                subprocess.run(
                    [str(bs_bin), "select", str(root)], env=env, capture_output=True
                ).returncode,
                0,
            )
            set_sess = ram / "sessions/session-setlog"
            set_sess.mkdir(mode=0o700)
            for nm in ("files.sha256", "api", "console.sh", "VERSION"):
                shutil.copyfile(data / "packages" / rec[3] / nm, set_sess / nm)
                (set_sess / nm).chmod(0o700 if nm == "api" else 0o600)
            (ram / "runtime").symlink_to(set_sess)

            # 4) USB uninstall failure (tampered autostart -> state_changed) writes sanitized log with
            #    record phase/budget/notice and NEVER leaks record nonce or token!
            auto = root / "usr/bin/autostart"
            orig_auto = auto.read_bytes()
            auto.write_bytes(b"#!/bin/sh\n# drifted\n")
            p_un, r_un = self._call_api(api_bin, usb_sess, rec[5], "uninstall", env=env)
            self.assertNotEqual(p_un.returncode, 0)
            self.assertEqual(r_un["error"], "state_changed")
            txt_un = log_file.read_text()
            self.assertIn("operation=uninstall\n", txt_un)
            self.assertIn("error=state_changed\n", txt_un)
            self.assertIn("step=targets_match\n", txt_un)
            self.assertIn("path=/usr/bin/autostart\n", txt_un)
            self.assertIn("reason=sha256_mismatch\n", txt_un)
            self.assertIn("  phase=active\n", txt_un)
            self.assertIn("  budget=2\n", txt_un)
            self.assertIn("  notice=installed\n", txt_un)
            self.assertNotIn(nonce_secret, txt_un)
            self.assertNotIn(TOKEN, txt_un)
            self.assertNotIn("/tmp/mnt/sd_nav", txt_un)
            log_file.unlink()

            # 5) RO vfat remount lifecycle + safety guards (remount fail, non-vfat, mismatched USB,
            #    2 matching sticks, symlinked log, non-USB session).
            # 5a. RO vfat mount (default on real Mazda CMU v74!) temporarily remounts rw, writes
            #     open-connect-error.log (recording original ro mount), and restores ro!
            (root / "proc/self/mounts").write_text(
                base_mounts + "/dev/sda1 /tmp/mnt/sda1 vfat ro,fmask=0022 0 0\n"
            )
            p_ro, r_ro = self._call_api(api_bin, usb_sess, rec[5], "uninstall", env=env)
            self.assertNotEqual(p_ro.returncode, 0)
            self.assertEqual(r_ro["error"], "state_changed")
            self.assertTrue(log_file.is_file())
            txt_ro = log_file.read_text()
            self.assertIn("/dev/sda1 /tmp/mnt/sda1 vfat ro,fmask=0022 0 0\n", txt_ro)
            self.assertIn(
                "/dev/sda1 /tmp/mnt/sda1 vfat ro,fmask=0022 0 0\n",
                (root / "proc/self/mounts").read_text(),
            )
            log_file.unlink()

            # 5a2. RO vfat mount where remount,rw fails (e.g. write-protected USB): refuses cleanly.
            env_ro_fail = dict(env, OC_HOST_USB_REMOUNT_FAIL="1")
            p_rof, r_rof = self._call_api(api_bin, usb_sess, rec[5], "uninstall", env=env_ro_fail)
            self.assertNotEqual(p_rof.returncode, 0)
            self.assertEqual(r_rof["error"], "state_changed")
            self.assertFalse(log_file.exists())
            self.assertIn(
                "/dev/sda1 /tmp/mnt/sda1 vfat ro,fmask=0022 0 0\n",
                (root / "proc/self/mounts").read_text(),
            )

            # 5b. Non-vfat mount
            (root / "proc/self/mounts").write_text(
                base_mounts + "/dev/sda1 /tmp/mnt/sda1 ext4 rw 0 0\n"
            )
            p_ext, r_ext = self._call_api(api_bin, usb_sess, rec[5], "uninstall", env=env)
            self.assertEqual(r_ext["error"], "state_changed")
            self.assertFalse(log_file.exists())

            # 5c. Mismatched USB manifest
            (root / "proc/self/mounts").write_text(
                base_mounts + "/dev/sda1 /tmp/mnt/sda1 vfat rw 0 0\n"
            )
            (vol / "open-connect/files.sha256").write_text("other stick\n")
            p_mis, r_mis = self._call_api(api_bin, usb_sess, rec[5], "uninstall", env=env)
            self.assertEqual(r_mis["error"], "state_changed")
            self.assertFalse(log_file.exists())
            shutil.copyfile(usb_sess / "files.sha256", vol / "open-connect/files.sha256")

            # 5d. Ambiguous two matching USB volumes
            vol2 = root / "tmp/mnt/sdb1"
            (vol2 / "open-connect").mkdir(parents=True)
            shutil.copyfile(usb_sess / "run.sh", vol2 / "open-connect/run.sh")
            shutil.copyfile(usb_sess / "files.sha256", vol2 / "open-connect/files.sha256")
            (root / "proc/self/mounts").write_text(
                base_mounts
                + "/dev/sda1 /tmp/mnt/sda1 vfat rw 0 0\n"
                + "/dev/sdb1 /tmp/mnt/sdb1 vfat rw 0 0\n"
            )
            p_amb, r_amb = self._call_api(api_bin, usb_sess, rec[5], "uninstall", env=env)
            self.assertEqual(r_amb["error"], "state_changed")
            self.assertFalse(log_file.exists())
            self.assertFalse((vol2 / "open-connect-error.log").exists())
            shutil.rmtree(vol2)
            (root / "proc/self/mounts").write_text(
                base_mounts + "/dev/sda1 /tmp/mnt/sda1 vfat rw 0 0\n"
            )

            # 5e. Symlinked open-connect-error.log refused via O_NOFOLLOW; target untouched!
            victim = root / "victim.txt"
            victim.write_text("untouched\n")
            log_file.symlink_to(victim)
            p_sym, r_sym = self._call_api(api_bin, usb_sess, rec[5], "uninstall", env=env)
            self.assertEqual(r_sym["error"], "state_changed")
            self.assertEqual(victim.read_text(), "untouched\n")
            log_file.unlink()

            # 5f. Non-USB Settings session failure must NEVER write a USB error log!
            p_set, r_set = self._call_api(api_bin, set_sess, rec[5], "uninstall", env=env)
            self.assertNotEqual(p_set.returncode, 0)
            self.assertEqual(r_set["error"], "state_changed")
            self.assertFalse(log_file.exists())

            # 6) USB recover failure (pending install with drifted autostart) writes operation=recover log.
            rec_pend = list(rec)
            rec_pend[1] = "install"
            rec_pend[6] = rec[4]
            rec_pend[7] = rec[5]
            (data / "record").write_text("|".join(rec_pend) + "\n")
            p_rec, r_rec = self._call_api(api_bin, usb_sess, rec[2], "recover", env=env)
            self.assertNotEqual(p_rec.returncode, 0)
            self.assertEqual(r_rec["error"], "startup_changed")
            self.assertTrue(log_file.is_file())
            txt_rec = log_file.read_text()
            self.assertIn("operation=recover\n", txt_rec)
            self.assertIn("error=startup_changed\n", txt_rec)
            self.assertIn("  phase=install\n", txt_rec)
            self.assertNotIn(nonce_secret, txt_rec)
            self.assertNotIn(TOKEN, txt_rec)
            auto.write_bytes(orig_auto)

    def test_reinstall_and_upgrade_reuse_immutable_inodes_safely(self):
        """Issue #167: Identical reinstalls and non-compose upgrades hardlink verified immutable
        package & composed files while preserving fresh INSTANCE/pkg_id, originals immutability,
        live /jci/vui pin checks, compose-input invalidation, and clean cross-gen GC."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            ram, data, usb_sess, env = self._build_fixture(root)
            api_bin = usb_sess / "api"

            # 1) Cold install -> generation 1, then boot into snap1 so pkg1 is live-pinned!
            p1, r1 = self._call_api(api_bin, usb_sess, "-", "install", env=env)
            self.assertEqual(p1.returncode, 0, (r1, p1.stderr))
            rec1 = (data / "record").read_text().strip().split("|")
            pkg1, snap1 = rec1[3], rec1[5]
            bs_bin = root / "usr/bin/open-connect-boot-select"
            self.assertEqual(
                subprocess.run(
                    [str(bs_bin), "select", str(root)], env=env, capture_output=True
                ).returncode,
                0,
            )
            orig_inos = {
                p.name: (p.stat().st_ino, p.stat().st_nlink) for p in (data / "originals").iterdir()
            }
            pkg1_inos = {p.name: p.stat().st_ino for p in (data / "packages" / pkg1).iterdir()}
            comp1_inos = {p.name: p.stat().st_ino for p in (data / "composed" / pkg1).iterdir()}
            inst1 = (data / "packages" / pkg1 / "INSTANCE").read_text()

            # 2) Identical reinstall from active -> brand-new pkg2/INSTANCE/files.sha256,
            #    while ALL non-INSTANCE package files and ALL 12 composed outputs share inodes!
            p2, r2 = self._call_api(api_bin, usb_sess, snap1, "install", env=env)
            self.assertEqual(p2.returncode, 0, (r2, p2.stderr))
            rec2 = (data / "record").read_text().strip().split("|")
            pkg2, snap2 = rec2[3], rec2[5]
            self.assertNotEqual(pkg2, pkg1)
            self.assertNotEqual(snap2, snap1)
            self.assertNotEqual((data / "packages" / pkg2 / "INSTANCE").read_text(), inst1)
            self.assertNotEqual(
                (data / "packages" / pkg2 / "INSTANCE").stat().st_ino, pkg1_inos["INSTANCE"]
            )
            self.assertNotEqual(
                (data / "packages" / pkg2 / "files.sha256").stat().st_ino, pkg1_inos["files.sha256"]
            )
            for nm, ino1 in pkg1_inos.items():
                if nm in ("INSTANCE", "files.sha256"):
                    continue
                st2 = (data / "packages" / pkg2 / nm).stat()
                self.assertEqual(st2.st_ino, ino1, f"expected package hardlink reuse for {nm}")
                self.assertEqual(st2.st_nlink, 2, nm)
            self.assertNotEqual(
                (data / "composed" / pkg2 / "files.sha256").stat().st_ino,
                comp1_inos["files.sha256"],
            )
            for nm, ino1 in comp1_inos.items():
                if nm == "files.sha256":
                    continue
                st2 = (data / "composed" / pkg2 / nm).stat()
                self.assertEqual(st2.st_ino, ino1, f"expected composed hardlink reuse for {nm}")
                self.assertEqual(st2.st_nlink, 2, nm)
            # Originals must remain untouched with nlink==1.
            for nm, (oino, onlink) in orig_inos.items():
                ost = (data / "originals" / nm).stat()
                self.assertEqual((ost.st_ino, ost.st_nlink), (oino, onlink))
                self.assertEqual(ost.st_nlink, 1)

            # 3) Simulate reboot into snap2 (clean boot-scoped RAM markers + new boot_id) and run
            #    Settings set -> GC prunes pkg1/composed1; pkg2 & composed2 survive with st_nlink==1!
            for child in list(ram.iterdir()):
                if child.name in ("sessions", "usb-runtime", "lock"):
                    continue
                if child.is_dir() and not child.is_symlink():
                    shutil.rmtree(child)
                else:
                    child.unlink()
            (root / "proc/sys/kernel/random/boot_id").write_text(
                "22222222-2222-2222-2222-222222222222\n"
            )
            self.assertEqual(
                subprocess.run(
                    [str(bs_bin), "select", str(root)], env=env, capture_output=True
                ).returncode,
                0,
            )
            set_sess = ram / "sessions/session-set167"
            set_sess.mkdir(mode=0o700)
            for nm in ("files.sha256", "api", "VERSION"):
                shutil.copyfile(data / "packages" / pkg2 / nm, set_sess / nm)
                (set_sess / nm).chmod(0o700 if nm == "api" else 0o600)
            (ram / "runtime").symlink_to(set_sess)
            pt, rt = self._call_api(api_bin, set_sess, snap2, "set", "warning", "1", "0", env=env)
            self.assertEqual(pt.returncode, 0, (rt, pt.stderr))
            self.assertEqual([p.name for p in (data / "packages").iterdir()], [pkg2])
            self.assertEqual([p.name for p in (data / "composed").iterdir()], [pkg2])
            self.assertEqual((data / "composed" / pkg2 / "uia.so").stat().st_nlink, 1)
            self.assertEqual((data / "packages" / pkg2 / "api").stat().st_nlink, 1)
            snap_after_gc = rt["revision"]

            # 3b) C1 regression (Probe 1): After GC drops st_nlink 2->1 (mutating st_ctime on
            #     shared inodes), Settings set #2, boot-select audit, AND next-boot select/select-gated
            #     MUST all still succeed (zero state_changed, zero OC_REFUSE)!
            pt2, rt2 = self._call_api(
                api_bin, set_sess, snap_after_gc, "set", "warning", "0", "1", env=env
            )
            self.assertEqual(pt2.returncode, 0, (rt2, pt2.stderr))
            snap_after_gc = rt2["revision"]
            self.assertEqual(
                subprocess.run(
                    [str(bs_bin), "audit", str(root), snap_after_gc], env=env, capture_output=True
                ).returncode,
                0,
            )
            for child in list(ram.iterdir()):
                if child.name in ("sessions", "usb-runtime", "lock"):
                    continue
                if child.is_dir() and not child.is_symlink():
                    shutil.rmtree(child)
                else:
                    child.unlink()
            (root / "proc/sys/kernel/random/boot_id").write_text(
                "33333333-3333-3333-3333-333333333333\n"
            )
            p_sg = subprocess.run(
                [str(bs_bin), "select-gated", str(root)],
                env=env,
                capture_output=True,
            )
            self.assertEqual(p_sg.returncode, 0, p_sg.stderr)
            self.assertEqual(p_sg.stdout, b"G")
            self.assertFalse((data / "reseal").exists())
            (ram / "runtime").symlink_to(set_sess)

            # 4) Upgrade changing ONLY VERSION: VERSION gets a fresh inode, unchanged payload files
            #    AND all 12 composed outputs are reused via hardlinks!
            usb_ver = ram / "sessions/session-usb167v"
            shutil.copytree(
                usb_sess, usb_ver, symlinks=False, ignore=shutil.ignore_patterns("admitted")
            )
            usb_ver.chmod(0o700)
            (usb_ver / "VERSION").write_text("0.4.0-reuselink\n")
            (usb_ver / "files.sha256").unlink()
            (usb_ver / "token").unlink()
            (usb_ver / "files.sha256").write_text(
                "".join(f"{sha(p.read_bytes())}  {p.name}\n" for p in sorted(usb_ver.iterdir()))
            )
            (usb_ver / "files.sha256").chmod(0o600)
            (usb_ver / "token").write_text(TOKEN + "\n")
            (usb_ver / "token").chmod(0o600)
            (ram / "usb-runtime").unlink()
            (ram / "usb-runtime").symlink_to(usb_ver)
            p3, r3 = self._call_api(usb_ver / "api", usb_ver, snap_after_gc, "install", env=env)
            self.assertEqual(p3.returncode, 0, (r3, p3.stderr))
            rec3 = (data / "record").read_text().strip().split("|")
            pkg3, snap3 = rec3[3], rec3[5]
            self.assertNotEqual(
                (data / "packages" / pkg3 / "VERSION").stat().st_ino,
                (data / "packages" / pkg2 / "VERSION").stat().st_ino,
            )
            self.assertEqual(
                (data / "packages" / pkg3 / "api").stat().st_ino,
                (data / "packages" / pkg2 / "api").stat().st_ino,
            )
            self.assertEqual(
                (data / "composed" / pkg3 / "uia.so").stat().st_ino,
                (data / "composed" / pkg2 / "uia.so").stat().st_ino,
            )
            for wcfg_nm, wcfg_mode in (
                ("ap_profiles.xml", 0o600),
                ("start_wifi.sh", 0o700),
                ("BdsConfiguration.xml", 0o600),
                ("jci-fw.sh", 0o700),
            ):
                self.assertEqual(
                    (data / "composed" / pkg3 / wcfg_nm).stat().st_ino,
                    (data / "composed" / pkg2 / wcfg_nm).stat().st_ino,
                )
                self.assertEqual(
                    (data / "composed" / pkg3 / wcfg_nm).stat().st_mode & 0o777,
                    wcfg_mode,
                )

            pkg3_auto_ino = (data / "composed" / pkg3 / "autostart").stat().st_ino
            pkg3_api_ino = (data / "packages" / pkg3 / "api").stat().st_ino

            # 5) Upgrade changing a compose input (startup-hook.sh) MUST re-compose fresh inodes
            #    and emit the updated autostart bytes!
            usb_hook = ram / "sessions/session-usb167h"
            shutil.copytree(
                usb_ver, usb_hook, symlinks=False, ignore=shutil.ignore_patterns("admitted")
            )
            usb_hook.chmod(0o700)
            (usb_hook / "startup-hook.sh").write_text(
                (usb_hook / "startup-hook.sh").read_text() + "\n# marker-167-recompose\n"
            )
            (usb_hook / "files.sha256").unlink()
            (usb_hook / "token").unlink()
            (usb_hook / "files.sha256").write_text(
                "".join(f"{sha(p.read_bytes())}  {p.name}\n" for p in sorted(usb_hook.iterdir()))
            )
            (usb_hook / "files.sha256").chmod(0o600)
            (usb_hook / "token").write_text(TOKEN + "\n")
            (usb_hook / "token").chmod(0o600)
            (ram / "usb-runtime").unlink()
            (ram / "usb-runtime").symlink_to(usb_hook)
            p4, r4 = self._call_api(usb_hook / "api", usb_hook, snap3, "install", env=env)
            self.assertEqual(p4.returncode, 0, (r4, p4.stderr))
            rec4 = (data / "record").read_text().strip().split("|")
            pkg4, snap4 = rec4[3], rec4[5]
            self.assertNotEqual(
                (data / "composed" / pkg4 / "autostart").stat().st_ino,
                pkg3_auto_ino,
            )
            self.assertIn(
                "# marker-167-recompose", (data / "composed" / pkg4 / "autostart").read_text()
            )
            # Unchanged package files like api are STILL hardlinked (even after GC prunes pkg3)!
            self.assertEqual(
                (data / "packages" / pkg4 / "api").stat().st_ino,
                pkg3_api_ino,
            )

            # 6) C1 regression (Probe 3): Tampered live /jci/vui/svcjcivui.so MUST refuse BEFORE
            #    mutating packages/ or hardlinking active pkg4, keeping active audit & Settings OK!
            vui_so = root / "jci/vui/svcjcivui.so"
            orig_vui = vui_so.read_bytes()
            pkgs_before_fail = sorted(p.name for p in (data / "packages").iterdir())
            pkg4_api_ctime = (data / "packages" / pkg4 / "api").stat().st_ctime_ns
            vui_so.write_bytes(b"tampered vui\n")
            p5, r5 = self._call_api(usb_hook / "api", usb_hook, snap4, "install", env=env)
            self.assertNotEqual(p5.returncode, 0)
            self.assertEqual(r5["error"], "vui_inputs_changed")
            vui_so.write_bytes(orig_vui)

            # 6b) Tampered live CarPlay inputs MUST refuse with carplay_inputs_changed BEFORE mutating packages/!
            for rel in (
                "jci/carplay/blmjcicarplay.so",
                "usr/bin/carplayd",
                "jci/carplay/carplay_config_create.xml",
            ):
                p_cp = root / rel
                orig_cp = p_cp.read_bytes()
                p_cp.write_bytes(b"tampered carplay input\n")
                p5b, r5b = self._call_api(usb_hook / "api", usb_hook, snap4, "install", env=env)
                self.assertNotEqual(p5b.returncode, 0)
                self.assertEqual(r5b["error"], "carplay_inputs_changed")
                p_cp.write_bytes(orig_cp)
            # 6c) Tampered live WL128x firmware MUST refuse with wl128x_inputs_changed BEFORE mutating packages/!
            p_wl = root / "lib/firmware/ti-connectivity/wl128x-fw-4-sr.bin"
            orig_wl = p_wl.read_bytes()
            p_wl.write_bytes(b"tampered wl128x firmware\n")
            p5c, r5c = self._call_api(usb_hook / "api", usb_hook, snap4, "install", env=env)
            self.assertNotEqual(p5c.returncode, 0)
            self.assertEqual(r5c["error"], "wl128x_inputs_changed")
            p_wl.write_bytes(orig_wl)
            # 6d) Tampered wireless configs MUST refuse with wireless_inputs_changed BEFORE mutating packages/!
            for rel in (
                "jci/nms/ap_profiles.xml",
                "jci/scripts/start_wifi.sh",
                "jci/bds/BdsConfiguration.xml",
                "jci/scripts/jci-fw.sh",
            ):
                p_wcfg = root / rel
                orig_wcfg = p_wcfg.read_bytes()
                p_wcfg.write_bytes(b"tampered wireless config\n")
                p5d, r5d = self._call_api(usb_hook / "api", usb_hook, snap4, "install", env=env)
                self.assertNotEqual(p5d.returncode, 0)
                self.assertEqual(r5d["error"], "wireless_inputs_changed")
                p_wcfg.write_bytes(orig_wcfg)
            # Verify composed modes for all 4 static wireless configs (0600 XML, 0700 .sh)
            self.assertEqual(
                (data / "composed" / pkg4 / "ap_profiles.xml").stat().st_mode & 0o777, 0o600
            )
            self.assertEqual(
                (data / "composed" / pkg4 / "start_wifi.sh").stat().st_mode & 0o777, 0o700
            )
            self.assertEqual(
                (data / "composed" / pkg4 / "BdsConfiguration.xml").stat().st_mode & 0o777, 0o600
            )
            self.assertEqual((data / "composed" / pkg4 / "jci-fw.sh").stat().st_mode & 0o777, 0o700)
            self.assertEqual(
                sorted(p.name for p in (data / "packages").iterdir()), pkgs_before_fail
            )
            self.assertEqual((data / "packages" / pkg4 / "api").stat().st_ctime_ns, pkg4_api_ctime)
            self.assertEqual(
                subprocess.run(
                    [str(bs_bin), "audit", str(root), snap4], env=env, capture_output=True
                ).returncode,
                0,
            )

            # 7) H1 regression (Probe 4): Changing the composer binary ('install') digest MUST
            #    invalidate composed reuse and re-compose fresh inodes! Also prove active-AA
            #    Settings status, GC, and USB upgrade all succeed with realistic bind-mount rows
            #    in /proc/self/mounts when /tmp/open-connect-orig/wl128x-fw-4-sr.bin preserves
            #    the stock rootfs inode, and fail closed when cross-device (OC_TOUCH_WRONG_FS=1).
            pkg4_uia_ino = (data / "composed" / pkg4 / "uia.so").stat().st_ino
            usb_comp = ram / "sessions/session-usb167c"
            shutil.copytree(
                usb_hook, usb_comp, symlinks=False, ignore=shutil.ignore_patterns("admitted")
            )
            usb_comp.chmod(0o700)
            # Append a harmless trailing byte to a copy of host install binary? Instead use a
            # thin wrapper script? No: copy install and append 1 trailing NUL byte (valid ELF/Mach-O
            # padding outside loadable segments, changes SHA-256 while remaining executable!).
            (usb_comp / "install").write_bytes((usb_comp / "install").read_bytes() + b"\x00")
            (usb_comp / "install").chmod(0o700)
            (usb_comp / "files.sha256").unlink()
            (usb_comp / "token").unlink()
            (usb_comp / "files.sha256").write_text(
                "".join(f"{sha(p.read_bytes())}  {p.name}\n" for p in sorted(usb_comp.iterdir()))
            )
            (usb_comp / "files.sha256").chmod(0o600)
            (usb_comp / "token").write_text(TOKEN + "\n")
            (usb_comp / "token").chmod(0o600)
            (ram / "usb-runtime").unlink()
            (ram / "usb-runtime").symlink_to(usb_comp)
            orig_dir = root / "tmp/open-connect-orig"
            orig_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            orig_dir.chmod(0o700)
            orig_alias = orig_dir / "wl128x-fw-4-sr.bin"
            orig_alias.write_bytes(orig_wl)
            p_wl.write_bytes(b"shadowed by active aa bind-mount\n")
            wcfg_shadow = [
                (root / "jci/nms/ap_profiles.xml", "ap_profiles.xml"),
                (root / "jci/scripts/start_wifi.sh", "start_wifi.sh"),
                (root / "jci/bds/BdsConfiguration.xml", "BdsConfiguration.xml"),
                (root / "jci/scripts/jci-fw.sh", "jci-fw.sh"),
            ]
            saved_wcfg = []
            for wp, wname in wcfg_shadow:
                orig_b = wp.read_bytes()
                comp_b = (data / "composed" / pkg4 / wname).read_bytes()
                saved_wcfg.append((wp, wname, orig_b, comp_b))
                (orig_dir / wname).write_bytes(orig_b)
                wp.write_bytes(comp_b)
            mounts_p = root / "proc/self/mounts"
            orig_mounts = mounts_p.read_text()
            mounts_p.write_text(
                orig_mounts
                + "/dev/ffx01p1 /tmp/open-connect-orig/wl128x-fw-4-sr.bin relfs ro,noatime 0 0\n"
                + "/dev/mmcblk0p2 /lib/firmware/ti-connectivity/wl128x-fw-4-sr.bin relfs rw,noatime 0 0\n"
                + "/dev/ffx01p1 /tmp/open-connect-orig/ap_profiles.xml relfs ro,noatime 0 0\n"
                + "/dev/mmcblk0p2 /jci/nms/ap_profiles.xml relfs rw,noatime 0 0\n"
                + "/dev/ffx01p1 /tmp/open-connect-orig/start_wifi.sh relfs ro,noatime 0 0\n"
                + "/dev/mmcblk0p2 /jci/scripts/start_wifi.sh relfs rw,noatime 0 0\n"
                + "/dev/ffx01p1 /tmp/open-connect-orig/BdsConfiguration.xml relfs ro,noatime 0 0\n"
                + "/dev/mmcblk0p2 /jci/bds/BdsConfiguration.xml relfs rw,noatime 0 0\n"
                + "/dev/ffx01p1 /tmp/open-connect-orig/jci-fw.sh relfs ro,noatime 0 0\n"
                + "/dev/mmcblk0p2 /jci/scripts/jci-fw.sh relfs rw,noatime 0 0\n"
            )
            # Cross-device alias (simulating tmpfs copy instead of rootfs bind-mount) MUST fail closed!
            env_wrong_fs = {**env, "OC_TOUCH_WRONG_FS": "1"}
            p6_xdev, r6_xdev = self._call_api(
                usb_comp / "api", usb_comp, snap4, "install", env=env_wrong_fs
            )
            self.assertNotEqual(p6_xdev.returncode, 0)
            self.assertEqual(r6_xdev["error"], "wl128x_inputs_changed")
            # Wireless-only cross-device open-connect-orig/<leaf> with realistic composed out_pin at
            # the live path AND tmpfs mount rows MUST still fail closed with wireless_inputs_changed
            # (isolating !orig_present: Branch 2 failure never falls through to legacy Branch 3!).
            p_wl.write_bytes(orig_wl)
            mounts_p.write_text(
                orig_mounts
                + "tmpfs /jci/nms/ap_profiles.xml tmpfs rw,relatime 0 0\n"
                + "tmpfs /jci/scripts/start_wifi.sh tmpfs rw,relatime 0 0\n"
            )
            p6_wxdev, r6_wxdev = self._call_api(
                usb_comp / "api", usb_comp, snap4, "install", env=env_wrong_fs
            )
            self.assertNotEqual(p6_wxdev.returncode, 0)
            self.assertEqual(r6_wxdev["error"], "wireless_inputs_changed")
            # Even with open-connect-orig/<leaf> absent, relfs mount (not tmpfs) MUST refuse Branch 3!
            (orig_dir / "ap_profiles.xml").unlink()
            mounts_p.write_text(
                orig_mounts + "/dev/mmcblk0p2 /jci/nms/ap_profiles.xml relfs rw,noatime 0 0\n"
            )
            p6_wrel, r6_wrel = self._call_api(
                usb_comp / "api", usb_comp, snap4, "install", env=env_wrong_fs
            )
            self.assertNotEqual(p6_wrel.returncode, 0)
            self.assertEqual(r6_wrel["error"], "wireless_inputs_changed")
            # Same-rootfs out_pin (om.device == rm.device) with absent orig alias & tmpfs mount row
            # MUST still refuse with wireless_inputs_changed!
            mounts_p.write_text(
                orig_mounts
                + "tmpfs /jci/nms/ap_profiles.xml tmpfs rw,relatime 0 0\n"
                + "tmpfs /jci/scripts/start_wifi.sh tmpfs rw,relatime 0 0\n"
            )
            p6_wsame, r6_wsame = self._call_api(
                usb_comp / "api", usb_comp, snap4, "install", env=env
            )
            self.assertNotEqual(p6_wsame.returncode, 0)
            self.assertEqual(r6_wsame["error"], "wireless_inputs_changed")
            # Restore full active-AA shadowed state (wl128x + all 4 wireless configs via open-connect-orig)
            (orig_dir / "ap_profiles.xml").write_bytes(saved_wcfg[0][2])
            p_wl.write_bytes(b"shadowed by active aa bind-mount\n")
            mounts_p.write_text(
                orig_mounts
                + "/dev/ffx01p1 /tmp/open-connect-orig/wl128x-fw-4-sr.bin relfs ro,noatime 0 0\n"
                + "/dev/mmcblk0p2 /lib/firmware/ti-connectivity/wl128x-fw-4-sr.bin relfs rw,noatime 0 0\n"
                + "/dev/ffx01p1 /tmp/open-connect-orig/ap_profiles.xml relfs ro,noatime 0 0\n"
                + "/dev/mmcblk0p2 /jci/nms/ap_profiles.xml relfs rw,noatime 0 0\n"
                + "/dev/ffx01p1 /tmp/open-connect-orig/start_wifi.sh relfs ro,noatime 0 0\n"
                + "/dev/mmcblk0p2 /jci/scripts/start_wifi.sh relfs rw,noatime 0 0\n"
                + "/dev/ffx01p1 /tmp/open-connect-orig/BdsConfiguration.xml relfs ro,noatime 0 0\n"
                + "/dev/mmcblk0p2 /jci/bds/BdsConfiguration.xml relfs rw,noatime 0 0\n"
                + "/dev/ffx01p1 /tmp/open-connect-orig/jci-fw.sh relfs ro,noatime 0 0\n"
                + "/dev/mmcblk0p2 /jci/scripts/jci-fw.sh relfs rw,noatime 0 0\n"
            )
            # Active Settings status + GC + active-AA upgrade MUST all succeed with the real bind-mount rows!
            p_st, r_st = self._call_api(usb_comp / "api", usb_comp, snap4, "status", env=env)
            self.assertEqual(p_st.returncode, 0, (r_st, p_st.stderr))
            p6, r6 = self._call_api(usb_comp / "api", usb_comp, snap4, "install", env=env)
            with (ram / "lock").open("r+b") as lf:
                import fcntl

                fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
                gc_aa = subprocess.run(
                    [str(bs_bin), "gc", str(root), str(lf.fileno())],
                    env=env,
                    pass_fds=(lf.fileno(),),
                    capture_output=True,
                    text=True,
                )
            mounts_p.write_text(orig_mounts)
            orig_alias.unlink()
            for wp, wname, orig_b, _ in saved_wcfg:
                (orig_dir / wname).unlink()
                wp.write_bytes(orig_b)
            orig_dir.rmdir()
            p_wl.write_bytes(orig_wl)
            self.assertEqual(gc_aa.returncode, 0, gc_aa.stderr)
            self.assertEqual(p6.returncode, 0, (r6, p6.stderr))
            rec6 = (data / "record").read_text().strip().split("|")
            pkg6, snap6 = rec6[3], rec6[5]
            self.assertNotEqual(
                (data / "composed" / pkg6 / "uia.so").stat().st_ino,
                pkg4_uia_ino,
            )

            # 8) H2 regression (Probe 5): Active snapshot with empty dependencies + tampered
            #    self-signed composed/<pkg6>/uia.so MUST NOT propagate tampered uia.so;
            #    oc_open_composed_verified rejects unanchored manifest and recomposes cleanly!
            #    (Also test C1 Probe 2/8a: same-boot immediate reinstall passes audit & select-gated!)
            comp6 = data / "composed" / pkg6
            good_uia = (comp6 / "uia.so").read_bytes()
            (comp6 / "uia.so").write_bytes(b"EVIL_TAMPERED_UIA_BINARY" + b"\x00" * 100)
            (comp6 / "uia.so").chmod(0o600)
            (comp6 / "files.sha256").write_text(
                "".join(
                    f"{sha((comp6 / nm).read_bytes())}  {nm}\n"
                    for nm in sorted(p.name for p in comp6.iterdir() if p.name != "files.sha256")
                )
            )
            (comp6 / "files.sha256").chmod(0o600)
            # Rebuild snap6 first with empty dependencies to confirm oc_dependencies_match fails
            # closed (state_changed), then with root-only dependencies (missing composed-<pkg6>/
            # and package-<pkg6>/ anchors) so oc_targets_match and oc_dependencies_match pass
            # while Probe 5 still exercises unanchored composed/<pkg6> refusal.
            snap6_dir = data / "snapshots" / snap6
            orig_deps = (snap6_dir / "dependencies").read_text().splitlines()
            root_only_deps = "".join(ln + "\n" for ln in orig_deps if "  root/" in ln)
            old_plan_lines = (snap6_dir / "boot.plan").read_text().splitlines()

            def rebuild_snap6(cur_dir: Path, dep_text: str) -> tuple[Path, str]:
                (cur_dir / "dependencies").write_text(dep_text)
                (cur_dir / "dependencies").chmod(0o600)
                (cur_dir / "boot.plan").unlink()
                (cur_dir / "files.sha256").unlink()
                unsealed = [old_plan_lines[0]]
                for ln in old_plan_lines[1:]:
                    cols = ln.split("|")
                    if cols[0].startswith(f"composed-{pkg6}/") or cols[0].startswith(
                        f"package-{pkg6}/"
                    ):
                        continue
                    if cols[1] == "@/dependencies":
                        cols[2] = sha(dep_text.encode())
                    unsealed.append("|".join(cols[:3]))
                with (cur_dir / "boot.plan").open("wb") as pl_f:
                    subprocess.run(
                        [
                            str(bs_bin),
                            "seal",
                            str(root),
                            f"tmp/mnt/data_persist/open-connect/snapshots/{cur_dir.name}",
                        ],
                        input=("\n".join(unsealed) + "\n").encode(),
                        stdout=pl_f,
                        stderr=subprocess.PIPE,
                        env=env,
                        check=True,
                    )
                (cur_dir / "boot.plan").chmod(0o600)
                new_mf = "".join(
                    f"{sha(p.read_bytes())}  {p.name}\n" for p in sorted(cur_dir.iterdir())
                )
                (cur_dir / "files.sha256").write_text(new_mf)
                (cur_dir / "files.sha256").chmod(0o600)
                new_id = sha(new_mf.encode())
                new_dir = data / "snapshots" / new_id
                cur_dir.rename(new_dir)
                return new_dir, new_id

            empty_dir, empty_snap6 = rebuild_snap6(snap6_dir, "")
            rec6[5] = empty_snap6
            (data / "record").write_text("|".join(rec6) + "\n")
            p_empty, r_empty = self._call_api(
                usb_comp / "api", usb_comp, empty_snap6, "install", env=env
            )
            self.assertNotEqual(p_empty.returncode, 0)
            self.assertEqual(r_empty.get("error"), "state_changed")

            _, new_snap6 = rebuild_snap6(empty_dir, root_only_deps)
            rec6[5] = new_snap6
            (data / "record").write_text("|".join(rec6) + "\n")
            p7, r7 = self._call_api(usb_comp / "api", usb_comp, new_snap6, "install", env=env)
            self.assertEqual(p7.returncode, 0, (r7, p7.stderr))
            rec7 = (data / "record").read_text().strip().split("|")
            pkg7, snap7 = rec7[3], rec7[5]
            self.assertEqual((data / "composed" / pkg7 / "uia.so").read_bytes(), good_uia)
            self.assertEqual(
                subprocess.run(
                    [str(bs_bin), "audit", str(root), snap7], env=env, capture_output=True
                ).returncode,
                0,
            )

            # 8b) C1 regression (Probe 2): Same-boot immediate identical reinstall where GC prunes
            #     unpinned pkg7 (mutating shared inode st_ctime on pkg8/composed8) MUST still pass
            #     audit AND next-boot select-gated (rc=0, b"G", zero D/reseal)!
            p8, r8 = self._call_api(usb_comp / "api", usb_comp, snap7, "install", env=env)
            self.assertEqual(p8.returncode, 0, (r8, p8.stderr))
            rec8 = (data / "record").read_text().strip().split("|")
            pkg8, snap8 = rec8[3], rec8[5]
            self.assertFalse((data / "packages" / pkg7).exists())
            # api is still shared with live-booted pkg2 (nlink 3->2 after pkg7 pruned), while
            # composed/uia.so (recomposed in Step 7) drops nlink 2->1; both mutate st_ctime!
            self.assertEqual((data / "packages" / pkg8 / "api").stat().st_nlink, 2)
            self.assertEqual((data / "composed" / pkg8 / "uia.so").stat().st_nlink, 1)
            self.assertEqual(
                subprocess.run(
                    [str(bs_bin), "audit", str(root), snap8], env=env, capture_output=True
                ).returncode,
                0,
            )
            for child in list(ram.iterdir()):
                if child.name in ("sessions", "usb-runtime", "lock"):
                    continue
                if child.is_dir() and not child.is_symlink():
                    shutil.rmtree(child)
                else:
                    child.unlink()
            (root / "proc/sys/kernel/random/boot_id").write_text(
                "44444444-4444-4444-4444-444444444444\n"
            )
            p_sg8 = subprocess.run(
                [str(bs_bin), "select-gated", str(root)],
                env=env,
                capture_output=True,
            )
            self.assertEqual(p_sg8.returncode, 0, p_sg8.stderr)
            self.assertEqual(p_sg8.stdout, b"G")

            # 9) Genuine pre-#324 tmpfs legacy fallback (already_composed=1, absent open-connect-orig,
            #    non-rootfs out_pin, topmost tmpfs mount row) MUST succeed and write exact 0600/0700 modes!
            usb_leg = ram / "sessions/session-usb167l"
            shutil.copytree(
                usb_comp, usb_leg, symlinks=False, ignore=shutil.ignore_patterns("admitted")
            )
            usb_leg.chmod(0o700)
            (usb_leg / "VERSION").write_text("0.3.0-dev.99-legacy\n")
            (usb_leg / "files.sha256").unlink()
            (usb_leg / "token").unlink()
            (usb_leg / "files.sha256").write_text(
                "".join(f"{sha(p.read_bytes())}  {p.name}\n" for p in sorted(usb_leg.iterdir()))
            )
            (usb_leg / "files.sha256").chmod(0o600)
            (usb_leg / "token").write_text(TOKEN + "\n")
            (usb_leg / "token").chmod(0o600)
            (ram / "usb-runtime").unlink()
            (ram / "usb-runtime").symlink_to(usb_leg)
            # Test reuse refusal on wrong mode (start_wifi.sh 0600 instead of 0700) AND legacy fallback!
            old_sw_ino = (data / "composed" / pkg8 / "start_wifi.sh").stat().st_ino
            (data / "composed" / pkg8 / "start_wifi.sh").chmod(0o600)
            leg_targets = [
                (root / "jci/nms/ap_profiles.xml", "ap_profiles.xml", 0o600),
                (root / "jci/scripts/start_wifi.sh", "start_wifi.sh", 0o700),
            ]
            leg_saved = []
            for wp, wname, _ in leg_targets:
                orig_b = wp.read_bytes()
                comp_b = (data / "composed" / pkg8 / wname).read_bytes()
                leg_saved.append((wp, wname, orig_b, comp_b))
                wp.write_bytes(comp_b)
            mounts_p.write_text(
                orig_mounts
                + "tmpfs /jci/nms/ap_profiles.xml tmpfs rw,relatime 0 0\n"
                + "tmpfs /jci/scripts/start_wifi.sh tmpfs rw,relatime 0 0\n"
            )
            p9, r9 = self._call_api(
                usb_leg / "api", usb_leg, snap8, "install", env={**env, "OC_TOUCH_WRONG_FS": "1"}
            )
            mounts_p.write_text(orig_mounts)
            for wp, _, orig_b, _ in leg_saved:
                wp.write_bytes(orig_b)
            self.assertEqual(p9.returncode, 0, (r9, p9.stderr))
            rec9 = (data / "record").read_text().strip().split("|")
            pkg9, snap9 = rec9[3], rec9[5]
            self.assertNotEqual(
                (data / "composed" / pkg9 / "start_wifi.sh").stat().st_ino, old_sw_ino
            )
            for _, wname, _, comp_b in leg_saved:
                want_mode = 0o700 if wname.endswith(".sh") else 0o600
                self.assertEqual((data / "composed" / pkg9 / wname).read_bytes(), comp_b)
                self.assertEqual(
                    (data / "composed" / pkg9 / wname).stat().st_mode & 0o777, want_mode
                )

            # 9a-legacy) Legacy pre-#324 tmpfs start_wifi.sh still containing the old blanket DSCP EF
            #     mangle lines MUST fail closed when on non-tmpfs or tampered, and upgrade cleanly
            #     via already_composed==2 when on verified tmpfs, stripping all 3 legacy lines!
            usb_leg_dscp = ram / "sessions/session-usb167dscp"
            shutil.copytree(
                usb_leg, usb_leg_dscp, symlinks=False, ignore=shutil.ignore_patterns("admitted")
            )
            usb_leg_dscp.chmod(0o700)
            (usb_leg_dscp / "VERSION").write_text("0.3.0-dev.99-legacy-dscp\n")
            (usb_leg_dscp / "files.sha256").unlink()
            (usb_leg_dscp / "token").unlink()
            (usb_leg_dscp / "files.sha256").write_text(
                "".join(
                    f"{sha(p.read_bytes())}  {p.name}\n" for p in sorted(usb_leg_dscp.iterdir())
                )
            )
            (usb_leg_dscp / "files.sha256").chmod(0o600)
            (usb_leg_dscp / "token").write_text(TOKEN + "\n")
            (usb_leg_dscp / "token").chmod(0o600)
            (ram / "usb-runtime").unlink()
            (ram / "usb-runtime").symlink_to(usb_leg_dscp)
            old_sw_ino_dscp = (data / "composed" / pkg9 / "start_wifi.sh").stat().st_ino
            (data / "composed" / pkg9 / "start_wifi.sh").chmod(0o600)
            sw_p = root / "jci/scripts/start_wifi.sh"
            sw_orig_b = sw_p.read_bytes()
            # Negative 1: legacy DSCP bytes on non-tmpfs rootfs MUST fail closed.
            sw_p.write_bytes(self._start_wifi_legacy_dscp)
            p9d_bad_fs, r9d_bad_fs = self._call_api(
                usb_leg_dscp / "api", usb_leg_dscp, snap9, "install", env=env
            )
            self.assertNotEqual(p9d_bad_fs.returncode, 0, (r9d_bad_fs, p9d_bad_fs.stderr))
            self.assertFalse(r9d_bad_fs.get("ok"), r9d_bad_fs)
            self.assertEqual(r9d_bad_fs.get("error"), "wireless_inputs_changed", r9d_bad_fs)
            # Negative 2: tampered/partial legacy DSCP bytes even on tmpfs MUST fail closed.
            tampered_legacy = self._start_wifi_legacy_dscp.replace(
                b"insmod /lib/modules/3.0.35/kernel/net/netfilter/xt_DSCP.ko 2>/dev/null || :\n",
                b"",
                1,
            )
            self.assertNotEqual(tampered_legacy, self._start_wifi_legacy_dscp)
            sw_p.write_bytes(tampered_legacy)
            mounts_p.write_text(
                orig_mounts + "tmpfs /jci/scripts/start_wifi.sh tmpfs rw,relatime 0 0\n"
            )
            p9d_bad_b, r9d_bad_b = self._call_api(
                usb_leg_dscp / "api",
                usb_leg_dscp,
                snap9,
                "install",
                env={**env, "OC_TOUCH_WRONG_FS": "1"},
            )
            self.assertNotEqual(p9d_bad_b.returncode, 0, (r9d_bad_b, p9d_bad_b.stderr))
            self.assertFalse(r9d_bad_b.get("ok"), r9d_bad_b)
            self.assertEqual(r9d_bad_b.get("error"), "wireless_inputs_changed", r9d_bad_b)
            # Happy path: exact legacy DSCP digest on tmpfs upgrades cleanly via already_composed==2.
            sw_p.write_bytes(self._start_wifi_legacy_dscp)
            p9d, r9d = self._call_api(
                usb_leg_dscp / "api",
                usb_leg_dscp,
                snap9,
                "install",
                env={**env, "OC_TOUCH_WRONG_FS": "1"},
            )
            mounts_p.write_text(orig_mounts)
            sw_p.write_bytes(sw_orig_b)
            self.assertEqual(p9d.returncode, 0, (r9d, p9d.stderr))
            self.assertTrue(r9d.get("ok"), r9d)
            rec9 = (data / "record").read_text().strip().split("|")
            pkg9, snap9 = rec9[3], rec9[5]
            self.assertNotEqual(
                (data / "composed" / pkg9 / "start_wifi.sh").stat().st_ino, old_sw_ino_dscp
            )
            self.assertEqual(
                (data / "composed" / pkg9 / "start_wifi.sh").read_bytes(), self._start_wifi_exp
            )
            self.assertEqual(
                (data / "composed" / pkg9 / "start_wifi.sh").stat().st_mode & 0o777, 0o700
            )
            # Negative 3: post-#411 start_wifi.sh (no DSCP, no elp_timeout) WITHOUT /tmp/open-connect-orig
            # MUST fail closed with wireless_inputs_changed even on tmpfs, and succeed cleanly when
            # /tmp/open-connect-orig/start_wifi.sh holds verified stock bytes!
            sw_post411 = (
                b"#!/bin/sh\n"
                b"insmod /lib/modules/3.0.35/kernel/drivers/net/wireless/wl12xx/wl12xx.ko ap_ch_is_dominant=1\n"
                b"ifconfig wlan0 up\n"
                b"touch /var/run/start_wifi_ready\n"
            )
            (data / "composed" / pkg9 / "start_wifi.sh").chmod(0o600)
            sw_p.write_bytes(sw_post411)
            mounts_p.write_text(
                orig_mounts + "tmpfs /jci/scripts/start_wifi.sh tmpfs rw,relatime 0 0\n"
            )
            p9p_fail, r9p_fail = self._call_api(
                usb_leg_dscp / "api",
                usb_leg_dscp,
                snap9,
                "install",
                env={**env, "OC_TOUCH_WRONG_FS": "1"},
            )
            self.assertNotEqual(p9p_fail.returncode, 0, (r9p_fail, p9p_fail.stderr))
            self.assertEqual(r9p_fail.get("error"), "wireless_inputs_changed", r9p_fail)
            orig_dir_p9 = root / "tmp/open-connect-orig"
            orig_dir_p9.mkdir(mode=0o700, exist_ok=True)
            (orig_dir_p9 / "start_wifi.sh").write_bytes(sw_orig_b)
            (orig_dir_p9 / "start_wifi.sh").chmod(0o755)
            p9p_ok, r9p_ok = self._call_api(
                usb_leg_dscp / "api",
                usb_leg_dscp,
                snap9,
                "install",
                env=env,
            )
            (orig_dir_p9 / "start_wifi.sh").unlink()
            orig_dir_p9.rmdir()
            mounts_p.write_text(orig_mounts)
            sw_p.write_bytes(sw_orig_b)
            self.assertEqual(p9p_ok.returncode, 0, (r9p_ok, p9p_ok.stderr))
            self.assertTrue(r9p_ok.get("ok"), r9p_ok)
            rec9 = (data / "record").read_text().strip().split("|")
            pkg9, snap9 = rec9[3], rec9[5]
            self.assertEqual(
                (data / "composed" / pkg9 / "start_wifi.sh").read_bytes(), self._start_wifi_exp
            )
            # Verify /bin/sh -n syntax check on the composed start_wifi.sh emitted by oc-compose.c.
            syn = subprocess.run(
                ["/bin/sh", "-n", str(data / "composed" / pkg9 / "start_wifi.sh")],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(syn.returncode, 0, syn.stderr)

            # 9b) Digest mismatch on an old composed wireless config (simulating an upgrade whose
            #     previous package had an older ap_profiles.xml transform digest, anchored in its
            #     snapshot dependencies) MUST refuse reuse at wcfg_pins[k] and recompose fresh inode!
            usb_leg2 = ram / "sessions/session-usb167m"
            shutil.copytree(
                usb_leg, usb_leg2, symlinks=False, ignore=shutil.ignore_patterns("admitted")
            )
            usb_leg2.chmod(0o700)
            (usb_leg2 / "VERSION").write_text("0.3.0-dev.99-digest\n")
            (usb_leg2 / "files.sha256").unlink()
            (usb_leg2 / "token").unlink()
            (usb_leg2 / "files.sha256").write_text(
                "".join(f"{sha(p.read_bytes())}  {p.name}\n" for p in sorted(usb_leg2.iterdir()))
            )
            (usb_leg2 / "files.sha256").chmod(0o600)
            (usb_leg2 / "token").write_text(TOKEN + "\n")
            (usb_leg2 / "token").chmod(0o600)
            (ram / "usb-runtime").unlink()
            (ram / "usb-runtime").symlink_to(usb_leg2)
            comp9 = data / "composed" / pkg9
            old_api_ino_9b = (data / "packages" / pkg9 / "api").stat().st_ino
            old_ap_ino = (comp9 / "ap_profiles.xml").stat().st_ino
            old_ap_bytes = b"<AP_PROFILES>legacy-transform</AP_PROFILES>\n"
            old_ap_sha = sha(old_ap_bytes)
            (comp9 / "ap_profiles.xml").write_bytes(old_ap_bytes)
            (comp9 / "ap_profiles.xml").chmod(0o600)
            comp9_mf = "".join(
                f"{sha((comp9 / nm).read_bytes())}  {nm}\n"
                for nm in sorted(p.name for p in comp9.iterdir() if p.name != "files.sha256")
            )
            (comp9 / "files.sha256").write_text(comp9_mf)
            (comp9 / "files.sha256").chmod(0o600)
            comp9_mf_sha = sha(comp9_mf.encode())
            snap9_dir = data / "snapshots" / snap9
            s9_deps = []
            for ln in (snap9_dir / "dependencies").read_text().splitlines():
                if ln.endswith(f"  composed-{pkg9}/ap_profiles.xml"):
                    s9_deps.append(f"{old_ap_sha}  composed-{pkg9}/ap_profiles.xml")
                elif ln.endswith(f"  composed-{pkg9}/files.sha256"):
                    s9_deps.append(f"{comp9_mf_sha}  composed-{pkg9}/files.sha256")
                else:
                    s9_deps.append(ln)
            s9_dep_text = "\n".join(s9_deps) + "\n"
            (snap9_dir / "dependencies").write_text(s9_dep_text)
            (snap9_dir / "dependencies").chmod(0o600)
            s9_plan_old = (snap9_dir / "boot.plan").read_text().splitlines()
            (snap9_dir / "boot.plan").unlink()
            (snap9_dir / "files.sha256").unlink()
            s9_unsealed = [s9_plan_old[0]]
            for ln in s9_plan_old[1:]:
                cols = ln.split("|")
                if cols[0] == f"composed-{pkg9}/ap_profiles.xml":
                    cols[2] = old_ap_sha
                elif cols[0] == f"composed-{pkg9}/files.sha256":
                    cols[2] = comp9_mf_sha
                elif cols[1] == "@/dependencies":
                    cols[2] = sha(s9_dep_text.encode())
                s9_unsealed.append("|".join(cols[:3]))
            with (snap9_dir / "boot.plan").open("wb") as pl_f:
                subprocess.run(
                    [
                        str(bs_bin),
                        "seal",
                        str(root),
                        f"tmp/mnt/data_persist/open-connect/snapshots/{snap9_dir.name}",
                    ],
                    input=("\n".join(s9_unsealed) + "\n").encode(),
                    stdout=pl_f,
                    stderr=subprocess.PIPE,
                    env=env,
                    check=True,
                )
            (snap9_dir / "boot.plan").chmod(0o600)
            s9_mf = "".join(
                f"{sha(p.read_bytes())}  {p.name}\n" for p in sorted(snap9_dir.iterdir())
            )
            (snap9_dir / "files.sha256").write_text(s9_mf)
            (snap9_dir / "files.sha256").chmod(0o600)
            snap9_alt = sha(s9_mf.encode())
            snap9_dir.rename(data / "snapshots" / snap9_alt)
            rec9[5] = snap9_alt
            (data / "record").write_text("|".join(rec9) + "\n")
            p9b, r9b = self._call_api(usb_leg2 / "api", usb_leg2, snap9_alt, "install", env=env)
            self.assertEqual(p9b.returncode, 0, (r9b, p9b.stderr))
            self.assertTrue(r9b.get("ok"), r9b)
            rec9b = (data / "record").read_text().strip().split("|")
            pkg9b, snap9b = rec9b[3], rec9b[5]
            # Confirm reuse_pkg was active (unchanged package file shared its inode)
            # so oc_try_reuse_composed actually executed the wcfg_pins[k] mismatch refusal.
            self.assertEqual((data / "packages" / pkg9b / "api").stat().st_ino, old_api_ino_9b)
            self.assertNotEqual(
                (data / "composed" / pkg9b / "ap_profiles.xml").stat().st_ino, old_ap_ino
            )
            self.assertEqual(
                (data / "composed" / pkg9b / "ap_profiles.xml").read_bytes(), leg_saved[0][3]
            )

            # 10) Live active-wireless uninstall: oc_detach_composed_wireless_mounts MUST detach ONLY
            #     known targets whose topmost mount is /dev/mmcblk0p2 relfs (never /tmp/open-connect-orig
            #     and never a target with a foreign mount stacked on top)!
            umount_log = root / "tmp/umount.log"
            mounts_p.write_text(
                orig_mounts
                + "/dev/ffx01p1 /tmp/open-connect-orig/ap_profiles.xml relfs ro,noatime 0 0\n"
                + "/dev/mmcblk0p2 /jci/nms/ap_profiles.xml relfs rw,noatime 0 0\n"
                + "/dev/mmcblk0p2 /jci/scripts/start_wifi.sh relfs rw,noatime 0 0\n"
                + "tmpfs /jci/scripts/start_wifi.sh tmpfs rw,relatime 0 0\n"
                + "/dev/mmcblk0p2 /lib/firmware/ti-connectivity/wl128x-fw-4-sr.bin relfs rw,noatime 0 0\n"
            )
            p10, r10 = self._call_api(
                usb_leg2 / "api",
                usb_leg2,
                snap9b,
                "uninstall",
                env={**env, "OC_TEST_UMOUNT_LOG": str(umount_log)},
            )
            mounts_p.write_text(orig_mounts)
            self.assertEqual(p10.returncode, 0, (r10, p10.stderr))
            self.assertTrue(r10.get("ok"), r10)
            self.assertFalse(data.exists())
            self.assertEqual(
                umount_log.read_text().splitlines(),
                [
                    "/lib/firmware/ti-connectivity/wl128x-fw-4-sr.bin",
                    "/jci/nms/ap_profiles.xml",
                ],
            )
            self.assertFalse((data / "reseal").exists())

    def test_usb_preferences_preset_and_settings_export_import_130(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            ram, data, usb_sess, env = self._build_fixture(root)
            api_bin = usb_sess / "api"
            bs_bin = root / "usr/bin/open-connect-boot-select"
            # Populate synthetic VUI plugins matching ui-modules.tsv so base=1 preset validates cleanly.
            vui_dir = root / "jci/vui/plugins"
            patched_ui = []
            for ln in (usb_sess / "ui-modules.tsv").read_text().splitlines():
                if ln.startswith("vui\t"):
                    parts = ln.split("\t")
                    blob = b"vui-plugin-" + parts[1].encode() + b"\n"
                    (vui_dir / parts[1]).write_bytes(blob)
                    (vui_dir / parts[1]).chmod(0o755)
                    parts[3] = sha(blob)
                    patched_ui.append("\t".join(parts))
                else:
                    patched_ui.append(ln)
            (usb_sess / "ui-modules.tsv").write_text("\n".join(patched_ui) + "\n")
            (usb_sess / "ui-modules.tsv").chmod(0o600)
            (usb_sess / "files.sha256").unlink()
            (usb_sess / "token").unlink()
            mf0 = "".join(f"{sha(p.read_bytes())}  {p.name}\n" for p in sorted(usb_sess.iterdir()))
            (usb_sess / "files.sha256").write_text(mf0)
            (usb_sess / "files.sha256").chmod(0o600)
            (usb_sess / "token").write_text(TOKEN + "\n")
            (usb_sess / "token").chmod(0o600)
            # Mount verified USB drive at /tmp/mnt/sda1 with matching open-connect/files.sha256 + run.sh
            vol = root / "tmp/mnt/sda1"
            (vol / "open-connect").mkdir(parents=True, mode=0o700)
            shutil.copyfile(usb_sess / "files.sha256", vol / "open-connect/files.sha256")
            (vol / "open-connect/run.sh").write_text("#!/bin/sh\n")
            base_mounts = (root / "proc/self/mounts").read_text()
            (root / "proc/self/mounts").write_text(
                base_mounts + "/dev/sda1 /tmp/mnt/sda1 vfat ro,noatime 0 0\n"
            )
            # OC_HOST_WIRELESS_FILE polarity (oc_factory_wireless in oc-root.c):
            #   absent path  -> returns 1 (NOT factory-wireless; wirelessFactory=False)
            #   existing file -> returns 0 (factory-wireless ENABLED; wirelessFactory=True)
            #   unset + bad board.sh -> returns 2 (wireless_unavailable)
            wf_factory = root / "factory-wireless-present"
            wf_factory.write_text("1\n")
            env_wl = {**env, "OC_HOST_WIRELESS_FILE": str(root / "no-wireless")}
            env_fw_enabled = {**env, "OC_HOST_WIRELESS_FILE": str(wf_factory)}
            env_fw_unavail = {k: v for k, v in env.items() if k != "OC_HOST_WIRELESS_FILE"}

            # 1) Invalid presets on fresh install fail closed without publishing state
            for label, payload in (
                ("bad_header", b"OC2\ntouch=1\n"),
                ("empty", b"OCPREFS1\n# only comment\n"),
                ("cntrl_in_comment", b"OCPREFS1\n# bad\x07comment\ntouch=1\n"),
                ("bare_cr_in_comment", b"OCPREFS1\n# bad\rcomment\ntouch=1\n"),
                ("forbidden_pkg", b"OCPREFS1\npackage=" + b"a" * 64 + b"\n"),
                ("forbidden_nvram", b"OCPREFS1\nnvram=disable\n"),
                ("forbidden_uart", b"OCPREFS1\nuart=1\n"),
                ("forbidden_ssh", b"OCPREFS1\nssh=1\n"),
                ("unknown_svc", b"OCPREFS1\nservice.bogus=0\n"),
                ("dup_key", b"OCPREFS1\ntouch=0\ntouch=1\n"),
                ("bad_val", b"OCPREFS1\nwarning=2\n"),
                ("oversized", b"OCPREFS1\n# " + b"x" * 1020 + b"\ntouch=1\n"),
            ):
                with self.subTest(bad_preset=label):
                    (vol / "open-connect.prefs").write_bytes(payload)
                    p, r = self._call_api(api_bin, usb_sess, "-", "install", env=env_wl)
                    self.assertNotEqual(p.returncode, 0)
                    self.assertEqual(r["error"], "invalid_preferences_preset")
                    self.assertFalse(data.exists())
            # Symlink preset refused
            target = root / "real.prefs"
            target.write_text("OCPREFS1\ntouch=0\n")
            (vol / "open-connect.prefs").unlink()
            (vol / "open-connect.prefs").symlink_to(target)
            p, r = self._call_api(api_bin, usb_sess, "-", "install", env=env_wl)
            self.assertNotEqual(p.returncode, 0)
            self.assertEqual(r["error"], "invalid_preferences_preset")
            self.assertFalse(data.exists())
            (vol / "open-connect.prefs").unlink()

            # Dual identical verified USB bundles where one has open-connect.prefs must fail closed.
            vol2_dup = root / "tmp/mnt/sdb1"
            (vol2_dup / "open-connect").mkdir(parents=True, mode=0o700)
            shutil.copyfile(usb_sess / "files.sha256", vol2_dup / "open-connect/files.sha256")
            (vol2_dup / "open-connect/run.sh").write_text("#!/bin/sh\n")
            (vol / "open-connect.prefs").write_text("OCPREFS1\ntouch=0\n")
            (root / "proc/self/mounts").write_text(
                base_mounts
                + "/dev/sda1 /tmp/mnt/sda1 vfat ro,noatime 0 0\n"
                + "/dev/sdb1 /tmp/mnt/sdb1 vfat ro,noatime 0 0\n"
            )
            p_dup, r_dup = self._call_api(api_bin, usb_sess, "-", "install", env=env_wl)
            self.assertNotEqual(p_dup.returncode, 0)
            self.assertEqual(r_dup["error"], "multiple_preferences_files")
            self.assertFalse(data.exists())
            shutil.rmtree(vol2_dup)
            (vol / "open-connect.prefs").unlink()
            (root / "proc/self/mounts").write_text(
                base_mounts + "/dev/sda1 /tmp/mnt/sda1 vfat ro,noatime 0 0\n"
            )

            # 2) Factory-wireless CMU (fw==0) refuses wireless=1 preset with zero flash writes
            (vol / "open-connect.prefs").write_text("OCPREFS1\nwireless=1\n")
            p, r = self._call_api(api_bin, usb_sess, "-", "install", env=env_fw_enabled)
            self.assertNotEqual(p.returncode, 0)
            self.assertEqual(r["error"], "wireless_factory_enabled")
            self.assertFalse(data.exists())
            board_sh = root / "jci/scripts/get_board_type.sh"
            saved_board_sh = board_sh.read_bytes()

            # 2b) P1-1 regression: fresh-install preset requesting touch=2 or base=1 with a drifted
            #     active pin MUST fail BEFORE touching flash (data dir remains completely absent)!
            dev_svc_pre = root / "jci/devices/svc-com-jci-cpp-devices.so"
            saved_dev_svc_pre = dev_svc_pre.read_bytes()
            dev_svc_pre.write_bytes(b"drifted devices svc\n")
            (vol / "open-connect.prefs").write_text("OCPREFS1\ntouch=2\n")
            p_tp, r_tp = self._call_api(api_bin, usb_sess, "-", "install", env=env_wl)
            dev_svc_pre.write_bytes(saved_dev_svc_pre)
            self.assertNotEqual(p_tp.returncode, 0)
            self.assertEqual(r_tp["error"], "touch_inputs_changed")
            self.assertFalse(data.exists())

            log_def_pre = root / "jci/gui/common/js/logDefaults.js"
            saved_log_def_pre = log_def_pre.read_bytes()
            log_def_pre.write_bytes(b"// drifted logDefaults\n")
            (vol / "open-connect.prefs").write_text("OCPREFS1\nbase=1\n")
            p_bp, r_bp = self._call_api(api_bin, usb_sess, "-", "install", env=env_wl)
            log_def_pre.write_bytes(saved_log_def_pre)
            self.assertNotEqual(p_bp.returncode, 0)
            self.assertEqual(r_bp["error"], "base_inputs_changed")
            self.assertFalse(data.exists())

            # Drifted VUI plugin (keep + enabled service.<id>) fails before flash writes,
            # while a drifted VUI plugin for a DISABLED service (pandora=0) does not block!
            keep_vui = vui_dir / "vui_plugin_common.so"
            saved_keep_vui = keep_vui.read_bytes()
            keep_vui.write_bytes(b"drifted keep vui\n")
            (vol / "open-connect.prefs").write_text("OCPREFS1\nbase=1\n")
            p_kv, r_kv = self._call_api(api_bin, usb_sess, "-", "install", env=env_wl)
            keep_vui.write_bytes(saved_keep_vui)
            self.assertNotEqual(p_kv.returncode, 0)
            self.assertEqual(r_kv["error"], "base_inputs_changed")
            self.assertFalse(data.exists())

            # Malformed/truncated ui-modules.tsv fails closed on an undrifted VUI tree with zero flash writes!
            saved_uimod = (usb_sess / "ui-modules.tsv").read_bytes()
            saved_mf0 = (usb_sess / "files.sha256").read_bytes()
            for bad_case, bad_ui in (
                ("truncated_vui", b"vui\tvui_plugin_common.so\tkeep\t\n"),
                ("extra_col", saved_uimod + b"vui\tfoo.so\tkeep\t" + b"a" * 64 + b"\textra\n"),
                ("no_trailing_nl", saved_uimod.rstrip(b"\n")),
            ):
                with self.subTest(bad_uimod=bad_case):
                    (usb_sess / "ui-modules.tsv").write_bytes(bad_ui)
                    (usb_sess / "files.sha256").unlink()
                    (usb_sess / "token").unlink()
                    mf_bad = "".join(
                        f"{sha(p.read_bytes())}  {p.name}\n" for p in sorted(usb_sess.iterdir())
                    )
                    (usb_sess / "files.sha256").write_text(mf_bad)
                    (usb_sess / "files.sha256").chmod(0o600)
                    (usb_sess / "token").write_text(TOKEN + "\n")
                    (usb_sess / "token").chmod(0o600)
                    shutil.copyfile(usb_sess / "files.sha256", vol / "open-connect/files.sha256")
                    (vol / "open-connect.prefs").write_text("OCPREFS1\nbase=1\n")
                    p_bu, r_bu = self._call_api(api_bin, usb_sess, "-", "install", env=env_wl)
                    self.assertNotEqual(p_bu.returncode, 0)
                    self.assertEqual(r_bu["error"], "base_inputs_changed")
                    self.assertFalse(data.exists())
            (usb_sess / "ui-modules.tsv").write_bytes(saved_uimod)
            (usb_sess / "ui-modules.tsv").chmod(0o600)
            (usb_sess / "files.sha256").write_bytes(saved_mf0)
            (usb_sess / "files.sha256").chmod(0o600)
            shutil.copyfile(usb_sess / "files.sha256", vol / "open-connect/files.sha256")

            pan_vui = vui_dir / "vui_plugin_pandora.so"
            saved_pan_vui = pan_vui.read_bytes()
            pan_vui.write_bytes(b"drifted pandora vui\n")
            (vol / "open-connect.prefs").write_text("OCPREFS1\nbase=1\nservice.pandora=1\n")
            p_pv, r_pv = self._call_api(api_bin, usb_sess, "-", "install", env=env_wl)
            self.assertNotEqual(p_pv.returncode, 0)
            self.assertEqual(r_pv["error"], "base_inputs_changed")
            self.assertFalse(data.exists())
            # Keep pan_vui drifted across step 3 (base=1 + service.pandora=0) to prove disabled-service
            # VUI plugins do not block oc_check_preset_pins(), then restore before service.pandora=1 import.

            # 3) Valid fresh-install preset (comments + CRLF + touch=2 + base=1 + all toggles)
            (vol / "open-connect.prefs").write_bytes(
                b"OCPREFS1\r\n"
                b"# Owner preset\r\n"
                b"\r\n"
                b"aa-touch=0\r\n"
                b"aa-wireless=1\r\n"
                b"base=1\r\n"
                b"carplay-autoshow=1\r\n"
                b"carplay-enhanced=0\r\n"
                b"carplay-hd=1\r\n"
                b"hold-scroll=1\r\n"
                b"hud-nav=1\r\n"
                b"menu-loop=1\r\n"
                b"prefer-wireless=1\r\n"
                b"source-order=1\r\n"
                b"touch=2\r\n"
                b"warning=0\r\n"
                b"wireless=1\r\n"
                b"service.android-auto=0\r\n"
                b"service.pandora=0\r\n"
                b"service.siriusxm=1\r\n"
            )
            p, r = self._call_api(api_bin, usb_sess, "-", "install", env=env_wl)
            pan_vui.write_bytes(saved_pan_vui)
            self.assertEqual(p.returncode, 0, (r, p.stderr))
            self.assertTrue(r["ok"] and r["installed"])
            self.assertIs(r["wirelessFactory"], False)
            rec = (data / "record").read_text().strip().split("|")
            snap1 = rec[5]
            cfg1 = (data / "snapshots" / snap1 / "config").read_text()
            for expected_line in (
                "aa-density=0",
                "aa-touch=0",
                "aa-wireless=1",
                "base=1",
                "carplay-autoshow=1",
                "hold-scroll=1",
                "hud-nav=1",
                "menu-loop=1",
                "nvram=absent",
                "prefer-wireless=1",
                "service.android-auto=0",
                "service.pandora=0",
                "service.siriusxm=1",
                "source-order=1",
                "touch=2",
                "warning=0",
                "wireless=1",
            ):
                self.assertIn(expected_line + "\n", cfg1)
            self.assertFalse(
                (root / "sys/class/nvram/nv-config/keys/lvds_speed_restriction").exists()
            )
            self.assertEqual(
                subprocess.run(
                    [str(bs_bin), "audit", str(root), snap1], env=env_wl, capture_output=True
                ).returncode,
                0,
            )

            # 4) Upgrade with different preset on USB preserves existing OC2 prefs (never clobbers!)
            (vol / "open-connect.prefs").write_text("OCPREFS1\ntouch=0\nbase=0\n")
            p_up, r_up = self._call_api(api_bin, usb_sess, snap1, "install", env=env_wl)
            self.assertEqual(p_up.returncode, 0, (r_up, p_up.stderr))
            rec2 = (data / "record").read_text().strip().split("|")
            snap2, pkg2 = rec2[5], rec2[3]
            cfg2 = (data / "snapshots" / snap2 / "config").read_text()
            self.assertIn("touch=2\n", cfg2)
            self.assertIn("base=1\n", cfg2)

            # 5) Settings session export|prefs and import|prefs (USB session refused!)
            p_usb_ex, r_usb_ex = self._call_api(
                api_bin, usb_sess, snap2, "export", "prefs", env=env_wl
            )
            self.assertNotEqual(p_usb_ex.returncode, 0)
            self.assertEqual(r_usb_ex["error"], "invalid_request")
            p_usb_im, r_usb_im = self._call_api(
                api_bin, usb_sess, snap2, "import", "prefs", env=env_wl
            )
            self.assertNotEqual(p_usb_im.returncode, 0)
            self.assertEqual(r_usb_im["error"], "invalid_request")

            set_sess = ram / "sessions/session-set130"
            set_sess.mkdir(mode=0o700)
            shutil.copyfile(data / "packages" / pkg2 / "files.sha256", set_sess / "files.sha256")
            shutil.copyfile(data / "packages" / pkg2 / "VERSION", set_sess / "VERSION")
            (ram / "selected").write_text(snap2 + "\n")
            (ram / "selected").chmod(0o600)
            (ram / "runtime").symlink_to(set_sess)

            # Export on RO vfat -> remounts RW, writes canonical OCPREFS1, restores RO
            (vol / "open-connect.prefs").unlink()
            p_ex, r_ex = self._call_api(api_bin, set_sess, snap2, "export", "prefs", env=env_wl)
            self.assertEqual(p_ex.returncode, 0, (r_ex, p_ex.stderr))
            self.assertTrue(r_ex["ok"] and r_ex["revision"] == snap2)
            exported = (vol / "open-connect.prefs").read_text()
            self.assertEqual(
                exported,
                "OCPREFS1\n"
                "aa-density=0\n"
                "aa-touch=0\n"
                "aa-wireless=1\n"
                "base=1\n"
                "carplay-autoshow=1\n"
                "carplay-enhanced=0\n"
                "carplay-hd=1\n"
                "hold-scroll=1\n"
                "hud-nav=1\n"
                "menu-loop=1\n"
                "prefer-wireless=1\n"
                "service.android-auto=0\n"
                "service.pandora=0\n"
                "service.siriusxm=1\n"
                "source-order=1\n"
                "touch=2\n"
                "warning=0\n"
                "wireless=1\n",
            )
            self.assertIn("/tmp/mnt/sda1 vfat ro,noatime", (root / "proc/self/mounts").read_text())

            # 5b) Settings session export|diag (USB session refused, usb_not_found,
            #     multiple_usb_volumes, restart_required on unbooted package, and full export).
            p_usb_dg, r_usb_dg = self._call_api(
                api_bin, usb_sess, snap2, "export", "diag", env=env_wl
            )
            self.assertNotEqual(p_usb_dg.returncode, 0)
            self.assertEqual(r_usb_dg["error"], "invalid_request")

            # Successful manual export without open-connect-log sentinel on RO vfat
            # writes root open-connect-diagnostics.txt, ring diag-000.txt, and pinned manual-000.txt.
            p_dg, r_dg = self._call_api(api_bin, set_sess, snap2, "export", "diag", env=env_wl)
            self.assertEqual(p_dg.returncode, 0, (r_dg, p_dg.stderr))
            self.assertTrue(r_dg["ok"] and r_dg["revision"] == snap2)
            root_dg_txt = (vol / "open-connect-diagnostics.txt").read_text()
            self.assertIn("reason=manual\n", root_dg_txt)
            self.assertEqual((vol / "open-connect-logs/diag-000.txt").read_text(), root_dg_txt)
            self.assertEqual((vol / "open-connect-logs/manual-000.txt").read_text(), root_dg_txt)
            self.assertEqual((vol / "open-connect-logs/index.txt").read_text(), "1 1\n")
            self.assertFalse((vol / "open-connect-logs/manual.tmp").exists())
            self.assertIn("/tmp/mnt/sda1 vfat ro,noatime", (root / "proc/self/mounts").read_text())

            # Dual-USB manual export tie-breaker via API (oc-api.c pre-check + oc-compose.c):
            # 2 vfat volumes with 0 or 2 triggers -> multiple_usb_volumes;
            # 2 vfat volumes with 1 regular open-connect-log trigger -> exports to that volume.
            vol2_dg = root / "tmp/mnt/sdb1"
            vol2_dg.mkdir(mode=0o700, exist_ok=True)
            saved_mounts_dg = (root / "proc/self/mounts").read_text()
            (root / "proc/self/mounts").write_text(
                base_mounts
                + "/dev/sda1 /tmp/mnt/sda1 vfat ro,noatime 0 0\n"
                + "/dev/sdb1 /tmp/mnt/sdb1 vfat ro,noatime 0 0\n"
            )
            p_dg_m0, r_dg_m0 = self._call_api(
                api_bin, set_sess, snap2, "export", "diag", env=env_wl
            )
            self.assertNotEqual(p_dg_m0.returncode, 0)
            self.assertEqual(r_dg_m0["error"], "multiple_usb_volumes")

            # Symlink open-connect-log does NOT break the tie.
            (vol2_dg / "open-connect-log").symlink_to(target)
            p_dg_ms, r_dg_ms = self._call_api(
                api_bin, set_sess, snap2, "export", "diag", env=env_wl
            )
            self.assertNotEqual(p_dg_ms.returncode, 0)
            self.assertEqual(r_dg_ms["error"], "multiple_usb_volumes")
            (vol2_dg / "open-connect-log").unlink()

            # Unique regular open-connect-log on sdb1 breaks the tie and exports to sdb1 only.
            (vol2_dg / "open-connect-log").write_text("")
            p_dg_tb, r_dg_tb = self._call_api(
                api_bin, set_sess, snap2, "export", "diag", env=env_wl
            )
            self.assertEqual(p_dg_tb.returncode, 0, (r_dg_tb, p_dg_tb.stderr))
            self.assertIn("reason=manual\n", (vol2_dg / "open-connect-diagnostics.txt").read_text())
            self.assertIn(
                "reason=manual\n", (vol2_dg / "open-connect-logs/manual-000.txt").read_text()
            )
            self.assertEqual((vol / "open-connect-logs/index.txt").read_text(), "1 1\n")
            self.assertIn("/tmp/mnt/sdb1 vfat ro,noatime", (root / "proc/self/mounts").read_text())

            # Both volumes carrying open-connect-log -> multiple_usb_volumes.
            (vol / "open-connect-log").write_text("")
            p_dg_m2, r_dg_m2 = self._call_api(
                api_bin, set_sess, snap2, "export", "diag", env=env_wl
            )
            self.assertNotEqual(p_dg_m2.returncode, 0)
            self.assertEqual(r_dg_m2["error"], "multiple_usb_volumes")
            (vol / "open-connect-log").unlink()
            shutil.rmtree(vol2_dg)
            (root / "proc/self/mounts").write_text(saved_mounts_dg)

            # Unbooted package mismatch (ram/selected points to older pkg) -> restart_required.
            alt_cfg = (
                (data / "snapshots" / snap2 / "config")
                .read_text()
                .replace(f"package={pkg2}\n", f"package={'a' * 64}\n")
            )
            alt_mf = hashlib.sha256(alt_cfg.encode()).hexdigest() + "  config\n"
            alt_snap = hashlib.sha256(alt_mf.encode()).hexdigest()
            alt_dir = data / "snapshots" / alt_snap
            alt_dir.mkdir(mode=0o700)
            (alt_dir / "config").write_text(alt_cfg)
            (alt_dir / "config").chmod(0o600)
            (alt_dir / "files.sha256").write_text(alt_mf)
            (alt_dir / "files.sha256").chmod(0o600)
            (ram / "selected").write_text(alt_snap + "\n")
            p_dg_rs, r_dg_rs = self._call_api(
                api_bin, set_sess, snap2, "export", "diag", env=env_wl
            )
            self.assertNotEqual(p_dg_rs.returncode, 0)
            self.assertEqual(r_dg_rs["error"], "restart_required")
            (ram / "selected").write_text(snap2 + "\n")
            shutil.rmtree(alt_dir)

            # Missing USB mount -> fast usb_not_found.
            saved_mounts = (root / "proc/self/mounts").read_text()
            (root / "proc/self/mounts").write_text(
                "".join(ln for ln in saved_mounts.splitlines(True) if "/tmp/mnt/sda1" not in ln)
            )
            p_dg_no, r_dg_no = self._call_api(
                api_bin, set_sess, snap2, "export", "diag", env=env_wl
            )
            self.assertNotEqual(p_dg_no.returncode, 0)
            self.assertEqual(r_dg_no["error"], "usb_not_found")
            (root / "proc/self/mounts").write_text(saved_mounts)

            # Export with symlink open-connect.prefs refused BEFORE RW remount (env_wl lets remount run if reached;
            # sentinel mtime on proc/self/mounts proves oc_usb_remount never touched it!)
            mounts_p = root / "proc/self/mounts"
            (vol / "open-connect.prefs").unlink()
            (vol / "open-connect.prefs").symlink_to(target)
            os.utime(mounts_p, (1, 1))
            p_ex_sym, r_ex_sym = self._call_api(
                api_bin, set_sess, snap2, "export", "prefs", env=env_wl
            )
            self.assertNotEqual(p_ex_sym.returncode, 0)
            self.assertEqual(r_ex_sym["error"], "export_failed")
            self.assertEqual(mounts_p.stat().st_mtime_ns, 1_000_000_000)
            self.assertTrue((vol / "open-connect.prefs").is_symlink())
            (vol / "open-connect.prefs").unlink()
            (vol / "open-connect.prefs").write_text(exported)

            # Export with symlink open-connect.prefs.tmp refused BEFORE RW remount AND without unlinking .tmp
            (vol / "open-connect.prefs.tmp").symlink_to(target)
            os.utime(mounts_p, (1, 1))
            p_ex_tmp, r_ex_tmp = self._call_api(
                api_bin, set_sess, snap2, "export", "prefs", env=env_wl
            )
            self.assertNotEqual(p_ex_tmp.returncode, 0)
            self.assertEqual(r_ex_tmp["error"], "export_failed")
            self.assertEqual(mounts_p.stat().st_mtime_ns, 1_000_000_000)
            self.assertTrue((vol / "open-connect.prefs.tmp").is_symlink())
            self.assertEqual((vol / "open-connect.prefs").read_text(), exported)
            (vol / "open-connect.prefs.tmp").unlink()

            # Export with 2 vfat volumes -> multiple_usb_volumes; 0 -> usb_not_found
            vol2 = root / "tmp/mnt/sdb1"
            vol2.mkdir(mode=0o700)
            (root / "proc/self/mounts").write_text(
                base_mounts
                + "/dev/sda1 /tmp/mnt/sda1 vfat ro,noatime 0 0\n"
                + "/dev/sdb1 /tmp/mnt/sdb1 vfat ro,noatime 0 0\n"
            )
            _, r_m = self._call_api(api_bin, set_sess, snap2, "export", "prefs", env=env_wl)
            self.assertEqual(r_m["error"], "multiple_usb_volumes")
            # Import with 2 files -> multiple_preferences_files
            (vol2 / "open-connect.prefs").write_text(exported)
            _, r_mi = self._call_api(api_bin, set_sess, snap2, "import", "prefs", env=env_wl)
            self.assertEqual(r_mi["error"], "multiple_preferences_files")
            (vol2 / "open-connect.prefs").unlink()
            (root / "proc/self/mounts").write_text(base_mounts)
            _, r_none = self._call_api(api_bin, set_sess, snap2, "export", "prefs", env=env_wl)
            self.assertEqual(r_none["error"], "usb_not_found")
            _, r_nv = self._call_api(api_bin, set_sess, snap2, "import", "prefs", env=env_wl)
            self.assertEqual(r_nv["error"], "invalid_preferences_volume")
            (root / "proc/self/mounts").write_text(
                base_mounts + "/dev/sda1 /tmp/mnt/sda1 vfat ro,noatime 0 0\n"
            )

            # Re-importing identical exported prefs is a zero-transaction no-op,
            # even when an unmounted slot (sdb1) contains a stale symlink.
            shutil.rmtree(vol2)
            vol2.symlink_to(root / "dangling-slot")
            p_noop, r_noop = self._call_api(api_bin, set_sess, snap2, "import", "prefs", env=env_wl)
            vol2.unlink()
            self.assertEqual(p_noop.returncode, 0, (r_noop, p_noop.stderr))
            self.assertEqual(r_noop["revision"], snap2)

            # Multi-toggle import: changes touch 2->1 (NVRAM absent->disable), warning 0->1,
            # source-order 1->0, menu-loop 1->0, service.pandora 0->1 in one transaction!
            (vol / "open-connect.prefs").write_text(
                "OCPREFS1\ntouch=1\nwarning=1\nsource-order=0\nmenu-loop=0\nservice.pandora=1\n"
            )
            p_im, r_im = self._call_api(api_bin, set_sess, snap2, "import", "prefs", env=env_wl)
            self.assertEqual(p_im.returncode, 0, (r_im, p_im.stderr))
            self.assertTrue(r_im["ok"] and r_im["revision"] != snap2)
            self.assertEqual(r_im["touch"], 1)
            self.assertEqual(r_im["warning"], 1)
            self.assertEqual(r_im["sourceOrder"], 0)
            self.assertEqual(r_im["menuLoop"], 0)
            self.assertEqual(r_im["holdScroll"], 1)
            self.assertEqual(
                (root / "sys/class/nvram/nv-config/keys/lvds_speed_restriction")
                .read_text()
                .strip(),
                "disable",
            )
            snap3 = r_im["revision"]
            self.assertEqual(
                subprocess.run(
                    [str(bs_bin), "audit", str(root), snap3], env=env_wl, capture_output=True
                ).returncode,
                0,
            )

            # Round-trip import of original exported file restores exact original state + NVRAM!
            (vol / "open-connect.prefs").write_text(exported)
            p_rt, r_rt = self._call_api(api_bin, set_sess, snap3, "import", "prefs", env=env_wl)
            self.assertEqual(p_rt.returncode, 0, (r_rt, p_rt.stderr))
            self.assertEqual(r_rt["touch"], 2)
            self.assertEqual(r_rt["warning"], 0)
            self.assertEqual(r_rt["sourceOrder"], 1)
            self.assertEqual(r_rt["menuLoop"], 1)
            self.assertIs(r_rt["wirelessFactory"], False)
            self.assertFalse(
                (root / "sys/class/nvram/nv-config/keys/lvds_speed_restriction").exists()
            )
            snap4 = r_rt["revision"]
            self.assertEqual(r_rt["preferWireless"], 1)
            self.assertIn(
                "/tmp/open-connect/feature/usbmgr.so",
                (data / "snapshots" / snap4 / "sm-wcp.conf").read_text(),
            )

            # Settings import|prefs changing ONLY prefer-wireless (1 -> 0 -> 1) must regenerate
            # SM profiles (need_sm + oc_seal_publish) and pass boot-select audit.
            (vol / "open-connect.prefs").write_text("OCPREFS1\nprefer-wireless=0\n")
            p_pw_im0, r_pw_im0 = self._call_api(
                api_bin, set_sess, snap4, "import", "prefs", env=env_wl
            )
            self.assertEqual(p_pw_im0.returncode, 0, (r_pw_im0, p_pw_im0.stderr))
            self.assertEqual(r_pw_im0["preferWireless"], 0)
            self.assertNotEqual(r_pw_im0["revision"], snap4)
            snap4_pw0 = r_pw_im0["revision"]
            self.assertNotIn(
                "/tmp/open-connect/feature/usbmgr.so",
                (data / "snapshots" / snap4_pw0 / "sm-wcp.conf").read_text(),
            )
            self.assertEqual(
                subprocess.run(
                    [str(bs_bin), "audit", str(root), snap4_pw0], env=env_wl, capture_output=True
                ).returncode,
                0,
            )
            (vol / "open-connect.prefs").write_text("OCPREFS1\nprefer-wireless=2\n")
            p_pw_im2, r_pw_im2 = self._call_api(
                api_bin, set_sess, snap4_pw0, "import", "prefs", env=env_wl
            )
            self.assertEqual(p_pw_im2.returncode, 0, (r_pw_im2, p_pw_im2.stderr))
            self.assertEqual(r_pw_im2["preferWireless"], 2)
            snap4_pw2 = r_pw_im2["revision"]
            self.assertIn(
                "/tmp/open-connect/feature/usbmgr.so",
                (data / "snapshots" / snap4_pw2 / "sm-normal.conf").read_text(),
            )
            # Exporting prefs while mode=2 writes prefer-wireless=2 cleanly;
            # importing out-of-range prefer-wireless=3 is refused without mutating state.
            p_exp2, r_exp2 = self._call_api(
                api_bin, set_sess, snap4_pw2, "export", "prefs", env=env_wl
            )
            self.assertEqual(p_exp2.returncode, 0, (r_exp2, p_exp2.stderr))
            self.assertIn("prefer-wireless=2\n", (vol / "open-connect.prefs").read_text())
            (vol / "open-connect.prefs").write_text("OCPREFS1\nprefer-wireless=3\n")
            p_im3, r_im3 = self._call_api(
                api_bin, set_sess, snap4_pw2, "import", "prefs", env=env_wl
            )
            self.assertNotEqual(p_im3.returncode, 0, (r_im3, p_im3.stderr))
            self.assertEqual(
                self._call_api(api_bin, set_sess, snap4_pw2, "status", env=env_wl)[1][
                    "preferWireless"
                ],
                2,
            )
            (vol / "open-connect.prefs").write_text("OCPREFS1\nprefer-wireless=1\n")
            p_pw_im1, r_pw_im1 = self._call_api(
                api_bin, set_sess, snap4_pw2, "import", "prefs", env=env_wl
            )
            self.assertEqual(p_pw_im1.returncode, 0, (r_pw_im1, p_pw_im1.stderr))
            self.assertEqual(r_pw_im1["preferWireless"], 1)
            snap4_pw1 = r_pw_im1["revision"]

            # Settings import|prefs swapping hud-nav and prefer-wireless (1/1 -> 0/1 -> 1/0 -> 0/1 -> 1/1)
            # catches any transposed old_hn/old_pw argument in oc_handle_import_prefs().
            cur_rev = snap4_pw1
            for hn_val, pw_val in ((0, 1), (1, 0), (0, 1), (1, 1)):
                (vol / "open-connect.prefs").write_text(
                    f"OCPREFS1\nhud-nav={hn_val}\nprefer-wireless={pw_val}\n"
                )
                p_sw, r_sw = self._call_api(
                    api_bin, set_sess, cur_rev, "import", "prefs", env=env_wl
                )
                self.assertEqual(p_sw.returncode, 0, (hn_val, pw_val, r_sw, p_sw.stderr))
                self.assertEqual(r_sw["hudNav"], hn_val)
                self.assertEqual(r_sw["preferWireless"], pw_val)
                self.assertNotEqual(r_sw["revision"], cur_rev)
                cur_rev = r_sw["revision"]
                self.assertEqual(
                    subprocess.run(
                        [str(bs_bin), "audit", str(root), cur_rev],
                        env=env_wl,
                        capture_output=True,
                    ).returncode,
                    0,
                )
            r_pw_im1 = r_sw
            snap4 = r_pw_im1["revision"]

            # Settings import|prefs changing ONLY aa-density (0 -> 1 -> 2 -> 0) must pass
            # oc_seal_publish & boot-select audit, export aa-density first after OCPREFS1,
            # reject out-of-range values (3, 120), and leave mmui.xml & vui-plugins.list untouched.
            mmui_before = (data / "snapshots" / snap4 / "mmui.xml").read_bytes()
            vui_before = (data / "snapshots" / snap4 / "vui-plugins.list").read_bytes()
            for aad_val in (1, 2):
                (vol / "open-connect.prefs").write_text(f"OCPREFS1\naa-density={aad_val}\n")
                p_ad, r_ad = self._call_api(api_bin, set_sess, snap4, "import", "prefs", env=env_wl)
                self.assertEqual(p_ad.returncode, 0, (aad_val, r_ad, p_ad.stderr))
                self.assertEqual(r_ad["aaDensity"], aad_val)
                self.assertNotEqual(r_ad["revision"], snap4)
                snap4 = r_ad["revision"]
                self.assertEqual(
                    (data / "snapshots" / snap4 / "mmui.xml").read_bytes(), mmui_before
                )
                self.assertEqual(
                    (data / "snapshots" / snap4 / "vui-plugins.list").read_bytes(), vui_before
                )
                self.assertEqual(
                    subprocess.run(
                        [str(bs_bin), "audit", str(root), snap4],
                        env=env_wl,
                        capture_output=True,
                    ).returncode,
                    0,
                )
            p_exp_ad, r_exp_ad = self._call_api(
                api_bin, set_sess, snap4, "export", "prefs", env=env_wl
            )
            self.assertEqual(p_exp_ad.returncode, 0, (r_exp_ad, p_exp_ad.stderr))
            self.assertTrue(
                (vol / "open-connect.prefs").read_text().startswith("OCPREFS1\naa-density=2\n")
            )
            for bad_ad in ("3", "120"):
                (vol / "open-connect.prefs").write_text(f"OCPREFS1\naa-density={bad_ad}\n")
                p_bad_ad, r_bad_ad = self._call_api(
                    api_bin, set_sess, snap4, "import", "prefs", env=env_wl
                )
                self.assertNotEqual(p_bad_ad.returncode, 0, (bad_ad, r_bad_ad, p_bad_ad.stderr))
            (vol / "open-connect.prefs").write_text("OCPREFS1\naa-density=0\n")
            p_ad0, r_ad0 = self._call_api(api_bin, set_sess, snap4, "import", "prefs", env=env_wl)
            self.assertEqual(p_ad0.returncode, 0, (r_ad0, p_ad0.stderr))
            self.assertEqual(r_ad0["aaDensity"], 0)
            snap4 = r_ad0["revision"]
            self.assertEqual((data / "snapshots" / snap4 / "mmui.xml").read_bytes(), mmui_before)
            self.assertEqual(
                (data / "snapshots" / snap4 / "vui-plugins.list").read_bytes(), vui_before
            )
            self.assertIn(
                "/tmp/open-connect/feature/usbmgr.so",
                (data / "snapshots" / snap4 / "sm-wcp.conf").read_text(),
            )
            self.assertEqual(
                subprocess.run(
                    [str(bs_bin), "audit", str(root), snap4], env=env_wl, capture_output=True
                ).returncode,
                0,
            )

            # Settings import|prefs: wireless=0->1 must refuse when fw==0 (factory enabled) or fw==2 (unavailable)
            (vol / "open-connect.prefs").write_text("OCPREFS1\nwireless=0\nbase=0\n")
            p_w0, r_w0 = self._call_api(api_bin, set_sess, snap4, "import", "prefs", env=env_wl)
            self.assertEqual(p_w0.returncode, 0, (r_w0, p_w0.stderr))
            snap5 = r_w0["revision"]
            _, r_st_fw = self._call_api(
                api_bin, set_sess, "-", "status", "settings", env=env_fw_enabled
            )
            self.assertIs(r_st_fw["wirelessFactory"], True)
            (vol / "open-connect.prefs").write_text("OCPREFS1\nwireless=1\n")
            p_fw_im, r_fw_im = self._call_api(
                api_bin, set_sess, snap5, "import", "prefs", env=env_fw_enabled
            )
            self.assertNotEqual(p_fw_im.returncode, 0)
            self.assertEqual(r_fw_im["error"], "wireless_factory_enabled")

            # Blocker 2 regression: touch=2, base=0 with drifted touch pin -> simultaneous import of
            # touch=1 + base=1 triggers the touch=2->1 fallback and MUST validate active pins on
            # after_id (non-empty vui-plugins.list), NOT stale snap5 (empty vui-plugins.list)!
            dev_svc = root / "jci/devices/svc-com-jci-cpp-devices.so"
            saved_dev_svc = dev_svc.read_bytes()
            dev_svc.write_bytes(b"drifted devices svc\n")
            (vol / "open-connect.prefs").write_text("OCPREFS1\ntouch=1\nbase=1\n")
            p_fb, r_fb = self._call_api(api_bin, set_sess, snap5, "import", "prefs", env=env_wl)
            dev_svc.write_bytes(saved_dev_svc)
            self.assertEqual(p_fb.returncode, 0, (r_fb, p_fb.stderr))
            self.assertEqual(r_fb["touch"], 1)
            self.assertEqual(r_fb["base"], 1)
            self.assertEqual(
                (root / "sys/class/nvram/nv-config/keys/lvds_speed_restriction")
                .read_text()
                .strip(),
                "disable",
            )
            snap6 = r_fb["revision"]

            # P1-2 regression: direct set|wireless|0|1 enforces oc_factory_wireless() (fw==0),
            # while unchanged wireless=1 and wireless=1->0 are NEVER blocked even under fw==0!
            p_fw_set, r_fw_set = self._call_api(
                api_bin, set_sess, snap6, "set", "wireless", "0", "1", env=env_fw_enabled
            )
            self.assertNotEqual(p_fw_set.returncode, 0)
            self.assertEqual(r_fw_set["error"], "wireless_factory_enabled")

            p_w1_on, r_w1_on = self._call_api(
                api_bin, set_sess, snap6, "set", "wireless", "0", "1", env=env_wl
            )
            self.assertEqual(p_w1_on.returncode, 0, (r_w1_on, p_w1_on.stderr))
            snap7 = r_w1_on["revision"]
            p_w1_keep, r_w1_keep = self._call_api(
                api_bin, set_sess, snap7, "set", "warning", "0", "1", env=env_fw_enabled
            )
            self.assertEqual(p_w1_keep.returncode, 0, (r_w1_keep, p_w1_keep.stderr))
            snap8 = r_w1_keep["revision"]
            p_w1_off, r_w1_off = self._call_api(
                api_bin, set_sess, snap8, "set", "wireless", "1", "0", env=env_fw_enabled
            )
            self.assertEqual(p_w1_off.returncode, 0, (r_w1_off, p_w1_off.stderr))
            self.assertEqual(r_w1_off["wireless"], 0)
            snap9 = r_w1_off["revision"]

            # Settings import|prefs & set|wireless: wireless=0->1 refuses with wireless_unavailable when board.sh fails check (fw==2)
            (vol / "open-connect.prefs").write_text("OCPREFS1\nwireless=1\n")
            board_sh.write_bytes(b"#!/bin/sh\n# tampered\nexit 1\n")
            p_fu_im, r_fu_im = self._call_api(
                api_bin, set_sess, snap9, "import", "prefs", env=env_fw_unavail
            )
            p_fu_set, r_fu_set = self._call_api(
                api_bin, set_sess, snap9, "set", "wireless", "0", "1", env=env_fw_unavail
            )
            board_sh.write_bytes(saved_board_sh)
            self.assertNotEqual(p_fu_im.returncode, 0)
            self.assertEqual(r_fu_im["error"], "wireless_unavailable")
            self.assertNotEqual(p_fu_set.returncode, 0)
            self.assertEqual(r_fu_set["error"], "wireless_unavailable")

            # P2-1 regression: atomic export leaves no .tmp sibling behind
            self.assertFalse((vol / "open-connect.prefs.tmp").exists())

            # Fail-closed export_prefs: an unreadable/symlinked mounted vfat slot must refuse
            # with export_failed rather than silently falling through to a second vfat volume.
            vol2 = root / "tmp/mnt/sdb1"
            vol2.mkdir(parents=True, exist_ok=True)
            saved_mounts = (root / "proc/self/mounts").read_text()
            shutil.rmtree(vol)
            vol.symlink_to(vol2)
            (root / "proc/self/mounts").write_text(
                saved_mounts + "/dev/sdb1 /tmp/mnt/sdb1 vfat rw,fmask=0022 0 0\n"
            )
            p_bad_ex, r_bad_ex = self._call_api(
                api_bin, set_sess, snap9, "export", "prefs", env=env_wl
            )
            vol.unlink()
            vol.mkdir()
            (root / "proc/self/mounts").write_text(saved_mounts)
            self.assertNotEqual(p_bad_ex.returncode, 0)
            self.assertEqual(r_bad_ex["error"], "export_failed")
            self.assertFalse((vol2 / "open-connect.prefs").exists())

    def test_usb_diagnostic_logs_auto_capture_285(self):
        """Issue #285: automatic trigger-gated USB diagnostic capture (OCDIAG1) and rotation."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            ram, data, usb_sess, env = self._build_fixture(root)
            api_bin = usb_sess / "api"
            inst_bin = usb_sess / "install"

            # Fresh install so we have a real active record, snapshot, and package.
            p_in, r_in = self._call_api(api_bin, usb_sess, "-", "install", env=env)
            self.assertEqual(p_in.returncode, 0, (r_in, p_in.stderr))
            rec = (data / "record").read_text().strip().split("|")
            nonce, pkg, snap = rec[2], rec[3], rec[5]

            (ram / "selected").write_text(snap + "\n")
            (ram / "selected").chmod(0o600)
            token = "f" * 32
            (ram / "token").write_text(token + "\n")
            (ram / "token").chmod(0o600)
            (ram / "startup-times").write_text("hook_entry|6.12\ngate_released|6.25\n")
            (ram / "feature").mkdir(mode=0o700)
            (ram / "feature/wireless-applied").write_text("1\n")
            (ram / "feature/carplay.xml").write_text("<carplay><width>1024</width></carplay>\n")
            # Simulate Mazda sysfs NVRAM key with a trailing NUL byte (Neon Round 1 #2).
            nv_key = root / "sys/class/nvram/nv-config/keys/lvds_speed_restriction"
            nv_key.write_bytes(b"disable\n\x00")

            vol = root / "tmp/mnt/sda1"
            vol.mkdir(parents=True, exist_ok=True)
            base_mounts = (root / "proc/self/mounts").read_text()
            mounts_p = root / "proc/self/mounts"
            mounts_p.write_text(base_mounts + "/dev/sda1 /tmp/mnt/sda1 vfat ro,noatime 0 0\n")

            def run_diag(reason: str, stdin_text: str = "") -> subprocess.CompletedProcess[str]:
                return subprocess.run(
                    [str(inst_bin), "--write-diag", reason],
                    input=stdin_text,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )

            # 1) Without open-connect-log trigger -> fail-fast no-op BEFORE RW remount.
            os.utime(mounts_p, (1, 1))
            r_no = run_diag("boot", "body\n")
            self.assertNotEqual(r_no.returncode, 0)
            self.assertEqual(mounts_p.stat().st_mtime_ns, 1_000_000_000)
            self.assertFalse((vol / "open-connect-diagnostics.txt").exists())

            # 2) Symlink open-connect-log trigger -> refused BEFORE RW remount.
            outside = root / "tmp/mnt/outside"
            outside.write_text("keep\n")
            (vol / "open-connect-log").symlink_to(outside)
            os.utime(mounts_p, (1, 1))
            r_sym_tr = run_diag("boot", "body\n")
            self.assertNotEqual(r_sym_tr.returncode, 0)
            self.assertEqual(mounts_p.stat().st_mtime_ns, 1_000_000_000)
            (vol / "open-connect-log").unlink()

            # 3) Regular open-connect-log on RO VFAT (even alongside a second non-trigger USB volume)
            #    writes sanitized OCDIAG1, redacts both ':' and '-' MACs, strips ctrl chars, restores RO.
            vol2 = root / "tmp/mnt/sdb1"
            vol2.mkdir(parents=True, exist_ok=True)
            mounts_p.write_text(
                base_mounts
                + "/dev/sda1 /tmp/mnt/sda1 vfat ro,noatime 0 0\n"
                + "/dev/sdb1 /tmp/mnt/sdb1 vfat ro,noatime 0 0\n"
            )
            (vol / "open-connect-log").write_text("")
            body = (
                "=== SYSTEM ===\n"
                "loadavg=1.23 0.98 0.77\n"
                "peer1 aa:bb:cc:dd:ee:ff peer2 de-ad-be-ef-01-23\x07\n"
                "uuid 12345678-1234-1234-1234-123456789abc\n"
            )
            r_ok = run_diag("boot", body)
            self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
            diag_p = vol / "open-connect-diagnostics.txt"
            self.assertTrue(diag_p.is_file() and not diag_p.is_symlink())
            self.assertFalse((vol / "open-connect-diagnostics.txt.tmp").exists())
            self.assertIn("/tmp/mnt/sda1 vfat ro,noatime", mounts_p.read_text())

            text = diag_p.read_text()
            self.assertIn("=== OPEN CONNECT DIAGNOSTICS (OCDIAG1) ===\n", text)
            self.assertIn("reason=boot\n", text)
            self.assertIn("selected=1\n", text)
            self.assertIn(f"package={pkg}\n", text)
            self.assertIn(
                "record=phase:active budget:3 acc_off:- last_boot:- notice:installed\n", text
            )
            self.assertIn("nvram=disable\n", text)
            self.assertIn("ring_slot=0\n", text)
            self.assertIn("ring_seq=0\n", text)
            self.assertIn("wireless_applied=1\n", text)
            self.assertIn("hook_entry|6.12\n", text)
            self.assertIn("<carplay><width>1024</width></carplay>\n", text)
            self.assertIn("peer1 XX:XX:XX:XX:XX:XX peer2 XX-XX-XX-XX-XX-XX\n", text)
            self.assertIn("uuid 12345678-1234-1234-1234-123456789abc\n", text)
            self.assertNotIn("\x07", text)
            self.assertNotIn(nonce, text)
            self.assertNotIn(token, text)
            self.assertNotIn("aa:bb:cc:dd:ee:ff", text)
            self.assertNotIn("de-ad-be-ef-01-23", text)
            for absent_hdr in (
                "--- touch_aa_diag ---",
                "--- usbmgr_diag ---",
                "--- aa_wireless_diag ---",
                "--- devmgr_status ---",
            ):
                self.assertNotIn(absent_hdr, text)

            # 4) OC_STOCK fallback (ram/selected absent, budget=0, NVRAM absent) still captures!
            #    acc_off writes ONLY to open-connect-logs/diag-001.txt (no root double-write).
            (ram / "selected").unlink()
            nv_key.unlink()
            rec[9] = "0"
            (data / "record").write_text("|".join(rec) + "\n")
            r_fb = run_diag("acc_off", "fallback-body\n")
            self.assertEqual(r_fb.returncode, 0, r_fb.stderr)
            # Root open-connect-diagnostics.txt MUST remain untouched (still initial boot).
            self.assertEqual(diag_p.read_text(), text)
            # Previous boot capture preserved in open-connect-logs/diag-000.txt AND pinned boot.txt!
            log_dir = vol / "open-connect-logs"
            self.assertTrue(log_dir.is_dir() and not log_dir.is_symlink())
            self.assertIn("reason=boot\n", (log_dir / "diag-000.txt").read_text())
            self.assertIn("reason=boot\n", (log_dir / "boot.txt").read_text())
            fb_text = (log_dir / "diag-001.txt").read_text()
            self.assertIn("reason=acc_off\n", fb_text)
            self.assertIn("selected=0\n", fb_text)
            self.assertIn("budget:0", fb_text)
            self.assertIn("nvram=absent\n", fb_text)
            self.assertIn("ring_slot=1\n", fb_text)
            self.assertIn("ring_seq=1\n", fb_text)
            self.assertIn("fallback-body\n", fb_text)
            self.assertEqual((log_dir / "index.txt").read_text(), "2 2\n")
            # Neither normal boot (selected=1) nor acc_off (selected=0) pins fallback-boot.txt.
            self.assertFalse((log_dir / "fallback-boot.txt").exists())
            self.assertEqual(list(log_dir.glob("manual-*.txt")), [])

            # 4b) Fallback boot (reason=boot && selected=0) pins open-connect-logs/fallback-boot.txt,
            #     does NOT clobber existing root open-connect-diagnostics.txt, and a subsequent
            #     normal boot (selected=1) updates boot.txt without overwriting fallback-boot.txt!
            r_fb_boot = run_diag("boot", "budget0-fallback-boot\n")
            self.assertEqual(r_fb_boot.returncode, 0, r_fb_boot.stderr)
            self.assertEqual(diag_p.read_text(), text)
            fb_boot_p = log_dir / "fallback-boot.txt"
            self.assertTrue(fb_boot_p.is_file() and not fb_boot_p.is_symlink())
            self.assertFalse((log_dir / "fallback-boot.tmp").exists())
            fb_boot_text = fb_boot_p.read_text()
            self.assertIn("reason=boot\n", fb_boot_text)
            self.assertIn("selected=0\n", fb_boot_text)
            self.assertIn("budget:0", fb_boot_text)
            self.assertIn("ring_slot=2\n", fb_boot_text)
            self.assertIn("ring_seq=2\n", fb_boot_text)
            self.assertIn("budget0-fallback-boot\n", fb_boot_text)
            self.assertEqual((log_dir / "boot.txt").read_text(), fb_boot_text)
            self.assertEqual((log_dir / "index.txt").read_text(), "3 3\n")

            # Subsequent normal boot (selected=1) overwrites boot.txt, preserves fallback-boot.txt.
            (ram / "selected").write_text(snap + "\n")
            (ram / "selected").chmod(0o600)
            r_norm_boot = run_diag("boot", "recovered-normal-boot\n")
            self.assertEqual(r_norm_boot.returncode, 0, r_norm_boot.stderr)
            norm_boot_text = (log_dir / "boot.txt").read_text()
            self.assertIn("selected=1\n", norm_boot_text)
            self.assertIn("recovered-normal-boot\n", norm_boot_text)
            self.assertIn("ring_slot=3\n", norm_boot_text)
            self.assertIn("ring_seq=3\n", norm_boot_text)
            self.assertEqual(fb_boot_p.read_text(), fb_boot_text)
            self.assertEqual((log_dir / "index.txt").read_text(), "4 4\n")

            # Tight-space failure while pinning fallback-boot.txt cleans up .tmp, preserves prior
            # fallback-boot.txt, and never corrupts the main ring or index.txt.
            (ram / "selected").unlink()
            r_fb_nospace = subprocess.run(
                [str(inst_bin), "--write-diag", "boot"],
                input="fallback-nospace-body\n",
                env={**env, "OC_HOST_DIAG_WRITE_FAIL": "fallback-boot.txt"},
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(r_fb_nospace.returncode, 0, r_fb_nospace.stderr)
            self.assertFalse((log_dir / "fallback-boot.tmp").exists())
            self.assertEqual(fb_boot_p.read_text(), fb_boot_text)
            self.assertIn("fallback-nospace-body\n", (log_dir / "diag-004.txt").read_text())
            self.assertIn("fallback-nospace-body\n", (log_dir / "boot.txt").read_text())
            self.assertEqual((log_dir / "index.txt").read_text(), "5 5\n")
            self.assertIn("/tmp/mnt/sda1 vfat ro,noatime", mounts_p.read_text())

            # Symlinked fallback-boot.txt on fallback boot refused BEFORE RW remount.
            fb_boot_p.unlink()
            fb_boot_p.symlink_to(outside)
            os.utime(mounts_p, (1, 1))
            r_sym_fb = run_diag("boot", "nope-fb\n")
            self.assertNotEqual(r_sym_fb.returncode, 0)
            self.assertEqual(mounts_p.stat().st_mtime_ns, 1_000_000_000)
            self.assertEqual(outside.read_text(), "keep\n")
            fb_boot_p.unlink()

            # Symlinked fallback-boot.tmp on fallback boot refused BEFORE RW remount.
            fb_tmp_p = log_dir / "fallback-boot.tmp"
            fb_tmp_p.symlink_to(outside)
            os.utime(mounts_p, (1, 1))
            r_sym_fb_tmp = run_diag("boot", "nope-fb-tmp\n")
            self.assertNotEqual(r_sym_fb_tmp.returncode, 0)
            self.assertEqual(mounts_p.stat().st_mtime_ns, 1_000_000_000)
            self.assertEqual(outside.read_text(), "keep\n")
            fb_tmp_p.unlink()

            # 5) 720-slot (12 h) indexed ring upgrades legacy single-int index.txt -> dual-int,
            #    wraps cleanly 718 -> 719 -> 000 with monotonic ring_seq, while preserving boot.txt.
            (log_dir / "index.txt").write_text("718\n")
            for seq_idx, expect_slot, expect_ring_slot, expect_ring_seq in (
                (0, "diag-718.txt", 718, 718),
                (1, "diag-719.txt", 719, 719),
                (2, "diag-000.txt", 0, 720),
            ):
                r_rot = run_diag("periodic", f"seq={seq_idx}\n")
                self.assertEqual(r_rot.returncode, 0, r_rot.stderr)
                slot_text = (log_dir / expect_slot).read_text()
                self.assertIn(f"seq={seq_idx}\n", slot_text)
                self.assertIn(f"ring_slot={expect_ring_slot}\n", slot_text)
                self.assertIn(f"ring_seq={expect_ring_seq}\n", slot_text)
            # Periodic ticks MUST NOT double-write or overwrite root open-connect-diagnostics.txt.
            self.assertEqual(diag_p.read_text(), text)
            self.assertNotIn("seq=2\n", diag_p.read_text())
            self.assertEqual((log_dir / "index.txt").read_text(), "1 721\n")
            self.assertFalse((log_dir / "diag-720.txt").exists())
            self.assertIn("reason=boot\n", (log_dir / "boot.txt").read_text())

            # 6) Symlink on target ring slot, index.txt, boot.txt, or open-connect-logs refused
            #    BEFORE RW remount.
            next_slot = log_dir / "diag-001.txt"
            next_slot.unlink()
            next_slot.symlink_to(outside)
            os.utime(mounts_p, (1, 1))
            r_sym_slot = run_diag("periodic", "nope\n")
            self.assertNotEqual(r_sym_slot.returncode, 0)
            self.assertEqual(mounts_p.stat().st_mtime_ns, 1_000_000_000)
            self.assertEqual(outside.read_text(), "keep\n")
            next_slot.unlink()

            boot_p = log_dir / "boot.txt"
            boot_p.unlink()
            boot_p.symlink_to(outside)
            os.utime(mounts_p, (1, 1))
            r_sym_boot = run_diag("boot", "nope-boot\n")
            self.assertNotEqual(r_sym_boot.returncode, 0)
            self.assertEqual(mounts_p.stat().st_mtime_ns, 1_000_000_000)
            self.assertEqual(outside.read_text(), "keep\n")
            boot_p.unlink()

            idx_p = log_dir / "index.txt"
            idx_p.unlink()
            idx_p.symlink_to(outside)
            os.utime(mounts_p, (1, 1))
            r_sym_idx = run_diag("periodic", "nope-idx\n")
            self.assertNotEqual(r_sym_idx.returncode, 0)
            self.assertEqual(mounts_p.stat().st_mtime_ns, 1_000_000_000)
            self.assertEqual(outside.read_text(), "keep\n")
            idx_p.unlink()

            # UINT64_MAX sequence number saturates without wraparound while slot advances.
            idx_p.write_text("5 18446744073709551615\n")
            r_sat = run_diag("periodic", "u64max=1\n")
            self.assertEqual(r_sat.returncode, 0, r_sat.stderr)
            slot5_text = (log_dir / "diag-005.txt").read_text()
            self.assertIn("u64max=1\n", slot5_text)
            self.assertIn("ring_slot=5\n", slot5_text)
            self.assertIn("ring_seq=18446744073709551615\n", slot5_text)
            self.assertEqual(idx_p.read_text(), "6 18446744073709551615\n")

            # Corrupt / out-of-range / overflow / malformed dual-int index.txt falls back safely to slot 0, seq 0.
            for bad_idx_val, marker in (
                ("999\n", "oor=1"),
                ("not-a-number\n", "badidx=1"),
                ("5 bad\n", "badseq=1"),
                ("5 10 extra\n", "extra=1"),
                ("5 18446744073709551616\n", "u64ovf=1"),
            ):
                with self.subTest(bad_idx=bad_idx_val.strip()):
                    idx_p.write_text(bad_idx_val)
                    r_bad_idx = run_diag("periodic", f"{marker}\n")
                    self.assertEqual(r_bad_idx.returncode, 0, r_bad_idx.stderr)
                    slot0_text = (log_dir / "diag-000.txt").read_text()
                    self.assertIn(f"{marker}\n", slot0_text)
                    self.assertIn("ring_slot=0\n", slot0_text)
                    self.assertIn("ring_seq=0\n", slot0_text)
                    self.assertEqual(idx_p.read_text(), "1 1\n")

            # Symlinked open-connect-logs directory refused BEFORE RW remount.
            saved_dir = vol / "open-connect-logs-saved"
            log_dir.rename(saved_dir)
            log_dir.symlink_to(outside)
            os.utime(mounts_p, (1, 1))
            r_sym_dir = run_diag("periodic", "nope-dir\n")
            self.assertNotEqual(r_sym_dir.returncode, 0)
            self.assertEqual(mounts_p.stat().st_mtime_ns, 1_000_000_000)
            self.assertEqual(outside.read_text(), "keep\n")
            log_dir.unlink()
            saved_dir.rename(log_dir)

            # 7) Multiple volumes carrying open-connect-log -> refused cleanly.
            (vol2 / "open-connect-log").write_text("")
            r_dup = run_diag("periodic", "dup\n")
            self.assertNotEqual(r_dup.returncode, 0)
            (vol2 / "open-connect-log").unlink()

            # 8) Busy diag.lock returns cleanly after bounded retry without modifying USB.
            import signal
            import time

            with (ram / "diag.lock").open("r+b") as lf:
                fcntl.flock(lf.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                os.utime(mounts_p, (1, 1))
                r_busy = run_diag("periodic", "busy\n")
                self.assertNotEqual(r_busy.returncode, 0)
                self.assertEqual(mounts_p.stat().st_mtime_ns, 1_000_000_000)
                fcntl.flock(lf.fileno(), fcntl.LOCK_UN)

            # 8a) Pipe mode reads stdin BEFORE acquiring diag.lock, snapshots header AFTER
            #     stdin EOF (timestamp alignment), and retries transient diag.lock contention.
            (ram / "touch-cp.diag").write_text("mt=1 gen=1 pre_stdin=1\n")
            proc_pipe = subprocess.Popen(
                [str(inst_bin), "--write-diag", "periodic"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
                text=True,
            )
            assert proc_pipe.stdin is not None
            try:
                proc_pipe.stdin.write("part1\n")
                proc_pipe.stdin.flush()
                time.sleep(0.15)
                # While install is blocked reading stdin, diag.lock MUST NOT be held.
                with (ram / "diag.lock").open("r+b") as lf:
                    fcntl.flock(lf.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    try:
                        (ram / "touch-cp.diag").write_text("mt=1 gen=2 post_stdin=1\n")
                        proc_pipe.stdin.write("part2\n")
                        proc_pipe.stdin.close()
                        time.sleep(0.35)
                        # Must still be retrying diag.lock, not failing immediately.
                        self.assertIsNone(proc_pipe.poll())
                    finally:
                        fcntl.flock(lf.fileno(), fcntl.LOCK_UN)
                p_out, p_err = proc_pipe.communicate(timeout=5)
                self.assertEqual(proc_pipe.returncode, 0, (p_out, p_err))
            finally:
                if proc_pipe.poll() is None:
                    proc_pipe.kill()
                    proc_pipe.wait(timeout=5)
            pipe_text = (log_dir / "diag-001.txt").read_text()
            self.assertIn("part1\npart2\n", pipe_text)
            self.assertIn("mt=1 gen=2 post_stdin=1\n", pipe_text)
            self.assertNotIn("pre_stdin=1", pipe_text)
            self.assertNotIn("[TRUNCATED]", pipe_text)
            self.assertEqual(diag_p.read_text(), text)
            self.assertIn("/tmp/mnt/sda1 vfat ro,noatime", mounts_p.read_text())

            # 8a2) SIGTERM before remount kills cleanly (USB stays ro); SIGTERM mid-write
            #      is blocked across remount,rw -> remount,ro so USB is never stranded rw,
            #      then symmetrically unblocked on exit (both normal and remount,rw error).
            os.utime(mounts_p, (1, 1))
            r_term_pre = subprocess.run(
                [str(inst_bin), "--write-diag", "periodic"],
                input="before-remount-body\n",
                env={**env, "OC_BOOT_TERM": "diag_before_remount"},
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(r_term_pre.returncode, -signal.SIGTERM)
            self.assertEqual(mounts_p.stat().st_mtime_ns, 1_000_000_000)
            self.assertNotIn("before-remount-body", (log_dir / "diag-002.txt").read_text())

            r_term_rw = subprocess.run(
                [str(inst_bin), "--write-diag", "periodic"],
                input="survived-term-body\n",
                env={**env, "OC_BOOT_TERM": "diag_rw"},
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(r_term_rw.returncode, -signal.SIGTERM)
            self.assertIn("/tmp/mnt/sda1 vfat ro,noatime", mounts_p.read_text())
            self.assertFalse((log_dir / "diag.tmp").exists())
            self.assertIn("survived-term-body\n", (log_dir / "diag-002.txt").read_text())

            # Error exit on remount,rw failure unblocks pending SIGTERM cleanly.
            os.utime(mounts_p, (1, 1))
            r_term_rw_fail = subprocess.run(
                [str(inst_bin), "--write-diag", "periodic"],
                input="remount-fail-body\n",
                env={
                    **env,
                    "OC_HOST_USB_REMOUNT_FAIL": "1",
                    "OC_BOOT_TERM": "diag_remount_rw_fail",
                },
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(r_term_rw_fail.returncode, -signal.SIGTERM)
            self.assertEqual(mounts_p.stat().st_mtime_ns, 1_000_000_000)
            self.assertIn("/tmp/mnt/sda1 vfat ro,noatime", mounts_p.read_text())
            self.assertNotIn("remount-fail-body", (log_dir / "diag-003.txt").read_text())

            # Late-failing remount,rw (flipped mount rw before returning failure) still
            # remounts back to ro on cleanup before unblocking pending signals.
            r_rw_late = subprocess.run(
                [str(inst_bin), "--write-diag", "periodic"],
                input="rw-late-body\n",
                env={**env, "OC_HOST_USB_REMOUNT_FAIL": "rw_late"},
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertNotEqual(r_rw_late.returncode, 0)
            self.assertIn("/tmp/mnt/sda1 vfat ro,noatime", mounts_p.read_text())
            self.assertNotIn("rw-late-body", (log_dir / "diag-003.txt").read_text())

            r_rw_late_term = subprocess.run(
                [str(inst_bin), "--write-diag", "periodic"],
                input="rw-late-term-body\n",
                env={
                    **env,
                    "OC_HOST_USB_REMOUNT_FAIL": "rw_late",
                    "OC_BOOT_TERM": "diag_remount_rw_fail",
                },
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(r_rw_late_term.returncode, -signal.SIGTERM)
            self.assertIn("/tmp/mnt/sda1 vfat ro,noatime", mounts_p.read_text())
            self.assertNotIn("rw-late-term-body", (log_dir / "diag-003.txt").read_text())

            # 8a3) Hitting the 128 KiB oc_diag_out cap (either raw stdin > 128 KiB or
            #      header + stdin > 128 KiB) appends an explicit [TRUNCATED] marker.
            for idx_big, big_len in enumerate((140_000, 130_500), start=3):
                with self.subTest(big_len=big_len):
                    r_big = run_diag("periodic", ("X" * 99 + "\n") * (big_len // 100))
                    self.assertEqual(r_big.returncode, 0, r_big.stderr)
                    raw_bytes = (log_dir / f"diag-{idx_big:03d}.txt").read_bytes()
                    self.assertLessEqual(len(raw_bytes), 131072)
                    big_text = raw_bytes.decode()
                    self.assertTrue(
                        big_text.startswith("=== OPEN CONNECT DIAGNOSTICS (OCDIAG1) ===\n")
                    )
                    self.assertTrue(big_text.endswith("\n[TRUNCATED]\n"))

            # Reset index.txt back to legacy single-int "1" before 8b expects diag-001.txt / "2 2\n".
            (log_dir / "index.txt").write_text("1\n")

            # 8b) Manual export (--write-diag manual) requires a single FAT32 USB drive
            #     without open-connect-log sentinel, refuses 0 or >1 drives with clear codes,
            #     and includes all .diag telemetry files and devmgr-status when present.
            (vol / "open-connect-log").unlink()
            hud_cp_line = (
                "en=1 reg_p=1 reg_m=1 open_ok=1 start_rc=1 pad=" + ("H" * 540) + " ts_ms=123456\n"
            )
            (ram / "hud-cp.diag").write_text(hud_cp_line)
            (ram / "hud-aa.diag").write_text("en=1 wrap=1 sess=1 vbs_ok=2\n")
            touch_cp_line = (
                "mt=1 gen=1 calls=42 sent=10 coal=32 rtt_max=18 pad="
                + ("T" * 540)
                + " vf=100 vpmax=12 ts_ms=123456\n"
            )
            (ram / "touch-cp.diag").write_text(touch_cp_line)
            (ram / "touch-aa.diag").write_text("en=1 down=5 up=5 move=40 cap=" + ("Z" * 600) + "\n")
            (ram / "usbmgr.diag").write_text("en=1 sup_cp=2 sup_aa=1 aoa_skip=1\n")
            (ram / "aa-wireless.diag").write_text(
                "state=active peer=11:22:33:44:55:66 tcp=5277 ok=1\n"
            )
            (ram / "devmgr-status").write_text(
                "status=ok reason=ok wireless=1 applied=1 step=done devmgr=ok bind_fail=none\n"
            )
            r_multi = run_diag("manual", "manual-body\n")
            self.assertNotEqual(r_multi.returncode, 0)
            self.assertEqual(r_multi.stdout.strip(), "multiple_usb_volumes")
            mounts_p.write_text(base_mounts)
            r_none = run_diag("manual", "manual-body\n")
            self.assertNotEqual(r_none.returncode, 0)
            self.assertEqual(r_none.stdout.strip(), "usb_not_found")
            mounts_p.write_text(base_mounts + "/dev/sda1 /tmp/mnt/sda1 vfat ro,noatime 0 0\n")
            r_man = run_diag("manual", "manual-body\n")
            self.assertEqual(r_man.returncode, 0, r_man.stderr)
            man_text = diag_p.read_text()
            self.assertIn("reason=manual\n", man_text)
            self.assertIn("ring_slot=1\n", man_text)
            self.assertIn("ring_seq=1\n", man_text)
            self.assertIn(f"--- hud_cp_diag ---\n{hud_cp_line}", man_text)
            self.assertIn("--- hud_aa_diag ---\nen=1 wrap=1 sess=1 vbs_ok=2\n", man_text)
            self.assertIn(f"--- touch_cp_diag ---\n{touch_cp_line}", man_text)
            self.assertIn("--- touch_aa_diag ---\nen=1 down=5 up=5 move=40 cap=", man_text)
            touch_aa_val = man_text.split("--- touch_aa_diag ---\n", 1)[1].split("\n--- ", 1)[0]
            self.assertEqual(len(touch_aa_val), 512)
            self.assertIn("--- usbmgr_diag ---\nen=1 sup_cp=2 sup_aa=1 aoa_skip=1\n", man_text)
            self.assertIn(
                "--- aa_wireless_diag ---\nstate=active peer=XX:XX:XX:XX:XX:XX tcp=5277 ok=1\n",
                man_text,
            )
            self.assertNotIn("11:22:33:44:55:66", man_text)
            self.assertIn(
                "--- devmgr_status ---\nstatus=ok reason=ok wireless=1 applied=1 step=done devmgr=ok bind_fail=none\n",
                man_text,
            )
            self.assertIn("manual-body\n", man_text)
            # Manual export also archives into open-connect-logs/, pins manual-001.txt,
            # and upgrades index.txt to dual-int.
            self.assertEqual((log_dir / "diag-001.txt").read_text(), man_text)
            self.assertEqual((log_dir / "manual-001.txt").read_text(), man_text)
            self.assertFalse((log_dir / "manual.tmp").exists())
            self.assertEqual((log_dir / "index.txt").read_text(), "2 2\n")

            # Symlinked manual-NNN.txt and manual.tmp are refused BEFORE RW remount.
            man2_p = log_dir / "manual-002.txt"
            man2_p.symlink_to(outside)
            os.utime(mounts_p, (1, 1))
            r_sym_man = run_diag("manual", "nope-man\n")
            self.assertNotEqual(r_sym_man.returncode, 0)
            self.assertEqual(mounts_p.stat().st_mtime_ns, 1_000_000_000)
            self.assertEqual(outside.read_text(), "keep\n")
            man2_p.unlink()

            man_tmp_p = log_dir / "manual.tmp"
            man_tmp_p.symlink_to(outside)
            os.utime(mounts_p, (1, 1))
            r_sym_man_tmp = run_diag("manual", "nope-man-tmp\n")
            self.assertNotEqual(r_sym_man_tmp.returncode, 0)
            self.assertEqual(mounts_p.stat().st_mtime_ns, 1_000_000_000)
            self.assertEqual(outside.read_text(), "keep\n")
            man_tmp_p.unlink()

            # Symlinked root open-connect-diagnostics.txt and .tmp are refused on manual
            # BEFORE RW remount.
            diag_saved = diag_p.read_text()
            diag_p.unlink()
            diag_p.symlink_to(outside)
            os.utime(mounts_p, (1, 1))
            r_sym_root = run_diag("manual", "nope-root\n")
            self.assertNotEqual(r_sym_root.returncode, 0)
            self.assertEqual(mounts_p.stat().st_mtime_ns, 1_000_000_000)
            self.assertEqual(outside.read_text(), "keep\n")
            diag_p.unlink()
            diag_p.write_text(diag_saved)

            diag_tmp_p = vol / "open-connect-diagnostics.txt.tmp"
            diag_tmp_p.symlink_to(outside)
            os.utime(mounts_p, (1, 1))
            r_sym_root_tmp = run_diag("manual", "nope-root-tmp\n")
            self.assertNotEqual(r_sym_root_tmp.returncode, 0)
            self.assertEqual(mounts_p.stat().st_mtime_ns, 1_000_000_000)
            self.assertEqual(outside.read_text(), "keep\n")
            diag_tmp_p.unlink()

            # Tight-space failure while pinning manual-002.txt is best-effort: cleans up
            # manual.tmp, still updates root open-connect-diagnostics.txt, diag-002.txt,
            # and index.txt, and restores RO cleanly.
            r_man_nospace = subprocess.run(
                [str(inst_bin), "--write-diag", "manual"],
                input="manual-nospace-body\n",
                env={**env, "OC_HOST_DIAG_WRITE_FAIL": "manual-002.txt"},
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(r_man_nospace.returncode, 0, r_man_nospace.stderr)
            self.assertFalse(man_tmp_p.exists())
            self.assertFalse(man2_p.exists())
            self.assertIn("manual-nospace-body\n", diag_p.read_text())
            self.assertIn("manual-nospace-body\n", (log_dir / "diag-002.txt").read_text())
            self.assertEqual((log_dir / "index.txt").read_text(), "3 3\n")
            self.assertIn("/tmp/mnt/sda1 vfat ro,noatime", mounts_p.read_text())

            # Symlinked devmgr-status and touch-aa.diag are omitted via oc_beneath without aborting export.
            outside_dm = root / "outside-devmgr-status"
            outside_taa = root / "outside-touch-aa"
            outside_dm.write_text("SYMLINK_DEVMGR_SECRET\n")
            outside_taa.write_text("SYMLINK_TOUCH_AA_SECRET\n")
            (ram / "devmgr-status").unlink()
            (ram / "touch-aa.diag").unlink()
            (ram / "devmgr-status").symlink_to(outside_dm)
            (ram / "touch-aa.diag").symlink_to(outside_taa)
            (ram / "hud-cp.diag").write_text("en=1 cap=" + ("C" * 900) + "\n")
            r_man_sym = run_diag("manual", "symlink-omit-body\n")
            self.assertEqual(r_man_sym.returncode, 0, r_man_sym.stderr)
            man_sym_text = diag_p.read_text()
            self.assertNotIn("--- devmgr_status ---", man_sym_text)
            self.assertNotIn("SYMLINK_DEVMGR_SECRET", man_sym_text)
            self.assertNotIn("--- touch_aa_diag ---", man_sym_text)
            self.assertNotIn("SYMLINK_TOUCH_AA_SECRET", man_sym_text)
            hcap_val = man_sym_text.split("--- hud_cp_diag ---\n", 1)[1].split("\n--- ", 1)[0]
            self.assertEqual(len(hcap_val), 768)
            self.assertIn("--- usbmgr_diag ---", man_sym_text)
            self.assertIn("symlink-omit-body\n", man_sym_text)
            self.assertEqual((log_dir / "manual-003.txt").read_text(), man_sym_text)
            (ram / "devmgr-status").unlink()
            (ram / "touch-aa.diag").unlink()
            (ram / "hud-cp.diag").write_text("en=1 reg_p=1 reg_m=1 open_ok=1 start_rc=1\n")

            # Dual-USB manual export tie-breaker in oc-compose.c:
            # With sda1 + sdb1 mounted, unique open-connect-log on sdb1 selects sdb1 (and leaves sda1 alone);
            # unique open-connect-log on sda1 selects sda1; both carrying it -> multiple_usb_volumes;
            # symlink open-connect-log -> multiple_usb_volumes.
            mounts_p.write_text(
                base_mounts
                + "/dev/sda1 /tmp/mnt/sda1 vfat ro,noatime 0 0\n"
                + "/dev/sdb1 /tmp/mnt/sdb1 vfat ro,noatime 0 0\n"
            )
            (vol2 / "open-connect-log").symlink_to(outside)
            r_sym_tb = run_diag("manual", "sym-tiebreak\n")
            self.assertNotEqual(r_sym_tb.returncode, 0)
            self.assertEqual(r_sym_tb.stdout.strip(), "multiple_usb_volumes")
            (vol2 / "open-connect-log").unlink()

            (vol2 / "open-connect-log").write_text("")
            r_tb_b = run_diag("manual", "tiebreak-sdb1\n")
            self.assertEqual(r_tb_b.returncode, 0, r_tb_b.stderr)
            self.assertIn("tiebreak-sdb1\n", (vol2 / "open-connect-diagnostics.txt").read_text())
            self.assertIn(
                "tiebreak-sdb1\n", (vol2 / "open-connect-logs/manual-000.txt").read_text()
            )
            self.assertEqual(diag_p.read_text(), man_sym_text)
            self.assertIn("/tmp/mnt/sdb1 vfat ro,noatime", mounts_p.read_text())

            (vol / "open-connect-log").write_text("")
            r_tb_both = run_diag("manual", "tiebreak-both\n")
            self.assertNotEqual(r_tb_both.returncode, 0)
            self.assertEqual(r_tb_both.stdout.strip(), "multiple_usb_volumes")
            (vol2 / "open-connect-log").unlink()

            r_tb_a = run_diag("manual", "tiebreak-sda1\n")
            self.assertEqual(r_tb_a.returncode, 0, r_tb_a.stderr)
            man_sda1_text = diag_p.read_text()
            self.assertIn("tiebreak-sda1\n", man_sda1_text)
            self.assertEqual((log_dir / "manual-004.txt").read_text(), man_sda1_text)

            # Subsequent periodic snapshot MUST NOT clobber root open-connect-diagnostics.txt
            # or pinned manual-004.txt.
            r_post_man_per = run_diag("periodic", "post-manual-periodic\n")
            self.assertEqual(r_post_man_per.returncode, 0, r_post_man_per.stderr)
            self.assertEqual(diag_p.read_text(), man_sda1_text)
            self.assertEqual((log_dir / "manual-004.txt").read_text(), man_sda1_text)
            self.assertIn("post-manual-periodic\n", (log_dir / "diag-005.txt").read_text())

            # 9) Actual session.sh reason=usb snippet (no stdin clobbering!) writes --diag-body output
            #    into the ring slot (without overwriting root open-connect-diagnostics.txt), and
            #    case-insensitive syslog filter drops OCUSB|<token>|start, token=, lowercase
            #    ssid=/psk=, SerialNumber, PhoneBook, GPS.
            import shlex
            import sys

            sess_src = (ROOT / "cmu/installer/session.sh").read_text()
            sess_work = root / "sess-work"
            sess_work.mkdir(mode=0o700)
            shutil.copyfile(inst_bin, sess_work / "install")
            (sess_work / "install").chmod(0o700)
            (sess_work / "session.sh").write_text(sess_src)
            (sess_work / "session.sh").chmod(0o700)
            shim_dir = root / "sess-tools"
            shim_dir.mkdir(mode=0o700)
            (shim_dir / "timeout").write_text(
                f"#!{sys.executable}\nimport os, sys\n"
                "a = sys.argv[1:]\n"
                "if len(a) >= 2 and a[0] == '-t': a = a[2:]\n"
                "os.execvp(a[0], a)\n"
            )
            (shim_dir / "timeout").chmod(0o700)
            s_start = sess_src.index('if test -x "$work/install"')
            s_end = sess_src.index("if post_restart; then exit 0; fi", s_start)
            usb_snip = sess_src[s_start:s_end].replace(
                "/tmp/mnt/$v/open-connect-log", f"{vol.parent}/$v/open-connect-log"
            )
            s_env = {**env, "PATH": str(shim_dir) + os.pathsep + env.get("PATH", "")}
            usb_slot = int((log_dir / "index.txt").read_text().split()[0])
            s_res = subprocess.run(
                ["sh", "-c", f"set -eu; work={shlex.quote(str(sess_work))}\n{usb_snip}"],
                env=s_env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(s_res.returncode, 0, s_res.stderr)
            usb_text = (log_dir / f"diag-{usb_slot:03d}.txt").read_text()
            self.assertIn("reason=usb\n", usb_text)
            self.assertIn("=== SYSTEM ===\n", usb_text)
            # Root open-connect-diagnostics.txt stays pinned to the manual export.
            self.assertEqual(diag_p.read_text(), man_sda1_text)

            # Execute the real session.sh --diag-body syslog, net_tcp, netstat_tcpext,
            # interrupts, d_state_procs, usb_role_mode, devmgr_debug redaction, dmesg redaction,
            # sysctl <unavailable>, iw_info SSID redaction, top_procs, and acc_off ping skip
            # against temporary fixtures (works on macOS where /proc and /usr/sbin/iw are absent).
            sample_log = root / "running.log"
            sample_log.write_text(
                "CMU_NATIVE_BYPASS QuickStart ok\n"
                "open-connect diag_mark reason=mark\n"
                "open-connect OCUSB|0123456789abcdef0123456789abcdef|start\n"
                "open-connect session token=abcdef0123456789\n"
                "CarPlay ssid=MyHomeWiFi psk=secret123\n"
                "CarPlay PhoneBook Contact Jane Doe\n"
                "CarPlay GPS lat=37.77 lon=-122.41\n"
                "CarPlay SerialNumber=ABCDEF123456\n"
                "USBMGR serial=SECRET_SER_1 port=1\n"
                "USBMGR Serial: COLON_SER_1 port=1\n"
                "CDRP ConnectedDeviceSignal serialId=00008030-SERIALID1\n"
                "USBMGR SerialID_WCP 00008030-SERIALID2\n"
                "USBMGR DeviceName=AlexPhone attached\n"
                "CarPlay FriendlyName=AlexCarPlay ready\n"
                "BCA BTName=AlexBT paired\n"
                "VBS VIN=JM1NDAD70H0123456 info\n"
                "BCA VIN: JM1COLON000000001\n"
                "AAPA IMEI: 359881234567890\n"
                "IMEI=359880000000001 CarPlay modem\n"
                "USBMGR UDID=00008030-0011223344556677\n"
                "CarPlay TimeInfo epoch=1700000000\n"
                "AirPlay FrameInfo pts=98765\n"
                "CarPlay TimeInterval=50ms ok\n"
                "VBS RuntimeInit complete\n"
                "wlcore tx_retries=42 ok\n"
                "TouchScreen event rate=50Hz\n"
                "TUI reader thread: errno = 2\n"
                "AirPlay Late frame #315 (196 ms)\n"
                "L_jciUSBMGR port 1 device attached\n"
                "usbmgr role check ok\n"
                "AOA protocol=2 probe ok\n"
                "BCA spp channel 15 opened\n"
                "CDRP session state=active\n"
                "NMS wlan0 AP ready\n"
                "PowerSource state=ACC_ON\n"
                "ChargingThreshold updated=101\n"
                "usbroleswitch mode=0 host\n"
                "00:36:50.246 Std[] Info (: ) 1970-01-01 12:32:27.867962 AM [PlatformAudio] ### CarPlayAudioStart called me->input=0, me->audioType=0\n"
                "00:36:50.246 Std[] Info (: ) 1970-01-01 12:32:32.006552 AM [PlatformAudio] ### CarPlayAudioStop called me->audioType=0, me->audio=2, me->input=0\n"
                "00:36:50.249 Std[] Info (: ) 1970-01-01 12:32:32.118740 AM [PlatformAudio] ### CarPlayAudioConnectionStatus Notify Successr\n"
                "00:36:50.249 Std[] Info (: ) 1970-01-01 12:32:39.215415 AM [PlatformAudio] ### CarPlayAudioPrepare - audioType=0, audio=2, inStream->input=0\n"
                "00:46:00.228 Std[] Info (: )  TUI reader thread: errno = 2822839 AM [PlatformAudio] ### CarPlayAudioStart called me->input=0, me->audioType=0\n"
                "00:46:01.000 Std[] Error (: ) [PlatformAudio] ### CarPlayAudioStart failed rc=-1\n"
                "BLM_CARPLAY Warn Ignore this event. because the same entityType.\n"
                "BLM_CARPLAY Warn (ScreenResourceState.cpp:432 SelectDevice) State:[CarPlayHoldingScreen] This event is not support.\n"
                "L_jciBTHF HFP SCO audio link up\n"
                "L_jciBTAUDIO A2DP AVRCP stream ready\n"
                "AudioManagement audio_manager audioMgr AudioFocus granted\n"
                "xse>AM> SourceSelect id=14 VolumeStatus vol=20 MuteStatus muted=0\n"
                "xse>AP> LastModeStatus DipoCheckResult AudioResource HoldingAudio MainHighAudio\n"
                "Std[] Info (: ) [PlatformAudio] StreamRoute main active\n"
                "xse>AM> Received TAU status:0\n"
                "xse>AM> Received TAU status:1\n"
                "ALSA pcm xrun underrun recovered\n"
                "PowerMgr Shutdown Watchdog check\n"
                "kernel Out of memory OOM killer SIGSEGV segfault sm_svclauncher\n"
                "GUI_CARPLAY LimitedUI not change (mask=0)\n"
                "L_jciCARPLAY AudioFocusChangeNotify mode 3 not supported\n"
                'MMUI_CARPLAY Unexpected event. Context=(1011)"CarPlayUI", event=(1457)"UnderSpeed"\n'
                'MMUI_CARPLAY Unexpected event. Context=(1011)"CarPlayUI", event=(1410)"ExceedSpeed"\n'
                "GUI_CARPLAY carplayApp: Unknown context CarPlayUI\n"
            )
            fake_devmgr_debug = root / "devmgr_debug.txt"
            fake_devmgr_debug.write_text(
                "Ping handler Called\n"
                "devmgr role switch ok\n"
                "devmgr ChargingThreshold=101 applied\n"
                "devmgr TimeInfo synced\n"
                "devmgr FrameInfo ready\n"
                "devmgr serial=DEVMGR_SER_999\n"
                "devmgr Serial: DEVMGR_COLON_SER\n"
                "devmgr SerialID=DEVMGR_SID_1\n"
                "devmgr DeviceName=PrivatePhone\n"
                "devmgr FriendlyName=PrivateFriendly\n"
                "devmgr BTName=PrivateBT\n"
                "devmgr VIN=JM1SECRET00000001\n"
                "devmgr VIN: JM1DEVMGRCOLON001\n"
                "devmgr IMEI=359889999999999\n"
                "devmgr UDID=DEADBEEF-CAFE-BABE-1234\n"
                "devmgr ssid=HomeNet psk=Pass999\n"
                "devmgr token=tok_secret_42\n"
            )
            fake_iw = shim_dir / "fake-iw"
            fake_iw.write_text(
                f"#!{sys.executable}\nimport sys\n"
                "if 'info' in sys.argv:\n"
                "    print('Interface wlan0\\n\\taddr aa:bb:cc:dd:ee:ff\\n\\tssid MySecretHomeSSID\\n"
                "\\ttype AP\\n\\tchannel 6 (2437 MHz), width: 20 MHz\\n\\ttxpower 20.00 dBm')\n"
            )
            fake_iw.chmod(0o700)
            ping_marker = root / "ping.ran"
            fake_bb = shim_dir / "fake-busybox"
            fake_bb.write_text(
                f"#!{sys.executable}\nimport sys\nfrom pathlib import Path\n"
                "if len(sys.argv) > 1 and sys.argv[1] == 'ping':\n"
                f"    Path({str(ping_marker)!r}).write_text(' '.join(sys.argv[1:]) + '\\n')\n"
                "    print('64 bytes from 192.168.100.100: seq=0 ttl=64 time=7.500 ms')\n"
                "elif len(sys.argv) > 1 and sys.argv[1] == 'dmesg':\n"
                "    print('[   12.34] wlcore: firmware booted')\n"
                "    print('[   12.35] usb 1-1: serial=DMESG_SER_777')\n"
                "    print('[   12.36] bt: BTName=SecretBTPhone')\n"
                "    print('[   12.37] car: VIN=JM1DMESG00000002')\n"
                "    print('[   12.38] usb 1-1: Serial: DMESG_COLON_SER')\n"
                "    print('[   12.39] usb 1-1: SerialID=DMESG_SID_1')\n"
                "    print('[   12.40] car: VIN: JM1DMESGCOLON001')\n"
                "    print('[   12.41] wlcore: FrameInfo ok TimeInfo ok')\n"
                "    print('[   12.42] Attention: Writing register 0x0E internally.')\n"
                "    print('[   12.43] GpioChip.c: Failed to find a pin named: Reverse')\n"
            )
            fake_bb.chmod(0o700)
            fake_proc = root / "fake-proc"
            (fake_proc / "101/fd").mkdir(parents=True)
            (fake_proc / "102/fd").mkdir(parents=True)
            (fake_proc / "103/fd").mkdir(parents=True)
            (fake_proc / "202").mkdir(parents=True)
            (fake_proc / "303").mkdir(parents=True)
            (fake_proc / "101/comm").write_text("carplayd\n")
            (fake_proc / "101/stat").write_text(
                "101 (carplayd) S 1 1 1 0 -1 0 0 0 0 0 300 100 50 25 5 -15 4 0 10\n"
            )
            (fake_proc / "101/status").write_text(
                "Name:\tcarplayd\nThreads:\t4\nVmSize:\t  123456 kB\nVmRSS:\t   11992 kB\n"
            )
            for fd_i in range(3):
                (fake_proc / f"101/fd/{fd_i}").write_text("")
            (fake_proc / "102/comm").write_text("ipoddev_full_au\n")
            (fake_proc / "102/stat").write_text(
                "102 (ipoddev_full_au) S 1 1 1 0 -1 0 0 0 0 0 10 5 0 0 20 0 2 0 15\n"
            )
            (fake_proc / "102/status").write_text(
                "Name:\tipoddev_full_au\nThreads:\t2\nVmSize:\t   40960 kB\nVmRSS:\t    4096 kB\n"
            )
            (fake_proc / "103/comm").write_text("L_jciBLMSetting\n")
            (fake_proc / "103/stat").write_text(
                "103 (L_jciBLMSetting) S 1 1 1 0 -1 0 0 0 0 0 5 2 0 0 20 0 3 0 18\n"
            )
            (fake_proc / "103/status").write_text(
                "Name:\tL_jciBLMSetting\nThreads:\t3\nVmSize:\t   28000 kB\nVmRSS:\t    5120 kB\n"
            )
            (fake_proc / "103/fd/0").write_text("")
            (fake_proc / "202/stat").write_text(
                "202 (jcinavi (nav)) S 1 1 1 0 -1 0 0 0 0 0 800 400 10 20 20 0 6 0 20\n"
            )
            (fake_proc / "303/stat").write_text(
                "303 (idle) S 1 1 1 0 -1 0 0 0 0 0 0 0 0 0 20 0 1 0 30\n"
            )
            fake_meminfo = fake_proc / "meminfo"
            fake_meminfo.write_text(
                "MemTotal:         782336 kB\n"
                "MemFree:          281180 kB\n"
                "Buffers:           12340 kB\n"
                "Cached:           152000 kB\n"
                "AnonPages:        232692 kB\n"
                "Shmem:              4096 kB\n"
                "Slab:              28000 kB\n"
                "SReclaimable:      10000 kB\n"
                "SUnreclaim:        18000 kB\n"
                "PageTables:         3200 kB\n"
                "VmallocTotal:     524288 kB\n"
            )
            fake_stat = fake_proc / "stat"
            fake_stat.write_text(
                "cpu  1000 10 500 5000 0 12 34 0 0 0\n"
                "cpu0 600 5 300 2000 0 10 30 0 0 0\n"
                "cpu1 400 5 200 3000 0 2 4 0 0 0\n"
                "intr 987654" + (" 0" * 400) + "\n"
                "ctxt 1234567\n"
                "btime 1700000000\n"
                "processes 350165\n"
                "procs_running 2\n"
                "procs_blocked 5\n"
                "softirq 88888 0 1000 0 0 0 0 0 0 0 0\n"
            )
            fake_cpu_khz = fake_proc / "scaling_cur_freq"
            fake_cpu_khz.write_text("792000\n")
            fake_cpu_gov = fake_proc / "scaling_governor"
            fake_cpu_gov.write_text("interactive\n")
            fake_interrupts = fake_proc / "interrupts"
            fake_interrupts.write_text(
                "           CPU0       CPU1       \n"
                " 29:     123456      98765       GIC  twd\n"
                " 39:          0          0       GIC  sdma\n"
                " 75:       8800          0       GIC  ehci_hcd:usb1\n"
                "160:          0        500      GPIO  wl12xx\n"
                "IPI0:         0          0  Timer broadcast interrupts\n"
                "IPI1:     51234      49876  Rescheduling interrupts\n"
                "Err:          0\n"
            )
            fake_netstat = fake_proc / "net_netstat"
            fake_netstat.write_text(
                "TcpExt: DelayedACKs TCPFastRetrans TCPTimeouts\n"
                "TcpExt: 345 12 4\n"
                "IpExt: InOctets OutOctets\n"
                "IpExt: 99999 88888\n"
            )
            fake_tcp = fake_proc / "net_tcp"
            fake_tcp.write_text(
                "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
                "   0: 00000000:1388 00000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 1001\n"
                "   1: 0100007F:3C23 0100007F:A1B2 01 00000000:00000000 00:00000000 00000000     0        0 1002\n"
                "   2: 0164A8C0:1B58 6464A8C0:C350 01 00000100:00000200 02:00000010 00000001     0        0 1003\n"
            )
            fake_arp = fake_proc / "net_arp"
            fake_arp.write_text(
                "IP address       HW type     Flags       HW address            Mask     Device\n"
                "192.168.100.100  0x1         0x2         aa:bb:cc:dd:ee:ff     *        wlan0\n"
            )
            fake_ll = fake_proc / "tcp_low_latency"
            fake_ll.write_text("1\n")
            fake_rmem = fake_proc / "tcp_rmem"
            # Intentionally omit trailing newline to verify read-without-NL resilience.
            fake_rmem.write_text("4096 87380 4194304")
            fake_wmem = fake_proc / "tcp_wmem"
            fake_wmem.write_text("4096 16384 4194304\n")
            fake_ssai = fake_proc / "tcp_slow_start_after_idle"
            fake_ssai.write_text("0\n")
            fake_dupack = fake_proc / "tcp_thin_dupack"
            fake_dupack.write_text("1\n")
            fake_lin = fake_proc / "tcp_thin_linear_timeouts"
            fake_lin.write_text("1\n")
            fake_nms = fake_proc / "tcp_no_metrics_save"
            fake_nms.write_text("1\n")
            fake_irq38 = fake_proc / "irq38_smp_affinity"
            fake_irq38.write_text("2\n")
            fake_irq44 = fake_proc / "irq44_smp_affinity"
            fake_irq44.write_text("2\n")
            fake_irq55 = fake_proc / "irq55_smp_affinity"
            fake_irq55.write_text("2\n")
            fake_txqlen = fake_proc / "wlan0_txqlen"
            fake_txqlen.write_text("1000\n")
            fake_hostapd = root / "hostapd-wlan0.conf"
            fake_hostapd.write_text(
                "interface=wlan0\n"
                "ssid=SecretHostapdSSID\n"
                "wpa_passphrase=SecretHostapdPass\n"
                "wpa_psk=abcdef0123456789\n"
                "hw_mode=g\n"
                "channel=6\n"
                "beacon_int=100\n"
                "dtim_period=2\n"
                "wmm_enabled=1\n"
            )
            fake_usb_role = fake_proc / "usb_role_mode"
            fake_usb_role.write_text("0\n")
            sess_log_test = sess_work / "session-log-test.sh"
            sess_log_test.write_text(
                sess_src.replace("/var/log/running_log/log", str(sample_log))
                .replace("/tmp/devmgr_debug.txt", str(fake_devmgr_debug))
                .replace("/tmp/hostapd-wlan0.conf", str(fake_hostapd))
                .replace("/usr/sbin/iw", str(fake_iw))
                .replace("/bin/busybox", str(fake_bb))
                .replace("/proc/[0-9]*", f"{fake_proc}/[0-9]*")
                .replace("/proc/meminfo", str(fake_meminfo))
                .replace("/proc/stat", str(fake_stat))
                .replace("/proc/interrupts", str(fake_interrupts))
                .replace("/proc/net/netstat", str(fake_netstat))
                .replace("/proc/net/tcp", str(fake_tcp))
                .replace("/proc/net/arp", str(fake_arp))
                .replace(
                    "/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq",
                    str(fake_cpu_khz),
                )
                .replace(
                    "/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor",
                    str(fake_cpu_gov),
                )
                .replace("/proc/sys/net/ipv4/tcp_low_latency", str(fake_ll))
                .replace("/proc/sys/net/ipv4/tcp_rmem", str(fake_rmem))
                .replace("/proc/sys/net/ipv4/tcp_wmem", str(fake_wmem))
                .replace("/proc/sys/net/ipv4/tcp_slow_start_after_idle", str(fake_ssai))
                .replace("/proc/sys/net/ipv4/tcp_thin_dupack", str(fake_dupack))
                .replace("/proc/sys/net/ipv4/tcp_thin_linear_timeouts", str(fake_lin))
                .replace("/proc/sys/net/ipv4/tcp_no_metrics_save", str(fake_nms))
                .replace("/proc/irq/38/smp_affinity", str(fake_irq38))
                .replace("/proc/irq/44/smp_affinity", str(fake_irq44))
                .replace("/proc/irq/55/smp_affinity", str(fake_irq55))
                .replace("/sys/class/net/wlan0/tx_queue_len", str(fake_txqlen))
                .replace("/proc/driver/usbroleswitch/0/mode", str(fake_usb_role))
                .replace(
                    "/sys/module/wl12xx/parameters/ap_ch_is_dominant",
                    str(fake_proc / "missing_ap_ch"),
                )
            )
            sess_log_test.chmod(0o700)
            flt = subprocess.run(
                ["sh", str(sess_log_test), "--diag-body", "periodic"],
                env=s_env,
                capture_output=True,
                text=True,
                timeout=15,
                check=True,
            )
            self.assertIn("cpu0_khz=792000\n", flt.stdout)
            self.assertIn("cpu0_gov=interactive\n", flt.stdout)
            self.assertIn("tcp_low_latency=1\n", flt.stdout)
            self.assertIn("tcp_rmem=4096 87380 4194304\n", flt.stdout)
            self.assertIn("tcp_wmem=4096 16384 4194304\n", flt.stdout)
            self.assertIn("tcp_slow_start_after_idle=0\n", flt.stdout)
            self.assertIn("tcp_thin_dupack=1\n", flt.stdout)
            self.assertIn("tcp_thin_linear_timeouts=1\n", flt.stdout)
            self.assertIn("tcp_no_metrics_save=1\n", flt.stdout)
            self.assertIn("irq38_affinity=2\n", flt.stdout)
            self.assertIn("irq44_affinity=2\n", flt.stdout)
            self.assertIn("irq55_affinity=2\n", flt.stdout)
            self.assertIn("wlan0_txqlen=1000\n", flt.stdout)
            self.assertIn("usb_role_mode=0\n", flt.stdout)
            self.assertIn("ap_ch_is_dominant=<unavailable>\n", flt.stdout)
            self.assertIn("--- df ---\n", flt.stdout)
            mem_block = flt.stdout.split("--- meminfo ---\n", 1)[1].split("--- stat ---", 1)[0]
            for mk in ("Shmem:", "Slab:", "SReclaimable:", "SUnreclaim:", "PageTables:"):
                self.assertIn(mk, mem_block)
            self.assertNotIn("VmallocTotal:", mem_block)
            stat_block = flt.stdout.split("--- stat ---\n", 1)[1].split("--- interrupts ---", 1)[0]
            self.assertIn("intr 987654\n", stat_block)
            self.assertIn("procs_blocked 5\n", stat_block)
            self.assertIn("softirq 88888", stat_block)
            self.assertNotIn("intr 987654 0", stat_block)
            irq_block = flt.stdout.split("--- interrupts ---\n", 1)[1].split("--- procs ---", 1)[0]
            self.assertIn("CPU0", irq_block)
            self.assertIn("ehci_hcd:usb1", irq_block)
            self.assertIn("wl12xx", irq_block)
            self.assertIn("Rescheduling interrupts", irq_block)
            self.assertNotIn("sdma", irq_block)
            self.assertNotIn("Timer broadcast", irq_block)
            self.assertNotIn("Err:", irq_block)
            procs_block = flt.stdout.split("--- procs ---\n", 1)[1].split(
                "--- d_state_procs ---", 1
            )[0]
            self.assertIn(
                "pid=101 comm=carplayd nice=-15 utime=300 stime=100 threads=4 vsize=123456 kB rss=11992 kB fds=3\n",
                procs_block,
            )
            self.assertIn(
                "pid=102 comm=ipoddev_full_au nice=0 utime=10 stime=5 threads=2 vsize=40960 kB rss=4096 kB fds=0\n",
                procs_block,
            )
            self.assertIn(
                "pid=103 comm=L_jciBLMSetting nice=0 utime=5 stime=2 threads=3 vsize=28000 kB rss=5120 kB fds=1\n",
                procs_block,
            )
            # With no D-state tasks, --- d_state_procs --- is gracefully empty.
            dstate_empty = flt.stdout.split("--- d_state_procs ---\n", 1)[1].split(
                "--- top_procs ---", 1
            )[0]
            self.assertEqual(dstate_empty, "")
            tcpext_block = flt.stdout.split("--- netstat_tcpext ---\n", 1)[1].split(
                "--- net_tcp ---", 1
            )[0]
            self.assertIn("TcpExt: DelayedACKs TCPFastRetrans TCPTimeouts\n", tcpext_block)
            self.assertIn("TcpExt: 345 12 4\n", tcpext_block)
            self.assertNotIn("IpExt:", tcpext_block)
            net_tcp_block = flt.stdout.split("--- net_tcp ---\n", 1)[1].split(
                "--- wlan_arp ---", 1
            )[0]
            self.assertIn("local_address rem_address", net_tcp_block)
            self.assertIn("0164A8C0:1B58 6464A8C0:C350", net_tcp_block)
            self.assertNotIn("0100007F:", net_tcp_block)
            self.assertNotIn("00000000:0000", net_tcp_block)
            self.assertIn("--- wlan_rtt ---\n", flt.stdout)
            self.assertIn("time=7.500 ms", flt.stdout)
            self.assertTrue(ping_marker.exists())
            self.assertIn("--- iw_info ---\n", flt.stdout)
            self.assertIn("channel 6 (2437 MHz)", flt.stdout)
            self.assertIn("txpower 20.00 dBm", flt.stdout)
            self.assertNotIn("MySecretHomeSSID", flt.stdout)
            self.assertIn("--- hostapd_cfg ---\n", flt.stdout)
            self.assertIn("hw_mode=g\n", flt.stdout)
            self.assertIn("beacon_int=100\n", flt.stdout)
            self.assertNotIn("SecretHostapdSSID", flt.stdout)
            self.assertNotIn("SecretHostapdPass", flt.stdout)
            self.assertNotIn("abcdef0123456789", flt.stdout)
            self.assertIn("--- top_procs ---\n", flt.stdout)
            top_block = flt.stdout.split("--- top_procs ---\n", 1)[1].split("\n===", 1)[0]
            top_lines = [ln for ln in top_block.splitlines() if ln.startswith("pid=")]
            self.assertGreaterEqual(len(top_lines), 2)
            self.assertIn(
                "pid=202 comm=jcinavi (nav) nice=0 utime=800 stime=400 cutime=10 cstime=20 threads=6",
                top_lines[0],
            )
            self.assertIn(
                "pid=101 comm=carplayd nice=-15 utime=300 stime=100 cutime=50 cstime=25 threads=4",
                top_lines[1],
            )
            self.assertNotIn("pid=303", top_block)
            devmgr_dbg_block = flt.stdout.split("--- devmgr_debug (non-ping tail) ---\n", 1)[
                1
            ].split("=== DMESG (tail) ===", 1)[0]
            self.assertIn("devmgr role switch ok\n", devmgr_dbg_block)
            self.assertIn("devmgr ChargingThreshold=101 applied\n", devmgr_dbg_block)
            self.assertIn("devmgr TimeInfo synced\n", devmgr_dbg_block)
            self.assertIn("devmgr FrameInfo ready\n", devmgr_dbg_block)
            for dm_forbid in (
                "Ping handler Called",
                "DEVMGR_SER_999",
                "DEVMGR_COLON_SER",
                "DEVMGR_SID_1",
                "PrivatePhone",
                "PrivateFriendly",
                "PrivateBT",
                "JM1SECRET00000001",
                "JM1DEVMGRCOLON001",
                "359889999999999",
                "DEADBEEF-CAFE-BABE-1234",
                "HomeNet",
                "Pass999",
                "tok_secret_42",
            ):
                self.assertNotIn(dm_forbid, devmgr_dbg_block)
            dmesg_block = flt.stdout.split("=== DMESG (tail) ===\n", 1)[1].split(
                "=== SYSTEM LOG (filtered) ===", 1
            )[0]
            self.assertIn("wlcore: firmware booted\n", dmesg_block)
            self.assertIn("wlcore: FrameInfo ok TimeInfo ok\n", dmesg_block)
            for dmesg_forbid in (
                "DMESG_SER_777",
                "DMESG_COLON_SER",
                "DMESG_SID_1",
                "SecretBTPhone",
                "JM1DMESG00000002",
                "JM1DMESGCOLON001",
                "Attention: Writing register 0x0E internally.",
                "Failed to find a pin named: Reverse",
            ):
                self.assertNotIn(dmesg_forbid, dmesg_block)
            self.assertIn("=== SYSTEM LOG (filtered) ===\n", flt.stdout)
            sys_log_out = flt.stdout.split("=== SYSTEM LOG (filtered) ===\n", 1)[1]
            for expected_log in (
                "CMU_NATIVE_BYPASS QuickStart ok",
                "open-connect diag_mark reason=mark",
                "wlcore tx_retries=42 ok",
                "TouchScreen event rate=50Hz",
                "TUI reader thread: errno = 2",
                "12:32:27.867962 AM [PlatformAudio] ### CarPlayAudioStart called",
                "CarPlayAudioStop called",
                "CarPlayAudioPrepare - audioType=0",
                "TUI reader thread: errno = 2822839 AM [PlatformAudio] ### CarPlayAudioStart called",
                "Error (: ) [PlatformAudio] ### CarPlayAudioStart failed rc=-1",
                "L_jciBTHF HFP SCO audio link up",
                "L_jciBTAUDIO A2DP AVRCP stream ready",
                "AudioManagement audio_manager audioMgr AudioFocus granted",
                "xse>AM> SourceSelect id=14 VolumeStatus vol=20 MuteStatus muted=0",
                "xse>AP> LastModeStatus DipoCheckResult AudioResource HoldingAudio MainHighAudio",
                "[PlatformAudio] StreamRoute main active",
                "xse>AM> Received TAU status:1",
                "ALSA pcm xrun underrun recovered",
                "PowerMgr Shutdown Watchdog check",
                "kernel Out of memory OOM killer SIGSEGV segfault sm_svclauncher",
                "AirPlay Late frame #315 (196 ms)",
                "L_jciUSBMGR port 1 device attached",
                "usbmgr role check ok",
                "AOA protocol=2 probe ok",
                "BCA spp channel 15 opened",
                "CDRP session state=active",
                "NMS wlan0 AP ready",
                "PowerSource state=ACC_ON",
                "ChargingThreshold updated=101",
                "usbroleswitch mode=0 host",
                "CarPlay TimeInfo epoch=1700000000",
                "AirPlay FrameInfo pts=98765",
                "CarPlay TimeInterval=50ms ok",
                "VBS RuntimeInit complete",
            ):
                self.assertIn(expected_log, sys_log_out)
            for forbidden in (
                "UnderSpeed",
                "ExceedSpeed",
                "Unknown context CarPlayUI",
                "CarPlayAudioConnectionStatus Notify Successr",
                "Ignore this event. because the same entityType.",
                "ScreenResourceState.cpp:432 SelectDevice",
                "LimitedUI not change",
                "AudioFocusChangeNotify",
                "Received TAU status:0",
                "OCUSB|",
                "0123456789abcdef",
                "token=",
                "MyHomeWiFi",
                "secret123",
                "Jane Doe",
                "37.77",
                "ABCDEF123456",
                "SECRET_SER_1",
                "COLON_SER_1",
                "00008030-SERIALID1",
                "00008030-SERIALID2",
                "AlexPhone",
                "AlexCarPlay",
                "AlexBT",
                "JM1NDAD70H0123456",
                "JM1COLON000000001",
                "359881234567890",
                "359880000000001",
                "00008030-0011223344556677",
            ):
                self.assertNotIn(forbidden, sys_log_out)

            # Adding a D-state task (with wchan), malformed stat (p < 3), and removing usb_role_mode
            # verifies D-state capture (including comm with spaces/parens and wchan), guard rejection,
            # <unavailable>, and fast-path acc_off skipping interrupts/input_devices/wireless/devmgr_debug.
            (fake_proc / "404").mkdir(parents=True)
            (fake_proc / "404/stat").write_text(
                "404 (kworker/u:0 (usb)) D 2 0 0 0 -1 0 0 0 0 0 15 5 0 0 20 0 1 0 40\n"
            )
            (fake_proc / "404/wchan").write_text("usb_kill_urb\n")
            (fake_proc / "505").mkdir(parents=True)
            (fake_proc / "505/stat").write_text(
                "(malformed) D 2 0 0 0 -1 0 0 0 0 0 0 0 0 0 20 0 1 0 40\n"
            )
            fake_usb_role.unlink()
            # reason=acc_off MUST skip heavy sections (interrupts, input_devices, WIRELESS,
            # devmgr_debug) and wlan_rtt ping while keeping meminfo, stat, procs, d_state_procs,
            # top_procs, NETWORK, DMESG, and SYSTEM LOG.
            ping_marker.unlink()
            flt_acc = subprocess.run(
                ["sh", str(sess_log_test), "--diag-body", "acc_off"],
                env=s_env,
                capture_output=True,
                text=True,
                timeout=15,
                check=True,
            )
            self.assertIn("usb_role_mode=<unavailable>\n", flt_acc.stdout)
            dstate_block = flt_acc.stdout.split("--- d_state_procs ---\n", 1)[1].split(
                "--- top_procs ---", 1
            )[0]
            self.assertIn(
                "pid=404 ppid=2 comm=kworker/u:0 (usb) state=D nice=0 utime=15 stime=5 wchan=usb_kill_urb\n",
                dstate_block,
            )
            self.assertNotIn("malformed", dstate_block)
            self.assertNotIn("pid=101", dstate_block)
            self.assertNotIn("pid=202", dstate_block)
            for skipped_sec in (
                "--- interrupts ---",
                "--- input_devices ---",
                "=== WIRELESS ===",
                "--- iw_info ---",
                "--- iw_station_dump ---",
                "--- hostapd_cfg ---",
                "--- iptables_dscp ---",
                "--- wlan_rtt ---",
                "--- devmgr_debug (non-ping tail) ---",
            ):
                self.assertNotIn(skipped_sec, flt_acc.stdout)
            self.assertFalse(ping_marker.exists())
            self.assertIn("=== NETWORK ===\n", flt_acc.stdout)
            self.assertIn("=== DMESG (tail) ===\n", flt_acc.stdout)
            self.assertIn("=== SYSTEM LOG (filtered) ===\n", flt_acc.stdout)

            # 10) Quick "Mark moment" export (--write-diag mark):
            #     strictly requires regular non-symlink open-connect-log BEFORE RW remount,
            #     writes reason=mark to root open-connect-diagnostics.txt, diag-NNN.txt,
            #     index.txt, and pinned manual-NNN.txt (surviving periodic ring rotation),
            #     enforces symlink guards before RW remount, and keeps tight-space pinning best-effort.
            #     Also verify session.sh --diag-body mark captures full wireless/input/syslog sections.
            flt_mark = subprocess.run(
                ["sh", str(sess_log_test), "--diag-body", "mark"],
                env=s_env,
                capture_output=True,
                text=True,
                timeout=15,
                check=True,
            )
            self.assertIn("--- interrupts ---", flt_mark.stdout)
            self.assertIn("=== WIRELESS ===\n", flt_mark.stdout)
            self.assertIn("--- devmgr_debug (non-ping tail) ---", flt_mark.stdout)
            self.assertIn("open-connect diag_mark reason=mark", flt_mark.stdout)

            # 10a) Without open-connect-log -> refused BEFORE RW remount (unlike manual!).
            (vol / "open-connect-log").unlink()
            mounts_p.write_text(base_mounts + "/dev/sda1 /tmp/mnt/sda1 vfat ro,noatime 0 0\n")
            os.utime(mounts_p, (1, 1))
            r_mark_no = run_diag("mark", "mark-no-trigger\n")
            self.assertNotEqual(r_mark_no.returncode, 0)
            self.assertEqual(r_mark_no.stdout.strip(), "usb_not_found")
            self.assertEqual(mounts_p.stat().st_mtime_ns, 1_000_000_000)

            # 10b) Symlink open-connect-log -> refused BEFORE RW remount.
            (vol / "open-connect-log").symlink_to(outside)
            os.utime(mounts_p, (1, 1))
            r_mark_sym = run_diag("mark", "mark-sym-trigger\n")
            self.assertNotEqual(r_mark_sym.returncode, 0)
            self.assertEqual(r_mark_sym.stdout.strip(), "usb_not_found")
            self.assertEqual(mounts_p.stat().st_mtime_ns, 1_000_000_000)
            (vol / "open-connect-log").unlink()

            # 10c) Regular open-connect-log on RO VFAT (even alongside a 2nd non-trigger USB drive)
            #      writes reason=mark to root open-connect-diagnostics.txt, diag-NNN.txt,
            #      index.txt, and pinned manual-NNN.txt, then restores RO.
            mounts_p.write_text(
                base_mounts
                + "/dev/sda1 /tmp/mnt/sda1 vfat ro,noatime 0 0\n"
                + "/dev/sdb1 /tmp/mnt/sdb1 vfat ro,noatime 0 0\n"
            )
            (vol / "open-connect-log").write_text("")
            mark_slot, mark_seq = (int(x) for x in (log_dir / "index.txt").read_text().split())
            r_mark_ok = run_diag("mark", "mark-moment-body\n")
            self.assertEqual(r_mark_ok.returncode, 0, r_mark_ok.stderr)
            self.assertIn("/tmp/mnt/sda1 vfat ro,noatime", mounts_p.read_text())
            mark_text = diag_p.read_text()
            self.assertIn("reason=mark\n", mark_text)
            self.assertIn(f"ring_slot={mark_slot}\n", mark_text)
            self.assertIn(f"ring_seq={mark_seq}\n", mark_text)
            self.assertIn("mark-moment-body\n", mark_text)
            mark_diag_p = log_dir / f"diag-{mark_slot:03d}.txt"
            mark_pin_p = log_dir / f"manual-{mark_slot:03d}.txt"
            self.assertEqual(mark_diag_p.read_text(), mark_text)
            self.assertEqual(mark_pin_p.read_text(), mark_text)
            self.assertFalse((log_dir / "manual.tmp").exists())
            self.assertFalse((vol / "open-connect-diagnostics.txt.tmp").exists())
            self.assertEqual(
                (log_dir / "index.txt").read_text(), f"{(mark_slot + 1) % 720} {mark_seq + 1}\n"
            )

            # Subsequent periodic snapshot (including wrapping over diag-{mark_slot}) leaves
            # pinned manual-{mark_slot}.txt and root open-connect-diagnostics.txt intact!
            (log_dir / "index.txt").write_text(f"{mark_slot} {mark_seq + 720}\n")
            r_mark_wrap = run_diag("periodic", "wrapped-periodic-body\n")
            self.assertEqual(r_mark_wrap.returncode, 0, r_mark_wrap.stderr)
            self.assertIn("wrapped-periodic-body\n", mark_diag_p.read_text())
            self.assertEqual(mark_pin_p.read_text(), mark_text)
            self.assertEqual(diag_p.read_text(), mark_text)

            # 10d) Symlinked manual-NNN.txt, manual.tmp, open-connect-diagnostics.txt, and .tmp
            #      are all refused BEFORE RW remount on reason=mark.
            next_mark_slot = (mark_slot + 1) % 720
            for sym_path in (
                log_dir / f"manual-{next_mark_slot:03d}.txt",
                log_dir / "manual.tmp",
                vol / "open-connect-diagnostics.txt.tmp",
            ):
                with self.subTest(mark_symlink=sym_path.name):
                    sym_path.symlink_to(outside)
                    os.utime(mounts_p, (1, 1))
                    r_sym = run_diag("mark", "nope-mark-sym\n")
                    self.assertNotEqual(r_sym.returncode, 0)
                    self.assertEqual(mounts_p.stat().st_mtime_ns, 1_000_000_000)
                    self.assertEqual(outside.read_text(), "keep\n")
                    sym_path.unlink()

            diag_p.unlink()
            diag_p.symlink_to(outside)
            os.utime(mounts_p, (1, 1))
            r_sym_mroot = run_diag("mark", "nope-mark-root\n")
            self.assertNotEqual(r_sym_mroot.returncode, 0)
            self.assertEqual(mounts_p.stat().st_mtime_ns, 1_000_000_000)
            self.assertEqual(outside.read_text(), "keep\n")
            diag_p.unlink()
            diag_p.write_text(mark_text)

            # 10e) Tight-space failure while pinning manual-NNN.txt stays best-effort,
            #      cleans up manual.tmp, still writes root + diag-NNN + index.txt, restores RO.
            pin_fail_name = f"manual-{next_mark_slot:03d}.txt"
            r_mark_nospace = subprocess.run(
                [str(inst_bin), "--write-diag", "mark"],
                input="mark-nospace-body\n",
                env={**env, "OC_HOST_DIAG_WRITE_FAIL": pin_fail_name},
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(r_mark_nospace.returncode, 0, r_mark_nospace.stderr)
            self.assertFalse((log_dir / "manual.tmp").exists())
            self.assertFalse((log_dir / pin_fail_name).exists())
            self.assertIn("reason=mark\n", diag_p.read_text())
            self.assertIn("mark-nospace-body\n", diag_p.read_text())
            self.assertIn(
                "mark-nospace-body\n", (log_dir / f"diag-{next_mark_slot:03d}.txt").read_text()
            )
            self.assertIn("/tmp/mnt/sda1 vfat ro,noatime", mounts_p.read_text())

    def test_fresh_install_preflight_console_and_startup_refusals(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            _, _, usb_sess, env = self._build_fixture(root)
            api_bin = usb_sess / "api"

            # 1) Tampered /usr/bin/runlogin -> unsupported_console
            runlogin = root / "usr/bin/runlogin"
            orig_runlogin = runlogin.read_bytes()
            runlogin.write_bytes(b"#!/bin/sh\n# tampered runlogin\n")
            p_uc, r_uc = self._call_api(api_bin, usb_sess, "-", "install", env=env)
            runlogin.write_bytes(orig_runlogin)
            self.assertNotEqual(p_uc.returncode, 0)
            self.assertEqual(r_uc["error"], "unsupported_console")

            # 2) Pre-existing .open-connect-runlogin-<ino> hold -> console_hold_conflict
            hold = root / f"usr/bin/.open-connect-runlogin-{runlogin.stat().st_ino}"
            hold.write_bytes(orig_runlogin)
            hold.chmod(0o755)
            p_ch, r_ch = self._call_api(api_bin, usb_sess, "-", "install", env=env)
            hold.unlink()
            self.assertNotEqual(p_ch.returncode, 0)
            self.assertEqual(r_ch["error"], "console_hold_conflict")

            # 3) Tampered /usr/bin/autostart on cold install -> backup_failed (originals_save guard)
            auto = root / "usr/bin/autostart"
            orig_auto = auto.read_bytes()
            auto.write_bytes(b"#!/bin/sh\n# drifted autostart\n")
            p_us, r_us = self._call_api(api_bin, usb_sess, "-", "install", env=env)
            auto.write_bytes(orig_auto)
            self.assertNotEqual(p_us.returncode, 0)
            self.assertEqual(r_us["error"], "backup_failed")

    def test_touch_mode_3_boot_recover_budget_fallback_and_replenish(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            ram, data, usb_sess, env = self._build_fixture(root)
            api_bin = usb_sess / "api"
            bs_bin = root / "usr/bin/open-connect-boot-select"
            vol = root / "tmp/mnt/sda1"
            (vol / "open-connect").mkdir(parents=True, mode=0o700)
            shutil.copyfile(usb_sess / "files.sha256", vol / "open-connect/files.sha256")
            (vol / "open-connect/run.sh").write_text("#!/bin/sh\n")
            (root / "proc/self/mounts").write_text(
                (root / "proc/self/mounts").read_text()
                + "/dev/sda1 /tmp/mnt/sda1 vfat ro,noatime 0 0\n"
            )
            (vol / "open-connect.prefs").write_text("OCPREFS1\ntouch=3\n")

            proc, res = self._call_api(api_bin, usb_sess, "-", "install", env=env)
            self.assertEqual(proc.returncode, 0, (res, proc.stderr))
            self.assertEqual(res["touch"], 3)
            nv_key = root / "sys/class/nvram/nv-config/keys/lvds_speed_restriction"
            self.assertEqual(nv_key.read_text(), "disable\n")

            rec = (data / "record").read_text().strip().split("|")
            pkg_dir = data / "packages" / rec[3]
            rec_exec = ram / ".recover-t3"
            rec_exec.mkdir(mode=0o700)
            inst_ram = rec_exec / "install"
            shutil.copyfile(pkg_dir / "install", inst_ram)
            inst_ram.chmod(0o700)

            def cold_ram():
                for child in ram.iterdir():
                    if child.name in ("lock", ".recover-t3"):
                        continue
                    if child.is_dir() and not child.is_symlink():
                        shutil.rmtree(child)
                    else:
                        child.unlink()

            # Budget=0 with touch=3: boot-select exits 95 -> --boot-recover reverts NVRAM
            # to baseline (absent) -> boot-select exits 2 (OC_STOCK) with no feature staged.
            cold_ram()
            rec[9] = "0"
            (data / "record").write_text("|".join(rec) + "\n")
            self.assertEqual(
                subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode, 95
            )
            br0 = subprocess.run(
                [str(inst_ram), "--boot-recover", str(pkg_dir), str(rec_exec)],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(br0.returncode, 0, br0.stdout + br0.stderr)
            self.assertFalse(nv_key.exists())
            bs_stock = subprocess.run(
                [str(bs_bin), "select", str(root)], env=env, capture_output=True
            )
            self.assertEqual(bs_stock.returncode, 2, bs_stock.stderr)
            self.assertFalse((ram / "feature").exists())

            # Clean ACC-off replenishes budget -> --boot-recover restores NVRAM=disable ->
            # boot-select exits 0 and stages nng-speed.sh.
            rec2 = (data / "record").read_text().strip().split("|")
            rec2[10] = rec2[11]
            (data / "record").write_text("|".join(rec2) + "\n")
            cold_ram()
            self.assertEqual(
                subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode, 95
            )
            br1 = subprocess.run(
                [str(inst_ram), "--boot-recover", str(pkg_dir), str(rec_exec)],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(br1.returncode, 0, br1.stdout + br1.stderr)
            self.assertEqual(nv_key.read_text(), "disable\n")
            bs_ok = subprocess.run([str(bs_bin), "select", str(root)], env=env, capture_output=True)
            self.assertEqual(bs_ok.returncode, 0, bs_ok.stderr)
            self.assertTrue((ram / "feature/nng-speed.sh").is_file())
            self.assertTrue((ram / "feature/carplay-dialog.so").is_file())
            self.assertEqual((ram / "feature/cp-unlimited-ui.on").read_text(), "1\n")
            self.assertEqual((ram / "feature/cp-unlimited-ui.on").stat().st_mode & 0o777, 0o600)
            self.assertIn(
                'path="/tmp/open-connect/feature/carplay-dialog.so"',
                (ram / "feature/sm.conf").read_text(),
            )

            # Toggling warning=1->0 while touch=3 stays active must keep carplay-dialog.so in
            # sm-*.conf and stage carplay-dialog.so + cp-unlimited-ui.on without warning.on;
            # then toggling touch=3->1 drops carplay-dialog.so, cp-unlimited-ui.on, and nng-speed.sh.
            set_sess = ram / "sessions/session-set-t3"
            set_sess.mkdir(parents=True, mode=0o700)
            for nm in ("files.sha256", "api", "VERSION"):
                shutil.copyfile(pkg_dir / nm, set_sess / nm)
                (set_sess / nm).chmod(0o700 if nm == "api" else 0o600)
            (ram / "runtime").symlink_to(set_sess)
            cur_snap = (data / "record").read_text().strip().split("|")[5]
            p_w0, r_w0 = self._call_api(
                set_sess / "api", set_sess, cur_snap, "set", "warning", "1", "0", env=env
            )
            self.assertEqual(p_w0.returncode, 0, (r_w0, p_w0.stderr))
            snap_w0 = r_w0["revision"]
            for sm_name in ("sm-normal.conf", "sm-wcp.conf"):
                self.assertIn(
                    'path="/tmp/open-connect/feature/carplay-dialog.so"',
                    (data / "snapshots" / snap_w0 / sm_name).read_text(),
                )
            cold_ram()
            bs_w0 = subprocess.run([str(bs_bin), "select", str(root)], env=env, capture_output=True)
            self.assertEqual(bs_w0.returncode, 0, bs_w0.stderr)
            self.assertTrue((ram / "feature/carplay-dialog.so").is_file())
            self.assertEqual((ram / "feature/cp-unlimited-ui.on").read_text(), "1\n")
            self.assertFalse((ram / "feature/warning.on").exists())

            set_sess2 = ram / "sessions/session-set-t3-off"
            set_sess2.mkdir(parents=True, mode=0o700)
            for nm in ("files.sha256", "api", "VERSION"):
                shutil.copyfile(pkg_dir / nm, set_sess2 / nm)
                (set_sess2 / nm).chmod(0o700 if nm == "api" else 0o600)
            (ram / "runtime").symlink_to(set_sess2)
            p_t1, r_t1 = self._call_api(
                set_sess2 / "api", set_sess2, snap_w0, "set", "touch", "3", "1", env=env
            )
            self.assertEqual(p_t1.returncode, 0, (r_t1, p_t1.stderr))
            snap_t1 = r_t1["revision"]
            for sm_name in ("sm-normal.conf", "sm-wcp.conf"):
                sm_txt = (data / "snapshots" / snap_t1 / sm_name).read_text()
                self.assertNotIn("carplay-dialog.so", sm_txt)
                self.assertIn('path="/tmp/open-connect/feature/blmjcicarplay.so"', sm_txt)
            cold_ram()
            bs_t1 = subprocess.run([str(bs_bin), "select", str(root)], env=env, capture_output=True)
            self.assertEqual(bs_t1.returncode, 0, bs_t1.stderr)
            self.assertFalse((ram / "feature/carplay-dialog.so").exists())
            self.assertFalse((ram / "feature/cp-unlimited-ui.on").exists())
            self.assertFalse((ram / "feature/nng-speed.sh").exists())

    def test_pre_aa_touch_upgrade_defaults_on_and_rejects_sm_reuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            ram, data, usb_sess, env = self._build_fixture(root)
            api_bin = usb_sess / "api"

            # 1) Fresh install -> toggle aa-touch=0 via Settings -> boot it, then strip aa-touch=0
            #    from the snapshot config to simulate a booted pre-aa-touch OC2 snapshot.
            p0, r0 = self._call_api(api_bin, usb_sess, "-", "install", env=env)
            self.assertEqual(p0.returncode, 0, (r0, p0.stderr))
            rec = (data / "record").read_text().strip().split("|")
            pkg1, snap1 = rec[3], rec[5]

            bs_bin = root / "usr/bin/open-connect-boot-select"
            self.assertEqual(
                subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode, 0
            )
            set_sess = ram / "sessions/session-set-preaa"
            set_sess.mkdir(mode=0o700)
            for nm in ("files.sha256", "api", "VERSION"):
                shutil.copyfile(data / "packages" / pkg1 / nm, set_sess / nm)
                (set_sess / nm).chmod(0o700 if nm == "api" else 0o600)
            (ram / "runtime").symlink_to(set_sess)

            p_w0, r_w0 = self._call_api(
                api_bin, set_sess, snap1, "set", "warning", "1", "0", env=env
            )
            self.assertEqual(p_w0.returncode, 0, (r_w0, p_w0.stderr))
            p_off, r_off = self._call_api(
                api_bin, set_sess, r_w0["revision"], "set", "aa-touch", "1", "0", env=env
            )
            self.assertEqual(p_off.returncode, 0, (r_off, p_off.stderr))
            snap_off = r_off["revision"]
            self.assertIn(
                'path="/jci/aapa/blmjciaapa.so"',
                (data / "snapshots" / snap_off / "sm-normal.conf").read_text(),
            )

            # Strip aa-density=0\n, aa-touch=0\n, and prefer-wireless=0\n from snap_off to form an authentic
            # legacy pre-aa-density / pre-aa-touch / pre-prefer-wireless OC2 snapshot.
            old_dir = data / "snapshots" / snap_off
            legacy_cfg = (
                (old_dir / "config")
                .read_text()
                .replace("aa-density=0\n", "")
                .replace("aa-touch=0\n", "")
                .replace("prefer-wireless=0\n", "")
            )
            self.assertNotIn("aa-density=", legacy_cfg)
            self.assertNotIn("aa-touch=", legacy_cfg)
            self.assertNotIn("prefer-wireless=", legacy_cfg)
            (old_dir / "config").write_text(legacy_cfg)
            (old_dir / "boot.plan").unlink()
            (old_dir / "files.sha256").unlink()
            mf = "".join(f"{sha(p.read_bytes())}  {p.name}\n" for p in sorted(old_dir.iterdir()))
            (old_dir / "files.sha256").write_text(mf)
            legacy_id = sha(mf.encode())
            legacy_dir = data / "snapshots" / legacy_id
            old_dir.rename(legacy_dir)
            rec = (data / "record").read_text().strip().split("|")
            rec[5] = legacy_id
            (data / "record").write_text("|".join(rec) + "\n")
            (ram / "selected").write_text(legacy_id + "\n")

            # 2) Upgrade with a newer USB package: aa-touch defaults On (1), aaTouchCurrent=0,
            #    restart=True, and sm-normal.conf is regenerated (NOT reused from legacy_dir).
            usb2 = ram / "sessions/session-usb-preaa"
            shutil.copytree(
                usb_sess, usb2, symlinks=False, ignore=shutil.ignore_patterns("admitted")
            )
            usb2.chmod(0o700)
            (usb2 / "VERSION").write_text("0.4.0-preaa\n")
            (usb2 / "files.sha256").unlink()
            (usb2 / "token").unlink()
            mf2 = "".join(f"{sha(p.read_bytes())}  {p.name}\n" for p in sorted(usb2.iterdir()))
            (usb2 / "files.sha256").write_text(mf2)
            (usb2 / "files.sha256").chmod(0o600)
            (usb2 / "token").write_text(TOKEN + "\n")
            (usb2 / "token").chmod(0o600)
            (ram / "usb-runtime").unlink()
            (ram / "usb-runtime").symlink_to(usb2)

            p_up, r_up = self._call_api(usb2 / "api", usb2, legacy_id, "install", env=env)
            self.assertEqual(p_up.returncode, 0, (r_up, p_up.stderr))
            self.assertTrue(r_up["ok"], r_up)
            self.assertEqual(r_up["aaDensity"], 0)
            self.assertEqual(r_up["aaDensityCurrent"], 0)
            self.assertEqual(r_up["aaTouch"], 1)
            self.assertEqual(r_up["aaTouchCurrent"], 0)
            self.assertEqual(r_up["aaWireless"], 0)
            self.assertEqual(r_up["aaWirelessCurrent"], 0)
            self.assertEqual(r_up["preferWireless"], 0)
            self.assertEqual(r_up["preferWirelessCurrent"], 0)
            self.assertTrue(r_up["restart"])
            new_snap = r_up["revision"]
            self.assertIn("aa-density=0\n", (data / "snapshots" / new_snap / "config").read_text())
            self.assertIn("aa-touch=1\n", (data / "snapshots" / new_snap / "config").read_text())
            self.assertIn("aa-wireless=0\n", (data / "snapshots" / new_snap / "config").read_text())
            self.assertIn(
                "prefer-wireless=0\n", (data / "snapshots" / new_snap / "config").read_text()
            )
            self.assertNotIn(
                "/tmp/open-connect/feature/usbmgr.so",
                (data / "snapshots" / new_snap / "sm-wcp.conf").read_text(),
            )
            self.assertIn(
                'path="/tmp/open-connect/feature/aa.so"',
                (data / "snapshots" / new_snap / "sm-normal.conf").read_text(),
            )

    def test_factory_reset_reconcile_touch_modes_and_consecutive_resets(self):
        """Cover issue #56: reset-count capture, touch=0/1/2/3 & budget=0/1 resets,
        Developer access reset + orphan key pruning, consecutive resets, and clean Uninstall."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            ram, data, usb_sess, env = self._build_fixture(root)
            fake_kg = root / "fake-ssh-keygen"
            fake_kg.write_text("#!/bin/sh\necho '256 11:22:33:44:55:66 test (ECDSA)'\n")
            fake_kg.chmod(0o700)
            env = {**env, "OC_HOST_SSH_KEYGEN": str(fake_kg)}
            api_bin = usb_sess / "api"
            bs_bin = root / "usr/bin/open-connect-boot-select"
            nv_key = root / "sys/class/nvram/nv-config/keys/lvds_speed_restriction"
            fr_file = root / "tmp/mnt/data_persist/factoryResetNum.txt"

            # Bench SSH dir outside open-connect/ must NEVER be touched by Factory Reset recovery.
            bench_dir = root / "tmp/mnt/data_persist/oc-bench-access-fw74"
            bench_dir.mkdir(parents=True, mode=0o700)
            bench_keys = bench_dir / "authorized_keys.cmu"
            bench_keys.write_text("ssh-rsa BENCHKEY bench@host\n")

            orig_runlogin = (root / "usr/bin/runlogin").read_bytes()
            orig_sshd = (root / "etc/ssh/sshd_config").read_bytes()

            # Mount a FAT32 USB volume with an owner public key for Developer SSH testing.
            vol = root / "tmp/mnt/sda1"
            vol.mkdir(parents=True, exist_ok=True)
            (root / "proc/self/mounts").write_text(
                (root / "proc/self/mounts").read_text()
                + "/dev/sda1 /tmp/mnt/sda1 vfat rw,noatime 0 0\n"
            )
            (vol / "open-connect.pub").write_text(
                "ecdsa-sha2-nistp256 AAAAE2VjZHNhLXNoYTItbmlzdHAyNTYAAAAIbmlzdHAyNTYAAABBtestkey== dev@host\n"
            )

            # 1) Fresh install WITHOUT factoryResetNum.txt -> captures reset-count="0\n" on active snap,
            #    leaves base snap without reset-count, and seals current/reset-count in boot.plan.
            p0, r0 = self._call_api(api_bin, usb_sess, "-", "install", env=env)
            self.assertEqual(p0.returncode, 0, (r0, p0.stderr))
            rec = (data / "record").read_text().strip().split("|")
            pkg_id, base_id, snap1 = rec[3], rec[4], rec[5]
            pkg_dir = data / "packages" / pkg_id
            rc_file = data / "snapshots" / snap1 / "reset-count"
            self.assertTrue(rc_file.is_file())
            self.assertEqual(rc_file.stat().st_mode & 0o777, 0o600)
            self.assertEqual(rc_file.read_text(), "0\n")
            self.assertIn(
                "current/reset-count|@/reset-count|",
                (data / "snapshots" / snap1 / "boot.plan").read_text(),
            )
            self.assertFalse((data / "snapshots" / base_id / "reset-count").exists())
            self.assertEqual(nv_key.read_text(), "disable\n")

            # Prepare RAM-copied install binary for --boot-recover invocations.
            rec_exec = ram / ".recover-fr56"
            rec_exec.mkdir(mode=0o700)
            inst_ram = rec_exec / "install"
            shutil.copyfile(pkg_dir / "install", inst_ram)
            inst_ram.chmod(0o700)

            boot_seq = [1]

            def cold_ram():
                boot_seq[0] += 1
                (root / "proc/sys/kernel/random/boot_id").write_text(
                    f"{boot_seq[0]:08x}-1234-1234-1234-123456789abc\n"
                )
                for child in ram.iterdir():
                    if child.name in ("lock", ".recover-fr56", "sessions"):
                        continue
                    if child.is_dir() and not child.is_symlink():
                        shutil.rmtree(child)
                    else:
                        child.unlink()
                (ram / "usb-runtime").symlink_to(usb_sess)

            def open_settings_session(tag: str) -> Path:
                sess = ram / f"sessions/session-set-{tag}"
                if sess.exists():
                    shutil.rmtree(sess)
                sess.mkdir(parents=True, mode=0o700)
                for nm in ("files.sha256", "api", "VERSION", "console.sh"):
                    shutil.copyfile(pkg_dir / nm, sess / nm)
                    (sess / nm).chmod(0o700 if nm == "api" else 0o600)
                if (ram / "runtime").is_symlink() or (ram / "runtime").exists():
                    (ram / "runtime").unlink()
                (ram / "runtime").symlink_to(sess)
                return sess

            def run_select_gated():
                r_fd, w_fd = os.pipe()
                try:
                    proc = subprocess.run(
                        [str(bs_bin), "select-gated", str(root)],
                        env=env,
                        stdout=w_fd,
                        stderr=subprocess.PIPE,
                        timeout=15,
                    )
                    os.close(w_fd)
                    w_fd = -1
                    frame = os.read(r_fd, 8).decode("ascii", errors="replace")
                    return proc.returncode, frame
                finally:
                    if w_fd >= 0:
                        os.close(w_fd)
                    os.close(r_fd)

            def run_boot_recover():
                return subprocess.run(
                    [str(inst_ram), "--boot-recover", str(pkg_dir), str(rec_exec)],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=15,
                )

            # First normal boot succeeds ('G' / 0) and enables Settings session.
            rc_boot, frame = run_select_gated()
            self.assertEqual((rc_boot, frame), (0, "G"))
            set_sess = open_settings_session("s1")

            # Enable non-default settings: pandora=0, carplay-hd=1, import SSH key, uart=1, ssh=1.
            cur_rev = (data / "record").read_text().strip().split("|")[5]
            p, r = self._call_api(
                set_sess / "api", set_sess, cur_rev, "set", "pandora", "1", "0", env=env
            )
            self.assertEqual(p.returncode, 0, (r, p.stderr))
            p, r = self._call_api(
                set_sess / "api", set_sess, r["revision"], "set", "carplay-hd", "0", "1", env=env
            )
            self.assertEqual(p.returncode, 0, (r, p.stderr))
            p, r = self._call_api(set_sess / "api", set_sess, r["revision"], "import", env=env)
            self.assertEqual(p.returncode, 0, (r, p.stderr))
            imported_key = r["key"]
            self.assertEqual(len(imported_key), 64)
            key_file = data / "keys" / f"{imported_key}.cmu"
            self.assertTrue(key_file.is_file())
            p, r = self._call_api(
                set_sess / "api", set_sess, r["revision"], "set", "uart", "0", "1", env=env
            )
            self.assertEqual(p.returncode, 0, (r, p.stderr))
            p, r = self._call_api(
                set_sess / "api", set_sess, r["revision"], "set", "ssh", "0", "1", env=env
            )
            self.assertEqual(p.returncode, 0, (r, p.stderr))
            self.assertNotEqual((root / "usr/bin/runlogin").read_bytes(), orig_runlogin)
            self.assertNotEqual((root / "etc/ssh/sshd_config").read_bytes(), orig_sshd)
            self.assertEqual(
                (data / "snapshots" / r["revision"] / "reset-count").read_text(), "0\n"
            )

            # 2) Simulate Mazda Factory Reset #1 (touch=1: NVRAM disable -> absent, factoryResetNum.txt -> "1\n").
            cold_ram()
            fr_file.write_text("1\n")
            nv_key.unlink()
            pre_rec = (data / "record").read_text().strip().split("|")
            rc_gate, frame = run_select_gated()
            self.assertEqual((rc_gate, frame), (95, "J"))
            # Budget must NOT have been debited before --boot-recover!
            self.assertEqual((data / "record").read_text().strip().split("|")[9], pre_rec[9])

            br1 = run_boot_recover()
            self.assertEqual(br1.returncode, 0, br1.stdout + br1.stderr)
            rec_after = (data / "record").read_text().strip().split("|")
            self.assertEqual(rec_after[1], "active")
            self.assertEqual(rec_after[9:13], ["3", "-", "-", "-"])
            snap_fr1 = data / "snapshots" / rec_after[5]
            self.assertEqual((snap_fr1 / "reset-count").read_text(), "1\n")
            cfg_fr1 = (snap_fr1 / "config").read_text()
            for flag in (
                "touch=0",
                "warning=0",
                "base=0",
                "wireless=0",
                "aa-density=0",
                "aa-touch=0",
                "aa-wireless=0",
                "carplay-autoshow=0",
                "carplay-enhanced=0",
                "carplay-hd=0",
                "source-order=0",
                "menu-loop=0",
                "hold-scroll=0",
                "hud-nav=0",
                "prefer-wireless=0",
                "nvram=absent",
                "service.android-auto=1",
                "service.pandora=1",
                "service.siriusxm=1",
            ):
                self.assertIn(flag + "\n", cfg_fr1, cfg_fr1)
            self.assertTrue((snap_fr1 / "access").read_text().startswith("0|0|-|"))
            self.assertEqual((root / "usr/bin/runlogin").read_bytes(), orig_runlogin)
            self.assertEqual((root / "etc/ssh/sshd_config").read_bytes(), orig_sshd)
            self.assertFalse(nv_key.exists())
            self.assertFalse(key_file.exists(), "orphaned Developer SSH key must be pruned")
            self.assertEqual(bench_keys.read_text(), "ssh-rsa BENCHKEY bench@host\n")

            # Immediate boot-select select on the SAME boot succeeds (budget 3 -> 2, zero optional features staged).
            bs1 = subprocess.run([str(bs_bin), "select", str(root)], env=env, capture_output=True)
            self.assertEqual(bs1.returncode, 0, bs1.stderr)
            self.assertEqual((data / "record").read_text().strip().split("|")[9], "2")
            self.assertTrue((ram / "selected").is_file())
            self.assertTrue((ram / "feature/settings.js").is_file())
            self.assertFalse((ram / "feature/carplay-dialog.so").exists())
            self.assertFalse((ram / "feature/aa.so").exists())
            self.assertFalse((ram / "feature/touch-disable.so").exists())

            # 3) Consecutive Factory Reset #2 with touch=0 (NO NVRAM change) and budget=1 + CRLF "\r\n"!
            set_sess2 = open_settings_session("s2")
            p, r = self._call_api(
                set_sess2 / "api", set_sess2, rec_after[5], "set", "warning", "0", "1", env=env
            )
            self.assertEqual(p.returncode, 0, (r, p.stderr))
            self.assertEqual(
                (data / "snapshots" / r["revision"] / "reset-count").read_text(), "1\n"
            )
            rec_b1 = (data / "record").read_text().strip().split("|")
            rec_b1[9] = "1"
            (data / "record").write_text("|".join(rec_b1) + "\n")

            cold_ram()
            fr_file.write_bytes(b"2\r\n")
            self.assertEqual(run_select_gated(), (95, "J"))
            self.assertEqual((data / "record").read_text().strip().split("|")[9], "1")
            br2 = run_boot_recover()
            self.assertEqual(br2.returncode, 0, br2.stdout + br2.stderr)
            rec_fr2 = (data / "record").read_text().strip().split("|")
            self.assertEqual(rec_fr2[9:13], ["3", "-", "-", "-"])
            self.assertEqual((data / "snapshots" / rec_fr2[5] / "reset-count").read_text(), "2\n")
            self.assertIn("warning=0\n", (data / "snapshots" / rec_fr2[5] / "config").read_text())
            self.assertEqual(
                subprocess.run(
                    [str(bs_bin), "select", str(root)], env=env, capture_output=True
                ).returncode,
                0,
            )
            self.assertEqual((data / "record").read_text().strip().split("|")[9], "2")

            # 4) Factory Reset #3 with touch=2 (no NVRAM change) and bare integer "3" (no newline).
            set_sess3 = open_settings_session("s3")
            p, r = self._call_api(
                set_sess3 / "api", set_sess3, rec_fr2[5], "set", "touch", "0", "2", env=env
            )
            self.assertEqual(p.returncode, 0, (r, p.stderr))
            self.assertEqual(
                (data / "snapshots" / r["revision"] / "reset-count").read_text(), "2\n"
            )
            cold_ram()
            fr_file.write_bytes(b"3")
            self.assertEqual(run_select_gated(), (95, "J"))
            self.assertEqual(run_boot_recover().returncode, 0)
            rec_fr3 = (data / "record").read_text().strip().split("|")
            self.assertEqual((data / "snapshots" / rec_fr3[5] / "reset-count").read_text(), "3\n")
            self.assertIn("touch=0\n", (data / "snapshots" / rec_fr3[5] / "config").read_text())
            self.assertEqual(
                subprocess.run(
                    [str(bs_bin), "select", str(root)], env=env, capture_output=True
                ).returncode,
                0,
            )

            # 5) Factory Reset #4 with touch=3 while already in 3-strike stock fallback (budget=0)!
            set_sess4 = open_settings_session("s4")
            p, r = self._call_api(
                set_sess4 / "api", set_sess4, rec_fr3[5], "set", "touch", "0", "3", env=env
            )
            self.assertEqual(p.returncode, 0, (r, p.stderr))
            self.assertEqual(nv_key.read_text(), "disable\n")
            rec_b0 = (data / "record").read_text().strip().split("|")
            rec_b0[9] = "0"
            (data / "record").write_text("|".join(rec_b0) + "\n")
            cold_ram()
            # Budget=0 normal fallback reverts NVRAM to absent and boots stock (exit 2), keeping reset-count=3.
            self.assertEqual(run_boot_recover().returncode, 0)
            self.assertFalse(nv_key.exists())
            rec_fb = (data / "record").read_text().strip().split("|")
            self.assertEqual((data / "snapshots" / rec_fb[5] / "reset-count").read_text(), "3\n")
            self.assertEqual(
                subprocess.run(
                    [str(bs_bin), "select", str(root)], env=env, capture_output=True
                ).returncode,
                2,
            )
            # Now Mazda Factory Reset increments 3 -> 4 while in budget=0 fallback -> rescues cleanly!
            cold_ram()
            fr_file.write_text("4\n")
            self.assertEqual(run_select_gated(), (95, "J"))
            self.assertEqual(run_boot_recover().returncode, 0)
            rec_fr4 = (data / "record").read_text().strip().split("|")
            self.assertEqual(rec_fr4[9:13], ["3", "-", "-", "-"])
            self.assertEqual((data / "snapshots" / rec_fr4[5] / "reset-count").read_text(), "4\n")
            self.assertIn("touch=0\n", (data / "snapshots" / rec_fr4[5] / "config").read_text())
            self.assertEqual(
                subprocess.run(
                    [str(bs_bin), "select", str(root)], env=env, capture_output=True
                ).returncode,
                0,
            )

            # 6) Clean Uninstall immediately after Factory Reset recovery!
            p_un, r_un = self._call_api(api_bin, usb_sess, rec_fr4[5], "uninstall", env=env)
            self.assertEqual(p_un.returncode, 0, (r_un, p_un.stderr))
            self.assertFalse(data.exists())
            self.assertFalse(bs_bin.exists())

            # 7) Fresh install WITH pre-existing factoryResetNum.txt="7\n" captures 7 and boots cleanly.
            cold_ram()
            fr_file.write_text("7\n")
            p_f7, r_f7 = self._call_api(api_bin, usb_sess, "-", "install", env=env)
            self.assertEqual(p_f7.returncode, 0, (r_f7, p_f7.stderr))
            self.assertEqual(
                (data / "snapshots" / r_f7["revision"] / "reset-count").read_text(), "7\n"
            )
            self.assertEqual(run_select_gated(), (0, "G"))

    def test_factory_reset_edge_cases_fail_closed_legacy_and_defense_in_depth(self):
        """Cover malformed/symlinked factoryResetNum.txt fail-closed, torn counter NVRAM fallback,
        pending OC1|set + reset vs nvram_changed fail-closed, foreign NVRAM tamper fail-closed,
        direct USB Uninstall/Recover/Upgrade without boot-recover, and pre-#56 legacy baselines."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            ram, data, usb_sess, env = self._build_fixture(root)
            api_bin = usb_sess / "api"
            bs_bin = root / "usr/bin/open-connect-boot-select"
            nv_key = root / "sys/class/nvram/nv-config/keys/lvds_speed_restriction"
            fr_file = root / "tmp/mnt/data_persist/factoryResetNum.txt"

            p0, r0 = self._call_api(api_bin, usb_sess, "-", "install", env=env)
            self.assertEqual(p0.returncode, 0, (r0, p0.stderr))
            rec = (data / "record").read_text().strip().split("|")
            pkg_id, snap1 = rec[3], rec[5]
            pkg_dir = data / "packages" / pkg_id
            rec_exec = ram / ".recover-edge"
            rec_exec.mkdir(mode=0o700)
            inst_ram = rec_exec / "install"
            shutil.copyfile(pkg_dir / "install", inst_ram)
            inst_ram.chmod(0o700)

            boot_seq = [1]

            def cold_ram():
                boot_seq[0] += 1
                (root / "proc/sys/kernel/random/boot_id").write_text(
                    f"{boot_seq[0]:08x}-5656-1234-1234-123456789abc\n"
                )
                for child in ram.iterdir():
                    if child.name in ("lock", ".recover-edge", "sessions"):
                        continue
                    if child.is_dir() and not child.is_symlink():
                        shutil.rmtree(child)
                    else:
                        child.unlink()
                (ram / "usb-runtime").symlink_to(usb_sess)

            def open_settings_session(tag: str, pdir: Path = pkg_dir) -> Path:
                sess = ram / f"sessions/session-edge-{tag}"
                if sess.exists():
                    shutil.rmtree(sess)
                sess.mkdir(parents=True, mode=0o700)
                for nm in ("files.sha256", "api", "VERSION", "console.sh"):
                    shutil.copyfile(pdir / nm, sess / nm)
                    (sess / nm).chmod(0o700 if nm == "api" else 0o600)
                if (ram / "runtime").is_symlink() or (ram / "runtime").exists():
                    (ram / "runtime").unlink()
                (ram / "runtime").symlink_to(sess)
                return sess

            def run_boot_recover(pdir: Path = pkg_dir):
                shutil.copyfile(pdir / "install", inst_ram)
                inst_ram.chmod(0o700)
                return subprocess.run(
                    [str(inst_ram), "--boot-recover", str(pdir), str(rec_exec)],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=15,
                )

            # Boot once and switch touch=1 -> 0 (keeping warning=1, nvram=absent) to test malformed counter files.
            self.assertEqual(
                subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode, 0
            )
            s1 = open_settings_session("m1")
            p, r = self._call_api(s1 / "api", s1, snap1, "set", "touch", "1", "0", env=env)
            self.assertEqual(p.returncode, 0, (r, p.stderr))
            snap_t0 = r["revision"]
            self.assertIn("warning=1\n", (data / "snapshots" / snap_t0 / "config").read_text())

            # 1) Malformed / symlinked / oversized / negative / multi-line / empty factoryResetNum.txt:
            #    oc_factory_reset_count_at MUST fail closed (never parse symlink target "999",
            #    never wipe user prefs, never crash normal boots).
            decoy = root / "tmp/mnt/data_persist/decoy.txt"
            decoy.write_text("999\n")
            bad_cases = [
                ("symlink", "symlink"),
                ("directory", "dir"),
                ("non_numeric", b"abc\n"),
                ("negative", b"-1\n"),
                ("plus_sign", b"+1\n"),
                ("leading_space", b" 1\n"),
                ("trailing_space", b"1 \n"),
                ("leading_tab", b"\t1\n"),
                ("blank_lf", b"\n"),
                ("blank_crlf", b"\r\n"),
                ("double_lf", b"1\n\n"),
                ("embedded_nul_lf", b"1\x00\n"),
                ("embedded_nul_mid", b"1\x002\n"),
                ("multiline", b"1\n2\n"),
                ("uint64_max_plus_1", b"18446744073709551616\n"),
                ("overflow", b"99999999999999999999999\n"),
                ("oversized", b"1" + b"0" * 40 + b"\n"),
                ("empty", b""),
                ("bare_cr", b"1\r"),
            ]
            for label, payload in bad_cases:
                if fr_file.is_symlink() or fr_file.is_file():
                    fr_file.unlink()
                elif fr_file.is_dir():
                    shutil.rmtree(fr_file)
                if payload == "symlink":
                    fr_file.symlink_to(decoy)
                elif payload == "dir":
                    fr_file.mkdir(mode=0o700)
                else:
                    fr_file.write_bytes(payload)
                cold_ram()
                # Replenish budget so repeated boots stay selected.
                rec_cur = (data / "record").read_text().strip().split("|")
                rec_cur[9] = "3"
                (data / "record").write_text("|".join(rec_cur) + "\n")
                self.assertEqual(
                    subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode,
                    0,
                    f"malformed {label} must not trip normal boot",
                )
                # Invoking --boot-recover directly must NOT falsely trigger factory reset either.
                cold_ram()
                self.assertEqual(run_boot_recover().returncode, 0, f"boot-recover on {label}")
                cur_after = (data / "record").read_text().strip().split("|")[5]
                self.assertIn(
                    "warning=1\n",
                    (data / "snapshots" / cur_after / "config").read_text(),
                    f"malformed {label} must not falsely reset user prefs",
                )
            fr_file.unlink()
            decoy.unlink()

            # 2) jci-factoryreset.sh-style /data wipe without factoryResetNum.txt or NVRAM change
            #    leaves normal boot and prefs completely unaffected.
            data_wipe = root / "tmp/mnt/data"
            data_wipe.mkdir(parents=True, exist_ok=True)
            cold_ram()
            self.assertEqual(
                subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode, 0
            )
            self.assertIn(
                "warning=1\n",
                (
                    data
                    / "snapshots"
                    / (data / "record").read_text().strip().split("|")[5]
                    / "config"
                ).read_text(),
            )

            # 3) Torn (empty) factoryResetNum.txt + NVRAM "disable" -> "absent" fallback recovers cleanly.
            s2 = open_settings_session("m2")
            cur_id = (data / "record").read_text().strip().split("|")[5]
            p, r = self._call_api(s2 / "api", s2, cur_id, "set", "touch", "0", "1", env=env)
            self.assertEqual(p.returncode, 0, (r, p.stderr))
            self.assertEqual(nv_key.read_text(), "disable\n")
            cold_ram()
            fr_file.write_bytes(b"")  # torn write
            nv_key.unlink()
            self.assertEqual(
                subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode, 95
            )
            self.assertEqual(run_boot_recover().returncode, 0)
            rec_torn = (data / "record").read_text().strip().split("|")
            self.assertEqual((data / "snapshots" / rec_torn[5] / "reset-count").read_text(), "0\n")
            self.assertIn("touch=0\n", (data / "snapshots" / rec_torn[5] / "config").read_text())
            self.assertIn("warning=0\n", (data / "snapshots" / rec_torn[5] / "config").read_text())
            self.assertEqual(
                subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode, 0
            )
            fr_file.unlink()

            # 4) Foreign NVRAM tamper (writing "enable" when base is "absent") STILL fails closed!
            nv_key.write_text("enable\n")
            cold_ram()
            self.assertEqual(
                subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode, 95
            )
            self.assertNotEqual(run_boot_recover().returncode, 0)
            p_st, r_st = self._call_api(api_bin, usb_sess, "-", "status", env=env)
            self.assertEqual(p_st.returncode, 0, r_st)
            self.assertTrue(r_st["conflict"])
            p_un_bad, r_un_bad = self._call_api(
                api_bin, usb_sess, rec_torn[5], "uninstall", env=env
            )
            self.assertNotEqual(p_un_bad.returncode, 0)
            self.assertEqual(r_un_bad["error"], "state_changed")
            nv_key.unlink()

            # 5) Pending OC1|set (b->nvram=disable, a->nvram=disable):
            #    (a) NVRAM cleared to absent WITHOUT factoryResetNum.txt increment -> MUST fail with nvram_changed!
            #    (b) NVRAM tampered to "enable" EVEN WITH factoryResetNum.txt increment -> MUST fail with nvram_changed!
            #    (c) Genuine Factory Reset (factoryResetNum.txt=1 + NVRAM absent) -> settles & reconciles!
            cold_ram()
            self.assertEqual(
                subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode, 0
            )
            s3 = open_settings_session("m3")
            cur_id = (data / "record").read_text().strip().split("|")[5]
            p, r = self._call_api(s3 / "api", s3, cur_id, "set", "touch", "0", "1", env=env)
            self.assertEqual(p.returncode, 0, (r, p.stderr))
            # Use uart 0->1 with OC_BOOT_CUT="root_publish_staged" to leave a real pending OC1|set with both snaps nvram=disable.
            p_cut = subprocess.run(
                [str(s3 / "api"), "--handle", str(s3), r["revision"], "set", "uart", "0", "1"],
                env={**env, "OC_BOOT_CUT": "root_publish_staged"},
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertNotEqual(p_cut.returncode, 0)
            rec_p = (data / "record").read_text().strip().split("|")
            self.assertEqual(rec_p[1], "set")
            # (a) NVRAM cleared without factoryResetNum.txt increment -> MUST fail with nvram_changed!
            nv_key.unlink()
            p_nc, r_nc = self._call_api(api_bin, usb_sess, rec_p[2], "recover", env=env)
            self.assertNotEqual(p_nc.returncode, 0)
            self.assertEqual(r_nc["error"], "nvram_changed")
            # (b) Foreign NVRAM "enable" even with factoryResetNum.txt=1 -> MUST fail with nvram_changed!
            fr_file.write_text("1\n")
            nv_key.write_text("enable\n")
            p_nc2, r_nc2 = self._call_api(api_bin, usb_sess, rec_p[2], "recover", env=env)
            self.assertNotEqual(p_nc2.returncode, 0)
            self.assertEqual(r_nc2["error"], "nvram_changed")
            # (c) Genuine Factory Reset (factoryResetNum.txt=1 + NVRAM absent) -> reboot remounts / ro,noatime,
            #     --boot-recover settles pending set & resets all prefs + uart/ssh=0!
            nv_key.unlink()
            (root / "proc/self/mounts").write_text(
                (root / "proc/self/mounts").read_text().replace("rw,noatime", "ro,noatime", 1)
            )
            cold_ram()
            br_pend = run_boot_recover()
            self.assertEqual(br_pend.returncode, 0, br_pend.stdout + br_pend.stderr)
            rec_pf = (data / "record").read_text().strip().split("|")
            self.assertEqual(rec_pf[1], "active")
            self.assertEqual(rec_pf[9:13], ["3", "-", "-", "-"])
            self.assertEqual((data / "snapshots" / rec_pf[5] / "reset-count").read_text(), "1\n")
            self.assertIn("touch=0\n", (data / "snapshots" / rec_pf[5] / "config").read_text())
            self.assertFalse(nv_key.exists())
            self.assertEqual(
                subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode, 0
            )

            # 6) Defense-in-depth: USB recover (OP_RECOVER) and USB upgrade (oc_install_run)
            #    directly after Factory Reset WITHOUT running --boot-recover!
            s4 = open_settings_session("m4")
            p, r = self._call_api(s4 / "api", s4, rec_pf[5], "set", "touch", "0", "1", env=env)
            self.assertEqual(p.returncode, 0, (r, p.stderr))
            p, r = self._call_api(
                s4 / "api", s4, r["revision"], "set", "warning", "0", "1", env=env
            )
            self.assertEqual(p.returncode, 0, (r, p.stderr))
            pre_rec_rev = r["revision"]
            cold_ram()
            fr_file.write_text("2\n")
            nv_key.unlink()
            # status - reports conflict=True before recovery; OP_RECOVER resolves it cleanly!
            p_st2, r_st2 = self._call_api(api_bin, usb_sess, "-", "status", env=env)
            self.assertEqual(p_st2.returncode, 0, r_st2)
            self.assertTrue(r_st2["conflict"])
            p_rec, r_rec = self._call_api(api_bin, usb_sess, pre_rec_rev, "recover", env=env)
            self.assertEqual(p_rec.returncode, 0, (r_rec, p_rec.stderr))
            self.assertFalse(r_rec["conflict"])
            self.assertEqual(r_rec["touch"], 0)
            self.assertEqual(r_rec["warning"], 0)
            self.assertEqual(
                (data / "snapshots" / r_rec["revision"] / "reset-count").read_text(), "2\n"
            )
            self.assertEqual(
                subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode, 0
            )

            # 7) Pre-#56 legacy snapshot (no reset-count):
            #    (a) touch=0 legacy snapshot with factoryResetNum.txt="5\n" does NOT false-positive on boot,
            #        and USB upgrade stamps reset-count="5\n"!
            #    (b) touch=1 legacy snapshot hit by Factory Reset BEFORE upgrade recovers via --boot-recover
            #        and stamps reset-count="6\n"!
            cur_snap = (data / "record").read_text().strip().split("|")[5]
            old_dir = data / "snapshots" / cur_snap
            (old_dir / "reset-count").unlink()
            (old_dir / "boot.plan").unlink()
            (old_dir / "files.sha256").unlink()
            mf = "".join(f"{sha(f.read_bytes())}  {f.name}\n" for f in sorted(old_dir.iterdir()))
            (old_dir / "files.sha256").write_text(mf)
            legacy_id = sha(mf.encode())
            old_dir.rename(data / "snapshots" / legacy_id)
            rec_leg = (data / "record").read_text().strip().split("|")
            rec_leg[5] = legacy_id
            (data / "record").write_text("|".join(rec_leg) + "\n")
            cold_ram()
            # Seal legacy snapshot without reset-count via --boot-recover (no reset triggered!).
            fr_file.write_text("5\n")
            self.assertEqual(run_boot_recover().returncode, 0)
            rec_leg2 = (data / "record").read_text().strip().split("|")
            self.assertFalse((data / "snapshots" / rec_leg2[5] / "reset-count").exists())
            self.assertEqual(
                subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode, 0
            )

            # USB upgrade from pre-#56 legacy snapshot stamps reset-count="5\n".
            usb2 = ram / "sessions/session-usb-fr56-up"
            shutil.copytree(
                usb_sess, usb2, symlinks=False, ignore=shutil.ignore_patterns("admitted")
            )
            usb2.chmod(0o700)
            (usb2 / "VERSION").write_text("0.4.0-fr56\n")
            (usb2 / "files.sha256").unlink()
            (usb2 / "token").unlink()
            mf2 = "".join(f"{sha(f.read_bytes())}  {f.name}\n" for f in sorted(usb2.iterdir()))
            (usb2 / "files.sha256").write_text(mf2)
            (usb2 / "files.sha256").chmod(0o600)
            (usb2 / "token").write_text(TOKEN + "\n")
            (usb2 / "token").chmod(0o600)
            (ram / "usb-runtime").unlink()
            (ram / "usb-runtime").symlink_to(usb2)

            p_up, r_up = self._call_api(usb2 / "api", usb2, rec_leg2[5], "install", env=env)
            self.assertEqual(p_up.returncode, 0, (r_up, p_up.stderr))
            self.assertEqual(
                (data / "snapshots" / r_up["revision"] / "reset-count").read_text(), "5\n"
            )
            pkg2_dir = data / "packages" / (data / "record").read_text().strip().split("|")[3]

            # (b) Legacy touch=1 snapshot hit by Factory Reset BEFORE upgrade recovers via --boot-recover!
            cold_ram()
            (ram / "usb-runtime").unlink()
            (ram / "usb-runtime").symlink_to(usb2)
            self.assertEqual(
                subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode, 0
            )
            s5 = open_settings_session("m5", pdir=pkg2_dir)
            p, r = self._call_api(
                s5 / "api", s5, r_up["revision"], "set", "touch", "0", "1", env=env
            )
            self.assertEqual(p.returncode, 0, (r, p.stderr))
            t1_dir = data / "snapshots" / r["revision"]
            (t1_dir / "reset-count").unlink()
            (t1_dir / "boot.plan").unlink()
            (t1_dir / "files.sha256").unlink()
            mf_t1 = "".join(f"{sha(f.read_bytes())}  {f.name}\n" for f in sorted(t1_dir.iterdir()))
            (t1_dir / "files.sha256").write_text(mf_t1)
            leg_t1_id = sha(mf_t1.encode())
            t1_dir.rename(data / "snapshots" / leg_t1_id)
            rec_lt1 = (data / "record").read_text().strip().split("|")
            rec_lt1[5] = leg_t1_id
            (data / "record").write_text("|".join(rec_lt1) + "\n")
            cold_ram()
            (ram / "usb-runtime").unlink()
            (ram / "usb-runtime").symlink_to(usb2)
            fr_file.write_text("6\n")
            nv_key.unlink()
            self.assertEqual(
                subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode, 95
            )
            self.assertEqual(run_boot_recover(pdir=pkg2_dir).returncode, 0)
            rec_lt1_after = (data / "record").read_text().strip().split("|")
            self.assertEqual(
                (data / "snapshots" / rec_lt1_after[5] / "reset-count").read_text(), "6\n"
            )
            self.assertIn(
                "touch=0\n", (data / "snapshots" / rec_lt1_after[5] / "config").read_text()
            )
            self.assertEqual(
                subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode, 0
            )

            # 8) Defense-in-depth: Direct USB Uninstall WITHOUT --boot-recover, both for
            #    base->nvram=="absent" AND base->nvram=="enable"!
            s6 = open_settings_session("m6", pdir=pkg2_dir)
            p, r = self._call_api(
                s6 / "api", s6, rec_lt1_after[5], "set", "touch", "0", "1", env=env
            )
            self.assertEqual(p.returncode, 0, (r, p.stderr))
            cold_ram()
            (ram / "usb-runtime").unlink()
            (ram / "usb-runtime").symlink_to(usb2)
            fr_file.write_text("7\n")
            nv_key.unlink()
            # Uninstall directly without --boot-recover!
            p_du, r_du = self._call_api(usb2 / "api", usb2, r["revision"], "uninstall", env=env)
            self.assertEqual(p_du.returncode, 0, (r_du, p_du.stderr))
            self.assertFalse(data.exists())
            self.assertFalse(nv_key.exists())

            # Now test base->nvram=="enable": fresh install with NVRAM="enable", then Factory Reset
            # clears NVRAM to "absent", then direct USB Uninstall restores NVRAM="enable" cleanly!
            cold_ram()
            nv_key.write_text("enable\n")
            p_en, r_en = self._call_api(api_bin, usb_sess, "-", "install", env=env)
            self.assertEqual(p_en.returncode, 0, (r_en, p_en.stderr))
            self.assertEqual(nv_key.read_text(), "disable\n")
            fr_file.write_text("8\n")
            nv_key.unlink()
            # First verify --boot-recover restores base->nvram=="enable" when base had "enable"!
            rec_en = (data / "record").read_text().strip().split("|")
            self.assertEqual(run_boot_recover(pdir=data / "packages" / rec_en[3]).returncode, 0)
            self.assertEqual(nv_key.read_text(), "enable\n")
            self.assertEqual(
                subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode, 0
            )
            # Clear NVRAM again (9th reset), skip --boot-recover, and verify direct USB Uninstall restores "enable"!
            rec_en2 = (data / "record").read_text().strip().split("|")
            cold_ram()
            fr_file.write_text("9\n")
            nv_key.unlink()
            p_du2, r_du2 = self._call_api(api_bin, usb_sess, rec_en2[5], "uninstall", env=env)
            self.assertEqual(p_du2.returncode, 0, (r_du2, p_du2.stderr))
            self.assertFalse(data.exists())
            self.assertEqual(nv_key.read_text(), "enable\n")

            # 9) Defense-in-depth: Direct USB Upgrade (oc_install_run) after Factory Reset WITHOUT --boot-recover!
            cold_ram()
            nv_key.unlink()
            p_i3, r_i3 = self._call_api(api_bin, usb_sess, "-", "install", env=env)
            self.assertEqual(p_i3.returncode, 0, (r_i3, p_i3.stderr))
            self.assertEqual(nv_key.read_text(), "disable\n")
            fr_file.write_text("10\n")
            nv_key.unlink()
            (ram / "usb-runtime").unlink()
            (ram / "usb-runtime").symlink_to(usb2)
            p_up2, r_up2 = self._call_api(usb2 / "api", usb2, r_i3["revision"], "install", env=env)
            self.assertEqual(p_up2.returncode, 0, (r_up2, p_up2.stderr))
            self.assertEqual(r_up2["touch"], 0)
            self.assertEqual(r_up2["warning"], 0)
            self.assertEqual(
                (data / "snapshots" / r_up2["revision"] / "reset-count").read_text(), "10\n"
            )
            self.assertFalse(nv_key.exists())

    def test_factory_reset_parser_symlink_parent_and_leading_zeros(self):
        """Verify symlinked tmp/mnt/data_persist fails closed, UINT64_MAX & OEM leading zeros
        parse cleanly, and Open Connect's own canonical reset-count rejects leading zeros."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            ram, data, usb_sess, env = self._build_fixture(root)
            api_bin = usb_sess / "api"
            bs_bin = root / "usr/bin/open-connect-boot-select"
            fr_file = root / "tmp/mnt/data_persist/factoryResetNum.txt"

            p0, r0 = self._call_api(api_bin, usb_sess, "-", "install", env=env)
            self.assertEqual(p0.returncode, 0, (r0, p0.stderr))
            rec = (data / "record").read_text().strip().split("|")
            pkg_id, snap1 = rec[3], rec[5]
            pkg_dir = data / "packages" / pkg_id
            rec_exec = ram / ".recover-parse"
            rec_exec.mkdir(mode=0o700)
            inst_ram = rec_exec / "install"
            shutil.copyfile(pkg_dir / "install", inst_ram)
            inst_ram.chmod(0o700)

            boot_seq = [1]

            def cold_ram():
                boot_seq[0] += 1
                (root / "proc/sys/kernel/random/boot_id").write_text(
                    f"{boot_seq[0]:08x}-7777-1234-1234-123456789abc\n"
                )
                for child in ram.iterdir():
                    if child.name in ("lock", ".recover-parse", "sessions"):
                        continue
                    if child.is_dir() and not child.is_symlink():
                        shutil.rmtree(child)
                    else:
                        child.unlink()
                (ram / "usb-runtime").symlink_to(usb_sess)

            # Boot once and switch touch=0 (warning=1, nvram=absent) so counter is the sole trigger.
            self.assertEqual(
                subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode, 0
            )
            set_sess = ram / "sessions/session-parse-s1"
            set_sess.mkdir(parents=True, mode=0o700)
            for nm in ("files.sha256", "api", "VERSION", "console.sh"):
                shutil.copyfile(pkg_dir / nm, set_sess / nm)
                (set_sess / nm).chmod(0o700 if nm == "api" else 0o600)
            (ram / "runtime").symlink_to(set_sess)
            p, r = self._call_api(
                set_sess / "api", set_sess, snap1, "set", "touch", "1", "0", env=env
            )
            self.assertEqual(p.returncode, 0, (r, p.stderr))
            snap_t0 = r["revision"]
            self.assertIn("warning=1\n", (data / "snapshots" / snap_t0 / "config").read_text())

            # (a) Symlinked tmp/mnt/data_persist parent directory fails closed!
            dp = root / "tmp/mnt/data_persist"
            real_dp = root / "real_data_persist"
            dp.rename(real_dp)
            (real_dp / "factoryResetNum.txt").write_text("999\n")
            dp.symlink_to(real_dp)
            try:
                cold_ram()
                # Symlinked tmp/mnt/data_persist fails closed across boot-select, --boot-recover,
                # and api (invalid_persistence_path), leaving user prefs completely untouched!
                self.assertEqual(
                    subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode, 95
                )
                self.assertNotEqual(
                    subprocess.run(
                        [str(inst_ram), "--boot-recover", str(pkg_dir), str(rec_exec)],
                        env=env,
                        capture_output=True,
                        timeout=15,
                    ).returncode,
                    0,
                )
                p_bad, r_bad = self._call_api(api_bin, usb_sess, "-", "status", env=env)
                self.assertNotEqual(p_bad.returncode, 0)
                self.assertEqual(r_bad["error"], "invalid_persistence_path")

                # Even with OC_HOST_DATA bypassing data dir lookup, symlinked tmp/mnt/data_persist
                # STILL fails closed in api and --boot-recover and never wipes warning=1!
                env_hd = {**env, "OC_HOST_DATA": str(real_dp / "open-connect")}
                p_st, r_st = self._call_api(api_bin, usb_sess, "-", "status", env=env_hd)
                self.assertNotEqual(p_st.returncode, 0)
                self.assertEqual(r_st["error"], "invalid_persistence_path")
                br_hd = subprocess.run(
                    [
                        str(inst_ram),
                        "--boot-recover",
                        str(real_dp / "open-connect/packages" / pkg_id),
                        str(rec_exec),
                    ],
                    env=env_hd,
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                self.assertNotEqual(br_hd.returncode, 0)
                cur_after_sym = (real_dp / "open-connect/record").read_text().strip().split("|")[5]
                self.assertIn(
                    "warning=1\n",
                    (real_dp / "open-connect/snapshots" / cur_after_sym / "config").read_text(),
                )
            finally:
                dp.unlink()
                real_dp.rename(dp)
                if fr_file.exists():
                    fr_file.unlink()

            # (b1) Permissive OEM leading zeros in factoryResetNum.txt ("01\n") canonicalize to "1\n".
            cold_ram()
            fr_file.write_bytes(b"01\n")
            self.assertEqual(
                subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode, 95
            )
            br_lz = subprocess.run(
                [str(inst_ram), "--boot-recover", str(pkg_dir), str(rec_exec)],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(br_lz.returncode, 0, br_lz.stdout + br_lz.stderr)
            rec_lz = (data / "record").read_text().strip().split("|")
            self.assertEqual((data / "snapshots" / rec_lz[5] / "reset-count").read_text(), "1\n")
            self.assertIn("warning=0\n", (data / "snapshots" / rec_lz[5] / "config").read_text())
            self.assertEqual(
                subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode, 0
            )

            # (b2) UINT64_MAX ("18446744073709551615\n") is accepted and persists cleanly!
            set_sess2 = ram / "sessions/session-parse-s2"
            set_sess2.mkdir(parents=True, mode=0o700)
            for nm in ("files.sha256", "api", "VERSION", "console.sh"):
                shutil.copyfile(pkg_dir / nm, set_sess2 / nm)
                (set_sess2 / nm).chmod(0o700 if nm == "api" else 0o600)
            (ram / "runtime").symlink_to(set_sess2)
            p_w, r_w = self._call_api(
                set_sess2 / "api", set_sess2, rec_lz[5], "set", "warning", "0", "1", env=env
            )
            self.assertEqual(p_w.returncode, 0, (r_w, p_w.stderr))
            cold_ram()
            u64_max = "18446744073709551615"
            fr_file.write_text(u64_max + "\n")
            self.assertEqual(
                subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode, 95
            )
            br_max = subprocess.run(
                [str(inst_ram), "--boot-recover", str(pkg_dir), str(rec_exec)],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(br_max.returncode, 0, br_max.stdout + br_max.stderr)
            rec_max = (data / "record").read_text().strip().split("|")
            self.assertEqual(
                (data / "snapshots" / rec_max[5] / "reset-count").read_text(), u64_max + "\n"
            )
            self.assertIn("warning=0\n", (data / "snapshots" / rec_max[5] / "config").read_text())
            self.assertEqual(
                subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode, 0
            )
            # Re-running --boot-recover at UINT64_MAX does not re-trigger reset.
            cold_ram()
            self.assertEqual(
                subprocess.run(
                    [str(inst_ram), "--boot-recover", str(pkg_dir), str(rec_exec)],
                    env=env,
                    capture_output=True,
                    timeout=15,
                ).returncode,
                0,
            )
            self.assertEqual((data / "record").read_text().strip().split("|")[5], rec_max[5])

            # (b3) Leading zeros in Open Connect's own canonical reset-count snapshot member ("00\n", "01\n")
            #      MUST fail closed in boot-select (oc-boot.c:389) and oc_txn_read_snap (oc-txn.c:93)!
            good_rec_text = (data / "record").read_text()
            good_snap = rec_max[5]
            for bad_rc in ("00\n", "01\n"):
                tamper_dir = data / "snapshots" / f".tamper-{bad_rc.strip()}"
                shutil.copytree(data / "snapshots" / good_snap, tamper_dir)
                tamper_dir.chmod(0o700)
                (tamper_dir / "boot.plan").unlink()
                (tamper_dir / "files.sha256").unlink()
                (tamper_dir / "reset-count").write_text(bad_rc)
                (tamper_dir / "reset-count").chmod(0o600)
                mf = "".join(
                    f"{sha(f.read_bytes())}  {f.name}\n" for f in sorted(tamper_dir.iterdir())
                )
                (tamper_dir / "files.sha256").write_text(mf)
                (tamper_dir / "files.sha256").chmod(0o600)
                bad_id = sha(mf.encode())
                bad_snap_dir = data / "snapshots" / bad_id
                tamper_dir.rename(bad_snap_dir)
                rec_bad = good_rec_text.strip().split("|")
                rec_bad[5] = bad_id
                (data / "record").write_text("|".join(rec_bad) + "\n")
                try:
                    cold_ram()
                    self.assertEqual(
                        subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode,
                        95,
                        f"leading-zero reset-count {bad_rc!r} must fail closed in boot-select",
                    )
                    self.assertNotEqual(
                        subprocess.run(
                            [str(inst_ram), "--boot-recover", str(pkg_dir), str(rec_exec)],
                            env=env,
                            capture_output=True,
                            timeout=15,
                        ).returncode,
                        0,
                        f"leading-zero reset-count {bad_rc!r} must fail closed in --boot-recover",
                    )
                    p_st_bad, r_st_bad = self._call_api(api_bin, usb_sess, "-", "status", env=env)
                    self.assertEqual(p_st_bad.returncode, 0, r_st_bad)
                    self.assertTrue(
                        r_st_bad["conflict"],
                        f"leading-zero reset-count {bad_rc!r} must report conflict",
                    )
                finally:
                    (data / "record").write_text(good_rec_text)
                    shutil.rmtree(bad_snap_dir, ignore_errors=True)

    def test_factory_reset_power_cut_atomic_budget_and_nvram_tamper_guards(self):
        """Cover (c) OC_BOOT_CUT power-cut mid-oc_factory_reset_reconcile from rec[9]==0 &
        rec[12]==installed proving single-step atomic commit, and (d) unauthorized foreign NVRAM
        'enable' tamper on base->nvram==enable units (with/without counter increment) and foreign
        'disable' tamper when cur->nvram==absent."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            ram, data, usb_sess, env = self._build_fixture(root)
            fake_kg = root / "fake-ssh-keygen"
            fake_kg.write_text("#!/bin/sh\necho '256 11:22:33:44:55:66 test (ECDSA)'\n")
            fake_kg.chmod(0o700)
            env = {**env, "OC_HOST_SSH_KEYGEN": str(fake_kg)}
            api_bin = usb_sess / "api"
            bs_bin = root / "usr/bin/open-connect-boot-select"
            nv_key = root / "sys/class/nvram/nv-config/keys/lvds_speed_restriction"
            fr_file = root / "tmp/mnt/data_persist/factoryResetNum.txt"
            orig_runlogin = (root / "usr/bin/runlogin").read_bytes()
            orig_sshd = (root / "etc/ssh/sshd_config").read_bytes()

            vol = root / "tmp/mnt/sda1"
            vol.mkdir(parents=True, exist_ok=True)
            base_mounts = (root / "proc/self/mounts").read_text()
            (root / "proc/self/mounts").write_text(
                base_mounts + "/dev/sda1 /tmp/mnt/sda1 vfat rw,noatime 0 0\n"
            )
            (vol / "open-connect.pub").write_text(
                "ecdsa-sha2-nistp256 AAAAE2VjZHNhLXNoYTItbmlzdHAyNTYAAAAIbmlzdHAyNTYAAABBcutkey== dev@host\n"
            )

            # Build a second USB session for upgrade tests.
            usb2 = ram / "sessions/session-usb-cut2"
            shutil.copytree(
                usb_sess, usb2, symlinks=False, ignore=shutil.ignore_patterns("admitted")
            )
            usb2.chmod(0o700)
            (usb2 / "VERSION").write_text("0.4.0-cut2\n")
            (usb2 / "files.sha256").unlink()
            (usb2 / "token").unlink()
            mf2 = "".join(f"{sha(f.read_bytes())}  {f.name}\n" for f in sorted(usb2.iterdir()))
            (usb2 / "files.sha256").write_text(mf2)
            (usb2 / "files.sha256").chmod(0o600)
            (usb2 / "token").write_text(TOKEN + "\n")
            (usb2 / "token").chmod(0o600)

            rec_exec = ram / ".recover-cut56"
            rec_exec.mkdir(mode=0o700)
            inst_ram = rec_exec / "install"
            boot_seq = [1]

            def cold_ram(use_usb: Path = usb_sess):
                boot_seq[0] += 1
                (root / "proc/sys/kernel/random/boot_id").write_text(
                    f"{boot_seq[0]:08x}-8888-1234-1234-123456789abc\n"
                )
                for child in ram.iterdir():
                    if child.name in ("lock", ".recover-cut56", "sessions"):
                        continue
                    if child.is_dir() and not child.is_symlink():
                        shutil.rmtree(child)
                    else:
                        child.unlink()
                (ram / "usb-runtime").symlink_to(use_usb)

            def open_settings(tag: str, pdir: Path) -> Path:
                sess = ram / f"sessions/session-cut-{tag}"
                if sess.exists():
                    shutil.rmtree(sess)
                sess.mkdir(parents=True, mode=0o700)
                for nm in ("files.sha256", "api", "VERSION", "console.sh"):
                    shutil.copyfile(pdir / nm, sess / nm)
                    (sess / nm).chmod(0o700 if nm == "api" else 0o600)
                if (ram / "runtime").is_symlink() or (ram / "runtime").exists():
                    (ram / "runtime").unlink()
                (ram / "runtime").symlink_to(sess)
                return sess

            def run_boot_recover(pdir: Path, extra_env: dict | None = None):
                shutil.copyfile(pdir / "install", inst_ram)
                inst_ram.chmod(0o700)
                return subprocess.run(
                    [str(inst_ram), "--boot-recover", str(pdir), str(rec_exec)],
                    env={**env, **(extra_env or {})},
                    capture_output=True,
                    text=True,
                    timeout=15,
                )

            # (c) OC_BOOT_CUT power-cut mid-oc_factory_reset_reconcile from rec[9]=="0" & rec[12]=="installed"!
            for cut_idx, cut_phase in enumerate(("root_publish_staged", "root_publish_renamed"), 1):
                if cut_idx == 1:
                    p0, r0 = self._call_api(api_bin, usb_sess, "-", "install", env=env)
                    self.assertEqual(p0.returncode, 0, (r0, p0.stderr))
                cur_rec = (data / "record").read_text().strip().split("|")
                pkg_dir = data / "packages" / cur_rec[3]
                cold_ram()
                self.assertEqual(
                    subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode, 0
                )
                s = open_settings(f"c{cut_idx}", pkg_dir)
                cur_rev = (data / "record").read_text().strip().split("|")[5]
                if cut_idx == 2:
                    p, r = self._call_api(s / "api", s, cur_rev, "set", "touch", "0", "1", env=env)
                    self.assertEqual(p.returncode, 0, (r, p.stderr))
                    cur_rev = r["revision"]
                p, r = self._call_api(s / "api", s, cur_rev, "import", env=env)
                self.assertEqual(p.returncode, 0, (r, p.stderr))
                p, r = self._call_api(s / "api", s, r["revision"], "set", "uart", "0", "1", env=env)
                self.assertEqual(p.returncode, 0, (r, p.stderr))
                p, r = self._call_api(s / "api", s, r["revision"], "set", "ssh", "0", "1", env=env)
                self.assertEqual(p.returncode, 0, (r, p.stderr))
                # Put record in 3-strike fallback (rec[9]="0") with stale notice (rec[12]="installed").
                rec_pre = (data / "record").read_text().strip().split("|")
                rec_pre[9] = "0"
                rec_pre[12] = "installed"
                (data / "record").write_text("|".join(rec_pre) + "\n")

                cold_ram()
                fr_file.write_text(f"{cut_idx}\n")
                nv_key.unlink()
                br_cut = run_boot_recover(pkg_dir, {"OC_BOOT_CUT": cut_phase})
                self.assertEqual(br_cut.returncode, 97, br_cut.stdout + br_cut.stderr)
                # Prepared atomic apply record ALREADY has rec[9]=="3" and rec[12]=="-"!
                rec_mid = (data / "record").read_text().strip().split("|")
                self.assertEqual(rec_mid[1], "apply", rec_mid)
                self.assertEqual(rec_mid[9:13], ["3", "-", "-", "-"], rec_mid)
                self.assertEqual(
                    subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode, 95
                )

                # Simulate reboot (rootfs ro,noatime, cold RAM) -> next --boot-recover settles cleanly!
                (root / "proc/self/mounts").write_text(
                    (root / "proc/self/mounts").read_text().replace("rw,noatime", "ro,noatime", 1)
                )
                cold_ram()
                br_ok = run_boot_recover(pkg_dir)
                self.assertEqual(br_ok.returncode, 0, br_ok.stdout + br_ok.stderr)
                rec_post = (data / "record").read_text().strip().split("|")
                self.assertEqual(rec_post[1], "active", rec_post)
                self.assertEqual(rec_post[6], "-", rec_post)
                self.assertEqual(rec_post[7], "-", rec_post)
                self.assertEqual(rec_post[9:13], ["3", "-", "-", "-"], rec_post)
                snap_post = data / "snapshots" / rec_post[5]
                self.assertEqual((snap_post / "reset-count").read_text(), f"{cut_idx}\n")
                self.assertIn("touch=0\n", (snap_post / "config").read_text())
                self.assertIn("warning=0\n", (snap_post / "config").read_text())
                self.assertTrue((snap_post / "access").read_text().startswith("0|0|-|"))
                self.assertEqual((root / "usr/bin/runlogin").read_bytes(), orig_runlogin)
                self.assertEqual((root / "etc/ssh/sshd_config").read_bytes(), orig_sshd)
                self.assertEqual(
                    [
                        p
                        for p in (root / "usr/bin").glob(".open-connect-*")
                        if not p.name.startswith(".open-connect-runlogin-")
                    ],
                    [],
                )
                self.assertEqual(list((root / "etc/ssh").glob(".open-connect-*")), [])
                self.assertEqual(
                    subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode, 0
                )
                self.assertEqual((data / "record").read_text().strip().split("|")[9], "2")

            # (d1) Foreign "disable" tamper when cur->nvram == "absent" (both without and with counter increment).
            cur_abs_rev = (data / "record").read_text().strip().split("|")[5]
            pkg_dir = data / "packages" / (data / "record").read_text().strip().split("|")[3]
            nv_key.write_text("disable\n")
            for with_inc in (False, True):
                if with_inc:
                    fr_file.write_text("3\n")
                cold_ram()
                self.assertEqual(
                    subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode, 95
                )
                self.assertNotEqual(run_boot_recover(pkg_dir).returncode, 0)
                p_st, r_st = self._call_api(api_bin, usb_sess, "-", "status", env=env)
                self.assertEqual(p_st.returncode, 0, r_st)
                self.assertTrue(r_st["conflict"])
                p_rec, r_rec = self._call_api(api_bin, usb_sess, cur_abs_rev, "recover", env=env)
                if with_inc:
                    self.assertNotEqual(p_rec.returncode, 0)
                    self.assertEqual(r_rec["error"], "state_changed")
                else:
                    self.assertEqual(p_rec.returncode, 0, r_rec)
                    self.assertTrue(r_rec["conflict"])
                cold_ram(usb2)
                p_in, r_in = self._call_api(usb2 / "api", usb2, cur_abs_rev, "install", env=env)
                self.assertNotEqual(p_in.returncode, 0)
                self.assertEqual(r_in["error"], "state_changed")
                cold_ram()
                p_un, r_un = self._call_api(api_bin, usb_sess, cur_abs_rev, "uninstall", env=env)
                self.assertNotEqual(p_un.returncode, 0)
                self.assertEqual(r_un["error"], "state_changed")
            nv_key.unlink()
            fr_file.write_text("2\n")
            p_un_ok, r_un_ok = self._call_api(api_bin, usb_sess, cur_abs_rev, "uninstall", env=env)
            self.assertEqual(p_un_ok.returncode, 0, (r_un_ok, p_un_ok.stderr))
            self.assertFalse(data.exists())

            # (d2) Unauthorized foreign "enable" NVRAM tamper on a base->nvram == "enable" unit!
            cold_ram()
            fr_file.unlink()
            nv_key.write_text("enable\n")
            p_en, r_en = self._call_api(api_bin, usb_sess, "-", "install", env=env)
            self.assertEqual(p_en.returncode, 0, (r_en, p_en.stderr))
            self.assertEqual(nv_key.read_text(), "disable\n")
            en_rec = (data / "record").read_text().strip().split("|")
            en_pkg_dir = data / "packages" / en_rec[3]
            en_rev = en_rec[5]

            # Foreign "enable" write BOTH without AND with factoryResetNum.txt increment MUST fail closed!
            nv_key.write_text("enable\n")
            for with_inc in (False, True):
                if with_inc:
                    fr_file.write_text("1\n")
                cold_ram()
                self.assertEqual(
                    subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode, 95
                )
                self.assertNotEqual(
                    run_boot_recover(en_pkg_dir).returncode,
                    0,
                    f"foreign enable tamper (inc={with_inc}) must fail closed in --boot-recover",
                )
                p_st, r_st = self._call_api(api_bin, usb_sess, "-", "status", env=env)
                self.assertEqual(p_st.returncode, 0, r_st)
                self.assertTrue(r_st["conflict"])
                p_rec, r_rec = self._call_api(api_bin, usb_sess, en_rev, "recover", env=env)
                if with_inc:
                    self.assertNotEqual(p_rec.returncode, 0)
                    self.assertEqual(r_rec["error"], "state_changed")
                else:
                    self.assertEqual(p_rec.returncode, 0, r_rec)
                    self.assertTrue(r_rec["conflict"])
                cold_ram(usb2)
                p_in, r_in = self._call_api(usb2 / "api", usb2, en_rev, "install", env=env)
                self.assertNotEqual(p_in.returncode, 0)
                self.assertEqual(r_in["error"], "state_changed")
                # Snapshot must remain completely untouched.
                self.assertEqual((data / "record").read_text().strip().split("|")[5], en_rev)

            # Pending OC1|set (b->nvram=disable, a->nvram=disable) + foreign "enable" + counter increment
            # on base->nvram=="enable" unit MUST fail closed with nvram_changed!
            nv_key.write_text("disable\n")
            fr_file.unlink()
            cold_ram()
            self.assertEqual(
                subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode, 0
            )
            s_en = open_settings("en", en_pkg_dir)
            p_set_cut = subprocess.run(
                [str(s_en / "api"), "--handle", str(s_en), en_rev, "set", "uart", "0", "1"],
                env={**env, "OC_BOOT_CUT": "root_publish_staged"},
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(p_set_cut.returncode, 97)
            (root / "proc/self/mounts").write_text(
                (root / "proc/self/mounts").read_text().replace("rw,noatime", "ro,noatime", 1)
            )
            rec_pset = (data / "record").read_text().strip().split("|")
            self.assertEqual(rec_pset[1], "set")
            fr_file.write_text("1\n")
            nv_key.write_text("enable\n")
            p_pbad, r_pbad = self._call_api(api_bin, usb_sess, rec_pset[2], "recover", env=env)
            self.assertNotEqual(p_pbad.returncode, 0)
            self.assertEqual(r_pbad["error"], "nvram_changed")
            cold_ram()
            self.assertNotEqual(run_boot_recover(en_pkg_dir).returncode, 0)

            # Genuine Factory Reset (NVRAM absent + counter=1) settles pending set and restores "enable"!
            nv_key.unlink()
            cold_ram()
            br_en = run_boot_recover(en_pkg_dir)
            self.assertEqual(br_en.returncode, 0, br_en.stdout + br_en.stderr)
            self.assertEqual(nv_key.read_text(), "enable\n")
            self.assertEqual(
                subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode, 0
            )
            # Re-enable touch=1 (nvram=disable), clear NVRAM to absent (2nd reset), and verify
            # direct USB Upgrade (OP_INSTALL) handles cleared NVRAM on base->nvram=="enable" unit!
            s_en2 = open_settings("en2", en_pkg_dir)
            en_rev2 = (data / "record").read_text().strip().split("|")[5]
            p_t1, r_t1 = self._call_api(
                s_en2 / "api", s_en2, en_rev2, "set", "touch", "0", "1", env=env
            )
            self.assertEqual(p_t1.returncode, 0, (r_t1, p_t1.stderr))
            self.assertEqual(nv_key.read_text(), "disable\n")
            cold_ram(usb2)
            fr_file.write_text("2\n")
            nv_key.unlink()
            p_en_up, r_en_up = self._call_api(
                usb2 / "api", usb2, r_t1["revision"], "install", env=env
            )
            self.assertEqual(p_en_up.returncode, 0, (r_en_up, p_en_up.stderr))
            self.assertEqual(r_en_up["touch"], 0)
            self.assertEqual(r_en_up["warning"], 0)
            self.assertEqual(nv_key.read_text(), "enable\n")
            self.assertEqual(
                (data / "snapshots" / r_en_up["revision"] / "reset-count").read_text(), "2\n"
            )

    def test_factory_reset_cross_version_pre56_usb_recover_and_install(self):
        """Cover (e) cross-version pre-#56 legacy compatibility:
        1) USB OP_RECOVER on legacy old_pkg omits reset-count (13-member snapshot, no current/reset-count).
        2) USB OP_INSTALL on legacy old_pkg with acc_f[5]=='-' fails developer_reinstall_required before mutating.
        3) USB OP_INSTALL on legacy old_pkg upgrades directly to new_pkg without touching old_pkg's
           preferences.awk or composed/<old_pkg>, resetting prefs/access/budget & pruning orphan keys."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            ram, data, usb_sess, env = self._build_fixture(root)
            fake_kg = root / "fake-ssh-keygen"
            fake_kg.write_text("#!/bin/sh\necho '256 11:22:33:44:55:66 test (ECDSA)'\n")
            fake_kg.chmod(0o700)
            env = {**env, "OC_HOST_SSH_KEYGEN": str(fake_kg)}
            api_bin = usb_sess / "api"
            bs_bin = root / "usr/bin/open-connect-boot-select"
            nv_key = root / "sys/class/nvram/nv-config/keys/lvds_speed_restriction"
            fr_file = root / "tmp/mnt/data_persist/factoryResetNum.txt"
            orig_runlogin = (root / "usr/bin/runlogin").read_bytes()
            orig_sshd = (root / "etc/ssh/sshd_config").read_bytes()

            vol = root / "tmp/mnt/sda1"
            vol.mkdir(parents=True, exist_ok=True)
            (root / "proc/self/mounts").write_text(
                (root / "proc/self/mounts").read_text()
                + "/dev/sda1 /tmp/mnt/sda1 vfat rw,noatime 0 0\n"
            )
            (vol / "open-connect.pub").write_text(
                "ecdsa-sha2-nistp256 AAAAE2VjZHNhLXNoYTItbmlzdHAyNTYAAAAIbmlzdHAyNTYAAABBlegkey== dev@host\n"
            )

            # Distinct newer USB session (different VERSION -> distinct pkg manifest SHA-256).
            usb2 = ram / "sessions/session-usb-new56"
            shutil.copytree(
                usb_sess, usb2, symlinks=False, ignore=shutil.ignore_patterns("admitted")
            )
            usb2.chmod(0o700)
            (usb2 / "VERSION").write_text("0.4.0-new56\n")
            (usb2 / "files.sha256").unlink()
            (usb2 / "token").unlink()
            mf2 = "".join(f"{sha(f.read_bytes())}  {f.name}\n" for f in sorted(usb2.iterdir()))
            (usb2 / "files.sha256").write_text(mf2)
            (usb2 / "files.sha256").chmod(0o600)
            (usb2 / "token").write_text(TOKEN + "\n")
            (usb2 / "token").chmod(0o600)

            boot_seq = [1]

            def cold_ram(use_usb: Path = usb2):
                boot_seq[0] += 1
                (root / "proc/sys/kernel/random/boot_id").write_text(
                    f"{boot_seq[0]:08x}-9999-1234-1234-123456789abc\n"
                )
                for child in ram.iterdir():
                    if child.name in ("lock", "sessions"):
                        continue
                    if child.is_dir() and not child.is_symlink():
                        shutil.rmtree(child)
                    else:
                        child.unlink()
                (ram / "usb-runtime").symlink_to(use_usb)

            def open_settings(tag: str, pdir: Path) -> Path:
                sess = ram / f"sessions/session-leg-{tag}"
                if sess.exists():
                    shutil.rmtree(sess)
                sess.mkdir(parents=True, mode=0o700)
                for nm in ("files.sha256", "api", "VERSION", "console.sh"):
                    shutil.copyfile(pdir / nm, sess / nm)
                    (sess / nm).chmod(0o700 if nm == "api" else 0o600)
                if (ram / "runtime").is_symlink() or (ram / "runtime").exists():
                    (ram / "runtime").unlink()
                (ram / "runtime").symlink_to(sess)
                return sess

            def strip_reset_count(snap_id: str) -> str:
                sdir = data / "snapshots" / snap_id
                (sdir / "reset-count").unlink()
                (sdir / "boot.plan").unlink()
                (sdir / "files.sha256").unlink()
                mf = "".join(f"{sha(f.read_bytes())}  {f.name}\n" for f in sorted(sdir.iterdir()))
                (sdir / "files.sha256").write_text(mf)
                (sdir / "files.sha256").chmod(0o600)
                new_id = sha(mf.encode())
                sdir.rename(data / "snapshots" / new_id)
                rec = (data / "record").read_text().strip().split("|")
                rec[5] = new_id
                (data / "record").write_text("|".join(rec) + "\n")
                return new_id

            # Install initial package, enable non-default prefs + Developer UART/SSH + imported key.
            p0, r0 = self._call_api(api_bin, usb_sess, "-", "install", env=env)
            self.assertEqual(p0.returncode, 0, (r0, p0.stderr))
            rec0 = (data / "record").read_text().strip().split("|")
            old_pkg = rec0[3]
            old_pkg_dir = data / "packages" / old_pkg
            self.assertEqual(
                subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode, 0
            )
            s1 = open_settings("l1", old_pkg_dir)
            p, r = self._call_api(s1 / "api", s1, rec0[5], "import", env=env)
            self.assertEqual(p.returncode, 0, (r, p.stderr))
            key1 = r["key"]
            p, r = self._call_api(s1 / "api", s1, r["revision"], "set", "uart", "0", "1", env=env)
            self.assertEqual(p.returncode, 0, (r, p.stderr))
            p, r = self._call_api(s1 / "api", s1, r["revision"], "set", "ssh", "0", "1", env=env)
            self.assertEqual(p.returncode, 0, (r, p.stderr))
            leg_snap1 = strip_reset_count(r["revision"])

            # (e1) USB OP_RECOVER from newer usb2 targeting legacy old_pkg (snapshot lacks reset-count):
            #      MUST omit reset-count so pre-#56 boot-select oc_snapshot_coverage (13 members) & gc keep working!
            cold_ram(usb2)
            fr_file.write_text("1\n")
            nv_key.unlink()
            p_rec, r_rec = self._call_api(usb2 / "api", usb2, leg_snap1, "recover", env=env)
            self.assertEqual(p_rec.returncode, 0, (r_rec, p_rec.stderr))
            self.assertFalse(r_rec["conflict"])
            self.assertEqual(r_rec["touch"], 0)
            self.assertEqual(r_rec["warning"], 0)
            self.assertEqual(r_rec["uart"], 0)
            self.assertEqual(r_rec["ssh"], 0)
            self.assertEqual(r_rec["key"], "-")
            rec_e1 = (data / "record").read_text().strip().split("|")
            self.assertEqual(rec_e1[3], old_pkg)
            self.assertEqual(rec_e1[9:13], ["3", "-", "-", "-"])
            snap_e1 = data / "snapshots" / rec_e1[5]
            self.assertFalse(
                (snap_e1 / "reset-count").exists(),
                "USB OP_RECOVER on legacy pre-#56 package must omit reset-count",
            )
            self.assertNotIn("current/reset-count", (snap_e1 / "boot.plan").read_text())
            self.assertEqual(len((snap_e1 / "files.sha256").read_text().splitlines()), 13)
            self.assertEqual((root / "usr/bin/runlogin").read_bytes(), orig_runlogin)
            self.assertEqual((root / "etc/ssh/sshd_config").read_bytes(), orig_sshd)
            self.assertFalse((data / "keys" / f"{key1}.cmu").exists())
            self.assertEqual(
                subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode, 0
            )

            # (e2) USB OP_INSTALL targeting a legacy pre-#56 old_pkg with:
            #      - incompatible old_pkg/preferences.awk (`BEGIN { exit 1 }`),
            #      - 17-file legacy composed/<old_pkg> (omitting wireless files, keeping carplayd),
            #      - no reset-count, non-default prefs, Developer UART/SSH + imported key, budget=0!
            s2 = open_settings("l2", old_pkg_dir)
            cur_e1 = (data / "record").read_text().strip().split("|")[5]
            for k, a, b in (
                ("touch", "0", "1"),
                ("warning", "0", "1"),
                ("pandora", "1", "0"),
                ("carplay-hd", "0", "1"),
            ):
                p, r = self._call_api(s2 / "api", s2, cur_e1, "set", k, a, b, env=env)
                self.assertEqual(p.returncode, 0, (r, p.stderr))
                cur_e1 = r["revision"]
            p, r = self._call_api(s2 / "api", s2, cur_e1, "import", env=env)
            self.assertEqual(p.returncode, 0, (r, p.stderr))
            key2 = r["key"]
            p, r = self._call_api(s2 / "api", s2, r["revision"], "set", "uart", "0", "1", env=env)
            self.assertEqual(p.returncode, 0, (r, p.stderr))
            p, r = self._call_api(s2 / "api", s2, r["revision"], "set", "ssh", "0", "1", env=env)
            self.assertEqual(p.returncode, 0, (r, p.stderr))
            cur_src_snap = r["revision"]

            # Construct consistent legacy_pkg + 17-file legacy composed/<legacy_pkg> + legacy_snap.
            tmp_pkg = data / "packages/.legacy-build"
            shutil.copytree(old_pkg_dir, tmp_pkg)
            tmp_pkg.chmod(0o700)
            (tmp_pkg / "preferences.awk").write_text("BEGIN { exit 1 }\n")
            (tmp_pkg / "preferences.awk").chmod(0o600)
            (tmp_pkg / "files.sha256").unlink()
            leg_pmf = "".join(
                f"{sha(f.read_bytes())}  {f.name}\n" for f in sorted(tmp_pkg.iterdir())
            )
            (tmp_pkg / "files.sha256").write_text(leg_pmf)
            (tmp_pkg / "files.sha256").chmod(0o600)
            legacy_pkg = sha(leg_pmf.encode())
            leg_pkg_dir = data / "packages" / legacy_pkg
            tmp_pkg.rename(leg_pkg_dir)

            leg_comp_dir = data / "composed" / legacy_pkg
            leg_comp_dir.mkdir(mode=0o700)
            old_comp_dir = data / "composed" / old_pkg
            drop_new_wireless = {
                "files.sha256",
                "wl128x-fw-4-sr.bin",
                "ap_profiles.xml",
                "start_wifi.sh",
                "BdsConfiguration.xml",
                "jci-fw.sh",
            }
            for f in sorted(old_comp_dir.iterdir()):
                if f.name in drop_new_wireless:
                    continue
                shutil.copyfile(f, leg_comp_dir / f.name)
                (leg_comp_dir / f.name).chmod(0o600)
            (leg_comp_dir / "carplayd").write_bytes(b"legacy-carplayd\n")
            (leg_comp_dir / "carplayd").chmod(0o600)
            leg_cmf = "".join(
                f"{sha(f.read_bytes())}  {f.name}\n" for f in sorted(leg_comp_dir.iterdir())
            )
            (leg_comp_dir / "files.sha256").write_text(leg_cmf)
            (leg_comp_dir / "files.sha256").chmod(0o600)
            self.assertEqual(len(leg_cmf.splitlines()), 17)

            def build_legacy_snap(tag: str, *, clear_hold_field: bool = False) -> str:
                tmp_s = data / "snapshots" / f".leg-snap-{tag}"
                shutil.copytree(data / "snapshots" / cur_src_snap, tmp_s)
                tmp_s.chmod(0o700)
                for fn in ("reset-count", "boot.plan", "files.sha256"):
                    if (tmp_s / fn).exists():
                        (tmp_s / fn).unlink()
                (tmp_s / "config").write_text(
                    (tmp_s / "config").read_text().replace(old_pkg, legacy_pkg)
                )
                (tmp_s / "selector").write_text(
                    (tmp_s / "selector").read_text().replace(old_pkg, legacy_pkg)
                )
                if clear_hold_field:
                    af = (tmp_s / "access").read_text().strip().split("|")
                    af[5] = "-"
                    (tmp_s / "access").write_text("|".join(af) + "\n")
                # Rebuild dependencies: root/* from original + package-<legacy_pkg>/* + composed-<legacy_pkg>/*
                dep_lines = [
                    ln
                    for ln in (tmp_s / "dependencies").read_text().splitlines()
                    if "  root/" in ln
                ]
                for f in sorted(leg_pkg_dir.iterdir()):
                    dep_lines.append(f"{sha(f.read_bytes())}  package-{legacy_pkg}/{f.name}")
                for f in sorted(leg_comp_dir.iterdir()):
                    dep_lines.append(f"{sha(f.read_bytes())}  composed-{legacy_pkg}/{f.name}")
                (tmp_s / "dependencies").write_text("\n".join(dep_lines) + "\n")
                (tmp_s / "dependencies").chmod(0o600)
                smf = "".join(f"{sha(f.read_bytes())}  {f.name}\n" for f in sorted(tmp_s.iterdir()))
                (tmp_s / "files.sha256").write_text(smf)
                (tmp_s / "files.sha256").chmod(0o600)
                sid = sha(smf.encode())
                dst = data / "snapshots" / sid
                if dst.exists():
                    shutil.rmtree(tmp_s)
                else:
                    tmp_s.rename(dst)
                return sid

            # Sub-check: cur->acc_f[5] == "-" MUST fail developer_reinstall_required BEFORE any mutation!
            nohold_snap = build_legacy_snap("nohold", clear_hold_field=True)
            rec_nh = (data / "record").read_text().strip().split("|")
            rec_nh[3] = legacy_pkg
            rec_nh[5] = nohold_snap
            rec_nh[9] = "0"
            rec_nh[12] = "restart"
            nh_rec_text = "|".join(rec_nh) + "\n"
            (data / "record").write_text(nh_rec_text)

            cold_ram(usb2)
            fr_file.write_text("2\n")
            nv_key.unlink()
            pkgs_before = sorted(p.name for p in (data / "packages").iterdir())
            comps_before = sorted(p.name for p in (data / "composed").iterdir())
            login_before = (root / "usr/bin/runlogin").read_bytes()
            sshd_before = (root / "etc/ssh/sshd_config").read_bytes()
            p_nh, r_nh = self._call_api(usb2 / "api", usb2, nohold_snap, "install", env=env)
            self.assertNotEqual(p_nh.returncode, 0)
            self.assertEqual(r_nh["error"], "developer_reinstall_required")
            self.assertEqual((data / "record").read_text(), nh_rec_text)
            self.assertEqual(sorted(p.name for p in (data / "packages").iterdir()), pkgs_before)
            self.assertEqual(sorted(p.name for p in (data / "composed").iterdir()), comps_before)
            self.assertEqual((root / "usr/bin/runlogin").read_bytes(), login_before)
            self.assertEqual((root / "etc/ssh/sshd_config").read_bytes(), sshd_before)
            self.assertTrue((data / "keys" / f"{key2}.cmu").is_file())
            shutil.rmtree(data / "snapshots" / nohold_snap)

            # Now test real cross-version USB OP_INSTALL upgrade with valid hold inode!
            leg_snap2 = build_legacy_snap("valid", clear_hold_field=False)
            rec_l2 = (data / "record").read_text().strip().split("|")
            rec_l2[3] = legacy_pkg
            rec_l2[5] = leg_snap2
            rec_l2[9] = "0"
            rec_l2[12] = "restart"
            (data / "record").write_text("|".join(rec_l2) + "\n")
            # Remove unpinned old_pkg artifacts so GC stays under OC_GC_MAX=4 cleanly.
            shutil.rmtree(data / "snapshots" / cur_src_snap, ignore_errors=True)
            shutil.rmtree(data / "snapshots" / rec_e1[5], ignore_errors=True)
            shutil.rmtree(old_pkg_dir, ignore_errors=True)
            shutil.rmtree(old_comp_dir, ignore_errors=True)

            cold_ram(usb2)
            p_up, r_up = self._call_api(usb2 / "api", usb2, leg_snap2, "install", env=env)
            self.assertEqual(p_up.returncode, 0, (r_up, p_up.stderr))
            self.assertTrue(r_up["ok"], r_up)
            rec_new = (data / "record").read_text().strip().split("|")
            self.assertEqual(rec_new[1], "active")
            self.assertNotEqual(rec_new[3], legacy_pkg)
            self.assertEqual(rec_new[9], "3")
            self.assertEqual(rec_new[10], "-")
            self.assertEqual(rec_new[11], "-")
            self.assertEqual(r_up["touch"], 0)
            self.assertEqual(r_up["warning"], 0)
            self.assertEqual(r_up["base"], 0)
            self.assertEqual(r_up["carplayEnhanced"], 0)
            self.assertEqual(r_up["carplayHd"], 0)
            self.assertEqual(r_up["aaTouch"], 0)
            self.assertEqual(r_up["pandora"], 1)
            self.assertEqual(r_up["uart"], 0)
            self.assertEqual(r_up["ssh"], 0)
            self.assertEqual(r_up["key"], "-")
            self.assertEqual((root / "usr/bin/runlogin").read_bytes(), orig_runlogin)
            self.assertEqual((root / "etc/ssh/sshd_config").read_bytes(), orig_sshd)
            self.assertFalse(nv_key.exists())
            self.assertEqual((data / "snapshots" / rec_new[5] / "reset-count").read_text(), "2\n")
            self.assertFalse(
                (data / "keys" / f"{key2}.cmu").exists(),
                "direct USB upgrade after Factory Reset must prune orphaned Developer SSH key",
            )
            self.assertFalse(leg_pkg_dir.exists(), "retired legacy_pkg should be pruned by GC")
            self.assertFalse(
                leg_comp_dir.exists(), "retired composed/<legacy_pkg> should be pruned"
            )
            self.assertEqual(
                subprocess.run([str(bs_bin), "select", str(root)], env=env).returncode, 0
            )

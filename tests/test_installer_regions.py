"""End-to-end regional matrix tests for NA 74.00.324A, EU 74.00.324A, and ADR 74.00.333A."""

import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.host_bins import host_api, host_boot_select, host_flush, host_install

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "cmu/installer"
NON_NA_ABSENT_VUI = frozenset(
    {
        "vui_plugin_xmaudio.so",
        "vui_plugin_xmaudio.xml",
        "vui_plugin_xmdata.so",
        "vui_plugin_xmdata.xml",
    }
)

REGIONS = (
    {
        "name": "NA",
        "ver": "MAZ_CMU-150_74.00.324",
        "patch": "A",
        "flavor": "cmu150_NA",
        "wl_delta": 0,
        "keep_dab": False,
        "has_xm_vui": True,
    },
    {
        "name": "EU",
        "ver": "MAZ_CMU-150_74.00.324",
        "patch": "A",
        "flavor": "cmu150_EU",
        "wl_delta": 0,
        "keep_dab": True,
        "has_xm_vui": False,
    },
    {
        "name": "ADR",
        "ver": "MAZ_CMU-150_74.00.333",
        "patch": "A",
        "flavor": "cmu150_ADR",
        "wl_delta": 8,
        "keep_dab": True,
        "has_xm_vui": False,
    },
)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _make_version_ini(ver: str, patch: str, flavor: str, *, pad_to_15k: bool = True) -> str:
    lines = [
        "[VersionInfo]",
        f'JCI_SW_VER="{ver}"',
        f'JCI_SW_VER_PATCH="{patch}"',
        f'JCI_SW_FLAVOR="{flavor}"',
    ]
    if pad_to_15k:
        # Real Mazda /jci/version.ini is ~14.6 KiB; exercise realistic buffer sizing (>8 KiB).
        for idx in range(280):
            lines.append(f'JCI_COMPONENT_PADDING_{idx:03d}="PADDING_VALUE_{idx:03d}_XXXXXXXXXXXX"')
    return "\n".join(lines) + "\n"


def _minimal_sm_conf(wcp: bool) -> bytes:
    from tests.test_installer_preferences import InstallerPreferences

    txt = (
        InstallerPreferences()
        .profile(wcp)
        .replace(
            'name="jciMMUI" autorun="yes" reset_board="yes" path="/tmp/open-connect/feature/mmui.so"',
            'name="jciMMUI" path="/jci/mmui/svcjcimmui.so" autorun="yes" reset_board="yes"',
            1,
        )
    )
    inject = (
        '  <service type="process" name="jciGUI" path="/jci/opera/opera_dir/userjs/opera"'
        ' args="-u /jci/gui/index.html" autorun="yes"/>\n'
    )
    return txt.replace("<services>\n", "<services>\n" + inject, 1).encode()


def _minimal_mmui_xml() -> bytes:
    return (ROOT / "tests/fixtures/ui-profile.xml").read_bytes()


def _build_region_env(td: Path, reg: dict, *, include_preset: str | None = None):
    """Build a complete synthetic CMU rootfs + USB session for a given region."""
    root = td / f"root-{reg['name']}"
    sess = td / f"sess-{reg['name']}"
    for sub in (
        "usr/bin",
        "usr/sbin",
        "etc/ssh",
        "jci/sm",
        "jci/scripts",
        "jci/mmui/uia",
        "jci/vui/plugins",
        "jci/gui/apps/system/js",
        "jci/gui/apps/syssettings/js",
        "jci/gui/framework/js",
        "jci/gui/common/js",
        "jci/lib",
        "jci/vbs/modules",
        "jci/devicemanager",
        "jci/lvds",
        "jci/devices",
        "jci/carplay",
        "jci/nms",
        "jci/bds",
        "lib/firmware/ti-connectivity",
        "config/common/log",
        "tmp/mnt/data_persist",
        "tmp/mnt/sda1/open-connect",
        "tmp/open-connect",
        "proc/self",
        "dev",
        "sys/class/nvram/nv-config/keys",
    ):
        (root / sub).mkdir(parents=True, exist_ok=True)
    sess.mkdir(parents=True, exist_ok=True)

    (root / "jci/version.ini").write_text(
        _make_version_ini(reg["ver"], reg["patch"], reg["flavor"])
    )
    (root / "proc/self/mounts").write_text(
        "rootfs / rootfs rw 0 0\n"
        "/dev/ffx01p1 / relfs ro,noatime 0 0\n"
        "/dev/mmcblk0p2 /tmp/mnt/data_persist relfs rw,noatime 0 0\n"
        "/dev/sda1 /tmp/mnt/sda1 vfat rw,noatime 0 0\n"
    )
    (root / "dev/urandom").write_bytes(os.urandom(8192))
    (root / "sys/class/nvram/nv-config/keys/lvds_speed_restriction").write_text("enable\n")
    (root / "sys/class/nvram/nv-config/add").write_text("")
    (root / "sys/class/nvram/nv-config/remove").write_text("")
    (root / "sys/class/nvram/nv-config/commit").write_text("")
    (root / "etc/passwd").write_text("cmu:x:0:0:CMU:/home/cmu:/bin/sh\n")
    (root / "etc/ssh/sshd_config").write_text(
        "Port 36000\nAuthorizedKeysFile /config-mfg/authorized_keys /owner/keys.%u\n"
        "PasswordAuthentication no\n"
    )

    sm_normal = _minimal_sm_conf(False)
    sm_wcp = _minimal_sm_conf(True)
    mmui_xml = _minimal_mmui_xml()
    index_html = (
        b"<!DOCTYPE html>\n<html>\n<head>\n"
        b'  <script type="text/javascript" src="common/js/logDefaults.js"></script>\n'
        b"</head>\n<body>\n"
        b"  <script>\n"
        b"  var baseApp = new BaseApp();\n"
        b"  framework.init();\n"
        b"  </script>\n"
        b"</body>\n</html>\n"
    )
    autostart_bytes = (
        b"#!/bin/sh\n"
        b"if true; then\n"
        b"        echo $MESSAGE_NORMALMODE\n"
        b"                sleep 1\n"
        b"                $(/jci/scripts/get_board_type.sh)\n"
        b"fi\n"
    )
    uia_so = bytes(674047)
    mmui_so = bytes(20000)
    vui_so_bytes = bytearray(95537)
    vui_so_bytes[68196 : 68196 + 24] = b"/jci/vui/vui_config.xml\x00"
    vui_patch = b"/tmp/open-connect/v.xml\x00"
    vui_expected = bytearray(vui_so_bytes)
    vui_expected[68196 : 68196 + 24] = vui_patch
    vui_xml = b'<vui><PluginsFolder value="/jci/vui/plugins"/></vui>\n'
    cp_so_bytes = bytearray(0x1A8654 + 64)
    cp_so_bytes[0x1A8654 : 0x1A8654 + 39] = b"/jci/carplay/carplay_config_create.xml\x00"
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
    cp_xml_bytes = (
        b'<carplay><hid lowFidelity="TRUE" multiTouch="FALSE"/>'
        b'<screen heightPixel="480" widthPixel="800"/></carplay>\n'
    )

    wl_delta = reg["wl_delta"]
    wl_fw_bytes = bytearray(b"\xaa" * (0x3F3A1 + wl_delta + 64))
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
        wl_fw_exp[off + wl_delta : off + wl_delta + len(rep)] = rep

    ap_xml_bytes = (
        b"<AP_PROFILES><AP_SETTINGS_WPA>\n"
        b"<wpa_pairwise>2</wpa_pairwise>\n"
        b"<logger_syslog_level>2</logger_syslog_level>\n"
        b"<logger_stdout_level>2</logger_stdout_level>\n"
        b"<beacon_int>100</beacon_int>\n"
        b"<ht_capab>[SMPS-STATIC][GF][SHORT-GI-20][RX-STBC1]</ht_capab>\n"
        b"</AP_SETTINGS_WPA></AP_PROFILES>\n"
    )
    ap_xml_exp = (
        b"<AP_PROFILES><AP_SETTINGS_WPA>\n"
        b"<wpa_pairwise>4</wpa_pairwise>\n"
        b"<logger_syslog_level>4</logger_syslog_level>\n"
        b"<logger_stdout_level>4</logger_stdout_level>\n"
        b"<beacon_int>40</beacon_int>\n"
        b"<ht_capab>[SHORT-GI-20][RX-STBC1]</ht_capab>\n"
        b"</AP_SETTINGS_WPA></AP_PROFILES>\n"
    )
    start_wifi_bytes = (
        b"#!/bin/sh\n"
        b"insmod /lib/modules/3.0.35/kernel/drivers/net/wireless/wl12xx/wl12xx.ko\n"
        b"touch /var/run/start_wifi_ready\n"
    )
    start_wifi_exp = (
        b"#!/bin/sh\n"
        b"insmod /lib/modules/3.0.35/kernel/drivers/net/wireless/wl12xx/wl12xx.ko ap_ch_is_dominant=1\n"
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
        b'<bds><btRadio enableRoleSwitch="false"/>\n'
        b"  <serviceConfiguration>\n  </serviceConfiguration>\n</bds>\n"
    )
    bds_xml_exp = (
        b'<bds><btRadio enableRoleSwitch="true"/>\n'
        b"  <serviceConfiguration>\n"
        b'       <serialPort id="15" name="Android Auto Wireless" noOfInstances="1"'
        b' critical="false" enabled="true" uuidServer="4DE17A0052CB11E6BDF40800200C9A66"'
        b' uuidClient="4DE17A0052CB11E6BDF40800200C9A66" writeDelay="3"/>\n'
        b"  </serviceConfiguration>\n</bds>\n"
    )
    jci_fw_bytes = (
        b"#!/bin/sh\n"
        b'echo "No chain for WCP packets"\n'
        b"$IPTABLES -A INPUT -p tcp -i wlan0 --dport 53 -m state --state NEW -j ACCEPT\n"
    )
    jci_fw_exp = (
        b"#!/bin/sh\n"
        b'echo "No chain for WCP packets"\n'
        b"        $IPTABLES -N wcp_packets\n"
        b"$IPTABLES -A INPUT -p tcp -i wlan0 --dport 53 -m state --state NEW -j ACCEPT\n"
        b"    $IPTABLES -A INPUT -p tcp -i wlan0 -s 192.168.100.0/24 --dport 5277"
        b" -m state --state NEW -j ACCEPT\n"
    )

    stock_files = {
        "originals/autostart": ("usr/bin/autostart", autostart_bytes, 0o755),
        "root/sm.conf": ("jci/sm/sm.conf", sm_normal, 0o644),
        "root/sm_WCP.conf": ("jci/sm/sm_WCP.conf", sm_wcp, 0o644),
        "root/board.sh": ("jci/scripts/get_board_type.sh", b"#!/bin/sh\nexit 1\n", 0o755),
        "root/mmui.so": ("jci/mmui/svcjcimmui.so", bytes(mmui_so), 0o755),
        "root/mmui.xml": ("jci/mmui/mmui_config.xml", mmui_xml, 0o644),
        "root/uia.so": ("jci/mmui/uia/libjciuiasystem.so", bytes(uia_so), 0o755),
        "root/index.html": ("jci/gui/index.html", index_html, 0o644),
        "root/system-app.js": ("jci/gui/apps/system/js/systemApp.js", b"// sys\n", 0o644),
        "root/settings-app.js": (
            "jci/gui/apps/syssettings/js/syssettingsApp.js",
            b"// set\n",
            0o644,
        ),
        "root/base-app.js": ("jci/gui/framework/js/BaseApp.js", b"// base\n", 0o644),
        "root/manager.so": ("jci/lib/libjciuiamgr.so", b"stock manager\n", 0o755),
        "root/device-master.xml": (
            "etc/devmgr_config_master.xml",
            f"<dm region='{reg['name']}'/>\n".encode(),
            0o644,
        ),
        "root/eem.so": ("jci/vbs/modules/libjcimod_eem.so", b"eem\n", 0o755),
        "root/device-manager.so": ("jci/devicemanager/libdevicemanager.so", b"devmgr\n", 0o755),
        "root/rungetty": ("usr/bin/rungetty", b"rungetty\n", 0o755),
        "root/sshd": ("usr/sbin/sshd", b"sshd\n", 0o755),
        "root/ssh-keygen": ("usr/bin/ssh-keygen", b"ssh-keygen\n", 0o755),
        "root/framework.js": ("jci/gui/framework/js/GuiFramework.js", b"// fw\n", 0o644),
        "root/lvds-service": ("jci/lvds/lvds_service", f"lvds-{reg['name']}\n".encode(), 0o755),
        "root/runlogin": ("usr/bin/runlogin", b"stock runlogin\n", 0o755),
        "base/settings.txt": ("config/common/log/settings.txt", b"COMMON_LOG_LEVEL=Info\n", 0o644),
        "base/libjcicommon.so": ("jci/lib/libjcicommon.so", b"libjcicommon\n", 0o755),
        "base/log-defaults.js": ("jci/gui/common/js/logDefaults.js", b"// log\n", 0o644),
        "base/vui/vui.so": ("jci/vui/svcjcivui.so", bytes(vui_so_bytes), 0o755),
        "base/vui/vui.xml": ("jci/vui/vui_config.xml", vui_xml, 0o644),
        "touch/devices/svc": ("jci/devices/svc-com-jci-cpp-devices.so", b"devices svc\n", 0o755),
        "touch/devices/lib": ("jci/lib/libjcidevices.so", b"devices lib\n", 0o755),
        "carplay/blmjcicarplay.so": ("jci/carplay/blmjcicarplay.so", bytes(cp_so_bytes), 0o755),
        "carplay/carplayd": ("usr/bin/carplayd", b"stock carplayd\n", 0o755),
        "carplay/carplay.xml": ("jci/carplay/carplay_config_create.xml", cp_xml_bytes, 0o644),
        "wireless/wl128x-fw-4-sr.bin": (
            "lib/firmware/ti-connectivity/wl128x-fw-4-sr.bin",
            bytes(wl_fw_bytes),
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
        pin_lines.append(f"{pin_key}={_sha(content)}\n")
    pin_lines.extend(
        [
            f"originals/mmui.xml={_sha(mmui_xml)}\n",
            f"composed/vui.so={_sha(bytes(vui_expected))}\n",
            f"composed/blmjcicarplay.so={_sha(bytes(cp_so_exp))}\n",
            f"composed/wl128x-fw-4-sr.bin={_sha(bytes(wl_fw_exp))}\n",
            f"composed/ap_profiles.xml={_sha(ap_xml_exp)}\n",
            f"composed/start_wifi.sh={_sha(start_wifi_exp)}\n",
            f"composed/BdsConfiguration.xml={_sha(bds_xml_exp)}\n",
            f"composed/jci-fw.sh={_sha(jci_fw_exp)}\n",
        ]
    )
    pins_file = td / f"pins-{reg['name']}.txt"
    pins_file.write_text("".join(pin_lines))

    # Populate /jci/vui/plugins according to region: EU & ADR omit vui_plugin_xm{audio,data}.{so,xml}!
    ui_mod_lines = []
    for raw in (ASSETS / "ui-modules.tsv").read_text().splitlines():
        if raw.startswith("vui\t"):
            parts = raw.split("\t")
            plug_bytes = f"synthetic {parts[1]}\n".encode()
            parts[3] = _sha(plug_bytes)
            if reg["has_xm_vui"] or parts[1] not in NON_NA_ABSENT_VUI:
                p = root / "jci/vui/plugins" / parts[1]
                p.write_bytes(plug_bytes)
                p.chmod(0o644)
            ui_mod_lines.append("\t".join(parts))
        else:
            ui_mod_lines.append(raw)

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
        "wireless.sh",
        "wireless-device.awk",
        "preferences.awk",
        "services.tsv",
        "sm-profile.awk",
        "VERSION",
    ):
        shutil.copyfile(ASSETS / name, sess / name)
        (sess / name).chmod(0o600)
    (sess / "ui-modules.tsv").write_text("\n".join(ui_mod_lines) + "\n")
    (sess / "ui-modules.tsv").chmod(0o600)
    (sess / "INSTANCE").write_text(f"region-e2e-{reg['name']}\n")
    (sess / "INSTANCE").chmod(0o600)

    # Patch blobs matching our synthetic ELF sizes
    (sess / "native.bin").write_bytes(b"\x01\x02\x03\x04" * 16)
    (sess / "branch.bin").write_bytes(b"\xeb\x00\x00\x00")
    (sess / "sizes.bin").write_bytes(struct.pack("<II", 0x6F79C + 64, 0x6F79C + 64))
    (sess / "layout.bin").write_bytes(struct.pack("<II", 0x11223344, 0x55667788))
    (sess / "layout.txt").write_text("40 0\n44 4\n")
    (sess / "mmui-path.bin").write_bytes(b"/tmp/open-connect/feature/mmui.xml\x00")
    (sess / "mmui-sizes.bin").write_bytes(struct.pack("<II", 15847, 15847))
    (sess / "mmui-length.bin").write_bytes(struct.pack("<I", 0xE3A02023))
    (sess / "mmui-pointer.bin").write_bytes(struct.pack("<I", 0x00001400))
    (sess / "mmui-count-pointer.bin").write_bytes(struct.pack("<I", 0x000021F8))
    (sess / "vui-path.bin").write_bytes(vui_patch)
    for aux in (
        "touch-disable.so",
        "aa.so",
        "aa-nms.so",
        "aa-tcp.so",
        "carplay-touch.so",
        "carplay-dialog.so",
        "usbmgr.so",
        "ignition",
    ):
        (sess / aux).write_bytes(f"synthetic {aux}\n".encode())
        (sess / aux).chmod(0o700)

    for name, src in (
        ("install", host_install()),
        ("api", host_api()),
        ("boot-select", host_boot_select()),
        ("flush", host_flush()),
    ):
        shutil.copyfile(src, sess / name)
        (sess / name).chmod(0o700)

    manifest_rows = []
    for p in sorted(sess.iterdir()):
        if p.name == "files.sha256":
            continue
        manifest_rows.append(f"{_sha(p.read_bytes())}  {p.name}\n")
    (sess / "files.sha256").write_text("".join(manifest_rows))
    (sess / "files.sha256").chmod(0o600)

    # Mirror USB files onto /tmp/mnt/sda1/open-connect for preset tests
    usb_dir = root / "tmp/mnt/sda1/open-connect"
    for p in sess.iterdir():
        shutil.copyfile(p, usb_dir / p.name)
    if include_preset is not None:
        (root / "tmp/mnt/sda1/open-connect.prefs").write_text(include_preset)

    fake_sshd = root / "fake-sshd"
    fake_sshd.write_text("#!/bin/sh\nexit 0\n")
    fake_sshd.chmod(0o700)
    (root / "proc/sys/kernel/random").mkdir(parents=True, exist_ok=True)
    (root / "proc/sys/kernel/random/boot_id").write_text("12345678-1234-1234-1234-123456789abc\n")
    (root / "tmp/open-connect").chmod(0o700)
    (root / "tmp/open-connect/lock").write_bytes(b"")
    (root / "tmp/open-connect/lock").chmod(0o600)
    (root / "tmp/open-connect/usb-runtime").symlink_to(sess)

    env = {
        **os.environ,
        "OC_HOST_ROOT": str(root),
        "OC_HOST_NONROOT": "1",
        "OC_HOST_PINS": str(pins_file),
        "OC_HOST_SSHD": str(fake_sshd),
        "OC_HOST_WIRELESS_FILE": str(root / "no-wireless"),
    }
    return root, sess, env, bytes(wl_fw_exp)


class RegionalEndToEndMatrixTest(unittest.TestCase):
    def test_run_sh_accepts_exact_region_tuples_and_refuses_mismatches(self):
        run_src = (ASSETS / "run.sh").read_text()
        with tempfile.TemporaryDirectory() as td_s:
            td = Path(td_s)
            vfile = td / "version.ini"
            script = td / "run.sh"
            # Stop right after version/region gate by exiting 0 before location check.
            marker = 'source=$(dirname "$(readlink -f "$0")")'
            self.assertIn(marker, run_src)
            patched = (
                run_src.replace("/jci/version.ini", str(vfile))
                .replace('test "$(id -u)" = 0 || refuse privileges', "true")
                .replace('logger -t open-connect "USB refused: $1"', 'printf "REFUSED:%s\\n" "$1"')
                .replace(marker, 'printf "ACCEPTED\\n"; exit 0')
            )
            script.write_text(patched)
            script.chmod(0o700)

            for reg in REGIONS:
                with self.subTest(accept=reg["name"]):
                    vfile.write_text(_make_version_ini(reg["ver"], reg["patch"], reg["flavor"]))
                    r = subprocess.run(["/bin/sh", str(script)], capture_output=True, text=True)
                    self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                    self.assertEqual(r.stdout.strip(), "ACCEPTED")

            bad_cases = [
                ("NA_wrong_ver_333", "MAZ_CMU-150_74.00.333", "A", "cmu150_NA", "firmware"),
                ("EU_wrong_ver_333", "MAZ_CMU-150_74.00.333", "A", "cmu150_EU", "firmware"),
                ("ADR_wrong_ver_324", "MAZ_CMU-150_74.00.324", "A", "cmu150_ADR", "firmware"),
                ("NA_wrong_patch", "MAZ_CMU-150_74.00.324", "B", "cmu150_NA", "patch"),
                ("JP_unknown_region", "MAZ_CMU-150_74.00.324", "A", "cmu150_JP", "region"),
            ]
            for label, ver, patch, flavor, expect_reason in bad_cases:
                with self.subTest(refuse=label):
                    vfile.write_text(_make_version_ini(ver, patch, flavor, pad_to_15k=False))
                    r = subprocess.run(["/bin/sh", str(script)], capture_output=True, text=True)
                    self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                    self.assertEqual(r.stdout.strip(), f"REFUSED:{expect_reason}")

            # Missing or symlinked /jci/version.ini must refuse with firmware (not patch)
            vfile.unlink()
            r_miss = subprocess.run(["/bin/sh", str(script)], capture_output=True, text=True)
            self.assertEqual(r_miss.returncode, 1)
            self.assertEqual(r_miss.stdout.strip(), "REFUSED:firmware")
            real_v = td / "real-version.ini"
            real_v.write_text(_make_version_ini("MAZ_CMU-150_74.00.324", "A", "cmu150_NA"))
            vfile.symlink_to(real_v)
            r_sym = subprocess.run(["/bin/sh", str(script)], capture_output=True, text=True)
            self.assertEqual(r_sym.returncode, 1)
            self.assertEqual(r_sym.stdout.strip(), "REFUSED:firmware")

    def test_full_lifecycle_matrix_all_regions(self):
        for reg in REGIONS:
            with self.subTest(region=reg["name"]), tempfile.TemporaryDirectory() as td_s:
                td = Path(td_s).resolve()
                preset = "OCPREFS1\nbase=1\nwireless=1\naa-wireless=1\n"
                root, sess, env, wl_fw_exp = _build_region_env(td, reg, include_preset=preset)
                data = root / "tmp/mnt/data_persist/open-connect"

                # 1. Cold install (including preset check + 21-file composition + WL128x delta + profiles)
                r_inst = subprocess.run(
                    [str(sess / "install"), str(sess)],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=30,
                )
                self.assertEqual(r_inst.returncode, 0, r_inst.stdout + r_inst.stderr)
                rec = (data / "record").read_text().strip().split("|")
                self.assertEqual(rec[1], "active")
                pkg_id, snap_id = rec[3], rec[5]

                # Verify WL128x composed output matches exact region Soft Gemini Table 6 delta!
                composed_wl = (data / "composed" / pkg_id / "wl128x-fw-4-sr.bin").read_bytes()
                self.assertEqual(composed_wl, wl_fw_exp)

                # Verify regional DAB & XM profile rendering across sm.conf, mmui.xml, vui-plugins.list, index.html
                snap_dir = data / "snapshots" / snap_id
                sm_norm = (snap_dir / "sm-normal.conf").read_text()
                mmui_xml = (snap_dir / "mmui.xml").read_text()
                vui_list = (snap_dir / "vui-plugins.list").read_text().splitlines()
                index_html = (snap_dir / "index.html").read_text()

                dab_line = next(ln for ln in sm_norm.splitlines() if 'name="jciDAB"' in ln)
                if reg["keep_dab"]:
                    self.assertIn('autorun="yes"', dab_line)
                    self.assertIn('name="dab"', mmui_xml)
                    self.assertIn("vui_plugin_dab.so", vui_list)
                    self.assertIn("vui_plugin_dab.xml", vui_list)
                    self.assertNotIn("stitcher,dab,tv", index_html)
                    self.assertIn("stitcher,tv,aharadio,dvd", index_html)
                else:
                    self.assertIn('autorun="no"', dab_line)
                    self.assertNotIn('name="dab"', mmui_xml)
                    self.assertNotIn("vui_plugin_dab.so", vui_list)
                    self.assertNotIn("vui_plugin_dab.xml", vui_list)
                    self.assertIn("stitcher,dab,tv,aharadio,dvd", index_html)

                if reg["has_xm_vui"]:
                    for xm in NON_NA_ABSENT_VUI:
                        self.assertIn(xm, vui_list)
                else:
                    for xm in NON_NA_ABSENT_VUI:
                        self.assertNotIn(xm, vui_list)
                # Every listed VUI plugin MUST actually exist on disk for this region!
                for plug in vui_list:
                    self.assertTrue((root / "jci/vui/plugins" / plug).is_file(), plug)

                # 2. Boot selection (`boot-select select`) succeeds and stages valid VUI plugin symlinks
                r_boot = subprocess.run(
                    [str(root / "usr/bin/open-connect-boot-select"), "select", str(root)],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=30,
                )
                self.assertEqual(r_boot.returncode, 0, r_boot.stdout + r_boot.stderr)
                self.assertEqual((root / "tmp/open-connect/selected").read_text().strip(), snap_id)
                staged_vui = root / "tmp/open-connect/feature/vui-plugins"
                self.assertEqual(
                    sorted(p.name for p in staged_vui.iterdir()),
                    sorted(vui_list),
                )
                self.assertIn('path="/tmp/open-connect/feature/aap_service"', sm_norm)
                self.assertTrue((root / "tmp/open-connect/feature/aa-tcp.so").is_file())
                self.assertEqual(
                    (root / "tmp/open-connect/feature/aa-tcp.so").stat().st_mode & 0o777, 0o755
                )
                self.assertTrue((root / "tmp/open-connect/feature/aap_service").is_file())
                self.assertEqual(
                    (root / "tmp/open-connect/feature/aap_service").stat().st_mode & 0o777, 0o700
                )

                # 3. Settings API toggle (`siriusxm=0`) re-renders cleanly per region
                ram = root / "tmp/open-connect"
                (ram / "sessions").mkdir(mode=0o700, exist_ok=True)
                set_sess = ram / "sessions/session-set100"
                set_sess.mkdir(mode=0o700)
                for nm in ("files.sha256", "api", "VERSION"):
                    shutil.copyfile(data / "packages" / pkg_id / nm, set_sess / nm)
                    (set_sess / nm).chmod(0o700 if nm == "api" else 0o600)
                (ram / "runtime").symlink_to(set_sess)

                def api_handle(
                    session: Path,
                    snap: str,
                    op: str,
                    arg: str = "-",
                    exp: str = "-",
                    des: str = "-",
                ) -> dict:
                    (root / "dev/urandom").write_bytes(os.urandom(8192))
                    r = subprocess.run(
                        [str(sess / "api"), "--handle", str(session), snap, op, arg, exp, des],
                        capture_output=True,
                        text=True,
                        env=env,
                        timeout=30,
                    )
                    self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                    return json.loads(r.stdout)

                res_sxm = api_handle(set_sess, snap_id, "set", "siriusxm", "1", "0")
                self.assertTrue(res_sxm["ok"], res_sxm)
                rec_sxm = (data / "record").read_text().strip().split("|")
                snap_sxm = rec_sxm[5]
                snap_sxm_dir = data / "snapshots" / snap_sxm
                sm_sxm = (snap_sxm_dir / "sm-normal.conf").read_text()
                mmui_sxm = (snap_sxm_dir / "mmui.xml").read_text()
                idx_sxm = (snap_sxm_dir / "index.html").read_text()
                vui_sxm = (snap_sxm_dir / "vui-plugins.list").read_text().splitlines()
                dab_line_sxm = next(ln for ln in sm_sxm.splitlines() if 'name="jciDAB"' in ln)
                self.assertNotIn("vui_plugin_satradio.so", vui_sxm)
                if reg["keep_dab"]:
                    self.assertIn('autorun="yes"', dab_line_sxm)
                    self.assertIn('name="dab"', mmui_sxm)
                    self.assertNotIn("stitcher,dab,tv", idx_sxm)
                    self.assertIn("vui_plugin_dab.so", vui_sxm)
                    self.assertIn("vui_plugin_dab.xml", vui_sxm)
                else:
                    self.assertIn('autorun="no"', dab_line_sxm)
                    self.assertNotIn('name="dab"', mmui_sxm)
                    self.assertIn("stitcher,dab,tv,aharadio,dvd", idx_sxm)
                    self.assertNotIn("vui_plugin_dab.so", vui_sxm)
                    self.assertNotIn("vui_plugin_dab.xml", vui_sxm)

                # Toggle siriusxm back 0 -> 1 and base 1 -> 0 -> 1 cleanly per region
                res_sxm_on = api_handle(set_sess, snap_sxm, "set", "siriusxm", "0", "1")
                self.assertTrue(res_sxm_on["ok"], res_sxm_on)
                snap_sxm_on = (data / "record").read_text().strip().split("|")[5]
                vui_sxm_on = (
                    (data / "snapshots" / snap_sxm_on / "vui-plugins.list").read_text().splitlines()
                )
                self.assertIn("vui_plugin_satradio.so", vui_sxm_on)
                if reg["keep_dab"]:
                    self.assertIn("vui_plugin_dab.so", vui_sxm_on)
                    for xm in NON_NA_ABSENT_VUI:
                        self.assertNotIn(xm, vui_sxm_on)

                res_b0 = api_handle(set_sess, snap_sxm_on, "set", "base", "1", "0")
                self.assertTrue(res_b0["ok"], res_b0)
                snap_b0 = (data / "record").read_text().strip().split("|")[5]
                self.assertEqual(
                    (data / "snapshots" / snap_b0 / "vui-plugins.list").read_text(), ""
                )
                dab_b0 = next(
                    ln
                    for ln in (data / "snapshots" / snap_b0 / "sm-normal.conf")
                    .read_text()
                    .splitlines()
                    if 'name="jciDAB"' in ln
                )
                self.assertIn('autorun="yes"', dab_b0)

                # 4. Uninstall cleanly restores stock state and removes persistence dir
                res_un = api_handle(sess, snap_b0, "uninstall")
                self.assertTrue(res_un["ok"], res_un)
                self.assertFalse(data.exists())
                self.assertFalse((root / "usr/bin/open-connect-boot-select").exists())

    def test_regional_extended_scenarios(self):
        """Cover default base=0->1, import prefs, upgrade/reuse + orig fallback, touch=2 reconcile, boot-recover, DAB/pin fail-closed."""
        for reg in REGIONS:
            with self.subTest(region=reg["name"]), tempfile.TemporaryDirectory() as td_s:
                td = Path(td_s).resolve()
                # 1) Default fresh install (base=0, no preset) -> API set base 0 -> 1 + seal-publish
                root, sess, env, wl_fw_exp = _build_region_env(td, reg, include_preset=None)
                data = root / "tmp/mnt/data_persist/open-connect"
                ram = root / "tmp/open-connect"
                r_inst = subprocess.run(
                    [str(sess / "install"), str(sess)],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=30,
                )
                self.assertEqual(r_inst.returncode, 0, r_inst.stdout + r_inst.stderr)
                rec = (data / "record").read_text().strip().split("|")
                pkg_id, snap0 = rec[3], rec[5]
                self.assertEqual((data / "snapshots" / snap0 / "vui-plugins.list").read_text(), "")
                r_boot0 = subprocess.run(
                    [str(root / "usr/bin/open-connect-boot-select"), "select", str(root)],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=30,
                )
                self.assertEqual(r_boot0.returncode, 0, r_boot0.stdout + r_boot0.stderr)

                (ram / "sessions").mkdir(mode=0o700, exist_ok=True)
                set_sess = ram / "sessions/session-setext"
                set_sess.mkdir(mode=0o700)
                for nm in ("files.sha256", "api", "VERSION"):
                    shutil.copyfile(data / "packages" / pkg_id / nm, set_sess / nm)
                    (set_sess / nm).chmod(0o700 if nm == "api" else 0o600)
                (ram / "runtime").symlink_to(set_sess)

                def api_call(session, snap, op, arg="-", exp="-", des="-", expect_ok=True):
                    (root / "dev/urandom").write_bytes(os.urandom(8192))
                    r = subprocess.run(
                        [str(sess / "api"), "--handle", str(session), snap, op, arg, exp, des],
                        capture_output=True,
                        text=True,
                        env=env,
                        timeout=30,
                    )
                    if expect_ok:
                        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                    return json.loads(r.stdout)

                # set base 0 -> 1 via Settings API + seal-publish
                r_b1 = api_call(set_sess, snap0, "set", "base", "0", "1")
                self.assertTrue(r_b1["ok"], r_b1)
                snap1 = (data / "record").read_text().strip().split("|")[5]
                s1 = data / "snapshots" / snap1
                vui1 = (s1 / "vui-plugins.list").read_text().splitlines()
                sm1 = (s1 / "sm-normal.conf").read_text()
                mmui1 = (s1 / "mmui.xml").read_text()
                idx1 = (s1 / "index.html").read_text()
                dab1 = next(ln for ln in sm1.splitlines() if 'name="jciDAB"' in ln)
                if reg["keep_dab"]:
                    self.assertIn('autorun="yes"', dab1)
                    self.assertIn('name="dab"', mmui1)
                    self.assertNotIn("stitcher,dab,tv", idx1)
                    self.assertIn("vui_plugin_dab.so", vui1)
                    self.assertIn("vui_plugin_dab.xml", vui1)
                    for xm in NON_NA_ABSENT_VUI:
                        self.assertNotIn(xm, vui1)
                else:
                    self.assertIn('autorun="no"', dab1)
                    self.assertNotIn('name="dab"', mmui1)
                    self.assertIn("stitcher,dab,tv,aharadio,dvd", idx1)
                    self.assertNotIn("vui_plugin_dab.so", vui1)

                # 2) boot-select / seal-publish reject tampered vui-plugins.list violating regional DAB/XM policy
                #    (with positive control using only the 6 allowed work files so the test is non-vacuous!)
                allowed_work_files = (
                    "config",
                    "sm-normal.conf",
                    "sm-wcp.conf",
                    "mmui.xml",
                    "index.html",
                    "vui-plugins.list",
                )
                rec_lines = (data / "record").read_text()
                rec_snap0 = rec_lines.replace(f"|{snap1}|", f"|{snap0}|")
                (data / "record").write_text(rec_snap0)

                def run_seal_publish(work_name, vui_entries):
                    wdir = data / "snapshots" / work_name
                    if wdir.exists():
                        shutil.rmtree(wdir)
                    wdir.mkdir(mode=0o700)
                    for fn in allowed_work_files:
                        shutil.copyfile(s1 / fn, wdir / fn)
                        (wdir / fn).chmod(0o600)
                    (wdir / "vui-plugins.list").write_text("\n".join(vui_entries) + "\n")
                    (wdir / "vui-plugins.list").chmod(0o600)
                    res = subprocess.run(
                        [
                            str(root / "usr/bin/open-connect-boot-select"),
                            "seal-publish",
                            str(root),
                            snap0,
                            str(wdir.relative_to(root)),
                        ],
                        capture_output=True,
                        text=True,
                        env=env,
                        timeout=30,
                    )
                    shutil.rmtree(wdir, ignore_errors=True)
                    return res

                # Positive control: valid regional vui-plugins.list succeeds (proves non-vacuous!)
                r_ok_seal = run_seal_publish(".new-ok-vui", vui1)
                self.assertEqual(r_ok_seal.returncode, 0, r_ok_seal.stdout + r_ok_seal.stderr)
                ok_pub_id = r_ok_seal.stdout.strip()
                if ok_pub_id and ok_pub_id != snap1:
                    shutil.rmtree(data / "snapshots" / ok_pub_id, ignore_errors=True)

                # Negative controls: cross-region DAB/XM violations MUST fail closed!
                if reg["keep_dab"]:
                    bad_cases = [
                        ("missing_dab", [p for p in vui1 if not p.startswith("vui_plugin_dab.")]),
                        ("injected_xm", [*vui1, "vui_plugin_xmaudio.so"]),
                    ]
                    xm_file = root / "jci/vui/plugins/vui_plugin_xmaudio.so"
                    xm_file.write_bytes(b"synthetic-xm-for-policy-test\n")
                else:
                    bad_cases = [
                        ("injected_dab", [*vui1, "vui_plugin_dab.so", "vui_plugin_dab.xml"]),
                    ]
                    xm_file = None
                for label, bad_vui in bad_cases:
                    r_bad_seal = run_seal_publish(f".new-bad-{label}", bad_vui)
                    self.assertNotEqual(
                        r_bad_seal.returncode,
                        0,
                        f"{reg['name']} seal-publish must reject {label}",
                    )
                if xm_file is not None:
                    xm_file.unlink(missing_ok=True)
                (data / "record").write_text(rec_lines)

                # 2b) boot-select audit (oc_identity_coverage) rejects cross-region pin mismatches!
                r_aud_ok = subprocess.run(
                    [
                        str(root / "usr/bin/open-connect-boot-select"),
                        "audit",
                        str(root),
                        snap1,
                    ],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=30,
                )
                self.assertEqual(r_aud_ok.returncode, 0, r_aud_ok.stdout + r_aud_ok.stderr)
                pins_path = Path(env["OC_HOST_PINS"])
                orig_pins_txt = pins_path.read_text()
                for pin_key in (
                    "root/device-master.xml",
                    "root/lvds-service",
                    "composed/wl128x-fw-4-sr.bin",
                ):
                    swapped = "".join(
                        f"{pin_key}={'0' * 64}\n" if ln.startswith(f"{pin_key}=") else ln
                        for ln in orig_pins_txt.splitlines(keepends=True)
                    )
                    pins_path.write_text(swapped)
                    r_aud_bad = subprocess.run(
                        [
                            str(root / "usr/bin/open-connect-boot-select"),
                            "audit",
                            str(root),
                            snap1,
                        ],
                        capture_output=True,
                        text=True,
                        env=env,
                        timeout=30,
                    )
                    self.assertNotEqual(
                        r_aud_bad.returncode,
                        0,
                        f"{reg['name']} boot-select audit must reject mismatched {pin_key}",
                    )
                pins_path.write_text(orig_pins_txt)

                # 2c) boot-select audit (oc_identity_coverage) rejects a sealed snapshot whose
                #     vui-plugins.list violates regional DAB/XM policy (even with valid boot.plan/manifest)!
                def build_tampered_sealed_snap(tampered_vui):
                    tdir = data / "snapshots/.new-audit-vui"
                    if tdir.exists():
                        shutil.rmtree(tdir)
                    tdir.mkdir(mode=0o700)
                    for p in s1.iterdir():
                        if p.name in ("files.sha256", "boot.plan", "vui-plugins.list"):
                            continue
                        shutil.copyfile(p, tdir / p.name)
                        (tdir / p.name).chmod(0o600)
                    vui_txt = "\n".join(tampered_vui) + "\n"
                    (tdir / "vui-plugins.list").write_text(vui_txt)
                    (tdir / "vui-plugins.list").chmod(0o600)
                    plan_in = []
                    for i, ln in enumerate((s1 / "boot.plan").read_text().splitlines()):
                        if i == 0:
                            plan_in.append(ln)
                            continue
                        parts = ln.split("|")
                        key, path, dig = parts[0], parts[1], parts[2]
                        if key == "current/vui-plugins.list":
                            plan_in.append(f"{key}|{path}|{_sha(vui_txt.encode())}")
                        elif key.startswith("base/vui/") and path.startswith("/jci/vui/plugins/"):
                            plug_name = key.split("base/vui/", 1)[1]
                            if plug_name in tampered_vui:
                                plan_in.append(f"{key}|{path}|{dig}")
                        else:
                            plan_in.append(f"{key}|{path}|{dig}")
                    existing_vui_keys = {
                        ln.split("|", 1)[0] for ln in plan_in[1:] if ln.startswith("base/vui/")
                    }
                    for plug in tampered_vui:
                        k = f"base/vui/{plug}"
                        if k not in existing_vui_keys:
                            pf = root / "jci/vui/plugins" / plug
                            plan_in.append(f"{k}|/jci/vui/plugins/{plug}|{_sha(pf.read_bytes())}")
                    with (tdir / "boot.plan").open("wb") as plan_out:
                        r_seal = subprocess.run(
                            [
                                str(root / "usr/bin/open-connect-boot-select"),
                                "seal",
                                str(root),
                                str(tdir.relative_to(root)),
                            ],
                            input=("\n".join(plan_in) + "\n").encode(),
                            stdout=plan_out,
                            stderr=subprocess.PIPE,
                            env=env,
                            timeout=30,
                        )
                    self.assertEqual(r_seal.returncode, 0, r_seal.stderr.decode(errors="replace"))
                    (tdir / "boot.plan").chmod(0o600)
                    mf_rows = [
                        f"{_sha(p.read_bytes())}  {p.name}\n"
                        for p in sorted(tdir.iterdir())
                        if p.name != "files.sha256"
                    ]
                    mf_txt = "".join(mf_rows)
                    (tdir / "files.sha256").write_text(mf_txt)
                    (tdir / "files.sha256").chmod(0o600)
                    tid = _sha(mf_txt.encode())
                    final_tdir = data / "snapshots" / tid
                    if final_tdir.exists():
                        shutil.rmtree(final_tdir)
                    tdir.rename(final_tdir)
                    return tid, final_tdir

                # Positive control for build_tampered_sealed_snap: valid vui1 passes boot-select audit!
                ok_tid, ok_tdir = build_tampered_sealed_snap(vui1)
                (data / "record").write_text(rec_lines.replace(f"|{snap1}|", f"|{ok_tid}|"))
                r_aud_ctrl = subprocess.run(
                    [
                        str(root / "usr/bin/open-connect-boot-select"),
                        "audit",
                        str(root),
                        ok_tid,
                    ],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=30,
                )
                (data / "record").write_text(rec_lines)
                if ok_tid != snap1:
                    shutil.rmtree(ok_tdir, ignore_errors=True)
                self.assertEqual(
                    r_aud_ctrl.returncode,
                    0,
                    f"{reg['name']} audit helper positive control failed: {r_aud_ctrl.stdout + r_aud_ctrl.stderr}",
                )

                if reg["keep_dab"]:
                    xm_f = root / "jci/vui/plugins/vui_plugin_xmaudio.so"
                    xm_f.write_bytes(b"synthetic-xm-audit-test\n")
                    audit_vui_cases = [
                        ("missing_dab", [p for p in vui1 if not p.startswith("vui_plugin_dab.")]),
                        ("injected_xm", [*vui1, "vui_plugin_xmaudio.so"]),
                    ]
                else:
                    xm_f = None
                    audit_vui_cases = [
                        ("injected_dab", [*vui1, "vui_plugin_dab.so", "vui_plugin_dab.xml"]),
                    ]
                for label, bad_vui in audit_vui_cases:
                    bad_tid, bad_tdir = build_tampered_sealed_snap(bad_vui)
                    (data / "record").write_text(rec_lines.replace(f"|{snap1}|", f"|{bad_tid}|"))
                    r_aud_vui = subprocess.run(
                        [
                            str(root / "usr/bin/open-connect-boot-select"),
                            "audit",
                            str(root),
                            bad_tid,
                        ],
                        capture_output=True,
                        text=True,
                        env=env,
                        timeout=30,
                    )
                    (data / "record").write_text(rec_lines)
                    shutil.rmtree(bad_tdir, ignore_errors=True)
                    self.assertNotEqual(
                        r_aud_vui.returncode,
                        0,
                        f"{reg['name']} boot-select audit must reject {label}",
                    )
                if xm_f is not None:
                    xm_f.unlink(missing_ok=True)

                # 3) import prefs with base=1 on EU/ADR
                if reg["keep_dab"]:
                    (root / "tmp/mnt/sda1/open-connect.prefs").write_text(
                        "OCPREFS1\nbase=1\nservice.siriusxm=0\n"
                    )
                    r_imp = api_call(set_sess, snap1, "import", "prefs")
                    self.assertTrue(r_imp["ok"], r_imp)
                    snap_imp = (data / "record").read_text().strip().split("|")[5]
                    vui_imp = (
                        (data / "snapshots" / snap_imp / "vui-plugins.list")
                        .read_text()
                        .splitlines()
                    )
                    self.assertIn("vui_plugin_dab.so", vui_imp)
                    self.assertNotIn("vui_plugin_satradio.so", vui_imp)
                    snap1 = snap_imp

                    # 4) touch=2 auto-downgrade in oc_transaction_reconcile (lines 793-825) preserves jciDAB!
                    r_t2 = api_call(set_sess, snap1, "set", "touch", "1", "2")
                    self.assertTrue(r_t2["ok"], r_t2)
                    rec_t2 = (data / "record").read_text().strip().split("|")
                    snap_t2 = rec_t2[5]
                    # Simulate interrupted update with touch=2 + drifted touch pin -> triggers downgrade re-render!
                    dev_path = root / "jci/devices/svc-com-jci-cpp-devices.so"
                    dev_orig = dev_path.read_bytes()
                    dev_path.write_bytes(b"corrupted-devices\n")
                    rec_t2[1] = "install"
                    rec_t2[6] = snap_t2
                    rec_t2[7] = snap_t2
                    (data / "record").write_text("|".join(rec_t2) + "\n")
                    (data / "record").chmod(0o600)
                    r_rec = api_call(sess, rec_t2[2], "recover")
                    self.assertTrue(r_rec["ok"], r_rec)
                    snap_after = (data / "record").read_text().strip().split("|")[5]
                    self.assertNotEqual(snap_after, snap_t2)
                    self.assertIn(
                        "\ntouch=0\n", (data / "snapshots" / snap_after / "config").read_text()
                    )
                    sm_after = (data / "snapshots" / snap_after / "sm-normal.conf").read_text()
                    dab_after = next(ln for ln in sm_after.splitlines() if 'name="jciDAB"' in ln)
                    self.assertIn('autorun="yes"', dab_after)
                    dev_path.write_bytes(dev_orig)
                    snap1 = snap_after

                    # 5) install --boot-recover <pkg_dir> <ram_exec_dir> reseals cleanly on EU/ADR
                    for p_ram in (
                        "selected",
                        "feature",
                        "ignition",
                        "access-selected",
                        ".native-selected",
                        "startup-times",
                        "v.xml",
                        "vui-hold.so",
                        "vui-plugins",
                        "boot-id",
                    ):
                        target_ram = ram / p_ram
                        if target_ram.is_dir() and not target_ram.is_symlink():
                            shutil.rmtree(target_ram)
                        elif target_ram.exists() or target_ram.is_symlink():
                            target_ram.unlink()
                    (root / "proc/sys/kernel/random/boot_id").write_text(
                        "22345678-1234-1234-1234-123456789abc\n"
                    )
                    r_brec = subprocess.run(
                        [
                            str(sess / "install"),
                            "--boot-recover",
                            str(data / "packages" / pkg_id),
                            str(sess),
                        ],
                        capture_output=True,
                        text=True,
                        env=env,
                        timeout=30,
                    )
                    self.assertEqual(r_brec.returncode, 0, r_brec.stdout + r_brec.stderr)
                    snap1 = (data / "record").read_text().strip().split("|")[5]
                    r_boot_after = subprocess.run(
                        [str(root / "usr/bin/open-connect-boot-select"), "select", str(root)],
                        capture_output=True,
                        text=True,
                        env=env,
                        timeout=30,
                    )
                    self.assertEqual(
                        r_boot_after.returncode, 0, r_boot_after.stdout + r_boot_after.stderr
                    )

                    # 6) Missing vui_plugin_dab.so fails closed on EU/ADR when enabling base=1
                    r_b0 = api_call(set_sess, snap1, "set", "base", "1", "0")
                    self.assertTrue(r_b0["ok"], r_b0)
                    snap_b0 = (data / "record").read_text().strip().split("|")[5]
                    dab_so = root / "jci/vui/plugins/vui_plugin_dab.so"
                    dab_bytes = dab_so.read_bytes()
                    dab_so.unlink()
                    r_nodab = api_call(set_sess, snap_b0, "set", "base", "0", "1", expect_ok=False)
                    self.assertFalse(r_nodab["ok"], r_nodab)
                    dab_so.write_bytes(dab_bytes)

        # 7) ADR same-region upgrade: valid oc_try_reuse_composed + rejecting mismatched wl128x reuse + /tmp/open-connect-orig fallback
        with tempfile.TemporaryDirectory() as td_s:
            td = Path(td_s).resolve()
            root, sess, env, wl_adr_exp = _build_region_env(
                td, REGIONS[2], include_preset="OCPREFS1\nbase=1\naa-wireless=1\n"
            )
            data = root / "tmp/mnt/data_persist/open-connect"
            r1 = subprocess.run(
                [str(sess / "install"), str(sess)],
                capture_output=True,
                text=True,
                env=env,
                timeout=30,
            )
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            old_pkg = (data / "record").read_text().strip().split("|")[3]
            old_wl_ino = (data / "composed" / old_pkg / "wl128x-fw-4-sr.bin").stat().st_ino

            # Simulate live Wireless AA boot: /lib/firmware/... has composed wl128x, /tmp/open-connect-orig/... has stock wl128x
            stock_wl = (root / "lib/firmware/ti-connectivity/wl128x-fw-4-sr.bin").read_bytes()
            orig_dir = root / "tmp/open-connect-orig"
            orig_dir.mkdir(mode=0o700)
            (orig_dir / "wl128x-fw-4-sr.bin").write_bytes(stock_wl)
            (orig_dir / "wl128x-fw-4-sr.bin").chmod(0o600)
            (root / "lib/firmware/ti-connectivity/wl128x-fw-4-sr.bin").write_bytes(wl_adr_exp)

            # Refresh /dev/urandom so oc_install_run mints a fresh INSTANCE/pkg_id (same compose inputs -> reuse!)
            (root / "dev/urandom").write_bytes(os.urandom(8192))
            r2 = subprocess.run(
                [str(sess / "install"), str(sess)],
                capture_output=True,
                text=True,
                env=env,
                timeout=30,
            )
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            rec2 = (data / "record").read_text().strip().split("|")
            new_pkg, new_snap = rec2[3], rec2[5]
            self.assertNotEqual(new_pkg, old_pkg)
            # Reused via hardlink!
            self.assertEqual(
                (data / "composed" / new_pkg / "wl128x-fw-4-sr.bin").stat().st_ino, old_wl_ino
            )

            # Simulate an older composed wl128x (e.g., NA/EU bytes) sealed consistently in old_snap/dependencies:
            # oc_dependencies_match passes, while oc_try_reuse_composed MUST reject reuse and recompose valid ADR bytes!
            (root / "lib/firmware/ti-connectivity/wl128x-fw-4-sr.bin").write_bytes(stock_wl)
            bad_wl = bytearray(wl_adr_exp)
            bad_wl[0] ^= 0xFF
            bad_wl_sha = _sha(bytes(bad_wl))
            old_wl_path = data / "composed" / new_pkg / "wl128x-fw-4-sr.bin"
            old_wl_path.unlink()
            old_wl_path.write_bytes(bytes(bad_wl))
            old_wl_path.chmod(0o600)
            comp_dir = data / "composed" / new_pkg
            comp_rows = [
                f"{_sha(p.read_bytes())}  {p.name}\n"
                for p in sorted(comp_dir.iterdir())
                if p.name != "files.sha256"
            ]
            (comp_dir / "files.sha256").write_text("".join(comp_rows))
            (comp_dir / "files.sha256").chmod(0o600)
            new_comp_mf_sha = _sha((comp_dir / "files.sha256").read_bytes())
            sdir = data / "snapshots" / new_snap
            dep_lines = []
            for ln in (sdir / "dependencies").read_text().splitlines():
                dig, key = ln.split("  ", 1)
                if key == f"composed-{new_pkg}/wl128x-fw-4-sr.bin":
                    dig = bad_wl_sha
                elif key == f"composed-{new_pkg}/files.sha256":
                    dig = new_comp_mf_sha
                dep_lines.append(f"{dig}  {key}\n")
            (sdir / "dependencies").write_text("".join(dep_lines))
            (sdir / "dependencies").chmod(0o600)
            snap_rows = [
                f"{_sha(p.read_bytes())}  {p.name}\n"
                for p in sorted(sdir.iterdir())
                if p.name != "files.sha256"
            ]
            (sdir / "files.sha256").write_text("".join(snap_rows))
            (sdir / "files.sha256").chmod(0o600)
            re_snap = _sha((sdir / "files.sha256").read_bytes())
            new_sdir = data / "snapshots" / re_snap
            sdir.rename(new_sdir)
            rec2[5] = re_snap
            (data / "record").write_text("|".join(rec2) + "\n")
            (data / "record").chmod(0o600)

            (root / "dev/urandom").write_bytes(os.urandom(8192))
            r3 = subprocess.run(
                [str(sess / "install"), str(sess)],
                capture_output=True,
                text=True,
                env=env,
                timeout=30,
            )
            self.assertEqual(r3.returncode, 0, r3.stdout + r3.stderr)
            pkg3 = (data / "record").read_text().strip().split("|")[3]
            self.assertEqual(
                (data / "composed" / pkg3 / "wl128x-fw-4-sr.bin").read_bytes(), wl_adr_exp
            )
            self.assertNotEqual(
                (data / "composed" / pkg3 / "wl128x-fw-4-sr.bin").stat().st_ino,
                old_wl_path.stat().st_ino,
            )

    def test_cross_region_production_digests_fail_closed(self):
        """Verify without pin overrides for region-varying files that mismatched hashes fail closed across NA/EU/ADR."""
        guard_c = (ASSETS / "core/oc-guard.c").read_text()
        rdig_body = re.search(r"oc_root_digests\[19\]=\{([^}]+)\}", guard_c, re.S)[1]
        mgr_dig = re.search(r'oc_manager_digest\[\]="([a-f0-9]{64})"', guard_c)[1]
        rdigs = [
            lit or mgr_dig
            for lit, _ in re.findall(r'"([a-f0-9]{64})"|\b(oc_manager_digest)\b', rdig_body)
        ]
        dm_na = rdigs[11]
        lvds_na_eu = rdigs[18]
        dm_eu = re.search(r'oc_device_master_eu_adr_digest\[\]="([a-f0-9]{64})"', guard_c)[1]
        lvds_adr = re.search(r'oc_lvds_adr_digest\[\]="([a-f0-9]{64})"', guard_c)[1]
        wl_adr = re.search(r'oc_wl128x_adr_digest\[\]="([a-f0-9]{64})"', guard_c)[1]
        wl_comp_na_eu = re.search(r'oc_wl128x_composed_na_eu_digest\[\]="([a-f0-9]{64})"', guard_c)[
            1
        ]
        wl_comp_adr = re.search(r'oc_wl128x_composed_adr_digest\[\]="([a-f0-9]{64})"', guard_c)[1]
        self.assertEqual(dm_eu, "54edd9874f89fd7fa497f9a07f1bdb4af4e0ce1f0805f030f827568ff10c99d2")
        self.assertEqual(
            lvds_adr, "61aad6495051c1d3ce4adc85d6e45fd524a9dfac21fd179357bcce6dcab8d646"
        )
        self.assertEqual(wl_adr, "585031331eb0873d3a325dc2e7556e05b7852598478256790a447811dbbad186")
        self.assertEqual(
            wl_comp_na_eu, "1cb87e0f8635c235f281569b8396569b57f7fc59f5f32cd6a0618a873862b5dc"
        )
        self.assertEqual(
            wl_comp_adr, "56830be3a72bcd018853076e32e1131e1478912b37951269d6d65488a3f46c6c"
        )

        # Verify each region enforces its exact production digest for device-master, lvds_service, wl128x, and composed wl128x
        region_expectations = [
            (REGIONS[0], dm_na, lvds_na_eu),
            (REGIONS[1], dm_eu, lvds_na_eu),
            (REGIONS[2], dm_eu, lvds_adr),
        ]
        for reg, expect_dm, expect_lvds in region_expectations:
            with self.subTest(prod_pins=reg["name"]), tempfile.TemporaryDirectory() as td_s:
                td = Path(td_s).resolve()
                root, sess, env, _ = _build_region_env(td, reg)
                pins_path = Path(env["OC_HOST_PINS"])
                orig_pins = pins_path.read_text()

                def drop_pin(key_prefix):
                    pins_path.write_text(
                        "".join(
                            ln
                            for ln in orig_pins.splitlines(keepends=True)
                            if not ln.startswith(key_prefix)
                        )
                    )

                # 1) Drop root/lvds-service override -> install fails with unsupported_original AND expected exact regional lvds SHA
                drop_pin("root/lvds-service=")
                r_lv = subprocess.run(
                    [str(sess / "install"), str(sess)],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=30,
                )
                self.assertNotEqual(r_lv.returncode, 0)
                self.assertIn("unsupported_original", r_lv.stdout)
                self.assertIn(f"/jci/lvds/lvds_service|sha256_mismatch|{expect_lvds}|", r_lv.stdout)

                # Also verify api --handle (oc_firmware_guard -> unsupported_display) and api --nvram (oc_nvram_change) refuse!
                r_api_lv = subprocess.run(
                    [str(sess / "api"), "--handle", str(sess), "-", "status", "-", "-", "-"],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=30,
                )
                self.assertNotEqual(r_api_lv.returncode, 0, r_api_lv.stdout + r_api_lv.stderr)
                self.assertEqual(json.loads(r_api_lv.stdout).get("error"), "unsupported_display")
                r_nv = subprocess.run(
                    [str(sess / "api"), "--nvram", "change", "enable", "disable"],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=30,
                )
                self.assertNotEqual(r_nv.returncode, 0)

                # 2) Drop root/device-master.xml override -> install fails with expected exact regional devmgr SHA
                drop_pin("root/device-master.xml=")
                r_dm = subprocess.run(
                    [str(sess / "install"), str(sess)],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=30,
                )
                self.assertNotEqual(r_dm.returncode, 0)
                self.assertIn("unsupported_original", r_dm.stdout)
                self.assertIn(
                    f"/etc/devmgr_config_master.xml|sha256_mismatch|{expect_dm}|", r_dm.stdout
                )

                # 3) Drop wireless/wl128x-fw-4-sr.bin override -> wl128x_inputs_changed
                drop_pin("wireless/wl128x-fw-4-sr.bin=")
                r_wl = subprocess.run(
                    [str(sess / "install"), str(sess)],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=30,
                )
                self.assertNotEqual(r_wl.returncode, 0)
                self.assertEqual(r_wl.stdout.splitlines()[0].strip(), "wl128x_inputs_changed")

                # 4) Drop composed/wl128x-fw-4-sr.bin override -> compose fails closed against exact regional composed SHA
                drop_pin("composed/wl128x-fw-4-sr.bin=")
                r_wlc = subprocess.run(
                    [str(sess / "install"), str(sess)],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=30,
                )
                self.assertNotEqual(r_wlc.returncode, 0)
                self.assertEqual(r_wlc.stdout.splitlines()[0].strip(), "compose_patch_failed")

                # 5) Mismatched version tuple fails with unsupported_firmware + oc_diag
                pins_path.write_text(orig_pins)
                bad_ver = (
                    "MAZ_CMU-150_74.00.324" if reg["name"] == "ADR" else "MAZ_CMU-150_74.00.333"
                )
                (root / "jci/version.ini").write_text(
                    _make_version_ini(bad_ver, "A", reg["flavor"])
                )
                r_ver = subprocess.run(
                    [str(sess / "install"), str(sess)],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=30,
                )
                self.assertNotEqual(r_ver.returncode, 0)
                self.assertEqual(r_ver.stdout.splitlines()[0].strip(), "unsupported_firmware")

    def test_sm_and_ui_awk_reject_invalid_region(self):
        with tempfile.TemporaryDirectory() as td_s:
            td = Path(td_s)
            cfg = td / "config"
            fields = {
                "aa-density": "0",
                "aa-touch": "1",
                "aa-wireless": "0",
                "base": "1",
                "carplay-autoshow": "0",
                "carplay-enhanced": "1",
                "carplay-hd": "0",
                "hold-scroll": "0",
                "menu-loop": "0",
                "metadata": "755:0:0",
                "nvram": "enable",
                "package": "a" * 64,
                "service-ids": "android-auto,pandora,siriusxm",
                "service.android-auto": "1",
                "service.pandora": "1",
                "service.siriusxm": "1",
                "source-order": "0",
                "touch": "0",
                "warning": "0",
                "wireless": "0",
            }
            cfg_txt = "OC2\n" + "".join(f"{k}={v}\n" for k, v in sorted(fields.items()))
            cfg.write_text(cfg_txt)
            cat_bytes = (ASSETS / "services.tsv").stat().st_size
            sm_in = td / "sm.conf"
            sm_in.write_bytes(_minimal_sm_conf(False))

            def run_sm(region):
                args = [
                    "awk",
                    "-v",
                    "operation=compose",
                    "-v",
                    f"catalog={ASSETS / 'services.tsv'}",
                    "-v",
                    f"catalog_bytes={cat_bytes}",
                    "-v",
                    f"input={cfg}",
                    "-v",
                    f"input_bytes={len(cfg_txt)}",
                ]
                if region is not None:
                    args += ["-v", f"region={region}"]
                args += [
                    "-f",
                    str(ASSETS / "preferences.awk"),
                    "-f",
                    str(ASSETS / "sm-profile.awk"),
                    str(sm_in),
                ]
                return subprocess.run(args, capture_output=True, text=True)

            def run_ui(region):
                args = [
                    "awk",
                    "-v",
                    "operation=compose",
                    "-v",
                    "ui_mode=plugins",
                    "-v",
                    f"modules={ASSETS / 'ui-modules.tsv'}",
                    "-v",
                    f"catalog={ASSETS / 'services.tsv'}",
                    "-v",
                    f"catalog_bytes={cat_bytes}",
                    "-v",
                    f"input={cfg}",
                    "-v",
                    f"input_bytes={len(cfg_txt)}",
                ]
                if region is not None:
                    args += ["-v", f"region={region}"]
                args += [
                    "-f",
                    str(ASSETS / "preferences.awk"),
                    "-f",
                    str(ASSETS / "ui-profile.awk"),
                    "/dev/null",
                ]
                return subprocess.run(args, capture_output=True, text=True)

            # Positive control: exact same OC2 config MUST succeed for NA, EU, ADR!
            for valid_reg in ("NA", "EU", "ADR"):
                r_sm_ok = run_sm(valid_reg)
                self.assertEqual(r_sm_ok.returncode, 0, r_sm_ok.stderr)
                r_ui_ok = run_ui(valid_reg)
                self.assertEqual(r_ui_ok.returncode, 0, r_ui_ok.stderr)

            # Negative: unknown, empty, and omitted region MUST all fail closed!
            for bad_reg in ("JP", "", None):
                self.assertNotEqual(run_sm(bad_reg).returncode, 0, bad_reg)
                self.assertNotEqual(run_ui(bad_reg).returncode, 0, bad_reg)


if __name__ == "__main__":
    unittest.main()

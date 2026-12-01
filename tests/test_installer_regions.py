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
        b"insmod /lib/modules/3.0.35/kernel/net/ipv4/netfilter/iptable_mangle.ko 2>/dev/null || :\n"
        b"insmod /lib/modules/3.0.35/kernel/net/netfilter/xt_DSCP.ko 2>/dev/null || :\n"
        b"/usr/sbin/iptables -t mangle -A POSTROUTING -o wlan0 -j DSCP --set-dscp-class EF 2>/dev/null || :\n"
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
                vui_sxm = (
                    (data / "snapshots" / snap_sxm / "vui-plugins.list").read_text().splitlines()
                )
                self.assertNotIn("vui_plugin_satradio.so", vui_sxm)
                if reg["keep_dab"]:
                    self.assertIn("vui_plugin_dab.so", vui_sxm)
                else:
                    self.assertNotIn("vui_plugin_dab.so", vui_sxm)

                # 4. Uninstall cleanly restores stock state and removes persistence dir
                res_un = api_handle(sess, snap_sxm, "uninstall")
                self.assertTrue(res_un["ok"], res_un)
                self.assertFalse(data.exists())
                self.assertFalse((root / "usr/bin/open-connect-boot-select").exists())

    def test_cross_region_production_digests_fail_closed(self):
        """Verify without pin overrides for region-varying files that mismatched hashes fail closed."""
        guard_c = (ASSETS / "core/oc-guard.c").read_text()
        dm_eu = re.search(r'oc_device_master_eu_adr_digest\[\]="([a-f0-9]{64})"', guard_c)[1]
        lvds_adr = re.search(r'oc_lvds_adr_digest\[\]="([a-f0-9]{64})"', guard_c)[1]
        wl_adr = re.search(r'oc_wl128x_adr_digest\[\]="([a-f0-9]{64})"', guard_c)[1]
        self.assertEqual(dm_eu, "54edd9874f89fd7fa497f9a07f1bdb4af4e0ce1f0805f030f827568ff10c99d2")
        self.assertEqual(
            lvds_adr, "61aad6495051c1d3ce4adc85d6e45fd524a9dfac21fd179357bcce6dcab8d646"
        )
        self.assertEqual(wl_adr, "585031331eb0873d3a325dc2e7556e05b7852598478256790a447811dbbad186")

        # Verify install rejects cross-region version tuples fail-closed
        with tempfile.TemporaryDirectory() as td_s:
            td = Path(td_s).resolve()
            root, sess, env, _ = _build_region_env(td, REGIONS[2])  # ADR 333A
            # Mismatch: ADR flavor with 74.00.324 must fail with unsupported_firmware
            (root / "jci/version.ini").write_text(
                _make_version_ini("MAZ_CMU-150_74.00.324", "A", "cmu150_ADR")
            )
            r = subprocess.run(
                [str(sess / "install"), str(sess)],
                capture_output=True,
                text=True,
                env=env,
                timeout=30,
            )
            self.assertNotEqual(r.returncode, 0)
            self.assertEqual(r.stdout.strip(), "unsupported_firmware")

            # Restore ADR 333A version.ini, then remove root/lvds-service override so prod pin applies:
            # our synthetic lvds_service bytes will NOT match ADR's real SHA-256 -> unsupported_display!
            (root / "jci/version.ini").write_text(
                _make_version_ini("MAZ_CMU-150_74.00.333", "A", "cmu150_ADR")
            )
            pins_path = Path(env["OC_HOST_PINS"])
            orig_pins = pins_path.read_text()
            pins_path.write_text(
                "".join(
                    ln
                    for ln in orig_pins.splitlines(keepends=True)
                    if not ln.startswith("root/lvds-service=")
                )
            )
            r2 = subprocess.run(
                [str(sess / "install"), str(sess)],
                capture_output=True,
                text=True,
                env=env,
                timeout=30,
            )
            self.assertNotEqual(r2.returncode, 0)
            self.assertIn("unsupported_original", r2.stdout)
            self.assertIn(f"/jci/lvds/lvds_service|sha256_mismatch|{lvds_adr}|", r2.stdout)

            # Restore lvds-service pin, drop root/device-master.xml pin -> verifies exact EU/ADR devmgr digest!
            pins_path.write_text(
                "".join(
                    ln
                    for ln in orig_pins.splitlines(keepends=True)
                    if not ln.startswith("root/device-master.xml=")
                )
            )
            r3 = subprocess.run(
                [str(sess / "install"), str(sess)],
                capture_output=True,
                text=True,
                env=env,
                timeout=30,
            )
            self.assertNotEqual(r3.returncode, 0)
            self.assertIn("unsupported_original", r3.stdout)
            self.assertIn(f"/etc/devmgr_config_master.xml|sha256_mismatch|{dm_eu}|", r3.stdout)

            # Restore device-master.xml pin, drop wireless/wl128x-fw-4-sr.bin pin -> wl128x_inputs_changed!
            pins_path.write_text(
                "".join(
                    ln
                    for ln in orig_pins.splitlines(keepends=True)
                    if not ln.startswith("wireless/wl128x-fw-4-sr.bin=")
                )
            )
            r4 = subprocess.run(
                [str(sess / "install"), str(sess)],
                capture_output=True,
                text=True,
                env=env,
                timeout=30,
            )
            self.assertNotEqual(r4.returncode, 0)
            self.assertEqual(r4.stdout.splitlines()[0].strip(), "wl128x_inputs_changed")

    def test_sm_and_ui_awk_reject_invalid_region(self):
        with tempfile.TemporaryDirectory() as td_s:
            td = Path(td_s)
            cfg = td / "config"
            cfg_txt = (
                "OC2\npackage=" + "a" * 64 + "\ntouch=0\nwarning=0\n"
                "nvram=enable\nmetadata=755:0:0\nbase=1\nwireless=0\n"
                "aa-touch=1\naa-wireless=0\nautoshow=0\ncarplay-enhanced=1\n"
                "carplay-hd=0\nsource-order=0\nmenu-loop=0\nhold-scroll=0\n"
                "service.android-auto=1\nservice.pandora=1\nservice.siriusxm=1\n"
            )
            cfg.write_text(cfg_txt)
            cat_bytes = (ASSETS / "services.tsv").stat().st_size
            sm_in = td / "sm.conf"
            sm_in.write_bytes(_minimal_sm_conf(False))
            r_sm = subprocess.run(
                [
                    "awk",
                    "-v",
                    "operation=compose",
                    "-v",
                    "region=JP",
                    "-v",
                    f"catalog={ASSETS / 'services.tsv'}",
                    "-v",
                    f"catalog_bytes={cat_bytes}",
                    "-v",
                    f"input={cfg}",
                    "-v",
                    f"input_bytes={len(cfg_txt)}",
                    "-f",
                    str(ASSETS / "preferences.awk"),
                    "-f",
                    str(ASSETS / "sm-profile.awk"),
                    str(sm_in),
                ],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(r_sm.returncode, 0)

            r_ui = subprocess.run(
                [
                    "awk",
                    "-v",
                    "operation=compose",
                    "-v",
                    "region=JP",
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
                    "-f",
                    str(ASSETS / "preferences.awk"),
                    "-f",
                    str(ASSETS / "ui-profile.awk"),
                    "/dev/null",
                ],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(r_ui.returncode, 0)


if __name__ == "__main__":
    unittest.main()

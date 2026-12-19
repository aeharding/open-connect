"""Canonical preferences and the shared catalog admit only bounded data."""

import copy
import itertools
import os
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

BUSYBOX = os.environ.get("OC_TEST_BUSYBOX") or shutil.which("busybox")

ASSETS = Path(__file__).resolve().parents[1] / "cmu/installer"


@unittest.skipUnless(shutil.which("awk"), "POSIX awk required")
class InstallerPreferences(unittest.TestCase):
    awk = ("awk",)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.catalog = self.root / "services.tsv"
        self.catalog.write_bytes((ASSETS / "services.tsv").read_bytes())
        self.config = self.root / "config"

    def run_preferences(self, operation, data=None, **values):
        arguments = {
            "operation": operation,
            "catalog": str(self.catalog),
            "catalog_bytes": str(self.catalog.stat().st_size),
            **values,
        }
        if data is not None:
            data = data.encode() if isinstance(data, str) else data
            self.config.write_bytes(data)
            arguments.update(input=str(self.config), input_bytes=str(len(data)))
        command = list(self.awk)
        for key, value in arguments.items():
            command += ["-v", f"{key}={value}"]
        command += ["-f", str(ASSETS / "preferences.awk")]
        return subprocess.run(
            command, capture_output=True, env={**os.environ, "LC_ALL": "C"}, timeout=5
        )

    def fresh(self, **overrides):
        rows = [
            line.split("|")
            for line in self.catalog.read_text().splitlines()
            if line and not line.startswith("#")
        ]
        entries = {
            "aa-density": "0",
            "aa-touch": "0",
            "aa-wireless": "0",
            "base": "0",
            "carplay-autoshow": "0",
            "carplay-enhanced": "0",
            "carplay-hd": "0",
            "hold-scroll": "0",
            "hud-nav": "0",
            "menu-loop": "0",
            "metadata": "775:1000:1000",
            "nvram": "disable",
            "package": "a" * 64,
            "prefer-wireless": "0",
            "service-ids": ",".join(r[0] for r in rows),
            "source-order": "0",
            "touch": "1",
            "warning": "1",
            "wireless": "0",
        }
        for row in rows:
            entries[f"service.{row[0]}"] = row[2]
        entries.update(overrides)
        return ("OC2\n" + "".join(f"{k}={entries[k]}\n" for k in sorted(entries))).encode()

    def test_touch_modes_are_oc2_only_and_devices_rewrite_is_exact(self):
        original = self.fresh()
        for mode in ("0", "1", "2", "3"):
            changed = self.fresh(touch=mode)
            self.assertEqual(self.run_preferences("compose", changed).returncode, 0)
            for wcp in (False, True):
                source = self.profile(wcp)
                result = self.compose(source, changed)
                self.assertEqual(result.returncode, 0, result.stderr)
                parsed = ET.fromstring(result.stdout)
                jobs = {n.get("name"): n for n in parsed}
                node = jobs["devices"]
                self.assertEqual(
                    node.attrib["path"],
                    "/tmp/open-connect/feature/touch-disable.so"
                    if mode == "2"
                    else "/jci/devices/svc-com-jci-cpp-devices.so",
                )
                self.assertEqual(node.attrib["reset_board"], "yes")
                jcinavi_deps = [d.get("value") for d in jobs["jcinavi"]]
                if mode == "3":
                    self.assertIn("open_connect_nng", jobs)
                    nng = jobs["open_connect_nng"]
                    self.assertEqual(
                        nng.get("args"),
                        "timeout -t 5 /bin/busybox sh /tmp/open-connect/feature/nng-speed.sh",
                    )
                    self.assertEqual(nng.get("ready_flag"), "/tmp/open-connect/feature/nng-ready")
                    self.assertEqual([d.get("value") for d in nng], ["stage_navi"])
                    self.assertIn("open_connect_nng", jcinavi_deps)
                    for bad in (
                        source.replace('name="stage_navi"', 'name="stage_other"'),
                        source.replace('name="peer"', 'name="open_connect_nng"'),
                    ):
                        self.assertNotEqual(self.compose(bad, changed).returncode, 0)
                else:
                    self.assertNotIn("open_connect_nng", jobs)
                    self.assertNotIn("open_connect_nng", jcinavi_deps)
                if mode == "2":
                    for bad in (
                        source.replace('name="devices"', 'name="foreign"'),
                        source.replace('name="peer"', 'name="devices"'),
                        source.replace("/jci/devices/svc-com-jci-cpp-devices.so", "/wrong.so"),
                    ):
                        self.assertNotEqual(self.compose(bad, changed).returncode, 0)
        # touch=3 combined with early_wireless (base=1, wireless=1) attaches both open_connect_nav and open_connect_nng to jcinavi.
        both = self.fresh(touch="3", base="1", wireless="1")
        both_res = self.compose(self.profile(), both)
        self.assertEqual(both_res.returncode, 0, both_res.stderr)
        both_jobs = {n.get("name"): n for n in ET.fromstring(both_res.stdout)}
        self.assertIn("open_connect_nav", both_jobs)
        self.assertIn("open_connect_nng", both_jobs)
        self.assertIn("open_connect_nav", [d.get("value") for d in both_jobs["jcinavi"]])
        self.assertIn("open_connect_nng", [d.get("value") for d in both_jobs["jcinavi"]])
        self.assertNotEqual(self.run_preferences("compose", self.fresh(touch="4")).returncode, 0)
        for key in ("warning", "base", "wireless", "service.pandora", "carplay-autoshow"):
            self.assertNotEqual(
                self.run_preferences("compose", self.fresh(**{key: "2"})).returncode, 0
            )
        # Non-compose legacy operations (write/set/decode/rows/legacy) are refused.
        for op in ("decode", "write", "set", "rows", "legacy"):
            self.assertNotEqual(self.run_preferences(op, original).returncode, 0)
        self.assertNotEqual(self.run_preferences("compose", original, legacy="1").returncode, 0)

    def test_optional_keys_and_malformed_values_validated_in_compose(self):
        current = self.fresh()
        for key in (
            "aa-density",
            "aa-touch",
            "aa-wireless",
            "carplay-autoshow",
            "carplay-enhanced",
            "carplay-hd",
            "source-order",
            "menu-loop",
            "hold-scroll",
            "hud-nav",
            "prefer-wireless",
        ):
            old = current.replace(f"{key}=0\n".encode(), b"")
            self.assertEqual(self.run_preferences("compose", old).returncode, 0)
            self.assertEqual(
                self.run_preferences("compose", self.fresh(**{key: "1"})).returncode, 0
            )
            if key in ("prefer-wireless", "aa-density"):
                self.assertEqual(
                    self.run_preferences("compose", self.fresh(**{key: "2"})).returncode, 0
                )
            bad_vals = (
                (b"3", b"120", b"01", b"1\0", f"1\n{key}=1".encode())
                if key in ("prefer-wireless", "aa-density")
                else (b"2", b"01", b"1\0", f"1\n{key}=1".encode())
            )
            for bad in bad_vals:
                self.assertNotEqual(
                    self.run_preferences(
                        "compose", current.replace(f"{key}=0".encode(), f"{key}=".encode() + bad)
                    ).returncode,
                    0,
                )

    def test_malformed_noncanonical_and_oversized_records_refuse(self):
        original = self.fresh()
        malformed = (
            original[:-1],
            original + b"\n",
            original.replace(b"OC2\n", b"OC3\n"),
            original.replace(b"base=0\n", b"base=0\nbase=0\n"),
            original.replace(b"base=0\n", b"unknown=0\n"),
            original.replace(b"wireless=0", b"wireless=01"),
            original.replace(b"wireless=0", b"wireless=0\x00"),
            original.replace(b"metadata=775:1000:1000", b"metadata=775:4294967296:0"),
            original.replace(b"service.pandora=1", b"service.pandora=2"),
            original.replace(b"service.pandora=1", b"service.unknown=1"),
            original.replace(b"service.pandora=1", b"service.dvd=0\nservice.pandora=1"),
            original.replace(b"base=0\n", b"base=" + b"0" * 1024 + b"\n"),
        )
        for data in malformed:
            with self.subTest(data=data[:80]):
                result = self.run_preferences("compose", data)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, b"")
                self.assertEqual(self.config.read_bytes(), data)

    def test_catalog_rejects_overlapping_resource_claims(self):
        original = self.fresh()
        catalog = self.catalog.read_text()
        malformed = (
            catalog.replace("blm_ira_pandora", "aap_service"),
            catalog.replace("pandora|Pandora", "android-auto|Pandora"),
            catalog.replace("|1|blm_ira_pandora", "|2|blm_ira_pandora"),
            catalog.replace("aap_service jciAAPA", "aap_service aap_service"),
            catalog.replace("android-auto|", "touch|"),
            catalog.replace("android-auto|", "aa-density|"),
        )
        for data in malformed:
            with self.subTest(catalog=data):
                self.catalog.write_text(data)
                result = self.run_preferences("compose", original)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, b"")

    def test_catalog_requires_final_lf_and_config_binds_its_exact_key_set(self):
        config = self.fresh()
        for changed in (
            config.replace(b"service-ids=android-auto,pandora,siriusxm", b"service-ids=pandora"),
            config.replace(
                b"service-ids=android-auto,pandora,siriusxm",
                b"service-ids=android-auto,android-auto,pandora",
            ),
            config.replace(
                b"service-ids=android-auto,pandora,siriusxm",
                b"service-ids=pandora,android-auto",
            ),
            config.replace(b"service-ids=android-auto,pandora,siriusxm\n", b""),
        ):
            self.assertNotEqual(self.run_preferences("compose", changed).returncode, 0)
        self.catalog.write_bytes(self.catalog.read_bytes()[:-1])
        self.assertNotEqual(self.run_preferences("compose", config).returncode, 0)

    def test_attributes_are_named_once_and_tabbed_wcp_args_do_not_duplicate(self):
        config = self.fresh().replace(b"base=0", b"base=1").replace(b"wireless=0", b"wireless=1")
        for board in (False, True):
            source = self.profile(board)
            for name in ("jciAAPA", "jciDAB"):
                needle = 'name="' + name + '" autorun="yes"'
                for changed in (
                    source.replace(needle, 'name="' + name + '" autorun="no" autorun="yes"'),
                    source.replace(needle, 'name="' + name + '" old_autorun="yes"'),
                    source.replace(needle, 'name="' + name + '" autorun=\'no\' autorun="yes"'),
                ):
                    self.assertNotEqual(self.compose(changed, config).returncode, 0)
            tabbed = self.profile(True).replace(' args="wcp"', '\targs="wcp"')
            result = self.compose(tabbed, config)
            self.assertEqual(result.returncode, 0, result.stderr)
            ET.fromstring(result.stdout)
            self.assertEqual(result.stdout.count(b'\targs="wcp"'), tabbed.count('\targs="wcp"'))

    def profile(self, wcp=False):
        root = ET.Element("services")
        names = (
            "devices",
            "stage_1",
            "stage_3",
            "stage_navi",
            "stage_wifi",
            "stage_gap2",
            "jciVBS",
            "system_mazda_my14",
            "jciUpdateS",
            "jciUpdatea",
            "jciTestDiag",
            "jciusbdtc",
            "jcinavi",
            "jcifav",
            "JVMM",
            "jciUSBM",
            "Opera",
            "jciMMUI",
            "jciVUI",
            "jciBLMSettings",
            "jciUSBMGR",
            "carplayd",
            "jciCARPLAY",
            "jciBCA",
            "blm_nms_svc",
            "bds",
            "start_network",
            "start_wifi",
            "devicemanager",
            "aap_service",
            "jciAAPA",
            "blm_ira_pandora",
            "jciDAB",
            "jcitv",
            "blm_ira_stitcher",
            "irsstitcher_server",
            "stage_vr",
            "jciLDS",
            "peer",
            "stage_ir",
            "jcidvd",
            "jciSXMS",
            "jciXMMGR",
            "jcixm",
            "jcixmad",
            "jciXMDATA",
            "blm_ira_aha",
            "offboard_service",
            "irs_server",
        )
        for name in names:
            attributes = {"type": "process", "name": name, "autorun": "yes", "reset_board": "yes"}
            if name in ("jcixm", "jcixmad", "jciXMDATA"):
                attributes["autorun"] = "no"
            if name == "devices":
                attributes["path"] = "/jci/devices/svc-com-jci-cpp-devices.so"
            elif name == "jciMMUI":
                attributes["path"] = "/tmp/open-connect/feature/mmui.so"
                attributes["args"] = "mouse=filtered-mouse0, display=filtered-touchscreen0" + (
                    ", wcp" if wcp else ""
                )
            elif name == "jciVUI":
                attributes["path"] = "/jci/vui/svcjcivui.so"
            elif name == "jciCARPLAY":
                attributes["path"] = "/jci/carplay/blmjcicarplay.so"
                if wcp:
                    attributes["args"] = "wcp"
            elif name == "carplayd":
                attributes["path"] = "/usr/bin/carplayd"
            elif name == "aap_service":
                attributes["path"] = "/usr/bin/aap_service"
            elif name == "Opera":
                attributes["path"] = "/jci/opera/opera"
                attributes["affinity_mask"] = "0x02"
            elif name == "jciAAPA":
                attributes["path"] = "/jci/aapa/blmjciaapa.so"
            elif name == "blm_nms_svc":
                attributes["path"] = "/jci/nms/blm_nms.so"
                if wcp:
                    attributes["args"] = "wcp"
            elif name == "jciUSBMGR":
                attributes["path"] = "/jci/usbmgr/svcjciusbmgr.so"
                if wcp:
                    attributes["args"] = "wcp"
            elif name == "jciBCA" and wcp:
                attributes["args"] = "wcp"
            elif name == "bds":
                attributes["args"] = "-interface dbus" + (" -wcp" if wcp else "")
            elif name == "start_network":
                attributes["args"] = "" if wcp else "UCP"
            elif name == "stage_vr":
                attributes["args"] = "5s"
            elif name == "jciLDS":
                attributes["args"] = "actual-gps-provider"
            node = ET.SubElement(root, "service", attributes)
            parents = {
                "bds": ("stage_3", "settings", "dmserver"),
                "stage_wifi": ("stage_3", "blm_ira_aha"),
                "stage_gap2": ("stage_3", "blm_ira_aha"),
                "stage_vr": ("keep", "blm_ira_aha"),
                "peer": ("stage_3", "blm_ira_aha"),
            }.get(name, ("keep",))
            for parent in parents:
                ET.SubElement(node, "dependency", {"type": "service", "value": parent})
        ET.indent(root)
        return ET.tostring(root, encoding="unicode") + "\n"

    def compose(self, source, config):
        path = self.root / "profile.xml"
        path.write_text(source)
        self.config.write_bytes(config)
        return subprocess.run(
            [
                *self.awk,
                "-v",
                "operation=compose",
                "-v",
                "region=NA",
                "-v",
                f"catalog={self.catalog}",
                "-v",
                f"catalog_bytes={self.catalog.stat().st_size}",
                "-v",
                f"input={self.config}",
                "-v",
                f"input_bytes={len(config)}",
                "-f",
                str(ASSETS / "preferences.awk"),
                "-f",
                str(ASSETS / "sm-profile.awk"),
                str(path),
            ],
            capture_output=True,
            env={**os.environ, "LC_ALL": "C"},
            timeout=5,
        )

    def test_board_and_choice_matrix_changes_only_claimed_attributes(self):
        original = self.fresh()
        for wcp, wireless, base, android, pandora, satellite in itertools.product((0, 1), repeat=6):
            with self.subTest(
                wcp=wcp, wireless=wireless, base=base, android=android, pandora=pandora
            ):
                source = self.profile(bool(wcp))
                config = (
                    original.replace(b"\nbase=0\n", f"\nbase={base}\n".encode())
                    .replace(b"\nwireless=0\n", f"\nwireless={wireless}\n".encode())
                    .replace(b"service.android-auto=1", f"service.android-auto={android}".encode())
                    .replace(b"service.pandora=1", f"service.pandora={pandora}".encode())
                    .replace(b"service.siriusxm=1", f"service.siriusxm={satellite}".encode())
                )
                result = self.compose(source, config)
                self.assertEqual(result.returncode, 0, result.stderr)
                before = ET.fromstring(source)
                after = ET.fromstring(result.stdout)
                jobs = {node.get("name"): node for node in after}
                self.assertEqual(
                    len(after),
                    len(before) + 2 + 2 * bool(wireless and base) - (0 if satellite else 5),
                )
                for node in before:
                    expected = copy.deepcopy(node)
                    name = expected.get("name")
                    if not satellite and name in (
                        "jciSXMS",
                        "jciXMMGR",
                        "jcixm",
                        "jcixmad",
                        "jciXMDATA",
                    ):
                        self.assertNotIn(name, jobs)
                        continue
                    if (name in ("aap_service", "jciAAPA") and not android) or (
                        name == "blm_ira_pandora" and not pandora
                    ):
                        expected.set("autorun", "no")
                    if name == "jciUSBMGR":
                        expected.insert(
                            0,
                            ET.Element(
                                "dependency",
                                {"type": "service", "value": "jciBLMSettings"},
                            ),
                        )
                    if name == "devicemanager":
                        expected.insert(
                            0,
                            ET.Element(
                                "dependency",
                                {"type": "service", "value": "open_connect_wireless"},
                            ),
                        )
                    if name == "jciCARPLAY":
                        expected.set("path", "/tmp/open-connect/feature/carplay-dialog.so")
                    if name == "jciAAPA" and android:
                        expected.set("path", "/tmp/open-connect/feature/aa.so")
                    if base and name in (
                        "jcidvd",
                        "jciDAB",
                        "jcitv",
                        "blm_ira_stitcher",
                        "irsstitcher_server",
                        "blm_ira_aha",
                        "offboard_service",
                    ):
                        expected.set("autorun", "no")
                    if base and not pandora and name == "irs_server":
                        expected.set("autorun", "no")
                    if (
                        base
                        and name in ("stage_vr", "stage_gap2", "stage_wifi")
                        and not (name == "stage_wifi" and wireless)
                    ):
                        next(
                            child for child in expected if child.get("value") == "blm_ira_aha"
                        ).set("value", "stage_ir")
                    if base and name in ("jciVBS", "system_mazda_my14"):
                        expected.set("affinity_mask", "0x03")
                    if base and name == "jciVUI":
                        expected.set("path", "/tmp/open-connect/feature/vui.so")
                    if wireless:
                        if name == "jciMMUI" and not wcp:
                            expected.set("args", expected.get("args") + ", wcp")
                        if name in ("jciUSBMGR", "jciCARPLAY", "jciBCA", "blm_nms_svc"):
                            expected.set("args", "wcp")
                        if name in ("jciCARPLAY", "carplayd"):
                            expected.set("sched_priority", "-15")
                        if name == "carplayd":
                            expected.set("path", "/tmp/open-connect/feature/carplayd")
                        if name == "Opera":
                            expected.set("affinity_mask", "0x01")
                        if name == "bds":
                            expected.set("args", "-interface dbus -wcp")
                        if name == "start_network":
                            expected.set("args", "")
                        if name == "start_wifi":
                            expected.insert(
                                0,
                                ET.Element(
                                    "dependency",
                                    {"type": "service", "value": "open_connect_wireless"},
                                ),
                            )
                    if wireless and base:
                        if name in ("jciCARPLAY", "jciMMUI"):
                            expected.set("affinity_mask", "0x03")
                        elif name == "bds":
                            next(
                                child for child in expected if child.get("value") == "stage_3"
                            ).set("value", "jciUSBMGR")
                        elif name == "stage_wifi":
                            expected.remove(
                                next(
                                    child
                                    for child in expected
                                    if child.get("value") == "blm_ira_aha"
                                )
                            )
                        elif name == "stage_gap2":
                            expected.insert(
                                0,
                                ET.Element(
                                    "dependency", {"type": "service", "value": "open_connect_gap2"}
                                ),
                            )
                        elif name == "jcinavi":
                            expected.insert(
                                0,
                                ET.Element(
                                    "dependency", {"type": "service", "value": "open_connect_nav"}
                                ),
                            )
                    self.assertEqual(jobs[name].attrib, expected.attrib)
                    self.assertEqual(
                        [child.attrib for child in jobs[name]], [child.attrib for child in expected]
                    )
                worker = jobs["open_connect_settings"]
                self.assertEqual(worker.get("reset_board"), "no")
                self.assertEqual(worker.get("affinity_mask"), "0x02")
                self.assertEqual(worker.find("dependency").get("value"), "stage_3")
                if wireless and base:
                    stage = jobs["open_connect_gap2"]
                    self.assertEqual(
                        stage.get("ready_flag"), "/tmp/open-connect/feature/gap2-ready"
                    )
                    self.assertEqual(stage.get("exit_allowed"), "yes")
                    self.assertEqual(stage.get("started_after_exit_allowed"), "yes")
                    self.assertEqual(
                        stage.get("args"),
                        "timeout -t 15 /bin/busybox sh /tmp/open-connect/feature/defer-gap2.sh",
                    )
                    self.assertEqual([d.get("value") for d in stage], ["jciCARPLAY", "blm_nms_svc"])
                    nav = jobs["open_connect_nav"]
                    self.assertEqual([d.get("value") for d in nav], ["stage_3"])
                    self.assertEqual(nav.get("ready_flag"), "/tmp/open-connect/feature/nav-ready")
                    self.assertEqual(nav.get("started_after_exit_allowed"), "yes")
                    self.assertEqual(
                        nav.get("args"),
                        "timeout -t 22 /bin/busybox sh /tmp/open-connect/feature/defer-nav.sh",
                    )
                else:
                    self.assertNotIn("open_connect_gap2", jobs)
                    self.assertNotIn("open_connect_nav", jobs)

    def test_settings_gate_requires_one_stage3_on_each_board(self):
        for wcp, duplicate in itertools.product((False, True), repeat=2):
            with self.subTest(wcp=wcp, duplicate=duplicate):
                root = ET.fromstring(self.profile(wcp))
                gate = next(node for node in root if node.get("name") == "stage_3")
                if duplicate:
                    root.append(copy.deepcopy(gate))
                else:
                    root.remove(gate)
                ET.indent(root)
                self.assertNotEqual(
                    self.compose(ET.tostring(root, encoding="unicode"), self.fresh()).returncode,
                    0,
                )

    def test_missing_duplicate_and_preexisting_claims_refuse(self):
        config = self.fresh().replace(b"base=0", b"base=1").replace(b"wireless=0", b"wireless=1")
        for name in (
            "stage_1",
            "stage_3",
            "stage_wifi",
            "jciVBS",
            "aap_service",
            "jciAAPA",
            "blm_ira_pandora",
            "jciDAB",
            "jcitv",
            "blm_ira_stitcher",
            "irsstitcher_server",
            "jciBLMSettings",
            "jciUSBMGR",
            "carplayd",
            "jciCARPLAY",
            "jciBCA",
            "blm_nms_svc",
            "jciMMUI",
            "Opera",
            "bds",
            "start_network",
            "start_wifi",
            "devicemanager",
            "jcidvd",
            "jciSXMS",
            "jciXMMGR",
            "jcixm",
            "jcixmad",
            "jciXMDATA",
            "blm_ira_aha",
            "offboard_service",
        ):
            for duplicate in (False, True):
                with self.subTest(name=name, duplicate=duplicate):
                    root = ET.fromstring(self.profile())
                    node = next(node for node in root if node.get("name") == name)
                    if duplicate:
                        root.append(copy.deepcopy(node))
                    else:
                        root.remove(node)
                    ET.indent(root)
                    self.assertNotEqual(
                        self.compose(ET.tostring(root, encoding="unicode"), config).returncode, 0
                    )
        for worker in ("open_connect_settings", "open_connect_wireless"):
            source = self.profile().replace('name="peer"', f'name="{worker}"')
            self.assertNotEqual(self.compose(source, config).returncode, 0)
        # Four aggregate matches must not let duplicate BCA hide missing USBMGR.
        source = self.profile().replace('name="jciUSBMGR"', 'name="jciBCA"')
        self.assertNotEqual(self.compose(source, config).returncode, 0)
        source = self.profile().replace('name="jciUSBMGR"', 'name="jciUSBMGR" name="jciBCA"')
        self.assertNotEqual(self.compose(source, config).returncode, 0)

    def test_early_wireless_requires_each_original_dependency_once(self):
        config = self.fresh().replace(b"base=0", b"base=1").replace(b"wireless=0", b"wireless=1")
        for service, parent in (
            ("bds", "stage_3"),
            ("bds", "settings"),
            ("bds", "dmserver"),
            ("stage_wifi", "stage_3"),
            ("stage_wifi", "blm_ira_aha"),
        ):
            for duplicate in (False, True):
                with self.subTest(service=service, parent=parent, duplicate=duplicate):
                    root = ET.fromstring(self.profile())
                    node = next(node for node in root if node.get("name") == service)
                    dependency = next(child for child in node if child.get("value") == parent)
                    if duplicate:
                        node.append(copy.deepcopy(dependency))
                    else:
                        node.remove(dependency)
                    ET.indent(root)
                    self.assertNotEqual(
                        self.compose(ET.tostring(root, encoding="unicode"), config).returncode, 0
                    )
        source = self.profile().replace('value="dmserver"', 'value="jciUSBMGR"')
        self.assertNotEqual(self.compose(source, config).returncode, 0)

    def test_wireless_leaf_affinity_preserves_foreign_claim(self):
        config = self.fresh().replace(b"base=0", b"base=1").replace(b"wireless=0", b"wireless=1")
        for name in ("jciCARPLAY", "jciMMUI"):
            with self.subTest(name=name):
                source = self.profile().replace(
                    f'name="{name}"', f'name="{name}" affinity_mask="0x02"'
                )
                self.assertNotEqual(self.compose(source, config).returncode, 0)
        for name in ("jciCARPLAY", "carplayd"):
            for wcp, base in itertools.product((False, True), (0, 1)):
                with self.subTest(sched_priority=name, wcp=wcp, base=base):
                    cfg = (
                        self.fresh()
                        .replace(b"base=0", f"base={base}".encode())
                        .replace(b"wireless=0", b"wireless=1")
                    )
                    source = self.profile(wcp).replace(
                        f'name="{name}"', f'name="{name}" sched_priority="-5"'
                    )
                    self.assertNotEqual(self.compose(source, cfg).returncode, 0)

    def test_base_affinity_and_gap2_refuse_missing_duplicate_or_foreign_targets(self):
        config = self.fresh().replace(b"base=0", b"base=1").replace(b"wireless=0", b"wireless=1")
        for name in ("jciVBS", "system_mazda_my14", "stage_gap2"):
            for duplicate in (False, True):
                root = ET.fromstring(self.profile())
                node = next(node for node in root if node.get("name") == name)
                if duplicate:
                    root.append(copy.deepcopy(node))
                else:
                    root.remove(node)
                ET.indent(root)
                self.assertNotEqual(
                    self.compose(ET.tostring(root, encoding="unicode"), config).returncode, 0
                )
        for name in ("jciVBS", "system_mazda_my14"):
            source = self.profile().replace(f'name="{name}"', f'name="{name}" affinity_mask="0x01"')
            self.assertNotEqual(self.compose(source, config).returncode, 0)
        for parent in ("stage_3", "blm_ira_aha"):
            for duplicate in (False, True):
                root = ET.fromstring(self.profile())
                node = next(node for node in root if node.get("name") == "stage_gap2")
                dependency = next(child for child in node if child.get("value") == parent)
                if duplicate:
                    node.append(copy.deepcopy(dependency))
                else:
                    node.remove(dependency)
                ET.indent(root)
                self.assertNotEqual(
                    self.compose(ET.tostring(root, encoding="unicode"), config).returncode, 0
                )

    def test_restoring_android_auto_leaves_clean_pandora_only_profile(self):
        pandora_off = self.fresh(**{"base": "1", "wireless": "1", "service.pandora": "0"})
        restored = self.fresh(
            **{"base": "1", "wireless": "1", "service.pandora": "0", "service.android-auto": "1"}
        )
        for wcp in (False, True):
            expected = self.compose(self.profile(wcp), pandora_off)
            actual = self.compose(self.profile(wcp), restored)
            self.assertEqual(expected.returncode, 0, expected.stderr)
            self.assertEqual(actual.returncode, 0, actual.stderr)
            self.assertEqual(actual.stdout, expected.stdout)

    def test_base_warning_off_without_wireless_requires_one_mmui(self):
        config = self.fresh().replace(b"base=0", b"base=1").replace(b"warning=1", b"warning=0")
        for wcp, duplicate in itertools.product((False, True), repeat=2):
            with self.subTest(wcp=wcp, duplicate=duplicate):
                root = ET.fromstring(self.profile(wcp))
                node = next(n for n in root if n.get("name") == "jciMMUI")
                if duplicate:
                    root.append(copy.deepcopy(node))
                else:
                    root.remove(node)
                ET.indent(root)
                self.assertNotEqual(
                    self.compose(ET.tostring(root, encoding="unicode"), config).returncode,
                    0,
                )

    def test_self_closing_affinity_service_and_stray_dependency_refused(self):
        config = self.fresh().replace(b"base=0", b"base=1")
        # Self-closing jciVBS must not emit malformed XML (`.../ affinity_mask="0x03">`).
        self_closing = self.profile().replace(
            '<service type="process" name="jciVBS" autorun="yes" reset_board="yes">',
            '<service type="process" name="jciVBS" autorun="yes" reset_board="yes"/>',
            1,
        )
        self.assertNotEqual(self.compose(self_closing, config).returncode, 0)
        # Stray dependency after </service> of stage_vr must not inherit sm_name="stage_vr".
        stray = self.profile().replace(
            '  <service type="process" name="stage_vr" autorun="yes" reset_board="yes" args="5s">\n'
            '    <dependency type="service" value="keep" />\n'
            '    <dependency type="service" value="blm_ira_aha" />\n'
            "  </service>",
            '  <service type="process" name="stage_vr" autorun="yes" reset_board="yes" args="5s">\n'
            '    <dependency type="service" value="keep" />\n'
            "  </service>\n"
            '    <dependency type="service" value="blm_ira_aha" />',
            1,
        )
        self.assertNotEqual(self.compose(stray, config).returncode, 0)

    def test_usbmgr_blmsettings_dependency_fail_closed(self):
        default = self.fresh()
        wireless = self.fresh(wireless="1")
        for wcp in (False, True):
            with self.subTest(wcp=wcp):
                # Default config injects jciBLMSettings dependency into jciUSBMGR on both boards.
                res = self.compose(self.profile(wcp), default)
                self.assertEqual(res.returncode, 0, res.stderr)
                jobs = {n.get("name"): n for n in ET.fromstring(res.stdout)}
                self.assertEqual(
                    [d.get("value") for d in jobs["jciUSBMGR"]], ["jciBLMSettings", "keep"]
                )
                # Missing/duplicate jciBLMSettings, jciUSBMGR, jciVBS, or devicemanager refused even with defaults.
                for name in ("jciBLMSettings", "jciUSBMGR", "jciVBS", "devicemanager"):
                    for duplicate in (False, True):
                        root = ET.fromstring(self.profile(wcp))
                        node = next(n for n in root if n.get("name") == name)
                        if duplicate:
                            root.append(copy.deepcopy(node))
                        else:
                            root.remove(node)
                        ET.indent(root)
                        self.assertNotEqual(
                            self.compose(ET.tostring(root, encoding="unicode"), default).returncode,
                            0,
                        )
                # jciBLMSettings or jciVBS with autorun="no" must refuse.
                for dep_svc in ("jciBLMSettings", "jciVBS"):
                    disabled_dep = self.profile(wcp).replace(
                        f'name="{dep_svc}" autorun="yes"',
                        f'name="{dep_svc}" autorun="no"',
                        1,
                    )
                    self.assertNotEqual(self.compose(disabled_dep, default).returncode, 0)
                # Self-closing or single-line devicemanager must refuse.
                for bad_dm in (
                    '<service type="process" name="devicemanager" autorun="yes" reset_board="yes"/>',
                    '<service type="process" name="devicemanager" autorun="yes" reset_board="yes"></service>',
                ):
                    dm_src = self.profile(wcp).replace(
                        '<service type="process" name="devicemanager" autorun="yes" reset_board="yes">',
                        bad_dm,
                        1,
                    )
                    for cfg in (default, wireless):
                        self.assertNotEqual(self.compose(dm_src, cfg).returncode, 0)
                # Self-closing or single-line jciUSBMGR must refuse under wireless=0 and wireless=1.
                suffix = ' args="wcp"' if wcp else ""
                open_tag = f'<service type="process" name="jciUSBMGR" autorun="yes" reset_board="yes" path="/jci/usbmgr/svcjciusbmgr.so"{suffix}'
                for bad_open in (open_tag + "/>", open_tag + "></service>"):
                    bad_src = self.profile(wcp).replace(open_tag + ">", bad_open, 1)
                    for cfg in (default, wireless):
                        self.assertNotEqual(self.compose(bad_src, cfg).returncode, 0)
                # Pre-existing jciBLMSettings or non-service dependency on jciUSBMGR must refuse.
                for dep_attrs in (
                    {"type": "service", "value": "jciBLMSettings"},
                    {"type": "process", "value": "usb_drivers"},
                ):
                    root = ET.fromstring(self.profile(wcp))
                    usbmgr = next(n for n in root if n.get("name") == "jciUSBMGR")
                    ET.SubElement(usbmgr, "dependency", dep_attrs)
                    ET.indent(root)
                    bad_xml = ET.tostring(root, encoding="unicode")
                    for cfg in (default, wireless):
                        self.assertNotEqual(self.compose(bad_xml, cfg).returncode, 0)
                # jciBLMSettings dependency on another service (e.g. jciCARPLAY) must be preserved.
                root = ET.fromstring(self.profile(wcp))
                carplay = next(n for n in root if n.get("name") == "jciCARPLAY")
                ET.SubElement(carplay, "dependency", {"type": "service", "value": "jciBLMSettings"})
                ET.indent(root)
                ok_res = self.compose(ET.tostring(root, encoding="unicode"), wireless)
                self.assertEqual(ok_res.returncode, 0, ok_res.stderr)
                ok_jobs = {n.get("name"): n for n in ET.fromstring(ok_res.stdout)}
                self.assertEqual(
                    [d.get("value") for d in ok_jobs["jciCARPLAY"]], ["keep", "jciBLMSettings"]
                )
                self.assertEqual(
                    [d.get("value") for d in ok_jobs["jciUSBMGR"]], ["jciBLMSettings", "keep"]
                )

    def test_carplay_enhanced_and_hd_rewrite_paths_and_priority(self):
        for wcp, wl, ce, ch, warn in itertools.product(
            (False, True), (0, 1), (0, 1), (0, 1), (0, 1)
        ):
            with self.subTest(
                wcp=wcp, wireless=wl, carplay_enhanced=ce, carplay_hd=ch, warning=warn
            ):
                cfg = self.fresh(
                    **{
                        "warning": str(warn),
                        "wireless": str(wl),
                        "carplay-enhanced": str(ce),
                        "carplay-hd": str(ch),
                    }
                )
                result = self.compose(self.profile(wcp), cfg)
                self.assertEqual(result.returncode, 0, result.stderr)
                jobs = {n.get("name"): n for n in ET.fromstring(result.stdout)}
                self.assertEqual(
                    jobs["jciCARPLAY"].get("path"),
                    "/tmp/open-connect/feature/carplay-dialog.so"
                    if (warn or wl)
                    else (
                        "/tmp/open-connect/feature/blmjcicarplay.so"
                        if (ce or ch)
                        else "/jci/carplay/blmjcicarplay.so"
                    ),
                )
                self.assertEqual(
                    jobs["carplayd"].get("path"),
                    "/tmp/open-connect/feature/carplayd" if (wl or ce) else "/usr/bin/carplayd",
                )
                want_prio = "-15" if (wl or ce) else None
                self.assertEqual(jobs["jciCARPLAY"].get("sched_priority"), want_prio)
                self.assertEqual(jobs["carplayd"].get("sched_priority"), want_prio)
        # Wrong stock path or pre-existing sched_priority must fail closed.
        cfg_ce = self.fresh(**{"carplay-enhanced": "1"})
        cfg_ch = self.fresh(**{"carplay-hd": "1"})
        cfg_cp_dlg = self.fresh(**{"warning": "1", "carplay-enhanced": "0", "carplay-hd": "0"})
        cfg_cp_wl = self.fresh(
            **{"wireless": "1", "warning": "0", "carplay-enhanced": "0", "carplay-hd": "0"}
        )
        self.assertNotEqual(
            self.compose(
                self.profile().replace("/jci/carplay/blmjcicarplay.so", "/wrong.so"), cfg_ch
            ).returncode,
            0,
        )
        self.assertNotEqual(
            self.compose(
                self.profile().replace("/jci/carplay/blmjcicarplay.so", "/wrong.so"), cfg_cp_dlg
            ).returncode,
            0,
        )
        self.assertNotEqual(
            self.compose(
                self.profile().replace("/jci/carplay/blmjcicarplay.so", "/wrong.so"), cfg_cp_wl
            ).returncode,
            0,
        )
        self.assertNotEqual(
            self.compose(
                self.profile().replace("/usr/bin/carplayd", "/wrong/carplayd"), cfg_ce
            ).returncode,
            0,
        )
        self.assertNotEqual(
            self.compose(
                self.profile().replace('name="carplayd"', 'name="carplayd" sched_priority="-5"'),
                cfg_ce,
            ).returncode,
            0,
        )

    def test_aa_touch_rewrites_jciaapa_path_and_respects_android_auto_service(self):
        for wcp, aa_touch, aa_svc, warn in itertools.product((False, True), (0, 1), (0, 1), (0, 1)):
            with self.subTest(wcp=wcp, aa_touch=aa_touch, aa_svc=aa_svc, warning=warn):
                cfg = self.fresh(
                    **{
                        "warning": str(warn),
                        "aa-touch": str(aa_touch),
                        "service.android-auto": str(aa_svc),
                    }
                )
                result = self.compose(self.profile(wcp), cfg)
                self.assertEqual(result.returncode, 0, result.stderr)
                jobs = {n.get("name"): n for n in ET.fromstring(result.stdout)}
                self.assertEqual(
                    jobs["jciAAPA"].get("path"),
                    "/tmp/open-connect/feature/aa.so"
                    if ((aa_touch or warn) and aa_svc)
                    else "/jci/aapa/blmjciaapa.so",
                )
                self.assertIsNone(jobs["jciAAPA"].get("sched_priority"))
                self.assertEqual(jobs["aap_service"].get("path"), "/usr/bin/aap_service")
                self.assertIsNone(jobs["aap_service"].get("sched_priority"))
        # Wrong stock jciAAPA path must fail closed when aa-touch or warning (aa_dialog) is active.
        for cfg_aa_bad in (
            self.fresh(**{"aa-touch": "1", "service.android-auto": "1"}),
            self.fresh(**{"warning": "1", "aa-touch": "0", "service.android-auto": "1"}),
        ):
            self.assertNotEqual(
                self.compose(
                    self.profile().replace("/jci/aapa/blmjciaapa.so", "/wrong.so"), cfg_aa_bad
                ).returncode,
                0,
            )

    def test_aa_wireless_rewrites_sm_profile_independent_and_coexisting(self):
        # Independent mode: wireless=0, aa-wireless=1, service.android-auto=1
        cfg_indep = self.fresh(**{"aa-wireless": "1", "wireless": "0", "service.android-auto": "1"})
        res_indep = self.compose(self.profile(False), cfg_indep)
        self.assertEqual(res_indep.returncode, 0, res_indep.stderr)
        jobs = {n.get("name"): n for n in ET.fromstring(res_indep.stdout)}
        self.assertEqual(jobs["jciAAPA"].get("path"), "/tmp/open-connect/feature/aa.so")
        self.assertEqual(jobs["jciAAPA"].get("sched_priority"), "-15")
        self.assertEqual(jobs["aap_service"].get("path"), "/tmp/open-connect/feature/aap_service")
        self.assertEqual(jobs["aap_service"].get("sched_priority"), "-15")
        self.assertEqual(jobs["Opera"].get("affinity_mask"), "0x01")
        self.assertEqual(jobs["blm_nms_svc"].get("path"), "/tmp/open-connect/feature/aa-nms.so")
        self.assertEqual(jobs["blm_nms_svc"].get("args"), "wcp")
        self.assertEqual(jobs["bds"].get("args"), "-interface dbus")
        self.assertNotIn("wcp", jobs["jciMMUI"].get("args") or "")
        self.assertIsNone(jobs["jciCARPLAY"].get("args"))
        self.assertIsNone(jobs["jciUSBMGR"].get("args"))
        self.assertIn("jciBLMSettings", [d.get("value") for d in jobs["jciUSBMGR"]])
        self.assertIn("open_connect_wireless", jobs)
        self.assertIn("open_connect_wireless", [d.get("value") for d in jobs["bds"]])
        self.assertIn("open_connect_wireless", [d.get("value") for d in jobs["start_network"]])
        self.assertIn("open_connect_wireless", [d.get("value") for d in jobs["start_wifi"]])
        self.assertIn("open_connect_wireless", [d.get("value") for d in jobs["devicemanager"]])

        # Coexistence mode: wireless=1, aa-wireless=1, service.android-auto=1
        cfg_coex = self.fresh(**{"aa-wireless": "1", "wireless": "1", "service.android-auto": "1"})
        res_coex = self.compose(self.profile(False), cfg_coex)
        self.assertEqual(res_coex.returncode, 0, res_coex.stderr)
        jobs_c = {n.get("name"): n for n in ET.fromstring(res_coex.stdout)}
        self.assertEqual(jobs_c["jciAAPA"].get("path"), "/tmp/open-connect/feature/aa.so")
        self.assertEqual(jobs_c["jciAAPA"].get("sched_priority"), "-15")
        self.assertEqual(jobs_c["aap_service"].get("path"), "/tmp/open-connect/feature/aap_service")
        self.assertEqual(jobs_c["aap_service"].get("sched_priority"), "-15")
        self.assertEqual(jobs_c["Opera"].get("affinity_mask"), "0x01")
        self.assertEqual(jobs_c["blm_nms_svc"].get("path"), "/jci/nms/blm_nms.so")
        self.assertEqual(jobs_c["blm_nms_svc"].get("args"), "wcp")
        self.assertEqual(jobs_c["bds"].get("args"), "-interface dbus -wcp")
        self.assertEqual(jobs_c["jciUSBMGR"].get("args"), "wcp")
        self.assertIn("jciBLMSettings", [d.get("value") for d in jobs_c["jciUSBMGR"]])
        self.assertIn("open_connect_wireless", [d.get("value") for d in jobs_c["devicemanager"]])
        self.assertIn("open_connect_wireless", [d.get("value") for d in jobs_c["bds"]])
        self.assertIn("open_connect_wireless", [d.get("value") for d in jobs_c["start_network"]])
        self.assertIn("open_connect_wireless", [d.get("value") for d in jobs_c["start_wifi"]])

        # Factory WCP board (sm_WCP.conf) with wireless=0, aa-wireless=1 keeps stock blm_nms.so.
        res_fwcp = self.compose(self.profile(True), cfg_indep)
        self.assertEqual(res_fwcp.returncode, 0, res_fwcp.stderr)
        jobs_fw = {n.get("name"): n for n in ET.fromstring(res_fwcp.stdout)}
        self.assertEqual(jobs_fw["jciAAPA"].get("path"), "/tmp/open-connect/feature/aa.so")
        self.assertEqual(jobs_fw["jciAAPA"].get("sched_priority"), "-15")
        self.assertEqual(
            jobs_fw["aap_service"].get("path"), "/tmp/open-connect/feature/aap_service"
        )
        self.assertEqual(jobs_fw["aap_service"].get("sched_priority"), "-15")
        self.assertEqual(jobs_fw["Opera"].get("affinity_mask"), "0x01")
        self.assertEqual(jobs_fw["blm_nms_svc"].get("path"), "/jci/nms/blm_nms.so")
        self.assertEqual(jobs_fw["blm_nms_svc"].get("args"), "wcp")
        self.assertEqual(jobs_fw["jciUSBMGR"].get("args"), "wcp")
        self.assertIn("jciBLMSettings", [d.get("value") for d in jobs_fw["jciUSBMGR"]])
        self.assertIn("open_connect_wireless", [d.get("value") for d in jobs_fw["bds"]])
        self.assertIn("open_connect_wireless", [d.get("value") for d in jobs_fw["start_network"]])
        self.assertIn("open_connect_wireless", [d.get("value") for d in jobs_fw["start_wifi"]])

        # Early wireless + aa-wireless coexistence (base=1, wireless=1, aa-wireless=1).
        cfg_early = self.fresh(
            **{"base": "1", "wireless": "1", "aa-wireless": "1", "service.android-auto": "1"}
        )
        res_early = self.compose(self.profile(False), cfg_early)
        self.assertEqual(res_early.returncode, 0, res_early.stderr)
        jobs_e = {n.get("name"): n for n in ET.fromstring(res_early.stdout)}
        self.assertEqual(jobs_e["jciAAPA"].get("path"), "/tmp/open-connect/feature/aa.so")
        self.assertEqual(jobs_e["jciAAPA"].get("sched_priority"), "-15")
        self.assertEqual(jobs_e["aap_service"].get("path"), "/tmp/open-connect/feature/aap_service")
        self.assertEqual(jobs_e["aap_service"].get("sched_priority"), "-15")
        self.assertEqual(jobs_e["Opera"].get("affinity_mask"), "0x01")
        self.assertEqual(jobs_e["blm_nms_svc"].get("path"), "/jci/nms/blm_nms.so")
        self.assertIn("open_connect_wireless", [d.get("value") for d in jobs_e["bds"]])
        self.assertIn("jciUSBMGR", [d.get("value") for d in jobs_e["bds"]])
        self.assertEqual(jobs_e["jciUSBMGR"].get("args"), "wcp")
        self.assertIn("jciBLMSettings", [d.get("value") for d in jobs_e["jciUSBMGR"]])
        self.assertIn("open_connect_gap2", jobs_e)
        self.assertIn("open_connect_nav", jobs_e)

        # Disabled Android Auto service disables aa-wireless completely.
        cfg_off = self.fresh(**{"aa-wireless": "1", "wireless": "0", "service.android-auto": "0"})
        res_off = self.compose(self.profile(False), cfg_off)
        self.assertEqual(res_off.returncode, 0, res_off.stderr)
        jobs_o = {n.get("name"): n for n in ET.fromstring(res_off.stdout)}
        self.assertEqual(jobs_o["jciAAPA"].get("path"), "/jci/aapa/blmjciaapa.so")
        self.assertIsNone(jobs_o["jciAAPA"].get("sched_priority"))
        self.assertEqual(jobs_o["aap_service"].get("path"), "/usr/bin/aap_service")
        self.assertIsNone(jobs_o["aap_service"].get("sched_priority"))
        self.assertEqual(jobs_o["Opera"].get("affinity_mask"), "0x02")
        self.assertEqual(jobs_o["blm_nms_svc"].get("path"), "/jci/nms/blm_nms.so")
        self.assertIn("open_connect_wireless", jobs_o)
        self.assertIn("open_connect_wireless", [d.get("value") for d in jobs_o["devicemanager"]])
        self.assertNotIn("open_connect_wireless", [d.get("value") for d in jobs_o["bds"]])
        self.assertNotIn("open_connect_wireless", [d.get("value") for d in jobs_o["start_network"]])
        self.assertNotIn("open_connect_wireless", [d.get("value") for d in jobs_o["start_wifi"]])

        # Fail closed when blm_nms_svc or aap_service path is unexpected or sched_priority is already claimed.
        self.assertNotEqual(
            self.compose(
                self.profile(False).replace("/jci/nms/blm_nms.so", "/wrong/nms.so"), cfg_indep
            ).returncode,
            0,
        )
        self.assertNotEqual(
            self.compose(
                self.profile(False).replace("/usr/bin/aap_service", "/wrong/aap_service"),
                cfg_indep,
            ).returncode,
            0,
        )
        for name in ("jciAAPA", "aap_service"):
            self.assertNotEqual(
                self.compose(
                    self.profile(False).replace(
                        f'name="{name}"', f'name="{name}" sched_priority="-5"'
                    ),
                    cfg_indep,
                ).returncode,
                0,
            )

    def test_adding_a_service_requires_only_a_catalog_row(self):
        with self.catalog.open("a") as stream:
            stream.write("z-test|Test|1|optional_leaf|Load after restart.|Stop after restart.\n")
        disabled = self.fresh(**{"service.z-test": "0"})
        source = self.profile().replace('name="peer"', 'name="optional_leaf"')
        result = self.compose(source, disabled)
        self.assertEqual(result.returncode, 0, result.stderr)
        jobs = {node.get("name"): node for node in ET.fromstring(result.stdout)}
        self.assertEqual(jobs["optional_leaf"].get("autorun"), "no")
        self.assertEqual(jobs["jciAAPA"].get("autorun"), "yes")

    def test_prefer_wireless_sm_profile_matrix(self):
        # Matrix: (prefer-wireless, wireless, aa-wireless, aa-svc, wcp_profile) -> expected jciUSBMGR path
        stock = "/jci/usbmgr/svcjciusbmgr.so"
        shim = "/tmp/open-connect/feature/usbmgr.so"
        for pw, wl, aaw, aa_svc, wcp_prof, expected in (
            ("0", "1", "1", "1", False, stock),
            ("0", "0", "0", "1", True, stock),
            ("1", "0", "0", "1", False, stock),
            ("1", "0", "1", "0", False, stock),
            ("1", "1", "0", "1", False, shim),
            ("1", "0", "1", "1", False, shim),
            ("1", "1", "1", "1", False, shim),
            ("1", "0", "0", "1", True, shim),  # Factory WCP board
            ("2", "0", "0", "1", False, shim),  # Wireless only blocks USB
            ("2", "0", "0", "0", False, shim),
            ("2", "1", "1", "1", False, shim),
        ):
            with self.subTest(pw=pw, wl=wl, aaw=aaw, aa_svc=aa_svc, wcp_prof=wcp_prof):
                cfg = self.fresh(
                    **{
                        "prefer-wireless": pw,
                        "wireless": wl,
                        "aa-wireless": aaw,
                        "service.android-auto": aa_svc,
                    }
                )
                res = self.compose(self.profile(wcp_prof), cfg)
                self.assertEqual(res.returncode, 0, res.stderr)
                jobs = {n.get("name"): n for n in ET.fromstring(res.stdout)}
                self.assertEqual(jobs["jciUSBMGR"].get("path"), expected)
                self.assertIn("jciBLMSettings", [d.get("value") for d in jobs["jciUSBMGR"]])

        # Fail closed when jciUSBMGR path is unexpected while prefer-wireless would wrap it.
        cfg_on = self.fresh(**{"prefer-wireless": "1", "wireless": "1"})
        bad_src = self.profile(False).replace(stock, "/wrong/usbmgr.so")
        self.assertNotEqual(self.compose(bad_src, cfg_on).returncode, 0)
        cfg_all = self.fresh(**{"prefer-wireless": "2", "wireless": "0"})
        self.assertNotEqual(self.compose(bad_src, cfg_all).returncode, 0)
        cfg_bad_pw = self.fresh(**{"prefer-wireless": "3", "wireless": "1"})
        self.assertNotEqual(self.compose(self.profile(False), cfg_bad_pw).returncode, 0)

    def test_hud_nav_sm_profile_wraps_aapa_and_carplay(self):
        aa_stock = "/jci/aapa/blmjciaapa.so"
        aa_shim = "/tmp/open-connect/feature/aa.so"
        cp_stock = "/jci/carplay/blmjcicarplay.so"
        cp_shim = "/tmp/open-connect/feature/carplay-dialog.so"
        for hud, aa_svc, expected_aa, expected_cp in (
            ("0", "1", aa_stock, cp_stock),
            ("1", "0", aa_stock, cp_shim),
            ("1", "1", aa_shim, cp_shim),
        ):
            with self.subTest(hud=hud, aa_svc=aa_svc):
                cfg = self.fresh(**{"hud-nav": hud, "service.android-auto": aa_svc, "warning": "0"})
                res = self.compose(self.profile(False), cfg)
                self.assertEqual(res.returncode, 0, res.stderr)
                jobs = {n.get("name"): n for n in ET.fromstring(res.stdout)}
                self.assertEqual(jobs["jciAAPA"].get("path"), expected_aa)
                self.assertEqual(jobs["jciCARPLAY"].get("path"), expected_cp)

    def test_aa_density_sm_profile_wraps_aapa(self):
        aa_stock = "/jci/aapa/blmjciaapa.so"
        aa_shim = "/tmp/open-connect/feature/aa.so"
        for density, aa_svc, expected_aa in (
            ("0", "1", aa_stock),
            ("0", "0", aa_stock),
            ("1", "0", aa_stock),
            ("2", "0", aa_stock),
            ("1", "1", aa_shim),
            ("2", "1", aa_shim),
        ):
            with self.subTest(density=density, aa_svc=aa_svc):
                cfg = self.fresh(
                    **{"aa-density": density, "service.android-auto": aa_svc, "warning": "0"}
                )
                res = self.compose(self.profile(False), cfg)
                self.assertEqual(res.returncode, 0, res.stderr)
                jobs = {n.get("name"): n for n in ET.fromstring(res.stdout)}
                self.assertEqual(jobs["jciAAPA"].get("path"), expected_aa)
        # Fail closed when stock jciAAPA path is unexpected or aa-density is out of range.
        cfg_on = self.fresh(**{"aa-density": "1", "service.android-auto": "1", "warning": "0"})
        self.assertNotEqual(
            self.compose(
                self.profile(False).replace(aa_stock, "/wrong/aapa.so"), cfg_on
            ).returncode,
            0,
        )
        cfg_bad = self.fresh(**{"aa-density": "3", "service.android-auto": "1", "warning": "0"})
        self.assertNotEqual(self.compose(self.profile(False), cfg_bad).returncode, 0)

    def test_touch_3_carplay_limited_ui_sm_profile_matrix(self):
        cp_stock = "/jci/carplay/blmjcicarplay.so"
        cp_enh = "/tmp/open-connect/feature/blmjcicarplay.so"
        cp_dlg = "/tmp/open-connect/feature/carplay-dialog.so"
        for wcp, touch, warn, hud, ce in itertools.product(
            (False, True), ("0", "1", "2", "3"), ("0", "1"), ("0", "1"), ("0", "1")
        ):
            with self.subTest(wcp=wcp, touch=touch, warning=warn, hud_nav=hud, carplay_enhanced=ce):
                cfg = self.fresh(
                    **{
                        "touch": touch,
                        "warning": warn,
                        "hud-nav": hud,
                        "carplay-enhanced": ce,
                        "carplay-hd": "0",
                        "wireless": "0",
                    }
                )
                res = self.compose(self.profile(wcp), cfg)
                self.assertEqual(res.returncode, 0, res.stderr)
                jobs = {n.get("name"): n for n in ET.fromstring(res.stdout)}
                want_dlg = warn == "1" or hud == "1" or touch == "3"
                expected_cp = cp_dlg if want_dlg else (cp_enh if ce == "1" else cp_stock)
                self.assertEqual(jobs["jciCARPLAY"].get("path"), expected_cp)
                self.assertEqual(
                    jobs["jciCARPLAY"].get("sched_priority"), "-15" if ce == "1" else None
                )
                self.assertEqual(
                    jobs["carplayd"].get("path"),
                    "/tmp/open-connect/feature/carplayd" if ce == "1" else "/usr/bin/carplayd",
                )
                self.assertEqual("open_connect_nng" in jobs, touch == "3")
                self.assertEqual(
                    jobs["devices"].get("path"),
                    "/tmp/open-connect/feature/touch-disable.so"
                    if touch == "2"
                    else "/jci/devices/svc-com-jci-cpp-devices.so",
                )
        # touch=3 + carplay-hd=1 with warning=0, hud-nav=0 still routes via carplay-dialog.so
        cfg_t3_hd = self.fresh(
            **{
                "touch": "3",
                "warning": "0",
                "hud-nav": "0",
                "carplay-enhanced": "0",
                "carplay-hd": "1",
            }
        )
        res_hd = self.compose(self.profile(False), cfg_t3_hd)
        self.assertEqual(res_hd.returncode, 0, res_hd.stderr)
        jobs_hd = {n.get("name"): n for n in ET.fromstring(res_hd.stdout)}
        self.assertEqual(jobs_hd["jciCARPLAY"].get("path"), cp_dlg)
        # Fail closed when stock jciCARPLAY path is unexpected under touch=3 alone.
        cfg_t3_only = self.fresh(
            **{
                "touch": "3",
                "warning": "0",
                "hud-nav": "0",
                "carplay-enhanced": "0",
                "carplay-hd": "0",
            }
        )
        self.assertNotEqual(
            self.compose(
                self.profile(False).replace(cp_stock, "/wrong.so"), cfg_t3_only
            ).returncode,
            0,
        )

    def test_opera_cpu0_affinity_when_wireless_enabled(self):
        for wcp, wl, aaw, aa_svc, expected in (
            (False, "0", "0", "1", "0x02"),
            (True, "0", "0", "1", "0x02"),
            (False, "0", "1", "0", "0x02"),
            (False, "1", "0", "1", "0x01"),
            (True, "1", "0", "1", "0x01"),
            (False, "0", "1", "1", "0x01"),
            (False, "1", "1", "1", "0x01"),
        ):
            with self.subTest(wcp=wcp, wl=wl, aaw=aaw, aa_svc=aa_svc):
                cfg = self.fresh(
                    **{
                        "wireless": wl,
                        "aa-wireless": aaw,
                        "service.android-auto": aa_svc,
                    }
                )
                res = self.compose(self.profile(wcp), cfg)
                self.assertEqual(res.returncode, 0, res.stderr)
                jobs = {n.get("name"): n for n in ET.fromstring(res.stdout)}
                self.assertEqual(jobs["Opera"].get("affinity_mask"), expected)

        # Fail closed when Opera has unexpected/missing affinity_mask or is missing/duplicated.
        for cfg in (
            self.fresh(**{"wireless": "1"}),
            self.fresh(**{"aa-wireless": "1", "service.android-auto": "1"}),
        ):
            for bad_src in (
                self.profile().replace(
                    'name="Opera" autorun="yes" reset_board="yes" path="/jci/opera/opera" affinity_mask="0x02"',
                    'name="Opera" autorun="yes" reset_board="yes" path="/jci/opera/opera" affinity_mask="0x01"',
                ),
                self.profile().replace(
                    'name="Opera" autorun="yes" reset_board="yes" path="/jci/opera/opera" affinity_mask="0x02"',
                    'name="Opera" autorun="yes" reset_board="yes" path="/jci/opera/opera"',
                ),
            ):
                self.assertNotEqual(self.compose(bad_src, cfg).returncode, 0)
            for duplicate in (False, True):
                root = ET.fromstring(self.profile())
                node = next(n for n in root if n.get("name") == "Opera")
                if duplicate:
                    root.append(copy.deepcopy(node))
                else:
                    root.remove(node)
                ET.indent(root)
                self.assertNotEqual(
                    self.compose(ET.tostring(root, encoding="unicode"), cfg).returncode, 0
                )


@unittest.skipUnless(BUSYBOX, "BusyBox awk required")
class InstallerBusyboxPreferences(InstallerPreferences):
    awk = (BUSYBOX, "awk")

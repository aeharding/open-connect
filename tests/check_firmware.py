"""Validate the maintained release against private exact-v74 originals.

No device access. Make/Clang/LLD build all assets and the maintained shell composes
OEM-containing files privately. This checker only inspects their result.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

from open_connect.elf import ELF

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "cmu/installer"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tool(name, explicit=None):
    found = shutil.which(str(explicit or name))
    if not found and explicit is None and sys.platform == "darwin":
        result = subprocess.run(["xcrun", "--find", name], capture_output=True, text=True)
        if result.returncode == 0:
            found = shutil.which(result.stdout.strip())
    if not found:
        raise ValueError("missing executable " + str(explicit or name))
    return found


def _macos_sdk_flags():
    if sys.platform != "darwin":
        return []
    sdk = subprocess.check_output(
        ["xcrun", "--sdk", "macosx", "--show-sdk-path"], text=True
    ).strip()
    return ["-isysroot", sdk]


def private_output(path):
    root_real = ROOT.resolve()
    runs_real = root_real / "runs"
    path = path.absolute()
    rel = None
    for base in (Path(__file__).absolute().parents[1], root_real):
        if path.is_relative_to(base):
            rel = path.relative_to(base)
            break
    if rel is None:
        raise ValueError("private output must be below the checkout's runs directory")
    if ".." in rel.parts:
        raise ValueError("private output must not contain '..' segments")
    cur = root_real
    for part in rel.parts:
        cur = cur / part
        if cur.is_symlink():
            raise ValueError("private output must not traverse symlinks")
    path = cur.resolve()
    if not path.is_relative_to(runs_real) or path == runs_real:
        raise ValueError("private output must be below the checkout's runs directory")
    if path.exists():
        raise ValueError("output exists; choose a fresh private directory")
    return path


REGION_VERSION = {
    ("MAZ_CMU-150_74.00.324", "A", "cmu150_NA"): "NA",
    ("MAZ_CMU-150_74.00.324", "A", "cmu150_EU"): "EU",
    ("MAZ_CMU-150_74.00.333", "A", "cmu150_ADR"): "ADR",
}
NON_NA_ABSENT_VUI = frozenset(
    {
        "vui_plugin_xmaudio.so",
        "vui_plugin_xmaudio.xml",
        "vui_plugin_xmdata.so",
        "vui_plugin_xmdata.xml",
    }
)


def _parse_quoted(line, key):
    prefix = key + '="'
    if not (line.startswith(prefix) and line.endswith('"')):
        raise ValueError(f"malformed {key} line in /jci/version.ini")
    return line[len(prefix) : -1]


def detect_region(firmware):
    vpath = firmware / "jci/version.ini"
    if not vpath.is_file() or vpath.is_symlink():
        raise ValueError("missing or non-regular /jci/version.ini")
    raw = vpath.read_text()
    if not raw.endswith("\n"):
        raise ValueError("unterminated /jci/version.ini")
    ver = patch_v = flavor = None
    for line in raw.splitlines():
        if line.startswith("JCI_SW_VER="):
            if ver is not None:
                raise ValueError("duplicate JCI_SW_VER in /jci/version.ini")
            ver = _parse_quoted(line, "JCI_SW_VER")
        elif line.startswith("JCI_SW_VER_PATCH="):
            if patch_v is not None:
                raise ValueError("duplicate JCI_SW_VER_PATCH in /jci/version.ini")
            patch_v = _parse_quoted(line, "JCI_SW_VER_PATCH")
        elif line.startswith("JCI_SW_FLAVOR="):
            if flavor is not None:
                raise ValueError("duplicate JCI_SW_FLAVOR in /jci/version.ini")
            flavor = _parse_quoted(line, "JCI_SW_FLAVOR")
    region = REGION_VERSION.get((ver, patch_v, flavor))
    if region is None:
        raise ValueError(f"unsupported firmware tuple: {ver} {patch_v} {flavor}")
    return region


def inputs(firmware):
    """The maintained native C guard is the authority for original-file hashes."""
    region = detect_region(firmware)
    guard_c = (ASSETS / "core/oc-guard.c").read_text()
    names = re.findall(
        r'"([^"]+)"', re.search(r"oc_root_names\[19\]=\{([^}]+)\}", guard_c, re.S)[1]
    )
    rpaths = re.findall(
        r'"([^"]+)"', re.search(r"oc_root_paths\[19\]=\{([^}]+)\}", guard_c, re.S)[1]
    )
    mgr_dig = re.search(r'oc_manager_digest\[\]="([a-f0-9]{64})"', guard_c)[1]
    dm_eu_adr = re.search(r'oc_device_master_eu_adr_digest\[\]="([a-f0-9]{64})"', guard_c)[1]
    lvds_adr = re.search(r'oc_lvds_adr_digest\[\]="([a-f0-9]{64})"', guard_c)[1]
    wl_na_eu = re.search(
        r'oc_wl128x_pin=\{\s*"[^"]+",\s*"([^"]+)",\s*"([a-f0-9]{64})"', guard_c, re.S
    )
    if not wl_na_eu:
        raise ValueError("oc-guard.c wl128x pin missing")
    wl_adr = re.search(r'oc_wl128x_adr_digest\[\]="([a-f0-9]{64})"', guard_c)[1]
    rdigests = [
        lit or mgr_dig
        for lit, ident in re.findall(
            r'"([a-f0-9]{64})"|\b(oc_manager_digest)\b',
            re.search(r"oc_root_digests\[19\]=\{([^}]+)\}", guard_c, re.S)[1],
        )
    ]
    if not (len(names) == len(rpaths) == len(rdigests) == 19):
        raise ValueError("oc-guard.c root pin table count mismatch")
    if region in ("EU", "ADR"):
        rdigests[11] = dm_eu_adr
    if region == "ADR":
        rdigests[18] = lvds_adr
    auto_dig = re.search(r'oc_orig_autostart_digest="([a-f0-9]{64})"', guard_c)[1]
    base_rows = re.findall(
        r'\{"([^"]+)","([^"]+)","([a-f0-9]{64})"',
        re.search(r"oc_base_pins\[5\]=\{([^;]+)\};", guard_c, re.S)[1],
    )
    if len(base_rows) != 5:
        raise ValueError("oc-guard.c base pin table count mismatch")
    cp_rows = re.findall(
        r'\{"([^"]+)","([^"]+)","([a-f0-9]{64})"',
        re.search(r"oc_carplay_pins\[3\]=\{([^;]+)\};", guard_c, re.S)[1],
    )
    if len(cp_rows) != 3:
        raise ValueError("oc-guard.c carplay pin table count mismatch")
    wcfg_rows = re.findall(
        r'\{"([^"]+)","([^"]+)",\s*"([a-f0-9]{64})"',
        re.search(r"oc_wireless_cfg_pins\[4\]=\{([^;]+)\};", guard_c, re.S)[1],
        re.S,
    )
    if len(wcfg_rows) != 4:
        raise ValueError("oc-guard.c wireless cfg pin table count mismatch")
    entries = [
        ("autostart", "/usr/bin/autostart", auto_dig),
        *zip(names, rpaths, rdigests, strict=True),
    ]
    for key, rel, dig in base_rows:
        leaf = (
            "vui.so"
            if key == "base/vui/vui.so"
            else "vui.xml"
            if key == "base/vui/vui.xml"
            else key.split("/")[-1]
        )
        entries.append((leaf, "/" + rel.lstrip("/"), dig))
    for key, rel, dig in cp_rows:
        entries.append((key, "/" + rel.lstrip("/"), dig))
    if wl_na_eu:
        entries.append(
            (
                "wireless/wl128x-fw-4-sr.bin",
                "/" + wl_na_eu[1].lstrip("/"),
                wl_adr if region == "ADR" else wl_na_eu[2],
            )
        )
    for key, rel, dig in wcfg_rows:
        entries.append((key, "/" + rel.lstrip("/"), dig))
    paths = {}
    for name, target, digest in entries:
        source = firmware / target.removeprefix("/")
        if sha(source) != digest:
            raise ValueError("unsupported exact original: " + target)
        paths[name] = source
    for row in (ASSETS / "ui-modules.tsv").read_text().splitlines():
        if row.startswith("vui\t"):
            _, name, _, digest = row.split("\t")
            source = firmware / "jci/vui/plugins" / name
            if region != "NA" and name in NON_NA_ABSENT_VUI and not source.exists():
                continue
            if sha(source) != digest:
                raise ValueError("unsupported plugin " + name)
            paths[name] = source
    vpath = firmware / "jci/version.ini"
    if vpath.is_file():
        paths["version.ini"] = vpath
    paths["framework"] = paths["framework.js"]
    paths["display"] = paths["lvds-service"]
    websockets = paths["framework"].parent / "Websockets.js"
    if not websockets.is_file():
        raise ValueError("missing required input: /jci/gui/framework/js/Websockets.js")
    paths["websockets.js"] = websockets
    return paths


def run(command, output, name, **kwargs):
    result = subprocess.run(command, capture_output=True, timeout=120, **kwargs)
    (output / (name + ".stdout")).write_bytes(result.stdout)
    (output / (name + ".stderr")).write_bytes(result.stderr)
    (output / (name + ".json")).write_text(
        json.dumps({"command": list(map(str, command)), "exit": result.returncode}, indent=2) + "\n"
    )
    if result.returncode:
        raise ValueError(name + " failed; see retained stdout/stderr")
    return result


def build(output, paths):
    run(["make", "release", "OUT=" + str(output / "build")], output, "make", cwd=ROOT)
    version = (ROOT / "cmu/installer/VERSION").read_text().strip()
    source = output / f"build/usb/open-connect-{version}-usb/open-connect"
    package = sha(source / "files.sha256")
    root_dir = output / "root"
    data = root_dir / "tmp/mnt/data_persist/open-connect"
    for name in ("originals", "packages", "composed"):
        (data / name).mkdir(mode=0o700, parents=True)
    data.chmod(0o700)
    (root_dir / "jci/vui").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(paths["vui.so"], root_dir / "jci/vui/svcjcivui.so")
    shutil.copyfile(paths["vui.xml"], root_dir / "jci/vui/vui_config.xml")
    shutil.copyfile(paths["version.ini"], root_dir / "jci/version.ini")
    for key, dst_rel in (
        ("carplay/blmjcicarplay.so", "jci/carplay/blmjcicarplay.so"),
        ("carplay/carplayd", "usr/bin/carplayd"),
        ("carplay/carplay.xml", "jci/carplay/carplay_config_create.xml"),
        ("wireless/wl128x-fw-4-sr.bin", "lib/firmware/ti-connectivity/wl128x-fw-4-sr.bin"),
        ("wireless/ap_profiles.xml", "jci/nms/ap_profiles.xml"),
        ("wireless/start_wifi.sh", "jci/scripts/start_wifi.sh"),
        ("wireless/BdsConfiguration.xml", "jci/bds/BdsConfiguration.xml"),
        ("wireless/jci-fw.sh", "jci/scripts/jci-fw.sh"),
    ):
        if key in paths:
            dst = root_dir / dst_rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(paths[key], dst)
    (root_dir / "dev").mkdir(parents=True, exist_ok=True)
    (root_dir / "dev/urandom").write_bytes(os.urandom(4096))
    for name in (
        "autostart",
        "sm.conf",
        "sm_WCP.conf",
        "board.sh",
        "mmui.so",
        "mmui.xml",
        "uia.so",
        "index.html",
        "system-app.js",
        "settings-app.js",
        "base-app.js",
        "vui.so",
        "vui.xml",
    ):
        shutil.copyfile(paths[name], data / "originals" / name)
        (data / "originals" / name).chmod(0o600)
    shutil.copytree(source, data / "packages" / package)
    (data / "packages" / package).chmod(0o700)
    from tests.host_bins import host_install

    inst_bin = host_install()
    run(
        [str(inst_bin), "--test-compose", package],
        output,
        "compose",
        env={**os.environ, "OC_HOST_ROOT": str(root_dir), "OC_HOST_NONROOT": "1"},
    )
    (output / "compose").symlink_to(data)
    (output / "inputs.json").write_text(
        json.dumps(
            {name: {"path": str(path), "sha256": sha(path)} for name, path in paths.items()},
            indent=2,
        )
        + "\n"
    )
    (output / "composed-path").write_text(str(data / "composed" / package) + "\n")
    return data / "composed" / package


def base_logging_contract(output, paths, host_cc, node, composed):
    data = output / "compose"
    package = data / "packages" / composed.name
    harness = output / "idx_harness.c"
    harness.write_text(
        '#include "oc-core.h"\n'
        "#include <stdlib.h>\n"
        "int main(int argc, char **argv) {\n"
        "  if (argc != 9) return 64;\n"
        "  int pdir = (int)oc_openat(OC_CWD, argv[1], OC_DIRECTORY, 0);\n"
        "  int cdir = (int)oc_openat(OC_CWD, argv[2], OC_DIRECTORY, 0);\n"
        "  int wdir = (int)oc_openat(OC_CWD, argv[3], OC_DIRECTORY, 0);\n"
        "  char pmf_buf[8192], cmf_buf[4096]; OcManifest pmf, cmf;\n"
        '  if (oc_text(pdir, "files.sha256", pmf_buf, sizeof pmf_buf, 0) <= 0 || !oc_manifest(pmf_buf, &pmf, 0)) return 2;\n'
        '  if (oc_text(cdir, "files.sha256", cmf_buf, sizeof cmf_buf, 0) <= 0 || !oc_manifest(cmf_buf, &cmf, 0)) return 3;\n'
        "  OcPrefs p = {0};\n"
        "  p.warning = argv[4]; p.base = argv[5]; p.autoshow = argv[6];\n"
        '  p.svc_ids[0] = "android-auto"; p.svc_vals[0] = argv[7];\n'
        '  p.svc_ids[1] = "pandora"; p.svc_vals[1] = argv[8];\n'
        '  p.svc_ids[2] = "siriusxm"; p.svc_vals[2] = getenv("OC_SXM");\n'
        "  p.svc_count = 3;\n"
        '  const char *rs = getenv("OC_REGION");\n'
        "  OcRegion reg = (rs && rs[0]=='E') ? OC_REGION_EU : ((rs && rs[0]=='A') ? OC_REGION_ADR : OC_REGION_NA);\n"
        "  return oc_render_index_native(pdir, &pmf, cdir, &cmf, wdir, &p, reg) ? 0 : 1;\n"
        "}\n"
    )
    core = ROOT / "cmu/installer/core"
    idx_bin = output / "idx_harness"
    run(
        [
            host_cc,
            *_macos_sdk_flags(),
            "-DOC_HOST",
            "-I",
            str(core),
            str(harness),
            *(
                str(core / c)
                for c in (
                    "oc-hash.c",
                    "oc-io.c",
                    "oc-manifest.c",
                    "oc-record.c",
                    "oc-config.c",
                    "oc-guard.c",
                    "oc-root.c",
                    "oc-access.c",
                    "oc-txn.c",
                    "oc-render.c",
                )
            ),
            "-o",
            str(idx_bin),
        ],
        output,
        "build-idx-harness",
    )
    region = detect_region(paths["version.ini"].parents[1])
    for base in (0, 1):
        for warning in (0, 1):
            destination = output / f"base-{base}-warning-{warning}"
            destination.mkdir(mode=0o700)
            run(
                [
                    str(idx_bin),
                    str(package),
                    str(composed),
                    str(destination),
                    str(warning),
                    str(base),
                    "0",
                    "1",
                    "1",
                ],
                output,
                f"render-base-{base}-warning-{warning}",
                env={**os.environ, "OC_SXM": "1", "OC_REGION": region},
            )
            run(
                [
                    node,
                    ROOT / "tests/fixtures/base-logging.js",
                    destination / "index.html",
                    paths["log-defaults.js"],
                    "warn" if base else "info",
                ],
                output,
                f"logging-base-{base}-warning-{warning}",
            )


def host_contract(output, paths, host_cc, node):
    elf = ELF(paths["uia.so"].read_bytes())
    cells = elf.symbols["UIA_SYSTEM_UniqueCells"]["value"]

    def rules(index):
        _, count, address = struct.unpack("<3I", elf.virtual_data(cells + index * 12, 12))
        return [struct.unpack("<11I", elf.virtual_data(address + i * 44, 44)) for i in range(count)]

    disclaimer, continuation = rules(88), rules(238)
    if len(disclaimer) != 1 or len(continuation) != 13 or disclaimer[0][5] != 1012:
        raise ValueError("unexpected exact-v74 rule tables")
    fixture = "static const u32 disclaimer_rule[11]={" + ",".join(map(hex, disclaimer[0])) + "};\n"
    fixture += "static const u32 continuation_rules[13][11]={\n"
    fixture += "".join("{" + ",".join(map(hex, row)) + "},\n" for row in continuation) + "};\n"
    (output / "fixture.h").write_text(fixture)
    run(
        [
            host_cc,
            *_macos_sdk_flags(),
            "-std=c11",
            "-O1",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-I" + str(ROOT / "cmu/features/disclaimer"),
            "-I" + str(output),
            ROOT / "tests/fixtures/native-contract.c",
            "-o",
            output / "host-contract",
        ],
        output,
        "host-compile",
    )
    run([output / "host-contract"], output, "host-contract")
    run([node, "--check", paths["system-app.js"]], output, "javascript-syntax")
    run(
        [
            node,
            ROOT / "tests/fixtures/system-hook-oem.js",
            paths["system-app.js"],
            ASSETS / "system-hook.js",
        ],
        output,
        "javascript-sources",
    )
    run(
        [
            node,
            ROOT / "tests/fixtures/disclaimer-behavior.js",
            paths["system-app.js"],
            paths["base-app.js"],
            paths["framework"],
            ROOT / "cmu/installer/system-hook.js",
        ],
        output,
        "javascript-lifecycle",
    )
    run(
        [
            node,
            ROOT / "tests/fixtures/carplay.js",
            ASSETS,
            paths["websockets.js"],
        ],
        output,
        "carplay-stock-routing",
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--firmware", type=Path, required=True, help="private original filesystem tree"
    )
    parser.add_argument("--output", type=Path, required=True, help="fresh directory below runs/")
    parser.add_argument("--host-cc")
    parser.add_argument("--objdump")
    parser.add_argument("--node")
    args = parser.parse_args(argv)
    try:
        output = private_output(args.output)
        paths = inputs(args.firmware.resolve())
        input_pins = {name: sha(path) for name, path in paths.items()}
        host_cc = tool("clang", args.host_cc)
        objdump = tool("llvm-objdump", args.objdump)
        node = tool("node", args.node)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(2, f"checks not run: {exc}\n")

    output.mkdir(mode=0o700, parents=True)
    sources = [
        ROOT / "Makefile",
        ROOT / "tooling/package-usb.sh",
        ROOT / "tooling/open_connect/elf.py",
        Path(__file__).resolve(),
        ROOT / "LICENSE",
        ROOT / "tests/test_firmware.py",
        ROOT / "tests/fixtures/native-contract.c",
        ROOT / "tests/fixtures/base-logging.js",
        ROOT / "tests/fixtures/disclaimer-behavior.js",
        ROOT / "tests/fixtures/system-hook-oem.js",
        ROOT / "tests/fixtures/carplay.js",
        *sorted((ROOT / "cmu/installer").rglob("*")),
        *sorted((ROOT / "cmu/features/disclaimer").glob("*.*")),
        ROOT / "cmu/startup/flush.c",
    ]
    pins = {}
    for path in sources:
        if path.is_file():
            name = str(path.relative_to(ROOT))
            pins[name] = sha(path)
            target = output / "sources" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
    result = {
        "scope": "host C contract and ARM ELF inspection; no ARM execution, device access or durability proof",
        "source_sha256": pins,
        "input_sha256": input_pins,
        "passed": False,
    }
    try:
        composed = build(output, paths)
        base_logging_contract(output, paths, host_cc, node, composed)
        host_contract(output, paths, host_cc, node)
        env = {
            **os.environ,
            "OC_FIRMWARE_CHECK_DIR": str(output),
            "OC_HOST_CC": host_cc,
            "OC_OBJDUMP": objdump,
            "OC_REGION": detect_region(paths["version.ini"].parents[1]),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        run(
            [sys.executable, "-m", "unittest", "-v", "tests.test_firmware"],
            output,
            "tests",
            cwd=ROOT,
            env=env,
        )
        if any(sha(ROOT / name) != digest for name, digest in pins.items()):
            raise ValueError("source changed during checks")
        if any(sha(paths[name]) != digest for name, digest in input_pins.items()):
            raise ValueError("original input changed during checks")
        result["passed"] = True
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        result["error"] = str(exc)
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(
        json.dumps(
            {"passed": result["passed"], "output": str(output), "error": result.get("error")}
        )
    )
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

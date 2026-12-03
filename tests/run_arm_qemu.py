#!/usr/bin/env python3
"""Run compiled ARMv7 freestanding ELFs under qemu-arm-static + BusyBox + real Linux tmpfs.

Layer 1 public CI harness (zero OEM files, zero bench hardware):
  Part A: 100% unmodified `make release` ARMv7 binaries (`flush`, `api`, `install`,
          `boot-select`, `ignition`) + exact Linux `tmpfs` 4 KiB page measurements.
  Part B: Full end-to-end synthetic CMU lifecycle inside a chroot with real mounted
          Linux `tmpfs` at `/tmp` executing ARMv7 `-nostdlib` `svc 0` ELFs compiled
          with test-only `-DOC_TEST_PINFILE` (install -> boot-select -> live Settings
          HTTP `/control` over BusyBox `tcpsvd` -> `install --boot-recover` -> uninstall).

Must be run as root on Linux with clang, ld.lld, llvm-objcopy, qemu-arm-static, and
static busybox (with tcpsvd/awk/sh) available.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import http.client
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "cmu/installer"
BOOT1 = "12345678-1234-1234-1234-123456789abc"
BOOT2 = "22345678-1234-1234-1234-123456789abc"
BOOT3 = "32345678-1234-1234-1234-123456789abc"
TOKEN_USB = "a" * 32
TOKEN_SET = "b" * 32

BUSYBOX_APPLETS = (
    "sh",
    "ash",
    "awk",
    "tcpsvd",
    "timeout",
    "mount",
    "umount",
    "sync",
    "cat",
    "cp",
    "mv",
    "rm",
    "ln",
    "mkdir",
    "rmdir",
    "chmod",
    "chown",
    "sleep",
    "grep",
    "sed",
    "tr",
    "cut",
    "head",
    "tail",
    "wc",
    "sort",
    "uniq",
    "sha256sum",
    "du",
    "ls",
    "stat",
    "test",
    "[",
    "printf",
    "echo",
    "true",
    "false",
    "ps",
    "kill",
    "id",
    "env",
    "dirname",
    "basename",
    "readlink",
    "mktemp",
    "mkfifo",
    "dd",
    "od",
    "find",
    "xargs",
    "touch",
    "date",
    "uname",
    "nohup",
    "setsid",
)

ARM_BINFMT_SPEC = (
    r":{name}:M::\x7fELF\x01\x01\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x02\x00\x28\x00:"
    r"\xff\xff\xff\xff\xff\xff\xff\x00\xff\xff\xff\xff\xff\xff\xff\xff\xfe\xff\xff\xff:"
    r"{interp}:CF"
)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def run(cmd: list[str], *, check: bool = True, **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=check, capture_output=True, text=True, **kwargs)


def find_qemu_arm() -> Path:
    for name in ("qemu-arm-static", "qemu-arm"):
        found = shutil.which(name)
        if found:
            return Path(found).resolve()
    raise RuntimeError("missing qemu-arm-static / qemu-arm")


def find_busybox() -> Path:
    override = os.environ.get("OC_TEST_BUSYBOX")
    if override and Path(override).is_file():
        return Path(override).resolve()
    found = shutil.which("busybox")
    if not found:
        raise RuntimeError("missing busybox")
    return Path(found).resolve()


@contextlib.contextmanager
def binfmt_arm(qemu: Path):
    bm = Path("/proc/sys/fs/binfmt_misc")
    mounted = False
    reg_entry: Path | None = None
    try:
        if not (bm / "register").exists():
            bm.mkdir(parents=True, exist_ok=True)
            res = subprocess.run(["mount", "-t", "binfmt_misc", "binfmt_misc", str(bm)])
            if res.returncode != 0 and not (bm / "register").exists():
                raise RuntimeError("failed to mount binfmt_misc")
            mounted = res.returncode == 0
        if (bm / "status").read_text().strip() != "enabled":
            raise RuntimeError("binfmt_misc is globally disabled")
        exact = bm / "qemu-arm"
        usable = False
        if exact.is_file():
            lines = exact.read_text().splitlines()
            has_f = any(ln.startswith("flags:") and "F" in ln.split(":", 1)[1] for ln in lines)
            usable = bool(lines and lines[0].strip() == "enabled" and has_f)
        if not usable:
            name = f"oc-qemu-arm-{os.getpid()}"
            (bm / "register").write_text(ARM_BINFMT_SPEC.format(name=name, interp=str(qemu)))
            reg_entry = bm / name
        yield
    finally:
        if reg_entry is not None and reg_entry.exists():
            try:
                reg_entry.write_text("-1")
            except OSError:
                pass
        if mounted:
            subprocess.run(["umount", str(bm)], capture_output=True)


def stop_proc(proc: subprocess.Popen) -> None:
    try:
        if proc.poll() is not None:
            return
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        except BaseException:
            proc.kill()
            proc.wait(timeout=5)
            raise
    finally:
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                stream.close()


def pick_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def http_control(
    port: int,
    token: str | None,
    fields: str | None,
    *,
    method: str = "POST",
    path: str = "/control",
) -> tuple[int, dict[str, str], str]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    headers: dict[str, str] = {}
    body: bytes | None = None
    if method == "POST":
        headers["Content-Type"] = "text/plain"
        payload = (
            f"{token}|{fields}" if token is not None and fields is not None else (fields or "")
        )
        body = payload.encode()
    try:
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", errors="replace")
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, hdrs, raw
    finally:
        conn.close()


def wait_port(port: int, timeout: float = 5.0, proc: subprocess.Popen | None = None) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            err = ""
            if proc.stderr is not None:
                err = proc.stderr.read().decode("utf-8", errors="replace")
            raise RuntimeError(
                f"listener on 127.0.0.1:{port} exited early ({proc.returncode}): {err}"
            )
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError(f"listener on 127.0.0.1:{port} did not become ready")


def stock_sm(wcp: bool) -> bytes:
    sys.path.insert(0, str(ROOT))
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
        '  <service type="process" name="jciGUI" '
        'path="/jci/opera/opera_dir/userjs/opera" args="-u /jci/gui/index.html" autorun="yes"/>\n'
    )
    return txt.replace("<services>\n", "<services>\n" + inject, 1).encode()


def populate_busybox(chroot: Path, busybox: Path) -> None:
    (chroot / "bin").mkdir(parents=True, exist_ok=True)
    (chroot / "usr/bin").mkdir(parents=True, exist_ok=True)
    (chroot / "usr/sbin").mkdir(parents=True, exist_ok=True)
    bb_dst = chroot / "bin/busybox"
    shutil.copyfile(busybox, bb_dst)
    bb_dst.chmod(0o755)
    for app in BUSYBOX_APPLETS:
        for d in (chroot / "bin", chroot / "usr/bin"):
            link = d / app
            if not link.exists() and not link.is_symlink():
                link.symlink_to("/bin/busybox")


def chroot_run(
    chroot: Path,
    argv: list[str],
    *,
    check: bool = False,
    timeout: int = 30,
    input_text: str | None = None,
) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["chroot", str(chroot), *argv],
        check=check,
        input=input_text,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def mount_tmpfs(target: Path, size: str = "32M") -> None:
    target.mkdir(parents=True, exist_ok=True)
    subprocess.run(["mount", "-t", "tmpfs", "-o", f"size={size}", "tmpfs", str(target)], check=True)


def umount_quiet(target: Path) -> None:
    if not target.exists():
        return
    res = subprocess.run(["umount", str(target)], capture_output=True, text=True)
    if res.returncode != 0:
        print(
            f"  [warn] sync umount {target} busy ({res.stderr.strip()}); retrying lazy",
            file=sys.stderr,
        )
        subprocess.run(["umount", "-l", str(target)], check=True)


def build_arm_test_bins(out_dir: Path) -> dict[str, Path]:
    """Compile ARMv7 Thumb-2 -nostdlib binaries with test-only -DOC_TEST_PINFILE."""
    out_dir.mkdir(parents=True, exist_ok=True)
    clang = shutil.which("clang")
    lld = os.environ.get("OC_LLD") or shutil.which("ld.lld")
    objcopy = shutil.which("llvm-objcopy")
    if not clang or not lld or not objcopy:
        raise RuntimeError(f"missing toolchain: clang={clang} lld={lld} objcopy={objcopy}")

    thumb_flags = [
        "--target=armv7-linux-gnueabi",
        "-march=armv7-a",
        "-mthumb",
        "-fomit-frame-pointer",
        "-mfloat-abi=soft",
        "-Oz",
        "-mllvm",
        "-enable-machine-outliner",
        "-fno-builtin",
        "-fno-pic",
        "-fvisibility=hidden",
        "-ffunction-sections",
        "-fdata-sections",
        "-ffreestanding",
        "-fno-stack-protector",
        "-fno-unwind-tables",
        "-fno-asynchronous-unwind-tables",
        "-ftrivial-auto-var-init=zero",
        "-nostdlib",
        "-static",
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
        "-DOC_TEST_PINFILE",
    ]
    link_flags = [
        f"--ld-path={lld}",
        "-Wl,-e,_start,--build-id=none,--gc-sections,--icf=all,-z,max-page-size=4096,--strip-all",
    ]
    core = ASSETS / "core"
    shared = [
        core / name
        for name in (
            "oc-hash.c",
            "oc-io.c",
            "oc-manifest.c",
            "oc-record.c",
            "oc-config.c",
            "oc-guard.c",
        )
    ]
    targets = {
        "api": [
            ASSETS / "api.c",
            *shared,
            core / "oc-root.c",
            core / "oc-access.c",
            core / "oc-txn.c",
            core / "oc-render.c",
            core / "oc-api.c",
            core / "oc-aa-ctl.c",
        ],
        "install": [
            ASSETS / "install.c",
            *shared,
            core / "oc-root.c",
            core / "oc-access.c",
            core / "oc-txn.c",
            core / "oc-render.c",
            core / "oc-compose.c",
        ],
        "boot-select": [
            ASSETS / "boot-select.c",
            *shared,
            core / "oc-plan.c",
            core / "oc-store.c",
            core / "oc-boot.c",
        ],
    }
    built: dict[str, Path] = {}
    for name, srcs in targets.items():
        dst = out_dir / name
        cmd = [clang, *thumb_flags, *link_flags, *(str(s) for s in srcs), "-o", str(dst)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if res.returncode != 0:
            raise RuntimeError(f"failed compiling ARM test {name}:\n{res.stdout}{res.stderr}")
        subprocess.run(
            [objcopy, "--remove-section=.comment", "--remove-section=.ARM.attributes", str(dst)],
            check=True,
        )
        dst.chmod(0o700)
        built[name] = dst
    return built


def part_a_unmodified_release(work: Path, release_dir: Path, busybox: Path) -> None:
    """Part A: Exercise 100% unmodified `make release` ARMv7 ELFs + exact tmpfs page counts."""
    print("=== Part A: Unmodified make release ARMv7 ELFs & Linux tmpfs footprint ===")
    version = (ASSETS / "VERSION").read_text().strip()
    usb_dir = release_dir / f"usb/open-connect-{version}-usb/open-connect"
    flush_bin = release_dir / "flush"
    ig_bin = release_dir / "ignition"

    # 1. Informational Linux tmpfs 4 KiB page measurements (no artificial byte caps).
    tmpfs_mnt = work / "tmpfs-footprint"
    mount_tmpfs(tmpfs_mnt, size="16M")
    try:
        # 1a. Full USB staged bundle on real tmpfs.
        staged_usb = tmpfs_mnt / "usb-bundle"
        shutil.copytree(usb_dir, staged_usb)
        usb_kb = int(run(["du", "-sk", str(staged_usb)]).stdout.split()[0])
        usb_pages = (usb_kb + 3) // 4
        print(f"  [tmpfs] USB staged bundle: {usb_kb} KiB ({usb_pages} 4KiB pages)")

        # 1b. Exact 8-file (+ files.sha256) Settings boot session (service.sh:234) on real tmpfs.
        settings_files = (
            "files.sha256",
            "service.sh",
            "console.sh",
            "VERSION",
            "api",
            "flush",
            "runtime.js",
            "dialog.js",
            "settings.js",
        )
        staged_set = tmpfs_mnt / "settings-session"
        staged_set.mkdir(mode=0o700)
        for nm in settings_files:
            shutil.copyfile(usb_dir / nm, staged_set / nm)
            (staged_set / nm).chmod(0o700 if nm in ("api", "flush") else 0o600)
        set_kb = int(run(["du", "-sk", str(staged_set)]).stdout.split()[0])
        set_pages = (set_kb + 3) // 4
        print(f"  [tmpfs] 8-file Settings session: {set_kb} KiB ({set_pages} 4KiB pages)")

        # 1c. Ignition observer staged on real tmpfs.
        staged_ig = tmpfs_mnt / "ignition-stage"
        staged_ig.mkdir(mode=0o700)
        shutil.copyfile(ig_bin, staged_ig / "ignition")
        (staged_ig / "ignition").chmod(0o700)
        ig_kb = int(run(["du", "-sk", str(staged_ig)]).stdout.split()[0])
        ig_pages = (ig_kb + 3) // 4
        print(f"  [tmpfs] ignition observer: {ig_kb} KiB ({ig_pages} 4KiB pages)")

        # 1d. Compiled ARMv7 ELF artifacts on real tmpfs.
        bins = (
            "boot-select",
            "api",
            "install",
            "flush",
            "ignition",
            "touch-disable.so",
            "carplay-touch.so",
            "carplay-dialog.so",
            "aa.so",
            "aa-nms.so",
            "aa-tcp.so",
            "usbmgr.so",
        )
        for name in bins:
            src = release_dir / name
            d = tmpfs_mnt / f"bin-{name}"
            d.mkdir(mode=0o700)
            dst = d / name
            shutil.copyfile(src, dst)
            sz = src.stat().st_size
            kb = int(run(["du", "-sk", str(dst)]).stdout.split()[0])
            print(f"  [tmpfs] {name}: {sz} B ({kb} KiB)")
    finally:
        umount_quiet(tmpfs_mnt)

    # 2. Unmodified ARMv7 `flush` SHA-256 parity and error codes.
    fdir = work / "flush-test"
    fdir.mkdir(mode=0o700)
    for label, payload in (
        ("empty", b""),
        ("one", b"x"),
        ("block64", b"A" * 64),
        ("big100k", os.urandom(102400)),
    ):
        p = fdir / label
        p.write_bytes(payload)
        for mode in ("h", "H"):
            r = run([str(flush_bin), mode, str(p)])
            want = sha(payload) if mode == "h" else f"{sha(payload)} *{p}"
            assert r.stdout.strip() == want, f"flush {mode} mismatch on {label}: {r.stdout!r}"
        run([str(flush_bin), "f", str(p)])
        run([str(flush_bin), "F", str(p)])
    run([str(flush_bin), "d", str(fdir)])
    r_enoent = run([str(flush_bin), "h", str(fdir / "missing")], check=False)
    assert r_enoent.returncode == 2, f"expected ENOENT=2, got {r_enoent.returncode}"
    r_einval_dir = run([str(flush_bin), "h", str(fdir)], check=False)
    assert r_einval_dir.returncode == 22, (
        f"expected EINVAL=22 on dir, got {r_einval_dir.returncode}"
    )
    r_einval_dev = run([str(flush_bin), "h", "/dev/null"], check=False)
    assert r_einval_dev.returncode == 22, (
        f"expected EINVAL=22 on /dev/null, got {r_einval_dev.returncode}"
    )
    link_dst = fdir / "hardlinked"
    run([str(flush_bin), "l", str(fdir / "one"), str(link_dst)])
    assert link_dst.stat().st_ino == (fdir / "one").stat().st_ino, "flush l did not hardlink"
    r_eexist = run([str(flush_bin), "l", str(fdir / "one"), str(link_dst)], check=False)
    assert r_eexist.returncode == 17, f"expected EEXIST=17 on flush l, got {r_eexist.returncode}"
    sym_path = fdir / "sym"
    sym_path.symlink_to(fdir / "one")
    r_eloop = run([str(flush_bin), "h", str(sym_path)], check=False)
    assert r_eloop.returncode == 40, f"expected ELOOP=40 on symlink, got {r_eloop.returncode}"
    print("  [ARMv7 flush] SHA-256 parity, fsync/link modes, ENOENT/EEXIST/EINVAL/ELOOP verified")

    # 3. Unmodified ARMv7 `api`, `install`, `boot-select gc`, and `ignition` inside a chroot.
    chroot = work / "chroot-a"
    chroot_tmp = chroot / "tmp"
    chroot.mkdir(mode=0o755)
    populate_busybox(chroot, busybox)
    mount_tmpfs(chroot_tmp, size="16M")
    try:
        for d in (
            chroot / "proc/self",
            chroot / "proc/sys/kernel/random",
            chroot / "sys/class/gpio/ACC_Sense",
            chroot / "dev",
            chroot / "jci",
            chroot / "tmp/open-connect/sessions/session-usb1",
            chroot / "tmp/mnt/data_persist/open-connect/snapshots",
            chroot / "tmp/mnt/data_persist/open-connect/packages",
            chroot / "tmp/mnt/data_persist/open-connect/composed",
        ):
            d.mkdir(parents=True, exist_ok=True)
        (chroot / "dev/urandom").write_bytes(os.urandom(4096))
        subprocess.run(["mknod", "-m", "666", str(chroot / "dev/null"), "c", "1", "3"], check=True)
        (chroot / "proc/uptime").write_text("42.00 10.00\n")
        (chroot / "proc/sys/kernel/random/boot_id").write_text(BOOT1 + "\n")
        (chroot / "proc/self/mounts").write_text(
            "rootfs / rootfs rw 0 0\n"
            "/dev/ffx01p1 / relfs ro,noatime 0 0\n"
            "/dev/mmcblk0p2 /tmp/mnt/data_persist relfs rw,noatime 0 0\n"
        )
        (chroot / "proc/mounts").symlink_to("self/mounts")
        (chroot / "jci/version.ini").write_text('JCI_SW_VER="WRONG_VER"\n')
        ram = chroot / "tmp/open-connect"
        sess = ram / "sessions/session-usb1"
        data = chroot / "tmp/mnt/data_persist/open-connect"
        for d in (
            ram,
            ram / "sessions",
            sess,
            data,
            data / "snapshots",
            data / "packages",
            data / "composed",
        ):
            d.chmod(0o700)
        for nm in ("api", "install", "boot-select", "ignition", "flush"):
            shutil.copyfile(release_dir / nm, sess / nm)
            (sess / nm).chmod(0o700)
        shutil.copyfile(usb_dir / "VERSION", sess / "VERSION")
        (sess / "VERSION").chmod(0o600)
        (sess / "token").write_text(TOKEN_USB + "\n")
        (sess / "token").chmod(0o600)
        (ram / "lock").write_bytes(b"")
        (ram / "lock").chmod(0o600)
        (ram / "usb-runtime").symlink_to("/tmp/open-connect/sessions/session-usb1")

        # 3a. Unmodified ARMv7 `api` HTTP framing + CORS + auth over real BusyBox `tcpsvd`.
        port = pick_port()
        srv = subprocess.Popen(
            [
                "chroot",
                str(chroot),
                "/bin/busybox",
                "tcpsvd",
                "127.0.0.1",
                str(port),
                "/tmp/open-connect/sessions/session-usb1/api",
                "/tmp/open-connect/sessions/session-usb1/token",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            wait_port(port, proc=srv)
            st, hdrs, _ = http_control(port, None, None, method="GET")
            assert st == 400, f"GET expected 400, got {st}"
            assert hdrs.get("access-control-allow-origin") == "*", hdrs

            st_bad, _, _ = http_control(port, "0" * 32, "-|status|session|-|-")
            assert st_bad == 403, f"wrong token expected 403, got {st_bad}"

            st_ok, _, raw = http_control(port, TOKEN_USB, "-|status|session|-|-")
            assert st_ok == 200, f"status|session expected 200, got {st_ok}: {raw}"
            obj = json.loads(raw)
            assert obj.get("ok") is True and obj.get("closed") is False, obj

            # Fail-closed firmware guard on unmodified ARMv7 `api` (`WRONG_VER` -> unsupported_firmware).
            st_fw, _, raw_fw = http_control(port, TOKEN_USB, "-|install|-|-|-")
            assert st_fw == 200, (st_fw, raw_fw)
            obj_fw = json.loads(raw_fw)
            assert obj_fw.get("ok") is False and obj_fw.get("error") == "unsupported_firmware", (
                obj_fw
            )
            # Unmodified `install` refuses unsigned session with exact token.
            r_inst = chroot_run(
                chroot,
                [
                    "/tmp/open-connect/sessions/session-usb1/install",
                    "/tmp/open-connect/sessions/session-usb1",
                ],
            )
            assert (
                r_inst.returncode == 1 and r_inst.stdout.strip() == "incomplete_maintenance_bundle"
            ), (r_inst.returncode, r_inst.stdout, r_inst.stderr)
            # Manifest-valid session without OEM files -> unmodified `install` fails with exact
            # `unsupported_original` from real ARMv7 SHA-256 stock dependency verification.
            sess_fw = ram / "sessions/session-usbfw"
            shutil.copytree(usb_dir, sess_fw)
            sess_fw.chmod(0o700)
            for exe in ("api", "install", "boot-select", "ignition", "flush"):
                (sess_fw / exe).chmod(0o700)
            data_bak = chroot / "tmp/mnt/data_persist/.oc-bak"
            data.rename(data_bak)
            ver_path = chroot / "jci/version.ini"
            orig_ver = ver_path.read_text()
            try:
                # WRONG_VER fails closed in unmodified `install` with unsupported_firmware + oc_diag.
                r_inst_fw = chroot_run(
                    chroot,
                    [
                        "/tmp/open-connect/sessions/session-usbfw/install",
                        "/tmp/open-connect/sessions/session-usbfw",
                    ],
                )
                fw_lines = r_inst_fw.stdout.splitlines()
                assert (
                    r_inst_fw.returncode == 1
                    and len(fw_lines) >= 2
                    and fw_lines[0] == "unsupported_firmware"
                    and fw_lines[1].startswith(
                        "DIAG|firmware_guard|/jci/version.ini|version_mismatch|"
                    )
                ), (r_inst_fw.returncode, r_inst_fw.stdout, r_inst_fw.stderr)

                # With valid NA version.ini, unmodified `install` proceeds to stock dependency SHA-256 checks.
                ver_path.write_text(
                    'JCI_SW_VER="MAZ_CMU-150_74.00.324"\n'
                    'JCI_SW_VER_PATCH="A"\n'
                    'JCI_SW_FLAVOR="cmu150_NA"\n'
                )
                r_inst2 = chroot_run(
                    chroot,
                    [
                        "/tmp/open-connect/sessions/session-usbfw/install",
                        "/tmp/open-connect/sessions/session-usbfw",
                    ],
                )
            finally:
                ver_path.write_text(orig_ver)
                data_bak.rename(data)
            inst2_lines = r_inst2.stdout.splitlines()
            assert (
                r_inst2.returncode == 1
                and len(inst2_lines) >= 2
                and inst2_lines[0] == "unsupported_original"
                and inst2_lines[1].startswith("DIAG|stock_dependencies|/jci/sm/sm.conf|missing|")
            ), (r_inst2.returncode, r_inst2.stdout, r_inst2.stderr)
            print(
                "  [ARMv7 api+tcpsvd] 400 GET+CORS, 403 bad token, 200 status|session, exact fail-closed guards verified"
            )
        finally:
            stop_proc(srv)

        # 3b. Unmodified ARMv7 `boot-select gc` prunes unpinned snapshots & `.prune-<id>` tombstones.
        def make_snap_dir(label: str, *, tombstone: bool = False) -> tuple[str, Path]:
            files = {
                "autostart": f"#!/bin/sh\n# {label}\n".encode(),
                "config": f"OC2\npackage={'3' * 64}\ntouch=1\nwarning=1\nbase=0\nnvram=disable\nmetadata=755:0:0\n".encode(),
                "dependencies": b"",
            }
            mf = "".join(f"{sha(v)}  {k}\n" for k, v in sorted(files.items()))
            sid = sha(mf.encode())
            d = data / "snapshots" / (f".prune-{sid}" if tombstone else sid)
            d.mkdir(mode=0o700)
            for k, v in files.items():
                (d / k).write_bytes(v)
                (d / k).chmod(0o600)
            (d / "files.sha256").write_text(mf)
            (d / "files.sha256").chmod(0o600)
            return sid, d

        keep_snap, keep_dir = make_snap_dir("keep")
        _, tomb_dir = make_snap_dir("tomb", tombstone=True)
        _, orphan0 = make_snap_dir("orphan-0")
        _, orphan1 = make_snap_dir("orphan-1")
        (data / "record").write_text(
            f"OC1|active|{'a' * 32}|{'3' * 64}|{keep_snap}|{keep_snap}|-|-|-|3|-|-|installed\n"
        )
        (data / "record").chmod(0o600)
        r_gc = chroot_run(
            chroot, ["/tmp/open-connect/sessions/session-usb1/boot-select", "gc", "/"]
        )
        assert r_gc.returncode == 0, r_gc.stdout + r_gc.stderr
        assert keep_dir.is_dir()
        assert not orphan0.exists()
        assert not orphan1.exists()
        assert not tomb_dir.exists()
        print("  [ARMv7 boot-select gc] real ARMv7 tombstone & unpinned snapshot pruning verified")

        # 3c. Unmodified Thumb-2 `ignition` detects sustained ACC_Sense 1->0 (3 samples),
        #     writes rec[10]=BOOT1, clears rec[10] back to "-" on QuickStart ACC=1, and exits 0
        #     cleanly when boot-id is unlinked!
        (data / "record").write_text(
            f"OC1|active|{'a' * 32}|{'3' * 64}|{keep_snap}|{keep_snap}|-|-|-|3|-|{BOOT1}|installed\n"
        )
        (data / "record").chmod(0o600)
        (chroot / "sys/class/gpio/ACC_Sense/value").write_text("1\n")
        (ram / "boot-id").symlink_to(BOOT1)
        ig_proc = subprocess.Popen(
            [
                "chroot",
                str(chroot),
                "/tmp/open-connect/sessions/session-usb1/ignition",
                BOOT1,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            lock_path = ram / "ignition.lock"
            lock_deadline = time.monotonic() + 5.0
            locked = False
            while time.monotonic() < lock_deadline:
                assert ig_proc.poll() is None, f"ignition exited early ({ig_proc.returncode})"
                if lock_path.exists():
                    with lock_path.open("r+b") as lf:
                        try:
                            fcntl.flock(lf.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                        except BlockingIOError:
                            locked = True
                            break
                        else:
                            fcntl.flock(lf.fileno(), fcntl.LOCK_UN)
                time.sleep(0.05)
            assert locked and ig_proc.poll() is None, "ignition did not acquire ignition.lock"
            # Single-instance guard: second ignition observer exits 0 immediately while first holds lock.
            r_dup_ig = chroot_run(
                chroot, ["/tmp/open-connect/sessions/session-usb1/ignition", BOOT1]
            )
            assert r_dup_ig.returncode == 0, f"duplicate ignition exited {r_dup_ig.returncode}"
            time.sleep(1.2)
            assert ig_proc.poll() is None, "ignition exited prematurely while ACC=1"
            rec_mid = (data / "record").read_text().strip().split("|")
            assert rec_mid[10] == "-", f"rec[10] changed while ACC=1: {rec_mid}"
            (chroot / "sys/class/gpio/ACC_Sense/value").write_text("0\n")
            deadline = time.monotonic() + 8.0
            while time.monotonic() < deadline:
                if (data / "record").read_text().strip().split("|")[10] == BOOT1:
                    break
                time.sleep(0.2)
            rec_after = (data / "record").read_text().strip().split("|")
            assert rec_after[10] == BOOT1, f"expected rec[10]={BOOT1}, got {rec_after}"
            # QuickStart resume: ACC=1 clears rec[10] back to "-".
            (chroot / "sys/class/gpio/ACC_Sense/value").write_text("1\n")
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                if (data / "record").read_text().strip().split("|")[10] == "-":
                    break
                time.sleep(0.2)
            assert (data / "record").read_text().strip().split("|")[10] == "-"
            (ram / "boot-id").unlink()
            ig_proc.wait(timeout=5)
            assert ig_proc.returncode == 0, f"ignition exited {ig_proc.returncode}"
            # Fail-closed failure modes: mismatched boot-id arg and invalid ACC_Sense value exit 1.
            (ram / "boot-id").symlink_to(BOOT1)
            r_bad_boot = chroot_run(
                chroot, ["/tmp/open-connect/sessions/session-usb1/ignition", BOOT2]
            )
            assert r_bad_boot.returncode == 1, r_bad_boot.returncode
            (chroot / "sys/class/gpio/ACC_Sense/value").write_text("2\n")
            r_bad_acc = chroot_run(
                chroot, ["/tmp/open-connect/sessions/session-usb1/ignition", BOOT1]
            )
            assert r_bad_acc.returncode == 1, r_bad_acc.returncode
            (ram / "boot-id").unlink()
            print(
                "  [ARMv7 ignition] Thumb-2 ACC_Sense 1->0->1, single-instance lock & fail-closed guards verified"
            )
        finally:
            stop_proc(ig_proc)
    finally:
        umount_quiet(chroot_tmp)


def part_b_full_lifecycle(
    work: Path, release_dir: Path, test_bins: dict[str, Path], busybox: Path
) -> None:
    """Part B: Full end-to-end synthetic CMU lifecycle on REAL ARMv7 -nostdlib svc 0 ELFs."""
    print("=== Part B: Full End-to-End ARMv7 Synthetic CMU Lifecycle ===")
    chroot = work / "chroot-b"
    chroot_tmp = chroot / "tmp"
    chroot.mkdir(mode=0o755)
    populate_busybox(chroot, busybox)
    mount_tmpfs(chroot_tmp, size="32M")

    try:
        ram = chroot / "tmp/open-connect"
        usb_sess = ram / "sessions/session-usb100"
        data_parent = chroot / "tmp/mnt/data_persist"
        data = data_parent / "open-connect"
        for d in (
            ram,
            usb_sess,
            data_parent,
            chroot / "proc/self",
            chroot / "proc/sys/kernel/random",
            chroot / "sys/class/gpio/ACC_Sense",
            chroot / "sys/class/nvram/nv-config/keys",
            chroot / "sys/devices/virtual/block/ffx01/queue",
            chroot / "dev",
            chroot / "etc/ssh",
            chroot / "jci/sm",
            chroot / "jci/scripts",
            chroot / "jci/mmui/uia",
            chroot / "jci/gui/apps/system/js",
            chroot / "jci/gui/apps/syssettings/js",
            chroot / "jci/gui/framework/js",
            chroot / "jci/gui/common/js",
            chroot / "jci/lib",
            chroot / "jci/vbs/modules",
            chroot / "jci/devicemanager",
            chroot / "jci/lvds",
            chroot / "jci/vui/plugins",
            chroot / "jci/devices",
            chroot / "jci/carplay",
            chroot / "jci/nms",
            chroot / "jci/bds",
            chroot / "lib/firmware/ti-connectivity",
            chroot / "config/common/log",
        ):
            d.mkdir(parents=True, exist_ok=True)
        for d in (ram, ram / "sessions", usb_sess):
            d.chmod(0o700)

        (chroot / "dev/urandom").write_bytes(os.urandom(8192))
        subprocess.run(["mknod", "-m", "666", str(chroot / "dev/null"), "c", "1", "3"], check=True)
        (chroot / "proc/uptime").write_text("120.50 10.00\n")
        (chroot / "proc/sys/kernel/random/boot_id").write_text(BOOT1 + "\n")
        (chroot / "proc/self/mounts").write_text(
            "rootfs / rootfs rw 0 0\n"
            "/dev/ffx01p1 / relfs ro,noatime 0 0\n"
            "/dev/mmcblk0p2 /tmp/mnt/data_persist relfs rw,noatime 0 0\n"
        )
        (chroot / "proc/mounts").symlink_to("self/mounts")
        (chroot / "sys/class/gpio/ACC_Sense/value").write_text("1\n")
        (chroot / "sys/devices/virtual/block/ffx01/dev").write_text("253:16\n")
        (chroot / "sys/devices/virtual/block/ffx01/queue/read_ahead_kb").write_text("128\n")
        (chroot / "sys/devices/virtual/block/ffx01/queue/read_ahead_kb").chmod(0o644)
        for ctl in ("add", "remove", "commit"):
            (chroot / "sys/class/nvram/nv-config" / ctl).write_text("")
        (chroot / "jci/version.ini").write_text(
            'JCI_SW_VER="MAZ_CMU-150_74.00.324"\nJCI_SW_VER_PATCH="A"\nJCI_SW_FLAVOR="cmu150_NA"\n'
        )
        (ram / "lock").write_bytes(b"")
        (ram / "lock").chmod(0o600)
        (ram / "usb-runtime").symlink_to("/tmp/open-connect/sessions/session-usb100")

        autostart_bytes = (
            b"#!/bin/sh\n"
            b"if true; then\n"
            b"        echo $MESSAGE_NORMALMODE\n"
            b"                sleep 1\n"
            b"                $(/jci/scripts/get_board_type.sh)\n"
            b"fi\n"
        )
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
        vui_path_blob = (release_dir / "vui-path.bin").read_bytes()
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
        wl_fw_bytes = b"\xaa" * 262144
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
        start_wifi_exp = (
            b"#!/bin/sh\n"
            b"insmod /lib/modules/3.0.35/kernel/drivers/net/wireless/wl12xx/wl12xx.ko ap_ch_is_dominant=1\n"
            b"ifconfig wlan0 up\n"
            b"insmod /lib/modules/3.0.35/kernel/net/ipv4/netfilter/iptable_mangle.ko 2>/dev/null || :\n"
            b"insmod /lib/modules/3.0.35/kernel/net/netfilter/xt_DSCP.ko 2>/dev/null || :\n"
            b"/usr/sbin/iptables -t mangle -A POSTROUTING -o wlan0 -j DSCP --set-dscp-class EF 2>/dev/null || :\n"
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
            "root/device-manager.so": ("jci/devicemanager/libdevicemanager.so", b"devmgr\n", 0o755),
            "root/rungetty": ("usr/bin/rungetty", b"rungetty\n", 0o755),
            "root/sshd": ("usr/sbin/sshd", b"#!/bin/sh\nexit 0\n", 0o755),
            "root/ssh-keygen": (
                "usr/bin/ssh-keygen",
                b'#!/bin/sh\necho "2048 aa:bb:cc:dd:ee:ff:00:11:22:33:44:55:66:77:88:99 test (RSA)"\n',
                0o755,
            ),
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
            p = chroot / rel
            p.write_bytes(content)
            p.chmod(mode)
            pin_lines.append(f"{pin_key}={sha(content)}\n")
        (chroot / "config-mfg").mkdir(parents=True, exist_ok=True)
        (chroot / "config-mfg/passwd").write_text("cmu:x:0:0:CMU:/home/cmu:/bin/sh\n")
        (chroot / "config-mfg/passwd").chmod(0o644)
        (chroot / "etc/passwd").symlink_to("/config-mfg/passwd")
        (chroot / "etc/ssh/sshd_config").write_text(
            "Port 36000\n"
            "AuthorizedKeysFile /config-mfg/authorized_keys /owner/keys.%u\n"
            "PasswordAuthentication no\n"
        )
        (chroot / "etc/ssh/sshd_config").chmod(0o644)
        pin_lines.append(f"originals/mmui.xml={sha(mmui_xml)}\n")
        pin_lines.append(f"composed/vui.so={sha(bytes(vui_expected))}\n")
        pin_lines.append(f"composed/blmjcicarplay.so={sha(bytes(cp_so_exp))}\n")
        pin_lines.append(f"composed/wl128x-fw-4-sr.bin={sha(bytes(wl_fw_exp))}\n")
        pin_lines.append(f"composed/ap_profiles.xml={sha(ap_xml_exp)}\n")
        pin_lines.append(f"composed/start_wifi.sh={sha(start_wifi_exp)}\n")
        pin_lines.append(f"composed/BdsConfiguration.xml={sha(bds_xml_exp)}\n")
        pin_lines.append(f"composed/jci-fw.sh={sha(jci_fw_exp)}\n")
        (chroot / "etc/oc-test-pins").write_text("".join(pin_lines))
        (chroot / "etc/oc-test-pins").chmod(0o644)
        orig_runlogin_ino = (chroot / "usr/bin/runlogin").stat().st_ino

        # Populate synthetic /jci/vui/plugins/* matching ui-modules.tsv so base=1 Wave C
        # (ui-profile.awk, oc_ui_stage, 5-arg ARM SYS_linkat oc_ui_alias) executes end-to-end.
        ui_mod_lines = []
        for raw_line in (ASSETS / "ui-modules.tsv").read_text().splitlines():
            if raw_line.startswith("vui\t"):
                parts = raw_line.split("\t")
                plug_bytes = f"synthetic {parts[1]}\n".encode()
                plug_path = chroot / "jci/vui/plugins" / parts[1]
                plug_path.write_bytes(plug_bytes)
                plug_path.chmod(0o644)
                parts[3] = sha(plug_bytes)
                ui_mod_lines.append("\t".join(parts))
            else:
                ui_mod_lines.append(raw_line)
        synth_ui_modules = ("\n".join(ui_mod_lines) + "\n").encode()

        # Populate USB session from real release bundle, swapping in ARMv7 OC_TEST_PINFILE binaries.
        version = (ASSETS / "VERSION").read_text().strip()
        usb_src = release_dir / f"usb/open-connect-{version}-usb/open-connect"
        for p in usb_src.iterdir():
            if p.name == "files.sha256":
                continue
            dst = usb_sess / p.name
            if p.name in test_bins:
                shutil.copyfile(test_bins[p.name], dst)
                dst.chmod(0o700)
            elif p.name == "ui-modules.tsv":
                dst.write_bytes(synth_ui_modules)
                dst.chmod(0o600)
            else:
                shutil.copyfile(p, dst)
                dst.chmod(0o700 if p.name in ("flush", "ignition") else 0o600)
        mf = "".join(f"{sha(p.read_bytes())}  {p.name}\n" for p in sorted(usb_sess.iterdir()))
        (usb_sess / "files.sha256").write_text(mf)
        (usb_sess / "files.sha256").chmod(0o600)
        (usb_sess / "token").write_text(TOKEN_USB + "\n")
        (usb_sess / "token").chmod(0o600)

        # B1. Cold USB install over real HTTP `tcpsvd` -> ARMv7 `api` -> ARMv7 `install`.
        usb_port = pick_port()
        usb_srv = subprocess.Popen(
            [
                "chroot",
                str(chroot),
                "/bin/busybox",
                "tcpsvd",
                "127.0.0.1",
                str(usb_port),
                "/tmp/open-connect/sessions/session-usb100/api",
                "/tmp/open-connect/sessions/session-usb100/token",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            wait_port(usb_port, proc=usb_srv)
            st, _, raw = http_control(usb_port, TOKEN_USB, "-|install|-|-|-")
            assert st == 200, (st, raw)
            res = json.loads(raw)
            assert res.get("ok") is True and res.get("installed") is True, res
            assert res["touch"] == 1 and res["warning"] == 1 and res["base"] == 0, res
            assert res["carplayAutoshow"] == 0, res
            rec = (data / "record").read_text().strip().split("|")
            assert rec[1] == "active" and rec[9] == "3" and rec[12] == "installed", rec
            assert "open-connect-boot-select" in (chroot / "usr/bin/autostart").read_text()
            assert (chroot / "usr/bin/open-connect-boot-select").is_file()
            assert (
                chroot / "sys/class/nvram/nv-config/keys/lvds_speed_restriction"
            ).read_text().strip() == "disable"
            assert (
                "/dev/ffx01p1 / relfs ro,noatime 0 0" in (chroot / "proc/self/mounts").read_text()
            )
            pkg1, snap1 = rec[3], rec[5]
            print(f"  [B1] Cold ARMv7 USB install OK (pkg={pkg1[:8]}, snap={snap1[:8]})")
        finally:
            stop_proc(usb_srv)

        # B2. Simulated Boot #1: fresh tmpfs -> ARMv7 `/usr/bin/open-connect-boot-select select /`.
        for child in list(ram.iterdir()):
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child)
            else:
                child.unlink()
        (chroot / "proc/sys/kernel/random/boot_id").write_text(BOOT2 + "\n")
        (chroot / "dev/urandom").write_bytes(os.urandom(8192))
        r_bs = chroot_run(chroot, ["/usr/bin/open-connect-boot-select", "select"])
        assert r_bs.returncode == 0, (
            f"boot-select failed ({r_bs.returncode}): {r_bs.stdout}{r_bs.stderr}"
        )
        assert (ram / "selected").read_text().strip() == snap1
        assert (ram / "feature/index.html").is_file()
        assert (ram / "feature/sm.conf").is_file()
        assert (ram / "feature/carplay-touch.so").is_file()
        assert ((ram / "feature/carplay-touch.so").stat().st_mode & 0o777) == 0o755
        assert (ram / "feature/warning.on").is_file()
        assert (ram / "feature/carplay-dialog.so").is_file()
        assert ((ram / "feature/carplay-dialog.so").stat().st_mode & 0o777) == 0o755
        assert (
            "/tmp/open-connect/feature/carplay-dialog.so" in (ram / "feature/sm.conf").read_text()
        )
        assert (ram / "feature/aa.so").is_file()
        assert ((ram / "feature/aa.so").stat().st_mode & 0o777) == 0o755
        assert (ram / "feature/aa-touch.on").is_file()
        assert not (ram / "feature/aa-wireless.on").exists()
        assert not (ram / "feature/hud-nav.on").exists()
        assert not (ram / "feature/cp-unlimited-ui.on").exists()
        assert not (ram / "feature/aa-nms.so").exists()
        assert not (ram / "feature/aa-tcp.so").exists()
        assert not (ram / "feature/aap_service").exists()
        assert not (ram / "feature/usbmgr.so").exists()
        assert not (ram / "feature/prefer-wireless-cp.on").exists()
        assert not (ram / "feature/prefer-wireless-aa.on").exists()
        assert not (ram / "feature/wireless.on").exists()
        assert (ram / "feature/wireless.sh").is_file()
        assert (ram / "feature/wireless-device.awk").is_file()
        assert (ram / "feature/boot-id").is_file()
        assert (ram / "feature/wireless-applied").read_text() == "0\n"
        assert 'name="open_connect_wireless"' in (ram / "feature/sm.conf").read_text()
        assert "/tmp/open-connect/feature/aa.so" in (ram / "feature/sm.conf").read_text()
        assert (ram / "feature/carplayd").is_file()
        assert ((ram / "feature/carplayd").stat().st_mode & 0o777) == 0o700
        assert (
            "LD_PRELOAD=/tmp/open-connect/feature/carplay-touch.so"
            in (ram / "feature/carplayd").read_text()
        )
        assert (ram / "ignition/ignition").is_file()
        rec_b1 = (data / "record").read_text().strip().split("|")
        assert rec_b1[9] == "2", f"expected budget 3->2, got {rec_b1[9]}"
        print(
            "  [B2] Boot #1 ARMv7 open-connect-boot-select select OK (budget 3->2, feature+ignition staged)"
        )

        # B3. Live Settings HTTP `/control` on 127.0.0.1 -> ARMv7 `api` (8-file Settings session!).
        set_sess = ram / "sessions/session-set100"
        set_sess.mkdir(parents=True, mode=0o700)
        (ram / "sessions").chmod(0o700)
        for nm in (
            "files.sha256",
            "service.sh",
            "console.sh",
            "VERSION",
            "api",
            "flush",
            "runtime.js",
            "dialog.js",
            "settings.js",
        ):
            shutil.copyfile(data / "packages" / pkg1 / nm, set_sess / nm)
            (set_sess / nm).chmod(0o700 if nm in ("api", "flush") else 0o600)
        (set_sess / "token").write_text(TOKEN_SET + "\n")
        (set_sess / "token").chmod(0o600)
        (ram / "runtime").symlink_to("/tmp/open-connect/sessions/session-set100")

        set_port = pick_port()
        set_srv = subprocess.Popen(
            [
                "chroot",
                str(chroot),
                "/bin/busybox",
                "tcpsvd",
                "127.0.0.1",
                str(set_port),
                "/tmp/open-connect/sessions/session-set100/api",
                "/tmp/open-connect/sessions/session-set100/token",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            wait_port(set_port, proc=set_srv)
            # Boot-completion protocol: status|completion -> dismiss|- -> full status|- & status|media.
            st, _, raw = http_control(set_port, TOKEN_SET, "-|status|completion|-|-")
            r_comp = json.loads(raw)
            assert (
                st == 200
                and r_comp["ok"] is True
                and r_comp["completionReady"] is True
                and r_comp["notice"] == "installed"
            ), r_comp
            (chroot / "dev/urandom").write_bytes(os.urandom(8192))
            st, _, raw = http_control(set_port, TOKEN_SET, f"{snap1}|dismiss|-|-|-")
            assert st == 200 and json.loads(raw) == {"ok": True}, (st, raw)
            st, _, raw = http_control(set_port, TOKEN_SET, "-|status|session|-|-")
            r_sess = json.loads(raw)
            assert st == 200 and r_sess["ok"] is True and r_sess["closed"] is False, r_sess
            st, _, raw = http_control(set_port, TOKEN_SET, "-|status|completion|-|-")
            r_comp2 = json.loads(raw)
            assert (
                st == 200
                and r_comp2["ok"] is True
                and r_comp2["completionReady"] is False
                and r_comp2["notice"] == "-"
            ), r_comp2
            st, _, raw = http_control(set_port, TOKEN_SET, "-|status|-|-|-")
            r_full = json.loads(raw)
            assert st == 200 and r_full["ok"] is True and r_full["conflict"] is False, r_full
            st, _, raw = http_control(set_port, TOKEN_SET, "-|status|media|-|-")
            r_med = json.loads(raw)
            assert st == 200 and r_med["ok"] is True and r_med["media"] is None, r_med

            st, _, raw = http_control(set_port, TOKEN_SET, "-|status|settings|-|-")
            assert st == 200 and json.loads(raw)["ok"] is True, (st, raw)
            rev = json.loads(raw)["revision"]
            assert rev == snap1

            # Fast path: touch 1 -> 0 -> 1
            (chroot / "dev/urandom").write_bytes(os.urandom(8192))
            st, _, raw = http_control(set_port, TOKEN_SET, f"{rev}|set|touch|1|0")
            r_t0 = json.loads(raw)
            assert st == 200 and r_t0["ok"] is True and r_t0["touch"] == 0, r_t0
            assert not (chroot / "sys/class/nvram/nv-config/keys/lvds_speed_restriction").exists()
            rev = r_t0["revision"]

            (chroot / "dev/urandom").write_bytes(os.urandom(8192))
            st, _, raw = http_control(set_port, TOKEN_SET, f"{rev}|set|touch|0|1")
            r_t1 = json.loads(raw)
            assert st == 200 and r_t1["ok"] is True and r_t1["touch"] == 1, r_t1
            assert (
                chroot / "sys/class/nvram/nv-config/keys/lvds_speed_restriction"
            ).read_text().strip() == "disable"
            rev = r_t1["revision"]

            # Fast path: carplay-autoshow 0 -> 1
            (chroot / "dev/urandom").write_bytes(os.urandom(8192))
            st, _, raw = http_control(set_port, TOKEN_SET, f"{rev}|set|carplay-autoshow|0|1")
            r_cp = json.loads(raw)
            assert st == 200 and r_cp["ok"] is True and r_cp["carplayAutoshow"] == 1, r_cp
            rev = r_cp["revision"]

            # Fast paths: #216 source-order 0 -> 1, #213 menu-loop 0 -> 1 & hold-scroll 0 -> 1
            (chroot / "dev/urandom").write_bytes(os.urandom(8192))
            st, _, raw = http_control(set_port, TOKEN_SET, f"{rev}|set|source-order|0|1")
            r_so = json.loads(raw)
            assert st == 200 and r_so["ok"] is True and r_so["sourceOrder"] == 1, r_so
            rev = r_so["revision"]

            (chroot / "dev/urandom").write_bytes(os.urandom(8192))
            st, _, raw = http_control(set_port, TOKEN_SET, f"{rev}|set|menu-loop|0|1")
            r_ml = json.loads(raw)
            assert st == 200 and r_ml["ok"] is True and r_ml["menuLoop"] == 1, r_ml
            rev = r_ml["revision"]

            (chroot / "dev/urandom").write_bytes(os.urandom(8192))
            st, _, raw = http_control(set_port, TOKEN_SET, f"{rev}|set|hold-scroll|0|1")
            r_hs = json.loads(raw)
            assert st == 200 and r_hs["ok"] is True and r_hs["holdScroll"] == 1, r_hs
            rev = r_hs["revision"]
            idx_on = (data / "snapshots" / rev / "index.html").read_text()
            assert "reorderSources" in idx_on and "wrapList" in idx_on and "installNav" in idx_on

            # #130 USB export|prefs + #214 multi-USB guard + no-op & multi-toggle import|prefs
            usb_vol = chroot / "tmp/mnt/sda1"
            usb_vol2 = chroot / "tmp/mnt/sdb1"
            usb_vol.mkdir(parents=True, exist_ok=True)
            base_mounts = (chroot / "proc/self/mounts").read_text()
            vfat_sda = "/dev/sda1 /tmp/mnt/sda1 vfat ro,noatime 0 0\n"
            vfat_sdb = "/dev/sdb1 /tmp/mnt/sdb1 vfat ro,noatime 0 0\n"
            (chroot / "proc/self/mounts").write_text(base_mounts + vfat_sda)
            try:
                # Export on RO vfat -> remounts rw->write->fsync->ro and writes canonical OCPREFS1
                st, _, raw = http_control(set_port, TOKEN_SET, f"{rev}|export|prefs|-|-")
                r_ex = json.loads(raw)
                assert st == 200 and r_ex["ok"] is True and r_ex["revision"] == rev, r_ex
                assert vfat_sda.strip() in (chroot / "proc/self/mounts").read_text()
                exported = (usb_vol / "open-connect.prefs").read_text()
                assert exported.startswith("OCPREFS1\n"), exported
                assert "source-order=1\n" in exported and "menu-loop=1\n" in exported
                assert "hold-scroll=1\n" in exported and "uart=" not in exported

                # #214 multi-USB guard: export refuses multiple_usb_volumes; import refuses
                # multiple_preferences_files when both volumes carry open-connect.prefs.
                usb_vol2.mkdir(parents=True, exist_ok=True)
                (chroot / "proc/self/mounts").write_text(base_mounts + vfat_sda + vfat_sdb)
                st, _, raw = http_control(set_port, TOKEN_SET, f"{rev}|export|prefs|-|-")
                r_mu = json.loads(raw)
                assert (
                    st == 200 and r_mu["ok"] is False and r_mu["error"] == "multiple_usb_volumes"
                ), r_mu
                (usb_vol2 / "open-connect.prefs").write_text("OCPREFS1\nbase=1\n")
                try:
                    st, _, raw = http_control(set_port, TOKEN_SET, f"{rev}|import|prefs|-|-")
                    r_mp = json.loads(raw)
                    assert (
                        st == 200
                        and r_mp["ok"] is False
                        and r_mp["error"] == "multiple_preferences_files"
                    ), r_mp
                finally:
                    (usb_vol2 / "open-connect.prefs").unlink()
                (chroot / "proc/self/mounts").write_text(base_mounts + vfat_sda)
                usb_vol2.rmdir()

                # No-op import preserves exact revision without creating a transaction
                st, _, raw = http_control(set_port, TOKEN_SET, f"{rev}|import|prefs|-|-")
                r_noop = json.loads(raw)
                assert st == 200 and r_noop["ok"] is True and r_noop["revision"] == rev, r_noop

                # Multi-toggle import flips source-order, menu-loop, hold-scroll back to 0 atomically
                (usb_vol / "open-connect.prefs").write_text(
                    "OCPREFS1\n# restore defaults\nsource-order=0\nmenu-loop=0\nhold-scroll=0\n"
                )
                (chroot / "dev/urandom").write_bytes(os.urandom(8192))
                st, _, raw = http_control(set_port, TOKEN_SET, f"{rev}|import|prefs|-|-")
                r_imp = json.loads(raw)
                assert st == 200 and r_imp["ok"] is True and r_imp["revision"] != rev, r_imp
                assert (
                    r_imp["sourceOrder"] == 0
                    and r_imp["menuLoop"] == 0
                    and r_imp["holdScroll"] == 0
                ), r_imp
                rev = r_imp["revision"]
                idx_off = (data / "snapshots" / rev / "index.html").read_text()
                assert "reorderSources" not in idx_off and "wrapList" not in idx_off

                # SSH key import|- + set|ssh|0|1 -> 1|0 + set|wireless|0|1 -> 1|0 on real ARMv7
                (usb_vol / "open-connect.pub").write_text(
                    "ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABAQTestKeyDataForArmQemu test@host\n"
                )
                try:
                    (chroot / "dev/urandom").write_bytes(os.urandom(8192))
                    st, _, raw = http_control(set_port, TOKEN_SET, f"{rev}|import|-|-|-")
                    r_key = json.loads(raw)
                    assert (
                        st == 200
                        and r_key["ok"] is True
                        and len(r_key["key"]) == 64
                        and r_key["fingerprint"]
                        == "aa:bb:cc:dd:ee:ff:00:11:22:33:44:55:66:77:88:99"
                    ), r_key
                    rev = r_key["revision"]
                finally:
                    (usb_vol / "open-connect.pub").unlink()

                (chroot / "dev/urandom").write_bytes(os.urandom(8192))
                st, _, raw = http_control(set_port, TOKEN_SET, f"{rev}|set|ssh|0|1")
                r_s1 = json.loads(raw)
                assert st == 200 and r_s1["ok"] is True and r_s1["ssh"] == 1, r_s1
                assert (
                    "/data_persist/open-connect/keys/"
                    in (chroot / "etc/ssh/sshd_config").read_text()
                )
                rev = r_s1["revision"]

                (chroot / "dev/urandom").write_bytes(os.urandom(8192))
                st, _, raw = http_control(set_port, TOKEN_SET, f"{rev}|set|ssh|1|0")
                r_s0 = json.loads(raw)
                assert st == 200 and r_s0["ok"] is True and r_s0["ssh"] == 0, r_s0
                rev = r_s0["revision"]

                (chroot / "dev/urandom").write_bytes(os.urandom(8192))
                st, _, raw = http_control(set_port, TOKEN_SET, f"{rev}|set|wireless|0|1")
                r_w1 = json.loads(raw)
                assert st == 200 and r_w1["ok"] is True and r_w1["wireless"] == 1, r_w1
                rev = r_w1["revision"]
                (chroot / "dev/urandom").write_bytes(os.urandom(8192))
                st, _, raw = http_control(set_port, TOKEN_SET, f"{rev}|set|wireless|1|0")
                r_w0 = json.loads(raw)
                assert st == 200 and r_w0["ok"] is True and r_w0["wireless"] == 0, r_w0
                rev = r_w0["revision"]
            finally:
                if (usb_vol / "open-connect.prefs").exists():
                    (usb_vol / "open-connect.prefs").unlink()
                if usb_vol2.exists():
                    usb_vol2.rmdir()
                (chroot / "proc/self/mounts").write_text(base_mounts)

            # #185 ARMv7 SYS_flock startup race: missing runtime symlink + held lock -> "busy",
            # unlocked -> "session_replaced".
            rt_link = ram / "runtime"
            rt_target = os.readlink(rt_link)
            rt_link.unlink()
            try:
                with (ram / "lock").open("r+b") as lf:
                    fcntl.flock(lf.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    try:
                        st, _, raw = http_control(set_port, TOKEN_SET, "-|status|settings|-|-")
                        r_busy = json.loads(raw)
                        assert st == 200 and r_busy["ok"] is False and r_busy["error"] == "busy", (
                            r_busy
                        )
                    finally:
                        fcntl.flock(lf.fileno(), fcntl.LOCK_UN)
                st, _, raw = http_control(set_port, TOKEN_SET, "-|status|settings|-|-")
                r_rep = json.loads(raw)
                assert (
                    st == 200 and r_rep["ok"] is False and r_rep["error"] == "session_replaced"
                ), r_rep
            finally:
                rt_link.symlink_to(rt_target)

            # Root-publish path: uart 0 -> 1 -> 0 (verifying hardlink hold & stock inode preserved!)
            (chroot / "dev/urandom").write_bytes(os.urandom(8192))
            st, _, raw = http_control(set_port, TOKEN_SET, f"{rev}|set|uart|0|1")
            r_u1 = json.loads(raw)
            assert st == 200 and r_u1["ok"] is True and r_u1["uart"] == 1, r_u1
            assert (chroot / "usr/bin/runlogin").stat().st_ino != orig_runlogin_ino
            assert (chroot / f"usr/bin/.open-connect-runlogin-{orig_runlogin_ino}").exists()
            r_con = subprocess.run(
                ["chroot", str(chroot), "/usr/bin/runlogin"],
                input="echo console-ok\n",
                capture_output=True,
                text=True,
                timeout=10,
            )
            assert r_con.returncode == 0 and r_con.stdout.strip() == "console-ok", (
                r_con.returncode,
                r_con.stdout,
                r_con.stderr,
            )
            rev = r_u1["revision"]

            (chroot / "dev/urandom").write_bytes(os.urandom(8192))
            st, _, raw = http_control(set_port, TOKEN_SET, f"{rev}|set|uart|1|0")
            r_u0 = json.loads(raw)
            assert st == 200 and r_u0["ok"] is True and r_u0["uart"] == 0, r_u0
            assert (chroot / "usr/bin/runlogin").stat().st_ino == orig_runlogin_ino
            rev = r_u0["revision"]

            # Enable base=1 and touch=2 so the next boot exercises Wave C (oc_ui_stage,
            # 5-arg ARM SYS_linkat oc_ui_alias, oc_log_stage, oc_base_read_ahead) + touch-disable.so.
            (chroot / "dev/urandom").write_bytes(os.urandom(8192))
            st, _, raw = http_control(set_port, TOKEN_SET, f"{rev}|set|base|0|1")
            r_b1 = json.loads(raw)
            assert st == 200 and r_b1["ok"] is True and r_b1["base"] == 1, r_b1
            rev = r_b1["revision"]
            (chroot / "dev/urandom").write_bytes(os.urandom(8192))
            st, _, raw = http_control(set_port, TOKEN_SET, f"{rev}|set|touch|1|2")
            r_t2 = json.loads(raw)
            assert st == 200 and r_t2["ok"] is True and r_t2["touch"] == 2, r_t2
            rev = r_t2["revision"]

            # HTTP OP_RECOVER on a simulated pending OC1|set transaction reconciles forward to rev.
            rec_pend = (data / "record").read_text().strip().split("|")
            pend_nonce = "9" * 32
            rec_pend[1] = "set"
            rec_pend[2] = pend_nonce
            rec_pend[5] = snap1
            rec_pend[6] = snap1
            rec_pend[7] = rev
            (data / "record").write_text("|".join(rec_pend) + "\n")
            (chroot / "dev/urandom").write_bytes(os.urandom(8192))
            st, _, raw = http_control(set_port, TOKEN_SET, f"{pend_nonce}|recover|-|-|-")
            r_rec = json.loads(raw)
            assert (
                st == 200
                and r_rec["ok"] is True
                and r_rec["pending"] is False
                and r_rec["revision"] == rev
                and r_rec["touch"] == 2
                and r_rec["base"] == 1
            ), r_rec
            rev = r_rec["revision"]
            assert (
                "/dev/ffx01p1 / relfs ro,noatime 0 0" in (chroot / "proc/self/mounts").read_text()
            )

            # #392 ARMv7 lock-free aa|transport endpoint (gating + atomic state-file parsing).
            st, _, raw = http_control(set_port, TOKEN_SET, "-|aa|transport|-|-")
            assert st == 200 and json.loads(raw) == {"ok": False, "error": "invalid_request"}, raw
            feat_dir = ram / "feature"
            feat_created = not feat_dir.exists()
            feat_dir.mkdir(exist_ok=True)
            waa_flag = feat_dir / "aa-wireless.on"
            tr_file = ram / "aa-transport"
            waa_flag.write_text("")
            try:
                st, _, raw = http_control(set_port, TOKEN_SET, "-|aa|transport|-|-")
                assert st == 200 and json.loads(raw) == {
                    "ok": True,
                    "transport": "unknown",
                    "active": False,
                    "gen": 0,
                }, raw
                tr_file.write_text("active=1 transport=wireless gen=4\n")
                st, _, raw = http_control(set_port, TOKEN_SET, "-|aa|transport|-|-")
                assert st == 200 and json.loads(raw) == {
                    "ok": True,
                    "transport": "wireless",
                    "active": True,
                    "gen": 4,
                }, raw
                tr_file.write_text("active=0 transport=wired gen=5\n")
                st, _, raw = http_control(set_port, TOKEN_SET, "-|aa|transport|-|-")
                assert st == 200 and json.loads(raw) == {
                    "ok": True,
                    "transport": "wired",
                    "active": False,
                    "gen": 5,
                }, raw
            finally:
                tr_file.unlink(missing_ok=True)
                waa_flag.unlink(missing_ok=True)
                if feat_created:
                    feat_dir.rmdir()

            print(
                "  [B3] Live Settings HTTP /control OK (completion+dismiss, full status, media, touch=2, base=1, autoshow, source-order, menu-loop, hold-scroll, #130 export/import, #214 multi-USB, #185 flock busy, ssh+wireless, uart, HTTP recover, #392 aa|transport)"
            )
        finally:
            stop_proc(set_srv)

        # B3b. Boot with base=1 & touch=2 via real ARMv7 `boot-select select-gated`, verifying
        #      Wave C 5-arg SYS_linkat VUI aliases, touch-disable.so, log staging & read_ahead_kb=4!
        def clean_ram_for_boot(boot_uuid: str) -> None:
            for child in list(ram.iterdir()):
                if child.is_dir() and not child.is_symlink():
                    shutil.rmtree(child)
                else:
                    child.unlink()
            log_cfg = chroot / "tmp/common/log/settings.txt"
            if log_cfg.exists() or log_cfg.is_symlink():
                log_cfg.unlink()
            (chroot / "proc/sys/kernel/random/boot_id").write_text(boot_uuid + "\n")
            (chroot / "dev/urandom").write_bytes(os.urandom(8192))

        clean_ram_for_boot("2a345678-1234-1234-1234-123456789abc")
        r_wavec = chroot_run(
            chroot,
            ["/bin/sh", "-c", "/usr/bin/open-connect-boot-select select-gated; rc=$?; exit $rc"],
        )
        assert r_wavec.returncode == 0, (
            f"base=1+touch=2 select-gated failed (rc={r_wavec.returncode}): {r_wavec.stdout!r} {r_wavec.stderr!r}"
        )
        assert r_wavec.stdout.strip() == "G", r_wavec.stdout
        assert (ram / "feature/touch-disable.so").is_file()
        assert "/tmp/open-connect/feature/touch-disable.so" in (ram / "feature/sm.conf").read_text()
        assert (ram / "v.xml").is_file() and (ram / "vui-hold.so").is_file()
        assert (ram / "vui-plugins").is_symlink()
        assert (ram / "feature/vui-plugins/vui_plugin_system.so").is_symlink()
        assert not (ram / "feature/vui-plugins/vui_plugin_dvd.so").exists()
        assert (chroot / "tmp/common/log/settings.txt").read_text() == "COMMON_LOG_LEVEL=Warn\n"
        # On a regular file (unlike kernel sysfs), O_WRONLY without O_TRUNC overwrites "128\n"[:2] -> "4\n8\n".
        assert (
            chroot / "sys/devices/virtual/block/ffx01/queue/read_ahead_kb"
        ).read_text() == "4\n8\n"
        print(
            "  [B3b] Wave C base=1 + touch=2 ARMv7 select-gated OK (SYS_linkat VUI aliases, touch-disable.so, log stage, read_ahead_kb=4)"
        )

        # B3b2. Real BusyBox `ash` execution of composed `startup-hook.sh` + `startup-join.sh`,
        #       `service.sh` `_service_files boot` (hardlink reuse + ARMv7 `flush` SHA-256),
        #       `wireless-device.awk`, and `defer-gap2.sh`/`defer-nav.sh` fail-closed guards.
        clean_ram_for_boot("2d345678-1234-1234-1234-123456789abc")
        (chroot / "proc/uptime").write_text("120.00 60.00\n")
        # Provide minimal openssl shim backed by BusyBox sha256sum and unmodified ARMv7 `flush H`.
        shutil.copyfile(release_dir / "flush", chroot / "usr/bin/oc-flush")
        (chroot / "usr/bin/oc-flush").chmod(0o755)
        openssl_shim = chroot / "usr/bin/openssl"
        openssl_shim.write_text(
            "#!/bin/sh\n"
            'if [ "${1:-}" = dgst ] && [ "${2:-}" = -sha256 ]; then\n'
            "  shift 2\n"
            '  if [ "${1:-}" = -r ]; then shift; exec /usr/bin/oc-flush H "$@"; fi\n'
            '  set -- $(/bin/busybox sha256sum); printf "%s\\n" "$1"; exit 0\n'
            "fi\n"
            "exit 1\n"
        )
        openssl_shim.chmod(0o755)
        # BusyBox 1.20 on v74 takes `timeout -t SEC`, while BusyBox 1.36 in the container takes `timeout SEC`.
        hook_src = (
            (data / "packages" / pkg1 / "startup-hook.sh")
            .read_text()
            .replace("timeout -t ", "timeout ")
        )
        hook_driver = chroot / "tmp/run-startup-hook.sh"
        hook_driver.write_text(
            "set -u\n"
            "SMCFG_NORMALMODE=stock-normal\n"
            "SMCFG_WCPMODE=stock-wcp\n"
            + hook_src
            + "\n"
            + (data / "packages" / pkg1 / "startup-join.sh").read_text()
            + "\n"
            + 'printf "NORMAL=%s\\nWCP=%s\\nRES=%s\\nREL=%s\\n" '
            '"$SMCFG_NORMALMODE" "$SMCFG_WCPMODE" "$oc_result" "$oc_released"\n'
        )
        hook_driver.chmod(0o700)
        # Run in its own process group so any backgrounded ARMv7 `ignition` is cleanly reaped.
        hook_proc = subprocess.Popen(
            ["chroot", str(chroot), "/bin/sh", "/tmp/run-startup-hook.sh"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        try:
            h_out, h_err = hook_proc.communicate(timeout=20)
        finally:
            try:
                os.killpg(hook_proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            time.sleep(0.05)
            try:
                os.killpg(hook_proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            hook_driver.unlink(missing_ok=True)
        assert hook_proc.returncode == 0, f"startup-hook.sh failed: {h_out!r} {h_err!r}"
        h_vals = dict(line.split("=", 1) for line in h_out.strip().splitlines())
        assert h_vals["REL"] == "true" and h_vals["RES"] == "0", h_vals
        assert h_vals["NORMAL"] == "/tmp/open-connect/feature/sm.conf", h_vals
        assert h_vals["WCP"] == "/tmp/open-connect/feature/sm_WCP.conf", h_vals
        assert list((chroot / "tmp").glob(".open-connect-gate-*")) == []

        # Real BusyBox `service.sh` `_service_files boot`: 8-file staging + hardlink reuse + token.
        r_sf = chroot_run(
            chroot,
            [
                "/bin/sh",
                "-c",
                f"set -eu; umask 077; R=/tmp/open-connect; P=/tmp/mnt/data_persist/open-connect/packages/{pkg1}; "
                '. "$P/service.sh"; _service_files "$1" boot',
                "sf",
                pkg1,
            ],
        )
        assert r_sf.returncode == 0, f"_service_files boot failed: {r_sf.stdout!r} {r_sf.stderr!r}"
        staged_sess = chroot / r_sf.stdout.strip().lstrip("/")
        assert staged_sess.is_dir() and (staged_sess / "token").is_file()
        assert len((staged_sess / "token").read_text().strip()) == 32
        for shared_js in ("runtime.js", "dialog.js", "settings.js"):
            assert (staged_sess / shared_js).stat().st_ino == (
                ram / "feature" / shared_js
            ).stat().st_ino, f"{shared_js} was not hardlink-reused from feature/"

        # Real BusyBox `wireless-device.awk` (positive transform + fail-closed) & `defer-*` guards.
        dm_in = chroot / "tmp/dm-test.xml"
        dm_in.write_text(
            "<config><name>NaviSupported</name><value>FALSE</value></config>\n"
            "<config><name>NaviCompId</name><value>0x5555</value></config>\n"
            "<config><name>bWifiSupport</name><value>FALSE</value></config>\n"
            "<config><name>bOOBSupport</name><value>FALSE</value></config>\n"
            "<config><name>NativeNaviSupported</name><value>FALSE</value></config>\n"
            "<config><name>uiIAPRestartChargingThreshold</name><value>90</value></config>\n"
        )
        r_wa = chroot_run(
            chroot,
            [
                "/bin/busybox",
                "awk",
                "-v",
                "wireless=1",
                "-v",
                "hud_nav=1",
                "-f",
                f"/tmp/mnt/data_persist/open-connect/packages/{pkg1}/wireless-device.awk",
                "/tmp/dm-test.xml",
            ],
        )
        r_wa0 = chroot_run(
            chroot,
            [
                "/bin/busybox",
                "awk",
                "-v",
                "wireless=0",
                "-v",
                "hud_nav=0",
                "-f",
                f"/tmp/mnt/data_persist/open-connect/packages/{pkg1}/wireless-device.awk",
                "/tmp/dm-test.xml",
            ],
        )
        dm_in.unlink()
        assert (
            r_wa.returncode == 0
            and "<config><name>NaviSupported</name><value>TRUE</value></config>" in r_wa.stdout
            and "<config><name>NaviCompId</name><value>21845</value></config>" in r_wa.stdout
            and "<config><name>bWifiSupport</name><value>TRUE</value></config>" in r_wa.stdout
            and "<config><name>bOOBSupport</name><value>TRUE</value></config>" in r_wa.stdout
            and "<config><name>uiIAPRestartChargingThreshold</name><value>101</value></config>"
            in r_wa.stdout
        ), (r_wa.returncode, r_wa.stdout, r_wa.stderr)
        assert (
            r_wa0.returncode == 0
            and "<config><name>NaviSupported</name><value>FALSE</value></config>" in r_wa0.stdout
            and "<config><name>NaviCompId</name><value>0x5555</value></config>" in r_wa0.stdout
            and "<config><name>bWifiSupport</name><value>FALSE</value></config>" in r_wa0.stdout
            and "<config><name>bOOBSupport</name><value>FALSE</value></config>" in r_wa0.stdout
            and "<config><name>uiIAPRestartChargingThreshold</name><value>101</value></config>"
            in r_wa0.stdout
        ), (r_wa0.returncode, r_wa0.stdout, r_wa0.stderr)
        dm_wcp = chroot / "tmp/dm-wcp.xml"
        dm_wcp.write_text(
            "<config><name>NaviSupported</name><value>FALSE</value></config>\n"
            "<config><name>NaviCompId</name><value>0x5555</value></config>\n"
            "<config><name>bWifiSupport</name><value>TRUE</value></config>\n"
            "<config><name>bOOBSupport</name><value>TRUE</value></config>\n"
            "<config><name>NativeNaviSupported</name><value>FALSE</value></config>\n"
            "<config><name>uiIAPRestartChargingThreshold</name><value>90</value></config>\n"
        )
        r_wcp0 = chroot_run(
            chroot,
            [
                "/bin/busybox",
                "awk",
                "-v",
                "wireless=0",
                "-v",
                "hud_nav=0",
                "-f",
                f"/tmp/mnt/data_persist/open-connect/packages/{pkg1}/wireless-device.awk",
                "/tmp/dm-wcp.xml",
            ],
        )
        dm_wcp.unlink()
        assert (
            r_wcp0.returncode == 0
            and "<config><name>NaviSupported</name><value>FALSE</value></config>" in r_wcp0.stdout
            and "<config><name>bWifiSupport</name><value>TRUE</value></config>" in r_wcp0.stdout
            and "<config><name>bOOBSupport</name><value>TRUE</value></config>" in r_wcp0.stdout
            and "<config><name>uiIAPRestartChargingThreshold</name><value>101</value></config>"
            in r_wcp0.stdout
        ), (r_wcp0.returncode, r_wcp0.stdout, r_wcp0.stderr)
        # Exercise BusyBox awk exit-to-END bad=1 guard on malformed line and missing/invalid modes.
        dm_bad3 = chroot / "tmp/dm-bad3.xml"
        dm_bad3.write_text(
            "<config><name>NaviSupported</name><value>FALSE</value></config>\n"
            "<config><name>bWifiSupport</name><value>FALSE</value></config>\n"
            "<config><name>bOOBSupport</name><value>FALSE</value></config>\n"
            "<config><name>uiIAPRestartChargingThreshold</name><value>BAD</value></config>\n"
        )
        for bad_args in (
            ["-v", "wireless=1", "-v", "hud_nav=0", "/tmp/dm-bad3.xml"],
            ["-v", "wireless=0", "-v", "hud_nav=0", "/tmp/dm-bad3.xml"],
            ["/tmp/dm-bad3.xml"],
            ["-v", "wireless=0", "/tmp/dm-bad3.xml"],
            ["-v", "wireless=2", "-v", "hud_nav=0", "/tmp/dm-bad3.xml"],
            ["-v", "wireless=0", "-v", "hud_nav=2", "/tmp/dm-bad3.xml"],
        ):
            r_b3 = chroot_run(
                chroot,
                [
                    "/bin/busybox",
                    "awk",
                    *bad_args[:-1],
                    "-f",
                    f"/tmp/mnt/data_persist/open-connect/packages/{pkg1}/wireless-device.awk",
                    bad_args[-1],
                ],
            )
            assert r_b3.returncode == 1 and r_b3.stderr == "", (
                bad_args,
                r_b3.returncode,
                r_b3.stderr,
            )
        dm_bad3.unlink()
        r_wa_bad = chroot_run(
            chroot,
            [
                "/bin/busybox",
                "awk",
                "-v",
                "wireless=1",
                "-v",
                "hud_nav=0",
                "-f",
                f"/tmp/mnt/data_persist/open-connect/packages/{pkg1}/wireless-device.awk",
                "/etc/devmgr_config_master.xml",
            ],
        )
        assert r_wa_bad.returncode == 1 and r_wa_bad.stderr == "", (
            r_wa_bad.returncode,
            r_wa_bad.stderr,
        )
        for defer_nm, flag_nm in (("defer-gap2.sh", "gap2-ready"), ("defer-nav.sh", "nav-ready")):
            flag_p = ram / "feature" / flag_nm
            flag_p.write_text("ready\n")
            r_df = chroot_run(
                chroot,
                ["/bin/sh", f"/tmp/mnt/data_persist/open-connect/packages/{pkg1}/{defer_nm}"],
            )
            flag_p.unlink()
            assert r_df.returncode == 1 and r_df.stderr == "", (
                defer_nm,
                r_df.returncode,
                r_df.stderr,
            )
        openssl_shim.unlink()
        (chroot / "usr/bin/oc-flush").unlink()
        print(
            "  [B3b2] BusyBox startup-hook+join, service.sh _service_files boot, wireless-device.awk & defer-* OK"
        )

        # B3c. Simulated crash-cut mid-OC1|set (rw,noatime root + leftover staging prefix) ->
        #      select-gated returns 'J' + OC_SLOW (95). After reboot (ro,noatime root at entry),
        #      install --boot-recover remounts ro->rw->ro to retire the staging file, settles
        #      record to active (snap1), restores NVRAM, and next select-gated succeeds ('G'/0).
        clean_ram_for_boot("2b345678-1234-1234-1234-123456789abc")
        rec_cut = (data / "record").read_text().strip().split("|")
        cut_nonce = "8" * 32
        rec_cut[1] = "set"
        rec_cut[2] = cut_nonce
        rec_cut[6] = rec_cut[5]
        rec_cut[7] = (
            snap1  # pinned original active snapshot; live NVRAM matches rec_cut[5] (touch=2)
        )
        (data / "record").write_text("|".join(rec_cut) + "\n")
        stg_file = chroot / f"usr/bin/.open-connect-{cut_nonce}"
        stg_file.write_bytes((chroot / "usr/bin/autostart").read_bytes()[:16])
        stg_file.chmod(0o600)
        (chroot / "proc/self/mounts").write_text(
            "rootfs / rootfs rw 0 0\n"
            "/dev/ffx01p1 / relfs rw,noatime 0 0\n"
            "/dev/mmcblk0p2 /tmp/mnt/data_persist relfs rw,noatime 0 0\n"
        )
        r_slow = chroot_run(
            chroot,
            ["/bin/sh", "-c", "/usr/bin/open-connect-boot-select select-gated; rc=$?; exit $rc"],
        )
        assert r_slow.returncode == 95 and r_slow.stdout.strip() == "J", (
            r_slow.returncode,
            r_slow.stdout,
            r_slow.stderr,
        )
        (chroot / "proc/self/mounts").write_text(
            "rootfs / rootfs rw 0 0\n"
            "/dev/ffx01p1 / relfs ro,noatime 0 0\n"
            "/dev/mmcblk0p2 /tmp/mnt/data_persist relfs rw,noatime 0 0\n"
        )
        clean_ram_for_boot("2c345678-1234-1234-1234-123456789abc")
        rec_exec_cut = ram / ".recover-cut"
        rec_exec_cut.mkdir(mode=0o700)
        shutil.copyfile(data / "packages" / pkg1 / "install", rec_exec_cut / "install")
        (rec_exec_cut / "install").chmod(0o700)
        r_cut = chroot_run(
            chroot,
            [
                "/tmp/open-connect/.recover-cut/install",
                "--boot-recover",
                f"/tmp/mnt/data_persist/open-connect/packages/{pkg1}",
                "/tmp/open-connect/.recover-cut",
            ],
        )
        assert r_cut.returncode == 0, f"crash-cut boot-recover failed: {r_cut.stdout}{r_cut.stderr}"
        assert not stg_file.exists(), "leftover staging file was not retired by --boot-recover"
        rec_post_cut = (data / "record").read_text().strip().split("|")
        assert (
            rec_post_cut[1] == "active"
            and len(rec_post_cut[5]) == 64
            and rec_post_cut[5] != rev
            and rec_post_cut[6] == "-"
            and rec_post_cut[7] == "-"
        ), rec_post_cut
        assert "touch=1\n" in (data / "snapshots" / rec_post_cut[5] / "config").read_text()
        assert "/dev/ffx01p1 / relfs ro,noatime 0 0" in (chroot / "proc/self/mounts").read_text()
        assert (
            chroot / "sys/class/nvram/nv-config/keys/lvds_speed_restriction"
        ).read_text().strip() == "disable"
        r_post_cut = chroot_run(
            chroot,
            ["/bin/sh", "-c", "/usr/bin/open-connect-boot-select select-gated; rc=$?; exit $rc"],
        )
        assert r_post_cut.returncode == 0 and r_post_cut.stdout.strip() == "G", (
            r_post_cut.returncode,
            r_post_cut.stdout,
        )
        print(
            "  [B3c] Crash-cut mid-OC1|set ARMv7 recovery OK (select-gated 'J'/95 -> --boot-recover retires staging -> 'G'/0)"
        )

        # B4. Slow-path ARMv7 `install --boot-recover` (budget=0 NVRAM revert + D/reseal).

        clean_ram_for_boot(BOOT3)
        rec_b4 = (data / "record").read_text().strip().split("|")
        rec_b4[9] = "0"
        (data / "record").write_text("|".join(rec_b4) + "\n")
        rec_exec = ram / ".recover-b4"
        rec_exec.mkdir(mode=0o700)
        shutil.copyfile(data / "packages" / pkg1 / "install", rec_exec / "install")
        (rec_exec / "install").chmod(0o700)
        r_br = chroot_run(
            chroot,
            [
                "/tmp/open-connect/.recover-b4/install",
                "--boot-recover",
                f"/tmp/mnt/data_persist/open-connect/packages/{pkg1}",
                "/tmp/open-connect/.recover-b4",
            ],
        )
        assert r_br.returncode == 0, f"boot-recover budget=0 failed: {r_br.stdout}{r_br.stderr}"
        assert not (chroot / "sys/class/nvram/nv-config/keys/lvds_speed_restriction").exists()
        # With budget=0, boot-select must return OC_STOCK (2) so the CMU boots stock safely.
        r_bs2 = chroot_run(chroot, ["/usr/bin/open-connect-boot-select", "select"])
        assert r_bs2.returncode == 2, f"expected OC_STOCK (2) at budget=0, got {r_bs2.returncode}"

        # ACC-off recorded on previous boot (regardless of ACC_Sense at boot) -> boot-recover replenishes NVRAM & budget!
        rec_acc = (data / "record").read_text().strip().split("|")
        rec_acc[10] = BOOT3
        (data / "record").write_text("|".join(rec_acc) + "\n")
        clean_ram_for_boot("42345678-1234-1234-1234-123456789abc")
        rec_exec = ram / ".recover-acc"
        rec_exec.mkdir(mode=0o700)
        shutil.copyfile(data / "packages" / pkg1 / "install", rec_exec / "install")
        (rec_exec / "install").chmod(0o700)
        r_acc = chroot_run(
            chroot,
            [
                "/tmp/open-connect/.recover-acc/install",
                "--boot-recover",
                f"/tmp/mnt/data_persist/open-connect/packages/{pkg1}",
                "/tmp/open-connect/.recover-acc",
            ],
        )
        assert r_acc.returncode == 0, (
            f"boot-recover ACC replenish failed: {r_acc.stdout}{r_acc.stderr}"
        )
        assert (
            chroot / "sys/class/nvram/nv-config/keys/lvds_speed_restriction"
        ).read_text().strip() == "disable"
        r_bs_acc = chroot_run(chroot, ["/usr/bin/open-connect-boot-select", "select"])
        assert r_bs_acc.returncode == 0, (
            f"boot-select after ACC replenish failed: {r_bs_acc.returncode}"
        )

        # D/reseal hint -> recheck + reseal + unlink D/reseal -> boot-select succeeds.
        rec_rs = (data / "record").read_text().strip().split("|")
        clean_ram_for_boot("52345678-1234-1234-1234-123456789abc")
        rec_exec = ram / ".recover-rs"
        rec_exec.mkdir(mode=0o700)
        shutil.copyfile(data / "packages" / pkg1 / "install", rec_exec / "install")
        (rec_exec / "install").chmod(0o700)
        (data / "reseal").write_text(rec_rs[5] + "\n")
        (data / "reseal").chmod(0o600)
        r_br2 = chroot_run(
            chroot,
            [
                "/tmp/open-connect/.recover-rs/install",
                "--boot-recover",
                f"/tmp/mnt/data_persist/open-connect/packages/{pkg1}",
                "/tmp/open-connect/.recover-rs",
            ],
        )
        assert r_br2.returncode == 0, f"boot-recover reseal failed: {r_br2.stdout}{r_br2.stderr}"
        assert not (data / "reseal").exists()
        r_bs3 = chroot_run(chroot, ["/usr/bin/open-connect-boot-select", "select"])
        assert r_bs3.returncode == 0, f"boot-select after reseal failed: {r_bs3.returncode}"
        print("  [B4] Slow-path ARMv7 install --boot-recover OK (budget=0 NVRAM revert + D/reseal)")

        # B4b. ARMv7 Mazda Factory Reset reconciliation (issue #56):
        #      Enable Developer UART + SSH (imported key), then simulate factoryResetNum.txt
        #      absent -> 1 + NVRAM disable -> absent -> select-gated returns 'J'/95 WITHOUT
        #      debiting record[9] -> install --boot-recover resets optional prefs + access +
        #      prunes orphan SSH key + budget=3 + reset-count=1 -> immediate select exits 0
        #      (budget=2) -> B5 USB uninstall succeeds cleanly!
        rec_b4b_pre = (data / "record").read_text().strip().split("|")
        fr_rev = rec_b4b_pre[5]
        (ram / "sessions").mkdir(mode=0o700, exist_ok=True)
        (ram / "sessions").chmod(0o700)
        fr_sess = ram / "sessions/session-set-fr56"
        fr_sess.mkdir(mode=0o700)
        for nm in ("files.sha256", "api", "VERSION", "console.sh"):
            shutil.copyfile(data / "packages" / pkg1 / nm, fr_sess / nm)
            (fr_sess / nm).chmod(0o700 if nm == "api" else 0o600)
        (fr_sess / "token").write_text(TOKEN_SET + "\n")
        (fr_sess / "token").chmod(0o600)
        if (ram / "runtime").is_symlink() or (ram / "runtime").exists():
            (ram / "runtime").unlink()
        (ram / "runtime").symlink_to("/tmp/open-connect/sessions/session-set-fr56")

        def fr_api_post(body: str) -> dict:
            (chroot / "dev/urandom").write_bytes(os.urandom(8192))
            req = (
                f"POST /control HTTP/1.1\r\n"
                f"Content-Type: text/plain\r\n"
                f"Content-Length: {len(body)}\r\n"
                f"\r\n"
                f"{body}"
            )
            r_p = chroot_run(
                chroot,
                [
                    "/tmp/open-connect/sessions/session-set-fr56/api",
                    "/tmp/open-connect/sessions/session-set-fr56/token",
                ],
                input_text=req,
            )
            sep = "\r\n\r\n" if "\r\n\r\n" in r_p.stdout else "\n\n"
            assert r_p.returncode == 0 and sep in r_p.stdout, (
                r_p.returncode,
                r_p.stdout,
                r_p.stderr,
            )
            return json.loads(r_p.stdout.split(sep, 1)[1])

        fr_base_mounts = (chroot / "proc/self/mounts").read_text()
        usb_vol.mkdir(parents=True, exist_ok=True)
        (chroot / "proc/self/mounts").write_text(
            fr_base_mounts + "/dev/sda1 /tmp/mnt/sda1 vfat ro,noatime 0 0\n"
        )
        (usb_vol / "open-connect.pub").write_text(
            "ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABAQFactoryResetKeyForArmQemu fr@host\n"
        )
        try:
            r_fr_key = fr_api_post(f"{TOKEN_SET}|{fr_rev}|import|-|-|-")
            assert r_fr_key.get("ok") is True and len(r_fr_key.get("key", "")) == 64, r_fr_key
            fr_key = r_fr_key["key"]
            fr_rev = r_fr_key["revision"]
        finally:
            (usb_vol / "open-connect.pub").unlink(missing_ok=True)
            (chroot / "proc/self/mounts").write_text(fr_base_mounts)
        r_fr_u1 = fr_api_post(f"{TOKEN_SET}|{fr_rev}|set|uart|0|1")
        assert r_fr_u1.get("ok") is True and r_fr_u1.get("uart") == 1, r_fr_u1
        fr_rev = r_fr_u1["revision"]
        r_fr_s1 = fr_api_post(f"{TOKEN_SET}|{fr_rev}|set|ssh|0|1")
        assert r_fr_s1.get("ok") is True and r_fr_s1.get("ssh") == 1, r_fr_s1
        assert (chroot / "usr/bin/runlogin").stat().st_ino != orig_runlogin_ino
        assert "/data_persist/open-connect/keys/" in (chroot / "etc/ssh/sshd_config").read_text()
        assert (data / "keys" / f"{fr_key}.cmu").is_file()

        clean_ram_for_boot("62345678-1234-1234-1234-123456789abc")
        (chroot / "tmp/mnt/data_persist/factoryResetNum.txt").write_text("1\n")
        (chroot / "sys/class/nvram/nv-config/keys/lvds_speed_restriction").unlink()
        pre_fr_budget = (data / "record").read_text().strip().split("|")[9]
        r_fr_slow = chroot_run(
            chroot,
            ["/bin/sh", "-c", "/usr/bin/open-connect-boot-select select-gated; rc=$?; exit $rc"],
        )
        assert r_fr_slow.returncode == 95 and r_fr_slow.stdout.strip() == "J", (
            r_fr_slow.returncode,
            r_fr_slow.stdout,
            r_fr_slow.stderr,
        )
        assert (data / "record").read_text().strip().split("|")[9] == pre_fr_budget, (
            "boot-select must not debit record[9] before --boot-recover"
        )
        rec_exec_fr = ram / ".recover-fr56"
        rec_exec_fr.mkdir(mode=0o700)
        shutil.copyfile(data / "packages" / pkg1 / "install", rec_exec_fr / "install")
        (rec_exec_fr / "install").chmod(0o700)
        r_fr_rec = chroot_run(
            chroot,
            [
                "/tmp/open-connect/.recover-fr56/install",
                "--boot-recover",
                f"/tmp/mnt/data_persist/open-connect/packages/{pkg1}",
                "/tmp/open-connect/.recover-fr56",
            ],
        )
        assert r_fr_rec.returncode == 0, (
            f"boot-recover factory-reset failed: {r_fr_rec.stdout}{r_fr_rec.stderr}"
        )
        rec_fr = (data / "record").read_text().strip().split("|")
        assert rec_fr[1] == "active" and rec_fr[9:13] == ["3", "-", "-", "-"], rec_fr
        fr_snap = data / "snapshots" / rec_fr[5]
        assert (fr_snap / "reset-count").read_text() == "1\n"
        assert (fr_snap / "access").read_text().startswith("0|0|-|")
        assert (chroot / "usr/bin/runlogin").stat().st_ino == orig_runlogin_ino
        assert (
            "/data_persist/open-connect/keys/" not in (chroot / "etc/ssh/sshd_config").read_text()
        )
        assert not (data / "keys" / f"{fr_key}.cmu").exists()
        fr_cfg = (fr_snap / "config").read_text()
        assert "touch=0\n" in fr_cfg and "warning=0\n" in fr_cfg and "nvram=absent\n" in fr_cfg
        assert not (chroot / "sys/class/nvram/nv-config/keys/lvds_speed_restriction").exists()
        r_bs_fr = chroot_run(chroot, ["/usr/bin/open-connect-boot-select", "select"])
        assert r_bs_fr.returncode == 0, (
            f"boot-select after factory-reset failed: {r_bs_fr.returncode}"
        )
        assert (data / "record").read_text().strip().split("|")[9] == "2"
        print(
            "  [B4b] ARMv7 Mazda Factory Reset reconciliation OK (no budget debit -> --boot-recover resets prefs+uart+ssh+key -> select 0)"
        )

        # B5. Full USB uninstall over HTTP -> exercises real ARMv7 syscall 52 (umount2
        #     MNT_DETACH|UMOUNT_NOFOLLOW) on an active composed wireless bind-mount while
        #     preserving /tmp/open-connect-orig, restores stock autostart, removes boot-select & data!
        rec_b5 = (data / "record").read_text().strip().split("|")
        cur_pkg_b5, cur_rev = rec_b5[3], rec_b5[5]
        usb_sess2 = ram / "sessions/session-usb200"
        usb_sess2.mkdir(parents=True, mode=0o700)
        (ram / "sessions").chmod(0o700)
        for p in (data / "packages" / cur_pkg_b5).iterdir():
            dst = usb_sess2 / p.name
            shutil.copyfile(p, dst)
            dst.chmod(
                0o700 if p.name in ("api", "install", "flush", "boot-select", "ignition") else 0o600
            )
        (usb_sess2 / "token").write_text(TOKEN_USB + "\n")
        (usb_sess2 / "token").chmod(0o600)
        (ram / "usb-runtime").symlink_to("/tmp/open-connect/sessions/session-usb200")

        # Real bind-mounts inside chroot to verify ARMv7 oc_umount_detach(MNT_DETACH|UMOUNT_NOFOLLOW)
        b5_mounts_p = chroot / "proc/self/mounts"
        b5_orig_mounts = b5_mounts_p.read_text()
        b5_orig_dir = chroot / "tmp/open-connect-orig"
        b5_orig_dir.mkdir(mode=0o700, exist_ok=True)
        b5_orig_dir.chmod(0o700)
        b5_orig_ap = b5_orig_dir / "ap_profiles.xml"
        b5_orig_ap.write_bytes(b"")
        b5_live_ap = chroot / "jci/nms/ap_profiles.xml"
        b5_comp_ap = data / "composed" / cur_pkg_b5 / "ap_profiles.xml"
        b5_orig_mounted = False
        b5_live_mounted = False

        un_port = pick_port()
        un_srv = None
        try:
            subprocess.run(["mount", "--bind", str(b5_live_ap), str(b5_orig_ap)], check=True)
            b5_orig_mounted = True
            subprocess.run(["mount", "--bind", str(b5_comp_ap), str(b5_live_ap)], check=True)
            b5_live_mounted = True
            b5_mounts_p.write_text(
                b5_orig_mounts
                + "/dev/ffx01p1 /tmp/open-connect-orig/ap_profiles.xml relfs ro,noatime 0 0\n"
                + "/dev/mmcblk0p2 /jci/nms/ap_profiles.xml relfs rw,noatime 0 0\n"
            )
            un_srv = subprocess.Popen(
                [
                    "chroot",
                    str(chroot),
                    "/bin/busybox",
                    "tcpsvd",
                    "127.0.0.1",
                    str(un_port),
                    "/tmp/open-connect/sessions/session-usb200/api",
                    "/tmp/open-connect/sessions/session-usb200/token",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            wait_port(un_port, proc=un_srv)
            (chroot / "dev/urandom").write_bytes(os.urandom(8192))
            st, _, raw = http_control(un_port, TOKEN_USB, f"{cur_rev}|uninstall|-|-|-")
            assert st == 200, (st, raw)
            r_un = json.loads(raw)
            assert r_un.get("ok") is True and r_un.get("installed") is False, r_un
            assert not data.exists()
            assert not (chroot / "usr/bin/open-connect-boot-select").exists()
            assert (chroot / "usr/bin/autostart").read_bytes() == autostart_bytes
            assert not (chroot / "sys/class/nvram/nv-config/keys/lvds_speed_restriction").exists()
            assert "/dev/ffx01p1 / relfs ro,noatime 0 0" in b5_mounts_p.read_text()
            mountinfo = Path("/proc/self/mountinfo").read_text()
            mounted_targets = {
                line.split()[4] for line in mountinfo.splitlines() if len(line.split()) >= 5
            }
            live_real = os.path.realpath(b5_live_ap)
            orig_real = os.path.realpath(b5_orig_ap)
            assert live_real not in mounted_targets, (
                f"ARMv7 oc_umount_detach failed to detach {live_real}"
            )
            b5_live_mounted = False
            assert orig_real in mounted_targets, (
                f"ARMv7 oc_umount_detach unexpectedly detached orig alias {orig_real}"
            )
            print(
                "  [B5] Full ARMv7 USB uninstall OK (syscall 52 detached composed mount, "
                "preserved orig alias, restored stock autostart & removed data)"
            )
        finally:
            if un_srv is not None:
                stop_proc(un_srv)
            if b5_live_mounted:
                subprocess.run(["umount", "-l", str(b5_live_ap)], check=False)
            if b5_orig_mounted:
                subprocess.run(["umount", "-l", str(b5_orig_ap)], check=False)
            if b5_orig_ap.exists():
                b5_orig_ap.unlink()
            if b5_orig_dir.exists():
                b5_orig_dir.rmdir()
            b5_mounts_p.write_text(b5_orig_mounts)

        # B6. Fresh boot after uninstall -> cold ARMv7 USB install WITH #130 open-connect.prefs
        #     preset -> real `boot-select select-gated` -> #167 hardlink-reuse reinstall (preset
        #     ignored on upgrade) -> reboot `select-gated` -> cross-gen `boot-select gc`!
        clean_ram_for_boot("62345678-1234-1234-1234-123456789abc")
        (ram / "lock").write_bytes(b"")
        (ram / "lock").chmod(0o600)
        usb_vol = chroot / "tmp/mnt/sda1"
        usb_vol.mkdir(parents=True, exist_ok=True)
        base_mounts = (chroot / "proc/self/mounts").read_text()
        vfat_sda = "/dev/sda1 /tmp/mnt/sda1 vfat ro,noatime 0 0\n"
        (chroot / "proc/self/mounts").write_text(base_mounts + vfat_sda)

        def make_usb_session(name: str) -> Path:
            sess = ram / f"sessions/{name}"
            sess.mkdir(parents=True, mode=0o700)
            (ram / "sessions").chmod(0o700)
            for p in usb_src.iterdir():
                if p.name == "files.sha256":
                    continue
                dst = sess / p.name
                if p.name in test_bins:
                    shutil.copyfile(test_bins[p.name], dst)
                    dst.chmod(0o700)
                elif p.name == "ui-modules.tsv":
                    dst.write_bytes(synth_ui_modules)
                    dst.chmod(0o600)
                else:
                    shutil.copyfile(p, dst)
                    dst.chmod(0o700 if p.name in ("flush", "ignition") else 0o600)
            mf_s = "".join(f"{sha(p.read_bytes())}  {p.name}\n" for p in sorted(sess.iterdir()))
            (sess / "files.sha256").write_text(mf_s)
            (sess / "files.sha256").chmod(0o600)
            (usb_vol / "open-connect").mkdir(parents=True, exist_ok=True)
            (usb_vol / "open-connect/run.sh").write_text("#!/bin/sh\n")
            (usb_vol / "open-connect/files.sha256").write_text(mf_s)
            (sess / "token").write_text(TOKEN_USB + "\n")
            (sess / "token").chmod(0o600)
            if (ram / "usb-runtime").is_symlink():
                (ram / "usb-runtime").unlink()
            (ram / "usb-runtime").symlink_to(f"/tmp/open-connect/sessions/{name}")
            return sess

        make_usb_session("session-usb300")
        b6_port = pick_port()
        b6_srv = subprocess.Popen(
            [
                "chroot",
                str(chroot),
                "/bin/busybox",
                "tcpsvd",
                "127.0.0.1",
                str(b6_port),
                "/tmp/open-connect/sessions/session-usb300/api",
                "/tmp/open-connect/sessions/session-usb300/token",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            wait_port(b6_port, proc=b6_srv)
            # B6a-neg: Forbidden key (uart=1) in open-connect.prefs fails BEFORE touching flash!
            (usb_vol / "open-connect.prefs").write_text("OCPREFS1\nuart=1\n")
            st, _, raw = http_control(b6_port, TOKEN_USB, "-|install|-|-|-")
            r_bad = json.loads(raw)
            assert (
                st == 200
                and r_bad["ok"] is False
                and r_bad["error"] == "invalid_preferences_preset"
            ), r_bad
            assert not data.exists(), "invalid preset must fail closed before touching flash"
            # #220 failure log must be written to RO vfat USB and remounted back RO!
            err_log = usb_vol / "open-connect-error.log"
            assert err_log.is_file(), "expected open-connect-error.log on invalid preset failure"
            assert "error=invalid_preferences_preset\n" in err_log.read_text()
            assert vfat_sda.strip() in (chroot / "proc/self/mounts").read_text()
            err_log.unlink()

            # B6a: Cold install consumes valid open-connect.prefs preset!
            (usb_vol / "open-connect.prefs").write_text(
                "OCPREFS1\nsource-order=1\nmenu-loop=1\nhold-scroll=1\nservice.pandora=0\n"
            )
            (chroot / "dev/urandom").write_bytes(os.urandom(8192))
            st, _, raw = http_control(b6_port, TOKEN_USB, "-|install|-|-|-")
            r_pre = json.loads(raw)
            assert st == 200 and r_pre["ok"] is True and r_pre["installed"] is True, r_pre
            assert (
                r_pre["sourceOrder"] == 1 and r_pre["menuLoop"] == 1 and r_pre["holdScroll"] == 1
            ), r_pre
            pandora_row = next(s for s in r_pre["services"] if s["id"] == "pandora")
            assert pandora_row["saved"] == 0, pandora_row
            rec_a = (data / "record").read_text().strip().split("|")
            pkg_a, snap_a = rec_a[3], rec_a[5]
            comp_a = data / "composed" / pkg_a
            mmui_ino = (comp_a / "mmui.so").stat().st_ino
            vui_ino = (comp_a / "vui.so").stat().st_ino
            uia_ino = (comp_a / "uia.so").stat().st_ino
        finally:
            stop_proc(b6_srv)

        # Boot #1 of preset install via real production `boot-select select-gated` (pins pkg_a).
        # Run through `/bin/sh -c` so ppid > 1 even when run_arm_qemu.py is PID 1 in a container.
        clean_ram_for_boot("72345678-1234-1234-1234-123456789abc")
        r_gated1 = chroot_run(
            chroot,
            ["/bin/sh", "-c", "/usr/bin/open-connect-boot-select select-gated; rc=$?; exit $rc"],
        )
        assert r_gated1.returncode == 0, (
            f"select-gated 1 failed (rc={r_gated1.returncode}): {r_gated1.stdout!r} {r_gated1.stderr!r}"
        )
        assert r_gated1.stdout.strip() == "G", f"expected gate 'G', got {r_gated1.stdout!r}"
        assert (ram / "selected").read_text().strip() == snap_a
        idx_live = (ram / "feature/index.html").read_text()
        assert "reorderSources" in idx_live and "wrapList" in idx_live

        # B6b: Reinstall over live booted pkg_a ignores open-connect.prefs and reuses unchanged
        #      composed inodes via hardlinks (#167)!
        (ram / "lock").write_bytes(b"")
        (ram / "lock").chmod(0o600)
        make_usb_session("session-usb301")
        b6b_port = pick_port()
        b6b_srv = subprocess.Popen(
            [
                "chroot",
                str(chroot),
                "/bin/busybox",
                "tcpsvd",
                "127.0.0.1",
                str(b6b_port),
                "/tmp/open-connect/sessions/session-usb301/api",
                "/tmp/open-connect/sessions/session-usb301/token",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            wait_port(b6b_port, proc=b6b_srv)
            (usb_vol / "open-connect.prefs").write_text("OCPREFS1\nsource-order=0\n")
            (chroot / "dev/urandom").write_bytes(os.urandom(8192))
            st, _, raw = http_control(b6b_port, TOKEN_USB, f"{snap_a}|install|-|-|-")
            r_re = json.loads(raw)
            assert st == 200 and r_re["ok"] is True and r_re["sourceOrder"] == 1, r_re
            rec_b = (data / "record").read_text().strip().split("|")
            pkg_b, snap_b = rec_b[3], rec_b[5]
            assert pkg_b != pkg_a, "reinstall must create a distinct package generation"
            comp_b = data / "composed" / pkg_b
            for name, orig_ino in (("mmui.so", mmui_ino), ("vui.so", vui_ino), ("uia.so", uia_ino)):
                st_b = (comp_b / name).stat()
                assert st_b.st_ino == orig_ino, (name, st_b.st_ino, orig_ino)
                assert st_b.st_nlink >= 2, (name, st_b.st_nlink)
        finally:
            stop_proc(b6b_srv)
            shutil.rmtree(usb_vol / "open-connect", ignore_errors=True)
            for fn in ("open-connect.prefs", "open-connect-error.log"):
                if (usb_vol / fn).exists():
                    (usb_vol / fn).unlink()
            (chroot / "proc/self/mounts").write_text(base_mounts)

        # B6c: Reboot via `select-gated` activates pkg_b/snap_b, then cross-gen `boot-select gc`
        #      prunes retired pkg_a cleanly (dropping st_nlink 2->1)!
        clean_ram_for_boot("82345678-1234-1234-1234-123456789abc")
        r_gated2 = chroot_run(
            chroot,
            ["/bin/sh", "-c", "/usr/bin/open-connect-boot-select select-gated; rc=$?; exit $rc"],
        )
        assert r_gated2.returncode == 0, (
            f"select-gated 2 failed (rc={r_gated2.returncode}): {r_gated2.stdout!r} {r_gated2.stderr!r}"
        )
        assert r_gated2.stdout.strip() == "G", f"expected gate 'G', got {r_gated2.stdout!r}"
        assert (ram / "selected").read_text().strip() == snap_b
        r_gc2 = chroot_run(chroot, ["/usr/bin/open-connect-boot-select", "gc", "/"])
        assert r_gc2.returncode == 0, r_gc2.stdout + r_gc2.stderr
        assert not (data / "packages" / pkg_a).exists(), "retired pkg_a was not pruned by gc"
        assert not (data / "composed" / pkg_a).exists(), "retired composed/pkg_a was not pruned"
        assert (comp_b / "mmui.so").stat().st_nlink == 1
        print(
            "  [B6] Cold #130 preset install (fail-closed + valid) + #167 hardlink-reuse reinstall + select-gated + cross-gen GC OK"
        )
    finally:
        umount_quiet(chroot_tmp)


def part_c_region_matrix(work: Path, release_dir: Path, test_bins: dict[str, Path], busybox: Path):
    """ARMv7 QEMU end-to-end matrix for EU 74.00.324A and ADR 74.00.333A (NA covered in part_b)."""
    print("=== Part C: ARMv7 regional E2E matrix (EU 74.00.324A, ADR 74.00.333A) ===")
    non_na_absent_vui = frozenset(
        {
            "vui_plugin_xmaudio.so",
            "vui_plugin_xmaudio.xml",
            "vui_plugin_xmdata.so",
            "vui_plugin_xmdata.xml",
        }
    )
    for region, ver, flavor, wl_delta in (
        ("EU", "MAZ_CMU-150_74.00.324", "cmu150_EU", 0),
        ("ADR", "MAZ_CMU-150_74.00.333", "cmu150_ADR", 8),
    ):
        chroot = work / f"chroot-{region.lower()}"
        chroot_tmp = chroot / "tmp"
        chroot.mkdir(mode=0o755)
        populate_busybox(chroot, busybox)
        mount_tmpfs(chroot_tmp, size="32M")
        try:
            for d in (
                chroot / "usr/bin",
                chroot / "usr/sbin",
                chroot / "etc/ssh",
                chroot / "jci/sm",
                chroot / "jci/scripts",
                chroot / "jci/mmui/uia",
                chroot / "jci/gui/apps/system/js",
                chroot / "jci/gui/apps/syssettings/js",
                chroot / "jci/gui/framework/js",
                chroot / "jci/gui/common/js",
                chroot / "jci/lib",
                chroot / "jci/vbs/modules",
                chroot / "jci/devicemanager",
                chroot / "jci/lvds",
                chroot / "jci/vui/plugins",
                chroot / "jci/devices",
                chroot / "jci/carplay",
                chroot / "jci/nms",
                chroot / "jci/bds",
                chroot / "lib/firmware/ti-connectivity",
                chroot / "config/common/log",
                chroot / "proc/self",
                chroot / "proc/sys/kernel/random",
                chroot / "sys/class/nvram/nv-config/keys",
                chroot / "dev",
            ):
                d.mkdir(parents=True, exist_ok=True)
            ram = chroot / "tmp/open-connect"
            usb_sess = ram / "sessions/session-reg"
            data_parent = chroot / "tmp/mnt/data_persist"
            data = data_parent / "open-connect"
            usb_vol = chroot / "tmp/mnt/sda1"
            for d in (ram, ram / "sessions", usb_sess, data_parent, usb_vol / "open-connect"):
                d.mkdir(parents=True, exist_ok=True)
            for d in (ram, ram / "sessions", usb_sess):
                d.chmod(0o700)

            (chroot / "dev/urandom").write_bytes(os.urandom(8192))
            subprocess.run(
                ["mknod", "-m", "666", str(chroot / "dev/null"), "c", "1", "3"], check=True
            )
            (chroot / "proc/uptime").write_text("120.50 10.00\n")
            boot_id = "92345678-1234-1234-1234-123456789abc"
            (chroot / "proc/sys/kernel/random/boot_id").write_text(boot_id + "\n")
            base_mounts = (
                "rootfs / rootfs rw 0 0\n"
                "/dev/ffx01p1 / relfs ro,noatime 0 0\n"
                "/dev/mmcblk0p2 /tmp/mnt/data_persist relfs rw,noatime 0 0\n"
            )
            (chroot / "proc/self/mounts").write_text(
                base_mounts + "/dev/sda1 /tmp/mnt/sda1 vfat rw,noatime 0 0\n"
            )
            (chroot / "proc/mounts").symlink_to("self/mounts")
            for ctl in ("add", "remove", "commit"):
                (chroot / "sys/class/nvram/nv-config" / ctl).write_text("")
            (chroot / "sys/class/nvram/nv-config/keys/lvds_speed_restriction").write_text(
                "enable\n"
            )
            (chroot / "sys/devices/virtual/block/ffx01/queue").mkdir(parents=True, exist_ok=True)
            (chroot / "sys/devices/virtual/block/ffx01/dev").write_text("253:16\n")
            (chroot / "sys/devices/virtual/block/ffx01/queue/read_ahead_kb").write_text("128\n")
            (chroot / "sys/devices/virtual/block/ffx01/queue/read_ahead_kb").chmod(0o644)
            version_lines = [
                "[VersionInfo]",
                f'JCI_SW_VER="{ver}"',
                'JCI_SW_VER_PATCH="A"',
                f'JCI_SW_FLAVOR="{flavor}"',
                *(f'JCI_PAD_{i:03d}="PADDING_{i:03d}_XXXXXXXX"' for i in range(460)),
            ]
            (chroot / "jci/version.ini").write_text("\n".join(version_lines) + "\n")
            assert (chroot / "jci/version.ini").stat().st_size >= 15000
            (ram / "lock").write_bytes(b"")
            (ram / "lock").chmod(0o600)

            autostart_bytes = (
                b"#!/bin/sh\n"
                b"if true; then\n"
                b"        echo $MESSAGE_NORMALMODE\n"
                b"                sleep 1\n"
                b"                $(/jci/scripts/get_board_type.sh)\n"
                b"fi\n"
            )
            sm_normal = stock_sm(False)
            sm_wcp = stock_sm(True)
            index_html = (
                b"<!DOCTYPE html>\n<html>\n<head>\n"
                b'  <script type="text/javascript" src="common/js/logDefaults.js"></script>\n'
                b"</head>\n<body>\n"
                b"  <script>\n"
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
            vui_path_bin = (release_dir / "vui-path.bin").read_bytes()
            vui_expected = bytearray(vui_so_bytes)
            vui_expected[68196 : 68196 + len(vui_path_bin)] = vui_path_bin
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
            cp_xml_bytes = (
                b'<carplay><hid lowFidelity="TRUE" multiTouch="FALSE"/>'
                b'<screen heightPixel="480" widthPixel="800"/></carplay>\n'
            )
            wl_fw = bytearray(0x3F3B0 + wl_delta + 64)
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
                "root/sshd": ("usr/sbin/sshd", b"#!/bin/sh\nexit 0\n", 0o755),
                "root/ssh-keygen": ("usr/bin/ssh-keygen", b"#!/bin/sh\nexit 0\n", 0o755),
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
                "carplay/carplayd": ("usr/bin/carplayd", b"carplayd\n", 0o755),
                "carplay/carplay.xml": (
                    "jci/carplay/carplay_config_create.xml",
                    cp_xml_bytes,
                    0o644,
                ),
                "wireless/wl128x-fw-4-sr.bin": (
                    "lib/firmware/ti-connectivity/wl128x-fw-4-sr.bin",
                    wl_fw_bytes,
                    0o644,
                ),
                "wireless/ap_profiles.xml": ("jci/nms/ap_profiles.xml", ap_xml_bytes, 0o644),
                "wireless/start_wifi.sh": ("jci/scripts/start_wifi.sh", start_wifi_bytes, 0o755),
                "wireless/BdsConfiguration.xml": (
                    "jci/bds/BdsConfiguration.xml",
                    bds_xml_bytes,
                    0o644,
                ),
                "wireless/jci-fw.sh": ("jci/scripts/jci-fw.sh", jci_fw_bytes, 0o755),
            }
            pin_lines = []
            for pin_key, (rel, content, mode) in stock_files.items():
                p = chroot / rel
                p.write_bytes(content)
                p.chmod(mode)
                pin_lines.append(f"{pin_key}={sha(content)}\n")
            (chroot / "config-mfg").mkdir(parents=True, exist_ok=True)
            (chroot / "config-mfg/passwd").write_text("cmu:x:0:0:CMU:/home/cmu:/bin/sh\n")
            (chroot / "etc/passwd").symlink_to("/config-mfg/passwd")
            (chroot / "etc/ssh/sshd_config").write_text(
                "Port 36000\nAuthorizedKeysFile /config-mfg/authorized_keys /owner/keys.%u\n"
                "PasswordAuthentication no\n"
            )
            pin_lines.extend(
                [
                    f"originals/mmui.xml={sha(mmui_xml)}\n",
                    f"composed/vui.so={sha(bytes(vui_expected))}\n",
                    f"composed/blmjcicarplay.so={sha(bytes(cp_so_exp))}\n",
                    f"composed/wl128x-fw-4-sr.bin={sha(bytes(wl_fw_exp))}\n",
                    f"composed/ap_profiles.xml={sha(ap_xml_exp)}\n",
                    f"composed/start_wifi.sh={sha(start_wifi_exp)}\n",
                    f"composed/BdsConfiguration.xml={sha(bds_xml_exp)}\n",
                    f"composed/jci-fw.sh={sha(jci_fw_exp)}\n",
                ]
            )
            (chroot / "etc/oc-test-pins").write_text("".join(pin_lines))

            # EU/ADR rootfs omits vui_plugin_xmaudio.* and vui_plugin_xmdata.* on disk!
            ui_mod_lines = []
            for raw_line in (ASSETS / "ui-modules.tsv").read_text().splitlines():
                if raw_line.startswith("vui\t"):
                    parts = raw_line.split("\t")
                    plug_bytes = f"synthetic {parts[1]}\n".encode()
                    parts[3] = sha(plug_bytes)
                    if parts[1] not in non_na_absent_vui:
                        plug_path = chroot / "jci/vui/plugins" / parts[1]
                        plug_path.write_bytes(plug_bytes)
                        plug_path.chmod(0o644)
                    ui_mod_lines.append("\t".join(parts))
                else:
                    ui_mod_lines.append(raw_line)

            version = (ASSETS / "VERSION").read_text().strip()
            usb_src = release_dir / f"usb/open-connect-{version}-usb/open-connect"
            for p in usb_src.iterdir():
                if p.name == "files.sha256":
                    continue
                shutil.copyfile(p, usb_sess / p.name)
                (usb_sess / p.name).chmod(p.stat().st_mode & 0o777)
            for bname, bpath in test_bins.items():
                shutil.copyfile(bpath, usb_sess / bname)
                (usb_sess / bname).chmod(0o700)
            (usb_sess / "ui-modules.tsv").write_text("\n".join(ui_mod_lines) + "\n")
            (usb_sess / "ui-modules.tsv").chmod(0o600)
            (usb_sess / "files.sha256").write_text(
                "".join(
                    f"{sha(p.read_bytes())}  {p.name}\n"
                    for p in sorted(usb_sess.iterdir())
                    if p.name != "files.sha256"
                )
            )
            (usb_sess / "files.sha256").chmod(0o600)
            for p in usb_sess.iterdir():
                shutil.copyfile(p, usb_vol / "open-connect" / p.name)
            (usb_vol / "open-connect.prefs").write_text(
                "OCPREFS1\nbase=1\nwireless=1\naa-wireless=1\n"
            )

            # 1) Cold ARMv7 install with base=1 preset on EU/ADR
            r_inst = chroot_run(
                chroot,
                [
                    "/tmp/open-connect/sessions/session-reg/install",
                    "/tmp/open-connect/sessions/session-reg",
                ],
            )
            assert r_inst.returncode == 0, (
                f"{region} install failed: {r_inst.stdout!r} {r_inst.stderr!r}"
            )
            rec = (data / "record").read_text().strip().split("|")
            pkg_id, snap_id = rec[3], rec[5]
            assert (data / "composed" / pkg_id / "wl128x-fw-4-sr.bin").read_bytes() == bytes(
                wl_fw_exp
            )

            snap_dir = data / "snapshots" / snap_id
            sm_norm = (snap_dir / "sm-normal.conf").read_text()
            dab_line = next(ln for ln in sm_norm.splitlines() if 'name="jciDAB"' in ln)
            assert 'autorun="yes"' in dab_line, f"{region} must keep jciDAB enabled"
            assert 'name="dab"' in (snap_dir / "mmui.xml").read_text()
            vui_list = (snap_dir / "vui-plugins.list").read_text().splitlines()
            assert "vui_plugin_dab.so" in vui_list and "vui_plugin_dab.xml" in vui_list
            for xm in non_na_absent_vui:
                assert xm not in vui_list, (region, xm)
            assert "stitcher,dab,tv" not in (snap_dir / "index.html").read_text()

            # 2) ARMv7 boot-select select-gated succeeds and stages valid vui-plugins symlinks
            shutil.rmtree(ram, ignore_errors=True)
            (chroot / "proc/self/mounts").write_text(base_mounts)
            r_boot = chroot_run(
                chroot,
                [
                    "/bin/sh",
                    "-c",
                    "/usr/bin/open-connect-boot-select select-gated; rc=$?; exit $rc",
                ],
            )
            assert r_boot.returncode == 0 and r_boot.stdout.strip() == "G", (
                f"{region} boot-select failed: {r_boot.returncode} {r_boot.stdout!r} {r_boot.stderr!r}"
            )
            assert (ram / "selected").read_text().strip() == snap_id
            for plug in (ram / "feature/vui-plugins").iterdir():
                assert (chroot / os.readlink(plug).lstrip("/")).is_file(), (region, plug.name)

            # 3) ARMv7 Settings API toggle (`set siriusxm 1 0`) via HTTP POST exercises seal-publish + DAB retention
            (ram / "sessions").mkdir(mode=0o700, exist_ok=True)
            set_sess = ram / "sessions/session-setreg"
            set_sess.mkdir(mode=0o700)
            for nm in ("files.sha256", "api", "VERSION"):
                shutil.copyfile(data / "packages" / pkg_id / nm, set_sess / nm)
                (set_sess / nm).chmod(0o700 if nm == "api" else 0o600)
            tok = "a" * 32
            (set_sess / "token").write_text(tok + "\n")
            (set_sess / "token").chmod(0o600)
            (ram / "runtime").symlink_to("/tmp/open-connect/sessions/session-setreg")
            api_body = f"{tok}|{snap_id}|set|siriusxm|1|0"
            api_req = (
                f"POST /control HTTP/1.1\r\n"
                f"Content-Type: text/plain\r\n"
                f"Content-Length: {len(api_body)}\r\n"
                f"\r\n"
                f"{api_body}"
            )
            r_api = chroot_run(
                chroot,
                [
                    "/tmp/open-connect/sessions/session-setreg/api",
                    "/tmp/open-connect/sessions/session-setreg/token",
                ],
                input_text=api_req,
            )
            assert r_api.returncode == 0 and '"ok":true' in r_api.stdout, (
                f"{region} api set siriusxm failed: {r_api.returncode} {r_api.stdout!r} {r_api.stderr!r}"
            )
            rec2 = (data / "record").read_text().strip().split("|")
            snap2 = rec2[5]
            assert snap2 != snap_id
            snap2_dir = data / "snapshots" / snap2
            dab_line2 = next(
                ln
                for ln in (snap2_dir / "sm-normal.conf").read_text().splitlines()
                if 'name="jciDAB"' in ln
            )
            assert 'autorun="yes"' in dab_line2
            assert 'name="dab"' in (snap2_dir / "mmui.xml").read_text()
            vui2 = (snap2_dir / "vui-plugins.list").read_text().splitlines()
            assert "vui_plugin_dab.so" in vui2 and "vui_plugin_dab.xml" in vui2
            assert "vui_plugin_satradio.so" not in vui2

            # 4) ARMv7 wireless.sh region-specific devmgr_config_master.xml pin check
            openssl_shim = chroot / "usr/bin/openssl"
            openssl_shim.write_text(
                "#!/bin/sh\n/bin/busybox sha256sum | /bin/busybox awk '{print \"(stdin)= \" $1}'\n"
            )
            openssl_shim.chmod(0o755)
            wsh = chroot / "tmp/wireless-region-test.sh"
            w_src = (ASSETS / "wireless.sh").read_text()
            w_src = (
                w_src.replace(
                    "54edd9874f89fd7fa497f9a07f1bdb4af4e0ce1f0805f030f827568ff10c99d2",
                    hashlib.sha256(
                        (chroot / "etc/devmgr_config_master.xml").read_bytes()
                    ).hexdigest(),
                )
                .replace(
                    "0160354861d0dddf09f05dc69df95f14be074de706a4d7656166666d587439d9",
                    hashlib.sha256(
                        (chroot / "jci/vbs/modules/libjcimod_eem.so").read_bytes()
                    ).hexdigest(),
                )
                .replace(
                    "88d6291d74fe993536ec724064b8ccfbc133b2341282b93cfc7fb2927fbbc563",
                    hashlib.sha256(
                        (chroot / "jci/devicemanager/libdevicemanager.so").read_bytes()
                    ).hexdigest(),
                )
            )
            wsh.write_text(w_src)
            wsh.chmod(0o700)
            devmgr_xml = (
                "<root>\n<config><name>serial</name><value>example-vehicle</value></config>\r\n"
                "<config><name>NaviSupported</name><value>FALSE</value></config>\n"
                "<config><name>NaviCompId</name><value>0x5555</value></config>\n"
                "<config><name>bWifiSupport</name><value>FALSE</value></config>\n"
                "<config><name>location</name><value>actual-gps-provider</value></config>\n"
                "<config><name>bOOBSupport</name><value>FALSE</value></config>\n"
                "<config><name>NativeNaviSupported</name><value>FALSE</value></config>\n"
                "<config><name>uiIAPRestartChargingThreshold</name><value>90</value></config>\n</root>\n"
            )
            (chroot / "tmp/devmgr_config_edit.xml").write_text(devmgr_xml)
            r_wsh = chroot_run(
                chroot,
                [
                    "/bin/sh",
                    "-c",
                    'printf "go\\n" > /tmp/wgo && '
                    'exec /tmp/wireless-region-test.sh --prepare "$$" 3>/tmp/wack 4</tmp/wgo',
                ],
            )
            assert r_wsh.returncode == 0, (
                f"{region} wireless.sh --prepare failed: {r_wsh.returncode} {r_wsh.stdout!r} {r_wsh.stderr!r}"
            )
            edited_xml = (chroot / "tmp/devmgr_config_edit.xml").read_text()
            assert "<config><name>bWifiSupport</name><value>TRUE</value></config>" in edited_xml, (
                region,
                edited_xml,
            )
            # Cross-region master mismatch must fail closed when wireless=1
            orig_dm = (chroot / "etc/devmgr_config_master.xml").read_bytes()
            (chroot / "etc/devmgr_config_master.xml").write_bytes(b"<wrong-na-master/>\n")
            (chroot / "tmp/devmgr_config_edit.xml").write_text(devmgr_xml)
            for fn in ("wireless-original.xml", "wireless-new.xml"):
                (ram / "feature" / fn).unlink(missing_ok=True)
            r_wsh_bad = chroot_run(
                chroot,
                [
                    "/bin/sh",
                    "-c",
                    'printf "go\\n" > /tmp/wgo && '
                    'exec /tmp/wireless-region-test.sh --prepare "$$" 3>/tmp/wack 4</tmp/wgo',
                ],
            )
            (chroot / "etc/devmgr_config_master.xml").write_bytes(orig_dm)
            assert r_wsh_bad.returncode != 0, (region, r_wsh_bad.stdout, r_wsh_bad.stderr)

            # 5) Mismatched version tuple fails closed inside ARMv7 install
            (chroot / "jci/version.ini").write_text(
                f'JCI_SW_VER="MAZ_CMU-150_74.00.{"333" if region == "EU" else "324"}"\n'
                f'JCI_SW_VER_PATCH="A"\nJCI_SW_FLAVOR="{flavor}"\n'
            )
            r_bad = chroot_run(
                chroot,
                [
                    f"/tmp/mnt/data_persist/open-connect/packages/{pkg_id}/install",
                    f"/tmp/mnt/data_persist/open-connect/packages/{pkg_id}",
                ],
            )
            assert (
                r_bad.returncode != 0
                and r_bad.stdout.splitlines()[0].strip() == "unsupported_firmware"
            ), (
                region,
                r_bad.returncode,
                r_bad.stdout,
            )
            print(
                f"  [C] ARMv7 {region} ({ver}A) install + WL128x (+{wl_delta}B) + DAB/VUI + select-gated + mismatch guard OK"
            )
        finally:
            try:
                active_mounts = {
                    line.split()[1]
                    for line in Path("/proc/self/mounts").read_text().splitlines()
                    if len(line.split()) >= 2
                }
            except OSError:
                active_mounts = set()
            for rel in (
                "jci/nms/ap_profiles.xml",
                "jci/scripts/start_wifi.sh",
                "jci/bds/BdsConfiguration.xml",
                "jci/scripts/jci-fw.sh",
                "lib/firmware/ti-connectivity/wl128x-fw-4-sr.bin",
                "tmp/open-connect-orig/ap_profiles.xml",
                "tmp/open-connect-orig/start_wifi.sh",
                "tmp/open-connect-orig/BdsConfiguration.xml",
                "tmp/open-connect-orig/jci-fw.sh",
                "tmp/open-connect-orig/wl128x-fw-4-sr.bin",
            ):
                target = chroot / rel
                if str(target) in active_mounts:
                    try:
                        umount_quiet(target)
                    except subprocess.CalledProcessError:
                        pass
            umount_quiet(chroot_tmp)


def main() -> int:
    if sys.platform != "linux":
        print("run_arm_qemu.py requires Linux", file=sys.stderr)
        return 2
    if os.geteuid() != 0:
        print("run_arm_qemu.py requires root (for tmpfs mount & chroot)", file=sys.stderr)
        return 2

    qemu = find_qemu_arm()
    busybox = find_busybox()

    with binfmt_arm(qemu), tempfile.TemporaryDirectory(prefix="oc-arm-qemu-") as td:
        work = Path(td).resolve()
        release_dir = work / "release"
        print("=== Building unmodified `make release` ARMv7 binaries ===")
        env = {**os.environ}
        if shutil.which("ld.lld") and "OC_LLD" not in env:
            env["OC_LLD"] = shutil.which("ld.lld")
        mk = subprocess.run(
            ["make", "release", f"OUT={release_dir}"],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        if mk.returncode != 0:
            print(mk.stdout + mk.stderr, file=sys.stderr)
            return 1

        part_a_unmodified_release(work, release_dir, busybox)
        test_bins = build_arm_test_bins(work / "arm-test-bins")
        part_b_full_lifecycle(work, release_dir, test_bins, busybox)
        part_c_region_matrix(work, release_dir, test_bins, busybox)

    print("ALL ARMv7 qemu-arm + BusyBox + tmpfs checks PASSED!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

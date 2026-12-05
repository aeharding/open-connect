#!/usr/bin/env python3
"""Run compiled ARMv7 ELFs and .so shims under qemu-arm + BusyBox + real Linux tmpfs.

Layer 1 public CI harness (zero OEM files, zero bench hardware):
  Part A: 100% unmodified `make release` ARMv7 binaries (`flush`, `api`, `install`,
          `boot-select`, `ignition` ACC_Sense + #367 evdev mark hold) + exact Linux
          `tmpfs` 4 KiB page measurements.
  Part B: Full end-to-end synthetic CMU lifecycle inside a chroot with real mounted
          Linux `tmpfs` at `/tmp` executing ARMv7 `-nostdlib` `svc 0` ELFs compiled
          with test-only `-DOC_TEST_PINFILE` (install -> boot-select -> live Settings
          HTTP `/control` over BusyBox `tcpsvd` -> `install --boot-recover` -> uninstall).
  Part C: Multi-region NA/EU/ADR ARMv7 install, WL128x patch, DAB/VUI & mismatch guards.
  Part D: Unmodified `make release` ARMv7 hard-float `.so` shim execution harness under
          `qemu-arm -L /usr/arm-linux-gnueabihf` against synthetic armhf OEM stub DSOs.

Must be run as root on Linux with clang, ld.lld, llvm-objcopy, qemu-arm(-static),
arm-linux-gnueabihf-gcc + /usr/arm-linux-gnueabihf runtime, and static busybox available.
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
import stat
import struct
import subprocess
import sys
import tempfile
import termios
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


def find_armhf_cc() -> str:
    override = os.environ.get("OC_ARMHF_CC")
    if override:
        return override
    found = shutil.which("arm-linux-gnueabihf-gcc")
    if not found:
        raise RuntimeError("missing arm-linux-gnueabihf-gcc (install gcc-arm-linux-gnueabihf)")
    return found


def find_armhf_sysroot() -> Path:
    sysroot = Path(os.environ.get("OC_ARMHF_SYSROOT", "/usr/arm-linux-gnueabihf"))
    ld_so = sysroot / "lib/ld-linux-armhf.so.3"
    if not ld_so.is_file():
        raise RuntimeError(f"missing ARMv7 armhf glibc dynamic loader at {ld_so}")
    return sysroot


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

        # 3d. Unmodified Thumb-2 `ignition` #367 passive Commander evdev 2.5s solo KEY_BACKSPACE
        #     (code 14) hold: bind-mount a raw-mode Linux PTY slave (real S_IFCHR device) at
        #     /dev/input/event1 with symlink /dev/input/keyboard0 -> event1, feed exact 16-byte
        #     ARM32 struct input_event frames, and verify short-hold ignore, combo-key cancel,
        #     2.5s solo hold -> 0600 /tmp/open-connect/diag-mark.req, and 20s cooldown debounce.
        (chroot / "sys/class/gpio/ACC_Sense/value").write_text("1\n")
        (ram / "boot-id").symlink_to(BOOT1)
        dev_in = chroot / "dev/input"
        dev_in.mkdir(parents=True, exist_ok=True)
        event1 = dev_in / "event1"
        kbd0 = dev_in / "keyboard0"
        armed = ram / "diag-armed"
        mark_req = ram / "diag-mark.req"

        def arm32_ev(typ: int, code: int, value: int) -> bytes:
            return struct.pack("<IIHHi", 0, 0, typ, code, value)

        def arm32_key(code: int, value: int) -> bytes:
            return arm32_ev(1, code, value) + arm32_ev(0, 0, 0)

        key_backspace = 14
        key_nav = 102
        master_fd, slave_fd = os.openpty()
        os.set_inheritable(master_fd, False)
        os.set_inheritable(slave_fd, False)
        event1_mounted = False
        ig_ev: subprocess.Popen | None = None
        try:
            slave_path = os.ttyname(slave_fd)
            slave_rdev = os.fstat(slave_fd).st_rdev
            attrs = termios.tcgetattr(slave_fd)
            attrs[0] = 0  # iflag: raw binary input (no ICRNL/IXON/ISTRIP)
            attrs[1] = 0  # oflag: raw output
            attrs[2] = (
                (attrs[2] & ~(termios.CSIZE | termios.PARENB))
                | termios.CS8
                | termios.CLOCAL
                | termios.CREAD
            )
            attrs[3] = 0  # lflag: non-canonical, no ECHO, no ISIG
            attrs[6][termios.VMIN] = 1
            attrs[6][termios.VTIME] = 0
            termios.tcsetattr(slave_fd, termios.TCSANOW, attrs)

            event1.write_bytes(b"")
            subprocess.run(["mount", "--bind", slave_path, str(event1)], check=True)
            event1_mounted = True
            if kbd0.is_symlink() or kbd0.exists():
                kbd0.unlink()
            kbd0.symlink_to("event1")
            armed.write_bytes(b"")
            armed.chmod(0o600)
            mark_req.unlink(missing_ok=True)

            ig_ev = subprocess.Popen(
                [
                    "chroot",
                    str(chroot),
                    "/tmp/open-connect/sessions/session-usb1/ignition",
                    BOOT1,
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )

            # Wait deterministically until Thumb-2 ignition opens /dev/input/keyboard0 -> event1.
            open_deadline = time.monotonic() + 5.0
            dev_opened = False
            while time.monotonic() < open_deadline:
                assert ig_ev.poll() is None, f"ignition evdev exited early ({ig_ev.returncode})"
                fd_dir = Path(f"/proc/{ig_ev.pid}/fd")
                if fd_dir.is_dir():
                    for fd_entry in fd_dir.iterdir():
                        try:
                            st_fd = os.stat(fd_entry)
                        except OSError:
                            continue
                        if stat.S_ISCHR(st_fd.st_mode) and st_fd.st_rdev == slave_rdev:
                            dev_opened = True
                            break
                if dev_opened:
                    break
                time.sleep(0.05)
            assert dev_opened and ig_ev.poll() is None, (
                "unmodified Thumb-2 ignition did not open /dev/input/keyboard0 -> event1"
            )

            # 1) Short hold (< 2.5 s) must not trigger diag-mark.req.
            os.write(master_fd, arm32_key(key_backspace, 1))
            time.sleep(0.35)
            os.write(master_fd, arm32_key(key_backspace, 0))
            time.sleep(0.25)
            assert not mark_req.exists(), "short Back hold must not write diag-mark.req"

            # 2) Combo key mid-hold cancels hold; releasing combo key does not resurrect it.
            os.write(master_fd, arm32_key(key_backspace, 1))
            time.sleep(0.4)
            os.write(master_fd, arm32_key(key_nav, 1))
            time.sleep(0.2)
            os.write(master_fd, arm32_key(key_nav, 0))
            time.sleep(2.7)
            assert not mark_req.exists(), "combo key press must cancel solo Back hold"
            os.write(master_fd, arm32_key(key_backspace, 0))
            time.sleep(0.1)

            # 3) Valid solo 2.5 s KEY_BACKSPACE hold (with kernel autorepeat value=2) writes
            #    root-owned 0600 /tmp/open-connect/diag-mark.req with monotonic-ms decimal content.
            t_hold = time.monotonic()
            os.write(master_fd, arm32_key(key_backspace, 1))
            for _ in range(3):
                time.sleep(0.4)
                os.write(master_fd, arm32_key(key_backspace, 2))
            if time.monotonic() - t_hold < 2.2:
                assert not mark_req.exists(), (
                    "diag-mark.req must not fire before 2.5 s hold completes"
                )
            mark_deadline = t_hold + 5.0
            mark_text = ""
            while time.monotonic() < mark_deadline:
                assert ig_ev.poll() is None, (
                    f"ignition exited during mark hold ({ig_ev.returncode})"
                )
                if mark_req.exists():
                    mark_text = mark_req.read_text()
                    if mark_text.endswith("\n"):
                        break
                time.sleep(0.05)
            dt_fire = time.monotonic() - t_hold
            assert mark_text.endswith("\n"), (
                f"diag-mark.req was not written after 2.5 s solo Back hold (elapsed={dt_fire:.2f}s)"
            )
            assert dt_fire >= 2.3, f"diag-mark.req fired too early ({dt_fire:.2f}s)"
            st_req = mark_req.lstat()
            assert (
                stat.S_ISREG(st_req.st_mode)
                and (st_req.st_mode & 0o777) == 0o600
                and st_req.st_uid == 0
                and st_req.st_gid == 0
            ), st_req
            assert mark_text.strip().isdigit() and int(mark_text.strip()) > 0, repr(mark_text)
            os.write(master_fd, arm32_key(key_backspace, 0))
            time.sleep(0.1)

            # 4) Cooldown debounce (20 s) suppresses an immediate second full 2.8 s solo hold.
            mark_req.unlink()
            os.write(master_fd, arm32_key(key_backspace, 1))
            time.sleep(2.8)
            assert not mark_req.exists(), "20 s cooldown must suppress rapid double-trigger"
            os.write(master_fd, arm32_key(key_backspace, 0))

            # Clean shutdown when boot-id is unlinked.
            (ram / "boot-id").unlink()
            ig_ev.wait(timeout=5)
            assert ig_ev.returncode == 0, f"ignition evdev exited {ig_ev.returncode}"
            print(
                f"  [ARMv7 ignition evdev] Thumb-2 #367 solo Back hold ({dt_fire:.2f}s -> diag-mark.req), "
                "combo cancel & 20s cooldown debounce verified"
            )
        finally:
            try:
                if ig_ev is not None:
                    stop_proc(ig_ev)
                if (ram / "boot-id").is_symlink() or (ram / "boot-id").exists():
                    (ram / "boot-id").unlink()
                armed.unlink(missing_ok=True)
                mark_req.unlink(missing_ok=True)
                if kbd0.is_symlink() or kbd0.exists():
                    kbd0.unlink()
            finally:
                try:
                    if event1_mounted:
                        umount_quiet(event1)
                    event1.unlink(missing_ok=True)
                finally:
                    try:
                        os.close(master_fd)
                    finally:
                        os.close(slave_fd)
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
        assert not (ram / "feature/aa-density").exists()
        assert not (ram / "feature/aa-wireless.on").exists()
        assert not (ram / "feature/hud-nav.on").exists()
        assert not (ram / "feature/cp-unlimited-ui.on").exists()
        assert not (ram / "feature/aa-nms.so").exists()
        assert not (ram / "feature/aa-tcp.so").exists()
        assert not (ram / "feature/aap_service").exists()
        assert not (ram / "feature/usbmgr.so").exists()
        assert not (ram / "feature/prefer-wireless-cp.on").exists()
        assert not (ram / "feature/prefer-wireless-aa.on").exists()
        assert not (ram / "feature/prefer-wireless-all.on").exists()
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


ARMHF_STUB_SOURCES: dict[str, str] = {
    "blmjcicarplay.so": r"""
#define _GNU_SOURCE
#include <stddef.h>
#include <stdint.h>
#include <unistd.h>

typedef struct {
    size_t count;
    uint32_t last_item;
} stub_iap_queue_t;

static volatile int g_stub_usleep_rc;

size_t _ZNKSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4sizeEv(const void *q) {
    const stub_iap_queue_t *mq = (const stub_iap_queue_t *)q;
    return __atomic_load_n(&mq->count, __ATOMIC_ACQUIRE);
}

void _ZNSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4pushERKS0_(
    void *q, const void *item) {
    stub_iap_queue_t *mq = (stub_iap_queue_t *)q;
    mq->last_item = *(const uint32_t *)item;
    __atomic_add_fetch(&mq->count, 1u, __ATOMIC_RELEASE);
}

/* Real usleep@plt caller matching stock blmjcicarplay.so WifiTransportReadServer::run(). */
int stub_blmjcicarplay_usleep(unsigned int usec) {
    int rc = usleep(usec);
    g_stub_usleep_rc = rc;
    return rc;
}

static int g_stub_wcp_calls;
char *SerialID_BufGetWCP(
    char *buf,
    char *serial_id, uint32_t *serial_len,
    char *bt_mac, uint32_t *bt_mac_len,
    char *wf_mac, uint32_t *wf_mac_len,
    char *friendly_name, uint32_t *friendly_name_len,
    uint32_t *connect_mode, uint32_t *last_video,
    uint32_t *last_audio, uint32_t *connected_wcp) {
    ++g_stub_wcp_calls;
    (void)serial_id; (void)serial_len; (void)bt_mac; (void)bt_mac_len;
    (void)wf_mac; (void)wf_mac_len; (void)friendly_name; (void)friendly_name_len;
    (void)connect_mode; (void)last_video; (void)last_audio;
    if (connected_wcp) *connected_wcp = 0u;
    return buf ? (buf + 1) : NULL;
}

int stub_blm_wcp_calls(void) { return g_stub_wcp_calls; }
""",
    "libCarPlayClient.so": r"""
#include <stddef.h>
#include <stdint.h>
#include <string.h>

static int g_start_calls;
static void *g_start_handle;
static uint64_t g_start_dev_id;
static uint32_t g_start_words[9];
static void *g_start_cb;
static void *g_start_ctx;

static int g_limited_calls;
static void *g_limited_handle;
static int g_limited_val;

static int g_create_calls;
static void *g_create_out;
static const void *g_create_cfg;
static void *g_create_cbs[14];

int CarPlayCreate(void **out, const void *config, const void *callbacks) {
    ++g_create_calls;
    g_create_out = out;
    g_create_cfg = config;
    if (callbacks) {
        memcpy(g_create_cbs, callbacks, sizeof(g_create_cbs));
    }
    if (out) *out = (void *)0x4040;
    return 0;
}

int CarPlayStart(void *handle, uint64_t dev_id, const void *start_info,
                 void *cb, void *ctx) {
    ++g_start_calls;
    g_start_handle = handle;
    g_start_dev_id = dev_id;
    if (start_info) {
        memcpy(g_start_words, start_info, sizeof(g_start_words));
    }
    g_start_cb = cb;
    g_start_ctx = ctx;
    return 0x1234;
}

int CarPlayInputSetLimitedUI(void *handle, int limited_ui) {
    ++g_limited_calls;
    g_limited_handle = handle;
    g_limited_val = limited_ui;
    return 0x5678;
}

void stub_cp_client_get_start(int *calls, void **handle, uint64_t *dev_id,
                              uint32_t out_words[9], void **cb, void **ctx) {
    *calls = g_start_calls;
    *handle = g_start_handle;
    *dev_id = g_start_dev_id;
    memcpy(out_words, g_start_words, sizeof(g_start_words));
    *cb = g_start_cb;
    *ctx = g_start_ctx;
}

void stub_cp_client_get_limited(int *calls, void **handle, int *limited_ui) {
    *calls = g_limited_calls;
    *handle = g_limited_handle;
    *limited_ui = g_limited_val;
}

void stub_cp_client_get_create(int *calls, void **out_ptr, const void **cfg, void *cbs_out[14]) {
    *calls = g_create_calls;
    *out_ptr = g_create_out;
    *cfg = g_create_cfg;
    memcpy(cbs_out, g_create_cbs, sizeof(g_create_cbs));
}
""",
    "libjcidbus.so": r"""
#include <stdint.h>

static int g_sig_token;
static int g_create_calls;
static int g_ui32_calls;
static int g_bool_calls;
static int g_send_calls;
static int g_free_calls;

void *JCIDBUS_signal_create(const char *path, const char *iface, const char *name) {
    (void)path;
    (void)iface;
    (void)name;
    ++g_create_calls;
    return &g_sig_token;
}

int JCIDBUS_add_ui32_param(void *container, uint32_t val) {
    (void)container;
    (void)val;
    ++g_ui32_calls;
    return 0;
}

int JCIDBUS_add_boolean_param(void *container, uint32_t val) {
    (void)container;
    (void)val;
    ++g_bool_calls;
    return 0;
}

int JCIDBUS_signal_send(void *conn, void *sig) {
    (void)conn;
    (void)sig;
    ++g_send_calls;
    return 0;
}

void JCIDBUS_signal_free(void *sig) {
    (void)sig;
    ++g_free_calls;
}

void stub_jcidbus_counts(int *creates, int *ui32s, int *sends, int *frees) {
    *creates = g_create_calls;
    *ui32s = g_ui32_calls;
    *sends = g_send_calls;
    *frees = g_free_calls;
}
""",
    "libdevmgr_interface.so": r"""
#include <stdint.h>

static int g_open_calls;
static int g_settings_calls;

int eDevMgrRegisterProcess(void **proc_h_out, uint32_t svc_type,
                           const void *svc_cbs, void *user_ctx) {
    (void)svc_type;
    (void)svc_cbs;
    (void)user_ctx;
    if (proc_h_out) *proc_h_out = (void *)0x1001;
    return 1;
}

int eDevMgrRegisterMirroringCallback(void *proc_h, void *cbs, void *user_ctx) {
    (void)proc_h;
    (void)cbs;
    (void)user_ctx;
    return 1;
}

int eDevMgrOpenDevice(void *proc_h, void *dev_h) {
    (void)proc_h;
    (void)dev_h;
    ++g_open_calls;
    return 1;
}

int eDevMgrSessionStatusUpdate(void *proc_h, void *dev_h, const void *status) {
    (void)proc_h;
    (void)dev_h;
    (void)status;
    return 1;
}

int eDevMgrCloseDevice(void *proc_h, void *dev_h) {
    (void)proc_h;
    (void)dev_h;
    return 1;
}

int eDevMgrDeRegisterProcess(void *proc_h, uint32_t type) {
    (void)proc_h;
    (void)type;
    return 1;
}

int eDevMgriPodStartNaviRouteGuidenceUpdates(void *proc_h, void *dev_h, uint32_t comp_id) {
    (void)proc_h;
    (void)dev_h;
    (void)comp_id;
    return 1;
}

int eDevMgrGetDeviceSettings(void *proc_h, void *dev_h, uint32_t *settings) {
    (void)proc_h;
    (void)dev_h;
    if (settings) {
        settings[0] = 0u;
        settings[1] = 0u;
        settings[2] = 0u;
    }
    ++g_settings_calls;
    return 1;
}

int stub_devmgr_open_calls(void) { return g_open_calls; }
int stub_devmgr_settings_calls(void) { return g_settings_calls; }
""",
    "libdbus-1.so.3": r"""
#include <stddef.h>
#include <stdint.h>

void dbus_error_init(void *err) { (void)err; }
void dbus_error_free(void *err) { (void)err; }
uint32_t dbus_error_is_set(const void *err) { (void)err; return 0u; }
void *dbus_connection_open_private(const char *addr, void *err) {
    (void)addr;
    (void)err;
    return NULL;
}
void dbus_connection_close(void *conn) { (void)conn; }
void dbus_connection_unref(void *conn) { (void)conn; }
uint32_t dbus_connection_get_is_connected(void *conn) { (void)conn; return 0u; }
uint32_t dbus_connection_get_unix_fd(void *conn, int *fd) {
    (void)conn;
    if (fd) *fd = -1;
    return 0u;
}
uint32_t dbus_connection_send(void *conn, void *msg, uint32_t *serial) {
    (void)conn;
    (void)msg;
    (void)serial;
    return 0u;
}
void *dbus_connection_send_with_reply_and_block(void *conn, void *msg,
                                                int timeout_ms, void *err) {
    (void)conn;
    (void)msg;
    (void)timeout_ms;
    (void)err;
    return NULL;
}
uint32_t dbus_connection_has_messages_to_send(void *conn) { (void)conn; return 0u; }
uint32_t dbus_connection_read_write(void *conn, int timeout_ms) {
    (void)conn;
    (void)timeout_ms;
    return 0u;
}
void *dbus_connection_pop_message(void *conn) { (void)conn; return NULL; }
void *dbus_message_new_method_call(const char *dest, const char *path,
                                   const char *iface, const char *method) {
    (void)dest;
    (void)path;
    (void)iface;
    (void)method;
    return NULL;
}
void *dbus_message_new_signal(const char *path, const char *iface, const char *name) {
    (void)path;
    (void)iface;
    (void)name;
    return NULL;
}
void dbus_message_unref(void *msg) { (void)msg; }
int dbus_message_get_type(void *msg) { (void)msg; return 0; }
uint32_t dbus_message_is_signal(void *msg, const char *iface, const char *name) {
    (void)msg;
    (void)iface;
    (void)name;
    return 0u;
}
uint32_t dbus_message_is_method_call(void *msg, const char *iface, const char *method) {
    (void)msg;
    (void)iface;
    (void)method;
    return 0u;
}
const char *dbus_message_get_sender(void *msg) { (void)msg; return NULL; }
uint32_t dbus_message_iter_init(void *msg, void *iter) {
    (void)msg;
    (void)iter;
    return 0u;
}
int dbus_message_iter_get_arg_type(void *iter) { (void)iter; return 0; }
void dbus_message_iter_get_basic(void *iter, void *val) {
    (void)iter;
    (void)val;
}
uint32_t dbus_message_iter_next(void *iter) { (void)iter; return 0u; }
void dbus_message_iter_recurse(void *iter, void *sub) {
    (void)iter;
    (void)sub;
}
void dbus_message_iter_get_fixed_array(void *iter, void *val, int *n_elements) {
    (void)iter;
    (void)val;
    if (n_elements) *n_elements = 0;
}
void dbus_message_iter_init_append(void *msg, void *iter) {
    (void)msg;
    (void)iter;
}
uint32_t dbus_message_iter_open_container(void *iter, int type, const char *sig, void *sub) {
    (void)iter;
    (void)type;
    (void)sig;
    (void)sub;
    return 0u;
}
uint32_t dbus_message_iter_append_basic(void *iter, int type, const void *val) {
    (void)iter;
    (void)type;
    (void)val;
    return 0u;
}
uint32_t dbus_message_iter_append_fixed_array(void *iter, int elem_type,
                                              const void *val, int n_elements) {
    (void)iter;
    (void)elem_type;
    (void)val;
    (void)n_elements;
    return 0u;
}
uint32_t dbus_message_iter_close_container(void *iter, void *sub) {
    (void)iter;
    (void)sub;
    return 0u;
}
void dbus_message_iter_abandon_container(void *iter, void *sub) {
    (void)iter;
    (void)sub;
}
""",
    "svc-com-jci-cpp-devices.so": r"""
#include <stddef.h>

struct stub_udev {
    int refs;
    int type;
};

static struct stub_udev g_udev;
static int g_get_calls;
static int g_deref_calls;
static int g_send_calls;

void *_ZNK3com3jci3cpp7devices9Composite9getDeviceERKNS1_6common1OINS1_2io14FileDescriptorEEE(
    void *out, const void *self, const void *fd) {
    (void)self;
    (void)fd;
    ++g_get_calls;
    *(void **)out = g_udev.type ? &g_udev : NULL;
    return out;
}

void _ZN3com3jci3cpp6common6Object11dereferenceINS1_7devices9Composite7UdeviceEEEvRPT_(
    void **ptr) {
    ++g_deref_calls;
    --g_udev.refs;
    *ptr = NULL;
}

void _ZN3com3jci3cpp7devices9Composite7Udevice4sendERK11input_event(
    void *self, const void *ev) {
    (void)self;
    (void)ev;
    ++g_send_calls;
}

void *stub_devices_configure(int type, int refs) {
    g_udev.type = type;
    g_udev.refs = refs;
    return &g_udev;
}

void stub_devices_stats(int *gets, int *derefs, int *sends, int *refs) {
    *gets = g_get_calls;
    *derefs = g_deref_calls;
    *sends = g_send_calls;
    *refs = g_udev.refs;
}
""",
    "libCoreUtils.so": r"""
#include <stddef.h>
#include <stdint.h>

static int g_post_calls;
static size_t g_last_post_len;
static int g_sock_read_calls;
static int g_sock_write_calls;
static int g_ns_read_calls;

static const uint8_t g_fake_st_desc[24] = {
    0x05,0x0d, 0x09,0x04, 0xa1,0x01,
    0x05,0x0d, 0x09,0x22, 0xa1,0x02,
    0x09,0x33, 0x15,0x00, 0x25,0x01,
    0x75,0x08, 0x95,0x01, 0x81,0x02
};

unsigned long CFGetTypeID(const void *cf) {
    return (cf == (const void *)g_fake_st_desc) ? 2UL : 1UL;
}

unsigned long CFDataGetTypeID(void) { return 2UL; }

const uint8_t *CFDataGetBytePtr(const void *data) {
    return (data == (const void *)g_fake_st_desc) ? g_fake_st_desc : NULL;
}

long CFDataGetLength(const void *data) {
    return (data == (const void *)g_fake_st_desc) ? (long)sizeof(g_fake_st_desc) : 0L;
}

const void *stub_coreutils_touch_desc(void) {
    return (const void *)g_fake_st_desc;
}

int HIDDeviceSetProperty(void *dev, void *prop, void *qual, void *val) {
    (void)dev;
    (void)prop;
    (void)qual;
    (void)val;
    return 0;
}

int HIDDeregisterDevice(void *dev) {
    (void)dev;
    return 0;
}

int HIDDevicePostReport(void *dev, const void *report, size_t len) {
    (void)dev;
    (void)report;
    ++g_post_calls;
    g_last_post_len = len;
    return 0;
}

int SocketReadData(int fd, void *buf, size_t len, size_t *io_offset) {
    (void)fd;
    (void)buf;
    (void)len;
    ++g_sock_read_calls;
    if (io_offset) *io_offset += 1u;
    return 0;
}

int SocketWriteData(int fd, void *io_array, int *io_count) {
    (void)fd;
    (void)io_array;
    (void)io_count;
    ++g_sock_write_calls;
    return 0;
}

int SocketTransportRead(void *buf, size_t max_len, size_t *out_len, void *ctx) {
    (void)buf;
    (void)max_len;
    (void)ctx;
    if (out_len) *out_len = 0u;
    return 0;
}

int NetSocket_ReadInternal(void *sock, size_t min_len, size_t max_len, void *buf,
                           size_t *out_len, int flags, int32_t timeout_secs) {
    (void)min_len;
    (void)max_len;
    (void)buf;
    (void)flags;
    (void)timeout_secs;
    ++g_ns_read_calls;
    if (out_len) *out_len = (sock != NULL) ? 1u : 0u;
    return 0;
}

int NetSocket_GetNative(void *sock) {
    return (sock != NULL) ? (int)(intptr_t)sock : -1;
}

void stub_coreutils_stats(int *posts, size_t *last_len, int *sock_reads, int *ns_reads) {
    *posts = g_post_calls;
    *last_len = g_last_post_len;
    *sock_reads = g_sock_read_calls;
    *ns_reads = g_ns_read_calls;
}

int stub_coreutils_sock_writes(void) {
    return g_sock_write_calls;
}
""",
    "libAirPlay.so": r"""
#include <stddef.h>
#include <stdint.h>

static int g_delegate_calls;
static int g_cmd_calls;
static int g_screen_calls;
static void *g_screen_me;
static const void *g_screen_data;
static size_t g_screen_len;
static uint64_t g_screen_ticks;
static void *g_screen_opts;
static void *g_screen_comp;
static void *g_screen_ctx;

void AirPlayReceiverSessionSetDelegate(void *session, const void *delegate) {
    (void)session;
    (void)delegate;
    ++g_delegate_calls;
}

int AirPlayReceiverSessionSendCommand(void *session, void *cmd, void *done, void *ctx) {
    (void)session;
    (void)cmd;
    (void)done;
    (void)ctx;
    ++g_cmd_calls;
    return 0;
}

int ScreenStreamProcessData(void *me, const void *data, size_t len,
                            uint64_t display_ticks, void *options,
                            void *completion, void *ctx) {
    ++g_screen_calls;
    g_screen_me = me;
    g_screen_data = data;
    g_screen_len = len;
    g_screen_ticks = display_ticks;
    g_screen_opts = options;
    g_screen_comp = completion;
    g_screen_ctx = ctx;
    return 77;
}

void stub_airplay_stats(int *delegates, int *cmds) {
    *delegates = g_delegate_calls;
    *cmds = g_cmd_calls;
}

void stub_airplay_screen_stats(int *calls, void **me, const void **data, size_t *len,
                               uint64_t *ticks, void **opts, void **comp, void **ctx) {
    *calls = g_screen_calls;
    *me = g_screen_me;
    *data = g_screen_data;
    *len = g_screen_len;
    *ticks = g_screen_ticks;
    *opts = g_screen_opts;
    *comp = g_screen_comp;
    *ctx = g_screen_ctx;
}
""",
    "blmjciaapa.so": r"""
int stub_blmjciaapa_marker(void) { return 1; }
""",
    "libaap_interface.so": r"""
#include <stdint.h>

static int g_destroy_calls;

int aap_create_session(const char *xml, void *a1, void *cbs, void *handle_out) {
    (void)xml;
    (void)a1;
    (void)cbs;
    if (handle_out) *(void **)handle_out = (void *)0x2002;
    return 0;
}

int aap_start_session(void *handle, void *start_info) {
    (void)handle;
    (void)start_info;
    return 0;
}

int aap_stop_session(void *handle) {
    (void)handle;
    return 0;
}

int aap_destroy_session(void *handle) {
    (void)handle;
    ++g_destroy_calls;
    return 0;
}

int aap_send_stream_focus_state(void *handle, uint32_t stream_type,
                                uint32_t stream_state, uint8_t unsolicited) {
    (void)handle;
    (void)stream_type;
    (void)stream_state;
    (void)unsolicited;
    return 0;
}

int aap_send_touch_input(void *handle, const void *evt) {
    (void)handle;
    (void)evt;
    return 0;
}

int stub_aap_destroy_calls(void) { return g_destroy_calls; }
""",
    "blm_nms.so": r"""
#include <stdint.h>

static int g_nms_calls;
static int32_t g_last_mode;

int BLM_NMS_InterfaceWiFiModeChanged(void *conn, const char *dest,
                                     int32_t ifc_id, int32_t mode) {
    (void)conn;
    (void)dest;
    (void)ifc_id;
    ++g_nms_calls;
    g_last_mode = mode;
    return 77;
}

void stub_nms_stats(int *calls, int32_t *last_mode) {
    *calls = g_nms_calls;
    *last_mode = g_last_mode;
}
""",
    "svcjciusbmgr.so": r"""
int stub_svcjciusbmgr_marker(void) { return 1; }
""",
    "libudev.so.0": r"""
#include <stddef.h>

static int g_udev_dev_token;
static int g_recv_calls;
static int g_syspath_calls;

void *udev_device_unref(void *dev) { return dev; }
const char *udev_device_get_syspath(void *dev) { (void)dev; return "/sys/devices/usb1"; }
const char *udev_device_get_action(void *dev) { (void)dev; return "add"; }
const char *udev_device_get_subsystem(void *dev) { (void)dev; return "usb"; }
const char *udev_device_get_devtype(void *dev) { (void)dev; return "usb_device"; }
void *udev_device_get_parent_with_subsystem_devtype(
    void *dev, const char *sub, const char *dt) {
    (void)dev;
    (void)sub;
    (void)dt;
    return NULL;
}
const char *udev_device_get_sysattr_value(void *dev, const char *attr) {
    (void)dev;
    (void)attr;
    return NULL;
}
const char *udev_device_get_devnode(void *dev) { (void)dev; return NULL; }

int udev_monitor_get_fd(void *mon) {
    (void)mon;
    return -1;
}

void *udev_monitor_receive_device(void *mon) {
    (void)mon;
    ++g_recv_calls;
    return &g_udev_dev_token;
}

void *udev_device_new_from_syspath(void *udev, const char *syspath) {
    (void)udev;
    (void)syspath;
    ++g_syspath_calls;
    return &g_udev_dev_token;
}

void stub_udev_stats(int *recvs, int *syspaths) {
    *recvs = g_recv_calls;
    *syspaths = g_syspath_calls;
}
""",
    "libjcisettings_client.so": r"""
#include <stddef.h>
#include <stdint.h>

char *SerialID_BufGetWCP(
    char *buf,
    char *serial_id, uint32_t *serial_len,
    char *bt_mac, uint32_t *bt_mac_len,
    char *wf_mac, uint32_t *wf_mac_len,
    char *friendly_name, uint32_t *friendly_name_len,
    uint32_t *connect_mode, uint32_t *last_video,
    uint32_t *last_audio, uint32_t *connected_wcp) {
    (void)buf;
    (void)serial_id;
    (void)serial_len;
    (void)bt_mac;
    (void)bt_mac_len;
    (void)wf_mac;
    (void)wf_mac_len;
    (void)friendly_name;
    (void)friendly_name_len;
    (void)connect_mode;
    (void)last_video;
    (void)last_audio;
    (void)connected_wcp;
    return NULL;
}
""",
}

ARMHF_SO_RUNNER_C = r"""
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <dlfcn.h>
#include <errno.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <pthread.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#ifndef TCP_QUICKACK
#define TCP_QUICKACK 12
#endif

#define CHECK(cond)                                                                      \
    do {                                                                                 \
        if (!(cond)) {                                                                   \
            fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond);              \
            exit(1);                                                                     \
        }                                                                                \
    } while (0)

static uint64_t mono_ms(void) {
    struct timespec ts;
    CHECK(clock_gettime(CLOCK_MONOTONIC, &ts) == 0);
    return (uint64_t)ts.tv_sec * 1000ULL + (uint64_t)(ts.tv_nsec / 1000000L);
}

static void *must_dlopen(const char *dir, const char *name) {
    char path[512];
    int n = snprintf(path, sizeof(path), "%s/%s", dir, name);
    CHECK(n > 0 && (size_t)n < sizeof(path));
    void *h = dlopen(path, RTLD_NOW | RTLD_LOCAL);
    if (!h) {
        fprintf(stderr, "dlopen(%s) failed: %s\n", path, dlerror());
        exit(1);
    }
    return h;
}

static void *must_sym(void *h, const char *name) {
    void *p = dlsym(h, name);
    if (!p) {
        fprintf(stderr, "dlsym(%s) failed: %s\n", name, dlerror());
        exit(1);
    }
    return p;
}

static void *must_shim_sym(void *h, const char *shim_soname, const char *name) {
    void *p = must_sym(h, name);
    Dl_info dli;
    memset(&dli, 0, sizeof(dli));
    const char *slash = NULL;
    if (dladdr(p, &dli) == 0 || !dli.dli_fname ||
        (slash = strrchr(dli.dli_fname, '/')) == NULL ||
        strcmp(slash + 1, shim_soname) != 0) {
        fprintf(stderr, "dlsym(%s) resolved in %s, expected /%s\n",
                name, dli.dli_fname ? dli.dli_fname : "<null>", shim_soname);
        exit(1);
    }
    return p;
}

static int get_tcp_quickack(int fd) {
    int val = -1;
    socklen_t len = sizeof(val);
    CHECK(getsockopt(fd, IPPROTO_TCP, TCP_QUICKACK, &val, &len) == 0);
    CHECK(len == sizeof(val));
    return val;
}

static void set_tcp_quickack(int fd, int val) {
    CHECK(setsockopt(fd, IPPROTO_TCP, TCP_QUICKACK, &val, sizeof(val)) == 0);
}

static void make_loopback_tcp_pair(int *client_fd, int *server_fd) {
    int srv = socket(AF_INET, SOCK_STREAM, 0);
    CHECK(srv >= 0);
    struct sockaddr_in addr;
    memset(&addr, 0, sizeof(addr));
    addr.sin_family = AF_INET;
    addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    addr.sin_port = 0;
    CHECK(bind(srv, (struct sockaddr *)&addr, sizeof(addr)) == 0);
    socklen_t alen = sizeof(addr);
    CHECK(getsockname(srv, (struct sockaddr *)&addr, &alen) == 0);
    CHECK(listen(srv, 1) == 0);

    int cli = socket(AF_INET, SOCK_STREAM, 0);
    CHECK(cli >= 0);
    CHECK(connect(cli, (struct sockaddr *)&addr, sizeof(addr)) == 0);
    int acc = accept(srv, NULL, NULL);
    CHECK(acc >= 0);
    close(srv);
    *client_fd = cli;
    *server_fd = acc;
}

typedef struct {
    size_t count;
    uint32_t last_item;
} stub_iap_queue_t;

typedef size_t (*q_size_fn)(const void *);
typedef void (*q_push_fn)(void *, const void *);
typedef int (*stub_usleep_fn)(unsigned int);

typedef struct {
    pthread_mutex_t mu;
    pthread_cond_t cv;
    int ready;
    int go;
    q_push_fn push_fn;
    stub_iap_queue_t *q;
    uint32_t item;
    uint64_t push_ms;
} wake_ctx_t;

static void *iap_pusher_thread(void *arg) {
    wake_ctx_t *ctx = (wake_ctx_t *)arg;
    pthread_mutex_lock(&ctx->mu);
    ctx->ready = 1;
    pthread_cond_signal(&ctx->cv);
    while (!ctx->go) {
        pthread_cond_wait(&ctx->cv, &ctx->mu);
    }
    pthread_mutex_unlock(&ctx->mu);

    struct timespec ts = {0, 5000000L}; /* 5 ms so waiter parks in SYS_futex(FUTEX_WAIT_PRIVATE) */
    while (nanosleep(&ts, &ts) == -1) {
        CHECK(errno == EINTR);
    }
    __atomic_store_n(&ctx->push_ms, mono_ms(), __ATOMIC_RELEASE);
    ctx->push_fn(ctx->q, &ctx->item);
    return NULL;
}

static void test_carplay_dialog(const char *rel_dir) {
    void *h = must_dlopen(rel_dir, "carplay-dialog.so");

    q_size_fn q_size = (q_size_fn)(uintptr_t)must_shim_sym(
        h, "carplay-dialog.so", "_ZNKSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4sizeEv");
    q_push_fn q_push = (q_push_fn)(uintptr_t)must_shim_sym(
        h, "carplay-dialog.so", "_ZNSt5queueI19carplayIAPDataSet_sSt5dequeIS0_SaIS0_EEE4pushERKS0_");
    stub_usleep_fn stub_usleep = (stub_usleep_fn)(uintptr_t)must_shim_sym(
        h, "blmjcicarplay.so", "stub_blmjcicarplay_usleep");

    /* 1a. Real ARMv7 dl_iterate_phdr + PT_DYNAMIC GOT patch + 50 ms SYS_futex timeout. */
    stub_iap_queue_t q = {0u, 0u};
    CHECK(q_size(&q) == 0u);
    uint64_t t0 = mono_ms();
    CHECK(stub_usleep(1000u) == 0);
    uint64_t dt_idle = mono_ms() - t0;
    CHECK(dt_idle >= 35ULL && dt_idle < 2000ULL);

    /* Consumed slot: immediate second usleep(1000) without size()==0 forwards to libc usleep. */
    uint64_t t_unarmed = mono_ms();
    CHECK(stub_usleep(1000u) == 0);
    uint64_t dt_unarmed = mono_ms() - t_unarmed;
    CHECK(dt_unarmed < 35ULL);

    /* 1b. Zero lost wakeups (also warms q_push dlsym/JIT before 1c timed cross-thread wake):
     * push between size()==0 and usleep(1000) returns -EAGAIN immediately. */
    q.count = 0u;
    CHECK(q_size(&q) == 0u);
    uint32_t item_race = 0x99999999u;
    q_push(&q, &item_race);
    uint64_t t2 = mono_ms();
    CHECK(stub_usleep(1000u) == 0);
    uint64_t dt_race = mono_ms() - t2;
    CHECK(dt_race < 35ULL);
    CHECK(q.count == 1u && q.last_item == 0x99999999u);

    /* 1c. Cross-thread queue::push() wakes parked waiter via ARMv7 SYS_futex(FUTEX_WAKE_PRIVATE). */
    q.count = 0u;
    q.last_item = 0u;
    wake_ctx_t wctx;
    memset(&wctx, 0, sizeof(wctx));
    CHECK(pthread_mutex_init(&wctx.mu, NULL) == 0);
    CHECK(pthread_cond_init(&wctx.cv, NULL) == 0);
    wctx.push_fn = q_push;
    wctx.q = &q;
    wctx.item = 0x42424242u;

    pthread_t pusher;
    CHECK(pthread_create(&pusher, NULL, iap_pusher_thread, &wctx) == 0);
    pthread_mutex_lock(&wctx.mu);
    while (!wctx.ready) {
        pthread_cond_wait(&wctx.cv, &wctx.mu);
    }
    CHECK(q_size(&q) == 0u);
    wctx.go = 1;
    pthread_cond_signal(&wctx.cv);
    pthread_mutex_unlock(&wctx.mu);

    uint64_t t1 = mono_ms();
    CHECK(stub_usleep(1000u) == 0);
    uint64_t t_woke = mono_ms();
    /* Verify q_push() actually ran before stub_usleep() returned (no early/spurious return). */
    CHECK(__atomic_load_n(&q.count, __ATOMIC_ACQUIRE) == 1u);
    CHECK(pthread_join(pusher, NULL) == 0);
    pthread_cond_destroy(&wctx.cv);
    pthread_mutex_destroy(&wctx.mu);

    uint64_t push_ms = __atomic_load_n(&wctx.push_ms, __ATOMIC_ACQUIRE);
    CHECK(t_woke >= push_ms);
    uint64_t dt_wake_total = t_woke - t1;
    uint64_t dt_wake_after_push = t_woke - push_ms;
    CHECK(q.last_item == 0x42424242u);
    CHECK(dt_wake_total < 40ULL);
    CHECK(dt_wake_after_push < 35ULL);

    /* 1d. Non-1000 usleep(500) and size() > 0 passthrough call real libc usleep. */
    q.count = 0u;
    CHECK(q_size(&q) == 0u);
    uint64_t t3 = mono_ms();
    CHECK(stub_usleep(500u) == 0);
    uint64_t dt_500 = mono_ms() - t3;
    CHECK(dt_500 < 35ULL);

    q.count = 2u;
    CHECK(q_size(&q) == 2u);
    uint64_t t4 = mono_ms();
    CHECK(stub_usleep(1000u) == 0);
    uint64_t dt_nonempty = mono_ms() - t4;
    CHECK(dt_nonempty < 35ULL);

    /* 1e. dialog.c fail-open (warning.on absent -> forwards DisplayDialogSignal to stub). */
    typedef void *(*sig_create_fn)(const char *, const char *, const char *);
    typedef int (*sig_add_u32_fn)(void *, uint32_t);
    typedef int (*sig_send_fn)(void *, void *);
    typedef void (*sig_free_fn)(void *);
    typedef void (*jcidbus_counts_fn)(int *, int *, int *, int *);

    sig_create_fn sig_create =
        (sig_create_fn)(uintptr_t)must_shim_sym(h, "carplay-dialog.so", "JCIDBUS_signal_create");
    sig_add_u32_fn sig_add_u32 =
        (sig_add_u32_fn)(uintptr_t)must_shim_sym(h, "carplay-dialog.so", "JCIDBUS_add_ui32_param");
    sig_send_fn sig_send =
        (sig_send_fn)(uintptr_t)must_shim_sym(h, "carplay-dialog.so", "JCIDBUS_signal_send");
    sig_free_fn sig_free =
        (sig_free_fn)(uintptr_t)must_shim_sym(h, "carplay-dialog.so", "JCIDBUS_signal_free");
    jcidbus_counts_fn get_counts =
        (jcidbus_counts_fn)(uintptr_t)must_sym(h, "stub_jcidbus_counts");

    void *sig = sig_create("/com/jci/carplay", "com.jci.carplay", "DisplayDialogSignal");
    CHECK(sig != NULL);
    CHECK(sig_add_u32(sig, 1u) == 0);
    CHECK(sig_send((void *)0x1, sig) == 0);
    sig_free(sig);
    int jc_c = 0, jc_u = 0, jc_s = 0, jc_f = 0;
    get_counts(&jc_c, &jc_u, &jc_s, &jc_f);
    CHECK(jc_c == 1 && jc_u == 1 && jc_s == 1 && jc_f == 1);

    /* 1f. limited-ui.c fail-open (cp-unlimited-ui.on absent) + ARMv7 EABI 64-bit dev_id ABI. */
    typedef int (*cp_start_fn)(void *, uint64_t, const void *, void *, void *);
    typedef int (*cp_limited_fn)(void *, int);
    typedef void (*cp_get_start_fn)(int *, void **, uint64_t *, uint32_t[9], void **, void **);
    typedef void (*cp_get_limited_fn)(int *, void **, int *);

    cp_start_fn cp_start =
        (cp_start_fn)(uintptr_t)must_shim_sym(h, "carplay-dialog.so", "CarPlayStart");
    cp_limited_fn cp_limited = (cp_limited_fn)(uintptr_t)must_shim_sym(
        h, "carplay-dialog.so", "CarPlayInputSetLimitedUI");
    cp_get_start_fn cp_get_start =
        (cp_get_start_fn)(uintptr_t)must_sym(h, "stub_cp_client_get_start");
    cp_get_limited_fn cp_get_limited =
        (cp_get_limited_fn)(uintptr_t)must_sym(h, "stub_cp_client_get_limited");

    uint32_t sinfo[9] = {1u, 1u, 2u, 3u, 4u, 5u, 6u, 7u, 0xdeadbeefu};
    uint64_t want_dev = 0x1122334455667788ULL;
    void *want_h = (void *)0x1010;
    void *want_cb = (void *)0x2020;
    void *want_ctx = (void *)0x3030;
    CHECK(cp_start(want_h, want_dev, sinfo, want_cb, want_ctx) == 0x1234);

    int st_calls = 0;
    void *got_h = NULL, *got_cb = NULL, *got_ctx = NULL;
    uint64_t got_dev = 0ULL;
    uint32_t got_words[9] = {0};
    cp_get_start(&st_calls, &got_h, &got_dev, got_words, &got_cb, &got_ctx);
    CHECK(st_calls == 1 && got_h == want_h && got_dev == want_dev);
    CHECK(got_cb == want_cb && got_ctx == want_ctx);
    CHECK(got_words[0] == 1u && got_words[1] == 1u && got_words[8] == 0xdeadbeefu);

    CHECK(cp_limited(want_h, 1) == 0x5678);
    int lim_calls = 0, lim_val = -1;
    void *lim_h = NULL;
    cp_get_limited(&lim_calls, &lim_h, &lim_val);
    CHECK(lim_calls == 1 && lim_h == want_h && lim_val == 1);

    /* 1g. hud.c exports (all 6) & fail-open (hud-nav.on absent -> forwards cleanly). */
    static const char *const cp_hud_syms[] = {
        "eDevMgrRegisterProcess",
        "eDevMgrRegisterMirroringCallback",
        "eDevMgrOpenDevice",
        "eDevMgrSessionStatusUpdate",
        "eDevMgrCloseDevice",
        "eDevMgrDeRegisterProcess",
    };
    for (size_t i = 0u; i < sizeof(cp_hud_syms) / sizeof(cp_hud_syms[0]); ++i) {
        CHECK(must_shim_sym(h, "carplay-dialog.so", cp_hud_syms[i]) != NULL);
    }
    typedef int (*devmgr_open_fn)(void *, void *);
    typedef int (*devmgr_open_calls_fn)(void);
    devmgr_open_fn devmgr_open =
        (devmgr_open_fn)(uintptr_t)must_shim_sym(h, "carplay-dialog.so", "eDevMgrOpenDevice");
    devmgr_open_calls_fn devmgr_open_calls =
        (devmgr_open_calls_fn)(uintptr_t)must_sym(h, "stub_devmgr_open_calls");
    CHECK(devmgr_open((void *)0x1001, (void *)0x2002) == 1);
    CHECK(devmgr_open_calls() == 1);

    /* 1h. wcp-pair.c exports & fail-open (wireless.on absent -> forwards CarPlayCreate & SerialID_BufGetWCP). */
    typedef int (*cp_create_fn)(void **, const void *, const void *);
    typedef void (*cp_get_create_fn)(int *, void **, const void **, void *[14]);
    typedef char *(*wcp_bufget_fn)(
        char *, char *, uint32_t *, char *, uint32_t *, char *, uint32_t *,
        char *, uint32_t *, uint32_t *, uint32_t *, uint32_t *, uint32_t *);
    typedef int (*blm_wcp_calls_fn)(void);
    cp_create_fn cp_create =
        (cp_create_fn)(uintptr_t)must_shim_sym(h, "carplay-dialog.so", "CarPlayCreate");
    cp_get_create_fn cp_get_create =
        (cp_get_create_fn)(uintptr_t)must_sym(h, "stub_cp_client_get_create");
    wcp_bufget_fn wcp_bufget =
        (wcp_bufget_fn)(uintptr_t)must_shim_sym(h, "carplay-dialog.so", "SerialID_BufGetWCP");
    blm_wcp_calls_fn blm_wcp_calls =
        (blm_wcp_calls_fn)(uintptr_t)must_sym(h, "stub_blm_wcp_calls");

    void *cp_out = NULL;
    void *in_cbs[14] = {0};
    in_cbs[1] = (void *)0x5050;
    CHECK(cp_create(&cp_out, (void *)0x6060, in_cbs) == 0);
    CHECK(cp_out == (void *)0x4040);
    int cr_calls = 0;
    void *cr_out = NULL;
    const void *cr_cfg = NULL;
    void *got_cbs[14] = {0};
    cp_get_create(&cr_calls, &cr_out, &cr_cfg, got_cbs);
    CHECK(cr_calls == 1 && cr_out == &cp_out && cr_cfg == (void *)0x6060 && got_cbs[1] == (void *)0x5050);

    char wbuf[8] = {0};
    uint32_t cw = 99u;
    CHECK(wcp_bufget(wbuf, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, &cw) == wbuf + 1);
    CHECK(cw == 0u && blm_wcp_calls() == 1);

    printf("  [ARMv7 carplay-dialog.so] iap-idle GOT patch + futex wait=%llums wake=%llums "
           "(post-push=%llums) + dialog/limited-ui/hud/wcp-pair fail-open OK\n",
           (unsigned long long)dt_idle,
           (unsigned long long)dt_wake_total,
           (unsigned long long)dt_wake_after_push);
}

static void test_touch_disable(const char *rel_dir) {
    void *h = must_dlopen(rel_dir, "touch-disable.so");
    typedef void *(*get_dev_fn)(void *, const void *, const void *);
    typedef void (*udev_send_fn)(void *, const void *);
    typedef void *(*cfg_fn)(int, int);
    typedef void (*stats_fn)(int *, int *, int *, int *);

    get_dev_fn get_dev = (get_dev_fn)(uintptr_t)must_shim_sym(
        h,
        "touch-disable.so",
        "_ZNK3com3jci3cpp7devices9Composite9getDeviceERKNS1_6common1OINS1_2io14FileDescriptorEEE");
    udev_send_fn udev_send = (udev_send_fn)(uintptr_t)must_shim_sym(
        h, "touch-disable.so", "_ZN3com3jci3cpp7devices9Composite7Udevice4sendERK11input_event");
    cfg_fn cfg = (cfg_fn)(uintptr_t)must_sym(h, "stub_devices_configure");
    stats_fn stats = (stats_fn)(uintptr_t)must_sym(h, "stub_devices_stats");

    /* Non-ABS input device (type=1): forwarded and retained. */
    void *dev = cfg(1, 1);
    void *out = NULL;
    CHECK(get_dev(&out, (void *)0x11, (void *)0x22) == &out);
    CHECK(out == dev);
    udev_send(dev, (void *)0x33);
    int gets = 0, derefs = 0, sends = 0, refs = -1;
    stats(&gets, &derefs, &sends, &refs);
    CHECK(gets == 1 && derefs == 0 && sends == 1 && refs == 1);

    /* EV_ABS touchscreen device (type=3): dereferenced and send suppressed. */
    dev = cfg(3, 1);
    out = (void *)0x1;
    CHECK(get_dev(&out, (void *)0x11, (void *)0x22) == &out);
    CHECK(out == NULL);
    udev_send(dev, (void *)0x33);
    stats(&gets, &derefs, &sends, &refs);
    CHECK(gets == 2 && derefs == 1 && sends == 1 && refs == 0);
    printf("  [ARMv7 touch-disable.so] RTLD_NOW + non-ABS forward + EV_ABS deref/suppress OK\n");
}

static void test_carplay_touch(const char *rel_dir) {
    void *h = must_dlopen(rel_dir, "carplay-touch.so");
    static const char *const cp_touch_syms[] = {
        "HIDDeviceSetProperty",
        "HIDDeregisterDevice",
        "HIDDevicePostReport",
        "AirPlayReceiverSessionSetDelegate",
        "AirPlayReceiverSessionSendCommand",
        "SocketReadData",
        "SocketWriteData",
        "SocketTransportRead",
        "NetSocket_ReadInternal",
        "ScreenStreamProcessData",
    };
    for (size_t i = 0u; i < sizeof(cp_touch_syms) / sizeof(cp_touch_syms[0]); ++i) {
        CHECK(must_shim_sym(h, "carplay-touch.so", cp_touch_syms[i]) != NULL);
    }

    typedef int (*set_prop_fn)(void *, void *, void *, void *);
    typedef int (*dereg_fn)(void *);
    typedef int (*post_fn)(void *, const void *, size_t);
    typedef int (*sock_read_fn)(int, void *, size_t, size_t *);
    typedef int (*sock_write_fn)(int, void *, int *);
    typedef int (*ns_read_fn)(void *, size_t, size_t, void *, size_t *, int, int32_t);
    typedef int (*ap_cmd_fn)(void *, void *, void *, void *);
    typedef int (*screen_data_fn)(void *, const void *, size_t, uint64_t, void *, void *, void *);
    typedef void (*cu_stats_fn)(int *, size_t *, int *, int *);
    typedef int (*cu_swrites_fn)(void);
    typedef const void *(*cu_desc_fn)(void);
    typedef void (*ap_stats_fn)(int *, int *);
    typedef void (*ap_screen_stats_fn)(int *, void **, const void **, size_t *,
                                       uint64_t *, void **, void **, void **);

    set_prop_fn set_prop = (set_prop_fn)(uintptr_t)must_shim_sym(h, "carplay-touch.so", "HIDDeviceSetProperty");
    dereg_fn dereg = (dereg_fn)(uintptr_t)must_shim_sym(h, "carplay-touch.so", "HIDDeregisterDevice");
    post_fn post = (post_fn)(uintptr_t)must_shim_sym(h, "carplay-touch.so", "HIDDevicePostReport");
    sock_read_fn sock_read =
        (sock_read_fn)(uintptr_t)must_shim_sym(h, "carplay-touch.so", "SocketReadData");
    sock_write_fn sock_write =
        (sock_write_fn)(uintptr_t)must_shim_sym(h, "carplay-touch.so", "SocketWriteData");
    ns_read_fn ns_read =
        (ns_read_fn)(uintptr_t)must_shim_sym(h, "carplay-touch.so", "NetSocket_ReadInternal");
    ap_cmd_fn ap_cmd = (ap_cmd_fn)(uintptr_t)must_shim_sym(
        h, "carplay-touch.so", "AirPlayReceiverSessionSendCommand");
    screen_data_fn screen_data = (screen_data_fn)(uintptr_t)must_shim_sym(
        h, "carplay-touch.so", "ScreenStreamProcessData");
    cu_stats_fn cu_stats = (cu_stats_fn)(uintptr_t)must_sym(h, "stub_coreutils_stats");
    cu_swrites_fn cu_swrites = (cu_swrites_fn)(uintptr_t)must_sym(h, "stub_coreutils_sock_writes");
    cu_desc_fn cu_desc = (cu_desc_fn)(uintptr_t)must_sym(h, "stub_coreutils_touch_desc");
    ap_stats_fn ap_stats = (ap_stats_fn)(uintptr_t)must_sym(h, "stub_airplay_stats");
    ap_screen_stats_fn ap_screen_stats =
        (ap_screen_stats_fn)(uintptr_t)must_sym(h, "stub_airplay_screen_stats");

    /* Fail-open HIDDevicePostReport for unregistered device. */
    uint8_t rep[5] = {1u, 2u, 3u, 4u, 5u};
    CHECK(post((void *)0x9999, rep, sizeof(rep)) == 0);

    /* Register touch device -> starts flusher_main + resampler_main & enables SocketWriteData AC_VO path. */
    void *tdev = (void *)0x7777;
    CHECK(set_prop(tdev, (void *)0x1, NULL, (void *)(uintptr_t)cu_desc()) == 0);

    /* Real loopback TCP socket proves ARMv7 svc #0 one-shot TCP_QUICKACK (1 -> 0) and
     * SocketWriteData getsockopt(SO_TYPE)/getsockname loopback skip (IP_TOS stays 0). */
    int cli = -1, srv = -1;
    make_loopback_tcp_pair(&cli, &srv);
    uint8_t buf[16] = {0};
    size_t io_off = 0u;
    set_tcp_quickack(cli, 1);
    CHECK(get_tcp_quickack(cli) == 1);
    CHECK(sock_read(cli, buf, sizeof(buf), &io_off) == 0 && io_off == 1u);
    CHECK(get_tcp_quickack(cli) == 0);

    int ioc = 1;
    int tos_val = -1;
    socklen_t tos_len = sizeof(tos_val);
    CHECK(sock_write(cli, buf, &ioc) == 0);
    CHECK(getsockopt(cli, IPPROTO_IP, IP_TOS, &tos_val, &tos_len) == 0 && (tos_val & 0xFC) == 0);

    size_t ns_out = 0u;
    set_tcp_quickack(cli, 1);
    CHECK(get_tcp_quickack(cli) == 1);
    CHECK(ns_read((void *)(intptr_t)cli, 1u, sizeof(buf), buf, &ns_out, 0, 1) == 0 && ns_out == 1u);
    CHECK(get_tcp_quickack(cli) == 0);
    close(cli);
    close(srv);

    /* Exercise ARMv7 resampler DOWN -> MOVE -> UP (real clock_gettime / clock_nanosleep) & deregister. */
    uint8_t dn[5] = {1u, 100u, 0u, 100u, 0u};
    uint8_t mv[5] = {1u, 120u, 0u, 100u, 0u};
    uint8_t up[5] = {0u, 120u, 0u, 100u, 0u};
    CHECK(post(tdev, dn, sizeof(dn)) == 0);
    CHECK(post(tdev, mv, sizeof(mv)) == 0);
    CHECK(post(tdev, up, sizeof(up)) == 0);
    CHECK(dereg(tdev) == 0);

    CHECK(ap_cmd((void *)0x1, (void *)0x2, NULL, NULL) == 0);
    /* Verify ARMv7 AAPCS 7-arg forwarding (64-bit aligned display_ticks + 3 stack args). */
    static const uint8_t fake_frame[8] = {0u, 0u, 0u, 1u, 0x65u, 0x88u, 0x84u, 0x21u};
    CHECK(screen_data((void *)0x1111, fake_frame, sizeof(fake_frame),
                      0x1122334455667788ULL, (void *)0x2222, (void *)0x3333, (void *)0x4444) == 77);
    int sc_calls = 0;
    void *sc_me = NULL, *sc_opts = NULL, *sc_comp = NULL, *sc_ctx = NULL;
    const void *sc_data = NULL;
    size_t sc_len = 0u;
    uint64_t sc_ticks = 0u;
    ap_screen_stats(&sc_calls, &sc_me, &sc_data, &sc_len, &sc_ticks, &sc_opts, &sc_comp, &sc_ctx);
    CHECK(sc_calls == 1 && sc_me == (void *)0x1111 && sc_data == fake_frame &&
          sc_len == sizeof(fake_frame) && sc_ticks == 0x1122334455667788ULL &&
          sc_opts == (void *)0x2222 && sc_comp == (void *)0x3333 && sc_ctx == (void *)0x4444);
    int posts = 0, sreads = 0, nsreads = 0, dels = 0, cmds = 0;
    size_t last_len = 0u;
    cu_stats(&posts, &last_len, &sreads, &nsreads);
    ap_stats(&dels, &cmds);
    CHECK(posts >= 4 && last_len == sizeof(rep) && sreads == 1 && nsreads == 1 && cu_swrites() == 1);
    CHECK(dels == 0 && cmds == 1);
    printf("  [ARMv7 carplay-touch.so] RTLD_NOW + fail-open HID + resampler + svc #0 QUICKACK/AC_VO + ScreenStreamProcessData 7-arg EABI OK\n");
}

static void test_aa_nms_and_tcp(const char *rel_dir) {
    void *h_nms = must_dlopen(rel_dir, "aa-nms.so");
    typedef int (*nms_fn)(void *, const char *, int32_t, int32_t);
    typedef void (*nms_stats_fn)(int *, int32_t *);
    nms_fn nms_mode = (nms_fn)(uintptr_t)must_shim_sym(
        h_nms, "aa-nms.so", "BLM_NMS_InterfaceWiFiModeChanged");
    nms_stats_fn nms_stats = (nms_stats_fn)(uintptr_t)must_sym(h_nms, "stub_nms_stats");

    /* mode == 2 (wlan0 AP) is suppressed; mode == 1 forwards cleanly to blm_nms.so. */
    CHECK(nms_mode((void *)0x1, "dest", 100, 2) == 0);
    int calls = -1;
    int32_t last_mode = -1;
    nms_stats(&calls, &last_mode);
    CHECK(calls == 0);

    CHECK(nms_mode((void *)0x1, "dest", 100, 1) == 77);
    nms_stats(&calls, &last_mode);
    CHECK(calls == 1 && last_mode == 1);

    /* Verify aa-tcp.so loads cleanly under RTLD_NOW and exports recv itself. */
    void *h_tcp = must_dlopen(rel_dir, "aa-tcp.so");
    CHECK(must_shim_sym(h_tcp, "aa-tcp.so", "recv") != NULL);
    printf("  [ARMv7 aa-nms.so + aa-tcp.so] RTLD_NOW + AP-mode suppress + client forward OK\n");
}

static void test_aa_and_usbmgr(const char *rel_dir) {
    void *h_aa = must_dlopen(rel_dir, "aa.so");
    static const char *const aa_syms[] = {
        "aap_create_session",
        "aap_start_session",
        "aap_stop_session",
        "aap_destroy_session",
        "aap_send_stream_focus_state",
        "aap_send_touch_input",
        "eDevMgrRegisterProcess",
        "eDevMgrGetDeviceSettings",
        "JCIDBUS_signal_create",
        "JCIDBUS_add_boolean_param",
        "JCIDBUS_signal_send",
        "JCIDBUS_signal_free",
    };
    for (size_t i = 0u; i < sizeof(aa_syms) / sizeof(aa_syms[0]); ++i) {
        CHECK(must_shim_sym(h_aa, "aa.so", aa_syms[i]) != NULL);
    }

    typedef int (*aap_destroy_fn)(void *);
    typedef int (*aap_destroy_calls_fn)(void);
    typedef int (*dm_settings_fn)(void *, void *, uint32_t *);
    typedef int (*dm_settings_calls_fn)(void);
    aap_destroy_fn aap_destroy =
        (aap_destroy_fn)(uintptr_t)must_shim_sym(h_aa, "aa.so", "aap_destroy_session");
    aap_destroy_calls_fn aap_destroy_calls =
        (aap_destroy_calls_fn)(uintptr_t)must_sym(h_aa, "stub_aap_destroy_calls");
    dm_settings_fn dm_settings =
        (dm_settings_fn)(uintptr_t)must_shim_sym(h_aa, "aa.so", "eDevMgrGetDeviceSettings");
    dm_settings_calls_fn dm_settings_calls =
        (dm_settings_calls_fn)(uintptr_t)must_sym(h_aa, "stub_devmgr_settings_calls");

    void *fake_handle = (void *)0x2002;
    CHECK(aap_destroy(&fake_handle) == 0);
    CHECK(aap_destroy_calls() == 1);
    uint32_t settings[3] = {9u, 9u, 9u};
    CHECK(dm_settings((void *)0x1, (void *)0x2, settings) == 1);
    CHECK(dm_settings_calls() == 1 && settings[0] == 0u);

    void *h_usb = must_dlopen(rel_dir, "usbmgr.so");
    CHECK(must_shim_sym(h_usb, "usbmgr.so", "SerialID_BufGetWCP") != NULL);
    typedef void *(*udev_recv_fn)(void *);
    typedef void *(*udev_sys_fn)(void *, const char *);
    typedef void (*udev_stats_fn)(int *, int *);
    udev_recv_fn udev_recv =
        (udev_recv_fn)(uintptr_t)must_shim_sym(h_usb, "usbmgr.so", "udev_monitor_receive_device");
    udev_sys_fn udev_sys =
        (udev_sys_fn)(uintptr_t)must_shim_sym(h_usb, "usbmgr.so", "udev_device_new_from_syspath");
    udev_stats_fn udev_stats = (udev_stats_fn)(uintptr_t)must_sym(h_usb, "stub_udev_stats");

    CHECK(udev_recv((void *)0x1) != NULL);
    CHECK(udev_sys((void *)0x1, "/sys/devices/usb1") != NULL);
    int recvs = 0, syspaths = 0;
    udev_stats(&recvs, &syspaths);
    CHECK(recvs == 1 && syspaths == 1);
    printf("  [ARMv7 aa.so + usbmgr.so] RTLD_NOW (all 61+28 symbols) + fail-open forward OK\n");
}

static void test_aa_tcp_preload(void) {
    /* Verify LD_PRELOAD=aa-tcp.so interposes recv() and performs one-shot TCP_QUICKACK (1 -> 0) via svc #0. */
    CHECK(must_shim_sym(RTLD_DEFAULT, "aa-tcp.so", "recv") != NULL);

    int cli = -1, srv = -1;
    make_loopback_tcp_pair(&cli, &srv);
    const char msg[] = "quickack";
    CHECK(send(srv, msg, sizeof(msg) - 1u, 0) == (ssize_t)(sizeof(msg) - 1u));
    struct pollfd pfd;
    pfd.fd = cli;
    pfd.events = POLLIN;
    pfd.revents = 0;
    CHECK(poll(&pfd, 1, 2000) == 1 && (pfd.revents & POLLIN) != 0);

    set_tcp_quickack(cli, 1);
    CHECK(get_tcp_quickack(cli) == 1);
    char buf[16] = {0};
    ssize_t n = recv(cli, buf, sizeof(msg) - 1u, 0);
    CHECK(n == (ssize_t)(sizeof(msg) - 1u));
    CHECK(memcmp(buf, msg, sizeof(msg) - 1u) == 0);
    CHECK(get_tcp_quickack(cli) == 0);
    close(cli);
    close(srv);
    printf("  [ARMv7 aa-tcp.so LD_PRELOAD] interposed recv() + svc #0 one-shot TCP_QUICKACK (1->0) OK\n");
}

int main(int argc, char **argv) {
    if (argc == 2 && strcmp(argv[1], "--aa-tcp-preload") == 0) {
        test_aa_tcp_preload();
        return 0;
    }
    CHECK(argc == 2);
    const char *rel_dir = argv[1];
    test_carplay_dialog(rel_dir);
    test_touch_disable(rel_dir);
    test_carplay_touch(rel_dir);
    test_aa_nms_and_tcp(rel_dir);
    test_aa_and_usbmgr(rel_dir);
    return 0;
}
"""


def part_d_armv7_so_shims(work: Path, release_dir: Path, qemu: Path) -> None:
    """Part D: Execute unmodified `make release` ARMv7 hard-float `.so` shims under qemu-arm."""
    print("=== Part D: Unmodified ARMv7 .so Shim Execution Harness under qemu-arm ===")
    cc = find_armhf_cc()
    sysroot = find_armhf_sysroot()

    # Fail-open checks expect no stale Open Connect feature flag files on the host rootfs.
    for flag in (
        "warning.on",
        "wireless.on",
        "cp-unlimited-ui.on",
        "hud-nav.on",
        "aa-density",
        "aa-touch.on",
        "aa-wireless.on",
        "prefer-wireless-cp.on",
        "prefer-wireless-aa.on",
        "prefer-wireless-all.on",
    ):
        flag_path = Path("/tmp/open-connect/feature") / flag
        assert not flag_path.exists(), f"unexpected host feature flag present: {flag_path}"

    so_work = work / "part-d-so"
    src_dir = so_work / "src"
    stubs_dir = so_work / "stubs"
    src_dir.mkdir(parents=True, mode=0o755)
    stubs_dir.mkdir(parents=True, mode=0o755)

    armhf_cflags = [
        "-march=armv7-a",
        "-marm",
        "-mfloat-abi=hard",
        "-mfpu=vfpv3",
        "-O2",
        "-U_FORTIFY_SOURCE",
        "-Wall",
        "-Wextra",
        "-Werror",
    ]

    for soname, c_src in ARMHF_STUB_SOURCES.items():
        stem = soname.replace(".", "_").replace("-", "_")
        c_file = src_dir / f"stub_{stem}.c"
        c_file.write_text(c_src.lstrip("\n"))
        so_out = stubs_dir / soname
        cmd = [
            cc,
            *armhf_cflags,
            "-fPIC",
            "-shared",
            "-Wl,-z,norelro",
            "-Wl,-z,lazy",
            f"-Wl,-soname,{soname}",
            str(c_file),
            "-o",
            str(so_out),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if res.returncode != 0:
            raise RuntimeError(f"failed compiling ARMv7 stub {soname}:\n{res.stdout}{res.stderr}")
        so_out.chmod(0o755)

    # Confirm stub blmjcicarplay.so matches Mazda v74 writable non-RELRO usleep@plt layout.
    readelf = shutil.which("llvm-readelf") or shutil.which("readelf")
    assert readelf is not None, "missing llvm-readelf / readelf to verify blmjcicarplay.so layout"
    report = subprocess.check_output(
        [readelf, "-l", "-r", str(stubs_dir / "blmjcicarplay.so")],
        text=True,
    )
    assert "GNU_RELRO" not in report, f"stub blmjcicarplay.so must not have PT_GNU_RELRO:\n{report}"
    assert any("R_ARM_JUMP_SLOT" in ln and "usleep" in ln for ln in report.splitlines()), (
        f"stub blmjcicarplay.so missing R_ARM_JUMP_SLOT for usleep:\n{report}"
    )

    runner_c = src_dir / "so_runner.c"
    runner_c.write_text(ARMHF_SO_RUNNER_C.lstrip("\n"))
    runner_bin = so_work / "so-runner"
    r_cc = subprocess.run(
        [cc, *armhf_cflags, str(runner_c), "-pthread", "-ldl", "-o", str(runner_bin)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if r_cc.returncode != 0:
        raise RuntimeError(f"failed compiling ARMv7 .so runner:\n{r_cc.stdout}{r_cc.stderr}")
    runner_bin.chmod(0o755)

    ld_path = f"{stubs_dir}:{release_dir}"
    r_run = subprocess.run(
        [
            str(qemu),
            "-L",
            str(sysroot),
            "-E",
            f"LD_LIBRARY_PATH={ld_path}",
            str(runner_bin),
            str(release_dir),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if r_run.stdout:
        print(r_run.stdout, end="")
    if r_run.returncode != 0:
        raise RuntimeError(
            f"ARMv7 .so shim runner failed (rc={r_run.returncode}):\n{r_run.stdout}{r_run.stderr}"
        )

    r_preload = subprocess.run(
        [
            str(qemu),
            "-L",
            str(sysroot),
            "-E",
            f"LD_LIBRARY_PATH={ld_path}",
            "-E",
            f"LD_PRELOAD={release_dir / 'aa-tcp.so'}",
            str(runner_bin),
            "--aa-tcp-preload",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if r_preload.stdout:
        print(r_preload.stdout, end="")
    if r_preload.returncode != 0:
        raise RuntimeError(
            f"ARMv7 aa-tcp.so LD_PRELOAD check failed (rc={r_preload.returncode}):\n"
            f"{r_preload.stdout}{r_preload.stderr}"
        )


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
        part_d_armv7_so_shims(work, release_dir, qemu)

    print("ALL ARMv7 qemu-arm + .so shims + BusyBox + tmpfs checks PASSED!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

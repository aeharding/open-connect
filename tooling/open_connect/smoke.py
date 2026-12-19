"""Repeatable 1-command cmu-bench pre-release hardware smoke suite (``oc bench smoke``).

Dry-run by default unless ``--live`` is supplied (never touches hardware, SSH,
serial ports, camera, locks, or bundle paths during dry-run).

Live mode stages and installs a verified release USB zip over SSH (or verifies
an already-installed CMU with ``--skip-install``), executes a cold ACC boot
(optionally sampling FNIRSI DPS-150 sleep current ``< 0.15 A``), syncs the RAM
clock, verifies rootfs RO mount, OC1 record & 3->2 trial budget, snapshot
integrity, IRQ 55 CPU1 affinity, mapped ``carplay-dialog.so`` / ``aa.so`` /
``usbmgr.so`` shims, ``ignition`` running without ``EVIOCGRAB`` on
``/dev/input/event1``, live ``POST /control`` ``aa|transport|-|-`` JSON,
``session.sh --diag-body`` (``diag_rc=0``, ``err_bytes=0``), plus optional
``--check-wcp``, ``--snap-cam``, and ``--factory-reset`` (#56) checks.

Guaranteed safety: unless ``--keep-acc-on`` is explicitly passed, ACC is ALWAYS
restored OFF in a ``finally:`` block (converting ``SIGTERM`` to
``KeyboardInterrupt``), reporting ``acc_left_on: true`` with exit code ``2`` if
ACC OFF cleanup fails.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shlex
import signal
import stat
import subprocess
import sys
import tarfile
import time
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from open_connect.capture import CaptureError, capture_snapshot
from open_connect.ops import (
    DEFAULT_SSH_CONFIG_REL,
    DEFAULT_SSH_HOST,
    REMOTE_ENV,
    UUID_RE,
    _terminate_and_reap,
    build_ssh_command,
    discover_relay_port,
    parse_boot_id,
    parse_uptime,
    resolve_default_ssh_config,
    run_ssh,
    run_ssh_bytes,
    send_relay_state,
    sync_time_once,
    utc_now,
    validate_host,
)
from open_connect.power import (
    DPS150_SLEEP_CURRENT_A,
    Dps150Client,
    LockError,
    PowerError,
    ResourceLock,
    _install_sigterm_as_keyboard_interrupt,
    discover_dps150_port,
)

HEX32_RE = re.compile(r"^[a-f0-9]{32}$")
HEX64_RE = re.compile(r"^[a-f0-9]{64}$")
LEAF_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]{0,61}$")
MANIFEST_LINE_RE = re.compile(r"^([a-f0-9]{64})  ([A-Za-z0-9][A-Za-z0-9._-]{0,127})$")

MAX_ZIP_BYTES = 64 * 1024 * 1024
MAX_MANIFEST_BYTES = 65536
MAX_MEMBER_BYTES = 4 * 1024 * 1024
MAX_MANIFEST_ENTRIES = 64

FACTORY_RESET_NUM_RE = re.compile(r"[0-9]{1,18}\r?\n?")
OC2_SERVICE_ID_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
OC2_REQUIRED_KEYS = frozenset(
    {"package", "touch", "warning", "nvram", "metadata", "base", "wireless", "service-ids"}
)
OC2_OPTIONAL_BIT_KEYS = frozenset(
    {
        "aa-touch",
        "aa-wireless",
        "carplay-autoshow",
        "carplay-enhanced",
        "carplay-hd",
        "source-order",
        "menu-loop",
        "hold-scroll",
        "hud-nav",
    }
)
OC2_RESERVED_SERVICE_IDS = frozenset(
    {
        "aa-density",
        "aa-touch",
        "aa-wireless",
        "hud-nav",
        "prefer-wireless",
        "touch",
        "warning",
        "base",
        "wireless",
        "uart",
        "ssh",
        "carplay-autoshow",
        "carplay-enhanced",
        "carplay-hd",
        "source-order",
        "menu-loop",
        "hold-scroll",
    }
)

REQUIRED_RELEASE_FILES = frozenset(
    {
        "api",
        "boot-select",
        "flush",
        "ignition",
        "install",
        "service.sh",
        "session.sh",
        "VERSION",
    }
)
EXECUTABLE_PAYLOAD_FILES = frozenset({"api", "boot-select", "flush", "ignition", "install"})

OC_DATA_DIR = "/tmp/mnt/data_persist/open-connect"
OC_RAM_DIR = "/tmp/open-connect"
FACTORY_RESET_NUM_PATH = "/tmp/mnt/data_persist/factoryResetNum.txt"

TARGET_SO_MAP: tuple[tuple[str, str, str], ...] = (
    ("carplay_dialog", "L_jciCARPLAY", "/tmp/open-connect/feature/carplay-dialog.so"),
    ("aa", "L_jciAAPA", "/tmp/open-connect/feature/aa.so"),
    ("usbmgr", "L_jciUSBMGR", "/tmp/open-connect/feature/usbmgr.so"),
)

OC2_TOGGLE_KEYS: tuple[str, ...] = (
    "base",
    "touch",
    "warning",
    "wireless",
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
)

DIAG_REQUIRED_SECTIONS: tuple[str, ...] = (
    "=== SYSTEM ===",
    "=== NETWORK ===",
    "=== HUD / DEVMGR ===",
    "=== DMESG (tail) ===",
)

DEFAULT_OFF_SECONDS = 40.0
MIN_OFF_SECONDS = 15.0
DEFAULT_BOOT_TIMEOUT = 120.0
DEFAULT_WCP_SECONDS = 6.0
DEFAULT_WCP_MAX_HZ = 120.0
MIN_WCP_WINDOW_S = 0.5
DEFAULT_MAPS_WAIT_SECONDS = 20.0
FACTORY_RESET_CONTROL_TIMEOUT = 90.0
LOCK_CLEAR_WAIT_SECONDS = 15.0


class SmokeError(RuntimeError):
    """Raised on fatal smoke validation, staging, or protocol errors."""


@dataclass(frozen=True)
class ReleaseZipPayload:
    """Validated release USB zip payload ready for safe SSH staging."""

    zip_path: Path
    zip_sha256: str
    manifest_sha256: str
    manifest_bytes: bytes
    version: str
    prefix: str
    files: dict[str, tuple[str, bytes]]

    def summary(self) -> dict[str, Any]:
        return {
            "zip_path": str(self.zip_path),
            "zip_sha256": self.zip_sha256,
            "manifest_sha256": self.manifest_sha256,
            "version": self.version,
            "prefix": self.prefix,
            "file_count": len(self.files),
        }


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _check_zip_member_type(info: zipfile.ZipInfo) -> None:
    mode = (info.external_attr >> 16) & 0o170000
    if mode == stat.S_IFLNK:
        raise SmokeError(f"symlink entry rejected in zip: {info.filename!r}")
    if mode != 0 and mode not in (stat.S_IFREG, stat.S_IFDIR):
        raise SmokeError(f"unsupported zip member file type (mode={oct(mode)}): {info.filename!r}")


def _read_zip_member_bounded(
    zf: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    *,
    max_bytes: int,
    label: str,
) -> bytes:
    if info.file_size > max_bytes:
        raise SmokeError(f"{label} exceeds {max_bytes} byte limit ({info.file_size} bytes)")
    try:
        with zf.open(info, "r") as fp:
            data = fp.read(max_bytes + 1)
    except (zipfile.BadZipFile, zlib.error, EOFError, OSError) as exc:
        raise SmokeError(f"corrupt zip member {label}: {exc}") from exc
    if len(data) > max_bytes:
        raise SmokeError(
            f"{label} decompressed stream exceeds {max_bytes} byte limit (spoofed zip header)"
        )
    return data


def _validate_zip_member_path(name: str) -> None:
    if not name or name.startswith("/") or "\\" in name:
        raise SmokeError(f"unsafe zip member path: {name!r}")
    parts = [p for p in name.split("/") if p]
    if any(p in (".", "..") for p in parts):
        raise SmokeError(f"zip path traversal rejected: {name!r}")


def inspect_release_zip(zip_path: Path) -> ReleaseZipPayload:
    """Validate a release USB zip locally against its embedded ``files.sha256``."""
    try:
        st = zip_path.stat()
    except OSError as exc:
        raise SmokeError(f"release zip does not exist: {zip_path}") from exc
    if not stat.S_ISREG(st.st_mode):
        raise SmokeError(f"release zip is not a regular file: {zip_path}")
    if st.st_size <= 0 or st.st_size > MAX_ZIP_BYTES:
        raise SmokeError(
            f"release zip size out of bounds ({st.st_size} bytes; max {MAX_ZIP_BYTES})"
        )
    try:
        with zip_path.open("rb") as fp:
            raw_zip = fp.read(MAX_ZIP_BYTES + 1)
    except OSError as exc:
        raise SmokeError(f"failed to read release zip {zip_path}: {exc}") from exc
    if len(raw_zip) > MAX_ZIP_BYTES:
        raise SmokeError(f"release zip exceeds {MAX_ZIP_BYTES} byte limit")
    zip_sha = _sha256_hex(raw_zip)
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_zip), "r")
    except (zipfile.BadZipFile, OSError) as exc:
        raise SmokeError(f"invalid zip archive {zip_path}: {exc}") from exc

    with zf:
        infos_by_name: dict[str, zipfile.ZipInfo] = {}
        manifest_candidates: list[str] = []
        for info in zf.infolist():
            _validate_zip_member_path(info.filename)
            _check_zip_member_type(info)
            if info.filename in infos_by_name:
                raise SmokeError(f"duplicate zip entry: {info.filename!r}")
            infos_by_name[info.filename] = info
            if info.filename == "open-connect/files.sha256" or info.filename.endswith(
                "/open-connect/files.sha256"
            ):
                manifest_candidates.append(info.filename)

        if len(manifest_candidates) != 1:
            raise SmokeError(
                f"expected exactly one open-connect/files.sha256 in zip, found {len(manifest_candidates)}"
            )
        manifest_member = manifest_candidates[0]
        prefix = manifest_member[: -len("/files.sha256")]
        m_info = infos_by_name[manifest_member]
        if m_info.is_dir():
            raise SmokeError(f"files.sha256 is a directory: {manifest_member!r}")
        manifest_bytes = _read_zip_member_bounded(
            zf, m_info, max_bytes=MAX_MANIFEST_BYTES, label="files.sha256"
        )
        if not manifest_bytes:
            raise SmokeError("invalid files.sha256 size (0 bytes)")
        try:
            manifest_text = manifest_bytes.decode("ascii")
        except UnicodeDecodeError as exc:
            raise SmokeError("files.sha256 is not valid ASCII") from exc
        if not manifest_text.endswith("\n"):
            raise SmokeError("files.sha256 missing trailing newline")

        entries: dict[str, tuple[str, bytes]] = {}
        for line in manifest_text.splitlines():
            m = MANIFEST_LINE_RE.fullmatch(line)
            if not m:
                raise SmokeError(f"malformed files.sha256 row: {line!r}")
            expected_digest, leaf = m.group(1), m.group(2)
            if leaf == "files.sha256" or leaf in (".", ".."):
                raise SmokeError(f"invalid manifest member name: {leaf!r}")
            if leaf in entries:
                raise SmokeError(f"duplicate manifest entry: {leaf!r}")
            if len(entries) >= MAX_MANIFEST_ENTRIES:
                raise SmokeError(f"manifest exceeds {MAX_MANIFEST_ENTRIES} entries")
            member_path = f"{prefix}/{leaf}"
            member_info = infos_by_name.get(member_path)
            if member_info is None or member_info.is_dir():
                raise SmokeError(f"manifest member missing from zip: {member_path!r}")
            data = _read_zip_member_bounded(
                zf, member_info, max_bytes=MAX_MEMBER_BYTES, label=f"manifest member {leaf!r}"
            )
            actual_digest = _sha256_hex(data)
            if actual_digest != expected_digest:
                raise SmokeError(
                    f"SHA-256 mismatch for {leaf!r}: expected {expected_digest}, got {actual_digest}"
                )
            entries[leaf] = (expected_digest, data)

        if not entries:
            raise SmokeError("files.sha256 contains no entries")

        missing = sorted(REQUIRED_RELEASE_FILES - set(entries))
        if missing:
            raise SmokeError(f"release zip missing required payload files: {', '.join(missing)}")

        try:
            ver_text = entries["VERSION"][1].decode("ascii").strip()
        except UnicodeDecodeError as exc:
            raise SmokeError("VERSION file is not valid ASCII") from exc
        if not VERSION_RE.fullmatch(ver_text):
            raise SmokeError(f"invalid VERSION metadata: {ver_text!r}")

        return ReleaseZipPayload(
            zip_path=zip_path,
            zip_sha256=zip_sha,
            manifest_sha256=_sha256_hex(manifest_bytes),
            manifest_bytes=manifest_bytes,
            version=ver_text,
            prefix=prefix,
            files=entries,
        )


def build_staging_tar(payload: ReleaseZipPayload) -> bytes:
    """Pack validated flat payload files into a POSIX ustar tar stream (BusyBox-compatible)."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.USTAR_FORMAT) as tf:
        m_ti = tarfile.TarInfo(name="files.sha256")
        m_ti.size = len(payload.manifest_bytes)
        m_ti.mode = 0o600
        m_ti.uid = 0
        m_ti.gid = 0
        m_ti.uname = "root"
        m_ti.gname = "root"
        m_ti.mtime = 0
        tf.addfile(m_ti, io.BytesIO(payload.manifest_bytes))

        for name in sorted(payload.files):
            if not LEAF_NAME_RE.fullmatch(name):
                raise SmokeError(f"refusing unsafe filename in tar: {name!r}")
            _digest, data = payload.files[name]
            ti = tarfile.TarInfo(name=name)
            ti.size = len(data)
            ti.mode = 0o700 if name in EXECUTABLE_PAYLOAD_FILES else 0o600
            ti.uid = 0
            ti.gid = 0
            ti.uname = "root"
            ti.gname = "root"
            ti.mtime = 0
            tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


def run_ssh_stdin(
    host: str,
    ssh_config: Path | None,
    remote_cmd: str,
    stdin_bytes: bytes,
    *,
    timeout: float = 120.0,
) -> tuple[int, str, str]:
    """Execute an SSH command feeding binary ``stdin_bytes`` with clean reaping on timeout/abort."""
    cmd = build_ssh_command(host, ssh_config, remote_cmd)
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        out_b, err_b = proc.communicate(input=stdin_bytes, timeout=timeout)
        return (
            proc.returncode,
            out_b.decode("utf-8", "replace"),
            err_b.decode("utf-8", "replace"),
        )
    except subprocess.TimeoutExpired:
        _terminate_and_reap(proc, grace=1.0)
        try:
            out_b, err_b = proc.communicate(timeout=1.0)
        except Exception:
            out_b, err_b = b"", b""
        return 124, out_b.decode("utf-8", "replace"), err_b.decode("utf-8", "replace")
    except BaseException:
        _terminate_and_reap(proc, grace=1.0)
        raise


def build_stage_install_script(expected_manifest_sha256: str) -> str:
    """Build a POSIX BusyBox script that unpacks tar from stdin, verifies SHA-256, and runs install."""
    if not HEX64_RE.fullmatch(expected_manifest_sha256):
        raise SmokeError(f"invalid manifest sha256: {expected_manifest_sha256!r}")
    q_msha = shlex.quote(expected_manifest_sha256)
    return (
        f"{REMOTE_ENV}"
        "set -eu\n"
        "umask 077\n"
        "work=$(mktemp -d /tmp/oc-smoke-stage-XXXXXX)\n"
        'cleanup() { rm -rf "$work"; }\n'
        "trap cleanup EXIT\n"
        "trap 'exit 1' HUP INT TERM\n"
        'chmod 700 "$work"\n'
        'tar -xf - -C "$work"\n'
        '[ -f "$work/files.sha256" ] && [ ! -L "$work/files.sha256" ] || { echo "missing_manifest" >&2; exit 21; }\n'
        'mgot=$(openssl dgst -sha256 < "$work/files.sha256")\n'
        "mgot=${mgot##* }\n"
        f'[ "$mgot" = {q_msha} ] || {{ echo "manifest_sha256_mismatch:$mgot" >&2; exit 22; }}\n'
        "count=0\n"
        "seen='|files.sha256|'\n"
        "expected=\n"
        "set --\n"
        "while read -r digest name extra; do\n"
        '  [ "${#digest}" -eq 64 ] && [ -n "$name" ] && [ -z "$extra" ] || { echo "bad_manifest_row" >&2; exit 23; }\n'
        '  case "$digest" in *[!a-f0-9]*) echo "bad_manifest_hex" >&2; exit 23;; esac\n'
        '  case "$name" in .*|*[!a-zA-Z0-9._-]*) echo "bad_manifest_name" >&2; exit 23;; esac\n'
        '  case "$seen" in *"|$name|"*) echo "dup_manifest_name" >&2; exit 23;; esac\n'
        '  seen="$seen$name|"\n'
        '  [ -f "$work/$name" ] && [ ! -L "$work/$name" ] || { echo "missing_member:$name" >&2; exit 24; }\n'
        '  count=$((count + 1)); [ "$count" -le 64 ] || { echo "too_many_members" >&2; exit 24; }\n'
        '  set -- "$@" "$work/$name"\n'
        '  expected="$expected$digest *$work/$name\n"\n'
        'done < "$work/files.sha256"\n'
        '[ "$count" -gt 0 ] || { echo "empty_manifest" >&2; exit 24; }\n'
        "actual_count=0\n"
        'for entry in "$work"/* "$work"/.[!.]* "$work"/..?*; do\n'
        '  [ -e "$entry" ] || [ -L "$entry" ] || continue\n'
        '  [ -f "$entry" ] && [ ! -L "$entry" ] || { echo "non_regular_staged" >&2; exit 25; }\n'
        "  actual_count=$((actual_count + 1))\n"
        "done\n"
        '[ "$actual_count" -eq "$((count + 1))" ] || { echo "unexpected_extra_files" >&2; exit 25; }\n'
        'actual=$(openssl dgst -sha256 -r "$@")\n'
        '[ "$actual" = "${expected%?}" ] || { echo "member_sha256_mismatch" >&2; exit 26; }\n'
        'chmod 600 "$work/files.sha256" "$@"\n'
        "for b in api boot-select flush ignition install; do\n"
        '  [ -f "$work/$b" ] && chmod 700 "$work/$b"\n'
        "done\n"
        "has_lock=0\n"
        "if [ -f /tmp/open-connect/lock ] && [ ! -L /tmp/open-connect/lock ]; then\n"
        "  exec 9<>/tmp/open-connect/lock\n"
        "  tries=0\n"
        "  until flock -n -x 9; do\n"
        "    tries=$((tries + 1))\n"
        '    [ "$tries" -le 10 ] || { echo "lock_busy" >&2; exit 27; }\n'
        "    sleep 1\n"
        "  done\n"
        "  has_lock=1\n"
        "fi\n"
        'timeout -t 90 "$work/install" "$work" </dev/null\n'
        "gc_rc=-1\n"
        'if [ -x "$work/boot-select" ] && [ -f /tmp/open-connect/lock ] && [ ! -L /tmp/open-connect/lock ]; then\n'
        '  if [ "$has_lock" -eq 1 ]; then\n'
        "    exec 9>&-\n"
        "    has_lock=0\n"
        "  fi\n"
        '  if timeout -t 30 "$work/boot-select" gc / </dev/null >/dev/null 2>&1; then\n'
        "    gc_rc=0\n"
        "  else\n"
        "    gc_rc=$?\n"
        "  fi\n"
        "fi\n"
        'echo "=== GC_AFTER_INSTALL ==="\n'
        'echo "GC_RC=$gc_rc"\n'
        'echo "=== RECORD_AFTER_INSTALL ==="\n'
        f"cat {OC_DATA_DIR}/record\n"
    )


def stage_and_install_zip(
    host: str,
    ssh_config: Path | None,
    payload: ReleaseZipPayload,
    *,
    timeout: float = 120.0,
) -> dict[str, Any]:
    """Stage release zip payload via SSH stdin, verify SHA-256, run ``install``, GC, and parse record."""
    tar_bytes = build_staging_tar(payload)
    script = build_stage_install_script(payload.manifest_sha256)
    rc, out, err = run_ssh_stdin(host, ssh_config, script, tar_bytes, timeout=timeout)
    if rc != 0:
        raise SmokeError(
            f"remote install failed (rc={rc}): stdout={out.strip()[:400]!r} stderr={err.strip()[:400]!r}"
        )
    gc_rc: int | None = None
    rec_line = ""
    capture = False
    for line in out.splitlines():
        s = line.strip()
        if s.startswith("GC_RC="):
            raw_gc = s.split("=", 1)[1].strip()
            try:
                gc_rc = int(raw_gc)
            except ValueError:
                gc_rc = None
        if s == "=== RECORD_AFTER_INSTALL ===":
            capture = True
            continue
        if capture and s:
            rec_line = s
            break
    record = parse_oc_record(rec_line)
    if record["phase"] != "active" or not record["settled"] or record["budget"] != 3:
        raise SmokeError(
            f"unexpected post-install record state (expected active/settled/budget=3): {record}"
        )
    gc_ran = gc_rc is not None and gc_rc >= 0
    return {
        "ok": True,
        "version": payload.version,
        "manifest_sha256": payload.manifest_sha256,
        "tar_bytes": len(tar_bytes),
        "gc_ran": gc_ran,
        "gc_rc": gc_rc,
        "gc_ok": (gc_rc == 0) if gc_ran else None,
        "record_after_install": record,
    }


# ---------------------------------------------------------------------------
# Pure parsers for on-CMU state & verification checks
# ---------------------------------------------------------------------------


def parse_oc_record(text: str) -> dict[str, Any]:
    """Parse an authoritative 13-field OC1 record line (matching ``oc-record.c``)."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(lines) != 1:
        raise SmokeError(f"expected single-line OC1 record, got {len(lines)} lines")
    fields = lines[0].strip().split("|")
    if len(fields) != 13:
        raise SmokeError(f"expected 13 OC1 record fields, got {len(fields)}: {lines[0]!r}")
    (
        fmt,
        phase,
        rev,
        package,
        base_snap,
        current_snap,
        before,
        after,
        last_good,
        budget_s,
        acc_off,
        last_boot,
        notice,
    ) = fields
    if fmt != "OC1":
        raise SmokeError(f"unexpected record format {fmt!r} (expected 'OC1')")
    if not HEX32_RE.fullmatch(rev):
        raise SmokeError(f"invalid record revision nonce: {rev!r}")
    for label, val in (("package", package), ("base", base_snap), ("current", current_snap)):
        if not HEX64_RE.fullmatch(val):
            raise SmokeError(f"invalid record {label} sha256: {val!r}")
    settled_phases = {"active", "removed", "purge"}
    pending_phases = {"install", "set", "uninstall", "apply"}
    if phase in settled_phases:
        if before != "-" or after != "-":
            raise SmokeError(f"settled phase {phase!r} has non-dash before/after")
        settled = True
    elif phase in pending_phases:
        if not (HEX64_RE.fullmatch(before) and HEX64_RE.fullmatch(after)):
            raise SmokeError(f"pending phase {phase!r} has invalid before/after")
        settled = False
    else:
        raise SmokeError(f"unknown record phase: {phase!r}")
    if last_good != "-" and not HEX64_RE.fullmatch(last_good):
        raise SmokeError(f"invalid last_good: {last_good!r}")
    if budget_s not in ("0", "1", "2", "3"):
        raise SmokeError(f"invalid trial budget: {budget_s!r}")
    if acc_off != "-" and not UUID_RE.fullmatch(acc_off):
        raise SmokeError(f"invalid acc_off boot UUID: {acc_off!r}")
    if last_boot != "-" and not UUID_RE.fullmatch(last_boot):
        raise SmokeError(f"invalid last_boot UUID: {last_boot!r}")
    if notice not in ("-", "installed", "removed", "undone", "restart"):
        raise SmokeError(f"invalid record notice: {notice!r}")
    return {
        "format": fmt,
        "phase": phase,
        "settled": settled,
        "rev": rev,
        "package": package,
        "base": base_snap,
        "current": current_snap,
        "before": before,
        "after": after,
        "last_good": last_good,
        "budget": int(budget_s),
        "acc_off": acc_off,
        "last_boot": last_boot,
        "notice": notice,
    }


def _valid_oc_metadata_mode(val: str) -> bool:
    parts = val.split(":")
    if len(parts) != 3:
        return False
    mode_s, uid_s, gid_s = parts
    if not (1 <= len(mode_s) <= 4) or any(ch not in "01234567" for ch in mode_s):
        return False
    if int(mode_s, 8) > 0o7777:
        return False
    for num_s in (uid_s, gid_s):
        if not (1 <= len(num_s) <= 10) or not num_s.isascii() or not num_s.isdigit():
            return False
        if int(num_s) > 0xFFFFFFFF:
            return False
    return True


def parse_oc2_config(text: str) -> dict[str, str]:
    """Parse and validate an active ``OC2\\n`` snapshot config file (matching ``oc-config.c``)."""
    lines = text.splitlines()
    if not lines or lines[0] != "OC2":
        raise SmokeError("snapshot config does not begin with 'OC2'")
    cfg: dict[str, str] = {}
    for line in lines[1:]:
        if not line:
            raise SmokeError("empty line in OC2 config")
        if any(ord(ch) < 32 or ord(ch) >= 127 for ch in line):
            raise SmokeError(f"non-printable character in OC2 config line: {line!r}")
        if line.count("=") != 1:
            raise SmokeError(f"malformed OC2 config line (expected single '='): {line!r}")
        key, val = line.split("=", 1)
        if not key or not val or key in cfg:
            raise SmokeError(f"invalid/duplicate OC2 key: {key!r}")
        cfg[key] = val

    for req in sorted(OC2_REQUIRED_KEYS):
        if req not in cfg:
            raise SmokeError(f"OC2 config missing required key {req!r}")

    # Validate service-ids list (matching oc_service_keys in oc-config.c).
    raw_svc_ids = cfg["service-ids"].split(",")
    if not raw_svc_ids or len(raw_svc_ids) > 16:
        raise SmokeError(f"invalid OC2 service-ids count: {cfg['service-ids']!r}")
    prev_svc = ""
    declared_svcs: set[str] = set()
    for svc_id in raw_svc_ids:
        if (
            not OC2_SERVICE_ID_RE.fullmatch(svc_id)
            or svc_id in OC2_RESERVED_SERVICE_IDS
            or (prev_svc and svc_id <= prev_svc)
        ):
            raise SmokeError(
                f"invalid/unsorted OC2 service id {svc_id!r} in {cfg['service-ids']!r}"
            )
        prev_svc = svc_id
        declared_svcs.add(svc_id)

    seen_svcs: set[str] = set()
    for key, val in cfg.items():
        if key == "service-ids":
            continue
        if key == "package":
            if not HEX64_RE.fullmatch(val):
                raise SmokeError(f"invalid OC2 package sha256: {val!r}")
        elif key == "touch":
            if val not in ("0", "1", "2", "3"):
                raise SmokeError(f"invalid OC2 touch value: {val!r}")
        elif key == "prefer-wireless":
            if val not in ("0", "1", "2"):
                raise SmokeError(f"invalid OC2 prefer-wireless value: {val!r}")
        elif key == "aa-density":
            if val not in ("0", "1", "2"):
                raise SmokeError(f"invalid OC2 aa-density value: {val!r}")
        elif key == "nvram":
            if val not in ("absent", "enable", "disable"):
                raise SmokeError(f"invalid OC2 nvram value: {val!r}")
        elif key == "metadata":
            if not _valid_oc_metadata_mode(val):
                raise SmokeError(f"invalid OC2 metadata value: {val!r}")
        elif key in ("warning", "base", "wireless") or key in OC2_OPTIONAL_BIT_KEYS:
            if val not in ("0", "1"):
                raise SmokeError(f"invalid OC2 bit value for {key!r}: {val!r}")
        elif key.startswith("service."):
            svc_id = key[len("service.") :]
            if svc_id not in declared_svcs:
                raise SmokeError(f"OC2 service key {key!r} not listed in service-ids")
            if val not in ("0", "1"):
                raise SmokeError(f"invalid OC2 service bit value for {key!r}: {val!r}")
            seen_svcs.add(svc_id)
        else:
            raise SmokeError(f"unknown OC2 config key: {key!r}")

    missing_svcs = sorted(declared_svcs - seen_svcs)
    if missing_svcs:
        raise SmokeError(
            f"OC2 config missing service.<id> entries for service-ids: {', '.join(missing_svcs)}"
        )
    return cfg


def wireless_tuning_expected(config: dict[str, str] | None) -> bool:
    """Return True if ``wireless.sh`` ``tune_wireless()`` should run for ``config``."""
    if config is None:
        return True
    if config.get("wireless") == "1":
        return True
    return config.get("aa-wireless") == "1" and config.get("service.android-auto", "1") != "0"


def expected_so_requirements(config: dict[str, str] | None) -> dict[str, bool]:
    """Derive expected mapped ``.so`` shims from OC2 config (matching ``sm-profile.awk``)."""
    if config is None:
        return {"carplay_dialog": True, "aa": True, "usbmgr": True}
    warn = config.get("warning") == "1"
    hud = config.get("hud-nav") == "1"
    t3 = config.get("touch") == "3"
    cp_w = config.get("wireless") == "1"
    aa_svc = config.get("service.android-auto", "1") != "0"
    aa_t = config.get("aa-touch") == "1" and aa_svc
    aa_w = config.get("aa-wireless") == "1" and aa_svc
    aa_d = config.get("aa-density", "0") in ("1", "2") and aa_svc
    aa_h = hud and aa_svc
    aa_dlg = warn and aa_svc
    pw = config.get("prefer-wireless", "0")

    return {
        "carplay_dialog": bool(warn or hud or t3 or cp_w),
        "aa": bool(aa_t or aa_w or aa_d or aa_h or aa_dlg),
        "usbmgr": bool((pw == "1" and (cp_w or aa_w)) or pw == "2"),
    }


def parse_rootfs_mounts(mounts_text: str) -> dict[str, Any]:
    """Verify mounts match ``oc-guard.c:oc_mounts_mode(..., allow_rw=0)``."""
    root_entries: list[tuple[str, str, str]] = []
    unexpected_root_mounts: list[str] = []
    rootfs_pseudo_count = 0
    data_persist_entries: list[tuple[str, str, str]] = []
    unexpected_data_persist_mounts: list[str] = []
    oc_mounts: list[str] = []
    malformed_lines: list[str] = []

    for raw in mounts_text.splitlines():
        if not raw.strip():
            continue
        parts = raw.split()
        if len(parts) != 6:
            malformed_lines.append(raw.strip())
            continue
        dev, mnt, fstype, opts = parts[0], parts[1], parts[2], parts[3]
        if mnt == "/":
            if (
                dev == "rootfs"
                and fstype == "rootfs"
                and opts == "rw"
                and not root_entries
                and rootfs_pseudo_count == 0
            ):
                rootfs_pseudo_count += 1
            elif dev == "/dev/ffx01p1" and fstype == "relfs" and opts == "ro,noatime":
                root_entries.append((dev, fstype, opts))
            else:
                unexpected_root_mounts.append(f"{dev} {fstype} {opts}")
        if mnt == "/tmp/mnt/data_persist":
            if dev == "/dev/mmcblk0p2" and fstype == "relfs" and opts.split(",").count("rw") == 1:
                data_persist_entries.append((dev, fstype, opts))
            else:
                unexpected_data_persist_mounts.append(f"{dev} {fstype} {opts}")
        if (
            mnt == OC_RAM_DIR
            or mnt.startswith(OC_RAM_DIR + "/")
            or mnt == OC_DATA_DIR
            or mnt.startswith(OC_DATA_DIR + "/")
        ):
            oc_mounts.append(mnt)

    rootfs_ro = not malformed_lines and len(root_entries) == 1 and not unexpected_root_mounts
    data_persist_rw = (
        not malformed_lines
        and len(data_persist_entries) == 1
        and not unexpected_data_persist_mounts
    )
    ok = rootfs_ro and data_persist_rw and not oc_mounts
    reasons: list[str] = []
    if malformed_lines:
        reasons.append(f"malformed /proc/self/mounts lines: {malformed_lines[:3]!r}")
    if not rootfs_ro:
        reasons.append(
            f"expected single /dev/ffx01p1 relfs ro,noatime on / without extra mounts, "
            f"got valid={root_entries!r} unexpected={unexpected_root_mounts!r}"
        )
    if not data_persist_rw:
        reasons.append(
            f"expected single /dev/mmcblk0p2 relfs rw on /tmp/mnt/data_persist, "
            f"got valid={data_persist_entries!r} unexpected={unexpected_data_persist_mounts!r}"
        )
    if oc_mounts:
        reasons.append(f"unexpected mounts under Open Connect paths: {oc_mounts!r}")
    return {
        "ok": ok,
        "status": "pass" if ok else "fail",
        "rootfs_ro_verified": rootfs_ro,
        "root_entries": [f"{d} {f} {o}" for d, f, o in root_entries],
        "unexpected_root_mounts": unexpected_root_mounts,
        "data_persist_rw": data_persist_rw,
        "data_persist_entries": [f"{d} {f} {o}" for d, f, o in data_persist_entries],
        "unexpected_data_persist_mounts": unexpected_data_persist_mounts,
        "unexpected_oc_mounts": oc_mounts,
        **({"reason": "; ".join(reasons)} if reasons else {}),
    }


def parse_irq_affinity(
    raw: str,
    *,
    expected_mask: int = 2,
    required: bool = True,
) -> dict[str, Any]:
    """Parse ``/proc/irq/55/smp_affinity`` (and optional 38/44) hex CPU mask."""
    irq_values: dict[str, dict[str, Any]] = {}
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    if len(lines) == 1 and "=" not in lines[0]:
        lines = [f"irq55={lines[0]}"]
    for line in lines:
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        parsed_int: int | None = None
        if val and val != "<unavailable>":
            try:
                parsed_int = int(val, 16)
            except ValueError:
                parsed_int = None
        irq_values[key] = {"raw": val, "mask": parsed_int}

    irq55 = irq_values.get("irq55", {"raw": "", "mask": None})
    matched = irq55["mask"] == expected_mask
    if not required:
        return {
            "ok": True,
            "status": "skipped",
            "reason": "wireless=0 and aa-wireless=0; tune_wireless not active",
            "expected_mask": expected_mask,
            "observed": irq_values,
        }
    return {
        "ok": matched,
        "status": "pass" if matched else "fail",
        "expected_mask": expected_mask,
        "irq55_raw": irq55["raw"],
        "irq55_mask": irq55["mask"],
        "observed": irq_values,
        **(
            {}
            if matched
            else {
                "reason": (
                    f"IRQ 55 smp_affinity={irq55['raw']!r} (mask={irq55['mask']}) "
                    f"!= expected {expected_mask:#x}"
                )
            }
        ),
    }


def parse_mapped_sos(
    raw: str,
    *,
    config: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Parse per-process ``/proc/<pid>/maps`` checks for ``carplay-dialog.so``, ``aa.so``, ``usbmgr.so``."""
    reqs = expected_so_requirements(config)
    parsed: dict[str, dict[str, Any]] = {}
    current_key: str | None = None
    for line in raw.splitlines():
        s = line.strip()
        if s.startswith("=== SO ") and s.endswith(" ==="):
            current_key = s[len("=== SO ") : -len(" ===")].strip()
            parsed[current_key] = {"pids": [], "map_lines": []}
            continue
        if current_key is None or not s:
            continue
        if s.startswith("PIDS="):
            pids_str = s.split("=", 1)[1].strip()
            parsed[current_key]["pids"] = [int(p) for p in pids_str.split() if p.isdigit()]
        elif s.startswith("MAP="):
            parsed[current_key]["map_lines"].append(s.split("=", 1)[1].strip())

    results: dict[str, dict[str, Any]] = {}
    all_ok = True
    for key, proc_name, so_path in TARGET_SO_MAP:
        required = reqs[key]
        entry = parsed.get(key, {"pids": [], "map_lines": []})
        pids = entry["pids"]
        live_maps = [ml for ml in entry["map_lines"] if ml.split() and ml.split()[-1] == so_path]
        mapped = bool(pids and live_maps)
        if required:
            ok = mapped
            status = "pass" if ok else "fail"
            if not ok:
                all_ok = False
        else:
            ok = True
            status = "skipped"
        item: dict[str, Any] = {
            "ok": ok,
            "status": status,
            "required": required,
            "process": proc_name,
            "so_path": so_path,
            "pids": pids,
            "mapped": mapped,
            "mapping_count": len(live_maps),
        }
        if required and not ok:
            item["reason"] = (
                f"{proc_name} not running" if not pids else f"{so_path} not mapped in {proc_name}"
            )
        elif not required:
            item["reason"] = "feature not enabled in active OC2 config"
        results[key] = item

    return {
        "ok": all_ok,
        "status": "pass" if all_ok else "fail",
        "shims": results,
    }


def parse_ignition_status(raw: str) -> dict[str, Any]:
    """Verify ``ignition`` is running cleanly without ``EVIOCGRAB`` on ``/dev/input/event1``."""
    pids: list[int] = []
    exe = ""
    state = ""
    diag_armed = False
    event1_target = "/dev/input/event1"
    fds: list[dict[str, Any]] = []
    other_event1_holders: list[str] = []

    for line in raw.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("PIDS="):
            pids = [int(p) for p in s.split("=", 1)[1].split() if p.isdigit()]
        elif s.startswith("EXE="):
            exe = s.split("=", 1)[1].strip()
        elif s.startswith("STATE="):
            state = s.split("=", 1)[1].strip()
        elif s.startswith("DIAG_ARMED="):
            diag_armed = s.split("=", 1)[1].strip() == "1"
        elif s.startswith("KBD_TARGET="):
            cand = s.split("=", 1)[1].strip()
            if cand:
                event1_target = cand
        elif s.startswith("FD="):
            # Format: FD=<num>|<target>|<octal_flags_or_empty>
            parts = s.split("=", 1)[1].split("|")
            fd_num = parts[0].strip() if len(parts) > 0 else ""
            target = parts[1].strip() if len(parts) > 1 else ""
            flags_raw = parts[2].strip() if len(parts) > 2 else ""
            flags_int: int | None = None
            if flags_raw:
                try:
                    flags_int = int(flags_raw, 8)
                except ValueError:
                    flags_int = None
            fds.append(
                {"fd": fd_num, "target": target, "flags_octal": flags_raw, "flags": flags_int}
            )
        elif s.startswith("OTHER_EVENT1="):
            val = s.split("=", 1)[1].strip()
            if val:
                other_event1_holders.append(val)

    reasons: list[str] = []
    if len(pids) != 1:
        reasons.append(f"expected exactly 1 ignition PID, found {pids!r}")
    if exe != "/tmp/open-connect/ignition/ignition":
        reasons.append(f"unexpected ignition exe: {exe!r}")
    if state not in ("R", "S", "D"):
        reasons.append(f"invalid ignition process state: {state!r}")

    has_lock = any(f["target"] == "/tmp/open-connect/ignition.lock" for f in fds)
    if not has_lock:
        reasons.append("ignition does not hold /tmp/open-connect/ignition.lock")

    event_fds = [
        f
        for f in fds
        if f["target"] == "/dev/input/event1"
        or f["target"] == event1_target
        or f["target"].startswith("/dev/input/event")
    ]
    evdev_readonly_verified: bool | None = None
    if not diag_armed:
        if event_fds:
            reasons.append(
                f"ignition unexpectedly opened evdev while diag-armed=0: {[f['target'] for f in event_fds]}"
            )
    else:
        all_ro = True
        for ef in event_fds:
            if ef["flags"] is None:
                all_ro = False
                reasons.append(
                    f"ignition evdev fd {ef['target']} has missing/unparseable fdinfo flags "
                    f"(flags={ef['flags_octal']!r})"
                )
            elif (ef["flags"] & 3) != 0:
                all_ro = False
                reasons.append(
                    f"ignition opened {ef['target']} non-readonly (flags={ef['flags_octal']})"
                )
        evdev_readonly_verified = all_ro

    ok = not reasons
    return {
        "ok": ok,
        "status": "pass" if ok else "fail",
        "pids": pids,
        "exe": exe,
        "state": state,
        "diag_armed": diag_armed,
        "has_ignition_lock": has_lock,
        "event1_target": event1_target,
        "evdev_fds_open": [f["target"] for f in event_fds],
        "no_eviocgrab_on_event1": ok and not event_fds,
        **({"evdev_readonly_verified": evdev_readonly_verified} if diag_armed else {}),
        "other_event1_holders": other_event1_holders,
        **({"reason": "; ".join(reasons)} if reasons else {}),
    }


def parse_control_response(
    raw: str,
    *,
    aa_wireless_enabled: bool,
) -> dict[str, Any]:
    """Parse raw HTTP response from ``POST http://127.0.0.1:15555/control`` ``aa|transport|-|-``."""
    sep = "\r\n\r\n" if "\r\n\r\n" in raw else ("\n\n" if "\n\n" in raw else None)
    if sep is None:
        return {
            "ok": False,
            "status": "fail",
            "aa_wireless_enabled": aa_wireless_enabled,
            "reason": "missing HTTP header/body separator",
        }
    head, body = raw.split(sep, 1)
    status_line = head.splitlines()[0].strip() if head.splitlines() else ""
    m_st = re.match(r"^HTTP/1\.[01]\s+(\d{3})\b", status_line)
    if not m_st:
        return {
            "ok": False,
            "status": "fail",
            "aa_wireless_enabled": aa_wireless_enabled,
            "status_line": status_line,
            "reason": f"malformed HTTP status line: {status_line!r}",
        }
    http_status = int(m_st.group(1))
    try:
        payload = json.loads(body.strip())
    except ValueError as exc:
        return {
            "ok": False,
            "status": "fail",
            "aa_wireless_enabled": aa_wireless_enabled,
            "http_status": http_status,
            "reason": f"invalid JSON response body: {exc}",
        }
    if not isinstance(payload, dict):
        return {
            "ok": False,
            "status": "fail",
            "aa_wireless_enabled": aa_wireless_enabled,
            "http_status": http_status,
            "reason": f"expected JSON object, got {type(payload).__name__}",
        }

    if http_status != 200:
        return {
            "ok": False,
            "status": "fail",
            "aa_wireless_enabled": aa_wireless_enabled,
            "http_status": http_status,
            "response": payload,
            "reason": f"expected HTTP 200, got {http_status}",
        }

    if aa_wireless_enabled:
        valid = (
            payload.get("ok") is True
            and payload.get("transport") in ("unknown", "wired", "wireless")
            and isinstance(payload.get("active"), bool)
            and isinstance(payload.get("gen"), int)
            and not isinstance(payload.get("gen"), bool)
            and payload["gen"] >= 0
        )
        reason = None if valid else f"unexpected aa|transport JSON with aa-wireless=1: {payload!r}"
    else:
        valid = payload.get("ok") is False and payload.get("error") == "invalid_request"
        reason = (
            None
            if valid
            else f"expected gated invalid_request JSON with aa-wireless=0, got {payload!r}"
        )

    return {
        "ok": valid,
        "status": "pass" if valid else "fail",
        "aa_wireless_enabled": aa_wireless_enabled,
        "http_status": http_status,
        "response": payload,
        **({"reason": reason} if reason else {}),
    }


def evaluate_control_aa_transport(
    active_config: dict[str, str] | None,
    aa_wireless_marker_raw: str,
    rc_ctl: int,
    out_ctl: str,
    err_ctl: str,
) -> dict[str, Any]:
    """Verify ``POST /control`` ``aa|transport|-|-`` and runtime marker against active OC2 config."""
    marker_on = aa_wireless_marker_raw.strip() == "1"
    if active_config is None:
        return {
            "ok": False,
            "status": "fail",
            "runtime_marker_aa_wireless_on": marker_on,
            "reason": "cannot determine expected aa-wireless state without valid active OC2 config",
        }
    expected_aa_wl = (
        active_config.get("aa-wireless") == "1"
        and active_config.get("service.android-auto", "1") != "0"
    )
    if rc_ctl != 0:
        res: dict[str, Any] = {
            "ok": False,
            "status": "fail",
            "aa_wireless_enabled": expected_aa_wl,
            "runtime_marker_aa_wireless_on": marker_on,
            "rc": rc_ctl,
            "reason": f"POST /control failed (rc={rc_ctl}): {(err_ctl or out_ctl).strip()[:300]}",
        }
    else:
        res = parse_control_response(out_ctl, aa_wireless_enabled=expected_aa_wl)
        res["runtime_marker_aa_wireless_on"] = marker_on

    if marker_on != expected_aa_wl:
        marker_reason = (
            f"runtime marker /tmp/open-connect/feature/aa-wireless.on={int(marker_on)} "
            f"disagrees with active OC2 config (expected {int(expected_aa_wl)})"
        )
        res["ok"] = False
        res["status"] = "fail"
        existing_reason = res.get("reason")
        res["reason"] = f"{marker_reason}; {existing_reason}" if existing_reason else marker_reason
    return res


def parse_diag_body_envelope(
    ssh_rc: int,
    raw_stdout: bytes,
    ssh_stderr: bytes,
) -> tuple[int, bytes, bytes]:
    """Decode length-prefixed ``OC_SMOKE_DIAG_V1`` framing from ``_fetch_diag_body``.

    Separates the remote ``session.sh --diag-body`` exit code, stdout, and stderr from
    client-side OpenSSH / Dropbear transport notices printed to SSH stderr (such as
    macOS OpenSSH's post-quantum ``WarnWeakCrypto`` warning or Dropbear's banner).
    """
    if ssh_rc != 0:
        err_preview = (ssh_stderr or raw_stdout).decode("utf-8", "replace").strip()[:300]
        raise SmokeError(f"SSH transport failed running --diag-body (rc={ssh_rc}): {err_preview}")
    nl = raw_stdout.find(b"\n")
    if nl == -1:
        raise SmokeError("malformed --diag-body framing: missing header newline")
    header = raw_stdout[:nl].decode("ascii", "replace").strip()
    m = re.fullmatch(r"OC_SMOKE_DIAG_V1 rc=(\d+) out=(\d+) err=(\d+)", header)
    if not m:
        raise SmokeError(f"malformed --diag-body framing header: {header!r}")
    diag_rc = int(m.group(1))
    out_len = int(m.group(2))
    err_len = int(m.group(3))
    body = raw_stdout[nl + 1 :]
    if len(body) != out_len + err_len:
        raise SmokeError(
            f"--diag-body payload length mismatch: got {len(body)} bytes, expected {out_len + err_len}"
        )
    return diag_rc, body[:out_len], body[out_len : out_len + err_len]


def parse_diag_body_result(
    diag_rc: int,
    stdout_bytes: bytes,
    stderr_bytes: bytes,
) -> dict[str, Any]:
    """Validate ``session.sh --diag-body`` return code, zero stderr bytes, and required sections."""
    text = stdout_bytes.decode("utf-8", "replace")
    lines_set = set(text.splitlines())
    missing_sections = [sec for sec in DIAG_REQUIRED_SECTIONS if sec not in lines_set]
    reasons: list[str] = []
    if diag_rc != 0:
        reasons.append(f"diag_rc={diag_rc} != 0")
    if len(stderr_bytes) != 0:
        reasons.append(f"err_bytes={len(stderr_bytes)} != 0")
    if len(stdout_bytes) == 0:
        reasons.append("empty diag-body stdout")
    if missing_sections:
        reasons.append(f"missing diag sections: {', '.join(missing_sections)}")
    ok = not reasons
    return {
        "ok": ok,
        "status": "pass" if ok else "fail",
        "diag_rc": diag_rc,
        "body_bytes": len(stdout_bytes),
        "err_bytes": len(stderr_bytes),
        "missing_sections": missing_sections,
        **({"reason": "; ".join(reasons)} if reasons else {}),
    }


def parse_wcp_wakeup_sample(
    raw: str,
    *,
    max_hz: float = DEFAULT_WCP_MAX_HZ,
    aa_wireless_active: bool = False,
) -> dict[str, Any]:
    """Parse two-point ``L_jciCARPLAY`` per-thread context-switch snapshot for wakeup rate."""
    section = ""
    stations: list[str] = []
    pid: int | None = None
    uptime: dict[str, float] = {}
    samples: dict[str, dict[int, dict[str, Any]]] = {"T0": {}, "T1": {}}

    for line in raw.splitlines():
        s = line.strip()
        if s in ("=== WCP_STA ===", "=== WCP_T0 ===", "=== WCP_T1 ==="):
            section = s
            continue
        if not s:
            continue
        if section == "=== WCP_STA ===":
            if s.startswith("Station "):
                parts = s.split()
                if len(parts) >= 2:
                    stations.append(parts[1])
            elif s.startswith("PID="):
                p_str = s.split("=", 1)[1].strip()
                if p_str.isdigit():
                    pid = int(p_str)
        elif section in ("=== WCP_T0 ===", "=== WCP_T1 ==="):
            slot = "T0" if section == "=== WCP_T0 ===" else "T1"
            if s.startswith("UPTIME="):
                u = parse_uptime(s.split("=", 1)[1].strip())
                if u is not None:
                    uptime[slot] = u
            elif s.startswith("TID="):
                # Format: TID=<tid>|comm=<comm>|vol=<n>|nonvol=<n>
                kv: dict[str, str] = {}
                for part in s.split("|"):
                    if "=" in part:
                        k, v = part.split("=", 1)
                        kv[k.strip()] = v.strip()
                if (
                    kv.get("TID", "").isdigit()
                    and kv.get("vol", "").isdigit()
                    and kv.get("nonvol", "").isdigit()
                ):
                    tid = int(kv["TID"])
                    samples[slot][tid] = {
                        "comm": kv.get("comm", ""),
                        "vol": int(kv["vol"]),
                        "nonvol": int(kv["nonvol"]),
                    }

    associated = len(stations) > 0
    if pid is None:
        return {
            "ok": False,
            "status": "fail",
            "associated": associated,
            "station_count": len(stations),
            "reason": "L_jciCARPLAY process not found",
        }
    if "T0" not in uptime or "T1" not in uptime or (uptime["T1"] - uptime["T0"]) < MIN_WCP_WINDOW_S:
        return {
            "ok": False,
            "status": "fail",
            "pid": pid,
            "associated": associated,
            "station_count": len(stations),
            "reason": f"invalid or too-short uptime window (< {MIN_WCP_WINDOW_S}s): {uptime!r}",
        }

    dt = uptime["T1"] - uptime["T0"]
    thread_rates: list[dict[str, Any]] = []
    total_vol = 0
    total_nonvol = 0
    for tid, s0 in sorted(samples["T0"].items()):
        s1 = samples["T1"].get(tid)
        if s1 is None:
            continue
        d_vol = s1["vol"] - s0["vol"]
        d_nonvol = s1["nonvol"] - s0["nonvol"]
        if d_vol < 0 or d_nonvol < 0:
            continue
        total_vol += d_vol
        total_nonvol += d_nonvol
        tot = d_vol + d_nonvol
        thread_rates.append(
            {
                "tid": tid,
                "comm": s1["comm"] or s0["comm"],
                "vol_delta": d_vol,
                "nonvol_delta": d_nonvol,
                "vol_hz": round(d_vol / dt, 2),
                "nonvol_hz": round(d_nonvol / dt, 2),
                "total_hz": round(tot / dt, 2),
            }
        )

    if not thread_rates:
        return {
            "ok": False,
            "status": "fail",
            "pid": pid,
            "associated": associated,
            "station_count": len(stations),
            "window_s": round(dt, 3),
            "reason": "no common L_jciCARPLAY threads captured across sample window",
        }

    top_thread = max(thread_rates, key=lambda item: item["total_hz"])
    total_vol_hz = round(total_vol / dt, 2)
    total_nonvol_hz = round(total_nonvol / dt, 2)
    total_hz = round((total_vol + total_nonvol) / dt, 2)
    max_thread_hz = top_thread["total_hz"]

    if not associated:
        return {
            "ok": True,
            "status": "skipped",
            "pid": pid,
            "associated": False,
            "station_count": 0,
            "window_s": round(dt, 3),
            "max_allowed_hz": max_hz,
            "max_thread_hz": max_thread_hz,
            "total_vol_hz": total_vol_hz,
            "total_nonvol_hz": total_nonvol_hz,
            "total_hz": total_hz,
            "top_thread": top_thread,
            "reason": "no wlan0 station associated (bench iPhone not connected)",
        }

    if aa_wireless_active and len(stations) == 1:
        return {
            "ok": True,
            "status": "skipped",
            "pid": pid,
            "associated": True,
            "station_count": 1,
            "aa_wireless_active": True,
            "window_s": round(dt, 3),
            "max_allowed_hz": max_hz,
            "max_thread_hz": max_thread_hz,
            "total_vol_hz": total_vol_hz,
            "total_nonvol_hz": total_nonvol_hz,
            "total_hz": total_hz,
            "top_thread": top_thread,
            "reason": (
                "sole wlan0 station is active Wireless Android Auto (aa|transport active=true, "
                "transport=wireless); skipping CarPlay wakeup check to avoid AA-only false pass"
            ),
        }

    ok = max_thread_hz <= max_hz
    station_note = (
        "wlan0 station count cannot independently distinguish iOS CarPlay from non-AA Wi-Fi "
        "clients; confirm an active Wireless CarPlay session for release sign-off"
    )
    return {
        "ok": ok,
        "status": "pass" if ok else "fail",
        "pid": pid,
        "associated": True,
        "station_count": len(stations),
        "aa_wireless_active": aa_wireless_active,
        "station_note": station_note,
        "window_s": round(dt, 3),
        "max_allowed_hz": max_hz,
        "max_thread_hz": max_thread_hz,
        "total_vol_hz": total_vol_hz,
        "total_nonvol_hz": total_nonvol_hz,
        "total_hz": total_hz,
        "top_thread": top_thread,
        **(
            {}
            if ok
            else {
                "reason": (
                    f"L_jciCARPLAY thread {top_thread['tid']} ({top_thread['comm']}) "
                    f"wakeup rate {max_thread_hz} Hz exceeds {max_hz} Hz ceiling"
                )
            }
        ),
    }


def factory_reset_restore_plan(
    orig_config: dict[str, str],
    reconciled_config: dict[str, str],
) -> list[tuple[str, str, str]]:
    """Compute ordered ``POST /control set`` steps ``(api_key, current_val, target_val)``."""
    plan: list[tuple[str, str, str]] = []
    # Restore service.<id> entries first (API argument omits "service." prefix).
    svc_keys = sorted(k for k in orig_config if k.startswith("service."))
    for k in svc_keys:
        svc_id = k[len("service.") :]
        cur = reconciled_config.get(k, "1")
        want = orig_config[k]
        if cur != want:
            plan.append((svc_id, cur, want))
    # Restore feature toggles in dependency-safe order (wireless/aa-wireless before prefer-wireless).
    for key in OC2_TOGGLE_KEYS:
        want = orig_config.get(key, "0")
        cur = reconciled_config.get(key, "0")
        if cur != want:
            plan.append((key, cur, want))
    return plan


# ---------------------------------------------------------------------------
# Live hardware orchestration helpers
# ---------------------------------------------------------------------------


def _sample_dps150_once(
    explicit_port: str | None,
    owner: str,
    purpose: str,
) -> dict[str, Any]:
    try:
        port = discover_dps150_port(explicit_port)
        with ResourceLock("dps150", owner=owner, purpose=purpose):
            with Dps150Client(port) as psu:
                st = psu.read_status()
        return {"available": True, "timestamp": utc_now(), "port": port, **st}
    except (PowerError, LockError, ImportError, OSError) as exc:
        return {"available": False, "timestamp": utc_now(), "error": f"{type(exc).__name__}: {exc}"}


def _probe_cmu_boot_id(host: str, ssh_config: Path | None) -> str | None:
    rc, out, _err = run_ssh(
        host,
        ssh_config,
        f"{REMOTE_ENV}cat /proc/sys/kernel/random/boot_id",
        timeout=5.0,
    )
    if rc != 0:
        return None
    return parse_boot_id(out)


def _wait_for_ssh_boot(
    host: str,
    ssh_config: Path | None,
    *,
    prev_boot_id: str | None,
    timeout: float,
) -> tuple[str, float]:
    """Wait until SSH returns a valid kernel ``boot_id`` different from ``prev_boot_id``."""
    t0 = time.monotonic()
    deadline = t0 + timeout
    while True:
        boot_id = _probe_cmu_boot_id(host, ssh_config)
        if boot_id is not None and (prev_boot_id is None or boot_id != prev_boot_id):
            return boot_id, round(time.monotonic() - t0, 2)
        now = time.monotonic()
        if now >= deadline:
            if boot_id is not None and boot_id == prev_boot_id:
                raise SmokeError(
                    f"CMU returned unchanged boot_id {boot_id} after {timeout:.1f}s "
                    "(QuickStart resume instead of cold boot)"
                )
            raise SmokeError(f"timed out after {timeout:.1f}s waiting for SSH on {host}")
        time.sleep(min(2.0, max(0.1, deadline - now)))


def _wait_for_oc_listener(
    host: str,
    ssh_config: Path | None,
    *,
    timeout: float,
) -> dict[str, Any]:
    """Wait until Open Connect's Settings listener on 127.0.0.1:15555 is ready (or fallback detected)."""
    t0 = time.monotonic()
    deadline = t0 + timeout
    probe_cmd = (
        f"{REMOTE_ENV}"
        "up=$(cat /proc/uptime 2>/dev/null || true); "
        "sel=0; [ -f /tmp/open-connect/selected ] && sel=1; "
        "lst=0; [ -s /tmp/open-connect/listener ] && lst=1; "
        "tok=0; [ -s /tmp/open-connect/token ] && tok=1; "
        'printf "UP=%s\\nSEL=%s\\nLST=%s\\nTOK=%s\\n" "$up" "$sel" "$lst" "$tok"'
    )
    last_state: dict[str, Any] = {}
    while True:
        rc, out, _err = run_ssh(host, ssh_config, probe_cmd, timeout=8.0)
        if rc == 0:
            kv: dict[str, str] = {}
            for line in out.splitlines():
                if "=" in line:
                    k, v = line.split("=", 1)
                    kv[k.strip()] = v.strip()
            up_s = parse_uptime(kv.get("UP", ""))
            sel = kv.get("SEL") == "1"
            lst = kv.get("LST") == "1"
            tok = kv.get("TOK") == "1"
            last_state = {"uptime_s": up_s, "selected": sel, "listener": lst, "token": tok}
            if sel and lst and tok:
                return {"ready": True, "wait_s": round(time.monotonic() - t0, 2), **last_state}
            if not sel and up_s is not None and up_s >= 65.0:
                return {
                    "ready": False,
                    "wait_s": round(time.monotonic() - t0, 2),
                    "reason": "boot-select did not publish /tmp/open-connect/selected",
                    **last_state,
                }
        now = time.monotonic()
        if now >= deadline:
            return {
                "ready": False,
                "wait_s": round(time.monotonic() - t0, 2),
                "reason": "timed out waiting for /tmp/open-connect/listener",
                **last_state,
            }
        time.sleep(min(2.0, max(0.1, deadline - now)))


def _post_control_over_ssh(
    host: str,
    ssh_config: Path | None,
    command_tail: str,
    *,
    timeout: float = 15.0,
) -> tuple[int, str, str]:
    """POST ``<token>|<command_tail>`` to ``127.0.0.1:15555/control`` on the CMU via SSH."""
    if not re.fullmatch(r"[a-z0-9|-]{10,200}", command_tail):
        raise SmokeError(f"unsafe /control payload tail: {command_tail!r}")
    http_timeout = max(5, int(timeout) - 5)
    q_tail = shlex.quote(command_tail)
    remote = (
        f"{REMOTE_ENV}set -eu; "
        "tok=$(cat /tmp/open-connect/token); "
        f'body="$tok|"{q_tail}; '
        "len=${#body}; "
        f"http_timeout={http_timeout}; "
        "if command -v curl >/dev/null 2>&1; then "
        '  curl -sS -i -m "$http_timeout" --http1.0 -X POST -H "Expect:" -H "Content-Type: text/plain" '
        '    --data-binary "$body" http://127.0.0.1:15555/control; '
        "elif command -v nc >/dev/null 2>&1; then "
        "  umask 077; "
        "  d=$(mktemp -d /tmp/oc-smoke-ctl-XXXXXX) || exit 98; "
        '  w_pid=""; '
        '  cleanup() { [ -n "$w_pid" ] && kill "$w_pid" 2>/dev/null || true; rm -rf "$d"; }; '
        "  trap cleanup EXIT; "
        "  trap 'exit 1' HUP INT TERM; "
        '  mkfifo "$d/in"; '
        '  (set +e; printf "POST /control HTTP/1.0\\r\\nHost: 127.0.0.1:15555\\r\\nContent-Type: text/plain\\r\\nContent-Length: %s\\r\\n\\r\\n%s" "$len" "$body"; exec sleep "$http_timeout") >"$d/in" 2>/dev/null & '
        "  w_pid=$!; "
        "  nc_rc=0; "
        '  timeout -t "$http_timeout" nc 127.0.0.1 15555 <"$d/in" || nc_rc=$?; '
        '  kill "$w_pid" 2>/dev/null || true; '
        '  wait "$w_pid" 2>/dev/null || true; '
        '  w_pid=""; '
        '  exit "$nc_rc"; '
        "else "
        '  echo "NO_HTTP_CLIENT" >&2; exit 127; '
        "fi"
    )
    return run_ssh(host, ssh_config, remote, timeout=timeout)


def _wait_for_oc_lock_clear(
    host: str,
    ssh_config: Path | None,
    *,
    timeout: float = LOCK_CLEAR_WAIT_SECONDS,
) -> bool:
    """Wait boundedly for ``/tmp/open-connect/lock`` to be released before cutting ACC power."""
    wait_s = max(1, int(round(timeout)))
    script = (
        f"{REMOTE_ENV}"
        "if [ ! -f /tmp/open-connect/lock ] || [ -L /tmp/open-connect/lock ]; then "
        '  echo "LOCK=absent"; exit 0; '
        "fi; "
        "exec 9<>/tmp/open-connect/lock; "
        "i=0; "
        f'while [ "$i" -lt {wait_s} ]; do '
        '  if flock -n -x 9; then echo "LOCK=free"; exit 0; fi; '
        "  i=$((i + 1)); sleep 1; "
        "done; "
        'echo "LOCK=busy"; exit 1'
    )
    rc, _out, _err = run_ssh(host, ssh_config, script, timeout=float(wait_s) + 8.0)
    return rc == 0


def _fetch_core_state(host: str, ssh_config: Path | None) -> dict[str, str]:
    """Read mounts, OC1 record, selected snapshot, OC2 config, manifest, and VERSION in one SSH call."""
    script = (
        f"{REMOTE_ENV}"
        'echo "=== MOUNTS ==="\n'
        "cat /proc/self/mounts 2>/dev/null || true\n"
        'echo "=== OC_BOOT_ID ==="\n'
        "readlink /tmp/open-connect/boot-id 2>/dev/null || true\n"
        'echo "=== SELECTED ==="\n'
        "cat /tmp/open-connect/selected 2>/dev/null || true\n"
        'echo "=== AA_WIRELESS_ON ==="\n'
        "[ -f /tmp/open-connect/feature/aa-wireless.on ] && [ ! -L /tmp/open-connect/feature/aa-wireless.on ] && echo 1 || echo 0\n"
        'echo "=== RECORD ==="\n'
        f"cat {OC_DATA_DIR}/record 2>/dev/null || true\n"
        'pkg=""; cur=""\n'
        f"if [ -f {OC_DATA_DIR}/record ]; then "
        f"IFS='|' read -r _ _ _ pkg _ cur _ < {OC_DATA_DIR}/record 2>/dev/null || true; "
        "fi\n"
        'case "$pkg" in *[!a-f0-9]*) pkg="" ;; esac\n'
        '[ "${#pkg}" -eq 64 ] || pkg=""\n'
        'case "$cur" in *[!a-f0-9]*) cur="" ;; esac\n'
        '[ "${#cur}" -eq 64 ] || cur=""\n'
        'echo "=== SNAP_SHA256 ==="\n'
        f'if [ -n "$cur" ] && [ -f "{OC_DATA_DIR}/snapshots/$cur/files.sha256" ]; then '
        f'  d=$(openssl dgst -sha256 < "{OC_DATA_DIR}/snapshots/$cur/files.sha256"); echo "${{d##* }}"; '
        "fi\n"
        'echo "=== SNAP_BOOT_PLAN ==="\n'
        f'[ -n "$cur" ] && [ -f "{OC_DATA_DIR}/snapshots/$cur/boot.plan" ] && echo 1 || echo 0\n'
        'echo "=== SNAP_RESET_COUNT ==="\n'
        f'[ -n "$cur" ] && [ -f "{OC_DATA_DIR}/snapshots/$cur/reset-count" ] && cat "{OC_DATA_DIR}/snapshots/$cur/reset-count" || true\n'
        'echo "=== SNAP_ACCESS ==="\n'
        f'[ -n "$cur" ] && [ -f "{OC_DATA_DIR}/snapshots/$cur/access" ] && cat "{OC_DATA_DIR}/snapshots/$cur/access" || true\n'
        'echo "=== SNAP_CONFIG ==="\n'
        f'[ -n "$cur" ] && [ -f "{OC_DATA_DIR}/snapshots/$cur/config" ] && cat "{OC_DATA_DIR}/snapshots/$cur/config" || true\n'
        'echo "=== PKG_VERSION ==="\n'
        f'[ -n "$pkg" ] && [ -f "{OC_DATA_DIR}/packages/$pkg/VERSION" ] && cat "{OC_DATA_DIR}/packages/$pkg/VERSION" || true\n'
        'echo "=== PKG_MANIFEST_NO_INST ==="\n'
        f'[ -n "$pkg" ] && [ -f "{OC_DATA_DIR}/packages/$pkg/files.sha256" ] && '
        f'awk \'$2 != "INSTANCE" {{ print $1 "  " $2 }}\' "{OC_DATA_DIR}/packages/$pkg/files.sha256" || true\n'
        'echo "=== IRQ_AFFINITY ==="\n'
        "for n in 55 38 44; do "
        '  v=$(cat "/proc/irq/$n/smp_affinity" 2>/dev/null || echo "<unavailable>"); '
        '  printf "irq%s=%s\\n" "$n" "$v"; '
        "done\n"
    )
    rc, out, err = run_ssh(host, ssh_config, script, timeout=15.0)
    if rc != 0:
        raise SmokeError(
            f"failed to collect core CMU state (rc={rc}): {(err or out).strip()[:300]}"
        )
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in out.splitlines():
        if line.startswith("=== ") and line.endswith(" ==="):
            current = line[4:-4].strip()
            sections[current] = []
        elif current is not None:
            sections[current].append(line)
    return {k: "\n".join(v).strip() for k, v in sections.items()}


def _fetch_mapped_sos_raw(host: str, ssh_config: Path | None) -> str:
    lines = [f"{REMOTE_ENV}"]
    for key, proc_name, so_path in TARGET_SO_MAP:
        q_key = shlex.quote(key)
        q_proc = shlex.quote(proc_name)
        q_so = shlex.quote(so_path)
        lines.append(
            f'echo "=== SO {key} ==="; '
            'pids=""; '
            "for d in /proc/[0-9]*; do "
            '  [ -r "$d/comm" ] || continue; '
            '  IFS= read -r c < "$d/comm" 2>/dev/null || continue; '
            f'  if [ "$c" = {q_proc} ]; then pids="$pids ${{d#/proc/}}"; fi; '
            "done; "
            'echo "PIDS=$pids"; '
            "for p in $pids; do "
            f'  grep -F {q_so} "/proc/$p/maps" 2>/dev/null | while IFS= read -r ml; do echo "MAP=$ml"; done; '
            "done; "
            f": {q_key}"
        )
    rc, out, err = run_ssh(host, ssh_config, "\n".join(lines), timeout=15.0)
    if rc != 0:
        raise SmokeError(
            f"failed to inspect /proc/<pid>/maps (rc={rc}): {(err or out).strip()[:300]}"
        )
    return out


def _poll_mapped_sos(
    host: str,
    ssh_config: Path | None,
    *,
    config: dict[str, str] | None,
    timeout: float = DEFAULT_MAPS_WAIT_SECONDS,
    poll_interval: float = 2.0,
) -> dict[str, Any]:
    """Poll ``/proc/<pid>/maps`` with a bounded deadline so late-starting JCI daemons finish ``dlopen``."""
    t0 = time.monotonic()
    simulated_elapsed = 0.0
    attempts = 0
    while True:
        attempts += 1
        raw = _fetch_mapped_sos_raw(host, ssh_config)
        res = parse_mapped_sos(raw, config=config)
        real_elapsed = time.monotonic() - t0
        elapsed = max(real_elapsed, simulated_elapsed)
        if res["ok"] or elapsed >= timeout:
            res["poll_attempts"] = attempts
            res["wait_s"] = round(real_elapsed, 2)
            return res
        step = min(poll_interval, max(0.1, timeout - elapsed))
        time.sleep(step)
        simulated_elapsed += step


def _fetch_ignition_raw(host: str, ssh_config: Path | None) -> str:
    script = (
        f"{REMOTE_ENV}"
        'pids=""; '
        "for d in /proc/[0-9]*; do "
        '  [ -r "$d/comm" ] || continue; '
        '  IFS= read -r c < "$d/comm" 2>/dev/null || continue; '
        '  if [ "$c" = "ignition" ]; then pids="$pids ${d#/proc/}"; fi; '
        "done; "
        'echo "PIDS=$pids"; '
        "if [ -f /tmp/open-connect/diag-armed ] && [ ! -L /tmp/open-connect/diag-armed ]; then "
        '  echo "DIAG_ARMED=1"; '
        "else "
        '  echo "DIAG_ARMED=0"; '
        "fi; "
        "kbd=$(readlink -f /dev/input/keyboard0 2>/dev/null || echo /dev/input/event1); "
        'echo "KBD_TARGET=$kbd"; '
        "for p in $pids; do "
        '  echo "EXE=$(readlink "/proc/$p/exe" 2>/dev/null || true)"; '
        '  st=$(awk \'{ if (sub(/^.*\\) /, "")) print $1 }\' "/proc/$p/stat" 2>/dev/null || true); '
        '  echo "STATE=$st"; '
        '  for f in "/proc/$p/fd"/*; do '
        '    [ -L "$f" ] || continue; '
        "    n=${f##*/}; "
        '    t=$(readlink "$f" 2>/dev/null || true); '
        '    fl=$(awk \'$1=="flags:"{print $2}\' "/proc/$p/fdinfo/$n" 2>/dev/null || true); '
        '    echo "FD=$n|$t|$fl"; '
        "  done; "
        "  break; "
        "done; "
        'for p in $(ls -l /proc/[0-9]*/fd 2>/dev/null | awk -v k="$kbd" \''
        '/^\\/proc\\/[0-9]+\\/fd:/ { sub(/^\\/proc\\//,""); sub(/\\/fd:$/,""); pid=$0; next } '
        '$NF == "/dev/input/event1" || $NF == k { if (!seen[pid]++) print pid }\'); do '
        '  case " $pids " in *" $p "*) continue ;; esac; '
        '  c=""; IFS= read -r c < "/proc/$p/comm" 2>/dev/null || true; '
        '  echo "OTHER_EVENT1=$p:$c"; '
        "done"
    )
    rc, out, err = run_ssh(host, ssh_config, script, timeout=15.0)
    if rc != 0:
        raise SmokeError(
            f"failed to inspect ignition status (rc={rc}): {(err or out).strip()[:300]}"
        )
    return out


def _fetch_diag_body(
    host: str,
    ssh_config: Path | None,
    sess_path: str,
) -> tuple[int, bytes, bytes]:
    """Run ``session.sh --diag-body smoke`` and return ``(diag_rc, remote_stdout, remote_stderr)``."""
    diag_cmd = (
        f"{REMOTE_ENV}"
        "umask 077; "
        "d=$(mktemp -d /tmp/oc-smoke-diag-XXXXXX) || exit 98; "
        "trap 'rm -rf \"$d\"' EXIT; "
        "trap 'exit 1' HUP INT TERM; "
        f'timeout -t 25 /bin/sh {shlex.quote(sess_path)} --diag-body smoke >"$d/out" 2>"$d/err"; '
        "rc=$?; "
        'out_len=$(wc -c < "$d/out" | tr -d " \\t\\r\\n"); '
        'err_len=$(wc -c < "$d/err" | tr -d " \\t\\r\\n"); '
        'printf "OC_SMOKE_DIAG_V1 rc=%d out=%s err=%s\\n" "$rc" "$out_len" "$err_len"; '
        'cat "$d/out"; '
        'cat "$d/err"'
    )
    ssh_rc, raw_out, ssh_err = run_ssh_bytes(host, ssh_config, diag_cmd, timeout=35.0)
    return parse_diag_body_envelope(ssh_rc, raw_out, ssh_err)


def _fetch_wcp_wakeup_raw(host: str, ssh_config: Path | None, *, window_s: float) -> str:
    sleep_secs = max(1, int(round(window_s)))
    awk_prog = (
        "BEGIN { "
        "for (i = 1; i < ARGC; i++) { "
        "f = ARGV[i]; tid = f; "
        'sub(/^.*\\/task\\//, "", tid); sub(/\\/status$/, "", tid); '
        "if (tid !~ /^[0-9]+$/) continue; "
        'comm = ""; vol = ""; nonvol = ""; '
        "while ((getline line < f) > 0) { "
        'if (index(line, "Name:") == 1) { comm = substr(line, 6); sub(/^[ \\t]+/, "", comm); gsub(/\\|/, "_", comm); } '
        'else if (index(line, "voluntary_ctxt_switches:") == 1) { vol = substr(line, 25); sub(/^[ \\t]+/, "", vol); } '
        'else if (index(line, "nonvoluntary_ctxt_switches:") == 1) { nonvol = substr(line, 28); sub(/^[ \\t]+/, "", nonvol); } '
        "} "
        "close(f); "
        'if (vol != "" && nonvol != "") print "TID=" tid "|comm=" comm "|vol=" vol "|nonvol=" nonvol; '
        "} exit 0; }"
    )
    sample_fn = (
        "dump_threads() { "
        '  echo "UPTIME=$(cat /proc/uptime 2>/dev/null)"; '
        f'  awk {shlex.quote(awk_prog)} "/proc/$pid/task"/*/status 2>/dev/null || true; '
        "}; "
    )
    script = (
        f"{REMOTE_ENV}"
        'echo "=== WCP_STA ==="; '
        "timeout -t 3 /usr/sbin/iw dev wlan0 station dump 2>/dev/null || true; "
        'pid=""; '
        "for d in /proc/[0-9]*; do "
        '  [ -r "$d/comm" ] || continue; '
        '  IFS= read -r c < "$d/comm" 2>/dev/null || continue; '
        '  if [ "$c" = "L_jciCARPLAY" ]; then pid=${d#/proc/}; break; fi; '
        "done; "
        'if [ -n "$pid" ]; then echo "PID=$pid"; fi; '
        f"{sample_fn}"
        'if [ -n "$pid" ]; then '
        '  echo "=== WCP_T0 ==="; dump_threads; '
        f"  sleep {sleep_secs}; "
        '  echo "=== WCP_T1 ==="; dump_threads; '
        "fi"
    )
    rc, out, err = run_ssh(host, ssh_config, script, timeout=sleep_secs + 20.0)
    if rc != 0:
        raise SmokeError(
            f"failed to sample L_jciCARPLAY wakeups (rc={rc}): {(err or out).strip()[:300]}"
        )
    return out


def _read_factory_reset_num(host: str, ssh_config: Path | None) -> dict[str, Any]:
    script = (
        f"{REMOTE_ENV}"
        f"if [ ! -e {FACTORY_RESET_NUM_PATH} ] && [ ! -L {FACTORY_RESET_NUM_PATH} ]; then "
        '  echo "EXISTS=0"; '
        f"elif [ -f {FACTORY_RESET_NUM_PATH} ] && [ ! -L {FACTORY_RESET_NUM_PATH} ]; then "
        '  echo "EXISTS=1"; '
        f"  cat {FACTORY_RESET_NUM_PATH}; "
        "else "
        '  echo "INVALID_TYPE"; '
        "fi"
    )
    rc, out, err = run_ssh(host, ssh_config, script, timeout=10.0)
    if rc != 0:
        raise SmokeError(f"failed to read factoryResetNum.txt (rc={rc}): {(err or out).strip()}")
    if "\n" in out:
        header, raw_body = out.split("\n", 1)
    else:
        header, raw_body = out, ""
    header_s = header.strip()
    if header_s == "EXISTS=0":
        return {"exists": False, "raw": None, "value": 0}
    if header_s == "INVALID_TYPE":
        raise SmokeError(f"refusing non-regular or symlink {FACTORY_RESET_NUM_PATH}")
    if header_s != "EXISTS=1":
        raise SmokeError(f"unexpected output reading factoryResetNum.txt: {out[:200]!r}")
    if not FACTORY_RESET_NUM_RE.fullmatch(raw_body):
        raise SmokeError(f"unexpected invalid factoryResetNum.txt content: {raw_body!r}")
    digits = raw_body.rstrip("\r\n")
    return {"exists": True, "raw": raw_body, "value": int(digits)}


def _write_factory_reset_num(
    host: str,
    ssh_config: Path | None,
    *,
    exists: bool,
    value_text: str | None,
) -> None:
    if not exists:
        script = f"{REMOTE_ENV}set -eu; rm -f {FACTORY_RESET_NUM_PATH}; sync"
        rc, out, err = run_ssh(host, ssh_config, script, timeout=10.0)
        if rc != 0:
            raise SmokeError(
                f"failed to remove factoryResetNum.txt (rc={rc}): {(err or out).strip()}"
            )
        return
    assert value_text is not None
    if not FACTORY_RESET_NUM_RE.fullmatch(value_text):
        raise SmokeError(f"refusing invalid factoryResetNum.txt value: {value_text!r}")
    q_val = shlex.quote(value_text)
    tmp_path = f"{FACTORY_RESET_NUM_PATH}.oc-smoke-tmp"
    script = (
        f"{REMOTE_ENV}set -eu; "
        f"tmp={shlex.quote(tmp_path)}; "
        "trap 'rm -f \"$tmp\"' EXIT; "
        "trap 'exit 1' HUP INT TERM; "
        f"printf '%s' {q_val} > \"$tmp\"; "
        'chmod 644 "$tmp"; '
        f'mv -f "$tmp" {FACTORY_RESET_NUM_PATH}; '
        "sync"
    )
    rc, out, err = run_ssh(host, ssh_config, script, timeout=10.0)
    if rc != 0:
        raise SmokeError(f"failed to write factoryResetNum.txt (rc={rc}): {(err or out).strip()}")


def _evaluate_record_and_snapshot(
    state: dict[str, str],
    *,
    payload: ReleaseZipPayload | None,
    expect_budget: int = 2,
) -> tuple[dict[str, Any], dict[str, str] | None, dict[str, Any] | None]:
    reasons: list[str] = []
    record: dict[str, Any] | None = None
    config: dict[str, str] | None = None
    try:
        record = parse_oc_record(state.get("RECORD", ""))
    except SmokeError as exc:
        reasons.append(f"invalid record: {exc}")

    oc_boot_id = state.get("OC_BOOT_ID", "").strip()
    selected = state.get("SELECTED", "").strip()
    snap_sha = state.get("SNAP_SHA256", "").strip()
    boot_plan = state.get("SNAP_BOOT_PLAN", "").strip() == "1"
    pkg_version = state.get("PKG_VERSION", "").strip()

    if record is not None:
        if record["phase"] != "active" or not record["settled"]:
            reasons.append(f"record not active/settled: phase={record['phase']}")
        if record["budget"] != expect_budget:
            reasons.append(f"trial budget={record['budget']} != expected {expect_budget}")
        if record["acc_off"] != "-":
            reasons.append(f"acc_off not cleared on boot: {record['acc_off']}")
        if not UUID_RE.fullmatch(oc_boot_id):
            reasons.append(f"invalid /tmp/open-connect/boot-id: {oc_boot_id!r}")
        elif record["last_boot"] != oc_boot_id:
            reasons.append(f"record last_boot={record['last_boot']} != oc_boot_id={oc_boot_id}")
        if selected != record["current"]:
            reasons.append(
                f"/tmp/open-connect/selected={selected!r} != current={record['current']}"
            )
        if snap_sha != record["current"]:
            reasons.append(
                f"snapshot files.sha256 digest {snap_sha!r} != current {record['current']}"
            )
        if not boot_plan:
            reasons.append("snapshot missing sealed boot.plan")

        try:
            config = parse_oc2_config(state.get("SNAP_CONFIG", ""))
            if config.get("package") != record["package"]:
                reasons.append(
                    f"snapshot config package={config.get('package')!r} != record package={record['package']}"
                )
        except SmokeError as exc:
            reasons.append(f"invalid snapshot OC2 config: {exc}")

        if payload is not None:
            if pkg_version != payload.version:
                reasons.append(
                    f"installed VERSION={pkg_version!r} != zip VERSION={payload.version!r}"
                )
            expected_rows = [
                ln.strip()
                for ln in payload.manifest_bytes.decode("ascii").splitlines()
                if ln.strip()
            ]
            actual_rows = [
                ln.strip()
                for ln in state.get("PKG_MANIFEST_NO_INST", "").splitlines()
                if ln.strip()
            ]
            if actual_rows != expected_rows:
                reasons.append(
                    f"installed package manifest (excluding INSTANCE) differs from zip "
                    f"({len(actual_rows)} vs {len(expected_rows)} rows)"
                )

    ok = not reasons
    check = {
        "ok": ok,
        "status": "pass" if ok else "fail",
        "record": record,
        "oc_boot_id": oc_boot_id or None,
        "selected": selected or None,
        "snapshot_sha256_verified": bool(record and snap_sha == record["current"]),
        "boot_plan_present": boot_plan,
        "installed_version": pkg_version or None,
        "config": config,
        **({"reason": "; ".join(reasons)} if reasons else {}),
    }
    return check, config, record


def _perform_cold_acc_boot(
    *,
    acc_port: str,
    off_seconds: float,
    boot_timeout: float,
    host: str,
    ssh_config: Path | None,
    prev_boot_id: str | None,
    dps_port: str | None,
    owner: str,
    set_acc_state,
) -> dict[str, Any]:
    """Execute ACC OFF hold (with optional DPS-150 sleep sampling), ACC ON, SSH wait, clock sync."""
    set_acc_state("turning_off")
    send_relay_state(acc_port, False)
    set_acc_state("off")

    dps_samples: list[dict[str, Any]] = []
    dps_available: bool | None = None

    def _take_dps_sample(elapsed_s: float) -> None:
        nonlocal dps_available
        if dps_available is False:
            return
        s = _sample_dps150_once(dps_port, owner, "bench smoke sleep check")
        if s.get("available"):
            dps_available = True
            s["off_elapsed_s"] = round(elapsed_s, 2)
            dps_samples.append(s)
        else:
            dps_available = False
            dps_samples.append(s)

    # Hold ACC OFF for exact off_seconds in bounded chunks so DPS-150 samples track shutdown
    # and mocked time.sleep in offline unit tests finishes deterministically without spinning.
    _take_dps_sample(0.0)
    elapsed = 0.0
    sample_interval = 10.0
    next_sample_at = sample_interval
    while elapsed < off_seconds:
        remaining = off_seconds - elapsed
        step = min(5.0, remaining)
        time.sleep(step)
        elapsed += step
        if elapsed >= off_seconds - 1e-6 or elapsed >= next_sample_at - 1e-6:
            _take_dps_sample(elapsed)
            while next_sample_at <= elapsed + 1e-6:
                next_sample_at += sample_interval

    sleep_check: dict[str, Any]
    valid_dps = [s for s in dps_samples if s.get("available")]
    if valid_dps:
        final_sample = valid_dps[-1]
        min_i = min(float(s["iout_a"]) for s in valid_dps)
        final_i = float(final_sample["iout_a"])
        sleep_ok = final_i < DPS150_SLEEP_CURRENT_A
        sleep_check = {
            "ok": sleep_ok,
            "status": "pass" if sleep_ok else "fail",
            "threshold_a": DPS150_SLEEP_CURRENT_A,
            "min_iout_a": round(min_i, 3),
            "final_iout_a": round(final_i, 3),
            "sample_count": len(valid_dps),
            **(
                {}
                if sleep_ok
                else {
                    "reason": (
                        f"final ACC-OFF sleep current {final_i:.3f} A >= {DPS150_SLEEP_CURRENT_A:.2f} A"
                    )
                }
            ),
        }
    else:
        err_msg = dps_samples[0].get("error") if dps_samples else "DPS-150 not sampled"
        sleep_check = {
            "ok": True,
            "status": "skipped",
            "reason": f"DPS-150 unavailable ({err_msg})",
            "sample_count": 0,
        }

    set_acc_state("turning_on")
    send_relay_state(acc_port, True)
    set_acc_state("on")

    new_boot_id, ssh_wait_s = _wait_for_ssh_boot(
        host, ssh_config, prev_boot_id=prev_boot_id, timeout=boot_timeout
    )
    clock_sync = sync_time_once(host, ssh_config)
    listener_rem = max(30.0, boot_timeout - ssh_wait_s)
    listener_info = _wait_for_oc_listener(host, ssh_config, timeout=listener_rem)

    return {
        "prev_boot_id": prev_boot_id,
        "boot_id": new_boot_id,
        "ssh_wait_s": ssh_wait_s,
        "clock_sync": clock_sync,
        "listener": listener_info,
        "sleep_current_check": sleep_check,
        "dps_samples": dps_samples,
    }


def _run_factory_reset_stage(
    *,
    host: str,
    ssh_config: Path | None,
    acc_port: str,
    off_seconds: float,
    boot_timeout: float,
    dps_port: str | None,
    owner: str,
    bundle_dir: Path,
    orig_boot_id: str,
    orig_record: dict[str, Any],
    orig_config: dict[str, str],
    orig_state: dict[str, str],
    set_acc_state,
    get_acc_state=None,
    status_out: dict[str, Any] | None = None,
    artifacts: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Execute optional #56 factoryResetNum.txt reconciliation test and restore original state."""
    result = status_out if status_out is not None else {}

    # B4 pre-flight guard: refuse --factory-reset if Developer Access is active or unreadable.
    orig_access_raw = orig_state.get("SNAP_ACCESS", "").strip()
    orig_acc_fields = orig_access_raw.split("|") if orig_access_raw else []
    if len(orig_acc_fields) < 3 or orig_acc_fields[:3] != ["0", "0", "-"]:
        msg = (
            "refusing --factory-reset: Open Connect Developer Access must be disabled "
            f"(expected '0|0|-|...', got SNAP_ACCESS={orig_access_raw!r}); "
            "factory reset clears uart/ssh and permanently prunes imported keys"
        )
        result.clear()
        result.update(
            {
                "ok": False,
                "status": "fail",
                "dirty": False,
                "mutated_factory_reset_num": False,
                "reason": msg,
            }
        )
        raise SmokeError(msg)

    try:
        orig_fr = _read_factory_reset_num(host, ssh_config)
    except (Exception, KeyboardInterrupt) as exc:
        result.clear()
        result.update(
            {
                "ok": False,
                "status": "fail",
                "dirty": False,
                "mutated_factory_reset_num": False,
                "reason": f"pre-flight factoryResetNum read failed ({type(exc).__name__}): {exc}",
            }
        )
        raise

    snap_rc_raw = orig_state.get("SNAP_RESET_COUNT", "").strip()
    snap_rc = int(snap_rc_raw) if snap_rc_raw.isdigit() else 0
    target_rc = max(orig_fr["value"], snap_rc) + 1

    backup = {
        "saved_at": utc_now(),
        "orig_boot_id": orig_boot_id,
        "orig_record": orig_record,
        "orig_config": orig_config,
        "orig_snap_reset_count": snap_rc,
        "orig_factory_reset_num": orig_fr,
        "incremented_factory_reset_num": target_rc,
        "orig_access": orig_access_raw or None,
    }
    backup_path = bundle_dir / "factory-reset-backup.json"
    backup_path.write_text(json.dumps(backup, indent=2) + "\n", encoding="utf-8")
    if artifacts is not None:
        artifacts["factory_reset_backup"] = str(backup_path)

    reconciled_reasons: list[str] = []
    restore_steps: list[dict[str, Any]] = []
    restore_ok = False
    fr_num_restored = False
    fr_boot: dict[str, Any] | None = None
    reconciled_config: dict[str, str] | None = None
    reconciled_record: dict[str, Any] | None = None
    restored_config: dict[str, str] | None = None
    post_rc_raw = ""
    post_restore_rc_raw = ""
    mutated_fr_num = False
    caught_exc: BaseException | None = None

    try:
        mutated_fr_num = True
        _write_factory_reset_num(host, ssh_config, exists=True, value_text=f"{target_rc}\n")

        fr_boot = _perform_cold_acc_boot(
            acc_port=acc_port,
            off_seconds=off_seconds,
            boot_timeout=boot_timeout,
            host=host,
            ssh_config=ssh_config,
            prev_boot_id=orig_boot_id,
            dps_port=dps_port,
            owner=owner,
            set_acc_state=set_acc_state,
        )
        if not fr_boot["listener"].get("ready"):
            reconciled_reasons.append(
                "post-factory-reset listener not ready: "
                f"{fr_boot['listener'].get('reason') or 'unknown'}"
            )
        if not fr_boot["sleep_current_check"].get("ok"):
            reconciled_reasons.append(
                "factory-reset ACC-OFF sleep current check failed: "
                f"{fr_boot['sleep_current_check'].get('reason') or 'unknown'}"
            )

        post_state = _fetch_core_state(host, ssh_config)
        mounts_chk = parse_rootfs_mounts(post_state.get("MOUNTS", ""))
        if not mounts_chk["ok"]:
            reconciled_reasons.append(
                f"post-factory-reset rootfs invalid: {mounts_chk.get('reason')}"
            )

        rec_chk, reconciled_config, reconciled_record = _evaluate_record_and_snapshot(
            post_state, payload=None, expect_budget=2
        )
        if not rec_chk["ok"]:
            reconciled_reasons.append(f"post-factory-reset record invalid: {rec_chk.get('reason')}")
        if reconciled_record is not None:
            if reconciled_record["current"] == orig_record["current"]:
                reconciled_reasons.append("snapshot did not change after factoryResetNum increment")
            if reconciled_record["notice"] != "-":
                reconciled_reasons.append(
                    f"expected cleared notice '-' after factory reset, got {reconciled_record['notice']!r}"
                )
        post_rc_raw = post_state.get("SNAP_RESET_COUNT", "").strip()
        if post_rc_raw != str(target_rc):
            reconciled_reasons.append(
                f"reconciled snapshot reset-count={post_rc_raw!r} != expected {str(target_rc)!r}"
            )
        if reconciled_config is not None:
            non_zero = [
                f"{k}={reconciled_config.get(k)}"
                for k in OC2_TOGGLE_KEYS
                if reconciled_config.get(k, "0") != "0"
            ]
            if non_zero:
                reconciled_reasons.append(
                    f"factory reset did not clear all optional toggles: {', '.join(non_zero)}"
                )
            non_default_svcs = [
                f"{k}={v}"
                for k, v in sorted(reconciled_config.items())
                if k.startswith("service.") and v != "1"
            ]
            if non_default_svcs:
                reconciled_reasons.append(
                    f"factory reset did not restore stock service defaults: {', '.join(non_default_svcs)}"
                )
        post_acc = post_state.get("SNAP_ACCESS", "").strip()
        post_acc_fields = post_acc.split("|") if post_acc else []
        if len(post_acc_fields) < 3 or post_acc_fields[:3] != ["0", "0", "-"]:
            reconciled_reasons.append(f"factory reset did not reset access: {post_acc!r}")
    except BaseException as exc:
        caught_exc = exc
        raise
    finally:
        # Always attempt clean restore of factoryResetNum.txt and original OC2 settings!
        phase1_connected = False
        if mutated_fr_num:
            try:
                _write_factory_reset_num(
                    host,
                    ssh_config,
                    exists=bool(orig_fr["exists"]),
                    value_text=orig_fr["raw"],
                )
                verify_fr = _read_factory_reset_num(host, ssh_config)
                phase1_connected = True
                fr_num_restored = (
                    verify_fr["exists"] == orig_fr["exists"]
                    and verify_fr["value"] == orig_fr["value"]
                    and verify_fr["raw"] == orig_fr["raw"]
                )
                if not fr_num_restored:
                    reconciled_reasons.append(
                        f"factoryResetNum verification mismatch after restore: got {verify_fr!r}, "
                        f"expected {orig_fr!r}"
                    )
            except (Exception, KeyboardInterrupt) as exc:
                reconciled_reasons.append(
                    f"factoryResetNum restore failed ({type(exc).__name__}): {exc}"
                )

        if mutated_fr_num and (reconciled_record is None or reconciled_config is None):
            acc_now = get_acc_state() if get_acc_state is not None else "unknown"
            if phase1_connected or acc_now != "off":
                try:
                    probe_state = _fetch_core_state(host, ssh_config)
                    probe_rec = parse_oc_record(probe_state.get("RECORD", ""))
                    probe_cfg = parse_oc2_config(probe_state.get("SNAP_CONFIG", ""))
                    reconciled_record = probe_rec
                    reconciled_config = probe_cfg
                    probe_rc = probe_state.get("SNAP_RESET_COUNT", "").strip()
                    if probe_rc:
                        post_rc_raw = probe_rc
                except (Exception, KeyboardInterrupt) as exc:
                    reconciled_reasons.append(
                        f"post-interrupt core state probe failed ({type(exc).__name__}): {exc}"
                    )
            else:
                reconciled_reasons.append(
                    "skipped config restore probe because ACC is off (CMU unreachable)"
                )

        if reconciled_record is not None and reconciled_config is not None:
            mutating_set_in_flight = False
            try:
                plan = factory_reset_restore_plan(orig_config, reconciled_config)
                cur_rev = reconciled_record["current"]
                for api_key, cur_val, want_val in plan:
                    mutating_set_in_flight = True
                    rc_s, out_s, err_s = _post_control_over_ssh(
                        host,
                        ssh_config,
                        f"{cur_rev}|set|{api_key}|{cur_val}|{want_val}",
                        timeout=FACTORY_RESET_CONTROL_TIMEOUT,
                    )
                    mutating_set_in_flight = False
                    if rc_s != 0:
                        if rc_s in (124, 143, 28):
                            try:
                                _wait_for_oc_lock_clear(
                                    host, ssh_config, timeout=LOCK_CLEAR_WAIT_SECONDS
                                )
                            except (Exception, KeyboardInterrupt):
                                pass
                        raise SmokeError(
                            f"POST /control set {api_key} failed (rc={rc_s}): {(err_s or out_s).strip()[:200]}"
                        )
                    sep = (
                        "\r\n\r\n" if "\r\n\r\n" in out_s else ("\n\n" if "\n\n" in out_s else None)
                    )
                    if sep is None:
                        raise SmokeError(f"set {api_key} missing HTTP separator: {out_s[:200]!r}")
                    head_s, body = out_s.split(sep, 1)
                    st_line = head_s.splitlines()[0].strip() if head_s.splitlines() else ""
                    if not re.match(r"^HTTP/1\.[01]\s+200\b", st_line):
                        raise SmokeError(f"set {api_key} non-200 HTTP status: {st_line!r}")
                    resp = json.loads(body.strip())
                    if not isinstance(resp, dict) or not resp.get("ok"):
                        raise SmokeError(f"set {api_key} rejected: {resp!r}")
                    new_rev = resp.get("revision")
                    if not isinstance(new_rev, str) or not HEX64_RE.fullmatch(new_rev):
                        raise SmokeError(f"set {api_key} returned invalid revision: {new_rev!r}")
                    cur_rev = new_rev
                    restore_steps.append(
                        {"key": api_key, "from": cur_val, "to": want_val, "revision": cur_rev}
                    )

                after_restore = _fetch_core_state(host, ssh_config)
                restored_rc_raw = after_restore.get("SNAP_RESET_COUNT", "").strip()
                if restored_rc_raw:
                    post_restore_rc_raw = restored_rc_raw
                restored_config = parse_oc2_config(after_restore.get("SNAP_CONFIG", ""))
                mismatches = []
                for k in sorted(set(orig_config) | set(restored_config)):
                    if k in ("metadata", "package", "service-ids"):
                        continue
                    default_v = "0" if k in OC2_TOGGLE_KEYS else None
                    if orig_config.get(k, default_v) != restored_config.get(k, default_v):
                        mismatches.append(
                            f"{k}:{restored_config.get(k, default_v)}!={orig_config.get(k, default_v)}"
                        )
                if mismatches:
                    reconciled_reasons.append(f"restored config mismatch: {', '.join(mismatches)}")
                else:
                    restore_ok = True
            except (Exception, KeyboardInterrupt) as exc:
                if mutating_set_in_flight:
                    try:
                        _wait_for_oc_lock_clear(host, ssh_config, timeout=LOCK_CLEAR_WAIT_SECONDS)
                    except (Exception, KeyboardInterrupt):
                        pass
                reconciled_reasons.append(f"config restore failed ({type(exc).__name__}): {exc}")
        elif mutated_fr_num:
            reconciled_reasons.append(
                "config restore did not run: reconciled record/config unavailable"
            )

        dirty = mutated_fr_num and (not fr_num_restored or not restore_ok)
        all_reasons = list(reconciled_reasons)
        if caught_exc is not None:
            all_reasons.insert(0, f"stage aborted ({type(caught_exc).__name__}): {caught_exc}")
        ok = caught_exc is None and not all_reasons and fr_num_restored and restore_ok
        rc_text = post_restore_rc_raw or post_rc_raw
        snap_rc_after: int | str | None
        if rc_text and rc_text.isdigit():
            snap_rc_after = int(rc_text)
        elif rc_text:
            snap_rc_after = rc_text
        else:
            snap_rc_after = None

        result.clear()
        result.update(
            {
                "ok": ok,
                "status": "pass" if ok else "fail",
                "dirty": dirty,
                "mutated_factory_reset_num": mutated_fr_num,
                "backup_path": str(backup_path),
                "orig_factory_reset_num": orig_fr["value"],
                "orig_factory_reset_existed": orig_fr["exists"],
                "incremented_to": target_rc,
                "snapshot_reset_count_before": snap_rc,
                "snapshot_reset_count_after": snap_rc_after,
                "snapshot_reset_count_note": (
                    f"factoryResetNum.txt restored to {orig_fr['value']} "
                    f"(existed={orig_fr['exists']}); active snapshot reset-count remains at "
                    f"{snap_rc_after if snap_rc_after is not None else target_rc} until reinstall"
                ),
                "boot_id": fr_boot["boot_id"] if fr_boot else None,
                "listener": fr_boot["listener"] if fr_boot else None,
                "sleep_current_check": fr_boot["sleep_current_check"] if fr_boot else None,
                "reconciled_snapshot": reconciled_record["current"] if reconciled_record else None,
                "factory_reset_num_restored": fr_num_restored,
                "config_restored": restore_ok,
                "restore_step_count": len(restore_steps),
                "restore_steps": restore_steps,
                "next_boot_applies_restored_config": restore_ok,
                "dps_samples": fr_boot["dps_samples"] if fr_boot else [],
                **({"reason": "; ".join(all_reasons)} if all_reasons else {}),
            }
        )

    return result


def _build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--live",
        action="store_true",
        default=argparse.SUPPRESS,
        help="execute live smoke run against cmu-bench (default: dry run)",
    )
    common.add_argument(
        "--host",
        default=argparse.SUPPRESS,
        help=f"trusted CMU SSH host alias (default: {DEFAULT_SSH_HOST})",
    )
    common.add_argument(
        "--ssh-config",
        type=Path,
        default=argparse.SUPPRESS,
        help=f"SSH config path (auto-detects {DEFAULT_SSH_CONFIG_REL} if present)",
    )
    common.add_argument(
        "--acc-port",
        default=argparse.SUPPRESS,
        help="explicit LCUS-1 ACC relay serial port (overrides OC_ACC_RELAY_PORT / auto 1A86:7523)",
    )
    common.add_argument(
        "--dps-port",
        default=argparse.SUPPRESS,
        help="explicit FNIRSI DPS-150 serial port (overrides OC_DPS150_PORT / auto 2E3C:5740)",
    )

    parser = argparse.ArgumentParser(
        prog="oc bench smoke",
        description=(
            "Repeatable 1-command cmu-bench pre-release hardware smoke suite. "
            "Dry-run by default; pass --live with a fresh --bundle to execute. "
            "Always restores ACC OFF in a finally block unless --keep-acc-on is passed."
        ),
        parents=[common],
    )
    src_group = parser.add_mutually_exclusive_group()
    src_group.add_argument(
        "--zip",
        dest="zip_path",
        type=Path,
        default=None,
        help="path to release USB zip (mutually exclusive with --skip-install)",
    )
    src_group.add_argument(
        "--skip-install",
        action="store_true",
        help="skip staging/installing a release zip and verify the already-installed CMU",
    )
    parser.add_argument(
        "--bundle",
        type=Path,
        default=None,
        help="fresh output directory for smoke-report.json, diag-body.txt/.err, and captures (required for --live)",
    )
    parser.add_argument(
        "--off-seconds",
        type=float,
        default=DEFAULT_OFF_SECONDS,
        help=f"seconds to hold ACC OFF during cold boot (default: {DEFAULT_OFF_SECONDS}; >= {MIN_OFF_SECONDS} unless --allow-short)",
    )
    parser.add_argument(
        "--allow-short",
        action="store_true",
        help="allow --off-seconds < 15 (may trigger QuickStart resume instead of cold shutdown)",
    )
    parser.add_argument(
        "--boot-timeout",
        type=float,
        default=DEFAULT_BOOT_TIMEOUT,
        help=f"seconds to wait for SSH and Open Connect readiness after ACC ON (default: {DEFAULT_BOOT_TIMEOUT})",
    )
    parser.add_argument(
        "--factory-reset",
        action="store_true",
        help="run optional #56 factoryResetNum.txt reconciliation test and cleanly restore original config",
    )
    parser.add_argument(
        "--check-wcp",
        action="store_true",
        help="run optional Wireless CarPlay L_jciCARPLAY wakeup-rate check over a bounded window",
    )
    parser.add_argument(
        "--wcp-seconds",
        type=float,
        default=DEFAULT_WCP_SECONDS,
        help=f"sampling window in seconds for --check-wcp (default: {DEFAULT_WCP_SECONDS})",
    )
    parser.add_argument(
        "--wcp-max-hz",
        type=float,
        default=DEFAULT_WCP_MAX_HZ,
        help=f"maximum allowed L_jciCARPLAY thread wakeup rate in Hz (default: {DEFAULT_WCP_MAX_HZ})",
    )
    parser.add_argument(
        "--snap-cam",
        action="store_true",
        help="capture optional bench webcam snapshot display.jpg under ResourceLock('camera')",
    )
    parser.add_argument(
        "--keep-acc-on",
        action="store_true",
        help="opt-in: leave ACC ON when finished (default ALWAYS restores ACC OFF in finally)",
    )
    parser.add_argument(
        "--owner",
        default=os.environ.get("HC_TERMINAL_ID") or f"oc-smoke-{os.getpid()}",
        help="owner label for peripheral locks",
    )
    return parser


def smoke_main(argv: list[str] | None = None) -> int:
    """CLI entry point for ``oc bench smoke``."""
    parser = _build_parser()
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))

    live = bool(getattr(args, "live", False))
    host = getattr(args, "host", DEFAULT_SSH_HOST)
    explicit_ssh_cfg = getattr(args, "ssh_config", None)
    explicit_acc_port = getattr(args, "acc_port", None)
    explicit_dps_port = getattr(args, "dps_port", None)

    try:
        validate_host(host)
    except ValueError as exc:
        parser.error(str(exc))

    if explicit_ssh_cfg is not None and not explicit_ssh_cfg.is_file():
        parser.error(f"ssh config does not exist: {explicit_ssh_cfg}")
    ssh_cfg = resolve_default_ssh_config(explicit_ssh_cfg)

    if not 0 < args.off_seconds <= 600:
        parser.error("--off-seconds must be > 0 and <= 600")
    if args.off_seconds < MIN_OFF_SECONDS and not args.allow_short:
        parser.error(
            f"--off-seconds < {MIN_OFF_SECONDS:g} may not allow full CMU shutdown; "
            f"use >= {MIN_OFF_SECONDS:g} or pass --allow-short"
        )
    if not 1.0 <= args.boot_timeout <= 600.0:
        parser.error("--boot-timeout must be between 1 and 600 seconds")
    if not 1.0 <= args.wcp_seconds <= 60.0:
        parser.error("--wcp-seconds must be between 1 and 60 seconds")
    if not 1.0 <= args.wcp_max_hz <= 2000.0:
        parser.error("--wcp-max-hz must be between 1 and 2000 Hz")
    if not args.skip_install and args.zip_path is None:
        parser.error("--zip is required unless --skip-install is passed")

    payload: ReleaseZipPayload | None = None
    if args.zip_path is not None:
        if not args.zip_path.is_file():
            parser.error(f"release zip does not exist: {args.zip_path}")
        try:
            payload = inspect_release_zip(args.zip_path)
        except SmokeError as exc:
            print(json.dumps({"outcome": "error", "error": f"SmokeError: {exc}"}, indent=2))
            return 1

    planned_stages: list[str] = []
    if not args.skip_install:
        planned_stages.append("stage_and_install_zip")
    planned_stages.extend(
        [
            "cold_acc_boot_and_sleep_check",
            "sync_time",
            "verify_rootfs_mounts",
            "verify_record_budget_snapshot",
            "verify_irq55_affinity",
            "verify_mapped_sos",
            "verify_ignition_no_eviocgrab",
            "verify_control_aa_transport",
            "verify_diag_body",
        ]
    )
    if args.check_wcp:
        planned_stages.append("verify_wcp_wakeup_rate")
    if args.snap_cam:
        planned_stages.append("capture_webcam_snapshot")
    if args.factory_reset:
        planned_stages.append("verify_factory_reset_and_restore")
    if not args.keep_acc_on:
        planned_stages.append("restore_acc_off")

    if not live:
        preview: dict[str, Any] = {
            "outcome": "dry_run_not_executed",
            "live": False,
            "opens_ssh": False,
            "opens_acc_relay": False,
            "opens_dps150": False,
            "opens_camera": False,
            "modifies_device": False,
            "host": host,
            "ssh_config": str(ssh_cfg) if ssh_cfg else None,
            "acc_port": explicit_acc_port
            or os.environ.get("OC_ACC_RELAY_PORT")
            or "auto (VID:PID 1A86:7523)",
            "dps_port": explicit_dps_port
            or os.environ.get("OC_DPS150_PORT")
            or "auto (VID:PID 2E3C:5740)",
            "bundle": str(args.bundle) if args.bundle else None,
            "skip_install": bool(args.skip_install),
            "zip": str(args.zip_path) if args.zip_path else None,
            "zip_summary": payload.summary() if payload else None,
            "off_seconds": args.off_seconds,
            "boot_timeout": args.boot_timeout,
            "factory_reset": bool(args.factory_reset),
            "check_wcp": bool(args.check_wcp),
            "wcp_seconds": args.wcp_seconds if args.check_wcp else None,
            "wcp_max_hz": args.wcp_max_hz if args.check_wcp else None,
            "snap_cam": bool(args.snap_cam),
            "keep_acc_on": bool(args.keep_acc_on),
            "planned_stages": planned_stages,
        }
        print(json.dumps(preview, indent=2))
        return 0

    if args.bundle is None:
        parser.error("--live requires --bundle")
    if args.bundle.is_symlink():
        parser.error(f"bundle path must not be a symlink: {args.bundle}")
    if args.bundle.exists():
        if not args.bundle.is_dir():
            parser.error(f"bundle path exists and is not a directory: {args.bundle}")
        if any(args.bundle.iterdir()):
            parser.error(f"bundle directory already exists and is non-empty: {args.bundle}")

    bundle_dir: Path = args.bundle
    bundle_dir.mkdir(parents=True, mode=0o700, exist_ok=True)

    started_at = utc_now()
    prev_sigterm = _install_sigterm_as_keyboard_interrupt()

    acc_port: str | None = None
    acc_state = "unknown"  # unknown | turning_on | on | turning_off | off
    acc_left_on = False
    acc_restored_off = False
    acc_cleanup_error: str | None = None

    def _set_acc_state(new_state: str) -> None:
        nonlocal acc_state
        acc_state = new_state

    checks: dict[str, Any] = {}
    artifacts: dict[str, str] = {}
    power_telemetry: dict[str, Any] = {}
    install_info: dict[str, Any] | None = None
    boot_info: dict[str, Any] | None = None
    outcome = "error"
    error_msg: str | None = None
    exit_code = 1

    try:
        acc_port = explicit_acc_port or os.environ.get("OC_ACC_RELAY_PORT") or discover_relay_port()

        # Optional pre-flight DPS-150 reading (non-fatal if no DPS-150 attached).
        pre_dps = _sample_dps150_once(explicit_dps_port, args.owner, "bench smoke preflight")
        power_telemetry["preflight"] = pre_dps
        if pre_dps.get("available") and not pre_dps.get("output_on"):
            raise SmokeError("FNIRSI DPS-150 12 V B+ output is OFF; enable B+ before running smoke")

        pre_boot_id = _probe_cmu_boot_id(host, ssh_cfg)
        if pre_boot_id is not None:
            _set_acc_state("on")

        # Stage 1: Install release zip unless --skip-install.
        if not args.skip_install:
            assert payload is not None
            if pre_boot_id is None:
                _set_acc_state("turning_on")
                send_relay_state(acc_port, True)
                _set_acc_state("on")
                pre_boot_id, _ = _wait_for_ssh_boot(
                    host, ssh_cfg, prev_boot_id=None, timeout=args.boot_timeout
                )
            install_info = stage_and_install_zip(host, ssh_cfg, payload)
            checks["install"] = {"ok": True, "status": "pass", **install_info}
        else:
            checks["install"] = {
                "ok": True,
                "status": "skipped",
                "reason": "--skip-install passed",
            }

        # Stage 2: Cold ACC boot + optional DPS-150 sleep current check + clock sync.
        boot_info = _perform_cold_acc_boot(
            acc_port=acc_port,
            off_seconds=args.off_seconds,
            boot_timeout=args.boot_timeout,
            host=host,
            ssh_config=ssh_cfg,
            prev_boot_id=pre_boot_id,
            dps_port=explicit_dps_port,
            owner=args.owner,
            set_acc_state=_set_acc_state,
        )
        listener_ready = bool(boot_info["listener"].get("ready"))
        cold_boot_reason = (
            None
            if listener_ready
            else (
                boot_info["listener"].get("reason")
                or "Open Connect listener not ready after cold boot"
            )
        )
        checks["cold_boot"] = {
            "ok": listener_ready,
            "status": "pass" if listener_ready else "fail",
            "prev_boot_id": boot_info["prev_boot_id"],
            "boot_id": boot_info["boot_id"],
            "ssh_wait_s": boot_info["ssh_wait_s"],
            "clock_sync": boot_info["clock_sync"],
            "listener": boot_info["listener"],
            **({"reason": cold_boot_reason} if cold_boot_reason else {}),
        }
        checks["sleep_current"] = boot_info["sleep_current_check"]
        power_telemetry["cold_boot_off_samples"] = boot_info["dps_samples"]

        post_dps = _sample_dps150_once(explicit_dps_port, args.owner, "bench smoke active")
        power_telemetry["post_boot_active"] = post_dps

        # Stage 3: Core CMU assertions.
        core_state = _fetch_core_state(host, ssh_cfg)
        checks["rootfs_mount"] = parse_rootfs_mounts(core_state.get("MOUNTS", ""))

        rec_check, active_config, active_record = _evaluate_record_and_snapshot(
            core_state,
            payload=None if args.skip_install else payload,
            expect_budget=2,
        )
        checks["record_and_budget"] = rec_check

        checks["irq55_affinity"] = parse_irq_affinity(
            core_state.get("IRQ_AFFINITY", ""),
            expected_mask=2,
            required=wireless_tuning_expected(active_config),
        )

        checks["mapped_sos"] = _poll_mapped_sos(
            host, ssh_cfg, config=active_config, timeout=DEFAULT_MAPS_WAIT_SECONDS
        )

        ignition_raw = _fetch_ignition_raw(host, ssh_cfg)
        checks["ignition"] = parse_ignition_status(ignition_raw)

        if active_config is None:
            checks["control_aa_transport"] = evaluate_control_aa_transport(
                None, core_state.get("AA_WIRELESS_ON", ""), 0, "", ""
            )
        else:
            rc_ctl, out_ctl, err_ctl = _post_control_over_ssh(host, ssh_cfg, "-|aa|transport|-|-")
            checks["control_aa_transport"] = evaluate_control_aa_transport(
                active_config,
                core_state.get("AA_WIRELESS_ON", ""),
                rc_ctl,
                out_ctl,
                err_ctl,
            )

        # Stage 4: session.sh --diag-body (diag_rc=0, err_bytes=0).
        if active_record is None:
            checks["diag_body"] = {
                "ok": False,
                "status": "fail",
                "reason": "cannot locate session.sh without valid OC1 record",
            }
        else:
            pkg_id = active_record["package"]
            sess_path = f"{OC_DATA_DIR}/packages/{pkg_id}/session.sh"
            try:
                diag_rc, diag_out_b, diag_err_b = _fetch_diag_body(host, ssh_cfg, sess_path)
                diag_txt = bundle_dir / "diag-body.txt"
                diag_err = bundle_dir / "diag-body.err"
                diag_txt.write_bytes(diag_out_b)
                diag_err.write_bytes(diag_err_b)
                artifacts["diag_body_txt"] = str(diag_txt)
                artifacts["diag_body_err"] = str(diag_err)
                checks["diag_body"] = parse_diag_body_result(diag_rc, diag_out_b, diag_err_b)
            except SmokeError as exc:
                checks["diag_body"] = {
                    "ok": False,
                    "status": "fail",
                    "reason": str(exc),
                }

        # Stage 5: Optional --check-wcp L_jciCARPLAY wakeup-rate check.
        if args.check_wcp:
            ctl_resp = checks.get("control_aa_transport", {}).get("response")
            aa_wl_active = bool(
                isinstance(ctl_resp, dict)
                and ctl_resp.get("ok") is True
                and ctl_resp.get("active") is True
                and ctl_resp.get("transport") == "wireless"
            )
            wcp_raw = _fetch_wcp_wakeup_raw(host, ssh_cfg, window_s=args.wcp_seconds)
            checks["wcp_wakeup_rate"] = parse_wcp_wakeup_sample(
                wcp_raw, max_hz=args.wcp_max_hz, aa_wireless_active=aa_wl_active
            )

        # Stage 6: Optional --snap-cam serialized webcam snapshot.
        if args.snap_cam:
            try:
                snap_path = bundle_dir / "display.jpg"
                with ResourceLock("camera", owner=args.owner, purpose="bench smoke snap"):
                    snap_info = capture_snapshot(snap_path)
                artifacts["webcam_snapshot"] = str(snap_path)
                checks["webcam_snapshot"] = {"ok": True, "status": "pass", **snap_info}
            except (CaptureError, LockError, OSError, subprocess.TimeoutExpired) as exc:
                checks["webcam_snapshot"] = {
                    "ok": False,
                    "status": "fail",
                    "reason": f"{type(exc).__name__}: {exc}",
                }

        # Stage 7: Optional --factory-reset (#56) reconciliation + clean restore.
        if args.factory_reset:
            if active_record is None or active_config is None:
                checks["factory_reset"] = {
                    "ok": False,
                    "status": "fail",
                    "dirty": False,
                    "mutated_factory_reset_num": False,
                    "reason": "cannot run --factory-reset without valid initial record/config",
                }
            else:
                fr_status: dict[str, Any] = {}
                checks["factory_reset"] = fr_status
                _run_factory_reset_stage(
                    host=host,
                    ssh_config=ssh_cfg,
                    acc_port=acc_port,
                    off_seconds=args.off_seconds,
                    boot_timeout=args.boot_timeout,
                    dps_port=explicit_dps_port,
                    owner=args.owner,
                    bundle_dir=bundle_dir,
                    orig_boot_id=boot_info["boot_id"],
                    orig_record=active_record,
                    orig_config=active_config,
                    orig_state=core_state,
                    set_acc_state=_set_acc_state,
                    get_acc_state=lambda: acc_state,
                    status_out=fr_status,
                    artifacts=artifacts,
                )

        all_passed = all(bool(c.get("ok")) for c in checks.values())
        outcome = "passed" if all_passed else "failed"
        exit_code = 0 if all_passed else 1
    except KeyboardInterrupt as exc:
        outcome = "interrupted"
        error_msg = f"{type(exc).__name__}: {exc}"
        exit_code = 1
    except Exception as exc:
        outcome = "error"
        error_msg = f"{type(exc).__name__}: {exc}"
        exit_code = 1
    finally:
        fr_entry = checks.get("factory_reset")
        if isinstance(fr_entry, dict):
            fr_dps = fr_entry.pop("dps_samples", None)
            if fr_dps:
                power_telemetry["factory_reset_off_samples"] = fr_dps
        factory_reset_dirty = bool(isinstance(fr_entry, dict) and fr_entry.get("dirty"))
        if factory_reset_dirty:
            outcome = "unknown"
            exit_code = 2

        try:
            if not args.keep_acc_on and acc_port is not None:
                if acc_state == "off":
                    acc_restored_off = True
                    acc_left_on = False
                else:
                    cleanup_prev_sigterm = signal.signal(signal.SIGTERM, signal.SIG_IGN)
                    try:
                        send_relay_state(acc_port, False)
                        acc_state = "off"
                        acc_restored_off = True
                        acc_left_on = False
                    except (Exception, KeyboardInterrupt) as exc:
                        acc_restored_off = False
                        acc_left_on = True
                        acc_cleanup_error = f"{type(exc).__name__}: {exc}"
                        outcome = "unknown"
                        exit_code = 2
                    finally:
                        signal.signal(signal.SIGTERM, cleanup_prev_sigterm)
            elif args.keep_acc_on:
                acc_left_on = acc_state != "off"
        finally:
            signal.signal(signal.SIGTERM, prev_sigterm)

        if power_telemetry:
            try:
                pwr_path = bundle_dir / "power-telemetry.json"
                pwr_path.write_text(json.dumps(power_telemetry, indent=2) + "\n", encoding="utf-8")
                artifacts["power_telemetry"] = str(pwr_path)
            except OSError:
                pass

        report: dict[str, Any] = {
            "outcome": outcome,
            "started_at": started_at,
            "finished_at": utc_now(),
            "host": host,
            "ssh_config": str(ssh_cfg) if ssh_cfg else None,
            "acc_port": acc_port,
            "bundle": str(bundle_dir),
            "skip_install": bool(args.skip_install),
            "zip_summary": payload.summary() if payload else None,
            "keep_acc_on": bool(args.keep_acc_on),
            "acc_state": acc_state,
            "acc_restored_off": acc_restored_off,
            "acc_left_on": acc_left_on,
            "acc_cleanup_error": acc_cleanup_error,
            "factory_reset_dirty": factory_reset_dirty,
            "error": error_msg,
            "failed_checks": [k for k, v in checks.items() if not v.get("ok")],
            "skipped_checks": [k for k, v in checks.items() if v.get("status") == "skipped"],
            "checks": checks,
            "artifacts": artifacts,
        }
        try:
            report_path = bundle_dir / "smoke-report.json"
            report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
            report["report_path"] = str(report_path)
        except OSError:
            pass
        print(json.dumps(report, indent=2))

    return exit_code

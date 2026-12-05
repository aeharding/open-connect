# Use the host CLI

For wiring, start with [bench setup](bench-setup.md).
The CLI runs on your computer and does not install a daemon or package on the CMU.
`oc uart` and profile commands (`setup`/`status`/`teardown`) use UART;
`sample`, `sync-time`, `watch`, `doctor`, and `smoke` use an existing trusted SSH
connection (defaulting to `--host cmu-bench` and auto-discovering
`.bench-state/replacement-ssh.conf` when present); `acc` controls the LCUS-1 USB
serial relay; `power` reads/toggles the FNIRSI DPS-150 12 V B+ supply; `cam`
captures serialized webcam frames and mic audio; `phones` inspects and logs
attached Android (`adb`) and iOS (`libimobiledevice`) devices; and `mux` controls
the bench USB 2.0 matrix and isolated ACC board.

## Install and preview

From the checkout:

~~~sh
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/oc --help
.venv/bin/oc bench setup
~~~

The last command is a **dry run**: no device opens, changes or receipt writes.
Bench commands below can also use python -m open_connect. Run commands directly;
Herdr is used for agent communication.

## Bench profile

The current profile enables silent Entertainment UI testing through Mazda's
Audio Manager API. No TAU or speakers are required. This does not emulate the
tuner or establish working playback.

| Command | Behavior |
| --- | --- |
| oc bench setup | Enable the whole current development profile |
| oc bench status | Read actual state and whether our ownership still applies |
| oc bench teardown | Disable only a change owned by setup on this service instance |

Before live use, establish an idle root shell on **74.00.324A NA**, then close
your serial terminal. Bench-profile commands do not log in or reset the device. Our current
runner accepts FT232R 0403:6001 adapters. Set `OC_UART_SERIAL` to your exact serial
number before launching commands; the project bench defaults to A9048JM0.

Choose one operation; use a fresh bundle directory each time:

~~~sh
.venv/bin/oc bench status --live --solicit-prompt --bundle runs/my-status
.venv/bin/oc bench setup --live --solicit-prompt --bundle runs/my-setup
.venv/bin/oc bench teardown --live --solicit-prompt --bundle runs/my-teardown
~~~

The profile is **runtime-only**, with no startup hook. After reboot/service
replacement, check status before setup. Teardown leaves pre-enabled audio alone
and does not uninstall product mods or restore every user setting.

The private receipt is .bench-state/profile.json relative to the working directory.
Run from the same checkout, or pass the same explicit --state path each time.
Keep it; deleting it discards ownership information. Use --state to select a
different receipt explicitly. Only one program should own UART at a time.
--solicit-prompt sends one CR: use it only when the shell is known to be idle.

## Private firmware checks

Use the [installer development guide](installer-development.md#private-firmware-checks)
to check the actual Make/shell release against private exact-original firmware
files. This is host validation and does not install anything on the CMU.

Use the maintained USB backend for installation, settings, recovery and removal.

## Record RAM, CPU and I/O over SSH

Use an already authenticated UID-0 SSH alias for exact **74.00.324A NA**.
Preview the request, then choose a fresh private output directory:

~~~sh
.venv/bin/oc bench sample --seconds 180 --interval 1
.venv/bin/oc bench sample --live --seconds 180 --interval 1 \
  --bundle runs/my-resources
~~~

Defaults to `--host cmu-bench` and auto-discovers `.bench-state/replacement-ssh.conf`
when present; pass `--host <alias>` and `--ssh-config /path/to/config` to override.
The host key must already be trusted; the tool does not provision access or accept
unknown host keys. It uses the system SSH client and opens no UART or camera.

The finite shell collector runs from stdin and only reads the CMU. It checks the
firmware and binds the trace to one boot. No startup hook, package, settings change
or target output file is created. `--seconds` accepts 1–600; `--interval` is a
1–30 second **minimum pause**, with actual sample start/end times retained.
By default it reads system counters only. Detailed process discovery has measurable
CPU cost: opt in with repeated `--process` options using exact kernel comm names,
for example `--process jci --process opera --process carplayd`. Use a longer pause
for that trace when appropriate and measure its overhead separately.

The bundle contains the exact collector sources and hashes, raw SSH output,
`trace.json` with system/process counters, and `memory.csv` with named kernel RAM
fields in their original kB units. Missing fields stay empty; a process that exits
or reuses its PID during a read is marked unstable. CPU ticks and I/O counters are
retained for interval analysis. RSS includes shared pages; do not sum it as physical
RAM usage. This collector does not take PSS snapshots.

`outcome=recorded` establishes a complete resource trace, not a timing result or
performance improvement. Record the phone, workload, feature/service selections
and exact installed build with the batch. Collection starts when SSH runs the
script; it does not cover earlier startup. Keep raw bundles private and publish
reviewed derived results following [Performance evidence](performance.md).

## USB installer build

The owner installer is separate from `oc`. Build its complete USB bundle with
Make, Clang, LLD, llvm-objcopy, OpenSSL and zip:

~~~sh
make release OUT=runs/my-release
~~~

This does not require Python, an installed `oc`, private OEM inputs or a connected
CMU. CI provides the ZIP and `SHA256SUMS` as `usb-installer`. See the
[installer development guide](installer-development.md) for builds and qualification limits
and [Quick start](usb-installer.md) for installation.
Checksums detect damaged payloads; they are not a package-signing scheme.

## Low-level UART

First [open the serial terminal](bench-setup.md#first-boot) and establish an
authenticated UID-0 shell on exact 74.00.324A NA. UART login credentials on the
replacement v74 bench remain unqualified; owner-key SSH works separately.
Close the terminal before running a live command. These operations do not log in
automatically. Read-only receive needs no authenticated shell.

~~~sh
.venv/bin/oc uart --help
.venv/bin/oc uart --action identify
~~~

The second command previews an identity check. Live operations additionally need
--live and a fresh --bundle. The existing receive, identify, command and restricted
exact-file export actions are available; consult help for their arguments.
Receive is read-only and never solicits a prompt.

## Read the result

Exit 0 means the reported operation completed—including a dry run or local build,
which does not prove device state. For any nonzero exit, read `outcome` and the
saved bundle:

- `oc uart` and `oc bench setup`/`status`/`teardown` report `failed` (exit 1)
  when an operation fails before uncertain device execution, or `unknown`
  (exit 2) when UART execution or port/lock cleanup is uncertain; `oc uart`
  also reports `remote_nonzero` (exit 3) when a framed remote command returns a
  nonzero status.
- `oc bench sample` reports `incomplete_preserved` (exit 1) when SSH sampling
  fails, is interrupted, or returns an incomplete trace while retaining raw output.
- `oc bench acc` reports `ok` (exit 0), `failed` (exit 1), or `unknown` (exit 2)
  with `acc_left_off: true` if a `cycle` is interrupted after turning ACC off.
- `oc bench sync-time` reports `synced` (exit 0) or `failed` (exit 1).
- `oc bench watch` reports `recorded` (exit 0) when at least one boot or UART byte
  is captured, or `no_boot_observed` (exit 1) when no boot or UART data is observed.
- `oc bench doctor` reports `ok` (exit 0) when all probed subsystems pass, or
  `degraded` (exit 1) with `degraded_subsystems` listing failed checks.
- `oc bench power` reports `ok` (exit 0), `error` (exit 1), or `unknown` (exit 2)
  with `bplus_left_off: true` if `power cycle` fails or is interrupted while 12 V B+
  output is off.
- `oc bench cam` reports `ok` (exit 0) or `error` (exit 1).
- `oc bench phones` reports `ok` (exit 0) or `error` (exit 1).
- `oc bench mux` reports `ok` (exit 0) or `failed` (exit 1).
- `oc bench smoke` reports `passed` (exit 0), `failed`/`error`/`interrupted` (exit 1)
  after restoring ACC OFF, or `unknown` (exit 2) if ACC OFF cleanup fails in its
  `finally` block (`acc_left_on: true`) or if `--factory-reset` leaves flash/config
  restoration incomplete (`factory_reset_dirty: true`).

Never infer “nothing changed” from an error or blindly retry.

For active bench setup, require outcome=verified and bench_profile.active=true.
A verified status may correctly report inactive or expired ownership.
Raw UART evidence is private under the requested runs/ bundle.

[Host tests](https://github.com/aeharding/open-connect/blob/main/CONTRIBUTING.md) cover these operations without hardware.
The [v74 qualification record](installer-development.md#qualification) describes
the silent bench fixture and its limits.

## Control the LCUS-1 ACC relay

On benches wired with a USB-C LCUS-1 CH340 relay (`VID:PID 1A86:7523`, `9600 8N1`),
use `oc bench acc` to switch ACC while B+ stays powered:

~~~sh
oc bench acc cycle                         # dry run
oc bench acc cycle --off-seconds 40 --live # full cold shutdown + restart
oc bench acc off --live
oc bench acc on --live
~~~

`cycle` requires `--off-seconds >= 15` by default (pass `--allow-short` only when
intentionally testing QuickStart resume) so the CMU shuts down completely and the
ignition observer records sustained ACC OFF. Pass `--port` or set `OC_ACC_RELAY_PORT`
when multiple `1A86:7523` adapters are connected.

## Sync the bench CMU RAM clock

Cold bench boots without a GPS antenna start at `1970-01-01`, which causes Android Auto
TLS certificate checks to fail. Sync the RAM clock from host UTC over a trusted SSH alias
(zero flash writes; verifies `/dev/ffx01p1` stays read-only; defaults to `--host cmu-bench`
and auto-discovers `.bench-state/replacement-ssh.conf` when present):

~~~sh
.venv/bin/oc bench sync-time
.venv/bin/oc bench sync-time --live
~~~

## Record continuous logs and watchdog forensics

`/var/log/running_log/log` lives on tmpfs and is lost on reboot, while Service Manager's
watchdog gives an unresponsive service only 5 seconds between `SIGTERM` and `SIGKILL`.
Run `oc bench watch` during live bench work to keep full forensic evidence across reboots
(defaults to `--host cmu-bench` and auto-discovers `.bench-state/replacement-ssh.conf`
when present):

~~~sh
.venv/bin/oc bench watch --bundle runs/bench-logs/session1 --sync-time --live
~~~

Useful optional flags on `oc bench watch`:

- `--seconds N`: stop automatically after `N` seconds instead of running until `Ctrl-C`.
- `--process NAME` (repeatable): override the default watched process list (`L_jciAAPA`, `aap_service`, `BdsMainThread`, `L_jciBCA`, `L_jciCARPLAY`, `carplayd`) for early-boot and watchdog forensic snapshots.
- `--uart-port PORT` and `--owner NAME`: attach the optional read-only UART logger (`115200 8N1`, exclusive `AdapterLock`, RTS/DTR inactive before open) under an explicit lock-owner label.

At the bundle root (`<bundle>/`), `oc bench watch` saves `events.jsonl`, `summary.json`,
and (when `--uart-port` is passed) `uart.log`.

Per boot (`boot-NNN-<boot_id[:8]>/`), `oc bench watch` saves:

- `running_log.log`: continuous stream of `/var/log/running_log/log` from line 1 across reboots
  (resuming from `lines_seen + 1` on same-boot SSH reattach; note BusyBox `tail -f` follows the
  open file descriptor rather than filename if `/var/log/running_log/log` rotates mid-boot).
- `tail_ssh.stderr`: SSH stderr diagnostics from the log stream.
- `early_snap0.txt` and `early_snap1.txt`: boot-connect and `+10 s` snapshots of watched
  processes (default `L_jciAAPA`, `aap_service`, `BdsMainThread`, `L_jciBCA`, `L_jciCARPLAY`, `carplayd`) with every thread's `comm`,
  `wchan`, `stat` (user PC/SP), `status`, `stack`, `fd/*`, `maps`, `ipcs -q`, and feature MD5s.
- `watchdog_snap_NN.txt`: immediate forensic dump triggered in real time when Service Manager
  logs a heartbeat timeout, `SM_StopServiceWithKillTimeout`, `reset_board="yes"`, or signal kill,
  prioritizing the named service and PID before `SIGKILL`.
- `post_reboot/`: any newly created `/data_persist/log/saved_logs/*.tar.bz2` tarballs and
  `/data_persist/log/error_logs/log` lines appended since the prior boot.
- `boot_summary.json`: per-boot metadata, snapshot results, and recorded watchdog triggers.

## Capture the CMU screen over SSH

With authenticated SSH on the v74 bench, Mazda’s Wayland screenshot utility
returns the current 800 × 480 display as a PNG. Replace `my-cmu` with your
verified SSH host alias. Pick a fresh output filename on your computer.

~~~sh
ssh -T my-cmu 'sh -s' > home.png <<'CMU'
set -eu
d=$(mktemp -d /tmp/oc-screen-XXXXXX)
trap 'rm -f "$d/wayland-screenshot.png"; rmdir "$d"' EXIT
cd "$d"
XDG_RUNTIME_DIR=/tmp WAYLAND_DISPLAY=wayland-0 timeout -t 8 /usr/bin/screenshot >/dev/null
cat wayland-screenshot.png
CMU
~~~

The PNG captures Mazda’s Wayland surface. CarPlay can use a separate projection
plane, so use a hardware camera to establish what that screen actually shows.

This uses the system SSH client, as does resource sampling above. General SSH
support for the other bench operations remains tracked in
[issue #15](https://github.com/aeharding/open-connect/issues/15).

## Bench pre-flight, DPS-150 power, webcam/mic, phone logs & USB matrix

All commands below default to a dry run unless `--live` is passed:

~~~sh
# 1. Read-only pre-flight health check across DPS-150, ACC relay, UART, CMU SSH, webcam & phones
.venv/bin/oc bench doctor --live

# 2. FNIRSI DPS-150 12 V B+ telemetry & safe output control (never modifies voltage/current setpoints)
.venv/bin/oc bench power status --live
.venv/bin/oc bench power sample --duration 10 --interval 0.5 --output runs/power.csv --live
.venv/bin/oc bench power on --live
.venv/bin/oc bench power off --live
.venv/bin/oc bench power cycle --off-seconds 5 --live

# 3. Serialized bench webcam snapshot & microphone audio RMS/peak check
.venv/bin/oc bench cam list --live
.venv/bin/oc bench cam snap --output runs/display.jpg --live
.venv/bin/oc bench cam audio --output runs/bench-audio.wav --duration 3 --live

# 4. Attached Android (adb) & iOS (libimobiledevice) status + synchronized log capture
.venv/bin/oc bench phones status --live
.venv/bin/oc bench phones logs --bundle runs/phone-logs --duration 10 --live

# 5. Open Connect Bench USB 2.0 matrix & isolated ACC controller (when installed)
.venv/bin/oc bench mux ping --live
.venv/bin/oc bench mux status --live
.venv/bin/oc bench mux usb dev0 --wait --live
~~~

Note on CH340 coexistence: both the standalone LCUS-1 ACC relay and the
[bench USB matrix controller](https://github.com/aeharding/open-connect/blob/main/hardware/bench-usb-mux/README.md)
use CH340 USB-serial bridges (`VID:PID 1A86:7523`). `oc bench mux` safely
auto-probes CH340 ports with `PING`, while standalone `oc bench acc` expects a
unique `1A86:7523` port unless `--port` or `OC_ACC_RELAY_PORT` is set when both
devices are attached.

## Pre-release hardware smoke suite

Use `oc bench smoke` for repeatable 1-command `cmu-bench` sign-off on a release USB zip
(`--zip`, mutually exclusive with `--skip-install` for an already-installed CMU). It defaults
to a dry run unless `--live` is supplied, auto-detects `.bench-state/replacement-ssh.conf`,
and **always** restores ACC OFF in a `finally` block unless `--keep-acc-on` is passed
(handling `SIGTERM` cleanly and returning exit code `2` with `outcome: "unknown"` if ACC OFF
cleanup fails (`acc_left_on: true`) or if `--factory-reset` leaves flash/config restoration
incomplete (`factory_reset_dirty: true`)):

~~~sh
# Dry-run preview (validates zip manifest/SHA-256 locally without touching hardware)
.venv/bin/oc bench smoke --zip runs/release/open-connect-0.3.0-usb.zip

# Live pre-release install + 40 s cold boot + full hardware assertions
.venv/bin/oc bench smoke --live --zip runs/release/open-connect-0.3.0-usb.zip \
  --bundle runs/smoke-rc1 --check-wcp --snap-cam --factory-reset

# Verify an already-installed CMU without re-installing a zip
.venv/bin/oc bench smoke --live --skip-install --bundle runs/smoke-verify
~~~

`--live` requires a fresh, non-symlink `--bundle` directory and saves `smoke-report.json`,
`diag-body.txt`, `diag-body.err`, optional `power-telemetry.json` (DPS-150 sleep current
`< 0.15 A`), optional `display.jpg` (`--snap-cam`, under `ResourceLock("camera")`), and
optional `factory-reset-backup.json` (`--factory-reset`, which tests `#56`
`factoryResetNum.txt` reconciliation). `--factory-reset` refuses to run if Open Connect
Developer Access (`uart`/`ssh`/imported key) is active; after verifying reconciliation, it
restores `factoryResetNum.txt` and original OC2 settings (applied on the next boot), while
the active snapshot's `reset-count` remains at `target_rc` until the next `install` (so
repeated `--skip-install --factory-reset` runs advance snapshot `reset-count`).
`--check-wcp` skips when no `wlan0` station is associated or when the sole `wlan0` station is
an active Wireless Android Auto session (`aa|transport` `active: true, transport: "wireless"`);
confirm an active iPhone Wireless CarPlay session for release sign-off since `wlan0` station
count cannot distinguish iOS CarPlay from other non-AA Wi-Fi clients. Core assertions verify
`relfs ro,noatime` rootfs & `rw` `/tmp/mnt/data_persist` mounts, OC1 record & `3 -> 2` trial
budget, verified snapshot integrity, `IRQ 55` `smp_affinity=2`, mapped
`carplay-dialog.so`/`aa.so`/`usbmgr.so` shims, `ignition` running without `EVIOCGRAB` on
`/dev/input/event1`, live `POST /control` `aa|transport|-|-` JSON (validated against active OC2
config and runtime marker), and `session.sh --diag-body` (`diag_rc=0`, `err_bytes=0`).

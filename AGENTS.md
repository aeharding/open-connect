# Agent instructions

Read [STEERING.md](STEERING.md) for user direction and [PLAN.md](PLAN.md) for priorities.
Read `.bench-state/hardware.md` (local, gitignored) for live bench hardware/SSH
configuration; [docs/bench-state.txt](docs/bench-state.txt) is a frozen historical
handoff, not live lab state.
Historical plans, ready profiles and assignments are evidence, not current authority.

## Ownership and pace

One primary owns integration, complete validation, bench operation and recovery.
Delegate independent fixes in isolated branches when useful. During the current
architecture refinement, use multiple fresh adversarial peers in repeated rounds
to challenge code quality, Mazda patterns, ownership and unnecessary complexity.
Keep the findings and their dispositions in GitHub issues; refine that list as
fixes and new evidence arrive. Verify claimed bugs and have revised code reviewed
again. No standing specialists. Use Gemini 4 Neon (`Gemini 4 Neon (XHigh)` via
`agy`) for major-plan, architecture critique, and final PR reviews as described
in CONTRIBUTING.md; do not use Astra for reviews. Peers are equals with room to
challenge the approach. Keep live bench ownership serialized.
Spawn fresh ephemeral agents via `hc run --bg --name <name> ...` nested under the
current session; do not reuse the owner's previously open sessions, and do not
pass `--no-parent` unless intentionally detaching from `hc wait --children`.
Wait with `hc wait` and clean up with `hc kill` and `hc rm` when done.
Answer the user promptly; status questions do not cancel ongoing work.
Current work is bench hacking, with no real-car installations. Favor quick,
bounded experiments and usable increments. Keep working toward the release path;
experiments need not be release blockers. Batch edits and checks, reuse working
procedures, and repeat hardware checks only for affected behavior. Do not impose
production qualification on each experiment. Avoid duplicated audits, tooling and
logs. Apply STEERING.md: outcome first,
early prior art, one decision per experiment, and separate device/tooling failures.

Run commands and file operations directly, including Git, builds and tests.
Use `herdr-core` (`hc`) only for agent delegation, waiting, and cleanup. Give
uploads and boot observers
explicit deadlines long enough to complete. Keep UART/camera ownership serialized
and close owned resources. Match process identity before termination.
The user supplies physical resources; agents handle software operation. Do not
ask the user to press buttons, dismiss dialogs or rewire things to complete agent work.

## Code and documentation

- tooling/open_connect/: host Python; nothing here is installed on the CMU.
- cmu/: target integration code, including firmware adapters and probes.
- tests/: maintained host tests, including the semantic CLI and bench profile.
- Superseded research probes live in Git history; do not keep a parallel prototype tree.
- docs/: Markdown sources for the GitHub Pages site: setup, usage and CMU findings.
  Navigation and site settings are in zensical.toml. Use Git for historical records.
- GitHub issues/PRs: work queue and review. No separate progress-dashboard requirement.

The installed `.venv/bin/oc` command (or `.venv/bin/python -m open_connect`; `.venv/bin` is not
on default `PATH`) is only for bench instrumentation: `oc uart` for low-level UART and `oc bench`
for all 13 bench subcommands — pre-flight health (`doctor`), pre-release hardware smoke (`smoke`),
DPS-150 12 V B+ power (`power`), LCUS-1 ACC relay (`acc`), USB 2.0 matrix & isolated ACC board
(`mux`), webcam/mic capture (`cam`), attached Android/iOS phones (`phones`), RAM clock sync
(`sync-time`), continuous `running_log` & watchdog flight recorder (`watch`), SSH resource sampling
(`sample`), and the runtime UART bench profile (`setup`/`status`/`teardown`). All five SSH bench
commands (`doctor`, `smoke`, `sync-time`, `watch`, `sample`) default to `--host cmu-bench` and
auto-discover `.bench-state/replacement-ssh.conf` when present.
Release builds use Make/shell and standard native compiler/linker tools directly.
Keep installer logic in static files; generate compiled assets and data manifests
only. Do not add Python packaging/code generation or custom ELF linking.
Use one simple UI/backend command contract and one authoritative durable
transaction record. See STEERING.md for the release implementation direction.
See [docs/cli.md](docs/cli.md) for bench operations.

### Turn-1 Quickstart & Verification Matrix

Use `.venv/bin/oc`, `.venv/bin/python`, `.venv/bin/ruff`, and `.venv/bin/zensical` directly
(none of `.venv/bin/*` are on default `PATH`; run `.venv/bin/oc bench --help` for the full command list).

- **Local verification (macOS & Linux — run relevant checks before opening a PR):**
  - Host Python lint/format: `.venv/bin/ruff check tooling tests` and `.venv/bin/ruff format --check tooling tests`
  - CMU UI/JS ES5 & fixtures: `make check-ui`
  - C static analysis (mandatory CI gate): `make -j$(sysctl -n hw.ncpu 2>/dev/null || nproc) check-static-analysis`
  - Public USB release build: `make release OUT=runs/<name>`
  - Offline host suite (includes ASan/UBSan C parser fuzz corpus): `.venv/bin/python tests/run_offline.py`
  - Docs site strict link & anchor check: `.venv/bin/zensical build --clean --strict`
  - Optional private OEM check (only when local private firmware trees exist): `.venv/bin/python tests/check_firmware.py`
- **Linux-CI-only suites (do not run natively on macOS):**
  - `tests/run_arm_qemu.py` — Linux + `root` + `qemu-user` (ARMv7 userspace ELF/tmpfs harness).
  - `tests/run_cmu_sim.py` — Linux `bubblewrap` + `xvfb-run` + `open-connect-sim` + private firmware `.up` (CI matrix across NA/EU/ADR).

Then run only relevant hardware checks on `cmu-bench`.
Do not change historical manifests to claim old evidence used new code.

## Device work

Current supported exact v74 baselines are `74.00.324A NA` (`cmu150_NA`),
`74.00.324A EU` (`cmu150_EU`), and `74.00.333A ADR` (`cmu150_ADR`); release
qualification is in progress.
Confirm actual identity before operations; remembered paths/PIDs/inodes are not authority.
Read `.bench-state/hardware.md` (local, gitignored) if present for this lab's exact SSH
alias/config, serial ports, power supply, and attached test phones.

### Bench hardware and forensic tooling

- **UART:** 115200/8N1, no flow control, RTS/DTR inactive. The adapter is presently
  pinned to FT232R VID:PID 0403:6001, serial A9048JM0 by default. Other benches
  explicitly set OC_UART_SERIAL before launching a process; that same identity binds
  the lock and every re-enumeration. Re-enumerate before opening.
  A shell can persist after port closure; establish its actual state before commands.
- **ACC relay (LCUS-1 USB-C, CH340 VID:PID 1A86:7523):** Controls switched 12 V ACC
  while B+ stays powered (`9600 8N1` via `pyserial`, `ON=A0 01 01 A2`, `OFF=A0 01 00 A1`).
  Use `.venv/bin/oc bench acc {on,off,cycle} --live` (auto-discovers unique `1A86:7523` or uses
  `OC_ACC_RELAY_PORT`/`--port`; check `.bench-state/hardware.md` for whether `oc bench mux` is
  also installed on this bench). Always hold ACC OFF at least **15 s** (default **40 s**)
  so the CMU shuts down completely instead of QuickStart-resuming and so `ignition` observes
  `>= 3 s` ACC OFF to replenish `oc-boot`'s 3-boot trial budget. Do not rely on repeated
  software `reboot`s for multi-boot testing — 3 software reboots without ACC OFF trip
  3-strike stock fallback.
- **12 V power supply (FNIRSI DPS-150):** Supplies constant B+ (leave its verified voltage
  setting unchanged; use the ACC relay for normal power cycles). Use `.venv/bin/oc bench power status --live`
  for live V/A/W & sleep-current telemetry (`< 0.15 A` = sleep), `.venv/bin/oc bench power sample --live`
  for power traces, or `.venv/bin/oc bench power cycle --live` for hard B+ recovery when ACC OFF is insufficient.
- **Pre-flight check, smoke suite, webcam/mic & phone logs:** Use `.venv/bin/oc bench doctor --live` for a single read-only
  health check across DPS-150, ACC relay, UART, CMU SSH, webcam, and test phones; `.venv/bin/oc bench smoke --zip <zip> --bundle <dir> --live`
  (or `--skip-install`, plus optional `--factory-reset`, `--check-wcp`, `--snap-cam`) for repeatable 1-command
  pre-release hardware verification with guaranteed `finally:` ACC OFF cleanup (dry-run by default);
  `.venv/bin/oc bench cam snap` / `.venv/bin/oc bench cam audio` (serialized lock) for display frames and bench audio RMS verification;
  and `.venv/bin/oc bench phones status` / `.venv/bin/oc bench phones logs` for synchronized `adb logcat` + `idevicesyslog`.
- **Ethernet SSH & RAM clock sync:** Bench USB Ethernet is powered by the ACC rail (drops
  immediately on ACC OFF, returns ~32–36 s after ACC ON). Cold ACC boots reset the bench
  CMU clock to `1970-01-01` (no GPS antenna); use `.venv/bin/oc bench sync-time --live` (zero flash
  writes; auto-discovers `.bench-state/replacement-ssh.conf`) when testing Android Auto TLS.
- **Watchdog flight recorder (`.venv/bin/oc bench watch --bundle runs/bench-logs/<name> --live`):**
  Run during live bench debugging and boot testing so tmpfs `/var/log/running_log/log` is
  streamed continuously into `<bundle>/boot-NNN-<boot_id[:8]>/`, early-boot and pre-`SIGKILL`
  watchdog thread/PC/FD/maps/`ipcs -q` forensics are captured automatically (defaulting to
  `L_jciAAPA`, `aap_service`, `BdsMainThread`, `L_jciBCA`, `L_jciCARPLAY`, `carplayd`), and
  post-reboot `/data_persist/log/saved_logs/*` tarballs + `error_logs/log` deltas are harvested automatically.
- **Test phones & display:** Check `.bench-state/hardware.md` for attached ADB/iOS test
  devices and bench hardware inventory, and [docs/cli.md](docs/cli.md) for Wayland screenshot / camera commands.

### CarPlay / AA / Wireless Bench Playbook & Traps

Start wireless CarPlay/AA investigations with [docs/cmu/wireless-diagnostics.md](docs/cmu/wireless-diagnostics.md)
(live `/tmp/open-connect/touch-cp.diag`, `aa-wireless.diag`, `touch-aa.diag`, `wl12xx` debugfs quirks,
and `AF_PACKET ETH_P_ALL` capture on Linux 3.0.35) and
[docs/cmu/wireless-android-auto.md](docs/cmu/wireless-android-auto.md) (RF/BT coexistence and `composed/<pkg>/` architecture):

- **Never kill `hostapd` manually on the CMU:** `L_NMS_svc` tears down `wlan0`'s `192.168.100.1/24`,
  stops `udhcpd`, and marks Wi-Fi disabled until reboot (and caches `/jci/nms/ap_profiles.xml` once at boot).
- **Never mount or bind-mount under `/tmp/open-connect/`:** `oc_mounts_mode()` (`oc-guard.c`) forbids
  any mount at or beneath `/tmp/open-connect` and fails live reinstalls with `root_mount_changed`;
  stock rootfs aliases must live under `/tmp/open-connect-orig/`.
- **Keep test phones at `-30..-45 dBm` (`~0.3–1 m`):** Placing a phone directly on the bare bench CMU
  (`-5..-6 dBm`) triggers deterministic near-field RF overload `onDebugErrorAlert 12` drops.
- **Never send commands to an unauthenticated stock v74 UART login prompt:** Stock UART credentials
  are unqualified; never guess logins or pass `--solicit-prompt` unless an authenticated root shell
  or Developer Options UART is verified active (use read-only UART receive or SSH instead).
- **Use `.venv/bin/oc bench cam snap --live` for projection planes:** Mazda's Wayland `/usr/bin/screenshot`
  captures only Mazda's Wayland surface and misses CarPlay/AA video rendered on a separate hardware plane.

Use finite operations, exact-base checks, preserved originals and independent undo.
Uncertain transmission is not permission to resend. Preserve raw failures and
reconcile from fresh evidence. Long mutating programs must be staged as data,
verified, then executed through a short guarded entry.
The existing runner limits physical input lines to 600 bytes and paces TX.
BusyBox grep lacks -x; timeout uses -t SECONDS; use observed capabilities.

For native replacement, retain same-filesystem hardlink holds across loaded-module
lifetime. Restoring disk bytes does not unload modified code. Verify physical root
mount flags, actual mappings and restored-original startup when closing a trial.
Keep the stock frontend heartbeat and native initialization/cleanup intact.
CMU JavaScript must follow stock CMU loading, input, transition and lifecycle
patterns. Inspect the equivalent stock path first and preserve framework
ownership. Justify and document necessary deviations with source or runtime
evidence, as required by the owner rule in STEERING.md.

Treat Opera `Navigate`, including a `javascript:` URL, as browser navigation:
it cancels pending resource loads. Product code must not use it for routine
JavaScript execution or teardown already completed by the owning frontend.
Necessary USB launch/removal must check the current session and its close state
before crossing that boundary. Preserve native loading, heartbeat and watchdogs.

Installed Settings and the transient installer popup have independent ownership.
Settings loads only from the boot-selected installed package; USB must never
replace its code, row, callbacks or backend, or make entry wait for USB verification.
The popup sends maintenance choices to the backend and never installs a Settings
interface into the running browser. Updates take effect through normal restart.
Cleanup affects only the interface/session that created it. Preserve one durable
transaction record and protection against conflicting changes. See STEERING.md.

For changes to navigation, teardown or maintenance, cover partial module delivery,
late/failed replies, cancellation and real dialog lifecycle callbacks in behavior
tests. Native verification must witness dependency registration and framework
idle beyond the reproduced failure window. See the
[v74 diagnosis](docs/reverse-engineering.md#usb-browser-navigation-and-settings-ownership-on-v74).

## Publication

Use aeharding/open-connect, branches and PRs. Original work is AGPL-3.0-or-later.
Before merging any PR, obtain an independent adversarial review of the final
revision and resolve blockers. This includes docs-only changes and deletions.
Follow CONTRIBUTING.md; ephemeral review agents are explicitly authorized for this.
Never publish ignored OEM files, credentials, raw captures or incompatible comparison
adaptations. Reviewed direct UI screenshots for the owner guide are allowed;
see docs/documentation.md. Stage an explicit reviewed file set; see THIRD_PARTY.md.
Live bench hardware/SSH state belongs in local gitignored `.bench-state/hardware.md`
(keep frozen `docs/bench-state.txt` historical); new knowledge belongs in
docs/reverse-engineering.md with a concise supporting record when needed.

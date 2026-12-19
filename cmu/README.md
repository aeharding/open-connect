# CMU code

This directory contains the code installed or run on the head unit. Host bench
instrumentation lives in `tooling/open_connect/` and is never installed here.

`bench/intake.sh` collects read-only observations from an authenticated replacement
CMU. It is bench instrumentation and is excluded from the release bundle. See the
[v74 porting and intake record](../docs/cmu/firmware74.md) for its use and limits.

## Standalone installer

| Files in `installer/` | Responsibility |
| --- | --- |
| `run.sh`, `session.sh`, `loader.js`, `usb-service.sh` | Stage verified USB bytes and own one transient maintenance session |
| `api.c`, `core/oc-api.c`, `service.sh` | Native local POST server and Settings/USB maintenance engine under BusyBox `tcpsvd`; separate installed and USB listener ownership |
| `runtime.js`, `dialog.js`, `settings.js`, `carplay.js`, `system-hook.js`, `base-logging.js` | Boot-selected installed Settings, native input/page lifecycle, CarPlay auto-show and Opera UI/logging hooks |
| `maintenance.js` | Independent USB choices, progress and installed completion; no Settings replacement |
| `install.c`, `core/oc-compose.c`, `core/oc-txn.c` | Cold USB installer, exact v74 firmware composer, transactional state engine and slow-path `--boot-recover` |
| `core/oc-core.h`, `core/oc-hash.c`, `core/oc-io.c`, `core/oc-manifest.c`, `core/oc-record.c`, `core/oc-guard.c`, `core/oc-config.c`, `core/oc-root.c`, `core/oc-access.c`, `core/oc-render.c`, `mmui.S`, `vui.S`, `console.sh` | Shared freestanding C primitives, exact v74 guards, canonical OC2 preferences, rootfs/NVRAM publisher, console/SSH composition and native profile rendering |
| `startup-hook.sh`, `startup-join.sh`, `ignition.c`, `defer-gap2.sh`, `defer-nav.sh`, `nng-speed.sh` | Select a complete RAM configuration before Mazda's normal services, bound repeated attempts, defer optional services and apply boot-scoped navigation speed-unlock overrides |
| `boot-select.c`, `core/oc-boot.c`, `core/oc-plan.c`, `core/oc-store.c` | Modular freestanding C core: seal verified boot inputs, select unchanged snapshots, and safely prune unreachable generations |
| `services.tsv`, `ui-modules.tsv`, `preferences.awk`, `sm-profile.awk`, `ui-profile.awk` | Built-in Services/UI catalogs, AWK OC2 composition loader, RAM Service Manager composer and sparse UI profile composer |
| `wireless.sh`, `wireless-device.awk` | A finite pre-Device-Manager RAM configuration step and narrow native wireless service arguments |

The browser sends `POST /control` to installed port `15555` or transient USB port
`15557` on `127.0.0.1`, with `Content-Type:
text/plain` and body `token|revision|operation|arg0|arg1|arg2`. Missing arguments
are `-`. Responses are JSON. The 32-character session token is data supplied by
the loader or a meta element in the privately composed index. The revision binds
the current snapshot; pending recovery uses its unique transaction revision.
Allowed operations are `status`, `install`, `set`, `uninstall`, `recover`,
`restart`, `dismiss`, `import` and `export`. No shell commands or paths come from browser input.

The installed client, menu row, program and catalog belong to the boot-selected
package. USB insertion never replaces them. Across a package update, the running
view reports restart pending and refuses generation-specific edits until restart;
ordinary saved preferences within the same package remain usable. The popup has
its own token, requests, native dialog and lifetime. The two owners arbitrate the
one native modal surface, including suspended progress and pending saves.

`status|settings` is a lightweight saved-state read, also used for USB chooser
metadata. `status|completion` alone requests the full current-boot completion
proof. Default full status reconciles uncertain mutations. Native `status|session`
checks the caller's own close marker; installed-only `status|media` discovers a
runner's final eligible USB offer. `status|session` and `status|media` skip the
transaction lock; `status|settings` acquires a shared lock, while
`status|completion` and default `status|-` take the exclusive lock. Every
changing command still validates its
revision and physical prerequisites under the writer lock. Maintenance shows
native progress before requesting its change or restart.

The only authoritative durable operation/startup record is
`/tmp/mnt/data_persist/open-connect/record`. It references immutable originals,
packages and before/after snapshots. A prepared record is flushed before target
writes. Recovery accepts only the prepared before/after values; unknown later
changes stop the operation. Checked file and directory flushes precede commit.

After verified restoration, the record enters `purge`. The RAM backend deletes
the persistent tree, retaining that record until every other entry is gone.
USB recovery can finish a partial purge or remove its final empty directory.
No installer files or backups remain after successful uninstall. The retired
checkpoint slot and an always-false `undo` response field only allow handoff
from v0.2.0-dev.1; there is no Undo command. Its already-removed installations
offer Uninstall on a new USB to discard their retained files.

Startup integration, touchscreen NVRAM and optional developer login/SSH settings
change in place, with verified originals retained for uninstall.
The native libraries, service configuration, index and paired JavaScript are
composed privately and copied into a fixed RAM directory for the selected boot.
Update and uninstall leave that boot's mapped native bytes intact until restart.
The root filesystem is returned to read-only after startup-file publication.

The dev.9 startup path installs `/usr/bin/open-connect-boot-select` as a trusted
root helper. Its optional snapshot descriptor records the digest, mode and
package; the baseline records absence. An unknown existing path is refused.
The transaction installs the helper before activating its hook. Uninstall
restores the original hook before removing the helper, preserving the explicit
absence check through cleanup. Independent undo uses a compatible dev.9 USB;
unpublished dev.8 downgrade behavior is not supported.

Maintenance fully hashes the OEM, package and composed files, renders both board
profiles, and seals their metadata in `boot.plan` before committing the current
snapshot. The native selector hashes the small snapshot manifest and plan,
checks complete member coverage and metadata, and checks selected executable/UI
bytes while copying them to RAM. It checks firmware identity, physical mounts,
NVRAM, login holds and the actual boot ID. Metadata reuse detects ordinary drift;
it cannot prove uncopied bytes against silent corruption or privileged changes.
Mismatches before debit fall back to the native slow-path `install --boot-recover`
verifier. Lock contention, duplicate selection and ambiguous durable writes select factory behavior.

Both record flushes precede feature publication. The sole durable record retains
the same attempt budget and ignition rules. A Service Manager one-shot after
`stage_3` verifies and stages the Settings listener independently of USB.
Autostart launches a separately verified RAM ignition observer on both
selected and valid exhausted-budget boots. The installed UI loads its own RAM
assets and attaches locally; opening Settings fetches fresh backend status.
Installed boot-status requests retry within one shared twelve-second deadline
while the listener becomes available.
These implementation checks do not establish startup parity; see the
[matched stock comparison and limits](../docs/stock-startup-comparison.md).

After VBS renders its normal Device Manager XML, one bounded pre-Device-Manager
process (`open_connect_wireless`, running `wireless.sh` + `wireless-device.awk`)
runs on every selected boot before releasing Device Manager initialization: it
sets `uiIAPRestartChargingThreshold` to `101` in all modes (disabling the legacy
iAP2 100%→90% stop/restart charging cycle, #339), sets `NaviSupported` to `TRUE`
when `hud-nav.on` is staged (enabling iAP2 CarPlay RouteGuidance on wired and
wireless CarPlay), and, only when Wireless CarPlay
(`wireless=1`) is enabled, changes `bWifiSupport` and `bOOBSupport` to `TRUE`
along with wireless service arguments in the selected RAM profile.
The physical master XML, board detection, GPS and native modules stay original.
Failure preserves the generated XML and releases ordinary initialization; an
ephemeral applied value contributes to the existing status response. Preferences
remain in the same immutable snapshot and authoritative durable record.

`core/oc-root.c` (`oc_nvram_change`) compares the expected NVRAM value before changing and
committing it. It preserves the distinction between absent, enable and disable.
`features/disclaimer/` contains the independently authored native bypass,
`features/aa/` builds the unified `aa.so` (`jciAAPA` interposer for capacitive
multi-touch and `<density>` XML splicing via `touch.c`, Wireless Android Auto
via `wireless.c`, Active Driving Display turn-by-turn HUD forwarding via `hud.c`
+ shared `features/hud/vbs-hud.h`, and native `MDModeDisplayFirstDialog` consent
bypass, gated independently by `aa-touch.on`, `aa-density`, `aa-wireless.on`,
`hud-nav.on`, and `warning.on`), `aa-nms.so`
(`blm_nms_svc` interposer used only when `aa-wireless=1` with `wireless=0` so
stock `libjciuianetmgmt.so` does not tear down `wlan0` AP mode), and `aa-tcp.so`
(freestanding `aap_service` `LD_PRELOAD` interposer launched via
`aap-service-wrap.sh` when `aa-wireless=1` to re-arm `TCP_QUICKACK` after
positive `recv()` reads without disrupting pthread cancellation), and
`features/carplay/` holds the CarPlay multi-touch shim (`carplay-touch.so`) and
the `jciCARPLAY` interposer (`carplay-dialog.so`, linking `dialog.c` for native
`DisplayDialogSignal` consent bypass gated on `warning.on`, `hud.c` + shared
`features/hud/vbs-hud.h` for CarPlay iAP2 RouteGuidance HUD forwarding gated on
`hud-nav.on`, `limited-ui.c` for Apple CarPlay `LimitedUI` speed-restriction
unlock gated on `cp-unlimited-ui.on` when `touch=3`, and `iap-idle.c` for
lock-free `SYS_futex` idle waiting in `WifiTransportReadServer::run()` during
Wireless CarPlay), and
`features/usbmgr/` builds `usbmgr.so` (boot-scoped `jciUSBMGR` interposer loaded
when `prefer-wireless=1` or `2`: mode `1` keeps paired Wireless CarPlay iPhones
and AOA-capable Android phones charge-only on USB while allowing unpaired guest
iPhones through; mode `2` blocks all wired CarPlay and Android Auto while still
allowing USB flash drives, SD readers, hubs, and USB Ethernet adapters through).
`startup/flush.c` provides checked file/directory durability. Its generic
publication template is bench instrumentation for native file trials.

`make release` uses standard Clang/LLD/llvm-objcopy and Make/shell packaging.
Authored shell and JavaScript files are copied unchanged; only compiled assets
and data manifests are generated. No OEM firmware or host Python is bundled.
See [Quick start](../docs/usb-installer.md) for owner instructions and
[Build and test the installer](../docs/installer-development.md) for backend behavior.

Maintenance status distinguishes the running package’s `version` from the
verified current snapshot’s `installedVersion`. The USB prompt uses these for
To and From respectively; an unavailable installed identity is shown explicitly,
never inferred from the staged client.

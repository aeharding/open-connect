# Wireless Android Auto — Engineering Notes & Findings

This page documents the engineering learnings, root-cause measurements, failed hypotheses, and architectural invariants established while bringing native **Wireless Android Auto** to smooth, reliable operation on **North American 74.00.324A (`cmu150_NA`)**.

For the owner-facing overview see [Android Auto](../android-auto.md); for raw disassembly and cross-subsystem notes see [Findings](../reverse-engineering.md); for the parallel CarPlay study see [Wireless CarPlay](wireless-carplay.md).

## End-to-end architecture and cold-start timing

Wireless Android Auto on v74 chains Mazda's Bluetooth stack (`bds` / BlueGo), our native `L_jciAAPA` interposer (`aa.so`), `aa-nms.so`, stock `aap_service`, the TI Wilink 7 (`wl12xx` / WL1285Q) 2.4 GHz SoftAP (`hostapd` on `wlan0`), and TCP port `5277` to Google's Gearhead app on the phone:

```mermaid
flowchart LR
    Phone["Android Phone (Gearhead)"]
    BT["bds / BlueGo (BT RFCOMM WPP)"]
    AAPA["L_jciAAPA + aa.so"]
    AAP["aap_service (TCP :5277)"]
    AP["wl12xx / hostapd (2.4 GHz wlan0 AP)"]
    Touch["/dev/input/event5 -> touch.c"]

    Phone <-->|"BT WPP handshake"| BT
    BT --> AAPA
    AAPA <-->|"IPC + session control"| AAP
    AAPA -->|"Start AP + DHCP"| AP
    Phone <-->|"Wi-Fi 802.11n TCP :5277"| AP
    AP <--> AAP
    Touch -->|"Filtered/coalesced MT frames"| AAPA
```

### Measured cold-start baseline (PR #317, 40 s cold ACC cycle)

| Milestone | Wireless AA (Pixel 7a) | Wireless CarPlay (iPhone SE) |
| --- | ---: | ---: |
| `BDS` ready | ~25.0 s | ~25 s |
| `NMSWIFI` ready | ~32.5 s | ~32 s |
| BT WPP RFCOMM connected | ~42.9 s | — |
| `wlan0` AP up & projection TCP connected | ~49.4 s (`:5277`) | ~36–38 s |
| First visible projection video | **~52–53 s** | **~39 s** |

The ~13–14 s gap versus Wireless CarPlay comes mainly from bringing up `hostapd` / `wlan0` only after WPP RFCOMM completes (whereas Wireless CarPlay pre-starts `wlan0` at boot) and from `jciBCA` briefly establishing and tearing down Bluetooth A2DP before TCP `5277` connects. Both are tracked as follow-ups ([#320](https://github.com/aeharding/open-connect/issues/320), [#321](https://github.com/aeharding/open-connect/issues/321)).

---

## Bench forensics and startup IPC race (PR #311 & PR #313)

### Why blind watchdog debugging failed
Early cold-boot trials suffered intermittent startup failures and Service Manager watchdog kills (`jciAAPA` missing its 30 s heartbeat ping → `SIGKILL` → `reset_board="yes"`). Because `/var/log/running_log/log` lives in `tmpfs`, a watchdog reboot wiped the exact failure window unless streamed continuously.

**What fixed our visibility ([PR #311](https://github.com/aeharding/open-connect/pull/311), see [CLI](../cli.md)):**
- `oc bench watch --bundle <dir> --sync-time --live` streams `/var/log/running_log/log` continuously per boot ID, captures early-boot and pre-`SIGKILL` thread/PC/FD/maps/`ipcs -q` forensic snapshots for `L_jciAAPA`, `aap_service`, `BdsMainThread`, and `L_jciBCA`, and automatically harvests `/data_persist/log/saved_logs/*` and `error_logs/log` deltas after reboots.
- `oc bench acc cycle --off-seconds 40 --live` automates genuine cold power cycles via the LCUS-1 ACC relay. Holding ACC OFF for **at least 15 s (40 s default)** is mandatory: shorter cuts trigger Mazda QuickStart resume instead of a cold boot and prevent `ignition` from observing `>= 3 s` ACC OFF to replenish `oc-boot`'s 3-boot trial budget. (Repeated software `reboot`s without ACC OFF will trip 3-strike stock fallback.)
- `oc bench sync-time --live` sets the CMU's RAM clock (`date -u -s`, zero flash writes) because cold bench boots without a GPS antenna start at `1970-01-01`, causing Android Auto TLS certificate validation to fail.

### The 30% `jciAAPA` / `aap_service` startup IPC race ([PR #313](https://github.com/aeharding/open-connect/pull/313))
Reproducing across 10 cold ACC cycles on clean `main` revealed a **30% (3/10 boots)** startup race: `L_jciAAPA` called `aap_create_session()` before `aap_service` had spawned its IPC listener (`THREAD_100`), silently leaving `THREAD_700` and `THREAD_101-0` uncreated and Wireless AA dead for the entire boot.

- **Fix:** Wait on `aap_service`'s `THREAD_100` readiness before invoking `aap_create_session()`, plus a bounded single `0x106` retry within the 48 KiB `aa.so` budget.
- **Verification:** **10/10** consecutive cold ACC cycles passed with `T700.starttime >= T100.starttime` (actively catching the race window on 2 of the 10 boots), `THREAD_101-0` live, and `0` Service Manager watchdog kills.

---

## Touch pipeline and Gearhead `"Fling fix"` forensics (PR #308 & PR #317)

Users reported two distinct touch symptoms in Wireless Android Auto:
1. Random clicks, missed drags, and broken momentum scroll.
2. Catastrophic "globe-spin" flings (`~100,000 px/s`) on normal Google Maps drags.

### Proven root cause (evdev capture + Gearhead disassembly)
Correlating raw `/dev/input/event5` captures on the CMU with verbose `CAR.WM.WIN` Android logcat and disassembled `gearhead-base.apk` established four hard facts:

1. **CMU evdev input was clean:** Even on globe-spinning swipes, `/dev/input/event5` produced steady ~20 ms `MOVE` spacing and 20–37 ms `UP` gaps.
2. **Gearhead ignores `InputReport.timestamp`:** The phone discards head-unit touch timestamps and stamps incoming events with **phone TCP receive time** (`SystemClock.elapsedRealtime()` / `uptimeMillis()`).
3. **Gearhead's `"Fling fix amended touch event timing"`:** Whenever `10 ms < (UP.eventTime - prevMove.eventTime) < 101 ms`, Gearhead rewrites `UP.eventTime = prevMove.eventTime`. If a 35–45 ms Wi-Fi stall bunches 3–5 `MOVE` packets into `< 1 ms` upon TCP arrival and `UP` lands 20 ms later, `Fling fix` collapses `UP` onto the burst and Android's `VelocityTracker` computes an enormous phantom velocity.
4. **`touch.c` coordinate & slot bugs compounded the problem:**
   - Prior to [PR #308](https://github.com/aeharding/open-connect/pull/308), duplicate TUI calls and non-0-based `pointer_id`s caused erratic taps.
   - Prior to [PR #317](https://github.com/aeharding/open-connect/pull/317), `dispatch_mt_frame()` carried stale `prev` coordinates on normal `ACTION_UP` lifts and emitted redundant `0 ms` follow-up `ACTION_MOVE` frames when a surviving finger moved in the same `SYN_REPORT` as `PTR_DOWN`/`PTR_UP`.

### Dead end: why TCP-queue `ACTION_MOVE` throttling failed
Before diagnosing the underlying 2.4 GHz radio stall, we tested deferring `ACTION_MOVE` whenever TCP `5277`'s send queue was non-empty:

- **Why `tx_queue > 0` ruined drag feel (1–6 Hz stutter):** TCP `5277` is multiplexed — `aap_service` sends 60 fps Video ACKs (`39 B` every ~16 ms). Any `tx_queue > 0` check continuously tripped on routine Video ACKs.
- **Why `/proc/net/tcp` scanning was unusable:** Parsing `/proc/net/tcp` on the CMU took `~1,210 ms` per poll; switching to `NETLINK_INET_DIAG` (`TCPDIAG_GETSOCK`) dropped lookup cost to `16.8 µs`, **but** pacing `ACTION_MOVE` at the sender still could not fix Wi-Fi stalls and made drags sluggish.
- **Lesson:** Never throttle clean input to paper over a broken transport. Fix the radio stalls first, and keep `touch.c` zero-latency.

### What actually fixed `touch.c` ([PR #317](https://github.com/aeharding/open-connect/pull/317))
- **Fresh coordinates on normal lifts and transitions:** Emit fresh `SYN_REPORT` coordinates on `ACTION_UP` and surviving fingers during `PTR_DOWN`/`PTR_UP`, while still preserving `prev` coordinates on same-slot tracking-ID replacement (so a rapid lift + re-tap on the same slot still closes the prior pointer at its last position).
- **Linux 3.0.35 MT slot detection:** Check `abs_slot.maximum > 0` rather than relying on non-zero `minimum` (Linux 3.0.35 returns `0` with all-zero `input_absinfo` for unpopulated `EV_ABS` codes).
- **Safe `wait_btn_up` clearing:** Keep `BTN_TOUCH == 0` as the sole `wait_btn_up` clear path so lifting 1 of 2 fingers cannot clear `wait_btn_up` prematurely without `EVIOCGMTSLOTS`.
- **Zero-added-latency backlog collapse:** Inside each non-blocking `ev_fd` `read()` drain in `touch_reader_main()`, collapse back-to-back pure-`MOVE` frames already sitting in the kernel buffer, flushing immediately ahead of any `DOWN`/`UP`/finger-count transition or `EAGAIN`. Un-stalled frames incur `0 ms` delay.

---

## 2.4 GHz Wi-Fi / Bluetooth coexistence deep dive (PR #317)

Measuring `wlan0` 50 Hz ping RTT to the phone exposed periodic `35–80+ ms` latency spikes that turned drags choppy and fed Gearhead's `Fling fix`. Two distinct 2.4 GHz coexistence mechanisms were responsible:

### 1. TI WL1285Q Soft Gemini Table 6 (`wl128x-fw-4-sr.bin`)
Disassembling stock `/lib/firmware/ti-connectivity/wl128x-fw-4-sr.bin` (SHA-256 `b1981c5f...`) revealed that the Soft Gemini Table 6 init routine (`0x3f370..0x3f3a4`, straight-line Thumb-2 with zero conditional branches) allocates overly long BT slots relative to WLAN slots during AP operation.

- **Patch (11 bytes, SHA-256 `b1981c5f...` → `b8a6db7d...`):** Tunes Soft Gemini Table 6 to `BT = 3 TU / WL = 100 TU` while leaving high-priority eSCO/HV3 voice entries (`20/25`) untouched. At `0x3f37c`, replacing `mov r4, r8` with `movs r4, #100` is both flag- and register-safe because there are no conditional branches and `r4` is unconditionally overwritten at `0x3f3a4` (`movs r4, #25`).

### 2. Bluetooth role switch (`BdsConfiguration.xml` `enableRoleSwitch="true"`)
Stock `/jci/bds/BdsConfiguration.xml` (SHA-256 `33a2450c...`) sets `enableRoleSwitch="false"`, forcing Android phones into BT `role:peripheral` where BlueGo repeatedly wakes the ACL out of `sniff` into `active[0x00]`.

- **Live `bt_coex_state=0` radio proof:** Even with CMU-side BT/Wi-Fi coex completely disabled (`bt_coex_state=0`), keeping the phone's BT ACL in `active[0x00]` added `~13–14 ms` (`18–23/150` pings `>35 ms`) from the **phone's own** shared 2.4 GHz radio. Once the phone became BT `role:central` and entered `sniff[0x02]` (~10 s after connect), idle RTT dropped immediately to `~5.8–6.7 ms` (`0–2/150 >35 ms`), and active 100 Hz Maps dragging + 3 Mbps H.264 video held `8.76–9.61 ms` avg.
- **Patch (`17c19ab8...`):** `prepare_aa_wireless()` sets `enableRoleSwitch="true"` so Android phones negotiate `role:central` and settle into `sniff[0x02]`.

### 3. Controlled 17-cold-boot bisect (40 s ACC cycles, 45 s 100 Hz Maps drags)

| Configuration | Cold boots | Wi-Fi drops | Idle RTT (avg) | Notes |
| --- | ---: | ---: | --- | --- |
| `ap_ch_is_dominant=0` (removed) | 5 | **14 drops** | — | Severe `onDebugErrorAlert 12` beacon-miss bursts, including mid-drag drops. **Must keep `ap_ch_is_dominant=1` (PR #277).** |
| Stock `main` (`ap_ch_is_dominant=1`, unpatched FW, `enableRoleSwitch=false`) | 3 | 1 drop + 3 retries | 14.8–49.0 ms | `26–74/150` pings `>35 ms`, `41/150` lost on drop |
| `ap_ch_is_dominant=1` + Table 6 `BT=3/WL=100` + `enableRoleSwitch=false` | 3 | 0 | 17.1–18.7 ms → 6.54 ms | Stuck in `active[0x00]` for ~60 s before entering `sniff` |
| `ap_ch_is_dominant=1` + unpatched FW + `enableRoleSwitch=true` | 3 | 1 idle drop | 6.0–8.5 ms (`2/3`) | `14–15 ms` on `1/3` boot where BT stayed `active` |
| **Shipped PR #317** (`ap_ch_is_dominant=1` + composed Table 6 `BT=3/WL=100` + `enableRoleSwitch=true`) | **3** | **0/3 drops** | **6.5–9.2 ms** (`2/3` immediate `sniff`) | **0/3 `Fling fix`**, `8.76–9.61 ms` active-drag RTT; separate 2-boot iPhone SE CarPlay check: `0` drops, `3.21 ms` avg |

### 4. Bench near-field RF overload trap
During manual testing, placing the Pixel 7a directly on top of the unshielded bench CMU receiver (`RSSI: -5..-6 dBm`) caused deterministic `onDebugErrorAlert 12` (beacon miss) disconnects within seconds. Attenuating CMU `txpower` (`20 → 5 dBm`, shifting Pixel RSSI from `-5` to `-17 dBm`) or moving the phone to car-like distance (`-32..-45 dBm`) stopped all drops immediately. **Bench rule:** keep test phones at `-30..-45 dBm` (`~0.3–1 m`), never directly touching the bare CMU antenna.

---

## Install-time composition and strict root-mount invariants (PR #317)

Our first prototype patched `wl128x-fw-4-sr.bin` (364 KiB) into `/tmp` at runtime in `wireless.sh`. Adversarial review (Gemini 4 Neon Round 1) caught two architectural problems: it violated the owner's `0 KiB` runtime `tmpfs` growth goal, and it exposed Wireless CarPlay-only boots to an AA-only firmware patch.

### Install-time `composed/<pkg>/wl128x-fw-4-sr.bin`
- `oc-compose.c` now verifies stock `/lib/firmware/ti-connectivity/wl128x-fw-4-sr.bin` (`b1981c5f...`) and writes the 11-byte patched firmware (`b8a6db7d...`) once at install time into `/tmp/mnt/data_persist/open-connect/composed/<pkg>/wl128x-fw-4-sr.bin`.
- `oc-boot.c` stages a **`0 KiB` symlink** at `/tmp/open-connect/feature/wl128x-fw-4-sr.bin` **only when `aa-wireless=1 && service.android-auto=1`**. Wireless CarPlay-only boots remain completely untouched.
- `oc-store.c` pins the composed symlink during garbage collection while keeping backward compatibility with legacy 16-file `composed/<pkg>` directories.

### Why the stock rootfs alias MUST live outside `/tmp/open-connect/`
Bind-mounting composed `wl128x-fw-4-sr.bin` directly over `/lib/firmware/ti-connectivity/wl128x-fw-4-sr.bin` shadows the stock rootfs file (`b1981c5f...`) for the rest of the boot. Without an alias to the original rootfs inode, any live upgrade during an active Wireless AA boot fails with `wl128x_inputs_changed`.

- **Pitfall caught both live on `cmu-bench` and in Neon Round 2 review:** Placing the 0-byte bind-mount alias inside `/tmp/open-connect/feature/wl128x-orig.bin` tripped `oc_mounts_mode()` (`oc-guard.c`), which strictly forbids **any** mount point equal to `/tmp/open-connect` or prefixed with `/tmp/open-connect/` — causing live reinstalls to fail with `root_mount_changed`.
- **Clean solution:** `prepare_aa_wireless()` creates a private `0700` directory **outside** `/tmp/open-connect` at `/tmp/open-connect-orig/wl128x-fw-4-sr.bin`, bind-mounts the unmodified stock rootfs inode there first, and only then bind-mounts the composed firmware over `/lib/firmware/ti-connectivity/wl128x-fw-4-sr.bin` (with strict `set -eu` rollback on any failure).
- **Atomic verification in `oc-compose.c`:** `oc_open_verified_wl128x()` verifies `/tmp` (`O_NOFOLLOW | O_DIRECTORY`), opens `/tmp/open-connect-orig` via `oc_open_private()` (`0700`, `oc_owner():oc_group()`), and hashes `wl128x-fw-4-sr.bin` atomically via `oc_hash_file_at()` while enforcing `OC_REGULAR`, `size <= 1 MiB`, `om.device == stock_root.device` (`oc_stock_meta()`), and exact stock SHA-256 `b1981c5f...`.
- **Verified live on `cmu-bench`:** Running native `install` directly on top of an active Wireless AA boot (without unmounting anything) returned `0`, kept `/dev/ffx01p1 / relfs ro,noatime`, and left AA TCP `5277` `ESTABLISHED`. Linux 3.0.35 VFS also allows unlinking and removing the bind-mount source directory while mounted, so live Uninstall works cleanly while Wireless AA is running.

---

## Bluetooth coexistence, device switching, and open follow-ups

[PR #309](https://github.com/aeharding/open-connect/pull/309) paused `jciBCA`'s background BT auto-connect polling during active Wireless AA via `/com/jci/carplay` `LockAddSignal` / `UnlockAddSignal`. Live bench operation uncovered two edge cases and led to a clear device-switching contract:

1. **Rapid-reconnect `ADDLock` race ([#319](https://github.com/aeharding/open-connect/issues/319)):** If a new AA TCP `0x303` arrives ~1 ms after session teardown while `jciBCA` still holds `ADDLock`, `BTPairingResult` stalls and `GetStatusMenuInfo` stays `false` (leaving the AA Home button grayed out) until `UnlockAddSignal` fires.
2. **Wireless AA → Wireless CarPlay manual switch timeout ([#326](https://github.com/aeharding/open-connect/issues/326)):** While Wireless AA holds `ADDLock`, tapping **Connect** on an iPhone in `Settings → Devices → Apple CarPlay` causes `BLM_CARPLAY` to log `CarPlaySMList.cpp:6021 NotifyLockAddStatus: Invalid state` and spin until its 30 s connect timeout.
3. **Owner switching policy ([#322](https://github.com/aeharding/open-connect/issues/322), [#326](https://github.com/aeharding/open-connect/issues/326)):**
   - **Passive arrival** (another paired phone coming into range) must **never** clobber an active CarPlay or Android Auto session.
   - **Explicit user intent** (tapping **Connect** in Mazda's Apple CarPlay or planned Android Auto Settings menu, or manually initiating from the phone) must cleanly yield the active session, release locks/filters, and complete the switch seamlessly.

### Remaining backlog & untested limits

| Track | Issues | Summary |
| --- | --- | --- |
| Wave 1 — Reliability & UX | [#319](https://github.com/aeharding/open-connect/issues/319), [#326](https://github.com/aeharding/open-connect/issues/326), [#320](https://github.com/aeharding/open-connect/issues/320), [#321](https://github.com/aeharding/open-connect/issues/321), [#322](https://github.com/aeharding/open-connect/issues/322), [#300](https://github.com/aeharding/open-connect/issues/300) | Fix `ADDLock` rapid-reconnect & AA→CarPlay handoff, install AVDTP blocklist at WPP RFCOMM startup (remove BT Audio flash), pre-start `wlan0` AP to cut AA cold boot toward CarPlay's ~39 s, add CarPlay-parity Settings AA menu, and bypass `NoteOnUseData` disclaimer. |
| Wave 2 — Automated soak & voice qualification | [#318](https://github.com/aeharding/open-connect/issues/318) | Multi-boot dual-phone (Pixel 7a + iPhone SE) automated cold-boot & switching soak, plus **untested live HFP eSCO voice calls and A2DP audio** under Table 6 (`BT=3/WL=100`) + `enableRoleSwitch="true"`. |
| Wave 3 — RF/touch & installer polish | [#323](https://github.com/aeharding/open-connect/issues/323), [#324](https://github.com/aeharding/open-connect/issues/324), [#325](https://github.com/aeharding/open-connect/issues/325) | One-knob RF experiments (OFDM-only rates, `ap_max_inactivity=300`, `beacon_int=40` vs `100`, mild `txpower` attenuation, scan-probe fling smoothing), expanding `composed/` to remaining static configs, and evaluating Table 6 + `carplay-touch.so` throttling for Wireless CarPlay. |

**Untested limits:** Live Bluetooth HFP eSCO voice calls, concurrent Bluetooth A2DP playback under the Table 6 / role-switch configuration, and real-car driving validation remain open and are tracked in [#318](https://github.com/aeharding/open-connect/issues/318).

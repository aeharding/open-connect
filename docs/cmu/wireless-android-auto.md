# Wireless Android Auto — Engineering Notes & Findings

This page documents the engineering learnings, root-cause measurements, failed hypotheses, and architectural invariants established while bringing native **Wireless Android Auto** to smooth, reliable operation on **North American 74.00.324A (`cmu150_NA`)**.

For the owner-facing overview see [Android Auto](../android-auto.md); for raw disassembly and cross-subsystem notes see [Findings](../reverse-engineering.md); for the parallel CarPlay study see [Wireless CarPlay](wireless-carplay.md).

## End-to-end architecture and cold-start timing

Wireless Android Auto on v74 chains Mazda's Bluetooth stack (`bds` / BlueGo), our native `L_jciAAPA` interposer (`aa.so`, containing both `wireless.c` and `touch.c`), `aa-nms.so` (loaded only in independent mode when `aa-wireless=1 && wireless=0`), stock `aap_service` wrapped with `aa-tcp.so` (`aap-service-wrap.sh`, re-arming `TCP_QUICKACK` after positive `recv()` reads on the multiplexed TCP `:5277` stream alongside `wireless.sh`'s thin-stream TCP sysctl tuning), the TI WiLink 7 (`wl12xx` / WL1285Q) 2.4 GHz SoftAP (`hostapd` on `wlan0`), and TCP port `5277` to Google's Gearhead app on the phone:

```mermaid
flowchart LR
    Phone["Android Phone (Gearhead)"]
    BT["bds / BlueGo (BT RFCOMM WPP)"]
    AAPA["L_jciAAPA + aa.so (wireless.c + touch.c)"]
    AAP["aap_service (TCP :5277)"]
    AP["wl12xx / hostapd (2.4 GHz wlan0 AP)"]
    Touch["/dev/input/filtered-touchscreen0"]

    Phone <-->|"BT WPP handshake"| BT
    BT --> AAPA
    AAPA <-->|"IPC + session control"| AAP
    AAPA -->|"Start AP + DHCP"| AP
    Phone <-->|"Wi-Fi 802.11n TCP :5277"| AP
    AP <--> AAP
    Touch -->|"Filtered/coalesced MT frames"| AAPA
```

### Observed cold-start timings (40 s cold ACC cycles)

| Milestone / Cohort | Wireless AA (Pixel 7a) | Wireless CarPlay (iPhone SE) |
| --- | ---: | ---: |
| `BDS` ready (`n=1` snapshot) | ~25.0 s | ~25 s |
| `NMSWIFI` ready (`n=1` snapshot) | ~32.5 s | ~32 s |
| BT WPP RFCOMM connected (`n=1` snapshot) | ~42.9 s | — |
| `wlan0` AP up & projection TCP connected (`n=1`/`n=2` snapshot) | ~49.4 s (`:5277`) | ~36–38 s |
| Wave 2 10-boot dual-phone soak (post-Wave-1, [#318](https://github.com/aeharding/open-connect/issues/318), `menu_true` / active projection) | **48.42 s median** (`47.80–50.23 s`, Boots 2–4) | **41.60–43.39 s** (Boots 6–7, 9–10) |

*(In the 10-boot Wave 2 soak, Boot 1 missed the host SSH connect window; Boot 5 hit a stock Mazda v74 `usbmgr` ↔ `BLM_SETTINGS` `t=11.3 s` startup race — see [reverse-engineering.md](../reverse-engineering.md#post-wave-3-root-cause-findings-hfp-esco-usbmgr-boot-race-and-boot_id-collisions) — which left `jciBCA`'s `gs_isUsbMgrStart=0` and wrote `0:0` on shutdown so Boots 6–10 auto-connected the paired iPhone; and Boot 8 observed `unexpectedshutdownflag=1` after Boot 7's ACC OFF cut power at ~45 s uptime mid-late-boot [`budget 2 → 1`, replenished cleanly back to `2` after Boot 9's 40 s ACC OFF]. All 9 SSH-reachable boots kept `/dev/ffx01p1 / relfs ro,noatime` with `0` A2DP flashes, `0` `onDebugErrorAlert 12` bursts, and `0` watchdog kills. Wave 3A/3B made no code changes, and Wave 3C's 5-file composed migration in [PR #334](https://github.com/aeharding/open-connect/pull/334) was separately verified live on `cmu-bench` and in CI ARMv7 QEMU Step B5.)*

**Implemented optimizations & Wave 1–2 validation ([#320](https://github.com/aeharding/open-connect/issues/320), [#321](https://github.com/aeharding/open-connect/issues/321), [#318](https://github.com/aeharding/open-connect/issues/318)):**

- Installing BlueGo's AVDTP blocklist immediately on WPP RFCOMM startup (`#320`, [PR #329](https://github.com/aeharding/open-connect/pull/329)) eliminated the "Bluetooth Audio Connected" → "Audio Disconnected" banner flash (`0` flashes across all post-fix cold boots and explicit switches) without blocking non-AA Bluetooth A2DP when AA is inactive.
- Restoring Soft Gemini Table 6 `WLAN EDR min` to stock `20 TU` (`BT=[3,3]`, `WLAN EDR=[20,100]`) and proactively pre-warming the `wlan0` AP / `aap_update_info()` at boot (`#321`, [PR #331](https://github.com/aeharding/open-connect/pull/331)) cut cold-boot AA launch (`menu_true`) from `56.84 s` median (pre-#321 baseline, `n=3` connected `wireless=1` boots) down to `49.90 s` median (`48.28–50.61 s`, `n=4` connected `wireless=1` boots; `48.42 s` median in the subsequent Wave 2 10-boot dual-phone soak `#318`) and `47.48 s` (`n=1` standalone `wireless=0, aa-wireless=1` boot).
- **Eliminating the stock v74 `usbmgr` ↔ `BLM_SETTINGS` `t≈11.3 s` boot race:** In stock Mazda `sm.conf` and `sm_WCP.conf`, 17 services (`stage_2`, `jciMMUI`, `jciusbdtc`, `jciUSBM`, `jciCARPLAY`, `jciAAPA`, etc.) declare `<dependency type="service" value="jciBLMSettings"/>` directly and the remaining BLM services inherit ordering after `jciBLMSettings` transitively via `stage_2`/`stage_3`, whereas `jciUSBMGR` depends only on `usb_drivers` (no direct or transitive edge to `jciBLMSettings`). This left `jciUSBMGR` losing the `BLM_SETTINGS` connect race on `20%` (`8/40`) of prior `base=1` cold boots (`touch-coalesce-live`) and `6.5%` (`2/31`) of Wave 1–2 cold boots (`10/71 = 14.1%` pooled), permanently disabling `jciBCA` auto-connect for that boot. `sm-profile.awk` now injects `<dependency type="service" value="jciBLMSettings"/>` into `jciUSBMGR` on all installed profiles (fail-closed if `jciBLMSettings` is missing, duplicated, or non-`autorun`, or if `jciUSBMGR` is self-closing/single-line or already declares it). Live 8-boot cold 40 s ACC verification on `cmu-bench` (`5× base=0`, `3× base=1`) recorded **`8/8`** hands-free Wireless AA auto-connects, **`0/8`** `Client could not connect successfully[com.jci.cpp.usbmgr]` errors, and no startup-latency regression (`base=0` Boot 5 full rotated-log trace `n=1` reached `bds` ready at `29.645 s` vs `30.545–31.196 s` [`n=3`] prior `base=0` baseline; `base=1` reached `bds` ready at **`24.096 s` median** [`23.790–24.148 s`, `n=3`] vs `24.52 s` median [`23.99–25.52 s`, `n=40`] prior `base=1` baseline; fastest cold-boot Wireless AA active at `46.20 s`).
- Active 5 Hz RTT on post-Wave-1 builds: Wireless AA ([#318](https://github.com/aeharding/open-connect/issues/318), `n=100`) held `avg=7.54 ms`, `p50=5.25 ms`, `p95=22.32 ms`, `max=61.45 ms`, `3/100 >35 ms`, **`0/100 >100 ms`** (`0%` loss); Wireless CarPlay under coexistence ([#325](https://github.com/aeharding/open-connect/issues/325), `n=160`) held `avg=12.78 ms`, `p50=4.56 ms`, `p95=40.81–45.57 ms`, `max=47.21 ms`, `19/160 >35 ms`, **`0/160 >100 ms`** (`0%` loss).
- Steady-state PSS (including `#300` `carplay-dialog.so` and unified `aa.so`, `#318`): CarPlay active `L_jciCARPLAY=4,021 KiB`, `L_jciAAPA=3,021 KiB`, `aap_service=1,642 KiB`, `BdsMainThread=6,965 KiB`, `L_jciBCA=2,312 KiB`; AA active `L_jciCARPLAY=4,083 KiB`, `L_jciAAPA=3,125 KiB`, `aap_service=5,269 KiB`, `BdsMainThread=7,162 KiB`, `L_jciBCA=2,447 KiB`.

---

## Bench forensics and startup IPC race (PR #311 & PR #313)

### Why blind watchdog debugging failed
Early cold-boot trials suffered intermittent startup failures and Service Manager watchdog kills (`jciAAPA` missing its 30 s heartbeat ping → `SIGKILL` → `reset_board="yes"`). Because `/var/log/running_log/log` lives in `tmpfs`, a watchdog reboot wiped the exact failure window unless streamed continuously.

**What fixed our visibility ([PR #311](https://github.com/aeharding/open-connect/pull/311), see [CLI](../cli.md)):**
- `oc bench watch --bundle <dir> --sync-time --live` streams `/var/log/running_log/log` continuously per boot ID, captures early-boot and pre-`SIGKILL` thread/PC/FD/maps/`ipcs -q` forensic snapshots for `L_jciAAPA`, `aap_service`, `BdsMainThread`, and `L_jciBCA`, and automatically harvests `/data_persist/log/saved_logs/*` and `error_logs/log` deltas after reboots.
- `oc bench acc cycle --off-seconds 40 --live` automates genuine cold power cycles via the LCUS-1 ACC relay. Holding ACC OFF for **at least 15 s (40 s default)** is mandatory: shorter cuts trigger Mazda QuickStart resume instead of a cold boot and prevent `ignition` from observing `>= 3 s` ACC OFF to replenish `oc-boot`'s 3-boot trial budget. (Repeated software `reboot`s without ACC OFF will trip 3-strike stock fallback.)
- `oc bench sync-time --live` sets the CMU's RAM clock (`date -u -s`, zero flash writes) because cold bench boots without a GPS antenna start at `1970-01-01`, causing Android Auto TLS certificate validation to fail.

### The 30% `jciAAPA` / `aap_service` startup IPC race ([PR #313](https://github.com/aeharding/open-connect/pull/313))
Reproducing across 10 cold ACC cycles on clean `main` revealed a **30% (3/10 boots)** startup race: `L_jciAAPA` called `aap_create_session()` before `aap_service` had spawned its IPC listener (`THREAD_100`), silently leaving `THREAD_700` and `THREAD_101-0` uncreated and all Android Auto (wired and wireless) dead for the entire boot.

- **Fix:** Wait up to `3000 ms` (`OC_AAP_READY_WAIT_MS`, `20 ms` slices) for `aap_service`/`THREAD_100` readiness before invoking stock `aap_create_session()` once (no blind retry of OEM `aap_create_session()`), staying well within the 48 KiB `aa.so` release budget.
- **Verification:** **10/10** consecutive cold ACC cycles passed with `T700.starttime >= T100.starttime` (actively catching the race window on 2 of the 10 boots), `THREAD_101-0` live, and `0` Service Manager watchdog kills.

---

## Touch pipeline and Gearhead `"Fling fix"` forensics (PR #308 & PR #317)

Users reported two distinct touch symptoms in Wireless Android Auto:
1. Random clicks, missed drags, and broken momentum scroll.
2. Catastrophic "globe-spin" flings (`~100,000 px/s`) on normal Google Maps drags.

### Proven root cause (evdev capture + Gearhead disassembly)
Correlating evdev captures from `/dev/input/filtered-touchscreen0` (Mazda `devices`'s uinput filtered touchscreen, observed as `/dev/input/event5` on the bench; raw LVDS touch is `/dev/input/event0`) with verbose `CAR.WM.WIN` Android logcat and disassembled `gearhead-base.apk` established four hard facts:

1. **CMU filtered evdev input was clean:** Even on globe-spinning swipes, `/dev/input/filtered-touchscreen0` produced steady ~20 ms `MOVE` spacing and 20–37 ms `UP` gaps.
2. **Gearhead ignores `InputReport.timestamp`:** The phone discards head-unit touch timestamps and stamps incoming events with **phone TCP receive time** (`SystemClock.elapsedRealtime()` / `uptimeMillis()`).
3. **Gearhead's `"Fling fix amended touch event timing"`:** Whenever `10 ms < (UP.eventTime - prevMove.eventTime) < 101 ms`, Gearhead rewrites `UP.eventTime = prevMove.eventTime`. If a 35–45 ms Wi-Fi stall bunches 3–5 `MOVE` packets into `< 1 ms` upon TCP arrival and `UP` lands 20 ms later, `Fling fix` collapses `UP` onto the burst and Android's `VelocityTracker` computes an enormous phantom velocity.
4. **`touch.c` coordinate & slot bugs compounded the problem:**
   - Prior to [PR #308](https://github.com/aeharding/open-connect/pull/308), duplicate TUI calls and non-0-based `pointer_id`s caused erratic taps.
   - Prior to [PR #317](https://github.com/aeharding/open-connect/pull/317), `dispatch_mt_frame()` carried stale `prev` coordinates on normal `ACTION_UP` lifts and emitted redundant `0 ms` follow-up `ACTION_MOVE` frames when a surviving finger moved in the same `SYN_REPORT` as `PTR_DOWN`/`PTR_UP`.

### Dead end: why TCP-queue `ACTION_MOVE` throttling failed
Before diagnosing the underlying 2.4 GHz radio stall, we prototyped deferring `ACTION_MOVE` whenever TCP `5277`'s send queue was non-empty:

- **Why `tx_queue > 0` ruined drag feel (1–6 Hz stutter):** TCP `5277` is multiplexed — `aap_service` sends 60 fps Video ACKs (`39 B` every ~16 ms). Any `tx_queue > 0` check continuously tripped on routine Video ACKs.
- **Why even fast `NETLINK_INET_DIAG` (`TCPDIAG_GETSOCK`) throttling missed the mark:** Replacing slow `/proc/net/tcp` scanning with direct netlink socket-queue inspection eliminated lookup overhead, **but** sender-side `ACTION_MOVE` deferral still could not eliminate radio stalls and left drags sluggish.
- **Lesson:** Never throttle clean input to paper over a broken transport. Fix the radio stalls first, and keep `touch.c` zero-latency.

### What actually fixed `touch.c` ([PR #317](https://github.com/aeharding/open-connect/pull/317))
- **Fresh coordinates on normal lifts and transitions:** Emit fresh `SYN_REPORT` coordinates on `ACTION_UP` and surviving fingers during `PTR_DOWN`/`PTR_UP`, while still preserving `prev` coordinates on same-slot tracking-ID replacement (so a rapid lift + re-tap on the same slot still closes the prior pointer at its last position).
- **Linux 3.0.35 MT slot detection:** Require `abs_slot.minimum == 0 && abs_slot.maximum > 0` (changed from `abs_slot.maximum >= 0`) because Linux 3.0.35 returns `0` with all-zero `{minimum=0, maximum=0}` `input_absinfo` for unpopulated `EV_ABS` codes, which would otherwise misclassify single-touch devices as multi-touch.
- **Safe `wait_btn_up` clearing:** Keep `BTN_TOUCH == 0` as the sole `wait_btn_up` clear path so lifting 1 of 2 fingers cannot clear `wait_btn_up` prematurely without `EVIOCGMTSLOTS`.
- **Zero-added-latency backlog collapse:** Inside each non-blocking `ev_fd` `read()` drain in `touch_reader_main()`, collapse back-to-back pure-`MOVE` frames already sitting in the kernel buffer, flushing immediately ahead of any `DOWN`/`UP`/finger-count transition or `EAGAIN`. Un-stalled frames incur `0 ms` delay.

---

## 2.4 GHz Wi-Fi / Bluetooth coexistence deep dive (PR #317)

Measuring `wlan0` 50 Hz ping RTT to the phone exposed periodic `35–80+ ms` latency spikes that turned drags choppy and fed Gearhead's `Fling fix`. Two distinct 2.4 GHz coexistence mechanisms were responsible:

### 1. TI WL1285Q Soft Gemini Table 6 (`wl128x-fw-4-sr.bin`)
Disassembling stock `/lib/firmware/ti-connectivity/wl128x-fw-4-sr.bin` (SHA-256 `b1981c5f...`) revealed that the Soft Gemini Table 6 init routine (`0x3f370..0x3f3a4`, straight-line Thumb-2 with zero conditional branches) allocates overly long BT slots relative to WLAN slots during AP operation.

- **Patch (9 bytes, SHA-256 `b1981c5f...` → `1cb87e0f...`):** Tunes Soft Gemini Table 6 to `BT = [3, 3] TU / WLAN EDR = [20, 100] TU` while leaving BT HFP eSCO voice priority (`20/25` vs WLAN data `15`) intact per static firmware disassembly. Leaving `WLAN EDR min` at stock `20 TU` (instead of PR #317's initial `100 TU`, which starved initial BT SDP+HFP negotiation at boot) recovers `~6.5 s` of cold-boot BT handshake latency (`BT ACL → WPP` median drops from `10.25 s` [`n=3`, `wireless=1`] to `3.72 s` [`n=4`, `wireless=1`] and `1.10 s` [`n=1`, `wireless=0`]; cold-boot AA `menu_true` improves from `56.84 s` median [`n=3`, `wireless=1`] to `49.90 s` median [`48.28–50.61 s`, `n=4`, `wireless=1`] and `47.48 s` [`n=1`, `wireless=0`]) while preserving `5.65 ms` avg (`n=40`, `0/40 >35 ms`) and `6.01 ms` avg (`n=25`, `0/25 >35 ms`) active AA RTT. At `0x3f37c`, replacing `mov r4, r8` with `movs r4, #100` is both flag- and register-safe because there are no conditional branches and `r4` is unconditionally overwritten at `0x3f3a4` (`movs r4, #25`).

### 2. Bluetooth role switch (`BdsConfiguration.xml` `enableRoleSwitch="true"`)
Stock `/jci/bds/BdsConfiguration.xml` (SHA-256 `33a2450c...`) sets `enableRoleSwitch="false"`, forcing Android phones into BT `role:peripheral` where BlueGo repeatedly wakes the ACL out of `sniff` into `active[0x00]`.

- **Live `bt_coex_state=0` radio proof:** Even with CMU-side BT/Wi-Fi coex completely disabled (`bt_coex_state=0`), keeping the phone's BT ACL in `active[0x00]` added `~13–14 ms` (`18–23/150` pings `>35 ms`) from the **phone's own** shared 2.4 GHz radio. Once the phone entered `sniff[0x02]`, idle RTT dropped immediately to `~5.8–6.7 ms` (`0–2/150 >35 ms`); in a separate settled `sniff[0x02]` run (`enableRoleSwitch="false"` + Table 6), active 100 Hz Maps dragging + 3 Mbps H.264 video held `9.61 ms` avg (`max=35.10 ms`, `1/150 >35 ms`), and on the shipped PR #317 config (`enableRoleSwitch="true"` + Table 6), active 15 s Maps dragging held `8.76 ms` avg.
- **Patch (`17c19ab8...`):** `oc-compose.c` composes `BdsConfiguration.xml` at install time (adding `<serialPort id="15">` and setting `enableRoleSwitch="true"`), and `prepare_aa_wireless()` in `wireless.sh` bind-mounts the composed file before `bds` starts so Android phones negotiate `role:central` and settle into `sniff[0x02]`.

### 3. Controlled 17-cold-boot bisect (40 s ACC cycles, 45 s 100 Hz Maps drags)

| Configuration | Cold boots | Wi-Fi drops | Idle RTT (avg) | Notes |
| --- | ---: | ---: | --- | --- |
| `ap_ch_is_dominant=0` (removed) | 5 | **14 drops** | — | Severe `onDebugErrorAlert 12` beacon-miss bursts, including mid-drag drops. **Must keep `ap_ch_is_dominant=1` (PR #277).** |
| Stock `main` (`ap_ch_is_dominant=1`, unpatched FW, `enableRoleSwitch=false`) | 3 | 1 drop + 3 retries | 14.8–49.0 ms | `26–74/150` pings `>35 ms`, `41/150` lost on drop |
| `ap_ch_is_dominant=1` + Table 6 `BT=3/WL=100` + `enableRoleSwitch=false` | 3 (`2/3` connected) | 0 (on 2 connected) | 17.1–18.7 ms → 6.54 ms | `1/3` did not auto-connect BT; connected boots stayed in `active[0x00]` for ~60 s before entering `sniff` (`9.61 ms` active drag once settled) |
| `ap_ch_is_dominant=1` + unpatched FW + `enableRoleSwitch=true` | 3 | 1 idle drop | 6.0–8.5 ms (`2/3`) | `14–15 ms` on `1/3` boot where BT stayed `active` |
| **Shipped PR #317** (`ap_ch_is_dominant=1` + composed Table 6 `BT=3/WL=100` + `enableRoleSwitch=true`) | **3** | **0/3 drops** | **6.5–9.2 ms** (`2/3` immediate `sniff`) | **0/3 `Fling fix`**; `16.8–20.4 ms` on `1/3` boot while BT remained `active`; `8.76 ms` active-drag RTT on follow-up check; separate 2-boot iPhone SE CarPlay check: `0` drops, `3.21 ms` avg |

### 4. Bench near-field RF overload trap
During manual testing, placing the Pixel 7a directly on top of the unshielded bench CMU receiver (`RSSI: -5..-6 dBm`) caused deterministic `onDebugErrorAlert 12` (beacon miss) disconnects within seconds. Attenuating CMU `txpower` (`20 → 5 dBm`, shifting Pixel RSSI from `-5` to `-17 dBm`) or moving the phone to car-like distance (`-32..-45 dBm`) stopped all drops immediately. **Bench rule:** keep test phones at `-30..-45 dBm` (`~0.3–1 m`), never directly touching the bare CMU antenna.

### 5. Wave 3 empirical RF, fling, and CarPlay evaluations ([#323](https://github.com/aeharding/open-connect/issues/323), [#325](https://github.com/aeharding/open-connect/issues/325))

Four candidate RF/touch knobs were tested one-at-a-time on live `cmu-bench` hardware against the baseline (`beacon_int=40`, `CCK+OFDM`, `ap_max_inactivity=5`), and all four were empirically rejected:

| Candidate knob | Result on live `cmu-bench` | Decision |
| --- | --- | --- |
| 1. OFDM-only `supported_rates` in `ap_profiles.xml` | `nms.so` does not parse a `<basic_rates>` tag from `ap_profiles.xml` or emit `basic_rates=` into `hostapd.conf`, so `hostapd` exits `rc=1` in a crash loop when CCK rates are removed (`NO_BASIC_RC=1`, `WITH_BASIC_RC=0`). Both test phones already sustain `72.2 MBit/s MCS 7 short GI` with `0%` loss. | **Rejected** |
| 2. `ap_max_inactivity=300` in `ap_profiles.xml` | `blm_nms.so` programmatically overrides `ap_max_inactivity=5` via `NMS_AP_Profile_t` regardless of XML value; `0` `reason=4` inactivity drops observed. | **Rejected (no-op)** |
| 3. `beacon_int=100` vs `40` | Degraded Wireless AA (`n=100` each: `avg 7.54 → 8.55 ms`, `p95 22.32 → 31.99 ms`) and made iPhone SE Wireless CarPlay **3.2× worse** (`n=160` vs `n=60`: `avg 12.78 → 40.28 ms`, `p95 45.57 → 130.65 ms`, `>100 ms: 0/160 → 8/60`). | **Rejected** (keep `40`) |
| 4. Pre-`UP` `MOVE` pacing in `touch.c` | Active AA RTT already has `0/100` packets `>100 ms` after restoring `WLAN EDR min = 20 TU`; delaying `MOVE`/`UP` would add latency without fixing an active defect. | **Rejected** |

For Wireless CarPlay (`#325`), a matched iPhone SE A/B test (`-40..-44 dBm`, `72.2 MBit/s MCS 7 short GI`, `n=160` pings each) compared stock CarPlay-only (`wireless=1, aa-wireless=0`: `p50=4.62 ms`, `avg=14.55 ms`, `p95=44.69–48.73 ms`, `max=59.64 ms`, `>35 ms = 29/160`, `>100 ms = 0`) against coexistence (`wireless=1, aa-wireless=1`: `p50=4.56 ms`, `avg=12.78 ms`, `p95=40.81–45.57 ms`, `max=47.21 ms`, `>35 ms = 19/160`, `>100 ms = 0`). Because Wireless CarPlay disables Bluetooth during active sessions and already exhibits `0/160 >100 ms` stalls stock, Table 6 + `enableRoleSwitch="true"` stays scoped to `aa-wireless=1`. Auditing `carplay-touch.so` confirmed it already performs pure link-rate in-flight HTTP/1.1 coalescing with zero fixed timer throttle (while repairing stock `carplayd`'s 1-finger multi-touch bug), so no change is needed.

---

## Install-time composition, strict root-mount invariants, and live uninstall (PR #317 & PR #334)

Our first prototype patched `wl128x-fw-4-sr.bin` (364 KiB) into `/tmp` at runtime in `wireless.sh`. Adversarial review (Gemini 4 Neon Round 1) caught two architectural problems: it violated the owner's `0 KiB` runtime `tmpfs` growth goal, and it exposed Wireless CarPlay-only boots to an AA-only firmware patch. In Wave 3C ([#324](https://github.com/aeharding/open-connect/issues/324), [PR #334](https://github.com/aeharding/open-connect/pull/334)), we extended this exact pattern to all **five** static wireless files.

### Install-time `composed/<pkg>/` for all 5 static wireless assets (`#324`)

- `oc-compose.c` verifies the stock rootfs inputs at install time and writes all five static wireless outputs once into `/tmp/mnt/data_persist/open-connect/composed/<pkg>/` (expanding `oc_composed_names` to 21 entries):
    - `ap_profiles.xml` (`0600`, `beacon_int=40`, `ht_capab`, `wpa_pairwise=4`, log levels) and `start_wifi.sh` (`0700`, `ap_ch_is_dominant=1` + transient `debugfs` `wl12xx/elp_timeout=1000`) — symlinked (`0 KiB tmpfs`) by `oc-boot.c` whenever `wireless=1 || (aa-wireless=1 && service.android-auto=1)`.
    - `BdsConfiguration.xml` (`0600`, `<serialPort id="15">` + `enableRoleSwitch="true"`), `jci-fw.sh` (`0700`, `wlan0` TCP `5277` + `wcp_packets` chain), and `wl128x-fw-4-sr.bin` (`0600`, 9-byte Soft Gemini Table 6 patch `b1981c5f...` → `1cb87e0f...`) — symlinked (`0 KiB tmpfs`) by `oc-boot.c` **only when `aa-wireless=1 && service.android-auto=1`**. Wireless CarPlay-only boots remain completely untouched by AA patches.
- `wireless.sh` dropped from `12,535 B` (4 pages) to `8,276 B` (3 pages), replacing the four static wireless config `openssl`/`sed`/`awk`/`sh -n` pipelines with a single `bind_composed <name> <target> <mode>` helper and eliminating ~16 KiB of runtime `tmpfs` copies (`prepare_carplay()` still retains its dynamic `/tmp/devmgr_config_edit.xml` `openssl`/`awk` check).
- `oc-store.c` pins all five wireless `feature/*` symlinks during GC, enforces exact `0700` vs `0600` composed modes in `oc_gc_candidate_owned`, and retains backward-compatible GC cleanup of legacy 16-file and 17-file `composed/<pkg>` directories.

### Why stock rootfs aliases MUST live outside `/tmp/open-connect/`

Bind-mounting composed wireless files directly over rootfs shadows the stock files for the rest of the boot. Without an alias to each original rootfs inode, a live upgrade during an active wireless boot fails with `wl128x_inputs_changed` or `wireless_inputs_changed`.

- **Pitfall caught live on `cmu-bench` and in Neon review:** Placing 0-byte bind-mount aliases inside `/tmp/open-connect/feature/` tripped `oc_mounts_mode()` (`oc-guard.c`), which forbids **any** mount point equal to or beneath `/tmp/open-connect` — causing live reinstalls to fail with `root_mount_changed`.
- **Clean solution:** `bind_composed()` creates a private `0700` directory **outside** `/tmp/open-connect` (`/tmp/open-connect-orig`), creates a 0-byte mountpoint file `/tmp/open-connect-orig/<name>`, bind-mounts the unmodified stock rootfs inode there first, and only then bind-mounts the composed file from `/dev/mmcblk0p2` over the rootfs target (with explicit `umount`/`rm`/`rmdir` rollback on failure).
- **Atomic verification in `oc-compose.c`:** `oc_open_verified_wl128x()` and `oc_open_verified_wireless_cfg()` open `/tmp/open-connect-orig` via `oc_open_private()` (`0700`, `oc_owner():oc_group()`) and verify `OC_REGULAR`, size limit, `om.device == rm.device` (where `rm` is populated by `oc_stock_meta(root, &rm)`), and exact stock SHA-256. For one-way live upgrades from pre-`#324` wireless boots (which bind-mounted `tmpfs` copies of the 4 configs without `/tmp/open-connect-orig/<leaf>`), `oc_open_verified_wireless_cfg()` accepts a fallback only when `/tmp/open-connect-orig/<leaf>` is absent, `om.device != rm.device`, `uid`/`gid` match `oc_owner()`/`oc_group()`, the topmost `/proc/self/mounts` entry on the target is `tmpfs`, and the bytes match the exact 256-bit composed output pin (or, for `start_wifi.sh`, the exact legacy pre-`#324` DSCP pin `b5d53844...`, stripping the 3 removed DSCP lines and trailing `touch /var/run/start_wifi_ready`, appending the `elp_timeout=1000` tail + `touch /var/run/start_wifi_ready`, and verifying the current output pin `92a4d368...`).

### Real-hardware `relfs` `-EBUSY` discovery and live `uninstall` fix (Wave 2 + PR #334)

An earlier standalone `tmpfs` check suggested `unlink()` succeeds on an active bind-mount source, **but** live Wave 2 `uninstall` testing over active Wireless AA on `cmu-bench` caught a real Linux 3.0.35 `relfs` difference: `/data_persist` (`relfs`) returns **`-EBUSY`** when unlinking a composed file that is actively bind-mounted over rootfs, leaving `uninstall` with `{"ok":false,"error":"cleanup_failed"}` (`record = OC1|purge`).

- **Fix (`oc-txn.c`, `oc-io.c`, [PR #334](https://github.com/aeharding/open-connect/pull/334)):** After `record` transitions durably to `purge` in `oc_uninstall_cleanup()` and before `oc_rm_tree_cb_cleanup()`, `oc_detach_composed_wireless_mounts()` scans `/proc/self/mounts` to EOF (`mr == 0`), identifies which of the 5 known wireless target paths have `/dev/mmcblk0p2` (`relfs`) as their **topmost** mount, and lazily detaches only those via freestanding ARMv7 `umount2(target, MNT_DETACH | UMOUNT_NOFOLLOW)` (syscall `52`, flags `10`, Linux ≥ 2.6.34). `/tmp/open-connect-orig/*` aliases (sourced from `/dev/ffx01p1`) and any foreign stacked mounts are left untouched.
- **Verified live on `cmu-bench` and in CI ARMv7 QEMU Step B5:** Live active-wireless `uninstall` on `cmu-bench` returns `{"ok":true}` on the first try, detaches all 5 composed mounts, deletes `/data_persist/open-connect` immediately, preserves `/dev/ffx01p1 / relfs ro,noatime`, and cold-boots cleanly to pristine stock. CI ARMv7 QEMU Step B5 independently exercises real kernel `umount2(target, 10)` on a bind-mounted `ap_profiles.xml` while confirming its `/tmp/open-connect-orig/ap_profiles.xml` alias stays mounted.

---

## Bluetooth coexistence, device switching, and Wave 1–3 completion

[PR #309](https://github.com/aeharding/open-connect/pull/309) paused `jciBCA`'s background BT auto-connect polling during active Wireless AA via `/com/jci/carplay` `LockAddSignal` / `UnlockAddSignal`. Waves 1–3 resolved every follow-up edge case and completed the CarPlay-parity device-switching UX:

1. **Rapid-reconnect `ADDLock` FIFO barrier ([#319](https://github.com/aeharding/open-connect/issues/319), [PR #329](https://github.com/aeharding/open-connect/pull/329)):** `UnlockAddSignal` now confirms end-to-end receipt by `jciBCA`'s single service-bus reader thread via a bounded `org.freedesktop.DBus.Introspectable.Introspect` barrier before delivering any replacement `DevMgrEnabledCapCb`, eliminating the ~1 ms rapid-reconnect `BTPairingResult` stall.
2. **Bidirectional AA ↔ CarPlay switching without passive clobbering ([#326](https://github.com/aeharding/open-connect/issues/326), [#322](https://github.com/aeharding/open-connect/issues/322), [PR #329](https://github.com/aeharding/open-connect/pull/329), [PR #332](https://github.com/aeharding/open-connect/pull/332)):**
    - **Passive arrival** of another paired phone never clobbers an active CarPlay or Android Auto session (verified with 10–15 s holds in `#318`).
    - **Explicit user intent** switches seamlessly in both directions: tapping **Connect** in Mazda's `Settings → Devices → Apple CarPlay` triggers `Cdrp::ResetAAconnection` (`com.jci.cdrp.SetDeviceSettings` index `4`), causing `aa.so` to release its A2DP filter and `ADDLock` immediately (`16.02 s` live switch); tapping **Connect** in our new native `Settings → Devices → Android Auto` menu (`#322`, implemented across `settings.js`, `runtime.js`, `system-hook.js`, `api.c`, `oc-aa-ctl.c`, and `wireless.c`) switches cleanly from active CarPlay to Wireless AA (`11.54 s` live switch).
3. **Settings UX & disclaimer bypass ([#327](https://github.com/aeharding/open-connect/issues/327), [#300](https://github.com/aeharding/open-connect/issues/300), [PR #330](https://github.com/aeharding/open-connect/pull/330), [PR #333](https://github.com/aeharding/open-connect/pull/333)):** Split Open Connect Settings into dedicated **Apple CarPlay** and **Android Auto** submenus, and bypassed Mazda's `NoteOnUseData` / `NoteOnUseDataWCP` consent dialogs natively in `carplay-dialog.so` and `aa.so` when **Startup disclaimer** is set to **Skip** (`warning=1`).

### Completed Wave 1–3 summary

| Track | Issues & PRs | Outcome |
| --- | --- | --- |
| Wave 1 — Reliability & UX | [#319](https://github.com/aeharding/open-connect/issues/319), [#320](https://github.com/aeharding/open-connect/issues/320), [#326](https://github.com/aeharding/open-connect/issues/326) ([PR #329](https://github.com/aeharding/open-connect/pull/329)); [#327](https://github.com/aeharding/open-connect/issues/327) ([PR #330](https://github.com/aeharding/open-connect/pull/330)); [#321](https://github.com/aeharding/open-connect/issues/321) ([PR #331](https://github.com/aeharding/open-connect/pull/331)); [#322](https://github.com/aeharding/open-connect/issues/322) ([PR #332](https://github.com/aeharding/open-connect/pull/332)); [#300](https://github.com/aeharding/open-connect/issues/300) ([PR #333](https://github.com/aeharding/open-connect/pull/333)) | **Done & live-verified.** All 7 issues resolved, Neon-approved, CI-green, and merged. |
| Wave 2 — Automated dual-phone soak & lifecycle | [#318](https://github.com/aeharding/open-connect/issues/318) | **Done.** 10-boot cold ACC soak, active 5 Hz RTT, PSS, bidirectional switching, non-AA A2DP proof, and live upgrade/uninstall all verified on `cmu-bench` (catching & fixing the `relfs` `-EBUSY` uninstall bug). |
| Wave 3 — RF/CarPlay studies & composed configs | [#323](https://github.com/aeharding/open-connect/issues/323), [#325](https://github.com/aeharding/open-connect/issues/325), [#324](https://github.com/aeharding/open-connect/issues/324) ([PR #334](https://github.com/aeharding/open-connect/pull/334)) | **Done.** All 4 RF/touch knobs empirically tested & rejected; matched iPhone SE CarPlay A/B + `carplay-touch.so` audit completed; all 5 static wireless configs moved to install-time `composed/<pkg>/` with <code>MNT_DETACH &#124; UMOUNT_NOFOLLOW</code> live uninstall. |

**Live bench HFP eSCO voice call + Wireless AA coexistence (no SIM required):** Verified live on `cmu-bench` with a 25.88-second full-duplex Bluetooth HFP eSCO call (`AudioManager.MODE_IN_COMMUNICATION`, `setCommunicationDevice(TYPE_BLUETOOTH_SCO)`, active 16 kHz `AudioTrack` + `AudioRecord`, and CMU `AudioManagement` temporarily enabled in RAM to bypass the missing bench TAU). Both endpoints confirmed active eSCO (`HeadsetService`: `mCurrentState: AudioOn`, `mAudioState: 12`, `mVirtualCallStarted: true`; CMU `BDS`/`BTHF`: `BDS_SIGOUT_CALL_CLIENT_AUDIO_CONNECTED`, `Handsfree: Call Active`, `BTHF` Cabin Telephony focus) with **0 SCO drops, 0 Wi-Fi drops, and 0 AA drops**, and simultaneous 100× 5 Hz `wlan0` RTT of `p50=10.19 ms`, `avg=13.91 ms`, `p95=32.91 ms`, `max=103.15 ms` (`99/100` replies, `1/99 >100 ms`; baseline without eSCO: `p50=4.64–5.11 ms`, `avg=6.14–6.39 ms`, `0/100 >100 ms`).

**Remaining real-world validation limits:** Real-car driving validation with a physical TAU, cabin microphone/speakers, and carrier voice call remains pending in-vehicle testing.

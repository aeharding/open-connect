# Wireless CarPlay & Android Auto: RE & Diagnostics Notes

This page is the living reverse-engineering and measurement ledger for wireless
projection performance and stability on **Mazda Connect 74.00.324A (NA/EU)**
(TI WL128x FW `Rev 7.3.10.0.142`) and **74.00.333A (ADR)** (TI WL128x FW
`Rev 7.3.10.0.143`) — dual-core **i.MX6** (`Linux 3.0.35`, `wl12xx`
`ol_R5.SP8.01`). All live `cmu-bench` measurements below were captured on
**74.00.324A NA (`cmu150_NA`)**.

For implementation architecture, see [Wireless CarPlay](wireless-carplay.md) and
[Wireless Android Auto](wireless-android-auto.md). This page focuses on **why
wireless drags stutter, which software layer owns each failure mode, how to
reproduce and measure it objectively on `cmu-bench`, and which experiments
worked or failed.**

---

## Layer ownership map

Every stutter captured on the wire traces to one of four software/hardware
layers (plus one cross-layer interaction):

| Layer | Concrete constraints & bugs observed | Status |
| --- | --- | --- |
| **Open Connect** | Blanket `wlan0` `DSCP EF` (`AC_VO`) ([PR #277](https://github.com/aeharding/open-connect/pull/277), `v0.3.0-dev.30`–`dev.40`) starved AirPlay `AC_VI` video A-MPDUs; persistent `TCP_QUICKACK=1` + `NetSocket_Wait` ([PR #384](https://github.com/aeharding/open-connect/pull/384), `v0.3.0-dev.36`–`dev.40`) flooded 2.4 GHz with 1:1 unaggregated ACKs. | **Fixed in [PR #411](https://github.com/aeharding/open-connect/pull/411)** |
| **Open Connect × `wl12xx`** | Composed `ap_profiles.xml` sets `beacon_int=40`, exposing a TI `wl12xx` driver bug where `wl1271_op_add_interface` resets `wlvif->beacon_int=100` on AP restart/phone swap without `mac80211` raising `BSS_CHANGED_BEACON_INT`. | **Root-caused; follow-up candidate** |
| **Linux 3.0.35 / TI `wl12xx`** | Zero TX Block-Ack (`BA_TX=0` on all TIDs in AP mode); `elp_timeout=20 ms` puts the radio into ELP sleep during idle gaps; 2.4 GHz only (`Band 2` has 0 NVS channels, `enable_11a=0`). | **`elp_timeout=1000` persisted in composed `start_wifi.sh` ([PR #416](https://github.com/aeharding/open-connect/pull/416))** |
| **Mazda v74 userspace** | `Opera` 154 Hz timer loop pinned to `CPU1` alongside `carplayd`; 17–40 MiB default `tcp_rmem`; `lowFidelity="TRUE"` touch; `L_NMS_svc` caches `ap_profiles.xml` in RAM at boot; `libjciuiacarplay.so` (`lastVideo=1`) forces `CarPlayUI` directly even after Home-cancel. | **Touch/IRQ/CPU1 fixed ([PR #278](https://github.com/aeharding/open-connect/pull/278), [PR #390](https://github.com/aeharding/open-connect/pull/390), [PR #410](https://github.com/aeharding/open-connect/pull/410)); native Home-cancel proposed in [PR #412](https://github.com/aeharding/open-connect/pull/412)** |
| **Apple iOS / iPhone 17 (Apple N1)** | Aggressive 8–16 ms Tail Loss Probe (TLP) retransmits; periodic ~60–120 s off-channel 2.4 GHz background Wi-Fi/AWDL scans; Apple N1 reacts far more severely than older Broadcom iPhones to `beacon_int` `40 vs 100` beacon-interval mismatch (`160 ms` RF blackout loop). | **Measured & documented** |

---

## End-to-end wireless touch & video pipeline

```mermaid
flowchart LR
    Touch["/dev/input/event0 (MT-A, 0..4095)"] --> Ldev["L_devices (nice=0, CPU1)"]
    Ldev --> Ev5["/dev/input/event5 (filtered-touchscreen0)"]
    Ev5 --> Lcp["L_jciCARPLAY (nice=-15)"]
    Lcp --> Cpd["carplayd + carplay-touch.so (nice=-15, CPU1)"]
    Cpd -->|"Touch HTTP POST (AC_BE 0x02) + Screen TCP ACKs (AC_VI 0x80)"| Wl["wl12xx AP (2.4 GHz ch 6, TX BA=0, IRQ 55 -> CPU1)"]
    Wl <-->|"802.11n HT20 72.2 Mbps"| Phone["iPhone (AirPlay Video AC_VI 0x82 + BA_RX TID 0/4/5)"]
    Wl -->|"H.264 video RX"| Cpd
    Cpd -->|"ScreenStreamProcessData -> VPU IRQ 44 -> IPU IRQ 38 (CPU1)"| Disp["800x480 LVDS Display"]
```

---

## Finding 1: Blanket `DSCP EF` + persistent `TCP_QUICKACK` ([PR #411](https://github.com/aeharding/open-connect/pull/411))

Microsecond `AF_PACKET` (`ETH_P_ALL`) TX+RX captures on `cmu-bench` during
identical 13-second 60 Hz full-screen drags reproduced the exact real-car
`v0.3.0-dev.40` stutter (real-car diagnostic log: `qa=10047`, `vf=1116`,
`vf40=251`, `vf70=107`) and isolated two compounding regressions:

1. **Blanket `DSCP EF` (`AC_VO`) WMM starvation ([PR #277](https://github.com/aeharding/open-connect/pull/277)):**
   `start_wifi.sh` applied
   `iptables -t mangle -A POSTROUTING -o wlan0 -j DSCP --set-dscp-class EF`,
   overwriting AirPlay's native `SocketSetQoS` `IP_TOS` markings:

    - Screen video: `0x80` (`DSCP 0x20`/CS4 → `AC_VI`; iOS also sets `ECT(0)` → `0x82`)
    - TimeSync / audio: `0xc0` (`DSCP 0x30`/CS6 → `AC_VO`)
    - Control / HID touch: `0x00` / `0x02` (`AC_BE`)

    Forcing thousands of bulk Screen TCP ACKs into `wl12xx`'s small unaggregated
    `AC_VO` queue (`AIFS=1, CWmin=3, burst=1.5`) starved the iPhone's `AC_VI`
    video A-MPDUs mid-frame (`33–49 ms` stalls).

2. **Persistent `TCP_QUICKACK=1` + mid-frame `NetSocket_Wait` ACK flooding ([PR #384](https://github.com/aeharding/open-connect/pull/384)):**
   Interposing `NetSocket_Wait` fired ~10,000 times per 13 s drag on every
   `EAGAIN` segment wait, keeping Linux 3.0.35 in `pingpong = 0` (`1:1`
   standalone unaggregated TX ACK per 1448 B RX segment, ~700–1,000 TX ACKs/s).

**Fix ([PR #411](https://github.com/aeharding/open-connect/pull/411)):** Removed
the 3 `iptable_mangle`/`xt_DSCP`/`DSCP EF` lines from composed `start_wifi.sh`,
removed the `NetSocket_Wait` interposer, and switched `carplay-touch.so` to a
one-shot trailing `TCP_QUICKACK` flush (`setsockopt(1)` immediately followed by
`setsockopt(0)` via direct ARMv7 EABI `svc #0` on completed reads only). In
Linux 3.0.35 `do_tcp_setsockopt`, `val = 1` flushes any scheduled trailing ACK
immediately (`tcp_cleanup_rbuf(sk, 1)`), and `val = 0` unconditionally restores
`icsk_ack.pingpong = 1` so multi-segment video bursts use 1:2 ACK decimation.

| Metric (13 s 60 Hz drag, `cmu-bench`, bench iPhone SE) | `v0.3.0-dev.40` (before) | [PR #411](https://github.com/aeharding/open-connect/pull/411) (after) | Change |
| --- | --- | --- | --- |
| Screen TX ACK / RX segment ratio | `1.00` (`6,595 / 6,595`) | **`0.508`** (`5,513 / 10,861`) | **-49% TX ACKs/byte** |
| Screen `PSH -> TX ACK` latency | `p50 0.02 ms` | **`p50 0.02 ms, p95 0.14 ms`** (`0 >= 5 ms`) | Instant TLP defense |
| Screen RX throughput | `9.25 MB` | **`15.45 MB`** | **+67%** |
| Screen iPhone TLP retransmits | `51` | **`14`** | **3.6× fewer** |
| Video `40–70 ms` stutters (`vf40`) | `132 (31.7%)` | **`41 (9.6%)`** | **3.2× fewer** |
| Touch HTTP RTT `p50` / `p95` | `13.02 / 51.19 ms` | **`7.27 / 26.33 ms`** | **-44% / -49%** |
| Slow touches `>= 25 ms` | `148 / 426 (34.7%)` | **`31 / 531 (5.8%)`** | **6.0× lower rate (4.8× fewer)** |
| Touch send gaps `>= 40 ms` | `55` | **`18`** | **3.1× fewer** |

### Negative A/B experiments (do not re-introduce)

- **Selective Touch-only `DSCP EF` (`length 80:1500`):** Slightly degraded video
  pacing (`vf40` rose `48` → `69`).
- **Pinning `irq/378-wl12xx` to `CPU1`:** Nearly halved `IPI1` to `CPU1` and
  halved `TOUCH RX_200 -> TX_ACK` `p95` (`1.34` → `0.61 ms`), but increased
  `vf70` stalls (`2` → `8`).

---

## Finding 2: TI `wl12xx` `beacon_int` `40 vs 100` mismatch & iPhone 17 `160 ms` RF blackouts

### Live observation (Broadcom iPhone SE vs. iPhone 17 / Apple N1)

During interactive bench testing, swapping from the bench iPhone SE to an
**iPhone 17 (Apple N1 Wi-Fi 7)** triggered severe stuttering even with
[PR #411](https://github.com/aeharding/open-connect/pull/411) active, `-27 dBm`
RSSI, and `72.2 Mbps MCS 7`:

- **Idle** 32-byte UDP TimeSync pings jumped from `2.0–6.3 ms` to
  **`102–307 ms`** (`137.6, 189.2, 102.3, 192.7, 307.3 ms`).
- **During swipes**, the entire 2.4 GHz link went completely dark for
  **`~100–130 ms` on a clockwork `~160 ms` cycle** (`~40 ms` awake, `~120 ms`
  unreachable — `75` blackouts in 14 s; `wake_to_wake = 157.1, 161.7, 158.6, 159.7, 161.2 ms`).
- **Touch HTTP decomposition** proved iOS itself was not slow:

    - `TX POST -> RX TCP ACK` (RF delivery): `p95 = 176.0 ms`, `max = 278.2 ms` (`23/74 >= 50 ms`)
    - `RX TCP ACK -> RX HTTP 200` (iOS processing): **`p50 = 0.9 ms`**

- `mac80211` `flags` never set `PS` and `wl12xx` `ap_ps_map = 0x0`, yet
  `tx_retry_failed` climbed (`25`) because the iPhone 17 was physically off
  Channel 6 during each ~120 ms dark window.

### Exact kernel root cause (`wl12xx.ko` disassembly)

Comparing live kernel debugfs before and after a clean reboot revealed a direct
mismatch on the broken session **before any manual `hostapd` command was run**:

- `/tmp/hostapd-wlan0.conf` advertised **`beacon_int=40`** (`40.96 ms`).
- `/sys/kernel/debug/ieee80211/phy0/wl12xx/vifs_state` reported **`beacon_int = 100`** (`102.4 ms`).

Disassembling `/lib/modules/3.0.35/kernel/drivers/net/wireless/wl12xx/wl12xx.ko`
confirmed why:

1. `wl1271_op_add_interface` (`0x4374`–`0x4388`) unconditionally hardcodes
   `wlvif->beacon_int = 100` (`mov r3, #3; add r3, r3, #97; str r3, [r4, #0xac]`)
   every time `wlan0` is added or re-added (phone swap AP restart or hardware
   recovery).
2. `wl1271_bss_beacon_info_changed` (`0x313c`–`0x3164`) only writes
   `wlvif->beacon_int` when `mac80211` sets `BSS_CHANGED_BEACON_INT` (`1 << 6`).
3. On a second AP start with `beacon_int=40`, `mac80211`'s cached
   `sdata->vif.bss_conf.beacon_int` is already `40`, so `BSS_CHANGED_BEACON_INT`
   is skipped. The WL128x firmware transmits beacons every **`102.4 ms`** while
   the 802.11 Beacon Management Frame header tells clients **`40.96 ms`** —
   causing Apple N1 to lose beacon sync and enter the `160 ms` (`4 × 40 ms`)
   off-channel recovery loop.

After a clean reboot directly into iPhone 17 (`vifs_state: beacon_int = 40`
matching `hostapd`'s `40`):

| Metric (7 s 60 Hz drag, iPhone 17) | Mismatched (`hostapd=40`, `vifs_state=100`) | Matched (`hostapd=40`, `vifs_state=40`) |
| --- | --- | --- |
| Touch HTTP `p50` / `p95` / `max` | `10.5` / `145.3` / `250.8 ms` | **`5.2` / `19.5` / `63.1 ms`** |
| Touches `>= 100 ms` | `20 / 172` | **`0 / 486`** |
| RF blackouts `>= 45 ms` | `40` | **`0`** |
| Manual swipes `b250` / `rtt_max` | `134` / `483 ms` | **`0` / `70 ms`** (`71% < 10 ms`) |

**Follow-up evaluation note:** Earlier measurements in
[Wireless Android Auto](wireless-android-auto.md) and
[Findings](../reverse-engineering.md) (captured at stock `elp_timeout=20 ms`)
rejected `beacon_int=100` because it regressed Wireless Android Auto (`p95`
`22.32 → 31.99 ms`) and iPhone SE CarPlay (`p95` `45.57 → 130.65 ms`,
`>100 ms`: `0/160 → 8/60`). Any re-evaluation of restoring stock
`beacon_int=100` (with `elp_timeout=1000` active) vs. forcing a `beacon_int`
re-sync on AP bring-up must be A/B tested across **iPhone SE, iPhone 17, and
Wireless Android Auto** since `ap_profiles.xml` is shared.

---

## Finding 3: `wl12xx` `elp_timeout = 20 ms` vs. `1000 ms` (60 fps Wireless CarPlay A/B)

Even with matched `beacon_int` and [PR #411](https://github.com/aeharding/open-connect/pull/411)
active, live iPhone 17 traces showed that Wireless CarPlay runs at **full 60 fps
(`p50 = 16.3 ms`)** during continuous scrolling/Maps (dynamically dropping to
`30 fps` / `33.3 ms` or `1 fps` when static or pinned at a Home screen edge),
but `wl12xx`'s default `elp_timeout = 20 ms` caused frequent ELP sleep/wake
transitions during gaps.

Live A/B on `cmu-bench` writing `/sys/kernel/debug/ieee80211/phy0/wl12xx/elp_timeout`
(`20` vs `1000`, identical 7.3 s 60 Hz drags on iPhone 17):

| Metric | `elp_timeout = 20 ms` (stock) | `elp_timeout = 1000 ms` | Change |
| --- | --- | --- | --- |
| MAC TX retries (`tx_retry_count` delta) | `+26` | **`+3`** | **8.7× fewer** |
| HW PM transitions (`isr_hw_pm_mode_changes` delta) | `+297` | **`+95`** | **3.1× fewer** |
| Touch HTTP `p50` / `p95` | `8.6` / `35.1 ms` | **`7.9` / `26.0 ms`** | **-26% `p95`** |
| Touches `>= 25 ms` / `>= 50 ms` | `34 (8.4%)` / `9` | **`24 (5.7%)` / `6`** | **-32% / -33%** |
| 60 fps video (`p50` / `p95` / `40–70 ms`) | `16.3` / `27.7 ms` / `3` of `551` | **`16.3` / `27.1 ms` / `2` of `488`** | `0.4%` hitches |

---

## Finding 4: `L_NMS_svc`, `libjciuiacarplay.so` & Wireless AA notes

- **`L_NMS_svc` AP lifecycle:** `L_NMS_svc` parses `/jci/nms/ap_profiles.xml`
  once at boot and caches it in memory. Killing `hostapd` externally causes
  `L_NMS_svc` to tear down `wlan0`'s `192.168.100.1/24` address, stop `udhcpd`,
  and mark Wi-Fi disabled until reboot. To test AP config changes cleanly,
  either install via the native package path or reboot cleanly.
- **Native `CarPlayUI` startup takeover (`libjciuiacarplay.so`):** When the
  previous drive ended in CarPlay (`lastVideo=1`) or a device select is active
  (`isRequestSelectDevice=1`), `libjciuiacarplay.so`'s
  `CARPLAY_ScreenResourceReadySignal` handler directly injects
  `"Send event display CarPlayUI screen"` (with retry loop) regardless of
  whether `ocCarPlay` suppressed `SelectCarPlay`. Additionally, a pre-connect
  `SendCPSessionState(state: false)` on boot (`liveDevice === ""`) previously
  cleared `skipConnectUntil`. Both the pre-connect `state: false` guard and a
  bounded `Global.IntentHome` bounce-back in `ocCarPlay` (`carplay.js`, active
  when **Show CarPlay on connection** is enabled) are proposed in open
  [PR #412](https://github.com/aeharding/open-connect/pull/412).
- **Wireless Android Auto coexistence:** See
  [Wireless Android Auto](wireless-android-auto.md) for the `BdsConfiguration.xml`
  SPP/role-switch, `jci-fw.sh` TCP `5277` firewall, `wl128x-fw-4-sr.bin` 9-byte
  Soft Gemini Table 6 patch (NA/EU `Rev 7.3.10.0.142`: `b1981c5f...` →
  `1cb87e0f...`; ADR `Rev 7.3.10.0.143`: `58503133...` → `56830be3...`, +8 B
  offset shift), `aa-nms.so` `InterfaceWiFiModeChanged(mode=2)` AP-teardown
  signal suppression, and `aa-tcp.so` socket tuning (note: `cmu/features/aa/tcp.c`
  still sets `TCP_QUICKACK=1` without the [PR #411](https://github.com/aeharding/open-connect/pull/411)
  one-shot `0` reset used in `carplay-touch.so`).

---

## Bench diagnostic playbook

### 1. Fast 5-second health check (no swipe required)

- **Idle 1 Hz UDP TimeSync RTT:** On a healthy 2.4 GHz link, the 32-byte UDP
  TimeSync ping (`IP_TOS 0xc0`) completes in **`2–7 ms`**. Values of
  **`100–300 ms`** immediately expose off-channel/beacon-desync blackouts before
  you ever touch the screen.
- **Verify `beacon_int` agreement:** Mount `debugfs` if needed
  (`mount -t debugfs none /sys/kernel/debug`) and confirm
  `/tmp/hostapd-wlan0.conf` `beacon_int` matches
  `/sys/kernel/debug/ieee80211/phy0/wl12xx/vifs_state` `beacon_int`.

### 2. Reading live telemetry on the CMU

```sh
# CarPlay touch + video frame-pacing counters
cat /tmp/open-connect/touch-cp.diag

# Wireless Android Auto transport + touch counters
cat /tmp/open-connect/aa-wireless.diag /tmp/open-connect/touch-aa.diag

# Confirm zero blanket mangle DSCP rules (after PR #411, iptable_mangle is no
# longer loaded, so "Table does not exist" also confirms no mangle rules exist)
iptables -t mangle -L -n -v

# Wi-Fi link rate, RSSI, and TCP ACK/DSACK/retransmit counters
iw dev wlan0 station dump
grep -E '^(TcpExt|Tcp):' /proc/net/netstat /proc/net/snmp

# Per-station mac80211 HT/BA/PS/retry state (replace <MAC>)
STA=/sys/kernel/debug/ieee80211/phy0/netdev:wlan0/stations/<MAC>
cat "$STA/flags" "$STA/ht_capa" "$STA/agg_status" \
    "$STA/tx_retry_count" "$STA/tx_retry_failed"

# wl12xx AP state (note: fw-statistics rx_dropped/rx_fcs_err mirror
# tx_packets_count/rx_counter due to a debugfs struct offset quirk;
# use mac80211 station counters for packet loss/retries instead)
grep -E 'beacon_int|ap_ps_map|ap_fw_ps_map|sg_enabled|noise|tx_blocks' \
    /sys/kernel/debug/ieee80211/phy0/wl12xx/vifs_state \
    /sys/kernel/debug/ieee80211/phy0/wl12xx/driver_state
```

### 3. Reproducible microsecond wire + drag capture

When isolating a new stutter, pair two freestanding static ARMv7 helpers on
`cmu-bench` (`/tmp`, never persisted to flash):

1. **Passive `AF_PACKET` (`ETH_P_ALL`) capture on `wlan0`:** Logs `t_us`, `dir`
   (`TX`/`RX`), protocol, ports, payload length, TCP flags, `seq`/`ack`/`win`,
   and `IP_TOS` byte. Note: binding `ETH_P_IP` only captures RX on Linux 3.0.35;
   use `ETH_P_ALL` (`0x0003`) with an explicit `0x0800` EtherType check to
   capture both TX and RX.
2. **60 Hz MT Protocol A injection on `/dev/input/event0`:** Feeds deterministic
   16 ms drags (`0..4095` coords) through `L_devices` → `L_jciCARPLAY` →
   `carplayd` so before/after runs are apples-to-apples.
3. **Decompose every touch stall** into `TX POST -> RX TCP ACK` (RF/link
   delivery) vs. `RX TCP ACK -> RX HTTP 200` (iOS processing), and check
   Screen `PSH -> TX ACK` latency, `TX ACK / RX seg` ratio, iPhone TLP
   retransmits, and total `wlan0` silence gaps (`>= 45 ms`).

---

## Open follow-up leads

1. **Eliminate the `wl12xx` `beacon_int` mismatch:** Re-evaluate restoring stock
   `beacon_int=100` in `ap_profiles.xml` (combined with `elp_timeout=1000`) vs.
   forcing a `beacon_int` transition on AP bring-up, A/B testing across **iPhone
   SE, iPhone 17, and Wireless Android Auto** (to verify against the earlier
   `elp_timeout=20 ms` `beacon_int=100` regression).
2. **Persist `elp_timeout=1000` after `wl12xx.ko` loads:** Implemented in
   composed `start_wifi.sh` ([PR #416](https://github.com/aeharding/open-connect/pull/416))
   via transient `/bin/busybox mount -i -n -t debugfs` + bounded poll +
   `/bin/busybox umount -n` (leaving `/proc/self/mounts` clean).
3. **Physical touchscreen, `L_devices`, and VPU/IPU display path:** Investigate
   wired USB + wireless hitching by measuring raw `/dev/input/event0` (LVDS
   back-channel) vs. `/dev/input/event5` (`L_devices`, `nice=0` → `-15`) sample
   rate/jitter and `carplayd`'s GStreamer pipeline (`appsrc → capsfilter →
   vpudec → mfw_v4lsink`, `sync=0`, `low-latency=1`, `frame-plus=1`), plus
   revisit `carplay-hd` (`1024×608`, i.MX6 IPU 1024 px hardware limit) once
   standard `800×480` drag smoothness is finalized.

# Native wireless CarPlay

**Mazda's v74 firmware already contains wireless CarPlay and a Wi-Fi mode
selector.** The installed dev.8 candidate reached native wireless projection while
preserving the CMU's actual board and generated vehicle/GPS values.

This page records source-backed findings on **North American 74.00.324A**, the
initial narrow trial and installed development checks. The maintained
[Wireless CarPlay control](../wireless-carplay.md) remains a development candidate.
This does not establish physical-input/audio performance, vehicle behavior or
long-parked startup timing.

The owner will uninstall the existing wireless mod before the first Open Connect
installation. The installer requires the supported OEM files. Wireless work
follows the initial release, Developer options and measured Services work;
the existing mods are research references, not compatibility targets.

## What the existing mods change

We inspected the two implementations the user tried:
[Kenatia](https://github.com/Kenatia/mazda-cmu150-wcp-mod/tree/2069d1e6de20a37ef17654cb5a2fcfa9a4ffdddf)
and [luxubuok](https://github.com/luxubuok/mazda-carplay-wireless-enable/tree/934b362769854f9469a7a992bbd82a6cdae1ef46).

They change board-detection behavior according to the caller and select Mazda's
wireless startup configuration. They also adjust GPS/navigation configuration
and service reset policy. This enables more than a single menu option.

Both produced similar cold-start lag for the user. **That does not establish
that spoofing causes the lag.** Cleaner enablement and performance diagnosis
are separate tasks.

## The narrower leads

| OEM component | Finding | Implication |
| --- | --- | --- |
| `autostart` | Board detection controls an UBLOX marker and selection of `sm.conf` versus `sm_WCP.conf`. | Replacing board detection has effects outside CarPlay. |
| Service Manager configuration | The two configurations differ in 12 service entries, including MMUI, CarPlay, USB, Bluetooth, networking, GPS and navigation. | Determine the necessary subset; do not copy all differences blindly. |
| Device Manager configuration | `bWifiSupport` and `bOOBSupport` use the `@board@` placeholder. EEM renders it while also choosing location-reporting values. | Investigate changing these capability fields independently of GPS/board reporting. |
| MMUI startup | Its `wcp` service argument sets an internal WCP status. | There is an explicit service-level input to trace. |

## Narrow enablement result

The successful trial changed six service arguments: MMUI, USB manager, CarPlay,
BDS, BCA and BLM NMS receive their corresponding OEM wireless arguments. Network
startup selects the OEM WCP firewall mode. GPS/location, AAPA hardware selection,
navigation dependencies and original retry/reset policy remain unchanged.

After VBS renders `/tmp/devmgr_config_edit.xml`, one finite process changes
`bWifiSupport` and `bOOBSupport` from FALSE to TRUE. Device Manager waits for its
ready flag before reading that same XML path. Independent before/after byte
comparison found precisely those two value substitutions; every other generated
byte was preserved. The physical master, EEM module, board script, SM profiles
and Device Manager module were unchanged. Native parsing and service lifecycle
remain Mazda's own implementation.

Mazda's native Devices menu then exposed Wi-Fi and the CarPlay page. Selecting
Apple CarPlay started a channel-6 AP. The owner re-paired the iPhone's Bluetooth
connection to enable its wireless Connect button, connected wirelessly, then
moved phone USB to the Mac. Independent intake found no CMU phone USB link, one
Wi-Fi station exchanging traffic and a visible CarPlay dashboard on the physical
display. Later USB inspection identified `iPhone8,4`, iOS **15.8.8**. This setup
observation does not establish that all existing pairings must be replaced.

The original startup inode and read-only physical root were restored before a
separate stock ACC start. That start restored both FALSE values, stopped the AP
and returned the radio to managed mode after entering the test with Mazda's
CarPlay Wi-Fi preference selected. Saved-mode and pairing reuse still need
reconnection checks. This supports the off-path mechanism;
the installed candidate has the separate checks below.

The authored [playground source](https://github.com/aeharding/open-connect/tree/bc9761a/cmu/bench)
retains the initial filters and observed scope. Private captures, generated XML,
OEM source and pairing material are excluded. Its first attempt stopped before
selection when an early root read-only remount returned `EBUSY`; post-startup
restoration passed. That was a boot-trial tooling failure, not a wireless result.

## Finite preparation and cancellation

The maintained helper uses a supervisor and a worker in a separate session.
Before any preparation, the worker acknowledges its PID and waits on inherited
FIFO descriptors. The supervisor verifies its parent, process group and session,
then records that cancellation can stop the group before authorizing preparation.
This closes the launch race where cancellation could otherwise kill the launcher
while leaving XML preparation running. Read/write FIFO opens do not wait for a
peer on this CMU. Timed reads bound a missing acknowledgement.

On the first installed boot, Service Manager logged that it unlinked the ready
flag when the one-shot process stopped. That flag is a startup dependency signal;
it is not a persistent status marker. Current availability uses the selected
snapshot and the separate per-boot applied-policy result.

The observed BusyBox 1.19.2 timeout sends TERM to the supervisor PID. Cancellation
stops preparation before releasing Device Manager; applied status reflects the
actual XML on either side of its atomic rename. A separate synthetic native check
exercised normal and malformed inputs, delayed filtering, both sides of rename,
and three launch/authorization boundaries. All eight cases passed. The six
one-second-timeout cases released in **1.04–1.06 seconds**, with unchanged hashes
five seconds later. Physical originals and the kernel remained unchanged.
This qualifies those failure paths, not installed projection or startup performance.
Private provenance is in `runs/wireless-enable-20261121/native-r1b-identity.json`
and `native-r1b.out`; maintained host coverage is `tests/test_installer_wireless.py`.

## Installed development candidate

The **0.3.0-dev.8** payload from
[CI 44942234519](https://github.com/aeharding/open-connect/actions/runs/44942234519),
source [c25d5202](https://github.com/aeharding/open-connect/tree/c25d5202ddebfed15b2f3eab8cccedb54a244dad),
was installed through the normal maintenance UI on the matching bench. The SD
manual launch was used; this is separate from earlier physical USB-insertion
qualification. All 37 public manifest entries matched the installed runtime.

| Identity | Value |
| --- | --- |
| CI artifact | `14722505940` |
| USB ZIP SHA256 | `e34a91136e526f97f77f67d3455d625bef77b85dec831506ba9059fa2e99c835` |
| Public manifest SHA256 | `3e0d04f7b4af47e0cffffba3ebea52fe8da4631cdb8c1447f77ddd2436948150` |

The dev.7 → dev.8 update retained every existing choice, imported SSH key and
original baseline; Wireless started off. Native Enable/Disable confirmations and
Cancel behaved correctly. Full ACC starts applied each selection. With Wireless
on, the generated XML differed in precisely the two capability values, and all
physical dependencies remained original with root read-only. Selecting the native
Apple CarPlay mode reused the existing Bluetooth pairing and reached visible
projection with no CMU phone USB link and one active Wi-Fi station. A repeated
full ACC start retained that mode and returned to projection without further UI
or phone actions. These were two enabled starts, not a long-run reliability test.

Disable restored both original capability values and managed radio mode, with
no active station or applied-policy marker. A same-version reinstall retained
Wireless on and all other choices/key. Normal menu uninstall from that enabled
state restored 19 originals with metadata, the three added read-only dependencies
and original loaded startup after restart. It removed product state and imported
key access while preserving independent bench access. A subsequent fresh install
restored all documented defaults with Wireless/Base/UART/SSH off and Pandora on.

Private checks are under `runs/wireless-enable-20261121/`: `dev8-upgrade-check.out`,
`installed-wireless-on{1,2}/`, `installed-wireless-off/postboot.out`,
`dev8-reinstall-check.out`, `final-uninstall/closure-stock.json` and
`fresh-dev8-check.out`. Reviewed native guide images have
[separate provenance](../assets/guide/README.md). Raw projection frames, generated
OEM XML and access material remain private. Physical input, audio, vehicle
behavior and long-parked reliability remain unqualified. The later final dev.8
artifact has a separate [wireless ACC timing/RAM baseline](../wireless-comparison.md),
including incomplete retrievals and a watchdog restart; those are not results
of the earlier C25 lifecycle checks.

## Recognize factory wireless

The final UI adds read-only `wirelessFactory` status from the hash-verified OEM
`get_board_type.sh` result: exit 2 selects Mazda's factory wireless branch.
The script reads `DI_TP1056` and `DI_TP1029`; generated RAM capability flags are
not used for this decision. Our override therefore cannot make a non-factory
unit identify itself as factory wireless. A factory row is checked and disabled,
labeled **factory enabled**, without changing the saved override or adding a
durable record. The factory branch is covered by host fixtures; this bench is
non-factory, so actual factory hardware remains untested.

## Internet and the OEM menu

The saved `netmgmtApp.js` has two menu variants:

- **Off / Apple CarPlay**
- **Off / Apple CarPlay / Connected Services**

CarPlay maps to Wi-Fi access-point mode; Connected Services maps to client mode.
Selections send Mazda's normal `SelectWifiMode` event. This supports investigating
the user's preferred explicit switch to a hotspot and back.

The tested North American UI exposes only **Off / Apple CarPlay**.
We have not established which native region/capability checks expose the
three-option menu on this hardware, or verified usable internet and CarPlay
reconnection. Menu code alone does not prove either.

[The measurement plan](../carplay-testing.md) targets the cold-start black screen
and delayed inputs. Work is tracked in [#8](https://github.com/aeharding/open-connect/issues/8)
and [#54](https://github.com/aeharding/open-connect/issues/54). Baseline live
socket, firewall, IPv6, and TLS qualification (AP/`eth1` measurements and
remaining hotspot-client gates) is recorded in
[CMU network exposure](network-exposure.md)
([#58](https://github.com/aeharding/open-connect/issues/58)).

## Wireless latency and stability tuning

Live `wl12xx` debugfs and RTT measurements on `74.00.324A NA` identified three
fixable wireless latency sources and one hardware limit on the 2.4 GHz
`wl1285q` (HT20, 1×1, 72.2 Mbps MCS 7) AP:

1. **802.11 Power Save beacon wakeup ceiling:** Stock `ap_profiles.xml` uses
   `beacon_int=100` (102.4 ms), producing variable 50–124 ms spikes when an idle
   iPhone wakes for input. Lowering `beacon_int` to `40` (40.96 ms, with
   `dtim_period=1`) cuts the idle wakeup ceiling roughly 2.5×. Removing
   `[SMPS-STATIC][GF]` stops advertising unsupported Greenfield/SMPS
   capabilities in `ht_capab`, setting `wpa_pairwise=4` enforces CCMP, and
   raising `logger_*_level` from `2` to `4` raises the configured `hostapd`
   syslog/stdout severity threshold.
2. **Radio priority, ELP timeout, and native WMM isolation:** Loading
   `wl12xx.ko ap_ch_is_dominant=1` gives the CarPlay AP radio priority, and
   raising `/sys/kernel/debug/ieee80211/phy*/wl12xx/elp_timeout` from `20 ms`
   to `1000 ms` at the end of composed `start_wifi.sh` right before
   `touch /var/run/start_wifi_ready` (checking `/proc/self/mounts`, mounting
   `debugfs` transiently via `/bin/busybox mount -i -n` only if absent, polling
   briefly up to `1.0 s` if `wl1271_debugfs_init()` is still racing, and
   unmounting via `/bin/busybox umount -n` with `-l` fallback so
   `/proc/self/mounts` stays clean) prevents
   the WL128x radio from entering ELP micro-sleeps between active video frames
   without overriding AirPlay's native
   `SocketSetQoS` `IP_TOS` markings (`0x80` = `DSCP 0x20`/CS4 -> `AC_VI` for
   H.264 video, `0xc0` = `DSCP 0x30`/CS6 -> `AC_VO` for TimeSync/audio, `0x02`
   = `DSCP 0x00`/CS0 + `ECT(0)` -> `AC_BE` for control/HID). Earlier blanket
   `DSCP EF` (`AC_VO`) mangling on `wlan0` was removed after microsecond TX+RX
   drag traces showed it starved `AC_VI` video A-MPDUs and inflated `40–70 ms`
   frame stutters ~3×.
3. **TCP buffering, one-shot quick-ACK flush, and service scheduling:** Setting
   `tcp_low_latency=1`, bounding `tcp_rmem` to `4096 262144 1048576` (down from
   stock 17–40 MiB), raising default `tcp_wmem` to `4096 65536 770048`,
   enabling thin-stream recovery (`tcp_slow_start_after_idle=0`,
   `tcp_thin_dupack=1`, `tcp_thin_linear_timeouts=1`), disabling TCP
   route-metrics caching (`tcp_no_metrics_save=1`), routing `wl12xx` SDIO
   `IRQ 55` (`mmc0`), `IRQ 38` (`imx-ipuv3`), and `IRQ 44` (`VPU_CODEC_IRQ`) to
   `CPU1` (`/proc/irq/{55,38,44}/smp_affinity=2`, co-locating Wi-Fi SDIO and
   hardware video decode/display interrupts on the same core as
   `carplayd`/`aap_service` and cutting cross-CPU rescheduling IPIs), evicting
   `Opera` from `CPU1` (`affinity_mask="0x02"`) to `CPU0` (`"0x01"`) whenever
   wireless projection is enabled so its 154 Hz timer loop no longer preempts
   CarPlay/AA video or Wi-Fi threads, performing a one-shot `TCP_QUICKACK` flush
   (`1` then `0`) after completed `carplayd` CoreUtils reads (`SocketReadData`,
   `SocketTransportRead`, `NetSocket_ReadInternal`) inside `carplay-touch.so`
   (flushing trailing odd-segment delayed ACKs immediately against iOS's Tail
   Loss Probe while restoring `pingpong=1` so bulk multi-segment video frames
   keep 1:2 ACK decimation over half-duplex 2.4 GHz Wi-Fi instead of 1:1 ACK
   flooding), tracking lock-free video frame-pacing counters
   (`vf`, `vf25`, `vf40`, `vf70`, `vf150`, `vfgap`, `vpmax` via
   `ScreenStreamProcessData`), and setting `sched_priority="-15"` on `carplayd`
   and `jciCARPLAY` reduce queuing jitter, micro-stutters, and spurious
   retransmissions.

**Observed hardware limit:** TI `wl1285q` firmware supports only 3 simultaneous
RX Block-Ack (`BA_RX`) sessions across all associated stations. Keeping a
second idle iPhone associated to the CarPlay AP can occupy 2 slots and starve
the active phone's video `TID 04` session.

Scope and delivery split by feature:

- **Shared AP, CPU/IRQ, and TCP sysctl tuning** (`ap_profiles.xml`,
  `start_wifi.sh`, `Opera` `affinity_mask="0x01"` in `sm-profile.awk`, and
  `wireless.sh`'s `tune_wireless()` helper) runs whenever Wireless CarPlay
  (`wireless=1`) is enabled, or when Wireless Android Auto is enabled with the
  Android Auto service active (`aa-wireless=1` and `service.android-auto != 0`).
  Factory-WCP units with both toggles off (`wireless=0`, `aa-wireless=0`) keep
  stock `Opera` affinity and skip `tune_wireless()`.
  When `wireless=1`, a `prepare_devmgr` failure exits before `tune_wireless()`
  runs (`status=fail_open reason=devmgr_fail`); when `wireless=0` and
  `aa-wireless=1`, `prepare_devmgr` fails open and still runs `tune_wireless()`.
- **CarPlay process tuning** (`carplay-touch.so` and `sched_priority="-15"` on
  `carplayd` and `jciCARPLAY`) applies when `wireless=1` or **Enhanced CarPlay**
  (`carplay-enhanced=1`, including wired CarPlay) is enabled. Wireless Android
  Auto (`aa-wireless=1` with `service.android-auto != 0`) instead wraps
  `aap_service` with `aa-tcp.so` and sets `sched_priority="-15"` on
  `aap_service` and `jciAAPA` (see [Wireless Android Auto](wireless-android-auto.md)).
- **Composed file delivery:** `/jci/nms/ap_profiles.xml` and
  `/jci/scripts/start_wifi.sh` are composed and SHA-256-verified at install time
  into `/tmp/mnt/data_persist/open-connect/composed/<pkg>/` (`oc-compose.c`,
  refusing install on unexpected stock inputs). At boot, `boot-select` verifies
  the composed digests and creates 0 KiB symlinks in `/tmp/open-connect/feature/`,
  and `wireless.sh`'s `bind_composed()` (ordered ahead of `start_wifi` in
  Service Manager) bind-mounts directly from
  `/tmp/mnt/data_persist/open-connect/composed/<pkg>/` while preserving a
  0-byte bind-mount alias of the stock rootfs inode in `/tmp/open-connect-orig/`.
  If a runtime bind-mount fails, that file stays on stock and `wireless.sh`
  records `status=degraded reason=bind_fail`.

## Firmware source

Analysis used Mazda's hosted
[`cmu150_NA_74.00.324A_update.up`](https://s3.amazonaws.com/tsd.mazdausa.com/MAZDA_CONNECT/cmu150_NA_74.00.324A_update.up):
1,003,179,676 bytes, SHA-256:

```text
ffd04e2c8cfaf77388aacde0f9c1cddc17cb6b7f02d7caa2fe6ad39c0f40e787
```

The downloaded hash matches its `x-amz-meta-sha256` response metadata.
The initial package-analysis trial extracted files without executing firmware
scripts or upgrading a CMU. The later replacement-unit upgrade and owner-key
access have a [separate record](../reverse-engineering.md#owner-key-access-after-the-replacements-v74-upgrade).
The package identity is not an upgrade recipe or proof of applicability to every
unit.

Key anchors: EEM `GetBoardType` at `0xee8c`, configuration writers at
`0xf3c8` and `0xfd2c`; `/etc/devmgr_config_master.xml`;
MMUI `ServiceInit`; `netmgmtApp.js` modes and selection handler.
Private hashes, service diff and slices are indexed in
`runs/firmware74-research/boundary-result.json`.

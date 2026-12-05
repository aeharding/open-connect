# Settings

Change your preferences directly in Mazda’s menus. Choices save automatically; use [Apply changes](apply-changes.md) to restart Mazda Connect when you’re ready.

<dl class="oc-spec">
  <div>
    <dt>Menu</dt>
    <dd><span class="oc-nav-path" data-walkthrough="open-connect">Settings → System → Open Connect</span></dd>
  </div>
  <div>
    <dt>Default</dt>
    <dd>—</dd>
  </div>
  <div>
    <dt>Impact</dt>
    <dd>Varies by setting</dd>
  </div>
  <div>
    <dt>Applies</dt>
    <dd>Per setting</dd>
  </div>
</dl>

<figure class="oc-screen">
  <div class="oc-screen-frame"><img src="assets/guide/setting-touchscreen.png" alt="Open Connect settings showing Touchscreen set to Always enabled, Startup disclaimer set to Skip, Startup optimizations off, Apple CarPlay, and Android Auto." width="800" height="480"></div>
  <figcaption>Open Connect settings with fresh-install defaults.</figcaption>
</figure>

## Notes

- **Defaults & updates:** Fresh installs start with the defaults below; updates keep your saved choices. Changes take effect after [Apply changes](apply-changes.md) or on the next full Mazda Connect startup.
- **Status:** Development prerelease for **74.00.324A NA**, **74.00.324A EU**, and **74.00.333A ADR** (bench-tested on NA; offline and emulator-verified on EU and ADR; real-car testing pending).

<span id="change-a-preference"></span>

## Choose a setting

Open Connect sits just above **About** in Mazda’s System menu:

1. [**Touchscreen**](touchscreen.md) — <span class="oc-default oc-default--on">Always enabled</span> by default; also offers **Factory behavior**, **Always disabled**, and **Always enabled (menus & nav)** (**Unrestricted**).
2. [**Startup disclaimer**](disclaimer.md) — <span class="oc-default oc-default--on">Skip</span> by default (skips startup and CarPlay / Android Auto prompts); **Show** restores them.
3. [**Startup optimizations**](startup-optimizations.md) — <span class="oc-default oc-default--off">Off</span> by default; reduces background logging and stops unused services (Aha, Stitcher, TV, [DVD](dvd.md), and DAB on NA; DAB stays on for EU and ADR).
4. **Apple CarPlay**:
    - [Wireless CarPlay](wireless-carplay.md) — <span class="oc-default oc-default--off">Off</span> (unless factory enabled).
    - [USB phone projection](prefer-wireless.md) — <span class="oc-default oc-default--off">Wired</span> (**Wired priority**, shared with **Android Auto**); choose **Prefer wireless** (**Wireless**) or **Wireless only** to keep USB charge-only for phones while allowing USB drives.
    - [Show CarPlay on connection](carplay-on-connection.md) — <span class="oc-default oc-default--off">Factory</span> (**Factory behavior**); choose **Automatically show** (**Auto**).
    - [Enhanced CarPlay](enhanced-carplay.md) — <span class="oc-default oc-default--on">On</span>; smooth drag, pinch-to-zoom, lower CPU use, and higher priority over wired and wireless CarPlay.
    - [High-resolution CarPlay](high-resolution-carplay.md) — <span class="oc-default oc-default--off">Off</span>; renders CarPlay at `1024×608`, hardware-scaled to `800×480`.
    - [HUD navigation](hud-navigation.md) — <span class="oc-default oc-default--off">Off</span> (shared with **Android Auto**); sends turn-by-turn directions to Mazda’s Active Driving Display (HUD).
5. **Android Auto** *(sub-options disabled while Android Auto is off)*:
    - [Android Auto](android-auto.md) — <span class="oc-default oc-default--on">On</span>.
    - [Wireless Android Auto](android-auto.md#wireless-android-auto) — <span class="oc-default oc-default--off">Off</span>; connects over Mazda’s built-in Bluetooth and Wi-Fi.
    - [USB phone projection](prefer-wireless.md) — <span class="oc-default oc-default--off">Wired</span> (**Wired priority**, shared with **Apple CarPlay**).
    - [Touchscreen](android-auto.md#android-auto-touchscreen) — <span class="oc-default oc-default--on">On</span>; enables multi-touch inside Android Auto.
    - [Display density](android-auto.md#display-density) — <span class="oc-default oc-default--off">Factory</span> (**Factory (160 DPI)**); choose **Compact (120 DPI)** (`120 DPI`) or **Extra compact (110 DPI)** (`110 DPI`) to fit more UI on screen at native `800×480`.
    - [HUD navigation](hud-navigation.md) — <span class="oc-default oc-default--off">Off</span> (shared with **Apple CarPlay**).
6. **Audio sources**:
    - [Source order](source-order.md) — <span class="oc-default oc-default--off">Factory</span> (**Factory order**); choose **Phone & media first** (**Phone first**).
    - [Pandora](pandora.md) — <span class="oc-default oc-default--on">On</span>.
    - [SiriusXM](siriusxm.md) — <span class="oc-default oc-default--on">On</span>.
7. [**Commander Dial**](commander-dial.md) — <span class="oc-default oc-default--off">Both Off</span> (**Wrap-around menus & lists** and **Faster hold-scroll**).
8. [**Backup & restore**](backup-restore.md) — export or import `open-connect.prefs` on a FAT32 USB drive.
9. [**Developer options**](developer-options.md) — <span class="oc-default oc-default--off">UART/SSH Off</span>; import an SSH key or [export diagnostic logs](developer-options.md#diagnostic-logs).
10. [**Apply changes**](apply-changes.md) — restart Mazda Connect to activate pending choices.
11. [**Uninstall**](uninstall.md) — restore your saved pre-install configuration.
12. [**About**](about.md) — check the installed Open Connect version.

## Impact at a glance

Cold-boot bench measurements on **74.00.324A NA** compare Stock (**Show**) against installed Open Connect (**Skip**); primary defaults and **Startup optimizations** cohorts are `n=3`, while isolated toggles are a separate `n=1` sweep. Settings added later do not have separate cold-boot rows yet. Do not add differences across rows; combined setups need their own measurements.

| Setting / configuration | Main screen vs Stock | Available RAM proxy vs Stock | Boot CPU vs Stock | Trade-off / notes |
| --- | --- | --- | --- | --- |
| Open Connect defaults (`Base=0`, Skip, `n=3`) | ~4.3 s earlier (vs Stock Show) | +0.6 MiB | +0.7 pp | Uses 396 KiB own tmpfs vs none on Stock; does not establish zero overhead. |
| [Touchscreen](touchscreen.md) | Not measured separately | Not measured separately | Not measured separately | **Always disabled** adds +4 KiB tmpfs and +8 KiB input-service memory (PSS) vs matched **Always enabled** (+28 KiB vs post-install boot; separate bench check); physical panels untested. |
| [Startup disclaimer Skip](disclaimer.md) | Included in defaults above | Not isolated | Not isolated | Restoring **Show** returns Mazda’s warnings. |
| [Startup optimizations on](startup-optimizations.md) (`Base=1`, `n=3`) | ~7.7 s earlier (~3.4 s vs defaults) | +21.2 MiB (−17.8 MiB AnonPages) | −4.8 pp | Stops unused services (500 KiB own tmpfs); ~20 s Navigation delay only when Open Connect’s Wireless CarPlay override is also on. |
| [Wireless CarPlay on](wireless-carplay.md) (`n=1`) | ~5.1 s earlier (~0.8 s vs defaults) | ~0 MiB (+0.1 observed) | +2.2 pp (+3.4 pp settled) | iPhone connected; requires compatible hardware and pairing. |
| [Show CarPlay on connection](carplay-on-connection.md) | Not measured separately | Not measured separately | Not measured separately | CarPlay may replace your current screen when your phone connects. |
| [Android Auto off](android-auto.md) (`n=1`) | ~4.7 s earlier (~0.4 s vs defaults) | +4.6 MiB | +0.9 pp | Built-in Android Auto becomes unavailable. |
| [Pandora off](pandora.md) (`n=1`) | ~3.9 s earlier (0.4 s later vs defaults) | +1.9 MiB | +2.4 pp | Hides Mazda’s Pandora; CarPlay and Bluetooth audio still work. |
| [SiriusXM off](siriusxm.md) (`n=1`) | ~5.5 s earlier (~1.2 s vs defaults) | +7.4 MiB | −0.6 pp | Satellite radio and SiriusXM data become unavailable. |
| Max-off combined preset (`n=1`) | **29.0 s** (~10.9 s earlier vs Stock 39.9 s) | **+36.7 MiB** | **−4.3 pp** | Startup optimizations on; Android Auto, Pandora, SiriusXM, and Wireless off. |
| [Developer options](developer-options.md) | Not measured separately | Not measured separately | Not measured separately | Direct access; enabling SSH can start a background daemon. |

“Available RAM proxy” is `MemFree + Buffers + Cached + SReclaimable − Shmem`, distinct from raw `MemFree`, `AnonPages`, and `Committed_AS` (Linux 3.0.35 has no kernel `MemAvailable`; this proxy is not guaranteed allocatable RAM). Small `n=1` differences may reflect normal run variation. See [Performance evidence](performance.md) for methods, full cohorts, and limits.

## Apply changes

Select [**Apply changes**](apply-changes.md) above **Uninstall**, confirm **Restart**, and **keep the car on** until Mazda Connect restarts — no USB drive or computer needed. **restart needed** means a choice is saved but not active yet; you can change several settings and apply them together, or wait for the next full startup (a quick ignition off/on may resume the same session).

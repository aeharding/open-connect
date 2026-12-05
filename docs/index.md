# Mazda Open Connect

<p class="oc-intro">Make your Mazda infotainment screen faster, more capable, and customizable.</p>

Plug-and-play USB install.

[Quick start](usb-installer.md){ .md-button .md-button--primary }
[Browse settings →](settings.md)
{ .oc-actions }

<p class="oc-availability">Development prerelease supporting Mazda Connect <strong>74.00.324 NA N</strong> (NA), <strong>74.00.324 EU N</strong> (EU), and <strong>74.00.333 4A N</strong> (ADR / Australia, NZ, Asia-Pacific). Live bench checks cover NA; EU and ADR are verified via offline firmware and emulator checks. Real-car testing is still pending, and startup speed varies by setting.</p>

<figure class="oc-screen oc-screen--lead">
  <div class="oc-screen-frame"><img src="assets/guide/setting-touchscreen.png" alt="Open Connect settings showing Touchscreen set to Always enabled, Startup disclaimer set to Skip, Startup optimizations off, Apple CarPlay, and Android Auto." width="800" height="480"></div>
  <figcaption><span class="oc-nav-path" data-walkthrough="open-connect">Settings → System → Open Connect</span></figcaption>
</figure>

## Features

- **[Touchscreen](touchscreen.md)**: keep touch working while moving, unlock speed-restricted menus and navigation, use Mazda’s default lockout, or choose **Always disabled** for ghost-touch panels.
- **[Startup disclaimer](disclaimer.md)**: skip Mazda’s startup warning and auto-accept CarPlay / Android Auto connection prompts.
- **[Startup optimizations](startup-optimizations.md)**: reduce background logging and stop unused services (Aha, Stitcher, TV, [DVD](dvd.md), and DAB on NA; DAB stays on for EU and ADR).
- **Apple CarPlay**: [Wireless CarPlay](wireless-carplay.md), [USB phone projection](prefer-wireless.md), [Show CarPlay on connection](carplay-on-connection.md), [Enhanced CarPlay](enhanced-carplay.md), [High-resolution CarPlay](high-resolution-carplay.md), and [HUD navigation](hud-navigation.md).
- **Android Auto**: [Android Auto](android-auto.md), [Wireless Android Auto](android-auto.md#wireless-android-auto), [USB phone projection](prefer-wireless.md), [Touchscreen](android-auto.md#android-auto-touchscreen), [Display density](android-auto.md#display-density), and [HUD navigation](hud-navigation.md).
- **Audio sources**: [Source order](source-order.md) and built-in [Pandora](pandora.md) and [SiriusXM](siriusxm.md) toggles.
- **[Commander Dial](commander-dial.md)**: wrap-around menus & lists and faster hold-scroll.
- **[Backup & restore](backup-restore.md)**: export, import, or preset your preferences on a USB drive.
- **[Developer options](developer-options.md)**: UART, SSH, public-key import, and [diagnostic log export](developer-options.md#diagnostic-logs).
- **[Apply changes](apply-changes.md)**: restart Mazda Connect to activate pending choices.
- **[Uninstall](uninstall.md)**: restore your saved pre-install configuration.
- **[About](about.md)**: check the installed Open Connect version.

## Supported cars

Open Connect works on first-generation **Mazda Connect / MZD Connect** (commander knob); second-generation Mazda Connect is not supported. Typical North American model years:

| Model | Typical model years (NA reference) |
| --- | --- |
| Mazda3 | 2014–2018 |
| Mazda6 | 2016–2021 |
| MX-5 Miata | 2016–2023 (ND1/ND2; 2024+ uses second-generation Mazda Connect) |
| CX-3 | 2016–2021 (later in some markets) |
| CX-5 | 2016–2020 (2021+ US uses 10.25-inch second-generation Mazda Connect) |
| CX-9 | 2016–2020 (2021+ US uses 10.25-inch second-generation Mazda Connect) |

Other first-generation regions (Europe, Australia/New Zealand, Asia-Pacific) and sister models (Mazda2, Toyota Yaris iA / Scion iA) are also supported on an exact version below. Check **<span class="oc-nav-path" data-walkthrough="version-info">Settings → System → About → Version Information</span>** ([Quick start](usb-installer.md#1-check-your-firmware-version)) rather than guessing by model year — **OS Version** must match:

- **74.00.324 NA N** (North America — `74.00.324A NA`)
- **74.00.324 EU N** (Europe — `74.00.324A EU`)
- **74.00.333 4A N** (ADR / Australia, New Zealand, Asia-Pacific — `74.00.333A ADR`)

Other versions and regions are refused safely without modifying the head unit.

<span id="building-open-connect"></span>

## Open source

Open Connect is built by contributors under AGPL-3.0-or-later. Code, issues, and discussions live on [GitHub](https://github.com/aeharding/open-connect); start with [Development](development.md) to contribute.

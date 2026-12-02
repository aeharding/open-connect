# Mazda Open Connect

<p class="oc-intro">Make your Mazda infotainment screen faster, more capable, and customizable.</p>

Plug-and-play USB install.

[Quick start](usb-installer.md){ .md-button .md-button--primary }
[Browse settings →](settings.md)
{ .oc-actions }

<p class="oc-availability">Development prerelease supporting Mazda Connect <strong>74.00.324 NA N</strong> (NA), <strong>74.00.324 EU N</strong> (EU), and <strong>74.00.333 4A N</strong> (ADR / Australia, NZ, Asia-Pacific). Live bench checks cover NA; EU and ADR are verified via offline firmware checks and ARMv7 QEMU end-to-end tests. Real-car qualification remains pending, and startup speed varies by setting.</p>

<figure class="oc-screen oc-screen--lead">
  <div class="oc-screen-frame"><img src="assets/guide/setting-touchscreen.png" alt="Open Connect settings showing Touchscreen set to Always enabled, Startup disclaimer set to Skip, Startup optimizations off, Apple CarPlay, and Android Auto." width="800" height="480"></div>
  <figcaption><span class="oc-nav-path" data-walkthrough="open-connect">Settings → System → Open Connect</span></figcaption>
</figure>

## Features

- **[Touchscreen](touchscreen.md)**: keep touch enabled while moving, unlock speed-restricted menus and navigation, use Mazda’s default lockout, or choose **Always disabled** (see [Touchscreen](touchscreen.md) for current bench coverage and limits).
- **[Startup disclaimer](disclaimer.md)**: skip Mazda’s startup warning and auto-accept CarPlay / Android Auto connection prompts.
- **[Startup optimizations](startup-optimizations.md)**: reduce background logging and stop unused services (including Aha, Stitcher, TV, and [DVD](dvd.md); DAB digital radio is preserved on EU and ADR units and disabled on NA).
- **Apple CarPlay**: [Wireless CarPlay](wireless-carplay.md), [Prefer wireless over USB](prefer-wireless.md), [Show CarPlay on connection](carplay-on-connection.md), [Enhanced CarPlay](enhanced-carplay.md), [High-resolution CarPlay](high-resolution-carplay.md), and [HUD navigation](hud-navigation.md).
- **Android Auto**: [Android Auto](android-auto.md), [Wireless Android Auto](android-auto.md#wireless-android-auto) (with native Applications &amp; Devices menus), [Prefer wireless over USB](prefer-wireless.md), [Touchscreen](android-auto.md#android-auto-touchscreen), and [HUD navigation](hud-navigation.md).
- **Audio sources**: [Source order](source-order.md) and built-in [Pandora](pandora.md) and [SiriusXM](siriusxm.md) toggles.
- **[Commander Dial](commander-dial.md)**: wrap-around menus & lists and faster hold-scroll.
- **[Backup & restore](backup-restore.md)**: export, import, or preset your Open Connect preferences via USB.
- **[Developer options](developer-options.md)**: UART, SSH, public-key import, and [diagnostic log export](developer-options.md#diagnostic-logs) (plus passive 12-hour USB diagnostic logging).
- **[Apply changes](apply-changes.md)**: restart Mazda Connect to activate saved choices.
- **[Uninstall](uninstall.md)**: restore your saved pre-install configuration.
- **[About](about.md)**: check the installed Open Connect version.

## Supported cars

Open Connect is for first-generation **Mazda Connect / MZD Connect** (commander knob). Second-generation Mazda Connect is not supported. Typical model years vary slightly by market; in North America, first-generation Mazda Connect shipped on equipped trims in these years:

| Model | Typical model years (NA reference) |
| --- | --- |
| Mazda3 | 2014–2018 |
| Mazda6 | 2016–2021 |
| MX-5 Miata | 2016–2023 (ND1/ND2; 2024+ uses second-generation Mazda Connect) |
| CX-3 | 2016–2021 (later in some markets) |
| CX-5 | 2016–2020 (2021+ US uses 10.25-inch second-generation Mazda Connect) |
| CX-9 | 2016–2020 (2021+ US uses 10.25-inch second-generation Mazda Connect) |

Other first-generation Mazda Connect markets (Europe, Australia/New Zealand, Asia-Pacific) and sister models (Mazda2, Toyota Yaris iA / Scion iA) are supported when running an exact supported firmware version below.

Model year and trim alone aren’t enough. Check **<span class="oc-nav-path" data-walkthrough="version-info">Settings → System → About → Version Information</span>** (see [Quick start](usb-installer.md#1-check-your-firmware-version)). **OS Version** must read one of these exact supported versions:

- **74.00.324 NA N** (North America — `74.00.324A NA`)
- **74.00.324 EU N** (Europe — `74.00.324A EU`)
- **74.00.333 4A N** (ADR / Australia, New Zealand, Asia-Pacific — `74.00.333A ADR`)

Other versions and regions are refused safely without modifying the head unit.

<span id="building-open-connect"></span>

## Open source

Open Connect is built by contributors and licensed under AGPL-3.0-or-later. Code, issues and discussions live on [GitHub](https://github.com/aeharding/open-connect). Start with [Development](development.md) to contribute.

# Quick start

Install Open Connect from a USB drive. Afterward, change settings or uninstall right from Mazda Settings.

Development prerelease for exact Mazda Connect firmware versions **74.00.324 NA N**, **74.00.324 EU N**, and **74.00.333 4A N** (bench-tested on NA; offline and emulator-verified on EU and ADR; real-car testing pending).

## 1. Check your firmware version

Open **<span class="oc-nav-path" data-walkthrough="version-info">Mazda Settings → System → About → Version Information</span>**.

<figure class="oc-screen">
  <div class="oc-screen-frame"><img src="assets/guide/version-info.png" alt="Mazda Version Information: OS Version 74.00.324 NA N, Music Database Version 00.12.003 and Fail-Safe Version 74.00.324." width="800" height="480"></div>
  <figcaption>Example Version Information screen on a North American unit (OS Version: 74.00.324 NA N).</figcaption>
</figure>

**OS Version** must match one of these exact supported versions:

| Region | Required OS Version | Firmware ID |
| --- | --- | --- |
| North America (`NA`) | **74.00.324 NA N** | `74.00.324A` (`cmu150_NA`) |
| Europe (`EU`) | **74.00.324 EU N** | `74.00.324A` (`cmu150_EU`) |
| ADR (Australia, NZ, Asia-Pacific / `4A`) | **74.00.333 4A N** | `74.00.333A` (`cmu150_ADR`) |

Other versions and regions are refused safely without changing system storage. Check this screen rather than guessing by model year (this guide does not cover Mazda firmware upgrades).

<span id="1-prepare-the-usb-drive"></span>

## 2. Prepare a USB drive

1. Download the latest USB ZIP from [Releases](https://github.com/aeharding/open-connect/releases) and extract it. It unpacks to a folder named `open-connect-<version>-usb`.
2. Format a USB drive as **FAT32**.
3. Open `open-connect-<version>-usb`, **select all three items inside** (the `.up` trigger file, `jci-autoupdate`, and the `open-connect` folder), and copy them directly to the **root** of the USB drive — do not copy the outer folder itself.
4. Optional: copy an `open-connect.prefs` file to the root of the drive to pre-configure a fresh install (see [Fresh-install preset](backup-restore.md#fresh-install-preset)).
5. Safely eject the USB drive.

<figure class="oc-diagram">
  <img src="assets/guide/copy-to-usb.svg" alt="Open the extracted open-connect-version-usb folder, select all three items inside (the .up file, jci-autoupdate, and the open-connect folder), and copy them directly to the top-level root of your FAT32 USB drive." width="800" height="320">
  <figcaption>Select the three items inside the extracted folder and copy them directly to the root of the FAT32 USB drive.</figcaption>
</figure>

<span id="2-choose-install"></span>

## 3. Install

Wait for **Mazda Connect’s main screen**, then insert the drive and choose **Install**.

<figure class="oc-screen">
  <div class="oc-screen-frame"><img src="assets/guide/install.png" alt="Install Open Connect? Version 0.3.0-dev.17, with Cancel and Install buttons." width="800" height="480"></div>
  <figcaption>The install prompt (captured on dev.17).</figcaption>
</figure>

**Leave the USB drive connected and keep the car on** during installation and the automatic restart.

<figure class="oc-screen">
  <div class="oc-screen-frame"><img src="assets/guide/installing.png" alt="Installing Open Connect with a progress meter and instructions to keep the USB connected and the car on." width="800" height="480"></div>
  <figcaption>Wait while installation finishes and Mazda Connect restarts.</figcaption>
</figure>

<span id="3-finish"></span>

## 4. Finish

Wait for **Open Connect installed**, remove the USB drive, and choose **Done** or **Open settings**.

<figure class="oc-screen">
  <div class="oc-screen-frame"><img src="assets/guide/complete.png" alt="Open Connect installed, version 0.3.0-dev.17, with Done and Open settings buttons." width="800" height="480"></div>
  <figcaption>Open Connect stays installed after you remove the drive.</figcaption>
</figure>

[Choose your settings](settings.md) · [Remove Open Connect](uninstall.md)

<span id="updating-an-existing-installation"></span>

## Updates

Insert any compatible USB drive (not necessarily the original stick) on Mazda Connect’s main screen, check **From** and **To**, and choose **Update** (matching versions show **Reinstall**). Saved preferences are kept. **Keep the drive connected and the car on** until completion appears after restart.

<span id="existing-modifications"></span>

## Other modifications

Remove conflicting modifications first (including older wireless CarPlay tweaks). If system files don’t match stock for your region, Open Connect stops instead of overwriting them. If old tweaks can’t be removed cleanly, reinstall your exact supported firmware (**74.00.324 NA N**, **74.00.324 EU N**, or **74.00.333 4A N**) first.

<span id="no-prompt"></span>

## Troubleshooting

Verify your firmware version, **FAT32** format, and that the three items (`*.up`, `jci-autoupdate`, and `open-connect`) sit directly at the root of the drive rather than inside `open-connect-<version>-usb`. Wait for Mazda Connect’s main screen, then reinsert the drive.

If installation, update, or removal fails, Open Connect writes `open-connect-error.log` at the root of the USB drive (no keys or personal data). For runtime issues after installation, see [Diagnostic logs](developer-options.md#diagnostic-logs). Attach that file when you [report an issue](https://github.com/aeharding/open-connect/issues) along with your OS Version, bundle version, and the on-screen message.

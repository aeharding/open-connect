# Backup & restore

Save your Open Connect settings to a USB drive so you can restore them later or pre-configure a fresh installation.

<dl class="oc-spec">
  <div>
    <dt>Menu</dt>
    <dd><span class="oc-nav-path" data-walkthrough="backup-restore">Open Connect → Backup &amp; restore</span></dd>
  </div>
  <div>
    <dt>Default</dt>
    <dd>—</dd>
  </div>
  <div>
    <dt>Impact</dt>
    <dd>On demand</dd>
  </div>
  <div>
    <dt>Applies</dt>
    <dd>Import: next full startup</dd>
  </div>
</dl>

<figure class="oc-screen">
  <div class="oc-screen-frame"><img src="assets/guide/setting-backup-restore.png" alt="Backup and restore submenu showing Export preferences highlighted above Import preferences." width="800" height="480"></div>
  <figcaption>Backup &amp; restore submenu showing Export preferences and Import preferences.</figcaption>
</figure>

## Notes

- **USB drive:** Preferences save as a plain-text file named `open-connect.prefs` at the root of a single **FAT32** USB drive. Insert only one USB drive while exporting or importing.
- <span id="diagnostic-logs"></span>**Safety:** `open-connect.prefs` stores normal feature toggles only — it never exports or imports [Developer options](developer-options.md) (UART, SSH, or SSH keys). For diagnostic logs, see [Developer options — Diagnostic logs](developer-options.md#diagnostic-logs).
- **Applies & status:** Imported choices apply after [Apply changes](apply-changes.md) or on the next full startup. Verified on **74.00.324A NA** bench hardware; **74.00.324A EU**, **74.00.333A ADR**, and fresh-install presets are offline and emulator-verified; real-car testing remains pending.

## Export preferences

1. Insert a single **FAT32** USB drive.
2. Open **<span class="oc-nav-path" data-walkthrough="backup-restore">Settings → System → Open Connect → Backup &amp; restore</span>**.
3. Select **Export preferences** and confirm **Export**.

Open Connect writes `open-connect.prefs` to the root of the drive, replacing any existing copy.

## Import preferences

1. Place `open-connect.prefs` at the root of a single **FAT32** USB drive and insert it.
2. Open **<span class="oc-nav-path" data-walkthrough="backup-restore">Settings → System → Open Connect → Backup &amp; restore</span>**.
3. Select **Import preferences**, confirm **Import**, then restart via [Apply changes](apply-changes.md) (or wait for the next full startup).

If the file matches your current settings, nothing changes and no restart is needed. On units with factory wireless CarPlay enabled, a file requesting Open Connect’s Wireless CarPlay override is refused rather than overriding factory wireless.

## Fresh-install preset

To apply your choices automatically during a **fresh installation**:

1. Prepare an installer USB drive as described in [Quick start](usb-installer.md#2-prepare-a-usb-drive).
2. Copy `open-connect.prefs` to the **root** of that same USB drive (next to `jci-autoupdate` and `open-connect`).
3. Install Open Connect normally.

Open Connect validates the file before changing system storage. Updates and reinstalls ignore `open-connect.prefs` and keep your existing settings.

## File format (`OCPREFS1`)

`open-connect.prefs` is plain text (up to 1023 bytes). Line 1 must be `OCPREFS1`, followed by at least one `key=value` line. Blank lines and `#` comments are allowed; duplicate keys, unknown keys, or invalid values are refused safely with no changes made.

```ini
OCPREFS1
# Optional comments start with #
aa-density=0
aa-touch=1
aa-wireless=0
base=0
carplay-autoshow=0
carplay-enhanced=1
carplay-hd=0
hold-scroll=0
hud-nav=0
menu-loop=0
prefer-wireless=0
service.android-auto=1
service.pandora=1
service.siriusxm=1
source-order=0
touch=1
warning=1
wireless=0
```

| Key | Values | Setting |
| --- | --- | --- |
| `aa-density` | `0`–`2` | [Android Auto display density](android-auto.md#display-density) (`0` Factory 160 DPI, `1` Compact 120 DPI, `2` Extra compact 110 DPI) |
| `aa-touch` | `0`, `1` | [Android Auto touchscreen](android-auto.md#android-auto-touchscreen) (`0` Off, `1` On) |
| `aa-wireless` | `0`, `1` | [Wireless Android Auto](android-auto.md#wireless-android-auto) (`0` Off, `1` On) |
| `base` | `0`, `1` | [Startup optimizations](startup-optimizations.md) (`0` Off, `1` On) |
| `carplay-autoshow` | `0`, `1` | [Show CarPlay on connection](carplay-on-connection.md) (`0` Factory, `1` Auto) |
| `carplay-enhanced` | `0`, `1` | [Enhanced CarPlay](enhanced-carplay.md) (`0` Off, `1` On) |
| `carplay-hd` | `0`, `1` | [High-resolution CarPlay](high-resolution-carplay.md) (`0` Off, `1` On / `1024×608`) |
| `hold-scroll` | `0`, `1` | [Commander Dial — Faster hold-scroll](commander-dial.md#faster-hold-scroll) (`0` Off, `1` On) |
| `hud-nav` | `0`, `1` | [HUD navigation](hud-navigation.md) (`0` Off, `1` On) |
| `menu-loop` | `0`, `1` | [Commander Dial — Wrap-around menus & lists](commander-dial.md#wrap-around-menus-lists) (`0` Off, `1` On) |
| `prefer-wireless` | `0`–`2` | [USB phone projection](prefer-wireless.md) (`0` Wired priority, `1` Prefer wireless, `2` Wireless only) |
| `service.android-auto` | `0`, `1` | [Android Auto](android-auto.md) (`0` Off, `1` On) |
| `service.pandora` | `0`, `1` | [Pandora](pandora.md) (`0` Off, `1` On) |
| `service.siriusxm` | `0`, `1` | [SiriusXM](siriusxm.md) (`0` Off, `1` On) |
| `source-order` | `0`, `1` | [Source order](source-order.md) (`0` Factory order, `1` Phone & media first) |
| `touch` | `0`–`3` | [Touchscreen](touchscreen.md) (`0` Factory, `1` Always enabled, `2` Always disabled, `3` Always enabled (menus & nav)) |
| `warning` | `0`, `1` | [Startup disclaimer](disclaimer.md) (`0` Show, `1` Skip) |
| `wireless` | `0`, `1` | [Wireless CarPlay](wireless-carplay.md) (`0` Off, `1` On; refused if factory wireless is enabled) |

Omitted keys keep their default on a fresh install or their current value on import.

[Back to Settings](settings.md)

# Backup & restore

Export your Open Connect preferences to a plain-text file on a USB drive, restore them later, or include them on an installer USB drive as a fresh-install preset.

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
    <dd>Import applies next full startup</dd>
  </div>
</dl>

## Notes

<p>Preferences are stored in a plain-text file named <code>open-connect.prefs</code> at the root of a single FAT32 USB drive. Insert only one USB drive while exporting or importing.</p>

<p>For safety, <code>open-connect.prefs</code> only includes normal Open Connect feature toggles — it never exports or imports Developer options (UART, SSH, or SSH public keys). Choices imported in Settings apply on the <strong>next full Mazda Connect startup</strong> (use <a href="apply-changes.md">Apply changes</a> to restart right away). Settings export and import were verified on live v74 bench hardware for <strong>0.3.0-dev.27</strong> (<strong>74.00.324A NA</strong>); fresh-install preset loading relies on offline host and ARMv7 QEMU tests, and real-car qualification remains pending.</p>

## Export preferences

1. Insert a single **FAT32** USB drive.
2. Open **<span class="oc-nav-path" data-walkthrough="backup-restore">Settings → System → Open Connect → Backup &amp; restore</span>**.
3. Select **Export preferences** and confirm **Export**.

Open Connect writes `open-connect.prefs` at the root of the USB drive (replacing any existing `open-connect.prefs`).

## Diagnostic logs

### Export on demand

1. Insert a single **FAT32** USB drive.
2. Open **Settings → System → Open Connect → Developer options**.
3. Select **Export diagnostic log** and confirm **Export**.

Open Connect writes the latest snapshot to `open-connect-diagnostics.txt` at the root of the USB drive and archives it into `open-connect-logs/` without needing an `open-connect-log` sentinel file.

### Automatic USB diagnostic logs

To capture real-car diagnostic snapshots without enabling SSH or navigating Settings before turning off the car:

1. Create an empty plain file named **`open-connect-log`** at the root of any **FAT32** USB drive.
2. Plug that USB drive into the car (you can leave it connected across drives).

While a single FAT32 USB drive carrying `open-connect-log` is mounted, Open Connect automatically captures bounded, sanitized snapshots (`OCDIAG1`, up to 128 KiB each). The latest snapshot is always written to `open-connect-diagnostics.txt` at the root, and rolling history is stored in `open-connect-logs/` as a 720-slot ring (`diag-000.txt` through `diag-719.txt` tracked by `index.txt`, holding ~12 hours at 60 s intervals) plus a pinned `open-connect-logs/boot.txt` for the latest boot:

- **On boot or USB plug-in** (`reason=boot`) — runs on both normal boots and stock fallback boots (`budget=0`), so fallback causes are still captured even when Open Connect Settings is not loaded, and updates `open-connect-logs/boot.txt`.
- **Every ~60 seconds while driving** (`reason=periodic`, `ACC_Sense=1`) — captures live CarPlay, Wi-Fi, TCP, CPU, and log state during a drive.
- **On ignition off** (`reason=acc_off`, `ACC_Sense: 1 → 0`) — captures one final snapshot before power-down.
- **From an installer USB drive** (`reason=usb`) — captures once when inserting an installer drive that also contains `open-connect-log`.

Each snapshot remounts a read-only USB drive `rw` only for the brief atomic write and `fsync`, then immediately restores `ro`. Without `open-connect-log`, no diagnostic probes or USB writes run.

Snapshots include Open Connect version/config/sanitized boot-budget status (`phase`, `budget`, `acc_off`, `last_boot`, `notice`), `ACC_Sense`, NVRAM state, startup timings, staged `carplay.xml`, runtime HUD & CarPlay touch-latency telemetry (`hud-cp.diag`, `hud-aa.diag`, `touch-cp.diag`), load/thermal/memory/mount/process & top-CPU counters, input devices, network & `wlan0` info/station/DSCP/RTT stats, and filtered tails of `dmesg` and `/var/log/running_log/log`. Session tokens, transaction nonces, and SSH keys are never read; colon- and hyphen-separated MAC addresses are redacted; and syslog/`dmesg` lines matching common serial/credential/PII patterns are dropped. Because kernel and Mazda logs can still contain unexpected device strings, inspect `open-connect-diagnostics.txt` and `open-connect-logs/` before sharing them publicly.

## Import preferences

1. Place `open-connect.prefs` at the root of a single **FAT32** USB drive and insert it.
2. Open **<span class="oc-nav-path" data-walkthrough="backup-restore">Settings → System → Open Connect → Backup &amp; restore</span>**.
3. Select **Import preferences** and confirm **Import**.
4. Use [Apply changes](apply-changes.md) to restart Mazda Connect, or let the imported choices take effect on the next full startup.

If the file matches your already saved settings, Open Connect leaves your installation unchanged and no restart is needed. On units with factory wireless CarPlay enabled, a file requesting Open Connect’s Wireless CarPlay override is rejected instead of overriding factory wireless.

## Fresh-install preset

To apply your preferred settings automatically during a **fresh installation**:

1. Prepare an installer USB drive as described in [Quick start](usb-installer.md#2-prepare-a-usb-drive).
2. Copy your `open-connect.prefs` file to the **root** of that same USB drive (next to `jci-autoupdate` and the `open-connect` folder).
3. Install Open Connect normally.

Open Connect validates `open-connect.prefs` before changing system storage and applies those choices to the initial installation. Updates and reinstalls ignore `open-connect.prefs` and keep your currently saved settings.

## File format (`OCPREFS1`)

`open-connect.prefs` is plain text (up to 1023 bytes). Line 1 must be `OCPREFS1`, and the file must contain at least one `key=value` line. Blank lines and `#` comments are allowed; duplicate keys, keys not listed below, or invalid values cause import or fresh install to refuse the file without making changes.

```ini
OCPREFS1
# Optional comments start with #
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

| Key | Allowed values | Meaning |
| --- | --- | --- |
| `aa-touch` | `0`, `1` | [Android Auto touchscreen](android-auto.md#android-auto-touchscreen) (`0` Off, `1` On; capacitive single- and multi-touch input inside Android Auto) |
| `aa-wireless` | `0`, `1` | [Wireless Android Auto](android-auto.md#wireless-android-auto) (`0` Off, `1` On; Wireless Android Auto over built-in Bluetooth/Wi-Fi) |
| `base` | `0`, `1` | [Startup optimizations](startup-optimizations.md) (`0` Off, `1` On) |
| `carplay-autoshow` | `0`, `1` | [Show CarPlay on connection](carplay-on-connection.md) (`0` Factory, `1` Auto) |
| `carplay-enhanced` | `0`, `1` | Enhanced CarPlay (`0` Off, `1` On; direct touch drag, pinch-to-zoom, and CarPlay CPU/priority fix) |
| `carplay-hd` | `0`, `1` | High-resolution CarPlay (`0` Off / `800×480`, `1` On / `1024×608` hardware-scaled) |
| `hold-scroll` | `0`, `1` | [Commander Dial — Faster hold-scroll](commander-dial.md#faster-hold-scroll) |
| `hud-nav` | `0`, `1` | [HUD navigation](android-auto.md#hud-navigation) (`0` Off, `1` On; forwards CarPlay and Android Auto turn-by-turn directions to Mazda’s Active Driving Display) |
| `menu-loop` | `0`, `1` | [Commander Dial — Wrap-around menus & lists](commander-dial.md#wrap-around-menus-lists) |
| `prefer-wireless` | `0`, `1` | [Prefer wireless over USB](settings.md#change-a-preference) (`0` Off, `1` On; keeps USB charge-only for paired Wireless CarPlay iPhones and Android phones while wireless is enabled) |
| `service.android-auto` | `0`, `1` | [Android Auto](android-auto.md) (`0` Off, `1` On) |
| `service.pandora` | `0`, `1` | [Pandora](pandora.md) (`0` Off, `1` On) |
| `service.siriusxm` | `0`, `1` | [SiriusXM](siriusxm.md) (`0` Off, `1` On) |
| `source-order` | `0`, `1` | [Source order](source-order.md) (`0` Factory order, `1` Phone & media first) |
| `touch` | `0`, `1`, `2`, `3` | [Touchscreen](touchscreen.md) (`0` Factory, `1` Always enabled, `2` Always disabled, `3` Always enabled (menus & nav)) |
| `warning` | `0`, `1` | [Startup disclaimer](disclaimer.md) (`0` Show, `1` Skip) |
| `wireless` | `0`, `1` | [Wireless CarPlay](wireless-carplay.md) (`0` Off, `1` On; refused if factory wireless is enabled) |

Any omitted key (as long as at least one valid `key=value` entry is present) keeps its default value on a fresh install or its current saved value during **Import preferences**.

[Back to Settings](settings.md)

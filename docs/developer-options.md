# Developer options

Enable direct UART or SSH access to the head unit, or export sanitized diagnostic logs to USB. None of these options are needed for normal use.

<dl class="oc-spec">
  <div>
    <dt>Menu</dt>
    <dd><span class="oc-nav-path" data-walkthrough="developer-options">Open Connect → Developer options</span></dd>
  </div>
  <div>
    <dt>Default</dt>
    <dd><span class="oc-default oc-default--off">UART/SSH Off</span></dd>
  </div>
  <div>
    <dt>Impact</dt>
    <dd>Enabled: unmeasured</dd>
  </div>
  <div>
    <dt>Applies</dt>
    <dd>UART/SSH: next full startup; export: immediate</dd>
  </div>
</dl>

<figure class="oc-screen">
  <div class="oc-screen-frame"><img src="assets/guide/setting-developer-options.png" alt="Developer options submenu showing UART highlighted and off, SSH greyed out until a key is imported, Import public key, and Export diagnostic log." width="800" height="480"></div>
  <figcaption>Developer options submenu showing UART, SSH (disabled until a public key is imported), Import public key, and Export diagnostic log.</figcaption>
</figure>

## Notes

- **Defaults & impact:** Both UART and SSH are <span class="oc-default oc-default--off">Off</span> by default, with no SSH key imported. Enabling SSH can start a background daemon; neither toggle is measured separately, and unknown cost is not zero cost ([Performance evidence](performance.md)).
- **Applies & status:** UART and SSH save automatically and apply via [Apply changes](apply-changes.md) or the next full startup; log export runs immediately. Supported on **74.00.324A NA**, **74.00.324A EU**, and **74.00.333A ADR** (bench-tested on NA; offline and emulator-verified on EU and ADR; real-car testing pending).
- **Manual changes warning:** Undo any manual changes you make to head-unit storage before installing, updating, or uninstalling Open Connect — otherwise maintenance stops rather than overwriting unexpected files. If you cannot restore stock files cleanly, reinstall your exact supported firmware (**74.00.324 NA N**, **74.00.324 EU N**, or **74.00.333 4A N**) first.

## UART

Requires a wired serial connection to the rear of the CMU (intended for developers and troubleshooting). Enables a **passwordless root shell** on the serial port (`115200` baud, `8N1`, no flow control). Turning it off restores Mazda’s authenticated serial login without changing passwords or diagnostic output.

Connect a **3.3 V TTL USB-to-UART adapter** to blue connector 2 (leave VCC and handshake lines disconnected; see [pin maps](bench-setup.md#pin-maps) and [UART cables](bench-setup.md#cables)):

- **2S (CMU TX) → adapter RX**
- **2T (CMU RX) → adapter TX**
- **2C, 2D, or 2L (CMU GND) → adapter GND**

<figure class="oc-screen">
  <div class="oc-screen-frame"><img src="assets/guide/uart-console.png" alt="Enable UART confirmation explaining passwordless root access and that changes apply after restart." width="800" height="480" loading="lazy"></div>
  <figcaption>Enabling UART explicitly confirms passwordless root serial access.</figcaption>
</figure>

## SSH

Authorizes your imported public key on Mazda’s built-in SSH server (port **36000**, user `cmu`) without touching pre-existing keys. Turning SSH off removes that authorization on the next full startup.

SSH requires a network path via a supported **USB-to-Ethernet adapter** (it does not configure Wi-Fi; see [network cables](bench-setup.md#cables)). When enabled, Open Connect performs a bounded background DHCP retry on `eth1` if the USB-Ethernet link comes up after Mazda’s initial boot check, keeping Mazda’s `192.168.42.1` fallback if no DHCP server responds.

### Import a public key

Mazda’s SSH server supports **ECDSA** and **RSA (2048-bit or larger)** keys (not Ed25519). ECDSA works cleanly with modern SSH clients:

```sh
ssh-keygen -t ecdsa -b 256 -f ~/.ssh/open-connect
```

1. Keep the private key (`~/.ssh/open-connect`) on your computer.
2. Copy **only** `~/.ssh/open-connect.pub` to the root of a single **FAT32** USB drive and rename it to **`open-connect.pub`**.
3. Insert only that drive, select **Import public key**, and confirm **Import**.
4. Verify all 16 MD5 fingerprint pairs shown on screen against your computer:

```sh
ssh-keygen -E md5 -l -f ~/.ssh/open-connect.pub
```

<figure class="oc-screen">
  <div class="oc-screen-frame"><img src="assets/guide/ssh-key-imported.png" alt="Public key imported confirmation showing the complete MD5 fingerprint across two lines." width="800" height="480" loading="lazy"></div>
  <figcaption>Compare the complete MD5 fingerprint with your local public key before connecting.</figcaption>
</figure>

After enabling **SSH** and restarting, connect with:

```sh
ssh -p 36000 -i ~/.ssh/open-connect cmu@CMU_ADDRESS
```

Importing a new key replaces only the previously imported Open Connect key; private keys, key options, and multi-key files are rejected.

## Diagnostic logs

### Export diagnostic log (on demand)

1. Insert a single **FAT32** USB drive.
2. Open **Settings → System → Open Connect → Developer options**, select **Export diagnostic log**, and confirm **Export**.

Open Connect writes the latest snapshot to `open-connect-diagnostics.txt` at the root of the drive and appends it to `open-connect-logs/` (no `open-connect-log` trigger file needed).

### Automatic 12-hour USB diagnostic logging

To capture snapshots passively across drives without enabling SSH or opening Settings:

1. Create an empty file named **`open-connect-log`** at the root of a **FAT32** USB drive.
2. Leave that single USB drive plugged into the car.

While mounted, Open Connect writes sanitized `OCDIAG1` snapshots (up to 128 KiB each) to `open-connect-diagnostics.txt` and maintains a **720-slot ring** in `open-connect-logs/` (`diag-000.txt`–`diag-719.txt` tracked by `index.txt`, ~12 hours at 60 s intervals) plus a pinned `open-connect-logs/boot.txt` for the latest boot:

- **On boot or USB plug-in** (`reason=boot`) — runs on normal and stock-fallback boots (`budget=0`) and updates `boot.txt`.
- **Every ~60 seconds while driving** (`reason=periodic`, `ACC_Sense=1`) — records live CarPlay, Wi-Fi, network, input, CPU, and log state.
- **Quick "Mark moment" shortcut** (`reason=mark`) — hold the Commander **Back** button alone for **2.5 seconds** (no other key pressed, so combos like **Back + Nav + Mute** are unaffected) to capture an immediate snapshot, update `open-connect-diagnostics.txt`, and pin `open-connect-logs/manual-NNN.txt` so it survives ring rotation (20-second cooldown; armed only while the `open-connect-log` USB drive is mounted).
- **On ignition off** (`reason=acc_off`) — captures one final snapshot before power-down.
- **On installer USB insertion** (`reason=usb`) — captures once when an installer drive also contains `open-connect-log`.

Each write briefly remounts a read-only USB drive `rw` for an atomic write and `fsync`, then restores `ro`. Without `open-connect-log`, no background logging or USB writes run.

Snapshots capture version/config/boot-budget state, `ACC_Sense`, NVRAM state, startup timings, staged `carplay.xml`, HUD and touch-latency telemetry, system load/thermal/memory/mount/process counters, input devices, network/`wlan0` stats, and filtered `dmesg` and Mazda syslog tails. Session tokens, nonces, and SSH keys are never read; MAC addresses and Wi-Fi SSIDs are redacted; and lines matching common serial/credential/PII patterns are dropped. Inspect `open-connect-diagnostics.txt` and `open-connect-logs/` before sharing publicly, as system logs can still contain unexpected device strings.

## Uninstall and recovery

Normal [Uninstall](uninstall.md) restores your pre-install login and SSH configuration and removes imported keys. USB maintenance remains independent of developer access.

[Back to Settings](settings.md)

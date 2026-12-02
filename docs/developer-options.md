# Developer options

Use direct SSH or UART access to the head unit or export sanitized diagnostic logs to USB. None of these are needed for normal installation, settings or removal.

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

<p>Both UART and SSH are <span class="oc-default oc-default--off">Off</span> by default, with no Open Connect public key imported. Turning SSH on can start an SSH daemon; neither toggle has an isolated startup or memory benchmark (see <a href="performance.md">Performance evidence</a>).</p>

<p>UART enables a passwordless root serial shell; SSH authorizes your imported public key. Choices save automatically and apply on the <strong>next full Mazda Connect startup</strong> (use <a href="apply-changes.md">Apply changes</a> to restart right away). Supported on <strong>74.00.324A NA</strong>, <strong>74.00.324A EU</strong>, and <strong>74.00.333A ADR</strong> (live bench checks cover NA; EU and ADR are verified via offline firmware checks and ARMv7 QEMU; real-car qualification remains pending).</p>

Restore any changes you make to head-unit storage before installing, upgrading or uninstalling Open Connect. Leaving storage modified can cause maintenance to stop rather than overwrite unexpected files. If you cannot return it cleanly to stock, reinstall your region’s exact supported Mazda firmware (**74.00.324 NA N**, **74.00.324 EU N**, or **74.00.333 4A N**) first.

## UART

Requires physical access to the back of the infotainment unit (a wired serial connection to the rear harness connector) — intended for developers and troubleshooting, not normal use.

Enables **passwordless root shell access** over the CMU’s physical serial port (`115200` baud, `8N1`, no flow control). Turning it off restores Mazda’s original authenticated serial login without changing passwords or suppressing diagnostic output.

Connect a **3.3 V TTL USB-to-UART adapter** to the CMU’s blue connector 2:

- **2S (CMU TX) → adapter RX**
- **2T (CMU RX) → adapter TX**
- **2C, 2D, or 2L (CMU GND) → adapter GND**
- Leave the adapter’s VCC and handshake lines disconnected.

See [Wire a bench — pin maps](bench-setup.md#pin-maps) and [UART cables](bench-setup.md#cables) for full diagrams.

<figure class="oc-screen">
  <div class="oc-screen-frame"><img src="assets/guide/uart-console.png" alt="Enable UART confirmation explaining passwordless root access and that changes apply after restart." width="800" height="480" loading="lazy"></div>
  <figcaption>Enabling UART explicitly confirms passwordless root serial access.</figcaption>
</figure>

## SSH

Authorizes your imported public key on Mazda’s built-in SSH server (port **36000**, account `cmu`) while leaving any pre-existing SSH keys untouched. Turning SSH off removes Open Connect’s key authorization on the next full restart.

SSH requires a network path to the CMU — enabling it does not configure Wi-Fi. Plug a supported **USB-to-Ethernet adapter** into one of the car’s USB ports on the same network as your computer (see [network cables](bench-setup.md#cables)). When **SSH** is enabled, Open Connect also performs a bounded background DHCP retry on `eth1` if Mazda’s initial boot DHCP attempt finishes before your USB-Ethernet link is ready (preserving Mazda’s fallback `192.168.42.1` address if no DHCP server responds).

### Import a public key

Mazda’s SSH server supports **ECDSA** and **RSA (2048-bit or larger)** keys — it does not support Ed25519. ECDSA avoids legacy RSA signature options on modern SSH clients:

```sh
ssh-keygen -t ecdsa -b 256 -f ~/.ssh/open-connect
```

1. Keep the private key (`~/.ssh/open-connect`) on your computer.
2. Copy **only** `~/.ssh/open-connect.pub` to the root of a single FAT32 USB drive and rename it to **`open-connect.pub`**.
3. Insert only that USB drive, select **Import public key**, and confirm **Import**.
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
2. Open **Settings → System → Open Connect → Developer options**.
3. Select **Export diagnostic log** and confirm **Export**.

Open Connect writes the latest snapshot to `open-connect-diagnostics.txt` at the root of the USB drive and appends it to `open-connect-logs/` without needing an `open-connect-log` trigger file.

### Automatic 12-hour USB diagnostic logging

To capture real-car diagnostic snapshots passively across drives without enabling SSH or navigating Settings:

1. Create an empty plain file named **`open-connect-log`** at the root of any **FAT32** USB drive.
2. Leave that USB drive plugged into the car.

While a single FAT32 USB drive carrying `open-connect-log` is mounted, Open Connect captures bounded, sanitized snapshots (`OCDIAG1`, up to 128 KiB each). The latest snapshot is always written to `open-connect-diagnostics.txt` at the root, and rolling history is stored in `open-connect-logs/` as a **720-slot ring** (`diag-000.txt` through `diag-719.txt` tracked by `index.txt`, holding ~12 hours at 60 s intervals) plus a pinned `open-connect-logs/boot.txt` for the latest boot:

- **On boot or USB plug-in** (`reason=boot`) — runs on both normal boots and stock fallback boots (`budget=0`), so fallback causes are still captured even when Open Connect Settings is not loaded, and updates `open-connect-logs/boot.txt`.
- **Every ~60 seconds while driving** (`reason=periodic`, `ACC_Sense=1`) — captures live CarPlay, Wi-Fi, TCP, input-device, CPU, and log state during a drive.
- **On ignition off** (`reason=acc_off`, `ACC_Sense: 1 → 0`) — captures one final snapshot before power-down.
- **From an installer USB drive** (`reason=usb`) — captures once when inserting an installer drive that also contains `open-connect-log`.

Each snapshot remounts a read-only USB drive `rw` only for the brief atomic write and `fsync`, then immediately restores `ro`. Without `open-connect-log`, no background diagnostic probes or USB writes run.

Snapshots include Open Connect version/config/sanitized boot-budget status (`phase`, `budget`, `acc_off`, `last_boot`, `notice`), `ACC_Sense`, NVRAM state, startup timings, staged `carplay.xml`, runtime HUD & CarPlay touch-latency telemetry (`hud-cp.diag`, `hud-aa.diag`, `touch-cp.diag`), load/thermal/memory/mount/process & top-CPU counters, input devices, network & `wlan0` info/station/DSCP/RTT stats, and filtered tails of `dmesg` and `/var/log/running_log/log`. Session tokens, transaction nonces, and SSH keys are never read; MAC addresses and Wi-Fi SSIDs are redacted; and syslog/`dmesg` lines matching common serial/credential/PII patterns are dropped. Because kernel and Mazda logs can still contain unexpected device strings, inspect `open-connect-diagnostics.txt` and `open-connect-logs/` before sharing them publicly.

## Uninstall and recovery

Normal [Uninstall](uninstall.md) restores your saved login and SSH configuration and removes imported keys along with the rest of Open Connect. USB maintenance always stays independent of developer access.

[Back to Settings](settings.md)

# Uninstall

Remove Open Connect directly from Mazda Settings and restore your pre-install setup — no USB drive or computer needed.

<dl class="oc-spec">
  <div>
    <dt>Menu</dt>
    <dd><span class="oc-nav-path" data-walkthrough="uninstall">Open Connect</span></dd>
  </div>
  <div>
    <dt>Default</dt>
    <dd>—</dd>
  </div>
  <div>
    <dt>Impact</dt>
    <dd>Restores pre-install</dd>
  </div>
  <div>
    <dt>Applies</dt>
    <dd>Auto restart</dd>
  </div>
</dl>

<figure class="oc-screen">
  <div class="oc-screen-frame"><img src="assets/guide/setting-uninstall.png" alt="Uninstall highlighted in the Open Connect menu, between disabled Apply changes and About." width="800" height="480"></div>
  <figcaption>Uninstall highlighted in Open Connect, below Apply changes and above About.</figcaption>
</figure>

## Notes

- **What it removes:** Restores your pre-install setup, removes Open Connect and its backups, and restarts Mazda Connect automatically. Radio presets, phone pairings, and normal Mazda settings stay intact.
- **Mazda Factory Reset:** Running Mazda's **Restore All Factory Settings** clears Mazda user data and resets all Open Connect preferences (optional features and Developer options off) while keeping Open Connect installed so **Settings → Open Connect** and **Uninstall** continue to work on the next boot. Use **Uninstall** here to remove Open Connect completely.
- **Safety:** **Keep the car on** until the restart finishes. If another modification altered files Open Connect must restore, removal stops safely — save the on-screen message for an [issue report](https://github.com/aeharding/open-connect/issues).
- **Status:** Development prerelease for **74.00.324A NA**, **74.00.324A EU**, and **74.00.333A ADR** (bench-tested on NA; offline and emulator-verified on EU and ADR; real-car testing pending).

## Remove from Settings

Select **Uninstall**, confirm **Uninstall**, and **keep the car on** while Mazda Connect restarts.

<figure class="oc-screen">
  <div class="oc-screen-frame"><img src="assets/guide/restarting.png" alt="Restarting Mazda Connect with a progress meter and Do not turn off the car." width="800" height="480"></div>
  <figcaption>Leave power on until the restart finishes (dev.17 capture).</figcaption>
</figure>

<span id="remove-it-using-usb"></span>

## Remove using USB

If Settings is unavailable, [prepare any compatible USB drive](usb-installer.md) (you don’t need the original stick; use **0.3.0-dev.24+** if Touchscreen is **Always disabled**, or **0.3.0-dev.32+** if Touchscreen is **Always enabled (menus & nav)**). Insert it on Mazda Connect’s main screen, choose **Uninstall**, and **keep the drive connected and the car on** until the restart finishes.

<span id="install-it-again"></span>

## Install again

Insert an installer USB drive and choose **Install** — a fresh installation starts with default settings.

[Back to Settings](settings.md)

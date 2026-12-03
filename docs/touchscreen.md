# Touchscreen

Choose how Mazda Connect responds to touch while parked or driving. The Commander knob and normal controls stay available in every mode.

<dl class="oc-spec">
  <div>
    <dt>Menu</dt>
    <dd><span class="oc-nav-path" data-walkthrough="touchscreen">Open Connect</span></dd>
  </div>
  <div>
    <dt>Default</dt>
    <dd><span class="oc-default oc-default--on">Always enabled</span></dd>
  </div>
  <div>
    <dt>Impact</dt>
    <dd>+4 KiB tmpfs, +8 KiB mem (disabled); timing unmeasured</dd>
  </div>
  <div>
    <dt>Applies</dt>
    <dd>Next full startup</dd>
  </div>
</dl>

<figure class="oc-screen">
  <div class="oc-screen-frame"><img src="assets/guide/touchscreen-choices.png" alt="Touchscreen submenu showing Factory behavior, Always enabled selected, Always disabled, and Always enabled (menus and nav)." width="800" height="480"></div>
  <figcaption>Touchscreen choices with the fresh-install default (Always enabled) selected.</figcaption>
</figure>

<span id="published-v030-dev23-usb"></span>
<span id="upcoming-build-three-choices"></span>
<span id="qualification"></span>

## Notes

- **Applies:** Saves automatically; restart with [Apply changes](apply-changes.md) or wait for the next full startup.
- **Ghost-touch panels:** **Always disabled** turns off touch input while keeping the Commander knob active. To re-enable touch later, use the Commander knob to pick another mode and run [Apply changes](apply-changes.md). On NA bench tests, it adds +4 KiB of temporary runtime storage and +8 KiB of input-service memory (PSS) vs a matched **Always enabled** boot (+28 KiB vs a post-install boot) only while selected; boot timing is unmeasured (see [Performance evidence](performance.md) and [implementation notes](reverse-engineering.md#boot-scoped-touchscreen-disable-on-v74)). If expected input libraries differ during an interrupted switch, Open Connect reverts to your previous choice.
- **Menus & nav while moving:** **Always enabled (menus & nav)** unlocks speed-restricted Mazda Connect menus, keyboards, built-in navigation, and Apple CarPlay lists/keyboards (`LimitedUI`) in memory without modifying navigation or CarPlay files on storage.
- **Status:** Development prerelease for **74.00.324A NA**, **74.00.324A EU**, and **74.00.333A ADR**. Live NA bench tests verified **Always enabled**, **Always disabled**, and Commander-only recovery; **Factory behavior**, **Always enabled (menus & nav)**, and EU/ADR are verified via simulator, offline, and emulator checks. Real-car driving, physical ghost-touch panels, and physical Commander hardware remain pending.

## Options

| Choice | Behavior |
| --- | --- |
| **Factory behavior** | Uses Mazda’s original speed-lock touchscreen setting. |
| **Always enabled** (default) | Keeps touch enabled while moving. |
| **Always disabled** | Blocks touchscreen input while keeping the Commander knob working. |
| **Always enabled (menus & nav)** | Keeps touch enabled while moving and unlocks speed-restricted menus, keyboards, built-in navigation, and Apple CarPlay lists/keyboards (shown as **Unrestricted** in the main list). |

## Upgrading or using older USB drives

Earlier versions called this **Touchscreen While Driving** (**Allow** / **Factory Default**); updates migrate your saved choice automatically. While **Always disabled** is saved, update or uninstall via the in-car **Uninstall** menu or a **0.3.0-dev.24** or newer USB drive. While **Always enabled (menus & nav)** is saved, USB maintenance requires **0.3.0-dev.32** or newer — switch to **Factory behavior** or **Always enabled** first if using an older USB drive.

[Back to Settings](settings.md)

# Enhanced CarPlay

Make Apple CarPlay more responsive with smooth touch dragging, 2-finger pinch-to-zoom, lower CPU use, and higher priority over both wired and wireless CarPlay.

<dl class="oc-spec">
  <div>
    <dt>Menu</dt>
    <dd><span class="oc-nav-path" data-walkthrough="enhanced-carplay">Open Connect → Apple CarPlay</span></dd>
  </div>
  <div>
    <dt>Default</dt>
    <dd><span class="oc-default oc-default--on">On</span></dd>
  </div>
  <div>
    <dt>Impact</dt>
    <dd>Lower CarPlay CPU; boot/RAM unmeasured</dd>
  </div>
  <div>
    <dt>Applies</dt>
    <dd>Next full startup</dd>
  </div>
</dl>

<figure class="oc-screen">
  <div class="oc-screen-frame"><img src="assets/guide/setting-enhanced-carplay.png" alt="Enhanced CarPlay highlighted and enabled in the Apple CarPlay submenu." width="800" height="480"></div>
  <figcaption>Enhanced CarPlay highlighted in Apple CarPlay (fresh-install default: On).</figcaption>
</figure>

## Notes

- **Compatibility:** Enabled by default on fresh installs and works over both **wired USB** and [Wireless CarPlay](wireless-carplay.md). Independent of [High-resolution CarPlay](high-resolution-carplay.md) — you can use either on its own or both together.
- **Applies & status:** Saves automatically; restart with [Apply changes](apply-changes.md) or wait for the next full startup. Direct drag, pinch-to-zoom, and lower CarPlay CPU were verified on **74.00.324A NA** bench tests (boot time and RAM are not measured separately — see [Performance evidence](performance.md)). **74.00.324A EU** and **74.00.333A ADR** share identical CarPlay software (offline and emulator-verified); real-car testing remains pending.

## What it changes

- **Smooth drag and 2-finger pinch-to-zoom:** upgrades CarPlay from tap-only input to native capacitive multi-touch, fixing missed gestures and drag lag.
- **Lower CPU use:** reduces idle background polling while CarPlay runs.
- **Higher priority:** gives CarPlay higher system priority so map panning and audio stay smooth when Mazda Connect is busy.

[Back to Settings](settings.md)

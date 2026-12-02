# High-resolution CarPlay

Render Apple CarPlay at `1024×608` (hardware-scaled to Mazda’s `800×480` screen) for sharper text, icons, and maps over wired and wireless CarPlay.

<dl class="oc-spec">
  <div>
    <dt>Menu</dt>
    <dd><span class="oc-nav-path" data-walkthrough="high-resolution-carplay">Open Connect → Apple CarPlay</span></dd>
  </div>
  <div>
    <dt>Default</dt>
    <dd><span class="oc-default oc-default--off">Off</span></dd>
  </div>
  <div>
    <dt>Impact</dt>
    <dd>Not measured separately</dd>
  </div>
  <div>
    <dt>Applies</dt>
    <dd>Next full startup</dd>
  </div>
</dl>

<figure class="oc-screen">
  <div class="oc-screen-frame"><img src="assets/guide/setting-high-resolution-carplay.png" alt="High-resolution CarPlay highlighted and off in the Apple CarPlay submenu." width="800" height="480"></div>
  <figcaption>High-resolution CarPlay highlighted in Apple CarPlay (fresh-install default: Off).</figcaption>
</figure>

## Notes

- **Compatibility:** Off by default so fresh installs keep Mazda’s standard `800×480` layout. Works over both **wired USB** and [Wireless CarPlay](wireless-carplay.md), independently of [Enhanced CarPlay](enhanced-carplay.md).
- **Applies & status:** Saves automatically; restart with [Apply changes](apply-changes.md) or wait for the next full startup. Not measured separately ([Performance evidence](performance.md)). Verified on **74.00.324A NA** bench hardware; **74.00.324A EU** and **74.00.333A ADR** share identical CarPlay software (offline and emulator-verified); real-car testing remains pending.

## What to expect

- **Sharper text and maps:** iOS renders CarPlay at `1024×608`, and Mazda’s display hardware scales it cleanly to `800×480`.
- **Control sizing by iOS version:** Newer iOS versions with **Smart Display Zoom** keep buttons and text comfortably sized; on older iOS versions without it, buttons and text may appear smaller.

[Back to Settings](settings.md)

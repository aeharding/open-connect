# Prefer wireless over USB

Keep the car’s USB ports charge-only for paired Wireless CarPlay iPhones and Android phones so plugging in to charge never interrupts Wireless CarPlay or Wireless Android Auto.

<dl class="oc-spec">
  <div>
    <dt>Menu</dt>
    <dd><span class="oc-nav-path" data-walkthrough="prefer-wireless">Open Connect → Apple CarPlay</span> (shared with <a href="android-auto.md">Android Auto</a>)</dd>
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
  <div class="oc-screen-frame"><img src="assets/guide/setting-prefer-wireless.png" alt="Prefer wireless over USB highlighted and off in the Apple CarPlay submenu." width="800" height="480"></div>
  <figcaption>Prefer wireless over USB highlighted in Apple CarPlay (fresh-install default: Off).</figcaption>
</figure>

## Notes

- **Shared setting:** Shown under both **Apple CarPlay** and **Android Auto** — toggling either updates both. Disabled on the **Android Auto** page while Android Auto is off, but still available under **Apple CarPlay**.
- **Applies & status:** Saves automatically; restart with [Apply changes](apply-changes.md) or wait for the next full startup. Not measured separately ([Performance evidence](performance.md)). Bench-tested on **74.00.324A NA**; offline and emulator-verified on **74.00.324A EU** and **74.00.333A ADR**; real-car testing pending.

## How it behaves

When **On** and a wireless mode is active:

- **Paired Wireless CarPlay iPhones:** stay charge-only on USB while [Wireless CarPlay](wireless-carplay.md) is enabled (Open Connect or factory enabled).
- **Guest iPhones:** iPhones not paired for Wireless CarPlay still connect normally over wired USB CarPlay.
- **Android phones:** stay charge-only on USB while [Wireless Android Auto](android-auto.md#wireless-android-auto) is enabled.
- **USB flash drives:** music, installer, preference, and diagnostic drives continue working normally.

When **Off** (default), plugging a phone into the CarPlay/Android Auto USB port switches to wired USB as usual.

[Back to Settings](settings.md)

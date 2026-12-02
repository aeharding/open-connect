# Prefer wireless over USB

Keep the car’s USB ports charge-only for paired Wireless CarPlay iPhones and Android phones so plugging in to charge never interrupts an active wireless session.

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

<p>This is a single shared preference (<code>prefer-wireless</code>) shown under both <strong>Apple CarPlay</strong> and <strong>Android Auto</strong> — toggling it in either submenu updates both. On the <strong>Android Auto</strong> submenu it is disabled while Android Auto itself is turned off, but remains accessible under <strong>Apple CarPlay</strong>.</p>

<p>Choices save automatically and take effect on the <strong>next full Mazda Connect startup</strong>. Use <a href="apply-changes.md">Apply changes</a> to restart right away. Bench checks verified selective USB filtering on <strong>74.00.324A NA</strong>; for <strong>74.00.324A EU</strong> and <strong>74.00.333A ADR</strong>, offline and ARMv7 QEMU checks verify installer composition, Service Manager wiring, regional guards, and lifecycle flows. Real-car and live EU/ADR hardware qualification remain pending.</p>

## How it behaves

When **Prefer wireless over USB** is **On** and a wireless mode is active:

- **Paired Wireless CarPlay iPhones:** when [Wireless CarPlay](wireless-carplay.md) is enabled (either via Open Connect or factory enabled), iPhones already paired for Wireless CarPlay stay charge-only on USB so plugging in never tears down Wireless CarPlay.
- **Unpaired guest iPhones:** iPhones that are **not** paired for Wireless CarPlay still connect normally over wired USB CarPlay.
- **Android phones:** when [Wireless Android Auto](android-auto.md#wireless-android-auto) is enabled, Android phones stay charge-only on USB so plugging in never interrupts Wireless Android Auto.
- **USB flash drives and hubs:** USB storage (music, Open Connect installer drives, preference/diagnostic drives) passes through untouched.

When **Prefer wireless over USB** is **Off** (the default), plugging a phone into the CarPlay/Android Auto USB port switches to a wired USB session as usual.

[Back to Settings](settings.md)

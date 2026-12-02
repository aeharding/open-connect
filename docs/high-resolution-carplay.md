# High-resolution CarPlay

Render Apple CarPlay at `1024×608` (hardware-scaled to Mazda’s `800×480` display) for sharper text, icons, and maps over both wired USB and wireless CarPlay.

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

<p>Off (<span class="oc-default oc-default--off">Off</span>) by default so fresh installations keep Mazda’s stock <code>800×480</code> CarPlay layout. Works on both <strong>wired USB</strong> and <a href="wireless-carplay.md">Wireless CarPlay</a>.</p>

<p>Choices save automatically and take effect on the <strong>next full Mazda Connect startup</strong>. Use <a href="apply-changes.md">Apply changes</a> to restart right away. Live bench checks verified <code>1024×608</code> negotiation and display output on <strong>74.00.324A NA</strong>; <strong>74.00.324A EU</strong> and <strong>74.00.333A ADR</strong> share the exact same CarPlay binaries (verified offline and in ARMv7 QEMU), while real-car and live EU/ADR hardware qualification remain pending.</p>

## What to expect

- **Sharper text and maps:** iOS renders CarPlay at `1024×608`, and Mazda’s display hardware scales the frame cleanly to `800×480`.
- **UI sizing by iOS version:** newer iOS versions with **Smart Display Zoom** keep CarPlay controls comfortably sized at the higher resolution. Older iOS versions without Smart Display Zoom may draw smaller buttons and text.
- **Independent of Enhanced CarPlay:** can be enabled with [Enhanced CarPlay](enhanced-carplay.md) on or off (when **Enhanced CarPlay** is off, Open Connect still stages the patched `blmjcicarplay.so` service binary to apply `1024×608` while leaving enhanced touch and `nice -15` priority off).

## Change the setting

Turn **High-resolution CarPlay** on or off in **Open Connect → Apple CarPlay**, confirm the change, and restart via [Apply changes](apply-changes.md).

[Back to Settings](settings.md)

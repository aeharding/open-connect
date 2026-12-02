# Enhanced CarPlay

Improve Apple CarPlay touch responsiveness, multi-touch support, and service priority over both wired USB and wireless CarPlay.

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

<p>Enabled (<span class="oc-default oc-default--on">On</span>) by default on fresh installations. Works on both <strong>wired USB</strong> and <a href="wireless-carplay.md">Wireless CarPlay</a>.</p>

<p>Choices save automatically and take effect on the <strong>next full Mazda Connect startup</strong>. Use <a href="apply-changes.md">Apply changes</a> to restart right away. Live bench checks verified direct drag, pinch-to-zoom, and lower CPU on <strong>74.00.324A NA</strong>; <strong>74.00.324A EU</strong> and <strong>74.00.333A ADR</strong> share the exact same CarPlay binaries (verified offline and in ARMv7 QEMU), while real-car and live EU/ADR hardware qualification remain pending.</p>

## What it changes

- **Direct touch drag and 2-finger pinch-to-zoom:** switches Mazda’s CarPlay touch configuration from low-fidelity tap-only emulation to native capacitive multi-touch, and fixes stock `carplayd`’s single-finger multi-touch drop and touch-move backlog during drags.
- **Lower CarPlay CPU use:** reduces idle polling overhead in Mazda’s CarPlay service.
- **Higher scheduling priority:** runs Mazda’s CarPlay services at elevated scheduling priority (`nice -15`) so map panning and audio stay smooth alongside background head-unit activity.
- **Independent of Wireless CarPlay:** you can use **Enhanced CarPlay** with wired CarPlay alone or combined with [Wireless CarPlay](wireless-carplay.md) and [High-resolution CarPlay](high-resolution-carplay.md).

## Turning it off

Clear **Enhanced CarPlay** in **Open Connect → Apple CarPlay**, confirm **Disable**, and restart via [Apply changes](apply-changes.md). Mazda’s original CarPlay touch configuration returns on the next full startup. *(If [High-resolution CarPlay](high-resolution-carplay.md) stays on, Open Connect still stages the patched `blmjcicarplay.so` service binary to load the `1024×608` configuration while leaving enhanced touch and `nice -15` priority off.)*

[Back to Settings](settings.md)

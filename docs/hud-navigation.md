# HUD navigation

Forward turn-by-turn navigation directions from both Apple CarPlay and Android Auto to Mazda’s Active Driving Display (HUD) — even without a Mazda Navigation SD card inserted.

<dl class="oc-spec">
  <div>
    <dt>Menu</dt>
    <dd><span class="oc-nav-path" data-walkthrough="hud-navigation">Open Connect → Apple CarPlay</span> (shared with <a href="android-auto.md">Android Auto</a>)</dd>
  </div>
  <div>
    <dt>Default</dt>
    <dd><span class="oc-default oc-default--off">Off</span></dd>
  </div>
  <div>
    <dt>Impact</dt>
    <dd>Negligible (event-driven)</dd>
  </div>
  <div>
    <dt>Applies</dt>
    <dd>Next full startup</dd>
  </div>
</dl>

## Notes

<p>This is a single shared preference (<code>hud-nav</code>) shown under both <strong>Apple CarPlay</strong> and <strong>Android Auto</strong> — toggling it in either submenu updates both. On the <strong>Android Auto</strong> submenu it is disabled while Android Auto itself is turned off, but remains accessible under <strong>Apple CarPlay</strong>.</p>

<p>Choices save automatically and take effect on the <strong>next full Mazda Connect startup</strong>. Use <a href="apply-changes.md">Apply changes</a> to restart right away. Live bench verification on <strong>74.00.324A NA</strong> confirmed end-to-end maneuver forwarding to Mazda’s built-in navigation HUD service for both CarPlay and Android Auto; <strong>74.00.324A EU</strong> and <strong>74.00.333A ADR</strong> share the exact same CarPlay, Android Auto, and navigation binaries (verified offline and in ARMv7 QEMU). On-road GPS route generation and visual inspection on a physical Active Driving Display remain pending real-car qualification.</p>

## What is shown on the HUD

Works over both **wired USB** and **wireless** Apple CarPlay and Android Auto sessions, without requiring a Mazda Navigation SD card:

- **Monochrome blue flip-up HUD:** displays the next turn or roundabout icon, distance, and unit (`ft`, `mi`, `m`, `km`, `yd`).
- **Full-color windshield/flip-up HUD (J78):** additionally displays the upcoming street or guidance name synced with each maneuver.
- **Automatic cleanup:** clears the HUD automatically when route guidance ends, CarPlay or Android Auto closes, or the phone disconnects.

## Turning it off

Clear **HUD navigation** under **Apple CarPlay** or **Android Auto**, confirm **Disable**, and restart via [Apply changes](apply-changes.md). Mazda’s default HUD behavior returns on the next full startup.

[Back to Settings](settings.md)

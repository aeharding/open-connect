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
    <dd>Not measured separately</dd>
  </div>
  <div>
    <dt>Applies</dt>
    <dd>Next full startup</dd>
  </div>
</dl>

<figure class="oc-screen">
  <div class="oc-screen-frame"><img src="assets/guide/setting-hud-navigation.png" alt="HUD navigation highlighted and off at the bottom of the Apple CarPlay submenu." width="800" height="480"></div>
  <figcaption>HUD navigation highlighted in Apple CarPlay (fresh-install default: Off).</figcaption>
</figure>

## Notes

<p>This is a single shared preference (<code>hud-nav</code>) shown under both <strong>Apple CarPlay</strong> and <strong>Android Auto</strong> — toggling it in either submenu updates both. On the <strong>Android Auto</strong> submenu it is disabled while Android Auto itself is turned off, but remains accessible under <strong>Apple CarPlay</strong>.</p>

<p>Choices save automatically and take effect on the <strong>next full Mazda Connect startup</strong>. Use <a href="apply-changes.md">Apply changes</a> to restart right away. Bench verification on <strong>74.00.324A NA</strong> confirmed Android Auto HUD forwarding with a Pixel 7a and CarPlay HUD forwarding via synthetic SysV IPC maneuver frames (<code>0x8058</code>/<code>0x8059</code>) into Mazda’s navigation HUD service (with iAP2 <code>RouteGuidance</code> parsing and <code>NaviCompId=21845</code> gating covered in host tests); for <strong>74.00.324A EU</strong> and <strong>74.00.333A ADR</strong>, offline firmware checks verify pinned CarPlay assets while offline and ARMv7 QEMU tests verify installer composition, Service Manager wiring, regional guards, and lifecycle flows. Live iPhone Apple Maps / Google Maps iAP2 route-guidance negotiation, on-road GPS route generation, visual inspection on a physical Active Driving Display, and live EU/ADR hardware checks remain pending real-car qualification.</p>

## What is shown on the HUD

Works over both **wired USB** and **wireless** Apple CarPlay and Android Auto sessions, without requiring a Mazda Navigation SD card:

- **Monochrome blue flip-up HUD:** displays the next turn or roundabout icon, distance, and unit (`ft`, `mi`, `m`, `km`, `yd`).
- **Full-color windshield/flip-up HUD (J78):** additionally displays the upcoming street or guidance name synced with each maneuver.
- **Automatic cleanup:** clears the HUD automatically when route guidance ends, CarPlay or Android Auto closes, or the phone disconnects.

## Turning it off

Clear **HUD navigation** under **Apple CarPlay** or **Android Auto**, confirm **Disable**, and restart via [Apply changes](apply-changes.md). Mazda’s default HUD behavior returns on the next full startup.

[Back to Settings](settings.md)

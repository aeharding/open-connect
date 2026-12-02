# HUD navigation

Send turn-by-turn directions from Apple CarPlay and Android Auto to Mazda’s Active Driving Display (HUD) — even without a Mazda Navigation SD card.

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

- **Shared setting:** Shown under both **Apple CarPlay** and **Android Auto** — toggling either updates both. Disabled on the **Android Auto** page while Android Auto is off, but still available under **Apple CarPlay**.
- **Applies & status:** Saves automatically; restart with [Apply changes](apply-changes.md) or wait for the next full startup. Not measured separately ([Performance evidence](performance.md)). Bench tests on **74.00.324A NA** verified live Android Auto HUD forwarding and simulated CarPlay turn-by-turn forwarding; **74.00.324A EU** and **74.00.333A ADR** are offline and emulator-verified. Live iPhone routing, on-road GPS guidance, physical HUD inspection, and real-car testing remain pending.

## What is shown on the HUD

Works over wired USB and wireless CarPlay and Android Auto without requiring a Mazda Navigation SD card:

- **Monochrome blue flip-up HUD:** next turn or roundabout icon, distance, and unit (`ft`, `mi`, `m`, `km`, `yd`).
- **Full-color HUD (windshield or flip-up):** also displays the upcoming street or guidance name synced with each turn.
- **Automatic cleanup:** clears the HUD when route guidance ends, CarPlay or Android Auto closes, or your phone disconnects.

[Back to Settings](settings.md)

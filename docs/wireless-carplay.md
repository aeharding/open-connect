# Wireless CarPlay

Connect your iPhone to Apple CarPlay without a USB cable by enabling Mazda’s built-in wireless CarPlay support on compatible hardware.

<dl class="oc-spec">
  <div>
    <dt>Menu</dt>
    <dd><span class="oc-nav-path" data-walkthrough="wireless-carplay">Open Connect → Apple CarPlay</span></dd>
  </div>
  <div>
    <dt>Default</dt>
    <dd><span class="oc-default oc-default--off">Off</span></dd>
  </div>
  <div>
    <dt>Impact</dt>
    <dd>+2.2 pp CPU vs stock</dd>
  </div>
  <div>
    <dt>Applies</dt>
    <dd>Next full startup</dd>
  </div>
</dl>

<figure class="oc-screen">
  <div class="oc-screen-frame"><img src="assets/guide/setting-wireless-carplay.png" alt="Wireless CarPlay highlighted and off in the Apple CarPlay submenu." width="800" height="480"></div>
  <figcaption>Wireless CarPlay highlighted in Apple CarPlay (fresh-install default: Off, unless factory enabled).</figcaption>
</figure>

## Notes

- **Default & compatibility:** <span class="oc-default oc-default--off">Off</span> unless your car already has **factory enabled** wireless CarPlay (those units need no change). Requires compatible Wi-Fi hardware and iPhone pairing; wired CarPlay continues working when off, and Open Connect automatically fixes Mazda’s 90% iPhone USB charge-restart loop.
- **Related options:** Pair with [USB phone projection](prefer-wireless.md) (**Prefer wireless** keeps USB charge-only for paired iPhones while guest iPhones still use wired CarPlay; **Wireless only** blocks all wired phones), [Enhanced CarPlay](enhanced-carplay.md), [High-resolution CarPlay](high-resolution-carplay.md), and [HUD navigation](hud-navigation.md).
- **Navigation timing caveat:** Turning on both [Startup optimizations](startup-optimizations.md) and this override delays Mazda Navigation startup by about **20 s** (factory-enabled units are not affected).
- <span id="testing"></span>**Bench results (NA, `n=1` cold boot with iPhone connected):** About **+2.2 percentage points boot CPU** (+3.4 pp settled) and negligible available-RAM proxy change (~0 MiB, +0.1 observed) vs Stock, with the main screen at 34.8 s (~0.8 s earlier than defaults; small single-trial differences may be run variation; see [Performance evidence](performance.md#stage-2b-isolated-toggle-sweep-n1)).
- **Applies & status:** Saves automatically; restart with [Apply changes](apply-changes.md) or wait for the next full startup. Bench-tested on **74.00.324A NA**; offline and emulator-verified on **74.00.324A EU** and **74.00.333A ADR**. Real-car audio, physical controls, and long-parked reliability remain pending.

<span id="connect-an-iphone"></span>

## Setup

If Wireless CarPlay is already active (factory enabled, or already turned on with no restart pending), skip to step 3.

1. Open **<span class="oc-nav-path" data-walkthrough="wireless-setup">Mazda Settings → System → Open Connect → Apple CarPlay</span>**, turn on **Wireless CarPlay**, and confirm **Enable**.
2. Select [**Apply changes**](apply-changes.md) and confirm **Restart**. **Keep the car on** until Mazda Connect restarts.
3. Open **Mazda Settings → Devices → Wi-Fi** and choose **Apple CarPlay** *(labeled **CarPlay / Android Auto** if [Wireless Android Auto](android-auto.md#wireless-android-auto) is also on)*.

    <figure class="oc-screen">
      <div class="oc-screen-frame"><img src="assets/guide/wireless-mode.png" alt="Mazda Wi-Fi mode list with Off and Apple CarPlay options." width="800" height="480" loading="lazy"></div>
      <figcaption>Step 3: select Apple CarPlay (or CarPlay / Android Auto) in Mazda’s Wi-Fi settings (dev.8 capture).</figcaption>
    </figure>

4. Turn on Wi-Fi and Bluetooth on your iPhone, pair it with Mazda Connect over Bluetooth, and accept the wireless CarPlay prompt if shown.
5. Open **Mazda Settings → Devices → Apple CarPlay**, select your iPhone, and choose **Connect**.

If **Connect** stays greyed out for a previously paired iPhone, remove that phone’s pairing and pair it again. On NA units, Mazda’s Wi-Fi menu lists **Off** and **Apple CarPlay** (or **CarPlay / Android Auto**); EU and ADR units may list additional regional Wi-Fi modes that are not needed here.

<span id="disable-or-remove"></span>

## Turning it off

Clear **Wireless CarPlay**, confirm **Disable**, and restart to restore your unit’s original wireless availability. Saved phone pairings and Wi-Fi settings stay intact.

[Wireless technical notes](cmu/wireless-carplay.md) · [Back to Settings](settings.md)

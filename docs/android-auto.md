# Android Auto

Control Mazda’s built-in Android Auto support, plus wireless connection, touchscreen input, display density, and HUD directions.

<dl class="oc-spec">
  <div>
    <dt>Menu</dt>
    <dd><span class="oc-nav-path" data-walkthrough="android-auto">Open Connect → Android Auto</span></dd>
  </div>
  <div>
    <dt>Default</dt>
    <dd><span class="oc-default oc-default--on">On</span></dd>
  </div>
  <div>
    <dt>Impact (off vs stock)</dt>
    <dd>+4.6 MiB avail proxy</dd>
  </div>
  <div>
    <dt>Applies</dt>
    <dd>Next full startup</dd>
  </div>
</dl>

<figure class="oc-screen">
  <div class="oc-screen-frame"><img src="assets/guide/setting-android-auto.png" alt="Android Auto submenu showing Android Auto highlighted and on, Wireless Android Auto off, Prefer wireless over USB off, Touchscreen on, and HUD navigation off." width="800" height="480"></div>
  <figcaption>Android Auto submenu showing fresh-install defaults (Android Auto and Touchscreen On; Wireless Android Auto, Prefer wireless over USB, and HUD navigation Off).</figcaption>
</figure>

## Notes

- **Turning it off:** Disables built-in Android Auto and greys out the sub-options on this page. Apple CarPlay, Bluetooth audio, USB music, and audio CDs still work, and this setting is independent of [Wireless CarPlay](wireless-carplay.md) and [Show CarPlay on connection](carplay-on-connection.md).
- **Bench results (NA, `n=1` cold boot with Android Auto off):** **+4.6 MiB available RAM proxy** vs Stock (+4.0 MiB vs defaults), main screen at 35.2 s (0.4 s earlier than defaults), and +0.9 pp boot CPU vs Stock (small single-trial differences may be run variation; see [Performance evidence](performance.md#stage-2b-isolated-toggle-sweep-n1)).
- **Applies & status:** Saves automatically; restart with [Apply changes](apply-changes.md) or wait for the next full startup. Live bench tests on **74.00.324A NA** verified wired/wireless projection, multi-touch, and HUD forwarding; **74.00.324A EU** and **74.00.333A ADR** are offline and emulator-verified; real-car testing remains pending.

## Wireless Android Auto

Default **Off**. Connects Android Auto over Mazda’s built-in Bluetooth and Wi-Fi radios with no external dongle.

- Works on its own or alongside [Wireless CarPlay](wireless-carplay.md).
- Wired USB takes precedence by default; set [USB phone projection](prefer-wireless.md) to **Prefer wireless** or **Wireless only** to keep USB charge-only for Android phones.
- Prevents Bluetooth Audio from clashing during wireless sessions (hands-free phone calls stay active, and Bluetooth Audio resumes when you disconnect) and raises Android Auto system priority to match Wireless CarPlay.

### In-car menus

When **Wireless Android Auto** is active, Mazda’s native menus gain CarPlay-style device management:

- **Applications → Android Auto:** stays selectable even with no phone plugged in, showing **Show Android Auto** (when active), paired Bluetooth phones (**Connect** / **Disconnect**, prompting **Switch to Android Auto?** if CarPlay is active), and **Add New Device**.
- **Settings → Devices → Android Auto:** opens the same device list along with Mazda’s stock **Enable Android Auto** toggle.
- **Settings → Devices → Wi-Fi:** relabels **Apple CarPlay** to **CarPlay / Android Auto** (summary **CarPlay / AA**).

### First-time phone setup

1. Turn on **Wireless Android Auto** in **Open Connect → Android Auto** and restart via [Apply changes](apply-changes.md).
2. **Forget and re-pair Bluetooth once** between your Android phone and Mazda Connect so your phone discovers Wireless Android Auto.
3. On your first wireless connection, if Android shows a one-time **Connect to device** prompt for Mazda’s `Mazda-xxxxxx` Wi-Fi network, tap **Connect**. Future drives connect automatically hands-free.

Bench-verified on **74.00.324A NA** (with Wireless CarPlay both on and off) for hands-free setup, automatic Wi-Fi join, 60 fps `800×480` projection with multi-touch, clean disconnect, and automatic reconnect; real-car driving remains pending.

## Android Auto touchscreen

Default **On**. Mazda normally limits Android Auto to the Commander Dial; turning this on enables tap, drag, and pinch-to-zoom whenever Android Auto is on screen.

It follows your [Touchscreen](touchscreen.md) setting (**Factory behavior** locks touch while moving, **Always enabled** and **Always enabled (menus & nav)** keep touch active while driving, and **Always disabled** turns touch off). Turning it off restores Commander-only control after restart.

## Display density

Default **Factory (160 DPI)**. Adjusts the logical display density reported to your Android phone while keeping Mazda’s native `800×480` video stream and physical touch coordinates unchanged:

- **Factory (160 DPI)** (`Factory`) — stock Mazda scaling (stock Mazda XML lists `141`, but omits required `<resolution>` child tags so `aap_service` falls back to `160` DPI).
- **Compact (120 DPI)** (`120 DPI`) — fits more map, sidebar, and Coolwalk content on screen (thinner dock, narrower right sidebar, and on-map zoom/compass controls).
- **Extra compact (110 DPI)** (`110 DPI`) — tightest UI scaling; switches Coolwalk to a full-width top map with a bottom dual-card bar.

Disabled while **Android Auto** is off. Applies after [Apply changes](apply-changes.md) or on the next full startup. Bench-verified on **74.00.324A NA** (with Pixel 7a Wireless Android Auto across `160` / `120` / `110` DPI and 1:1 physical `800×480` touch alignment); real-car driving remains pending.

## HUD navigation

Default **Off** (shared with **Apple CarPlay → HUD navigation**). Forwards turn-by-turn directions from Android Auto and Apple CarPlay to Mazda’s Active Driving Display — see [HUD navigation](hud-navigation.md) for supported HUD types and details. Disabled here while **Android Auto** is off (still accessible under **Apple CarPlay**).

[Back to Settings](settings.md)

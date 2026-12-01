# Android Auto

Control Mazda’s built-in Android Auto support.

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
  <div class="oc-screen-frame"><img src="assets/guide/setting-android-auto.png" alt="Android Auto highlighted and enabled in the CarPlay and Android Auto submenu." width="800" height="480"></div>
  <figcaption>Android Auto highlighted (dev.19).</figcaption>
</figure>

## Notes

<p><strong>Bench results (dev.20, n=1 cold boot with Android Auto off):</strong> <strong>+4.6 MiB available RAM proxy</strong> versus Stock (+4.0 MiB vs Open Connect defaults) and main screen at 35.2 s (0.4 s earlier than defaults; +0.9 pp boot CPU vs Stock; small timing/CPU differences may be run variation). See <a href="performance.md#stage-2b-isolated-toggle-sweep-n1">Performance evidence</a> for memory definitions and single-trial limits.</p>

<p>Turning Android Auto off makes built-in Android Auto unavailable. CarPlay, Bluetooth audio, USB music and audio CDs still work.</p>

<p>Choices save automatically and apply on the <strong>next full Mazda Connect startup</strong>. Use <a href="apply-changes.md">Apply changes</a> to restart right away. Live Android-phone and real-car testing remain unqualified on <strong>0.3.0-dev.27</strong> (<strong>74.00.324A NA</strong>).</p>

## Wireless Android Auto

**Open Connect → Android Auto → Wireless Android Auto** (default **Off**) enables Wireless Android Auto over Mazda’s built-in Bluetooth and Wi-Fi radios without an external dongle.

- Works both **independently** (with [Wireless CarPlay](wireless-carplay.md) off) and **alongside Wireless CarPlay** (both on).
- A **wired USB** Android Auto connection takes precedence over a wireless session by default. Turn on **Prefer wireless over USB** (under **Open Connect → Android Auto** or **Apple CarPlay**) to keep USB charge-only for Android phones so plugging in to charge never interrupts wireless Android Auto or CarPlay.
- Suppresses conflicting Bluetooth Audio (A2DP) reconnects for the active phone while Wireless Android Auto is connected (hands-free HFP calls remain active, and Bluetooth Audio resumes normally when Wireless Android Auto disconnects) and raises Android Auto service scheduling priority (`nice -15`) to match Wireless CarPlay.
- Turning **Android Auto** off disables **Wireless Android Auto**, **Prefer wireless over USB** (on the Android Auto page), **Touchscreen**, and **HUD navigation** as well.

### First-time phone setup

1. Enable **Wireless Android Auto** in **Open Connect → Android Auto**, then restart via [Apply changes](apply-changes.md).
2. **Forget and re-pair Bluetooth once** between your Android phone and Mazda Connect so Android discovers the newly advertised Wireless Android Auto Bluetooth UUID (`4de17a00-52cb-11e6-bdf4-0800200c9a66`).
3. On the first wireless connection, if Android shows a one-time **Connect to device** Wi-Fi approval prompt for Mazda’s `Mazda-xxxxxx` network, tap **Connect**. Subsequent connections start automatically hands-free.

Live bench verification on `74.00.324A NA` (Pixel 7a, both `wireless=0` and `wireless=1`) confirmed hands-free RFCOMM setup, automatic Wi-Fi join, `800×480` 60 fps Android Auto projection with capacitive multi-touch, clean disconnect teardown, and hands-free reconnect. Real-car driving qualification remains pending.

## Android Auto touchscreen

By default, Mazda blocks touchscreen input inside Android Auto and limits control to the Commander Dial. **Open Connect → Android Auto → Touchscreen** (default **On**) enables capacitive single- and multi-touch input (tap, drag, and pinch-to-zoom) inside Android Auto whenever Android Auto is visible on screen.

Android Auto touchscreen reads Mazda’s filtered touch input, so it automatically follows your [Touchscreen](touchscreen.md) setting (for example, **Factory behavior** locks touch at speed, **Always enabled** allows touch while moving, and **Always disabled** keeps the touchscreen off).

Turning **Touchscreen** off restores Mazda’s Commander-only Android Auto behavior after the next full startup. This option is disabled while **Android Auto** itself is turned off.

## HUD navigation

**Open Connect → Apple CarPlay → HUD navigation** or **Android Auto → HUD navigation** (default **Off**, shared preference `hud-nav`) forwards turn-by-turn navigation maneuvers, distances, and street names from both **Apple CarPlay** and **Android Auto** to Mazda’s Active Driving Display (HUD) over Mazda’s built-in `com.jci.vbs.navi` service, over both wired USB and wireless connections — even without a Mazda Navigation SD card inserted.

- **Monochrome blue flip-up HUD:** displays the next turn/roundabout icon, distance, and unit (`ft`, `mi`, `m`, `km`, `yd`).
- **Full-color J78 HUD:** additionally displays the next street/guidance name synced with each maneuver.
- Clears the HUD automatically when navigation ends, CarPlay or Android Auto stops, or the phone disconnects. On the **Android Auto** page, this option is disabled while **Android Auto** itself is turned off (it remains accessible under **Apple CarPlay**).

Live bench verification on `74.00.324A NA` confirmed Android Auto `<navigation>` `ENUM` negotiation and end-to-end `libaap_interface.so` → `aa.so` → `com.jci.vbs.navi` (`9/9` `VBS_OK` replies), as well as CarPlay `NaviSupported=TRUE` and `libdevmgr_interface.so` → `carplay-dialog.so` → `com.jci.vbs.navi` (`9/9` `VBS_OK` replies; subsequent `eDevMgrOpenDevice`/`eDevMgrRegisterProcess` gating refinements are covered in ASan/UBSan host tests). Live on-road GPS route generation and visual inspection on a physical Active Driving Display remain pending real-car qualification.

## Change the setting

Turn **Android Auto** off and confirm **Disable** if you don’t use it. Turn it back on and confirm **Enable** to restore built-in support after a full restart.

This choice is independent of [Wireless CarPlay](wireless-carplay.md) and [Show CarPlay on connection](carplay-on-connection.md).

[Back to Settings](settings.md)

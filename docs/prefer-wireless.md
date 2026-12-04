# USB phone projection

Control how Mazda Connect handles CarPlay and Android Auto phones plugged into the car’s USB ports — from normal wired priority to keeping USB charge-only for paired phones or all phones.

<dl class="oc-spec">
  <div>
    <dt>Menu</dt>
    <dd><span class="oc-nav-path" data-walkthrough="prefer-wireless">Open Connect → Apple CarPlay</span> (shared with <a href="android-auto.md">Android Auto</a>)</dd>
  </div>
  <div>
    <dt>Default</dt>
    <dd><span class="oc-default oc-default--off">Wired priority</span></dd>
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
  <div class="oc-screen-frame"><img src="assets/guide/setting-prefer-wireless.png" alt="USB phone projection highlighted in the Apple CarPlay submenu." width="800" height="480"></div>
  <figcaption>USB phone projection in Apple CarPlay (fresh-install default: Wired priority).</figcaption>
</figure>

## Notes

- **Shared setting:** Shown under both **Apple CarPlay** and **Android Auto** — changing either updates both. Disabled on the **Android Auto** page while Android Auto is off, but still available under **Apple CarPlay**.
- **Applies & status:** Saves automatically; restart with [Apply changes](apply-changes.md) or wait for the next full startup. Not measured separately ([Performance evidence](performance.md)). Bench-tested on **74.00.324A NA**; offline and emulator-verified on **74.00.324A EU** and **74.00.333A ADR**; real-car testing pending.

## Choices

- **Wired priority** *(default, summary: **Wired**)* — plugging a phone into the CarPlay/Android Auto USB port switches to wired USB as usual.
- **Prefer wireless** *(summary: **Wireless**)* — when wireless mode is active, keeps USB charge-only for paired Wireless CarPlay iPhones (while [Wireless CarPlay](wireless-carplay.md) is enabled) and Android phones (while [Wireless Android Auto](android-auto.md#wireless-android-auto) is enabled). Unpaired guest iPhones still connect over wired USB CarPlay.
- **Wireless only** *(summary: **Wireless only**)* — blocks **all** wired CarPlay (including guest iPhones) and **all** wired Android Auto phones over USB so every phone stays charge-only, regardless of wireless settings.

In all modes, USB flash drives (music, installer, preference, and diagnostic drives), SD card readers, hubs, and Apple USB Ethernet adapters continue working normally.

[Back to Settings](settings.md)

# Pandora

Hide Mazda’s built-in Pandora app from Entertainment **Sources** if you don’t use it.

<dl class="oc-spec">
  <div>
    <dt>Menu</dt>
    <dd><span class="oc-nav-path" data-walkthrough="pandora">Open Connect → Audio sources</span></dd>
  </div>
  <div>
    <dt>Default</dt>
    <dd><span class="oc-default oc-default--on">On</span></dd>
  </div>
  <div>
    <dt>Impact (off vs stock)</dt>
    <dd>+1.9 MiB avail proxy</dd>
  </div>
  <div>
    <dt>Applies</dt>
    <dd>Next full startup</dd>
  </div>
</dl>

<figure class="oc-screen">
  <div class="oc-screen-frame"><img src="assets/guide/setting-pandora.png" alt="Pandora highlighted and on in the Audio sources submenu, between Source order and SiriusXM." width="800" height="480"></div>
  <figcaption>Pandora highlighted in Audio sources (fresh-install default: On).</figcaption>
</figure>

## Notes

- **What changes:** Turning it off removes Mazda’s built-in Pandora integration from **Sources**; streaming Pandora through CarPlay or Bluetooth, as well as audio CDs, still work. Independent of [Startup optimizations](startup-optimizations.md).
- **Bench results (NA, `n=1` cold boot with Pandora off):** **+1.9 MiB available RAM proxy** vs Stock (+1.2 MiB vs defaults), with no repeatable startup-time gain established (36.0 s main screen, +2.4 pp boot CPU vs Stock; see [Performance evidence](performance.md#stage-2b-isolated-toggle-sweep-n1)).
- **Applies & status:** Saves automatically; restart with [Apply changes](apply-changes.md) or wait for the next full startup. Development prerelease for **74.00.324A NA**, **74.00.324A EU**, and **74.00.333A ADR** (bench-tested on NA; offline and emulator-verified on EU and ADR; real-car testing pending).

[Back to Settings](settings.md)

# SiriusXM

Turn off Mazda’s satellite radio and SiriusXM data services if you don’t use them, freeing memory and removing SiriusXM from **Sources**.

<dl class="oc-spec">
  <div>
    <dt>Menu</dt>
    <dd><span class="oc-nav-path" data-walkthrough="siriusxm">Open Connect → Audio sources</span></dd>
  </div>
  <div>
    <dt>Default</dt>
    <dd><span class="oc-default oc-default--on">On</span></dd>
  </div>
  <div>
    <dt>Impact (off vs stock)</dt>
    <dd>+7.4 MiB avail proxy</dd>
  </div>
  <div>
    <dt>Applies</dt>
    <dd>Next full startup</dd>
  </div>
</dl>

<figure class="oc-screen">
  <div class="oc-screen-frame"><img src="assets/guide/setting-siriusxm.png" alt="SiriusXM highlighted and on at the bottom of the Audio sources submenu, below Source order and Pandora." width="800" height="480"></div>
  <figcaption>SiriusXM highlighted in Audio sources (fresh-install default: On).</figcaption>
</figure>

## Notes

- **What changes:** Turning it off hides SiriusXM from **Sources** and stops satellite radio and SiriusXM data; CarPlay and audio CDs still work. Independent of [Startup optimizations](startup-optimizations.md). SiriusXM hardware is North America-only — the toggle still appears on EU and ADR units and can safely be turned off.
- **Bench results (NA, `n=1` cold boot with SiriusXM off):** **+7.4 MiB available RAM proxy** vs Stock (+6.8 MiB vs defaults), main screen at 34.4 s (~1.2 s earlier than defaults), and −0.6 pp boot CPU vs Stock (small single-trial differences may be run variation; see [Performance evidence](performance.md#stage-2b-isolated-toggle-sweep-n1)).
- **Applies & status:** Saves automatically; restart with [Apply changes](apply-changes.md) or wait for the next full startup. Supported on **74.00.324A NA**, **74.00.324A EU**, and **74.00.333A ADR** (NA bench has no satellite tuner, so live satellite playback, EU/ADR hardware checks, and real-car testing remain pending).

[Back to Settings](settings.md)

# Startup optimizations

Speed up startup and free memory by reducing background logging and stopping unused services. *(Previously called **Base optimizations**; updates keep your saved choice.)*

<dl class="oc-spec">
  <div>
    <dt>Menu</dt>
    <dd><span class="oc-nav-path" data-walkthrough="startup-optimizations">Open Connect</span></dd>
  </div>
  <div>
    <dt>Default</dt>
    <dd><span class="oc-default oc-default--off">Off</span></dd>
  </div>
  <div>
    <dt>Impact (on vs stock)</dt>
    <dd>+21.2 MiB avail proxy</dd>
  </div>
  <div>
    <dt>Applies</dt>
    <dd>Next full startup</dd>
  </div>
</dl>

<figure class="oc-screen">
  <div class="oc-screen-frame"><img src="assets/guide/setting-startup-optimizations.png" alt="Startup optimizations highlighted and off in Open Connect." width="800" height="480"></div>
  <figcaption>Startup optimizations highlighted in Open Connect (fresh-install default: Off).</figcaption>
</figure>

## Notes

- **What it stops:** Reduces background logging and stops Aha, Stitcher, TV, and [DVD](dvd.md) (audio CDs still work). DAB digital radio is stopped on North American (**74.00.324A NA**) units, which have no DAB tuner, and **kept on** European (**74.00.324A EU**) and ADR (**74.00.333A ADR**) units. Android Auto, Pandora, and SiriusXM remain separate toggles.
- **Bench results (NA, `n=3` cold boots):** Main screen at **32.2 s** — about **7.7 s earlier than Stock** (39.9 s, Stock Show vs installed Skip) and **3.4 s earlier than Open Connect defaults** (35.6 s) — with **+21.2 MiB available RAM proxy** (−17.8 MiB AnonPages; 500 KiB own tmpfs) and **−4.8 percentage points boot CPU** vs Stock (see [Performance evidence](performance.md#published-dev20-cold-acc-off-comparison-2026-11-25)).
- **Navigation timing caveat:** When **both** Startup optimizations and Open Connect’s [Wireless CarPlay](wireless-carplay.md) override are on, Mazda Navigation starts about **20 s later**, even with no phone connected. Leave Startup optimizations off if you want normal Navigation timing. Units with **factory enabled** wireless CarPlay are not affected.
- **Applies & status:** Saves automatically; restart with [Apply changes](apply-changes.md) or wait for the next full startup. Turning it off restores stock logging and startup behavior while keeping your other choices. Bench-tested on **74.00.324A NA**; offline and emulator-verified on **74.00.324A EU** and **74.00.333A ADR**; real-car testing pending.

[Back to Settings](settings.md)

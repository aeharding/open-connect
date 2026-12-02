# Source order

Move phone and media sources to the top of Mazda Connect’s Entertainment **Sources** list.

<dl class="oc-spec">
  <div>
    <dt>Menu</dt>
    <dd><span class="oc-nav-path" data-walkthrough="audio-sources">Open Connect → Audio sources</span></dd>
  </div>
  <div>
    <dt>Default</dt>
    <dd><span class="oc-default oc-default--off">Factory</span></dd>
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
  <div class="oc-screen-frame"><img src="assets/guide/setting-source-order.png" alt="Source order highlighted in the Audio sources submenu, showing Factory above Pandora and SiriusXM." width="800" height="480"></div>
  <figcaption>Source order highlighted in Audio sources (fresh-install default: Factory).</figcaption>
</figure>

## Notes

- **Behavior:** Defaults to <span class="oc-default oc-default--off">Factory order</span> (**Factory** in the list), leaving Mazda’s Sources list completely unmodified.
- **Applies & status:** Saves automatically; restart with [Apply changes](apply-changes.md) or wait for the next full startup. Not measured separately ([Performance evidence](performance.md)). Bench-tested on **74.00.324A NA**; offline and emulator-verified on **74.00.324A EU** and **74.00.333A ADR**; real-car testing pending.

## Options

<figure class="oc-screen">
  <div class="oc-screen-frame"><img src="assets/guide/source-order-choices.png" alt="Source order submenu showing Factory order selected above Phone and media first." width="800" height="480" loading="lazy"></div>
  <figcaption>Source order choices with Factory order selected.</figcaption>
</figure>

| Choice | List label | Behavior |
| --- | --- | --- |
| **Factory order** (default) | Factory | Keeps Mazda’s standard Entertainment Sources order. |
| **Phone & media first** | Phone first | Moves visible phone and media sources to the top of the list. |

With **Phone & media first**, visible sources move to the top in this order:

1. Wireless CarPlay
2. Wired CarPlay
3. Android Auto
4. USB 1
5. USB 2
6. Bluetooth Audio

All remaining visible sources (AM, FM, DAB on EU/ADR, SiriusXM on NA, CD, AUX, and enabled streaming apps) follow in Mazda’s original order. Disabled sources stay hidden.

[Back to Settings](settings.md)

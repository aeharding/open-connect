# Startup disclaimer

Skip Mazda’s startup warning and first-time CarPlay / Android Auto prompts so Mazda Connect opens straight to your usual screen.

<dl class="oc-spec">
  <div>
    <dt>Menu</dt>
    <dd><span class="oc-nav-path" data-walkthrough="disclaimer">Open Connect</span></dd>
  </div>
  <div>
    <dt>Default</dt>
    <dd><span class="oc-default oc-default--on">Skip</span></dd>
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
  <div class="oc-screen-frame"><img src="assets/guide/setting-startup-disclaimer.png" alt="Startup disclaimer highlighted in Open Connect, with Skip displayed." width="800" height="480"></div>
  <figcaption>Startup disclaimer highlighted in Open Connect (fresh-install default: Skip).</figcaption>
</figure>

## Notes

- **What changes:** With **Skip**, the screen may briefly go black at startup while normal resume behavior (audio, display-off, Fuel Economy Monitor) stays intact. First-time wired CarPlay, wireless CarPlay, and Android Auto connection prompts are auto-accepted before they appear, avoiding a brief disclaimer flash.
- **Bench context:** On NA cold-boot bench tests (`n=3`), Open Connect defaults (**Skip**) reached the main screen at **35.6 s** vs **39.9 s** on Stock (**Show**) — a 4.3 s difference reflecting the full default install rather than an isolated disclaimer trial (see [Performance evidence](performance.md#published-dev20-cold-acc-off-comparison-2026-11-25)).
- **Applies & status:** Saves automatically; restart with [Apply changes](apply-changes.md) or wait for the next full startup. Development prerelease for **74.00.324A NA**, **74.00.324A EU**, and **74.00.333A ADR** (bench-tested on NA; offline and emulator-verified on EU and ADR; real-car testing pending).

<span id="change-the-setting"></span>

## Options

| Choice | Behavior |
| --- | --- |
| **Skip** (default) | Bypasses the startup warning and auto-accepts CarPlay / Android Auto connection prompts. |
| **Show** | Restores Mazda’s original warnings. |

[Back to Settings](settings.md)

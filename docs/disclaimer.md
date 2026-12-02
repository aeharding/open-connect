# Startup disclaimer

Skip Mazda’s startup warning and CarPlay / Android Auto connection disclaimers, and continue straight to your usual screen.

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

<p>The startup warning is skipped; the screen may briefly go black during startup. Mazda’s normal resume behavior stays intact, including audio, display-off and Fuel Economy Monitor. When <strong>Skip</strong> is active, Mazda’s first-time Apple CarPlay (wired and wireless) and Android Auto safety/data-transfer disclaimer prompts are also bypassed natively inside Mazda’s CarPlay and Android Auto services (<code>carplay-dialog.so</code> and <code>aa.so</code>) before reaching the Opera UI, eliminating the transient disclaimer flash.</p>

<p>In cold-boot bench tests (dev.20), the main screen appeared at <strong>35.6 s</strong> with Open Connect defaults (Skip) versus <strong>39.9 s</strong> on Stock (Show), a 4.3 s difference that reflects both skipping the disclaimer and the rest of the default install rather than an isolated disclaimer-only trial. See <a href="performance.md#published-dev20-cold-acc-off-comparison-2026-11-25">Performance evidence</a> for details.</p>

<p>Choices save automatically and apply on the <strong>next full Mazda Connect startup</strong>. Use <a href="apply-changes.md">Apply changes</a> to restart right away. Supported on <strong>74.00.324A NA</strong>, <strong>74.00.324A EU</strong>, and <strong>74.00.333A ADR</strong> (live bench checks cover NA; EU and ADR are verified via offline firmware checks and ARMv7 QEMU; real-car qualification remains pending).</p>

<span id="change-the-setting"></span>

## Options

| Choice | Behavior |
| --- | --- |
| **Skip** | Bypasses the startup warning and auto-accepts Mazda’s CarPlay / Android Auto connection disclaimers. |
| **Show** | Displays Mazda’s original warnings. |

Select **Show** to bring the warnings back after the next full startup.

[Back to Settings](settings.md)

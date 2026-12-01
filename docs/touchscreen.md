# Touchscreen

Choose how Mazda Connect handles touch input. The Commander knob and normal Mazda controls remain available in every mode.

<dl class="oc-spec">
  <div>
    <dt>Menu</dt>
    <dd><span class="oc-nav-path" data-walkthrough="touchscreen">Open Connect</span></dd>
  </div>
  <div>
    <dt>Default</dt>
    <dd><span class="oc-default oc-default--on">Always enabled</span></dd>
  </div>
  <div>
    <dt>Impact</dt>
    <dd>+4 KiB tmpfs, +8 KiB PSS (mode 2); timing unmeasured</dd>
  </div>
  <div>
    <dt>Applies</dt>
    <dd>Next full startup</dd>
  </div>
</dl>

<figure class="oc-screen">
  <div class="oc-screen-frame"><img src="assets/guide/touchscreen-choices.png" alt="Touchscreen submenu showing Factory behavior, Always enabled, and Always disabled with Always disabled selected." width="800" height="480"></div>
  <figcaption>Touchscreen choices with Always disabled selected (pre-dev.24 CI build, captured before Always enabled (menus &amp; nav) was added).</figcaption>
</figure>

<span id="published-v030-dev23-usb"></span>
<span id="upcoming-build-three-choices"></span>
<span id="qualification"></span>

## Notes

<p>Choices save automatically and take effect on the <strong>next full Mazda Connect startup</strong>. Use <a href="apply-changes.md">Apply changes</a> to restart right away.</p>

<p><strong>Always disabled</strong> stops Mazda Connect from reading the touchscreen while keeping the Commander knob working, which is intended for panels with phantom (“ghost”) touches. On bench tests of the PR #205 build that became <strong>0.3.0-dev.24</strong>, it used +4 KiB of temporary runtime storage and +8 KiB of <code>devices</code> memory versus a matched <strong>Always enabled</strong> boot (+28 KiB versus the post-install boot) only when selected, with no extra installed runtime storage in <strong>Always enabled</strong> (USB maintenance stages one extra 4 KiB page in every mode). See <a href="reverse-engineering.md#boot-scoped-touchscreen-disable-on-v74">implementation notes</a> for details.</p>

<p><strong>Always disabled</strong> requires the exact supported input libraries (identical across <strong>74.00.324A NA</strong>, <strong>74.00.324A EU</strong>, and <strong>74.00.333A ADR</strong>). If those inputs change during an interrupted switch to <strong>Always disabled</strong>, recovery returns to the previous choice so maintenance can continue. To switch off <strong>Always disabled</strong>, use the Commander knob to return to <strong>Touchscreen</strong> and pick another option, then run <a href="apply-changes.md">Apply changes</a>.</p>

<p><strong>Always enabled (menus &amp; nav)</strong> combines the touchscreen speed-lock bypass with Mazda UI speed-restriction unlocking and a RAM-only bind-mount on Mazda Navigation’s debug configuration so greyed-out menus, keyboards, and built-in navigation stay accessible while moving.</p>

<p><strong>Qualification limits:</strong> live bench tests verified <strong>Always enabled</strong> and <strong>Always disabled</strong>, software touch suppression, and Commander-only recovery back to working touch on <strong>74.00.324A NA</strong> (<strong>Factory behavior</strong> and <strong>Always enabled (menus &amp; nav)</strong> are covered by host/simulator checks and earlier bench runs; EU and ADR are verified via offline firmware checks and ARMv7 QEMU). Matched mode-2/mode-3 boot timing, real-car driving, physical ghost-touch panels, and physical Commander hardware remain unqualified.</p>

## Options

| Choice | Behavior |
| --- | --- |
| **Factory behavior** | Uses the touchscreen setting saved before installation. |
| **Always enabled** (default) | Keeps touch enabled while moving. |
| **Always disabled** | Blocks touchscreen input while keeping Commander navigation working. |
| **Always enabled (menus & nav)** | Keeps touch enabled while moving and unlocks speed-restricted Mazda Connect menus, keyboards and built-in navigation (shown as **Unrestricted** on the main Open Connect screen). |

## Upgrading from or using older USB drives

Earlier prereleases (such as **0.3.0-dev.23**) called this setting **Touchscreen While Driving** with only **Allow** and **Factory Default**. Your saved choice migrates automatically when you update to a newer release.

To remove or update Open Connect while **Always disabled** is saved, use the installed **Uninstall** menu or a **0.3.0-dev.24** (or newer) USB drive. **Always enabled (menus & nav)** requires a build that supports mode 3 — older USB drives (**0.3.0-dev.27** and earlier) refuse maintenance while it is saved. Switch to **Factory behavior** or **Always enabled** first if you need to use an older USB drive.

[Back to Settings](settings.md)

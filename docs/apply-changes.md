# Apply changes

Restart Mazda Connect to activate your saved choices. You don’t need a USB drive or computer.

<dl class="oc-spec">
  <div>
    <dt>Menu</dt>
    <dd><span class="oc-nav-path" data-walkthrough="apply-changes">Open Connect</span></dd>
  </div>
  <div>
    <dt>Default</dt>
    <dd>—</dd>
  </div>
  <div>
    <dt>Impact</dt>
    <dd>Restarts to apply</dd>
  </div>
  <div>
    <dt>Applies</dt>
    <dd>Auto restart</dd>
  </div>
</dl>

<figure class="oc-screen">
  <div class="oc-screen-frame"><img src="assets/guide/setting-apply-changes-enabled.png" alt="Apply changes highlighted in Open Connect, between Developer options and Uninstall, with saved changes waiting for a restart." width="800" height="480"></div>
  <figcaption>Apply changes is available when saved choices are waiting for a restart.</figcaption>
</figure>

## Notes

<p>Choices save automatically as you toggle them, so you can adjust several settings and apply them all in one restart. <strong>restart needed</strong> means a choice is saved but not active yet.</p>

<p><strong>Apply changes</strong> is disabled when there are no pending changes; the Commander knob skips disabled rows. Open Connect is currently a development prerelease supporting <strong>74.00.324A NA</strong>, <strong>74.00.324A EU</strong> and <strong>74.00.333A ADR</strong> (NA bench-verified; EU/ADR verified offline and in ARMv7 QEMU; real-car qualification remains pending).</p>

## Restart now

1. Save your preferences, then return to the Open Connect menu.
2. Select **Apply changes**, just above **Uninstall**.
3. Confirm **Restart**. Keep the car on until Mazda Connect restarts.

<figure class="oc-screen">
  <div class="oc-screen-frame"><img src="assets/guide/apply-changes-confirm.png" alt="Apply changes? Restart Mazda Connect to apply your saved changes. Cancel and Restart buttons." width="800" height="480" loading="lazy"></div>
  <figcaption>Choose Restart to apply saved changes, or Cancel to keep browsing.</figcaption>
</figure>

**Cancel** leaves your saved choices waiting for the next full Mazda Connect startup (a quick ignition off/on may resume the same session). If a save cannot be confirmed, reopen Open Connect and check the setting before trying again.

<figure class="oc-screen">
  <div class="oc-screen-frame"><img src="assets/guide/setting-apply-changes-disabled.png" alt="Apply changes greyed out because there are no pending changes; the Commander Dial highlights Uninstall below it." width="800" height="480" loading="lazy"></div>
  <figcaption>No pending changes: Apply changes is disabled and skipped by the Commander Dial.</figcaption>
</figure>

[Back to Settings](settings.md)

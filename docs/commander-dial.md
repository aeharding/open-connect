# Commander Dial

Make scrolling through Mazda Connect menus and lists faster and smoother with the Commander knob.

<dl class="oc-spec">
  <div>
    <dt>Menu</dt>
    <dd><span class="oc-nav-path" data-walkthrough="commander-dial">Open Connect → Commander Dial</span></dd>
  </div>
  <div>
    <dt>Default</dt>
    <dd><span class="oc-default oc-default--off">Both Off</span></dd>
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
  <div class="oc-screen-frame"><img src="assets/guide/setting-commander-dial.png" alt="Commander Dial submenu showing Wrap-around menus and lists highlighted and Faster hold-scroll below it, both off." width="800" height="480"></div>
  <figcaption>Commander Dial submenu showing Wrap-around menus &amp; lists and Faster hold-scroll (both Off by default).</figcaption>
</figure>

## Notes

- **Behavior:** Both options default to <span class="oc-default oc-default--off">Off</span>, leaving Mazda’s Commander Dial completely unmodified on fresh installs.
- **Applies & status:** Saves automatically; restart with [Apply changes](apply-changes.md) or wait for the next full startup. Not measured separately ([Performance evidence](performance.md)). Bench-tested on **74.00.324A NA**; offline and emulator-verified on **74.00.324A EU** and **74.00.333A ADR**; physical Commander knob feel and real-car testing remain pending.

## Options

### Wrap-around menus & lists

Loops Commander Dial focus from the bottom of standard menus and lists back to the top (and vice versa) instead of stopping at the ends. Skips disabled rows and leaves multi-page and reorderable lists in Mazda’s normal behavior so pages load as expected.

### Faster hold-scroll

Shortens the pause before holding the Commander Dial begins fast-scrolling through long lists, from Mazda’s factory **1.5 seconds** to **1.0 second**.

[Back to Settings](settings.md)

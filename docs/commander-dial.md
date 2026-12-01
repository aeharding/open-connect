# Commander Dial

Adjust how Mazda Connect’s Commander knob scrolls through menus and lists.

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

<p>Both options default to <span class="oc-default oc-default--off">Off</span> so fresh installations keep Mazda’s factory Commander Dial behavior. Choices save automatically and apply on the <strong>next full Mazda Connect startup</strong> (use <a href="apply-changes.md">Apply changes</a> to restart right away).</p>

<p>When both options are off, no extra navigation hook code is loaded into Mazda’s UI. Not measured separately in startup or memory benchmarks (see <a href="performance.md">Performance evidence</a>). Bench tests verified setting persistence, UI hook injection and restart on <strong>74.00.324A NA</strong> (offline and ARMv7 QEMU checks also cover <strong>74.00.324A EU</strong> and <strong>74.00.333A ADR</strong>); physical Commander knob feel and real-car driving remain unqualified.</p>

## Options

### Wrap-around menus & lists

Wraps Commander Dial focus across the top and bottom ends of standard Mazda Connect menus and lists instead of stopping at the first or last item.

- Applies to standard lists and menus across Mazda Connect.
- Skips disabled items and leaves paginated (lazy-loaded) lists and reorderable lists in Mazda’s normal behavior so pages still load as expected.
- Turning it off restores factory stop-at-ends navigation after restart.

### Faster hold-scroll

Reduces the delay before holding the Commander Dial begins fast-scrolling through long lists, from Mazda’s factory **1.5 seconds** down to **1.0 second**.

- Turning it off restores the factory 1.5-second hold-scroll delay after restart.

[Back to Settings](settings.md)

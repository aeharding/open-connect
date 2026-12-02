# Show CarPlay on connection

Automatically open Apple CarPlay when your iPhone connects, including after startup and reconnection.

<dl class="oc-spec">
  <div>
    <dt>Menu</dt>
    <dd><span class="oc-nav-path" data-walkthrough="carplay-on-connection">Open Connect → Apple CarPlay</span></dd>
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
  <div class="oc-screen-frame"><img src="assets/guide/setting-show-carplay-on-connection.png" alt="Show CarPlay on connection highlighted in the Apple CarPlay submenu, with Factory displayed." width="800" height="480"></div>
  <figcaption>Show CarPlay on connection highlighted in Apple CarPlay (fresh-install default: Factory).</figcaption>
</figure>

## Notes

- **Behavior:** Works with wired CarPlay and an already configured [Wireless CarPlay](wireless-carplay.md) setup. CarPlay may replace your current screen when your phone connects, while active input, calls, voice control, Siri, Settings, maintenance dialogs, and the reverse camera keep priority. You can return to Mazda Connect anytime — Open Connect sends at most one switch request per connection (expiring after 15 s) so it won’t keep pulling you back.
- **Applies & status:** Saves automatically; restart with [Apply changes](apply-changes.md) or wait for the next full startup. Not measured separately ([Performance evidence](performance.md)). Wireless bench tests on **74.00.324A NA** worked from the main screen and Navigation (with one intermittent miss when Startup optimizations was on); **74.00.324A EU** and **74.00.333A ADR** are offline and emulator-verified. Wired auto-show, live call/Siri/reverse interactions, and real-car testing remain pending.

## Options

| Choice | List label | Behavior |
| --- | --- | --- |
| **Factory behavior** (default) | Factory | Keeps Mazda’s original screen-switching behavior. |
| **Automatically show** | Auto | Switches to CarPlay when your iPhone connects. |

[Back to Settings](settings.md)

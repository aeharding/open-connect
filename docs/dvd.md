# DVD

Earlier prereleases (**v0.3.0-dev.19** and **v0.3.0-dev.20**) exposed a separate **DVD** setting under **Audio sources**.

In current prereleases across **74.00.324A NA**, **74.00.324A EU** and **74.00.333A ADR**, DVD is folded into [Startup optimizations](startup-optimizations.md), and **Audio sources** lists **Source order**, **Pandora** and **SiriusXM**.

Enabling **Startup optimizations** also turns off Mazda’s unused DVD service (`jcidvd`; audio CDs use a separate service and continue to work). On North American units Mazda’s [regional gate](reverse-engineering.md#dvd-hardware-and-regional-gating-offline-v74-na-analysis) already excludes DVD playback. Turning **Startup optimizations** off restores stock startup behavior.

Older configurations migrate automatically, keeping your **Startup optimizations** choice and remaining preferences while retiring the former DVD toggle. No isolated DVD startup or memory benefit is measured separately, and real-car qualification remains pending.

[Back to Settings](settings.md)

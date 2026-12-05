# Mazda Connect findings

These findings cover **74.00.324A North America / cmu150_NA**. Observations,
offline source analysis and unqualified behavior are distinguished below.
Retired experiments remain in [Git history](https://github.com/aeharding/open-connect/blob/84471d2c69c13829c714650edf67ea22a1f9b2c0/docs/reverse-engineering.md);
old evidence has not been relabeled as testing the current implementation.

## DVD hardware and regional gating (offline v74 NA analysis)

The private `firmware74-research/rootfs.tar.gz` image identifies itself as
**74.00.324A / cmu150_NA**. Both `sm.conf` and `sm_WCP.conf` start `jcidvd`
(`/jci/dvd/svcjcidvd.so`) unconditionally after `jciBCA`, `jciVBS` and
`audio_manager`. `jciCD` is a separate service. Presence of the DVD service,
JavaScript, translations or voice plugins in this NA image does not establish
DVD playback hardware.

Static ARM disassembly of `libjciuiadvd.so` explains the OEM gate:
`dvd_dbus_GetFeatureRegion_cb` (`0xe610`) receives the Settings region;
`dvd_dbus_InformAboutOurRegionAndDeviceVisibility` (`0xe3ec`) requires the DVD
service to be available, an equipped-device status (`81`, `0x51`), and region
`3` or `5`. It also accepts the initial unknown region `0`. The Settings
configuration `maz_cmu-root.xml` defines the named regions below and selects
`2` for NA. The gate sends `StatusMenuVisible` after native initialization;
`systemApp.js` initially lists DVD as hidden and disabled and applies those
messages when building Entertainment/Sources.

| Settings region | DVD region gate in this image |
| --- | --- |
| `1` Europe | Excluded |
| `2` North America (`cmu150_NA`) | Excluded |
| `3` 4A | Allowed only with equipped playback hardware |
| `4` China/Taiwan | Excluded |
| `5` Japan | Allowed only with equipped playback hardware |

Japan and 4A are therefore the firmware's DVD-capable market families, with
fitment determined separately. This is evidence of software eligibility, not
an exhaustive vehicle/trim shipment inventory or verification of another
firmware flavor. In particular, do not infer that every 4A vehicle has a player,
or map a language, destination or DVD disc region code directly to hardware.
`dvd_dbus_SendRegionToGUI` (`0xeb80`) maps Settings `3` to `A4` and `5` to
`Japan`; `dvdApp.js` uses those values for parental controls. Disc-region
violation handling is separate from this market gate.

`svcjcidvd.so` binds the VBS CD interface, subscribes to
`VBS_CD_cdDvdConfigStatusResponse_enable` in `DVD_vbs_init` (`0x867c`), and
queries `VBS_CD_GetDVDConfigStatus` from `DVD_VBS_cmd_getDeviceType` (`0xb894`).
Its status maps distinguish no connected device, DVD not equipped and DVD
equipped; disabling its NA autorun does not remove the CD service. A future
non-NA port must preserve the Japan/4A hardware gate before deciding which
services belong in Startup optimizations. No non-NA support is qualified here.

This investigation used local XML/JavaScript, ELF symbols and LLVM disassembly;
no CMU execution or new timing/RAM claim. Reproduction inputs are the above
image paths; SHA-256: `svcjcidvd.so`
`dfacb0ffc3c15469b1d372d00267717ade28e74ef79cfa276bef73899afbc66b`,
`libjciuiadvd.so`
`06e0077c4b9cbf74d2dad6af6c988cbbe636daeb34749e6353ce72ae725fd929`.

## Owner-key access after the replacement's v74 upgrade

After the owner completed the update, authenticated root inspection identified
**74.00.324A / cmu150_NA**. The previous owner SSH key was initially rejected.
UART continued to show logs and a login prompt, but one previously working
`user` / `jci` attempt returned `Login incorrect`. This does not establish that
v74 disables UART, or identify why that login failed.

The maintained USB trigger launched a one-use access-recovery payload on insertion.
Before writes, it checked the exact firmware and the packaged SSH configuration's
SHA-256. It preserved the original configuration and an independent guarded
restore script, then added the owner's key path alongside Mazda's path in
`/etc/ssh/sshd_config`. The normal server reloaded successfully on port 36000;
password authentication remained off. Root SSH and SFTP then worked with the
same pinned host identity. Downloaded original and installed configurations
matched the expected hashes. The USB trigger was consumed and the physical root
returned to read-only.

A subsequent 30.012-second ACC-off interval produced a new kernel boot. The same
owner key authenticated as `cmu`, UID 0; the restore preflight passed again,
the physical root remained read-only and camera footage showed Mazda Home.
The startup script and frontend index matched the verified v74 package, and
Opera used the stock index. The USB remained connected with its trigger absent;
access persisted without rerunning the payload, a custom startup hook or an extra
SSH server. No supply commands were sent during this check.

This is single-unit development-access evidence. UART login was not restored,
the restore operation itself was not exercised, and full supply-loss persistence
was not tested on v74. It does not qualify Open Connect features or a general
upgrade route. The maintained port is recorded below. Private evidence:
`runs/post-upgrade-20261120T052126Z/` and `runs/access-resume-20261120T053952Z/`.

## Early startup resource collection on v74

On the stock-service 74.00.324A NA bench, the first SSH-started RAM/CPU/I/O sample
arrived at kernel uptime 41.09 seconds, after native UI was already visible.
Camera/UART covered the preceding restart; resource counters did not. SSH is
therefore a retrieval channel for the replacement startup experiment, rather
than its launch trigger. See [performance evidence](performance.md#startup-observer-coverage-november-21-2026).

Service Manager's stock configuration runs `/jci/scripts/stage_1.sh` with no
service dependencies and permits its exit. On this exact firmware the script
contains only its shell interpreter line and blank lines, SHA256
`2ec71fc955d0107a6e90d1ab4e6f00c9438b56d3e621ef018d57c8ef07bfae7f`.
This provides a narrow temporary bench hook without changing product-managed
startup/service files. The experiment detaches a finite system-counter observer,
writes only RAM output, preserves the original inode with a same-filesystem
hardlink, and provides an independent guarded restore entry. Actual first-sample
uptime establishes coverage; this hook is not assumed to cover kernel startup.
The local trial first sampled at 11.16 seconds and completed 171 samples. Its
independent restore returned the original inode; a subsequent ACC restart
verified the original script, absent observer output and physical root read-only.

The [original experiment source and undo](https://github.com/aeharding/open-connect/blob/34d7c293a9cc7476884f88c2061164a3d7b5becd/cmu/bench/STARTUP-REFERENCE.md)
is on a playground branch, not an owner installation feature. Private intake,
camera-clock qualification and trial records remain under
`runs/startup-baseline-20261120/`. No OEM script or raw capture is published.

## Service-manager dependencies and Pandora restart

On exact **74.00.324A NA**, both stock SM profiles declare Pandora as a leaf:
no other configured service depends on `blm_ira_pandora`. Aha is different:
`stage_wifi`, `stage_vr` and `stage_gap2` depend on it. Stitcher also has a
separate helper. These static edges do not establish every runtime dependency.

The native `/jci/sm/smctl` client can query service information and request
stop/launch with `--wait`. Its verified SHA256 is
`a51a03ce7bc1f602ccca7b15af8c9698fed5debfb904f01fcc358f57ca46330f`.
A bounded stock-bench pilot stopped Pandora, observed it stopped throughout a
120-second resource window, then launched it again. The phone projection and
checked peers remained present while it was stopped. This was warm mechanism
exploration, not a startup or audio qualification.

The later launch deliberately restarted `irs_server`: the stock Pandora library
contains that initialization path, and device logs record its initialization,
the helper receiving SIGKILL, SM relaunching it, and Pandora completing startup.
It was not a clean restore of all original process identities. The Services
candidate therefore selects policy before SM starts and applies changes after a
full restart, rather than offering live service stop/start.

Pandora's initial RSS was 6,304 kernel kB, but private clean/dirty pages totaled
1,980 kB and PSS was 2,271 kB. The before/stopped resource windows had median
MemFree 198,024/200,120 kB. After launch, median MemFree was 159,576 kB, with a
large increase in Buffers and reclaimable slab accompanying Mazda's diagnostic
archive. Do not subtract RSS as freed RAM or call this single sequential pilot a
CPU/RAM improvement. A fresh original startup restored the expected stock
configuration and native/frontend code, with all 19 original hashes/metadata,
read-only physical root, absent product/runtime and both projection/network links.

Private originals, raw traces, logs and restoration receipts remain in
`runs/services-20261121/`. No OEM source or raw capture is published. The candidate
host check of both exact profiles verifies that disabling changes only Pandora's
single `autorun` attribute in the selected copy; enabled copies remain identical.
Five enabled and five disabled ACC starts then verified the selected policy:
native SM reports one Pandora start when enabled and none when disabled, with
wired projection returning in every trial. The [comparison](pandora-comparison.md)
records the modest MemFree difference, unresolved dashboard timing gain and
measurement limits. The later maintenance fixes have separate artifact identity;
these measurements remain attributed to the actually tested c98 build.

## Developer access and login-script lifetime on v74

The **74.00.324A NA / cmu150_NA** Developer options candidate provides an optional
passwordless UART root console and owner-key SSH through Mazda's normal server
on port 36000. Both default off. The [owner guide](developer-options.md) shows the
controls and import flow. Direct CMU parser checks accepted ECDSA and 2048-bit
RSA and rejected Ed25519; the private test key stayed on the host.

With [CI run 44847049064](https://github.com/aeharding/open-connect/actions/runs/44847049064)
(source `5414d59`, version 0.3.0-dev.3), a normal SD-launched Install/update
preserved both enabled access choices and the imported key, restarted
automatically and displayed completion on the physical screen. All 34 public
runtime files matched CI. Open settings and repeated import worked; the complete
MD5 fingerprint fit across two lines. The dedicated key authenticated as `cmu`,
UID 0, and a fresh UART identity probe verified the passwordless root shell.

Both off selections saved when made back-to-back. The page showed the old
startup-applied state and a restart requirement; the test key still worked
before restart. After a 30.018-second ACC-off interval, both applied bits were
off, the key was rejected, and Mazda's original `cmu login:` prompt returned.
Existing bench authorization remained usable. The original login inode was
restored at its pathname, sharing a second link with the retained hold. Both
options then enabled again and survived another ignition restart.

Normal Settings Uninstall from that enabled startup restored all **19 intake
file hashes and metadata**, the absent touchscreen NVRAM key, stock native
mappings and the stock Opera entry point. The original login inode retained one
link; its hold and staging files were gone. Product state, imported keys and
runtime were absent after the automatic restart, the test key was rejected, and
physical root was read-only. Independent recovery preflights passed. This is
single-unit evidence using virtual commander input and ignition cycles, not
physical-controller, matching-car or exhaustive power-loss qualification. No
original UART credentials were attempted. SD maintenance remains distinct from
the earlier physical USB-insertion evidence.

### Why the original login needs a hardlink

The first UART enable stopped at a failed read-only remount. Its old reader had
exited before inspection, so that failure alone did not prove the cause. A
bounded experiment with owned data files reproduced `EBUSY` while an unlinked
inode remained open, then remounted read-only with the same reader open when a
same-filesystem hardlink retained the inode. Linux 3.0's
[read-only remount check](https://github.com/torvalds/linux/blob/v3.0/fs/file_table.c)
rejects open unlinked inodes, consistent with this observation.

The maintained fix links the original login script before replacing it, keeps
that inode through repeated changes, restores it when disabling UART, and
removes the hold only after restoration on uninstall. The fresh held-original
trial used [CI run 44843072197](https://github.com/aeharding/open-connect/actions/runs/44843072197)
at `ccb3a25`; the hold retained its inode across subsequent kernel boots and the
physical root returned to read-only. Host interruption checks separately covered
13 boundaries and six toggles; they do not simulate CMU power loss.

### Maintenance request lifetime

A UI reinstall of [CI run 44845680376](https://github.com/aeharding/open-connect/actions/runs/44845680376)
(`c40f08f`) stopped with an unconfirmed result, a prepared `install` record and
no remaining backend process. Root was still read-only. The service capped each
request at 60 seconds; guarded recovery of that exact revision completed without
error in **44.434 seconds**. That was a separate host-run recovery, not a clean UI
pass. The candidate now allows a bounded 180-second request plus five seconds of
client response headroom and loads the staged USB client, so an older installed
client cannot retain its shorter deadline. The repeated `5414d59` update above
completed through the normal UI without intervention.

Private evidence stays under `runs/developer-options-20261120/`, with original
source/CI identities preserved: `fs-hold-probe.out`, `stock-before-held.json`,
`held-access-on-restarted.json`, `fingerprint-update-observer/`,
`fingerprint-recover-timing.json`, `deadline-update-observer/`,
`deadline-update-complete.json`, `deadline-key-reimported.json`,
`deadline-uart-root/`, `deadline-both-off-restarted.json`,
`deadline-both-on-again-restarted.json`, `deadline-uninstall-observer/`,
`deadline-stock.json` and `deadline-key-after-uninstall.json`.

### Settings listener port collision

On exact v74, a wireless-pilot setup boot reached CarPlay but failed to start
Open Connect Settings: `tcpsvd` reported `Address already in use`. There was no
listener on the expected port. The actual socket table showed MMUI holding an
established client connection from `127.0.0.1:35555` to Service Manager on
`127.0.0.1:9091`. The unit's ephemeral port range was **32768–61000**, which
included Open Connect's former fixed port, 35555. Checking only listening sockets
would miss this collision.

The candidate uses **127.0.0.1:15555**, below that observed range, for the same
authenticated local POST contract. During USB replacement of a verified live
35555 listener, it retains that endpoint for the current boot so cancelling UI
loading leaves the installed client usable. The next boot selects 15555. The
three-field listener record stays compatible; the USB client receives its port
as bounded launch data after actual socket ownership is verified. A Linux regression holds an established
outbound socket on 35555 while starting the Settings service and serving its
first request. Foreign occupancy of the new port still refuses publication.
Private evidence: `runs/carplay-speed-20261122/port-collision-proof.out`,
`mmui-session-diagnose.out` and `port-fix-service-tests.log`. This setup failure
preceded the timing trial; it is not a measured MMUI-affinity performance result.

### Developer UI and maintenance version identity

CI [44856371233](https://github.com/aeharding/open-connect/actions/runs/44856371233),
source `356cd7e`, rendered a normal thin Developer options title with only UART,
SSH and Import public key. Native enable dialogs explain the restart requirement;
there are no passive list rows or always-visible startup-state header. A normal
SD update, restart, completion and Open settings passed. All 34 runtime files
matched CI. UART cancel, key import with the full fingerprint, and SSH
Enable/save/off passed through virtual commander input, with verified target
bytes and physical root read-only. This does not repeat access-startup qualification.

The version in a maintenance client's status previously identified that running
client, not necessarily the installed package. CI
[44857345909](https://github.com/aeharding/open-connect/actions/runs/44857345909),
source `17b5715` / 0.3.0-dev.4, reports the current snapshot's verified package
version separately. Before any update, its actual status showed source dev.4 and
installed dev.3, and both the native screenshot and physical panel showed those
From / To values with the warning intact. All 34 staged files matched CI.
The normal dev.3 → dev.4 update then restarted automatically into boot
`5ce1f885-3fb1-4f5f-a714-67ea7d378f66`, with both version identities dev.4,
all 34 runtime files matching CI, saved access choices/key retained and physical
root read-only. Completion and Open settings passed. Normal Settings Uninstall
from this off-access startup restarted into stock code; independent verification
matched all 19 intake hashes and metadata, the original login inode with one link,
absent touch NVRAM and product/runtime state, stock mappings and stock Opera
entry, with root read-only. Raw verification SHA-256:
`692f3db7436bfe347cbbb52af0a80d969759eed071cccdad3260e1bb4d096dfb`.
The owned SD test public key was removed separately by its hash guard.
These are virtual-controller and software-restart checks, not physical-input,
matching-car or exhaustive power-loss qualification.

Unavailable identity is explicit; the renderer does not substitute its target
version for an unknown installed version. Host checks also cover same-version
reinstallation and older responses without the added field.

Separate synthetic host checks informed the [plugin proposal](extension-architecture.md):
stacked wrappers using the current Settings helper could retain or resurrect a
removed participant, and a conflict-free text merge could produce an invalid
cross-reference. These are host counterexamples, not tests of a CMU plugin API.
Supporting records remain private under runs/developer-ui-20261120/,
popup-* and version-* in runs/developer-options-20261120/, and
runs/plugin-architecture-20261120/research.md. Earlier trials retain their actual
source and artifact identities.

## V74 installer port and native code placement

Fresh intake on **74.00.324A / cmu150_NA** matched the extracted originals.
Both board GPIOs read 0 and the running Service Manager selected `sm.conf`.
The port preserves Mazda's board decision and composes both `sm.conf` and
`sm_WCP.conf`, rather than forcing one profile.

The native library has no file padding after its RX segment at `0x6f79c`.
The port inserts one `0x8000` alignment interval there, moves the original file
tail, and updates the affected file-offset metadata with static linker-emitted
words. Original virtual addresses and symbol values stay fixed. Original section
bytes stay fixed except for the verified call-site word; the authored payload
extends RX into the available virtual-address gap below
`0x70000`. Standard Clang/LLD/objcopy produce the code and replacement words;
the maintained shell composes them with this unit's hash-verified original.
Independent host comparison checked every original section, symbol and program
header. On the first installed boot, the loader mapped the composed UIA and MMUI
libraries at their expected offsets with the physical root read-only.

That first boot still displayed the disclaimer: the initial adapter intercepted
the helper call at `0x83d4` in `UIA_SYSTEM_FocusChangeCallback`. Ordinary events,
including ShowDisclaimer, instead reach `UIAHLP_ProcessContextEvent` from
`UIA_SYSTEM_EventCallback` at **`0xbfb4`**. Its machine/context arguments resolve
to `0x83dac` and `0x77d48`, and its nested event ABI matches the wrapper.
The corrected adapter uses this ordinary-event call. On its next boot, the native
trace went directly from Intro 1023 to Home 1015 and logged successful logo-service
cleanup. A successful load alone had not established a working bypass.

That correction exposed a separate visible failure: the new looping-logo surface
still covered Home and the completion dialog. The paired renderer had sent
`DisposeIntroVideo` after its transition, and the native logo state read 0, but
v74's separate `NEWLOOPLOGO_SURFACE` was still running. Mazda's Disclaimer outgoing
callback also sends `NotifyDisclaimerEnd`; its native handler stops the process
named by `/var/run/newlooplogo.pid`. After checking that PID's actual splashplayer
identity, sending that OEM event once exposed the completion screen. This was a
manual mechanism check, not a clean startup pass. The maintained Intro completion
callback now emits both events, in order, after the replacement screen completes.
Its next update/restart reached visible completion without intervention: native
logs recorded the bypass, the renderer emitted both events, and camera footage
showed the completion dialog without the looping logo. Both preferences were
retained. This is one startup result; repeated-start and recovery qualification
remain separate checks.

The first composition attempt exceeded the API response deadline while copying
the native file one byte at a time. Its orphaned composition finished, but no
transaction record or target changes followed. Reconciliation verified stock
startup/metadata, absent touch NVRAM and the same boot. Buffered prefix/tail
copies removed that bottleneck. The next attempt stopped before writes because
the dependency-name validator rejected `sm_WCP.conf`'s underscore. The corrected
lookup keeps the exact known-root-path mapping and rejects unknown names.

Installation, automatic restart, completion, Open settings and the touchscreen
radio page then ran on v74. These are local-build,
host-staged payload trials, not physical USB-insertion or CI-artifact qualification.
Normal Settings Uninstall on the paired-renderer candidate restored startup and
touch NVRAM, deleted the product state, and restarted into stock native mappings
and frontend. All 19 initial file hashes and metadata matched the final intake;
the physical root was read-only and no product runtime or startup stage remained.
Private originals, host checks, compiled ARM assets, failed attempts, camera/UART observations and
restore preflights remain in `runs/v74-release-20261120T064850Z/`.

### First v74 CI bundle

[CI run 44703590719](https://github.com/aeharding/open-connect/actions/runs/44703590719)
built version 0.3.0-dev.1 from source 1850c73. The reviewed port merged in
[PR #90](https://github.com/aeharding/open-connect/pull/90). The public payload
manifest hashes to
f8b88d7de32759498b98498f8f6862abe6b06c35370ce0ea063a73af2c6951de.
Its compiler outputs differ from the local build, so local results were not
carried over as CI qualification.

Host staging launched this bundle's normal session from empty product state.
Install, automatic restart, native bypass, both OEM cleanup events, visible
completion and Open settings passed. All installed payload hashes matched CI;
the backend adds a per-installation INSTANCE, so the durable package ID differs
from the public manifest. The selected native mappings used the composed RAM
files, dependencies and originals verified, and physical root stayed read-only.
The initial boot budget was 2. Factory Default and Allow in the touchscreen radio
page committed absent and disable NVRAM respectively. Back returned to the list;
Show on the disclaimer page committed warning preference 0. A software restart
preserved the choice and loaded the original native mappings. Its trace entered
Disclaimer, while the camera showed the looping logo through to Home; this does
not qualify a visible warning. Normal Settings Uninstall then restored all 19 input hashes/metadata, absent
touch NVRAM, original mappings and root read-only; product/runtime state was gone.
That fully uninstalled stock boot also traversed Disclaimer while the camera
showed the logo through to Home. No introduced display difference was established;
a visible warning remains unqualified under other startup conditions. Physical touch and commander
operation are separate unqualified checks.

A second fresh installation of the same CI payload reached completion with both
features. Done returned to Home. The next software restart kept the same selected
snapshot and preferences, loaded the composed native files, cleared both startup
video layers and reached unobscured Home. The durable budget fell from 2 to 1, then to 0 on the next selected start;
reaching Home did not renew it. After unobscured Home on that last attempt, a
single guarded TERM to the verified Opera PID/start triggered Mazda's configured
watchdog reset. The following kernel loaded original native/frontend paths,
restored the saved absent touchscreen key and kept budget 0 with both choices
preserved. No selected marker remained and physical root was read-only. The
camera showed stock Home. This is a controlled frontend-failure case, not a
spontaneous product failure or proof of every startup failure. A subsequent 30.020-second ACC-off interval and new kernel renewed the exhausted
budget and selected both saved choices, leaving budget 2 and NVRAM disable with
physical root read-only. No supply commands were sent. The camera reached Mazda
Home and the ordinary Enable Apple CarPlay dialog. Selecting Agree through the
virtual keyboard established a wired session and visible CarPlay dashboard with
both Open Connect features selected. A deliberate Right input changed visible
focus; the normal long-Home event returned to Mazda. This is one projection/input
smoke test, not physical controls, audio, charging, timings or long-term reliability
qualification. Relay, UART and camera closed cleanly. Transaction-interruption
tests remain separate checks.

One controlled supply-output interruption then tested a durably prepared touch
preference transaction before target changes. The new kernel reconciled it to
active with touch 0, warning 1, absent NVRAM and root read-only. Voltage/current
setpoint bits were unchanged. Record recovery passed, but startup did not: the
logo covered the display through the observation, and neither renderer cleanup
event appeared despite the native Home transition.

A read-only snapshot found the correct hook loaded, with the framework idle on
CarPlay's enable dialog beneath the logo. Thus file presence and native Home
were insufficient. The outgoing-Intro notification had not delivered cleanup.
The new candidate observes the OEM completed incoming-template callback instead,
delegates it unchanged, waits through startup templates, leaves Disclaimer's
cleanup to stock code and restores the prior callback after handoff. The private
regression executes the actual BaseApp/frame-completion code without an outgoing
Intro template and with CarPlay focus; it rejects the old implementation.

After preserving the failure, one manual pair of OEM cleanup events uncovered
the enable dialog. Agree and long-Home returned the unit to normal use so the
maintained update could be tested. This recovery is not a clean startup pass.
The local incoming-frame candidate then updated with preferences retained and
reached unassisted completion. Repeating the prepared touch 1-to-0 supply-output
interruption recovered the record and reached the visible CarPlay enable dialog,
with both cleanup events and no intervention after power-on. Touch 0, warning 1,
absent NVRAM, budget 2, selected code and root read-only were verified. This is a
local-build result under frame-local/; reviewed CI qualification and broader
release checks remain in progress.

The incoming-frame correction was independently reviewed at `ba941122` and
merged in PR #91. Its actual [CI bundle](https://github.com/aeharding/open-connect/actions/runs/44716935060)
has public payload-manifest SHA-256
`dc2c88ac78dba5ca9a11f8c453331bb3bfcfd554a1d5667aa5280e52f08cb019`.
A fresh host-staged installation reached completion and Open settings remained
stable for the 45-second observation. All 32 public payload digests matched;
only the private installation INSTANCE was added. Both touchscreen choices
committed the expected NVRAM values. This is new-artifact evidence, separate
from the earlier CI bundle and local candidate.

On the local candidate, an intentional external touch-NVRAM edit made normal
Settings Uninstall refuse with “Nothing was overwritten.” The external value,
record and startup bytes were unchanged. After independently undoing that owned
test edit, the maintained transaction primitives restored startup and touch state
and deliberately stopped before cleanup. A stock reboot verified all 19 original
hashes/metadata and original mappings while the removed-state record remained.
The new CI payload, staged independently in RAM, recognized that retained state.
Choosing Uninstall finished cleanup and restarted; all product files, backups
and the record were absent, all 19 originals still matched, and physical root
was read-only. This qualifies that controlled stop and compatible payload handoff,
not arbitrary interruption points or physical replacement-USB insertion.

The same CI installation then passed the prepared touch 1-to-0 supply-output
interruption: active record, no pending operation, touch 0/warning 1, absent
NVRAM, budget 2, selected native files and physical root read-only. Both cleanup
events appeared and the camera reached the ordinary CarPlay agreement dialog
without intervention after power-on. Supply voltage/current setpoint bits were
unchanged. The phone and CarPlay hub appeared in the host USB inventory after
this full power cycle. Their absence from an earlier host inventory was initially
misclassified as disconnection; the role comparison below supersedes that
interpretation. Neither inventory qualifies charging or USB reliability.
New-artifact evidence is under runs/v74-release-20261120T064850Z/ci-ba941122/.
Agree then opened the wired CarPlay dashboard, a virtual Right input changed
visible focus, and the normal long-Home event returned to Mazda. These results
use touch 0/warning 1 after recovery; they do not establish physical controls,
audio, charging, timings or long-term projection reliability.

Reinstalling that same CI bundle preserved touch 0/warning 1 and reached
completion. Show saved through the normal radio page and the following boot
loaded the original native files; the camera again showed logo through to Home,
as in the stock comparison. Returning to Allow/Skip through the menus selected
both features across three software starts, with attempt counts 2, 1 and 0.
A 2.014-second ACC off/on interval at count 1 kept the same kernel and a
byte-identical record. After the last selected start reached the ordinary
CarPlay agreement dialog, one TERM to the verified Opera process triggered
Mazda's watchdog reset. The next kernel used original native/frontend paths,
restored absent touch NVRAM and retained both preferences with count 0.
A subsequent 30.014-second ACC-off interval and new kernel renewed the budget
and selected those preferences, leaving count 2 and NVRAM disable. Neither ACC
trial sent supply commands. These are controlled recovery cases, not universal
fault detection or physical touchscreen qualification.

With both choices selected after renewal, wired projection, a virtual focus
change and return to Mazda passed. A deliberate external change from NVRAM
disable to enable then made normal Settings Uninstall refuse. Readback verified
that the external value, startup and record were unchanged. After independently
undoing that owned edit, normal UI Uninstall restored all 19 intake hashes and
metadata, saved absent NVRAM, original native/frontend paths and root read-only;
all product files, backups and runtime state were gone after restart. These are
results from the reviewed CI payload, separately preserved under its conflict/
and uninstall/ evidence directories.

### Display-off startup and USB role on v74

A matched stock/selected comparison used Settings → Display → Turn Display Off,
then one sustained ACC-off interval and a new kernel. Stock used 30.018 seconds;
the same reviewed CI bundle with Allow/Skip used 30.017 seconds. Both retained
the blank screen after the startup logo. Read-only observations of the exact
native display-mode globals agreed: current/last mode changed from 1/3 before
the cycle to 1/1 afterward. The normal OEM `DisplayOffGUIActivity` event woke both
to unobscured Mazda Home, with mode 3/1. The selected boot retained OEM GUI
initialization and emitted both `DisposeIntroVideo` and `NotifyDisclaimerEnd`.
No process memory was written and no post-start cleanup intervention was used.

A further normal ACC cycle from the awake state restored the original
saved mode 3 in both configurations, confirmed as current/last 0/3 in a new
kernel. Normal Settings Uninstall after the CI trial again restored all 19 intake
hashes/metadata, absent touch NVRAM and original native/frontend paths, with no
product state/runtime and physical root read-only. This qualifies the
blank display-off option and software wake under these conditions, not physical
controls, audio or every last-app route. Private evidence is
under runs/v74-release-20261120T064850Z/startup-routes/, including
stock-display-off.json and ci-display-off.json. These are correctness captures,
not timing measurements.

A separate matched case tested **Turn Display Off and Show Clock**, using
30.014-second stock and 30.016-second selected ACC-off intervals. Both retained
the otherwise dark screen with time in the upper right, without a leftover
startup logo: native current/last mode changed from 2/3 to 2/2 across the new
kernel. Normal OEM software wake returned each to unobscured Home at 4/2.
The original `UIA_SYSTEM_UpdateDisplayModeOnDisplayOffExit` at VA `0x19e54`
explicitly maps blank-off 1 to 3 and clock-off 2 to 4; the different wake values
are expected stock behavior. The selected clock boot preserved GUI initialization
and emitted both video cleanup events. In both configurations, normal blank-off
and wake followed by another normal ACC cycle restored the original saved mode 3
(current/last 0/3). Private clock-startup/stock-clock.json and ci-clock.json link
the raw mode, ACC, camera and UART evidence under the same release evidence root.
Normal Settings Uninstall after the clock trial again verified all 19 original
hashes/metadata, saved absent touch NVRAM, original native/frontend paths and
root read-only, with product state/runtime absent and saved display mode 3 intact.
This adds the clock option under these conditions; physical wake controls,
audio, timing and broader last-app coverage remain unqualified.

A matched foreground wired-CarPlay case also restored the dashboard automatically
on stock and the same reviewed CI bundle with both features enabled. Stock used
30.021 seconds of ACC off and the selected case used 30.014 seconds; each started
a new kernel without post-start input or a consent action. Both retained cached
last-app type 6 and native display current/last 0/3. Hardware-camera observations
showed projection, with carrier 1 and fresh receive traffic; the selected boot
also emitted both video cleanup events. This establishes the startup destination
under these conditions. The planned usable-input comparison remains incomplete:
the raw/filtered arrow and filtered-wheel probes did not establish a visible
focus response on stock. It does not qualify physical controls, audio, charging,
timing/RAM or native wireless CarPlay. Private last-app/plan.json and
stock-acc/result.json / ci-acc/result.json retain the original criterion and limits.

`LastAppType` is Mazda's coarse saved resume category, not an arbitrary
foreground app ID. `uiaSystem_CacheLastAppType` at `0xe610` groups Home,
Communication and Settings under **Other (6)**. Their sharing that value is not
a persistence failure. **DriverInfo (3)** covers `ecoenergy` and `idm`; ordinary
Maintenance (`schedmaint`) is outside that whitelist. A running cached value
need not reflect a newly foregrounded app until Mazda's shutdown cache/save path
runs. Confirm the saved category on the next boot and observe the actual screen.
The no-TAU Fuel Economy entry uses `SelectEcoEnergy` with no audio source, making
it a distinct available startup-continuation case. Private source anchors and
normal restoration to Other are in release-batch/lastapp-handoff.txt under the
same release evidence root. Earlier type-6 wired captures retain their original
scope; they do not qualify DriverInfo or startup audio.

The current OEM-only bundle subsequently passed a matched DriverInfo check.
Fuel Economy Monitor was foreground before each normal sustained ACC shutdown.
Allow/Skip and installed Factory/Show each booted a new kernel, read saved
category 3 and returned to the actual Fuel Economy screen. Display mode stayed
0/3. Skip loaded the selected RAM native module and live LVDS configuration 0;
Show loaded the original native module and configuration 1, with the warning
visible in the camera record. This compares the installed feature choices,
not a fully uninstalled stock baseline. It adds DriverInfo continuation coverage
without qualifying tuner/audio startup, physical controls or performance.
Private release-batch/driverinfo-comparison.json links the captures. An initial
read helper chose a path from file presence and failed; the corrected reader
used actual mappings, without repeating the startup.

Before the earlier type-6 wired cases, fixture setup needed recovery: one stock
supply-output reset recovered its inactive projection link, and a separate normal ACC cycle
after the CI installation completed recovered unreachable bench Ethernet/SSH.
Voltage/current settings were unchanged; Install was not repeated. The latter
boot showed the Ethernet adapter, DHCP client and listening SSH server, but no
lease result was captured before recovery. Its cause remains unresolved. These
setup interventions are separate from the subsequent unassisted startup results.
Normal Settings Uninstall afterward restored all 19 intake hashes/metadata,
absent touch NVRAM, original loaded native/frontend and display 0/3 in a fresh
stock kernel, with no product state/runtime and physical root read-only.
Private last-app/uninstall/qualification.json records closure; all 19 observers
completed with closed handles and all 173 sealed artifacts matched their manifests.

The earlier missing-phone interpretation was premature. Fully stock live wired
CarPlay accepted a virtual Right input while the phone and bridge were absent
from the host USB tree. At that checkpoint `usb0` was UP, associated with
`fsl-usb2-udc/gadget`, and had received about 50.8 MB. Together with the live
projection/input result, this shows that host enumeration alone cannot establish
phone disconnection. Interface presence or cumulative counters alone would not
prove a current working connection either. The original inventories remain
preserved; startup-routes/usb-role-reconciliation.json records the correction.
This is separate from the earlier demonstrated logo-cleanup defect.

A bounded OEM Settings check temporarily disabled Apple CarPlay and used a quick
ACC cycle to expose the phone/bridge in host mode. The original enabled checkbox
was then restored and visually verified before the CI display-off installation.
Even in that verified host-mode view, the intended SanDisk drive and a removable
storage volume were absent at that checkpoint. The later [USB and SD
qualification](#v74-usb-launch-and-sd-bench-storage) used the owner-reinserted stick. The stock
cold/warm inventory comparison and buffered supply samples remain evidence of
those conditions only; they do not qualify charging or continuous reliability.
The normal long-Home event also returned stock CarPlay to its last Mazda app
(Communication in this check), so it must not be treated as an unconditional
request for the main Home screen.

The earlier CI trial's private evidence remains under
runs/v74-release-20261120T064850Z/ci-1850c73/, including source/run identity,
checksums, guarded actions, camera/UART observations and readback. This is not
physical USB-insertion qualification or a published release. A first read-only
intake helper omitted its D variable and failed before any write; a corrected
helper completed the checks. Startup SSH probes before network initialization
failed; the pinned connection returned after DHCP. Neither failure is counted
as a product failure or an uninterrupted observer pass.

## OEM-only bundle regression

After retiring the wireless-mod allowance, CI **44798623680** / source `14919e1`
passed fresh install, automatic restart, completion, Open settings and normal UI
Uninstall through the unchanged loader staged on SD. All 32 public entries
matched the durable package and runtime; INSTANCE was the sole addition. Both
preferences were selected, and the native bypass executed. Removal restored all
19 intake hashes/metadata, absent touch NVRAM, original loaded code and root
read-only in a new kernel. The ZIP SHA-256 was
28181c1058ba9c440b015e35339a3459a72753ea78ed078ac172d0e407d4f49a.

Opening Communication before a stock warm restart did not establish another
saved last-app case: startup still read LastAppType 6 and reached Home. Stock
logs entered Disclaimer, but the corresponding camera sequence showed the logo
until Home; a visibly displayed stock disclaimer remains unqualified. The stock
warm restart also left the projection link inactive. A separate output-only
reset restored the link, followed by normal long-Home to foreground CarPlay.
This does not establish a product reliability improvement or an audio result.

Private supporting records are under
runs/v74-release-20261120T064850Z/oem-last-app/: ci-identity.json,
installed-qualification.json, uninstall-qualification.json and the raw observers.
Earlier captures keep their actual source identities.

On a later current-bundle trial, Factory/Show visibly displayed the warning
after normal ACC shutdown/start and after the OEM SYSTEM `GenericReboot(0)`
operation. The original native route and all saved source files/metadata were
verified. A low retry budget renewed correctly across the actual ACC startup.
The first relay attempts occurred while the owner's override held ACC on; native
GPIO observations stayed high and no new kernel resulted. After the override was
removed, native ACC OFF/save logs and a new flag-[0] boot established the actual
shutdown/start. The failed SSH read during shutdown is retained separately.

This explains the older warm-reboot result. `init_cmu` reads
`/data/unexpectedshutdownflag`; a nonzero value selects the higher recovery-logo
surface. The renderer can enter and leave Disclaimer beneath it. Normal ACC
shutdown clears the flag, as does the normal OEM GenericReboot request with
flags exactly 0; `/sbin/reboot` bypasses that OEM request. The controlled reboot
saves settings/stops services and resets the VIP before restarting. Its success
is not physical ACC, standby-current or retry-renewal evidence. No direct flag
write, player kill or factory reset was used. Private source anchors and captured
outcomes are in release-batch/power-route-handoff.txt, oem-show-v2-observer/ and
show-acc-after-override/ under the release evidence root.

## Touch input and CarPlay on v74

The [v74 porting record](cmu/firmware74.md) pins the analyzed files and maps the
startup, disclaimer and renderer changes needed for the single-baseline move.
It also provides the replacement's read-only intake and qualification sequence.
The native payload requires an exact state-machine and executable-layout
adapter; this image has no file padding between its executable and writable
system-UI segments.

The 74.00.324A NA firmware has two places to test. Mazda’s LVDS display service
checks a restriction before forwarding physical touch events. It has a
display-specific setting in nonvolatile memory. CarPlay also receives a
restriction signal and sets the phone’s limited-UI mode. The firmware alone
doesn’t tell us what a user will see when only the display setting changes.

On the exact v74 LVDS executable, `LVDS_GetTouchEvents` at `0x37f48` reads and
validates the controller response before checking the NVRAM-derived
`g_SpeedRestrictionConfig` and the current speed-restriction state. When both are
nonzero, it suppresses the press report; it can still send a release. Otherwise,
it forwards the report. The relevant gate is at `0x38120`–`0x38144`.

Mazda's `TouchSimulation` service takes a different path:
`LVDS_TouchSimulationEvents` at `0x3a068` writes synthesized reports without
passing through that gate. Its dispatcher does not add the missing speed check.
Injecting Linux input events is also downstream of the LVDS filter. These
interfaces can operate the UI, but successful clicks alone do not qualify the
touch-enablement feature under restriction. Software qualification needs to feed
reports before this gate and distinguish press suppression from release cleanup.

An owner-authorized isolated probe then exercised the actual ARM parser/filter
on the CMU. A private copy had an exit guard in place of service startup; a
temporary preload substituted the controller response and suppressed logging
and notifications. The filter, release sender, NVRAM reader and speed
setter/getter remained byte-equivalent to OEM code. Reports went only to a
private pipe. Independent native review checked the startup ABI and isolation.

With the actual NVRAM setting absent, unrestricted controls passed and all three
restricted presses were suppressed. The maintained setting primitive changed
absent to disable; the real OEM reader returned 0, and all five reports passed,
including the three restricted presses. The saved independent primitive restored
the absent setting, and restriction blocked presses again. All **15** samples
passed. The live LVDS process, configuration and speed state stayed unchanged;
the temporary executable/helper were removed. All 19 original files/metadata
still matched, and actual CarPlay remained visible.

This qualifies the software filter under a declared process-local speed
restriction. It does not establish physical-controller delivery, actual vehicle
motion, CarPlay's separate limited-UI behavior or performance. Supporting record:
runs/v74-release-20261120T064850Z/oem-last-app/filter-qualification.json, with
raw trial output, byte-equivalence checks and independent review beside it.

Separate stationary UI tests used the existing `com.jci.lvds.TouchSimulation`
method through host `gdbus` and a loopback-bound owner-SSH TCP forward to the
OEM HMI bus on port 3001. Its input is `(y(qq)(qq)(qq)(qq))`: a contact count and
four unsigned coordinate pairs. Press and release must be serialized; the
asynchronous dispatcher shares one event buffer. Wait for
`TouchSimulationStatus(1)` before sending the matching release. An acknowledgement
alone does not establish a visible response.

Actual camera/native evidence confirmed Home → Communication → Home, and a
Virtual Keyboard Right event changed Home focus. A CarPlay Mazda-app tap at
`(400,240)` also returned to native Home. A bounded read of the already-enabled
CarPlay consumer captured pressed then released state; the phone's native-UI
request and the visible transition corroborated delivery. An earlier `(400,260)`
attempt had no visible effect. Both coordinate and dwell changed in the successful
trial, so its cause remains unresolved. Source analysis shows CarPlay converts
raw coordinates differently from the native UI. Its advertised `TouchScreen`
D-Bus handler is a stub; the working route uses filtered multitouch input.
The optional LVDS touch FIFO is diagnostic capture, not this projection route.
These are software-generated stock UI inputs, not physical-controller or motion
qualification. Private supporting records are in
runs/v74-release-20261120T064850Z/touch-ui/, including ui-results-current.json,
projection-touch-handoff.txt and the corresponding camera/UART captures.

The current bundle repeated the UI checks with Allow/Skip active after a normal
ACC start. The CarPlay Mazda-app tap, native Communication, Back and Virtual
Keyboard Right all produced their intended visible results. The live LVDS
configuration was 0, with stationary restriction state 0. This adds active-feature
UI regression coverage; it still does not reproduce motion or physical controls.
Private release-batch/active-input-qualification.json links the paired input,
producer signals, actual camera and native logs.

The fresh-SD maintenance cycle then completed normal Settings Uninstall after the
second package had been installed and exercised. Both owned package/state trees
were removed. All 19 intake hashes and mode/UID/GID matched independently; absent
touch NVRAM, original loaded native/frontend and root read-only were verified.
A subsequent normal stock ACC start restored the visible warning, live LVDS
configuration 1, saved Other (6) and display 0/3. Actual wired CarPlay was returned
to the panel with normal long-Home. The final stock audio-helper read was false.
Private release-batch/uninstall-qualification.json and final-stock-qualification.json
link those closure records.

A separate host UI-readiness mistake toggled Mazda Tool Tips and VR Examples
before the intended page opened. Recorded checked states were restored and
verified before continuing; product preferences were unchanged by that attempt.
Subsequent input followed a visually confirmed Open Connect page, and uninstall
navigation waited for its exact row and an idle framework. Failed guards,
deadlines and the unsuccessful software gadget reset remain in the private
captures, separately from successful feature/startup results. None establishes
a CMU feature failure. All 49 new UI/batch observers are sealed with closed
handles and 472 matching artifacts; six preserve incomplete outcomes rather
than being counted as successful checks. See release-batch/capture-validation.json.

On the stationary replacement bench, first verify that stock touch works in
Mazda’s menus and CarPlay. Then establish a controlled condition that reproduces
the stock restriction. Compare both screens under that same condition before
the change, with the display-specific change active and after undo. Record
the original setting, including whether it was unset. [Touch investigation](https://github.com/aeharding/open-connect/issues/60)

## V74 USB launch and SD bench storage

The same reviewed CI 44716935060 / source `ba941122` bundle passed a removable-USB
install, automatic restart, completion and Open settings on exact 74.00.324A NA.
For that install, software reauthorization of the identified SanDisk caused Mazda's
normal update scanner to launch `open-connect/run.sh`; SSH did not start the
installer. A separate owner-performed physical insertion, after full uninstall,
also opened the correct Install prompt. Its observer sent no UART input and ran
only a read-only readiness check. The firmware log recorded the mass-storage
attachment, root auto-update marker and USB session source. The prompt was then
cancelled without a second installation. These are separate entry checks, not
USB insertion timing measurements.

After the installed boot with USB present, the active USB runtime held the 32
public manifest entries. The durable installed package held those same entries
plus its private INSTANCE; its manifest hash matched the package ID. Treating the
public USB runtime as that private package caused an initial host-verifier
assertion, not a payload mismatch. Another runner guard stopped after USB OFF
because the device hides its serial while unauthorized. Fresh evidence confirmed
OFF and no ON transmission; a separate guarded ON completed once. Both failures
are retained without repeating installation or rewriting their captures.

A spare 256 GB SD card initially used exFAT and did not mount. After the owner
formatted it as FAT32, read-only access passed, and a later boot mounted it at
`/tmp/mnt/sd_nav`. The current loader accepts USB-style paths and its root trigger
does not search that navigation path. For **bench testing**, a temporary bind
mount at `/tmp/mnt/sda1` and a guarded invocation of the unchanged loader opened
the maintained maintenance dialog from the SD copy. All 32 payload entries
matched the same CI artifact. No firmware/product changes, root launch markers
on SD or new automatic service were needed. The mount alias expires on reboot;
this does not establish native SD auto-launch or a supported owner SD installer.

The owner then replaced the original USB stick with the iPhone. With both
features still selected, the actual panel showed the CarPlay dashboard while
three SD manifest reads succeeded and Ethernet SSH remained connected. Fresh
projection traffic and Ethernet counters increased during those reads. This
establishes one live CarPlay/SD/Ethernet coexistence case, not physical input,
audio, charging, timing/RAM or continuous reliability.

Normal Settings Uninstall, with the original USB physically absent, restored
all 19 intake hashes/metadata, saved absent touch NVRAM and original loaded
native/frontend in a new kernel, with no product state/runtime and physical
root read-only. A later restored-stock software restart left the projection link
inactive; one bounded supply-output reset restored the link. This separate stock
fixture failure does not establish an Open Connect or SD cause. One normal
long-Home then showed the dashboard, with fresh projection traffic, successful SD
reads and Ethernet. Its initial readback used a nonexistent interface name; a
fresh read-only observer completed without resending input. Voltage/current
setpoints remained unchanged. Private evidence is under
runs/v74-release-20261120T064850Z/usb-resumed-20261120T162005Z/:
plan.json, installed-payload-validation.json, sd/viability.json,
physical-usb/qualification.json, uninstall/qualification.json and
stock-link-recovery/qualification.json link the cases.
Raw observations remain private; the SD bench path is separate from qualification
of a distinct replacement USB drive.

## First reproducible startup comparison

The [November 21 stock/candidate batch](startup-comparison.md) retains five
accepted starts per condition, with local pre-SSH resource collection and
camera/UART coverage before ACC-on. Open Connect 0.3.0-dev.4 / source `3713f24`
reached the visible Home and wired CarPlay milestones later, with higher CPU and
similar free RAM. The blocked order does not isolate the cause. Three excluded
candidate attempts retain their original retrieval/foreground/cancellation
outcomes; none is evidence of a CMU boot failure. Numeric samples, I/O endpoints,
frame bounds and immutable reproduction source are linked with the result.
Normal UI uninstall plus independent observer restoration verified originals,
stock loaded code and read-only root. Private supporting records are under
`runs/startup-comparison-20261121/`; raw capture collections remain private.

## Native logging configuration lifetime on v74

On exact **74.00.324A NA**, `libjcicommon.so` uses a global RAM logging override
at `/tmp/common/log/settings.txt`, separate from the physical default at
`/config/common/log/settings.txt`. The inspected native initialization path also
recognizes a per-process RAM settings filename. This firmware behavior is used
by the development candidate's [Base optimizations](startup-optimizations.md);
production and vehicle qualification remain separate. The original library SHA256 is
`637cc53cd0621ec7fed24be2519b3e208191dd22954d2442d70e854413874b0d`.

**Observed:** supplying Warn after startup left all 83 existing native contexts
at Info. A separate newly spawned read-only SM client, with an original getter
probe, reported Info → Warn → Info → Info as the RAM override was added, changed
and removed. Cache/enabled getters stayed 1. The probe was loaded only into that
new client; no running service was injected or modified.

Supplying the same override from a temporary stage-1 hook before ordinary service
startup then produced 74 initialized contexts with current/normal Warn and peak
Info, seven earlier initialized contexts still at Info and two uninitialized
contexts. A later primary block-end read found 73 Warn/eight Info/two uninitialized,
with `L_settings` also initialized at Info. Those counts describe their particular
reads, not a fixed whole-system split for every startup or
all diagnostic sources. Existing services cache their initial level; adding or
removing the file alone does not qualify a running policy change or restoration.
Restoration requires a fresh original startup and loaded-state verification.

The original Info configuration, service files and library remained unchanged.
Read-only state inspection used the exact mapped library, PID/start identity and
initialized logger PID. The original getter/read probes and hook are available
in [experiment source 173a839](https://github.com/aeharding/open-connect/tree/173a839d3a0f225b1d32fb2ba34c74ffe3f172c2/cmu/bench);
the [comparison method](logging-comparison.md) keeps mechanism evidence separate
from timings. Supporting records are `startup-mechanism-result.json` and
`fresh-process-mechanism.json` under private `runs/logging-prefilter-20261121/`.
OEM inputs, compiled OEM dependencies and raw process reads remain private.

The installed dev.7 candidate publishes the Warn file only for a selected Base-on
boot, after ordinary feature preparation. It checks the exact physical Info file
and common library first. Base off skips publication; exhausted-budget fallback
returns before it. A failed publication clears the selected marker. Existing RAM
resources are refused rather than adopted, replaced or deleted. These failure
paths have host checks; the installed on/off paths have separate
[CI-bundle qualification](base-comparison.md#maintenance-and-restoration-qualification).

**Observed tooling constraint:** this CMU's BusyBox 1.19.2 `ln` has no `-T`.
An existing or racing destination directory can change ordinary `ln` semantics.
The existing native flush helper's small link mode instead calls ARM's `link`
syscall directly, atomically refusing any existing destination. The Warn source
is an owned staging file in the same RAM directory; cleanup removes only that
staging name. This avoids overwriting another provider or linking inside its
directory. Actual ARM publication succeeded on the CI-built candidate; independent
host probes also checked existing files/directories/symlinks and a late directory
race. Supporting records are `link-capability.out`, `reinstalled-verified.out`
and `review-base.md` under private `runs/base-optimizations-20261121/`.

## Wireless timing clocks and bench Ethernet fallback on v74

**Source-backed, 74.00.324A NA:** `/etc/syslog-ng.conf` constructs native log
prefixes with `r_jci_log_tstamp`, using `R_DATE` and removing the date portion.
The [syslog-ng macro documentation](https://support.oneidentity.com/technical-documents/syslog-ng-open-source-edition/3.22/administration-guide/63)
defines `R_DATE` as reception time. A prefix near `00:00:55.000` is therefore
receiver wall-clock time of day, not a direct `/proc/uptime` sample or the exact
time a function executed. The original configuration SHA256 is
`fa6c51bac24de38f6a7e3e81a4a6ae7733ce4127a4424d1c3d467fad73448de7`.

The [wireless baseline](wireless-comparison.md) keeps these events separate from
camera/ACC and mapped kernel timings. Its fixed-event export requires a unique
new-boot syslog marker, ignores prior shutdown messages, keeps repeats and missing
events, and exports no log bodies or phone identifiers. Wall-clock calibration,
delivery buffering and drops remain limits; a native session event does not
establish visible projection, input or audio readiness.

**Source-backed:** `/jci/scripts/start_eth1_dhcp.sh` waits for Ethernet, runs
`udhcpc` with quit-on-lease and exit-on-failure options for ten attempts, then
adds a static fallback address and waits until the interface disappears. It does
not retry DHCP while the interface remains present. The original script SHA256 is
`4738ab12939b2dade5e5873d11931b7bc4acf02e29721f78e6062e454f2d1f25`.

**Observed:** Base-off wireless attempts 4 and 5 show the SSH listener starting,
Ethernet with no IPv4 address, and DHCP ending with “No lease, failing.” Attempts
1–3 obtain the expected lease. CarPlay is camera-visible in all five starts;
only the first three have retrieved resource traces and kernel-clock mappings.
Fresh ACC recovery restored the pinned SSH connection, without changing IP or
firewall configuration. This supports Ethernet DHCP failure as the missing-access
mechanism; why the DHCP exchange failed remains unresolved. It is not evidence
of a wireless CarPlay boot failure.

Supporting records are the five `rx.bin` captures, original fetch failures,
`network-uart-private.txt` extracts and `network-uart-counts.json` under private
`runs/wireless-enable-20261121/wireless-base-off/`, with separate recovery
observations. Raw logs and firmware sources remain private; the public comparison
retains the failed attempts and numeric observations.

## Native startup file metadata on v74

**Observed on 74.00.324A NA:** a bounded RAM-only candidate using the Linux 3.0
[ARM stat64 interface](https://github.com/torvalds/linux/blob/v3.0/arch/arm/include/asm/stat.h)
matched BusyBox's device, inode, size, mode, UID, GID, modification time and
change time for the GUI framework, LVDS service and a synthetic RAM file. The
104-byte ARM layout and architecture-specific open flags were checked against
the kernel interfaces. Streaming SHA-256 matched the pinned firmware files and
independent host vectors. This did not install a hook or change product state.

One subsequent ACC restart of the unchanged CI control preserved all ten sampled
metadata fields, including available timestamp nanoseconds, for eight inputs:
the two physical-root files, three persistent package files, composed UIA,
current config and baseline autostart. Checking the earlier sealed plan and
independently resealing the same source hashes both succeeded; the plans were
byte-identical. The record, preferences, physical read-only root and normal
wireless projection remained intact. The four-file SD probe was removed after
exact hash/count checks.

This supports metadata stability for those inputs across one kernel restart.
It does not establish a fast-path hit rate or startup saving. Matching metadata
does not prove uncopied file bytes are identical; full maintenance operations
(Install, Update, Uninstall, Recover, UART/SSH/Import and full `status`)
retain full byte hashes and selected runtime bytes must still be checked during
boot copying. For ordinary Settings preference `set` saves on v74, the owner
explicitly authorized a bounded native fast path (`boot-select seal-publish`
and `audit`) that byte-verifies the persistent helper and executed package
scripts against the boot-staged RAM manifest, all copied/rendered snapshot
members, rendered composed templates, `originals/mmui.xml`, `/jci/version.ini`,
and any newly added conditional `touch=2` or `base=1` (`ui-modules.tsv` VUI)
inputs, while relying on the read-only physical root (`ro,noatime`) and exact
ten-field `stat` pins for unchanged external inputs. Supporting records are
private `runs/native-boot-20261121/abi-result.json`, `abi-source/`,
`cross-result.json`, the single ACC capture and `cross-cleanup.out`.

The v74 NVRAM sysfs leaf `keys/lvds_speed_restriction` returned `disable` followed
by a terminal NUL byte (`64 69 73 61 62 6c 65 00`); ACC returned `31 0a`.
The native NVRAM reader must handle this driver convention separately from
immutable text files, while rejecting interior NULs or trailing data. A read-only
pre-install check recorded these bytes in private `sysfs-byte-intake.out`; it
changed no device state.

## Overlapping the native selector with Mazda startup

The dev.12 candidate uses one locked native worker across two exact autostart
anchors: before normal-mode setup and after its original one-second sleep,
immediately before board detection. An authenticated policy check samples ACC
and touchscreen NVRAM before releasing the worker. Remaining checks, selected
file staging and both durable record barriers overlap Mazda's existing work.
The original shell always joins that worker before choosing SM profiles. There
is no delayed shell recovery or second NVRAM read after release. Recovery stays
before Mazda's profile and HDCP/NVRAM jobs.

Both Base settings use this path. Warn is published before SM starts. Mazda's
earlier `cpugauge` job can initialize logging during the overlap; the owner chose
this tradeoff over adding synchronous Base-on delay. Three readbacks from both
initialized gauge and MMUI processes reported Warn in each checked Base-on pilot. Those observations
do not prove every possible initialization order.

A byte-identical inode or timestamp change refuses selection for that boot.
Only after all covered digests still match can it save a root-private request
for full verification on the next boot. The request names the current snapshot;
it cannot select files, change NVRAM or spend an attempt. The verified shell
reseals inputs and commits the authoritative record before removing a matching
request. Stale requests are ignored; corrupt bytes do not create requests.

UIA and the modified system-app script remain in their immutable, verified
package directory on persistence. Small RAM symlinks select them without
duplicating their contents in tmpfs. Native UIA mappings confirmed this path.
Independent installed-Settings Uninstall then restored the original loaded
UIA/MMUI, original startup and touch state, and removed both persistent and RAM
Open Connect directories. Private supporting evidence is
`runs/stock-parity-20261122/dev12-uninstall-stock-verify-retry.out` and
`dev12-installed-ui-uninstall-retry/`, at source `1ff3fe2` before the later
read-only hint/plan-verification fixes.

The [matched dev.12 comparison](stock-startup-comparison.md) on reviewed CI
`2fedfcdf` recorded zero join wait in all three Base-off starts, with native SM
`stage_1` median +0.085 s versus stock. Home was still about +0.397 s later,
shared-window CPU +0.831 percentage points and minimum MemFree 3180 KiB lower.
One separate Base-on warm restart confirmed zero join wait and three current
Warn readbacks each for MMUI/cpugauge; it does not qualify Base-on performance.
Unique allocated runtime tmpfs measured 408 KiB, with 208 KiB private pages in
the listener/ignition processes in one postflight. These observations do not
establish the no-overhead/no-unapproved-RAM target.

## Opera rejects block function declarations in strict code

The dev.9 CI candidate `06ae21f` reached native wireless projection, but its
installed Settings client did not initialize. The actual Opera engine rejected
`settings.js` with `FunctionDeclaration in Statement context` at line 393:
`function show` was declared inside an `if` block in strict code. Modern Node
accepted the same source. The resulting missing `OpenConnectSettings` prevented
runtime initialization and the maintenance prompt. That startup is retained as
a failed UI qualification attempt; its earlier visible timing alone cannot
establish the benefit of the complete working candidate.

Use a function expression in that branch. The maintained UI checks now parse
every installer JavaScript file as ES5 and reject declarations outside source
or function bodies, including legacy extensions Acorn otherwise accepts. The
intro property fragment is checked inside its object context. This is a host
syntax check, not an emulation of Opera or proof of hardware behavior.

During diagnosis, script loads issued directly inside a D-Bus `Navigate`
JavaScript URL did not complete. Deferring the same probe with `setTimeout`
loaded the OEM control and runtime and exposed the Settings parse error. The
existing USB session already defers its loader. Do not infer a file-permission
or URL-hostname defect from those immediate navigation probes. Private supporting
records are `runs/native-boot-20261121/ui-diagnostic-v6.out` and the preceding
failed UI observations; raw DOM and captures remain private.

The corrected `152bc77` bundle displayed the maintenance prompt and initialized
the installed client. Navigating away from completion nevertheless caused an
unrequested status read and an error alert. A warm loopback status read took
3.78 seconds; the same request through actual Opera XHR took 3.717 seconds,
leaving little margin under the installed client's four-second timeout. These
measurements do not prove the duration of the earlier failed request. Cancellation
now performs no backend action, and installed status reads share one twelve-second
allowance across retries. The transaction request deadline and rule against
retrying writes are unchanged. Supporting records are private
`fixed-status-latency.out`, `native-status-request.out` and the completion video
under the same run directory. This setup observation is not a primary timing run.

## SM service choices and composition on v74

The exact v74 SM service-attribute parser does not recognize
`delay_before_start`; it is not a supported process-start delay setting.
This was checked in `sm_ReadConfigServicesAttributes` at `0x5f0c0` in the
SM binary with SHA-256
`d442cefe28d6cc5d914ad661ce965f6ee644588cf89d8298a2be59a10852231c`,
also matched against the running bench's file. The factory `stage_vr` profile
passes `5s` to its shell wrapper, which sleeps before publishing its readiness
flag. That delay comes from the wrapper, not an SM XML delay attribute.

Both exact normal/WCP profiles declare Android Auto's `aap_service` and `jciAAPA`
as separate startup services. The bounded Android Auto pilot suppressed only
their `autorun` attributes, then independently restored both processes with the
reviewed control bundle. Android-phone and audio behavior remain unqualified.
DAB, TV and the two Stitcher leaves are a separate
[RAM candidate](service-pilots.md#four-discontinued-or-non-na-services).
The voice-delay experiment moved a resource burst and phone/voice lifecycle
readiness later without a projection/RAM gain; its original delay is retained.

The dev.10 source consolidates service selection, wireless argument changes and
the Settings worker in one composer over verified frontend templates. The
32-case exact-original matrix covers both boards and every Base, Wireless,
Android Auto and Pandora combination. With Base off and Android Auto on, all
eight outputs match the dev.9 composer byte for byte. Per-member checks reject
missing/duplicate stanzas and existing worker/edge claims. Both boards render
before transaction preparation, so a deterministic profile conflict does not
strand recovery or block Uninstall. These are source/host checks, distinct from
the pilot observations and installed lifecycle evidence.

Dev.9 writes five-field stock baseline/Uninstall snapshots and eight-field
active snapshots. Newer maintenance must retain the baseline identity and use
the verified target package's writer and renderer for pending old work. Merely
rebinding a package path leaves the newer shell functions in memory and is
insufficient. The new active preferences are bounded named data inside the same
snapshot and `OCBP1` plan, with the existing record as transaction authority;
see [the data contract](installer-development.md#services-data-and-composition).

The v74 BusyBox AWK parser treats `value (conditional)` as a function call,
including when whitespace separates the tokens. Host AWK accepted that
concatenation. The initial dev.10 maintenance attempt on `be66b573` refused before
prepare, leaving the exact dev.9 record, selected snapshot and baseline unchanged.
Constructing these strings in explicit steps passed a RAM-only target matrix:
all 32 profile hashes matched the exact-original host outputs, Services JSON
parsed, and malformed bit/key-set/UID cases refused. The maintained preferences
and composition suite also runs through BusyBox when available. This was an
installer compatibility failure, not a primary startup timing attempt.

The subsequent `8a4a22be` upgrade retained the stock baseline and selected the
dev.10 policy, but its first Android Auto save returned `plan_failed` before
prepare. The browser sent the correct request. In the full target backend,
`preferences_package`'s final `printf` returned 1 when redirected to `/dev/null`;
the isolated writer had succeeded. The writer now captures one `package_programs`
result that verifies the full manifest and every required interpreter/composer
member before executing target code. A guarded target preparation with that
change succeeded without changing the record or activating the new snapshot.

The exact `0b5a4af7` CI bundle then passed the actual Settings saves and restarts:
Android Auto off left Pandora running; Pandora off left both Android Auto members
running; restoring each and switching Base verified the four Base member states.
The existing stock-five baseline remained unchanged through the upgrade and saves.
This is live lifecycle evidence, separate from Android-phone/audio qualification.
Private supporting records are `runs/services-pilots-20261122/verify-reviewed-dev10.out`,
`verify-reviewed-aa-restart.out`, `verify-reviewed-pandora-restart.out` and `verify-base-off-setup.out` /
`verify-base-on-setup.out`. See the [complete-preset measurements](services-comparison.md).

A fresh extraction of that exact CI payload, manually launched from the same SD,
then passed independent UI Uninstall. The new kernel loaded the original UIA/MMUI,
SM and Opera paths; all seven checked Base/Android Auto/Pandora members were
running. The exact original hashes/modes, absent original touchscreen key,
read-only physical root and removal of installed product state/helper/runtime
were verified. Existing lab access and the independent startup observer remained.
Supporting private record: `runs/services-pilots-20261122/independent-dev10-verify-stock.out`.

## Base startup tuning and SM ready-flag lifetime on v74

The dev.14 complete-preset [comparison](base-startup-tuning.md) retains three
dev.13 and three dev.14 starts with Base/Wireless/Android Auto/Pandora enabled.
The complete dev.14 preset, including 4 KiB `ffx01` read-ahead, browser logging
and service scheduling, had lower shared-window read volume. This comparison
does not isolate read-ahead's contribution. Most of the higher MemFree
corresponded to a smaller file cache, rather than an equivalent reduction in
application footprint. Unique tmpfs allocations grew 12 KiB while
listener/ignition private pages and PSS were unchanged.

Only the six children of `stage_gap2` receive the new twelve-second gate, with
their original dependencies retained. A live gate started at native 35.341 s,
reported STARTED at 47.420 s and released `stage_gap2` at 47.420 s. SM logged
unlinking its ready flag at 47.436 s. The flag is consumed on normal worker exit;
checking for a persistent flag afterwards misclassifies successful readiness.
All six children and the separately checked updater, favorites, diagnostics,
USB, navigation and JVM services reached ready states. Stock Websockets and
OEM ELF bytes remain unchanged by this increment.

The selected page applies the small authenticated browser Warn override inline
after Mazda's original logging configuration, before the logger constructor.
There is no new persistent logging file/link to strand on compatible-media
purge. Native and shell selectors record unavailable queue tuning in bounded
RAM diagnostics after publication, without a blocking stderr write. The exact
composed set is checked by the target package before prepare and again at seal,
so an unlisted entry cannot strand a physical Settings transaction.

The maintained dev.13→dev.14 upgrade retained choices and the stock-five-field
baseline. A fresh Base-off/Wireless-off kernel had read-ahead 128 KiB, stock
thread masks, Info logging and no delay gate. Compatible dev.13 media's real UI
Uninstall then restored exact as-found paths/modes and original UIA/MMUI mappings
on a fresh stock kernel, with product state/helper/runtime absent and root read
only. The temporary measurement hook and files were removed independently.
Supporting private evidence: `runs/wave-a-20261123/` (CI identity, six captures,
live state, original-media UI, stock verification and observer cleanup).


## Applied source visibility and the System script boundary

On exact v74, disabled source visibility belongs to the boot page, independently
of disclaimer bypass. Dev.15 loads the OEM System script URL and intercepts
`_initApp` before `framework.init()`. It pins the exact applied disabled entries'
`appData.isVisible` getters false, ignoring later Visible assignments. The app
name is `aharadio`, not `aha`. This retains the OEM master array and USB_A index
12; deleting/splicing rows would break consumers of those indices. The same
page-owned hook attaches the existing IntroAnimation cleanup only when requested.

Live Presto checks confirmed the applied policy, late-Visible refusal and the
actual Entertainment list. During compatible dev.14 purge, a fresh dev.15 page
still loaded `file:///jci/gui/apps/system/js/systemApp.js`, connected MMUI and
kept DVD hidden with USB_A index 12. It was in IntroAnimation at eight seconds;
later Opera disappeared and the CMU rebooted without the planned explicit
restart. The preceding fault was not captured. This does not qualify a fully
usable manual page reload, nor establish the stock Websocket fatal-close branch
as the cause. Fresh stock restoration passed. See the [evidence and limits](services-expansion.md#build-controls-and-restoration).

Source/disassembly findings keep sparse VUI omission separate: this firmware's
`svcjcivui.so` ServiceInit opens `/jci/vui/vui_config.xml` directly; the presence
of a `-cfgxml` parser does not establish that this startup path uses it. The
planned sparse MMUI/VUI experiment is deferred until actual consumers and
retained destinations qualify. Private supporting records are
`runs/wave-a-20261123/wave-b-plan-review.md` and `runs/wave-b-20261123/`.

The subsequent Wave C inspection pins the VUI service at 95,537 bytes, SHA-256
`ba72171a04dcc264ff5f690ac25ac2b009624158499159cdb6aebb08a9ab34f4`.
Replacing only the 24-byte path at file offset `0x10a64` with
`/tmp/open-connect/v.xml` plus its NUL changes 17 bytes; ELF headers, code and
length remain identical. The resulting SHA-256 is
`6cc31cd92167624093f95924a15a27536aec2e40cecc170b47cce72d703ba18f`.
This is a data-only ELF modification. A RAM config can point PluginsFolder at
retained stock `.so` and XML symlinks; stock has 27 libraries and 29 XML files,
including two XML-only entries. Plugin_Enabled getters are not a qualified
substitute for controlling which libraries the loader opens.

Sparse MMUI loading retains the original application IDs, including System ID 1.
With Base on, qualified disabled groups retain 33–39 of 43 UIAs and 36–48 plugin
files depending on Services choices. Those counts are loader selections, not
net memory or readiness claims. The dev.16 candidate keeps its VUI ELF/config in
RAM through old-media purge; disclaimer-enabled System pathname reopening keeps
the separately documented dev.15 limit. Private proofs and exact-original host
checks are in `runs/carplay-speed-20261122/wave-c-evidence/` and
`runs/wave-c-20261123/`. The [dev.16 bench record](sparse-native-loading.md)
retains measured allocations, application PSS, different achieved projection
workloads and the inherited mid-uninstall reload limit.

## Native Settings slide and dialog animations on v74

Read-only inspection of exact 74.00.324A NA `GuiFramework.js` (840–1100),
`common/transitions/js/Transitions.js`, `TransitionsGen.js` and its CSS confirms
that the framework supplies `goBackUsed` from restored context data. The list
resolver chooses a left slide for forward navigation and a right slide for
Back/MenuUp within the same context category. The generated left-button-visible
variants use 400 ms template animations. List-to-Dialog3 uses a 200 ms fade over
the retained list; dialog exit resolves separately through the transition table.
Calling the framework's full transition path also changes context/template and
common-control ownership, so a local Settings overlay should not fabricate an
MMUI context change just to animate its elements.

The dev.19 read-only diagnosis separately measured a 4,540 ms backend profile,
including five snapshot reads (1,870 ms inclusive), target checking (1,020 ms)
and dependency checking (1,730 ms). These nested measurements are not additive.
Warm submenu/Back took 192/183 ms in that controlled pair, with no status request;
the custom renderer removed the old list immediately and had no native animation.
Private supporting inputs are `runs/dev19-settings-slow-20261125/` and the
read-only `runs/firmware74-research/` archive/originals. The offline implementation
tests establish request counts and animation cleanup, not CMU latency or RAM.


## USB browser navigation and Settings ownership on v74

The dev.21 post-install restart reported in [#157](https://github.com/aeharding/open-connect/issues/157)
was reproduced with unchanged product bytes. Done closed the native completion
view and posted dismiss. The backend cleared its notice and marked that runtime
closed; the USB runner then used Opera `Navigate` for redundant JavaScript
cleanup. This call cancels outstanding browser resource loads, even with a no-op
URL. In an ABBA control, both uninterrupted delayed scripts executed and both
interrupted scripts failed to execute despite delivery of their bodies.

In the failing native boot, first Settings began 900 ms after Done. TabsCtrl and
SliderCtrl were appended before runner cleanup and never registered. List2Ctrl
registered, leaving exactly the owner's two missing controls. The framework
remained on Home, timed out after eight seconds and exited Opera; Service
Manager then stopped feeding the watchdog. The failure requires cleanup to
interrupt the pending loads: earlier/later selections that put registration or
cleanup outside that interval survived. Keep frontend heartbeat and native
watchdogs intact. A completed session needs shell cleanup without another
browser navigation. A superseded runner must leave its successor alone.

A separate unchanged native trace captured the first Open Connect Settings tap
while a USB client was loading. Early global publication and later predecessor
disposal dropped ownership of that tap, removed the row, and reattached it about
one second later. Keep the incumbent usable until a verified handoff, share an
already-running status read with a pending tap, and transfer the exact native
list binding in the same turn. The normal installed cold-read deadline alone
cannot cover the observed 13.230-second USB audit.

Root Back reused the hidden native template without the stock offscreen class
or reparenting. Camera and animation events showed the incoming Settings page
under the outgoing list and late completion. A bounded counterfactual using
Mazda's offscreen initialization and incoming-element reparenting completed the
incoming animation in 396 ms, versus 873 ms for the unchanged sequence. Follow
the stock optional outgoing/incoming lifecycle hooks and owned-class cleanup;
keep the shared MMUI transition manager and focus under native ownership.

The retained-stick discriminator observes USB topology/devnum at the first
successful completion proof or eligible scan under the existing operation lock.
Rendering is too early: on the failing boot the page existed at 10.40 s, while
the stick enumerated at 17.268 s. Preserve a successful empty observation. Match
the current boot selection, immutable rendered completion notice, verified
payload manifest excluding installed-only `INSTANCE`, and actual mounted USB
incarnation. Reinsertion after that observation, different payloads, fallback
and unavailable observations retain normal maintenance. A bounded comment in
the separately rendered RAM index carries the observation without another
allocated page. If the rendered variant has insufficient page slack, enumeration
is unavailable or the trailer is malformed, preserve normal maintenance and let
completion proceed. Whitespace compaction of the authored inline hook makes
room for the maximum 96-byte observation in each current generated variant.
Larger device sets retain normal maintenance.

Private supporting records are `runs/dev21-settings-crash-20261125/ROOT-CAUSE.md`,
`first-row-trial-2/`, `navigate-cancellation/` and `motion-counterfactual-2/`.
These diagnose the failures; the fixed bundle's native validation is separate.

## Separate Settings and maintenance lifetimes

The dev.22 handoff retained a first tap but could still make installed Settings
wait for a USB audit. The owner's correction in [#161](https://github.com/aeharding/open-connect/issues/161)
removes that handoff: installed code, menu bindings, catalog and endpoint belong
to the selected boot. A USB popup owns only maintenance and uses a separate
endpoint and capability. Committing a different package requires restart before
installed Settings interprets or changes that package's preferences. One durable
OC1 record and the existing writer lock still own persistent changes.

Independent host reviews of the dev.23 work found additional boundaries worth
testing explicitly: committed catalog versus selected program, recovery after a
failed writer and replacement media, delayed restart versus another writer,
suspended native progress, cold module delivery, and lost dismissal replies.
The maintained fixtures exercise the actual authored modules and backend, with
native surfaces and physical adapters simulated. They do not qualify Opera
scheduling, physical controls or CMU memory.

The [ordinary-USB performance comparison](usb-discovery-performance.md) records
added work from the first dev.23 discovery poller and its bounded backoff. The
Opera RAM gap against historical dev.22 did not reproduce against fresh dev.22;
whole-process snapshots do not isolate a heap or establish maps causation.
Source pins, numeric exports, exclusions and release limits accompany the result.

Stock v74 provides a browser-side USB connection notification. In a bounded
November 25 experiment, software re-enumeration of the identified maintenance
stick produced `usbaudio/TimedSbn_ConnectionStatus` with `Connected`, port A and
type `UMASS`, about 1.3 seconds after reauthorization. The native handler and
framework idle survived. The stick's original 47-member payload and read-only
mount were restored; no installed product or native module was changed.
An asynchronous absolute file read from the stock page raised `NETWORK_ERR`.
Relative reads from an installed page remain untested.

A separate warm stock-browser check delivered 16 distinguishable classic scripts
through Mazda's actual `Utility.loadScript`, delaying alternating HTTP responses.
Every execution was immediately followed by its own load callback, and every
callback saw that script's factory. The authored loaders keep initialization in
that direct callback and remain passive on execution alone. Host fixtures that
artificially separate execution from load are useful cancellation probes, but do
not establish that Opera interleaves other scripts between those steps. The
private result is `native-factory-order.json` in the same evidence directory.

The dev.23 implementation observes the USB app's existing message handler after
stock initialization. It uses an authenticated native discovery read and a
bounded retry window after a connection, with no permanent lookup interval.
The runner exposes an immutable session/token pair only after its final
retained-stick and ownership checks under the existing lock. A published listener
alone is insufficient. Receiver-equipped boots load the popup without Opera
navigation; stock and older installed releases retain the necessary bootstrap.
The integrated CI bundle still needs its own insertion/first-Settings check,
including dependency registration and idle beyond the reproduced eight-second
failure window. Private supporting records are in
`runs/separate-installer-settings-20261125/usb-signal.json`,
`usb-signal-closeout.out` and `usb-entry-plan-review.md`.


## Boot-scoped touchscreen disable on v74

Issue [#87](https://github.com/aeharding/open-connect/issues/87) extends the existing
Touchscreen page with Factory behavior (0), Always enabled (1, default), and
Always disabled (2). This implementation targets only 74.00.324A NA/cmu150_NA.
Prior art that changes the speed policy supplies mode 1; it cannot suppress
stationary input. The intervention for mode 2 is the OEM devices classifier,
before its normal input polling, rather than UI event masking after Home.

The OEM `Composite::getDevice` ABI uses a hidden result slot in r0, `this` in r1
and the FD reference in r2. A returned `Udevice` has its event type at offset 4;
type 3 is ABS/touchscreen. The shim calls the OEM classifier, then invokes Mazda's
`Object::dereference<Udevice>` on ABS results. That operation releases the
reference and clears the result slot. The classifier receives an **already-open
FD**: the supported claim is no retained/polled raw touchscreen FD in devices,
not that the raw device is never opened. Keyboard (1) and mouse (2) pass through.
The second wrapper suppresses ABS `Udevice::send` calls and forwards other types.
Native initialization, cleanup, heartbeat and Service Manager ownership remain
with the OEM dependency.

The public build uses only authored C and empty build-time SONAME stubs. The
ARM DSO (2,340 bytes on Linux CI; 2,352 bytes on macOS) has exactly two RX/RW LOAD segments, BIND_NOW, no RELRO,
`.init_array` or `.rel.dyn`, and RPATH `/jci/devices:/jci/lib`. Its two dependencies
are `svc-com-jci-cpp-devices.so` and `libdl.so.2`; stubs are never packaged.
`-funwind-tables` gives both wrappers traversable compact ARM unwind entries:
OEM getDevice can throw through the wrapper. A failed RTLD_NEXT lookup traps
immediately instead of dropping Commander sends or leaking a reference. Pointer
caches use acquire/release atomics. Detectable service failure enters the existing
finite boot-budget policy; live v74 glibc 2.13 execution is recorded below.

Mode 2 requires these physical-root ABI pins before prepare, during sealing,
and through both native and shell selectors, including Warning=Base=0:

| OEM path | SHA-256 |
| --- | --- |
| `/jci/devices/svc-com-jci-cpp-devices.so` | `e438bef5acb59c65c810df905488c7b1230cce88b20a295dc2da182f78da2695` |
| `/jci/lib/libjcidevices.so` | `4d05f4242ffab8ed2e21c4785b077b7225ea54c3e62c8e02a26eb400eb6a1171` |

The sealed plan includes each exact conditional row once; each normal/WCP SM
profile rewrites exactly one stock devices path. Selected mode 2 copies the
manifest-verified DSO to `/tmp/open-connect/feature/touch-disable.so`, mode 0755.
These OEM pins are not unconditional transaction dependencies, so a changed OEM
input cannot prevent leaving mode 2 or uninstalling. Only mode 1 requests NVRAM
`disable`; modes 0/2 request the pre-install value. Host tests cover all six
directed mode transitions for absent/enable/disable baselines and no commit on
0↔2. The running feature pathname/inode survives purge until restart, without a
new hold or transaction field. OC1 and the six request fields remain unchanged;
legacy stock/dev.9 and other preferences remain bit-only.

An interrupted 1→2 Set followed by an OEM pin change previously restored NVRAM
but failed sealing, leaving OC1 pending and blocking Uninstall. Recovery now
checks both prepared target states and dependencies, then durably reverses that
Set in the existing OC1 record when the mode-2 pins fail and the previous choice
is not mode 2. Normal reconciliation restores and verifies the previous snapshot;
the changed pins still prohibit mode 2. Host backend tests cover interruption
before NVRAM, after NVRAM, and after the durable reversal, followed by successful
Uninstall with the library pin still changed. If mode 2 was already saved before
a Set or Reinstall, recovery instead durably changes only the after snapshot's
touch policy to Factory behavior (mode 0), retaining its prepared NVRAM, startup,
access and selector targets. Both prepared target checks still run before this
change and on retries, including after a target write. Unpublished sealing work
is removed on failure. Host regressions cover these cases through compatible-USB
Uninstall and refuse third target values. This adds no transaction field.

Before either policy change retires a pending OC1 revision, recovery removes
only that revision's verified physical staging files through the production
publisher's cleanup path and flushes their parent directories, including on
retries after removal. Foreign stages still stop Uninstall with
`startup_stage_changed`. Host tests interrupt the real UART login publisher
after its stage flush and before rename, then cover cuts before/after cleanup
and after the policy commit through compatible-USB Uninstall. Snapshot reuse
also flushes `snapshots/` before returning its ID: repeated parent-flush failures
during Factory recovery preserve OC1 until that flush succeeds.

The actual tagged dev.23 USB's mutation path decodes through the authenticated
installed preferences helper, then its own shell bit check refuses saved mode 2
with `state_changed`, preserving OC1 and targets. Metadata discovery can still
succeed. Use compatible media, or save 2→0/1 before reboot to allow old-media
uninstall; the running mode-2 feature remains owned by that boot until restart.
Host fixtures execute the tagged scripts with temporary physical adapters;
they are not proof of a physical USB upgrade or restored touchscreen input.

The private 2026-11-26 trial3 used a different RPATH and an OEM service copy named
`real-devices.so`. Software injection delivered 160 bytes to raw input and zero
to filtered touch; injected Commander Right/Left/Select dismissed the installer
popup. Stock devices PSS was 1,305 KiB versus 1,318 KiB in that trial. This **does
not** establish release PSS or the final tmpfs allocation. At the 2026-11-26
PR #205 (`0.3.0-dev.23`) baseline, installed modes 0/1 added one plan row
(native open/stat) and one package member hashed by the Settings worker, with no
shim page in feature tmpfs or that revision's 16-file installed Settings set;
USB maintenance copied 125 individually rounded 4 KiB file pages versus 124
before the shim, `boot.sh` stayed within four pages (16,261 bytes), and all 14
per-file page budgets were enforced. (After native consolidation and
`preferences.awk` pruning on current `main`, `boot.sh` is retired, the Settings
boot session stages 8 package files + `files.sha256`, USB staging uses 119
pages / 476 KiB, and `tooling/package-usb.sh` enforces 23 per-file budgets; see
[installer-development.md](installer-development.md).)

**Live v74 CI-bundle qualification (2026-11-26, PR #205 `ba4e6ee6` / CI `45881169287` / artifact `15147692204`, merged `8094911b`; package reported `VERSION=0.3.0-dev.23`):**
- **Boot #1 (`83f0d21e`, `touch=1` Always enabled):** installed via USB maintenance (`127.0.0.1:15557`) and restarted cleanly. Zero `touch-disable.so` staged in `/tmp/open-connect/feature` (`152 KiB` unique / `220 KiB` total across 11 entries, including the transient post-install `maintenance.js` link; `404 KiB` total `/tmp/open-connect`), stock `devices` PID 352 PSS `1,285 KiB` (no 508 KiB USB session active during measurement), Settings status completed in `960 ms` (with merged PR #204 static `flush h`, which separately benchmarked `250 ms → 30 ms` median across 5×9 scalar hashes on `Linux 3.0.35`, `8.33×` faster than `openssl dgst -sha256` with 9/9 bit-for-bit parity and zero extra staged pages).
- **Boot #2 (`9f410943`, `touch=2` Always disabled):** Service Manager launched `/jci/sm/sm_svclauncher -l devices /tmp/open-connect/feature/touch-disable.so 0 -a` cleanly on glibc 2.13 (PID 370), mapping CI `touch-disable.so` (`2,340 B`, SHA-256 `7899c87d...`), `/jci/devices/svc-com-jci-cpp-devices.so`, and `/jci/lib/libjcidevices.so` with zero core dumps (`uptime=64s+`, root RO). Working navigation and liveness were witnessed on mode-2 Boot #2: Commander navigation routed through `devices` (`filtered-keyboard0`) into Settings, and `HealthCheckResponse` liveness appeared after the Boot #1→#2 kernel restart at `39.908 s` (`boot2-uart.log`, post-line 1950) and at `6:00.582` (GUI PID 710, counter 33 in `boot3-uart.log` lines 40–44, prior to Boot #3's kernel start at line 58). `/dev/input/filtered-touchscreen0` remained present while `/dev/input/event0` was unopened in `/proc/370/fd`. Touch injection via the `com.jci.lvds` D-Bus `TouchSimulation` interface delivered `160 B` (10 events) on raw `event0`, `0 B` (0 events) on `filtered-touchscreen0`, and `0` framebuffer diff bytes. Measured for explicit owner RAM disposition under `STEERING.md`: feature tmpfs grew by exactly `+4 KiB` (`148 → 152 KiB` unique / `216 → 220 KiB` total vs matched Boot #3); USB staging tmpfs measured `508 KiB` (`+4 KiB` vs prior 124-page `504 KiB`); retained `boot2-state.out` shows two `4 KiB` virtual mappings (`RX` + `RW`) for `touch-disable.so` and `1,313 KiB` whole-process `devices` PSS (`+8 KiB` vs matched post-USB Boot #3 `1,305 KiB`, consistent with the per-mapping `4 KiB` RX + `4 KiB` RW `smaps` breakdown separately reported by the bench operator in [PR #205](https://github.com/aeharding/open-connect/pull/205#issuecomment-7201924580), and `+28 KiB` vs Boot #1 `1,285 KiB` across single-boot variance).
- **Boot #3 (`1084996e`, `touch=1` restored via Commander only):** navigated `Settings → System → Open Connect → Touchscreen` using `Virtual Keyboard` only, selected `Always enabled`, and confirmed `Apply changes → Restart`. `touch-disable.so` was absent and unmapped; feature tmpfs returned to `148 KiB` unique / `216 KiB` total across 10 entries (`0 B` installed tmpfs growth vs `148 KiB` pre-install intake); `devices` (PID 354, PSS `1,305 KiB`) reopened `/dev/input/event0`; `com.jci.lvds` D-Bus `TouchSimulation` delivered `160 B` raw / `160 B` filtered and opened `Communication` from Home (`994,233` framebuffer diff bytes).

Remaining qualification limits: matched mode-2 boot timing, earliest pre-UI input timing, active CarPlay, Android Auto, Navigation touch, physical ghost-touch panel hardware, physical Commander hardware and AR1XXX remain unverified. Idle MMUI/CarPlay FDs and Wayland configuration support a routing inference, not proof of those active workloads.

### Wireless CarPlay touchscreen drag lag and `carplay-touch.so` interposer (Issue #284)

On `74.00.324A NA`, real-car diagnostic captures (`v0.3.0-dev.31`, 2026-11-28) during sustained laggy Apple Maps dragging ruled out thermal throttling (`18–19 °C`), CPU saturation (`66–71%` idle; `carplayd` 12–13% of one core), RAM exhaustion (`~415 MiB` free+cached), Wi-Fi PHY degradation (`-42..-47 dBm`, `72.2 MBit/s MCS 7 short GI`), and Nagle's algorithm (`libCoreUtils.so::SocketAccept` already enables `TCP_NODELAY = 1`). Instead, the reverse-command HTTP/1.1 TCP channel (`POST /command` with `hidSendReport` binary plists) exhibited a stop-and-wait queueing cliff: Mazda's LVDS touchscreen samples at `~50 Hz` (`~20 ms` median interval), while `libCoreUtils.so::HTTPClientSendMessage` appends every touch report onto an unbounded stop-and-wait FIFO (`client->messageList`, 1 RTT per report). Whenever in-car wireless RTT rises above `20 ms` (observed `20.7–37.3 ms` average and transient congestion/retransmit spikes), drag samples arrive faster than the link drains, building a `1.5+ s` touch backlog.

Disassembly of stock `/usr/bin/carplayd`, `/usr/lib/libAirPlay.so`, and `/usr/lib/libCoreUtils.so` showed that the entire touch path crosses public, PLT-interposable dynamic symbols with zero binary patching required:

1. `carplayd` calls `HIDDeviceSetProperty` with a `CFData` containing the standard USB HID Touch Screen Report Descriptor (`05 0D 09 04`, with Usage `09 38` Transducer Index present in 12-byte multi-touch mode and absent in 5-byte single-touch mode).
2. `carplayd` calls `HIDDevicePostReport` (a synchronous tail-call in `libCoreUtils.so` to `AirPlayReceiverSessionSendHIDReport`), which in turn calls `AirPlayReceiverSessionSendCommand@plt` in `libAirPlay.so` with `completionFn = NULL`.
3. When `AirPlayReceiverSessionSendCommand` is given a non-NULL `completionFn`, `libAirPlay.so` calls `CFRetain(session)` before sending and `CFRelease(session)` after invoking `completionFn`, while `libCoreUtils.so` (`_HTTPClientErrorHandler` / completion path) guarantees `completionFn` fires once on either HTTP `200 OK` or socket error/invalidation.

`cmu/features/carplay/touch.c` builds as a zero-sysroot, region-agnostic `LD_PRELOAD` shared library (`carplay-touch.so`, launched via `carplayd-wrap.sh` whenever `wireless=1` or `carplay-enhanced=1`, leaving stock `/usr/bin/carplayd` completely unpatched):

- Repairs stock `carplayd`'s 1-finger multi-touch bug directly in `HIDDevicePostReport` (expanding stock's 5-byte single-touch report on `count == 1` to the 12-byte multi-touch format with finger-1 ID `= 1`), eliminating the previous binary patch on `/usr/bin/carplayd`.
- Coalesces pure finger-move reports into a single latest-move slot whenever a previous touch `hidSendReport` command is in flight (`g_inflight > 0`), while never dropping finger-down, finger-up, or finger-count transitions (flushing any held move strictly ahead of transitions under `g_post_lock`).
- Wakes a background flusher thread from `on_touch_command_done` on `200 OK` when `g_inflight` drains to `0`, immediately flushing any held drag-and-hold move without waiting for further finger movement; drops held moves on non-zero disconnect errors and bumps the session generation on `AirPlayReceiverSessionSetDelegate` / `HIDDeregisterDevice` so same-pointer reconnects ignore stale completions.
- **v74 glibc 2.13 ELF pitfall:** Combining `DT_RELCOUNT > 0` (e.g. `.init_array` from `__attribute__((constructor))`) with `-z now` (`BIND_NOW`) triggers a glibc 2.13 `ld.so` `ELF_DYNAMIC_DO_REL` bug that skips binding `rel.plt[0]`. `carplay-touch.so` avoids `.init_array` (initializing mutexes/condvars lazily via atomics so `DT_RELCOUNT == 0`), enforced by `tests/test_carplay_touch.py`. Stock `/usr/bin/carplayd` does not import `exec*`, `system`, `popen`, or `posix_spawn`, so leaving `LD_PRELOAD` in its environment via `carplayd-wrap.sh` does not leak into child binaries.

**Live v74 i.MX6 standalone harness verification (2026-11-28, unmodified stock `/usr/bin/carplayd` + real `libAirPlay.so` + real `libCoreUtils.so` + localhost non-blocking TCP mock iPhone):**
- **4 ms bench RTT** (101 events @ 20 ms): `101/101` sent, `4 ms` trailing lag (zero overhead).
- **35 ms real-car RTT** (101 events @ 20 ms): `58/101` sent, `71 ms` trailing lag vs `1,563 ms` on stock/`v0.3.0-dev.31` (`-95.5%`).
- **1-finger MT conversion + drag-and-hold auto-flush** (`40 ms` RTT): stock 5-byte 1-finger input expanded to 12-byte (`id1=1`), and stopping mid-drag without lifting automatically flushed the final coordinate (`x=300`) on `200 OK`.
- **2-finger pinch**, **mid-drag `HTTPClientInvalidate` + same-pointer reconnect**, and **single-touch 5-byte mode** all passed cleanly.

Remaining qualification limits: live real-car driving validation with an iPhone over 2.4 GHz CarPlay Wi-Fi and matched end-to-end boot/PSS measurements for `carplayd` with `carplay-touch.so` preloaded remain pending real-car testing.

### Android Auto capacitive multi-touch and `aa-touch.so` interposer (Issue #212)

On `74.00.324A NA`, stock Mazda Android Auto omits `<touch_screen>` from `/etc/aap_system_attributes.xml` (3,578 B, WCP) and `/etc/aap_system_attributes_UCP.xml` (3,567 B, UCP), leaving Android Auto restricted to Commander Dial input. Disassembly of stock `/usr/bin/aap_service`, `/usr/lib/libaap_interface.so` (SHA-256 `e9eb5e0d...`), and `/jci/aapa/blmjciaapa.so` (SHA-256 `10e7235b...`) established:

1. **XML config and `<use_internally>FALSE</use_internally>`:** `aap_create_session(xml_path, ...)` forwards the `xml_path` string over IPC to `aap_service`, which opens it directly (no `/etc` bind mount required). In `aap_service`'s `handle_data()` (`0x27ff0..0x282d8`), `<use_internally>` allocates the touch descriptor (`FALSE` skips spawning `aap_service`'s own unfocused `touch_screen_event_reader_thread` while still advertising capacitive touch to the phone), `<type>AAP_TOUCH_SCREEN_TYPE_CAPACITIVE</type>` selects capacitive touch, and `<as_secondary_input>FALSE</as_secondary_input>` increments `input_dev_count`.
2. **Session handle ABI and focus tracking:** Every public C function in `libaap_interface.so` (`aap_create_session`, `aap_send_stream_focus_state`, `aap_send_touch_input`, `aap_stop_session`, `aap_destroy_session`) takes `AAP_SessionHandle *` (pointer to `&RaceAap::m_handle` at `this + 4`) and dereferences `*handle_ptr` internally. `VideoManager::ReceiveFocusChange` (`0xb4734..0xb4878`) calls `aap_send_stream_focus_state(handle, 0x0a00, state, unsolicited)` with `0x0907` (`PROJECTED`), `0x0908` (`NATIVE`), and `0x0909` (`NATIVE_TRANSIENT`).
3. **`AAP_TouchEvent` wire layout (136 B):** `aap_send_touch_input(0x195d0)` validates `finger_count` in `1..10`, checks session-started (`[sess + 0x14]`) and touch-enabled (`[sess + 0x98]`), and sends `136` bytes (`msg_type = 0x2009`): `{uint32_t device_type=1, finger_count, x[10], y[10], pointer_id[10], action(1..5), action_index}`. Stock `blmjciaapa.so` scales raw evdev `0..4099` to `800×480` (`raw * dim / 4099`).
4. **Display density (`<resolution>` child set):** Disassembly of `74.00.324A NA` `/usr/bin/aap_service` (`_ZL11handle_dataPvPcPKcj` at `0x28bb4..0x295c8`, `0x2ab98`) verified that `<density>` and `<real_density>` are parsed via `ales_osal_convert_string_to_num(str, 10, &val)` and forwarded to `VideoConfiguration` without clamping while `TouchScreenConfig` stays in physical `800×480` pixels — **and** uncovered a stock Mazda XML bug: `/etc/aap_system_attributes{,_UCP}.xml` places `<fps>` and `<decoder_additional_depth>` *outside* `<resolution>`, whereas `aap_service` only increments `video_res_count` when parsing `/aap_attributes/application/video/resolution/decoder_additional_depth` (`0x295bc..0x295c8`), causing stock Mazda Connect to silently fall back (`0x2ab98`) to hardcoded `480p RealDensity:160, Density:160, Fps=60, PAR=10000, DecAddDep=3`. When `aa-density` is `1` (`120` DPI) or `2` (`110` DPI) with `service.android-auto=1`, `oc-boot.c` stages `/tmp/open-connect/feature/aa-density` (`0600`) and `prepare_aa_xml()` in `cmu/features/aa/touch.c` replaces `<density>...</density>` inside `<resolution>...</resolution>` with the complete 5-tag child set (`<density>`, `<real_density>`, `<fps>60</fps>`, `<par>10000</par>`, `<decoder_additional_depth>3</decoder_additional_depth>`) alongside any `<touch_screen>` and `<navigation>` edits without altering touch scaling. Live bench testing on `74.00.324A NA` with a Pixel 7a over Wireless Android Auto confirmed `VIDEOSINK::219` negotiated `RealDensity:120, Density:120` (`sw640dp w1067dp h640dp`, dock `800×60`, Maps `800×420`, right sidebar `234×412`) and `RealDensity:110, Density:110` (`sw698dp w1164dp h698dp`, dock `800×55`, Maps `800×425`, bottom dual-card bar `786×128`) vs stock fallback `160` DPI (`sw480dp w800dp h480dp`, dock `800×80`, Maps `800×400`), with 1:1 physical `800×480` touch hit accuracy verified at `110` DPI.

`cmu/features/aa/touch.c` builds as a freestanding ARMv7 Service Manager interposer (now linked with `wireless.c` into unified `aa.so`, `DT_NEEDED: blmjciaapa.so`, `libaap_interface.so`, `libdevmgr_interface.so`, `libdbus-1.so.3`, `librt.so.1`, `libdl.so.2`, `libpthread.so.0`, `libc.so.6`, `DT_RELCOUNT == 0`, zero `__aeabi_*` imports) loaded by `jciAAPA` when `aa-touch=1`, `aa-density!=0`, `aa-wireless=1`, `hud-nav=1`, or `warning=1` with `service.android-auto=1`. It splices `<touch_screen>` into atomic `/tmp/open-connect/feature/aa.xml` (`0600`), interposes `aap_send_touch_input` to suppress stock `blmjciaapa.so`'s duplicate TUI single-touch stream (`HMIEventHandler::InputTouchScreen` via `libjcituireader.so`) while `aa-touch` owns the active session, reads `/dev/input/filtered-touchscreen0` (automatically inheriting Open Connect's **Touchscreen** speed-lock mode), allocates per-gesture `pointer_id`s in `0..9` starting at `0` on `ACTION_DOWN` (preventing underflow in `aap_service` `AAPInputSource::onTouchEvent`'s `pointer_id[i] - uiBasePointerID` normalization), gates delivery on `AAP_STREAM_VIDEO` `PROJECTED` focus with clean `PTR_UP`/`UP` release on focus loss or `SYN_DROPPED`, and handles Linux 3.0.35 (which predates `EVIOCGMTSLOTS`) via `EVIOCGABS(ABS_MT_SLOT)` + `EVIOCGKEY(BTN_TOUCH)`.

### Wireless Android Auto on v74 (`aa.so`, `aa-nms.so`, and `wireless.sh`, Issue #298)

Stock `74.00.324A NA` `/usr/bin/aap_service` and `/usr/lib/libaap_interface.so` already ship Google's Wireless Android Auto TCP server (`192.168.100.1:5277`) and `aap_update_info()` IPC (`700`-byte `AAP_UpdateInfo` struct: `type=1`, `ip`, `port`, `bssid`, `ssid`, `passphrase`, `security_mode=8` WPA2-PSK, `channels[]`, `tcp_recv_wind=262144`), but stock Mazda Connect never enables the Wireless AA Bluetooth RFCOMM SDP service, never pushes AP credentials into `aap_service`, and only accepts USB Device Manager handles in `blmjciaapa.so`.

Disassembly and live D-Bus captures on `74.00.324A NA` established the exact native boundaries:

1. **Bluetooth RFCOMM via stock `bds`:** Adding `<serialPort id="15" name="Android Auto Wireless" ... uuidServer="4DE17A0052CB11E6BDF40800200C9A66" uuidClient="4DE17A0052CB11E6BDF40800200C9A66" writeDelay="3"/>` to `/jci/bds/BdsConfiguration.xml` (composed at install time in `composed/<pkg>/BdsConfiguration.xml` by `oc-compose.c` and bind-mounted by `wireless.sh` before `bds` starts) causes stock `bds` to advertise the Wireless AA SDP service even **without** `-wcp`, bridge RFCOMM to `/dev/pts/N`, emit `com.jci.bds.SignalConnected_cb` (`72 B`, PTY path at `+0x30`) and `SignalDisconnected_cb` (`52 B`), and accept `BDS_SIGIN_CONNECT` (`cmd=29`, `44 B`, `service_id=15`, `service_type=0x4000`) to initiate or re-query RFCOMM after HFP/A2DP connect.
2. **Supervisor inside unified `aa.so` (`cmu/features/aa/wireless.c`):** Gated independently by `/tmp/open-connect/feature/aa-wireless.on`, a single supervisor thread opens a private `libdbus-1` connection to `/tmp/dbus_service_socket`, proactively pre-warms AP credentials into `aap_service` via `maybe_prewarm_ap()` (in standalone `wireless=0` mode, also requesting `wlan0` AP mode via `com.jci.blm_nms.WIFI_SetMode(100, 2)` once `com.jci.blm_nms` owns its bus name, switching `wlan0` to AP mode at boot even if previously in Wi-Fi Client mode; in `wireless=1` mode, letting `blm_nms` own AP startup) with on-demand fallback on WPP RFCOMM connect via `com.jci.blm_nms.WIFI_SetMode(100, 2)` + `com.jci.nms.AP_WIFI_GetCredentials` + `aap_update_info()`, and completes the Google AA Wireless protobuf handshake (`WifiStartRequest` / `WifiVersionResponse` / `WifiInfoResponse`) on the raw PTY. When the phone connects to `192.168.100.1:5277`, `libaap_interface.so` fires `SessionStatusCb` event `0x0303`; the supervisor notifies `blmjciaapa.so` via its captured `DevMgrEnabledCapCb` using synthetic handle `0xaa02`, rewrites `start_info + 20` to `AAP_TRANSPORT_WIFI (2)` in `aap_start_session`, and marks `0xaa02` as known-allowed in `eDevMgrGetDeviceSettings`. Disconnect (`0x0300`) emits `DevMgrDisabledCapCb`, and any wired USB Android Auto attachment immediately preempts and disables the wireless handle.
3. **Independent mode (`wireless=0, aa-wireless=1`) findings:** Two stock Mazda guards break AP mode when Wireless CarPlay is off:
   - Stock `start_network.sh UCP` runs `jci-fw.sh start` (without `WCP`), omitting the `wcp_packets` iptables chain so `NMS_svc`'s `jci-fw.sh wcpset` fails with `Couldn't load target 'wcp_packets'`. Install-composed `jci-fw.sh` (bind-mounted by `wireless.sh`) creates an empty `wcp_packets` chain in the `else` branch alongside the `wlan0` TCP `5277` rule (opening zero CarPlay ports).
   - Stock `/jci/mmui/uia/libjciuianetmgmt.so` (`interfaceWiFiModeChanged_cb` at `0xd708` -> `!checkWirelessCarPlayIsAvailable()`) immediately calls `BLM_NMS_WIFI_SetMode_Async(100, 0)` on `/tmp/dbus_hmi_socket` ~550 ms after `wlan0` enters AP mode (`2`), tearing down `hostapd`. When `aa-wireless=1 && wireless=0`, `sm-profile.awk` loads a freestanding `1,744 B` interposer (`cmu/features/aa/nms.c` → `aa-nms.so`, `DT_NEEDED: blm_nms.so`, `DT_RELCOUNT == 0`) in place of `/jci/nms/blm_nms.so` that suppresses only `BLM_NMS_InterfaceWiFiModeChanged` broadcasts for `mode == 2`, keeping `blm_nms`/`NMS` AP state intact while leaving Wi-Fi Off/Client modes (`0`, `1`) and coexistence mode (`wireless=1`, stock `blm_nms.so`) completely untouched.
4. **Bluetooth Audio (A2DP) coexistence and scheduling priority on ACC restart:** On ACC restart, stock `jciBCA` connects HFP + A2DP during `BootReconnectState`, then disconnects A2DP (`BDS_SIGIN_DISCONNECT : 2`) ~2.3 s after AA starts; Android's `PhonePolicy` then auto-reconnects A2DP outbound ~0.5–1.3 s later, which stock `libbluego.so` accepts (`Audio Sink: Disconnected->Pass Thru`), popping up the "Bluetooth Audio Connected" banner, triggering an AVRCP browsing flood, saturating the shared 2.4 GHz `wl1285q` radio (650–1,150 ms ping spikes), and starving nice-`0` `aap_service` past its 700 ms heartbeat until TCP `5277` drops. Disassembly of `libbluego.so` (`AvdtpSigMgrSignalCallback` `0x4a08c`, `BGMGR_ServiceConnectFilterSet` `0x95378`) and `libjcibds.so` (`BDS_ConnectFilterList_Copy` `0x11b7c`) showed that `com.jci.bds.SendCommand(26, (ay))` (`BDS_SIGIN_DEVICE_SET_CONNECT_FILTER`, `184 B`, `mode=0` blocklist, `filterDeviceNumber=1`, `serviceId=2`, `serviceType=16` → BlueGo `8`/AVDTP) installs an inbound AVDTP-only blocklist for the active peer while leaving RFCOMM (HFP/PBAP/MAP/SPP) open. `cmu/features/aa/wireless.c` applies this blocklist and disconnects active A2DP (`cmd=31`, `44 B`, `service_id=2`) as soon as Wireless AA becomes active, re-applies on external `SignalDeviceSetConnectFilter_cb` (`127`) clears (e.g., `jciBCA`'s `bca_ClearConnectFilter()`) with a 500 ms cooldown, and clears the filter (`filterDeviceNumber=0`) on disconnect, wired preemption, or teardown. `sm-profile.awk` also assigns `sched_priority="-15"` to `jciAAPA` and `aap_service` when `aa-wireless=1`, matching `jciCARPLAY` and `carplayd`.
5. **Pausing `jciBCA` multi-device background auto-connect polling during Wireless AA:** Unlike stock Wireless CarPlay (which sends `CARPLAY_DisableBluetoothSignal` to shut down Bluetooth for all devices), stock Mazda `svcjcibca.so` (`bca_isAutoContPossibleForService` `0x2e93c`–`0x2e978`) only suppresses A2DP auto-connect during Android Auto when `BCA_DmGetPairedDevices() == 1`. With 2+ paired phones, `jciBCA` stays in `bcaNormalAutoConnectState` and pages every other paired phone for A2DP every ~10 s (`BLUEGO_ServiceConnectEx` → 5–12 s page timeout on absent phones, causing 2.4 GHz radio stalls, or connecting A2DP + popping up "Bluetooth Audio Connected" when a second phone comes into range). Disassembly of `svcjcibca.so` (`BCA_LockAddSignal_cb` `0x8718`, `bca_TopState_EventHandler` `0x13ab4`/`0x13bac`, `bca_NormalAutoConnectState_EventHandler` `0x2a6dc`, `bca_IdleConnectibleState_EventHandler` `0x1c550`/`0x1c5c4`, `bca_disconnectProfileForAndroidAuto` `0x369c4`/`0x36ab8`) and `libjcicarplay_client.so` (`CARPLAY_LockAddSignal_enable` `0xdaf0`, `JCIDBUS_ext_signal_create` with `sender = NULL`) established two critical rules:
   - Emitting `/com/jci/carplay` `com.jci.carplay.LockAddSignal` on `/tmp/dbus_service_socket` sets `gs_isADDLock = 1` and transitions `jciBCA` into `bcaIdleConnectibleState` (pausing all outbound background auto-connect polling while keeping existing HFP calls and manual Settings connections intact), while `UnlockAddSignal` clears `gs_isADDLock = 0` and immediately restarts `bcaNormalAutoConnectState`.
   - **Activation gating:** `bca_disconnectProfileForAndroidAuto` relies on `BCA_startIncomingConnTimer(0)` to advance to `BCA_BtReadyToPairToAAPA(1)` + `BCA_BTPairingResultToAAPA(1)`, and `bca_IdleConnectibleState_EventHandler` (`0x1c5c4`) drops that timer event whenever `gs_isADDLock == 1` (`"ADD is Lock."`). Locking before `jciBCA` completes `BTPairingResult(true)` stalls `AapConnectionManager::ActivateAapSession()` and leaves `GetStatusMenuInfo == false` (hiding the Mazda Home screen Android Auto icon). `cmu/features/aa/wireless.c` therefore interposes `JCIDBUS_signal_create` and waits until `blmjciaapa.so` creates `com.jci.aapa.NotifyBTConnectionComplete` (sole caller: the end of `ActivateAapSession()` at `0x79094`, after `NotifyStatusMenuInfo(true)` at `0x78fa0` when the Home screen icon was not already visible) for the active, started wireless session generation before emitting `LockAddSignal`. Disassembly of `blmjciaapa.so` confirms one single `CWorkThread<WorkersData>` (`0x62f4c`) serializes all `Worker::PostWorker` (`0x6f4b0`) jobs — including `DevMgrEnabledCapCb` (`0x72334` → `StartSession` `0x742b4` → `aap_start_session` `0x8dc00`) and `AAPA_BTPairingResult_svc` (`0x5b404` → `NotifyBtPairingResult` `0x7c820` [`m_state == 2`] → `ActivateAapSession` `0x78db4`/`0x79094`) — while the `g_wifi_eligible` + `g_wifi_gen` fence guards against concurrent disconnects, stops, and wired preemptions. Replacement wireless and wired `DevMgrEnabledCapCb` deliveries stay deferred until AA's prior ADD lock is released (or the attachment is canceled), never invoking `en_cb` while AA still holds the lock.
   - **Coexistence and failure reconciliation:** Because stock `blmjcicarplay.so` (`CarPlaySMList::WirelessSearchStatusChange` `0x157a80`/`0x157b38`) shares `gs_isADDLock`, the supervisor connects using bounded `Hello` (1 s) and `AddMatch` (1 s each) calls instead of `libdbus`'s 25 s default timeouts, flushes outgoing messages with a bounded `poll(POLLOUT)` + `dbus_connection_has_messages_to_send` + `dbus_connection_read_write(0)` loop instead of unbounded `dbus_connection_flush`, subscribes to `com.jci.carplay` signals, filters its own echoes by comparing `dbus_message_get_sender` against its `Hello` unique name, and drains queued D-Bus signals before wake/stop unlock decisions (including after a failed first teardown unlock before closing and retrying). While live-observed external CarPlay lock ownership is active, AA drops its own lock tracking and neither re-locks across reconnect gaps nor unlocks underneath CarPlay; outside teardown drains, external `LockAddSignal` also yields Wireless AA so AA does not re-lock when CarPlay subsequently emits `UnlockAddSignal` (only an unexpected standalone `UnlockAddSignal` while AA still holds its own lock outside any CarPlay yield window re-arms AA's lock after its 2 s cooldown). Lock sends treat a post-send flush timeout or disconnect as ambiguous (retaining unlock obligation), unlock sends confirm end-to-end receipt by `jciBCA`'s single service-bus reader thread via a bounded 500 ms `org.freedesktop.DBus.Introspectable.Introspect` round-trip to `com.jci.bca` `/com/jci/bca` (guaranteeing `BCA_UnlockAddSignal_cb` has queued `BCA_PostMessage(67)` before any replacement `AAPA_BTPairingRequest` on `blmjciaapa.so`'s separate connection, with `org.freedesktop.DBus.GetId` fallback only when `NameHasOwner("com.jci.bca") == false`), and any unconfirmed unlock retries once on a bounded send-only reconnect during teardown (`Hello` + `Introspect`/`GetId`, ≤ 1.5 s) and otherwise persists across supervisor restarts.
   - **Early WPP AVDTP preblock & CarPlay handoff (`#320`, `#326`, `#342`, `#343`):** Installing BlueGo's AVDTP blocklist immediately on `Android Auto Wireless` RFCOMM `BDS_SIGOUT_CONNECTED` (with a bounded 20 s preblock TTL re-armed after AP bringup + `WifiStartRequest`) blocks `jciBCA`'s A2DP connect ~3–4 s before TCP `:5277` arrives, preventing the "Bluetooth Audio Connected" → "Audio Disconnected" banner flash. To support seamless switching from Wireless Android Auto to both Wireless and Wired CarPlay without passive clobbering, `cmu/features/aa/wireless.c` handles three verified stock D-Bus handoff boundaries on `/tmp/dbus_service_socket`:
     - **Explicit CarPlay Settings connect/enable/add (`#343`):** When Wireless AA is active (not occupying USB Port 1), `CarPlaySMList::PrepareConnect` (`blmjcicarplay.so` `0x156924`) returns `CARPLAY_BLM_SUCCESS (0)` instead of `CARPLAY_BLM_CONFLICT_USB (2)`, so `libjciuiacarplay.so` (`carplay_wireless_search_status_change_for_connect_cb` `0x17c48`) skips `CARPLAY_TerminateAASession` and proceeds directly through `CARPLAY_WirelessSearchStatusChange(enable=false)` (`BLM_CARPLAY` emits `com.jci.carplay.LockAddSignal`) → `CARPLAY_ConnectDevice` → `carplay_connect_device_cb` (`UIA_COMMON_InjectEvent_WcpConnectRequest` + `UnlockAddSignal`). Exhaustive audit of `blmjcicarplay.so` and `libjciuiacarplay.so` confirmed that `SendLockAddSignal` (`0x157b38`) is called solely on explicit user CarPlay Settings actions (`Connect`, `Enable CarPlay ON`, `Add New Device`) and never on boot or passive background search. On non-self `LockAddSignal` (outside shutdown `carplay_only` drains), the supervisor records CarPlay's `ADDLock` ownership first (so AA never unlocks underneath CarPlay) and yields Wireless AA immediately with a 45 s yield window, preventing AA from re-asserting `LockAddSignal` on CarPlay's subsequent `UnlockAddSignal` (which previously triggered `BLM_CARPLAY Error (CarPlaySMList.cpp:6021 NotifyLockAddStatus) Invalid state` and stalled CarPlay for 30 s). The supervisor also eavesdrops `com.jci.cdrp.SetDeviceSettings` (permitted by `/etc/dbus-1/service.d/jci_service.conf`) for both `index == 4` (`Cdrp::ResetAAconnection` via `CARPLAY_TerminateAASession`) and `index == 1` (`Cdrp::SetDeviceSettings(true)` on explicit CarPlay enable/iAP port reset; `index == 2` disable CarPlay is ignored), releasing the A2DP filter and `jciBCA` `ADDLock` before invoking `DevMgrDisabledCapCb`.
     - **Wired USB CarPlay attach preemption (`#342`):** When a wired CarPlay iPhone attaches on USB Port 1 during active Wireless AA (`prefer-wireless=0` or an unpaired guest iPhone), stock `jciUSBMGR` role-switches Port 1 (`usb0`) and `BLM_CARPLAY` previously emitted `SessionActiveCP` ~89 ms before Wireless AA's `SessionDeactiveAA`, causing `MMUI_CARPLAY` to drop `SessionActiveCP` in `Idle` (`uia_carplay.c:982`). Disassembly of `svcjcicdrp.so` (`CCdrp::SendSignal_ConnectedDevice` `0x5c8b8`, `DevEnableCapsCb` `0x4ff78`) established that `com.jci.cdrp.ConnectedDeviceSignal` emits flat `(uint32 index, string serialId, uint32 len)` with `0 = Disconnect`, `1 = CARPLAY` (emitted when `jciUSBMGR` enables the CarPlay capability, 2–4 s before `carplayd` starts AirPlay and emits `SessionActiveCP`), `2 = IAP`, `3 = AA`, and `4 = MTP`. Subscribing to `ConnectedDeviceSignal` lets the supervisor yield Wireless AA immediately on `index == 1` (`SessionDeactiveAA` reaches `MMUI_CARPLAY` ~160 ms later, seconds ahead of `SessionActiveCP`), ignore non-CarPlay capabilities (`2`/`3`/`4`), and clear the wired yield window immediately when `index == 0` matches the attached CarPlay serial.
     - Passive AA events (HFP/A2DP/WPP/TCP `:5277`) remain guarded by independent 45 s wireless and wired USB yield windows (cleared respectively by `WirelessDeviceStatusSignal` `1`/`3`/`4` and matching wired CarPlay `ConnectedDeviceSignal` `index == 0`, with `OpenConnectCtl("connect")` clearing both) plus an authoritative `com.jci.carplay.GetConnectDeviceInfo` (`isActiveCPSession`) query.

### Wireless Android Auto touch drag jitter and 2.4 GHz BT/Wi-Fi coexistence (`aa.so`, `oc-compose.c`, and `wireless.sh`)

Live bench profiling on `74.00.324A NA` (`Pixel 7a` Qualcomm WCN6740 + `iPhone SE`) identified two distinct causes of Wireless Android Auto drag choppiness and spurious flings (`CAR.WM.WIN: Fling fix`):

1. **2.4 GHz BT/Wi-Fi coexistence stalls (WL1285Q Soft Gemini Table 6 + BT Master/Slave role):**
   - Unlike Wireless CarPlay (which disables Bluetooth on the CMU), Wireless Android Auto keeps Bluetooth HFP connected on the shared 2.4 GHz `WL1285Q` radio while streaming 3 Mbps H.264 video and 50–100 Hz touch over `wlan0`.
   - Disassembly of TI firmware `/lib/firmware/ti-connectivity/wl128x-fw-4-sr.bin` (Rev `7.3.10.0.142`, SHA-256 `b1981c5f...`) showed that `wl12xx`'s `ACX_SG_CFG` (`wl12xx_acx_sg_cfg`) sets STA-mode Soft Gemini parameters (`params[0..66]`), whereas AP mode runs a separate hardcoded table (`SG_REQ_MGR_AP_BASED_MODE_TABLE`, Table 6, initialized in straight-line Thumb-2 code at file offsets `0x3f370..0x3f3a4`) that writes two identical 8-byte rows (`[r0+0..7]` and `[r0+8..15]`): BT non-EDR min/max (`12`/`40 TU`), WLAN non-EDR min/max (`r5`/`30 TU`), BT EDR min/max (`12`/`35 TU`), and WLAN EDR min/max (`20`/`50 TU`), while keeping BT HFP eSCO voice at higher native priority (`20/25` vs WLAN data `15`).
   - **Exact 9-byte install-composed Table 6 patch (SHA-256 `1cb87e0f...`, `0 KiB` runtime `tmpfs`):**
     - `0x3f372` (`258930`, 1 B): `movs r3, #40` → `movs r3, #3` (`BT ACL` cap `= 3 TU` / `3.07 ms`)
     - `0x3f37c` (`258940`, 2 B): `mov r4, r8` (`0x4644`) → `movs r4, #100` (`0x2464`, `WLAN EDR max = 100 TU` / `102.4 ms`). Verified flag/register safe by disassembly of `0x3f370..0x3f3a4`: no conditional branches exist in the basic block, surrounding loads are already flag-setting `movs`, and `r4` is unconditionally overwritten at `0x3f3a4` (`movs r4, #25`).
     - `0x3f380`, `0x3f382`, `0x3f386`, `0x3f388` (4× 1 B): `strb r6, [r0, #{8,12,0,4}]` → `strb r3, ...` (BT non-EDR/EDR min `12 → 3 TU`)
     - `0x3f395`, `0x3f3a1` (2× 1 B): `strb.w ip, [r0, #{13,5}]` → `strb.w r3, ...` (BT EDR max `35 → 3 TU`)
     - Note (`#321`): `0x3f38e` and `0x3f39a` (`WLAN EDR min`) are intentionally left at stock `20 TU` (`r1`). Forcing `WLAN EDR min = 100 TU` (PR #317's initial 11-byte patch `b8a6db7d...`) starved BlueGo's initial BT SDP+HFP boot handshake to `~3%` airtime even with 0 Wi-Fi clients, adding `+6 s` (`BT ACL → WPP` `10.25 s` median [`n=3`, `wireless=1`] vs `3.72 s` median [`n=4`, `wireless=1`] and `1.10 s` [`n=1`, `wireless=0`]). Restoring `WLAN EDR min = 20 TU` while keeping `BT=[3,3]` and `WLAN EDR max=100 TU` cut cold-boot AA `menu_true` from `56.84 s` median (`n=3`, `wireless=1`) down to `49.90 s` median (`48.28–50.61 s`, `n=4`, `wireless=1`) and `47.48 s` (`n=1`, `wireless=0`) while preserving `5.65 ms` avg (`n=40`, `0/40 >35 ms`) and `6.01 ms` avg (`n=25`, `0/25 >35 ms`) active AA RTT.
   - To keep runtime `tmpfs` overhead at **`0 KiB`** and boot-time patching overhead at **`0 ms`** (`STEERING.md`), `oc-compose.c` composes the patched firmware once at install time into `/tmp/mnt/data_persist/open-connect/composed/<pkg>/wl128x-fw-4-sr.bin` (`0600`), `oc-boot.c` SHA-256 verifies and symlinks `/tmp/open-connect/feature/wl128x-fw-4-sr.bin` **only when `aa-wireless=1 && service.android-auto=1`**, `oc-store.c` pins that symlink during GC, and `wireless.sh` (`prepare_aa_wireless()`) first preserves a 0-byte bind-mount alias of the stock rootfs inode inside a private `0700` directory outside `/tmp/open-connect` at `/tmp/open-connect-orig/wl128x-fw-4-sr.bin` (so `oc_mounts_mode()` keeps rejecting all mounts under `/tmp/open-connect` while future upgrades can still verify/recompose from the unmodified rootfs inode on the stock root device via `oc_stock_meta()`) and then bind-mounts the canonical composed file over `/lib/firmware/ti-connectivity/wl128x-fw-4-sr.bin`. Wireless CarPlay-only boots (`wireless=1, aa-wireless=0`) remain completely untouched.
   - Meanwhile, stock `/jci/bds/BdsConfiguration.xml` sets `enableRoleSwitch="false"`, forcing Android phones into BT `role:peripheral` where BlueGo's BT Master repeatedly wakes the ACL out of `sniff` into `active[0x00]`. Live `bt_coex_state=0` toggles proved that when the phone's BT ACL stays in `active[0x00]`, the phone's own shared 2.4 GHz radio adds `~13–14 ms` (`18–23/150` pings `>35 ms`) even with CMU coex disabled; once BT enters `sniff[0x02]`, idle RTT drops to `~5.8–6.7 ms` (`0–2/150 >35 ms`), and active 100 Hz Maps dragging + 3 Mbps H.264 video holds `9.61 ms` avg (`max=35.10 ms`, `1/150 >35 ms`).
   - **Controlled 17-cold-boot bench bisect (40 s cold ACC cycles, 45 s continuous 100 Hz evdev Maps drags via a local bench harness, 3× `ping50`, 25 s idle soak):**
     - Removing `ap_ch_is_dominant=1` from `start_wifi.sh` (`5` cold boots: `2` on `BT=3/WL=100`, `3` on `BT=5/WL=50`) caused `14` Wi-Fi beacon-miss disconnects (`onDebugErrorAlert 12`), including mid-drag drops. Keeping `ap_ch_is_dominant=1` (from PR #277) eliminated those bursts.
     - Stock `main` (`3` cold boots: `ap_ch_is_dominant=1`, unpatched `wl128x`, `enableRoleSwitch="false"`): `14.8–49.0 ms` avg (`26–74/150 >35 ms`), `1` post-drag Wi-Fi/AA disconnect (`41/150` pings lost) + `3` connect retries (`onDebugErrorAlert 14`).
     - `ap_ch_is_dominant=1` + `Table 6 BT=3/WL=100` + `enableRoleSwitch="false"` (`3` cold boots; `2` connected, `1` did not auto-connect BT): `17.1–18.7 ms` (`28–34/150 >35 ms`) while BT remained in `active[0x00]`, dropping to `6.54 ms` (`0/150 >35 ms`) only after settling into `sniff[0x02]` ~60 s later (`9.61 ms` avg during active 100 Hz Maps drag).
     - `ap_ch_is_dominant=1` + unpatched `wl128x` + `enableRoleSwitch="true"` (`3` cold boots): `6.0–8.5 ms` in `sniff` (`2/3` boots), `14–15 ms` when BT stayed `active` (`1/3` boots), `1` idle disconnect.
     - **Winning configuration (`3` cold boots: `ap_ch_is_dominant=1` + composed `wl128x-fw-4-sr.bin` Table 6 `BT=3 TU / WL=100 TU` + `enableRoleSwitch="true"`):** `0/3` Wi-Fi drops, `0/3` `Fling fix`, `6.5–9.2 ms` idle RTT on `2/3` boots that entered `sniff` immediately (`16.8–20.4 ms` on `1/3` while BT remained `active`). Separate `2`-boot Wireless CarPlay check on `iPhone SE` confirmed `0` drops and `3.21 ms` avg RTT.
   - **Bench near-field RF note:** Placing the Pixel 7a directly on top of the unshielded bench CMU receiver (`RSSI: -5..-6 dBm`) caused deterministic `onDebugErrorAlert 12` receiver LNA overload drops; attenuating CMU `txpower` (`20 → 5 dBm`, Pixel RSSI `-5 → -17 dBm`) or moving the phone away to car-like distance (`-35..-45 dBm`) stopped those drops immediately.
   - **Bench HFP eSCO and remaining real-car limits:** Full-duplex Bluetooth HFP eSCO voice coexistence under `BT=3 TU / WL=100 TU` + `enableRoleSwitch="true"` was subsequently live-verified on `cmu-bench` without a SIM (`25.88 s`, `0` drops; see [Post-Wave-3 root-cause findings](#post-wave-3-root-cause-findings-hfp-esco-usbmgr-boot-race-and-boot_id-collisions) below), and non-AA Bluetooth A2DP playback while AA is inactive plus clean A2DP teardown on WPP RFCOMM startup were live-verified in `#318`. Real-car driving validation with a physical TAU, cabin microphone/speakers, and carrier voice call remains pending.

2. **Touch coordinate fidelity and evdev backlog coalescing (`cmu/features/aa/touch.c`):**
   - `dispatch_mt_frame()` previously carried pre-lift `prev` coordinates on normal `ACTION_UP` lifts and emitted a redundant `0 ms` follow-up `ACTION_MOVE` whenever a surviving finger moved in the same `SYN_REPORT` as `PTR_DOWN`/`PTR_UP`, feeding Google Maps / Gearhead stale lift deltas (`CAR.WM.WIN: Fling fix`). It now carries fresh `SYN_REPORT` coordinates on normal lifts and surviving fingers during transitions while still preserving `prev` coordinates on same-slot tracking-ID replacement.
   - `mt_sync_kernel()` now requires `abs_slot.maximum > 0` because Linux 3.0.35 returns `0` with all-zero `input_absinfo` for unpopulated `EV_ABS` codes; `BTN_TOUCH == 0` is kept as the sole `wait_btn_up` clear path so a 1-of-2 finger lift cannot prematurely clear `wait_btn_up` without `EVIOCGMTSLOTS`.
   - `touch_reader_main()` collapses back-to-back pure-`MOVE` frames already queued inside the same non-blocking `ev_fd` `read()` drain (zero added latency on normal un-stalled frames, flushing ahead of any down/up/count transition or at `EAGAIN`).

## Native CarPlay / Android Auto consent disclaimer bypass on v74 (`#300`)

Disassembly of stock v74 `blmjcicarplay.so`, `blmjciaapa.so`, `libjciuiacarplay.so`, and `libjcidbus.so` establishes the exact HMI D-Bus ABI and state-transition ordering used by `cmu/features/carplay/dialog.c` (`carplay-dialog.so`) and `cmu/features/aa/wireless.c` (`aa.so`):

- **CarPlay (`blmjcicarplay.so`, `carplay-dialog.so`):**
  - `CARPLAY_DisplayDialogSignal` (`0x84854`) creates `/com/jci/carplay` `com.jci.carplay.DisplayDialogSignal` via `JCIDBUS_signal_create`, packs a 1-field D-Bus struct `(u)` (`dialogType`: `1` = `NoteOnUseData` / `NoteOnUseDataWCP`, `0` = `CancelDialog`) through `carplayDisplayDialogSignalInfo_t_pack` (`0x9c400` → `JCIDBUS_add_ui32_param`) + `JCIDBUS_add_struct_param`, sends via `JCIDBUS_signal_send` (`0 == OK`), and releases via `JCIDBUS_signal_free`.
  - Its caller `CarPlaySMList::DisplayDialogRequest` (`0x14c198` → `Mmui::SendDisplayDialogRequestSignal` `0xa41fc`) writes pending dialog metadata (`this + 0x5c`, `this + 0x60`) **after** `CARPLAY_DisplayDialogSignal` returns `0`.
  - `com.jci.carplay.DisplayDialogResponse` on `/tmp/dbus_hmi_socket` unpacks a 1-field struct `(u)` where `0` = `Always Enable` (confirmed in `libjciuiacarplay.so` `0x12ffc` `rsbs r4, r4, #1`).
  - `carplay-dialog.so` (`<= 24,576 B` with CarPlay HUD linked alongside `dialog.c`, `DT_RPATH: /tmp/open-connect/feature:/jci/carplay:/jci/lib:/usr/lib`) interposes the four `JCIDBUS_*` PLT symbols, suppresses only `dialogType == 1` when `/tmp/open-connect/feature/warning.on` is present, waits `20 ms` so `DisplayDialogRequest` completes its post-send metadata writes, and sends `DisplayDialogResponse((uint32 0))` with bounded `poll(POLLOUT)` flushing and up to 3 retries (`64 KiB` detached thread stack, single-flight guarded, fail-open on spawn error).
- **Android Auto (`blmjciaapa.so`, `aa.so`):**
  - `AAPA_MDModeDisplayFirstDialog` (`0x58e2c`) creates `/com/jci/aapa` `com.jci.aapa.MDModeDisplayFirstDialog`, calls `JCIDBUS_add_boolean_param(JCIDBUS_signal_type(sig), enable)` (`0x58ea8`–`0x58eb8`), sends via `JCIDBUS_signal_send`, and frees via `JCIDBUS_signal_free`.
  - Both callers — `AapConnectionManager::SelectConnectMode` (`0x74bf8`–`0x74c04`) and `AapConnectionManager::NotifyDriveLevel` (`0x7cfd8`–`0x7cfe4`) — unconditionally write `m_firstDialogState = 2` (`str r2, [r3, #60]`) **after** `AAPA_MDModeDisplayFirstDialog` returns.
  - `com.jci.aapa.MDSettingModeData` (`0x7d540`) takes a flat `uint32` `AAPA_SelectMode_e` where `1` = Agree / Enable Android Auto (`2` = Disagree / MTP).
  - `aa.so` suppresses only `enable == true` when `warning.on` is present (independent of `aa-wireless.on`, covering both wired and wireless AA), waits `20 ms` for the post-send `m_firstDialogState = 2` store, and sends `MDSettingModeData(uint32 1)` on `/tmp/dbus_hmi_socket` via `dbus_call_hello` + `dbus_send_reply_bounded` with up to 3 retries.

## Install-time wireless config composition, `relfs` `-EBUSY` uninstall, and `nms.so`/`blm_nms.so` limits (`#323`, `#324`, `#325`)

- **5-file install-time wireless composition (`#324`, [PR #334](https://github.com/aeharding/open-connect/pull/334)):** `oc-compose.c` composes all five static wireless files once at install time into `/tmp/mnt/data_persist/open-connect/composed/<pkg>/` (`ap_profiles.xml` `0600`, `start_wifi.sh` `0700`, `BdsConfiguration.xml` `0600`, `jci-fw.sh` `0700`, `wl128x-fw-4-sr.bin` `0600`; `oc_composed_names[21]`). `oc-boot.c` stages `0 KiB` symlinks in `/tmp/open-connect/feature/` (`ap_profiles.xml` and `start_wifi.sh` whenever `wireless=1 || (aa-wireless=1 && service.android-auto=1)`; the three AA files only when `aa-wireless=1 && service.android-auto=1`), and `wireless.sh`'s `bind_composed()` creates `/tmp/open-connect-orig/<name>` rootfs aliases outside `/tmp/open-connect` before bind-mounting each composed file directly from `/dev/mmcblk0p2` (`wireless.sh` shrank from `12,535 B` to `8,276 B`, `3` pages, replacing the four static config `openssl`/`sed`/`awk`/`sh -n` pipelines and ~16 KiB of `tmpfs` copies while retaining `prepare_carplay()`'s dynamic `/tmp/devmgr_config_edit.xml` `openssl`/`awk` path).
- **Linux 3.0.35 `relfs` `-EBUSY` on live active-wireless `uninstall` (`#318`, `#324`, [PR #334](https://github.com/aeharding/open-connect/pull/334)):** Unlike `tmpfs`, `/data_persist` (`relfs`) returns `-EBUSY` when unlinking a composed file actively bind-mounted over rootfs. After `record` transitions durably to `purge` in `oc_uninstall_cleanup()`, `oc_detach_composed_wireless_mounts()` scans `/proc/self/mounts` to EOF (`mr == 0`), selects only the known wireless targets whose topmost mount is `/dev/mmcblk0p2` (`relfs`), and lazily detaches them via freestanding ARMv7 `umount2(target, MNT_DETACH | UMOUNT_NOFOLLOW)` (syscall `52`, flags `10`), leaving `/tmp/open-connect-orig/*` aliases (`/dev/ffx01p1`) and any foreign stacked mounts intact. Verified across all 5 mounts live on `cmu-bench` and on a real bind-mounted `ap_profiles.xml` in CI ARMv7 QEMU Step B5.
- **`nms.so` / `blm_nms.so` AP parameter limits (`#323`, `#325`):**
    - `nms.so` does not parse a `<basic_rates>` tag from `ap_profiles.xml` or emit `basic_rates=` into `hostapd.conf`; removing CCK rates from `<supported_rates>` causes `hostapd` to exit `rc=1` in a crash loop (`NO_BASIC_RC=1`, `WITH_BASIC_RC=0`).
    - `blm_nms.so` programmatically overrides `ap_max_inactivity=5` via `NMS_AP_Profile_t`, ignoring `<ap_max_inactivity>` edits in `ap_profiles.xml`.
    - Raising `beacon_int` from `40` to `100` degrades Wireless AA (`n=100` each: `avg 7.54 → 8.55 ms`, `p95 22.32 → 31.99 ms`) and severely degrades iPhone SE Wireless CarPlay (`n=160` vs `n=60`: `avg 12.78 → 40.28 ms`, `p95 45.57 → 130.65 ms`, `>100 ms: 0/160 → 8/60`). Keeping `beacon_int=40` is strictly superior.
    - Matched iPhone SE Wireless CarPlay A/B (`n=160` each, `#325`) showed `0/160 >100 ms` both stock (`avg 14.55 ms`) and under AA coexistence (`avg 12.78 ms`), confirming Table 6 + `enableRoleSwitch="true"` should remain scoped to `aa-wireless=1`.

## Post-Wave-3 root-cause findings: HFP eSCO, `usbmgr` boot race, and `boot_id` collisions

- **Full-duplex HFP eSCO + Wireless AA live coexistence (no SIM required):** On a bench CMU without a TAU (Tuner/Amplifier Unit), `audioMgr.lua` returns `ERR_AUDIO_DISABLED` and stock `jciBTHF` tears down SCO 37 ms after connect. Temporarily enabling `com.xsembedded.service.AudioManagement` in RAM via `ServiceProvider.Request("enable", '{"enable":true}')` on `/com/xse/service/AudioManagement/AudioApplication` (and restoring `{"enable":false}` afterward) allows `jciBTHF` to hold Cabin Telephony focus cleanly. Using a minimal Android `MODE_IN_COMMUNICATION` + `TYPE_BLUETOOTH_SCO` + 16 kHz `AudioTrack`/`AudioRecord` app on Pixel 7a during active Wireless AA held a 25.88-second full-duplex eSCO link (`AudioOn`, `mAudioState: 12`, `BDS_SIGOUT_CALL_CLIENT_AUDIO_CONNECTED`, `BTHF` Cabin focus) with `0` SCO/Wi-Fi/AA drops and simultaneous 100× 5 Hz `wlan0` RTT of `p50=10.19 ms`, `avg=13.91 ms`, `p95=32.91 ms`, `max=103.15 ms` (`99/100` replies, `1/99 >100 ms`).
- **WL1285Q Soft Gemini BT HFP SDP/RFCOMM latency (`oc-aa-ctl.c` `hfp_timeout` fix):** When `wlan0` AP is already active under Soft Gemini Table 6 (`BT=[3,3] TU`) + `beacon_int=40`, BT ACL → `Handsfree: Connecting->Pass Thru` consistently takes `~4.9–5.2 s` (`5.98 s` total after `ConnectRequestHfpAndAvp` during a live CarPlay → AA switch, vs `1.10 s` when `wlan0` AP is down). `oc-aa-ctl.c`'s original `20 × 250 ms` (`5.0 s`) HFP wait timed out `0.98 s` early, returning a false `hfp_timeout` error even though AA launched 1 s later; raising the poll to `24 × 500 ms` (`12.0 s`, also halving `dbus-send` spawn overhead) and `runtime.js`'s `aaConnect` XHR budget from `18 s` to `28 s` eliminates this failure mode.
- **Stock Mazda v74 `usbmgr` ↔ `BLM_SETTINGS` `t≈11.3 s` boot race (Wave 2 Boot 5, `boot-002`, and `8/40` prior `base=1` boots):** Across prior cold bench logs, `2/31` (`6.5%`) Wave 1–2 boots (`boot-002` at `00:00:11.280`, Wave 2 Boot 5 at `00:00:11.323`) and `8/40` (`20%`) `touch-coalesce-live` `base=1` boots (`10/71 = 14.1%` pooled) logged `BLM_SETTINGS: Client could not connect successfully[com.jci.cpp.usbmgr]` (`settings_client_funs.cpp:446`) ~6 s before `wireless.sh` runs. In stock `sm.conf` and `sm_WCP.conf`, 17 services (`stage_2`, `jciMMUI`, `jciusbdtc`, `jciUSBM`, `jciCARPLAY`, `jciAAPA`, etc.) declare `<dependency type="service" value="jciBLMSettings"/>` directly and the remaining BLM services inherit ordering after `jciBLMSettings` transitively via `stage_2`/`stage_3`, whereas `jciUSBMGR` depends only on `usb_drivers` (stock closure `{usb_drivers, settings, stage_1}`, no direct or transitive edge to `jciBLMSettings`; `jciBLMSettings`'s transitive closure `{audio_config, devices, dsp_config, settings, stage_1, system_mazda_my14}` is acyclic with `jciUSBMGR` and `usb_drivers`). Disassembly of `/jci/bca/svcjcibca.so` (`BCA_isAddStart`, `BCA_USBEventGetSessionStatus_cb`, `BCA_startBootAdd`, `BCA_GetLastWcpDeviceID`) confirmed why this breaks auto-connect: when `usbmgr` fails its `BLM_SETTINGS` connect, its `sessionStatus` stays `0` instead of `1`, so `BCA_USBEventGetSessionStatus_cb` never posts `BCA_USBMGR_START_ADD_EVENT`, leaving `gs_isUsbMgrStart = 0` (`Unable to start ADD for USB Manager:[0]`) forever in `bca_BootReconnectState_EventHandler`. At Boot 5 ACC OFF with no phone connected, `BCA_SaveConnectStatus()` wrote `0:0` to `/data/bt_connect_info_at_last_time.dat`, causing Boot 6 to fall back to Device 1 (`iPhone`) and set `SerialID_WCP` `last_wcp = 2` for Boots 6–10. **Fix:** `cmu/installer/sm-profile.awk` now adds `<dependency type="service" value="jciBLMSettings"/>` to `jciUSBMGR` on all installed profiles; live 8-boot cold ACC verification (`5× base=0`, `3× base=1`) confirmed `0/8` `usbmgr` connect errors, `8/8` hands-free Wireless AA auto-connects, and zero startup regression (`base=0` Boot 5 `n=1` `bds` ready `29.645 s` vs `30.545–31.196 s` [`n=3`] baseline; `base=1` `bds` ready `24.096 s` median [`23.790–24.148 s`, `n=3`] vs `24.52 s` median [`23.99–25.52 s`, `n=40`] prior baseline).
- **Linux 3.0.35 `/proc/sys/kernel/random/boot_id` cold-boot UUID collisions:** Because i.MX6 Linux 3.0.35 has minimal early-boot entropy, `/proc/sys/kernel/random/boot_id` can return identical 128-bit UUIDs across separate cold boots (`75048579-6e7f-431c-b511-6a52647475d8` repeated across 3 separate cold boots). `oc-boot` is immune because `oc_boot_id_ensure()` (`oc-record.c`) hashes `kboot` with the persistent record fields (`rec[2]`, `rec[11]`, `rec[10]`) and enforces uniqueness against `rec[10]`/`rec[11]`. `oc bench watch` (`tooling/open_connect/ops.py`) now checks immediately preceding boot identity, non-decreasing uptime, and monotonic boot-start continuity (`<= 15 s`) before classifying a reconnect as `boot_reattach`.
- **Legacy iAP2 100%→90% stop/restart charging cycle (`uiIAPRestartChargingThreshold=101`, [#339](https://github.com/aeharding/open-connect/issues/339)):** Stock `/etc/devmgr_config_master.xml` sets `uiIAPRestartChargingThreshold=90` (an early-2010s glovebox-iPod hysteresis workaround). Disassembly of 74.00.324A NA `/usr/bin/ipoddev_full_auth` confirmed: (a) `eDevMgriPodInitConfigParams` (`0x5420c..0x54238`) parses it via `eDevMgrSetIntParam` (`0x36fa0`, `strtol` base 10, no upper clamp); (b) `viAP2PowerUpdates` (`0x3e354`: `cmp r3, #99; bhi`) skips `IAP2_PowerSourceUpdate(handle, 0, 0)` (stopping charge at 100% until battery discharges to 90%) whenever `threshold >= 100`; and (c) the `IAP2_StartPowerUpdates` caller (`0x2e014`: `cmp r8, #100; movls #67; movhi #3`) still subscribes to iAP2 `BatteryChargeLevel` updates (bitmask `0x43`) at `100` — requiring **`101`** (`> 100`, mask `0x03`) to disable both the 100%→90% charge cut-off (which clashes with aftermarket 9 V USB-C PD hubs' independent PD contracts when charging tops off) and the unnecessary 1% battery-level update traffic. `open_connect_wireless` (`wireless.sh` + `wireless-device.awk`) now runs unconditionally after `jciVBS` and before `devicemanager` (keeping `/etc/devmgr_config_master.xml` untouched on `/dev/ffx01p1`), rewriting `uiIAPRestartChargingThreshold` to `101` in `/tmp/devmgr_config_edit.xml` across all modes while still gating `bWifiSupport`/`bOOBSupport`, `prepare_aa_wireless`, and `tune_wireless` strictly on `wireless.on`/`aa-wireless.on`. **Resource & qualification notes:** on wired-only (`wireless=0, aa-wireless=0`) boots, this adds `+24 KiB` of staged `tmpfs` (`wireless.sh`, `wireless-device.awk`, `boot-id`, `wireless-applied`) plus the retained `wireless-original.xml` copy during the boot, and runs the 3× OEM `openssl dgst` (+ 3× XML check) + `awk` step ahead of `devicemanager` (not separately benchmarked against a matched `wireless=0` control; on `wireless=1, aa-wireless=1` boots, `open_connect_wireless` already ran). Live 3-boot cold 40 s ACC verification on `cmu-bench` checked 2 of 4 wireless combinations — `wireless=1, aa-wireless=1` (`bWifiSupport=TRUE`, `bOOBSupport=TRUE`, `uiIAPRestartChargingThreshold=101`, `wireless-applied=1`, `bds=24.187–24.450 s`, Wireless AA active at `42.27 s`) and `wireless=0, aa-wireless=0` (`bWifiSupport=FALSE`, `bOOBSupport=FALSE`, `uiIAPRestartChargingThreshold=101`, `wireless-applied=0`, zero bind-mounts) — with `/dev/ffx01p1 / relfs ro,noatime` preserved on all boots; live 100%-charge iPhone USB / aftermarket USB-C PD hub soak and the `wireless=0, aa-wireless=1` / `wireless=1, aa-wireless=0` live bench boots remain open (covered offline and in `run_cmu_sim.py`).
- **Prefer wireless over USB (`prefer-wireless` / `usbmgr.so`, [#340](https://github.com/aeharding/open-connect/issues/340)):** Stock `jciUSBMGR` (`/jci/usbmgr/svcjciusbmgr.so`) unconditionally tears down active wireless sessions whenever a phone is plugged into USB Port 1 for charging: for Android phones (`18d1:4ee7`), `jciUSBMGR` issues `AOA_START` (`0x40, 53`) ~410 ms after attach (re-enumerating as `18d1:2d01` and dropping Wireless AA, even though Android does not report a Bluetooth MAC over USB until wired AAP starts); for Apple iPhones (`05ac:12a8`), `jciUSBMGR` writes `1` to `/proc/driver/usbroleswitch/0/mode` ~27 ms after attach, suspending EHCI host port 1 and forcing Wired CarPlay (`usb0`), and even if only `checkDevCarPlay()` is skipped, registering the phone as `DeviceIAP2` in `CUsbMgrUSBDevice` causes `WirelessConnectCheck()` (`0xcb0b4`) to return `"Find same device. <Fail>"`. Disassembly of `svcjciusbmgr.so` (`UpdateWCPSetting` `0x75fc0..0x76218`, loop bound `14` at `0x763ec`) established the 13-argument `SerialID_BufGetWCP` decoder over Mazda's 14 `WirelessCarPlay01..14` records (`serialId_str[104]`, `btMacAddress_str[20]`, `wfMacAddress_str[20]`, `friendlyName_str[256]`, `connectMode`, `lastVideo`, `lastAudio`, `connectedWCP`), where `(btMacAddress_len > 0 && wfMacAddress_len > 0) || connectedWCP != 0` identifies all paired Wireless CarPlay iPhones (leaving wired-only and unpaired guest iPhones untouched). `cmu/features/usbmgr/prefer-wireless.c` builds a freestanding ARMv7 Service Manager interposer (`usbmgr.so`, `<= 16 KiB`, `DT_NEEDED: svcjciusbmgr.so`, `libudev.so.0`, `libjcisettings_client.so`, `libdl.so.2`, `libpthread.so.0`, `libc.so.6`, `DT_RELCOUNT == 0`, zero `.init_array`, zero `__aeabi_*`) loaded in place of `/jci/usbmgr/svcjciusbmgr.so` only when `prefer-wireless=1` (default `0`, exposed in Settings under both Apple CarPlay and Android Auto) and at least one wireless mode (`wireless=1`, factory WCP `args="wcp"`, or `aa-wireless=1`) is active. It tracks live paired WCP UDIDs via `SerialID_BufGetWCP` (with a bounded `75 × 20 ms` coldplug wait when WCP is active via `prefer-wireless-cp.on` or `-a wcp` in `/proc/self/cmdline`) and filters matching paired WCP iPhones (`05ac:1290..12af`) and AOA-capable Android phones (direct `18d1:2d00..2d05` or read-only `USBDEVFS_CONTROL` `AOA_GET_PROTOCOL` `0xC0, 51` on `/dev/bus/usb/*`, skipping hubs `bDeviceClass == 09`, root/Mazda/Microchip VIDs `1d6b`/`0508`/`0424`, Apple USB Ethernet `05ac:1402`, and USB Mass Storage `bInterfaceClass == 08`) at `udev_monitor_receive_device` and `udev_device_new_from_syspath` so `jciUSBMGR` never role-switches, never sends `AOA_START`, never registers `DeviceIAP2`, and never triggers `checkNotSupportDevice()` port recovery. **Live bench verification on `cmu-bench` (`74.00.324A NA`):** Boot 1 (`prefer-wireless=0`: stock `svcjciusbmgr.so`, zero `usbmgr.so` staged) → native `api` `set prefer-wireless 0 1` → Boot 2 (`prefer-wireless=1`, `L_jciUSBMGR` PID 478 mapping `usbmgr.so` `7,508 B` ahead of `libudev.so.0` + `svcjciusbmgr.so` + `libjcisettings_client.so`, SD card + Apple USB Ethernet + Pixel 7a Wireless AA all up): (a) Pixel 7a plugged into Port 1 (`1-1.1`, `18d1:4ee7`) charged cleanly with zero `AOA_START` / zero `18d1:2d01` re-enumeration and uninterrupted Wireless AA (`192.168.100.1:5277 ESTABLISHED`); (b) paired WCP iPhone SE plugged into Port 1 (`1-1.1`, `05ac:12a8`) charged cleanly with `/proc/driver/usbroleswitch/0/mode == 0` and uninterrupted Pixel 7a Wireless AA; (c) after disconnecting Pixel Wireless AA, iPhone SE connected Wireless CarPlay over `wlan0` (`ifindex=4`, `192.168.100.1:7000 <-> 192.168.100.100:49397 ESTABLISHED`, zero `WirelessConnectCheck <Fail>`) while remaining physically plugged into Port 1 and charging (`/dev/ffx01p1 / relfs ro,noatime` preserved). Remaining limits: unpaired guest iPhone physical plug-in takeover, factory-WCP-only (`wireless=0`) hardware, a non-Microchip USB Mass Storage flash drive (`has_mass_storage_interface()`), cold boot with a paired iPhone already plugged in (including verifying coldplug vs `WAWCPUpdateSetting` thread ordering on real hardware), and post-2018 24-character hyphenated iPhone UDIDs (handled via hyphen-insensitive matching in `oc_streq_serial_ci()`) remain verified in host/simulator tests rather than physical hardware; Android suppression applies to any AOA-capable Android phone while `aa-wireless=1` + `prefer-wireless=1` because Android does not expose a Bluetooth MAC over USB prior to `AOA_START`.

- **Android Auto turn-by-turn navigation on Mazda's Active Driving Display (HUD) (`hud-nav` / `cmu/features/aa/hud.c` + `cmu/features/hud/vbs-hud.h`):** Disassembly of stock v74 `/jci/vbs/modules/libjcimod_navigation.so`, `/jci/navi/svcjcinavi.so`, `/jci/nng/ux/jci_mazda_api.zip`, `/usr/bin/aap_service`, and `/usr/lib/libaap_interface.so` established both halves of the HUD wire contract:
  - **Mazda VBS HUD D-Bus ABI (`unix:path=/tmp/dbus_service_socket`, destination `com.jci.vbs.navi`, path `/com/jci/vbs/navi`, active even without a Mazda Navigation SD card):**
    - `com.jci.vbs.navi.SetHUDDisplayMsgReq` `(uqyqyy)`: `(nextManeuverInfo [0..60], distanceValue_x10 [uint16 fixed-point ×10 for all units, verified via jci_mazda_api.lua root.p10], distanceUnit [0=None, 1=m, 2=mi, 3=km, 4=yd, 5=ft], displaySpeedLimit, displaySpeedUnit, text_ID3_syncBit)`. Icon IDs `0..36` (turns/ramps/forks/merges/ferry/train/destination) and `37..48` (RHT CCW roundabout) / `49..60` (LHT CW roundabout, 30° clock buckets `k = ((angle + 15) / 30) % 12`) were visually verified by decoding all 55 RL01/RL03 `diricon_000..054.bmp` and 12 `roundabout_big00..11.bmp` sprites from `jci_mazda_api.zip`.
    - `com.jci.vbs.navi.tmc.SetHUD_Display_Msg2` `(sy)`: `(guidancePointName, SyncBit [1..7 rolling on street-name change, 0 on clear])`, emitted immediately after `SetHUDDisplayMsgReq` matching `svcjcinavi.so` (`0x53070` → `0x53114`). Silently ignored by monochrome single-color blue flip-up HUDs (`!isJ78HUD`) and displayed by J78 color HUDs.
  - **Android Auto `libaap_interface.so` / `aap_service` ABI:** `touch.c`'s `prepare_aa_xml()` replaces `<navigation>...</navigation>` with `<navigation><subscribe>TRUE</subscribe><cluster_type>ENUM</cluster_type><min_interval>500</min_interval></navigation>` (with `cluster_type == ENUM`, `NavigationStatusEndpoint::addDiscoveryInfo` skips `image_options`), and `aap_create_session` (`0x17978`) copies the 76-byte `AAP_CallbackStruct` to `handle + 0x20`, so `oc_aa_hud_wrap_cbs` wraps slot 10 (`cbs + 0x28` → `handle + 0x48`, `nav_cb`, while leaving slot 18 / `handle + 0x68` `user_ctx` untouched). `aap_service` (`NavCallbacks::navigationNextTurnCallback` `0x3cf50..0x3cffc`) compacts protobuf `NextTurnEnum` `16/17/19` (`FERRY_BOAT`/`FERRY_TRAIN`/`DESTINATION`) to `15/16/17` before IPC delivery. Verified 36-byte ARMv7 `oc_aap_nav_turn_t` offsets (`event_type +0x00`, `road +0x04`, `road_len +0x08`, `turn_side +0x0c`, `turn_event +0x10`, `image +0x14`, `image_len +0x18`, `turn_angle +0x1c`, `turn_number +0x20`) and `oc_aap_nav_dist_t` (`distance_meters +0x04`, `display_distance_e3 +0x0c`, `display_distance_unit +0x10`) are enforced via `_Static_assert`. `hud.c` copies `road` strictly bounded by `road_len`, coalesces paired `0x501` turn + `0x502` distance events over a 50 ms window so maneuver changes never flash stale distances, emits on a dedicated 128 KiB-stack worker thread over a private bounded `/tmp/dbus_service_socket` connection with zero new shared-library imports (`aa.so <= 56 KiB`, `DT_RELCOUNT == 0`, zero `.init_array`, zero `__aeabi_*`), and clears the HUD on `NavigationStatus != ACTIVE`, `aap_stop_session`, wireless disconnect, or `aap_destroy_session`.
  - **Live bench verification on `cmu-bench` (`74.00.324A NA`):** Boot 1 (`hud-nav=0` default: `hud-nav.on` absent, `status|settings` `hudNav=0`/`hudNavCurrent=0`) → live `/control` `set|hud-nav|0|1` → Boot 2 (`hud-nav=1`: `hud-nav.on` staged, `/tmp/open-connect/feature/aa.xml` spliced with `<navigation>` `TRUE`/`ENUM`/`500`, `aap_service` logged all three fields, hands-free Pixel 7a Wireless AA connected at `48.7 s`, and injecting the exact `aap_service` `NavCallbacks` SysV IPC sequence into live `L_jciAAPA` `libaap_interface.so` → `aa.so` `cbs[10]` → `hud.c` → `jciVBS` emitted exact coalesced `SetHUDDisplayMsgReq` + `SetHUD_Display_Msg2` frames for Turn Left `0.4 mi` `"Main St"`, `500 ft` distance-only update, RHT 270° roundabout `46` `250 m` `"Oak Ave"`, remapped Destination Right `34` `100 ft` `"Home"`, and clean zero-clear with 9/9 `jciVBS` `method return` `byte 100` (`VBS_OK`), 0 errors, and `/dev/ffx01p1 / relfs ro,noatime` preserved). Remaining limits: live phone GPS route generation on a phone with cellular/offline maps and visual inspection on a physical VIP Active Driving Display (monochrome blue & J78 color) remain pending real-car qualification.

- **Apple CarPlay turn-by-turn navigation on Mazda's Active Driving Display (HUD) (`hud-nav` / `cmu/features/carplay/hud.c` + `cmu/features/hud/vbs-hud.h` + `cmu/installer/wireless-device.awk`):** Disassembly of stock v74 `/usr/bin/ipoddev_full_auth`, `/usr/lib/libdevmgr_interface.so`, and `/jci/carplay/blmjcicarplay.so` established the full iAP2 RouteGuidance pipeline on Mazda v74:
  - **Pre-`devicemanager` iAP2 capability flag:** Stock `/etc/devmgr_config_master.xml` ships with `<config><name>NaviSupported</name><value>FALSE</value></config>` (and `<name>NaviCompId</name><value>0x5555</value>`). When `hud-nav.on` is staged, `wireless-device.awk` (invoked by `open_connect_wireless` ahead of `devicemanager`) flips `NaviSupported` to `TRUE` in `/tmp/devmgr_config_edit.xml` (fail-closed if `hud_nav` is invalid or `NaviSupported` is missing/malformed/duplicate; `applied_policy()` verifies `NaviSupported` parity on wireless boots, while `wireless=0` remains fail-open so a `devmgr` XML mismatch never blocks non-wireless startup), causing `ipoddev_full_auth` to advertise iAP2 `RouteGuidanceComponent` (`0x5555`) to iOS over both wired USB and Wireless CarPlay.
  - **`libdevmgr_interface.so` / `ipoddev_full_auth` / `blmjcicarplay.so` ABI & lifecycle:** `eDevMgrRegisterProcess(proc_h_out, 8, svc_cbs, ctx)` copies the 3 mirroring service callbacks (`EnabledCap`, `DisabledCap`, `DeviceNotify`) from `svc_cbs->mirroring` (`+0x0c`, `vAssignServiceType` `0x2d988..0x2da48`), where `sDevMgrDeviceInfo` (`0x84c B`) stores `dev_h` at `+0x04` and `notify_state` at `+0x848` (`8` = `Activated`, `9` = `Deactivated`). `eDevMgrRegisterMirroringCallback` copies a 13-slot callback table to `proc_h + 0x14a0` where slot `[8]` (`+0x14c0`) receives `0x8058` (`DevMgr_NavRouteGuidanceUpdate_t`, exact `1,600 B`, `viAP2NavRouteGuidanceUpdate` `0x39fa4`) and slot `[9]` (`+0x14c4`) receives `0x8059` (`DevMgr_NavRouteManeuverUpdate_t`, exact `812 B`, `viAP2NavRouteManeuverUpdate` `0x39a74`), both invoked as `void cb(void *proc_h, void *dev_h, void *user_ctx, const void *data)` (`libdevmgr_interface.so` `0x31d4c..0x31d60`). Exact ARMv7 field offsets (`valid_info` bitmasks `1u << iAP2_param_id`, zero-padding `dest_name` at `+0x112` after `curr_road_len` at `+0x110`, `maneuver_list[255]` at `+0x43c`, `exit_angle` at `+0x32a`) are enforced via `_Static_assert`. In stock `blmjcicarplay.so`, `SessionStarting::DeviceCarPlaySessionActive` (`0xfd9a8`) calls `eDevMgrSessionStatusUpdate(STARTED)` with `dev_h == NULL` on Wireless CarPlay (`0xfda54`, before `StartCustomWifiTransport`), and the single `eDevMgrOpenDevice` call for both Wired USB and Wireless CarPlay occurs later in `SessionActive::EnableCap` (`0xffc24`, immediately before `iPodStartCallStateUpdates` `0xffda0`). On disconnect, `RaceDeviceManager::CloseDevice` has zero callers and `eDevMgrSessionStatusUpdate(STOPPED)` is guarded by `clientType == 2` (Wireless only); Wired USB disconnects arrive via `DevMgrDisabledCap_Callback` (`0xc14dc`) and `DevMgrDeviceNotify_Callback` (`0xc1544`). Furthermore, `libdevmgr_interface.so`'s `eDevMgriPod{Start,Stop}NaviRouteGuidenceUpdates` (`0x1f9c0`/`0x1fc74`) block on unbounded `msgrcv(..., 0)` while `ipoddev_full_auth` (`0x201fc`/`0x20368`) omits sending any IPC reply if the client already detached from `device->open_clients`.
  - **Interposer architecture (`carplay-dialog.so <= 24 KiB`, `DT_RELCOUNT == 0`, zero `.init_array`, zero `__aeabi_*`):** Linked alongside `dialog.c` when `warning=1` or `hud-nav=1`, `carplay/hud.c` interposes `eDevMgrRegisterProcess` (wrapping `DisabledCap` and `DeviceNotify` for Wired USB and Wireless detach clearing), `eDevMgrRegisterMirroringCallback` (wrapping slots `[8]`/`[9]` with rollback on `!= 1`), `eDevMgrOpenDevice` (clears prior session state, records `g_active_dev`, and invokes `eDevMgriPodStartNaviRouteGuidenceUpdates(proc_h, dev_h, 0x5555u)` synchronously right after `real_open == 1` while `device->open_clients` is guaranteed live, matching stock `iPodStartCallStateUpdates`), `eDevMgrSessionStatusUpdate` (clears HUD on Wireless `STOPPED`), `eDevMgrCloseDevice`, and `eDevMgrDeRegisterProcess` (stops/joins worker thread + final HUD zero-clear). It never invokes blocking DevMgr `StopNavi` IPC after disconnect (disconnect already tears down iAP2), gates `0x8058`/`0x8059` callbacks strictly on active `(g_hud_proc, g_active_dev)` to prevent late queued callbacks from resurrecting ghost turns, maps all 54 Apple iAP2 `ManeuverType` values (`0..53`), RHT/LHT roundabout `exitAngle` (`-180..180`) + `ROUNDABOUT_EXIT_1..19` fallback, strict leading-token / imperial-fraction distance parsing (`parse_disp_tenths`) + `dist_to_next` meters fallback, 16-slot LRU maneuver cache keyed by `index`, `50 ms` coalescing hold on uncached maneuver transitions (eliminating blanking flashes), `dest_name` fallback on arrival, and emits `SetHUDDisplayMsgReq` + `SetHUD_Display_Msg2` via shared `cmu/features/hud/vbs-hud.h` (`oc_hud_copy_utf8`).
  - **Live bench verification on `cmu-bench` (`74.00.324A NA`):** Native install (`INSTALL_RC=0`) + cold 40 s ACC cycle with `hud-nav=1` verified `/tmp/open-connect/feature/carplay-dialog.so`, `hud-nav.on` staged, `/tmp/devmgr_config_edit.xml` flipped to `NaviSupported=TRUE` alongside `bWifiSupport=TRUE`/`bOOBSupport=TRUE`/`uiIAPRestartChargingThreshold=101`, `L_jciCARPLAY` mapped `carplay-dialog.so` with `cp_hud_worker_main` cleanly idle in `poll_schedule_timeout`, and injecting the exact `ipoddev_full_auth` SysV IPC frames (`0x8059` `840 B`, `0x8058` `1,628 B`) into `L_jciCARPLAY`'s live `devmgr_iface` queue (`msqid=393225`, key `0x040e0fdb`) traversed `libdevmgr_interface.so` → `carplay-dialog.so` `mirror_cbs[8]/[9]` → `carplay/hud.c` → `/tmp/dbus_service_socket` → live `jciVBS`, emitting exact coalesced `SetHUDDisplayMsgReq` + `SetHUD_Display_Msg2` frames for Turn Left `0.4 mi` `"Main St"`, `500 ft` distance-only update (no redundant `Msg2`), RHT `-90°` roundabout `46` `250 m` `"Oak Ave"`, Destination Right `34` `100 ft` `"Home"` (`dest_name` fallback), and `NoRouteSet` clean zero-clear with `9/9` `jciVBS` `method return` `byte 100` (`VBS_OK`), 0 errors, `L_jciCARPLAY` healthy, and `/dev/ffx01p1 / relfs ro,noatime` preserved (prior to the R2 `eDevMgrOpenDevice`/`eDevMgrRegisterProcess` gating refinement, which is additionally verified in ASan/UBSan host tests). Remaining limits: live iPhone Apple Maps / Google Maps iAP2 RouteGuidance negotiation over wired/wireless CarPlay and visual inspection on a physical VIP Active Driving Display (monochrome blue & J78 color) remain pending real-car qualification.

- **Apple CarPlay `LimitedUI` unlock while moving (`touch=3` / `cmu/features/carplay/limited-ui.c`, [#365](https://github.com/aeharding/open-connect/issues/365)):** Disassembly of stock `74.00.324A NA` `/jci/carplay/blmjcicarplay.so` showed that `jciCARPLAY` reports speed-restricted `LimitedUI` state to `carplayd` through two PLT imports from `libCarPlayClient.so`:
  1. `CarPlayStart(void *handle, uint64_t dev_id, const sCarPlayStartInfo *start_info, void *cb, void *ctx)` (`r0=handle`, `{r2,r3}=dev_id`, `[sp+0..8]=start_info,cb,ctx`), where `RaceCarPlay::Start` (`0xb0c08`) builds a 36-byte (`9 × 4 B`) stack `sCarPlayStartInfo` populated by `CarPlaySMList::StartCarPlay` (`0x138d94` via `BusCommon::GetNoSpeedRestrict`) with `nightMode` at `+0x00` and `limitedUI` at `+0x04` (`-1` unknown, `0` false, `1` true).
  2. `CarPlayInputSetLimitedUI(void *handle, int limited_ui)`, invoked by `RaceCarPlay::SetLimitedUI(bool)` (`0xb1b24`) whenever vehicle speed crosses the `ExceedSpeed`/`UnderSpeed` threshold (`0 == kNoErr`).
  - Linked into `carplay-dialog.so` alongside `dialog.c` and `hud.c` (`DT_NEEDED` adds `libCarPlayClient.so`; `DT_RELCOUNT == 0`, zero `R_ARM_RELATIVE`, zero `.init_array`, zero `__aeabi_*`), `limited-ui.c` checks `/tmp/open-connect/feature/cp-unlimited-ui.on` once via raw ARM EABI `open`/`close` (`O_RDONLY | O_NOFOLLOW | O_CLOEXEC`, cached atomically, zero `errno` clobber) when `oc-boot.c` stages `carplay-dialog.so` + `cp-unlimited-ui.on` and `sm-profile.awk` loads `carplay-dialog.so` for `touch=3` (composing cleanly with `warning`, `hud-nav`, and `carplay-enhanced`/`carplay-hd`). When enabled, `CarPlayStart` copies all 36 bytes into a local stack buffer, forces `limitedUI = 0` (`+0x04`) without mutating the caller's struct (preserving `nightMode` and the remaining 28 bytes verbatim, and forwarding `NULL` unchanged), and `CarPlayInputSetLimitedUI` returns `0` (`kNoErr`) immediately when `limited_ui != 0` while still forwarding `limited_ui == 0`. Verified via ARMv7 ELF invariant checks, ASan/UBSan host unit tests, and `sm-profile.awk` + `oc-boot.c` matrix tests; live bench and real-car driving qualification remain pending.

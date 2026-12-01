# Build and test the installer

The owner instructions are in [Quick start](usb-installer.md),
[Settings](settings.md) and [Uninstall](uninstall.md). This page covers the
release build, backend behavior and qualification evidence.

## Build the USB release

Build with Clang, LLD, llvm-objcopy, OpenSSL and zip:

```sh
make release OUT=runs/my-release
```

The output is `open-connect-<version>-usb.zip` plus `SHA256SUMS` (pass
`VERSION=<version>` to override the local default in `cmu/installer/VERSION`,
max 62 characters). CI uploads the same files as `usb-installer`. Pushing a
semver tag (`vX.Y.Z` or `vX.Y.Z-prerelease`, e.g. `v0.3.0-dev.31`, max 62
characters after `v`) on reviewed `main` history injects `<version>` into the
packaged `VERSION` file, runs all checks, and automatically publishes a GitHub
release (marked prerelease when `<version>` contains a `-` suffix) with
auto-generated changelog notes. Qualify the CI artifact on the bench before
recommending it broadly.

Dev.21 reproduced the post-install Settings failure in [#157](https://github.com/aeharding/open-connect/issues/157).
The published dev.22 bundle passed the affected bench checks for USB teardown,
retained first taps and native Back initialization. Dev.23 separated installed
Settings from the transient maintenance popup; `cmu/installer/VERSION` provides
the default version for local non-tag builds (`0.3.0-dev.30`, with real-car
checks still pending). Earlier evidence does not qualify newer builds.

Build scripts copy authored files and compile native assets; OEM files are read
and composed privately on the CMU. The installer and its backend run on the CMU;
`oc` remains host bench instrumentation. See [CMU code](https://github.com/aeharding/open-connect/blob/main/cmu/README.md)
for the implementation and command contract.

## Iterate on the UI

Run `make check-ui` for the dialog, Settings, runtime and USB-loader behavior
fixtures. It needs Node.js and opens no physical device. Use this during small
UI edits; the full host suite and CI remain the pre-merge checks.

Batch visual changes and use targeted native rendering checks. A final supported
CI artifact still needs install/update/startup/Settings/uninstall qualification.
Changes to durable state, publication, native lifetime or recovery require checks
for those affected cases. Do not repeat the whole lifecycle for each label edit,
or relabel an old artifact's evidence as testing a new one.

The [dev.8 wireless result](cmu/wireless-carplay.md#installed-development-candidate)
records native connection and maintenance checks. The [dev.7 installed Base result](base-comparison.md)
retains the measured CI candidate and its complete maintenance checks. The earlier
[dev.5 verification result](startup-verification.md) retains its grouped-directory
optimization and original artifact identity. Deferred physical-input/audio and
matching-car checks still prevent a qualified v74 release.

Dev.9 introduced the native settled-boot selector and staged Settings after
Service Manager starts. The [implementation and restoration contract](https://github.com/aeharding/open-connect/blob/main/cmu/README.md#standalone-installer)
describes the root helper, sealed snapshot, full-verifier fallback and metadata
limits. The historical [dev.9 pilot and restoration result](startup-overhead.md#native-selector-pilot-dev9)
records the exact CI bundle, installed completion/Settings checks, one passive
startup and compatible dev.9 Uninstall into a fresh as-found stock kernel.
All 20 pinned originals and the saved access/NVRAM state matched, with the root
helper and product state removed. There is no unpublished dev.8 downgrade bridge.
Repeated gains, stock parity and the deferred physical-input/audio/car checks
remained unqualified in that pilot.

## Private firmware checks

The optional checker builds the same public bundle, composes it with exact
originals using the maintained native installer, and validates the result on the host:

~~~sh
.venv/bin/python tests/check_firmware.py --firmware /private/firmware74 \
  --output runs/my-v74-check
~~~

The input is a private filesystem-shaped tree for one of the exact supported
regional firmwares (**74.00.324A NA**, **74.00.324A EU**, or **74.00.333A ADR**)
containing `/jci/version.ini`, `/usr/bin/autostart` (hash-pinned by
`oc_orig_autostart_digest`), the paths pinned by `oc_root_paths`,
`oc_base_pins`, `oc_carplay_pins`, `oc_wl128x_pin` (plus ADR's
`oc_wl128x_adr_digest`), and `oc_wireless_cfg_pins` in
`cmu/installer/core/oc-guard.c`, the regional `vui` plugin rows in
`cmu/installer/ui-modules.tsv` (EU/ADR omit the 4 absent NA XM plugins), and
`/jci/gui/framework/js/Websockets.js`. No credentials are needed. Unknown
hashes, unsupported `(JCI_SW_VER, JCI_SW_VER_PATCH, JCI_SW_FLAVOR)` tuples, and
public output paths are refused before building; OEM-containing outputs stay
under ignored `runs/`. Use a fresh output directory for each run so failures
and source snapshots remain.

Clang, LLD, llvm-objcopy, llvm-objdump, Node.js, OpenSSL, zip and GNU-compatible
stat/readlink are needed. Explicit tool paths can be supplied with `--host-cc`,
`--objdump` and `--node`; Make handles the target toolchain.

Checks preserve every original section and symbol address, validate segment
alignment and PIC relocations, and require the interception point to lie in the
ordinary event callback. Each run validates both stock board configurations for
the supplied regional firmware tree (`NA`, `EU`, or `ADR`), while
`tests/test_firmware.py` exercises `index.html` page-fit and Service Manager
graphs across all three regions, and the real v74 BaseApp/frame-completion
lifecycle and native C wrapper checks cover all 13 actual continuation rules.
Source/input hashes and outputs are retained. The host composition stubs
durability flushes and the C contract uses fakes: these checks do not execute
ARM code, access a CMU or prove recovery.

Without explicit private inputs, the public offline suite reports a skip for
these firmware checks, while `tests/test_installer_regions.py` and the ARMv7
QEMU suite (`tests/run_arm_qemu.py`) exercise the full NA/EU/ADR lifecycle
matrix using synthetic fixtures.

## Existing modifications

Fresh installations require the exact supported OEM startup, board-detection,
service, wireless firmware, and native files on **74.00.324A NA**,
**74.00.324A EU**, or **74.00.333A ADR** (matching the exact
`(JCI_SW_VER, JCI_SW_VER_PATCH, JCI_SW_FLAVOR)` tuple for that region). Remove
the existing wireless CarPlay mod before installing Open Connect; the installer
does not recognize or adopt its modified files. Remaining conflicting edits
cause refusal.

Reinstall checks the current targets and dependencies before accepting inputs.
Later edits are preserved and refused. The development candidate's Open Connect
wireless-enable option retains actual vehicle/hardware identity. A separate
[wireless ACC baseline](wireless-comparison.md) retains timings, RAM and failures;
usable early input/audio and long-parked reliability remain unqualified. See
[wireless research](cmu/wireless-carplay.md).

The removed compatibility allowance remains in Git history. Its captures retain
their actual source identity; they are not tests of this OEM-only revision.

## Startup recovery

A durable attempt budget limits repeated boots of the disclaimer bypass. A
sustained ACC-off transition followed by a different kernel boot can renew it.
Reaching Home, quick ACC resume and repeated software resets do not renew it.

When attempts run out, startup uses Mazda's original native/JavaScript path and
restores the saved touchscreen setting. The display service reads that setting
before our hook, so its restored value takes effect on the next boot. Recovery
does not force an additional restart or erase the feature preferences.

This is a finite retry policy, not a diagnosis of which component caused a reset.
A battery interruption or unrelated firmware fault can consume an attempt.

## Uninstall and interruption handling

Uninstall restores the saved pre-install startup file, including its mode and
owner, and the previous touchscreen NVRAM value. A restart unloads the selected
RAM native/JavaScript files. Restoration covers these affected targets, not a
factory reset or removal of unrelated modifications.

If relevant files or settings changed, uninstall stops without overwriting them.
There is no conflict-confirmation override or Undo uninstall operation. Installing
again from USB starts a fresh installation with default Open Connect preferences.

The backend records before/after snapshots durably before changing targets.
After interruption, reinserting a compatible USB lets it reconcile each target
against those states. An unknown third state is preserved. An unconfirmed response
does not cause the UI to repeat a write automatically.

First Install prepares verified originals, a stock snapshot, an immutable package
and the initial `removed` OC1 in a private sibling on the persistence filesystem.
It publishes the whole directory with one rename before composing the install
plan at its canonical paths. Before publication a compatible USB still offers
Install; afterward it offers Install from that saved baseline. Retry verifies the
saved originals and physical baseline rather than adopting later edits. Fresh
recovery flushes the visible pending record before any target effects.

Handled failures remove only the private tree created by that process, subject
to ownership and mount checks. A hard interruption can leave an inert private
sibling. Future attempts preserve unexplained siblings and use fresh work;
repeated cuts can consume persistent storage. These siblings neither authorize
recovery nor enable features, and are outside the canonical uninstall tree.
Host filesystem/flush cuts and real backend-to-popup tests cover these choices;
native relfs interruption and replacement-media UI timing remain unqualified.

Startup publication uses one staging path named by the pending record revision.
Recovery accepts a partial copy only when its bytes match the planned prefix;
handled failures remove the owned stage and restore root read-only. Unknown
staging files from older releases are preserved and block complete removal.

After restoration is verified and flushed, the record enters `purge`. The backend
runs from RAM and removes the persistent packages, composed files, originals and
snapshots. It deletes the record last, then the empty state directory, flushing
the directory changes. Loaded RAM files remain intact until restart.

A compatible USB resumes an interrupted purge without requiring already-deleted
snapshots. It also handles a cut between deleting the record and removing the
empty directory. No Open Connect files or backups remain on persistent storage
after successful uninstall. The original USB is not required.

Arbitrary old-package compatibility, including cross-firmware maintenance, is
not supported. Unknown edits are preserved even if restoration has partly completed.

## Services data and composition

The [dev.15 qualification record](services-expansion.md) pins the exact CI bundle,
dev.14 upgrade, five-row Services UI, applied Audio Sources policy and independent
older-media removal. New SiriusXM/DVD keys use the same canonical OC2 record and
static service table. First upgrade adds DVD off and SiriusXM on; later explicit
choices persist. Old dev.14 installation refuses the richer preferences before
prepare, while compatible Uninstall remains available. The record also retains
the observed mid-uninstall reload/reboot limit instead of claiming full reload
readiness from offline JS replay.

### dev.17 candidate: maintenance loading view

The maintenance client uses Mazda's buttonless `Dialog3Ctrl` style27 with the
stock indeterminate APNG. A full-screen shield acquires local mouse/commander
input before a write. The view yields to native transitions and both VUI overlays;
operation ownership continues while it is suspended. Queued Settings preference
selections claim ownership and flush immediately (zero debounce in `settings.js`).
The exclusion is also honored by unmodified dev.14–16 USB loaders.

Install, Update and Reinstall show the verified version relationship. Accepted
installation/removal requests restart once; lost acknowledgements reconcile
within one twelve-second budget and never replay the mutation. An unchanged
same-version status is not reinstall proof. Unknown outcomes remain guarded
until restart. Settings uninstall has no USB-specific warning.

The additive read-only `completionReady` status field is returned as `true` only
by `status|completion|-|-` (`oc_handle_completion` in `cmu/installer/core/oc-api.c`);
`status|settings|-|-` and default `status|-|-|-` always return `completionReady: false`.
`status|completion` verifies a settled `active` record, `selected == current`,
the volatile `/tmp/open-connect/boot-id` symlink matching the recorded boot
identity (a missing or malformed marker fails closed, with no kernel-UUID fallback),
and snapshot/package/session manifest and version metadata (`verify_all=0`),
returning `completionReady: true` only when `notice == "installed"`. It skips
`oc_api_match_cur` conflict/target/dependency auditing, restart computation, and
re-hashing `GuiFramework.js` / `lvds_service` (those hashes are still checked by
`status|settings|-|-`, default `status|-|-|-`, and every mutation). The client
additionally matches the boot page's token/version/notice to fresh installed-version
evidence, including when maintenance USB remains inserted. Normal notice-free
startup adds no status request.

### Settings follow-up (offline)

Settings uses `status|settings|-|-` for cold reads and opens immediately from
validated cached preferences on warm entry, without a background status request.
Concurrent cold-entry taps share their in-flight request.
This read verifies snapshot/catalog integrity and installed-version evidence;
its `conflict: false` does not establish unchanged OEM flash. Default
`status|-|-|-` remains the full USB/reconciliation audit, and every feature
mutation retains its strict checks. `status|completion|-|-` gates the post-install
completion dialog separately with the volatile boot-id and settled-state checks above.
Status reuses each distinct
current/selected/access-selected snapshot decode within its held lock. Selection
markers must be exactly one 64-digit lowercase hex line plus its newline to be
reused. Failed readback invalidates the client cache. Older listeners that reject the new
syntax with HTTP 400 receive one strict-status fallback within the same deadline.
Manual Settings entry suppresses a pending completion notice for that client
without a background acknowledgement competing with the first save. Browsing
alone does not dismiss the durable notice. The completion dialog's explicit
**Open settings** action waits for confirmed acknowledgement before navigating.
The action claims the shared loader marker through acknowledgement and readback,
including against legacy loaders. Normal USB cleanup removes its loader node
without discarding queued or displayed unconfirmed-result feedback; that feedback
retains ownership until the user presses OK. Native transitions suspend and requeue
the feedback. Settings refreshes preserve active dismissal readback, and protected
USB cleanup preserves in-flight refreshes. A refused claim restores the safe completion
choice without sending dismissal. Busy refusals retry for
up to six seconds, reserving the rest of a twelve-second budget for strict
readback. Refusals refresh status; uncertain acknowledgements reconcile without
replaying dismissal. Unconfirmed readback invalidates cached completion proof
and shows **Unable to confirm** instead of repeating the old completion dialog.

The root **Apply changes** row is enabled only for saved changes awaiting restart,
with no pending save or other operation. Its Cancel/Restart confirmation enters
the existing protected style27 restart flow and sends one restart command.
Returning from About or either Uninstall dialog synchronizes the row with the
latest saved state. Wireless preparation requires its staged boot identity to
be a regular file containing exactly one UUID and newline (37 bytes).
Restart and Uninstall acquire operation ownership before closing Settings, then
acquire the progress view before sending the command. If another action owns the
client, Settings stays open with a prompt to try again in a moment.
Local Settings navigation uses the installed Mazda 400 ms list-slide classes,
reversing direction on Back. Dialog3 controls use Mazda's 200 ms entry fade.
Animation ownership is local to the elements; framework context, focus and native
transition ownership stay intact. Offline fixtures cover interrupted transitions
and missing/late animation events; they do not establish native timing or RAM.

Packaging verifies manifest completeness and exact file hashes in
`tooling/package-usb.sh` (earlier per-file tmpfs byte caps were removed in favor
of direct code-size discipline and functional testing, since artificial byte caps
do not prove unchanged Opera memory or timings). The
[dev.17 maintenance UI record](maintenance-loading.md) separates native 800×480
captures, spinner/input checks, lifecycle observations and nearby timing/RAM
measurements. Guide images retain their individual build provenance.

### Sparse native UI, voice loading, and composed payloads

With Startup optimizations (`base=1`) enabled, one authenticated renderer
selects MMUI Config blocks and VUI plugins from the applied Services choices and
regional firmware identity (`NA`, `EU`, or `ADR`). Retained native IDs and
attributes stay unchanged. The stock System UIA path remains in use when
disclaimer bypass is off. The composed set has 21 payload members (`oc_composed_names`
in `cmu/installer/core/oc-guard.c`, including the VUI redirect, CarPlay library
and XML variants, WL128x Soft Gemini coexistence firmware, and wireless tuning
configs); snapshots additionally pin the rendered MMUI XML and retained plugin
list before transaction preparation. Selected stock plugin hashes are checked
before preparation and again at sealing. VUI inputs must reside on the verified
OEM root filesystem even when another device presents identical bytes. Rendering
checks the saved MMUI source against its stock pin before preparation; an
unrelated damaged backup does not prevent Uninstall. Root alias ownership is
captured from staged private inodes before linking, so a failed lookup or
publication can remove only owned names. The bounded `OCBP1` format keeps its
192-row limit (`OC_PLAN_ROWS`), with a planned maximum of ≤ 175 inputs including
the Nav helper, CarPlay, and wireless composed assets.

The VUI service hardcodes its configuration path. A size- and SHA-guarded
24-byte data replacement redirects that string to `/tmp/open-connect/v.xml`.
Its 95,537-byte ELF is copied once to private tmpfs, with a same-inode hold;
retained plugin libraries and XML files are symlinks to unchanged stock files.
Native selection stages those sealed outputs into RAM; on a slow-path mismatch
before debit, `install --boot-recover` (which replaced the earlier shell
recovery path) reconciles, verifies and reseals `boot.plan` so `startup-hook.sh`
can re-run `open-connect-boot-select select` against the same sealed outputs.
The existing read-only `check` command remains read-only.

Compatible dev.15 media can remove dev.16 or reinstall dev.15 from preserved
stock originals with the same OC2 choices. There is no dev.15 version-based
downgrade refusal. The new VUI ELF/config/plugin paths remain reopenable through
persistent-state purge. Disclaimer bypass retains dev.15's narrower System UIA
lifetime: its existing native mapping remains readable, while its persistent
pathname can become dangling until the required restart. Fresh browser context
and fresh native pathname opens are separate qualification checks.

When Base and Wireless are both on, a separate finite Nav gate waits twenty
seconds after stock stage_3. SM releases it on normal exit or its 22-second
timeout. It has no CarPlay or NMS dependency; stock Nav prerequisites and NNG's
demand-start policy are preserved. The [dev.16 bench record](sparse-native-loading.md)
reports measured Nav service readiness, own RAM, native mappings and OEM interactions separately from
voice/audio or licensed guidance qualification. Host checks alone establish none
of those device outcomes.
In dev.16, the installed Settings session copied sixteen files, excluding the
SM composer, while active writes executed the verified persistent target
package's writer/renderer. (Post-dev.25 native C consolidation replaced that
shell path with the native `api` and `install` binaries, reducing the installed
boot Settings session to eight package files—`service.sh`, `console.sh`,
`VERSION`, `api`, `flush`, `runtime.js`, `dialog.js`, `settings.js`—plus
`files.sha256`, sharing already-staged RAM assets by hardlink.)
USB maintenance keeps the complete package. This avoids carrying install-time
assets in RAM solely to serve Settings status and commands.


The dev.10 payload stores active preferences as bounded, sorted `OC2` key/value
text inside the existing immutable snapshot. `record` remains the only durable
transaction authority; the six-field API and `OCBP1` boot-plan format are unchanged.
The packaged `services.tsv` owns optional service IDs, defaults, labels,
confirmations and exact SM members. `cmu/installer/core/oc-config.c` owns
canonical `OC2` preference parsing, validation, and writing, while
`preferences.awk` loads those validated keys for `sm-profile.awk` and
`ui-profile.awk`; `sm-profile.awk` is the single composer for both boards,
wireless arguments, service choices, qualified Base leaves and the Settings
worker.

Both profiles are rendered before preparing a transaction. A missing or repeated
claimed member therefore refuses the change while the prior state and Uninstall
remain usable. Sealing later attests those rendered bytes after physical targets
match. Maintenance validates the canonical `service-ids` list against that catalog.
The native selector validates choices against this list in the already
authenticated config, avoiding a separate catalog read before Service Manager.
The existing OCBP1 package row still guards the catalog metadata.

Audio sources contains **Source order**, **Pandora** and **SiriusXM**. Startup
optimizations controls `jcidvd` alongside the Aha/Stitcher/TV leaves — and
`jciDAB` on North American (`NA`) units only (on `EU` and `ADR` units, DAB
digital radio stays enabled and the 4 absent NA XM VUI plugins are omitted from
`vui-plugins.list`): Off retains stock autorun and native loading; On disables
autorun, hides the affected sources and omits their MMUI/voice modules. The
regional/hardware findings are recorded in
[DVD gating](reverse-engineering.md#dvd-hardware-and-regional-gating-offline-v74-na-analysis).

Upgrade reads prior `OC2` snapshots natively in C (`oc_prefs_parse` in
`cmu/installer/core/oc-config.c`). During migration from dev.15–dev.20
snapshots, `oc_build_install_prefs` (`cmu/installer/core/oc-compose.c`) accepts
the retired `service.dvd=0` or `1` entry and older sorted `service-ids` list,
validates them, and drops DVD from the newly written snapshot while preserving
`base` and all remaining choices. New decodes, commands and profiles require
the reduced catalog; there is no DVD toggle. Original baselines remain unchanged.

The stock 5-field baseline (`package=-`, emitted on fresh install and uninstall)
remains admitted; active 8-field dev.9 snapshot configs and older 5–7-field
active configs were retired and are refused by `oc-config.c` (`OC2` required).
Native selection tests check a single durable debit rather than treating plan
validation as selection.

## Qualification

The **0.3.0-dev.13** candidate from
[CI 45101730725](https://github.com/aeharding/open-connect/actions/runs/45101730725),
source `54ee059d504107af7cb00d6b4168fc0e4addf496`, passed the exact-CI dev.12 update
with choices and the stock-five baseline retained, normal installed Settings on
15555, a Base-off/Wireless-off sanity restart, and installed-UI Uninstall followed
by independent as-found stock verification. The
[matched wireless comparison](wireless-startup-speed.md) records all six timing
attempts, RAM components, the accepted CPU tradeoff and the checks' precise scope.
This does not qualify physical input/audio, long-parked behavior or a real-car release.


The **0.3.0-dev.10** Services candidate from
[CI 45016577830](https://github.com/aeharding/open-connect/actions/runs/45016577830),
source `0b5a4af74cdf8ab15014b3d6de63671fc4808666`, has live Settings and restoration
checks. The actual upgrade path was dev.9 → dev.10 `8a4a22be` → dev.10 `0b5a4af7`:
the first upgrade retained the choices and five-field stock baseline and emitted
canonical active preferences; the later reviewed update qualified completion,
Open settings and the corrected save path. Android Auto and
Pandora were each disabled through Settings, applied after restart, then restored;
the other integration remained running. Cancellation preserved the record and
Settings re-entry retained the saved choice. Base on stopped exactly the four
named DAB/TV/Stitcher members; Base off restored them. The original voice delay
was retained. [The complete-preset comparison](services-comparison.md) records
all timing attempts and their limits.

Independent dev.10 maintenance was then prepared by extracting the exact CI ZIP
again onto the existing SD, preserving the previous contents. The manually
launched maintenance UI selected **Uninstall** once. Its new stock kernel restored
the exact OEM hashes/modes, original startup and absent touchscreen NVRAM key;
the original UIA/MMUI libraries, SM configuration and Opera entry were loaded.
The boot helper, installed package/snapshot/record directory and product RAM
runtime were absent. DAB, TV, both Stitcher services, both Android Auto members
and Pandora were running. Physical root was read-only. The original five-field
baseline identity was retained until restoration; existing bench SSH and startup
instrumentation were preserved. This is as-found restoration, not a factory reset
or another physical USB-insertion qualification. Private supporting records are
`runs/services-pilots-20261122/independent-dev10-` preparation/prompt/camera and
`independent-dev10-verify-stock.out`. Physical-input/audio, Android-phone and
first-car checks remain open.


The **0.3.0-dev.8** bundle from
[CI 44942234519](https://github.com/aeharding/open-connect/actions/runs/44942234519),
source `c25d5202ddebfed15b2f3eab8cccedb54a244dad`, passed fresh installation,
dev.7 update and same-version reinstall retaining choices and an imported key,
wireless controls/restarts/reconnection, and uninstall from wireless enabled.
The [wireless qualification record](cmu/wireless-carplay.md#installed-development-candidate)
identifies the artifact, restoration checks and remaining limits. These checks
do not qualify audio, physical input or a real-car release.

The **0.3.0-dev.7** bundle from
[CI 44917434811](https://github.com/aeharding/open-connect/actions/runs/44917434811),
source `2bbc8ade53ea455bd923c0fd4ae487ee9e93e285`, has separate
[installed-preset measurements and maintenance qualification](base-comparison.md).
Its public manifest is
`e403bdd466a0e8d15bbcc787fa02268aaae3972fb704f88cb45d7efc6bfa8fed`.
Fresh defaults, native confirmations/cancellation, automatic restart, completion,
Open settings, same-version dev.7 reinstall, legacy dev.6 → dev.7 migration and
normal Settings uninstall were checked through the maintained flow. Base on
selected Warn after startup; disabling required a full restart to return to Info.
Other preferences and the original uninstall baseline were preserved. Earlier
physical-insertion and interruption records below retain their actual sources;
this new maintenance path used manual SD staging with the existing USB loader.

The [Services development qualification](pandora-comparison.md#maintenance-and-restoration-qualification)
records its exact measured and later maintenance artifacts. The final CI bundle
preserved Pandora off and existing preferences through normal update/restart/
completion/Open settings, then passed normal Settings Uninstall and independent
original-startup checks. The original physical service files were never changed.
Physical-input/audio and matching-car checks remain separate.

Current source targets exact regional baselines: **74.00.324A NA (`cmu150_NA`)**,
**74.00.324A EU (`cmu150_EU`)**, and **74.00.333A ADR (`cmu150_ADR`)**. On the NA
bench, the reviewed OEM-only bundle from [CI 44798623680](https://github.com/aeharding/open-connect/actions/runs/44798623680),
source `14919e1`, passed SD-staged install, automatic restart, completion,
Open settings and normal Settings Uninstall. Both feature preferences were
selected; all 32 public entries matched the installed package and runtime.
Uninstall restored all 19 intake files/metadata, absent touch NVRAM and original
loaded native/frontend code, with root read-only and product state removed.
This was a manual bench-source launch, not a distinct replacement-USB test.
See the [OEM-only regression record](reverse-engineering.md#oem-only-bundle-regression).

The earlier reviewed
incoming-frame correction's [CI bundle](https://github.com/aeharding/open-connect/actions/runs/44716935060)
passed host-staged fresh install, reinstall with preferences retained, automatic
restart, completion, Open settings and both preference pages. Its installed
payload matched all 32 public manifest entries, plus a private installation ID.
Normal Settings Uninstall restored all 19 intake hashes/metadata, original
native/frontend paths and saved touch NVRAM, with physical root read-only and
all product files, backups and runtime state removed.

The same artifact also passed the removable-USB install/restart/completion/Open
settings flow after software reauthorization through Mazda's normal detector.
A separate owner-performed physical insertion opened the correct prompt, which
was cancelled without reinstalling. Normal Settings Uninstall worked after the
original USB was physically removed. A temporary SD mount alias also supported
the unchanged loader for bench tests while SD reads, live CarPlay and Ethernet
worked together. See [USB and SD findings](reverse-engineering.md#v74-usb-launch-and-sd-bench-storage)
for source identity, exact launch methods and limits; this is not owner SD-install
support.

The same bundle passed a prepared-preference supply interruption, three selected
software starts, quick ACC resume without budget renewal, controlled frontend-loss
fallback and sustained-ACC renewal. A deliberate external NVRAM edit made Settings
Uninstall refuse without changing that value, startup or the record. A compatible
host-staged payload also finished cleanup after a controlled stop following stock
restoration and reboot. Wired CarPlay projection, a virtual focus input and return
to Mazda passed with both features selected. These are bounded correctness checks,
not timing, RAM, physical-input, audio, charging or long-term reliability results.

The earlier CI payload recovered its transaction but left the startup logo over
an already-ready CarPlay dialog. That failure is preserved separately from the
reviewed fix and its new-artifact results. See the
[v74 findings](reverse-engineering.md#v74-installer-port-and-native-code-placement)
for source/artifact identities, failed candidates and qualification limits.

Matched checks of both **Turn Display Off** and **Turn Display Off and Show Clock**
also passed on stock and this CI bundle. Sustained ACC shutdown retained the blank
or clock screen respectively, normal OEM software wake returned to unobscured
Home, and normal UI/ACC operations restored the original saved display state.
Physical wake controls remain untested.
The earlier inference of phone disconnection from missing host USB entries was
incorrect: stock wired CarPlay and input worked while those entries were absent
and the CMU's USB device-controller interface was UP. See the
[display and USB-role findings](reverse-engineering.md#display-off-startup-and-usb-role-on-v74).

A freshly extracted copy of the current OEM-only CI bundle also passed manual
SD maintenance: Install/update, automatic restart, completion and Open settings.
It retained Factory/Show and the original backup base. All 32 public entries in
the installed package/runtime matched CI; private INSTANCE was the sole addition.
This qualifies maintenance from fresh payload contents through the existing SD
bench path. The earlier physical USB insertion evidence retains its own source
identity; this is not another physical insertion test. No spare USB is required
for the bench maintenance check. Supporting record:
runs/v74-release-20261120T064850Z/release-batch/maintenance-qualification.json.

Show also produced a camera-visible warning after both normal ACC startup and
Mazda's controlled `GenericReboot(0)`. The earlier `/sbin/reboot` case selected
Mazda's unexpected-shutdown logo branch, which covered the warning until it ended.
Its logo-to-Home outcome remains recorded under those original conditions.

Normal Settings Uninstall after that fresh-SD reinstall also passed, removing
both owned packages/state and restoring all 19 intake hashes and mode/UID/GID,
saved absent touch NVRAM, original loaded native/frontend and read-only root.
A subsequent stock ACC start displayed the warning with live factory touch
configuration; normal long-Home returned the actual wired CarPlay grid.

The current bundle also resumed Fuel Economy Monitor after matched normal ACC
starts with Allow/Skip and Factory/Show. Both saved DriverInfo category 3 and
returned to the visible app using their respective selected/original native
routes. This adds a distinct startup continuation; audio playback is outside it.

Physical touch under a declared motion restriction, physical commander response,
remaining applicable startup/audio routes and matching-car installation remain
release gates.
No qualified v74 download or vehicle-ready claim is made.

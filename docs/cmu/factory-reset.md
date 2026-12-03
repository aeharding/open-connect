# What Mazda Factory Reset changes

**Factory Reset is a settings reset, not a firmware reinstall or an Open Connect
uninstall.** The inspected path clears user data and resets native settings.
It does not restore modified system files to their original bytes.

**Evidence:** offline analysis of North American **74.00.324A**. We have not
performed a complete Factory Reset on the supported firmware.

## The reset path

```mermaid
flowchart TD
    A["Settings: Factory Reset"] --> B["Reset vehicle settings and coordinate TAU"]
    B --> C["Create reset marker"]
    C --> D["SYSTEM: record reset, stop services, clear NVRAM settings"]
    D --> E["Reboot"]
    E --> F["Init sees marker and clears /data"]
```

This shows the successful path. Vehicle-settings errors can stop it before the
marker is created. Calling the reset script directly would skip that coordination.

| Location | What the inspected code establishes |
| --- | --- |
| `/data` | Init checks `perform_factory_reset`, then runs deletion of `/data/*`. |
| NVRAM `nv-config` | The factory-reset branch clears and commits this block. |
| `/data_persist` | Separate from `/data`; SYSTEM stores a factory-reset counter here. This is **not** proof that every file survives every service's reset handling. |
| System files | No original-file restoration appears in this path. A surviving hook could lose the settings or files it expects. |

In v74, SYSTEM increments `/data_persist/factoryResetNum.txt` before requesting
the reboot. It is a useful reset-detection lead, **not proof that the reset
completed** or that the counter survives an interrupted write.

## Open Connect's behavior

Open Connect keeps the installation intact, resets its preferences to stock-safe defaults, and starts with all optional features disabled. **Uninstall** remains the explicit action that restores pre-install files.

- **Detection:** Each active snapshot records Mazda's `/tmp/mnt/data_persist/factoryResetNum.txt` counter in an optional `reset-count` member (captured on install and upgrade, carried across settings changes). On boot, `open-connect-boot-select` checks both `factoryResetNum.txt` incrementing above the snapshot's saved count and `nv-config` (`lvds_speed_restriction`) being cleared to `absent` before debiting the 3-boot trial budget, handing off to `install --boot-recover` on the same boot (`OC_SLOW = 95`).
- **Reconciliation:** `install --boot-recover` verifies untouched rootfs targets and dependencies, resets every optional feature toggle to off, restores stock Mazda service defaults, resets Developer options (`uart=0`, `ssh=0`, clears the owner SSH key and prunes orphaned keys under `open-connect/keys/`), aligns `lvds_speed_restriction` to the pre-install baseline, updates `reset-count`, replenishes the 3-boot trial budget (`3`), and lets the immediate `boot-select` pass complete on the same boot so **Settings → Open Connect** and **Uninstall** work immediately.
- **Defense-in-depth:** **Uninstall**, USB recovery, and USB upgrade tolerate Mazda's cleared `lvds_speed_restriction` state (and reconcile a pending factory reset before upgrading), so removal or upgrade never fails with `nvram_changed` even if run before boot recovery. Unexpected foreign NVRAM writes still fail closed.

**Evidence & next check:** the native C detection, reconciliation, and defense-in-depth paths are verified offline under ASan/UBSan and static ARMv7 builds (with ARMv7 QEMU lifecycle coverage in `tests/run_arm_qemu.py`); full in-car TAU/VBS Factory Reset qualification on hardware remains pending (the bench lacks a TAU, so a partial bench reset must not be reported as the full vehicle flow). Track this in [#56](https://github.com/aeharding/open-connect/issues/56).

## Source anchors

The [74.00.324A package](wireless-carplay.md#firmware-source) contains:

- `libjciuiasyssettings.so`: `UIA_SYSSETTINGS_SetAllToFactoryDefaults`
  delegates to the Settings reset group.
- `svcjciblmsettings.so`: `BLM_Settings_FactoryResetTAU` at `0xdcbcc`
  checks vehicle-reset status, creates the marker and requests SYSTEM reset.
- `svcjciblmsystem.so`: `factoryReset` at `0x9ed80`, reset-counter writer
  at `0x86928`, and `SYSTEM_SMCM_ResetBoardThread` at `0x1288f4`.
- `init_cmu`: `cb_jci_check_factory_reset` at `0xa438`.

Addresses are analysis references for this exact package, not patch instructions.
Private source hashes and slices: `runs/firmware74-research/boundary-result.json`.

# Open Connect Bench USB 2.0 Matrix & Isolated 12V ACC Controller (`Rev 1.0`)

A passive, hardware-safe 3-device USB 2.0 High-Speed (`480 Mbps`) port selector + galvanically isolated 12 V ACC ignition relay built around a plug-in **Arduino Nano 3.0 (`ATmega328P`, CH340)** for automated Mazda CMU bench testing.

![Top 3D View](fab/render-top.png)

## Why This Board Exists

Mazda MZD Connect wired Apple CarPlay requires **Microchip FlexConnect (`0424:2530`) USB 2.0 Host/Device Role-Switch** directly on CMU Port 1. Any active USB hub IC breaks FlexConnect. This board uses **zero hub silicon** on the CMU Port 1 signal path—only three `WCH CH442E` (`~5 Ω` `Ron`, `~550 MHz` bandwidth, `~9–11 pF` `Con`) wideband passive analog switches over tightly coupled `90 Ω` differential pairs (`W = 0.24 mm`, `S = 0.14 mm`)—so wired CarPlay, wired Android Auto, and USB installer flash drives behave identically to plugging a physical cable directly into CMU Port 1.

## Key Features & Hardware-Enforced Safety

| Feature | Implementation | Safety Guarantee |
|---|---|---|
| **3-Device USB 2.0 HS Matrix** | `3× WCH CH442E` (`MSOP-10`, `~5 Ω / ~550 MHz`) 4:1 passive tree (`00=OFF`, `01=DEV0`, `10=DEV1`, `11=DEV2`) | Zero hub silicon; Mazda FlexConnect wired CarPlay native; `91.2 Ω` (`εr=4.4`) / `89.4 Ω` (`εr=4.6`) diff pairs, `0.247 mm` max intra-pair skew, unbroken `In1.Cu` GND + `≥ 2.53 mm` (`> 12× h`) `In2.Cu` guard halos under matched `2+2` `B.Cu` bridges |
| **Hardware Mutual Exclusion** | `CD74HC238M96` active-high 1-of-4 decoder sharing `USB_SEL[1:0]` with `CH442E` → `TBD62003AFWG` DMOS driver → `K1..K3` (`G5LE-1-DC5` SPDT) | Mechanically and combinatorially **impossible** to connect >1 device to `CMU_5V`, short `CMU_5V` to `KAC_5V`, or mismatch data and VBUS channels; firmware also blanks `MUX_OE_N` & `USB_EN` before mutating `SEL0/SEL1` |
| **Keep-Alive Charge + True 0.0 V Unplug** | `K4` (`KAC_MASTER` SPDT) switches `KAC_BUS` between `NC=KAC_5V` (idle phone charging) and `NO=R9` (`100 Ω 0.5 W` `CRGH1206F100R` bleed) | `250 ms` unplug pulse discharges `DEVx_VBUS` below `0.5 V` in `23.1 ms` (`0.000 V` by `250 ms`, `R9` peak `0.249 W < 0.5 W`) for genuine physical detach testing; `KAC_BLEED` stays asserted through `SETTLE_VBUS` so `K4` never glitches `KAC_5V` onto a newly selected device |
| **Galvanically Isolated 12 V ACC** | `K5` (`G5LE-1-DC5` 10 A SPDT) → `J6` (3-pin 5.08 mm screw terminal `COM / NO / NC`, `2.8 mm` `1 oz` outer copper) inside a 4-layer keepout moat | **`≥ 2.90 mm` verified 4-layer clearance** to ALL 5 V / GND tracks (`4.20 mm`), pads (`3.35 mm`), vias (`5.89 mm`), and filled copper zones (`2.90 mm`); zero ground loops between Mazda 12 V ACC and Mac mini |
| **Manual Override Pushbuttons (Never Stuck)** | `SW1` (`USB BTN` cycles `OFF→0→1→2→OFF`), `SW2` (`ACC BTN` toggles ACC), Schottky-OR `KAC_5V` + `NANO_5V` | Works standalone with `J8` (`STANDALONE`) when host USB is unplugged; host serial commands always take back control immediately |
| **macOS DTR Auto-Reset Blocker** | 2-pin jumper `J7` (`RUN/FLASH`) connecting `10 µF 16 V` `C9` (`NANO_RST → GND`) | Closing `J7` holds `min(RST) = 4.950 V` when macOS opens `/dev/cu.usbserial-*`; opening `J7` restores normal `avrdude` flashing (`0.025 V` reset pulse) |
| **ESD, High-Current Power & Worst-Case Relay Margin** | `4× USBLC6-2SC6` flow-through ESD arrays (clamped to local VBUS), `3 A` 1812 PTC `F1`, `2.0–2.2 mm` `1 oz` outer-layer power trunks, `470 µF` bulk cap `C10`, `TBD62003AFWG` (`Ron = 2.0 Ω typ / 3.25 Ω max`) | Worst-case `ngspice` (`4.75 V`, `56.7 Ω` coils, `Ron = 3.25 Ω`) via `J5` USB-C: `min(BOARD_5V) = 4.256 V`, `V(coil) = 4.026 V` (`+0.28 V` above `3.75 V` pick-up), flyback clamped at `5.25 V` |

## Exact Component Count & BOM Summary

**Total to solder: 62 parts across 61 board footprints** (`45` SMD + `17` THT, since `U1`'s Nano socket uses `2×` `1×15` female headers) **+ 2 clip-on 2.54 mm jumper shunts (`SH1, SH2`) = 64 purchasable items** across **27 component types** (33 grouped rows in the BOM CSVs), plus your plug-in **TZT Arduino Nano 3.0** and 4 non-BOM `M3` mounting holes (`H1..H4`). Zero QFN, zero BGA, zero 0402—every SMD IC has exposed leaded pins for hot-air + microscope soldering.

| Category | Qty | Packages | Parts |
|---|---:|---|---|
| **Active SMD ICs** | 9 | `3× MSOP-10`, `2× SOIC-16 (3.9 mm)`, `4× SOT-23-6` | `3× CH442E` (`U4..U6`), `1× CD74HC238M96` (`U2`), `1× TBD62003AFWG` (`U3`), `4× USBLC6-2SC6` (`U7..U10`) |
| **SMD Diodes & Fuse** | 3 | `2× SMA (DO-214AC)`, `1× 1812` | `2× SS34 / SSA34` 3 A 40 V Schottky (`D1, D2`), `1× 3 A` PTC (`F1`: `BSMD1812-300-16V` / `MF-MSMF300/6X-2`) |
| **SMD Resistors** | 16 | `15× 0603`, `1× 1206` | `2× 5.1k`, `6× 10k`, `7× 1k`, `1× 100 Ω 0.5 W` (`R9`: `CRGH1206F100R`) |
| **SMD LEDs** | 7 | `7× 0603` (color-matched) | `3× Green` (`PWR`, `DEV0`, `STAT`), `1× Blue` (`DEV1`), `1× Yellow` (`DEV2`), `1× Red` (`ACC`), `1× Amber` (`KAC`) |
| **SMD Capacitors** | 9 | `8× 0603`, `1× 0805` | `8× 100 nF 0603` (`C1..C8`), `1× 10 µF 16 V 0805` (`C9`) |
| **SMD USB-C Power Jack** | 1 | 6-pin SMD + 4 THT shield pegs | `1× HRO TYPE-C-31-M-17` (`J5`, LCSC `C283540`) |
| **Through-Hole (THT)** | 17 | 2.54 mm / 5.08 mm / relay / USB pins | `5× Omron G5LE-1-DC5` (`K1..K5`), `3× Molex 67643-3910` USB-A (`J2..J4`), `1× USB-B` (`J1`), `1× 3-pin 5.08 mm` screw terminal (`J6`), `2× 6×6 mm` tactile (`SW1, SW2`), `2× 1×2` male headers (`J7, J8`), `1× 470 µF` radial cap (`C10`, `D8 P3.5`), `2× 1×15` female headers (`U1` Nano socket) |
| **Clip-On Accessories** | 2 | `2.54 mm` shunt (non-soldered) | `2× 2.54 mm` jumper shunts (`SH1, SH2` for `J7` / `J8`) |
| **Total** | **64** | **62 soldered (45 SMD + 17 THT) + 2 shunts** | Full verified BOMs in [`fab/bom-lcsc.csv`](fab/bom-lcsc.csv) and [`fab/bom-digikey.csv`](fab/bom-digikey.csv); SMD centroids in [`fab/cpl.csv`](fab/cpl.csv) |

> **Ordering Split Note:** Every SKU in [`fab/bom-lcsc.csv`](fab/bom-lcsc.csv) and [`fab/bom-digikey.csv`](fab/bom-digikey.csv) is distributor-verified. Two parts are LCSC-only (`CH442E` `C150097` and `HRO TYPE-C-31-M-17` `C283540`) and one connector family (`Molex 67643-3910` USB-A, `0676433910-ND`, exact shell-peg match) should be ordered from DigiKey; all other 24 component types have verified SKUs at both distributors. *(Tip: order 2–3 spares of `CH442E` `C150097` and `0603` passives—they cost pennies.)*

> **Relay Note (`G5LE-1-DC5`):** Omron specifies a `100 mA @ 5 VDC` minimum permissible wetting load on `G5LE-1` silver-alloy contacts. `K1/K2` (phones) and `K5` (12 V ACC) sit well above this; `K3` (low-power USB flash drive `~30–80 mA`) and `K4` (`100 Ω` bleed `50 mA → 0 mA`) operate below `100 mA`, which is fine for bench automation duty cycles (if a future Rev 2 targets tens of thousands of flash-drive cycles, swap `K1..K4` to gold-clad signal relays). Do **not** blindly substitute `SRD-05VDC-SL-C` without verifying its footprint/coil datasheet against `G5LE-1-DC5`.

## Ordering from JLCPCB (Bare 4-Layer PCB — ~$2 + Shipping)

1. Generate (or verify) manufacturing files:
   ```bash
   ./hardware/bench-usb-mux/scripts/export_fab.sh
   ```
2. Upload [`fab/jlcpcb-gerbers.zip`](fab/jlcpcb-gerbers.zip) to JLCPCB (includes separate `bench-usb-mux-PTH.drl` and `bench-usb-mux-NPTH.drl` so mounting hole `H4` inside the 12 V ACC moat stays non-plated):
   - **Layers:** `4`
   - **Dimensions:** `99.6 × 89.6 mm` (`99.7 × 89.7 mm` in `bench-usb-mux-job.gbrjob` — cleanly inside JLCPCB's `≤ 100 × 100 mm` 4-layer promo tier)
   - **PCB Thickness:** `1.6 mm`
   - **Layer Stackup:** **`JLC04161H-7628`** (`0.2104 mm` prepreg, `1 oz` outer `F.Cu`/`B.Cu`, `0.5 oz` inner `In1.Cu`/`In2.Cu`, matching our `90 Ω` `0.24 mm / 0.14 mm` USB diff pairs)
   - **Surface Finish:** `ENIG-RoHS` (recommended for flat microscope hot-air soldering) or `LeadFree HASL`
   - **Impedance Control:** Optional (geometry targets `91.2 Ω @ εr=4.4` / `89.4 Ω @ εr=4.6`)
3. Order components using [`fab/bom-lcsc.csv`](fab/bom-lcsc.csv) (LCSC) + `Molex 67643-3910` (`0676433910-ND`) from [`fab/bom-digikey.csv`](fab/bom-digikey.csv) (DigiKey).

## Hand-Soldering, Power Rules & Bring-Up Order

1. **Hot-air SMD first (lowest profile → tallest):**
   - `3× CH442E` (`U4, U5, U6` — all Pin 1 dots face top-left)
   - `4× USBLC6-2SC6` (`U7..U10`), `U2` (`CD74HC238M96`), `U3` (`TBD62003AFWG` — both 3.9 mm narrow SOIC-16)
   - `J5` (`HRO TYPE-C-31-M-17` 6-pin USB-C power jack), `D1/D2` (`SS34`/`SSA34` SMA), `F1` (`3 A` 1812 PTC), `0603/0805/1206` resistors, caps, and color-matched LEDs (`PWR`, `D0`, `D1`, `D2`, `ACC`, `KAC`, `STAT`).
2. **Through-hole last:**
   - `SW1/SW2`, `J7/J8` headers, `2× 1×15` Nano female headers (`U1`), `C10` (`470 µF` radial — check `+` silkscreen), `J1` USB-B, `J2..J4` Molex USB-A, `J6` 3-pin 5.08 mm screw terminal (`COM / NO / NC`), and `K1..K5` relays.
3. **Power-off continuity checks (before plugging Nano or cables):**
   - Verify `BOARD_5V`, `KAC_5V`, and `CMU_5V` are NOT shorted to `GND`.
   - Verify `J6` (`COM`, `NO`, `NC`) reads `OL` (infinite resistance) to `GND` and `BOARD_5V`.
4. **Flash Arduino Nano firmware (with `J7` REMOVED):**
   ```bash
   # TZT CH340 Arduino Nano 3.0 uses the old ATmega328P bootloader (57600 baud):
   arduino-cli compile --fqbn arduino:avr:nano:cpu=atmega328old hardware/bench-usb-mux/firmware/bench_usb_mux
   arduino-cli upload  --fqbn arduino:avr:nano:cpu=atmega328old -p /dev/cu.usbserial-XXXX hardware/bench-usb-mux/firmware/bench_usb_mux
   ```
5. **Power & Jumper Rules (`J5`, `J7`, `J8`):**
   - **Always connect a 5 V / 3 A USB-C power supply to `J5` (`KAC_5V`) during normal operation.** Worst-case `ngspice` shows `J5` delivers `V(coil) = 4.026 V` (`+0.28 V` margin above Omron's `3.75 V` pick-up) during simultaneous 3-relay pull-in, whereas powering solely from the Nano's host USB drops through two series Schottkys (`V(coil) = 3.759 V` — marginal cold and insufficient when coils warm up).
   - **`J7` (`RUN/FLASH`):** Install shunt for normal operation to block macOS DTR resets whenever `oc bench mux` opens the serial port; remove shunt when flashing via `avrdude`.
   - **`J8` (`STANDALONE`):** **Leave OPEN whenever the Nano's USB cable is connected to the Mac mini.** Closing `J8` directly ties `BOARD_5V` to `NANO_5V` (bypassing `D2`) so `J5` USB-C can power the Nano for standalone pushbutton use when the host computer is physically unplugged.

## Host CLI Usage (`oc bench mux`)

All commands are **dry-run by default**; pass `--live` (before or after the subcommand) to open the serial port:

```bash
# Check status / ping (auto-discovers the Nano via PING, safely ignoring non-mux CH340 adapters)
oc bench mux ping --live
oc bench mux status --live

# Select CMU Port 1 USB device (break-before-make with 250ms 0.0V unplug bleed)
oc bench mux usb dev0 --wait --live   # iPhone SE
oc bench mux usb dev1 --wait --live   # Pixel 7a
oc bench mux usb dev2 --wait --live   # USB Flash Drive
oc bench mux usb unplug --wait --live # True 0.0V physical cable unplug

# Control Keep-Alive Charge (idle phone charging) & Isolated 12V ACC relay
oc bench mux kac on --live
oc bench mux kac off --live
oc bench mux acc on --live
oc bench mux acc off --live
oc bench mux acc cycle --off-seconds 40 --live
```

> **CH340 Coexistence Note:** Both the Arduino Nano 3.0 and the legacy LCUS-1 USB relay use CH340 (`1A86:7523`). `oc bench mux` safely identifies the mux controller via `PING`, and accepts `--port` or `OC_BENCH_MUX_PORT` to skip probing other CH340 ports (such as a CH340 UART console). If a legacy LCUS-1 relay is plugged in alongside this board, set `OC_ACC_RELAY_PORT` when calling legacy `oc bench acc` commands.

## Automated Pre-Fabrication Verification Suite

Run all 7 automated verification suites (KiCad 10 ERC, KiCad 10 DRC + schematic parity, 64-state netlist safety proof, `90 Ω` diff-pair/ampacity/4-layer isolation audit, 3× worst-case `ngspice` analog simulations, ASan/UBSan C++17 firmware tests + AVR `.hex` compilation, and host CLI unit tests):

```bash
./hardware/bench-usb-mux/verify/run_all.sh
```

| Suite | Verified Result |
|---|---|
| **[1/7] KiCad 10 Schematic ERC (`--severity-all`)** | **0 errors, 0 warnings** |
| **[2/7] KiCad 10 PCB DRC + Schematic Parity (`--refill-zones --severity-all`)** | **0 violations, 0 unconnected pads, 0 parity issues** |
| **[3/7] Exhaustive 64-State Netlist Proof (`verify/verify_netlist.py`)** | **64/64 GPIO states + Hi-Z reset + F1/D1/D2/C10/R9/J7/J8/SW1-2/7× LED polarities + 12 V ACC isolation PASS** |
| **[4/7] PCB `90 Ω` Diff-Pair, Ampacity & 4-Layer Isolation Audit (`verify/verify_pcb_geometry.py`)** | **`99.60 × 89.60 mm`; `W=0.24 mm, S_med=0.140 mm` (`91.2 / 89.4 Ω`), max skew `0.247 mm`, `0` traces on `In1.Cu`, `2.53 mm` min `In2.Cu` guard under `B.Cu` bridges; `1 oz` outer power trunks (`2.0–2.2 mm` VBUS/KAC, `2.8 mm` ACC); `≥ 2.90 mm` true 4-layer 12 V ACC clearance** |
| **[5/7] Worst-Case `ngspice` Transient Sims (`verify/sim/*.cir`)** | **DTR blocker `4.950 V` / `0.025 V`; worst-case 3-relay inrush (`4.75 V, 56.7 Ω, Ron=3.25 Ω`) `min(BOARD_5V)=4.256 V`, `V(coil)=4.026 V`, flyback `5.25 V`; VBUS bleed `<0.5 V` in `23.1 ms` (`0.000 V` @ `250 ms`, `R9` peak `0.249 W`)** |
| **[6/7] Firmware C++17 Tests (ASan/UBSan) + AVR `.hex` Compile** | **PASS (`atmega328old` + `atmega328`; covers mid-transition races, `millis()` wraparound, line-length rejection)** |
| **[7/7] Host CLI Unit Tests (`tests/test_bench_mux.py`)** | **9/9 PASS (dry-run default, pre/post `--live`/`--port`, non-ASCII noise, `--wait` target convergence)** |

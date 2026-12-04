# Open Connect Bench USB 2.0 Matrix & Isolated 12V ACC Controller (`Rev 1.0`)

A passive, hardware-safe 3-device USB 2.0 High-Speed (`480 Mbps`) port selector + galvanically isolated 12 V ACC ignition relay built around a plug-in **Arduino Nano 3.0 (`ATmega328P`, CH340)** for automated Mazda CMU bench testing.

![Top 3D View](fab/render-top.png)

## Why This Board Exists

Mazda MZD Connect wired Apple CarPlay requires **Microchip FlexConnect (`0424:2530`) USB 2.0 Host/Device Role-Switch** directly on CMU Port 1. Any active USB hub IC breaks FlexConnect. This board uses **zero hub silicon** on the CMU Port 1 signal path—only three `WCH CH442E` (`4.5 Ω`, `1 GHz`) wideband passive analog switches over length-matched `90 Ω` microstrip pairs—so wired CarPlay, wired Android Auto, and USB installer flash drives behave identically to plugging a physical cable directly into CMU Port 1.

## Key Features & Hardware-Enforced Safety

| Feature | Implementation | Safety Guarantee |
|---|---|---|
| **3-Device USB 2.0 HS Matrix** | `3× WCH CH442E` (`MSOP-10`) 4:1 passive tree (`00=OFF`, `01=DEV0`, `10=DEV1`, `11=DEV2`) | Zero hub silicon; Mazda FlexConnect wired CarPlay native; `0.010 mm` max intra-pair skew across all 6 pairs |
| **Hardware Mutual Exclusion** | `SN74HC238DR` active-high 1-of-4 decoder sharing `USB_SEL[1:0]` with `CH442E` → `TBD62003AFG` DMOS driver → `K1..K3` (`G5LE-1-DC5` SPDT) | Mechanically and combinatorially **impossible** to connect >1 device to `CMU_5V`, short `CMU_5V` to `KAC_5V`, or mismatch data and VBUS channels |
| **Keep-Alive Charge + True 0.0 V Unplug** | `K4` (`KAC_MASTER` SPDT) switches `KAC_BUS` between `NC=KAC_5V` (overnight idle phone charging) and `NO=R9` (`100 Ω 0.5 W` bleed) | `250 ms` unplug pulse discharges `DEVx_VBUS` below `0.5 V` in `23.1 ms` (`0.000 V` by `250 ms`) for genuine physical detach testing (e.g., A17 wired-to-wireless AA fallback) |
| **Galvanically Isolated 12 V ACC** | `K5` (`G5LE-1-DC5` 10 A SPDT) → `J6` (3-pin 5.08 mm screw terminal `COM / NO / NC`) inside a 4-layer copper-pour isolation moat | `≥ 4.78 mm` copper clearance to all 5 V / GND nets; zero ground loops between Mazda 12 V ACC and Mac mini |
| **Manual Override Pushbuttons (Never Stuck)** | `SW1` (`USB BTN` cycles `OFF→0→1→2→OFF`), `SW2` (`ACC BTN` toggles ACC), Schottky-OR `KAC_5V` + `NANO_5V` | Works standalone even when host PC is unplugged; host serial commands always take back control immediately |
| **macOS DTR Auto-Reset Blocker** | 2-pin jumper `J7` (`RUN/FLASH`) connecting `10 µF` `C9` (`NANO_RST → GND`) | Closing `J7` holds `min(RST) = 4.95 V` when macOS opens `/dev/cu.usbserial-*`; opening `J7` restores normal `avrdude` flashing (`0.025 V` reset pulse) |
| **ESD & Power Protection** | `4× USBLC6-2SC6` flow-through USB 2.0 ESD arrays (clamped to local VBUS), `3 A` PTC polyfuse `F1`, `470 µF` bulk cap `C10`, `TBD62003AFG` DMOS (`Ron ≈ 1 Ω`) | `min(BOARD_5V) = 4.672 V` under worst-case 3-relay simultaneous inrush; `V(coil) = 4.606 V` (`+0.86 V` above `3.75 V` pick-up threshold) |

## Exact Component Count & BOM Summary

**Total board parts to solder: 61 components across 19 unique component types** (zero QFN, zero BGA, zero 0402—every SMD IC has exposed leaded pins for easy hot-air + microscope soldering).

| Category | Qty | Packages | Parts |
|---|---:|---|---|
| **Active SMD ICs** | 9 | `3× MSOP-10`, `2× SOIC-16`, `4× SOT-23-6` | `3× CH442E`, `1× SN74HC238DR`, `1× TBD62003AFG`, `4× USBLC6-2SC6` |
| **SMD Diodes & Fuse** | 3 | `2× SMA`, `1× 1812` | `2× SS34` Schottky, `1× 3A PTC` (`MF-MSMF300/24X`) |
| **SMD Resistors** | 16 | `15× 0603`, `1× 1206` | `2× 5.1k`, `6× 10k`, `7× 1k`, `1× 100Ω 0.5W` |
| **SMD LEDs** | 7 | `7× 0603` | `PWR`, `DEV0`, `DEV1`, `DEV2`, `ACC`, `KAC`, `STAT` |
| **SMD Capacitors** | 9 | `8× 0603`, `1× 0805` | `8× 100nF`, `1× 10µF 16V` |
| **SMD USB-C Power Jack** | 1 | 6-pin 0.8mm+ pitch + 4 THT pegs | `1× GCT USB4125-GF-A` / `HRO TYPE-C-31-M-17` (`C283540`) |
| **Through-Hole (THT)** | 16 | Easy 2.54mm / 5.08mm / relay pins | `5× G5LE-1-DC5` (or `SRD-05VDC-SL-C`), `3× USB-A`, `1× USB-B`, `1× 3-pin 5.08mm terminal`, `2× 6×6mm tactile`, `2× 1×2 header + shunt`, `1× 470µF radial`, `1× Arduino Nano 2×15F socket` |
| **Total** | **61** | **All hand-solderable** | Full LCSC & DigiKey BOMs in [`fab/bom-lcsc.csv`](fab/bom-lcsc.csv) and [`fab/bom-digikey.csv`](fab/bom-digikey.csv) |

> **Note:** `U1` (TZT Arduino Nano 3.0 CH340) plugs into two `1×15` 2.54 mm female headers so it is field-replaceable without desoldering.

## Ordering from JLCPCB (Bare 4-Layer PCB — ~$2 + Shipping)

1. Generate (or verify) manufacturing files:
   ```bash
   ./hardware/bench-usb-mux/scripts/export_fab.sh
   ```
2. Upload [`fab/jlcpcb-gerbers.zip`](fab/jlcpcb-gerbers.zip) to JLCPCB:
   - **Layers:** `4`
   - **Dimensions:** `100.0 × 90.0 mm` (qualifies for JLCPCB's `≤ 100×100 mm` 4-layer promo tier)
   - **PCB Thickness:** `1.6 mm`
   - **Layer Stackup:** **`JLC04161H-7628`** (matches the `0.2104 mm` prepreg used for our `90 Ω` USB `0.22 mm / 0.13 mm` diff pairs!)
   - **Surface Finish:** `ENIG-RoHS` (recommended for flat microscope hot-air soldering) or `LeadFree HASL`
   - **Impedance Control:** Optional (trace geometry already targets `90.0 Ω` at `εr = 4.6` / `91.8 Ω` at `εr = 4.4`)
3. Order components from [`fab/bom-lcsc.csv`](fab/bom-lcsc.csv) (LCSC) or [`fab/bom-digikey.csv`](fab/bom-digikey.csv) (DigiKey). *(Tip: order 2–3 spares of `CH442E` `C150097` and `0603` passives—they cost pennies.)*

## Hand-Soldering & Bring-Up Order

1. **Hot-air SMD first (lowest profile → tallest):**
   - `3× CH442E` (`U4, U5, U6` — all Pin 1 dots face top-left!)
   - `4× USBLC6-2SC6` (`U7..U10`), `U2` (`SN74HC238DR`), `U3` (`TBD62003AFG`)
   - `J5` (6-pin USB-C power jack), `D1/D2` (`SS34`), `F1` (`3A PTC`), `0603/0805/1206` resistors, caps, and LEDs
2. **Through-hole last:**
   - `SW1/SW2`, `J7/J8` headers, `2×15` Nano female headers, `C10` (`470 µF` radial — watch `+` silkscreen!), `J1` USB-B, `J2..J4` USB-A, `J6` 5.08 mm screw terminal, and `K1..K5` relays.
3. **Power-off continuity checks (before plugging Nano or cables):**
   - Verify `BOARD_5V`, `KAC_5V`, and `CMU_5V` are NOT shorted to `GND`.
   - Verify `J6` (`COM`, `NO`, `NC`) has `OL` (infinite resistance) to `GND` and `BOARD_5V`.
4. **Flash Arduino Nano firmware (with `J7` REMOVED):**
   ```bash
   # TZT CH340 Arduino Nano 3.0 uses the old ATmega328P bootloader (57600 baud):
   arduino-cli compile --fqbn arduino:avr:nano:cpu=atmega328old hardware/bench-usb-mux/firmware/bench_usb_mux
   arduino-cli upload  --fqbn arduino:avr:nano:cpu=atmega328old -p /dev/cu.usbserial-XXXX hardware/bench-usb-mux/firmware/bench_usb_mux
   ```
5. **Install shunt jumpers `J7` (`RUN/FLASH`) and `J8` (`STANDALONE`):**
   - `J7` installed blocks macOS DTR resets whenever `oc bench mux` opens the port.
   - `J8` installed allows `KAC_5V` to power the Nano so the physical `USB BTN` and `ACC BTN` work standalone even when the host computer is disconnected.

## Host CLI Usage (`oc bench mux`)

All commands are **dry-run by default**; pass `--live` to open the serial port:

```bash
# Check status / ping (auto-discovers the Nano via PING, safely ignoring legacy LCUS-1 relays)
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

## Automated Pre-Fabrication Verification Suite

Run all 6 automated verification suites (KiCad 10 ERC, KiCad 10 DRC + schematic parity, 64-state netlist safety proof, `90 Ω` diff-pair geometry/skew audit, 3× `ngspice` analog simulations, ASan/UBSan C++ firmware tests, and AVR `.hex` compilation):

```bash
./hardware/bench-usb-mux/verify/run_all.sh
```

| Suite | Result |
|---|---|
| KiCad 10 Schematic ERC (`--severity-all`) | **0 errors, 0 warnings** |
| KiCad 10 PCB DRC + Schematic Parity (`--refill-zones --severity-all`) | **0 violations, 0 unconnected pads, 0 parity issues** |
| Exhaustive 64-State Netlist Proof (`verify/verify_netlist.py`) | **64/64 GPIO states + Hi-Z reset + 12 V ACC isolation PASS** |
| PCB `90 Ω` Diff-Pair & Plane Audit (`verify/verify_pcb_geometry.py`) | **`W=0.22mm, S=0.13mm` (`90.0–91.8 Ω`), max skew `0.010 mm`, 0 splits in `In1.Cu` GND, `4.78 mm` min 12 V ACC clearance** |
| `ngspice` Analog Transient Sims (`verify/sim/*.cir`) | **DTR blocker `4.950 V` / `0.025 V`; 3-relay inrush `4.672 V` (`Vcoil=4.606 V`); VBUS bleed `<0.5 V` in `23.1 ms` (`0.000 V` @ `250 ms`)** |
| Firmware C++17 Tests (ASan/UBSan) + AVR `.hex` Compile | **PASS (`atmega328old` + `atmega328`)** |

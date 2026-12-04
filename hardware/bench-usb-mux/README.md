# Open Connect Bench USB 2.0 Matrix & Isolated 12V ACC Controller (Rev 2.0)

Hardware-enforced, **100% turnkey JLCPCB-assembled (SMD + THT — zero soldering required)** **2×3 passive USB 2.0 High-Speed (480 Mbps) crossbar** plus **galvanically isolated 12V ACC ignition relay** for the `open-connect` Mazda CMU bench.

Plug in a stock **TZT Arduino Nano 3.0 (ATmega328P, CH340 USB, 16 MHz, 5V)** into the pre-soldered 1×15 sockets (`J10`/`J11`), drop one 2.54 mm jumper shunt onto `J7`, and every bench device can switch seamlessly between **Mazda CMU Port 1** and **Mac mini wired USB** under software (`oc bench mux`) or physical front-panel buttons (`USB`, `HOST`, `ACC`).

---

## What Rev 2.0 Adds Over Rev 1.0

1. **Dual-Host Upstream Switching (`CMU ↔ MINI`):**
   - Switch any of `DEV0` (iPhone SE), `DEV1` (Pixel 7a), or `DEV2` (USB Installer Flash Drive) between **Mazda CMU Port 1 (`J1`)** and **Mac mini wired USB (`J9`)** with **zero USB hub silicon** (preserves native Mazda FlexConnect CarPlay and USB role-swap).
   - Recovers Android `adb tcpip` after reboot, flashes APKs/OS images over wired USB, and rewrites the USB installer flash drive (`DEV2`) completely hands-free from `mini.home.arpa` — even if Wi-Fi is down.
2. **100% Full-Turnkey JLCPCB PCBA (SMD + THT, Zero Soldering):**
   - Every single one of the **75 board parts (26 unique SKUs, 100% top-side)** is in stock in JLCPCB's live SMT/THT assembly catalog (`1,481` to `50.7M` pcs).
   - **12 Basic SMD SKUs ($0 Extended fee)** + **9 Extended SMD SKUs** + **5 Extended THT SKUs** — only `$14.94/board` in parts.
   - Pre-soldered 1×15 female headers (`J10`/`J11`) accept your existing TZT Arduino Nano 3.0 with zero soldering.
3. **2-Stage Passive USB 2.0 High-Speed Signal Path (`~8.5 Ω` total Ron):**
   - Stage 1: **WCH CH442E (`U4`, `C150097`)** dual SPDT (`CMU ↔ MINI`, 550 MHz, ~5 Ω).
   - Stage 2: **TI SN74CB3Q3253PWR (`U5`, `C2653268`)** 500 MHz, 3.5–4 Ω flat-Ron, 3.5 pF, 5V-tolerant dual 4:1 FET switch (powered by Basic `XC6206P332MR-G` 3.3V LDO `U12`).
   - All 6 USB 2.0 differential pairs (`CMU`, `MINI`, `HOST`, `DEV0`, `DEV1`, `DEV2`) are impedance-matched (`90 Ω` on `JLC04161H-7628`) and length-matched to **`<= 0.010 mm` skew**.

---

## Hardware Architecture & Safety Invariants

| Domain | Design Implementation | Enforced Hardware Guarantee |
|---|---|---|
| **Upstream Host VBUS (`K6`)** | 1× Hongfa `HF3FF/005-1ZTF` 10A SPDT (`COM=ACTIVE_HOST_5V`, `NC=CMU_5V`, `NO=MINI_5V`), 10k pull-down `R17` on `HOST_SEL` | Physically impossible for `CMU_5V` and `MINI_5V` to short. Power-on/reset fails safe to **CMU**. Firmware switches `K6` **100% dry (`USB_EN=0`, `MUX_OE_N=1`)** with `>= 25 ms` settle time. |
| **Downstream VBUS Mutual Exclusion (`U2`, `U3`, `K1..K3`)** | `CD74HC238M96` 1-of-8 decoder (`Y1..Y3`) → `TBD62003AFWG` 7-ch DMOS driver → `K1..K3` (`COM=DEVx_VBUS`, `NC=KAC_BUS`, `NO=ACTIVE_HOST_5V`) | Physically impossible for `> 1` device to connect to `ACTIVE_HOST_5V` across all **128/128** GPIO states + Hi-Z reset. |
| **True 0.0V Unplug Bleed (`K4`, `R9`)** | `K4` switches `KAC_BUS` between `KAC_5V` (`NC`) and `R9` (`100 Ω 0.5W` 1206 to `GND`, `NO`) | Forces `KAC_BUS < 0.5V` in **23.1 ms** (`0.000000V` at 250 ms) so idle phones see a true physical cable detach; `K4` stays on bleed throughout `SETTLE_VBUS` to prevent K4-vs-K1..3 race. |
| **Galvanically Isolated 12V ACC (`K5`, `J6`, `H4`)** | Dedicated bottom-right 4-layer copper keepout (`ACC_12V_ISOLATION_KEEPOUT`), 2.8 mm 1oz traces, NPTH mounting hole `H4` | `ACC_COM`/`NO`/`NC` touch ONLY `K5` contacts & `J6`; **minimum 4-layer clearance = `2.96 mm`** (`>= 2.5 mm` everywhere across tracks, pads, vias, and filled GND zones; `3.41 mm` to `H4`). |
| **DTR Auto-Reset Blocker (`J7`, `C9`)** | 2-pin header `J7` + `10 µF 25V` ceramic `C9` on `NANO_RST` | `J7 CLOSED` (normal run): `min(RST) = 4.950V` when host opens serial port (zero unintended resets). `J7 OPEN`: `min(RST) = 0.025V` for `avrdude` flashing. |
| **5× Flow-Through USB ESD (`U7..U11`)** | `USBLC6-2SC6` on `CMU`, `MINI`, `DEV0`, `DEV1`, `DEV2`, each clamped to its own local VBUS | Zero sneaky `BOARD_5V` back-feed onto unpowered ports. |
| **Dual-Source Power + PTC (`J5`, `F1`, `D1`, `D2`, `C10`)** | 5V/3A USB-C `J5` (`5.1k` `CC1/CC2`) → `3A` PTC `F1` → `SS34` Schottky-OR (`D1`/`D2`) → `470 µF` SMD `C10` | Sustains simultaneous 4-relay inrush (`K_dev+K4+K5+K6`) + `1.0 A` KAC phone charging with **`4.097V`** coil voltage (`+0.35V` above `3.75V` pick-up) and clamped `4.92V` flyback. |

---

## Turnkey Ordering Guide on JLCPCB (Zero Soldering)

JLCPCB does not support unauthenticated share-cart links, so upload these **3 pre-generated, verified files** directly at **[https://cart.jlcpcb.com/quote](https://cart.jlcpcb.com/quote)**:

1. **Gerber ZIP:** `fab/jlcpcb-gerbers.zip`
2. **PCBA BOM:** `fab/bom-jlcpcb-pcba.csv` (38 grouped lines, 75 assembled parts, 100% live-stock LCSC codes)
3. **PCBA CPL:** `fab/cpl-jlcpcb-pcba.csv` (75 top-side SMD + THT placements with JLCPCB tape-and-reel rotation offsets applied)

### Exact JLCPCB Order Settings
- **Base Material:** FR-4, **4 Layers**, Dimensions auto-detected: **99.6 × 89.6 mm** (`< 100 × 90 mm` promo tier)
- **PCB Qty:** **5** (minimum; assemble **2** boards, keep 3 spare bare PCBs)
- **Layer Stackup:** **`JLC04161H-7628`** (mandatory for 90 Ω USB 2.0 impedance: `0.2104 mm` prepreg, `er = 4.4–4.6`)
- **PCB Thickness:** `1.6 mm` | **Outer Copper:** `1 oz` | **Inner Copper:** `0.5 oz`
- **Surface Finish:** **`ENIG-RoHS`** (recommended for flat fine-pitch USB-C/TSSOP-16/MSOP-10; `LeadFree HASL` saves `~$17`)
- **PCB Assembly:** **ON** → **PCBA Type: Economic**, **Assembly Side: Top Side**, **PCBA Qty: 2**
  - Upload `fab/bom-jlcpcb-pcba.csv` + `fab/cpl-jlcpcb-pcba.csv`
  - Confirm **THT assembly** is checked for the 5 THT SKUs (`K1..K6`, `J2..J4`, `J6`, `J7/J8`, `J10/J11`)
  - **Visual sanity check before checkout:** In JLCPCB's 3D Placement Preview, glance at the Pin 1 dots on `U2`, `U3`, `U4`, `U5`, `U7..U12`, polarity bar on `C10`/`D1`/`D2`, and front edge alignment of `J1`/`J5`/`J9` (USB-C) and `J2..J4` (USB-A). Rotate any part in the preview UI if JLCPCB changed a reel orientation.

### Itemized Live JLCPCB Cost Estimate (2 Assembled Turnkey Boards + 3 Spare PCBs)

| Line Item | Qty | Est. Cost (USD) |
|---|---:|---:|
| 5× 4-Layer 99.6×89.6 mm PCBs (`JLC04161H-7628`, ENIG) | 5 pcs | ~$24.00 *(~$7 with HASL)* |
| Economic Top-Side PCBA Setup + Stencil | 1 | ~$9.50 |
| Extended Component Loading Fees (9 SMD + 5 THT Extended SKUs × $3) | 14 SKUs | $42.00 |
| THT Hand-Soldering Assembly (14 THT parts × 2 boards) | 2 boards | ~$6.00 |
| Components (`26` unique SKUs, `75` parts/board @ **$14.94/board**) | 2 boards | ~$29.88 |
| **Estimated Subtotal (before shipping)** | **2 turnkey boards** | **~$111.38** *(~$94 with HASL)* |

### What You Plug In When Boards Arrive (Zero Soldering!)
1. **Your TZT Arduino Nano 3.0** → press straight into `J10`/`J11` with the **USB-mini connector facing the LEFT edge** (matching the `<-USB  NANO v3  ICSP->` silkscreen and USB-mini box).
2. **1× standard 2.54 mm jumper shunt** on `J7` (`RUN`): leave **OFF** while flashing firmware, then push **ON** for daily operation. *(Leave `J8` `STBY` **OPEN** when the Nano is plugged into Mac mini USB; only close `J8` for standalone button-only use without a host PC.)*

---

## Rev 2.0 Pin Map & Serial Protocol (`115200 8N1`)

| Nano Pin | Socket Pin | Net | Hardware Function | Fail-Safe Pull |
|---|---|---|---|---|
| `D2` | `J10.5` | `USB_SEL0` | `U2.1 (A0)` + `U5.14 (S0)` | `10k` PD (`R3`) |
| `D3` | `J10.6` | `USB_SEL1` | `U2.2 (A1)` + `U5.2 (S1)` | `10k` PD (`R4`) |
| `D4` | `J10.7` | `USB_EN` | `U2.6 (E3)` (gates all VBUS relays `K1..K3`) | `10k` PD (`R5`) |
| `D5` | `J10.8` | `MUX_OE_N` | `U4.9 (~EN)` + `U5.1/15 (~1OE/~2OE)` (active-LOW) | `10k` PU (`R6`) |
| `D6` | `J10.9` | `KAC_BLEED` | `U3.5 -> K4` (`1` = 100 Ω bleed to 0.0V) | `10k` PD (`R7`) |
| `D7` | `J10.10` | `ACC_CTL` | `U3.4 -> K5` (`1` = 12V ACC ON) | `10k` PD (`R8`) |
| `D8` | `J10.11` | `BTN_USB` | `SW1` (active-LOW, `INPUT_PULLUP` + `100nF C7`) | Internal PU |
| `D9` | `J10.12` | `BTN_ACC` | `SW2` (active-LOW, `INPUT_PULLUP` + `100nF C8`) | Internal PU |
| `D10` | `J10.13` | `HOST_SEL` | `U4.1 (IN)` + `U3.6 -> K6` (`0`=CMU, `1`=MINI) | `10k` PD (`R17`) |
| `D11` | `J10.14` | `LED_KAC_DRV` | `D8` Green LED (Keep-Alive Charge active) | — |
| `D12` | `J10.15` | `LED_STAT_DRV` | `D9` White LED (Heartbeat / serial activity) | — |
| `A0` (`D14`) | `J11.4` | `BTN_HOST` | `SW3` (active-LOW, `INPUT_PULLUP` + `100nF C11`) | Internal PU |

### Host CLI Usage (`oc bench mux`)

Dry-run by default; pass `--live` to open the serial port and mutate hardware state:

```bash
# Probe controller & check status (shows active host, USB device, KAC, ACC)
oc bench mux ping --live
oc bench mux status --live

# Switch iPhone SE (DEV0) to Mazda CMU Port 1 (default host) with 0.0V bleed + settle wait
oc bench mux usb dev0 --host cmu --wait --live

# Switch Pixel 7a (DEV1) to Mac mini wired USB (recover adb tcpip / fastboot!)
oc bench mux usb dev1 --host mini --wait --live

# Switch USB Installer Flash Drive (DEV2) to Mac mini to write a new image, then back to CMU
oc bench mux usb dev2 --host mini --wait --live
oc bench mux host cmu --wait --live

# Power-cycle Mazda CMU via isolated 12V ACC relay (40s cold boot default)
oc bench mux acc cycle --live
```

### Flashing the TZT Arduino Nano 3.0

```bash
# 1. Remove jumper shunt J7 (RUN) so avrdude can pulse DTR reset
# 2. Compile & upload (TZT CH340 Nano uses the old bootloader: atmega328old)
arduino-cli compile --fqbn arduino:avr:nano:cpu=atmega328old hardware/bench-usb-mux/firmware/bench_usb_mux
arduino-cli upload  --fqbn arduino:avr:nano:cpu=atmega328old -p /dev/cu.usbserial-* hardware/bench-usb-mux/firmware/bench_usb_mux
# 3. Reinstall jumper shunt J7 (RUN) so opening serial never resets the controller
```

---

## Automated Pre-Fabrication Verification (7/7 Passing)

Run `./hardware/bench-usb-mux/verify/run_all.sh` to reproduce every check from scratch:

1. **KiCad 10 Schematic ERC (`--severity-all`):** `0 Errors, 0 Warnings`
2. **KiCad 10 PCB DRC + Schematic Parity (`--refill-zones --severity-all`):** `0 Violations, 0 Warnings, 0 Unconnected, 0 Parity Issues`
3. **Exhaustive 128-State Dual-Host Netlist Safety Proof (`verify_netlist.py`):** `128/128` GPIO combinations + Hi-Z power-on reset proven — zero dual-host shorts, zero VBUS collisions, zero D+/D- swaps, 100% Data↔VBUS↔Host lockstep.
4. **PCB 90-Ω Diff-Pair, Ampacity, 4-Layer Isolation & JLCPCB BOM↔CPL Audit (`verify_pcb_geometry.py`):**
   - Board size: `99.60 × 89.60 mm`
   - Reference planes: `0` traces on `In1.Cu`; `2.46 mm` min `In2.Cu` clearance to all `B.Cu` USB bridges (`>= 2.0 mm`)
   - All 6 USB pairs (`CMU`, `MINI`, `HOST`, `DEV0`, `DEV1`, `DEV2`): `W = 0.24 mm`, `S_med = 0.140 mm` → `Zdiff = 91.2 Ω (er=4.4) / 89.4 Ω (er=4.6)`, **max skew = `0.010 mm`**
   - 9 high-current VBUS/KAC/HOST trunks on 1oz `F.Cu`/`B.Cu` (`2.0–2.2 mm`); 12V ACC `2.8 mm`
   - True 4-layer 12V ACC galvanic isolation: **`2.96 mm` min overall** (`tracks=3.14 mm, pads=2.96 mm, vias=4.18 mm, filled zones=3.20 mm, H4 NPTH=3.41 mm`)
   - JLCPCB Turnkey PCBA BOM↔CPL: **100% 1:1 match across all 75 top-side SMD+THT parts**
5. **ngspice Worst-Case Analog Transient Sims (`verify/sim/*.cir`):**
   - DTR Reset Blocker: `J7 CLOSED min(RST) = 4.950V`, `J7 OPEN min(RST) = 0.025V`
   - 4-Relay `HF3FF` Inrush (`63 Ω` min, `Ron = 3.25 Ω` max) + `1.0 A` KAC load: `5.0V nom V(coil) = 4.097V (+0.35V over 3.75V pickup)`, flyback clamped at `4.92V`
   - VBUS 0.0V Bleed: `< 0.5V` in `23.1 ms`, `V(250 ms) = 0.000000V`, `R9` peak `0.249W (< 0.5W)`
6. **Firmware Verification:** Host C++17 ASan/UBSan state-machine unit tests **PASS** + `arduino-cli` `.hex` builds for both `atmega328old` and `atmega328`.
7. **Host CLI Unit Tests (`tests/test_bench_mux.py`):** **10/10 PASS** (dry-run default, `host`, atomic `usb --host`, `--wait` convergence checks for both channel & host, CH340 PING discovery).

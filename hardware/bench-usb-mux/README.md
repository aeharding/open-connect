# Open Connect Bench USB 2.0 Matrix & Isolated 12V ACC Controller (Rev 2.0)

Hardware-enforced, **100% turnkey JLCPCB-assembled (SMD + THT — zero soldering required)** **2×3 passive USB 2.0 High-Speed (480 Mbps) crossbar** plus **galvanically isolated 12V ACC ignition relay** for the `open-connect` Mazda CMU bench.

Plug in a stock **TZT Arduino Nano 3.0 (ATmega328P, CH340 USB, 16 MHz, 5V)** into the pre-soldered 1×15 sockets (`J10`/`J11`), drop one 2.54 mm jumper shunt onto `J7`, and every bench device can switch seamlessly between **Mazda CMU Port 1** and **Mac mini wired USB** under software (`oc bench mux`) or physical front-panel buttons (`USB`, `HOST`, `ACC`).

---

## What Rev 2.0 Adds Over Rev 1.0

1. **Dual-Host Upstream Switching (`CMU ↔ MINI`):**
   - Switch any of `DEV0` (iPhone SE), `DEV1` (Pixel 7a), or `DEV2` (USB Installer Flash Drive) between **Mazda CMU Port 1 (`J1`)** and **Mac mini wired USB (`J9`)** with **zero USB hub silicon** (preserves native Mazda FlexConnect CarPlay and USB role-swap).
   - Recovers Android `adb tcpip` after reboot, flashes APKs/OS images over wired USB, and rewrites the USB installer flash drive (`DEV2`) completely hands-free from `mini.home.arpa` — even if Wi-Fi is down.
2. **100% Full-Turnkey JLCPCB PCBA (SMD + THT, Zero Soldering):**
   - Every single one of the **91 board parts (27 unique SKUs, 100% top-side)** is in stock in JLCPCB's live SMT/THT assembly catalog.
   - **14 Basic SMD SKUs ($0 Extended fee)** + **8 Extended SMD SKUs** + **5 Extended THT SKUs** (**13 Extended SKUs total**) — `~$17.07/board` in parts.
   - Pre-soldered 1×15 female headers (`J10`/`J11`) accept your existing TZT Arduino Nano 3.0 with zero soldering.
3. **3-Stage 6.1 GHz Ultra-Low-Capacitance Passive USB 2.0 HS Matrix (`4× TI TS3USB3000RSER`, `C882807`):**
   - One unified Extended SKU (`U4` Host Mux `CMU ↔ MINI`, `U5` Group Mux `M01/M12`, `U6` `DEV0/OFF`, `U13` `DEV1/DEV2`), `0.50 mm`-pitch `UQFN-10`, **`1.4–1.6 pF` `Con`**, flat **`~3.9 Ω` `Ron`** across `0–3.6 V`, powered by Basic `3.3 V` LDO `U12` (`XC6206P332MR-G`, `C5446`) with Basic `5.1k/10k` level-shift dividers (`R28..R33`) and `B5819W` (`D11`) open-drain `~OE` blocking diode.
   - Full cascaded end-to-end bandwidth (3× `TS3USB3000RSER` + 2× `USBLC6-2SC6`): **`528.8 MHz` absolute `-3 dB` BW** (**`0.47 dB` AC rolloff at 240 MHz USB 2.0 HS Nyquist**, `-2.72 dB` at 480 MHz).
   - All **8** USB 2.0 differential pairs (`CMU`, `MINI`, `HOST`, `M01`, `M12`, `DEV0`, `DEV1`, `DEV2`) are impedance-matched (`91.2 Ω` / `89.4 Ω` on `JLC04161H-7628`), tightly coupled (`>= 70.1%` on all 6 long pairs, `>= 69.0%` end-to-end incl. `SOT-23-6` bodies, `maxGap <= 1.69 mm`), and routed length-matched to **`<= 0.050 mm` skew** (5/8 pairs have zero vias; 3/8 pairs use one tiny symmetric `2+2` B.Cu hop over a `>= 2.21 mm` unbroken `In2.Cu` solid GND guard halo).

---

## Hardware Architecture & Safety Invariants

| Domain | Design Implementation | Enforced Hardware Guarantee |
|---|---|---|
| **Upstream Host VBUS (`K6`)** | 1× Hongfa `HF3FF/005-1ZTF` 10A SPDT (`COM=ACTIVE_HOST_5V`, `NC=CMU_5V`, `NO=MINI_5V`), 10k pull-down `R17` on `HOST_SEL` | Physically impossible for `CMU_5V` and `MINI_5V` to short. Power-on/reset fails safe to **CMU**. Firmware enforces a **`20 ms` `K1..K3` release guard** before `K6` flips and a **`25 ms` `SETTLE_HOST` guard** on `IDLE` host toggles — **100% dry `K6` switching**. |
| **Downstream VBUS Mutual Exclusion (`U2`, `U3`, `K1..K3`)** | `CD74HC238M96` 1-of-8 decoder (`Y1..Y3`) → `TBD62003AFWG` 7-ch DMOS driver → `K1..K3` (`COM=DEVx_VBUS`, `NC=KAC_BUS`, `NO=ACTIVE_HOST_5V`) | Physically impossible for `> 1` device to connect to `ACTIVE_HOST_5V` across all **128/128** GPIO states + Hi-Z reset. |
| **Cross-Domain GPIO Protection (`R23..R33`, `D11`)** | `5× 330 Ω` Basic series resistors on Nano `D2..D5, D10`; `3× 5.1k/10k` `5V→3.3V` dividers (`<= 3.30 V` @ 5.25 V); `B5819W` (`D11`) + `10k` to `3V3` (`R6`) on `MUX_OE_N` | Limits cross-domain clamp current to `< 0.5 mA`; keeps all `TS3USB3000` control pins strictly within `0..VCC (3.3 V)` and fails safe to Hi-Z on reset/power-off. |
| **True 0.0V Unplug Bleed (`K4`, `R9`)** | `K4` switches `KAC_BUS` between `KAC_5V` (`NC`) and `R9` (`100 Ω 0.5W` 1206 to `GND`, `NO`) | Forces `KAC_BUS < 0.5 V` in **23.1 ms** (`0.000000 V` at 250 ms) so idle phones see a true physical cable detach; `K4` stays on bleed throughout `SETTLE_VBUS` to prevent K4-vs-K1..3 race. |
| **Galvanically Isolated 12V ACC (`K5`, `J6`, `H4`)** | Dedicated bottom-right 4-layer copper keepout (`ACC_12V_ISOLATION_KEEPOUT`), `2.8 mm` 1 oz traces, `KF129-5.08-3P` (`1.45 mm` drill), NPTH mounting hole `H4` | `ACC_COM`/`NO`/`NC` touch ONLY `K5` contacts & `J6`; **minimum 4-layer clearance = `2.70 mm`** (`>= 2.5 mm` everywhere across tracks, pads, vias, and filled GND zones; `3.41 mm` to `H4`). |
| **DTR Auto-Reset Blocker (`J7`, `C9`)** | 2-pin header `J7` + `10 µF 25V` ceramic `C9` on `NANO_RST` | `J7 CLOSED` (normal run): `min(RST) = 4.950 V` when host opens serial port (zero unintended resets). `J7 OPEN`: `min(RST) = 0.025 V` for `avrdude` flashing. |
| **5× Flow-Through USB ESD (`U7..U11`)** | `USBLC6-2SC6` on `CMU`, `MINI`, `DEV0`, `DEV1`, `DEV2`, each clamped to its own local VBUS | Zero sneaky `BOARD_5V` back-feed onto unpowered ports. |
| **Dual-Source Power + PTC (`J5`, `F1`, `D1`, `D2`, `C10`)** | 5V/3A USB-C `J5` (`5.1k` `CC1/CC2`) → `3A` PTC `F1` → low-Vf **`SS54` Basic Schottky-OR** (`D1`/`D2`, `C22452`) + `1.5 mm` 1 oz `B.Cu` `NANO_5V` trunk → `470 µF` SMD `C10` | Clears Hongfa `HF3FF` actual **`3.80 V` max pick-up spec** (`15.5 mm` body height) across every physical regime: **`4.149 V`** (4.75 V 4-relay `SETTLE_VBUS`), **`4.246 V`** (5.0 V + 1 A KAC 3-relay steady-state, clearing warm-coil drift), **`3.955 V`** (4.75 V + 1 A KAC 3-relay), flyback clamped at `5.36 V`. |

---

## Turnkey Ordering Guide on JLCPCB (Zero Soldering)

JLCPCB does not support unauthenticated share-cart links, so upload these **3 pre-generated, verified files** directly at **[https://cart.jlcpcb.com/quote](https://cart.jlcpcb.com/quote)**:

1. **Gerber ZIP:** `fab/jlcpcb-gerbers.zip`
2. **PCBA BOM:** `fab/bom-jlcpcb-pcba.csv` (39 grouped lines, 91 assembled parts, 100% live-stock LCSC codes)
3. **PCBA CPL:** `fab/cpl-jlcpcb-pcba.csv` (91 top-side placements: 77 SMD + 14 THT soldered-pad bounding-box centroids, with JLCPCB tape-and-reel rotation offsets applied)

### Exact JLCPCB Order Settings
- **Base Material:** FR-4, **4 Layers**, Dimensions auto-detected: **99.6 × 89.6 mm** (`< 100 × 90 mm` promo tier)
- **PCB Qty:** **5** (minimum; assemble **2** boards, keep 3 spare bare PCBs)
- **Layer Stackup:** **`JLC04161H-7628`** (mandatory for 90 Ω USB 2.0 impedance: `0.2104 mm` prepreg, `er = 4.4–4.6`)
- **PCB Thickness:** `1.6 mm` | **Outer Copper:** `1 oz` | **Inner Copper:** `0.5 oz`
- **Surface Finish:** **`ENIG-RoHS`** (recommended for flat `0.50 mm` UQFN-10 `TS3USB3000RSER` & USB-C pads; `LeadFree HASL` saves `~$17`)
- **PCB Assembly:** **ON** → **PCBA Type: Economic** (no POFV needed — zero via-in-SMD-pad!), **Assembly Side: Top Side**, **PCBA Qty: 2**
  - Upload `fab/bom-jlcpcb-pcba.csv` + `fab/cpl-jlcpcb-pcba.csv`
  - Confirm **THT assembly** is checked for the 5 THT SKUs (`K1..K6`, `J2..J4`, `J6`, `J7/J8`, `J10/J11`)
  - **30-Second Visual Sanity Check in JLCPCB 3D Placement Preview (Required Before Checkout):** Verify Pin 1 dot alignment on `U2`, `U3`, `U4`, `U5`, `U6`, `U13` (`UQFN-10`), `U7..U11` (`SOT-23-6`), `U12` (`SOT-23-3`); cathode bar on `D1`/`D2` (`SS54`), `D11` (`B5819W`), `D3..D10` (`LED_0805`), and `C10`; horizontal lead alignment on `SW1..SW3` (`TS-1187A`); and front-edge alignment of `J1`/`J5`/`J9` (USB-C), `J2..J4` (USB-A flush at top edge), and `J6` (screw openings facing right). Rotate any part in JLCPCB's preview UI if a reel orientation changed.

### Itemized Live JLCPCB Cost Estimate (2 Assembled Turnkey Boards + 3 Spare PCBs)

| Line Item | Qty | Est. Cost (USD) |
|---|---:|---:|
| 5× 4-Layer 99.6×89.6 mm PCBs (`JLC04161H-7628`, ENIG) | 5 pcs | ~$24.00 *(~$7 with HASL)* |
| Economic Top-Side PCBA Setup + Stencil | 1 | ~$9.50 |
| Extended Component Loading Fees (8 SMD + 5 THT Extended SKUs × $3) | 13 SKUs | $39.00 |
| THT Hand-Soldering Assembly (14 THT parts × 2 boards) | 2 boards | ~$6.00 |
| Components (`27` unique SKUs, `91` parts/board @ **~$17.07/board**) | 2 boards | ~$34.14 |
| **Estimated Subtotal (before shipping)** | **2 turnkey boards** | **~$112.64** *(~$95 with HASL)* |

### What You Plug In When Boards Arrive (Zero Soldering!)
1. **Your TZT Arduino Nano 3.0** → press straight into `J10`/`J11` with the **USB-mini connector facing the LEFT edge** (matching the `<-USB  NANO v3  ICSP->` silkscreen and USB-mini box).
2. **1× standard 2.54 mm jumper shunt** on `J7` (`RUN`): leave **OFF** while flashing firmware, then push **ON** for daily operation. *(Leave `J8` `STBY` **OPEN** when the Nano is plugged into Mac mini USB; only close `J8` for standalone button-only use without a host PC.)*
3. **Recommended Power Supply & Power-On Sequence:** Plug a dedicated **`5.0–5.2 V / 3 A` USB-C power adapter** into **`J5` (`5V PWR`)** for full keep-alive charging and maximum warm-coil relay voltage margin (plug `J5` in before or alongside the Nano USB cable).

---

## Rev 2.0 Pin Map & Serial Protocol (`115200 8N1`)

| Nano Pin | Socket Pin | Net (Nano → Board → 3.3V) | Hardware Function | Fail-Safe Pull |
|---|---|---|---|---|
| `D2` | `J10.5` | `USB_SEL0_NANO` → `R23 (330 Ω)` → `USB_SEL0` → `R28/R29` → `USB_SEL0_3V3` | `U2.1 (A0)` + `U6.9/U13.9 (SEL)` | `10k` PD (`R3`) |
| `D3` | `J10.6` | `USB_SEL1_NANO` → `R24 (330 Ω)` → `USB_SEL1` → `R30/R31` → `USB_SEL1_3V3` | `U2.2 (A1)` + `U5.9 (SEL)` | `10k` PD (`R4`) |
| `D4` | `J10.7` | `USB_EN_NANO` → `R25 (330 Ω)` → `USB_EN` | `U2.6 (E3)` (gates VBUS relays `K1..K3`) | `10k` PD (`R5`) |
| `D5` | `J10.8` | `MUX_OE_N_NANO` → `R26 (330 Ω)` → `D11` → `MUX_OE_N_3V3` | `U4/U5/U6/U13 Pin 6 (~OE)` (active-LOW) | `10k` PU to `3V3` (`R6`) |
| `D6` | `J10.9` | `KAC_BLEED` | `U3.5 -> K4` (`1` = 100 Ω bleed to 0.0 V) | `10k` PD (`R7`) |
| `D7` | `J10.10` | `ACC_CTL` | `U3.4 -> K5` (`1` = 12V ACC ON) | `10k` PD (`R8`) |
| `D8` | `J10.11` | `BTN_USB` | `SW1` (active-LOW, `INPUT_PULLUP` + `100nF C7`) | Internal PU |
| `D9` | `J10.12` | `BTN_ACC` | `SW2` (active-LOW, `INPUT_PULLUP` + `100nF C8`) | Internal PU |
| `D10` | `J10.13` | `HOST_SEL_NANO` → `R27 (330 Ω)` → `HOST_SEL` → `R32/R33` → `HOST_SEL_3V3` | `U4.9 (SEL)` + `U3.6 -> K6` (`0`=CMU, `1`=MINI) | `10k` PD (`R17`) |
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
3. **Exhaustive 128-State Dual-Host Netlist Safety Proof (`verify_netlist.py`):** `128/128` GPIO combinations + Hi-Z power-on reset proven through `R23..R33`, `D11`, `U2`, `U3`, `K1..K6`, and all 4 `TS3USB3000RSER` (`U4/U5/U6/U13`) — zero dual-host shorts, zero VBUS collisions, zero D+/D- swaps, 100% Data↔VBUS↔Host lockstep.
4. **PCB 90-Ω Diff-Pair, Zero Via-in-Pad, Ampacity, 4-Layer Isolation & JLCPCB BOM↔CPL Audit (`verify_pcb_geometry.py`):**
   - Board size: `99.60 × 89.60 mm`; USB-A `J2..J4` flush/proud at top edge (`F.Fab y_min = -0.09 mm`)
   - **Zero via-in-SMD-pad** across all `210` vias & `283` SMD pads (`min ring-to-pad = 0.175 mm`) and **zero drill/slot overlap** across all `341` holes & oval shield slots (`min same-net wall = 0.441 mm`, `min diff-net wall = 0.680 mm`)
   - Reference planes: `0` traces on `In1.Cu`; `2.21 mm` min `In2.Cu` clearance to all `B.Cu` USB hops (`>= 2.0 mm`)
   - All 8 USB pairs (`CMU`, `MINI`, `HOST`, `M01`, `M12`, `DEV0`, `DEV1`, `DEV2`): `W = 0.24 mm`, `S_med = 0.140 mm` → `Zdiff = 91.2 Ω (er=4.4) / 89.4 Ω (er=4.6)`, **max skew = `0.050 mm`**, `maxGap <= 1.69 mm`, all 6 routed pairs `>= 70.1%` coupled (`M01 = 93.3%`, `HOST = 78.9%`)
   - All 10 high-current VBUS/KAC/HOST/NANO_5V trunks on 1 oz `F.Cu`/`B.Cu` (`2.0–2.2 mm`; `1.5 mm` `NANO_5V`); 12V ACC `2.8 mm`
   - True 4-layer 12V ACC galvanic isolation: **`2.70 mm` min overall** (`tracks=3.77 mm, pads=3.23 mm, vias=4.56 mm, filled zones=2.70 mm, H4 NPTH=3.41 mm`)
   - JLCPCB Turnkey PCBA BOM↔CPL: **100% 1:1 match across all 91 top-side parts**, with all **14 THT soldered-pad bounding-box centroids verified (`max err = 0.0000 mm`)**
5. **ngspice Analog Simulations (`verify/sim/*.cir`):**
   - DTR Reset Blocker: `J7 CLOSED min(RST) = 4.950 V`, `J7 OPEN min(RST) = 0.025 V`
   - `SS54` + `HF3FF` Inrush (`63 Ω` min, `Ron = 3.25 Ω` max, vs actual `3.80 V` max pick-up spec): `4.75 V` 4-relay `SETTLE_VBUS` = **`4.149 V`**, `5.0 V + 1 A KAC` 3-relay = **`4.246 V`**, `4.75 V + 1 A KAC` 3-relay = **`3.955 V`**, flyback = `5.36 V`
   - VBUS 0.0V Bleed: `< 0.5 V` in `23.1 ms`, `V(250 ms) = 0.000000 V`, `R9` peak `0.249 W (< 0.5 W)`
   - 3-Stage `TS3USB3000RSER` + 2× `USBLC6-2SC6` AC S21: `DC = -1.09 dB`, `240 MHz = -1.55 dB` (`0.47 dB` AC rolloff), `480 MHz = -2.72 dB`, **absolute `-3 dB` BW = `528.8 MHz`**
6. **Firmware Verification:** Host C++17 ASan/UBSan state-machine unit tests **PASS** (including `20 ms` `K1..K3` release guard before `K6` flips, `25 ms` `SETTLE_HOST` guard, and break-before-make `RESET`) + `arduino-cli` `.hex` builds for both `atmega328old` and `atmega328`.
7. **Host CLI Unit Tests (`tests/test_bench_mux.py`):** **10/10 PASS** (dry-run default, `host`, atomic `usb --host`, `--wait` convergence checks for both channel & host, CH340 PING discovery).

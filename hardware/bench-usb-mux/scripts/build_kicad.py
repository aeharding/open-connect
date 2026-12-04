#!/usr/bin/env python3
"""
Reproducible KiCad 10 Schematic + 4-Layer PCB + Turnkey JLCPCB PCBA Generator for:
Open Connect Bench USB 2.0 High-Speed Matrix & Isolated 12V ACC Controller (Rev 2.0)

Architecture (100% JLCPCB Full-Turnkey SMD + THT PCBA — Zero Soldering Required):
- Plug-in TZT Arduino Nano 3.0 (ATmega328P / CH340, 5V) via 2x soldered 1x15 2.54mm female headers (J10, J11)
- Dual-Host Passive 2x3 USB 2.0 High-Speed Matrix (ZERO hub silicon -> Mazda FlexConnect CarPlay native!):
  * Upstream Hosts: J1 (Mazda CMU Port 1, USB-C) & J9 (PC Wired USB Host, USB-C)
  * Power Input:    J5 (5V / 3A Keep-Alive Charge & Board Power, USB-C)
    (All 3 USB-C ports share 1x HRO TYPE-C-31-M-12 C165948 5A SMD SKU + 5.1k CC1/CC2 pull-downs)
  * Downstream Devices: J2 (DEV0 iPhone SE), J3 (DEV1 Pixel 7a), J4 (DEV2 USB Flash)
    (3x Molex 67643-2910 C564920 1.5A Horizontal THT USB-A)
  * 3-Stage Ultra-Low-Cap Passive Data Path (4x TI TS3USB3000RSER, C882807 — 1 single Extended SKU!):
    - U4  (HOST_MUX): TS3USB3000RSER (UQFN-10 0.5mm pitch, ~3.9 Ohm, 1.4-1.6 pF, 6.1 GHz) switches CMU <-> PC
    - U5  (GRP_MUX):  TS3USB3000RSER switches HOST -> M01 (OFF/DEV0) or M12 (DEV1/DEV2) via USB_SEL1_3V3
    - U6  (DEV0_MUX): TS3USB3000RSER switches M01 -> NC (00=OFF) or DEV0 (01) via USB_SEL0_3V3
    - U13 (D12_MUX):  TS3USB3000RSER switches M12 -> DEV1 (10) or DEV2 (11) via USB_SEL0_3V3
    - Powered by Basic 3.3V LDO U12 (XC6206P332MR-G, C5446) with Basic 5V->3.3V dividers & B5819W blocking diode
    - Total cascaded path: ~11.7 Ohm Ron, ~4.5 pF switch cap (~9.5 pF incl. 2x USBLC6) -> ~450-500 MHz -3dB BW!
- Hardware-Enforced Mutual Exclusion & Exact Data/VBUS Lockstep:
  * 5x 330R Basic series protection resistors (R23..R27) prevent cross-domain Nano->BOARD_5V clamp current
  * CD74HC238M96 (U2, C68225) active-high 1-of-4 decoder sharing USB_SEL[1:0] with U5/U6/U13
  * TBD62003AFWG (U3, C114084) 7-ch DMOS relay driver (Ch1..Ch6 drive K1..K6, built-in clamps)
  * 6x Hongfa HF3FF/005-1ZTF (K1..K6, C2764967, 5V 10A SPDT, 70 Ohm coil, 3.80V max pick-up):
    - K6: HOST_SEL   (COM=ACTIVE_HOST_5V, NC=CMU_5V, NO=PC_5V — CMU_5V/PC_5V short physically impossible!)
    - K1..K3: DEV0..2 VBUS (COM=DEVx_VBUS, NC=KAC_BUS, NO=ACTIVE_HOST_5V)
    - K4: KAC_MASTER (COM=KAC_BUS, NC=KAC_5V, NO=R9 100R 0.5W bleed to GND for true 0.0V unplug)
    - K5: ACC_12V    (100% galvanically isolated 12V COM/NO/NC -> J6 3-pin 5.08mm KF129 terminal)
- 5x USBLC6-2SC6 flow-through USB 2.0 ESD protection arrays (U7 CMU, U11 PC, U8..U10 DEV0..2)
- 3A 1812 PTC (F1) + low-Vf SS54 Basic Schottky-OR (D1, D2 C22452) + 470uF 16V SMD bulk cap (C10)
- 3x JLCPCB Basic SMD tactile pushbuttons (SW1=USB, SW3=HOST, SW2=ACC) + 8x Basic 0805 status LEDs
- DTR auto-reset blocker jumper (J7 + 10uF C9) & standalone-only jumper (J8)
- JLCPCB 4-layer JLC04161H-7628 stackup (99.6 x 89.6 mm), 90-ohm diff pairs (W=0.24mm / S=0.14mm, >=75% coupled),
  unbroken In1.Cu GND, >= 2.2mm In2.Cu guard halos under the 3 tiny B.Cu hops, 1oz outer high-current trunks
  (including >=1.5mm B.Cu NANO_5V), zero via-in-SMD-pad, and >= 2.5mm true 4-layer 12V ACC galvanic isolation moat.
"""

from __future__ import annotations

import heapq
import math
import os
import re
import subprocess
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KICAD_SHARED = Path.home() / "Applications/KiCad/KiCad.app/Contents/SharedSupport"
KICAD_CLI = Path(
    os.environ.get("KICAD_CLI", str(Path.home() / "Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"))
)

BOARD_W = 99.6
BOARD_H = 89.6
CORNER_R = 2.5

# 12V ACC 4-layer galvanic isolation keepout rectangle (bottom-right quadrant: x >= 68.2, y >= 58.2)
ISO_X_MIN = 68.2
ISO_Y_MIN = 58.2


def stable_uuid(seed: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"open-connect/bench-usb-mux/v2/{seed}"))


# =============================================================================
# KiCad S-expression Helpers
# =============================================================================


def extract_symbol_block(lib_path: Path, sym_name: str) -> str:
    text = lib_path.read_text()
    marker = f'\t(symbol "{sym_name}"'
    idx = text.find(marker)
    if idx < 0:
        raise KeyError(f"Symbol {sym_name!r} not found in {lib_path}")
    depth = 0
    end = idx
    for i in range(idx, len(text)):
        c = text[i]
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                end = i + 1
                break
    return text[idx:end]


def resolve_symbol(lib_name: str, sym_name: str) -> str:
    """Load symbol from official KiCad lib or local bench-usb-mux.kicad_sym,
    flattening (extends ...) inheritance so embedded lib_symbols is self-contained."""
    if lib_name == "bench-usb-mux":
        lib_path = ROOT / "bench-usb-mux.kicad_sym"
    else:
        lib_path = KICAD_SHARED / "symbols" / f"{lib_name}.kicad_sym"
    block = extract_symbol_block(lib_path, sym_name)
    full_name = f"{lib_name}:{sym_name}"

    m_ext = re.search(r'\(extends "([^"]+)"\)', block)
    if m_ext:
        parent_name = m_ext.group(1)
        parent_block = extract_symbol_block(lib_path, parent_name)
        sub_blocks = []
        sub_pat = re.compile(rf'\(symbol "{re.escape(parent_name)}_(\d+_\d+)"')
        for m in sub_pat.finditer(parent_block):
            s_idx = m.start()
            depth = 0
            e_idx = s_idx
            for i in range(s_idx, len(parent_block)):
                if parent_block[i] == "(":
                    depth += 1
                elif parent_block[i] == ")":
                    depth -= 1
                    if depth == 0:
                        e_idx = i + 1
                        break
            sub = parent_block[s_idx:e_idx].replace(
                f'(symbol "{parent_name}_', f'(symbol "{sym_name}_', 1
            )
            sub_blocks.append("\t\t" + sub)
        extras = []
        for tag in ("pin_numbers", "pin_names"):
            m_tag = re.search(rf"\({tag}\b", parent_block)
            if m_tag and f"({tag}" not in block:
                s_idx = m_tag.start()
                depth = 0
                e_idx = s_idx
                for i in range(s_idx, len(parent_block)):
                    if parent_block[i] == "(":
                        depth += 1
                    elif parent_block[i] == ")":
                        depth -= 1
                        if depth == 0:
                            e_idx = i + 1
                            break
                extras.append("\t\t" + parent_block[s_idx:e_idx])
        block = re.sub(r'\s*\(extends "[^"]+"\)', "", block)
        insert_at = block.rfind(")")
        block = (
            block[:insert_at]
            + ("\n" + "\n".join(extras) if extras else "")
            + "\n"
            + "\n".join(sub_blocks)
            + "\n\t)"
        )

    block = block.replace(f'(symbol "{sym_name}"', f'(symbol "{full_name}"', 1)
    return block


def parse_symbol_pins(sym_block: str) -> dict[str, tuple[float, float, int]]:
    pins: dict[str, tuple[float, float, int]] = {}
    pat = re.compile(
        r'\(pin \S+ \S+\s+\(at ([-\d.]+) ([-\d.]+) (\d+)\).*?\(number "([^"]*)"', re.S
    )
    for x, y, ang, num in pat.findall(sym_block):
        pins[num] = (float(x), float(y), int(ang))
    return pins


def sch_pin_world(
    cx: float, cy: float, sym_ang: int, px: float, py: float
) -> tuple[float, float]:
    rad = math.radians(sym_ang)
    rx = px * math.cos(rad) - py * math.sin(rad)
    ry = px * math.sin(rad) + py * math.cos(rad)
    return (round(cx + rx, 4), round(cy - ry, 4))


# =============================================================================
# Circuit Specification (Single Source of Truth for Schematic + PCB + JLCPCB BOM/CPL)
# =============================================================================


@dataclass
class Part:
    ref: str
    value: str
    lib_id: str
    footprint: str
    pins: dict[str, str]
    sch_x: float
    sch_y: float
    sch_ang: int = 0
    pcb_x: float = 0.0
    pcb_y: float = 0.0
    pcb_ang: float = 0.0
    mpn: str = ""
    lcsc: str = ""
    digikey: str = ""
    jlc_type: str = "Extended"  # "Basic" or "Extended"
    jlc_mount: str = "SMD"      # "SMD" or "THT"
    jlc_rot_offset: float = 0.0 # Degrees added to KiCad pcb_ang for JLCPCB CPL
    desc: str = ""
    in_bom: bool = True
    on_board: bool = True


def build_parts() -> list[Part]:
    """Define every Rev 2.0 component with live-verified JLCPCB PCBA SKUs, footprints, and pinouts."""
    parts: list[Part] = []

    # ---- 1. Plug-In Arduino Nano 3.0 Socket: 2x Separate 1x15 2.54mm Female Headers (J10, J11) ----
    # Exact 0.000mm pin geometry match to official Module:Arduino_Nano at (42.5, 62.5) rot=270:
    #   J10 (Nano pins 1..15):  origin (42.50, 62.50), rot=270 -> Pin 1 (TX) right @ 42.50, Pin 15 (D12) left @ 6.94 (USB end!)
    #   J11 (Nano pins 16..30): origin (6.94, 77.74), rot=90   -> Pin 1 (D13) left @ 6.94 (USB end!), Pin 15 (VIN) right @ 42.50
    # Nano USB-mini hangs cleanly to x=0.34mm on the LEFT edge right below J1/J9/J5!
    parts.append(
        Part(
            ref="J10",
            value="NANO_HDR_1_15",
            lib_id="Connector_Generic:Conn_01x15",
            footprint="Connector_PinSocket_2.54mm:PinSocket_1x15_P2.54mm_Vertical",
            pins={
                "1": "NC",           # Nano Pin 1  (D1/TX)
                "2": "NC",           # Nano Pin 2  (D0/RX)
                "3": "NANO_RST",     # Nano Pin 3  (~RESET)
                "4": "GND",           # Nano Pin 4  (GND)
                "5": "USB_SEL0_NANO", # Nano Pin 5  (D2 -> R23 330R -> USB_SEL0)
                "6": "USB_SEL1_NANO", # Nano Pin 6  (D3 -> R24 330R -> USB_SEL1)
                "7": "USB_EN_NANO",   # Nano Pin 7  (D4 -> R25 330R -> USB_EN)
                "8": "MUX_OE_N_NANO", # Nano Pin 8  (D5 -> R26 330R -> D11 -> MUX_OE_N_3V3)
                "9": "KAC_BLEED",     # Nano Pin 9  (D6 -> U3.5 DMOS 100k input)
                "10": "ACC_CTL",      # Nano Pin 10 (D7 -> U3.4 DMOS 100k input)
                "11": "BTN_USB",      # Nano Pin 11 (D8)
                "12": "BTN_ACC",      # Nano Pin 12 (D9)
                "13": "HOST_SEL_NANO",# Nano Pin 13 (D10 -> R27 330R -> HOST_SEL)
                "14": "LED_KAC_DRV",  # Nano Pin 14 (D11)
                "15": "LED_STAT_DRV", # Nano Pin 15 (D12)
            },
            sch_x=50.8,
            sch_y=205.74,
            pcb_x=42.50,
            pcb_y=62.50,
            pcb_ang=270.0,
            mpn="KH-2.54FH-1X15P-H8.5",
            lcsc="C2932676",
            digikey="S7048-ND",
            jlc_type="Extended",
            jlc_mount="THT",
            jlc_rot_offset=90.0,
            desc="1x15 2.54mm Female Header (Arduino Nano Pins 1-15)",
        )
    )
    parts.append(
        Part(
            ref="J11",
            value="NANO_HDR_16_30",
            lib_id="Connector_Generic:Conn_01x15",
            footprint="Connector_PinSocket_2.54mm:PinSocket_1x15_P2.54mm_Vertical",
            pins={
                "1": "NC",           # Nano Pin 16 (D13)
                "2": "NC",           # Nano Pin 17 (3V3)
                "3": "NC",           # Nano Pin 18 (AREF)
                "4": "BTN_HOST",     # Nano Pin 19 (A0: Manual Host Toggle CMU<->PC)
                "5": "NC",           # Nano Pin 20 (A1)
                "6": "NC",           # Nano Pin 21 (A2)
                "7": "NC",           # Nano Pin 22 (A3)
                "8": "NC",           # Nano Pin 23 (A4)
                "9": "NC",           # Nano Pin 24 (A5)
                "10": "NC",          # Nano Pin 25 (A6)
                "11": "NC",          # Nano Pin 26 (A7)
                "12": "NANO_5V",     # Nano Pin 27 (+5V)
                "13": "NANO_RST",    # Nano Pin 28 (~RESET)
                "14": "GND",         # Nano Pin 29 (GND)
                "15": "NC",          # Nano Pin 30 (VIN)
            },
            sch_x=96.52,
            sch_y=205.74,
            pcb_x=6.94,
            pcb_y=77.74,
            pcb_ang=90.0,
            mpn="KH-2.54FH-1X15P-H8.5",
            lcsc="C2932676",
            digikey="S7048-ND",
            jlc_type="Extended",
            jlc_mount="THT",
            jlc_rot_offset=90.0,
            desc="1x15 2.54mm Female Header (Arduino Nano Pins 16-30)",
        )
    )

    # ---- 2. Hardware Mutual Exclusion Decoder (U2) & 7-Ch DMOS Relay Driver (U3) ----
    parts.append(
        Part(
            ref="U2",
            value="CD74HC238M96",
            lib_id="74xx:74HC238",
            footprint="Package_SO:SOIC-16_3.9x9.9mm_P1.27mm",
            pins={
                "1": "USB_SEL0",
                "2": "USB_SEL1",
                "3": "GND",
                "4": "GND",
                "5": "GND",
                "6": "USB_EN",
                "7": "NC",
                "8": "GND",
                "9": "NC",
                "10": "NC",
                "11": "NC",
                "12": "DEC_Y3",      # Y3 -> DEV2 (SEL=11)
                "13": "DEC_Y2",      # Y2 -> DEV1 (SEL=10)
                "14": "DEC_Y1",      # Y1 -> DEV0 (SEL=01)
                "15": "NC",          # Y0 (SEL=00 = ALL OFF)
                "16": "BOARD_5V",
            },
            sch_x=223.52,
            sch_y=198.12,
            pcb_x=52.5,
            pcb_y=67.0,
            pcb_ang=0.0,
            mpn="CD74HC238M96",
            lcsc="C68225",
            digikey="296-24353-1-ND",
            jlc_type="Extended",
            jlc_mount="SMD",
            jlc_rot_offset=270.0,
            desc="Active-high 3-to-8 decoder SOIC-16 3.9mm (hardware mutual exclusion)",
        )
    )

    parts.append(
        Part(
            ref="U3",
            value="TBD62003AFWG",
            lib_id="Transistor_Array:ULN2003A",
            footprint="Package_SO:SOIC-16_3.9x9.9mm_P1.27mm",
            pins={
                "1": "DEC_Y1",       # I1 -> K1 (DEV0 VBUS)
                "2": "DEC_Y2",       # I2 -> K2 (DEV1 VBUS)
                "3": "DEC_Y3",       # I3 -> K3 (DEV2 VBUS)
                "4": "ACC_CTL",      # I4 -> K5 (12V ACC)
                "5": "KAC_BLEED",    # I5 -> K4 (KAC_MASTER bleed)
                "6": "HOST_SEL",     # I6 -> K6 (HOST_SEL: 0=CMU_5V, 1=PC_5V)
                "7": "GND",          # unused Ch7 tied low
                "8": "GND",
                "9": "BOARD_5V",     # COM internal flyback clamp diodes
                "10": "NC",          # O7
                "11": "K6_COIL_N",   # O6 -> K6 coil-
                "12": "K4_COIL_N",   # O5 -> K4 coil-
                "13": "K5_COIL_N",   # O4 -> K5 coil-
                "14": "K3_COIL_N",   # O3 -> K3 coil-
                "15": "K2_COIL_N",   # O2 -> K2 coil-
                "16": "K1_COIL_N",   # O1 -> K1 coil-
            },
            sch_x=304.8,
            sch_y=198.12,
            pcb_x=63.0,
            pcb_y=67.0,
            pcb_ang=0.0,
            mpn="TBD62003AFWG",
            lcsc="C114084",
            digikey="TBD62003AFWGELCT-ND",
            jlc_type="Extended",
            jlc_mount="SMD",
            jlc_rot_offset=270.0,
            desc="7-ch 50V 500mA DMOS relay driver SOIC-16 3.9mm narrow (Ron=2.0 Ohm typ / 3.25 Ohm max)",
        )
    )

    # ---- 3. 3-Stage Ultra-Low-Cap Passive USB 2.0 HS Matrix (4x TI TS3USB3000RSER, C882807 — 1 single Extended SKU!) ----
    # Verified against TI SCDS337F (1.4-1.6pF Con, ~3.9 Ohm Ron flat 0-3.6V, 6.1 GHz BW, 0.50mm pitch UQFN-10):
    #   Pin 1=USB+(SEL=0 -> Pin 8), 2=USB-(SEL=0 -> Pin 7), 3=MHL+(SEL=1 -> Pin 8), 4=MHL-(SEL=1 -> Pin 7)
    #   Pin 5=GND, 6=~OE(active LOW), 7=D-, 8=D+, 9=SEL, 10=VCC(3V3)
    ts3_specs = [
        (
            "U4",
            {
                "1": "CMU_DM", "2": "CMU_DP",       # SEL=0: Mazda CMU Port 1
                "3": "PC_DM", "4": "PC_DP",     # SEL=1: PC Wired Host
                "5": "GND", "6": "MUX_OE_N_3V3",
                "7": "HOST_DP", "8": "HOST_DM",
                "9": "HOST_SEL_3V3", "10": "3V3",
            },
            177.8, 76.2, 22.3, 22.0, 0.0,
            "TI 6.1GHz 1.5pF USB 2.0 HS SPDT Switch UQFN-10 (Host Mux CMU/PC)",
        ),
        (
            "U5",
            {
                "1": "M01_DM", "2": "M01_DP",       # SEL1=0: OFF/DEV0 group
                "3": "M12_DM", "4": "M12_DP",       # SEL1=1: DEV1/DEV2 group
                "5": "GND", "6": "MUX_OE_N_3V3",
                "7": "HOST_DP", "8": "HOST_DM",
                "9": "USB_SEL1_3V3", "10": "3V3",
            },
            228.6, 76.2, 43.5, 29.0, 270.0,
            "TI 6.1GHz 1.5pF USB 2.0 HS SPDT Switch UQFN-10 (Device Group Mux M01/M12)",
        ),
        (
            "U6",
            {
                "1": "NC", "2": "NC",               # SEL0=0: 00 = ALL OFF
                "3": "DEV0_DM", "4": "DEV0_DP",     # SEL0=1: 01 = DEV0 (iPhone SE)
                "5": "GND", "6": "MUX_OE_N_3V3",
                "7": "M01_DP", "8": "M01_DM",
                "9": "USB_SEL0_3V3", "10": "3V3",
            },
            284.48, 53.34, 31.0, 23.5, 270.0,
            "TI 6.1GHz 1.5pF USB 2.0 HS SPDT Switch UQFN-10 (DEV0 / OFF Leaf Mux)",
        ),
        (
            "U13",
            {
                "1": "DEV1_DM", "2": "DEV1_DP",     # SEL0=0: 10 = DEV1 (Pixel 7a)
                "3": "DEV2_DM", "4": "DEV2_DP",     # SEL0=1: 11 = DEV2 (USB Flash)
                "5": "GND", "6": "MUX_OE_N_3V3",
                "7": "M12_DP", "8": "M12_DM",
                "9": "USB_SEL0_3V3", "10": "3V3",
            },
            284.48, 101.6, 56.0, 23.5, 270.0,
            "TI 6.1GHz 1.5pF USB 2.0 HS SPDT Switch UQFN-10 (DEV1 / DEV2 Leaf Mux)",
        ),
    ]
    for ref, pins, sx, sy, px, py, pang, desc in ts3_specs:
        parts.append(
            Part(
                ref=ref,
                value="TS3USB3000RSER",
                lib_id="bench-usb-mux:TS3USB3000",
                footprint="Package_DFN_QFN:Texas_UQFN-10_1.5x2mm_P0.5mm",
                pins=pins,
                sch_x=sx,
                sch_y=sy,
                pcb_x=px,
                pcb_y=py,
                pcb_ang=pang,
                mpn="TS3USB3000RSER",
                lcsc="C882807",
                digikey="296-39511-1-ND",
                jlc_type="Extended",
                jlc_mount="SMD",
                jlc_rot_offset=270.0,
                desc=desc,
            )
        )

    # U12: Basic 3.3V 200mA LDO (XC6206P332MR-G, SOT-23-3, C5446 Basic!) powering U4/U5/U6/U13 (~0.2mA total)
    # Note: SOT-23-3 (3-pin) uses 180 deg JLCPCB CPL offset (verified via cplfix/JLCKicadTools; confirm in JLCPCB 3D preview).
    parts.append(
        Part(
            ref="U12",
            value="XC6206P332MR",
            lib_id="bench-usb-mux:XC6206P332MR",
            footprint="Package_TO_SOT_SMD:SOT-23",
            pins={
                "1": "GND",
                "2": "3V3",
                "3": "BOARD_5V",
            },
            sch_x=228.6,
            sch_y=124.46,
            pcb_x=67.8,
            pcb_y=30.2,
            pcb_ang=0.0,
            mpn="XC6206P332MR-G",
            lcsc="C5446",
            digikey="XC6206P332MR-G",
            jlc_type="Basic",
            jlc_mount="SMD",
            jlc_rot_offset=180.0,
            desc="3.3V 200mA LDO Regulator SOT-23-3 (Powers 4x TS3USB3000RSER)",
        )
    )

    # ---- 4. 5x Flow-Through USB 2.0 ESD Arrays (USBLC6-2SC6, C7519, SOT-23-6 -> 270 deg JLCPCB CPL offset!) ----
    # U7 (CMU Port 1) & U11 (PC Host): rot=180, DM top & DP bottom flow LEFT->RIGHT straight into U4!
    parts.append(
        Part(
            ref="U7",
            value="USBLC6-2SC6",
            lib_id="Power_Protection:USBLC6-2SC6",
            footprint="Package_TO_SOT_SMD:SOT-23-6",
            pins={"1": "CMU_DP", "2": "GND", "3": "CMU_DM", "4": "CMU_DM", "5": "CMU_5V", "6": "CMU_DP"},
            sch_x=114.3,
            sch_y=55.88,
            pcb_x=14.0,
            pcb_y=14.5,
            pcb_ang=180.0,
            mpn="USBLC6-2SC6",
            lcsc="C7519",
            digikey="497-5235-1-ND",
            jlc_type="Extended",
            jlc_mount="SMD",
            jlc_rot_offset=270.0,
            desc="USB 2.0 ESD protection SOT-23-6 (CMU Port 1 Upstream)",
        )
    )
    parts.append(
        Part(
            ref="U11",
            value="USBLC6-2SC6",
            lib_id="Power_Protection:USBLC6-2SC6",
            footprint="Package_TO_SOT_SMD:SOT-23-6",
            pins={"1": "PC_DP", "2": "GND", "3": "PC_DM", "4": "PC_DM", "5": "PC_5V", "6": "PC_DP"},
            sch_x=114.3,
            sch_y=101.6,
            pcb_x=14.0,
            pcb_y=29.5,
            pcb_ang=180.0,
            mpn="USBLC6-2SC6",
            lcsc="C7519",
            digikey="497-5235-1-ND",
            jlc_type="Extended",
            jlc_mount="SMD",
            jlc_rot_offset=270.0,
            desc="USB 2.0 ESD protection SOT-23-6 (PC Host Upstream)",
        )
    )

    for idx, (ref, dp, dm, vbus, sx, sy, px) in enumerate(
        [
            ("U8", "DEV0_DP", "DEV0_DM", "DEV0_VBUS", 355.6, 48.26, 31.0),
            ("U9", "DEV1_DP", "DEV1_DM", "DEV1_VBUS", 355.6, 86.36, 56.0),
            ("U10", "DEV2_DP", "DEV2_DM", "DEV2_VBUS", 355.6, 124.46, 80.0),
        ]
    ):
        parts.append(
            Part(
                ref=ref,
                value="USBLC6-2SC6",
                lib_id="Power_Protection:USBLC6-2SC6",
                footprint="Package_TO_SOT_SMD:SOT-23-6",
                pins={"1": dp, "2": "GND", "3": dm, "4": dm, "5": vbus, "6": dp},
                sch_x=sx,
                sch_y=sy,
                pcb_x=px,
                pcb_y=17.85,
                pcb_ang=90.0,
                mpn="USBLC6-2SC6",
                lcsc="C7519",
                digikey="497-5235-1-ND",
                jlc_type="Extended",
                jlc_mount="SMD",
                jlc_rot_offset=270.0,
                desc=f"USB 2.0 ESD protection SOT-23-6 (DEV{idx})",
            )
        )

    # ---- 5. Connectors ----
    # 3x Unified SMD 16-Pin USB-C 5A Receptacles (HRO TYPE-C-31-M-12, C165948) on LEFT edge (x=0, rot=270)!
    # J1 (CMU Port 1 @ y=15.0), J9 (PC Host @ y=30.0), J5 (KAC 5V 3A Power @ y=45.0)
    def usbc_pins(vbus: str, cc1: str, cc2: str, dp: str = "NC", dm: str = "NC") -> dict[str, str]:
        return {
            "A1": "GND", "B1": "GND", "A12": "GND", "B12": "GND", "SH": "GND",
            "A4": vbus, "B4": vbus, "A9": vbus, "B9": vbus,
            "A5": cc1, "B5": cc2,
            "A6": dp, "B6": dp,
            "A7": dm, "B7": dm,
            "A8": "NC", "B8": "NC",
        }

    parts.append(
        Part(
            ref="J1",
            value="USB_C_CMU",
            lib_id="Connector:USB_C_Receptacle_USB2.0_16P",
            footprint="bench-usb-mux:USB_C_Receptacle_HRO_TYPE-C-31-M-12",
            pins=usbc_pins("CMU_5V", "CMU_CC1", "CMU_CC2", "CMU_DP", "CMU_DM"),
            sch_x=48.26,
            sch_y=55.88,
            pcb_x=3.85,
            pcb_y=15.0,
            pcb_ang=270.0,
            mpn="TYPE-C-31-M-12",
            lcsc="C165948",
            digikey="N/A (JLCPCB C165948)",
            jlc_type="Extended",
            jlc_mount="SMD",
            jlc_rot_offset=0.0,
            desc="HRO USB-C 16-pin 5A USB 2.0 Receptacle (Mazda CMU Port 1 Upstream)",
        )
    )
    parts.append(
        Part(
            ref="J9",
            value="USB_C_PC",
            lib_id="Connector:USB_C_Receptacle_USB2.0_16P",
            footprint="bench-usb-mux:USB_C_Receptacle_HRO_TYPE-C-31-M-12",
            pins=usbc_pins("PC_5V", "PC_CC1", "PC_CC2", "PC_DP", "PC_DM"),
            sch_x=48.26,
            sch_y=101.6,
            pcb_x=3.85,
            pcb_y=30.0,
            pcb_ang=270.0,
            mpn="TYPE-C-31-M-12",
            lcsc="C165948",
            digikey="N/A (JLCPCB C165948)",
            jlc_type="Extended",
            jlc_mount="SMD",
            jlc_rot_offset=0.0,
            desc="HRO USB-C 16-pin 5A USB 2.0 Receptacle (PC Wired Host Upstream)",
        )
    )
    parts.append(
        Part(
            ref="J5",
            value="USB_C_KAC_5V",
            lib_id="Connector:USB_C_Receptacle_USB2.0_16P",
            footprint="bench-usb-mux:USB_C_Receptacle_HRO_TYPE-C-31-M-12",
            pins=usbc_pins("KAC_5V_RAW", "KAC_CC1", "KAC_CC2"),
            sch_x=48.26,
            sch_y=325.12,
            pcb_x=3.85,
            pcb_y=44.0,
            pcb_ang=270.0,
            mpn="TYPE-C-31-M-12",
            lcsc="C165948",
            digikey="N/A (JLCPCB C165948)",
            jlc_type="Extended",
            jlc_mount="SMD",
            jlc_rot_offset=0.0,
            desc="HRO USB-C 16-pin 5A Receptacle (Keep-Alive Charge 5V/3A Input)",
        )
    )

    # J2, J3, J4: 3x Molex 67643-2910 (C564920, 1.5A Horizontal THT USB-A) flush at TOP edge (pcb_y=12.90 -> front flange -0.09mm proud!)
    for idx, (ref, name, dp, dm, vbus, sy, px) in enumerate(
        [
            ("J2", "USB_A_DEV0", "DEV0_DP", "DEV0_DM", "DEV0_VBUS", 48.26, 34.5),
            ("J3", "USB_A_DEV1", "DEV1_DP", "DEV1_DM", "DEV1_VBUS", 86.36, 59.5),
            ("J4", "USB_A_DEV2", "DEV2_DP", "DEV2_DM", "DEV2_VBUS", 124.46, 83.5),
        ]
    ):
        parts.append(
            Part(
                ref=ref,
                value=name,
                lib_id="Connector:USB_A",
                footprint="bench-usb-mux:USB_A_Molex_67643_Horizontal",
                pins={"1": vbus, "2": dm, "3": dp, "4": "GND", "SH": "GND"},
                sch_x=429.26,
                sch_y=sy,
                pcb_x=px,
                pcb_y=12.9,
                pcb_ang=180.0,
                mpn="67643-2910",
                lcsc="C564920",
                digikey="WM17116-ND",
                jlc_type="Extended",
                jlc_mount="THT",
                desc=f"Molex 67643-2910 USB-A Female Horizontal THT 1.5A (DEV{idx})",
            )
        )

    # J6: Isolated 12V ACC 3-pin 5.08mm Screw Terminal (KF129-5.08-3P, C475093, exact 1.45mm drill footprint!)
    parts.append(
        Part(
            ref="J6",
            value="ACC_12V_TERM",
            lib_id="Connector:Screw_Terminal_01x03",
            footprint="bench-usb-mux:TerminalBlock_KF129-5.08-3P",
            pins={"1": "ACC_COM", "2": "ACC_NO", "3": "ACC_NC"},
            sch_x=533.4,
            sch_y=360.68,
            pcb_x=93.6,
            pcb_y=77.5,
            pcb_ang=90.0,
            mpn="KF129-5.08-3P",
            lcsc="C475093",
            digikey="277-1248-ND",
            jlc_type="Extended",
            jlc_mount="THT",
            desc="3-Pin 5.08mm Screw Terminal KF129-5.08-3P (Isolated 12V ACC COM/NO/NC)",
        )
    )

    # J7 (RUN/FLASH DTR Blocker) & J8 (STANDALONE Power Jumper) — 2-pin 2.54mm male headers (C124375)
    parts.append(
        Part(
            ref="J7",
            value="RUN_FLASH_DTR",
            lib_id="Connector_Generic:Conn_01x02",
            footprint="Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical",
            pins={"1": "NANO_RST", "2": "DTR_CAP_NODE"},
            sch_x=147.32,
            sch_y=167.64,
            pcb_x=15.5,
            pcb_y=84.2,
            pcb_ang=90.0,
            mpn="B-2100S02P-A110",
            lcsc="C124375",
            digikey="S1011EC-02-ND",
            jlc_type="Extended",
            jlc_mount="THT",
            jlc_rot_offset=90.0,
            desc="2-pin 2.54mm male header: CLOSED=RUN (block macOS DTR reset), OPEN=FLASH",
        )
    )
    parts.append(
        Part(
            ref="J8",
            value="STANDALONE_PWR",
            lib_id="Connector_Generic:Conn_01x02",
            footprint="Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical",
            pins={"1": "NANO_5V", "2": "BOARD_5V"},
            sch_x=193.04,
            sch_y=302.26,
            pcb_x=24.2,
            pcb_y=84.2,
            pcb_ang=90.0,
            mpn="B-2100S02P-A110",
            lcsc="C124375",
            digikey="S1011EC-02-ND",
            jlc_type="Extended",
            jlc_mount="THT",
            jlc_rot_offset=90.0,
            desc="2-pin 2.54mm male header: CLOSED ONLY for host-unplugged standalone pushbutton use",
        )
    )

    # ---- 6. 6x Hongfa HF3FF/005-1ZTF 5V 10A SPDT Relays (C2764967, 70 Ohm coil, 19x15.5mm) ----
    # KiCad official Relay:JQC-3FF-005-1Z + Relay_SPDT_Hongfa_JQC-3FF_0XX-1Z:
    #   Pin 11=COM, 12=NC, 14=NO, A1=COIL+(BOARD_5V), A2=COIL-(driver sink)
    # At rot=270: A1=(x0, y0), A2=(x0-12, y0), 11=(x0-6, y0-2), 12=(x0, y0+12.2), 14=(x0-12, y0+12.2)
    # Body at rot=270: x in [x0-13.6, x0+1.6], y in [y0-3.5, y0+15.5]
    # 5 relays in a single row at y0=38.5 (K6, K1, K2, K3, K4) spaced 16.6mm apart -> >= 0.3mm clear silk!
    for ref, com, no, nc, coil_n, sx, sy, px, py, desc in [
        (
            "K6", "ACTIVE_HOST_5V", "PC_5V", "CMU_5V", "K6_COIL_N",
            447.04, 172.72, 30.8, 38.5, "Hongfa 5V 10A SPDT Relay (HOST_SEL: NC=CMU_5V, NO=PC_5V)",
        ),
        (
            "K1", "DEV0_VBUS", "ACTIVE_HOST_5V", "KAC_BUS", "K1_COIL_N",
            447.04, 210.82, 47.4, 38.5, "Hongfa 5V 10A SPDT Relay (DEV0 VBUS: NC=KAC, NO=HOST)",
        ),
        (
            "K2", "DEV1_VBUS", "ACTIVE_HOST_5V", "KAC_BUS", "K2_COIL_N",
            447.04, 248.92, 64.0, 38.5, "Hongfa 5V 10A SPDT Relay (DEV1 VBUS: NC=KAC, NO=HOST)",
        ),
        (
            "K3", "DEV2_VBUS", "ACTIVE_HOST_5V", "KAC_BUS", "K3_COIL_N",
            447.04, 287.02, 80.6, 38.5, "Hongfa 5V 10A SPDT Relay (DEV2 VBUS: NC=KAC, NO=HOST)",
        ),
        (
            "K4", "KAC_BUS", "KAC_BLEED_NODE", "KAC_5V", "K4_COIL_N",
            447.04, 325.12, 97.2, 38.5, "Hongfa 5V 10A SPDT Relay (KAC_MASTER: NC=KAC_5V, NO=100R bleed)",
        ),
        (
            "K5", "ACC_COM", "ACC_NO", "ACC_NC", "K5_COIL_N",
            447.04, 363.22, 84.3, 64.8, "Hongfa 5V 10A SPDT Relay (Galvanically Isolated 12V ACC)",
        ),
    ]:
        parts.append(
            Part(
                ref=ref,
                value="HF3FF/005-1ZTF",
                lib_id="Relay:JQC-3FF-005-1Z",
                footprint="Relay_THT:Relay_SPDT_Hongfa_JQC-3FF_0XX-1Z",
                pins={"11": com, "12": nc, "14": no, "A1": "BOARD_5V", "A2": coil_n},
                sch_x=sx,
                sch_y=sy,
                pcb_x=px,
                pcb_y=py,
                pcb_ang=270.0,
                mpn="HF3FF/005-1ZTF",
                lcsc="C2764967",
                digikey="Z1011-ND",
                jlc_type="Extended",
                jlc_mount="THT",
                desc=desc,
            )
        )

    # ---- 7. 3x JLCPCB Basic SMD Tactile Pushbuttons (TS-1187A-B-A-B, C318884) ----
    # Diagonal pin wiring (Pin 1=BTN, Pin 4=GND, Pins 2/3=NC) is invariant to 0/180 deg orientation
    # (non-square 5.20 x 3.70 mm pad pitch — NOT 90/270 deg invariant; verify horizontal lead alignment in JLCPCB 3D preview).
    for ref, val, net, sx, sy, px, desc in [
        ("SW1", "BTN_USB", "BTN_USB", 147.32, 200.66, 42.0, "SMD Tactile Pushbutton 5.1x5.1mm (Manual USB Channel Cycle)"),
        ("SW3", "BTN_HOST", "BTN_HOST", 147.32, 223.52, 52.0, "SMD Tactile Pushbutton 5.1x5.1mm (Manual Host Toggle CMU/PC)"),
        ("SW2", "BTN_ACC", "BTN_ACC", 147.32, 246.38, 62.0, "SMD Tactile Pushbutton 5.1x5.1mm (Manual 12V ACC Toggle)"),
    ]:
        parts.append(
            Part(
                ref=ref,
                value=val,
                lib_id="Switch:SW_Push_Dual",
                footprint="bench-usb-mux:SW_Push_SPST_SMD_TS-1187A_5.1x5.1mm",
                pins={"1": net, "2": "NC", "3": "NC", "4": "GND"},
                sch_x=sx,
                sch_y=sy,
                pcb_x=px,
                pcb_y=84.0,
                pcb_ang=0.0,
                mpn="TS-1187A-B-A-B",
                lcsc="C318884",
                digikey="SW400-ND",
                jlc_type="Basic",
                jlc_mount="SMD",
                jlc_rot_offset=0.0,
                desc=desc,
            )
        )

    # ---- 8. Power Protection & Dual-Source Schottky-OR ----
    parts.append(
        Part(
            ref="F1",
            value="3A_PTC",
            lib_id="Device:Polyfuse",
            footprint="Fuse:Fuse_1812_4532Metric",
            pins={"1": "KAC_5V_RAW", "2": "KAC_5V"},
            sch_x=114.3,
            sch_y=320.04,
            sch_ang=90,
            pcb_x=13.0,
            pcb_y=44.0,
            pcb_ang=0.0,
            mpn="BSMD1812-300-16V",
            lcsc="C883162",
            digikey="118-MF-MSMF300/6X-2CT-ND",
            jlc_type="Extended",
            jlc_mount="SMD",
            desc="3A Hold / 6A Trip 1812 Resettable PTC Polyfuse (KAC_5V)",
        )
    )
    parts.append(
        Part(
            ref="D1",
            value="SS54",
            lib_id="Device:D_Schottky",
            footprint="Diode_SMD:D_SMA",
            pins={"1": "BOARD_5V", "2": "KAC_5V"},
            sch_x=154.94,
            sch_y=325.12,
            sch_ang=180,
            pcb_x=14.6,
            pcb_y=53.2,
            pcb_ang=90.0,
            mpn="SS54",
            lcsc="C22452",
            digikey="SS54A-TPMSCT-ND",
            jlc_type="Basic",
            jlc_mount="SMD",
            desc="Low-Vf Schottky Diode 5A 40V SMA (KAC_5V -> BOARD_5V OR, Vf~0.31V @ 300mA)",
        )
    )
    parts.append(
        Part(
            ref="D2",
            value="SS54",
            lib_id="Device:D_Schottky",
            footprint="Diode_SMD:D_SMA",
            pins={"1": "BOARD_5V", "2": "NANO_5V"},
            sch_x=154.94,
            sch_y=302.26,
            sch_ang=180,
            pcb_x=11.0,
            pcb_y=53.2,
            pcb_ang=90.0,
            mpn="SS54",
            lcsc="C22452",
            digikey="SS54A-TPMSCT-ND",
            jlc_type="Basic",
            jlc_mount="SMD",
            desc="Low-Vf Schottky Diode 5A 40V SMA (NANO_5V -> BOARD_5V OR, Vf~0.31V @ 300mA)",
        )
    )
    # D11: B5819W SOD-123 Basic Schottky blocking diode for open-drain 5V->3.3V MUX_OE_N level shift
    #   Cathode (1) = MUX_OE_N_DRV (via R26 330R from Nano D5), Anode (2) = MUX_OE_N_3V3 (R6 10k pull-up to 3V3)
    #   When D5=Hi-Z or HIGH(5V): D11 reverse-biased -> 3.30V (zero leakage into 3V3, switches Hi-Z).
    #   When D5=LOW(0V): Vf~0.20V + 0.10V(R26) = ~0.30V << 0.60V VIL of TS3USB3000!
    parts.append(
        Part(
            ref="D11",
            value="B5819W",
            lib_id="Device:D_Schottky",
            footprint="Diode_SMD:D_SOD-123",
            pins={"1": "MUX_OE_N_DRV", "2": "MUX_OE_N_3V3"},
            sch_x=327.66,
            sch_y=124.46,
            sch_ang=0,
            pcb_x=90.2,
            pcb_y=30.2,
            pcb_ang=90.0,
            mpn="B5819W",
            lcsc="C8598",
            digikey="B5819W-FDICT-ND",
            jlc_type="Basic",
            jlc_mount="SMD",
            desc="Schottky Blocking Diode 1A 40V SOD-123 Basic (5V->3.3V MUX_OE_N Level Shift)",
        )
    )

    # ---- 9. Resistors (All 0603 Basic + 1x 100R 0.5W 1206 Extended) ----
    # 6x 5.1k CC pull-downs (2 each for J1 CMU, J9 PC, J5 KAC) — placed cleanly clear of USB-C VBUS vias!
    cc_res = [
        ("R1", "CMU_CC1", 81.28, 68.58, 13.4, 9.6, 0.0, "5.1k 0603 (J1 CMU CC1)"),
        ("R2", "CMU_CC2", 96.52, 68.58, 13.4, 19.6, 0.0, "5.1k 0603 (J1 CMU CC2)"),
        ("R19", "PC_CC1", 81.28, 114.3, 13.4, 24.4, 0.0, "5.1k 0603 (J9 PC CC1)"),
        ("R20", "PC_CC2", 96.52, 114.3, 17.6, 32.8, 0.0, "5.1k 0603 (J9 PC CC2)"),
        ("R21", "KAC_CC1", 81.28, 345.44, 5.8, 37.6, 0.0, "5.1k 0603 (J5 KAC 5V CC1)"),
        ("R22", "KAC_CC2", 96.52, 345.44, 9.8, 37.6, 0.0, "5.1k 0603 (J5 KAC 5V CC2)"),
    ]
    for ref, net, sx, sy, px, py, pang, desc in cc_res:
        parts.append(
            Part(
                ref=ref, value="5.1k", lib_id="Device:R",
                footprint="Resistor_SMD:R_0603_1608Metric",
                pins={"1": net, "2": "GND"},
                sch_x=sx, sch_y=sy, pcb_x=px, pcb_y=py, pcb_ang=pang,
                mpn="0603WAF5101T5E", lcsc="C23186", digikey="311-5.10KHRCT-ND",
                jlc_type="Basic", jlc_mount="SMD", desc=desc,
            )
        )

    # 7x Fail-safe 10k GPIO pull-downs / 3.3V pull-up (R6 pulls MUX_OE_N_3V3 to 3V3 -> safe Hi-Z!)
    failsafe_res = [
        ("R3", "USB_SEL0", "GND", 203.2, 248.92, 48.0, 76.2, 270.0, "10k pull-down USB_SEL0"),
        ("R4", "USB_SEL1", "GND", 220.98, 248.92, 50.2, 76.2, 270.0, "10k pull-down USB_SEL1"),
        ("R5", "USB_EN", "GND", 238.76, 248.92, 52.4, 76.2, 270.0, "10k pull-down USB_EN (safe OFF)"),
        ("R6", "3V3", "MUX_OE_N_3V3", 347.98, 124.46, 93.0, 30.2, 90.0, "10k 3.3V pull-up MUX_OE_N_3V3 (safe Hi-Z)"),
        ("R7", "KAC_BLEED", "GND", 274.32, 248.92, 56.8, 76.2, 270.0, "10k pull-down KAC_BLEED (safe KAC ON)"),
        ("R8", "ACC_CTL", "GND", 292.1, 248.92, 59.0, 76.2, 270.0, "10k pull-down ACC_CTL (safe ACC OFF)"),
        ("R17", "HOST_SEL", "GND", 309.88, 248.92, 61.2, 76.2, 270.0, "10k pull-down HOST_SEL (safe CMU default)"),
    ]
    for ref, p1, p2, sx, sy, px, py, pang, desc in failsafe_res:
        parts.append(
            Part(
                ref=ref, value="10k", lib_id="Device:R",
                footprint="Resistor_SMD:R_0603_1608Metric",
                pins={"1": p1, "2": p2},
                sch_x=sx, sch_y=sy, pcb_x=px, pcb_y=py, pcb_ang=pang,
                mpn="0603WAF1002T5E", lcsc="C25804", digikey="311-10.0KHRCT-ND",
                jlc_type="Basic", jlc_mount="SMD", desc=desc,
            )
        )

    # 5x 330 Ohm 0603 Basic (C23138) cross-domain series protection resistors on Nano D2/D3/D4/D5/D10
    # Limits clamp current to < 0.5mA if NANO_5V exceeds BOARD_5V (or during unpowered hot-plug)
    series_prot = [
        ("R23", "USB_SEL0_NANO", "USB_SEL0", 147.32, 182.88, 45.9, 62.55, "330R series protection D2 -> USB_SEL0"),
        ("R24", "USB_SEL1_NANO", "USB_SEL1", 172.72, 182.88, 45.9, 64.40, "330R series protection D3 -> USB_SEL1"),
        ("R26", "MUX_OE_N_NANO", "MUX_OE_N_DRV", 223.52, 182.88, 45.9, 66.50, "330R series protection D5 -> MUX_OE_N_DRV"),
        ("R25", "USB_EN_NANO", "USB_EN", 198.12, 182.88, 45.9, 68.90, "330R series protection D4 -> USB_EN"),
        ("R27", "HOST_SEL_NANO", "HOST_SEL", 248.92, 182.88, 45.9, 71.00, "330R series protection D10 -> HOST_SEL"),
    ]
    for ref, p1, p2, sx, sy, px, py, desc in series_prot:
        parts.append(
            Part(
                ref=ref, value="330R", lib_id="Device:R",
                footprint="Resistor_SMD:R_0603_1608Metric",
                pins={"1": p1, "2": p2},
                sch_x=sx, sch_y=sy, sch_ang=90, pcb_x=px, pcb_y=py, pcb_ang=0.0,
                mpn="0603WAF3300T5E", lcsc="C23138", digikey="311-330HRCT-ND",
                jlc_type="Basic", jlc_mount="SMD", desc=desc,
            )
        )

    # 3x 5V -> 3.3V Resistive Level-Shift Dividers (5.1k Basic C23186 + 10k Basic C25804) for TS3USB3000 SEL inputs:
    # At 4.8V-5.25V Nano HIGH: 3.01V-3.30V <= 3.3V VCC (>> 1.3V VIH); at LOW/reset: 0.00V (<< 0.6V VIL)
    div_specs = [
        ("R28", "5.1k", "0603WAF5101T5E", "C23186", "311-5.10KHRCT-ND", "USB_SEL0", "USB_SEL0_3V3", 373.38, 124.46, 74.5, 30.2, "5.1k 5V->3.3V divider top (USB_SEL0_3V3)"),
        ("R29", "10k",  "0603WAF1002T5E", "C25804", "311-10.0KHRCT-ND", "USB_SEL0_3V3", "GND",      388.62, 124.46, 77.0, 30.2, "10k 5V->3.3V divider bot (USB_SEL0_3V3)"),
        ("R30", "5.1k", "0603WAF5101T5E", "C23186", "311-5.10KHRCT-ND", "USB_SEL1", "USB_SEL1_3V3", 403.86, 124.46, 79.5, 30.2, "5.1k 5V->3.3V divider top (USB_SEL1_3V3)"),
        ("R31", "10k",  "0603WAF1002T5E", "C25804", "311-10.0KHRCT-ND", "USB_SEL1_3V3", "GND",      419.10, 124.46, 82.0, 30.2, "10k 5V->3.3V divider bot (USB_SEL1_3V3)"),
        ("R32", "5.1k", "0603WAF5101T5E", "C23186", "311-5.10KHRCT-ND", "HOST_SEL", "HOST_SEL_3V3", 434.34, 124.46, 84.5, 30.2, "5.1k 5V->3.3V divider top (HOST_SEL_3V3)"),
        ("R33", "10k",  "0603WAF1002T5E", "C25804", "311-10.0KHRCT-ND", "HOST_SEL_3V3", "GND",      449.58, 124.46, 87.0, 30.2, "10k 5V->3.3V divider bot (HOST_SEL_3V3)"),
    ]
    for ref, val, mpn, lcsc, dk, p1, p2, sx, sy, px, py, desc in div_specs:
        parts.append(
            Part(
                ref=ref, value=val, lib_id="Device:R",
                footprint="Resistor_SMD:R_0603_1608Metric",
                pins={"1": p1, "2": p2},
                sch_x=sx, sch_y=sy, pcb_x=px, pcb_y=py, pcb_ang=90.0,
                mpn=mpn, lcsc=lcsc, digikey=dk,
                jlc_type="Basic", jlc_mount="SMD", desc=desc,
            )
        )

    # R9: 100 Ohm 1% 0.5W (500mW) 1206 VBUS bleed resistor (C859152, 22,198 in stock at JLCPCB!)
    parts.append(
        Part(
            ref="R9", value="100R_0.5W", lib_id="Device:R",
            footprint="Resistor_SMD:R_1206_3216Metric",
            pins={"1": "KAC_BLEED_NODE", "2": "GND"},
            sch_x=533.4, sch_y=325.12, pcb_x=86.2, pcb_y=56.0, pcb_ang=0.0,
            mpn="RC1206FR-7W100RL", lcsc="C859152", digikey="311-100FRCT-ND",
            jlc_type="Extended", jlc_mount="SMD",
            desc="100 Ohm 1% 0.5W 1206 Resistor (KAC_BUS 0.0V unplug bleed)",
        )
    )

    # ---- 10. 8x JLCPCB Basic 0805 Status LEDs + 1k Basic 0603 Resistors ----
    # Ordered cleanly left-to-right on PCB: PC (25.0) | D0 (40.0) | D1 (52.0) | D2 (64.0) | ACC (75.5) | KAC (95.8)
    leds_spec = [
        ("D3", "LED_GRN_PWR", "R10", "BOARD_5V", "GND", 266.7, 304.8, 10.4, 84.2,
         "KT-0805G", "C2297", "160-1435-1-ND", "Green 0805 Basic LED: 5V Power"),
        ("D10", "LED_YEL_PC", "R18", "BOARD_5V", "K6_COIL_N", 360.68, 241.3, 25.0, 56.6,
         "KT-0805Y", "C2296", "160-1437-1-ND", "Yellow 0805 Basic LED: PC Host Active (OFF=CMU)"),
        ("D4", "LED_GRN_DEV0", "R11", "BOARD_5V", "K1_COIL_N", 360.68, 172.72, 40.0, 56.6,
         "KT-0805G", "C2297", "160-1435-1-ND", "Green 0805 Basic LED: DEV0 (iPhone SE) Active"),
        ("D5", "LED_WHT_DEV1", "R12", "BOARD_5V", "K2_COIL_N", 360.68, 195.58, 52.0, 56.6,
         "KT-0805W", "C34499", "160-1646-1-ND", "White 0805 Basic LED: DEV1 (Pixel 7a) Active"),
        ("D6", "LED_YEL_DEV2", "R13", "BOARD_5V", "K3_COIL_N", 360.68, 218.44, 64.0, 56.6,
         "KT-0805Y", "C2296", "160-1437-1-ND", "Yellow 0805 Basic LED: DEV2 (USB Flash) Active"),
        ("D7", "LED_RED_ACC", "R14", "BOARD_5V", "K5_COIL_N", 360.68, 264.16, 75.5, 56.0,
         "NCD0805R1", "C84256", "160-1436-1-ND", "Red 0805 Basic LED: 12V ACC Active"),
        ("D8", "LED_GRN_KAC", "R15", "LED_KAC_DRV", "GND", 266.7, 327.66, 95.8, 56.0,
         "KT-0805G", "C2297", "160-1435-1-ND", "Green 0805 Basic LED: Keep-Alive Charge"),
        ("D9", "LED_WHT_STAT", "R16", "LED_STAT_DRV", "GND", 266.7, 350.52, 34.8, 84.2,
         "KT-0805W", "C34499", "160-1646-1-ND", "White 0805 Basic LED: Firmware Heartbeat/Serial"),
    ]
    for d_ref, d_val, r_ref, hi, lo, sx, sy, px, py, d_mpn, d_lcsc, d_dk, desc in leds_spec:
        mid = f"NET_{r_ref}_{d_ref}"
        r_px = px if d_ref == "D3" else px - 3.3
        r_py = py - 2.6 if d_ref == "D3" else py
        parts.append(
            Part(
                ref=r_ref, value="1k", lib_id="Device:R",
                footprint="Resistor_SMD:R_0603_1608Metric",
                pins={"1": hi, "2": mid},
                sch_x=sx, sch_y=sy, sch_ang=90,
                pcb_x=r_px, pcb_y=r_py, pcb_ang=0.0,
                mpn="0603WAF1001T5E", lcsc="C21190", digikey="311-1.00KHRCT-ND",
                jlc_type="Basic", jlc_mount="SMD",
                desc=f"1k 0603 Basic LED resistor ({d_ref})",
            )
        )
        parts.append(
            Part(
                ref=d_ref, value=d_val, lib_id="Device:LED",
                footprint="LED_SMD:LED_0805_2012Metric",
                pins={"2": mid, "1": lo},
                sch_x=sx + 20.32, sch_y=sy, sch_ang=180,
                pcb_x=px, pcb_y=py, pcb_ang=180.0,
                mpn=d_mpn, lcsc=d_lcsc, digikey=d_dk,
                jlc_type="Basic", jlc_mount="SMD",
                desc=desc,
            )
        )

    # ---- 11. Capacitors (All 100nF/10uF Basic + 1x 470uF 16V SMD Electrolytic Extended) ----
    # Every IC decoupling cap is placed <= 2.5 mm from its IC VCC pin!
    caps_100n = [
        ("C1",  "3V3",      "GND", 177.8,  104.14, 22.3, 19.0, 0.0,   "100nF decoupling U4 (TS3USB3000 HOST)"),
        ("C2",  "3V3",      "GND", 228.6,  104.14, 46.8, 29.0, 90.0,  "100nF decoupling U5 (TS3USB3000 GRP)"),
        ("C13", "3V3",      "GND", 312.42, 53.34,  34.2, 23.5, 90.0,  "100nF decoupling U6 (TS3USB3000 DEV0)"),
        ("C14", "3V3",      "GND", 312.42, 101.6,  59.2, 24.6, 90.0,  "100nF decoupling U13 (TS3USB3000 DEV1/2)"),
        ("C4",  "BOARD_5V", "GND", 223.52, 231.14, 55.2, 60.5, 0.0,   "100nF decoupling U2 (CD74HC238M96)"),
        ("C5",  "BOARD_5V", "GND", 304.8,  231.14, 65.7, 73.5, 0.0,   "100nF decoupling U3 (TBD62003AFWG)"),
        ("C6",  "KAC_5V",   "GND", 132.08, 345.44, 13.8, 40.2, 180.0, "100nF decoupling KAC_5V"),
        ("C7",  "BTN_USB",  "GND", 170.18, 200.66, 45.8, 76.2, 90.0,  "100nF hardware debounce SW1 (USB)"),
        ("C8",  "BTN_ACC",  "GND", 170.18, 246.38, 63.4, 76.2, 90.0,  "100nF hardware debounce SW2 (ACC)"),
        ("C11", "BTN_HOST", "GND", 170.18, 223.52, 65.6, 76.2, 90.0,  "100nF hardware debounce SW3 (HOST)"),
    ]
    for ref, p1, p2, sx, sy, px, py, pang, desc in caps_100n:
        parts.append(
            Part(
                ref=ref, value="100nF", lib_id="Device:C",
                footprint="Capacitor_SMD:C_0603_1608Metric",
                pins={"1": p1, "2": p2},
                sch_x=sx, sch_y=sy, pcb_x=px, pcb_y=py, pcb_ang=pang,
                mpn="CC0603KRX7R9BB104", lcsc="C14663", digikey="1276-1000-1-ND",
                jlc_type="Basic", jlc_mount="SMD", desc=desc,
            )
        )

    # C3 (10uF 25V 0805 Basic C15850): U12 3.3V LDO input bulk cap (datasheet requires >=1uF on VIN!)
    parts.append(
        Part(
            ref="C3", value="10uF_25V", lib_id="Device:C",
            footprint="Capacitor_SMD:C_0805_2012Metric",
            pins={"1": "BOARD_5V", "2": "GND"},
            sch_x=200.66, sch_y=124.46, pcb_x=71.4, pcb_y=30.2, pcb_ang=90.0,
            mpn="CL21A106KAYNNNE", lcsc="C15850", digikey="1276-2876-1-ND",
            jlc_type="Basic", jlc_mount="SMD",
            desc="10uF 25V X5R 0805 Basic Cap (U12 3.3V LDO Input Filter)",
        )
    )
    # C9 (10uF 25V 0805 Basic C15850): DTR Auto-Reset Blocker Cap
    parts.append(
        Part(
            ref="C9", value="10uF_25V", lib_id="Device:C",
            footprint="Capacitor_SMD:C_0805_2012Metric",
            pins={"1": "DTR_CAP_NODE", "2": "GND"},
            sch_x=170.18, sch_y=167.64, pcb_x=21.2, pcb_y=84.2, pcb_ang=90.0,
            mpn="CL21A106KAYNNNE", lcsc="C15850", digikey="1276-2876-1-ND",
            jlc_type="Basic", jlc_mount="SMD",
            desc="10uF 25V X5R 0805 Basic Cap (DTR Auto-Reset Blocker)",
        )
    )
    # C12 (10uF 25V 0805 Basic C15850): 3.3V LDO output stability cap (XC6206 requires >=1uF ceramic)
    parts.append(
        Part(
            ref="C12", value="10uF_25V", lib_id="Device:C",
            footprint="Capacitor_SMD:C_0805_2012Metric",
            pins={"1": "3V3", "2": "GND"},
            sch_x=256.54, sch_y=124.46, pcb_x=64.4, pcb_y=30.2, pcb_ang=90.0,
            mpn="CL21A106KAYNNNE", lcsc="C15850", digikey="1276-2876-1-ND",
            jlc_type="Basic", jlc_mount="SMD",
            desc="10uF 25V X5R 0805 Basic Cap (U12 3.3V LDO Output Filter)",
        )
    )

    # C10: 470uF 16V SMD Aluminum Electrolytic Bulk Cap (C165531, 2,399 in stock — 100% pick-and-placeable!)
    parts.append(
        Part(
            ref="C10", value="470uF_16V", lib_id="Device:C_Polarized",
            footprint="Capacitor_SMD:CP_Elec_8x10",
            pins={"1": "BOARD_5V", "2": "GND"},
            sch_x=218.44, sch_y=325.12, pcb_x=4.6, pcb_y=55.2, pcb_ang=270.0,
            mpn="MVK 16V470 8*10", lcsc="C165531", digikey="PCE4058CT-ND",
            jlc_type="Extended", jlc_mount="SMD", jlc_rot_offset=0.0,
            desc="470uF 16V SMD Electrolytic D8x10mm (BOARD_5V Bulk Reservoir)",
        )
    )

    # ---- 12. 4x M3 Mounting Holes (H1..H3 GND, H4 NPTH isolated in 12V ACC corner) ----
    for idx, (hx, hy) in enumerate([(4.5, 4.5), (95.1, 4.5), (4.5, 85.1), (95.1, 85.1)], start=1):
        if idx == 4:
            parts.append(
                Part(
                    ref=f"H{idx}", value="M3_ISO", lib_id="Mechanical:MountingHole",
                    footprint="MountingHole:MountingHole_3.2mm_M3",
                    pins={}, sch_x=485.14 + (idx - 1) * 17.78, sch_y=45.72,
                    pcb_x=hx, pcb_y=hy, pcb_ang=0.0,
                    in_bom=False, desc="M3 Mounting Hole (Non-Plated Isolated in 12V ACC Corner)",
                )
            )
        else:
            parts.append(
                Part(
                    ref=f"H{idx}", value="M3_GND", lib_id="Mechanical:MountingHole_Pad",
                    footprint="MountingHole:MountingHole_3.2mm_M3_Pad_Via",
                    pins={"1": "GND"}, sch_x=485.14 + (idx - 1) * 17.78, sch_y=45.72,
                    pcb_x=hx, pcb_y=hy, pcb_ang=0.0,
                    in_bom=False, desc="M3 Mounting Hole (GND)",
                )
            )

    return parts


# =============================================================================
# 1. KiCad 10 Schematic Generator
# =============================================================================


def generate_schematic(parts: list[Part], out_path: Path) -> None:
    needed_libs: dict[str, str] = {}
    for p in parts:
        if p.lib_id not in needed_libs:
            lib, sym = p.lib_id.split(":", 1)
            needed_libs[p.lib_id] = resolve_symbol(lib, sym)
    needed_libs["power:GND"] = resolve_symbol("power", "GND")
    needed_libs["power:PWR_FLAG"] = resolve_symbol("power", "PWR_FLAG")

    pin_maps = {lib_id: parse_symbol_pins(blk) for lib_id, blk in needed_libs.items()}

    lines: list[str] = []
    sheet_uuid = "b2c3d4e5-f6a7-4b8c-9d0e-1f2a3b4c5d6e"
    lines.append("(kicad_sch")
    lines.append("\t(version 20250114)")
    lines.append('\t(generator "eeschema")')
    lines.append('\t(generator_version "10.0")')
    lines.append(f'\t(uuid "{sheet_uuid}")')
    lines.append('\t(paper "A2")')
    lines.append("\t(title_block")
    lines.append('\t\t(title "Open Connect Bench USB 2.0 Matrix & Isolated 12V ACC Controller")')
    lines.append('\t\t(date "2026-12-04")')
    lines.append('\t\t(rev "2.0")')
    lines.append('\t\t(company "Open Connect")')
    lines.append('\t\t(comment 1 "Passive 2x3 USB 2.0 HS Mux (CMU/PC -> DEV0/1/2) - Zero Hub Silicon")')
    lines.append('\t\t(comment 2 "JLCPCB Turnkey PCBA: 4x TS3USB3000RSER + CD74HC238M96 + TBD62003AFWG + 6x HF3FF + SS54")')
    lines.append("\t)")

    lines.append("\t(lib_symbols")
    for lib_id in sorted(needed_libs):
        indented = "\n".join("\t" + l for l in needed_libs[lib_id].splitlines())
        lines.append(indented)
    lines.append("\t)")

    section_titles = [
        (25.4, 17.78, "OPEN CONNECT BENCH USB 2.0 MATRIX & ISOLATED 12V ACC CONTROLLER (REV 2.0 — JLCPCB PCBA)"),
        (25.4, 30.48, "1. DUAL-HOST UPSTREAM (CMU + PC USB-C) & 3-STAGE 6.1GHz USB 2.0 HS MATRIX (4x TS3USB3000RSER)"),
        (477.52, 30.48, "MOUNTING HOLES (H4 NPTH ISO)"),
        (25.4, 152.4, "2. NANO SOCKETS (J10/J11), DTR BLOCKER, 330R PROTECTION & BUTTONS"),
        (195.58, 152.4, "3. MUTUAL EXCLUSION (CD74HC238M96) & DRIVER (TBD62003AFWG)"),
        (421.64, 152.4, "4. 6x HONGFA HF3FF RELAYS (HOST/DEV/KAC/ACC)"),
        (25.4, 281.94, "5. 5V/3A USB-C KAC INPUT (C165948), PTC FUSE, SS54 SCHOTTKY-OR, 470uF SMD & 8x BASIC LEDS"),
    ]
    for tx, ty, txt in section_titles:
        lines.append(f'\t(text "{txt}"')
        lines.append("\t\t(exclude_from_sim no)")
        lines.append(f"\t\t(at {tx} {ty} 0)")
        lines.append("\t\t(effects (font (size 2.54 2.54) (bold yes)) (justify left))")
        lines.append(f'\t\t(uuid "{stable_uuid("txt/" + txt)}")')
        lines.append("\t)")

    pwr_idx = 0

    def emit_power_sym(lib_id: str, val: str, x: float, y: float, ang: int = 0) -> None:
        nonlocal pwr_idx
        pwr_idx += 1
        ref = f"#PWR{pwr_idx:03d}" if "GND" in lib_id else f"#FLG{pwr_idx:03d}"
        suuid = stable_uuid(f"pwr/{ref}/{x}/{y}")
        lines.append("\t(symbol")
        lines.append(f'\t\t(lib_id "{lib_id}")')
        lines.append(f"\t\t(at {x:.4f} {y:.4f} {ang})")
        lines.append("\t\t(unit 1)")
        lines.append("\t\t(exclude_from_sim no)")
        lines.append("\t\t(in_bom yes)")
        lines.append("\t\t(on_board yes)")
        lines.append("\t\t(dnp no)")
        lines.append(f'\t\t(uuid "{suuid}")')
        lines.append(f'\t\t(property "Reference" "{ref}" (at {x:.4f} {y - 2.54:.4f} 0) (effects (font (size 1.27 1.27)) (hide yes)))')
        lines.append(f'\t\t(property "Value" "{val}" (at {x:.4f} {y + 2.54:.4f} 0) (effects (font (size 1.27 1.27))))')
        lines.append(f'\t\t(property "Footprint" "" (at {x:.4f} {y:.4f} 0) (effects (font (size 1.27 1.27)) (hide yes)))')
        lines.append(f'\t\t(property "Datasheet" "" (at {x:.4f} {y:.4f} 0) (effects (font (size 1.27 1.27)) (hide yes)))')
        lines.append(f'\t\t(pin "1" (uuid "{stable_uuid(suuid + "/p1")}"))')
        lines.append("\t\t(instances")
        lines.append('\t\t\t(project "bench-usb-mux"')
        lines.append(f'\t\t\t\t(path "/{sheet_uuid}" (reference "{ref}") (unit 1))')
        lines.append("\t\t\t)")
        lines.append("\t\t)")
        lines.append("\t)")

    def emit_wire(x1: float, y1: float, x2: float, y2: float, seed: str) -> None:
        lines.append(f"\t(wire (pts (xy {x1:.4f} {y1:.4f}) (xy {x2:.4f} {y2:.4f}))")
        lines.append("\t\t(stroke (width 0) (type default))")
        lines.append(f'\t\t(uuid "{stable_uuid("wire/" + seed)}")')
        lines.append("\t)")

    def emit_label(name: str, x: float, y: float, ang: int, seed: str) -> None:
        lines.append(f'\t(global_label "{name}" (shape bidirectional) (at {x:.4f} {y:.4f} {ang})')
        lines.append("\t\t(effects (font (size 1.016 1.016)) (justify left))")
        lines.append(f'\t\t(uuid "{stable_uuid("lbl/" + seed)}")')
        lines.append("\t)")

    def emit_no_connect(x: float, y: float, seed: str) -> None:
        lines.append(f'\t(no_connect (at {x:.4f} {y:.4f}) (uuid "{stable_uuid("nc/" + seed)}"))')

    for p in parts:
        suuid = stable_uuid(f"sym/{p.ref}")
        lines.append("\t(symbol")
        lines.append(f'\t\t(lib_id "{p.lib_id}")')
        lines.append(f"\t\t(at {p.sch_x:.4f} {p.sch_y:.4f} {p.sch_ang})")
        lines.append("\t\t(unit 1)")
        lines.append("\t\t(exclude_from_sim no)")
        lines.append(f'\t\t(in_bom {"yes" if p.in_bom else "no"})')
        lines.append(f'\t\t(on_board {"yes" if p.on_board else "no"})')
        lines.append("\t\t(dnp no)")
        lines.append(f'\t\t(uuid "{suuid}")')
        lines.append(f'\t\t(property "Reference" "{p.ref}" (at {p.sch_x:.4f} {p.sch_y - 3.81:.4f} 0) (effects (font (size 1.27 1.27))))')
        lines.append(f'\t\t(property "Value" "{p.value}" (at {p.sch_x:.4f} {p.sch_y + 3.81:.4f} 0) (effects (font (size 1.27 1.27))))')
        lines.append(f'\t\t(property "Footprint" "{p.footprint}" (at {p.sch_x:.4f} {p.sch_y:.4f} 0) (effects (font (size 1.27 1.27)) (hide yes)))')
        lines.append(f'\t\t(property "Datasheet" "" (at {p.sch_x:.4f} {p.sch_y:.4f} 0) (effects (font (size 1.27 1.27)) (hide yes)))')
        if p.mpn:
            lines.append(f'\t\t(property "MPN" "{p.mpn}" (at {p.sch_x:.4f} {p.sch_y:.4f} 0) (effects (font (size 1.27 1.27)) (hide yes)))')
        if p.lcsc:
            lines.append(f'\t\t(property "LCSC" "{p.lcsc}" (at {p.sch_x:.4f} {p.sch_y:.4f} 0) (effects (font (size 1.27 1.27)) (hide yes)))')
        if p.digikey:
            lines.append(f'\t\t(property "DigiKey" "{p.digikey}" (at {p.sch_x:.4f} {p.sch_y:.4f} 0) (effects (font (size 1.27 1.27)) (hide yes)))')
        for pin_num in sorted(pin_maps[p.lib_id]):
            lines.append(f'\t\t(pin "{pin_num}" (uuid "{stable_uuid(suuid + "/p/" + pin_num)}"))')
        lines.append("\t\t(instances")
        lines.append('\t\t\t(project "bench-usb-mux"')
        lines.append(f'\t\t\t\t(path "/{sheet_uuid}" (reference "{p.ref}") (unit 1))')
        lines.append("\t\t\t)")
        lines.append("\t\t)")
        lines.append("\t)")

        seen_pin_coords: set[tuple[float, float]] = set()
        for pin_num, (px, py, pang) in pin_maps[p.lib_id].items():
            net = p.pins.get(pin_num, "NC")
            wx, wy = sch_pin_world(p.sch_x, p.sch_y, p.sch_ang, px, py)
            if (wx, wy) in seen_pin_coords:
                continue
            seen_pin_coords.add((wx, wy))
            if net == "NC":
                emit_no_connect(wx, wy, f"{p.ref}/{pin_num}")
                continue
            out_ang = (pang + p.sch_ang + 180) % 360
            rad = math.radians(out_ang)
            ex = round(wx + 2.54 * math.cos(rad), 4)
            ey = round(wy - 2.54 * math.sin(rad), 4)
            emit_wire(wx, wy, ex, ey, f"{p.ref}/{pin_num}")
            if net == "GND":
                emit_power_sym("power:GND", "GND", ex, ey, 0)
            else:
                emit_label(net, ex, ey, 0, f"{p.ref}/{pin_num}/{net}")

    # Emit PWR_FLAG on all passive-driven power nets (3V3 is already driven by U12 power_out!)
    for idx, pnet in enumerate(["GND", "BOARD_5V", "CMU_5V", "PC_5V", "DEV0_VBUS", "DEV1_VBUS", "DEV2_VBUS"]):
        fx = 25.4 + idx * 35.56
        fy = 386.08
        emit_power_sym("power:PWR_FLAG", "PWR_FLAG", fx, fy, 0)
        emit_wire(fx, fy, fx + 2.54, fy, f"pwrflag/{pnet}")
        if pnet == "GND":
            emit_power_sym("power:GND", "GND", fx + 2.54, fy, 0)
        else:
            emit_label(pnet, fx + 2.54, fy, 0, f"pwrflag/{pnet}")

    lines.append("\t(sheet_instances")
    lines.append('\t\t(path "/" (page "1"))')
    lines.append("\t)")
    lines.append("\t(embedded_fonts no)")
    lines.append(")")
    out_path.write_text("\n".join(lines) + "\n")


# =============================================================================
# 2. KiCad 10 4-Layer PCB Generator
# =============================================================================


def pcb_transform(cx: float, cy: float, ang_deg: float, lx: float, ly: float) -> tuple[float, float]:
    rad = math.radians(ang_deg)
    c, s = math.cos(rad), math.sin(rad)
    return (round(cx + lx * c + ly * s, 4), round(cy - lx * s + ly * c, 4))


def load_footprint_text(fp_id: str) -> str:
    lib, name = fp_id.split(":", 1)
    if lib == "bench-usb-mux":
        p = ROOT / f"{lib}.pretty" / f"{name}.kicad_mod"
    else:
        p = KICAD_SHARED / "footprints" / f"{lib}.pretty" / f"{name}.kicad_mod"
    if not p.exists():
        raise FileNotFoundError(p)
    return p.read_text()


def inject_footprint_for_part(
    part: Part,
    net_ids: dict[str, int],
    sch_pin_nets: dict[tuple[str, str], str],
) -> tuple[str, list[tuple[str, str, float, float, float, float, str]]]:
    raw = load_footprint_text(part.footprint)
    raw = re.sub(r'^\(footprint "[^"]+"', f'(footprint "{part.footprint}"', raw, count=1)
    raw = re.sub(r"\n\t\(embedded_fonts [a-z]+\)", "", raw)

    fuuid = stable_uuid(f"fp/{part.ref}")
    suuid = stable_uuid(f"sym/{part.ref}")
    at_str = f"\t(at {part.pcb_x:.4f} {part.pcb_y:.4f}" + (
        f" {part.pcb_ang:.1f})" if part.pcb_ang != 0 else ")"
    )
    extra_props = []
    for k, v in [("MPN", part.mpn), ("LCSC", part.lcsc), ("DigiKey", part.digikey)]:
        if v:
            extra_props.append(
                f'\t(property "{k}" "{v}"\n'
                f"\t\t(at 0 0 0)\n"
                f'\t\t(layer "F.Fab")\n'
                f"\t\t(hide yes)\n"
                f'\t\t(uuid "{stable_uuid(f"fpp/{part.ref}/{k}")}")\n'
                f"\t\t(effects (font (size 1 1) (thickness 0.15)))\n"
                f"\t)"
            )
    meta_insert = (
        f'\n\t(uuid "{fuuid}")\n'
        f"{at_str}\n"
        f'\t(path "/{suuid}")\n'
        f'\t(sheetname "Root")\n'
        f'\t(sheetfile "bench-usb-mux.kicad_sch")'
        + ("\n" + "\n".join(extra_props) if extra_props else "")
    )
    raw = re.sub(r'(\(layer "[^"]+"\))', r"\1" + meta_insert, raw, count=1)
    raw = re.sub(r'(\(property "Reference" )"[^"]*"', rf'\1"{part.ref}"', raw, count=1)
    raw = re.sub(r'(\(property "Value" )"[^"]*"', rf'\1"{part.value}"', raw, count=1)

    # Put clean functional legends on F.SilkS; move dense passive/connector auto-refs to F.Fab
    if part.ref.startswith(("U", "R", "C", "D", "H", "F", "J", "SW", "K")):
        raw = re.sub(
            r'(\(property "Reference".*?)\(layer "F\.SilkS"\)',
            r'\1(layer "F.Fab")',
            raw,
            count=1,
            flags=re.S,
        )
    raw = re.sub(
        r'(\(property "Reference".*?)\(size [0-9.]+ [0-9.]+\)',
        r"\1(size 0.8 0.8)",
        raw,
        count=1,
        flags=re.S,
    )

    pads_out: list[tuple[str, str, float, float, float, float, str]] = []

    def replace_pad(block: str) -> str:
        mp = re.search(
            r'\(pad "([^"]*)" (\S+) (\S+)\s+\(at ([-\d.]+) ([-\d.]+)(?: ([-\d.]+))?\)\s+\(size ([-\d.]+) ([-\d.]+)\)',
            block,
        )
        if not mp:
            return block
        pnum, ptype, _shape, lx, ly, pang, sx, sy = mp.groups()
        lx_f, ly_f, sx_f, sy_f = float(lx), float(ly), float(sx), float(sy)
        bx, by = pcb_transform(part.pcb_x, part.pcb_y, part.pcb_ang, lx_f, ly_f)
        tot_ang = (part.pcb_ang + (float(pang) if pang else 0.0)) % 180.0
        bw, bh = (sy_f, sx_f) if (45.0 < tot_ang < 135.0) else (sx_f, sy_f)
        net_name = sch_pin_nets.get((part.ref, pnum), part.pins.get(pnum, ""))
        if net_name == "NC":
            net_name = ""
        route_net = "" if net_name.startswith("unconnected-") else net_name
        pads_out.append((pnum, route_net, bx, by, bw, bh, ptype))

        if part.pcb_ang != 0.0:
            new_pang = (part.pcb_ang + (float(pang) if pang else 0.0)) % 360.0
            block = re.sub(
                r"\(at ([-\d.]+) ([-\d.]+)(?: [-\d.]+)?\)",
                f"(at {lx} {ly} {new_pang:.1f})",
                block,
                count=1,
            )
        if net_name and net_name in net_ids:
            nid = net_ids[net_name]
            ins = f'\n\t\t(net {nid} "{net_name}")'
            idx = block.rfind(")")
            block = block[:idx] + ins + "\n\t)"
        block = re.sub(
            r'\(uuid "[^"]+"\)',
            f'(uuid "{stable_uuid(f"pad/{part.ref}/{pnum}/{lx}/{ly}")}")',
            block,
            count=1,
        )
        return block

    out_chunks: list[str] = []
    i = 0
    while True:
        idx = raw.find("\t(pad ", i)
        if idx < 0:
            out_chunks.append(raw[i:])
            break
        out_chunks.append(raw[i:idx])
        depth = 0
        end = idx
        for j in range(idx, len(raw)):
            if raw[j] == "(":
                depth += 1
            elif raw[j] == ")":
                depth -= 1
                if depth == 0:
                    end = j + 1
                    break
        out_chunks.append(replace_pad(raw[idx:end]))
        i = end

    fp_text = "".join(out_chunks)
    uid_counter = [0]

    def uniq_uid(_m: re.Match[str]) -> str:
        uid_counter[0] += 1
        return f'(uuid "{stable_uuid(f"fpi/{part.ref}/{uid_counter[0]}")}")'

    fp_text = re.sub(r'\(uuid "[^"]+"\)', uniq_uid, fp_text)
    fp_text = re.sub(
        r'(\(layer "[^"]+"\)\n\t)\(uuid "[^"]+"\)',
        rf'\1(uuid "{fuuid}")',
        fp_text,
        count=1,
    )
    indented = "\n".join("\t" + l for l in fp_text.splitlines())
    return indented, pads_out


@dataclass
class Segment:
    x1: float
    y1: float
    x2: float
    y2: float
    width: float
    layer: str
    net: str


@dataclass
class Via:
    x: float
    y: float
    size: float
    drill: float
    net: str


def seg_len(segs: list[Segment]) -> float:
    return sum(math.hypot(s.x2 - s.x1, s.y2 - s.y1) for s in segs)


def add_poly(
    segs: list[Segment], pts: list[tuple[float, float]], width: float, layer: str, net: str
) -> list[Segment]:
    added = []
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        if math.hypot(x2 - x1, y2 - y1) > 1e-4:
            s = Segment(round(x1, 4), round(y1, 4), round(x2, 4), round(y2, 4), width, layer, net)
            segs.append(s)
            added.append(s)
    return added


def route_usb_diff_pairs(
    pad_lookup: dict[tuple[str, str], tuple[float, float]],
) -> tuple[list[Segment], list[Via]]:
    """Hand-crafted, tightly coupled (>=75% coupled!) 90-ohm USB 2.0 HS differential pairs (Rev 2.0):
      Pair 1: CMU_DP/DM   (J1 -> U7 -> U4.2/1)             — 0 vias, 100% F.Cu!
      Pair 2: PC_DP/DM  (J9 -> U11 -> U4.4/3)            — 0 vias, 100% F.Cu!
      Pair 3: HOST_DP/DM  (U4.7/8 -> U5.7/8)               — 1 tiny 3.4mm symmetric 2+2 B.Cu polarity swap
      Pair 4: M01_DP/DM   (U5.2/1 -> U6.7/8)               — 0 vias, 100% F.Cu!
      Pair 5: M12_DP/DM   (U5.4/3 -> U13.7/8)              — 1 tiny 3.5mm symmetric 2+2 B.Cu hop
      Pair 6: DEV0_DP/DM  (U6.4/3 -> U8 -> J2)             — 0 vias, 100% F.Cu!
      Pair 7: DEV1_DP/DM  (U13.2/1 -> U9 -> J3)            — 0 vias, 100% F.Cu!
      Pair 8: DEV2_DP/DM  (U13.4/3 -> U10 -> J4)           — 1 tiny 3.9mm symmetric 2+2 B.Cu hop
    W=0.24mm, S=0.14mm (0.38mm pitch -> ~91.2 / 89.4 Ohm on JLC04161H-7628).
    """
    segs: list[Segment] = []
    vias: list[Via] = []
    W = 0.24

    def P(ref: str, pin: str) -> tuple[float, float]:
        return pad_lookup[(ref, pin)]

    def plen(pts: list[tuple[float, float]]) -> float:
        return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:]))

    def bridge_usbc_reversible(jref: str, dp_net: str, dm_net: str) -> tuple[tuple[float, float], tuple[float, float]]:
        """Zero-via reversible F.Cu fanout joining A6<->B6 (D+) and A7<->B7 (D-) inside TYPE-C-31-M-12 pad field,
        exiting both D- and D+ symmetrically at x=9.00mm (0.00mm raw skew!)."""
        a6, b6 = P(jref, "A6"), P(jref, "B6")
        a7, b7 = P(jref, "A7"), P(jref, "B7")
        add_poly(segs, [a7, (6.80, a7[1]), (6.80, b7[1]), b7, (9.00, b7[1])], 0.15, "F.Cu", dm_net)
        add_poly(segs, [b6, (9.00, b6[1]), (9.00, a6[1]), a6], 0.15, "F.Cu", dp_net)
        return ((9.00, a6[1]), (9.00, b7[1]))

    # ------------------------------------------------------------------
    # Pair 1: CMU_DP / CMU_DM (J1 -> U7 rot=180 -> U4.2/1) — 0 vias!
    # ------------------------------------------------------------------
    j1_dp, j1_dm = bridge_usbc_reversible("J1", "CMU_DP", "CMU_DM")
    u7_4, u7_3, u7_6, u7_1 = P("U7", "4"), P("U7", "3"), P("U7", "6"), P("U7", "1")
    u4_1, u4_2 = P("U4", "1"), P("U4", "2")
    cmu_m = [
        j1_dm, (9.15, 14.31), (10.55, 14.31), (11.15, u7_4[1]), u7_4, u7_3,
        (15.65, u7_3[1]), (16.25, 14.31), (18.69, 14.31), (18.69, 21.31), (20.8, 21.31), u4_1,
    ]
    cmu_p = [
        j1_dp, (9.15, 14.69), (10.55, 14.69), (11.15, u7_6[1]), u7_6, u7_1,
        (15.65, u7_1[1]), (16.25, 14.69), (18.31, 14.69), (18.31, 21.69), (20.8, 21.69), u4_2,
    ]
    sp = add_poly(segs, cmu_p, W, "F.Cu", "CMU_DP")
    sm = add_poly(segs, cmu_m, W, "F.Cu", "CMU_DM")
    print(f"  [diff-pair] CMU_DP/CMU_DM  : lenP={seg_len(sp):.2f}mm lenM={seg_len(sm):.2f}mm skew={abs(seg_len(sp)-seg_len(sm)):.2f}mm (0 vias)")

    # ------------------------------------------------------------------
    # Pair 2: PC_DP / PC_DM (J9 -> U11 rot=180 -> U4.4/3) — 0 vias!
    # ------------------------------------------------------------------
    j9_dp, j9_dm = bridge_usbc_reversible("J9", "PC_DP", "PC_DM")
    u11_4, u11_3, u11_6, u11_1 = P("U11", "4"), P("U11", "3"), P("U11", "6"), P("U11", "1")
    u4_3, u4_4 = P("U4", "3"), P("U4", "4")
    mini_m = [
        j9_dm, (9.15, 29.31), (10.55, 29.31), (11.15, u11_4[1]), u11_4, u11_3,
        (15.65, u11_3[1]), (16.25, 29.31), (18.31, 29.31), (18.31, 22.31), (20.8, 22.31), u4_3,
    ]
    mini_p = [
        j9_dp, (9.15, 29.69), (10.55, 29.69), (11.15, u11_6[1]), u11_6, u11_1,
        (15.65, u11_1[1]), (16.25, 29.69), (18.69, 29.69), (18.69, 22.69), (20.8, 22.69), u4_4,
    ]
    sp = add_poly(segs, mini_p, W, "F.Cu", "PC_DP")
    sm = add_poly(segs, mini_m, W, "F.Cu", "PC_DM")
    print(f"  [diff-pair] PC_DP/PC_DM: lenP={seg_len(sp):.2f}mm lenM={seg_len(sm):.2f}mm skew={abs(seg_len(sp)-seg_len(sm)):.2f}mm (0 vias)")

    # ------------------------------------------------------------------
    # Pair 3: HOST_DP / HOST_DM (U4.7/8 -> tiny 3.4mm symmetric 2+2 B.Cu flip -> U5.7/8)
    # ------------------------------------------------------------------
    u4_7, u4_8 = P("U4", "7"), P("U4", "8")
    u5_7, u5_8 = P("U5", "7"), P("U5", "8")
    hp1, hp2 = (30.2, 32.05), (32.2, 31.05)
    hm1, hm2 = (32.2, 32.05), (34.2, 32.05)
    for vx, vy, net in [
        (hp1[0], hp1[1], "HOST_DP"), (hp2[0], hp2[1], "HOST_DP"),
        (hm1[0], hm1[1], "HOST_DM"), (hm2[0], hm2[1], "HOST_DM"),
        # Dedicated GND return vias adjacent to HOST transition vias
        (31.2, 30.10, "GND"), (33.2, 33.05, "GND"),
    ]:
        vias.append(Via(vx, vy, 0.55, 0.25, net))
    s_hp1 = add_poly(segs, [u4_7, (23.8, 22.19), (25.31, 22.19), (25.31, 31.69), (29.7, 31.69), hp1], W, "F.Cu", "HOST_DP")
    s_hpb = add_poly(segs, [hp1, (30.8, 32.05), (31.5, 31.05), hp2], W, "B.Cu", "HOST_DP")
    s_hp2 = add_poly(segs, [hp2, (32.7, 31.31), (37.5, 31.31), (37.5, 31.07), (39.0, 31.07), (39.0, 31.31), (43.31, 31.31), (43.31, 30.2), u5_7], W, "F.Cu", "HOST_DP")
    s_hm1 = add_poly(segs, [u4_8, (23.8, 21.81), (25.69, 21.81), (25.69, 31.31), (30.8, 31.31), (31.5, 32.05), hm1], W, "F.Cu", "HOST_DM")
    s_hmb = add_poly(segs, [hm1, hm2], W, "B.Cu", "HOST_DM")
    s_hm2 = add_poly(segs, [hm2, (34.7, 31.69), (43.69, 31.69), (43.69, 30.2), u5_8], W, "F.Cu", "HOST_DM")
    lp = seg_len(s_hp1) + seg_len(s_hpb) + seg_len(s_hp2)
    lm = seg_len(s_hm1) + seg_len(s_hmb) + seg_len(s_hm2)
    print(f"  [diff-pair] HOST_DP/HOST_DM: lenP={lp:.2f}mm lenM={lm:.2f}mm skew={abs(lp-lm):.2f}mm (2+2 symmetric vias)")

    # ------------------------------------------------------------------
    # Pair 4: M01_DP / M01_DM (U5.2/1 -> U6.7/8) — 0 vias!
    # ------------------------------------------------------------------
    u5_2, u5_1 = P("U5", "2"), P("U5", "1")
    u6_7, u6_8 = P("U6", "7"), P("U6", "8")
    m01_p = [u5_2, (u5_2[0], 27.65), (43.81, 27.40), (43.81, 25.88), (30.81, 25.88), (30.81, 24.80), (u6_7[0], 24.65), u6_7]
    m01_m = [u5_1, (u5_1[0], 27.65), (44.19, 27.40), (44.19, 25.50), (31.19, 25.50), (31.19, 24.80), (u6_8[0], 24.65), u6_8]
    sp = add_poly(segs, m01_p, W, "F.Cu", "M01_DP")
    sm = add_poly(segs, m01_m, W, "F.Cu", "M01_DM")
    print(f"  [diff-pair] M01_DP/M01_DM  : lenP={seg_len(sp):.2f}mm lenM={seg_len(sm):.2f}mm skew={abs(seg_len(sp)-seg_len(sm)):.2f}mm (0 vias)")

    # ------------------------------------------------------------------
    # Pair 5: M12_DP / M12_DM (U5.4/3 -> tightly coupled 2+2 B.Cu hop -> U13.7/8)
    # ------------------------------------------------------------------
    u5_4, u5_3 = P("U5", "4"), P("U5", "3")
    u13_7, u13_8 = P("U13", "7"), P("U13", "8")
    m12_p1, m12_p2 = (41.3, 27.75), (46.2, 26.12)
    m12_m1, m12_m2 = (42.3, 27.10), (46.2, 27.05)
    for vx, vy, net in [
        (m12_p1[0], m12_p1[1], "M12_DP"), (m12_p2[0], m12_p2[1], "M12_DP"),
        (m12_m1[0], m12_m1[1], "M12_DM"), (m12_m2[0], m12_m2[1], "M12_DM"),
        (40.3, 27.75, "GND"), (46.2, 25.10, "GND"),
    ]:
        vias.append(Via(vx, vy, 0.55, 0.25, net))
    # Tightly coupled B.Cu hop (y=26.12 / 26.50, S=0.14mm!) past M01!
    s_m12_p1 = add_poly(segs, [u5_4, (42.75, 27.75), m12_p1], W, "F.Cu", "M12_DP")
    s_m12_m1 = add_poly(segs, [u5_3, (43.25, 27.10), m12_m1], W, "F.Cu", "M12_DM")
    s_m12_pb = add_poly(segs, [m12_p1, (41.3, 26.12), (45.7, 26.12), m12_p2], W, "B.Cu", "M12_DP")
    s_m12_mb = add_poly(segs, [m12_m1, (42.3, 26.50), (45.7, 26.50), m12_m2], W, "B.Cu", "M12_DM")
    m12_p2_pts = [m12_p2, (46.8, 26.12), (55.81, 26.12), (55.81, 24.80), (u13_7[0], 24.65), u13_7]
    m12_m2_base = [m12_m2, (46.8, 26.50), (56.19, 26.50), (56.19, 24.80), (u13_8[0], 24.65), u13_8]
    dm12 = (seg_len(s_m12_p1) + seg_len(s_m12_pb) + plen(m12_p2_pts)) - (seg_len(s_m12_m1) + seg_len(s_m12_mb) + plen(m12_m2_base))
    m12_m2_pts = m12_m2_base
    if dm12 > 0.15:
        jog = round(dm12 / 2.0, 2)
        m12_m2_pts = [m12_m2, (46.8, 26.50), (49.5, 26.50), (49.5, 26.50 + jog), (50.6, 26.50 + jog), (50.6, 26.50), (56.19, 26.50), (56.19, 24.80), (u13_8[0], 24.65), u13_8]
    s_m12_p2 = add_poly(segs, m12_p2_pts, W, "F.Cu", "M12_DP")
    s_m12_m2 = add_poly(segs, m12_m2_pts, W, "F.Cu", "M12_DM")
    lp = seg_len(s_m12_p1) + seg_len(s_m12_pb) + seg_len(s_m12_p2)
    lm = seg_len(s_m12_m1) + seg_len(s_m12_mb) + seg_len(s_m12_m2)
    print(f"  [diff-pair] M12_DP/M12_DM  : lenP={lp:.2f}mm lenM={lm:.2f}mm skew={abs(lp-lm):.2f}mm (2+2 symmetric vias)")

    # ------------------------------------------------------------------
    # Helper for vertical tightly coupled ESD -> USB-A upper run (U8/U9/U10 -> J2/J3/J4)
    # ------------------------------------------------------------------
    def esd_to_usba(uref: str, jref: str, cx: float, dp_net: str, dm_net: str, start_p: list[tuple[float, float]], start_m: list[tuple[float, float]]) -> tuple[float, float]:
        u_1, u_3, u_6, u_4 = P(uref, "1"), P(uref, "3"), P(uref, "6"), P(uref, "4")
        j_dp, j_dm = P(jref, "3"), P(jref, "2")
        p_pts = start_p + [
            (cx - 0.19, 20.85), (u_1[0], 20.10), u_1, u_6,
            (u_6[0], 16.05), (cx - 0.19, 15.60), (cx - 0.19, 13.45), j_dp,
        ]
        m_pts = start_m + [
            (cx + 0.19, 20.85), (u_3[0], 20.10), u_3, u_4,
            (u_4[0], 16.05), (cx + 0.19, 15.60), (cx + 0.19, 13.45), j_dm,
        ]
        sp_ = add_poly(segs, p_pts, W, "F.Cu", dp_net)
        sm_ = add_poly(segs, m_pts, W, "F.Cu", dm_net)
        return seg_len(sp_), seg_len(sm_)

    # ------------------------------------------------------------------
    # Pair 6: DEV0_DP / DEV0_DM (U6.4/3 -> U8 -> J2) — 0 vias!
    # ------------------------------------------------------------------
    u6_4, u6_3 = P("U6", "4"), P("U6", "3")
    # Parallel 45-deg jog from 0.50mm UQFN pitch (30.25/30.75) to 0.38mm coupled pitch (30.81/31.19)
    lp0, lm0 = esd_to_usba(
        "U8", "J2", 31.0, "DEV0_DP", "DEV0_DM",
        [u6_4, (u6_4[0], 22.12), (30.81, 21.56)],
        [u6_3, (u6_3[0], 22.38), (31.19, 21.94)],
    )
    print(f"  [diff-pair] DEV0_DP/DEV0_DM: lenP={lp0:.2f}mm lenM={lm0:.2f}mm skew={abs(lp0-lm0):.2f}mm (0 vias)")

    # ------------------------------------------------------------------
    # Pair 7: DEV1_DP / DEV1_DM (U13.2/1 -> U9 -> J3) — 0 vias!
    # Parallel 45-deg jog (x-y=34.60 vs 35.14 -> exact 0.382mm center spacing!) cleanly above DEV2_DM (y=21.80)!
    # ------------------------------------------------------------------
    u13_2, u13_1 = P("U13", "2"), P("U13", "1")
    lp1, lm1 = esd_to_usba(
        "U9", "J3", 56.0, "DEV1_DP", "DEV1_DM",
        [u13_2, (u13_2[0], 21.65), (55.81, 21.21)],
        [u13_1, (u13_1[0], 21.61), (56.19, 21.05)],
    )
    print(f"  [diff-pair] DEV1_DP/DEV1_DM: lenP={lp1:.2f}mm lenM={lm1:.2f}mm skew={abs(lp1-lm1):.2f}mm (0 vias)")

    # ------------------------------------------------------------------
    # Pair 8: DEV2_DP / DEV2_DM (U13.4/3 -> tiny symmetric 2+2 B.Cu hop -> U10 -> J4)
    # ------------------------------------------------------------------
    u13_4, u13_3 = P("U13", "4"), P("U13", "3")
    d2_p1, d2_p2 = (53.6, 22.36), (58.8, 21.05)
    d2_m1, d2_m2 = (54.7, 21.80), (58.8, 22.05)
    for vx, vy, net in [
        (d2_p1[0], d2_p1[1], "DEV2_DP"), (d2_p2[0], d2_p2[1], "DEV2_DP"),
        (d2_m1[0], d2_m1[1], "DEV2_DM"), (d2_m2[0], d2_m2[1], "DEV2_DM"),
        (53.6, 20.15, "GND"), (58.8, 20.05, "GND"),
    ]:
        vias.append(Via(vx, vy, 0.55, 0.25, net))
    # Tightly coupled B.Cu hop (y=21.05 / 21.43, S=0.14mm!) past DEV1!
    s_d2_p1 = add_poly(segs, [u13_4, (55.25, 22.36), d2_p1], W, "F.Cu", "DEV2_DP")
    s_d2_m1 = add_poly(segs, [u13_3, (55.75, 21.80), d2_m1], W, "F.Cu", "DEV2_DM")
    s_d2_pb = add_poly(segs, [d2_p1, (53.6, 21.05), (58.4, 21.05), d2_p2], W, "B.Cu", "DEV2_DP")
    s_d2_mb = add_poly(segs, [d2_m1, (55.07, 21.43), (58.3, 21.43), d2_m2], W, "B.Cu", "DEV2_DM")
    d2_p2_start = [d2_p2, (59.2, 21.31), (79.81, 21.31)]
    d2_m2_base = [d2_m2, (59.2, 21.69), (80.19, 21.69)]
    # Account for ~0.38mm difference between inner/outer corner at x=79.81/80.19
    dd2 = (seg_len(s_d2_p1) + seg_len(s_d2_pb) + plen(d2_p2_start)) - (seg_len(s_d2_m1) + seg_len(s_d2_mb) + plen(d2_m2_base) + 0.38)
    d2_m2_start = d2_m2_base
    if dd2 > 0.15:
        jog = round(dd2 / 2.0, 2)
        d2_m2_start = [d2_m2, (59.2, 21.69), (68.0, 21.69), (68.0, 21.69 + jog), (68.9, 21.69 + jog), (68.9, 21.69), (80.19, 21.69)]
    elif dd2 < -0.15:
        jog = round(-dd2 / 2.0, 2)
        d2_p2_start = [d2_p2, (59.2, 21.31), (68.0, 21.31), (68.0, 21.31 - jog), (68.9, 21.31 - jog), (68.9, 21.31), (79.81, 21.31)]
    lp2_2, lm2_2 = esd_to_usba("U10", "J4", 80.0, "DEV2_DP", "DEV2_DM", d2_p2_start, d2_m2_start)
    lp2 = seg_len(s_d2_p1) + seg_len(s_d2_pb) + lp2_2
    lm2 = seg_len(s_d2_m1) + seg_len(s_d2_mb) + lm2_2
    print(f"  [diff-pair] DEV2_DP/DEV2_DM: lenP={lp2:.2f}mm lenM={lm2:.2f}mm skew={abs(lp2-lm2):.2f}mm (2+2 symmetric vias)")

    return segs, vias


def route_isolated_acc(
    pad_lookup: dict[tuple[str, str], tuple[float, float]],
) -> list[Segment]:
    """Hand-craft thick 2.8mm 1oz outer-layer 12V ACC traces between K5 (11,12,14) and J6 (1,2,3)
    inside the isolated bottom-right quadrant (>= 3.0mm clearance to ALL 5V/GND copper on all 4 layers
    AND >= 2.5mm clear of H4 NPTH mounting hole at 95.1, 85.1!)."""
    segs: list[Segment] = []
    W = 2.8

    def P(ref: str, pin: str) -> tuple[float, float]:
        return pad_lookup[(ref, pin)]

    # K5=(84.8, 64.8) rot 270: 11(COM)=(78.8,62.8), 12(NC)=(84.8,77.0), 14(NO)=(72.8,77.0)
    # J6=(93.6, 77.5) rot 90:  1(COM)=(93.6,77.5), 2(NO)=(93.6,72.42), 3(NC)=(93.6,67.34)
    # ACC_NC (B.Cu): swings wide around K5.A1 (>=2.96mm clear!), J6.2 (>=2.2mm clear!) & ACC_COM (>=2.0mm clear!)
    add_poly(segs, [P("K5", "12"), (88.4, 72.6), (89.2, 69.0), (89.8, 67.34), P("J6", "3")], W, "B.Cu", "ACC_NC")
    # ACC_NO (F.Cu): left edge 72.8 - 1.4 = 71.4mm (>= 3.2mm inside x=68.2 keepout wall!)
    add_poly(segs, [P("K5", "14"), (72.8, 82.2), (89.0, 82.2), (89.0, 72.42), P("J6", "2")], W, "F.Cu", "ACC_NO")
    # ACC_COM (B.Cu): down center x=78.8 between K5.A1 & K5.A2, >=3.0mm clear of H4 (95.1, 85.1) and ACC_NC!
    add_poly(segs, [P("K5", "11"), (78.8, 71.5), (80.0, 72.7), (80.0, 81.8), (89.6, 81.8), (91.4, 77.5), P("J6", "1")], W, "B.Cu", "ACC_COM")
    return segs


def route_high_current_power(
    pad_lookup: dict[tuple[str, str], tuple[float, float]],
) -> tuple[list[Segment], list[Via], list[tuple[float, float, list[int]]]]:
    """Hand-craft wide 1oz outer-layer (F.Cu/B.Cu) 2.0-2.2mm high-current VBUS/KAC/HOST power trunks (ZERO crossings!)."""
    segs: list[Segment] = []
    vias: list[Via] = []
    b5v_anchors: list[tuple[float, float, list[int]]] = []

    def P(ref: str, pin: str) -> tuple[float, float]:
        return pad_lookup[(ref, pin)]

    # 1. KAC_5V_RAW (J5.A4 & A9 @ y=44.0 -> F1.1 @ 10.86, 44.0 [rot=0: 1=LEFT, 2=RIGHT]):
    #    100% F.Cu 1oz, dual 0.50mm pad-escapes cleanly clearing CC1/CC2 vias, ZERO crossings, ZERO vias!
    f1_1, f1_2 = P("F1", "1"), P("F1", "2")
    add_poly(segs, [P("J5", "A4"), (8.7, 41.55), (9.0, 41.40), (10.55, 41.40), (10.55, 44.0), f1_1], 0.50, "F.Cu", "KAC_5V_RAW")
    add_poly(segs, [P("J5", "A9"), (8.7, 46.45), (9.0, 46.60), (10.55, 46.60), (10.55, 44.0), f1_1], 0.50, "F.Cu", "KAC_5V_RAW")

    # 2. KAC_5V (F1.2 -> D1.2, C6.1, K4.12): 100% F.Cu 1oz (2.2mm bus along relay belly y=44.5!), ZERO vias!
    d1_2, c6_1, k4_12 = P("D1", "2"), P("C6", "1"), P("K4", "12")
    add_poly(segs, [f1_2, (16.8, 44.5), (97.2, 44.5), k4_12], 2.2, "F.Cu", "KAC_5V")
    add_poly(segs, [f1_2, (14.6, 44.0), d1_2], 1.2, "F.Cu", "KAC_5V")
    add_poly(segs, [f1_2, (15.14, 41.8), (c6_1[0], 41.8), c6_1], 0.5, "F.Cu", "KAC_5V")

    # 3. KAC_BUS (K1.12 -> K2.12 -> K3.12 -> K4.11): 100% B.Cu 1oz (2.2mm bus at y=53.8 + x=91.2!), ZERO vias!
    k1_12, k2_12, k3_12, k4_11 = P("K1", "12"), P("K2", "12"), P("K3", "12"), P("K4", "11")
    add_poly(segs, [k1_12, (k1_12[0], 53.8), (91.2, 53.8), k4_11], 2.2, "B.Cu", "KAC_BUS")
    add_poly(segs, [k2_12, (k2_12[0], 53.8)], 2.2, "B.Cu", "KAC_BUS")
    add_poly(segs, [k3_12, (k3_12[0], 53.8)], 2.2, "B.Cu", "KAC_BUS")

    # 4. CMU_5V (J1.A4/A9 -> 3x parallel 0.35mm vias -> 2.0mm B.Cu down x=16.0 -> y=59.4 -> K6.12): ZERO crossings!
    #    (y=59.4 stays >= 0.75mm clear of BOARD_5V vias at y=57.3 and >= 1.25mm clear of J10 at y=62.5!)
    j1_a4, j1_a9, k6_12 = P("J1", "A4"), P("J1", "A9"), P("K6", "12")
    add_poly(segs, [j1_a4, (8.7, 12.55), (9.0, 12.40), (9.8, 12.40), (9.8, 11.2)], 0.50, "F.Cu", "CMU_5V")
    add_poly(segs, [j1_a9, (8.7, 17.45), (9.0, 17.60), (9.8, 17.60), (9.8, 18.8)], 0.50, "F.Cu", "CMU_5V")
    for vx, vy in [(9.8, 11.2), (10.8, 11.2), (9.8, 18.8)]:
        vias.append(Via(vx, vy, 0.70, 0.35, "CMU_5V"))
    add_poly(segs, [(9.8, 11.2), (10.8, 11.2)], 1.0, "F.Cu", "CMU_5V")
    add_poly(segs, [(9.8, 11.2), (10.8, 11.2), (11.8, 11.2), (11.8, 18.8), (9.8, 18.8)], 1.4, "B.Cu", "CMU_5V")
    add_poly(segs, [(11.8, 18.8), (16.0, 18.8), (16.0, 59.4), (30.8, 59.4), k6_12], 2.0, "B.Cu", "CMU_5V")
    add_poly(segs, [(11.65, 14.5), (11.8, 14.5)], 0.40, "B.Cu", "CMU_5V")

    # 5. PC_5V (J9.A4/A9 -> clean 0.50mm escapes -> B.Cu join @ x=11.8 -> F.Cu 1.5mm bridge @ y=35.2 -> 3x vias @ x=20.6..22.6 -> B.Cu 2.0mm @ x=21.6 -> K6.14): ZERO crossings!
    j9_a4, j9_a9, k6_14 = P("J9", "A4"), P("J9", "A9"), P("K6", "14")
    add_poly(segs, [j9_a4, (8.7, 27.55), (9.0, 27.40), (9.8, 27.40), (9.8, 26.2)], 0.50, "F.Cu", "PC_5V")
    add_poly(segs, [j9_a9, (8.7, 32.45), (9.0, 32.60), (9.8, 32.60), (9.8, 33.8)], 0.50, "F.Cu", "PC_5V")
    for vx, vy in [(9.8, 26.2), (10.8, 26.2), (9.8, 33.8), (10.8, 33.8), (11.8, 33.8), (20.6, 35.0), (21.6, 35.0), (22.6, 35.0)]:
        vias.append(Via(vx, vy, 0.70, 0.35, "PC_5V"))
    add_poly(segs, [(9.8, 26.2), (10.8, 26.2)], 1.0, "F.Cu", "PC_5V")
    add_poly(segs, [(9.8, 33.8), (11.8, 33.8), (11.8, 35.2), (22.6, 35.2)], 1.5, "F.Cu", "PC_5V")
    add_poly(segs, [(20.6, 35.0), (22.6, 35.0)], 1.5, "F.Cu", "PC_5V")
    add_poly(segs, [(9.8, 26.2), (11.8, 26.2), (11.8, 33.8), (9.8, 33.8)], 1.2, "B.Cu", "PC_5V")
    add_poly(segs, [(11.65, 29.5), (11.8, 29.5)], 0.40, "B.Cu", "PC_5V")
    add_poly(segs, [(20.6, 35.0), (22.6, 35.0)], 1.6, "B.Cu", "PC_5V")
    add_poly(segs, [(21.6, 35.0), (21.6, 50.7), k6_14], 2.0, "B.Cu", "PC_5V")

    # 6. ACTIVE_HOST_5V (K6.11 -> y=47.2 -> K1.14 -> K2.14 -> K3.14): 100% B.Cu 1oz (2.0mm!), ZERO crossings!
    k6_11, k1_14, k2_14, k3_14 = P("K6", "11"), P("K1", "14"), P("K2", "14"), P("K3", "14")
    add_poly(segs, [k6_11, (24.8, 47.2), (k3_14[0], 47.2), k3_14], 2.0, "B.Cu", "ACTIVE_HOST_5V")
    add_poly(segs, [k1_14, (k1_14[0], 47.2)], 2.0, "B.Cu", "ACTIVE_HOST_5V")
    add_poly(segs, [k2_14, (k2_14[0], 47.2)], 2.0, "B.Cu", "ACTIVE_HOST_5V")

    # 7. DEV0/1/2_VBUS (K1..K3.11 -> J2..J4.1 + U8..U10.5 ESD taps): 100% B.Cu 1oz (2.0mm!), cleanly clear of B.Cu USB hops!
    k1_11, j2_1 = P("K1", "11"), P("J2", "1")
    add_poly(segs, [j2_1, (34.5, 16.0), (37.5, 16.0), (37.5, 34.0), (k1_11[0], 34.0), k1_11], 2.0, "B.Cu", "DEV0_VBUS")
    add_poly(segs, [(31.0, 17.85), (37.5, 17.85)], 0.55, "B.Cu", "DEV0_VBUS")

    k2_11, j3_1 = P("K2", "11"), P("J3", "1")
    add_poly(segs, [j3_1, (59.5, 16.0), (62.5, 16.0), (62.5, 33.8), (k2_11[0], 33.8), k2_11], 2.0, "B.Cu", "DEV1_VBUS")
    add_poly(segs, [(56.0, 17.85), (62.5, 17.85)], 0.55, "B.Cu", "DEV1_VBUS")

    k3_11, j4_1 = P("K3", "11"), P("J4", "1")
    add_poly(segs, [j4_1, (83.5, 33.8), (k3_11[0], 33.8), k3_11], 2.0, "B.Cu", "DEV2_VBUS")
    add_poly(segs, [(80.0, 17.85), (83.5, 17.85)], 0.55, "B.Cu", "DEV2_VBUS")

    # 8. NANO_5V heavy 1oz B.Cu trunk (1.5mm width, R < 0.02 Ohm!): J11.12 -> y=70.12 Nano belly -> x=4.5 -> y=51.8 (1.7mm clear of J5.SH!) -> 2x vias OUTSIDE D2.2 pad -> D2.2
    #    Branch J8.1 (standalone jumper) from J11.12 at y=80.8 (1.2mm B.Cu, >= 1.6mm clear of J11 and J7/J8!)
    j11_12, j8_1, d2_2 = P("J11", "12"), P("J8", "1"), P("D2", "2")
    for vx, vy in [(10.5, 49.0), (11.5, 49.0)]:
        vias.append(Via(vx, vy, 0.70, 0.35, "NANO_5V"))
    add_poly(segs, [(10.5, 49.0), (11.5, 49.0), (11.0, 49.0), d2_2], 1.5, "F.Cu", "NANO_5V")
    add_poly(segs, [(11.5, 49.0), (10.5, 49.0), (10.5, 51.8), (4.5, 51.8), (4.5, 70.12), (34.88, 70.12), j11_12], 1.5, "B.Cu", "NANO_5V")
    add_poly(segs, [j11_12, (34.88, 80.8), (j8_1[0], 80.8), j8_1], 1.2, "B.Cu", "NANO_5V")

    # 9. BOARD_5V heavy main trunk: D1.1 + D2.1 -> C10.1 (F.Cu 1.5mm) + 3x parallel 0.35mm vias cleanly OUTSIDE D1.1/D2.1 pads at y=57.3!
    #    F.Cu 1.0mm coil bus across K6..K4 A1 pins (y=41.2), and dedicated In2.Cu 0.8mm feed to K5.A1 (via x=83.2)
    d1_1, d2_1, c10_1 = P("D1", "1"), P("D2", "1"), P("C10", "1")
    add_poly(segs, [d1_1, d2_1, (9.0, 55.2), (9.0, 51.95), c10_1], 1.5, "F.Cu", "BOARD_5V")
    add_poly(segs, [d2_1, (11.0, 57.3), (13.6, 57.3), (14.6, 57.3), d1_1], 1.5, "F.Cu", "BOARD_5V")
    for vx, vy in [(11.0, 57.3), (12.3, 57.3), (13.6, 57.3)]:
        vias.append(Via(vx, vy, 0.70, 0.35, "BOARD_5V"))
    add_poly(segs, [(11.0, 57.3), (13.6, 57.3)], 1.4, "In2.Cu", "BOARD_5V")
    k6_a1, k1_a1, k2_a1, k3_a1, k4_a1, k5_a1 = (
        P("K6", "A1"), P("K1", "A1"), P("K2", "A1"), P("K3", "A1"), P("K4", "A1"), P("K5", "A1")
    )
    add_poly(segs, [(13.6, 57.3), (23.2, 57.3), (23.2, 38.5), k6_a1], 1.2, "In2.Cu", "BOARD_5V")
    add_poly(segs, [k6_a1, (k6_a1[0], 41.2), (k4_a1[0], 41.2), k4_a1], 1.0, "F.Cu", "BOARD_5V")
    for ka1 in (k1_a1, k2_a1, k3_a1):
        add_poly(segs, [ka1, (ka1[0], 41.2)], 1.0, "F.Cu", "BOARD_5V")
    # Dedicated In2.Cu 0.8mm feed to K5.A1 (84.3, 64.8) going DOWN at x=83.2 (dead center between K3.12=80.6 & K4.14=85.2!)
    add_poly(segs, [k3_a1, (83.2, 38.5), (83.2, 55.8), (k5_a1[0], 55.8), k5_a1], 0.8, "In2.Cu", "BOARD_5V")

    b5v_anchors.extend([
        (12.3, 57.3, [1]),
        (k6_a1[0], k6_a1[1], [0, 1, 2]),
        (k1_a1[0], k1_a1[1], [0, 1, 2]),
        (k2_a1[0], k2_a1[1], [0, 1, 2]),
        (k3_a1[0], k3_a1[1], [0, 1, 2]),
        (k4_a1[0], k4_a1[1], [0, 1, 2]),
    ])
    return segs, vias, b5v_anchors


class GridRouter:
    """Obstacle-aware 3-layer (F.Cu, In2.Cu, B.Cu) A* PCB router on a 0.25mm grid."""

    LAYERS = ["F.Cu", "In2.Cu", "B.Cu"]

    def __init__(self, step: float = 0.25) -> None:
        self.step = step
        self.nx = int(round(BOARD_W / step)) + 1
        self.ny = int(round(BOARD_H / step)) + 1
        self.grid: list[list[list[str | None]]] = [
            [[None] * self.nx for _ in range(self.ny)] for _ in range(len(self.LAYERS))
        ]
        self.vias_used: list[Via] = []
        self.via_coords: list[tuple[float, float]] = []
        self.smd_pad_boxes: list[tuple[float, float, float, float]] = []
        self.tht_pad_boxes: list[tuple[float, float, float, float]] = []
        self.segs_used: list[Segment] = []
        self._block_margins()

    def via_hits_smd_pad(self, vx: float, vy: float, v_size: float, clearance: float = 0.16) -> bool:
        """Return True if a via (including its annular ring + clearance) intrudes on ANY SMD pad."""
        r = v_size / 2.0 + clearance
        r2 = r * r
        for x1, y1, x2, y2 in self.smd_pad_boxes:
            cx = max(x1, min(vx, x2))
            cy = max(y1, min(vy, y2))
            if (vx - cx) ** 2 + (vy - cy) ** 2 < r2:
                return True
        return False

    def via_hits_tht_drill(self, vx: float, vy: float, v_size: float, clearance: float = 0.35) -> bool:
        """Return True if a via intrudes within clearance of ANY THT/NPTH pad or plated slot (regardless of net)."""
        r = v_size / 2.0 + clearance
        r2 = r * r
        for x1, y1, x2, y2 in self.tht_pad_boxes:
            cx = max(x1, min(vx, x2))
            cy = max(y1, min(vy, y2))
            if (vx - cx) ** 2 + (vy - cy) ** 2 < r2:
                return True
        return False

    def _ix(self, x: float) -> int:
        return max(0, min(self.nx - 1, int(round(x / self.step))))

    def _iy(self, y: float) -> int:
        return max(0, min(self.ny - 1, int(round(y / self.step))))

    def _block_margins(self) -> None:
        edge = int(math.ceil(0.75 / self.step))
        for li in range(len(self.LAYERS)):
            for y in range(self.ny):
                for x in range(self.nx):
                    if x < edge or x >= self.nx - edge or y < edge or y >= self.ny - edge:
                        self.grid[li][y][x] = "__BLOCK__"
            # Block 12V ACC contact quadrant from 5V/logic traces (leaving K5.A2 @ 72.8, 64.8 accessible from LEFT)
            for y in range(self._iy(67.8), self.ny):
                for x in range(self._ix(68.5), self.nx):
                    self.grid[li][y][x] = "__BLOCK__"
            for y in range(self._iy(58.2), self.ny):
                for x in range(self._ix(86.2), self.nx):
                    self.grid[li][y][x] = "__BLOCK__"
            cx, cy = 78.3, 62.8  # K5.11 COM
            for y in range(self._iy(cy - 4.2), self._iy(cy + 4.2) + 1):
                for x in range(self._ix(cx - 4.2), self._ix(cx + 4.2) + 1):
                    if math.hypot(x * self.step - cx, y * self.step - cy) <= 4.2:
                        self.grid[li][y][x] = "__BLOCK__"
        # Keep In2.Cu (li=1) 100% UNBROKEN SOLID GND with >= 2.2mm (>10*h) guard halo
        # beneath ALL 3 tiny B.Cu USB hops:
        #   HOST: x=30.2..34.2, y=31.05..32.05 -> halo x=27.8..36.6, y=28.6..34.4
        #   M12:  x=41.8..46.2, y=26.05..27.55 -> halo x=39.4..48.6, y=23.6..29.9
        #   DEV2: x=54.4..58.8, y=21.05..22.05 -> halo x=52.0..61.2, y=18.6..24.4
        for (bx1, by1, bx2, by2) in [
            (27.8, 28.6, 36.6, 34.4),
            (39.4, 23.6, 48.6, 29.9),
            (52.0, 18.6, 61.2, 24.4),
        ]:
            for y in range(self._iy(by1), self._iy(by2) + 1):
                for x in range(self._ix(bx1), self._ix(bx2) + 1):
                    self.grid[1][y][x] = "__BLOCK__"

    def mark_rect(
        self, layers: list[int], x1: float, y1: float, x2: float, y2: float, margin: float, owner: str
    ) -> None:
        ix1, ix2 = self._ix(min(x1, x2) - margin), self._ix(max(x1, x2) + margin)
        iy1, iy2 = self._iy(min(y1, y2) - margin), self._iy(max(y1, y2) + margin)
        for li in layers:
            g = self.grid[li]
            for y in range(iy1, iy2 + 1):
                row = g[y]
                for x in range(ix1, ix2 + 1):
                    if row[x] is None or owner == "__BLOCK__":
                        row[x] = owner

    def mark_segment(self, seg: Segment, extra_clearance: float) -> None:
        if seg.layer not in self.LAYERS:
            return
        li = self.LAYERS.index(seg.layer)
        r = seg.width / 2.0 + extra_clearance
        dx, dy = seg.x2 - seg.x1, seg.y2 - seg.y1
        L = math.hypot(dx, dy)
        steps = max(1, int(math.ceil(L / (self.step * 0.5))))
        for k in range(steps + 1):
            t = k / steps
            px, py = seg.x1 + dx * t, seg.y1 + dy * t
            self.mark_rect([li], px, py, px, py, r, seg.net)

    def mark_via(self, via: Via, extra_clearance: float) -> None:
        r = via.size / 2.0 + extra_clearance
        self.mark_rect([0, 1, 2], via.x, via.y, via.x, via.y, r, via.net)
        self.via_coords.append((via.x, via.y))

    def register_pads(
        self, pads: list[tuple[str, str, float, float, float, float, str]]
    ) -> None:
        for _pnum, net, bx, by, bw, bh, ptype in pads:
            owner = net if net else "__BLOCK__"
            if ptype == "np_thru_hole":
                margin = 0.38
            elif ptype == "smd" and min(bw, bh) < 0.7:
                margin = 0.14
            else:
                margin = 0.24
            layers = [0, 1, 2] if ptype in ("thru_hole", "np_thru_hole") else [0]
            self.mark_rect(layers, bx - bw / 2, by - bh / 2, bx + bw / 2, by + bh / 2, margin, owner)
            if ptype in ("thru_hole", "np_thru_hole"):
                self.via_coords.append((bx, by))
                self.tht_pad_boxes.append((bx - bw / 2.0, by - bh / 2.0, bx + bw / 2.0, by + bh / 2.0))
            elif ptype == "smd":
                self.smd_pad_boxes.append((bx - bw / 2.0, by - bh / 2.0, bx + bw / 2.0, by + bh / 2.0))

    def route_net_pair(
        self,
        net: str,
        start: tuple[float, float, list[int]],
        goal: tuple[float, float, list[int]],
        width: float,
        preferred_layer: int = 2,
    ) -> bool:
        sx, sy, s_layers = start
        gx, gy, g_layers = goal
        six, siy = self._ix(sx), self._iy(sy)
        gix, giy = self._ix(gx), self._iy(gy)
        pad_rad = int(math.ceil((width / 2.0 + 0.25) / self.step))

        def cell_ok(li: int, ix: int, iy: int) -> bool:
            v = self.grid[li][iy][ix]
            return v is None or v == net

        def footprint_ok(li: int, ix: int, iy: int) -> bool:
            if not cell_ok(li, ix, iy):
                return False
            r_cells = 2 if width >= 0.55 else 1
            for ox in range(-r_cells, r_cells + 1):
                for oy in range(-r_cells, r_cells + 1):
                    if ox == 0 and oy == 0:
                        continue
                    if abs(ox) + abs(oy) > r_cells + (1 if width >= 0.45 else 0):
                        continue
                    nx_, ny_ = ix + ox, iy + oy
                    if 0 <= nx_ < self.nx and 0 <= ny_ < self.ny:
                        v = self.grid[li][ny_][nx_]
                        if v is not None and v != net:
                            return False
            return True

        def near_endpoint(ix: int, iy: int) -> bool:
            return (abs(ix - six) <= pad_rad and abs(iy - siy) <= pad_rad) or (
                abs(ix - gix) <= pad_rad and abs(iy - giy) <= pad_rad
            )

        pq: list[tuple[float, float, int, int, int]] = []
        dist: dict[tuple[int, int, int], float] = {}
        parent: dict[tuple[int, int, int], tuple[int, int, int]] = {}

        for li in s_layers:
            st = (li, six, siy)
            dist[st] = 0.0
            heapq.heappush(pq, (abs(six - gix) + abs(siy - giy), 0.0, li, six, siy))

        g_set = set(g_layers)
        found: tuple[int, int, int] | None = None
        expansions = 0
        while pq and expansions < 280000:
            _, cost, li, ix, iy = heapq.heappop(pq)
            if cost > dist.get((li, ix, iy), 1e18):
                continue
            if ix == gix and iy == giy and li in g_set:
                found = (li, ix, iy)
                break
            expansions += 1

            layer_pen = 0.0 if li == preferred_layer else (0.15 if li == 1 else 0.4)
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nx_, ny_ = ix + dx, iy + dy
                if 0 <= nx_ < self.nx and 0 <= ny_ < self.ny:
                    if not (footprint_ok(li, nx_, ny_) or (near_endpoint(nx_, ny_) and cell_ok(li, nx_, ny_))):
                        continue
                    nc = cost + 1.0 + layer_pen
                    nxt = (li, nx_, ny_)
                    if nc < dist.get(nxt, 1e18):
                        dist[nxt] = nc
                        parent[nxt] = (li, ix, iy)
                        heapq.heappush(pq, (nc + (abs(nx_ - gix) + abs(ny_ - giy)) * 1.15, nc, li, nx_, ny_))

            if not near_endpoint(ix, iy) and not (ix * self.step >= 67.6 and iy * self.step >= 57.6):
                via_clear = True
                for vl in (0, 1, 2):
                    for ox in (-2, -1, 0, 1, 2):
                        for oy in (-2, -1, 0, 1, 2):
                            if abs(ox) + abs(oy) > 3:
                                continue
                            vx, vy = ix + ox, iy + oy
                            if 0 <= vx < self.nx and 0 <= vy < self.ny:
                                vv = self.grid[vl][vy][vx]
                                if vv is not None and vv != net:
                                    via_clear = False
                                    break
                        if not via_clear:
                            break
                    if not via_clear:
                        break
                if via_clear:
                    vx_mm, vy_mm = ix * self.step, iy * self.step
                    vsize_cand = 0.70 if width >= 0.45 else 0.60
                    if self.via_hits_smd_pad(vx_mm, vy_mm, vsize_cand, clearance=0.16):
                        via_clear = False
                    elif self.via_hits_tht_drill(vx_mm, vy_mm, vsize_cand, clearance=0.35):
                        via_clear = False
                    elif any(math.hypot(vx_mm - ex, vy_mm - ey) < 0.70 for ex, ey in self.via_coords):
                        via_clear = False
                if via_clear:
                    for nli in (0, 1, 2):
                        if nli == li:
                            continue
                        nc = cost + 8.0
                        nxt = (nli, ix, iy)
                        if nc < dist.get(nxt, 1e18):
                            dist[nxt] = nc
                            parent[nxt] = (li, ix, iy)
                            heapq.heappush(pq, (nc + (abs(ix - gix) + abs(iy - giy)) * 1.15, nc, nli, ix, iy))

        if found is None:
            return False

        path: list[tuple[int, int, int]] = []
        cur: tuple[int, int, int] | None = found
        while cur is not None:
            path.append(cur)
            cur = parent.get(cur)
        path.reverse()

        vsize, vdrill = (0.7, 0.35) if width >= 0.45 else (0.6, 0.3)
        start_li = path[0][0]
        first_pt = (path[0][1] * self.step, path[0][2] * self.step)
        if math.hypot(sx - first_pt[0], sy - first_pt[1]) > 1e-4:
            s0 = Segment(round(sx, 4), round(sy, 4), round(first_pt[0], 4), round(first_pt[1], 4), width, self.LAYERS[start_li], net)
            self.segs_used.append(s0)
            self.mark_segment(s0, 0.25)

        seg_start = path[0]
        prev = path[0]
        prev_dir = (0, 0)
        for node in path[1:]:
            if node[0] != prev[0]:
                if seg_start != prev:
                    s = Segment(
                        round(seg_start[1] * self.step, 4), round(seg_start[2] * self.step, 4),
                        round(prev[1] * self.step, 4), round(prev[2] * self.step, 4),
                        width, self.LAYERS[prev[0]], net,
                    )
                    self.segs_used.append(s)
                    self.mark_segment(s, 0.25)
                v = Via(round(prev[1] * self.step, 4), round(prev[2] * self.step, 4), vsize, vdrill, net)
                self.vias_used.append(v)
                self.mark_via(v, 0.25)
                seg_start = node
                prev_dir = (0, 0)
            else:
                d = (node[1] - prev[1], node[2] - prev[2])
                if prev_dir != (0, 0) and d != prev_dir:
                    s = Segment(
                        round(seg_start[1] * self.step, 4), round(seg_start[2] * self.step, 4),
                        round(prev[1] * self.step, 4), round(prev[2] * self.step, 4),
                        width, self.LAYERS[prev[0]], net,
                    )
                    self.segs_used.append(s)
                    self.mark_segment(s, 0.25)
                    seg_start = prev
                prev_dir = d
            prev = node

        if seg_start != prev:
            s = Segment(
                round(seg_start[1] * self.step, 4), round(seg_start[2] * self.step, 4),
                round(prev[1] * self.step, 4), round(prev[2] * self.step, 4),
                width, self.LAYERS[prev[0]], net,
            )
            self.segs_used.append(s)
            self.mark_segment(s, 0.25)

        end_li = path[-1][0]
        last_pt = (path[-1][1] * self.step, path[-1][2] * self.step)
        if math.hypot(gx - last_pt[0], gy - last_pt[1]) > 1e-4:
            se = Segment(round(last_pt[0], 4), round(last_pt[1], 4), round(gx, 4), round(gy, 4), width, self.LAYERS[end_li], net)
            self.segs_used.append(se)
            self.mark_segment(se, 0.25)
        return True


def export_and_parse_sch_netlist(sch_path: Path) -> tuple[list[str], dict[tuple[str, str], str]]:
    with tempfile.TemporaryDirectory() as td:
        net_tmp = Path(td) / "bench-usb-mux-export.net"
        subprocess.run(
            [str(KICAD_CLI), "sch", "export", "netlist", "--format", "kicadsexpr", "-o", str(net_tmp), str(sch_path)],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        txt = net_tmp.read_text()
    nets_list: list[str] = []
    pin_map: dict[tuple[str, str], str] = {}
    idx = txt.find("(nets")
    if idx < 0:
        raise RuntimeError("No (nets ...) block in exported netlist")
    while True:
        pos = txt.find("(net\n", idx)
        if pos < 0:
            break
        depth = 0
        end = pos
        for j in range(pos, len(txt)):
            if txt[j] == "(":
                depth += 1
            elif txt[j] == ")":
                depth -= 1
                if depth == 0:
                    end = j + 1
                    break
        blk = txt[pos:end]
        idx = end
        m_name = re.search(r'\(name "([^"]+)"\)', blk)
        if not m_name:
            continue
        net_name = m_name.group(1)
        nets_list.append(net_name)
        for m_node in re.finditer(r'\(node\s+\(ref "([^"]+)"\)\s+\(pin "([^"]+)"\)', blk):
            pin_map[(m_node.group(1), m_node.group(2))] = net_name
    return nets_list, pin_map


def generate_pcb(parts: list[Part], sch_path: Path, out_path: Path) -> None:
    sch_nets, sch_pin_nets = export_and_parse_sch_netlist(sch_path)
    nets_sorted = sorted(set(sch_nets))
    net_ids = {name: idx + 1 for idx, name in enumerate(nets_sorted)}

    fp_blocks: list[str] = []
    all_pads: list[tuple[str, str, float, float, float, float, str]] = []
    pad_lookup: dict[tuple[str, str], tuple[float, float]] = {}

    for p in parts:
        fp_txt, pads = inject_footprint_for_part(p, net_ids, sch_pin_nets)
        fp_blocks.append(fp_txt)
        for pnum, net, bx, by, bw, bh, ptype in pads:
            all_pads.append((pnum, net, bx, by, bw, bh, ptype))
            pad_lookup[(p.ref, pnum)] = (bx, by)

    # 1. Hand-crafted 90-ohm USB 2.0 diff pairs (8 pairs, 4x TS3USB3000RSER)
    print("Routing Rev 2.0 90-ohm USB 2.0 differential pairs (CMU, PC, HOST, M01, M12, DEV0..2)...")
    usb_segs, usb_vias = route_usb_diff_pairs(pad_lookup)

    # 1b. Clean SMD escape fanouts (STRICT ZERO via-in-SMD-pad — every via >= 0.16mm clear of every SMD pad!)
    fanout_segs: list[Segment] = []
    fanout_vias: list[Via] = []
    escaped_anchors: dict[tuple[str, str], tuple[float, float]] = {}

    def add_fanout(ref: str, pin: str, net: str, vx: float, vy: float, w: float = 0.20) -> None:
        px, py = pad_lookup[(ref, pin)]
        add_poly(fanout_segs, [(px, py), (vx, vy)], w, "F.Cu", net)
        fanout_vias.append(Via(vx, vy, 0.55, 0.25, net))
        escaped_anchors[(ref, pin)] = (vx, vy)

    # USB-C CC1 (A5), CC2 (B5), and direct F.Cu A1/B12 & A12/B1 -> rear plated SH GND bonds (ZERO vias near SH slots!)
    for jref, cc1, cc2, yc in [("J1", "CMU_CC1", "CMU_CC2", 15.0), ("J9", "PC_CC1", "PC_CC2", 30.0), ("J5", "KAC_CC1", "KAC_CC2", 44.0)]:
        a5 = pad_lookup[(jref, "A5")]
        vx1, vy1 = 9.55, round(yc - 1.45, 2)
        add_poly(fanout_segs, [a5, (9.15, a5[1]), (vx1, vy1)], 0.15, "F.Cu", cc1)
        fanout_vias.append(Via(vx1, vy1, 0.55, 0.25, cc1))
        escaped_anchors[(jref, "A5")] = (vx1, vy1)
        b5 = pad_lookup[(jref, "B5")]
        vx2, vy2 = 9.35, round(b5[1], 2)
        add_poly(fanout_segs, [b5, (vx2, vy2)], 0.15, "F.Cu", cc2)
        fanout_vias.append(Via(vx2, vy2, 0.55, 0.25, cc2))
        escaped_anchors[(jref, "B5")] = (vx2, vy2)
        # Bond A1/B12 (top GND) & A12/B1 (bot GND) directly on F.Cu to the adjacent rear plated SH GND pad (0.9mm away!)
        a1 = pad_lookup[(jref, "A1")]
        a12 = pad_lookup[(jref, "A12")]
        add_poly(fanout_segs, [a1, (a1[0], round(yc - 4.32, 3)), (6.98, round(yc - 4.32, 3))], 0.40, "F.Cu", "GND")
        add_poly(fanout_segs, [a12, (a12[0], round(yc + 4.32, 3)), (6.98, round(yc + 4.32, 3))], 0.40, "F.Cu", "GND")
        for gpin in ("A1", "B12"):
            escaped_anchors[(jref, gpin)] = (6.98, round(yc - 4.32, 3))
        for gpin in ("A12", "B1"):
            escaped_anchors[(jref, gpin)] = (6.98, round(yc + 4.32, 3))

    # U7 & U11 (rot=180): Pin 5 VBUS via OUTSIDE left (x=11.65, 0.275mm clear!), Pin 2 GND via dead-center (x=14.00, 0.200mm clear!)
    add_fanout("U7", "5", "CMU_5V", 11.65, 14.5)
    add_fanout("U7", "2", "GND", 14.00, 14.5)
    add_fanout("U11", "5", "PC_5V", 11.65, 29.5)
    add_fanout("U11", "2", "GND", 14.00, 29.5)

    # U8, U9, U10 (rot=90, y=17.85): Pin 5 VBUS via dead-center (ux, 17.85, 0.200mm clear!), Pin 2 GND via OUTSIDE below (ux, 20.20, 0.275mm clear!)
    for uref, vnet, ux in [("U8", "DEV0_VBUS", 31.0), ("U9", "DEV1_VBUS", 56.0), ("U10", "DEV2_VBUS", 80.0)]:
        add_fanout(uref, "5", vnet, ux, 17.85, w=0.25)
        add_fanout(uref, "2", "GND", ux, 20.20, w=0.25)

    # 4x TS3USB3000RSER (U4, U5, U6, U13) clean control/power/GND escapes (all vias >= 0.40mm clear of UQFN-10 pads!)
    # U4 (22.3, 22.0, rot=0): 10=3V3(top), 5=GND(bot), 9=HOST_SEL_3V3(top-right), 6=MUX_OE_N_3V3(bot-right)
    add_fanout("U4", "10", "3V3", 22.3, 20.10)
    add_fanout("U4", "5", "GND", 22.3, 24.00)
    add_poly(fanout_segs, [pad_lookup[("U4", "9")], (24.2, 20.9), (24.2, 20.10)], 0.16, "F.Cu", "HOST_SEL_3V3")
    fanout_vias.append(Via(24.2, 20.10, 0.55, 0.25, "HOST_SEL_3V3"))
    escaped_anchors[("U4", "9")] = (24.2, 20.10)
    add_poly(fanout_segs, [pad_lookup[("U4", "6")], (24.2, 23.1), (24.2, 24.00)], 0.16, "F.Cu", "MUX_OE_N_3V3")
    fanout_vias.append(Via(24.2, 24.00, 0.55, 0.25, "MUX_OE_N_3V3"))
    escaped_anchors[("U4", "6")] = (24.2, 24.00)

    # U5 (43.5, 29.0, rot=270): 5=GND(left), 10=3V3(right), 6=MUX_OE_N_3V3(bot-left), 9=USB_SEL1_3V3(bot-right)
    add_fanout("U5", "5", "GND", 41.5, 29.0)
    add_fanout("U5", "10", "3V3", 45.4, 29.0)
    add_poly(fanout_segs, [pad_lookup[("U5", "6")], (42.3, 30.2), (41.5, 30.2)], 0.16, "F.Cu", "MUX_OE_N_3V3")
    fanout_vias.append(Via(41.5, 30.2, 0.55, 0.25, "MUX_OE_N_3V3"))
    escaped_anchors[("U5", "6")] = (41.5, 30.2)
    add_poly(fanout_segs, [pad_lookup[("U5", "9")], (44.8, 30.2), (45.4, 30.2)], 0.16, "F.Cu", "USB_SEL1_3V3")
    fanout_vias.append(Via(45.4, 30.2, 0.55, 0.25, "USB_SEL1_3V3"))
    escaped_anchors[("U5", "9")] = (45.4, 30.2)

    # U6 (31.0, 23.5, rot=270): 5=GND(left), 10=3V3(right), 6=MUX_OE_N_3V3(bot-left), 9=USB_SEL0_3V3(bot-right)
    add_fanout("U6", "5", "GND", 29.0, 23.5)
    add_fanout("U6", "10", "3V3", 32.9, 23.5)
    add_poly(fanout_segs, [pad_lookup[("U6", "6")], (29.8, 24.7), (29.0, 24.7)], 0.16, "F.Cu", "MUX_OE_N_3V3")
    fanout_vias.append(Via(29.0, 24.7, 0.55, 0.25, "MUX_OE_N_3V3"))
    escaped_anchors[("U6", "6")] = (29.0, 24.7)
    add_poly(fanout_segs, [pad_lookup[("U6", "9")], (32.3, 24.7), (32.9, 24.7)], 0.16, "F.Cu", "USB_SEL0_3V3")
    fanout_vias.append(Via(32.9, 24.7, 0.55, 0.25, "USB_SEL0_3V3"))
    escaped_anchors[("U6", "9")] = (32.9, 24.7)

    # U13 (56.0, 23.5, rot=270): 5=GND(left), 10=3V3(right), 6=MUX_OE_N_3V3(bot-left), 9=USB_SEL0_3V3(bot-right)
    add_fanout("U13", "5", "GND", 54.0, 23.5)
    add_fanout("U13", "10", "3V3", 57.9, 23.5)
    add_poly(fanout_segs, [pad_lookup[("U13", "6")], (54.8, 24.7), (54.0, 24.7)], 0.16, "F.Cu", "MUX_OE_N_3V3")
    fanout_vias.append(Via(54.0, 24.7, 0.55, 0.25, "MUX_OE_N_3V3"))
    escaped_anchors[("U13", "6")] = (54.0, 24.7)
    add_poly(fanout_segs, [pad_lookup[("U13", "9")], (57.3, 24.7), (57.9, 24.7)], 0.16, "F.Cu", "USB_SEL0_3V3")
    fanout_vias.append(Via(57.9, 24.7, 0.55, 0.25, "USB_SEL0_3V3"))
    escaped_anchors[("U13", "9")] = (57.9, 24.7)

    # Direct F.Cu join + cleanly staggered escape vias between R23..R27 (x=45.9) and U2.1/2/6 (x=49.8)!
    for rref, upin, net_name, vx, vy in [
        ("R23", "1", "USB_SEL0", 47.6, 62.55),
        ("R24", "2", "USB_SEL1", 48.3, 64.10),
        ("R25", "6", "USB_EN",   48.0, 68.90),
    ]:
        rp = pad_lookup[(rref, "2")]
        up = pad_lookup[("U2", upin)]
        add_poly(fanout_segs, [rp, (vx, vy), up], 0.20, "F.Cu", net_name)
        fanout_vias.append(Via(vx, vy, 0.55, 0.25, net_name))
        escaped_anchors[(rref, "2")] = (vx, vy)
        escaped_anchors[("U2", upin)] = (vx, vy)
    add_fanout("R26", "2", "MUX_OE_N_DRV", 48.0, 66.50)
    add_fanout("R27", "2", "HOST_SEL", 48.0, 71.00)
    add_fanout("D11", "1", "MUX_OE_N_DRV", 90.2, 33.2)
    add_fanout("U3", "6", "HOST_SEL", 58.0, 68.90)
    # R32.1 (HOST_SEL) is on BOTTOM (84.5, 31.025) -> fan out cleanly BELOW & RIGHT of DEV2_VBUS (x=83.5)!
    add_fanout("R32", "1", "HOST_SEL", 85.8, 32.4)

    # 1c. Hand-crafted 1oz outer-layer 2.0-2.2mm high-current power trunks (incl. 1.5mm B.Cu NANO_5V!)
    print("Routing Rev 2.0 1oz outer-layer high-current power trunks...")
    pwr_segs, pwr_vias, b5v_anchors = route_high_current_power(pad_lookup)

    b5v_already_trunked = {
        ("D1", "1"), ("D2", "1"), ("C10", "1"),
        ("K1", "A1"), ("K2", "A1"), ("K3", "A1"), ("K4", "A1"), ("K5", "A1"), ("K6", "A1"),
    }
    pads_by_net: dict[str, list[tuple[float, float, list[int]]]] = {}
    seen_anchors: set[tuple[str, float, float]] = set()
    halos = [
        (27.8, 28.6, 36.6, 34.4),
        (39.4, 23.6, 48.6, 29.9),
        (52.0, 18.6, 61.2, 24.4),
    ]
    for p in parts:
        for pnum, net in p.pins.items():
            if not net or net == "NC":
                continue
            if net == "BOARD_5V" and (p.ref, pnum) in b5v_already_trunked:
                continue
            if (p.ref, pnum) in escaped_anchors:
                vx, vy = escaped_anchors[(p.ref, pnum)]
                key = (net, round(vx, 3), round(vy, 3))
                if key not in seen_anchors:
                    seen_anchors.add(key)
                    in_halo = any(x1 <= vx <= x2 and y1 <= vy <= y2 for x1, y1, x2, y2 in halos)
                    pads_by_net.setdefault(net, []).append((vx, vy, [2] if in_halo else [1, 2]))
            else:
                bx, by = pad_lookup[(p.ref, pnum)]
                is_tht = any(
                    a[1] == net and abs(a[2] - bx) < 1e-3 and abs(a[3] - by) < 1e-3 and a[6] == "thru_hole"
                    for a in all_pads
                )
                key = (net, round(bx, 3), round(by, 3))
                if key not in seen_anchors:
                    seen_anchors.add(key)
                    pads_by_net.setdefault(net, []).append((bx, by, [0, 1, 2] if is_tht else [0]))
    for ax, ay, alayers in b5v_anchors:
        pads_by_net.setdefault("BOARD_5V", []).append((ax, ay, alayers))

    # 2. Hand-crafted isolated 2.8mm 12V ACC traces
    acc_segs = route_isolated_acc(pad_lookup)

    # 3. Obstacle-aware A* router for remaining low-current & control nets
    router = GridRouter(step=0.25)
    router.register_pads(all_pads)
    for s in usb_segs:
        router.mark_segment(s, 0.30)
    for v in usb_vias:
        router.mark_via(v, 0.28)
    for s in fanout_segs:
        router.mark_segment(s, 0.25)
    for v in fanout_vias:
        router.mark_via(v, 0.28)
    for s in pwr_segs:
        router.mark_segment(s, 0.28)
    for v in pwr_vias:
        router.mark_via(v, 0.28)
    for s in acc_segs:
        router.mark_segment(s, 2.5)

    # Direct GND vias for remaining SMD GND pads
    escaped_gnd_coords = {pad_lookup[k] for k in escaped_anchors}
    smd_gnd_vias: list[Via] = []
    smd_gnd_segs: list[Segment] = []
    existing_gnd_vias: list[tuple[float, float]] = [(v.x, v.y) for v in usb_vias + fanout_vias if v.net == "GND"]
    for _pnum, net, bx, by, bw, bh, ptype in all_pads:
        if net == "GND" and ptype == "smd":
            if any(abs(bx - ex) < 1e-3 and abs(by - ey) < 1e-3 for ex, ey in escaped_gnd_coords):
                continue
            near_v = min(existing_gnd_vias, key=lambda p: math.hypot(p[0] - bx, p[1] - by), default=None)
            if near_v and math.hypot(near_v[0] - bx, near_v[1] - by) <= 1.45:
                s = Segment(round(bx, 4), round(by, 4), round(near_v[0], 4), round(near_v[1], 4), 0.25, "F.Cu", "GND")
                smd_gnd_segs.append(s)
                router.mark_segment(s, 0.20)
                continue
            placed = False
            gnd_offsets = [
                (0, 1.2), (0, -1.2), (-1.2, 0), (1.2, 0),
                (1.0, 1.0), (-1.0, 1.0), (1.0, -1.0), (-1.0, -1.0),
                (0, 1.5), (0, -1.5), (-1.5, 0), (1.5, 0),
                (1.4, 1.0), (-1.4, 1.0), (1.4, -1.0), (-1.4, -1.0),
                (0, 1.9), (0, -1.9), (-1.9, 0), (1.9, 0),
                (1.6, 1.6), (-1.6, 1.6), (1.6, -1.6), (-1.6, -1.6),
                (0, 2.3), (0, -2.3), (-2.3, 0), (2.3, 0),
            ]
            for dx, dy in gnd_offsets:
                vx, vy = round(bx + dx, 3), round(by + dy, 3)
                if router.via_hits_smd_pad(vx, vy, 0.60, clearance=0.16):
                    continue
                if router.via_hits_tht_drill(vx, vy, 0.60, clearance=0.35):
                    continue
                if any(math.hypot(vx - ex, vy - ey) < 0.85 for ex, ey in existing_gnd_vias):
                    continue
                if any(math.hypot(vx - ex, vy - ey) < 0.70 for ex, ey in router.via_coords):
                    continue
                ix, iy = router._ix(vx), router._iy(vy)
                ok = True
                in_halo = any(x1 <= vx <= x2 and y1 <= vy <= y2 for x1, y1, x2, y2 in halos)
                for li in (0, 1, 2):
                    if li == 1 and in_halo:
                        continue
                    rad = 2 if li == 0 else 1
                    for ox in range(-rad, rad + 1):
                        for oy in range(-rad, rad + 1):
                            if abs(ox) + abs(oy) > rad + 1:
                                continue
                            cx, cy = ix + ox, iy + oy
                            if 0 <= cx < router.nx and 0 <= cy < router.ny:
                                val = router.grid[li][cy][cx]
                                if val is not None and val != "GND":
                                    ok = False
                if ok:
                    v = Via(vx, vy, 0.6, 0.3, "GND")
                    s = Segment(round(bx, 4), round(by, 4), vx, vy, 0.25, "F.Cu", "GND")
                    smd_gnd_vias.append(v)
                    smd_gnd_segs.append(s)
                    existing_gnd_vias.append((vx, vy))
                    router.mark_via(v, 0.28)
                    router.mark_segment(s, 0.22)
                    placed = True
                    break
            if not placed:
                print(f"  WARN: could not place direct GND via near ({bx:.2f}, {by:.2f})")

    pre_routed = {
        "GND", "ACC_COM", "ACC_NO", "ACC_NC",
        "CMU_DP", "CMU_DM", "PC_DP", "PC_DM", "HOST_DP", "HOST_DM",
        "M01_DP", "M01_DM", "M12_DP", "M12_DM",
        "DEV0_DP", "DEV0_DM", "DEV1_DP", "DEV1_DM", "DEV2_DP", "DEV2_DM",
        "KAC_5V_RAW", "KAC_5V", "KAC_BUS", "CMU_5V", "PC_5V", "ACTIVE_HOST_5V",
        "DEV0_VBUS", "DEV1_VBUS", "DEV2_VBUS", "NANO_5V",
    }
    power_nets = {"BOARD_5V", "KAC_BLEED_NODE", "3V3"}
    usb_ctl_nets = {
        "USB_SEL0", "USB_SEL1", "USB_EN", "HOST_SEL",
        "USB_SEL0_3V3", "USB_SEL1_3V3", "HOST_SEL_3V3", "MUX_OE_N_3V3", "MUX_OE_N_DRV",
    }

    to_route = [
        n for n in nets_sorted
        if n not in pre_routed and not n.startswith("unconnected-") and len(pads_by_net.get(n, [])) >= 2
    ]
    to_route.sort(
        key=lambda n: (
            -2 if n == "3V3" else (-1 if n == "USB_SEL1" else (0 if n in usb_ctl_nets else (1 if n in power_nets else 2))),
            len(pads_by_net[n]),
        )
    )

    failed_routes: list[str] = []
    for net in to_route:
        pts = list(pads_by_net[net])
        width = 0.45 if net in power_nets else 0.25
        pref_layer = 1 if net in power_nets else 2
        if net == "BOARD_5V":
            anchor_set = {(a[0], a[1]) for a in b5v_anchors}
            connected = [pt for pt in pts if (pt[0], pt[1]) in anchor_set]
            remaining = [pt for pt in pts if (pt[0], pt[1]) not in anchor_set]
        else:
            connected = [pts[0]]
            remaining = pts[1:]
        while remaining:
            best_pair = None
            best_d = 1e18
            for c in connected:
                for r in remaining:
                    d = math.hypot(c[0] - r[0], c[1] - r[1])
                    if d < best_d:
                        best_d = d
                        best_pair = (c, r)
            assert best_pair is not None
            c, r = best_pair
            ok = router.route_net_pair(net, c, r, width=width, preferred_layer=pref_layer)
            if not ok and width > 0.3:
                ok = router.route_net_pair(net, c, r, width=0.30, preferred_layer=pref_layer)
            if not ok:
                failed_routes.append(f"{net}: ({c[0]:.1f},{c[1]:.1f})->({r[0]:.1f},{r[1]:.1f})")
            connected.append(r)
            remaining.remove(r)

    if failed_routes:
        print("FAILED ROUTES:", failed_routes)
        raise RuntimeError(f"Failed to route {len(failed_routes)} net segments: {failed_routes}")
    print(f"Routed {len(to_route)} control/low-current nets cleanly ({len(router.segs_used)} segments, {len(router.vias_used)} vias)!")

    # GND stitching vias (avoiding obstacles, isolated B.Cu pockets & 12V ACC keepout)
    stitch_vias: list[Via] = []
    for gx in range(10, 82, 10):
        for gy in range(18, 84, 10):
            if gx >= 66 and gy >= 56:
                continue
            if (gx, gy) == (20, 68):
                continue
            ix, iy = router._ix(gx), router._iy(gy)
            free = True
            for li in (0, 1, 2):
                for ox in (-3, -2, -1, 0, 1, 2, 3):
                    for oy in (-3, -2, -1, 0, 1, 2, 3):
                        cx, cy = ix + ox, iy + oy
                        if 0 <= cx < router.nx and 0 <= cy < router.ny and router.grid[li][cy][cx] is not None:
                            free = False
                            break
                    if not free:
                        break
                if not free:
                    break
            if (
                free
                and not router.via_hits_smd_pad(float(gx), float(gy), 0.60, clearance=0.25)
                and not router.via_hits_tht_drill(float(gx), float(gy), 0.60, clearance=0.35)
            ):
                v = Via(float(gx), float(gy), 0.6, 0.3, "GND")
                stitch_vias.append(v)
                router.mark_via(v, 0.35)

    all_segs = usb_segs + fanout_segs + pwr_segs + acc_segs + smd_gnd_segs + router.segs_used
    via_dedup: dict[tuple[float, float], Via] = {}
    for v in usb_vias + fanout_vias + pwr_vias + smd_gnd_vias + router.vias_used + stitch_vias:
        key = (round(v.x, 3), round(v.y, 3))
        if key not in via_dedup or v.size > via_dedup[key].size:
            via_dedup[key] = v
    all_vias = list(via_dedup.values())

    # ---- Emit KiCad 10 4-Layer .kicad_pcb ----
    L: list[str] = []
    L.append("(kicad_pcb")
    L.append("\t(version 20241229)")
    L.append('\t(generator "pcbnew")')
    L.append('\t(generator_version "10.0")')
    L.append("\t(general\n\t\t(thickness 1.6)\n\t\t(legacy_teardrops no)\n\t)")
    L.append('\t(paper "A4")')
    L.append("\t(title_block")
    L.append('\t\t(title "Open Connect Bench USB Matrix & ACC Controller")')
    L.append('\t\t(date "2026-12-04")')
    L.append('\t\t(rev "2.0")')
    L.append('\t\t(company "Open Connect")')
    L.append("\t)")
    L.append(
        '\t(layers\n'
        '\t\t(0 "F.Cu" signal)\n\t\t(4 "In1.Cu" power)\n\t\t(6 "In2.Cu" power)\n\t\t(2 "B.Cu" signal)\n'
        '\t\t(9 "F.Adhes" user "F.Adhesive")\n\t\t(11 "B.Adhes" user "B.Adhesive")\n'
        '\t\t(13 "F.Paste" user)\n\t\t(15 "B.Paste" user)\n'
        '\t\t(5 "F.SilkS" user "F.Silkscreen")\n\t\t(7 "B.SilkS" user "B.Silkscreen")\n'
        '\t\t(1 "F.Mask" user)\n\t\t(3 "B.Mask" user)\n'
        '\t\t(17 "Dwgs.User" user "User.Drawings")\n\t\t(19 "Cmts.User" user "User.Comments")\n'
        '\t\t(21 "Eco1.User" user "User.Eco1")\n\t\t(23 "Eco2.User" user "User.Eco2")\n'
        '\t\t(25 "Edge.Cuts" user)\n\t\t(27 "Margin" user)\n'
        '\t\t(31 "F.CrtYd" user "F.Courtyard")\n\t\t(29 "B.CrtYd" user "B.Courtyard")\n'
        '\t\t(35 "F.Fab" user)\n\t\t(33 "B.Fab" user)\n\t)'
    )
    L.append(
        '\t(setup\n'
        '\t\t(stackup\n'
        '\t\t\t(layer "F.SilkS" (type "Top Silk Screen"))\n'
        '\t\t\t(layer "F.Paste" (type "Top Solder Paste"))\n'
        '\t\t\t(layer "F.Mask" (type "Top Solder Mask") (color "Green") (thickness 0.01))\n'
        '\t\t\t(layer "F.Cu" (type "copper") (thickness 0.035))\n'
        '\t\t\t(layer "dielectric 1" (type "prepreg") (thickness 0.2104) (material "FR4-7628") (epsilon_r 4.4) (loss_tangent 0.02))\n'
        '\t\t\t(layer "In1.Cu" (type "copper") (thickness 0.0152))\n'
        '\t\t\t(layer "dielectric 2" (type "core") (thickness 1.065) (material "FR4") (epsilon_r 4.6) (loss_tangent 0.02))\n'
        '\t\t\t(layer "In2.Cu" (type "copper") (thickness 0.0152))\n'
        '\t\t\t(layer "dielectric 3" (type "prepreg") (thickness 0.2104) (material "FR4-7628") (epsilon_r 4.4) (loss_tangent 0.02))\n'
        '\t\t\t(layer "B.Cu" (type "copper") (thickness 0.035))\n'
        '\t\t\t(layer "B.Mask" (type "Bottom Solder Mask") (color "Green") (thickness 0.01))\n'
        '\t\t\t(layer "B.Paste" (type "Bottom Solder Paste"))\n'
        '\t\t\t(layer "B.SilkS" (type "Bottom Silk Screen"))\n'
        '\t\t\t(copper_finish "ENIG")\n'
        '\t\t\t(dielectric_constraints yes)\n'
        '\t\t)\n'
        '\t\t(pad_to_mask_clearance 0.05)\n'
        '\t\t(allow_soldermask_bridges_in_footprints no)\n'
        '\t\t(pcbplotparams\n'
        '\t\t\t(layerselection 0x00010fc_ffffffff)\n\t\t\t(plot_on_all_layers_selection 0x0000000_00000000)\n'
        '\t\t\t(disableapertmacros no)\n\t\t\t(usegerberextensions yes)\n\t\t\t(usegerberattributes yes)\n'
        '\t\t\t(usegerberadvancedattributes yes)\n\t\t\t(creategerberjobfile yes)\n\t\t\t(svgprecision 4)\n'
        '\t\t\t(plotframeref no)\n\t\t\t(viasonmask no)\n\t\t\t(mode 1)\n\t\t\t(useauxorigin no)\n'
        '\t\t\t(plotreference yes)\n\t\t\t(plotvalue no)\n\t\t\t(plotfptext yes)\n\t\t\t(plotinvisibletext no)\n'
        '\t\t\t(subtractmaskfromsilk yes)\n\t\t\t(outputformat 1)\n\t\t\t(mirror no)\n\t\t\t(drillshape 0)\n'
        '\t\t\t(scaleselection 1)\n\t\t\t(outputdirectory "fab/gerbers/")\n'
        '\t\t)\n\t)'
    )

    L.append('\t(net 0 "")')
    for name, nid in net_ids.items():
        L.append(f'\t(net {nid} "{name}")')
    L.extend(fp_blocks)

    # Board outline (99.6 x 89.6mm)
    r, w, h = CORNER_R, BOARD_W, BOARD_H
    d = r * (1.0 - math.sqrt(0.5))
    for idx, ((x1, y1), (x2, y2)) in enumerate([((r, 0), (w - r, 0)), ((w, r), (w, h - r)), ((w - r, h), (r, h)), ((0, h - r), (0, r))]):
        L.append(f'\t(gr_line (start {x1:.4f} {y1:.4f}) (end {x2:.4f} {y2:.4f}) (stroke (width 0.10) (type solid)) (layer "Edge.Cuts") (uuid "{stable_uuid(f"edge/l/{idx}")}"))')
    for idx, (s, m, e) in enumerate([
        ((w - r, 0), (w - d, d), (w, r)),
        ((w, h - r), (w - d, h - d), (w - r, h)),
        ((r, h), (d, h - d), (0, h - r)),
        ((0, r), (d, d), (r, 0)),
    ]):
        L.append(f'\t(gr_arc (start {s[0]:.4f} {s[1]:.4f}) (mid {m[0]:.4f} {m[1]:.4f}) (end {e[0]:.4f} {e[1]:.4f}) (stroke (width 0.10) (type solid)) (layer "Edge.Cuts") (uuid "{stable_uuid(f"edge/a/{idx}")}"))')

    # Crisp F.SilkS Legends + Plug-In Arduino Nano Alignment Box
    silk_texts = [
        (43.5, 10.5, "<DEV0", 0.9),
        (68.5, 10.5, "<DEV1", 0.9),
        (92.5, 10.5, "<DEV2", 0.9),
        (8.8, 8.8, "CMU", 0.85),
        (8.8, 22.8, "PC", 0.85),
        (3.2, 36.2, "5V PWR", 0.85),
        (16.0, 88.2, "RUN", 0.8),
        (25.5, 88.2, "STBY", 0.8),
        (42.0, 88.2, "USB", 0.8),
        (52.0, 88.2, "HOST", 0.8),
        (62.0, 88.2, "ACC", 0.8),
        (81.5, 87.2, "12V ACC ISO", 0.9),
        (24.7, 70.1, "<-USB  NANO v3  ICSP->", 0.85),
        (24.7, 73.2, "OC MUX v2.0", 0.8),
        (52.5, 73.2, "U2", 0.8),
        (63.0, 73.2, "U3", 0.8),
        (93.6, 81.4, "1:COM", 0.8, 0),
        (87.10, 72.42, "2:NO", 0.8, 90),
        (93.6, 63.4, "3:NC", 0.8, 0),
        (10.4, 87.8, "PWR", 0.80, 0),
        (28.0, 56.6, "PC", 0.80, 0),
        (43.2, 56.6, "D0", 0.80, 0),
        (55.2, 56.6, "D1", 0.80, 0),
        (67.2, 56.6, "D2", 0.80, 0),
        (78.8, 56.0, "ACC", 0.80, 0),
        (98.5, 56.0, "KAC", 0.80, 90),
        (34.8, 87.8, "STAT", 0.80, 0),
    ]
    for idx, entry in enumerate(silk_texts):
        tx, ty, txt, sz = entry[0], entry[1], entry[2], entry[3]
        ang = entry[4] if len(entry) > 4 else 0
        L.append(f'\t(gr_text "{txt}" (at {tx:.2f} {ty:.2f} {ang}) (layer "F.SilkS") (uuid "{stable_uuid(f"silk/{idx}")}")')
        L.append(f"\t\t(effects (font (size {sz} {sz}) (thickness 0.15)))")
        L.append("\t)")

    # Dashed silkscreen isolation boundary + Nano USB-left outline box
    L.append(f'\t(gr_line (start 68.2 67.2) (end 68.2 89.0) (stroke (width 0.2) (type dash)) (layer "F.SilkS") (uuid "{stable_uuid("iso/silk1")}"))')
    L.append(f'\t(gr_line (start 87.4 58.2) (end 98.8 58.2) (stroke (width 0.2) (type dash)) (layer "F.SilkS") (uuid "{stable_uuid("iso/silk2")}"))')
    # Nano plug-in USB connector indicator box on left edge (x=1.5..6.0, y=66.5..73.7)
    for idx, (a, b) in enumerate([((1.5, 66.5), (5.5, 66.5)), ((5.5, 66.5), (5.5, 73.7)), ((5.5, 73.7), (1.5, 73.7)), ((1.5, 73.7), (1.5, 66.5))]):
        L.append(f'\t(gr_line (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (stroke (width 0.15) (type solid)) (layer "F.SilkS") (uuid "{stable_uuid(f"nano/usb/{idx}")}"))')

    for idx, s in enumerate(all_segs):
        nid = net_ids[s.net]
        L.append(
            f'\t(segment (start {s.x1:.4f} {s.y1:.4f}) (end {s.x2:.4f} {s.y2:.4f}) '
            f'(width {s.width:.4f}) (layer "{s.layer}") (net {nid}) (uuid "{stable_uuid(f"seg/{idx}")}"))'
        )
    for idx, v in enumerate(all_vias):
        nid = net_ids[v.net]
        L.append(
            f'\t(via (at {v.x:.4f} {v.y:.4f}) (size {v.size:.4f}) (drill {v.drill:.4f}) '
            f'(layers "F.Cu" "B.Cu") (net {nid}) (uuid "{stable_uuid(f"via/{idx}")}"))'
        )

    # 4-Layer 12V ACC Isolation Keepout Rectangle (68.2, 58.2) -> (99.4, 89.4)
    pts_iso = " ".join(f"(xy {x:.2f} {y:.2f})" for x, y in [(68.2, 58.2), (99.4, 58.2), (99.4, 89.4), (68.2, 89.4)])
    L.append(
        f'\t(zone\n\t\t(net 0)\n\t\t(net_name "")\n\t\t(layers "F.Cu" "In1.Cu" "In2.Cu" "B.Cu")\n'
        f'\t\t(uuid "{stable_uuid("zone/acc_iso_keepout")}")\n\t\t(name "ACC_12V_ISOLATION_KEEPOUT")\n'
        f'\t\t(hatch edge 0.5)\n\t\t(connect_pads (clearance 0))\n\t\t(min_thickness 0.25)\n'
        f'\t\t(keepout (tracks allowed) (vias not_allowed) (pads allowed) (copperpour not_allowed) (footprints allowed))\n'
        f'\t\t(fill (thermal_gap 0.5) (thermal_bridge_width 0.5))\n\t\t(polygon (pts {pts_iso}))\n\t)'
    )

    gnd_id = net_ids["GND"]
    gnd_pts = f"(xy 0.4 0.4) (xy {BOARD_W - 0.4:.1f} 0.4) (xy {BOARD_W - 0.4:.1f} {BOARD_H - 0.4:.1f}) (xy 0.4 {BOARD_H - 0.4:.1f})"
    for layer in ("In1.Cu", "In2.Cu", "B.Cu"):
        L.append(
            f'\t(zone\n\t\t(net {gnd_id})\n\t\t(net_name "GND")\n\t\t(layer "{layer}")\n'
            f'\t\t(uuid "{stable_uuid("zone/gnd/" + layer)}")\n\t\t(name "GND_{layer}")\n'
            f'\t\t(hatch edge 0.5)\n\t\t(priority 0)\n\t\t(connect_pads (clearance 0.25))\n'
            f'\t\t(min_thickness 0.2)\n\t\t(filled_areas_thickness no)\n'
            f'\t\t(fill yes (thermal_gap 0.35) (thermal_bridge_width 0.35))\n\t\t(polygon (pts {gnd_pts}))\n\t)'
        )

    L.append("\t(embedded_fonts no)")
    L.append(")")
    out_path.write_text("\n".join(L) + "\n")


# =============================================================================
# 3. JLCPCB Turnkey PCBA BOM + Rotation-Corrected CPL Generator
# =============================================================================


def generate_boms(parts: list[Part]) -> None:
    fab_dir = ROOT / "fab"
    fab_dir.mkdir(parents=True, exist_ok=True)

    # Group by (value, footprint, lcsc) for JLCPCB Turnkey BOM (exact JLCPCB column headers!)
    # Format expected by JLCPCB PCBA: Comment,Designator,Footprint,LCSC Part #
    groups: dict[tuple[str, str, str, str, str, str, str], list[Part]] = {}
    for p in parts:
        if not p.in_bom:
            continue
        key = (p.value, p.footprint.split(":")[-1], p.mpn, p.lcsc, p.digikey, p.jlc_type, p.jlc_mount)
        groups.setdefault(key, []).append(p)

    # 1. Primary JLCPCB PCBA Upload BOM (upload directly to https://cart.jlcpcb.com/quote!)
    #    IMPORTANT:
    #    - Excludes non-soldered clip-on jumper shunts so JLCPCB matches 100% of designators to CPL!
    #    - Grouped strictly 1 row per unique LCSC SKU so JLCPCB never flags "Multiple lines matched to the same part"!
    jlc_sku_groups: dict[tuple, list[Part]] = {}
    for p in parts:
        if not p.in_bom:
            continue
        sku_key = (p.lcsc, p.footprint.split(":")[-1], p.mpn)
        jlc_sku_groups.setdefault(sku_key, []).append(p)

    jlc_pcba_lines = ["Comment,Designator,Footprint,LCSC Part #"]
    for (lcsc, fp, mpn), plist in sorted(jlc_sku_groups.items(), key=lambda kv: kv[1][0].ref):
        refs_comma = ",".join(p.ref for p in plist)
        unique_vals = list(dict.fromkeys(p.value for p in plist))
        comment = unique_vals[0] if len(unique_vals) == 1 else mpn
        jlc_pcba_lines.append(f'"{comment}","{refs_comma}","{fp}","{lcsc}"')

    lcsc_lines = ["Comment,Designator,Footprint,Qty,LCSC Part #,Tier,Mount,MPN,Description"]
    dk_lines = ["Comment,Designator,Footprint,Qty,DigiKey Part #,MPN,Description"]
    total_board_parts = 0
    for (val, fp, mpn, lcsc, dk, tier, mount), plist in sorted(groups.items(), key=lambda kv: kv[1][0].ref):
        refs_space = " ".join(p.ref for p in plist)
        qty = len(plist)
        total_board_parts += qty
        desc = plist[0].desc.replace(",", ";")
        lcsc_lines.append(f'"{val}","{refs_space}","{fp}",{qty},"{lcsc}","{tier}","{mount}","{mpn}","{desc}"')
        dk_lines.append(f'"{val}","{refs_space}","{fp}",{qty},"{dk}","{mpn}","{desc}"')

    (fab_dir / "bom-jlcpcb-pcba.csv").write_text("\n".join(jlc_pcba_lines) + "\n")
    (fab_dir / "bom-lcsc.csv").write_text("\n".join(lcsc_lines) + "\n")
    (fab_dir / "bom-digikey.csv").write_text("\n".join(dk_lines) + "\n")

    print(f"Generated Rev 2.0 JLCPCB Turnkey BOMs ({len(jlc_sku_groups)} unique SKU PCBA lines, {total_board_parts} assembled parts) in {fab_dir}")


def main() -> int:
    parts = build_parts()
    sch_path = ROOT / "bench-usb-mux.kicad_sch"
    pcb_path = ROOT / "bench-usb-mux.kicad_pcb"

    print(f"Generating Rev 2.0 schematic: {sch_path}")
    generate_schematic(parts, sch_path)

    print(f"Generating Rev 2.0 4-layer PCB: {pcb_path}")
    generate_pcb(parts, sch_path, pcb_path)

    generate_boms(parts)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

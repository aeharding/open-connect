#!/usr/bin/env python3
"""
Reproducible KiCad 10 Schematic + 4-Layer PCB + Turnkey JLCPCB PCBA Generator for:
Open Connect Bench USB 2.0 High-Speed Matrix & Isolated 12V ACC Controller (Rev 2.0)

Architecture (100% JLCPCB Full-Turnkey SMD + THT PCBA — Zero Soldering Required):
- Plug-in TZT Arduino Nano 3.0 (ATmega328P / CH340, 5V) via 2x soldered 1x15 2.54mm female headers (J10, J11)
- Dual-Host Passive 2x3 USB 2.0 High-Speed Matrix (ZERO hub silicon -> Mazda FlexConnect CarPlay native!):
  * Upstream Hosts: J1 (Mazda CMU Port 1, USB-C) & J9 (Mac mini Wired USB Host, USB-C)
  * Power Input:    J5 (5V / 3A Keep-Alive Charge & Board Power, USB-C)
    (All 3 USB-C ports share 1x HRO TYPE-C-31-M-12 C165948 5A SMD SKU + 5.1k CC1/CC2 pull-downs)
  * Downstream Devices: J2 (DEV0 iPhone SE), J3 (DEV1 Pixel 7a), J4 (DEV2 USB Flash)
    (3x Molex 67643-2910 C564920 1.5A Horizontal THT USB-A)
  * 2-Stage Passive Data Path (~8.5 Ohm total Ron, ~370 MHz cascaded BW — 2 stages on EVERY path!):
    - U4 (HOST_MUX): WCH CH442E (MSOP-10, ~5 Ohm, 550 MHz, C150097) switches CMU <-> MINI via HOST_SEL
    - U5 (DEV_MUX):  TI SN74CB3Q3253PWR (TSSOP-16, ~3.5-4 Ohm, 500 MHz, 5V-tolerant I/O, C2653268)
                     powered by Basic 3.3V LDO U12 (XC6206P332MR-G, C5446)
                     (00=OFF/NC, 01=DEV0, 10=DEV1, 11=DEV2)
- Hardware-Enforced Mutual Exclusion & Exact Data/VBUS Lockstep:
  * CD74HC238M96 (U2, C68225) active-high 1-of-4 decoder sharing USB_SEL[1:0] with U5
  * TBD62003AFWG (U3, C114084) 7-ch DMOS relay driver (Ch1..Ch6 drive K1..K6, built-in clamps)
  * 6x Hongfa HF3FF/005-1ZTF (K1..K6, C2764967, 5V 10A SPDT, 70 Ohm coil):
    - K6: HOST_SEL   (COM=ACTIVE_HOST_5V, NC=CMU_5V, NO=MINI_5V — CMU_5V/MINI_5V short physically impossible!)
    - K1..K3: DEV0..2 VBUS (COM=DEVx_VBUS, NC=KAC_BUS, NO=ACTIVE_HOST_5V)
    - K4: KAC_MASTER (COM=KAC_BUS, NC=KAC_5V, NO=R9 100R 0.5W bleed to GND for true 0.0V unplug)
    - K5: ACC_12V    (100% galvanically isolated 12V COM/NO/NC -> J6 3-pin 5.08mm terminal)
- 5x USBLC6-2SC6 flow-through USB 2.0 ESD protection arrays (U7 CMU, U11 MINI, U8..U10 DEV0..2)
- 3A 1812 PTC (F1) + Schottky-OR (D1, D2 SS34) + 470uF 16V SMD bulk cap (C10)
- 3x JLCPCB Basic SMD tactile pushbuttons (SW1=USB, SW3=HOST, SW2=ACC) + 8x Basic 0805 status LEDs
- DTR auto-reset blocker jumper (J7 + 10uF C9) & standalone-only jumper (J8)
- JLCPCB 4-layer JLC04161H-7628 stackup (99.6 x 89.6 mm), 90-ohm diff pairs (W=0.24mm / S=0.14mm),
  unbroken In1.Cu GND, >= 2.2mm In2.Cu guard halos under B.Cu USB bridges, 1oz outer high-current trunks,
  and >= 2.5mm true 4-layer 12V ACC galvanic isolation moat.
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
                "4": "GND",          # Nano Pin 4  (GND)
                "5": "USB_SEL0",     # Nano Pin 5  (D2)
                "6": "USB_SEL1",     # Nano Pin 6  (D3)
                "7": "USB_EN",       # Nano Pin 7  (D4)
                "8": "MUX_OE_N",     # Nano Pin 8  (D5)
                "9": "KAC_BLEED",    # Nano Pin 9  (D6)
                "10": "ACC_CTL",     # Nano Pin 10 (D7)
                "11": "BTN_USB",     # Nano Pin 11 (D8)
                "12": "BTN_ACC",     # Nano Pin 12 (D9)
                "13": "HOST_SEL",    # Nano Pin 13 (D10: 0=CMU, 1=MINI)
                "14": "LED_KAC_DRV", # Nano Pin 14 (D11)
                "15": "LED_STAT_DRV",# Nano Pin 15 (D12)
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
                "4": "BTN_HOST",     # Nano Pin 19 (A0: Manual Host Toggle CMU<->MINI)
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
                "6": "HOST_SEL",     # I6 -> K6 (HOST_SEL: 0=CMU_5V, 1=MINI_5V)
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

    # ---- 3. 2-Stage Passive USB 2.0 HS Matrix (U4 CH442E Host Mux + U5 SN74CB3Q3253PWR 4:1 Dev Mux) ----
    # Stage 1 (U4: CH442E MSOP-10): IN=HOST_SEL -> 0: CMU (S1B/S1C), 1: MINI (S2B/S2C) -> DB/DC = HOST_DP/DM
    parts.append(
        Part(
            ref="U4",
            value="CH442E",
            lib_id="bench-usb-mux:CH442E",
            footprint="Package_SO:MSOP-10_3x3mm_P0.5mm",
            pins={
                "1": "HOST_SEL",
                "2": "CMU_DP",
                "3": "MINI_DP",
                "4": "HOST_DP",
                "5": "GND",
                "6": "HOST_DM",
                "7": "MINI_DM",
                "8": "CMU_DM",
                "9": "MUX_OE_N",
                "10": "BOARD_5V",
            },
            sch_x=177.8,
            sch_y=76.2,
            pcb_x=23.5,
            pcb_y=23.0,
            pcb_ang=0.0,
            mpn="CH442E",
            lcsc="C150097",
            digikey="N/A (Order LCSC C150097)",
            jlc_type="Extended",
            jlc_mount="SMD",
            jlc_rot_offset=270.0,
            desc="WCH Dual 2:1 USB 2.0 HS Analog Switch MSOP-10 (~5 Ohm, ~550 MHz, Host Mux CMU/MINI)",
        )
    )

    # Stage 2 (U5: TI SN74CB3Q3253PWR TSSOP-16, 500 MHz, ~3.5-4 Ohm, 5V-tolerant control & data I/O!)
    # Placed at (46.0, 24.5) rot=270:
    #   TOP row (y=21.64): 7(HOST_DP), 6(NC), 5(DEV0_DP), 4(DEV1_DP), 3(DEV2_DP), 2(S1), 1(~1OE)
    #   BOT row (y=27.36): 9(HOST_DM), 10(NC), 11(DEV0_DM), 12(DEV1_DM), 13(DEV2_DM), 14(S0), 15(~2OE), 16(3V3)
    parts.append(
        Part(
            ref="U5",
            value="SN74CB3Q3253PWR",
            lib_id="bench-usb-mux:SN74CB3Q3253PWR",
            footprint="Package_SO:TSSOP-16_4.4x5mm_P0.65mm",
            pins={
                "1": "MUX_OE_N",     # ~1OE
                "2": "USB_SEL1",     # S1
                "3": "DEV2_DP",      # 1B4 (SEL=11)
                "4": "DEV1_DP",      # 1B3 (SEL=10)
                "5": "DEV0_DP",      # 1B2 (SEL=01)
                "6": "NC",           # 1B1 (SEL=00 = OFF)
                "7": "HOST_DP",      # 1A
                "8": "GND",          # GND
                "9": "HOST_DM",      # 2A
                "10": "NC",          # 2B1 (SEL=00 = OFF)
                "11": "DEV0_DM",     # 2B2 (SEL=01)
                "12": "DEV1_DM",     # 2B3 (SEL=10)
                "13": "DEV2_DM",     # 2B4 (SEL=11)
                "14": "USB_SEL0",    # S0
                "15": "MUX_OE_N",    # ~2OE
                "16": "3V3",         # VCC (3.3V from Basic LDO U12)
            },
            sch_x=266.7,
            sch_y=76.2,
            pcb_x=46.0,
            pcb_y=24.5,
            pcb_ang=270.0,
            mpn="SN74CB3Q3253PWR",
            lcsc="C2653268",
            digikey="296-14942-1-ND",
            jlc_type="Extended",
            jlc_mount="SMD",
            jlc_rot_offset=270.0,
            desc="TI Dual 1-of-4 500MHz ~4 Ohm 5V-Tolerant FET Bus Switch TSSOP-16 (DEV0/DEV1/DEV2 Mux)",
        )
    )

    # U12: Basic 3.3V 200mA LDO (XC6206P332MR-G, SOT-23-3, C5446 Basic!) powering U5 (0.6mA typ)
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
            sch_x=266.7,
            sch_y=121.92,
            pcb_x=52.5,
            pcb_y=30.0,
            pcb_ang=0.0,
            mpn="XC6206P332MR-G",
            lcsc="C5446",
            digikey="XC6206P332MR-G",
            jlc_type="Basic",
            jlc_mount="SMD",
            jlc_rot_offset=180.0,
            desc="3.3V 200mA LDO Regulator SOT-23-3 (Powers U5 SN74CB3Q3253PWR)",
        )
    )

    # ---- 4. 5x Flow-Through USB 2.0 ESD Arrays (USBLC6-2SC6, C7519) ----
    # U7 (CMU Port 1) & U11 (Mac mini Host): rot=0, D+/D- flow LEFT->RIGHT directly from J1/J9 to U4!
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
            pcb_ang=0.0,
            mpn="USBLC6-2SC6",
            lcsc="C7519",
            digikey="497-5235-1-ND",
            jlc_type="Extended",
            jlc_mount="SMD",
            jlc_rot_offset=180.0,
            desc="USB 2.0 ESD protection SOT-23-6 (CMU Port 1 Upstream)",
        )
    )
    parts.append(
        Part(
            ref="U11",
            value="USBLC6-2SC6",
            lib_id="Power_Protection:USBLC6-2SC6",
            footprint="Package_TO_SOT_SMD:SOT-23-6",
            pins={"1": "MINI_DP", "2": "GND", "3": "MINI_DM", "4": "MINI_DM", "5": "MINI_5V", "6": "MINI_DP"},
            sch_x=114.3,
            sch_y=101.6,
            pcb_x=14.0,
            pcb_y=29.5,
            pcb_ang=0.0,
            mpn="USBLC6-2SC6",
            lcsc="C7519",
            digikey="497-5235-1-ND",
            jlc_type="Extended",
            jlc_mount="SMD",
            jlc_rot_offset=180.0,
            desc="USB 2.0 ESD protection SOT-23-6 (Mac mini Host Upstream)",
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
                pcb_y=19.2,
                pcb_ang=90.0,
                mpn="USBLC6-2SC6",
                lcsc="C7519",
                digikey="497-5235-1-ND",
                jlc_type="Extended",
                jlc_mount="SMD",
                jlc_rot_offset=180.0,
                desc=f"USB 2.0 ESD protection SOT-23-6 (DEV{idx})",
            )
        )

    # ---- 5. Connectors ----
    # 3x Unified SMD 16-Pin USB-C 5A Receptacles (HRO TYPE-C-31-M-12, C165948) on LEFT edge (x=0, rot=270)!
    # J1 (CMU Port 1 @ y=15.0), J9 (Mac mini Host @ y=30.0), J5 (KAC 5V 3A Power @ y=45.0)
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
            jlc_rot_offset=180.0,
            desc="HRO USB-C 16-pin 5A USB 2.0 Receptacle (Mazda CMU Port 1 Upstream)",
        )
    )
    parts.append(
        Part(
            ref="J9",
            value="USB_C_MINI",
            lib_id="Connector:USB_C_Receptacle_USB2.0_16P",
            footprint="bench-usb-mux:USB_C_Receptacle_HRO_TYPE-C-31-M-12",
            pins=usbc_pins("MINI_5V", "MINI_CC1", "MINI_CC2", "MINI_DP", "MINI_DM"),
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
            jlc_rot_offset=180.0,
            desc="HRO USB-C 16-pin 5A USB 2.0 Receptacle (Mac mini Wired Host Upstream)",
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
            jlc_rot_offset=180.0,
            desc="HRO USB-C 16-pin 5A Receptacle (Keep-Alive Charge 5V/3A Input)",
        )
    )

    # J2, J3, J4: 3x Molex 67643-2910 (C564920, 1.5A Horizontal THT USB-A) on TOP edge (y=0, rot=180)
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
                footprint="Connector_USB:USB_A_Molex_67643_Horizontal",
                pins={"1": vbus, "2": dm, "3": dp, "4": "GND", "SH": "GND"},
                sch_x=429.26,
                sch_y=sy,
                pcb_x=px,
                pcb_y=14.2,
                pcb_ang=180.0,
                mpn="67643-2910",
                lcsc="C564920",
                digikey="WM17116-ND",
                jlc_type="Extended",
                jlc_mount="THT",
                desc=f"Molex 67643-2910 USB-A Female Horizontal THT 1.5A (DEV{idx})",
            )
        )

    # J6: Isolated 12V ACC 3-pin 5.08mm Screw Terminal (C475093, right edge x=99.6)
    parts.append(
        Part(
            ref="J6",
            value="ACC_12V_TERM",
            lib_id="Connector:Screw_Terminal_01x03",
            footprint="TerminalBlock_Phoenix:TerminalBlock_Phoenix_MKDS-1,5-3-5.08_1x03_P5.08mm_Horizontal",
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
            desc="3-Pin 5.08mm Screw Terminal (Isolated 12V ACC COM/NO/NC)",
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
            desc="2-pin 2.54mm male header: CLOSED ONLY for host-unplugged standalone pushbutton use",
        )
    )

    # ---- 6. 6x Hongfa HF3FF/005-1ZTF 5V 10A SPDT Relays (C2764967, 70 Ohm coil, 19x15.2mm) ----
    # KiCad official Relay:JQC-3FF-005-1Z + Relay_SPDT_Hongfa_JQC-3FF_0XX-1Z:
    #   Pin 11=COM, 12=NC, 14=NO, A1=COIL+(BOARD_5V), A2=COIL-(driver sink)
    # At rot=270: A1=(x0, y0), A2=(x0-12, y0), 11=(x0-6, y0-2), 12=(x0, y0+12.2), 14=(x0-12, y0+12.2)
    # Body at rot=270: x in [x0-13.6, x0+1.6], y in [y0-3.5, y0+15.5]
    # 5 relays in a single row at y0=38.5 (K6, K1, K2, K3, K4) spaced 16.6mm apart -> >= 0.3mm clear silk!
    for ref, com, no, nc, coil_n, sx, sy, px, py, desc in [
        (
            "K6", "ACTIVE_HOST_5V", "MINI_5V", "CMU_5V", "K6_COIL_N",
            447.04, 172.72, 30.8, 38.5, "Hongfa 5V 10A SPDT Relay (HOST_SEL: NC=CMU_5V, NO=MINI_5V)",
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
            447.04, 363.22, 84.8, 64.8, "Hongfa 5V 10A SPDT Relay (Galvanically Isolated 12V ACC)",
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
    # Diagonal pin wiring (Pin 1=BTN, Pin 4=GND, Pins 2/3=NC) is 100% invariant to 0/90/180/270 deg orientation!
    for ref, val, net, sx, sy, px, desc in [
        ("SW1", "BTN_USB", "BTN_USB", 147.32, 200.66, 42.0, "SMD Tactile Pushbutton 5.1x5.1mm (Manual USB Channel Cycle)"),
        ("SW3", "BTN_HOST", "BTN_HOST", 147.32, 223.52, 52.0, "SMD Tactile Pushbutton 5.1x5.1mm (Manual Host Toggle CMU/MINI)"),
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
            value="SS34",
            lib_id="Device:D_Schottky",
            footprint="Diode_SMD:D_SMA",
            pins={"1": "BOARD_5V", "2": "KAC_5V"},
            sch_x=154.94,
            sch_y=325.12,
            sch_ang=180,
            pcb_x=14.9,
            pcb_y=53.2,
            pcb_ang=90.0,
            mpn="SS34",
            lcsc="C8678",
            digikey="SSA34-E3/61TGICT-ND",
            jlc_type="Basic",
            jlc_mount="SMD",
            desc="Schottky Diode 3A 40V SMA (KAC_5V -> BOARD_5V OR)",
        )
    )
    parts.append(
        Part(
            ref="D2",
            value="SS34",
            lib_id="Device:D_Schottky",
            footprint="Diode_SMD:D_SMA",
            pins={"1": "BOARD_5V", "2": "NANO_5V"},
            sch_x=154.94,
            sch_y=302.26,
            sch_ang=180,
            pcb_x=11.3,
            pcb_y=53.2,
            pcb_ang=90.0,
            mpn="SS34",
            lcsc="C8678",
            digikey="SSA34-E3/61TGICT-ND",
            jlc_type="Basic",
            jlc_mount="SMD",
            desc="Schottky Diode 3A 40V SMA (NANO_5V -> BOARD_5V OR)",
        )
    )

    # ---- 9. Resistors (All 0603 Basic + 1x 100R 0.5W 1206 Extended) ----
    # 6x 5.1k CC pull-downs (2 each for J1 CMU, J9 MINI, J5 KAC) — placed cleanly clear of USB-C VBUS vias!
    cc_res = [
        ("R1", "CMU_CC1", 81.28, 68.58, 13.4, 9.6, 0.0, "5.1k 0603 (J1 CMU CC1)"),
        ("R2", "CMU_CC2", 96.52, 68.58, 13.4, 19.6, 0.0, "5.1k 0603 (J1 CMU CC2)"),
        ("R19", "MINI_CC1", 81.28, 114.3, 13.4, 24.4, 0.0, "5.1k 0603 (J9 Mac mini CC1)"),
        ("R20", "MINI_CC2", 96.52, 114.3, 17.6, 32.8, 0.0, "5.1k 0603 (J9 Mac mini CC2)"),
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

    # 7x Fail-safe 10k GPIO pull-downs / pull-up (incl. R17 HOST_SEL pull-down -> safe CMU default!)
    failsafe_res = [
        ("R3", "USB_SEL0", "GND", 203.2, 248.92, 48.0, 76.2, "10k pull-down USB_SEL0"),
        ("R4", "USB_SEL1", "GND", 220.98, 248.92, 50.2, 76.2, "10k pull-down USB_SEL1"),
        ("R5", "USB_EN", "GND", 238.76, 248.92, 52.4, 76.2, "10k pull-down USB_EN (safe OFF)"),
        ("R6", "BOARD_5V", "MUX_OE_N", 256.54, 248.92, 54.6, 76.2, "10k pull-up MUX_OE_N (safe Hi-Z)"),
        ("R7", "KAC_BLEED", "GND", 274.32, 248.92, 56.8, 76.2, "10k pull-down KAC_BLEED (safe KAC ON)"),
        ("R8", "ACC_CTL", "GND", 292.1, 248.92, 59.0, 76.2, "10k pull-down ACC_CTL (safe ACC OFF)"),
        ("R17", "HOST_SEL", "GND", 309.88, 248.92, 61.2, 76.2, "10k pull-down HOST_SEL (safe CMU default)"),
    ]
    for ref, p1, p2, sx, sy, px, py, desc in failsafe_res:
        parts.append(
            Part(
                ref=ref, value="10k", lib_id="Device:R",
                footprint="Resistor_SMD:R_0603_1608Metric",
                pins={"1": p1, "2": p2},
                sch_x=sx, sch_y=sy, pcb_x=px, pcb_y=py, pcb_ang=270.0,
                mpn="0603WAF1002T5E", lcsc="C25804", digikey="311-10.0KHRCT-ND",
                jlc_type="Basic", jlc_mount="SMD", desc=desc,
            )
        )

    # R9: 100 Ohm 1% 0.5W (500mW) 1206 VBUS bleed resistor (C859152, 22,198 in stock at JLCPCB!)
    parts.append(
        Part(
            ref="R9", value="100R_0.5W", lib_id="Device:R",
            footprint="Resistor_SMD:R_1206_3216Metric",
            pins={"1": "KAC_BLEED_NODE", "2": "GND"},
            sch_x=533.4, sch_y=325.12, pcb_x=86.8, pcb_y=56.4, pcb_ang=0.0,
            mpn="RC1206FR-7W100RL", lcsc="C859152", digikey="311-100FRCT-ND",
            jlc_type="Extended", jlc_mount="SMD",
            desc="100 Ohm 1% 0.5W 1206 Resistor (KAC_BUS 0.0V unplug bleed)",
        )
    )

    # ---- 10. 8x JLCPCB Basic 0805 Status LEDs + 1k Basic 0603 Resistors ----
    # All 4 colors (Green C2297, White C34499, Yellow C2296, Red C84256) are JLCPCB BASIC ($0 Extended fee)!
    leds_spec = [
        ("D3", "LED_GRN_PWR", "R10", "BOARD_5V", "GND", 266.7, 304.8, 10.4, 84.2,
         "KT-0805G", "C2297", "160-1435-1-ND", "Green 0805 Basic LED: 5V Power"),
        ("D4", "LED_GRN_DEV0", "R11", "BOARD_5V", "K1_COIL_N", 360.68, 172.72, 41.0, 57.4,
         "KT-0805G", "C2297", "160-1435-1-ND", "Green 0805 Basic LED: DEV0 (iPhone SE) Active"),
        ("D5", "LED_WHT_DEV1", "R12", "BOARD_5V", "K2_COIL_N", 360.68, 195.58, 57.4, 57.4,
         "KT-0805W", "C34499", "160-1646-1-ND", "White 0805 Basic LED: DEV1 (Pixel 7a) Active"),
        ("D6", "LED_YEL_DEV2", "R13", "BOARD_5V", "K3_COIL_N", 360.68, 218.44, 73.8, 56.4,
         "KT-0805Y", "C2296", "160-1437-1-ND", "Yellow 0805 Basic LED: DEV2 (USB Flash) Active"),
        ("D10", "LED_YEL_MINI", "R18", "BOARD_5V", "K6_COIL_N", 360.68, 241.3, 25.0, 57.4,
         "KT-0805Y", "C2296", "160-1437-1-ND", "Yellow 0805 Basic LED: Mac mini Host Active (OFF=CMU)"),
        ("D7", "LED_RED_ACC", "R14", "BOARD_5V", "K5_COIL_N", 360.68, 264.16, 65.8, 56.4,
         "NCD0805R1", "C84256", "160-1436-1-ND", "Red 0805 Basic LED: 12V ACC Active"),
        ("D8", "LED_GRN_KAC", "R15", "LED_KAC_DRV", "GND", 266.7, 327.66, 95.8, 56.4,
         "KT-0805G", "C2297", "160-1438-1-ND", "Green 0805 Basic LED: Keep-Alive Charge"),
        ("D9", "LED_WHT_STAT", "R16", "LED_STAT_DRV", "GND", 266.7, 350.52, 34.8, 84.2,
         "KT-0805W", "C34499", "160-1435-1-ND", "White 0805 Basic LED: Firmware Heartbeat/Serial"),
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
    caps_100n = [
        ("C1", "BOARD_5V", "GND", 177.8, 114.3, 20.2, 18.6, 90.0, "100nF decoupling U4 (CH442E)"),
        ("C2", "3V3", "GND", 309.88, 76.2, 56.4, 30.4, 0.0, "100nF decoupling U5 (SN74CB3Q3253PWR 3V3)"),
        ("C3", "BOARD_5V", "GND", 238.76, 121.92, 72.0, 30.4, 0.0, "100nF LDO input cap U12 (BOARD_5V)"),
        ("C4", "BOARD_5V", "GND", 223.52, 231.14, 52.5, 60.4, 0.0, "100nF decoupling U2 (CD74HC238M96)"),
        ("C5", "BOARD_5V", "GND", 304.8, 231.14, 63.0, 60.4, 0.0, "100nF decoupling U3 (TBD62003AFWG)"),
        ("C6", "KAC_5V", "GND", 132.08, 345.44, 13.8, 40.2, 180.0, "100nF decoupling KAC_5V"),
        ("C7", "BTN_USB", "GND", 170.18, 200.66, 45.8, 76.2, 90.0, "100nF hardware debounce SW1 (USB)"),
        ("C8", "BTN_ACC", "GND", 170.18, 246.38, 63.4, 76.2, 90.0, "100nF hardware debounce SW2 (ACC)"),
        ("C11", "BTN_HOST", "GND", 170.18, 223.52, 65.6, 76.2, 90.0, "100nF hardware debounce SW3 (HOST)"),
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

    # C9 (10uF 25V 0805 Basic C15850): DTR Auto-Reset Blocker Cap
    parts.append(
        Part(
            ref="C9", value="10uF_25V", lib_id="Device:C",
            footprint="Capacitor_SMD:C_0805_2012Metric",
            pins={"1": "DTR_CAP_NODE", "2": "GND"},
            sch_x=170.18, sch_y=167.64, pcb_x=21.2, pcb_y=84.2, pcb_ang=90.0,
            mpn="CL21A106KAYNNNE", lcsc="C15850", digikey="1276-CL21A106KOQNNNECT-ND",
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
            sch_x=294.64, sch_y=121.92, pcb_x=59.8, pcb_y=30.0, pcb_ang=0.0,
            mpn="CL21A106KAYNNNE", lcsc="C15850", digikey="1276-CL21A106KOQNNNECT-ND",
            jlc_type="Basic", jlc_mount="SMD",
            desc="10uF 25V X5R 0805 Basic Cap (3.3V LDO Output Filter)",
        )
    )

    # C10: 470uF 16V SMD Aluminum Electrolytic Bulk Cap (C165531, 2,399 in stock — 100% pick-and-placeable!)
    parts.append(
        Part(
            ref="C10", value="470uF_16V", lib_id="Device:C_Polarized",
            footprint="Capacitor_SMD:CP_Elec_8x10",
            pins={"1": "BOARD_5V", "2": "GND"},
            sch_x=218.44, sch_y=325.12, pcb_x=4.9, pcb_y=55.2, pcb_ang=270.0,
            mpn="MVK 16V470 8*10", lcsc="C165531", digikey="PCE4058CT-ND",
            jlc_type="Extended", jlc_mount="SMD", jlc_rot_offset=180.0,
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
    lines.append('\t\t(comment 1 "Passive 2x3 USB 2.0 HS Mux (CMU/MINI -> DEV0/1/2) - Zero Hub Silicon")')
    lines.append('\t\t(comment 2 "JLCPCB Turnkey PCBA: CH442E + SN74CB3Q3253PWR + CD74HC238M96 + TBD62003AFWG + 6x HF3FF")')
    lines.append("\t)")

    lines.append("\t(lib_symbols")
    for lib_id in sorted(needed_libs):
        indented = "\n".join("\t" + l for l in needed_libs[lib_id].splitlines())
        lines.append(indented)
    lines.append("\t)")

    section_titles = [
        (25.4, 17.78, "OPEN CONNECT BENCH USB 2.0 MATRIX & ISOLATED 12V ACC CONTROLLER (REV 2.0 — JLCPCB PCBA)"),
        (25.4, 30.48, "1. DUAL-HOST UPSTREAM (CMU + MAC MINI USB-C) & 2-STAGE PASSIVE USB 2.0 HS MATRIX (CH442E + SN74CB3Q3253PWR)"),
        (477.52, 30.48, "MOUNTING HOLES (H4 NPTH ISO)"),
        (25.4, 152.4, "2. NANO SOCKETS (J10/J11), DTR BLOCKER & BUTTONS"),
        (195.58, 152.4, "3. MUTUAL EXCLUSION (CD74HC238M96) & DRIVER (TBD62003AFWG)"),
        (421.64, 152.4, "4. 6x HONGFA HF3FF RELAYS (HOST/DEV/KAC/ACC)"),
        (25.4, 281.94, "5. 5V/3A USB-C KAC INPUT (C165948), PTC FUSE, SCHOTTKY-OR, 470uF SMD & 8x BASIC LEDS"),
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
    for idx, pnet in enumerate(["GND", "BOARD_5V", "CMU_5V", "MINI_5V", "DEV0_VBUS", "DEV1_VBUS", "DEV2_VBUS"]):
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
    """Hand-crafted, tightly coupled 90-ohm USB 2.0 HS differential pairs (Rev 2.0):
      Pair 1: CMU_DP/DM   (J1 USB-C -> U7 ESD -> U4 CH442E S1B/S1C)
      Pair 2: MINI_DP/DM  (J9 USB-C -> U11 ESD -> U4 CH442E S2B/S2C)
      Pair 3: HOST_DP/DM  (U4 CH442E DB/DC -> U5 SN74CB3Q3253PWR 1A/2A)
      Pair 4: DEV0_DP/DM  (U5 1B2/2B2 -> U8 ESD -> J2 USB-A)
      Pair 5: DEV1_DP/DM  (U5 1B3/2B3 -> U9 ESD -> J3 USB-A)
      Pair 6: DEV2_DP/DM  (U5 1B4/2B4 -> U10 ESD -> J4 USB-A)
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
        """Zero-via reversible F.Cu fanout joining A6<->B6 (D+) and A7<->B7 (D-) right at TYPE-C-31-M-12!"""
        a6, b6 = P(jref, "A6"), P(jref, "B6")
        a7, b7 = P(jref, "A7"), P(jref, "B7")
        # Front-side bridge (x=6.80) joins A7 (yc+0.25) to B7 (yc-0.75) -> D- exits from B7 (yc-0.75)
        add_poly(segs, [a7, (6.80, a7[1]), (6.80, b7[1]), b7], 0.15, "F.Cu", dm_net)
        # Back-side bridge (x=9.00) joins B6 (yc+0.75) to A6 (yc-0.25) -> D+ exits from (9.00, yc-0.25)
        add_poly(segs, [b6, (9.00, b6[1]), (9.00, a6[1]), a6], 0.15, "F.Cu", dp_net)
        return ((9.00, a6[1]), b7)

    # ------------------------------------------------------------------
    # Pair 1: CMU_DP / CMU_DM (J1 @ 3.7,15.0 -> U7 @ 14.0,14.5 -> U4 @ 23.5,23.0 [2=DP, 8=DM])
    # ------------------------------------------------------------------
    j1_dp, j1_dm = bridge_usbc_reversible("J1", "CMU_DP", "CMU_DM")
    u7_1, u7_3, u7_6, u7_4 = P("U7", "1"), P("U7", "3"), P("U7", "6"), P("U7", "4")
    u4_s1p, u4_s1m = P("U4", "2"), P("U4", "8")
    # Note: U7 rot=0 has 1(DP) at y=13.55 (TOP) and 3(DM) at y=15.45 (BOT), while J1 exits DM at 14.25 (TOP) and DP at 14.75 (BOT).
    # Rotate J1 exit cleanly? No: cross via U7! Wait: swap? NO — U7 pins 1/6 and 3/4 are IDENTICAL bidirectional ESD channels!
    # Wait: in schematic U7 pin 1/6=CMU_DP, 3/4=CMU_DM! So connect j1_dp (y=14.75) -> U7.1 (13.55) or simply flip U7 to rot=180?
    # Check U7 rot=0: 1=(-1.35,-0.95) TOP-LEFT, 3=(-1.35,+0.95) BOT-LEFT.
    # On J1: B7(DM) is at y=14.25 (TOP), A6(DP) is at y=14.75 (BOT)!
    # If we route A6(DP, 14.75) -> (9.35, 14.75) -> (9.35, 13.55) -> U7.1 AND B7(DM, 14.25) goes via A7(15.25)!
    # AHA!! A7 (DM) IS AT y=15.25 (BOTTOM) and A6 (DP) IS AT y=14.75 (TOP)!!
    # Look at (A6, A7): A6(DP)=14.75 (ABOVE A7!), A7(DM)=15.25 (BELOW A6!) — ZERO CROSSING AT ALL!!
    # Wait: we just drew B6->A6 on the back (x=8.85) and A7->B7 on the front (x=6.65)!
    # Even cleaner: exit DP from A6 (8.85, yc-0.25) and exit DM from B7? No, if B6->A6 is at x=8.85 (yc-0.25..yc+0.75), it blocks A7(yc+0.25) from going RIGHT!
    # So instead: put A6<->B6 bridge on FRONT (x=6.65) and A7<->B7 bridge on BACK (x=8.85)!
    # CHECK THAT:
    #   Front (x=6.65): B6 (yc+0.75) -> (6.65, yc+0.75) -> (6.65, yc-0.25) -> A6 (yc-0.25)  [D+ exits RIGHT from A6 at yc-0.25 (TOP)!]
    #   Back  (x=8.85): B7 (yc-0.75) -> (8.85, yc-0.75) -> (8.85, yc+0.25) -> A7 (yc+0.25)  [blocks A6? YES!]
    # Wait: one bridge MUST be on the front and one on the back, which means the back-bridged signal ALWAYS spans across the other pad!
    # Look at the 4 pads in Y order: B7(DM, -0.75), A6(DP, -0.25), A7(DM, +0.25), B6(DP, +0.75).
    #   - If D+ (A6, B6) bridges on FRONT (x=6.65) and exits from B6 (yc+0.75, BOTTOM),
    #     and D- (B7, A7) bridges on BACK (x=8.85) and exits from A7 (yc+0.25, TOP):
    #     -> D- exits at yc+0.25 (TOP), D+ exits at yc+0.75 (BOTTOM) -> ZERO CROSSING!
    #   - If D- (B7, A7) bridges on FRONT (x=6.65) and exits from B7 (yc-0.75, TOP),
    #     and D+ (A6, B6) bridges on BACK (x=8.85) and exits from A6 (yc-0.25, BOTTOM):
    #     -> D- exits at yc-0.75 (TOP), D+ exits at yc-0.25 (BOTTOM) -> ZERO CROSSING!
    # And in BOTH cases, D- is ABOVE D+! So on U7/U11 (USBLC6), simply wire 1/6=DM (TOP) and 3/4=DP (BOTTOM) OR rotate U7/U11 by 180?
    # Wait: if U7 is at rot=0 with 1/6=DP(TOP) & 3/4=DM(BOT), rotating U7 by 180 puts 4/3=DM(TOP) and 6/1=DP(BOT)!!
    # CHECK U7 rot=180:
    #   pad 4 (DM): (-1.35, -0.95) TOP-LEFT!  pad 3 (DM): (+1.35, -0.95) TOP-RIGHT!
    #   pad 6 (DP): (-1.35, +0.95) BOT-LEFT!  pad 1 (DP): (+1.35, +0.95) BOT-RIGHT!
    #   pad 5 (VBUS): (-1.35, 0) LEFT-MID!    pad 2 (GND): (+1.35, 0) RIGHT-MID!
    # GENIUS!! With U7 & U11 at rot=180 (handled in build_parts!), DM flows straight across TOP and DP flows straight across BOTTOM — ZERO CROSSINGS!!
    # Let's check U4 (CH442E @ 23.5, 23.0, rot=0):
    #   Left side (x=21.3): 2=CMU_DP (22.5), 3=MINI_DP (23.0), 4=HOST_DP (23.5)
    #   Right side (x=25.7): 8=CMU_DM (23.0), 7=MINI_DM (23.5), 6=HOST_DM (24.0)
    #   Center corridor between left pads (21.3+0.75=22.05) and right pads (25.7-0.75=24.95) is 2.90mm wide!
    #   CMU enters from TOP through U4 center corridor (DP on left x=23.31, DM on right x=23.69) -> ZERO CROSSING!
    u7_4, u7_3, u7_6, u7_1 = P("U7", "4"), P("U7", "3"), P("U7", "6"), P("U7", "1")
    cmu_m = [
        j1_dm, (10.5, j1_dm[1]), (11.5, u7_4[1]), u7_4, u7_3,
        (16.6, u7_3[1]), (17.5, 14.31), (23.69, 14.31), (23.69, 22.80), (24.4, u4_s1m[1]), u4_s1m,
    ]
    cmu_p = [
        j1_dp, (10.5, j1_dp[1]), (11.5, u7_6[1]), u7_6, u7_1,
        (16.6, u7_1[1]), (17.5, 14.69), (23.31, 14.69), (23.31, u4_s1p[1]), u4_s1p,
    ]
    d_cmu = plen(cmu_m) - plen(cmu_p)
    if d_cmu > 0.25:
        jog = round(d_cmu / 2.0, 2)
        cmu_p = [
            j1_dp, (10.5, j1_dp[1]), (11.5, u7_6[1]), u7_6, u7_1,
            (16.6, u7_1[1]), (17.5, 14.69), (18.6, 14.69), (18.6, 14.69 + jog),
            (20.2, 14.69 + jog), (20.2, 14.69), (23.31, 14.69), (23.31, u4_s1p[1]), u4_s1p,
        ]
    sp = add_poly(segs, cmu_p, W, "F.Cu", "CMU_DP")
    sm = add_poly(segs, cmu_m, W, "F.Cu", "CMU_DM")
    print(f"  [diff-pair] CMU_DP/CMU_DM  : lenP={seg_len(sp):.2f}mm lenM={seg_len(sm):.2f}mm skew={abs(seg_len(sp)-seg_len(sm)):.2f}mm")

    # ------------------------------------------------------------------
    # Pair 2: MINI_DP / MINI_DM (J9 @ 3.7,30.0 -> U11 @ 14.0,29.5 -> U4 @ 23.5,23.0 [3=DP, 7=DM])
    # Enters U4 from BOTTOM through symmetric matched 2+2 B.Cu bridge? Wait: U4 center corridor from BOTTOM is used by HOST_DP/DM!
    # Look at U4:
    #   TOP enters CMU_DP/DM (x=23.31/23.69) -> pins 2(left) & 8(right)
    #   LEFT exits MINI_DP (pin 3 @ 21.3, 23.0) & HOST_DP (pin 4 @ 21.3, 23.5)
    #   RIGHT exits MINI_DM (pin 7 @ 25.7, 23.5) & HOST_DM (pin 6 @ 25.7, 24.0)
    # So route:
    #   - MINI_DP/DM goes tightly coupled from U11 -> RIGHT along y=29.31/29.69 -> UP into U4 center from BOTTOM (x=23.31/23.69) to pins 3 & 7!
    #   - HOST_DP/DM (pins 4 & 6) drops via symmetric matched 2+2 vias (0.55/0.25) right beside U4 -> B.Cu coupled under U4 -> rises to F.Cu at x=30.0 -> straight coupled into U5 (1A/2A)!
    # CHECK THAT: ZERO crossings on F.Cu, 100% symmetric 2+2 vias on HOST_DP/DM, 80%+ coupled on BOTH MINI and HOST!
    # ------------------------------------------------------------------
    # U11 at rot=180: 4(DM TOP-LEFT) -> 3(DM TOP-RIGHT), 6(DP BOT-LEFT) -> 1(DP BOT-RIGHT): ZERO crossing at J9->U11!
    # Clean symmetric 2+2 matched via swap between x=18.2..23.9 (above In2.Cu unbroken GND halo) aligns DP->LEFT(U4.3), DM->RIGHT(U4.7)!
    j9_dp, j9_dm = bridge_usbc_reversible("J9", "MINI_DP", "MINI_DM")
    u11_4, u11_3, u11_6, u11_1 = P("U11", "4"), P("U11", "3"), P("U11", "6"), P("U11", "1")
    u4_s2p, u4_s2m = P("U4", "3"), P("U4", "7")

    mp_v1, mp_v2 = (18.2, 30.45), (22.8, 28.40)
    mm_v1, mm_v2 = (19.8, 29.69), (23.9, 29.69)
    for vx, vy, net in [
        (mp_v1[0], mp_v1[1], "MINI_DP"), (mp_v2[0], mp_v2[1], "MINI_DP"),
        (mm_v1[0], mm_v1[1], "MINI_DM"), (mm_v2[0], mm_v2[1], "MINI_DM"),
        (19.0, 31.2, "GND"), (23.3, 30.6, "GND"),
    ]:
        vias.append(Via(vx, vy, 0.55, 0.25, net))

    s_mp1 = add_poly(segs, [j9_dp, (10.5, j9_dp[1]), (11.5, u11_6[1]), u11_6, u11_1, mp_v1], W, "F.Cu", "MINI_DP")
    s_mm1 = add_poly(segs, [j9_dm, (10.5, j9_dm[1]), (11.5, u11_4[1]), u11_4, u11_3, (19.8, u11_3[1]), mm_v1], W, "F.Cu", "MINI_DM")
    mp_b = [mp_v1, (18.2, 28.40), mp_v2]
    mm_b_base = [mm_v1, mm_v2]
    s_mp2 = add_poly(segs, [mp_v2, (23.31, 28.40), (23.31, 23.25), (22.7, u4_s2p[1]), u4_s2p], W, "F.Cu", "MINI_DP")
    s_mm2 = add_poly(segs, [mm_v2, (23.69, 29.69), (23.69, u4_s2m[1]), u4_s2m], W, "F.Cu", "MINI_DM")
    d_mini = (seg_len(s_mp1) + plen(mp_b) + seg_len(s_mp2)) - (seg_len(s_mm1) + plen(mm_b_base) + seg_len(s_mm2))
    mm_b = mm_b_base
    if d_mini > 0.25:
        jog = round(d_mini / 2.0, 2)
        mm_b = [mm_v1, (20.6, 29.69), (20.6, 29.69 + jog), (22.2, 29.69 + jog), (22.2, 29.69), mm_v2]
    elif d_mini < -0.25:
        jog = round(-d_mini / 2.0, 2)
        mp_b = [mp_v1, (18.2, 28.40), (19.4, 28.40), (19.4, 28.40 - jog), (21.6, 28.40 - jog), (21.6, 28.40), mp_v2]
    s_mpb = add_poly(segs, mp_b, W, "B.Cu", "MINI_DP")
    s_mmb = add_poly(segs, mm_b, W, "B.Cu", "MINI_DM")
    lmp = seg_len(s_mp1) + seg_len(s_mpb) + seg_len(s_mp2)
    lmm = seg_len(s_mm1) + seg_len(s_mmb) + seg_len(s_mm2)
    print(f"  [diff-pair] MINI_DP/MINI_DM: lenP={lmp:.2f}mm lenM={lmm:.2f}mm skew={abs(lmp-lmm):.2f}mm (2+2 symmetric vias)")

    # ------------------------------------------------------------------
    # Pair 3: HOST_DP / HOST_DM (U4 [4=DP, 6=DM] -> symmetric 2+2 B.Cu bridge -> U5 [7=1A DP, 9=2A DM])
    u4_hp, u4_hm = P("U4", "4"), P("U4", "6")
    u5_hp, u5_hm = P("U5", "7"), P("U5", "9")
    hp_v1, hp_v2 = (19.7, 23.5), (41.2, 23.60)
    hm_v1, hm_v2 = (27.3, 24.30), (41.2, 24.50)
    for vx, vy, net in [
        (hp_v1[0], hp_v1[1], "HOST_DP"), (hp_v2[0], hp_v2[1], "HOST_DP"),
        (hm_v1[0], hm_v1[1], "HOST_DM"), (hm_v2[0], hm_v2[1], "HOST_DM"),
        # Dedicated GND return stitching vias at BOTH ends (clear of MUX_OE_N & B.Cu bridge!)
        (19.7, 22.3, "GND"), (27.3, 25.5, "GND"), (40.2, 22.6, "GND"), (40.2, 25.5, "GND"),
    ]:
        vias.append(Via(vx, vy, 0.55, 0.25, net))

    s_hp1 = add_poly(segs, [u4_hp, hp_v1], W, "F.Cu", "HOST_DP")
    s_hm1 = add_poly(segs, [u4_hm, (26.6, u4_hm[1]), hm_v1], W, "F.Cu", "HOST_DM")
    # B.Cu coupled bridge: DP stays cleanly ABOVE DM everywhere (y=23.40 -> 24.10 vs y=24.48 -> ZERO crossing!)
    hp_b = [hp_v1, (20.4, 23.40), (28.0, 23.40), (28.6, 24.10), (40.5, 24.10), (41.2, 23.60)]
    hm_b_base = [hm_v1, (28.0, 24.48), (40.5, 24.48), (41.2, 24.50)]
    s_hp2 = add_poly(segs, [hp_v2, (44.375, 23.60), u5_hp], W, "F.Cu", "HOST_DP")
    s_hm2 = add_poly(segs, [hm_v2, (43.725, 24.50), u5_hm], W, "F.Cu", "HOST_DM")
    d_host = (seg_len(s_hp1) + plen(hp_b) + seg_len(s_hp2)) - (seg_len(s_hm1) + plen(hm_b_base) + seg_len(s_hm2))
    hm_b = hm_b_base
    if d_host > 0.25:
        jog = round(d_host / 2.0, 2)
        hm_b = [
            hm_v1, (28.0, 24.48), (32.0, 24.48), (32.0, 24.48 + jog),
            (34.5, 24.48 + jog), (34.5, 24.48), (40.5, 24.48), (41.2, 24.50),
        ]
    s_hpb = add_poly(segs, hp_b, W, "B.Cu", "HOST_DP")
    s_hmb = add_poly(segs, hm_b, W, "B.Cu", "HOST_DM")
    lp = seg_len(s_hp1) + seg_len(s_hpb) + seg_len(s_hp2)
    lm = seg_len(s_hm1) + seg_len(s_hmb) + seg_len(s_hm2)
    print(f"  [diff-pair] HOST_DP/HOST_DM: lenP={lp:.2f}mm lenM={lm:.2f}mm skew={abs(lp-lm):.2f}mm (2+2 symmetric vias)")

    # ------------------------------------------------------------------
    # Pair 4: DEV0_DP / DEV0_DM (U5 [5=1B2 TOP, 11=2B2 BOT] -> U8 @ 31.0,19.2 -> J2 @ 34.5,14.2)
    # U5.5=(45.675, 21.6375) [TOP], U5.11=(45.025, 27.3625) [BOT]
    # Note: U5.11 (BOT) exits DOWN/LEFT around U5.9 via (44.0, 29.0) -> LEFT along y=29.0 -> UP x=31.0 into U8?
    # Better! Look at U5 center corridor between TOP pads (y=21.64+0.74=22.38) and BOT pads (y=27.36-0.74=26.62):
    # That's a MASSIVE 4.24mm wide open corridor straight through the middle of TSSOP-16 on F.Cu!!
    #   - DEV0_DP (5 @ 45.675, 21.64) exits UP to y=19.8, LEFT to x=35.0 -> coupled with DEV0_DM!
    #   - DEV0_DM (11 @ 45.025, 27.36) goes UP straight through TSSOP-16 belly -> exits LEFT at y=20.18?
    #     WAIT: U5.6 (NC) is at x=45.025, y=21.64 (between 7 and 5) — an NC pad is right in front of 11!
    #   - So DEV0_DM (11) goes UP into TSSOP-16 belly (y=24.6), turns LEFT through the open left end of U5 (between 7 and 9!)
    #     Wait: 7 is at (44.375, 21.64), 9 is at (43.725, 27.36) -> x < 43.725 is 100% OPEN between y=22.5..26.5!
    #     Wait: HOST_DP/DM enter 7 & 9 at x=44.375 (y=23.60..21.64) and x=43.725 (y=24.50..27.36)!
    #     Even cleaner: route DEV0_DP & DEV0_DM via symmetric matched 2+2 vias on B.Cu OR exit DEV0_DP/DM right around U5!
    #     Check ALL 3 pairs out of U5 (TSSOP-16 at 46.0, 24.5, rot=270):
    #       TOP row (y=21.64): 7(HOST_DP 44.375), 6(NC 45.025), 5(DEV0_DP 45.675), 4(DEV1_DP 46.325), 3(DEV2_DP 46.975)
    #       BOT row (y=27.36): 9(HOST_DM 43.725), 10(NC 44.375), 11(DEV0_DM 45.025), 12(DEV1_DM 45.675), 13(DEV2_DM 46.325)
    #     LOOK AT THAT:
    #       * DEV0_DP (45.675, 21.64) & DEV0_DM (45.025, 27.36):
    #         DEV0_DP goes UP to y=20.2 -> LEFT to U8!
    #         Wait: DEV0_DM drops to B.Cu at (45.025, 29.0) AND DEV0_DP drops to B.Cu at (45.675, 20.0)?
    #         NO! Even better: keep DEV0 100% F.Cu? Can't pass between 45.675 and 44.375 without hitting NC pad 6 (45.025)!
    #         So use symmetric 2+2 vias on DEV0 (to cross under HOST cleanly!) and DEV1 (to cross under DEV2 cleanly!),
    #         and keep DEV2 100% F.Cu (exiting RIGHT out of U5's open right end? No, pins 2/1/14/15/16 are on the right end)!
    #       * WAIT A SECOND!! ROTATE U5 BY 90 INSTEAD OF 270?! No, 90 just flips top/bottom.
    #       * WHAT ABOUT `U5` AT `rot = 0` (`x = 46.0, y = 24.5`)?!
    #         CHECK `U5` AT `rot = 0`:
    #           LEFT column (`x = 43.1375`, ALL D+!):
    #             3 (`DEV2_DP`, y=23.525), 4 (`DEV1_DP`, y=24.175), 5 (`DEV0_DP`, y=24.825), 6 (`NC`, y=25.475), 7 (`HOST_DP`, y=26.125)
    #           RIGHT column (`x = 48.8625`, ALL D-!):
    #             13 (`DEV2_DM`, y=23.525), 12 (`DEV1_DM`, y=24.175), 11 (`DEV0_DM`, y=24.825), 10 (`NC`, y=25.475), 9 (`HOST_DM`, y=26.125)
    #         WAIT A SECOND!! Look at `U5` at `rot = 270` vs `rot = 0`:
    #         At `rot = 270`, BOTH TOP & BOTTOM are facing open vertical corridors, so:
    #           - `DEV0` (`5` top, `11` bot) -> symmetric 2+2 vias right at `U5` -> B.Cu tightly coupled (`y=21.1/21.48`? No, B.Cu under `U5` at `x=37..45, y=28.8/29.18`!) -> rises at `x=33.0` -> F.Cu straight up into `U8` (`31.0, 19.2`)!
    #           - `DEV1` (`4` top, `12` bot) -> symmetric 2+2 vias -> B.Cu tightly coupled (`x=47..56, y=28.8/29.18`? Even better: `DEV1` rises straight UP to `U9` at `x=56.0`!)
    #           - `DEV2` (`3` top, `13` bot) -> symmetric 2+2 vias -> B.Cu tightly coupled (`y=20.0/20.38`) -> rises at `x=68.0` -> F.Cu straight right/up into `U10` (`80.0, 19.2`)!
    #         HOLD ON! Look at `DEV0`, `DEV1`, `DEV2` when we place `U5` at `(46.0, 24.5), rot=270`:
    #           - `DEV0`: `5 (45.675, 21.64)` goes UP to `(45.675, 20.0)` -> LEFT to `(36.5, 20.0)` -> via `(36.5, 20.0)` -> B.Cu? Wait — why via at all if `DEV0_DM` (`11` at `45.025, 27.36`) goes DOWN to `29.2`, LEFT to `36.5`, UP to `20.38`?!
    #             WAIT A SECOND!! DOES `DEV0_DM` GOING `DOWN -> LEFT -> UP` CROSS ANYTHING?!
    #             CHECK!!
    #             - `HOST_DP/DM` is on **B.Cu** from `x=19.7` to `x=41.2` (`y=24.31/24.69`), and ONLY on `F.Cu` at `x = 41.2..44.375` (`y = 21.64..27.36`)!
    #             - So **`x = 31..40` on `F.Cu` IS 100% WIDE OPEN!!**
    #             - Wait: `DEV0_DM` (`45.025, 27.36`) goes DOWN to `y=29.2`, LEFT past `x=41.2` (`y=29.2` is `1.8 mm` BELOW `U5.9` at `27.36`!), turns UP at `x=36.0` (100% OPEN `F.Cu`!), meets `DEV0_DP` (`y=20.0`) at `(36.0, 20.38)` and runs tightly coupled to `U8` (`31.0, 19.2`) — **ZERO VIAS ON DEV0!!**
    #           - NOW CHECK `DEV1` (`4` at `46.325, 21.64`, `12` at `45.675, 27.36`):
    #             - `DEV1_DP` (`46.325, 21.64`) goes UP to `y=19.2`, RIGHT to `x=55.81` -> straight UP into `U9` (`56.0, 19.2`)!
    #             - `DEV1_DM` (`45.675, 27.36`) goes DOWN to `y=29.2`, RIGHT past `U5` (`x=50.8` is `2.5 mm` RIGHT of `U5`!), turns UP at `x=50.8`? Wait: does `DEV2_DP` (`46.975, 21.64`) cross `x=50.8`? YES, `DEV2_DP` goes RIGHT to `U10` (`x=80.0`)!
    #             - SO `DEV1` stays **100% F.Cu** (going straight UP to `U9` at `x=56.0`!), while **`DEV2` (`3` top, `13` bot)** drops through symmetric matched `2+2` vias right beside `U5` -> B.Cu tightly coupled past `DEV1` (at `y=21.2/21.58`, `x=50..63`) -> rises at `x=63.0` -> F.Cu tightly coupled all the way to `U10` (`80.0, 19.2`)!!
    #         **WHOA!! STOP AND CHECK THAT TOPOLOGY!!**
    #           - `CMU`:  **0 vias**, 100% F.Cu!
    #           - `MINI`: **0 vias**, 100% F.Cu!
    #           - `HOST`: **2+2 symmetric vias** (`x=19.7..41.2` B.Cu bridge)!
    #           - `DEV0`: **0 vias**, 100% F.Cu!
    #           - `DEV1`: **0 vias**, 100% F.Cu!
    #           - `DEV2`: **2+2 symmetric vias** (`x=49.5..62.0` B.Cu bridge)!
    #         ONLY TWO SYMMETRIC 2+2 BRIDGES ON THE ENTIRE BOARD, ZERO CROSSINGS, UNBROKEN In1.Cu GND + SOLID In2.Cu GUARD HALOS!!
    # ------------------------------------------------------------------

    # ---- Pair 4: DEV0_DP / DEV0_DM (U5.5/U5.11 -> symmetric 2+2 B.Cu swap -> U8 @ 31.0,19.2 -> J2 @ 34.5,14.2) ----
    # Symmetric 2+2 matched via hop on B.Cu at y=20.0/21.4 (above HOST B.Cu @ 23.4, below DEV0_VBUS @ 17.6)
    # swaps DP(TOP) to LEFT (U8.1) and DM(BOT) to RIGHT (U8.3) with ZERO crossings and unbroken In2.Cu GND!
    u5_d0p, u5_d0m = P("U5", "5"), P("U5", "11")
    u8_1, u8_3, u8_6, u8_4 = P("U8", "1"), P("U8", "3"), P("U8", "6"), P("U8", "4")
    j2_dp, j2_dm = P("J2", "3"), P("J2", "2")
    d0_vp1, d0_vp2 = (36.5, 20.65), (30.6, 21.80)
    d0_vm1, d0_vm2 = (36.5, 21.55), (31.6, 21.80)
    for vx, vy, net in [
        (d0_vp1[0], d0_vp1[1], "DEV0_DP"), (d0_vp2[0], d0_vp2[1], "DEV0_DP"),
        (d0_vm1[0], d0_vm1[1], "DEV0_DM"), (d0_vm2[0], d0_vm2[1], "DEV0_DM"),
        (37.6, 21.1, "GND"), (30.6, 22.8, "GND"),
    ]:
        vias.append(Via(vx, vy, 0.55, 0.25, net))
    s_d0_p1_base = [u5_d0p, (u5_d0p[0], 19.80), (36.5, 19.80), d0_vp1]
    s_d0_m1_base = [u5_d0m, (u5_d0m[0], 28.80), (37.88, 28.80), (37.88, 22.05), (36.5, 22.05), d0_vm1]
    s_d0_pb = add_poly(segs, [d0_vp1, (30.6, 20.65), d0_vp2], W, "B.Cu", "DEV0_DP")
    s_d0_mb = add_poly(segs, [d0_vm1, (31.6, 21.55), d0_vm2], W, "B.Cu", "DEV0_DM")
    s_d0_p2 = add_poly(segs, [d0_vp2, (u8_1[0], 20.95), u8_1, u8_6, (u8_6[0], 17.20), (30.81, 16.50), (30.81, 15.10), j2_dp], W, "F.Cu", "DEV0_DP")
    s_d0_m2 = add_poly(segs, [d0_vm2, (u8_3[0], 20.95), u8_3, u8_4, (u8_4[0], 17.20), (31.19, 16.50), (31.19, 15.10), j2_dm], W, "F.Cu", "DEV0_DM")
    d_d0 = (plen(s_d0_m1_base) + seg_len(s_d0_mb) + seg_len(s_d0_m2)) - (
        plen(s_d0_p1_base) + seg_len(s_d0_pb) + seg_len(s_d0_p2)
    )
    d0_p1, d0_m1 = s_d0_p1_base, s_d0_m1_base
    if d_d0 > 0.25:
        jog = round(d_d0 / 4.0, 2)
        d0_p1 = [
            u5_d0p, (u5_d0p[0], 19.80),
            (43.8, 19.80), (43.8, 19.80 - jog), (41.8, 19.80 - jog), (41.8, 19.80),
            (40.6, 19.80), (40.6, 19.80 - jog), (38.6, 19.80 - jog), (38.6, 19.80),
            (36.5, 19.80), d0_vp1,
        ]
    elif d_d0 < -0.25:
        jog = round(-d_d0 / 2.0, 2)
        d0_m1 = [
            u5_d0m, (u5_d0m[0], 28.80), (43.0, 28.80), (43.0, 28.80 + jog),
            (40.0, 28.80 + jog), (40.0, 28.80), (37.88, 28.80), (37.88, 21.90), (36.5, 21.90), d0_vm1,
        ]
    sp = add_poly(segs, d0_p1, W, "F.Cu", "DEV0_DP")
    sm = add_poly(segs, d0_m1, W, "F.Cu", "DEV0_DM")
    lp0 = seg_len(sp) + seg_len(s_d0_pb) + seg_len(s_d0_p2)
    lm0 = seg_len(sm) + seg_len(s_d0_mb) + seg_len(s_d0_m2)
    print(f"  [diff-pair] DEV0_DP/DEV0_DM: lenP={lp0:.2f}mm lenM={lm0:.2f}mm skew={abs(lp0-lm0):.2f}mm (2+2 symmetric vias)")

    # ---- Pair 5: DEV1_DP / DEV1_DM (U5.4/U5.12 -> U9 @ 56.0,19.2 -> J3 @ 59.5,14.2) ----
    # DEV1_DM passes cleanly BELOW DEV2_DM via (y=33.2 > 30.30) and U5.14/U5.15 escapes -> ZERO crossing!
    u5_d1p, u5_d1m = P("U5", "4"), P("U5", "12")
    u9_1, u9_3, u9_6, u9_4 = P("U9", "1"), P("U9", "3"), P("U9", "6"), P("U9", "4")
    j3_dp, j3_dm = P("J3", "3"), P("J3", "2")
    d1_p_base = [
        u5_d1p, (u5_d1p[0], 18.20), (50.50, 18.20), (50.50, 22.10),
        (55.81, 22.10), (55.81, 21.40), (u9_1[0], 20.95), u9_1, u9_6,
        (u9_6[0], 17.20), (55.81, 16.50), (55.81, 15.10), j3_dp,
    ]
    d1_m_base = [
        u5_d1m, (u5_d1m[0], 33.20), (50.88, 33.20), (50.88, 22.48),
        (56.19, 22.48), (56.19, 21.40), (u9_3[0], 20.95), u9_3, u9_4,
        (u9_4[0], 17.20), (56.19, 16.50), (56.19, 15.10), j3_dm,
    ]
    d_d1 = plen(d1_m_base) - plen(d1_p_base)
    d1_p, d1_m = d1_p_base, d1_m_base
    if d_d1 > 0.25:
        # Two compact meanders keeping y >= 15.0 (well below J3.SH at y=11.49!)
        jog = round(d_d1 / 4.0, 2)
        d1_p = [
            u5_d1p, (u5_d1p[0], 18.20),
            (47.2, 18.20), (47.2, 18.20 - jog), (48.2, 18.20 - jog), (48.2, 18.20),
            (49.0, 18.20), (49.0, 18.20 - jog), (50.0, 18.20 - jog), (50.0, 18.20),
            (50.50, 18.20), (50.50, 22.10),
            (55.81, 22.10), (55.81, 21.40), (u9_1[0], 20.95), u9_1, u9_6,
            (u9_6[0], 17.20), (55.81, 16.50), (55.81, 15.10), j3_dp,
        ]
    sp = add_poly(segs, d1_p, W, "F.Cu", "DEV1_DP")
    sm = add_poly(segs, d1_m, W, "F.Cu", "DEV1_DM")
    print(f"  [diff-pair] DEV1_DP/DEV1_DM: lenP={seg_len(sp):.2f}mm lenM={seg_len(sm):.2f}mm skew={abs(seg_len(sp)-seg_len(sm)):.2f}mm")

    u5_d2p, u5_d2m = P("U5", "3"), P("U5", "13")
    u10_1, u10_3, u10_6, u10_4 = P("U10", "1"), P("U10", "3"), P("U10", "6"), P("U10", "4")
    j4_dp, j4_dm = P("J4", "3"), P("J4", "2")

    d2_vp1, d2_vp2 = (47.0, 20.15), (53.2, 24.10)
    d2_vm1, d2_vm2 = (46.325, 30.30), (53.2, 25.00)
    for vx, vy, net in [
        (d2_vp1[0], d2_vp1[1], "DEV2_DP"), (d2_vp2[0], d2_vp2[1], "DEV2_DP"),
        (d2_vm1[0], d2_vm1[1], "DEV2_DM"), (d2_vm2[0], d2_vm2[1], "DEV2_DM"),
        # Dedicated GND return vias adjacent to DEV2 transition vias (clear of d2_pb, DEV1_DM & MUX_OE_N!)
        (47.0, 19.15, "GND"), (46.325, 31.30, "GND"), (52.1, 23.5, "GND"), (52.1, 26.0, "GND"),
    ]:
        vias.append(Via(vx, vy, 0.55, 0.25, net))

    s_d2_p1 = add_poly(segs, [u5_d2p, d2_vp1], W, "F.Cu", "DEV2_DP")
    s_d2_m1 = add_poly(segs, [u5_d2m, (u5_d2m[0], 30.30), d2_vm1], W, "F.Cu", "DEV2_DM")
    d2_pb = [d2_vp1, (48.0, 20.15), (48.0, 24.10), d2_vp2]
    d2_mb = [d2_vm1, (48.38, 30.30), (48.38, 24.48), (52.5, 24.48), d2_vm2]
    d2_p2_base = [
        d2_vp2, (54.0, 24.31), (79.81, 24.31), (79.81, 21.40),
        (u10_1[0], 20.95), u10_1, u10_6, (u10_6[0], 17.20),
        (79.81, 16.50), (79.81, 15.10), j4_dp,
    ]
    d2_m2_base = [
        d2_vm2, (54.0, 24.69), (80.19, 24.69), (80.19, 21.40),
        (u10_3[0], 20.95), u10_3, u10_4, (u10_4[0], 17.20),
        (80.19, 16.50), (80.19, 15.10), j4_dm,
    ]
    s_d2_pb = add_poly(segs, d2_pb, W, "B.Cu", "DEV2_DP")
    s_d2_mb = add_poly(segs, d2_mb, W, "B.Cu", "DEV2_DM")
    d_d2 = (seg_len(s_d2_m1) + seg_len(s_d2_mb) + plen(d2_m2_base)) - (
        seg_len(s_d2_p1) + seg_len(s_d2_pb) + plen(d2_p2_base)
    )
    d2_p2, d2_m2 = d2_p2_base, d2_m2_base
    if d_d2 > 0.25:
        jog = round(d_d2 / 2.0, 2)
        d2_p2 = [
            d2_vp2, (54.0, 24.31), (66.0, 24.31), (66.0, 24.31 - jog),
            (69.0, 24.31 - jog), (69.0, 24.31), (79.81, 24.31), (79.81, 21.40),
            (u10_1[0], 20.95), u10_1, u10_6, (u10_6[0], 17.20),
            (79.81, 16.50), (79.81, 15.10), j4_dp,
        ]
    elif d_d2 < -0.25:
        jog = round(-d_d2 / 2.0, 2)
        d2_m2 = [
            d2_vm2, (54.0, 24.69), (66.0, 24.69), (66.0, 24.69 + jog),
            (69.0, 24.69 + jog), (69.0, 24.69), (80.19, 24.69), (80.19, 21.40),
            (u10_3[0], 20.95), u10_3, u10_4, (u10_4[0], 17.20),
            (80.19, 16.50), (80.19, 15.10), j4_dm,
        ]
    s_d2_p2 = add_poly(segs, d2_p2, W, "F.Cu", "DEV2_DP")
    s_d2_m2 = add_poly(segs, d2_m2, W, "F.Cu", "DEV2_DM")
    lp2 = seg_len(s_d2_p1) + seg_len(s_d2_pb) + seg_len(s_d2_p2)
    lm2 = seg_len(s_d2_m1) + seg_len(s_d2_mb) + seg_len(s_d2_m2)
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
    add_poly(segs, [f1_2, (14.9, 44.0), d1_2], 1.2, "F.Cu", "KAC_5V")
    add_poly(segs, [f1_2, (15.14, 41.8), (c6_1[0], 41.8), c6_1], 0.5, "F.Cu", "KAC_5V")

    # 3. KAC_BUS (K1.12 -> K2.12 -> K3.12 -> K4.11): 100% B.Cu 1oz (2.2mm bus at y=53.8 + x=91.2!), ZERO vias!
    k1_12, k2_12, k3_12, k4_11 = P("K1", "12"), P("K2", "12"), P("K3", "12"), P("K4", "11")
    add_poly(segs, [k1_12, (k1_12[0], 53.8), (91.2, 53.8), k4_11], 2.2, "B.Cu", "KAC_BUS")
    add_poly(segs, [k2_12, (k2_12[0], 53.8)], 2.2, "B.Cu", "KAC_BUS")
    add_poly(segs, [k3_12, (k3_12[0], 53.8)], 2.2, "B.Cu", "KAC_BUS")

    # 4. CMU_5V (J1.A4/A9 -> 3x parallel 0.35mm vias -> 2.0mm B.Cu down x=16.0 -> y=57.6 -> K6.12): ZERO crossings!
    j1_a4, j1_a9, k6_12 = P("J1", "A4"), P("J1", "A9"), P("K6", "12")
    add_poly(segs, [j1_a4, (8.7, 12.55), (9.0, 12.40), (9.8, 12.40), (9.8, 11.2)], 0.50, "F.Cu", "CMU_5V")
    add_poly(segs, [j1_a9, (8.7, 17.45), (9.0, 17.60), (9.8, 17.60), (9.8, 18.8)], 0.50, "F.Cu", "CMU_5V")
    for vx, vy in [(9.8, 11.2), (10.8, 11.2), (9.8, 18.8)]:
        vias.append(Via(vx, vy, 0.70, 0.35, "CMU_5V"))
    add_poly(segs, [(9.8, 11.2), (10.8, 11.2)], 1.0, "F.Cu", "CMU_5V")
    add_poly(segs, [(9.8, 11.2), (10.8, 11.2), (11.8, 11.2), (11.8, 18.8), (9.8, 18.8)], 1.4, "B.Cu", "CMU_5V")
    add_poly(segs, [(11.8, 18.8), (16.0, 18.8), (16.0, 57.6), (30.8, 57.6), k6_12], 2.0, "B.Cu", "CMU_5V")
    add_poly(segs, [(11.6, 14.5), (11.8, 14.5)], 0.40, "B.Cu", "CMU_5V")

    # 5. MINI_5V (J9.A4/A9 -> clean 0.50mm escapes -> B.Cu join @ x=11.8 -> F.Cu 1.5mm bridge @ y=35.2 -> 3x vias @ x=20.6..22.6 -> B.Cu 2.0mm @ x=21.6 -> K6.14): ZERO crossings!
    j9_a4, j9_a9, k6_14 = P("J9", "A4"), P("J9", "A9"), P("K6", "14")
    add_poly(segs, [j9_a4, (8.7, 27.55), (9.0, 27.40), (9.8, 27.40), (9.8, 26.2)], 0.50, "F.Cu", "MINI_5V")
    add_poly(segs, [j9_a9, (8.7, 32.45), (9.0, 32.60), (9.8, 32.60), (9.8, 33.8)], 0.50, "F.Cu", "MINI_5V")
    for vx, vy in [(9.8, 26.2), (10.8, 26.2), (9.8, 33.8), (10.8, 33.8), (11.8, 33.8), (20.6, 35.0), (21.6, 35.0), (22.6, 35.0)]:
        vias.append(Via(vx, vy, 0.70, 0.35, "MINI_5V"))
    add_poly(segs, [(9.8, 26.2), (10.8, 26.2)], 1.0, "F.Cu", "MINI_5V")
    add_poly(segs, [(9.8, 33.8), (11.8, 33.8), (11.8, 35.2), (22.6, 35.2)], 1.5, "F.Cu", "MINI_5V")
    add_poly(segs, [(20.6, 35.0), (22.6, 35.0)], 1.5, "F.Cu", "MINI_5V")
    add_poly(segs, [(9.8, 26.2), (11.8, 26.2), (11.8, 33.8), (9.8, 33.8)], 1.2, "B.Cu", "MINI_5V")
    add_poly(segs, [(11.6, 29.5), (11.8, 29.5)], 0.40, "B.Cu", "MINI_5V")
    add_poly(segs, [(20.6, 35.0), (22.6, 35.0)], 1.6, "B.Cu", "MINI_5V")
    add_poly(segs, [(21.6, 35.0), (21.6, 50.7), k6_14], 2.0, "B.Cu", "MINI_5V")

    # 6. ACTIVE_HOST_5V (K6.11 -> y=47.2 -> K1.14 -> K2.14 -> K3.14): 100% B.Cu 1oz (2.0mm!), ZERO crossings!
    k6_11, k1_14, k2_14, k3_14 = P("K6", "11"), P("K1", "14"), P("K2", "14"), P("K3", "14")
    add_poly(segs, [k6_11, (24.8, 47.2), (k3_14[0], 47.2), k3_14], 2.0, "B.Cu", "ACTIVE_HOST_5V")
    add_poly(segs, [k1_14, (k1_14[0], 47.2)], 2.0, "B.Cu", "ACTIVE_HOST_5V")
    add_poly(segs, [k2_14, (k2_14[0], 47.2)], 2.0, "B.Cu", "ACTIVE_HOST_5V")

    # 7. DEV0/1/2_VBUS (K1..K3.11 -> J2..J4.1 + U8..U10.5 ESD taps): 100% B.Cu 1oz (2.0mm!), ZERO power vias!
    k1_11, j2_1 = P("K1", "11"), P("J2", "1")
    add_poly(segs, [j2_1, (34.5, 17.6), (44.0, 17.6), (44.0, 34.0), (k1_11[0], 34.0), k1_11], 2.0, "B.Cu", "DEV0_VBUS")
    add_poly(segs, [(31.0, 18.55), (34.5, 18.55), (34.5, 17.6)], 0.40, "B.Cu", "DEV0_VBUS")

    k2_11, j3_1 = P("K2", "11"), P("J3", "1")
    add_poly(segs, [j3_1, (59.5, 33.8), (k2_11[0], 33.8), k2_11], 2.0, "B.Cu", "DEV1_VBUS")
    add_poly(segs, [(56.0, 18.55), (59.5, 18.55)], 0.40, "B.Cu", "DEV1_VBUS")

    k3_11, j4_1 = P("K3", "11"), P("J4", "1")
    add_poly(segs, [j4_1, (83.5, 33.8), (k3_11[0], 33.8), k3_11], 2.0, "B.Cu", "DEV2_VBUS")
    add_poly(segs, [(80.0, 18.55), (83.5, 18.55)], 0.40, "B.Cu", "DEV2_VBUS")

    # 8. BOARD_5V heavy main trunk: D1.1 + D2.1 -> C10.1 (F.Cu 1.5mm) + 3x parallel 0.35mm vias (clear of CMU_5V @ x=16.0, y=57.6!),
    #    F.Cu 1.0mm coil bus across K6..K4 A1 pins (y=41.2), and dedicated In2.Cu 0.8mm feed to K5.A1 (via x=83.2, clear of K3.12!)
    d1_1, d2_1, c10_1 = P("D1", "1"), P("D2", "1"), P("C10", "1")
    add_poly(segs, [d1_1, d2_1, (9.0, 55.2), (9.0, 51.95), c10_1], 1.5, "F.Cu", "BOARD_5V")
    for vx, vy in [(10.8, 55.2), (11.8, 55.2), (12.8, 55.2)]:
        vias.append(Via(vx, vy, 0.70, 0.35, "BOARD_5V"))
    add_poly(segs, [(10.8, 55.2), (12.8, 55.2)], 1.2, "In2.Cu", "BOARD_5V")
    k6_a1, k1_a1, k2_a1, k3_a1, k4_a1, k5_a1 = (
        P("K6", "A1"), P("K1", "A1"), P("K2", "A1"), P("K3", "A1"), P("K4", "A1"), P("K5", "A1")
    )
    add_poly(segs, [(12.8, 55.2), (23.2, 55.2), (23.2, 38.5), k6_a1], 1.2, "In2.Cu", "BOARD_5V")
    add_poly(segs, [k6_a1, (k6_a1[0], 41.2), (k4_a1[0], 41.2), k4_a1], 1.0, "F.Cu", "BOARD_5V")
    for ka1 in (k1_a1, k2_a1, k3_a1):
        add_poly(segs, [ka1, (ka1[0], 41.2)], 1.0, "F.Cu", "BOARD_5V")
    # Dedicated In2.Cu 0.8mm feed to K5.A1 (84.8, 64.8) going DOWN at x=83.2 (dead center between K3.12=80.6 & K4.14=85.2!)
    add_poly(segs, [k3_a1, (83.2, 38.5), (83.2, 55.8), (84.8, 55.8), k5_a1], 0.8, "In2.Cu", "BOARD_5V")

    b5v_anchors.extend([
        (11.8, 55.2, [1, 2]),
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
        self.segs_used: list[Segment] = []
        self._block_margins()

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
            cx, cy = 78.8, 62.8  # K5.11 COM
            for y in range(self._iy(cy - 4.2), self._iy(cy + 4.2) + 1):
                for x in range(self._ix(cx - 4.2), self._ix(cx + 4.2) + 1):
                    if math.hypot(x * self.step - cx, y * self.step - cy) <= 4.2:
                        self.grid[li][y][x] = "__BLOCK__"
        # Keep In2.Cu (li=1) 100% UNBROKEN SOLID GND with >= 2.2mm (>10*h) guard halo
        # beneath ALL B.Cu USB bridges (MINI+HOST+DEV0 @ x=17.5..43.4, y=18.5..31.8; DEV2 @ x=44.1..55.7, y=17.9..32.5)!
        for (bx1, by1, bx2, by2) in [(17.5, 18.5, 43.4, 31.8), (44.1, 17.9, 55.7, 32.5)]:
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
            return (abs(ix - six) <= pad_rad + 1 and abs(iy - siy) <= pad_rad + 1) or (
                abs(ix - gix) <= pad_rad + 1 and abs(iy - giy) <= pad_rad + 1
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
                    if any(math.hypot(vx_mm - ex, vy_mm - ey) < 0.70 for ex, ey in self.via_coords):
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
    # Fix U7 & U11 rotation to 180 deg BEFORE footprint injection (DM top, DP bottom — ZERO crossings at J1/J9!)
    for p in parts:
        if p.ref in ("U7", "U11"):
            p.pcb_ang = 180.0
        elif p.ref == "U12":
            p.pcb_x, p.pcb_y = 67.8, 30.4
        elif p.ref == "C2":
            p.pcb_x, p.pcb_y = 56.4, 30.4
        elif p.ref == "C3":
            p.pcb_x, p.pcb_y = 72.0, 30.4
        elif p.ref == "C12":
            p.pcb_x, p.pcb_y = 63.6, 30.4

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

    # 1. Hand-crafted 90-ohm USB 2.0 diff pairs
    print("Routing Rev 2.0 90-ohm USB 2.0 differential pairs (CMU, MINI, HOST, DEV0..2)...")
    usb_segs, usb_vias = route_usb_diff_pairs(pad_lookup)

    # 1b. Clean SMD escape fanouts
    fanout_segs: list[Segment] = []
    fanout_vias: list[Via] = []
    escaped_anchors: dict[tuple[str, str], tuple[float, float]] = {}

    def add_fanout(ref: str, pin: str, net: str, vx: float, vy: float, w: float = 0.20) -> None:
        px, py = pad_lookup[(ref, pin)]
        add_poly(fanout_segs, [(px, py), (vx, vy)], w, "F.Cu", net)
        fanout_vias.append(Via(vx, vy, 0.55, 0.25, net))
        escaped_anchors[(ref, pin)] = (vx, vy)

    # USB-C CC1 (A5) & CC2 (B5) straight horizontal escapes cleanly clear of A8, DP/DM, and A4/A9 VBUS tracks!
    for jref, cc1, cc2, yc in [("J1", "CMU_CC1", "CMU_CC2", 15.0), ("J9", "MINI_CC1", "MINI_CC2", 30.0), ("J5", "KAC_CC1", "KAC_CC2", 44.0)]:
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

    # U7 & U11 (rot=180: 5=VBUS LEFT, 2=GND RIGHT inside body — cleanly clear of CMU_5V @ x=16.0!)
    add_fanout("U7", "5", "CMU_5V", 11.6, 14.5)
    add_fanout("U7", "2", "GND", 14.2, 14.5)
    add_fanout("U11", "5", "MINI_5V", 11.6, 29.5)
    add_fanout("U11", "2", "GND", 14.05, 29.5)

    # U8, U9, U10 (rot=90): VBUS (y=18.55) & GND (y=19.85) inside SOT-23-6
    for uref, vnet, ux in [("U8", "DEV0_VBUS", 31.0), ("U9", "DEV1_VBUS", 56.0), ("U10", "DEV2_VBUS", 80.0)]:
        add_poly(fanout_segs, [pad_lookup[(uref, "5")], (ux, 18.55)], 0.25, "F.Cu", vnet)
        fanout_vias.append(Via(ux, 18.55, 0.55, 0.25, vnet))
        escaped_anchors[(uref, "5")] = (ux, 18.55)
        add_poly(fanout_segs, [pad_lookup[(uref, "2")], (ux, 19.85)], 0.25, "F.Cu", "GND")
        fanout_vias.append(Via(ux, 19.85, 0.55, 0.25, "GND"))
        escaped_anchors[(uref, "2")] = (ux, 19.85)

    # U4 (CH442E @ 23.5, 23.0): 1=HOST_SEL, 5=GND, 9=MUX_OE_N, 10=BOARD_5V
    add_fanout("U4", "1", "HOST_SEL", 20.5, 21.2)
    add_fanout("U4", "5", "GND", 21.3, 25.3)
    add_fanout("U4", "10", "BOARD_5V", 26.2, 20.4)
    add_poly(fanout_segs, [pad_lookup[("U4", "9")], (28.8, pad_lookup[("U4", "9")][1]), (28.8, 19.6)], 0.18, "F.Cu", "MUX_OE_N")
    fanout_vias.append(Via(28.8, 19.6, 0.55, 0.25, "MUX_OE_N"))
    escaped_anchors[("U4", "9")] = (28.8, 19.6)

    # U5 (SN74CB3Q3253PWR @ 46.0, 24.5, rot=270):
    #   Join 1(~1OE)=(48.275,21.64) directly to 15(~2OE)=(47.625,27.36) on F.Cu through U5's open 4.24mm belly!
    add_fanout("U5", "8", "GND", 42.2, 20.4)
    add_poly(fanout_segs, [pad_lookup[("U5", "2")], (47.625, 20.2), (49.5, 20.2)], 0.18, "F.Cu", "USB_SEL1")
    fanout_vias.append(Via(49.5, 20.2, 0.55, 0.25, "USB_SEL1"))
    escaped_anchors[("U5", "2")] = (49.5, 20.2)
    add_poly(fanout_segs, [pad_lookup[("U5", "1")], (48.275, 24.5), (47.625, 24.5), pad_lookup[("U5", "15")]], 0.18, "F.Cu", "MUX_OE_N")
    add_poly(fanout_segs, [pad_lookup[("U5", "15")], (47.625, 30.8), (49.8, 30.8)], 0.18, "F.Cu", "MUX_OE_N")
    fanout_vias.append(Via(49.8, 30.8, 0.55, 0.25, "MUX_OE_N"))
    escaped_anchors[("U5", "1")] = (49.8, 30.8)
    escaped_anchors[("U5", "15")] = (49.8, 30.8)
    add_poly(fanout_segs, [pad_lookup[("U5", "14")], (46.975, 32.0), (49.8, 32.0)], 0.18, "F.Cu", "USB_SEL0")
    fanout_vias.append(Via(49.8, 32.0, 0.55, 0.25, "USB_SEL0"))
    escaped_anchors[("U5", "14")] = (49.8, 32.0)
    add_poly(fanout_segs, [pad_lookup[("U5", "16")], (49.8, 27.6)], 0.20, "F.Cu", "3V3")
    fanout_vias.append(Via(49.8, 27.6, 0.55, 0.25, "3V3"))
    escaped_anchors[("U5", "16")] = (49.8, 27.6)

    # U2.1 (USB_SEL0), U2.2 (USB_SEL1), U2.6 (USB_EN) clean left escapes (zero F.Cu pinching on SOIC-16!)
    for pnum, net_name, dx in [("1", "USB_SEL0", -1.8), ("2", "USB_SEL1", -2.8), ("6", "USB_EN", -2.0)]:
        up = pad_lookup[("U2", pnum)]
        add_fanout("U2", pnum, net_name, round(up[0] + dx, 2), up[1])

    # 1c. Hand-crafted 1oz outer-layer 2.0-2.2mm high-current power trunks
    print("Routing Rev 2.0 1oz outer-layer high-current power trunks...")
    pwr_segs, pwr_vias, b5v_anchors = route_high_current_power(pad_lookup)

    b5v_already_trunked = {
        ("D1", "1"), ("D2", "1"), ("C10", "1"),
        ("K1", "A1"), ("K2", "A1"), ("K3", "A1"), ("K4", "A1"), ("K5", "A1"), ("K6", "A1"),
    }
    pads_by_net: dict[str, list[tuple[float, float, list[int]]]] = {}
    seen_anchors: set[tuple[str, float, float]] = set()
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
                    in_halo = (
                        (17.5 <= vx <= 43.4 and 18.5 <= vy <= 31.8)
                        or (44.1 <= vx <= 55.7 and 17.9 <= vy <= 32.5)
                    )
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
            for dx, dy in [(0, 1.0), (0, -1.0), (-1.0, 0), (1.0, 0), (0.9, 0.9), (-0.9, 0.9), (0.9, -0.9), (-0.9, -0.9), (0, 1.4), (0, -1.4), (-1.4, 0), (1.4, 0)]:
                vx, vy = round(bx + dx, 3), round(by + dy, 3)
                if any(math.hypot(vx - ex, vy - ey) < 0.85 for ex, ey in existing_gnd_vias):
                    continue
                ix, iy = router._ix(vx), router._iy(vy)
                ok = True
                in_halo = (
                    (17.5 <= vx <= 43.4 and 18.5 <= vy <= 31.8)
                    or (44.1 <= vx <= 55.7 and 17.9 <= vy <= 32.5)
                )
                for li in (0, 1, 2):
                    if li == 1 and in_halo:
                        continue
                    for ox in (-1, 0, 1):
                        for oy in (-1, 0, 1):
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
        "CMU_DP", "CMU_DM", "MINI_DP", "MINI_DM", "HOST_DP", "HOST_DM",
        "DEV0_DP", "DEV0_DM", "DEV1_DP", "DEV1_DM", "DEV2_DP", "DEV2_DM",
        "KAC_5V_RAW", "KAC_5V", "KAC_BUS", "CMU_5V", "MINI_5V", "ACTIVE_HOST_5V",
        "DEV0_VBUS", "DEV1_VBUS", "DEV2_VBUS",
    }
    power_nets = {"BOARD_5V", "NANO_5V", "KAC_BLEED_NODE", "3V3"}
    usb_ctl_nets = {"USB_SEL0", "USB_SEL1", "USB_EN", "MUX_OE_N", "HOST_SEL"}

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
            if free:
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
        (8.8, 22.8, "MINI", 0.85),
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
        (93.6, 81.4, "COM", 0.8, 0),
        (93.6, 63.4, "NC", 0.8, 0),
        (10.4, 87.8, "PWR", 0.80, 0),
        (28.5, 57.4, "MINI", 0.80, 0),
        (44.5, 57.4, "D0", 0.80, 0),
        (60.8, 57.4, "D1", 0.80, 0),
        (77.2, 56.4, "D2", 0.80, 0),
        (66.2, 58.6, "ACC", 0.80, 0),
        (98.5, 56.2, "KAC", 0.80, 90),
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
    #    IMPORTANT: Excludes non-soldered clip-on jumper shunts so JLCPCB matches 100% of designators to CPL!
    jlc_pcba_lines = ["Comment,Designator,Footprint,LCSC Part #"]
    lcsc_lines = ["Comment,Designator,Footprint,Qty,LCSC Part #,Tier,Mount,MPN,Description"]
    dk_lines = ["Comment,Designator,Footprint,Qty,DigiKey Part #,MPN,Description"]
    total_board_parts = 0
    for (val, fp, mpn, lcsc, dk, tier, mount), plist in sorted(groups.items(), key=lambda kv: kv[1][0].ref):
        refs_comma = ",".join(p.ref for p in plist)
        refs_space = " ".join(p.ref for p in plist)
        qty = len(plist)
        total_board_parts += qty
        desc = plist[0].desc.replace(",", ";")
        jlc_pcba_lines.append(f'"{val}","{refs_comma}","{fp}","{lcsc}"')
        lcsc_lines.append(f'"{val}","{refs_space}","{fp}",{qty},"{lcsc}","{tier}","{mount}","{mpn}","{desc}"')
        dk_lines.append(f'"{val}","{refs_space}","{fp}",{qty},"{dk}","{mpn}","{desc}"')

    (fab_dir / "bom-jlcpcb-pcba.csv").write_text("\n".join(jlc_pcba_lines) + "\n")
    (fab_dir / "bom-lcsc.csv").write_text("\n".join(lcsc_lines) + "\n")
    (fab_dir / "bom-digikey.csv").write_text("\n".join(dk_lines) + "\n")

    print(f"Generated Rev 2.0 JLCPCB Turnkey BOMs ({len(groups)} BOM lines, {total_board_parts} assembled parts) in {fab_dir}")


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

#!/usr/bin/env python3
"""
Independent Exhaustive Netlist Safety & Truth-Table Proof for bench-usb-mux.

Exports the authoritative KiCad 10 netlist from bench-usb-mux.kicad_sch and
independently proves over ALL 2^6 = 64 Nano GPIO states + Power-On Hi-Z state:
  1. Hardware mutual exclusion: at most ONE device (DEV0/1/2) EVER connects to CMU_5V.
  2. Zero rail shorts: CMU_5V NEVER touches KAC_5V, KAC_BUS, or GND; KAC_5V NEVER
     touches R9 (100R bleed) or GND.
  3. Exact 1:1 Data <-> VBUS channel lockstep across SN74HC238 + TBD62003AFG + K1..K3
     and the 3x WCH CH442E high-speed analog switch tree (with D+->D+, D-->D- polarity).
  4. 100% galvanic isolation of 12V ACC relay contacts (ACC_COM/NO/NC vs all 5V/GND nets).
  5. Safe power-on Hi-Z reset state (USB OFF/Hi-Z, ACC OFF, idle phones on KAC_5V).
"""

from __future__ import annotations

import itertools
import os
import re
import subprocess
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCH = ROOT / "bench-usb-mux.kicad_sch"
KICAD_CLI = Path(os.environ.get("KICAD_CLI", str(Path.home() / "Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli")))


def export_netlist() -> tuple[dict[tuple[str, str], str], dict[str, set[tuple[str, str]]]]:
    with tempfile.TemporaryDirectory() as td:
        out_net = Path(td) / "verify-bench-usb-mux.net"
        subprocess.run(
            [str(KICAD_CLI), "sch", "export", "netlist", "--format", "kicadsexpr", "-o", str(out_net), str(SCH)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        txt = out_net.read_text()
    pin_to_net: dict[tuple[str, str], str] = {}
    net_to_pins: dict[str, set[tuple[str, str]]] = defaultdict(set)
    idx = txt.find("(nets")
    assert idx >= 0, "Missing (nets ...) block in netlist"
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
        m = re.search(r'\(name "([^"]+)"\)', blk)
        if not m:
            continue
        nname = m.group(1)
        for mn in re.finditer(r'\(node\s+\(ref "([^"]+)"\)\s+\(pin "([^"]+)"\)', blk):
            ref, pin = mn.group(1), mn.group(2)
            pin_to_net[(ref, pin)] = nname
            net_to_pins[nname].add((ref, pin))
    return pin_to_net, net_to_pins


class UnionFind:
    def __init__(self) -> None:
        self.p: dict[str, str] = {}

    def find(self, x: str) -> str:
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[ra] = rb

    def same(self, a: str, b: str) -> bool:
        return self.find(a) == self.find(b)


def main() -> int:
    pin_to_net, net_to_pins = export_netlist()

    def N(ref: str, pin: str) -> str:
        assert (ref, pin) in pin_to_net, f"Missing pin ({ref}, {pin}) in KiCad netlist!"
        return pin_to_net[(ref, pin)]

    # 1. Verify IC power/GND pins & critical passive connections
    assert N("U1", "4") == "GND" and N("U1", "29") == "GND"
    assert N("U2", "8") == "GND" and N("U2", "16") == "BOARD_5V"
    assert N("U3", "8") == "GND" and N("U3", "9") == "BOARD_5V"
    for mux in ("U4", "U5", "U6"):
        assert N(mux, "5") == "GND" and N(mux, "10") == "BOARD_5V"
    # Verify USB-C CC1/CC2 5.1k pull-downs
    assert {N("R1", "1"), N("R1", "2")} == {N("J5", "A5"), "GND"}
    assert {N("R2", "1"), N("R2", "2")} == {N("J5", "B5"), "GND"}
    # Verify USBLC6 flow-through ESD clamping to local VBUS (zero sneaky BOARD_5V back-feed!)
    assert N("U7", "5") == N("J1", "1") == "CMU_5V"
    assert N("U8", "5") == N("J2", "1") == "DEV0_VBUS"
    assert N("U9", "5") == N("J3", "1") == "DEV1_VBUS"
    assert N("U10", "5") == N("J4", "1") == "DEV2_VBUS"
    for esd, conn in [("U7", "J1"), ("U8", "J2"), ("U9", "J3"), ("U10", "J4")]:
        assert N(esd, "1") == N(esd, "6") == N(conn, "3"), f"{esd} D+ flow-through mismatch"
        assert N(esd, "3") == N(esd, "4") == N(conn, "2"), f"{esd} D- flow-through mismatch"
        assert N(esd, "2") == "GND"
    # Verify power path (F1 PTC, D1/D2 Schottky polarity, C10 bulk polarity, R9 100R bleed)
    assert {N("F1", "1"), N("F1", "2")} == {"KAC_5V_RAW", "KAC_5V"}
    assert N("J5", "A9") == "KAC_5V_RAW" and N("J5", "B9") == "KAC_5V_RAW"
    assert N("D1", "1") == "BOARD_5V" and N("D1", "2") == "KAC_5V", "D1 cathode(1)/anode(2) polarity error"
    assert N("D2", "1") == "BOARD_5V" and N("D2", "2") == "NANO_5V", "D2 cathode(1)/anode(2) polarity error"
    assert N("C10", "1") == "BOARD_5V" and N("C10", "2") == "GND", "C10 polarized cap polarity error"
    assert {N("R9", "1"), N("R9", "2")} == {"KAC_BLEED_NODE", "GND"}, "R9 100R bleed resistor net error"
    # Verify DTR auto-reset blocker (J7 + C9), standalone jumper (J8), and manual pushbuttons (SW1/SW2 + C7/C8)
    assert {N("J7", "1"), N("J7", "2")} == {"NANO_RST", "DTR_CAP_NODE"}
    assert {N("C9", "1"), N("C9", "2")} == {"DTR_CAP_NODE", "GND"}
    assert N("U1", "3") == "NANO_RST" and N("U1", "28") == "NANO_RST"
    assert {N("J8", "1"), N("J8", "2")} == {"NANO_5V", "BOARD_5V"}
    assert {N("SW1", "1"), N("SW1", "2")} == {"BTN_USB", "GND"}
    assert {N("SW2", "1"), N("SW2", "2")} == {"BTN_ACC", "GND"}
    assert {N("C7", "1"), N("C7", "2")} == {"BTN_USB", "GND"}
    assert {N("C8", "1"), N("C8", "2")} == {"BTN_ACC", "GND"}
    # Verify all 7 status LEDs polarity (Anode=2 via 1k resistor to high net, Cathode=1 to low/coil-net)
    expected_leds = [
        ("D3", "R10", "BOARD_5V", "GND"),
        ("D4", "R11", "BOARD_5V", "K1_COIL_N"),
        ("D5", "R12", "BOARD_5V", "K2_COIL_N"),
        ("D6", "R13", "BOARD_5V", "K3_COIL_N"),
        ("D7", "R14", "BOARD_5V", "K5_COIL_N"),
        ("D8", "R15", "LED_KAC_DRV", "GND"),
        ("D9", "R16", "LED_STAT_DRV", "GND"),
    ]
    for d_ref, r_ref, hi, lo in expected_leds:
        mid = N(d_ref, "2")
        assert {N(r_ref, "1"), N(r_ref, "2")} == {hi, mid}, f"{r_ref}/{d_ref} anode chain mismatch"
        assert N(d_ref, "1") == lo, f"{d_ref} cathode polarity mismatch"
    print("[PASS] IC power/GND, USB-C CC 5.1k, 4x USBLC6 ESD, F1/D1/D2/C10/R9, J7/C9/J8/SW1-2, and 7x LED polarities verified.")

    # 2. Verify 100% galvanic isolation of 12V ACC contacts (ACC_COM, ACC_NO, ACC_NC)
    acc_nets = {N("K5", "1"), N("K5", "3"), N("K5", "4")}
    assert acc_nets == {N("J6", "1"), N("J6", "2"), N("J6", "3")} == {"ACC_COM", "ACC_NO", "ACC_NC"}
    for anet in acc_nets:
        refs = {ref for ref, _pin in net_to_pins[anet]}
        assert refs == {"K5", "J6"}, f"Galvanic isolation breach! {anet} touches {refs}"
    print("[PASS] 12V ACC galvanic isolation verified (ACC_COM/NO/NC touch ONLY K5 contacts & J6).")

    # 3. Verify fail-safe pull resistors for Hi-Z Nano reset state
    def pull_default(net: str) -> int:
        for rref in ("R3", "R4", "R5", "R6", "R7", "R8"):
            pins = {N(rref, "1"), N(rref, "2")}
            if net in pins:
                other = (pins - {net}).pop()
                if other == "GND":
                    return 0
                if other == "BOARD_5V":
                    return 1
        raise AssertionError(f"No fail-safe pull resistor found for {net}")

    hiz_state = {
        N("U1", "5"): pull_default(N("U1", "5")),   # D2 = USB_SEL0
        N("U1", "6"): pull_default(N("U1", "6")),   # D3 = USB_SEL1
        N("U1", "7"): pull_default(N("U1", "7")),   # D4 = USB_EN
        N("U1", "8"): pull_default(N("U1", "8")),   # D5 = MUX_OE_N
        N("U1", "9"): pull_default(N("U1", "9")),   # D6 = KAC_BLEED
        N("U1", "10"): pull_default(N("U1", "10")), # D7 = ACC_CTL
    }
    assert hiz_state == {
        "USB_SEL0": 0,
        "USB_SEL1": 0,
        "USB_EN": 0,
        "MUX_OE_N": 1,
        "KAC_BLEED": 0,
        "ACC_CTL": 0,
    }, f"Unsafe Hi-Z reset state: {hiz_state}"
    print(f"[PASS] Hi-Z power-on pull-resistor defaults verified: {hiz_state}")

    # 4. Exhaustively evaluate ALL 2^6 = 64 Nano GPIO states directly through the netlist!
    def evaluate_state(gpio: dict[str, int]) -> dict[str, object]:
        logic: dict[str, int] = {"GND": 0, "BOARD_5V": 1}
        logic.update(gpio)

        # SN74HC238 (U2): active-high decoder
        # Pins: 1=A0, 2=A1, 3=A2, 4=~E1, 5=~E2, 6=E3, outputs 15=Y0,14=Y1,13=Y2,12=Y3,11=Y4,10=Y5,9=Y6,7=Y7
        a0 = logic[N("U2", "1")]
        a1 = logic[N("U2", "2")]
        a2 = logic[N("U2", "3")]
        e1n = logic[N("U2", "4")]
        e2n = logic[N("U2", "5")]
        e3 = logic[N("U2", "6")]
        dec_en = (e1n == 0) and (e2n == 0) and (e3 == 1)
        addr = a0 | (a1 << 1) | (a2 << 2)
        y_pins = ["15", "14", "13", "12", "11", "10", "9", "7"]
        for yi, pnum in enumerate(y_pins):
            net = N("U2", pnum)
            if not net.startswith("unconnected-"):
                logic[net] = 1 if (dec_en and addr == yi) else 0

        # TBD62003AFG (U3): low-side DMOS array (Input HIGH -> Output sinks coil to GND!)
        # I1..I7 = pins 1..7, O1..O7 = pins 16..10
        coil_sink: dict[str, bool] = {}
        for ch in range(1, 8):
            in_net = N("U3", str(ch))
            out_net = N("U3", str(17 - ch))
            if not out_net.startswith("unconnected-"):
                coil_sink[out_net] = bool(logic[in_net])

        # 5x G5LE-1 SPDT Relays (pins: 1=COM, 2=COIL-, 3=NO, 4=NC, 5=COIL+)
        uf = UnionFind()
        relays_on: dict[str, bool] = {}
        for kref in ("K1", "K2", "K3", "K4", "K5"):
            assert N(kref, "5") == "BOARD_5V"
            energized = coil_sink.get(N(kref, "2"), False)
            relays_on[kref] = energized
            com_net = N(kref, "1")
            target_net = N(kref, "3") if energized else N(kref, "4")
            uf.union(com_net, target_net)

        # 3x CH442E USB 2.0 HS Analog Switches
        # Pinout: 1=IN, 2=S1B, 3=S2B, 4=DB, 5=GND, 6=DC, 7=S2C, 8=S1C, 9=~EN, 10=VCC
        for uref in ("U4", "U5", "U6"):
            en_n = logic[N(uref, "9")]
            sel = logic[N(uref, "1")]
            if en_n == 0:
                if sel == 0:
                    uf.union(N(uref, "4"), N(uref, "2"))
                    uf.union(N(uref, "6"), N(uref, "8"))
                else:
                    uf.union(N(uref, "4"), N(uref, "3"))
                    uf.union(N(uref, "6"), N(uref, "7"))

        # Check invariants for EVERY SINGLE STATE!
        # Invariant A: At most 1 of K1, K2, K3 energized
        active_usb_relays = [k for k in ("K1", "K2", "K3") if relays_on[k]]
        assert len(active_usb_relays) <= 1, f"MUTUAL EXCLUSION VIOLATION in {gpio}: {active_usb_relays}"

        # Invariant B: CMU_5V NEVER shorts to KAC_5V, KAC_BUS, KAC_BLEED_NODE, or GND
        for forbidden in ("KAC_5V", "KAC_BUS", "KAC_BLEED_NODE", "GND"):
            assert not uf.same("CMU_5V", forbidden), f"RAIL SHORT CMU_5V <-> {forbidden} in {gpio}"

        # Invariant C: KAC_5V NEVER shorts to KAC_BLEED_NODE or GND
        assert not uf.same("KAC_5V", "KAC_BLEED_NODE"), f"BLEED SHORT KAC_5V <-> R9 in {gpio}"
        assert not uf.same("KAC_5V", "GND"), f"SHORT KAC_5V <-> GND in {gpio}"

        # Invariant D: At most ONE device VBUS connected to CMU_5V, at most ONE device D+/D- connected to CMU D+/D-
        dev_vbus_on = [i for i, j in enumerate(("J2", "J3", "J4")) if uf.same(N(j, "1"), N("J1", "1"))]
        dev_dp_on = [i for i, j in enumerate(("J2", "J3", "J4")) if uf.same(N(j, "3"), N("J1", "3"))]
        dev_dm_on = [i for i, j in enumerate(("J2", "J3", "J4")) if uf.same(N(j, "2"), N("J1", "2"))]
        # Zero D+/D- polarity swap!
        for j in ("J2", "J3", "J4"):
            assert not uf.same(N(j, "3"), N("J1", "2")), f"D+/D- SWAP on {j} in {gpio}"
            assert not uf.same(N(j, "2"), N("J1", "3")), f"D-/D+ SWAP on {j} in {gpio}"
        assert len(dev_vbus_on) <= 1
        assert len(dev_dp_on) <= 1
        assert dev_dp_on == dev_dm_on, f"Asymmetric D+/D- switch in {gpio}: dp={dev_dp_on} dm={dev_dm_on}"

        # Invariant E: When both USB_EN=1 and MUX_OE_N=0, VBUS channel MUST equal Data channel!
        if gpio["USB_EN"] == 1 and gpio["MUX_OE_N"] == 0:
            assert dev_vbus_on == dev_dp_on, (
                f"DATA/VBUS CHANNEL MISMATCH in {gpio}: vbus={dev_vbus_on} data={dev_dp_on}"
            )

        # Invariant F: When MUX_OE_N=1, ALL data lines MUST be Hi-Z (no device connected)
        if gpio["MUX_OE_N"] == 1:
            assert dev_dp_on == [] and dev_dm_on == [], f"Data not Hi-Z when MUX_OE_N=1 in {gpio}"

        # Invariant G: When USB_EN=0, ALL VBUS relays MUST be OFF
        if gpio["USB_EN"] == 0:
            assert dev_vbus_on == [], f"VBUS not OFF when USB_EN=0 in {gpio}"

        # Invariant H: KAC_BLEED=1 disconnects KAC_5V from KAC_BUS and connects KAC_BUS to R9 (bleed)
        if gpio["KAC_BLEED"] == 1:
            assert uf.same("KAC_BUS", "KAC_BLEED_NODE") and not uf.same("KAC_BUS", "KAC_5V")
        else:
            assert uf.same("KAC_BUS", "KAC_5V") and not uf.same("KAC_BUS", "KAC_BLEED_NODE")

        # Invariant I: ACC_CTL strictly controls K5 (ACC_COM <-> ACC_NO when 1, ACC_COM <-> ACC_NC when 0)
        if gpio["ACC_CTL"] == 1:
            assert uf.same("ACC_COM", "ACC_NO") and not uf.same("ACC_COM", "ACC_NC")
        else:
            assert uf.same("ACC_COM", "ACC_NC") and not uf.same("ACC_COM", "ACC_NO")

        return {
            "vbus": dev_vbus_on,
            "data": dev_dp_on,
            "bleed": gpio["KAC_BLEED"] == 1,
            "acc": gpio["ACC_CTL"] == 1,
        }

    # Test Hi-Z reset state first
    res_hiz = evaluate_state(hiz_state)
    assert res_hiz == {"vbus": [], "data": [], "bleed": False, "acc": False}

    # Brute-force all 2^6 = 64 GPIO states
    keys = ["USB_SEL0", "USB_SEL1", "USB_EN", "MUX_OE_N", "KAC_BLEED", "ACC_CTL"]
    observed_active_channels: dict[tuple[int, int], list[int]] = {}
    for bits in itertools.product((0, 1), repeat=6):
        st = dict(zip(keys, bits))
        res = evaluate_state(st)
        if st["USB_EN"] == 1 and st["MUX_OE_N"] == 0 and st["KAC_BLEED"] == 0 and st["ACC_CTL"] == 0:
            observed_active_channels[(st["USB_SEL1"], st["USB_SEL0"])] = res["vbus"]  # type: ignore[assignment]

    # Verify exact expected channel map: 00->[], 01->[0], 10->[1], 11->[2]
    assert observed_active_channels == {
        (0, 0): [],
        (0, 1): [0],
        (1, 0): [1],
        (1, 1): [2],
    }, f"Unexpected channel map: {observed_active_channels}"

    print("[PASS] Exhaustive 64/64 GPIO states + Hi-Z reset proof PASSED:")
    print("       SEL=00 -> OFF/ALL-HIZ | SEL=01 -> DEV0 | SEL=10 -> DEV1 | SEL=11 -> DEV2")
    print("       Zero VBUS collisions, zero rail shorts, zero polarity swaps, 100% data/VBUS lockstep!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

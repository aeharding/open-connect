#!/usr/bin/env python3
"""
Independent Exhaustive Netlist Safety & Truth-Table Proof for bench-usb-mux (Rev 2.0).

Exports the authoritative KiCad 10 netlist from bench-usb-mux.kicad_sch and
independently proves over ALL 2^7 = 128 Nano GPIO states + Power-On Hi-Z state:
  1. Hardware mutual exclusion: at most ONE device (DEV0/1/2) EVER connects to ACTIVE_HOST_5V,
     and K6 (SPDT) guarantees CMU_5V and MINI_5V can NEVER short to each other.
  2. Zero rail shorts: CMU_5V and MINI_5V NEVER touch each other, KAC_5V, KAC_BUS, or GND;
     KAC_5V NEVER touches R9 (100R bleed) or GND.
  3. Exact 1:1 Data <-> VBUS channel AND upstream-host lockstep across:
       - 5x 330R cross-domain series protection resistors (R23..R27) + 3x 5V->3.3V dividers (R28..R33) + B5819W (D11)
       - CD74HC238M96 (U2) + TBD62003AFWG (U3) + 6x Hongfa HF3FF/005-1ZTF (K1..K6)
       - 3-stage passive USB 2.0 HS matrix: 4x TI TS3USB3000RSER (U4 Host, U5 Group, U6 DEV0, U13 DEV1/2)
         powered by Basic 3.3V LDO U12 (XC6206P332MR-G)
     with zero D+/D- polarity swaps for BOTH hosts.
  4. 100% galvanic isolation of 12V ACC relay contacts (ACC_COM/NO/NC vs all 5V/GND nets).
  5. Safe power-on Hi-Z reset state (HOST=CMU, USB=OFF/Hi-Z, ACC=OFF, idle phones on KAC_5V).
"""

from __future__ import annotations

import itertools
import os
import re
import subprocess
import tempfile
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCH = ROOT / "bench-usb-mux.kicad_sch"
KICAD_CLI = Path(
    os.environ.get(
        "KICAD_CLI",
        str(Path.home() / "Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"),
    )
)


def export_netlist() -> tuple[dict[tuple[str, str], str], dict[str, set[tuple[str, str]]]]:
    with tempfile.TemporaryDirectory() as td:
        out_net = Path(td) / "verify-bench-usb-mux.net"
        subprocess.run(
            [
                str(KICAD_CLI),
                "sch",
                "export",
                "netlist",
                "--format",
                "kicadsexpr",
                "-o",
                str(out_net),
                str(SCH),
            ],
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

    # 1. Verify IC power/GND pins, Nano socket headers (J10/J11), and critical passive connections
    assert N("J10", "4") == "GND" and N("J11", "14") == "GND"
    assert N("J10", "3") == "NANO_RST" and N("J11", "13") == "NANO_RST"
    assert N("J11", "12") == "NANO_5V"
    assert N("U2", "8") == "GND" and N("U2", "16") == "BOARD_5V"
    assert N("U3", "8") == "GND" and N("U3", "9") == "BOARD_5V"
    for ts3 in ("U4", "U5", "U6", "U13"):
        assert N(ts3, "5") == "GND" and N(ts3, "10") == "3V3", f"{ts3} power/GND mismatch"
        assert N(ts3, "6") == "MUX_OE_N_3V3", f"{ts3} ~OE net mismatch"
    assert N("U12", "1") == "GND" and N("U12", "2") == "3V3" and N("U12", "3") == "BOARD_5V"

    # Verify 5x 330R cross-domain series protection resistors (R23..R27), 3x 5V->3.3V dividers (R28..R33), and D11 B5819W
    for rref, a, b in [
        ("R23", "USB_SEL0_NANO", "USB_SEL0"),
        ("R24", "USB_SEL1_NANO", "USB_SEL1"),
        ("R25", "USB_EN_NANO", "USB_EN"),
        ("R26", "MUX_OE_N_NANO", "MUX_OE_N_DRV"),
        ("R27", "HOST_SEL_NANO", "HOST_SEL"),
        ("R28", "USB_SEL0", "USB_SEL0_3V3"),
        ("R29", "USB_SEL0_3V3", "GND"),
        ("R30", "USB_SEL1", "USB_SEL1_3V3"),
        ("R31", "USB_SEL1_3V3", "GND"),
        ("R32", "HOST_SEL", "HOST_SEL_3V3"),
        ("R33", "HOST_SEL_3V3", "GND"),
    ]:
        assert {N(rref, "1"), N(rref, "2")} == {a, b}, f"{rref} expected ({a}, {b}), got ({N(rref, '1')}, {N(rref, '2')})"
    assert N("D11", "1") == "MUX_OE_N_DRV" and N("D11", "2") == "MUX_OE_N_3V3", "D11 B5819W blocking polarity error"
    assert {N("R6", "1"), N("R6", "2")} == {"3V3", "MUX_OE_N_3V3"}, "R6 3.3V pull-up error"

    # Verify all 3x USB-C ports (J1 CMU, J9 MINI, J5 KAC) have independent 5.1k CC1/CC2 pull-downs
    for jref, r_cc1, r_cc2, vbus in [
        ("J1", "R1", "R2", "CMU_5V"),
        ("J9", "R19", "R20", "MINI_5V"),
        ("J5", "R21", "R22", "KAC_5V_RAW"),
    ]:
        assert {N(r_cc1, "1"), N(r_cc1, "2")} == {N(jref, "A5"), "GND"}, f"{jref} CC1 pull-down error"
        assert {N(r_cc2, "1"), N(r_cc2, "2")} == {N(jref, "B5"), "GND"}, f"{jref} CC2 pull-down error"
        for p in ("A4", "B4", "A9", "B9"):
            assert N(jref, p) == vbus, f"{jref}.{p} VBUS mismatch"
        for p in ("A1", "B1", "A12", "B12", "SH"):
            assert N(jref, p) == "GND", f"{jref}.{p} GND mismatch"
    # Verify reversible USB 2.0 bridging on J1 & J9
    assert N("J1", "A6") == N("J1", "B6") == "CMU_DP"
    assert N("J1", "A7") == N("J1", "B7") == "CMU_DM"
    assert N("J9", "A6") == N("J9", "B6") == "MINI_DP"
    assert N("J9", "A7") == N("J9", "B7") == "MINI_DM"

    # Verify all 5x USBLC6-2SC6 flow-through ESD clamping to local VBUS (zero sneaky BOARD_5V back-feed!)
    for esd, conn, dp_pin, dm_pin, vbus_pin in [
        ("U7", "J1", "A6", "A7", "A4"),
        ("U11", "J9", "A6", "A7", "A4"),
        ("U8", "J2", "3", "2", "1"),
        ("U9", "J3", "3", "2", "1"),
        ("U10", "J4", "3", "2", "1"),
    ]:
        assert N(esd, "5") == N(conn, vbus_pin), f"{esd} VBUS clamp mismatch"
        assert N(esd, "1") == N(esd, "6") == N(conn, dp_pin), f"{esd} D+ flow-through mismatch"
        assert N(esd, "3") == N(esd, "4") == N(conn, dm_pin), f"{esd} D- flow-through mismatch"
        assert N(esd, "2") == "GND"

    # Verify power path (F1 PTC, D1/D2 Schottky polarity, C10 bulk polarity, R9 100R bleed)
    assert {N("F1", "1"), N("F1", "2")} == {"KAC_5V_RAW", "KAC_5V"}
    assert N("D1", "1") == "BOARD_5V" and N("D1", "2") == "KAC_5V", "D1 cathode(1)/anode(2) polarity error"
    assert N("D2", "1") == "BOARD_5V" and N("D2", "2") == "NANO_5V", "D2 cathode(1)/anode(2) polarity error"
    assert N("C10", "1") == "BOARD_5V" and N("C10", "2") == "GND", "C10 polarized cap polarity error"
    assert {N("R9", "1"), N("R9", "2")} == {"KAC_BLEED_NODE", "GND"}, "R9 100R bleed resistor net error"

    # Verify DTR auto-reset blocker (J7 + C9), standalone jumper (J8), and 3x SMD pushbuttons (diagonal 1/4)
    assert {N("J7", "1"), N("J7", "2")} == {"NANO_RST", "DTR_CAP_NODE"}
    assert {N("C9", "1"), N("C9", "2")} == {"DTR_CAP_NODE", "GND"}
    assert {N("J8", "1"), N("J8", "2")} == {"NANO_5V", "BOARD_5V"}
    for sw, cap, net in [("SW1", "C7", "BTN_USB"), ("SW2", "C8", "BTN_ACC"), ("SW3", "C11", "BTN_HOST")]:
        assert {N(sw, "1"), N(sw, "4")} == {net, "GND"}, f"{sw} diagonal button wiring mismatch"
        assert {N(cap, "1"), N(cap, "2")} == {net, "GND"}, f"{cap} debounce cap mismatch"

    # Verify all 8 status LEDs polarity (Anode=2 via 1k resistor to high net, Cathode=1 to low/coil-net)
    expected_leds = [
        ("D3", "R10", "BOARD_5V", "GND"),
        ("D4", "R11", "BOARD_5V", "K1_COIL_N"),
        ("D5", "R12", "BOARD_5V", "K2_COIL_N"),
        ("D6", "R13", "BOARD_5V", "K3_COIL_N"),
        ("D10", "R18", "BOARD_5V", "K6_COIL_N"),
        ("D7", "R14", "BOARD_5V", "K5_COIL_N"),
        ("D8", "R15", "LED_KAC_DRV", "GND"),
        ("D9", "R16", "LED_STAT_DRV", "GND"),
    ]
    for d_ref, r_ref, hi, lo in expected_leds:
        mid = N(d_ref, "2")
        assert {N(r_ref, "1"), N(r_ref, "2")} == {hi, mid}, f"{r_ref}/{d_ref} anode chain mismatch"
        assert N(d_ref, "1") == lo, f"{d_ref} cathode polarity mismatch"
    print(
        "[PASS] Nano sockets (J10/J11), U2/U3/U4/U5/U6/U13/U12, R23..R33+D11 protection/level-shift, "
        "3x USB-C CC 5.1k, 5x USBLC6 ESD, F1/D1/D2/C10/R9, J7/C9/J8/SW1-3, and 8x LED polarities verified."
    )

    # 2. Verify 100% galvanic isolation of 12V ACC contacts (ACC_COM, ACC_NO, ACC_NC)
    acc_nets = {N("K5", "11"), N("K5", "12"), N("K5", "14")}
    assert acc_nets == {N("J6", "1"), N("J6", "2"), N("J6", "3")} == {"ACC_COM", "ACC_NO", "ACC_NC"}
    for anet in acc_nets:
        refs = {ref for ref, _pin in net_to_pins[anet]}
        assert refs == {"K5", "J6"}, f"Galvanic isolation breach! {anet} touches {refs}"
    print("[PASS] 12V ACC galvanic isolation verified (ACC_COM/NO/NC touch ONLY K5 contacts & J6).")

    # 3. Verify fail-safe pull resistors for Hi-Z Nano reset state (7 controlled GPIOs through R23..R27/D11)
    series_map = {
        "USB_SEL0_NANO": "USB_SEL0",
        "USB_SEL1_NANO": "USB_SEL1",
        "USB_EN_NANO": "USB_EN",
        "MUX_OE_N_NANO": "MUX_OE_N_3V3",
        "HOST_SEL_NANO": "HOST_SEL",
    }

    def pull_default(net: str) -> int:
        board_net = series_map.get(net, net)
        for rref in ("R3", "R4", "R5", "R6", "R7", "R8", "R17"):
            pins = {N(rref, "1"), N(rref, "2")}
            if board_net in pins:
                other = (pins - {board_net}).pop()
                if other == "GND":
                    return 0
                if other in ("BOARD_5V", "3V3"):
                    return 1
        raise AssertionError(f"No fail-safe pull resistor found for {net} (board net {board_net})")

    hiz_state = {
        "USB_SEL0": pull_default(N("J10", "5")),   # D2  -> R23 -> USB_SEL0
        "USB_SEL1": pull_default(N("J10", "6")),   # D3  -> R24 -> USB_SEL1
        "USB_EN": pull_default(N("J10", "7")),     # D4  -> R25 -> USB_EN
        "MUX_OE_N": pull_default(N("J10", "8")),   # D5  -> R26 -> D11 -> MUX_OE_N_3V3 (pulled up to 3V3!)
        "KAC_BLEED": pull_default(N("J10", "9")),  # D6  = KAC_BLEED
        "ACC_CTL": pull_default(N("J10", "10")),   # D7  = ACC_CTL
        "HOST_SEL": pull_default(N("J10", "13")),  # D10 -> R27 -> HOST_SEL
    }
    assert hiz_state == {
        "USB_SEL0": 0,
        "USB_SEL1": 0,
        "USB_EN": 0,
        "MUX_OE_N": 1,
        "KAC_BLEED": 0,
        "ACC_CTL": 0,
        "HOST_SEL": 0,
    }, f"Unsafe Hi-Z reset state: {hiz_state}"
    print(f"[PASS] Hi-Z power-on pull-resistor defaults verified: {hiz_state}")

    # 4. Exhaustively evaluate ALL 2^7 = 128 Nano GPIO states directly through the netlist!
    def evaluate_state(gpio: dict[str, int]) -> dict[str, object]:
        logic: dict[str, int] = {"GND": 0, "BOARD_5V": 1, "3V3": 1}
        logic.update(gpio)
        # Propagate through 5V->3.3V resistive dividers (R28/R29, R30/R31, R32/R33) & D11 B5819W blocking diode
        logic["USB_SEL0_3V3"] = logic["USB_SEL0"]
        logic["USB_SEL1_3V3"] = logic["USB_SEL1"]
        logic["HOST_SEL_3V3"] = logic["HOST_SEL"]
        logic["MUX_OE_N_DRV"] = logic["MUX_OE_N"]
        # D11 cathode=MUX_OE_N_DRV, anode=MUX_OE_N_3V3 pulled up to 3V3 by R6: LOW pulls ~0.3V (<0.6V VIL), HIGH/Hi-Z -> 3.3V
        logic["MUX_OE_N_3V3"] = 0 if logic["MUX_OE_N_DRV"] == 0 else 1

        # CD74HC238M96 (U2): active-high 3-to-8 decoder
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

        # TBD62003AFWG (U3): 7-ch low-side DMOS array (I1..I7 = 1..7, O1..O7 = 16..10)
        coil_sink: dict[str, bool] = {}
        for ch in range(1, 8):
            in_net = N("U3", str(ch))
            out_net = N("U3", str(17 - ch))
            if not out_net.startswith("unconnected-"):
                coil_sink[out_net] = bool(logic[in_net])

        # 6x Hongfa HF3FF/005-1ZTF SPDT Relays (pins: 11=COM, 12=NC, 14=NO, A1=COIL+, A2=COIL-)
        uf = UnionFind()
        relays_on: dict[str, bool] = {}
        for kref in ("K1", "K2", "K3", "K4", "K5", "K6"):
            assert N(kref, "A1") == "BOARD_5V"
            energized = coil_sink.get(N(kref, "A2"), False)
            relays_on[kref] = energized
            com_net = N(kref, "11")
            target_net = N(kref, "14") if energized else N(kref, "12")
            uf.union(com_net, target_net)

        # 3-Stage Passive Matrix: 4x TI TS3USB3000RSER (TI SCDS337F p. 4 & 11)
        #   Pin 6=~OE (0=enabled, 1=Hi-Z), Pin 9=SEL (0: 8<->1 & 7<->2; 1: 8<->3 & 7<->4)
        for ts3 in ("U4", "U5", "U6", "U13"):
            if logic[N(ts3, "6")] == 0:
                if logic[N(ts3, "9")] == 0:
                    p8_t, p7_t = N(ts3, "1"), N(ts3, "2")
                else:
                    p8_t, p7_t = N(ts3, "3"), N(ts3, "4")
                if not p8_t.startswith("unconnected-"):
                    uf.union(N(ts3, "8"), p8_t)
                if not p7_t.startswith("unconnected-"):
                    uf.union(N(ts3, "7"), p7_t)

        # --- SAFETY INVARIANTS ---
        # A. At most 1 of K1, K2, K3 energized
        active_usb_relays = [k for k in ("K1", "K2", "K3") if relays_on[k]]
        assert len(active_usb_relays) <= 1, f"MUTUAL EXCLUSION VIOLATION in {gpio}: {active_usb_relays}"

        # B. CMU_5V and MINI_5V NEVER short to each other, KAC_5V, KAC_BUS, KAC_BLEED_NODE, or GND
        assert not uf.same("CMU_5V", "MINI_5V"), f"DUAL-HOST SHORT CMU_5V <-> MINI_5V in {gpio}"
        for host_vbus in ("CMU_5V", "MINI_5V"):
            for forbidden in ("KAC_5V", "KAC_BUS", "KAC_BLEED_NODE", "GND"):
                assert not uf.same(host_vbus, forbidden), f"RAIL SHORT {host_vbus} <-> {forbidden} in {gpio}"

        # C. KAC_5V NEVER shorts to KAC_BLEED_NODE or GND
        assert not uf.same("KAC_5V", "KAC_BLEED_NODE"), f"BLEED SHORT KAC_5V <-> R9 in {gpio}"
        assert not uf.same("KAC_5V", "GND"), f"SHORT KAC_5V <-> GND in {gpio}"

        # D. Host relay K6 lockstep: HOST_SEL=0 -> CMU_5V, HOST_SEL=1 -> MINI_5V
        active_host_j = "J9" if gpio["HOST_SEL"] == 1 else "J1"
        inactive_host_j = "J1" if gpio["HOST_SEL"] == 1 else "J9"
        assert uf.same("ACTIVE_HOST_5V", N(active_host_j, "A4"))
        assert not uf.same("ACTIVE_HOST_5V", N(inactive_host_j, "A4"))

        # E. Inactive host must NEVER connect to ANY device (VBUS, D+, or D-)!
        for j in ("J2", "J3", "J4"):
            assert not uf.same(N(j, "1"), N(inactive_host_j, "A4")), f"Inactive host VBUS leak on {j} in {gpio}"
            assert not uf.same(N(j, "3"), N(inactive_host_j, "A6")), f"Inactive host D+ leak on {j} in {gpio}"
            assert not uf.same(N(j, "2"), N(inactive_host_j, "A7")), f"Inactive host D- leak on {j} in {gpio}"

        # F. Active host connects to at most ONE device, with zero D+/D- polarity swap!
        dev_vbus_on = [i for i, j in enumerate(("J2", "J3", "J4")) if uf.same(N(j, "1"), N(active_host_j, "A4"))]
        dev_dp_on = [i for i, j in enumerate(("J2", "J3", "J4")) if uf.same(N(j, "3"), N(active_host_j, "A6"))]
        dev_dm_on = [i for i, j in enumerate(("J2", "J3", "J4")) if uf.same(N(j, "2"), N(active_host_j, "A7"))]
        for j in ("J2", "J3", "J4"):
            assert not uf.same(N(j, "3"), N(active_host_j, "A7")), f"D+/D- SWAP on {j} in {gpio}"
            assert not uf.same(N(j, "2"), N(active_host_j, "A6")), f"D-/D+ SWAP on {j} in {gpio}"
        assert len(dev_vbus_on) <= 1
        assert len(dev_dp_on) <= 1
        assert dev_dp_on == dev_dm_on, f"Asymmetric D+/D- switch in {gpio}: dp={dev_dp_on} dm={dev_dm_on}"

        # G. Exact 1:1 Data <-> VBUS channel lockstep when both USB_EN=1 and MUX_OE_N=0
        if gpio["USB_EN"] == 1 and gpio["MUX_OE_N"] == 0:
            assert dev_vbus_on == dev_dp_on, f"DATA/VBUS MISMATCH in {gpio}: vbus={dev_vbus_on} data={dev_dp_on}"

        # H. MUX_OE_N=1 -> ALL data lines Hi-Z; USB_EN=0 -> ALL device VBUS OFF
        if gpio["MUX_OE_N"] == 1:
            assert dev_dp_on == [] and dev_dm_on == [], f"Data not Hi-Z when MUX_OE_N=1 in {gpio}"
        if gpio["USB_EN"] == 0:
            assert dev_vbus_on == [], f"VBUS not OFF when USB_EN=0 in {gpio}"

        # I. KAC_BLEED & ACC_CTL exact lockstep
        if gpio["KAC_BLEED"] == 1:
            assert uf.same("KAC_BUS", "KAC_BLEED_NODE") and not uf.same("KAC_BUS", "KAC_5V")
        else:
            assert uf.same("KAC_BUS", "KAC_5V") and not uf.same("KAC_BUS", "KAC_BLEED_NODE")
        if gpio["ACC_CTL"] == 1:
            assert uf.same("ACC_COM", "ACC_NO") and not uf.same("ACC_COM", "ACC_NC")
        else:
            assert uf.same("ACC_COM", "ACC_NC") and not uf.same("ACC_COM", "ACC_NO")

        return {
            "host": "mini" if gpio["HOST_SEL"] == 1 else "cmu",
            "vbus": dev_vbus_on,
            "data": dev_dp_on,
            "bleed": gpio["KAC_BLEED"] == 1,
            "acc": gpio["ACC_CTL"] == 1,
        }

    # Test Hi-Z reset state first
    res_hiz = evaluate_state(hiz_state)
    assert res_hiz == {"host": "cmu", "vbus": [], "data": [], "bleed": False, "acc": False}

    # Brute-force ALL 2^7 = 128 GPIO states
    keys = ["USB_SEL0", "USB_SEL1", "USB_EN", "MUX_OE_N", "KAC_BLEED", "ACC_CTL", "HOST_SEL"]
    observed_matrix: dict[tuple[int, int, int], list[int]] = {}
    for bits in itertools.product((0, 1), repeat=7):
        st = dict(zip(keys, bits))
        res = evaluate_state(st)
        if st["USB_EN"] == 1 and st["MUX_OE_N"] == 0 and st["KAC_BLEED"] == 0 and st["ACC_CTL"] == 0:
            observed_matrix[(st["HOST_SEL"], st["USB_SEL1"], st["USB_SEL0"])] = res["vbus"]  # type: ignore[assignment]

    expected_matrix = {
        (0, 0, 0): [],
        (0, 0, 1): [0],
        (0, 1, 0): [1],
        (0, 1, 1): [2],
        (1, 0, 0): [],
        (1, 0, 1): [0],
        (1, 1, 0): [1],
        (1, 1, 1): [2],
    }
    assert observed_matrix == expected_matrix, f"Unexpected 2x3 matrix map: {observed_matrix}"

    print("[PASS] Exhaustive 128/128 GPIO states + Hi-Z reset proof PASSED:")
    print("       HOST=CMU (0) & HOST=MINI (1) x SEL=00(OFF) / 01(DEV0) / 10(DEV1) / 11(DEV2)")
    print("       Zero dual-host shorts, zero VBUS collisions, zero polarity swaps, 100% data/VBUS lockstep!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

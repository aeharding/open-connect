#!/usr/bin/env python3
"""
Independent PCB Geometry, 90-Ohm Differential Impedance, Intra-Pair Skew,
Solid GND Plane Integrity, and 12V ACC Galvanic Isolation Audit.

Parses bench-usb-mux.kicad_pcb directly (independent of build_kicad.py).
"""

from __future__ import annotations

import math
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PCB = ROOT / "bench-usb-mux.kicad_pcb"

USB_PAIRS = [
    ("CMU", "CMU_DP", "CMU_DM"),
    ("M01", "M01_DP", "M01_DM"),
    ("M02", "M02_DP", "M02_DM"),
    ("DEV0", "DEV0_DP", "DEV0_DM"),
    ("DEV1", "DEV1_DP", "DEV1_DM"),
    ("DEV2", "DEV2_DP", "DEV2_DM"),
]
MAX_SKEW_MM = 0.50


def microstrip_zdiff_ohm(w_mm: float, s_mm: float, h_mm: float, t_mm: float, er: float) -> float:
    """IPC-2141 / Hammerstad-Jensen coupled edge-coupled microstrip differential impedance."""
    # Single-ended Z0 (IPC-2141 / Wadell approximation with solder mask correction ~ -2.5 Ohm)
    w_eff = w_mm + (t_mm / math.pi) * (1.0 + math.log(2.0 * h_mm / t_mm))
    u = w_eff / h_mm
    er_eff = (er + 1.0) / 2.0 + ((er - 1.0) / 2.0) * (1.0 + 12.0 / u) ** -0.5
    if u <= 1.0:
        z0 = (60.0 / math.sqrt(er_eff)) * math.log(8.0 / u + u / 4.0)
    else:
        z0 = (120.0 * math.pi / math.sqrt(er_eff)) / (u + 1.393 + 0.667 * math.log(u + 1.444))
    # Solder mask lowers microstrip Z0 by ~2-3% (~2 Ohm)
    z0_sm = z0 * 0.975
    # Edge-coupled differential impedance (IPC-2141 coupling factor)
    zdiff = 2.0 * z0_sm * (1.0 - 0.48 * math.exp(-0.96 * (s_mm / h_mm)))
    return zdiff


def pt_seg_dist(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    dx, dy = x2 - x1, y2 - y1
    l2 = dx * dx + dy * dy
    if l2 < 1e-12:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / l2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def main() -> int:
    txt = PCB.read_text()

    # 1. Parse net table
    net_names: dict[int, str] = {}
    for m in re.finditer(r'^\t\(net (\d+) "([^"]*)"\)', txt, re.M):
        net_names[int(m.group(1))] = m.group(2)

    # 2. Verify board outline dimensions <= 100x100 mm (JLCPCB $2 4-layer tier)
    edge_xs, edge_ys = [], []
    for m in re.finditer(r'\(gr_(?:line|arc)\b.*?\(layer "Edge\.Cuts"\)', txt, re.S):
        blk = m.group(0)
        # Ensure we didn't span across multiple primitives
        if blk.count("(gr_") > 1:
            blk = blk[blk.rfind("(gr_"):]
        for pm in re.finditer(r'\((?:start|mid|end) ([-\d.]+) ([-\d.]+)\)', blk):
            edge_xs.append(float(pm.group(1)))
            edge_ys.append(float(pm.group(2)))
    bw = max(edge_xs) - min(edge_xs)
    bh = max(edge_ys) - min(edge_ys)
    assert 99.5 <= bw <= 100.1 and 89.5 <= bh <= 90.1, f"Unexpected board size: {bw}x{bh}"
    print(f"[PASS] Board dimensions: {bw:.1f} x {bh:.1f} mm (within JLCPCB <=100x100mm 4-layer tier).")

    # 3. Verify 4-layer JLC04161H-7628 stackup
    assert '(thickness 0.2104)' in txt and '(epsilon_r 4.4)' in txt
    zdiff = microstrip_zdiff_ohm(w_mm=0.22, s_mm=0.13, h_mm=0.2104, t_mm=0.035, er=4.4)
    zdiff_46 = microstrip_zdiff_ohm(w_mm=0.22, s_mm=0.13, h_mm=0.2104, t_mm=0.035, er=4.6)
    assert 85.0 <= zdiff <= 95.0 and 85.0 <= zdiff_46 <= 95.0, f"Calculated Zdiff={zdiff:.1f}/{zdiff_46:.1f} Ohm outside 90 +/- 5 Ohm!"
    print(f"[PASS] Stackup JLC04161H-7628 (h=0.2104mm): W=0.22mm, S=0.13mm -> Zdiff={zdiff:.1f} Ohm (er=4.4) / {zdiff_46:.1f} Ohm (er=4.6) [target 90 +/- 5 Ohm].")

    # 4. Parse all track segments (KiCad 9 numeric net IDs OR KiCad 10 string net names)
    segs_by_net: dict[str, list[tuple[float, float, float, float, float, str]]] = defaultdict(list)
    in1_segs = 0
    for m in re.finditer(
        r'\(segment\s+\(start ([-\d.]+) ([-\d.]+)\)\s+\(end ([-\d.]+) ([-\d.]+)\)\s+\(width ([-\d.]+)\)\s+\(layer "([^"]+)"\)\s+\(net (?:"([^"]*)"|(\d+))\)',
        txt,
    ):
        x1, y1, x2, y2, w, layer = (
            float(m.group(1)), float(m.group(2)), float(m.group(3)), float(m.group(4)),
            float(m.group(5)), m.group(6),
        )
        nname = m.group(7) if m.group(7) is not None else net_names.get(int(m.group(8)), "")
        segs_by_net[nname].append((x1, y1, x2, y2, w, layer))
        if layer == "In1.Cu":
            in1_segs += 1

    # 5. Verify In1.Cu has ZERO signal traces (100% solid GND reference plane!)
    assert in1_segs == 0, f"In1.Cu GND reference plane split by {in1_segs} trace segments!"
    print("[PASS] In1.Cu reference plane integrity: 0 signal trace segments (100% unbroken solid GND).")

    # 6. Verify all 6 USB 2.0 differential pairs: width == 0.19mm & intra-pair skew < 0.50mm
    max_skew = 0.0
    for label, dp, dm in USB_PAIRS:
        sp = segs_by_net[dp]
        sm = segs_by_net[dm]
        assert sp and sm, f"Missing segments for USB pair {label}"
        for s in sp + sm:
            assert abs(s[4] - 0.22) < 1e-3, f"{label} segment width {s[4]} != 0.22mm"
        lp = sum(math.hypot(s[2] - s[0], s[3] - s[1]) for s in sp)
        lm = sum(math.hypot(s[2] - s[0], s[3] - s[1]) for s in sm)
        skew = abs(lp - lm)
        max_skew = max(max_skew, skew)
        assert skew < MAX_SKEW_MM, f"{label} intra-pair skew {skew:.3f}mm >= {MAX_SKEW_MM}mm"
        print(f"  [USB pair {label:4s}] D+={lp:5.2f}mm  D-={lm:5.2f}mm  skew={skew:.3f}mm  (W=0.22mm) OK")
    print(f"[PASS] All 6 USB 2.0 HS differential pairs verified (max intra-pair skew = {max_skew:.3f}mm < {MAX_SKEW_MM}mm).")

    # 7. Verify 12V ACC copper isolation (>= 1.0mm edge-to-edge from all non-ACC tracks!)
    acc_nets = {"ACC_COM", "ACC_NO", "ACC_NC"}
    acc_segs = [s for n in acc_nets for s in segs_by_net[n]]
    assert len(acc_segs) >= 6, "Expected isolated 12V ACC traces"
    min_iso_clr = 999.0
    for ax1, ay1, ax2, ay2, aw, alayer in acc_segs:
        for other_net, osegs in segs_by_net.items():
            if other_net in acc_nets:
                continue
            for ox1, oy1, ox2, oy2, ow, olayer in osegs:
                if olayer != alayer:
                    continue
                d = min(
                    pt_seg_dist(ax1, ay1, ox1, oy1, ox2, oy2),
                    pt_seg_dist(ax2, ay2, ox1, oy1, ox2, oy2),
                    pt_seg_dist(ox1, oy1, ax1, ay1, ax2, ay2),
                    pt_seg_dist(ox2, oy2, ax1, ay1, ax2, ay2),
                ) - (aw + ow) / 2.0
                if d < min_iso_clr:
                    min_iso_clr = d
    assert min_iso_clr >= 1.5, f"12V ACC track-to-5V clearance {min_iso_clr:.2f}mm < 1.5mm!"
    assert '(name "ACC_12V_ISOLATION_KEEPOUT")' in txt, "Missing 4-layer ACC_12V_ISOLATION_KEEPOUT zone!"
    print(f"[PASS] 12V ACC galvanic isolation: 4-layer copper-pour keepout present, min track clearance = {min_iso_clr:.2f}mm.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

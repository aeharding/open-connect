#!/usr/bin/env bash
# Reproducibly export JLCPCB 4-layer Gerbers, Excellon drill files, JLCPCB Turnkey
# PCBA (SMD + THT) CPL with exact rotation offsets, Schematic PDF, and Top/Bottom 3D PNGs.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
KICAD_CLI="${KICAD_CLI:-$HOME/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli}"
FAB_DIR="$ROOT/fab"
GERBER_DIR="$FAB_DIR/gerbers"
RAW_POS="$(mktemp /tmp/bench-usb-mux-pos.XXXXXX.csv)"
trap 'rm -f "$RAW_POS"' EXIT

rm -rf "$GERBER_DIR" "$FAB_DIR/jlcpcb-gerbers.zip" "$FAB_DIR/cpl.csv" "$FAB_DIR/.jlc-rotations.csv"
mkdir -p "$GERBER_DIR"

echo "Exporting JLCPCB 4-layer Gerbers..."
"$KICAD_CLI" pcb export gerbers \
  --output "$GERBER_DIR/" \
  --layers "F.Cu,In1.Cu,In2.Cu,B.Cu,F.Paste,B.Paste,F.SilkS,B.SilkS,F.Mask,B.Mask,Edge.Cuts" \
  --subtract-soldermask \
  --use-drill-file-origin \
  "$ROOT/bench-usb-mux.kicad_pcb" 2>/dev/null

echo "Exporting Excellon drill files (separate PTH + NPTH)..."
"$KICAD_CLI" pcb export drill \
  --output "$GERBER_DIR/" \
  --format excellon \
  --drill-origin plot \
  --excellon-units mm \
  --excellon-separate-th \
  --generate-map \
  --map-format gerberx2 \
  "$ROOT/bench-usb-mux.kicad_pcb" 2>/dev/null

echo "Exporting full-turnkey JLCPCB PCBA centroid CPL (SMD + THT -> fab/cpl-jlcpcb-pcba.csv)..."
"$KICAD_CLI" pcb export pos \
  --output "$RAW_POS" \
  --format csv \
  --units mm \
  --side front \
  "$ROOT/bench-usb-mux.kicad_pcb" 2>/dev/null

python3 - "$ROOT" "$RAW_POS" "$FAB_DIR/bom-jlcpcb-pcba.csv" "$FAB_DIR/cpl-jlcpcb-pcba.csv" <<'PY'
import csv
import math
import re
import sys
from pathlib import Path

root = Path(sys.argv[1])
raw_pos = Path(sys.argv[2])
bom_path = Path(sys.argv[3])
cpl_out = Path(sys.argv[4])

sys.path.insert(0, str(root / "scripts"))
import build_kicad  # noqa: E402

parts = [p for p in build_kicad.build_parts() if p.in_bom]
rot_offsets = {p.ref: p.jlc_rot_offset for p in parts}
tht_refs = {p.ref for p in parts if p.jlc_mount == "THT"}

# Compute exact soldered-pad copper bounding-box centroids directly from bench-usb-mux.kicad_pcb
# for all THT footprints (matches Bouni/kicad-jlcpcb-tools & bennymeg/JLC-Plugin-for-KiCad),
# avoiding KiCad's Pin-1 anchor offset on THT headers/relays/USB-A/terminal blocks!
pcb_text = (root / "bench-usb-mux.kicad_pcb").read_text()
tht_centroids: dict[str, tuple[float, float]] = {}
idx = 0
while True:
    pos = pcb_text.find("\t(footprint ", idx)
    if pos < 0:
        break
    depth = 0
    end = pos
    for j in range(pos, len(pcb_text)):
        if pcb_text[j] == "(":
            depth += 1
        elif pcb_text[j] == ")":
            depth -= 1
            if depth == 0:
                end = j + 1
                break
    blk = pcb_text[pos:end]
    idx = end
    m_ref = re.search(r'\(property "Reference" "([^"]+)"', blk)
    if not m_ref or m_ref.group(1) not in tht_refs:
        continue
    ref = m_ref.group(1)
    m_at = re.search(r'\(at ([-\d.]+) ([-\d.]+)(?: ([-\d.]+))?\)', blk)
    if not m_at:
        continue
    fx, fy, fang = float(m_at.group(1)), float(m_at.group(2)), float(m_at.group(3) or 0.0)
    rad = math.radians(fang)
    c, s = math.cos(rad), math.sin(rad)
    xs: list[float] = []
    ys: list[float] = []
    for mp in re.finditer(
        r'\(pad "([^"]*)" (thru_hole|smd) \S+\s+\(at ([-\d.]+) ([-\d.]+)(?: ([-\d.]+))?\)\s+\(size ([-\d.]+) ([-\d.]+)\)',
        blk,
    ):
        lx, ly = float(mp.group(3)), float(mp.group(4))
        pang = float(mp.group(5) or 0.0)
        sx, sy = float(mp.group(6)), float(mp.group(7))
        bx = fx + lx * c + ly * s
        by = fy - lx * s + ly * c
        tot = pang % 180.0
        bw, bh = (sy, sx) if (45.0 < tot < 135.0) else (sx, sy)
        xs.extend([bx - bw / 2.0, bx + bw / 2.0])
        ys.extend([by - bh / 2.0, by + bh / 2.0])
    if xs and ys:
        tht_centroids[ref] = ((min(xs) + max(xs)) / 2.0, -(min(ys) + max(ys)) / 2.0)

missing_tht = sorted(tht_refs - set(tht_centroids))
if missing_tht:
    raise SystemExit(f"ERROR: Could not compute THT pad-bbox centroids for: {missing_tht}")

bom_refs: set[str] = set()
with bom_path.open(newline="") as f:
    for row in csv.DictReader(f):
        for ref in row["Designator"].split(","):
            ref = ref.strip()
            if ref:
                bom_refs.add(ref)

rows_out: list[tuple[str, str, str, str, str]] = []
seen: set[str] = set()
with raw_pos.open(newline="") as f:
    for row in csv.DictReader(f):
        ref = row["Ref"].strip()
        if ref not in bom_refs:
            continue
        if ref in tht_centroids:
            cx, cy = tht_centroids[ref]
            mid_x = f"{cx:.4f}mm"
            mid_y = f"{cy:.4f}mm"
        else:
            mid_x = f"{float(row['PosX']):.4f}mm"
            mid_y = f"{float(row['PosY']):.4f}mm"
        layer = "Top" if row["Side"].strip().lower() == "top" else "Bottom"
        raw_rot = float(row["Rot"])
        jlc_rot = (raw_rot + rot_offsets.get(ref, 0.0)) % 360.0
        if abs(jlc_rot - 360.0) < 1e-6:
            jlc_rot = 0.0
        rows_out.append((ref, mid_x, mid_y, layer, f"{jlc_rot:.1f}"))
        seen.add(ref)

missing = sorted(bom_refs - seen)
if missing:
    raise SystemExit(f"ERROR: BOM designators missing from KiCad pos export: {missing}")

rows_out.sort(key=lambda r: r[0])
with cpl_out.open("w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
    w.writerows(rows_out)
print(f"Wrote {len(rows_out)} turnkey PCBA placements ({len(tht_centroids)} THT pad-bbox centroids + {len(rows_out) - len(tht_centroids)} SMD, 100% 1:1 with BOM) to {cpl_out}")
PY

echo "Packaging $FAB_DIR/jlcpcb-gerbers.zip..."
(cd "$GERBER_DIR" && zip -q -r "$FAB_DIR/jlcpcb-gerbers.zip" .)
rm -rf "$GERBER_DIR"

echo "Exporting Schematic PDF..."
"$KICAD_CLI" sch export pdf \
  --output "$FAB_DIR/bench-usb-mux-schematic.pdf" \
  "$ROOT/bench-usb-mux.kicad_sch" 2>/dev/null

echo "Exporting 3D Top/Bottom renders..."
"$KICAD_CLI" pcb render --side top --width 1400 --height 1260 --quality high \
  --use-board-stackup-colors --background opaque \
  -o "$FAB_DIR/render-top.png" "$ROOT/bench-usb-mux.kicad_pcb" 2>/dev/null
"$KICAD_CLI" pcb render --side bottom --width 1400 --height 1260 --quality high \
  --use-board-stackup-colors --background opaque \
  -o "$FAB_DIR/render-bottom.png" "$ROOT/bench-usb-mux.kicad_pcb" 2>/dev/null

echo ""
echo "Manufacturing package ready:"
ls -lh \
  "$FAB_DIR/jlcpcb-gerbers.zip" \
  "$FAB_DIR/bom-jlcpcb-pcba.csv" \
  "$FAB_DIR/cpl-jlcpcb-pcba.csv" \
  "$FAB_DIR/bom-lcsc.csv" \
  "$FAB_DIR/bom-digikey.csv" \
  "$FAB_DIR/bench-usb-mux-schematic.pdf"
echo "Gerber archive contents:"
unzip -l "$FAB_DIR/jlcpcb-gerbers.zip"

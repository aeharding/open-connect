#!/usr/bin/env bash
# Reproducibly export JLCPCB 4-layer Gerbers, Excellon drill files, Schematic PDF,
# and Top/Bottom/Iso 3D PNG previews from bench-usb-mux.kicad_pcb/.kicad_sch.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
KICAD_CLI="${KICAD_CLI:-$HOME/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli}"
FAB_DIR="$ROOT/fab"
GERBER_DIR="$FAB_DIR/gerbers"

rm -rf "$GERBER_DIR" "$FAB_DIR/jlcpcb-gerbers.zip"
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

echo "Exporting SMD-only centroid CPL (fab/cpl.csv)..."
"$KICAD_CLI" pcb export pos \
  --output "$FAB_DIR/cpl.csv" \
  --format csv \
  --units mm \
  --side front \
  --smd-only \
  "$ROOT/bench-usb-mux.kicad_pcb" 2>/dev/null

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
ls -lh "$FAB_DIR/jlcpcb-gerbers.zip" "$FAB_DIR/bom-lcsc.csv" "$FAB_DIR/bom-digikey.csv" "$FAB_DIR/cpl.csv" "$FAB_DIR/bench-usb-mux-schematic.pdf"
echo "Gerber archive contents:"
unzip -l "$FAB_DIR/jlcpcb-gerbers.zip"

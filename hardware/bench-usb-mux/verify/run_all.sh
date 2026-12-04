#!/usr/bin/env bash
# Full automated pre-fabrication hardware verification suite for Open Connect Bench USB Matrix (Rev 2.0)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO_ROOT="$(cd "$ROOT/../.." && pwd)"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
KICAD_CLI="${KICAD_CLI:-$HOME/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli}"
TMP_DIR="$(mktemp -d)"
cleanup() {
  rm -rf "$TMP_DIR"
  rm -f "$ROOT/bench-usb-mux.kicad_prl"
}
trap cleanup EXIT

echo "================================================================="
echo "  Open Connect Bench USB Matrix & ACC Controller (Rev 2.0)       "
echo "================================================================="

echo ""
echo "[1/7] KiCad 10 Schematic ERC (--severity-all --exit-code-violations)..."
"$KICAD_CLI" sch erc --severity-all --exit-code-violations --format report \
  -o "$TMP_DIR/erc.rpt" "$ROOT/bench-usb-mux.kicad_sch" 2>/dev/null
grep -E 'ERC messages' "$TMP_DIR/erc.rpt"

echo ""
echo "[2/7] KiCad 10 PCB DRC + Schematic Parity (--refill-zones --severity-all --exit-code-violations)..."
"$KICAD_CLI" pcb drc --refill-zones --schematic-parity --severity-all --exit-code-violations \
  --format report -o "$TMP_DIR/drc.rpt" "$ROOT/bench-usb-mux.kicad_pcb" 2>/dev/null
grep -E '^\*\* Found' "$TMP_DIR/drc.rpt"

echo ""
echo "[3/7] Exhaustive 128-State Dual-Host Netlist Safety & Channel-Lockstep Proof..."
python3 "$ROOT/verify/verify_netlist.py"

echo ""
echo "[4/7] PCB 90-Ohm Diff-Pair Geometry, Skew, Ampacity, 4-Layer 12V Isolation & PCBA BOM<->CPL Audit..."
python3 "$ROOT/verify/verify_pcb_geometry.py"

echo ""
echo "[5/7] ngspice Worst-Case Analog Transient Simulations (DTR blocker, 4-Relay Inrush, VBUS Bleed)..."
python3 - "$ROOT/verify/sim" <<'PY'
import re, subprocess, sys
from pathlib import Path

sim_dir = Path(sys.argv[1])

def run_sim(name: str) -> dict[str, float]:
    out = subprocess.check_output(["ngspice", "-b", str(sim_dir / name)], text=True, stderr=subprocess.STDOUT)
    m = re.search(r"RESULT\s+(.*)", out)
    assert m, f"Missing RESULT line in {name}:\n{out}"
    vals = {}
    for kv in m.group(1).split():
        k, v = kv.split("=")
        vals[k] = float(v)
    return vals

# 1. DTR reset blocker
r1 = run_sim("dtr_reset_blocker.cir")
assert r1["vmin_run"] > 4.4, f"DTR blocker failed: vmin_run={r1['vmin_run']}"
assert r1["vmin_flash"] < 0.25, f"Flash reset failed: vmin_flash={r1['vmin_flash']}"
print(f"  [PASS] DTR Reset Blocker: J7 CLOSED min(RST)={r1['vmin_run']:.3f}V (>4.4V), J7 OPEN min(RST)={r1['vmin_flash']:.3f}V (<0.25V)")

# 2. Worst-case power rail inrush + 4-relay HF3FF coil voltage margin + concurrent 1.0A KAC load
r2 = run_sim("power_inrush.cir")
assert r2["vmin_rail"] > 3.75, f"BOARD_5V extreme 4.75V+1A droop too low: {r2['vmin_rail']}"
assert r2["vcoil_nom_ss"] > 4.00, f"Nominal 5.0V+1A 4-relay coil voltage too low vs 3.75V pickup: {r2['vcoil_nom_ss']}"
assert r2["vmax_flyback"] < 6.5, f"Flyback spike unclamped: {r2['vmax_flyback']}"
print(
    f"  [PASS] 4-Relay HF3FF Inrush + 1A KAC Load (63R min, Ron=3.25R): "
    f"5.0V nom V(coil)={r2['vcoil_nom_ss']:.3f}V (+{r2['vcoil_nom_ss']-3.75:.2f}V over 3.75V pickup), "
    f"4.75V extreme min(BOARD_5V)={r2['vmin_rail']:.3f}V / V(coil)={r2['vcoil_ss']:.3f}V, "
    f"flyback={r2['vmax_flyback']:.2f}V [Nano-USB-only V(coil)={r2['vcoil_nano_ss']:.3f}V -> J5 USB-C required]"
)

# 3. VBUS 0.0V unplug bleed
r3 = run_sim("vbus_bleed.cir")
t_ms = (r3["t_below_0v5"] - 0.001) * 1000.0
peak_w = (r3["v_bleed_peak"] ** 2) / 100.0
assert t_ms < 40.0, f"VBUS bleed too slow: {t_ms:.1f}ms"
assert r3["v_at_250ms"] < 0.01, f"VBUS residual at 250ms too high: {r3['v_at_250ms']}V"
assert peak_w < 0.30, f"R9 peak power too close to 0.5W rating: {peak_w}W"
print(f"  [PASS] VBUS 0.0V Bleed: <0.5V in {t_ms:.1f}ms, V(250ms)={r3['v_at_250ms']:.6f}V, R9 peak={peak_w:.3f}W (<0.5W)")
PY

echo ""
echo "[6/7] Firmware Compile & Host C++ Unit Tests..."
if [ -f "$ROOT/firmware/tests/test_mux_core.cpp" ]; then
  c++ -std=c++17 -Wall -Wextra -Werror -fsanitize=address,undefined \
    -I"$ROOT/firmware/bench_usb_mux" "$ROOT/firmware/tests/test_mux_core.cpp" -o "$TMP_DIR/test_mux_core"
  "$TMP_DIR/test_mux_core"
fi
if [ -f "$ROOT/firmware/bench_usb_mux/bench_usb_mux.ino" ] && command -v arduino-cli >/dev/null 2>&1; then
  AVR_PROP=()
  if [ -x /opt/homebrew/opt/avr-gcc@9/bin/avr-g++ ]; then
    mkdir -p "$TMP_DIR/avr-bin"
    ln -sf /opt/homebrew/opt/avr-binutils/bin/avr-* "$TMP_DIR/avr-bin/"
    ln -sf /opt/homebrew/opt/avr-gcc@9/bin/avr-* "$TMP_DIR/avr-bin/"
    AVR_PROP=(--build-property "compiler.path=$TMP_DIR/avr-bin/")
  fi
  arduino-cli compile --fqbn arduino:avr:nano:cpu=atmega328old "${AVR_PROP[@]}" --output-dir "$TMP_DIR/avr-old" "$ROOT/firmware/bench_usb_mux" >/dev/null
  arduino-cli compile --fqbn arduino:avr:nano:cpu=atmega328 "${AVR_PROP[@]}" --output-dir "$TMP_DIR/avr-new" "$ROOT/firmware/bench_usb_mux" >/dev/null
  echo "  [PASS] Arduino Nano firmware compiled to .hex for BOTH atmega328old (TZT CH340) and atmega328!"
fi

if [ -f "$REPO_ROOT/tests/test_bench_mux.py" ]; then
  echo ""
  echo "[7/7] Host CLI Unit Tests (tests/test_bench_mux.py)..."
  PYTHONPATH="$REPO_ROOT/tooling:$REPO_ROOT/tests" python3 -m unittest discover -s "$REPO_ROOT/tests" -p "test_bench_mux.py" -v
fi

echo ""
echo "ALL VERIFICATION CHECKS PASSED!"

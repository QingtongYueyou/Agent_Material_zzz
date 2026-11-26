#!/usr/bin/env bash
# Render test views and compute PSNR/SSIM/LPIPS for every trained model
# under FastGS/output/. Skips models that haven't been trained yet.

set -euo pipefail

FASTGS_DIR="${FASTGS_DIR:-$(cd "$(dirname "$0")/.." && pwd)/FastGS}"
cd "$FASTGS_DIR"

shopt -s nullglob
MODELS=( output/*/ )
if [ "${#MODELS[@]}" -eq 0 ]; then
    echo "No trained models found in $FASTGS_DIR/output/. Run train_all.sh first."
    exit 1
fi

echo "model,psnr,ssim,lpips,gaussians,train_time_s" > metrics_summary.csv

for d in "${MODELS[@]}"; do
    name=$(basename "$d")
    echo "============================================================"
    echo "[render] $name"
    echo "============================================================"
    python render.py -m "$d" --skip_train --quiet || { echo "[fail] render $name"; continue; }
    python metrics.py -m "$d" --quiet || { echo "[fail] metrics $name"; continue; }
    # metrics.py prints a results block; we keep the human-readable output and
    # also append the row to metrics_summary.csv if a results.json exists.
    if [ -f "$d/results.json" ]; then
        python - <<PY
import json, csv
with open(r"$d/results.json") as f:
    r = json.load(f)
row = {
    "model": r"$name",
    "psnr":  f"{r.get('PSNR', float('nan')):.4f}",
    "ssim":  f"{r.get('SSIM', float('nan')):.4f}",
    "lpips": f"{r.get('LPIPS', float('nan')):.4f}",
    "gaussians": r.get("Gaussian_Number", ""),
    "train_time_s": r.get("Train_Time", ""),
}
with open(r"metrics_summary.csv", "a", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(row))
    w.writerow(row)
PY
    fi
done

echo
echo "Summary written to $FASTGS_DIR/metrics_summary.csv"

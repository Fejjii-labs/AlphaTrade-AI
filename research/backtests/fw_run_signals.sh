#!/bin/bash
# Full-window backtest, step 1b: run the job lines printed by fw_chunks.py, 4 at a time
# (research only). Each line: <mode> <chunk_dir> <out.json> <SYMBOL> <tf>.
# Runs solxrp_signals.py (the 7/8 Dec wrapper, unchanged) from backend/ with the backend venv.
# Usage: fw_run_signals.sh <jobs.txt> <log_dir> [parallel]
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
JOBS=$1 LOGS=$2 P=${3:-4}
export PY=${PY:-.venv/bin/python}  # the backend virtualenv (set PY to use another one)
cd "$HERE/../../backend"
run_one() {
  mode=$1 dir=$2 out=$3 sym=$4 tf=$5 logs=$6 here=$7
  log="$logs/sig_$(basename "$out" .json).log"
  start=$(date +%s)
  if [ "$mode" = dline ]; then
    PYTHONPATH=src "$PY" "$here/solxrp_signals.py" dline "$dir" "$out.tmp" "$sym" "$tf" > "$log" 2>&1
  elif [ "$mode" = sfp ]; then
    SFP_MIN_SWEEP=0.003 PYTHONPATH=src "$PY" "$here/solxrp_signals.py" sfp "$dir" "$dir" "$out.tmp" "$sym" "$tf" > "$log" 2>&1
  else
    PYTHONPATH=src "$PY" "$here/solxrp_signals.py" nested "$dir" "$dir" "$out.tmp" "$sym" "$tf" > "$log" 2>&1
  fi
  rc=$?
  if [ $rc -eq 0 ]; then mv "$out.tmp" "$out"; echo "ok $(basename "$out") $(( $(date +%s) - start ))s"; else echo "FAIL $(basename "$out") rc=$rc"; fi
}
export -f run_one
xargs -P "$P" -L 1 bash -c 'run_one "$0" "$1" "$2" "$3" "$4" "'"$LOGS"'" "'"$HERE"'"' < "$JOBS"

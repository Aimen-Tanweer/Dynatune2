#!/bin/bash
# usage: harness/run_phase3.sh   (from the repo root, Git Bash)
# Runs the Phase 3 sequence: Fig 6 runs that have no complete result yet, then Fig 5 (raft, dynatune x10), then plots.
# Each run uses a fresh cluster. If a run aborts because AC power left Online (exit 2), wait for AC power to return
# and rerun that configuration from scratch (up to 5 attempts). Any other failure stops the sequence.
cd "$(dirname "$0")/.." || exit 1
LOG=results/phase3-runner.log; mkdir -p results/fig6 results/fig5
log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $*" | tee -a "$LOG"; }
ac_online() { python -c "
import ctypes,sys
class S(ctypes.Structure): _fields_=[('a',ctypes.c_ubyte),('b',ctypes.c_ubyte),('c',ctypes.c_ubyte),('d',ctypes.c_ubyte),('e',ctypes.c_ulong),('f',ctypes.c_ulong)]
s=S(); ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)); sys.exit(0 if s.a==1 else 1)"; }
attempt() {  # attempt <label> <command...>
  local label=$1; shift
  for try in 1 2 3 4 5; do
    until ac_online; do log "$label: waiting for AC power"; sleep 30; done
    log "$label: start (attempt $try)"; "$@"; local rc=$?
    log "$label: exit $rc"
    [ $rc -eq 0 ] && return 0
    [ $rc -ne 2 ] && return $rc
  done
  return 2
}
run_done() {  # a Fig 6 run is complete if its meta.json says aborted=null
  python -c "import json,sys; sys.exit(0 if json.load(open(sys.argv[1])).get('aborted') is None else 1)" "results/fig6/$1.meta.json" 2>/dev/null
}
for r in "dynatune radical" "dynatune gradual" "raft gradual" "raft radical" "raft-low gradual" "raft-low radical"; do
  set -- $r
  if run_done "$1-$2"; then log "fig6 $1-$2: already complete, skipping"; continue; fi
  attempt "fig6 $1-$2" python harness/delay_sweep.py "$1" "$2" "results/fig6/$1-$2.csv" || { log "stopping"; exit 1; }
done
python harness/plot_fig5_6.py fig6 >> "$LOG" 2>&1
for m in raft dynatune; do
  attempt "fig5 $m" python harness/peak_throughput.py "$m" 10 "results/fig5/$m.csv" || { log "stopping"; exit 1; }
done
python harness/plot_fig5_6.py fig5 >> "$LOG" 2>&1
harness/cluster.sh down
log "phase 3 sequence done"

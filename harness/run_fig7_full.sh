#!/bin/bash
# usage: harness/run_fig7_full.sh   (from the repo root, Git Bash)
# Fig 7 full runs, in order: dynatune debug, fixk debug, fixk info, dynatune info (loss 0 -> 30 -> 0 %, 3 min/step).
# Before each run: AC power Online, no n1-n5 / dt-clock* containers, existing outputs not overwritten, clock probe PASS.
# After each run: clock_check.py (VM clock log, no backward step > 0.4 s) and, for debug runs, rtt_check.py.
# A rejected run is moved to results/fig7/_partial/<run>-<UTC stamp>/ and the sequence continues (no rerun).
# Any precondition failure, failed probe, power abort (exit 2) or other run failure stops the sequence.
cd "$(dirname "$0")/.." || exit 1
D=results/fig7; LOG=$D/runner.log; mkdir -p "$D"
log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $*" | tee -a "$LOG"; }
ac_online() { python -c "
import ctypes,sys
class S(ctypes.Structure): _fields_=[('a',ctypes.c_ubyte),('b',ctypes.c_ubyte),('c',ctypes.c_ubyte),('d',ctypes.c_ubyte),('e',ctypes.c_ulong),('f',ctypes.c_ulong)]
s=S(); ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)); sys.exit(0 if s.a==1 else 1)"; }
reject() {  # reject <run> <reason>: move every file of the run to _partial/
  local dst="$D/_partial/$1-$(date -u +%Y%m%dT%H%M%SZ)"; mkdir -p "$dst/raw"
  mv "$D/$1".* "$dst/" 2>/dev/null; mv "$D/raw/$1"-n[1-5].log.gz "$dst/raw/" 2>/dev/null
  log "$1: REJECTED ($2), moved to $dst"
}
for r in "dynatune full dynatune" "fixk full fixk" "fixk full-info fixk-info" "dynatune full-info dynatune-info"; do
  set -- $r; m=$1; sch=$2; run=$3
  ac_online || { log "$run: AC power not Online before start; stopping"; exit 2; }
  if docker ps -a --format '{{.Names}}' | grep -Eq '^(n[1-5]|dt-clock.*)$'; then log "$run: old cluster/probe container present; stopping"; exit 1; fi
  if ls "$D/$run".* >/dev/null 2>&1; then log "$run: outputs already exist in $D; not overwriting; stopping"; exit 1; fi
  log "$run: clock probe"; python harness/clock_probe.py 0.4 >> "$LOG" 2>&1 || { log "$run: PROBE FAIL; stopping"; exit 1; }
  log "$run: start ($m $sch)"; python harness/loss_sweep.py "$m" "$sch" "$D/$run.csv" >> "$LOG" 2>&1; rc=$?
  log "$run: loss_sweep exit $rc"
  if [ $rc -eq 2 ]; then log "$run: aborted (power); logs saved, cluster down; stopping"; exit 2; fi
  if [ $rc -ne 0 ]; then log "$run: failed (exit $rc); stopping"; exit 1; fi
  python harness/clock_check.py "$D" "$run" >> "$LOG" 2>&1; cc=$?
  ok=1; [ $cc -eq 0 ] || { ok=0; why="clock log"; }
  if [ "$sch" = full ]; then
    out=$(python harness/rtt_check.py "$D" "$run"); echo "$out" >> "$LOG"
    echo "$out" | grep -q " ACCEPT $run" || { ok=0; why="${why:+$why + }rtt_check"; }
  fi
  if [ $ok -eq 1 ]; then log "$run: ACCEPTED"; else reject "$run" "$why"; fi
  why=""
done
bash harness/cluster_p4.sh down
python harness/plot_fig7.py "$D" >> "$LOG" 2>&1
log "fig7 full sequence done"

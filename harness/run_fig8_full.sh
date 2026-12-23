#!/bin/bash
# usage: harness/run_fig8_full.sh   (from the repo root, Git Bash)
# Fig 8 emulated, full runs: four batches of 100 leader crashes, Raft, Dynatune, Raft, Dynatune, each on a fresh
# cluster (harness/geo_failover.py: ping, TCP/UDP echo gate, clock log, Fig 4 method). Results in results/fig8-emulated/.
# Before each batch: AC power Online, no n1-n5 / dt-* containers, outputs not overwritten, clock probe PASS
# (a failed probe is retried once). A batch that stops early (power abort exit 2, failed checks exit 3, error) is moved
# to results/fig8-emulated/_partial/<batch>-<UTC stamp>/ and the sequence stops; finished batches are kept.
cd "$(dirname "$0")/.." || exit 1
D=results/fig8-emulated; LOG=$D/runner.log; mkdir -p "$D"
log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $*" | tee -a "$LOG"; }
ac_online() { python -c "
import ctypes,sys
class S(ctypes.Structure): _fields_=[('a',ctypes.c_ubyte),('b',ctypes.c_ubyte),('c',ctypes.c_ubyte),('d',ctypes.c_ubyte),('e',ctypes.c_ulong),('f',ctypes.c_ulong)]
s=S(); ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)); sys.exit(0 if s.a==1 else 1)"; }
keep_partial() {  # keep_partial <batch> <reason>
  local dst="$D/_partial/$1-$(date -u +%Y%m%dT%H%M%SZ)"; mkdir -p "$dst/raw"
  mv "$D/$1".* "$dst/" 2>/dev/null; mv "$D/raw/$1"-n[1-5].log.gz "$dst/raw/" 2>/dev/null
  log "$1: kept separately in $dst ($2)"
}
for b in "raft raft-b1" "dynatune dynatune-b1" "raft raft-b2" "dynatune dynatune-b2"; do
  set -- $b; m=$1; batch=$2
  ac_online || { log "$batch: AC power not Online before start; stopping"; exit 2; }
  if docker ps -a --format '{{.Names}}' | grep -Eq '^(n[1-5]|dt-.*)$'; then log "$batch: old cluster/helper container present; stopping"; exit 1; fi
  if ls "$D/$batch".* >/dev/null 2>&1; then log "$batch: outputs already exist; not overwriting; stopping"; exit 1; fi
  log "$batch: clock probe"
  if ! python harness/clock_probe.py 0.4 >> "$LOG" 2>&1; then
    log "$batch: probe failed, retrying once"
    python harness/clock_probe.py 0.4 >> "$LOG" 2>&1 || { log "$batch: PROBE FAIL twice; stopping"; exit 1; }
  fi
  log "$batch: start ($m, 100 crashes)"; python harness/geo_failover.py "$m" 100 "$D/$batch.csv" >> "$LOG" 2>&1; rc=$?
  log "$batch: geo_failover exit $rc"
  case $rc in
    0) log "$batch: done" ;;
    2) keep_partial "$batch" "power abort"; log "stopping (power)"; exit 2 ;;
    3) keep_partial "$batch" "pre-trial check failed twice"; log "stopping (check)"; exit 3 ;;
    *) keep_partial "$batch" "error exit $rc"; log "stopping (error)"; exit 1 ;;
  esac
done
bash harness/cluster_p4.sh down
log "fig8 full sequence done"

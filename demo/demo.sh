#!/usr/bin/env bash
# Raft vs Dynatune live failover demo (see demo/README.md). Run from Git Bash, from anywhere.
# usage: bash demo/demo.sh check | up | open | down | terminal | status | stats | compare [--n 10]
cd "$(dirname "$0")/.." || exit 1
PY=${PYTHON:-python}
command -v "$PY" >/dev/null 2>&1 || PY=python3
export MSYS_NO_PATHCONV=1 PYTHONUTF8=1
case "$1" in
  check|up|open|down|terminal|status|stats|compare) exec "$PY" -u demo/demo.py "$@" ;;
  *) echo "usage: bash demo/demo.sh check | up | open | down | terminal | status | stats | compare [--n 10]"; exit 2 ;;
esac

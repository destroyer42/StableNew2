#!/bin/bash
usage() {
  cat <<'TXT'
usage: quick_checks.sh        (run at the root of a worktree)
The quick static checks side by side, no tests. "name 0" means good; exits 1 when any check fails.
Environment: STABLENEW_PYTHON (default: python).
TXT
}
[ $# -eq 0 ] || { usage; exit 0; }
[ -f tools/ci/doc_budget.py ] || { usage; exit 0; }
export PYTHONPATH=. PYTHONIOENCODING=utf-8
PY="${STABLENEW_PYTHON:-python}"
O="$(mktemp -d)"
run() {
  n=$1; shift
  "$@" > "$O/$n.txt" 2>&1; c=$?
  echo "$n $c"
  [ $c -eq 0 ] || { : > "$O/failed"; tail -8 "$O/$n.txt"; }
}
run ruff ruff check . &
run surface "$PY" -B tools/ci/check_controller_surface.py &
run arch "$PY" -B tools/ci/run_architecture_ratchets.py &
run docs "$PY" -B tools/ci/doc_budget.py &
run help "$PY" -B tools/help_wiki.py check &
run contract "$PY" -B tools/phone_contract.py --check &
run ruff-ratchets "$PY" -B tools/ci/run_ruff_ratchets.py &
run mypy "$PY" -B tools/ci/run_mypy_ratchet.py &
run vocabulary "$PY" -B tools/orchestrator/vocabulary.py . &
wait
status=0; [ -f "$O/failed" ] && status=1
rm -rf "$O"
exit $status

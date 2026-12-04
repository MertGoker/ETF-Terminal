#!/usr/bin/env bash
# Rebuild every number in the report from the stored data, in order.
#
#   python3 -m venv .venv && source .venv/bin/activate
#   pip install -r requirements.txt
#   ./reproduce.sh            # full run, ~2 hours (the genetic search is ~1.5 h)
#   ./reproduce.sh --skip-ga  # keep the frozen parameters in portfolio/_cache
#
# Each step stops the run on failure; the two verify steps must pass before
# any number is quoted.
set -euo pipefail
cd "$(dirname "$0")"
PY="${PYTHON:-python3}"
step() { echo; echo "=== $* ($(date +%H:%M:%S))"; "$PY" "$@"; }

step portfolio/build_panel.py          # web/data -> portfolio/_cache/panel.npz
step portfolio/verify_data.py          # data-layer checks
step portfolio/verify_portfolio.py     # model checks, incl. no-look-ahead rerun
step portfolio/bench_runtime.py        # runtime vs universe size
if [[ "${1:-}" != "--skip-ga" ]]; then
  step portfolio/run_ga.py             # parameter search, in-sample only, frozen
fi
step portfolio/run_all.py              # A0-A4 vs cash and indices, both regimes
step portfolio/significance.py         # rank IC and quintile spread tests
step portfolio/bench_components.py     # runtime of each component vs its own size
step portfolio/announce.py --all       # the 77 weekly allocations
step portfolio/archive_compare.py      # archived v4 strategy vs evolving v5
step portfolio/export_web.py           # dashboard data (web/data/algo.json)
step report/build_figures.py           # report figures from the caches
echo; echo "=== done ($(date +%H:%M:%S))"

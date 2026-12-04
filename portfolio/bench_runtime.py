#!/usr/bin/env python3
"""
Measured runtime as the universe grows.

The brief asks for computational complexity *and* measured runtime as input
size grows, which are different claims: the first is what the code should
do, the second is what it actually does. Where they disagree the measurement
wins, and the gap is usually library overhead dominating at small n.

Each stage is timed separately so the scaling can be attributed:

    signal scan      O(n·d) to build the window, O(n log n) to rank
    covariance       O(n²T) — the Gram product dominates everything else
    ERC solve        O(k·m²) for k iterations on the m-name shortlist,
                     which is bounded by n_hold and does not grow with n
    regime (HMM)     O(i·T·k²), independent of n apart from the feature
    one decision     all of the above, end to end

A power law is fitted to each column so the empirical exponent can be put
next to the theoretical one.

    python3 portfolio/bench_runtime.py
"""
from __future__ import annotations

import json
import os
import sys
import time
import warnings

warnings.filterwarnings("ignore")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from portfolio.cash import HURDLE_LEAD, cash_index  # noqa: E402
from portfolio.covariance import ledoit_wolf  # noqa: E402
from portfolio.data import PriceBook  # noqa: E402
from portfolio.optimizer import WeightParams, equal_risk_contribution, target_weights  # noqa: E402
from portfolio.regime import read_regime  # noqa: E402
from portfolio.signals import SignalParams, score  # noqa: E402

SIZES = [50, 100, 200, 400, 800, 1600, 3200]
REPEATS = 3
AT = "2026-09-25"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_cache", "runtime.json")


def timeit(fn, repeats: int = REPEATS) -> float:
    """Best of n — the minimum is the cleanest estimate of the real cost."""
    best = float("inf")
    for _ in range(repeats):
        t0 = time.perf_counter()
        fn()
        best = min(best, time.perf_counter() - t0)
    return best


def fit_exponent(ns: list[int], ts: list[float]) -> float:
    """Slope of log(time) on log(n): the empirical scaling exponent."""
    ok = [(n, t) for n, t in zip(ns, ts) if t > 0 and np.isfinite(t)]
    if len(ok) < 3:
        return float("nan")
    x = np.log([n for n, _ in ok])
    y = np.log([t for _, t in ok])
    return float(np.polyfit(x, y, 1)[0])


def main():
    book = PriceBook.load()
    view = book.as_of(AT)
    cidx = cash_index(book, "2025-06-01", AT, budget=1.0, market="TR", lead=HURDLE_LEAD)
    sp, wp = SignalParams(), WeightParams()

    pool = view.eligible(min_history=252, min_adv=0, investable_only=True)
    print(f"-> pool {len(pool)} funds on {AT}, best of {REPEATS}\n")
    print(f"  {'n':>6}{'signal':>11}{'cov':>11}{'erc':>11}{'regime':>11}{'decision':>11}")
    print("  " + "-" * 56)

    rows = []
    for n in SIZES:
        if n > len(pool):
            break
        keys = pool[:n]

        t_sig = timeit(lambda: score(view, keys, sp, rf_window_return=0.30))
        sc = score(view, keys, sp, rf_window_return=0.30).dropna(subset=["score"])
        shortlist = list(sc.head(wp.n_hold * 3).index)
        rets = view.aligned_returns(252, shortlist)
        hold = list(sc.head(wp.n_hold).index)
        hold = [k for k in hold if k in rets.columns]

        t_cov = timeit(lambda: ledoit_wolf(rets[hold])) if hold else float("nan")
        Sigma, _ = ledoit_wolf(rets[hold]) if hold else (None, 0)
        t_erc = timeit(lambda: equal_risk_contribution(Sigma.to_numpy())) if hold else float("nan")
        t_reg = timeit(lambda: read_regime(view, keys[:min(150, n)]), repeats=1)

        def one_decision():
            s = score(view, keys, sp, rf_window_return=0.30).dropna(subset=["score"])
            wide = list(s.head(wp.n_hold * 3).index)
            r = view.aligned_returns(252, wide)
            s = s.loc[[k for k in s.index if k in r.columns]]
            h = list(s.head(wp.n_hold).index)
            if not h:
                return
            S, _ = ledoit_wolf(r[h])
            target_weights(s, S, book.meta, wp, exposure=1.0)

        t_dec = timeit(one_decision, repeats=1)

        rows.append({"n": n, "signal": t_sig, "covariance": t_cov, "erc": t_erc,
                     "regime": t_reg, "decision": t_dec, "shortlist": len(hold)})
        print(f"  {n:>6}{t_sig*1e3:>10.1f}m{t_cov*1e3:>10.1f}m{t_erc*1e6:>10.0f}µ"
              f"{t_reg*1e3:>10.1f}m{t_dec*1e3:>10.1f}m")

    ns = [r["n"] for r in rows]
    print("\n  empirical scaling exponent (log-log slope):")
    theory = {"signal": "O(n·d + n log n) → ~1",
              "covariance": "O(m²T), m capped → ~0",
              "erc": "O(k·m²), m capped → ~0",
              "regime": "O(n·d) feature + O(i·T·k²) → ~1",
              "decision": "dominated by the signal scan → ~1"}
    exps = {}
    for col in ("signal", "covariance", "erc", "regime", "decision"):
        e = fit_exponent(ns, [r[col] for r in rows])
        exps[col] = e
        print(f"    {col:<12} measured {e:+.2f}   theory {theory[col]}")

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump({"at": AT, "repeats": REPEATS, "rows": rows,
                   "exponents": exps, "theory": theory,
                   "measuredAt": pd.Timestamp.utcnow().isoformat(timespec="seconds")},
                  fh, indent=1)
    print(f"\n-> {OUT}")


if __name__ == "__main__":
    main()

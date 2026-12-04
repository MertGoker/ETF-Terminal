#!/usr/bin/env python3
"""
Measured runtime of each self-implemented component against its *own*
input size.

`bench_runtime.py` grows the fund universe n and times one decision end to
end; several stages are flat there because the shortlist is capped at
n_hold. This script removes the cap and grows the quantity each algorithm's
complexity is actually stated in:

    component                 input size        theory
    ranking engine            n funds           O(n·d + n log n)
    Ledoit-Wolf shrinkage     m names, T=252    O(m²·T)
    ERC fixed point           m names           O(k·m²)
    trade sizer (bands)       n positions       O(n)
    Baum-Welch HMM            T observations    O(i·T·K²), K=2
    genetic search            G·P evaluations   O(G·P·B)

Real returns are used wherever the panel has enough of them; the HMM is
timed on a synthetic two-regime series so T can exceed the panel length.
A power law t = c·size^b is fitted on the upper half of each size grid,
where fixed overhead no longer dominates.

    python3 portfolio/bench_components.py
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

from portfolio.covariance import ledoit_wolf  # noqa: E402
from portfolio.data import PriceBook  # noqa: E402
from portfolio.genetic import load_frozen  # noqa: E402
from portfolio.optimizer import equal_risk_contribution  # noqa: E402
from portfolio.regime import TwoStateHMM  # noqa: E402
from portfolio.signals import SignalParams, score  # noqa: E402
from portfolio.trading import CostModel, TradeParams, plan_trades  # noqa: E402

AT = "2026-09-25"
REPEATS = 5
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_cache",
                   "runtime_components.json")


def best_of(fn, repeats: int = REPEATS) -> float:
    best = float("inf")
    for _ in range(repeats):
        t0 = time.perf_counter()
        fn()
        best = min(best, time.perf_counter() - t0)
    return best


def exponent(sizes, times) -> float:
    """log-log slope over the upper half of the grid."""
    k = max(3, len(sizes) // 2)
    x, y = np.log(sizes[-k:]), np.log(times[-k:])
    return float(np.polyfit(x, y, 1)[0])


def erc_iterations(S: np.ndarray, tol: float = 1e-9, max_iter: int = 500) -> int:
    """Same update as optimizer.equal_risk_contribution, counting steps."""
    n = S.shape[0]
    d = np.sqrt(np.clip(np.diag(S), 1e-12, None))
    w = (1 / d) / (1 / d).sum()
    b = np.full(n, 1 / n)
    for it in range(1, max_iter + 1):
        rc = w * (S @ w)
        share = rc / rc.sum()
        if np.abs(share - b).max() < tol:
            return it
        w = w * np.sqrt(b / np.clip(share, 1e-12, None))
        w /= w.sum()
    return max_iter


def main():
    book = PriceBook.load()
    view = book.as_of(AT)
    pool = view.eligible(min_history=252, min_adv=0, investable_only=True)
    rets_all = view.aligned_returns(252, pool[:1200]).dropna(axis=1, how="any")
    print(f"-> {len(pool)} eligible funds on {AT}; {rets_all.shape[1]} with a full "
          f"252-day aligned return window\n")
    out: dict = {"at": AT, "repeats": REPEATS, "components": {}}

    def record(name, size_label, theory, sizes, times, extra=None):
        b = exponent(np.array(sizes, float), np.array(times, float))
        out["components"][name] = {"size": size_label, "theory": theory,
                                   "sizes": sizes, "seconds": times,
                                   "exponent": b, **(extra or {})}
        print(f"  {name:<22} b = {b:+.2f}   ({theory})")
        for s, t in zip(sizes, times):
            print(f"      {size_label}={s:>6}  {t*1e3:10.3f} ms")

    # 1. ranking engine against n
    sp = SignalParams()
    sizes = [n for n in (100, 200, 400, 800, 1600, 3200) if n <= len(pool)]
    times = [best_of(lambda n=n: score(view, pool[:n], sp, rf_window_return=0.3), 3)
             for n in sizes]
    record("ranking engine", "n", "O(n·d + n log n) -> b≈1", sizes, times)

    # 2. Ledoit-Wolf against m (T = 252 fixed)
    ms = [m for m in (10, 20, 40, 80, 160, 320, 640) if m <= rets_all.shape[1]]
    times = [best_of(lambda m=m: ledoit_wolf(rets_all.iloc[:, :m])) for m in ms]
    record("ledoit-wolf", "m", "O(m²·T) -> b≈2", ms, times)

    # 3. ERC fixed point against m
    sigmas = {m: ledoit_wolf(rets_all.iloc[:, :m])[0].to_numpy() for m in ms}
    times = [best_of(lambda m=m: equal_risk_contribution(sigmas[m])) for m in ms]
    iters = [erc_iterations(sigmas[m]) for m in ms]
    per_iter = [t / max(k, 1) for t, k in zip(times, iters)]
    record("erc solver", "m", "O(k·m²) -> b≈2 per iteration", ms, times,
           {"iterations": iters, "secondsPerIteration": per_iter,
            "exponentPerIteration": exponent(np.array(ms, float), np.array(per_iter))})

    # 3b. one ERC iteration on larger synthetic covariance matrices, where the
    # m² matrix-vector product finally outweighs the fixed per-call overhead
    big = [250, 500, 1000, 2000, 4000]
    per = []
    for m in big:
        F = np.random.default_rng(m).normal(size=(m, 5))      # 5-factor structure
        S = F @ F.T * 1e-5 + np.diag(np.full(m, 4e-4))
        w = np.full(m, 1.0 / m)
        bvec = np.full(m, 1.0 / m)

        def step(S=S, w=w, bvec=bvec):
            ww = w.copy()
            for _ in range(10):
                rc = ww * (S @ ww)
                ww = ww * np.sqrt(bvec / (rc / rc.sum()))
                ww /= ww.sum()
        per.append(best_of(step, 3) / 10)
    record("erc iteration (synthetic)", "m", "O(m²) per iteration -> b≈2", big, per)

    # 4. trade sizer against n positions
    rng = np.random.default_rng(0)
    cm, tp = CostModel(), TradeParams()
    keys_all = list(book.meta.index)
    ns = [n for n in (100, 200, 400, 800, 1600, 3200, 6400) if n <= len(keys_all)]
    times = []
    for n in ns:
        k = keys_all[:n]
        tgt = pd.Series(rng.dirichlet(np.ones(n)), index=k)
        held = pd.Series(rng.dirichlet(np.ones(n)), index=k)
        times.append(best_of(lambda: plan_trades(tgt, held, book.meta, cm, tp)))
    record("trade sizer", "n", "O(n) -> b≈1", ns, times)

    # 5. Baum-Welch against T, fixed iteration count
    Ts = [250, 500, 1000, 2000, 4000, 8000]
    times = []
    for T in Ts:
        state = (np.sin(np.arange(T) / 60.0) > 0.3).astype(float)
        x = np.log(0.12 + 0.18 * state) + rng.normal(0, 0.15, T)
        hmm = TwoStateHMM(n_iter=20, tol=-1.0)       # tol < 0: exactly 20 iterations
        times.append(best_of(lambda: hmm.fit(x), 3))
    record("baum-welch hmm", "T", "O(i·T·K²) -> b≈1", Ts, times)

    # 6. genetic search: cost per evaluation from the frozen run
    f = load_frozen()
    if f:
        per_eval = f["seconds"] / max(1, f["evaluations"])
        out["components"]["genetic search"] = {
            "size": "G·P", "theory": "O(G·P·B), B = one in-sample backtest",
            "evaluations": f["evaluations"], "seconds": f["seconds"],
            "secondsPerEvaluation": per_eval,
            "population": f["population"], "generations": f["generations"]}
        print(f"  {'genetic search':<22} {f['evaluations']} evaluations, "
              f"{per_eval:.1f}s each, {f['seconds']/60:.1f} min total")

    out["measuredAt"] = pd.Timestamp.utcnow().isoformat(timespec="seconds")
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=1)
    print(f"\n-> {OUT}")


if __name__ == "__main__":
    main()

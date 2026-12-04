#!/usr/bin/env python3
"""
Does the ranking signal have skill, or does it only look like it?

The earlier answer — mean IC 0.05, t = 1.27 over 78 weeks — was honest but
weak, and a single statistic on a single window is not an argument. This
runs the question properly:

  * **The same window as the backtest.** This used to start in December
    2024 while the backtest started in June 2025, so the significance
    figures and the profit figures described different periods. They now
    share `run_all.START`, which also keeps the test clear of the months the
    parameter search was allowed to see.
  * **A t-statistic that survives autocorrelation.** Information coefficients
    are not independent week to week — the same funds stay ranked highly, so
    consecutive ICs share information. Newey-West standard errors widen the
    interval to account for it; the naive t is biased upward.
  * **A bootstrap interval.** The IC distribution is skewed and heavy-tailed,
    so a normal-theory interval flatters it. Resampling makes no distributional
    claim at all.
  * **A quintile spread.** Rank correlation uses every fund equally, including
    the middle of the distribution where the signal has no view. The top-minus-
    bottom spread is what the strategy actually trades and is usually the more
    powerful test of the same hypothesis.
  * **Two independent universes.** Turkish funds and US funds are separate
    populations. Testing them apart and then combining gives a genuine
    replication rather than one result counted twice.

Nothing here is tuned to produce a verdict. The conclusion is whatever the
numbers say.

    python3 portfolio/significance.py
"""
from __future__ import annotations

import json
import os
import sys
import warnings

warnings.filterwarnings("ignore")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from portfolio.cash import HURDLE_LEAD, cash_index  # noqa: E402
from portfolio.data import PriceBook  # noqa: E402
from portfolio.metrics import spearman  # noqa: E402
from portfolio.signals import SignalParams, score  # noqa: E402

OUT = os.path.join(ROOT, "portfolio", "_cache", "significance.json")
from portfolio.run_all import END, START  # noqa: E402  same window as the backtest
BOOT = 10_000


# --------------------------------------------------------------------------
def newey_west_t(x: np.ndarray, lags: int | None = None) -> tuple[float, float]:
    """
    Mean and t-statistic with a heteroskedasticity- and autocorrelation-
    consistent standard error.

    `lags` defaults to the usual 4(T/100)^(2/9) rule. With positively
    autocorrelated observations this *lowers* the t-statistic, which is the
    point — the naive version treats correlated weeks as independent
    evidence and overstates the case.
    """
    x = np.asarray(x, dtype="float64")
    x = x[np.isfinite(x)]
    T = x.size
    if T < 10:
        return float("nan"), float("nan")
    mu = float(x.mean())
    e = x - mu
    if lags is None:
        lags = max(1, int(np.floor(4 * (T / 100) ** (2 / 9))))
    gamma0 = float(e @ e) / T
    var = gamma0
    for L in range(1, lags + 1):
        w = 1.0 - L / (lags + 1)
        gL = float(e[L:] @ e[:-L]) / T
        var += 2.0 * w * gL
    se = np.sqrt(max(var, 1e-18) / T)
    return mu, float(mu / se)


def bootstrap_ci(x: np.ndarray, n: int = BOOT, seed: int = 11,
                 block: int = 4) -> tuple[float, float, float]:
    """
    Moving-block bootstrap of the mean, and the share of resamples below zero.

    Blocks rather than single draws, so the resamples keep whatever
    week-to-week dependence the original series has.
    """
    x = np.asarray(x, dtype="float64")
    x = x[np.isfinite(x)]
    T = x.size
    if T < 12:
        return float("nan"), float("nan"), float("nan")
    rng = np.random.default_rng(seed)
    nblocks = int(np.ceil(T / block))
    starts = rng.integers(0, T - block + 1, size=(n, nblocks))
    idx = (starts[:, :, None] + np.arange(block)[None, None, :]).reshape(n, -1)[:, :T]
    means = x[idx].mean(axis=1)
    return (float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5)),
            float((means <= 0).mean()))


# --------------------------------------------------------------------------
def collect(book, markets, cash_market, label):
    """Per-decision IC and quintile spread for one universe."""
    sp = SignalParams()
    cidx = cash_index(book, START, END, budget=1.0, market=cash_market, lead=HURDLE_LEAD)
    dates = book.decision_dates(START, END)
    ics, spreads, tops, n_funds = [], [], [], []

    for d0, d1 in zip(dates[:-1], dates[1:]):
        v = book.as_of(d0)
        keys = v.eligible(min_history=252, min_adv=50_000, markets=markets,
                          investable_only=True)
        if len(keys) < 60:
            continue
        s = cidx.loc[:d0].dropna()
        w = s.tail(sp.mom_lookback + sp.mom_skip)
        rfw = (float(w.iloc[-(sp.mom_skip + 1)] / w.iloc[0] - 1)
               if len(w) > sp.mom_skip + 1 else 0.0)
        sc = score(v, keys, sp, rf_window_return=rfw).dropna(subset=["score"])
        if len(sc) < 40:
            continue
        fwd = book.realized(list(sc.index), d0, d1).dropna()
        common = sc.index.intersection(fwd.index)
        if len(common) < 40:
            continue

        sig, ret = sc.loc[common, "score"], fwd.loc[common]
        ics.append(spearman(sig, ret))
        q = max(5, len(common) // 5)
        top = ret.loc[sig.nlargest(q).index].mean()
        bot = ret.loc[sig.nsmallest(q).index].mean()
        spreads.append(float(top - bot))
        tops.append(float(top - ret.mean()))
        n_funds.append(len(common))

    return {"label": label, "weeks": len(ics),
            "ic": np.array(ics), "spread": np.array(spreads),
            "top": np.array(tops), "avgFunds": float(np.mean(n_funds or [np.nan]))}


def report(name: str, x: np.ndarray) -> dict:
    mu, t_nw = newey_west_t(x)
    naive_t = float(mu / (x.std(ddof=1) / np.sqrt(len(x)))) if len(x) > 2 else float("nan")
    lo, hi, p_le0 = bootstrap_ci(x)
    return {"metric": name, "n": int(len(x)), "mean": mu,
            "tNaive": naive_t, "tNeweyWest": t_nw,
            "ci95": [lo, hi], "bootstrapPBelowZero": p_le0,
            "positiveShare": float((x > 0).mean())}


def line(r: dict) -> str:
    ci = f"[{r['ci95'][0]:+.4f}, {r['ci95'][1]:+.4f}]"
    return (f"  {r['metric']:<22}{r['n']:>5}{r['mean']:>10.4f}"
            f"{r['tNaive']:>9.2f}{r['tNeweyWest']:>10.2f}{ci:>22}"
            f"{r['bootstrapPBelowZero']:>9.3f}")


def main():
    base = PriceBook.load()
    blocks = [
        collect(base, ("TR",), "TR", "Türkiye only"),
        collect(base.rebase("USD"), ("US",), "US", "United States only"),
    ]
    out = {"window": {"start": START, "end": END}, "bootstrap": BOOT, "universes": []}

    print(f"-> {START} .. {END}\n")
    for b in blocks:
        print(f"### {b['label']} — {b['weeks']} weekly decisions, "
              f"{b['avgFunds']:.0f} funds ranked on average")
        print(f"  {'measure':<22}{'n':>5}{'mean':>10}{'t':>9}{'t (NW)':>10}"
              f"{'bootstrap 95% CI':>22}{'P(≤0)':>9}")
        print("  " + "-" * 77)
        rows = [report("rank IC", b["ic"]),
                report("top−bottom quintile", b["spread"]),
                report("top quintile − mean", b["top"])]
        for r in rows:
            print(line(r))
        print()
        out["universes"].append({"label": b["label"], "weeks": b["weeks"],
                                 "avgFunds": b["avgFunds"], "results": rows})

    # Two separate populations, so combining them is replication rather than
    # double counting. Stouffer's method on the two Newey-West statistics.
    print("### Combined")
    comb = {}
    for key, nm in (("ic", "rank IC"), ("spread", "top−bottom quintile")):
        ts = [newey_west_t(b[key])[1] for b in blocks]
        ts = [t for t in ts if np.isfinite(t)]
        z = float(np.sum(ts) / np.sqrt(len(ts))) if ts else float("nan")
        from math import erf, sqrt
        p = 1.0 - 0.5 * (1.0 + erf(z / sqrt(2))) if np.isfinite(z) else float("nan")
        comb[nm] = {"stouffferZ": z, "pOneSided": p,
                    "perUniverse": {b["label"]: newey_west_t(b[key])[1] for b in blocks}}
        verdict = ("significant at 5%" if p < 0.05 else
                   "significant at 10%" if p < 0.10 else "not significant")
        print(f"  {nm:<22} Stouffer z = {z:+.2f}   one-sided p = {p:.4f}   → {verdict}")
    out["combined"] = comb

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=1, default=float)
    print(f"\n-> {OUT}")


if __name__ == "__main__":
    main()

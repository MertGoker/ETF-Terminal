"""
How much of a result is one fund?

A weekly backtest over a year and a half produces a single path, and on a
single path one extreme position can carry the whole outcome. The first
published version of this project made +99% in lira, and a fifth of the
profit came from one tanker-freight ETF that rose 78-fold while the per-fund
cap was silently broken. A result that disappears when one name is removed
is a statement about that name, not about the method.

Two tools:

  * `contributions` -- each position's summed weight x return over the
    holding periods it was held. Simple (not compounded) attribution, which
    is enough to rank who mattered.
  * `without_top` -- rerun the same strategy with its largest contributors
    removed from the universe, so the strategy is free to pick the next-best
    fund instead (a fairer test than zeroing the position after the fact).
"""
from __future__ import annotations

from dataclasses import replace

import pandas as pd

from .backtest import run_backtest
from .metrics import summarise


def contributions(book, result) -> pd.Series:
    W = result.weights
    dates = [pd.Timestamp(d["executionDate"]) for d in result.decisions]
    dates = [d if d.tzinfo else d.tz_localize("UTC") for d in dates]
    out: dict[str, float] = {}
    for i in range(min(len(dates) - 1, len(W))):
        w = W.iloc[i]
        w = w[w > 1e-9]
        if w.empty:
            continue
        r = book.realized(list(w.index), dates[i], dates[i + 1]).fillna(0.0)
        for k, v in (w * r).items():
            out[k] = out.get(k, 0.0) + float(v)
    return pd.Series(out, dtype="float64").sort_values(ascending=False)


def without_top(book, strategy_factory, universe, start, end, cash_returns, rf,
                result, k: int = 1, **run_kw) -> dict:
    """Rerun with the `k` largest contributors excluded from the universe."""
    c = contributions(book, result)
    top = list(c.head(k).index)
    st = strategy_factory(replace(universe, exclude=tuple(universe.exclude) + tuple(top)))
    r = run_backtest(book, st, start, end, cash_returns=cash_returns, **run_kw)
    rep = summarise(r, rf_annual=rf)
    total = float(c.sum()) if len(c) else float("nan")
    return {
        "excluded": [{"key": t, "name": str(book.meta.at[t, "name"])[:60]
                      if t in book.meta.index else t,
                      "contribution": float(c[t]),
                      "shareOfProfit": float(c[t] / total) if total else None}
                     for t in top],
        "totalReturn": rep["totalReturn"], "cagr": rep["cagr"],
        "cagrOverCash": rep["cagrOverCash"], "maxDrawdown": rep["maxDrawdown"],
    }

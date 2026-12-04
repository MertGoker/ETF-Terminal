#!/usr/bin/env python3
"""
The full comparison, in one run.

Produces the table the report is built from: the strategy ladder against
cash and the market indices, in both currency regimes, with the frozen
parameters if a search has been run.

    python3 portfolio/run_all.py
"""
from __future__ import annotations

import json
import os
import sys
import warnings

warnings.filterwarnings("ignore")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from portfolio.backtest import benchmark_series, run_backtest  # noqa: E402
from portfolio.cash import HURDLE_LEAD, annualised, cash_daily_returns, cash_index  # noqa: E402
from portfolio.config import CONFIG  # noqa: E402
from portfolio.data import PriceBook  # noqa: E402
from portfolio.genetic import load_frozen  # noqa: E402
from portfolio.metrics import summarise, table  # noqa: E402
from portfolio.robustness import contributions, without_top  # noqa: E402
from portfolio.optimizer import WeightParams  # noqa: E402
from portfolio.signals import SignalParams  # noqa: E402
from portfolio.strategies import (BuyAndHold, EqualWeight, Extended,  # noqa: E402
                                  PriceOnly, UniverseParams)
from portfolio.trading import TradeParams  # noqa: E402

START, END = CONFIG.start, CONFIG.end          # portfolio/config.json
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_cache", "results.json")


def frozen_bits():
    """Parameters from the in-sample search, if one has been frozen.

    Refused when the search window reaches into the evaluation window: a
    tuned strategy judged on months it was tuned on is not out-of-sample,
    and the first version of this file reported exactly that.
    """
    f = load_frozen()
    if not f:
        return None
    if str(f["window"]["end"]) >= START:
        print(f"!! frozen parameters were searched on {f['window']['start']}..{f['window']['end']}, "
              f"which overlaps the backtest from {START}; A4 not reported. Rerun run_ga.py.")
        return None
    g = f["winner"]["genes"]
    return (SignalParams(mom_lookback=g["mom_lookback"], mom_skip=g["mom_skip"],
                         vol_lookback=g["vol_lookback"], vol_penalty=g["vol_penalty"],
                         trend_lookback=g["trend_lookback"]),
            WeightParams(n_hold=g["n_hold"], max_weight=g["max_weight"],
                         risk_budget="erc"),
            TradeParams(band=g["band"]), g["min_exposure"], f)


def main():
    base = PriceBook.load()
    results = {}

    for label, book, markets, market in (
            ("TRY", base, ("US", "TR"), "TR"),
            ("USD", base.rebase("USD"), ("US",), "US")):
        cidx = cash_index(book, START, END, budget=1.0, market=market)
        # the hurdle needs cash history from before the first decision
        hidx = cash_index(book, START, END, budget=1.0, market=market, lead=HURDLE_LEAD)
        cret = cash_daily_returns(book, START, END, market=market)
        rf = annualised(cidx)
        uni = CONFIG.universe(markets)
        bt = dict(costs=CONFIG.costs, budget=CONFIG.budget,
                  execution_lag=CONFIG.execution_lag, cash_returns=cret)

        print(f"\n### {label} — cash {rf:.2%} a year ###")
        reps, runs = {}, {}
        for cls in (BuyAndHold, EqualWeight, PriceOnly, Extended):
            st = cls(universe=uni, signal=CONFIG.signal, weights=CONFIG.weights,
                     cash_index=hidx)
            if hasattr(st, "min_exposure"):
                st.min_exposure = CONFIG.min_exposure
            r = run_backtest(book, st, START, END, trade_params=CONFIG.trade, **bt)
            key = st.name.split()[0]
            runs[key] = r
            reps[key] = summarise(r, rf_annual=rf)

        fb = frozen_bits()
        if fb:
            sig, wts, trd, min_exp, meta = fb
            st = Extended(universe=uni, signal=sig, weights=wts, cash_index=hidx)
            st.min_exposure = min_exp
            st.name = "A4 tuned"
            r = run_backtest(book, st, START, END, trade_params=trd, **bt)
            runs["A4"] = r
            reps["A4"] = summarise(r, rf_annual=rf)

        reps["CASH"] = {"totalReturn": float(cidx.iloc[-1] / cidx.iloc[0] - 1),
                        "cagr": rf, "cagrOverCash": 0.0, "sharpe": 0.0, "maxDrawdown": 0.0,
                        "volatility": float(cidx.pct_change().std(ddof=1) * np.sqrt(252)),
                        "turnoverTotal": 0.0, "costTotal": 0.0}
        print(table(reps, ["totalReturn", "cagr", "cagrOverCash", "volatility", "sharpe",
                           "maxDrawdown", "turnoverTotal", "costTotal"]))

        for rid, name in (("XU100", "BIST 100"), ("GSPC", "S&P 500")):
            b = benchmark_series(book, rid, START, END)
            if len(b) > 1 and label == "TRY":
                print(f"  {name:<12} {b.iloc[-1]/b.iloc[0]-1:>8.2%}")

        # One path, one outlier: rerun the selecting strategies with their
        # largest contributors removed and see what survives.
        robust = {}
        for key, cls in (("A2", PriceOnly), ("A3", Extended)):
            c = contributions(book, runs[key])
            top = c.head(3)
            print(f"  {key} top contributors: " + ", ".join(
                f"{k} {v/c.sum():.0%}" for k, v in top.items()))
            robust[key] = {}
            for k in (1, 3):
                out = without_top(book, lambda u, cls=cls: cls(
                                      universe=u, signal=CONFIG.signal,
                                      weights=CONFIG.weights, cash_index=hidx),
                                  uni, START, END, cret, rf, runs[key], k=k,
                                  execution_lag=CONFIG.execution_lag)
                robust[key][f"withoutTop{k}"] = out
                print(f"  {key} without top {k}: {out['totalReturn']:+.2%} total, "
                      f"{out['cagrOverCash']:+.2%} a year over cash")

        results[label] = {k: {kk: vv for kk, vv in v.items()
                              if isinstance(vv, (int, float, str)) or vv is None}
                          for k, v in reps.items()}
        results[label]["_robustness"] = robust
        results[label]["_cashAnnual"] = rf

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump({"window": {"start": START, "end": END},
                   "config": {"version": CONFIG.version, "sha256": CONFIG.digest},
                   "generatedAt": pd.Timestamp.utcnow().isoformat(timespec="seconds"),
                   "regimes": results}, fh, indent=1, default=str)
    print(f"\n-> {OUT}")


if __name__ == "__main__":
    main()

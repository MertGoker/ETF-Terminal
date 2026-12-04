#!/usr/bin/env python3
"""
Everything the Algorithm page shows, written once to web/data/algo.json.

The dashboard is static: it cannot run Python, so every figure it displays
has to be computed here and shipped as data. Keeping the export in one
place also means the page and the report are quoting the same numbers.

    python3 portfolio/export_web.py
"""
from __future__ import annotations

import json
import os
import sys
import time
import warnings

warnings.filterwarnings("ignore")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from portfolio.backtest import benchmark_series, run_backtest  # noqa: E402
from portfolio.cash import HURDLE_LEAD, annualised, cash_daily_returns, cash_index, describe  # noqa: E402
from portfolio.data import PriceBook  # noqa: E402
from portfolio.genetic import SPACE, load_frozen, space_size  # noqa: E402
from portfolio.metrics import (information_coefficient, spearman,  # noqa: E402
                               summarise)
from portfolio.optimizer import WeightParams  # noqa: E402
from portfolio.robustness import contributions, without_top  # noqa: E402
from portfolio.signals import SignalParams, score  # noqa: E402
from portfolio.strategies import (BuyAndHold, EqualWeight, Extended,  # noqa: E402
                                  PriceOnly, UniverseParams)
from portfolio.trading import CostModel, TradeParams  # noqa: E402
from portfolio.volatility import (EWMAVol, GarchVol, GruVol,  # noqa: E402
                                  realised_variance, score_forecasts)

from portfolio.run_all import END, START  # noqa: E402  one window everywhere
OUT = os.path.join(ROOT, "web", "data", "algo.json")


def jnum(x):
    """JSON cannot hold NaN or infinity; the page renders null as a dash."""
    if x is None:
        return None
    try:
        f = float(x)
    except (TypeError, ValueError):
        return x
    return f if np.isfinite(f) else None


def clean(d: dict) -> dict:
    return {k: (jnum(v) if isinstance(v, (int, float, np.floating)) else v)
            for k, v in d.items()}


def regime_block(book, markets, market, label):
    cidx = cash_index(book, START, END, budget=1.0, market=market)
    hidx = cash_index(book, START, END, budget=1.0, market=market, lead=HURDLE_LEAD)
    cret = cash_daily_returns(book, START, END, market=market)
    rf = annualised(cidx)
    uni = UniverseParams(markets=markets)

    rows, curves, results = {}, {}, {}
    for cls in (BuyAndHold, EqualWeight, PriceOnly, Extended):
        st = cls(universe=uni, cash_index=hidx)
        res = run_backtest(book, st, START, END, execution_lag=1, cash_returns=cret)
        key = st.name.split()[0]
        results[key] = res
        rows[key] = {"name": st.name, **clean(summarise(res, rf_annual=rf))}
        eq = res.equity / res.equity.iloc[0]
        curves[key] = {"dates": [str(d.date()) for d in eq.index],
                       "values": [round(float(v), 5) for v in eq]}
        if key == "A3":
            held = res.holdings_at(res.weights.index[-1])
            rows[key]["holdings"] = [
                {"key": k, "weight": round(float(w), 5),
                 "name": str(book.meta.at[k, "name"])[:60],
                 "market": str(book.meta.at[k, "market"])}
                for k, w in held.head(12).items()]
            rows[key]["lastDecision"] = res.decisions[-2] if len(res.decisions) > 1 else None

    from portfolio.run_all import frozen_bits
    fb = frozen_bits()
    if fb:
        sig, wts, trd, min_exp, _ = fb
        st = Extended(universe=uni, signal=sig, weights=wts, cash_index=hidx)
        st.min_exposure, st.name = min_exp, "A4 tuned (frozen search)"
        res = run_backtest(book, st, START, END, trade_params=trd,
                           execution_lag=1, cash_returns=cret)
        rows["A4"] = {"name": st.name, **clean(summarise(res, rf_annual=rf))}
        eq = res.equity / res.equity.iloc[0]
        curves["A4"] = {"dates": [str(d.date()) for d in eq.index],
                        "values": [round(float(v), 5) for v in eq]}

    robust = {}
    for key, cls in (("A2", PriceOnly), ("A3", Extended)):
        c = contributions(book, results[key])
        entry = {"top": [{"key": k, "name": str(book.meta.at[k, "name"])[:60],
                          "share": jnum(v / c.sum())} for k, v in c.head(5).items()]}
        for k in (1, 3):
            out = without_top(book, lambda u, cls=cls: cls(universe=u, cash_index=hidx),
                              uni, START, END, cret, rf, results[key], k=k,
                              execution_lag=1)
            entry[f"withoutTop{k}"] = clean({kk: vv for kk, vv in out.items()
                                             if kk != "excluded"})
        robust[key] = entry

    cash_curve = (cidx / cidx.iloc[0]).reindex(
        pd.DatetimeIndex([pd.Timestamp(d) for d in curves["A0"]["dates"]]).tz_localize(None)
        .tz_localize("UTC")).ffill()
    curves["CASH"] = {"dates": curves["A0"]["dates"],
                      "values": [round(float(v), 5) if np.isfinite(v) else None
                                 for v in cash_curve]}
    rows["CASH"] = {"name": "Cash", "cagr": jnum(rf), "volatility":
                    jnum(cidx.pct_change().std(ddof=1) * np.sqrt(252)),
                    "maxDrawdown": 0.0, "sharpe": 0.0, "turnoverTotal": 0.0,
                    "costTotal": 0.0, "cagrOverCash": 0.0,
                    "totalReturn": jnum(cidx.iloc[-1] / cidx.iloc[0] - 1)}

    bench = {}
    if market == "TR":
        for rid, name in (("XU100", "BIST 100"), ("GSPC", "S&P 500 (TRY)")):
            b = benchmark_series(book, rid, START, END)
            if len(b) > 1:
                bench[rid] = {"name": name, "totalReturn": jnum(b.iloc[-1] / b.iloc[0] - 1)}

    return {"label": label, "cashAnnual": jnum(rf), "cash": clean(describe(book, START, END, market)),
            "strategies": rows, "curves": curves, "benchmarks": bench,
            "robustness": robust}


def signal_quality(book):
    dates = book.decision_dates(START, END)
    sp = SignalParams()
    cidx = cash_index(book, START, END, budget=1.0, market="TR", lead=HURDLE_LEAD)
    ics = {}
    for d0, d1 in zip(dates[:-1], dates[1:]):
        v = book.as_of(d0)
        keys = v.eligible(min_history=252, min_adv=50_000, investable_only=True)
        if len(keys) < 50:
            continue
        # The index reaches HURDLE_LEAD rows before START, so the window
        # is complete from the first decision.
        s = cidx.loc[:d0].dropna()
        w = s.tail(sp.mom_lookback + sp.mom_skip)
        rfw = (float(w.iloc[-(sp.mom_skip + 1)] / w.iloc[0] - 1)
               if len(w) > sp.mom_skip + 1 else 0.0)
        sc = score(v, keys, sp, rf_window_return=rfw).dropna(subset=["score"])
        if sc.empty:
            continue
        fwd = book.realized(list(sc.index), d0, d1).dropna()
        common = sc.index.intersection(fwd.index)
        if len(common) < 30:
            continue
        ics[d1] = spearman(sc.loc[common, "score"], fwd.loc[common])
    rep = information_coefficient(pd.Series(ics))
    return {**{k: jnum(v) for k, v in rep.as_dict().items()},
            "verdict": ("statistically significant" if abs(rep.t_stat) > 2
                        else "not distinguishable from chance")}


def volatility_block(book):
    H, CUT = 5, pd.Timestamp("2026-06-30", tz="UTC")
    v = book.as_of(CUT)
    keys = v.eligible(min_history=504, min_adv=200_000, investable_only=True)[:60]
    rets = v.aligned_returns(500, keys)
    full = book.as_of(END).aligned_returns(900, list(rets.columns))
    common = [c for c in rets.columns if c in full.columns][:40]
    oos = full.loc[full.index > CUT]
    actual = realised_variance(oos, H).dropna(how="all")
    gru = GruVol(epochs=20).fit_panel(rets[[c for c in rets.columns if c in full.columns]], H)

    out = []
    for m in (EWMAVol(), GarchVol(), gru):
        t0 = time.time()
        preds = {}
        for c in common:
            hist = full[c].loc[full.index <= CUT].dropna()
            if len(hist) >= 120:
                try:
                    preds[c] = m.forecast(hist, H)
                except Exception:
                    pass
        el = time.time() - t0
        p = pd.Series(preds).dropna()
        cols = [c for c in p.index if c in actual.columns]
        if not cols:
            continue
        sc = score_forecasts(p[cols], actual[cols].mean(), m.name, el)
        out.append(clean(sc.row()))
    return {"horizonDays": H, "trainUntil": str(CUT.date()),
            "oosDays": int(len(oos)), "funds": len(common), "models": out}


def ga_validation(book):
    """
    The four-cell check the parameter search has to survive: both windows,
    both regimes, frozen parameters against the hand-chosen ones.
    """
    from portfolio.genetic import baseline_genome
    f = load_frozen()
    if not f:
        return None
    # Read from the frozen file and the backtest window rather than restated
    # here: these two literals once said 2025 / 2026 while the backtest that
    # reported the tuned strategy began in June 2025.
    IS, OOS = (f["window"]["start"], f["window"]["end"]), (START, END)

    def build(genes):
        return (SignalParams(mom_lookback=genes["mom_lookback"], mom_skip=genes["mom_skip"],
                             vol_lookback=genes["vol_lookback"], vol_penalty=genes["vol_penalty"],
                             trend_lookback=genes["trend_lookback"]),
                WeightParams(n_hold=genes["n_hold"], max_weight=genes["max_weight"],
                             risk_budget="erc"),
                TradeParams(band=genes["band"]), genes["min_exposure"])

    rows = []
    for lab, bk, mkts, cm in (("TRY", book, ("US", "TR"), "TR"),
                              ("USD", book.rebase("USD"), ("US",), "US")):
        for wlab, (a, b) in (("in-sample", IS), ("out-of-sample", OOS)):
            cidx = cash_index(bk, a, b, budget=1.0, market=cm)
            hidx = cash_index(bk, a, b, budget=1.0, market=cm, lead=HURDLE_LEAD)
            cret = cash_daily_returns(bk, a, b, market=cm)
            rf = annualised(cidx)
            for pname, genes in (("search", f["winner"]["genes"]),
                                 ("defaults", baseline_genome().genes)):
                sp, wp, tp, me = build(genes)
                st = Extended(universe=UniverseParams(markets=mkts), signal=sp,
                              weights=wp, cash_index=hidx)
                st.min_exposure = me
                r = run_backtest(bk, st, a, b, trade_params=tp, execution_lag=1,
                                 cash_returns=cret)
                rep = summarise(r, rf_annual=rf)
                rows.append({"regime": lab, "window": wlab, "params": pname,
                             "cagr": jnum(rep["cagr"]), "sharpe": jnum(rep["sharpe"]),
                             "cagrOverCash": jnum(rep["cagrOverCash"]),
                             "turnover": jnum(rep["turnoverTotal"]),
                             "maxDrawdown": jnum(rep["maxDrawdown"])})
    return {"inSample": IS, "outOfSample": OOS, "rows": rows}


def cash_relative(book):
    """Nominal prices against prices measured in units of cash."""
    out = []
    for lab, bk, mkts, cm in (("TRY", book, ("US", "TR"), "TR"),
                              ("USD", book.rebase("USD"), ("US",), "US")):
        cidx = cash_index(bk, START, END, budget=1.0, market=cm)
        hidx = cash_index(bk, START, END, budget=1.0, market=cm, lead=HURDLE_LEAD)
        cret = cash_daily_returns(bk, START, END, market=cm)
        rf = annualised(cidx)
        v = bk.as_of("2026-09-25")
        keys = v.eligible(min_history=252, min_adv=50_000, markets=mkts,
                          investable_only=True)
        from portfolio.signals import trend_ok
        gate = {"nominal": jnum(trend_ok(v, keys, SignalParams()).mean()),
                "cashUnits": jnum(trend_ok(v, keys, SignalParams(), hidx).mean())}
        runs = {}
        for name, sp in (("nominal", SignalParams()),
                         ("cashUnits", SignalParams(cash_relative=True))):
            st = Extended(universe=UniverseParams(markets=mkts), signal=sp,
                          cash_index=hidx)
            r = run_backtest(bk, st, START, END, execution_lag=1, cash_returns=cret)
            rep = summarise(r, rf_annual=rf)
            runs[name] = {"cagr": jnum(rep["cagr"]), "sharpe": jnum(rep["sharpe"]),
                          "volatility": jnum(rep["volatility"]),
                          "maxDrawdown": jnum(rep["maxDrawdown"]),
                          "turnover": jnum(rep["turnoverTotal"])}
        out.append({"regime": lab, "cashAnnual": jnum(rf), "trendGate": gate, "runs": runs})
    return out


def main():
    book = PriceBook.load()
    print("-> backtests")
    payload = {
        "generatedAt": pd.Timestamp.utcnow().isoformat(timespec="seconds"),
        "window": {"start": START, "end": END,
                   "weeks": len(book.decision_dates(START, END))},
        "panel": {"days": int(book.prices.shape[0]),
                  "funds": int(book.prices.shape[1]),
                  "from": str(book.prices.index[0].date()),
                  "to": str(book.prices.index[-1].date()),
                  "markets": {k: int(v) for k, v in
                              book.meta["market"].value_counts().items()}},
        "costs": CostModel().as_dict(),
        "trading": TradeParams().as_dict(),
        "weights": WeightParams().as_dict(),
        "signal": SignalParams().as_dict(),
        "regimes": {
            "TRY": regime_block(book, ("US", "TR"), "TR",
                                "US + Türkiye funds · in lira"),
            "USD": regime_block(book.rebase("USD"), ("US",), "US",
                                "US funds only · in dollars"),
        },
    }
    print("-> signal quality")
    payload["signalQuality"] = signal_quality(book)
    print("-> volatility models")
    payload["volatility"] = volatility_block(book)

    ga = load_frozen()
    if ga:
        payload["genetic"] = {
            "spaceSize": space_size(),
            "parameters": {k: v for k, v in SPACE.items()},
            "frozenAt": ga["frozenAt"], "window": ga["window"],
            "evaluations": ga["evaluations"], "seconds": ga["seconds"],
            "winner": ga["winner"], "baseline": ga["baseline"],
            "beatBaseline": ga["beatBaseline"], "history": ga["history"],
        }
    print("-> ga validation")
    payload["gaValidation"] = ga_validation(book)
    print("-> cash-relative comparison")
    payload["cashRelative"] = cash_relative(book)

    sig = os.path.join(ROOT, "portfolio", "_cache", "significance.json")
    if os.path.exists(sig):
        with open(sig, encoding="utf-8") as fh:
            payload["significance"] = json.load(fh)

    rt = os.path.join(ROOT, "portfolio", "_cache", "runtime.json")
    if os.path.exists(rt):
        with open(rt, encoding="utf-8") as fh:
            payload["runtime"] = json.load(fh)

    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, separators=(",", ":"), ensure_ascii=False,
                  allow_nan=False)
    print(f"-> {OUT} ({os.path.getsize(OUT)/1024:.0f} KB)")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
The archived starting strategy against the evolving one, on identical data.

    archived   archive/v4-2026-11-30/portfolio   the code behind Submissions 3
               and 4 (git 9f7eecb5), run exactly as its own run_all.py runs it
    evolving   portfolio/                        the current code (config v5)

Both read the same price panel (portfolio/_cache/panel.npz), the same
window and the same ₺1,000,000 budget, so every difference in the output is
caused by a change in the code. The archived code runs in a subprocess from
a temporary copy, because both versions are a package called `portfolio`.

    python3 portfolio/archive_compare.py
        -> portfolio/_cache/archive_compare.json

The archived code can also be run on the data it was originally run on;
archive/README.md gives the commands, and its output is stored in
archive/v4-2026-11-30/results_reproduced_on_original_data.json.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import warnings

warnings.filterwarnings("ignore")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from portfolio.backtest import run_backtest  # noqa: E402
from portfolio.cash import HURDLE_LEAD, annualised, cash_daily_returns, cash_index  # noqa: E402
from portfolio.config import CONFIG  # noqa: E402
from portfolio.data import CACHE, PriceBook  # noqa: E402
from portfolio.metrics import summarise  # noqa: E402
from portfolio.strategies import BuyAndHold, EqualWeight, Extended, PriceOnly  # noqa: E402

ARCHIVE = os.path.join(ROOT, "archive", "v4-2026-11-30")
OUT = os.path.join(CACHE, "archive_compare.json")
KEEP = ("totalReturn", "cagr", "volatility", "sharpe", "maxDrawdown",
        "turnoverTotal", "costTotal")

# Runs inside the temporary copy of the archived package. It mirrors the
# archived run_all.main() line for line, and additionally returns A3's curve.
RUNNER = r'''
import json, sys, warnings
warnings.filterwarnings("ignore")
sys.path.insert(0, ".")
from portfolio.backtest import run_backtest
from portfolio.cash import annualised, cash_daily_returns, cash_index
from portfolio.data import PriceBook
from portfolio.metrics import summarise
from portfolio.strategies import BuyAndHold, EqualWeight, Extended, PriceOnly, UniverseParams
from portfolio.run_all import START, END
KEEP = %r
base = PriceBook.load()
out = {}
for label, book, markets, market in (("TRY", base, ("US", "TR"), "TR"),
                                     ("USD", base.rebase("USD"), ("US",), "US")):
    cidx = cash_index(book, START, END, budget=1.0, market=market)
    cret = cash_daily_returns(book, START, END, market=market)
    rf = annualised(cidx)
    uni = UniverseParams(markets=markets)
    reg = {"cash": rf, "strategies": {}}
    for cls in (BuyAndHold, EqualWeight, PriceOnly, Extended):
        st = cls(universe=uni, cash_index=cidx)
        r = run_backtest(book, st, START, END, execution_lag=1, cash_returns=cret)
        s = summarise(r, rf_annual=rf)
        key = st.name.split()[0]
        reg["strategies"][key] = {k: float(s[k]) for k in KEEP}
        if key == "A3":
            reg["equityA3"] = {str(d.date()): float(v) for d, v in r.equity.items()}
            reg["maxWeightA3"] = float(r.weights.max().max())
            mk = book.meta["market"]
            reg["maxMarketA3"] = float(max(
                r.weights[[c for c in r.weights.columns if mk.get(c) == m]].sum(axis=1).max()
                for m in ("TR", "US")))
    out[label] = reg
json.dump(out, open("archived_out.json", "w"))
''' % (KEEP,)


def run_archived() -> dict:
    tmp = tempfile.mkdtemp(prefix="archived_v4_")
    try:
        shutil.copytree(os.path.join(ARCHIVE, "portfolio"), os.path.join(tmp, "portfolio"),
                        ignore=shutil.ignore_patterns("__pycache__", "frozen_params.json"))
        dst = os.path.join(tmp, "portfolio", "_cache")
        os.makedirs(dst, exist_ok=True)
        for f in os.listdir(CACHE):
            if f == "panel.npz" or f == "meta.json" or f.startswith("ref_") or f == "repairs.json":
                shutil.copy2(os.path.join(CACHE, f), dst)
        with open(os.path.join(tmp, "runner.py"), "w") as fh:
            fh.write(RUNNER)
        subprocess.run([sys.executable, "runner.py"], cwd=tmp, check=True)
        with open(os.path.join(tmp, "archived_out.json")) as fh:
            return json.load(fh)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run_evolving() -> dict:
    base = PriceBook.load()
    out = {}
    for label, book, markets, market in (("TRY", base, ("US", "TR"), "TR"),
                                         ("USD", base.rebase("USD"), ("US",), "US")):
        cidx = cash_index(book, CONFIG.start, CONFIG.end, budget=1.0, market=market)
        hidx = cash_index(book, CONFIG.start, CONFIG.end, budget=1.0, market=market,
                          lead=HURDLE_LEAD)
        cret = cash_daily_returns(book, CONFIG.start, CONFIG.end, market=market)
        rf = annualised(cidx)
        uni = CONFIG.universe(markets)
        reg = {"cash": rf, "strategies": {}}
        for cls in (BuyAndHold, EqualWeight, PriceOnly, Extended):
            st = cls(universe=uni, signal=CONFIG.signal, weights=CONFIG.weights,
                     cash_index=hidx)
            if hasattr(st, "min_exposure"):
                st.min_exposure = CONFIG.min_exposure
            r = run_backtest(book, st, CONFIG.start, CONFIG.end, costs=CONFIG.costs,
                             trade_params=CONFIG.trade, budget=CONFIG.budget,
                             execution_lag=CONFIG.execution_lag, cash_returns=cret)
            s = summarise(r, rf_annual=rf)
            key = st.name.split()[0]
            reg["strategies"][key] = {k: float(s[k]) for k in KEEP}
            if key == "A3":
                reg["equityA3"] = {str(d.date()): float(v) for d, v in r.equity.items()}
                reg["maxWeightA3"] = float(r.weights.max().max())
                mk = book.meta["market"]
                reg["maxMarketA3"] = float(max(
                    r.weights[[c for c in r.weights.columns if mk.get(c) == m]].sum(axis=1).max()
                    for m in ("TR", "US")))
        out[label] = reg
    return out


def main():
    print("-> archived v4 code on the current panel ...")
    arch = run_archived()
    print("-> evolving v5 code on the current panel ...")
    evo = run_evolving()
    for label in ("TRY", "USD"):
        a, e = arch[label], evo[label]
        print(f"\n### {label}: cash archived {a['cash']:.2%}, evolving {e['cash']:.2%}")
        print(f"  {'':<4}{'archived CAGR':>15}{'evolving CAGR':>15}"
              f"{'arch. over cash':>17}{'evol. over cash':>17}")
        for k in ("A0", "A1", "A2", "A3"):
            ca, ce = a["strategies"][k]["cagr"], e["strategies"][k]["cagr"]
            print(f"  {k:<4}{ca:>15.2%}{ce:>15.2%}"
                  f"{(1 + ca) / (1 + a['cash']) - 1:>+17.2%}{(1 + ce) / (1 + e['cash']) - 1:>+17.2%}")
        print(f"  largest A3 position: archived {a['maxWeightA3']:.1%}, "
              f"evolving {e['maxWeightA3']:.1%};  largest market share: "
              f"archived {a['maxMarketA3']:.1%}, evolving {e['maxMarketA3']:.1%}")
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump({"window": {"start": CONFIG.start, "end": CONFIG.end},
                   "archived": {"version": "v4", "git": "9f7eecb5", **arch},
                   "evolving": {"version": CONFIG.version, "configSha256": CONFIG.digest,
                                **evo}}, fh, indent=1)
    print(f"\n-> {OUT}")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
Freeze the strategy parameters on an in-sample window.

The split is the whole point and it is enforced here rather than trusted:
the search sees 2025 only, the winner is written to disk with a timestamp,
and the evaluation window that follows is never touched during the search.

    python3 portfolio/run_ga.py
"""
import os
import sys
import warnings

warnings.filterwarnings("ignore")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from portfolio.cash import annualised, cash_daily_returns, cash_index  # noqa: E402
from portfolio.data import PriceBook  # noqa: E402
from portfolio.genetic import search, space_size  # noqa: E402
from portfolio.strategies import Extended, UniverseParams  # noqa: E402

IS_START, IS_END = "2025-01-01", "2025-12-31"     # search sees only this
OOS_START, OOS_END = "2026-01-01", "2026-11-27"   # never seen during the search


def main():
    book = PriceBook.load()
    cidx = cash_index(book, IS_START, OOS_END, budget=1.0, market="TR")
    cret = cash_daily_returns(book, IS_START, OOS_END, market="TR")
    uni = UniverseParams(markets=("US", "TR"))

    print(f"-> space {space_size():,} combinations")
    print(f"-> in-sample  {IS_START} .. {IS_END}  ({len(book.decision_dates(IS_START, IS_END))} weeks)")
    print(f"-> held back  {OOS_START} .. {OOS_END}  ({len(book.decision_dates(OOS_START, OOS_END))} weeks)")
    print(f"-> cash over the search window: {annualised(cash_index(book, IS_START, IS_END)):.2%}\n")

    out = search(book, Extended, uni, cidx, cret, IS_START, IS_END,
                 population=14, generations=7)

    print(f"\n-> {out['evaluations']} evaluations in {out['seconds']}s")
    print(f"-> winner   fitness {out['winner']['fitness']:+.4f}  {out['winner']['genes']}")
    print(f"-> baseline fitness {out['baseline']['fitness']:+.4f}")
    print(f"-> search beat the hand-chosen defaults: {out['beatBaseline']}")
    print(f"-> frozen to portfolio/_cache/frozen_params.json")


if __name__ == "__main__":
    main()

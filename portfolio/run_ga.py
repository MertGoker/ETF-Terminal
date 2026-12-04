#!/usr/bin/env python3
"""
Freeze the strategy parameters on an in-sample window.

The split is the whole point and it is enforced here rather than trusted:
the search sees January-May 2025 only, the winner is written to disk with a
timestamp, and the evaluation window that follows is never touched during
the search.

The search window used to be the whole of 2025 while the backtest that
reports the tuned strategy starts on 2025-06-01, so seven of the twelve
searched months were also "out-of-sample". The window now ends before the
backtest begins, and `run_all.py` refuses to report A4 if it ever overlaps
again. Five months is short; that is the price of an honest split with data
that starts in late 2023 and a 252-day history requirement.

    python3 portfolio/run_ga.py
"""
import os
import sys
import warnings

warnings.filterwarnings("ignore")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from portfolio.cash import HURDLE_LEAD, annualised, cash_daily_returns, cash_index  # noqa: E402
from portfolio.data import PriceBook  # noqa: E402
from portfolio.genetic import search, space_size  # noqa: E402
from portfolio.strategies import Extended, UniverseParams  # noqa: E402

from portfolio.config import CONFIG  # noqa: E402
from portfolio.run_all import END as OOS_END, START as OOS_START  # noqa: E402

IS_START, IS_END = CONFIG.search_start, CONFIG.search_end   # search sees only this
assert IS_END < OOS_START, "in-sample window must end before the backtest starts"


def main():
    book = PriceBook.load()
    cidx = cash_index(book, IS_START, OOS_END, budget=1.0, market="TR", lead=HURDLE_LEAD)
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

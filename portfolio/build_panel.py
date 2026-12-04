#!/usr/bin/env python3
"""
Build the point-in-time price panel from the stored fund files.

Reads every series under web/data/us and web/data/tr plus the reference
series (USD/TRY, BIST 100, S&P 500), repairs NAV redenominations and
split-shaped prints, converts US funds to lira at each day's rate, and writes
the panel the rest of the pipeline reads:

    portfolio/_cache/panel.npz      prices, volumes, fx on one calendar
    portfolio/_cache/meta.json      market, name, category, access flags
    portfolio/_cache/repairs.json   every repair applied, for audit
    portfolio/_cache/ref_*.json     reference series

This is the first step of a clean run; every later script loads the cache
and rebuilds it only when it is missing.

    python3 portfolio/build_panel.py
"""
from __future__ import annotations

import os
import sys
import time
import warnings

warnings.filterwarnings("ignore")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from portfolio.data import CACHE, PriceBook  # noqa: E402


def main():
    t0 = time.time()
    book = PriceBook.load(rebuild=True)
    mk = book.meta["market"].value_counts()
    print(f"panel: {book.prices.shape[1]:,} funds "
          f"({', '.join(f'{k} {v:,}' for k, v in mk.items())}), "
          f"{book.prices.shape[0]:,} trading days, "
          f"{book.prices.index[0].date()} -> {book.prices.index[-1].date()}")
    print(f"-> {CACHE}  ({time.time() - t0:.1f}s)")


if __name__ == "__main__":
    main()

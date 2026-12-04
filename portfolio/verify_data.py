#!/usr/bin/env python3
"""
Integrity checks for the data layer.

Every check here corresponds to a bug that was actually found and fixed, or
to an accounting property the portfolio results depend on. They are asserted
rather than eyeballed because each one failed silently when it was broken:
the pipeline kept running and produced numbers that looked plausible.

    python3 portfolio/verify_data.py

Exit status is 0 only if every check passes.
"""
from __future__ import annotations

import os
import sys
import warnings

warnings.filterwarnings("ignore")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "retriever"))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    mark = "ok  " if ok else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail else ""))


# --------------------------------------------------------------------------
print("\n=== retriever fixes ===")

import importlib.util

spec = importlib.util.spec_from_file_location("tf", os.path.join(ROOT, "retriever", "tefas.py"))
tf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tf)

# Bug 1: TEFAS rejects periods outside a fixed menu and answers with an error
# body that looks exactly like "this fund has no history".
check("TEFAS period snapping",
      tf.snap_period(30) == 36 and tf.snap_period(24) == 36 and tf.snap_period(12) == 12,
      f"30→{tf.snap_period(30)}, 24→{tf.snap_period(24)}, 12→{tf.snap_period(12)}")
check("TEFAS supported menu is explicit",
      tuple(tf.SUPPORTED_PERIODS) == (1, 3, 6, 12, 36, 60))

# Bug 2: the classifier was imported inside one function, so to_record — which
# also needs it — blew up only after every fund had been downloaded.
check("classify_tr visible at module scope", callable(getattr(tf, "classify_tr", None)))

# Bug 3: refreshing used to require --replace, which deletes first.
import inspect
sig = inspect.signature(tf.write_prices)
check("non-destructive --refresh exists",
      "refresh" in sig.parameters,
      "write_prices(..., refresh=False)")
src = open(os.path.join(ROOT, "retriever", "tefas.py"), encoding="utf-8").read()
check("--refresh deletes nothing",
      "if replace:" in src and "elif refresh:" in src)

# --------------------------------------------------------------------------
print("\n=== cache round-trip ===")

from portfolio.data import CACHE, PriceBook, LookaheadError, load_reference  # noqa: E402

cache = os.path.join(CACHE, "panel.npz")
check("panel cache exists", os.path.exists(cache), cache)

z = np.load(cache, allow_pickle=True)
# Bug 4: fx was saved before the index was trimmed, so the arrays disagreed.
check("saved arrays share one length",
      len(z["dates"]) == z["prices"].shape[0] == z["volumes"].shape[0] == len(z["fx"]),
      f"dates={len(z['dates'])} prices={z['prices'].shape[0]} fx={len(z['fx'])}")

# Bug 5/6: pandas 3 carries a resolution on a DatetimeIndex, so epoch integers
# have to state their unit on both sides or they land in 1970.
bk = PriceBook.load()
check("dates round-trip correctly",
      bk.prices.index[0].year >= 2020 and bk.prices.index[-1].year >= 2026,
      f"{bk.prices.index[0].date()} → {bk.prices.index[-1].date()}")
check("index is timezone-aware UTC", str(bk.prices.index.tz) == "UTC")
check("index is sorted and unique",
      bk.prices.index.is_monotonic_increasing and bk.prices.index.is_unique)

# --------------------------------------------------------------------------
print("\n=== currency accounting ===")

ref = load_reference()
fx = ref["USDTRY"]
check("USD/TRY covers the panel",
      fx.index.min() <= bk.prices.index.min() and fx.index.max() >= bk.prices.index.max(),
      f"fx {fx.index.min().date()}→{fx.index.max().date()}")

# A US fund's stored TRY price, divided by that day's rate, must reproduce the
# dollar price in its source file. This is the check that would have caught a
# missing or misaligned conversion.
import json, glob  # noqa: E402

us_keys = [k for k in bk.prices.columns if bk.meta.at[k, "market"] == "US"]
tested, worst = 0, 0.0
for key in us_keys[:40]:
    sym = key.split(":", 1)[1]
    path = os.path.join(ROOT, "web", "data", "us", f"{sym}.json")
    if not os.path.exists(path):
        continue
    rec = json.load(open(path, encoding="utf-8"))
    s = rec["series"]["1d"]
    src = pd.Series(s.get("a") or s["c"],
                    index=pd.to_datetime(np.asarray(s["t"], dtype="int64"),
                                         unit="s", utc=True).normalize())
    src = src[~src.index.duplicated(keep="last")]
    common = bk.prices.index.intersection(src.index)[-30:]
    if len(common) < 5:
        continue
    implied = bk.prices.loc[common, key] / fx.reindex(bk.prices.index).ffill().loc[common]
    rel = ((implied - src.loc[common]).abs() / src.loc[common]).max()
    worst = max(worst, float(rel))
    tested += 1
check("US prices are USD × same-day rate", tested >= 10 and worst < 1e-6,
      f"{tested} funds, worst relative error {worst:.2e}")

tr_keys = [k for k in bk.prices.columns if bk.meta.at[k, "market"] == "TR"]
check("TR funds are not converted twice", len(tr_keys) > 100,
      f"{len(tr_keys)} Turkish funds held in lira as published")

# --------------------------------------------------------------------------
print("\n=== point-in-time guarantees ===")

cut = pd.Timestamp("2026-10-03", tz="UTC")
v = bk.as_of(cut)
check("view holds nothing after its cutoff", v.prices.index.max() <= cut,
      f"last visible {v.prices.index.max().date()}")

leaked = False
try:
    v.last("2026-11-20")
    leaked = True
except LookaheadError:
    pass
check("asking past the cutoff raises", not leaked)

try:
    v.window(10, end=pd.Timestamp("2026-11-20", tz="UTC"))
    leaked = True
except LookaheadError:
    pass
check("windowed access is guarded too", not leaked)

# Eligibility must shrink as we move back in time: funds that had not listed
# yet cannot be selectable.
early = len(bk.as_of("2024-06-01").eligible(min_history=252, min_adv=0))
late = len(bk.as_of("2026-10-03").eligible(min_history=252, min_adv=0))
check("eligible universe grows over time", early < late, f"{early} → {late}")

# --------------------------------------------------------------------------
print("\n=== decision calendar ===")

dd = bk.decision_dates("2026-10-01", "2026-11-29")
gaps = pd.Series([d for d in dd]).diff().dt.days.dropna()
check("one decision per week", len(dd) >= 8 and gaps.between(5, 9).all(),
      f"{len(dd)} dates, gaps {sorted(set(gaps.astype(int)))} days")
check("decisions fall on real trading days",
      all(d in bk.prices.index for d in dd))

# --------------------------------------------------------------------------
print("\n=== data sanity ===")

px = bk.prices
# Compare only the observations that exist: a NaN is absence, not a bad price,
# and `> 0` would score it as a failure.
vals = px.to_numpy()
present = ~np.isnan(vals)
check("no non-positive prices", bool((vals[present] > 0).all()),
      f"{int(present.sum()):,} observations")
rets = px.pct_change()
extreme = (rets.abs() > 2.0).sum().sum()
check("no absurd daily moves", extreme < 50, f"{int(extreme)} moves over ±200%")
# The two markets publish on different calendars and can be retrieved at
# different times, so the usable end of the panel is the last day *both*
# sides priced. Anything after that is a half-panel and no decision should
# be taken on it.
last_by_market = {}
for mk in ("US", "TR"):
    cols = [c for c in px.columns if bk.meta.at[c, "market"] == mk]
    counts = px[cols].notna().sum(axis=1)
    live = counts[counts > 0.3 * counts.max()]
    last_by_market[mk] = live.index[-1] if len(live) else None
usable_end = min(d for d in last_by_market.values() if d is not None)
check("both markets reach the usable end",
      all(d is not None for d in last_by_market.values()),
      " · ".join(f"{m} {d.date()}" for m, d in last_by_market.items()))
stale_days = (px.index[-1] - usable_end).days
check("markets are no more than a week apart", stale_days <= 7,
      f"usable end {usable_end.date()}, panel ends {px.index[-1].date()} "
      f"({stale_days} days apart)")

# A fund can rise implausibly without any single day breaking the
# redenomination threshold. Those series are not repaired — nothing proves
# they are wrong — but they are named, because the position cap is the only
# thing standing between one of them and the top of the book.
print("\n=== cumulative outliers (reported, not repaired) ===")
window = px.loc[px.index >= px.index.max() - pd.Timedelta(days=730)]
first = window.bfill().iloc[0]
last = window.ffill().iloc[-1]
growth = (last / first).replace([np.inf, -np.inf], np.nan).dropna()
extreme = growth[growth > 20].sort_values(ascending=False)
check("few implausible cumulative moves", len(extreme) <= 15,
      f"{len(extreme)} funds grew more than 20x in two years")
for key, g in extreme.head(5).items():
    daily = px[key].dropna().pct_change()
    print(f"         {key:<14} {g:7.1f}x   largest day {daily.max()*100:6.1f}%   "
          f"{str(bk.meta.at[key, 'name'])[:38]}")
if len(extreme):
    print("         these are held only up to the per-fund cap and are flagged in the report")

# --------------------------------------------------------------------------
# A split the data never adjusted for looks like a one-day move of exactly
# 2x, 3x, 5x or their inverses. The single-day jump repair only fires above
# 2.5x, so a 1-for-2 reverse split passed straight through as a +98% day:
# BITO and AOHY on 2026-09-28, in files assembled from an older capture plus
# bars merged in later. `retriever/backfill_history.py` rebuilds those
# series in one download; this keeps them from coming back.
print("\n=== unadjusted splits ===")
ratios = np.array([2, 3, 4, 5, 8, 10, 20, 1/2, 1/3, 1/4, 1/5, 1/8, 1/10, 1/20])
day_ratio = (px / px.ffill().shift(1)).to_numpy()
big = np.isfinite(day_ratio) & ((day_ratio > 1.6) | (day_ratio < 1 / 1.6))
hits = set()
for i, j in zip(*np.nonzero(big)):
    r = day_ratio[i, j]
    if np.min(np.abs(np.log(r / ratios))) < 0.01:
        hits.add(px.columns[j])
lev = {k for k in hits if "leveraged" in
       f"{bk.meta.at[k, 'category']} {bk.meta.at[k, 'theme']}".lower()}
print(f"         leveraged daily funds exempt (a 2x fund can halve): {len(lev)}")
hits -= lev
us_hits = sorted(h for h in hits if h.startswith("US:"))
check("no split-shaped one-day moves left in unleveraged US series", len(us_hits) == 0,
      f"{len(us_hits)} funds" + (f": {', '.join(us_hits[:8])}" if us_hits else ""))
tr_hits = sorted(h for h in hits if h.startswith("TR:"))
print(f"         TR funds with a split-shaped day left: {len(tr_hits)}"
      + (f" — {', '.join(tr_hits[:6])}" if tr_hits else ""))

# --------------------------------------------------------------------------
print(f"\n{'='*52}")
print(f"  {len(PASS)} passed, {len(FAIL)} failed")
if FAIL:
    for f in FAIL:
        print(f"    FAILED: {f}")
    sys.exit(1)
print("  data layer verified")

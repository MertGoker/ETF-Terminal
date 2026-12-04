"""
The cash benchmark — the bar this project actually has to clear.

In a currency with a policy rate near fifty percent, "did the strategy make
money" is the wrong question. Lira left in a money-market fund compounded
at roughly 47% a year over the test window with almost no volatility and
almost no down days. Any portfolio of risk assets has to beat *that* before
it has earned anything, and most do not.

So cash is not modelled as a constant assumption. It is built from the
instruments an investor would really use: TEFAS money-market funds, which
are retail-accessible, publish a daily NAV, and track the overnight rate.
Using a measured series rather than a guessed rate matters twice over — the
rate moved during the window, and the figure is defensible because it came
from the same feed as everything else.

The index is an equal-weighted basket rather than a single fund, so one
manager's good or bad quarter does not define the benchmark.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

# A money-market fund that moves more than this is not behaving like cash
# and is excluded from the basket.
MAX_VOL = 0.03          # 3% annualised
MIN_OBS_RATIO = 0.9     # must have priced through the window


# The dollar side of the same question. Treasury-bill and ultra-short ETFs
# are what a USD investor parks cash in, and they are already in the panel.
USD_CASH = {"BIL", "BILS", "SGOV", "SHV", "TBIL", "XBIL", "USFR", "CLIP", "OBIL"}


def money_market_keys(book, start=None, end=None, max_vol: float = MAX_VOL,
                      market: str = "TR") -> list[str]:
    """
    Instruments that actually behaved like cash in the given market.

    Turkey: TEFAS money-market funds, which track the overnight rate and are
    retail-accessible. United States: Treasury-bill ETFs. The point of
    supporting both is to run one algorithm against two very different
    risk-free rates and see whether it reacts for the right reason.
    """
    if market.upper() == "US":
        cand = pd.Index([k for k in book.prices.columns
                         if k.startswith("US:") and k.split(":", 1)[1] in USD_CASH])
        max_vol = max(max_vol, 0.02)
    else:
        nm = book.meta["name"].fillna("").str.upper()
        cat = book.meta["category"].fillna("").str.upper()
        cand = book.meta.index[
            (book.meta["market"] == "TR")
            & (nm.str.contains("PARA PİYASASI|PARA PIYASASI") | cat.str.contains("LİKİT|PARA"))
        ]
    px = book.prices.loc[slice(start, end), [k for k in cand if k in book.prices.columns]]
    if px.empty:
        return []

    # Coverage has to be judged against the days this fund's own market was
    # open. The panel index is the union of both calendars, so a Turkish
    # fund prices on roughly 80% of its rows by construction — measuring
    # against the union would reject every one of them.
    traded = px.notna().sum(axis=1)
    market_open = traded >= 0.3 * traded.max()
    need = int(market_open.sum() * MIN_OBS_RATIO)
    keep = []
    for k in px.columns:
        s = px[k].dropna()
        if len(s) < need:
            continue
        r = s.pct_change().dropna()
        if r.empty:
            continue
        vol = float(r.std(ddof=0) * np.sqrt(252))
        # A fund that ever fell hard is not a cash substitute, whatever it
        # is called.
        if vol <= max_vol and float(r.min()) > -0.02:
            keep.append(k)
    return keep


def cash_index(book, start=None, end=None, budget: float = 1.0,
               market: str = "TR") -> pd.Series:
    """
    An equal-weighted, daily-rebalanced index of those funds.

    Daily rebalancing of near-identical instruments is harmless and keeps
    the series from drifting toward whichever fund did best.
    """
    keys = money_market_keys(book, start, end, market=market)
    if not keys:
        return pd.Series(dtype="float64")
    px = book.prices.loc[slice(start, end), keys].ffill()
    r = px.pct_change().mean(axis=1).fillna(0.0)
    return ((1.0 + r).cumprod() * budget).rename("CASH")


def cash_daily_returns(book, start=None, end=None, market: str = "TR") -> pd.Series:
    idx = cash_index(book, start, end, market=market)
    return idx.pct_change().fillna(0.0) if len(idx) else pd.Series(dtype="float64")


def annualised(idx: pd.Series) -> float:
    if len(idx) < 2:
        return float("nan")
    years = (idx.index[-1] - idx.index[0]).days / 365.25
    return float((idx.iloc[-1] / idx.iloc[0]) ** (1 / years) - 1) if years > 0 else float("nan")


def describe(book, start=None, end=None, market: str = "TR") -> dict:
    keys = money_market_keys(book, start, end, market=market)
    idx = cash_index(book, start, end, market=market)
    if idx.empty:
        return {"funds": 0}
    r = idx.pct_change().dropna()
    return {
        "market": market,
        "funds": len(keys),
        "annualised": annualised(idx),
        "volatility": float(r.std(ddof=0) * np.sqrt(252)),
        "worstDay": float(r.min()),
        "negativeDays": float((r < 0).mean()),
        "from": str(idx.index[0].date()),
        "to": str(idx.index[-1].date()),
    }

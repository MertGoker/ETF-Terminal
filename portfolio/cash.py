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


# Panel rows of cash history a hurdle needs before the first decision: the
# momentum window is 252 + 21 rows, plus slack for holidays.
HURDLE_LEAD = 300

# Panel rows, ending the day before `start`, on which the basket is chosen.
SELECT_ROWS = 300


def _row_before(book, when):
    idx = book.prices.index
    t0 = pd.Timestamp(when)
    if idx.tz is not None and t0.tz is None:
        t0 = t0.tz_localize(idx.tz)
    return int(idx.searchsorted(t0))


def basket_keys(book, start=None, end=None, market: str = "TR") -> list[str]:
    """
    The funds that make up cash, chosen *before* the period they price.

    Selection looks only at the SELECT_ROWS panel rows that end the day
    before `start`: a fund qualifies if it priced through that window, never
    fell 2% in a day and stayed under the volatility ceiling. The basket is
    then held fixed for the whole period. Choosing it on [start, end]
    instead -- as the first version did -- lets a fund's *later* behaviour
    decide whether its earlier returns count as cash, which is look-ahead:
    one Turkish money-market fund that misbehaved after 23 November 2026
    changed the hurdle a week earlier, and a run cut at that date disagreed
    with the full run.
    """
    if start is None:
        return money_market_keys(book, None, end, market=market)
    i = _row_before(book, start)
    idx = book.prices.index
    if i == 0:
        return money_market_keys(book, start, end, market=market)
    lo = str(idx[max(0, i - SELECT_ROWS)].date())
    hi = str(idx[i - 1].date())
    return money_market_keys(book, lo, hi, market=market)


def cash_index(book, start=None, end=None, budget: float = 1.0,
               market: str = "TR", lead: int = 0) -> pd.Series:
    """
    An equal-weighted, daily-rebalanced index of those funds.

    Daily rebalancing of near-identical instruments is harmless and keeps
    the series from drifting toward whichever fund did best.

    The basket comes from `basket_keys`: chosen on data that ends before
    `start` and then held fixed, so nothing after a decision date can change
    the cash series that decision was measured against.

    `lead` extends the series that many panel rows *before* `start`. Use it for anything that is
    fed to a strategy as a hurdle: the hurdle is "what cash returned over
    the momentum window", and a series that begins on the first decision
    date has no window behind it. Without the lead the hurdle was 0% on
    the first decision and only reached the full rate a year later.
    Benchmarks and `annualised` keep lead=0, so the reported cash return
    is still measured over the backtest window alone.
    """
    keys = basket_keys(book, start, end, market=market)
    if not keys:
        return pd.Series(dtype="float64")
    if lead and start is not None:
        idx = book.prices.index
        # as a date string, so it slices like the `end` it is paired with
        start = str(idx[max(0, _row_before(book, start) - lead)].date())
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
    keys = basket_keys(book, start, end, market=market)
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

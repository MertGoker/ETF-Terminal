"""
The ranking engine — component 1 of the three we implement ourselves.

What it answers: given everything knowable on a decision date, which funds
look most attractive for the week ahead, and how confident are we?

The design is deliberately conservative, because the data says it has to be.
Measured on our own panel (337 funds, ~98 weekly observations each, all
strictly before the live period):

    lag-1 autocorrelation of weekly returns      -0.024
    lag-1 autocorrelation of |weekly returns|    +0.137

Returns carry no usable linear memory; volatility does. So nothing here tries
to forecast a return. The score is a *cross-sectional ranking* — a claim that
one fund will do better than another, not that either will do well — and the
honest accuracy metric for it is rank correlation, not squared error.

Three ingredients, each with a reason to exist:

  momentum   12-1: the trailing year, skipping the most recent month. The
             skip is not decoration -- short-horizon reversal is well
             documented, and including the last month reliably dilutes the
             signal.
  risk       trailing volatility, entering as a penalty rather than a filter,
             so a strong trend can still outrank a quiet drifter.
  trend      an absolute gate: a fund below its own long moving average is
             excluded regardless of how it ranks against peers. This is what
             turns a long-only cross-sectional screen into something that can
             step aside in a falling market.

Complexity: for n funds and a d-day window, scoring is O(n·d) to build the
return matrix and O(n log n) to rank. Memory is O(n·d).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class SignalParams:
    """Every knob the ranking engine has. Frozen before the live period."""
    mom_lookback: int = 252       # trading days in the momentum window
    mom_skip: int = 21            # most recent days excluded (reversal guard)
    vol_lookback: int = 63        # trailing window for the risk penalty
    trend_lookback: int = 200     # moving average for the absolute gate
    vol_penalty: float = 0.5      # weight of the risk term in the composite
    use_trend_gate: bool = True
    rf_hurdle: bool = True        # rank on return *in excess of cash*
    cash_relative: bool = False   # measure everything in cash units
    min_obs_ratio: float = 0.8    # share of the window a fund must actually have

    def as_dict(self) -> dict:
        return dict(self.__dict__)


def _deflate(px: pd.DataFrame, deflator: pd.Series | None) -> pd.DataFrame:
    """
    Restate prices in units of cash.

    In a currency losing half its value a year, almost every fund trades
    above its own moving average and almost every momentum reading is
    positive — both are measuring the lira, not the fund. Dividing by the
    cash index removes the common term, so the trend gate asks "is this
    beating the risk-free alternative" rather than "is the number going up",
    and the volatility is of the excess rather than of the currency.

    Nominal prices stay the right basis in a low-rate currency, which is why
    this is a switch and not the default: the point is to see whether it
    changes the answer.
    """
    if deflator is None or px.empty:
        return px
    d = deflator.reindex(px.index).ffill().bfill()
    if d.isna().all() or float(d.iloc[-1]) <= 0:
        return px
    return px.div(d, axis=0)


def _zscore(s: pd.Series) -> pd.Series:
    """Cross-sectional z-score, robust to the degenerate single-name case."""
    s = s.astype("float64")
    sd = s.std(ddof=0)
    if not np.isfinite(sd) or sd == 0:
        return pd.Series(0.0, index=s.index)
    return (s - s.mean()) / sd


def momentum(view, keys: list[str], p: SignalParams,
             deflator: pd.Series | None = None) -> pd.Series:
    """
    Total return over the lookback window, excluding the most recent `skip`
    days. Computed from prices the view will actually hand over, so a fund
    without enough history simply yields NaN and drops out downstream.
    """
    need = p.mom_lookback + p.mom_skip
    px = view.window(need)[keys]
    px = _deflate(px, deflator)
    if len(px) < need * p.min_obs_ratio:
        # The whole panel is too short here; fall back to what exists rather
        # than returning nothing, and let the history filter do the excluding.
        need = len(px)
    if px.empty:
        return pd.Series(dtype="float64")

    # Endpoints have to be each fund's own first and last observation inside
    # the window, not whatever sits in rows 0 and -1 of the shared index.
    # New York and Istanbul keep different holidays, so the first row of any
    # window is routinely a day one market did not trade — reading it
    # literally returns NaN for every fund in that market and silently
    # empties the universe.
    start = px.bfill().iloc[0]
    tail = px.ffill()
    end = tail.iloc[-(p.mom_skip + 1)] if p.mom_skip < len(tail) else tail.iloc[-1]

    mom = (end / start) - 1.0
    enough = px.notna().sum() >= need * p.min_obs_ratio
    return mom.where(enough & start.notna() & end.notna())


def volatility(view, keys: list[str], p: SignalParams,
               deflator: pd.Series | None = None) -> pd.Series:
    """
    Annualised standard deviation of daily returns over the risk window.

    Computed on each fund's own observations: carrying a price forward
    across the other market's holiday would insert a zero return and
    understate the risk of whichever market had fewer trading days.
    """
    px = view.window(p.vol_lookback + 1)[keys]
    px = _deflate(px, deflator)
    if px.empty:
        return pd.Series(dtype="float64")
    r = px.pct_change()
    return r.std(ddof=0) * np.sqrt(252.0)


def trend_ok(view, keys: list[str], p: SignalParams,
             deflator: pd.Series | None = None) -> pd.Series:
    """True where the latest price sits at or above its own moving average."""
    px = view.window(p.trend_lookback)[keys]
    px = _deflate(px, deflator)
    ma = px.mean()
    last = px.ffill().iloc[-1]
    return (last >= ma).fillna(False)


def score(view, keys: list[str], p: SignalParams,
          rf_window_return: float = 0.0,
          cash_index: pd.Series | None = None) -> pd.DataFrame:
    """
    The full ranking for one decision date.

    Returns a frame indexed by fund with the raw ingredients kept alongside
    the composite, so a decision can be explained after the fact — which the
    weekly write-up has to do.
    """
    keys = [k for k in keys if k in view.prices.columns]
    if not keys:
        return pd.DataFrame(columns=["momentum", "volatility", "trend", "score", "rank"])

    # In cash units the hurdle is already inside the price series, so
    # subtracting it again would charge for it twice.
    deflator = cash_index if p.cash_relative else None
    mom = momentum(view, keys, p, deflator)
    vol = volatility(view, keys, p, deflator)
    trend = trend_ok(view, keys, p, deflator)

    ok = mom.notna() & vol.notna() & (vol > 0)
    mom, vol, trend = mom[ok], vol[ok], trend[ok]
    if mom.empty:
        return pd.DataFrame(columns=["momentum", "excess", "volatility", "trend",
                                     "score", "rank"])

    # The hurdle. A cross-sectional z-score only says a fund beat its peers;
    # it will happily rank a shortlist in which every member lost to cash.
    # Ranking on return *in excess of the risk-free alternative* gives the
    # score an absolute reference, and it is the one change that makes the
    # same algorithm behave differently in a 47% rate economy and a 4% one
    # without a single parameter being retuned.
    if p.cash_relative:
        excess = mom                      # already relative to cash
    elif p.rf_hurdle:
        excess = mom - rf_window_return
    else:
        excess = mom
    basis = excess if p.rf_hurdle else mom

    composite = _zscore(basis) - p.vol_penalty * _zscore(vol)
    if p.use_trend_gate:
        composite = composite.where(trend, other=np.nan)
    if p.rf_hurdle:
        # Nothing that failed to beat cash is investable, however well it
        # ranked against its peers.
        composite = composite.where(excess > 0, other=np.nan)

    out = pd.DataFrame({
        "momentum": mom,
        "excess": excess,
        "volatility": vol,
        "trend": trend,
        "score": composite,
    })
    out["rank"] = out["score"].rank(ascending=False, method="first")
    return out.sort_values("score", ascending=False)


# --------------------------------------------------------------------------
# how good was the ranking?
# --------------------------------------------------------------------------
def rank_ic(scores: pd.Series, realised: pd.Series) -> float:
    """
    Spearman correlation between the score and what actually happened.

    This is the right accuracy metric for a ranking signal. A value around
    0.03-0.05 sustained across many weeks is a real edge in this setting;
    anything much larger on a sample this short is usually a bug or luck.
    """
    both = pd.concat([scores, realised], axis=1).dropna()
    if len(both) < 5:
        return float("nan")
    a = both.iloc[:, 0].rank()
    b = both.iloc[:, 1].rank()
    if a.std(ddof=0) == 0 or b.std(ddof=0) == 0:
        return float("nan")
    return float(np.corrcoef(a, b)[0, 1])


def hit_rate(scores: pd.Series, realised: pd.Series, top_frac: float = 0.2) -> float:
    """Share of the top-scored bucket that beat the cross-sectional median."""
    both = pd.concat([scores, realised], axis=1).dropna()
    if len(both) < 5:
        return float("nan")
    n = max(1, int(len(both) * top_frac))
    top = both.nlargest(n, both.columns[0])
    med = both.iloc[:, 1].median()
    return float((top.iloc[:, 1] > med).mean())

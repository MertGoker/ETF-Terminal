"""
From target weights to actual orders — component 3 of the three.

This is the layer the professor's third question is about: the algorithm
produces a target, the book holds something else, and the gap is not
automatically a trade. Two things stand between them.

**Costs.** Every trade pays. A Turkish fund is bought and sold at its NAV
with a commission; a US ETF pays a commission plus the bid-ask spread, and
because the portfolio is valued in lira it also pays an FX spread on the way
in and out. Rebalancing twenty positions to a fresh optimum every week
sounds diligent and is mostly a transfer of wealth to intermediaries.

**No-trade bands.** So a position only moves when the gap between target and
actual is big enough to be worth the round trip. Inside the band the
position drifts, which is correct: last week's weight was also an estimate,
and the difference between two noisy estimates is not information.

Without a band, a momentum strategy on a few thousand funds turns over most
of the book every week. The band is the single change that decides whether
the strategy survives costs.

Complexity: O(n) over the union of held and targeted positions.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

EPS = 1e-12


@dataclass(frozen=True)
class CostModel:
    """
    Round-trip trading costs, in basis points of traded value.

    Defaults are deliberately not optimistic. A retail Turkish brokerage
    charges a few basis points on fund orders; US ETFs cost commission plus
    half the quoted spread each way; converting lira to dollars and back
    costs more than either. Understating these is the most common way a
    backtest flatters itself.
    """
    commission_bps_us: float = 5.0
    spread_bps_us: float = 4.0
    commission_bps_tr: float = 10.0
    spread_bps_tr: float = 0.0        # TEFAS executes at NAV: no spread
    fx_spread_bps: float = 15.0       # paid on the lira value of US trades

    def rate_for(self, market: str) -> float:
        """Cost as a fraction of traded value, one way."""
        if market == "US":
            bps = self.commission_bps_us + self.spread_bps_us + self.fx_spread_bps
        else:
            bps = self.commission_bps_tr + self.spread_bps_tr
        return bps / 10_000.0

    def as_dict(self) -> dict:
        return dict(self.__dict__)


@dataclass(frozen=True)
class TradeParams:
    band: float = 0.02            # no-trade half-width, in weight terms
    min_trade: float = 0.005      # orders smaller than this are not sent
    exit_band: float = 0.0        # a position dropped from the target goes to zero

    def as_dict(self) -> dict:
        return dict(self.__dict__)


@dataclass
class TradePlan:
    target: pd.Series
    held: pd.Series
    orders: pd.Series             # signed weight change actually executed
    post: pd.Series               # weights after execution
    turnover: float               # one-way, as a fraction of portfolio value
    cost: float                   # fraction of portfolio value paid away
    skipped: int                  # positions left alone inside the band

    def summary(self) -> dict:
        return {"turnover": round(self.turnover, 6),
                "cost": round(self.cost, 6),
                "trades": int((self.orders.abs() > EPS).sum()),
                "skippedInsideBand": self.skipped,
                "positions": int((self.post > EPS).sum())}


def plan_trades(target: pd.Series, held: pd.Series, meta: pd.DataFrame,
                costs: CostModel, p: TradeParams) -> TradePlan:
    """
    Decide what actually gets traded, and what it costs.

    A position the target has dropped entirely is always closed — leaving a
    stale holding inside the band would quietly turn the strategy into
    buy-and-hold of whatever it once liked.
    """
    idx = target.index.union(held.index)
    tgt = target.reindex(idx).fillna(0.0)
    cur = held.reindex(idx).fillna(0.0)

    gap = tgt - cur
    exiting = (tgt <= EPS) & (cur > EPS)

    trade = gap.abs() > p.band
    trade |= exiting                      # always finish an exit
    trade &= (gap.abs() > p.min_trade) | exiting

    orders = gap.where(trade, 0.0)
    post = cur + orders

    rates = pd.Series(
        [costs.rate_for(meta.at[k, "market"]) if k in meta.index else costs.rate_for("US")
         for k in idx], index=idx)

    turnover = float(orders.abs().sum())
    cost = float((orders.abs() * rates).sum())
    skipped = int(((gap.abs() > p.min_trade) & ~trade).sum())

    return TradePlan(target=tgt, held=cur, orders=orders, post=post,
                     turnover=turnover, cost=cost, skipped=skipped)


def drift(held: pd.Series, period_returns: pd.Series, cash_return: float = 0.0
          ) -> tuple[pd.Series, float]:
    """
    Carry a book forward one period.

    Weights are not static between decisions: a position that rises becomes
    a larger share of the portfolio on its own. Ignoring that overstates
    turnover, because part of next week's "gap" was already closed by the
    market.

    Returns the drifted weights and the portfolio's return for the period,
    with whatever was not invested earning `cash_return`.
    """
    w = held[held.abs() > EPS]
    r = period_returns.reindex(w.index).fillna(0.0)
    invested = float(w.sum())
    cash = max(0.0, 1.0 - invested)

    grown = w * (1.0 + r)
    port_return = float((w * r).sum() + cash * cash_return)
    total = float(grown.sum()) + cash * (1.0 + cash_return)
    if total <= EPS:
        return held * 0.0, port_return
    return (grown / total).reindex(held.index).fillna(0.0), port_return

"""
The walk-forward engine.

One loop, run identically for every strategy so comparisons mean something.
At each weekly decision date it:

  1. builds an `AsOf` view, which is the only thing the strategy can see;
  2. asks the strategy for target weights;
  3. executes with a lag, at the next trading day's prices;
  4. charges costs on what actually traded;
  5. carries the book forward to the next decision, letting weights drift.

**Execution timing.** A decision taken from Friday's closing data cannot be
filled at Friday's close — the prices were not known until the market shut.
Orders are therefore priced at the *next* trading day's close. This costs
the strategy a day of drift and is the single most common place a backtest
flatters itself; `execution_lag=0` is available for comparison and is
marked as unrealistic wherever it is reported.

**What the strategy can see.** Nothing but the view. The engine holds the
whole panel and the realised future, and never passes either in. A strategy
that wants to cheat has to be rewritten to do it.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable, Protocol

import numpy as np
import pandas as pd

from .data import AsOf, PriceBook
from .trading import CostModel, TradeParams, TradePlan, drift, plan_trades

EPS = 1e-12


class Strategy(Protocol):
    name: str

    def decide(self, view: AsOf, held: pd.Series, meta: pd.DataFrame) -> pd.Series:
        """Target weights given only what was knowable at `view.cutoff`."""
        ...

    def explain(self) -> dict:
        """Parameters, for the write-up and the archive."""
        ...


@dataclass
class BacktestResult:
    name: str
    equity: pd.Series                 # portfolio value, starting at the budget
    returns: pd.Series                # per-period portfolio return
    weights: pd.DataFrame             # post-trade weights at each decision
    turnover: pd.Series
    costs: pd.Series
    decisions: list[dict] = field(default_factory=list)
    params: dict = field(default_factory=dict)
    seconds: float = 0.0
    budget: float = 1_000_000.0
    currency: str = "TRY"

    @property
    def final_value(self) -> float:
        return float(self.equity.iloc[-1]) if len(self.equity) else float("nan")

    @property
    def total_return(self) -> float:
        if len(self.equity) < 2:
            return float("nan")
        return float(self.equity.iloc[-1] / self.equity.iloc[0] - 1.0)

    def holdings_at(self, when) -> pd.Series:
        when = pd.Timestamp(when)
        if when.tzinfo is None:
            when = when.tz_localize("UTC")
        rows = self.weights.loc[:when]
        if rows.empty:
            return pd.Series(dtype="float64")
        w = rows.iloc[-1]
        return w[w.abs() > EPS].sort_values(ascending=False)


def run_backtest(book: PriceBook, strategy: Strategy, start, end,
                 costs: CostModel | None = None,
                 trade_params: TradeParams | None = None,
                 budget: float = 1_000_000.0,
                 execution_lag: int = 1,
                 cash_returns: pd.Series | None = None,
                 progress: Callable[[int, int, pd.Timestamp], None] | None = None,
                 ) -> BacktestResult:
    """
    Run one strategy over the weekly calendar between `start` and `end`.

    `cash_returns` is the daily return series uninvested lira earn — the
    money-market basket from `portfolio.cash`, not an assumed constant. This
    matters more here than in most markets: the rate was near 47% over the
    window, so treating idle cash as earning nothing would have charged the
    regime overlay an enormous invisible penalty every week it stepped
    aside, and made a defensive strategy look far worse than it was.
    """
    cash_cum = None
    if cash_returns is not None and len(cash_returns):
        cash_cum = (1.0 + cash_returns.reindex(book.prices.index).fillna(0.0)).cumprod()

    def cash_leg(a: pd.Timestamp, b: pd.Timestamp) -> float:
        """Compounded cash return between two fills."""
        if cash_cum is None:
            return 0.0
        seg = cash_cum.loc[a:b]
        return float(seg.iloc[-1] / seg.iloc[0] - 1.0) if len(seg) > 1 else 0.0
    costs = costs or CostModel()
    trade_params = trade_params or TradeParams()
    t0 = time.time()

    dates = book.decision_dates(start, end)
    if len(dates) < 2:
        raise ValueError(f"need at least two decision dates, got {len(dates)}")

    all_days = book.prices.index

    def execution_date(d: pd.Timestamp) -> pd.Timestamp | None:
        """The bar an order decided on `d` is actually filled at."""
        pos = all_days.searchsorted(d)
        pos += execution_lag
        return all_days[pos] if pos < len(all_days) else None

    held = pd.Series(dtype="float64")
    equity = [budget]
    eq_index = [dates[0]]
    rets, turns, cost_list, rows, decisions = [], [], [], [], []

    prev_exec: pd.Timestamp | None = None

    for i, d in enumerate(dates[:-1]):
        if progress:
            progress(i + 1, len(dates) - 1, d)

        exec_d = execution_date(d)
        if exec_d is None:
            break

        # ---- carry the book from the previous fill to this one ----------
        if prev_exec is not None and len(held):
            period = book.realized(list(held.index), prev_exec, exec_d)
            held, port_r = drift(held, period, cash_leg(prev_exec, exec_d))
        else:
            port_r = 0.0

        # ---- decide, using only what was knowable at d ------------------
        view = book.as_of(d)
        target = strategy.decide(view, held, book.meta)

        plan = plan_trades(target, held, book.meta, costs, trade_params)
        held = plan.post

        gross = 1.0 + port_r
        net = gross * (1.0 - plan.cost)
        equity.append(equity[-1] * net)
        eq_index.append(exec_d)
        rets.append(net - 1.0)
        turns.append(plan.turnover)
        cost_list.append(plan.cost)
        rows.append(held.rename(exec_d))

        decisions.append({
            "decisionDate": str(d.date()),
            "executionDate": str(exec_d.date()),
            "periodReturn": round(port_r, 6),
            "netReturn": round(net - 1.0, 6),
            "equity": round(equity[-1], 2),
            **plan.summary(),
            **(strategy.last_note() if hasattr(strategy, "last_note") else {}),
        })
        prev_exec = exec_d

    # ---- final leg: hold to the end without trading ---------------------
    if prev_exec is not None and len(held):
        # Only mark to a bar that genuinely follows the last decision. Falling
        # back to the final row of the panel produced a closing entry whose
        # execution date equalled its decision date — a one-day look-ahead at
        # the very end of every run.
        last = execution_date(dates[-1])
        if last is not None and last > prev_exec:
            period = book.realized(list(held.index), prev_exec, last)
            held, port_r = drift(held, period, cash_leg(prev_exec, last))
            equity.append(equity[-1] * (1.0 + port_r))
            eq_index.append(last)
            rets.append(port_r)
            turns.append(0.0)
            cost_list.append(0.0)
            rows.append(held.rename(last))
            decisions.append({"decisionDate": str(dates[-1].date()),
                              "executionDate": str(last.date()),
                              "periodReturn": round(port_r, 6),
                              "netReturn": round(port_r, 6),
                              "equity": round(equity[-1], 2),
                              "turnover": 0.0, "cost": 0.0, "trades": 0,
                              "skippedInsideBand": 0,
                              "positions": int((held > EPS).sum()),
                              "note": "held to the end, no rebalance"})

    eq = pd.Series(equity, index=pd.DatetimeIndex(eq_index), name=strategy.name)
    idx = eq.index[1:]
    weights = (pd.DataFrame(rows).fillna(0.0) if rows
               else pd.DataFrame(index=idx))

    return BacktestResult(
        name=strategy.name,
        equity=eq,
        returns=pd.Series(rets, index=idx, name="return"),
        weights=weights,
        turnover=pd.Series(turns, index=idx, name="turnover"),
        costs=pd.Series(cost_list, index=idx, name="cost"),
        decisions=decisions,
        params={**strategy.explain(),
                "executionLag": execution_lag,
                "costs": costs.as_dict(),
                "trading": trade_params.as_dict(),
                "cashSource": ("money-market basket" if cash_returns is not None
                               else "none — idle cash earns zero")},
        seconds=time.time() - t0,
        budget=budget,
    )


def benchmark_series(book: PriceBook, ref_id: str, start, end,
                     budget: float = 1_000_000.0) -> pd.Series:
    """
    A market index rebased to the same budget, on the same decision grid.

    BIST 100 is quoted in lira and used as published. The S&P 500 is quoted
    in dollars and converted at each day's rate, because a lira investor
    holding it would have earned the currency move too — comparing an
    unconverted dollar index against a lira portfolio would be meaningless.
    """
    ser = book.ref.get(ref_id)
    if ser is None:
        return pd.Series(dtype="float64")
    dates = book.decision_dates(start, end)
    if not dates:
        return pd.Series(dtype="float64")
    s = ser.reindex(book.prices.index).ffill()
    if ref_id in ("GSPC",):
        s = s * book.fx
    # The portfolio is marked at execution dates, one trading day after each
    # decision. A benchmark sampled on the decision dates would be compared
    # against returns measured over a different interval, and every relative
    # statistic computed from it would be silently wrong — which is how the
    # tracking error and beta came back empty the first time.
    all_days = book.prices.index
    exec_dates = []
    for d in dates:
        pos = all_days.searchsorted(d) + 1
        if pos < len(all_days):
            exec_dates.append(all_days[pos])
    s = s.reindex(pd.DatetimeIndex(exec_dates)).dropna()
    if s.empty:
        return s
    return (s / s.iloc[0] * budget).rename(ref_id)

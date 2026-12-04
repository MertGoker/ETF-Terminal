"""
The strategy ladder.

Four rungs, each adding exactly one idea to the one below it, so a
difference in results can be attributed to that idea rather than to a pile
of simultaneous changes. Every rung sees the same data, pays the same
costs, trades on the same calendar and executes with the same lag.

    A0  buy and hold          pick once, never trade — the benchmark the
                              brief names, and the one that is hard to beat
    A1  equal weight          same shortlist every week, weighted equally:
                              isolates what the weighting layer contributes
    A2  price only            momentum ranking, inverse-volatility weights,
                              no-trade bands — the required price-only strategy
    A3  extended              A2 plus the regime overlay, shrinkage covariance
                              and equal risk contribution

A2 and A3 are the pair the brief asks to be compared under identical
conditions.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .covariance import ledoit_wolf
from .optimizer import WeightParams, target_weights
from .regime import read_regime
from .signals import SignalParams, score


@dataclass
class UniverseParams:
    """Who is allowed in the shortlist, recomputed at every decision."""
    min_history: int = 252
    min_adv: float = 50_000.0
    markets: tuple[str, ...] = ("US", "TR")
    exclude_leveraged: bool = True
    investable_only: bool = True
    cov_lookback: int = 252
    exclude: tuple[str, ...] = ()   # funds removed by hand, for robustness checks

    def as_dict(self) -> dict:
        return {**self.__dict__, "markets": list(self.markets),
                "exclude": list(self.exclude)}


class _Base:
    """Shared plumbing: eligibility, scoring, and a note for the write-up."""

    def __init__(self, universe: UniverseParams | None = None,
                 signal: SignalParams | None = None,
                 weights: WeightParams | None = None,
                 cash_index: pd.Series | None = None):
        self.universe = universe or UniverseParams()
        self.signal = signal or SignalParams()
        self.weights = weights or WeightParams()
        # The hurdle the shortlist has to clear. Supplied rather than
        # assumed, so the same strategy object can be run against a 47%
        # lira rate and a 4% dollar rate without being edited.
        self.cash_index = cash_index
        self._note: dict = {}

    def rf_over_window(self, view) -> float:
        """
        What cash returned over the same window the momentum is measured on.

        Sliced at the view's cutoff like everything else: a hurdle computed
        from rates that had not been set yet would be look-ahead of the
        subtlest kind.
        """
        if self.cash_index is None or not self.signal.rf_hurdle:
            return 0.0
        s = self.cash_index.loc[:view.cutoff].dropna()
        need = self.signal.mom_lookback + self.signal.mom_skip
        if len(s) < 20:
            return 0.0
        window = s.tail(min(need, len(s)))
        end = window.iloc[-(self.signal.mom_skip + 1)] if self.signal.mom_skip < len(window) else window.iloc[-1]
        return float(end / window.iloc[0] - 1.0)

    def last_note(self) -> dict:
        return self._note

    def eligible(self, view) -> list[str]:
        keys = view.eligible(min_history=self.universe.min_history,
                             min_adv=self.universe.min_adv,
                             markets=self.universe.markets,
                             exclude_leveraged=self.universe.exclude_leveraged,
                             investable_only=self.universe.investable_only)
        if self.universe.exclude:
            drop = set(self.universe.exclude)
            keys = [k for k in keys if k not in drop]
        return keys

    def ranked(self, view) -> pd.DataFrame:
        keys = self.eligible(view)
        return score(view, keys, self.signal,
                     rf_window_return=self.rf_over_window(view),
                     cash_index=self.cash_index)

    def explain(self) -> dict:
        return {"strategy": self.name,
                "universe": self.universe.as_dict(),
                "signal": self.signal.as_dict(),
                "weights": self.weights.as_dict(),
                "hurdle": "risk-free" if (self.signal.rf_hurdle and
                                          self.cash_index is not None) else "none"}


class BuyAndHold(_Base):
    """
    A0 — choose once, then do nothing.

    The benchmark the brief singles out. It pays costs exactly once, never
    reacts to anything, and is the thing every later rung has to justify
    itself against.
    """
    name = "A0 buy & hold"

    def __init__(self, **kw):
        super().__init__(**kw)
        self._fixed: pd.Series | None = None

    def decide(self, view, held, meta) -> pd.Series:
        if self._fixed is not None:
            self._note = {"note": "holding the original selection"}
            return self._fixed
        sc = self.ranked(view)
        if sc.empty:
            return pd.Series(dtype="float64")
        keys = list(sc.head(self.weights.n_hold).index)
        picks = pd.Index(keys)
        Sigma = pd.DataFrame(np.eye(len(keys)), index=keys, columns=keys)
        w = target_weights(sc, Sigma, meta, self.weights, exposure=1.0)
        self._fixed = w
        self._note = {"note": "initial selection",
                      "picked": int(len(picks)),
                      "topScore": round(float(sc["score"].iloc[0]), 4)}
        return w


class EqualWeight(_Base):
    """
    A1 — same shortlist each week, weighted equally.

    Routed through the same construction path as every other rung so that
    the per-fund cap and the market cap apply here too. Returning raw equal
    weights would let this benchmark hold a concentration the real
    strategies are forbidden, which would make the comparison meaningless.
    """
    name = "A1 equal weight"

    def __init__(self, **kw):
        super().__init__(**kw)
        self.weights = WeightParams(**{**self.weights.as_dict(),
                                       "risk_budget": "equal"})

    def decide(self, view, held, meta) -> pd.Series:
        sc = self.ranked(view)
        if sc.empty:
            return pd.Series(dtype="float64")
        keys = list(sc.head(self.weights.n_hold).index)
        n = len(keys)
        Sigma = pd.DataFrame(np.eye(n), index=keys, columns=keys)
        self._note = {"candidates": int(len(sc)), "picked": n}
        return target_weights(sc, Sigma, meta, self.weights, exposure=1.0)


class PriceOnly(_Base):
    """
    A2 — the required price-only strategy.

    Momentum decides who, inverse volatility decides how much, the bands
    decide whether it is worth trading. Nothing here uses anything but
    price history.
    """
    name = "A2 price only"

    def __init__(self, **kw):
        super().__init__(**kw)
        self.weights = WeightParams(**{**self.weights.as_dict(),
                                       "risk_budget": "inverse_vol"})

    def decide(self, view, held, meta) -> pd.Series:
        sc = self.ranked(view)
        sc = sc.dropna(subset=["score"])
        if sc.empty:
            self._note = {"note": "nothing cleared the hurdle — holding cash",
                          "rfWindow": round(self.rf_over_window(view), 4)}
            return pd.Series(dtype="float64")
        # Pick from the names that actually have a usable covariance window.
        # Taking the top 20 first and estimating afterwards silently dropped
        # whichever of them had gaps — the book ended up holding 13 names
        # when it meant to hold 20, with no indication anything was wrong.
        wide = list(sc.head(self.weights.n_hold * 3).index)
        r = view.aligned_returns(self.universe.cov_lookback, wide)
        if r.empty:
            return pd.Series(dtype="float64")
        sc = sc.loc[[k for k in sc.index if k in r.columns]]
        if sc.empty:
            return pd.Series(dtype="float64")
        keys = list(sc.head(self.weights.n_hold).index)
        r = r[keys]
        Sigma = pd.DataFrame(np.diag(r.var(ddof=0).to_numpy()),
                             index=r.columns, columns=r.columns)
        self._note = {"candidates": int(len(sc)),
                      "clearedHurdle": int(sc["score"].notna().sum()),
                      "rfWindow": round(self.rf_over_window(view), 4),
                      "topScore": round(float(sc["score"].iloc[0]), 4)}
        return target_weights(sc, Sigma, meta, self.weights, exposure=1.0)


class Extended(_Base):
    """
    A3 — A2 plus the three additions, each with a reason.

      shrinkage   the covariance a risk-budgeted portfolio needs is not
                  estimable from 252 observations without it
      ERC         equal risk contribution rather than inverse volatility,
                  which ignores correlation entirely
      regime      a two-state HMM scales total exposure down when the
                  market reads as turbulent; the withheld part sits in cash
    """
    name = "A3 extended"

    def __init__(self, min_exposure: float = 0.4, **kw):
        super().__init__(**kw)
        self.min_exposure = min_exposure
        self.weights = WeightParams(**{**self.weights.as_dict(),
                                       "risk_budget": "erc"})

    def decide(self, view, held, meta) -> pd.Series:
        sc = self.ranked(view)
        sc = sc.dropna(subset=["score"])
        if sc.empty:
            self._note = {"note": "nothing cleared the hurdle — holding cash",
                          "rfWindow": round(self.rf_over_window(view), 4)}
            return pd.Series(dtype="float64")
        wide = list(sc.head(self.weights.n_hold * 3).index)
        r = view.aligned_returns(self.universe.cov_lookback, wide)
        if r.empty:
            return pd.Series(dtype="float64")
        sc = sc.loc[[k for k in sc.index if k in r.columns]]
        if sc.empty:
            return pd.Series(dtype="float64")
        keys = list(sc.head(self.weights.n_hold).index)
        Sigma, delta = ledoit_wolf(r[keys])
        regime = read_regime(view, self.eligible(view)[:150],
                             min_exposure=self.min_exposure)

        self._note = {"candidates": int(len(sc)),
                      "clearedHurdle": int(sc["score"].notna().sum()),
                      "rfWindow": round(self.rf_over_window(view), 4),
                      "topScore": round(float(sc["score"].iloc[0]), 4),
                      "shrinkage": round(delta, 4),
                      **regime.as_dict()}
        return target_weights(sc, Sigma, meta, self.weights,
                              exposure=regime.exposure)

    def explain(self) -> dict:
        return {**super().explain(), "minExposure": self.min_exposure,
                "covariance": "ledoit-wolf constant correlation",
                "regime": "2-state gaussian HMM on cross-sectional log volatility"}


LADDER = {
    "A0": BuyAndHold,
    "A1": EqualWeight,
    "A2": PriceOnly,
    "A3": Extended,
}

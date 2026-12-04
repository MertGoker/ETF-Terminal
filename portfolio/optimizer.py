"""
Target weights — component 2 of the three we implement ourselves.

What it answers: given a ranked shortlist and an estimate of how they
co-move, how much of the portfolio should each one carry?

Equal weighting ignores that a volatile fund contributes far more risk than
a quiet one for the same money. Mean-variance optimisation would use the
return estimates, which the data says are noise. The middle ground is risk
budgeting: decide how much *risk* each position may contribute, then solve
for the money weights that deliver it.

Equal risk contribution asks for

    w_i · (Σw)_i  equal for every i

solved by the standard multiplicative fixed-point iteration, which keeps
weights positive by construction (so the portfolio is long-only without
needing a constraint) and converges quickly for the diagonally dominant
matrices shrinkage produces.

Complexity: O(n²) per iteration from the Σw product, O(k·n²) for k
iterations. k is typically under 50 at the tolerance used here, so for the
n≈30 shortlists we hold this is well under a millisecond.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

EPS = 1e-12


@dataclass(frozen=True)
class WeightParams:
    """Portfolio construction knobs. Frozen before the live period."""
    n_hold: int = 20              # positions carried
    max_weight: float = 0.10      # cap per fund
    min_weight: float = 0.005     # below this a position is not worth its costs
    max_per_market: float = 0.75  # cap on either market's share
    risk_budget: str = "erc"      # "erc" | "inverse_vol" | "equal"
    cash_floor: float = 0.0       # minimum cash held at all times

    def as_dict(self) -> dict:
        return dict(self.__dict__)


def equal_risk_contribution(Sigma: np.ndarray, max_iter: int = 500,
                            tol: float = 1e-9) -> np.ndarray:
    """
    Weights whose risk contributions are equal.

    Fixed point: w ← w · (b / (Σw)), renormalised. Starting from inverse
    volatility rather than equal weights cuts the iteration count roughly in
    half and lands in the same place.
    """
    n = Sigma.shape[0]
    if n == 0:
        return np.array([])
    if n == 1:
        return np.array([1.0])

    d = np.sqrt(np.clip(np.diag(Sigma), EPS, None))
    w = (1.0 / d)
    w /= w.sum()
    budget = np.full(n, 1.0 / n)

    # Damped multiplicative update on the *realised* risk contributions.
    # Driving on the marginal contribution alone (Σw)_i is not the ERC map
    # and collapses onto the lowest-variance name; the damping exponent
    # keeps the iteration stable when the shrunk matrix still carries
    # negative off-diagonal entries.
    best, best_err = w.copy(), np.inf
    for _ in range(max_iter):
        mrc = Sigma @ w
        rc = w * mrc
        total = rc.sum()
        if total <= EPS or not np.isfinite(total):
            break
        share = rc / total
        err = float(np.abs(share - budget).max())
        if err < best_err:
            best, best_err = w.copy(), err
        if err < tol:
            break
        w = w * np.sqrt(budget / np.clip(share, EPS, None))
        w = np.clip(w, EPS, None)
        w /= w.sum()

    if best_err > 0.02:
        # Did not settle — a matrix this ill-behaved does not deserve a
        # risk-budgeted answer. Inverse volatility is the honest fallback
        # and the caller is told by the returned weights, not by a silent
        # near-miss.
        inv = 1.0 / d
        return inv / inv.sum()
    return best


def _cap_within(prop: pd.Series, total: float, cap: float, floor: float) -> pd.Series:
    """
    Absolute weights that keep `prop`'s proportions, sum to `total`, and
    never exceed `cap` -- or, if that is impossible, fill every name to the
    cap and leave the rest uninvested.

    Solved as capped proportional allocation: find the scale λ for which
    Σ min(cap, λ·pᵢ) = total, by bisection. Names that land below `floor`
    are dropped and the allocation re-solved without them.

    The function this replaces normalised its input to 1, capped in those
    relative units, and then divided by the sum once more on the way out.
    When a market held fewer funds than its share needed -- one fund asked
    to carry 25% under a 10% cap -- the loop found no room to move the
    excess, broke out, and that final division restored the full 25%. Over
    the 78 weekly decisions this produced positions at 2.5x the cap and a
    market at 92% against a 75% limit, and the largest of those positions
    was the single fund that generated most of the reported profit.
    Nothing here renormalises upward: what cannot be placed stays in cash.
    """
    p = prop.clip(lower=0.0).astype("float64")
    p = p[p > EPS]
    if p.empty or total <= EPS:
        return pd.Series(dtype="float64")
    for _ in range(len(p) + 1):
        if len(p) * cap <= total + 1e-12:
            x = pd.Series(cap, index=p.index)           # all pinned; rest is cash
        else:
            lo, hi = 0.0, cap / float(p.min())          # at hi every name is capped
            for _ in range(80):
                mid = 0.5 * (lo + hi)
                if float(np.minimum(cap, mid * p).sum()) > total:
                    hi = mid
                else:
                    lo = mid
            x = np.minimum(cap, lo * p)
        small = x.index[x < floor - 1e-12]
        if len(small) == 0 or len(small) == len(p):
            return x if len(small) == 0 else pd.Series(dtype="float64")
        p = p.drop(small)
    return pd.Series(dtype="float64")


def target_weights(scores: pd.DataFrame, Sigma: pd.DataFrame, meta: pd.DataFrame,
                   p: WeightParams, exposure: float = 1.0) -> pd.Series:
    """
    The full construction for one decision date.

    `exposure` is the regime dial: anything it withholds stays in cash, so a
    turbulent reading reduces the invested fraction rather than reshuffling
    the same money between funds.
    """
    if scores.empty:
        return pd.Series(dtype="float64")

    shortlist = scores.dropna(subset=["score"]).head(p.n_hold).index
    shortlist = [k for k in shortlist if k in Sigma.index]
    if not shortlist:
        return pd.Series(dtype="float64")

    sub = Sigma.loc[shortlist, shortlist].to_numpy()

    if p.risk_budget == "equal":
        raw = np.full(len(shortlist), 1.0 / len(shortlist))
    elif p.risk_budget == "inverse_vol":
        d = np.sqrt(np.clip(np.diag(sub), EPS, None))
        raw = (1.0 / d) / (1.0 / d).sum()
    else:
        raw = equal_risk_contribution(sub)

    w = pd.Series(raw, index=shortlist).clip(lower=0.0)
    mk = meta.reindex(w.index)["market"].fillna("??")

    # The two limits can be jointly infeasible, and iterating between them
    # then oscillates rather than converging: if a market is allotted 25%
    # but only two of its funds made the shortlist, a 10% per-fund cap lets
    # them hold 20% at most. Solved directly instead — each market gets the
    # largest share that is simultaneously under its own limit and
    # reachable given the per-fund cap, and whatever cannot be placed stays
    # in cash rather than being forced into a position that breaks a rule.
    targets: dict[str, float] = {}
    for market in mk.unique():
        members = w.index[mk == market]
        natural = float(w[members].sum())
        reachable = len(members) * p.max_weight
        targets[market] = min(natural, p.max_per_market, reachable)

    placed = sum(targets.values())
    if placed > EPS:
        # Re-expand toward full investment if the caps left room and some
        # market can still absorb it.
        for _ in range(10):
            slack = 1.0 - sum(targets.values())
            if slack <= 1e-9:
                break
            room = {m: min(p.max_per_market, len(w.index[mk == m]) * p.max_weight) - t
                    for m, t in targets.items()}
            total_room = sum(v for v in room.values() if v > 0)
            if total_room <= 1e-9:
                break
            for m, r in room.items():
                if r > 0:
                    # Never past the market's own room. Unclamped, a market
                    # took slack·r/total_room even when slack exceeded
                    # total_room, and was pushed beyond what its funds could
                    # legally hold.
                    targets[m] += min(r, slack * (r / total_room))

    out = pd.Series(0.0, index=w.index)
    for market, share in targets.items():
        members = w.index[mk == market]
        sub = w[members]
        if float(sub.sum()) <= EPS or share <= EPS:
            continue
        x = _cap_within(sub, share, p.max_weight, p.min_weight)
        out[x.index] = x
    w = out

    invested = max(0.0, min(1.0, exposure * (1.0 - p.cash_floor)))
    return (w * invested).rename("target")


def risk_contributions(w: pd.Series, Sigma: pd.DataFrame) -> pd.Series:
    """Share of portfolio variance each position is responsible for."""
    keys = [k for k in w.index if k in Sigma.index]
    if not keys:
        return pd.Series(dtype="float64")
    wv = w[keys].to_numpy()
    S = Sigma.loc[keys, keys].to_numpy()
    rc = wv * (S @ wv)
    total = rc.sum()
    return pd.Series(rc / total if total > EPS else rc, index=keys)


def portfolio_volatility(w: pd.Series, Sigma: pd.DataFrame, periods: int = 252) -> float:
    keys = [k for k in w.index if k in Sigma.index]
    if not keys:
        return float("nan")
    wv = w[keys].to_numpy()
    S = Sigma.loc[keys, keys].to_numpy()
    return float(np.sqrt(max(wv @ S @ wv, 0.0)) * np.sqrt(periods))

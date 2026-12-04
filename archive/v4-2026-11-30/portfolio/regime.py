"""
Market regime detection — a two-state Gaussian hidden Markov model.

Momentum is not equally reliable at all times. It works while trends
persist and turns on you at reversals, which cluster in turbulent periods.
Rather than let the strategy discover that the hard way, the regime layer
asks a narrower question every week: does the market look calm or turbulent
right now, and how confident is that reading?

Why an HMM rather than clustering the same features with k-means: an HMM
models the *transition* between states, so it carries the empirical fact
that regimes persist — a single turbulent week does not flip the label, and
the probability of staying put is estimated from the data rather than
assumed. That persistence is the whole reason the signal is usable.

Implemented here with Baum-Welch (EM) because the model is small enough to
read: two states, one observation, a 2x2 transition matrix. Everything the
page and the report need to explain a decision is in the fitted parameters.

Complexity: O(T·k²) per EM iteration for k states and T observations, so
O(i·T·k²) for i iterations. With k=2 and T≈700 this is milliseconds.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

EPS = 1e-300


def market_feature(view, keys: list[str], lookback: int = 21,
                   history: int = 500) -> pd.Series:
    """
    One number per day describing market conditions: the cross-sectional
    average of trailing realised volatility, in logs.

    Built on the calendar-aligned return matrix, not the raw panel — the two
    markets keep different holidays, so a naive rolling window over the raw
    frame is mostly NaN and the series collapses to nothing.

    Log scale matters: volatility is right-skewed, and a Gaussian emission
    on raw volatility would put the calm state's mean in the wrong place.
    """
    r = view.aligned_returns(history, keys)
    if r.empty:
        return pd.Series(dtype="float64")
    vol = r.rolling(lookback).std(ddof=0).mean(axis=1) * np.sqrt(252.0)
    return np.log(vol.replace(0.0, np.nan)).dropna()


@dataclass
class HMMFit:
    mu: np.ndarray                 # emission means, ascending (calm first)
    sigma: np.ndarray              # emission standard deviations
    trans: np.ndarray              # 2x2 transition matrix
    start: np.ndarray
    loglik: float
    iterations: int
    gamma: np.ndarray = field(repr=False, default=None)   # posterior per step

    @property
    def persistence(self) -> tuple[float, float]:
        """P(stay calm), P(stay turbulent) — the reason to prefer an HMM."""
        return float(self.trans[0, 0]), float(self.trans[1, 1])


class TwoStateHMM:
    """Gaussian HMM with two hidden states, fitted by Baum-Welch."""

    def __init__(self, n_iter: int = 80, tol: float = 1e-6, seed: int = 7):
        self.n_iter = n_iter
        self.tol = tol
        self.seed = seed
        self.fit_: HMMFit | None = None

    # -- helpers -----------------------------------------------------------
    @staticmethod
    def _emission(x: np.ndarray, mu: np.ndarray, sigma: np.ndarray) -> np.ndarray:
        s = np.clip(sigma, 1e-6, None)
        z = (x[:, None] - mu[None, :]) / s[None, :]
        return np.exp(-0.5 * z ** 2) / (s[None, :] * np.sqrt(2 * np.pi))

    def fit(self, x: pd.Series | np.ndarray) -> HMMFit:
        obs = np.asarray(x, dtype="float64")
        obs = obs[np.isfinite(obs)]
        T = obs.size
        if T < 40:
            raise ValueError(f"need at least 40 observations, got {T}")

        rng = np.random.default_rng(self.seed)
        # Start from the quartiles: a deliberate, reproducible split rather
        # than a random one, so the same data always gives the same fit.
        lo, hi = np.percentile(obs, [25, 75])
        mu = np.array([lo, hi])
        sigma = np.array([obs.std(ddof=0) * 0.7] * 2)
        trans = np.array([[0.95, 0.05], [0.10, 0.90]])
        start = np.array([0.5, 0.5])

        prev_ll, it = -np.inf, 0
        gamma = None
        for it in range(1, self.n_iter + 1):
            B = self._emission(obs, mu, sigma)          # T x 2

            # forward with scaling (guards against underflow over T≈700)
            alpha = np.zeros((T, 2)); scale = np.zeros(T)
            alpha[0] = start * B[0]
            scale[0] = alpha[0].sum() + EPS
            alpha[0] /= scale[0]
            for t in range(1, T):
                alpha[t] = (alpha[t - 1] @ trans) * B[t]
                scale[t] = alpha[t].sum() + EPS
                alpha[t] /= scale[t]

            beta = np.zeros((T, 2)); beta[-1] = 1.0
            for t in range(T - 2, -1, -1):
                beta[t] = (trans @ (B[t + 1] * beta[t + 1])) / scale[t + 1]

            gamma = alpha * beta
            gamma /= gamma.sum(axis=1, keepdims=True) + EPS

            xi = np.zeros((2, 2))
            for t in range(T - 1):
                num = (alpha[t][:, None] * trans
                       * (B[t + 1] * beta[t + 1])[None, :]) / scale[t + 1]
                xi += num
            trans = xi / (xi.sum(axis=1, keepdims=True) + EPS)

            w = gamma.sum(axis=0) + EPS
            mu = (gamma * obs[:, None]).sum(axis=0) / w
            var = (gamma * (obs[:, None] - mu[None, :]) ** 2).sum(axis=0) / w
            sigma = np.sqrt(np.clip(var, 1e-8, None))
            start = gamma[0] / gamma[0].sum()

            ll = float(np.log(scale).sum())
            if abs(ll - prev_ll) < self.tol:
                prev_ll = ll
                break
            prev_ll = ll

        # Label the states by their mean so "0 = calm" always holds; without
        # this the labels swap between fits and every downstream rule breaks.
        order = np.argsort(mu)
        mu, sigma = mu[order], sigma[order]
        trans = trans[np.ix_(order, order)]
        start = start[order]
        gamma = gamma[:, order]

        self.fit_ = HMMFit(mu=mu, sigma=sigma, trans=trans, start=start,
                           loglik=prev_ll, iterations=it, gamma=gamma)
        return self.fit_

    def state_probability(self, x: pd.Series | np.ndarray) -> float:
        """P(turbulent) for the most recent observation."""
        if self.fit_ is None:
            self.fit(x)
        return float(self.fit_.gamma[-1, 1])


@dataclass
class RegimeRead:
    """What the strategy is told each week."""
    p_turbulent: float
    state: str
    exposure: float
    feature: float
    persistence: tuple[float, float]

    def as_dict(self) -> dict:
        return {"pTurbulent": round(self.p_turbulent, 4), "state": self.state,
                "exposure": round(self.exposure, 4),
                "feature": round(self.feature, 4),
                "stayCalm": round(self.persistence[0], 3),
                "stayTurbulent": round(self.persistence[1], 3)}


def read_regime(view, keys: list[str], min_exposure: float = 0.4,
                lookback: int = 21, n_iter: int = 60) -> RegimeRead:
    """
    Fit on everything knowable today and report the current state.

    Exposure scales linearly between full investment when calm and
    `min_exposure` when turbulent. A soft dial rather than a switch: the
    posterior is a probability, and treating a 0.55 reading as certainty
    would churn the portfolio on noise.
    """
    feat = market_feature(view, keys, lookback)
    if len(feat) < 60:
        return RegimeRead(0.0, "unknown", 1.0, float("nan"), (float("nan"),) * 2)
    hmm = TwoStateHMM(n_iter=n_iter)
    fit = hmm.fit(feat)
    p = float(fit.gamma[-1, 1])
    exposure = 1.0 - (1.0 - min_exposure) * p
    return RegimeRead(p_turbulent=p,
                      state="turbulent" if p > 0.5 else "calm",
                      exposure=exposure,
                      feature=float(feat.iloc[-1]),
                      persistence=fit.persistence)

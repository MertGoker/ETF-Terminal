"""
Covariance estimation under a severe data shortage.

With n funds and T observations the sample covariance matrix carries
n(n+1)/2 free parameters. A hundred candidates and two years of weekly data
means roughly 5,050 parameters estimated from 104 observations: the matrix
is rank deficient, its smallest eigenvalues are noise, and inverting it
amplifies exactly that noise.

An optimiser fed such a matrix does not find the best portfolio, it finds
the assets whose risk was most *underestimated* — the error-maximisation
problem. Shrinkage is the standard remedy: pull the sample estimate toward a
structured target that has few parameters and cannot be badly wrong.

Implemented here rather than imported so the shrinkage intensity is visible
and can be reported. Cross-checked against scikit-learn's LedoitWolf in
`verify_portfolio.py`.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

EPS = 1e-12


def constant_correlation_target(S: np.ndarray) -> np.ndarray:
    """
    The shrinkage target: every pair shares the average correlation, each
    asset keeps its own variance. Two parameters instead of n(n+1)/2, and it
    encodes a belief that is roughly true of funds — they co-move.
    """
    d = np.sqrt(np.clip(np.diag(S), EPS, None))
    R = S / np.outer(d, d)
    n = S.shape[0]
    if n < 2:
        return S.copy()
    off = ~np.eye(n, dtype=bool)
    rbar = float(np.clip(R[off].mean(), -0.999, 0.999))
    F = np.full((n, n), rbar)
    np.fill_diagonal(F, 1.0)
    return F * np.outer(d, d)


def _lw_identity(A: np.ndarray) -> tuple[np.ndarray, float]:
    """
    Ledoit-Wolf (2004) against the scaled-identity target.

    A different estimator from the constant-correlation one below, not a
    variation of it: the optimal intensity has its own derivation. Kept
    because scikit-learn implements exactly this, which gives the module a
    reference to be checked against.
    """
    T, n = A.shape
    S = (A.T @ A) / T
    m = float(np.trace(S) / n)
    F = np.eye(n) * m

    d2 = float(((S - F) ** 2).sum() / n)
    # mean squared deviation of each period's outer product from the sample
    b2 = 0.0
    for t in range(T):
        x = A[t:t + 1]
        b2 += float(((x.T @ x - S) ** 2).sum() / n)
    b2 = min(b2 / (T ** 2), d2)

    delta = 0.0 if d2 <= EPS else b2 / d2
    return delta * F + (1.0 - delta) * S, float(np.clip(delta, 0.0, 1.0))


def ledoit_wolf(returns: pd.DataFrame, target: str = "constant_correlation"
                ) -> tuple[pd.DataFrame, float]:
    """
    Shrunk covariance and the intensity used.

    Σ̂ = δ·F + (1-δ)·S, with δ chosen to minimise expected squared error.
    δ near 1 means the data said almost nothing and the structure is doing
    the work; δ near 0 means the sample was informative. Reporting it is the
    point — it is a direct readout of how much the estimate can be trusted.

    Complexity: O(n²T) for the sample matrix and the dispersion term, which
    dominates; O(n²) memory.
    """
    X = returns.dropna(axis=1, how="any")
    cols = X.columns
    A = X.to_numpy(dtype="float64")
    T, n = A.shape
    if n == 0 or T < 3:
        return pd.DataFrame(np.eye(max(n, 1)), index=cols, columns=cols), 1.0

    A = A - A.mean(axis=0, keepdims=True)

    if target == "identity":
        Sig, delta = _lw_identity(A)
        Sig = 0.5 * (Sig + Sig.T)
        w = np.linalg.eigvalsh(Sig)
        if w.min() <= 0:
            Sig += np.eye(n) * (abs(w.min()) + 1e-10)
        return pd.DataFrame(Sig, index=cols, columns=cols), delta

    S = (A.T @ A) / T
    F = (constant_correlation_target(S) if target == "constant_correlation"
         else np.diag(np.diag(S)))

    # pi: summed variance of the individual covariance estimates
    A2 = A ** 2
    pi_mat = (A2.T @ A2) / T - S ** 2
    pi = float(pi_mat.sum())

    # gamma: how far the target sits from the sample estimate
    gamma = float(((F - S) ** 2).sum())

    # rho: covariance between the sample entries and the target's own
    # estimation error. The diagonal term is exact; the off-diagonal part
    # uses Ledoit and Wolf's constant-correlation expression.
    d = np.sqrt(np.clip(np.diag(S), EPS, None))
    R = S / np.outer(d, d)
    off = ~np.eye(n, dtype=bool)
    rbar = float(np.clip(R[off].mean(), -0.999, 0.999)) if n > 1 else 0.0

    if target == "constant_correlation":
        theta = (A2 * A).T @ A / T - np.outer(np.diag(S), np.ones(n)) * S
        np.fill_diagonal(theta, 0.0)
        ratio = np.outer(1.0 / d, d)
        rho = float(np.diag(pi_mat).sum()
                    + rbar * 0.5 * ((ratio * theta) + (ratio.T * theta.T)).sum())
    else:
        # A diagonal target does not depend on the off-diagonal sample
        # entries, so only the diagonal contributes.
        rho = float(np.diag(pi_mat).sum())

    delta = 0.0 if gamma <= EPS else (pi - rho) / gamma / T
    delta = float(np.clip(delta, 0.0, 1.0))

    Sigma = delta * F + (1.0 - delta) * S
    # Numerical insurance: the optimiser needs a matrix it can factor.
    Sigma = 0.5 * (Sigma + Sigma.T)
    w = np.linalg.eigvalsh(Sigma)
    if w.min() <= 0:
        Sigma += np.eye(n) * (abs(w.min()) + 1e-10)
    return pd.DataFrame(Sigma, index=cols, columns=cols), delta


def correlation_from(Sigma: pd.DataFrame) -> pd.DataFrame:
    d = np.sqrt(np.clip(np.diag(Sigma.to_numpy()), EPS, None))
    return pd.DataFrame(Sigma.to_numpy() / np.outer(d, d),
                        index=Sigma.index, columns=Sigma.columns)


def condition_number(Sigma: pd.DataFrame) -> float:
    w = np.linalg.eigvalsh(Sigma.to_numpy())
    lo = max(float(w.min()), EPS)
    return float(w.max() / lo)

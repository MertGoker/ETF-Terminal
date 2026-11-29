"""
Volatility forecasting — where a time-series model actually earns its keep.

The measured case for doing this at all, from our own panel (337 funds,
~98 weekly observations each, every one before the live period):

    lag-1 autocorrelation of weekly returns      -0.024
    lag-1 autocorrelation of |weekly returns|    +0.137
    in-sample R² of return(t) on return(t-1)      0.017

Returns have no usable memory. Volatility has plenty. So the forecasting
effort goes here, not into predicting direction — and because a volatility
forecast is a point estimate rather than a ranking, squared-error metrics
(MSE, MAE) are genuinely the right way to score it, which they would not be
for the return signal.

Three forecasters share one interface so they can be compared on equal terms:

    EWMA     RiskMetrics, one parameter, no fitting. The baseline every
             other model has to beat to justify itself.
    GARCH    GARCH(1,1) by maximum likelihood, implemented here rather than
             pulled from a package -- it is one of the components we are
             asked to write ourselves, and the likelihood is short enough to
             read.
    GRU      a deliberately small recurrent net over log-variance sequences,
             pooled across funds. Small on purpose: the honest sample size is
             the number of time periods, not funds x periods, because the
             funds move together.

Scored with MSE and MAE against realised variance, and with QLIKE, which the
forecasting literature prefers because it stays meaningful when the realised
proxy is noisy -- which, at weekly horizons, it always is.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy.optimize import minimize

TRADING_DAYS = 252
EPS = 1e-12


# --------------------------------------------------------------------------
# the realised target
# --------------------------------------------------------------------------
def realised_variance(returns: pd.DataFrame, horizon: int) -> pd.DataFrame:
    """
    Sum of squared daily returns over the *next* `horizon` days.

    This is the thing a forecast made today is trying to hit. It is shifted
    backwards so that row t holds what happened after t — used only for
    scoring, never as an input.
    """
    sq = returns.pow(2)
    fwd = sq.rolling(horizon).sum().shift(-horizon)
    return fwd


# --------------------------------------------------------------------------
# forecasters
# --------------------------------------------------------------------------
class VolModel:
    name = "base"

    def forecast(self, returns: pd.Series, horizon: int) -> float:
        """Variance expected over the next `horizon` days. Daily units × h."""
        raise NotImplementedError

    def forecast_frame(self, returns: pd.DataFrame, horizon: int) -> pd.Series:
        return pd.Series({c: self.forecast(returns[c].dropna(), horizon)
                          for c in returns.columns})


class EWMAVol(VolModel):
    """RiskMetrics exponentially weighted variance. No fitting, no overfit."""
    name = "ewma"

    def __init__(self, lam: float = 0.94):
        self.lam = lam

    def forecast(self, returns: pd.Series, horizon: int) -> float:
        r = returns.to_numpy(dtype="float64")
        if r.size < 20:
            return float("nan")
        lam = self.lam
        w = lam ** np.arange(r.size - 1, -1, -1)
        w /= w.sum()
        var_daily = float(np.sum(w * r ** 2))
        return var_daily * horizon


class GarchVol(VolModel):
    """
    GARCH(1,1):  σ²_t = ω + α·r²_{t-1} + β·σ²_{t-1}

    Fitted by maximum likelihood under a Gaussian innovation. Parameters are
    constrained to ω>0, α,β≥0, α+β<1 — without the last one the process is
    not stationary and the multi-step forecast diverges.

    Complexity: O(T) per likelihood evaluation, O(k·T) for the fit with k
    optimiser iterations. For our T≈500 this is a few milliseconds.
    """
    name = "garch"

    def __init__(self, max_iter: int = 200):
        self.max_iter = max_iter
        self.params_: tuple[float, float, float] | None = None

    @staticmethod
    def _nll(theta, r):
        omega, alpha, beta = theta
        if omega <= 0 or alpha < 0 or beta < 0 or alpha + beta >= 0.999:
            return 1e10
        n = r.size
        var = np.empty(n)
        var[0] = r.var() if r.var() > 0 else EPS
        for t in range(1, n):
            var[t] = omega + alpha * r[t - 1] ** 2 + beta * var[t - 1]
            if var[t] <= 0:
                return 1e10
        return 0.5 * np.sum(np.log(var) + r ** 2 / var)

    def fit(self, r: np.ndarray) -> tuple[float, float, float]:
        v = max(float(np.var(r)), EPS)
        start = np.array([v * 0.05, 0.08, 0.88])
        res = minimize(self._nll, start, args=(r,), method="Nelder-Mead",
                       options={"maxiter": self.max_iter, "xatol": 1e-8, "fatol": 1e-8})
        omega, alpha, beta = res.x
        if omega <= 0 or alpha < 0 or beta < 0 or alpha + beta >= 0.999:
            # Fit did not land in the admissible region; fall back to the
            # unconditional variance rather than returning nonsense.
            return (v * 0.05, 0.08, 0.88)
        self.params_ = (omega, alpha, beta)
        return self.params_

    def forecast(self, returns: pd.Series, horizon: int) -> float:
        r = returns.to_numpy(dtype="float64")
        if r.size < 60:
            return float("nan")
        r = r - r.mean()
        omega, alpha, beta = self.fit(r)
        # roll the recursion forward to today
        var = max(float(np.var(r)), EPS)
        for t in range(1, r.size):
            var = omega + alpha * r[t - 1] ** 2 + beta * var
        # then project h steps and sum, using the closed form for the mean
        persist = alpha + beta
        uncond = omega / max(1.0 - persist, EPS)
        total, v = 0.0, var
        for _ in range(horizon):
            v = omega + persist * v
            total += v
        if not np.isfinite(total) or total <= 0:
            return uncond * horizon
        return float(total)


class GruVol(VolModel):
    """
    A small GRU over log realised variance.

    Pooled across funds, because no single fund has enough history. Kept
    small (one layer, few hidden units) on purpose: the effective sample size
    is closer to the number of weeks than to funds × weeks, since the funds
    share most of their variation.
    """
    name = "gru"

    def __init__(self, seq_len: int = 24, hidden: int = 12, epochs: int = 30,
                 lr: float = 0.01, seed: int = 7):
        self.seq_len = seq_len
        self.hidden = hidden
        self.epochs = epochs
        self.lr = lr
        self.seed = seed
        self.model = None
        self.mu_ = 0.0
        self.sd_ = 1.0

    # -- data shaping ------------------------------------------------------
    def _sequences(self, logvar: np.ndarray):
        X, y = [], []
        for i in range(self.seq_len, logvar.shape[0]):
            X.append(logvar[i - self.seq_len:i])
            y.append(logvar[i])
        if not X:
            return None, None
        return np.asarray(X, dtype="float32"), np.asarray(y, dtype="float32")

    @staticmethod
    def _tensor(arr):
        """
        Build a tensor without the NumPy bridge.

        The installed torch was compiled against NumPy 1.x, so
        `torch.from_numpy` raises "Numpy is not available" under NumPy 2.
        Going through plain Python lists costs a copy and sidesteps the ABI
        mismatch entirely, which is cheaper than pinning the whole
        scientific stack to an older major version for one model.
        """
        import torch
        return torch.tensor(np.asarray(arr, dtype="float32").tolist(),
                            dtype=torch.float32)

    def available(self) -> bool:
        try:
            import torch  # noqa: F401
            return True
        except Exception:
            return False

    def fit_panel(self, returns: pd.DataFrame, horizon: int, verbose: bool = False):
        """Train once on the whole panel, up to the caller's cutoff."""
        try:
            import torch
            import torch.nn as nn
        except Exception as exc:
            self.model = None
            self.error_ = f"torch unavailable: {exc}"
            return self

        torch.manual_seed(self.seed)
        np.random.seed(self.seed)

        rv = returns.pow(2).rolling(horizon).sum().dropna(how="all")
        rv = rv.replace(0.0, np.nan)
        logv = np.log(rv.clip(lower=EPS))

        seqs, targets = [], []
        for col in logv.columns:
            col_v = logv[col].dropna().to_numpy(dtype="float64")
            if col_v.size < self.seq_len + 12:
                continue
            X, y = self._sequences(col_v)
            if X is None:
                continue
            seqs.append(X); targets.append(y)
        if not seqs:
            return self
        X = np.concatenate(seqs); y = np.concatenate(targets)

        self.mu_, self.sd_ = float(X.mean()), float(X.std() or 1.0)
        Xn = (X - self.mu_) / self.sd_
        yn = (y - self.mu_) / self.sd_

        class Net(nn.Module):
            def __init__(self, hidden):
                super().__init__()
                self.gru = nn.GRU(1, hidden, batch_first=True)
                self.head = nn.Linear(hidden, 1)

            def forward(self, x):
                out, _ = self.gru(x)
                return self.head(out[:, -1, :]).squeeze(-1)

        net = Net(self.hidden)
        opt = torch.optim.Adam(net.parameters(), lr=self.lr)
        lossf = nn.MSELoss()
        xt = self._tensor(Xn).unsqueeze(-1)
        yt = self._tensor(yn)

        n = xt.shape[0]
        batch = min(512, n)
        for ep in range(self.epochs):
            perm = torch.randperm(n)
            tot = 0.0
            for i in range(0, n, batch):
                idx = perm[i:i + batch]
                opt.zero_grad()
                loss = lossf(net(xt[idx]), yt[idx])
                loss.backward()
                opt.step()
                tot += float(loss) * len(idx)
            if verbose and (ep + 1) % 10 == 0:
                print(f"     gru epoch {ep+1:>3}  loss {tot/n:.4f}")
        net.eval()
        self.model = net
        self.error_ = None
        self._horizon = horizon
        return self

    def forecast(self, returns: pd.Series, horizon: int) -> float:
        import torch
        if self.model is None:
            return float("nan")
        rv = returns.pow(2).rolling(horizon).sum().dropna()
        rv = rv[rv > 0]
        if rv.size < self.seq_len:
            return float("nan")
        seq = np.log(rv.to_numpy(dtype="float64")[-self.seq_len:])
        seqn = (seq - self.mu_) / self.sd_
        with torch.no_grad():
            x = self._tensor(seqn).view(1, -1, 1)
            pred = float(self.model(x))
        return float(np.exp(pred * self.sd_ + self.mu_))


# --------------------------------------------------------------------------
# scoring
# --------------------------------------------------------------------------
@dataclass
class VolScore:
    model: str
    n: int
    mse: float
    mae: float
    qlike: float
    corr: float
    fit_seconds: float

    def row(self) -> dict:
        return dict(self.__dict__)


def score_forecasts(pred: pd.Series, actual: pd.Series, model: str,
                    seconds: float = 0.0) -> VolScore:
    """
    MSE and MAE on variance, plus QLIKE.

    QLIKE = log(σ̂²) + σ²_realised / σ̂²  is minimised at σ̂² = σ², and unlike
    MSE it does not let a handful of turbulent weeks dominate the comparison.
    """
    both = pd.concat([pred.rename("p"), actual.rename("a")], axis=1).dropna()
    both = both[(both["p"] > 0) & (both["a"] >= 0)]
    if len(both) < 5:
        return VolScore(model, len(both), *( [float("nan")] * 4 ), seconds)
    p, a = both["p"].to_numpy(), both["a"].to_numpy()
    mse = float(np.mean((p - a) ** 2))
    mae = float(np.mean(np.abs(p - a)))
    qlike = float(np.mean(np.log(p) + a / p))
    corr = float(np.corrcoef(np.sqrt(p), np.sqrt(a))[0, 1]) if len(p) > 2 else float("nan")
    return VolScore(model, len(both), mse, mae, qlike, corr, seconds)

"""
Measuring a strategy, and measuring the signal inside it.

Two different questions live here and they need different instruments.

**Did the portfolio do well?** Return on its own answers nothing — it does
not say whether the result came from skill, from risk, or from the currency.
So every headline figure is paired with what it cost to get: volatility,
drawdown, turnover, and the fees actually paid.

**Was the signal right?** This is where the choice of metric matters most.
The ranking engine does not forecast a return, it forecasts an *ordering*,
so squared error is the wrong tool — it would punish a model that ranked
every fund perfectly but scaled its scores differently. The right measure is
rank correlation between the score and what followed. Squared error belongs
to the volatility forecasts, which really are point estimates, and it is
applied there instead.

Periods are weekly throughout, so annualisation uses 52.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

PERIODS = 52
EPS = 1e-12


# --------------------------------------------------------------------------
# portfolio performance
# --------------------------------------------------------------------------
def cagr(equity: pd.Series) -> float:
    if len(equity) < 2:
        return float("nan")
    years = (equity.index[-1] - equity.index[0]).days / 365.25
    if years <= 0:
        return float("nan")
    return float((equity.iloc[-1] / equity.iloc[0]) ** (1 / years) - 1)


def volatility(returns: pd.Series) -> float:
    return float(returns.std(ddof=1) * np.sqrt(PERIODS)) if len(returns) > 2 else float("nan")


def sharpe(returns: pd.Series, rf_annual: float = 0.0) -> float:
    """
    Excess return per unit of volatility.

    `rf_annual` matters a great deal in lira: with a double-digit policy
    rate, a strategy that merely keeps up with cash has no excess return at
    all, and a Sharpe computed against zero would flatter it badly.
    """
    if len(returns) < 3:
        return float("nan")
    rf_period = (1 + rf_annual) ** (1 / PERIODS) - 1
    ex = returns - rf_period
    sd = ex.std(ddof=1)
    return float(ex.mean() / sd * np.sqrt(PERIODS)) if sd > EPS else float("nan")


def sortino(returns: pd.Series, rf_annual: float = 0.0) -> float:
    """Like Sharpe, but only downside deviation counts as risk."""
    if len(returns) < 3:
        return float("nan")
    rf_period = (1 + rf_annual) ** (1 / PERIODS) - 1
    ex = returns - rf_period
    down = ex[ex < 0]
    dd = np.sqrt((down ** 2).mean()) if len(down) else 0.0
    return float(ex.mean() / dd * np.sqrt(PERIODS)) if dd > EPS else float("nan")


def drawdown_curve(equity: pd.Series) -> pd.Series:
    peak = equity.cummax()
    return equity / peak - 1.0


def max_drawdown(equity: pd.Series) -> tuple[float, pd.Timestamp | None, pd.Timestamp | None]:
    """Worst peak-to-trough fall, and when it happened."""
    if len(equity) < 2:
        return float("nan"), None, None
    dd = drawdown_curve(equity)
    trough = dd.idxmin()
    peak = equity.loc[:trough].idxmax()
    return float(dd.min()), peak, trough


def calmar(equity: pd.Series) -> float:
    mdd, _, _ = max_drawdown(equity)
    g = cagr(equity)
    return float(g / abs(mdd)) if mdd and abs(mdd) > EPS else float("nan")


def value_at_risk(returns: pd.Series, q: float = 0.05) -> tuple[float, float]:
    """Historical VaR and the average loss beyond it (CVaR)."""
    if len(returns) < 10:
        return float("nan"), float("nan")
    var = float(np.quantile(returns, q))
    tail = returns[returns <= var]
    return var, float(tail.mean()) if len(tail) else float("nan")


# --------------------------------------------------------------------------
# relative to a benchmark
# --------------------------------------------------------------------------
def align(a: pd.Series, b: pd.Series) -> tuple[pd.Series, pd.Series]:
    both = pd.concat([a.rename("a"), b.rename("b")], axis=1).dropna()
    return both["a"], both["b"]


def tracking_error(returns: pd.Series, bench: pd.Series) -> float:
    a, b = align(returns, bench)
    if len(a) < 3:
        return float("nan")
    return float((a - b).std(ddof=1) * np.sqrt(PERIODS))


def information_ratio(returns: pd.Series, bench: pd.Series) -> float:
    """Active return divided by the risk taken to get it."""
    a, b = align(returns, bench)
    if len(a) < 3:
        return float("nan")
    d = a - b
    sd = d.std(ddof=1)
    return float(d.mean() / sd * np.sqrt(PERIODS)) if sd > EPS else float("nan")


def beta_alpha(returns: pd.Series, bench: pd.Series,
               rf_annual: float = 0.0) -> tuple[float, float]:
    """
    Sensitivity to the benchmark, and what is left after accounting for it.

    Alpha is the figure that answers "was this skill or just exposure"; it
    is annualised and net of the risk-free rate.
    """
    a, b = align(returns, bench)
    if len(a) < 5:
        return float("nan"), float("nan")
    rf = (1 + rf_annual) ** (1 / PERIODS) - 1
    x, y = (b - rf).to_numpy(), (a - rf).to_numpy()
    var = x.var(ddof=1)
    if var <= EPS:
        return float("nan"), float("nan")
    beta = float(np.cov(x, y, ddof=1)[0, 1] / var)
    alpha = float((y.mean() - beta * x.mean()) * PERIODS)
    return beta, alpha


# --------------------------------------------------------------------------
# the whole report for one run
# --------------------------------------------------------------------------
@dataclass
class Report:
    name: str
    rows: dict

    def __str__(self) -> str:
        w = max(len(k) for k in self.rows)
        out = [f"  {self.name}"]
        for k, v in self.rows.items():
            out.append(f"    {k:<{w}}  {v}")
        return "\n".join(out)


def summarise(result, bench: pd.Series | None = None,
              rf_annual: float = 0.0) -> dict:
    """Every headline figure for one backtest, as plain numbers."""
    eq, r = result.equity, result.returns
    mdd, peak, trough = max_drawdown(eq)
    var, cvar = value_at_risk(r)

    out = {
        "finalValue": float(eq.iloc[-1]) if len(eq) else float("nan"),
        "totalReturn": result.total_return,
        "cagr": cagr(eq),
        "volatility": volatility(r),
        "sharpe": sharpe(r, rf_annual),
        "sortino": sortino(r, rf_annual),
        "maxDrawdown": mdd,
        "drawdownPeak": str(peak.date()) if peak is not None else None,
        "drawdownTrough": str(trough.date()) if trough is not None else None,
        "calmar": calmar(eq),
        # What the strategy earned *beyond* the money-market fund, which is
        # the only number that says whether picking funds added anything.
        # In TRY cash compounds near 47% a year, so raw CAGR and Calmar make
        # a portfolio that sat in near-cash funds look like a hedge fund:
        # the tuned strategy once showed Calmar 7.2 while losing to cash.
        "cagrOverCash": (1.0 + cagr(eq)) / (1.0 + rf_annual) - 1.0,
        "var95": var,
        "cvar95": cvar,
        "bestPeriod": float(r.max()) if len(r) else float("nan"),
        "worstPeriod": float(r.min()) if len(r) else float("nan"),
        "hitRate": float((r > 0).mean()) if len(r) else float("nan"),
        "periods": int(len(r)),
        "turnoverTotal": float(result.turnover.sum()),
        "turnoverPerPeriod": float(result.turnover.mean()),
        "costTotal": float(result.costs.sum()),
        "costDrag": float(result.costs.sum() / max(len(r), 1) * PERIODS),
        "avgPositions": float(np.mean([d.get("positions", np.nan)
                                       for d in result.decisions])),
        "seconds": result.seconds,
    }
    if bench is not None and len(bench) > 2:
        br = bench.pct_change().dropna()
        beta, alpha = beta_alpha(r, br, rf_annual)
        out.update({
            "benchTotalReturn": float(bench.iloc[-1] / bench.iloc[0] - 1),
            "excessReturn": result.total_return - float(bench.iloc[-1] / bench.iloc[0] - 1),
            "trackingError": tracking_error(r, br),
            "informationRatio": information_ratio(r, br),
            "beta": beta,
            "alpha": alpha,
        })
    return out


def table(reports: dict[str, dict], keys: list[str] | None = None) -> str:
    """Side-by-side comparison, formatted for a terminal or a report."""
    keys = keys or ["totalReturn", "cagr", "volatility", "sharpe", "sortino",
                    "maxDrawdown", "calmar", "hitRate", "turnoverTotal",
                    "costTotal", "avgPositions"]
    pct = {"totalReturn", "cagr", "volatility", "maxDrawdown", "hitRate",
           "costTotal", "costDrag", "excessReturn", "alpha", "trackingError",
           "var95", "cvar95", "bestPeriod", "worstPeriod", "benchTotalReturn",
           "cagrOverCash"}
    names = list(reports)
    width = max(len(k) for k in keys) + 2
    head = " " * width + "".join(f"{n:>16}" for n in names)
    lines = [head, "-" * len(head)]
    for k in keys:
        cells = []
        for n in names:
            v = reports[n].get(k)
            if v is None or (isinstance(v, float) and not np.isfinite(v)):
                cells.append(f"{'—':>16}")
            elif k in pct:
                cells.append(f"{v*100:>15.2f}%")
            else:
                cells.append(f"{v:>16.2f}")
        lines.append(f"{k:<{width}}" + "".join(cells))
    return "\n".join(lines)


# --------------------------------------------------------------------------
# signal quality
# --------------------------------------------------------------------------
def spearman(a: pd.Series, b: pd.Series) -> float:
    both = pd.concat([a.rename("a"), b.rename("b")], axis=1).dropna()
    if len(both) < 5:
        return float("nan")
    ra, rb = both["a"].rank(), both["b"].rank()
    if ra.std(ddof=0) <= EPS or rb.std(ddof=0) <= EPS:
        return float("nan")
    return float(np.corrcoef(ra, rb)[0, 1])


@dataclass
class ICReport:
    """
    Information coefficient across decision dates.

    `mean` around 0.02-0.05 sustained over many weeks is a genuine edge in
    cross-sectional equity selection. The t-statistic is what separates an
    edge from a run of luck: with 79 weekly observations, anything under
    about 2 should not be presented as evidence of skill.
    """
    per_date: pd.Series
    mean: float
    std: float
    t_stat: float
    hit_rate: float
    n: int

    def as_dict(self) -> dict:
        return {"meanIC": round(self.mean, 4), "stdIC": round(self.std, 4),
                "tStat": round(self.t_stat, 2), "hitRate": round(self.hit_rate, 4),
                "dates": self.n}


def information_coefficient(ics: pd.Series) -> ICReport:
    ics = ics.dropna()
    n = len(ics)
    if n < 3:
        return ICReport(ics, float("nan"), float("nan"), float("nan"), float("nan"), n)
    m, sd = float(ics.mean()), float(ics.std(ddof=1))
    t = m / (sd / np.sqrt(n)) if sd > EPS else float("nan")
    return ICReport(ics, m, sd, float(t), float((ics > 0).mean()), n)

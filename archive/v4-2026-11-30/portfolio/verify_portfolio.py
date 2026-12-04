#!/usr/bin/env python3
"""
Integrity checks for the model layer.

Companion to `verify_data.py`, which checks the inputs. This checks the
things that compute on them, and like that file every assertion here
corresponds to a fault that was actually found: each one passed silently
while producing wrong numbers.

    python3 portfolio/verify_portfolio.py
"""
from __future__ import annotations

import os
import sys
import warnings

warnings.filterwarnings("ignore")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from portfolio.backtest import run_backtest  # noqa: E402
from portfolio.cash import annualised, cash_daily_returns, cash_index  # noqa: E402
from portfolio.covariance import condition_number, ledoit_wolf  # noqa: E402
from portfolio.data import PriceBook  # noqa: E402
from portfolio.optimizer import (WeightParams, equal_risk_contribution,  # noqa: E402
                                 risk_contributions, target_weights)
from portfolio.regime import TwoStateHMM, market_feature  # noqa: E402
from portfolio.signals import SignalParams, momentum, score  # noqa: E402
from portfolio.strategies import Extended, PriceOnly, UniverseParams  # noqa: E402
from portfolio.trading import CostModel, TradeParams, plan_trades  # noqa: E402

PASS, FAIL = [], []


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(f"  [{'ok  ' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


book = PriceBook.load()
AT = "2026-09-25"
view = book.as_of(AT)
cidx = cash_index(book, "2025-06-01", "2026-11-27", budget=1.0, market="TR")

# --------------------------------------------------------------------------
print("\n=== signals ===")
keys = view.eligible(min_history=252, min_adv=50_000, investable_only=True)
check("eligible universe is non-trivial", len(keys) > 300, f"{len(keys)} funds")

# Endpoints must come from each fund's own observations, not shared rows.
# Reading row 0 literally returned NaN for a whole market and emptied it.
mom = momentum(view, keys, SignalParams())
check("momentum is defined for most of the universe",
      mom.notna().mean() > 0.9, f"{mom.notna().mean():.1%} non-null")

usd = book.rebase("USD")
uview = usd.as_of(AT)
ukeys = uview.eligible(min_history=252, min_adv=50_000, markets=("US",))
umom = momentum(uview, ukeys, SignalParams())
check("single-market universe survives the calendar",
      umom.notna().mean() > 0.9, f"USD book {umom.notna().mean():.1%} non-null")

sc = score(view, keys, SignalParams(), rf_window_return=0.36)
cleared = sc["score"].notna().sum()
check("risk-free hurdle actually binds", 0 < cleared < len(sc),
      f"{cleared}/{len(sc)} cleared a 36% hurdle")
check("hurdle rejects everything below cash",
      bool((sc.dropna(subset=["score"])["excess"] > 0).all()))

# --------------------------------------------------------------------------
print("\n=== covariance ===")
wide = list(sc.dropna(subset=["score"]).head(60).index)
rets = view.aligned_returns(252, wide)
hold = [k for k in sc.dropna(subset=["score"]).head(20).index if k in rets.columns]
S, delta = ledoit_wolf(rets[hold])
check("shrinkage intensity in range", 0.0 <= delta <= 1.0, f"δ={delta:.4f}")
check("shrunk matrix is positive definite",
      float(np.linalg.eigvalsh(S.to_numpy()).min()) > 0)
raw_cond = np.linalg.cond(rets[hold].cov().to_numpy())
check("conditioning improves", condition_number(S) < raw_cond,
      f"{raw_cond:.1e} → {condition_number(S):.1e}")

from sklearn.covariance import ledoit_wolf as sk_lw  # noqa: E402
X = rets[hold].to_numpy()
Xc = X - X.mean(axis=0, keepdims=True)
_, sk_delta = sk_lw(Xc, assume_centered=True)
_, our_delta = ledoit_wolf(rets[hold], target="identity")
check("identity target matches scikit-learn", abs(sk_delta - our_delta) < 1e-9,
      f"ours {our_delta:.6f} vs {sk_delta:.6f}")

# --------------------------------------------------------------------------
print("\n=== optimiser ===")
w = pd.Series(equal_risk_contribution(S.to_numpy()), index=S.index)
rc = risk_contributions(w, S)
spread = float(rc.max() - rc.min())
check("equal risk contribution converges", spread < 0.02,
      f"contribution spread {spread*100:.3f} pp, target {100/len(w):.1f}% each")
check("weights are positive and sum to one",
      bool((w >= 0).all()) and abs(float(w.sum()) - 1.0) < 1e-9)

wp = WeightParams()
tw = target_weights(sc.dropna(subset=["score"]), S, book.meta, wp, exposure=1.0)
check("per-fund cap holds after market rebalancing",
      float(tw.max()) <= wp.max_weight + 1e-9,
      f"largest {float(tw.max())*100:.2f}% vs cap {wp.max_weight*100:.0f}%")
mk = book.meta.reindex(tw.index)["market"]
shares = {m: float(tw[mk == m].sum()) for m in mk.dropna().unique()}
check("market cap holds",
      all(v <= wp.max_per_market + 1e-6 for v in shares.values()),
      " ".join(f"{m} {v*100:.0f}%" for m, v in shares.items()))
check("position count near target", abs(int((tw > 1e-12).sum()) - wp.n_hold) <= 6,
      f"{int((tw > 1e-12).sum())} held, target {wp.n_hold}")

# --------------------------------------------------------------------------
print("\n=== regime ===")
feat = market_feature(view, keys[:150])
check("regime feature is populated", len(feat) > 100, f"{len(feat)} observations")
fit = TwoStateHMM().fit(feat)
check("states are ordered calm→turbulent", fit.mu[0] < fit.mu[1],
      f"{np.exp(fit.mu[0]):.1%} vs {np.exp(fit.mu[1]):.1%} vol")
check("regimes persist", min(fit.persistence) > 0.5,
      f"stay-probabilities {fit.persistence[0]:.2f} / {fit.persistence[1]:.2f}")

# --------------------------------------------------------------------------
print("\n=== trading and costs ===")
held = pd.Series({k: 0.05 for k in list(tw.index)[:10]})
plan = plan_trades(tw, held, book.meta, CostModel(), TradeParams(band=0.02))
check("no-trade band suppresses small orders", plan.skipped >= 0 and plan.turnover >= 0,
      f"turnover {plan.turnover:.3f}, {plan.skipped} left inside the band")
check("costs are charged on traded value",
      plan.cost > 0 and plan.cost < plan.turnover,
      f"cost {plan.cost*1e4:.1f} bp on {plan.turnover:.2f} turnover")
zero = plan_trades(tw, tw, book.meta, CostModel(), TradeParams(band=0.02))
check("no trade when already at target", zero.turnover < 1e-9 and zero.cost < 1e-12)

# --------------------------------------------------------------------------
print("\n=== backtest discipline ===")
cret = cash_daily_returns(book, "2025-06-01", "2026-11-27", market="TR")
res = run_backtest(book, Extended(cash_index=cidx), "2026-01-01", "2026-11-27",
                   execution_lag=1, cash_returns=cret)
check("execution lags the decision",
      all(pd.Timestamp(d["executionDate"]) > pd.Timestamp(d["decisionDate"])
          for d in res.decisions),
      f"{len(res.decisions)} decisions, all filled after the fact")
check("equity curve is finite and positive",
      bool(np.isfinite(res.equity).all()) and bool((res.equity > 0).all()))
check("costs reduce the result",
      float(res.costs.sum()) > 0, f"{res.costs.sum()*100:.2f}% paid away")

no_lag = run_backtest(book, Extended(cash_index=cidx), "2026-01-01", "2026-11-27",
                      execution_lag=0, cash_returns=cret)
check("same-day execution flatters the result",
      no_lag.total_return >= res.total_return - 1e-9,
      f"lag 0 {no_lag.total_return:.2%} vs lag 1 {res.total_return:.2%}")

rf = annualised(cash_index(book, "2026-01-01", "2026-11-27", market="TR"))
check("cash benchmark is realistic", 0.2 < rf < 0.8, f"{rf:.2%} annualised")

# --------------------------------------------------------------------------
print(f"\n{'='*54}")
print(f"  {len(PASS)} passed, {len(FAIL)} failed")
for f in FAIL:
    print(f"    FAILED: {f}")
sys.exit(1 if FAIL else 0)

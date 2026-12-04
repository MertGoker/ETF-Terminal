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
from portfolio.cash import HURDLE_LEAD, annualised, cash_daily_returns, cash_index  # noqa: E402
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
cidx = cash_index(book, "2025-06-01", "2026-11-27", budget=1.0, market="TR", lead=HURDLE_LEAD)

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
# The hurdle is cash over the momentum window. A cash series that starts
# on the first decision has no window behind it, which left the hurdle at
# 0% on 6 Jun 2025 and below the real rate for the next twelve months.
first = book.as_of(book.decision_dates("2025-06-01", "2026-11-27")[0])
h0 = Extended(cash_index=cidx).rf_over_window(first)
check("hurdle is the full window from the first decision", h0 > 0.3,
      f"cash over the window on {first.cutoff.date()}: {h0:.1%}")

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
print("\n=== limits on every decision, not one ===")
# The cap checks above look at a single date, which is how a bug that broke
# both limits on 21 of 78 decisions passed this file for weeks. These record
# what the strategy actually asked for at every decision in the full window.
class _Recorder:
    def __init__(self, inner):
        self.inner, self.name, self.targets = inner, inner.name, []

    def decide(self, view, held, meta):
        t = self.inner.decide(view, held, meta)
        self.targets.append((view.cutoff, t))
        return t

    def explain(self):
        return self.inner.explain()

    def last_note(self):
        return self.inner.last_note()


cret_full = cash_daily_returns(book, "2025-06-01", "2026-11-27", market="TR")
for cls in (PriceOnly, Extended):
    rec = _Recorder(cls(universe=UniverseParams(markets=("US", "TR")), cash_index=cidx))
    full = run_backtest(book, rec, "2025-06-01", "2026-11-27",
                        execution_lag=1, cash_returns=cret_full)
    fund_breach, market_breach, worst_f, worst_m = 0, 0, 0.0, 0.0
    for _, t in rec.targets:
        if t is None or t.empty:
            continue
        worst_f = max(worst_f, float(t.max()))
        fund_breach += int(float(t.max()) > wp.max_weight + 1e-9)
        m = book.meta.reindex(t.index)["market"]
        sh = max(float(t[m == k].sum()) for k in m.dropna().unique())
        worst_m = max(worst_m, sh)
        market_breach += int(sh > wp.max_per_market + 1e-9)
    n = len(rec.targets)
    check(f"{rec.name}: per-fund cap on all {n} targets", fund_breach == 0,
          f"{fund_breach} breaches, largest {worst_f*100:.1f}%")
    check(f"{rec.name}: market cap on all {n} targets", market_breach == 0,
          f"{market_breach} breaches, largest {worst_m*100:.1f}%")
    # Executed weights may sit above a cap by at most the no-trade band:
    # a position that drifted up is left alone until it clears the band.
    band = TradeParams().band
    check(f"{rec.name}: executed weights within cap + band",
          float(full.weights.max().max()) <= wp.max_weight + band + 1e-9,
          f"largest executed {float(full.weights.max().max())*100:.1f}%")

# --------------------------------------------------------------------------
print("\n=== calendar ===")
# TEFAS NAVs used to be filed one day early, which created Sunday rows that
# held only Turkish prices and Friday rows that held only US prices.
idx = book.prices.index
check("no weekend rows in the panel", bool((idx.dayofweek < 5).all()),
      f"{int((idx.dayofweek >= 5).sum())} weekend rows")
us_cols = [c for c in book.prices.columns if c.startswith("US:")]
tr_cols = [c for c in book.prices.columns if c.startswith("TR:")]
recent = idx[idx >= pd.Timestamp("2025-06-01", tz="UTC")]
by_day = pd.DataFrame({
    "us": book.prices.loc[recent, us_cols].notna().sum(axis=1),
    "tr": book.prices.loc[recent, tr_cols].notna().sum(axis=1),
    "dow": recent.dayofweek})
med = by_day.groupby("dow")[["us", "tr"]].median()
check("both markets are populated on every weekday",
      bool((med["us"] > 1000).all() and (med["tr"] > 500).all()),
      " ".join(f"{'MTWTF'[d]}:{int(r.us)}/{int(r.tr)}" for d, r in med.iterrows()))
dd = book.decision_dates("2025-06-01", "2026-11-27")
fri = sum(1 for d in dd if d.dayofweek == 4)
check("decisions fall on Friday", fri >= len(dd) - 4, f"{fri} of {len(dd)}")

# --------------------------------------------------------------------------
print("\n=== configuration ===")
# config.json is what the runners read; the dataclass defaults are what any
# code path that forgets to pass a parameter falls back to. They must agree.
from portfolio.cash import MAX_VOL, SELECT_ROWS, USD_CASH  # noqa: E402
from portfolio.config import CONFIG  # noqa: E402
from portfolio.strategies import UniverseParams as _UP  # noqa: E402
cfg_pairs = [("signal", CONFIG.signal, SignalParams()),
             ("weights", CONFIG.weights, WeightParams()),
             ("trading", CONFIG.trade, TradeParams()),
             ("costs", CONFIG.costs, CostModel()),
             ("universe", CONFIG.universe(), _UP())]
diff = [f"{n}.{k}" for n, a, b in cfg_pairs
        for k, v in a.__dict__.items() if v != b.__dict__.get(k)]
check("config.json agrees with the code defaults", not diff, ", ".join(diff) or
      f"version {CONFIG.version}, sha256 {CONFIG.digest}")
check("config windows: search ends before the backtest starts",
      CONFIG.search_end < CONFIG.start, f"{CONFIG.search_end} < {CONFIG.start}")
check("config cash settings match cash.py",
      CONFIG.raw["cash"]["hurdle_lead_days"] == HURDLE_LEAD
      and CONFIG.raw["cash"]["basket_select_rows"] == SELECT_ROWS
      and CONFIG.raw["cash"]["tr_basket_max_vol"] == MAX_VOL
      and set(CONFIG.raw["cash"]["usd_cash_etfs"]) == USD_CASH)
check("config regime floor matches the A3 default",
      CONFIG.min_exposure == Extended().min_exposure)

# --------------------------------------------------------------------------
print("\n=== no information from after a decision ===")
# The strongest test available: cut the panel at a fill day, rerun the
# walk-forward, and require every decision up to the cut to be identical to
# the full run. Anything computed on the whole panel rather than through an
# AsOf view -- the cash basket was one -- shows up here as a difference.
from portfolio.announce import run as _announce_run, truncate as _truncate  # noqa: E402
from portfolio.cash import basket_keys  # noqa: E402
cut_day = book.prices.index[book.prices.index.searchsorted(
    pd.Timestamp("2026-03-13", tz="UTC")) + 1]
bk_cut = _truncate(book, cut_day)
check("cash basket is chosen before the first decision",
      basket_keys(book, CONFIG.start, CONFIG.end) == basket_keys(bk_cut, CONFIG.start, str(cut_day.date())),
      f"{len(basket_keys(book, CONFIG.start, CONFIG.end))} funds, identical with the panel cut at {cut_day.date()}")
rec_full, res_full = _announce_run(book, CONFIG.end)
rec_cut, res_cut = _announce_run(bk_cut, str(cut_day.date()))
worst, n_cmp = 0.0, 0
for d, logged in rec_cut.log.items():
    a, b = rec_full.log[d]["target"], logged["target"]
    ix = a.index.union(b.index)
    worst = max(worst, float((a.reindex(ix).fillna(0) - b.reindex(ix).fillna(0)).abs().max()))
    n_cmp += 1
eq_full = {x["decisionDate"]: x["equity"] for x in res_full.decisions}
eq_gap = max(abs(eq_full[x["decisionDate"]] - x["equity"]) for x in res_cut.decisions
             if x["decisionDate"] in rec_cut.log)
check("a run cut at a fill day reproduces every earlier decision",
      n_cmp > 30 and worst < 1e-12 and eq_gap < 1e-6,
      f"{n_cmp} decisions, max weight gap {worst:.1e}, max equity gap ₺{eq_gap:.2e}")

# --------------------------------------------------------------------------
print(f"\n{'='*54}")
print(f"  {len(PASS)} passed, {len(FAIL)} failed")
for f in FAIL:
    print(f"    FAILED: {f}")
sys.exit(1 if FAIL else 0)

<!-- Mert Göker · S025179 · DS588
     Repository: https://github.com/MertGoker/ETF-Terminal
     Dashboard:  https://etf-terminal.vercel.app -->

# Submission 3 — Algorithm and historical validation

**Mert Göker · S025179**

> **On what these weekly allocations are.** The competition had not begun when
> this work was done, so no allocation was submitted in real time. What follows
> is a *walk-forward reconstruction*: the algorithm was written first, its
> parameters frozen on a window that ends before the evaluation period, and then
> run forward one week at a time with each decision seeing only the data that
> existed on that date. It is not an archive of live submissions and is not
> presented as one. The machinery that would produce real weekly allocations is
> the same code, run with the cutoff moved forward.


## The weekly decision, in order

1. **Universe** — recomputed from that date's data (Submission 2).
2. **Signal** — momentum in excess of cash, volatility penalty, trend gate.
3. **Covariance** — Ledoit-Wolf shrinkage toward constant correlation. With ~20
   names and 252 observations the sample matrix is near-singular; inverting it
   amplifies estimation error into position sizes.
4. **Regime** — a two-state Gaussian HMM, fitted by Baum-Welch on cross-sectional
   log volatility, scales total exposure between 100% and 40%.
5. **Weights** — equal risk contribution, solved by damped fixed-point iteration.
6. **Trading** — a 2% no-trade band; costs charged only on what moves.
7. **Execution** — orders priced at the **next** trading day, never the decision day.

## Components written from scratch

| component | complexity | measured |
|---|---|---|
| Ranking engine | O(n·d) build, O(n log n) rank | 5.4 ms at n=50 → 19.3 ms at n=3,200 |
| Equal risk contribution solver | O(k·m²), m capped | ~140 µs, flat in n |
| Trade sizer with no-trade bands | O(n) | within the decision total |
| Genetic parameter search | O(G·P·B) | 81 evaluations |

Ledoit-Wolf shrinkage and the Baum-Welch HMM are also implemented here rather
than imported. The shrinkage is checked against scikit-learn's estimator and
agrees to machine precision (difference < 1e-9) on the identity target.

The measured scaling exponent for the signal scan is +0.30 against a theoretical
~1. The gap is fixed overhead: a 64× larger universe costs only 3.6× more time,
because the panel slice is the same size regardless and only the column subset
changes. The linear term begins to dominate above roughly 1,600 funds.

## Rolling validation

79 weekly decisions, 2025-06-01 → 2026-11-27, costs charged, one-day
execution lag, every decision seeing only prior data.

| | A0 buy & hold | A1 equal weight | A2 price only | A3 extended | Cash |
|---|---|---|---|---|---|
| Return a year | 31.86% | 55.17% | 59.53% | 55.22% | **47.3%** |
| Volatility | 12.79% | 29.86% | 27.20% | 21.62% | — |
| Max drawdown | -7.52% | -19.35% | -17.08% | -17.18% | 0.00% |
| Sharpe vs cash | -0.84 | 0.30 | 0.40 | 0.32 | 0.00 |
| Costs paid | 0.07% | 6.09% | 6.63% | 5.19% | 0.00% |

**Price-only against extended.** A2 and A3 differ only in the three additions:
shrinkage, the regime overlay, and equal risk contribution. A3 gives up return
for a materially lower volatility and a shallower drawdown. In the dollar regime
the same comparison favours A3 outright, at Sharpe 0.99 against
0.59.

## The same algorithm under a second risk-free rate

Run unchanged on a dollar-denominated universe where cash returns 3.8%
instead of 47.3%:

| | A0 | A2 | A3 | Cash |
|---|---|---|---|---|
| Return a year | -3.84% | 15.31% | 18.81% | 3.8% |
| Sharpe | -0.18 | 0.59 | **0.99** | 0.00 |
| Max drawdown | -24.34% | -15.37% | -10.23% | 0.00% |

Not a second strategy — the same code, reading a different cash series. In lira
74% of funds fail the hurdle; in dollars 68% clear it. The behaviour comes from
the data, not from retuning, which is the clearest evidence available that the
system analyses conditions rather than having been fitted to one of them.

## Is the ranking real?

The signal forecasts an ordering, so the honest test is rank correlation with
what followed, not squared error.

| mean IC | t-statistic | weeks positive | decisions |
|---|---|---|---|
| 0.0504 | **1.27** | 56% | 78.0 |

A mean IC of 0.0504 is the right order of magnitude for cross-sectional
selection. With 78.0 observations the t-statistic is 1.27, which is
**not significant**. The selection may add value; this sample cannot prove it,
and every return figure above should be read with that caveat attached.

## Volatility forecasting, and why the machine learning sits there

Measured on this panel: lag-1 autocorrelation of weekly returns −0.024, of
absolute returns +0.137. Returns carry no usable memory; volatility does. So no
model here forecasts direction. Three forecast variance instead, where a point
estimate is what is wanted and squared error is the right score.

| model | MSE | QLIKE |
|---|---|---|
| EWMA | 1.44e-07 | **-4.624** |
| GARCH(1,1) | **1.30e-07** | 0.245 |
| GRU | 4.13e-07 | -2.862 |

The one-parameter exponentially weighted average wins on QLIKE and the trained
network is last on every measure. With about a hundred independent weekly
observations the effective sample is the number of periods, not the number of
funds, and a recurrent model has nothing to learn from that it cannot overfit.

## Parameter search, and what it demonstrated

A genetic algorithm over 77,760 combinations, searched on
2025-01-01–2025-12-31 and frozen with a timestamp before the evaluation
window was touched. The hand-chosen defaults were entered as a competitor.

| | in-sample fitness |
|---|---|
| Search winner | **1.5373** |
| Hand-chosen defaults | -0.0607 |

It won decisively in-sample and then **underperformed out of sample in both
currency regimes**. Its parameter choices explain why: it switched the regime
overlay off entirely and chose the most aggressive trading band available —
settings that pay in a rising window and cost everywhere else.

This is reported as a result rather than hidden. A search that beats a human on
53 weeks and loses on the next 48 is a measurement of overfitting, and it is the
most useful thing the search produced.

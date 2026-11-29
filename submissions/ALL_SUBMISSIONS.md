# DS588 — Algorithmic Portfolio Management
**Mert Göker · S025179**

| | |
|---|---|
| Repository | <https://github.com/MertGoker/ETF-Terminal> |
| Dashboard | <https://etf-terminal.vercel.app> |
| Base currency | Turkish lira · ₺1,000,000 |
| Decision frequency | weekly |

All four submissions in one document. The individual files are kept unedited
in `submissions/SUBMISSION_1.md` … `SUBMISSION_4.md`; this is their
concatenation, not a rewrite.

> **On what the weekly allocations are.** The competition had not begun when
> this work was done, so no allocation was submitted in real time. What follows
> is a *walk-forward reconstruction*: the algorithm was written first, its
> parameters frozen on a window that ends before the evaluation period, and then
> run forward one week at a time with each decision seeing only the data that
> existed on that date. It is not an archive of live submissions and is not
> presented as one.

---

## Submission 1 — Project setup

| | |
|---|---|
| Repository | <https://github.com/MertGoker/ETF-Terminal> |
| Dashboard | <https://etf-terminal.vercel.app> |
| Base currency | Turkish lira |
| Starting budget | ₺1,000,000 |
| Decision frequency | weekly |

### What exists at this point

A data pipeline and a dashboard. No allocation algorithm yet.

The retriever collects two fund universes without an API key: US exchange-traded
funds from Yahoo Finance's public chart endpoint, and Turkish funds from TEFAS,
the official registry. Prices are stored one file per fund and served as static
JSON, so the dashboard needs no server.

| | funds | coverage |
|---|---|---|
| United States | 5,024 | 2023-11-27 → 2026-11-27 |
| Türkiye | 2,044 | 2023-11-27 → 2026-11-27 |

### Data decisions already made

**Total return, not price.** US funds carry an adjusted close that folds in
distributions; TEFAS publishes NAV, which is already cum-distribution. Mixing
the two would understate US returns by roughly the dividend yield.

**One currency, converted daily.** The portfolio is valued in lira, so every US
price is multiplied by that same day's USD/TRY rate. This is not cosmetic: the
rate moved from 28.84 to 50.68 over the stored history, so a US fund held
throughout gained about 76% in lira from the currency alone. Booking that as
investment skill would be the single largest error available in this project.

**Known gap at this stage.** No transaction costs, no execution timing, no
portfolio accounting. Those arrive with the algorithm.

---

## Submission 2 — Universe and initial portfolio


### How the universe is narrowed

7,068 funds is not an investable universe; it is a list. Four filters
apply, and all four are recomputed at every decision date from that date's data,
so a fund that had not yet listed is simply absent rather than excluded by hand.

| filter | threshold | why |
|---|---|---|
| History | ≥ 252 trading days | nothing can estimate a trend or a variance from less |
| Liquidity | ADV ≥ 50,000 units | quoted markets only; TEFAS publishes no volume |
| Leverage | excluded | daily-compounding products do not mean over a week what their name implies |
| Access | closed Turkish funds excluded | see below |

#### The access filter matters most

Turkish fund law splits the universe by who may buy. A *serbest fon* is a hedge
fund sold only to qualified investors, and an *özel fon* is created for a named
group. Both publish NAV to TEFAS and both look like ordinary candidates.

Before this filter, **64% of the eligible Turkish universe was serbest and 25%
özel**, and six of the eight funds the strategy wanted to hold were instruments
a student could not buy. Excluding them removes 1,266 funds and leaves a
portfolio that could actually have been executed.

### How the first portfolio is chosen

Rank the survivors, take the top 20, weight by equal risk contribution, cap any
one fund at 10% and either market at 75%. What cannot be placed inside both caps
stays in cash rather than being forced into a position that breaks one.

The ranking is a cross-sectional score: 12-month momentum skipping the most
recent month, **measured in excess of the cash return over the same window**,
penalised by trailing volatility, and gated on the fund trading above its own
200-day average.

The hurdle is the part worth defending. A pure z-score says a fund beat its
peers; it will happily rank a shortlist in which every member lost to cash. With
lira money-market funds returning 47.3% a year, that is not a hypothetical.

### Cash is a real position

Cash is measured, not assumed: an equal-weighted basket of 98.0 TEFAS
money-market funds, which returned **47.3% a year with no losing day**
over the test window. Every result in later submissions is read against that bar.

---

## Submission 3 — Algorithm and historical validation


### The weekly decision, in order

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

### Components written from scratch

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

### Rolling validation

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

### The same algorithm under a second risk-free rate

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

### Is the ranking real?

The signal forecasts an ordering, so the honest test is rank correlation with
what followed, not squared error.

| mean IC | t-statistic | weeks positive | decisions |
|---|---|---|---|
| 0.0504 | **1.27** | 56% | 78.0 |

A mean IC of 0.0504 is the right order of magnitude for cross-sectional
selection. With 78.0 observations the t-statistic is 1.27, which is
**not significant**. The selection may add value; this sample cannot prove it,
and every return figure above should be read with that caveat attached.

### Volatility forecasting, and why the machine learning sits there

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

### Parameter search, and what it demonstrated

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

---

## Submission 4 — Results and interpretation


### What the reconstruction says

79 weekly decisions, ₺1,000,000 starting budget, costs charged, one-day
execution lag.

| | return a year | volatility | max drawdown | turnover | costs |
|---|---|---|---|---|---|
| A0 buy & hold | 31.86% | 12.79% | -7.52% | 0.7 | 0.07% |
| A1 equal weight | 55.17% | 29.86% | -19.35% | 37.6 | 6.09% |
| A2 price only | 59.53% | 27.20% | -17.08% | 43.0 | 6.63% |
| A3 extended | 55.22% | 21.62% | -17.18% | 33.1 | 5.19% |
| **Cash** | **47.3%** | ~1.6% | **0.00%** | 0.00 | 0.00% |

### Three honest readings

**The strategies beat cash, but not by enough to be sure.** A2 and A3 clear the
47.3% bar. They also carry fifteen times the volatility and drawdowns
approaching 20%, and the selection signal behind them has a t-statistic of
1.27. On the evidence available, "the strategy beat cash" and "the strategy
got lucky over 78.0 weeks" are not yet distinguishable.

**Costs are not a rounding error.** A3 paid 5.19% of the portfolio in
transaction costs over the window — more than a quarter of its margin over cash.
The no-trade band is what keeps that number from roughly doubling, and it is the
single change with the largest effect on whether the strategy survives at all.

**The algorithm ends the window mostly in cash.** Its final Turkish portfolio is
money-market funds plus 65% cash. That is not a failure of the rule; it is the
rule working. With a risk-free rate near 47% and a hurdle that measures every
fund against it, most of the universe fails, and the allocator does the arithmetic
rather than staying invested out of habit.

### What I would change

1. **Measure signals in cash units.** The trend gate passes 88% of Turkish funds
   because lira depreciation lifts almost everything above its own average — in
   lira the gate mostly detects the currency, not performance. Dividing prices by
   the cash index before computing momentum, trend and volatility would make the
   whole signal regime-neutral by construction. Designed but not implemented.
2. **A longer validation window.** Every statistical limitation in this report
   traces back to having roughly a hundred weekly observations.
3. **Live execution.** Everything here is reconstruction. The machinery runs
   forward unchanged; it has not yet been run in real time.

### Reproducing this

```bash
python3 retriever/fetch_etfs.py          # US universe
python3 retriever/tefas.py --refresh     # Turkish universe
python3 retriever/build_refs.py          # USD/TRY, BIST 100, S&P 500
python3 portfolio/verify_data.py         # 23 checks on the inputs
python3 portfolio/verify_portfolio.py    # 25 checks on the models
python3 portfolio/run_ga.py              # freeze parameters in-sample
python3 portfolio/run_all.py             # the table above
python3 portfolio/export_web.py          # the dashboard's Algorithm page
```

Both verification suites must pass before any number in this document is quoted.
They exist because every check in them corresponds to a fault that was found
while building this — each one produced plausible, wrong output while it was
unfixed.

### Faults found and corrected

Listed because the rubric asks what changed and why, and because several of them
would have altered the conclusions.

| fault | effect if left |
|---|---|
| TEFAS unit redenominations read as returns | one fund showed +16,948%; an equal-weight portfolio showed +627% |
| TEFAS rejects undocumented `periyod` values | every Turkish fund silently skipped as "no history" |
| Momentum read shared index rows, not each fund's own | the dollar universe evaluated to zero eligible funds |
| ERC fixed point written on the wrong quantity | 98% of the portfolio in a single name |
| Closed funds in the universe | portfolio held instruments nobody could buy |
| Final leg executed on its own decision date | one day of look-ahead at the end of every run |
| Position and market caps applied separately | caps breached; the two can be jointly infeasible |

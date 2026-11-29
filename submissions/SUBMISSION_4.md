<!-- Mert Göker · S025179 · DS588
     Repository: https://github.com/MertGoker/ETF-Terminal
     Dashboard:  https://etf-terminal.vercel.app -->

# Submission 4 — Results and interpretation

**Mert Göker · S025179**

> **On what these weekly allocations are.** The competition had not begun when
> this work was done, so no allocation was submitted in real time. What follows
> is a *walk-forward reconstruction*: the algorithm was written first, its
> parameters frozen on a window that ends before the evaluation period, and then
> run forward one week at a time with each decision seeing only the data that
> existed on that date. It is not an archive of live submissions and is not
> presented as one. The machinery that would produce real weekly allocations is
> the same code, run with the cutoff moved forward.


## What the reconstruction says

79 weekly decisions, ₺1,000,000 starting budget, costs charged, one-day
execution lag.

| | return a year | volatility | max drawdown | turnover | costs |
|---|---|---|---|---|---|
| A0 buy & hold | 31.86% | 12.79% | -7.52% | 0.7 | 0.07% |
| A1 equal weight | 55.17% | 29.86% | -19.35% | 37.6 | 6.09% |
| A2 price only | 59.53% | 27.20% | -17.08% | 43.0 | 6.63% |
| A3 extended | 55.22% | 21.62% | -17.18% | 33.1 | 5.19% |
| **Cash** | **47.3%** | ~1.6% | **0.00%** | 0.00 | 0.00% |

## Three honest readings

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

## What I would change

1. **Measure signals in cash units.** The trend gate passes 88% of Turkish funds
   because lira depreciation lifts almost everything above its own average — in
   lira the gate mostly detects the currency, not performance. Dividing prices by
   the cash index before computing momentum, trend and volatility would make the
   whole signal regime-neutral by construction. Designed but not implemented.
2. **A longer validation window.** Every statistical limitation in this report
   traces back to having roughly a hundred weekly observations.
3. **Live execution.** Everything here is reconstruction. The machinery runs
   forward unchanged; it has not yet been run in real time.

## Reproducing this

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

## Faults found and corrected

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

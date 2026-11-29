<!-- Mert Göker · S025179 · DS588
     Repository: https://github.com/MertGoker/ETF-Terminal
     Dashboard:  https://etf-terminal.vercel.app -->

# Submission 2 — Universe and initial portfolio

**Mert Göker · S025179**

> **On what these weekly allocations are.** The competition had not begun when
> this work was done, so no allocation was submitted in real time. What follows
> is a *walk-forward reconstruction*: the algorithm was written first, its
> parameters frozen on a window that ends before the evaluation period, and then
> run forward one week at a time with each decision seeing only the data that
> existed on that date. It is not an archive of live submissions and is not
> presented as one. The machinery that would produce real weekly allocations is
> the same code, run with the cutoff moved forward.


## How the universe is narrowed

7,068 funds is not an investable universe; it is a list. Four filters
apply, and all four are recomputed at every decision date from that date's data,
so a fund that had not yet listed is simply absent rather than excluded by hand.

| filter | threshold | why |
|---|---|---|
| History | ≥ 252 trading days | nothing can estimate a trend or a variance from less |
| Liquidity | ADV ≥ 50,000 units | quoted markets only; TEFAS publishes no volume |
| Leverage | excluded | daily-compounding products do not mean over a week what their name implies |
| Access | closed Turkish funds excluded | see below |

### The access filter matters most

Turkish fund law splits the universe by who may buy. A *serbest fon* is a hedge
fund sold only to qualified investors, and an *özel fon* is created for a named
group. Both publish NAV to TEFAS and both look like ordinary candidates.

Before this filter, **64% of the eligible Turkish universe was serbest and 25%
özel**, and six of the eight funds the strategy wanted to hold were instruments
a student could not buy. Excluding them removes 1,266 funds and leaves a
portfolio that could actually have been executed.

## How the first portfolio is chosen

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

## Cash is a real position

Cash is measured, not assumed: an equal-weighted basket of 98.0 TEFAS
money-market funds, which returned **47.3% a year with no losing day**
over the test window. Every result in later submissions is read against that bar.

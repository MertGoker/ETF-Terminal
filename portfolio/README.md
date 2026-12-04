# portfolio/

The algorithmic portfolio layer. Everything here reads the data the
retriever wrote and nothing here touches the network.

## Running it

```bash
python3 portfolio/build_panel.py        # build the point-in-time panel
python3 portfolio/verify_data.py        # 25 checks on the inputs
python3 portfolio/verify_portfolio.py   # 41 checks on the models, incl. no look-ahead
python3 portfolio/bench_runtime.py      # measured scaling
python3 portfolio/run_ga.py             # freeze parameters in-sample
python3 portfolio/run_all.py            # the full comparison
python3 portfolio/announce.py --all     # the 77 weekly allocations
python3 portfolio/announce.py --date 2026-11-20   # reproduce one week
```

All parameters are in `config.json`. See `../REPRODUCE.md` for the full sequence.

## Modules

| file | what it owns |
|---|---|
| `data.py` | the point-in-time panel: lira conversion, total-return basis, the `AsOf` view that makes look-ahead structurally awkward |
| `clean.py` | repairs NAV redenominations and bad prints before anything is measured |
| `cash.py` | the cash benchmark, built from real money-market funds in both currencies |
| `signals.py` | the ranking engine — momentum in excess of cash, volatility penalty, trend gate |
| `volatility.py` | EWMA / GARCH(1,1) / GRU volatility forecasts, scored by MSE, MAE and QLIKE |
| `covariance.py` | Ledoit-Wolf shrinkage, constant-correlation and identity targets |
| `regime.py` | two-state Gaussian HMM fitted by Baum-Welch |
| `optimizer.py` | equal risk contribution plus the position and market limits |
| `trading.py` | no-trade bands, turnover and the cost model |
| `backtest.py` | the walk-forward engine, with execution lagged one day |
| `strategies.py` | the A0–A3 ladder |
| `metrics.py` | performance, risk, relative and signal-quality measures |
| `genetic.py` | parameter search, constrained and frozen in-sample |

## Components implemented from scratch

Four, each with its own complexity statement in the module docstring and a
measured timing in `bench_runtime.py`:

1. **Ranking engine** (`signals.py`) — O(n·d) to build, O(n log n) to rank.
2. **Equal risk contribution solver** (`optimizer.py`) — O(k·m²).
3. **Trade sizer with no-trade bands** (`trading.py`) — O(n).
4. **Genetic parameter search** (`genetic.py`) — O(G·P·B).

Ledoit-Wolf shrinkage and the Baum-Welch HMM are also written here rather
than imported; the shrinkage is checked against scikit-learn's
implementation to machine precision in `verify_portfolio.py`.

## Guarantees the checks enforce

- A strategy receives an `AsOf` view and cannot read past its cutoff.
- Orders are priced at the next trading day, never the decision day.
- Prices are total-return and converted at the same day's exchange rate.
- Closed Turkish funds (*serbest*, *özel*) are excluded — a portfolio that
  holds instruments nobody could buy is not a result.
- Position and market limits hold simultaneously; what cannot be placed
  within both stays in cash.

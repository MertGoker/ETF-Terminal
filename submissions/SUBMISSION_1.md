<!-- Mert Göker · S025179 · DS588
     Repository: https://github.com/MertGoker/ETF-Terminal
     Dashboard:  https://etf-terminal.vercel.app -->

# Submission 1 — Project setup

**Mert Göker · S025179**

| | |
|---|---|
| Repository | <https://github.com/MertGoker/ETF-Terminal> |
| Dashboard | <https://etf-terminal.vercel.app> |
| Base currency | Turkish lira |
| Starting budget | ₺1,000,000 |
| Decision frequency | weekly |

## What exists at this point

A data pipeline and a dashboard. No allocation algorithm yet.

The retriever collects two fund universes without an API key: US exchange-traded
funds from Yahoo Finance's public chart endpoint, and Turkish funds from TEFAS,
the official registry. Prices are stored one file per fund and served as static
JSON, so the dashboard needs no server.

| | funds | coverage |
|---|---|---|
| United States | 5,024 | 2023-11-27 → 2026-11-27 |
| Türkiye | 2,044 | 2023-11-27 → 2026-11-27 |

## Data decisions already made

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

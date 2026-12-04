# Change log

Every version, what changed, where, why, and what it did to the results.
The original weekly submissions are kept unedited in `submissions/`; the
archived starting strategy is kept unedited in `archive/v4-2026-11-30/`.

Results quoted are A3 (extended) in the lira regime over the evaluation window
2025-06-01 → 2026-11-27 unless stated otherwise.

---

## v5 — final submission (December 2026)

Configuration `portfolio/config.json` (version `v5`). Final results: A3
+98.42% total, CAGR 59.65%, **+8.96% a year over cash** (cash 46.52%); in
dollars +15.58% a year over cash (cash 3.87%). Model checks: 41 passed.

### Data and accounting

| change | where | why | effect |
|---|---|---|---|
| TEFAS NAV dates read one day early | `portfolio/data.py` (reader adds `gmtoffset`) | Istanbul timestamps were taken as UTC midnight, creating Sunday rows with only Turkish prices | 0 weekend rows; 78 of 78 decisions on Fridays |
| US history refreshed from 2023-11-27 | `retriever/backfill_history.py` | US series started 2024-10-14, so no US fund had a year of history at the first decision | US funds eligible on the first decision: 0 → 1,247 |
| 171 US series had unadjusted splits | rebuilt by the refresh; `portfolio/clean.py` repairs split-shaped moves (leveraged funds exempt); `verify_data.py` checks | merging old captures with new bars mixed adjusted and unadjusted prices (e.g. a +98% day) | no split-shaped moves remain |
| funds below 10% of their running peak excluded | `portfolio/data.py` (`AsOf.eligible`) | some TEFAS NAVs slide toward zero without a single redenomination-sized day | collapsing funds are never selected; judged only on data up to the decision |
| cash hurdle was 0% on the first decision | `portfolio/cash.py` (`cash_index(..., lead=300)`) and every hurdle call site | the cash index started on the first decision date, so there was no window behind it | first-decision qualifiers 1,579 → 109; holdings unchanged (the top 20 always beat cash) |
| cash basket chosen on data before the first decision, then fixed | `portfolio/cash.py` (`basket_keys`) | choosing it on the evaluation window let a fund's *later* behaviour decide whether earlier returns counted as cash; a run cut on 23 Nov 2026 disagreed with the full run | cash 47.39% → 46.52% a year; A3 over cash +8.3% → +9.0%; truncated runs now identical |

### Algorithm

| change | where | why | effect |
|---|---|---|---|
| position cap re-expanded by a final renormalisation | `portfolio/optimizer.py` (`_cap_within`, capped proportional allocation; market room clamped in `target_weights`) | a market with too few names had its capped weights divided back up to the market share | largest A3 position 18.3% → 10% at target (11.9% executed, after drift inside the band) |
| GA search window overlapped the backtest | `portfolio/run_ga.py` (window 2025-01-01 → 2025-05-30); guard in `run_all.frozen_bits` | in-sample tuning judged on months it was tuned on | A4 is out of sample: +2.8% a year over cash vs +9.0% for untuned A3 |
| return-over-cash metric | `portfolio/metrics.py` (`cagrOverCash`) | in lira, nominal CAGR and Calmar make near-cash portfolios look strong | every table reports (1+CAGR)/(1+r_f) − 1 |
| robustness reruns without top contributors | `portfolio/robustness.py`, `run_all.py` | one fund (US:BWET) made 23% of the gain | A3 without it: −21.8% a year vs cash in lira, +2.3% in dollars |
| significance on the backtest window, Newey–West, bootstrap, Stouffer | `portfolio/significance.py` | the earlier test used a different window and a naive t | combined rank IC p = 0.009; quintile spread p = 0.16 |

### Reproducibility (new files)

| file | purpose |
|---|---|
| `portfolio/config.json`, `portfolio/config.py` | every parameter in one place; `verify_portfolio.py` checks it equals the code defaults |
| `portfolio/build_panel.py` | first step of a clean run (builds `_cache/panel.npz` from `web/data/`) |
| `portfolio/announce.py` | writes `announcements/` (77 weekly allocations); `--date` reproduces one week from a panel cut at that week's fill day |
| `portfolio/archive_compare.py` | archived v4 code vs current code on identical data |
| `portfolio/bench_components.py` | runtime of each component against its own input size |
| `verify_portfolio.py` — "no information from after a decision" | cuts the panel at 16 Mar 2026 and requires all 41 earlier decisions to match the full run exactly |
| `requirements.txt`, `reproduce.sh`, `REPRODUCE.md` | pinned environment and one-command rerun |
| `archive/v4-2026-11-30/` | the archived starting strategy and its reproduced output |
| `report/` | figure and report builders and the final PDF |

Not repeated after the last two cash corrections: the genetic search
(`run_ga.py`, ~1.5 h). Its frozen parameters (searched 2025-01-01 → 2025-05-30,
frozen 2026-12-01) are used for A4 only.

---

## v4 — 30 November 2026 (git `9f7eecb5`) — archived starting strategy

The algorithm and the walk-forward engine: A0–A4 ladder, ranking engine,
Ledoit–Wolf shrinkage, two-state HMM, ERC, no-trade bands, genetic search,
volatility models, verification suites (23 data + 25 model checks), dashboard
Algorithm page, Submissions 3 and 4.

Reported then: 79 weekly decisions, A3 55.22% a year against cash 47.29%.
Reproduced exactly from this commit with the current environment — see
`archive/v4-2026-11-30/results_reproduced_on_original_data.json`.

## 13 November 2026 (git `8c5fdfd5`)

Returns from the adjusted close instead of the raw price (distributions were
missing: a covered-call fund showed −1.3% against +27.7% total return);
partial final sessions dropped; eight delisted funds removed.

## 12 November 2026 (git `1e892f72`)

`RETRIEVAL.md`: how to run the fetchers, what each source gives, file
contracts, browser fallback.

## v3 — 18 October 2026 (git `7a3bc39f`)

Dashboard renewal (Home, ETFs, My Portfolio, System pages); data sync and
health-check buttons.

## v2 — 12 October 2026 (git `29c5f23d`, `9b995c2c`)

Two years of history; theme layer (129 US, 23 Turkish themes); fixes to theme
matching; TEFAS reporting breaks detected and flagged.

## v1 — 11 October 2026 (git `8ebfc8b0`)

Project start: retrievers for Yahoo Finance and TEFAS, static dashboard,
Vercel deployment. Submission 1.

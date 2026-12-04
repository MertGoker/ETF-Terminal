# Reproducing the results

Everything in the final report (`report/DS588_Final_Report_Mert_Goker_S025179.pdf`)
is rebuilt from the price files stored in this repository. No API key and no
network access are needed.

- Repository: https://github.com/MertGoker/ETF-Terminal
- Dashboard: https://etf-terminal.vercel.app

## 1. Environment

Python 3.11 (tested on 3.11.4, macOS arm64).

```bash
git clone https://github.com/MertGoker/ETF-Terminal.git
cd ETF-Terminal
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## 2. Data

The dataset is in `web/data/` (one JSON file per fund, about 220 MB):
5,020 US ETFs from Yahoo Finance's public chart endpoint and 2,044 Turkish
funds from TEFAS, 2023-11-27 → 2026-11-27, plus USD/TRY, BIST 100 and the
S&P 500 in `web/data/ref/`. To download it again from the original sources,
follow `RETRIEVAL.md`.

## 3. Everything, in order

```bash
./reproduce.sh --skip-ga     # ~10 minutes; uses the frozen GA parameters
./reproduce.sh               # also reruns the genetic search (~1.5 hours more)
```

Steps: build the panel → 25 data checks → 41 model checks (including the
no-look-ahead truncation test) → runtime benchmarks → (genetic search) →
strategy comparison → significance tests → component benchmarks → weekly
allocations → archived-vs-evolving comparison → dashboard export → report
figures. The script stops at the first failure.

## 4. One historical benchmark comparison

```bash
python3 portfolio/build_panel.py
python3 portfolio/run_all.py
```

Prints A0 (equal-weight buy & hold) and A1 (equal-weight, weekly) — the two
required benchmarks — next to A2 (price only), A3 (extended), A4 (GA-tuned),
cash, BIST 100 and the S&P 500, in lira and in dollars. Expected, lira regime:

| | total | CAGR | over cash / yr |
|---|---|---|---|
| A0 buy & hold | 27.19% | 17.85% | −19.57% |
| A1 equal weight | 89.61% | 54.78% | +5.64% |
| A2 price only | 94.22% | 57.34% | +7.38% |
| A3 extended | 98.42% | 59.65% | +8.96% |
| A4 GA-tuned | 82.24% | 50.64% | +2.82% |
| Cash | 76.45% | 46.52% | 0 |

## 5. One weekly allocation, from the data available that week

```bash
python3 portfolio/announce.py --date 2026-11-20
```

Cuts the panel at that week's fill day (2026-11-23) so no later price exists,
reruns the walk-forward from the first decision with `portfolio/config.json`,
prints the regime reading, hurdle, the twenty targets, orders and the book
after the fill, and compares it with `announcements/2026-11-20.json`. It ends
with `MATCH`. Any decision date in `announcements/` can be given.

## 6. The archived version

`archive/README.md` explains how to run the archived starting strategy
(git `9f7eecb5`) on its own original data, and `portfolio/archive_compare.py`
runs it against the current code on identical data.

## 7. The report

```bash
python3 report/build_figures.py
npm install --prefix report katex@0.16.11
python3 report/build_report.py        # needs Google Chrome for HTML → PDF
```

Every number in the report text is read from the pipeline outputs at build
time.

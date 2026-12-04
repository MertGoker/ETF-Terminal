#!/usr/bin/env python3
"""
Weekly allocations: write them all, or reproduce one from the data that
existed that week.

The announced strategy is A3 (extended) in the lira regime, run with the
parameters in portfolio/config.json. Every Friday decision produces one
announcement: the regime reading, the cash hurdle, the twenty targeted funds
with their scores, the book held going in, the orders sent after the 2%
no-trade band, and the book after the Monday fill.

    python3 portfolio/announce.py --all
        writes announcements/<decision date>.json for every week, plus
        announcements/weekly_allocations.csv and announcements/README.md

    python3 portfolio/announce.py --date 2026-11-20
        cuts the panel at that week's fill day (nothing later exists), reruns
        the walk-forward from the first decision up to that week, prints the
        announcement and checks it against announcements/2026-11-20.json

The second form is the reproducibility test: if any later data had leaked
into a decision, the truncated rerun would disagree with the stored file.
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import sys
import warnings

warnings.filterwarnings("ignore")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from portfolio.backtest import run_backtest  # noqa: E402
from portfolio.cash import HURDLE_LEAD, cash_daily_returns, cash_index  # noqa: E402
from portfolio.config import CONFIG  # noqa: E402
from portfolio.data import PriceBook  # noqa: E402
from portfolio.strategies import Extended  # noqa: E402
from portfolio.trading import plan_trades  # noqa: E402

OUT_DIR = os.path.join(ROOT, "announcements")
EPS = 1e-12


def code_digest() -> str:
    """SHA-256 over the portfolio package source, so an announcement names
    the exact code that produced it independently of git state."""
    h = hashlib.sha256()
    for p in sorted(glob.glob(os.path.join(ROOT, "portfolio", "*.py"))):
        h.update(os.path.basename(p).encode())
        with open(p, "rb") as fh:
            h.update(fh.read())
    return h.hexdigest()[:12]


class Recorder:
    """Wraps a strategy and keeps what it saw and decided at each date."""

    def __init__(self, inner):
        self.inner = inner
        self.name = inner.name
        self.log: dict[str, dict] = {}

    def decide(self, view, held, meta):
        target = self.inner.decide(view, held, meta)
        ranked = self.inner.ranked(view).dropna(subset=["score"])
        self.log[str(view.cutoff.date())] = {
            "held": held.copy(), "target": target.copy(),
            "ranked": ranked.head(CONFIG.weights.n_hold * 2),
            "cleared": int(len(ranked)),
            "eligible": len(self.inner.eligible(view)),
            "note": dict(self.inner.last_note())}
        return target

    def explain(self):
        return self.inner.explain()

    def last_note(self):
        return self.inner.last_note()


def truncate(book: PriceBook, last) -> PriceBook:
    """The panel as it stood on `last`: every row after it removed."""
    last = pd.Timestamp(last)
    return PriceBook(book.prices.loc[:last], book.volumes.loc[:last],
                     book.fx.loc[:last], book.meta,
                     {k: v.loc[:last] for k, v in book.ref.items()})


def run(book: PriceBook, end):
    hidx = cash_index(book, CONFIG.start, end, budget=1.0, market="TR", lead=HURDLE_LEAD)
    cret = cash_daily_returns(book, CONFIG.start, end, market="TR")
    st = Extended(universe=CONFIG.universe(("US", "TR")), signal=CONFIG.signal,
                  weights=CONFIG.weights, cash_index=hidx,
                  min_exposure=CONFIG.min_exposure)
    rec = Recorder(st)
    res = run_backtest(book, rec, CONFIG.start, end, costs=CONFIG.costs,
                       trade_params=CONFIG.trade, budget=CONFIG.budget,
                       execution_lag=CONFIG.execution_lag, cash_returns=cret)
    return rec, res


def announcement(book, rec, res, decision: dict) -> dict:
    d = decision["decisionDate"]
    log = rec.log[d]
    held, target = log["held"], log["target"]
    plan = plan_trades(target, held, book.meta, CONFIG.costs, CONFIG.trade)
    meta = book.meta

    def nm(k):
        return str(meta.at[k, "name"])[:70] if k in meta.index else k

    def mk(k):
        return str(meta.at[k, "market"]) if k in meta.index else "?"

    rk = log["ranked"]
    targets = []
    for k, w in target[target > EPS].sort_values(ascending=False).items():
        row = rk.loc[k] if k in rk.index else None
        gap = float(plan.target.get(k, 0) - plan.held.get(k, 0))
        targets.append({
            "fund": k, "name": nm(k), "market": mk(k),
            "rank": int(row["rank"]) if row is not None else None,
            "score": round(float(row["score"]), 4) if row is not None else None,
            "momentum12_1": round(float(row["momentum"]), 4) if row is not None else None,
            "excessOverCash": round(float(row["excess"]), 4) if row is not None else None,
            "volatility": round(float(row["volatility"]), 4) if row is not None else None,
            "target": round(float(w), 6),
            "heldBefore": round(float(plan.held.get(k, 0)), 6),
            "order": round(float(plan.orders.get(k, 0)), 6),
            "after": round(float(plan.post.get(k, 0)), 6),
            "action": ("BUY" if plan.orders.get(k, 0) > EPS and plan.held.get(k, 0) <= EPS
                       else "ADD" if plan.orders.get(k, 0) > EPS
                       else "TRIM" if plan.orders.get(k, 0) < -EPS
                       else "HOLD (inside band)" if plan.held.get(k, 0) > EPS
                       else "NOT SENT (target under band)" if abs(gap) <= CONFIG.trade.band
                       else "—")})
    exits = [{"fund": k, "name": nm(k), "market": mk(k),
              "heldBefore": round(float(plan.held[k]), 6),
              "order": round(float(plan.orders[k]), 6), "action": "SELL (left the top 20)"}
             for k in plan.held.index
             if plan.held[k] > EPS and plan.target.get(k, 0) <= EPS]
    post = plan.post[plan.post > EPS]
    by_market = {m: round(float(post[[k for k in post.index if mk(k) == m]].sum()), 6)
                 for m in ("TR", "US")}
    note = {k: v for k, v in log["note"].items()
            if isinstance(v, (int, float, str)) and k not in ("picked",)}
    return {
        "strategy": "A3 extended (lira)",
        "decisionDate": d,
        "executionDate": decision["executionDate"],
        "configVersion": CONFIG.version, "configSha256": CONFIG.digest,
        "codeSha256": code_digest(),
        "dataCutoffForDecision": d,
        "regime": {k: note.get(k) for k in ("pTurbulent", "state", "exposure",
                                            "stayCalm", "stayTurbulent")},
        "cashHurdle12m": note.get("rfWindow"),
        "eligibleFunds": log["eligible"],
        "clearedHurdleAndTrend": log["cleared"],
        "shrinkageIntensity": note.get("shrinkage"),
        "targets": targets,
        "exits": exits,
        "summary": {
            "positionsAfter": int(len(post)),
            "investedAfter": round(float(post.sum()), 6),
            "cashAfter": round(1.0 - float(post.sum()), 6),
            "byMarketAfter": by_market,
            "turnover": round(plan.turnover, 6),
            "cost": round(plan.cost, 6),
            "tradesSent": int((plan.orders.abs() > EPS).sum()),
            "skippedInsideBand": plan.skipped,
            "periodReturnBeforeFill": decision["periodReturn"],
            "equityAfterFill": decision["equity"]},
    }


def write_all():
    book = PriceBook.load()
    rec, res = run(book, CONFIG.end)
    os.makedirs(OUT_DIR, exist_ok=True)
    for old in glob.glob(os.path.join(OUT_DIR, "*.json")):
        os.remove(old)
    rows, index = [], []
    for dec in res.decisions:
        if dec["decisionDate"] not in rec.log:
            continue                                 # the closing mark, no decision
        a = announcement(book, rec, res, dec)
        with open(os.path.join(OUT_DIR, f"{a['decisionDate']}.json"), "w",
                  encoding="utf-8") as fh:
            json.dump(a, fh, indent=1, ensure_ascii=False)
        for t in a["targets"] + a["exits"]:
            rows.append({"decisionDate": a["decisionDate"],
                         "executionDate": a["executionDate"], **{
                             k: t.get(k) for k in ("fund", "market", "rank", "target",
                                                   "heldBefore", "order", "after", "action")}})
        s, r = a["summary"], a["regime"]
        index.append((a["decisionDate"], a["executionDate"], r["pTurbulent"], r["exposure"],
                      a["cashHurdle12m"], a["clearedHurdleAndTrend"], len(a["targets"]),
                      s["tradesSent"], s["positionsAfter"], s["investedAfter"],
                      s["turnover"], s["cost"], s["equityAfterFill"]))
    pd.DataFrame(rows).to_csv(os.path.join(OUT_DIR, "weekly_allocations.csv"), index=False)

    lines = ["# Weekly allocations — A3 extended, lira, ₺1,000,000",
             "",
             "One file per Friday decision, generated by `python3 portfolio/announce.py --all` "
             f"from config `{CONFIG.version}` (sha256 `{CONFIG.digest}`), code sha256 "
             f"`{code_digest()}`. Orders are filled at the next trading day's close.",
             "",
             "Reproduce any week from only the data that existed that week:",
             "",
             "```bash", "python3 portfolio/announce.py --date 2026-11-20", "```",
             "",
             "| decision | fill | P(turb) | exposure | cash hurdle (12-1) | cleared | targets | "
             "trades | held | invested | turnover | cost | equity (₺) |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for (d, e, p, x, h, c, nt, tr, ph, inv, to, co, eq) in index:
        lines.append(f"| [{d}]({d}.json) | {e} | {p:.3f} | {x:.1%} | {h:.1%} | {c} | {nt} | "
                     f"{tr} | {ph} | {inv:.1%} | {to:.1%} | {co:.3%} | {eq:,.0f} |")
    final = res.decisions[-1]
    lines += ["", f"Closing mark {final['executionDate']}: ₺{final['equity']:,.0f}."]
    with open(os.path.join(OUT_DIR, "README.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print(f"-> {len(index)} announcements in {OUT_DIR}")


def reproduce(date: str):
    full = PriceBook.load()
    d = pd.Timestamp(date).tz_localize("UTC")
    days = full.prices.index
    if d not in days:
        raise SystemExit(f"{date} is not a trading day in the panel")
    exec_d = days[days.searchsorted(d) + CONFIG.execution_lag]
    book = truncate(full, exec_d)
    print(f"-> panel cut at {exec_d.date()} (the fill day): "
          f"{len(book.prices):,} rows, nothing after it exists in this run")
    rec, res = run(book, str(exec_d.date()))
    dec = next((x for x in res.decisions if x["decisionDate"] == date), None)
    if dec is None or date not in rec.log:
        raise SystemExit(f"{date} is not a decision date "
                         f"(decisions fall on the last trading day on or before Friday)")
    a = announcement(book, rec, res, dec)

    r = a["regime"]
    print(f"\n=== announcement for Friday {date}, filled {a['executionDate']} ===")
    print(f"config {a['configVersion']} ({a['configSha256']}), code {a['codeSha256']}")
    print(f"regime: P(turbulent) {r['pTurbulent']:.4f} -> exposure {r['exposure']:.2%}")
    print(f"cash hurdle over the 12-1 window: {a['cashHurdle12m']:.2%}; "
          f"{a['eligibleFunds']} eligible, {a['clearedHurdleAndTrend']} cleared hurdle and trend")
    print(f"\n  {'fund':<10}{'rank':>5}{'excess':>10}{'σ':>8}{'target':>9}{'held':>9}"
          f"{'order':>9}{'after':>9}  action")
    for t in a["targets"]:
        print(f"  {t['fund']:<10}{t['rank'] or '':>5}{t['excessOverCash']:>+10.1%}"
              f"{t['volatility']:>8.3f}{t['target']:>9.2%}{t['heldBefore']:>9.2%}"
              f"{t['order']:>+9.2%}{t['after']:>9.2%}  {t['action']}")
    for t in a["exits"]:
        print(f"  {t['fund']:<10}{'':>5}{'':>10}{'':>8}{0:>9.2%}{t['heldBefore']:>9.2%}"
              f"{t['order']:>+9.2%}{0:>9.2%}  {t['action']}")
    s = a["summary"]
    print(f"\n  after the fill: {s['positionsAfter']} positions, invested {s['investedAfter']:.2%}, "
          f"cash {s['cashAfter']:.2%}  (TR {s['byMarketAfter']['TR']:.2%}, "
          f"US {s['byMarketAfter']['US']:.2%})")
    print(f"  turnover {s['turnover']:.2%}, cost {s['cost']:.4%}, "
          f"portfolio value ₺{s['equityAfterFill']:,.0f}")

    stored = os.path.join(OUT_DIR, f"{date}.json")
    if not os.path.exists(stored):
        print(f"\n(no stored announcement at {stored} to compare with)")
        return
    with open(stored, encoding="utf-8") as fh:
        ref = json.load(fh)

    def weights(x):
        return {t["fund"]: (t["target"], t["after"]) for t in x["targets"]}
    a_w, r_w = weights(a), weights(ref)
    same_names = set(a_w) == set(r_w)
    gap = max((abs(a_w[k][i] - r_w[k][i]) for k in a_w if k in r_w for i in (0, 1)),
              default=0.0)
    eq_gap = abs(s["equityAfterFill"] - ref["summary"]["equityAfterFill"])
    ok = same_names and gap < 1e-6 and eq_gap < 1.0
    print(f"\n-> compared with {os.path.relpath(stored, ROOT)}: "
          f"same funds {same_names}, max weight difference {gap:.2e}, "
          f"equity difference ₺{eq_gap:,.2f}  =>  {'MATCH' if ok else 'MISMATCH'}")
    if ref.get("codeSha256") != a["codeSha256"] or ref.get("configSha256") != a["configSha256"]:
        print("   note: the stored file was written by a different code or config version")
    sys.exit(0 if ok else 1)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--all", action="store_true", help="write every weekly announcement")
    g.add_argument("--date", help="reproduce one decision date (YYYY-MM-DD, a Friday)")
    args = ap.parse_args()
    if args.all:
        write_all()
    else:
        reproduce(args.date)


if __name__ == "__main__":
    main()

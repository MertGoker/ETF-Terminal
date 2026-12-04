#!/usr/bin/env python3
"""
Assemble the final report as HTML, render its formulas, and print it to PDF.

Every number in the text is read from the pipeline's outputs at build time
(results.json, significance.json, algo.json, announcements/, archive and
runtime caches), so the report cannot disagree with the code that produced
it. Run after ./reproduce.sh.

    npm install katex@0.16.11            # once, for the formula renderer
    python3 report/build_report.py       # -> report/DS588_Final_Report_Mert_Goker_S025179.pdf
"""
from __future__ import annotations

import glob
import json
import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REP = os.path.join(ROOT, "report")
sys.path.insert(0, ROOT)
from portfolio.config import CONFIG  # noqa: E402

PDF = os.path.join(REP, "DS588_Final_Report_Mert_Goker_S025179.pdf")
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


def J(*p):
    with open(os.path.join(ROOT, *p), encoding="utf-8") as fh:
        return json.load(fh)


RES = J("portfolio", "_cache", "results.json")["regimes"]
ALGO = J("web", "data", "algo.json")
SIG = J("portfolio", "_cache", "significance.json")
RTC = J("portfolio", "_cache", "runtime_components.json")["components"]
ARC = J("portfolio", "_cache", "archive_compare.json")
FROZ = J("portfolio", "_cache", "frozen_params.json")
ANN = [J("announcements", os.path.basename(p))
       for p in sorted(glob.glob(os.path.join(ROOT, "announcements", "2*.json")))]
ARCH_ORIG = J("archive", "v4-2026-11-30", "results_reproduced_on_original_data.json")["regimes"]


def pct(x, d=1, sign=False):
    return (f"{x*100:+.{d}f}%" if sign else f"{x*100:.{d}f}%").replace("-", "−")


def num(x, d=2, sign=False):
    return (f"{x:+.{d}f}" if sign else f"{x:.{d}f}").replace("-", "−")


def oc(cagr, rf):
    return (1 + cagr) / (1 + rf) - 1


# -------------------------------------------------------------------------- numbers
T, U = RES["TRY"], RES["USD"]
rfT, rfU = T["_cashAnnual"], U["_cashAnnual"]
robT, robU = T["_robustness"]["A3"]["withoutTop1"], U["_robustness"]["A3"]["withoutTop1"]
top = robT["excluded"][0]
first, last = ANN[0], ANN[-1]
avg_tr = sum(a["summary"]["byMarketAfter"]["TR"] for a in ANN) / len(ANN)
avg_us = sum(a["summary"]["byMarketAfter"]["US"] for a in ANN) / len(ANN)
avg_pos = sum(a["summary"]["positionsAfter"] for a in ANN) / len(ANN)
turb_weeks = sum(1 for a in ANN if (a["regime"]["pTurbulent"] or 0) > 0.5)
_u = {u["label"]: {r["metric"]: r for r in u["results"]} for u in SIG["universes"]}
sigU = {("Türkiye only" if "rkiye" in k else "US only"): v for k, v in _u.items()}
comb = SIG["combined"]
icT = sigU["Türkiye only"]["rank IC"]
icU = sigU["US only"]["rank IC"]
spT = sigU["Türkiye only"]["top−bottom quintile"]
spU = sigU["US only"]["top−bottom quintile"]
gv = {(r["regime"], r["window"], r["params"]): r for r in ALGO["gaValidation"]["rows"]}
panel = ALGO["panel"]
cashT, cashU = ALGO["regimes"]["TRY"]["cash"], ALGO["regimes"]["USD"]["cash"]
bench = {k: v["totalReturn"] for k, v in ALGO["regimes"]["TRY"]["benchmarks"].items()}
A = ARC["archived"]
E = ARC["evolving"]
first_bought = first["summary"]["positionsAfter"]
first_notsent = sum(1 for t in first["targets"] if t["action"].startswith("NOT SENT"))
last_notsent = sum(1 for t in last["targets"] if t["action"].startswith("NOT SENT"))
vol_models = {m["model"]: m for m in ALGO["volatility"]["models"]}
ERC = RTC["erc solver"]

V = {
    "funds": f"{panel['funds']:,}", "fundsUS": f"{panel['markets']['US']:,}",
    "fundsTR": f"{panel['markets']['TR']:,}", "days": f"{panel['days']:,}",
    "pfrom": panel["from"], "pto": panel["to"],
    "rfT": pct(rfT), "rfU": pct(rfU), "cashTfunds": int(cashT["funds"]),
    "cashUfunds": int(cashU["funds"]), "cashTvol": pct(cashT["volatility"], 2),
    "cashTtot": pct(ALGO["regimes"]["TRY"]["strategies"]["CASH"].get("totalReturn",
                    (1 + rfT) ** 1.49 - 1)),
    "weeks": len(ANN),
    "a3T": pct(T["A3"]["cagr"]), "a3Toc": pct(T["A3"]["cagrOverCash"], 1, True),
    "a3Ttot": pct(T["A3"]["totalReturn"]), "a3U": pct(U["A3"]["cagr"]),
    "a3Uoc": pct(U["A3"]["cagrOverCash"], 1, True), "a3Utot": pct(U["A3"]["totalReturn"]),
    "a2Toc": pct(T["A2"]["cagrOverCash"], 1, True), "a2Uoc": pct(U["A2"]["cagrOverCash"], 1, True),
    "a1Toc": pct(T["A1"]["cagrOverCash"], 1, True), "a1Uoc": pct(U["A1"]["cagrOverCash"], 1, True),
    "a0Toc": pct(T["A0"]["cagrOverCash"], 1, True), "a0Uoc": pct(U["A0"]["cagrOverCash"], 1, True),
    "a4Toc": pct(T["A4"]["cagrOverCash"], 1, True) if "A4" in T else "n/a",
    "a4Uoc": pct(U["A4"]["cagrOverCash"], 1, True) if "A4" in U else "n/a",
    "a3Tsh": num(T["A3"]["sharpe"]), "a2Tsh": num(T["A2"]["sharpe"]),
    "a3Ush": num(U["A3"]["sharpe"]), "a2Ush": num(U["A2"]["sharpe"]),
    "a3Tdd": pct(T["A3"]["maxDrawdown"]), "a2Tdd": pct(T["A2"]["maxDrawdown"]),
    "a3Udd": pct(U["A3"]["maxDrawdown"]), "a2Udd": pct(U["A2"]["maxDrawdown"]),
    "a1Udd": pct(U["A1"]["maxDrawdown"]), "a1Tdd": pct(T["A1"]["maxDrawdown"]),
    "a3Tcost": pct(T["A3"]["costTotal"], 2), "a3Tturn": num(T["A3"]["turnoverTotal"], 1),
    "a2Tcost": pct(T["A2"]["costTotal"], 2),
    "xu100": pct(bench.get("XU100", float("nan"))), "gspc": pct(bench.get("GSPC", float("nan"))),
    "topName": top["name"], "topKey": top["key"], "topShare": pct(top["shareOfProfit"], 0),
    "robT": pct(robT["cagrOverCash"], 1, True), "robU": pct(robU["cagrOverCash"], 1, True),
    "robTtot": pct(robT["totalReturn"]),
    "icT": num(icT["mean"], 3), "icTt": num(icT["tNeweyWest"]), "icU": num(icU["mean"], 3),
    "icUt": num(icU["tNeweyWest"]), "icZ": num(comb["rank IC"]["stouffferZ"]),
    "icP": f"{comb['rank IC']['pOneSided']:.3f}",
    "spT": pct(spT["mean"], 2, True), "spU": pct(spU["mean"], 2, True),
    "spZ": num(comb["top−bottom quintile"]["stouffferZ"]),
    "spP": f"{comb['top−bottom quintile']['pOneSided']:.2f}",
    "f_elig": f"{first['eligibleFunds']:,}", "f_clear": first["clearedHurdleAndTrend"],
    "f_hurdle": pct(first["cashHurdle12m"]), "f_bought": first_bought,
    "f_notsent": first_notsent, "f_inv": pct(first["summary"]["investedAfter"]),
    "l_elig": f"{last['eligibleFunds']:,}", "l_clear": last["clearedHurdleAndTrend"],
    "l_hurdle": pct(last["cashHurdle12m"]), "l_pos": last["summary"]["positionsAfter"],
    "l_inv": pct(last["summary"]["investedAfter"]), "l_cash": pct(last["summary"]["cashAfter"]),
    "l_tr": pct(last["summary"]["byMarketAfter"]["TR"]),
    "l_us": pct(last["summary"]["byMarketAfter"]["US"]), "l_notsent": last_notsent,
    "l_p": num(last["regime"]["pTurbulent"], 4), "l_eq": f"{last['summary']['equityAfterFill']:,.0f}",
    "avg_tr": pct(avg_tr), "avg_us": pct(avg_us), "avg_cash": pct(1 - avg_tr - avg_us),
    "avg_pos": f"{avg_pos:.1f}", "turb_weeks": turb_weeks,
    "ga_eval": FROZ["evaluations"], "ga_min": f"{FROZ['seconds']/60:.0f}",
    "ga_fit": num(FROZ["winner"]["fitness"], 3), "ga_base": num(FROZ["baseline"]["fitness"], 3),
    "ga_space": f"{FROZ['spaceSize']:,}",
    "rt_rank": num(RTC["ranking engine"]["exponent"]), "rt_lw": num(RTC["ledoit-wolf"]["exponent"]),
    "rt_erc": num(RTC["erc iteration (synthetic)"]["exponent"]),
    "rt_trade": num(RTC["trade sizer"]["exponent"]), "rt_hmm": num(RTC["baum-welch hmm"]["exponent"]),
    "erc_k": f"{min(ERC['iterations'][:5])}–{max(ERC['iterations'][:5])}",
    "erc20": f"{ERC['seconds'][1]*1e3:.2f}",
    "cfg": CONFIG.digest, "ver": CONFIG.version,
    "arcT": pct(A["TRY"]["strategies"]["A3"]["cagr"]), "evoT": pct(E["TRY"]["strategies"]["A3"]["cagr"]),
    "arcW": pct(A["TRY"]["maxWeightA3"]), "evoW": pct(E["TRY"]["maxWeightA3"]),
    "arcM": pct(A["TRY"]["maxMarketA3"]), "evoM": pct(E["TRY"]["maxMarketA3"]),
    "orig_a3": pct(ARCH_ORIG["TRY"]["A3"]["cagr"], 2), "orig_rf": pct(ARCH_ORIG["TRY"]["CASH"]["cagr"], 2),
    "vol_ewma": num(vol_models["ewma"]["qlike"], 3), "vol_garch": num(vol_models["garch"]["qlike"], 3),
    "vol_gru": num(vol_models["gru"]["qlike"], 3),
}


# -------------------------------------------------------------------------- tables
def results_table(R, rf, label):
    keys = [k for k in ("A0", "A1", "A2", "A3", "A4") if k in R]
    names = {"A0": "A0 buy &amp; hold", "A1": "A1 equal weight", "A2": "A2 price only",
             "A3": "A3 extended", "A4": "A4 GA-tuned"}
    rows = []
    for k in keys:
        r = R[k]
        cls = ' class="hl"' if k == "A3" else ""
        rows.append(f"<tr{cls}><td>{names[k]}</td><td>{pct(r['totalReturn'])}</td><td>{pct(r['cagr'])}</td>"
                    f"<td><b>{pct(r['cagrOverCash'], 1, True)}</b></td><td>{pct(r['volatility'])}</td>"
                    f"<td>{num(r['sharpe'])}</td><td>{pct(r['maxDrawdown'])}</td>"
                    f"<td>{num(r['turnoverTotal'], 1)}</td><td>{pct(r['costTotal'], 2)}</td></tr>")
    c = R["CASH"]
    rows.append(f"<tr class='cash'><td>Cash</td><td>{pct(c['totalReturn'])}</td><td>{pct(c['cagr'])}</td>"
                f"<td>0.0%</td><td>{pct(c['volatility'], 2)}</td><td>—</td><td>0.0%</td><td>0</td><td>0</td></tr>")
    return (f"<table class='num'><caption>{label}</caption><thead><tr><th>strategy</th><th>total</th>"
            "<th>CAGR</th><th>over cash /yr</th><th>vol.</th><th>Sharpe</th><th>max DD</th>"
            "<th>turnover</th><th>costs</th></tr></thead><tbody>" + "".join(rows) + "</tbody></table>")


def alloc_table(a, n=None):
    rows = []
    for t in a["targets"][: n or len(a["targets"])]:
        rows.append(f"<tr><td>{t['fund']}</td><td class='l'>{t['name'][:34]}</td><td>{t['rank'] or ''}</td>"
                    f"<td>{pct(t['excessOverCash'], 1, True) if t['excessOverCash'] is not None else ''}</td>"
                    f"<td>{num(t['volatility'], 3) if t['volatility'] is not None else ''}</td>"
                    f"<td>{pct(t['target'], 2)}</td><td>{pct(t['heldBefore'], 2)}</td>"
                    f"<td>{pct(t['after'], 2)}</td><td class='l'>{t['action']}</td></tr>")
    for t in a["exits"]:
        rows.append(f"<tr><td>{t['fund']}</td><td class='l'>{t['name'][:34]}</td><td></td><td></td><td></td>"
                    f"<td>0.00%</td><td>{pct(t['heldBefore'], 2)}</td><td>0.00%</td>"
                    f"<td class='l'>{t['action']}</td></tr>")
    return ("<table class='num small'><thead><tr><th>fund</th><th class='l'>name</th><th>rank</th>"
            "<th>excess</th><th>σ</th><th>target</th><th>held</th><th>after</th><th class='l'>action</th>"
            "</tr></thead><tbody>" + "".join(rows) + "</tbody></table>")


def archive_table():
    rows = []
    for reg in ("TRY", "USD"):
        a, e = A[reg], E[reg]
        for k in ("A0", "A1", "A2", "A3"):
            ca, ce = a["strategies"][k]["cagr"], e["strategies"][k]["cagr"]
            cls = ' class="hl"' if k == "A3" else ""
            rows.append(f"<tr{cls}><td>{reg}</td><td>{k}</td><td>{pct(ca)}</td><td>{pct(oc(ca, a['cash']), 1, True)}</td>"
                        f"<td>{pct(a['strategies'][k]['maxDrawdown'])}</td><td>{pct(ce)}</td>"
                        f"<td>{pct(oc(ce, e['cash']), 1, True)}</td><td>{pct(e['strategies'][k]['maxDrawdown'])}</td></tr>")
    return ("<table class='num'><thead><tr><th>regime</th><th></th><th>v4 CAGR</th><th>v4 over cash</th>"
            "<th>v4 max DD</th><th>v5 CAGR</th><th>v5 over cash</th><th>v5 max DD</th></tr></thead><tbody>"
            + "".join(rows) + "</tbody></table>")


def significance_table():
    rows = []
    for lab in ("Türkiye only", "US only"):
        for met in ("rank IC", "top−bottom quintile"):
            r = sigU[lab][met]
            v = num(r["mean"], 3) if met == "rank IC" else pct(r["mean"], 2, True)
            ci = (f"[{num(r['ci95'][0], 3)}, {num(r['ci95'][1], 3)}]" if met == "rank IC"
                  else f"[{pct(r['ci95'][0], 2, True)}, {pct(r['ci95'][1], 2, True)}]")
            rows.append(f"<tr><td class='l'>{lab}</td><td class='l'>{met}</td><td>{r['n']}</td><td>{v}</td>"
                        f"<td>{num(r['tNaive'])}</td><td>{num(r['tNeweyWest'])}</td><td>{ci}</td>"
                        f"<td>{pct(r['positiveShare'], 0)}</td></tr>")
    for met in ("rank IC", "top−bottom quintile"):
        c = comb[met]
        rows.append(f"<tr class='hl'><td class='l'>combined (Stouffer)</td><td class='l'>{met}</td><td></td><td></td>"
                    f"<td></td><td>z = {num(c['stouffferZ'])}</td><td>one-sided p = {c['pOneSided']:.3f}</td><td></td></tr>")
    return ("<table class='num'><thead><tr><th class='l'>universe</th><th class='l'>statistic</th><th>weeks</th>"
            "<th>mean</th><th>t naive</th><th>t Newey-West</th><th>95% bootstrap CI</th><th>weeks &gt; 0</th>"
            "</tr></thead><tbody>" + "".join(rows) + "</tbody></table>")


def ga_table():
    rows = []
    for reg in ("TRY", "USD"):
        for win in ("in-sample", "out-of-sample"):
            for par in ("defaults", "search"):
                r = gv.get((reg, win, par))
                if not r:
                    continue
                rows.append(f"<tr><td>{reg}</td><td class='l'>{win}</td><td class='l'>"
                            f"{'hand-chosen defaults' if par == 'defaults' else 'GA winner'}</td>"
                            f"<td>{pct(r['cagr'])}</td><td>{pct(r['cagrOverCash'], 1, True)}</td>"
                            f"<td>{num(r['sharpe'])}</td><td>{pct(r['maxDrawdown'])}</td><td>{num(r['turnover'], 1)}</td></tr>")
    return ("<table class='num'><thead><tr><th>regime</th><th class='l'>window</th><th class='l'>parameters</th>"
            "<th>CAGR</th><th>over cash</th><th>Sharpe</th><th>max DD</th><th>turnover</th></tr></thead><tbody>"
            + "".join(rows) + "</tbody></table>")


def runtime_table():
    spec = [("Ranking engine", "signals.py", r"\(O(n\,d + n\log n)\)", "n funds", "ranking engine"),
            ("Ledoit–Wolf shrinkage", "covariance.py", r"\(O(m^2 T)\)", "m names, T = 252", "ledoit-wolf"),
            ("ERC fixed point (one iteration)", "optimizer.py", r"\(O(m^2)\) per it., \(O(k\,m^2)\) total",
             "m names", "erc iteration (synthetic)"),
            ("Trade sizer with bands", "trading.py", r"\(O(n)\)", "n positions", "trade sizer"),
            ("Baum–Welch HMM (20 iterations)", "regime.py", r"\(O(i\,T K^2)\)", "T observations", "baum-welch hmm")]
    rows = []
    for name, f, th, size, key in spec:
        c = RTC[key]
        s0, s1 = c["sizes"][0], c["sizes"][-1]
        t0, t1 = c["seconds"][0] * 1e3, c["seconds"][-1] * 1e3
        rows.append(f"<tr><td class='l'>{name}</td><td class='l mono'>{f}</td><td class='l'>{th}</td>"
                    f"<td class='l'>{size}</td><td>{s0:,} → {s1:,}</td><td>{t0:.3g} → {t1:.3g} ms</td>"
                    f"<td><b>{num(c['exponent'])}</b></td></tr>")
    rows.append(f"<tr><td class='l'>Genetic search</td><td class='l mono'>genetic.py</td><td class='l'>\\(O(G\\,P\\,B)\\)</td>"
                f"<td class='l'>{FROZ['evaluations']} evaluations</td><td>—</td>"
                f"<td>{FROZ['seconds']/FROZ['evaluations']:.0f} s per backtest</td><td>—</td></tr>")
    return ("<table class='num'><thead><tr><th class='l'>component</th><th class='l'>module</th><th class='l'>theory</th>"
            "<th class='l'>input size</th><th>size range</th><th>measured time</th><th>fitted b</th></tr></thead><tbody>"
            + "".join(rows) + "</tbody></table>")


def vol_table():
    rows = []
    for k, nm in (("ewma", "EWMA (λ = 0.94)"), ("garch", "GARCH(1,1), MLE"), ("gru", "GRU, 1 layer, 12 units")):
        m = vol_models[k]
        rows.append(f"<tr><td class='l'>{nm}</td><td>{m['mse']:.2e}</td><td>{m['mae']:.2e}</td>"
                    f"<td>{num(m['qlike'], 3)}</td><td>{num(m['corr'], 3)}</td></tr>")
    return ("<table class='num'><thead><tr><th class='l'>model</th><th>MSE</th><th>MAE</th><th>QLIKE</th>"
            "<th>corr.</th></tr></thead><tbody>" + "".join(rows) + "</tbody></table>")


def svg(name):
    p = os.path.join(REP, "figures", name)
    with open(p, encoding="utf-8") as fh:
        s = fh.read()
    s = re.sub(r"<\?xml[^>]*\?>", "", s)
    s = re.sub(r"<!DOCTYPE[^>]*>", "", s)
    return s


# -------------------------------------------------------------------------- body
BODY = open(os.path.join(REP, "report_body.html"), encoding="utf-8").read()
TABLES = {
    "TABLE_RESULTS_TRY": results_table(T, rfT, f"US + Türkiye funds, valued in lira · cash {pct(rfT)} a year"),
    "TABLE_RESULTS_USD": results_table(U, rfU, f"US funds only, valued in dollars · cash {pct(rfU)} a year"),
    "TABLE_FIRST": alloc_table(first), "TABLE_LAST": alloc_table(last),
    "TABLE_ARCHIVE": archive_table(), "TABLE_SIG": significance_table(), "TABLE_GA": ga_table(),
    "TABLE_RUNTIME": runtime_table(), "TABLE_VOL": vol_table(),
}
for fig in glob.glob(os.path.join(REP, "figures", "*.svg")):
    key = "SVG_" + os.path.basename(fig)[:-4].upper()
    TABLES[key] = svg(os.path.basename(fig))
for k, v in TABLES.items():
    BODY = BODY.replace("[[" + k + "]]", v)
for k, v in V.items():
    BODY = BODY.replace("[[" + k + "]]", str(v))
left = sorted(set(re.findall(r"\[\[([A-Za-z0-9_]+)\]\]", BODY)))
if left:
    raise SystemExit(f"unfilled placeholders: {left}")

KATEX = os.environ.get("KATEX_DIR") or os.path.join(REP, "node_modules", "katex")
css = open(os.path.join(REP, "report.css"), encoding="utf-8").read()
html = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<title>DS 588 Final Report — Mert Göker S025179</title>
<link rel="stylesheet" href="file://{KATEX}/dist/katex.min.css">
<style>{css}</style></head><body>{BODY}</body></html>"""
raw = os.path.join(REP, "build", "report_raw.html")
out = os.path.join(REP, "build", "report.html")
os.makedirs(os.path.dirname(raw), exist_ok=True)
with open(raw, "w", encoding="utf-8") as fh:
    fh.write(html)
env = dict(os.environ, NODE_PATH=os.path.dirname(KATEX))
subprocess.run(["node", os.path.join(REP, "render_math.js"), raw, out], check=True, env=env)
shutil.copy(os.path.join(REP, "assets", "ozyegin_logo.jpg"), os.path.join(REP, "build", "ozyegin_logo.jpg"))
subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                "--allow-file-access-from-files", f"--print-to-pdf={PDF}", "file://" + out],
               check=True, stderr=subprocess.DEVNULL)
print("->", PDF)

#!/usr/bin/env python3
"""
Every figure in the final report, rebuilt from the pipeline's outputs.

Reads only files the pipeline writes -- web/data/algo.json, the caches in
portfolio/_cache and the weekly files in announcements/ -- plus the price
panel for the currency and cash series. Writes SVG files to report/figures/.

    python3 report/build_figures.py
"""
from __future__ import annotations

import glob
import json
import os
import subprocess
import sys
import warnings

warnings.filterwarnings("ignore")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import matplotlib  # noqa: E402

matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from portfolio.cash import cash_index  # noqa: E402
from portfolio.config import CONFIG  # noqa: E402
from portfolio.data import PriceBook  # noqa: E402

FIG = os.path.join(ROOT, "report", "figures")
os.makedirs(FIG, exist_ok=True)

MAGENTA, BLUE = "#A6005A", "#0B4F9C"
INK, MUTED, GRID = "#1C2430", "#6B7480", "#E3E6EA"
COLORS = {"A0": "#9AA3AD", "A1": "#7FB0DE", "A2": BLUE, "A3": MAGENTA, "A4": "#D9822B",
          "CASH": INK, "XU100": "#2E8B57", "GSPC": "#8C6D46"}
NAMES = {"A0": "A0 buy & hold (EW)", "A1": "A1 equal weight", "A2": "A2 price only",
         "A3": "A3 extended", "A4": "A4 GA-tuned", "CASH": "Cash (money market)",
         "XU100": "BIST 100", "GSPC": "S&P 500 (in TRY)"}

plt.rcParams.update({
    "font.family": ["Avenir Next", "Helvetica Neue", "DejaVu Sans"],
    "font.size": 8.5, "axes.titlesize": 9.5, "axes.titleweight": "bold",
    "axes.edgecolor": "#B8BEC6", "axes.labelcolor": INK, "axes.linewidth": 0.7,
    "xtick.color": MUTED, "ytick.color": MUTED, "axes.grid": True,
    "grid.color": GRID, "grid.linewidth": 0.6, "legend.frameon": False,
    "svg.fonttype": "none", "figure.dpi": 150, "axes.spines.top": False,
    "axes.spines.right": False, "axes.titlelocation": "left",
})


def save(fig, name):
    fig.savefig(os.path.join(FIG, name), bbox_inches="tight", pad_inches=0.03)
    plt.close(fig)
    print("  ->", name)


def load_json(*parts):
    p = os.path.join(ROOT, *parts)
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as fh:
        return json.load(fh)


def curve(c):
    return pd.Series(c["values"], index=pd.to_datetime(c["dates"]))


def datefmt(ax):
    ax.xaxis.set_major_locator(mdates.MonthLocator(bymonth=(1, 4, 7, 10)))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %y"))


# --------------------------------------------------------------------------
def fig_timeline():
    fig, ax = plt.subplots(figsize=(7.2, 1.75))
    ax.grid(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_visible(False)
    ax.set_yticks([])
    t = lambda s: mdates.date2num(pd.Timestamp(s))  # noqa: E731
    spans = [("2023-11-27", "2025-01-01", "#EEF1F4", "history used for signals\n(252+21 days of lookback)"),
             ("2025-01-01", "2025-05-30", "#FCE9F2", "GA"),
             ("2025-06-01", "2026-11-27", "#E8F0FA", "walk-forward evaluation · 77 weekly decisions\nparameters frozen, never revisited")]
    for a, b, col, lab in spans:
        ax.barh(0, t(b) - t(a), left=t(a), height=0.5, color=col, edgecolor="#C9CED5", lw=0.6)
        ax.text((t(a) + t(b)) / 2, 0, lab, ha="center", va="center", fontsize=7.4, color=INK)
    ax.annotate("GA search window, in-sample (Jan–May 2025)", xy=(t("2025-03-15"), 0.25),
                xytext=(t("2024-06-01"), 0.62), fontsize=7, color=MAGENTA,
                arrowprops=dict(arrowstyle="-", color=MAGENTA, lw=0.7))
    for d, lab, ha in (("2025-06-06", "first decision\n6 Jun 2025", "left"),
                       ("2026-11-20", "last decision\n20 Nov 2026", "right")):
        ax.plot([t(d), t(d)], [-0.3, 0.3], color=MAGENTA, lw=1.1)
        ax.text(t(d), -0.34, lab, color=MAGENTA, fontsize=6.6, va="top", ha=ha)
    ax.set_ylim(-0.75, 0.8)
    ax.xaxis.set_major_locator(mdates.MonthLocator(bymonth=(1, 7)))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %Y"))
    save(fig, "fig_timeline.svg")


def fig_data(book):
    ann = announcements()
    fig, axs = plt.subplots(1, 3, figsize=(7.2, 2.15))
    fx = book.fx.dropna()
    axs[0].plot(fx.index, fx.values, color=INK, lw=1)
    axs[0].set_title("(a) USD/TRY, daily")
    datefmt(axs[0])
    axs[0].xaxis.set_major_locator(mdates.MonthLocator(bymonth=(1, 7)))
    for label, mk, col in (("lira money-market basket", "TR", MAGENTA),
                           ("US Treasury-bill ETFs (USD)", "US", BLUE)):
        b = book if mk == "TR" else book.rebase("USD")
        c = cash_index(b, CONFIG.start, CONFIG.end, market=mk)
        axs[1].plot(c.index, c.values, color=col, lw=1.2, label=label)
    axs[1].set_title("(b) Cash, growth of 1")
    axs[1].legend(fontsize=6.8, loc="upper left")
    datefmt(axs[1])
    d = pd.to_datetime([a["decisionDate"] for a in ann])
    axs[2].plot(d, [a["eligibleFunds"] for a in ann], color=INK, lw=1.1, label="eligible")
    axs[2].plot(d, [a["clearedHurdleAndTrend"] for a in ann], color=MAGENTA, lw=1.1,
                label="cleared hurdle + trend")
    axs[2].set_title("(c) Universe at each decision")
    axs[2].legend(fontsize=6.8, loc="center right")
    datefmt(axs[2])
    for ax in axs:
        ax.tick_params(axis="x", labelsize=6.6)
        ax.xaxis.set_major_locator(mdates.MonthLocator(bymonth=(1, 7)))
    fig.tight_layout(w_pad=1.2)
    save(fig, "fig_data.svg")


def fig_equity(algo):
    fig, axs = plt.subplots(1, 2, figsize=(7.2, 2.7))
    for ax, reg, title in ((axs[0], "TRY", "(a) US + Türkiye funds, in lira"),
                           (axs[1], "USD", "(b) US funds only, in dollars")):
        R = algo["regimes"][reg]
        order = ["CASH", "A0", "A1", "A2", "A4", "A3"]
        for k in order:
            if k not in R["curves"]:
                continue
            s = curve(R["curves"][k])
            ax.plot(s.index, s.values, color=COLORS[k],
                    lw=1.9 if k == "A3" else 1.0,
                    ls="--" if k == "CASH" else "-", label=NAMES[k], zorder=5 if k == "A3" else 2)
        for k, b in R.get("benchmarks", {}).items():
            if "dates" in b:
                s = curve(b)
                ax.plot(s.index, s.values, color=COLORS[k], lw=0.9, ls=":", label=NAMES[k])
        ax.set_title(title)
        ax.axhline(1, color="#B8BEC6", lw=0.6)
        datefmt(ax)
    h, lab = axs[0].get_legend_handles_labels()
    fig.legend(h, lab, ncol=4, loc="lower center", bbox_to_anchor=(0.5, -0.1), fontsize=7)
    axs[0].set_ylabel("growth of 1")
    fig.tight_layout(rect=(0, 0.07, 1, 1))
    save(fig, "fig_equity.svg")


def fig_excess(algo, results):
    fig, axs = plt.subplots(1, 2, figsize=(7.2, 2.35), sharey=False)
    for ax, reg, title in ((axs[0], "TRY", "(a) lira · cash {:.1%}/yr"),
                           (axs[1], "USD", "(b) dollars · cash {:.1%}/yr")):
        R = results["regimes"][reg]
        keys = [k for k in ("A0", "A1", "A2", "A3", "A4") if k in R]
        vals = [R[k]["cagrOverCash"] * 100 for k in keys]
        rob = R["_robustness"]["A3"]["withoutTop1"]["cagrOverCash"] * 100
        labels = keys + ["A3 w/o\ntop fund"]
        vals = vals + [rob]
        cols = [COLORS[k] for k in keys] + ["#E7B6CF"]
        bars = ax.bar(range(len(vals)), vals, color=cols, width=0.66, edgecolor="none")
        for b, v in zip(bars, vals):
            ax.text(b.get_x() + b.get_width() / 2, v + (0.8 if v >= 0 else -0.8),
                    f"{v:+.1f}", ha="center", va="bottom" if v >= 0 else "top", fontsize=7)
        ax.axhline(0, color=INK, lw=0.8)
        ax.set_xticks(range(len(vals)), labels, fontsize=7)
        ax.set_title(title.format(R["_cashAnnual"]))
        lo, hi = min(vals + [0]), max(vals + [0])
        ax.set_ylim(lo - 0.18 * (hi - lo), hi + 0.18 * (hi - lo))
    axs[0].set_ylabel("return over cash, % per year")
    fig.tight_layout(w_pad=2)
    save(fig, "fig_excess.svg")


def fig_drawdown(algo):
    fig, axs = plt.subplots(1, 2, figsize=(7.2, 1.95), sharey=True)
    for ax, reg, title in ((axs[0], "TRY", "(a) lira"), (axs[1], "USD", "(b) dollars")):
        for k in ("A1", "A2", "A3"):
            s = curve(algo["regimes"][reg]["curves"][k])
            dd = s / s.cummax() - 1
            ax.fill_between(dd.index, dd.values * 100, 0, color=COLORS[k],
                            alpha=0.18 if k != "A3" else 0.3, lw=0)
            ax.plot(dd.index, dd.values * 100, color=COLORS[k], lw=1.6 if k == "A3" else 0.9,
                    label=NAMES[k])
        ax.set_title(title)
        datefmt(ax)
    axs[0].set_ylabel("drawdown, %")
    axs[1].legend(fontsize=7, loc="lower left")
    fig.tight_layout()
    save(fig, "fig_drawdown.svg")


def announcements():
    out = []
    for p in sorted(glob.glob(os.path.join(ROOT, "announcements", "*.json"))):
        with open(p, encoding="utf-8") as fh:
            out.append(json.load(fh))
    return out


def fig_regime():
    ann = announcements()
    d = pd.to_datetime([a["decisionDate"] for a in ann])
    p = np.array([a["regime"]["pTurbulent"] for a in ann])
    e = np.array([a["regime"]["exposure"] for a in ann])
    tr = np.array([a["summary"]["byMarketAfter"]["TR"] for a in ann])
    us = np.array([a["summary"]["byMarketAfter"]["US"] for a in ann])
    cash = 1 - tr - us
    fig, axs = plt.subplots(2, 1, figsize=(7.2, 3.6), sharex=True,
                            gridspec_kw={"height_ratios": [1, 1.25]})
    axs[0].fill_between(d, p, step="post", color="#F3C7DC", lw=0)
    axs[0].step(d, p, where="post", color=MAGENTA, lw=1, label=r"$P(\mathrm{turbulent})$")
    axs[0].step(d, e, where="post", color=INK, lw=1.3, label=r"exposure $e(\tau)$")
    axs[0].set_ylim(0, 1.05)
    axs[0].set_title("(a) HMM regime reading and exposure dial")
    axs[0].legend(fontsize=7, loc="lower right", bbox_to_anchor=(1, 1.0), ncol=2)
    axs[1].stackplot(d, tr * 100, us * 100, cash * 100, step="post",
                     colors=[MAGENTA, BLUE, "#D5DAE0"], labels=["Turkish funds", "US ETFs", "cash"],
                     lw=0)
    axs[1].set_ylim(0, 100)
    axs[1].set_ylabel("% of portfolio")
    axs[1].set_title("(b) Book after each fill (A3, lira)")
    axs[1].legend(fontsize=7, loc="lower right", bbox_to_anchor=(1, 1.0), ncol=3)
    datefmt(axs[1])
    fig.tight_layout(h_pad=0.6)
    save(fig, "fig_regime.svg")


def fig_runtime():
    comp = load_json("portfolio", "_cache", "runtime_components.json")
    if not comp:
        return
    C = comp["components"]
    fig, axs = plt.subplots(1, 2, figsize=(7.2, 2.6))
    spec = [("ranking engine", "n", MAGENTA), ("trade sizer", "n", BLUE)]
    for name, lab, col in spec:
        c = C[name]
        axs[0].loglog(c["sizes"], np.array(c["seconds"]) * 1e3, "o-", color=col, ms=3.2, lw=1.1,
                      label=f"{name}  (b = {c['exponent']:.2f})")
    ref = np.array([100, 6400])
    axs[0].loglog(ref, 0.012 * ref, ":", color=MUTED, lw=0.9, label="slope 1 reference")
    axs[0].set_xlabel("n (funds or positions)")
    axs[0].set_ylabel("ms (best of repeats)")
    axs[0].set_title("(a) Linear-time components")
    axs[0].legend(fontsize=6.6, loc="upper center", bbox_to_anchor=(0.5, -0.22), ncol=1)
    spec = [("ledoit-wolf", "#5A6B7D"), ("erc iteration (synthetic)", BLUE),
            ("baum-welch hmm", MAGENTA)]
    for name, col in spec:
        c = C[name]
        lab = {"ledoit-wolf": "Ledoit-Wolf vs m",
               "erc iteration (synthetic)": "one ERC iteration vs m",
               "baum-welch hmm": "Baum-Welch (20 it.) vs T"}[name]
        axs[1].loglog(c["sizes"], np.array(c["seconds"]) * 1e3, "o-", color=col, ms=3.2, lw=1.1,
                      label=f"{lab}  (b = {c['exponent']:.2f})")
    axs[1].set_xlabel("m (names) or T (observations)")
    axs[1].set_title("(b) Matrix and sequence components")
    axs[1].legend(fontsize=6.6, loc="upper center", bbox_to_anchor=(0.5, -0.22), ncol=1)
    for ax in axs:
        ax.grid(True, which="both", lw=0.4)
    fig.tight_layout(w_pad=1.5)
    save(fig, "fig_runtime.svg")


def fig_archive():
    ac = load_json("portfolio", "_cache", "archive_compare.json")
    if not ac:
        return
    fig, axs = plt.subplots(1, 2, figsize=(7.2, 2.3))
    for ax, reg, title in ((axs[0], "TRY", "(a) lira"), (axs[1], "USD", "(b) dollars")):
        for ver, col, ls, lab in (("archived", "#9AA3AD", "-", "archived v4 (30 Nov)"),
                                  ("evolving", MAGENTA, "-", f"evolving {ac['evolving']['version']}")):
            eq = ac[ver][reg]["equityA3"]
            s = pd.Series(list(eq.values()), index=pd.to_datetime(list(eq.keys())))
            ax.plot(s.index, s.values / s.iloc[0], color=col, lw=1.6 if ver == "evolving" else 1.2,
                    ls=ls, label=lab)
        ax.set_title(title + " · A3 on identical data")
        ax.axhline(1, color="#B8BEC6", lw=0.6)
        datefmt(ax)
    axs[0].legend(fontsize=7)
    axs[0].set_ylabel("growth of 1")
    fig.tight_layout()
    save(fig, "fig_archive.svg")


def fig_ga(algo):
    g = algo.get("genetic")
    if not g:
        return
    h = g["history"]
    fig, ax = plt.subplots(figsize=(3.4, 2.0))
    ax.plot([x["generation"] for x in h], [x["best"] for x in h], "o-", color=MAGENTA, ms=3,
            label="best fitness")
    ax.plot([x["generation"] for x in h], [x["median"] for x in h], "o-", color=MUTED, ms=3,
            label="population median")
    ax.axhline(g["baseline"]["fitness"], color=BLUE, ls="--", lw=1, label="hand-chosen defaults")
    ax.set_xlabel("generation")
    ax.set_ylabel(r"IR $-$ 0.015$\cdot$turnover")
    ax.set_title("GA search, in-sample only")
    ax.legend(fontsize=6.6)
    fig.tight_layout()
    save(fig, "fig_ga.svg")


def fig_pipeline_svg():
    """Hand-laid weekly pipeline schematic (three rows of four boxes)."""
    W, BW, BH, GX = 720, 160, 50, 26
    xs = [10 + i * (BW + GX) for i in range(4)]
    ys = [34, 142, 222]
    boxes = {
        "src": (0, 0, "Data sources", "Yahoo: 5,020 US ETFs", "TEFAS: 2,044 TR funds", None),
        "clean": (1, 0, "Cleaning", "redenominations, splits,", "bad prints repaired", None),
        "fx": (2, 0, "Currency conversion", "P_TRY = P_USD · FX(t)", "same-day USD/TRY", None),
        "panel": (3, 0, "Point-in-time panel", "781 days × 7,064 funds", "AsOf(τ) views only", "b"),
        "asof": (0, 1, "AsOf(τ), Friday", "data up to τ only;", "later dates raise", "m"),
        "uni": (1, 1, "① Universe", "history, volume, access,", "leverage, collapse", None),
        "sig": (2, 1, "② Ranking engine", "z(mom − cash) − ½ z(σ)", "trend gate, x > 0", None),
        "cov": (3, 1, "③ Ledoit–Wolf", "Σ̂ = δF + (1−δ)S", "top-20 names", None),
        "hmm": (0, 2, "④ Two-state HMM", "Baum–Welch, refit weekly", "e = 1 − 0.6·P(turb)", None),
        "erc": (1, 2, "⑤ ERC + limits", "equal risk contribution", "10% fund, 75% market, × e", None),
        "band": (2, 2, "⑥ Trade sizer", "2% no-trade band,", "exits always executed", None),
        "exe": (3, 2, "⑦ Fill at τ+1", "costs on traded value,", "weights drift to next τ", None),
    }
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} 290" width="{W}" height="290" '
           'font-family="Avenir Next, Helvetica Neue, sans-serif">',
           '<defs><marker id="ar" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" '
           'orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="#7A838E"/></marker></defs>',
           f'<rect x="3" y="14" width="{W-6}" height="78" rx="8" fill="none" stroke="#C9CED5" stroke-dasharray="4 3"/>',
           '<text x="12" y="27" font-size="9" fill="#6B7480" font-weight="600" letter-spacing="0.06em">DATA LAYER · BUILT ONCE</text>',
           f'<rect x="3" y="114" width="{W-6}" height="172" rx="8" fill="#FDF6FA" stroke="#E7B6CF"/>',
           '<text x="12" y="127" font-size="9" fill="#A6005A" font-weight="600" letter-spacing="0.06em">EVERY FRIDAY τ · RECOMPUTED FROM AsOf(τ)</text>']
    centre = {}
    for k, (cx, ry, t, l1, l2, tone) in boxes.items():
        x, y = xs[cx], ys[ry] + (8 if ry == 0 else 0)
        fill, stroke = {"b": ("#E8F0FA", "#0B4F9C"), "m": ("#FCE9F2", "#A6005A")}.get(tone, ("#FFFFFF", "#B8BEC6"))
        out.append(f'<rect x="{x}" y="{y}" width="{BW}" height="{BH}" rx="6" fill="{fill}" stroke="{stroke}"/>')
        out.append(f'<text x="{x+BW/2}" y="{y+16}" font-size="10.5" font-weight="700" fill="#1C2430" text-anchor="middle">{t}</text>')
        out.append(f'<text x="{x+BW/2}" y="{y+30}" font-size="8.6" fill="#3A4552" text-anchor="middle">{l1}</text>')
        out.append(f'<text x="{x+BW/2}" y="{y+42}" font-size="8.6" fill="#3A4552" text-anchor="middle">{l2}</text>')
        centre[k] = (x, y)

    def arrow(x1, y1, x2, y2, dash=False):
        d = ' stroke-dasharray="4 3"' if dash else ""
        out.append(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="#7A838E" stroke-width="1.2"{d} marker-end="url(#ar)"/>')

    def right(a, b):
        (x1, y1), (x2, y2) = centre[a], centre[b]
        arrow(x1 + BW, y1 + BH / 2, x2 - 2, y2 + BH / 2)
    for a, b in (("src", "clean"), ("clean", "fx"), ("fx", "panel"), ("asof", "uni"), ("uni", "sig"),
                 ("sig", "cov"), ("hmm", "erc"), ("erc", "band"), ("band", "exe")):
        right(a, b)
    px, py = centre["panel"]; ax_, ay = centre["asof"]
    out.append(f'<polyline points="{px+BW/2},{py+BH} {px+BW/2},{py+BH+10} {ax_+BW/2},{py+BH+10} {ax_+BW/2},{ay-2}" '
               'fill="none" stroke="#7A838E" stroke-width="1.2" marker-end="url(#ar)"/>')
    arrow(ax_ + BW / 2, ay + BH, centre["hmm"][0] + BW / 2, centre["hmm"][1] - 2)
    cx_, cy_ = centre["cov"]; ex, ey = centre["erc"]
    arrow(cx_ + 20, cy_ + BH, ex + BW - 20, ey - 2)
    bx, by = centre["band"]; xx, xy = centre["exe"]
    out.append(f'<path d="M{xx+BW/2},{xy+BH} C{xx+BW/2},{xy+BH+22} {bx+BW/2},{by+BH+22} {bx+BW/2},{by+BH+2}" '
               'fill="none" stroke="#A6005A" stroke-width="1.1" stroke-dasharray="4 3" marker-end="url(#ar)"/>')
    out.append(f'<text x="{(bx+xx)/2+BW/2}" y="{by+BH+21}" font-size="8.2" fill="#A6005A" text-anchor="middle">held weights w⁻ carried to next Friday</text>')
    out.append("</svg>")
    with open(os.path.join(FIG, "fig_pipeline.svg"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(out))
    print("  -> fig_pipeline.svg")


def diagrams():
    """Graphviz schematics; written as .dot and rendered with `dot -Tsvg`."""
    common = ('graph [fontname="Avenir Next", fontsize=10, nodesep=0.25, ranksep=0.32, '
              'bgcolor="transparent", pad=0.05];\n'
              'node [shape=box, style="rounded,filled", fontname="Avenir Next", fontsize=9.5, '
              'color="#B8BEC6", fillcolor="#F6F7F9", penwidth=0.8, margin="0.12,0.06"];\n'
              'edge [color="#7A838E", arrowsize=0.6, penwidth=0.8, fontname="Avenir Next", fontsize=8];\n')
    pipeline = 'digraph G { rankdir=TB; newrank=true;\n' + common + r"""
subgraph cluster_data { label="DATA, built once"; fontsize=9; fontcolor="#6B7480"; color="#D5DAE0"; style="rounded,dashed";
  src [label="Yahoo chart API: 5,020 US ETFs\nTEFAS registry: 2,044 TR funds", fillcolor="#FFFFFF"];
  clean [label="clean: redenominations,\nsplits, bad prints"];
  fx [label="convert to lira\nP_TRY = P_USD x FX(t)"];
  panel [label="point-in-time panel\n781 days x 7,064 funds", fillcolor="#E8F0FA", color="#0B4F9C"];
  {rank=same; src; clean; fx; panel}
  src -> clean -> fx -> panel; }
subgraph cluster_week { label="EVERY FRIDAY t: the strategy sees only AsOf(t), data up to t"; fontsize=9; fontcolor="#A6005A"; color="#E7B6CF"; style="rounded";
  asof [label="AsOf(t) view", fillcolor="#FCE9F2", color="#A6005A"];
  uni [label="(1) universe\nhistory, ADV, access,\nleverage, collapse"];
  sig [label="(2) ranking engine\nz(mom - cash) - 0.5 z(vol)\ntrend gate, hurdle"];
  hmm [label="(4) 2-state HMM\nexposure e = 1 - 0.6 P(turb)"];
  cov [label="(3) Ledoit-Wolf\nSigma = dF + (1-d)S"];
  erc [label="(5) ERC weights\n10% / 75% caps, x e"];
  band [label="(6) trade sizer\n2% no-trade band"];
  {rank=same; asof; uni; sig; hmm}
  {rank=same; cov; erc; band}
  asof -> uni -> sig; sig -> cov -> erc -> band; asof -> hmm; hmm -> erc; }
exe [label="(7) fill at t+1 close, costs on traded value,\nweights drift until next Friday", fillcolor="#FFFFFF"];
panel -> asof; band -> exe; exe -> band [style=dashed, label=" held weights w-", constraint=false];
}"""
    ladder = 'digraph L { rankdir=LR; nodesep=0.15; ranksep=0.18;\n' + common + r"""
a0 [label="A0  buy & hold\nscore once,\nequal weight,\nnever trades"];
a1 [label="A1  equal weight\n+ weekly top-20\nrebalancing,\ncaps, band"];
a2 [label="A2  price only\n+ inverse-vol\nweights\n(required)", fillcolor="#E8F0FA", color="#0B4F9C"];
a3 [label="A3  extended\n+ Ledoit-Wolf\n+ ERC\n+ HMM exposure", fillcolor="#FCE9F2", color="#A6005A", penwidth=1.3];
a4 [label="A4  GA-tuned\nA3 with\nparameters\nsearched in-sample"];
a0 -> a1 -> a2 -> a3 -> a4;
}"""
    for name, src in (("fig_ladder", ladder),):
        dot = os.path.join(FIG, name + ".dot")
        with open(dot, "w", encoding="utf-8") as fh:
            fh.write(src)
        subprocess.run(["dot", "-Tsvg", dot, "-o", os.path.join(FIG, name + ".svg")], check=True)
        print("  ->", name + ".svg")


def main():
    algo = load_json("web", "data", "algo.json")
    results = load_json("portfolio", "_cache", "results.json")
    book = PriceBook.load()
    fig_timeline()
    fig_data(book)
    fig_equity(algo)
    fig_excess(algo, results)
    fig_drawdown(algo)
    fig_regime()
    fig_runtime()
    fig_archive()
    fig_ga(algo)
    diagrams()
    fig_pipeline_svg()


if __name__ == "__main__":
    main()

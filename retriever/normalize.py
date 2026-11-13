#!/usr/bin/env python3
"""
Bring everything already in web/data up to the current storage policy.

Policy changes (smallest step, history window, rounding) would otherwise only
reach funds that happen to be re-retrieved. This rewrites what is on disk:

  * drop any stored resolution finer than the dashboard's smallest step
  * clip every series to --history-start
  * re-round prices and rebuild the manifest

    python3 normalize.py                      # apply the current policy
    python3 normalize.py --history-start 2021-01-01
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from fetch_etfs import YTD_ANCHOR, load_all, summarise, write_manifest  # noqa: E402
from classify import classify_theme, classify_tr  # noqa: E402
from resample import compact, ensure_daily  # noqa: E402
from universe import category_map  # noqa: E402


def scan_coverage(data_dir, min_share):
    """Latest timestamp per market that most of its funds actually have.

    Retrieval runs during a session, so the newest bar is whatever the feed
    had at that moment: present for some funds and not others, and often
    internally inconsistent (an open from one snapshot, high/low/close from
    the next). Leaving it in makes two funds non-comparable purely on which
    batch fetched them, which is fatal when the point is comparing them.

    Any trailing date held by fewer than `min_share` of a market's funds is
    treated as that partial edge and trimmed.
    """
    counts, totals = {}, {}
    for folder in ("us", "tr"):
        d = os.path.join(data_dir, folder)
        if not os.path.isdir(d):
            continue
        c, n = {}, 0
        for fn in os.listdir(d):
            if not fn.endswith(".json"):
                continue
            try:
                rec = json.load(open(os.path.join(d, fn), encoding="utf-8"))
            except Exception:
                continue
            n += 1
            for ts in (rec.get("series", {}).get("1d", {}).get("t") or [])[-10:]:
                c[ts] = c.get(ts, 0) + 1
        counts[folder], totals[folder] = c, n

    cutoff = {}
    for folder, c in counts.items():
        n = totals[folder] or 1
        keep = [ts for ts, hits in c.items() if hits / n >= min_share]
        if not keep:
            continue
        cutoff[folder] = max(keep)
        dropped = sorted(ts for ts in c if ts > cutoff[folder])
        for ts in dropped:
            day = datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %a")
            print(f"-> {folder}: dropping {day} — only {c[ts]}/{n} funds "
                  f"({100 * c[ts] / n:.1f}%) have it, partial session")
    return cutoff


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", default=os.path.normpath(os.path.join(HERE, "..", "web", "data")))
    ap.add_argument("--history-start", default="2021-01-01")
    ap.add_argument("--keep", nargs="+", default=["1d"], help="resolutions to keep")
    ap.add_argument("--recategorise", action="store_true",
                    help="re-derive US categories from fund names")
    ap.add_argument("--min-coverage", type=float, default=0.90,
                    help="drop trailing dates present on fewer than this share of a "
                         "market's funds (0 disables). Guards against the partial "
                         "session that exists at fetch time.")
    ap.add_argument("--drop-empty", action="store_true",
                    help="delete funds left with no bars inside --history-start "
                         "(delisted or dormant; the retriever can refetch them)")
    args = ap.parse_args()

    start = int(datetime.strptime(args.history_start, "%Y-%m-%d")
                .replace(tzinfo=timezone.utc).timestamp())
    cutoff = scan_coverage(args.data, args.min_coverage) if args.min_coverage else {}
    keep = set(args.keep)
    dropped = []
    cats = category_map() if args.recategorise else {}
    changed = 0

    for folder in ("us", "tr"):
        d = os.path.join(args.data, folder)
        if not os.path.isdir(d):
            continue
        for fn in sorted(os.listdir(d)):
            if not fn.endswith(".json"):
                continue
            path = os.path.join(d, fn)
            rec = json.load(open(path, encoding="utf-8"))
            series = rec.get("series") or {}
            before = os.path.getsize(path)

            # the hourly series may be the only source of daily bars (BIST)
            ensure_daily(series, rec.get("gmtoffset"))
            series = {k: v for k, v in series.items() if k in keep}
            if not series.get("1d"):
                print(f"   !! {fn}: no daily series after normalising, left alone")
                continue

            end = cutoff.get(folder)
            out = {}
            for k, v in series.items():
                t = v["t"]
                i = 0
                while i < len(t) and t[i] < start:
                    i += 1
                j = len(t)
                while end is not None and j > i and t[j - 1] > end:
                    j -= 1
                out[k] = compact({kk: vv[i:j] for kk, vv in v.items() if isinstance(vv, list)})

            # A fund whose whole history predates the window has nothing left
            # to chart. Summarising an empty series raises, and showing it
            # would be a row that opens to a blank panel.
            if len(out.get("1d", {}).get("t", [])) < 2:
                dropped.append(rec.get("display") or fn[:-5])
                if args.drop_empty:
                    os.remove(path)
                continue

            if args.recategorise:
                name = rec.get("name") or ""
                if rec.get("market") == "US":
                    cat, theme = classify_theme(name)
                    rec["category"] = cats.get(rec["symbol"]) or cat
                    rec["theme"] = theme
                else:
                    cat, theme = classify_tr(name, rec.get("tefasType") or "",
                                             rec.get("fundClass") == "etf")
                    rec["category"], rec["theme"] = cat, theme
            rec["series"] = out
            rec["baseIntervals"] = [k for k in ("1h", "1d") if k in out]
            rec["stats"] = summarise(out["1d"], {}, rec.get("priceType") or "market")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(rec, fh, separators=(",", ":"), ensure_ascii=False)
            after = os.path.getsize(path)
            if abs(after - before) > 64:
                changed += 1
                print(f"   {rec['display']:<8} {before/1024:7.1f} -> {after/1024:6.1f} KB  "
                      f"{len(out['1d']['t']):>5} bars")

    write_manifest(load_all(args.data, {}), args.data, YTD_ANCHOR, [])
    print(f"-> {changed} files rewritten")
    if dropped:
        verb = "removed" if args.drop_empty else "left alone (pass --drop-empty)"
        print(f"-> {len(dropped)} funds have no bars since {args.history_start}: {verb}")
        print("   " + ", ".join(sorted(dropped)[:15]) + (" ..." if len(dropped) > 15 else ""))


if __name__ == "__main__":
    main()

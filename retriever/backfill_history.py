#!/usr/bin/env python3
"""
Extend stored US daily series back in time, and make them consistent.

The US files were first written with a history clipped at 2024-10-14, which
left the portfolio layer's 252-day eligibility gate unmet for every US fund
until October 2025: a fifth of the backtest's decisions were Turkish-only by
construction. This prepends the missing bars and changes nothing else in the
file -- category, theme, recent bars merged by `merge_recent.py` and the
dashboard fields all stay as they are.

Splicing is done on the first stored bar, which both the old and the new
payload contain. Yahoo's adjusted close is scaled to the most recent
distribution, so a payload fetched on a different day can sit on a slightly
different scale; the prepended `a` is rescaled so that the two agree on the
overlap bar, and o/h/l/c likewise (a split between the two fetches would
otherwise show up as a jump). Funds whose overlap disagrees by more than
5% are left untouched and listed.

Default mode is `refresh` (see that function for why prepending alone was
not enough); `--mode prepend` keeps the original splice-only behaviour.

    python3 retriever/backfill_history.py --start 2023-11-27
    python3 retriever/backfill_history.py --start 2023-11-27 --only SPY QQQ
"""
from __future__ import annotations

import argparse
import math
import json
import os
import random
import sys
import time
from concurrent import futures
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from fetch_etfs import CHART_URL, summarise  # noqa: E402
from resample import round_price  # noqa: E402
import urllib.error  # noqa: E402
import urllib.parse  # noqa: E402
import urllib.request  # noqa: E402

DATA = os.path.normpath(os.path.join(HERE, "..", "web", "data", "us"))
KEYS = ("o", "h", "l", "c", "v", "a")


def http_json(url: str, tries: int = 6):
    """Plain GET with backoff. The cookie-primed opener in fetch_etfs drew
    429s on every request in testing while a bare request was served, so
    this one stays bare."""
    for attempt in range(tries):
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as exc:
            if exc.code in (400, 404):
                # 400 is Yahoo's answer to a range that starts before the
                # fund existed: a fact about the fund, not a transient error.
                return None
            time.sleep(min(60, 4 * 2 ** attempt) + random.random())
        except Exception:
            time.sleep(2 * (attempt + 1))
    return None


def fetch(symbol: str, start_ts: int, end_ts: int):
    params = {"interval": "1d", "includePrePost": "false", "events": "div,split",
              "period1": str(start_ts), "period2": str(end_ts)}
    url = CHART_URL.format(symbol=urllib.parse.quote(symbol)) + "?" + urllib.parse.urlencode(params)
    payload = http_json(url)
    try:
        res = payload["chart"]["result"][0]
    except Exception:
        return None
    stamps = res.get("timestamp") or []
    ind = res.get("indicators") or {}
    q = (ind.get("quote") or [{}])[0]
    adj = ((ind.get("adjclose") or [{}])[0]).get("adjclose") or []
    out = {k: [] for k in ("t",) + KEYS}
    for i, ts in enumerate(stamps):
        def at(seq):
            return seq[i] if i < len(seq) else None
        c = at(q.get("close") or [])
        if c is None:
            continue
        o, h, l = at(q.get("open") or []), at(q.get("high") or []), at(q.get("low") or [])
        o = c if o is None else o
        h = max(o, c) if h is None else h
        l = min(o, c) if l is None else l
        a = at(adj)
        out["t"].append(int(ts))
        out["o"].append(float(o)); out["h"].append(float(h))
        out["l"].append(float(l)); out["c"].append(float(c))
        out["v"].append(int(at(q.get("volume") or []) or 0))
        out["a"].append(float(c if a is None else a))
    return out if out["t"] else None


def day(ts: int) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")


def backfill(path: str, start_ts: int, pause: float):
    with open(path, encoding="utf-8") as fh:
        rec = json.load(fh)
    s = (rec.get("series") or {}).get("1d")
    if not s or not s.get("t"):
        return "skip", "no daily series"
    first = s["t"][0]
    if first <= start_ts + 5 * 86400:
        return "skip", "already reaches start"
    new = fetch(rec.get("symbol") or rec["display"], start_ts, first + 4 * 86400)
    time.sleep(pause + random.random() * pause)
    if not new:
        return "none", "provider returned nothing"

    first_day = day(first)
    overlap = [i for i, t in enumerate(new["t"]) if day(t) == first_day]
    older = [i for i, t in enumerate(new["t"]) if day(t) < first_day]
    if not older:
        return "none", "no earlier bars exist (fund is younger)"
    if not overlap:
        return "reject", f"no overlap bar on {first_day}"
    j = overlap[0]
    has_a = bool(s.get("a")) and len(s["a"]) == len(s["t"])
    k_c = s["c"][0] / new["c"][j] if new["c"][j] else float("nan")
    k_a = (s["a"][0] / new["a"][j]) if has_a and new["a"][j] else k_c
    if not (0.95 < k_c < 1.05) or not (0.95 < k_a < 1.05):
        return "reject", f"overlap disagrees (close x{k_c:.4f}, adj x{k_a:.4f})"

    pre = {"t": [new["t"][i] for i in older]}
    for key in ("o", "h", "l", "c"):
        pre[key] = [round(new[key][i] * k_c, 6) for i in older]
    pre["v"] = [new["v"][i] for i in older]
    pre["a"] = [round(new["a"][i] * k_a, 6) for i in older]

    s["t"] = pre["t"] + s["t"]
    for key in ("o", "h", "l", "c", "v"):
        s[key] = pre[key] + s[key]
    if has_a:
        s["a"] = pre["a"] + s["a"]
    st = rec.get("stats") or {}
    st["bars"] = len(s["t"])
    st["firstDate"] = day(s["t"][0])
    rec["stats"] = st
    rec["historyBackfilledAt"] = datetime.now(timezone.utc).isoformat(timespec="seconds")

    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(rec, fh, separators=(",", ":"), ensure_ascii=False)
    os.replace(tmp, path)
    return "ok", f"+{len(older)} bars from {day(pre['t'][0])}"

def refresh(path: str, start_ts: int, pause: float):
    """
    Replace the stored daily series with one consistent download.

    Appending to the old bars (`backfill`) is only safe if the stored series
    is itself consistent, and it is not always: files built from an older
    capture plus recent bars merged in later carry any split that happened
    in between as a one-day price move. BITO's 1-for-2 reverse split on
    2026-09-28 shows up as +98% in a day, which no single-day jump filter
    set above 2x will catch and which a momentum ranker will happily buy.
    A single download over the whole range is adjusted consistently by
    construction. Everything outside the daily arrays stays as it was.
    """
    with open(path, encoding="utf-8") as fh:
        rec = json.load(fh)
    old = (rec.get("series") or {}).get("1d")
    if not old or not old.get("t"):
        return "skip", "no daily series"
    last_day = day(old["t"][-1])
    new = fetch(rec.get("symbol") or rec["display"], start_ts, int(time.time()))
    time.sleep(pause + random.random() * pause)
    if not new:
        return "none", "provider returned nothing; stored series kept"

    keep = [i for i, t in enumerate(new["t"]) if day(t) <= last_day]
    if not keep:
        return "none", "provider series ends before the stored one; kept"
    new = {k: [v[i] for i in keep] for k, v in new.items()}
    if day(new["t"][-1]) < last_day:
        return "stale", f"provider ends {day(new['t'][-1])}, stored ends {last_day}; kept"

    # How wrong was the stored series? Compare adjusted closes on the days
    # both have, after removing a constant scale (Yahoo rescales `a` after
    # every distribution, which is harmless).
    has_a = bool(old.get("a")) and len(old["a"]) == len(old["t"])
    stored = {day(t): (old["a"][i] if has_a else old["c"][i]) for i, t in enumerate(old["t"])}
    pairs = [(stored[day(t)], new["a"][i]) for i, t in enumerate(new["t"])
             if day(t) in stored and stored[day(t)] and new["a"][i]]
    worst = 0.0
    if pairs:
        logs = sorted(math.log(a / b) for a, b in pairs)
        med = logs[len(logs) // 2]
        worst = max(abs(x - med) for x in logs)

    s = {"t": new["t"]}
    for key in ("o", "h", "l", "c", "a"):
        s[key] = [round_price(x) for x in new[key]]   # storage policy, as normalize.py
    s["v"] = new["v"]
    rec["series"]["1d"] = s
    st = dict(rec.get("stats") or {})
    st.update(summarise(s, rec.get("_meta") or {}))
    rec["stats"] = st
    rec["historyRefreshedAt"] = datetime.now(timezone.utc).isoformat(timespec="seconds")

    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(rec, fh, separators=(",", ":"), ensure_ascii=False)
    os.replace(tmp, path)
    added = len(s["t"]) - len(old["t"])
    if worst > 0.02:
        return "fixed", f"stored series was off by up to {math.exp(worst)-1:+.1%}; {added:+d} bars"
    return "ok", f"{added:+d} bars, from {day(s['t'][0])}"


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start", default="2023-11-27")
    ap.add_argument("--only", nargs="*", default=None)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--pause", type=float, default=0.3)
    ap.add_argument("--mode", choices=["refresh", "prepend"], default="refresh",
                    help="refresh: replace each daily series with one consistent "
                         "download (default); prepend: only add bars before the first")
    args = ap.parse_args()

    start_ts = int(datetime.strptime(args.start, "%Y-%m-%d")
                   .replace(tzinfo=timezone.utc).timestamp())
    files = sorted(f for f in os.listdir(DATA) if f.endswith(".json"))
    if args.only:
        want = {o.upper() for o in args.only}
        files = [f for f in files if f[:-5].upper() in want]
    print(f"-> {len(files)} US files, {args.mode} daily history from {args.start}", flush=True)

    tally: dict[str, int] = {}
    rejects = []
    with futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        fn = refresh if args.mode == "refresh" else backfill
        jobs = {pool.submit(fn, os.path.join(DATA, f), start_ts, args.pause): f
                for f in files}
        for n, fut in enumerate(futures.as_completed(jobs), 1):
            f = jobs[fut]
            try:
                status, detail = fut.result()
            except Exception as exc:
                status, detail = "error", f"{type(exc).__name__}: {exc}"
            tally[status] = tally.get(status, 0) + 1
            if status in ("reject", "error", "fixed", "stale"):
                rejects.append((f[:-5], detail))
            if n % 250 == 0 or status in ("reject", "error"):
                print(f"[{n:>5}/{len(files)}] {status:<6} {f[:-5]:<8} {detail}  {tally}",
                      flush=True)
    print(f"\n-> done {tally}")
    for sym, why in rejects:
        print(f"   {sym:<8} {why}")


if __name__ == "__main__":
    main()

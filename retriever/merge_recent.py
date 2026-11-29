#!/usr/bin/env python3
"""
Merge a short recent capture into the stored fund files.

The full retriever rewrites a fund's whole history. When the feed is
throttled and only a few weeks are missing, that is wasteful and risky —
re-fetching two years to add ten days invites losing what already works. This
takes a capture covering only the recent window and splices it on.

Rules that keep the result honest:

  * Observations are keyed by timestamp. An existing bar is *replaced* by the
    newer one (the feed restates adjusted closes after a distribution), and
    new bars are appended. Nothing is deleted.
  * Adjusted close is carried through. Splicing a raw close onto an adjusted
    history would put a fake gap at the join on any fund that paid a
    distribution in between.
  * A fund whose capture does not overlap its stored history at all is
    skipped rather than spliced across a hole.

    python3 retriever/merge_recent.py [raw/us_recent.json] [--market us]
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from resample import round_price  # noqa: E402

ROOT = os.path.dirname(HERE)
DATA = os.path.join(ROOT, "web", "data")


def load_capture(path: str) -> list[dict]:
    blob = open(path, encoding="utf-8").read()
    if blob.startswith("b="):
        blob = blob[2:]
    return json.loads(blob)


def rows_from(entry: dict) -> dict[int, tuple]:
    """timestamp -> (o,h,l,c,v,a), nulls dropped."""
    out: dict[int, tuple] = {}
    t = entry["t"]
    adj = entry.get("a") or []
    for i, ts in enumerate(t):
        def at(key):
            seq = entry.get(key) or []
            return seq[i] if i < len(seq) else None
        c = at("c")
        if c is None:
            continue
        o, h, l = at("o"), at("h"), at("l")
        o = c if o is None else o
        h = max(o, c) if h is None else h
        l = min(o, c) if l is None else l
        a = adj[i] if i < len(adj) and adj[i] is not None else c
        out[int(ts)] = (round_price(float(o)), round_price(float(h)),
                        round_price(float(l)), round_price(float(c)),
                        int(at("v") or 0), round_price(float(a)))
    return out


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    market = "us"
    if "--market" in sys.argv:
        market = sys.argv[sys.argv.index("--market") + 1]
    path = args[0] if args else os.path.join(HERE, "raw", "us_recent.json")

    entries = load_capture(path)
    folder = os.path.join(DATA, market)
    print(f"-> {len(entries)} captured series -> {folder}")

    updated = added = skipped = untouched = 0
    newest_before, newest_after = set(), set()

    for e in entries:
        sym = e["sym"]
        dest = os.path.join(folder, f"{sym}.json")
        if not os.path.exists(dest):
            skipped += 1
            continue
        with open(dest, encoding="utf-8") as fh:
            rec = json.load(fh)
        s = (rec.get("series") or {}).get("1d")
        if not s or not s.get("t"):
            skipped += 1
            continue

        have = {int(ts): (s["o"][i], s["h"][i], s["l"][i], s["c"][i],
                          s["v"][i], (s.get("a") or s["c"])[i])
                for i, ts in enumerate(s["t"])}
        fresh = rows_from(e)
        if not fresh:
            untouched += 1
            continue
        if not (set(have) & set(fresh)) and min(fresh) > max(have) + 20 * 86400:
            # No overlap and a wide gap: splicing would invent a straight
            # line across weeks the feed never reported.
            skipped += 1
            continue

        newest_before.add(max(have))
        before_n = len(have)
        have.update(fresh)
        newest_after.add(max(have))

        ts_sorted = sorted(have)
        s["t"] = ts_sorted
        for j, key in enumerate(("o", "h", "l", "c", "v", "a")):
            s[key] = [have[ts][j] for ts in ts_sorted]

        rec["series"]["1d"] = s
        rec["fetchedAt"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with open(dest, "w", encoding="utf-8") as fh:
            json.dump(rec, fh, separators=(",", ":"), ensure_ascii=False)

        if len(have) > before_n:
            added += 1
        updated += 1

    def d(ts):
        return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")

    print(f"-> {updated} files updated ({added} gained new bars), "
          f"{skipped} skipped, {untouched} unchanged")
    if newest_before and newest_after:
        print(f"   newest bar: {d(max(newest_before))} -> {d(max(newest_after))}")
    print("   now run: python3 retriever/fetch_etfs.py --rebuild-manifest")


if __name__ == "__main__":
    main()

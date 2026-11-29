#!/usr/bin/env python3
"""
Reference series: the exchange rate and the market indices.

The fund files answer "what did this fund do". Portfolio accounting needs two
more things that no fund file carries:

  * USD/TRY — the portfolio is valued in lira, so every US holding has to be
    converted at the rate that applied on the day of the decision. Without
    this the accounting is simply wrong, and currency moves get silently
    booked as skill.
  * BIST 100 / S&P 500 — the market yardsticks a strategy is read against.

Input is a browser-bridge capture (`raw/refs.json`); output is one file per
series under `web/data/ref/`, in the same columnar shape the fund files use.

    python3 retriever/build_refs.py
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from resample import round_price  # noqa: E402

OUT = os.path.normpath(os.path.join(HERE, "..", "web", "data", "ref"))

# Yahoo symbol -> the identity we store it under. Duplicates of the same
# series (TRY=X mirrors USDTRY=X, ^SPX mirrors ^GSPC) are deliberately left
# out: two names for one series invites using both and double counting.
WANTED = {
    "USDTRY=X": dict(id="USDTRY", kind="fx", name="US Dollar / Turkish Lira",
                     quote="TRY", base="USD"),
    "XU100.IS": dict(id="XU100", kind="index", name="BIST 100", quote="TRY",
                     market="TR"),
    "XU030.IS": dict(id="XU030", kind="index", name="BIST 30", quote="TRY",
                     market="TR"),
    "^GSPC":    dict(id="GSPC", kind="index", name="S&P 500", quote="USD",
                     market="US"),
}
MIN_BARS = 30


def columnar(entry: dict) -> dict | None:
    """Drop null-padded rows and keep adjusted close when the feed gives one."""
    t, o, h, l, c, v, a = [], [], [], [], [], [], []
    stamps = entry["t"]
    adj = entry.get("a") or []
    for i, ts in enumerate(stamps):
        def at(key, seq=None):
            seq = entry.get(key) or [] if seq is None else seq
            return seq[i] if i < len(seq) else None

        close = at("c")
        if close is None:
            continue
        op, hi, lo = at("o"), at("h"), at("l")
        op = close if op is None else op
        hi = max(op, close) if hi is None else hi
        lo = min(op, close) if lo is None else lo
        ac = adj[i] if i < len(adj) and adj[i] is not None else close

        t.append(int(ts))
        o.append(round_price(float(op)))
        h.append(round_price(float(hi)))
        l.append(round_price(float(lo)))
        c.append(round_price(float(close)))
        a.append(round_price(float(ac)))
        v.append(int(at("v") or 0))
    if len(t) < MIN_BARS:
        return None
    return {"t": t, "o": o, "h": h, "l": l, "c": c, "v": v, "a": a}


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "raw", "refs.json")
    blob = open(path, encoding="utf-8").read()
    if blob.startswith("b="):
        blob = blob[2:]
    entries = json.loads(blob)

    os.makedirs(OUT, exist_ok=True)
    index = {}
    for e in entries:
        spec = WANTED.get(e["sym"])
        if not spec:
            continue
        series = columnar(e)
        if not series:
            print(f"   skip {e['sym']}: fewer than {MIN_BARS} usable bars")
            continue
        rec = {
            **{k: v for k, v in spec.items() if k != "id"},
            "id": spec["id"],
            "symbol": e["sym"],
            "fetchedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "bars": len(series["t"]),
            "firstDate": datetime.fromtimestamp(series["t"][0], timezone.utc).strftime("%Y-%m-%d"),
            "lastDate": datetime.fromtimestamp(series["t"][-1], timezone.utc).strftime("%Y-%m-%d"),
            "series": {"1d": series},
        }
        dest = os.path.join(OUT, spec["id"] + ".json")
        with open(dest, "w", encoding="utf-8") as fh:
            json.dump(rec, fh, separators=(",", ":"), ensure_ascii=False)
        index[spec["id"]] = {k: rec[k] for k in
                             ("id", "symbol", "kind", "name", "quote", "bars",
                              "firstDate", "lastDate")}
        print(f"   ok {spec['id']:<8} {rec['bars']:>4} bar  "
              f"{rec['firstDate']} → {rec['lastDate']}  {os.path.getsize(dest)/1024:6.1f} KB")

    with open(os.path.join(OUT, "index.json"), "w", encoding="utf-8") as fh:
        json.dump({"generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                   "series": index}, fh, indent=1, ensure_ascii=False)
    print(f"-> {len(index)} reference series in {OUT}")


if __name__ == "__main__":
    main()

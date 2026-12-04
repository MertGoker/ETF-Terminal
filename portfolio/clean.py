"""
Repairing price series before anything is measured on them.

TEFAS publishes raw NAV per unit with no adjustment factor. When a fund
consolidates or splits its units the published figure changes by that
factor overnight, and a naive return calculation reads a 1:170 unit change
as a 16,900% gain. Three Azimut funds do exactly this on 2025-06-25; an
equal-weight portfolio holding one of them shows a 170x profit that never
existed, and the backtest looks spectacular for entirely fictional reasons.

Yahoo's adjusted close handles ordinary US splits, but not every corporate
action, and a handful of funds still carry bad prints.

Two different faults, two different repairs:

  redenomination   the level shifts and *stays* shifted. The series is
                   continuous again once every earlier observation is
                   rescaled by the same factor — the standard split
                   adjustment. No return is invented or destroyed; the
                   jump day simply returns ~0, which is what happened
                   economically.

  bad print        one observation is wrong and the next one is back where
                   it was. Nothing can be rescaled; the observation is
                   removed and the gap left for the caller to handle.

The threshold is deliberately loose. A leveraged fund can legitimately move
30% in a day and a crypto product more; ±150% in one session is not a
return any of these instruments can produce.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

# A day's move beyond this is treated as suspect, not as a return.
JUMP = np.log(2.5)          # ±150%
# After a redenomination the level stays changed; after a bad print it comes
# back. This is how far ahead we look to tell them apart.
REVERT_WINDOW = 3
REVERT_TOL = 0.35           # within 35% of the old level counts as "came back"

# Unadjusted splits sit below JUMP: a 1-for-2 reverse split reads as +100%,
# a 2-for-1 split as -50%. Those are caught by shape instead of size -- a
# move that lands within 1% of a common split ratio. Leveraged daily funds
# are exempt because a 2x product genuinely can halve in a day.
SPLIT_MIN = np.log(1.6)
SPLIT_RATIOS = np.log(np.array([2, 3, 4, 5, 8, 10, 20, 1/2, 1/3, 1/4, 1/5, 1/8, 1/10, 1/20]))
SPLIT_TOL = 0.01


@dataclass
class Anomaly:
    date: pd.Timestamp
    kind: str                # "redenomination" | "bad_print"
    factor: float            # the level change observed
    symbol: str = ""

    def as_dict(self) -> dict:
        return {"symbol": self.symbol, "date": str(self.date.date()),
                "kind": self.kind, "factor": round(self.factor, 4)}


def find_anomalies(s: pd.Series, symbol: str = "", splits: bool = True) -> list[Anomaly]:
    """Locate suspect observations and classify each one."""
    s = s.dropna()
    if len(s) < 10:
        return []
    lr = np.log(s / s.shift(1)).dropna()
    out: list[Anomaly] = []
    suspect = lr.abs() > JUMP
    if splits:
        near = np.min(np.abs(lr.to_numpy()[:, None] - SPLIT_RATIOS[None, :]), axis=1)
        suspect |= (lr.abs() > SPLIT_MIN) & (near < SPLIT_TOL)
    for date, v in lr[suspect].items():
        pos = s.index.get_loc(date)
        if pos == 0 or pos >= len(s):
            continue
        before = float(s.iloc[pos - 1])
        at = float(s.iloc[pos])
        after = s.iloc[pos + 1: pos + 1 + REVERT_WINDOW]
        factor = at / before if before > 0 else np.nan

        came_back = False
        if len(after) and before > 0:
            rel = (after / before - 1.0).abs().min()
            came_back = bool(rel < REVERT_TOL)

        out.append(Anomaly(date=date, symbol=symbol, factor=float(factor),
                           kind="bad_print" if came_back else "redenomination"))
    return out


def repair(s: pd.Series, symbol: str = "", splits: bool = True
           ) -> tuple[pd.Series, list[Anomaly]]:
    """
    Return a corrected series and the list of what was corrected.

    Redenominations are applied oldest-first so that two of them in the same
    series compose correctly.
    """
    found = find_anomalies(s, symbol, splits=splits)
    if not found:
        return s, []

    fixed = s.copy()
    for a in found:
        if a.kind == "bad_print":
            fixed.loc[a.date] = np.nan
        else:
            # Rescale everything before the jump so the level is continuous.
            if np.isfinite(a.factor) and a.factor > 0:
                fixed.loc[fixed.index < a.date] *= a.factor
    return fixed, found


def repair_frame(px: pd.DataFrame, verbose: bool = True,
                 split_exempt: set[str] | frozenset[str] = frozenset()
                 ) -> tuple[pd.DataFrame, list[Anomaly]]:
    """Repair a whole panel, reporting what was touched."""
    out = {}
    log: list[Anomaly] = []
    for col in px.columns:
        fixed, found = repair(px[col], symbol=col, splits=col not in split_exempt)
        out[col] = fixed
        log.extend(found)
    frame = pd.DataFrame(out, index=px.index)

    if verbose and log:
        redo = [a for a in log if a.kind == "redenomination"]
        bad = [a for a in log if a.kind == "bad_print"]
        print(f"   repaired {len(redo)} redenomination(s) and dropped "
              f"{len(bad)} bad print(s) across {len({a.symbol for a in log})} funds")
        for a in sorted(redo, key=lambda x: -abs(np.log(max(x.factor, 1e-9))))[:5]:
            print(f"     {a.symbol:<12} {a.date.date()}  x{a.factor:,.1f}")
    return frame, log

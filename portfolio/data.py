"""
Point-in-time price data for the portfolio engine.

Everything the strategies see passes through this module, and it is built so
that looking into the future is not merely discouraged but structurally
awkward: a strategy is handed an `AsOf` view, which owns a hard cutoff and
refuses to return a single observation stamped after it.

Three things happen here that the raw fund files do not do:

  * **One currency.** The portfolio is valued in lira. Every US fund price is
    multiplied by the USD/TRY rate *of that same day*, so currency moves land
    in the return series where they belong instead of being quietly booked as
    skill. The rate is forward-filled across days the FX market was shut but
    an exchange was open -- never back-filled, which would be future data.

  * **Total return, not price.** US funds carry an adjusted close that folds
    in distributions; TEFAS publishes NAV, which is already cum-distribution.
    Using raw close for one and NAV for the other would understate US returns
    by the dividend yield.

  * **Honest listing dates.** A fund that had not yet listed, or had stopped
    reporting, is absent from the panel on those dates rather than being
    filled with a flat line that a momentum screen would read as "stable".

The JSON files are slow to read 8,000 at a time, so `build_panel` writes a
compact `.npz` cache; everything downstream loads that.
"""
from __future__ import annotations

import glob
import json
import os
import time
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "web", "data")
REF = os.path.join(DATA, "ref")
CACHE = os.path.join(ROOT, "portfolio", "_cache")

BASE_CCY = "TRY"


# --------------------------------------------------------------------------
# building the panel
# --------------------------------------------------------------------------
def _series_frame(path: str) -> tuple[str, pd.Series, pd.Series, dict] | None:
    """One fund file -> (symbol, total-return series, volume series, meta)."""
    try:
        with open(path, encoding="utf-8") as fh:
            rec = json.load(fh)
    except Exception:
        return None
    s = (rec.get("series") or {}).get("1d")
    if not s or not s.get("t"):
        return None

    # Adjusted close where the feed supplies one, close otherwise. TEFAS
    # publishes NAV in the close field and no adjusted series, which is the
    # correct total-return figure for a fund.
    px = s.get("a") or s.get("c")
    if not px:
        return None

    # Each bar is labelled with the calendar date *of its own exchange*.
    # The fund files store a UTC instant plus the venue's offset, and TEFAS
    # NAVs are stamped at local midnight -- 21:00 UTC the evening before.
    # Normalising that instant in UTC filed every Turkish price one day
    # early: Monday's NAV landed on Sunday, Friday's on Thursday, and the
    # index grew Sunday rows holding only Turkish data and Friday rows
    # holding only US data. Decisions then fell on Friday, fills on Sunday,
    # and the US leg filled at the Friday close it had just ranked on.
    # Shifting into local time before taking the date fixes all of it; US
    # bars (13:30 UTC, morning in New York) land on the same date either way.
    offset = int(rec.get("gmtoffset") or 0)
    idx = pd.to_datetime(np.asarray(s["t"], dtype="int64") + offset,
                         unit="s", utc=True).normalize()
    close = pd.Series(np.asarray(px, dtype="float64"), index=idx)
    close = close[close > 0]
    close = close[~close.index.duplicated(keep="last")]
    if close.empty:
        return None

    vol = pd.Series(np.asarray(s.get("v") or [0] * len(s["t"]), dtype="float64"), index=idx)
    vol = vol[~vol.index.duplicated(keep="last")].reindex(close.index).fillna(0.0)

    meta = {
        "symbol": rec.get("display") or rec.get("symbol"),
        "name": rec.get("name"),
        "market": rec.get("market"),
        "currency": rec.get("currency"),
        "category": rec.get("category"),
        "theme": rec.get("theme"),
        "priceType": rec.get("priceType") or ("nav" if rec.get("market") == "TR" else "close"),
    }
    return meta["symbol"], close, vol, meta


def load_reference() -> dict[str, pd.Series]:
    """FX and index series, keyed by id, as total-return where available."""
    out: dict[str, pd.Series] = {}
    for path in sorted(glob.glob(os.path.join(REF, "*.json"))):
        if os.path.basename(path) == "index.json":
            continue
        with open(path, encoding="utf-8") as fh:
            rec = json.load(fh)
        s = rec["series"]["1d"]
        idx = pd.to_datetime(np.asarray(s["t"], dtype="int64"), unit="s", utc=True).normalize()
        ser = pd.Series(np.asarray(s.get("a") or s["c"], dtype="float64"), index=idx)
        ser = ser[~ser.index.duplicated(keep="last")]
        out[rec["id"]] = ser[ser > 0]
    return out


def build_panel(markets=("us", "tr"), min_bars: int = 120, verbose: bool = True) -> str:
    """
    Read every fund file, convert to lira, and cache an aligned panel.

    Returns the cache path. Funds with fewer than `min_bars` observations are
    dropped: nothing downstream can estimate a trend or a variance from less,
    and keeping them only invites divide-by-almost-zero noise in the ranking.
    """
    t0 = time.time()
    os.makedirs(CACHE, exist_ok=True)
    ref = load_reference()
    if "USDTRY" not in ref:
        raise SystemExit("USDTRY reference series missing — run retriever/build_refs.py")
    fx = ref["USDTRY"]

    closes: dict[str, pd.Series] = {}
    vols: dict[str, pd.Series] = {}
    metas: dict[str, dict] = {}
    skipped = 0

    for mk in markets:
        files = sorted(glob.glob(os.path.join(DATA, mk, "*.json")))
        if verbose:
            print(f"-> {mk.upper()}: {len(files)} files")
        for path in files:
            got = _series_frame(path)
            if got is None:
                skipped += 1
                continue
            sym, close, vol, meta = got
            if len(close) < min_bars:
                skipped += 1
                continue
            key = f"{meta['market']}:{sym}"
            closes[key] = close
            vols[key] = vol
            metas[key] = meta

    if not closes:
        raise SystemExit("no usable fund series found")

    px = pd.DataFrame(closes).sort_index()
    vl = pd.DataFrame(vols).reindex_like(px)

    # Unit redenominations are reported by the feed as price changes. Left
    # alone, a 1:170 consolidation reads as a 16,900% gain and any portfolio
    # that happened to hold it looks brilliant for no reason.
    from .clean import repair_frame
    lev = {k for k, m in metas.items()
           if "leveraged" in f"{m.get('category', '')} {m.get('theme', '')}".lower()
           or "inverse" in f"{m.get('theme', '')}".lower()}
    px, anomalies = repair_frame(px, verbose=verbose, split_exempt=lev)

    # Lira conversion. Forward-fill only: the rate that applied on a day the
    # FX market was closed is the last one that actually traded, never the
    # next one, which would not have been known.
    fx_aligned = fx.reindex(px.index).ffill()
    usd_cols = [c for c in px.columns if metas[c]["currency"] == "USD"]
    if usd_cols:
        px[usd_cols] = px[usd_cols].mul(fx_aligned, axis=0)
    # Rows before the first known rate cannot be valued in lira at all. Every
    # saved array has to be cut to the same surviving index, or the cache
    # reloads with mismatched lengths.
    keep = fx_aligned.notna()
    px = px.loc[keep]
    vl = vl.reindex(px.index)
    fx_aligned = fx_aligned.loc[px.index]
    dropped = int((~keep).sum())
    if dropped and verbose:
        print(f"   {dropped} day(s) dropped: no USD/TRY rate that far back. "
              f"Extend the FX series to keep them.")

    meta_df = pd.DataFrame.from_dict(metas, orient="index")
    meta_df.index.name = "key"

    with open(os.path.join(CACHE, "repairs.json"), "w", encoding="utf-8") as fh:
        json.dump([a.as_dict() for a in anomalies], fh, indent=1)

    path = os.path.join(CACHE, "panel.npz")
    np.savez_compressed(
        path,
        # Stated in seconds on both sides. pandas 3 carries a real
        # resolution on a DatetimeIndex, so `asi8` returns whatever unit the
        # index happens to hold -- seconds here, nanoseconds elsewhere -- and
        # reading it back without saying which silently lands in 1970.
        dates=(px.index.tz_convert("UTC").tz_localize(None)
                 .astype("datetime64[s]").astype("int64")),
        keys=np.array(px.columns, dtype=object),
        prices=px.to_numpy(dtype="float64"),
        volumes=vl.to_numpy(dtype="float64"),
        fx=fx_aligned.to_numpy(dtype="float64"),
    )
    meta_df.to_json(os.path.join(CACHE, "meta.json"), orient="index")
    for name, ser in ref.items():
        ser.rename(name).to_frame().to_json(
            os.path.join(CACHE, f"ref_{name}.json"), orient="index", date_format="iso")

    if verbose:
        print(f"-> panel {px.shape[0]} days x {px.shape[1]} funds "
              f"({skipped} skipped) in {time.time()-t0:.1f}s -> {path}")
        print(f"   {px.index[0].date()} .. {px.index[-1].date()}  base={BASE_CCY}")
    return path


# --------------------------------------------------------------------------
# point-in-time access
# --------------------------------------------------------------------------
class LookaheadError(RuntimeError):
    """Raised when something asks a point-in-time view for future data."""


@dataclass(frozen=True)
class AsOf:
    """
    Everything that was knowable on `cutoff`, and nothing else.

    A strategy receives one of these and has no reference to the full panel,
    so a look-ahead bug has to be written deliberately rather than by
    forgetting a slice. The frames handed out are already truncated; the
    accessors re-check the bound so that a caller passing its own dates still
    cannot reach past it.
    """
    cutoff: pd.Timestamp
    prices: pd.DataFrame          # TRY, total-return basis, index <= cutoff
    volumes: pd.DataFrame
    fx: pd.Series                 # USD/TRY, index <= cutoff
    meta: pd.DataFrame

    # -- guards ------------------------------------------------------------
    def _check(self, when: pd.Timestamp) -> pd.Timestamp:
        when = pd.Timestamp(when)
        if when.tzinfo is None:
            when = when.tz_localize("UTC")
        if when > self.cutoff:
            raise LookaheadError(
                f"asked for {when.date()} from a view cut at {self.cutoff.date()}")
        return when

    # -- views -------------------------------------------------------------
    def window(self, days: int, end: pd.Timestamp | None = None) -> pd.DataFrame:
        """The last `days` observations up to `end` (default: the cutoff)."""
        end = self.cutoff if end is None else self._check(end)
        return self.prices.loc[:end].tail(days)

    def returns(self, days: int, end: pd.Timestamp | None = None,
                log: bool = False) -> pd.DataFrame:
        px = self.window(days + 1, end)
        r = np.log(px / px.shift(1)) if log else px.pct_change()
        return r.iloc[1:]

    def aligned_returns(self, days: int, keys: list[str],
                        min_coverage: float = 0.6,
                        end: pd.Timestamp | None = None) -> pd.DataFrame:
        """
        A fully populated return matrix across both markets.

        New York and Istanbul keep different calendars, so on any given day
        part of the panel did not trade. Dropping every row with a gap
        removes the entire window; leaving the gaps in makes covariance
        uncomputable. Both are wrong.

        What happens instead: prices are carried forward onto the shared
        index, so a market being shut reads as "the position did not change
        value in its own currency" — which is what actually happened, and
        the lira value still moves because the FX conversion already applied
        that day's rate. Days on which fewer than `min_coverage` of the
        selected funds genuinely traded are then dropped, because those are
        single-market holidays whose zeros would understate covariance.
        """
        end = self.cutoff if end is None else self._check(end)
        keys = [k for k in keys if k in self.prices.columns]
        if not keys:
            return pd.DataFrame()

        raw = self.prices.loc[:end, keys]
        traded = raw.notna()
        # Enough trailing rows to still have `days` returns after filtering.
        raw = raw.tail(int(days * 2.2) + 10)
        traded = traded.loc[raw.index]

        live = traded.mean(axis=1) >= min_coverage
        px = raw.ffill().loc[live]
        # Trim to the window actually wanted *before* rejecting funds. Judging
        # completeness over the padded lookback threw out every fund that
        # listed part-way through it, which quietly shrank a twenty-name
        # shortlist to eleven.
        px = px.tail(days + 1)
        px = px.dropna(axis=1, how="any")
        if px.empty or px.shape[0] < 3:
            return pd.DataFrame()
        return px.pct_change().iloc[1:]

    def last(self, when: pd.Timestamp | None = None) -> pd.Series:
        """Most recent price per fund at or before `when`."""
        when = self.cutoff if when is None else self._check(when)
        return self.prices.loc[:when].ffill().iloc[-1]

    def history_length(self, when: pd.Timestamp | None = None) -> pd.Series:
        when = self.cutoff if when is None else self._check(when)
        return self.prices.loc[:when].notna().sum()

    def adv(self, days: int = 60) -> pd.Series:
        """Average daily volume over the trailing window, in units."""
        return self.volumes.loc[:self.cutoff].tail(days).mean()

    # -- selection ---------------------------------------------------------
    def eligible(self, min_history: int = 252, min_adv: float = 0.0,
                 markets: tuple[str, ...] = ("US", "TR"),
                 exclude_leveraged: bool = True,
                 investable_only: bool = True,
                 max_per_market: int | None = None) -> list[str]:
        """
        Funds a decision taken today is allowed to consider.

        Eligibility is recomputed at every decision from that date's view, so
        a fund that had not listed yet simply is not here — the backtest never
        gets to pick a winner that did not exist at the time.
        """
        hist = self.history_length()
        keep = hist[hist >= min_history].index

        meta = self.meta.loc[meta_index(self.meta, keep)]
        keep = meta.index[meta["market"].isin(markets)]

        if exclude_leveraged:
            # Leveraged and inverse products compound daily; holding them for
            # a week means something different from what their name implies,
            # and momentum on them mostly measures their own decay.
            cat = self.meta.loc[keep, "category"].fillna("")
            name = self.meta.loc[keep, "name"].fillna("").str.lower()
            bad = (cat.eq("Leveraged & Volatility")
                   | name.str.contains(r"\b[23]x\b|ultra|inverse|bear |short ", regex=True))
            keep = keep[~bad.to_numpy()]

        if investable_only:
            # Turkish fund law splits the universe by who may buy it. A
            # *serbest fon* is a hedge fund sold only to qualified investors
            # (an asset test an ordinary investor does not meet), and an
            # *özel fon* is created for a named group and closed to everyone
            # else. Both publish NAV to TEFAS and both therefore look like
            # ordinary candidates here — but a portfolio that holds them is
            # not one anybody could have run. They are excluded so the
            # backtest describes a reachable strategy.
            nm = self.meta.loc[keep, "name"].fillna("").str.upper()
            closed = nm.str.contains("SERBEST|ÖZEL", regex=True)
            is_tr = self.meta.loc[keep, "market"].eq("TR").to_numpy()
            keep = keep[~(closed.to_numpy() & is_tr)]

        # A fund priced below a tenth of its own peak is not a candidate. Some
        # TEFAS series slide to a NAV no open-ended fund quotes -- BDI runs
        # 0.577 to 0.000004 over a few weeks -- without any single day moving
        # far enough for clean.py to call it a redenomination. Judged only on
        # prices up to the cutoff, so a fund is excluded from the day its
        # collapse is visible and not one day earlier.
        if len(keep):
            hist_px = self.prices.loc[:self.cutoff, keep]
            peak = hist_px.max()
            now = hist_px.ffill().iloc[-1]
            collapsed = (now / peak) < 0.10
            keep = keep[~collapsed.reindex(keep).fillna(False).to_numpy()]

        if min_adv > 0:
            a = self.adv().reindex(keep).fillna(0.0)
            # TEFAS reports no volume, so a volume floor would delete the
            # whole Turkish side. It applies to quoted markets only.
            is_tr = self.meta.loc[keep, "market"].eq("TR").to_numpy()
            keep = keep[(a.to_numpy() >= min_adv) | is_tr]

        if max_per_market:
            out: list[str] = []
            for mk in markets:
                sub = [k for k in keep if self.meta.at[k, "market"] == mk]
                out.extend(sub[:max_per_market])
            keep = pd.Index(out)

        return list(keep)


def meta_index(meta: pd.DataFrame, keys) -> list[str]:
    return [k for k in keys if k in meta.index]


class PriceBook:
    """The full panel. Hands out `AsOf` views; strategies never see this."""

    def __init__(self, prices: pd.DataFrame, volumes: pd.DataFrame,
                 fx: pd.Series, meta: pd.DataFrame, ref: dict[str, pd.Series]):
        self.prices = prices
        self.volumes = volumes
        self.fx = fx
        self.meta = meta
        self.ref = ref

    # -- construction ------------------------------------------------------
    @classmethod
    def load(cls, rebuild: bool = False) -> "PriceBook":
        path = os.path.join(CACHE, "panel.npz")
        if rebuild or not os.path.exists(path):
            build_panel()
        z = np.load(path, allow_pickle=True)
        idx = pd.to_datetime(z["dates"], unit="s", utc=True)
        keys = list(z["keys"])
        prices = pd.DataFrame(z["prices"], index=idx, columns=keys)
        volumes = pd.DataFrame(z["volumes"], index=idx, columns=keys)
        fx = pd.Series(z["fx"], index=idx)
        meta = pd.read_json(os.path.join(CACHE, "meta.json"), orient="index")
        ref = load_reference()
        return cls(prices, volumes, fx, meta, ref)

    # -- access ------------------------------------------------------------
    def rebase(self, currency: str) -> "PriceBook":
        """
        The same panel expressed in another currency.

        The stored panel is in lira. Dividing by the same USD/TRY series
        that built it returns US funds to their native dollar prices exactly
        and restates Turkish funds in dollars — which is what a dollar-based
        investor holding them would have experienced. Used to run the
        identical algorithm under a different risk-free rate without
        rebuilding anything.
        """
        if currency.upper() == BASE_CCY:
            return self
        if currency.upper() != "USD":
            raise ValueError(f"only {BASE_CCY} and USD are available")
        fx = self.fx.replace(0.0, np.nan).ffill()
        return PriceBook(self.prices.div(fx, axis=0), self.volumes,
                         fx, self.meta, self.ref)

    def as_of(self, when) -> AsOf:
        when = pd.Timestamp(when)
        if when.tzinfo is None:
            when = when.tz_localize("UTC")
        sl = self.prices.index <= when
        return AsOf(cutoff=when,
                    prices=self.prices.loc[sl],
                    volumes=self.volumes.loc[sl],
                    fx=self.fx.loc[sl],
                    meta=self.meta)

    def decision_dates(self, start, end, weekday: int = 4) -> list[pd.Timestamp]:
        """
        The weekly decision calendar: one date per week, the last trading day
        on or before that weekday (default Friday). Decisions are taken on
        days the panel actually has prices for, never on a holiday the
        strategy could not have traded.
        """
        start = pd.Timestamp(start).tz_localize("UTC") if pd.Timestamp(start).tzinfo is None else pd.Timestamp(start)
        end = pd.Timestamp(end).tz_localize("UTC") if pd.Timestamp(end).tzinfo is None else pd.Timestamp(end)
        idx = self.prices.index
        idx = idx[(idx >= start) & (idx <= end)]
        if len(idx) == 0:
            return []
        picks, seen = [], set()
        for d in idx:
            key = (d.isocalendar().year, d.isocalendar().week)
            if key not in seen:
                seen.add(key)
                picks.append(key)
        out = []
        for key in picks:
            week = idx[[(d.isocalendar().year, d.isocalendar().week) == key for d in idx]]
            on_or_before = week[week.dayofweek <= weekday]
            out.append(on_or_before[-1] if len(on_or_before) else week[-1])
        return out

    def realized(self, keys, d0, d1) -> pd.Series:
        """
        Return actually realised between two decision dates.

        The backtest is allowed to know this — it is scoring a decision after
        the fact. Strategies are handed `AsOf` views and cannot reach it.
        """
        d0 = pd.Timestamp(d0); d1 = pd.Timestamp(d1)
        p0 = self.prices.loc[:d0].ffill().iloc[-1].reindex(keys)
        p1 = self.prices.loc[:d1].ffill().iloc[-1].reindex(keys)
        return (p1 / p0 - 1.0).replace([np.inf, -np.inf], np.nan)

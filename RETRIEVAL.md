# Data retrieval

How prices get from two public sources into the dashboard: what runs, what it
writes, and how to change what gets fetched.

Everything here is standard-library Python 3.9+. No packages to install, no
API keys, no accounts.

---

## 1. Quickstart

```bash
cd "~/Documents/Github/ETF Terminal"

# Türkiye — official fund registry and daily NAV
python3 retriever/tefas.py --fund-type BYF YAT --no-match

# United States — build the ticker universe, then fetch
python3 retriever/us_universe.py
python3 retriever/fetch_etfs.py --universe retriever/us_universe.json

# apply the storage policy and rebuild the index
python3 retriever/normalize.py --recategorise --history-start 2023-11-27 --drop-empty

# look at it
python3 serve.py
```

If the US step prints `HTTP 429` over and over, the provider is throttling
this IP. Skip to [§6 When the provider says 429](#6-when-the-provider-says-429).

---

## 2. Where the data comes from

| Market | Source | What it gives | Limit |
|---|---|---|---|
| **United States** | Yahoo Finance public chart endpoint | OHLC, volume **and adjusted close**, daily | ~5,771 listed ETFs |
| **United States** | Nasdaq Trader symbol directory | the ticker list itself | refreshed daily by Nasdaq |
| **Türkiye** | TEFAS (Takasbank) | one **net asset value per day** — no open/high/low, no volume | 60 months, 2,173 funds |

Both are public and keyless. Neither ships a sector, which is why there is a
classification step (§5).

**Türkiye is TEFAS only.** Borsa İstanbul market prices are deliberately not
mixed in: an ETF's market price and its NAV are different numbers (funds
trade at a premium or discount), and splicing them into one series would
produce returns that never happened.

### The TEFAS endpoints

The widely-cited `/api/DB/BindHistoryInfo` was retired with the site rebuild
and now answers `ERR-006` for everyone — that is why most TEFAS guides and
code snippets no longer work. The live routes are:

| Route | Body | Returns |
|---|---|---|
| `POST /api/funds/fonFiyatBilgiGetir` | `{"fonKodu","dil","periyod"}` | daily NAV. `periyod` is a lookback in **months**, not a date range. 60 works, 120 fails. |
| `POST /api/fund-returns/export` | `{"format","listingType","fundType","locale"}` | the fund listing as CSV |

`fundType=BYF` returns **37 exchange-traded funds** — that is the real size of
the Turkish ETF market, not a retrieval limit. `fundType=YAT` returns **2,136
open-ended mutual funds**, which do not trade on an exchange and have no
intraday price.

---

## 3. The scripts

```
retriever/
  universe.py        curated US shortlist + Borsa İstanbul candidates
  us_universe.py     the full US ETF list, from Nasdaq's symbol directory
  tefas.py           Turkish fund registry + daily NAV  (fetch AND write)
  fetch_etfs.py      US fetcher, resampling, summary stats, index writing
  resample.py        OHLCV aggregation, price rounding, payload compaction
  classify.py        category + theme rules for both markets
  normalize.py       applies the storage policy to whatever is on disk
  receiver.py        local drop box, used only by the browser fallback
  pull.html          browser-side collector, served at /pull
  build_from_raw.py  converts a browser capture into the normal data files
  run_all.sh         curated universe, staged
  run_sample.sh      a handful of funds per market
```

### Pipeline

```
 Nasdaq symbol directory          TEFAS
          │                         │
   us_universe.py              tefas.py ──────────────┐
          │                         │ (fetch + write) │
          ▼                         ▼                 │
   fetch_etfs.py  ──────────► web/data/{us,tr}/<SYM>.json
          │                         ▲                 │
     (429 fallback)                 │                 │
          ▼                         │                 │
  receiver.py + pull.html ──► build_from_raw.py ──────┘
                                    │
                                    ▼
                            normalize.py
                      (clip · round · classify · flag)
                                    │
                                    ▼
          manifest.json · market-us.json · market-tr.json · themes.json
```

---

## 4. What gets written

### Per fund — `web/data/us/SPY.json`, `web/data/tr/ZTM.json`

```jsonc
{
  "symbol": "SPY",            // "ZTM.TEFAS" for Turkish funds, see note below
  "display": "SPY",           // what the UI shows, and the file name
  "name": "State Street SPDR S&P 500 ETF Trust",
  "market": "US",             // "US" | "TR"
  "category": "Broad Market", // broad bucket
  "theme": "S&P 500",         // specific theme — the analysis unit
  "currency": "USD",
  "exchange": "NYSEArca",
  "timezone": "America/New_York",
  "gmtoffset": -14400,        // used to cut buckets in exchange-local time
  "dailySource": "feed",      // "feed" | "tefas" | "1h" (aggregated)
  "baseIntervals": ["1d"],
  "series": { "1d": { "t": [...], "o": [...], "h": [...],
                      "l": [...], "c": [...], "v": [...],
                      "a": [...] } },   // adjusted close — see below
  "stats": { "last": 778.57, "chgPct": 0.6, "ytdPct": 13.96,
             "high52": 781.62, "low52": 629.28, "avgVol": 42850000,
             "bars": 499, "firstDate": "2024-10-14", "lastDate": "2026-10-09",
             "spark": [...] }
}
```

Series are **columnar**, not a list of objects: six parallel arrays instead of
one object per bar. Same data, roughly half the bytes.

**Turkish records carry five extra fields** that US records simply do not
have — read them as absent, not false:

```jsonc
{ "priceType": "nav",              // US funds have no priceType at all
  "fundClass": "etf",              // "mutual" for open-ended funds
  "tefasCode": "ZTM",
  "tefasType": "Hisse Senedi Yoğun",
  "riskValue": 6.0,                // TEFAS risk rating, 1-7
  "dailySource": "tefas" }
```

`app.js` tests them that way: `etf.priceType === 'nav'` and
`cls.hidden = !e.fundClass`. If you add a field, absence has to stay a valid
state or every US fund breaks.

> **Turkish symbols are namespaced.** TEFAS fund codes are three letters and
> collide with US tickers — `BND` is both Vanguard Total Bond Market *and* Ak
> Portföy BIST Banka Dışı Likit 10. Stored symbols are `<CODE>.TEFAS`; the UI
> still shows the bare code.

### Index files — `web/data/`

| File | Size (gzip) | What it is |
|---|---|---|
| `manifest.json` | 2 KB | market metadata, category list, `themesByCategory` |
| `market-us.json` | 297 KB | one compact row per US fund |
| `market-tr.json` | 99 KB | one compact row per Turkish fund |
| `themes.json` | 27 KB | 152 themes with members and return distributions |

A market row carries only what the list draws, with short keys:

```jsonc
{ "s": "SPY",        // symbol
  "d": "SPY",        // display
  "n": "State Street SPDR S&P 500 ETF Trust",
  "c": "Broad Market",
  "h": "S&P 500",    // theme
  "l": 778.57,       // last
  "p": 0.6,          // day change %
  "y": 13.96,        // YTD %
  "k": "3579BDH..."  // sparkline, one character per point
  // "x": 1          // present only when the price series is flagged
}
```

Everything the instrument panel shows comes from the per-fund file, fetched
when you click. That is why opening the page costs ~345 KB and ~14 ms rather
than downloading eight thousand funds.

---

## 5. What happens to the numbers

### Price versus return

Charts draw `c`, the price that actually printed. **Every return is computed
from `a`, the adjusted close.** The two are not interchangeable: an ETF drops
by its distribution on the ex-date, so a raw price series understates a
distributing fund badly, and the error is biased by strategy rather than
random.

Measured over two years before this was fixed:

| Fund | Raw price return | Adjusted | Gap |
|---|---|---|---|
| QYLD | −1.3% | +27.7% | 29 pp |
| JEPI | −2.3% | +15.7% | 18 pp |
| HYG | −3.2% | +9.4% | 13 pp |
| SPY | +30.2% | +33.2% | 3 pp |
| ARKK | +63.0% | +63.0% | 0 |

Comparing an options-income theme against a growth theme on raw prices is
meaningless. `stats.totalReturn` records whether a fund's numbers came from
an adjusted series; TEFAS net asset values are already distribution-inclusive
for accumulating funds and carry no `a`.

Adjustment also absorbs splits below the 10× flagging threshold, which the
break detector alone would miss.

### The partial session

Retrieval runs while a market is open, so the newest bar is whatever the feed
had at that moment: present for some funds and not others, and often
internally inconsistent — an open from one snapshot, high/low/close from the
next. In one run 1,021 funds had `open > high` on that bar, and only 61% of
US funds had the bar at all, which made two funds non-comparable purely on
which batch fetched them.

`normalize.py --min-coverage 0.90` drops any trailing date held by fewer than
90% of a market's funds. Removing one such bar moved the Semiconductors
median from 16.4% to 17.3%.

### Clipping and rounding — `normalize.py`, `resample.py`

Series are clipped to `--history-start` and prices rounded to what the venue
actually quotes (2 decimals above 1,000, 4 below 1). Feeds return float noise
like `88.57000732421875`; keeping six decimals on every bar roughly doubles
the payload for digits no screen or spreadsheet ever shows.

### Resampling

Only `1d` is stored. The 1W/1M/3M/1Y steps are aggregated **in the browser**
(open = first, high = max, low = min, close = last, volume = sum), with bucket
boundaries cut in exchange-local time so a "1D" bar is a real Istanbul or New
York session rather than a UTC day straddling two of them.

Turkish ETFs are an exception on the way in: the venue feed publishes no daily
series for them, so when `fetch_etfs.py` is used for Borsa İstanbul it pulls
hourly bars and aggregates them to daily (`dailySource: "1h"`). The hourly
series is dropped before writing unless `--store-intraday` is passed.

### Classification — `classify.py`

Each fund gets a broad `category` and a specific `theme` from its official
name. Rules are ordered, and the order is the whole design:

- **Structure before asset class.** "Direxion Daily Semiconductor Bull 3X" is a
  leveraged product first and a semiconductor fund second.
- **Narrow before broad.** `Gold Miners` before `Gold`, `AI` before `Software`,
  `Long Treasuries` before `US Treasuries`.

129 themes on the US side, 23 on the Turkish. The residue is called
**`Unclassified`** — 11% of US funds, mostly one-off novelty products. It is
named that way on purpose: a bucket called "Diversified" reads as a real
strategy in a comparison, and this one should be *excluded* from them.

Two traps this layer has already hit, both fixed, both worth knowing if you
extend the rules:

- A trailing `\b` after a truncated stem can never match. `\btechnolog\b`
  fails on "technology" because the `y` is not a word boundary — it silently
  unclassified every broad tech fund including XLK.
- `ALTINCI` is the Turkish ordinal "sixth" and contains `ALTIN` (gold). Thirty
  funds with no gold exposure were sitting in the gold theme, a third of it.

### Flagging bad series

Some published prices are not returns. Two detectors run in `fetch_etfs.summarise`:

| Detector | Signature | Applies to |
|---|---|---|
| `priceBreak` | a single session steps by more than 10× in either direction | all funds |
| `collapse` | net asset value slides below 10% of its peak | TEFAS NAV funds only |

Around a hundred TEFAS funds step by a factor of ~1,900 on one shared date —
a money market fund was showing −99.9%. The collapse rule is restricted to NAV
funds on purpose: a 2x leveraged US ETF decaying 95% is doing exactly what it
says on the tin, and that is a real return.

Flagged funds get `stats.suspect` and `stats.priceBreak`, show `⚠` in the list
with a warning on the chart, and are **excluded from theme aggregates**.

They are reported, never repaired. Rescaling by the observed ratio would be
inventing a corporate action nobody confirmed.

---

## 6. When the provider says 429

Yahoo throttles cookieless clients by IP, and once tripped it stays tripped —
every server-side request returns `429` for hours. TEFAS does not do this, so
the Turkish side is unaffected.

**First, try a different network.** The block is per-IP; a phone hotspot
usually just works. Runs are resumable, so re-running costs nothing.

If that is not an option, collect the same payloads from a real browser
session, which is not throttled because it carries ordinary session cookies:

```bash
python3 retriever/receiver.py          # drop box on 127.0.0.1:8787
```

1. Open <http://127.0.0.1:8787/pull>. It reports how many funds are still
   missing and hands you a snippet.
2. Follow its instructions: open the chart URL it links to, open the browser
   console **there**, paste, Enter.
3. `python3 retriever/build_from_raw.py`

The snippet has to run **on the provider's own origin**. The chart endpoint
sends no CORS headers, so a collector served from `127.0.0.1` cannot fetch it,
and the browser blocks requests from a public https page to a private address
— which is why the capture is posted back as a form navigation rather than
`fetch`. The snippet only reads public price data and posts it to your own
local drop box.

`build_from_raw.py` writes exactly the files `fetch_etfs.py` would have.

---

## 7. Changing the scope

### More or fewer US funds

```bash
python3 retriever/us_universe.py --stats            # how many exist, by exchange
python3 retriever/us_universe.py --limit 500        # cap the list
python3 retriever/fetch_etfs.py --universe retriever/us_universe.json --limit 500
```

`us_universe.py` reads Nasdaq's directory, keeps rows flagged `ETF=Y` and
`Test Issue=N`, and drops tickers Yahoo cannot resolve (anything containing
`$`, `.` or a space). Funds the venue does not classify as an ETF are rejected
during the fetch, so over-listing is harmless.

### A specific handful

```bash
python3 retriever/fetch_etfs.py --only SPY QQQ GLD TLT
python3 retriever/tefas.py --fund-type BYF --no-match     # just the 37 ETFs
```

### Turkish scope

```bash
python3 retriever/tefas.py --fund-type BYF           # ETFs only (37)
python3 retriever/tefas.py --fund-type BYF YAT       # everything (2,173)
python3 retriever/tefas.py --universe-only --print   # list without fetching
python3 retriever/tefas.py --months 24               # shorter lookback
```

`--replace` clears `web/data/tr/` first. Without it the run **resumes**,
skipping funds already on disk — which is what you want after an interruption.

### History window

The window is applied at normalize time, so you can change it without
refetching:

```bash
python3 retriever/normalize.py --history-start 2023-01-01 --drop-empty
```

`--drop-empty` removes funds left with no bars inside the window (delisted or
dormant). Without it they are kept and reported; a fund with an empty series
used to crash the summariser, which is what that flag exists for.

Current policy starts the daily history at **2023-11-27** for both markets.
It used to be two years (`2024-10-12`), and that broke the algorithm layer:
the portfolio needs 252 trading days of history before a fund is eligible,
so with US history starting in October 2024 no US fund could be chosen
before October 2025 and a quarter of the backtest was Turkish-only by
construction. The Turkish files already reached November 2023, so the extra
year only applied to the US side. Do not clip below the backtest start
(`portfolio/run_all.py`, `START`) minus about thirteen months.

To extend stored US series without refetching everything through
`fetch_etfs.py`, use the backfill script (next section).

### Extending or repairing US history — `backfill_history.py`

```bash
python3 retriever/backfill_history.py --start 2023-11-27
```

Downloads each stored US fund's daily series once over the whole range and
replaces the stored arrays, keeping category, theme and everything else in
the file. Replacing rather than prepending is deliberate: files assembled
from an older capture plus bars merged in later (`merge_recent.py`) carried
any split in between as a one-day price move — BITO's 1-for-2 reverse split
read as +98% in a day. The December 2026 run repaired 171 of 5,752 series
(median error 3%, worst 600%). `--mode prepend` keeps the older
splice-only behaviour. HTTP 400 from the provider means the requested range
predates the fund and is not retried.

### Sub-daily data

The dashboard's smallest step is one day, so hourly bars are dropped after
being used to derive Turkish dailies. To keep them:

```bash
python3 retriever/fetch_etfs.py --intervals 1d 1h --store-intraday
```

Hourly is capped at 730 days by the provider — three years of hourly is not
available from anyone.

### Themes

Add a rule to `RULES` in `retriever/classify.py` (US) or `TR_RULES`
(Türkiye), placed **above** any broader rule it should beat, then:

```bash
python3 retriever/normalize.py --recategorise --history-start 2023-11-27
```

No refetch needed — classification runs on names already on disk.

### Going easier on the source

```bash
python3 retriever/fetch_etfs.py --workers 2 --pause 0.8
python3 retriever/tefas.py --workers 2
```

TEFAS drops connections when several requests arrive at once; `fetch_prices`
retries with a widening gap rather than recording "this fund has no data".

---

## 8. How the web app uses it

`web/app.js` never talks to a provider. It reads the four index files and the
per-fund JSON, all served as static files.

1. **Boot** — fetch `manifest.json` (2 KB gzipped: markets, categories,
   `themesByCategory`, the sparkline alphabet).
2. **Market rows** — fetch `market-us.json` for the market on screen. The other
   market loads only if you switch tabs.
3. **Render** — draw the top 250 rows of the current sort. Nobody scrolls eight
   thousand rows, they search; the footer says what is being shown.
4. **Select a fund** — fetch `web/data/<market>/<DISPLAY>.json`, resample the
   daily series to the chosen step, draw.
5. **Pick a theme** — fetch `themes.json` once, show that peer group's median,
   best and worst, and how many members were excluded for a reporting break.
6. **Export** — build the workbook from the bars on screen. The spreadsheet
   library (~880 KB) is fetched on first click, not on page load.

The contract between retriever and app is just those file shapes. Change a key
name in `write_manifest` and `app.js` has to follow — in particular the short
row keys (`s d n c h l p y k x`) and `theme`, `stats.priceBreak`, plus the
TEFAS-only `priceType` / `fundClass`, which drive the chart style, the badges
and the warnings.

### Serving it

```bash
python3 serve.py          # threaded, gzip, no caching
```

Not `python3 -m http.server`: that is single-threaded and never compresses, so
every request queues and the index downloads raw. Worse, it caches, and a
stale `app.js` against a fresh `index.html` produces errors that look like real
bugs — that cost an hour twice during this build.

---

## 9. Command reference

### `fetch_etfs.py`

| Flag | Default | Meaning |
|---|---|---|
| `--markets US TR` | both | which curated markets to retrieve |
| `--universe FILE` | — | retrieve from a `us_universe.py` / `tefas.py` list instead |
| `--limit N` | — | cap how many symbols from `--universe` |
| `--only SYM...` | — | restrict to specific tickers |
| `--intervals 1d 1h` | `1h 1d` | base resolutions to fetch this pass |
| `--store-intraday` | off | keep the hourly series in the output |
| `--history-start` | `2021-01-01` | first date of the daily series |
| `--workers N` | 5 | concurrent requests |
| `--pause SECS` | 0.3 | base delay between requests |
| `--refresh` | off | refetch intervals already stored instead of resuming |
| `--probe-candidates` | off | also try the extra BIST tickers in `universe.py` |
| `--rebuild-manifest` | off | regenerate the index from disk, no network |
| `--out DIR` | `web/data` | output directory |

### `tefas.py`

| Flag | Default | Meaning |
|---|---|---|
| `--fund-type BYF YAT` | `BYF` | `BYF` = exchange-traded, `YAT` = mutual funds |
| `--months N` | 60 | lookback in months (service maximum) |
| `--workers N` | 2 | concurrent requests |
| `--replace` | off | clear `web/data/tr/` first instead of resuming |
| `--universe-only` | off | write the fund list without fetching prices |
| `--no-match` | off | skip BIST ticker matching |
| `--print` | off | print the list |

### `normalize.py`

| Flag | Default | Meaning |
|---|---|---|
| `--history-start` | `2021-01-01` | clip every series to this date |
| `--keep 1d` | `1d` | resolutions to keep |
| `--recategorise` | off | re-derive category and theme from names |
| `--drop-empty` | off | delete funds with no bars inside the window |
| `--data DIR` | `web/data` | data directory |

### `us_universe.py`

| Flag | Meaning |
|---|---|
| `--stats` | count ETFs by exchange, write nothing |
| `--limit N` | cap the list |
| `--out FILE` | output path |

### `build_from_raw.py`

```bash
python3 retriever/build_from_raw.py              # every raw/*.json
python3 retriever/build_from_raw.py raw/u1.json  # one capture
```

---

## 10. Known limits

- **Hourly history caps at 730 days.** Not a bug in this code — the provider
  does not serve more.
- **TEFAS caps at 60 months.** `periyod=120` returns `Sistem Hatası!!`.
- **69 TEFAS funds publish 0.00 every day** and are skipped rather than charted
  at zero. 2,104 of 2,173 have usable history.
- **~79 US tickers** in the Nasdaq directory return nothing usable or are not
  classified as ETFs. 5,692 of 5,771 make it in.
- **11% of US funds are `Unclassified`.** Mostly single-name novelty products
  whose titles carry no asset-class signal.
- **Turkish funds have no intraday range.** One NAV per day means candles at
  the daily step would be flat; the dashboard offers line and area there and
  enables candles only at coarser steps, where the range is a genuine
  aggregation of daily closes.

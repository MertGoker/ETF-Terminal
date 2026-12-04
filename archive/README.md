# Archived versions

## v4-2026-11-30 — the archived starting strategy

`v4-2026-11-30/portfolio/` is the algorithm exactly as committed on
30 November 2026 (git `9f7eecb5`), the code behind Submissions 3 and 4.
It is kept unedited; only its data caches are left out to save space
(`_cache/frozen_params.json`, the GA result of that version, is kept).

### Run it on the data it was originally run on

```bash
mkdir -p /tmp/v4 && git archive 9f7eecb5 portfolio | tar -x -C /tmp/v4
cd /tmp/v4 && python3 portfolio/run_all.py
```

The commit contains its own price panel (`portfolio/_cache/panel.npz`), so
this reproduces the submitted table exactly — A3 55.22% a year, cash
47.29%. The output of that run is stored here as
`results_reproduced_on_original_data.json` and
`run_all_reproduced_on_original_data.log`.

### Compare it with the evolving version on identical data

```bash
python3 portfolio/archive_compare.py
```

Runs the archived code and the current code on the current panel, window and
budget, and writes `portfolio/_cache/archive_compare.json`. Differences are
caused only by code changes; `CHANGELOG.md` lists them.

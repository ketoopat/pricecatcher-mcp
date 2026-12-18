# PriceCatcher MCP: build plan

A daily pipeline over data.gov.my PriceCatcher (Malaysian retail prices). It feeds a public website and a remote MCP server, so people can check prices, and use them with their own AI.

Each phase ends with a **stop point**: a check to run by hand before moving on.

## What the source data looks like (checked 2026-12-11)

- **Files:** one Parquet file per month at `https://storage.data.gov.my/pricecatcher/pricecatcher_YYYY-MM.parquet`, from 2022-01 to now. The current month's file is rewritten daily.
- **Lookups:** `lookup_item.parquet` (797 items) and `lookup_premise.parquet` (3,933 shops), in the same folder.
- **Fact table:** `date, premise_code, item_code, price`. One row = one shop × one item × one day. The key was unique in all 15 months checked.
- **Missing days:** 30 days with no rows between Nov 2025 and 11 Dec 2026, incl. 1–9 Oct 2026 and 19–23 Mar 2026 (checked 2026-12-12).
- **Size:** 1.4–2.0M rows and ~2.5 MB per month; about 110M rows and 150 MB in total.
- **Weekly rhythm:** one big survey day a week (~185–215k rows, ~2,000–2,100 shops), usually Monday but it can move (Thursday 5 Nov 2026; Monday 9 Nov had 337 shops). Other days ~33–40k rows from ~1,130 shops. *(Corrected 2026-12-12: the old "~2,100 shops on Mondays" counted all of a month's Mondays together.)*
- **Coverage is uneven:** all of Selangor had ~150 shops reporting in Nov 2026, Klang 9, and Kuala Langat 2.
- **Items appear under several codes:** Grade A eggs (10 eggs, code 118) had 1 shop in Nov 2026, while the 30-egg tray (code 1109) had 1,193.
- **Restaurants and cooked food:** in the lookups, but with no prices.
- **Reporting frequency differs by shop type:** in Nov 2026, each wet-market item was reported ~15.3 times a month, supermarkets ~8.5, hypermarkets ~8.0, sundry shops (*kedai runcit*) and mini markets ~4.0.
- **The item basket shrinks over time:** 501 items in Jun 2023; 323–353 per month in 2025–2026.
- **Known problems:**
  - **Orphan items:** 17 item codes (2023, 2035, 2048, 2053, 2057, 2059, 2064, 2065, 2070, 2089–2096) have no lookup entry (corrected 2026-12-12; was "14 codes, 2053–2095"). That's 1.30–1.72% of rows every month from Nov 2025 to Dec 2026, and 0% in Jun 2023. A 2024–2026 student report (WQD7004 Group 8) found 0.97–2.56% per month.
  - **Orphan premises:** rare. The same report found 273 rows in Feb 2024 with premise code 20927, which isn't in the lookup.
  - `"Pasar Basah "` has a trailing space, next to `"Pasar Basah"`.
  - One item row is empty.
  - **High outliers look like decimal slips:** one-off reports at ~100× the median, e.g. ginger at RM6,049/kg (median RM7.99) and an egg tray at RM1,420. In Nov 2026, 418 rows were 3× or more above their item-and-state median.
  - **Low outliers look like a different pack size:** the same shop repeats them, e.g. long beans at RM0.99/kg reported 15 times (state median RM7.90). In Nov 2026, 1,189 rows from 333 shops were a third or less of their item-and-state median.
  - A blanket 1.5×IQR filter per item and state would remove 3.35% of rows (Nov 2026), including genuine promotions. Only 0.08% are 3× or more away from the median.
- **Licence:** CC BY 4.0. Credit: "Source: PriceCatcher (KPDN) via data.gov.my, CC BY 4.0".

## How it fits together

```
data.gov.my ──► 1 Ingest ──► 2 Quality gates ──► 3 Clean ──► 4 Summaries ──► 5 Publish
 (daily)        raw copy +     stop a bad load    tidy &       medians,       versioned files,
                hashes         before it spreads  model        counts         switch only if all pass
                                                                                    │
                                     ┌──────────────────────┬──────────────────────┤
                                     ▼                      ▼                      ▼
                               6 Website (Route 2)    7 Remote MCP (Route 1)   8 Monitoring
```

**Stack:**
- Pipeline: Python + DuckDB, run daily at 21:00 MYT on Aiman's Ubuntu PC (systemd timer, see `ops/`). Raw copies stay on the PC, backed up nightly to Google Drive (rclone).
- GitHub Actions (free for public repos): tests on every push, and a daily watchdog that alerts if the PC stops updating.
- Summary files: uploaded from the PC to Cloudflare from Phase 6.
- *(Changed 2026-12-12: previously "pipeline in a daily GitHub Action, summaries on R2". The PC is free and already running; R2 isn't needed before Phase 6.)*
- Website: Cloudflare (static).
- MCP: Cloudflare Workers.

**Why two routes:**
- **Route 2, an AI-friendly website:** works for every AI user today, through "Copy for AI", clean URLs and CSV downloads.
- **Route 1, a remote MCP:** works for Claude users, who add it as a custom connector. ChatGPT Business, Enterprise and Edu workspaces can add it on the web. ChatGPT Free, Plus and Pro could not, as of Dec 2026.

---

## Phase 0: Ground rules (before any code)

1. **Data contract.** One page that lists:
   - what the source provides: columns, types, update times
   - what this project promises: how fresh, the minimum number of shops behind a number, and how medians are defined

   Every later test checks against it.
2. **Attribution.** Every page, MCP answer and CSV carries the CC BY 4.0 credit line.
3. **Not official.** No government logos. A "Not affiliated with KPDN or data.gov.my" line.
4. **Accounts.** GitHub (public repo), Cloudflare, and a domain.

**Stop point:** approve the contract, especially the minimum-shops rule and the definitions.

**Done 2026-12-12:** [docs/data-contract.md](docs/data-contract.md) v1.0 approved (now v1.2). C4 (overall price level details) was decided in Phase 4 (v1.2). Remaining for Phase 0: accounts (step 4).

## Phase 1: Ingest (keep an untouched copy)

1. Each day, download the current and previous month's files and both lookups.
2. **Never edit raw files.** Store them as downloaded, with a **manifest** recording:
   - source URL
   - download time
   - server Last-Modified date
   - file size
   - row count
   - SHA-256 hash
3. **Save a dated copy of each lookup daily**, e.g. `lookup_premise/2026-12-12.parquet`. **Required from day 1:** data.gov.my only serves the current lookups, so history that isn't saved is lost for good. They do change: `lookup_premise` was last modified 2026-12-07, and `lookup_item` 2026-09-09. Cost: about 160 KB a day.
4. **Restatement check.** Hash each past day's rows. If an old price changes, the hash changes and a warning is raised.

**Stop point:** re-download any raw file, run `sha256sum` on it, and match the result against the manifest.

**Stop point passed 2026-12-12:** Aiman re-downloaded `pricecatcher_2026-11.parquet`; its SHA-256 (`3d6612c9…6108bbb7`) matched all three manifest entries.

**Built 2026-12-12** (`src/pricecatcher/ingest.py`, tests in `tests/test_ingest.py`):
- Raw copies live in `data/raw/<file>/<run time UTC>.parquet`, read-only, never overwritten.
- **Lookups:** a dated copy every run. **Price files:** a new copy only when the content changed. Last month's file usually stays the same, so it isn't copied again each day; the manifest points to the existing copy.
- A download counts only if it arrived complete (byte count matches) and opens as Parquet. Otherwise nothing is stored and the run fails (exit code 1).
- The current month's file missing (early in a month) is a warning; any other missing file is an error.
- Restatement check: one fingerprint per day in `day_hashes.jsonl`. A changed day is labelled **late_reports** if it was the latest day in the previous copy, otherwise **restated**. A day that disappears is **day_removed**.
- Months are chosen by the Malaysian date, not UTC.
- First real run: 2026-12-12 01:12 MYT. Lookup history starts here.
- Runs daily at 21:00 MYT on Aiman's Ubuntu PC (systemd user timer, `ops/`). If the PC was off, it runs when the PC is back on.
- **Backup (2026-12-12):** after each run, `ops/daily.sh` copies `data/raw/` to Google Drive (`pricecatcher-backup/raw`) with rclone, using Aiman's own Google sign-in app (`drive.file` scope, published "In production" so the login doesn't expire). Raw copies are uploaded with `--immutable`; nothing is deleted from Drive. Restore checked: a file downloaded from Drive matched its manifest SHA-256.

## Phase 2: Quality gates (a bad load never reaches users)

| Check | Type | Rule |
|---|---|---|
| Schema | Block | Exactly the expected columns and types |
| Key uniqueness | Block | `(date, premise_code, item_code)` has no duplicates |
| Nulls / bad values | Block | No null keys, price > 0, dates inside the file's month |
| Volume | Block / Warn | **Block** if a month's file has fewer rows than in the previous run. **Warn** if a state's shops over the last 28 days fall below 80% of the previous 28 days. *(Contract v1.1, 2026-12-12)* |
| Freshness | Block / Warn | **Block** only on our own failures (the latest date went backwards, the file shrank). No new source data is **source stale**: not a failure, shown on the Status page and in `data_status`, alert after 3 days. *(Decided 2026-12-12: the source skips days, up to 9 in a row.)* |
| Orphan items | Warn | Item codes with no lookup entry. Track the share of rows each month, and warn above **2.5%** (baseline 1.3–1.7%). |
| Orphan premises | Warn | Premise codes with no lookup entry (e.g. code 20927 in Feb 2024) |
| Messy text | Warn | Leading or trailing spaces, inconsistent values |
| Decimal slips | Warn | A single report **20× or more** the item's 28-day median in that state (only where the state has ≥5 shops for the item). Flagged and left out of all summaries. |
| Suspicious low shop prices | Warn | A shop whose median for an item is **a third or less** of the item's 28-day state median. Flagged and left out of "cheapest shops" (shown as "possibly a different pack size"). |
| Missing state-days | Warn | A state with no shops on a day. Labelled "expected (holiday)" if the holiday calendar lists it, "unexplained" if not. |
| Restated history | Warn | A past day's hash changed |
| Lookup edits | Warn | An existing lookup row changed since yesterday's snapshot |
| Item unit changed | Block (that item) | Same item code, different unit: hold that item's trends until reviewed |

**Holiday calendar (decided 2026-12-12):**
- national and state holidays come from the Python `holidays` library, pinned to one version
- used only to label gaps and to set what the checks expect, never in calculating a number
- Islamic dates are estimates: check them each year against the JPM gazette (kabinet.gov.my)
- a small override file holds one-off special holidays
- evidence: for Nov 2025 – 11 Dec 2026, all 362 state-days the library lists as holidays were empty in the data

**Outlier policy:**
- Raw rows are **flagged, never deleted**.
- Only the two targeted rules above keep rows out of summaries.
- **No blanket IQR filter:** it would remove ~3% of rows, including genuine promotions. Medians barely move from outliers anyway. The real risk is in rankings, and the low-price rule covers it.

**If a blocking check fails:**
- keep yesterday's published data
- mark it as stale
- send an alert

**Stop point:** feed in deliberately broken files: a duplicate row, a renamed column, a negative price. Each one must block the load.

**Stop point passed 2026-12-12:** Aiman fed real files with a duplicate row, a renamed column and a negative price through the real ingest and checks. Each was blocked (`key_uniqueness`, `schema`, `values`), and `accepted.json` stayed on the clean load throughout. Two misleading messages found on the way were fixed: ingest now prints errors that happen after a successful download, and the checks say "ingest reported N error(s)".

**Built 2026-12-12** (`src/pricecatcher/gates.py`, tests in `tests/test_gates.py`, how-to in `docs/phase2-stop-point.md`):
- Runs after each ingest (`ops/daily.sh`: ingest → checks → backup). Command: `uv run pricecatcher-gates`.
- Output in `data/quality/`: a report per run, flagged rows (`flags/<run>/slips.parquet`, `low_shops.parquet`), item holds, and `accepted.json`, the last load that passed every blocking check. **Later phases read only what `accepted.json` points at.**
- Extra blocks beyond the table: any download failed; a lookup code duplicated or missing; a run whose data is older than the accepted data (e.g. a backfill of an old month can't replace newer data).
- "Exactly on the line" counts for the outlier rules (e.g. a shop price of exactly ⅓ of the median), with a tiny rounding margin.
- **Volume per state, changed in contract v1.1 (approved 2026-12-12):** the plan said "rolling 7-day totals per state". Measured on Jan–Dec 2026, a 7-day count halves whenever a week has no big survey day (e.g. the Thaipusam Monday), giving 127 false alarms in a year. Built instead: warn when a state's shops over the **last 28 days** fall below **80%** of the 28 days before. Over the same year this never fired, even through the 9-day October outage.
- Missing state-days: a state-day below 30% of that state's usual daily shops, within the last 28 days. Holidays → "info"; others → "warn". On 11 Dec 2026 data: 33 unexplained (2–3 Dec outage × 16 states, Melaka 16 Nov), 1 holiday (Selangor 11 Dec).
- First real run (data as of 11 Dec 2026): accepted. Warnings: 33 unexplained state-day gaps, 5 messy-text problems (known: e.g. "Pasar Basah "), 7 decimal slips, 33 suspicious low shop prices.

## Phase 3: Clean and model

1. Trim text and standardise shop types.
2. Always LEFT JOIN to the lookups. Unknown items show as "Unknown item (code 2057)" rather than disappearing.
3. **Lookup history: decide from evidence, not up front.**
   - Start with the latest lookup plus a `first_seen` date per row.
   - Each day, compare the new lookup snapshot (Phase 1) with the previous one:
     - **new rows:** normal, no action
     - **edited rows** (name, district, shop type): warn
     - **an item's unit changed under the same code** (e.g. 10 → 30 eggs): **serious**, because prices before and after aren't comparable. Alert and hold that item's trends.
   - Build SCD type 2 **only if edits actually happen**. The daily snapshots make it possible to build later, with full history back to day 1.
4. **Item-activity table:** shops reporting each item in the last 28 days. Search ranks actively reported codes first.
5. **Shared bilingual glossary.** One version-controlled file that drives the website's translations, the MCP's search and the MCP's answers:
   - **Items:** item code, official BM name (kept exactly as published), English name, synonyms in both languages (chicken / ayam), and `reviewed` (yes/no).
   - **Shop types:** official BM label plus English, e.g. Pasar Basah = Wet market, Kedai Runcit = Sundry shop, Pasar Mini = Mini market, Pasar Raya / Supermarket = Supermarket, Hypermarket = Hypermarket.
   - **Key terms**, fixed before anything else is translated: median, typical range, low confidence, data as of, and so on.
   - English names are drafted with ILMU and **reviewed by hand**. A wrong name sends people to the wrong product, so check the tricky ones carefully (e.g. "SAWI PENDEK/JEPUN/SIOW PAK CHOY", "IKAN KEMBUNG KECIL/PELALING").
   - Shop names and addresses are **never translated**.

**Stop point:** trace 20 random raw rows to their cleaned rows by hand.

**Built 2026-12-12** (`src/pricecatcher/clean.py`, `glossary.py`, `text.py`; tests in `tests/test_clean.py`; how-to in `docs/phase3-stop-point.md`):
- `uv run pricecatcher-clean` rebuilds `data/clean/` nightly from **only** what `data/quality/accepted.json` points at: `prices`, `items`, `premises`, `item_activity` (Parquet) and a manifest. Not backed up: it can always be rebuilt.
- `accepted.json` now keeps **every month accepted so far** (newest copy of each), so history builds up; a run's months replace only their own entries.
- Prices keep every accepted row with values unchanged. The build **fails rather than** lose a row, duplicate a code, or leave a code unresolved; the previous tables stay in place.
- Unknown codes stay in as "Unknown item (code 2057)" / "Unknown shop (code …)" (14 item codes in Oct–Dec 2026). The empty placeholder rows (code -1) are left out.
- Text: extra spaces and line breaks tidied; shop types standardised by trimming (285 wet markets were `"Pasar Basah "`). Official item names are also kept **exactly as published** (`item_bm_published`).
- **Broken characters found and repaired** (13 values; the Phase 2 messy-text check now reports each kind):
  - 4 item names whose "≥"/"≤" lost their bytes' top bit (`b\t%` / `b\t$`), e.g. IKAN JENAHAK (≥ 1 KILOGRAM SEEKOR)
  - 5 shop names/addresses read with the wrong encoding, e.g. `CAFÃ‰` → `CAFÉ`
  - 4 shop names/addresses with Cyrillic lookalike letters, e.g. `RUNCIТ ТОВОH` → `RUNCIT TOBOH`
- `first_seen`: the date of the first lookup snapshot each code appears in (snapshots start 2026-12-12, so existing rows show that date).
- Lookup history: Phase 2 already warns on edited and removed rows and holds items whose unit changes. **No SCD2 yet**: nothing has been edited so far.
- Item activity: shops and reports per item over the last 28 days (e.g. eggs ×30 code 1109: 1,191 shops; eggs ×10 code 118: 1).
- **Glossary** in `glossary/` as three CSV files (items, shop types, terms) rather than one file, so each can be reviewed in a spreadsheet. `uv run pricecatcher-glossary-sync` adds new priced items and shop types and never changes existing rows. Filled so far: the 5 shop types (from this plan) and the English terms (credit and disclaimers from the contract). BM terms: all 14 done. Drafted with ILMU by two models (`ilmu-v3.1` and `ilmu-glm-5.3`, `scripts/translate_terms.py`), compared row by row, and chosen by Aiman on 2026-12-12 (`reviewed = yes`). GLM once produced a non-word ("Bidakaitan"), so every draft still needs a human check. English item names: all 339 drafted with ILMU on 2026-12-12 (`scripts/translate_items.py`: `ilmu-glm-5.3` in `name_en`, `ilmu-v3.1`'s version noted where it differs; 221 differ, 69 in meaning; 7 marked unsure; codes 1585 and 2003 share the same BM name and unit). Aiman reviewed 71 rows (`reviewed = yes`); Claude went through the other 268 following his choices (`reviewed = claude`: fish style, "X brand" for CAP/JENAMA, eggs, tea bags, official spellings, a few meaning fixes). Only `yes` counts as reviewed in the clean tables. **Waiting for Aiman to confirm the `claude` rows.**
- Units aren't translated: they're mostly universal sizes ("1kg", "250 g").

**Stop point passed 2026-12-12:** Aiman traced 20 random rows plus 3 tricky ones (unknown item 2053, `'Pasar Basah '` with a trailing space, `b\t%` repaired to `≥`) from the raw files to `data/clean/`. Date, shop, item and price were identical in every pair; names and shop types were tidied as expected. A full check also matched every row: 3,777,617 raw rows = 3,777,617 clean rows, 0 differences either way on date, shop, item and price.

## Phase 4: Summaries (the numbers users see)

1. **Fixed, written definitions:**
   - **"One shop, one vote":** first take each shop's median price for the item over the window, then the median and typical range (p25–p75) across shops. Otherwise frequent reporters dominate: a wet market reports each item about 4× as often as a sundry shop.
   - number of shops and number of price reports
   - time window
   - data-as-of date
   - **Never pool different items in one median.** Eggs, chicken and detergent never share a median. Every number is for one item code.
2. **Confidence rule:**

   | Shops behind the number | What users see |
   |---|---|
   | Fewer than 5 | No number: "not enough data, try the state level" |
   | 5–14 | The number, labelled **low confidence** |
   | 15 or more | The number, normal |
3. **Trends compare like with like:** the **same shops** (present in both periods) and the **same items** (codes present in both periods). Shops or items joining and leaving can't create a trend.
4. **Overall price level (e.g. "groceries are X% dearer than last year"): an item-level index.**
   - Compute each item's price change on its own, on the same shops in both periods.
   - Combine the changes across a fixed set of items with a geometric mean.
   - Never use the median of all prices: a shrinking item list can make it look flat while the prices underneath change.
5. **Shop rankings** need at least 4 reports in the window, and leave out shops flagged as suspicious low prices (Phase 2).

**Stop point (the most important one):**
- **Independent recomputation:** CI runs separate SQL directly on the raw files, and it must match the pipeline's numbers.
- **Golden answers:** about 20 frozen results from past months (e.g. Nov 2026 Petaling chicken). Past months should never change, so any difference fails the build.

**Build notes (2026-12-12):**
- `uv run pricecatcher-summarise` (`src/pricecatcher/summaries.py`) builds `data/summary/` from `data/clean/` and refuses clean tables from another accepted run. Tables: `item_prices`, `item_trends`, `price_index`, `price_index_items`, `shop_rankings`, plus `manifest.json`. Areas: national, state, district (with its state). Full precision; rounding is left to the website and MCP.
- The slip and low-price rules now live in one place (`src/pricecatcher/outliers.py`), used by both the quality checks and the summaries, so a window ending on any day gets its own flags.
- Trends: change = median of the matched shops' prices now ÷ median of the same shops' prices before − 1. Comparisons: `prev_28d` (the 28 days before) and `year_ago` (the same 28 days 52 weeks earlier, so weekdays line up). An earlier window is used only if every month it touches has an accepted file; days missing inside a month are source gaps (B3), not missing history.
- **History loaded (C9, 2026-12-12):** Nov 2025 – Sep 2026 through the normal ingest (one run with all 14 months, so the latest date never goes backwards) and checks: all blocking checks passed. 22,994,676 price rows now. `year_ago` works: +0.85% nationally over 308 items (28 days to 11 Dec 2026).
- **Found while loading history:** one Borong shop (18707, PASAR AWAM REMBAU) has 369 prices, Nov 2025 – Feb 2026. Contract Part A said Borong had none (corrected in v1.2). Summaries now keep to the 5 shop types of B2, in both the pipeline and the recomputation, and count what's left out.
- **Data fact:** shops are surveyed more often now. In the 28 days to 31 Dec 2025 only 19% of shop–item pairs had 4+ reports (enough for a cheapest-shop list, B7); in the 28 days to 30 Nov 2026, 70%. So older windows have far fewer rankings (about 81,000 rows vs 303,000).
- **Independent recomputation:** `uv run pricecatcher-verify` runs `checks/recompute.sql` (separate SQL on the raw files, no shared code) and compares every row of the four tables. First real run, 28 days to 11 Dec 2026: 41,969 price rows, 40,830 trend rows, 17 index rows and 302,275 ranking rows, all matching. Also matched on the windows ending 30 Nov and 31 Oct. It found one real bug on the way: the first-day-of-data rule treated the 1–9 Oct source gap as missing history.
- **Golden answers:** `checks/golden.csv`, 22 frozen results for windows ending 31 Dec 2025, 31 Oct and 30 Nov 2026 (Petaling chicken, the Perak ginger slip, exactly 4/5/14 shops, Labuan, an unknown item code, the index vs the previous 28 days and vs a year ago). Written once by `pricecatcher-verify --freeze`, which refuses to overwrite. Checked nightly; past windows are checked with no holds. **Re-frozen once, 2026-12-12**, after v1.2: loading the year of history changed none of the first 20 answers; only Labuan's index lost its number (9 items, under the new 50-item rule C4c), and 2 answers were added.
- Nightly run: ingest → checks → clean → summaries → verify → backup. `data/summary/` isn't backed up (it can be rebuilt).
- CI: `.github/workflows/tests.yml` runs the tests on every push (made-up data, no secrets). Real-data checks run nightly on the PC, where the data is.
- Contract v1.2 approved 2026-12-12 (C4a–c, C7, C8, C9).

**Stop point passed 2026-12-12:** Aiman ran the build and the check: all four tables matched the independent recomputation row for row and all 22 golden answers were unchanged. A planted wrong answer (Petaling chicken RM8.39 → RM8.40 in a copy of the golden file) was caught and failed the run. His own query on the raw files gave the same Petaling numbers (29 shops, 550 reports, median 8.39, range 7.99–9.5). His look at the index showed Labuan missing under `year_ago` (0 qualifying items made no row); fixed in both builds so every area gets a row for every comparison, with 0 items and no number when nothing qualifies, plus a test.

## Phase 5: Publish safely

1. Write each day's output to its own folder (`/v/2026-12-12/…`), with a manifest holding:
   - data-as-of date
   - pipeline git commit
   - quality report
2. Point "latest" at the new folder **only after every gate passes**.
3. Keep 30 days of folders, so a rollback is one change.

**Stop point:** do a practice rollback to yesterday's folder.

**Build notes (2026-12-12):**
- `uv run pricecatcher-publish` (`src/pricecatcher/publish.py`) copies the summaries into `data/publish/v/<data-as-of>/`, with the item and shop names (so a rollback brings back the names that went with the numbers), the summaries' manifest, `verify.json` and the quality report. Its `manifest.json` holds the data-as-of date, the git commit, the accepted run, the checks' warnings and every file's sha256. Files are made read-only. About 2.4 MB a day.
- **"latest"** is `data/publish/latest.json`, replaced in one step (write, then rename). Every change is logged in `history.jsonl`. A file, not a symlink, so it works the same on Cloudflare later.
- **Gates** (all must pass, or nothing is published and latest stays): clean and summaries come from the accepted load; the summaries end on the data-as-of date (an `--as-of` build is never published); `verify.json` passed and checked this exact build; the quality report exists; **no uncommitted changes to the pipeline code** (`src/`, `checks/`, `pyproject.toml`, `uv.lock`), so every published number traces to a commit; and the data is not older than what's live.
- A folder is never rewritten. The same load and commit again = "nothing new" (e.g. a stale source). The same date with new code or data = a new folder `<date>-r2`.
- **Rollback** (`--rollback --reason …`, optionally `--to <folder>`) checks the target's sha256s first, then points latest at it and **pins** it: nightly runs still publish new folders but don't move latest until `--release`. So a bad day can't come back by itself.
- Keeps the newest 30 folders, and never removes the live one. Drive keeps every folder (`--immutable`).
- Nightly run: ingest → checks → clean → summaries → verify → publish → backup.

**Stop point passed 2026-12-12:** the first nightly run with every phase (21:00) went through ingest → checks → clean → summaries → verify (OK) → publish → backup and published `2026-12-12`. Aiman then rolled back to `2026-12-11` (live numbers read through `latest.json` switched from 12 Dec to 11 Dec), confirmed it stayed pinned (`nothing new to publish`, live still 11 Dec), released it back to `2026-12-12`, and read the four lines in `history.jsonl` (publish, publish, rollback with his reason, release). Writing to a published file gave `Permission denied`.

## Phase 6: Website (Route 2)

**Features:**
- price check
- trends
- where to buy
- shop types
- basket cost

**On every page:**
- the data-as-of date, number of shops and confidence label
- a "Copy for AI" button
- a clean URL per answer
- a CSV download

**Also:**
- a Methods page: how each number is calculated
- a Status page: last successful update and current warnings

**English and Malay (EN | BM):**
- **URLs:** `/en/…` and `/ms/…` (`ms` is the standard code for Malay). Each page links to its other-language version.
- **Toggle:** defaults to the browser's language, and remembers the visitor's choice.
- **Format:** "RM8.60" in both. Dates as "12 Dec 2026" / "12 Dis 2026".
- **Interface text:** a translations file (key, EN, BM). ILMU drafts the BM. (Aiman, 2026-12-14: ILMU's drafts are used as they are, with no line-by-line hand review; `reviewed = no` stays on them, so they can still be redrafted when the prompt or style guide improves.)
- **Item names and shop types:** from the shared glossary (Phase 3). Official BM names are kept exactly.
- **Methods page and disclaimers:** ILMU drafts, used as they are (same decision as above).
- **Guardrails:**
  - Translate once, at build time. **Never translate live** per visitor.
  - CI checks that every key has both languages.
  - CI checks that placeholders such as `{n_shops}` and `RM{price}` come back **unchanged**. A translation that changes a number is the worst possible failure.

**Stop point:**
- watch 2–3 non-technical people use it, in **both** languages, and note where they get confused (script, task cards and note sheet: `docs/user-testing/README.md`)
- ~~have a native Malay speaker read the BM Methods page~~ dropped 2026-12-14: Aiman chose to use ILMU's BM as it is; BM problems the testers notice still get fixed through the prompt or the style guide

**Noted for the build:** round for display only, and show a tiny negative change that rounds to zero as `0.0%`, not `-0.0%` (seen: Johor's index, Phase 4 stop point).

**Build decisions (2026-12-13):**
- **One built page per item per state, plus one for all of Malaysia, in each language.** Each district is a section of its state page (`/en/items/1-whole-dressed-chicken-standard/perak/#hulu-perak`). A page per district would be about 47,000 pages, over the roughly 20,000-file limit of free static hosting; this way it's about 9,500 files. A state page is made only when the state has a number (under 5 shops in a state means under 5 in each district too).
- **Plain HTML built ahead of time** with Python + Jinja2 (`src/pricecatcher/site.py`, `site/templates/`). AI tools that fetch a link read the page without running code. The only JavaScript: language memory, the item search and the copy button.
- **Base UI islands (Aiman, 2026-12-19; waiting on his check):** the controls are Base UI (React, `@base-ui/react` 1.10.0, unstyled) laid over the plain HTML as "islands", built from `site/ui/` with esbuild into `site/static/islands.js` (committed; CI rebuilds it from `package-lock.json` and fails if it differs). Pages stay plain HTML with every number in them; React renders only controls. What changed: the dropdowns (district on state pages, state on My shops, state and district for My area) are Base UI Select; the item-group and shop-type chips are ToggleGroup; "Set your area" opens a Dialog instead of a form under the bar; "Remove all" asks in an AlertDialog instead of the browser's box (new string `cancel`, BM by ILMU). The native controls stay in the page, hidden, as the source of truth: an island changes them and fires the same events, so `site.js` keeps one code path, and if `islands.js` fails to load the native controls show and work as before. Base UI's inline `<style>` is turned off (`CSPProvider disableStyleElements`), so the Content Security Policy is unchanged. Cost: about 130 KB gzipped (React DOM is two thirds of it), loaded after the page draws and kept by the service worker. Restyled with the unslop-ui design rules, which agree with the design rules below; the one change they asked for: no emoji as icons (📍 became an inline SVG pin). Searching, hearts, stars and the ☾ switch stay plain buttons: Base UI adds nothing there.
- **URLs:** `/en/items/<code>-<english-name>/` and `/ms/barangan/<code>-<nama-bm>/`, state slug after that. One CSV per item with every area: `/data/items/<code>.csv`.
- **Reads only the live published folder** (`latest.json`) and calculates nothing new. Anything new to calculate goes into the summaries and the contract first.
- **Interface text** in `site/strings.csv` (key, en, bm, reviewed, notes), drafted by ilmu-glm-5.3 with `scripts/translate_terms.py --file site/strings.csv`, checked against the approved glossary. The build stops if a key lacks EN or BM or a `{placeholder}` changed (tested in CI).
- **Name (Aiman, 2026-12-14): Harga Terbuka** ("open prices"), with "(unofficial)" / "(tidak rasmi)", the same name in both languages. It says what sets the project apart (open data, open methods) and can't be mistaken for KPDN's PriceCatcher or its tagline "Semak Harga, Bijak Belanja". "Banding Harga" was set aside: Hargapedia uses it ("Hargapedia - Banding Harga!"). Replaces the working name "Malaysia Price Tracker". No domain bought yet (`hargaterbuka.my` looked free on 14 Dec). The site address lives in one place: `site/config.json`.
- **Nightly:** `ops/daily.sh` rebuilds `data/site/` after publishing and, if it built, uploads it to Cloudflare Pages.
- **Online (Aiman, 2026-12-14):** Cloudflare Pages, free plan, project `harga-terbuka`, at https://harga-terbuka.pages.dev for the Phase 6 user testing. No domain yet. Uploaded with Wrangler (Cloudflare's command-line tool, pinned in `ops/daily.sh`), logged in on this PC only. Search engines are kept out while it's on the test address (`search_engines: false` in `site/config.json`). Details: `ops/README.md`.
- **Contract v1.3** (approved by Aiman 2026-12-14, built the same day, waiting on his check): prices by shop type (`item_prices_by_type`, all Malaysia and state only, shown as a "By type of shop" table when 2+ types have a number), each shop's latest price beside its 28-day price (the rank stays on the 28-day price), and a basket total under My list (one area, only when every item has a number, else the state's total; never mixing areas). KPDN fixed prices stay in `config/price_controlled.csv`. The site still builds from published folders made before v1.3.

**UX review, Stages A and B (approved and built 2026-12-13):**
- **Main users:** shoppers on phones, many reading BM, checking before they shop. The site was built for analysts; it now leads with the answer for the visitor's own area.
- **My area:** picked once (state, then district) and kept in the browser only (no account, no personal data). Home links open the state page at the visitor's district; the district card moves to the top; an all-Malaysia page offers "See prices in <area>". The page data for this: `/data/areas/<state>.json`, numbers copied from the published files.
- **Plain words** (Aiman approved): "median price" / "harga median" everywhere (Aiman, 2026-12-17; was "market price" / "harga pasaran" on pages from 2026-12-14, and "typical price" / "harga biasa" before that: shoppers read "harga biasa" as the price before a promotion), with a teacher-style definition of the median on the Methods page; a ranked shop's latest price is shown as "price at the shop on <date>" (Aiman, 2026-12-17; was "latest" / "terkini"; "current price" was tried and dropped the same day, because about 1 in 70 shown shop prices is over a week old, the oldest 24 days); "⚠ Based on only N shops" / "⚠ Berdasarkan N kedai sahaja" instead of "low confidence"; "Half the shops charge between X and Y"; "▲ Up 3.9% vs the 4 weeks before". Copy for AI, the CSV and the Methods page keep the precise word "confidence". Data column names stay `median_price`.
- **Each area card:** the answer first, a comparison line (district · state · Malaysia), trends, Share, then the cheapest shops with a shop-type filter (the top 10 overall, plus the top 5 of each shop type, all from the published ranking with their published rank).
- **Filters kept to three:** my area, item group chips on the home page, shop type on the cheapest shops. No filter panel.
- **Home page:** search first (results replace the page while typing), my area, my list, everyday items (Aiman, 2026-12-14: chosen by rule, not by hand. The 12 kinds of goods households spend most on, from DOSM's CPI weights (`config/cpi_weights.csv`, Household Expenditure Survey 2022), one item each: the one sold in the most shops. Items are matched to kinds in `config/item_cpi_class.csv` (drafted by ILMU and used as they are, Aiman 2026-12-14). Personal care is skipped (its share is mostly things PriceCatcher doesn't track); each item needs normal national confidence and a number in 12+ states), a "Fixed prices set by KPDN" box below it (packet cooking oil RM2.50, coarse sugar RM2.85, fine sugar RM2.95, from `config/price_controlled.csv`, checked against KPDN's list and the data; never in the everyday 12; the build warns if a market price stops matching),  prices moving in the visitor's state (biggest rises and falls vs the 4 weeks before, normal confidence only), all items by group, then the price level. Items missing from the source lookup aren't listed (their pages stay).
- **Coming back:** ♡ My list (in the browser only), "prices moving", Share (the phone's share menu, else WhatsApp), add to home screen (web app manifest and a network-first service worker: always fresh online, last pages seen offline).
- **Still plain HTML underneath:** everything the script adds is marked `js-only`; without it, every number is still on the page.
- **Later:** a price-over-time chart would need a v1.4 series.

**My shops (Aiman, 2026-12-14):** the shops a visitor usually goes to, saved in the browser only like My list, and linked to it. Tap ☆ on any shop in a cheapest-shops list, or find a shop by name or district on the My shops page (`/en/my-shops/`, `/ms/kedai-saya/`). Each saved shop shows every item in My list with that shop's own 28-day price (the `shop_price` of the published ranking) and the market price in its district; with 2 or more shops, a table compares them and marks the lowest of the visitor's shops per item. Each shop, saved or found in the search, also has "All N items at this shop": every item it has a 28-day price for, by group, with the district's market price beside it. No totals per shop (the basket under My list uses market prices, not one shop's). Since v1.3 each shop's latest price shows when it differs from its 28-day price. Only ranked shops are in it: 1,984 of the 2,138 shops reporting in the window (13 Dec), because a shop needs 4 reports of an item to have a price. Data: `/data/shops/<state>.json`.

**Typeface (Aiman, 2026-12-14):** Public Sans, the font the US government made for public information (also used by the NSW Government), under the SIL Open Font License. Chosen over Inter (the font of data.gov.my and OpenDOSM) so the site doesn't look official, and over GOV.UK's font (licensed to GOV.UK only). Official release v2.001, three weights unchanged, served from the site itself (never Google Fonts); symbols it lacks (⚠ ▲ ▼ ♡ ☆) come from the phone's font. Details: `site/static/fonts/README.md`.

**Language switch:** each language stays its own built page. Supporting browsers start loading the other language's page when EN | BM is touched (speculation rules), so the switch is near-instant; the saved language changes only when that page is really shown.

**Look (Aiman, 2026-12-14):** white by default, like an open-data page, and dark when the visitor's device is set to dark mode; one blue accent for links and buttons; an "EN | BM" switch in the header. A ☾/☀ switch next to it lets the visitor choose light or dark (saved in the browser, applied before the page draws); with no choice, the page follows the device. My list and My shops each have "Remove all" (asks first), and each saved shop has Remove on the home page and the My shops page.

**Design rules (Aiman, 2026-12-14; tested in `tests/test_site.py`, written at the top of `site/static/site.css`):**
restraint (one effect per component); clear affordance (filled primary, outlined secondary, a pressed state, 48px tap targets); one micro-interaction (150ms ease-out press, none with reduced motion); skeleton placeholders while the visitor's area loads, never the wrong prices; real empty states with one action; optical alignment of ▲▼⚠; WCAG AA contrast (4.5:1) in light and dark; neutral greys plus one accent used only for actions (direction and warnings carried by symbols and words, not colour); a 5-size type scale (ratio 1.25 from 17px); an 8-point spacing grid; generous whitespace (64px between sections); one headline and one primary button per screen.

## Phase 7: Remote MCP (Route 1)

**Tools.** All read-only, and all reading only the published summary files:

| Tool | Purpose |
|---|---|
| `search_items` | English or Malay search through the shared glossary ("ayam", "chicken", "telur gred A"), ranked by how often each item is reported |
| `price_summary` | Median, range, shop count and confidence for an item in an area |
| `price_trend` | Trend over time, following the same shops |
| `cheapest_shops` | Shop ranking for an item in an area |
| `compare_shop_types` | Prices by type of shop |
| `basket_cost` | Cost of a shopping list in an area |
| `data_status` | Freshness, coverage and known problems right now |
| `about_data` | Method, caveats and licence |

**Language:** there's no separate BM version of the MCP. The user's AI answers in the language they ask in. Tool descriptions and field names stay in English, because they're written for the AI.

**Every answer includes:**
- `item_name_bm` (official) and `item_name_en`, plus the shop type in both languages. The user can match the official BM name to shelf labels.
- source and licence
- data-as-of date
- shop count
- method
- confidence
- caveats ("survey prices, not guaranteed shelf prices")
- **`verify_sql`**: a DuckDB query that recomputes the number straight from data.gov.my

**Guardrails:**
- **No free-form SQL in version 1.** The only questions possible are the fixed tools.
- **Strict inputs:**
  - states and districts from a fixed list
  - item codes checked
  - date ranges of at most 24 months
  - at most 50 rows per answer
- **Helpful errors**, e.g. "Only 2 shops in Kuala Langat. Try Selangor."
- **Tool descriptions** tell the AI to quote the data-as-of date and shop count, and never to state a price without them.

**Stop point:** add it to Claude (Settings → Connectors → Add custom connector) and ask the 20 golden questions. Every answer must match Phase 4.

**Build plan (approved by Aiman 2026-12-14; steps 1–4 built the same day):**
1. **MCP data files.** The nightly site build also writes compact JSON for the MCP (`/mcp/` on the website): items with BM and English names and synonyms, areas, and per item the prices by area, trends, shop types and the top 50 shops per area, plus status and method notes. Same numbers as the pages, read only from the live published folder. No new storage, no new secrets: they go up with the site.
2. **The server:** a Cloudflare Worker in TypeScript with the official MCP SDK, over streamable HTTP, stateless. The 8 tools above read those files. Strict inputs (states and districts from the list, item codes checked, at most 50 rows), helpful errors, shop names cleaned (no control characters, length capped) and returned as labelled data.
3. **`verify_sql`** for each answer: a DuckDB query on data.gov.my's files that recomputes the number. Tested by running each query on the raw files and matching the answer.
4. **The 20 golden questions** (`checks/mcp_golden.csv`), with answers taken from the published summaries, tested against the local server. Also tried in Claude Code against `localhost` before anything goes online.
   Built: `src/pricecatcher/mcp_data.py` (data files: `index.json`, one file per item with numbers only, shop names per state; 35 MB; each area keeps its 50 cheapest shops plus the 20 cheapest of each shop type, so a shop-type filter finds some), the Worker in `mcp/` (TypeScript, MCP SDK, stateless Streamable HTTP), `verify_sql` templates in `mcp/sql/`, `checks/mcp_golden.csv` and `uv run pricecatcher-mcp-check`. Rankings exist per state and district only, so `cheapest_shops` asks for a state. On 14 Dec all 20 golden questions matched the published tables and every `verify_sql` gave the same numbers on our copies of data.gov.my's files; shop types wait for the first published folder made with v1.3.
5. **Online (asks Aiman first):** deploy to Cloudflare. Free plan if it fits (100,000 requests a day and short CPU time per request), else Workers Paid (about USD 5/month). Rate limits per session plus an overall cap.
   Done 14 Dec on the **free plan** (Aiman's OK): `harga-terbuka-mcp` at `https://harga-terbuka-mcp.akardata-site.workers.dev/mcp` (the workers.dev name is the account's existing one). It reads the data files from the website's `/mcp/`. All 20 golden questions and their `verify_sql` matched the live server. Live logs: CPU time 0–2 ms for most requests, a few at 12 ms that Cloudflare still let through. A burst of 200 requests (20 at a time) all succeeded. One request right after the deploy got Cloudflare "error code 1042" (not in Cloudflare's docs) and didn't happen again. Rate limits added the same day (`mcp/src/limits.ts`): 60 requests a minute per chat (a signed session ID the server hands out), 60 a minute per IP for requests without one, 600 a minute overall; tested live. Still to do: watch for CPU-limit errors (1102) before deciding on Workers Paid.
   **Address changed 16 Dec (Aiman's decision):** the Cloudflare account's workers.dev name was renamed from `akardata-site` to `hargaterbuka`, so the server is now at `https://harga-terbuka-mcp.hargaterbuka.workers.dev/mcp`. No code changed; the old address stopped working at once. All 20 golden questions and their `verify_sql` matched the new address. (Routing it through the website's `/mcp` was built and tested locally, then dropped as more moving parts for no real gain.)
   **Audit fixes 17 Dec (tested locally, not yet deployed):** a security and bug review, partly from a test chat in Claude. Fixed: search puts exact-word matches first (`telur gred A` gave grade B first) and suggests a spelling when nothing matches (`chiken`); state and district nicknames (KL, Penang, PJ, JB…); a note when a district has a namesake (Petaling and Petaling Jaya are separate districts in the source); `basket_cost` lists unknown codes under missing instead of failing, names missing items with size and code, and says when a code was listed twice (it still counts once, as contract B7b says); an unclear shop type (`pasar`) asks which one; trend `verify_sql` reads only the 5 monthly files it needs, not 14. Security: batches refused (one request could run 100 tool calls on one rate-limit count); session IDs expire after 7 days; unexpected errors logged (Workers Logs on). Unit tests in `mcp/test/` (vitest, in CI); 6 more golden questions (26). **Open for Aiman:** rank cheapest shops by latest price, or warn when it differs (47 of Selangor's top 50 chicken shops had a latest price RM0.50 or more away from their 28-day price); equal ranks for equal prices; basket quantities (needs a contract change); making `verify_sql` opt-in.
6. **Stop point** as above, in Claude's connector settings.

## Security

| Risk | Protection |
|---|---|
| Abuse or floods | Cloudflare in front. Rate limits plus caps on response size and CPU time. Usage alerts on the Cloudflare bill. |
| Rate limits can't be per user | Claude connects from Anthropic's cloud, not from each user's device. Limit per MCP session, with an overall cap, not per IP. |
| Prompt injection from the data | Shop names and addresses are third-party text. Strip control characters, cap the length, and return them as labelled data fields. |
| Leaked credentials | The MCP needs no runtime secrets. Uploads run from Aiman's PC with Wrangler's login, kept in `~/.config/.wrangler/`, never in the repo. GitHub secret scanning and push protection are on. Nothing secret goes in the repo. |
| Website code injection (2026-12-14) | No server, database, login or forms. Text from the source is escaped in pages; JSON data blocks escape `<`, `>` and `&`; CSV cells starting with `= + - @` get a leading apostrophe. Security headers (`_headers`, written at build): a Content Security Policy that runs only our own files plus the inline scripts the build finds, each by its hash (no `unsafe-inline`); no framing by other sites; `nosniff`; HSTS. Checked live: an injected script and framing are both refused. Tested in `tests/test_site.py`. |
| Supply chain | Locked dependencies (`uv.lock`), Dependabot weekly for Actions and Python (`.github/dependabot.yml`, 2026-12-14), Actions pinned to exact commits, read-only workflow permissions. Branch protection on `main` and 2FA on GitHub and Cloudflare are account settings for Aiman. |
| Privacy (PDPA) | No accounts and no personal data. Short-lived logs with IPs hashed or not stored. A privacy note on the site. |
| Mistaken for official | A "not affiliated" line, and a disclaimer that these are survey prices, not guaranteed shelf prices. |

## Phase 8: Monitoring

1. **"No news is bad news" alert:** notify if there's been no successful update in 36 hours.
2. **Uptime checks** on the website and the MCP.
3. **Daily end-to-end test:** CI calls the live MCP with fixed questions and compares the answers against SQL computed on the raw data.
4. **The `data_status` tool and the Status page** always show the truth, including bad news.

## How to verify the data yourself

1. **Hashes:** re-download a file and match it against the manifest.
2. **Recompute:** run any answer's `verify_sql` in DuckDB against data.gov.my.
3. **Golden answers:** these run on every build, and you can add your own.
4. **Official sources:** spot-check against KPDN's own PriceCatcher app or dashboard. Not checked yet.
5. **Real shops:** once a month, photograph shelf prices at 2–3 listed shops, and log them against the reported prices.

## Order and cost

| Stage | Result | Cost |
|---|---|---|
| Phases 0–5 | Tested daily pipeline and published summaries | RM0 |
| Phase 6 | Public website (Route 2) | Domain ~USD 10–15/year |
| Phases 7–8 | Remote MCP plus monitoring | ~USD 5/month (Cloudflare Workers Paid) |

**To confirm when we reach them:**
- Cloudflare R2's current free-tier limits
- the rate-limiting options for Workers
- whether OpenAI has opened custom connectors to ChatGPT Free, Plus and Pro

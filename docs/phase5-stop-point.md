# Phase 5 stop point: a practice rollback to yesterday's folder

Goal: confirm that going back to yesterday's numbers is one command, that it sticks, and that undoing it is one command too.

You need two published days. The first is published when Phase 5 is committed; the nightly run at 21:00 publishes the next one when the source has new data. Run these from `~/Documents/pricecatcher-mcp`.

## Step 1: what's live now

```bash
uv run pricecatcher-publish --status
```

Expect two folders, e.g. `2026-12-11` and `2026-12-12  <- live`.

Note one live number, read through `latest.json` the same way the website will:

```bash
V=$(python3 -c "import json; print(json.load(open('data/publish/latest.json'))['version'])")
echo "live folder: $V"
duckdb -c "SELECT as_of, n_shops, median_price FROM 'data/publish/v/$V/item_prices.parquet'
           WHERE level = 'national' AND item_code = 1"
```

## Step 2: roll back

```bash
uv run pricecatcher-publish --rollback --reason "practice rollback (Phase 5 stop point)"
uv run pricecatcher-publish --status
```

Expect `ROLLED BACK: live is now 2026-12-11 (was 2026-12-12)`, and the status line `PINNED: practice rollback …`. Run the two commands from step 1 again: the folder and `as_of` are now yesterday's.

## Step 3: the rollback sticks

```bash
uv run pricecatcher-publish
```

This is what the nightly run does. Expect `nothing new to publish …` and live still at yesterday. (When new data arrives while pinned, it publishes the new folder but says `live stays at … PINNED`.)

## Step 4: undo it

```bash
uv run pricecatcher-publish --release
uv run pricecatcher-publish --status
```

Expect live back on the newest folder, no longer pinned.

## Step 5: the record

```bash
cat data/publish/history.jsonl
```

Expect one line per change: `publish`, `publish`, `rollback` (with your reason), `release`.

## Optional: published files can't be changed

```bash
echo x >> data/publish/v/$V/item_prices.parquet
```

Expect `Permission denied`. Each folder's `manifest.json` also holds every file's sha256; a rollback refuses a folder whose files don't match.

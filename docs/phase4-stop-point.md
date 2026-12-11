# Phase 4 stop point: are the summary numbers right?

Goal: confirm that every number users will see can be rebuilt a second, separate way, and that numbers for past windows are frozen.

The summaries are built by `src/pricecatcher/summaries.py` from `data/clean/`. The check, `checks/recompute.sql`, is written separately and shares no code with it. It reads the **raw** files directly, applies the slip and low-price rules itself, and builds every area level in a different way. If two separate builds agree on every row, a mistake in either one would have to be made identically in both.

## Step 1: build and check (about 10 seconds)

```bash
cd ~/Documents/pricecatcher-mcp
uv run pricecatcher-summarise
uv run pricecatcher-verify
```

Expect every table to say `match` with the same row counts on both sides, then `golden answers: 22 checked, all unchanged` and `VERIFY OK`.

## Step 2: see that a wrong number gets caught

Change one frozen answer in a copy of the golden file (Petaling chicken, Nov 2026: RM8.39 becomes RM8.40), then check against the copy:

```bash
sed 's/,8\.39,/,8.4,/' checks/golden.csv > /tmp/golden-wrong.csv
uv run pricecatcher-verify --golden /tmp/golden-wrong.csv
```

Expect `golden answers: 22 checked, 1 CHANGED`, the Petaling row with `[8.4, 8.39]`, and `VERIFY FAILED`. The real `checks/golden.csv` isn't touched.

## Step 3: check one number with your own query

Petaling chicken over the 28 days to 30 Nov 2026 (3–30 Nov), straight from the raw files: each shop's median first ("one shop, one vote"), then the median across shops.

```bash
duckdb -c "
WITH shop AS (
  SELECT p.premise_code, median(p.price) AS shop_price, count(*) AS reports
  FROM 'data/raw/pricecatcher_2026-11/2026-12-11T171208Z.parquet' p
  JOIN 'data/raw/lookup_premise/2026-12-11T181242Z.parquet' s USING (premise_code)
  WHERE p.item_code = 1
    AND p.date BETWEEN DATE '2026-11-03' AND DATE '2026-11-30'
    AND s.state = 'Selangor' AND s.district = 'Petaling'
  GROUP BY p.premise_code
)
SELECT count(*) AS shops, sum(reports) AS reports,
       median(shop_price) AS median_price,
       quantile_cont(shop_price, 0.25) AS p25,
       quantile_cont(shop_price, 0.75) AS p75
FROM shop;"
```

Compare with the Petaling row for `2026-11-30` in `checks/golden.csv`: 29 shops, 550 reports, median 8.39, range 7.99 to 9.5.

## Step 4 (optional): look at the overall price level

```bash
duckdb -c "SELECT comparison, level, state, n_items, round(100 * change, 2) AS pct
           FROM 'data/summary/price_index.parquet' ORDER BY comparison, level, state"
```

`prev_28d` compares with the 28 days before, `year_ago` with the same 28 days 52 weeks earlier. Labuan shows its item count but no number: fewer than 50 items qualify (contract C4c).

## What's in data/summary/

| File | One row per | Holds |
|---|---|---|
| `item_prices.parquet` | item and area | shops, reports, median, typical range (p25–p75), confidence. No numbers under 5 shops |
| `item_trends.parquet` | item, area and comparison | change on the same shops only (`prev_28d` and `year_ago`) |
| `price_index.parquet` | area and comparison | overall price level: geometric mean of item changes (no number under 50 items) |
| `price_index_items.parquet` | item in an index | which items went in, and why the others didn't |
| `shop_rankings.parquet` | shop in a cheapest-shops list | shop price, reports, rank |
| `manifest.json` | — | as-of date, windows, what was left out and why, rule values |
| `verify.json` | — | the last check's result |

Areas: `national`, `state`, or `district` (always with its state).

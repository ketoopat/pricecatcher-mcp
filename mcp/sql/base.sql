-- {{title}}
-- Recomputes this answer from data.gov.my's own PriceCatcher files. Paste it into DuckDB
-- (https://duckdb.org); it reads the files over the internet. Harga Terbuka's method:
--   * each shop's own middle price (median) over the window, then the middle price across
--     shops: one shop, one vote;
--   * a single report 20 times its state's middle price or more is a typing slip, left out
--     (only checked where the state has at least 5 shops for the item).
-- Small differences can appear if data.gov.my has changed its files since {{as_of}}.
WITH shops AS (
  SELECT premise_code,
         nullif(trim(regexp_replace(state, '\s+', ' ', 'g')), '') AS state,
         nullif(trim(regexp_replace(district, '\s+', ' ', 'g')), '') AS district,
         trim(premise_type) AS shop_type
  FROM read_parquet('{{premise_file}}')
  WHERE premise_code <> -1
    AND trim(premise_type) IN ('Hypermarket', 'Kedai Runcit', 'Pasar Basah', 'Pasar Mini', 'Pasar Raya / Supermarket')
),
windows(win, lo, hi) AS (VALUES {{windows}}),
reports AS (
  SELECT w.win, p.date, p.item_code, p.premise_code, p.price, s.state, s.district, s.shop_type
  FROM read_parquet({{price_files}}) p
  JOIN windows w ON p.date BETWEEN w.lo AND w.hi
  JOIN shops s ON s.premise_code = p.premise_code
  WHERE p.item_code IN ({{item_codes}}) AND s.state IS NOT NULL
),
state_ref AS (  -- each state's middle price, to spot typing slips
  SELECT win, item_code, state, median(m) AS ref, count(*) AS k
  FROM (SELECT win, item_code, state, premise_code, median(price) AS m FROM reports GROUP BY ALL)
  GROUP BY ALL
),
kept AS (
  SELECT r.* FROM reports r JOIN state_ref f USING (win, item_code, state)
  WHERE NOT (f.k >= 5 AND r.price >= 20 * f.ref - 1e-9)
),
shop_prices AS (  -- one row per shop: its own middle price and number of reports
  SELECT win, item_code, premise_code, any_value(state) AS state, any_value(district) AS district,
         any_value(shop_type) AS shop_type, median(price) AS price, count(*) AS n
  FROM kept GROUP BY win, item_code, premise_code
)

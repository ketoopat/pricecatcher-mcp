-- Checks behind docs/data-contract.md, Part A and the B4 table.
-- Run from explore/data:  cd explore/data && duckdb < ../contract_checks.sql
-- Server update times:  curl -sI https://storage.data.gov.my/pricecatcher/pricecatcher_2026-12.parquet | grep -i last-modified

-- C0 Schemas
DESCRIBE SELECT * FROM 'pricecatcher_2026-11.parquet';
DESCRIBE SELECT * FROM 'lookup_item.parquet';
DESCRIBE SELECT * FROM 'lookup_premise.parquet';

-- C1 Per-month profile: nulls, bad prices, dates outside the month, duplicate keys, orphans, >2 decimals
SELECT regexp_extract(filename, '(\d{4}-\d{2})', 1) AS month, count(*) AS n,
  count(*) FILTER (WHERE date IS NULL OR premise_code IS NULL OR item_code IS NULL OR price IS NULL) AS n_null,
  count(*) FILTER (WHERE price <= 0) AS nonpos, min(price) AS minp, max(price) AS maxp,
  min(date) AS d0, max(date) AS d1,
  count(*) FILTER (WHERE strftime(date, '%Y-%m') <> regexp_extract(filename, '(\d{4}-\d{2})', 1)) AS out_month,
  count(*) - count(DISTINCT (date, premise_code, item_code)) AS dup_keys,
  round(100.0 * count(*) FILTER (WHERE item_code NOT IN (SELECT item_code FROM 'lookup_item.parquet')) / count(*), 2) AS orphan_item_pct,
  count(*) FILTER (WHERE premise_code NOT IN (SELECT premise_code FROM 'lookup_premise.parquet')) AS orphan_prem_rows,
  count(DISTINCT premise_code) AS shops, count(DISTINCT item_code) AS items,
  count(*) FILTER (WHERE round(price, 2) <> price) AS over_2dp
FROM read_parquet('pricecatcher_*.parquet', filename = true) GROUP BY 1 ORDER BY 1;

-- C2 Missing calendar days since Nov 2025
WITH d AS (SELECT DISTINCT date FROM 'pricecatcher_2*.parquet' WHERE date >= DATE '2025-11-01'),
cal AS (SELECT unnest(range(DATE '2025-11-01', DATE '2026-12-12', INTERVAL 1 DAY))::DATE AS date)
SELECT cal.date, dayname(cal.date) AS dow FROM cal LEFT JOIN d USING (date) WHERE d.date IS NULL ORDER BY 1;

-- C3 Orphan item codes
SELECT list(DISTINCT item_code ORDER BY item_code) AS orphan_codes
FROM 'pricecatcher_2*.parquet' WHERE item_code NOT IN (SELECT item_code FROM 'lookup_item.parquet');

-- C4 Lookup quality: placeholder rows, shop types, untrimmed text
SELECT * FROM 'lookup_item.parquet' WHERE item IS NULL;
SELECT * FROM 'lookup_premise.parquet' WHERE premise_type IS NULL;
SELECT '"' || premise_type || '"' AS premise_type, count(*) AS shops FROM 'lookup_premise.parquet' GROUP BY 1 ORDER BY 2 DESC;
SELECT trim(p.premise_type) AS type, count(DISTINCT f.premise_code) AS shops_reporting
FROM 'pricecatcher_2026-11.parquet' f LEFT JOIN 'lookup_premise.parquet' p USING (premise_code) GROUP BY 1 ORDER BY 2 DESC;

-- C5 Weekly rhythm (Nov 2026)
SELECT dayname(date) AS dow, count(*) // count(DISTINCT date) AS rows_per_day,
  count(DISTINCT (date, premise_code)) // count(DISTINCT date) AS shops_per_day
FROM 'pricecatcher_2026-11.parquet' GROUP BY 1 ORDER BY 2 DESC;

-- C6 Confidence bands by district (B4): 28 days to 2026-12-11, districts with 0 shops included
WITH f AS (SELECT * FROM 'pricecatcher_2026-1*.parquet'
           WHERE date > DATE '2026-12-11' - 28 AND item_code IN (1, 1109, 1589, 918)),
s AS (SELECT p.state, p.district, item_code, count(DISTINCT premise_code) AS n
      FROM f JOIN 'lookup_premise.parquet' p USING (premise_code) GROUP BY ALL),
d AS (SELECT DISTINCT state, district FROM 'lookup_premise.parquet' WHERE state IS NOT NULL),
grid AS (SELECT d.state, d.district, i.item_code, coalesce(s.n, 0) AS n
         FROM d CROSS JOIN (SELECT unnest([1, 1109, 1589, 918]) AS item_code) i
         LEFT JOIN s USING (state, district, item_code))
SELECT item_code, count(*) FILTER (WHERE n < 5) AS no_number,
  count(*) FILTER (WHERE n BETWEEN 5 AND 14) AS low_conf, count(*) FILTER (WHERE n >= 15) AS normal
FROM grid GROUP BY 1 ORDER BY 1;

-- C7 Holiday-style gaps: days where a state's shop count fell below 30% of its usual level
--    (usual = median shops on days other than Mon/Thu). Compare against the holiday calendar.
WITH d AS (SELECT f.date, p.state, count(DISTINCT f.premise_code) AS shops
           FROM 'pricecatcher_2*.parquet' f JOIN 'lookup_premise.parquet' p USING (premise_code)
           WHERE f.date >= DATE '2025-11-01' GROUP BY ALL),
typ AS (SELECT state, median(shops) AS typ FROM d WHERE dayname(date) NOT IN ('Monday', 'Thursday') GROUP BY 1),
days AS (SELECT DISTINCT date FROM d),
grid AS (SELECT days.date, typ.state, typ.typ, coalesce(d.shops, 0) AS shops
         FROM days CROSS JOIN typ LEFT JOIN d ON d.date = days.date AND d.state = typ.state)
SELECT date, dayname(date) AS dow, string_agg(state, ', ' ORDER BY state) AS states_dropped
FROM grid WHERE shops < 0.3 * typ GROUP BY 1 ORDER BY 1;

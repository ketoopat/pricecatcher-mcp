-- Independent recomputation of the Phase 4 summaries (PLAN.md Phase 4 stop point).
--
-- Written separately from src/pricecatcher/summaries.py on purpose and shares no code with
-- it: it reads the RAW files (not data/clean), re-tidies area names itself, re-applies the
-- decimal-slip and low-price rules itself, and builds every area level with GROUPING SETS
-- instead of one query per level. If both ways agree, the numbers are very likely right.
--
-- Inputs, set by pricecatcher-verify:
--   views     raw_prices (date, premise_code, item_code, price), raw_premise (lookup_premise)
--   variables as_of DATE, held INTEGER[] (items on hold)
-- Outputs: tables v_item_prices, v_item_trends, v_price_index, v_item_prices_by_type, v_shop_rankings.

-- Areas: tidy spaces in state and district the same way the clean step promises to.
-- Only the 5 shop types of contract B2 (the raw file spells one as 'Pasar Basah ').
CREATE TEMP TABLE v_shops AS
SELECT premise_code,
       nullif(trim(regexp_replace(state, '\s+', ' ', 'g')), '') AS state,
       nullif(trim(regexp_replace(district, '\s+', ' ', 'g')), '') AS district,
       trim(premise_type) AS shop_type
FROM raw_premise
WHERE premise_code <> -1
  AND trim(premise_type) IN ('Hypermarket', 'Kedai Runcit', 'Pasar Basah', 'Pasar Mini', 'Pasar Raya / Supermarket');

-- Windows: 28 days ending on as_of, plus each earlier window inside the months we hold.
-- Month files are whole months, so history starts on the 1st of the earliest month; days
-- missing inside a month are source gaps, not missing history.
CREATE TEMP TABLE v_windows AS
SELECT name, getvariable('as_of') - back - 27 AS lo, getvariable('as_of') - back AS hi
FROM (VALUES ('now', 0), ('prev_28d', 28), ('year_ago', 364)) t(name, back)
WHERE name = 'now'
   OR getvariable('as_of') - back - 27 >= (SELECT date_trunc('month', min(date))::DATE FROM raw_prices);

CREATE TEMP TABLE v_reports AS
SELECT w.name AS win, p.date, p.premise_code, p.item_code, p.price, s.state, s.district, s.shop_type
FROM raw_prices p
JOIN v_windows w ON p.date >= w.lo AND p.date <= w.hi
JOIN v_shops s ON s.premise_code = p.premise_code
WHERE s.state IS NOT NULL;

-- State reference price per window: median across shops of each shop's median.
CREATE TEMP TABLE v_state_ref AS
SELECT win, item_code, state, median(m) AS ref, count(*) AS k
FROM (SELECT win, item_code, state, premise_code, median(price) AS m FROM v_reports GROUP BY ALL)
GROUP BY ALL;

-- Decimal slips out (>= 20x the state reference, only with >= 5 shops in the state).
CREATE TEMP TABLE v_no_slips AS
SELECT r.* FROM v_reports r JOIN v_state_ref f USING (win, item_code, state)
WHERE NOT (f.k >= 5 AND r.price >= 20 * f.ref - 1e-9);

-- Shop prices, held items out.
CREATE TEMP TABLE v_sp AS
SELECT win, item_code, premise_code, any_value(state) AS state, any_value(district) AS district,
       any_value(shop_type) AS shop_type, median(price) AS price, count(*) AS n
FROM v_no_slips
WHERE NOT list_contains(getvariable('held'), item_code)
GROUP BY win, item_code, premise_code;

CREATE TEMP TABLE v_item_prices AS
SELECT CASE grouping(state, district) WHEN 3 THEN 'national' WHEN 1 THEN 'state' ELSE 'district' END AS level,
       state, district, item_code,
       count(*) AS n_shops, sum(n) AS n_reports,
       if(count(*) >= 5, median(price), NULL) AS median_price,
       if(count(*) >= 5, quantile_cont(price, 0.25), NULL) AS p25,
       if(count(*) >= 5, quantile_cont(price, 0.75), NULL) AS p75,
       if(count(*) >= 15, 'normal', if(count(*) >= 5, 'low', 'none')) AS confidence
FROM v_sp WHERE win = 'now'
GROUP BY GROUPING SETS ((item_code), (item_code, state), (item_code, state, district))
HAVING NOT (grouping(district) = 0 AND district IS NULL);

-- Prices by shop type (contract B7a): national and state only.
CREATE TEMP TABLE v_item_prices_by_type AS
SELECT if(grouping(state) = 1, 'national', 'state') AS level, state, NULL::VARCHAR AS district,
       shop_type, item_code,
       count(*) AS n_shops, sum(n) AS n_reports,
       if(count(*) >= 5, median(price), NULL) AS median_price,
       if(count(*) >= 5, quantile_cont(price, 0.25), NULL) AS p25,
       if(count(*) >= 5, quantile_cont(price, 0.75), NULL) AS p75,
       if(count(*) >= 15, 'normal', if(count(*) >= 5, 'low', 'none')) AS confidence
FROM v_sp WHERE win = 'now'
GROUP BY GROUPING SETS ((item_code, shop_type), (item_code, shop_type, state));

-- Trends: only shops with reports in both windows.
CREATE TEMP TABLE v_item_trends AS
SELECT b.win AS comparison,
       CASE grouping(a.state, a.district) WHEN 3 THEN 'national' WHEN 1 THEN 'state' ELSE 'district' END AS level,
       a.state, a.district, a.item_code,
       count(*) AS n_matched_shops,
       if(count(*) >= 5, median(a.price), NULL) AS median_now,
       if(count(*) >= 5, median(b.price), NULL) AS median_before,
       if(count(*) >= 5, median(a.price) / median(b.price) - 1, NULL) AS change,
       if(count(*) >= 15, 'normal', if(count(*) >= 5, 'low', 'none')) AS confidence
FROM v_sp a JOIN v_sp b ON a.item_code = b.item_code AND a.premise_code = b.premise_code
WHERE a.win = 'now' AND b.win <> 'now'
GROUP BY GROUPING SETS ((b.win, a.item_code), (b.win, a.item_code, a.state), (b.win, a.item_code, a.state, a.district))
HAVING NOT (grouping(a.district) = 0 AND a.district IS NULL);

-- Overall price level: geometric mean of item ratios, items with >= 15 matched shops,
-- and a number only when at least 50 items qualify. Every area that has prices gets a row
-- for every earlier window, with 0 items if none qualify.
CREATE TEMP TABLE v_price_index AS
WITH qualifying AS (
    SELECT comparison, level, state, count(*) AS k,
           exp(sum(ln(median_now / median_before)) / count(*)) - 1 AS g
    FROM v_item_trends
    WHERE level IN ('national', 'state') AND n_matched_shops >= 15
    GROUP BY ALL),
areas AS (SELECT DISTINCT level, state FROM v_item_prices WHERE level IN ('national', 'state'))
SELECT w.name AS comparison, a.level, a.state, coalesce(q.k, 0) AS n_items,
       if(coalesce(q.k, 0) >= 50, q.g, NULL) AS change
FROM areas a
CROSS JOIN (SELECT name FROM v_windows WHERE name <> 'now') w
LEFT JOIN qualifying q ON q.comparison = w.name AND q.level = a.level AND q.state IS NOT DISTINCT FROM a.state;

-- Cheapest shops: >= 4 reports, not a suspicious low price, >= 5 shops left.
-- Suspicious low = shop median (slips out, held items still in) <= 1/3 of the state reference.
CREATE TEMP TABLE v_low AS
SELECT x.item_code, x.premise_code
FROM (SELECT item_code, state, premise_code, median(price) AS m FROM v_no_slips WHERE win = 'now' GROUP BY ALL) x
JOIN v_state_ref f ON f.win = 'now' AND f.item_code = x.item_code AND f.state = x.state
WHERE x.m <= f.ref / 3 + 1e-9;

-- Each shop's latest report in the window (slips out): the newest row by date, found with a
-- window function here (the pipeline uses arg_max).
CREATE TEMP TABLE v_latest AS
SELECT item_code, premise_code, price AS latest_price, date AS latest_date
FROM (SELECT item_code, premise_code, price, date,
             row_number() OVER (PARTITION BY item_code, premise_code ORDER BY date DESC) AS k
      FROM v_no_slips WHERE win = 'now')
WHERE k = 1;

CREATE TEMP TABLE v_eligible AS
SELECT s.*, l.latest_price, l.latest_date FROM v_sp s JOIN v_latest l USING (item_code, premise_code)
WHERE s.win = 'now' AND s.n >= 4
  AND NOT EXISTS (SELECT 1 FROM v_low x WHERE x.item_code = s.item_code AND x.premise_code = s.premise_code);

CREATE TEMP TABLE v_shop_rankings AS
SELECT level, state, district, item_code, premise_code, price AS shop_price, n AS n_reports, rank, n_ranked,
       latest_price, latest_date
FROM (
    SELECT 'state' AS level, state, NULL::VARCHAR AS district, item_code, premise_code, price, n, latest_price, latest_date,
           row_number() OVER (PARTITION BY state, item_code ORDER BY price, premise_code) AS rank,
           count(*) OVER (PARTITION BY state, item_code) AS n_ranked
    FROM v_eligible
    UNION ALL
    SELECT 'district', state, district, item_code, premise_code, price, n, latest_price, latest_date,
           row_number() OVER (PARTITION BY state, district, item_code ORDER BY price, premise_code),
           count(*) OVER (PARTITION BY state, district, item_code)
    FROM v_eligible WHERE district IS NOT NULL)
WHERE n_ranked >= 5;

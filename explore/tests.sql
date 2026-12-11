-- PriceCatcher reliability tests
-- Run from explore/data:  cd explore/data && duckdb < ../tests.sql
-- Monthly files here: pricecatcher_2025-11 .. 2026-12 (Dec 2026 is partial, to 11 Dec).
-- To read without downloading, replace 'pricecatcher_2026-11.parquet' with
--   'https://storage.data.gov.my/pricecatcher/pricecatcher_2026-11.parquet'
--
-- Item codes used:  1 = AYAM BERSIH STANDARD (1kg)      1109 = TELUR GRED A (30 biji)
--                   1589 = GULA PUTIH KASAR (1kg)        917 = TEPUNG GANDUM CAP SAUH (1kg)
--                   918 = MINYAK MASAK PAKET (1kg)
-- Change the district / item codes / dates to test your own area.

-- T0 Coverage: how many shops report in each district? (Below ~10, district answers are weak.)
SELECT trim(p.state) AS state, trim(p.district) AS district, count(DISTINCT f.premise_code) AS shops
FROM 'pricecatcher_2026-11.parquet' f JOIN 'lookup_premise.parquet' p USING (premise_code)
GROUP BY ALL ORDER BY shops;

-- T0b Which item code is actually used? The same product can have several codes.
SELECT f.item_code, i.item, i.unit, count(DISTINCT premise_code) AS shops_nov
FROM 'pricecatcher_2026-11.parquet' f JOIN 'lookup_item.parquet' i USING (item_code)
WHERE i.item ILIKE '%telur ayam%' GROUP BY ALL ORDER BY shops_nov DESC;

-- T1 Am I overpaying? Price range in my district over the last 28 days.
SELECT i.item, i.unit, count(DISTINCT premise_code) AS shops, count(*) AS obs,
  round(quantile_cont(price, 0.25), 2) AS p25, round(median(price), 2) AS median,
  round(quantile_cont(price, 0.75), 2) AS p75, max(date) AS latest
FROM 'pricecatcher_2026-1*.parquet' f
JOIN 'lookup_premise.parquet' p USING (premise_code) JOIN 'lookup_item.parquet' i USING (item_code)
WHERE trim(p.district) = 'Petaling' AND f.item_code IN (1, 1109)
  AND date > DATE '2026-12-11' - 28
GROUP BY ALL;

-- T2 Is the trend real? Median of all shops vs only shops present in both Nov 2025 and Nov 2026.
--    If the two columns diverge, the trend is partly caused by shops joining or leaving.
WITH f AS (SELECT * FROM 'pricecatcher_*.parquet' WHERE item_code = 1109 AND date >= DATE '2025-11-01'),
panel AS (SELECT premise_code FROM f GROUP BY 1
          HAVING bool_or(date < DATE '2025-12-01') AND bool_or(date >= DATE '2026-11-01'))
SELECT strftime(date, '%Y-%m') AS month,
  round(median(price), 2) AS all_shops, count(DISTINCT premise_code) AS n_all,
  round(median(price) FILTER (WHERE premise_code IN (SELECT * FROM panel)), 2) AS same_shops,
  count(DISTINCT premise_code) FILTER (WHERE premise_code IN (SELECT * FROM panel)) AS n_same
FROM f GROUP BY 1 ORDER BY 1;

-- T3 Where to buy? Cheapest shops in a district, last 28 days, at least 4 reports each.
SELECT p.premise, trim(p.premise_type) AS type, count(*) AS reports,
  round(median(price), 2) AS median_rm, max(date) AS last_seen
FROM 'pricecatcher_2026-1*.parquet' f JOIN 'lookup_premise.parquet' p USING (premise_code)
WHERE item_code = 1 AND trim(p.district) = 'Petaling' AND date > DATE '2026-12-11' - 28
GROUP BY ALL HAVING reports >= 4 ORDER BY median_rm LIMIT 10;

-- T4 Which kind of shop is cheapest for a basket? Only shops that priced all 5 items.
WITH x AS (SELECT premise_code, item_code, median(price) AS px
           FROM 'pricecatcher_2026-11.parquet' WHERE item_code IN (1, 1109, 1589, 917, 918) GROUP BY ALL),
b AS (SELECT premise_code, sum(px) AS basket FROM x GROUP BY 1 HAVING count(*) = 5)
SELECT trim(p.premise_type) AS type, count(*) AS shops, round(median(basket), 2) AS median_basket_rm
FROM b JOIN 'lookup_premise.parquet' p USING (premise_code) GROUP BY 1 ORDER BY 3;

-- T5 Is this promo real? Latest price vs the shop's own 30-day median.
WITH f AS (SELECT * FROM 'pricecatcher_2026-1*.parquet' WHERE item_code = 1 AND date > DATE '2026-12-11' - 30),
s AS (SELECT premise_code, median(price) AS med30, arg_max(price, date) AS latest, max(date) AS d
      FROM f GROUP BY 1 HAVING count(*) >= 8)
SELECT p.premise, trim(p.premise_type) AS type, d AS latest_date, latest, round(med30, 2) AS med30,
  round(100 * (latest / med30 - 1), 1) AS pct_vs_own_normal
FROM s JOIN 'lookup_premise.parquet' p USING (premise_code) ORDER BY pct_vs_own_normal LIMIT 10;

-- T6 How noisy is a weekly number? Watch the shops column: a week with far fewer shops is weaker.
SELECT date_trunc('week', date) AS wk, round(median(price), 2) AS med, count(DISTINCT premise_code) AS shops
FROM 'pricecatcher_2026-*.parquet' WHERE item_code = 1 AND date >= DATE '2026-09-28'
GROUP BY 1 ORDER BY 1;

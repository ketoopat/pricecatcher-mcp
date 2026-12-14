, low AS (  -- a shop at a third of its state's middle price or less: probably a different pack size
  SELECT x.item_code, x.premise_code
  FROM (SELECT item_code, state, premise_code, median(price) AS m FROM kept WHERE win = 'now' GROUP BY ALL) x
  JOIN state_ref f ON f.win = 'now' AND f.item_code = x.item_code AND f.state = x.state
  WHERE x.m <= f.ref / 3 + 1e-9
),
latest AS (  -- each shop's newest report in the window
  SELECT item_code, premise_code, arg_max(price, date) AS latest_price, max(date) AS latest_date
  FROM kept WHERE win = 'now' GROUP BY ALL
),
eligible AS (  -- ranked shops: at least 4 reports and not a suspiciously low price
  SELECT s.*, l.latest_price, l.latest_date
  FROM shop_prices s JOIN latest l USING (item_code, premise_code)
  WHERE s.win = 'now' AND s.n >= 4 AND {{area_s}}
    AND NOT EXISTS (SELECT 1 FROM low x WHERE x.item_code = s.item_code AND x.premise_code = s.premise_code)
)
SELECT * FROM (
  SELECT row_number() OVER (ORDER BY price, premise_code) AS rank, count(*) OVER () AS n_ranked,
         premise_code, shop_type, price AS shop_price, n AS n_reports, latest_price, latest_date
  FROM eligible)
WHERE n_ranked >= 5 AND {{type_filter}}  -- the rank is among all shops, before any shop-type filter
ORDER BY rank
LIMIT {{limit}};

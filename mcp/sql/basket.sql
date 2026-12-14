, per_item AS (
  SELECT item_code, count(*) AS n_shops, median(price) AS middle_price
  FROM shop_prices WHERE win = 'now' AND {{area}} GROUP BY item_code
)
SELECT item_code, n_shops, middle_price, sum(middle_price) OVER () AS total
FROM per_item
ORDER BY item_code;
-- The total counts only if every item has at least 5 shops in the area.

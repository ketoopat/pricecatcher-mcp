SELECT item_code, count(*) AS n_shops, sum(n) AS n_reports,
       median(price) AS middle_price, quantile_cont(price, 0.25) AS p25, quantile_cont(price, 0.75) AS p75
FROM shop_prices
WHERE win = 'now' AND {{area}}
GROUP BY item_code
ORDER BY item_code;
-- Fewer than 5 shops: Harga Terbuka shows no number. 5 to 14: low confidence. 15 or more: normal.

SELECT b.win AS comparison, count(*) AS matched_shops,
       median(a.price) AS middle_now, median(b.price) AS middle_before,
       median(a.price) / median(b.price) - 1 AS change
FROM shop_prices a
JOIN shop_prices b ON a.item_code = b.item_code AND a.premise_code = b.premise_code
WHERE a.win = 'now' AND b.win <> 'now' AND {{area_a}}
GROUP BY b.win
ORDER BY b.win;
-- Only the same shops in both windows count, so shops joining or leaving can't make a trend.

"""Contract B6: the two outlier rules, shared by the quality checks (Phase 2) and the summaries (Phase 4).

Both rules compare against the item's median price in the same state over the same
28-day window, "one shop, one vote" (the median across shops of each shop's median).

  decimal slip            one report >= 20x the state median, only where the state has
                          >= 5 shops for the item. Left out of every summary.
  suspicious low price    a shop price (slips left out) <= 1/3 of the state median.
                          Kept in medians, left out of cheapest-shop lists.

Rows are flagged, never deleted.
"""

from __future__ import annotations

from datetime import date, timedelta

WINDOW_DAYS = 28              # contract B3 / C2
MIN_SHOPS = 5                 # contract B4 / C5
SLIP_FACTOR = 20              # contract B6
LOW_DIVISOR = 3               # contract B6: <= 1/3 of the state median (divide, don't multiply by 0.333…)
# Prices are compared as floating point numbers. Rules say "or more" / "or less", so a value
# exactly on the line must count; this margin absorbs rounding (e.g. 8.7 / 3 vs 2.9).
EPS = 1e-9


def window(as_of: date, days: int = WINDOW_DAYS) -> tuple[date, date]:
    """The calendar days of a window ending on as_of, both ends included."""
    return as_of - timedelta(days=days - 1), as_of


def flag(con, source: str, as_of: date, prefix: str = "") -> None:
    """Create tables {prefix}slips and {prefix}low_shops for the 28 days ending on as_of.

    `source` is a table or view with columns date, premise_code, item_code, price, state.
    Rows without a state can't be compared and are never flagged.
    """
    start, end = window(as_of)
    win, med = f"{prefix}outlier_win", f"{prefix}state_med"
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE {win} AS
        SELECT date, premise_code, item_code, price, state FROM {source}
        WHERE date BETWEEN DATE '{start}' AND DATE '{end}' AND state IS NOT NULL""")
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE {med} AS
        SELECT item_code, state, median(shop_price) AS state_median, count(*) AS n_shops
        FROM (SELECT item_code, state, premise_code, median(price) AS shop_price FROM {win} GROUP BY ALL)
        GROUP BY ALL""")
    con.execute(f"""
        CREATE OR REPLACE TABLE {prefix}slips AS
        SELECT w.*, s.state_median, round(w.price / s.state_median, 1) AS times_median
        FROM {win} w JOIN {med} s USING (item_code, state)
        WHERE s.n_shops >= {MIN_SHOPS} AND w.price >= {SLIP_FACTOR} * s.state_median - {EPS}""")
    con.execute(f"""
        CREATE OR REPLACE TABLE {prefix}low_shops AS
        SELECT x.*, s.state_median, round(x.shop_price / s.state_median, 2) AS share_of_median
        FROM (SELECT item_code, state, premise_code, median(price) AS shop_price, count(*) AS reports
              FROM {win} ANTI JOIN {prefix}slips USING (date, premise_code, item_code) GROUP BY ALL) x
        JOIN {med} s USING (item_code, state)
        WHERE x.shop_price <= s.state_median / {LOW_DIVISOR} + {EPS}""")

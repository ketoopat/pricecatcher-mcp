"""Phase 4: the numbers users see.

Reads data/clean/ (Phase 3) and data/quality/accepted.json, and writes data/summary/:

  item_prices.parquet     per item and area: shops, reports, median price, typical range
                          (p25–p75) and confidence, over the 28 days ending on the as-of date
  item_trends.parquet     per item and area: the change against an earlier window,
                          on the same shops only (shops with reports in both windows)
  price_index.parquet     overall price level per area: geometric mean of item changes
  price_index_items.parquet   which items went into each index, and why others didn't
  item_prices_by_type.parquet  the same as item_prices, split by shop type (national and state)
  shop_rankings.parquet   cheapest shops per item and area, with each shop's latest price and date
  manifest.json           as-of date, windows, what was left out and why, rule values

Rules (docs/data-contract.md):
  - "one shop, one vote": a shop's price is the median of its reports in the window; area
    numbers are the median (and p25/p75, linear interpolation) across shop prices    (B3)
  - every number is for one item code; codes are never pooled                         (B3)
  - fewer than 5 shops: no number; 5–14: low confidence; 15 or more: normal            (B4)
  - only the 5 shop types in B2; decimal slips and held items (unit changed) left out (B2, B6)
  - trends and the index use only shops with reports in both windows                 (B5)
  - an item enters an index with >= 15 matched shops; an index needs >= 50 items     (C4)
  - prices by shop type: national and state only                                     (B7a, C10)
  - a ranked shop's latest price: its most recent report in the window, slips out;
    the rank stays on the 28-day shop price                                          (B7, C11)
  - full precision throughout; rounding happens only where numbers are shown          (B3)
Areas: the whole country, a state, or a district within its state.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import duckdb

from pricecatcher import outliers
from pricecatcher.outliers import MIN_SHOPS, WINDOW_DAYS

NORMAL_SHOPS = 15             # contract B4: 15 or more shops = normal confidence
INDEX_MIN_MATCHED = 15        # contract C4a (v1.2): an item enters the index with >= 15 matched shops
INDEX_MIN_ITEMS = 50          # contract C4c (v1.2): an area's index is shown only with >= 50 items
RANK_MIN_REPORTS = 4          # contract B7
RANK_MIN_SHOPS = 5            # contract B7
# Earlier windows a trend can compare against. Both are whole weeks back, so each window
# holds the same weekdays (the big weekly survey day moves, so this matters).
COMPARISONS = {"prev_28d": 28, "year_ago": 364}

# Contract B2: only these shop types are in. Others (e.g. Borong, restaurants) are left out and counted.
SHOP_TYPES = ("Hypermarket", "Kedai Runcit", "Pasar Basah", "Pasar Mini", "Pasar Raya / Supermarket")

# Area levels and the columns that name an area (missing ones are NULL).
LEVELS = {"national": [], "state": ["state"], "district": ["state", "district"]}
RANK_LEVELS = ("state", "district")
INDEX_LEVELS = ("national", "state")
TYPE_LEVELS = ("national", "state")   # contract C10: by district, only 19% would have a number
TABLES = ("item_prices", "item_trends", "price_index", "price_index_items", "item_prices_by_type", "shop_rankings")


class SummaryError(Exception):
    """The inputs don't fit together (e.g. clean tables built from another accepted load)."""


def _q(path: Path) -> str:
    return "'" + str(path).replace("'", "''") + "'"


def _area_cols(level: str, alias: str = "") -> str:
    a = f"{alias}." if alias else ""
    cols = LEVELS[level]
    state = f"{a}state" if "state" in cols else "NULL::VARCHAR"
    district = f"{a}district" if "district" in cols else "NULL::VARCHAR"
    return f"'{level}' AS level, {state} AS state, {district} AS district"


def _level_filter(level: str, alias: str = "") -> str:
    a = f"{alias}." if alias else ""
    return f"{a}district IS NOT NULL" if level == "district" else "TRUE"


def _confidence(n: str) -> str:
    return (f"CASE WHEN {n} < {MIN_SHOPS} THEN 'none' WHEN {n} < {NORMAL_SHOPS} THEN 'low' "
            f"ELSE 'normal' END")


def _shown(n: str, expr: str) -> str:
    """A number is shown only with at least MIN_SHOPS shops behind it (B4)."""
    return f"CASE WHEN {n} >= {MIN_SHOPS} THEN {expr} END"


def load(con, clean: Path, quality: Path) -> dict:
    """Create the view obs(date, premise_code, item_code, price, state, district, premise_type, in_scope)
    and return accepted.json.

    in_scope is false for shops of a type outside contract B2; state is NULL for shops not in the lookup.
    """
    accepted_path = quality / "accepted.json"
    if not accepted_path.exists():
        raise SummaryError("no accepted data yet (run pricecatcher-gates first)")
    accepted = json.loads(accepted_path.read_text())
    manifest = json.loads((clean / "manifest.json").read_text())
    if manifest.get("accepted_run") != accepted["run_id"]:
        raise SummaryError(f"clean tables come from run {manifest.get('accepted_run')}, but the accepted "
                           f"run is {accepted['run_id']}: run pricecatcher-clean first")
    con.execute(f"""
        CREATE OR REPLACE VIEW obs AS
        SELECT p.date, p.premise_code, p.item_code, p.price, s.state, s.district, s.premise_type,
               coalesce(s.premise_type IN {SHOP_TYPES}, FALSE) AS in_scope
        FROM read_parquet({_q(clean / 'prices.parquet')}) p
        LEFT JOIN read_parquet({_q(clean / 'premises.parquet')}) s USING (premise_code)""")
    return accepted


def compute(con, as_of: date, held: list[int]) -> dict:
    """Build the summary tables in `con` for the 28 days ending on as_of. Needs the view obs."""
    # "NOT IN (NULL)" is never true, so an empty hold list must not become an empty IN list.
    held_filter = f"o.item_code NOT IN ({', '.join(str(int(i)) for i in held)})" if held else "TRUE"
    # History starts on the first day of the earliest accepted month. Days missing inside a
    # month are gaps in the source (B3: not filled in), not missing history.
    first = con.execute("SELECT min(date) FROM obs").fetchall()[0][0]
    first_day = first.replace(day=1) if first else None
    windows = {"now": outliers.window(as_of)}
    available, skipped = [], {}
    for name, back in COMPARISONS.items():
        start, end = outliers.window(as_of - timedelta(days=back))
        if first_day is None or start < first_day:
            skipped[name] = f"needs data from {start}; accepted data starts {first_day}"
            continue
        windows[name] = (start, end)
        available.append(name)

    # Shop prices per window: slips and held items left out, shops without a state can't be placed.
    con.execute("CREATE OR REPLACE TEMP VIEW obs_in AS SELECT * FROM obs WHERE in_scope")
    for name, (start, end) in windows.items():
        outliers.flag(con, "obs_in", end, prefix=f"{name}_")
        con.execute(f"""
            CREATE OR REPLACE TABLE shop_{name} AS
            SELECT o.item_code, o.premise_code, o.state, o.district, o.premise_type,
                   median(o.price) AS shop_price, count(*) AS n_reports,
                   arg_max(o.price, o.date) AS latest_price, max(o.date) AS latest_date
            FROM obs_in o ANTI JOIN {name}_slips s USING (date, premise_code, item_code)
            WHERE o.date BETWEEN DATE '{start}' AND DATE '{end}' AND o.state IS NOT NULL
              AND {held_filter}
            GROUP BY ALL""")

    start, end = windows["now"]
    con.execute("CREATE OR REPLACE TABLE item_prices AS " + " UNION ALL ".join(f"""
        SELECT DATE '{as_of}' AS as_of, DATE '{start}' AS window_start, DATE '{end}' AS window_end,
               {_area_cols(level)}, item_code,
               count(*) AS n_shops, sum(n_reports)::BIGINT AS n_reports,
               {_shown('count(*)', 'median(shop_price)')} AS median_price,
               {_shown('count(*)', 'quantile_cont(shop_price, 0.25)')} AS p25,
               {_shown('count(*)', 'quantile_cont(shop_price, 0.75)')} AS p75,
               {_confidence('count(*)')} AS confidence
        FROM shop_now WHERE {_level_filter(level)} GROUP BY ALL""" for level in LEVELS))

    # Prices by shop type (B7a): the same numbers, split by the 5 shop types, national and state only.
    con.execute("CREATE OR REPLACE TABLE item_prices_by_type AS " + " UNION ALL ".join(f"""
        SELECT DATE '{as_of}' AS as_of, DATE '{start}' AS window_start, DATE '{end}' AS window_end,
               {_area_cols(level)}, premise_type AS shop_type, item_code,
               count(*) AS n_shops, sum(n_reports)::BIGINT AS n_reports,
               {_shown('count(*)', 'median(shop_price)')} AS median_price,
               {_shown('count(*)', 'quantile_cont(shop_price, 0.25)')} AS p25,
               {_shown('count(*)', 'quantile_cont(shop_price, 0.75)')} AS p75,
               {_confidence('count(*)')} AS confidence
        FROM shop_now WHERE {_level_filter(level)} GROUP BY ALL""" for level in TYPE_LEVELS))

    trend_parts = []
    for name in available:
        b_start, b_end = windows[name]
        for level in LEVELS:
            trend_parts.append(f"""
                SELECT DATE '{as_of}' AS as_of, '{name}' AS comparison,
                       DATE '{start}' AS window_start, DATE '{end}' AS window_end,
                       DATE '{b_start}' AS before_start, DATE '{b_end}' AS before_end,
                       {_area_cols(level, 'n')}, n.item_code,
                       count(*) AS n_matched_shops,
                       {_shown('count(*)', 'median(n.shop_price)')} AS median_now,
                       {_shown('count(*)', 'median(b.shop_price)')} AS median_before,
                       {_shown('count(*)', 'median(n.shop_price) / median(b.shop_price) - 1')} AS change,
                       {_confidence('count(*)')} AS confidence
                FROM shop_now n JOIN shop_{name} b USING (item_code, premise_code)
                WHERE {_level_filter(level, 'n')} GROUP BY ALL""")
    con.execute("CREATE OR REPLACE TABLE item_trends AS " + (" UNION ALL ".join(trend_parts) if trend_parts else
                f"SELECT * FROM ({_empty_trends()}) WHERE FALSE"))

    # Overall price level (B5): each item's change on its own matched shops, combined with a
    # geometric mean over the items with enough matched shops in both windows (C4a, C4b).
    # An area with too few items keeps its row but shows no number (C4c).
    con.execute(f"""
        CREATE OR REPLACE TABLE price_index_items AS
        SELECT as_of, comparison, level, state, window_start, window_end, before_start, before_end,
               item_code, n_matched_shops, median_now / median_before AS ratio,
               n_matched_shops >= {INDEX_MIN_MATCHED} AS included,
               CASE WHEN n_matched_shops < {INDEX_MIN_MATCHED}
                    THEN 'under {INDEX_MIN_MATCHED} matched shops' END AS left_out_because
        FROM item_trends WHERE level IN {tuple(INDEX_LEVELS)}""")
    # Every area gets a row for every comparison, even with 0 items, so "not enough items"
    # can't be mistaken for a missing area (C4c).
    comparisons = " UNION ALL ".join(
        f"SELECT '{n}' AS comparison, DATE '{windows[n][0]}' AS before_start, DATE '{windows[n][1]}' AS before_end"
        for n in available) or "SELECT NULL::VARCHAR AS comparison, NULL::DATE AS before_start, NULL::DATE AS before_end WHERE FALSE"
    con.execute(f"""
        CREATE OR REPLACE TABLE price_index AS
        SELECT DATE '{as_of}' AS as_of, c.comparison, a.level, a.state,
               DATE '{start}' AS window_start, DATE '{end}' AS window_end, c.before_start, c.before_end,
               coalesce(x.n_items, 0) AS n_items,
               CASE WHEN coalesce(x.n_items, 0) >= {INDEX_MIN_ITEMS} THEN x.change END AS change
        FROM (SELECT DISTINCT level, state FROM item_prices WHERE level IN {tuple(INDEX_LEVELS)}) a
        CROSS JOIN ({comparisons}) c
        LEFT JOIN (SELECT comparison, level, state, count(*) AS n_items, exp(avg(ln(ratio))) - 1 AS change
                   FROM price_index_items WHERE included GROUP BY ALL) x
          ON x.comparison = c.comparison AND x.level = a.level AND x.state IS NOT DISTINCT FROM a.state""")

    # Cheapest shops (B7): >= 4 reports, not a suspicious low price, and >= 5 shops left.
    con.execute("CREATE OR REPLACE TABLE shop_rankings AS " + " UNION ALL ".join(f"""
        SELECT *, row_number() OVER (PARTITION BY state, district, item_code ORDER BY shop_price, premise_code) AS rank,
               count(*) OVER (PARTITION BY state, district, item_code) AS n_ranked
        FROM (SELECT DATE '{as_of}' AS as_of, {_area_cols(level, 's')}, s.item_code, s.premise_code,
                     s.shop_price, s.n_reports, s.latest_price, s.latest_date
              FROM shop_now s ANTI JOIN now_low_shops l USING (item_code, premise_code)
              WHERE {_level_filter(level, 's')} AND s.n_reports >= {RANK_MIN_REPORTS})
        QUALIFY n_ranked >= {RANK_MIN_SHOPS}""" for level in RANK_LEVELS))

    counts = lambda sql: con.execute(sql).fetchall()[0][0]  # noqa: E731
    return {
        "as_of": as_of.isoformat(),
        "window": {"start": start.isoformat(), "end": end.isoformat(), "days": WINDOW_DAYS},
        "comparisons": {n: {"before_start": windows[n][0].isoformat(), "before_end": windows[n][1].isoformat()}
                        for n in available},
        "comparisons_skipped": skipped,
        "left_out": {
            "decimal_slips_in_window": counts("SELECT count(*) FROM now_slips"),
            "held_items": sorted(int(i) for i in held),
            "reports_from_unknown_shops_in_window": counts(
                f"SELECT count(*) FROM obs WHERE state IS NULL AND date BETWEEN DATE '{start}' AND DATE '{end}'"),
            "reports_from_other_shop_types_in_window": counts(
                f"SELECT count(*) FROM obs WHERE state IS NOT NULL AND NOT in_scope "
                f"AND date BETWEEN DATE '{start}' AND DATE '{end}'"),
            "suspicious_low_shop_prices_in_window": counts("SELECT count(*) FROM now_low_shops"),
        },
        "rules": {"min_shops": MIN_SHOPS, "normal_shops": NORMAL_SHOPS, "index_min_matched_shops": INDEX_MIN_MATCHED,
                  "index_min_items": INDEX_MIN_ITEMS,
                  "rank_min_reports": RANK_MIN_REPORTS, "rank_min_shops": RANK_MIN_SHOPS,
                  "percentiles": "quantile_cont (linear)", "index": "geometric mean of item median ratios"},
        "rows": {t: counts(f"SELECT count(*) FROM {t}") for t in TABLES},
    }


def _empty_trends() -> str:
    return ("SELECT NULL::DATE AS as_of, NULL::VARCHAR AS comparison, NULL::DATE AS window_start, "
            "NULL::DATE AS window_end, NULL::DATE AS before_start, NULL::DATE AS before_end, "
            "NULL::VARCHAR AS level, NULL::VARCHAR AS state, NULL::VARCHAR AS district, NULL::BIGINT AS item_code, "
            "NULL::BIGINT AS n_matched_shops, NULL::DOUBLE AS median_now, NULL::DOUBLE AS median_before, "
            "NULL::DOUBLE AS change, NULL::VARCHAR AS confidence")


def build(clean: Path, quality: Path, out: Path, as_of: date | None = None) -> dict:
    """Write data/summary/ (into a temporary folder first, then swapped in)."""
    con = duckdb.connect()
    accepted = load(con, clean, quality)
    accepted_as_of = date.fromisoformat(accepted["as_of"])
    as_of = as_of or accepted_as_of
    if as_of > accepted_as_of:
        raise SummaryError(f"as-of {as_of} is after the accepted data ({accepted_as_of})")
    info = compute(con, as_of, accepted.get("held_items", []))

    building = out.with_name(out.name + ".building")
    shutil.rmtree(building, ignore_errors=True)
    building.mkdir(parents=True)
    for t in TABLES:
        con.execute(f"COPY (SELECT * FROM {t} ORDER BY ALL) TO {_q(building / (t + '.parquet'))} (FORMAT parquet)")
    manifest = {
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "accepted_run": accepted["run_id"],
        "data_as_of": accepted["as_of"],
        **info,
    }
    (building / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    shutil.rmtree(out, ignore_errors=True)
    building.rename(out)
    return manifest


def main(argv: list[str] | None = None) -> int:
    root = Path(__file__).resolve().parents[2]
    p = argparse.ArgumentParser(description="Phase 4: build the summary tables from the clean data.")
    p.add_argument("--clean", type=Path, default=root / "data" / "clean")
    p.add_argument("--quality", type=Path, default=root / "data" / "quality")
    p.add_argument("--out", type=Path, default=root / "data" / "summary")
    p.add_argument("--as-of", type=date.fromisoformat, help="end the window on an earlier day (default: data as of)")
    args = p.parse_args(argv)
    try:
        m = build(args.clean, args.quality, args.out, args.as_of)
    except SummaryError as e:
        print(f"SUMMARIES FAILED: {e}", file=sys.stderr)
        return 1
    print(f"summaries as of {m['as_of']} (window {m['window']['start']} to {m['window']['end']})")
    for t, n in m["rows"].items():
        print(f"  {t:<18} {n:>8,} rows")
    for name, why in m["comparisons_skipped"].items():
        print(f"  trend {name}: skipped ({why})")
    lo = m["left_out"]
    print(f"  left out: {lo['decimal_slips_in_window']} decimal slip(s), {len(lo['held_items'])} held item(s), "
          f"{lo['reports_from_unknown_shops_in_window']} report(s) from unknown shops, "
          f"{lo['reports_from_other_shop_types_in_window']} from other shop types")
    return 0


if __name__ == "__main__":
    sys.exit(main())

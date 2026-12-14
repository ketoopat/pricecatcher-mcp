"""Tests for Phase 4: summaries, and the independent recomputation that checks them.

Most tests write a tiny world straight to disk (raw files, accepted.json and clean tables)
and look at one rule at a time. The last tests run the real chain end to end.
"""

from __future__ import annotations

import csv
import json
import math
from datetime import date, timedelta
from pathlib import Path

import duckdb
import pytest

from conftest import PRICE_COLUMNS, write_parquet
from pricecatcher import clean, summaries, verify
from test_clean import gloss  # noqa: F401  (fixture)
from test_gates import Source, src  # noqa: F401  (fixture)

AS_OF = date(2026, 12, 11)
PREMISE_COLUMNS = ("premise_code BIGINT, premise VARCHAR, address VARCHAR, premise_type VARCHAR, "
                   "state VARCHAR, district VARCHAR")


# One report in early October, so the October month file exists and windows reaching back
# into October count as covered history.
OCTOBER = [(date(2026, 10, 1), 1, 999, 1.0)]


def day(back: int) -> date:
    return AS_OF - timedelta(days=back)


class World:
    """Raw files, accepted.json and clean tables for a handful of rows."""

    def __init__(self, root: Path):
        self.root = root
        self.raw, self.clean, self.quality, self.out = (root / n for n in ("raw", "clean", "quality", "summary"))
        self.types: dict[int, str] = {}   # shop code -> raw premise_type (default Kedai Runcit)

    def write(self, rows, shops, held=(), as_of=AS_OF, run_id="2026-12-11T130000Z"):
        """rows: (date, shop, item, price). shops: {code: (state, district)}."""
        files = {}
        for month in sorted({f"{r[0]:%Y-%m}" for r in rows}):
            path = self.raw / f"pricecatcher_{month}" / "x.parquet"
            path.parent.mkdir(parents=True, exist_ok=True)
            month_rows = [r for r in rows if f"{r[0]:%Y-%m}" == month]
            write_parquet(path, PRICE_COLUMNS, month_rows)
            files[f"pricecatcher_{month}"] = {"stored_path": f"pricecatcher_{month}/x.parquet", "row_count": len(month_rows)}
        lookup = [(c, f"KEDAI {c}", "JALAN", self.types.get(c, "Kedai Runcit"), s, d) for c, (s, d) in shops.items()]
        path = self.raw / "lookup_premise" / "x.parquet"
        path.parent.mkdir(parents=True, exist_ok=True)
        write_parquet(path, PREMISE_COLUMNS, lookup)
        files["lookup_premise"] = {"stored_path": "lookup_premise/x.parquet"}
        self.quality.mkdir(parents=True, exist_ok=True)
        (self.quality / "accepted.json").write_text(json.dumps(
            {"run_id": run_id, "as_of": as_of.isoformat(), "held_items": list(held), "files": files}))
        # Clean tables as Phase 3 makes them: prices unchanged, area names tidied.
        self.clean.mkdir(parents=True, exist_ok=True)
        write_parquet(self.clean / "prices.parquet", PRICE_COLUMNS, rows)
        tidy = lambda v: " ".join(v.split()) or None if v else None  # noqa: E731
        write_parquet(self.clean / "premises.parquet", "premise_code BIGINT, state VARCHAR, district VARCHAR, premise_type VARCHAR",
                      [(c, tidy(s), tidy(d), tidy(self.types.get(c, "Kedai Runcit"))) for c, (s, d) in shops.items()])
        (self.clean / "manifest.json").write_text(json.dumps({"accepted_run": run_id}))

    def build(self, as_of=None) -> dict:
        return summaries.build(self.clean, self.quality, self.out, as_of)

    def rows(self, table: str, where: str = "TRUE") -> list[dict]:
        rel = duckdb.sql(f"SELECT * FROM '{self.out}/{table}.parquet' WHERE {where}")
        return [dict(zip(rel.columns, r)) for r in rel.fetchall()]

    def one(self, table: str, where: str) -> dict:
        got = self.rows(table, where)
        assert len(got) == 1, got
        return got[0]

    def verify(self, golden: Path | None = None) -> dict:
        return verify.run(self.raw, self.clean, self.quality, self.out, golden or self.root / "no-golden.csv")


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def shops_in(state="Selangor", district="Petaling", codes=range(1, 6)):
    return {c: (state, district) for c in codes}


def price_row(w, item=1, level="state", state="Selangor", district=None):
    where = f"item_code = {item} AND level = '{level}' AND state IS NOT DISTINCT FROM {repr(state) if state else 'NULL'}"
    where += f" AND district IS NOT DISTINCT FROM {repr(district) if district else 'NULL'}"
    return w.one("item_prices", where)


# ---------- definitions (contract B3) ----------

def test_one_shop_one_vote(world):
    # Shop 1 reports 10 times at RM20; four shops report once at RM10. One vote each: median RM10.
    rows = [(day(i), 1, 1, 20.0) for i in range(10)] + [(day(0), s, 1, 10.0) for s in range(2, 6)]
    world.write(rows, shops_in())
    world.build()
    r = price_row(world)
    assert (r["n_shops"], r["n_reports"], r["median_price"]) == (5, 14, 10.0)


def test_typical_range_uses_linear_percentiles(world):
    rows = [(day(0), s, 1, p) for s, p in zip(range(1, 6), [1.0, 2.0, 3.0, 4.0, 10.0])]
    world.write(rows, shops_in())
    world.build()
    r = price_row(world)
    assert (r["p25"], r["median_price"], r["p75"]) == (2.0, 3.0, 4.0)


def test_a_shop_price_is_the_median_of_its_own_reports(world):
    rows = [(day(0), 1, 1, 1.0), (day(1), 1, 1, 2.0), (day(2), 1, 1, 9.0)] + \
           [(day(0), s, 1, 2.0) for s in range(2, 6)]
    world.write(rows, shops_in())
    world.build()
    top = world.rows("shop_rankings", "level = 'state' AND premise_code = 1")
    assert top == []  # 3 reports: not enough for a ranking (B7) ...
    assert price_row(world)["median_price"] == 2.0  # ... but its median (2.0) still votes


def test_window_is_28_days_ending_on_the_as_of_date(world):
    rows = [(day(0), s, 1, 10.0) for s in range(1, 6)]
    rows += [(day(27), 1, 1, 99.0),    # first day of the window: in
             (day(28), 2, 1, 99.0)]    # the day before: out
    world.write(rows, shops_in())
    m = world.build()
    assert m["window"] == {"start": "2026-11-14", "end": "2026-12-11", "days": 28}
    assert price_row(world)["n_reports"] == 6


def test_different_items_are_never_pooled(world):
    rows = [(day(0), s, item, p) for s in range(1, 6) for item, p in ((1, 10.0), (1109, 15.0))]
    world.write(rows, shops_in())
    world.build()
    assert price_row(world, 1)["median_price"] == 10.0
    assert price_row(world, 1109)["median_price"] == 15.0


def test_areas_national_state_and_district(world):
    shops = {**shops_in("Selangor", "Petaling", range(1, 6)), **shops_in("Selangor", "Klang", range(6, 11)),
             **shops_in("Johor", "Muar", range(11, 16)), 16: ("Johor", None)}
    rows = [(day(0), s, 1, 10.0 + s) for s in shops]
    world.write(rows, shops)
    world.build()
    assert price_row(world, level="national", state=None)["n_shops"] == 16
    assert price_row(world, state="Johor")["n_shops"] == 6          # the shop with no district counts here
    assert price_row(world, level="district", state="Selangor", district="Klang")["n_shops"] == 5
    assert world.rows("item_prices", "level = 'district' AND district IS NULL") == []


# ---------- confidence (B4) ----------

@pytest.mark.parametrize("n, confidence, shown", [(4, "none", False), (5, "low", True),
                                                   (14, "low", True), (15, "normal", True)])
def test_confidence_and_minimum_shops(world, n, confidence, shown):
    world.write([(day(0), s, 1, 10.0) for s in range(1, n + 1)], shops_in(codes=range(1, n + 1)))
    world.build()
    r = price_row(world)
    assert (r["n_shops"], r["confidence"]) == (n, confidence)
    assert (r["median_price"] is not None, r["p25"] is not None, r["p75"] is not None) == (shown,) * 3


# ---------- what is left out (B2, B6) ----------

def test_decimal_slip_is_left_out_of_the_summary(world):
    rows = [(day(0), s, 1, 10.0) for s in range(1, 6)] + [(day(1), 1, 1, 200.0)]  # 20x: a slip
    world.write(rows, shops_in())
    m = world.build()
    assert price_row(world)["n_reports"] == 5
    assert m["left_out"]["decimal_slips_in_window"] == 1


def test_held_items_are_left_out_and_no_holds_leaves_everything_in(world):
    rows = [(day(0), s, item, 10.0) for s in range(1, 6) for item in (1, 1109)]
    world.write(rows, shops_in(), held=[1109])
    world.build()
    assert {r["item_code"] for r in world.rows("item_prices")} == {1}
    world.write(rows, shops_in(), held=[])   # an empty hold list must not drop every row
    world.build()
    assert {r["item_code"] for r in world.rows("item_prices")} == {1, 1109}


def test_shops_without_a_state_are_left_out_and_counted(world):
    shops = {**shops_in(), 99: (None, None)}
    world.write([(day(0), s, 1, 10.0) for s in shops], shops)
    m = world.build()
    assert price_row(world, level="national", state=None)["n_shops"] == 5
    assert m["left_out"]["reports_from_unknown_shops_in_window"] == 1


def test_only_the_five_shop_types_are_in(world):
    world.types = {6: "Borong", 7: "Restoran Melayu", 1: "Pasar Basah "}   # 'Pasar Basah ' is in, spaces and all
    world.write([(day(0), s, 1, 10.0) for s in range(1, 8)], shops_in(codes=range(1, 8)))
    m = world.build()
    assert price_row(world, level="national", state=None)["n_shops"] == 5
    assert m["left_out"]["reports_from_other_shop_types_in_window"] == 2


# ---------- trends and the price index (B5, C4) ----------

def test_trend_uses_only_shops_present_in_both_windows(world):
    rows = [(day(30), s, 1, 10.0) for s in range(1, 6)] + [(day(0), s, 1, 11.0) for s in range(1, 6)]
    rows += [(day(0), 6, 1, 50.0)]           # a new, dear shop: can't create a trend
    rows += [(day(30), 7, 1, 1.0)]           # a shop that left: can't either
    world.write(rows + OCTOBER, shops_in(codes=range(1, 8)))
    world.build()
    t = world.one("item_trends", "comparison = 'prev_28d' AND level = 'state' AND item_code = 1")
    assert t["n_matched_shops"] == 5 and math.isclose(t["change"], 0.10)


@pytest.mark.parametrize("n_items, shown", [(50, True), (49, False)])
def test_index_is_a_geometric_mean_over_items_with_15_matched_shops(world, n_items, shown):
    codes = range(1, 16)
    rows = []
    for item in range(1, n_items + 1):
        up = item % 2 == 1                                             # odd items +10%, even items back down
        for s in codes:
            rows += [(day(30), s, item, 10.0 if up else 11.0), (day(0), s, item, 11.0 if up else 10.0)]
    if n_items % 2:                                                    # keep the ups and downs balanced
        rows = [r for r in rows if r[2] != n_items] + [(day(b), s, n_items, 10.0) for s in codes for b in (30, 0)]
    for s in range(1, 15):                                             # 14 matched shops: left out
        rows += [(day(30), s, 999_9, 10.0), (day(0), s, 999_9, 20.0)]
    world.write(rows + OCTOBER, shops_in(codes=codes))
    world.build()
    idx = world.one("price_index", "comparison = 'prev_28d' AND level = 'national'")
    assert idx["n_items"] == n_items
    if shown:
        assert abs(idx["change"]) < 1e-12
    else:
        assert idx["change"] is None                                   # under 50 items: no number (C4c)
    left = world.one("price_index_items", "comparison = 'prev_28d' AND level = 'national' AND item_code = 9999")
    assert left["included"] is False and left["left_out_because"] == "under 15 matched shops"


def test_every_area_gets_an_index_row_even_with_no_items(world):
    shops = {**shops_in("Selangor", "Petaling", range(1, 16)), **shops_in("W.P. Labuan", "Labuan", range(16, 19))}
    rows = [(day(b), s, 1, 10.0) for s in shops for b in (30, 0)]
    world.write(rows + OCTOBER, shops)
    world.build()
    labuan = world.one("price_index", "comparison = 'prev_28d' AND state = 'W.P. Labuan'")
    assert (labuan["n_items"], labuan["change"]) == (0, None)
    assert world.one("price_index", "comparison = 'prev_28d' AND state = 'Selangor'")["n_items"] == 1


def test_earlier_windows_need_the_months_they_touch(world):
    # Data from 10 Oct only (a source gap on 1-9 Oct): the October file still counts as history.
    rows = [(date(2026, 10, 10), s, 1, 10.0) for s in range(1, 6)] + [(day(0), s, 1, 10.0) for s in range(1, 6)]
    world.write(rows, shops_in())
    m = world.build(as_of=date(2026, 11, 30))      # previous window: 6 Oct - 2 Nov
    assert "prev_28d" in m["comparisons"]
    assert "year_ago" in m["comparisons_skipped"]


# ---------- cheapest shops (B7) ----------

def test_rankings_need_4_reports_no_low_price_and_5_shops(world):
    rows = []
    for s in range(1, 7):
        rows += [(day(i), s, 1, 10.0 + s) for i in range(4)]       # 6 shops with 4 reports
    rows += [(day(i), 7, 1, 3.0) for i in range(4)]                # <= 1/3 of the median: suspicious
    rows += [(day(i), 8, 1, 5.0) for i in range(3)]                # cheap but only 3 reports
    world.write(rows, shops_in(codes=range(1, 9)))
    world.build()
    ranked = world.rows("shop_rankings", "level = 'state' ORDER BY rank")
    assert [r["premise_code"] for r in ranked] == [1, 2, 3, 4, 5, 6]
    assert ranked[0]["n_ranked"] == 6

    world.write(rows[:5 * 4] + rows[6 * 4:], shops_in(codes=range(1, 9)))  # only 5 good shops ...
    world.build()
    assert len(world.rows("shop_rankings", "level = 'state'")) == 5
    world.write(rows[:4 * 4] + rows[6 * 4:], shops_in(codes=range(1, 9)))  # ... 4: no ranking at all
    world.build()
    assert world.rows("shop_rankings", "level = 'state'") == []


def test_ranking_ties_are_broken_by_shop_code(world):
    rows = [(day(i), s, 1, 10.0) for s in (5, 3, 1, 4, 2) for i in range(4)]
    world.write(rows, shops_in())
    world.build()
    assert [r["premise_code"] for r in world.rows("shop_rankings", "level = 'state' ORDER BY rank")] == [1, 2, 3, 4, 5]


# ---------- contract v1.3: prices by shop type (B7a) and latest shop price (B7) ----------

def test_prices_by_shop_type_national_and_state_only(world):
    shops = {**shops_in("Selangor", "Petaling", range(1, 6)), **shops_in("Johor", "Muar", range(6, 11)),
             **shops_in("Selangor", "Klang", range(11, 14))}
    world.types = {c: "Pasar Basah" for c in range(11, 14)}  # 3 wet markets; the rest are sundry shops
    rows = [(day(0), s, 1, 10.0 + s) for s in range(1, 11)] + [(day(0), s, 1, 20.0) for s in range(11, 14)]
    world.write(rows, shops)
    world.build()
    got = {(r["level"], r["state"], r["shop_type"]): r for r in world.rows("item_prices_by_type")}
    assert set(got) == {("national", None, "Kedai Runcit"), ("national", None, "Pasar Basah"),
                        ("state", "Selangor", "Kedai Runcit"), ("state", "Selangor", "Pasar Basah"),
                        ("state", "Johor", "Kedai Runcit")}  # never by district
    nat = got[("national", None, "Kedai Runcit")]
    assert nat["n_shops"] == 10 and nat["median_price"] == 15.5 and nat["confidence"] == "low"
    wet = got[("national", None, "Pasar Basah")]
    assert wet["n_shops"] == 3 and wet["median_price"] is None and wet["confidence"] == "none"  # under 5: no number


def test_latest_price_is_the_newest_report_and_the_rank_stays_on_the_28_day_price(world):
    rows = []
    for s in range(1, 6):
        rows += [(day(i), s, 1, 10.0 + s) for i in (3, 6, 9, 12)]
    rows += [(day(0), 5, 1, 9.0)]          # shop 5: dearest over 28 days, cheapest today
    rows += [(day(1), 1, 1, 500.0)]         # shop 1: a decimal slip on its newest day is left out
    world.write(rows, shops_in())
    world.build()
    ranked = world.rows("shop_rankings", "level = 'state' ORDER BY rank")
    assert [r["premise_code"] for r in ranked] == [1, 2, 3, 4, 5]   # one cheap day doesn't move shop 5 up
    last = {r["premise_code"]: (r["latest_price"], r["latest_date"]) for r in ranked}
    assert last[5] == (9.0, day(0))
    assert last[1] == (11.0, day(3))         # not the slip on day(1)
    assert ranked[4]["shop_price"] == 15.0   # the 28-day shop price is unchanged


# ---------- guards ----------

def test_refuses_clean_tables_from_another_accepted_run(world):
    world.write([(day(0), s, 1, 10.0) for s in range(1, 6)], shops_in())
    (world.clean / "manifest.json").write_text(json.dumps({"accepted_run": "older"}))
    with pytest.raises(summaries.SummaryError, match="run pricecatcher-clean first"):
        world.build()


# ---------- the stop point: independent recomputation and golden answers ----------

def messy_world(world):
    """Every rule at once: slips, a low shop, a held item, unknown shop, spaces in names, two windows."""
    shops = {**shops_in("Selangor", "Petaling", range(1, 21)), **shops_in("Johor ", " Muar", range(21, 28)),
             28: ("Selangor", None), 99: (None, None)}
    rows = []
    for s in shops:
        for back in (0, 3, 7, 10, 30, 33):   # 4 reports per window: enough to rank
            for item, base in ((1, 10.0), (1109, 15.0), (7, 2.0)):
                rows.append((day(back), s, item, base + (s % 4) * 0.25 + (0.5 if back < 28 else 0)))
    rows += [(day(1), 2, 1, 250.0), (day(2), 22, 1109, 400.0)]       # slips
    rows += [(day(b), 5, 7, 0.5) for b in (0, 3, 7, 10)]             # a suspicious low shop
    world.types = {3: "Pasar Basah ", 4: "Borong"}
    world.write(rows + OCTOBER, shops, held=[7])
    world.build()


def test_independent_recomputation_matches_the_pipeline(world):
    messy_world(world)
    r = world.verify()
    assert r["ok"], r
    assert all(t["rows_pipeline"] > 0 for t in r["recompute"].values())


def test_independent_recomputation_catches_a_wrong_number(world):
    messy_world(world)
    p = world.out / "item_prices.parquet"
    duckdb.sql(f"COPY (SELECT * REPLACE (median_price + if(level = 'national' AND item_code = 1, 0.01, 0) "
               f"AS median_price) FROM '{p}') TO '{p}.new' (FORMAT parquet)")
    Path(f"{p}.new").replace(p)
    r = world.verify()
    assert not r["ok"]
    assert r["recompute"]["item_prices"]["differences"] == 1


@pytest.mark.parametrize("table, change", [
    ("item_prices_by_type", "median_price + if(level = 'state' AND item_code = 1, 0.01, 0) AS median_price"),
    ("shop_rankings", "latest_price + if(premise_code = 1 AND item_code = 1, 0.01, 0) AS latest_price"),
])
def test_independent_recomputation_catches_a_wrong_v13_number(world, table, change):
    messy_world(world)
    p = world.out / f"{table}.parquet"
    duckdb.sql(f"COPY (SELECT * REPLACE ({change}) FROM '{p}') TO '{p}.new' (FORMAT parquet)")
    Path(f"{p}.new").replace(p)
    r = world.verify()
    assert not r["ok"] and r["recompute"][table]["differences"] >= 1


def test_golden_answers_catch_a_changed_past_number(world):
    messy_world(world)
    picks = world.root / "picks.csv"
    picks.write_text("as_of,table,comparison,level,state,district,item_code,note\n"
                     "2026-12-11,item_prices,,state,Selangor,,1,x\n"
                     "2026-12-11,price_index,prev_28d,national,,,,y\n")
    golden = world.root / "golden.csv"
    assert verify.freeze(world.clean, world.quality, golden, picks) == 0
    assert verify.freeze(world.clean, world.quality, golden, picks) == 1   # never overwritten
    assert world.verify(golden)["golden"] == {"rows": 2, "differences": 0, "samples": []}

    rows = list(csv.DictReader(golden.open()))
    rows[0]["median_price"] = "99.0"
    with golden.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=verify.GOLDEN_FIELDS)
        w.writeheader()
        w.writerows(rows)
    g = world.verify(golden)["golden"]
    assert g["differences"] == 1 and g["samples"][0]["problem"] == "frozen answer changed"


def test_golden_answers_can_be_added_but_never_changed(world):
    messy_world(world)
    golden = world.root / "golden.csv"
    first = world.root / "first.csv"
    first.write_text("as_of,table,comparison,level,state,district,item_code,note\n"
                     "2026-12-11,item_prices,,state,Selangor,,1,x\n")
    assert verify.freeze(world.clean, world.quality, golden, first) == 0
    before = golden.read_text().splitlines()[1]
    more = world.root / "more.csv"
    more.write_text("as_of,table,comparison,level,state,district,item_code,shop_type,premise_code,note\n"
                    "2026-12-11,item_prices_by_type,,national,,,1,Kedai Runcit,,a\n"
                    "2026-12-11,shop_rankings,,state,Selangor,,1,,1,b\n")
    assert verify.freeze(world.clean, world.quality, golden, more, add=True) == 0
    rows = list(csv.DictReader(golden.open()))
    assert len(rows) == 3 and rows[2]["latest_date"] and rows[2]["latest_price"]
    assert golden.read_text().splitlines()[1].startswith(before)          # the old row kept its answers
    assert verify.freeze(world.clean, world.quality, golden, more, add=True) == 1   # a pick frozen twice: refused
    assert world.verify(golden)["golden"]["differences"] == 0
    rows[2]["latest_price"] = "1.0"
    with golden.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=verify.GOLDEN_FIELDS)
        w.writeheader()
        w.writerows(rows)
    assert world.verify(golden)["golden"]["differences"] == 1


def test_whole_chain_from_source_to_verified_summaries(src, gloss):  # noqa: F811
    src.publish()
    src.check()
    clean.build(src.raw, src.quality, src.raw.parent / "clean", gloss)
    out = src.raw.parent / "summary"
    m = summaries.build(src.raw.parent / "clean", src.quality, out)
    assert m["as_of"] == "2026-12-11" and m["rows"]["item_prices"] > 0
    r = verify.run(src.raw, src.raw.parent / "clean", src.quality, out, src.raw.parent / "none.csv")
    assert r["ok"], r

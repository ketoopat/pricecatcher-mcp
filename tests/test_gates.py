"""Tests for Phase 2 quality gates.

Each test publishes a small fake data.gov.my (3 states, 2 items, Oct–11 Dec 2026),
runs the real ingest and the real checks, then breaks one thing.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import duckdb
import pytest

from conftest import PRICE_COLUMNS, write_parquet
from pricecatcher import gates, ingest

NOW = datetime(2026, 12, 12, 13, 0, tzinfo=timezone.utc)   # 21:00 MYT on 12 Dec
MONTHS = ["2026-10", "2026-11", "2026-12"]
START, END = date(2026, 10, 1), date(2026, 12, 11)
SHOPS = {"Selangor": range(1, 7), "Johor": range(11, 17), "Perlis": range(21, 24)}  # Perlis: under 5 shops
STATE_OF = {shop: state for state, shops in SHOPS.items() for shop in shops}
BASE = {1: 10.0, 1109: 15.0}

ITEM_COLUMNS = "item_code BIGINT, item VARCHAR, unit VARCHAR, item_group VARCHAR, item_category VARCHAR"
PREMISE_COLUMNS = ("premise_code BIGINT, premise VARCHAR, address VARCHAR, premise_type VARCHAR, "
                   "state VARCHAR, district VARCHAR")


def days(start=START, end=END):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


def make_prices(price=None, skip=frozenset()):
    """One report per shop, item and day. `price(shop, item, day)` overrides; return None to drop a row."""
    rows = []
    for d in days():
        for shop, state in STATE_OF.items():
            if (state, d) in skip:
                continue
            for item in BASE:
                p = price(shop, item, d) if price else None
                p = BASE[item] + (shop % 3) * 0.1 if p is None else p
                if p != "drop":
                    rows.append((d, shop, item, p))
    return rows


def items(unit_1109="30 biji", extra=()):
    return [(1, "AYAM BERSIH", "1kg", "BARANGAN SEGAR", "AYAM"),
            (1109, "TELUR AYAM GRED A", unit_1109, "BARANGAN SEGAR", "TELUR"), *extra]


def premises(type_of=None, name_of=None, extra=()):
    rows = []
    for shop, state in STATE_OF.items():
        ptype = (type_of or {}).get(shop, "Pasar Raya / Supermarket")
        name = (name_of or {}).get(shop, f"KEDAI {shop}")
        rows.append((shop, name, f"JALAN {shop}", ptype, state, f"DAERAH {state}"))
    return rows + list(extra)


class Source:
    """A fake data.gov.my plus our raw and quality folders."""

    def __init__(self, root: Path, url: str, tmp: Path):
        self.root, self.url = root, url
        self.raw, self.quality = tmp / "raw", tmp / "quality"
        self.releases = tmp / "releases.csv"
        self.releases.write_text("item_code,released_on,note\n")

    def publish(self, rows=None, item_rows=None, premise_rows=None, price_columns=PRICE_COLUMNS, only=None):
        rows = make_prices() if rows is None else rows
        for month in MONTHS:
            if only and month not in only:
                continue
            month_rows = [r for r in rows if r[0] is None and month == "2026-12" or
                          r[0] is not None and f"{r[0]:%Y-%m}" == month]
            write_parquet(self.root / f"pricecatcher_{month}.parquet", price_columns, month_rows)
        write_parquet(self.root / "lookup_item.parquet", ITEM_COLUMNS, item_rows or items())
        write_parquet(self.root / "lookup_premise.parquet", PREMISE_COLUMNS, premise_rows or premises())

    def check(self, day: int = 0, months=MONTHS) -> dict:
        ingest.run(self.raw, base_url=self.url, now=NOW + timedelta(days=day), months=list(months))
        return gates.run(self.raw, self.quality, releases=self.releases, overrides=None)

    def accepted_run(self) -> str:
        return json.loads((self.quality / "accepted.json").read_text())["run_id"]


@pytest.fixture
def src(serve, tmp_path):
    root, url = serve
    s = Source(root, url, tmp_path)
    s.publish()
    return s


def check(report, name) -> dict:
    return next(c for c in report["checks"] if c["name"] == name)


def failed(report) -> set[str]:
    return {c["name"] for c in report["checks"] if c["status"] == "FAIL"}


# ---------- a clean load ----------

def test_clean_load_passes_every_check_and_is_accepted(src):
    report = src.check()

    assert not report["blocked"] and failed(report) == set()
    assert report["as_of"] == "2026-12-11"
    assert src.accepted_run() == report["run_id"] == report["accepted_run"]
    warnings = {c["name"] for c in report["checks"] if c["status"] == "WARN"}
    assert warnings == set()
    assert check(report, "state_coverage_28d")["status"] == "pass"  # October gives two full windows
    saved = json.loads((src.quality / "reports" / f"{report['run_id']}.json").read_text())
    assert saved["checks"] == report["checks"]


# ---------- the stop point: broken files must block ----------

@pytest.mark.parametrize("breakage, expected", [
    ("duplicate row", "key_uniqueness"),
    ("renamed column", "schema"),
    ("negative price", "values"),
    ("zero price", "values"),
    ("null shop code", "values"),
    ("date outside the month", "values"),
    ("price stored as text", "schema"),
    ("rows removed from a month", "volume"),
    ("duplicate lookup code", "lookup_keys"),
    ("lookup file missing", "ingest"),
])
def test_broken_file_blocks_the_load_and_keeps_the_last_good_one(src, breakage, expected):
    good = src.check()
    rows, columns = make_prices(), PRICE_COLUMNS
    item_rows = None
    if breakage == "duplicate row":
        rows.append(rows[-1])
    elif breakage == "renamed column":
        columns = PRICE_COLUMNS.replace("price DOUBLE", "harga DOUBLE")
    elif breakage == "negative price":
        rows[-1] = (*rows[-1][:3], -9.5)
    elif breakage == "zero price":
        rows[-1] = (*rows[-1][:3], 0.0)
    elif breakage == "null shop code":
        rows[-1] = (rows[-1][0], None, *rows[-1][2:])
    elif breakage == "date outside the month":
        rows.append((date(2026, 12, 11), 6, 99, 1.0))
        rows = [r if r[2] != 99 else (date(2026, 11, 20), 6, 99, 1.0) for r in rows]
        src.publish(rows)
        # put the November-dated row into the December file
        dec = [r for r in rows if f"{r[0]:%Y-%m}" == "2026-12"] + [(date(2026, 11, 20), 6, 99, 1.0)]
        write_parquet(src.root / "pricecatcher_2026-12.parquet", PRICE_COLUMNS, dec)
        nov = [r for r in rows if f"{r[0]:%Y-%m}" == "2026-11" and r[2] != 99]
        write_parquet(src.root / "pricecatcher_2026-11.parquet", PRICE_COLUMNS, nov)
    elif breakage == "price stored as text":
        columns = PRICE_COLUMNS.replace("price DOUBLE", "price VARCHAR")
        rows = [(*r[:3], str(r[3])) for r in rows]
    elif breakage == "rows removed from a month":
        rows = [r for r in rows if not (r[0] == date(2026, 11, 20) and r[1] == 1)]
    elif breakage == "duplicate lookup code":
        item_rows = items(extra=[(1, "AYAM LAIN", "1kg", "BARANGAN SEGAR", "AYAM")])

    if breakage != "date outside the month":
        src.publish(rows, item_rows=item_rows, price_columns=columns)
    if breakage == "lookup file missing":
        (src.root / "lookup_item.parquet").unlink()

    bad = src.check(day=1)
    assert bad["blocked"], breakage
    assert expected in failed(bad), (breakage, failed(bad))
    # The last good load stays published.
    assert src.accepted_run() == good["run_id"]
    assert bad["accepted_run"] == good["run_id"]


def test_a_run_with_older_data_cannot_replace_newer_accepted_data(src):
    good = src.check()
    old = src.check(day=1, months=["2026-10"])  # only October: data as of 31 Oct

    assert old["blocked"] and "freshness" in failed(old)
    assert src.accepted_run() == good["run_id"]


def test_load_is_accepted_again_once_the_source_is_fixed(src):
    src.check()
    src.publish(make_prices() + [make_prices()[-1]])  # duplicate
    assert src.check(day=1)["blocked"]
    src.publish(make_prices() + [(date(2026, 12, 12), 1, 1, 10.0)])  # fixed, plus a new day
    fixed = src.check(day=2)
    assert not fixed["blocked"] and src.accepted_run() == fixed["run_id"]


# ---------- freshness ----------

def test_source_with_no_new_data_is_stale_not_a_failure(src):
    src.check()
    report = src.check(day=10)  # nothing new for 11 days

    assert not report["blocked"]
    stale = check(report, "source_stale")
    assert stale["status"] == "WARN" and stale["count"] == 11


# ---------- outliers ----------

def test_decimal_slip_is_flagged_only_where_the_state_has_5_or_more_shops(src):
    def price(shop, item, d):
        if d == date(2026, 12, 5) and item == 1 and shop in (1, 21):  # shop 1: Selangor, 21: Perlis
            return 250.0  # 25x
    src.publish(make_prices(price))
    report = src.check()

    slips = check(report, "decimal_slips")
    assert slips["status"] == "WARN" and slips["count"] == 1
    assert slips["samples"][0]["premise_code"] == 1  # Perlis has 3 shops: not checked
    flagged = duckdb.sql(f"SELECT * FROM '{src.quality}/flags/{report['run_id']}/slips.parquet'").fetchall()
    assert len(flagged) == 1


def test_low_shop_price_is_flagged_including_exactly_one_third(src):
    def price(shop, item, d):
        if item == 1 and shop in SHOPS["Johor"]:
            return 2.9 if shop == 11 else 8.7  # state median 8.7, and 8.7 / 3 = 2.9 exactly
    src.publish(make_prices(price))
    report = src.check()

    low = check(report, "suspicious_low_prices")
    assert low["count"] == 1 and low["samples"][0]["premise_code"] == 11


def test_slip_is_left_out_before_the_low_price_check(src):
    # A shop whose usual price is low but has one slip: the slip must not lift its shop price.
    def price(shop, item, d):
        if item == 1109 and shop == 11:
            return 400.0 if d == date(2026, 12, 1) else 4.0  # 400 is ~26x the Johor median
    src.publish(make_prices(price))
    report = src.check()
    assert check(report, "decimal_slips")["count"] == 1
    assert [s["premise_code"] for s in check(report, "suspicious_low_prices")["samples"]] == [11]


# ---------- coverage and holidays ----------

def test_state_losing_shops_over_28_days_warns(src):
    def price(shop, item, d):
        if shop in (14, 15, 16) and d > date(2026, 11, 13):
            return "drop"
    src.publish(make_prices(price))
    report = src.check()

    cov = check(report, "state_coverage_28d")
    assert cov["status"] == "WARN"
    assert [(s["state"], s["shops_now"], s["shops_before"]) for s in cov["samples"]] == [("Johor", 3, 6)]


def test_state_day_gaps_are_labelled_holiday_or_unexplained(src):
    skip = {("Selangor", date(2026, 12, 11)),   # Sultan of Selangor's birthday
            ("Johor", date(2026, 12, 8))}       # no holiday
    src.publish(make_prices(skip=skip))
    report = src.check()

    unexplained = check(report, "missing_state_days")
    assert unexplained["status"] == "WARN"
    assert [(s["state"], s["date"]) for s in unexplained["samples"]] == [("Johor", "2026-12-08")]
    explained = check(report, "holiday_gaps")["samples"]
    assert [(s["state"], s["date"]) for s in explained] == [("Selangor", "2026-12-11")]
    assert "Selangor" in explained[0]["holiday"]


# ---------- orphans and messy text ----------

def test_orphans_and_messy_text_warn_but_do_not_block(src):
    rows = make_prices()
    rows += [(d, shop, 2057, 3.0) for d in days(date(2026, 12, 1)) for shop in STATE_OF]  # unknown item
    rows += [(date(2026, 12, 3), 999, 1, 10.0)]                                         # unknown shop
    src.publish(rows, premise_rows=premises(type_of={2: "Pasar Basah ", 3: "Pasar Basah"}))
    report = src.check()

    assert not report["blocked"]
    assert check(report, "orphan_items")["status"] == "WARN"
    assert check(report, "orphan_premises")["count"] == 1
    messy = check(report, "messy_text")
    assert messy["status"] == "WARN"
    assert {s["problem"] for s in messy["samples"]} == {"extra spaces", "same value spelled differently"}


# ---------- history and lookups ----------

def test_changed_past_price_is_reported_as_restated(src):
    src.check()
    src.publish(make_prices(lambda shop, item, d: 99.0 if (shop, item, d) == (1, 1, date(2026, 11, 20)) else None))
    report = src.check(day=1)

    assert not report["blocked"]
    restated = check(report, "restated_history")
    assert restated["status"] == "WARN" and restated["samples"][0]["date"] == "2026-11-20"


def test_lookup_edit_warns_but_new_rows_do_not(src):
    src.check()
    src.publish(premise_rows=premises(extra=[(50, "KEDAI BARU", "JALAN 50", "Pasar Mini", "Selangor", "DAERAH Selangor")]))
    assert check(src.check(day=1), "lookup_edits")["status"] == "pass"

    src.publish(premise_rows=premises(name_of={1: "KEDAI SATU"},
                                      extra=[(50, "KEDAI BARU", "JALAN 50", "Pasar Mini", "Selangor", "DAERAH Selangor")]))
    edits = check(src.check(day=2), "lookup_edits")
    assert edits["status"] == "WARN"
    assert edits["samples"][0]["premise"] == ["KEDAI 1", "KEDAI SATU"]


def test_unit_change_holds_the_item_until_released(src):
    src.check()
    src.publish(item_rows=items(unit_1109="10 biji"))
    first = src.check(day=1)
    assert not first["blocked"]                    # a hold doesn't stop the load
    assert first["held_items"] == [1109]
    assert check(first, "item_unit_changed")["status"] == "HOLD"
    assert json.loads((src.quality / "accepted.json").read_text())["held_items"] == [1109]

    assert src.check(day=2)["held_items"] == [1109]  # still held the next day

    src.releases.write_text("item_code,released_on,note\n1109,2026-12-13,checked: pack size really changed\n")
    released = src.check(day=3)
    assert released["held_items"] == [] and check(released, "item_unit_changed")["status"] == "pass"


def test_accepted_keeps_every_month_accepted_so_far(src):
    src.check(months=["2026-11", "2026-12"])
    acc = json.loads((src.quality / "accepted.json").read_text())
    assert sorted(acc["files"]) == ["lookup_item", "lookup_premise", "pricecatcher_2026-11", "pricecatcher_2026-12"]

    src.check(day=1)  # a run that includes October as well
    src.check(day=2, months=["2026-11", "2026-12"])  # a normal run again
    acc = json.loads((src.quality / "accepted.json").read_text())
    assert "pricecatcher_2026-10" in acc["files"]  # October is still there

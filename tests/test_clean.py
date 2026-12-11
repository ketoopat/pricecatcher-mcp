"""Tests for Phase 3: clean tables, text repair and the glossary sync."""

from __future__ import annotations

import csv
import json
import shutil
from datetime import date
from pathlib import Path

import duckdb
import pytest

from pricecatcher import clean, glossary
from pricecatcher.text import repair_text, text_problems
from test_gates import Source, items, make_prices, premises, src  # noqa: F401  (src is a fixture)

REPO_GLOSSARY = Path(__file__).resolve().parents[1] / "glossary"


@pytest.fixture
def gloss(tmp_path):
    """A copy of the real shop types and terms, with an empty items list."""
    g = tmp_path / "glossary"
    g.mkdir()
    for f in ("shop_types.csv", "terms.csv"):
        shutil.copyfile(REPO_GLOSSARY / f, g / f)
    return g


def build(src: Source, gloss: Path) -> dict:
    return clean.build(src.raw, src.quality, src.raw.parent / "clean", gloss)


def table(src: Source, name: str):
    return duckdb.sql(f"SELECT * FROM '{src.raw.parent}/clean/{name}.parquet'")


def row(src: Source, name: str, where: str) -> dict:
    rel = table(src, name).filter(where)
    return dict(zip(rel.columns, rel.fetchall()[0]))


# ---------- no row lost, no value changed ----------

def test_every_accepted_row_is_kept_with_values_unchanged(src, gloss):
    rows = make_prices()
    rows += [(date(2026, 12, 3), 1, 2057, 3.5),   # unknown item code
             (date(2026, 12, 3), 999, 1, 10.0)]   # unknown shop code
    src.publish(rows)
    src.check()
    m = build(src, gloss)

    assert m["rows"]["prices"] == len(rows)
    raw = duckdb.sql(f"SELECT date, premise_code, item_code, price FROM read_parquet('{src.raw}/pricecatcher_*/*.parquet')")
    cleaned = duckdb.sql(f"SELECT date, premise_code, item_code, price FROM '{src.raw.parent}/clean/prices.parquet'")
    assert raw.except_(cleaned).fetchall() == [] and cleaned.except_(raw).fetchall() == []


def test_unknown_codes_are_shown_not_dropped(src, gloss):
    src.publish(make_prices() + [(date(2026, 12, 3), 1, 2057, 3.5), (date(2026, 12, 3), 999, 1, 10.0)])
    src.check()
    m = build(src, gloss)

    item = row(src, "items", "item_code = 2057")
    assert item["item_en"] == "Unknown item (code 2057)" and item["known"] is False
    shop = row(src, "premises", "premise_code = 999")
    assert shop["premise"] == "Unknown shop (code 999)" and shop["known"] is False
    assert (m["unknown_items"], m["unknown_shops"]) == (1, 1)


def test_build_fails_rather_than_lose_a_row(src, gloss):
    src.check()
    build(src, gloss)
    before = (src.raw.parent / "clean" / "manifest.json").read_text()
    acc_path = src.quality / "accepted.json"
    acc = json.loads(acc_path.read_text())
    acc["files"]["pricecatcher_2026-12"]["row_count"] += 1  # pretend a row went missing
    acc_path.write_text(json.dumps(acc))

    with pytest.raises(clean.BuildError, match="prices has"):
        build(src, gloss)
    assert (src.raw.parent / "clean" / "manifest.json").read_text() == before  # old tables untouched


def test_only_accepted_data_is_used(src, gloss):
    good = src.check()
    first = build(src, gloss)
    src.publish(make_prices() + [make_prices()[-1]])  # duplicate: blocked
    assert src.check(day=1)["blocked"]
    second = build(src, gloss)

    assert second["accepted_run"] == good["run_id"] == first["accepted_run"]
    assert second["rows"] == first["rows"]


# ---------- tidy text, repairs, glossary names ----------

def test_text_is_tidied_and_repaired_but_the_official_name_is_kept(src, gloss):
    item_rows = items() + [(51, "IKAN JENAHAK (b\t% 1 KILOGRAM  SEEKOR) ", "1kg", "BARANGAN SEGAR", "IKAN")]
    prem = premises(type_of={1: "Pasar Basah ", 2: "Pasar Basah"},
                    name_of={3: "KEDAI RUNCIТ ТОВОH JAYA", 4: "MY MUM CAFÃ‰", 5: "  KEDAI   LIMA \r"})
    src.publish(make_prices() + [(date(2026, 12, 3), 1, 51, 30.0)], item_rows=item_rows, premise_rows=prem)
    src.check()
    build(src, gloss)

    it = row(src, "items", "item_code = 51")
    assert it["item_bm"] == "IKAN JENAHAK (≥ 1 KILOGRAM SEEKOR)"
    assert it["item_bm_published"] == "IKAN JENAHAK (b\t% 1 KILOGRAM  SEEKOR) "  # exactly as published
    names = dict(table(src, "premises").select("premise_code, premise").fetchall())
    assert names[3] == "KEDAI RUNCIT TOBOH JAYA"
    assert names[4] == "MY MUM CAFÉ"
    assert names[5] == "KEDAI LIMA"
    types = dict(table(src, "premises").select("premise_code, premise_type || ' = ' || premise_type_en").fetchall())
    assert types[1] == types[2] == "Pasar Basah = Wet market"


def test_english_names_come_from_the_glossary(src, gloss):
    src.check()
    build(src, gloss)
    glossary.sync(src.raw.parent / "clean", gloss)
    with (gloss / "items.csv").open() as f:
        rows = list(csv.DictReader(f))
    assert [r["item_code"] for r in rows] == ["1", "1109"] and all(r["reviewed"] == "no" for r in rows)

    rows[0].update(name_en="Chicken, cleaned (standard)", reviewed="yes")
    with (gloss / "items.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=glossary.ITEM_FIELDS)
        w.writeheader()
        w.writerows(rows)
    m = build(src, gloss)
    en = dict(table(src, "items").select("item_code, item_en").fetchall())
    assert en[1] == "Chicken, cleaned (standard)" and en[1109] is None
    assert (m["glossary"]["with_english"], m["glossary"]["reviewed"]) == (1, 1)


def test_glossary_sync_adds_new_rows_but_never_changes_existing_ones(src, gloss):
    src.check()
    build(src, gloss)
    (gloss / "items.csv").write_text(
        "item_code,item_bm,unit,name_en,synonyms_bm,synonyms_en,reviewed,notes\n"
        "1,AYAM BERSIH LAMA,1kg,Chicken,ayam,chicken,yes,checked\n")  # an older official name
    r = glossary.sync(src.raw.parent / "clean", gloss)

    assert r["added_items"] == ["1109"]
    rows = {row["item_code"]: row for row in csv.DictReader((gloss / "items.csv").open())}
    assert rows["1"] == {"item_code": "1", "item_bm": "AYAM BERSIH LAMA", "unit": "1kg", "name_en": "Chicken",
                         "synonyms_bm": "ayam", "synonyms_en": "chicken", "reviewed": "yes", "notes": "checked"}
    # The glossary row has an older name than the lookup: reported, not overwritten.
    assert [c["item_code"] for c in r["changed_in_lookup"]] == ["1"]


# ---------- first seen and activity ----------

def test_first_seen_is_the_first_snapshot_a_code_appears_in(src, gloss):
    src.check()  # 12 Dec (MYT)
    new_shop = (50, "KEDAI BARU", "JALAN 50", "Pasar Mini", "Selangor", "DAERAH Selangor")
    src.publish(premise_rows=premises(extra=[new_shop]))
    src.check(day=1)  # 13 Dec
    build(src, gloss)

    seen = dict(table(src, "premises").select("premise_code, first_seen::VARCHAR").fetchall())
    assert seen[50] == "2026-12-13" and seen[1] == "2026-12-12"


def test_item_activity_counts_shops_in_the_last_28_days(src, gloss):
    # Perlis shops (21-23) stop reporting item 1 before the window starts (14 Nov).
    src.publish(make_prices(lambda shop, item, d: "drop" if item == 1 and shop >= 21 and d >= date(2026, 11, 1) else None))
    src.check()
    build(src, gloss)

    act = {r[0]: r[1:] for r in table(src, "item_activity").select("item_code, shops_28d, reports_28d").fetchall()}
    assert act[1] == (12, 12 * 28)
    assert act[1109] == (15, 15 * 28)


# ---------- text repair ----------

@pytest.mark.parametrize("raw, fixed", [
    ("IKAN JENAHAK (b\t% 1 KILOGRAM SEEKOR)", "IKAN JENAHAK (≥ 1 KILOGRAM SEEKOR)"),
    ("IKAN TERUBOK (b\t$ 4 EKOR SEKILOGRAM)", "IKAN TERUBOK (≤ 4 EKOR SEKILOGRAM)"),
    ("MY MUM CAFÃ‰", "MY MUM CAFÉ"),
    ("VERVEÂ® SHOPS", "VERVE® SHOPS"),
    ("KEDAI RUNCIТ ТОВОH JAYA", "KEDAI RUNCIT TOBOH JAYA"),
    ("IKAN SELAYANG (≥ 13 EKOR SEKILOGRAM)", "IKAN SELAYANG (≥ 13 EKOR SEKILOGRAM)"),  # already fine
    ("Жук", "Жук"),  # real Cyrillic with no Latin twin: left alone
    ("PASAR Ã", "PASAR Ã"),  # looks odd but isn't mojibake: left alone
    (None, None),
])
def test_repair_text(raw, fixed):
    assert repair_text(raw) == fixed


def test_text_problems_names_each_kind():
    assert text_problems("IKAN (b\t% 1 KG)") == ["stripped symbol (≥/≤)"]
    assert text_problems("CAFÃ‰") == ["wrong encoding (e.g. Ã‰ for É)"]
    assert text_problems("RUNCIТ") == ["Cyrillic lookalike letters"]
    assert text_problems("AYAM BERSIH") == []

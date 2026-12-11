"""Keep the glossary in step with the data.

Adds a row for every item and shop type that has prices but no glossary row yet.
Never changes an existing row: English names and `reviewed` are hand-edited.
Reports official BM names that changed in the lookup since their row was added.
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

import duckdb

from pricecatcher.clean import DEFAULT_GLOSSARY

ITEM_FIELDS = ["item_code", "item_bm", "unit", "name_en", "synonyms_bm", "synonyms_en", "reviewed", "notes"]
TYPE_FIELDS = ["type_bm", "type_en", "reviewed", "notes"]


def _read(path: Path, fields: list[str]) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="") as f:
        rows = list(csv.DictReader(f))
    return [{k: r.get(k) or "" for k in fields} for r in rows]


def _write(path: Path, fields: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".csv.tmp")
    with tmp.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    tmp.replace(path)


def sync(clean: Path, glossary: Path = DEFAULT_GLOSSARY) -> dict:
    con = duckdb.connect()
    priced_items = con.execute(f"""
        SELECT item_code::VARCHAR, item_bm, coalesce(unit, '') FROM '{clean}/items.parquet'
        WHERE known AND item_code IN (SELECT item_code FROM '{clean}/prices.parquet') ORDER BY item_code""").fetchall()
    priced_types = [r[0] for r in con.execute(f"""
        SELECT DISTINCT premise_type FROM '{clean}/premises.parquet'
        WHERE premise_type IS NOT NULL AND premise_code IN (SELECT premise_code FROM '{clean}/prices.parquet')
        ORDER BY 1""").fetchall()]

    items = _read(glossary / "items.csv", ITEM_FIELDS)
    have = {r["item_code"]: r for r in items}
    added_items, renamed = [], []
    for code, name, unit in priced_items:
        if code not in have:
            row = {k: "" for k in ITEM_FIELDS} | {"item_code": code, "item_bm": name, "unit": unit, "reviewed": "no"}
            items.append(row)
            added_items.append(code)
        elif have[code]["item_bm"] != name or have[code]["unit"] != unit:
            renamed.append({"item_code": code, "glossary": [have[code]["item_bm"], have[code]["unit"]],
                            "lookup_now": [name, unit]})
    items.sort(key=lambda r: int(r["item_code"]))
    _write(glossary / "items.csv", ITEM_FIELDS, items)

    types = _read(glossary / "shop_types.csv", TYPE_FIELDS)
    have_types = {r["type_bm"] for r in types}
    added_types = [t for t in priced_types if t not in have_types]
    types += [{k: "" for k in TYPE_FIELDS} | {"type_bm": t, "reviewed": "no"} for t in added_types]
    types.sort(key=lambda r: r["type_bm"])
    _write(glossary / "shop_types.csv", TYPE_FIELDS, types)
    return {"added_items": added_items, "added_shop_types": added_types, "changed_in_lookup": renamed}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Add new priced items and shop types to the glossary.")
    ap.add_argument("--clean", type=Path, default=Path("data/clean"))
    ap.add_argument("--glossary", type=Path, default=DEFAULT_GLOSSARY)
    args = ap.parse_args(argv)
    r = sync(args.clean, args.glossary)
    print(f"Added {len(r['added_items'])} item row(s) and {len(r['added_shop_types'])} shop type row(s) "
          f"(English left blank, reviewed = no).")
    for c in r["changed_in_lookup"]:
        print(f"WARN  item {c['item_code']}: glossary has {c['glossary']}, lookup now says {c['lookup_now']}. "
              f"Check the English name still fits, then update item_bm/unit by hand.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

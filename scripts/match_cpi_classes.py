"""Draft which DOSM CPI subclass each PriceCatcher item belongs to, with ILMU.
Drafts only: a person reviews every line (reviewed = yes rows are never redrafted).

  uv run python scripts/match_cpi_classes.py                         # draft rows not yet in the file
  uv run python scripts/match_cpi_classes.py --all                   # redraft every unreviewed row

Why: the home page's "Everyday items" should come from data, not a hand-picked list. DOSM's CPI
weights (config/cpi_weights.csv, from the Household Expenditure Survey 2022) say how much of a
household's spending goes on each kind of thing (rice, fresh meat, eggs, cooking oil...). Matching
each item to its subclass lets the site pick items from what households spend most on.

Reads the items from data/clean/items.parquet and ILMU_API_KEY from .env (never printed).
Writes config/item_cpi_class.csv.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import urllib.request
from datetime import date
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parent))
from translate_terms import API, load_key  # noqa: E402  (same key handling as the translations)

ROOT = Path(__file__).resolve().parents[1]
WEIGHTS = ROOT / "config" / "cpi_weights.csv"
OUT = ROOT / "config" / "item_cpi_class.csv"
ITEMS = ROOT / "data" / "clean" / "items.parquet"
FIELDS = ["item_code", "item_bm", "item_en", "unit", "item_group", "subclass", "reviewed", "notes"]
BATCH = 60

SYSTEM = """You classify Malaysian retail goods from PriceCatcher (KPDN) into the Consumer Price \
Index subclasses that the Department of Statistics Malaysia (DOSM) uses (COICOP 2018).

For each item, choose the ONE subclass code from the list below that the item belongs to, the way \
a statistician compiling the CPI would. Judge by what the product is, not by its brand. Use "none" \
only if no subclass in the list fits.

Subclasses (code: BM name / English name):
{subclasses}

Answer with JSON only: an object mapping each item code (as a string) to a subclass code or "none"."""


def read_csv(path: Path) -> list[dict]:
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def ask(model: str, system: str, items: list[dict]) -> dict:
    payload = {"model": model, "temperature": 0, "messages": [
        {"role": "system", "content": system},
        {"role": "user", "content": json.dumps(
            {r["item_code"]: {"bm": r["item_bm"], "en": r["item_en"], "unit": r["unit"], "group": r["item_group"]}
             for r in items}, ensure_ascii=False, indent=1)},
    ]}
    req = urllib.request.Request(API, data=json.dumps(payload).encode(), method="POST", headers={
        "Authorization": f"Bearer {load_key()}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as resp:
        body = json.load(resp)
    text = body["choices"][0]["message"]["content"].strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)  # tolerate a fenced answer
    return json.loads(text)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--all", action="store_true", help="redraft every unreviewed row")
    ap.add_argument("--model", default="ilmu-glm-5.3")
    args = ap.parse_args()

    weights = read_csv(WEIGHTS)
    codes = {w["subclass"] for w in weights}
    system = SYSTEM.format(subclasses="\n".join(f"{w['subclass']}: {w['name_bm']} / {w['name_en']}" for w in weights))

    items = duckdb.sql(f"""select item_code::varchar item_code, item_bm, item_en, unit, item_group
                           from '{ITEMS}' where known order by item_code""").fetchall()
    items = [dict(zip(["item_code", "item_bm", "item_en", "unit", "item_group"], r)) for r in items]
    have = {r["item_code"]: r for r in read_csv(OUT)} if OUT.exists() else {}

    todo = [it for it in items if it["item_code"] not in have or
            (args.all and have[it["item_code"]]["reviewed"].strip().lower() != "yes")]
    print(f"{len(items)} items, {len(have)} already in the file, {len(todo)} to draft")

    stamp = f"drafted by {args.model} on {date.today()}"
    bad = 0
    for i in range(0, len(todo), BATCH):
        batch = todo[i:i + BATCH]
        drafts = ask(args.model, system, batch)
        for it in batch:
            sub = str(drafts.get(it["item_code"], "")).strip()
            if sub != "none" and sub not in codes:
                print(f"REJECTED {it['item_code']} {it['item_en']!r}: {sub!r} is not a listed subclass")
                bad += 1
                continue
            have[it["item_code"]] = {**it, "subclass": sub, "reviewed": "no", "notes": stamp}
        print(f"  batch {i // BATCH + 1}: {len(batch)} items")

    rows = sorted(have.values(), key=lambda r: int(r["item_code"]))
    with OUT.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows({k: r.get(k, "") for k in FIELDS} for r in rows)
    print(f"Wrote {len(rows)} rows to {OUT.relative_to(ROOT)} ({bad} rejected). Every draft is reviewed = no.")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())

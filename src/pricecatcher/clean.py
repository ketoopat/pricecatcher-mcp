"""Phase 3: clean and model the accepted data.

Reads only what data/quality/accepted.json points at (the last loads that passed
every blocking check). Rebuilds data/clean/ from scratch each time:

  prices.parquet         every accepted price row, values unchanged
                         (date, premise_code, item_code, price, file_month)
  items.parquet          one row per item code: the lookup, plus codes with prices but
                         no lookup entry ("Unknown item (code 2057)"); tidied text;
                         English name from the glossary; first_seen in the lookup
  premises.parquet       one row per shop code, the same way; standard shop type
                         plus its English name; names and addresses never translated
  item_activity.parquet  shops and reports per item over the last 28 days
  manifest.json          what was built from what, row counts, glossary coverage

Rules (PLAN.md Phase 3): prices always LEFT JOIN to the lookups, so no row is
ever lost; a build that would lose or duplicate a row fails instead.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import duckdb

from pricecatcher.ingest import MYT, read_jsonl
from pricecatcher.text import repair_text

WINDOW_DAYS = 28
ROOT = Path(__file__).resolve().parents[2]
DEFAULT_GLOSSARY = ROOT / "glossary"

# Tidy text: repair broken characters (pricecatcher.text), then any run of whitespace
# becomes one space, ends trimmed, empty becomes NULL.
TIDY = ("nullif(trim(regexp_replace(coalesce((SELECT fixed FROM repairs WHERE raw = {0}), {0}), "
        "'\\s+', ' ', 'g')), '')")


def tidy(col: str) -> str:
    return TIDY.format(col)


def _q(path: Path) -> str:
    return "'" + str(path).replace("'", "''") + "'"


class BuildError(Exception):
    """The clean tables would break a rule (e.g. lose a price row)."""


def _snapshots(raw: Path, name: str) -> list[tuple[str, Path]]:
    """(Malaysian date of the run that first fetched it, stored copy) for each distinct version of a lookup."""
    seen: dict[str, tuple[str, Path]] = {}
    for e in read_jsonl(raw / "manifest.jsonl"):
        if e["name"] == name and e["status"] == "ok" and e["sha256"] not in seen:
            run_time = datetime.strptime(e["run_id"], "%Y-%m-%dT%H%M%SZ").replace(tzinfo=timezone.utc)
            day = run_time.astimezone(MYT).date()
            seen[e["sha256"]] = (day.isoformat(), raw / e["stored_path"])
    return list(seen.values())


def _read_glossary_csv(con, path: Path, table: str, columns: list[str]) -> None:
    if path.exists():
        con.execute(f"CREATE TABLE {table} AS SELECT * FROM read_csv({_q(path)}, header=true, all_varchar=true)")
    else:
        con.execute(f"CREATE TABLE {table} ({', '.join(c + ' VARCHAR' for c in columns)})")


def build(raw: Path, quality: Path, out: Path, glossary: Path = DEFAULT_GLOSSARY) -> dict:
    accepted = json.loads((quality / "accepted.json").read_text())
    files = accepted["files"]
    months = sorted(n for n in files if n.startswith("pricecatcher_"))
    con = duckdb.connect()

    # --- prices: every accepted row, values unchanged ---
    parts = [f"SELECT date, premise_code, item_code, price, '{n.removeprefix('pricecatcher_')}' AS file_month "
             f"FROM read_parquet({_q(raw / files[n]['stored_path'])})" for n in months]
    con.execute("CREATE TABLE prices AS " + " UNION ALL ".join(parts))

    # --- glossary ---
    _read_glossary_csv(con, glossary / "items.csv", "g_items", ["item_code", "name_en", "reviewed"])
    _read_glossary_csv(con, glossary / "shop_types.csv", "g_types", ["type_bm", "type_en", "reviewed"])
    _read_glossary_csv(con, glossary / "terms.csv", "g_terms", ["key", "en", "bm", "reviewed"])

    def term(key: str, lang: str) -> str:
        return f"(SELECT nullif({lang}, '') FROM g_terms WHERE key = '{key}')"

    # --- first_seen: the first lookup snapshot each code appears in ---
    for name, key in (("lookup_item", "item_code"), ("lookup_premise", "premise_code")):
        snaps = _snapshots(raw, name)
        union = " UNION ALL ".join(f"SELECT {key}, DATE '{d}' AS snap FROM read_parquet({_q(p)})" for d, p in snaps)
        con.execute(f"CREATE TABLE seen_{name} AS SELECT {key}, min(snap) AS first_seen FROM ({union}) GROUP BY 1")

    con.execute(f"CREATE TABLE lk_item AS SELECT * FROM read_parquet({_q(raw / files['lookup_item']['stored_path'])})")
    con.execute(f"CREATE TABLE lk_premise AS SELECT * FROM read_parquet({_q(raw / files['lookup_premise']['stored_path'])})")

    # Broken characters: work out each repaired value in Python, hand SQL a small raw -> fixed table.
    repairs = {}
    for table, cols in (("lk_item", ["item", "unit", "item_group", "item_category"]),
                        ("lk_premise", ["premise", "address", "premise_type", "state", "district"])):
        for col in cols:
            for (value,) in con.execute(f"SELECT DISTINCT {col} FROM {table} WHERE {col} IS NOT NULL").fetchall():
                fixed = repair_text(value)
                if fixed != value:
                    repairs[value] = fixed
    con.execute("CREATE TABLE repairs (raw VARCHAR, fixed VARCHAR)")
    if repairs:
        con.executemany("INSERT INTO repairs VALUES (?, ?)", list(repairs.items()))

    # --- items: the lookup (minus the empty placeholder code -1) + unknown codes ---
    con.execute(f"""
        CREATE TABLE items AS
        SELECT l.item_code,
               {tidy('l.item')} AS item_bm,
               l.item AS item_bm_published,
               {tidy('l.unit')} AS unit,
               {tidy('l.item_group')} AS item_group,
               {tidy('l.item_category')} AS item_category,
               nullif(trim(g.name_en), '') AS item_en,
               coalesce(lower(trim(g.reviewed)) = 'yes', false) AS en_reviewed,
               true AS known,
               s.first_seen
        FROM lk_item l
        LEFT JOIN g_items g ON try_cast(g.item_code AS BIGINT) = l.item_code
        LEFT JOIN seen_lookup_item s ON s.item_code = l.item_code
        WHERE l.item_code <> -1
        UNION ALL
        SELECT code, replace({term('unknown_item', 'bm')}, '{{code}}', code::VARCHAR), NULL, NULL, NULL, NULL,
               replace({term('unknown_item', 'en')}, '{{code}}', code::VARCHAR), false, false, NULL
        FROM (SELECT DISTINCT item_code AS code FROM prices WHERE item_code NOT IN (SELECT item_code FROM lk_item))
        ORDER BY 1""")

    # --- premises: the lookup (minus placeholder -1) + unknown codes ---
    con.execute(f"""
        CREATE TABLE premises AS
        SELECT l.premise_code,
               {tidy('l.premise')} AS premise,
               {tidy('l.address')} AS address,
               {tidy('l.premise_type')} AS premise_type,
               nullif(trim(g.type_en), '') AS premise_type_en,
               {tidy('l.state')} AS state,
               {tidy('l.district')} AS district,
               true AS known,
               s.first_seen
        FROM lk_premise l
        LEFT JOIN g_types g ON trim(g.type_bm) = {tidy('l.premise_type')}
        LEFT JOIN seen_lookup_premise s ON s.premise_code = l.premise_code
        WHERE l.premise_code <> -1
        UNION ALL
        SELECT code, replace({term('unknown_shop', 'en')}, '{{code}}', code::VARCHAR),
               NULL, NULL, NULL, NULL, NULL, false, NULL
        FROM (SELECT DISTINCT premise_code AS code FROM prices WHERE premise_code NOT IN (SELECT premise_code FROM lk_premise))
        ORDER BY 1""")

    # --- item activity over the last 28 days ---
    as_of = con.execute("SELECT max(date) FROM prices").fetchone()[0]
    start = as_of - timedelta(days=WINDOW_DAYS - 1)
    con.execute(f"""
        CREATE TABLE item_activity AS
        SELECT i.item_code,
               coalesce(w.shops, 0) AS shops_28d,
               coalesce(w.reports, 0) AS reports_28d,
               a.last_seen,
               DATE '{as_of}' AS as_of
        FROM items i
        LEFT JOIN (SELECT item_code, count(DISTINCT premise_code) AS shops, count(*) AS reports
                   FROM prices WHERE date BETWEEN DATE '{start}' AND DATE '{as_of}' GROUP BY 1) w USING (item_code)
        LEFT JOIN (SELECT item_code, max(date) AS last_seen FROM prices GROUP BY 1) a USING (item_code)
        ORDER BY shops_28d DESC, item_code""")

    # --- rules: no row lost, no row duplicated, every code resolves ---
    expected = sum(files[n]["row_count"] for n in months)
    got = con.execute("SELECT count(*) FROM prices").fetchone()[0]
    problems = []
    if got != expected:
        problems.append(f"prices has {got:,} rows, accepted files have {expected:,}")
    for table, key in (("items", "item_code"), ("premises", "premise_code")):
        dup = con.execute(f"SELECT count(*) - count(DISTINCT {key}) FROM {table}").fetchone()[0]
        if dup:
            problems.append(f"{table}: {dup} duplicate {key}(s)")
        missing = con.execute(f"SELECT count(*) FROM prices ANTI JOIN {table} USING ({key})").fetchone()[0]
        if missing:
            problems.append(f"{missing:,} price row(s) have a {key} not in {table}")
    if problems:
        raise BuildError("; ".join(problems))

    # --- glossary coverage ---
    coverage = con.execute("""
        SELECT count(*) AS priced_items,
               count(*) FILTER (WHERE item_en IS NOT NULL) AS with_english,
               count(*) FILTER (WHERE en_reviewed) AS reviewed,
               list(item_code ORDER BY item_code) FILTER (WHERE NOT EXISTS
                   (SELECT 1 FROM g_items g WHERE try_cast(g.item_code AS BIGINT) = i.item_code)) AS missing
        FROM items i WHERE known AND item_code IN (SELECT item_code FROM prices)""").fetchone()
    types_missing = [r[0] for r in con.execute("""
        SELECT DISTINCT premise_type FROM premises
        WHERE premise_type IS NOT NULL AND premise_type_en IS NULL
          AND premise_code IN (SELECT premise_code FROM prices) ORDER BY 1""").fetchall()]

    # --- write: build in a temporary folder, then swap it in ---
    tmp = out.parent / (out.name + ".building")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    order = {"prices": "date, item_code, premise_code", "items": "item_code",
             "premises": "premise_code", "item_activity": "shops_28d DESC, item_code"}
    for table, by in order.items():
        con.execute(f"COPY (SELECT * FROM {table} ORDER BY {by}) TO {_q(tmp / (table + '.parquet'))} (FORMAT parquet)")
    counts = {t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in order}
    manifest = {
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "accepted_run": accepted["run_id"],
        "as_of": as_of.isoformat(),
        "months": [m.removeprefix("pricecatcher_") for m in months],
        "rows": counts,
        "text_repairs": len(repairs),
        "unknown_items": con.execute("SELECT count(*) FROM items WHERE NOT known").fetchone()[0],
        "unknown_shops": con.execute("SELECT count(*) FROM premises WHERE NOT known").fetchone()[0],
        "glossary": {"priced_items": coverage[0], "with_english": coverage[1], "reviewed": coverage[2],
                     "items_missing_from_glossary": coverage[3] or [], "shop_types_missing": types_missing},
        "source_files": {n: files[n]["stored_path"] for n in sorted(files)},
    }
    (tmp / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    old = out.parent / (out.name + ".old")
    shutil.rmtree(old, ignore_errors=True)
    if out.exists():
        out.rename(old)
    tmp.rename(out)
    shutil.rmtree(old, ignore_errors=True)
    return manifest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build the clean tables from the accepted data.")
    ap.add_argument("--raw-dir", type=Path, default=Path("data/raw"))
    ap.add_argument("--quality-dir", type=Path, default=Path("data/quality"))
    ap.add_argument("--out", type=Path, default=Path("data/clean"))
    ap.add_argument("--glossary", type=Path, default=DEFAULT_GLOSSARY)
    args = ap.parse_args(argv)
    try:
        m = build(args.raw_dir, args.quality_dir, args.out, args.glossary)
    except BuildError as e:
        print(f"FAILED: {e}. data/clean was not changed.")
        return 1
    g = m["glossary"]
    print(f"Built {args.out} from accepted run {m['accepted_run']}, data as of {m['as_of']} ({', '.join(m['months'])})")
    print("Rows: " + ", ".join(f"{t} {n:,}" for t, n in m["rows"].items()))
    print(f"Unknown codes shown as 'Unknown …': {m['unknown_items']} item(s), {m['unknown_shops']} shop(s)")
    print(f"Glossary: {g['with_english']} of {g['priced_items']} priced items have an English name, {g['reviewed']} reviewed")
    if g["items_missing_from_glossary"]:
        print(f"WARN  not in the glossary yet: {len(g['items_missing_from_glossary'])} item(s). "
              "Run: uv run pricecatcher-glossary-sync")
    if g["shop_types_missing"]:
        print(f"WARN  shop types with no English name yet: {g['shop_types_missing']} "
              "(run pricecatcher-glossary-sync, then fill in glossary/shop_types.csv)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

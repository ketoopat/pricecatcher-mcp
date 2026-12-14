"""Phase 4 stop point: check the summaries two independent ways.

1. Independent recomputation: checks/recompute.sql rebuilds every summary number straight
   from the raw files (not data/clean) with separately written SQL. Every row of
   item_prices, item_trends, price_index, item_prices_by_type and shop_rankings must match.
2. Golden answers: checks/golden.csv holds frozen results for past windows. Past windows
   should never change, so any difference fails (a code change, or the source rewriting
   history: either way a person has to look).

  uv run pricecatcher-verify                 # both checks; exit 1 on any difference
  uv run pricecatcher-verify --freeze PICKS  # write checks/golden.csv once (refuses to overwrite)
  uv run pricecatcher-verify --freeze-add PICKS  # add new golden rows; existing rows never change

Writes data/summary/verify.json.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from datetime import date
from pathlib import Path

import duckdb

from pricecatcher import summaries

ROOT = Path(__file__).resolve().parents[2]
RECOMPUTE_SQL = ROOT / "checks" / "recompute.sql"
GOLDEN = ROOT / "checks" / "golden.csv"
TOLERANCE = 1e-9   # relative; both sides compute in full double precision
SAMPLES = 10

# table: (key columns, value columns)
COMPARED = {
    "item_prices": (["level", "state", "district", "item_code"],
                    ["n_shops", "n_reports", "median_price", "p25", "p75", "confidence"]),
    "item_trends": (["comparison", "level", "state", "district", "item_code"],
                    ["n_matched_shops", "median_now", "median_before", "change", "confidence"]),
    "price_index": (["comparison", "level", "state"], ["n_items", "change"]),
    "item_prices_by_type": (["level", "state", "shop_type", "item_code"],
                            ["n_shops", "n_reports", "median_price", "p25", "p75", "confidence"]),
    "shop_rankings": (["level", "state", "district", "item_code", "premise_code"],
                      ["shop_price", "n_reports", "rank", "n_ranked", "latest_price", "latest_date"]),
}
GOLDEN_FIELDS = ["as_of", "table", "comparison", "level", "state", "district", "item_code",
                 "n_shops", "n_reports", "median_price", "p25", "p75", "confidence", "n_items", "change", "note",
                 # contract v1.3 (added 2026-12-14): prices by shop type and each ranked shop's latest price
                 "shop_type", "premise_code", "shop_price", "rank", "latest_price", "latest_date"]
PRICE_FIELDS = ["n_shops", "n_reports", "median_price", "p25", "p75", "confidence"]
GOLDEN_ANSWERS = {"item_prices": PRICE_FIELDS, "item_prices_by_type": PRICE_FIELDS,
                  "price_index": ["n_items", "change"], "item_trends": ["n_items", "change"],
                  "shop_rankings": ["shop_price", "n_reports", "rank", "latest_price", "latest_date"]}


def _q(path: Path) -> str:
    return "'" + str(path).replace("'", "''") + "'"


def same(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, float) or isinstance(b, float):
        return math.isclose(float(a), float(b), rel_tol=TOLERANCE, abs_tol=TOLERANCE)
    return a == b


def recompute(con, raw: Path, accepted: dict, as_of: date) -> None:
    files = accepted["files"]
    prices = [str(raw / f["stored_path"]) for n, f in sorted(files.items()) if n.startswith("pricecatcher_")]
    con.execute(f"CREATE OR REPLACE VIEW raw_prices AS SELECT date, premise_code, item_code, price "
                f"FROM read_parquet({prices!r})")
    con.execute(f"CREATE OR REPLACE VIEW raw_premise AS SELECT * FROM read_parquet("
                f"{_q(raw / files['lookup_premise']['stored_path'])})")
    con.execute(f"SET VARIABLE as_of = DATE '{as_of}'")
    con.execute(f"SET VARIABLE held = {[int(i) for i in accepted.get('held_items', [])]}::INTEGER[]")
    con.execute(RECOMPUTE_SQL.read_text())   # DuckDB runs every statement in the file, in order


def compare_table(con, table: str, pipeline_file: Path) -> dict:
    keys, values = COMPARED[table]
    cols = keys + values
    a = con.execute(f"SELECT {', '.join(cols)} FROM read_parquet({_q(pipeline_file)})").fetchall()
    b = con.execute(f"SELECT {', '.join(cols)} FROM v_{table}").fetchall()
    nk = len(keys)
    pa = {r[:nk]: r[nk:] for r in a}
    pb = {r[:nk]: r[nk:] for r in b}
    problems = []
    for k in sorted(set(pa) | set(pb), key=repr):
        if k not in pb:
            problems.append({"key": dict(zip(keys, k)), "problem": "only in the pipeline"})
        elif k not in pa:
            problems.append({"key": dict(zip(keys, k)), "problem": "only in the recomputation"})
        else:
            diff = {c: [x, y] for c, x, y in zip(values, pa[k], pb[k]) if not same(x, y)}
            if diff:
                problems.append({"key": dict(zip(keys, k)), "problem": "values differ", "diff": diff})
    return {"rows_pipeline": len(a), "rows_recomputed": len(b), "differences": len(problems),
            "samples": problems[:SAMPLES]}


def _num(v: str):
    if v == "":
        return None
    try:
        return int(v)
    except ValueError:
        try:
            return float(v)
        except ValueError:
            return v


def _golden_actual(con, row: dict):
    """The pipeline's current answer for one golden row (None if the row doesn't exist)."""
    t = row["table"]
    where = [f"level = '{row['level']}'",
             f"state IS NOT DISTINCT FROM {repr(row['state']) if row['state'] else 'NULL'}"]
    if t != "price_index":
        where.append(f"district IS NOT DISTINCT FROM {repr(row['district']) if row['district'] else 'NULL'}")
        where.append(f"item_code = {int(row['item_code'])}")
    if t in ("price_index", "item_trends"):
        where.append(f"comparison = '{row['comparison']}'")
    if t == "item_prices_by_type":
        where.append(f"shop_type = {row['shop_type']!r}")
    if t == "shop_rankings":
        where.append(f"premise_code = {int(row['premise_code'])}")
    fields = GOLDEN_ANSWERS[t]
    got = con.execute(f"SELECT {', '.join(fields)} FROM {t} WHERE {' AND '.join(where)}").fetchall()
    # dates are kept as text in the golden file
    return (dict(zip(fields, (v.isoformat() if isinstance(v, date) else v for v in got[0]))) if got else None), fields


def golden_check(clean: Path, quality: Path, golden: Path) -> dict:
    if not golden.exists():
        return {"rows": 0, "differences": 0, "samples": [], "note": f"{golden.name} not found"}
    rows = list(csv.DictReader(golden.open(newline="")))
    problems = []
    for as_of in sorted({r["as_of"] for r in rows}):
        con = duckdb.connect()
        summaries.load(con, clean, quality)
        # Holds are about a unit change today; a past window is frozen as it was, so no holds here.
        summaries.compute(con, date.fromisoformat(as_of), held=[])
        for r in (r for r in rows if r["as_of"] == as_of):
            got, fields = _golden_actual(con, r)
            label = {k: r[k] for k in ("as_of", "table", "comparison", "level", "state", "district", "item_code",
                                       "shop_type", "premise_code", "note") if r.get(k)}
            if got is None:
                problems.append({**label, "problem": "row no longer produced"})
                continue
            diff = {f: [_num(r[f]), got[f]] for f in fields if not same(_num(r[f]), got[f])}
            if diff:
                problems.append({**label, "problem": "frozen answer changed", "diff": diff})
        con.close()
    return {"rows": len(rows), "differences": len(problems), "samples": problems[:SAMPLES * 2]}


def _key(r: dict) -> tuple:
    return tuple(r.get(k) or "" for k in ("as_of", "table", "comparison", "level", "state", "district", "item_code",
                                          "shop_type", "premise_code"))


def freeze(clean: Path, quality: Path, golden: Path, picks: Path, add: bool = False) -> int:
    """Write golden.csv from a picks file (same columns, answers empty). Never overwrites.
    With add=True, append the picks to an existing golden.csv: existing rows are copied unchanged,
    and a pick that is already frozen is refused."""
    existing: list[dict] = []
    if golden.exists() and not add:
        print(f"{golden} already exists. Golden answers are frozen; delete it by hand to re-freeze.", file=sys.stderr)
        return 1
    if add:
        if not golden.exists():
            print(f"{golden} doesn't exist yet: use --freeze", file=sys.stderr)
            return 1
        existing = list(csv.DictReader(golden.open(newline="")))
    rows = list(csv.DictReader(picks.open(newline="")))
    frozen = {_key(r) for r in existing}
    if again := [r for r in rows if _key(r) in frozen]:
        print(f"already frozen, refusing: {again[0]}", file=sys.stderr)
        return 1
    out = []
    for as_of in sorted({r["as_of"] for r in rows}):
        con = duckdb.connect()
        summaries.load(con, clean, quality)
        summaries.compute(con, date.fromisoformat(as_of), held=[])
        for r in (r for r in rows if r["as_of"] == as_of):
            got, _ = _golden_actual(con, r)
            if got is None:
                print(f"no answer for pick {r}", file=sys.stderr)
                return 1
            out.append({**{k: r.get(k, "") for k in GOLDEN_FIELDS},
                        **{k: ("" if v is None else repr(v) if isinstance(v, float) else v) for k, v in got.items()}})
        con.close()
    with golden.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=GOLDEN_FIELDS)
        w.writeheader()
        w.writerows({k: r.get(k) or "" for k in GOLDEN_FIELDS} for r in existing)
        w.writerows(out)
    print(f"froze {len(out)} golden answers in {golden}" + (f" ({len(existing)} kept unchanged)" if add else ""))
    return 0


def run(raw: Path, clean: Path, quality: Path, summary: Path, golden: Path = GOLDEN) -> dict:
    manifest = json.loads((summary / "manifest.json").read_text())
    accepted = json.loads((quality / "accepted.json").read_text())
    if manifest["accepted_run"] != accepted["run_id"]:
        raise SystemExit(f"summaries come from run {manifest['accepted_run']}, accepted is {accepted['run_id']}: "
                         "run pricecatcher-clean and pricecatcher-summarise first")
    con = duckdb.connect()
    recompute(con, raw, accepted, date.fromisoformat(manifest["as_of"]))
    tables = {t: compare_table(con, t, summary / f"{t}.parquet") for t in COMPARED}
    gold = golden_check(clean, quality, golden)
    result = {"as_of": manifest["as_of"], "accepted_run": accepted["run_id"],
              "summary_built_at": manifest["built_at"],   # which build of the summaries was checked
              "recompute": tables, "golden": gold,
              "ok": all(t["differences"] == 0 for t in tables.values()) and gold["differences"] == 0}
    (summary / "verify.json").write_text(json.dumps(result, indent=2, sort_keys=True, default=str) + "\n")
    return result


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Phase 4: recompute the summaries independently and check golden answers.")
    p.add_argument("--raw", type=Path, default=ROOT / "data" / "raw")
    p.add_argument("--clean", type=Path, default=ROOT / "data" / "clean")
    p.add_argument("--quality", type=Path, default=ROOT / "data" / "quality")
    p.add_argument("--summary", type=Path, default=ROOT / "data" / "summary")
    p.add_argument("--golden", type=Path, default=GOLDEN)
    p.add_argument("--freeze", type=Path, metavar="PICKS", help="write the golden file from a picks CSV, once")
    p.add_argument("--freeze-add", type=Path, metavar="PICKS", help="add golden rows; existing rows never change")
    args = p.parse_args(argv)
    if args.freeze or args.freeze_add:
        return freeze(args.clean, args.quality, args.golden, args.freeze or args.freeze_add, add=bool(args.freeze_add))
    r = run(args.raw, args.clean, args.quality, args.summary, args.golden)
    print(f"independent recomputation, as of {r['as_of']}:")
    for t, x in r["recompute"].items():
        verdict = "match" if x["differences"] == 0 else f"{x['differences']} DIFFERENCE(S)"
        print(f"  {t:<14} pipeline {x['rows_pipeline']:>8,} rows, recomputed {x['rows_recomputed']:>8,}: {verdict}")
        for s in x["samples"][:3]:
            print(f"      {s}")
    g = r["golden"]
    print(f"golden answers: {g['rows']} checked, " + ("all unchanged" if g["differences"] == 0
                                                       else f"{g['differences']} CHANGED") + (f" ({g['note']})" if g.get("note") else ""))
    for s in g["samples"][:5]:
        print(f"      {s}")
    print("VERIFY OK" if r["ok"] else "VERIFY FAILED")
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())

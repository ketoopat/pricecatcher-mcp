"""Make a fake data.gov.my folder from the real files, with one deliberate break.

For the Phase 2 stop point: feed the result through the real ingest and checks,
and see the load get blocked. See docs/phase2-stop-point.md.

  uv run python scripts/make_broken_source.py clean     /tmp/p2/source
  uv run python scripts/make_broken_source.py duplicate /tmp/p2/source
  uv run python scripts/make_broken_source.py rename    /tmp/p2/source
  uv run python scripts/make_broken_source.py negative  /tmp/p2/source

Copies the newest stored copies from data/raw (previous and current month, both lookups).
"""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

import duckdb

from pricecatcher.ingest import read_jsonl

BREAKS = {
    "clean": "no change",
    "duplicate": "the current month gets one row repeated",
    "rename": "the current month's 'price' column is renamed 'harga'",
    "negative": "one price in the current month becomes negative",
}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("break_", metavar="break", choices=BREAKS, help=", ".join(BREAKS))
    ap.add_argument("out", type=Path, help="folder to write the fake source into")
    ap.add_argument("--raw-dir", type=Path, default=Path("data/raw"))
    args = ap.parse_args()

    manifest = read_jsonl(args.raw_dir / "manifest.jsonl")
    newest: dict[str, dict] = {}
    for e in manifest:
        if e["status"] == "ok":
            newest[e["name"]] = e
    months = sorted(n for n in newest if n.startswith("pricecatcher_"))[-2:]
    args.out.mkdir(parents=True, exist_ok=True)
    for name in months + ["lookup_item", "lookup_premise"]:
        dest = args.out / f"{name}.parquet"
        dest.unlink(missing_ok=True)
        shutil.copyfile(args.raw_dir / newest[name]["stored_path"], dest)
        dest.chmod(0o644)

    current = args.out / f"{months[-1]}.parquet"
    sql = {
        "duplicate": "SELECT * FROM t UNION ALL (SELECT * FROM t LIMIT 1)",
        "rename": "SELECT date, premise_code, item_code, price AS harga FROM t",
        "negative": "SELECT date, premise_code, item_code, CASE WHEN rn = 1 THEN -price ELSE price END AS price "
                    "FROM (SELECT *, row_number() OVER () AS rn FROM t)",
    }.get(args.break_)
    if sql:
        con = duckdb.connect()
        con.execute(f"CREATE TABLE t AS SELECT * FROM read_parquet('{current}')")
        con.execute(f"COPY ({sql}) TO '{current}' (FORMAT parquet)")
    print(f"{args.out}: {', '.join(months)} + lookups. Break: {BREAKS[args.break_]}")
    print(f"Next: uv run pricecatcher-ingest --raw-dir {args.out.parent}/raw --base-url file://{args.out.resolve()}/")


if __name__ == "__main__":
    main()

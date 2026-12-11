"""Phase 3 stop point: show random raw rows next to their cleaned rows, to compare by hand.

  uv run python scripts/trace_rows.py            # 20 random rows (+3 tricky ones)
  uv run python scripts/trace_rows.py --seed 7   # a different random 20

RAW comes straight from the stored raw files that data/quality/accepted.json points at.
CLEAN comes from data/clean/. Nothing is computed twice: you do the comparing.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import duckdb


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("-n", type=int, default=20)
    ap.add_argument("--raw-dir", type=Path, default=Path("data/raw"))
    ap.add_argument("--quality-dir", type=Path, default=Path("data/quality"))
    ap.add_argument("--clean", type=Path, default=Path("data/clean"))
    args = ap.parse_args()

    files = json.loads((args.quality_dir / "accepted.json").read_text())["files"]
    con = duckdb.connect()
    months = [n for n in files if n.startswith("pricecatcher_")]
    con.execute("CREATE VIEW raw_prices AS " + " UNION ALL ".join(
        f"SELECT *, '{args.raw_dir / files[n]['stored_path']}' AS raw_file FROM read_parquet('{args.raw_dir / files[n]['stored_path']}')"
        for n in months))
    con.execute(f"CREATE VIEW raw_item AS SELECT * FROM read_parquet('{args.raw_dir / files['lookup_item']['stored_path']}')")
    con.execute(f"CREATE VIEW raw_premise AS SELECT * FROM read_parquet('{args.raw_dir / files['lookup_premise']['stored_path']}')")
    for t in ("prices", "items", "premises"):
        con.execute(f"CREATE VIEW c_{t} AS SELECT * FROM '{args.clean / (t + '.parquet')}'")

    con.execute(f"SELECT setseed({(args.seed % 1000) / 1000})")
    sample = con.execute(f"SELECT date, premise_code, item_code FROM raw_prices ORDER BY random() LIMIT {args.n}").fetchall()
    tricky = con.execute("""
        (SELECT date, premise_code, item_code, 'unknown item code' FROM raw_prices
         WHERE item_code NOT IN (SELECT item_code FROM raw_item) LIMIT 1)
        UNION ALL
        (SELECT date, premise_code, item_code, 'shop type with a trailing space' FROM raw_prices
         WHERE premise_code IN (SELECT premise_code FROM raw_premise WHERE premise_type = 'Pasar Basah ') LIMIT 1)
        UNION ALL
        (SELECT date, premise_code, item_code, 'repaired item name' FROM raw_prices
         WHERE item_code IN (SELECT item_code FROM raw_item WHERE contains(item, 'b' || chr(9))) LIMIT 1)""").fetchall()

    rows = [(*r, None) for r in sample] + tricky
    for i, (d, p, it, why) in enumerate(rows, 1):
        raw = con.execute("""
            SELECT f.date, f.premise_code, f.item_code, f.price, i.item, i.unit, pr.premise, pr.premise_type,
                   pr.state, pr.district, f.raw_file
            FROM raw_prices f LEFT JOIN raw_item i USING (item_code) LEFT JOIN raw_premise pr USING (premise_code)
            WHERE f.date = ? AND f.premise_code = ? AND f.item_code = ?""", [d, p, it]).fetchall()[0]
        cl = con.execute("""
            SELECT f.date, f.premise_code, f.item_code, f.price, i.item_bm, i.item_en, i.unit, pr.premise,
                   pr.premise_type, pr.premise_type_en, pr.state, pr.district
            FROM c_prices f LEFT JOIN c_items i USING (item_code) LEFT JOIN c_premises pr USING (premise_code)
            WHERE f.date = ? AND f.premise_code = ? AND f.item_code = ?""", [d, p, it]).fetchall()
        title = f"#{i}" + (f"  (tricky: {why})" if why else "")
        print(f"\n{title}")
        print(f"  RAW    {raw[0]} | shop {raw[1]} | item {raw[2]} | RM{raw[3]} | {raw[4]!r} ({raw[5]!r}) | "
              f"{raw[6]!r} | type {raw[7]!r} | {raw[8]}, {raw[9]}")
        if len(cl) != 1:
            print(f"  CLEAN  !! found {len(cl)} matching clean rows (expected 1)")
            continue
        c = cl[0]
        print(f"  CLEAN  {c[0]} | shop {c[1]} | item {c[2]} | RM{c[3]} | {c[4]!r} / EN {c[5]!r} ({c[6]!r}) | "
              f"{c[7]!r} | type {c[8]!r} = {c[9]!r} | {c[10]}, {c[11]}")
    print("\nRaw files used:")
    for (f,) in con.execute("SELECT DISTINCT raw_file FROM raw_prices ORDER BY 1").fetchall():
        print(f"  {f}")


if __name__ == "__main__":
    main()

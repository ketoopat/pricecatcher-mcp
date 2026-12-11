# Phase 2 stop point: broken files must block the load

Goal: feed deliberately broken files through the **real** ingest and checks, and see each one blocked, while the last good load stays in place.

Everything happens in a throwaway folder (`/tmp/p2`), never in `data/`. Run from the project folder:

```bash
cd ~/Documents/pricecatcher-mcp
rm -rf /tmp/p2
```

## 1. A clean load first

```bash
uv run python scripts/make_broken_source.py clean /tmp/p2/source
uv run pricecatcher-ingest --raw-dir /tmp/p2/raw --base-url file:///tmp/p2/source/
uv run pricecatcher-gates  --raw-dir /tmp/p2/raw --quality-dir /tmp/p2/quality
```

Expect the last line to start with `ACCEPTED`. Note the run ID on the first line: that's the good load.

## 2. Each broken file

Run these three lines once for each break: `duplicate`, `rename`, `negative`. Replace `BREAK` with the name.

```bash
uv run python scripts/make_broken_source.py BREAK /tmp/p2/source
uv run pricecatcher-ingest --raw-dir /tmp/p2/raw --base-url file:///tmp/p2/source/
uv run pricecatcher-gates  --raw-dir /tmp/p2/raw --quality-dir /tmp/p2/quality
```

| Break | Expect a `FAIL` line for | Last line |
|---|---|---|
| `duplicate` (one row repeated) | `key_uniqueness` | `BLOCKED … Last good load: <the run ID from step 1>` |
| `rename` (`price` renamed `harga`) | `schema` (and `ingest`, because the day fingerprint needs `price`) | same |
| `negative` (one price below zero) | `values` | same |

## 3. Confirm the good load is still the published one

```bash
grep run_id /tmp/p2/quality/accepted.json
```

It should still show the run ID from step 1.

The automatic tests (`uv run pytest`) also cover 7 more breaks: zero price, null shop code, a date outside the file's month, price stored as text, rows removed from a month, a duplicate lookup code, and a missing lookup file.

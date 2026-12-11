# Phase 3 stop point: trace 20 raw rows to their clean rows by hand

Goal: confirm with your own eyes that cleaning never changes a price, date or code, and that names and shop types are tidied correctly.

```bash
cd ~/Documents/pricecatcher-mcp
uv run python scripts/trace_rows.py
```

It prints 20 random rows, plus 3 tricky ones, each as two lines:

- **RAW**: straight from the stored raw files (the price file and the lookups), untouched
- **CLEAN**: from `data/clean/`

For each pair, check:

1. **Date, shop code, item code and price are identical.** Cleaning must never change these.
2. **Item name and unit** match, apart from tidied spaces and repaired characters.
3. **Shop name, state and district** match (tidied spaces only; never translated).
4. **Shop type** matches, and its English name is right (e.g. `Kedai Runcit` = `Sundry shop`).
5. `EN None` is expected for items for now: English names aren't drafted yet.

The 3 tricky rows should show:

| Tricky row | Expect in CLEAN |
|---|---|
| unknown item code | item name `None`, EN `Unknown item (code …)` |
| shop type with a trailing space | `'Pasar Basah '` becomes `'Pasar Basah' = 'Wet market'` |
| repaired item name | `b\t%` becomes `≥` |

Want a different sample? `uv run python scripts/trace_rows.py --seed 7`

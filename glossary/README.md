# Shared glossary (BM ↔ EN)

One source for every translated word: the website, the MCP's search and the MCP's answers all read these files. Edit them by hand (a spreadsheet works), and set `reviewed` to `yes` only after checking. `reviewed = claude` means Claude checked it but Aiman hasn't yet; only `yes` counts as reviewed.

| File | One row per | Columns |
|---|---|---|
| `items.csv` | item code that has prices | `item_code`, `item_bm` (official name, tidied spaces only), `unit`, `name_en`, `synonyms_bm`, `synonyms_en`, `reviewed`, `notes` |
| `shop_types.csv` | shop type that has prices | `type_bm` (official label), `type_en`, `reviewed`, `notes` |
| `terms.csv` | phrase used on the site / in answers | `key`, `en`, `bm`, `reviewed`, `notes` |

Rules:
- **English names are drafted with ILMU, then reviewed by hand.** A wrong name sends people to the wrong product. Take extra care with multi-name items, e.g. "SAWI PENDEK/JEPUN/SIOW PAK CHOY", "IKAN KEMBUNG KECIL/PELALING".
- **Official BM names stay as published.** Never edit `item_bm`; fix the English instead.
- **Shop names and addresses are never translated**, so they aren't here.
- **Placeholders** like `{n_shops}`, `{state}`, `{date}`, `{code}` must appear unchanged in both languages.
- Synonyms: separate with `;` (e.g. `ayam; ayam standard`).

Adding new rows: `uv run pricecatcher-glossary-sync` adds any item or shop type that has prices but no row yet. It never changes existing rows. It reports official names that changed since a row was added.

## Drafting BM with ILMU

`uv run python scripts/translate_terms.py` drafts BM for empty cells in `terms.csv` with ILMU (`ilmu-v3.1` by default; `--model ilmu-glm-5.3` for the other model, `--all` to redraft unreviewed rows). The prompt asks for formal Malaysian Malay in the style of government websites (data.gov.my, kwsp.gov.my, bnm.gov.my/bm). The script rejects any draft that changes a placeholder or drops a protected name. Drafts are saved with `reviewed = no`: check each one by hand.

The key is read from `.env` (`ILMU_API_KEY`), which is gitignored and never committed.

## Drafting English item names with ILMU

`uv run python scripts/translate_items.py` drafts `name_en` for empty, unreviewed rows in `items.csv`. Two models draft every name: `ilmu-glm-5.3`'s goes into `name_en`; where `ilmu-v3.1` disagrees, its version is written in `notes` as `ilmu-v3.1: …`, so you can compare. Rows a model wasn't sure about say `ILMU unsure: …`, and codes sharing a BM name say `Same BM name as …`.

Automatic checks: every number in the BM name must appear in the English, `≥`/`≤` must stay, and the brand after `CAP`/`JENAMA` must stay. A draft that fails is replaced by the other model's if that one passes, otherwise left blank. Codes with the same BM name get the same English name. `--tidy-only` runs just those last steps without calling ILMU; `--all` redrafts every unreviewed row.

The checks catch slips, not meaning: a wrong but well-formed name (e.g. "green bean" for kacang hijau, which is mung bean) passes. Every row still needs a person.

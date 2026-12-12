"""Draft English item names for glossary/items.csv with ILMU. Drafts only: a person reviews every line.

  uv run python scripts/translate_items.py           # fill empty name_en cells
  uv run python scripts/translate_items.py --all     # redraft every unreviewed row

Two models draft each name: the first (default ilmu-glm-5.3) goes into name_en; when the
second (default ilmu-v3.1) disagrees, its version goes into notes so the reviewer sees both.
Rows a model marks as unsure are noted too. Rows marked reviewed = yes are never touched.

Then a tidy pass (also on its own with --tidy-only, no ILMU calls):
  - a rejected draft is replaced by the second model's, if that one passes the checks
  - codes with the same BM name get the same English name (the lowest code's)

Automatic checks, per draft (a failed draft is left blank and reported):
  - every number in the BM name appears in the English (sizes, grades, 8 HINGGA 12 ...)
  - ≥ and ≤ are kept
  - the brand after CAP / JENAMA is kept

Reads ILMU_API_KEY from .env (never printed, never committed).
"""

from __future__ import annotations

import argparse
import collections
import csv
import json
import re
import sys
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from translate_terms import API, load_key  # noqa: E402

ITEMS = ROOT / "glossary" / "items.csv"
CLEAN_ITEMS = ROOT / "data" / "clean" / "items.parquet"
FIELDS = ["item_code", "item_bm", "unit", "name_en", "synonyms_bm", "synonyms_en", "reviewed", "notes"]
BATCH = 40

SYSTEM = """You name grocery items in English for a public Malaysian price website. The items \
come from PriceCatcher, the price survey of KPDN (Malaysia's Ministry of Domestic Trade and Cost \
of Living), and their official names are in Bahasa Melayu.

For each item, write the English name a shopper in Malaysia would recognise on a price list.

Rules:
- Translate the descriptive words; keep brand names. "CAP X" and "JENAMA X" mean "X brand": \
write "X brand" or put the brand first (e.g. "KICAP MANIS ADABI" -> "Adabi Sweet Soy Sauce").
- Write brands the way the brand writes them in Malaysia (MAGGI -> Maggi, F&N stays F&N, \
DUTCH LADY -> Dutch Lady, 100 PLUS -> 100Plus is fine but keep the number).
- Keep every number, grade, size, weight range, percentage and the symbols ≥ and ≤.
- Keep country of origin, packaging (box, bottle, can, packet) and variant in brackets, in English.
- "PELBAGAI JENAMA" = "various brands". "PELBAGAI PERISA" = "assorted flavours". \
"TEMPATAN" = "local". "IMPORT" = "imported". "SST5%" stays "SST 5%".
- For local fish, vegetables and fruit, use the usual English name and keep the Malay name in \
brackets when English speakers in Malaysia also use it or when the English name is uncommon, \
e.g. "IKAN KEMBUNG" -> "Indian mackerel (kembung)", "KACANG BENDI" -> "Okra (lady's fingers)".
- When the Malay name lists alternatives with "/", keep all of them.
- Don't add the unit: it is shown separately. The unit is given only for context.
- Use sentence case: capital first letter, brand names as the brand writes them, the rest lower case.
- Malaysian English spelling (flavour, colour).
- If you're not sure what the item is, still give your best name, set "unsure": true and say why in "why".

Answer with JSON only: an object mapping each item code to {"en": "...", "unsure": false, "why": ""}."""


def numbers(s: str) -> list[str]:
    return sorted(re.findall(r"\d+(?:\.\d+)?", s))


def brand(bm: str) -> str | None:
    # The brand is the run of words after CAP / JENAMA, up to a bracket, comma, dash or number.
    m = re.search(r"\b(?:CAP|JENAMA)\s+'?([A-Z&'.]+(?: [A-Z&'.]+)*)", bm)
    return m.group(1).strip(" '") if m else None


def problems(bm: str, en: str) -> list[str]:
    found = []
    if not en:
        return ["no name returned"]
    missing = [n for n in numbers(bm) if n not in numbers(en)]
    if missing:
        found.append(f"numbers {missing} missing")
    for sym in "≥≤":
        if sym in bm and sym not in en:
            found.append(f"'{sym}' missing")
    b = brand(bm)
    squash = lambda s: re.sub(r"[^a-z0-9&]", "", s.lower())  # noqa: E731
    if b and b != "PELBAGAI" and squash(b) not in squash(en):
        found.append(f"brand '{b}' missing")
    return found


def context() -> dict[str, dict]:
    """Group and category for each item code, from the clean items table (if built)."""
    if not CLEAN_ITEMS.exists():
        return {}
    import duckdb
    rows = duckdb.sql(f"SELECT item_code, item_group, item_category FROM '{CLEAN_ITEMS}'").fetchall()
    return {str(c): {"group": g, "category": k} for c, g, k in rows}


def ask(model: str, items: dict[str, dict], key: str) -> tuple[dict, int]:
    payload = {"model": model, "temperature": 0, "messages": [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": json.dumps(items, ensure_ascii=False, indent=1)}]}
    req = urllib.request.Request(API, data=json.dumps(payload).encode(), method="POST", headers={
        "Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as resp:
        body = json.load(resp)
    text = body["choices"][0]["message"]["content"].strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    return json.loads(text), body.get("usage", {}).get("total_tokens", 0)


def tidy(rows: list[dict], first: str, second: str) -> tuple[int, int]:
    """Fall back to the second model's draft when the first was rejected; one English name per BM name."""
    fallback = harmonised = 0
    for r in rows:
        if r["reviewed"].strip().lower() == "yes" or r["name_en"].strip():
            continue
        alt = re.search(rf"{re.escape(second)}: ([^;]+)", r["notes"])
        if alt and not problems(r["item_bm"], alt.group(1).strip()):
            r["name_en"] = alt.group(1).strip()
            r["notes"] = re.sub(r"ILMU unsure: draft rejected \(", f"EN drafted by {second}: {first}'s draft rejected (", r["notes"])
            r["notes"] = re.sub(rf";\s*{re.escape(second)}: [^;]+", "", r["notes"])
            fallback += 1
    by_name: dict[str, list[dict]] = collections.defaultdict(list)
    for r in rows:
        by_name[r["item_bm"]].append(r)
    for group in by_name.values():
        if len(group) < 2:
            continue
        group.sort(key=lambda r: int(r["item_code"]))
        reviewed = [r for r in group if r["reviewed"].strip().lower() == "yes" and r["name_en"].strip()]
        name = (reviewed or [r for r in group if r["name_en"].strip()] or [{"name_en": ""}])[0]["name_en"]
        for r in group:
            if r["reviewed"].strip().lower() != "yes" and name and r["name_en"] != name:
                r["name_en"] = name
                harmonised += 1
    for r in rows:   # a second-model note that now matches the name is no longer a disagreement
        r["notes"] = "; ".join(n for n in r["notes"].split("; ")
                               if not (n.startswith(f"{second}: ") and n[len(second) + 2:].strip().lower() == r["name_en"].lower()))
    return fallback, harmonised


def write(rows: list[dict]) -> None:
    with ITEMS.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true", help="redraft every unreviewed row, not only empty ones")
    ap.add_argument("--model", default="ilmu-glm-5.3", help="its drafts go into name_en")
    ap.add_argument("--second", default="ilmu-v3.1", help="its drafts are noted where they differ ('' to skip)")
    ap.add_argument("--tidy-only", action="store_true", help="only run the tidy pass on the file, no ILMU calls")
    args = ap.parse_args()

    with ITEMS.open(newline="") as f:
        rows = list(csv.DictReader(f))
    if args.tidy_only:
        fb, hz = tidy(rows, args.model, args.second)
        write(rows)
        print(f"tidy: {fb} rejected draft(s) replaced by {args.second}'s, {hz} name(s) made the same as their twin code's")
        return 0
    todo = [r for r in rows if r["reviewed"].strip().lower() != "yes" and (args.all or not r["name_en"].strip())]
    if not todo:
        print("Nothing to draft.")
        return 0
    ctx = context()
    same_name = collections.Counter(r["item_bm"] for r in rows)
    key = load_key()
    models = [m for m in (args.model, args.second) if m]
    drafts: dict[str, dict[str, dict]] = {m: {} for m in models}
    tokens = 0
    for i in range(0, len(todo), BATCH):
        batch = {r["item_code"]: {"bm": r["item_bm"], "unit": r["unit"], **ctx.get(r["item_code"], {})}
                 for r in todo[i:i + BATCH]}
        for m in models:
            got, used = ask(m, batch, key)
            drafts[m].update({str(k): v for k, v in got.items()})
            tokens += used
        print(f"  drafted {min(i + BATCH, len(todo))}/{len(todo)}", flush=True)

    today = date.today().isoformat()
    ok = rejected = differ = unsure = 0
    for r in todo:
        code, bm = r["item_code"], r["item_bm"]
        first = drafts[args.model].get(code) or {}
        en = (first.get("en") or "").strip()
        issues = problems(bm, en)
        notes = [n for n in re.split(r";\s*", r["notes"]) if n and not n.startswith(("EN drafted by", "ilmu-", "ILMU unsure", "Same BM name"))]
        if issues:
            rejected += 1
            r["name_en"] = ""
            notes.append(f"ILMU unsure: draft rejected ({', '.join(issues)}): {en!r}")
            print(f"REJECT {code:>5} {bm}: {'; '.join(issues)} -> {en!r}")
        else:
            ok += 1
            r["name_en"] = en
            notes.append(f"EN drafted by {args.model} on {today}")
        if args.second:
            alt = ((drafts[args.second].get(code) or {}).get("en") or "").strip()
            if alt and alt.lower() != en.lower():
                differ += 1
                notes.append(f"{args.second}: {alt}")
        if first.get("unsure"):
            unsure += 1
            notes.append(f"ILMU unsure: {first.get('why') or 'no reason given'}")
        if same_name[bm] > 1:
            others = [x["item_code"] + " (" + x["unit"] + ")" for x in rows if x["item_bm"] == bm and x["item_code"] != code]
            notes.append(f"Same BM name as {', '.join(others)}")
        r["reviewed"] = "no"
        r["notes"] = "; ".join(notes)

    fb, hz = tidy(rows, args.model, args.second)
    write(rows)
    print(f"tidy: {fb} rejected draft(s) replaced by {args.second}'s, {hz} name(s) made the same as their twin code's")
    print(f"\n{ok} drafted, {rejected} rejected, {differ} where {args.second or 'the second model'} disagrees, "
          f"{unsure} marked unsure. Tokens used: {tokens}. All drafts are reviewed = no: check each one by hand.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

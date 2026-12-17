"""Draft BM for glossary/terms.csv (or the website's site/strings.csv) with ILMU.
Drafts only: a person reviews every line.

  uv run python scripts/translate_terms.py                          # fill empty BM cells
  uv run python scripts/translate_terms.py --all                    # redraft every unreviewed BM cell
  uv run python scripts/translate_terms.py --file site/strings.csv  # the website's interface text

Reads ILMU_API_KEY from .env (never printed, never committed). Sends all phrases in one
request. Rejects a draft that drops or changes a placeholder ({n_shops}) or a protected name.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TERMS = ROOT / "glossary" / "terms.csv"
FIELDS = ["key", "en", "bm", "reviewed", "notes"]
API = "https://api.ilmu.ai/v1/chat/completions"
PROTECTED = ["PriceCatcher", "KPDN", "data.gov.my", "CC BY 4.0", "RM", "AI", "CSV", "ChatGPT", "Claude"]

SYSTEM = """You translate interface text for a public Malaysian website that shows retail prices \
from PriceCatcher (KPDN), published on data.gov.my.

Translate from English into standard Malaysian Malay with Dewan Bahasa dan Pustaka spelling. \
Use Malaysian words, never Indonesian ones. Keep each translation about as short as the English: \
most are labels, buttons and short notices; a few are paragraphs for a page explaining the method.
Follow the style guide and the fixed terms below exactly.

Rules:
- Keep every placeholder in curly braces exactly as it is, e.g. {n_shops}, {state}, {date}, {code}.
- Keep these names unchanged: PriceCatcher, KPDN, data.gov.my, CC BY 4.0, RM.
- Use the notes only as context; don't translate them. Follow any instruction in a note about
  what the BM value must be or which words to keep.

Answer with JSON only: an object mapping each key to its Malay translation."""

STYLE = ROOT / "glossary" / "style-bm.md"
# Words the style guide rules out. A draft containing one is rejected, not saved.
BANNED = [(re.compile(r"\bitem\b", re.I), "uses 'item' (the glossary says 'barangan')"),
          (re.compile(r"\bkamu\b", re.I), "uses 'kamu' (the style guide says 'anda')"),
          (re.compile(r"\bbarang\b", re.I), "uses 'barang' (the glossary says 'barangan')"),
          (re.compile(r"\bharga (pertengahan|tengah|pasaran)\b", re.I),
           "uses 'harga pertengahan', 'harga tengah' or 'harga pasaran' (the glossary says 'harga median', Aiman 2026-12-17)"),
          (re.compile(r"\bharga biasa\b", re.I), "uses 'harga biasa' (the glossary says 'harga median')")]


def system_prompt(skip: set[str]) -> str:
    """The rules, the BM style guide, and every approved term (reviewed = yes) as fixed wording."""
    parts = [SYSTEM]
    if STYLE.exists():
        parts.append("STYLE GUIDE (follow it):\n" + STYLE.read_text())
    fixed = []
    for path in (TERMS, ROOT / "site" / "strings.csv"):
        if path.exists():
            with path.open(newline="") as f:
                fixed += [f"- {r['en']} -> {r['bm']}" for r in csv.DictReader(f)
                          if r["reviewed"].strip().lower() == "yes" and r["bm"].strip() and r["key"] not in skip]
    if fixed:
        parts.append("APPROVED WORDING (reuse these words and phrases where they fit):\n" + "\n".join(fixed))
    return "\n\n".join(parts)


def load_key() -> str:
    key = os.environ.get("ILMU_API_KEY")
    env = ROOT / ".env"
    if not key and env.exists():
        for line in env.read_text().splitlines():
            if line.startswith("ILMU_API_KEY="):
                key = line.split("=", 1)[1].strip().strip('"').strip("'")
    if not key:
        sys.exit("ILMU_API_KEY not found in the environment or .env")
    return key


def placeholders(s: str) -> list[str]:
    return sorted(re.findall(r"\{[a-z_]+\}", s))


def problems(en: str, bm: str) -> list[str]:
    found = []
    if placeholders(en) != placeholders(bm):
        found.append(f"placeholders {placeholders(en)} became {placeholders(bm)}")
    for name in PROTECTED:
        if name in en and name not in bm:
            found.append(f"'{name}' missing")
    for pattern, why in BANNED:
        if pattern.search(re.sub(r"\{[a-z_]+\}", "", bm)):  # placeholders like {item} don't count
            found.append(why)
    return found


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true", help="redraft every unreviewed row, not only empty ones")
    ap.add_argument("--model", default="ilmu-v3.1")
    ap.add_argument("--file", type=Path, default=TERMS, help="CSV with key,en,bm,reviewed,notes")
    args = ap.parse_args()
    terms = args.file if args.file.is_absolute() else ROOT / args.file

    with terms.open(newline="") as f:
        rows = list(csv.DictReader(f))
    todo = [r for r in rows if r["reviewed"].strip().lower() != "yes" and (args.all or not r["bm"].strip())]
    if not todo:
        print("Nothing to translate.")
        return 0

    payload = {"model": args.model, "temperature": 0, "messages": [
        {"role": "system", "content": system_prompt({r["key"] for r in todo})},
        {"role": "user", "content": json.dumps({r["key"]: {"en": r["en"], "notes": r["notes"]} for r in todo},
                                               ensure_ascii=False, indent=1)},
    ]}
    req = urllib.request.Request(API, data=json.dumps(payload).encode(), method="POST", headers={
        "Authorization": f"Bearer {load_key()}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        body = json.load(resp)
    text = body["choices"][0]["message"]["content"].strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)  # tolerate a fenced answer
    drafts = json.loads(text)

    stamp = f"BM drafted by {args.model} on {date.today()}"
    ok = rejected = 0
    for r in todo:
        bm = drafts.get(r["key"]) or ""
        if isinstance(bm, dict):  # sometimes the model answers {"bm": "..."} instead of the text itself
            bm = bm.get("bm") or bm.get("ms") or bm.get("translation") or ""
        bm = bm.strip() if isinstance(bm, str) else ""
        issues = ["no translation returned"] if not bm else problems(r["en"], bm)
        if issues:
            rejected += 1
            print(f"REJECT {r['key']}: {'; '.join(issues)} -> {bm!r}")
            continue
        r["bm"], r["reviewed"] = bm, "no"
        r["notes"] = "; ".join(x for x in [re.sub(r";? ?BM drafted by .*$", "", r["notes"]).strip(), stamp] if x)
        ok += 1
        print(f"OK     {r['key']:<24} {r['en']!r}\n       {'':<24} {bm!r}")

    with terms.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    usage = body.get("usage", {})
    print(f"\n{ok} drafted, {rejected} rejected. Tokens used: {usage.get('total_tokens', '?')}. "
          f"All drafts are reviewed = no: check each one by hand.")
    return 1 if rejected else 0


if __name__ == "__main__":
    sys.exit(main())

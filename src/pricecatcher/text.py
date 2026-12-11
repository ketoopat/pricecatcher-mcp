"""Repair broken characters in lookup text. Each repair is narrow and backed by evidence.

Found in the lookups on 2026-12-12 (see PLAN.md Phase 3):
1. Symbols whose bytes lost their top bit: "≥" (E2 89 A5) became "b", tab, "%";
   "≤" (E2 89 A4) became "b", tab, "$". 4 item names, e.g. "IKAN JENAHAK (b\t% 1 KILOGRAM SEEKOR)".
   Other item names in the same lookup use ≥ and ≤ correctly.
2. UTF-8 text read as Windows-1252 ("mojibake"): "CAFÃ‰" for "CAFÉ", "VERVEÂ®" for "VERVE®". 5 shops.
3. Cyrillic letters that look Latin: "KEDAI RUNCIТ ТОВОH" for "KEDAI RUNCIT TOBOH". 3 shops.
"""

from __future__ import annotations

import re

STRIPPED_SYMBOLS = {"b\t%": "≥", "b\t$": "≤"}
MOJIBAKE_MARKERS = ("Ã", "Â", "â€")
# Cyrillic letters that look the same as Latin ones.
LOOKALIKES = str.maketrans("АВЕКМНОРСТХаеорсху", "ABEKMHOPCTXaeopcxy")
CYRILLIC = re.compile("[Ѐ-ӿ]")


def repair_text(s: str | None) -> str | None:
    if s is None:
        return None
    for broken, symbol in STRIPPED_SYMBOLS.items():
        s = s.replace(broken, symbol)
    if any(m in s for m in MOJIBAKE_MARKERS):
        try:
            s = s.encode("cp1252").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass  # not mojibake after all: leave it
    if CYRILLIC.search(s):
        fixed = s.translate(LOOKALIKES)
        if not CYRILLIC.search(fixed):  # only when every Cyrillic letter had a Latin twin
            s = fixed
    return s


def text_problems(s: str | None) -> list[str]:
    """Which kinds of broken text a value has (used by the Phase 2 messy-text check)."""
    if not s:
        return []
    found = []
    if any(b in s for b in STRIPPED_SYMBOLS):
        found.append("stripped symbol (≥/≤)")
    if any(m in s for m in MOJIBAKE_MARKERS):
        found.append("wrong encoding (e.g. Ã‰ for É)")
    if CYRILLIC.search(s):
        found.append("Cyrillic lookalike letters")
    return found

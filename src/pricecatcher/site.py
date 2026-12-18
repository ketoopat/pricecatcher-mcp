"""Phase 6: build the public website (EN | BM) from the live published folder.

  uv run pricecatcher-site            # build data/site/ from data/publish/latest.json
  uv run pricecatcher-site --serve    # build, then preview at http://localhost:8000

What it reads: only the published folder that latest.json points to (Phase 5), plus the
interface text in site/strings.csv and glossary/terms.csv, and site/config.json. It never reads
raw or clean data, and it calculates nothing new: every number on the site is a number from the
published files (sorting and picking rows is all it does).

Pages (each in /en/ and /ms/):
  home                      search, my area, my list, popular items, prices moving, all items
  item, all of Malaysia     national number, trends, cheapest shops, a table of states
  item, one state           state number, and a card per district (the visitor's district first)
  methods, status
Data for the page scripts: /data/areas/<state>.json (every item's number in the state and each
district), and one CSV per item.

Pages are plain HTML that work without JavaScript (AI tools fetch them as they are). The script
adds: the visitor's area and list (kept in the browser only), filters and sharing.

Rules from PLAN.md Phase 6:
  - translated once, at build time: the build stops if a key lacks EN or BM text, or if a
    translation changed a {placeholder}.
  - round for display only; a change that rounds to zero shows as "no change", never -0.0%.
  - every page shows the data-as-of date, shop counts and confidence, a "Copy for AI" block,
    a link to the other language and a CSV download.
  - shop names and addresses are third-party text: control characters are stripped and the
    length is capped before they reach a page or the "Copy for AI" text.
"""

from __future__ import annotations

import argparse
import base64
import csv
import functools
import hashlib
import http.server
import json
import re
import shutil
import sys
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

import duckdb
from jinja2 import Environment, FileSystemLoader, StrictUndefined

from pricecatcher import mcp_data

ROOT = Path(__file__).resolve().parents[2]
SITE_SRC = ROOT / "site"
PUBLISH = ROOT / "data" / "publish"
OUT = ROOT / "data" / "site"

LANGS = ("en", "ms")
TOP_SHOPS = 10       # cheapest shops shown under "All"
TOP_PER_TYPE = 5     # cheapest shops shown for each shop type filter
MOVING = 5           # rises and falls shown under "prices moving"
MAX_TEXT = 120       # longest shop name or address shown
MONTHS = {
    "en": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
    "ms": ["Jan", "Feb", "Mac", "Apr", "Mei", "Jun", "Jul", "Ogo", "Sep", "Okt", "Nov", "Dis"],
}
ITEMS_PATH = {"en": "items", "ms": "barangan"}


def fmt_day(d: date, lang: str) -> str:
    """A date inside the 28-day window, so no year: "9 Dec" / "9 Dis"."""
    return f"{d.day} {MONTHS[lang][d.month - 1]}"


def latest_differs(r: dict) -> bool:
    """A ranked shop's latest price is worth showing only when it differs from its 28-day price."""
    return r.get("latest_price") is not None and abs(r["latest_price"] - r["shop_price"]) > 0.005
MY_SHOPS_PATH = {"en": "my-shops", "ms": "kedai-saya"}
CONFIG_DIR = ROOT / "config"
# "Everyday items" on the home page: chosen by a rule from spending weights, not by hand (Aiman, 2026-12-14).
# Price-controlled goods are shown apart, in "Fixed prices set by KPDN".
EVERYDAY_COUNT = 12
EVERYDAY_MIN_STATES = 12   # an item must have a number in at least this many states
EVERYDAY_SKIP = {"13120"}  # personal care: its spending share covers much PriceCatcher doesn't track (cosmetics...)
COMPARISONS = ("prev_28d", "year_ago")
PLACEHOLDER = re.compile(r"\{[a-z_]+\}")
CONTROL = re.compile("[\x00-\x1f\x7f-\x9f​-‏‪-‮⁦-⁩]")
# Text the page script needs, in the page's language.
JS_KEYS = ("trend_up", "trend_down", "trend_flat", "vs_prev_28d_short", "basis_low", "basis_normal",
           "typical_price", "add_to_list", "in_list", "my_list_empty", "moving_title", "rising", "falling",
           "moving_none", "see_your_area", "your_area_none", "whole_state", "malaysia", "remove",
           "no_number_here", "copied", "search_none", "area_showing_all", "change", "set_area", "find_item",
           "show_all", "add_shop", "in_shops", "my_shops_none", "my_list_none_for_shops", "shop_no_price",
           "cheapest_of_yours", "typical_here", "no_shops_found", "set_area_first", "see_shop",
           "my_shops_title", "find_shop_btn", "n_items_priced", "confirm_clear_list", "confirm_clear_shops",
           "shop_all_items", "latest_on", "basket_title", "basket_total", "basket_note", "basket_missing",
           "basket_in_state", "basket_low", "cancel", "remove_all", "choose_state", "choose_district")


class SiteError(Exception):
    """The site can't be built safely (missing text, broken translation, no published data)."""


# ---------- text ----------

@dataclass
class Strings:
    """Interface text: key -> {"en": ..., "ms": ...}. BM lives in the 'bm' column of the CSVs."""

    text: dict[str, dict[str, str]] = field(default_factory=dict)

    @classmethod
    def load(cls, *paths: Path) -> "Strings":
        s = cls()
        for p in paths:
            with p.open(newline="") as f:
                for r in csv.DictReader(f):
                    if r["key"] in s.text:
                        raise SiteError(f"{p.name}: key {r['key']!r} is defined twice")
                    s.text[r["key"]] = {"en": r["en"].strip(), "ms": r["bm"].strip()}
        return s

    def problems(self) -> list[str]:
        found = []
        for key, t in self.text.items():
            for lang in LANGS:
                if not t[lang]:
                    found.append(f"{key}: no {'EN' if lang == 'en' else 'BM'} text")
            if t["en"] and t["ms"] and sorted(PLACEHOLDER.findall(t["en"])) != sorted(PLACEHOLDER.findall(t["ms"])):
                found.append(f"{key}: placeholders differ: EN {PLACEHOLDER.findall(t['en'])}, "
                             f"BM {PLACEHOLDER.findall(t['ms'])}")
        return found

    def get(self, lang: str, key: str, **values) -> str:
        if key not in self.text:
            raise SiteError(f"no text for key {key!r}")
        return self.text[key][lang].format(**values)


def clean_text(s: str | None, limit: int = MAX_TEXT) -> str:
    """Third-party text (shop names, addresses): no control or direction characters, capped."""
    if not s:
        return ""
    s = " ".join(CONTROL.sub(" ", s).split())
    return s if len(s) <= limit else s[: limit - 1].rstrip() + "…"


def slugify(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
    return s[:60].rstrip("-") or "item"


# Title Case for names on pages (Aiman, 2026-12-14). Official names stay as published wherever
# they're quoted as official (the "Official name (BM)" line, Copy for AI, the CSV).
KEEP_UPPER = {"F&N", "M&S", "NGP", "SST", "SMA", "TKC", "TQR", "TWR", "HL", "QBB", "UHT"}
UNITS = {"g", "gm", "kg", "mg", "ml", "l", "liter", "litre"}
SMALL = {"en": {"a", "an", "and", "or", "of", "per", "to", "in", "on", "at", "for", "with", "the", "by", "from"},
         "ms": {"dan", "atau", "di", "ke", "dari", "untuk", "yang", "per", "hingga", "dengan", "bagi", "in"}}
WORD = re.compile(r"[A-Za-z][A-Za-z&]*")


def title_case(name: str | None, lang: str) -> str:
    """Capitalise each word, and change nothing but capitals. Short forms (NGP, F&N) and single
    letters (Gred A, Saiz M) stay upper case; units after a number (65.0 gm, 1kg), the letter after
    an apostrophe (Lady's, 10's) and small joining words (dan, and) stay lower case. English names
    keep their own inner capitals (GheeBlend); BM names arrive in capitals, so the rest of each
    word is lowered."""
    if not name:
        return name or ""

    def fix(m: re.Match) -> str:
        w, start = m.group(0), m.start()
        before = name[:start].rstrip(" ")
        prev = name[start - 1] if start else ""
        if prev == "'" or (before[-1:].isdigit() and w.lower() in UNITS):
            return w.lower()
        if w.upper() in KEEP_UPPER or len(w) == 1:
            return w.upper()
        if before and before[-1] not in "(-/" and w.lower() in SMALL[lang]:
            return w.lower()
        return w[0].upper() + (w[1:] if lang == "en" else w[1:].lower())

    return WORD.sub(fix, name)


def script_json(obj) -> str:
    """JSON to put inside a <script type="application/json"> block. <, > and & are escaped, so text
    from the source (an item or area name) can never close the block and run as code."""
    return (json.dumps(obj, ensure_ascii=False)
            .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026"))


def csv_cell(v):
    """A CSV value. Text starting with = + - @ (or a tab or return) would run as a formula in a
    spreadsheet, so it gets a leading apostrophe and stays plain text. Numbers are left alone."""
    if v is None:
        return ""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v


# Security headers for every page (Cloudflare Pages reads _headers). The Content Security Policy lets
# the browser run only our own files plus the few inline scripts the build finds, each by its hash.
# The two cloudflareinsights.com hosts are Cloudflare Web Analytics (cookie-free page counts), which
# Cloudflare adds to pages itself once it is switched on in the dashboard.
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=(), interest-cohort=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Strict-Transport-Security": "max-age=31536000",
}
INLINE_SCRIPT = re.compile(r"<script(?![^>]*\bsrc=)([^>]*)>(.*?)</script>", re.S)


def inline_script_hashes(out: Path) -> list[str]:
    """CSP hashes of every inline script that runs (JSON data blocks don't run, so they need none)."""
    found = set()
    for page in out.rglob("*.html"):
        for attrs, body in INLINE_SCRIPT.findall(page.read_text()):
            if "application/json" in attrs:
                continue
            found.add("'sha256-" + base64.b64encode(hashlib.sha256(body.encode()).digest()).decode() + "'")
    return sorted(found)


def headers_file(out: Path) -> str:
    csp = "; ".join([
        "default-src 'self'", "script-src 'self' static.cloudflareinsights.com " + " ".join(inline_script_hashes(out)),
        "style-src 'self'", "img-src 'self' data:", "font-src 'self'", "connect-src 'self' cloudflareinsights.com",
        "manifest-src 'self'", "worker-src 'self'", "object-src 'none'", "base-uri 'none'",
        "form-action 'none'", "frame-ancestors 'none'", "upgrade-insecure-requests"])
    lines = ["/*", f"  Content-Security-Policy: {csp}"] + [f"  {k}: {v}" for k, v in SECURITY_HEADERS.items()]
    return "\n".join(lines) + "\n"


def money(x: float | None) -> str:
    return "" if x is None else f"RM{x:,.2f}"


def pct(x: float | None) -> str:
    """A change as a percentage. Rounding to zero shows 0.0%, never -0.0% or +0.0%."""
    if x is None:
        return ""
    s = f"{x * 100:+.1f}%"
    return "0.0%" if s in ("+0.0%", "-0.0%") else s


def direction(x: float | None) -> str:
    """up, down or flat, judged on the rounded number so the words always match the digits."""
    s = pct(x)
    return "up" if s.startswith("+") else "down" if s.startswith("-") else "flat"


def fmt_date(d: date | str, lang: str) -> str:
    if isinstance(d, str):
        d = date.fromisoformat(d)
    return f"{d.day} {MONTHS[lang][d.month - 1]} {d.year}"


# ---------- data ----------

@dataclass
class Data:
    version: str
    latest: dict
    manifest: dict
    quality: dict
    verify: dict
    items: dict[int, dict]
    premises: dict[int, dict]
    prices: dict[tuple, dict]      # (item, level, state, district) -> row
    trends: dict[tuple, dict]      # (item, comparison, level, state, district) -> row
    rankings: dict[tuple, list]    # (item, level, state, district) -> rows by rank
    index: dict[tuple, dict]       # (comparison, level, state) -> row
    synonyms: dict[int, str] = field(default_factory=dict)
    shop_prices: list = field(default_factory=list)  # every shop's own price, state-level ranking rows
    by_type: dict = field(default_factory=dict)     # (item, level, state) -> rows by shop type (contract B7a)
    as_of: date = None
    folder: Path = None             # the published folder these numbers come from
    window: tuple = None
    by_item: dict[int, list] = field(default_factory=dict)

    def __post_init__(self):
        for r in self.prices.values():
            self.by_item.setdefault(r["item_code"], []).append(r)

    @property
    def priced_items(self) -> list[int]:
        return sorted(self.by_item)

    def states(self, item: int) -> list[str]:
        """States with a page for this item: those with a number. With fewer than 5 shops in the
        state, no district in it can have 5 either, so such a page would show nothing."""
        return sorted(r["state"] for r in self.by_item.get(item, [])
                      if r["level"] == "state" and r["confidence"] != "none")

    def districts(self, item: int, state: str) -> list[dict]:
        return sorted((r for r in self.by_item.get(item, []) if r["level"] == "district" and r["state"] == state),
                      key=lambda r: r["district"])

    def all_areas(self) -> dict[str, list[str]]:
        areas: dict[str, set] = {}
        for (_, level, state, district) in self.prices:
            if level == "district":
                areas.setdefault(state, set()).add(district)
        return {s: sorted(d) for s, d in sorted(areas.items())}


def _rows(con, sql: str) -> list[dict]:
    cur = con.execute(sql)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def load_synonyms(path: Path = ROOT / "glossary" / "items.csv") -> dict[int, str]:
    """Extra search words from the glossary (synonyms_bm, synonyms_en), if any."""
    out = {}
    if path.exists():
        with path.open(newline="") as f:
            for r in csv.DictReader(f):
                words = " ".join(x for x in (r.get("synonyms_bm"), r.get("synonyms_en")) if x)
                if words.strip():
                    out[int(r["item_code"])] = words.replace(";", " ").lower()
    return out


def load(publish: Path = PUBLISH, version: str | None = None) -> Data:
    latest_path = publish / "latest.json"
    if not latest_path.exists():
        raise SiteError(f"{latest_path} not found: publish first (uv run pricecatcher-publish)")
    latest = json.loads(latest_path.read_text())
    version = version or latest["version"]
    v = publish / "v" / version
    if not v.is_dir():
        raise SiteError(f"published folder {v} not found")

    def pq(name: str) -> str:
        return f"read_parquet('{(v / f'{name}.parquet').as_posix()}')"

    con = duckdb.connect()
    items = {r["item_code"]: r for r in _rows(con, f"SELECT * FROM {pq('items')}")}
    premises = {r["premise_code"]: r for r in _rows(con, f"SELECT * FROM {pq('premises')}")}
    prices = {(r["item_code"], r["level"], r["state"], r["district"]): r
              for r in _rows(con, f"SELECT * FROM {pq('item_prices')}")}
    trends = {(r["item_code"], r["comparison"], r["level"], r["state"], r["district"]): r
              for r in _rows(con, f"SELECT * FROM {pq('item_trends')}")}
    # The overall cheapest, plus the cheapest few of each shop type for the shop-type filter.
    # Rows are picked from the published ranking; their rank is the published rank.
    rankings: dict[tuple, list] = {}
    for r in _rows(con, f"""
            SELECT r.*, p.premise_type
            FROM {pq('shop_rankings')} r LEFT JOIN {pq('premises')} p USING (premise_code)
            QUALIFY r.rank <= {TOP_SHOPS}
                 OR row_number() OVER (PARTITION BY r.item_code, r.level, r.state, r.district, p.premise_type
                                       ORDER BY r.rank) <= {TOP_PER_TYPE}
            ORDER BY r.item_code, r.level, r.state, r.district, r.rank"""):
        rankings.setdefault((r["item_code"], r["level"], r["state"], r["district"]), []).append(r)
    index = {(r["comparison"], r["level"], r["state"]): r for r in _rows(con, f"SELECT * FROM {pq('price_index')}")}
    # Folders published before contract v1.3 have no shop-type table and no latest prices: the
    # site still builds from them (a rollback must work), just without those parts.
    by_type: dict[tuple, list] = {}
    if (v / "item_prices_by_type.parquet").exists():
        for r in _rows(con, f"SELECT * FROM {pq('item_prices_by_type')} ORDER BY item_code, level, state, shop_type"):
            by_type.setdefault((r["item_code"], r["level"], r["state"]), []).append(r)
    rank_cols = {c[0] for c in con.execute(f"DESCRIBE SELECT * FROM {pq('shop_rankings')}").fetchall()}
    latest_cols = ("latest_price, latest_date" if "latest_price" in rank_cols
                   else "NULL::DOUBLE AS latest_price, NULL::DATE AS latest_date")
    # Each shop's own 28-day price for each item: the shop_price of the published ranking. Every
    # ranked shop is ranked at state level, so the state rows hold all of them.
    shop_prices = _rows(con, f"""SELECT state, premise_code, item_code, shop_price, n_reports, {latest_cols}
                                 FROM {pq('shop_rankings')} WHERE level = 'state'""")
    con.close()
    if not prices:
        raise SiteError(f"{v} has no item prices")

    any_row = next(iter(prices.values()))
    return Data(
        version=version, latest=latest,
        manifest=json.loads((v / "manifest.json").read_text()),
        quality=json.loads((v / "quality.json").read_text()),
        verify=json.loads((v / "verify.json").read_text()),
        items=items, premises=premises, prices=prices, trends=trends, rankings=rankings, index=index,
        synonyms=load_synonyms(), shop_prices=shop_prices, by_type=by_type,
        as_of=any_row["as_of"], window=(any_row["window_start"], any_row["window_end"]), folder=v,
    )


# ---------- pages ----------

class Site:
    def __init__(self, data: Data, strings: Strings, config: dict, everyday: EverydayInputs):
        self.d, self.s, self.cfg = data, strings, config
        self.base_url = config["site_url"].rstrip("/")
        self.env = Environment(loader=FileSystemLoader(SITE_SRC / "templates"), autoescape=True,
                               undefined=StrictUndefined, trim_blocks=True, lstrip_blocks=True)
        self.env.filters.update(money=money, pct=pct)
        self.pages = 0
        self.everyday = self.pick_everyday(everyday)
        self.fixed = self.check_fixed(everyday)

    def pick_everyday(self, inp: EverydayInputs) -> list[dict]:
        items = {}
        for code in self.d.priced_items:
            r = self.d.prices.get((code, "national", None, None))
            if r and (self.d.items.get(code) or {}).get("known"):
                items[code] = {"n_shops": r["n_shops"], "confidence": r["confidence"], "states": len(self.d.states(code))}
        return choose_everyday(items, inp, count=self.cfg.get("everyday_count", EVERYDAY_COUNT),
                               min_states=self.cfg.get("everyday_min_states", EVERYDAY_MIN_STATES))

    def check_fixed(self, inp: EverydayInputs) -> dict[int, float]:
        """Goods with a price fixed by KPDN, for their own box. A median price that no longer matches
        the listed one may mean the control changed: say so, don't block."""
        for code, listed in inp.controlled.items():
            r = self.d.prices.get((code, "national", None, None))
            if r and r["median_price"] is not None and abs(r["median_price"] - listed) > 0.005:
                print(f"WARNING: item {code} is listed as price-controlled at RM{listed:.2f} "
                      f"but its median price is RM{r['median_price']:.2f}: check KPDN and config/price_controlled.csv",
                      file=sys.stderr)
        return inp.controlled

    def fixed_items(self, lang: str) -> list[dict]:
        return [{"code": code, "name": self.item_name(code, lang),
                 "unit": (self.d.items.get(code) or {}).get("unit") or "", "price": money(price),
                 "url": self.item_path(code, lang) if code in self.d.by_item else ""}
                for code, price in self.fixed.items()]

    # names and paths
    def item_name(self, code: int, lang: str) -> str:
        it = self.d.items.get(code)
        if not it or not it.get("known"):
            return self.s.get(lang, "unknown_item", code=code)
        return title_case(it["item_en"], "en") if lang == "en" and it.get("item_en") else title_case(it["item_bm"], "ms")

    def item_path(self, code: int, lang: str, state: str | None = None) -> str:
        it = self.d.items.get(code) or {}
        name = it.get("item_en") if lang == "en" else it.get("item_bm")
        p = f"/{lang}/{ITEMS_PATH[lang]}/{code}-{slugify(name or 'item')}/"
        return p + (f"{slugify(state)}/" if state else "")

    def group_key(self, group: str | None) -> str:
        return f"group_{slugify(group).replace('-', '_')}" if group else "group_other"

    def group_name(self, group: str | None, lang: str) -> str:
        key = self.group_key(group)
        return self.s.get(lang, key) if key in self.s.text else (group or "").title()

    def shop(self, code: int, lang: str) -> dict:
        p = self.d.premises.get(code)
        if not p or not p.get("known"):
            return {"name": self.s.get(lang, "unknown_shop", code=code), "type": "", "type_key": "",
                    "district": "", "code": code, "state_slug": ""}
        kind = p["premise_type_en"] if lang == "en" and p.get("premise_type_en") else p["premise_type"]
        return {"name": clean_text(p["premise"]), "type": title_case(clean_text(kind), lang), "code": code,
                "state_slug": slugify(p["state"] or ""),
                "type_key": slugify(p["premise_type"] or ""), "district": clean_text(p["district"])}

    # building blocks
    def number(self, row: dict | None, lang: str) -> dict:
        """What to show for one item in one area: a number, a labelled number, or no number."""
        t = functools.partial(self.s.get, lang)
        if row is None:
            return {"show": False, "message": t("not_enough_data_state", state=t("malaysia")), "n_shops": 0,
                    "median_value": None, "confidence": "none"}
        n = row["n_shops"]
        show = row["confidence"] != "none" and row["median_price"] is not None
        out = {"show": show, "n_shops": n, "n_reports": row["n_reports"], "confidence": row["confidence"],
               "median": money(row["median_price"]), "median_value": row["median_price"],
               "low": money(row["p25"]), "high": money(row["p75"]),
               "shops_text": t("n_shops", n_shops=n), "reports_text": t("n_reports", n_reports=row["n_reports"])}
        if not show:
            out["message"] = (t("not_enough_data", n_shops=n, state=row["state"]) if row["level"] == "district"
                              else t("not_enough_data_state", state=row["state"] or t("malaysia")))
            return out
        out["range_text"] = t("range_half", low=out["low"], high=out["high"])
        out["basis"] = t("basis_low", n=n) if row["confidence"] == "low" else t("basis_normal", n=n)
        out["label"] = t("low_confidence") if row["confidence"] == "low" else t("confidence_normal")
        return out

    def trend_text(self, change: float | None, lang: str) -> str:
        """▲ Up 3.9% / ▼ Down 0.6% / No change: the sign is in the word, so the number has none."""
        d = direction(change)
        if d == "flat":
            return self.s.get(lang, "trend_flat")
        return self.s.get(lang, f"trend_{d}", pct=pct(change).lstrip("+-"))

    def trend_lines(self, code: int, level: str, state, district, lang: str) -> list[dict]:
        out = []
        for comp in COMPARISONS:
            r = self.d.trends.get((code, comp, level, state, district))
            label = self.s.get(lang, f"vs_{comp}_short")
            if r is None or r["confidence"] == "none" or r["change"] is None:
                out.append({"comparison": label, "show": False})
                continue
            text = self.trend_text(r["change"], lang)
            arrow = text[0] if text[:1] in ("▲", "▼") else ""
            out.append({"comparison": label, "show": True, "change": pct(r["change"]),
                        "direction": direction(r["change"]), "text": text,
                        "arrow": arrow, "words": text[1:].strip() if arrow else text,
                        "matched": self.s.get(lang, "trend_matched", n=r["n_matched_shops"]),
                        "low": r["confidence"] == "low"})
        return out

    def ranking(self, code: int, level: str, state, district, lang: str) -> dict:
        rows = self.d.rankings.get((code, level, state, district), [])
        shops = [{"rank": r["rank"], "price": money(r["shop_price"]), "reports": r["n_reports"],
                  "latest": self.s.get(lang, "latest_on", price=money(r["latest_price"]),
                                       date=fmt_day(r["latest_date"], lang)) if latest_differs(r) else "",
                  "top": r["rank"] <= TOP_SHOPS, **self.shop(r["premise_code"], lang)} for r in rows]
        n = rows[0]["n_ranked"] if rows else 0
        shown = sum(1 for s in shops if s["top"])
        types = {}
        for r, s in zip(rows, shops):
            if r.get("premise_type") and s["type_key"]:
                types.setdefault(s["type_key"], s["type"])
        return {"shops": shops, "n_ranked": n, "types": sorted(types.items(), key=lambda kv: kv[1]),
                "note": self.s.get(lang, "of_n_ranked", shown=shown, n=n) if n > shown else ""}

    def strip(self, code: int, level: str, state, district, lang: str) -> list[dict]:
        """One line comparing the area with the areas around it: district · state · Malaysia."""
        areas = []
        if level == "district":
            areas.append(("district", state, district, district))
        if level in ("district", "state"):
            areas.append(("state", state, None, state))
            areas.append(("national", None, None, self.s.get(lang, "malaysia")))
        out = []
        for lv, st, di, name in areas:
            n = self.number(self.d.prices.get((code, lv, st, di)), lang)
            out.append({"name": name, "price": n["median"] if n["show"] else "–", "current": lv == level})
        return out

    def share(self, code: int, block: dict, area: str, url: str, lang: str) -> dict | None:
        n = block["number"]
        if not n["show"]:
            return None
        t = functools.partial(self.s.get, lang)
        top = next((s for s in block["ranking"]["shops"] if s["top"]), None)
        text = t("share_text", item=self.item_name(code, lang), area=area, price=n["median"],
                 date=fmt_date(self.d.as_of, lang))
        if top:
            text += " " + t("share_cheapest", shop=top["name"], price=top["price"])
        full = f"{self.base_url}{url}"
        return {"text": text, "url": full, "whatsapp": "https://wa.me/?text=" + quote(f"{text} {full}")}

    def type_name(self, bm: str, lang: str) -> str:
        if lang == "en":
            bm = next((p["premise_type_en"] for p in self.d.premises.values()
                       if p.get("premise_type") == bm and p.get("premise_type_en")), bm)
        return title_case(clean_text(bm), lang)

    def types(self, code: int, level: str, state, lang: str) -> list[dict]:
        """Prices by shop type (contract B7a): cheapest first; types without a number last."""
        out = []
        for r in self.d.by_type.get((code, level, state), []):
            show = r["confidence"] != "none" and r["median_price"] is not None
            out.append({"name": self.type_name(r["shop_type"], lang), "n_shops": r["n_shops"], "show": show,
                        "price": money(r["median_price"]) if show else "", "low": r["confidence"] == "low",
                        "value": r["median_price"] if show else None})
        if sum(1 for x in out if x["show"]) < 2:
            return []  # nothing to compare
        return sorted(out, key=lambda x: (not x["show"], x["value"] or 0, x["name"]))

    def area_block(self, code: int, level: str, state, district, lang: str, page_path: str) -> dict:
        row = self.d.prices.get((code, level, state, district))
        name = district or state or self.s.get(lang, "malaysia")
        anchor = slugify(district) if district else ""
        b = {"number": self.number(row, lang), "trends": self.trend_lines(code, level, state, district, lang),
             "ranking": self.ranking(code, level, state, district, lang), "level": level,
             "name": name, "anchor": anchor, "strip": self.strip(code, level, state, district, lang),
             "types": self.types(code, level, state, lang) if level in ("national", "state") else []}
        area = f"{district}, {state}" if district else name
        b["share"] = self.share(code, b, area, page_path + (f"#{anchor}" if anchor else ""), lang)
        return b

    def ai_text(self, lang: str, code: int, area: str, blocks: list[dict], url: str) -> str:
        """The plain text behind "Copy for AI": everything an assistant needs to quote it fairly.
        Uses the precise words (median price; confidence), the same as the pages since 2026-12-17."""
        t = functools.partial(self.s.get, lang)
        it = self.d.items.get(code) or {}
        lines = [t("ai_header"),
                 f"{self.item_name(code, lang)} ({it.get('item_bm') or ''}), {it.get('unit') or ''}",
                 f"{t('area')}: {area}",
                 f"{t('data_as_of', date=fmt_date(self.d.as_of, lang))}; "
                 f"{t('window', start=fmt_date(self.d.window[0], lang), end=fmt_date(self.d.window[1], lang))}",
                 ""]
        for b in blocks:
            n = b["number"]
            head = f"[{b['name']}] "
            if n["show"]:
                lines.append(f"{head}{t('median_price')}: {n['median']} ({n['shops_text']}, {n['reports_text']}); "
                             f"{n['label']}; {t('p25_p75', low=n['low'], high=n['high'])}")
            else:
                lines.append(f"{head}{n['message']}")
            for tr in b["trends"]:
                if tr["show"]:
                    lines.append(f"    {tr['change']} {tr['comparison']} ({tr['matched']}"
                                 f"{'; ' + t('low_confidence') if tr['low'] else ''})")
            if b.get("types"):
                lines.append(f"    {t('types_title')}: " + "; ".join(
                    f"{x['name']} {x['price']} ({t('n_shops', n_shops=x['n_shops'])}"
                    f"{', ' + t('low_confidence') if x['low'] else ''})" if x["show"]
                    else f"{x['name']}: {t('n_shops', n_shops=x['n_shops'])}, {t('no_number_here')}"
                    for x in b["types"]))
            for s in [s for s in b["ranking"]["shops"] if s["top"]][:5]:
                lines.append(f"    {s['rank']}. {s['name']} ({s['type']}, {s['district']}): {s['price']}, "
                             f"{t('n_reports', n_reports=s['reports'])}" + (f"; {s['latest']}" if s["latest"] else ""))
        lines += ["", t("survey_prices"), t("source_credit"), t("not_affiliated"),
                  f"URL: {self.base_url}{url}", t("ai_quote_rule")]
        return "\n".join(lines)

    # writing
    @functools.cached_property
    def assets(self) -> dict[str, str]:
        """Addresses of the page's CSS and script with a fingerprint of their contents (?v=...).
        A changed file gets a new address, so no browser keeps running an old copy."""
        return {name: f"/static/{name}?v={hashlib.sha256((SITE_SRC / 'static' / name).read_bytes()).hexdigest()[:10]}"
                for name in ("site.css", "site.js", "islands.js")}

    def common(self, lang: str, path: str, other_path: str, title: str) -> dict:
        t = functools.partial(self.s.get, lang)
        return {"lang": lang, "other_lang": "ms" if lang == "en" else "en", "t": t, "title": title,
                "path": path, "other_path": other_path, "base_url": self.base_url,
                "as_of": fmt_date(self.d.as_of, lang), "repo_url": self.cfg["repo_url"],
                "window": t("window", start=fmt_date(self.d.window[0], lang), end=fmt_date(self.d.window[1], lang)),
                "html_lang": "ms" if lang == "ms" else "en", "pinned": self.d.latest.get("pinned", False),
                "i18n": script_json({k: self.s.get(lang, k) if "{" not in self.s.text[k][lang]
                                     else self.s.text[k][lang] for k in JS_KEYS} | {"months": MONTHS[lang]}),
                "items_root": f"/{lang}/{ITEMS_PATH[lang]}/",
                "my_shops_url": f"/{lang}/{MY_SHOPS_PATH[lang]}/", "assets": self.assets}

    def write(self, out: Path, path: str, template: str, ctx: dict) -> None:
        target = out / path.lstrip("/") / "index.html" if path.endswith("/") else out / path.lstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(self.env.get_template(template).render(**ctx))
        self.pages += 1

    def build(self, out: Path) -> dict:
        items = self.d.priced_items
        sitemap = []
        for lang in LANGS:
            other = "ms" if lang == "en" else "en"
            t = functools.partial(self.s.get, lang)
            self.home(out, lang, other, items)
            sitemap.append(f"/{lang}/")
            for code in items:
                p, op = self.item_path(code, lang), self.item_path(code, other)
                self.item_page(out, lang, other, code, p, op)
                sitemap.append(p)
                for state in self.d.states(code):
                    sp, osp = self.item_path(code, lang, state), self.item_path(code, other, state)
                    self.state_page(out, lang, code, state, sp, osp)
                    sitemap.append(sp)
            ms_path, ms_other = f"/{lang}/{MY_SHOPS_PATH[lang]}/", f"/{other}/{MY_SHOPS_PATH[other]}/"
            ctx = self.common(lang, ms_path, ms_other, t("my_shops_title"))
            group_order = [k for k in self.s.text if k.startswith("group_") and k != "group_count"]
            # per item: [name, unit, page, group name, group's place in the home page order]
            ctx.update(items_json=script_json(
                {str(c): [self.item_name(c, lang), (self.d.items.get(c) or {}).get("unit") or "", self.item_path(c, lang),
                          self.group_name((self.d.items.get(c) or {}).get("item_group"), lang),
                          group_order.index(k) if (k := self.group_key((self.d.items.get(c) or {}).get("item_group")))
                          in group_order else len(group_order)]
                 for c in items}),
                areas_json=script_json([{"name": st, "slug": slugify(st)} for st in self.d.all_areas()]))
            self.write(out, ms_path, "myshops.html", ctx)
            for name, template, title in (("methods", "methods.html", t("methods_title")),
                                          ("status", "status.html", t("status_title"))):
                ctx = self.common(lang, f"/{lang}/{name}/", f"/{other}/{name}/", title)
                ctx.update(self.status_ctx(lang) if name == "status" else {})
                self.write(out, f"/{lang}/{name}/", template, ctx)
                sitemap.append(f"/{lang}/{name}/")
        self.write(out, "/404.html", "404.html", self.common("en", "/404.html", "/404.html", "Page not found"))
        self.write(out, "/index.html", "root.html", {"base_url": self.base_url})
        self.csvs(out, items)
        self.area_files(out, items)
        self.shop_files(out)
        shutil.copytree(SITE_SRC / "static", out / "static")
        shutil.copy(SITE_SRC / "static" / "sw.js", out / "sw.js")  # a service worker must sit at the root
        (out / "manifest.webmanifest").write_text(json.dumps({
            "name": self.s.get("en", "site_name"), "short_name": self.cfg.get("short_name", "Prices"),
            "start_url": "/", "display": "standalone", "background_color": "#ffffff", "theme_color": "#ffffff",
            "icons": [{"src": "/static/icon-192.png", "sizes": "192x192", "type": "image/png"},
                      {"src": "/static/icon-512.png", "sizes": "512x512", "type": "image/png"}]}, indent=2))
        # While the site is on a test address, keep search engines out (config "search_engines": false),
        # so the test address doesn't end up in search results instead of the real domain later.
        allow = "Allow: /" if self.cfg.get("search_engines", True) else "Disallow: /"
        (out / "robots.txt").write_text(f"User-agent: *\n{allow}\nSitemap: {self.base_url}/sitemap.xml\n")
        (out / "sitemap.xml").write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            + "".join(f"<url><loc>{self.base_url}{p}</loc></url>\n" for p in sitemap) + "</urlset>\n")
        mcp_data.export(self, out / "mcp")  # the remote MCP's data (Phase 7), the same numbers as the pages
        (out / "_headers").write_text(headers_file(out))  # after every page is written: it hashes their scripts
        info = {"version": self.d.version, "data_as_of": str(self.d.as_of), "pages": self.pages,
                "items": len(items), "files": sum(1 for f in out.rglob("*") if f.is_file())}
        (out / "build.json").write_text(json.dumps(info, indent=2) + "\n")
        return info

    def home_item(self, code: int, lang: str) -> dict:
        it = self.d.items.get(code) or {}
        n = self.number(self.d.prices.get((code, "national", None, None)), lang)
        tr = self.d.trends.get((code, "prev_28d", "national", None, None))
        ok = tr is not None and tr["confidence"] != "none" and tr["change"] is not None
        trend = self.trend_text(tr["change"], lang) if ok else ""
        return {"code": code, "name": self.item_name(code, lang), "unit": it.get("unit") or "",
                "url": self.item_path(code, lang), "number": n, "group": self.group_key(it.get("item_group")),
                "change": tr["change"] if ok else None, "trend": trend,
                "arrow": trend[0] if trend[:1] in ("▲", "▼") else "",
                "words": trend[1:].strip() if trend[:1] in ("▲", "▼") else trend,
                "direction": direction(tr["change"]) if ok else "",
                "states": ",".join(slugify(s) for s in self.d.states(code)),
                "search": " ".join(x for x in (it.get("item_en"), it.get("item_bm"), self.d.synonyms.get(code),
                                               str(code)) if x).lower()}

    def moving(self, entries: list[dict]) -> dict:
        """Biggest rises and falls among items whose trend has normal confidence."""
        ok = [e for e in entries if e["change"] is not None and e["direction"] != "flat"]
        up = sorted((e for e in ok if e["direction"] == "up"), key=lambda e: -e["change"])[:MOVING]
        down = sorted((e for e in ok if e["direction"] == "down"), key=lambda e: e["change"])[:MOVING]
        return {"up": up, "down": down}

    def home(self, out: Path, lang: str, other: str, items: list[int]) -> None:
        t = functools.partial(self.s.get, lang)
        # Items missing from the source's lookup have no name a shopper could use: their pages stay
        # (linked from search engines and the CSV), but they aren't listed on the home page.
        all_items = [self.home_item(c, lang) for c in items if (self.d.items.get(c) or {}).get("known")]
        by_code = {e["code"]: e for e in all_items}
        order = [k for k in self.s.text if k.startswith("group_")]
        counts: dict[str, int] = {}
        for e in all_items:
            counts[e["group"]] = counts.get(e["group"], 0) + 1
        groups = [{"key": k, "name": t(k) if k in self.s.text else k, "count": counts[k]}
                  for k in sorted(counts, key=lambda k: order.index(k) if k in order else 99)]
        rank = {g["key"]: i for i, g in enumerate(groups)}
        all_items.sort(key=lambda e: (rank[e["group"]], e["name"].lower()))
        popular = [by_code[e["code"]] for e in self.everyday if e["code"] in by_code]
        normal = []
        for e in all_items:
            tr = self.d.trends.get((e["code"], "prev_28d", "national", None, None))
            if tr and tr["confidence"] == "normal":
                normal.append(e)
        level = []
        for st in [None] + sorted({k[2] for k in self.d.index if k[2]}):
            row = {"area": st or t("malaysia"), "national": st is None}
            for comp in COMPARISONS:
                r = self.d.index.get((comp, "national" if st is None else "state", st))
                row[comp] = {"change": pct(r["change"]) if r and r["change"] is not None else "",
                             "n_items": r["n_items"] if r else 0}
            level.append(row)
        areas = [{"name": s, "slug": slugify(s), "districts": [{"name": d, "slug": slugify(d)} for d in ds]}
                 for s, ds in self.d.all_areas().items()]
        ctx = self.common(lang, f"/{lang}/", f"/{other}/", t("site_name"))
        ctx.update(groups=groups, items=all_items, popular=popular, fixed=self.fixed_items(lang),
                   moving=self.moving(normal), level=level,
                   min_items=50, areas_json=script_json(areas))
        self.write(out, f"/{lang}/", "home.html", ctx)

    def item_page(self, out: Path, lang: str, other: str, code: int, path: str, other_path: str) -> None:
        t = functools.partial(self.s.get, lang)
        nat = self.area_block(code, "national", None, None, lang, path)
        states = []
        for r in sorted((r for r in self.d.by_item[code] if r["level"] == "state"), key=lambda r: r["state"]):
            st = r["state"]
            tr = {c: self.d.trends.get((code, c, "state", st, None)) for c in COMPARISONS}
            states.append({"name": st, "slug": slugify(st),
                           "url": self.item_path(code, lang, st) if r["confidence"] != "none" else "",
                           "number": self.number(r, lang),
                           **{c: pct(tr[c]["change"]) if tr[c] and tr[c]["confidence"] != "none" else ""
                              for c in COMPARISONS}})
        area = t("malaysia")
        ctx = self.common(lang, path, other_path, t("item_page_title", item=self.item_name(code, lang), area=area))
        ctx.update(item=self.item_ctx(code, lang), area=area, main=nat, rows=states, rows_title=t("by_state"),
                   districts=[], state=None, state_slug="", csv=f"/data/items/{code}.csv",
                   ai=self.ai_text(lang, code, area, [nat], path))
        self.write(out, path, "item.html", ctx)

    def state_page(self, out: Path, lang: str, code: int, state: str, path: str, other_path: str) -> None:
        t = functools.partial(self.s.get, lang)
        main = self.area_block(code, "state", state, None, lang, path)
        districts = [self.area_block(code, "district", state, r["district"], lang, path)
                     for r in self.d.districts(code, state)]
        rows = []
        for b in districts:
            tr = {c: self.d.trends.get((code, c, "district", state, b["name"])) for c in COMPARISONS}
            rows.append({"name": b["name"], "slug": b["anchor"], "url": f"#{b['anchor']}", "number": b["number"],
                         **{c: pct(tr[c]["change"]) if tr[c] and tr[c]["confidence"] != "none" else ""
                            for c in COMPARISONS}})
        ctx = self.common(lang, path, other_path,
                          t("item_page_title", item=self.item_name(code, lang), area=state))
        ctx.update(item=self.item_ctx(code, lang), area=state, main=main, rows=rows,
                   rows_title=t("other_districts", state=state), districts=districts, state=state,
                   state_slug=slugify(state), national_url=self.item_path(code, lang), csv=f"/data/items/{code}.csv",
                   ai=self.ai_text(lang, code, state, [main] + [d for d in districts if d["number"]["show"]], path))
        self.write(out, path, "item.html", ctx)

    def item_ctx(self, code: int, lang: str) -> dict:
        it = self.d.items.get(code) or {}
        return {"code": code, "name": self.item_name(code, lang), "bm": it.get("item_bm") or "",
                "unit": it.get("unit") or "", "group": self.group_name(it.get("item_group"), lang),
                "en_reviewed": bool(it.get("en_reviewed")),
                "states": ",".join(slugify(s) for s in self.d.states(code)),
                "national_url": self.item_path(code, lang)}

    def status_ctx(self, lang: str) -> dict:
        """The public Status page: freshness, one line on our checks, and a few counts in plain words.
        Internal check names and details stay in data/quality/ (and `pricecatcher-publish --status`)."""
        checks = {c["name"]: c for c in self.d.quality.get("checks", [])}

        def count(name: str) -> int:
            return int((checks.get(name) or {}).get("count") or 0)

        stale = (checks.get("source_stale") or {}).get("samples") or [{}]
        days_old = int(stale[0].get("days_old") or 0)  # how far the source lagged the run date
        blocked = self.d.quality.get("blocked") or any(
            c.get("kind") == "block" and c.get("status", "").lower() == "fail" for c in checks.values())
        notes = [("status_n_gaps", count("missing_state_days")), ("status_n_holiday", count("holiday_gaps")),
                 ("status_n_slips", count("decimal_slips")), ("status_n_low", count("suspicious_low_prices")),
                 ("status_n_held", len(self.d.quality.get("held_items") or []))]
        return {"updated": self.updated_myt(lang), "stale_days": days_old if days_old >= 2 else None,
                "checks_ok": bool(self.d.verify.get("ok")) and not blocked, "notes": notes}

    def updated_myt(self, lang: str) -> str:
        at = self.d.latest.get("pointed_at")
        if not at:
            return ""
        t = datetime.fromisoformat(at.replace("Z", "+00:00")).astimezone(timezone(timedelta(hours=8)))
        return self.s.get(lang, "status_updated_at", date=fmt_date(t.date(), lang), time=t.strftime("%H:%M"))

    def area_files(self, out: Path, items: list[int]) -> None:
        """Per state, every item's number in the state and in each district, for the page script:
        [median or null, confidence, shops, change vs previous 28 days or null, trend confidence]."""
        folder = out / "data" / "areas"
        folder.mkdir(parents=True, exist_ok=True)

        def cell(r: dict) -> list:
            tr = self.d.trends.get((r["item_code"], "prev_28d", r["level"], r["state"], r["district"]))
            show = r["confidence"] != "none" and r["median_price"] is not None
            tshow = tr is not None and tr["confidence"] != "none" and tr["change"] is not None
            return [r["median_price"] if show else None, r["confidence"], r["n_shops"],
                    tr["change"] if tshow else None, tr["confidence"] if tshow else None]

        for state, districts in self.d.all_areas().items():
            data = {"state": state, "slug": slugify(state), "as_of": str(self.d.as_of),
                    "districts": [{"name": d, "slug": slugify(d)} for d in districts], "items": {}}
            for code in items:
                rows = [r for r in self.d.by_item[code] if r["state"] == state]
                srow = next((r for r in rows if r["level"] == "state"), None)
                if srow is None:
                    continue
                data["items"][str(code)] = {"s": cell(srow), "page": srow["confidence"] != "none",
                                            "d": {r["district"]: cell(r) for r in rows if r["level"] == "district"}}
            (folder / f"{slugify(state)}.json").write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")))

    def shop_files(self, out: Path) -> None:
        """Per state, every ranked shop and its own 28-day price for each item, for "My shops":
        {code: {n: name, tb/te: shop type BM/EN, d: district, i: {item: [price, reports, latest, latest date]}}}
        (latest and its date only when they differ from the 28-day price, else null).
        Copied from the published ranking; shops with too few reports aren't in it."""
        folder = out / "data" / "shops"
        folder.mkdir(parents=True, exist_ok=True)
        by_state: dict[str, dict] = {}
        for r in self.d.shop_prices:
            p = self.d.premises.get(r["premise_code"]) or {}
            shops = by_state.setdefault(r["state"], {})
            shop = shops.setdefault(str(r["premise_code"]), {
                "n": clean_text(p.get("premise")) or f"#{r['premise_code']}",
                "tb": title_case(clean_text(p.get("premise_type")), "ms"),
                "te": title_case(clean_text(p.get("premise_type_en") or p.get("premise_type")), "en"),
                "d": clean_text(p.get("district")), "i": {}})
            diff = latest_differs(r)
            shop["i"][str(r["item_code"])] = [r["shop_price"], r["n_reports"],
                                              r["latest_price"] if diff else None,
                                              str(r["latest_date"]) if diff else None]
        for state, shops in by_state.items():
            (folder / f"{slugify(state)}.json").write_text(json.dumps(
                {"state": state, "slug": slugify(state), "as_of": str(self.d.as_of), "shops": shops},
                ensure_ascii=False, separators=(",", ":")))

    def csvs(self, out: Path, items: list[int]) -> None:
        """One CSV per item with every area: the same numbers as the pages, unrounded."""
        folder = out / "data" / "items"
        folder.mkdir(parents=True, exist_ok=True)
        cols = ["as_of", "window_start", "window_end", "level", "state", "district", "item_code", "item_bm",
                "item_en", "unit", "n_shops", "n_reports", "median_price", "p25", "p75", "confidence"]
        for c in COMPARISONS:
            cols += [f"change_{c}", f"matched_shops_{c}", f"confidence_{c}"]
        order = {"national": 0, "state": 1, "district": 2}
        for code in items:
            it = self.d.items.get(code) or {}
            with (folder / f"{code}.csv").open("w", newline="") as f:
                w = csv.writer(f, lineterminator="\n")
                w.writerow(["# " + self.s.get("en", "source_credit") + ". " + self.s.get("en", "survey_prices")])
                w.writerow(cols)
                for r in sorted(self.d.by_item[code],
                                key=lambda r: (order[r["level"]], r["state"] or "", r["district"] or "")):
                    row = [r["as_of"], r["window_start"], r["window_end"], r["level"], r["state"], r["district"],
                           code, it.get("item_bm"), it.get("item_en"), it.get("unit"), r["n_shops"], r["n_reports"],
                           r["median_price"], r["p25"], r["p75"], r["confidence"]]
                    for c in COMPARISONS:
                        tr = self.d.trends.get((code, c, r["level"], r["state"], r["district"]))
                        row += [tr["change"], tr["n_matched_shops"], tr["confidence"]] if tr else [None, None, None]
                    w.writerow([csv_cell(v) for v in row])
            rows = [r for k, rs in self.d.by_type.items() if k[0] == code for r in rs]
            if not rows:
                continue
            with (folder / f"{code}-shop-types.csv").open("w", newline="") as f:
                w = csv.writer(f, lineterminator="\n")
                w.writerow(["# " + self.s.get("en", "source_credit") + ". " + self.s.get("en", "survey_prices")])
                tcols = ["as_of", "window_start", "window_end", "level", "state", "shop_type", "item_code", "item_bm",
                         "item_en", "unit", "n_shops", "n_reports", "median_price", "p25", "p75", "confidence"]
                w.writerow(tcols)
                for r in sorted(rows, key=lambda r: (order[r["level"]], r["state"] or "", r["shop_type"])):
                    w.writerow([csv_cell(v) for v in
                                [r["as_of"], r["window_start"], r["window_end"], r["level"], r["state"], r["shop_type"],
                                 code, it.get("item_bm"), it.get("item_en"), it.get("unit"), r["n_shops"],
                                 r["n_reports"], r["median_price"], r["p25"], r["p75"], r["confidence"]]])


@dataclass
class EverydayInputs:
    """The three hand-checked files behind "Everyday items" (see config/README.md)."""
    weights: dict[str, float]     # CPI subclass -> share of household spending, % (DOSM, 2022)
    classes: dict[int, str]       # item code -> CPI subclass
    controlled: dict[int, float]  # item code -> its standing government price, RM (shown apart, not chosen)


def load_everyday(folder: Path = CONFIG_DIR) -> EverydayInputs:
    def rows(name):
        path = folder / name
        if not path.exists():
            raise SiteError(f"{path} is missing: it's needed to choose the home page's everyday items")
        with path.open(newline="") as f:
            return list(csv.DictReader(f))
    return EverydayInputs(
        weights={r["subclass"]: float(r["weight_pct"]) for r in rows("cpi_weights.csv")},
        classes={int(r["item_code"]): r["subclass"] for r in rows("item_cpi_class.csv")},
        controlled={int(r["item_code"]): float(r["price_rm"]) for r in rows("price_controlled.csv")})


def choose_everyday(items: dict[int, dict], inp: EverydayInputs, count: int = EVERYDAY_COUNT,
                    min_states: int = EVERYDAY_MIN_STATES, skip: set[str] = EVERYDAY_SKIP) -> list[dict]:
    """The home page's everyday items, from data. `items`: code -> its national numbers
    {"n_shops", "confidence", "states" (how many states have a number)}.

    1. An item can be chosen only if its national number has normal confidence, it has a number
       in at least `min_states` states, it is matched to a CPI subclass that isn't skipped, and its
       price isn't fixed by KPDN (those are shown apart).
    2. The subclasses households spend most on, one item each (the one sold in most shops),
       until there are `count`.
    Returned most-spent-on first: [{code, subclass, weight}]."""
    ok = {c: v for c, v in items.items()
          if v["confidence"] == "normal" and v["states"] >= min_states and c not in inp.controlled
          and inp.classes.get(c) in inp.weights and inp.classes.get(c) not in skip}
    best: dict[str, int] = {}  # subclass -> its chosen item
    for c in sorted(ok, key=lambda c: (-ok[c]["n_shops"], c)):
        best.setdefault(inp.classes[c], c)
    order = sorted(best, key=lambda sub: (-inp.weights[sub], -ok[best[sub]]["n_shops"], sub))[:count]
    return [{"code": best[sub], "subclass": sub, "weight": inp.weights[sub]} for sub in order]


def load_config() -> dict:
    return json.loads((SITE_SRC / "config.json").read_text())


def build(out: Path = OUT, publish: Path = PUBLISH, version: str | None = None,
          strings: Strings | None = None, config: dict | None = None, config_dir: Path = CONFIG_DIR) -> dict:
    strings = strings or Strings.load(ROOT / "glossary" / "terms.csv", SITE_SRC / "strings.csv")
    if problems := strings.problems():
        raise SiteError("interface text isn't ready:\n  " + "\n  ".join(problems))
    data = load(publish, version)
    site = Site(data, strings, config or load_config(), load_everyday(config_dir))
    tmp = out.with_name(out.name + ".building")
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    info = site.build(tmp)
    old = out.with_name(out.name + ".old")
    if out.exists():
        out.rename(old)
    tmp.rename(out)  # the finished site replaces the old one in one step
    if old.exists():
        shutil.rmtree(old)
    return info


class PreviewHandler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):  # the preview changes on every build: browsers must always ask for the newest copy
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()


def serve(folder: Path, port: int) -> None:
    handler = functools.partial(PreviewHandler, directory=str(folder))
    with http.server.ThreadingHTTPServer(("127.0.0.1", port), handler) as httpd:
        print(f"Preview: http://localhost:{port}/  (Ctrl+C to stop)")
        httpd.serve_forever()


def main() -> int:
    ap = argparse.ArgumentParser(description="Build the website from the live published folder.")
    ap.add_argument("--version", help="build from this published folder instead of latest")
    ap.add_argument("--serve", action="store_true", help="after building, preview on localhost")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args()
    try:
        info = build(version=args.version)
    except SiteError as e:
        print(f"SITE NOT BUILT: {e}", file=sys.stderr)
        return 1
    print(f"Built {info['pages']} pages ({info['files']} files) for data as of {info['data_as_of']} "
          f"(version {info['version']}) in {OUT}")
    if args.serve:
        serve(OUT, args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())

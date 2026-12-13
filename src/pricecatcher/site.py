"""Phase 6: build the public website (EN | BM) from the live published folder.

  uv run pricecatcher-site            # build data/site/ from data/publish/latest.json
  uv run pricecatcher-site --serve    # build, then preview at http://localhost:8000

What it reads: only the published folder that latest.json points to (Phase 5), plus the
interface text in site/strings.csv and glossary/terms.csv. It never reads raw or clean data,
and it calculates nothing new: every number on the site is a number from the published files.

Pages (each in /en/ and /ms/):
  home                      search, item groups, overall price level
  item, all of Malaysia     national number, trends, cheapest shops, a table of states
  item, one state           state number, trends, cheapest shops, and a section per district
  methods, status

Rules from PLAN.md Phase 6:
  - translated once, at build time: the build stops if a key lacks EN or BM text, or if a
    translation changed a {placeholder}.
  - round for display only; a change that rounds to zero shows as 0.0%, never -0.0%.
  - every page shows the data-as-of date, shop counts and confidence, a "Copy for AI" block,
    a link to the other language and a CSV download.
  - shop names and addresses are third-party text: control characters are stripped and the
    length is capped before they reach a page or the "Copy for AI" text.
"""

from __future__ import annotations

import argparse
import csv
import functools
import http.server
import json
import re
import shutil
import sys
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import duckdb
from jinja2 import Environment, FileSystemLoader, StrictUndefined

ROOT = Path(__file__).resolve().parents[2]
SITE_SRC = ROOT / "site"
PUBLISH = ROOT / "data" / "publish"
OUT = ROOT / "data" / "site"

LANGS = ("en", "ms")
TOP_SHOPS = 10
MAX_TEXT = 120  # longest shop name or address shown
MONTHS = {
    "en": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
    "ms": ["Jan", "Feb", "Mac", "Apr", "Mei", "Jun", "Jul", "Ogo", "Sep", "Okt", "Nov", "Dis"],
}
ITEMS_PATH = {"en": "items", "ms": "barangan"}
COMPARISONS = ("prev_28d", "year_ago")
PLACEHOLDER = re.compile(r"\{[a-z_]+\}")
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f​-‏‪-‮⁦-⁩]")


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


def money(x: float | None) -> str:
    return "" if x is None else f"RM{x:,.2f}"


def pct(x: float | None) -> str:
    """A change as a percentage. Rounding to zero shows 0.0%, never -0.0% or +0.0%."""
    if x is None:
        return ""
    s = f"{x * 100:+.1f}%"
    return "0.0%" if s in ("+0.0%", "-0.0%") else s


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
    as_of: date = None
    window: tuple = None

    @property
    def priced_items(self) -> list[int]:
        return sorted({k[0] for k in self.prices})

    def states(self, item: int) -> list[str]:
        """States with a page for this item: those with a number. With fewer than 5 shops in the
        state, no district in it can have 5 either, so such a page would show nothing."""
        return sorted(k[2] for k, r in self.prices.items()
                      if k[0] == item and k[1] == "state" and r["confidence"] != "none")

    def districts(self, item: int, state: str) -> list[dict]:
        rows = [r for k, r in self.prices.items() if k[0] == item and k[1] == "district" and k[2] == state]
        return sorted(rows, key=lambda r: r["district"])


def _rows(con, sql: str) -> list[dict]:
    cur = con.execute(sql)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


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
    rankings: dict[tuple, list] = {}
    for r in _rows(con, f"SELECT * FROM {pq('shop_rankings')} WHERE rank <= {TOP_SHOPS} "
                        "ORDER BY item_code, level, state, district, rank"):
        rankings.setdefault((r["item_code"], r["level"], r["state"], r["district"]), []).append(r)
    index = {(r["comparison"], r["level"], r["state"]): r for r in _rows(con, f"SELECT * FROM {pq('price_index')}")}
    con.close()

    any_row = next(iter(prices.values()))
    return Data(
        version=version, latest=latest,
        manifest=json.loads((v / "manifest.json").read_text()),
        quality=json.loads((v / "quality.json").read_text()),
        verify=json.loads((v / "verify.json").read_text()),
        items=items, premises=premises, prices=prices, trends=trends, rankings=rankings, index=index,
        as_of=any_row["as_of"], window=(any_row["window_start"], any_row["window_end"]),
    )


# ---------- pages ----------

class Site:
    def __init__(self, data: Data, strings: Strings, config: dict):
        self.d, self.s, self.cfg = data, strings, config
        self.base_url = config["site_url"].rstrip("/")
        self.env = Environment(loader=FileSystemLoader(SITE_SRC / "templates"), autoescape=True,
                               undefined=StrictUndefined, trim_blocks=True, lstrip_blocks=True)
        self.env.filters.update(money=money, pct=pct)
        self.pages = 0

    # names and paths
    def item_name(self, code: int, lang: str) -> str:
        it = self.d.items.get(code)
        if not it or not it.get("known"):
            return self.s.get(lang, "unknown_item", code=code)
        return it["item_en"] if lang == "en" and it.get("item_en") else it["item_bm"]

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
            return {"name": self.s.get(lang, "unknown_shop", code=code), "type": "", "district": ""}
        kind = p["premise_type_en"] if lang == "en" and p.get("premise_type_en") else p["premise_type"]
        return {"name": clean_text(p["premise"]), "type": clean_text(kind), "district": clean_text(p["district"])}

    # building blocks
    def number(self, row: dict | None, lang: str, fallback_area: str | None = None) -> dict:
        """What to show for one item in one area: a number, a labelled number, or no number."""
        t = functools.partial(self.s.get, lang)
        if row is None:
            return {"show": False, "message": t("not_enough_data_state", state=fallback_area or ""), "n_shops": 0}
        n = row["n_shops"]
        out = {"show": row["confidence"] != "none" and row["median_price"] is not None, "n_shops": n,
               "n_reports": row["n_reports"], "confidence": row["confidence"],
               "median": money(row["median_price"]), "low": money(row["p25"]), "high": money(row["p75"]),
               "shops_text": t("n_shops", n_shops=n), "reports_text": t("n_reports", n_reports=row["n_reports"])}
        if not out["show"]:
            out["message"] = (t("not_enough_data", n_shops=n, state=row["state"]) if row["level"] == "district"
                              else t("not_enough_data_state", state=row["state"] or t("malaysia")))
        elif row["confidence"] == "low":
            out["label"] = t("low_confidence")
        else:
            out["label"] = t("confidence_normal")
        return out

    def trend_lines(self, code: int, level: str, state, district, lang: str) -> list[dict]:
        out = []
        for comp in COMPARISONS:
            r = self.d.trends.get((code, comp, level, state, district))
            label = self.s.get(lang, f"vs_{comp}")
            if r is None or r["confidence"] == "none" or r["change"] is None:
                out.append({"comparison": label, "show": False, "change": ""})
                continue
            out.append({"comparison": label, "show": True, "change": pct(r["change"]),
                        "direction": "up" if pct(r["change"]).startswith("+") else
                                     "down" if pct(r["change"]).startswith("-") else "flat",
                        "matched": self.s.get(lang, "trend_matched", n=r["n_matched_shops"]),
                        "low": r["confidence"] == "low",
                        "before": f"{fmt_date(r['before_start'], lang)} – {fmt_date(r['before_end'], lang)}"})
        return out

    def ranking(self, code: int, level: str, state, district, lang: str) -> dict:
        rows = self.d.rankings.get((code, level, state, district), [])
        shops = [{"rank": r["rank"], "price": money(r["shop_price"]), "reports": r["n_reports"],
                  **self.shop(r["premise_code"], lang)} for r in rows]
        n = rows[0]["n_ranked"] if rows else 0
        return {"shops": shops, "n_ranked": n,
                "note": self.s.get(lang, "of_n_ranked", shown=len(shops), n=n) if n > len(shops) else ""}

    def area_block(self, code: int, level: str, state, district, lang: str) -> dict:
        row = self.d.prices.get((code, level, state, district))
        return {"number": self.number(row, lang), "trends": self.trend_lines(code, level, state, district, lang),
                "ranking": self.ranking(code, level, state, district, lang),
                "name": district or state or self.s.get(lang, "malaysia"),
                "anchor": slugify(district) if district else ""}

    def ai_text(self, lang: str, code: int, area: str, blocks: list[dict], url: str) -> str:
        """The plain text behind "Copy for AI": everything an assistant needs to quote it fairly."""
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
            for s in b["ranking"]["shops"][:5]:
                lines.append(f"    {s['rank']}. {s['name']} ({s['type']}, {s['district']}): {s['price']}, "
                             f"{t('n_reports', n_reports=s['reports'])}")
        lines += ["", t("survey_prices"), t("source_credit"), t("not_affiliated"),
                  f"URL: {self.base_url}{url}", t("ai_quote_rule")]
        return "\n".join(lines)

    # writing
    def common(self, lang: str, path: str, other_path: str, title: str) -> dict:
        t = functools.partial(self.s.get, lang)
        return {"lang": lang, "other_lang": "ms" if lang == "en" else "en", "t": t, "title": title,
                "path": path, "other_path": other_path, "base_url": self.base_url,
                "as_of": fmt_date(self.d.as_of, lang), "repo_url": self.cfg["repo_url"],
                "window": t("window", start=fmt_date(self.d.window[0], lang), end=fmt_date(self.d.window[1], lang)),
                "html_lang": "ms" if lang == "ms" else "en", "pinned": self.d.latest.get("pinned", False)}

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
            for name, template, title in (("methods", "methods.html", t("methods_title")),
                                          ("status", "status.html", t("status_title"))):
                ctx = self.common(lang, f"/{lang}/{name}/", f"/{other}/{name}/", title)
                ctx.update(self.status_ctx(lang) if name == "status" else {})
                self.write(out, f"/{lang}/{name}/", template, ctx)
                sitemap.append(f"/{lang}/{name}/")
        self.write(out, "/404.html", "404.html", self.common("en", "/404.html", "/404.html", "Page not found"))
        self.write(out, "/index.html", "root.html", {"base_url": self.base_url})
        self.csvs(out, items)
        shutil.copytree(SITE_SRC / "static", out / "static")
        (out / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {self.base_url}/sitemap.xml\n")
        (out / "sitemap.xml").write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            + "".join(f"<url><loc>{self.base_url}{p}</loc></url>\n" for p in sitemap) + "</urlset>\n")
        info = {"version": self.d.version, "data_as_of": str(self.d.as_of), "pages": self.pages,
                "items": len(items), "files": sum(1 for f in out.rglob("*") if f.is_file())}
        (out / "build.json").write_text(json.dumps(info, indent=2) + "\n")
        return info

    def home(self, out: Path, lang: str, other: str, items: list[int]) -> None:
        t = functools.partial(self.s.get, lang)
        groups: dict[str, list] = {}
        for code in items:
            it = self.d.items.get(code) or {}
            n = self.number(self.d.prices.get((code, "national", None, None)), lang)
            groups.setdefault(self.group_key(it.get("item_group")), []).append({
                "name": self.item_name(code, lang), "unit": it.get("unit") or "",
                "url": self.item_path(code, lang), "number": n,
                "search": f"{it.get('item_en') or ''} {it.get('item_bm') or ''} {code}".lower()})
        order = [k for k in self.s.text if k.startswith("group_")]
        group_list = [{"name": t(k) if k in self.s.text else k, "items": sorted(groups[k], key=lambda x: x["name"])}
                      for k in sorted(groups, key=lambda k: order.index(k) if k in order else 99)]
        level = []
        for st in [None] + sorted({k[2] for k in self.d.index if k[2]}):
            row = {"area": st or t("malaysia"), "national": st is None}
            for comp in COMPARISONS:
                r = self.d.index.get((comp, "national" if st is None else "state", st))
                row[comp] = {"change": pct(r["change"]) if r and r["change"] is not None else "",
                             "n_items": r["n_items"] if r else 0}
            level.append(row)
        ctx = self.common(lang, f"/{lang}/", f"/{other}/", t("site_name"))
        ctx.update(groups=group_list, level=level, min_items=50)
        self.write(out, f"/{lang}/", "home.html", ctx)

    def item_page(self, out: Path, lang: str, other: str, code: int, path: str, other_path: str) -> None:
        t = functools.partial(self.s.get, lang)
        it = self.d.items.get(code) or {}
        nat = self.area_block(code, "national", None, None, lang)
        states = []
        for st in sorted({k[2] for k in self.d.prices if k[0] == code and k[1] == "state"}):
            row = self.d.prices[(code, "state", st, None)]
            tr = {c: self.d.trends.get((code, c, "state", st, None)) for c in COMPARISONS}
            states.append({"name": st, "url": self.item_path(code, lang, st) if row["confidence"] != "none" else "",
                           "number": self.number(row, lang),
                           **{c: pct(tr[c]["change"]) if tr[c] and tr[c]["confidence"] != "none" else ""
                              for c in COMPARISONS}})
        area = t("malaysia")
        ctx = self.common(lang, path, other_path, t("item_page_title", item=self.item_name(code, lang), area=area))
        ctx.update(item=self.item_ctx(code, lang), area=area, main=nat, rows=states, rows_title=t("by_state"),
                   districts=[], state=None, csv=f"/data/items/{code}.csv",
                   ai=self.ai_text(lang, code, area, [nat], path))
        self.write(out, path, "item.html", ctx)

    def state_page(self, out: Path, lang: str, code: int, state: str, path: str, other_path: str) -> None:
        t = functools.partial(self.s.get, lang)
        main = self.area_block(code, "state", state, None, lang)
        districts = [self.area_block(code, "district", state, r["district"], lang)
                     for r in self.d.districts(code, state)]
        rows = []
        for b in districts:
            tr = {c: self.d.trends.get((code, c, "district", state, b["name"])) for c in COMPARISONS}
            rows.append({"name": b["name"], "url": f"#{b['anchor']}", "number": b["number"],
                         **{c: pct(tr[c]["change"]) if tr[c] and tr[c]["confidence"] != "none" else ""
                            for c in COMPARISONS}})
        ctx = self.common(lang, path, other_path,
                          t("item_page_title", item=self.item_name(code, lang), area=state))
        ctx.update(item=self.item_ctx(code, lang), area=state, main=main, rows=rows,
                   rows_title=t("by_district"), districts=districts, state=state,
                   national_url=self.item_path(code, lang), csv=f"/data/items/{code}.csv",
                   ai=self.ai_text(lang, code, state, [main] + [d for d in districts if d["number"]["show"]], path))
        self.write(out, path, "item.html", ctx)

    def item_ctx(self, code: int, lang: str) -> dict:
        it = self.d.items.get(code) or {}
        return {"code": code, "name": self.item_name(code, lang), "bm": it.get("item_bm") or "",
                "unit": it.get("unit") or "", "group": self.group_name(it.get("item_group"), lang),
                "en_reviewed": bool(it.get("en_reviewed"))}

    def status_ctx(self, lang: str) -> dict:
        # gates.py writes "pass", or FAIL / HOLD / WARN / INFO when a check isn't ok
        labels = {"pass": ("status_pass", "ok"), "warn": ("status_warn", "warn"), "hold": ("status_hold", "warn"),
                  "info": ("status_info", "warn"), "fail": ("status_fail", "bad")}
        checks = []
        for c in self.d.quality.get("checks", []):
            key, css = labels.get(c["status"].lower(), ("status_fail", "bad"))
            checks.append({"name": c["name"], "summary": c["summary"], "label": self.s.get(lang, key), "css": css})
        return {"checks": checks, "verify_ok": self.d.verify.get("ok", False),
                "published": self.d.latest.get("pointed_at", ""), "version": self.d.version,
                "git_commit": (self.d.manifest.get("git_commit") or "")[:7]}

    def csvs(self, out: Path, items: list[int]) -> None:
        """One CSV per item with every area: the same numbers as the pages, unrounded."""
        folder = out / "data" / "items"
        folder.mkdir(parents=True, exist_ok=True)
        cols = ["as_of", "window_start", "window_end", "level", "state", "district", "item_code", "item_bm",
                "item_en", "unit", "n_shops", "n_reports", "median_price", "p25", "p75", "confidence"]
        for c in COMPARISONS:
            cols += [f"change_{c}", f"matched_shops_{c}", f"confidence_{c}"]
        order = {"national": 0, "state": 1, "district": 2}
        by_item: dict[int, list] = {}
        for k, r in self.d.prices.items():
            by_item.setdefault(k[0], []).append(r)
        for code in items:
            it = self.d.items.get(code) or {}
            with (folder / f"{code}.csv").open("w", newline="") as f:
                w = csv.writer(f, lineterminator="\n")
                w.writerow(["# " + self.s.get("en", "source_credit") + ". " + self.s.get("en", "survey_prices")])
                w.writerow(cols)
                for r in sorted(by_item[code], key=lambda r: (order[r["level"]], r["state"] or "", r["district"] or "")):
                    row = [r["as_of"], r["window_start"], r["window_end"], r["level"], r["state"], r["district"],
                           code, it.get("item_bm"), it.get("item_en"), it.get("unit"), r["n_shops"], r["n_reports"],
                           r["median_price"], r["p25"], r["p75"], r["confidence"]]
                    for c in COMPARISONS:
                        tr = self.d.trends.get((code, c, r["level"], r["state"], r["district"]))
                        row += [tr["change"], tr["n_matched_shops"], tr["confidence"]] if tr else [None, None, None]
                    w.writerow(["" if v is None else v for v in row])


def load_config() -> dict:
    return json.loads((SITE_SRC / "config.json").read_text())


def build(out: Path = OUT, publish: Path = PUBLISH, version: str | None = None,
          strings: Strings | None = None, config: dict | None = None) -> dict:
    strings = strings or Strings.load(ROOT / "glossary" / "terms.csv", SITE_SRC / "strings.csv")
    if problems := strings.problems():
        raise SiteError("interface text isn't ready:\n  " + "\n  ".join(problems))
    data = load(publish, version)
    site = Site(data, strings, config or load_config())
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


def serve(folder: Path, port: int) -> None:
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(folder))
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

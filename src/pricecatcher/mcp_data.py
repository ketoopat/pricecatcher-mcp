"""Phase 7: the data files the remote MCP server reads (PLAN.md Phase 7, build plan step 1).

Written by the site build into data/site/mcp/ and uploaded with the website, so the MCP needs no
storage or secrets of its own. Every number is copied from the live published folder, the same
one the pages show: nothing new is calculated here.

  mcp/index.json          the data-as-of date, window, source and licence, caveats, rules,
                          every priced item (names in BM and English, synonyms, shop counts),
                          states and districts, shop types, and the data status
  mcp/items/<code>.json   one item: prices by area, trends, prices by shop type, and the
                          published shop ranking: each area's 50 cheapest shops plus the 20
                          cheapest of each shop type, by code with their published rank, and each
                          shop's 28-day and latest price as [state, price, reports, latest, date]
  mcp/shops/<state>.json  the shops of one state: [name, address, shop type (BM), district],
                          kept apart so the item files hold numbers only

Shop names and addresses are third-party text: control characters are removed and the length
is capped here, and the server returns them as labelled data fields.
"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

import duckdb

MAX_SHOPS = 50          # shops kept per area: the most one answer may list (PLAN.md Phase 7 guardrails)
PER_TYPE = 20           # plus the cheapest of each shop type, so a shop-type filter finds some
TEXT_CAP = 120          # characters kept of a shop name or address
SOURCE = {
    "name": "PriceCatcher (KPDN)",
    "publisher": "data.gov.my",
    "url": "https://data.gov.my/data-catalogue/pricecatcher",
    "files": "https://storage.data.gov.my/pricecatcher/",
    "licence": "CC BY 4.0",
    "credit": "Source: PriceCatcher (KPDN) via data.gov.my, CC BY 4.0",
}
CAVEATS = [
    "Survey prices reported to KPDN, not guaranteed shelf prices.",
    "Not affiliated with KPDN or data.gov.my.",
    "Prices change, shops run promotions, and not every shop is surveyed every day.",
]
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f​-‏‪-‮⁦-⁩]")


def clean_text(s: str | None) -> str:
    """Third-party text, safe to hand to an AI as data: no control or direction characters,
    single spaces, at most TEXT_CAP characters."""
    if not s:
        return ""
    s = " ".join(_CONTROL.sub(" ", s).split())
    return s if len(s) <= TEXT_CAP else s[:TEXT_CAP - 1] + "…"


def _iso(v):
    return v.isoformat() if isinstance(v, date) else v


def _area_key(level: str, state: str | None, district: str | None) -> str:
    """'national', 'state|Perak' or 'district|Perak|Kinta': the same keys the server uses."""
    return "|".join([level] + [x for x in (state, district) if x])


def export(site, out: Path) -> dict:
    """Write the MCP files for the site's published folder. Returns counts for the build log."""
    from pricecatcher.site import slugify  # here, not at the top: site.py imports this module

    d = site.d
    out.mkdir(parents=True, exist_ok=True)
    (out / "items").mkdir(exist_ok=True)
    summary_path = d.folder / "summary.json"
    summary = json.loads(summary_path.read_text()) if summary_path.exists() else {}

    con = duckdb.connect()
    v = d.folder

    def pq(name: str) -> str:
        return f"read_parquet('{(v / f'{name}.parquet').as_posix()}')"

    rank_cols = {c[0] for c in con.execute(f"DESCRIBE SELECT * FROM {pq('shop_rankings')}").fetchall()}
    latest = ("r.latest_price, r.latest_date" if "latest_price" in rank_cols
              else "NULL::DOUBLE AS latest_price, NULL::DATE AS latest_date")
    rows = con.execute(f"""
        SELECT r.item_code, r.level, r.state, r.district, r.premise_code, r.rank, r.n_ranked,
               r.shop_price, r.n_reports, {latest}
        FROM {pq('shop_rankings')} r LEFT JOIN {pq('premises')} p USING (premise_code)
        QUALIFY r.rank <= {MAX_SHOPS}
             OR row_number() OVER (PARTITION BY r.item_code, r.level, r.state, r.district, p.premise_type
                                   ORDER BY r.rank) <= {PER_TYPE}
        ORDER BY r.item_code, r.level, r.state, r.district, r.rank""").fetchall()
    reports = dict(con.execute(f"""SELECT item_code, sum(n_reports) FROM {pq('item_prices')}
                                   WHERE level = 'national' GROUP BY item_code""").fetchall())
    con.close()

    ranking: dict[int, dict] = {}
    used: set[int] = set()
    for (code, level, state, district, premise, rank, n_ranked, price, n, lp, ld) in rows:
        r = ranking.setdefault(code, {"shops": {}, "ranks": {}, "n_ranked": {}})
        key = _area_key(level, state, district)
        r["ranks"].setdefault(key, []).append([premise, rank])
        r["n_ranked"][key] = n_ranked
        if premise not in r["shops"]:
            p = d.premises.get(premise) or {}
            r["shops"][premise] = [p.get("state"), price, n, lp, _iso(ld)]
            used.add(premise)

    type_names = {}
    for p in d.premises.values():  # only the 5 shop types of the contract (B2) have an English name
        if p.get("premise_type") and p.get("premise_type_en"):
            type_names[p["premise_type"]] = p["premise_type_en"]

    items = []
    for code in d.priced_items:
        it = d.items.get(code) or {}
        nat = d.prices.get((code, "national", None, None)) or {}
        items.append({
            "code": code,
            "name_bm": it.get("item_bm") or "", "name_en": it.get("item_en") or "",
            "known": bool(it.get("known")), "unit": it.get("unit") or "",
            "group": site.group_name(it.get("item_group"), "en"),
            "synonyms": d.synonyms.get(code, ""),
            "n_shops": nat.get("n_shops", 0), "n_reports": int(reports.get(code, 0) or 0),
            "page": site.base_url + site.item_path(code, "en"),
        })
        prices = [{"level": r["level"], "state": r["state"], "district": r["district"],
                   "n_shops": r["n_shops"], "n_reports": r["n_reports"], "middle_price": r["median_price"],
                   "p25": r["p25"], "p75": r["p75"], "confidence": r["confidence"]}
                  for r in sorted(d.by_item[code], key=lambda r: (r["level"] != "national", r["level"] != "state",
                                                                    r["state"] or "", r["district"] or ""))]
        trends = [{"comparison": c, "level": lv, "state": st, "district": di,
                   "before_start": _iso(t["before_start"]), "before_end": _iso(t["before_end"]),
                   "matched_shops": t["n_matched_shops"], "middle_now": t["median_now"],
                   "middle_before": t["median_before"], "change": t["change"], "confidence": t["confidence"]}
                  for (ic, c, lv, st, di), t in d.trends.items() if ic == code]
        types = [{"level": r["level"], "state": r["state"], "shop_type_bm": r["shop_type"],
                  "shop_type_en": type_names.get(r["shop_type"], r["shop_type"]),
                  "n_shops": r["n_shops"], "n_reports": r["n_reports"], "middle_price": r["median_price"],
                  "p25": r["p25"], "p75": r["p75"], "confidence": r["confidence"]}
                 for (ic, lv, st), rs in d.by_type.items() if ic == code for r in rs]
        rk = ranking.get(code, {"shops": {}, "ranks": {}, "n_ranked": {}})
        body = {"code": code, "as_of": str(d.as_of), "prices": prices, "trends": trends, "types": types,
                "shops": {str(k): s for k, s in rk["shops"].items()}, "ranks": rk["ranks"], "n_ranked": rk["n_ranked"]}
        (out / "items" / f"{code}.json").write_text(json.dumps(body, ensure_ascii=False, separators=(",", ":")))

    (out / "shops").mkdir(exist_ok=True)
    by_state: dict[str, dict] = {}
    for code in sorted(used):
        p = d.premises.get(code) or {}
        if p.get("state"):
            by_state.setdefault(p["state"], {})[str(code)] = [
                clean_text(p.get("premise")) or f"Shop {code}", clean_text(p.get("address")),
                p.get("premise_type"), p.get("district")]
    for state, shops in by_state.items():
        (out / "shops" / f"{slugify(state)}.json").write_text(
            json.dumps({"state": state, "shops": shops}, ensure_ascii=False, separators=(",", ":")))

    windows = summary.get("comparisons", {})
    status = {
        "data_as_of": str(d.as_of), "published_version": d.version, "published_at": d.latest.get("pointed_at"),
        "pinned": bool(d.latest.get("pinned")), "pinned_reason": d.latest.get("reason"),
        "independent_check_ok": bool(d.verify.get("ok")),
        "checks": [{"name": c["name"], "status": c["status"], "summary": c["summary"]}
                   for c in d.quality.get("checks", [])],
        "left_out": summary.get("left_out", {}),
    }
    index = {
        "as_of": str(d.as_of), "version": d.version,
        "window": {"start": str(d.window[0]), "end": str(d.window[1]), "days": (d.window[1] - d.window[0]).days + 1},
        "comparisons": windows, "rules": summary.get("rules", {}),
        "source": SOURCE, "caveats": CAVEATS, "site": site.base_url,
        "methods_page": site.base_url + "/en/methods/", "status_page": site.base_url + "/en/status/",
        "items": items, "areas": d.all_areas(),
        "state_files": {st: f"shops/{slugify(st)}.json" for st in sorted(by_state)},
        "shop_types": [{"bm": bm, "en": en} for bm, en in sorted(type_names.items())],
        "status": status,
    }
    (out / "index.json").write_text(json.dumps(index, ensure_ascii=False, separators=(",", ":")))
    return {"items": len(items)}

"""Phase 7 check: ask the MCP server the golden questions (checks/mcp_golden.csv) and compare
every answer with the live published tables; then run each answer's verify_sql on our own copies
of data.gov.my's files and check it gives the same numbers.

  uv run pricecatcher-mcp-check                                  # the server from `npm run dev` in mcp/
  uv run pricecatcher-mcp-check --url https://…/mcp              # a deployed server
  uv run pricecatcher-mcp-check --no-sql                         # answers only (verify_sql takes a minute)

Exits 1 if any answer or verify_sql disagrees.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
import urllib.request
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = ROOT / "checks" / "mcp_golden.csv"
PUBLISH = ROOT / "data" / "publish"
RAW = ROOT / "data" / "raw"
ACCEPTED = ROOT / "data" / "quality" / "accepted.json"
SOURCE = "https://storage.data.gov.my/pricecatcher/"
CENT = 0.005 + 1e-9


class Mismatch(Exception):
    pass


HEADERS = {"content-type": "application/json", "accept": "application/json, text/event-stream",
           "user-agent": "pricecatcher-mcp-check"}  # Cloudflare refuses Python's default user agent
_sessions: dict[str, str | None] = {}


def session(url: str) -> str | None:
    """Connect once, like a real client: the server's rate limits count per session ID."""
    if url not in _sessions:
        body = json.dumps({"jsonrpc": "2.0", "id": 0, "method": "initialize",
                           "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                      "clientInfo": {"name": "pricecatcher-mcp-check", "version": "1"}}}).encode()
        with urllib.request.urlopen(urllib.request.Request(url, body, HEADERS), timeout=60) as r:
            _sessions[url] = r.headers.get("mcp-session-id")
    return _sessions[url]


def call(url: str, tool: str, args: dict) -> tuple[bool, object]:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": tool, "arguments": args}}).encode()
    sid = session(url)
    req = urllib.request.Request(url, body, HEADERS | ({"mcp-session-id": sid} if sid else {}))
    with urllib.request.urlopen(req, timeout=60) as r:
        d = json.load(r)
    if "error" in d:
        return True, d["error"].get("message", "")
    res = d["result"]
    text = res["content"][0]["text"]
    if res.get("isError"):
        return True, text
    return False, json.loads(text)


def close(a, b, tol=CENT) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return math.isclose(float(a), float(b), abs_tol=tol)


def expect(cond: bool, what: str) -> None:
    if not cond:
        raise Mismatch(what)


class Published:
    def __init__(self, publish: Path = PUBLISH):
        self.latest = json.loads((publish / "latest.json").read_text())
        self.v = publish / "v" / self.latest["version"]
        self.con = duckdb.connect()

    def pq(self, name: str) -> str:
        return f"read_parquet('{(self.v / f'{name}.parquet').as_posix()}')"

    def has(self, name: str) -> bool:
        return (self.v / f"{name}.parquet").exists()

    def rows(self, sql: str, params: list | None = None) -> list[dict]:
        cur = self.con.execute(sql, params or [])
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]


def parse_area(name: str) -> tuple[str, str | None, str | None]:
    if name == "Malaysia":
        return "national", None, None
    if ", " in name:
        district, state = name.rsplit(", ", 1)
        return "district", state, district
    return "state", name, None


def area_sql(level, state, district) -> tuple[str, list]:
    return ("level = ? AND state IS NOT DISTINCT FROM ? AND district IS NOT DISTINCT FROM ?", [level, state, district])


def check_answer(pub: Published, tool: str, args: dict, err: bool, ans, want: str) -> str:
    if want.startswith("error"):
        expect(err and want.split(": ", 1)[1] in ans, f"expected an error mentioning '{want}', got {str(ans)[:120]}")
        return "error as expected"
    expect(not err, f"unexpected error: {str(ans)[:200]}")

    if tool == "search_items":
        code = int(want.split()[1])
        codes = [r["item_code"] for r in ans["results"]]
        expect(code in codes, f"item {code} not in results {codes}")
        return f"item {code} found ({len(codes)} results)"

    if tool == "price_summary":
        lv, st, di = parse_area(ans["area"])
        w, p = area_sql(lv, st, di)
        r = pub.rows(f"SELECT * FROM {pub.pq('item_prices')} WHERE item_code = ? AND {w}", [args["item_code"], *p])[0]
        shown = r["median_price"] if r["confidence"] != "none" else None
        expect(close(ans["middle_price"], shown), f"middle price {ans['middle_price']} vs published {shown}")
        expect(ans["n_shops"] == r["n_shops"] and ans["n_reports"] == r["n_reports"], "shop or report count differs")
        expect(ans["confidence"] == r["confidence"], f"confidence {ans['confidence']} vs {r['confidence']}")
        return f"RM{ans['middle_price']} from {ans['n_shops']} shops ({ans['confidence']}) in {ans['area']}"

    if tool == "price_trend":
        lv, st, di = parse_area(ans["area"])
        w, p = area_sql(lv, st, di)
        pubrows = {r["comparison"]: r for r in pub.rows(
            f"SELECT * FROM {pub.pq('item_trends')} WHERE item_code = ? AND {w}", [args["item_code"], *p])}
        out = []
        for t in ans["trends"]:
            c = "prev_28d" if "previous" in t["comparison"] else "year_ago"
            r = pubrows.get(c)
            shown = r["change"] * 100 if r and r["confidence"] != "none" and r["change"] is not None else None
            expect(close(t["change_percent"], shown, 0.05 + 1e-9), f"{c}: {t['change_percent']}% vs {shown}")
            expect(t["matched_shops"] == (r["n_matched_shops"] if r else 0), f"{c}: matched shops differ")
            out.append(f"{c} {t['change_percent']}%")
        return ", ".join(out)

    if tool == "cheapest_shops":
        lv, st, di = parse_area(ans["area"])
        w, p = area_sql(lv, st, di)
        pubrows = {r["premise_code"]: r for r in pub.rows(
            f"SELECT * FROM {pub.pq('shop_rankings')} WHERE item_code = ? AND {w}", [args["item_code"], *p])}
        expect(len(ans["shops"]) > 0, "no shops listed")
        for s in ans["shops"]:
            r = pubrows.get(s["shop_code"])
            expect(r is not None, f"shop {s['shop_code']} not in the published ranking")
            expect(s["rank"] == r["rank"] and close(s["shop_price_28_days"], r["shop_price"]) and s["n_reports"] == r["n_reports"],
                   f"shop {s['shop_code']}: rank/price/reports differ from published")
        ranks = [s["rank"] for s in ans["shops"]]
        expect(ranks == sorted(ranks), "shops not in rank order")
        if not args.get("shop_type"):
            expect(ranks == list(range(1, len(ranks) + 1)), f"ranks {ranks} skip some")
        return f"{len(ranks)} shops, ranks {ranks[0]}–{ranks[-1]} of {ans['n_ranked']}, first RM{ans['shops'][0]['shop_price_28_days']}"

    if tool == "compare_shop_types":
        if not pub.has("item_prices_by_type"):
            raise Mismatch("published folder has no shop-type table, but the server answered")
        lv = "state" if args.get("state") else "national"
        pubrows = {r["shop_type"]: r for r in pub.rows(
            f"SELECT * FROM {pub.pq('item_prices_by_type')} WHERE item_code = ? AND level = ? AND state IS NOT DISTINCT FROM ?",
            [args["item_code"], lv, ans["area"] if lv == "state" else None])}
        for t in ans["by_shop_type"]:
            r = pubrows[t["shop_type_bm"]]
            shown = r["median_price"] if r["confidence"] != "none" else None
            expect(close(t["middle_price"], shown) and t["n_shops"] == r["n_shops"], f"{t['shop_type_bm']} differs")
        return f"{len(ans['by_shop_type'])} shop types"

    if tool == "basket_cost":
        lv, st, di = parse_area(ans["area"])
        w, p = area_sql(lv, st, di)
        codes = list(dict.fromkeys(args["item_codes"]))  # a code listed twice counts once (contract B7b)
        prices = {r["item_code"]: r for r in pub.rows(
            f"SELECT * FROM {pub.pq('item_prices')} WHERE list_contains(?, item_code) AND {w}", [codes, *p])}
        missing = [c for c in codes if c not in prices or prices[c]["confidence"] == "none"]
        if missing:
            expect(ans["total"] is None and len(ans["missing"]) == len(missing), "should have no total")
            expect(want != "no total; state total" or ans.get("state_total"), "state total missing")
            return f"no total, {len(missing)} missing; state total RM{(ans.get('state_total') or {}).get('total')}"
        total = sum(prices[c]["median_price"] for c in codes)
        expect(close(ans["total"], total, 0.011), f"total {ans['total']} vs published {total:.2f}")
        return f"total RM{ans['total']}"

    if tool == "data_status":
        expect(ans["data_as_of"] == pub.latest["data_as_of"], "data_as_of differs from latest.json")
        return f"data as of {ans['data_as_of']}"

    if tool == "about_data":
        expect(ans["source"]["licence"] == "CC BY 4.0", "licence missing")
        return "source and licence present"
    raise Mismatch(f"no check for {tool}")


# ---------- verify_sql on local copies of data.gov.my's files ----------

def local_sources() -> dict[str, str]:
    acc = json.loads(ACCEPTED.read_text())
    return {SOURCE + name + ".parquet": str(RAW / f["stored_path"]) for name, f in acc["files"].items()}


def run_sql(con, sql: str, sources: dict[str, str]) -> list[dict]:
    def local(m: re.Match) -> str:
        url = m.group(0)
        if url not in sources:
            raise Mismatch(f"verify_sql needs {url}, which we don't hold")
        return sources[url]
    sql = re.sub(re.escape(SOURCE) + r"[\w.-]+\.parquet", local, sql)
    cur = con.execute(sql)
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def check_sql(con, tool: str, args: dict, ans, sources) -> str:
    rows = run_sql(con, ans["verify_sql"], sources)
    if tool == "price_summary":
        r = rows[0] if rows else {"n_shops": 0, "n_reports": 0, "middle_price": None}
        expect(r["n_shops"] == ans["n_shops"] and r["n_reports"] == ans["n_reports"], "verify_sql: counts differ")
        if ans["middle_price"] is not None:
            expect(close(r["middle_price"], ans["middle_price"]), f"verify_sql: {r['middle_price']} vs {ans['middle_price']}")
        return "same counts and price"
    if tool == "price_trend":
        by = {r["comparison"]: r for r in rows}
        for t in ans["trends"]:
            c = "prev_28d" if "previous" in t["comparison"] else "year_ago"
            if t["change_percent"] is not None:
                expect(close(by[c]["change"] * 100, t["change_percent"], 0.05 + 1e-9), f"verify_sql {c} differs")
                expect(by[c]["matched_shops"] == t["matched_shops"], f"verify_sql {c}: matched shops differ")
        return "same changes"
    if tool == "cheapest_shops":
        got = [(r["rank"], r["premise_code"]) for r in rows]
        want = [(s["rank"], s["shop_code"]) for s in ans["shops"]]
        expect(got[:len(want)] == want, f"verify_sql ranks {got[:5]} vs {want[:5]}")
        return f"same {len(want)} shops in the same order"
    if tool == "basket_cost":
        if ans["total"] is not None:
            expect(close(rows[0]["total"], ans["total"], 0.011), f"verify_sql total {rows[0]['total']} vs {ans['total']}")
        return "same total" if ans["total"] is not None else "per-item numbers"
    if tool == "compare_shop_types":
        first = ans["by_shop_type"][0]
        if first["middle_price"] is not None:
            expect(close(rows[0]["middle_price"], first["middle_price"]), "verify_sql: shop-type price differs")
        return "same price for the first shop type"
    return "-"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="http://localhost:8787/mcp")
    ap.add_argument("--no-sql", action="store_true", help="skip running verify_sql")
    a = ap.parse_args(argv)
    pub = Published()
    sources = None if a.no_sql else local_sources()
    con = duckdb.connect()
    failed = 0
    for q in csv.DictReader(GOLDEN.open()):
        args = json.loads(q["args"])
        try:
            err, ans = call(a.url, q["tool"], args)
            if q["tool"] == "compare_shop_types" and not pub.has("item_prices_by_type"):
                expect(err and "aren't in the current published data" in ans, "should say shop types aren't published yet")
                note, sql_note = "not published yet (folder before v1.3), said so", "-"
            else:
                note = check_answer(pub, q["tool"], args, err, ans, q["expect"])
                sql_note = check_sql(con, q["tool"], args, ans, sources) if (sources and not err and isinstance(ans, dict)
                                                                            and ans.get("verify_sql")) else "-"
            print(f"OK   {q['id']:>2} {q['question'][:52]:<52} {note}" + (f" | verify_sql: {sql_note}" if sql_note != "-" else ""))
        except Mismatch as e:
            failed += 1
            print(f"FAIL {q['id']:>2} {q['question'][:52]:<52} {e}")
    print(f"\n{'MCP CHECK OK' if not failed else f'MCP CHECK FAILED: {failed} of 20'} "
          f"(published {pub.latest['version']}, server {a.url})")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

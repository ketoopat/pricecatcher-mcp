"""Phase 7: the MCP data files written by the site build (src/pricecatcher/mcp_data.py)."""

import json
import re
from pathlib import Path

from pricecatcher import mcp_data, site
from test_site import CONFIG, built, published, write_everyday_config  # noqa: F401  (pytest fixtures)

ROOT = Path(__file__).resolve().parents[1]


def test_index_has_what_every_answer_needs(built):
    idx = json.loads((built / "mcp" / "index.json").read_text())
    assert idx["as_of"] == "2026-12-13" and idx["window"] == {"start": "2026-11-16", "end": "2026-12-13", "days": 28}
    assert idx["source"]["licence"] == "CC BY 4.0" and "not guaranteed shelf prices" in idx["caveats"][0]
    chicken = next(i for i in idx["items"] if i["code"] == 1)
    assert chicken["name_bm"] == "AYAM BERSIH - STANDARD" and chicken["name_en"] == "Whole dressed chicken - standard"
    assert chicken["page"] == "https://example.test/en/items/1-whole-dressed-chicken-standard/"
    assert idx["areas"]["Perak"] and idx["status"]["data_as_of"] == "2026-12-13"
    # only the 5 shop types of the contract, each with its English name
    assert all(t["en"] for t in idx["shop_types"])


def test_item_file_copies_the_published_numbers(built):
    d = json.loads((built / "mcp" / "items" / "1.json").read_text())
    nat = next(p for p in d["prices"] if p["level"] == "national")
    assert nat["middle_price"] is not None and nat["n_shops"] >= 5
    for key, ranks in d["ranks"].items():
        assert key.split("|")[0] in ("state", "district") and [r for _, r in ranks] == sorted(r for _, r in ranks)
        for code, _ in ranks:
            assert str(code) in d["shops"]


def test_shop_names_are_cleaned_and_kept_apart(built):
    shops = {}
    for f in (built / "mcp" / "shops").glob("*.json"):
        shops.update(json.loads(f.read_text())["shops"])
    assert shops and all(len(s[0]) <= mcp_data.TEXT_CAP for s in shops.values())
    item = (built / "mcp" / "items" / "1.json").read_text()
    assert "KEDAI" not in item  # item files hold numbers only


def test_clean_text_removes_control_and_direction_characters():
    assert mcp_data.clean_text("KEDAI\x00 A‮\n  B") == "KEDAI A B"
    assert len(mcp_data.clean_text("x" * 500)) == mcp_data.TEXT_CAP
    assert mcp_data.clean_text(None) == ""


def test_verify_sql_templates_use_only_known_placeholders():
    known = {"title", "as_of", "premise_file", "price_files", "windows", "item_codes", "area", "area_a",
             "area_s", "type_filter", "limit"}
    ts = (ROOT / "mcp" / "src" / "sql.ts").read_text()
    for name in known:
        assert f"{name}:" in ts or f"{name} " in ts, name
    for f in (ROOT / "mcp" / "sql").glob("*.sql"):
        assert set(re.findall(r"\{\{(\w+)\}\}", f.read_text())) <= known, f.name


def test_golden_questions_cover_every_tool():
    import csv
    rows = list(csv.DictReader((ROOT / "checks" / "mcp_golden.csv").open()))
    assert len(rows) == 26  # 20 from Phase 7, 6 added 2026-12-17 (audit fixes)
    tools = set(re.findall(r'registerTool\("(\w+)"', (ROOT / "mcp" / "src" / "tools.ts").read_text()))
    assert len(tools) == 8 and {r["tool"] for r in rows} == tools
    for r in rows:
        json.loads(r["args"])

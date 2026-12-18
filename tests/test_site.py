"""Phase 6 website: text checks, display rules, and a build on a tiny published folder."""

from __future__ import annotations

import csv
import html
import json
import re
import shutil
from datetime import date
from pathlib import Path

import duckdb
import pytest

from pricecatcher import site
from pricecatcher.site import SiteError, Strings, clean_text, fmt_date, money, pct, slugify

ROOT = Path(__file__).resolve().parents[1]
AS_OF = date(2026, 12, 13)
W0, W1 = date(2026, 11, 16), date(2026, 12, 13)
CONFIG = {"site_url": "https://example.test", "repo_url": "https://example.test/code",
          "everyday_min_states": 1}  # the fixture has one state


# ---------- interface text (also the CI check that every key has both languages) ----------

def test_real_interface_text_is_complete():
    s = Strings.load(ROOT / "glossary" / "terms.csv", ROOT / "site" / "strings.csv")
    assert s.problems() == []


def test_every_key_used_in_templates_exists():
    s = Strings.load(ROOT / "glossary" / "terms.csv", ROOT / "site" / "strings.csv")
    used = set()
    for p in (ROOT / "site" / "templates").glob("*.html"):
        used |= set(re.findall(r"t\('([a-z0-9_]+)'", p.read_text()))
    assert used and not (used - set(s.text)), used - set(s.text)


def write_strings(path: Path, rows: list[tuple[str, str, str]]) -> Path:
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["key", "en", "bm", "reviewed", "notes"])
        for k, en, bm in rows:
            w.writerow([k, en, bm, "no", ""])
    return path


def test_missing_bm_and_changed_placeholders_are_caught(tmp_path):
    s = Strings.load(write_strings(tmp_path / "s.csv", [
        ("a", "Hello", ""),
        ("b", "{n_shops} shops", "{n} kedai"),
        ("c", "RM{price}", "RM{price}"),
    ]))
    found = "\n".join(s.problems())
    assert "a: no BM text" in found
    assert "b: placeholders differ" in found
    assert "c:" not in found


def test_duplicate_key_is_refused(tmp_path):
    a = write_strings(tmp_path / "a.csv", [("x", "X", "X")])
    b = write_strings(tmp_path / "b.csv", [("x", "Y", "Y")])
    with pytest.raises(SiteError, match="defined twice"):
        Strings.load(a, b)


# ---------- display rules ----------

@pytest.mark.parametrize("x, shown", [
    (-0.0004, "0.0%"), (0.0004, "0.0%"), (0.0, "0.0%"), (0.0123, "+1.2%"), (-0.089, "-8.9%"), (None, ""),
])
def test_percent_never_shows_minus_zero(x, shown):
    assert pct(x) == shown


def test_money_and_dates():
    assert money(7.5) == "RM7.50"
    assert money(1234.5) == "RM1,234.50"
    assert money(None) == ""
    assert fmt_date(date(2026, 12, 13), "en") == "13 Dec 2026"
    assert fmt_date(date(2026, 12, 13), "ms") == "13 Dis 2026"
    assert fmt_date("2026-08-01", "ms") == "1 Ogo 2026"


def test_third_party_text_is_cleaned():
    assert clean_text("KEDAI\x00 ABC‮\n  X") == "KEDAI ABC X"
    assert len(clean_text("A" * 500)) == site.MAX_TEXT
    assert clean_text(None) == ""


def test_slugs():
    assert slugify("W.P. Kuala Lumpur") == "w-p-kuala-lumpur"
    assert slugify("Larut, Matang & Selama") == "larut-matang-selama"
    assert slugify("Café ≥ 1kg") == "cafe-1kg"


# ---------- a tiny published folder ----------

def table(con, path: Path, columns: str, rows: list[tuple]) -> None:
    names = [c.split()[0] for c in columns.split(",")]
    con.execute(f"CREATE OR REPLACE TABLE t ({columns})")
    if rows:
        con.executemany(f"INSERT INTO t VALUES ({','.join('?' * len(names))})", rows)
    con.execute(f"COPY t TO '{path.as_posix()}' (FORMAT parquet)")


PRICE_COLS = ("as_of DATE, window_start DATE, window_end DATE, level VARCHAR, state VARCHAR, district VARCHAR, "
              "item_code BIGINT, n_shops BIGINT, n_reports BIGINT, median_price DOUBLE, p25 DOUBLE, p75 DOUBLE, "
              "confidence VARCHAR")
TREND_COLS = ("as_of DATE, comparison VARCHAR, window_start DATE, window_end DATE, before_start DATE, "
              "before_end DATE, level VARCHAR, state VARCHAR, district VARCHAR, item_code BIGINT, "
              "n_matched_shops BIGINT, median_now DOUBLE, median_before DOUBLE, change DOUBLE, confidence VARCHAR")


def price(level, state, district, n, median, conf, item=1):
    lo, hi = (None, None) if median is None else (median - 0.5, median + 0.5)
    return (AS_OF, W0, W1, level, state, district, item, n, n * 4, median, lo, hi, conf)


def trend(level, state, district, comp, n, change, conf, item=1):
    b0, b1 = (date(2026, 10, 19), date(2026, 11, 15)) if comp == "prev_28d" else (date(2025, 11, 17), date(2025, 12, 14))
    return (AS_OF, comp, W0, W1, b0, b1, level, state, district, item, n, 8.0, 8.0, change, conf)


@pytest.fixture
def published(tmp_path) -> Path:
    pub = tmp_path / "publish"
    v = pub / "v" / "2026-12-13"
    v.mkdir(parents=True)
    con = duckdb.connect()
    table(con, v / "items.parquet",
          "item_code BIGINT, item_bm VARCHAR, item_bm_published VARCHAR, unit VARCHAR, item_group VARCHAR, "
          "item_category VARCHAR, item_en VARCHAR, en_reviewed BOOLEAN, known BOOLEAN, first_seen DATE",
          [(1, "AYAM BERSIH - STANDARD", "AYAM BERSIH - STANDARD", "1kg", "BARANGAN SEGAR", "AYAM",
            "Whole dressed chicken - standard", True, True, date(2025, 11, 1)),
           (2, None, None, None, None, None, None, False, False, date(2025, 11, 1))])
    shops = [(10 + i, f"KEDAI {i}", "JALAN 1", "Kedai Runcit", "Sundry shop", "Perak", "Hulu Perak", True,
              date(2025, 11, 1)) for i in range(5)]
    shops.append((99, "<script>alert(1)</script>KEDAI X", "JALAN 2", "Pasar Basah", "Wet market", "Perak", "Kinta",
                  True, date(2025, 11, 1)))
    table(con, v / "premises.parquet",
          "premise_code BIGINT, premise VARCHAR, address VARCHAR, premise_type VARCHAR, premise_type_en VARCHAR, "
          "state VARCHAR, district VARCHAR, known BOOLEAN, first_seen DATE", shops)
    table(con, v / "item_prices.parquet", PRICE_COLS, [
        price("national", None, None, 20, 8.9, "normal"),
        price("state", "Perak", None, 9, 8.72, "low"),
        price("district", "Perak", "Hulu Perak", 3, None, "none"),
        price("district", "Perak", "Kinta", 6, 7.99, "low"),
        price("national", None, None, 4, None, "none", item=2),
        price("state", "Perak", None, 4, None, "none", item=2),
    ])
    table(con, v / "item_trends.parquet", TREND_COLS, [
        trend("national", None, None, "prev_28d", 19, -0.0004, "normal"),
        trend("national", None, None, "year_ago", 18, 0.028, "normal"),
        trend("state", "Perak", None, "prev_28d", 9, 0.089, "low"),
        trend("district", "Perak", "Kinta", "prev_28d", 2, None, "none"),
    ])
    table(con, v / "shop_rankings.parquet",
          "as_of DATE, level VARCHAR, state VARCHAR, district VARCHAR, item_code BIGINT, premise_code BIGINT, "
          "shop_price DOUBLE, n_reports BIGINT, rank BIGINT, n_ranked BIGINT",
          [(AS_OF, "state", "Perak", None, 1, 99, 6.99, 4, 1, 12)] +
          [(AS_OF, "state", "Perak", None, 1, 10 + i, 7.0 + i, 26, 2 + i, 12) for i in range(5)])
    table(con, v / "price_index.parquet",
          "as_of DATE, comparison VARCHAR, level VARCHAR, state VARCHAR, window_start DATE, window_end DATE, "
          "before_start DATE, before_end DATE, n_items BIGINT, change DOUBLE",
          [(AS_OF, "prev_28d", "national", None, W0, W1, date(2026, 10, 19), date(2026, 11, 15), 120, 0.012),
           (AS_OF, "prev_28d", "state", "Perak", W0, W1, date(2026, 10, 19), date(2026, 11, 15), 12, None)])
    con.close()
    (v / "manifest.json").write_text(json.dumps({"data_as_of": "2026-12-13", "git_commit": "abcdef1234"}))
    (v / "quality.json").write_text(json.dumps({"checks": [
        {"name": "schema", "kind": "block", "status": "pass", "summary": "columns and types as expected"},
        {"name": "source_stale", "kind": "warn", "status": "WARN", "summary": "data is 4 days old",
         "samples": [{"days_old": 4}]},
        {"name": "decimal_slips", "kind": "warn", "status": "WARN", "count": 7, "summary": "7 report(s)"},
        {"name": "values", "kind": "block", "status": "FAIL", "summary": "a price is zero"}]}))
    (v / "verify.json").write_text(json.dumps({"ok": True}))
    (pub / "latest.json").write_text(json.dumps({"version": "2026-12-13", "data_as_of": "2026-12-13",
                                                 "pinned": False, "pointed_at": "2026-12-13T13:01:06Z"}))
    return pub


def write_everyday_config(folder: Path, controlled: str = "2,Item two,2.50") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "cpi_weights.csv").write_text("subclass,name_bm,name_en,weight_pct\n01122,Daging,Meat,1.8\n01181,Gula,Sugar,0.1\n")
    (folder / "item_cpi_class.csv").write_text(
        "item_code,item_bm,item_en,unit,item_group,subclass,reviewed,notes\n1,A,Chicken,1kg,G,01122,no,\n2,B,X,1kg,G,01181,no,\n")
    (folder / "price_controlled.csv").write_text(f"item_code,item_en,price_rm,checked_on,source\n{controlled},2026-12-14,test\n")
    return folder


@pytest.fixture
def built(published, tmp_path) -> Path:
    out = tmp_path / "site"
    site.build(out=out, publish=published, config=CONFIG, config_dir=write_everyday_config(tmp_path / "config"))
    return out


def page(out: Path, path: str) -> str:
    return (out / path.strip("/") / "index.html").read_text()


def text(s: str) -> str:
    """What a reader sees: no tags and no script contents."""
    s = re.sub(r"<script.*?</script>", " ", s, flags=re.S)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", s)).split())


def section(s: str, anchor: str) -> str:
    start = s.index(f'id="{anchor}"')
    end = s.find('<section class="card"', start)
    return s[start: end if end != -1 else len(s)]


def test_pages_exist_in_both_languages(built):
    for p in ["/en/", "/ms/", "/en/methods/", "/ms/status/",
              "/en/items/1-whole-dressed-chicken-standard/", "/en/items/1-whole-dressed-chicken-standard/perak/",
              "/ms/barangan/1-ayam-bersih-standard/", "/ms/barangan/1-ayam-bersih-standard/perak/"]:
        assert (built / p.strip("/") / "index.html").exists(), p
    assert (built / "index.html").exists() and (built / "404.html").exists()
    assert (built / "static" / "site.css").exists()


def test_each_page_links_to_its_other_language(built):
    en = page(built, "/en/items/1-whole-dressed-chicken-standard/perak/")
    assert 'href="/ms/barangan/1-ayam-bersih-standard/perak/"' in en
    assert 'hreflang="ms" href="https://example.test/ms/barangan/1-ayam-bersih-standard/perak/"' in en
    ms = page(built, "/ms/barangan/1-ayam-bersih-standard/perak/")
    assert 'href="/en/items/1-whole-dressed-chicken-standard/perak/"' in ms


def test_every_page_shows_the_data_date_and_disclaimers(built):
    for f in built.rglob("*.html"):
        if f.name == "index.html" and f.parent == built:
            continue  # the language redirect
        s = text(f.read_text())
        assert ("Data as of 13 Dec 2026" in s) or ("Data sehingga 13 Dis 2026" in s) or f.name == "404.html", f
        assert "CC BY 4.0" in s, f


def test_no_number_under_five_shops(built):
    s = page(built, "/en/items/1-whole-dressed-chicken-standard/perak/")
    hulu = text(section(s, "hulu-perak"))
    assert "median price" not in hulu and "Based on" not in hulu
    assert "Not enough data (3 shops). Try Perak." in hulu
    assert "Hulu Perak – · Perak RM8.72" in hulu  # the comparison line shows a dash, not a number
    kinta = text(section(s, "kinta"))
    assert "RM7.99" in kinta and "Low confidence" in kinta


def test_low_and_normal_confidence_are_labelled(built):
    nat = text(page(built, "/en/items/1-whole-dressed-chicken-standard/"))
    assert "RM8.90 median price" in nat and "Based on 20 shops" in nat
    st = text(page(built, "/en/items/1-whole-dressed-chicken-standard/perak/"))
    assert "RM8.72 median price" in st and "⚠ Based on only 9 shops" in st
    ms = text(page(built, "/ms/barangan/1-ayam-bersih-standard/perak/"))
    assert "RM8.72 harga median" in ms and "⚠ Berdasarkan 9 kedai sahaja" in ms


def test_trends_round_for_display_only(built):
    nat = text(page(built, "/en/items/1-whole-dressed-chicken-standard/"))
    assert "No change vs the 4 weeks before" in nat and "-0.0%" not in nat
    assert "▲ Up 2.8% vs a year ago · same 18 shops" in nat
    st = text(page(built, "/en/items/1-whole-dressed-chicken-standard/perak/"))
    assert "▲ Up 8.9% vs the 4 weeks before" in st
    kinta = text(section(page(built, "/en/items/1-whole-dressed-chicken-standard/perak/"), "kinta"))
    assert kinta.count("Not enough matching shops") == 1  # 2 matched shops: no trend, said once
    hulu = text(section(page(built, "/en/items/1-whole-dressed-chicken-standard/perak/"), "hulu-perak"))
    assert "matching shops" not in hulu  # no number at all, so nothing about trends either


def test_item_with_no_number_anywhere_gets_no_state_page(built):
    assert (built / "en" / "items" / "2-item" / "index.html").exists()
    assert not (built / "en" / "items" / "2-item" / "perak").exists()
    s = text(page(built, "/en/items/2-item/"))
    assert "Unknown item (code 2)" in s and "RM" not in s.split("Cheapest shops")[0].replace("RM{", "")


def test_shop_names_are_escaped(built):
    s = page(built, "/en/items/1-whole-dressed-chicken-standard/perak/")
    assert "<script>alert" not in s
    assert "&lt;script&gt;alert(1)&lt;/script&gt;KEDAI X" in s


def test_copy_for_ai_has_what_an_assistant_must_quote(built):
    s = page(built, "/ms/barangan/1-ayam-bersih-standard/perak/")
    ai = html.unescape(re.search(r'<pre id="ai-text">(.*?)</pre>', s, re.S).group(1))
    for must in ["PriceCatcher (KPDN)", "Data sehingga 13 Dis 2026", "RM8.72", "9 kedai", "Keyakinan rendah",
                 "CC BY 4.0", "URL: https://example.test/ms/barangan/1-ayam-bersih-standard/perak/",
                 "bukan jaminan harga sebenar di kedai"]:
        assert must in ai, must
    assert "[Hulu Perak]" not in ai  # no number there, so it isn't offered to the AI


def test_csv_has_every_area_and_the_unrounded_numbers(built, published):
    rows = list(csv.reader((built / "data" / "items" / "1.csv").open()))
    assert rows[0][0].startswith("# Source: PriceCatcher")
    head, body = rows[1], rows[2:]
    assert [r[head.index("level")] for r in body] == ["national", "state", "district", "district"]
    nat = dict(zip(head, body[0]))
    assert nat["median_price"] == "8.9" and nat["change_prev_28d"] == "-0.0004"
    hulu = dict(zip(head, body[2]))
    assert hulu["median_price"] == "" and hulu["confidence"] == "none"


def test_no_python_leftovers_in_pages(built):
    for f in built.rglob("*.html"):
        s = text(f.read_text())
        assert not re.search(r"\bNone\b|\bnan\b|\{[a-z_]+\}", s), f


def test_price_level_table(built):
    s = text(page(built, "/en/"))
    assert "Overall price level" in s and "+1.2% (120 items)" in s


def test_status_page_is_for_the_public(built):
    raw = page(built, "/en/status/")
    s = text(raw)
    assert "13 Dec 2026, 21:01 Malaysia time" in s           # 13:01 UTC shown in Malaysia time
    assert "No new prices for 4 days" in s                    # source_stale sample: 4 days old
    assert "✗ A problem was found" in s                       # a block check failed in the fixture
    assert '<td class="num">7</td>' in raw                    # decimal_slips count
    for internal in ("source_stale", "schema", "decimal_slips", "Phase", "abcdef1", "UTC", "a price is zero"):
        assert internal not in s, internal
    assert text(page(built, "/ms/status/"))                   # BM page builds too


def test_broken_text_stops_the_build_and_keeps_the_old_site(published, tmp_path):
    out = tmp_path / "site"
    site.build(out=out, publish=published, config=CONFIG)
    before = page(out, "/en/")
    bad = Strings.load(write_strings(tmp_path / "s.csv", [("site_name", "X", "")]))
    with pytest.raises(SiteError, match="no BM text"):
        site.build(out=out, publish=published, config=CONFIG, strings=bad)
    assert page(out, "/en/") == before


def test_no_latest_means_no_build(tmp_path):
    with pytest.raises(SiteError, match="publish first"):
        site.build(out=tmp_path / "site", publish=tmp_path / "nothing", config=CONFIG)


def test_district_card_compares_with_state_and_malaysia(built):
    kinta = text(section(page(built, "/en/items/1-whole-dressed-chicken-standard/perak/"), "kinta"))
    assert "Kinta RM7.99 · Perak RM8.72 · Malaysia RM8.90" in kinta
    assert "Half the shops charge between RM7.49 and RM8.49" in kinta


def test_cheapest_shops_have_a_filter_per_shop_type(built):
    s = page(built, "/en/items/1-whole-dressed-chicken-standard/perak/")
    assert 'data-type="kedai-runcit"' in s and 'data-type="pasar-basah"' in s
    assert ">Sundry Shop</button>" in s and ">Wet Market</button>" in s


def test_share_link_carries_the_number_date_and_page(built):
    s = page(built, "/en/items/1-whole-dressed-chicken-standard/perak/")
    m = re.search(r'class="btn sharebtn" href="([^"]+)"[^>]*data-text="([^"]+)" data-url="([^"]+)"', s)
    href, txt, url = (html.unescape(x) for x in m.groups())
    assert href.startswith("https://wa.me/?text=")
    assert "Whole Dressed Chicken - Standard in Perak: median price RM8.72 (13 Dec 2026)." in txt
    assert "Cheapest: " in txt and "RM6.99" in txt
    assert url == "https://example.test/en/items/1-whole-dressed-chicken-standard/perak/"
    # no share button where there is no number
    assert 'id="hulu-perak"' in s and "sharebtn" not in section(s, "hulu-perak")


def test_area_file_matches_the_published_numbers(built):
    d = json.loads((built / "data" / "areas" / "perak.json").read_text())
    assert d["state"] == "Perak" and [x["slug"] for x in d["districts"]] == ["hulu-perak", "kinta"]
    one = d["items"]["1"]
    assert one["s"] == [8.72, "low", 9, 0.089, "low"] and one["page"] is True
    assert one["d"]["Hulu Perak"] == [None, "none", 3, None, None]
    assert one["d"]["Kinta"] == [7.99, "low", 6, None, None]
    assert d["items"]["2"]["page"] is False and d["items"]["2"]["s"][0] is None


def test_home_everyday_items_come_from_the_rule_and_skip_unknown_codes(built):
    s = page(built, "/en/")
    pop = s[s.index('id="popular"'): s.index('id="moving"')]
    codes = re.findall(r'<li data-code="(\d+)"', pop)
    assert codes == ["1"]  # 2 is missing from the source lookup, and its price is fixed: never chosen
    assert (built / "en" / "items" / "2-item" / "index.html").exists()  # its page still exists
    assert 'data-price="8.9"' in pop and 'data-url="/en/items/1-whole-dressed-chicken-standard/"' in pop
    head = s[s.index('id="everyday"'): s.index('id="popular"')]
    assert 'href="/en/methods/#everyday"' in head and "Malaysian households spend most on" in head
    methods = text(page(built, "/en/methods/"))
    assert "DOSM" in methods and "Their price doesn't move" in methods and 'id="everyday"' in page(built, "/en/methods/")
    assert "minyak masak paket" in text(page(built, "/ms/methods/")).lower()


def test_home_shows_kpdn_fixed_prices_apart_from_everyday_items(built):
    s = page(built, "/en/")
    box = s[s.index('id="fixed"'): s.index('id="moving"')]
    assert s.index('id="popular"') < s.index('id="fixed"')  # below Everyday items
    assert "Fixed prices set by KPDN" in box and "Paying more? Report it to KPDN." in box
    assert "RM2.50" in box and 'href="https://www.kpdn.gov.my/"' in box  # the listed price, not our median
    assert re.search(r'<a href="/en/items/2-[^"]*">', box)  # links to the item page
    assert "Harga tetap yang ditetapkan oleh KPDN" in page(built, "/ms/")


def test_prices_moving_uses_only_normal_confidence_and_hides_no_change(built):
    raw = page(built, "/en/")
    rising = text(raw[raw.index('id="moving"'): raw.index('id="browse"')])
    # item 1 nationally: -0.04% rounds to no change, so it is in neither list
    assert "Whole Dressed Chicken" not in rising and "No big changes." in rising


def test_app_files_for_add_to_home_screen(built):
    m = json.loads((built / "manifest.webmanifest").read_text())
    assert m["start_url"] == "/" and {i["sizes"] for i in m["icons"]} == {"192x192", "512x512"}
    assert (built / "sw.js").exists() and (built / "static" / "icon-512.png").exists()


def test_pages_work_without_javascript(built):
    """Everything the script adds is marked js-only; the numbers are in the HTML itself."""
    s = page(built, "/en/items/1-whole-dressed-chicken-standard/perak/")
    assert '<html lang="en" class="no-js">' in s
    for marker in ('class="chips js-only"', 'class="btn primary listbtn js-only"'):
        assert marker in s
    assert "RM8.72" in s and "RM7.99" in s  # state and district numbers without any script


# ---------- design rules (site/static/site.css header) ----------

CSS = (ROOT / "site" / "static" / "site.css").read_text()
CSS_NO_COMMENTS = re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)


def css_vars(block_start: str) -> dict[str, str]:
    i = CSS_NO_COMMENTS.index(block_start)
    block = CSS_NO_COMMENTS[i: CSS_NO_COMMENTS.index("}", CSS_NO_COMMENTS.index(":root", i))]
    return dict(re.findall(r"(--[a-z0-9-]+):\s*([^;]+);", block))


def contrast(a: str, b: str) -> float:
    def lum(h):
        c = [int(h.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    hi, lo = sorted([lum(a), lum(b)], reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_type_scale_has_five_sizes_with_ratio_1_25():
    sizes = {k: float(v.rstrip("px")) for k, v in css_vars(":root {").items() if k.startswith("--fs-")}
    assert len(sizes) == 5
    steps = sorted(sizes.values())
    assert all(abs(b / a - 1.25) < 0.01 for a, b in zip(steps, steps[1:])), steps
    used = re.findall(r"font-size:\s*([^;]+);", CSS_NO_COMMENTS)
    assert used and all(re.fullmatch(r"var\(--fs-[a-z0-9]+\)", u.strip()) for u in used), used


def test_spacing_is_on_the_8_point_grid():
    for prop, value in re.findall(r"\b((?:margin|padding|gap|row-gap|column-gap)[a-z-]*):\s*([^;]+);", CSS_NO_COMMENTS):
        for token in value.split():
            if token in ("0", "auto") or token.startswith("var("):
                continue
            m = re.fullmatch(r"-?(\d+)px", token)
            assert m and int(m.group(1)) % 8 == 0, f"{prop}: {value}"


def test_text_colours_pass_wcag_aa():
    for scheme in (":root {", "prefers-color-scheme: dark"):  # white by default, dark mode too (Aiman, 2026-12-14)
        v = css_vars(scheme)
        for fg, bg in [("--ink", "--bg"), ("--ink", "--soft"), ("--muted", "--bg"), ("--muted", "--soft"),
                       ("--accent", "--bg"), ("--accent", "--soft"), ("--accent-ink", "--accent"),
                       ("--accent-ink", "--accent-press"), ("--bg", "--ink")]:
            assert contrast(v[fg], v[bg]) >= 4.5, (scheme, fg, bg, round(contrast(v[fg], v[bg]), 2))


def test_one_accent_and_no_stray_colours():
    outside_vars = re.sub(r":root[^{]*\{[^}]*\}", "", CSS_NO_COMMENTS)
    assert not re.findall(r"#[0-9a-fA-F]{3,8}\b", outside_vars)
    names = {k for k in css_vars(":root {") if not k.startswith("--fs-")}
    assert names == {"--ink", "--muted", "--line", "--bg", "--soft", "--accent", "--accent-ink", "--accent-press"}


def test_dark_switch_uses_the_same_dark_colours_as_the_phone_setting(built):
    # dark mode comes two ways: the phone's setting (unless the visitor chose light) or the ☾ switch
    assert css_vars("prefers-color-scheme: dark") == css_vars(':root[data-theme="dark"]')
    assert ':root:not([data-theme="light"])' in CSS_NO_COMMENTS
    for path in ("/en/", "/ms/", "/en/items/1-whole-dressed-chicken-standard/perak/", "/en/my-shops/"):
        html = page(built, path)
        head = html.split("</head>")[0]
        assert 'localStorage.getItem("theme")' in head and "data-theme" in head  # applied before the page draws
        assert 'id="theme"' in html and 'aria-pressed="false"' in html
    assert 'aria-label="Dark mode"' in page(built, "/en/")
    assert 'aria-label="Mod gelap"' in page(built, "/ms/")


def test_remove_all_buttons_for_my_list_and_my_shops(built):
    home = page(built, "/en/")
    assert re.search(r'id="mylist-clear"[^>]*hidden>Remove all<', home)  # shown only when the list has items
    assert re.search(r'id="myshops-clear"[^>]*hidden>Remove all<', home)
    assert re.search(r'id="ms-clear"[^>]*hidden>Remove all<', page(built, "/en/my-shops/"))
    i18n = json.loads(re.search(r'id="i18n">(.*?)</script>', page(built, "/ms/"), re.S).group(1))
    assert i18n["confirm_clear_list"] == "Buang semua {n} barangan daripada Senarai saya?"
    assert "{n}" in i18n["confirm_clear_shops"]


def test_one_micro_interaction():
    transitions = {t.strip() for t in re.findall(r"transition:\s*([^;]+);", CSS_NO_COMMENTS)} - {"none"}
    assert transitions == {"transform 150ms ease-out"}
    assert "prefers-reduced-motion: reduce" in CSS_NO_COMMENTS
    assert "animation" not in CSS_NO_COMMENTS


def test_one_primary_button_per_page(built):
    item = page(built, "/en/items/1-whole-dressed-chicken-standard/perak/")
    assert len(re.findall(r'class="btn primary', item)) == 1
    home = page(built, "/en/")
    outside_form = re.sub(r'<form id="area-form".*?</form>', "", home, flags=re.S)
    assert len(re.findall(r'class="btn primary', outside_form)) == 1


def test_saved_area_shows_placeholders_not_wrong_prices(built):
    head = page(built, "/en/").split("</head>")[0]
    assert "area-loading" in head and 'localStorage.getItem("area")' in head
    assert ".area-loading #home-sections .p" in CSS_NO_COMMENTS


# ---------- my shops ----------

def test_shop_file_holds_each_shops_own_published_price(built):
    d = json.loads((built / "data" / "shops" / "perak.json").read_text())
    assert d["state"] == "Perak"
    x = d["shops"]["99"]
    assert x["n"] == "<script>alert(1)</script>KEDAI X"  # data, escaped where it's shown (textContent)
    assert x["tb"] == "Pasar Basah" and x["te"] == "Wet Market" and x["d"] == "Kinta"
    assert x["i"] == {"1": [6.99, 4, None, None]}  # a folder from before v1.3: no latest price
    assert set(d["shops"]) == {"99", "10", "11", "12", "13", "14"}


def test_my_shops_page_in_both_languages(built):
    en = page(built, "/en/my-shops/")
    ms = page(built, "/ms/kedai-saya/")
    assert 'id="ms-app"' in en and 'id="items-index"' in en
    idx = json.loads(re.search(r'<script type="application/json" id="items-index">(.*?)</script>', ms, re.S).group(1))
    assert idx["1"] == ["Ayam Bersih - Standard", "1kg", "/ms/barangan/1-ayam-bersih-standard/", "Barangan Segar", 0]
    assert 'href="/ms/kedai-saya/"' in en  # the language switch goes to the BM page


def test_every_ranked_shop_row_can_be_saved(built):
    s = page(built, "/en/items/1-whole-dressed-chicken-standard/perak/")
    stars = re.findall(r'<button type="button" class="star js-only" data-shop="(\d+)" data-state="([a-z-]*)"', s)
    assert ("99", "perak") in stars and len(stars) >= 6


def test_language_switch_shows_en_and_bm(built):
    en, ms = page(built, "/en/"), page(built, "/ms/")
    assert '<span class="cur" aria-current="true">EN</span>' in en and '>BM</a>' in en
    assert '<span class="cur" aria-current="true">BM</span>' in ms and '>EN</a>' in ms


# ---------- Title Case for names (Aiman, 2026-12-14) ----------

@pytest.mark.parametrize("name, lang, shown", [
    ("AYAM BERSIH - STANDARD", "ms", "Ayam Bersih - Standard"),
    ("TELUR AYAM GRED A (BERAT 65.0 GM HINGGA 69.9 GM SEBIJI)", "ms", "Telur Ayam Gred A (Berat 65.0 gm hingga 69.9 gm Sebiji)"),
    ("KRIMER MANIS BERVITAMIN CAP F&N", "ms", "Krimer Manis Bervitamin Cap F&N"),
    ("JEM STRAWBERI LADY'S CHOICE", "ms", "Jem Strawberi Lady's Choice"),
    ("FUMAKILLA D1 (LINGKARAN NYAMUK) - 1 X 10'S", "ms", "Fumakilla D1 (Lingkaran Nyamuk) - 1 X 10's"),
    ("MILO 3 IN 1 (PAKET) - ORIGINAL", "ms", "Milo 3 in 1 (Paket) - Original"),
    ("Chicken eggs grade A (weight 65.0 g to 69.9 g each)", "en", "Chicken Eggs Grade A (Weight 65.0 g to 69.9 g Each)"),
    ("Drypers DryPantz", "en", "Drypers DryPantz"),
    ("NGP wheat flour (packed, Sauh brand)", "en", "NGP Wheat Flour (Packed, Sauh Brand)"),
    ("Mini market", "en", "Mini Market"),
])
def test_title_case_changes_only_capitals(name, lang, shown):
    out = site.title_case(name, lang)
    assert out == shown and out.lower() == name.lower()


def test_names_on_pages_are_title_case_and_official_name_is_kept(built):
    ms = text(page(built, "/ms/barangan/1-ayam-bersih-standard/perak/"))
    assert "Ayam Bersih - Standard" in ms and "Nama rasmi (BM): AYAM BERSIH - STANDARD" in ms
    en = text(page(built, "/en/items/1-whole-dressed-chicken-standard/"))
    assert "Whole Dressed Chicken - Standard" in en and "Fresh Groceries" in en


def test_pages_load_css_and_script_by_fingerprint(built):
    # a changed file gets a new address, so browsers never keep running an old copy (found 2026-12-14:
    # the ☾ switch and "Remove all" didn't work in a browser that kept the old site.js)
    import hashlib
    html = page(built, "/en/")
    for name in ("site.css", "site.js", "islands.js"):
        v = hashlib.sha256((ROOT / "site" / "static" / name).read_bytes()).hexdigest()[:10]
        assert f'/static/{name}?v={v}"' in html
    assert 'href="/static/site.css"' not in html and 'src="/static/site.js"' not in html


def test_my_shops_page_can_list_every_item_of_a_shop(built):
    # "All N items at this shop": each item in the page's index carries its group, in the home page's order
    html = page(built, "/en/my-shops/")
    idx = json.loads(re.search(r'id="items-index">(.*?)</script>', html, re.S).group(1))
    name, unit, url, group, order = idx["1"]
    assert url == "/en/items/1-whole-dressed-chicken-standard/" and group == "Fresh Groceries" and order == 0
    i18n = json.loads(re.search(r'id="i18n">(.*?)</script>', page(built, "/ms/kedai-saya/"), re.S).group(1))
    assert i18n["shop_all_items"] == "Semua {n} barangan di kedai ini"



# ---------- everyday items: the rule (Aiman chose rule C, 2026-12-14) ----------

def everyday_inputs(**kw):
    base = dict(weights={"fish": 2.0, "meat": 1.8, "rice": 0.8, "oil": 0.6, "sugar": 0.1, "care": 3.2},
                classes={1: "fish", 2: "fish", 3: "meat", 4: "rice", 5: "oil", 6: "oil", 7: "sugar", 8: "sugar", 9: "care"},
                controlled={6: 2.50, 7: 2.85, 8: 2.95})
    base.update(kw)
    return site.EverydayInputs(**base)


def nat(n, conf="normal", states=16):
    return {"n_shops": n, "confidence": conf, "states": states}


def test_everyday_takes_the_biggest_spending_kinds_one_item_each_sold_in_most_shops():
    items = {1: nat(900), 2: nat(1200), 3: nat(1100), 4: nat(900), 5: nat(1300), 6: nat(800), 9: nat(1500)}
    got = site.choose_everyday(items, everyday_inputs(), count=4, min_states=12, skip={"care"})
    assert [e["code"] for e in got] == [2, 3, 4, 5]  # most spent on first; 2 beats 1 on shops; count kept
    assert [e["weight"] for e in got] == [2.0, 1.8, 0.8, 0.6]


def test_everyday_never_chooses_goods_with_a_price_fixed_by_kpdn():
    # 6 (oil), 7 and 8 (sugar) are price-controlled: shown in their own box, not here
    items = {5: nat(300), 6: nat(5000), 7: nat(1900), 8: nat(600)}
    got = [e["code"] for e in site.choose_everyday(items, everyday_inputs(), count=12, min_states=12, skip=set())]
    assert got == [5]  # oil's kind is filled by the uncontrolled item; sugar's kind has none left


def test_everyday_skips_personal_care_and_items_without_a_solid_number():
    items = {9: nat(5000), 1: nat(900, conf="low"), 2: nat(1200, states=11), 3: nat(1100)}
    got = [e["code"] for e in site.choose_everyday(items, everyday_inputs(), count=12, min_states=12, skip={"care"})]
    assert got == [3]


def test_everyday_config_files_agree_with_each_other():
    inp = site.load_everyday()
    unknown = {c: sub for c, sub in inp.classes.items() if sub != "none" and sub not in inp.weights}
    assert not unknown
    assert inp.controlled and all(c in inp.classes for c in inp.controlled)
    assert inp.controlled == {918: 2.50, 1589: 2.85, 1590: 2.95}  # checked against KPDN and the data, 2026-12-14


def test_build_warns_when_a_fixed_price_stops_matching(published, tmp_path, capsys):
    site.build(out=tmp_path / "site", publish=published, config=CONFIG,
               config_dir=write_everyday_config(tmp_path / "config", controlled="1,Chicken,7.00"))
    assert "item 1 is listed as price-controlled at RM7.00 but its median price is RM8.90" in capsys.readouterr().err


def test_national_page_explains_shops_are_ranked_by_state_not_too_few(built):
    # rankings exist only per state and district (summaries.RANK_LEVELS), so "fewer than 5 shops"
    # would be wrong on the all-Malaysia page (found 2026-12-14: 915 shops, "fewer than 5")
    en = page(built, "/en/items/1-whole-dressed-chicken-standard/")
    main = en[en.index('data-level="national"'): en.index('id="areas"')]
    assert "Shops are ranked within each state and district" in main and 'href="#areas"' in main
    assert "Fewer than 5 shops" not in main
    assert "Pilih negeri" in page(built, "/ms/barangan/1-ayam-bersih-standard/")


# ---------- contract v1.3: shop types, latest shop price, basket ----------

@pytest.fixture
def built_v13(published, tmp_path) -> Path:
    """The same folder as published after v1.3: a shop-type table and latest prices in the ranking."""
    v = published / "v" / "2026-12-13"
    con = duckdb.connect()
    table(con, v / "item_prices_by_type.parquet",
          "as_of DATE, window_start DATE, window_end DATE, level VARCHAR, state VARCHAR, district VARCHAR, "
          "shop_type VARCHAR, item_code BIGINT, n_shops BIGINT, n_reports BIGINT, median_price DOUBLE, p25 DOUBLE, "
          "p75 DOUBLE, confidence VARCHAR",
          [(AS_OF, W0, W1, "national", None, None, "Kedai Runcit", 1, 15, 60, 8.5, 8.0, 9.0, "normal"),
           (AS_OF, W0, W1, "national", None, None, "Pasar Basah", 1, 6, 24, 10.0, 9.5, 10.5, "low"),
           (AS_OF, W0, W1, "national", None, None, "Hypermarket", 1, 3, 12, None, None, None, "none"),
           (AS_OF, W0, W1, "state", "Perak", None, "Kedai Runcit", 1, 5, 20, 8.6, 8.1, 9.1, "low")])
    table(con, v / "shop_rankings.parquet",
          "as_of DATE, level VARCHAR, state VARCHAR, district VARCHAR, item_code BIGINT, premise_code BIGINT, "
          "shop_price DOUBLE, n_reports BIGINT, rank BIGINT, n_ranked BIGINT, latest_price DOUBLE, latest_date DATE",
          [(AS_OF, "state", "Perak", None, 1, 99, 6.99, 4, 1, 12, 6.49, date(2026, 12, 12))] +
          [(AS_OF, "state", "Perak", None, 1, 10 + i, 7.0 + i, 26, 2 + i, 12, 7.0 + i, AS_OF) for i in range(5)])
    con.close()
    out = tmp_path / "site13"
    site.build(out=out, publish=published, config=CONFIG, config_dir=write_everyday_config(tmp_path / "config13"))
    return out


def test_shop_types_table_on_national_and_state_cards_only_when_there_is_something_to_compare(built_v13):
    en = page(built_v13, "/en/items/1-whole-dressed-chicken-standard/")
    card = en[en.index('data-level="national"'): en.index('id="areas"')]
    rows = re.findall(r"<tr><td>(.*?)</td><td class=\"num\">(.*?)</td><td class=\"num\">(\d+)</td></tr>", card, re.S)
    assert [(n, text(p), k) for n, p, k in rows] == [("Sundry Shop", "RM8.50", "15"), ("Wet Market", "RM10.00 ⚠", "6"),
                                                     ("Hypermarket", "too few shops", "3")]  # cheapest first, none last
    assert "By type of shop" in card and "not a promise for any one shop" in card
    perak = page(built_v13, "/en/items/1-whole-dressed-chicken-standard/perak/")
    assert "By type of shop" not in perak  # one type with a number: nothing to compare
    ms = page(built_v13, "/ms/barangan/1-ayam-bersih-standard/")
    assert "Mengikut jenis kedai" in ms and "Kedai Runcit" in ms
    assert "By type of shop: Sundry Shop RM8.50" in en  # Copy for AI
    csv_text = (built_v13 / "data" / "items" / "1-shop-types.csv").read_text()
    assert "national,,Kedai Runcit,1" in csv_text and csv_text.startswith('"# Source: PriceCatcher')


def test_cheapest_shops_show_the_latest_price_with_its_date_only_when_it_differs(built_v13):
    perak = text(page(built_v13, "/en/items/1-whole-dressed-chicken-standard/perak/"))
    assert "4 price reports · price at the shop on 12 Dec: RM6.49 RM6.99" in perak
    assert "26 price reports · price at the shop" not in perak  # latest equals the 28-day price: nothing extra
    assert "RM6.99, 4 price reports; price at the shop on 12 Dec: RM6.49" in perak  # Copy for AI
    assert "harga di kedai pada 12 Dis: RM6.49" in text(page(built_v13, "/ms/barangan/1-ayam-bersih-standard/perak/"))
    d = json.loads((built_v13 / "data" / "shops" / "perak.json").read_text())
    assert d["shops"]["99"]["i"]["1"] == [6.99, 4, 6.49, "2026-12-12"]
    assert d["shops"]["10"]["i"]["1"] == [7.0, 26, None, None]


def test_basket_text_and_month_names_reach_the_page_script(built_v13):
    i18n = json.loads(re.search(r'id="i18n">(.*?)</script>', page(built_v13, "/ms/"), re.S).group(1))
    assert i18n["months"][11] == "Dis" and "{total}" in i18n["basket_total"] and "{items}" in i18n["basket_missing"]
    home = page(built_v13, "/en/")
    assert 'id="basket"' in home and ".area-loading #basket" in CSS_NO_COMMENTS


def test_a_test_address_keeps_search_engines_out(built, published, tmp_path):
    assert "Allow: /" in (built / "robots.txt").read_text()  # the default: open to search engines
    out = tmp_path / "site_test_address"
    site.build(out=out, publish=published, config=CONFIG | {"search_engines": False},
               config_dir=write_everyday_config(tmp_path / "config2"))
    robots = (out / "robots.txt").read_text()
    assert "Disallow: /" in robots and "\nAllow" not in robots


def test_methods_page_invites_reuse_and_explains_the_v13_numbers(built):
    s = text(page(built, "/en/methods/"))
    assert "Use this data" in s and "Journalists" in s and "PriceCatcher (KPDN) via data.gov.my, CC BY 4.0" in s
    assert "median price is RM9.00" in s and "about RM8.14" in s  # the one-shop-one-vote example
    assert "By type of shop" in s and "price at the shop on the last day" in s and "Your list's total" in s
    assert "what is a median?" in s and "you get RM10.00" in s  # the definition, with its worked example
    ms = text(page(built, "/ms/methods/"))
    assert "apa itu median?" in ms
    raw = page(built, "/en/")
    nav = raw[raw.index("<nav>"):raw.index("</nav>")]
    foot = raw[raw.index('<footer'):]
    assert "/en/status/" not in nav and 'href="/en/status/"' in foot  # Data status lives in the footer


def test_public_sans_is_served_from_the_site_with_its_licence(built):
    css = (built / "static" / "site.css").read_text()
    for w in ("Regular", "SemiBold", "Bold"):
        assert (built / "static" / "fonts" / f"PublicSans-{w}.woff2").stat().st_size > 20_000
        assert f'url("/static/fonts/PublicSans-{w}.woff2")' in css
    assert "SIL Open Font License" in (built / "static" / "fonts" / "OFL.txt").read_text()
    assert 'font: var(--fs-base)/1.5 "Public Sans", system-ui' in css  # the phone's font fills in symbols
    pages = [page(built, "/en/"), css]
    assert not any("fonts.googleapis" in p or "fonts.gstatic" in p for p in pages)  # no third party


def test_every_item_row_can_go_into_my_list_so_search_results_can_too(built):
    s = page(built, "/en/")
    rows = s[s.index('id="all-items"'):]
    rows = rows[:rows.index("</ul>")]
    assert rows.count("<li ") == rows.count('class="heart js-only"') > 0


def test_the_main_address_reads_the_saved_language_as_site_js_saves_it(built):
    s = (built / "index.html").read_text()
    assert 'JSON.parse(localStorage.getItem("lang")' in s


def test_the_other_language_page_starts_loading_when_the_switch_is_touched(built):
    s = page(built, "/en/")
    rules = re.search(r'<script type="speculationrules">(.*?)</script>', s, re.S)
    assert rules and json.loads(rules.group(1))["prerender"][0]["where"] == {"selector_matches": ".langs a"}


TRAP = '=HYPERLINK("http://bad")</script><script>alert(1)</script>'


def test_text_from_the_source_can_never_run_as_code_or_a_formula(published, tmp_path):
    """An item name from the source carrying a script tag and a spreadsheet formula: it must stay text
    in the pages, in the JSON blocks and in the CSV downloads."""
    v = published / "v" / "2026-12-13"
    con = duckdb.connect()
    con.execute(f"COPY (SELECT * REPLACE (CASE WHEN item_code = 1 THEN $trap ELSE item_en END AS item_en) "
                f"FROM '{v / 'items.parquet'}') TO '{tmp_path / 'items.parquet'}' (FORMAT parquet)", {"trap": TRAP})
    shutil.copy(tmp_path / "items.parquet", v / "items.parquet")
    out = tmp_path / "site"
    site.build(out=out, publish=published, config=CONFIG, config_dir=write_everyday_config(tmp_path / "config"))
    for f in out.rglob("*.html"):
        s = f.read_text()
        assert "<script>alert(1)</script>" not in s, f
        for block in re.findall(r'<script type="application/json"[^>]*>(.*?)</script>', s, re.S):
            json.loads(block)  # every data block is still whole, valid JSON
    rows = list(csv.reader((out / "data" / "items" / "1.csv").open()))
    names = {r[8] for r in rows[2:]}
    assert names == {"'" + TRAP}  # a leading apostrophe: plain text in a spreadsheet


def test_csv_cells_and_script_json_are_safe():
    assert site.csv_cell("=1+1") == "'=1+1" and site.csv_cell("@SUM(A1)") == "'@SUM(A1)"
    assert site.csv_cell("Chicken") == "Chicken" and site.csv_cell(-0.05) == -0.05 and site.csv_cell(None) == ""
    s = site.script_json({"x": "</script>&<b>"})
    assert "<" not in s and ">" not in s and "&" not in s and json.loads(s) == {"x": "</script>&<b>"}


def test_security_headers_allow_only_our_own_scripts(built):
    h = (built / "_headers").read_text()
    csp = re.search(r"Content-Security-Policy: (.*)", h).group(1)
    for rule in ("default-src 'self'", "object-src 'none'", "frame-ancestors 'none'", "base-uri 'none'"):
        assert rule in csp
    assert "unsafe-inline" not in csp and "unsafe-eval" not in csp and "http" not in csp.replace("upgrade-insecure-requests", "")
    for k in ("X-Content-Type-Options: nosniff", "X-Frame-Options: DENY", "Referrer-Policy", "Strict-Transport-Security"):
        assert k in h
    # every inline script that runs on any page is allowed by its exact hash, and nothing else is
    allowed = set(re.findall(r"'sha256-[^']+'", csp))
    assert allowed == set(site.inline_script_hashes(built)) and len(allowed) >= 3


# ---------- Base UI islands (Aiman, 2026-12-19; site/ui/) ----------

def test_base_ui_islands_upgrade_native_controls_that_still_work_alone(built):
    """islands.js lays Base UI controls over native ones; the native ones stay in the page, so the
    page still works if the bundle fails to load, and site.js keeps a fallback for each dialog."""
    head = page(built, "/en/").split("</head>")[0]
    assert head.index("/static/site.js?v=") < head.index("/static/islands.js?v=")  # site.js first
    assert '<select id="district-pick" data-ui="select"' in page(built, "/en/items/1-whole-dressed-chicken-standard/perak/")
    assert '<select id="ms-state" data-ui="select">' in page(built, "/en/my-shops/")
    js = (ROOT / "site" / "static" / "site.js").read_text()
    assert "window.HT.confirm" in js and "window.confirm(message)" in js  # page dialog, else the browser's
    assert "window.HT.openArea" in js and "form.hidden = !form.hidden" in js
    i18n = json.loads(re.search(r'id="i18n">(.*?)</script>', page(built, "/ms/"), re.S).group(1))
    assert i18n["cancel"] == "Batal" and i18n["remove_all"] == "Buang semua"
    assert (built / "static" / "islands.js").exists()


def test_no_emoji_as_decoration():
    """Design (unslop-ui, Aiman 2026-12-19): no emoji as icons. The 📍 became an inline SVG pin."""
    for f in [*(ROOT / "site" / "templates").glob("*.html"), ROOT / "site" / "static" / "site.js", ROOT / "site" / "strings.csv"]:
        assert not re.search("[\U0001F300-\U0001FAFF]", f.read_text()), f.name

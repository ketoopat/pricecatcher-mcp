"""Phase 6 website: text checks, display rules, and a build on a tiny published folder."""

from __future__ import annotations

import csv
import html
import json
import re
from datetime import date
from pathlib import Path

import duckdb
import pytest

from pricecatcher import site
from pricecatcher.site import SiteError, Strings, clean_text, fmt_date, money, pct, slugify

ROOT = Path(__file__).resolve().parents[1]
AS_OF = date(2026, 12, 13)
W0, W1 = date(2026, 11, 16), date(2026, 12, 13)
CONFIG = {"site_url": "https://example.test", "repo_url": "https://example.test/code"}


# ---------- interface text (also the CI check that every key has both languages) ----------

def test_real_interface_text_is_complete():
    s = Strings.load(ROOT / "glossary" / "terms.csv", ROOT / "site" / "strings.csv")
    assert s.problems() == []


def test_every_status_label_exists():
    s = Strings.load(ROOT / "glossary" / "terms.csv", ROOT / "site" / "strings.csv")
    for status in ("pass", "warn", "hold", "info", "fail"):
        assert f"status_{status}" in s.text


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
        {"name": "source_stale", "kind": "warn", "status": "WARN", "summary": "data is 4 days old"},
        {"name": "values", "kind": "block", "status": "FAIL", "summary": "a price is zero"}]}))
    (v / "verify.json").write_text(json.dumps({"ok": True}))
    (pub / "latest.json").write_text(json.dumps({"version": "2026-12-13", "data_as_of": "2026-12-13",
                                                 "pinned": False, "pointed_at": "2026-12-13T13:01:06Z"}))
    return pub


@pytest.fixture
def built(published, tmp_path) -> Path:
    out = tmp_path / "site"
    site.build(out=out, publish=published, config=CONFIG)
    return out


def page(out: Path, path: str) -> str:
    return (out / path.strip("/") / "index.html").read_text()


def text(s: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", s)).split())


def section(s: str, anchor: str) -> str:
    start = s.index(f'id="{anchor}"')
    end = s.find('<section class="district">', start)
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
    assert "RM" not in hulu
    assert "Not enough data (3 shops). Try Perak." in hulu
    kinta = text(section(s, "kinta"))
    assert "RM7.99" in kinta and "Low confidence" in kinta


def test_low_and_normal_confidence_are_labelled(built):
    nat = text(page(built, "/en/items/1-whole-dressed-chicken-standard/"))
    assert "RM8.90" in nat and "Normal confidence" in nat
    st = text(page(built, "/en/items/1-whole-dressed-chicken-standard/perak/"))
    assert "RM8.72" in st and "Low confidence" in st


def test_trends_round_for_display_only(built):
    nat = text(page(built, "/en/items/1-whole-dressed-chicken-standard/"))
    assert "0.0% vs previous 28 days" in nat and "-0.0%" not in nat
    assert "+2.8% vs a year ago (same 18 shops)" in nat
    kinta = text(section(page(built, "/en/items/1-whole-dressed-chicken-standard/perak/"), "kinta"))
    assert "Not enough matching shops" in kinta  # 2 matched shops: no trend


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


def test_status_page(built):
    s = text(page(built, "/ms/status/"))
    assert "Lulus" in s and "source_stale" in s and "amaran" in s and "gagal" in s
    raw = page(built, "/en/status/")
    assert '<td class="bad">fail</td>' in raw and '<td class="warn">warning</td>' in raw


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

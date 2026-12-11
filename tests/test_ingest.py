"""Tests for Phase 1 ingest, against a local web server with small fake files."""

from __future__ import annotations

import functools
import json
import stat
import threading
from datetime import datetime, timedelta, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import duckdb
import pytest

from pricecatcher import ingest

NOW = datetime(2026, 12, 12, 13, 0, tzinfo=timezone.utc)  # 21:00 MYT, fetches 2026-11 and 2026-12

NOV = [("2026-11-30", 1, 1, 9.5), ("2026-11-30", 2, 1, 9.9)]
DEC = [
    ("2026-12-01", 1, 1, 9.6), ("2026-12-01", 2, 1, 9.8),
    ("2026-12-11", 1, 1, 9.7), ("2026-12-11", 2, 1109, 14.5),
]


# ---------- fake source ----------

class Handler(SimpleHTTPRequestHandler):
    truncate: set[str] = set()

    def log_message(self, *args):  # keep test output quiet
        pass

    def do_GET(self):
        name = self.path.lstrip("/")
        if name in self.truncate:
            body = (Path(self.directory) / name).read_bytes()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body[: len(body) // 2])  # cut off halfway
            return
        super().do_GET()


@pytest.fixture
def source(tmp_path):
    root = tmp_path / "source"
    root.mkdir()
    Handler.truncate = set()
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Handler, directory=str(root)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    write_prices(root / "pricecatcher_2026-11.parquet", NOV)
    write_prices(root / "pricecatcher_2026-12.parquet", DEC)
    write_lookup(root / "lookup_item.parquet", "item_code", [(1, "AYAM"), (1109, "TELUR")])
    write_lookup(root / "lookup_premise.parquet", "premise_code", [(1, "KEDAI A"), (2, "KEDAI B")])
    yield root, f"http://127.0.0.1:{server.server_port}/"
    server.shutdown()


@pytest.fixture(autouse=True)
def no_retry_wait(monkeypatch):
    monkeypatch.setattr(ingest, "RETRY_DELAY_S", 0)


def write_prices(path: Path, rows) -> None:
    con = duckdb.connect()
    con.execute("CREATE TABLE t (date DATE, premise_code BIGINT, item_code BIGINT, price DOUBLE)")
    con.executemany("INSERT INTO t VALUES (?, ?, ?, ?)", rows)
    path.unlink(missing_ok=True)
    con.execute(f"COPY t TO '{path}' (FORMAT parquet)")
    con.close()


def write_lookup(path: Path, key: str, rows) -> None:
    con = duckdb.connect()
    con.execute(f"CREATE TABLE t ({key} BIGINT, name VARCHAR)")
    con.executemany("INSERT INTO t VALUES (?, ?)", rows)
    path.unlink(missing_ok=True)
    con.execute(f"COPY t TO '{path}' (FORMAT parquet)")
    con.close()


def manifest(raw: Path) -> list[dict]:
    return ingest.read_jsonl(raw / "manifest.jsonl")


def checks(report) -> list[tuple[str, str]]:
    return sorted((w["check"], w.get("date", "")) for w in report["warnings"])


# ---------- what gets stored ----------

def test_first_run_stores_untouched_copies_with_full_manifest(source, tmp_path):
    root, url = source
    raw = tmp_path / "raw"
    report = ingest.run(raw, base_url=url, now=NOW)

    assert report["errors"] == [] and report["warnings"] == []
    entries = manifest(raw)
    assert [e["name"] for e in entries] == [
        "pricecatcher_2026-11", "pricecatcher_2026-12", "lookup_item", "lookup_premise"]
    for e in entries:
        stored = raw / e["stored_path"]
        source_file = root / f"{e['name']}.parquet"
        # The stored copy is byte-for-byte the downloaded file, and the manifest says so.
        assert ingest.sha256_file(stored) == e["sha256"] == ingest.sha256_file(source_file)
        assert e["size_bytes"] == stored.stat().st_size
        assert e["source_url"] == f"{url}{e['name']}.parquet"
        assert e["last_modified"] and e["fetched_at"]
        assert stored.stat().st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH) == 0  # read-only
    dec = entries[1]
    assert (dec["row_count"], dec["min_date"], dec["max_date"]) == (4, "2026-12-01", "2026-12-11")
    assert entries[2]["row_count"] == 2
    assert not (raw / ".tmp").exists() or not any((raw / ".tmp").iterdir())


def test_unchanged_price_file_is_not_copied_again_but_lookups_are(source, tmp_path):
    _, url = source
    raw = tmp_path / "raw"
    ingest.run(raw, base_url=url, now=NOW)
    report = ingest.run(raw, base_url=url, now=NOW + timedelta(days=1))

    assert report["errors"] == [] and report["warnings"] == []
    first, second = manifest(raw)[:4], manifest(raw)[4:]
    for a, b in zip(first[:2], second[:2]):  # price files
        assert b["new_copy"] is False and b["same_as_previous"] is True
        assert b["stored_path"] == a["stored_path"]
    assert len(list((raw / "pricecatcher_2026-12").iterdir())) == 1
    for name in ingest.LOOKUPS:  # a dated lookup copy every run, as PLAN.md requires
        assert len(list((raw / name).iterdir())) == 2
    assert all(b["same_as_previous"] for b in second[2:])


def test_never_overwrites_a_raw_file(source, tmp_path):
    _, url = source
    raw = tmp_path / "raw"
    ingest.run(raw, base_url=url, now=NOW)
    before = {p: p.read_bytes() for p in raw.rglob("*.parquet")}
    report = ingest.run(raw, base_url=url, now=NOW)  # same stamp: lookup copies would collide

    assert {e["file"] for e in report["errors"]} == set(ingest.LOOKUPS)
    assert all("refusing to overwrite" in e["error"] for e in report["errors"])
    assert {p: p.read_bytes() for p in raw.rglob("*.parquet")} == before


# ---------- restatement check ----------

def test_a_new_day_is_not_a_warning(source, tmp_path):
    root, url = source
    raw = tmp_path / "raw"
    ingest.run(raw, base_url=url, now=NOW)
    write_prices(root / "pricecatcher_2026-12.parquet", DEC + [("2026-12-12", 1, 1, 9.9)])
    report = ingest.run(raw, base_url=url, now=NOW + timedelta(days=1))

    assert report["warnings"] == []
    assert manifest(raw)[-3]["new_copy"] is True


def test_changed_past_price_is_flagged_as_restated(source, tmp_path):
    root, url = source
    raw = tmp_path / "raw"
    ingest.run(raw, base_url=url, now=NOW)
    changed = [r if r[0] != "2026-12-01" or r[1] != 1 else ("2026-12-01", 1, 1, 6.0) for r in DEC]
    write_prices(root / "pricecatcher_2026-12.parquet", changed)
    report = ingest.run(raw, base_url=url, now=NOW + timedelta(days=1))

    assert checks(report) == [("restated", "2026-12-01")]
    w = report["warnings"][0]
    assert (w["rows_before"], w["rows_after"]) == (2, 2)
    # Seen once: the next run with the same data raises nothing.
    assert ingest.run(raw, base_url=url, now=NOW + timedelta(days=2))["warnings"] == []


def test_extra_rows_on_latest_day_are_late_reports(source, tmp_path):
    root, url = source
    raw = tmp_path / "raw"
    ingest.run(raw, base_url=url, now=NOW)
    write_prices(root / "pricecatcher_2026-12.parquet", DEC + [("2026-12-11", 3, 1, 9.9)])
    report = ingest.run(raw, base_url=url, now=NOW + timedelta(days=1))

    assert checks(report) == [("late_reports", "2026-12-11")]
    assert report["warnings"][0]["rows_after"] == 3


def test_removed_day_is_flagged_once(source, tmp_path):
    root, url = source
    raw = tmp_path / "raw"
    ingest.run(raw, base_url=url, now=NOW)
    write_prices(root / "pricecatcher_2026-12.parquet", [r for r in DEC if r[0] != "2026-12-01"])
    report = ingest.run(raw, base_url=url, now=NOW + timedelta(days=1))
    assert checks(report) == [("day_removed", "2026-12-01")]

    write_prices(root / "pricecatcher_2026-12.parquet",
                 [r for r in DEC if r[0] != "2026-12-01"] + [("2026-12-12", 1, 1, 9.9)])
    assert ingest.run(raw, base_url=url, now=NOW + timedelta(days=2))["warnings"] == []


def test_change_in_previous_month_after_it_ended_is_caught(source, tmp_path):
    root, url = source
    raw = tmp_path / "raw"
    ingest.run(raw, base_url=url, now=NOW)
    write_prices(root / "pricecatcher_2026-11.parquet", [NOV[0], ("2026-11-30", 2, 1, 99.0)])
    report = ingest.run(raw, base_url=url, now=NOW + timedelta(days=1))

    assert checks(report) == [("late_reports", "2026-11-30")]  # 30 Nov was that file's latest day
    assert report["warnings"][0]["file"] == "pricecatcher_2026-11"


# ---------- bad downloads ----------

def test_cut_off_download_fails_and_stores_nothing(source, tmp_path):
    _, url = source
    raw = tmp_path / "raw"
    Handler.truncate = {"lookup_item.parquet"}
    assert ingest.main(["--raw-dir", str(raw), "--base-url", url]) == 1  # exit code 1 on errors

    entry = next(e for e in manifest(raw) if e["name"] == "lookup_item")
    assert entry["status"] == "failed"
    assert "stored_path" not in entry
    assert not (raw / "lookup_item").exists()
    assert not any((raw / ".tmp").iterdir())


def test_file_that_is_not_parquet_fails_and_stores_nothing(source, tmp_path):
    root, url = source
    raw = tmp_path / "raw"
    (root / "lookup_premise.parquet").write_text("<html>Service unavailable</html>")
    report = ingest.run(raw, base_url=url, now=NOW)

    assert [e["file"] for e in report["errors"]] == ["lookup_premise"]
    assert not (raw / "lookup_premise").exists()


def test_missing_current_month_warns_but_missing_previous_month_errors(source, tmp_path):
    root, url = source
    raw = tmp_path / "raw"
    (root / "pricecatcher_2026-12.parquet").unlink()
    report = ingest.run(raw, base_url=url, now=NOW)
    assert report["errors"] == []
    assert checks(report) == [("not_published_yet", "")]

    (root / "pricecatcher_2026-11.parquet").unlink()
    report = ingest.run(raw, base_url=url, now=NOW + timedelta(days=1))
    assert [e["file"] for e in report["errors"]] == ["pricecatcher_2026-11"]


# ---------- dates ----------

@pytest.mark.parametrize("utc, expected", [
    (datetime(2026, 12, 12, 13, 0), ["2026-11", "2026-12"]),
    (datetime(2027, 1, 15, 13, 0), ["2026-12", "2027-01"]),            # year wrap
    (datetime(2026, 12, 31, 17, 0), ["2026-12", "2027-01"]),           # already 1 Jan 01:00 in Malaysia
    (datetime(2026, 12, 31, 15, 59), ["2026-11", "2026-12"]),          # still 31 Dec 23:59 in Malaysia
])
def test_months_follow_the_malaysian_date(utc, expected):
    assert ingest.months_to_fetch(utc.replace(tzinfo=timezone.utc)) == expected


def test_run_summary_is_written(source, tmp_path):
    _, url = source
    raw = tmp_path / "raw"
    report = ingest.run(raw, base_url=url, now=NOW)
    saved = json.loads((raw / "runs" / "2026-12-12T130000Z.json").read_text())
    assert saved["run_id"] == report["run_id"] == "2026-12-12T130000Z"
    assert len(saved["files"]) == 4

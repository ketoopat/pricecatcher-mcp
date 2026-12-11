"""Phase 1: download the source files and keep untouched copies.

What one run does:
  1. Downloads the previous and current month's price files, and both lookups.
  2. Checks each download is complete (byte count) and opens as Parquet.
  3. Stores an untouched, read-only copy. Files are never overwritten.
     - Lookups: a dated copy every run (history is lost if not saved).
     - Price files: a new copy only when the content changed (same SHA-256 = same file).
  4. Appends one manifest line per download.
  5. Restatement check: fingerprints each day's price rows. If a day that was
     already seen changes, it raises a warning.

Layout under the raw folder (default data/raw):
  <name>/<run-stamp>.parquet   untouched copies, e.g. lookup_item/2026-12-12T130000Z.parquet
  manifest.jsonl               one line per download (append-only)
  day_hashes.jsonl             fingerprint of each day's price rows (append-only)
  runs/<run-stamp>.json        summary of each run, with warnings and errors
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import duckdb

SOURCE_BASE = "https://storage.data.gov.my/pricecatcher/"
LOOKUPS = ("lookup_item", "lookup_premise")
MYT = ZoneInfo("Asia/Kuala_Lumpur")
USER_AGENT = "pricecatcher-pipeline/0.1"
RETRIES = 3
RETRY_DELAY_S = 2.0  # doubled after each failed attempt
CHUNK = 1 << 16

# Fingerprint of one day's rows. Every value is turned into text (nulls included,
# so a value turning null is still a change), rows are sorted, then hashed.
DAY_HASH_SQL = """
SELECT
  date::VARCHAR AS date,
  count(*) AS n_rows,
  sha256(string_agg(
    coalesce(premise_code::VARCHAR, 'NULL') || '|' ||
    coalesce(item_code::VARCHAR, 'NULL') || '|' ||
    coalesce(printf('%.6f', price), 'NULL'),
    chr(10) ORDER BY premise_code, item_code, price)) AS sha256
FROM read_parquet(?)
GROUP BY date
ORDER BY date
"""


class DownloadError(Exception):
    pass


class NotFound(DownloadError):
    pass


# ---------- small helpers ----------

def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _http_date_to_iso(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return _iso(parsedate_to_datetime(value))
    except (TypeError, ValueError):
        return None


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open() as f:
        return [json.loads(line) for line in f if line.strip()]


def append_jsonl(path: Path, records: list[dict]) -> None:
    if not records:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        for r in records:
            f.write(json.dumps(r, sort_keys=True) + "\n")
        f.flush()
        os.fsync(f.fileno())


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def months_to_fetch(now: datetime) -> list[str]:
    """Previous and current month, by the Malaysian calendar date."""
    d = now.astimezone(MYT).date()
    prev = date(d.year - 1, 12, 1) if d.month == 1 else date(d.year, d.month - 1, 1)
    return [f"{prev:%Y-%m}", f"{d:%Y-%m}"]


# ---------- download ----------

def _download_once(url: str, dest: Path, timeout: float) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    h = hashlib.sha256()
    size = 0
    with urllib.request.urlopen(req, timeout=timeout) as resp, dest.open("wb") as out:
        expected = resp.headers.get("Content-Length")
        while chunk := resp.read(CHUNK):
            h.update(chunk)
            out.write(chunk)
            size += len(chunk)
        headers = resp.headers
    if expected is not None and int(expected) != size:
        raise DownloadError(f"incomplete download: got {size} of {expected} bytes")
    return {
        "size_bytes": size,
        "sha256": h.hexdigest(),
        "last_modified": _http_date_to_iso(headers.get("Last-Modified")),
        "etag": headers.get("ETag"),
    }


def download(url: str, dest: Path, timeout: float = 60) -> dict:
    """Download url to dest, with retries. Raises NotFound on 404 (not retried)."""
    last: Exception | None = None
    for attempt in range(RETRIES):
        try:
            return _download_once(url, dest, timeout)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise NotFound(f"404 Not Found: {url}") from e
            last = e
        except (urllib.error.URLError, http.client.HTTPException, OSError, DownloadError) as e:
            last = e
        if attempt < RETRIES - 1:
            time.sleep(RETRY_DELAY_S * 2**attempt)
    raise DownloadError(f"{url}: {last}")


# ---------- inspect and store ----------

def parquet_stats(path: Path, kind: str) -> dict:
    """Row count (and date range for price files). Fails if the file isn't readable Parquet."""
    con = duckdb.connect()
    try:
        if kind == "prices":
            n, d0, d1 = con.execute(
                "SELECT count(*), min(date)::VARCHAR, max(date)::VARCHAR FROM read_parquet(?)",
                [str(path)],
            ).fetchone()
            return {"row_count": n, "min_date": d0, "max_date": d1}
        (n,) = con.execute("SELECT count(*) FROM read_parquet(?)", [str(path)]).fetchone()
        return {"row_count": n}
    finally:
        con.close()


def store(tmp: Path, raw_root: Path, name: str, stamp: str) -> Path:
    """Move a finished download into place, read-only. Never overwrites."""
    dest_dir = raw_root / name
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{stamp}.parquet"
    os.link(tmp, dest)  # raises FileExistsError rather than overwrite
    tmp.unlink()
    os.chmod(dest, 0o444)
    return dest


def latest_stored(manifest: list[dict], name: str) -> dict | None:
    for entry in reversed(manifest):
        if entry["name"] == name and entry["status"] == "ok":
            return entry
    return None


# ---------- restatement check ----------

def day_hashes(path: Path) -> list[dict]:
    con = duckdb.connect()
    try:
        rows = con.execute(DAY_HASH_SQL, [str(path)]).fetchall()
    finally:
        con.close()
    return [{"date": d, "n_rows": n, "sha256": h} for d, n, h in rows]


def check_days(raw_root: Path, name: str, path: Path, prev: dict | None, meta: dict) -> list[dict]:
    """Compare each day's fingerprint with the last one seen. Records changes, returns warnings.

    - a day seen before whose rows changed:
        "late_reports" if it was the latest day in the previous copy, else "restated"
    - a day seen before that is now missing: "day_removed"
    """
    log = raw_root / "day_hashes.jsonl"
    known: dict[str, dict] = {}
    for r in read_jsonl(log):
        if r["file"] == name:
            known[r["date"]] = r
    prev_max = prev.get("max_date") if prev else None

    records, warnings = [], []
    new = day_hashes(path)
    for d in new:
        k = known.get(d["date"])
        if k is not None and k["sha256"] == d["sha256"]:
            continue
        records.append({**d, "file": name, **meta})
        if k is not None:
            check = "late_reports" if d["date"] == prev_max else "restated"
            warnings.append({
                "check": check, "file": name, "date": d["date"],
                "rows_before": k["n_rows"], "rows_after": d["n_rows"],
            })
    new_dates = {d["date"] for d in new}
    for day, k in known.items():
        if day not in new_dates and k["sha256"] is not None:
            records.append({"date": day, "n_rows": 0, "sha256": None, "file": name, **meta})
            warnings.append({
                "check": "day_removed", "file": name, "date": day,
                "rows_before": k["n_rows"], "rows_after": 0,
            })
    append_jsonl(log, records)
    return warnings


# ---------- one run ----------

def run(raw_root: Path, base_url: str = SOURCE_BASE, now: datetime | None = None,
        months: list[str] | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    stamp = now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H%M%SZ")
    current_month = months_to_fetch(now)[1]
    months = months or months_to_fetch(now)

    raw_root.mkdir(parents=True, exist_ok=True)
    tmp_dir = raw_root / ".tmp"
    tmp_dir.mkdir(exist_ok=True)
    manifest_path = raw_root / "manifest.jsonl"
    manifest = read_jsonl(manifest_path)

    report: dict = {"run_id": stamp, "started_at": _iso(now), "files": [], "warnings": [], "errors": []}
    targets = [(f"pricecatcher_{m}", "prices") for m in months] + [(n, "lookup") for n in LOOKUPS]

    for name, kind in targets:
        url = f"{base_url}{name}.parquet"
        entry: dict = {"run_id": stamp, "name": name, "kind": kind, "source_url": url,
                       "fetched_at": _iso(datetime.now(timezone.utc))}
        tmp = tmp_dir / f"{name}.{stamp}.part"
        try:
            try:
                entry.update(download(url, tmp))
                entry.update(parquet_stats(tmp, kind))
            except NotFound as e:
                entry.update(status="failed", error=str(e))
                if kind == "prices" and name.endswith(current_month):
                    # Early in a month the source may not have published the file yet.
                    report["warnings"].append({"check": "not_published_yet", "file": name, "detail": str(e)})
                else:
                    report["errors"].append({"file": name, "error": str(e)})
                continue
            except (DownloadError, duckdb.Error) as e:
                entry.update(status="failed", error=f"{type(e).__name__}: {e}")
                report["errors"].append({"file": name, "error": entry["error"]})
                continue

            prev = latest_stored(manifest, name)
            entry["same_as_previous"] = bool(prev and prev["sha256"] == entry["sha256"])
            if kind == "prices" and entry["same_as_previous"]:
                # Unchanged price file: point at the copy we already have.
                entry.update(status="ok", stored_path=prev["stored_path"], new_copy=False)
            else:
                try:
                    dest = store(tmp, raw_root, name, stamp)
                except FileExistsError as e:
                    entry.update(status="failed", error=f"refusing to overwrite raw file: {e.filename}")
                    report["errors"].append({"file": name, "error": entry["error"]})
                    continue
                entry.update(status="ok", stored_path=str(dest.relative_to(raw_root)), new_copy=True)
                if kind == "prices":
                    meta = {"fetched_at": entry["fetched_at"], "source_sha256": entry["sha256"]}
                    try:
                        report["warnings"].extend(check_days(raw_root, name, dest, prev, meta))
                    except duckdb.Error as e:
                        report["errors"].append({"file": name, "error": f"restatement check failed: {e}"})
        finally:
            tmp.unlink(missing_ok=True)
            append_jsonl(manifest_path, [entry])
            manifest.append(entry)
            report["files"].append({k: entry.get(k) for k in (
                "name", "status", "new_copy", "row_count", "max_date", "sha256", "stored_path", "error")})

    report["finished_at"] = _iso(datetime.now(timezone.utc))
    runs = raw_root / "runs"
    runs.mkdir(exist_ok=True)
    (runs / f"{stamp}.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Download PriceCatcher files and keep untouched copies.")
    ap.add_argument("--raw-dir", type=Path, default=Path("data/raw"), help="where raw copies live (default data/raw)")
    ap.add_argument("--month", action="append", metavar="YYYY-MM",
                    help="fetch this month's price file instead of the previous + current month (repeatable)")
    ap.add_argument("--base-url", default=SOURCE_BASE, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    report = run(args.raw_dir, base_url=args.base_url, months=args.month)
    for f in report["files"]:
        if f["status"] == "ok":
            state = "new copy" if f["new_copy"] else "unchanged"
            extra = f", latest date {f['max_date']}" if f.get("max_date") else ""
            print(f"OK    {f['name']}: {f['row_count']:,} rows, {state}{extra}")
        else:
            print(f"FAIL  {f['name']}: {f['error']}")
    for w in report["warnings"]:
        print(f"WARN  {json.dumps(w, sort_keys=True)}")
    failed_files = {f["name"] for f in report["files"] if f["status"] != "ok"}
    for e in report["errors"]:
        if e["file"] not in failed_files:  # errors after a successful download, e.g. the day check
            print(f"ERROR {e['file']}: {e['error']}")
    print(f"Run summary: {args.raw_dir / 'runs' / (report['run_id'] + '.json')}")
    return 1 if report["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())

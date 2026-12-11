"""Shared test helpers: a local web server that plays data.gov.my, and Parquet writers."""

from __future__ import annotations

import csv
import functools
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import duckdb
import pytest

from pricecatcher import ingest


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
def serve(tmp_path):
    """An empty folder served over HTTP: (folder, base URL)."""
    root = tmp_path / "source"
    root.mkdir()
    Handler.truncate = set()
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Handler, directory=str(root)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield root, f"http://127.0.0.1:{server.server_port}/"
    server.shutdown()


@pytest.fixture(autouse=True)
def no_retry_wait(monkeypatch):
    monkeypatch.setattr(ingest, "RETRY_DELAY_S", 0)


def write_parquet(path: Path, columns: str, rows) -> None:
    """Write rows to Parquet. `columns` is a SQL column list, e.g. 'date DATE, price DOUBLE'."""
    # Rows go through a temporary CSV: much faster than inserting row by row.
    tmp = path.with_suffix(".rows.csv")
    with tmp.open("w", newline="") as f:
        w = csv.writer(f, quoting=csv.QUOTE_NONNUMERIC)
        for r in rows:
            w.writerow(["" if v is None else v for v in r])
    con = duckdb.connect()
    con.execute(f"CREATE TABLE t ({columns})")
    if rows:
        con.execute(f"COPY t FROM '{tmp}' (FORMAT csv, HEADER false, QUOTE '\"', NULLSTR '')")
    path.unlink(missing_ok=True)
    con.execute(f"COPY t TO '{path}' (FORMAT parquet)")
    con.close()
    tmp.unlink()


PRICE_COLUMNS = "date DATE, premise_code BIGINT, item_code BIGINT, price DOUBLE"


def write_prices(path: Path, rows) -> None:
    write_parquet(path, PRICE_COLUMNS, rows)

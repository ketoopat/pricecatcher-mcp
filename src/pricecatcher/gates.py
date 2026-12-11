"""Phase 2: quality gates. A bad load never reaches users.

Runs after an ingest run. Takes the newest good copy of each file that run was
about (the "candidates"), runs every check, and writes:

  data/quality/reports/<run-id>.json      every check's result
  data/quality/flags/<run-id>/*.parquet   flagged rows (decimal slips, suspicious low shop prices)
  data/quality/item_holds.jsonl           items held after a unit change (append-only)
  data/quality/accepted.json              the last load that passed every blocking check

Check kinds:
  block  a failure stops the load: accepted.json keeps pointing at the last good load
  hold   a failure holds one item (its trends stop) but the load goes ahead
  warn   reported, the load goes ahead
  info   reported for context only

Rules and thresholds come from docs/data-contract.md and PLAN.md Phase 2.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import duckdb

from pricecatcher.holiday_calendar import holiday_calendar
from pricecatcher.ingest import MYT, read_jsonl, append_jsonl
from pricecatcher.text import text_problems

WINDOW_DAYS = 28              # contract B3 / C2
MIN_SHOPS = 5                 # contract B4 / C5
SLIP_FACTOR = 20              # contract B6: a report >= 20x the state median price
# contract B6: a shop price <= 1/3 of the state median price (see check_outliers)
ORPHAN_ITEM_WARN = 0.025      # PLAN Phase 2: warn above 2.5% of a month's rows
STATE_DAY_DROP = 0.30         # a state-day below 30% of that state's usual daily shops
STATE_WINDOW_DROP = 0.80      # a state's 28-day shops below 80% of the previous 28 days
STALE_DAYS = 3                # contract C1: alert after 3 days with no new source data

EXPECTED_SCHEMA = {
    "prices": [("date", "DATE"), ("premise_code", "BIGINT"), ("item_code", "BIGINT"), ("price", "DOUBLE")],
    "lookup_item": [("item_code", "BIGINT"), ("item", "VARCHAR"), ("unit", "VARCHAR"),
                    ("item_group", "VARCHAR"), ("item_category", "VARCHAR")],
    "lookup_premise": [("premise_code", "BIGINT"), ("premise", "VARCHAR"), ("address", "VARCHAR"),
                       ("premise_type", "VARCHAR"), ("state", "VARCHAR"), ("district", "VARCHAR")],
}
LOOKUP_KEYS = {"lookup_item": "item_code", "lookup_premise": "premise_code"}
CATEGORY_COLUMNS = {"lookup_item": ["unit", "item_group", "item_category"],
                    "lookup_premise": ["premise_type", "state", "district"]}
SAMPLES = 10
# Prices are compared as floating point numbers. Rules say "or more" / "or less", so a value
# exactly on the line must count; this margin absorbs rounding (e.g. 8.7 / 3 vs 2.9).
EPS = 1e-9

DEFAULT_RELEASES = Path(__file__).resolve().parents[2] / "config" / "item_holds_released.csv"


@dataclass
class Check:
    name: str
    kind: str                     # block | hold | warn | info
    ok: bool
    summary: str
    count: int = 0
    samples: list = field(default_factory=list)

    @property
    def status(self) -> str:
        if self.ok:
            return "pass"
        return {"block": "FAIL", "hold": "HOLD", "warn": "WARN", "info": "INFO"}[self.kind]


# ---------- helpers ----------

def _q(path: Path) -> str:
    """A file path as a SQL string literal."""
    return "'" + str(path).replace("'", "''") + "'"


def _rows(con, sql: str, params=None, limit: int | None = SAMPLES) -> list[dict]:
    cur = con.execute(sql, params or [])
    cols = [d[0] for d in cur.description]
    rows = cur.fetchmany(limit) if limit else cur.fetchall()
    return [{c: (v.isoformat() if isinstance(v, (date, datetime)) else v) for c, v in zip(cols, r)} for r in rows]


def _scalar(con, sql: str, params=None):
    return con.execute(sql, params or []).fetchone()[0]


def _month_of(name: str) -> str:
    return name.removeprefix("pricecatcher_")


def _run_time(run_id: str) -> datetime:
    return datetime.strptime(run_id, "%Y-%m-%dT%H%M%SZ").replace(tzinfo=timezone.utc)


def _months_between(start: date, end: date) -> list[str]:
    months, d = [], date(start.year, start.month, 1)
    while d <= end:
        months.append(f"{d:%Y-%m}")
        d = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    return months


# ---------- picking files ----------

def latest_ok(manifest: list[dict], name: str, upto: int | None = None) -> dict | None:
    entries = manifest if upto is None else manifest[:upto]
    for e in reversed(entries):
        if e["name"] == name and e["status"] == "ok":
            return e
    return None


def previous_copy(manifest: list[dict], entry: dict) -> dict | None:
    """The newest good entry before `entry` for the same file that points at a different stored copy."""
    idx = next(i for i, e in enumerate(manifest) if e is entry)
    for e in reversed(manifest[:idx]):
        if e["name"] == entry["name"] and e["status"] == "ok" and e["stored_path"] != entry["stored_path"]:
            return e
    return None


# ---------- the checks ----------

class Gates:
    def __init__(self, raw: Path, quality: Path, run_id: str | None = None,
                 releases: Path | None = DEFAULT_RELEASES, overrides: Path | None = None):
        self.raw, self.quality, self.releases, self.overrides = raw, quality, releases, overrides
        runs = sorted((raw / "runs").glob("*.json"))
        if not runs:
            raise SystemExit(f"no ingest runs found in {raw / 'runs'}")
        run_path = raw / "runs" / f"{run_id}.json" if run_id else runs[-1]
        self.run = json.loads(run_path.read_text())
        self.run_id = self.run["run_id"]
        self.manifest = read_jsonl(raw / "manifest.jsonl")
        # Manifest entries up to and including this run.
        last = max(i for i, e in enumerate(self.manifest) if e["run_id"] == self.run_id)
        self.upto = last + 1
        self.names = [f["name"] for f in self.run["files"]]
        self.candidates = {n: latest_ok(self.manifest, n, self.upto) for n in self.names}
        self.checks: list[Check] = []
        self.con = duckdb.connect()
        self.flags_dir = quality / "flags" / self.run_id

    def add(self, *args, **kwargs) -> Check:
        c = Check(*args, **kwargs)
        self.checks.append(c)
        return c

    def path(self, entry: dict) -> Path:
        return self.raw / entry["stored_path"]

    @property
    def price_names(self) -> list[str]:
        return [n for n in self.names if n.startswith("pricecatcher_") and self.candidates.get(n)]

    # --- block: ingest and file shape ---

    def check_ingest(self) -> None:
        errors = self.run.get("errors", [])
        missing = [n for n, e in self.candidates.items() if e is None and n in LOOKUP_KEYS]
        self.add("ingest", "block", not errors and not missing,
                 "all downloads succeeded" if not errors else f"ingest reported {len(errors)} error(s)",
                 len(errors) + len(missing), errors + [{"file": n, "error": "no good copy"} for n in missing])

    def check_schema(self) -> bool:
        bad = []
        for name, entry in self.candidates.items():
            if entry is None:
                continue
            expected = EXPECTED_SCHEMA["prices" if name.startswith("pricecatcher_") else name]
            got = [(r[0], r[1]) for r in self.con.execute(
                f"SELECT column_name, column_type FROM (DESCRIBE SELECT * FROM read_parquet({_q(self.path(entry))}))"
            ).fetchall()]
            if got != expected:
                bad.append({"file": name, "expected": expected, "got": got})
        self.add("schema", "block", not bad,
                 "columns and types as expected" if not bad else f"{len(bad)} file(s) have unexpected columns or types",
                 len(bad), bad)
        return not bad

    def load_views(self) -> None:
        parts = [f"SELECT *, '{_month_of(n)}' AS file_month FROM read_parquet({_q(self.path(self.candidates[n]))})"
                 for n in self.price_names]
        self.con.execute("CREATE VIEW prices AS " + " UNION ALL ".join(parts))
        for name in LOOKUP_KEYS:
            self.con.execute(f"CREATE VIEW {name} AS SELECT * FROM read_parquet({_q(self.path(self.candidates[name]))})")
        self.as_of: date = _scalar(self.con, "SELECT max(date) FROM prices")

    def check_keys(self) -> None:
        dup = _scalar(self.con, "SELECT count(*) - count(DISTINCT (date, premise_code, item_code)) FROM prices")
        samples = _rows(self.con, """
            SELECT date, premise_code, item_code, count(*) AS copies, list(price) AS prices
            FROM prices GROUP BY ALL HAVING count(*) > 1 ORDER BY date, premise_code, item_code""")
        self.add("key_uniqueness", "block", dup == 0,
                 "no duplicate (date, premise, item)" if dup == 0 else f"{dup:,} duplicate price row(s)", dup, samples)
        bad = []
        for name, key in LOOKUP_KEYS.items():
            n = _scalar(self.con, f"SELECT count(*) - count(DISTINCT {key}) + count(*) FILTER (WHERE {key} IS NULL) FROM {name}")
            if n:
                bad.append({"file": name, "duplicate_or_null_keys": n})
        self.add("lookup_keys", "block", not bad,
                 "lookup codes unique and present" if not bad else "duplicate or missing lookup codes", len(bad), bad)

    def check_values(self) -> None:
        cond = """date IS NULL OR premise_code IS NULL OR item_code IS NULL OR price IS NULL
                  OR price <= 0 OR strftime(date, '%Y-%m') <> file_month"""
        n = _scalar(self.con, f"SELECT count(*) FROM prices WHERE {cond}")
        samples = _rows(self.con, f"""
            SELECT *, CASE WHEN date IS NULL OR premise_code IS NULL OR item_code IS NULL THEN 'null key'
                           WHEN price IS NULL THEN 'null price' WHEN price <= 0 THEN 'price <= 0'
                           ELSE 'date outside the file''s month' END AS problem
            FROM prices WHERE {cond}""")
        self.add("values", "block", n == 0,
                 "no null keys, prices > 0, dates inside each file's month" if n == 0 else f"{n:,} bad row(s)", n, samples)

    # --- block: volume and freshness against the previous copy ---

    def check_volume_and_freshness(self) -> None:
        shrank, backwards = [], []
        for name in self.price_names:
            cur = self.candidates[name]
            prev = previous_copy(self.manifest, cur)
            if prev is None:
                continue
            if cur["row_count"] < prev["row_count"]:
                shrank.append({"file": name, "rows_before": prev["row_count"], "rows_now": cur["row_count"]})
            if prev.get("max_date") and cur["max_date"] < prev["max_date"]:
                backwards.append({"file": name, "latest_before": prev["max_date"], "latest_now": cur["max_date"]})
        accepted_path = self.quality / "accepted.json"
        if accepted_path.exists():
            acc = json.loads(accepted_path.read_text())
            if acc.get("as_of") and self.as_of.isoformat() < acc["as_of"]:
                backwards.append({"file": "accepted load", "latest_before": acc["as_of"],
                                  "latest_now": self.as_of.isoformat(), "accepted_run": acc["run_id"]})
        self.add("volume", "block", not shrank,
                 "no month file lost rows" if not shrank else f"{len(shrank)} month file(s) lost rows", len(shrank), shrank)
        self.add("freshness", "block", not backwards,
                 "latest date never went backwards" if not backwards else "latest date went backwards",
                 len(backwards), backwards)

    def check_source_stale(self) -> None:
        today = _run_time(self.run_id).astimezone(MYT).date()
        days = (today - self.as_of).days
        self.add("source_stale", "warn", days <= STALE_DAYS,
                 f"data as of {self.as_of} ({days} day(s) before the run date {today})", days,
                 [{"as_of": self.as_of.isoformat(), "run_date_myt": today.isoformat(), "days_old": days}])

    # --- warn: coverage and holidays ---

    def _history_view(self) -> date:
        """prices_hist = candidate price files plus older stored months, covering two 28-day windows."""
        start = self.as_of - timedelta(days=2 * WINDOW_DAYS - 1)
        parts = []
        for month in _months_between(start, self.as_of):
            name = f"pricecatcher_{month}"
            entry = self.candidates.get(name) or latest_ok(self.manifest, name, self.upto)
            if entry:
                parts.append(f"SELECT date, premise_code FROM read_parquet({_q(self.path(entry))})")
        self.con.execute("CREATE VIEW prices_hist AS " + " UNION ALL ".join(parts))
        return start

    def check_state_coverage(self) -> None:
        start = self._history_view()
        have = _scalar(self.con, "SELECT min(date) FROM prices_hist")
        if have is None or have > start + timedelta(days=6):
            self.add("state_coverage_28d", "info", False,
                     f"skipped: needs data from {start}, earliest stored is {have}", 0)
            return
        w1 = self.as_of - timedelta(days=WINDOW_DAYS)
        low = _rows(self.con, f"""
            WITH s AS (
              SELECT p.state,
                count(DISTINCT h.premise_code) FILTER (WHERE h.date > DATE '{w1}') AS shops_now,
                count(DISTINCT h.premise_code) FILTER (WHERE h.date <= DATE '{w1}') AS shops_before
              FROM prices_hist h JOIN lookup_premise p USING (premise_code)
              WHERE p.state IS NOT NULL GROUP BY 1)
            SELECT *, round(shops_now / shops_before, 2) AS ratio FROM s
            WHERE shops_now < {STATE_WINDOW_DROP} * shops_before ORDER BY ratio""", limit=None)
        self.add("state_coverage_28d", "warn", not low,
                 f"every state has >= {STATE_WINDOW_DROP:.0%} of the previous 28 days' shops" if not low
                 else f"{len(low)} state(s) lost shops", len(low), low[:SAMPLES])

    def check_missing_state_days(self) -> None:
        start = self.as_of - timedelta(days=WINDOW_DAYS - 1)
        rows = self.con.execute(f"""
            WITH days AS (SELECT unnest(range(DATE '{start}', DATE '{self.as_of}' + 1, INTERVAL 1 DAY))::DATE AS date),
            states AS (SELECT DISTINCT state FROM lookup_premise WHERE state IS NOT NULL),
            daily AS (SELECT h.date, p.state, count(DISTINCT h.premise_code) AS shops
                      FROM prices_hist h JOIN lookup_premise p USING (premise_code) GROUP BY ALL),
            usual AS (SELECT state, median(shops) AS usual FROM daily GROUP BY 1)
            SELECT d.date, s.state, coalesce(daily.shops, 0) AS shops, usual.usual
            FROM days d CROSS JOIN states s JOIN usual USING (state)
            LEFT JOIN daily ON daily.date = d.date AND daily.state = s.state
            WHERE coalesce(daily.shops, 0) < {STATE_DAY_DROP} * usual.usual
            ORDER BY d.date, s.state""").fetchall()
        cal = holiday_calendar(sorted({start.year, self.as_of.year}),
                               **({"overrides": self.overrides} if self.overrides else {}))
        explained, unexplained = [], []
        for day, state, shops, usual in rows:
            item = {"date": day.isoformat(), "state": state, "shops": shops, "usual": usual}
            if (state, day) in cal:
                explained.append({**item, "holiday": cal[(state, day)]})
            else:
                unexplained.append(item)
        self.add("missing_state_days", "warn", not unexplained,
                 f"{len(unexplained)} unexplained state-day gap(s) in the last 28 days" if unexplained
                 else "no unexplained state-day gaps in the last 28 days", len(unexplained), unexplained[:SAMPLES * 3])
        self.add("holiday_gaps", "info", not explained,
                 f"{len(explained)} state-day gap(s) explained by holidays", len(explained), explained[:SAMPLES * 3])

    # --- warn: orphans and messy text ---

    def check_orphans(self) -> None:
        shares = _rows(self.con, """
            SELECT file_month, count(*) AS n_rows,
              count(*) FILTER (WHERE item_code NOT IN (SELECT item_code FROM lookup_item)) AS orphan_rows,
              round(orphan_rows / n_rows, 4) AS share,
              list(DISTINCT item_code ORDER BY item_code) FILTER (WHERE item_code NOT IN (SELECT item_code FROM lookup_item)) AS codes
            FROM prices GROUP BY 1 ORDER BY 1""", limit=None)
        high = [s for s in shares if s["share"] > ORPHAN_ITEM_WARN]
        self.add("orphan_items", "warn", not high,
                 ", ".join(f"{s['file_month']}: {s['share']:.2%}" for s in shares) + f" of rows (warn above {ORPHAN_ITEM_WARN:.1%})",
                 sum(s["orphan_rows"] for s in shares), shares)
        n = _scalar(self.con, "SELECT count(*) FROM prices WHERE premise_code NOT IN (SELECT premise_code FROM lookup_premise)")
        samples = _rows(self.con, """
            SELECT premise_code, count(*) AS n_rows FROM prices
            WHERE premise_code NOT IN (SELECT premise_code FROM lookup_premise) GROUP BY 1 ORDER BY 2 DESC""")
        self.add("orphan_premises", "warn", n == 0,
                 "every shop code is in the lookup" if n == 0 else f"{n:,} row(s) with an unknown shop code", n, samples)

    def check_messy_text(self) -> None:
        found = []
        for name, key in LOOKUP_KEYS.items():
            text_cols = [c for c, t in EXPECTED_SCHEMA[name] if t == "VARCHAR"]
            for col in text_cols:
                n = _scalar(self.con, f"SELECT count(*) FROM {name} WHERE {col} <> trim({col}) OR {col} LIKE '%  %'")
                if n:
                    found.append({"file": name, "column": col, "problem": "extra spaces", "rows": n})
                broken: dict[str, list] = {}
                for code, value in self.con.execute(f"SELECT {key}, {col} FROM {name}").fetchall():
                    for problem in text_problems(value):
                        broken.setdefault(problem, []).append(code)
                for problem, codes in broken.items():
                    found.append({"file": name, "column": col, "problem": problem, "rows": len(codes),
                                  "codes": codes[:SAMPLES]})
            for col in CATEGORY_COLUMNS[name]:
                for r in _rows(self.con, f"""
                    SELECT lower(trim({col})) AS value, list(DISTINCT '"' || {col} || '"') AS spellings
                    FROM {name} WHERE {col} IS NOT NULL GROUP BY 1 HAVING count(DISTINCT {col}) > 1""", limit=None):
                    found.append({"file": name, "column": col, "problem": "same value spelled differently", **r})
        self.add("messy_text", "warn", not found,
                 "lookup text is clean" if not found else f"{len(found)} text problem(s) in the lookups (Phase 3 cleans them)",
                 len(found), found[:SAMPLES * 2])

    # --- warn: outliers (contract B6) ---

    def check_outliers(self) -> None:
        start = self.as_of - timedelta(days=WINDOW_DAYS - 1)
        self.con.execute(f"""
            CREATE TABLE win AS
            SELECT f.date, f.premise_code, f.item_code, f.price, p.state
            FROM prices f JOIN lookup_premise p USING (premise_code)
            WHERE f.date BETWEEN DATE '{start}' AND DATE '{self.as_of}' AND p.state IS NOT NULL""")
        # State median price = median across shops of each shop's median ("one shop, one vote").
        self.con.execute("""
            CREATE TABLE state_med AS
            SELECT item_code, state, median(shop_price) AS state_median, count(*) AS n_shops
            FROM (SELECT item_code, state, premise_code, median(price) AS shop_price FROM win GROUP BY ALL)
            GROUP BY ALL""")
        self.con.execute(f"""
            CREATE TABLE slips AS
            SELECT w.*, s.state_median, round(w.price / s.state_median, 1) AS times_median
            FROM win w JOIN state_med s USING (item_code, state)
            WHERE s.n_shops >= {MIN_SHOPS} AND w.price >= {SLIP_FACTOR} * s.state_median - {EPS}""")
        # Shop prices with decimal slips left out (slips are out of all summaries).
        self.con.execute(f"""
            CREATE TABLE low_shops AS
            SELECT x.*, s.state_median, round(x.shop_price / s.state_median, 2) AS share_of_median
            FROM (SELECT item_code, state, premise_code, median(price) AS shop_price, count(*) AS reports
                  FROM win ANTI JOIN slips USING (date, premise_code, item_code) GROUP BY ALL) x
            JOIN state_med s USING (item_code, state)
            WHERE x.shop_price <= s.state_median / 3 + {EPS}""")
        self.flags_dir.mkdir(parents=True, exist_ok=True)
        for table in ("slips", "low_shops"):
            self.con.execute(f"COPY (SELECT * FROM {table} ORDER BY ALL) TO {_q(self.flags_dir / (table + '.parquet'))} (FORMAT parquet)")
        n = _scalar(self.con, "SELECT count(*) FROM slips")
        self.add("decimal_slips", "warn", n == 0,
                 f"{n} report(s) >= {SLIP_FACTOR}x their state median, left out of summaries", n,
                 _rows(self.con, "SELECT * FROM slips ORDER BY times_median DESC"))
        n = _scalar(self.con, "SELECT count(*) FROM low_shops")
        self.add("suspicious_low_prices", "warn", n == 0,
                 f"{n} shop-item price(s) <= 1/3 of their state median, left out of cheapest-shop lists", n,
                 _rows(self.con, "SELECT * FROM low_shops ORDER BY share_of_median"))

    # --- warn: history and lookup changes ---

    def check_restatements(self) -> None:
        ws = [w for w in self.run.get("warnings", []) if w["check"] in ("restated", "day_removed")]
        late = [w for w in self.run.get("warnings", []) if w["check"] == "late_reports"]
        self.add("restated_history", "warn", not ws,
                 "no past day changed" if not ws else f"{len(ws)} past day(s) changed", len(ws), ws[:SAMPLES * 3])
        self.add("late_reports", "info", not late,
                 "no late reports" if not late else f"{len(late)} day(s) got late reports", len(late), late)

    def check_lookup_edits(self) -> list[dict]:
        unit_changes, edits = [], []
        for name, key in LOOKUP_KEYS.items():
            prev = previous_copy(self.manifest, self.candidates[name])
            if prev is None:
                continue
            cols = [c for c, _ in EXPECTED_SCHEMA[name] if c != key]
            prev_got = [r[0] for r in self.con.execute(
                f"SELECT column_name FROM (DESCRIBE SELECT * FROM read_parquet({_q(self.path(prev))}))").fetchall()]
            if prev_got != [c for c, _ in EXPECTED_SCHEMA[name]]:
                continue  # yesterday's copy had another shape; nothing to compare column by column
            self.con.execute(f"CREATE OR REPLACE VIEW prev_{name} AS SELECT * FROM read_parquet({_q(self.path(prev))})")
            changed_expr = " OR ".join(f"a.{c} IS DISTINCT FROM b.{c}" for c in cols)
            diff_cols = ", ".join(f"CASE WHEN a.{c} IS DISTINCT FROM b.{c} THEN [a.{c}, b.{c}] END AS {c}" for c in cols)
            changed = _rows(self.con, f"""
                SELECT {key}, {diff_cols} FROM prev_{name} a JOIN {name} b USING ({key})
                WHERE {changed_expr} ORDER BY {key}""", limit=None)
            for r in changed:
                edits.append({"file": name, **{k: v for k, v in r.items() if v is not None}})
                if name == "lookup_item" and r.get("unit"):
                    unit_changes.append({"item_code": r["item_code"], "unit_before": r["unit"][0], "unit_now": r["unit"][1]})
            removed = _scalar(self.con, f"SELECT count(*) FROM prev_{name} ANTI JOIN {name} USING ({key})")
            added = _scalar(self.con, f"SELECT count(*) FROM {name} ANTI JOIN prev_{name} USING ({key})")
            if removed:
                edits.append({"file": name, "removed_rows": removed})
            if added:
                edits.append({"file": name, "new_rows": added})
        real = [e for e in edits if "new_rows" not in e]
        self.add("lookup_edits", "warn", not real,
                 "no lookup rows edited or removed since the previous snapshot" if not real
                 else f"{len(real)} lookup change(s) since the previous snapshot",
                 len(real), edits[:SAMPLES * 3])
        return unit_changes

    def check_item_holds(self, unit_changes: list[dict]) -> list[dict]:
        holds_path = self.quality / "item_holds.jsonl"
        known = {(h["item_code"], h["unit_now"]) for h in read_jsonl(holds_path)}
        today = _run_time(self.run_id).astimezone(MYT).date().isoformat()
        new = [{**u, "detected_on": today, "run_id": self.run_id} for u in unit_changes
               if (u["item_code"], u["unit_now"]) not in known]
        append_jsonl(holds_path, new)
        released: dict[int, str] = {}
        if self.releases and self.releases.exists():
            with self.releases.open(newline="") as f:
                for row in csv.DictReader(f):
                    released[int(row["item_code"])] = row["released_on"].strip()
        active = [h for h in read_jsonl(holds_path)
                  if not (h["item_code"] in released and h["detected_on"] <= released[h["item_code"]])]
        self.add("item_unit_changed", "hold", not active,
                 "no items on hold" if not active else f"{len(active)} item(s) on hold after a unit change", len(active), active)
        return active

    # --- run everything ---

    def run_all(self) -> dict:
        self.check_ingest()
        missing = ([] if self.price_names else ["price files"]) + [n for n in LOOKUP_KEYS if self.candidates.get(n) is None]
        self.add("files_present", "block", not missing,
                 "a good copy of every file is available" if not missing else "no good copy of: " + ", ".join(missing),
                 len(missing), missing)
        if missing:
            return self.finish(as_of=None, held=[])
        if not self.check_schema():
            return self.finish(as_of=None, held=[])
        self.load_views()
        self.check_keys()
        self.check_values()
        self.check_volume_and_freshness()
        self.check_source_stale()
        self.check_state_coverage()
        self.check_missing_state_days()
        self.check_orphans()
        self.check_messy_text()
        self.check_outliers()
        self.check_restatements()
        held = self.check_item_holds(self.check_lookup_edits())
        return self.finish(as_of=self.as_of, held=held)

    def finish(self, as_of: date | None, held: list[dict]) -> dict:
        blocked = any(c.kind == "block" and not c.ok for c in self.checks)
        accepted_path = self.quality / "accepted.json"
        report = {
            "run_id": self.run_id,
            "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "as_of": as_of.isoformat() if as_of else None,
            "blocked": blocked,
            "files": {n: (e and {k: e.get(k) for k in ("stored_path", "sha256", "row_count", "max_date")})
                      for n, e in self.candidates.items()},
            "held_items": sorted({h["item_code"] for h in held}),
            "checks": [{**asdict(c), "status": c.status} for c in self.checks],
        }
        if not blocked:
            accepted = {k: report[k] for k in ("run_id", "as_of", "held_items")}
            # Keep every month accepted so far: months this run didn't fetch keep their last accepted copy.
            before = json.loads(accepted_path.read_text()).get("files", {}) if accepted_path.exists() else {}
            accepted["files"] = {**before, **{n: f for n, f in report["files"].items() if f}}
            accepted["flags"] = str(self.flags_dir.relative_to(self.quality))
            self.quality.mkdir(parents=True, exist_ok=True)
            accepted_path.write_text(json.dumps(accepted, indent=2, sort_keys=True) + "\n")
        report["accepted_run"] = (json.loads(accepted_path.read_text())["run_id"]
                                  if accepted_path.exists() else None)
        reports = self.quality / "reports"
        reports.mkdir(parents=True, exist_ok=True)
        (reports / f"{self.run_id}.json").write_text(json.dumps(report, indent=2, sort_keys=True, default=str) + "\n")
        return report


def run(raw: Path, quality: Path, run_id: str | None = None, **kwargs) -> dict:
    return Gates(raw, quality, run_id, **kwargs).run_all()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run the quality checks on an ingest run.")
    ap.add_argument("--raw-dir", type=Path, default=Path("data/raw"))
    ap.add_argument("--quality-dir", type=Path, default=Path("data/quality"))
    ap.add_argument("--run-id", help="ingest run to check (default: the latest)")
    args = ap.parse_args(argv)

    report = run(args.raw_dir, args.quality_dir, args.run_id)
    as_of = report["as_of"] or "unknown (checks stopped early)"
    print(f"Run {report['run_id']}, data as of {as_of}")
    for c in report["checks"]:
        print(f"{c['status']:<5} {c['kind']:<5} {c['name']:<22} {c['summary']}")
    if report["blocked"]:
        print(f"BLOCKED: this load was not accepted. Last good load: {report['accepted_run']}")
    else:
        print(f"ACCEPTED: {args.quality_dir / 'accepted.json'} now points at this load")
    return 1 if report["blocked"] else 0


if __name__ == "__main__":
    sys.exit(main())

"""Tests for Phase 5: dated folders, the 'latest' pointer, gates, rollback and pruning.

Each test builds the inputs publish reads (accepted.json, clean, summary and verify
files, a quality report) in a temporary folder, plus a tiny git repo for the commit.
"""

from __future__ import annotations

import json
import os
import subprocess
from datetime import date, timedelta
from pathlib import Path

import pytest

from pricecatcher import publish
from pricecatcher.publish import Publisher, PublishError, sha256

GIT_ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, env=GIT_ENV, capture_output=True, text=True, check=True).stdout


class Site:
    def __init__(self, tmp: Path):
        self.repo = tmp / "repo"
        (self.repo / "src").mkdir(parents=True)
        (self.repo / "src" / "code.py").write_text("x = 1\n")
        git(self.repo, "init", "-q")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "first")
        self.clean, self.quality, self.summary = tmp / "clean", tmp / "quality", tmp / "summary"
        self.pub = Publisher(tmp / "publish", self.clean, self.quality, self.summary, repo=self.repo)
        self.n = 0

    def load(self, as_of: str, verified: bool = True):
        """A complete, checked load ending on as_of (a new accepted run each time)."""
        self.n += 1
        run = f"2026-12-{self.n:02d}T130000Z" if self.n < 29 else f"2027-01-{self.n - 28:02d}T130000Z"
        built = f"built-{self.n}"
        for d in (self.clean, self.quality / "reports", self.summary):
            d.mkdir(parents=True, exist_ok=True)
        (self.quality / "accepted.json").write_text(json.dumps({"run_id": run, "as_of": as_of}))
        (self.quality / "reports" / f"{run}.json").write_text(json.dumps(
            {"blocked": False, "held_items": [], "checks": [{"name": "decimal_slips", "status": "WARN"},
                                                           {"name": "schema", "status": "pass"}]}))
        (self.clean / "manifest.json").write_text(json.dumps({"accepted_run": run}))
        for name in ("items", "premises"):
            (self.clean / f"{name}.parquet").write_bytes(f"{name} {self.n}".encode())
        (self.summary / "manifest.json").write_text(json.dumps(
            {"accepted_run": run, "as_of": as_of, "built_at": built,
             "window": {"start": "x", "end": as_of, "days": 28}, "comparisons": {"prev_28d": {}}}))
        for t in publish.SUMMARY_TABLES:
            (self.summary / f"{t}.parquet").write_bytes(f"{t} {as_of} {self.n}".encode())
        (self.summary / "verify.json").write_text(json.dumps(
            {"ok": verified, "accepted_run": run, "summary_built_at": built, "golden": {"rows": 22}}))
        return run

    def live(self) -> str | None:
        return (self.pub.latest() or {}).get("version")


@pytest.fixture
def site(tmp_path):
    return Site(tmp_path)


def days(n: int, start=date(2026, 11, 1)) -> list[str]:
    return [(start + timedelta(days=i)).isoformat() for i in range(n)]


# ---------- publishing ----------

def test_publish_writes_a_dated_read_only_folder_and_moves_latest(site):
    run = site.load("2026-12-11")
    r = site.pub.publish()
    assert r["action"] == "published" and site.live() == "2026-12-11"

    folder = site.pub.versions_dir / "2026-12-11"
    m = json.loads((folder / "manifest.json").read_text())
    assert m["data_as_of"] == "2026-12-11" and m["accepted_run"] == run
    assert m["git_commit"] == git(site.repo, "rev-parse", "HEAD").strip()
    assert m["quality"]["warnings"] == ["decimal_slips"] and m["verify"]["golden_checked"] == 22
    assert set(m["files"]) == {f"{t}.parquet" for t in publish.SUMMARY_TABLES} | {
        "items.parquet", "premises.parquet", "summary.json", "verify.json", "quality.json"}
    for name, f in m["files"].items():
        assert sha256(folder / name) == f["sha256"]
        assert not os.access(folder / name, os.W_OK)          # read-only
    assert site.pub.intact("2026-12-11") == []
    history = [json.loads(line) for line in site.pub.history_path.read_text().splitlines()]
    assert history == [{**history[0], "action": "publish", "from": None, "to": "2026-12-11"}]


def test_same_load_again_is_nothing_new(site):
    site.load("2026-12-11")
    site.pub.publish()
    assert site.pub.publish()["action"] == "nothing new"
    assert site.pub.versions() == ["2026-12-11"]


def test_same_date_with_new_code_gets_a_new_folder_never_rewrites(site):
    site.load("2026-12-11")
    site.pub.publish()
    before = (site.pub.versions_dir / "2026-12-11" / "manifest.json").read_text()
    (site.repo / "src" / "code.py").write_text("x = 2\n")
    git(site.repo, "commit", "-qam", "fix")
    r = site.pub.publish()
    assert r["version"] == "2026-12-11-r2" and site.live() == "2026-12-11-r2"
    assert (site.pub.versions_dir / "2026-12-11" / "manifest.json").read_text() == before


# ---------- gates: latest only moves when every one passes ----------

def break_verify_failed(site):
    v = json.loads((site.summary / "verify.json").read_text())
    (site.summary / "verify.json").write_text(json.dumps({**v, "ok": False}))


def break_verify_stale(site):
    m = json.loads((site.summary / "manifest.json").read_text())
    (site.summary / "manifest.json").write_text(json.dumps({**m, "built_at": "rebuilt after verify"}))


def break_summary_from_other_run(site):
    m = json.loads((site.summary / "manifest.json").read_text())
    (site.summary / "manifest.json").write_text(json.dumps({**m, "accepted_run": "older"}))


def break_summary_as_of(site):
    m = json.loads((site.summary / "manifest.json").read_text())
    (site.summary / "manifest.json").write_text(json.dumps({**m, "as_of": "2026-11-30"}))


def break_clean_from_other_run(site):
    (site.clean / "manifest.json").write_text(json.dumps({"accepted_run": "older"}))


def break_code_uncommitted(site):
    (site.repo / "src" / "code.py").write_text("x = 3\n")


def break_quality_report_missing(site):
    for f in (site.quality / "reports").iterdir():
        f.unlink()


@pytest.mark.parametrize("breakage, message", [
    (break_verify_failed, "verify failed"),
    (break_verify_stale, "older build of the summaries"),
    (break_summary_from_other_run, "summaries aren't from the accepted load"),
    (break_summary_as_of, "an --as-of build is never published"),
    (break_clean_from_other_run, "clean tables aren't from the accepted load"),
    (break_code_uncommitted, "uncommitted changes to the pipeline code: src/code.py"),
    (break_quality_report_missing, "quality report"),
])
def test_a_failed_gate_publishes_nothing_and_latest_stays(site, breakage, message):
    site.load("2026-12-10")
    site.pub.publish()
    site.load("2026-12-11")
    breakage(site)
    with pytest.raises(PublishError, match=message):
        site.pub.publish()
    assert site.live() == "2026-12-10" and site.pub.versions() == ["2026-12-10"]


def test_older_data_never_replaces_newer_live_data(site):
    site.load("2026-12-11")
    site.pub.publish()
    site.load("2026-12-09")
    with pytest.raises(PublishError, match="older than what's live"):
        site.pub.publish()
    assert site.live() == "2026-12-11"


# ---------- rollback ----------

def test_rollback_pins_until_release(site):
    for d in ("2026-12-10", "2026-12-11"):
        site.load(d)
        site.pub.publish()
    r = site.pub.rollback("bad numbers in 12-11")
    assert site.live() == "2026-12-10" and r["latest"]["pinned"] is True

    site.load("2026-12-12")                  # the next nightly run
    r = site.pub.publish()
    assert r["action"] == "held" and site.live() == "2026-12-10"
    assert site.pub.versions()[-1] == "2026-12-12"

    site.pub.release()
    assert site.live() == "2026-12-12" and site.pub.latest()["pinned"] is False
    actions = [json.loads(line)["action"] for line in site.pub.history_path.read_text().splitlines()]
    assert actions == ["publish", "publish", "rollback", "release"]


def test_rollback_to_a_named_folder_and_refusals(site):
    for d in ("2026-12-09", "2026-12-10", "2026-12-11"):
        site.load(d)
        site.pub.publish()
    site.pub.rollback("test", to="2026-12-09")
    assert site.live() == "2026-12-09"
    with pytest.raises(PublishError, match="no folder older"):
        site.pub.rollback("again")
    with pytest.raises(PublishError, match="no published folder 2026-01-01"):
        site.pub.rollback("x", to="2026-01-01")
    with pytest.raises(PublishError, match="already live"):
        site.pub.rollback("x", to="2026-12-09")


def test_rollback_refuses_a_damaged_folder(site):
    for d in ("2026-12-10", "2026-12-11"):
        site.load(d)
        site.pub.publish()
    f = site.pub.versions_dir / "2026-12-10" / "item_prices.parquet"
    f.chmod(0o644)
    f.write_bytes(b"changed")
    with pytest.raises(PublishError, match="damaged \\(item_prices.parquet\\)"):
        site.pub.rollback("x")
    assert site.live() == "2026-12-11"


# ---------- keeping 30 ----------

def test_keeps_the_newest_30_folders_and_always_the_live_one(site):
    for d in days(31):
        site.load(d)
        site.pub.publish()
    assert len(site.pub.versions()) == 30 and site.pub.versions()[0] == "2026-11-02"

    site.pub.rollback("hold the oldest", to="2026-11-02")
    for d in days(3, start=date(2026, 12, 2)):
        site.load(d)
        site.pub.publish()
    versions = site.pub.versions()
    assert "2026-11-02" in versions and len(versions) == 31   # the live folder is never removed


def test_status_command(site, capsys):
    site.load("2026-12-11")
    site.pub.publish()
    rc = publish.main(["--root", str(site.pub.root), "--status"])
    assert rc == 0 and "2026-12-11  <- live" in capsys.readouterr().out

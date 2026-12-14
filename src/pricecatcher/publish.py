"""Phase 5: publish safely.

Each new load is copied into its own folder, and a small pointer says which folder is live:

  data/publish/
    v/2026-12-11/          one folder per data-as-of date; never changed once written
      manifest.json        version, data-as-of, pipeline git commit, checks passed, every file's sha256
      item_prices.parquet  ... the Phase 4 summary tables
      items.parquet        item names (BM, EN) and premises.parquet shop names, so a
      premises.parquet     rollback brings back the names that went with the numbers
      summary.json         the summaries' own manifest
      verify.json          the independent recomputation and golden answers result
      quality.json         the quality report of the load the numbers come from
    latest.json            {"version": "2026-12-11", "pinned": false, ...}: the live folder
    history.jsonl          every change to latest.json: publish, rollback, release

Rules (PLAN.md Phase 5):
  - "latest" moves only after every gate below passes; otherwise it stays where it was.
  - a published folder is never rewritten. Republishing the same date with different
    content makes a new folder (2026-12-11-r2).
  - the newest 30 folders are kept, so a rollback is one change to latest.json.
  - a rollback pins latest: nightly runs still publish new folders but don't move
    latest until someone runs --release.

  uv run pricecatcher-publish                       # publish the current summaries
  uv run pricecatcher-publish --status
  uv run pricecatcher-publish --rollback --reason "..."  [--to VERSION]
  uv run pricecatcher-publish --release
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
KEEP = 30
SUMMARY_TABLES = ("item_prices", "item_trends", "price_index", "price_index_items", "item_prices_by_type",
                  "shop_rankings")
# Code that decides the numbers. Uncommitted changes here mean the git commit in the
# manifest wouldn't describe the code that made them, so publishing is refused.
CODE_PATHS = ("src", "checks", "pyproject.toml", "uv.lock")
SOURCE_CREDIT = "Source: PriceCatcher (KPDN) via data.gov.my, CC BY 4.0"
CONTRACT = "docs/data-contract.md v1.2"


class PublishError(Exception):
    """A gate failed: nothing was published and latest didn't move."""


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_json(path: Path) -> dict:
    return json.loads(path.read_text())


def write_json_atomic(path: Path, data: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    os.replace(tmp, path)   # readers see the old file or the new one, never half of one


def git_state(repo: Path) -> tuple[str | None, list[str]]:
    """(commit, code files with uncommitted changes). (None, []) outside a git checkout."""
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True,
                                text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--", *CODE_PATHS], cwd=repo,
                               capture_output=True, text=True, check=True).stdout.splitlines()
    except (OSError, subprocess.CalledProcessError):
        return None, []
    return commit, [line[3:] for line in dirty]


class Publisher:
    def __init__(self, root: Path, clean: Path, quality: Path, summary: Path, repo: Path = ROOT):
        self.root, self.clean, self.quality, self.summary, self.repo = root, clean, quality, summary, repo
        self.versions_dir = root / "v"
        self.latest_path = root / "latest.json"
        self.history_path = root / "history.jsonl"

    # --- state ---

    def latest(self) -> dict | None:
        return read_json(self.latest_path) if self.latest_path.exists() else None

    def versions(self) -> list[str]:
        """Published folders, oldest first (by data-as-of date, then revision)."""
        if not self.versions_dir.exists():
            return []
        found = [p.name for p in self.versions_dir.iterdir() if p.is_dir() and not p.name.startswith(".")]

        def order(name: str):
            day, _, rev = name.partition("-r")
            return day, int(rev or 1)
        return sorted(found, key=order)

    def manifest(self, version: str) -> dict:
        return read_json(self.versions_dir / version / "manifest.json")

    def intact(self, version: str) -> list[str]:
        """Files in a published folder that are missing or changed (empty = intact)."""
        folder = self.versions_dir / version
        try:
            files = self.manifest(version)["files"]
        except (OSError, ValueError, KeyError):
            return ["manifest.json"]
        return [n for n, f in files.items() if not (folder / n).exists() or sha256(folder / n) != f["sha256"]]

    def _point(self, version: str, action: str, pinned: bool, reason: str | None) -> dict:
        before = self.latest()
        m = self.manifest(version)
        latest = {"version": version, "data_as_of": m["data_as_of"], "git_commit": m["git_commit"],
                  "pointed_at": now_utc(), "pinned": pinned, "reason": reason}
        self.root.mkdir(parents=True, exist_ok=True)
        write_json_atomic(self.latest_path, latest)
        with self.history_path.open("a") as f:
            f.write(json.dumps({"at": latest["pointed_at"], "action": action,
                                "from": before["version"] if before else None, "to": version,
                                "pinned": pinned, "reason": reason}, sort_keys=True) + "\n")
        return latest

    # --- gates ---

    def gates(self) -> tuple[dict, dict, str]:
        """Every check that must pass before anything is published. Returns (accepted, summary manifest, commit)."""
        problems = []
        accepted_path = self.quality / "accepted.json"
        if not accepted_path.exists():
            raise PublishError("no accepted load yet (run pricecatcher-gates)")
        accepted = read_json(accepted_path)
        run = accepted["run_id"]

        clean_m = self.clean / "manifest.json"
        if not clean_m.exists() or read_json(clean_m).get("accepted_run") != run:
            problems.append(f"clean tables aren't from the accepted load {run} (run pricecatcher-clean)")

        sm_path = self.summary / "manifest.json"
        sm = read_json(sm_path) if sm_path.exists() else {}
        if sm.get("accepted_run") != run:
            problems.append(f"summaries aren't from the accepted load {run} (run pricecatcher-summarise)")
        elif sm.get("as_of") != accepted["as_of"]:
            problems.append(f"summaries end on {sm.get('as_of')}, not the data-as-of date {accepted['as_of']} "
                            "(an --as-of build is never published)")

        v_path = self.summary / "verify.json"
        v = read_json(v_path) if v_path.exists() else {}
        if not v:
            problems.append("summaries haven't been verified (run pricecatcher-verify)")
        elif v.get("summary_built_at") != sm.get("built_at") or v.get("accepted_run") != run:
            problems.append("verify.json is from an older build of the summaries (run pricecatcher-verify)")
        elif not v.get("ok"):
            problems.append("verify failed: the summaries don't match the independent recomputation or the golden answers")

        if not (self.quality / "reports" / f"{run}.json").exists():
            problems.append(f"quality report for {run} is missing")

        commit, dirty = git_state(self.repo)
        if commit is None:
            problems.append("can't read the pipeline's git commit")
        elif dirty:
            problems.append("uncommitted changes to the pipeline code: " + ", ".join(dirty) +
                            " (commit them, so the published numbers can be traced to the code)")

        latest = self.latest()
        if latest and accepted["as_of"] < latest["data_as_of"]:
            problems.append(f"data as of {accepted['as_of']} is older than what's live ({latest['data_as_of']})")

        if problems:
            raise PublishError("; ".join(problems))
        return accepted, sm, commit

    # --- actions ---

    def publish(self) -> dict:
        accepted, sm, commit = self.gates()
        run = accepted["run_id"]

        # Already published from this exact load and code? Then there's nothing new (e.g. a stale source).
        same = [v for v in self.versions()
                if self.manifest(v)["accepted_run"] == run and self.manifest(v)["git_commit"] == commit]
        if same:
            return {"action": "nothing new", "version": same[-1], "latest": self.latest()}

        day = accepted["as_of"]
        taken = [v for v in self.versions() if v.split("-r")[0] == day]
        version = day if not taken else f"{day}-r{len(taken) + 1}"

        self.versions_dir.mkdir(parents=True, exist_ok=True)
        building = self.versions_dir / f".{version}.building"
        shutil.rmtree(building, ignore_errors=True)
        building.mkdir()
        copies = {f"{t}.parquet": self.summary / f"{t}.parquet" for t in SUMMARY_TABLES}
        copies |= {"items.parquet": self.clean / "items.parquet", "premises.parquet": self.clean / "premises.parquet",
                   "summary.json": self.summary / "manifest.json", "verify.json": self.summary / "verify.json",
                   "quality.json": self.quality / "reports" / f"{run}.json"}
        for name, src in copies.items():
            shutil.copyfile(src, building / name)
        quality = read_json(building / "quality.json")
        manifest = {
            "version": version,
            "data_as_of": day,
            "published_at": now_utc(),
            "git_commit": commit,
            "accepted_run": run,
            "contract": CONTRACT,
            "source_credit": SOURCE_CREDIT,
            "window": sm["window"],
            "comparisons": sorted(sm["comparisons"]),
            "quality": {"blocked": quality["blocked"],
                        "warnings": sorted(c["name"] for c in quality["checks"] if c["status"] in ("WARN", "HOLD")),
                        "held_items": quality.get("held_items", [])},
            "verify": {"ok": True, "golden_checked": read_json(building / "verify.json")["golden"]["rows"]},
            "files": {n: {"sha256": sha256(building / n), "bytes": (building / n).stat().st_size} for n in copies},
        }
        write_json_atomic(building / "manifest.json", manifest)
        for f in building.iterdir():
            f.chmod(0o444)                     # published files are read-only
        building.rename(self.versions_dir / version)
        if self.intact(version):
            raise PublishError(f"published folder {version} failed its own checksum check")

        latest = self.latest()
        if latest and latest.get("pinned"):
            result = {"action": "held", "version": version, "latest": latest}
        else:
            result = {"action": "published", "version": version, "latest": self._point(version, "publish", False, None)}
        result["pruned"] = self.prune()
        return result

    def prune(self) -> list[str]:
        """Keep the newest KEEP folders, and always the one latest points to."""
        live = (self.latest() or {}).get("version")
        versions = self.versions()
        old = [v for v in versions[:-KEEP] if v != live] if len(versions) > KEEP else []
        for v in old:
            shutil.rmtree(self.versions_dir / v)
        return old

    def rollback(self, reason: str, to: str | None = None) -> dict:
        latest = self.latest()
        if not latest:
            raise PublishError("nothing is published yet")
        versions = self.versions()
        if to is None:
            older = [v for v in versions if versions.index(v) < versions.index(latest["version"])] \
                if latest["version"] in versions else []
            if not older:
                raise PublishError(f"no folder older than {latest['version']} to roll back to")
            to = older[-1]
        if to not in versions:
            raise PublishError(f"no published folder {to} (have: {', '.join(versions)})")
        if to == latest["version"]:
            raise PublishError(f"{to} is already live")
        broken = self.intact(to)
        if broken:
            raise PublishError(f"{to} is damaged ({', '.join(broken)}); not rolling back to it")
        return {"action": "rolled back", "from": latest["version"], "latest": self._point(to, "rollback", True, reason)}

    def release(self) -> dict:
        latest = self.latest()
        if not latest:
            raise PublishError("nothing is published yet")
        newest = self.versions()[-1]
        broken = self.intact(newest)
        if broken:
            raise PublishError(f"{newest} is damaged ({', '.join(broken)})")
        return {"action": "released", "from": latest["version"],
                "latest": self._point(newest, "release", False, None)}

    def status(self) -> dict:
        return {"latest": self.latest(), "versions": self.versions()}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Phase 5: publish the summaries into a dated folder and move 'latest'.")
    p.add_argument("--root", type=Path, default=ROOT / "data" / "publish")
    p.add_argument("--clean", type=Path, default=ROOT / "data" / "clean")
    p.add_argument("--quality", type=Path, default=ROOT / "data" / "quality")
    p.add_argument("--summary", type=Path, default=ROOT / "data" / "summary")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--status", action="store_true", help="show the published folders and what's live")
    g.add_argument("--rollback", action="store_true", help="point latest at the previous folder and pin it")
    g.add_argument("--release", action="store_true", help="unpin, and point latest at the newest folder")
    p.add_argument("--to", metavar="VERSION", help="with --rollback: the folder to go back to")
    p.add_argument("--reason", help="with --rollback: why (kept in history.jsonl)")
    args = p.parse_args(argv)
    pub = Publisher(args.root, args.clean, args.quality, args.summary)

    try:
        if args.status:
            s = pub.status()
            lt = s["latest"]
            print("live: " + (f"{lt['version']} (data as of {lt['data_as_of']})" +
                              (f", PINNED: {lt['reason']}" if lt["pinned"] else "") if lt else "nothing yet"))
            for v in s["versions"]:
                mark = "  <- live" if lt and v == lt["version"] else ""
                print(f"  {v}{mark}")
            return 0
        if args.rollback:
            if not args.reason:
                p.error("--rollback needs --reason")
            r = pub.rollback(args.reason, args.to)
            print(f"ROLLED BACK: live is now {r['latest']['version']} (was {r['from']}). "
                  "Pinned: nightly runs won't move it until you run --release.")
            return 0
        if args.release:
            r = pub.release()
            print(f"RELEASED: live is now {r['latest']['version']} (was {r['from']}), no longer pinned.")
            return 0
        r = pub.publish()
    except PublishError as e:
        print(f"NOT PUBLISHED: {e}. Live stays at {(pub.latest() or {}).get('version', 'nothing')}.", file=sys.stderr)
        return 1

    if r["action"] == "nothing new":
        print(f"nothing new to publish: {r['version']} already holds this load. Live: {r['latest']['version']}")
    elif r["action"] == "held":
        print(f"published {r['version']}, but live stays at {r['latest']['version']}: PINNED after a rollback "
              f"({r['latest']['reason']}). Run --release to move it.")
    else:
        print(f"PUBLISHED {r['version']} (data as of {r['latest']['data_as_of']}), now live.")
    if r.get("pruned"):
        print(f"removed old folders (keeping {KEEP}): {', '.join(r['pruned'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

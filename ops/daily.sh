#!/usr/bin/env bash
# Daily job: download the source files (Phase 1), run the quality checks (Phase 2),
# rebuild the clean tables (Phase 3), build the summaries and check them two independent
# ways (Phase 4), then back up data/raw and data/quality to Google Drive.
# data/clean and data/summary aren't backed up: they can be rebuilt from data/raw and data/quality.
# Every step runs even if an earlier one failed, so what we have is always checked and saved.
# Exits 1 if any step failed (including a blocked load).
set -uo pipefail
cd "$(dirname "$0")/.."

REMOTE="${PRICECATCHER_BACKUP_REMOTE:-gdrive:pricecatcher-backup}"
RCLONE="${RCLONE:-$HOME/.local/bin/rclone}"
UV="${UV:-$HOME/.local/bin/uv}"
status=0

echo "== ingest"
"$UV" run --frozen pricecatcher-ingest || status=1

echo "== quality checks"
"$UV" run --frozen pricecatcher-gates || status=1

echo "== clean tables (from the accepted data only)"
"$UV" run --frozen pricecatcher-clean || status=1

echo "== summaries"
"$UV" run --frozen pricecatcher-summarise || status=1

echo "== verify summaries (independent recomputation + golden answers)"
"$UV" run --frozen pricecatcher-verify || status=1

echo "== backup raw copies -> $REMOTE/raw"
# Raw copies never change. --immutable makes rclone refuse to change one already in Drive,
# so a problem on the PC can't overwrite the backup. Nothing is ever deleted from Drive.
"$RCLONE" copy data/raw "$REMOTE/raw" --immutable --include "*.parquet" --stats-one-line -v || status=1

echo "== backup logs -> $REMOTE/raw"
# The logs grow every day, so they are replaced in Drive. Drive keeps recent old versions.
"$RCLONE" copy data/raw "$REMOTE/raw" --include "*.jsonl" --include "runs/*.json" --stats-one-line -v || status=1

echo "== backup quality reports -> $REMOTE/quality"
"$RCLONE" copy data/quality "$REMOTE/quality" --stats-one-line -v || status=1

exit $status

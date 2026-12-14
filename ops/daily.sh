#!/usr/bin/env bash
# Daily job: download the source files (Phase 1), run the quality checks (Phase 2),
# rebuild the clean tables (Phase 3), build the summaries and check them two independent
# ways (Phase 4), publish them into a dated folder and move "latest" only if every check
# passed (Phase 5), rebuild the website from "latest" and upload it to Cloudflare Pages (Phase 6), then back up data/raw, data/quality and data/publish to Google Drive.
# data/clean and data/summary aren't backed up: they can be rebuilt from data/raw and data/quality.
# Every step runs even if an earlier one failed, so what we have is always checked and saved.
# Exits 1 if any step failed (including a blocked load).
set -uo pipefail
cd "$(dirname "$0")/.."

REMOTE="${PRICECATCHER_BACKUP_REMOTE:-gdrive:pricecatcher-backup}"
RCLONE="${RCLONE:-$HOME/.local/bin/rclone}"
UV="${UV:-$HOME/.local/bin/uv}"
# Wrangler (Cloudflare's command-line tool), pinned. systemd doesn't load nvm, so name node's folder.
NODE_BIN="${NODE_BIN:-$HOME/.nvm/versions/node/v22.17.1/bin}"
WRANGLER_VERSION="4.172.1"
PAGES_PROJECT="harga-malaysia"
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

echo "== publish (latest moves only if every gate passes)"
"$UV" run --frozen pricecatcher-publish || status=1

echo "== website (Phase 6): rebuild data/site from latest"
if "$UV" run --frozen pricecatcher-site; then
  echo "== upload website -> Cloudflare Pages ($PAGES_PROJECT)"
  # Only a site that built cleanly is uploaded; otherwise the site online stays as it was.
  PATH="$NODE_BIN:$PATH" "$NODE_BIN/npx" --yes "wrangler@$WRANGLER_VERSION" pages deploy data/site \
    --project-name "$PAGES_PROJECT" --branch main --commit-dirty=true || status=1
else
  status=1
fi

echo "== backup raw copies -> $REMOTE/raw"
# Raw copies never change. --immutable makes rclone refuse to change one already in Drive,
# so a problem on the PC can't overwrite the backup. Nothing is ever deleted from Drive.
"$RCLONE" copy data/raw "$REMOTE/raw" --immutable --include "*.parquet" --stats-one-line -v || status=1

echo "== backup logs -> $REMOTE/raw"
# The logs grow every day, so they are replaced in Drive. Drive keeps recent old versions.
"$RCLONE" copy data/raw "$REMOTE/raw" --include "*.jsonl" --include "runs/*.json" --stats-one-line -v || status=1

echo "== backup quality reports -> $REMOTE/quality"
"$RCLONE" copy data/quality "$REMOTE/quality" --stats-one-line -v || status=1

echo "== backup published folders -> $REMOTE/publish"
# Published folders never change, so --immutable as for the raw copies. Folders removed
# locally after 30 days stay in Drive. latest.json and history.jsonl are replaced.
if [ -d data/publish/v ]; then
  "$RCLONE" copy data/publish/v "$REMOTE/publish/v" --immutable --stats-one-line -v || status=1
  "$RCLONE" copy data/publish "$REMOTE/publish" --include "latest.json" --include "history.jsonl" --stats-one-line -v || status=1
fi

exit $status

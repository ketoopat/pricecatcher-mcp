# Running the daily ingest on a Linux PC

The daily job (`ops/daily.sh`) runs at 21:00 Malaysia time with a systemd user timer:
1. the Phase 1 ingest (download, keep untouched copies)
2. the Phase 2 quality checks (a bad load is blocked; `data/quality/accepted.json` keeps the last good one)
3. the Phase 3 clean tables (`data/clean/`, from the accepted load only)
4. the Phase 4 summaries (`data/summary/`), then the independent recomputation and golden answers
5. the Phase 5 publish: a new dated folder in `data/publish/v/`, and `latest.json` moves to it only if every gate passed
6. the Phase 6 website: rebuild `data/site/` from `latest`, and if it built, upload it to Cloudflare Pages (https://harga-malaysia.pages.dev)
7. a backup of `data/raw/`, `data/quality/` and `data/publish/` to Google Drive, folder `pricecatcher-backup`

The pipeline runs on this PC (decided 2026-12-12). GitHub Actions only runs the tests.

Install (or reinstall after changing the files):

```bash
cp ops/systemd/pricecatcher-ingest.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now pricecatcher-ingest.timer
```

The timer runs even when you're logged out, because lingering is on (`loginctl enable-linger $USER`).

Useful commands:

| What | Command |
|---|---|
| When is the next run? | `systemctl --user list-timers pricecatcher-ingest.timer` |
| Did the last run work? | `systemctl --user status pricecatcher-ingest.service` |
| Its output | `journalctl --user -u pricecatcher-ingest.service -n 80` |
| Latest quality report | `ls -t data/quality/reports/ \| head -1` |
| Run it now | `systemctl --user start pricecatcher-ingest.service` |
| Stop the daily runs | `systemctl --user disable --now pricecatcher-ingest.timer` |
| What's live? | `uv run pricecatcher-publish --status` |
| Roll back to the previous folder | `uv run pricecatcher-publish --rollback --reason "why"` (add `--to 2026-12-10` for a given one) |
| Undo a rollback | `uv run pricecatcher-publish --release` |

A rollback **pins** `latest`: nightly runs keep publishing new folders but leave `latest` alone until you run `--release`. That way a bad day you rolled back from can't come back by itself.

A rollback changes `latest` but not the site online. To show the rolled-back numbers straight away, rebuild and upload (otherwise the next nightly run does it):

```bash
uv run pricecatcher-site
npx --yes wrangler@4.172.1 pages deploy data/site --project-name harga-malaysia --branch main --commit-dirty=true
```

## Website on Cloudflare Pages

- Project `harga-malaysia` on Aiman's Cloudflare account (free plan), address https://harga-malaysia.pages.dev. Set up 2026-12-14 with Wrangler, Cloudflare's command-line tool, pinned to 4.172.1 in `daily.sh`.
- Login: `npx --yes wrangler@4.172.1 login` (opens the browser). The login is kept in `~/.config/.wrangler/` on this PC, never in the repo. If the nightly upload fails with "not authenticated", log in again.
- Wrangler 4.172 sometimes makes a second settings folder, `~/.wrangler`, and then can't find the login. `~/.wrangler` is a link to `~/.config/.wrangler` so both names lead to the same place. If it's ever a real folder again, delete it and recreate the link: `rm -r ~/.wrangler && ln -s ~/.config/.wrangler ~/.wrangler`.
- While the site is on this test address, search engines are kept out (`"search_engines": false` in `site/config.json` writes `Disallow: /` in `robots.txt`). Turn it on when the real domain is set up.
- Free plan limits: 20,000 files per upload (the site is about 9,500) and 25 MiB per file.

## Google Drive backup

- Tool: [rclone](https://rclone.org), installed at `~/.local/bin/rclone`. Remote name: `gdrive`.
- Access scope `drive.file`: rclone can only see files it created itself, not the rest of the Drive.
- Raw copies are uploaded with `--immutable`: a copy already in Drive is never changed or deleted.
- The logs (`manifest.jsonl`, `day_hashes.jsonl`, `runs/`) are replaced each day. Drive keeps recent old versions.

One-time sign-in (run in a terminal on the PC):

```bash
rclone config create gdrive drive scope=drive.file
```

It prints a link. Over VS Code Remote-SSH, open the link on your own computer: VS Code forwards the port. Then sign in with Google and allow access.

| What | Command |
|---|---|
| What's in the backup | `rclone ls gdrive:pricecatcher-backup` |
| Restore everything | `rclone copy gdrive:pricecatcher-backup/raw data/raw` |

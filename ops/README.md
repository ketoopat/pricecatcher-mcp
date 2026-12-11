# Running the daily ingest on a Linux PC

The daily job (`ops/daily.sh`) runs at 21:00 Malaysia time with a systemd user timer:
1. the Phase 1 ingest (download, keep untouched copies)
2. the Phase 2 quality checks (a bad load is blocked; `data/quality/accepted.json` keeps the last good one)
3. a backup of `data/raw/` and `data/quality/` to Google Drive, folder `pricecatcher-backup`
It stays here until the pipeline moves to GitHub Actions.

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

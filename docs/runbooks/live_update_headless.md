# Update with StableNew closed (LAUNCH-UPDATE-CLI)

Never run `scripts\update_and_restart.ps1` by hand: without the `intent.json` the app writes, it can never confirm the
new build and rolls back after 15 minutes. With StableNew closed, run from the checkout:

```powershell
.\.venv\Scripts\python.exe -m src.app.live_update_cli update
.\.venv\Scripts\python.exe -m src.app.live_update_cli status
```

`update` refuses (`app_running`) while a StableNew holds the single-instance lock, runs the same preflight as the Update
button, writes the same intent and starts the same updater detached (this command's process is its `-OldPid`), then
exits. The updater starts StableNew and waits for its `started.json`; no marker within 15 minutes means the same local
rollback as for the button. The app collects the result on its next start, so the Update dialog shows the receipt.
`--expect-sha <sha>` refuses unless `origin/main` is that commit. Exit codes: 0 started or already current, 2 refused.

The Update button and the phone path are unchanged. See `windows_runtime_bootstrap.md` for those.

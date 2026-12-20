# Update with StableNew closed (LAUNCH-UPDATE-CLI)

Never run `scripts\update_and_restart.ps1` by hand. From the checkout, with StableNew closed:

```powershell
.\.venv\Scripts\python.exe -m src.app.live_update_cli update
.\.venv\Scripts\python.exe -m src.app.live_update_cli status
```

`update` refuses (`app_running`) while StableNew runs, else does what the Update button does and waits up to
`--wait-seconds` (1500; `0` returns at once) for the result, which the app also shows. `--expect-sha <sha>` pins
`origin/main`. No report from the new build in 15 minutes rolls it back.

Exit: 0 started or already current, 1 did not come back as asked, 2 refused, 3 still unknown (the updater goes on;
run `status`). `progress.json` in `%LOCALAPPDATA%\StableNew\live-update` names its last step.

The updater of the version being left does the install. One from before LIVE-UPDATE-UPDATER-LOST does nothing: close
StableNew, `git merge --ff-only origin/main`, start it.

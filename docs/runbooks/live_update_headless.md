# Update with StableNew closed (LAUNCH-UPDATE-CLI)

Never run `scripts\update_and_restart.ps1` by hand: without the `intent.json` the app writes, it can never confirm the
new build and rolls back after 15 minutes. With StableNew closed, run from the checkout:

```powershell
.\.venv\Scripts\python.exe -m src.app.live_update_cli update
.\.venv\Scripts\python.exe -m src.app.live_update_cli status
```

`update` refuses (`app_running`) while a StableNew holds the single-instance lock, runs the same preflight as the Update
button, writes the same intent, starts the same updater and then waits for this attempt's result. The updater starts
StableNew and waits for its `started.json`; no marker within 15 minutes means the same local rollback as for the button.
The app collects the result on its next start, so the Update dialog and the phone show the receipt.
`--expect-sha <sha>` refuses unless `origin/main` is that commit.

Exit codes: 0 the new build reported in (or already current); 1 it did not (the message says why); 2 refused before
anything started; 3 no result within `--wait-seconds` (default 1500; `0` returns at once). The updater runs on its own,
so a closed terminal or a shell time limit does not stop it: run `status` to read the result.

State is in `%LOCALAPPDATA%\StableNew\live-update`: `progress.json` names the updater's last step (`waiting_for_exit`,
`checking`, `fast_forwarding`, `starting_new_build`, `rolling_back`) while an attempt is pending. An updater that ends
without a result is reported `updater_lost` at the next look, with that step.

**An update installs with the updater of the version being left.** A checkout from before LIVE-UPDATE-UPDATER-LOST
starts an updater that exits without doing anything (`DETACHED_PROCESS`), so the first update past that fix is by hand:
close StableNew, run `git merge --ff-only origin/main` in the live checkout, start StableNew.

The Update button and the phone path are unchanged. See `windows_runtime_bootstrap.md` for those.

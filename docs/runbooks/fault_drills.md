# Fault drills (AUDIT-20A)

Five drills, under an hour. `tools/fault_drill_check.py` reads what they leave; it writes nothing.

## Safety and setup

Run none while a long or paid job is queued. Never edit the live database; copy it. GPU loss and low disk are not
drilled. An agent only tests the checker and runs it on paths the owner gives. "Small job": one 512x512 image, about
30 steps. Note each timed drill's start (`Get-Date -Format s`).

```powershell
$Main = 'C:\Users\rob\projects\StableNew-main'
$Drill = 'C:\Users\rob\qual\tmp\fault-drills'
New-Item -ItemType Directory -Force $Drill
```

## D1 app-killed

1. Note the time. Queue the small job; wait until it generates.
2. Task Manager, Details (add the Command line column): End task on StableNew's `python.exe` only.
3. Start StableNew, look at History, close it normally.
4. Run `Copy-Item "$Main\state\jobs.sqlite3*" $Drill -Force`.

- See: with no picture made yet and Forge started by StableNew, the row says "put back after a crash" and the job runs
  again. With a picture made, or a Forge you started, it failed as interrupted and does not run by itself.
- Evidence: the copy counts its interruption, or has it `failed`, `INTERRUPTED_RESTART_ACTION_REQUIRED`.
- Put back: nothing; **Replay Job** if wanted.

## D2 backend-stopped

1. Note the time. Queue the small job; wait until it generates.
2. End the Forge `python.exe` (`launch.py`) in Task Manager.
3. Wait 5 minutes. Start Forge yourself if StableNew did not start it.

- See: WebUI work held, then released. A dispatched job fails and is not replayed.
- Evidence: log `WEBUI_OUTAGE | outage_confirmed`, then `hold_released`.
- Put back: Forge running; cancel unwanted queued jobs.

## D3 close-hung

1. Note the time. Queue the small job; wait until it generates.
2. `resmon`, CPU tab: right-click Forge's `python.exe`, Suspend process.
3. Close StableNew's window; wait 60 seconds.

- See: no StableNew `python.exe` left.
- Evidence: log `[shutdown] result=COMPLETE`, or the job database closed and `Hard exit forced`.
- Put back: resume or end Forge. The job may be queued again on the next start.

## D4 db-restore

A backup in `$Main\state\backups` appears a few minutes after a start, at most daily.

1. Copy the newest twice:

```powershell
$B = (Get-ChildItem "$Main\state\backups\jobs-*.sqlite3" | Sort-Object Name)[-1]; Copy-Item $B "$Drill\restored.sqlite3"; Copy-Item $B "$Drill\damaged.sqlite3"
```

2. Damage the second copy:

```powershell
$f = [IO.File]::OpenWrite("$Drill\damaged.sqlite3"); [void]$f.Seek(4096, 'Begin'); $f.Write([byte[]](,255 * 8192), 0, 8192); $f.Close()
```

- See: nothing in the app.
- Evidence: the restored copy passes SQLite's check, the damaged one does not.
- Put back: nothing.

## D5 network-cut

Needs a paired phone gateway; not over remote desktop.

1. Note the time. With StableNew synced, turn off the PC's network for 3 minutes, then on.
2. Wait for `Synced.` in the phone dialog, then close StableNew.
3. Run `Copy-Item "$env:LOCALAPPDATA\StableNew\review-gateway\ledger.sqlite3*" $Drill -Force`.

- See: "The review gateway is not reachable", then `Synced.` with nothing pressed.
- Evidence: log `Review gateway sync paused: offline`, then a later pull in the ledger copy.
- Put back: network on.

## Check

Replace D1 to D5 with the noted times; leave out the options of a drill you did not run.

```powershell
& "$Main\.venv\Scripts\python.exe" "$Main\tools\fault_drill_check.py" --logs "$Main\logs" --app-killed D1 --jobs-copy "$Drill\jobs.sqlite3" --backend-stopped D2 --close-hung D3 --restored "$Drill\restored.sqlite3" --damaged "$Drill\damaged.sqlite3" --network-cut D5 --ledger-copy "$Drill\ledger.sqlite3"
```

`PASS`, `FAIL`, `LOOK` (check Task Manager) or `SKIP`. A pass is not a qualification.

## Put everything back

Network on, no suspended process, then `Remove-Item $Drill -Recurse -Force`.

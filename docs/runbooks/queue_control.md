# Queue control for sessions on this PC (QUEUE-API)

While the desktop app runs, a script on the same PC can read and steer its queue: `tools/queue_control.py`, standard
library only. The app listens on 127.0.0.1 (a free port) and writes the port and a per-run token to
`%LOCALAPPDATA%\StableNew\queue-control\endpoint.json`; the file goes when the app stops. Calls are logged in the app
log (`[queue-control] <caller>: ...`) and run on the GUI thread, so the Queue panel and the phone change as after a click.

```
python tools/queue_control.py status [--json] [--caller NAME]   # paused, running job, queued ids in order, idle
python tools/queue_control.py pause | resume
python tools/queue_control.py move JOB_ID up|down|front|back    # a waiting job only, via queue_commands.edit_job
python tools/queue_control.py wait-idle --timeout SECONDS       # idle = nothing running, nothing queued
```

Exit codes: 0 done, 1 refused or failed, 2 app not running (no file, stale file or no answer; never a hang), 3 wait-idle
timed out. There is no cancel, clear, remove or submit. Before and after a GPU run: check `status`, `pause` while you
run, `resume` when you are done (resume right away when the job ends or fails). The app needs a restart to offer it
after an update. Phone reordering is not part of this.

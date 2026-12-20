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
python tools/queue_control.py hold --timeout SECONDS -- COMMAND [ARGS...]   # a GPU job with the queue held
```

Exit codes: 0 done, 1 refused or failed, 2 app not running (no file, stale file or no answer; never a hang), 3 wait-idle
or hold timed out. There is no cancel, clear, remove or submit. The app needs a restart to offer it after an update.
Phone reordering is not part of this.

For a GPU run, put the runner after `hold`. It pauses the queue, waits up to SECONDS for the running job to end, runs
the command and resumes the queue right after, also when the command fails or you press Ctrl-C. Waiting jobs stay
queued. A queue that was already paused is left paused. `hold` returns the command's own exit code; if the resume fails it
says so and never returns 0. Ending `hold` itself from Task Manager leaves the queue paused: then run `resume`.

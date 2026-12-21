# Queue control for sessions on this PC (QUEUE-API)

While the app runs, `tools/queue_control.py` on the same PC can read and steer its queue. The app listens on 127.0.0.1
and writes its port and a per-run token to `%LOCALAPPDATA%\StableNew\queue-control\endpoint.json`, gone when it stops.
Calls are logged (`[queue-control] <caller>: ...`) and run on the GUI thread, so the Queue panel and the phone follow.

```
python tools/queue_control.py status [--json] [--caller NAME]   # paused, running job, queued ids in order, idle
python tools/queue_control.py pause | resume
python tools/queue_control.py move JOB_ID up|down|front|back    # a waiting job only, via queue_commands.edit_job
python tools/queue_control.py wait-idle --running-only --timeout SECONDS   # after pause: nothing running, queued jobs ignored
python tools/queue_control.py wait-idle --timeout SECONDS       # idle = nothing running AND nothing queued (never true while a paused queue holds jobs)
python tools/queue_control.py hold --timeout SECONDS -- COMMAND [ARGS...]   # a GPU job with the queue held
python tools/queue_control.py close --timeout SECONDS --caller NAME          # end the app through its graceful exit
```

Exit codes: 0 done, 1 refused or failed, 2 app not running (never a hang), 3 timed out (`close`: the app is still up). There is no cancel, clear, remove
or submit. After an update the app needs a restart to offer it.

Put every GPU run's command after `hold`: it pauses the queue, waits for the running job, runs the command and resumes,
also after a failure or Ctrl-C. A queue already paused stays paused. It returns the command's exit code, never 0 if the
resume fails. Ending `hold` from Task Manager leaves the queue paused: run `resume`.

## Closing the app (APP-CLOSE-CLI)

`close` runs the app's graceful exit (the update restart's) and returns 0 only once its process (the endpoint file's
pid, matched by start time) has ended. It never kills and has no force option. It is **refused, exit 1, app untouched**
while a job runs or stops, while the queue is not paused and jobs wait, while an ADetailer draft cannot be saved, while a
dialog is open or the app is closing. Check and scheduling are one GUI-thread call; the exit runs 0.5 s after the answer
"closing", because it stops the endpoint. "Unknown operation": the app needs its update first.

A paused queue **stays paused across a restart** (saved as `queue_paused`; test
`test_a_paused_queue_is_still_paused_after_a_restart`). Order for a GPU test: `pause`, `wait-idle --running-only`,
`close --timeout 120`, the work, start the app (`Start-Process ...launch_stablenew.bat`; no start command), `resume`.

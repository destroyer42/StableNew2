# Queue control for sessions on this PC (QUEUE-API)

While the app runs, `tools/queue_control.py` on the same PC can read and steer its queue. The app listens on 127.0.0.1
and writes its port and a per-run token to `%LOCALAPPDATA%\StableNew\queue-control\endpoint.json`, gone when it stops.
Calls are logged (`[queue-control] <caller>: ...`) and run on the GUI thread, so the Queue panel and the phone follow.

```
python tools/queue_control.py status [--json] [--caller NAME]   # paused, running job, queued ids in order, idle
python tools/queue_control.py pause | resume
python tools/queue_control.py move JOB_ID up|down|front|back    # a waiting job only
python tools/queue_control.py wait-idle --running-only --timeout SECONDS   # after pause: nothing running, queued jobs ignored
python tools/queue_control.py wait-idle --timeout SECONDS       # idle = nothing running AND nothing queued (never true while a paused queue holds jobs)
python tools/queue_control.py hold --timeout SECONDS -- COMMAND [ARGS...]   # a GPU job with the queue held
python tools/queue_control.py close --timeout SECONDS   # end the app
```

Exit codes: 0 done, 1 refused or failed, 2 app not running (never a hang), 3 timed out. There is no cancel, clear, remove
or submit. After an update the app needs a restart to offer it.

Put every GPU run's command after `hold`: it pauses the queue, waits for the running job, runs the command and resumes,
also after a failure or Ctrl-C. A queue already paused stays paused. It returns the command's exit code, never 0 if the
resume fails. Ending `hold` from Task Manager leaves the queue paused: run `resume`.

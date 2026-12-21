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

`close` asks the app to exit through its own graceful exit (the one the update restart uses) and returns 0 only once the
app's process, the pid in `endpoint.json` recognised by its start time (a reused pid is not taken for it), has ended.
It never kills anything and has no force option. It is **refused with exit 1 and the app untouched** while a job runs or
is stopping; while the queue is not paused and jobs wait; while an ADetailer draft cannot be saved; while a dialog is
open; or while the app is already closing. The check and the scheduling of the exit are one call on the GUI thread, so no
job starts in between. The exit runs from the GUI loop half a second after the answer ("closing") left, because it stops
the endpoint. Exit 2: app not running. An app that answers "unknown operation" has no `close` yet: it needs its update
(the first close of such an app is the owner's X button).

A paused queue **stays paused across a restart**: `pause` is saved as the `queue_paused` setting and the next start loads
it (`JobQueue._restore_repository_projection`; test `test_a_paused_queue_is_still_paused_after_a_restart`). Whoever pauses
for a GPU test must therefore `resume` after starting the app again.

Full order for a GPU test with the app closed:

1. `pause --caller NAME`
2. `wait-idle --running-only --timeout N --caller NAME`
3. `close --timeout 120 --caller NAME`
4. the work (GPU job)
5. start the app (the existing `Start-Process ...launch_stablenew.bat` form; there is no start command)
6. `resume --caller NAME` once the app is up (the queue is still paused)

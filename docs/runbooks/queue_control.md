# Queue control for sessions on this PC (QUEUE-API)

`tools/queue_control.py` reads and steers the running app's queue. The app listens on 127.0.0.1; port and per-run token
are in `%LOCALAPPDATA%\StableNew\queue-control\endpoint.json`. Calls are logged and the Queue panel and phone follow.

```
python tools/queue_control.py status [--json] [--caller NAME]
python tools/queue_control.py pause | resume
python tools/queue_control.py move JOB_ID up|down|front|back    # a waiting job
python tools/queue_control.py wait-idle [--running-only] [--pc-only] --timeout SECONDS
python tools/queue_control.py hold [--pc-only] --timeout SECONDS -- COMMAND [ARGS...]
python tools/queue_control.py close --timeout SECONDS   # end the app
```

Exit codes: 0 done, 1 refused or failed, 2 app not running, 3 timed out. No cancel, clear, remove or submit. After an
update, restart the app to get it.

`wait-idle` counts queued jobs too, unless `--running-only`. It, `hold` and `close` wait for the jobs of every computer;
`--pc-only` ignores a job on the Mac, for work that needs only this PC's graphics card.

Run every GPU job through `hold`: it pauses, waits for the running job, runs the command and resumes, also on failure.
An already paused queue stays paused. Exit code: the command's, never 0 if the resume fails. After a Task Manager
kill, run `resume`.

A diffusers script beside the app (the Ideogram LoRA check) first calls
`RuntimeTransitionCoordinator().prepare_for_waiting("diffusers", wait_seconds=180)` to let the app's idle keep-warm
ComfyUI close; nothing is stopped.

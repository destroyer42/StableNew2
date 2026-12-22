# Closing the app from a script (APP-CLOSE-CLI)

`python tools/queue_control.py close --timeout SECONDS --caller NAME` (see `queue_control.md`) runs the app's graceful exit,
the update restart's, and returns 0 only once its process (the endpoint file's pid, matched by start time) has ended.
It never kills and has no force option; still up at the timeout is exit 3, app not running exit 2.

It is **refused, exit 1, app untouched** while a job runs or stops, while the queue is not paused and jobs wait, while an
ADetailer draft cannot be saved, while a dialog is open or the app is already closing. Check and scheduling are one
GUI-thread call; the exit runs 0.5 s after the answer "closing", because it stops the endpoint. An app that answers
"unknown operation" needs its update first.

A paused queue **stays paused across a restart** (saved as `queue_paused`; test
`test_a_paused_queue_is_still_paused_after_a_restart`). Order for a GPU test: `pause`, `wait-idle --running-only`,
`close --timeout 120`, the work, start the app (`Start-Process ...launch_stablenew.bat`; there is no start command), `resume`.

## Started from another program

A program such as the Claude desktop app may keep what it starts in a Windows job object, and Windows ends every member
without a clean shutdown when that program closes or is updated. The launcher then has Windows start the app outside
that job (`scripts/start_outside_job.ps1`; no admin right, nothing installed), with the same environment, a minimized
console of its own and the same exit code. The live updater leaves the job itself. A start from Explorer is unchanged.
The app log has one `Start route:` line; `inside:` there, or a yellow warning from the launcher, means that it could not
leave and will end with that program.

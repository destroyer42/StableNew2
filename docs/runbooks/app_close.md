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

Started from a program that ends its children (Claude): the launcher starts the app outside its Windows job
(`scripts/start_outside_job.ps1`). `Start route: inside` in the log: it could not, and ends with that program.

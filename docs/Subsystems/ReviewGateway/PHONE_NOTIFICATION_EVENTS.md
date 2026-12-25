# Phone notifications: when one is sent

Code: `push_events.py`, tests `test_push_events.py` and `test_phone_runs.py`. What a push may hold and where it goes:
[PHONE_NOTIFICATIONS.md](PHONE_NOTIFICATIONS.md).

A thread of the gateway looks every 15 seconds. One push for each event:

| Code | When |
| --- | --- |
| `needs_you` | A new rating task is ready. |
| `run_finished` | The last job of a run ended. |
| `job_trouble` | A job failed, or a hold that needs the owner has lasted 2 minutes. |
| `pc_offline` | The PC has not asked for 10 minutes (30 while its last word was that it is updating); once an absence. |
| `queue_quiet` | After running, the queue was idle and empty for over 5 minutes. Not when the last job failed or a hold stopped it. |
| `queue_paused` | The queue has been paused with jobs waiting for 30 minutes; once a pause. |

- **Holds that need the owner** (the `queue` section's `held`): `gpu`, `runtime`, `video`. Not `closing`, `update` or
  `backend` (waiting for Forge), nor the owner's own pause.
- **A pause** is not trouble, whoever set it. Left in place for 30 minutes while jobs wait, it is told once
  (`queue_paused`), counted from when the gateway first saw the queue paused with work waiting; resuming it, or an
  empty queue, starts the count again. The Queue tab says who paused it and since when (`pause_note`).
- **A run** is what was submitted together: one batch, or jobs announced within 2 seconds of each other. None is told for a
  run whose last job was cancelled, nor for one in which no job completed (`job_trouble` said so). The PC works it out
  (`src/app/phone_runs.py`, open runs in `phone_runs.json` beside the live-update files) and sends `pc_status.runs` to a
  gateway that lists `pc_runs`. An older PC or gateway gives no `run_finished`.
- **Quiet hours** are 22:00 to 05:00 in `notify_zone` (setting, default `America/New_York`; zone data from the `tzdata`
  package). Codes in them are collected, and one `morning_summary` follows at 05:00 if there were any.
- **State** is one row in `push.sqlite3`, written before sending: a crash can lose a push, never repeat one. It is
  removed while no phone is subscribed, so the first one is told nothing old. A failure ends in the log.

**Not seen:** a running job that hangs. Nothing the PC sends today shows it. A job shorter than one look can also pass
without starting the queue-quiet timer.

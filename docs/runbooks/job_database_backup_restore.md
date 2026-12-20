# Job database backup and restore (BACKUP-OFF-DISK)

Code: `src/queue/job_database_backup.py` (the copy) and `src/app/job_database_care.py` (when it runs).
Drill test: `tests/queue/test_job_database_backup.py::test_restore_drill_on_copies_only`.

## Where the copies are

- Daily, while no job runs, the app makes one verified copy of `state/jobs.sqlite3`. A new copy is made only when the
  newest one is a day old.
- **Second drive:** `D:\StableNew-Backups\daily\jobs-<UTC stamp>.sqlite3`. The 7 newest are kept (`KEEP_OFF_DISK_COPIES`).
- **C:** `state/backups/` keeps only the newest copy (`KEEP_LOCAL_COPIES_WITH_OFF_DISK`) for a fast restore.
- If `D:\StableNew-Backups` is missing, D: has less than twice the database size free, or the copy fails, the copy stays
  on C: only, the two newest are kept there (`KEEP_COPIES`), and the app log says why ("Backup is only on drive C: ...").
  Fix D: and the next daily copy goes back there.
- When no copy has reached D: for over 48 hours, the PC shows a warning once per start (and in its log) and the phone shows
  the same line on its home screen (`pc_status.notices`, gateway feature `pc_notices`). It never blocks anything and clears
  by itself when a copy lands on D:.
- The app deletes only files named `jobs-<stamp>.sqlite3` in those two folders. Anything else in
  `D:\StableNew-Backups` (for example `jobs-before-compact-<stamp>.sqlite3`) is never touched.
- The new location takes effect when the PC app is updated to the version that has this change.

## Restore (the app is closed)

1. Close StableNew completely.
2. Make a folder, for example `state\damaged-<date>`, and **move** (do not delete) `jobs.sqlite3`, `jobs.sqlite3-wal` and
   `jobs.sqlite3-shm` into it.
3. Pick the newest copy: the highest stamp among `D:\StableNew-Backups\daily\` and `state\backups\`.
4. Copy it to `state\jobs.sqlite3` (copy, do not move: the backup stays as it was).
5. Check it before starting the app: `python -c "import sqlite3; print(sqlite3.connect('state/jobs.sqlite3').execute('PRAGMA integrity_check').fetchone())"`
   must print `('ok',)`, and `SELECT COUNT(*) FROM jobs` should be close to what you expect.
6. Start StableNew. Work done after the backup was made is not in it.

## Drill

The drill test runs steps 2 to 5 on a small temporary database and its backups under pytest's temporary folder: it makes
a backup on a stand-in second drive, damages the stand-in live file, sets it aside, restores the backup, and checks the
integrity check and the row count. It never touches `state/jobs.sqlite3` or the real D:. To rehearse on the real files,
do it on copies: copy a backup to a scratch folder and run step 5 there.

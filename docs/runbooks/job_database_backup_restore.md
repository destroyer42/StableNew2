# Job database backup and restore (BACKUP-OFF-DISK)

Only the job database is covered here; [user data and the Motion Library](user_data_backup_restore.md) have their own
copies. Output pictures and video, models and motion previews have none. Nothing leaves this PC unless an off-PC backup
folder is set.

Code: `src/queue/job_database_backup.py`, `src/app/job_database_care.py`.

## Copies

- Made at most daily, while no job runs, and verified.
- `D:\StableNew-Backups\daily\jobs-<UTC stamp>.sqlite3`: 7 kept. `state\backups\`: the newest one.
- If D: cannot be used, two stay in `state\backups\` and the app log says why. After 48 hours the PC and phone warn.
- The app deletes only `jobs-<stamp>.sqlite3` files in those two folders.

## Off-PC copy

With an Engine Settings > **Off-PC backup folder** set, `StableNew-job-database\` there gets the newest verified daily
copy and keeps 2. It is written as `.partial`, read back and compared by SHA-256, then renamed; a `.partial` file is never
a copy. One already there with the same name and size is not read again, so later damage on the share is not noticed
until the `integrity_check` of a restore. Without a verified copy on the PC the app log says so. It is **not encrypted**.

To restore from it, follow the steps below and take the file in step 3 from that folder. A copy that was cut short leaves
no `.sqlite3` file of that day: use the highest stamp ending in `.sqlite3`.

## Restore (app closed)

`state` is `C:\Users\rob\projects\StableNew-main\state`; run commands from `StableNew-main`.

1. Close StableNew completely.
2. **Move** (do not delete) `jobs.sqlite3`, `-wal` and `-shm` into `state\damaged-<date>`.
3. Pick the highest stamp of the daily copies (never a `jobs-before-compact-*` or `*.pre-*` file).
4. Copy it to `state\jobs.sqlite3`.
5. `.venv\Scripts\python.exe -c "import sqlite3; print(sqlite3.connect('state/jobs.sqlite3').execute('PRAGMA integrity_check').fetchone())"`
   must print `('ok',)`.
6. Check `SELECT status, COUNT(*) FROM jobs GROUP BY status`. Queued jobs can start at launch: the copy keeps the
   auto-run and pause settings.
7. Start StableNew. Later work is not in it.

Output files are not restored: history may name files that are gone, and lacks newer ones.

Drill (temporary files only): `tests/queue/test_job_database_backup.py::test_restore_drill_on_copies_only`.

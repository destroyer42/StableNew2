# Job database and user data: backup and restore (BACKUP-OFF-DISK, USER-DATA-BACKUP)

The app backs up two things a day: the job database, and the [user data](#user-data-copy-user-data-backup) that exists
only on this PC. **Not backed up:** generated pictures and video (`output`), source pictures, motion previews, models,
the output library, the managed runtimes, `state` apart from the job database, and anything in git. Both copies are
inside this PC: nothing is copied off it.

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

## Restore the job database (the app is closed)

All `state` paths below are in the folder the app runs from, `C:\Users\rob\projects\StableNew-main\state`.

1. Close StableNew completely.
2. Make a folder, for example `state\damaged-<date>`, and **move** (do not delete) `jobs.sqlite3`, `jobs.sqlite3-wal` and
   `jobs.sqlite3-shm` into it.
3. Pick the newest copy: the highest stamp among `D:\StableNew-Backups\daily\` and `state\backups\`.
   Do not pick a `jobs-before-compact-*` or `*.pre-*` file: those are not the daily copies.
4. Copy it to `state\jobs.sqlite3` (copy, do not move: the backup stays as it was).
5. Check it before starting the app, from `C:\Users\rob\projects\StableNew-main`:
   `.venv\Scripts\python.exe -c "import sqlite3; print(sqlite3.connect('state/jobs.sqlite3').execute('PRAGMA integrity_check').fetchone())"`
   must print `('ok',)`, and `SELECT COUNT(*) FROM jobs` should be close to what you expect.
6. **Check for queued jobs** (`SELECT status, COUNT(*) FROM jobs GROUP BY status`). The copy keeps the queue's auto-run
   and pause settings, so jobs that were queued when it was made can start at launch.
7. Start StableNew. Work done after the backup was made is not in it.

Output files are not restored. History may name files that are gone, and lacks files made after the backup.

## User data copy (USER-DATA-BACKUP)

Code: `src/app/user_data_backup.py`. It runs in the same pass as the database copy: at most daily, while no job runs.

- **Where:** `D:\StableNew-Backups\user-data\user-data-<UTC stamp>\`, 7 kept. While D: cannot be used:
  `state\backups\user-data\`, 2 kept. Only this app's account, SYSTEM and Administrators can open the folder.
- **What:** settings, global prompts, recipes and generation profiles, prompt packs (with quarantine and migration
  backups), the private catalogue (`docs\private`), `data\learning`, the photo optimize records, storyboard
  trees, the two motion library settings files, the review gateway's ledger and task records, and the pairing files.
- Only text, JSON, SQLite, ZIP and `.dpapi` files. Pictures, clips and models are never copied.
- A file over 1.5 GB, or one that would take the copy over 2 GB, is left out; the app log and `manifest.json` name it.
- `manifest.json` lists every file with its size and SHA-256, and in `sources` the folder each top folder came from.

### Restore (the app is closed)

1. Close StableNew completely.
2. Take the newest `user-data-<stamp>` folder. `manifest.json` says where each top folder belongs.
3. Move the current folder or file aside (do not delete it), then copy the one from the backup to that place. Restore
   only what you lost. For `review-gateway`, also move `ledger.sqlite3-wal` and `ledger.sqlite3-shm` aside, and keep the
   existing motion previews and task pictures: the copy has none.
4. Some record names are long: if Explorer or `Copy-Item` reports a path as too long, copy the folder with `robocopy`.
5. To check a file: `Get-FileHash <file> -Algorithm SHA256` must match the manifest.

**On another PC or Windows account** the `.dpapi` files (phone pairing and gateway settings) cannot be opened: leave
them out and pair again. Everything else restores. Paths recorded inside the ledger and the learning records still name
the old PC's folders.

## Drill

The drill test runs steps 2 to 5 on a small temporary database and its backups under pytest's temporary folder: it makes
a backup on a stand-in second drive, damages the stand-in live file, sets it aside, restores the backup, and checks the
integrity check and the row count. It never touches `state/jobs.sqlite3` or the real D:. To rehearse on the real files,
do it on copies: copy a backup to a scratch folder and run step 5 there.

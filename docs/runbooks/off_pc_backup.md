# Off-PC backup (USER-DATA-BACKUP, OFF-PC-COPY-2, OUTPUT-COPY-RESTORE)

Code: `copy_off_pc` in `src/app/user_data_backup.py` and `src/app/off_pc_copy.py`, and `src/app/kept_output_copy.py`, run by `src/app/job_database_care.py`.

## What is copied

Engine Settings > **Off-PC backup folder**: an existing network share, external drive or synced folder. Empty is off. It
gets these things, each on its own: one that fails does not stop the others.

- `StableNew-user-data\user-data-<UTC stamp>\`: the newest [user data copy](user_data_backup_restore.md), 1 kept.
- `StableNew-motion-library\`: `library.json`, `managed\`, `thumbs\` and `library-versions\`.
- `StableNew-job-database\jobs-<UTC stamp>.sqlite3`: the newest verified daily
  [job database backup](job_database_backup_restore.md), never the live database, 2 kept.
- `StableNew-kept-outputs\`: the pictures and clips marked Keep or Favorite, only when that is
  switched on: [copy and restore](kept_output_copy_restore.md).

- A `.partial` file or folder is incomplete: never use it.
- Nothing is copied while a job runs; a copy under way stops and starts again later. A missing folder is never created
  and is tried again every 30 minutes, a failed part after 6 hours. A part that does not fit is not copied, and without a
  verified database backup that part is left out. The app log says why, and the phone's status line shows that the copy
  is failing until that part succeeds. No folder set is not a failure. Another folder is tried at once.
- When the live database fails its check, the check is repeated after 6 hours and the other parts go on. Until it passes,
  only an older verified backup is there, and the phone says so.
- **Not encrypted** (except `.dpapi`): whoever can open the folder can read it, and a synced folder uploads it.

## What counts as unchanged

Each file written is read back and compared by SHA-256. It is not read again on later days:

- Motion Library: unchanged when the copy there has the same size and file time (within 2 seconds).
- Job database: unchanged when the copy there has the same name and size.

So damage on the share that keeps these, or an edit on the PC that keeps size and time, is not noticed. To have one file
written again, delete it on the share.

## Motion Library

- Clips the library only **links** have no copy of their files there; the app log names them. Back those up yourself.
- Clips removed from the library stay on the share. The app deletes there only its own `.partial` files, database copies
  beyond 2 and, in `library-versions\`, `library-<UTC stamp>.json` beyond the newest 7.
- A version is added when `library.json` changed.

### Restore (app closed)

1. Move the current library folder aside (do not delete it). `%LOCALAPPDATA%\StableNew\motion_library.json` names it.
2. Make the folder again and copy `library.json`, `managed` and `thumbs` from `StableNew-motion-library` into it.
3. Start StableNew. Linked clips point at their old paths: relink any that moved.
4. For an older state, use a file from `library-versions\` as `library.json`. Clips removed since then are still on the
   share.

A managed file is named after its SHA-256, so `Get-FileHash` checks it.

`library.json` is written last. A copy that was cut short therefore still has the previous `library.json`, which names only
files that are there; newer files may lie beside it unnamed. A first copy that was cut short has no `library.json`: it is
not a library yet.

## Restore the job database or user data

Follow their runbooks and take the files from the folders above. A database copy that was cut short leaves no `.sqlite3`
file of that day: use the highest stamp ending in `.sqlite3`.

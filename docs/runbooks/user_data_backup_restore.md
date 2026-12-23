# User data backup and restore (USER-DATA-BACKUP)

Code: `src/app/user_data_backup.py`, in the same pass as the [job database copy](job_database_backup_restore.md): at most
daily, while no job runs.

## Copies

- `D:\StableNew-Backups\user-data\user-data-<UTC stamp>\`: 7 kept. While D: cannot be used:
  `state\backups\user-data\`, 2 kept. Only this app's account, SYSTEM and Administrators can open them.
- Holds text, JSON, SQLite, ZIP and `.dpapi` files of the folders in `default_sources`, and source pictures: Photo
  Optimize originals, phone uploads, identity references. Never generated pictures, clips or models. Motion Library
  videos are not in these copies; they go off the PC by themselves (below).
- Unchanged pictures are hard links to the previous copy: never edit a file inside a copy.
- Limits: 1.5 GB a file, 2 GB a copy, 5 GB of pictures. `manifest.json` lists what was left out, every file's size and
  SHA-256, and in `sources` where each top folder came from.

## Off-PC copy

- Engine Settings > **Off-PC backup folder**: an existing network share, external drive or synced folder. Empty is off.
- Gets three things, each on its own: one that fails does not stop the others.
  - `StableNew-user-data\user-data-<UTC stamp>\`: the newest user data copy, 1 kept.
  - `StableNew-motion-library\`: `library.json`, `managed\`, `thumbs\` and `library-versions\` (below).
  - `StableNew-job-database\jobs-<UTC stamp>.sqlite3`: the newest verified backup, never the live database, 2 kept. See
    the [job database runbook](job_database_backup_restore.md).
- `.partial` is incomplete: never use it.
- Nothing is copied while a job runs; a copy under way stops and starts again later. A missing folder is never created
  and is tried again every 30 minutes, a failed part after 6 hours. A part that does not fit is not copied. The app log
  says why.
- **Not encrypted** (except `.dpapi`): whoever can open the folder can read it, and a synced folder uploads it.

### Motion Library

- Only new or changed files are written, and each is read back and compared by SHA-256.
- A file is taken as unchanged when the copy there has the same size and file time (within 2 seconds); it is not read
  again. So damage on the share that keeps both, or an edit on the PC that keeps both, is not noticed. To have one file
  written again, delete it on the share.
- Clips the library only **links** have no copy of their files there; the app log names them. Back those up yourself.
- Clips removed from the library stay on the share. The app deletes there only its own `.partial` files and, in
  `library-versions\`, `library-<UTC stamp>.json` beyond the newest 7. A version is added when `library.json` changed.
- `library.json` is written last. A copy that was cut short therefore still has the previous `library.json`, which names
  only files that are there; newer files may lie beside it unnamed. A first copy that was cut short has no
  `library.json`: it is not a library yet.

## Restore (app closed)

1. Close StableNew. Take the newest `user-data-<stamp>` folder and read `sources` in its `manifest.json`.
2. Move the current folder or file aside (do not delete it), then copy the one from the backup there. Restore only what
   you lost. The copy has no results, clips or previews: keep the existing ones.
3. For `review-gateway`, also move `ledger.sqlite3-wal` and `ledger.sqlite3-shm` aside.
4. If a path is too long for Explorer, use `robocopy`. `Get-FileHash <file>` must match the manifest.

### Restore the Motion Library (app closed)

1. Move the current library folder aside (do not delete it). `%LOCALAPPDATA%\StableNew\motion_library.json` names it.
2. Make the folder again and copy `library.json`, `managed` and `thumbs` from `StableNew-motion-library` into it.
3. Start StableNew. Linked clips point at their old paths: relink any that moved.
4. For an older state, use a file from `library-versions\` as `library.json`. Clips removed since then are still on the
   share.

A managed file is named after its SHA-256, so `Get-FileHash` checks it without a manifest.

**On another PC or Windows account** `.dpapi` files cannot be opened: leave them out and pair the phone again. Paths
inside the ledger and learning records still name the old PC's folders.

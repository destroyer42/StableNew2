# User data backup and restore (USER-DATA-BACKUP)

Code: `src/app/user_data_backup.py`, in the same pass as the [job database copy](job_database_backup_restore.md): at most
daily, while no job runs.

## Copies

- `D:\StableNew-Backups\user-data\user-data-<UTC stamp>\`: 7 kept. While D: cannot be used:
  `state\backups\user-data\`, 2 kept. Only this app's account, SYSTEM and Administrators can open them.
- Holds text, JSON, SQLite, ZIP and `.dpapi` files of the folders in `default_sources`, and source pictures: Photo
  Optimize originals, phone uploads, identity references. Never generated pictures, clips, models or Motion Library videos.
- Unchanged pictures are hard links to the previous copy: never edit a file inside a copy.
- Limits: 1.5 GB a file, 2 GB a copy, 5 GB of pictures. `manifest.json` lists what was left out, every file's size and
  SHA-256, and in `sources` where each top folder came from.

## Off-PC copy

- Engine Settings > **Off-PC backup folder**: an existing network share, external drive or synced folder. Empty is off.
- Gets the newest copy as `StableNew-user-data\user-data-<UTC stamp>\`, 1 kept. `.partial` is incomplete: never use it.
- A missing folder is tried again every 30 minutes, a failed copy after 6 hours; the app log says why.
- **Not encrypted** (except `.dpapi`): whoever can open the folder can read it, and a synced folder uploads it.

## Restore (app closed)

1. Close StableNew. Take the newest `user-data-<stamp>` folder and read `sources` in its `manifest.json`.
2. Move the current folder or file aside (do not delete it), then copy the one from the backup there. Restore only what
   you lost. The copy has no results, clips or previews: keep the existing ones.
3. For `review-gateway`, also move `ledger.sqlite3-wal` and `ledger.sqlite3-shm` aside.
4. If a path is too long for Explorer, use `robocopy`. `Get-FileHash <file>` must match the manifest.

**On another PC or Windows account** `.dpapi` files cannot be opened: leave them out and pair the phone again. Paths
inside the ledger and learning records still name the old PC's folders.

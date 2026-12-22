# User data backup and restore (USER-DATA-BACKUP)

Code: `src/app/user_data_backup.py`. It runs in the same pass as the
[job database copy](job_database_backup_restore.md): at most daily, while no job runs. It is not an off-PC copy.

## Copies

- `D:\StableNew-Backups\user-data\user-data-<UTC stamp>\`: 7 kept. While D: cannot be used:
  `state\backups\user-data\`, 2 kept. Only this app's account, SYSTEM and Administrators can open the folder.
- Holds: settings, global prompts, recipes and generation profiles, prompt packs (with quarantine and migration
  backups), the private catalogue (`docs\private`), `data\learning`, photo optimize records, storyboard trees, the
  motion library settings, the review gateway's ledger and task records, and the pairing files.
- Only text, JSON, SQLite, ZIP and `.dpapi` files. Pictures, clips and models are never copied.
- A file over 1.5 GB, or one that would take the copy over 2 GB, is left out; the app log and `manifest.json` name it.
- `manifest.json` lists every file with its size and SHA-256; `sources` says where each top folder came from.

## Restore (app closed)

1. Close StableNew completely.
2. Take the newest `user-data-<stamp>` folder and read `sources` in its `manifest.json`.
3. Move the current folder or file aside (do not delete it), then copy the one from the backup to that place. Restore
   only what you lost.
4. For `review-gateway`, also move `ledger.sqlite3-wal` and `ledger.sqlite3-shm` aside, and keep the existing motion
   previews and task pictures: the copy has none.
5. Some record names are long: if Explorer or `Copy-Item` reports a path as too long, use `robocopy`.
6. To check a file, `Get-FileHash <file> -Algorithm SHA256` must match the manifest.

**On another PC or Windows account** the `.dpapi` files (phone pairing and gateway settings) cannot be opened: leave
them out and pair again. Everything else restores. Paths recorded inside the ledger and learning records still name the
old PC's folders.

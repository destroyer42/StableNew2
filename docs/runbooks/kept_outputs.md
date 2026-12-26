# Kept pictures and clips off the PC (OUTPUT-COPY-RESTORE)

The fourth part of the [off-PC backup](off_pc_backup.md). Code: `src/app/kept_output_copy.py`, `tools/restore_kept_output.py`.

Off until Engine Settings > **Also copy the pictures and clips marked Keep or Favorite** is on (`kept_output_off_pc_enabled`).

- `files\<first two characters>\<SHA-256><suffix>`: the files. `kept-files.json`: for each SHA-256 its file, old full path,
  mark (`favorite`, `keep`, or empty when the mark was taken back) and the time of that decision. A line is written before
  its file, so a line without a file means that the file has not arrived yet.
- The mark is the last review decision about the file's bytes in `learning_records.jsonl`. Later marks go in a later pass.
- **Nothing finished is ever deleted or replaced there**, also when the PC's file or its mark goes. The app deletes there
  only its own `.stablenew.partial` files. `kept-files.json` itself is rewritten when a mark changes.
- Not copied: files beside a picture or clip (manifests, frames), a file that is no longer where it was marked, and a file
  whose bytes changed after the mark. The app log gives the counts of the last two.
- Limit: 300 GB for this part. It starts only when everything still to copy fits and at least 10 GB then stays free for the
  other backups. Otherwise it copies nothing; the app log gives the figures and the phone's status line shows it. More
  room, or switching it off, ends that.
- Warning before the folder is full: under 10 GB free, or under one month of growth when that is more. The month is what
  was marked in the last 30 days. The app log and the phone say how much is free and how long it lasts.
- One pass by hand, with the switch on or off: `python -m tools.copy_kept_outputs --share "<off-PC backup folder>"
  --records "<learning_records.jsonl>" --database "<job database>"`. It needs the app open and its queue not paused, and
  stops when a job starts. The database is only named, never opened.

## Bring one file back

From the StableNew folder, with its Python. The share is only read, and the app may be open:

```powershell
.venv\Scripts\python.exe -m tools.restore_kept_output --share "<off-PC backup folder>" find "<part of the old path>"
.venv\Scripts\python.exe -m tools.restore_kept_output --share "<off-PC backup folder>" restore <SHA-256>
```

It goes back to its old place, or to `--to "<full file path>"`. The SHA-256 is checked; a file that is already there is never
written over.

## Damaged `kept-files.json`

The copy stops and says so. Move that file aside. The next pass writes a new list from the
marks on the PC and copies nothing twice. When the PC's records are lost too, first restore `learning` from the user data
copy. Without any list a file can still be taken by hand: its name is its SHA-256 (`Get-FileHash`).

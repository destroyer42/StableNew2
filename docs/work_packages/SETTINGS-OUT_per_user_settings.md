# SETTINGS-OUT: app settings outside the checkout

Status: closed

Owner request 2026-11-28: move `settings.json` out of the repository, next to the PromptPacks, so changing a setting no
longer leaves uncommitted changes that block automatic updates.

## What it does

- `settings.json`, `last_settings.json` and `pack_overrides.json` live in the per-user settings directory:
  `%LOCALAPPDATA%\StableNew\Settings` on Windows, `$XDG_DATA_HOME/StableNew/Settings` (or
  `~/.local/share/StableNew/Settings`) elsewhere. `STABLENEW_SETTINGS_DIR` overrides it. Resolver:
  `src/utils/settings_storage.py` (`resolve_settings_dir`), same order as the PromptPack resolver.
- `ConfigManager` stays the only writer (`settings_dir=` injects the directory). Recipe presets stay in `presets/`.
- First start after the update: each of the three files that is missing per-user but present in `presets/` is copied
  byte for byte, verified, and logged once. The old file is left in place. A file already at the new location is never
  overwritten.
- A damaged old file is not copied. It stays the file that is read, so defaults apply, the reason is recorded, saving is
  refused and backend selection fails closed, as before. Repair it and the next start copies it. A failed copy also
  keeps reading the old file.
- The three files are untracked and ignored. A fresh clone needs no seed file: a missing file means the code defaults.
- Read-only readers that build no `ConfigManager` (Review's archive root, the operator-journey tools, test host
  isolation) read the per-user file, falling back to the old one until it has been copied.
- The operator-journey harness redirects the directory into its workspace, and its `UserDataGuard` fails a journey that
  changes the operator's real one.

`last_settings.json` has no reader or writer in the current code; it is copied so nothing is lost. The legacy preset
list and delete operations named in older notes were already removed (generation-preset retirement), so no preset
operation can show or delete these files.

## Updating a checkout that has local settings changes (once)

The update removes the tracked files, so a checkout with a modified `presets/settings.json` refuses to fast-forward,
and an unmodified one has it deleted. Do not use the desktop or phone Update button for this one update. Close
StableNew first, then run in one PowerShell window:

```powershell
$live = "$env:USERPROFILE\projects\StableNew-main"   # the live checkout
$backup = "$env:LOCALAPPDATA\StableNew\Backups\settings-out-$(Get-Date -Format yyyyMMdd-HHmmss)"
$target = "$env:LOCALAPPDATA\StableNew\Settings\settings.json"
```

Check the starting state. Expect only ` M presets/settings.json`, then `False`. If the second prints `True`, stop: a
per-user file already exists and would win over yours.

```powershell
git -C $live status --porcelain --untracked-files=no
Test-Path $target
```

Copy the files aside, restore the tracked one, fast-forward, and put your files back:

```powershell
New-Item -ItemType Directory -Force $backup | Out-Null
Copy-Item "$live\presets\settings.json", "$live\presets\last_settings.json" $backup
git -C $live fetch origin main
git -C $live checkout -- presets/settings.json
git -C $live merge --ff-only origin/main
Copy-Item "$backup\settings.json", "$backup\last_settings.json" "$live\presets"
git -C $live status --porcelain --untracked-files=no
```

The last command must print nothing. If the fast-forward failed, the copy back still restores your file. Then copy the
settings to the new location without starting the app, and compare:

```powershell
Push-Location $live; & .\.venv\Scripts\python.exe -c "from src.utils.config import ConfigManager; m = ConfigManager(); print(m.settings_path, m.settings_load_error)"; Pop-Location
(Get-FileHash "$backup\settings.json").Hash -eq (Get-FileHash $target).Hash
```

Expect the new path followed by `None`, then `True`. Start StableNew. Keep `$backup`.

Going back to a commit before this change makes Git silently overwrite the ignored `presets/settings.json` with the old
committed one; restore it from `$backup` (or from `%LOCALAPPDATA%\StableNew\Settings`) after such a rollback.

## Evidence

Offline: `tests/utils/test_settings_storage.py` (resolver order; copy when absent, present, newer at the target, damaged,
failed; no write into `presets/`; the updater preflight accepts the checkout after saves). The update commands above
were run against disposable clones, with `LOCALAPPDATA` redirected for the PowerShell run. Not run on the live checkout
or in the running app.

# Wan-Move pilot (MOVE-B)

Operator-only. Compares Wan-Move drawn paths (`wan21_wanmove_i2v_v1`, never run before this) with today's Make Video default
(A14B full picture, movement only in words). Not product work: it changes no default and offers nothing in the app.

## The pictures file

Six pictures, two paths each: `drag` (the whole subject) and `part` (such as an arm). Each `document` is a `MovementPaths`
v1 document (`src/video/movement_paths.py`). Leave `frame` out: `plan` fills it from the picture's cover crop (480x832 or
832x480), and `x`, `y` are shares of that cropped frame. `prompt` says the movement in words; all arms get it. Image paths
are relative to this file.

```json
{"seed": 1214, "pictures": [
  {"id": "p1", "image": "p1.png", "paths": [
    {"id": "drag", "prompt": "the dog walks to the right",
     "document": {"version": 1, "paths": [
       {"kind": "move", "spot": {"x": 0.3, "y": 0.6, "radius": 0.15},
        "line": [{"x": 0.3, "y": 0.6}, {"x": 0.7, "y": 0.6}]}]}},
    {"id": "part", "prompt": "the dog raises its paw", "document": {"version": 1, "paths": ["..."]}}
  ]}
]}
```

## Run

1. Put the Wan-Move model and LoRA under `<root>\models\diffusion_models` and `<root>\models\loras` (default root
   `%USERPROFILE%\qual\wan_move`), or in ComfyUI's own folders. The other three files are the app's. The harness downloads
   nothing; `check` compares all five with the catalog's SHA-256 pins (the catalog pins no sizes).
2. `plan --inputs pictures.json`, `check`, then `run --run --plan-digest D --report <owner checkout>\reports\wan_move`.
3. `sitting --register` puts the blind batch in To Rate on the phone.
4. When every item is answered: `read --report ...`.

All commands are `python -m tools.qualification.wan_move <command>`.

## What runs (40 clips)

`fit-17` and `fit-81` first (both must complete), then 12 clips each for the grid, `single_point` and A14B arms, one
strength-0 control (must not follow; it is rated blind with the others, 37 items) and one repeat of the first grid clip in
a new ComfyUI, compared by frame hashes. A device loss stops the run; an out-of-memory clip is retried once. A stopped run
is resumed by the same command; a clip is attempted at most twice.

## Acceptance (proposed)

No GPU fault; peak VRAM below 11.5 GiB; at least 9 of 12 grid clips "followed the path: yes"; grid "looks right" at most one
point of 12 below A14B (yes 1, partly 0.5). The plan records these; the report marks each true, false or not yet known.

## Pilot 2 (MOVE-B2): the operator's own setups

The operator picks the pictures, writes each motion, places the circle and draws the path on the phone. Default root for
`setup` and `plan --setup`: `D:\StableNew-Assets\wan_move_pilot2`. The other commands need `--root` with that folder.
Model files are read from `<root>\models`, or pilot 1's `D:\StableNew-Assets\wan_move_pilot\models`.

1. `setup --register` copies the newest different stills (`--pool`, default 40; at most 3 per run folder, no `_segNN_` video frame dumps under `Reprocess`; `--from pipeline/adetailer` limits it to one Output subfolder) and puts "Movement setup" in To Rate.
   The phone screen needs a gateway that has the `movement_setup` feature. Submit needs 4 to 12 setups, at most two on
   one picture. The PC writes them to `<root>\setup\answers\<task>.json` when it next syncs.
2. `plan --setup --root R` (or `plan --setup FILE`) crosses every setup with the grid, `single_point` and A14B arms, with
   the same seed across arms. `--neutral-prompt "..."` adds `grid-neutral`: the grid with that one prompt for every
   picture, to separate what the path does from what the words do.
3. `check`, `run`, `sitting --register` and `read` as for pilot 1, each with `--root R`.

Clips: two fit clips, one per setup and arm, two strength-0 controls and one repeat: 41 for 12 setups on three arms,
53 with `grid-neutral`. From pilot 1's times (156 s Wan-Move, 110 s A14B) that is about 97 and 129 minutes. The
acceptance lines are pilot 1's scaled to the number of setups.

## Before a blind sitting

Both pilots check pre-rating acceptance before building a sitting and before registering even an existing spec:
the results must match the plan, every planned clip must finish without a GPU fault, every measured peak must be
positive and strictly below the plan's limit, and the original/repeat frame hashes must exist and match. Compared
arms must cover the same picture/path, seed and frame count. Human-rating criteria stay pending until answered.
On refusal, `sitting` exits 1 and writes the reasons to `<root>/run/precheck/report.md`, with plan/results copies there.
Captured plans, results, clips, keys, sitting specs and answers are preserved. `report --report DIR` also includes the
precheck verdict; it does not register anything. These are experiment-validity checks, not production admission rules.

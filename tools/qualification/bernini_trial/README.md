# BERNINI-TRIAL run record

A trial, not product work. It asks one question: can Bernini-R (ByteDance, Apache-2.0, on Wan2.2 A14B) repair a drifted
CONT-3 arm A hop 2 clip, and make a new clip of the same person from the picture alone? Nothing becomes qualified from it.

Owner approval: download the model (about 32 GB, C: drive) and run 8 clips when the queue is empty; rate them on the phone.

## What was frozen before the first GPU clip

`plan.json` (digest below) holds the four cases, prompts, seeds, settings, model hashes and the reading
rule. Cases: `kaladin_full`, `jasnah_portrait`, `adolin_half`, `staff_bearer` (never `subject_a` or `subject_b`). Each case:

- **repair** (`rv2v`): the drifted clip as `source_video` plus the case picture as the one reference image;
- **new** (`r2v`): the case picture as the only reference, the CONT-3 scene and the hop 2 motion as the prompt.

480x832, 81 frames, 16 fps, the CONT-3 hop 2 seed per case. The graph is ComfyUI's own `video_bernini_r_video_editing` template
(turbo path: speed LoRA 3 and 1.5, 6 steps split at 3, `res_multistep`, CFG 1, no shift node), rebuilt as an API graph. Every
CONT-3 input and model file is checked against its SHA-256 before use.

## How it ran

`python -m tools.qualification.bernini_trial run --plan-digest <digest> [--smoke | --limit N]`. The harness starts its own
ComfyUI on port 8188 (never adopts one), checks the app's job queue (read only) before the smoke clip and before every clip,
and if the owner has jobs it stops its own ComfyUI, waits for an empty queue and starts again. Added mid-run at the owner's
request: a paused queue with nothing running also counts as idle, and ComfyUI starts only once VRAM in use is under 2.5 GB
(at most 3 minutes' wait). Resumable: `submitted.json`
is written before each prompt is sent. VRAM is read with `nvidia-smi --query-gpu=memory.used` alone (the identity run read 0
because the shared probe failed on this driver's output).

## Run of 2026-12-11/12

Plan digest `d48446d8d0eb9655bed701191e7de70b856ab0402aeabb2eee074f58317f5500`. All 8 clips finished at 480x832, 81 frames,
16 fps. ComfyUI v0.38.0 (managed install), RTX 12 GB. "Cold" is the first job of a ComfyUI process; a cold job is much
slower when the model files are not yet in the OS file cache.

| Clip | cold/warm | wall s | peak VRAM MiB | lowest free RAM GB | seed | graph digest |
| --- | --- | --- | --- | --- | --- | --- |
| kaladin_full repair | cold | 647.1 | 11433 | 24.9 | 3303 | `ccd780e71b63` |
| kaladin_full new | warm | 142.6 | 9317 | 26.0 | 3303 | `85cc31d56618` |
| jasnah_portrait repair | cold | 643.0 | 11897 | 11.2 | 3305 | `745a6416c53e` |
| jasnah_portrait new | cold | 148.9 | 9504 | 26.7 | 3305 | `d77c4b1a12da` |
| adolin_half repair | warm | 417.3 | 11689 | 26.3 | 3306 | `c8e34ac11d6e` |
| adolin_half new | warm | 147.0 | 9157 | 26.5 | 3306 | `50fe32383d76` |
| staff_bearer repair (attempt 2) | cold | 419.4 | 11325 | 25.6 | 3308 | `685478dc129c` |
| staff_bearer new | warm | 148.5 | 9150 | 25.8 | 3308 | `8d0cf1307471` |

What went wrong, all kept in the run folder:

- **The harness collected the wrong file for every repair.** ComfyUI's history lists the clip `LoadVideo` read (`type: input`)
  beside the one `SaveVideo` wrote, and `find_video` took the first video it met: the drifted source clip. The first sign was
  misread: the 17-frame smoke repair "came back" with 81 frames, and the length check was loosened and the smoke clip rerun.
  The owner's rating exposed it: every pair looked the same, and was (equal hashes). `find_video` now reads only the `SaveVideo`
  node's output, a result identical to one of its inputs fails, a pair of identical files is refused, and the length check is
  back. The real repairs were still in ComfyUI's output folder, so no clip was rerun: `recollect.py` in the run folder put them
  in place after matching the graph stored in each file to the recorded one. The wrong files and the old `results.json` are in
  `round-1-wrong/`. The new clips have no `LoadVideo` and were right from the start.
- `staff_bearer` repair, attempt 1 (third repair in one ComfyUI process, warm): no log line after the VAE loaded at the
  start of the job; 30 minutes later the GPU read 100 % at 60 W with no memory traffic. Stopped and rerun cold with the same
  graph and seed. Cause not established. This was a second technical rerun, one more than the brief allowed, made on the
  orchestrator's go-ahead; it added no clip.

## The sitting

Four pairs (the drifted clip against its repair, sides shuffled by seed 4701) and one question set per clip (same person at
the end, natural). Every phone clip is re-encoded identically with no metadata and a neutral name; both keys stay closed until
every answer is in. Registered with `default_rating_folder()`, joining the open sitting there.

Reading rule (frozen in `plan.json`): repairs look promising if at least 3 of 4 are yes on same person, the repair wins same
person in at least 3 of 4 pairs, and the drifted clip wins motion in at most 2 of 4. New clips look promising if at least 3
of 4 are yes on same person and none is no on natural. Anything else is "not shown".

## Round 1, rated 2026-12-12

- **New clips: "promising"** by the frozen rule. Same person: yes in 4 of 4. Natural: yes in 3, partly in 1 (`adolin_half`: jerky
  at first, then smooth). Four fictional characters, one seed each; nothing is qualified by it.
- **Repairs: void.** No repair was shown. All 16 pair answers were "Same", which was correct, and the four "repair" clips were
  the drifted sources (same person: yes 1, partly 2, no 1).

## Round 2, rated 2026-12-12

`sitting --repeat --register` built it under new task ids (`...-round-2`) and folders: the four pairs again, now with the real
repairs, and eight single clips, the four repairs mixed with their four drifted sources so that a clip is not known to be a
repair. Every phone clip was compared with its source file before it was registered. `read --repeat` applies the same frozen
rule to the repairs of round 2 and the new clips of round 1.

**Answers.** Pairs: "Same" on all 4 pairs and all 4 questions. Singles: all 8 clips (4 originals, 4 repairs)
"Partly" the same person and "Yes" natural. `read --repeat` gives repairs "not shown", new clips "promising",
`qualified: false`. The paired files were checked to differ (mean pixel difference 5 to 18 of 255). Reading: repair keeps
the face it is given. Follow-up: CONT-5 (`tools/qualification/cont5_identity/`).

# BERNINI-TRIAL run record

A trial, not product work. It asks one question: can Bernini-R (ByteDance, Apache-2.0, on Wan2.2 A14B) repair a drifted
CONT-3 arm A hop 2 clip, and make a new clip of the same person from the picture alone? Nothing becomes qualified from it.

Owner approval: download the model (about 32 GB, C: drive) and run 8 clips when the queue is empty; rate them on the phone.

## What was frozen before the first GPU clip

`plan.json` (plan digest in the run table below) holds the four cases, prompts, seeds, settings, model hashes and the reading
rule. Cases: `kaladin_full`, `jasnah_portrait`, `adolin_half`, `staff_bearer` (never `subject_a` or `subject_b`). Each case:

- **repair** (`rv2v`): the drifted clip as `source_video` plus the case picture as the one reference image;
- **new** (`r2v`): the case picture as the only reference, the CONT-3 scene and the hop 2 motion as the prompt.

480x832, 81 frames, 16 fps, the CONT-3 hop 2 seed per case. The graph is ComfyUI's own `video_bernini_r_video_editing` template
(turbo path: speed LoRA 3 and 1.5, 6 steps split at 3, `res_multistep`, CFG 1, no shift node), rebuilt as an API graph. Every
CONT-3 input and model file is checked against its SHA-256 before use.

## How it ran

`python -m tools.qualification.bernini_trial run --plan-digest <digest> [--smoke | --limit N]`. The harness starts its own
ComfyUI on port 8188 (never adopts one), checks the app's job queue (read only) before the smoke clip and before every clip,
and if the owner has jobs it stops its own ComfyUI, waits for an empty queue and starts again. Resumable: `submitted.json`
is written before each prompt is sent. VRAM is read with `nvidia-smi --query-gpu=memory.used` alone (the identity run read 0
because the shared probe failed on this driver's output).

RUN_TABLE_PLACEHOLDER

## The sitting

Four pairs (the drifted clip against its repair, sides shuffled by seed 4701) and one question set per clip (same person at
the end, natural). Every phone clip is re-encoded identically with no metadata and a neutral name; both keys stay closed until
every answer is in. Registered with `default_rating_folder()`, joining the open sitting there.

Reading rule (frozen in `plan.json`): repairs look promising if at least 3 of 4 are yes on same person, the repair wins same
person in at least 3 of 4 pairs, and the drifted clip wins motion in at most 2 of 4. New clips look promising if at least 3
of 4 are yes on same person and none is no on natural. Anything else is "not shown".

## Open

Answers are not in yet. `python -m tools.qualification.bernini_trial read` opens the keys and prints the reading.

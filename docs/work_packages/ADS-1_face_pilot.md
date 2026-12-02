# ADS-1: ADetailer fix-strength pilot (face, one SDXL checkpoint)

Status: harness built and tested with fakes. No GPU, app, Forge or ComfyUI run was made. Nothing is published.
Date: 2026-11-30. Design: [ADETAILER-STUDY](ADETAILER-STUDY_fix_strength_design.md), sections 4, 5 and 8.

Execution class: Standard (operator-only tooling under `tools/qualification/adetailer_study/`; no production code).
Model recommendation: Claude Code Sonnet 5.5 High; Codex GPT-6.1 Sol High.
Controller Surface Assessment: no controller or coordinator code changes.
Token-Efficient Validation Plan: `pytest tests/tools/test_adetailer_study_ads1.py`, then
`python tools/ci/run_pr_gate.py`.

## What the harness does

| Step | Result |
|---|---|
| Base set | 20 safe-for-work prompts x 4 fixed seeds per batch (two batches), txt2img with ADetailer off |
| Owner pictures | The latest decision row names a face, eyes or hands flaw (`review_reasons` or `review_tags`) on the pilot checkpoint; metadata only; the picture before ADetailer where kept |
| Classification | Face and hands severity, one picture per item, at most 16 per sitting |
| Stage A | Up to 6 minor and 6 major faces x denoise 0.2, 0.35, 0.5, 0.65 at 28 steps; a second-seed arm per source; 2 repeated arms |
| Verdicts | Fixed picture against its original; identical outputs asked once; no strength, model or path is sent |
| Stage B | Each severity's best denoise at 20 and 40 steps |
| Report | `report.json` and `report.md` in the study folder: counts, exclusions, seed and repeat checks, go or no-go facts, times and resource peaks |

Jobs go through `JobService`, a queue database of their own and `PipelineRunner.run_njr`. The study writes no
Learning record and no preset. Held fixed: face detector `face_yolov8n.pt`, confidence 0.3, no minimum face size,
dilate 4, blur 4, only masked, padding 32, the checkpoint's sampler recipe, the prompt and the seed.

## Findings from the build

- The seed check compares 4 sources, as the design says (sections 5.3 and 8). Detection is only known after Stage A
  runs and a source without it is left out (5.1), so every Stage A source gets a second-seed arm and the check uses
  the first 4, in the planned digest order, with a detected face. The others are not shown. This is up to 8 jobs more
  than the design's budget and no more rating. With fewer than 4 comparisons the go or no-go line reads
  "not measured", never no, unless two verdicts have already changed.
- Every compiled fix arm is `localized_only` (tested). The Learning ADetailer path that the design left unconfirmed
  also compiles `localized_only` (checked once with a direct call, not a committed test).
- The design's verdict rules leave one answer pair without a bucket: *partly* or *not fixed* with *slightly changed*.
  The report counts it apart as `changed_not_fixed`; it counts as neither good nor destructive.
- A read-only count found very few tagged pictures made on the pilot checkpoint, so the generated set carries the
  pilot. The harness does not take tagged pictures from other checkpoints.
- Not recorded by the harness: the actual sampling step count per denoise (read the Forge console) and the owner's
  time per picture.

## First physical runs (2026-12-01 and 2026-12-02)

- Base batch 1: 80 of 80 completed in under 12 minutes; all 80 and the tagged pictures were classified.
- First Stage A: 62 of 62 completed, but 46 changed nothing and 9 of the 12 sources (all 6 major) had no mask. The
  harness held the minimum face size at the product default, 1% of the picture. A CPU run of the same detector found
  a face on all 12 sources, from 0.2% to 0.9% of the picture on the 9 that were dropped. The minimum is now 0. That
  run is not evidence for any strength and its pictures were not sent for judging.
- The one repeated arm that had a face was not pixel-identical to its original run: about 1% of pixels differed, by
  at most 3 of 255 levels.

## Run plan (each GPU phase needs the owner's authorization)

Run from a checkout that holds this package, with the project's Python. `$study` is a folder outside the repository,
kept after the pilot. `$records` is the app's `data\learning\learning_records.jsonl`. A GPU command without
`--approved-plan-sha256` compiles the jobs, prints their count and plan digest, and starts nothing. With the digest it
starts managed Forge, runs, and stops it; **the StableNew app must be closed for it**. The app must be open for the
sittings to reach the phone and for answers to come back.

1. Once: `python -m tools.qualification.adetailer_study init --root $study --checkpoint perfectdeliberate_v10`
2. Owner pictures: `... select --root $study --records $records --dry`, then the same without `--dry`.
3. Base set (GPU): `... base --root $study --batch 1`, then again with `--approved-plan-sha256 <digest>`.
4. App open: `... classify --root $study`. The owner classifies.
5. `... stage-a --root $study` prints the digest and how many minor and major sources there are. With fewer than 6 of
   either, consider `base --batch 2` and steps 4 and 5 again. Then run with the digest (GPU).
6. App open: `... verdicts --root $study --stage a`. The owner judges.
7. `... stage-b --root $study`, then with the digest (GPU).
8. App open: `... verdicts --root $study --stage b`. The owner judges.
9. `... report --root $study`.

A phase is submitted once. If a run stops after `runs\<phase>\submitted.json` exists, read its `results.json` and
queue database before doing anything; the harness will not resubmit it. A refusal before that (missing extension or
checkpoint, application lock held) can simply be run again.

### Estimate

From recorded queue times on this PC (SDXL txt2img median 10.5 s, p90 15 s; ADetailer-only median 12 s, p90 26 s).
Forge start-up and the first model load are not in these figures and add to each GPU phase.

| Phase | Jobs | Median | p90 |
|---|---|---|---|
| Base batch 1 | 80 | 14 min | 20 min |
| Stage A with the checks | at most 62 | 13 min | 27 min |
| Stage B | at most 24 | 5 min | 10 min |
| Total | at most 166 | about 32 min | about 57 min |
| Base batch 2, only if needed | 80 | 14 min | 20 min |

Owner time: 80 pictures to classify (5 sittings) and at most 76 fixed pictures to judge (at most 6 sittings), plus 1
classification item for each owner picture added.

Stop rules: out of memory or another job error, a crash, device loss or a job past its 15-minute timeout. VRAM and RAM
peaks are recorded and are not stop rules.

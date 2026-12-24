# LIM-VIDEO: GPU run plan (run 2026-12-04, 12 of 12 completed)

Status: open

Status: **run 2026-12-04 (GPU-1204): 12 of 12 jobs completed, no failure, no stop; peak VRAM 9,975 MiB; the owner has not looked at the contact sheets yet.**
Run on Claude Code Sonnet 5.5 (High) with the owner's go-ahead in chat and StableNew closed (the harness launches its own managed ComfyUI and
refuses when anything serves the endpoint). Record: section "Run record 2026-12-04" at the end. The sizes are not added to the run-size
tuples; that is the next revision.

Origin: `docs/assessments/2026-11-30_LIMITS-AUDIT_self_imposed_limits.md` section 6, item 1 (V7). The code part is done:
the experimental start-and-end workflow `wan22_i2v_a14b_flf_v1` **1.1.0** and the SVI workflow `wan22_i2v_a14b_svi`
**1.3.0** accept the seven `WAN_A14B_ASPECT_TARGETS` sizes the approved full-picture workflow uses (see
`docs/Subsystems/Video/VIDEO_PIPELINE.md` section 4.2). Both are experimental and warn, with the figure, at a size no
physical run has covered, then run. This plan covers those sizes so the warning can be retired.

## What is already known

| Fact | Source |
|---|---|
| The same A14B weights completed 544x720, 624x624, 720x544, 512x768, 768x512 and 480x832 at 81 frames, peak 10,320 MiB of 12,282 MiB | VID-FRAME size test, 2026-11-27 |
| Start-and-end ran at 480x832 (49 and 81 frames) and 832x480 (81 frames): peaks 9,241 to 10,674 MiB; the owner accepted the four clips (one "partly": a flicker on a shirt pattern) | V1-3 physical run, `docs/work_packages/V1_motion_controls.md` section 14 |
| SVI ran through StableNew at 480x832, 81 frames, only | SVI-TEST, 2026-11-28 |
| The 81-frame clip at 12 GB needed no special handling; a 121-frame clip left 3.8 GiB of host RAM free (48 GB host now) | VID-FRAME, WAN-BENCH-373 |

So the open question is not whether the weights fit (every new size has at most 399,360 pixels, the same budget as
480x832) but whether **start-and-end arrives at the end picture** and **SVI keeps its identity** at the other shapes.

## The matrix

2 subjects x 3 shapes x 2 workflows = **12 jobs**, 81 frames, 16 fps, no smoothing, no upscale, experimental opt-in
recorded per job, one frozen seed each.

| Shape (owner supplies the pictures) | Size chosen | Workflow 1: `wan22_i2v_a14b_flf_v1` 1.1.0 (labels F1..F6) | Workflow 2: `wan22_i2v_a14b_svi` 1.3.0 single clip (S1..S6) |
|---|---|---|---|
| square 1:1 (for example 1024x1024) | 624x624 | start and end image | start image |
| 3:4 portrait (768x1024) | 544x720 | start and end image | start image |
| 4:3 landscape (1024x768) | 720x544 | start and end image | start image |

For each subject the owner supplies, per shape, a **start picture** and an **end picture of the same shape** (a
different pose of the same person; the SVI jobs use the start picture only). That is 12 pictures. Pictures of the
shapes above are the ones that exercise the new sizes; 2:3 and 3:2 are the same machinery and are optional extras
(512x768 and 768x512). 480x832 and 832x480 are not re-run: they already have records for FLF; SVI at 832x480 is the one
gap and can be added as a seventh pair (`expect` 832x480) if the owner wants it.

Jobs run FLF first, then SVI, so the warm hold (it keys on workflow id and version) is not swapped between workflows.

## Harness

No existing harness under `tools/qualification/` runs start-and-end or SVI, so this adds one small wrapper over the
PR-VID-190 acceptance harness (the same one the other physical video acceptances use): `tools/acceptance/lim_video_acceptance.py`.
It reuses that harness unchanged for the isolated scratch workspace and queue, the resource sampler, preflight and
teardown, and submits through the production chain `VideoWorkflowController -> NJR -> JobService -> SQLite ->
PipelineRunner.run_njr -> ComfyWorkflowVideoBackend`. It never stops a process it did not start. Its planning half is
tested offline (`tests/video/test_lim_video_sizes.py`); its GPU half ran on 2026-12-04, 12 of 12 jobs completed (see "Run record 2026-12-04" below).

1. Write `cases.json` next to the 12 pictures (paths relative to the file):

   ```json
   {"cases": [
     {"case_id": "a_square", "start": "a_sq_start.png", "end": "a_sq_end.png",
      "prompt": "she turns toward the camera and smiles", "expect": [624, 624]},
     {"case_id": "a_tall",   "start": "a_34_start.png", "end": "a_34_end.png",
      "prompt": "she turns toward the camera and smiles", "expect": [544, 720]},
     {"case_id": "a_wide",   "start": "a_43_start.png", "end": "a_43_end.png",
      "prompt": "she turns toward the camera and smiles", "expect": [720, 544]}
   ]}
   ```

   (and the same three for the second subject).
2. Dry run: prints the plan, the size each workflow chooses and checks it against `expect`. No preflight, no ComfyUI, no
   GPU:

   ```
   C:/Users/rob/projects/StableNew-main/.venv/Scripts/python.exe -m tools.acceptance.lim_video_acceptance cases.json --dry
   ```

3. The run, after the owner's go-ahead and with StableNew closed. Canary first, then the rest:

   ```
   ...python.exe -m tools.acceptance.lim_video_acceptance cases.json --only F1 --reports-dir <evidence>\canary
   ...python.exe -m tools.acceptance.lim_video_acceptance cases.json --reports-dir <evidence>\full
   ```

   Run it from a checkout of the merged commit. Put `<evidence>` outside the
   repository, on the owner's PC, short path (for example `C:\Users\rob\qual\limvideo\`), not at the root of C:.

## Expected time

No time has been measured for these two graphs. From VID-CLIP-371 (81-frame 480x832 clips took 140 to 176 s on this
card) and WAN-BENCH-373 (113 frames in 175.9 s), plan about **3 to 4 minutes a job** with the first of each workflow
cold (model load, about 1 to 2 minutes more): **about 45 to 60 minutes for the 12 jobs**, and about 5 minutes for the
canary. The history timeout is 1,200 s per job; a hang past it is a failure.

## What is recorded (TESTING_AND_CI.md section 11d)

Per job, in `acceptance.json` and `telemetry_<label>.csv`: peak VRAM, the lowest free host RAM, peak commit, wall time,
how long usage stayed near its maximum, the manager's ownership state before and after, `runtime_release`, the frozen
target size and warning codes, and a contact sheet and clip metrics of the output. **Record, don't stop**: no VRAM or RAM
number ends a run. It stops only on an out-of-memory or other raised error, a process crash, device loss (`nvlddmkm`;
the harness stops dispatch at once and no retry follows) or a hang past the timeout. An unreadable `nvidia-smi` is an
evidence gap and is reported as one.

## What the owner does

1. Choose two subjects and make the 12 pictures (or say which existing pictures to use).
2. Say go, and close StableNew (and any ComfyUI or A1111) before the run starts.
3. Afterwards, look at the contact sheets: for each F job, does the clip start on the start picture and **end on the end
   picture**, is it the same person, and is the whole picture kept (no crop beyond the warning)? For each S job, is the
   person kept over the 81 frames? A short phone rating sitting can be made from the clips.

## Acceptance

- All 12 jobs complete (or each failure is a named real failure with its log line), no `nvlddmkm` event.
- Every job's frozen size is the planned one, the full picture is kept (crop under 5% for these sources), and for F jobs
  the end picture is reached.
- Peak VRAM within the 12,282 MiB card and recorded; no out-of-memory. If a size fails, it stays a warning in the
  catalog and the failure is recorded as the result.
- Then, as a **new** revision (never an edit of 1.1.0 or 1.3.0): add the completed sizes to `WAN_A14B_FLF_RUN_SIZES` or
  `WAN_A14B_SVI_RUN_SIZES`, which removes the warning for them, and record the figures in `VIDEO_PIPELINE.md` section 4.2.
  Governance does not change: both stay experimental until the owner rates them.

## Out of scope

The approved full-picture workflow's own sizes, LTX, 720p-class sizes (audit item 10), lengths above 81 frames and the
CK-attention profile are not part of this run.


## Run record 2026-12-04 (GPU-1204)

Run on Claude Code Sonnet 5.5 (High) from branch `claude/gpu-1204`, StableNew closed, PCIe 4 of 4 and x16 of x16 before
each run, `python -m tools.acceptance.lim_video_acceptance` from the worktree with the project interpreter. Evidence (outside the
repository): `C:\Users\rob\qual\limvideo\` (`pictures\cases.json` and the 12 pictures, `source_record.json` with every source
path and SHA-256, `canary\`, `full\` with `acceptance.json`, `telemetry_*.csv` and `sheet_*.png` contact sheets).

**Result: 12 of 12 jobs completed (F1 to F6 start-and-end, S1 to S6 SVI single clip), no failure, no stop, no `nvlddmkm` event.**
The dry run matched every `expect`; the canary (F1 alone) passed; the full run then re-ran F1 with the other 11.

| Item | Value |
|---|---|
| Subjects | 2 people, each a set of clothed pictures of one woman in different poses (not a mirrored start): subject a, Z-Image (Stormlight set, `output\Pipeline\20261018_194458_Stormlight_C-zImageTurb3fnKJ-none`, 1024x1024 pictures p01 to p10); subject b, FLUX.2 klein (`20261018_194321_Stormlight_C-flux-2-kleb-fp8-none`, 768x1024). Both were looked at on a contact sheet first (the aprons set was dropped because two of its pictures were not clearly clothed) |
| Shapes | square 624x624 (a: p02 to p06, 1024x1024 as is; b: 768x768 crops of p02 and p06), 3:4 544x720 (a: 768x1024 crops of p04 and p10; b: p03 to p07 as is), 4:3 720x544 (a: 1024x768 crops of p01 and p03; b: 768x576 crops of p01 and p09). End pictures are different pictures of the same woman (crop boxes in `source_record.json`) |
| Prompt, seeds | "she turns toward the camera and smiles", seeds 41000 to 41011 as the harness freezes them, 81 frames, 16 fps |
| Sizes chosen | every job froze the planned size; each carried `video_experimental_workflow` and `video_size_not_run` warnings |
| Wall time per job | F: 146 s (first, cold) then 102 to 104 s; S: 176 to 225 s |
| Peak VRAM | 9,443 to 9,975 MiB of 12,282 (highest S6 9,975) |
| Host-RAM low | 14.7 GB (S5), 20.8 GB at the start; ownership released after each job, teardown clean |

Whether each F clip arrives at its end picture and each S clip keeps the person is the owner's call on the contact sheets
(`full\sheet_F1.png` to `sheet_S6.png`). From the F3 sheet seen by the delegate: it starts on the start picture, turns away and ends
on the end picture across a background change. The next revision (adding the sizes to `WAN_A14B_FLF_RUN_SIZES` or
`WAN_A14B_SVI_RUN_SIZES`) is not made here.

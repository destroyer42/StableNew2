# VID-FRAME: whole-picture A14B clips, smoothed cuts, frame retention

Status: open

Status: built 2026-11-27 with deterministic tests; no GPU run. Base `origin/main` 88061016, branch `claude/vid-frame`.
Owner decisions (2026-11-27): "Whole source picture at same pixel count"; video frames on disk may be deleted 1 day
after their clip exists; the owner will do a blind rating of the faster attention (CK) profile.

Execution class: Standard. Model recommendation: Claude Code Sonnet 5.5 at high effort, or Codex equivalent.
Controller surface: one source-geometry field on the workflow record in `video_workflow_controller.py`; no ratcheted
controller grows. Validation: focused tests per commit, then `tests/video`, `tests/system`, `tests/tools/test_code_map.py`,
`python tools/ci/run_pr_gate.py` and ratchets; GUI tests alone. No test may need FFmpeg or RIFE. No GPU work.

Not in scope: new engine or model, 2:3 sizes, picker redesign (PRs #461 and #462 change the form and picker, so form
edits here stay minimal).

## a. Sizes: A14B full picture (experimental)

- `wan22_i2v_a14b_4step_full_picture_v1` 1.0.0: the A14B 1.0.0 graph and files, only `source_preparation` differs. It
  is its own workflow id (planned as version 1.4.0) because the picker offers one entry per id; it is listed with **Show
  experimental**. `make_video_default` False; launch profile `baseline`.
- `aspect_targets`: 480x832, 512x768, 544x720, 624x624, 720x544, 768x512, 832x480 (multiples of 16, no more than
  399,360 pixels). The size that crops the source least is chosen. 768x1024 -> 544x720 (0.7 % crop; the exact 3:4
  alternative 528x704 has 7 % fewer pixels). 1024x1024 -> 624x624 (no crop). 832x1216 -> 512x768 (2.6 %).
- A14B workflows have a 5 % crop limit, declared beside the specs so published versions stay byte-identical. Above it,
  an N1 warning (`video_source_cropped`, why and fix) is shown beside Queue, in the multi-image batch preview, and
  frozen in accepted warnings. It never refuses.
- Provenance: `video_workflow.source_crop_fraction` (absent when nothing is cut); the chosen size is already
  `source_preparation.target_dimensions`.
- Eval suite: `docs/runbooks/examples/video_eval_a14b_full_picture.suite.json`.

**GPU test needed before it becomes the default** (none run): for 512x768, 544x720, 624x624, 720x544 and 768x512 at 81
frames on the 12 GB card, cold and warm: peak VRAM, host RAM, wall time, no out-of-memory; 121 frames (the declared
maximum) for 544x720; then an owner-rated motion and identity comparison against A14B 1.0.0 on the same 768x1024 and
1024x1024 sources, prompts and seeds. Readiness floors stay 1.0.0's and are unmeasured at these sizes.

**Result and promotion (2026-11-27).** The size test ran through the eval harness: 18/18 clips at their declared sizes; peak
VRAM 10,320 of 12,282 MiB at 81 frames; the 121-frame 544x720 clip left 3.76 GiB host RAM free. Owner blind rating of the
six pairs against 1.0.0: likeness 6 same, stability 6 same, motion 1 full picture, 1 current, 4 same (one seed per case;
the pairs were trimmed to the 1.0.0 view, so the added picture was not judged). Promoted: full picture `approved` and
`make_video_default`; 1.0.0 stays approved, no longer the default; both spec digests re-pinned, graphs unchanged.

## b. Blind CK rating sitting (rated; result in section e)

Nine pairs from clips that already existed, copied (originals untouched) to
`%USERPROFILE%\Videos\StableNewAcceptance\VID-FRAME\a14b_ck_blind`: six app jobs where 1.0.0 and the CK profile ran the
same source, prompt, seed 123456 and 81 frames, and the three WAN-BENCH-373 run-002 cases. `HOW_TO_RATE.txt` gives the
steps; `pairwise.csv` is the sheet; `pairwise_key.json` and `sources_DO_NOT_OPEN.json` stay closed until it is full.
Score with `python -m tools.qualification.vid_cand382 score-pairwise --sheet pairwise.csv --key pairwise_key.json`.
The prepared 10-job suite (`vid_a14b_ck_bench.suite.json`) was not run: it needs the GPU. The sheet was filled in
on 2026-11-27; the result and the decision are in section e.

## c. Animate 1.3.0 (rebased, separate branch)

`claude/vid-animate-ck-warm` (a06a0ea4) already held the rebase of `feature/pr-vid-animate-ck-warm` onto 88061016; its
third commit (launch-flag proof) is already on main. Verified here: changed non-GUI tests plus the code-map test (189
passed, 2 skipped), the two changed GUI test files (52 passed), PR gate OK. Both branches add a catalog version, so
whichever merges second must add one to the two counts in `test_pr_vid_gov_316_ti2v_governance.py`.

## d1. Smooth Storyboard takes and sequences

- Segments, hand-offs and cut manifests stay at native frames. Only the assembled movie is smoothed.
- Frozen in a separate stage-config key (`cut_interpolation`), so a segment's backend never smooths its own clip.
  Replay and resume keep it. Remove the refusals in `sequence_job_build` and `storyboard_readiness`, and suggest
  smoothing on for the sequence task (`workflow_tasks.REASON_SMOOTH_SEQUENCE`). Storyboard takes default to on when RIFE
  is found (injected check, so tests do not depend on the host).
- `video_interpolation` is capped at 400 frames and holds them in memory; a cut can exceed 972. Interpolate in chunks
  with a one-frame overlap to disk, then encode once.
- The smoothed movie is primary; the native movie is `retained_source` (container metadata and `retained_paths`), so
  only one reaches Review, phone and Immich.

## d2. Frame retention

Changed 2026-11-28 by KEEP-SPACE (`KEEP-SPACE_storage.md` section 1): 7 days instead of 1, and to the Recycle Bin
instead of a permanent delete. The rest of this section is the original design.

Setting `video_frame_cleanup_enabled` (default on, per the owner decision), a checkbox in Engine Settings. Deletion
cannot be undone, so **the first sweep needs the operator**: a dry run counts the frames and size and a non-modal window
shows them, with what is kept, and offers **Delete now**, **Not now** (asked again at the next start) and **Turn off**.
Delete now records `video_frame_cleanup_confirmed`; later sweeps then run on schedule without asking. Passes run only
while no job is queued or running, off the GUI thread, five minutes after start and every six hours. A read-only dry run
on 2026-11-27 found 100,268 removable frames (64.6 GB, 1,232 clip folders; 14 sequence runs skipped, 1,691 protected
names) in about 3.5 minutes.

Delete only PNGs listed in a backend manifest's `frames_out` block, inside that run folder, under the output root, and
only when that clip exists, is non-empty and is more than 24 hours old. Never delete:
- a clip, GIF, or any path in the artifact's `primary_path`, `output_paths` or `video_paths`;
- the first frame (thumbnail) or the last frame (exact hand-off);
- a frame referenced by any cut manifest (`root_cut.json`, `storyboard_cut.json`, lead-in manifests, and those named by
  Storyboard tree files);
- anything in a run folder with `sequence_state.json`, or under `video_eval`, the archive or `.stablenew-library`.

An unreadable cut manifest or tree stops the whole sweep. Each swept run gets a marker listing what was removed.

Two readers must be fixed in the same commit:
- `storyboard_root._frames_out_root` raises when frames are missing. With the marker, decode the unsmoothed clip instead
  (basis `decoded`), so Continue in Storyboard still works on older clips.
- `movie_clips_contract.extract_source_paths_from_bundle` prefers `frame_paths`; fall back to the video when any is gone.

Observation, not verified and not part of this package: the Output Library indexes every PNG, and Comfy frames carry no
`output_role`, so it treats them as primary and the phone publisher may be able to publish them. Retention here treats
"authoritative" as what the job's artifact record names.

## Owner questions (defaults built, 2026-11-27)

1. 3:4 size: 544x720 (built; 0.7 % crop) or 528x704 (no crop, 7 % fewer pixels)?
2. Selectable on the desktop before promotion? Built: yes, with Show experimental.
3. A 2:3 size? Built: 512x768 and 768x512.

## e. CK attention is the Make Video default (owner decision 2026-11-28)

Execution class: Standard. Model recommendation: Claude Code Sonnet 5.5 at high effort, or Codex equivalent.
Controller surface: none (catalog, picker text, names and tests). Validation: focused tests, `tests/video`, ratchets,
code map, PR gate. No GPU run and no download.

**Evidence.** The owner's blind rating of nine pairs, the 480x832 CK profile (`wan22_i2v_a14b_4step_ck_v1`) against A14B
1.0.0, in `%USERPROFILE%\Videos\StableNewAcceptance\VID-FRAME\a14b_ck_blind` (`pairwise.csv`, unblinded with
`pairwise_key.json`): six app pairs and the three WAN-BENCH-373 run-002 cases, 81 frames each.

| Question | Same | Standard attention better | CK better |
|---|---:|---:|---:|
| Likeness (fidelity) | 9 | 0 | 0 |
| Stability | 9 | 0 | 0 |
| Motion | 7 | 2 | 0 |

Speed: about 27% faster when warm (WAN-BENCH-373, 81 frames at 480x832: 85.1 s against 116.6 s of execution).

**Limits.** Every rated and timed clip was 480x832. CK has not been run at the other full-picture sizes, memory with CK
at those sizes is unmeasured, and no job of 1.1.0 itself has run on the GPU. Not QUALIFIED by the ledger.

**Built.**

- `wan22_i2v_a14b_4step_full_picture_v1` **1.1.0**: the 1.0.0 graph, files and sizes with the `ck` launch profile
  (`--use-ck-attention`, no graph node, the profile that was rated); approved and the Make Video default. A saved form
  that names the full-picture id, and the phone's Make Video, resolve to it.
- `wan22_i2v_a14b_4step_full_picture_standard_v1` 1.0.0: the same configuration with standard attention, approved and
  offered without Show experimental. It has its own id because the picker offers one entry per id.
- Full picture 1.0.0 is unchanged: jobs and Storyboard drafts frozen at it replay with standard attention.
- Warm-keep (120 s) and the launch guard are the existing ones. A running owned ComfyUI launched without CK refuses the
  job, a held one is released and relaunched, an install without `--use-ck-attention` is refused before it starts, and a
  startup that does not report CK attention blocks dispatch. A CK job never runs on standard attention.
- The start-and-end-image and 480x832 workflows keep standard attention; the 1.1.0 node-based CK arm of A14B 1.0.0 is
  a different, still unrated, eval arm.
- Known limit: a multi-segment job that names workflows with different attention profiles per segment (only possible
  from an eval suite or code) is refused at the first segment whose profile does not match the warm process.

## f. CK attention at the other full-picture sizes (GPU run 2026-11-28, owner approval)

Full picture 1.1.0, 81 frames, no smoothing, seed 374, through the eval harness at `85a59f91`, with the cases, prompts and
sources of section a's size test (SFW `subject_a` crops) plus a 480x832 control. **6 of 6 completed at their declared
sizes with a verified CK launch; no out-of-memory, device loss, `nvlddmkm` event or retry.** Frames from each clip look
coherent; the clips were not rated.

| Size | Start | Wall s | Peak VRAM MiB (of 12,282) | Free host RAM low GiB | Standard attention, 2026-11-27: wall s / peak / RAM low |
|---|---|---:|---:|---:|---|
| 544x720 | cold | 162 | 10,018 | 4.94 | cold 204 / 9,410 / 7.03 |
| 624x624 | cold | 151 | 9,332 | 5.38 | warm 108 / 9,630 / 7.05 |
| 720x544 | warm | 102 | 9,428 | 5.13 | warm 124 / 9,438 / 6.45 |
| 512x768 | warm | 100 | 9,467 | 5.93 | warm 126 / 9,567 / 7.55 |
| 768x512 | warm | 97 | 9,871 | 5.39 | warm 127 / 9,763 / 6.92 |
| 480x832 (control) | warm | 98 | 10,188 | 5.29 | not in that run |

- This closes section e's "CK has not been run at the other full-picture sizes" for these five sizes at 81 frames. Wall
  time includes encoding; other sessions ran CPU-heavy tests on both days, so times are indicative.
- The host RAM low point was 1 to 2 GiB under the standard-attention run's; the cause was not isolated.
- 121 frames with CK ran once later the same day (544x720, with smoothing, in VID-FINISH section 8): completed, peak
  8,851 MiB, free host RAM no lower than 11.14 GiB, 245 s cold. The same runs saw single-sample VRAM peaks of 11,065 MiB
  (720x544, 81 frames, cold) and 11,189 MiB (624x624, 33 frames, cold), above this table's figures: the one-second
  sampling catches the short decode peak unevenly, so treat about 11.2 GiB as the observed worst case.
- Still unmeasured with CK: 832x480. Likeness, motion and stability with CK are rated at 480x832 only.
- The catalog's 1.1.0 text still says CK is unmeasured at these sizes; changing it is a code change (pinned spec digest).
- The harness failed once reading its own record after the first clip had completed. That clip's figures come from its
  manifest and telemetry; it was not run again, so the other five ran as a second suite (hence two cold starts).

Evidence: `%USERPROFILE%\Videos\StableNewAcceptance\GPU-CHECKS\ck_sizes\`.

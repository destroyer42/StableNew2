# ANIM-LONG: follow the whole driving video (code, GPU run and sittings 2026-12-07)

Status: open

Status: **code, GPU run and rating done 2026-12-07; result in section 8 (the join-blend sitting is invalid).** All new workflow versions
are `experimental`, opt-in and never the picker's version. No published spec digest and no picker pin changed.
Written on Claude Code Sonnet 5.5 (High).

Owner request (2026-12-07): build "follow the whole driving video", use the `WanAnimate2Cache` node, test a higher reference strength, test
the motion-detail control (pose end) changing, and test whether blending a few frames around a join is needed.

Related: [LIM-LONG_121_frame_clips.md](LIM-LONG_121_frame_clips.md) (121-frame Animate-2 1.4.0, the picker's version),
[VUX-9d_continue_motion_spike.md](VUX-9d_continue_motion_spike.md) (sections 1-4 and 6: the continuation design this package builds),
`docs/Subsystems/Video/VIDEO_PIPELINE.md` section 7.1 (the sequence machinery it reuses).

## 1. What was built

**Follow the whole driver (opt-in, off by default).** A driving video of up to about 20 s (481 frames at 24 fps) is followed from its first
frame to its last, as one job.

- **Surfaces.** The desktop Driving video card ("Follow a driving video") has a "Follow the whole driving video" option with a join-blend
  box and a "Pose cache" choice. The phone follow flow has the same three settings (`whole_driver`, `join_blend`, `pose_cache`; the last two
  under Advanced). Both are offered only on an engine that has a continuation segment. No other new controls: `reference_image_strength`,
  `pose_strength`, `pose_start_percent` and `pose_end_percent` of the job are used as the job's values on **every** part.
- **Plan** (`src/video/whole_driver_plan.py`, pure). The driver's length at the clip's rate (24 fps; a driver at another rate is cut in
  seconds with the preparation's real-speed conversion) is `4n+1` frames, split **evenly** over the fewest segments of at most 121
  frames (the earlier segments take the extra step). Part k's driver window starts one frame before the previous part's last frame (overlap 1).
  A driver that fits one clip is queued as an ordinary single clip. Above one clip an advisory is shown. The cap is 481 frames (four
  segments of 121); the rest of a longer driver is not used and the plan says so. Refusals are typed (`driver`, `too_short`, `blend`,
  `too_long`, `request`) and written for the operator.
- **Admission** (`src/controller/whole_driver_clip.py`, `VideoSequenceControllerMixin.submit_whole_driver_job`): the plan is prepared (each
  part's driver window is cut by the existing motion-source preparation, off the UI thread), frozen as the ONE sequence NJR through
  `freeze_sequence_plan` / `build_sequence_njr` (`plan_digest`, `plan_origin: {kind: whole_driver, ...}`), and submitted once to
  `JobService.submit_njrs`. Each part's prepared driver is re-verified against its recorded bytes at admission and before the runner
  dispatches it (`verify_segment_drivers`). Each prepared window is under the 99 MB upload cap (the LIM-LONG fix applies per part, and a part is
  at most 121 frames).
- **Continuation segments re-anchor identity** (VUX-9d sections 1-4 and 6). Segment 0 is Animate-2 **1.4.0** (or **1.5.0** with the cache,
  below). Every later segment is the new workflow `wan_animate2_drive_continue_i2v_v1`: `reference_image` is the **original picture**
  (`{{input.identity_image}}`, so the face and clothes are conditioned on the source again, not on a generated frame) and the carried frame
  (the last frame of the previous part, a lossless PNG as in any sequence) is `continue_motion` through a `LoadImage`, with
  `video_frame_offset` fixed at 0 because each part's driver window already starts at the carried frame. The continuation workflow is
  `sequence_only`: it is not in the picker and is refused as a single clip.
- **Join blend** (optional, default 0, 0 to 8 frames, frozen in the plan as each later segment's `seam_blend_frames`): the VUX-9c seam blend
  (`blend_seam`) dissolves a later part's first N kept frames from the hand-off frame before them; no frame is added or removed. The
  VUX-9c limit is 24; this surface caps at `MAX_JOIN_BLEND_FRAMES = 8`. A value over 8 is refused in the desktop box and clamped (with a note) on
  the phone. A blend as long as a part is refused.
- **Two-shot default fix.** With the two-shot option on, the default driven length is clamped to `OfferedPairing.driven_max_frames` (81 on
  1.4.0) and the card says it did (`two_shot_length_decision` in `video_driver_card_contract.py`). An explicit length above the cap is still
  refused, as before.

Admission changes that make this possible (all narrow): `sequence_admission` accepts an `identity_image` input and requires it on a
continuation segment (`_continuation_errors`); `driving_frame_consumption` accepts `continue_motion` for the continuation graph only
(`_continuation_shape_ok`, tied to the pinned revision); the backend binds the original picture and the carried frame
(`comfy_workflow_backend._SEQUENCE_SOURCE_BINDINGS`); `latest_spec_per_workflow` and `capability_errors` leave `sequence_only` workflows out of
the picker and the single-clip path. `build_sequence_njr` takes an optional `lineage` (the phone's source link).

## 2. Versions, ids and digests

| Workflow id | Version | What it is | Governance | `picker_default` |
|---|---|---|---|---|
| `wan_animate2_drive_i2v_v1` | 1.2.0 / 1.3.0 / 1.4.0 | unchanged (1.4.0 is the picker's version, `OWNER_PICKER_VERSIONS`) | experimental | as before |
| `wan_animate2_drive_i2v_v1` | **1.5.0** | the 1.4.0 graph with `WanAnimate2Cache` on the model path (node `25`; node `13`'s `model` is rewired to it); device `cpu`, dtype `default` | experimental | **false** |
| `wan_animate2_drive_continue_i2v_v1` | **1.0.0** | continuation segment (original picture as identity, carried frame as `continue_motion`); sequence-only | experimental | **false** |
| `wan_animate2_drive_continue_i2v_v1` | **1.1.0** | the same with `WanAnimate2Cache` | experimental | **false** |

Digests (spec / template), as registered and pinned by `tests/video/test_anim_long_specs.py`:

| Version | Spec digest | Template digest |
|---|---|---|
| 1.5.0 | `08a90b87ad018347c0697ff1178e58bbc9fb6f3e337d16104fc8019e1d8c03fa` | `df6a6067b44e4bced57258ff423b188cb1a0bd6d4d14f12aa5540c22f2fd9e22` |
| continue 1.0.0 | `83d49bdf9c2d239e0773098981ad738326e006a91b19edbebfd9dca0f4862d31` | `08d3fc6c3658922865fcb7d5a4250ee10aeef7ecd28314cb7760fec4eb93dcbb` |
| continue 1.1.0 | `2a76638eb99c84204fec386edd1369fc9546540e9285a62f985bc20f211a5139` | `b0a23839b8f942cbdcea2d93e336c761edbe8eb49aacd7c7d9cd801d4cd3c686` |
| 1.2.0 (unchanged) | `6a3875644a770f0ea78ba173fc0d90f41bc32e78f4ca6d73eeb418e5659c6320` | `a371227170de97e5a83c154822735a937a3e7ec271bd02ed627c797c442f3065` (shared plain template) |
| 1.3.0 (unchanged) | `383e31fbe32c6b68dbd7ca7f15ba312cb4dc4db70e3644f3bb5c35b7caec0ded` | the same plain template |
| 1.4.0 (unchanged) | `58413dc084ee7e2c9469f0b5e5a4abc473e4dd0ef46f05e622031a815821b190` | the same plain template |

`tests/video/test_pr_vid_196_readiness_and_guidance.py` also pins the registry-level digests of the three new versions (1.5.0 `981ecc90...`, continue
1.0.0 `612ed8c4...`, continue 1.1.0 `3195b0c0...`) and leaves every earlier digest as it was. Limit records for 1.5.0 and continue 1.1.0 (ids `AL1`
cache RAM, `AL2` sequence-only) are in `src/video/limit_records.json`.

All three new versions carry the same provenance as 1.4.0 (ComfyUI v0.38.0, revision `6b747c04`, the same four model files); the continuation graph's
`continue_motion` input and the cache node exist in that revision (VUX-9d section 1.1). Each declares a 32 GB host-RAM floor warning when it carries the cache
(16 GB otherwise; a warning, never a block). The cache versions launch with the same Comfy Kitchen attention as 1.3.0/1.4.0.

## 3. What `WanAnimate2Cache` actually caches (read from the managed ComfyUI source; the node was not run)

Source read: `comfy_extras/nodes_wan.py` (`WanAnimate2Cache`) and `comfy/ldm/wan/model_animate2.py` (`PoseBranchCache`), managed v0.38.0
(v0.37.0 has the same node).

- **What it stores.** The **pose branch's per-block input** (the activation going into each pose block), not its K/V (the class says caching the
  input halves the memory and that re-projecting K/V on read costs about 4% of re-running the block). The pose branch runs on the pose latents
  with a fixed time embedding (`t_pose = 1`), so its state is the same at every sampling step; without the cache it is recomputed at every
  step, with it once per pose sequence and then read back. The node's own description says it roughly halves generation time (not measured here).
- **Key and lifetime.** One slot per distinct pose sequence, keyed on the pose latents (batch element 0) by exact tensor equality. Slots are
  least-recently-used and are evicted when the store device runs low on memory ("cache what fits"), so a full cache degrades to a recompute, not a
  crash. The cache lives with the model patcher and is freed on its cleanup. **It does not carry anything from one part to the next**: each part
  has a different pose window, so a different slot; the gain is inside each part's own sampling steps, and each part pays its own first pass.
- **Where.** `device` = `cpu` (system RAM; `gpu` would need VRAM the model already uses) and `dtype` = `default` (the model's compute dtype;
  `int8`/`int4` are lossy and are not used). RAM is about 12.5 GB at 480x832 and 81 frames (node description) and scales with resolution and
  length: expect more at 121 frames. LIM-LONG saw host RAM as low as 4.9 GB at 121 frames without the cache, so a PC with other applications open
  can run out, hence the warning below 32 GB free.
- **What it should not change.** `pose_strength` is applied to V after the cache read (`v_pose * pose_strength`), and `pose_start/end_percent`
  window the pose influence through the conditioning's timestep range, so these controls work the same with the cache. With `dtype: default` the
  cached input is the value the uncached run computes, so the output is **expected to match at the same seed**; the harness records whether it
  does (file bytes and every decoded frame's MD5). That is an expectation from the source, not a result.
- **Cautions (unverified).** The slot key is the pose latents only: the pose prompt and the CLIP features are not in it, so in a **long-lived warm
  ComfyUI process** a second job with identical pose latents and a different motion prompt could read the first job's cache. StableNew never
  holds a cache-version runtime warm, so this does not arise there. The node is `is_experimental=True` upstream.

## 4. Existing controls, and what the arms vary

`reference_image_strength` (default 1.0, range 0-10), `pose_strength` (1.0), `pose_start_percent` (0.0) and `pose_end_percent` (1.0) are the
operator controls Animate-2 already has (no UI added). The whole-driver path freezes the job's values on every segment (a test pins that all
parts carry them). The harness varies only these, one at a time, from the defaults. "Motion detail" is `pose_end_percent` (its help text: motion
is mostly established early, so a lower end can loosen fine detail while keeping the choreography).

## 5. Limits and design notes

- **Desktop Align Motion is not applied to the parts.** The option's note says so and a queue with an applied alignment is refused with the
  reason ("Turn Align Motion off or the whole-driver option off"). The phone's "fit" (align) mode takes 121 distinct
  source frames (`ALIGNED_MAX_PART_FRAMES`), so its parts are at most 121 frames, the same as "Don't line up" parts.
- The Pose cache is not offered with the two-shot option (1.5.0 has no pairing) and is a per-job choice for a plain clip or a whole-driver clip.
  With it on, a single clip swaps the engine record to 1.5.0 and prepares the driver again for it (the prepared record names its workflow).
- The desktop host still prepares a single-clip driver while the whole-driver option is on; that preparation is not used by the queue (wasted CPU,
  not a correctness issue).
- The phone's time estimate for a whole-driver clip is 7 minutes times the parts: a guess to be replaced by the harness's measured wall time.
- Identity is conditioned on the original picture in every part, but the motion carry is one frame: a movement the driver makes that the picture
  does not contain (a turn that shows the back of the head) is still a model problem at each join. The join blend only hides a pixel step.

## 6. GPU test harness (run 2026-12-07)

`tools/qualification/anim_long/` (`plan.py`, `run.py`, `sittings.py`, `__main__.py`; tests `tests/tools/test_anim_long_harness.py`). Jobs go
through the canonical path only (`VideoWorkflowController` -> NJR -> `JobService` -> SQLite queue -> `PipelineRunner.run_njr`, one job at a time on
the harness stack of the other acceptance tools: scratch queue and output, preflight, stop rules, PCIe/VRAM/RAM telemetry). The run refuses while
the StableNew app or any other ComfyUI/Forge is up. No prompt text is in the repository.

**Config** (the owner's, outside the repo): `C:\Users\rob\qual\animlong\config.json`, schema `stablenew.anim-long-config.v1`: `seed`,
`subjects` (picture, SHA-256, prompt), `drivers` (path, SHA-256, frames and fps as reported), `cases` (subject, driver, `long`). The file written on
2026-12-07 reuses the three LIM-LONG animate-2 sources, drivers and seed 1210 (same files, hashes re-checked), with `long` set on `a_armor_wave`
(271 frames at 25 fps, about 260 at 24: three parts) and `c_fullbody_run` (240 at 23.976: two parts); `b_armor_dance` is single-clip only to keep
the run shorter. Edit the file to change that; the plan digest follows it.

**Arms** (121-frame single clips unless noted; the same seed per case; every job records the experimental opt-in):

| Group | Arms | Question |
|---|---|---|
| `cache` | `base` (1.4.0) vs `cache_on` (1.5.0) | wall time, peak host RAM used, and whether the outputs match at the same seed |
| `ref` | `base`, `ref_1.15`, `ref_1.30` | does a higher reference strength hold identity better (or cost motion) |
| `pose` | `base`, `pose_end_0.85`, `pose_end_0.70` | does a lower pose end keep the choreography with less stiffness |
| `blend` | `blend_0` vs `blend_4` (whole driver, `long` cases only) | is a 4-frame blend at the joins needed |
| `rerun` | `base` on `a_armor_wave` | the 1.4.0 121-frame case that failed on the upload limit on 2026-12-05 |

`base` is run once and shared by the groups that name it. Default plan: 22 jobs (18 single clips, 4 whole-driver clips of 2 or 3 parts), estimated
**280 to 392 min of GPU time** (10 to 14 min per part, from the LIM-LONG runs). `--groups` and `--cases` narrow it (the digest follows).

**Command lines** (project interpreter, repository root; `D` is the digest `--dry-run` prints; for the config as written 2026-12-07 the full plan's
digest is `2842139177bbcec366d91ee20644dfde54737c4190601d9da38e019c18997ef5`):

```
python -m tools.qualification.anim_long --dry-run --check-files
python -m tools.qualification.anim_long --dry-run --compile --workdir C:\Users\rob\qual\animlong\dry
python -m tools.qualification.anim_long --run --plan-digest D --workdir C:\Users\rob\qual\animlong\run
python -m tools.qualification.anim_long --run --plan-digest D2 --groups rerun --workdir C:\Users\rob\qual\animlong\run_rerun
python -m tools.qualification.anim_long --report --workdir C:\Users\rob\qual\animlong\run
python -m tools.qualification.anim_long --build-sittings --workdir C:\Users\rob\qual\animlong\run [--sitting cache ref-1-15 ref-1-30 pose-end-0-85 pose-end-0-70 blend rerun] [--register]
```

- `--dry-run` prints the jobs, the digest and the estimate and starts nothing. `--check-files` re-hashes every picture and driver. `--compile` also builds
  every job's NJR offline (FFmpeg prepares the driver windows; a capturing job service keeps the NJRs; nothing is queued) and prints each one's
  workflow, length, numeric controls and, for a whole-driver clip, the segments and plan digest. It was run on 2026-12-07 for `c_fullbody_run` with the
  `cache`, `blend` groups: all four NJRs built (1.4.0, 1.5.0, and two 2-segment plans with different plan digests).
- `--run` refuses unless `--plan-digest` is the digest of the plan it would run, the config's files match their hashes, the work folder is empty and
  preflight passes. Exit codes: 0 ok, 1 refused, 2 device-loss signal, 3 preflight refused, 4 a job failed or was refused, 5 stopped by a runner rule
  (two failures in a row, a resource refusal, 75 minutes on one job). A failed job is recorded and the next runs.
  Evidence: `run.json` (per job: status, wall seconds, cold/warm, host RAM low and the peak used, VRAM peak, PCIe, clip path and SHA-256, decoded-frame
  digest), `plan.json`, `telemetry/`, `workspace/`.
- `--report` prints the cache comparison (wall time off and on with cold/warm, peak host RAM used, `same_file`, `same_frames`) and one line per job.
  Peak host RAM used is total RAM minus the lowest available RAM seen during the job. The runtime is released after each job, so each job starts cold.
- `--build-sittings` builds, **only on demand and never over an existing folder**, one blind pairs sitting per candidate (the review gateway pairs
  format and the CONT-3 questions: same person, anatomy, motion, artifacts, the one to keep; sides shuffled, neutral file names, arm names only in the
  key on this PC) and, for `rerun`, a single-clip "is this still the person in the picture" sitting. `--register` puts each in the phone's To rate list
  (`tools.review_gateway_rating`).

Suggested order: `--groups rerun` first (one job, about 10 to 14 min: it settles the upload-limit fix), then `cache`, `blend`, `ref`, `pose`.

## 7. Evidence boundary

- **Implementation:** the code above; tests (all CPU, fake backends): the planner, the specs and digests, admission and the executor with a fake backend
  (a whole-driver clip through `run_njr`: continuation workflow, carried frame, original picture, per-part driver windows, the join blend, the
  cache versions), the controller facade, the desktop option and the two-shot clamp (real Tk), the phone flow, and the harness.
- **Demonstration:** the offline compile of real NJRs from the owner's files (above).
- **Not GPU-verified when the code was written (section 8 says what the run settled):** that the continuation graph (`continue_motion` plus the original picture) actually runs on ComfyUI and holds
  identity at the joins; that the cache version runs, saves time and RAM as the node says, and gives the same output; that a 93-frame aligned part
  works; that the join blend improves a join; that 1.4.0 at 121 frames runs for `a_armor_wave` after the upload fix; wall time per part;
  whether the phone and desktop Queue paths work against a live app. Nothing is QUALIFIED.
- **Governance:** the new versions are `experimental` (warn, don't block; the job records its own opt-in). Promotion, a picker pin or a default-on
  setting each need an owner decision after the rating; none is proposed here.
- **Execution class for the run:** one session, the app closed, on the PC (an RTX 4070 Ti), unattended after the digest is approved; about 4.7 to 6.5 h
  for the full plan or 10 to 14 min for `--groups rerun`.

## 8. Result (2026-12-07)

All 22 jobs of the full plan completed on the RTX 4070 Ti (VRAM peaks 11,324 to 11,908 MiB), as did the one-job `rerun` before
it. Cache and per-job figures are from `--report`; sitting answers are unblinded from each sitting's `pairwise_key.json`.

**Pose cache (1.5.0 against 1.4.0, same picture, driver and seed):**

| Case | Wall time off, on | Peak host RAM used off, on | Decoded frames |
|---|---|---|---|
| `a_armor_wave` | 584.5 s (cold), 511.5 s | 20.9 GB, 40.0 GB | identical |
| `b_armor_dance` | 558.6 s, 462.2 s | 22.2 GB, 41.2 GB | identical |
| `c_fullbody_run` | 554.0 s, 461.4 s | 20.8 GB, 38.7 GB | identical |

On the two warm pairs the cache saved 93 to 96 s (17%) for about 18 to 19 GB more host RAM, with the same output.

**Blind sittings:** all 17 pairs of the six pairs sittings got "Same" on all five questions (cache, reference strength 1.15 and
1.30, pose end 0.85 and 0.70, join blend 4). The owner's notes say the clips looked identical. The decoded frames of the
reference-strength and pose-end arms do differ from the base, so those controls reached the job; how large the pixel difference
is was not measured. `anim-long-rerun` (one clip): "Yes", still the same person.

**The join-blend sitting is invalid.** For a whole-driver job the harness took the first artifact from
`collect_canonical_artifacts`, which was the **last part's clip** (85 and 117 frames), not `whole_driver.mp4` (257 and 237
frames). The rated pairs held no join and no blended frame, and their decoded frames are identical. The joined movies exist and
differ between blend 0 and blend 4; nobody has rated them. The product's result sets the assembled movie as
`video_primary_artifact`; whether any product screen reads the artifact list the way the harness did was not checked.

**Recovery (18 Dec, ANIM-LONG-RECOVER, CPU only).** The harness now takes the joined movie from the sequence ledger
(`tools/qualification/anim_long/joined.py`), not the first artifact, and drops the clip when it cannot prove it. The four joined originals
were found in the existing job folders and verified (ledger and assembly manifest agree, SHA-256 matches, 24 fps, decoded frames
257 and 237, joins at frames 89 and 173 for `a_armor_wave` and 121 for `c_fullbody_run`; blend 0 and blend 4 differ near every join).
The fresh blind sitting is `anim-long-blend-joined` (folder `C:\Users\rob\qual\animlong\recover-joined`); the old `anim-long-blend`
files, ratings and key are untouched. Not registered or sent in this task. Command: `--recover-joined`.

**Whole-driver wall time:** 1,034 and 1,086 s for three parts, 1,114 and 1,122 s for two (the phone estimates 7 min per part).

- **Follows:** keep the default reference strength and pose end. The cache is on by default on a 64 GB host since
  13 Dec: 17% faster for 18-19 GB more RAM (peak 38.7-41.2 GB). Fix the harness to take the joined movie, then rebuild the blend sitting from the existing
  outputs (no GPU run); that sitting is also the first look at identity and continuity across the joins.
- **Shown:** the continuation graph and 2- and 3-part jobs run to completion; 1.4.0 at 121 frames runs for `a_armor_wave` after
  the upload fix; the cache reproduces the frames, faster, at a higher RAM cost, on three cases and one seed.
- **Not shown:** identity or continuity at joins; whether the join blend helps; a 93-frame aligned part; the phone and desktop
  Queue paths against a live app. Nothing is QUALIFIED.

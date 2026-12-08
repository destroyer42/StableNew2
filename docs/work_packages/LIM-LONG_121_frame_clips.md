# LIM-LONG: 121-frame TI2V-5B and Animate-2 clips (code done, GPU run done 2026-12-05 except one case, rating not run)

Status: open

Status: **code done 2026-12-05; GPU run 2026-12-05; rated by the owner 2026-12-06. Animate-2 1.4.0 (121 frames, 5 s) is now the picker's
Animate-2 version (owner decision 2026-12-06, section "Decision after the rating"). TI2V-5B 1.5.0 stays opt-in. One case, `a_armor_wave` at
121 frames, has still not been re-run after the upload-limit fix.**
Written on Claude Code Sonnet 5.5 (High).

Origin: `docs/assessments/2026-11-30_LIMITS-AUDIT_self_imposed_limits.md` section 6, item 7 (V2, V3): "Raise to 121 frames as
new versions with the long-clip advisory above 81 and timeouts re-set." This package is the code, a GPU plan and a rating plan.
It follows how LIM-VIDEO added new versions ([LIM-VIDEO_gpu_plan.md](LIM-VIDEO_gpu_plan.md)).

## Decision after the rating (2026-12-06)

The owner answered both sittings (`lim-long-animate2`, `lim-long-ti2v`; unblinded results below). The sections after this one describe the
package as merged on 2026-12-05; where they say the new versions are "never the picker's version", this section supersedes them for Animate-2.

**Rating results (owner, 2026-12-06, blind pairs of the 81-frame and the 121-frame clip of one source, seed 1210).**

| Sitting | Pair | Looks like the source | Stable (no warping) | Better motion |
|---|---|---|---|---|
| `lim-long-animate2` (Animate-2 1.4.0) | `b_armor_dance` | tie | tie | **121 frames** |
| `lim-long-animate2` (Animate-2 1.4.0) | `c_fullbody_run` | tie | tie | **121 frames** |
| `lim-long-ti2v` (TI2V-5B 1.5.0) | three pairs | mixed | mixed | mixed |

- **Animate-2: in both pairs, 121 frames was preferred on motion; fidelity and stability were ties.** By the reading rule above (121 passes
  when it is not worse than 81 on "Looks like the source" and "Stable" in at least two pairs), it passes on both pairs. It says "no
  difference shown on these two sources", not a qualification; the governance of 1.4.0 stays `experimental` (warn, don't block, N1).
- **TI2V-5B: mixed, and the owner noted that both lengths look poor ("weird faces").** There is no case for 121 frames on TI2V, and
  the problem is not the length. **TI2V 1.5.0 stays opt-in** (`picker_default: false`); the picker keeps the approved 1.3.0 for TI2V.
- **Not re-run: `a_armor_wave` at 121 frames** (failed on the upload limit on 2026-12-05; the fix is below). The Animate-2 decision rests
  on the two sources that ran. The case is on the list for the next GPU session.

**Decision (owner, 2026-12-06): Animate-2 1.4.0 becomes the picker's driving-video version.** What that changes:

- **Mechanism: a registry pin, no spec edited.** `OWNER_PICKER_VERSIONS` in `src/video/workflow_registry.py` is a small table of owner
  decisions, `{"wan_animate2_drive_i2v_v1": "1.4.0"}`, which `latest_spec_per_workflow` ranks first: a pinned version that is registered is the
  workflow's picker version, ahead of governance and of the `picker_default: false` flag. It was chosen because a spec's pinned digest covers its
  `governance_state` and `backend_defaults`, so the other ways to record the decision (remove the flag, approve 1.4.0, or register 1.5.0
  as 1.4.0 without the flag) change a published digest or add a version, and approving would also overstate the evidence (no qualification
  exists). With the pin, **no spec changes: 1.3.0 and 1.4.0 stay registered and byte-identical, every digest pinned in
  `tests/video/test_pr_vid_196_readiness_and_guidance.py` is unchanged, and stored jobs replay against the exact revision they froze.**
  The `picker_default: false` flag stays on 1.4.0 (it is part of the pinned spec) and now means "never the picker's version unless the owner
  pinned it". Removing the pin returns Animate-2 to 1.3.0 in the picker; nothing else needs to change.
- **Where it shows.** Every surface reads `latest_spec_per_workflow`, so the Make Video picker, the "Follow a driving video" card, the
  phone's `follow_engine` section (`length.max_s` 5.0, `default_s` per the engine's default) and the follow-a-driver flow all offer 1.4.0. The
  desktop and phone limit texts ("A driven clip can be at most 5.0 s") derive from the engine's length policy; nothing was hard-coded to 3.4 s.
- **Driver lengths.** A driver's default clip follows its duration up to 121 frames (a 4 s driver gives 93 frames, one of exactly 5 s gives 117, one of 5.1 s or more 121).
  Above 81 frames the existing long-clip advisory is shown (a warning, never a refusal). The history timeout is 1800 s. A driver longer
  than 5 s is still cut to its first 5 s (the summary says so): "follow the whole driver" over several segments is not built.
- **Two-shot option: no clip over 81 frames, so its driven shot stays capped at 81.** No two-shot clip with a driven shot over 81 frames has GPU
  evidence, and the Stage A rating that offered the option was made on 81-frame driven shots, so the option is not widened. The code forced
  one change: `offered_pairings` is keyed on the form's engine version, and a driver's preparation is bound to that version (a
  1.4.0 preparation is refused for a 1.3.0 shot), so leaving `OFFERED_PAIRINGS` as it was would have hidden the option from the card's default
  engine. The table now also holds Animate-2 1.4.0 then TI2V-5B 1.3.0 with `driven_max_frames=81` (the 1.3.0 pairing is unchanged). 1.4.0 runs the
  1.3.0 graph, so its 81-frame driven shot is what Stage A ran; the card plans with the 81-frame cap, and a form whose clip is longer (the
  default for a driver of 3.5 s or more) is refused in the card with the existing message ("A driven shot is at most 81 frames (3.4 s); this one
  needs ..."), cleared by choosing 3.4 s or less. A two-shot clip with a longer driven shot, or a driver split over several shots, is a later
  package with its own GPU check.
- **Unchanged:** TI2V (1.3.0 is the picker's; 1.5.0 opt-in), A14B, SVI, Continue, the retired Animate-2 prompt mode and every older Animate-2
  version (cap 81, replay as before).
- **Host RAM still bounds it.** One 121-frame Animate-2 job left 4.9 GB free (floor 16 GB; it completed). The default clip of a longer driver is now
  the long one, so the readiness floor and the warning are what protect a busy PC; nothing here changes the floor.

## What changed

| Engine | New version | Cap | Advisory | History timeout | Governance |
|---|---|---|---|---|---|
| Wan2.2 TI2V-5B (`wan22_ti2v_5b_i2v_v1`), 480p | **1.5.0** | 121 frames (was 81) | above 81 frames | 900 s (was 600 s) | `experimental` |
| Wan-Animate-2 driving video (`wan_animate2_drive_i2v_v1`) | **1.4.0** | 121 frames (was 81) | above 81 frames | 1800 s (was 1200 s) | `experimental` |

- **Nothing published is edited.** TI2V 1.5.0 is the 1.3.0 graph, files and template with a longer length policy
  (`WAN22_LONG_FRAME_COUNT_POLICY`: 17..121 in steps of 4, default still 49) and a new qualification text. Animate-2 1.4.0 is the
  1.3.0 graph (Comfy Kitchen attention, 120 s keep-warm) with the same longer policy. Every earlier version still caps at 81 and
  replays as before; the pinned spec digests of the old versions are unchanged, and the two new digests are pinned in
  `tests/video/test_pr_vid_196_readiness_and_guidance.py`.
- **The advisory is the existing mechanism, not a block (N1).** `advisory_above: 81` in the frame-count policy makes the length
  line say, above 81 frames, "Longer than 81 frames: expect a longer run and more RAM, and the motion may drift or loop back toward
  the starting pose" (the A14B text, `frame_count_advisory`); it is a warning only, and the job still runs with its own
  experimental opt-in. A request for a
  length the policy does not allow (125, or 83 on a 4n+1 grid) is still refused, at the builder and again in
  `ComfyWorkflowVideoBackend.execute`.
- **Timeouts are re-set in proportion**: the per-spec `history_timeout_seconds` is `_history_timeout_for`, so the 600 s and 1200 s
  of the 81-frame versions become 900 s and 1800 s (a clip of 121 frames has 1.5 times the frames, and attention grows faster
  than that). A hang past it is still a failure, never a retry.
- **(As merged 2026-12-05; superseded for Animate-2 by "Decision after the rating" above.) The picker keeps the versions it offered before; both new versions are opt-in.** `latest_spec_per_workflow` offers the newest
  approved version of a workflow, else the newest registered. TI2V 1.3.0 is approved, so it stays the picker's TI2V. Animate-2 has no
  approved version, so its newest registered version would have become the picker's the moment this merged (as 1.3.0 did), and a 4 s
  driver would have defaulted to 93 frames instead of 81. To prevent that, both new specs carry `backend_defaults["picker_default"] = False`
  and `latest_spec_per_workflow` ranks such a version below any version without it: **Animate-2 stays 1.3.0 in the picker, the phone and
  the follow-a-driver flow, a driver's default clip stays at most 81 frames (3.4 s), and the two-shot option keeps its single 1.3.0
  pairing** (`OFFERED_PAIRINGS` is unchanged). 1.4.0 and 1.5.0 stay registered and selectable by an explicit version with the job's own
  experimental opt-in (an eval suite or a stored form names the version). Making either the picker's version is the owner's decision after
  the rating below, as a separate revision (removing the flag, or approving 1.5.0). The retired prompt-mode Animate-2 has no new version.
- **Driver clips and two-shot clips stay at 81 frames by default.** Because 1.4.0 is not the picker's version, the Follow a driving video
  card, the phone's `follow_engine` section and the two-shot option still show "at most 3.4 s" and cap at 81 frames. A longer driven clip is
  reached only by naming 1.4.0. No two-shot clip with a driven shot over 81 frames exists, so none has GPU evidence.
- **A real bug found on the way: preparing a driving clip of 100 frames or more failed.** The Animate-2 driving clip is prepared
  with FFmpeg (`src/video/motion_source_plan.py`), whose frame-stamp expression was one flat sum of `gte(N,i)*k` terms; FFmpeg's
  expression parser fails with "Cannot allocate memory" at 100 or more terms, so no prepared driver of 100 or more output frames
  could be made (at 24 fps, anything over 4.1 s). The sums are now grouped into a balanced tree from 100 terms up
  (`_sum_expression`, depth about log2 n); plans of 99 terms or fewer produce byte-identical text, so every existing prepared-source
  digest is unchanged. Tests: `tests/video/test_lim_long_121_frames.py` (the grouped expression evaluates to the same ticks, and a
  real FFmpeg run accepts the 121-frame chain).
- **A second bug found by the GPU run: the prepared 121-frame driver was over ComfyUI's upload limit** (section "GPU evidence"). Cause:
  an eval run (`MotionPreparationCache.prepare` -> `prepare_for_form`) named no `cover`, so a 3840x2160 driver was prepared losslessly at its
  own size (54 to 145 MB for the three drivers at 81 and 121 frames), and the over-limit check ran only when a `cover` was present. Now
  (`src/video/motion_source_preparation.py`, `src/video/comfy_api_client.py`):
  - `prepare_for_form` with no `cover` uses the workflow's working frame (`working_cover` of its `source_preparation` targets, 832x832 for
    Animate-2, enough for either orientation), so the driver is scaled down to cover it (same aspect, never cropped, the node's `area` filter);
    an explicit `cover` still wins. The three real drivers now prepare at 1480x832 / 832x1480 and measure **18 to 25 MB at 81 frames and
    25 to 36 MB at 121 frames** (limit 99 MB), from 54 to 145 MB.
  - Every preparation made for a workflow (`MotionSourceRequest.for_upload`, implied by `cover`) caps the FFmpeg encode at the upload limit
    and refuses a larger result up front with the closed reason `output_too_large_to_upload` ("more than ComfyUI accepts in one upload (99 MB),
    even scaled to the working size. Choose a shorter duration or a lower-resolution or less detailed clip"); nothing is kept.
  - `validate_prepared_record` (queue admission, the NJR builder and input re-verification) refuses a prepared file already over the limit, so
    an old or hand-made record fails at admission, not at submit.
  - `ComfyApiClient.upload_image` refuses a file over `MAX_UPLOAD_BODY_BYTES` with `UploadTooLargeError` before sending a byte, so a driver that
    still reaches an upload is never a raw HTTP 413.
  Tests: `tests/video/test_lim_long_121_frames.py` (the default cover, the capped encode and the refusal, the client guard, and a real FFmpeg
  4K driver at 121 frames that scales to 1480x832 and stays under the limit).

## Offline acceptance (done)

`tests/video/test_lim_long_121_frames.py` and the updated pins:

- the two versions register, are experimental, keep the old graph, and carry `picker_default: false`. The picker keeps TI2V 1.3.0; **since 2026-12-06 it offers Animate-2 1.4.0 by the owner's pin** (`OWNER_PICKER_VERSIONS`), so a 4 s driver defaults to 93 frames and one of 5.1 s or more to 121, with the advisory above 81;
- old versions cap at 81 (and 720p is untouched): 121 is refused at the builder and in `execute`; 125, 120 and 83 are refused on the new ones;
- compile at 121 frames: TI2V node "8" `length` is 121, and the graph equals 1.3.0's except for the length;
- the advisory text is shown above 81 and not at 81 or below (`length_policy`, `frame_count_advisory`, the driven-clip duration line);
- executor path: a TI2V job at 121 frames reaches the backend with 121 frames and reconciles ("match"), the same job frozen at 1.3.0
  is refused; an Animate-2 stack runs lengths 81 then 121 on the same seed through the managed-runtime fakes and the warm hold;
- history timeouts are 900 s and 1800 s against the old 600 s and 1200 s.

## GPU plan (not run)

A suite is cases x arms with one engine form per arm, and a motion case needs a driver-capable arm, so TI2V-5B and Animate-2 are
**two suite files** (the request named one, `lim_long.suite.json`; a single suite cannot hold both engines). Both are in
`C:\Users\rob\qual\limlong\` with the pictures (`images\`) and the three driving clips (`motion\`) copied there, and every source and
copy hashed in `input_record.json`.

| Suite | Engine and version | Cases (the same three sources in both) | Arms | Jobs |
|---|---|---|---|---|
| `lim_long_ti2v.suite.json` | `wan22_ti2v_5b_i2v_v1` 1.5.0, 480x832, 24 fps | `a_armor_arch`, `b_armor_hall`, `c_fullbody` (picture and a motion sentence each) | `f81`, `f121` | 6 |
| `lim_long_animate2.suite.json` | `wan_animate2_drive_i2v_v1` 1.4.0, 24 fps, pose and reference strength 1.0 | `a_armor_wave` (6248328, hand wave, about 260 frames at 24 fps), `b_armor_dance` (4316250, about 433), `c_fullbody_run` (6455341, 240) | `f81`, `f121` | 6 |

Every job of a case uses the same picture, prompt and the suite seed 1210 (the arms differ only in `frame_count`; the arm forms carry no
prompt or seed). Each driver holds at least 121 frames at the workflow's 24 fps once prepared, so neither length holds a last frame. Each
job records the experimental opt-in. Interpolation, smoothing, upscale and helper LoRAs are off. The 81-frame arm is the baseline in each suite.

**Dry run (no GPU)**, from a checkout of the merged commit with the project interpreter; both exit 0 and print the per-job plan:

```
python -m tools.acceptance.eval_suite_acceptance --suite C:\Users\rob\qual\limlong\lim_long_ti2v.suite.json --dry-run --reports-dir C:\Users\rob\qual\limlong\dry\ti2v
python -m tools.acceptance.eval_suite_acceptance --suite C:\Users\rob\qual\limlong\lim_long_animate2.suite.json --dry-run --reports-dir C:\Users\rob\qual\limlong\dry\animate2
```

The TI2V dry run shows 6 jobs (frames 81 and 121, seed 1210, 480x832, experimental opt-in); the Animate-2 dry run shows 6 jobs and
prepares each driver at 81 and at 121 frames (it needs FFmpeg and decodes the 4K drivers, so it takes a few minutes).

**The run** (after the owner's go-ahead, with StableNew and any ComfyUI/A1111 closed; the harness launches its own managed ComfyUI
and refuses when anything serves the endpoint). TI2V first, then Animate-2, so the warm hold is not swapped:

```
python -m tools.acceptance.eval_suite_acceptance --suite C:\Users\rob\qual\limlong\lim_long_ti2v.suite.json --reports-dir C:\Users\rob\qual\limlong\run_ti2v
python -m tools.acceptance.eval_suite_acceptance --suite C:\Users\rob\qual\limlong\lim_long_animate2.suite.json --reports-dir C:\Users\rob\qual\limlong\run_animate2
```

Do not pass `--vram-ceiling-mib`; the default records and never stops on usage (`TESTING_AND_CI.md` section 11d). Optionally pass
`--job-timeout-minutes 30`, which stops a job running past the new Animate-2 history timeout rather than waiting on it.

**Expected time (estimate, nothing measured at 121 frames).** TI2V-5B 49 frames took about 83 s including a cold start; allow 2 to 3 min
a job at 81 frames and 4 to 6 min at 121: **about 30 to 40 minutes for the 6 jobs** with a cold first job. Animate-2 81 frames with CK
attention had a median of 326 s warm (2026-11-25 benchmark); allow 6 min a job at 81 and 10 to 14 min at 121 (attention grows faster
than the frame count): **about 55 to 75 minutes for the 6 jobs**, a minute or two more for the 4K driver preparation of each job. In all
**about 1.5 to 2 hours of GPU time**, and the 1800 s history timeout is the longest a job may take.

**Recorded** (per job, in `telemetry_table.csv`, the report and the telemetry files): wall time, **peak VRAM**, **lowest free host
RAM**, the delta peak, temperature, PCIe width, whether it ran cold or warm, the runtime release record and the clip metrics. The TESTING_AND_CI
section 11d rule applies: no VRAM or RAM figure ends the run; it stops only on an out-of-memory or other raised error, a process crash,
device loss (`nvlddmkm`; no retry), a hang past the timeout, or the harness's two-consecutive-failures rule. An unreadable `nvidia-smi` is
an evidence gap and is reported as one. Check the card's PCIe width before each run (`pcie_width_min` must stay x16; see the GPU/riser
incident note).

## GPU evidence (run 2026-12-05, owner-authorized, harness run on `b7ff22dd`)

Source: `C:\Users\rob\qual\gpu-batch\results_2026-12-05.md` section 5a (reports and telemetry under `C:\Users\rob\qual\limlong\run_ti2v` and
`run_animate2`; the harness output is `limlong_ti2v_pairs` and `limlong_animate2_pairs`). Peak VRAM in MiB on the 12 GB card (12.3 GB), lowest
free host RAM in GB. No device loss, no timeout, no fallback.

| Engine and length | Jobs | Time per job | Peak VRAM | Lowest free host RAM |
|---|---|---|---|---|
| TI2V-5B 1.5.0, 81 frames | 3 of 3 | 131.2 / 91.5 / 90.1 s | 11,147 / 11,179 / 11,051 | 24.4 to 27.0 GB (all six) |
| TI2V-5B 1.5.0, 121 frames | 3 of 3 | 133.1 / 139.9 / 149.3 s (limit 900 s) | 10,603 / 11,821 / 11,821 | 24.4 to 27.0 GB (all six) |
| Animate-2 1.4.0, 81 frames | 3 of 3 | 331.1 / 309.8 / 306.6 s | 11,203 / 11,737 / 11,737 | 11.4 / 8.6 / 16.0 GB |
| Animate-2 1.4.0, 121 frames | **2 of 3** | b_armor_dance 584.9 s, c_fullbody_run 544.5 s (limit 1800 s) | 11,299 / 11,737 | **4.9** / 11.3 GB |

- TI2V-5B at 121 frames cost little more than at 81 (133 to 149 s against 90 to 131 s) and peaked at 11.8 GB of the 12.3 GB: it fits, with
  about 0.5 GB to spare. Temperature reached 82.7 C. The 900 s timeout is far above what was needed.
- Animate-2 at 121 frames took 545 to 585 s, 1.8 times its 81-frame time for 1.5 times the frames, against a 1800 s limit; peak VRAM did not
  rise (11.3 to 11.7 GB).
- **Low host RAM: one Animate-2 121-frame job (b_armor_dance) left 4.9 GB of host RAM free**, under the workflow's 16 GB readiness floor
  (the 81-frame jobs were 8.6 to 16.0 GB). It completed, but a PC with other applications open could run out. Treat host RAM as the limit
  to watch on Animate-2 at 121 frames; nothing here changes the floor.
- **a_armor_wave at 121 frames FAILED in 3.3 s, before any generation**: `POST /upload/image was refused with HTTP 413: Maximum request body
  size 104857600 exceeded`. The prepared 121-frame driver of the 4K source was over ComfyUI's 100 MB upload limit. It was not retried (a code
  and driver-size issue, not the harness). The fix is the "second bug" bullet above; that case has not been re-run since, so Animate-2 has
  121-frame evidence for two of the three sources only.
- Sittings registered: `lim-long-ti2v` (three pairs) and `lim-long-animate2` (two pairs; a_armor_wave has no 121-frame clip to pair); blind
  keys are in `C:\Users\rob\qual\gpu-batch\_key_limlong_*_pairs`. They are unanswered, so there is **no drift rating yet**.

## Rating plan (blind, on the phone; run by the owner 2026-12-06, results above)

**Question.** Does a 121-frame clip drift, against the 81-frame clip made from the same source and seed: in the person's identity, in
colour, and in how the motion ends?

**Sitting design.** One RG-170 `pairs` sitting per engine (two sittings, three pairs each; the owner may do both in one go). Each pair
is the 81-frame and the 121-frame clip of one case, in a random A/B order per pair (`arm_order_is_swapped(seed, case_id)`).

1. After a run, build the blind folder from the run's clips with `build_pairing` of `tools/qualification/vid_cand382/pairwise.py`
   (the `pairwise` command of that package is tied to the A14B arm names, so call the function with `baseline_arm="f81"`,
   `candidate_arm="f121"`, `seed=1210`, the clips of one engine as `{case_id: {arm_id: path}}` and a new empty `out_dir`). It copies the clips
   (the originals stay untouched) and writes `pairwise.csv`, `pairwise_key.json` and the `pairwise_blind\` folder; it never overwrites.
2. Write `HOW_TO_RATE.txt` in that folder with one block per pair. A block is `pNN:` on its own line, then `prompt: ...` and/or
   `source image: <path>`, then plain lines (the phone shows them as the pair's context). Put this line in every block:
   *"Watch the first second and the last second: does her face or hair look like a different person at the end, has the colour or
   lighting shifted, and does the movement end naturally (not slowing, freezing or warping)?"* and give the source picture, so identity
   can be judged against it.
3. Register: `python -m tools.review_gateway_rating pairs <blind folder> --task-id lim-long-ti2v --title "LIM-LONG TI2V 81 vs 121"`
   (and `--task-id lim-long-animate2` for the other). It registers a file in the PC's rating folder; the running app's sync worker sends it
   to the gateway. It prints no prompts or arm ids.
4. The owner answers each pair on the phone with the sheet's three points (the phone's labels): **Looks like the source**
   (identity and colour against the picture), **Stable (no warping)** (drift and warping during the clip), **Better motion**
   (the movement, including how it ends). "Same" is a valid answer. The question about drift is carried by the note in step 2, not by
   a fourth column; ask for a note in the sheet where something is wrong.
5. When all pairs are answered, unblind and score with `python -m tools.qualification.vid_cand382 score-pairwise --sheet pairwise.csv
   --key pairwise_key.json`, then `python -m tools.review_gateway_rating record-outcome <TASK_ID> --dry-run` and without `--dry-run`.

**Blinding is partial and cannot be made full:** the 121-frame clip is longer (5.0 s against 3.4 s), and the owner will see that. The rating
is of drift, not of preference for length.

**A reading rule, written before the sitting (the owner may change it before the run).** The 121-frame clip passes for an engine when, in at
least two of its three pairs, it is not worse than the 81-frame clip on "Looks like the source" and "Stable". One pair where 121 is clearly worse on
both is reported as such with its clip name. Three sources and one seed per case say nothing about other sources; a pass means
"no difference shown on these three", not a qualification. The CONT-1 check is the model for how to read the result ("no difference shown").

## Acceptance (from the audit item)

- Three sources per engine complete at 121 frames (and at 81), with no case ending in out-of-memory or timeout: read from the run's report.
- The owner rates drift of 121 against 81 as above.
- Then, as a separate revision and the owner's decision: promote TI2V 1.5.0 to `approved` (the picker then offers it), or keep it experimental
  with its warning; likewise Animate-2 1.4.0 stays experimental. **Decided 2026-12-06:** TI2V 1.5.0 stays experimental and opt-in; Animate-2 1.4.0
  stays experimental and becomes the picker's version by the registry pin (no new revision was needed). If a case runs out of memory or times out, the figure becomes the cap
  of a new revision, never an edit of 1.5.0 or 1.4.0.

## Not verified

Rated 2026-12-06 (see "Decision after the rating"): two Animate-2 pairs and the TI2V pairs; the rating is of those sources and one seed, not a qualification.
The sentence that follows is the 2026-12-05 state and is kept for the record: drift (identity, colour, the end of the motion) of 121 frames against 81 was unrated. Animate-2 1.4.0 at 121 frames has run for two of three
sources; the third (a_armor_wave) failed on the upload limit before this fix and has not been re-run with it. VRAM and time are measured
for those runs only (one seed per case), and host RAM at 121 frames was as low as 4.9 GB. After the fix the three real drivers prepare to
under 99 MB (measured by running the preparation with real FFmpeg, no GPU); no job was run with it. Two-shot clips with a driven shot over
81 frames do not exist (the option's driven shot is capped at 81 frames on 1.4.0 and the card refuses a longer one).

## Out of scope

A14B, SVI, Fun Control, LTX, Continue and smoothing code, helper LoRAs, lengths above 121 frames, 720p TI2V (the 1.4.0 revision keeps its 81
cap) and the retired Animate-2 prompt mode are not touched. `STATUS.md` and `REVIEW_GATEWAY.md` were not edited by the 2026-12-05 package; the 2026-12-06 picker decision adds one line to `STATUS.md` and updates the one `REVIEW_GATEWAY.md` limits line that stated 81 frames.

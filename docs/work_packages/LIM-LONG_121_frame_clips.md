# LIM-LONG: 121-frame TI2V-5B and Animate-2 clips (code done, GPU run and rating not run)

Status: **code done 2026-12-05 (offline tests and dry runs only); the GPU run and the rating sitting have not been run and need the owner's go-ahead.**
Written on Claude Code Sonnet 5.5 (High).

Origin: `docs/assessments/2026-11-30_LIMITS-AUDIT_self_imposed_limits.md` section 6, item 7 (V2, V3): "Raise to 121 frames as
new versions with the long-clip advisory above 81 and timeouts re-set." This package is the code, a GPU plan and a rating plan.
It follows how LIM-VIDEO added new versions ([LIM-VIDEO_gpu_plan.md](LIM-VIDEO_gpu_plan.md)).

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
- **The picker.** It offers the newest approved version of a workflow, else the newest registered. TI2V 1.3.0 is approved, so the
  picker **keeps 1.3.0** and 1.5.0 is reached only with *Show experimental* or by id and version (as 720p 1.4.0 is). Promoting 1.5.0
  to approved is the owner's decision after the rating below, as a separate governance revision. Animate-2 has no approved
  version, so **1.4.0 becomes the picker's Animate-2 as soon as this merges** (as 1.3.0 did); lengths above 81 then show the advisory.
  The retired prompt-mode Animate-2 has no new version.
- **Two-shot clips.** `OFFERED_PAIRINGS` gains the pairing Animate-2 1.4.0 then TI2V-5B 1.3.0 (the 1.3.0 pairing stays), so the
  two-shot option does not vanish when 1.4.0 becomes the picker's version. Because 1.4.0 allows more frames, the driven shot of
  such a clip can now be longer than 81 frames; the prompt shot (TI2V 1.3.0) is unchanged. The plan, not the picker, decides what
  is queued, and no two-shot clip longer than 81 frames in its driven shot has been run on a GPU.
- **Driver clips follow the longer cap.** In *Follow a driving video* (and on the phone, `follow_engine` section) the longest clip of Animate-2
  is now 5.0 s (121 frames) instead of 3.4 s, so a driver of 4 s becomes a 93-frame clip by default (it was capped at 81) and the card's
  "at most" line says 5.0 s. Tests that pinned 3.4 s or 81 were updated; the new length is shown with the advisory above 81 frames.
- **A real bug found on the way: preparing a driving clip of 100 frames or more failed.** The Animate-2 driving clip is prepared
  with FFmpeg (`src/video/motion_source_plan.py`), whose frame-stamp expression was one flat sum of `gte(N,i)*k` terms; FFmpeg's
  expression parser fails with "Cannot allocate memory" at 100 or more terms, so no prepared driver of 100 or more output frames
  could be made (at 24 fps, anything over 4.1 s). The sums are now grouped into a balanced tree from 100 terms up
  (`_sum_expression`, depth about log2 n); plans of 99 terms or fewer produce byte-identical text, so every existing prepared-source
  digest is unchanged. Tests: `tests/video/test_lim_long_121_frames.py` (the grouped expression evaluates to the same ticks, and a
  real FFmpeg run accepts the 121-frame chain).

## Offline acceptance (done)

`tests/video/test_lim_long_121_frames.py` and the updated pins:

- the two versions register, are experimental, keep the old graph, and the picker offers Animate 1.4.0 but keeps TI2V 1.3.0;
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

## Rating plan (blind, on the phone; not run)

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
  with its warning; likewise Animate-2 1.4.0 stays experimental. If a case runs out of memory or times out, the figure becomes the cap
  of a new revision, never an edit of 1.5.0 or 1.4.0.

## Not verified

No job was run on a GPU at 121 frames, so VRAM, time, drift, and whether ComfyUI itself accepts these lengths on this card are unproven.
The time figures above are estimates. The Animate-2 driver preparation at 121 frames was exercised with real FFmpeg and the real 4K
drivers (the dry run), but the generated clips were not. Two-shot clips with a driven shot over 81 frames have no GPU or rating evidence.

## Out of scope

A14B, SVI, Fun Control, LTX, Continue and smoothing code, helper LoRAs, lengths above 121 frames, 720p TI2V (the 1.4.0 revision keeps its 81
cap) and the retired Animate-2 prompt mode are not touched. `STATUS.md` and `REVIEW_GATEWAY.md` are not edited by this package.

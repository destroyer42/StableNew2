# MOTION-PILOT: two-engine motion-driven pilot, input selection and plan for owner approval

Status: closed

Status: **run headless 2026-12-05: 10 of 10 jobs completed and rated blind on the phone (Animate-2 preferred overall 5 of 5; section "Run record 2026-12-05" at the end). GPU-1204 (2026-12-04) had not run it: the pilot could only be queued from the StableNew GUI then, so inputs were bound and steps written instead (section "Run record 2026-12-04").** Date: 2026-12-04. Docs-only package: one plan and one offline-validated draft suite
(`docs/runbooks/examples/video_eval_motion_pilot_two_engine.suite.json`). No GPU run, no ComfyUI contact, no copy or change of any owner file (paths below are
references). Executed on Claude Code Sonnet 5.5 (Medium, matrix row: doc change / evaluation planning).

Builds on PR-VID-MOTION-430 (PR #423, merge `d106d8d7`): `docs/runbooks/motion_conditioning_and_engine_evaluation.md`,
`docs/Subsystems/Video/PR-VID-MOTION-430_Conditioning_and_Engine_Evaluation.md`, `docs/runbooks/video_eval_kit.md` section 12.

## 1. Which engines, and why

The 430 docs register exactly two driving-video engines, and every 430 stage template compares exactly these (asserted by
`tests/video/test_pr_vid_motion_430_campaign.py`):

| Arm | Workflow id | Version | Role | Why |
|---|---|---|---|---|
| `animate2` | `wan_animate2_drive_i2v_v1` | 1.2.0 | baseline | Experimental; takes RGB frames directly plus a separate motion prompt; 17-81 frames; all of 410/420 evidence is on it |
| `fun_control` | `wan22_fun_control_5b_canny_i2v_v1` | 1.1.0 | challenger | Experimental trial, **not qualified**; Canny edges of the driver, no motion prompt; 17-49 frames; 1.0.0 stays blocked |

Both are the 430 defaults, so the confirmed pair is Wan-Animate-2 (driving video) against Fun Control 5B Canny 1.1.0. This is a **multi-engine comparison**: the
mechanism, controls, prepared derivative and noise semantics change together, a shared seed value is not equivalent noise, and the report says so. It can show whether a
clip's motion survives each mechanism on real inputs; it cannot attribute a difference to a single cause and qualifies nothing.

Two constraints from the 430 docs shape the inputs:

* **Shared envelope 17-49 frames at 24 FPS.** The pilot uses **33 frames** (the Stage 1 template length). The 81-frame Animate-2 length of the 410 pilots is out.
* **Do not slow, truncate or repeat the end of an action to fit.** I measured the frame-to-frame motion of the candidate drivers (reduced-size luma change, a rough
  proxy, not pose fidelity). The 3.4 s Pexels head-turn driver (85 frames) is still moving at frame 78 and has only 45% of its motion in the first 49 frames, so it does
  not fit the envelope and is excluded. The short rendered-character clips below complete their whole action inside 33 frames (97-100% of motion).

## 2. Candidate real inputs (read-only inventory, 2026-12-04)

Sources: the Motion Library (`library_root` from `%LOCALAPPDATA%\StableNew\motion_library.json` is `C:\Users\rob\Videos\StableNewMotionLibrary`, 47 assets in
`library.json`) and the Output folder `C:\Users\rob\projects\StableNew-main\output` (no junction involved for these paths). Hash prefixes are the first 16 hex
characters of SHA-256. The owner had not rated any of these (`review_status` unreviewed unless stated).

### 2.1 Driving clips (10 candidates)

Rendered-character clips live under `...\StableNewMotionLibrary\conversions\converted\<name>_character_reference_<id>\<name>_character_reference_<id>.mp4`, all 480x832,
24 fps, a grey-background mannequin render of a Mixamo or Rokoko animation, static camera, front view. "Fit" is whether the whole action sits inside 33 frames.

| # | Short name | Asset | Frames / length | SHA-256 | Motion | Start pose (first frame) | Fit in 33 |
|---|---|---|---|---|---|---|---|
| D1 | Walking | `Walking_character_reference_b6e43346b708` | 33 / 1.38 s | `f9411367c1729575` | walk toward camera, one cycle | standing, front, arms down | yes (100%) |
| D2 | Touch chest (Thankful) | `Touch_chest_-Thankful_character_reference_bff99d9107c7` | 37 / 1.54 s | `46e3be82a1d143e3` | hand to chest, settle | standing, front, arms down | yes if windowed 0-33 (97%) |
| D3 | Left Turn | `Left_Turn_character_reference_be3c7d6cf1fd` | 25 / 1.04 s | `0a0d55d2cb17cdba` | body turn left in place | standing, front | yes; last 8 frames held (disclosed) |
| D4 | Strut Walking | `Strut_Walking_character_reference_b6e4c20ad841` | 33 / 1.38 s | `37f3fdd13dc05a04` | stylised walk | standing, front | yes (100%) |
| D5 | Female Walk | `Female_Walk_character_reference_eda73eb610a4` | 29 / 1.21 s | `e74cfe62fd876e56` | walk | standing, front | yes; 4 held |
| D6 | Long Standard Walk | `Long_Standard_Walk_character_reference_d144f8ea0382` | 57 / 2.38 s | `901b9ba41daf1077` | walk | standing, front | no (86% in 49 frames) |
| D7 | Talking | `Talking_character_reference_aa475c29109f` | 81 / 3.38 s | `ffc0f0f777fe0eba` | talk with gestures | standing, front | no (58% in 49) |
| D8 | Pilot Wave (HUMANIK) | `Pilot_Wave_HUMANIK_769_character_reference_da0d2ff201c0` | 81 / 3.38 s | `54bc12f7afbfc450` | wave | **T-pose** | no; T-pose start does not match any source (Stage C lesson) |
| D9 | Head turn front-to-profile | managed `2d514881b13ba3c842b6413620d564eee7d96c2796089f029fbccc6315371d19.mp4` (derived from Pexels 6594703) | 85 @ 25 fps, 3840x2160, 3.4 s | `2d514881b13ba3c8` | head turn into profile | facing camera, slightly turned | no (45% in 49); used in 410 Stage C |
| D10 | Wave right hand, window 1 | managed `580b95dd97406c0af7d10eefa0f718f1f01735a3f24240e7d983cc476fe43689.mp4` (Pexels 6248328) | 81 @ 25 fps, 3840x2160, 3.24 s | `580b95dd97406c0a` | seated woman waving, chest-up | seated, hands near chest | no: 81 frames, seated, 4K landscape |

Not offered, by content: two of the owner's reviewed generated clips (`woman_head_side`, `Head_side_going_right`, both "good for motion") were screened and are
explicit, so they are excluded from the pilot and are not described here. The Mixamo walk-cycle, clap and pointing renders also start in a T-pose and are not offered.
The two real-footage stock clips of walking and running (`Man walking toward camera`, `Man on treadmill`) are men filmed in 4K at 25/24 fps and 81-frame windows, outside the
envelope, so they stay candidates for an Animate-2-only follow-up.

### 2.2 Source pictures (3 vetted, owner to nominate more)

All under `C:\Users\rob\projects\StableNew-main\output\eval_plans\video\`. These are the three sources already used in the 410/420 pilots, so earlier evidence applies.

| # | Short name | Path | Size | SHA-256 | Subject and framing |
|---|---|---|---|---|---|
| P1 | source_fullbody | `vid420_stage\images\source_fullbody.png` | 480x832 | `362c86cc83876e34` | one woman, dark athletic top and leggings, white trainers; standing front, full body, arms down; plain pale studio background with some generation artefacts |
| P2 | subject_a | `vid410_stage_c\images\subject_a.png` | 576x1024 | `924e8e5d1d2d418f` | one woman in polished plate armour over a dark tunic, stone archway; front, chest-up, hands out of frame |
| P3 | subject_b | `vid410_stage_c\images\subject_b.png` | 576x1024 | `956df11c4901fd8d` | one woman in plate armour over a blue tunic, pillared hall; front, chest-up (forearm guards visible at the bottom edge) |

**Gap, stated plainly:** only three clothed pictures could be vetted. The remaining Output folders (`Pipeline` about 41,900 images, `Best Examples`, `Reprocess`,
`Second Best`) are dominated by explicit model-comparison output; I opened a few for screening and did not enumerate them. The `zavychroma` pictures used by the 382/LTX suites are
among the explicit ones and are excluded. For 4-6 candidates the owner should nominate **one to three more clothed, front-facing, full-body 480x832-ish pictures**; none are
needed for the recommended pilot below.

### 2.3 Recommended set

Match framing as well as start pose: a full-body mannequin driver on a chest-up portrait asks the engine to invent legs, and Align Motion (the usual fix) exists only for
Animate-2, so it cannot be used without breaking the comparison. Therefore:

| Case | Driver | Picture | Reason |
|---|---|---|---|
| `walk_fullbody` | D1 Walking | P1 | Locomotion; driver and picture are both 480x832 full-body front, start pose matches |
| `touch_chest_fullbody` | D2 Touch chest | P1 | Upper-body gesture on a full-body subject, window 0-33 |
| `left_turn_fullbody` | D3 Left Turn | P1 | Rotation in place; 8 held frames disclosed |
| `touch_chest_portrait_a` | D2 Touch chest | P2 | The only gesture whose hands/chest are in a chest-up frame; checks framing mismatch |
| `touch_chest_portrait_b` | D2 Touch chest | P3 | Second subject for the same driver (cross-subject) |

That is 3 drivers and 3 pictures, 5 cases (not a full 3x2 grid: walking and turning on chest-up portraits are deliberately left out). If the owner nominates a second
full-body picture, D1-D3 x P1 and the new picture is the 3x2 grid (6 cases, 12 jobs) and P2/P3 become optional.

## 3. The job matrix

| Item | Value |
|---|---|
| Suite | `docs/runbooks/examples/video_eval_motion_pilot_two_engine.suite.json` (draft, `stablenew.video-eval-suite.v2`, suite id `motion-pilot-two-engine`) |
| Cells | 5 cases x 2 arms (`animate2`, `fun_control`) = **10 jobs** (limit `MAX_EVAL_JOBS` not approached) |
| Frames / rate | 33 at 24 FPS (inside the 17-49 envelope), both arms |
| Seed | one shared seed, 430, in both arms (same value, not equivalent noise) |
| Alignment | **off in both arms and not a variable**: Align Motion is Animate-2 only, so aligned vs unaligned would be a second, one-engine experiment (410/420 follow-up) |
| Declared differences (disclosed in the report) | mechanism, motion prompt sent to Animate-2 only (Fun Control declares none, so the action text in the main prompt is what it has), prepared derivative, noise semantics, preparation contract per arm |
| Preparation | `workflow_prepared`, `workflow_rate`; the 37-frame D2 clip is windowed 0-33, the 25-frame D3 clip is held for 8 frames |

**Validation (offline).** The draft loads through `load_eval_suite` (10 jobs, motion, v2) and `validate_draft(EvalSuiteDraft.open(...), EvalWorkflowCatalog())` returns no errors, using
tiny placeholder media with the suite's relative paths (the same method as `test_pr_vid_motion_430_campaign.py`). The file's SHA-256 as committed is
`0ff1a2a96379ee639eb6b88c78f8598488e93de6ce8ac27a368a4ff88ea2c7cf`. That digest is **only the placeholder template**: binding the real files (paths or Motion Library binding)
and saving in the eval editor produces the suite whose digest the owner must authorize. The 430 tooling computes no plan digest for these suites (the plan digest belongs to
`tools.qualification.fun354 propose`, which is a separate Fun Control qualification and is not part of this pilot), so the suite SHA-256 plus every bound image and driver
SHA-256 above is the identity to approve.

**Time estimate (recorded figures only).**

| Arm | Basis | Per job | Jobs | Total |
|---|---|---|---|---|
| Animate-2 | 410 Stage A/B at 49 frames: 229-311 s; Stage C at 81 frames: about 7 min; 184R: about 164 s for 41 frames including cold load. 33 frames is unmeasured; budget the 49-frame upper bound | 5 min | 5 | about 25 min |
| Fun Control | 354 run 3 (RTX 4070 Ti 12 GB, 480x832): 22-26 s at 17 frames, 54-60 s at 49 frames, via the harness. App path, cold starts and 33 frames unmeasured; budget | 1.5 min | 5 | about 8 min |

Every job is a cold start (the owned runtime is released after each job). Expect about 35 minutes of generation; request a **60-minute window** to cover staging, the
runtime guard check and two or three slow jobs. These are planning figures, not a benchmark; compare no timings across lengths or hardware states.

**Resource recording.** A run manifest does not hold time or headroom, so the delegate records per job from job History and the harness telemetry: wall time, cold or warm, peak VRAM
(whole GPU), minimum available RAM, peak GPU temperature, PCIe width and generation (see the recorded x8 riser incident; it must read x16 before and after). Known limits: 10,000 MiB
VRAM and 16 GB RAM readiness floors, Animate-2 needs managed Comfy with `--disable-pinned-memory`. Recorded peaks on this host: 11.3-11.8 GB of 12.28 GB VRAM, RAM minimum 13.2-15.3 GB. Stop
conditions (from 410/430, unchanged): device loss, resource refusal, two consecutive failures, VRAM above 12,100 MiB, any changed or incomparable finding, content that must not be shown, or the
time window.

## 4. Rating protocol

* Pre-flight (no GPU): bind the files, open **Preview Conditioning...** per driver for both engines and record the advisories; confirm the driver and window, the held frames of D3 and the
  window of D2, and that the edges are not dense or faint (Fun Control). Build the report preview; nothing is queued.
* After the run, **Build report** and rate in `ratings.csv` with the existing motion rubric (`stablenew.video-eval-motion-rubric.v1`): `requested_action`, `subject_attachment`,
  `motion_fidelity_1_to_5` (against the effective driving reference), `start_end_pose`, `driver_contamination`, `failure_categories`, plus the identity fields; blank means not assessed, never zero.
  `action_direction` and `action_completion` apply to the turn and walk; `root_displacement` applies to D1/D3 only (`not_applicable` otherwise).
* **Blinding.** The report and **Review Motion...** show arm labels, and the 430 tooling has no blind-ordering mode (the 382 blind pairwise sheet is a different tool). The
  proposal is that the owner rates an A/B sheet whose left-right order and arm names are shuffled by the delegate (a mapping file kept outside the report and revealed after rating), and then
  copies the ratings into `ratings.csv` per case. If the owner prefers the stock review, ratings are unblinded and the report records that.
* Fixed rubric reading: a failed generation stays in every denominator; an unrated clip is not a failed transfer; critical identity breaks are separate from visual quality; a faster engine
  is not a better motion-transfer engine. Armour pictures (P2/P3) and the full-body picture (P1) are judged separately because framing differs.
* The result may point at a promising engine for a given representation and framing; it creates no recipe, changes no default and promotes nothing (Fun Control stays unqualified).

## 5. What the owner must approve

1. **Input set**: drivers D1, D2, D3 and pictures P1, P2, P3 by the paths and SHA-256 prefixes in section 2 (or substitute; or nominate extra full-body pictures to make the 3x2 grid).
   Note the D3 held-frames disclosure and the D2 window.
2. **Matrix**: 5 cases x 2 engines = 10 jobs at 33 frames, one seed (430), alignment off and not varied, workflow versions Animate-2 1.2.0 and Fun Control 1.1.0 (trial, per-job opt-in).
3. **Time window**: about 60 minutes with StableNew (and its Forge) closed, because the run harness refuses while a Forge it did not start is live; the delegate who launches it.
4. **Identity to authorize**: the bound suite's SHA-256 and each input hash (this plan gives the placeholder suite digest; the 430 tooling computes no plan digest here), the stop conditions in
   section 3 and the budget.
5. **Rating**: blind A/B sheet or stock unblinded review; who rates and when.

Nothing here queues a job, starts a runtime or qualifies a workflow. Any physical run needs the owner's separate authorization of this exact plan.


## Run record 2026-12-04 (GPU-1204): not run, staged

The motion pilot was **not run**. It can only be queued from the StableNew GUI (Video Workflow, Evaluate, **Queue...**,
`VideoEvalController` to one `JobService.submit_njrs` call); no headless runner exists (no module under `tools/` builds an eval
run, and the 410/420/430 pilots were queued through the app). The delegate was told not to open the app. Nothing was queued and
no GPU was used for this package.

Staged for the owner (outside the repository, `C:\Users\rob\qual\mpilot\`):

* `bound\` holds the suite with the real inputs next to it at the suite's relative paths: `images\source_fullbody.png`,
  `images\subject_a.png`, `images\subject_b.png`, `motion\Walking_...b6e43346b708.mp4`, `motion\Touch_chest_-Thankful_...bff99d9107c7.mp4`,
  `motion\Left_Turn_...be3c7d6cf1fd.mp4` (byte copies; SHA-256 of each source and copy in `input_record.json`, equal and matching the
  prefixes in section 2). The three pictures were viewed and are clothed (athletic wear, two women in plate armour).
* The bound suite loads through `load_eval_suite` (5 cases) and `validate_draft` returns no errors with the real files present. Its SHA-256
  as copied on this PC is `042ffa3f53a5ab2558f9993be4b9456902eac89cc30665b0970e689ce1d83ba5` (line endings differ from the committed template
  digest in section 3; the GUI saves its own bytes, so authorize the digest of what the editor saves).

Exact steps for the owner or a session that may open the app (about 60 minutes, StableNew's Forge closed):

1. Copy `bound\motion_pilot_two_engine.suite.json`, `bound\images\` and `bound\motion\` into `<Output>\eval_plans\video\` (suite beside the two folders).
2. Open StableNew, Video Workflow, Evaluate, select the plan `motion-pilot-two-engine`. Open **Preview Conditioning...** for each driver and
   both engines; record the advisories, the D2 window 0-33 and the D3 eight held frames, and that the Fun Control edges are not dense or faint.
3. Check the PCIe link reads x16 Gen4 (`nvidia-smi --query-gpu=pcie.link.gen.current,pcie.link.width.current --format=csv`), start no other GPU job.
4. **Queue...**, read the confirmation (10 jobs: Animate-2 1.2.0 and Fun Control 1.1.0 trial opt-in, 33 frames, seed 430, alignment off), confirm.
5. Stop on device loss, a resource refusal, two consecutive failures, VRAM above about 12,100 MiB, a changed or incomparable finding, or the time window.
   Record per job from History and the harness telemetry: wall time, cold or warm, peak VRAM, minimum available RAM, peak GPU temperature, PCIe width and generation.
6. **Build report**. For the blind sheet: take each case's two clips from the report folder, make a copy of each named `item-NN-left.mp4` and
   `item-NN-right.mp4` with the arm chosen by a coin flip per case, write the mapping (case, arm on the left) to
   `C:\Users\rob\qual\mpilot\_key\mapping.json` (never in the report folder), and rate from the copies. Rate with the rubric in section 4 into
   `ratings.csv`, then reveal the mapping to fill the arm column.

### Headless run (EVAL-HEADLESS)

A headless runner now exists, so an agent can run the pilot without the GUI: `tools/acceptance/eval_suite_acceptance.py`. It loads the bound
suite with `load_eval_suite`, checks it with `validate_draft`, builds and admits the jobs through the same controller calls as **Queue...**
(`VideoWorkflowController.preview_eval_run`, then `submit_eval_run`: one `JobService.submit_njrs`), runs them on the PR-VID-190 harness's
scratch queue and managed ComfyUI, and then calls `build_eval_report`, the function behind **Build report**. Steps 1 and 2 above (copying the
suite into the plan folder, previewing conditioning) are not needed for the run itself; step 2's conditioning review is still the owner's.

```
python -m tools.acceptance.eval_suite_acceptance --suite C:\Users\rob\qual\mpilot\bound\motion_pilot_two_engine.suite.json --dry-run --reports-dir C:\Users\rob\qual\mpilot\headless_dry
python -m tools.acceptance.eval_suite_acceptance --suite C:\Users\rob\qual\mpilot\bound\motion_pilot_two_engine.suite.json --reports-dir C:\Users\rob\qual\mpilot\headless_run --vram-ceiling-mib 12100 --max-minutes 90
```

`--dry-run` prints the confirmation the GUI shows (10 jobs, Animate-2 1.2.0 and Fun Control 1.1.0 trial opt-in, 33 frames, seed 430, alignment off)
and the per-job plan, with no GPU. The real run refuses to start while the StableNew app is running or a ComfyUI or Forge it did not launch is
live. It stops on device loss, a resource refusal, two consecutive failed jobs, a job past `--job-timeout-minutes`, the `--max-minutes` window,
or VRAM above `--vram-ceiling-mib` (opt-in; section 5's about 12,100 MiB; the owner rule in `TESTING_AND_CI.md` section 11d otherwise records
VRAM and never stops on it). The evidence folder holds `acceptance.json`, `telemetry_table.csv` and `.txt` (per job: wall time, cold or warm,
peak VRAM, minimum available RAM, peak GPU temperature, PCIe width and generation), the sampler's `telemetry_<job>.csv`, and the run folder
`workspace\output\video_eval\<run_id>\` with `run.json` and the built report. Step 3 (PCIe x16 Gen4) and step 6 (the blind sheet and ratings)
stay manual; the table's PCIe columns are the width and generation seen while each job ran.

## Run record 2026-12-05: run headless, rated blind on the phone

**Run.** Headless with `tools/acceptance/eval_suite_acceptance.py` (no VRAM ceiling, per `TESTING_AND_CI.md` section 11d): 10 of 10 jobs
completed. Animate-2 1.2.0 took 140 to 160 s per clip and Fun Control 5B Canny 1.1.0 took 75 to 99 s; peak VRAM 11.2 to 11.7 GB for both;
PCIe x16 Gen4 throughout; free RAM never below 21 GB; peak GPU temperature 83.3 °C. All clips are 480x832, 24 fps, 33 frames, so size, rate and
length gave no hint of the engine. Run folder: `workspace\output\video_eval\20261205_040040_motion-pilot-two-engine_fe01aee7\` under the
evidence root `C:\Users\rob\qual\mpilot\headless_run`.

**Rating (blind).** The owner rated on the phone as review-gateway sitting `motion-pilot-01` (kind `pairs`): each clip showed the driving clip
and the result side by side, the source picture as reference, A and B assigned by a coin flip per case, the mapping kept outside the sitting
and revealed after rating. Five A/B/Same questions per pair, replacing the 1-5 rubric in section 4 (so `ratings.csv` in the report stays unrated):

| Question | Animate-2 better | Fun Control better | Same |
|---|---|---|---|
| Follows the driver | 1 | 0 | 4 |
| Action completed | 2 | 0 | 3 |
| No driver bleed | 4 | 0 | 1 |
| Same person | 1 | 0 | 4 |
| **Overall** | **5** | **0** | **0** |

Per case, Animate-2 was preferred overall on all five (walk, touch chest and left turn full-body; touch chest on both armour portraits). The
clearest gap is driver bleed: Fun Control's results showed more of the driving clip leaking into the picture on four of five pairs. Following the
driver and keeping the person were mostly the same.

**Reading.** Five pairs from one seed is a pilot, not a qualification. It points at Animate-2 as the stronger motion-transfer engine for these
framings, at about 1.7 times Fun Control's time per clip. Per section 4 it creates no recipe, changes no default and promotes nothing; Fun
Control stays unqualified. A Learning `blind_sitting_outcome` row was recorded for the sitting (`record-outcome motion-pilot-01`).

# Video eval kit

Status: living runbook (PR-VID-EVAL-320). The roadmap context is `docs/audits/2026-10-20_video_experience_roadmap.md`
(Phase C, decision D3: one or two standing authorizations per eval-kit batch, with a budget of a few generations).

The eval kit answers one question the same way every time: **is this arm better than the baseline on the same
images, prompts and seed?** It replaces one-off qualification packages. A candidate model, sampler change or
graph revision gets one eval run, a contact sheet and the owner's rating.

## 1. What a run is

* A **suite** (`stablenew.video-eval-suite.v1`, a JSON file in `<Output>/eval_plans/video/`) lists **cases**
  (one source image plus a prompt) and **arms** (one way to make a clip: a native SVD configuration or a Video
  Workflow form). It also fixes one seed and names the baseline arm.
* **Queue…** for the selected **Plan** (Video Workflow → Evaluate) builds one job per case per arm with the
  production builders (`SVDController.build_admitted_njr`, `VideoWorkflowNjrBuilder`), shows the plan, and after
  you confirm admits every job in **one** `JobService.submit_njrs` call. All or nothing: if any case cannot be
  built under any arm, nothing is queued and every reason is listed.
* The jobs are ordinary jobs. They run, cancel, retry, replay and appear in History like any other. Eval
  membership is only in `<output>/video_eval/<run_id>/run.json` (`stablenew.video-eval-run.v1`), written at
  admission and removed if admission fails.
* At most 64 jobs per run.
* A case may bind a **driving-motion reference** (section 9): a `stablenew.video-eval-suite.v2` suite whose cases say which
  movement the intended subject should perform and which clip drives it.
* A case can instead be a **sequence** of 2-12 segments (section 2.1). It runs as one multi-segment job per arm and is
  rated as one clip: the assembled sequence.

## 2. Authoring a suite

In **Video Workflow → Evaluate**, choose **Create / Edit Suite…**. The editor opens the selected plan.
Use **New**, **Three-engine template**, or **Open JSON / template…** to start from a different suite.

1. Under **Suite**, set the ID, description and shared seed. Choose the baseline from the arm IDs.
2. Under **Cases**, select each case and use **Bind Image…** to choose its own local image. Edit the
   prompts and tags, add or remove cases, or use ordered segments for sequence prompts and lengths.
3. Under **Arms**, add, remove or duplicate candidates. Choose a workflow by exact ID and version, or
   select Native SVD. Edit the controls shown for the chosen backend. Changing the workflow requires a
   fresh opt-in if the selected revision is experimental.
4. Use **Validate** to check sources, IDs, control and sequence compatibility, and the 64-job limit.
   To accept changed image bytes, bind that image again explicitly.
5. **Save as New Version** writes a separate file in the configured Evaluation Plans video folder with
   pinned image hashes. **Save & Preview…** then shows each compiled case × arm job with its engine,
   seed, frame count and ID. Review any refusals, then choose **Queue All Jobs** or **Cancel**.

Saved plans use the same v1 JSON format. Below is an example for tools that read or produce it.

```json
{
  "schema": "stablenew.video-eval-suite.v1",
  "suite_id": "core-v1",
  "description": "Eight sources that exercise faces, bodies, scenes and camera motion.",
  "seed": 1234,
  "baseline_arm": "svd_recommended",
  "cases": [
    {"case_id": "portrait_turn", "image": "images/portrait.png", "prompt": "she slowly turns her head toward the camera and smiles", "tags": ["face"]},
    {"case_id": "knight_walk", "image": "images/knight.png", "prompt": "the knight walks forward through the snow", "tags": ["body", "locomotion"]},
    {"case_id": "harbor_pan", "image": "images/harbor.png", "prompt": "the camera pans slowly right across the harbor at dusk", "tags": ["scene", "camera"]}
  ],
  "arms": [
    {"arm_id": "svd_recommended", "label": "SVD XT recommended", "backend": "svd_native", "svd": {}},
    {"arm_id": "svd_more_motion", "label": "SVD XT bucket 160", "backend": "svd_native",
     "svd": {"inference": {"motion_bucket_id": 160, "noise_aug_strength": 0.04}}},
    {"arm_id": "wan_ti2v", "label": "Wan2.2 TI2V-5B", "backend": "video_workflow",
     "form": {"workflow_id": "wan22_ti2v_5b_i2v_v1", "workflow_version": "1.2.0", "frame_count": 81}}
  ]
}
```

Rules the loader enforces (`src/video/video_eval_suite.py`):

* Ids are 1-48 lowercase letters, digits, `_` or `-`, unique within the suite.
* `image` is relative to the suite file (or absolute). Add `image_sha256` to pin the exact bytes; a pinned image
  that changed is refused. Unpinned images are still hashed at load and re-checked at admission.
* `svd` is merged over the SVD tab's default configuration (`SVDController.build_default_config`). Without a
  `preprocess.target_width` the target follows each source's aspect, like the tab's Match Source Aspect.
* `form` is merged over the Video Workflow tab's default form. The prompt, negative prompt and seed come from the
  case and the suite, so an arm may not set them. Wan2.2 TI2V-5B 1.2.0 and 1.3.0, the 720p workflow and I2V-A14B 1.0.0 are approved and need no opt-in. A workflow
  that is still experimental (Wan-Animate-2, TI2V-5B 1.0.0 and 1.1.0, the I2V-A14B speed arms 1.1.0-1.3.0) needs `"experimental_opt_in": true` in the arm:
  the suite file is the per-job opt-in, and the queue confirmation names every arm that sets it.
* Admission refuses anything the normal submission would refuse (frame count, missing opt-in, an SVD preflight
  block such as a missing local model).

### 2.1 Sequence cases (VID-A14B-SVI-375)

A case with `segments` instead of `prompt` is a multi-segment sequence:

```json
{"case_id": "walk_then_stop", "image": "images/fullbody.png",
 "segments": [
   {"prompt": "the person walks slowly toward the camera"},
   {"prompt": "the person keeps walking, then slows down"},
   {"prompt": "the person stops and looks into the camera", "frame_count": 49}
 ]}
```

* 2-12 segments, each with its own `prompt` and an optional `frame_count` (otherwise the arm's `frame_count`). A
  sequence case may not also set a case-level `prompt`; `negative_prompt` applies to every segment.
* Each arm builds **one** job through the sequence admission path (`build_sequence_job`, PR-VID-SEQ-330): segment 0
  starts from the case image, each later segment carries the previous segment's exact last frame, and the segments are
  assembled inside the job. Admission refuses what a sequence cannot run (a workflow without a frame-count policy, RIFE
  smoothing, operator controls, an experimental workflow without the arm's opt-in).
* Seeds are fixed: segment *i* uses the suite seed **+ i** under every arm. The manifest records each job's
  `segment_seeds` and its total frame count.
* Sequence cases need Video Workflow arms; a suite that mixes them with a `svd_native` arm is refused.
* One job is one clip in the report: the job's primary video is the assembled sequence, so a row in `ratings.csv` rates
  the whole sequence. Judge seams as well as identity; `segment_seam` is a failure category for a visible jump where
  one segment hands over to the next. The numbers still measure only the first 120 frames of the preview (the page
  says so), which for three 81-frame segments is the first segment and part of the second.
* Pair verification checks the whole sequence: the stored plan must have the case's segment count, every segment's
  prompt and every segment's seed, otherwise the pair is incomparable.

A good suite covers what has failed before: a face that must stay the same person, a body that must move
(locomotion has been the weak point), a wide scene with camera motion, a close-up with fine detail, and a busy
background. Eight cases by three arms is 24 jobs, an evening of local generation.

## 3. Reading the results

When the jobs finish, select the run in the **Run** dropdown and choose **Build report**. The report is written next to
`run.json` and opens in the browser:

| File | Content |
|---|---|
| `index.html` | Cases as rows, arms as columns. Each case shows its hash-verified source image; every clip loops beside its numbers, flags, your ratings and its difference from the baseline. A summary and a readiness banner sit above the grid. Prompts, notes and the source image are hidden in SFW mode; the clips themselves are not content-screened. |
| `metrics.json` | `stablenew.video-eval-report.v1`: each cell's state, measurements, flags, clip digest, the per-arm means and an `identity_assessment` block (cell states, comparisons, per-arm summaries, readiness, source checks). It never contains your notes. |
| `ratings.csv` | One row per clip for your review (section 4). Rebuilding keeps every row, value and unknown column already there. |

Rebuild the report at any time; unfinished jobs show as queued or running.

The numbers (`src/video/video_eval_metrics.py`) are measured on the bounded review preview (the first 120 frames,
at most 256 px) and are identical on every machine:

| Metric | Meaning |
|---|---|
| `motion` | Mean absolute luma change between consecutive frames (% of full scale). Near 0 is a frozen clip. |
| `jitter_ratio` | Second temporal difference over twice the first: about 0 for steady motion, 1 for frame-to-frame alternation. |
| `brightness_flicker` | Second difference of whole-frame brightness (% of full scale). |
| `color_drift` | RGB distance between the mean colour of the first and last frames (0-255). |
| `sharpness_retention` | Detail at the end divided by detail at the start; below 1 means detail was lost. |

Flags compare each arm with the baseline on the same case: less than half its motion, jitter ratio more than 0.15
higher, more than twice its brightness flicker, colour drift more than 10 higher, sharpness retention more than
0.15 lower. **Flags mark a clip worth a look; they do not rank arms.** High motion does not mean the requested
action happened. The owner's rating is the decision (roadmap section 5: the owner's eye is the gate, metrics are
guardrails).

## 4. Reviewing identity and continuity (PR-VID-QUALITY-351)

Open `index.html`, watch each clip beside its case's source image (and the original clip file for fine detail: the
page's numbers use a downscaled preview of the first 120 frames), then fill in that clip's row in `ratings.csv` and
rebuild. Blank means *not assessed*, never zero or pass.

| Column | Values |
|---|---|
| `rating_1_to_5` | Overall quality (optional). |
| `requested_action` | `achieved`, `partially_achieved`, `not_achieved`, `cannot_assess`. Independent of identity. |
| `source_fidelity_1_to_5` | Does the generated subject still resemble the original image? **Required.** |
| `subject_stability_1_to_5` | Does that same subject stay recognizable through the whole clip? **Required.** |
| `temporal_continuity_1_to_5` | Smooth and coherent over time, not flickering, freezing or morphing. |
| `anatomy_integrity_1_to_5` | Faces, clothing, proportions and important objects stable and plausible. |
| `scene_stability_1_to_5` | Background coherent. |
| `critical_identity_break` | `yes`, `no`, `cannot_assess`. **Required** as yes or no for a complete review. |
| `failure_categories` | Any of `face_or_identity_drift`, `clothing_or_appearance_change`, `body_proportion_change`, `important_object_change`, `subject_disappearance`, `scene_background_drift`, `temporal_flicker`, `motion_freeze`, `segment_seam` (sequence cases), `other`, separated by `;`. |
| `first_failure_seconds` | Optional time you actually saw the first failure in the original clip. |
| `notes` | Free text. |
| `artifact_sha256` | Filled in by the report; see below. |

Scores: **5** stable and convincing, no meaningful defect; **4** minor imperfection, identity preserved; **3**
noticeable issue but still interpretable; **2** major inconsistency that materially reduces usefulness; **1** severe
failure, no longer trustworthy. A critical break is a different face, a central object turning into another object
without the requested action causing it, substantially changed identifying features, or the subject disappearing or
being replaced. An intended rotation, expression change, occlusion or camera move is not a break just because pixels
differ. A frozen but stable clip is `requested_action = not_achieved`, not a success; a lively clip of a different
subject has a critical break.

**Evidence identity.** The report writes `artifact_sha256` (the digest of the clip bytes) into each row that has no
judgment yet. A judgment is only counted while that digest equals the clip's current digest.

* If the clip file is replaced, the row becomes **STALE_ARTIFACT**: your numbers stay in the file, but they are not
  counted. To review the new clip, watch it, then type `rebind` in `artifact_sha256` and rebuild.
* Rows rated before this column existed are **legacy / artifact identity unverified**: kept, shown for reference, not counted. Re-review
  path: watch the current clip, confirm or change the values, type `rebind` in `artifact_sha256`, rebuild.
* The report never rewrites an existing digest by itself.

**Source image.** The recorded source path is hashed and compared with the manifest's `image_sha256`. A missing file is
**UNAVAILABLE**; a changed file is **INCOMPARABLE** and is not shown. No other file is ever substituted.

**Per-cell state:** UNREVIEWED, PARTIAL (something required is missing or invalid), REVIEWED, IDENTITY_CONCERN (you
answered `yes`), LEGACY_UNVERIFIED, STALE_ARTIFACT, UNAVAILABLE (no playable clip or source), INCOMPARABLE.

**Baseline comparison.** For each case and candidate arm the report compares only counted, complete reviews, and only when the
pair is a **verified controlled pair**: the stored NJRs of both jobs agree with the manifest on job id, backend, seed, source
image and (for Video Workflow arms) prompt. If the snapshots are missing or lack a fact the pair is **not fully verified** and
yields no comparison; a contradiction (another seed, source, prompt, backend or job) makes it **incomparable**. Differences are
points on the 1-5 anchors, shown per dimension, with requested action, critical break and numeric flags alongside. A candidate
two or more points below the baseline on source fidelity or subject stability, or a new critical break, is a *material*
regression.

**Readiness** (per candidate arm, then overall; a review aid, never approval, ranking or promotion):

* `IDENTITY CONCERNS`: a counted critical identity break, or a material regression.
* `INSUFFICIENT EVIDENCE`: not every case has a verified, fully reviewed comparison.
* `READY FOR OWNER REVIEW`: every case does, and no critical break is recorded. The decision is still yours.

**Safety of the file.** If `ratings.csv` is malformed (bad CSV or UTF-8, duplicate rows, a row longer than the header,
over 5 MiB), the build stops with an error and writes nothing; fix or move the file. The first rebuild of an older layout
copies it to `ratings.csv.legacy-<time>.bak`. If the file changes while a report is being built, nothing is overwritten.
Rows for jobs no longer in the run, and any columns this version does not know, are kept.

**Later physical qualification.** Whether identity actually improved with a workflow or setting is answered only by a separate,
owner-reviewed physical run (named workflow versions, cases and sources, baseline and candidate settings, number of generations,
expected VRAM/RAM, runtime state, device monitoring, stop conditions for device loss, and what result would justify a change).
This tooling makes no generation and starts no runtime.

### Review in the paired Operator Site

The Site connection starts only when you open it: click **Operator Site** in the header, or **Review on Operator Site**
in the Video Workflow. It then shares the configured Output folder and visible PromptPacks with the paired private Site
until StableNew closes, and the dialog shows the selected folder.
Use **Change output folder…** to grant a different folder, **Stop sharing output** to revoke that grant, or
**Disconnect** to revoke pairing for this app session. You can close the pairing dialog and keep StableNew running.

On the PC, start StableNew with its normal launcher and click **Operator Site**; this also registers the Windows
Operator link for your account. Then select **Connect StableNew** on the private Site. Accept the browser prompt to open
StableNew and allow local network access if prompted. With the Site connection open, the link pairs automatically. If
StableNew is stopped, the link starts it with the normal launcher, but you still click **Operator Site** before the Site
can connect; select **Connect StableNew** again if the first attempt has timed out. Use **Pair manually** if your browser
blocks the link.
Active use or video playback in the Windows Site tab renews its pairing. The library retries brief connection
interruptions while that pairing is valid. After a StableNew restart, click **Operator Site** again. Then,
or after an expired pairing, choose **Reconnect StableNew** and approve the Windows link if prompted.

For a paired phone, use **Compare evaluation pairs** to review a case with synchronized A/B playback and reveal
the workflows after saving both judgments. **Refresh report on Windows** uses the same builder described in
section 3. See the [Operator Site guide](stablenew_operator_site.md) for phone enrollment, video Preview and
queue receipts. When using **Connect via PC browser tab**, keep the connected Site tab open on Windows.

Open **Video Review** on the Site. It selects the newest usable report and opens the first clip that still needs
review. The run dropdown opens earlier reports. **Save & next** writes the judgment into the run’s existing
\`ratings.csv\` after verifying both the clip and the source. Rebuild the report in StableNew to refresh its readiness
and comparison metrics. If the CSV changed or is open in an editor, the Site keeps the current draft visible until
the operator resolves the conflict. Without pairing, use **Open StableNew output folder** or import
\`run.json\`, \`metrics.json\` and \`ratings.csv\` together. Download and apply the CSV explicitly in file-import mode.

For controlled-motion runs, open an individual clip to rate subject attachment, motion fidelity, timing, direction,
completion, locomotion, start and end pose, and driver contamination. The dropdowns use the accepted values from
the motion rubric. **Driving reference** opens the recorded effective driver when the output grant includes it,
or accepts a local file whose checksum matches. The clip stays partial until it has the required identity and motion
judgments. If the driving context changes, a fresh motion review keeps the existing identity judgments when the clip
is unchanged. Connected saves require a Windows build with motion-rating support.

**Output Library** uses the same grant. Switch between images and videos, or search by filename, metadata tag,
recorded positive prompt, or seed. Select two images to compare them, or save the selection as an album. Album
references and image scores are stored under \`<Output>/.stablenew-library\`. Image scores are gallery observations.
Opening, editing, or rating an album leaves the original media intact. Moved or replaced files show as unavailable
until the operator updates the album.

The library shows files progressively while it indexes metadata. Images from **Pipeline** appear first. Videos
from **movie_clips** and **SVD** appear first in the Videos view. Use **Source folder** to select Pipeline, Learning,
Reprocess, movie_clips, SVD, video_eval, or other Output folders. Nested folders are included. **Video Review** uses
the reports in video_eval for clip evaluation and CSV ratings.

Full scans are bounded to 500,000 media files and 1,000,000 entries. Prompt, tag, and seed indexing has a
separate 128 MiB metadata budget. A visible limit or scan error preserves available results. **Refresh Output**
restarts a completed or failed scan. Filename browsing and image previews are available while metadata is indexed.
The paired Site resumes scan refreshes when the operator returns to the library. Original media stays in Output.

Image previews support PNG, JPEG and WebP up to 32 MiB. Browser-compatible MP4 and WebM video can use the paired
playback path up to 512 MiB, with hosted responses delivered in ranges. Other recognized video formats remain
visible in the library for local playback. The Site reports when the host is unavailable, the media changed, or a
preview exceeds its limit.

## 5. Deciding

* An arm is promotion-worthy when its ratings beat the baseline on the cases that matter and it carries no flag
  the owner considers a regression. Record the run id, the arms and the decision in the promoting PR.
* For a one-control question on one image (for example reference strength), use the Video Workflow one-variable
  experiment and its Review Experiment window instead (PR-VID-QUALITY-211).

## 6. Three-engine example suite (VID-CLIP-370)

`docs/runbooks/examples/video_eval_three_engines.suite.json` is a ready-to-edit suite that compares three engines on
identical cases (same images, prompts, seed and a frame count of 81). Its image names are synthetic placeholders: copy the
file into `<Output>/eval_plans/video/` and change `image` to an absolute path or a path relative to the suite
(and, ideally, pin `image_sha256`) before queueing. See [Evaluation Plans](eval_plans.md) for the folder override and
importing existing suites.

| Arm | Workflow | Governance | What it tests |
|---|---|---|---|
| `ti2v_480p` (baseline) | `wan22_ti2v_5b_i2v_v1` 1.3.0 | approved | The current production engine at 480x832 / 832x480. |
| `ti2v_720p` | `wan22_ti2v_5b_i2v_720p_v1` 1.0.0 | approved (VID-CLIP-372) alternate | The same graph at 704x1280 / 1280x704, the model's 720p design point. |
| `a14b_480p` | `wan22_i2v_a14b_4step_v1` 1.0.0 | approved since VID-CLIP-372 | Wan2.2 I2V-A14B with the lightx2v 4-step LoRAs at 480x832 / 832x480. |

* No arm needs the experimental opt-in any more. The picker offers all three engines as separate approved entries (A14B is
  recommended, today its full-picture workflow with CK attention; its standard-attention entry, TI2V-5B 480p and the
  720p workflow are listed beside it).
* The execution-time GPU guard still applies to every arm. The A14B arm needs the six pinned files (two experts, two
  LoRAs, the UMT5 encoder and the Wan 2.1 VAE; names and SHA-256 in `docs/Subsystems/Video/PR-VID-WAN-321F_Feasibility.md`
  and the catalog) and a managed Comfy launched with `--disable-pinned-memory`. A missing file refuses the job before
  anything is dispatched. Nothing is downloaded for you.
* Frame rates differ by engine (TI2V-5B 24 fps, A14B native 16 fps), so 81 frames is a different clip length per arm.
  Compare motion and identity, not duration.
* This only queues and measures. It makes no claim that either candidate is better: that needs a separately authorized
  physical run and your ratings (sections 4 and 5). As of this writing no physical eval has been run.

## 7. A14B speed-arm example suite (VID-A14B-SPEED-374)

`docs/runbooks/examples/video_eval_a14b_speed_arms.suite.json` compares the approved I2V-A14B 4-step 1.0.0 (baseline)
with its three experimental speed arms on eight identical cases (same images, prompts, seed 374 and 81 frames): a turn
around, a walk toward the camera, a close-up face, a wave, a side step, wind in hair and clothing, a laugh and a landscape
sit-down. 8 cases x 4 arms = 32 jobs. Its image names are synthetic placeholders: copy the file into the canonical video plan folder and set `image` to the desired source path,
ideally pinning `image_sha256`. Select the plan, choose **Queue…** and confirm the preview to admit it.

| Arm | Version | What changes against 1.0.0 |
|---|---|---|
| `a14b_base` (baseline) | 1.0.0, approved | Nothing: the promoted graph. |
| `a14b_ck_attention` | 1.1.0, experimental | One `ModelAttentionBackend` ("comfy kitchen attention", INT8) per expert. Refused before dispatch if ComfyUI does not offer that option. |
| `a14b_merged` | 1.2.0, experimental | lightx2v merged scaled-fp8 4-step experts, no LoRA nodes. Needs the two pinned 15 GB files in `models/diffusion_models`. |
| `a14b_gpu_te` | 1.3.0, experimental | UMT5 text encoder on the GPU instead of the CPU; expected near pixel-identical, so compare speed first. |

* The three candidate arms set `"experimental_opt_in": true`; the queue confirmation names them.
* Versions never share a warm ComfyUI process (the warm hold keys on workflow id and version), so each change of arm
  in the queue is a cold start. Compare generation time per arm from the job records, not across arm changes alone.
* This only queues and measures. Whether any arm is faster without losing quality is your rating's call (sections 4
  and 5); no physical run has been made.

## 8. A14B SVI 2.0 sequence example suite (VID-A14B-SVI-375)

`docs/runbooks/examples/video_eval_a14b_svi_sequence.suite.json` compares plain last-frame carry with Stable Video
Infinity 2.0 on eight three-segment sequence cases (a walk that stops, a full turn and back, a close-up face, a wave
then point, side steps, wind in hair, sit down and stand up, picking up a cup). Seed 372, so segments use 372, 373 and
374 (the WAN-BENCH-373 SVI rerun's seeds); 81 frames per segment; the same negative prompt on every case (it matters at
CFG 1.5 and is ignored at CFG 1). 8 cases x 4 arms = 32 jobs, 96 segment generations. Its image names are synthetic
placeholders: copy the file next to your own images and change `image`, ideally pinning `image_sha256`.

| Arm | Workflow | What it tests |
|---|---|---|
| `plain_carry` (baseline) | `wan22_i2v_a14b_4step_v1` 1.0.0, approved | The promoted graph with plain last-frame carry: no SVI, no reference pad. |
| `svi_derived` | `wan22_i2v_a14b_svi` 1.0.0, experimental | Our derived copies of the official bf16 SVI LoRAs (key prefix only), CFG 1.5. |
| `svi_kijai` | `wan22_i2v_a14b_svi` 1.1.0, experimental | Kijai's fp16 repack of the same LoRAs, CFG 1.5. Compare with `svi_derived` for adapter source. |
| `svi_derived_cfg1` | `wan22_i2v_a14b_svi` 1.2.0, experimental | The derived LoRAs at CFG 1.0. Compare with `svi_derived` for CFG. |

* The three SVI arms set `"experimental_opt_in": true`; the queue confirmation names them.
* Every SVI segment pads its image conditioning with segment 0's prepared source (`ref_pad_image`) while starting from
  the carried frame. Readiness refuses a ComfyUI whose `WanImageToVideo` lacks that input, and a job whose adapter files
  are not in `models/loras` (names and SHA-256 in the catalog). Nothing is downloaded for you.
* Each arm change is a cold start (the warm hold keys on workflow id and version); a sequence keeps its own process warm
  across its segments.
* This only queues and measures. Whether SVI holds identity better, and which adapter or CFG to keep, is your rating's
  call (sections 4 and 5); no physical run has been made through StableNew.

## 9. Controlled-motion evaluation (PR-VID-MOTION-410)

The question this answers: **did the intended source subject perform the intended movement, acceptably, with enough fidelity to
the driving reference to make that asset useful again?** It is not "does the clip contain motion". Nothing here generates
anything: a physical pilot follows `AGENTS.md` section 5; none has run.

### 9.1 A motion case

Use a `stablenew.video-eval-suite.v2` suite. A v1 suite loads exactly as before and cannot carry a driver; a v1-only reader
refuses a v2 file. Saving never rewrites a plan; the editor publishes a new version.

```json
{"case_id": "head_turn_a", "image": "images/head_turn_a.png",
 "prompt": "a person standing in a plain, evenly lit studio, head and shoulders, seen from the front",
 "motion": {
   "driving": {"path": "motion/head_turn.mp4", "sha256": "<pinned by the editor>"},
   "action": "Turns the head to the subject's right, about 60 degrees, and holds.",
   "motion_prompt": "the person slowly turns their head to their right and holds",
   "category": "head_turn",
   "expected_outcome": "The intended subject's head rotates about 60 degrees to their right and holds; shoulders and background stay still.",
   "window": {"start_frame": 0, "end_frame": null},
   "preparation": {"mode": "workflow_prepared", "fps_conversion": "workflow_rate"},
   "annotations": {"framing": "head and shoulders", "viewpoint": "front", "source_compatibility": "head_and_shoulders_front"}}}
```

* `driving.library_asset` (`{asset_id, sha256, derived_from?}`) is accepted only for the exact clip it names. Without it the video is a
  **local video with unverified provenance** and is reported that way. Use **Bind Motion Library Clip...** in the editor to verify
  the bytes and take a harvested window's lineage.
* `category`: `head_turn`, `hand_wave`, `raise_arms`, `sit_down`, `turn_around`, `walk_forward`, `other`. `expected_outcome` must
  be specific and observable ("the subject walks toward the camera; background motion or a second figure does not count").
* `preparation.mode` is `as_is` (the clip is used exactly as bound) or `workflow_prepared` (Prepare Motion Source runs when you
  preview, once per workflow, version and length, and arms with the same contract share the derivative). A window or a rate
  conversion needs `workflow_prepared`. Different arms with different contracts get different derivatives; the preview says so.
* Arms may not set the driving clip or motion prompt; they come from each case. A workflow that takes no driving video, and native
  SVD, refuse a motion case with an explanation. A prompt-only comparator is not implemented.
* One driver can serve many cases (different source images): use **Duplicate Case for Another Source...**.

### 9.2 Frozen inputs, admission and integrity

**Queue...** compiles every case x arm with the production builder and checks that each compiled job froze the case's driver, motion
prompt, library binding and preparation, then re-hashes the source image, prepared source, original driver and prepared derivative
at admission; any change since the preview refuses the whole run. The report classifies cells and pairs from the frozen NJRs:
**verified and comparable**, **verified with disclosed differences**, **incomparable**, **missing evidence**, **changed input**,
**changed output**, **failed, cancelled or incomplete**. A baseline-versus-candidate pair that differs by one declared control
is a *one-variable* experiment; candidates that differ in two controls, or a different workflow version or length, are
*multi-setting* (effects not separable, disclosed); one motion across several source images is *cross-subject*.

### 9.3 Reviewing and rating

**Review Motion...** (Evaluate, after **Build report**) shows the source image, the **effective driving reference** (the prepared
derivative the model consumed, with the original one click away; if none is recorded it says only the original binding is
shown) and two results on one clock. Frames are bounded review previews. A lower-rate clip repeats frames and a shorter one is held;
first, middle and last are the same *times* in every clip. Nothing plays until you press Play. SFW mode withholds the source
and driver frames.

Rate each result in `ratings.csv` (blank means not assessed, never zero):

| Column | Values |
|---|---|
| `requested_action` | `achieved`, `partially_achieved`, `not_achieved`, `incorrect_or_contradictory`, `cannot_assess`. A frozen clip is `not_achieved`; a lively clip doing something else is `incorrect_or_contradictory`. |
| `subject_attachment` | `correct_subject`, `partially_attached`, `incorrect_subject`, `duplicate_or_ghost`, `cannot_assess`. Strong movement with a stationary intended subject is not a transfer. |
| `motion_fidelity_1_to_5` | Against the **effective driving reference**, not magnitude or looks: 5 highly faithful, 4 close with minor differences, 3 recognizable with significant inaccuracies, 2 some resemblance with major action or timing differences, 1 no meaningful resemblance. |
| `action_direction`, `action_timing`, `action_completion`, `root_displacement`, `start_end_pose`, `driver_contamination` | Controlled values plus `not_applicable` and `cannot_assess` (a head turn is not marked down for not travelling). |
| `failure_categories` | The existing categories plus `wrong_action`, `wrong_direction`, `incomplete_action`, `unwanted_action_repetition`, `incorrect_timing`, `subject_not_performing_motion`, `duplicate_or_ghost_subject`, `unintended_appearance_transfer`, `anatomy_distortion`, `background_motion_or_contamination`, `temporal_discontinuity`, `excessive_jitter`, `start_end_pose_mismatch`. `motion_freeze` now reads "Frozen or insufficient motion". |
| `motion_comments`, `driving_context_sha256`, `rubric_version` | Free text, and two columns the report fills in. |

Visual quality and identity keep their existing columns (section 4); do not reuse them for motion.

**Applicability.** A motion judgment counts only while the clip's digest *and* the driving context (source image, original driver,
prepared derivative, workflow and length, preparation, motion prompt) are the ones it was made against. A replaced clip is
stale; a changed driver, derivative or source image makes the motion rating **inapplicable** (kept in the file, shown as such,
never reassigned); a motion judgment with no recorded context is **legacy unverified**. To review again, look at the current
clip and driver, then type `rebind` in `driving_context_sha256` (and `artifact_sha256` for a replaced clip) and rebuild.

### 9.4 Diagnostics and transferability

Each motion cell gets a **global image-motion diagnostic** against the effective driving clip: a motion-energy trace, activity
window and onset/offset, repeated or frozen frames, held tails and, on a common seconds basis, trace similarity, timing
displacement, onset/offset displacement and relative magnitude. It is a guardrail. It is not pose fidelity and does not show the
intended subject moved (a camera move or a second figure gives the same trace). Static, flat, truncated, different-rate and
unavailable inputs read "insufficient evidence" or "unavailable", never zero; there is no composite score and no threshold.

The report summarizes transferability for this run by motion asset, category, workflow id and version, source compatibility
category, conditioning configuration, arm and cross-subject group: attempts planned, completed and failed, verified comparable,
rated, action and attachment outcomes, fidelity distribution, critical identity breaks, distinct source subjects and seeds, every
percentage with its denominator. An unreviewed cell is not rated (never a failed action); a failed job stays in the attempt
counts; replays and duplicates count once; one subject is repeated generation, not transfer. Readiness reuses `INSUFFICIENT
EVIDENCE`, `IDENTITY CONCERNS` and `READY FOR OWNER REVIEW` (at least two distinct rated subjects). These are decision support: no
asset ranking, no Motion Library flag change, no workflow promotion.

### 9.5 The initial campaign templates (unexecuted)

`docs/runbooks/examples/video_eval_controlled_motion_*.suite.json` (placeholder relative paths; no media is committed): six
motion classes, two source images each, three arms (pose 1.0 / reference 1.0 baseline; pose 1.2; reference 1.3) on
`wan_animate2_drive_i2v_v1` 1.2.0 (experimental; each arm carries its own opt-in), seed 410, no smoothing. Lengths are per suite
(49 frames: head turn, wave, raise arms; 81 frames: sit down, turn around, walk forward). Stage A = `stage_a` (3 jobs); Stage B =
`stage_b` (12 jobs, 9 new if Stage A is accepted with identical inputs); Stage C = `stage_c_short` (6) plus `long` (18). 36 jobs in
all. Bind your own images and one driver per class, validate, preview, and ask the owner to authorize the exact stage; see
`docs/Subsystems/Video/PR-VID-MOTION-410_Motion_Fidelity_and_Transfer_Evaluation.md` section 3 for the runtime plan, stop
conditions and the authorization boundary. Staged runs keep separate reports; they are not merged.

**After the Stage A / B pilot (2026-11-24):** the pilot (15 jobs, 49 frames, arms 1.2 / 1.3) showed no visible difference between
arms and an unnatural opening when the driver started in a different pose from the source. The next Stage C is the revised
`stage_c0_canary` (1 job), `stage_c1_subject_a` (12), `stage_c2_subject_b` (12) and `stage_c3_start_pose_contrast` (4, matched versus unmatched driver) at 81 frames with arms at 0.5 / 2.0 and a
start-pose-matched head-turn driver (section 3.1 of the PR record). **Since run (2026-11-25):** C0, the C1 head-turn cells (6 jobs) and C3 completed at
81 frames in about 7 min per job with the VRAM peak at 11.6 of 12.3 GB and no stop condition (section 3.2: measured figures, partial owner review, nothing
qualified); the C1 hand-wave cells and C2 have not run. Keep suite images and driving videos inside the Output
folder so a viewer limited to Output can show them and so frozen input paths never need relinking.

## 10. Aligned versus unaligned comparison (PR-VID-MOTION-420)

Spatial alignment (`docs/runbooks/motion_alignment.md`) is evaluated with this kit as one explicit variable; there is no second
framework. A motion case may declare `motion.alignment` (`scale`, `translate_x`, `translate_y`, `mirror`, optional `note`; strict,
out-of-range numbers are refused, and it needs `preparation.mode: "workflow_prepared"` because the aligned clip is a prepared
derivative for one workflow, window and length). An **arm** chooses whether to apply it with `form.motion_alignment`: `"none"`
(the default) or `"case"`. The alignment belongs to the case's one source image and driver, so it is not part of the motion's
identity, and **Duplicate Case for Another Source** drops it: another subject must be aligned for itself.

What the comparison verifies, from the frozen jobs and never from labels: the original driver, the seed, the motion prompt and
every other setting are identical, the **temporal frame selection** (which source frame becomes each consumed frame) is identical,
and the prepared driving clip differs, which is the point. Such a pair is classed **Spatial alignment comparison, verified and
comparable** ("only the declared spatial alignment differs"). A different frame selection, length, workflow version, control, seed
or driver is not accepted as part of the intervention: it is incomparable or a disclosed multi-setting comparison whose effects
are not separable. Cross-subject groups disclose each subject's alignment and never generalize one to another. Ratings are bound
to the frozen alignment (an unaligned job keeps exactly the context it always had), so an earlier rating never silently applies.
The preview summary, the motion review and the report state the frozen parameters and the clip identities; a successful preview of
an alignment is not generated-motion success and is rated separately (action, attachment, fidelity, identity, anatomy,
continuity as in section 9.3).

Run-time guards: an arm that applies an alignment on a workflow that cannot take one (for example the Fun Control Canny path), a
case that declares none, a compiled job that dropped or altered it, or any changed input after the preview, refuses the whole run
and queues nothing.

### 10.1 The initial campaign templates (unexecuted)

`docs/runbooks/examples/video_eval_motion_alignment_{pilot,diagnostic,full}.suite.json` (placeholder relative paths; no media and
no absolute path is committed): four scenarios (subject position, subject scale, full-body locomotion, start pose), two compatible
source subjects each, arms `unaligned` and `aligned` (identical but for `motion_alignment`), `wan_animate2_drive_i2v_v1` 1.2.0 at
49 frames with the per-job experimental opt-in, one shared seed (420). **Pilot** = 2 jobs (one representative position case);
**diagnostic** = 8 (one subject across the four scenarios); **full** = 16, each stage only after the previous one is accepted.
Bind your images and one driver per scenario, open Align Motion for each pair and copy the accepted numbers into that case (the
numbers in the templates are placeholders, different per subject on purpose), validate, preview (this builds and verifies the
aligned clips on the CPU and queues nothing), and ask the owner to authorize the exact stage. The authorization names the suite
and its SHA-256, every bound image and driver hash, the workflow and version, the stage and budget, the resource constraints and
the stop conditions (`docs/Subsystems/Video/PR-VID-MOTION-420_Subject_Alignment_and_Compatibility.md` section 8).

## 11. HunyuanVideo 1.5 against A14B (VID-CAND-382)

`docs/runbooks/examples/video_eval_hunyuan15_stage0_smoke.suite.json` (2 jobs), `..._stage1_head_to_head.suite.json` (8 cases x
A14B 1.0.0 baseline, Hunyuan 8-step and Hunyuan 12-step = 24 jobs) and `..._stage2_hard_cases.suite.json` (8 cases x A14B and one
Hunyuan arm = 16 jobs) are synthetic templates of the frozen design in
`docs/Subsystems/Video/PR-VID-CAND-382_HunyuanVideo15_Candidate_Eval.md`. The real suites use the owner's private images and are
built outside the repository by `python -m tools.qualification.vid_cand382 build`, which writes them to the canonical video plan
folder and a frozen plan (fairness rules, thresholds, stop rules, budget, digest) to a private folder.

* The Hunyuan arms are experimental (`"experimental_opt_in": true`) and need the five model files, which are **not** installed;
  without them every Hunyuan job is refused before dispatch. Licence acceptance and the download are owner gates.
* Frame counts differ by arm on purpose: A14B 81 frames at 16 fps and Hunyuan 121 frames at 24 fps are both about 5 s. Smoothing is
  off for every arm.
* Arms run arm-major: the first job of each arm is a cold start. `tools.qualification.vid_cand382 verify` splits wall time cold/warm
  from the job repository and applies the written thresholds; ratings and the blind pairwise sheet stay the owner's.
* This only builds and measures. It authorizes no run.

## 12. Engine and representation comparisons (PR-VID-MOTION-430)

A motion suite may contain arms on different driving-video engines (Wan-Animate-2 Driving Video and Fun Control 5B Canny) and cases
whose drivers are different renderings of one movement. Two comparison kinds are added to the integrity vocabulary:

* **Multi-engine comparison.** Arms that differ in workflow id are never a one-variable experiment. The pair is *verified, with
  disclosed differences*: conditioning mechanism, controls, prepared derivative and noise semantics change together; a shared seed value
  is not equivalent noise across architectures; a length outside the shared 17-49 frame envelope is stated. A case's motion prompt is sent
  only to an engine that declares a motion-prompt control (Animate-2 1.1.0+); Fun Control declares none, so the prompt is not sent and the pair
  discloses it. Two different prompts, or a missing prompt within one engine, stay incomparable. The engine's own preparation contract still
  applies per arm (exact frames for that workflow, version and length).
* **Driving-representation group.** Cases that share a source image, arm and motion category but bind different drivers are grouped. The group
  is a *controlled* comparison only when every driver's library binding carries a `representation` claim (kind, `movement_key`) taken from
  its own conversion record by binding the clip from the Motion Library in the eval editor (**Bind this clip**), the keys are equal, the source image, engine, seed, length and
  controls are identical and at least two representations are present. A different alignment is disclosed as an additional intervention.
  Anything else (a local video, an unverified clip, different movements) is labelled exploratory. The additive suite field is
  `driving.library_asset.representation = {representation, movement_key, profile, plan_digest}`; a malformed block is refused.

The report adds summary levels *Engine and conditioning mechanism*, *Driving representation*, *Verified movement group*, *Alignment intervention* and
*Generation length* to the existing ones, each with planned, completed, failed, duplicate, verified-comparable and rated counts and the
motion rubric. Failed generations stay in every denominator; an unrated clip is not a failed transfer; critical identity breaks are separate from visual
quality. A run manifest holds no generation time or resource headroom, so the report says so rather than inventing a performance ranking.

### 12.1 The staged comparative templates (unexecuted)

`docs/runbooks/examples/video_eval_conditioning_stage1_engine_pilot.suite.json` (2 jobs), `..._stage2_representation_screen...` (12),
`..._stage3_cross_subject...` (12) and `..._stage4_repeatability...` (4) total 30 jobs before reuse of identical accepted cells. They contain no media or machine paths; bind
your own files. Stage 3 uses, per movement, the representation Stage 2 supports (run it twice if the engines favour different ones; a single suite crosses cases with
both engines). Each physical stage follows `AGENTS.md` section 5 and fixes the exact suite digest, workflow versions, input identities, job count, budget, stop conditions and
host. The separate Fun Control qualification plan (`python -m tools.qualification.fun354 propose --workflow-version 1.1.0`) is not part of the 30 jobs.

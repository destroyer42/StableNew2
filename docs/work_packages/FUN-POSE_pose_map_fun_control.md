# FUN-POSE: Fun Control 5B driven by a pose map (trial workflow)

Status: closed

Status: **code built and tested offline (2026-12-05); GPU three-arm run done and rated blind on the phone 2026-12-05 (section "Result (2026-12-05)" at the end): the success rule is met (pose clearly below Canny on driver bleed), Animate-2 is still best overall, nothing is promoted and no default changes.** The owner's blind motion pilot (2026-12-05, 5 pairs) preferred Wan-Animate-2 over Fun Control 5B Canny 5 of 5, mostly on driver bleed (4 of 5): Canny edges of an RGB driver carry its clothing, hair, outline and background into the result. The assessment `docs/assessments/2026-11-25_vid_motion_430_alternative_conditioning_candidates.md` (sections 2, 4, 8) ranks the same pinned Fun Control weights fed an identity-neutral pose map first ("PURSUE first"); the owner approved building it. This package is the code part, the provenance and the GPU plan. Built on Claude Code Sonnet 5.5 (High, matrix row: feature build).

Authority is `AGENTS.md`: nothing here adds a queue, runner, compiler or history. The pose workflow is one more catalog entry on the existing path Intent -> Compiler -> NJR -> JobService -> Queue -> `PipelineRunner.run_njr`.

## 1. What was built

| Piece | Where |
|---|---|
| Workflow `wan22_fun_control_5b_pose_i2v_v1` **1.0.0** (experimental, `trial_unqualified`, per-job opt-in, never a default) | `src/video/workflow_catalog_fun_control_pose.py`, registered in `workflow_catalog.py` beside the Canny entries |
| Two-repository asset pin (`asset_integrity.additional_sources`, same shape in the provenance) and a `checkpoints` model search root | `src/video/workflow_asset_integrity.py` |
| Driving-frame predicate for the pose path | `src/video/driving_frame_consumption.py` (`_pose_map_consumption`) |
| Same bounded driver preparation (long edge at most 832 px) as the Canny workflow | `src/video/motion_source_preparation.py` (`FUN_CONTROL_WORKFLOW_IDS`), `workflow_input_integrity.py` |
| Conditioning contract: mechanism `rgb_pose_map_then_resize`, honest stage list, representation answers | `src/video/workflow_conditioning.py` |
| "Pose preview not available" instead of a misleading Canny preview | `src/video/motion_conversion/conditioning_preview.py` (`PREVIEW_UNAVAILABLE_POSE`) |
| Picker tier (offered only with Show experimental), short names, output name `FunPose-5B` | `workflow_picker.py`, `config/output_model_names.json` |
| Model file health check knows `CheckpointLoaderSimple` reads `models/checkpoints` (the report will list the two pose weights as missing until they are installed) | `src/services/model_file_health.py` |
| Tests | `tests/video/test_fun_pose_workflow.py` (46 cases) plus the catalog pins and counts listed in section 7 |

The Canny workflow and every existing version are untouched: the test pins the Canny graph digest `42a6f0b6...c385fd` (recorded by 1.0.0 and 1.1.0 since FUN-352) and asserts the pose graph differs from the Canny trial only in node 8's `control_video` link and nodes 14-19.

## 2. Design

### 2.1 Extraction stays inside the job graph

One NJR, one graph, provenance kept. Everything is stock ComfyUI v0.38.0 (`config/managed_comfy_runtime.json`, revision `6b747c04...`); `custom_nodes` stays `none` and `--disable-all-custom-nodes` keeps working. The chain is the pinned blueprint "Video to Pose Map (SDPose Multi-Person)" (`blueprints/` of the runtime), read for node names, inputs and defaults; `comfy_extras/nodes_sdpose.py`, `nodes_rtdetr.py` and `nodes_post_processing.py` were read for behaviour.

```
12 LoadVideo(file = {{input.pose_video}})
13 GetVideoComponents -> images
14 ResizeImageMaskNode (scale longer dimension 1024, lanczos)      per frame, aspect kept
15 RTDETR_detect (class person, threshold 0.5, max 1)   model: 19 UNETLoader(rt_detr_v4-x-hgnet_fp16)
16 SDPoseKeypointExtractor (image 14, bboxes 15)         model/vae: 18 CheckpointLoaderSimple(sdpose_wholebody_fp16)
17 SDPoseDrawKeypoints (body, hands, face, feet; stick 4, face point 2, score 0.5)
 8 Wan22FunControlToVideo.control_video = 17    (unchanged: ref_image, length, width, height, sampler, VAE, text)
```

Settings differ from the blueprint in one place: `max_detections` is 1 (blueprint 2), because one reference subject is driven and a second drawn skeleton would invite a second figure. Feet are drawn as in the blueprint. Every input of `SDPoseDrawKeypoints` is set explicitly (its schema has no optional drawing input, so an omitted one is a validation error at the runtime).

Behaviour read from the source that matters here: the extractor appends one entry per input frame (a frame with no usable box is extracted from the whole frame, never dropped), the drawing node paints one canvas per frame, and `Wan22FunControlToVideo` takes `control_video[:length]` and centre-crops to the generation size, exactly as for Canny. So frame `i` of the prepared driver conditions generated frame `i`.

If in-graph extraction had been impossible the answer would have been a design note; it was possible, so nothing is pre-rendered.

### 2.2 Driving-frame predicate (MOTION-212)

`driving_frame_consumption` still sends a graph whose `control_video` is not a drawn pose map through the unchanged Canny rule and every other graph through the unchanged Animate rule. A graph whose `control_video` comes from `SDPoseDrawKeypoints` is judged by the new, explicit, fail-closed rule, which requires, by connected path and not by node id: `LoadVideo(file = {{input.pose_video}}) -> GetVideoComponents (images, slot 0) -> ResizeImageMaskNode (scale longer dimension, integer size) -> SDPoseKeypointExtractor -> SDPoseDrawKeypoints (body, hands, face drawn) -> control_video`, the person boxes from an `RTDETR_detect` reading the very same resized frames, the extractor's model and VAE from one `CheckpointLoaderSimple`, no `start_image`, exactly one consumer, and runtime revision v0.38.0. Any frame selector, wrong slot (audio output), literal binding, second consumer or unknown revision makes it unverified (20 mutation cases in the tests). The verdict has `requires_prepared_source`, so admission demands the exact prepared 24 FPS frames as for Canny.

The bounded preparation applies as well: the extractor runs after the same full-size decode that made two 4K drivers fail the Canny trial, so a driver over 832 px is scaled to an 832 px long edge when prepared (the record keeps the existing policy string `fun-control-canny-max-832`; it is the same resize and records must stay interchangeable in format, but a record prepared for one workflow is refused for the other by its contract block).

Align Motion is not offered (the graph converts the frames before resizing); the reason text now says "edges or a drawn pose map".

### 2.3 Provenance and pins

Source of the two new files: Hugging Face `Comfy-Org/SDPose`, revision `acb43fbe8142b54d9ebd52b720b81dd4e14c8d81` (repository head, read 2026-12-05 from the model API with `blobs=true`; metadata only, no file downloaded). Card licence: MIT. Original model: `teemosliang/SDPose-Wholebody`; detector: RT-DETRv4.

| File | Goes in | Bytes | SHA-256 |
|---|---|---|---|
| `sdpose_wholebody_fp16.safetensors` | Comfy `models/checkpoints` | 1,916,645,792 | `63d01f9a7494560693b24767f4469d59c9d3266b31ff0a253e74d1e611442721` |
| `rt_detr_v4-x-hgnet_fp16.safetensors` | Comfy `models/diffusion_models` | 123,968,978 | `581f9af9bbabb664d1891cbccd823308b176ecd409146f954dfa39af3bec2476` |

In the repository the files sit in `checkpoints/` and `diffusion_models/` subfolders; in the Comfy model folders they go directly under the named folder (the check looks for `<root>/<file name>` in every root of Comfy's standard folders and `extra_model_paths.yaml`). Sizes match the assessment.

**Open question, recorded in the catalog governance notes, the provenance and here:** the SDPose card says MIT, but SDPose is a fine-tune of a Stable Diffusion 2 U-Net; whether the SD2 base licence adds terms is **not verified**. The owner should settle that before the weights are used for anything beyond a private trial.

Missing weights are a preflight refusal, not a crash. The Preflight "Local model integrity" gate and the backend's pre-start check name each file and folder, for example `Model missing: sdpose_wholebody_fp16.safetensors (Comfy models/checkpoints; no automatic download)`, before any runtime is started. A size or SHA-256 mismatch is refused the same way. The Canny workflow's check is unchanged (it does not search `checkpoints`).

### 2.4 Resource policy

Same as the Canny trial: 10,000 MiB VRAM and 16 GB RAM advisories (warnings only since 2026-11-28), policy name `wan22_fun_control_5b_pose_trial`, frame envelope 17-49 at 24 FPS, launch flags unchanged. The extractor's memory and time are **unmeasured**; the floors are the Canny trial's provisional ones and are not a promise.

## 3. Known risks to watch in the first run

* The five pilot drivers are Blender character-reference renders (grey mannequin on grey), not recorded people. RT-DETR may find no person in some frames; the extractor then runs on the whole frame, which can draw nothing or a stray skeleton. That is a legitimate result of the arm, but the pose frames must be looked at before the clips are judged (section 4, step 3).
* Fine head turn depends on the drawn face points (the `left_turn` case); the model card claims Pose control, not which keypoint style.
* The reference image is the start frame for the model; a front reference with a driver that starts in another pose is unchanged by this work.
* Peak VRAM could rise if the extractor's models stay loaded while the 5B model runs; the run records it.

## 4. GPU plan (not run; needs the owner's go-ahead for each step)

1. **Owner consent first, then download the two files** (2.04 GB together) from `Comfy-Org/SDPose` at revision `acb43fbe...` into the folders in section 2.3, and confirm each SHA-256 with `Get-FileHash -Algorithm SHA256`. Nothing in StableNew downloads them.
2. **One three-arm headless run** of the same five motion-pilot cases, StableNew closed (the harness launches its own managed ComfyUI and refuses when anything serves the endpoint). Suite: `C:\Users\rob\qual\mpilot\bound3\motion_pilot_three_arm.suite.json` (5 cases x 3 arms = 15 jobs, seed 430, 33 frames, 24 FPS; arms `animate2` = Animate-2 1.2.0, `fun_control` = Fun Canny 1.1.0, `fun_pose` = Fun Pose 1.0.0; inputs copied beside it in `bound3\images` and `bound3\motion`):
   `python -m tools.acceptance.eval_suite_acceptance --suite C:\Users\rob\qual\mpilot\bound3\motion_pilot_three_arm.suite.json --reports-dir C:\Users\rob\qual\mpilot\bound3\run`
3. **Record per clip** (the harness table already carries them): wall time per clip, peak VRAM (`vram_peak_mib`), lowest free RAM (`ram_available_min_gb`), cold or warm, plus PCIe width and temperature. **Extractor time** is not a harness column: take it from the ComfyUI process log (the extractor prints a progress bar with its elapsed time, "Extracting keypoints from crops"), and cross-check with the pose arm's wall time minus the Canny arm's for the same case. Last two-arm reference (2026-12-04, same cases): Animate-2 140-160 s per clip, peak VRAM 11,169-11,739 MiB of 12,282; Fun Canny 75-100 s, peak 11,536-11,749 MiB, lowest free RAM 23-24 GB (Animate-2 21-22 GB).
4. **Look at the pose frames first**: for each of the three drivers check that a skeleton is drawn on most frames (a quick look at the driver after pose extraction; a real pose preview is out of scope here and `conditioning_preview` says "Pose preview not available"). A driver with no detections explains a poor result without testing the idea.
5. **Blind phone sitting** of the three arms on the same five cases, using the existing phone rating sitting (`tools/review_gateway_rating.py`), judging driver bleed, motion fidelity and identity separately as in the owner's 2026-12-05 pilot.
6. Stop rules are the harness's (device loss, two failed jobs, job timeout); no retry.

Success reading (from the assessment, section 4.8): pursue the pose idea if its driver bleed is clearly below Canny's; stop if it shows equal or worse `driver_contamination`, or if the extractor's memory breaks the 12 GB card.

## 5. Dry run

`python -m tools.acceptance.eval_suite_acceptance --suite C:\Users\rob\qual\mpilot\bound3\motion_pilot_three_arm.suite.json --dry-run --reports-dir C:\Users\rob\qual\mpilot\bound3\dry` (2026-12-05, from the worktree): the suite loads and validates, 15 jobs compile (5 each of Animate-2 1.2.0, Fun Canny 1.1.0, Fun Pose 1.0.0), exit 0, no GPU, no ComfyUI contact. It does not refuse for the missing weights: the weights are checked at Preflight and at dispatch, which a dry run does not reach. The report lists the usual disclosure that the three arms use three different driving contracts.

## 6. Out of scope (as asked)

No GPU run, no weight download, no depth arm, no SCAIL-2 or VACE, no change to Animate-2 or the Canny workflow, no default changed, no real pose preview.

## 7. Existing tests touched

* `tests/video/test_pr_vid_motion_430_conditioning_contract.py`: the allowed-mechanisms assertion now includes the pose mechanism.
* `tests/video/test_n13_picker_tiers.py`: the pose workflow is in the experimental-only group.
* `tests/video/test_pr_vid_196_readiness_and_guidance.py` (graph digest pin), `test_pr_vid_gov_316_ti2v_governance.py` (experimental set and counts), `test_workflow_registry.py` and `tests/controller/test_video_workflow_controller.py` (catalog lists): the new id is added; every existing entry, including both Canny digests, is unchanged.

## Result (2026-12-05)

GPU plan steps 2, 3 and 5 done: one three-arm headless run of the five motion-pilot cases (15 of 15 completed, cold start, one managed ComfyUI, exit 0) and a blind phone sitting `funpose-3arm-01` (10 pairs: pose vs Canny and pose vs Animate-2 on 5 cases, driver and result side by side, A/B shuffled). Evidence: `C:\Users\rob\qual\mpilot\bound3\run` (`telemetry_table.txt`), probe run `C:\Users\rob\qual\mpilot\bound3\probe_run`. The real answer key is kept outside the sitting folder (`C:\Users\rob\qual\gpu-batch\_key_funpose`).

| Arm | Wall per clip (s) | Peak VRAM (MiB of 12,282) |
|---|---|---|
| Animate-2 1.2.0 | 141.6 to 160.8 | 11,387 to 11,718 |
| Fun Canny 1.1.0 | 73.1 to 80.5 | 11,620 to 11,648 |
| Fun Pose 1.0.0 | 90.9 to 96.5 | 11,740 to 11,744 |

The pose arm costs about 17 to 20 s per clip over Canny (the extractor) and about 100 MiB more peak VRAM, still inside the card. The extractor's own time was not taken from the ComfyUI log. The probe job (touch chest, full body, 135 s) showed that RT-DETR finds the mannequin driver; pose frames are not saved by the graph, so plan step 4 was judged from the result clips.

Head-to-head wins per question (tie = the owner said same):

| Question | pose vs Canny (5 pairs) | pose vs Animate-2 (5 pairs) |
|---|---|---|
| Follows the driver | Canny 2, pose 0, tie 3 | Animate-2 2, pose 0, tie 3 |
| Action completed | Canny 1, pose 0, tie 4 | Animate-2 3, pose 0, tie 2 |
| No driver bleed | Canny 0, pose 4, tie 1 | Animate-2 1, pose 0, tie 4 |
| Same person | Canny 0, pose 3, tie 2 | Animate-2 2, pose 0, tie 3 |
| Overall | Canny 0, pose 4, tie 1 | Animate-2 5, pose 0, tie 0 |

Overall across the ten pairs: Animate-2 5 wins 0 losses; Fun Pose 4 wins 5 losses 1 tie; Fun Canny 0 wins 4 losses 1 tie. Pose never won "follows the driver" or "action completed" against either arm. Owner notes: on p09 (portrait b, pose vs Canny, overall tie) neither is good, Canny does the wrong motion because of the scaling difference and pose does not do the intended motion; on p02 pose has less background artifacting than Animate-2, yet Animate-2 still won overall.

**Reading against the rule in section 4 (pursue if driver bleed is clearly below Canny's; stop if equal or worse or if the extractor breaks the card): met.** Pose beat Canny on driver bleed 4 to 0 and on same person 3 to 0, and peak VRAM is inside the card. Caveats: pose is weaker than Canny on following the driver (0 to 2) and on completing the action (0 to 1), Animate-2 remains the best arm overall (5 of 5 against pose), and this is 5 cases with one seed, a pilot and not a qualification. Fun Pose stays experimental and opt-in; no default or recipe changes. A dry run of `record-outcome` with the real key would record 10 items, arms animate2, fun_control, fun_pose, "mixed: one arm led 4 of 5 measured point(s), none led all"; nothing was written.

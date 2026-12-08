# LTX-CONTROL: start-and-end image and driving-video motion for LTX-2.5 (research)

Status: open

Status: **research only, docs only, 2026-11-28 (section 9: LTX-CONTROL-1 was then built, CPU only).** No download, GPU run, install or source change. Nothing here is
implemented or qualified. The two package plans in section 6 each need the owner's OK, and the GPU checks need a
second OK.

Owner's question (2026-11-28, word for word): "Are there add-ons or workflows that we can add that will allow LTX to
use driving video motion or first and last frame like the other engines?"

## 1. Answer

| Capability | Exists for LTX-2.5? | New files | Custom nodes | Recommendation |
|---|---|---|---|---|
| **Start and end image** (first and last frame) | **Yes, stock.** ComfyUI 0.38.0 core node `LTXVAddGuide` and a stock LTX-2.5 first-and-last-frame template, on the same distilled int8 files the app already has | none | none | **Go** (LTX-CONTROL-1) |
| More keyframes (a middle frame) | Possible at node level (`LTXVAddGuide` takes any frame index). No official template | none | none | Fold into LTX-CONTROL-1 later, only if first-and-last works |
| **Follow a driving video** (canny, depth, pose) | **Yes, with a borrowed adapter.** Lightricks' own LTX-2.5 workflow uses the **LTX-2.3** Union Control IC-LoRA. No control adapter trained on LTX-2.5 exists | one LoRA, 654 MB | none, if built from stock nodes (Lightricks' version needs three custom packs) | **Go for a one-clip feasibility check, canny only, after LTX-CONTROL-1** (LTX-CONTROL-2). Pose and depth later |
| Motion transfer from drawn tracks, bounding boxes, 3D layouts | LTX-2.3 Motion-Track IC-LoRA, community BBox IC-LoRA, LTX-2.5 Layout-To-Render IC-LoRA | various | yes (tracks, BBox) | **No-go for now**: none of them follows a live-action driving video, and two need custom nodes |

Licence: start and end image changes nothing. The control adapter adds a **second** Lightricks licence (the LTX-2
Community License) on top of LTX-2.5's. It relaxes nothing, and the ban on sexually explicit content in the LTX-2.5
output still applies (section 5).

## 2. Package contract

- **Objective:** say what it would take for StableNew's LTX-2.5 to do (a) start and end image and keyframes and (b)
  follow a driving video, as the A14B and Wan engines do. Recommend go, wait or no-go, with bounded plans.
- **Exclusions:** no download, GPU, install, runtime or source change. No change to `ltx25_distilled_i2v_v1`,
  `ltx25_distilled_i2v_audio_v1` or any approved spec.
- **Execution class:** Lightweight research (repository `technology-research` skill).
- **Base:** `origin/main` `f65ff5d4`; branch `claude/ltx-control-research`.
- **Session:** Claude Code (Opus 5.5), started from orchestrator session `local_ecb8e9b1-c2ce-4303-95cf-308e8cc92d9e`,
  2026-11-28, with five web-reading subagents.

How the evidence was gathered:

- **Installed runtime, read-only:** the managed ComfyUI at `%LOCALAPPDATA%\StableNew\ManagedComfy\v0.38.0-py313`.
  Node source was read in `comfy_extras/nodes_lt.py`, `nodes_lt_keyframes.py`, `nodes_canny.py`, `nodes_moge.py`,
  `nodes_lotus.py` and `nodes_sdpose.py`, and `comfy/model_patcher.py`. Stock templates were read in
  `comfyui_workflow_templates_json/templates/` (package 0.1.96). ComfyUI was not started.
- **Web pages and repository files,** read 2026-11-28 (the URLs are in each table).
- **Three workflow JSON files** from `Lightricks/ComfyUI-LTXVideo` `master` were fetched into the session scratchpad
  and parsed as data. Nothing was run or installed.

Evidence classes, as the skill requires: **F** = established fact (primary source or installed code); **C** =
community report (not controlled); **I** = this record's inference; **U** = unknown until a run.

## 3. Start and end image (and keyframes)

### 3.1 Native support

| Claim | Class | Evidence (read 2026-11-28) |
|---|---|---|
| ComfyUI 0.38.0 core has `LTXVAddGuide`: it conditions a latent video on an image or video at `frame_idx` (negative counts from the end) with a `strength`. One image may go at any index; a guide video of 9+ frames must start on a multiple of 8. It also takes optional `iclora_parameters` and an `attention_mask` | F | `comfy_extras/nodes_lt.py` lines 251-330 of the managed install |
| The installed template `video_ltx2_5_flf2v.json` ("First & Last Frame to Video (LTX-2.5)") uses two `LTXVAddGuide` nodes, frame 0 and frame -1, both at strength 0.7. Other settings: `LTXVPreprocess` (compression 18) on both images, 1280x720, 121 frames (5 s x 24 + 1), the 8-step distilled sigmas, `euler_ancestral`, `LTXVDualCFGGuider` 1/1, `LTXVCropGuides` before decode, tiled decode | F | the installed template; https://comfy.org/hub/workflows/ltx-2-5-flf2v-d78377cf53f4/ |
| It is **single stage**: one 8-step pass at full size with no spatial upscaler. The app's I2V is two stage (8 steps at half size, x2 latent upscale, 3 steps) | F | same; https://docs.comfy.org/tutorials/video/ltx/ltx-2-5 ("without the spatial upscaler") |
| Its model files are the app's own: `ltx-2.5-22b-distilled-transformer-comfy-int8-convrot`, `gemma4-12b-with-proj-ltx-2.5-comfy-int8-convrot`, the video VAE and the audio VAE. The optional prompt enhancer (`gemma4_e2b_it_int8_convrot`, a second Gemma) is wired through a switch and is not needed | F | the installed template |
| No custom node is needed. All the template's nodes are in core 0.38.0 | F | node source in the managed install |
| More than two keyframes: no official LTX-2.5 template. The guide node takes any index, so a middle frame is a third `LTXVAddGuide` | F (node) / I (quality) | node source; https://docs.comfy.org/tutorials/video/ltx/ltx-2-5 lists only T2V, I2V, FLF2V and DFR |
| `LTXVAddGeneratedKeyframes` (core, the DFR "detailing" keyframes) is **not** user keyframing. It adds internal keyframes and needs a checkpoint with `keyframes_abs_pos_embedding` | F | `comfy_extras/nodes_lt_keyframes.py` lines 304-330; https://docs.comfy.org/tutorials/video/ltx/ltx-2-5-dfr.md |
| Lightricks' own pipelines dropped their `KeyframeInterpolationPipeline` in LTX-2 1.5.0 (2026-10-18) and now put keyframes through `ImageConditioningInput.guide()` in the two-stage pipeline | F | https://github.com/Lightricks/LTX-2/blob/main/CHANGELOG.md; https://github.com/Lightricks/LTX-2/blob/main/packages/ltx-pipelines/README.md |
| The LTX-2.5 model card documents only first-frame image conditioning (`--image PATH FRAME_IDX STRENGTH`) and no first-and-last mode | F | https://huggingface.co/Lightricks/LTX-2.5 |
| One user reports that adding the end-frame guide in the upscale (second) stage distorts the last frame. Opened Aug 12, no answer | C | https://huggingface.co/Lightricks/LTX-2.5/discussions/26 |

### 3.2 On 12 GB (published figures, not verified here)

- **C:** one RTX 3060 12 GB user with 32 GB RAM, ComfyUI 0.42.0, low-VRAM mode and the same int8 convrot distilled and
  Gemma files reports first-and-last-frame at 720x1280 with 4 steps in "3:18". About 2026-11-10; frame count not stated.
  https://huggingface.co/Lightricks/LTX-2.5/discussions/106
- **F (this host, I2V, earlier runs):** LTX-2.5 two-stage I2V at 768x1344 x 121 took 123.9 s warm and 192.9 s cold, with
  peak whole-card VRAM 11,794-11,925 MiB of 12,282 (ComfyUI streams the 21.5 GB transformer from RAM).
  `VID-CAND-LTX25_ltx25_candidate.md` section 7.
- **I:** a single-stage pass at 768x1344 has about 16,100 video tokens on all 8 steps, against about 4,000 tokens for 8
  steps plus 16,100 for 3 in today's two-stage I2V. Expect sampling to take roughly 2-3 times longer and the activation
  peak to be higher. The two-stage variant (guides in stage 1 only) costs about the same as today's I2V.
- **U:** whether the single-stage graph fits 12 GB at 768x1344 and 896x1152; how closely the clip arrives at the end
  image; whether the two-stage variant holds the end frame.

### 3.3 Fit with StableNew

- **Make task:** Start and end image (`make_modes` `end_image`), which today is served by A14B
  `wan22_i2v_a14b_flf_v1`.
- **Inputs:** the same `end_anchor` binding A14B FLF already declares (`source_field="end_anchor_path"`, prepared to
  the start image's size) and the `WORKFLOW_CAP_END_FRAME_VIDEO` capability tag. No NJR schema change is expected.
- **New ids, never mutating approved ones:** `ltx25_distilled_flf_v1` 1.0.0 (silent). An audio twin
  (`ltx25_distilled_flf_audio_v1`) only if the silent one is kept. Experimental tier, never preselected, same
  `licence_warning` and per-job attestation as the LTX-2.5 I2V ids, frame policy `LTX25_FRAME_COUNT_POLICY` (8n+1,
  25-121).
- **Graph recipe:** 1.0.0 follows the stock template (single stage at the frozen target size, guides at 0 and -1,
  strength 0.7, `LTXVCropGuides` before decode, enhancer omitted). If that does not fit 12 GB, a later version runs the
  guides in stage 1 only, then `LTXVCropGuides`, then the existing upscale and 3-step stage with the start image only.
  That is a new version under the same id, not a change to 1.0.0.

### 3.4 Licence

No change. Same files, same LTX-2.x Community License with its incorporated use policy (sexually explicit content
banned), same warning and attestation (`VID-CAND-LTX25_ltx25_candidate.md` section 1).

### 3.5 Recommendation: **go**

It is stock nodes on installed files with an official template. The open questions (12 GB fit at the app's sizes, and
end-frame fidelity) are exactly what a 3-clip check answers.

## 4. Follow a driving video

### 4.1 What exists (read 2026-11-28)

| Item | Class | Evidence |
|---|---|---|
| Lightricks' Hugging Face organisation has **no control IC-LoRA trained on LTX-2.5** (union, pose, depth, canny or motion track). LTX-2.5 IC-LoRAs exist for Layout-To-Render, Ingredients, Restore, Refine-Details, Colorization, Deblur, Decompression, Clean-Plate, Day-To-Night, Water-Simulation, SDR-To-HDR, Alpha-Gen and Pixel-Spatial-Upscaler | F | Hub search by author `Lightricks`, sorted by creation; https://huggingface.co/Lightricks |
| `Lightricks/LTX-2.3-22b-IC-LoRA-Union-Control`: one IC-LoRA for "Canny + Depth + Pose", reference downscale factor 2 (reference video at half the output size). File `ltx-2.3-22b-ic-lora-union-control-ref0.5.safetensors`, 654,465,352 bytes, LFS SHA-256 `a1b888a87f661d27f08b394ae559e8e1050be33900bcc36a5cdf659e48f88d18`. Repository revision `20a580c8606c06a0988d40375a61309e0fe5893d` (modified 2026-10-22). **Not gated.** Licence `ltx-2-community-license` | F | https://huggingface.co/Lightricks/LTX-2.3-22b-IC-LoRA-Union-Control (card, Hub API `gated: false`, `paths-info`) |
| **Lightricks' own LTX-2.5 union workflow loads that LTX-2.3 adapter.** `LTX-2.5_ICLoRA_Union_Control_Distilled.json` puts `LTXICLoRALoaderModelOnly` (`ltx-2.3-22b-ic-lora-union-control-ref0.5.safetensors`, strength 1) on `ltx-2.5-22b-distilled-transformer-bf16`. Two stages: 960x544, 121 frames, 8 steps with the control guide (`LTXAddVideoICLoRAGuide`, frame 0, strength 1); then x2 latent upscale and 3 steps with the start image only. Depth is wired by default; canny and pose are switchable | F | https://github.com/Lightricks/ComfyUI-LTXVideo/tree/master/example_workflows/2.5 (file parsed 2026-11-28) |
| docs.ltx.io lists Union Control "(reused from LTX-2.3)" for LTX-2.5. It cautions that a 2.3 model card "is not, by itself, a guarantee of LTX-2.5 compatibility" and says to follow the workflow's exact model selection | F | https://docs.ltx.io/open-source-model/feature-guides/structural-control/union-control; https://docs.ltx.io/open-source-model/integration-tools/ic-lo-ra-adapters |
| The LTX-2.5 card says "the large majority" of LTX-2.3 LoRAs and IC-LoRAs run on 2.5 without changes, with "a small number of exceptions". The LTX-2 repository README says files "are not interchangeable" and a LoRA only works with the model it was trained on. **These conflict.** The shipped workflow is the strongest evidence that Lightricks intends the 2.3 union adapter for 2.5 | F (both statements) / I (weighting) | https://huggingface.co/Lightricks/LTX-2.5; https://github.com/Lightricks/LTX-2 |
| Lightricks' workflow needs three custom node packs: **ComfyUI-LTXVideo** (`LTXICLoRALoaderModelOnly`, `LTXAddVideoICLoRAGuide`; latest release v1.1.1, 12 Nov 2026; LTX-2 Community License), **ComfyUI-VideoDepthAnything** (`VideoDepthAnythingProcess`) and **comfyui_controlnet_aux** (`CannyEdgePreprocessor`, `DWPreprocessor`). StableNew's managed runtime allows no custom nodes | F | the workflow JSON; https://github.com/Lightricks/ComfyUI-LTXVideo/releases |
| **The same job can be done with core 0.38.0 nodes.** `LoraLoaderModelOnly`, then `GetICLoRAParameters` (reads `reference_downscale_factor` from the LoRA's metadata), then `LTXVAddGuide` with `iclora_parameters` (accepts a video, dilates the half-size reference latent), then `LTXVCropGuides`. The stock template `video_ltx2_3_ic_lora.json` uses exactly this chain with the same union file (on the LTX-2.3 fp8 checkpoint, with MoGe depth) | F (nodes, template) / U (same output as the pack's nodes on 2.5) | `comfy_extras/nodes_lt.py` lines 23-62 and 251-330; the installed template |
| Core 0.38.0 preprocessors: `Canny` (no weights, already used by Fun Control 5B), `MoGeInference`/`MoGeRender` (`moge_2_vitl_normal_fp16`, 661,859,924 bytes, MIT, `Comfy-Org/MoGe`), `LotusConditioning` (`lotus-depth-d-v1-1`, 1,735,197,352 bytes, plus an SD 1.x VAE), and `SDPoseKeypointExtractor`/`SDPoseDrawKeypoints` (`sdpose_wholebody_fp16` and an `rt_detr_v4` detector from `Comfy-Org/SDPose`; sizes and licence not read). No DWPose or OpenPose node in core | F | node source; https://huggingface.co/Comfy-Org/MoGe; https://huggingface.co/Comfy-Org/lotus; template `utility_sdpose_ood_video_to_pose_map.json` |
| ComfyUI 0.38.0's model patcher has quantized-tensor-aware LoRA patching, and stock templates apply IC-LoRAs to fp8 checkpoints. Lightricks' workflow uses the bf16 transformer (42 GB), not the int8 convrot file the app runs | F | `comfy/model_patcher.py` (imports `QuantizedTensor`, line 971 path); the workflow JSON |
| `LTX-2.3-22b-IC-LoRA-Motion-Track-Control` (327,309,314 bytes) follows coloured spline tracks drawn by `LTXVDrawTracks`/`LTXVSparseTrackEditor` (custom pack). Lightricks' 2.5 workflow reuses it too. It is trajectory control, not driving-video following | F | https://huggingface.co/Lightricks/LTX-2.3-22b-IC-LoRA-Motion-Track-Control; `LTX-2.5_ICLoRA_Motion_Track_Distilled.json` |
| `LTX-2.5-22b-IC-LoRA-Layout-To-Render` (native 2.5, gated, 1,308,787,439 bytes): the control is a 3D viewport playblast or clay render, keeping its camera path and object placement. Not pose and not live action | F | https://huggingface.co/Lightricks/LTX-2.5-22b-IC-LoRA-Layout-To-Render |
| `yuvraj108c/LTX-2.5-22b-IC-LoRA-BBox-Control` (community, GPL-3.0, 327,287,352 bytes) animates bounding boxes with regional prompts and needs the ComfyUI-LTX-BBox-Animator custom pack | F | https://huggingface.co/yuvraj108c/LTX-2.5-22b-IC-LoRA-BBox-Control |
| No ComfyUI changelog entry from 0.38.0 to 0.46.2 (2026-11-20) mentions LTX IC-LoRA control. 0.40.0 (2026-10-13) added the LTX-2.5 DFR template; 0.45.1 (2026-11-10) added API-only "LTX VFX" partner nodes | F | https://docs.comfy.org/changelog |

### 4.2 On 12 GB (no published figure)

- **F:** no source read gives a VRAM figure for LTX-2.5 with an IC-LoRA. The ComfyUI-LTXVideo README lists "32GB+
  VRAM" for its own workflows (https://github.com/Lightricks/ComfyUI-LTXVideo).
- **I:** at the app's 768x1344, stage 1 runs at 384x672. A half-size reference (192x336) adds about 25 percent to
  stage-1 tokens. Stage 2 is unchanged (Lightricks' workflow applies the control in stage 1 only). The LoRA adds 0.65
  GB of weights, and patching an int8 convrot model may hold extra copies of the patched layers. Today's I2V already
  peaks at 11.9 GB of 12.3 GB, so this is tight but plausible with offloading.
- **U:** whether it fits; whether the 2.3 adapter on the **int8 convrot** 2.5 checkpoint follows the control at all;
  and the quality against Fun Control 5B Canny and Wan-Animate-2 on the same driver.

### 4.3 Fit with StableNew

- **Make task:** Follow a driving video (`make_modes` `driver_video`), which today is served by Wan-Animate-2 drive
  and Fun Control 5B Canny.
- **Driver preparation:** PR-VID-MOTION-210 Prepare Motion Source and the VUX-6 driver-length modes give a lossless,
  content-addressed MP4 with exactly the frames the workflow consumes. Both are gated on
  `driving_frame_consumption(spec).verified`, which today requires a `pose_video` input and the verified Wan pose
  chain. **An LTX graph needs its own verified consumption rule:** `LoadVideo`, then core `Canny`, then
  `LTXVAddGuide` at frame 0, which crops a guide video to the nearest 8n+1 frames and resizes it to the latent size
  divided by the downscale factor. It runs at 24 fps, the LTX output rate. The legal length policy is already
  `LTX25_FRAME_COUNT_POLICY` (8n+1, 25-121). Fun Control's precedent applies: the canny edges come from a core node in
  the graph, and StableNew supplies the frames.
- **New ids:** `ltx25_distilled_canny_drive_v1` 1.0.0 (start image plus driving video, canny through the union
  adapter, silent, experimental, attestation as for LTX-2.5 I2V). Later, separate ids or versions for depth (MoGe) and
  pose (SDPose), each with its own download list.
- **Not served:** the Wan-Animate-2 style "replace the character with the source picture's identity" behaviour. The
  union IC-LoRA conditions on structure (edges, depth or skeleton) and a first frame. It is not an identity-transfer
  model.

### 4.4 Licence

- **F:** the union adapter is under the **LTX-2 Community License Agreement** (`LICENSE-2`, dated 5 January 2026),
  not LTX-2.5's LTX-2.x Community License (`LICENSE-2_x`, 11 August 2026, amended 11 November 2026). Both have the
  USD 10M revenue threshold and an Attachment A of 20 use restrictions. Both require disclosing machine-generated
  content. Both cover adapters as Derivatives. `LICENSE-2` says the user "will comply with the Acceptable Use Policy"
  without a URL; `LICENSE-2_x` incorporates the Lightricks policy by reference. Sources:
  https://github.com/Lightricks/LTX-2/blob/main/LICENSE-2 and
  https://github.com/Lightricks/LTX-2/blob/main/LICENSE-2_x.
- **I:** a job would be bound by both. Nothing relaxes the ban on sexually explicit content, because the output is
  still LTX-2.5's. The existing warning and attestation stay. The spec's governance notes should name both licences.
- **F:** MoGe weights are MIT (`Comfy-Org/MoGe`, repackaged from `Ruicheng/moge-2-vitl-normal`). The community BBox
  adapter is GPL-3.0 and is not recommended.

### 4.5 Recommendation: **go for a bounded feasibility check, canny only, after LTX-CONTROL-1**

The capability exists and Lightricks ships it for LTX-2.5. It runs on stock nodes plus one ungated 654 MB file. But the
adapter was trained on 2.3, the app's checkpoint is int8 convrot rather than the bf16 file Lightricks uses, and the app
already has two driving-video engines. One stage-0 clip settles whether it works at all on this card before any
broader build. Pose and depth wait for a canny result the owner rates as worth having.

## 5. Licence picture (summary)

| Piece | Licence | Change for StableNew |
|---|---|---|
| LTX-2.5 files (installed) | LTX-2.x Community License + Lightricks AUP (no sexually explicit content) | none |
| First-and-last-frame graph | uses the same files | none |
| `ltx-2.3-22b-ic-lora-union-control-ref0.5` | LTX-2 Community License (Jan 2026), ungated | a second Lightricks licence. Same thresholds, the use policy and disclosure duty; nothing relaxed |
| MoGe depth (future) | MIT | none |
| SDPose (future) | not read | must be checked before a pose package |

## 6. Bounded package plans (each needs the owner's OK; GPU checks need a second OK)

### LTX-CONTROL-1: LTX-2.5 start and end image

**CPU package (about 0.5-1 agent-day):**

- A new builder in `src/video/workflow_catalog_ltx25.py` for `ltx25_distilled_flf_v1` 1.0.0. It reuses the module's
  files, licence warning, attestation and frame policy, and adds the `end_anchor` binding and the end-frame capability.
  The graph is section 3.3's single-stage recipe.
- Picker experimental tier, and eligibility for the Start and end image task.
- Tests: graph shape (two guides at 0 and -1, crop before decode, no enhancer), admission refusing a missing end
  image, the immutability of the two existing LTX-2.5 ids, and `tests/system tests/tools` because it adds catalog
  entries.
- **Downloads: none.**

**GPU check (needs the owner's OK; app, Forge and ComfyUI closed):**

- 3 start-and-end pairs, SFW only. Use `subject_a`/`subject_b` or stock frames, never the output library, and **open
  every image before the first job** (the LTX lesson of 2026-11-27).
- 768x1344 x 121 frames: one cold job and two warm ones. Then one 896x1152 job if the first three pass.
- Record wall time, peak VRAM, host commit and RAM lows, time near maximum, and whether the last frame matches the end
  image (the owner rates).
- **Stop rules** (resource numbers are recorded, not stops: owner rule 2026-11-28, `docs/Subsystems/Testing/TESTING_AND_CI.md` section 11d):
  - Stop at any out-of-memory or other error, a crash or device loss.
  - Stop if a job exceeds the 2400 s history timeout.
  - Stop if both of the first two clips miss the end image visibly; record it and propose the two-stage version.
  - Never retry a failed job with changed settings in the same run.

### LTX-CONTROL-2: LTX-2.5 follow a driving video (canny), feasibility first

**Stage 0 GPU feasibility (needs the owner's OK for the download and the run):** one hand-built, stock-node graph,
run once from a scratch harness, not through a catalog id. Start image plus a 121-frame SFW stock driving clip
(walking), canny union at strength 1, 768x1344.

- Stop if out of memory or another error, a crash or device loss, or more than 2400 s. Host commit is recorded.
- Stop if the output ignores the driver's motion. The owner looks at it next to Fun Control 5B Canny on the same image
  and driver.
- Only if the owner rates it worth building does the CPU package start.

**CPU package (about 1-1.5 agent-days, only after stage 0):**

- `ltx25_distilled_canny_drive_v1` 1.0.0: core `LoadVideo` (from the driving-video binding), `Canny`,
  `LoraLoaderModelOnly`, `GetICLoRAParameters`, `LTXVAddGuide` (frame 0, strength 1, `iclora_parameters`) plus
  `LTXVImgToVideoInplace` for the start image in stage 1, `LTXVCropGuides`, then the existing upscale and stage 2.
- A verified LTX driving-frame consumption rule, so MOTION-210 preparation and the VUX-6 length modes apply.
- Readiness for the LoRA file. Governance notes naming both licences.
- Tests as for LTX-CONTROL-1, plus the consumption-rule tests.

**GPU check after the CPU package:** 3 SFW driver and image pairs, blind against Fun Control 5B Canny, with the same
stop rules.

**Download list for the owner's OK (LTX-CONTROL-2 only):**

| File | Repository and revision | Bytes | SHA-256 (LFS) | Destination | Gated |
|---|---|---|---|---|---|
| `ltx-2.3-22b-ic-lora-union-control-ref0.5.safetensors` | `Lightricks/LTX-2.3-22b-IC-LoRA-Union-Control` @ `20a580c8606c06a0988d40375a61309e0fe5893d` | 654,465,352 (0.65 GB) | `a1b888a87f661d27f08b394ae559e8e1050be33900bcc36a5cdf659e48f88d18` | ComfyUI models `loras` | no |

Total for canny: **654,465,352 bytes**. A later depth package would add `moge_2_vitl_normal_fp16.safetensors`
(`Comfy-Org/MoGe` @ `1484985258ba7ef45c314144fcf0e90924ffbf44`, 661,859,924 bytes, SHA-256
`cb1a692d03235671e959e81360d7b4d9f44aefadb1f852d6ca6aa17799d5e31f`, MIT) into `geometry_estimation`. That folder's
mapping in the managed runtime is not checked. A pose package needs the SDPose files, whose sizes and licence were not
read.

## 7. Risks and unknowns

- **Adapter generation mismatch (U):** the LTX-2.3 adapter on LTX-2.5 is endorsed only by Lightricks' shipped
  workflow, against its own README's general rule. It is the main reason for stage 0.
- **int8 convrot plus LoRA (U):** not demonstrated anywhere read. If it fails, the bf16 transformer (42 GB) does not
  fit this host's plan, so the result would be no-go for driving video on this card.
- **Single-stage first-and-last-frame on 12 GB (U):** the fallback is the two-stage version.
- **Stock-node parity (U):** the core `LTXVAddGuide` chain is assumed to match the pack's `LTXAddVideoICLoRAGuide`.
  The stock 2.3 template is evidence for the core chain, not for parity on 2.5.
- **Upstream drift:** ComfyUI 0.46.2 is current (2026-11-20); the managed runtime is 0.38.0. Nothing read says a
  later version changes LTX guides, and this plan needs no runtime update.

## 8. Smallest next step that could change the decision

LTX-CONTROL-1's first cold job: one SFW start-and-end pair at 768x1344 x 121 on the stock single-stage graph. It needs
no download. If it fits and arrives at the end image, LTX-CONTROL-1 goes ahead. For driving video, the deciding step is
LTX-CONTROL-2's stage-0 clip after the 654 MB download.


## 9. As built: LTX-CONTROL-1 (2026-11-28)

Owner decision 2026-11-28, word for word: "Build it (Recommended)". Built by Claude Code (Sonnet 5.5) from `origin/main`
`b507ba50`, branch `claude/ltx-flf`. **CPU only: nothing was run, downloaded or started. NOT QUALIFIED.**

### 9.1 What exists

| Piece | Where |
|---|---|
| Workflow `ltx25_distilled_flf_v1` 1.0.0, a new sibling module (the I2V catalog file is unchanged) | `src/video/workflow_catalog_ltx25_flf.py`, registered in `src/video/workflow_catalog.py` |
| Governance | `experimental`; per-job opt-in; `make_video_default` false; never recommended |
| Licence | the I2V ids' typed warning, and the per-job attestation (`LTX25_ATTESTED_IDS` in `src/video/licence_attestation.py`, same sentence and version) |
| Task and mode | declares input `end_anchor` and tag `end_frame_video` (as A14B FLF does), so it is eligible for *Start and end image* (`between_images`) and for nothing else; it appears in the `make_modes` table and in the phone's `end_image` support |
| Picker | tier `default` (an engine of its task, like A14B start and end image), never recommended or preselected |
| End-image crop warning | `video_end_frame_cropped` applies (`src/video/workflow_warnings.py`) |
| Tests | `tests/video/test_ltx25_flf.py`; the registry, controller, governance, digest, picker-tier and make-modes tests list it |

### 9.2 The graph (single stage, from the template)

`UNETLoader`, `CLIPLoader` (`ltxv`), `VAELoader`; `LoadImage` and `LTXVPreprocess` (compression 18) for each of the start and
end images; `CLIPTextEncode` x2 and `LTXVConditioning` (24 fps); `EmptyLTXVLatentVideo` at the frozen target size and frame
count; `LTXVAddGuide` (frame 0, strength 0.7) then `LTXVAddGuide` (frame -1, strength 0.7); `LTXVDualCFGGuider` 1/1 on the
guided conditioning; one `SamplerCustomAdvanced` (`euler_ancestral`, the template's 8-step sigma list); `LTXVCropGuides`;
`VAEDecodeTiled`; `SaveImage` (StableNew encodes the lossless frames). **Left out of the template:** the optional prompt
enhancer (a second Gemma model), the audio branch (it is silent, like the I2V silent id), and the template's two resize nodes
(both images are prepared to the target size at admission). No latent upscaler is loaded, so the I2V upscaler file is not a
dependency.

- **Files:** the transformer, the Gemma 4 12B encoder and the video VAE, the I2V ids' own, pinned by the same digests. No download.
- **Frames and fps:** `LTX25_FRAME_COUNT_POLICY` (8n+1, 25-121, default 121) at 24 fps. The guides take one frame each, so any legal length works.
- **Size:** the start image's shape selects one of the I2V 1.1.0 aspect targets (768x1344, 832x1216, 896x1152, 1024x1024 and the wide mirrors); the end image is prepared to that size with the same transform.
- **Readiness and VRAM guard:** the I2V family's, unchanged (9,500 MiB available to Comfy, RAM advisory, `--disable-pinned-memory`, keep-warm 120 s, history timeout 2400 s). **They are unmeasured for this graph.** Section 3.2 expects the single-stage activation peak to be higher than the I2V's, so the guard may be too low; the GPU check below measures it, and a change is a new version.
- **A deliberate catalog-order guard:** the catalog lists engines alphabetically, so the Start and end image task would have chosen this one over A14B. It declares `operator_projection["not_task_default"]`, which `choose_workflow` honours (as it does `trial_unqualified`), so the task still chooses A14B FLF and this engine is picked only by the operator.

### 9.3 GPU check plan (run 2026-11-29; results in 9.5)

- **Inputs:** 2 to 4 start/end pairs, SFW only, from the owner-labelled set `C:\Users\rob\qual\source_labels\source_labels.json`
  (`stablenew.source-labels.v1`): use only entries with `rating == "sfw"` and `labelled_by == "owner"`, never an unlabelled or
  `nsfw` one, and never the output library without that label. Pair two different images of the same character and size
  (start and end must differ visibly). **Open every image before the first job.**
- **Jobs:** the app's own Start and end image task with this engine, with the per-job licence confirmation, 768x1344 (portrait
  pairs), 121 frames. One cold job and the rest warm. One 896x1152 job only if the first pass.
- **Record:** wall time, peak whole-card VRAM, host commit, and whether the last frame matches the end image (the owner rates).
- **Stop rules:** stop only at an out-of-memory error, a crash or an `nvlddmkm` event; VRAM and host commit are recorded, never stop rules (owner, 2026-11-28). **No retry:** a
  failed job is never rerun with changed settings in the same run. Also stop at the 2400 s history timeout, and stop if the
  first two clips both miss the end image visibly (record it and propose the two-stage version of section 3.3).
- **Decides:** whether the single-stage graph fits 12 GB at these sizes (then the readiness floor becomes a measured, new
  version), and whether the clip arrives at the end image.

### 9.4 Not done

No two-stage version, no middle keyframe, no audio twin (`ltx25_distilled_flf_audio_v1`), no driving-video work (LTX-CONTROL-2).

### 9.5 GPU check results (2026-11-29, overnight): 4 of 4 completed, the last frame reaches the end image; rated 4 of 4 kept

**Owner rating (phone sitting `overnight-start-end`, 2026-11-29):** all four clips (p1 wave, p2 dance, p3 warrior,
p4 turn 896x1152) were rated yes on every question: starts on the start image, ends on the end image, same person,
natural motion, keep.

Owner authorization 2026-11-29 (about 00:35): "When the queue finishes, I authorize you to close StableNew and run all
the waiting tests, runs, and evals." Run after the live queue finished, with StableNew, Forge and the live ComfyUI
closed, by an operator harness (not committed) that calls the tab's own Queue path (`submit_video_workflow_job` with
the end image, the experimental opt-in and the per-job licence confirmation `ltx25-non-explicit-1`), then JobService,
the SQLite queue and `PipelineRunner.run_once`. Code `3efd02c5`, seed 1129, 121 frames at 24 fps. Record-only rules
(`docs/Subsystems/Testing/TESTING_AND_CI.md` section 11d).

**Inputs (SFW, all opened before the first job):** two stock pairs cut from Motion Library Pexels clips (the seated wave
6248328 at 5.0 s and 7.0 s; the dance 4316250 at 5.5 s and 0.5 s), one pair of owner-labelled SFW pictures of the same
character (`stablenew.source-labels.v1`, rating `sfw`, labelled by the owner; two different scenes), and for the
896x1152 job a stock pair from the turning clip 6594703 (0.5 s and 5.0 s).

| Job | Pair | Size | Wall s | Peak VRAM MiB | s at >= 11,800 MiB | Free RAM low GiB | Last frame vs end image (agent check) |
|---|---|---|---:|---:|---:|---:|---|
| p1 (cold) | wave, small change | 768x1344 | 181.7 | 11,849 | 1 | 24.2 | matches |
| p2 (warm) | dance, arm raised | 768x1344 | 145.0 | 11,837 | 1 | 23.8 | matches; natural movement to the pose |
| p3 (warm) | two pictures, two scenes | 768x1344 | 145.5 | 11,777 | 0 | 24.0 | matches, but reached by a dissolve around frame 45 |
| p4 (cold) | turn to camera | 896x1152 | 177.6 | 11,849 | 1 | 24.4 | matches; smooth turn |

- **It fits 12 GB at both sizes** with the I2V family's readiness values. ComfyUI's own time was 148 s cold and
  135 s warm at 768x1344. No out-of-memory error, device loss, `nvlddmkm` event, retry or stop. Peak VRAM sat within
  about 450 MiB of the card's 12,282 MiB for one sample per job.
- **The end-image stop rule did not trigger.** In every clip the first frame matches the start picture and the last
  frame matches the end picture (frame comparison by the agent, not the owner's rating). The p1-p3 frames were checked
  after p3 ran: the three ran in one process (one cold, two warm, as planned), so p3 had run before the check could be
  made. p4 ran only after p1-p3 passed.
- **Not decided here:** whether the motion between the ends is acceptable, above all p3's dissolve between two
  different scenes. That is the owner's rating, so the readiness values are not yet promoted to a measured version.
- **Rating:** sitting `overnight-start-end` (4 items: the start and end pictures beside the clip, five yes/partly/no
  lines). **Not rated** when recorded. The free-RAM figures are on the host's new 48 GB of RAM.

Evidence: `C:\Users\rob\qual\overnight-20261129\runs\20261129T083139Z_a_ltx_flf\` (p1-p3) and
`...\20261129T084047Z_a_ltx_flf\` (p4).

## 10. LTX-CONTROL-2 stage 0 (2026-11-29, overnight): the download and one canny clip; rated, LTX preferred

Owner authorization 2026-11-29 (about 00:35): "When the queue finishes, I authorize you to close StableNew and run all
the waiting tests, runs, and evals." The orchestrator's brief named this stage (download and one clip). StableNew, Forge
and the live ComfyUI were closed.

**Download.** `ltx-2.3-22b-ic-lora-union-control-ref0.5.safetensors` from `Lightricks/LTX-2.3-22b-IC-LoRA-Union-Control`
@ `20a580c8606c06a0988d40375a61309e0fe5893d`: 654,465,352 bytes, SHA-256
`a1b888a87f661d27f08b394ae559e8e1050be33900bcc36a5cdf659e48f88d18`, both matching the section 6 list before the file
was moved from an empty staging folder into the ComfyUI models `loras` folder. Nothing else was downloaded.

**The clip.** As section 6 planned, one hand-built stock-node graph, posted once by a scratch harness (operator tooling,
not committed), not through a catalog id. The managed ComfyUI 0.38.0 was started by the product's own
`ComfyProcessManager` with the LTX-2.5 launch flags (`--disable-pinned-memory`). The graph is the section 9.2
single-stage graph with:

- the end-image guide replaced by `LoraLoaderModelOnly` (the union IC-LoRA at 1.0), `GetICLoRAParameters`, then
  `LoadVideo`, `GetVideoComponents`, `Canny` (0.4/0.8) and `LTXVAddGuide` (frame 0, strength 1, `iclora_parameters`);
- the start image applied with `LTXVImgToVideoInplace` (strength 0.7, as in the I2V stage 1);
- the 8-step distilled sigmas, `LTXVCropGuides`, and 768x1344 x 121 frames at 24 fps, seed 1129.

Inputs, both opened before the run: one owner-labelled SFW picture (a standing character, front view) and 121 frames
(5.04 s) of the SFW Pexels clip 9950683 (a man walking toward the camera), cropped to 9:16 and scaled to 768x1344
losslessly. The licence confirmation (`ltx25-non-explicit-1` wording) is recorded in the run's evidence. Record-only rules.

| Run | Result | Wall s | ComfyUI s | Peak VRAM MiB | s at >= 11,800 MiB | Free RAM low GiB |
|---|---|---:|---:|---:|---:|---:|
| LTX-2.5 + union IC-LoRA, canny, 768x1344 x 121 (cold) | completed, 121 frames | 733.6 | 701 | 11,864 | 470 | 11.75 |
| Comparison: Fun Control 5B Canny 1.1.0, same picture and driver, 49 frames (its maximum) at 480x832 (cold) | completed, 49 frames | 185.4 | 84 | 11,827 | 1 | 17.48 |

- **Feasible on 12 GB, through the int8 transformer.** ComfyUI attached 480 LoRA patches to the int8 convrot model, and
  no LoRA key failed to load, so section 7's "int8 convrot plus LoRA" unknown is answered for this graph. The LTX-2.3
  adapter on LTX-2.5 is used exactly as Lightricks' shipped workflow uses it.
- **It is slow:** 701 s of ComfyUI time, against about 135-148 s for the start-and-end graph at the same size. The card
  stayed at or above 11,800 MiB for 470 s, but nothing failed: no out-of-memory error, device loss, `nvlddmkm` event or
  retry.
- **Whether it follows the driver's motion is the owner's call** (stage 0's second stop rule): blind sitting
  `overnight-canny-drive`, one A/B pair, each clip shown beside the walking driver. The two clips differ in length
  (5 s and 2 s), so the blinding is partial.
- **Owner rating (sheet written 2026-11-29, unblinded 2026-11-30): LTX-2.5 canny preferred on all four points** (looks
  like the source, stable, detail, overall: LTX 4, Fun Control 0, same 0), one pair, no note.
- **Agent observation, sealed until the rating** (frame strips, not a rating): LTX follows the driver's silhouette
  closely, but the start picture's armour and cape dissolve within about 15 frames into a figure dressed like the driver;
  Fun Control also follows the walk and loses the costume (denim jacket, red trousers) with a smeared background. So
  "looks like the source" going to LTX is a relative choice; identity transfer with a costume unlike the driver's clothes
  is the likely weak point of canny driving.
- **Fun Control with a large driver:** the first comparison preparation was refused at admission because Fun Control
  resizes a driver longer than 832 px on its long edge and then refuses the resized copy as not lossless. A copy
  pre-scaled to 476x832 was used. The same pre-scaling was needed in MOTION-354; it is recorded here as a follow-up,
  not changed.
- **Only if the owner rates it worth building** does the LTX-CONTROL-2 CPU package start (section 6). The sitting asked
  which clip was better, not whether to build it, so that decision is still open.

Evidence: `C:\Users\rob\qual\overnight-20261129\runs\20261129T095641Z_e_ltx_canny_stage0\` (`graph.json`,
`evidence.json`, telemetry, the clip and its Canny edges) and `...\20261129T100931Z_e_funcontrol_canny\`.

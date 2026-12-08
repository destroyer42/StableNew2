# EDIT-CAM-RESEARCH: Qwen image editing and Wan camera control

Status: open
Date: 2026-12-07. Covers P5-8 / MODEL-EDIT-800 and CAM-343. Research and plans only: nothing was downloaded,
installed or run, and no backend was contacted. Next action: the owner approves the download list (section 6).

## 0. Recommendations

- **Edit:** compare Qwen-Image-Edit-2511 (Apache-2.0) with the Klein 4B edit baseline. Add Qwen-Image 2.1
  editing as a second arm: its files are already installed, but its licence is non-commercial.
- **Camera:** evaluate Wan2.2 Fun-Camera A14B on core ComfyUI nodes, plus one small orbit LoRA.
- **No custom nodes.** Both recommended paths use nodes already in the pinned managed ComfyUI v0.38.0, so its
  `custom_nodes: none` policy stays.
- **Download:** 54.7 GB (section 6).

Evidence labels: **fact** = read from the repo, the installed files or the upstream page named in section 7;
**inference** and **unknown** are marked. Sizes are bytes from the Hugging Face API unless noted.

## 1. Host

| Item | Value | Source |
|---|---|---|
| GPU | RTX 4070 Ti, 12,282 MiB VRAM | `config/declared_host.json` |
| RAM | 47.8 GiB | same |
| Runtime | managed ComfyUI v0.38.0 `6b747c04`, Python 3.13, torch 2.14 cu130, no custom nodes | `config/managed_comfy_runtime.json` |
| Model root | `E:\Users\rober\ComfyUI\models` (the A1111 folders are also mapped) | `ComfyRuntime\extra_model_paths.yaml` |
| Free disk | E: 97 GiB, D: 152 GiB, C: 932 GiB | directory listing, 2026-12-07 |

**No upstream source read gives a 12 GB measurement for any candidate below.** Fit statements are inference
from file sizes and ComfyUI offloading; the evaluations measure them.

## 2. Qwen image editing

### 2.1 Releases (fact)

- **Qwen-Image-Edit-2511** is the newest dedicated Edit repository in the Qwen organisation (revision
  `6f3ccc0b`, Apache-2.0). No newer "Edit" release was found.
- **Qwen-Image 2.1** (a 7B model, September 2026) edits natively with several reference images. Licence:
  **Qwen Research License, research or evaluation only**; commercial use needs a separate licence. StableNew
  already runs it for text-to-image (`PR-IMG-COMFY-100`).
- Qwen-Image 3.0 appears only as a hosted API in ComfyUI's docs; no open weights were found.

### 2.2 Variants and fit

| Variant | Bytes | VRAM / loader (inference unless marked) |
|---|---:|---|
| 2511 `bf16` | 40,861,031,560 | Too large to be sensible here |
| 2511 `fp8mixed` | 20,533,762,817 | Core loader; offloads to RAM |
| **2511 `int8_convrot` (chosen)** | 20,499,083,824 | Core loader, same quantisation family as the installed 2.1; offloads to RAM |
| 2511 `fp8_e4m3fn_scaled` + fused Lightning (lightx2v repo) | 20.4 to 20.6 GB | Core loader; the step LoRA cannot be switched off |
| 2511 GGUF Q3_K_M / Q4_K_M / Q6_K / Q8_0 (unsloth) | 9.9 / 12.8 / 17.9 / 22.4 GB | **Needs custom node ComfyUI-GGUF**; only Q3 would sit near 12 GB |
| 2.1 `int8_convrot`, base and turbo (**installed**) | 7,256,783,064 each | Model alone fits in VRAM |

Companion files:

| File | Bytes | State | Used by |
|---|---:|---|---|
| `qwen_2.5_vl_7b_fp8_scaled.safetensors` | 9,384,670,680 | **installed** (`text_encoders`) | 2511 (yes, reused: the core 2511 blueprint loads exactly this file) |
| `qwen_image_vae.safetensors` | 253,806,246 | **present** as `stable-diffusion-webui\models\VAE\qwenImage_qwenImageVAE.safetensors` (same size; hash it first) | 2511 |
| `qwen3vl_8b_int8_convrot` | 9,350,798,360 | installed | 2.1 only (it does not use the 2.5-VL encoder) |
| `qwen_image_2.1_vae_bf16` | 675,509,688 | installed | 2.1 only |
| `Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16` (LoRA, Apache-2.0) | 849,608,296 | to download | 2511, 4 steps, CFG 1 |

Licences: Edit-2511, its Comfy repackaging and the Lightning LoRA are Apache-2.0.

### 2.3 Nodes and settings

All core (fact, installed source and blueprint `Image Edit (Qwen 2511).json`): `UNETLoader`,
`CLIPLoader` (type `qwen_image`), `VAELoader`, `FluxKontextImageScale`, `TextEncodeQwenImageEditPlus`
(up to 3 images), `FluxKontextMultiReferenceLatentMethod`, `ModelSamplingAuraFlow` (3.1), `CFGNorm`,
`VAEEncode`, `KSampler` (euler, simple), `VAEDecode`, `LoraLoaderModelOnly`. For 2.1: `TextEncodeQwenImage21`
(up to 16 images) and `QwenImage21Cache`.

Steps/CFG: 2511 uses 40 / 4.0 (model card), 20 / 4.0 (ComfyUI note) or 4 / 1.0 with the Lightning LoRA. The
2.1 base template uses 25 / 1.0, turbo 8 / 1.0.

Community reports, not verified here: identity drift with three references at high CFG on 2511; the 2.1 VAE can
leave a fine checkerboard; 2.1 edits shift when the canvas differs from the first reference's size.

### 2.4 What it must beat: Klein 4B edit

Facts about the baseline (`MODEL_PROFILES.md`, `PR-IMG-115`, `PR-IMG-116`):

- One reference only; two-reference editing fails through the pinned Forge API.
- Fixed Euler/Beta, 4 steps, CFG 1; no negative prompt, LoRA, ADetailer or upscale in edit mode.
- 768x1024 or 1024x1024 only.
- Production smoke: 16.7 s, VRAM peak 9,795 MiB; the jacket-only edit kept face, pose, hands and background.
  Host memory was very tight (on the former 32 GB).
- Reached from the desktop Review tab.

Klein is already fast and good at a simple local edit. Qwen has to win on instruction following, identity and
untouched-area preservation, readable text in the picture, or a second reference. Speed will not be its win.

## 3. Wan camera control

### 3.1 `camera_preset` today (fact)

The Video Workflow tab shows Camera Preset and Camera Strength (default 0.35) only for a workflow that declares
`camera_preset`. **No catalog workflow does**, so it is dead (`VIDEO_PIPELINE.md` sections 5 and 9). Values:
`none, dolly_in, dolly_out, truck_left, truck_right, orbit_left, orbit_right, tilt_up, tilt_down`.
Code: `src/gui/views/video_workflow_sections_v2.py`, `video_workflow_tab_frame_v2.py`,
`src/video/video_workflow_njr_builder.py` (`_normalize_camera_intent`, `camera_intent` in the config),
`video_workflow_intent.py`, `workflow_motion_guidance.py`, `stage_setting_help_v2.py`, and tests including the
synthetic conditioned fixture in `tests/helpers/video_contract_registry.py`. The Motion Library's
`camera_movement` field is separate and unaffected.

### 3.2 Candidates

| Candidate | Files, bytes | Licence | Nodes | Fit on 12 GB (inference) | Verdict |
|---|---|---|---|---|---|
| **Wan2.2 Fun-Camera A14B fp8** (Comfy-Org) | high + low, 15,301,408,048 each | Apache-2.0 | core: `WanCameraEmbedding`, `WanCameraImageToVideo` | Same expert size class as the A14B pair already in use; one expert loaded at a time | **Evaluate** |
| Same, GGUF (QuantStack) | Q4_K_M 10.7 GB, Q8_0 16.4 GB per expert | Apache-2.0 | needs ComfyUI-GGUF | Better headroom | Fallback only |
| **ostris Wan2.2 I2V orbit LoRA** | high + low, 153,453,568 each | Apache-2.0 | core LoRA loader on the installed I2V pair | Negligible extra | **Evaluate** for orbit |
| Wan2.2 Fun-Camera 5B | GGUF Q4_K_M/Q8_0 3.9/5.9 GB | Apache-2.0 (original repo) | core camera node is 16-channel, so likely unusable with 5B | Would fit | Skip |
| Wan2.1 Fun-Camera 1.3B / 14B | 3.2 GB / 33.8 GB | Apache-2.0 | core | 1.3B easy | Skip: older base; 1.3B is a fallback if A14B fails on memory |
| ReCamMaster 1.3B | 2,980,937,432 | weights Apache-2.0 | **custom** WanVideoWrapper | Small | Skip: video-to-video, not image-to-video |
| Uni3C ControlNet | 1,997,314,376 | code Apache-2.0 | **custom** WanVideoWrapper | Unknown | Later, only if free camera paths are wanted |
| Other community camera LoRAs | various | several have **no licence** | core | n/a | Skip |

The ComfyUI Fun-Camera template runs the lightx2v 4-step LoRAs by default and warns this may reduce motion.
It names the `4steps_lora_v1` pair; the installed `rank64_1022` pair is unverified with Fun-Camera. VAE
(`wan_2.1_vae`) and text encoder (`umt5_xxl_fp8`) are installed. Its only published timing is a 24 GB RTX
4090D: about 70 s warm at 640x640, 81 frames, 4 steps.

### 3.3 Mapping to `camera_preset`

The core node offers `Static, Pan Up, Pan Down, Pan Left, Pan Right, Zoom In, Zoom Out, Anti Clockwise (ACW),
ClockWise (CW)`. In its camera matrices the Pan options are pure **translations** (truck and pedestal) and Zoom
is a forward/back translation (a dolly).

| App value | Fun-Camera mapping | Quality of match |
|---|---|---|
| `none` | do not use the camera workflow (or `Static`) | exact |
| `dolly_in` / `dolly_out` | `Zoom In` / `Zoom Out` | good |
| `truck_left` / `truck_right` | `Pan Left` / `Pan Right` | good; direction to be confirmed on screen |
| `tilt_up` / `tilt_down` | `Pan Up` / `Pan Down` | **wrong kind**: a pedestal move, not a rotation. Relabel (`pedestal_up/down`) or drop |
| `orbit_left` / `orbit_right` | no core preset; orbit LoRA with trigger `orbit 360` (the card also shows `orbit 180`), direction by prompt | unknown |
| (none) | roll: `ACW` / `CW` | not offered by the app |

`camera_strength` (0 to 1) would map to the node's `speed` (0 to 10, default 1.0). The curve is unknown; the
sweep in 5.2 sets it. For orbit, strength would be the LoRA strength. If the evaluation passes, the camera
presets need their own workflow spec (a different model from the plain I2V A14B).

## 4. Security

Every ComfyUI custom node is Python that runs at ComfyUI start with the user's full rights. **Neither
recommended path needs one**, and adding one changes the runtime policy, which needs its own owner approval and
review. Neither repository below was audited beyond its top-level `__init__.py` and requirements.

| Repo | Needed for | Pinned head, date | Licence | Import-time behaviour | Requirements |
|---|---|---|---|---|---|
| `city96/ComfyUI-GGUF` | GGUF fallbacks only | `6ea2651e7df66d7585f6ffee804b20e92fb38b8a`, 2026-01-12 | Apache-2.0 | `__init__` imports `.nodes` (arbitrary code; `nodes.py` unread) | `gguf>=0.13.0`, sentencepiece, protobuf |
| `kijai/ComfyUI-WanVideoWrapper` 1.4.8 | ReCamMaster, Uni3C only | `a7439db30bed0c5b5fa437d77ae8a7bb220dfd00`, 2026-11-13 | Apache-2.0 | `__init__` imports about 30 submodules (arbitrary code; submodules unread) | ftfy, accelerate, einops, diffusers, peft, sentencepiece, protobuf, pyloudnorm, gguf, opencv-python, scipy |

Model files: use `.safetensors` only (ReCamMaster's original `.ckpt` is a pickle). Download from the pinned
revisions in section 6, compare each SHA-256 with the repository's published LFS hash, and record it.

## 5. Evaluation plans

Common rules for both:

- Run from the idle-GPU queue only, with the app's job queue empty, on a StableNew-owned runtime. Never probe a
  ComfyUI that is already running.
- Sources: `output\eval_plans\video\vid410_stage_c\images\subject_a.png` and `subject_b.png` (576x1024), and for
  edits two frames from the licensed Pexels originals. Never the output library. Freeze and hash prepared inputs.
- Record per job: wall time, cold or warm, peak VRAM, minimum available RAM and process-tree private peak. No
  soft resource stops; stop on a real failure (OOM, crash, GPU loss).
- One seed per case, shared by all arms. Blind keys stay on the PC.
- **Usable bar (ledger):** one canonical-path run (`NJR -> JobService -> queue -> run_njr`) plus an owner PASS or
  keep. The comparison stage is a qualification harness and does not meet that bar by itself.

### 5.1 Edit (MODEL-EDIT-800)

Stage A, harness, one batch:

- **Inputs:** 4 sources (subject_a, subject_b, two stock frames) prepared once at 768x1024, the same pixels for
  every arm. 3 instructions each: (1) recolour one garment, keep everything else; (2) replace the background;
  (3) add a short readable word to an object. 12 items.
- **Arms:** K = Klein 4B edit (production settings); Q4 = 2511 int8 + Lightning, 4 steps, CFG 1; Q20 = 2511 int8,
  20 steps, CFG 4; Q21 = 2.1 int8 base, 25 steps, CFG 1. 48 images.
- **Extra, not ranked against Klein:** 2 two-reference items (subject_a with subject_b's armour) on Q4 and Q20,
  4 images, sent as a keep/discard choice.
- **Phone:** a ranking sitting (`python -m tools.review_gateway_rating ranking`), one item per source and
  instruction with 4 pictures each, checklist: did what was asked, same person, rest unchanged, text readable.
- **Pass:** one Qwen arm ranks above Klein on at least 8 of 12 items, has no more "same person" failures than
  Klein, completes every job, and its median warm time is at most 3 minutes (proposed limit; owner may change it).
- **Fail:** no Qwen arm meets that, or the same arm fails twice with OOM or a runtime crash. Then Klein stays.
- **Caveat:** the 2511 nodes rescale the reference to about 1 megapixel, so check each Qwen output for shift or
  zoom against the source and note it.

Stage B, only after a pass: an exact edit profile on the `comfyui` image backend (today txt2img only), then an edit
action that uses it, then one canonical run and the owner's keep. The 2026-10-16 audit (P5-8) puts new editing
families after the plugin protocol P4-5; confirm that ordering before stage B. If Q21 wins, the owner must first
decide whether its non-commercial licence is acceptable.

### 5.2 Camera (CAM-343)

Stage A, harness, one batch:

- **Inputs:** subject_a and subject_b, centre-prepared to 480x832; 81 frames at 16 fps; 4 steps with the lightx2v
  LoRAs; one prompt per source that does not mention the camera.
- **Camera arm:** Fun-Camera fp8 with `Zoom In`, `Zoom Out`, `Pan Left`, `Pan Right`, `Pan Up`, `Pan Down`
  at speed 1.0 (12 clips).
- **Control arm:** the installed plain I2V A14B, same inputs, with the move written in the prompt (12 clips).
- **Strength sweep:** `Zoom In` on subject_a at speed 0.5 and 2.0 (2 clips).
- **Orbit:** left and right on both sources, orbit LoRA against prompt-only (8 clips).
- 34 clips; time on this GPU is unknown (inference: a few hours).
- **Phone:** a blind scores sitting (`review_gateway_rating scores`, `clips/` and `sources/`): correct move
  (yes/no), identity kept, overall 1 to 5.
- **Pass, per motion:** correct direction on both sources, correct-move beats the prompt-only control, and overall
  is not more than 0.5 points below the control on average.
- **Fail (delete the field):** fewer than two of dolly in, dolly out, truck left and truck right pass, or the
  camera model cannot complete the 81-frame case. Delete the dead field and its tab controls, builder
  normalisation, help text and tests in one scoped change, keeping stored records loadable.

Stage B, only after a pass: a catalog workflow (experimental) declaring `camera_preset`, offering **only the
motions that passed**, then one canonical run and the owner's keep.

## 6. Download list for owner approval

| # | File | Bytes | Licence | Destination under `E:\Users\rober\ComfyUI\models` | Source (repository at pinned revision) |
|---|---|---:|---|---|---|
| 1 | `qwen_image_edit_2511_int8_convrot.safetensors` | 20,499,083,824 | Apache-2.0 | `diffusion_models` | [Comfy-Org/Qwen-Image-Edit_ComfyUI](https://huggingface.co/Comfy-Org/Qwen-Image-Edit_ComfyUI/resolve/f68ace85e60b4a02a323e394253731947657b7d2/split_files/diffusion_models/qwen_image_edit_2511_int8_convrot.safetensors) |
| 2 | `Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors` | 849,608,296 | Apache-2.0 | `loras` | [lightx2v/Qwen-Image-Edit-2511-Lightning](https://huggingface.co/lightx2v/Qwen-Image-Edit-2511-Lightning/resolve/107d238d68b8387e32843d0b4a2e24ceb0d3ad86/Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors) |
| 3 | `wan2.2_fun_camera_high_noise_14B_fp8_scaled.safetensors` | 15,301,408,048 | Apache-2.0 | `diffusion_models` | [Comfy-Org/Wan_2.2_ComfyUI_Repackaged](https://huggingface.co/Comfy-Org/Wan_2.2_ComfyUI_Repackaged/resolve/5df3a4a3ed0628002308022198249dbbbd045d09/split_files/diffusion_models/wan2.2_fun_camera_high_noise_14B_fp8_scaled.safetensors) |
| 4 | `wan2.2_fun_camera_low_noise_14B_fp8_scaled.safetensors` | 15,301,408,048 | Apache-2.0 | `diffusion_models` | [same](https://huggingface.co/Comfy-Org/Wan_2.2_ComfyUI_Repackaged/resolve/5df3a4a3ed0628002308022198249dbbbd045d09/split_files/diffusion_models/wan2.2_fun_camera_low_noise_14B_fp8_scaled.safetensors) |
| 5 | `wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors` | 1,226,977,424 | Apache-2.0 | `loras` | [same](https://huggingface.co/Comfy-Org/Wan_2.2_ComfyUI_Repackaged/resolve/5df3a4a3ed0628002308022198249dbbbd045d09/split_files/loras/wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors) |
| 6 | `wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors` | 1,226,977,424 | Apache-2.0 | `loras` | [same](https://huggingface.co/Comfy-Org/Wan_2.2_ComfyUI_Repackaged/resolve/5df3a4a3ed0628002308022198249dbbbd045d09/split_files/loras/wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors) |
| 7 | `wan22_14b_i2v_orbit_high_noise.safetensors` | 153,453,568 | Apache-2.0 | `loras` | [ostris/wan22_i2v_14b_orbit_shot_lora](https://huggingface.co/ostris/wan22_i2v_14b_orbit_shot_lora/resolve/7b637fe0079bbf4ac0f977ff2c58971b8835b9c7/wan22_14b_i2v_orbit_high_noise.safetensors) |
| 8 | `wan22_14b_i2v_orbit_low_noise.safetensors` | 153,453,568 | Apache-2.0 | `loras` | [same](https://huggingface.co/ostris/wan22_i2v_14b_orbit_shot_lora/resolve/7b637fe0079bbf4ac0f977ff2c58971b8835b9c7/wan22_14b_i2v_orbit_low_noise.safetensors) |

**Total: 54,712,370,200 bytes (54.7 GB, 51.0 GiB).** Edit items 1 and 2: 21.3 GB. Camera items 3 to 8: 33.4 GB.
E: has 97 GiB free, so all of it fits and leaves about 46 GiB. No VAE or encoder download is needed. The URLs
were assembled from the API listings and revisions and have not been requested; the download step verifies them.

## 7. Sources

- Repository and installed runtime: the files named above; `comfy_extras/nodes_qwen.py`, `nodes_wan.py`,
  `nodes_camera_trajectory.py` and `blueprints/` in the managed ComfyUI source.
- Hugging Face: [Qwen-Image-2.1](https://huggingface.co/Qwen/Qwen-Image-2.1),
  [Qwen-Image-Edit-2511](https://huggingface.co/Qwen/Qwen-Image-Edit-2511),
  [Comfy-Org/Qwen-Image-2.1](https://huggingface.co/Comfy-Org/Qwen-Image-2.1),
  [unsloth GGUF](https://huggingface.co/unsloth/Qwen-Image-Edit-2511-GGUF),
  [QuantStack Fun-Camera GGUF](https://huggingface.co/QuantStack/Wan2.2-Fun-A14B-Control-Camera-GGUF),
  [alibaba-pai Fun-Camera A14B](https://huggingface.co/alibaba-pai/Wan2.2-Fun-A14B-Control-Camera),
  [ostris orbit LoRA](https://huggingface.co/ostris/wan22_i2v_14b_orbit_shot_lora), model API listings.
- ComfyUI docs: [Qwen-Image-Edit 2511](https://docs.comfy.org/tutorials/image/qwen/qwen-image-edit-2511),
  [Wan2.2 Fun-Camera](https://docs.comfy.org/tutorials/video/wan/wan2-2-fun-camera).
- GitHub: [ComfyUI-GGUF](https://github.com/city96/ComfyUI-GGUF),
  [WanVideoWrapper](https://github.com/kijai/ComfyUI-WanVideoWrapper),
  [ReCamMaster](https://github.com/KwaiVGI/ReCamMaster), [Uni3C](https://github.com/alibaba-damo-academy/Uni3C).

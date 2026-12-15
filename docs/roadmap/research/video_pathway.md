# StableNew video pathway: research and recommendations

Research of 13 December 2026. A dated record: [ROADMAP.md](../ROADMAP.md) has the current state.

## Ranked recommendations

No new open model beats Wan 2.2 A14B on a 12 GB card. The best gains come from four places: a current ComfyUI, a better step schedule, an anchored Continue built as our own node, and core nodes StableNew has never used.

Gain figures come from the sources in section 3 and are not measured on this PC. Effort and risk are my estimates. Implement means build it into the product now. Test means an A/B run with little or no code. Pilot means new capability: a build plus a blind rating.

| # | Recommendation | Mark | Expected gain | Effort | Risk | Depends on | Own node? |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | Upgrade the managed ComfyUI from v0.38.0 to a current release (master reads v0.48.0) and re-baseline | Implement | Fixes fp8 fast compute silently running as bf16 (v0.44). Holds decoded frames once, not twice (v0.45). Lower-memory SeedVR2. Opens RelayVSR and Deflicker | Medium: new runtime contract, constraints file and workflow versions | Medium: graph regressions until the canaries pass | Nothing | No |
| 2 | Turn pinned memory back on, after item 1 | Test | Comfy says 10 to 50% faster sampling when weights spill to RAM, measured on a 4070 Ti at PCIe 4.0 | Small: one launch flag, A/B in the direct runner | Medium: pinning once took a 32 GB host to 98% commit and lost the GPU | 1, direct runner | No |
| 3 | Motion schedule: 2 high-noise steps without the distill LoRA at CFG about 3, then the distilled steps | Test | Counters the slow, small motion of the 4-step distill | Small: stock sampler split, a new workflow version | Low: those steps cost about twice as much each | Nothing | No |
| 4 | lightx2v 260412 distill against today's 1022 LoRA | Test | Sharper detail (lightx2v's claim); more motion (a third party's claim) | Small: one LoRA file for the extracted version, about 30 GB for the 720p experts | Low | Run with 3 | No |
| 5 | SVI 2.0 Pro anchored Continue for clips and sequences | Pilot | Every segment is conditioned on the original picture plus the last latents, with no decode and re-encode between segments. It targets CONT-6, where no method passed | Medium: a node of about 50 lines plus latent hand-off in the sequence executor | Medium: still camera, colour drift, distill strength | Best after 3 | Yes |
| 6 | Core context windows with `retain_first_frame` for 161 to 241 frame single clips | Test | Fewer loops and less drift past 81 frames | Small: stock node, a new workflow version | Medium: time grows with each window; no measured Wan 2.2 I2V results | Nothing | No (RIFLEx node optional) |
| 7 | MAGREF reference-to-video as the start of any segment | Test | Identity score 0.595 against Phantom 0.492 in its paper | Medium: about 16 GB fp8 download, a reference canvas | Medium: Wan 2.1 motion; licence not shown on the model page | Nothing | Optional |
| 8 | Character LoRA pilot on the low-noise expert (already planned) | Pilot | One character held across clips and prompts | Medium: trainer contract; musubi rates image-only training at 12 GB | Medium: the distill LoRA may wash out the face | Your TRAIN-0 gate | No |
| 9 | Video face detailer: track, crop, low-denoise pass, paste back | Pilot | Repairs a drifted face in a finished clip | Medium to high | Medium: seams and flicker at the paste | Best with 8 | Yes |
| 10 | Time-to-Move: drag a subject or the camera on the existing A14B | Pilot | Directed motion with no new weights | Medium: a node plus a rough drag-video maker | Medium: untested with 4-step distills | Nothing | Yes |
| 11 | Run CAM-343 with Fun Camera, and add Uni3C, which is already in core | Test | Pans, zooms and free camera paths | Medium: 32 GB download already listed | Medium: heavy offload on 12 GB | 3 | No |
| 12 | Wan-Move point-track control through the core `WanMoveTrackToVideo` node | Pilot | Drawn paths for subjects; FVD 83.5 against Tora 100.4 in its paper | Medium: weights plus a track editor in StableNew | Low to medium | Nothing | No (UI work) |
| 13 | RelayVSR against SeedVR2 for upscaling; FILM against RIFE; Deflicker | Test | RelayVSR: 29 to 36 fps at 1080p against SeedVR2 0.79 fps (paper, A100) | Small after 1 | Low: its 13.8 GB peak may not fit 12 GB | 1 | No |
| 14 | StoryMem memory frames for multi-shot sequences | Pilot, later | Purpose-built cross-shot character memory | High: port of a wrapper node | Medium; licence is non-commercial | Result of 5 | Yes |
| 15 | torch.compile on the A14B | Test, low | Unmeasured | Small | Recompiles on every LoRA change | 1 | No |

Already in progress, so not listed: POSE-CACHE-64, WARM-FAMILY-64, and the direct-runner checks for LTX, TI2V keep-warm and pinned memory.

## Where the video pathway stands

StableNew runs one tuned engine well and has hit a wall on identity across clips. Read from `main` at 2b027ed (13 Dec 2026) and this chat's 64 GB notes.

- **Hardware:** RTX 4070 Ti with 12,282 MiB VRAM, 63.8 GiB RAM, PCIe Gen4 x16. The A14B experts spill to system RAM.
- **Runtime:** managed ComfyUI v0.38.0 (Torch 2.14 cu130), launched with `--disable-pinned-memory`. The contract says `custom_nodes: none`.
- **Default engine:** Wan 2.2 I2V-A14B, lightx2v 4-step LoRA (1022), Comfy Kitchen attention. A warm 81-frame 480p clip takes 77 s, a cold one 129 s (13 Dec).
- **Other engines:** Wan-Animate-2 at 121 frames (best driven option in blind rating), TI2V-5B, Fun Control 5B, LTX-2.5 (explicit content barred by its licence), SVI 2.0 (ranked last, ghosting).
- **Identity:** a last-frame Continue lost the person in 8 of 8 (CONT-3). In CONT-6 (12 Dec, 57 jobs) no method passed: today's Continue, a face redraw and a held-frames hand-off all fell short on joins. You rejected ending on the original pose (CONT-4 approach 1).
- **Owned nodes already exist in tests:** CONT-5 and CONT-6 loaded a StableNew node (`stablenew_hold_frames.py`) through a private paths file. That is the pattern to grow into a pinned, hashed allow-list.
- **Camera:** CAM-343 is planned and not run.

One repo document is out of date. EDIT-CAM-RESEARCH says Uni3C needs WanVideoWrapper, but core v0.38.0 already ships it in `nodes_model_patch.py`. Phantom, Wan-Move (`WanMoveTrackToVideo`), Fun Camera, SCAIL and context windows with `retain_first_frame` are in v0.38.0 too. I checked each in the source at the pinned revision.

## Evidence by area

Each finding names its source. Where only a blog or forum gives a figure, it says so.

### Speed and runtime

- **ComfyUI upgrade (items 1, 2).** The [official changelog](https://docs.comfy.org/changelog) and [releases](https://github.com/comfyanonymous/ComfyUI/releases) list, after v0.38.0:
  - v0.40: Kitchen attention for more models, settable per layer.
  - v0.43: comfy-aimdo 0.6.0 and offload-stream fixes.
  - v0.44: fp8\_e4m3fn\_fast no longer falls back to bf16 compute under dynamic VRAM.
  - v0.45: video nodes hold decoded frames once instead of twice; SeedVR2 VAE slices adapt to free memory; RelayVSR support.
  - v0.46: Video Deflicker, faster RAFT optical flow, a torch.compile fix.
  - Core `comfyui_version.py` on master reads 0.48.0 (read 13 Dec).
- **Pinned memory (item 2).** Comfy's [NVIDIA optimisations post](https://blog.comfy.org/p/new-comfyui-optimizations-for-nvidia) gives 10 to 50% faster sampling from async offload plus pinned memory when weights spill, on a 4070 Ti at PCIe 4.0 x16. StableNew turned pinning off after PR-VID-184R at 32 GB, before the 64 GB upgrade and before aimdo 0.6.
- **SageAttention:** still unofficial Windows wheels, none found for Torch 2.14 cu130 on Python 3.13 ([Windows wheels](https://huggingface.co/ussoewwin/Sage-Attention-for-Windows), [build issue](https://github.com/thu-ml/SageAttention/issues/319)). Kitchen attention already gave 27%.
- **Host RAM:** with 64 GB, two fp8 experts (about 15 GB each) fit, so no GGUF loader or block-swap node is needed. GGUF Q6 per expert is 12 GB ([QuantStack](https://huggingface.co/QuantStack/Wan2.2-I2V-A14B-GGUF/tree/main/LowNoise)) if RAM ever binds again.

### Motion

- **Slow motion is a known distill problem with no official fix.** lightx2v promised a better version in a [Sep 2025 thread](https://huggingface.co/lightx2v/Wan2.2-Lightning/discussions/26); none shipped.
- **3-sampler schedule (item 3):** high-noise without the LoRA at CFG about 3 for 2 steps, then high-noise with it, then low-noise. This is from a [Civitai article](https://civitai.com/articles/33809/intermediate-understanding-of-video-generation-with-wan22-lightx2v-and-svipro) (forum level). The same first-step CFG idea is in [Wan22-FastMix](https://huggingface.co/Zuntan/Wan22-FastMix). It runs on stock `KSamplerAdvanced` nodes.
- **260412 distill (item 4):** the newest lightx2v I2V release, 12 Apr 2026, trained on 720p ([Distill-Models](https://huggingface.co/lightx2v/Wan2.2-Distill-Models)). Its card claims detail, not motion. A rank-128 LoRA extracted from it is in [rzgar's Slow-Mo Fix](https://huggingface.co/rzgar/Wan2.2_I2V_LightX2V_Slow-Mo_Fix) (Apache 2.0); its motion claim is the author's own.
- **Normalized Attention Guidance** is a core node and would give negative prompts at CFG 1. Its effect on Wan is unconfirmed, so it rides along with item 3.

### Length and continuity

- **SVI 2.0 Pro (item 5).** [vita-epfl/Stable-Video-Infinity](https://github.com/vita-epfl/Stable-Video-Infinity), MIT, Pro released 26 Dec 2025. The 2.0 LoRAs you rated last were run through stock `ref_pad_image`. Pro instead feeds the anchor latent plus the previous segment's last latents straight in, with no VAE round trip.
  - I read the KJNodes `WanImageToVideoSVIPro` source ([nodes.py](https://raw.githubusercontent.com/kijai/ComfyUI-KJNodes/main/nodes/nodes.py), line 3162): it concatenates anchor latent, motion latents and zero padding, masks only latent frame 0, and returns an empty latent.
  - Community notes ([wanx-troopers SVI page](https://wanx-troopers.github.io/svi.html)) report a still camera, colour "burnout" over several hops, and better motion with less distill on high-noise. The repo itself advises lighter lightx2v use.
- **Context windows (item 6).** Core `WanContextWindowsManual` has `retain_first_frame`, which keeps the start picture in every window. I confirmed it in v0.38.0's `nodes_context_windows.py`. No one has published Wan 2.2 I2V results.
- **RIFLEx** ([arXiv 2502.15894](https://arxiv.org/abs/2502.15894)) lowers one temporal frequency to stop looping at twice the length. Training-free, a small model patch.
- **StoryMem (item 14).** A LoRA on Wan 2.2 I2V-A14B that conditions each shot on keyframes from earlier shots ([model card](https://huggingface.co/Kevin-thu/StoryMem), CC BY-NC 4.0). ComfyUI support is in custom packs only.

### Identity

- **MAGREF (item 7)** is a Wan 2.1 I2V-14B fine-tune with no architecture change, so it runs through the standard I2V path ([paper](https://arxiv.org/html/2505.23742v2), [weights](https://huggingface.co/MAGREF-Video/MAGREF/tree/main)). Identity score: 0.595 single subject, against Phantom 0.492 and VACE 0.577 in the paper's own table.
- **Stand-In** (153M adapter, Apache 2.0) scores FaceSim 0.724 in [its own paper](https://arxiv.org/html/2508.07901v4) but 54.4 against Phantom's 65.7 in an [independent protocol](https://arxiv.org/html/2610.11023v1). It is Wan 2.1 T2V only, so it is a later owned-node candidate, not a first pilot.
- **Training (item 8).** [musubi-tuner's Wan docs](https://github.com/kohya-ss/musubi-tuner/blob/main/docs/wan.md) rate image-only training at 12 GB or more. Train one expert at a time with block swap and fp8; the low-noise timestep range is 0 to 900. Training both experts at once needs more RAM than this PC has.
- **Distill and character LoRA.** [IPRO](https://ipro-alimama.github.io) reward-tunes only the A14B low-noise expert on a distilled model and lifts FaceSim from 0.578 to 0.694. That is the one primary source showing identity training on a distilled A14B works. The "distill hides the face" report remains an anecdote.
- **Face detailer (item 9).** A [published Wan 2.2 workflow](https://huggingface.co/datasets/Cseti/ComfyUI-Workflows/blob/4b08641c5946b18911db27adc9241c93c23cce69/wan/2.2/face-detailer/README.md) tracks the face, crops it and re-runs the low-noise expert on the crop. It needs six custom packs, which an owned node would replace.

### Camera and trajectory control

- **Fun Camera (item 11):** core `WanCameraEmbedding` with pan, zoom and static presets. Comfy's figure is about 71 s at 640x640x81 with the 4-step LoRA on a 24 GB card; its docs warn the LoRA reduces motion ([tutorial](https://docs.comfy.org/tutorials/video/wan/wan2-2-fun-camera.md)).
- **Uni3C (item 11):** a camera ControlNet in core, working across Wan 2.1 and 2.2 I2V ([PR 14946](https://github.com/Comfy-Org/ComfyUI/pull/14946)). It needs a rendered camera-move video as input.
- **Wan-Move (item 12):** a Wan 2.1 I2V-14B fine-tune driven by point tracks; FID 12.2 and FVD 83.5 against Tora's 22.5 and 100.4 ([paper](https://arxiv.org/html/2512.08765v1), [ComfyUI tutorial](https://docs.comfy.org/tutorials/video/wan/wan-move.md)). The repo's MOTION-430 note that sparse tracks miss head turns still holds.
- **Time-to-Move (item 10):** training-free; a rough cut-and-drag video plus a mask, with less noise inside the mask early on. Shown on Wan 2.2 ([project page](https://time-to-move.github.io), ICLR 2026). Not in core.

### Upscaling and smoothing

- **RelayVSR (item 13):** Wan 2.2 TI2V-5B makes keyframes and a 31.9M-parameter network fills the rest. 29 to 36 fps at 1080p with a 13.8 GB peak on an A100, and preferred over SeedVR2 by 12 raters ([paper](https://arxiv.org/pdf/2609.37850)). Core nodes `RelayVSRConditioning` and `VSRDecode` arrived after v0.38.0.
- **FILM** has been core beside RIFE since v0.20 ([frame interpolation docs](https://docs.comfy.org/tutorials/utility/frame-interpolation)). GIMM-VFI is still custom-pack only.

## Custom nodes worth building

Five owned nodes cover every pilot that needs one. Most core features StableNew might want are already in v0.38.0, so nodes are needed only for the ideas below.

| Node | What it does | For | Size (estimate) |
| --- | --- | --- | --- |
| `StableNewSVIProConditioning` | Takes the anchor latent (the original picture, encoded once), the last N latent frames of the previous segment and a length. Builds the concat latent (anchor, motion latents, zero padding), a mask with only latent frame 0 at 0, and an empty latent. An optional `motion_gain` input to test. | Item 5 | About 50 lines |
| `StableNewRiflexPatch` | Patches the Wan temporal rotary embedding to lower one frequency (k about 6) when the frame count exceeds what the model was trained on. | Item 6 | About 30 lines |
| `StableNewTimeToMove` | Encodes a rough drag video and a mask, noises the video to two levels, and during the early steps blends the denoised latent with the drag latent: stronger inside the mask, weaker outside. | Item 10 | A sampler-side patch, about 150 lines |
| `StableNewFaceDetail` (two or three nodes) | Tracks the face across frames with core MediaPipe detection, smooths a fixed-size crop box, runs a low-denoise pass of the low-noise expert on the crop with the character LoRA, and pastes it back with a feathered mask. | Item 9 | A few hundred lines |
| `StableNewStoryMemLatents` | Encodes chosen keyframes from earlier shots, prepends them as memory frames with the model's memory position offset, and drops them after sampling. StableNew picks the keyframes in Python. | Item 14 | Port of the wrapper logic, unread so far |

A small reference-canvas composer for MAGREF (item 7) can stay in StableNew's own Python, since it only lays out pictures and a mask before upload.

### How owned nodes could fit the runtime contract

- Keep each node in the repo (for example `comfy_nodes/stablenew/`), one file per node, with tests that run the node's maths on CPU against ComfyUI's sampler code, as CONT-5 did.
- Change `custom_nodes.policy` in `config/managed_comfy_runtime.json` from `none` to an allow-list of owned files, each pinned by SHA-256. The verifier then refuses any other file, as it does today.
- Have each workflow spec declare the node it needs, so `ComfyDependencyProbe` names a missing or changed node before dispatch.
- Vendor no third-party pack. Write each node from the method's own paper and code, with the source and licence in the file header. SVI is MIT and Time-to-Move is Apache 2.0. KJNodes is GPL-3.0, like ComfyUI itself, so read it to check behaviour but don't copy it into a repo that stays all rights reserved.

## Ruled out and why

| Option | Why not now | What would change that |
| --- | --- | --- |
| MiniMax H3 (33B, top open-weight model on one leaderboard) | Its [model card](https://huggingface.co/MiniMaxAI/MiniMax-H3) gates access by region, and blogs say the licence excludes the US. The card says suspected pornographic content may be blocked. About 7 times slower than Wan on 12 GB (blog figure). | You confirm the licence allows your use |
| Wan 2.6, 2.7, 3.0 | API only; no open Wan base after 2.2 | An open release |
| New LTX base | No LTX-2.5 point release since 9 Sep ([card](https://huggingface.co/Lightricks/LTX-2.5)); the licence bars explicit content | Nothing; keep LTX as the SFW option and take its new DFR template with item 1 |
| HoloCine multi-shot | Text-to-video only, CC BY-NC-SA ([repo](https://github.com/yihao-meng/HoloCine)) | An I2V release |
| Krea Realtime, LongLive, Rolling Forcing, Self-Forcing | Text-to-video or 1.3B to 5B bases; none is an A14B I2V drop-in. LongLive 2.0 on TI2V-5B is the one to watch | ComfyUI support for LongLive 2.0 |
| LongCat-Video, FramePack, Pusa | A second model family, unreleased, or T2V with its own scheduler | Measured I2V results |
| TurboDiffusion, LightWan2.2 (NVFP4) | Need their own runtime or Blackwell FP4; no ComfyUI path | A ComfyUI port that runs on Ada |
| SageAttention 2 or 3 | No wheel for Torch 2.14 cu130 on Python 3.13 found; Kitchen attention already gave 27% | An official Windows build |
| Radial or sparse attention | Gains shrink at 81 frames; tested on other models and H100s | Revisit if item 6 makes 161+ frames the norm |
| GGUF loader, block-swap node, MultiGPU | 64 GB fits two fp8 experts; core dynamic VRAM does block swap; MultiGPU was archived on 30 Sep 2026 | RAM pressure returns |
| Single merged expert (Rapid AllInOne) | Drops the high-noise expert, which drives motion; its author marks it deprecated | Nothing |
| Lynx, BindWeave, SkyReels-V3 R2V | Lynx roughly doubles memory; BindWeave needs a language model and scores below VACE; SkyReels needs its own runner | A ComfyUI-core port |
| Phantom | Text-to-video, so it can't continue from a frame, and it scores below MAGREF | Nothing |
| FlashVSR | Its authors warn ports lose quality without their sparse attention; RTX 40 support unknown | RelayVSR fails item 13 |
| HuMo, InfiniteTalk | Need audio | You want talking clips |
| Face swapping and replacement modes on real people | Out of scope | Nothing |

## Suggested order

Start with wave 1: it needs no new model or node, and every later number depends on it.

&#91;embedded content: suggested order · 4 waves, 3 gates\]

- **Wave 1** is runtime and settings work. Item 1 changes the managed install, so it follows the PR-COMFY-RUNTIME procedure: new contract, constraints, re-pinned workflow versions, canary clips. Items 2 to 4 then run as one A/B sitting on the same sources.
- **Wave 2** carries the first owned node. Rate SVI Pro against today's Continue on the CONT-6 cases with CONT-6's pass marks, so the result compares directly.
- **Wave 3** waits on your TRAIN-0 gate for item 8. MAGREF (item 7) can run before it, since it needs only a download.
- **Wave 4** items are independent of each other; pick by what you want to make next. StoryMem (item 14) only makes sense if wave 2 shows the anchored Continue still drifts across shots.

## Work packages for the audit orchestrator

The 15 recommendations are now 23 work packages, VIDEO-01 to VIDEO-15, each one worker's worth, in the format the audit orchestrator already uses. Numbers follow the report's items: VIDEO-05 is item 5. VIDEO-04 is the shared path for our own nodes. StoryMem (item 14) is held until the SVI Pro screen reports. The paste-ready prompts, the shared rules block and the overlap notes are in the project file stablenew/video-pathway/work-packages.md.

| Wave | Packages | Gate at the end |
| --- | --- | --- |
| 1. Runtime and motion | 01 runtime contract, 02 canaries and promotion, 03A and 03B motion arms and rating, 04 owned-node path, 15 torch.compile | Every canary passes on the new ComfyUI |
| 2. Continue and length | 05A SVI Pro node, 05B identity screen, 05C Continue, 05D sequences; 06A and 06B long clips; 13A and 13B RelayVSR, FILM and Deflicker | SVI Pro beats today's Continue on the CONT-6 cases by CONT-6's own pass marks |
| 3. Identity | 07A and 07B MAGREF, 08 distill A/B in the character LoRA pilot, 09A and 09B face detailer | One method holds the face in your blind rating |
| 4. Control | 10A and 10B Time-to-Move, 11 CAM-343 plus Uni3C, 12 Wan-Move design | None; each is its own pick |

- **Suggested start:** VIDEO-01 and VIDEO-03A side by side, then VIDEO-04 once 01 merges.
- **Models:** Sonnet 5.5 for most packages, high effort for coding and medium for PC runs. Opus 5.5 high with a verify-change pass for the three risky ones: 04 (custom node policy), 05C and 05D (latent hand-off and replay). No extra high effort.
- **Merge:** you review 01, 04, 05A, 05C, 05D, 09A and 10A. Experimental arms with defaults unchanged merge under the standing rule. PC runs open no PR.
- **Your yes is needed for:** promoting the new runtime on your PC (02); each download (260412 LoRAs, SVI Pro LoRAs, MAGREF about 16 GB after a licence check, Fun Camera about 32 GB, RelayVSR); going ahead after gate 2 (05C); your TRAIN-0 gate (08); and any change to a default.
- **Ratings:** every PC run that needs your judgment registers one blind sitting, so it lands in the phone's To Rate tab.

## Sources

Research only: nothing was downloaded, run or changed in the repo. Pages read 13 Dec 2026; several came as stored copies from September to December 2026. I checked the core node claims in ComfyUI's source at v0.38.0 (`6b747c04`) and on master. No figure here was measured on your PC.

**Repo** (`destroyer42/StableNew2` at 2b027ed): `STATUS.md`, `config/managed_comfy_runtime.json`, `docs/Subsystems/Video/VIDEO_PIPELINE.md`, `docs/work_packages/CONT-4_continue_returns_to_original_picture.md` (CONT-5, CONT-6), `CAM-343_camera_control_evaluation.md`, `docs/research/EDIT-CAM-RESEARCH_qwen_edit_and_wan_camera.md`, `tools/qualification/cont5_identity/README.md`, and this chat's `video_64gb_plan.md` and `video_64gb_rebaseline_results.md`.

**ComfyUI and nodes**

- [ComfyUI changelog](https://docs.comfy.org/changelog), [releases](https://github.com/comfyanonymous/ComfyUI/releases), [nodes\_wan.py](https://raw.githubusercontent.com/comfyanonymous/ComfyUI/master/comfy_extras/nodes_wan.py), [nodes\_context\_windows.py](https://raw.githubusercontent.com/comfyanonymous/ComfyUI/master/comfy_extras/nodes_context_windows.py)
- [Comfy: NVIDIA optimisations](https://blog.comfy.org/p/new-comfyui-optimizations-for-nvidia), [Comfy: dynamic VRAM](https://blog.comfy.org/p/dynamic-vram-in-comfyui-saving-local), [Wan-Animate-2 in core](https://blog.comfy.org/p/wan-animate-2-is-now-available-in)
- [Uni3C in core, PR 14946](https://github.com/Comfy-Org/ComfyUI/pull/14946), [Fun Camera tutorial](https://docs.comfy.org/tutorials/video/wan/wan2-2-fun-camera.md), [Wan-Move tutorial](https://docs.comfy.org/tutorials/video/wan/wan-move.md), [frame interpolation](https://docs.comfy.org/tutorials/utility/frame-interpolation)
- [KJNodes source](https://raw.githubusercontent.com/kijai/ComfyUI-KJNodes/main/nodes/nodes.py), [WanVideoWrapper](https://github.com/kijai/ComfyUI-WanVideoWrapper), [ComfyUI-MultiGPU](https://github.com/pollockjj/ComfyUI-MultiGPU)

**Models, distills and methods**

- [lightx2v Distill-Models](https://huggingface.co/lightx2v/Wan2.2-Distill-Models), [Distill-Loras](https://huggingface.co/lightx2v/Wan2.2-Distill-Loras), [Lightning thread on slow motion](https://huggingface.co/lightx2v/Wan2.2-Lightning/discussions/26), [Slow-Mo Fix LoRA](https://huggingface.co/rzgar/Wan2.2_I2V_LightX2V_Slow-Mo_Fix), [Wan22-FastMix](https://huggingface.co/Zuntan/Wan22-FastMix), [Civitai 3-sampler article](https://civitai.com/articles/33809/intermediate-understanding-of-video-generation-with-wan22-lightx2v-and-svipro) (forum level)
- [Stable Video Infinity](https://github.com/vita-epfl/Stable-Video-Infinity), [wanx-troopers SVI notes](https://wanx-troopers.github.io/svi.html) and [extension notes](https://wanx-troopers.github.io/extensions.html) (community), [RIFLEx](https://arxiv.org/abs/2502.15894), [StoryMem](https://huggingface.co/Kevin-thu/StoryMem), [HoloCine](https://github.com/yihao-meng/HoloCine), [LongLive](https://github.com/nvlabs/longlive), [Krea Realtime](https://www.krea.ai/blog/krea-realtime-14b), [LongCat-Video](https://huggingface.co/meituan-longcat/LongCat-Video)
- [MAGREF paper](https://arxiv.org/html/2505.23742v2) and [weights](https://huggingface.co/MAGREF-Video/MAGREF/tree/main), [Stand-In paper](https://arxiv.org/html/2508.07901v4), [expression-diverse identity study](https://arxiv.org/html/2610.11023v1), [IPRO](https://ipro-alimama.github.io), [Lynx](https://huggingface.co/ByteDance/Lynx), [BindWeave](https://huggingface.co/ByteDance/BindWeave), [SkyReels-V3](https://huggingface.co/Skywork/SkyReels-V3-V2V-14B), [musubi-tuner Wan docs](https://github.com/kohya-ss/musubi-tuner/blob/main/docs/wan.md), [Wan 2.2 face detailer workflow](https://huggingface.co/datasets/Cseti/ComfyUI-Workflows/blob/4b08641c5946b18911db27adc9241c93c23cce69/wan/2.2/face-detailer/README.md)
- [Wan-Move paper](https://arxiv.org/html/2512.08765v1), [Time-to-Move](https://time-to-move.github.io), [LTX IC-LoRA adapters](https://docs.ltx.io/open-source-model/integration-tools/ic-lo-ra-adapters)
- [RelayVSR paper](https://arxiv.org/pdf/2609.37850), [FlashVSR](https://github.com/OpenImagingLab/FlashVSR)
- [MiniMax H3](https://huggingface.co/MiniMaxAI/MiniMax-H3), [LTX-2.5](https://huggingface.co/Lightricks/LTX-2.5), [TurboDiffusion](https://arxiv.org/html/2512.16093v1), [LightWan2.2](https://huggingface.co/lightx2v/LightWan2.2-A14B), [Wan 2.2 GGUF](https://huggingface.co/QuantStack/Wan2.2-I2V-A14B-GGUF/tree/main/LowNoise), [Rapid AllInOne](https://huggingface.co/imsun/WAN2.2-14B-Rapid-AllInOne), [Radial Attention](https://hanlab.mit.edu/blog/radial-attention)
- [SageAttention for Windows wheels](https://huggingface.co/ussoewwin/Sage-Attention-for-Windows), [SageAttention issue 319](https://github.com/thu-ml/SageAttention/issues/319)

**Licence notes.** LTX-2.5 bars sexually explicit content. MiniMax H3's card says suspected pornographic content may be blocked. StoryMem (CC BY-NC) and HoloCine (CC BY-NC-SA) are non-commercial only. MAGREF shows no licence on its model page, so check it before downloading. Wan 2.2, SVI, Stand-In and Time-to-Move carry Apache 2.0 or MIT.

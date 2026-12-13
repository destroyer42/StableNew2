# LIMITS-AUDIT: which capability limits are real and which we imposed ourselves

Date: 2026-11-30. Status: assessment only. No code changed, nothing run on a GPU, no app, ComfyUI or Forge started.
Baseline: `origin/main` `efbbd27b`.

Owner's prompt: "many of the so-called limitations of these models and engines are self imposed from the initial
tests or evals, but we never go back to investigate increased functionality or improved workflows."

## 1. Verdict

Mostly true. Of the limits that refuse or hide a capability, the largest group comes from the scope of the first
qualification run, not from the model, the backend or a licence. Several records say so outright ("2048 was never
tested", "Longer clips are a later version", "Nothing here is measured"). No profile or catalog entry records when a
limit should be looked at again, so none is.

Real limits that should stay: distilled sampling recipes (Z-Image Turbo CFG 1 with no negative prompt, schnell and
Klein at 4 steps, the official Ideogram step presets), frame-count grids (4n+1, 8n+1), licence conditions (LTX use
policy, Ideogram non-commercial), exact asset identity, and the 12 GB card.

Two facts that change how to read older records:

- **The GPU is 12 GB** (RTX 4070 Ti, 12,282 MiB, read with `nvidia-smi` for this audit), not about 16 GB.
- **Host RAM is now 47.8 GiB** (63.8 GiB since 2026-12-12; section 6 item 5). Records before
  2026-11-29 were made on a 32 GB host. Since owner decision 2026-11-28, VRAM and RAM figures warn and never refuse
  (`IMAGE_PIPELINE.md` invariant 13), so stale RAM figures now cost misleading warnings and conservative runtime
  settings, not refused jobs.

## 2. How to read the tables

Origin: **(a)** model or vendor fact; **(b)** backend fact (Forge or ComfyUI); **(c)** our first qualification's
scope; **(d)** licence, policy or safety; **(e)** resource limit on this PC. **?** means no origin is recorded.
Cost: **C** CPU only; **G** a GPU run (needs the owner's authorization of the plan); **S** an owner blind sitting.
Value is a judgement unless a log count or owner decision is cited.

Runtime pins: Forge Neo `d70373eb` (adopted 2026-10-03; ADetailer-Neo pin added with it), managed ComfyUI 0.38.0
(2026-10-03), torch 2.13.0+cu130. Newer upstream revisions were not checked. Evidence on the managed pins is still
current for the backend; ComfyUI evidence older than 0.38.0 (TI2V-5B on 0.3.65, Animate lengths on 0.37.0) is not.

## 3. Refused jobs in the app logs

Counted from the live app's structured logs (all rotated segments, oldest from about 2026-11-22). Each count is a
refused Preview build, so repeated presses on one draft count again. No video or Klein, FLUX or Ideogram refusals
were found in this search.

| Refusal | Count | Where it stands |
|---|---|---|
| Z-Image: width 576 against fixed 1024 | 1,421 (5,486 pack entries summed over the events) | ZIMAGE-SIZE session is on it |
| Z-Image: ADetailer and non-txt2img stage unsupported | 201 | ADetailer after txt2img admitted since v2 |
| Z-Image: variation seed 0.5 | 7 (2026-11-29) | fixed: dropped with a record (#628) |
| SDXL on ComfyUI: variation seeds | 3 | open |
| Qwen-Image 20B: 768x1024 and variation seeds | 2 | open |

## 4. Image limits

### 4.1 Z-Image Turbo (`forge_zimage_profile.py`; `exact_model_profile.py:validate_profile_intent`)

| ID | Limit and enforcement | Origin; evidence | Still applies? | Value; cost |
|---|---|---|---|---|
| Z1 | 1024x1024 only (`ZImageProfile.geometries`, `validate_zimage_config`) | (c) PR-IMG-MODELS-155: one observed 1024 generation. The vendor card states no size limit; it only shows 1024 | No technical basis | Very high (log). **Being opened by ZIMAGE-SIZE; not re-planned here** |
| Z2 | One image: `batch_size`, `n_iter`, `images_per_prompt` = 1 | (c) 155 | No technical basis recorded | Low to medium; C+G |
| Z3 | No img2img, upscale, hires, refiner, restore faces, tiling, styles; no ADetailer on an existing picture (Review or phone "fix face/hands") | (c) 155. `MODEL_PROFILES.md` records no incompatibility and says Forge's engine encodes source images for inpainting | Evidence never gathered | **High** (201 refusals; the owner fixes pictures from the phone); C+G+S **2026-12-07 (LIMITS-IMAGE):** done in FP8 v7 and bf16 v6. Masked inpaint and outpaint run with a warning; hires, refiner, restore faces, tiling, styles and diffusion upscale are swapped off with a notice. A txt2img-then-img2img chain stays refused. |
| Z4 | ADetailer only as v2 after txt2img | (c). Run on the GPU 2026-11-30; sitting `zimage-hands-ad` unrated | Needs the rating, not a run | S |
| Z5 | ADetailer passes use Forge's default shift (3.5), not the txt2img 9.0 | (b) neither ADetailer-Neo nor the companion passes `distilled_cfg_scale` | Yes on this pin | Unknown; C+G+S |
| Z6 | CFG 1, 9 steps, no negative prompt (`ZIMAGE_TURBO_LOCK`) | (a) card: guidance 0 for Turbo, 9 steps = 8 forwards; (d) owner rule 2026-11-29 | Yes | Keep |
| Z7 | Euler / Beta, `distilled_cfg_scale` 9.0, CLIP skip 1, no VAE choice, pinned server sampling options (`SAMPLING_OPTIONS`) | (c) 154B/155 reconciled recipe; the card names no sampler | Part of the owner-locked recipe | Low |
| Z8 | Natural-language prompt only: weights, brackets, embeddings refused | (c) v1 regex; whether Forge applies weights to this text encoder is not recorded | Untested | Low to medium; C+G |
| Z9 | LoRA: none on v1, v2 and **BF16**; v3 two pinned files, strength 0.4 to 1.0, combined 1.4 | (c) ZIMAGE-LORA 2026-11-29; (d) hash pins | BF16 has no LoRA slot only because it was built from v2 | Medium; BF16 slot C+G |
| Z10 | ControlNet, hypernetwork, `alwayson_scripts`, `override_settings` refused | (c); ControlNet support for Z-Image on this pin not established | Unknown | Medium if supported; research first |
| Z11 | BF16 `not_gpu_qualified`; ADetailer on it not run | (e) one run: partly offloaded, free host RAM down to 0.01 GiB on the 48 GB host; owner rated no difference from FP8 | Measured and current | Leave |

### 4.2 FLUX.2 Klein 4B (`forge_klein_profile.py:validate_klein_intent`, `detect_unsupported_features`)

Evidence: PR-IMG-115 (three cases, 32 GB, VRAM peak 9.4 to 9.7 GiB of 12, 17 to 19 s). Never repeated.

| ID | Limit | Origin | Still applies? | Value; cost |
|---|---|---|---|---|
| K1 | 768x1024 or 1024x1024 | (c) the two sizes of PR-115. Card shows 1024 only and states no limit | VRAM headroom measured | Medium (landscape is absent); C+G |
| K2 | 4 steps, CFG 1 | (a) card | Yes | Keep |
| K3 | Euler / Beta | (c) | Card names no sampler | Low |
| K4 | No negative prompt | (c) "semantics were not qualified"; inert at CFG 1 | Yes in effect | Keep |
| K5 | Edit takes exactly one reference at denoise 1.0 | (c) PR-116 lists multi-reference as not supported. Card: "multi-reference editing"; Forge Neo README: multi-image input for edit models | Backend support documented, never tried | **High**; C+G+S **2026-12-07 (LIMITS-IMAGE):** unchanged; one GPU test (an edit with two references) is queued for an idle GPU. Not run. |
| K6 | No ordinary img2img, hires, refiner, ADetailer, upscale, ControlNet | (c). Forge Neo has a setting to switch edit models between img2img and reference | Untested | Medium; C+G+S |
| K7 | One image | (c) | | Low |
| K8 | One LoRA, txt2img only, metadata must name Klein 4B | (c) PR-117; (d) evidence rule | Rule is deliberate | Low to medium |
| K9 | Klein 9B: no profile (`NO_GO_RESOURCE_RISK`); runs with a warning since N1. Card puts 4B itself at about 13 GB | (e) **estimated** in PR-151 on 32 GB, never run | RAM part is stale; the 12 GB VRAM part holds | Unknown; G |

### 4.3 FLUX.1 dev and schnell (`forge_flux1_profile.py:validate_flux1_intent`)

PR-IMG-FLUX-130 (2026-11-20). **Never physically run.** The record says "Nothing here is measured".

| ID | Limit | Origin | Value; cost |
|---|---|---|---|
| F1 | Five sizes | (c) chosen on paper. Diffusers docs: 1024 default, no stated limit | Medium; C+G **2026-12-07 (LIMITS-IMAGE):** done in dev v2 and schnell v2: other sizes (multiples of 16, 256 to 2048) run with a warning above the five. |
| F2 | dev: 20 steps, distilled guidance 3.5, Euler / Simple, all fixed | (c). Diffusers docs: guidance 3.5, about 50 steps for good quality | Medium: steps and guidance are normal dev controls; C+G+S **2026-12-07 (LIMITS-IMAGE):** done in dev v2: other steps (1 to 150) and guidance (0 to 30) warn. Euler / Simple and CFG 1.0 stay fixed. |
| F3 | schnell: 4 steps, CFG 1 | (a) | Keep |
| F4 | txt2img only, one image, no LoRA, no other stage | (c) | High only if the owner uses FLUX.1 (no log evidence); C+G+S |

### 4.4 Ideogram 4 NF4 (`diffusers_ideogram4_profile.py`; `diffusers_residency.py`)

PR-IMG-110R measurements and PR-IMG-120, 32 GB host; the production path was never physically qualified.

| ID | Limit | Origin | Still applies? | Value; cost |
|---|---|---|---|---|
| I1 | Five sizes, no side above 1024 | (c) PR-120: "2048 was never tested". The official README: any resolution 256 to 2048 in multiples of 16, ratios to 6:1, best quality at 2048 | Same-pixel aspect sizes need no new evidence class; above 1 MP is (e), **assumed**: 1024 QUALITY_48 already peaked 11.8 GiB | **High** for aspect sizes; C+G. 2048 is a trial; G **2026-12-07 (LIMITS-IMAGE):** done in v4: any vendor size (multiples of 16, 256 to 2048, to 6:1) runs, with a warning above the listed ones. |
| I2 | 12, 20 or 48 steps; fixed guidance and schedule | (a) official presets | Yes | Keep |
| I3 | 1 to 4 images per job | (c) | | Low |
| I4 | No negative prompt | (a)/(c): the code says the unconditional branch takes no text; the README mentions positive and negative branches | **Needs a check** | Low; C |
| I5 | No img2img, LoRA, embeddings, other stages | (c); the README states none either way | Unverified | Unknown; research first |
| I6 | Caption at most 2,048 tokens | (a)/(b) Diffusers default | Yes | Keep |
| I7 | Non-commercial licence | (d) accepted 2026-11-18 | Yes | Keep |
| I8 | New child process and load per job; floors 10,700 MiB VRAM and 16 GiB RAM warn only; child memory cap 36,864 MB | (e) measured on 32 GB (about 30 GiB commit) | RAM figure stale; containment is deliberate | Speed only; G |

*Diffusers allocator cap (2026-12-07, LIMITS-IMAGE):* `plan_allocator_cap` no longer refuses with less than 10,445
MiB free; the child keeps that budget and runs, after the parent's low-memory warning. No GPU run.

### 4.5 Qwen-Image on ComfyUI (`comfy_qwen_image_profile.py:validate_qwen_image_config`)

PR-IMG-COMFY-100. Offline only; not physically qualified.

| ID | Limit | Origin | Value; cost |
|---|---|---|---|
| Q1 | Seven 1 MP sizes; "2048-class native geometry is deferred" | (c) | Medium; C+G **2026-12-07 (LIMITS-IMAGE):** done in 20B v4 and 2.1 / Turbo v2: any multiple of 16 from 256 to 2752 runs, warning above the listed sizes. |
| Q2 | **20B FP8 reuses the 2.1 size list**, so the 20B card's own sizes (1328x1328, 1664x928, 928x1664, 1140x1472 and others) are refused | (c) inherited default, no reason recorded | **High for this model**; C+G **2026-12-07 (LIMITS-IMAGE):** closed by LIM-QWEN (the card's sizes are listed); Q1 covers the rest. |
| Q3 | **20B has no negative prompt**, although the profile runs at **CFG 4**. Compile clears a carried negative (`_clear_unsupported`), validation refuses one with "at cfg 1 the negative branch is not sampled", and the graph encodes an empty negative (`comfy_image_graphs.py`). The card supports negatives with true CFG | (c) rule shared with the CFG 1 profiles; the stated reason is wrong for 20B. Treat as a defect | High; C (+G) **2026-12-07 (LIMITS-IMAGE):** checked, no change: 20B takes a negative at CFG 4 since LIM-QWEN; at CFG 1 (2.1 and Turbo) it is a real limit, because the negative is not sampled. |
| Q4 | 20B: 20 steps, CFG 4, Euler / Simple, shift 3.1 fixed | (b)/(c) ComfyUI template values; card example uses 50 steps | Medium; G+S |
| Q5 | 2.1 and Turbo: fixed steps and sampler | (b)/(c) templates; 2.1 vendor facts not checked here | Low |
| Q6 | Variation seeds refused | (c); the stock graph has no variation node | Low value, trivial: drop with a notice; C (2 logged) **2026-12-07 (LIMITS-IMAGE):** closed by LIM-IMAGE (swap with a notice); confirmed on main. |
| Q7 | txt2img, one image, no LoRA, embeddings, ControlNet, other stages; no VAE choice | (c) | LoRA medium; C+G |
| Q8 | Floors 10/12 GiB (2.1) and 11/28 GiB (20B), warn only | (e) proposals, never measured | Stale; G |

### 4.6 SDXL on ComfyUI, Forge SDXL and shared rules

| ID | Limit and where | Origin | Value; cost |
|---|---|---|---|
| S1 | ComfyUI image backend: txt2img only; hires, refiner, ADetailer, img2img, upscale, ControlNet refused (`comfy_sdxl_profile.py:unsupported_features`) | (c) PR-IMG-COMFY-381; never physically run | Low: Forge does all of it. Decide whether the toggle is wanted before widening |
| S2 | ComfyUI: one image; variation seeds refused | (c) | Drop variation with a notice; C (3 logged) **2026-12-07 (LIMITS-IMAGE):** variation seeds closed by LIM-IMAGE (swap with a notice). One image per job stays. |
| S3 | ComfyUI: 8 LoRAs, 150 steps, sides 64 to 4096 step 8, mapped samplers only | (b)/(c) generous sanity bounds | Leave |
| S4 | ControlNet: SDXL on Forge, base txt2img only; at most two units; pre-rendered maps only, no automatic preprocessor (`forge_controlnet*.py`) | (c) CNET-210/211; weights evidence (d) | Medium; C+G+S. No owner request on record |
| S5 | Masked inpaint and outpaint for SDXL on Forge (unclassified warns) | (c) | Medium for other families; goes with Z3 **2026-12-07 (LIMITS-IMAGE):** Z-Image masked inpaint and outpaint now run with a warning (Z3). |
| S6 | Executor: sides at most 4096, 150 steps | (c) | Leave |
| S7 | Hypernetworks refused on Forge; AnimateDiff retired | (b); (d) owner | Leave |

Not a limit any more: the earlier finding that PromptPack embeddings never reach Forge. The compiler and executor now
render the bare-name invocation (`render_embedding_invocation`).

## 5. Video limits

Origins come from `docs/Subsystems/Video/VIDEO_PIPELINE.md`, the catalog files and the work packages. Code paths are
under `src/video/`.

### 5.1 Length and size

| ID | Limit and where | Origin; evidence | Still applies? | Value; cost |
|---|---|---|---|---|
| V1 | A14B (and SVI): 17 to 121 frames, 4n+1 (`workflow_catalog_wan_a14b.py`) | (a) grid; (c) cap from an owner request | 121 frames left 11.1 to 16.7 GiB RAM free on 48 GB; VRAM 8.9 to 9.2 GiB | Medium (drift risk past 121); G+S **2026-12-08 (LIMITS-VIDEO):** lifted. New A14B and SVI versions take 17 to 241 frames (4n+1); above 121 warns and runs. 241 is a typo guard; off-grid counts still refuse. |
| V2 | TI2V-5B: 17 to 81 frames at 24 fps (`workflow_catalog.py`) | (c) longest tried in PR-VID-190 | **No**: ComfyUI 0.3.65, 32 GB. VRAM was nearly flat with length | High (3.4 s clips); G+S **2026-12-08 (LIMITS-VIDEO):** lifted. TI2V-5B 1.6.0 and 720p 1.1.0 take up to 241 frames; above 81 warns. Longer than any run (121 at 480x832, 152 s, 2026-12-08; 81 at 720p) says so. |
| V3 | Animate-2: 17 to 81 frames (`workflow_catalog_wan_animate2.py`) | (c) PR-VID-190 part 2 | **No**: 0.37.0, 32 GB | Medium to high; G+S **2026-12-08 (LIMITS-VIDEO):** lifted to 121 with a warning above 81: driven 1.4.0 and continuation already did (121 ran 2026-12-08, 553 s); prompt 1.3.0 now does. Above 121 still refuses (it sets driver clip length and segmenting). |
| V4 | Fun Control: 17 to 49 | (c) VID-FUN-352; upstream template uses 121 | 49 frames peaked 11.0 to 11.9 GB | Low (trial engine); G+S **2026-12-08 (LIMITS-VIDEO):** GPU test pending. Fun Control 1.0.0's `not_qualified` block is now a warning; 1.1.0 stays the picker's. |
| V5 | LTX-2.5: 25 to 121, 8n+1 (`workflow_catalog_ltx25.py`) | (a) grid; (c) matched the comparison clips. VID-CAND-LTX25: "the model's 10-15 s" is a later version | Vendor limit **unverified**: card is gated; one third-party summary says 121 for open weights | High if the model does more; C research, then G+S **2026-12-08 (LIMITS-VIDEO):** lifted. New LTX-2.5 versions take 25 to 241 frames (8n+1); above 121 warns and runs. The vendor limit is still unread. |
| V6 | Sequences: 1 to 12 segments, 972 requested frames (`sequence_plan.py`) | (c) SEQ-330, "change if you want longer" | Policy only | Medium; C **2026-12-08 (LIMITS-VIDEO):** kept. Not in the owner's lift list. |
| V7 | **A14B start/end image, SVI, base and CK ids: 480x832 or 832x480 only**; a square source becomes portrait | (c) inherited from the first size | The same weights completed seven sizes in the full-picture workflow (VID-FRAME) | **High, cheap**; C+G **2026-12-08 (LIMITS-VIDEO):** lifted for the base (1.4.0) and CK (1.1.0) ids: the seven full-picture sizes; a size not run there warns. 832x832 at 81 frames ran 2026-12-08 (267 s, batch-only candidate). |
| V8 | A14B: at most about 399,360 pixels; no 720p | (c) VID-FRAME "same pixel count". Vendor: 480p **and 720p** | 81 frames peaked 10.3 GiB at 480p-class | High if it fits 12 GB, uncertain; G+S **2026-12-08 (LIMITS-VIDEO):** not changed. No video size is user-chosen, so no request is refused here; 720x1280 at 81 frames ran 2026-12-08 (398 s). Offering 720p needs a version that declares the size: follow-up. |
| V9 | Animate, Fun Control, TI2V-480p: two sizes each | (c) qualification size | Pre-upgrade | Medium; G+S **2026-12-08 (LIMITS-VIDEO):** GPU test pending. |
| V10 | TI2V 720p: 704x1280 or 1280x704 | (a) card | Yes | Keep **2026-12-08 (LIMITS-VIDEO):** kept. |
| V11 | LTX: seven sizes near 1 MP, multiples of 64 | (a) grid; (c) pixel class | VRAM already 11.8 to 11.9 GB | Low **2026-12-08 (LIMITS-VIDEO):** kept. |
| V12 | SVD: 25 or 14 frames; seven sizes near 0.6 MP | (a) not re-checked here; (c) | | Low **2026-12-08 (LIMITS-VIDEO):** kept. |
| V13 | Smaller caps: RIFE x2/x4 and 400 frames; crossfade 2 s; export 60 s; movie assembly 4096 px, 10,000 frames; storyboard panel 6 rows | (c)/(e)/? | No current clip reaches them | Low; revisit if clips lengthen **2026-12-08 (LIMITS-VIDEO):** kept. 241 frames stays under every cap listed. |

### 5.2 Sampling and controls

| ID | Limit | Origin | Value; cost |
|---|---|---|---|
| V14 | No engine exposes steps, CFG, sampler, shift or fps (catalog graphs) | (a) distilled models and speed LoRA (Lightning: 4 steps, no CFG); (c) pinned graph | A14B at 5 or 6 steps is a plausible trial; new version, G+S **2026-12-08 (LIMITS-VIDEO):** GPU test pending. |
| V15 | No non-distilled A14B engine | ? | Unknown; G+S **2026-12-08 (LIMITS-VIDEO):** GPU test pending. |
| V16 | Negative prompt is inert at CFG 1 | (a) | Keep; say so in the form **2026-12-08 (LIMITS-VIDEO):** kept. |
| V17 | Animate controls limited to pose and reference strength and window; others expose none | (b) node ranges | Leave **2026-12-08 (LIMITS-VIDEO):** kept. |
| V18 | No ControlNet, camera control, mid anchors or depth for video; precomputed edge or pose maps refused | (b)/(c) | Large work, no recorded demand **2026-12-08 (LIMITS-VIDEO):** kept. |
| V19 | LTX audio graph behind **Show experimental**, never run; LTX control LoRA has no catalog workflow | (c) | Audio: one G run **2026-12-08 (LIMITS-VIDEO):** GPU test pending. (audio run; the audio id also got the V5 length lift). |

### 5.3 Helper LoRAs, sequences, finishing

| ID | Limit and where | Origin | Value; cost |
|---|---|---|---|
| V20 | **Helper LoRAs: single clips only** (`video_workflow_njr_builder.py`; WAN-LORA section 7) | (c) | **High**; C + one G **2026-12-08 (LIMITS-VIDEO):** already done by LIM-SEQ (package 4 below); not changed here. |
| V21 | Helpers: two slots, 0.2 to 1.0, combined 1.5; three pinned files; six A14B ids (`wan_helper_loras.py`) | (c)/(d) "No author states a stacking limit" | Medium; C to change, S to judge **2026-12-08 (LIMITS-VIDEO):** kept. Not in the owner's lift list; the new A14B versions take the same helpers. |
| V22 | Phone cannot choose helpers | (c) | A sibling session is working on this; not re-planned **2026-12-08 (LIMITS-VIDEO):** not changed here (separate phone work). |
| V23 | Sequences and storyboards refuse end images (`sequence_admission.py`) | (c) SEQ-330 | High for chained shots; C+G **2026-12-08 (LIMITS-VIDEO):** not done. A segment has no end-image field and the sequence runner binds none, so this is plan and runner work, not an admission rule: follow-up. |
| V24 | Sequences refuse loop, trim, upscale | (c) VID-FINISH; no reason recorded | Medium (apply to the assembled cut); C **2026-12-08 (LIMITS-VIDEO):** not done. Finishing the assembled cut is a new assembly step, not an admission rule: follow-up. |
| V25 | Sequences: one frame size and backend; limited driver, operator and per-shot controls | (c) | Medium to low **2026-12-08 (LIMITS-VIDEO):** kept. |
| V26 | Two-shot: only driven then prompt (Animate then TI2V-5B); driving-video clips cannot be continued | (c); the VUX-9d spike found a no-new-weights route | Medium; C+G+S **2026-12-08 (LIMITS-VIDEO):** GPU test pending. |
| V27 | SeedVR2: 2x only, 5-frame chunks | (b)/(c) | Low: owner rated 8 of 8 "same" **2026-12-08 (LIMITS-VIDEO):** kept. |
| V28 | SeedVR2 399,360 px and 121 frames: **now a warning only**; the 121-frame pass completed on 48 GB | (e) paper estimate | Done; only the "never run" text is stale **2026-12-08 (LIMITS-VIDEO):** stale "never run" wording replaced. |
| V29 | Batch 25 sources; experiment 3 candidates; phone 2 to 4 variants; eval 64 jobs | (c) | Batch 25 may bite a walk-away queue; C **2026-12-08 (LIMITS-VIDEO):** lifted. A video batch above 25 sources warns and queues all (1,000 is a mis-selection guard). Experiment 3, phone 2 to 4 and eval 64 kept. |

### 5.4 Policy, licence and resources

| ID | Limit | Origin | Verdict |
|---|---|---|---|
| V30 | LTX per-job non-explicit attestation; never default | (d) licence and owner; stability floor missed in the rematch | Keep **2026-12-08 (LIMITS-VIDEO):** kept. |
| V31 | No automatic downloads; hashes verified; no custom ComfyUI nodes | (d) supply-chain choice | Keep. The node rule also blocks SVI Pro and third-party long-video nodes: an owner decision if ever wanted **2026-12-08 (LIMITS-VIDEO):** kept. **2026-12-12 (CONT-5):** owner exception for our own node, in that test only; extended to the CONT-6 test only. |
| V32 | Experimental workflows need a per-job opt-in | (d) N1 warn, don't block | Keep **2026-12-08 (LIMITS-VIDEO):** kept. |
| V33 | VRAM floors 8,600 to 10,000 MiB (LTX 9,500 unmeasured), warn only | (e) | Fine; GPU unchanged **2026-12-08 (LIMITS-VIDEO):** kept. |
| V34 | RAM advisories 16 GB (LTX 24 GB, unmeasured), warn only | (e) 32 GB host | **Stale** **2026-12-08 (LIMITS-VIDEO):** GPU test pending. (RAM re-baseline; warnings only today). **2026-12-13 (64 GB host):** 16 GB measured, LTX not; A14B raised to 20 GB (owner); see section 6 item 5. |
| V35 | `--disable-pinned-memory`; owned runtime released after jobs; **TI2V-5B has no keep-warm** (reloads every job) | (b)/(e) PR-VID-184R and 190, 32 GB | Re-test; speed value; G **2026-12-08 (LIMITS-VIDEO):** GPU test pending. |
| V36 | History timeouts 600 to 3,600 s | (e) measured | Revisit with any longer or larger package **2026-12-08 (LIMITS-VIDEO):** raised with the new versions: TI2V 1,800 s and 3,600 s (720p), A14B 2,400 s, LTX 3,600 s, Animate prompt 1,800 s. |
| V37 | Driver preparation: 512 frames, 256 MiB, 40 MP, upload about 99 MiB, Fun input long edge 832; Align 96 frames, 9 MP | (b)/(e)/? | Low **2026-12-08 (LIMITS-VIDEO):** kept. |
| V38 | No CUDA device or unreadable `nvidia-smi` refuses | (b) | Keep **2026-12-08 (LIMITS-VIDEO):** kept. Still refuses. |
| V39 | One video stage per job | (c) architecture | Keep **2026-12-08 (LIMITS-VIDEO):** kept. |
| V40 | Retired: Animate prompt mode (31 of 31 failed), HunyuanVideo (owner), SVD face restore and secondary motion | evidence; owner | Leave **2026-12-08 (LIMITS-VIDEO):** kept. |

## 6. Ranked re-qualification packages (value per cost)

Excluded because they are already in flight: Z-Image sizes (ZIMAGE-SIZE) and helper LoRAs on the phone. Unrated
sittings (`zimage-hands-ad`, the upscale pairs) cost only the owner's time and should be rated before related work.
Every GPU step below needs the owner's authorization, records peak VRAM, lowest free RAM and wall time, and stops
only on a real failure.

**1. A14B start/end image and SVI at the full-picture sizes (V7). C + short G.** *Status 2026-12-04: code done (LIM-VIDEO, branch `claude/lim-video-sizes`): FLF 1.1.0 and SVI 1.3.0 take the seven sizes, an unrun size warns with its figure and runs, 1.0.0 to 1.2.0 stay for replay; offline tests pass. The GPU matrix is planned and not run: `docs/work_packages/LIM-VIDEO_gpu_plan.md` (needs the owner's go-ahead and StableNew closed). The base A14B 1.0.0 and CK ids were not changed.* Give the FLF, SVI and remaining
fixed-orientation ids the seven `WAN_A14B_ASPECT_TARGETS` as new versions, end image prepared to the same size;
stored jobs replay unchanged. *Accept:* offline tests show a square and a 3:4 source choose the matching size for
each id; one 81-frame run per id at 624x624 and 544x720 completes, with the full picture kept and the end image
reached.

**2. Swap, don't refuse, for settings a profile cannot apply (Q6, S2). C only.** Reuse the Z-Image
`drop_seed_variation` pattern for variation seeds on ComfyUI SDXL, Qwen-Image and Ideogram; record
`profile_value_normalized` and show it. Counts and sizes stay as they are until their own packages. *Accept:* a
draft with `subseed_strength` 0.5 compiles for each of the three with one notice; validators still refuse the value
in a frozen NJR; Model Comparison arms still refuse.
*Status (2026-12-04, LIM-IMAGE): code done, no GPU needed.* `drop_unsupported_seed_variation` (model_policy.py) swaps
subseed, subseed strength and seed resize off with a Preview notice for Qwen-Image (all three profiles), Ideogram 4 and
an ordinary checkpoint on the ComfyUI backend (Q6, S2), from the generic builder and the PromptPack builder. Frozen
NJR validators, `apply_model_compile_policy` and Model Comparison arms still refuse; Forge and A1111 are untouched
(`tests/pipeline/test_variation_seed_swap_lim_image.py`).

**3. Z-Image on existing pictures: img2img rework, ADetailer alone, upscale (Z3), plus a BF16 LoRA slot (Z9).
C + G + S.** New profile versions admitting these chains under the sampling lock, including Review and phone "fix
face/hands" and the Learning stage list. Settle the ADetailer shift (Z5) in the same run. *Accept:* executor-path
tests (not only admission, which passed while dispatch refused in v2's first wiring) for each chain; one GPU run per
chain on FP8 and one LoRA run on BF16; a blind sitting for rework against the source.
*Status (2026-12-04, LIM-IMAGE): img2img code done; GPU run and sitting not run.* FP8 v5 and bf16 v3 admit img2img on
one existing picture, alone or before ADetailer, under the lock with the shift on the request (executor-path test
captures the real payload), the picture's size swapped to an admitted one with a notice, any denoise in (0, 1] and an
N1 "not qualified" warning; masks, outpaint, upscale and chains with txt2img stay refused (`MODEL_PROFILES.md` 2.2g).
ADetailer alone on one picture landed earlier (ZIMAGE-FU 2). Still open: upscale (Z3), the BF16 LoRA slot (Z9: needs
its own bf16 LoRA run first, not a pure profile change), the Learning stage list, and the GPU matrix and blind
sitting in `docs/work_packages/LIM-IMAGE_gpu_plan.md`.
Upscale (Z3): code done (LIM-ZUP), GPU run not run. FP8 v6 and bf16 v4 admit the upscaler-model upscale (Forge extras;
never runs the checkpoint, so no sampling lock) alone on one picture or as the last stage after txt2img, img2img and
ADetailer chains; hires fix and the upscale stage's img2img (diffusion) mode stay refused with their reasons
(`MODEL_PROFILES.md` 2.2h, `docs/work_packages/LIM-ZUP_zimage_upscale.md`).

**4. Helper LoRAs in sequences, storyboards and two-shot A14B segments (V20). C + one G.** Freeze the same pinned
helper block into each eligible segment; refuse only segments on engines without helpers, naming them. *Accept:* a
three-segment sequence with one helper completes, each segment manifest names the file and hash, and the join step is
within the range of the same sequence without helpers.
*Status (2026-12-05, LIM-SEQ): code done; GPU run not run.* The helper block is frozen into every segment of the plan
(`SegmentSpec.helper_loras`, absent for a plan without helpers so stored plans and digests are unchanged), carried by
the segment override into each segment's graph, and a segment on an engine without helpers refuses the plan, naming it.
Executor-path tests capture each segment's compiled payload. The GPU check is in
`docs/work_packages/LIM-SEQ_helper_loras_in_sequences.md`. Not done here: V21, V22, V23.

**5. Re-baseline the 48 GB host (V34, V35, I8, Q8). One G session.** Measure keep-warm for TI2V-5B, pinned memory on
and off, and consecutive-job RAM; replace advisory figures and "close other programs" text with measured ones and
refresh stale hardware strings. *Accept:* a table of cold and warm times and RAM lows for A14B, TI2V-5B and LTX;
each changed setting shows a gain or is left alone; no `nvlddmkm` event.
*Status (2026-12-10): harness built; GPU run not run.* `python -m tools.qualification.limits_item5` with `--dry-run`,
`--emit-batch --plan-digest D --bindings F` (recipes and one still), then `--report --jobs-db state/jobs.sqlite3
--baseline-vram-mib N --baseline-ram-mib N`. LTX-2.5, pinned memory on and the TI2V keep-warm trial cannot use the inbox:
`--run-direct` (live executor not wired). No limit value is changed.
*Status (2026-12-13): partly run, on the 64 GB host (63.8 GiB since 2026-12-12); item stays open.* 81 frames, A14B
1.2.0 and TI2V-5B 1.6.0; idle 576 MiB VRAM and 20,149 MiB RAM; every job completed; no `nvlddmkm` event since the
2026-12-12 boot. The first four rows are the batch (plan digest `c91f919d...`), the last two are owner-queued jobs.

| Run | Wall s | Peak VRAM MiB | Peak RAM MiB | Lowest free RAM MiB |
|---|---|---|---|---|
| A14B cold | 128.7 | 9,713 | 35,593 | 29,738 |
| A14B second run, same seed (probably cached, so not a warm time) | 8.9 | 5,011 | 36,249 | 29,082 |
| TI2V-5B cold | 93.9 | 11,413 | 36,047 | 29,284 |
| TI2V-5B cold again | 90.3 | 11,308 | 25,582 | 39,749 |
| A14B cold (job `9b4dffb1`) | 122.0 | 9,414 | 36,423 | - |
| **A14B warm, new seed (job `c04d4e07`)** | **76.6** | 10,507 | 37,070 | - |

V34: the batch needed 16,100 MiB over idle, so the report says 16 GiB holds and proposes 19 GiB. The warm job, which
the report does not read, needed 16,921 MiB, just over 16 GiB; the same rule (15% margin, next whole GiB) gives
20 GiB. *Correction and decision (2026-12-13):* the report compares in GiB, but the app's setting is in GB (1e9
bytes): 16 is 15,259 MiB, so both A14B needs were already over it. The owner raised A14B's setting to 20 (19,073 MiB,
about 13% over the warm job's need); every other workflow keeps its figure. Not run: LTX-2.5, TI2V keep-warm, pinned memory on,
I8 and Q8. Every RAM-dependent limit record is now on the list `host-ram-64gb-2026-12-12`; none is re-confirmed.

**6. Qwen-Image 20B at its own envelope (Q2, Q3, Q4). C + G.** New profile version: the card's sizes, a real
negative prompt wired into the graph, and optionally selectable steps. It is also the model's first physical run.
*Accept:* graph test shows the negative text in the negative conditioning; one run each at 1328x1328 and 928x1664
completes; a same-seed pair with and without a negative differs.
*Status (2026-12-05, LIM-QWEN): code done; GPU run not run.* `qwen_image_20b_fp8` v2 (graph 1.1.0) admits the card's
1328x1328, 1664x928, 928x1664, 1584x1056 and 1056x1584 (plus v1's seven sizes) and steps 10 to 50 (default 20); v1 and
graph 1.0.0 are untouched, so stored jobs replay as before. The negative prompt (Q3) was already sent at cfg 4 on `main`
since 2026-11-30; v2 keeps it and tests show the text in the negative conditioning node of the payload the runner sends, and
that a same-seed pair differs only there. The card's 4:3 sizes (1140 is not a multiple of 16) are not admitted. The GPU plan
is in `docs/work_packages/LIM-QWEN_qwen_image_envelope.md`.

**7. Longer TI2V-5B and Animate-2 clips (V2, V3). G + S.** Raise to 121 frames as new versions with the long-clip
advisory above 81 and timeouts re-set. *Accept:* three sources per engine complete at 121 frames; the owner rates
drift against 81 frames; no case ends in OOM or timeout.
*Status (2026-12-05, LIM-LONG): code done; GPU run not run.* TI2V-5B 1.5.0 and Animate-2 driving video 1.4.0 are new
experimental versions that allow 17 to 121 frames with the long-clip advisory above 81 and history timeouts of 900 s and
1800 s (from 600 s and 1200 s); every earlier version caps at 81 as before. The picker keeps the approved TI2V 1.3.0
(1.5.0 needs *Show experimental*) and offers Animate 1.4.0; the two-shot option follows Animate 1.4.0. Found and fixed
on the way: FFmpeg failed to prepare any driving clip of 100 or more frames (a flat 100-term expression). Executor-path
tests capture the payload length at 121. Two suites (a suite is one engine's arms), 12 jobs, and the blind 81-against-121
rating are in `docs/work_packages/LIM-LONG_121_frame_clips.md`.

**8. Ideogram 4 aspect sizes, then a large-size trial (I1). C + G.** First add multiples-of-16 sizes at about 1 MP
(1216x832, 832x1216, 1344x768, 768x1344), the same memory class as the measured 1024. Separately try 1536 and 2048
and record what happens. *Accept:* one run per new size with VRAM peak within 5% of 1024x1024; the large trial ends
in a written result either way.
*Status (2026-12-05, LIM-IDEO): code done; GPU run not run.* Profile v2 admits 1216x832, 832x1216, 1344x768 and 768x1344
alongside the five v1 sizes; fresh work freezes v2, stored v1 jobs replay unchanged and still refuse the new sizes, and
1536 and 2048 stay refused. Executor-path tests capture the request sent to the child at each new size. The GPU matrix
(one run per size, peak within 5% of 1024x1024) and the separate 1536/2048 trial are planned in
`docs/work_packages/LIM-IDEO_ideogram4_sizes.md`.

**9. Klein v3: multi-reference edit and more sizes (K1, K5). C + G + S.** Two or three references through Forge's
edit path, plus landscape and portrait sizes near 1 MP. *Accept:* frozen NJR records each source hash in order; a run
with two references shows both used; the owner's blind rating against single-reference edit.

**10. LTX-2.5 beyond 5 s, and A14B at 720p (V5, V8). C research, then G + S.** First read the gated LTX card with
the owner's access to fix the real limit. Then one length probe on LTX and one 720p-class probe on A14B at 33 and 81
frames. *Accept:* a recorded vendor limit; each probe's peaks and time; a go or no-go with the reason (measured, not
estimated).

Next in line: sequences with end images (V23), loop and trim on assembled sequences (V24), FLUX.1 controls (F2, F4,
only if the owner uses FLUX.1), a correct Klein 9B resource run (K9).

## 7. Process fix: stop scope hardening into rules

1. **Every limit records why and when to look again.** Next to each profile and catalog envelope keep a small data
   record per limit: `origin` (model, backend, qualification, licence, resource), the evidence reference and date, the
   runtime pin and host it was measured on, and a `review_trigger`. It is metadata, never a second admission
   authority.
2. **Refusal is reserved for model, backend, licence and safety facts.** A limit whose origin is qualification or
   resource must warn (N1) or swap with a notice, unless the work record says why it cannot.
3. **Re-check on events, enforced by a CPU test.** The test compares the recorded pins and host class with
   `config/*_runtime.json` and the declared hardware; a Forge, ComfyUI or torch pin change, or a RAM or GPU change,
   fails it until each affected record is re-confirmed or listed for re-qualification in the same PR.
4. **Re-check on demand.** Tally refusal reasons from the app log (a small read-only command); a limit refused three
   or more times goes on the next planning list.
5. **Qualification records end with "Not tested, therefore not limits"**, listing each excluded value and its cheapest
   test. Excluded-because-untested becomes a backlog item, not an envelope sentence.

*Status (2026-12-05, LIM-PROC): code and docs done; no admission or behaviour changed.* (1) Limit records:
`src/image_backends/limit_records.json` and `src/video/limit_records.json`, one per limit of the newest versions that
sections 4 and 5 list (origin, evidence path and date or `unknown`, runtime pin and host class measured on,
`review_trigger`), read only by `tools/diagnostics/limit_records.py` and its tests; a test fails if anything under `src/`
reads them. (2) Refusal policy: `tests/tools/test_limit_records_lim_proc.py` lists every qualification, resource or
unknown-origin limit that refuses without a `refusal_reason` against an explicit "known, to be converted" list that can
only shrink; nothing was converted here. (3) Pin check: the same test compares each record with
`config/managed_forge_runtime.json`, `config/managed_comfy_runtime.json` and the new `config/declared_host.json` (the
repository declared the host only in prose before). (4) `python -m tools.diagnostics.refusal_tally` counts refusal
reasons in the app log and lists a limit refused three or more times. (5) The "Not tested, therefore not limits" rule is in
`docs/AGENT_OPERATING_MODEL.md` and the work-package template; `MODEL_PROFILES.md` section 15 and `VIDEO_PIPELINE.md`
section 13 describe the records. Records that predate the 2026-11-29 RAM change, sit on another pin or have no evidence
are listed for re-qualification against this audit (`requalification_lists`), not re-confirmed. Not done: converting any
refusal to a warning or a swap (a later package), and records for versions not yet on `main` (LIM-LONG's TI2V 1.5.0 and
Animate-2 1.4.0 add theirs when they merge).

## 8. What this audit did not establish

- No limit was tested; "would work" is never claimed.
- LTX-2.5, FLUX.1 and Qwen-Image 2.1 vendor limits were not read from an official card (gated or not fetched). SVD,
  Animate-2 and Fun Control length limits were not checked with their vendors.
- Newer Forge or ComfyUI releases were not checked.
- Phone, Learning and batch-builder limits that are about workflow rather than a model or engine are out of scope.
- Log counts cover only the retained segments and only refusals logged with an error field.

Stale text noticed, not edited: `seedvr2_upscale.py` still says the upscale was never run; full-picture catalog
hardware strings still cite 32 GB; A14B 1.0.0 notes say "No LoRA control" although helpers apply to it.

## Sources (read 2026-11-30)

- [Z-Image-Turbo model card](https://huggingface.co/Tongyi-MAI/Z-Image-Turbo)
- [FLUX.2 klein 4B model card](https://huggingface.co/black-forest-labs/FLUX.2-klein-4B)
- [Ideogram 4 official repository](https://github.com/ideogram-oss/ideogram4)
- [Diffusers FLUX pipeline documentation](https://huggingface.co/docs/diffusers/main/en/api/pipelines/flux)
- [Qwen-Image model card](https://huggingface.co/Qwen/Qwen-Image)
- [Forge Neo README](https://github.com/Haoming02/sd-webui-forge-classic/tree/neo)
- [Wan2.2 I2V-A14B model card](https://huggingface.co/Wan-AI/Wan2.2-I2V-A14B)
- [Wan2.2 TI2V-5B model card](https://huggingface.co/Wan-AI/Wan2.2-TI2V-5B)
- [Wan2.2-Lightning model card](https://huggingface.co/lightx2v/Wan2.2-Lightning)

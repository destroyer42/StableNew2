# COMFY-FIRST: what each image family lacks on ComfyUI, and the order to move families off Forge

Status: open

Survey and plan against main `04bea91a8` (2026-12-21). Changes no default, no runtime behaviour and no code. The aim:
make ComfyUI the automatic choice for still-image work, family by family, with the Forge code kept as the fallback until
compatibility is proven.

**V** means read in code or a document at the cited line. **I** means inferred, not verified. Nothing was run: no GPU, no
live app, no Forge, no ComfyUI. Paths are relative to the repository root. Sizes: **S** is a graph or profile change with
stock nodes and a unit test; **M** is a new graph family plus a new parity check; **L** is a custom node, a new family
leg, or both.

## 1. Where things stand

The `comfyui` backend runs **txt2img only, one picture per job**. Its capabilities declare `stage_types=("txt2img",)`,
no OpenPose and no localized ADetailer (`src/image_backends/comfy_image_backend.py:156-163`, `image_backend_types.py:227,231`);
other stage chains are refused at queue time (`src/pipeline/image_admission.py:51`, `image_backend_registry.py:34-41`);
every Comfy profile refuses hires, refiner, ADetailer, upscale, img2img, restore faces, styles, `alwayson_scripts`,
hypernetworks and any `controlnet` key with a "need Forge" message (`comfy_sdxl_profile.py:74-142`,
`comfy_qwen_image_profile.py:308-340,510-512`). `execute` routes on model identity: Ideogram 4.6, Klein-Comfy, any
ordinary checkpoint as SDXL, else Qwen-Image (`comfy_image_backend.py:326-333`). V

Forge (`forge_webui_backend.py` plus the shared `webui_family_backend.py`) runs txt2img, img2img, ADetailer and upscale
stages (`webui_family_backend.py:373-428`; capabilities `forge_webui_backend.py:246-252`). Mask inpaint, outpaint, hires,
refiner and ControlNet are executor features only Forge reaches. V

Only SDXL has had a physical Forge-vs-Comfy run:

| Comfy leg | State | Evidence |
| --- | --- | --- |
| SDXL txt2img + LoRA | Built; compared with Forge on this PC (IMG-COMFY-381) | `docs/Subsystems/Image/MODEL_PROFILES.md:16`; `IMG-COMFY-381_...md:3`; `limit_records.json`, `IMG-BAKEOFF` :28; driver `tools/acceptance/img_comfy_381_compare.py` (verdict always `OWNER_REVIEW_PENDING`) |
| Klein 4B txt2img | Built; parity sitting not run | `KLEIN-COMFY-1_comfy_text_to_image.md:5`; `tools/qualification/klein_comfy/` |
| Qwen-Image 2.1 / Turbo / 20B | Built, not qualified; Comfy-only | `STATUS.md:136`; `MODEL_PROFILES.md:150` |
| Ideogram 4.6 | Built; GPU check open; Comfy-only | `IMG-IDEOGRAM46_comfy_text_to_image.md:33-40` |
| FLUX.1, Z-Image | **No Comfy leg** | `comfy_sdxl_profile.py:167-170`; `comfy_image_backend.py:206-211` |

The offline packet `docs/Subsystems/Image/PR-IMG-BACKEND-QUAL-100_Forge_vs_Comfy_Still_Image_Qualification.md:5-6` rates
promotion NO-GO (quality INCONCLUSIVE); its three stages (SDXL cold/warm + LoRA, OpenPose, Klein) never ran. Its
qualification-only code already has Comfy graphs for SDXL ControlNet and Klein `ReferenceLatent`
(`tools/qualification/img_backend_qual_100/comfy_graphs.py`). V

## 2. Families the registries list

| Family | Backend today | Evidence |
| --- | --- | --- |
| SDXL incl. Pony, Illustrious (SDXL checkpoints; no policy of their own, lineage only warns on LoRAs) | Forge, A1111, Comfy allowed; new work defaults to Forge | `model_policy.py:879`; `sdxl_lora_fit.py:34-35,88-95` |
| FLUX.1 dev GGUF / schnell | Forge exact profile | `forge_flux1_profile.py:129-222` |
| FLUX.2 Klein 4B FP8 | Forge exact profile and a separate opt-in Comfy identity | `forge_klein_profile.py:23,107-161`; `comfy_klein_profile.py:66-77` |
| Z-Image Turbo FP8 / BF16 | Forge exact profile | `forge_zimage_profile.py:55-145` |
| Qwen-Image 2.1 / 20B | Comfy only | `comfy_qwen_image_profile.py:58-72` |
| Ideogram 4.6 | Comfy only | `comfy_ideogram46_profile.py:84-95` |
| Ideogram 4 NF4 | Diffusers (outside this plan) | `diffusers_ideogram4_profile.py:29,100` |
| SD1/SD2/SD3/unclassified | Forge/A1111, every feature "unverified" (outside this plan) | `model_policy.py:905-921` |
| Klein 9B, non-exact Klein, unrecognised FLUX, unverified Z-Image | Refused everywhere | `model_policy.py:777-803,1008-1023` |

Qwen-Image and Ideogram 4.6 have no Forge side: nothing to move.

## 3. Feature table by family

Key: `forge` / `comfy` / `both` = runs only there / only there / on both today; `-` = refused or absent. "SDXL" covers
Pony and Illustrious. Where a cell says `forge`, the Comfy gap is the whole feature.

| Feature | SDXL | FLUX.1 | Z-Image | Klein 4B | Qwen-Image | Ideogram 4.6 |
| --- | --- | --- | --- | --- | --- | --- |
| txt2img | both | forge | forge | both | comfy | comfy |
| img2img / denoise from source | forge | - | forge (v5+) | forge (single-reference edit, denoise 1.0) | - | - |
| inpaint / mask, outpaint | forge | - | forge (v7+) | - | - | - |
| hires fix | forge | - | - | - | - | - |
| upscale | forge | - | forge (v6+, extras upscaler) | - | - | - |
| face pass (ADetailer) | forge | - | forge (v2+) | - | - | - |
| ControlNet pose | forge | - | - | - | - | - |
| ControlNet depth, canny | forge | - | - | - | - | - |
| face reference (IP-Adapter/FaceID) | forge | - | - | - | - | - |
| LoRA (style, character) | both (max 8, prompt tags) | forge (v3+, max 3) | forge (v3+, 2 pinned; v8 named) | forge (v2+, max 1) | comfy (v3/v5, max 3, model-only) | - |
| negative prompt / embeddings | both (embeddings as `embedding:x`) | - | - | - | comfy (20B only, cfg>1; no embeddings) | - |
| refiner | forge | - | - | - | - | - |
| batch per job | forge (n_iter); Comfy 1 | 1 | 1 | 1 | 1 | 1 |
| size limits | Forge free; Comfy 64-4096 step 8 | 5 fixed (v1), step 16 256-2048 (v2+) | step 16, 512-2048 px | 768x1024, 1024x1024 | listed + range (v2+) | 4 fixed |
| sampler / scheduler | Forge free; Comfy maps 14 + 8, refuses the rest | fixed Euler/Simple | fixed Euler/Beta, 9 steps | fixed Euler/Beta, 4 steps | per profile | fixed Euler, 12 steps |
| CLIP skip | both (Forge default 2; Comfy `CLIPSetLastLayer`) | - | - | - | - | - |
| VAE | both (Comfy: named VAE or the checkpoint's) | - | - | - | pinned | pinned |

Evidence. Forge SDXL: txt2img `executor.py:2676-2698`; img2img `:3277-3290`; inpaint `:3292-3311` (Forge-only by
`masked_inpaint.py:32-35`); outpaint `outpaint_edit_service.py:3,116`; hires `executor.py:2700-2724`; refiner `:2557-2599`;
upscale `:3754-3817,3939-3948`; face pass `:2042-2063` (default `face_yolov8n.pt` `:1864-1867`, 28 steps, denoise 0.4
`:2046-2049`); OpenPose `forge_controlnet.py:223-297`, `openpose_capability.py:64-114`; canny/depth units
`forge_controlnet_units.py:115-230`; face reference `conditioning/identity_unit.py:33,70-107`; LoRA
`sdxl_lora_fit.py:29-35,124-157`. Forge exact profiles: `forge_flux1_profile.py:205-218,364-386`;
`forge_klein_profile.py:139-161,262-347`; `forge_zimage_profile.py:51,125,149-209,643-761,783-809,1004-1062`. Comfy:
`comfy_sdxl_profile.py:38-41,74-142,239,286-393`; graph `comfy_image_graphs.py:276-341` (`sdxl_t2i@1.0.0`); mapping
`comfy_sdxl_mapping.py:29-60,79-195`; Qwen `comfy_qwen_image_profile.py:93-101,156-181,238-273`, `comfy_image_graphs.py:105-251`;
Klein `comfy_klein_profile.py:42-46,99-101,272-280`, `comfy_klein_graphs.py:59-98`; Ideogram `comfy_ideogram46_profile.py:80,227,288-296`,
`comfy_ideogram46_graphs.py:82-149`. All V.

Two traps: `_sdxl_policy` marks ControlNet unsupported (`model_policy.py:881-883`) while Forge runs it; deliberate, the
real gate is `assess_openpose_target` (`openpose_capability.py:8-10`). V. Policy is per model, not per backend (`:879`
lists Comfy for SDXL with features supported), so the GUI can offer a feature Comfy then refuses. I

**LORA-ID-08** (character LoRA kept in the face pass) is open as PR 1099 (`claude/lora-id-08`), not on main; it adds
`src/pipeline/adetailer_character_lora.py` and edits `executor.py` and the pack builders. Main has no LoRA handling in the
face pass (pass prompt is `adetailer_prompt` or the stage prompt, `executor.py:1822-1827,1926`). So the option is a
Forge executor feature; a Comfy face pass must implement the same rule (same tag and weight, pass denoise 0.3, default
off). Z-Image's face pass refuses adapter tokens (`forge_zimage_profile.py:1004-1062`), so it needs its own rule. V

## 4. The gaps, sized

"Stock nodes" means ComfyUI core nodes; where a stock node is named that the repo does not reference, availability on the
pinned ComfyUI is I. Any custom node needs the owner's yes first; none is proposed for installation here.

### 4.1 SDXL (incl. Pony, Illustrious)

| Gap | Size | Needs | Where output could differ |
| --- | --- | --- | --- |
| txt2img parity (built) | S | The physical comparison: 381 driver, owner-gated | Sampler map "approximate" (QUAL-100:93-101); Forge "Automatic" scheduler is Comfy `normal` (`comfy_sdxl_mapping.py:56`); clip skip via `CLIPSetLastLayer` unverified; "Automatic" VAE; torch builds |
| LoRA parity | S | Same-seed check | `LoraLoader` with model = clip strength (`comfy_image_graphs.py:288-300`) versus Forge's own application |
| img2img | S-M | `LoadImage`, `VAEEncode`, `KSampler` denoise; profile and admission stop refusing | Default denoise 0.3, resize modes, seed noise |
| batch / count | S | N jobs or batched `EmptyLatentImage`; variation seeds are dropped with a notice today | Batch seeds (Forge `n_iter` increments) |
| inpaint, outpaint | M | `SetLatentNoiseMask` / `InpaintModelConditioning`; map `mask_blur`, `inpaint_full_res`, padding, fill, invert (`executor.py:3292-3311`); `masked_inpaint.py` stops raising | Forge "only masked" crop-and-paste has no one-node equivalent (crop/composite chain or a custom node) |
| hires fix | M | First pass, `LatentUpscaleBy` or image upscale + encode, second `KSampler` (`hr_scale`, `hr_upscaler`, second-pass steps, resize, denoise, `hr_sampler_name`, `executor.py:2700-2724`) | Largest drift risk: upscaler names, second-pass noise |
| upscale | M | `UpscaleModelLoader` + `ImageUpscaleWithModel`; map Forge upscaler names to files | Names are not Comfy file names; extras mode (`executor.py:3939-3948`) |
| refiner | S-M or retire | `KSamplerAdvanced` two-checkpoint switch; first check whether any recipe uses it | Switch-at rounding |
| face pass, incl. LORA-ID-08 | **L** | No qualified Comfy equivalent under custom-node policy `none` (QUAL-100:88). (a) Impact Pack `FaceDetailer` + detector (I; owner's yes); (b) own nodes in `comfy_nodes/stablenew/` (own code allowed; the existing face nodes are video-only, I); (c) Forge-only until then. LORA-ID-08 needs the same rule on the Comfy pass | Detector (`face_yolov8n.pt`, `hand_*`), mask dilation, crop padding, inpaint settings: the likeliest visible disagreement |
| ControlNet pose | M | `ControlNetLoader` + `ControlNetApplyAdvanced` (in the QUAL-100 graph); the app supplies the skeleton, so no preprocessor (Forge module "None") | Weight, guidance start/end, resize mode |
| ControlNet canny, depth | M-L | Same graph; canny has a stock preprocessor, depth likely a custom one (`comfyui_controlnet_aux`, I; owner's yes) or pre-made maps only | Preprocessor and resolution; `diffusers_xl_canny_full` / `_depth_full` visible to Comfy |
| face reference | **L** | `ComfyUI_IPAdapter_plus` + insightface for FaceID (custom, I) or stay Forge | Preprocessor, weights; hash-pinned files (`controlnet_identity.py:50-56`) |
| sampler/scheduler map | S | Fill the map; unmapped names are refused today | Per-name drift |

### 4.2 Klein 4B

| Gap | Size | Needs | Differ |
| --- | --- | --- | --- |
| txt2img parity | S | Specified: same seeds, blind A/B, Comfy not worse on 6 of 8 people-free prompts (`KLEIN-COMFY-1:39-44`, `study.py:28`); roadmap KLEIN-COMFY-PARITY waits for an idle GPU | Comfy `BasicScheduler` beta + `SamplerCustomAdvanced`; fallback graph 1.1.0 with `Flux2Scheduler` (`KLEIN-COMFY-1:48`) |
| LoRA (Forge max 1) | S-M | Loader in the graph, profile rule; refused today (`comfy_klein_profile.py:272-280`) | Weight handling |
| single-reference edit | M | `ReferenceLatent` graph (qualification code only); `klein_edit_reprocess.py` and `reprocess_builder.py` stop forcing Forge | Reference conditioning |
| NAG negatives, face pass | M / L | Rows KLEIN-COMFY-2, -3 exist; Forge refuses both for Klein too | New features, not parity gaps |

Klein 4B warm timing, 22 December 2026, one PC, before and after PR 1200 (KLEIN-COMFY-OVERHEAD, StableNew's own wait
removed). Blocks Forge, ComfyUI, ComfyUI, Forge; each one discarded warm-up and 8 measured pictures of one repeated prompt.
Median per picture: ComfyUI 5.0 s to 4.15 s, Forge 2.55 s to 2.9 s (rise not looked into). Spread inside an arm after: Forge
0.3 s, ComfyUI 0.5 s, so Forge is still faster and stays the default. ComfyUI's log accounts for 1.86 s of its 4.15 s. With a
new prompt per picture the order was seen to reverse (about 9 s Forge, 5 s ComfyUI); this design did not measure that.

### 4.3 Z-Image and FLUX.1

| Gap | Size | Needs | Differ |
| --- | --- | --- | --- |
| Z-Image Comfy leg | **L** | `comfy_zimage_*` in the Klein-Comfy pattern (opt-in identity, files via `extra_model_paths.yaml`, frozen graph, probe); loader nodes likely core (I) | Fixed recipe Euler/Beta, 9 steps, cfg 1.0, distilled 9.0 (`forge_zimage_profile.py:88-94,357-377`) |
| Z-Image LoRA pins (v3/v8) | M | As `src/assets/zimage_lora_pins.py` on Comfy; Forge flow only mechanically qualified (`ZIMAGE-LORA_qualification.md`, parked) | Weights |
| Z-Image img2img, inpaint, upscale, face pass | M, M, M, L | As SDXL; upscale proof from LIM-ZUP (6 of 6 good on Forge) | As SDXL |
| FLUX.1 Comfy leg (txt2img + 3 LoRAs) | **L** | New profile and graph; dev **GGUF** needs the ComfyUI-GGUF custom node (the held IMG-KLEIN9B-GGUF row needs it too; owner's yes); schnell likely stock (I) | Fixed Euler/Simple; quantisation path |

FLUX.1 has no img2img, mask, hires, face pass or ControlNet on Forge either (`forge_flux1_profile.py:364-386`). Qwen-Image
and Ideogram 4.6 need no move; their open work is their own qualification and feature rows.

## 5. What choosing a backend costs today

How the app decides (all V):

1. Config `image_backend_default` = `webui` or `comfyui`; unknown fails closed, blank is `webui`
   (`image_backend_types.py:43-62`; `src/utils/config.py:822`). The engine-settings radio writes it and applies to new
   jobs at once (`src/gui/engine_settings_dialog.py:64-70,766-772`).
2. NJR build stamps the id by `normalize_image_backend_options`: explicit `image.backend_id`, then
   `required_backend_for_model` (resolvers Klein-Comfy, Ideogram 4.6, Ideogram 4, Qwen, `model_backend_routing.py:50-55,138-148`),
   then the default (`image_backend_types.py:138-197`; `njr_compiler.py:248-250`, `prompt_pack_job_builder.py:754-757`).
   A persisted id is never rewritten; old records with none resolve as A1111 (`:37`).
3. No fallback: a Comfy-stamped job that needs hires is refused, not sent to Forge (`image_backend_registry.py:34-41`).
   The setting is a whole-app switch with refusals, not a per-feature chooser.
4. The queue classifies by that frozen id (`src/queue/backend_dependency.py:78-137`): only `forge_webui` / `a1111_webui`
   image jobs are `REQUIRES_WEBUI`; any other id, **including `comfyui`**, is `UNRESOLVED` ("unknown_image_backend"), and
   everything except independent video is held by a WebUI outage (`:57-61`). A Comfy image job is held by a Forge outage and
   the startup hold exactly like a Forge job.
5. The hand-off gate returns `NOT_APPLICABLE` for a Comfy image job (`webui_runtime_handoff_gate.py:146-150,205-214`) and,
   for a Forge job on a cold endpoint, holds (`runtime_cold_start`) and starts Forge (`webui_runtime_handoff.py:259-364`).
   A Comfy image job stops an owned Forge (`prepare_for("comfy")`, `runtime_transition_service.py:101-107`) and the next
   Forge job cold-starts it: a mixed queue pays a model unload and a Forge restart per switch.

If Forge were not started at launch (described, not changed). Forge starts 500 ms after window start when autostart is on
(`src/main.py:258-297,819`; `bootstrap_webui` `:191-230`; 300 s timeout in the managed profile). Without it:

- The startup gate holds the queue as `startup_unverified` until a WebUI probe succeeds (`webui_outage_coordinator.py:157-164,439-481`;
  armed on every normal start, `app_controller.py:529-531`); Comfy image jobs are held by it and the hand-off gate does
  nothing for them, so a Comfy-only queue could sit held. I
- Run submission needs Forge even for Comfy jobs: `pipeline_controller.py:458-465,895-900,943-949` call
  `ensure_connected(autostart=True)` and refuse if not ready; `webui_connection_controller.py:224-377` has no Comfy awareness. V
- A failed Comfy job is treated as a possible WebUI outage (`dispatch_evidence.py:82`; `webui_outage_coordinator.py:179-226`). V
- Samplers and ADetailer model lists are API-only (empty with Forge down); checkpoints, VAEs, upscalers fall back to disk,
  schedulers to defaults; embeddings are disk-only (`webui_resource_service.py:70-108,208-211`; `webui_resources.py:58-197`);
  refresh runs only on WebUI ready or manually (`app_controller.py:2930-2942`). The phone form has no sampler field
  (`phone_control/assist.py:697`, `prompt_edit.py:308`). Model and LoRA pickers work without Forge
  (`base_generation_panel_v2.py:662,1223`; `lora_picker_panel.py:507-514`). V
- Status bar, Launch/Retry, readiness record and outage text are WebUI-only (`src/main.py:336-519`;
  `operator_readiness_service.py:418-480`; `webui_outage_coordinator.py:538-547`). V

ComfyUI is app-managed and lazy, not started at launch (`src/video/comfy_process_manager.py:517-572,677-712`; port 8188, 30 s
timeout); an external ComfyUI is refused for image jobs (`comfy_image_backend.py:828-848`); it is released after each job
except SDXL's 60 s keep-warm (`image_backend_types.py:68-70`; `comfy_image_backend.py:550-621`). Memory floors only warn
(`comfy_image_readiness.py:378-431`). V

So "everything auto-selects ComfyUI" cannot come from flipping the default: jobs using hires, img2img, inpaint, upscale,
face pass or ControlNet would be refused, not routed to Forge, and Forge off breaks submission, holds and the sampler list.
Three independent parts: (a) a per-job chooser (absent); (b) Forge not required for Comfy-only work (classification,
submission gate, outage attribution, lists, readiness text); (c) the unload/restart cost of a mixed queue.

## 6. Recommended order and parity proof

Proof for every step is a MATRIX cell (family x feature x backend; MATRIX-M0..M9, `tools/matrix/` is not on main yet):
same seeds on both backends, checks `ran_pass`/`ran_fail` only, "validated" only at the ledger USABLE bar (canonical run
with peaks plus the owner's PASS/keep with a sitting id), GPU jobs only via the idle-GPU inbox (`src/app/batch_inbox/`).
Existing qualifications are the base: the Klein parity study, the CNET SDXL canny/depth study (`tools/qualification/cnet_sdxl/`,
Forge-only, 24 jobs, row CNET-SDXL-QUAL-RUN), the OpenPose qualification (Forge, running), the 381 driver.

1. **Hand-off first, no family gap.** Comfy-only work independent of Forge; a per-job chooser that picks Comfy only when
   every feature of the job is in the proven set, else Forge (the fallback the owner asked to keep). Proof: unit and
   integration tests with fake backends, including the held-queue cases of section 5; no GPU cell.
2. **Qwen-Image, Ideogram 4.6:** nothing to move; finish their own qualification.
3. **Klein 4B txt2img:** no gap beyond the specified parity sitting. Proof: 6-of-8 blind sitting as cells
   (Klein x txt2img x comfy). Edit and LoRA stay Forge; the chooser routes them there.
4. **SDXL/Pony/Illustrious txt2img + LoRA:** leg built, lacks the physical comparison. Proof: the 381 driver or its matrix
   successor, cold and warm, with and without LoRAs, blind sitting.
5. **SDXL further, by value per effort**, each its own cell and sitting: img2img + batch (S-M); pose ControlNet (M; the
   skeleton needs no preprocessor and the OpenPose qualification gives the Forge reference); hires (M, most drift);
   upscale (M); mask/inpaint (M); canny/depth (M-L); **face pass (L)**; face reference (L). Until Comfy has a face pass,
   packs that enable ADetailer (the usual case, and the whole LORA-ID-08 option) stay on Forge, so SDXL cannot be
   Comfy-by-default for them.
6. **Z-Image, then FLUX.1:** each needs a whole leg. Z-Image first (its features reuse the SDXL gap work); FLUX.1 GGUF waits
   for the owner's decision on the GGUF node. Either can stay Forge-only without blocking the rest.

Five lines: (1) hand-off + chooser; (2) Klein txt2img after its parity sitting; (3) SDXL txt2img + LoRA after the 381
comparison; (4) SDXL img2img, pose, hires, upscale, mask, canny/depth, then face pass and face reference; (5) Z-Image then
FLUX.1 legs. Qwen and Ideogram 4.6 are already Comfy-only.

## 7. Proposed follow-up packages

Model/effort per `docs/ai/workflows/ORCHESTRATED_SESSIONS.md:17-21`. GPU sittings go through the idle-GPU inbox; none
changes a default.

| Id | Outcome | Size | Depends on | Model / effort |
| --- | --- | --- | --- | --- |
| COMFY-FIRST-HANDOFF-1 | Comfy image jobs no longer wait on, start or are blamed on Forge (classification, submission gate, outage attribution, readiness text) | M | none | Opus 5.5 High |
| COMFY-FIRST-LISTS | Sampler, scheduler, detector lists and the phone form work with Forge off | S-M | HANDOFF-1 | Sonnet 5.5 High |
| COMFY-FIRST-CHOOSER | Per-job chooser: Comfy when all features are proven, else Forge; recorded in provenance; opt-in, default unchanged | M | HANDOFF-1, MATRIX-M0 | Opus 5.5 High |
| COMFY-FIRST-KLEIN-SWITCH | Run Klein parity cells; on pass mark Klein txt2img Comfy-eligible | S | CHOOSER, KLEIN-COMFY-PARITY | Sonnet 5.5 Medium |
| COMFY-FIRST-SDXL-T2I | Physical SDXL txt2img + LoRA sitting (cold, warm) and drift table | S | CHOOSER, MATRIX-M3 | Sonnet 5.5 Medium |
| COMFY-FIRST-SDXL-I2I | Comfy img2img, batch, denoise/seed mapping | M | SDXL-T2I | Sonnet 5.5 High |
| COMFY-FIRST-SDXL-POSE | Comfy OpenPose graph, same skeleton input | M | SDXL-T2I, OpenPose qualification | Sonnet 5.5 High |
| COMFY-FIRST-SDXL-HIRES | Comfy hires graph and upscaler-name map | M | SDXL-I2I | Sonnet 5.5 High |
| COMFY-FIRST-SDXL-UPSCALE | Comfy upscale, both modes | M | SDXL-I2I | Sonnet 5.5 High |
| COMFY-FIRST-SDXL-MASK | Comfy mask inpaint and outpaint (crop-and-paste decision) | M | SDXL-I2I | Sonnet 5.5 High |
| COMFY-FIRST-SDXL-CNET2 | Comfy canny/depth (preprocessor decision; owner's yes for a custom node) | M-L | SDXL-POSE | Sonnet 5.5 High |
| COMFY-FIRST-FACEPASS-DESIGN | Choose and prove a Comfy face-pass route incl. the LORA-ID-08 option | L | SDXL-I2I, LORA-ID-08 merged; owner's yes for installs | Opus 5.5 High |
| COMFY-FIRST-FACEREF | Comfy face reference, or a decision to keep it Forge-only | L | FACEPASS-DESIGN | Sonnet 5.5 High |
| COMFY-FIRST-KLEIN-LORA | Klein LoRA on Comfy | S-M | KLEIN-SWITCH | Sonnet 5.5 High |
| COMFY-FIRST-KLEIN-EDIT | Klein single-reference edit on Comfy | M | KLEIN-SWITCH | Sonnet 5.5 High |
| COMFY-FIRST-ZIMAGE-LEG | Z-Image Comfy leg: profile, graph, assets, parity cells | L | CHOOSER | Sonnet 5.5 High |
| COMFY-FIRST-FLUX1-LEG | FLUX.1 Comfy leg (schnell first; GGUF after the owner's decision) | L | CHOOSER | Sonnet 5.5 High |
| COMFY-FIRST-REFINER-CHECK | Find whether any recipe uses the refiner; retire or build the gap | S | none | Sonnet 5.5 Medium |
| DOC-COMFY-STALE | Fix stale statements: ledger rows `HOLD-COMFY-STILL-IMAGE` and `IMG-Q4.forge-vs-comfy-still` ("no Comfy image backend exists", `ledger.v1.json:31-32,1745-1793`), `STATUS.md:136`, `IMG-BAKEOFF` :28 | S | none | Sonnet 5.5 Medium |

## 8. Not verified

The asset registry's family label for specific Pony/Illustrious files; whether the pinned ComfyUI has the nodes marked
"stock" or "likely core"; `webui_family_backend.py:200-446`, the `forge_klein_lora.py` / `forge_zimage_lora.py` bodies, the
ADetailer contract modules and `openpose_compile.py` bodies; every consequence of Forge being off marked I; the running
OpenPose study (only its Forge side is documented in the repo).

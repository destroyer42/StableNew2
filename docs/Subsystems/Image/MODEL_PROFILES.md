# Exact model profiles and model policy

Status: living document, edit in place
Owner area: exact image-model profiles and the model policy projection (`src/image_backends/forge_klein_*.py`, `forge_zimage_profile.py`, `exact_model_profile.py`, `model_policy*.py`, `operation_compatibility.py`, `model_readiness*.py`, `src/pipeline/exact_profile_effective_config.py`, `src/learning/model_comparison.py`)

How to keep this true:
- Change this file in the same PR that changes a profile envelope, adds a profile version, moves a rule between compiler/backend/GUI, or changes a refusal. Edit the existing row or sentence.
- Do not append per-PR sections, dates or test counts. History lives in `git log` and the records listed at the end.
- Labels: **[V]** read in the code when this was written; **[A]** taken from `docs/audits/2026-10-16_repo_audit_and_roadmap.md`, not re-checked.
- Stage, backend, executor and artifact context is in `docs/Subsystems/Image/IMAGE_PIPELINE.md` (sections 1 to 4, 9, 12). This file goes deeper on profiles and does not repeat it.

## 1. Scope and the four concepts

Covered: exact and structural family profiles for Forge, Diffusers and Comfy still-image work, Klein Base 9B, `ModelPolicy`, operation compatibility, effective-config adaptation and global-positive ownership, local asset evidence as it gates dispatch, readiness, and Model Comparison where it touches profiles. Not covered: SDXL ordinary work (generic path), OpenPose (IMAGE_PIPELINE 3.1), video.

SDXL backend row (PR-IMG-COMFY-381): a registry-classified SDXL checkpoint (`_sdxl_policy`) is allowed on `forge_webui`, `a1111_webui` (every feature as before) and `comfyui` (txt2img only: sampler/scheduler mapped by `comfy_sdxl_mapping`, `<lora:>` tags turned into `LoraLoader` nodes resolved by registry SHA, negative prompt and CLIP skip supported; hires, refiner, ADetailer, img2img, upscale and ControlNet refused at Preview). The ComfyUI leg is offline-tested only and not physically qualified; the Forge-vs-ComfyUI comparison is a separate owner-gated run.

Four concepts stay separate (a fifth, advisory recommended generation profiles, is in section 17); most bugs here come from mixing them (`model_policy.py` module docstring):

| Concept | Authority | Never |
|---|---|---|
| Backend identity (`forge_webui`/`a1111_webui`) | Configuration, resolved by `resolve_image_backend_id` / `configured_image_backend_id` | inferred from a model name |
| Model family (`sdxl`, `flux2_klein`, `z_image`, `unknown`, sd1/sd2/sd3/flux) | Exact profile first, else `AssetRegistry` evidence via `RegistryFamilyLookup` | guessed; nothing unclassified is labelled SDXL |
| Exact profile (`{"id","version"}`) | Immutable dataclasses in `forge_klein_profile.py` / `forge_zimage_profile.py`, dispatched by `exact_model_profile.py` | edited after publication |
| Policy (`ModelPolicy`) | `src/image_backends/model_policy.py`, a read-only projection of the profile | an executor, compiler or hash authority |

The GUI, PromptPack editor readiness, Learning and operation compatibility project the policy and are advisory. The compiler and the Forge backend validate every job independently and are final.

## 2. Profiles and envelopes

All three exact-profile dataclasses reuse `KleinAsset` (role, filename, size, SHA-256, models subdir, repo, revision). Both profiles require the Forge backend (`backend_id = forge_webui`) and record the 32e9-byte total-RAM host class (decimal, not GiB; available RAM is recorded only). Below it the job is warned about at Queue and dispatch and runs anyway (owner decision 2026-11-28, superseding Q3's block) [V].

### 2.1 FLUX.2 Klein 4B FP8 (`flux2_klein_4b_fp8`)

| Field | v1 | v2 |
|---|---|---|
| Constructed by | `KLEIN_PROFILE_V1` | `replace(V1, version=2, max_loras=1)` (`KLEIN_PROFILE_V2`) |
| Assets | transformer `flux-2-klein-4b-fp8.safetensors` (4,070,624,520 bytes), text encoder `qwen_3_4b.safetensors`, VAE `flux2-vae.safetensors`; sizes and SHA-256 are in the dataclass | identical |
| Sampling | Euler / Beta / 4 steps / CFG 1.0 (fixed) | identical |
| Geometry | 768x1024 or 1024x1024 | identical |
| Modes | `txt2img` (stage chain exactly `["txt2img"]`, 0 source images); `single_reference_edit` (chain exactly `["img2img"]`, exactly 1 source, denoise 1.0) | identical |
| LoRA | none (`max_loras = 0`) | at most one, txt2img only, only if registry metadata explicitly names Klein 4B (section 7); never with the edit mode |
| Always off | negative prompt, global prompt terms, prompt optimizer, hires, refiner, aesthetic, ControlNet, hypernetwork, ADetailer, upscale, image count other than 1 | identical |

Enforced where:

- Compiler: `apply_klein_compile_policy` (reached through `apply_model_compile_policy` when `klein_selected(config)`) fixes sampling, clears negative and global terms, sets `global_prompt_policy_source = frozen_njr`, turns off optimizer and global flags, stamps `backend_options.image.model_profile = latest_klein_profile().reference()`. Conflicts in geometry, hires, LoRA and stages are refused, not rewritten [V].
- Review edit intent: `prepare_klein_edit_item` (`src/pipeline/klein_edit_reprocess.py`) runs `validate_klein_intent`, freezes the source SHA-256 into `ReprocessSourceItem.metadata[KLEIN_EDIT_METADATA_KEY]`; `klein_edit_config` builds the frozen config. Never inferred.
- Backend, once per NJR before any stage: `ForgeWebUIImageBackend.validate_njr_intent` (from `PipelineRunner._resolve_image_backend_id`). Per stage, before any side effect: `_validate_request`. Both: `validate_profile_intent` -> `validate_klein_intent`, `detect_unsupported_features`, `_vae_conflict`, `_global_term_conflicts` and the LoRA checks. `validate_klein_intent` raises one `KleinProfileError` for all conflicts [V].
- Before the first POST (`_before_dispatch`): host RAM (`check_klein_host_memory`), asset bytes (`verify_klein_assets`), served listing (`_assert_assets_listed`), any LoRA's served binding, an edit's source SHA-256 (`_verify_frozen_source`).
- ComfyUI (`flux2_klein_4b_fp8_comfy`): default [NAG negatives](../../work_packages/KLEIN-COMFY-2_nag_negative_prompt.md).
- ComfyUI v4 (explicit only, `comfy_klein_edit.py`): edits with `{"engine": "comfyui"}`, optional `second_reference`; SHA-256 bound; no LoRA, mask or negative. Other edits stay on Forge.
- [Ideogram 4.6 v3](../../work_packages/IMG-IDEOGRAM46_comfy_text_to_image.md): edits only, never latest.
- Projection: `_finalize_config` overwrites model, sampling, modules (`additional_modules` = text encoder + VAE) and, for edits, `denoising_strength` and drops mask keys. [V]

### 2.2 Z-Image-Turbo (`z_image_turbo_fp8_scaled` v1 to v8; `z_image_turbo_bf16` v1 to v7; limited support)

- Assets: transformer `zImageTurboQuantized_fp8ScaledE4m3fnKJ.safetensors`, text encoder `qwen3_4b_2964436.safetensors`, VAE `flux1AE_v10.safetensors`; pinned to managed Forge revision `forge_revision` (`config/managed_forge_runtime.json`). The text encoder is byte-identical to Klein's under another filename [V].
- Versions: fresh FP8 work freezes v8 and fresh full-precision work freezes `z_image_turbo_bf16` v7 (`latest_zimage_profile(model)`; v8 and bf16 v7 add any LoRA whose own metadata names Z-Image-Turbo, same limits, not GPU-tested outside the two pins; v7 and bf16 v6 add masked inpaint and outpaint, section 2.2g, LIMITS-IMAGE 2026-12-07; bf16 v5 is bf16 v4 plus the LoRA slot (Z9, 2026-12-07); v6 and bf16 v4 are v5 and bf16 v3 plus the upscaler-model upscale mode, section 2.2h, LIM-ZUP 2026-12-05); stored work, and a pack or setting that names a version, keeps it. v2 is v1 plus one ADetailer stage after txt2img in the same job; v3 is v2 plus up to two pinned LoRAs (both below); v4 is v3 (bf16 v2 is bf16 v1) admitting the sizes of section 2.2f; v5 is v4 (bf16 v3 is bf16 v2) adding img2img on one picture (section 2.2g, LIM-IMAGE).
- Full precision (2026-11-29): `z_image_turbo_bf16` v1 is v2 over a different transformer, `zImageTurbo_turbo.safetensors` (12,309,866,400 bytes, BF16, transformer only, SHA-256 `2407613050b809ffdff18a4ac99af83ea6b95443ecebdf80e064a79c825574a6`), with the same text encoder, VAE, envelope, modes and sampling lock. A reference never moves a job between the two files: compile refuses a frozen reference whose transformer is not the selected one, and a configuration naming both files. Forge needs no extra launch flag or option: same `sd_model_checkpoint` + `forge_additional_modules` selection as FP8, and the pinned `forge_unet_storage_dtype=Automatic` keeps BF16 weights as BF16 (`backend/loader.py`); file plus encoder exceed 12 GB VRAM, so Forge offloads. RAM below 32 GB warns and runs. One GPU run (2026-11-29, ten txt2img pictures): median 18.3 s against FP8's 14.7 s, transformer partly offloaded, free RAM down to 0.01 GiB on a 48 GB host (PR-IMG-MODELS-155 has the table). Not a qualification (`qualification_status` `not_gpu_qualified`); ADetailer on this file is not run on the GPU.
- Envelope (v1, and v2's txt2img): Forge only; txt2img only; 1024x1024 only (v4 and bf16 v2: section 2.2f; an ordinary run asking for a size the version does not admit is swapped before validation with a notice, section 5); one image (`batch_size`, `n_iter`, `images_per_prompt` all 1); Euler / Beta / 9 steps / CFG 1.0 / `distilled_cfg_scale` 9.0; CLIP skip 1; no VAE selection; no negative or global prompt text; global flags off; no hires, refiner, ADetailer, upscale (v6 and bf16 v4 admit the upscaler-model upscale: section 2.2h), img2img (v5 and bf16 v3 admit it on one existing picture: section 2.2g), LoRA (v3 admits the two pinned files, below), embeddings, ControlNet, hypernetwork, styles, `alwayson_scripts`, `override_settings`; seed integer in -1..4294967295; prompt non-empty, at most 10,000 characters, natural language only (the regex in `validate_zimage_config` rejects `<`, `>`, `(x:1.2)` weights, `[`, `]`, `embedding:`) [V]. In an ordinary run, hires fix, refiner, restore faces, tiling, styles and a diffusion or latent upscale carried over from another preset are switched off or replaced with a notice, not refused (section 5).
- v3 LoRAs (ZIMAGE-LORA, 2026-11-29): at most two `<lora:NAME:STRENGTH>` tags, NAME the exact stem of a file whose SHA-256 the profile pins (`src/assets/zimage_lora_pins.py`, also in `config/curated_asset_catalog.json`), each strength 0.4 to 1.0 inclusive and both together at most 1.4. A third or repeated tag, another name or a strength over either limit refuses with the reason; nothing is trimmed or clamped. PromptPack adaptation still omits another model's **unpinned** structured pack LoRA and records `lora_dropped_incompatible`. Before dispatch, Forge's LoRA listing must name exactly one file for NAME, with the pinned filename, size and SHA-256 (`verify_zimage_loras`); the job fails if Forge does not report the LoRA as consumed. The face ADetailer pass inherits the job prompt, tag included. `z_image_turbo_bf16` v5 has the same slot (Z9, below section 2.2g); v1, v2 and `z_image_turbo_bf16` v1 to v4 refuse LoRAs. **Not qualified**: one GPU run on clothed subjects showed both files applied (alone and together); their effect on anatomy is untested (`docs/work_packages/ZIMAGE-LORA_qualification.md`).
- v2 ADetailer (owner request 2026-11-29): stage chain exactly `["txt2img", "adetailer"]`. Both passes use the sampling lock (section 2.2e); denoise, detection, mask and prompt wording are the operator's (weighted wording is not refused there; `<lora:>`/embedding tokens, ControlNet and another checkpoint are). The backend reads `/options` back before the pass (checkpoint, modules, pinned sampling options). **Not qualified on the GPU.** Why v1 refused it: v1's envelope was scoped to the single observed txt2img generation (PR-IMG-MODELS-155); no technical incompatibility is recorded, and Forge's Z-Image engine encodes source images for inpainting.
- v2 limits: the pinned ADetailer-Neo builds each masked inpaint without `distilled_cfg_scale`, so Forge would run it at its default shift (3.5), not the txt2img 9.0. The lock (section 2.2e) therefore carries the shift (`SamplingLock.shift`, 9.0): the compile freezes it into the ADetailer stage as `distilled_cfg_scale`, the executor puts it on the request, and the companion extension (1.1.0) sets it on each inpaint it runs (the legacy whole-image request carries it on the outer img2img only, so a job compiled before localized-only keeps the inner passes at 3.5). A stored job without the key sends none. After a StableNew update that changes the companion, run the refresh in `docs/runbooks/managed_forge_runtime.md`. **Not GPU-verified.** Upscale is a v6 and bf16 v4 mode (section 2.2h; the ADetailer shift is not part of it) and img2img a v5 and bf16 v3 mode (section 2.2g). Learning does not offer an ADetailer stage for this profile.
- v2 re-work (ZIMAGE-FU 2, 2026-12-04): ADetailer **alone on exactly one existing picture** (Review's re-work, the guided face/hands actions and the phone's Fix face, hands and both) is admitted for every version with the ADetailer mode, both files, under the sampling lock (section 2.2e). It was refused before: the stage chain `["adetailer"]` was not a listed mode (`zimage_chain_allowed`, `assess_operation`) and the guided-action verdict (`assess_sdxl_target`) read "only SDXL checkpoints" for any exact profile. Now `assess_operation` expects one source picture (two, or none, is `source_image_count`), `assess_sdxl_target` returns status `profile` for ADetailer on an exact profile whose modes list it (no warning: nothing about the profile is unverified here beyond the existing not-GPU-qualified status), and the backend and `validate_zimage_njr` judge the chain with the picture's own size (the record states none, so the txt2img size rule does not apply). Because no earlier stage of such a job loaded the Z-Image files, `ForgeWebUIImageBackend._before_dispatch` selects the pinned checkpoint and module set (through the executor's verified switch, as txt2img does) and then runs the same `/options` readback. Still refused: upscale on versions before v6 and bf16 v4 (section 2.2h), img2img on versions before v5 and bf16 v3 (section 2.2g), v1 (no ADetailer mode), more than one picture, another checkpoint on the ADetailer stage, adapter or embedding tokens in the pass prompt. **Not run on the GPU.**
- Compiler: `apply_model_compile_policy` first replaces the sampling values and negative prompt that the lock of section 2.2e owns, so those never refuse. `apply_zimage_compile_policy` then runs `validate_zimage_config` (so the other inherited values must already be normalized, section 5), `normalize_image_backend_options`, requires Forge and the selected file's own profile, and fills defaults.
- Backend: `validate_njr_intent` -> `validate_zimage_njr` (which also re-validates every enabled stage's `extra` and the NJR scalar fields); `_validate_request` re-validates `execution_config`, stage config, `extra`, seed, image count, VAE; `_before_dispatch` runs host RAM and `verify_zimage_assets`, which requires the StableNew-owned managed Forge, checks `verify_pinned_launch` against the revision, and hashes the exact served paths from `get_models` / `get_module_catalog` (ambiguity refuses). Forge rebuilds both catalogs in place (its UI load or a refresh re-runs `list_models` / `refresh_models`), so a pinned file that is not listed yet, or an unread catalog, is re-read by `await_listed_catalogs` for up to `CATALOG_SETTLE_TIMEOUT_S` (20 s) before the same refusal; two real matches refuse at once. FLUX.1 and Klein's listing check use the same bounded re-read.
- Executor wire seam: `Pipeline.run_txt2img_stage` preserves the exact profile's admitted positive prompt through empty refinement. `project_zimage_wire_payload` keeps only an allow-list of payload keys plus `distilled_cfg_scale`, `send_images`, `save_images=False`, and refuses a `shift` field or a changed prompt. `verify_zimage_dispatch_state` reads `/options` immediately before the POST and refuses unless the 20 pinned sampling options (`SAMPLING_OPTIONS`), the checkpoint and the module set match. Both calls are no-ops for other models. The projection refuses a Z-Image checkpoint that lacks its profile (IMAGE_PIPELINE 2.3).
- Evidence: `backend_metadata["zimage_profile"]` carries the profile's `qualification_status` (FP8: `"one_generation_observed; INSTRUMENTATION_GAP"`). Physical qualification is inconclusive and no repeat attempt is authorized (STATUS.md Holds); do not describe the profile as qualified [V].

### 2.2e Z-Image Turbo sampling lock (`z_image_turbo_sampling` v1, every Z-Image Turbo checkpoint)

Owner rule (2026-11-29): pipeline settings cannot override the publisher and model recommendation for Z-Image Turbo.

- **Data** (one place): `ZIMAGE_TURBO_LOCK` in `src/image_backends/forge_zimage_profile.py`. **Match rule**: the checkpoint name with extension, folder, `[hash]` and separators removed contains `zimageturbo` (`zImageTurboQuantized_fp8ScaledE4m3fnKJ`, `zImageTurbo_turbo`). It is a name rule on purpose: the second file has no exact profile.
- **Locked**: CFG 1.0, 9 steps, sampler Euler, scheduler Beta, and no negative prompt (the global negative included). Also the shift, 9.0 (Forge's `distilled_cfg_scale`; `SamplingLock.shift`): the txt2img wire payload sends it from the exact profile, and every ADetailer pass and every img2img re-work (section 2.2g) on a matching checkpoint sends it too (v2 limits above). Not locked: prompt, seed, size, ADetailer on/off, upscale choices, denoise for img2img/rework.
- **Sources**: [Tongyi-MAI/Z-Image-Turbo model card](https://huggingface.co/Tongyi-MAI/Z-Image-Turbo) (8 forward passes, CFG-free distilled model); the Civitai Z-Image recipe; the WaveSpeed CFG guide for Z-Image Turbo (higher CFG adds artifacts; the negative prompt has no effect at CFG 1).
- **Scope**: every enabled stage that samples with a matching checkpoint: txt2img (with its hires refine pass), img2img and rework, an img2img-mode upscale, and an ADetailer pass whose effective checkpoint matches (a pass on another checkpoint keeps its settings, and keeps the authored negative if it borrowed the base one).
- **Enforcement**: `compile_njr` applies it to every new image record (`src/pipeline/sampling_lock.py`), after a `FROZEN` draft's verification, and `derive_njr` applies it for a tweaked History re-run (`NjrDerivation.fresh`). `apply_model_compile_policy` overrides the locked values before a profile validator reads them, so a conflicting setting is replaced, never refused. Stored jobs, replay, reseed and resume run exactly as recorded.
- **Visible**: `provenance.metadata.sampling_lock` (`note` "locked by the Z-Image Turbo profile", each overridden value as stage/setting/from/to, `negative_prompt_dropped`; names and values only, no prompt text) and the same block in every stage manifest.
- **Surfaces**: the model policy shows the four controls as fixed with that reason (Base Generation locks them; the img2img, ADetailer and upscale cards show read-only values without touching the operator's drafts); History's Regenerate with Changes shows steps and CFG fixed; the phone's rework and prompt-edit descriptors carry kind `fixed`; Learning's designer refuses CFG, Steps, Sampler and Scheduler with the reason, and Preview projects the locked values.

### 2.2f Z-Image sizes (v4 and `z_image_turbo_bf16` v2; owner decision 2026-11-30)

- **Rule** (`ZIMAGE_SIZE_RANGE`, the profile field `size_range`): each side a multiple of 16, and 262,144 (512x512) to 4,194,304 (2048x2048) pixels in total, any aspect ratio. 1024x1024 stays the default. v1 to v3 and bf16 v1 keep 1024x1024 only: their 1024 limit came from the scope of the first qualification (PR-IMG-MODELS-155), not from the model.
- **Sources** (read 2026-11-30): each side divisible by 16: the official [inference code](https://github.com/Tongyi-MAI/Z-Image/blob/main/src/zimage/pipeline.py) and diffusers' [`ZImagePipeline`](https://github.com/huggingface/diffusers/blob/main/src/diffusers/pipelines/z_image/pipeline_z_image.py), neither with a maximum. Pixel range: "512×512 to 2048×2048 (total pixel area, any aspect ratio)" on the [Z-Image model card](https://huggingface.co/Tongyi-MAI/Z-Image). That is the non-Turbo model: the [Turbo card](https://huggingface.co/Tongyi-MAI/Z-Image-Turbo) states no range, and its [official demo](https://huggingface.co/spaces/Tongyi-MAI/Z-Image-Turbo/blob/main/app.py) offers 33 sizes from 774,144 to 2,359,296 pixels. Applying the base model's range to Turbo is an inference; the GPU run below covers part of the range.
- **Surfaces**: the model policy restricts no size choice for these versions (Base Generation width and height stay editable, recipes may set them); the compiler and backend judge the size. Model Comparison refuses a shared size an arm's version does not admit.
- **GPU smoke run** (2026-11-30, commit `74bed050`, FP8 v4, RTX 4070 Ti 12,282 MiB; JobService, queue, `run_njr`, managed Forge; one safe-for-work prompt, 2 seeds per size; a smoke run, not a qualification): all 16 jobs completed and decoded at the requested size. Each image showed one subject, with no black frame, duplicated subject or tiling seen (contact sheets, plus full size for both 2048x2048 images and one 576x1024), and the Forge log reported no NaN.

| Size | Pixels | Job time, seed 1 / 2 (s) | Peak VRAM (MiB) | Lowest free host RAM (GiB) |
|---|---|---|---|---|
| 1024x1024 (reference) | 1,048,576 | 38.9 (loads the model) / 8.9 | 10,360 | 11.6 |
| 576x1024 | 589,824 | 11.2 / 5.4 | 10,600 | 13.0 |
| 768x1024 | 786,432 | 12.3 / 6.9 | 10,022 | 6.6 |
| 832x1216 | 1,011,712 | 14.6 / 8.4 | 10,340 | 6.4 |
| 896x1152 | 1,032,192 | 14.6 / 8.7 | 10,380 | 6.4 |
| 1216x832 | 1,011,712 | 14.5 / 8.7 | 10,338 | 6.3 |
| 1024x576 | 589,824 | 11.0 / 5.4 | 9,844 | 6.4 |
| 2048x2048 | 4,194,304 | 57.1 / 51.7 | 11,458 | 4.0 |

- **Not covered by that run:** sizes under 589,824 pixels (down to the 262,144 floor), very long or narrow shapes, the full-precision file (bf16 v2), and ADetailer or LoRAs at the new sizes.

### 2.2g Z-Image img2img on existing pictures (FP8 v5 and `z_image_turbo_bf16` v3; LIM-IMAGE item 3, 2026-12-04)

Limits audit Z3 (img2img, owner-visible as "201 refusals" from Review's re-work and the phone). Code only: **not run on the GPU**; the plan is `docs/work_packages/LIM-IMAGE_gpu_plan.md`.

- **Admitted**: img2img on **exactly one existing picture**, alone (`["img2img"]`) or with ADetailer after it (`["img2img", "adetailer"]`), under the sampling lock (section 2.2e). Review's re-work and the phone's prompt tweak build it through `ReprocessJobBuilder`. v5 and bf16 v3 are v4 and bf16 v2 with `"img2img"` added to `modes`; `stages` is unchanged, so Base Generation, packs and Learning do not offer it and nothing but a re-work produces it. A stored v1 to v4 or bf16 v1 or v2 record keeps refusing img2img (`stage_unsupported`), as before.
- **Recipe**: Euler, Beta, 9 steps, CFG 1.0, no negative prompt, CLIP skip 1, no VAE selection, `distilled_cfg_scale` 9.0. The lock freezes the shift into the img2img stage (`SamplingLock.shift`, `src/pipeline/sampling_lock.py`) and `Pipeline.run_img2img_stage` puts it on the request (without it Forge runs the re-work at its default shift, 3.5, not the one the picture was made at; a stored job without the key sends none). `_finalize_config` also marks every stage's global-negative flag off, so a re-work (which no txt2img compile froze the global terms for) sends the frozen empty terms and not the legacy default NSFW negative. `_before_dispatch` selects the pinned checkpoint and modules before the request, as for the ADetailer re-work, and the `/options` readback follows. The Klein frozen-source hash check stays Klein-only.
- **Denoise**: the owner's. Any value above 0 and up to 1 is admitted; 0, a negative value or more than 1 is refused (`zimage_img2img_problems`). No range is enforced because none is qualified: the sources this document cites (sections 2.2e and 2.2f) give no img2img strength, no StableNew run of this mode exists, and section 2.2e already lists denoise as "not locked". The mode carries an N1 Preview warning instead (below), and the GPU plan finds a range by a blind sitting.
- **Size**: the rule of section 2.2f (multiples of 16, 262,144 to 4,194,304 pixels). A re-work inherits its picture's recorded size (`inherit_recorded_img2img`), which is often not admitted, so `ReprocessJobBuilder.build_reprocess_job` calls `normalize_zimage_rework` first: size to the nearest admitted one of the same shape (`zimage_size_swap`), CLIP skip to 1, a VAE that is not the pinned one cleared, and a variation seed switched off, each said in the Preview notice (`rework_notices`) and none refused. The caller's configuration is copied, not changed; another model is untouched.
- **Warning (N1)**: the compile attaches `image_mode_unqualified` ("Z-Image img2img is not qualified yet", `model_policy_warnings.zimage_img2img_warning`) as a pending Preview warning. It never blocks; Queue accepts it like the other pending warnings.
- **Masked inpaint and outpaint (FP8 v7 and `z_image_turbo_bf16` v6; LIMITS-IMAGE, audit Z3, 2026-12-07)**: the `masked_edit` mode admits Review's mask and outpaint editors and the phone's "Change the aspect ratio" on one existing picture, as the same img2img request under the same lock. The mask must match the frozen source, so a masked edit's size is judged and never swapped (a source whose size section 2.2f does not admit is refused at Preview); outpaint grows its canvas to a multiple of 16 (`aligned_extents`). The compile attaches `image_mode_unqualified` ("Z-Image masked inpaint and outpaint are not qualified yet"). **Not run on the GPU.**
- **Still refused (real blocks)**: masks and outpaint on versions before v7 and bf16 v6 (`masked_edit_unsupported`, from `OperationRequest.masked`, set from a mask key, a frozen `image_edit_inputs` or the phone's "Change the aspect ratio"), upscale on v5 and bf16 v3 (v6 and bf16 v4 admit it, section 2.2h), more than one picture (`source_image_count`), a txt2img chain that includes img2img, ADetailer before img2img, and the profile's other limits (adapters, ControlNet, LoRA tokens in the prompt; a re-work switches hires, refiner and the other inapplicable settings off with a notice).
- **Backend**: `ForgeWebUIImageBackend._validate_zimage_img2img_request` re-validates the stage independently of the compile, and the stage is judged with the job's chain (a chain that does not name it is refused).
- **LoRA on bf16 (audit Z9, 2026-12-07)**: `z_image_turbo_bf16` v5 is bf16 v4 plus exactly the FP8 line's LoRA rules of v3 on (the same two pinned files and hashes, at most two tags, strength 0.4 to 1.0 each, 1.4 together, the same refusals and served-bytes check). Fresh full-precision work freezes v5; stored bf16 v1 to v4 work keeps refusing LoRAs. **Not qualified**: `qualification_status` is `not_gpu_qualified; lora_not_gpu_qualified` and the model note says so. Forge applied the files on 2026-12-07 (`docs/work_packages/Z9_bf16_lora_slot.md`); anatomy was not judged.
- **Tests**: `tests/pipeline/test_zimage_img2img_rework.py` (admission for both files and both chains, the executor's request, swaps, warning, refusals, stored versions); `tests/image_backends/test_operation_compatibility_158.py`, `tests/app/test_phone_rework_unavailable.py`.

### 2.2h Z-Image upscaler-model upscale (FP8 v6 and `z_image_turbo_bf16` v4; LIM-ZUP, 2026-12-05)

Limits audit Z3 ("upscale"), remainder after img2img. Code only: **not run on the GPU**; the plan is `docs/work_packages/LIM-ZUP_zimage_upscale.md`.

- **Admitted**: the non-diffusion upscale (Forge extras, `upscale_mode="single"`, an upscaler model such as an ESRGAN or 4x model) **alone on exactly one existing picture** (`["upscale"]`), or as the **last stage** of a chain the version already admits (`["txt2img", "upscale"]`, `["txt2img", "adetailer", "upscale"]`, `["img2img", "upscale"]`, `["img2img", "adetailer", "upscale"]`, `["adetailer", "upscale"]`). v6 and bf16 v4 are v5 and bf16 v3 with `"upscale"` added to `modes`; nothing else changes. The wire form is `Pipeline.run_upscale_stage` to `/sdapi/v1/extra-single-image`, a pixel operation on the picture the previous stage wrote; no checkpoint is selected and no diffusion request is made. A stored v1 to v5 or bf16 v1 to v3 record keeps refusing upscale (`stage_unsupported`).
- **No sampling lock on this stage**: the extras upscale never samples, so the Turbo sampling lock (section 2.2e) applies only to the chain's sampling stages (`zimage_chain_samples`). An upscale-only job is therefore not judged on sampler, steps, CFG or prompt, and carries no img2img warning. The upscaler name, resize factor and mode are checked (`validate_zimage_upscale`); a latent upscaler (a name beginning "Latent") is refused because it needs a diffusion pass.
- **Position**: upscale must be the last stage (`zimage_modes_admit_chain` strips one trailing upscale and judges the rest by the same rules as before). `["upscale", "adetailer"]` and `["txt2img", "img2img", "upscale"]` stay refused (the first for the chain order, the second because img2img is a re-work stage only). A chain that is only an upscale needs exactly one source picture (`source_image_count`); a chain with an upscale after txt2img needs none.
- **Still refused (clear reasons)**: **hires fix** (`enable_hr`: "hires fix re-samples the picture with the Z-Image checkpoint, which is not admitted; the plain upscaler-model upscale is, from FP8 v6 and full precision v4") and the **diffusion upscale** (`upscale_mode="img2img"`, a re-sample of the picture at a larger size). Diffusion upscale is a follow-up work package: it needs its own denoise and tile evidence from a GPU run and is not admitted here.
- **Layers**: `assess_operation` (shared preflight, a model-independent trailing-stage rule), `validate_zimage_njr`, `validate_profile_intent`, `ForgeWebUIImageBackend._validate_zimage_upscale_request` (final authority, independent of the compile), the Review reprocess builder and the GUI projection (the upscale card stays enabled for a Z-Image checkpoint).
- **Tests**: `tests/pipeline/test_zimage_upscale.py` (executor-path: upscale alone, txt2img then upscale, img2img then upscale, old-version refusal, hires refusal, diffusion-upscale refusal); `tests/image_backends/test_operation_compatibility_158.py`; `tests/controller/test_review_exact_profile_preflight_158.py`.

### 2.2a Ideogram 4 NF4 (`ideogram4_nf4_diffusers` v1 to v5, Diffusers, not physically qualified)

- Identity: model name `ideogram-4-nf4-diffusers@1874bc70` (whole-name match), snapshot `ideogram-ai/ideogram-4-nf4-diffusers` @ `1874bc70`, read offline from the local Hugging Face cache; offered in Base Generation only when `diffusers_readiness.check_installation` is ready (packages incl. the optional pinned `bitsandbytes==0.50.2` extra, and every pinned file).
- Envelope: `diffusers` backend only; txt2img only; steps choose the preset (12 Turbo, 20 Default, 48 Quality; guidance reversed for Diffusers); sizes (v1) 1024x1024, 768x1024, 1024x768, 768x768, 512x512, from v2 also 1216x832, 832x1216, 1344x768 and 768x1344; v1 to v3 refuse every other size, and from v4 any multiple of 16 from 256 to 2048 a side, at most 6:1, runs, warning (`image_setting_untested`) above the listed sizes. No size added since v1 is GPU-checked (`docs/work_packages/LIM-IDEO_ideogram4_sizes.md`); 1-4 images per job; no negative prompt, embeddings, VAE choice or other stages. JSON prompts must pass the official caption rules and are sent as written. Plain prompts are wrapped (`ideogram4_caption.py`): v1, v2 use mapping 1, a minimal caption; from v3 (IDEO-CAPTION, 2026-12-07) mapping 2 adds a style, a background and one element. A plain prompt warns (`image_automatic_caption`); unqualified.
- **LoRA (v5, fresh work freezes it; not GPU-tested):** one LoRA, strength above 0 up to 2; without one the request is v4's. The file's metadata must name Ideogram 4 (not 4.6). The tag is cut before the caption is made. The child adds the LoRA to the conditional transformer only, refuses DoRA, and stops unless every layer was added (Diffusers only warns). Only such a job needs `peft` (`requirements-ideogram.txt`). Code: `ideogram4_lora.py`.
- Runtime: 110R staged-swap residency in a per-job contained child with an allocator cap, VRAM/RAM floors that warn and load anyway (owner decision 2026-11-28; the cap is 10,445 MiB or the whole card, whichever is less), and teardown proof. Non-commercial licence accepted by the owner. Record: `PR-IMG-120_Ideogram4_Diffusers_Production_Slice.md`.

### 2.2b FLUX.1 [dev] family profile (`flux1_dev_gguf` v1 to v3, Forge, not physically qualified; v3 is v2 plus LoRAs, `IMAGE_PIPELINE.md` section 12)

- Record: `docs/Subsystems/Image/PR-IMG-FLUX-130_Generic_FLUX_Families.md` (owner decisions Q1-Q4, 2026-11-20). Module: `src/image_backends/forge_flux1_profile.py`.
- A **family** profile: the transformer is admitted by its structural layout, not by name or bytes. Any transformer-only file whose bounded header (safetensors table or GGUF tensor table) classifies as `flux1_dev` (`src/assets/flux_variant.py`) in an admitted precision (GGUF Q4_K_S/Q5_K_S/Q6_K/Q8_0, FP8-scaled safetensors) runs under it; its SHA-256 is recorded (`recommended_download` when it equals the pinned `city96/FLUX.1-dev-gguf` Q4_K_S digest, else `derivative_or_other_conversion`), never required. CLIP-L, T5-XXL FP8 and the FLUX.1 AE are pinned by size and SHA-256 and verified on the served paths (`verify_flux1_assets`).
- Envelope: managed Forge `d70373eb` only; txt2img only; Euler / Simple / CFG 1.0 / CLIP skip 1 fixed. v1 (stored work) also fixes 20 steps, distilled guidance 3.5 and the sizes 1024x1024, 896x1152, 1152x896, 832x1216, 1216x832. v2 (LIMITS-IMAGE, audit F1 and F2, 2026-12-07; fresh work freezes it) keeps those as defaults and admits 1 to 150 steps, guidance 0 to 30 and any multiple of 16 from 256 to 2048 a side, with a Preview warning (`image_setting_untested`) for other steps or guidance and for a size above the five. One image; no negative prompt, global terms, prompt optimizer, LoRA, embeddings, VAE choice, input image or other stages. Same 32e9-byte host-RAM class as Klein (a warning, not a block).
- Selection: the compiler stamps the reference only when the registry snapshot records a transformer-only `flux1_dev` layout for the selected checkpoint (the installable lookup `install_variant_lookup`, installed by `src/main.py`); a frozen reference is never upgraded or swapped. The backend re-derives the layout from the served file at dispatch.
- Evidence: `backend_metadata["flux1_profile"]` (`flux1_provenance` + `asset_identity`), `qualification_status = "not physically qualified"`. Policy evidence is `structural_profile`, so `exact_identity_authority` is false and Model Comparison refuses it.

### 2.2c FLUX.1 [schnell] family profile (`flux1_schnell` v1 and v2, Forge)

The standalone schnell layout is identified by the absence of the FLUX.1 guidance embedding. It uses the same
verified CLIP-L, T5-XXL FP8 and FLUX.1 AE modules as dev. The profile freezes four Euler/Simple steps, CFG 1,
and omits distilled guidance from the Forge payload. v2 (LIMITS-IMAGE, F1, 2026-12-07; fresh work freezes it) changes only the sizes, as for dev v2. Physical qualification is pending.

### 2.2d Qwen-Image on managed ComfyUI

- The Qwen-Image 2.1 int8 and 2.1 Turbo int8 profiles retain their exact pinned assets and nodes.
- **LoRAs (2026-12-20, not GPU-tested):** fresh work freezes 2.1/Turbo v3 (graph 1.2.0) and 20B v5 (1.4.0): up to three LoRAs, strength above 0 up to 2, as `LoraLoaderModelOnly` before sampling; tags are cut from encoder text; without a LoRA the graph equals the older one. Metadata must name the model ("Qwen 2.1" counts); 2.1/Turbo and 20B do not mix. "Qwen" or `qwen_image_2` (a trainer's label naming no model; 20B refuses it) fits 2.1 at 4096 wide; 3072 proves nothing (Edit too): add a `.civitai.info`. ComfyUI only logs a wrong shape, so dispatch checks the header (`comfy_qwen_image_lora.py`).
- **Sizes (LIMITS-IMAGE, 2026-12-07):** from 2.1 and Turbo v2 (graph 1.1.0) and 20B v4 (graph 1.3.0) on, any multiple of 16 from 256 to 2752 a side, with a Preview warning (`image_setting_untested`) above the listed sizes; none of those has run. A profile at CFG 1 accepts no negative prompt.
- **8 steps (2026-12-24):** 20B v6 (graph 1.5.0) defaults to 8 steps: pinned Lightning LoRA, CFG 1, shift 3, no negative prompt (notice, never silent). 10 to 50 steps make v5's graph. CFG, shift and the step LoRA follow the count; the file is needed at 8 steps only, is hidden in LoRA pickers and does not count toward the three. Owner-rated at 1328x1328 without other LoRAs only.
- `qwen_image_20b_fp8` v1 admits the standalone 60-block, unscaled E4M3 Qwen-Image DiT layout. The NJR freezes
  the selected checkpoint name and profile reference. Comfy readiness checks the selected file and dependencies
  at Preview. Dispatch verifies the file's header again and records its SHA-256 alongside the pinned encoder and VAE.
- The core-node graph uses Euler/Simple, 20 steps, CFG 4 and shift 3.1. It generates one image from a positive
  text prompt, with the job's negative prompt when it has one (the
  [model card](https://huggingface.co/Qwen/Qwen-Image) passes `negative_prompt` at `true_cfg_scale` 4; the cfg 1
  profiles take none, and global prompt terms stay unsupported). The profile needs the 9.38 GB Qwen2.5-VL-7B FP8 scaled encoder in `models/text_encoders` and
  the pinned Qwen-Image VAE. A uniquely identifiable renamed VAE with the pinned bytes is accepted.
- `qwen_image_20b_fp8` **v2** (LIM-QWEN; graph `qwen_image_20b_fp8_t2i` 1.1.0) admits the model card's 1328x1328 (default), 1664x928,
  928x1664, 1584x1056 and 1056x1584, v1's seven 1-megapixel sizes, and 10 to 50 steps (default 20; the card's example uses 50; not
  measured). Negative prompt, cfg 4, Euler/Simple and shift 3.1 are as in v1 (20 fixed steps, graph 1.0.0). **v3** (graph 1.2.0)
  adds 1472x1136 and 1136x1472, the card's 4:3 sizes rounded to 16. A stored job replays on its own version. No physical
  run yet; the plan is in `docs/work_packages/LIM-QWEN_qwen_image_envelope.md`.
- A shared checkpoint library must be visible to Comfy's `diffusion_models` loader. See the
  [managed Comfy runtime runbook](../../runbooks/managed_comfy_runtime.md). The pre-dispatch floors are 11 GiB
  free VRAM and 28 GiB free RAM; below them the job is warned about and runs (owner decision 2026-11-28). Physical qualification is pending and requires owner authorization.

### 2.3 Klein Base 9B and other FLUX layouts (no profile)

Klein 9B runs on Forge. The October verdict `NO_GO_RESOURCE_RISK` (`PR-IMG-MODELS-151`) was a paper study for 32 GB of RAM. These runs (12 GB card, 64 GB of RAM) overtook it:

- 2026-12-20, fp8 only, ComfyUI trial, 50 steps: 79 to 85 s per picture, peak 10.9 to 11.7 GB of video memory, no memory error.
- 2026-12-22, 27 normal Forge jobs finished, 9 each with fp8, Q6_K and Q8_0 (30 steps, DPM++ 2M Karras, a LoRA), about 81 s each.
- 2026-12-22, fp8 only, recipes compared on Forge: Euler, 28 steps, guidance 4, 1024x1024 took 61 to 79 s; negative prompts work.

Not proven: a best recipe for the two GGUF files, other sizes, a ComfyUI profile, or any other 9B file. The three files are known by exact SHA-256 (`evidence_baseline.py`; their sentence is in `src/image_backends/klein9b_evidence.py`) and have no `(unqualified)` tag or warning on PC or phone. Any other 9B file, or one whose hash is not known yet, keeps a warning: not tested here, tried anyway. This changes words only, never the request (`test_klein9b_tested_files.py`).

The dispatch gate is generic: with no exact profile (and a name other than the Klein 4B transformer), `ForgeWebUIImageBackend._dependency_gate` calls `probe_model_readiness`. `ModelReadiness.blocks_dispatch` is true for a checkpoint without a profile whose header positively identifies a transformer that needs separate files. Since N1 (warn, don't block, 2026-11-25) it runs: the gate records a `policy_warning` (why, which file is missing and its Forge folder, or which listed module to select) and skips the module baseline, so Forge's own selection is used. Where the header evidence fixes the modules (MODEL-FIX, 2026-12-05), `src/image_backends/forge_module_choice.py` keeps the operator's matching selection or, with nothing selected, picks the one listed file per dependency whose structure matches (an encoder with the hidden size the header asks for, plain precision; a VAE with its latent channels), preferring a file a profile or PR-IMG-MODELS-151 names. The set goes with the job (`additional_modules`, recorded as `forge_module_baseline.module_choice`), because the executor's reset after a checkpoint switch would clear it (`You do not have Qwen3 state dict!`). An ambiguous or incomplete set is left as it was. A file that is positively a text encoder or VAE still raises `ForgeUnqualifiedModelError`. Queue from the Pipeline tab freezes the shown warning in `provenance.metadata.accepted_warnings`. Unreadable, ambiguous or unrecognized evidence is "unverified" and keeps the old generic behavior [V].

PR-IMG-FLUX-130 classifies a FLUX transformer into `flux1_dev`, `flux1_schnell`, `flux2_klein_4b`, `flux2_klein_9b` or `flux_unrecognized` (plus a `_bundled` form) from safetensors headers **and GGUF tensor tables**, GGUF 9B files included. Each layout without a profile has its own sentence (`FLUX_VARIANT_REFUSALS`): an unmeasured 9B file is not tested here; a Klein 4B-class file outside the exact profile and unrecognised FLUX layouts have no profile. `ModelPolicy.refusal` carries it to the GUI. A transformer-only DiT of no known layout (`unrecognized_dit`, the installed `flux3Klein_*` transformer) is refused; a text encoder or VAE is `NOT_A_CHECKPOINT`.

## 3. Versioning and frozen work

- The NJR persists only `backend_options.image.model_profile = {"id", "version"}`; the code owns the expectations. A published version is never edited; a change is a new `replace(...)` version registered in `_PROFILES` (Klein) [V].
- Resolution is `resolve_model_profile` (`exact_model_profile.py`): a Z-Image id must equal one of `ZIMAGE_PROFILES`' references exactly (int version, no extra keys); otherwise Klein resolution runs, which accepts only `(id, version)` pairs in `_PROFILES`. A malformed, unknown or unknown-version reference raises `KleinProfileError` / `ZImageProfileError`; it is never read as SDXL [V].
- "Latest" (`latest_klein_profile()`, `_LATEST_PROFILE`, now v2) is used only when constructing new work. It moves to a newer version only after that version's physical qualification succeeds [V].
- Persisted work resolves its own version everywhere that matters: backend `_profile_for(backend_options)`, `policy_for_njr` / `policy_for_model_profile_reference` in operation compatibility, and Learning's frozen `policy_context`. So a v1 NJR still refuses LoRA after v2 exists.
- Replay and reprocess keep an explicit `model_profile` untouched (`normalize_image_backend_options` never overwrites it). On the A1111 backend `_reject_foreign_model_profile` refuses it (`KleinProfileError`, also for Z-Image).
- `prepare_klein_edit_item` builds only Klein edits. Z-Image re-works (img2img, ADetailer alone; from v7 and bf16 v6 masks and outpaint, warned untested): section 2.2g.

## 4. ModelPolicy and the capability registry

`resolve_model_policy(model_name, family_lookup=None)` resolution order [V]:

1. `is_klein_transformer_name` -> `policy_for_profile(latest_klein_profile())`.
2. `is_zimage_transformer_name` -> `policy_for_profile(ZIMAGE_PROFILE_V1)`.
3. Ideogram 4 and the two Qwen-Image 2.1 profiles match their pinned model names.
4. A resolved checkpoint layout can select the FLUX.1 dev or schnell family profile, the Qwen-Image 20B Comfy
   profile, or a precise FLUX or Z-Image refusal. The Z-Image tensor layout leaves the Turbo variant unresolved.
5. Resolved ordinary SDXL uses the SDXL policy. Conflicting, unreadable and unsupported evidence produces an
   unverified policy.

Name matching is whole-name after stripping directory, a ` [hash]` suffix and a weights extension (`_model_key`), never a substring. The canonical checkpoint key (N12) is `src/utils/checkpoint_identity.checkpoint_key`: readiness, observed-execution evidence (N1b), generation-profile identity, Learning recommendations and records, Prompt x Model Matrix readback and queue model grouping all use it, and it also unwraps a picker collision label (`display [internal]`) and stacked hash suffixes. It is derived at read time; stored NJRs, history rows and Learning records keep the spelling they were written with. The backend profile matchers `forge_klein_profile._model_key` and `model_policy._model_key` remain separate copies and must give the same key (Klein's copy does not strip `.gguf`) [V: `tests/utils/test_checkpoint_identity_n12.py`].

`ModelPolicy` content: `controls` (`ControlMode` configurable/fixed/unsupported for sampler, scheduler, steps, cfg_scale, vae, geometry; geometry with `allowed` is a restricted choice), `features` (`Support` supported/unsupported/unverified for negative_prompt, prompt_optimizer, embeddings, lora, hires, refiner, adetailer, controlnet, upscale, with `limit`, `compatibility_policy`, `stages`), `stage_controls` (Klein img2img denoise fixed), `allowed_backends` / `required_backend`, `stages`, `modes`, `prompt_dialect`, `profile_ref`, `note`. Derived properties used as gates: `qualified` (a profile exists), `exact_identity_authority` (profile evidence), `explicit_capabilities` (no `UNVERIFIED` feature), `constrained`, `learning_variables()`.

- `QUALIFIED_REGISTRY_POLICY_IDS = {"sdxl"}` is the only owner-qualified ordinary-checkpoint policy. Qualifying another family means authoring its `ModelPolicy` and adding its id there, with owner approval.
- `policy_for_profile` builds Klein and Z-Image policies from the profile fields (so a profile change flows to the GUI automatically). It is an `isinstance(ZImageProfile)` branch with Klein as the implicit else (audit E2) [V/A]. The Z-Image family string `"z_image"` is a bare literal; Klein has `FAMILY_FLUX2_KLEIN`.
- Compile seams: `apply_model_compile_policy` (one entry point; Z-Image branch, a frozen Z-Image reference without the Z-Image checkpoint raises `ValueError`, Klein through `_COMPILE_POLICIES`, no-op otherwise), `normalize_profile_owned_values` and `prepare_candidate_baseline` (only Z-Image acts; section 5). The PromptPack route evaluates the policy once per prepared prompt through `compile_model_policy`; the returned `ModelPolicyResult` projects onto the nested configuration (`project_nested`, the evaluated mapping) and onto each record's flat payload (`project_flat`, which restores the profile-owned keys the flattening drops and re-checks the payload against the Z-Image profile), so a new family adds its evaluation and its projection in `model_policy.py` (P4-2G) [V].
- GUI projections of the same policy: `src/gui_v2/model_policy_projection.py` (pure) and `src/gui/model_policy_panel_projection.py` (Tk glue: fixed values shown disabled, draft restore), `src/gui/zimage_optional_control_projection.py` (disables Z-Image-unsupported controls, never removes stored intent), `src/gui/model_readiness_presenter.py` (explicit "Check readiness" button, worker thread).
- `src/learning/model_profiles.py` (style priors for Learning) is a different concept; do not merge it with `ModelPolicy`.

The Base Generation panel resolves displayed checkpoint labels to internal resource names before projecting policy. Resource
publication and READY sidebar refresh share validated AppState catalogs. Empty/missing catalogs remain empty in AppState and
notify consumers, including Learning cancellation. The Pipeline panel preserves its working selections and menu presentation;
its last displayed scheduler choices can restore the widget on saved-config load and never establish resource availability.
The transport cannot distinguish failed refresh from a successful empty catalog, so retained choices are presentation only;
consumers must use the published catalog to assess availability. Non-empty model replacements reconcile aliases and preserve
the selected checkpoint; an absent selection is shown as unavailable instead of selecting the first checkpoint.
Resource refresh and saved-recipe restoration reapply the
existing fixed controls. Add to Queue submits the frozen Preview NJRs and clears successful drafts without resetting working
generation settings; no resource projection recompiles or substitutes those records.

## 5. Effective-config adaptation and global-positive policy

The rule: values an exact profile owns are replaced with the profile's own, with a content-free change record; values the operator owns (geometry, counts, seed, stages, assets, optional features) are never touched, so a real conflict is refused. Source intent and the executable config stay separate.

Z-Image is the exception in ordinary runs, never in a Model Comparison arm: settings it cannot apply are switched off or replaced (seed variation: subseed, subseed strength, seed resize; and, LIMITS-IMAGE Z3, hires fix, refiner, restore faces, tiling and styles off, a diffusion upscale to the upscaler-model upscale, a latent upscaler to `R-ESRGAN 4x+`: `reset_zimage_inapplicable`), and a size the version does not admit is swapped for the admitted one nearest by aspect ratio (`snap_zimage_size` / `zimage_size_swap`; owner decision 2026-11-30): in a `size_range` (section 2.2f) the closest pixel count breaks a tie and a shape nothing comes near gets 1024x1024; from a version's `geometries` list (v1 to v3) ties go to 1024x1024. Each change is recorded as `profile_value_normalized`, the size as `{"setting": "size", "from": "570x1010", "to": "576x1024"}`, and the Preview notice names it. Saved settings and PromptPacks are not edited; `validate_zimage_config` still refuses an unswapped size. PromptPack editor Validate reports the swap as an adaptation. Counts (`batch_size`, `n_iter`, `images_per_prompt`, `loop_count`) still refuse.

The same seed-variation swap applies to the other profiles whose frozen graph or pipeline takes one seed (LIM-IMAGE item 2, 2026-12-04): Qwen-Image (2.1, Turbo and 20B), Ideogram 4, and an ordinary checkpoint on the managed ComfyUI backend. `drop_unsupported_seed_variation` records the same `profile_value_normalized` changes and the Preview notice names them; it is not applied to a Model Comparison arm, a frozen job or a stored one (their validators still say "variation seeds are unsupported"), and Forge and A1111 are untouched. Counts, and sizes outside a version's list or range (sections 2.2a and 2.2d), still refuse.

| Profile | Who normalizes inherited values | Global positive terms |
|---|---|---|
| Klein | `apply_klein_compile_policy` clears them (it is a compile policy, not an adaptation) | Cleared and disabled; the backend refuses non-empty `global_positive_prompt` / `global_negative_prompt` |
| Z-Image | `normalize_profile_owned_values` -> `drop_seed_variation`, `snap_zimage_size`, `project_shared_baseline` (seed variation, size, sampling, CLIP skip, VAE, optimizer, prompt channels, global flags) | Composed into the prompt by the compiler, because the Z-Image executor config cannot apply them; flags then forced off |

Call sites that must normalize before `apply_model_compile_policy` for Z-Image [V]:

- PromptPack: `PromptPackNormalizedJobBuilder._prepare_entry` normalizes the executable copy only, keeps `source_config` for adaptation evidence, and composes global positive in the resolution layer (`resolution_layer.compose_global_positive`).
- Generic/matrix builder: `JobBuilderV2` calls `prepare_effective_config` (`src/pipeline/exact_profile_effective_config.py`, contract `effective_configuration/1`): normalize, then compose enabled stored terms in front of the prompt with `merge_global_positive` after `adapt_prompt_for_target`. `EffectiveProfileConfig.evidence()` is the frozen provenance (`normalized`, `global_positive` = `composed`/`not_applied`, `global_negative` = `omitted`, `operations`). The manual prompt is validated, not adapted.
- Model Comparison: `prepare_candidate_baseline` per arm (section 9).
- CLI (`build_cli_njr`) and Learning single-variable `compile_variant` call only `apply_model_compile_policy`; there is no normalization step, so for Z-Image inherited non-profile values (sizes included) are refused by `validate_zimage_config` rather than adapted [V by reading, not run].

Frozen global-prompt policy (`src/pipeline/global_prompt_policy.py`): a config is "frozen" when `global_prompt_policy_source == "frozen_njr"`, both term keys exist, and all five stage flags are present (`has_frozen_global_prompt_policy`). The executor reads terms from the NJR when frozen and falls back to the mutable prompt files (`LEGACY_POLICY_SOURCE`) otherwise (`Pipeline._global_prompt_terms`). `frozen_global_positive_policy` is the read-only `(terms, enabled)` projection after a compile policy has run; the effective ownership of a target is derived from it, never tabulated by family. Prompt-level adaptation (weights, BREAK, LoRA/embedding omission) is IMAGE_PIPELINE 4.4.

## 6. Where each rule lives

| Rule | GUI projection (advisory) | Operation compat (preflight) | Compiler | Runner/backend (final) |
|---|---|---|---|---|
| Backend must be Forge | `ModelPolicy.required_backend`, panel note | `backend_mismatch` | `apply_zimage_compile_policy` (Z-Image) | `validate_profile_intent`; `_reject_foreign_model_profile` |
| Stage chain / mode | `policy.modes`, Review edit checkbox | `stage_unsupported`, `stage_chain_unsupported`, `mode_not_requested` | Klein edit builder; Model Comparison `_require_envelope` | `validate_klein_intent`, `validate_zimage_njr`; `validate_stage_chain` |
| Source image count | n/a | `source_image_count` | `prepare_klein_edit_item` | `validate_njr_intent` (Klein 0/1), `_validate_request` |
| Geometry | `ControlPolicy.allowed` presets | `geometry_unsupported` (only when width/height known) | Model Comparison shared-geometry check | `validate_klein_intent`, `validate_zimage_config`, `_finalize_config` (Z-Image sends an admitted size, else the default) |
| Sampler/scheduler/steps/CFG/VAE | `ControlMode.FIXED` | not assessed | Klein/Z-Image compile policies | Both validators; `_finalize_config` overwrites |
| Negative / global terms | `features.negative_prompt` | not assessed | cleared (Klein), cleared/composed (Z-Image) | `_global_term_conflicts`, `validate_*` |
| Optional features (hires, refiner, ...) | `features.*` | not assessed | not rewritten | `detect_unsupported_features` / `validate_zimage_config` |
| LoRA count and compatibility | `assess_lora_selection` (cache-only resolver) | not assessed | PromptPack LoRA selection manifest | `evaluate_klein_loras` with a refreshing resolver |
| Asset bytes, host RAM, served state | readiness button (names only) | never | never | `_before_dispatch` |

Rule of thumb: the GUI and operation compatibility may say "this will be refused"; only the backend may say "this is allowed". An ordinary SDXL or unverified target is never narrowed by operation compatibility (`assess_operation` returns ready when `policy.qualified` is false).

## 7. Klein v2 LoRA admission

Owner module `src/image_backends/forge_klein_lora.py`; the policy points to it through `LORA_POLICY_KLEIN_4B_EXPLICIT`, and `model_policy_lora.assess_lora_selection` runs the same `evaluate_klein_loras` for the GUI/Learning (so the projection cannot drift from admission) [V].

- Evidence comes only from the `AssetRegistry` record (SHA-256, embedded metadata, CivitAI-style sidecar) via `classify_klein_lora`. Exact whole-value match against `KLEIN_4B_BASE_MODEL_VALUES` -> `compatible`; an anchored other-FLUX identifier or a resolved SD/SDXL/SD3 family -> `incompatible`; Klein evidence plus contradicting evidence or a registry conflict -> `conflicting`; generic FLUX, unknown or no evidence -> `unverified`. Only `compatible` is runnable. Never a filename, Forge listing or operator choice.
- Limits: at most `max_loras` tags (1), weight in (0, 2.0], well-formed `<lora:name:weight>` tags, every NJR-declared LoRA must be in the rendered prompt, `lora_strengths` overrides refused.
- `RegistryLoraResolver(cache_only=True)` is the UI/compile projection (snapshot only, can only make the UI more cautious); the backend resolver refreshes the LoRA kind.
- The local PromptPack LoRA browser projects a worker-returned read-only registry snapshot. It calls the same
  `assess_lora_selection`/`classify_klein_lora` authorities and displays the profile's selection limit without changing
  authored choices. Explicit Klein metadata is labeled possibly compatible, with no physical pairing claim. Ordinary
  family matches require non-filename evidence for both target and adapter; absent or conflicting evidence stays unknown.
  This browser evidence does not refresh the persisted compile snapshot or replace Preview/dispatch admission.
- At dispatch: `_assert_lora_served` requires Forge to list the adapter and (when the registry locations are known) to serve the same file path; after generation `observe_lora_consumption` parses Forge's own `[LORA] Loaded` / mismatch log lines, and an explicit mismatch fails the job (`consumed is False`); `None` (silence) is accepted because Forge caches identical adapter sets.
- PromptPack selection: `src/prompting/pack_lora_selection.py` (contract `klein_lora_selection/1`) freezes the chosen adapter into `NJR.extra_metadata["klein_lora_selection"]` and config metadata; `frozen_selection_problems` re-checks it against refreshed evidence at both `validate_njr_intent` and `_validate_request`. A selection without an exact profile is refused (`ForgeUnsupportedIntentError`).

## 8. Asset identity, readiness and dependency gating

Three different questions, three modules; none implies the next:

| Question | Module | Reads | Result |
|---|---|---|---|
| Are the exact bytes of the profile files installed in the managed Forge? | `forge_klein_assets.py` (`verify_klein_assets`, `verify_zimage_assets`) | Files under the owned Forge `--data-dir` (taken from the manager's launch-session command) | Size + SHA-256, cached by stat identity; mismatch raises `KleinProfileError`. An external or unowned Forge is refused for profile work (`resolve_owned_forge_data_dir`). |
| Is the host big enough? | `forge_klein_readiness.py` (`check_klein_host_memory`) | `psutil`, Windows commit headroom | Hard fail below `min_total_ram_bytes`; availability and commit are evidence only |
| Does an unprofiled checkpoint need parts StableNew cannot qualify? | `model_readiness.py` (pure) + `model_readiness_probe.py` (I/O) | `GET /sd-models`, a bounded safetensors header, then (only if the header says multi-component) `GET /sd-modules` and `/options`; header reads of catalog files via `src/assets/component_evidence.py` | `ReadinessStatus`; `blocks_dispatch` only for a positively identified dependency-bearing, unqualified checkpoint |

- `config/forge_klein_assets.json` mirrors the Klein v1 asset table for the installer (`scripts/install_forge_klein_assets.ps1`); a test pins equality with the dataclass. It has no Z-Image entry; the Python profile is the authority [V].
- `ReadinessStatus.QUALIFIED` needs `profile_verified=True`; no production code passes it, so the GUI shows at most `PROFILE_AVAILABLE` ("assets and runtime not verified here") and the real verification happens at dispatch [V: grep of `src` and `tools`].
- Tri-state reads: `get_module_catalog` and `get_additional_modules` return `None` on failure and `[]` for "Forge answered with nothing"; the legacy `get_vae_models` cannot tell them apart and is treated as unreadable by the probe. Keep that distinction in any new reader.
- Ordinary (non-profile) Forge stages also run `_normalize_module_baseline` after the gate: a non-empty persisted `forge_additional_modules` that differs from what the work needs is replaced through the verified module write, so a previous Klein/Z-Image job's encoder never leaks into an SDXL job. Profile stages skip it (the profile sets its own modules).
- If module cleanup occupies the local options-write slot, the Forge checkpoint write waits within the shared bounded throttle budget and rechecks readiness and write permission. An exhausted wait fails locally before sending the checkpoint write. A sent switch still requires checkpoint readback before generation.
- Asset-compat evidence layers: `src/assets/compatibility.py` (coarse family, conflicts preserved), `checkpoint_structure.py`/`component_evidence.py` (header-only structure), `adapter_evidence.py` (advisory LoRA/embedding family claims; never admits). Only the Klein LoRA module turns evidence into admission.
- `src/image_backends/model_inventory_reconcile.py` is an operator-invoked GET-only comparison of the offline inventory with one running endpoint; it is not on the job path.

### 8.1 Hidden checkpoints (DATA-HOLES)

Pickers (Base Generation and so the batch builder, the refiner, hires and ADetailer checkpoint lists, Photo
Optimize, Learning variable lists, and the phone's checkpoint choices) leave out a checkpoint that
`src/assets/hidden_checkpoints.py` hides: one the recorded list names, or one in a "Not Working" folder. The list is
`hidden_checkpoints.json` in the per-user settings folder. `python tools/record_hidden_checkpoints.py` reports the
checkpoints with no completed job and three or more failed ones (connection and runtime-identity failures alone do
not count); `--apply` records them, `--show NAME` and `--hide NAME` change one. A checkpoint that completed in a
test sweep works and stays. **Show hidden checkpoints** under the Base Generation Model list (shown only when one
is hidden) brings them all back; other lists follow at their next resource refresh. Hiding is not a block: the
selected checkpoint stays offered, stored jobs, recipes and replays that name a hidden one run unchanged, and
request validation still accepts it. Names match by `checkpoint_key`. The Model Evidence Catalog lists everything.

## 9. Operation compatibility and Model Comparison

### 9.1 Operation compatibility

`operation_compatibility.py` (`assess_operation`, `assess_njr`, `require_njr_operation`, `OperationNotSupportedError`) answers from `ModelPolicy` alone. Codes: `backend_mismatch`, `stage_unsupported`, `stage_chain_unsupported`, `mode_not_requested`, `source_image_count`, `geometry_unsupported` (a version with a `size_range` lists its sizes as `ControlPolicy.offered`, which pickers show, and judges any other by `size_rule`). `policy_for_njr` prefers the frozen profile reference, else `resolve_model_policy(base_model)` (latest Klein): an old NJR with a Klein name and no reference is therefore projected as the latest profile while the backend still runs it as an unprofiled checkpoint [V]. Consumers: `src/controller/reprocess_admission.py`, `review_batch_service.py`, `batch_operations_service.py`, `src/review/workflow_adapter.py` (`assess_readiness`), `src/prompting/pack_target_readiness.py`. The edit request must be explicit (`explicit_single_reference_edit` checks that every source item froze `KLEIN_EDIT_METADATA_KEY` with mode `single_reference_edit`).

### 9.2 Model Comparison (`src/learning/model_comparison.py`)

A txt2img-only, PromptPack-row, target-envelope study (`COMPARISON_CLAIM = target_envelope_preference`, `causal_one_variable = False`). `build_comparison_snapshot` is pure and deferred-imports the compiler:

1. Per candidate: `evidence.policy_for(model)` (`CompileEvidence`, registry snapshot only) -> `candidate_ineligibility` (needs `exact_identity_authority` or `registry_evidence`; registry candidates must be in `QUALIFIED_REGISTRY_POLICY_IDS` and `explicit_capabilities`; must support txt2img) -> `_require_envelope` (required/allowed backend, shared geometry in the policy's allowed set, txt2img-only stage flags, hires/refiner/controlnet only if the policy supports them, no aesthetic/hypernetwork for a qualified policy).
2. The arm config is a deep copy of the shared baseline with `model_profile` popped; then `prepare_candidate_baseline` -> `apply_model_compile_policy` (the same compiler seams as section 5) -> `global_positive_ownership`.
3. Shared geometry, counts, seed policy, stages and optional features are never normalized to make an arm qualify; any `ValueError` fails the whole study naming the arm (`_arm_failure`). `verify_arms_admissible` materializes every arm at Preview.
4. Global positive parity (`learning_model_comparison_global_positive/1`): modes `not_requested`, `executor_applied` (the compiled arm still carries executor-applied terms; they must equal the shared text), `compiler_composed` (exactly one `global_positive_composed` adaptation operation). The mode is derived from what the canonical policy left in the arm via `frozen_global_positive_policy`, not from the family. A study without the shared record is a pre-parity study and keeps its old meaning (`_verify_global_positive`; fixture `tests/learning_v2/fixtures/model_comparison_legacy_global_positive_159.json`).
5. `frozen_arm` re-validates a persisted arm without live lookups: arm SHA-256, source-intent digest, `policy_from_context` (a reconstructed policy), `policy_for_model_profile_reference(options)` against the frozen `policy_context`, fixed controls against the frozen config, prompt/embedding/LoRA/global evidence. `materialize_njr` builds the NJR and ends with `validate_profile_njr`, which currently validates Z-Image only (Klein's NJR validation needs live backend evidence and stays in the backend).

Learning's single-variable path uses `src/learning/model_policy_service.py` (`validate_experiment`, `compile_variant`, frozen `policy_context` equality, recommendation preflight). `compile_variant` rejects an experiment whose tested value is overwritten by the compile policy. The Learning recommendation Apply path is not reachable from the UI (STATUS.md).

## 10. Refusal catalogue

Refusals are exceptions raised before any generation POST; there is no shared code namespace.

| Where | Type | Meaning |
|---|---|---|
| Profile intent, assets, served listing, LoRA, source hash | `KleinProfileError` (`ValueError`) | Outside the Klein envelope or unverifiable (total host RAM below 32e9 bytes is a warning, never this error) |
| Z-Image intent, wire seam, dispatch state, assets | `ZImageProfileError` (subclass of `KleinProfileError`) | Outside the Z-Image envelope; one `except KleinProfileError` catches both |
| Hypernetworks, frozen Klein selection without a profile | `ForgeUnsupportedIntentError` | Forge cannot do it |
| Encoder/VAE as checkpoint | `ForgeUnqualifiedModelError` (carries `ModelReadiness`) | Dependency gate |
| Unqualified multi-component checkpoint, unprofiled FLUX layout, unrecognised DiT (N1: runs) | none: `policy_warning` on the result, modules left as they are unless `forge_module_choice` finds the one structural match per dependency | Dependency gate |
| FLUX.1 [dev] family envelope, served layout/precision, auxiliary bytes | `Flux1ProfileError` (subclass of `KleinProfileError`) / `KleinProfileError` | Outside `flux1_dev_gguf` or unverifiable |
| Module baseline unverifiable | `ForgeVAEError` | Could not read or set Forge modules |
| OpenPose or ordered ControlNet units on a profile model | `OpenPoseDispatchError` with `CODE_BACKEND` (`backend_unsupported`) | Conditioning refused for exact profiles; ordered units require registry-verified SDXL on Forge (IMAGE_PIPELINE 3.1) |
| Preflight | `OperationNotSupportedError` (codes in 9.1) | Nothing was queued |
| Learning/Model Comparison | `ValueError` with an operator sentence | Whole study refused; rebuild preview |

`ModelReadiness.reason_code` values (`exact_profile_name_match`, `exact_profile_verified`, `checkpoint_evidence_unavailable`, `checkpoint_header_unreadable`, `no_auxiliary_dependency_identified`, `forge_state_unavailable`, `duplicate_module_names`, `dependency_not_listed`, `selected_but_unqualified`, `dependencies_listed_not_selected`, `served_file_ambiguous`, `component_not_checkpoint`) are stable diagnostics in path-free `as_dict()` records.

Stage methods swallow generic exceptions (IMAGE_PIPELINE 11). Raise a refusal from `validate_njr_intent`, `_validate_request` or `_before_dispatch`, never from inside a stage method.

## 11. Evidence a profile run records

`ImageExecutionResult.backend_metadata["klein_profile"]` (built by `klein_provenance` plus `host_memory_before_dispatch`, `observed` Forge modules/checkpoint, `asset_identity`, `source_image`, and a `lora` block with name, weight, SHA-256, compatibility decision, served binding and log observation) or `["zimage_profile"]`. Z-Image also writes `zimage_effective_request`, `zimage_selection` and `zimage_profile` into the txt2img variant metadata (and so the per-image manifest) from the executor. Evidence is path-free and the admission decision is a snapshot of that dispatch, not a standing qualification claim.

## 12. Invariants

1. A profile version is immutable; new semantics are a new version. Never "upgrade" persisted work (`apply_zimage_compile_policy` explicitly refuses a profile upgrade).
2. Exact identity is whole-name plus byte verification at dispatch; never a substring, a filename guess, or a Forge listing alone. Amended for **family profiles only** (`flux1_dev_gguf`, owner decision Q4 on 2026-11-20): the transformer is admitted by the structural layout of the served file's header, its SHA-256 recorded; every auxiliary stays byte-pinned. A family profile is never an exact-identity authority.
3. The GUI and operation compatibility never authorize; the backend validates every NJR and every stage request independently of how it was built.
4. Conflicting immutable intent is refused, never silently rewritten. Only values the profile owns are replaced, and only at compile time, with recorded evidence.
5. No backend switching and no profile fallback; a missing or unknown profile reference fails closed.
6. Profile work requires the StableNew-owned managed Forge at the pinned runtime; external processes are not adopted (AGENTS.md).
7. Physical qualification is unauthorized for Z-Image (STATUS.md Holds): a new version may be added in code and tests, but `_LATEST_PROFILE` must not move, and nothing here may claim hardware qualification, without owner authorization. (v4 and bf16 v2 were the latest on the owner's 2026-11-30 decision, bf16 v5 on the owner's 2026-12-07 go-ahead for Z9, FP8 v7 and bf16 v6 on the owner's 2026-12-07 limits decision; a size smoke run or a LoRA mechanics run is not a qualification.)
8. Tests never contact a WebUI, model or GPU; assert both the error and that no generation POST was recorded.

## 13. How to test

| Area | Tests |
|---|---|
| Klein profile, assets, LoRA | `tests/image_backends/test_forge_klein_profile.py`, `test_forge_klein_assets.py`, `test_forge_klein_lora.py` |
| Qwen-Image profiles, Preview, and fake Comfy dispatch | `tests/image_backends/test_comfy_qwen_image_profile_comfy100.py`, `test_comfy_image_readiness_comfy100.py`, `test_comfy_image_backend_comfy100.py` |
| Z-Image profile | `tests/image_backends/test_forge_zimage_profile.py` |
| FLUX layouts, GGUF tables, FLUX.1 family profile | `tests/assets/test_flux_variant_130.py`, `tests/image_backends/test_forge_flux1_profile_130.py`, `tests/integration/test_pr_img_flux_130_canonical_path.py` (fixtures `tests/assets/flux_fixtures_130.py`) |
| Backend validation and dispatch ordering | `tests/image_backends/test_forge_webui_backend.py` (with `tests/helpers/fake_webui_transport.py`) |
| Policy and operation compatibility | `tests/image_backends/test_model_policy_130a.py`, `test_operation_compatibility_158.py` |
| Compile policies and effective config | `tests/pipeline/test_klein_compile_policy.py`, `test_zimage_compile_policy.py`, `test_exact_profile_effective_config_159.py`, `test_zimage_effective_config_159.py`, `test_global_prompt_policy.py`, `test_klein_pack_selection_143.py` |
| Readiness and dependency gate | `tests/integration/test_pr_img_models_150_readiness.py`, `tests/gui_v2/test_model_readiness_presenter_150.py` |
| Canonical-path proofs | `tests/integration/test_pr_img_116_klein_canonical_path.py`, `test_pr_img_117_klein_lora_canonical_path.py`, `test_pr_img_155_zimage_canonical_path.py`, `test_pr_img_159_zimage_effective_config.py` |
| GUI projections | `tests/gui_v2/test_model_policy_panel_130a.py`, `test_zimage_policy_projection.py` |
| Learning and Model Comparison | `tests/learning_v2/test_model_comparison_140.py`, `test_model_comparison_compat_158.py`, `test_model_comparison_evidence_145.py`, `test_model_comparison_global_positive_160.py`, `test_model_capabilities_130d.py`, `tests/gui_v2/test_learning_model_policy_130d.py` |

Inject `memory_probe`, `lora_resolver` and a fake client into `ForgeWebUIImageBackend`; use `verify_klein_assets(..., data_dir=...)` as the byte-verification seam; use `clear_verified_cache()` between tests.

## 14. Known debt and traps

- Family branching [A/V]: `policy_for_profile`, `apply_model_compile_policy`, `resolve_model_profile`, `validate_profile_intent`, `ForgeWebUIImageBackend` (17 lines reference `ZImageProfile`, `KleinProfile` or the Z-Image name check) and the executor wire seam are if/isinstance chains (audit C1, E2). The planned `ExactProfilePlugin` protocol (audit P4-5) does not exist; use section 15.
- Misleading names [V]: `forge_klein_profile.py` defines `KleinAsset`, `KleinProfileError` and `_model_key` that Z-Image imports (including a private helper); `check_klein_host_memory`, `KleinReadiness` and `verify_zimage_assets` live in `forge_klein_*` modules; `ExactModelProfile` is `KleinProfile | ZImageProfile`. `KLEIN_PROFILE_VERSION = 1` is exported but unused and is not the latest version.
- Inconsistent version parsing [V]: Klein accepts any int-coercible `version` and ignores extra keys; Z-Image requires an exact `{"id","version"}` dict with an int.
- Normalization is the caller's job [V]: `apply_zimage_compile_policy` validates before it defaults, so a new builder that skips `normalize_profile_owned_values` / `prepare_effective_config` makes Z-Image jobs fail on inherited values. CLI and `compile_variant` are such builders today. Audit C2 lists eight NJR construction sites with uneven policy application [A].
- Stale text [V]: `klein_edit_reprocess.py` docstring says v1, code v2; `normalize_image_backend_options` docstring says it stamps Klein only, but `model_profile_for_model` stamps Z-Image too; `forge_klein_profile.py` still places the installer script under `tools/` (the file is `scripts/install_forge_klein_assets.ps1`) and says "no generic profile registry here" although `model_policy.py` now exists.
- No unqualified-dependency gate for profile names: `_dependency_gate` only runs when there is no profile, and exempts the Klein 4B name; a Klein-4B-named checkpoint without a profile reference follows the generic path [V].
- `Pipeline` global-term fallback: a config that is not frozen reads the mutable global prompt files at run time (`LEGACY_POLICY_SOURCE`); all new builders must freeze (`apply_global_prompt_policy`).
- `_vae_conflict` and `validate_zimage_config` accept different VAE spellings (`""`, `none`, `automatic`, ...); a new profile must scan every alias key (`vae`, `sd_vae`, `vae_name`) like both do (IMAGE_PIPELINE 11).
- Klein edit denoise, Z-Image CLIP skip and a Z-Image size outside the profile are overwritten in `_finalize_config` rather than validated; a changed value in the NJR is silently normalized at the wire for these keys [V].
- The Klein LoRA hard-codes the Klein 4B identifier set; extending it needs a proven metadata form, not a pattern (comment in `forge_klein_lora.py`).

## 15. Changing a profile today

New envelope for an existing model (for example a Klein v3):

1. `forge_klein_profile.py`: add `KLEIN_PROFILE_V3 = replace(KLEIN_PROFILE_V2, version=3, ...)` (add a field to `KleinProfile` only if needed, with a default that keeps v1/v2 meaning), register it in `_PROFILES`. Leave `_LATEST_PROFILE` alone until physical qualification is authorized.
2. Teach every consumer of the changed field: `validate_klein_intent` / `detect_unsupported_features`, `policy_for_profile`, `_finalize_config`, `klein_provenance`, and the backend checks that read `profile.max_loras`.
3. If assets change: `config/forge_klein_assets.json` and its equality test, `verify_klein_assets`, the install script.
4. Tests for old versions must keep passing unchanged (a v1/v2 NJR must behave as before). Add version-pair tests, then update this file.

**Limit records (LIM-PROC).** Every limit of a published profile version has a small metadata record in `src/image_backends/limit_records.json`, keyed by profile id and version (or a surface and its source file): `origin` (model, backend, qualification, licence, resource, safety), the evidence (a path in this repository and a date, or the word `unknown`), the runtime pin and host class it was measured on, and a `review_trigger`. A record never feeds admission or the compiler (a test fails if anything under `src/` reads it), so it is not a second authority and the frozen profile objects stay untouched. A new profile version adds records for its limits in the same pull request (a test names the version that has none). A limit whose origin is qualification or resource but that refuses must carry a `refusal_reason` or be on the explicit "known, to be converted" list in `tests/tools/test_limit_records_lim_proc.py`, which only shrinks: warn (N1) or swap with a notice instead. A change of the Forge, ComfyUI or torch pin or of `config/declared_host.json` (GPU and RAM class) fails that test until each affected record is re-confirmed (`confirmed_on`) or listed for re-qualification. `python -m tools.diagnostics.limit_records` prints the counts; `python -m tools.diagnostics.refusal_tally` counts refusal reasons in the app log and lists a limit refused three or more times as a planning candidate. A qualification record ends with "Not tested, therefore not limits" (`docs/AGENT_OPERATING_MODEL.md`).

New exact profile for another model: follow IMAGE_PIPELINE section 12 (profile file, `exact_model_profile.py`, `model_policy.py`, `forge_webui_backend.py`, builders, readiness, tests). Additions specific to this file: a `normalize_profile_owned_values` branch if it owns inherited values, the global-positive decision (cleared like Klein or composed like Z-Image), an operation-compatibility mode in `ModelPolicy.modes`, a Model Comparison eligibility check (it will need `exact_identity_authority` and an explicit position on every feature), and `QUALIFIED_REGISTRY_POLICY_IDS` only for ordinary registry-evidenced families.

## 17. Recommended generation profiles (advisory, `src/generation_profiles/`)

A recommended generation profile is a typed, versioned set of **partial** Base Generation recommendations (`sampler_name`, `scheduler`, `steps`, `cfg_scale`, `width`, `height`, `vae`) for one model identity, with per-setting evidence. Unlike the four concepts above, it never owns execution or enables a stage; the executable policy stays final. `application.plan_application` skips a value `ModelPolicy` owns and says so; the compiler and backend validate the job regardless.

- Recipe extras (`extras.py`, `src/pipeline/recipe_extras.py`; schema 2 only when present, refused by older apps): the favorite **custom** recipe's prompt text and LoRAs join the pack's at compile, for one job, a batch and a phone run. Repeats are skipped, the recipe's LoRA strength wins; the job keeps the note `model_recipe_extras`.
- Kinds: **research** (code-owned, read-only, `research.py`), **learning** (explicitly confirmed controlled txt2img findings from Learning's Recommendations area, qualified per setting by `src/learning/profile_publication.py` and published only through `GenerationProfileStore.publish_learning_profile`), **custom** (operator saved, editable by writing the next revision). Learning publication accepts only the next immutable revision of the same model lineage; duplicate findings and competing writes cannot overwrite revisions. Missing or malformed profile files give an explicit fallback status and are skipped; the last valid revision keeps being used.
- Identity (`identity.py`): from the exact profile (whole-name plus recorded SHA-256 evidence) or the `AssetRegistry` family via `RegistryFamilyLookup`; never a filename substring. An unverified model gets no profile and a stated reason. A renamed file with the same bytes matches; a same-name file with different bytes conflicts and nothing is applied.
- Built-in executable Research coverage remains SDXL geometry, FLUX.2 Klein and Z-Image (derived from immutable executable profiles): one recipe per Z-Image file, `research-z_image_turbo_fp8_scaled` and `research-z_image_turbo_bf16` (ZIMAGE-FU 3, 2026-12-04). The full-precision recipe takes the FP8 file's values (Euler / Beta / 9 steps / CFG 1.0 / 1024x1024, shift 9 sent by the lock, section 2.2e) because its profile is the same recipe over other weights. It writes no stored job, so stored work replays as recorded. The Model Evidence Catalog (`evidence_catalog.py`, `evidence_baseline.py`) adds per-field sources, scope, reviewed date, confidence, contradictions and backend caveats, including metadata-only unsupported lineages and labeled SDXL implementation hypotheses. Reviewed exact-checkpoint claims extend the existing Research kind only with fingerprint-verified SHA-256 and compatible registry family; exact recommendations precede family starting points, while favorites retain precedence. Low-confidence, contradictory and translation-dependent claims never become executable defaults. Technical metadata stays separate from the seven Base Generation settings. See `PR-IMG-MODEL-EVIDENCE-760.md`.
- The SDXL Turbo Research recommendation uses the compatibility probe's shared recipe (Euler a, SGM Uniform, 4 steps, CFG 1, 512 × 512). It requires a fingerprint-current registry SHA-256, the SDXL base tensor layout and coherent embedded Turbo metadata. The recommendation follows verified byte identity across renames. Where a served file is known, its path must resolve to that verified record. Startup waits for the served model catalog before applying a saved Turbo profile. Favorites retain priority.
- Base Generation resource refresh classifies catalog candidates using bounded headers and registry sidecar provenance. The model menu omits positive non-checkpoints, labels unverified files, and shows existing policy or readiness refusals for unsupported transformers. The VAE menu omits non-VAEs, preview decoders, sidecars and known incompatible families. Four latent channels leave SD 1.x versus SDXL unverified without corroborating family evidence. Unverified entries are selectable by the operator and retain their exact backend names. Executable profiles own locked controls and pinned modules.
- Proposed Experiments uses the same catalog and policy to derive offline v2 qualification drafts (`src/learning/evidence_autopilot.py`; Learning section 3.15). Save/Queue only create Library drafts; Preview compiles without admission. Catalog candidates are hypotheses, never automatic Research/Learning profile publication, application, favorites or startup defaults. Exact Klein/Z-Image ownership and all existing publication thresholds remain final.
- Store: per-user data directory (`LOCALAPPDATA`, else `XDG_DATA_HOME`; `STABLENEW_GENERATION_PROFILE_DIR` overrides it, and tests isolate it): `profiles/custom|learning/<id>/rNNNN.json` (one immutable file per revision), `favorites.json`, `startup_defaults.json`. Mutable files use `atomic_write_json`; Learning revisions `atomic_publish_json` (refuses replacement). Not `presets/`, a PromptPack or `settings.json`. Planned, not built: [states, levels, pin, lock, stamp](../../work_packages/UXM-10_recipe_lifecycle_design.md).
- Learning scope/provenance: each published setting carries `learning_evidence`, actual counts and an evidence digest, with compact scalar publication provenance. Raw prompts, artifact paths and full rating records stay in Learning. Untested settings are unavailable, not copied from the baseline. Registry checkpoint hashes must remain fingerprint-verified; exact executable ID **and version** must match. Incompatible Learning profiles remain readable but cannot apply (nor through startup defaults). Publication refreshes the catalog without selection, application, favoriting or startup-default writes.
- Application: choosing a checkpoint in the Base Generation panel applies the favorite (else the Research) profile to the editable working settings only. Prompt text, stage flags and intent are untouched; a known incompatible or unavailable explicit VAE resets to model default with an explanation, while compatible choices carry forward; a sampler or scheduler the runtime does not offer is reported, not rewritten. PromptPacks, the Job Draft, queued jobs and Preview records are never rewritten. Override OFF keeps each pack's own saved settings; Override ON compiles from the working stage snapshot.
- Startup defaults (`startup.py`, button "Save Current Settings as Startup Defaults" in the Pipeline sidebar): the model identity and name, the selected profile reference, the Base Generation values, the stage flags and the stage settings. Never saved: input or source image paths, masks and anchors, Learning/experiment working state, active or historical jobs, result paths, model assets (`sanitize_stage_settings` drops them by key and by file extension). Restore runs once after the last-run restore, so it wins; it never scans or launches a runtime and reports a model or value the runtime does not offer instead of substituting one. Stage settings load before the final validated Base Generation overlay, so shared card variables cannot overwrite the restored model or reinstate a rejected value; rejected values retain their pre-restore working value. An explicit saved VAE waits for a usable catalog if startup precedes refresh, and unavailable, incompatible or policy-owned values are disclosed. Pending model validation survives partial/empty resource updates and checks the supplied model inventory when it first becomes usable, independent of delayed AppState projection. Notifications use the GUI dispatcher.
- Layering: domain in `src/generation_profiles/` (no Tk, no controller), controller adapter `src/controller/generation_profile_controller.py`, text in `src/gui_v2/generation_profile_projection.py`, widget `src/gui/generation_profile_strip.py`.

## 16. Evidence records

Per-PR records stay in `docs/Subsystems/Image/` as historical evidence. They may describe superseded behavior; the code and this file win.

| Record | Why it matters |
|---|---|
| `docs/Subsystems/Image/PR-IMG-115_FLUX2_Klein_4B_FP8_Target_Hardware_Qualification.md` | Physical evidence behind the Klein envelope and the host-RAM rule |
| `docs/Subsystems/Image/PR-IMG-116_FLUX2_Klein_Forge_Production_Slice.md` | Klein v1: envelope, asset verification, refusals |
| `docs/Subsystems/Image/PR-IMG-117_FLUX2_Klein_LoRA_Qualification_and_Profile_v2.md` | v2 and the LoRA evidence rules |
| `docs/Subsystems/Image/PR-IMG-130A_Model_Family_Capability_Registry.md` | `ModelPolicy` and the four-concept split |
| `docs/Subsystems/Image/PR-IMG-MODELS-150_Installed_Model_Readiness.md` | Readiness statuses and the dependency gate |
| `docs/Subsystems/Image/PR-IMG-MODELS-151_Klein_Base_9B_Feasibility.md` | Paper study of Klein Base 9B, overtaken (section 2.3) |
| `docs/Subsystems/Image/PR-IMG-MODELS-155_ZImage_Turbo_FP8_Forge_Enablement.md` | Z-Image profile and its limited qualification |
| `docs/Subsystems/Image/PR-IMG-MODELS-154B_ZImage_Turbo_Controlled_Physical_Qualification.md` | The one observed generation and the open instrumentation gap |
| `docs/Subsystems/Image/PR-IMG-MODELS-158_Cross_Workflow_Model_Compatibility.md` | Operation compatibility and reproduced failure boundaries |
| `docs/Subsystems/Image/PR-IMG-MODELS-159_ZImage_Effective_Configuration_Adaptation.md` | Effective-config normalization and global-positive composition |
| `docs/Subsystems/Image/PR-IMG-MODELS-160_Model_Comparison_Global_Positive_Parity.md` | Model Comparison global-positive ownership modes |
| `docs/audits/2026-10-16_repo_audit_and_roadmap.md` | Audit C1, C2, E2 and the P4-5 plugin plan referenced above |

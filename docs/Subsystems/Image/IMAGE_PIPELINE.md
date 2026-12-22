# Still-image pipeline

Status: living document, edit in place
Owner area: still-image generation (`src/image_backends/`, the image stages of `src/pipeline/`, `src/assets/`, `src/prompting/`, `src/refinement/`, `src/conditioning/`)

How to keep this true:
- Change this file in the same PR that changes image behavior, ownership, a supported model profile or a safety rule. Edit the existing row or sentence.
- Do not append per-PR sections, dates or test counts. History lives in `git log` and the per-PR records listed at the end.
- Labels: **[V]** read in the code when this was written; **[A]** taken from `docs/audits/2026-10-16_repo_audit_and_roadmap.md`, not re-checked.

## 1. Scope and the canonical path

This document covers still-image generation: txt2img, img2img, ADetailer, upscale, the SDXL refiner and hires fix inside txt2img, one OpenPose ControlNet unit, and the exact model profiles. Video (`src/video/`), training and Learning scoring are out of scope except where they touch image code.

The path is the repository-wide one (authority: `AGENTS.md`, `docs/ARCHITECTURE_v2.6.md` section 7). For an image job it resolves to:

| Step | Image-specific reality | Where |
|---|---|---|
| Intent | PromptPack slot, Pipeline-tab config, Review/reprocess item, CLI, replay source, Learning arm. Each planner keeps its cardinality and source rules and hands one `NjrDraft` per record to `njr_compiler.compile_njr`, the single assembly boundary (P4-2): the generic Pipeline-tab route builds `RAW` drafts (the core runs effective config, model policy, ADetailer, backend options and intent once per record); PromptPack builds `EFFECTIVE` drafts after its own preparation and consumes `JobBuilderV2.plan_expansion` for the randomizer/batch fan-out (P4-2E) | `src/pipeline/prompt_pack_job_builder.py`, `src/pipeline/job_builder_v2.py`, `src/pipeline/reprocess_builder.py`, `src/pipeline/cli_njr_builder.py`, `src/pipeline/replay_njr_compiler.py`, `src/learning/model_comparison.py`, `src/learning/ordinary_njr.py`, `src/pipeline/njr_compiler.py` |
| Compiler | Each builder merges config and calls `normalize_image_backend_options` (stamps `backend_options.image.backend_id` and, for an exact model, `model_profile`). `apply_model_compile_policy` (freezes exact-profile semantics) is called by the PromptPack builder (once per prepared prompt on the nested config through `compile_model_policy`, whose result is projected onto each record's flat payload; `PROMPTPACKS_AND_PROMPTING.md` section 3.1), the generic route (inside `njr_compiler` for its `RAW` drafts) and the CLI builder and by Learning (`src/learning/model_comparison.py`, `src/learning/model_policy_service.py`) [V]; `ReprocessJobBuilder` does not call it and relies on the stamped profile plus operation-compatibility and backend validation. | `src/image_backends/image_backend_types.py`, `src/image_backends/model_policy.py` |
| NJR | Immutable `NormalizedJobRecord` with an `ImageWorkloadSpec`, a tuple of `StageConfig`, frozen `backend_options` | `src/pipeline/njr_core_v26.py` |
| JobService | `JobService.submit_njrs` is the only fresh-submission boundary | `src/controller/job_service.py` |
| Queue/Repository | SQLite `JobRepository` owns the NJR snapshot and lifecycle; the queue and history are projections | `src/queue/job_queue.py`, `src/queue/job_repository.py` |
| Runner | `PipelineRunner.run_njr` builds a `RunPlan`, resolves one image backend for the whole NJR, then hands each stage to its handler in order | `src/pipeline/pipeline_runner.py`, `src/pipeline/run_stage_handlers.py`, `src/pipeline/run_plan.py` |
| Handler | `ImageBackendRegistry` -> backend `execute` -> `Pipeline.run_<stage>_stage` -> WebUI client | `src/image_backends/`, `src/pipeline/executor.py`, `src/api/client.py` |
| Artifacts/History | PNG with embedded provenance, per-image manifest JSON, run metadata, replay descriptor | section 8 |

Stage order is fixed: `txt2img -> optional img2img -> optional adetailer -> optional upscale` [V: `Pipeline` stage methods and the `run_njr` stage branches]. A backend that does not declare every requested stage refuses the whole NJR before any dispatch (`ImageBackendRegistry.validate_stage_chain`); there is no per-stage backend switching.

Replay and reprocess create a new NJR with lineage on the same path. Nothing in the GUI or a controller calls a backend or the executor.

## 2. Backends and layering

### 2.1 Identities

| Backend id | Class | Role |
|---|---|---|
| `forge_webui` | `ForgeWebUIImageBackend` (`src/image_backends/forge_webui_backend.py`) | Default for new work (`NEW_IMAGE_BACKEND_DEFAULT_ID`). Managed Forge Neo, pinned in `config/managed_forge_runtime.json`. Declares no Hypernetwork support and does declare OpenPose conditioning. |
| `a1111_webui` | `A1111WebUIImageBackend` (`src/image_backends/a1111_webui_backend.py`) | Rollback/compatibility. Selected only by explicit `webui_runtime_identity = a1111_webui` (or `STABLENEW_WEBUI_RUNTIME_IDENTITY`). |
| `comfyui` | `ComfyImageBackend` (`src/image_backends/comfy_image_backend.py`) | StableNew's own managed ComfyUI, txt2img only, one image per job, released after every job. Runs (a) the frozen Qwen-Image 2.1 profiles (PR-IMG-COMFY-100, stamped by the model) and (b) registry-classified SDXL checkpoints through the frozen `sdxl_t2i` graph (PR-IMG-COMFY-381, `comfy_sdxl_profile.py` / `comfy_sdxl_mapping.py` / `comfy_sdxl_assets.py`), selected by the operator's `image_backend_default = comfyui` setting. SDXL files are accepted only when the `AssetRegistry` SHA-256 matches a file in a ComfyUI model folder (add the Forge model folder to ComfyUI's `extra_model_paths.yaml`; StableNew never copies models). Hires fix, refiner, ADetailer, img2img, upscale, ControlNet, batches and A1111-only prompt syntax are refused at Preview with "switch the Image backend to Forge". |
| `diffusers` | `DiffusersImageBackend` (`src/image_backends/diffusers_backend.py`) | PR-IMG-120, not physically qualified. Runs only the exact Ideogram 4 NF4 profile (fresh work freezes v5: any vendor size, one LoRA; MODEL_PROFILES.md section 2.2a), txt2img, in a contained child per job (`diffusers_ideogram4_worker.py`, `run_bounded`) after `prepare_for("diffusers")` releases StableNew's own WebUI, Comfy and SVD runtimes. Stamped on new work only by the model (`model_backend_routing.required_backend_for_model`), never by the WebUI identity setting; an explicit persisted id is never rewritten. `docs/Subsystems/Image/PR-IMG-120_Ideogram4_Diffusers_Production_Slice.md`. |

Both are registered by `build_default_image_backend_registry` and both share ONE WebUI-family runtime slot (one endpoint, one `WebUIProcessManager`). Selection rules, all in `src/image_backends/image_backend_types.py` and `src/api/webui_runtime_identity.py`:

- New work: `configured_image_backend_id()` -> `image_backend_default` (Settings: Image backend; `webui`, the default, `comfyui` or `automatic`), where `webui` means the configured WebUI identity, default `forge_webui` (`configured_webui_image_backend_id()`). This is a global default, not per-job switching; precedence is explicit job id, then a model-required backend (Qwen-Image -> `comfyui`, Ideogram 4 -> `diffusers`), then this default. An unrecognized value of either setting raises `WebUIRuntimeConfigurationError`; nothing falls back to another backend, and a model the chosen backend cannot run is refused with guidance, never rerouted.
- `automatic` (COMFY-CHOOSER): `compile_njr` calls `with_automatic_engine` (`src/pipeline/image_engine_choice.py`) once per new job that names no engine. ComfyUI only when every (family, stage, feature) the job uses is in `PROVEN_ON_COMFYUI` and ComfyUI's own offline check accepts it, else the WebUI identity. **The list ships empty, so Automatic picks Forge today.** The job stores the real engine id plus `provenance.metadata.image_engine_choice` (mode, engine, reason), shown in the job comparison. A replay keeps its engine; a re-run with changed settings chooses again. Learning experiments make no choice: their arms stay on the WebUI identity.
- Persisted record with no `backend_options.image.backend_id`: `resolve_image_backend_id` returns `a1111_webui` (`LEGACY_MISSING_IMAGE_BACKEND_ID`). This is deliberately not the new-work default, so old work is never reinterpreted.
- An explicit id in a replay/reprocess source is kept, never rewritten. Replaying A1111-created work while configured for Forge fails closed with `WebUIRuntimeIdentityMismatch` before dispatch (the message tells the operator to switch the setting) [V].
- WebUI-family backend identity is configuration. It is never inferred from a model name or install folder. The one exception is a model that exists only behind a non-WebUI runtime (Ideogram 4 -> `diffusers`, PR-IMG-120): `normalize_image_backend_options` stamps that runtime for new work with no explicit id, and the model's profile refuses any other explicit id; nothing falls back.

### 2.2 Where things actually live

| Concern | Location |
|---|---|
| Neutral contracts: `ImageBackendCapabilities`, `ImageExecutionRequest`, `ImageExecutionResult`, `ImageBackendInterface` | `src/image_backends/image_backend_types.py` |
| Shared stage translation for both identities: `WebUIFamilyImageBackend` (neutral request -> executor config; transition claim; identity guard; `execute`) | `src/image_backends/webui_family_backend.py` |
| Forge-only hooks: profile validation, module-baseline normalization, dependency gate, OpenPose admission, LoRA serving check, profile evidence | `src/image_backends/forge_webui_backend.py` |
| The executor: `Pipeline` with `run_txt2img_stage`, `run_img2img_stage`, `run_adetailer_stage`, `run_upscale_stage` (plus `run_adetailer`) | `src/pipeline/executor.py` |
| Runner entry and backend call: `PipelineRunner._resolve_image_backend_id`, `_execute_image_backend` | `src/pipeline/pipeline_runner.py` |
| Transport: `SDWebUIClient` (A1111 contract, retries, ambiguity classification), `ForgeWebUIClient` (module API) | `src/api/client.py`, `src/api/forge_client.py` |
| Client construction for the configured identity | `src/controller/ports/default_runtime_ports.py` |
| Runtime identity probe and same-session attestation of the managed Forge | `src/api/webui_runtime_identity.py`, `src/api/webui_identity_attestation.py` |
| Runtime transition (release the other StableNew-owned runtime before use) | `src/services/runtime_transition_service.py` |
| Presentation-side capability facts (UI must not advertise what the runtime cannot do) | `src/image_backends/backend_capabilities.py` |

`WebUIFamilyImageBackend.execute` order: `_validate_request` (pure refusal) -> `RuntimeTransitionCoordinator.prepare_for` -> `verify_backend_runtime_identity` -> `_before_dispatch` (Forge: dependency gate, module baseline, profile asset verification) -> `_finalize_config` -> `pipeline.run_<stage>_stage`. Unsupported work must be refused before the first generation POST.

### 2.3 Known layering debt (audit C1) [V/A]

The adapter boundary from PR-IMG-100 is real for backend selection and capability checks, but the executor is effectively the WebUI backend and is not behind it:

- `src/pipeline/executor.py` (about 5.9k lines) lives in generic `src/pipeline`. `WebUIFamilyImageBackend.execute` calls back into `Pipeline.run_*_stage` [V], and `PipelineRunner.__init__` constructs `Pipeline` and requires an `SDWebUIClient` [V].
- Family and feature branches inside the generic txt2img stage [V]: unconditional `project_zimage_wire_payload` and `verify_zimage_dispatch_state` calls (no-ops for other models, refusals for a Z-Image checkpoint without its profile); `zimage_*` manifest keys; the OpenPose `apply_openpose_wire_unit` / `classify_openpose_response` step; SDXL refiner fields; the `sdxl_guarded` launch-profile override in the admission/recovery path; hires fix.
- Family names are also spread through `src/pipeline/prompt_pack_job_builder.py`, `src/pipeline/reprocess_builder.py` (Klein edit items via `src/pipeline/klein_edit_reprocess.py`), `src/pipeline/job_builder_v2.py` and many `src` files that mention "klein" (36 files) or "zimage"/"z_image" (14 files) [V counts at time of writing].
- ARCHITECTURE section 12 forbids family branches in generic orchestration. The planned fix is an exact-profile plugin protocol plus moving the executor into a `webui` package under `src/image_backends/` (audit P4-4, P4-5) [A]. Until then, add model-specific code in `src/image_backends/` and keep new branches in the executor to the minimum the wire format forces.

## 3. Stages

All stages return a variant dict that `ImageExecutionResult.from_stage_result` canonicalizes (`src/pipeline/artifact_contract.py`) and the runner collects into `PipelineRunResult.variants`.

| Stage | Executor method | What it does | Notes |
|---|---|---|---|
| txt2img | `Pipeline.run_txt2img_stage` | Admission (`_admit_stage`: `RuntimeAdmission` in `runtime_admission.py`), global prompt terms, prompt optimizer, model/VAE/module sync (`_ensure_model_and_vae`), drift check, payload, `_generate_images_with_progress`, save each image with embedded metadata, per-image manifest | Hires fix (`enable_hr`, `hr_*`) and SDXL refiner (`use_refiner`, `refiner_checkpoint`, `refiner_switch_at` or `refiner_switch_steps`) are options of this stage, not stages. Refiner fields go at the top level of the payload; nothing in the repo checks that the pinned Forge Neo honors them [V]. |
| img2img | `Pipeline.run_img2img_stage` | Loads the previous stage image as base64, sends img2img through the shared progress and cancellation path (`_generate_images_with_progress`), writes a stage-prefixed output and manifest | Under the Klein profile it is the single-reference edit mode only (denoise 1.0). |
| adetailer | `Pipeline.run_adetailer_stage` -> `Pipeline.run_adetailer` | `localized_only` (every newly compiled job): one request to the managed runtime's companion operation, which runs only the masked face/hand inpaints and returns the masks used; the result is composited against the input and verified before it is written (section 6). `legacy_whole_image` (a stored job without the mode key): an img2img request carrying `alwayson_scripts.ADetailer.args` (face pass, optional hands pass). Both then record effectiveness evidence; carries `stage_history` read from the input image's embedded metadata (`stage_artifact_writer.extract_stage_history`) | Needs `adetailer_enabled` (the backend sets it). Contract of the pinned ADetailer-Neo arguments: `src/pipeline/adetailer_contract.py`; evidence: `src/pipeline/adetailer_effectiveness.py`. |
| upscale | `Pipeline.run_upscale_stage` | `upscale_mode` `single` (extras endpoint with `upscaler`, `upscaling_resize`) or `img2img` (denoised tiled upscale; Z-Image refuses it, `MODEL_PROFILES.md` section 2.2h) | `_maybe_autodowngrade_upscale_for_pressure` can reduce the request under memory pressure (a target of 4.3 MP or more, `UPSCALE_UNSAFE_PIXELS`, lowered to the 2048x2048 budget `UPSCALE_SAFE_TARGET_PIXELS`, on Forge's multiple-of-8 grid, with `pressure_assessment.resize_downgrade` in the manifest saying so; 2.0 of a 1024 picture is 2048x2048 and is admitted whole since UPSCALE-OD, it was cut to 1896x1896 before); the product default `upscaler` is `4xUltrasharp_4xUltrasharpV10` (UPSCALE-OD); an `upscaler` name the endpoint does not list is refused in `SDWebUIClient.upscale_image` before the request, with the listed names ("R-ESRGAN 4x+" is listed by the managed Forge only when `models/ESRGAN/R-ESRGAN 4x+.pth` exists: its upscalers are named by filename). Supported-option defaults: `docs/Subsystems/Image/PR-IMG-FORGE-230_Supported_Option_Defaults_Integrity.md`. |
| ControlNet OpenPose | not a stage | One pre-rendered unit added to the base txt2img request (`alwayson_scripts.ControlNet.args`, `module="None"`) | Section 3.1. |

Common to every stage method [V/A]: model/VAE sync and the drift check are re-implemented in each method (audit C3); a fix in one stage usually has siblings in the others. Runtime admission is one `Pipeline._admit_stage` call per stage (`src/pipeline/runtime_admission.py`, CODE-HEALTH slice 5), and the save, manifest and metadata step is `src/pipeline/stage_artifact_writer.py` (slice 2).

### 3.1 OpenPose ControlNet (SDXL, Forge, base txt2img only)

| Phase | Owner |
|---|---|
| Authoring: slot declaration `controlnet_openpose` (`openpose.v1`) and the reference library under `<WebUI root>/models/OpenPose/` (`AssetKind.OPENPOSE_IMAGE`) | `src/conditioning/openpose.py`, `src/conditioning/openpose_library.py`, `src/conditioning/openpose_catalog.py` |
| Compile: target gate (SDXL checkpoint, Forge, base txt2img), validation, content-addressed job-owned snapshot, `FrozenOpenPose` in the NJR (never image bytes) | `src/pipeline/openpose_compile.py` (`OpenPoseCompiler`, called from `PromptPackNormalizedJobBuilder`), `src/conditioning/openpose_snapshot.py` |
| Capability projection | `src/image_backends/openpose_capability.py` (`assess_openpose_target`) |
| Pre-dispatch admission against what the running Forge advertises (`/controlnet/*`, read-only), SDXL header evidence of the weights | `src/image_backends/forge_controlnet.py` (`validate_openpose_intent`, `admit_openpose`), `src/assets/controlnet_structure.py` |
| Wire step (snapshot re-verified by SHA-256 immediately before POST) and output classification | `apply_openpose_wire_unit` in `forge_controlnet.py`; `classify_openpose_response` in `src/image_backends/openpose_output.py` |

Conditioning is refused, never silently dropped, on any other stage, model family or backend.

Forge registers the ControlNet extension's routes shortly after its main API answers, so a job that carries ControlNet units first waits (bounded, 75 s, polling `/controlnet/model_list`; `ForgeWebUIClient.await_controlnet_routes`) for them; if they never appear, or the extension is disabled, it is refused with the same runtime-unavailable error.

#### Ordered OpenPose, Canny and Depth units

`controlnet_units` is a separate optional slot declaration (`controlnet.v1`) containing an ordered list of at most two
pose, Canny or Depth `controlnet-unit.v1` units (identity units add up to three in all, see below). Each unit names its modality (`openpose`, `canny`, `depth`), library-relative `asset`, model,
enabled flag, strength, guidance interval, control mode and resize mode. It cannot coexist with `controlnet_openpose`.
The published `openpose.v1` declaration and its replay behavior retain their original meaning and admission rules.

`src/conditioning/controlnet.py` owns the new declaration and frozen envelope. `src/pipeline/controlnet_compile.py` is an
adapter called only by the existing PromptPack builder: it requires an SDXL target on Forge by the N1b verdict
(`src/image_backends/sdxl_target.py`: registry SDXL, or observed runs of the checkpoint on Forge with the same
ControlNet modality, are verified;
an unclassified checkpoint compiles with a warning frozen in `provenance.metadata.policy_warnings` that Queue records as
accepted and dispatch never refuses; a positively identified other family or an exact profile is refused), reuses the existing
bounded image reader and content-addressed snapshot writer, and finishes all units before any NJR exists. Reference maps
share the existing `models/OpenPose` library and snapshot home; the directory name does not imply automatic pose detection.
Enabled units are frozen in authored order with independent settings, SHA-256, size, image facts and snapshot identity.
Provenance records `conditioning.controlnet_units`; image bytes never enter the NJR. Disabled units are not executed.

The Prompt tab's Conditioning section authors these units as a guided task (PR-GUI-UX-550): the operator picks what a unit controls (Pose / Body Position, Edges / Structure, Depth / Spatial Layout; presentation labels over the unchanged `openpose`, `canny`, `depth` identifiers), chooses a pre-rendered map from a searchable list with a bounded thumbnail, and sees the installed ControlNet weights ranked by their fit (`src/gui_v2/controlnet_guidance.py`, `src/gui/widgets/controlnet_units_panel.py`, `src/gui/widgets/reference_map_browser.py`). New units carry the canonical defaults; guidance interval, control mode and resize stay under Advanced. A model is offered as a recommendation only when exactly one installed weight has positive SDXL header evidence and a documented identity for the modality; it is never applied or substituted automatically. The editor's readiness text is local evidence only ("Local resources compatible" is not "ready"); canonical Preview and Forge admission remain the authorities, and generation never detects, generates or preprocesses a map (an operator can create one on request, see below). A slot with a legacy `controlnet_openpose` declaration shows it unchanged and offers an explicit, confirmed switch that removes the legacy value without converting it.

`src/image_backends/forge_controlnet_units.py` admits the complete list against Forge's advertised models and modules,
requiring positive SDXL header evidence for every weight and a matching documented model identity. The initial identities
are `thibaud_xl_openpose`, `xinsir_openpose_sdxl`, `diffusers_xl_canny_full`, and `diffusers_xl_depth_full`. The full Canny/Depth
and Thibaud names are documented in the [upstream ControlNet release](https://github.com/Mikubill/sd-webui-controlnet/discussions/2039);
the Xinsir alias is the existing OpenPose contract's documented example. Names are compatibility evidence, not weight
integrity or physical quality qualification. Renamed/unknown weights, ambiguous resources and incompatible modalities
are explicitly refused. No filename substring inference, runtime installation or model substitution occurs.

Only pre-rendered maps with `preprocessor: "None"` are supported for the pose, Canny and Depth modalities (identity units, below, name their own exact preprocessor). Advertising an automatic module does not qualify its
detector resources or behavior, so automatic preprocessing is refused even if the module appears in Forge's list.
The Prompt tab's ordered-unit editor selects, edits and reorders units independently, displays each unit's local
availability, and refreshes references/weight evidence off Tk without changing saved selections. Preview remains the
compile authority; Add to Queue uses those frozen NJRs. Dispatch and replay re-verify every snapshot by hash.

**Map and target problems are shown before a run, never blocked (CN-UX).** `src/conditioning/pose_advisories.py` holds the
warning-only checks. The reference-map list marks a file `(check)` and the picked map says why when (a) the `WxH` in its name
is not its real pixel size, (b) another library file is byte-identical, (c) its canvas shape differs from the job's image size
by more than 10% (Resize and Fill shrinks the figure to the share of the image shown in the text, Crop and Resize cuts the
edges, Just Resize stretches it) or (d) a colour heuristic says it is not coloured lines on a mostly black background (only for
a pose unit; Canny and Depth maps legitimately differ). The list survey reads image headers off Tk on Refresh; the image size
used for (c) is the Base Generation size, so the compile is the authority: `conditioning_advisories`
(`src/pipeline/controlnet_compile.py`), called by the PromptPack builder, adds the same geometry finding for the job's real size
and, when only some slots of a pack declare enabled conditioning, "ControlNet applies to slot(s) N of M" as pending policy
warnings (`controlnet_map_geometry`, `controlnet_partial_slots`) that Preview and the Queue summary show like any N1 warning and
Queue records as accepted. The Conditioning section also says up front, before any unit exists, that ControlNet runs only on SDXL
checkpoints on Forge when the selected target cannot (`target_notice`); saved units are kept and Preview still refuses them.

The executor delegates generic conditioning projection to the adapter: exactly the admitted ordered units join the
existing ControlNet always-on script. Independently populated ControlNet scripts cause a refusal; unrelated scripts
remain intact. Output classification uses metadata plus every input map's decoded identity to reject maps in generation
slots and unknown trailing images before artifact writes. Unit evidence is recorded as `controlnet_units` and backend
evidence as `image_backend_metadata.controlnet_conditioning`.

#### Identity units: a reference picture shown to an IP-Adapter family weight (CL-0, experimental)

CHAR-LIB phase CL-0 (`docs/work_packages/CHAR-LIB_character_library_design.md` sections 3.2, 3.3, 10) adds two modalities to the same
`controlnet.v1` envelope and the same compile, queue, dispatch and wire path (no second compiler, queue or runner): `identity`
(Plus Face, FaceID Plus v2, and InstantID's face adapter) and `identity_keypoints` (InstantID's ControlNet half). They are not
offered by the Prompt tab editor (`MODALITIES` stays the three pose modalities): a declaration is authored in a pack file or by
the CL-S1 screen harness. Differences from a pose unit, all enforced in `src/conditioning/controlnet.py`:

- **The input is a reference picture, not a map.** `asset` names a picture under StableNew's own `<state>/identity_references/`
  (`identity_reference_root`, not the OpenPose library and not under the WebUI tree), read once through the same bounded reader,
  hashed, and frozen as a content-addressed snapshot in `<state>/conditioning_inputs/identity/`. CL-1's Character record will place
  its copied references there. One reference per identity unit (the design's "up to 3 references" waits for CL-1).
- **`preprocessor` is the exact Forge module that runs on the reference**, never `None` and never free text: `CLIP-ViT-H (IPAdapter)`
  (Plus Face), `InsightFace+CLIP-H (IPAdapter)` (FaceID Plus v2), `InsightFace (InstantID)` (the InstantID adapter),
  `instant_id_face_keypoints` (the InstantID ControlNet). It must agree with the documented model (`assets.controlnet_identity`),
  and dispatch requires Forge to advertise that exact name. Pose units still refuse any preprocessor but `None`.
- **Units:** at most two pose or structure units, at most one identity adapter, InstantID's two halves travel together (an adapter
  without its keypoints unit, or the reverse, is refused), and at most three units in all (InstantID plus OpenPose). The wire unit
  for the keypoints half also carries `processor_res: 1024`; no identity unit sets `pixel_perfect` or saves a detected map.
- **Identity models are an exact table, by bytes.** `ip-adapter-plus-face_sdxl_vit-h`, `ip-adapter-faceid-plusv2_sdxl`,
  `instant-id_face-adapter_sdxl`, `instant-id_controlnet_sdxl` (all `.safetensors` in `<WebUI root>/models/ControlNet`), each with its
  companions pinned by SHA-256 and size: the CLIP ViT-H encoder `CLIP-ViT-H-14.safetensors` and the insightface `buffalo_l` and
  `antelopev2` packs in the managed Forge's own `--data-dir` (`models/ControlNetPreprocessor`, `models/insightface/models/<pack>`).
  **No pickle is ever loaded** (decision OD-L7, 2026-12-06): FaceID Plus v2 and the InstantID adapter are admitted only as
  hash-pinned safetensors conversions of the upstream `.bin`; a `.bin`, `.pt`, `.pth` or `.ckpt` name is not an identity model. The
  catalog records both the upstream `.bin` hash and the converted hash (`converted_from`, `verified_conversion`).
- **Readiness refuses, Forge never fetches.** The extension would download a missing encoder or `antelopev2` at first use and
  insightface would fetch `buffalo_l`. Before any request, `forge_identity_files.verify_for_backend` (called from the Forge backend's
  admission) checks every file the frozen identity units need by exact size and SHA-256 (cached by stat identity, so the 2.5 GB
  encoder is hashed once), refuses an ambiguous same-stem duplicate, and names each missing file at once; it needs the managed Forge's
  data folder, resolved through the same owned-launch authority as the Klein assets, and refuses otherwise. A reinstall to a new Forge
  revision folder starts with an empty data folder, and if the A1111 home ever gains a `ControlNetPreprocessor` folder Forge would
  look there instead, so re-verify after either. Offline: `config/curated_asset_catalog.json` has seven `identity-*` resources
  (capability `identity_unit.*` / `identity_companion.*`, re-derived from the product pins); the registry cannot see the Forge data
  folder, so `tools/asset_readiness_report.py --refresh --forge-data-dir <data dir>` hashes those exact names, and without it they
  are `incomplete` (`root_not_inspected`), never `missing` and never `verified`.
- Licences: Plus Face, the InstantID parts and the encoder carry Apache-2.0 card tags; the FaceID weights and the insightface packs
  are research-only wording, accepted by the owner for personal, local, non-commercial use (OD-L6).
- The geometry advisory skips identity units (a reference's size says nothing about the result).

Deterministic coverage: `tests/conditioning/test_identity_units_cl0.py`, `tests/image_backends/test_forge_identity_cl0.py`,
`tests/assets/test_identity_catalog_cl0.py`, `tests/integration/test_identity_units_cl0.py` (fake files and the fake Forge
transport only). **Not established by these tests:** that a real Forge loads each converted safetensors and applies the identity,
that the keypoints unit and an OpenPose map agree, VRAM fit with the 2.5 GB ControlNet plus an adapter and encoder on 12 GB, and
any likeness. That is the CL-S1 screen, which needs its own GPU go.

#### Operator-created reference maps (PR-IMG-CNET-230)

"Create map from image..." beside a unit's map picker turns one source image into a pre-rendered map, saves it into the same
`models/OpenPose` library and attaches it to a unit only when the operator presses Save & Use. It never submits a job and
changes no contract: a saved map is an ordinary library image, so the existing compiler freezes its SHA-256-verified bytes and
Forge receives the same `preprocessor: "None"` unit as for a hand-supplied map. Owners: `src/conditioning/reference_map/`
(`service.py` is the one blocking seam, `source.py`, `canny.py`, `depth.py`, `pose.py`, `providers.py`, `library.py`),
`src/gui_v2/reference_map_flow.py` (toolkit-neutral state, latest-wins, cancel, stale results dropped) and
`src/gui/widgets/reference_map_dialog.py` (thin Tk).

- Source: read once through the library's bounded reader (byte, side, pixel, format, decompression limits), EXIF-transposed to
  RGB (alpha over white); the file hash and the oriented-pixel hash are recorded before inference and the file hash is re-checked
  before publication (a drifted source refuses Save & Use).
- Canny: deterministic OpenCV CPU path with frozen luma, blur, thresholds, polarity and RGB convention, at the source's size.
  Depth: Depth Anything V2 Small through Transformers on CPU in a contained child process (`run_bounded`, no GPU, offline,
  `trust_remote_code=False`, safetensors only); the prediction is resized to the source and mapped min-max, nearest brightest;
  NaN/infinity or a flat map refuses. OpenPose: DWPose ONNX (person detector and whole-body estimator) in the same kind of child
  process, drawn by one pure OpenPose skeleton renderer; no confident person means no map, and missing hands or face are disclosed
  warnings. A provider that cannot run reports precise reason codes (`runtime_missing:onnxruntime`) and nothing falls back to
  another map type; manual pre-rendered selection stays available.
- Auxiliary identity comes from `config/curated_asset_catalog.json` and `AssetRegistry` (kind `AUXILIARY_MODEL`) through
  `src/assets/resource_readiness.py`: pinned files must be byte-verified, the verified files are copied into a private staging
  directory while re-hashed, and a wrong hash refuses before any inference. The catalog pins no digest for the small
  configuration JSON files, so those are recorded with a disclosed warning rather than verified. Nothing is downloaded.
- Publication: `models/OpenPose/created/<modality>-<first 16 hex of the map SHA-256>.png`, written atomically with a no-overwrite
  link, never over an existing file, refused if the folder is a link or leaves the library, read back through the library
  reader; an adjacent `<name>.stablenew-map.json` records method, version, config, source and result hashes, auxiliary file
  hashes, runtime versions and warnings (no path, source bytes, landmarks or prompt).
- Readiness is five separate claims, and only the first three have deterministic evidence: (1) the dependency is available
  (cheap probe, `runtime_missing:<module>` otherwise); (2) the weight files are byte-verified inside the resource's own
  `models/StableNewAux/<resource-id>/` directory and staged (identical bytes in another resource's folder never count); (3) the
  contained CPU inference is callable (fake-module tests of the worker glue only); (4) the output is correct against an upstream
  reference, and (5) the physical map quality is qualified - neither of which is established. DWPose decoding and BGR
  preprocessing follow the reference implementation from memory and its code revision is not pinned by the catalog, so installing
  `onnxruntime` (pinned in `constraints/windows-py314-cu130.txt` and `requirements.txt`; absent from an environment that has not
  been re-bootstrapped, where OpenPose reports `runtime_missing:onnxruntime`) is not evidence of correct pose output. Depth
  quality is likewise unqualified.
- ControlNet weight readiness (`src/assets/resource_readiness.py`) keeps integrity (digest), architecture (SDXL header) and
  identity (the documented model name for the modality, defined once in `src/assets/controlnet_identity.py` and used by
  production admission) apart; only all three together give `ready_for_use`. The catalog also lists fp16 Canny/Depth files that
  production admission does not accept (`diffusers_xl_canny_fp16`, `diffusers_xl_depth_fp16`): they verify as bytes but are
  reported `unsupported` (`controlnet_identity_not_admitted`), not runnable.

Deterministic coverage: `tests/integration/test_pr_img_cnet_220.py`, `tests/gui_v2/test_controlnet_units_220.py` and the
existing OpenPose suites. This establishes plumbing and refusals, not physical two-unit fidelity, VRAM fit or performance.
The accepted Forge batch-directory override limitation in the OpenPose evidence record also applies to these units.
Missing Canny/Depth weights remain an executable-capability refusal; the feature never downloads them.

### 3.2 Frozen masked img2img from Review

Review's mask editor compiles one still image through the existing reprocess/image-edit builder and admission boundary.
The initial target is an SDXL checkpoint on Forge (`src/image_backends/masked_inpaint.py`, projecting ModelPolicy through
the N1b SDXL verdict); an unclassified family previews with a warning that Queue records as accepted, while exact profiles,
other backends and positively identified other families are refused, never substituted or silently unmasked.

`src/pipeline/image_edit_inputs.py` reuses bounded image validation and the OpenPose snapshot writer under the existing
mutable state home, `state/image_edit_inputs`. `config.img2img.image_edit_inputs` (`stablenew.image_edit.inputs.v1`) records
the original path and source/mask snapshot paths, SHA-256, byte count, dimensions and format. The source input path and
`ImageEditSpec.mask_image_path` point at these job-owned snapshots; the NJR contains no image bytes. Masks are nonempty
grayscale PNGs matching source geometry, white changes / black preserves (`inpainting_mask_invert=False`, original fill).

Admission verifies original-source drift plus snapshot content; missing, corrupt or changed inputs refuse the whole request.
The img2img executor re-verifies snapshots and base64-encodes those same inspected bytes, avoiding a second mutable-file
read before the generation payload. Original working files may subsequently change without changing an admitted job's
inputs. Persisted replay/retry input checks include the mask digest. Queue, cancellation, backend identity, NJR schema,
repository ownership and output/history contracts are unchanged. CPU tests establish input/payload contracts; physical
masked-output acceptance remains a separate owner-authorized run.

### 3.3 Frozen outpainting from Review

Outpainting reuses section 3.2: one img2img NJR (`ImageEditSpec.operation="outpaint"`, `inpaint_full_res=False`) whose source
is the original on an extended canvas and whose mask marks only the new area. `src/pipeline/outpaint_canvas.py` (pure Pillow)
derives, deterministically, an expanded size of (W+left+right, H+top+bottom), the original at (left, top) unscaled, the empty
area filled by replicating the nearest boundary pixel (`edge_replicate.v1`, corners included) and a binary mask (black over the
original, white elsewhere). The original is first normalized (`exif_transpose_rgb_flatten_white.v1`: EXIF orientation applied,
alpha flattened over white, RGB; other color modes refused). Feathering is the backend's `mask_blur` only.

`config.img2img.image_edit_inputs` gains `original` (a third content-addressed snapshot of the original bytes) and `outpaint`
(`stablenew.image_edit.outpaint.v1`: extents, original SHA-256, original/expanded size, original bounding box, padding, mask and
normalization policies, the preservation policy). Both are required together, and the stage config's `edit_operation: "outpaint"` binds them (deleting the record cannot downgrade
the job to an unpreserved masked edit). `verified_inputs` (admission and the executor's pre-dispatch check) re-derives the canvas
from the original snapshot and compares pixels, so a forged record or substituted snapshot refuses before queueing or dispatch;
admission also re-reads the live original file and refuses if it changed after Preview (after admission the job runs from the
frozen snapshot, so later edits to the working file cannot change it); replay checks include the original snapshot. No NJR schema
change and no image bytes in the NJR; lineage `parent_artifact_id` is the original's digest.

Original-pixel preservation is enforced at the existing img2img artifact-finalization boundary (`Pipeline.run_img2img_stage`),
not by backend behavior: the result must decode as a still image of exactly the approved expanded size, then the canonical
decoded original is pasted at its bounding box and the PNG is published through the one existing writer. A wrong-sized,
corrupt or uncompositable result publishes nothing (the stage fails; the generation POST is never replayed). The finalized
manifest carries `outpaint` evidence (`preservation_applied`, original digest, protected-region digest, bounding box,
extents, sizes). The backend can still blend the seam inside the exterior; only the original pixels are guaranteed. Physical
output quality is not qualified.

## 4. Model profiles, policy and adaptation

### 4.1 Exact profiles

An exact profile is an immutable, versioned contract. The NJR persists only `backend_options.image.model_profile = {"id", "version"}`; the code resolves that to the immutable expectations. A published version is never edited; a change is a new version. Persisted work keeps the version it froze.

| Profile | Id / version | Envelope (summary) | Code |
|---|---|---|---|
| FLUX.2 Klein 4B FP8 | `flux2_klein_4b_fp8` v1 and v2 (`latest_klein_profile()` is v2) | Forge only. Euler / Beta / 4 steps / CFG 1.0; 768x1024 or 1024x1024; modes txt2img and `single_reference_edit` (img2img, exactly one source, denoise 1.0); no negative prompt, no global terms, no optimizer, hires, refiner, ADetailer or upscale. v1 admits no LoRA; v2 admits exactly one explicitly Klein-4B-compatible LoRA on txt2img. Total host RAM at least 32e9 bytes. | `src/image_backends/forge_klein_profile.py` |
| Qwen-Image 20B FP8 | `qwen_image_20b_fp8` v1 to v5 | Managed ComfyUI, structural checkpoint identity, pinned encoder/VAE, txt2img only. v5 (2.1 and Turbo: v3) take LoRAs (`MODEL_PROFILES.md` 2.2d). No GPU run. | `src/image_backends/comfy_qwen_image_profile.py` |
| FLUX.1 [dev] / [schnell] | `flux1_dev_gguf` v1 to v3 / `flux1_schnell` v1 to v3 | Managed Forge, standalone transformer layout, pinned modules, txt2img only. v3 takes up to three LoRAs whose own metadata names FLUX.1 dev or schnell (strength above 0, up to 2); not tested on the GPU. Physical qualification is pending. | `src/image_backends/forge_flux1_profile.py` |
| Z-Image-Turbo FP8 (limited support) | `z_image_turbo_fp8_scaled` v1 to v8 | Forge only, txt2img (details in `MODEL_PROFILES.md` section 2.2; v2: optionally then ADetailer, or ADetailer alone on an existing picture; v5 and full precision v3: also img2img, alone or before ADetailer, section 2.2g; neither is GPU-qualified; v6 and full precision v4: also the upscaler-model upscale, alone or last, section 2.2h; FP8 v7 and full precision v6 add masked inpaint and outpaint, section 2.2g; FP8 v8 and full precision v7 take up to two LoRAs, pinned or with metadata naming Z-Image-Turbo (GPU-tested with the pins only); hires fix and the upscale stage's img2img mode are switched off with a notice, and refused in a frozen job), sizes in multiples of 16 from 512x512 to 2048x2048 pixels in total (v4; v1 to v3: 1024x1024 only; others are swapped with a notice), one image, Euler / Beta / 9 steps / CFG 1.0 / `distilled_cfg_scale` 9.0; natural-language positive prompt only (no weights, brackets or embeddings; `<lora:>` only where the version takes LoRAs); no negative prompt; pinned Forge sampling options verified before dispatch. Physical qualification is inconclusive (STATUS.md Holds). Every Z-Image Turbo checkpoint is also under the sampling lock (`MODEL_PROFILES.md` section 2.2e). | `src/image_backends/forge_zimage_profile.py` |
| Klein Base 9B | none | Not qualified (verdict `NO_GO_RESOURCE_RISK`); since N1 it runs with a warning. The handling is generic, not a name check: for any positively identified dependency-bearing, unqualified multi-component checkpoint the Forge dependency gate returns a warning that says why and what makes it work (`src/image_backends/model_policy_warnings.py`), records it in the result's `policy_warning` and leaves Forge's module selection as it is (no module baseline write) unless `src/image_backends/forge_module_choice.py` finds a set the header evidence fixes, which is then selected with the job (`MODEL_PROFILES.md` section 2.5). A file that is positively a text encoder or VAE is still refused (`ForgeUnqualifiedModelError`). The picker labels such models `(unqualified)`; a real block (missing profile files, wrong precision, missing Qwen install) stays `(unsupported)`. | `src/image_backends/model_readiness.py`, `src/image_backends/model_readiness_probe.py`, `ForgeWebUIImageBackend._dependency_gate` |

Dispatch seam: `src/image_backends/exact_model_profile.py` (`ExactModelProfile`, `resolve_model_profile`, `validate_profile_intent`, `validate_profile_njr`, `profile_prompt_refusal`). A malformed, unknown or unknown-version reference fails closed (`KleinProfileError`, `ZImageProfileError`); it is never reinterpreted as SDXL. Model identity matching is whole-name (`is_klein_transformer_name`, `is_zimage_transformer_name`), never a substring heuristic.

Asset identity (size + SHA-256 of the exact files Forge will load) is verified before dispatch: `src/image_backends/forge_klein_assets.py` (`verify_klein_assets`, `verify_zimage_assets`), expected values in `config/forge_klein_assets.json`, install helper `scripts/install_forge_klein_assets.ps1`. Klein LoRA admission and served-LoRA binding: `src/image_backends/forge_klein_lora.py`, `src/image_backends/model_policy_lora.py`. Host-memory gate: `src/image_backends/forge_klein_readiness.py`.

### 4.2 Model policy and capability registry

`src/image_backends/model_policy.py` is the single capability/operator-policy answer: `resolve_model_policy(model_name, family_lookup=...)` returns a `ModelPolicy` (family, evidence level, allowed backends, stages, per-control `ControlPolicy` of configurable/fixed/unsupported, per-feature `FeaturePolicy`, prompt dialect). Resolution checks pinned names first, then uses local family evidence for structural profiles, ordinary SDXL and specific refusals. Only SDXL (`QUALIFIED_REGISTRY_POLICY_IDS`) is a qualified registry policy; sd1, sd2, sd3 and flux are labelled but unqualified. Nothing unclassified is ever labelled SDXL.

Four concepts stay separate: backend identity (configuration), model family, exact profile, policy. The GUI, Learning and PromptPack editor project the policy and are advisory. The compiler and the backend are final.

Compile-time seams in `model_policy.py`:

- `apply_model_compile_policy(config)`: the one compile entry point; dispatches to the selected profile's compile policy.
- `normalize_profile_owned_values(config, changes)` and `prepare_candidate_baseline(config)`: replace inherited values the exact profile itself owns (sampling, CLIP skip, VAE, optimizer, global prompt terms and flags) before validation. For an ordinary Z-Image run (not a comparison arm) the first also switches off seed variation and swaps a size the profile version does not admit for the nearest admitted one by aspect ratio, with a Preview notice (`MODEL_PROFILES.md` sections 2.2f and 5). Counts, the main seed, stages, assets, optional features and every other model's geometry are never touched, so a genuine conflict is still refused.
- `drop_unsupported_seed_variation(config, changes)` (LIM-IMAGE item 2, 2026-12-04): Qwen-Image, Ideogram 4 and an ordinary checkpoint on the managed ComfyUI image backend take one seed (their frozen graphs and pipeline have no variation node), so a fresh run that carries a subseed, subseed strength or seed resize left on by another model has them switched off with the same `profile_value_normalized` records and Preview notice as Z-Image, instead of being refused. Forge and A1111 keep their variation seeds. It runs from `prepare_effective_config` (generic builder, so `njr_compiler.prepare_image_config`) and inline in the PromptPack builder, never from `apply_model_compile_policy` or `prepare_candidate_baseline`: a frozen job's validator, a Model Comparison arm and a stored job replayed as recorded still refuse the value. Tests: `tests/pipeline/test_variation_seed_swap_lim_image.py`.
- `normalize_zimage_rework(config, model, changes)` (LIM-IMAGE item 3, 2026-12-04): the Z-Image img2img re-work counterpart. `ReprocessJobBuilder.build_reprocess_job` runs it on a copy of the configuration when the model is a Z-Image Turbo file whose profile lists img2img (FP8 v5, full precision v3): the picture's size goes to the nearest admitted one, CLIP skip to 1, a foreign VAE is cleared and a variation seed is switched off, with Preview lines in `rework_notices`; it then attaches the `image_mode_unqualified` pending warning. It is not part of `prepare_effective_config`, because a re-work compiles with `PolicyState.EFFECTIVE` (no model compile policy); the sampling lock still applies. Tests: `tests/pipeline/test_zimage_img2img_rework.py`.
- Generic builder: `prepare_effective_config` in `src/pipeline/exact_profile_effective_config.py` normalizes and composes global positive terms for an exact Z-Image selection; the core (`njr_compiler.prepare_image_config`) calls it before `apply_model_compile_policy` for generic `RAW` drafts and for each PromptPack record's flat payload. The PromptPack builder does the equivalent inline for Z-Image and keeps source intent separate from the executable config.
- Global prompt policy: `src/pipeline/global_prompt_policy.py` (`has_frozen_global_prompt_policy`); the executor applies global terms only when not already composed by the compiler.

### 4.3 Cross-workflow compatibility preflight

`src/image_backends/operation_compatibility.py` answers "can this requested operation run on that resolved target?" from `ModelPolicy` alone (`assess_operation`, `assess_njr`, `require_njr_operation`; codes such as `backend_mismatch`, `stage_chain_unsupported`, `source_image_count`, `geometry_unsupported`). It is a projection, not an authority. Consumers: `src/controller/reprocess_admission.py`, `src/controller/review_batch_service.py`, `src/controller/batch_operations_service.py`, `src/review/workflow_adapter.py`, `src/prompting/pack_target_readiness.py` (PromptPack editor readiness). A target without an exact profile (ordinary SDXL, unknown families) is never narrowed here.

### 4.4 Prompt compatibility and adaptation (`src/prompting/`)

| Module | Role |
|---|---|
| `prompt_compatibility.py` | `project_prompt_target`: describes what the target policy means for the current prompt (severity `info`/`advisory`/`action_required`). Never rewrites. |
| `prompt_adaptation.py` | `adapt_prompt_for_target` and `adapt_structured_prompt`: deterministic, policy-driven adaptation (flatten A1111 weighted attention, `BREAK` to paragraph boundary, omit channels/assets the target does not support). No family or model-name conditionals; plans carry operation codes, never prompt text. |
| `pack_target_readiness.py` | PromptPack editor readiness (structure vs target) from in-memory state. |
| `prompt_optimizer_*`, `stage_policy_engine.py`, `prompt_splitter.py` | The prompt optimizer used by the executor (`Pipeline._run_prompt_optimizer`). Disabled and refused under exact profiles. |

Optimizer deduplication preserves attention syntax in concept identity: implicit `(phrase)`, `[phrase]`, nested groups and different explicit weight representations are distinct from unweighted text and from each other. Identical chunks still follow the existing deduplication policy, independently per polarity. A LoRA or embedding inside a surrounding attention group keeps that group intact; it is not extracted into a different scope or replaced by an empty weighted wrapper. Embeddings compiled from PromptPack or Learning structure render as backend invocations (`Name` or `(Name:w)`, `render_embedding_invocation`), which the optimizer treats as ordinary prose and keeps exactly once; the `<embedding:Name>` authoring notation is still extracted by the canonical prefix extraction where it appears in a prompt, but the pinned Forge Neo strips it before tokenization, so it is never consumption evidence. Ordinary inline LoRA references retain their existing placement policy and verbatim names/weights. The PromptPack compiler freezes the resolved optimizer mapping into the NJR; the GUI cannot override it after queue admission. Prompt Tab output is an editor illustration, compiled Preview is input/configuration evidence, and an observed outbound prompt requires actual execution evidence. The txt2img executor still applies PromptPatch, global terms, aesthetic terms, optimizer and stage policy before dispatch; no transformation order or exact-profile policy changes.

Aesthetic prompt fallback in both txt2img and img2img uses the same `render_embedding_invocation` renderer, unweighted (`Name`); the script's `weight`, learning rate and slerp settings are not prompt attention. Backend-safe names are preserved exactly; unsafe names fail with a payload-validation error before generation. A selected invocation already present in the positive prompt, including a compiled weighted invocation, is not appended again. Aesthetic text keeps its configured polarity, followed by fallback positive text and the selected positive embedding, before the ordinary optimizer and stage policy. Aesthetic Gradients script mode remains separate (`alwayson_scripts["Aesthetic embeddings"]` and its original arguments). This is forward-only execution rendering: stored configuration, PromptPacks and immutable NJRs are not rewritten. Preview does not project this executor-time mutation; the outbound prompt proves request syntax only, and backend consumption still requires the existing response evidence.

The PromptPack compiler calls `adapt_structured_prompt` on structured components before rendering the executable string (`src/pipeline/resolution_layer.py`, `src/pipeline/compile_evidence.py`), so Prompt-tab preview and execution share one rule. Compile-time adaptation is compile-safe: only definitive policy facts and definitive `incompatible` LoRA evidence delete an authored component; missing or conflicting evidence preserves it and the backend's fail-closed admission stays final. Adaptation evidence is frozen into the queued job.

### 4.5 Recommended generation profiles and startup defaults

`src/generation_profiles/` holds advisory, source-backed Base Generation recommendations per model identity (Research, Learning, Custom) and the operator's saved startup defaults. They fill the editable working settings and never enter the canonical path: Intent, Compiler, NJR, JobService and `PipelineRunner.run_njr` are unchanged, the executable `ModelPolicy` stays final, and a profile never enables a stage. Details, evidence classes, store layout and the Learning publication seam are in `MODEL_PROFILES.md` section 17.

## 5. Assets (`src/assets/`)

`AssetRegistry` (`src/assets/registry.py`) is the sole local-file identity authority: offline, streamed SHA-256, safetensors header reading only, duplicate paths grouped by content, hash cache at `state/asset_registry_v1.json` (`src/state/workspace_paths.py`, atomic writes, cross-process lock in `cache_lock.py`). Filename and path are aliases, never identity. It never contacts a WebUI; `WebUIResourceService` (`src/api/webui_resource_service.py`) is the separate read-only answer to what a running WebUI exposes.

| Module | Role |
|---|---|
| `registry.py` | `AssetKind` (checkpoint, vae, lora, embedding, upscaler, controlnet, adetailer, openpose_image, ...), `AssetRecord`, `refresh`, `cached_snapshot`, `locate_checkpoint` |
| `compatibility.py` | Conservative family evidence (`ModelFamily`, `CompatibilityStatus`); conflicting or absent evidence is preserved, never guessed |
| `checkpoint_structure.py`, `component_evidence.py`, `controlnet_structure.py`, `gguf.py` | Bounded header-only structural evidence (SDXL layout, dependency-bearing FLUX-style transformers, ControlNet family, GGUF container) |
| `observation.py`, `bundles.py`, `adapter_evidence.py`, `inventory_report.py` | Tier-1 observational inventory and advisory bundle/adapter evidence; never produce "ready" or "qualified" |
| `cache_diagnostics.py`, `cache_lock.py` | Path-free cache diagnostics; cache transaction lock |
| `resource_catalog.py`, `resource_readiness.py` | Curated acquisition catalog (`config/curated_asset_catalog.json`) and the offline readiness projection over the registry; see below |

**Curated resource readiness.** `config/curated_asset_catalog.json` lists vetted ControlNet weights and auxiliary models (Depth Anything V2 Small, DWPose ONNX, SAM 2.1 Small, Florence-2 Base FT as the native `florence-community` conversion, with the original Microsoft revision kept as lineage; both are used only by Review Smart Review, `GUI/PHOTO_REVIEW_REPROCESS.md` section 3.3.2) with the upstream page, pinned revision, licence declaration and expected SHA-256 where one was independently verified; `hash_basis` records how a digest was established (`hub_lfs_oid` or `pinned_revision_byte_hash`); a missing digest is `pending_verification` and can never yield `verified`. It is guidance, not policy: `resource_readiness.build_report` re-derives what the product can use (`controlnet_unit.*` only for modalities in `src/conditioning/controlnet.py` and SDXL header evidence; everything else is `needs_integration`). Per resource it reports the status (`verified`, `present_unverified`, `missing`, `mismatch`, `ambiguous`, `unsupported`, `needs_integration`, `incomplete`), missing roles, prerequisites and manual acquisition steps, with root-relative labels only. `AssetKind.AUXILIARY_MODEL` (`models/StableNewAux/<resource id>/`; `.safetensors`/`.onnx`/`.json`/`.txt`, contained, size-capped, identity only) is never part of a default `refresh()`. Evidence comes from an explicit streamed-SHA-256 `refresh` of the ControlNet and auxiliary folders or from the stat-validated cache (which cannot prove absence and is reported `incomplete`). Run it with `python tools/asset_readiness_report.py [--refresh] [--json out]`; the Debug Hub's Model Resources tab shows the same projection from two buttons, on a tracked worker with latest-wins delivery. Nothing downloads, installs, loads a model, selects a model or enqueues work. Tests: `tests/assets/test_resource_readiness_130.py`, `tests/tools/test_asset_readiness_report_130.py`, `tests/gui_v2/test_asset_readiness_130.py`.

`src/utils/lora_scanner.py` and `src/utils/embedding_scanner.py` are thin projections over the registry. The active embedding root is `<webui_root>/embeddings`.

PromptPack LoRA discovery uses `AssetRegistry.refresh(persist=False)` through the existing LoRA adapter: the same
identity and metadata readers, with a disposable snapshot and no cache-file write. A tracked worker performs discovery,
keyword/sidecar reads and local preview lookup. The local browser decodes only the current four-card page on a tracked
worker, with byte/pixel limits and at most four Tk images. Refresh requests coalesce and only the latest result is applied
through `GuiInvoker`; failed discovery visibly retains unverified inventory and all authored selections/strengths.
Unreadable metadata, conflicting evidence, ambiguous aliases and missing previews remain explicit unknown/unavailable facts.
`src/gui_v2/lora_browser.py` projects registry evidence and the existing ModelPolicy/LoRA assessment without admitting work.
The LoRA menu lists only files that fit the chosen model and says how many it hides and why (`menu_loras`); Browse shows all.
Filename hints alone establish neither side of a pairing. Matching family evidence is only possibly compatible, never
physical checkpoint–LoRA qualification. Content visibility filters precede search/paging/decoding and redact retained
hidden selections, tooltips and annotations. Local browsing writes no source asset, model, PromptPack or user cache and
performs no network lookup or download.

## 6. Refinement, ADetailer and YuNet (`src/refinement/`)

- Adaptive refinement intent: `AdaptiveRefinementIntent` (`refinement_policy_models.py`), modes `disabled`, `observe`, `adetailer`, `full`, extracted from the NJR intent by `extract_adaptive_refinement_intent` (`src/pipeline/config_contract_v26.py`).
- `PipelineRunner.run_njr` resolves a `SubjectScalePolicyService` (`_resolve_refinement_policy_service`), assesses the stage input, and `_apply_adetailer_refinement_overrides` / `_apply_upscale_refinement_overrides` adjust the executable stage config; decisions land in `metadata["adaptive_refinement"]`. Prompt patches go through `apply_prompt_patch` (`prompt_patcher.py`) with provenance.
- Detectors implement `SubjectDetector`: `NullDetector` (default) and `OpenCvFaceDetector` (YuNet, CPU, `detector_id` `opencv_yunet`). The model is the repository asset `src/refinement/assets/face_detection_yunet_2026may.onnx`; the detector refuses native loading unless size and SHA-256 match exactly. No downloads, no scans.
- YuNet is StableNew's own CPU observation. It is not the Forge ADetailer detector and the two are never conflated.
- ADetailer control truth: the pinned ADetailer-Neo silently drops a pass whose arguments fail its schema, and exposes no machine-readable detection result. `schema_issues` / `detector_status` (`adetailer_contract.py`) define "supported"; `build_effectiveness` (`adetailer_effectiveness.py`, schema `stablenew.adetailer-effectiveness.v1`) keeps detection, execution, observable pixel change and visual improvement as four separate outcomes. Nothing may claim an anatomy fix succeeded.
- ADetailer execution mode (`src/pipeline/adetailer_localized.py`, stage key `adetailer_execution_mode`). `compile_njr` stamps `localized_only` on every enabled ADetailer stage it assembles from a `RAW` or `EFFECTIVE` draft; a `FROZEN` draft and `derive_njr` (replay, history derivations) are never stamped, and a stage without the key runs as `legacy_whole_image`, so a stored job keeps the whole-image img2img it was recorded with. Nothing migrates a record in either direction. Learning jobs compiled from a frozen experiment snapshot are `FROZEN` drafts and therefore still run the legacy request.
  - `localized_only` sends no whole-image img2img. `Pipeline.run_adetailer` posts one request to `/stablenew/v1/adetailer/localized`, served by the StableNew-owned `stablenew-adetailer-local` extension of the managed Forge runtime (`tools/forge_extensions/`, installed and hash-verified by the bootstrap). That extension calls the pinned ADetailer-Neo's own per-pass routine (detection, ratio and top-k filtering, dilation, offset, merge, one masked inpaint per mask) directly on the input and returns the refined image, the effective masks in input coordinates, the pixel identity of the image it processed and its versions. It is the same stage, retry policy, cancellation, model pinning and no-replay rule as before; only the endpoint differs.
  - Preservation is StableNew's own: `verify_and_composite` checks the evidence (schema, source size and pixel SHA-256, pass order and detector, mask count, mask size and mode, non-empty masks, at most 64 masks), then publishes backend pixels only inside the *authorized region* and source pixels everywhere else. The authorized region is every non-zero mask pixel grown by the pass's blend margin, `int(2.5 * mask_blur + 0.5)` pixels, the half-width of Forge's mask-blur kernel. Equality outside it is compared on the composite and again on the written file (`verify_published`); a file that fails is removed. Forge's inpainting overlay is not relied on.
  - No eligible mask: nothing is sampled, nothing is written, and the stage result is the input file itself. Refused before dispatch: `Merge and Invert` on an enabled pass (also at compile; the stage card no longer offers it), an unknown mode, and a backend that does not declare `supports_localized_adetailer` (A1111). Refused after dispatch, with no artifact: missing, mismatched or malformed evidence, and a runtime that lacks the companion (HTTP error). There is no fallback to the whole-image request in any of these cases.
  - Evidence in the stage manifest: `adetailer_execution_mode`, and under `adetailer_localized` (schema `stablenew.adetailer-localized.v1`) the companion and ADetailer versions, per-pass effective mask counts, boxes and blend margins, the authorized region size, pixels changed, pixels the backend changed outside the region (restored), and the preservation result. An effective mask is what the extension inpainted; it stays separate from StableNew's YuNet observation, from pixel change and from operator-assessed improvement. Whole-image refinement is a separate, explicit img2img stage.
  - Physical status: deterministic tests only (`tests/pipeline/test_adetailer_localized_240b.py`); the companion has not yet been run inside a real Forge process.
- ADetailer checkpoint choice is frozen in the stage's `adetailer_checkpoint_selection` object. **Inherit Base Generation** records `inherit` and uses the frozen base checkpoint. The selector records `explicit` with the chosen checkpoint. Config merges preserve that selection as one object. The runner passes the same selected identity to backend admission and execution. A conflicting legacy stage checkpoint without recorded intent is refused before runner cleanup or backend transition. Create a fresh job and confirm the checkpoint in the selector to proceed. Replay preserves the original selection fields and execution mode.
- Run metadata contains `image_performance` with schema `stablenew.image-performance.v1`. Each measured txt2img or ADetailer execution records preparation through the first blocking client call, cumulative time inside generation client calls, finalization after the response returns to the executor, and total executor time. Progress-thread teardown and gaps between permissible client attempts can make total exceed the sum of those phases. Missing phases are null. Backend detector and inpaint durations are unavailable. Localized pass evidence uses verified effective masks and optional sampled-mask counts. Legacy passes retain unknown counts.
- The same record reports verified checkpoint checks and switches, request-local pinning and ambient options observations, VAE writes, cleanup and unload requests, and managed-runtime recovery. Job-start cleanup, pressure mitigation and reprocessing retain their existing policies. An acknowledged unload describes the API operation. Local Python collection is reported separately. Stage and operation lists are each capped at 256 entries with omission counts.
- `efficiency_metrics` counts unique outputs from the last still-image stage, including zero-mask passthroughs and outputs completed before a later failure or cancellation. It also reports requested and base-returned image counts, image-stage executions, elapsed time and model/VAE writes. Run diagnostics are available in the result metadata and `run_metadata.json`.
- ADetailer enablement has three mirrors in a config (`pipeline.adetailer_enabled`, `adetailer.enabled`, `adetailer.adetailer_enabled`). Operator membership chosen at Add to Job (`PackJobEntry.stage_flags`) decides the compiled stage chain and `PromptPackNormalizedJobBuilder._align_adetailer_enablement` makes all three mirrors agree with it; without membership an explicit disable in any mirror wins and a stale parameter section never infers "enabled". An unreadable stage variable never turns ADetailer on (`AppController._build_stage_flags`). Saved ADetailer parameters stay saved while the stage is off. Evidence: `tests/pipeline/test_adetailer_enablement_truth.py`.
- ADetailer restores the last edited working draft from the atomic UI-state document after last-run and saved startup settings have been applied. Edits are saved on a short timer and flushed at orderly exit. **Save ADetailer as App Default** writes the current settings to application settings for fresh configurations. Explicit **Apply to PromptPack** saves pack settings through native pack storage. A saved pack keeps its own ADetailer semantics, and authorized working overrides take precedence over pack settings when the job draft is assembled.
- A new ADetailer configuration starts in **Single Face**. Single retains one eligible face mask and Multiple retains all eligible face masks. Both use the pinned extension's separate-region merge setting. Face and hand pass enablement are independent. Configurations without a face mode keep their original retention and merge settings. The Single and Multiple profiles store their own prompts and mask and inpaint values. The detector and pass enablement controls are shared. The built-in face minimum mask ratio is 0.0 (owner decision 2026-12-02; ADetailer's own default), so no face is skipped for being small: the card, both face profiles, the executor fallback and the micro and small face recovery policies all use it. The hands minimum is 0.003. Saved configurations keep the value they hold.
- **Auto (Prompt-Aware)** resolves each fully rendered positive prompt, including Matrix expansions. Explicit human counts, pairings and group cues can select Multiple. Unknown or conflicting cues use Single and record uncertainty. The compiler writes the selected pass values into the NJR and the decision into provenance. Preview reads that decision and replay copies it with normal lineage. Adaptive Refinement retains its existing runtime overrides. Prompt-derived evidence describes intent and does not count faces in an image.
- Under Forge only the managed runtime's accepted detector set is offered (`adetailer_detector_fallbacks` in `backend_capabilities.py`).

## 7. Photo Optimize touchpoint

`src/photo_optimize/submission.py` prepares intent and compiles only through the existing `ReprocessJobBuilder`; `src/controller/photo_optimize_submission.py` is the extracted controller preparation. It adds no executor, queue or compiler. Its jobs are ordinary img2img/ADetailer/upscale NJRs and are subject to the same backend and exact-profile admission (`reprocess_admission.require_njr_operation`). Settings, store and migration live in the rest of `src/photo_optimize/`.

## 8. Provenance, artifacts and metadata

| Artifact | Producer | Contract |
|---|---|---|
| Image file (PNG/JPEG) with embedded `stablenew:*` keys (schema, job id, run id, stage, payload SHA-256, NJR SHA-256, payload plain or gzip+base64, public `parameters` text) | `StageArtifactWriter.save` (`src/pipeline/stage_artifact_writer.py`): `image_metadata_builder` -> `build_contract_kv` -> `save_image_from_base64` (`src/utils/file_io.py`) | `ImageMetadataContractV26` in `src/utils/image_metadata.py`. Soft limit 32 KiB inline, hard limit 256 KiB compressed, else payload omitted with a reason. |
| Per-image manifest `<run>/manifests/<image>.json` | `StageArtifactWriter.record` -> `write_manifest_file` (plus prompt-optimizer sidecars) | Stage manifest incl. requested vs actual seeds, global-term accounting, pressure/admission, `artifact` record |
| Artifact record (`stablenew.artifact.v2.6`) | `artifact_manifest_payload`, `canonicalize_variant_entry` | `src/pipeline/artifact_contract.py` |
| Backend/profile evidence | `ImageExecutionResult.backend_metadata`: `klein_profile` / `zimage_profile` (asset size+SHA-256, host memory, observed Forge state, source image hash, LoRA binding), `openpose_conditioning`, `forge_module_baseline` | `ForgeWebUIImageBackend.execute` |
| Run metadata, replay and diagnostics descriptors | `write_run_metadata` (`src/learning/run_metadata.py`), `build_replay_descriptor` / `build_diagnostics_descriptor` | `src/pipeline/result_contract_v26.py` |
| Failure evidence | `build_failure_evidence` attached by the runner on failure (`dispatch_certainty`, category) | `src/api/webui_failure_evidence.py` |

Output folders are `output/<route>/<YYYYMMDD_HHMMSS>_<pack>_<model>` (or the Learning experiment label), resolved by `PipelineRunner._resolve_run_dir` with `classify_njr_output_route`. `output/_archive/` is not a route: Review's Discard moves an image there reversibly (`docs/Subsystems/GUI/PHOTO_REVIEW_REPROCESS.md` section 3.7.1); nothing is generated into it, `iter_output_run_dirs`, the Learning scan and the Review folder scan skip it, and `resolve_output_artifact_path` never resolves into it. Replay inputs are verified by SHA-256 (`src/pipeline/replay_input_verification.py`); `ReplayEngine` re-enters `run_njr`.

**Names (NAME-INFO).** New files are `{YYYYMMDD-HHMM}_{stage path}_{model}_{pack}_p{NN}v{NN}_{short id}.{ext}`, for
example `20261127-1648_txt2img+adetailer_photoMomentum_000-Style_p01v02_8f87e4a2.png`; clips are
`..._clip-A14B_from-photoMomentum_000-Style_p01_969e487e.mp4` (`storyboard-...` for a take). Unknown parts are left
out. The short id is the job's; batch images add `_batchN`, a second input `_iNN`, a sequence segment `_segNN`. The
one authority is `src/pipeline/output_naming.py` (`JobOutputNames`, built from the frozen NJR, the input image's
record and the run's start time); short model names also come from `config/output_model_names.json`, with an
untracked `config/output_model_names.local.json` over it. A job without a pack of its own keeps a folder to itself,
ending in the short id. Each image carries a `prompt_pack` block so a later reprocess or clip can name it. Existing
files are never renamed. Learning runs keep their earlier file and folder names. `OutputPlan.filename_template` is
stored but no writer reads it.

Provenance is best-effort but no longer silent (audit B9, fixed in P3-5) [V]: when the image metadata builder fails the PNG is still saved without embedded provenance, but the failure is logged at WARNING and recorded in `Pipeline._provenance_incomplete` (stage, image, reason, error); `PipelineRunner` copies the list into `result.metadata["provenance_incomplete"]` (absent when nothing was lost). An NJR identity failure and a `write_run_metadata` failure are logged the same way (the first is also recorded). The embedded `stablenew:njr_sha256` is the repository fingerprint (`jobs.njr_fingerprint`): both come from `src/utils/njr_identity.py` (the `{schema_version, job_id, normalized_job}` envelope, canonical ASCII-escaped JSON, SHA-256), so a PNG matches its SQLite row. Images written before P3-5 carry the older hash of the bare record and are not rewritten. `decode_payload` gunzips embedded payloads without a size bound (audit B11) [V]. Do not add code that depends on every image carrying a payload.

## 9. Invariants that must not be broken

1. Canonical path only. No second queue, runner, history or compiler authority. `PipelineRunner.run_njr` is the sole public runner entry. The GUI and controllers capture intent and render projections; they never build backend payloads or call a runner/backend.
2. Fresh work is queued; the NJR is immutable. Executors and backends must not mutate it; derive per-request copies (`thaw_json`).
3. Never replay an ambiguous dispatched generation POST. `SDWebUIClient` classifies an ambiguous transport failure (`_is_ambiguous_generation_transport_failure`, `WebUIGenerationOutcomeUnknownError`) and refuses automatic replay; a definite HTTP refusal is also not replayed. An unknown outcome is terminal/action-required. Do not add retries around `_generate_images*` that could re-send.
4. External A1111/Comfy/Forge processes are never adopted, restarted or killed. Lifecycle only for a process the manager launched. A Forge job needs a positively identified managed Forge endpoint (`verify_backend_runtime_identity`).
5. No backend fallback, no per-job runtime switching. Mismatch is refused before dispatch. The `image_backend_default` setting is read at construction and the resulting engine is persisted in the NJR (`automatic` picks it per job there, never later); it is not per-job switching (ComfyUI jobs lease the GPU through `prepare_for`, so changing it needs no restart). The ComfyUI SDXL path keeps its StableNew-owned ComfyUI warm between its own consecutive jobs (PR-IMG-COMFY-382, the VID-WARM-373 hold): the next ComfyUI SDXL job claims the hold before it prepares the runtime; a Forge, Diffusers, video or SVD job's `prepare_for`, a failed job, application exit or `comfy_image_keep_warm_seconds` (default 60, `0` = release after every job) of idle time releases it. Qwen-Image still releases after every job.
6. Refuse before dispatch, loudly. Unsupported features (Hypernetwork under Forge, OpenPose off-target, anything outside an exact profile envelope, unqualified multi-component checkpoint) raise before any module write or generation POST. Do not "drop and continue".
7. Exact profiles are immutable and are never inferred from a substring; a new envelope is a new version, validated by the compiler, the backend and operation compatibility independently.
8. Conditioning bytes (OpenPose) never enter the NJR, logs or manifests; the job-owned snapshot is hash-verified at the POST.
9. The registry never gains network or scan-at-import behavior; evidence modules stay header-only and path-free in reports.
10. Persisted state goes through `src/utils/atomic_io.py`.
11. The owner resolved the device-loss fault on 2026-11-22 ([DIAG-GPU-160](../Runtime/DIAG-GPU-160_PCIe_Gen4_Resolution.md)). The device-loss quarantine remains. Tests must not contact a WebUI, model, GPU or display unless explicitly opt-in (`real_backend` marker).
12. Protected actions (push to `main`, merge, publish, secrets, material architecture changes) need explicit owner approval (`AGENTS.md` section 5).
13. A VRAM or RAM figure never refuses or stops an image job (owner decision 2026-11-28, "remove all RAM blocking effects, only warn and run anyway"). The Comfy image floors (SDXL, Qwen-Image; `evaluate_floors`), the Ideogram 4 floors (`DiffusersImageBackend._check_floors`), the 32e9-byte host class of Klein, Z-Image and FLUX.1 (`check_klein_host_memory`, at Queue in `image_admission` and at dispatch), and the WebUI executor's `unsafe` stage pressure (geometry estimate or live VRAM, now a `degraded` cause for every stage) are warnings: the figure and the old threshold are logged, shown once on the job's status line and recorded with the job's evidence (`floors.warnings`, `host_memory_before_dispatch.warnings`, `runtime_admission`), and the job runs. A real out-of-memory failure after such a warning names it ("Before it ran, StableNew had warned: ...", `src/utils/memory_warnings.py`). Figures that cannot be read still refuse. Inside the Ideogram 4 child the allocator cap follows free GPU memory but never goes below the measured requirement (`plan_allocator_cap`; it refused there until LIMITS-IMAGE, 2026-12-07): with less free memory the job runs, Windows may move part of the model into system memory, and the manifest records `allocator_cap.below_requirement`. The per-job child memory caps (Ideogram 4's job-object limit) are containment, not a check, and are unchanged.

## 10. How to test

Configuration is `pyproject.toml` only. Run `python tools/ci/run_pr_gate.py` for the required gate; run focused tests first.

| Area | Tests | Hermetic seam |
|---|---|---|
| Backend contract, registry, parity, Forge profile/ControlNet/LoRA/policy/prompt adaptation | `tests/image_backends/` | `tests/helpers/fake_webui_transport.py` (`FakeWebUITransport`, `flavor` forge or a1111; records every request so tests assert no generation POST preceded a refusal) |
| Executor stages, runner, ADetailer, refiner/hires, cancellation, NJR and PromptPack compile, OpenPose compile/wire | `tests/pipeline/` | `tests/helpers/pipeline_fakes.py`, `tests/helpers/fake_pipeline_runner.py`, `tests/helpers/njr_factory.py` |
| WebUI client, Forge client, readiness, identity, process manager | `tests/api/` | Fake transport; `tests/mocks/webui_mock_client.py` and `tests/mocks/webui_mock_server.py` for journey-style tests |
| Asset registry, header evidence, topology | `tests/assets/` | Header fixtures (`tests/assets/checkpoint_fixtures.py`, `tests/assets/topology_fixtures_152.py`); temp registry roots |
| OpenPose library, snapshot, catalog | `tests/conditioning/` | `tests/conditioning/openpose_fixtures_210.py` |
| Refinement, YuNet, prompt patcher | `tests/refinement/` | Synthetic images; no network |
| Photo Optimize | `tests/photo_optimize/` | Temp state roots |
| Image metadata and artifact contracts, replay | `tests/utils/test_image_metadata_contract.py`, `tests/pipeline/test_artifact_contract.py`, `tests/pipeline/test_replay_*` | In-memory payloads |
| Queue, repository, outage, GPU-loss | `tests/queue/`, `tests/controller/` | Stub runners |

Rules: use temporary state and artifact roots; never real WebUI, model or GPU. Operator-only qualification code lives in `tools/qualification/` and `tools/acceptance/` and is never part of the production path or CI. For a new refusal, assert both the error and that no generation POST was recorded.

## 11. Known debt and traps

- Executor monolith [V/A]: `src/pipeline/executor.py` has a line ceiling that may only go down (`module_ceilings` in `tools/ci/controller_surface_baseline.json`); the stage methods (`run_txt2img_stage`, `run_img2img_stage`, `run_adetailer`, `run_upscale_stage`, `run_adetailer_stage`) each repeat admission, model/VAE, drift, metadata and manifest steps (audit C3). `PipelineRunner.run_njr` is orchestration only (about 130 lines, guarded by `tests/pipeline/test_run_stage_handlers_p4_1.py`; audit P4-1): per-stage logic lives in `src/pipeline/run_stage_handlers.py` (`Txt2ImgHandler`, one `PerImageStageHandler` parameterized by `IMG2IMG_SPEC` / `ADETAILER_SPEC` / `UPSCALE_SPEC`, `VideoStageHandler`, resolved by `resolve_stage_handler`). A new image stage is a new spec or handler there; handlers reach `_execute_image_backend` through the runner, so it stays the only dispatch point.
- Removed dead paths (ARCH-951, 2026-11-10) [V: zero callers in `src`, `tests` and `tools` when deleted]: the executor's legacy `run_pack_pipeline`, `run_img2img` / `_run_img2img_impl` and `run_upscale` / `_run_upscale_impl`, and the runner's `_call_stage`, `_build_stage_payload`, `_build_executor_config` and `_apply_stage_metadata`. The live stage methods are the `*_stage` ones. The remaining test-only items are `PipelineRunner._validate_stage_plan`, `_emit_learning_record` and `_is_image_producing_stage_type` (CODE-HEALTH slice 1 removed the executor's unread stage-event record; stage events are the runner's, in `PipelineRunResult.stage_events`); the executor's flat stage config is built by `WebUIFamilyImageBackend._txt2img_executor_config`. `src/pipeline/payload_builder.py` (`build_sdxl_payload`) has no production caller; only `tests/api/test_sdxl_payloads.py` and `tests/integration/test_prompt_optimizer_payload_integration.py` import it (ARCH-951 tier B, deletion deferred).
- Untyped stage config [A]: dicts with spreading key aliases (executor ~570 `.get(` calls over ~195 keys; `StageConfig` types only 8 fields). `StageConfig.extra` is the real carrier and is flattened into the executor config by `WebUIFamilyImageBackend._stage_executor_config`.
- Alias keys [V]: model is `model` / `sd_model_checkpoint` / `base_model` / `model_name`; VAE is `vae` / `sd_vae` / `vae_name`; sampler is `sampler` / `sampler_name`; ADetailer values appear as `adetailer_cfg`, `adetailer_denoise`, `adetailer_confidence`, `adetailer_steps`, `adetailer_model`, `adetailer_checkpoint_model` and per-pass `adetailer_hands_*`, mapped to `ad_*` wire keys inside `run_adetailer` [A: up to 4 spellings per setting]. The normalizer (`src/pipeline/config_normalizer.py`) writes both spellings back. Profile validators therefore scan several keys per concept; a new validator must do the same.
- Divergent defaults [V]: `run_adetailer` hard-codes fallbacks in several places (face pass cfg 5.5 and denoise 0.32 through `get_with_fallback_warning`, but 7.0 and 0.4 in the outer img2img payload). Changing a default means finding every site.
- NJR construction sites [V]: since P4-2 every route assembles through `njr_compiler.compile_njr` / `derive_njr`, and `tests/system/test_njr_construction_guard.py` fails on a new constructor elsewhere (audit C2 closed); the planners still differ in which shared steps they run before handing over a draft. Anything you add to image compile must be applied in `JobBuilderV2`, `PromptPackNormalizedJobBuilder`, `ReprocessJobBuilder`, `cli_njr_builder.py` and checked against `src/learning/model_comparison.py` and `src/learning/ordinary_njr.py` (the ordinary Learning compile, moved out of the GUI controller by PR-LEARN-STAGE-650). `JobBuilderV2` stamps `SourceKind.CLI` on non-pack GUI runs [V]; audit C2 notes this mislabels provenance [A].
- Stale install hint [V]: the `src/image_backends/forge_klein_profile.py` module docstring places the Klein install script under `tools/`; the real file is `scripts/install_forge_klein_assets.ps1` (the backend's error text uses the right path).
- Swallowed stage exceptions: stage methods catch generic exceptions and return `None`, which the runner reports as "no images" (the backend raises `KleinProfileError` early for this reason, see `_assert_assets_listed`). Raise refusals from `validate_njr_intent` / `_validate_request` / `_before_dispatch`, not from inside a stage method.
- Layering [A]: `utils` imports upward and 23 packages form one import cycle (audit C6); `src/controller/prompt_pack_preflight.py` imports a GUI dialog (audit C1).
- Upscale host-RAM risk [V: LIM-ZUP run, 2026-12-05]: a bf16 Z-Image txt2img + 2048x2048 upscale job saw host RAM fall to 0.01 GB free. Known and unmitigated (no refusal or RAM gate, per the 2026-11-28 owner decision above); the upscale guard now admits 2048x2048 whole, so expect the same pressure at that size.
- Hypernetworks are refused under Forge but allowed under A1111; `requested_hypernetworks_for_njr` inspects config, stage `extra` and randomizer sweeps.
- `src/learning/model_profiles.py` (learning/style priors) is a different concept from `ModelPolicy`; do not merge them.

## 12. Adding or changing a model family today

There is no plugin protocol yet (audit P4-5). The honest file list for a new exact profile or a changed envelope:

1. Profile contract (new file or new immutable version): model it on `src/image_backends/forge_klein_profile.py` / `forge_zimage_profile.py` (frozen dataclass, `reference()`, `validate_*_config`, `apply_*_compile_policy`, `is_*_transformer_name`). Never edit a published version.
2. `src/image_backends/exact_model_profile.py`: extend `ExactModelProfile`, `model_profile_for_model`, `resolve_model_profile`, `validate_profile_intent`, `validate_profile_njr`, `profile_prompt_refusal`.
3. `src/image_backends/model_policy.py`: `policy_for_profile`, `resolve_model_policy`, `apply_model_compile_policy`, `normalize_profile_owned_values`, family constants. This is what the GUI, operation compatibility and prompt adaptation read.
4. `src/image_backends/forge_webui_backend.py`: `validate_njr_intent`, `_validate_request`, `_before_dispatch`, `_finalize_config`, `execute` evidence. `src/image_backends/forge_klein_assets.py` for asset identity and `config/forge_klein_assets.json`.
5. Wire format, only if the model needs it: a projection hook in `src/pipeline/executor.py` (`run_txt2img_stage`), as Z-Image does. Keep it a no-op for other models.
6. Compilers: `src/pipeline/prompt_pack_job_builder.py`, `src/pipeline/job_builder_v2.py` (via `src/pipeline/exact_profile_effective_config.py`), `src/pipeline/cli_njr_builder.py`, `src/pipeline/reprocess_builder.py`, `src/learning/model_comparison.py` and `src/learning/model_policy_service.py`.
7. Assets and readiness if the model is multi-component: `src/assets/component_evidence.py`, `src/image_backends/model_readiness.py`, `src/assets/compatibility.py` (new `ModelFamily` only with header evidence).
8. Prompt side: `src/prompting/prompt_adaptation.py` and `prompt_compatibility.py` normally need no change (policy-driven); the dialect lives in the `ModelPolicy`.
9. GUI projections that name the family: `src/gui/zimage_optional_control_projection.py` is an example of presentation-only control availability; `src/gui/prompt_target_presenter.py` for target labels.
10. Tests in `tests/image_backends/`, `tests/pipeline/`, `tests/assets/`, with the fake transport. Physical qualification is owner-gated (section 9).
11. This file, `STATUS.md` (supported capabilities) and a record under `docs/Subsystems/Image/` for the qualification evidence.

An ordinary checkpoint of an already-supported family (another SDXL model) needs none of this; it takes the generic path and the registry decides its label.

## 13. Evidence records

Per-PR records stay in `docs/Subsystems/Image/` as historical evidence. They may describe superseded behavior; the code and this file win.

| Record | Why it matters |
|---|---|
| `docs/research/EDIT-CAM-RESEARCH_qwen_edit_and_wan_camera.md` | Open research: Qwen image editing against the Klein 4B edit baseline, evaluation plan and download list |
| `docs/Subsystems/Image/PR-IMG-100_Backend-Neutral_Image_Execution.md` | The one-backend-per-NJR contract and the A1111 compatibility rule |
| `docs/Subsystems/Image/PR-IMG-FORGE-100_Forge_Compatibility_Qualification.md` | Forge/A1111 differences, module baseline, identity guard (very long; grep it) |
| `docs/Subsystems/Image/PR-IMG-FORGE-120_Forge_Default_Production_Promotion.md` | Why Forge is the new-work default and how A1111 rollback works |
| `docs/Subsystems/Image/PR-IMG-116_FLUX2_Klein_Forge_Production_Slice.md` | Klein profile v1: envelope, evidence, refusals |
| `docs/Subsystems/Image/PR-IMG-117_FLUX2_Klein_LoRA_Qualification_and_Profile_v2.md` | Klein profile v2 and LoRA admission |
| `docs/Subsystems/Image/PR-IMG-130A_Model_Family_Capability_Registry.md` | `ModelPolicy` and the four-concept split |
| `docs/Subsystems/Image/PR-IMG-MODELS-155_ZImage_Turbo_FP8_Forge_Enablement.md` | Z-Image profile and its limited qualification |
| `docs/Subsystems/Image/PR-IMG-MODELS-158_Cross_Workflow_Model_Compatibility.md` | Operation compatibility preflight and reproduced failure boundaries |
| `docs/Subsystems/Image/PR-IMG-MODELS-159_ZImage_Effective_Configuration_Adaptation.md` | Effective-config normalization and global-positive composition |
| `docs/Subsystems/Image/PR-IMG-MODELS-151_Klein_Base_9B_Feasibility.md` | Why Klein Base 9B is refused (`NO_GO_RESOURCE_RISK`) |
| `docs/Subsystems/Image/PR-IMG-CNET-210_SDXL_OpenPose_ControlNet.md` | OpenPose conditioning end to end |
| `docs/Subsystems/Image/PR-REFINE-160_ADetailer_Control_Truth_and_Effectiveness_Evidence.md` | ADetailer argument truth and effectiveness evidence |
| `docs/Subsystems/Image/PR-ASSET-110_Local_Asset_Registry.md` | Registry identity boundary and cache |
| `docs/audits/2026-10-16_repo_audit_and_roadmap.md` | Audit C1-C4, B9, B11 and the P4 plan referenced above |

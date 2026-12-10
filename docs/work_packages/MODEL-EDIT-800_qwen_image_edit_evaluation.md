# MODEL-EDIT-800 — Evaluate Qwen-Image-Edit as an editing profile (P5-8)

Status: open

**Status:** PROPOSED. Design only: no code, no GPU run, no download. The screen, the arm set and the pass rule are
the owner's to approve (section 7). Nothing here changes a profile, a compiler or the Review tab.

## 1. Objective and what "evaluate" means

- **Owner outcome:** know, from the owner's own rating on the phone, whether Qwen-Image-Edit-2511 edits pictures well
  enough, and fast enough on the 12 GB RTX 4070 Ti, to become StableNew's second edit profile beside Klein 4B. If it
  does, a short second stage (section 9, stage B) builds it as an exact profile. If it does not, nothing is built.
- **Why now:** the 2026-12-07 retire walk listed "P5-8 and MODEL-EDIT-800 (evaluate Qwen-Image-Edit)" as to build.
  [EDIT-CAM](../research/EDIT-CAM-RESEARCH_qwen_edit_and_wan_camera.md) section 5.1 already proposed Stage A for it.
  This note turns that stage into a runnable plan, names what it shares with
  [IDENT-SCREEN](IDENT-SCREEN_qwen_klein_identity_screen.md), and splits the work into slices.
- **Edit tasks the screen covers** (each is a request a user makes in words; none needs a mask):
  - **E1 instruction edit:** one local change, such as a hair colour, a hat or glasses added.
  - **E2 object or background change, no mask:** replace the background, or remove or swap one object.
  - **E3 outfit change:** the whole outfit, same person and pose.
  - **E4 expression change:** the same face, a different expression.
  - **E5 multi-image reference:** the subject from image 1 with an outfit, object or setting from image 2.
  - Out of the first screen: text in the picture, style transfer, camera or angle change (the camera work stays in
    EDIT-CAM Stage C).
- **Not in scope:** masked inpaint and outpaint. Those stay on the SDXL and Z-Image paths below. This is not a
  replacement for them.

## 2. Where an edit surfaces today, and where Qwen would

Verified in the repo at `b8378232`.

| Surface | Entry | What it runs | Edit model |
|---|---|---|---|
| Review tab, "Klein edit" | `ReviewWorkflowAdapter.with_klein_edit_request` (`src/review/workflow_adapter.py:359`), then `src/pipeline/klein_edit_reprocess.py` (`is_klein_edit_item`, `prepare_klein_edit_item`) | A reprocess NJR with one `img2img` stage on `forge_webui`, frozen to Klein profile v1, exactly one source, no mask | Klein 4B only. Euler/Beta, 4 steps, CFG 1, 768x1024 or 1024x1024 |
| Review tab, "Edit image..." menu | `MaskEditorDialog`, `src/controller/masked_edit_service.py`, `src/image_backends/masked_inpaint.py`; `outpaint_edit_service.py` | Masked inpaint and outpaint | SDXL on Forge, and Z-Image v7 |
| Photo Optimize | `src/photo_optimize/` (editing, submission, results); uses the reprocess builder helpers such as `apply_image_edit_overrides` | A plan of enhancement edits over a photo set | The Forge stage chain, not an instruction editor |
| Phone Re-work and touch-up lane | `src/app/review_gateway_sources.py`; rule in [RG-145](RG-145_touchup_lane_rule.md) | Face and hand fixes admitted at `JobPriority.HIGH` | The existing fix stages |

- The gate on all of these is `src/image_backends/operation_compatibility.py`. It already has the codes
  `SOURCE_IMAGE_COUNT`, `MODE_NOT_REQUESTED` and `MASKED_EDIT_UNSUPPORTED`, plus `explicit_single_reference_edit`.
  A Qwen edit reuses those gates; it does not add a second place that decides what an operation may do.
- **Today there is no Comfy edit path.** `ComfyImageBackend` is txt2img only, one image per job, and refuses img2img,
  ControlNet and the like ([IMAGE_PIPELINE](../Subsystems/Image/IMAGE_PIPELINE.md) section 4.1).
  `qwen_image_20b_fp8` v1 to v4 (`src/image_backends/comfy_qwen_image_profile.py`) is a txt2img profile.
- **Where it would surface (stage B, not before):** the same Review tab action row as "Klein edit", reached through
  the same reprocess builder. Photo Optimize and the phone follow only if the owner asks (OD-8).

### What "exact profile" means here

An exact profile is an immutable, versioned contract frozen into the job. The NJR persists only
`backend_options.image.model_profile = {"id", "version"}`; the profile object holds the model files and their
SHA-256, the sampling lock, the geometry, the modes, and what is always off. A published version is never edited; a
change is a new version. Dispatch is `src/image_backends/exact_model_profile.py`. Klein is the pattern:
`flux2_klein_4b_fp8` v1 and v2 declare `MODE_TXT2IMG = "txt2img"` and
`MODE_SINGLE_REFERENCE_EDIT = "single_reference_edit"`, each with a fixed stage chain and source-image count
([MODEL_PROFILES](../Subsystems/Image/MODEL_PROFILES.md) section 2.1).

A Qwen edit profile would be a **new profile id** (working name `qwen_image_edit_2511_int8`), not a new version of
`qwen_image_20b_fp8`: a different model, different files, and an edit mode that the txt2img profile must keep
refusing (OD-6). IMAGE_PIPELINE section 12 lists the 11-step file list a new profile touches. Stage B follows it.

## 3. Reuse: what IDENT-0 already gives, and what is new

IDENT-0 (PR #778) built the harness under `tools/qualification/ident_screen/`. **This work does not change it.** It
adds a sibling package and imports the generic parts. Nothing is built twice.

| Piece | Where | Shared with MODEL-EDIT-800? |
|---|---|---|
| Qwen edit graph builder `build_qwen_edit_graph(...)` (1 to 3 images, prompt, seed, size, steps, CFG, sampler, shift, LoRA), `graph_digest`, `loaded_files`, `CORE_CLASSES` | `qwen_edit_graph.py` | **Yes, imported as is.** Its docstring already names this work (OD-ID5) |
| Klein graph on ComfyUI core Flux2 nodes `build_klein_graph(...)`, `graph_problems`, `arm_graph_digests` | `graphs.py` | Yes, for the K-C arm (needs OD-3) |
| File checks: `check_arm`, `check_plan`, `locate`, `search_folders`, `FileStatus` | `files.py` | Yes |
| Generic runtime: `Workspace`, `prepare_workspace`, `Sampler`, `ManagedRuntime`, `default_client`, `classify_error`, `OOM_MARKERS`; constants `COMFY_PORT` 8188, `JOB_TIMEOUT_SECONDS` 900, `ARM_ERROR_LIMIT` 2 | `run.py` | Yes, imported. The managed-ComfyUI start, stop and sampling are not rewritten |
| Output scale check (shift or zoom against the source) `scale_check` | `report.py` | Yes. It catches the known Qwen edit habit of drifting in framing |
| Sitting writer `_write_sitting` (reused by IDENT's `sittings.build_sitting`) | `char_lib_cls1/sittings.py` | Yes, same phone format (section 5) |
| Plan, `Job(arm, character, case, seed)`, `run_job`, `run_stage` | `plan.py`, `run.py` | **No.** They are identity-specific (character x case). This work needs source x task |
| Pass rule | `verdict.py` | **No.** IDENT's is an identity rule. This work has its own (section 6) |
| `--dry-run`, `--run`, `--report`, `--build-sittings`, `--verdict` mode set | `__main__.py` | Same shape, new module |

**Downloaded and verified files (shared):** the IDENT manifest `qual/identscreen/download_manifest.json` holds
`qwen_image_edit_2511_int8_convrot.safetensors` (20,499,083,824 bytes, in `...\ComfyUI\models\diffusion_models`) and
`Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors` (849,608,296 bytes, in `...\models\loras`), each
hash-verified. The Qwen 2.5 VL 7B fp8 text encoder (9,384,670,680 bytes) and the Qwen VAE were already installed.
**This screen needs no new download for its Qwen arms.** The Klein files are not confirmed visible to the managed
ComfyUI; that is IDENT's OD-ID2 and gates only the K-C arm here.

**IDENT-SCREEN stage that overlaps:** **stage I** (the Qwen-Edit-2511 identity arms). IDENT's recipe Q1 (2511 +
Lightning, 4 steps, CFG 1, euler/simple, shift 3.1) is exactly EDIT-CAM's "Q4" arm here. IDENT's Q2 and K2 are
two-image (a character plus a pose picture), which is the same mechanism as E5. Consequences:

- Run **IDENT stage I first** (OD-7). Its measured warm time, VRAM peak and RAM peak for the Q1 recipe are reused here
  as the Q4 timing row, so the edit screen does not re-measure them. Cold start is still recorded once per session.
- IDENT's stage I asks "does the person stay the same", on identity references. This screen asks "did the edit land
  and was the rest kept". They share the graph, not the question. A Q4 pass in IDENT is neither required nor
  sufficient here.
- IDENT-SCREEN's own gate (stage I, then A14B) is untouched. If stage I fails the 180 s limit, this screen's Q4 arm
  fails the same limit and the Q20 arm becomes quality-ceiling information only.

## 4. Flux Kontext dev: go or no-go

**NO-GO for now.** From the model card (read-only fetch, 2026-12-10; the licence file itself and the Files tab were
not opened; nothing was downloaded):

- **Licence:** tagged `flux-1-dev-non-commercial-license`; the card says it falls under the FLUX.1 [dev]
  Non-Commercial License. One Key Features line says outputs may be used for personal, scientific and commercial
  purposes, so the card disagrees with itself. Commercial use of the weights is not clearly permitted; the linked
  `LICENSE-FLUX1-dev` would have to be read before any use.
- **Size:** a 12-billion-parameter rectified-flow transformer in BF16. The card gives no file size. About 24 GB is an
  inference (12 B parameters x 2 bytes); it does not fit 12 GB VRAM without offload or a GGUF quantisation.
- **Access:** gated. It needs agreeing to the non-commercial licence and the Acceptable Use Policy.
- **Tasks:** instruction edit, with a claim of character, style and object reference. Multi-image input is not stated;
  the card's diffusers example takes one image. **No successor is named.**
- **Why no-go:** (a) non-commercial and gated; (b) a GGUF route needs the `ComfyUI-GGUF` custom node, and the managed
  runtime has `custom_nodes: none`; (c) Klein 4B and Qwen-Edit-2511 already cover the edit slot, and the repo already
  carries FLUX.1 dev as `flux1_dev_gguf`; (d) it would add a third arm and a licence question for no stated gain.
- **Revisit only if** the owner wants a third arm after the screen, and only after reading the licence file (OD-5).

## 5. The screen

It is a **dev-only comparison, on frozen source pictures, run as an idle-GPU batch.** No Review tab or job queue code
is involved; the harness talks to a managed ComfyUI it starts itself, as IDENT does.

### 5.1 Sources and items

- **6 source pictures**, none from the output library (EDIT-CAM section 5.1 rule). Prepared once, hashed, frozen:
  - `output\eval_plans\video\vid410_stage_c\images\subject_a.png` and `subject_b.png` (576x1024);
  - 2 licensed Pexels frames (a different scene each, one with a clear background and one busy);
  - 2 CL-S1 identity references from `C:\Users\rob\qual\char_lib_cls1\run\identity_references\<name>\reference.png`
    (`adolin`, `jasnah`), which pairs the edit results with IDENT's identity results on the same faces.
- **Instructions:** one fixed instruction per source per task, written once and stored in the plan, so every arm gets
  the same words. E1 to E4 apply to all 6 sources: **24 single-image items.** Source and task suitability is
  checked at plan time (for example, no background-swap on a source with no clear subject edge).
- **E5, 4 items:** two of the sources paired with a licensed outfit picture and two with an object or setting
  picture, each stored beside its pair.

### 5.2 Arms

| Arm | Model and recipe | Runs | Pictures |
|---|---|---|---|
| **K-F** (baseline) | Klein 4B on Forge, the production single-reference path: `flux2_klein_4b_fp8` v1, Euler/Beta, 4 steps, CFG 1, 768x1024 or 1024x1024. It is driven through the same compiler and backend the Review tab uses, so the baseline is the shipped behaviour | E1 to E4 | 24 |
| **K-C** | Klein 4B on ComfyUI core Flux2 nodes (`build_klein_graph`) with two reference images | E5 only | 4 |
| **Q4** | Qwen-Image-Edit-2511 int8 + Lightning 4-step LoRA, 4 steps, CFG 1, euler/simple, shift 3.1 (IDENT's Q1) | E1 to E4, E5 | 24 + 4 = 28 |
| **Q20** | 2511 int8, no LoRA, 20 steps, CFG 4. The quality ceiling: tells us what the 4-step LoRA costs | E1 and E3 (12 items), E5 | 12 + 4 = 16 |
| Q21 (deferred) | Qwen-Image 2.1 int8 base, 25 steps, CFG 1, `TextEncodeQwenImage21`. Qwen Research License (non-commercial), a different graph builder | Not run (OD-4) | 0 |

**Total: 72 pictures** (K-F 24 + K-C 4 + Q4 28 + Q20 16). Seeds are fixed in the plan; one seed per item, the same for
every arm that runs it. Each Qwen job takes 1 to 3 images and resizes through the graph builder's own scale node;
the plan stores the picture size each arm is asked for.

K-F and K-C are on different backends. K-F is the baseline because Klein edit is the only edit path the owner can use
today, so "better than what ships" is the right bar. K-C exists because Forge's Klein path takes one reference only
(`validate_klein_intent` and the exactly-one-source rule), so there is no shipped two-reference Klein to compare E5
against. If OD-3 is refused, K-C is dropped and E5 is judged on its own (an absolute rating, no Klein comparison).

### 5.3 The blind rating sitting (phone)

Uses the existing review-gateway rating tool, `tools/review_gateway_rating.py`, in its **`scores`** kind, built with
the same `_write_sitting` writer IDENT and CL-S1 use. The `ranking` kind (clips A to L) has no reference-picture field,
and the rater must see the source beside every result; adding one would be an optional later slice, not a need.

- Each item: the **source** (metadata stripped) beside **one blind result**. Item ids are hashed; order is shuffled by
  the plan's fixed seed. The arm key is a separate `<task>.key.json` that stays on the PC.
- To stop the arm showing through the size, every result is shown at the same long side, scaled by the sitting
  builder (the stored file is untouched).
- **Questions per picture** (enum answers, one tap each):
  1. *Did it do what was asked?* yes / partly / no.
  2. *Is the rest unchanged?* yes / small drift / no (face, pose, framing, background that should not move).
  3. *Is it the same person?* yes / no / not shown (asked only where a face is visible).
  4. *Would you keep it?* keep / discard.
- **Sittings** (at most 60 items each, the format's cap): **sitting A, single-image edits, 60 pictures** (K-F 24, Q4
  24, Q20 12); **sitting B, multi-image, 12 pictures** (K-C 4, Q4 4, Q20 4). About 25 to 30 minutes of rating in
  total (inference, from 4 taps per picture).
- Answers come back as the sitting's `answer_file`; `--verdict` reads it with the key. The rating session is the
  owner's, on the phone, with no PC step.

### 5.4 What is recorded, per job

Wall time (cold, then warm, kept separate), **peak VRAM** (the `Sampler`, `nvidia-smi` poll), **minimum free host
RAM**, the **process-tree private-memory peak**, the ComfyUI prompt id, the graph digest (`graph_digest`),
`loaded_files`, `scale_check` for Qwen outputs, and the error class from `classify_error`. A job that hits an OOM
marker, a driver reset or a GPU loss stops that arm after `ARM_ERROR_LIMIT` (2) failures and the report says so.
Warn, don't block: a time or memory result outside a limit is reported, and the verdict row says it, but the run
carries on to finish the sitting.

### 5.5 Run time (all figures are inference until stage I measures them)

| Arm | Estimate | Basis |
|---|---|---|
| Q4, 28 pictures | about 30 to 60 minutes | IDENT's 60 to 120 s warm per picture with offload |
| Q20, 16 pictures | about 1.5 to 3 hours | 20 steps is about 5x the 4-step cost |
| K-F, 24 pictures | about 10 minutes plus the Forge start | 16.7 s measured on the Klein smoke test |
| K-C, 4 pictures | about 5 minutes plus loads | one cold model load |
| Cold loads and restarts | about 15 minutes | three model sets, one runtime start each |

**Whole batch: roughly 2.5 to 4.5 hours of idle GPU.** Q20 is the one large piece. If stage I shows warm time over
180 s, Q20 is cut to the 4 E5 items and the batch halves (OD-7).

### 5.6 How it runs

An **idle-GPU batch** in the shape of [IDLE-GPU-100](IDLE-GPU-100_idle_batch_inbox.md) section 6.1(d), under the
standing idle-GPU authority (2026-12-07): start only on an empty app queue, phone submissions first, never beside a
live job. It is a class D harness (direct backend): StableNew and Forge are down while it runs, the same constraint
IDENT has, and the runner checks for that before it starts. The K-F arm needs the managed Forge, so it runs first,
then Forge is stopped and the managed ComfyUI starts. It never probes, or sends a request to, a ComfyUI, Forge or
gateway the harness did not start.

## 6. Pass criteria

Each Qwen arm is compared with **K-F** on the same items. All of the following must hold (OD-2 may change them):

1. **Completes.** Every job of the arm finishes; no OOM, crash or GPU loss.
2. **Speed.** Median **warm** time per picture is **at most 180 s** (the same 3-minute limit as IDENT stage I and
   EDIT-CAM Stage A). The cold load is reported, not judged.
3. **Edits land.** On E1 to E4 the arm's "did what was asked: yes" count is at least K-F's, and its keep count is at
   least K-F's.
4. **Does not wreck the rest.** "Rest unchanged: no" and "same person: no" counts are each at most K-F's. A Qwen
   result with a `scale_check` shift or zoom over the limit counts as "small drift" even if the rater passed it.
5. **Multi-image (E5).** At least 3 of the 4 items are "yes" or "partly" for "did what was asked", and at least 2 of 4
   are "keep". K-C, if run, is shown beside as the comparison; it is not a gate.

Reading the result:

- **Q4 passes** -> stage B for the 2511 + Lightning recipe. Q20 is then information about what the LoRA costs.
- **Q4 fails and Q20 passes** (a quality pass, a time fail) -> not a product edit path; record the finding and close.
  Revisit only if a faster recipe appears.
- **Both fail** -> close it; Klein stays the edit model.
- Q20 never becomes a profile at 20 steps unless its median warm time is also within 180 s.

## 7. Owner decisions

Each has a recommendation. The owner decides; nothing here is approved yet.

- **OD-1: approve the screen** as in section 5 (6 sources, 28 items, 72 pictures, arms K-F, K-C, Q4, Q20, two
  sittings). Options: approve; approve with edits; reject. **Recommended: approve.**
- **OD-2: the pass rule** in section 6. Options: as written; change a threshold. **Recommended: as written.** It is the
  weakest rule that still protects against a Qwen arm that is slower or less faithful than what ships.
- **OD-3: Klein on ComfyUI** (K-C) needs the Klein files visible to the managed ComfyUI, which is IDENT's OD-ID2 (one
  `extra_model_paths.yaml` entry for the Forge model folder, a runtime config change). Options: approve with IDENT's;
  drop K-C. **Recommended: approve with IDENT's OD-ID2.** If refused, E5 is rated without a Klein comparison.
- **OD-4: Qwen-Image 2.1 arm (Q21).** Options: add; defer. **Recommended: defer.** It is research-licence only
  (non-commercial), needs a second graph builder, and nothing built on it could ship without a licence decision.
- **OD-5: Flux Kontext.** Options: no-go; add as a third arm. **Recommended: no-go** (section 4).
- **OD-6: profile identity.** Options: a new profile id, `qwen_image_edit_2511_int8`; or a new version of
  `qwen_image_20b_fp8`. **Recommended: a new id.** Different model, files and mode; the txt2img profile keeps refusing
  edits. Decided now only so stage B is not re-opened; nothing is built before a pass.
- **OD-7: run order.** Options: after IDENT stage I in the same idle window; separately later. **Recommended: right
  after stage I,** so Q4's timing is reused and a stage I time failure trims Q20 before it runs.
- **OD-8: first surface** if stage B happens. Options: Review tab "Qwen edit" only; also Photo Optimize and the phone.
  **Recommended: Review tab only first,** mirroring "Klein edit"; the others wait for a keep.
- **OD-9: the 180 s limit.** Options: keep; relax for an edit that takes longer by nature. **Recommended: keep.** It is
  the same limit as IDENT, and a longer limit changes what "interactive edit" means for Review.
- **OD-10: source pictures.** Options: the 6 in section 5.1; swap in the owner's own. **Recommended: the 6 listed,**
  with the owner free to name a replacement before sources are frozen.

## 8. Slices, tests and models

Model and effort come from the matrix in
[ORCHESTRATED_SESSIONS](../ai/workflows/ORCHESTRATED_SESSIONS.md). Every slice carries its own tests, and none may
change `tools/qualification/ident_screen/`.

| Slice | Work | Tests | Model / effort |
|---|---|---|---|
| **S0** | This note, its CODEX_MAP link and budget record | Doc budget, PR gate | Sonnet 5.5 Medium (doc row; written at High as briefed) |
| **S1** | `tools/qualification/edit_eval/`: `plan.py` (sources x tasks x arms, fixed seeds and instructions), job model, runner loop over the shared `ManagedRuntime`, `--dry-run`, file check | Hermetic, no GPU: plan expands to exactly 72 pictures, arm digests, `graph_problems` clean for all graphs, a fake client for the loop, OOM and error-limit handling, Forge-before-Comfy ordering | Sonnet 5.5 High (feature build) |
| **S2** | Source preparation: copy, crop, hash and freeze the 6 sources and the E5 pairs; licence note for the Pexels frames | Hash and size tests; a test that fails if a source is under `output/` or the library | Sonnet 5.5 Medium (fixture change) |
| **S3** | Sitting builder (two sittings, blind ids, equal long side, key file) and `verdict.py` for section 6 | Hermetic: key never in the sitting; ids unique; at most 60 per sitting; verdict golden cases (pass, speed fail, drift fail, partial answers); `scale_check` override | Sonnet 5.5 High |
| **S4** | The idle-GPU run and report: run after IDENT stage I; produce sittings; collect peaks | The dry run must be clean first; the run's own evidence is the report (times, VRAM, RAM, errors) | Sonnet 5.5 Medium (GPU run via an existing harness) |
| **S5** | The owner rates on the phone; `--verdict` and the closeout note in STATUS | Verdict golden cases from S3 | Sonnet 5.5 Medium |
| **B1** | Gated on a pass. Profile contract `qwen_image_edit_2511_int8` v1 (modelled on `comfy_qwen_image_profile.py`), `exact_model_profile.py`, `model_policy.py`, assets and readiness (steps 1 to 3 and 7 of IMAGE_PIPELINE section 12) | `tests/image_backends/`, `tests/assets/`: modes, 1 to 3 sources, frozen sampling, file hashes, profile unaffected when a txt2img one is chosen | Sonnet 5.5 High |
| **B2** | Gated on a pass. Edit capability on the `comfyui` backend: image upload, the edit graph from `qwen_edit_graph`, the wire-format hook, `operation_compatibility`. Confirm the audit ordering "P5-8 after P4-5" (plugin protocol) before this slice | `tests/image_backends/`, `tests/pipeline/`: refusal of img2img on the txt2img profile stays, a source-count test, a graph-digest test, a wire test with a fake Comfy | Opus 5.5 High (a new operation on a txt2img-only backend; a contract design) |
| **B3** | Gated on a pass. `qwen_edit_reprocess.py`, compilers (`reprocess_builder`, `job_builder_v2`, `cli_njr_builder`), the Review tab action and its GUI projection, docs and record | `tests/pipeline/`, Review adapter and GUI tests mirroring `klein_edit_reprocess`; parity gate | Sonnet 5.5 High |
| **B4** | Gated on a pass. One canonical run through the app, and the owner's keep | A recorded run in `docs/Subsystems/Image/` | Sonnet 5.5 Medium |

Order: S1, S2 and S3 can proceed together once OD-1 is approved (S1 and S3 do not touch each other's files). S4 waits
for IDENT stage I and the idle window. Stage B is not started, and not scheduled, until S5 reports a pass.

## 9. Stage B in one paragraph

A pass leads to B1 to B4 above: an exact edit profile on the `comfyui` backend, a "Qwen edit" action next to "Klein
edit" in Review, one canonical run, and the owner's keep. The profile's source count, geometry, sampling and files are
frozen in the profile, not read from a setting. Operation gating stays in `operation_compatibility.py`. It is
**warn, don't block**: a missing qualification record or a tight RAM reading warns; only a missing file or an
operation the backend cannot do refuses.

## 10. Risks and limits

- **Timing is unmeasured.** Every figure in section 5.5 is inference. IDENT stage I gives the first real one.
- **Memory:** 20.5 GB of int8 weights plus a 9.4 GB text encoder on 12 GB VRAM and 47.8 GiB RAM relies on offload.
  The peaks recorded in 5.4 are the evidence; an OOM stops the arm.
- **The baseline is one model on one backend.** K-F and the Qwen arms differ in backend and size handling; the equal
  long side and blind ids remove what a rater could see, but not the real difference in output size.
- **Small sample.** 24 single-image items is a screen, not a benchmark. It can reject; a pass is "worth building", and
  B4's canonical run is the real confirmation.
- **Licence:** Edit-2511, its Comfy repackaging and the Lightning LoRA are Apache-2.0 (EDIT-CAM section 5). Q21 and
  Kontext are non-commercial; neither is in the screen.
- **IDENT drift:** if IDENT-SCREEN changes `qwen_edit_graph.py`, this plan's graph digests change. The dry run catches
  it; S1 pins the digests.

## 11. Evidence and sources

- Repo at `b8378232`: `src/pipeline/klein_edit_reprocess.py`, `src/review/workflow_adapter.py:359`,
  `src/image_backends/operation_compatibility.py`, `comfy_qwen_image_profile.py`, `forge_klein_profile.py`,
  `tools/qualification/ident_screen/`, `tools/review_gateway_rating.py`, `tools/qualification/char_lib_cls1/sittings.py`.
- Docs: [IMAGE_PIPELINE](../Subsystems/Image/IMAGE_PIPELINE.md) sections 4.1 and 12,
  [MODEL_PROFILES](../Subsystems/Image/MODEL_PROFILES.md) section 2.1,
  [PHOTO_REVIEW_REPROCESS](../Subsystems/GUI/PHOTO_REVIEW_REPROCESS.md),
  [IDENT-SCREEN](IDENT-SCREEN_qwen_klein_identity_screen.md),
  [EDIT-CAM](../research/EDIT-CAM-RESEARCH_qwen_edit_and_wan_camera.md) section 5,
  [IDLE-GPU-100](IDLE-GPU-100_idle_batch_inbox.md) section 6.
- Flux Kontext dev model card: read-only fetch on 2026-12-10, no file downloaded.
- Not verified here: any GPU time or memory figure, and the commercial reading of the FLUX.1 [dev] licence.

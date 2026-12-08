# CHAR-LIB: a Character library of consistent stills and short clips for longer scenes (design)

Status: open

Status: **APPROVED 2026-12-06 (owner decisions recorded in section 10). Nothing in this document is built or run; no
GPU run is authorized by it.** The owner's decision on 2026-12-05 (relayed): add Z-Image pose control through ComfyUI as a
phase (section 6, phase CL-Z). On 2026-12-06 the owner decided L3 to L7, L10 and L13 (verbatim in section 10) and the
orchestrator told the owner that the remaining decisions (L1, L2, L9, L11, L12, L14) follow this document's
recommendations unless the owner objects (L8 was already "Yes, add"). Every phase after CL-0 and every GPU run still needs
its own start.
Written by Claude Code (Sonnet 5.5 High, design) on 2026-12-05 from the repository at `origin/main` `6176cd8b`. Read
(not run): the code and documents named below, the managed Forge Neo source and the managed ComfyUI source on this PC,
the model folders (file names and sizes only), and public Hugging Face model cards and file listings (read through a
fetch agent; nothing downloaded, no sign-in, no terms accepted). Two numbers come from a read-only query of the job
database (section 3.6). One model wrote it; section 9 is self-critique, not an independent review.

## 0. Summary

**The owner's request (2026-12-05, verbatim):** "the idea of creating (or selecting) a "Character" and creating lots of
different images/poses/settings/situations (using the same seed and character detailed description, and varying the
poses, settings, etc.) trying to get a "library" of images or clips together to draw upon for a longer "scene" where
those images could be utilized as a source, continuity, or helper image. Is that a workflow that could be implemented,
or how could that work?" Then: "1. Mostly SDXL (until I get better/more consistent results from the others), or if one
of the other's has clearly superior tooling for this. 2. Short clips of each pose too."

**Answer: yes, and most of the machinery exists. The one thing that does not work as hoped is the fixed seed.**

- **A fixed seed plus a fixed description does not hold a face once the pose and setting words change** (section 3.1).
  Identity has to come from somewhere else, so the design makes **identity method a first-class field of the Character**:
  `reference_image` (a picture the model is shown), `lora` (a character LoRA), `curate` (generate many and keep the ones
  that are on-model), or a mix. The seed stays a field (the owner's idea of a controlled set), but nothing relies on it.
- **Recommendation: SDXL, with reference-image conditioning through Forge Neo's built-in IP-Adapter extension, starting
  with IP-Adapter Plus Face (SDXL, ViT-H), plus the existing OpenPose unit for pose, plus curation on the phone.** Reason in
  one line: it is the only identity method that is already inside the pinned runtime, uses a safetensors weight under an
  Apache-2.0 card, needs no face-analysis models, and leaves the second unit free for OpenPose, which is the one pose tool
  that has run for real (63 completed jobs). **This is a preliminary pick.** FaceID Plus v2 and InstantID are stronger on
  paper and carry research-only wording, pickle weights and more companions; FLUX.2 Klein 4B already has a reference-edit
  mode but no pose control. A small blind GPU screen (section 3.7: 5 arms, 12 cases, 60 pictures, about 1 hour of GPU,
  one phone sitting) picks the method on the owner's own pictures. **No other family is clearly superior for this job today**
  (section 3.5); Z-Image gets a pose-control phase because the owner asked for it, not because it wins on identity.
- **Library generation is a pack, not a new engine.** A Character produces an ordinary PromptPack: one **row per pose**
  (each row carries its OpenPose map, because pose conditioning is per row and a Matrix cannot switch it) and a **Matrix
  for setting, expression and outfit**. It compiles through the one path (Intent -> Compiler -> NJR -> `JobService` ->
  Queue -> `PipelineRunner`). The jobs carry the Character in their frozen provenance.
- **The library is a view, not a store.** Pictures stay where they are; membership comes from the Character id frozen in
  each job's provenance, the verdict from Review decisions (new reasons "On-model" and "Off-model"), the tags (pose,
  angle, setting, outfit) from the job's own recipe. Clips are ordinary clip jobs that LEARN-PAIR already links to their
  source picture. There is no second history.
- **Scenes:** a library picture becomes a Storyboard shot's start frame (the `provided` anchor already exists), a helper
  or continuity image, and, if CONT-3 passes, the identity reference for a continuation.

| Phase | What the owner gets | GPU | Estimate (product + tests, lines) |
|---|---|---|---|
| **CL-0** Identity unit (reference image) | A reference-image unit beside OpenPose in the SDXL conditioning contract; readiness refuses missing files, never downloads. Experimental | no | 750 + 600 |
| **CL-S1** Identity screen | The blind screen of section 3.7 picks the method | **about 1 h (plan 1.5 h)** | 450 + 350 |
| **CL-1** Character record | Name, description, negative, model and recipe, references, identity method, optional LoRA; one write path | no | 500 + 400 |
| **CL-2** Library generation | Character x poses x setting/expression/outfit as a generated pack, with a preview and a count | small real run (about 25 pictures) | 650 + 500 |
| **CL-3a / CL-3b** Library view and phone curation | A Characters view on the desktop; On-model / Off-model and pose, setting and outfit tags on the phone | no | 500 + 400 / 600 + 450 |
| **CL-4** Short clips per pose | "Make clips for the approved poses" from the Character's clip recipe; optional pose-driven clip (experimental) | clips: owner's go | 450 + 350 / 400 + 300 |
| **CL-5** Scenes | Pick library pictures as Storyboard shot starts and continuity or helper images; identity reference for Continue if CONT-3 passes | no | 450 + 350 (+ CONT-3 section 3.2) |
| **CL-Z** Z-Image pose through ComfyUI | A Comfy Z-Image profile and graph, the Fun ControlNet Union weight, a pose unit with admission | qualification run, about 30 min | 900 + 700 |
| **CL-6** (optional) Library as a training set, on-model score | Export the curated set for a LoRA (needs the trainer decision); an advisory similarity score that pre-sorts curation | no | later |

Owner decisions are in section 10 (OD-L1 to OD-L14). The first stop is after CL-S1: the screen decides the identity
method, and nothing after CL-1 should be built on a method the screen did not support.

**Build status.**

- **CL-0: BUILT (code and tests merged with its PR; no GPU run), experimental.** Reference-image units are admitted in the
  `controlnet.v1` envelope as modalities `identity` (Plus Face, FaceID Plus v2, InstantID's adapter) and `identity_keypoints`
  (InstantID's ControlNet), compiled and dispatched on the one canonical path for Forge Neo's bundled `sd_forge_controlnet` and
  `sd_forge_ipadapter`. The input is a reference picture read from `<state>/identity_references/` (not the OpenPose library),
  frozen by SHA-256; the `preprocessor` is the exact Forge module name. Up to three units (InstantID's two halves plus OpenPose).
  Every file is pinned by SHA-256 and size (`src/assets/controlnet_identity.py`, seven `identity-*` entries in
  `config/curated_asset_catalog.json` with source, revision and, for the two conversions, both the upstream `.bin` hash and the
  converted hash); dispatch refuses a missing, altered or ambiguous file before any request, so Forge never downloads the encoder or
  the face models; no pickle is loaded. Contract and refusals: `IMAGE_PIPELINE.md` section 3.1 ("Identity units").
  **Needs a GPU check (not established by the hermetic tests):** that Forge loads each converted safetensors and applies the
  identity, the exact module names against a live Forge, ADetailer after an identity unit, InstantID's keypoints beside an OpenPose
  map, VRAM fit on 12 GB, and likeness itself. Not in CL-0: the Prompt tab editor for identity units, up to three references per
  Character (CL-1), the Character folder (CL-1).
- **CL-S1 (screen harness): BUILT (code and tests in its PR; no GPU run).** `tools/qualification/char_lib_cls1/` holds the plan
  (the block in section 3.8, pinned by a digest), an offline `--dry-run` that compiles all 60 jobs through the product path, a
  guarded `--run --plan-digest`, the blind sitting in review-gateway format and the verdict. The GPU run still needs its own go
  naming the plan digest (OD-L4). SFW-only sources, `photoMomentumSDXLNSFW_v20` with ADetailer on. How to run and what it
  found while being built: section 3.8.
- CL-1 onward: not started.

## 1. The request, and what a "library" can honestly mean

The owner wants a Character he can make many pictures of, in different poses, settings and situations, curated into a
library, with a short clip per pose, that a longer scene can then draw on as start frames, continuity or helpers.

What this is not: a guarantee of identity. Every method below is **evidence of resemblance** that the owner confirms by
looking. The library's value is the curation (the owner's "on-model" verdict), not the generator. That sets the rules: a
picture enters scenes only after the owner marks it on-model; method comparisons are blind (the owner rates without knowing
the arm); and a screen result says what happened on his pictures with one seed each, not how often.

## 2. What exists (checked at `6176cd8b`)

| Capability | Where | What it gives CHAR-LIB, and its limit |
|---|---|---|
| PromptPack rows ("slots") and Matrix: `[[name]]` markers, `matrix.slots[{name, values}]`, modes, a limit (default 8) | `docs/Subsystems/PromptPacks/PROMPTPACKS_AND_PROMPTING.md` sections 2.1 and 3; `src/pipeline/matrix_expansion_plan.py` | Setting, expression and outfit are Matrix dimensions. **The Matrix does not switch OpenPose**: `controlnet_openpose` and `controlnet_units` are declared per row, so one pose = one row |
| Actors: LoRAs resolved before the row's own LoRAs, owning their trigger phrases | `src/pipeline/resolution_layer.py` (`KIND_ACTOR`), `src/training/lora_manager.py` (`resolve_actor`, manifest of `character_name`, weight path, trigger phrase) | The existing hook for a **character LoRA**. LoRA use is supported whether or not StableNew trained it |
| Character Training | `docs/Subsystems/Training/Character_Embedding_Workflow_v2.6.md` section 0.1 | **On hold**: no trainer contract. A LoRA trained elsewhere can still be registered and used |
| OpenPose and ordered ControlNet units (openpose, canny, depth), SDXL on Forge, base txt2img only, pre-rendered maps only, at most two units, frozen into the NJR by SHA-256, never bytes | `IMAGE_PIPELINE.md` section 3.1; `src/conditioning/controlnet.py`, `src/pipeline/controlnet_compile.py`, `src/image_backends/forge_controlnet_units.py` | Pose control that works: **63 completed jobs carry an OpenPose declaration** (42 in October, 21 in November, all on SDXL checkpoints; 9 more were cancelled, 0 failed) per a read-only query of `state/jobs.sqlite3`. Median 14.3 s each |
| Reference-map creation: Canny (OpenCV), depth (Depth Anything V2 Small, CPU), OpenPose (DWPose ONNX) from a picture, saved into the library | `src/conditioning/reference_map/`; the depth model is now installed (`models/StableNewAux/depth-anything-v2-small-hf`, owner-confirmed 2026-12-05) | Pose maps from the owner's own pictures; depth maps of a background plate to hold a setting |
| The owner's pose files have geometry problems; a separate CN-UX PR adds warnings | in flight (not on `main`; stated by the coordinator) | Library poses come from maps that pass those warnings |
| Review: Keep/Delete with reasons, lanes, owner-editable lists (`review_lists.json`), image reasons (face, hands, anatomy, composition...), clip reasons `identity_drift` and `identity_kept` | `src/review/review_lists.py` lines 160 to 232; `REVIEW_GATEWAY.md` sections 17 and 19 | **No image reason says "on-model" or "off-model"**; additive reasons are the natural verdict |
| Rate lane and blind sittings: `scores` and enum-question sittings, keys kept on the PC | `REVIEW_GATEWAY.md` section 9; `tools/qualification/zimage_img2img/sittings.py`; `src/video/video_eval_rating_task.py` | The screen's rating surface |
| CR-2 clip ratings (Motion, Action, Prompt, **Same person**), CR-3 Best of group | `REVIEW_GATEWAY.md` sections 46 and 48; `src/review/clip_review.py` | Per-clip identity verdicts already exist |
| Learning experiments and What You Keep | `LEARNING.md` (controlled experiments; phone tests with a sitting per finished experiment, sections 3.25 and 3.26) | Observational evidence about what the owner keeps; never mixed with blind results |
| Clip recipes (`profiles/video/<id>/rNNNN.json`, immutable revisions, one write path), Make clips batches (1 to 25 desktop, 50 phone), Continue | `VIDEO_PIPELINE.md` section 4.6; `src/app/clip_recipe_library.py`; `REVIEW_GATEWAY.md` section 42 | A Character's clip recipe is an ordinary recipe id |
| LEARN-PAIR: a `clip_pair_link` row ties each finished clip to its source picture's bytes and job; 3,068 links on the live records; "Pictures then clips in one step" (Stage 3) designed, not built | `LEARN-PAIR_picture_to_clip_preference_design.md`; `src/learning/clip_pair_links.py` | Library picture -> clip links come free. Stage 3 is a possible later reuse |
| Storyboards and multi-shot sequences: shots with an authored (`provided`) anchor image (path and SHA-256, exactly the sequence size), carried anchors, Storyboard tab "New from clip or image" | `STORYBOARDS.md`; `VIDEO_PIPELINE.md` section 7.1 | A library picture is a shot start. The anchor must be exactly the frame size |
| Video pose engines: Wan Animate-2 (a driving clip plus a reference picture), Fun Control Pose and Canny. FUN-POSE 2026-12-05, owner-rated blind: pose clearly below Canny on driver bleed; **Animate-2 still best overall** | `FUN-POSE_pose_map_fun_control.md`; `STATUS.md`; `MOTION_LIBRARY.md` | Optional pose-driven clip from a library picture, with a driver from the Motion Library |
| CONT-3: does the original picture as an SVI reference keep the person across a continuation? Harness built and tested offline; screen **not run** | `CONT-3_svi_identity_reference_screen.md` | Decides whether Continue gets an identity reference (scenes, CL-5) |
| Image families: FLUX.2 Klein 4B FP8 (Forge exact profile, `single_reference_edit`), Z-Image-Turbo (Forge profiles v1 to v6, up to two LoRAs, ControlNet unsupported), Qwen-Image 2.1 and 20B (Comfy, txt2img only) | `MODEL_PROFILES.md` sections 2.1, 2.2, 2.3; `src/image_backends/comfy_qwen_image_profile.py` | Section 3.5 |
| Output library and content visibility: SFW mode redacts prompt-bearing text and withholds thumbnails on the desktop | `src/controller/content_visibility_resolver.py`; `docs/runbooks/stablenew_output_library.md` | Section 7 |

## 3. Identity: what holds a person, and which method

### 3.1 What a fixed seed does (and does not)

A seed fixes the starting noise. It makes a prompt reproducible; it does not make a *person* reproducible. Once the
prompt's pose, setting, clothing or framing words change, the model's reading of the description changes with them and the
same noise gives a different face. The owner's idea (same seed, same description, vary the rest) reduces variation in
layout and lighting. It does not hold identity. (This is general behaviour of diffusion models and the stated premise of
the request; it is not measured here, and arm A0 of the screen measures it on the owner's own pictures.) A fixed seed
therefore stays a Character field, defaulting to the owner's setting, and is never counted as the identity method.

Identity has three sources, and the Character names which it uses:

| Method id | Source of identity | Status here |
|---|---|---|
| `reference_image` | the model is shown one or more approved pictures at generation time (IP-Adapter, FaceID, InstantID on SDXL; a reference latent on Klein and Qwen 2.1) | SDXL: inside the pinned Forge Neo, **not admitted by StableNew**; Klein: admitted (one source, Review edit intent) |
| `lora` | a character LoRA applied through the actor hook | supported for use; **training on hold**; the curated library is exactly the dataset a LoRA needs (CL-6) |
| `curate` | generate many, keep the on-model ones | works today with no new tool; the phone verdict is new (CL-3b) |
| `none` | description and seed only | the screen's control arm A0 |

Methods combine (`reference_image` + `curate` is the default recommendation), so the field is an ordered list, not one value.

### 3.2 SDXL in the managed Forge Neo: what the bundled extension supports (read-only)

Read in `%LOCALAPPDATA%\StableNew\Forge\neo-d70373eb\source\extensions-builtin\sd_forge_ipadapter\scripts\forge_ipadapter.py`
and `lib_ipadapter\IPAdapterPlus.py` (Neo at the pinned commit `d70373eb`; code derived from the ComfyUI IPAdapter Plus node,
GPL-3.0 licence file in the extension). Nothing was started or loaded.

| Method | In Neo? | How it appears (as read) | Files it needs |
|---|---|---|---|
| IP-Adapter (basic, Plus, **Plus Face**) | **Yes** | preprocessors "CLIP-ViT-H (IPAdapter)" and "CLIP-ViT-bigG (IPAdapter)"; the control model is any file whose name matches `IP-Adapter` | the adapter file plus a CLIP vision encoder |
| IP-Adapter **FaceID** (incl. Plus v2) | **Yes** | preprocessor "InsightFace+CLIP-H (IPAdapter)"; the loader switches to FaceID when the adapter has FaceID keys, and a file name containing `v2` sets the v2 flags | adapter `.bin`, CLIP-H, insightface `buffalo_l` (`FaceAnalysis`, CPU) |
| **InstantID** | **Yes** (two units) | preprocessor "InsightFace (InstantID)" for the IP-Adapter half, and the legacy `instant_id_face_keypoints` preprocessor for the ControlNet half (`forge_legacy_preprocessors`) | `ip-adapter.bin`, the InstantID ControlNet, insightface `antelopev2` |
| **PuLID** | **No** (no occurrence in the Neo source tree) | none | none |
| Reference-only / AdaIN | Yes (`forge_preprocessor_reference`) | style and layout transfer, **not an identity method** | none |
| Klein reference latents | Yes, in the FLUX.2 engine (`klein_do_reference`) | a different family; section 3.5 | the Klein weights already installed |

The managed Forge venv already holds `insightface 2.1`, `onnxruntime 1.30.0`, `onnx` and `facexlib` (listed in
`venv\Lib\site-packages`; the constraints pin `insightface==2.1`). Whether `FaceAnalysis` runs there is untested.

**Three behaviours of the extension that matter for StableNew's "never downloads" rule** (read in the code):

1. If a CLIP vision file is absent the preprocessor fetches it from `huggingface.co/h94/IP-Adapter` at first use
   (`load_file_from_url`), saved under the name `CLIP-ViT-H-14.safetensors` (or `CLIP-ViT-bigG.safetensors`) in Forge's
   `ControlNetPreprocessor` folder (`data\models\ControlNetPreprocessor` exists and is empty).
2. For `antelopev2` the loader fetches the five onnx files from `huggingface.co/DIAMONIK7777/antelopev2` if missing.
3. So readiness for an identity unit has to be a **pre-dispatch refusal of any missing file**, as
   `resource_readiness.py` already does for ControlNet weights, not a trust that the extension will fetch it. The files are
   pre-staged by the owner (OD-L5) under the exact names.

**What StableNew does not have today (verified):** the unit contract admits only `openpose`, `canny`, `depth` modalities and
**only `preprocessor: "None"`** ("automatic preprocessing is refused", `IMAGE_PIPELINE.md` section 3.1;
`forge_controlnet_units.py` identities `thibaud_xl_openpose`, `xinsir_openpose_sdxl`, `diffusers_xl_canny_full`,
`diffusers_xl_depth_full`). The curated asset catalog has no IP-Adapter, FaceID or InstantID entry (`config/curated_asset_catalog.json`).
The managed ComfyUI has **no IPAdapter or InstantID node** (none in `comfy_extras`; `custom_nodes` is empty by design), so
Forge is the only SDXL path. The ControlNet weights on disk today are the Canny, Depth and Thibaud OpenPose files
(`a1111-models\ControlNet`); **no IP-Adapter, FaceID, InstantID, insightface or CLIP-ViT-H-14 file is present** (searched the
model folders by name).

Additions needed (CL-0): a new unit modality `identity` (exact preprocessor names above, not free text), a readiness check
for its files, a frozen SHA-256 for the reference picture (the OpenPose snapshot pattern), the Forge wire step, and for InstantID
a unit cap above two (InstantID is two units, so InstantID + OpenPose is three).

### 3.3 Model files, sources, sizes, licences (not downloaded)

Sizes are the Hugging Face listing's rounded figures, read 2026-12-05. Licence is what each card states.

| Method | File | Source | Size | Licence as stated |
|---|---|---|---|---|
| IP-Adapter Plus Face (SDXL, ViT-H) | `ip-adapter-plus-face_sdxl_vit-h.safetensors` | `h94/IP-Adapter` (`sdxl_models`) | 848 MB | Apache-2.0 (card tag), not gated |
| its encoder (OpenCLIP ViT-H-14) | `models/image_encoder/model.safetensors` | `h94/IP-Adapter` | 2.53 GB | Apache-2.0 |
| IP-Adapter Plus (SDXL, ViT-H) | `ip-adapter-plus_sdxl_vit-h.safetensors` | `h94/IP-Adapter` | 848 MB | Apache-2.0 |
| IP-Adapter basic (SDXL, bigG) | `ip-adapter_sdxl.safetensors` + `sdxl_models/image_encoder/model.safetensors` | `h94/IP-Adapter` | 703 MB + 3.69 GB | Apache-2.0 |
| FaceID Plus v2 (SDXL) | `ip-adapter-faceid-plusv2_sdxl.bin` (pickle; a 372 MB `_lora.safetensors` is listed beside it) | `h94/IP-Adapter-FaceID` | 1.49 GB | no licence tag; the card says the insightface models are non-commercial research and the FaceID models are released for research only |
| FaceID (SDXL) | `ip-adapter-faceid_sdxl.bin` | same | 1.07 GB | same |
| insightface `buffalo_l` | fetched by `FaceAnalysis` | insightface | not read | same research-only wording (card of FaceID) |
| InstantID IP-Adapter | `ip-adapter.bin` (pickle) | `InstantX/InstantID` | 1.69 GB | Apache-2.0 (card tag) |
| InstantID ControlNet | `ControlNetModel/diffusion_pytorch_model.safetensors` | same | 2.5 GB | Apache-2.0 |
| `antelopev2` face models (5 onnx) | `1k3d68`, `2d106det`, `genderage`, `glintr100`, `scrfd_10g_bnkps` | `DIAMONIK7777/antelopev2` (a mirror; no model card) | 144 + 5 + 1.3 + 261 + 17 MB (428 MB) | none stated on the page; the InstantID card points at insightface's manual download; insightface's own wording (non-commercial research) is the one the FaceID card quotes |
| Z-Image Fun ControlNet Union (original) | `Z-Image-Turbo-Fun-Controlnet-Union.safetensors` | `alibaba-pai/Z-Image-Turbo-Fun-Controlnet-Union` | 3.1 GB | Apache-2.0 (card tag), not gated |
| Z-Image Fun ControlNet Union 2.1 and lite | `...-2.1-lite-2601-8steps.safetensors` (2.02 GB); the full 2.1 files (6.71 GB) | `alibaba-pai/Z-Image-Turbo-Fun-Controlnet-Union-2.1` | 2.02 or 6.71 GB | Apache-2.0 |

Two points that were decisions, now made (2026-12-06): the FaceID and InstantID adapters are **`.bin` pickles**
(StableNew's own auxiliary rule is safetensors only; the Neo loader code passes `safe_load=True` for its adapter loader,
whether every unit load path does is unchecked), and the **research-only wording** on FaceID and the insightface models.
Plus Face has neither problem. **Decided (OD-L7): no pickle is ever loaded at runtime.** Each `.bin` is converted offline to
safetensors and only the converted file is admitted; the catalog records both the upstream `.bin` SHA-256 and the converted
`.safetensors` SHA-256 (and size), and readiness refuses a converted file whose hash differs from the pin. **Decided
(OD-L6):** the research-only wording is accepted for personal, local, non-commercial use. Totals for the screen (OD-L5): Plus Face about 3.4 GB; FaceID Plus v2 about 1.5 GB plus `buffalo_l`;
InstantID about 4.6 GB. The Z-Image weight for CL-Z is 3.1 GB (original) or 2.0 GB (2.1 lite).

Names: Neo picks an IP-Adapter control model by file-name filter (`IP-Adapter`, `IP_Adapter`; `Instant-ID`, `Instant_ID`), and
InstantID's own `ip-adapter.bin` matches the first, so it must be saved under a distinguishing name (as the existing
catalog does with `suggested_filename`).

### 3.4 Characters of each method (documented behaviour, not measured here)

- **IP-Adapter Plus Face**: conditions on a face crop's CLIP image embedding; follows the reference's face and (weakly)
  hair; the prompt and OpenPose still control pose and setting; strength trades likeness against prompt obedience.
- **FaceID Plus v2**: adds an insightface identity embedding, usually a tighter face lock than Plus Face, with a
  documented trade in flexibility; needs the face detector to find a face in the reference.
- **InstantID**: the strongest face lock of the three on paper, but its ControlNet takes face **keypoints** that fix the
  head's position and orientation, so it fights a different head pose in the OpenPose map, and it uses two units.
- None of the three is a body-identity method. Body type, tattoos and outfit follow the prompt, which is why the Character
  also carries a description.

### 3.5 Other installed families, compared on this job (evidence-based)

| Family | Reference or edit capability in the pinned runtime | In StableNew today | Pose control | Verdict for CHAR-LIB |
|---|---|---|---|---|
| **FLUX.2 Klein 4B FP8** (Forge exact profile) | Neo's FLUX.2 engine takes reference latents (`klein_do_reference`, `backend/diffusion_engine/flux2.py`) | `single_reference_edit`: exactly one source, denoise 1.0, entered only from the Review edit intent (`klein_edit_reprocess.py`); the profile turns **ControlNet, negative prompt, ADetailer and (with an edit) LoRAs off** (`MODEL_PROFILES.md` 2.1) | none; pose by words | A real contender for identity and the **only reference method already admitted**. Included as screen arm A4. Not superior for this job: no pose maps, one reference, no LoRA with edit |
| **Klein Base 9B** | same engine family | refused: `NO_GO_RESOURCE_RISK`, runs with a warning, not re-run since MODEL-FIX (`STATUS.md`) | none | Out |
| **Qwen-Image 2.1** (int8, 7.26 GB; encoder 9.35 GB) | The pinned ComfyUI node `TextEncodeQwenImage21` takes **up to 16 reference images** (seen by the text encoder and spliced in as latents) and the 2.1 Fun ControlNet loader exists (`nodes_qwen.py`, `nodes_model_patch.py`) | txt2img only; the profile refuses input images, LoRAs and embeddings (`comfy_qwen_image_profile.py`); the existing graph passes no images | a Qwen-Image 2.1 Fun ControlNet loader exists; no such weight is installed | The strongest *capability* on paper for multi-reference identity. **Not clearly superior today**: not admitted, no physical identity evidence, licence "Qwen Research License (non-commercial)" in the profile, heavy encoder. A candidate for a later screen, not a phase |
| **Qwen-Image 20B** (FP8, Apache-2.0) | the base 20B has no reference input in the node set I read (the Edit nodes `TextEncodeQwenImageEdit` and `...Plus` exist, with an Edit model not installed) | txt2img only | none installed | Out |
| **Z-Image-Turbo** | `TextEncodeZImageOmni` (up to 3 reference images) exists for the Omni variant, **which is not installed**; Turbo has no reference input | Forge profiles v1 to v6, txt2img and img2img, up to two pinned LoRAs, **ControlNet refused** (`forge_zimage_profile.py`) | **Fun ControlNet Union** through the Comfy `ZImageFunControlnet` node (3.1 GB; Apache-2.0 per card), not admitted anywhere | Pose control, not identity. Added as phase CL-Z (section 6) at the owner's request |
| **SDXL on Forge Neo** | IP-Adapter, FaceID, InstantID (section 3.2) | **OpenPose, Canny, Depth units admitted and run (63 completed OpenPose jobs)**; LoRAs; ADetailer; any pinned checkpoint | yes, proven | **Recommended** |

Honest reading: nothing installed is clearly superior on tooling. SDXL's advantage is that pose control and LoRAs are
already shipped and exercised; its weakness is that the reference-image unit is not yet admitted. Klein has the one
reference mode that is admitted but no pose. Qwen 2.1 is the family to watch for reference conditioning, and it is not
in a state to be screened without a new graph and admission.

### 3.6 Recommendation

1. **SDXL on Forge Neo** with `photoMomentumSDXLNSFW_v20` as the screen and default checkpoint and the ADetailer
   (face-fix) stage on after generation (owner, OD-L3, 2026-12-06).
2. **Identity: `reference_image` with IP-Adapter Plus Face first** (Apache-2.0, safetensors, 848 MB + 2.53 GB encoder, no
   insightface), **OpenPose for pose**, **`curate`** on the phone. FaceID Plus v2 and InstantID enter the screen as
   challengers so the pick is evidence; if the owner declines their licence wording or pickle weights (OD-L6, OD-L7) they
   are dropped and the screen runs on three arms.
3. **A character LoRA** is the long-run answer for a character the owner wants everywhere; the curated library is its
   training set (CL-6, behind the trainer decision that holds Character Training).
4. The method is chosen at the screen, not here.

Measured inputs for the screen's cost: completed SDXL txt2img jobs in November 2026 with one image and an OpenPose
declaration took a median **14.3 s** (p90 16.1 s, n=21, all 768x1024); without OpenPose a median 9.3 s (p90 12.9 s,
n=16,241); txt2img plus ADetailer a median 25.6 s (n=6,933). Wall time from `started_at` to `completed_at` in
`state/jobs.sqlite3` (read-only, `mode=ro`); includes any model swap. The overhead of an identity unit is **not measured**.

### 3.7 The identity screen (the plan; CL-S1)

**Question.** Which identity method keeps the person across different poses and settings on SDXL, at what cost in pose
obedience, compared with description-and-seed alone and with Klein's reference edit?

**Decided 2026-12-06 (OD-L3, OD-L9):** every SDXL arm runs on `photoMomentumSDXLNSFW_v20` and **with the ADetailer
(face-fix) stage on after generation**, the same stage settings in every arm (A4, Klein, has ADetailer off by its profile,
so the A4 comparison states that difference). Because this checkpoint is NSFW-capable, the screen keeps **SFW-only sources,
descriptions and prompts** and the screen's pictures never leave the PC except as the re-saved blind items. ADetailer
re-draws the face, so it can pull a face toward or away from the reference; the final (post-ADetailer) picture is the one
judged, and the finding says so.

**Arms (5; the same checkpoint, sampler, size, strength settings fixed in the plan):**

| Arm | Identity | Pose | Notes |
|---|---|---|---|
| A0 control | description + fixed seed | OpenPose | the owner's idea as stated; shows what the seed alone holds |
| A1 | IP-Adapter Plus Face (ViT-H) | OpenPose | two units |
| A2 | IP-Adapter FaceID Plus v2 | OpenPose | two units; `.bin` and research-only wording (OD-L6, OD-L7) |
| A3 | InstantID (IP-Adapter + keypoints ControlNet) | head pose from the keypoints, body by prompt | OpenPose would make three units; run as designed, so pose fidelity is part of the finding |
| A4 | Klein 4B `single_reference_edit` | by prompt only | admitted today; Review edit intent; the profile admits only 768x1024 or 1024x1024, so the cases use 768x1024 |

**Cases (12):** three characters (each the owner's own SFW picture, with its recorded prompt as the description, all clothed
and one person, as CONT-3 sources were checked) x four pose-and-setting cases (a pose map from the owner's library or created
from an SFW picture with passing geometry, plus a different setting and outfit words). One seed per case, shared by all
arms (paired), as CONT-3 and HELPER-SCREEN did. **60 pictures.** The sources are opened by the operator before approval.

**GPU time (estimate, not measured):** SDXL arms scale the measured 14.3 s: A0 about 3 min for 12, A1 about 5 to 6, A2 about
7, A3 about 8 (two units, a 2.5 GB ControlNet on a 12 GB card), A4 about 6 (Klein's own envelope is not measured here);
generation about 30 min, plus about five runtime starts and model loads (about 3 to 5 min each). **About 1 hour; plan
1.5 hours with the app closed** (the headless runners refuse to start while the app or a Forge is live). Peaks are
recorded, never a stop, as in CONT-3.

**How it runs.** On the canonical path through a private queue and output root (the `zimage_img2img` harness pattern:
`JobService.submit_njrs`, single-node runner, `PipelineRunner.run_njr`, a plan digest, jobs submitted once). A0, A4 and the
pose map are admitted today. A1 to A3 need **CL-0**. That is the main cost question (OD-L11): a thin product slice (recommended:
`img_forge_100`'s own header records that a hand-built harness duplicated production authority and was superseded) or a raw
Forge API harness in `tools/qualification` (cheaper, precedent `img115`).

**Phone sitting (blind).** One sitting registered through the review gateway's rating task, in the `zimage_img2img` format:
the reference picture beside one result, pictures re-saved from pixels (no embedded metadata), order by digest, the key
(arm, case) kept on the PC. Three enum questions per item: **Same person as the reference** (Yes / Partly / No), **Pose and
setting as asked** (Yes / Partly / No), **Would keep for the library** (Yes / No). 60 items; about 10 minutes of taps; split
into sittings of at most 11 items if the format's limit is kept (OD-L11 notes it).

**Pass rule (fixed now; the owner may change it at approval).** `y(X)` is the number of "Same person: Yes". A method is **a
candidate** only if `y >= 8` of 12, `y(X) - y(A0) >= 4`, "Pose and setting" Yes or Partly in at least 10, and "keep" Yes in at
least 6. The pick is the candidate with the most `y`; ties go to the Apache-2.0, safetensors, fewest-unit method. **No candidate**
means the library runs on `curate` alone and the question reopens with a LoRA. A result one answer from a threshold is
**inconclusive** and nothing is re-run without a new approval. This is a screen on three people with one seed each, not a
significance test.

### 3.8 The CL-S1 harness (built; how to run it)

`tools/qualification/char_lib_cls1/` mirrors the CONT-3 pattern (`tools/qualification/cont3_svi_ref/`): a plan whose digest is
the approval, an offline compile of every job, a run that refuses anything but that digest, a blind sitting and a verdict rule.
It builds on CL-0 (identity units), the OpenPose compiler and Review's Klein edit builder; it adds no product behaviour.

**Plan digest:** `c26312d17acea4b0fce65ea1a603389dbc783660590bba74f20a2e9250645ccc`

The digest is the SHA-256 of the plan block below as canonical JSON (sorted keys, `,` and `:` separators, ASCII). The block is the
same document as `tools/qualification/char_lib_cls1/plan.json`; a test fails if the two differ or the digest string here is not the
plan's. Editing a seed, a weight, a word, a character or a threshold changes the digest, so it needs a new approval.

<!-- cls1-plan:begin -->
```json
{
 "schema": "stablenew.char-lib-screen-plan.v1",
 "question": "Which identity method keeps the person across different poses and settings on SDXL, at what cost in pose obedience, compared with description-and-seed alone and with Klein's reference edit?",
 "content": "sfw only: the sources, descriptions and prompts are clothed, one person, and carry no adult words; the negative prompt excludes adult content",
 "checkpoint": "photoMomentumSDXLNSFW_v20.safetensors",
 "recipe": {
  "width": 768,
  "height": 1024,
  "steps": 40,
  "cfg_scale": 7.5,
  "sampler_name": "Euler a",
  "scheduler": "Exponential",
  "clip_skip": 2,
  "vae": "",
  "batch_size": 1,
  "enable_hr": false
 },
 "negative_prompt": "blurry, low quality, distorted, deformed, bad anatomy, extra fingers, extra limbs, text, watermark, nsfw, nude, naked, explicit",
 "adetailer": {
  "enabled": true,
  "enable_face_pass": true,
  "enable_hands_pass": false,
  "ad_hands_enabled": false,
  "adetailer_model": "face_yolov8n.pt",
  "adetailer_confidence": 0.3,
  "adetailer_denoise": 0.4,
  "adetailer_steps": 28,
  "adetailer_cfg": 7.0,
  "adetailer_sampler": "DPM++ 2M",
  "adetailer_scheduler": "inherit",
  "adetailer_padding": 32,
  "ad_dilate_erode": 4,
  "ad_mask_blur": 4,
  "ad_mask_merge_invert": "None",
  "ad_mask_filter_method": "Area",
  "ad_mask_k_largest": 3,
  "ad_mask_min_ratio": 0.0,
  "ad_mask_max_ratio": 1.0,
  "ad_inpaint_only_masked": true,
  "ad_use_inpaint_width_height": false
 },
 "prompt_rule": {
  "sdxl": "photograph of {description}, {setting}, full body, natural light, sharp focus",
  "klein": "Keep the same person's face and hair. {klein}"
 },
 "pose_unit": {
  "model": "thibaud_xl_openpose",
  "weight": 1.0,
  "guidance_start": 0.0,
  "guidance_end": 1.0
 },
 "arms": {
  "A0": {
   "label": "control: description + fixed seed",
   "backend": "sdxl",
   "pose": true,
   "identity_units": []
  },
  "A1": {
   "label": "IP-Adapter Plus Face (ViT-H) + OpenPose",
   "backend": "sdxl",
   "pose": true,
   "identity_units": [
    {
     "modality": "identity",
     "model": "ip-adapter-plus-face_sdxl_vit-h",
     "preprocessor": "CLIP-ViT-H (IPAdapter)",
     "weight": 0.7,
     "guidance_start": 0.0,
     "guidance_end": 1.0
    }
   ]
  },
  "A2": {
   "label": "IP-Adapter FaceID Plus v2 + OpenPose",
   "backend": "sdxl",
   "pose": true,
   "identity_units": [
    {
     "modality": "identity",
     "model": "ip-adapter-faceid-plusv2_sdxl",
     "preprocessor": "InsightFace+CLIP-H (IPAdapter)",
     "weight": 0.8,
     "guidance_start": 0.0,
     "guidance_end": 1.0
    }
   ]
  },
  "A3": {
   "label": "InstantID (adapter + keypoints ControlNet), no OpenPose",
   "backend": "sdxl",
   "pose": false,
   "identity_units": [
    {
     "modality": "identity",
     "model": "instant-id_face-adapter_sdxl",
     "preprocessor": "InsightFace (InstantID)",
     "weight": 0.8,
     "guidance_start": 0.0,
     "guidance_end": 1.0
    },
    {
     "modality": "identity_keypoints",
     "model": "instant-id_controlnet_sdxl",
     "preprocessor": "instant_id_face_keypoints",
     "weight": 0.8,
     "guidance_start": 0.0,
     "guidance_end": 1.0
    }
   ]
  },
  "A4": {
   "label": "Klein 4B single-reference edit (no ADetailer, no ControlNet, no seed)",
   "backend": "klein",
   "pose": false,
   "identity_units": []
  }
 },
 "characters": [
  {
   "id": "jasnah",
   "original_sha256": "324dac29be4e5c3aa84297c07e2b26e93ade0eebdcb4d853a91579e0cf187a9e",
   "basis": "owner-labelled sfw (label sitting eval-sources-stormlight-2), 768x1024",
   "description": "a woman in her thirties with warm brown skin, dark brown eyes, high cheekbones and a long black braid over one shoulder"
  },
  {
   "id": "dalinar",
   "original_sha256": "cc1fb3ec44d259f49116fb0fd677a7a07eb39b4ca6b8ea4cea7224c6db5343b6",
   "basis": "owner-labelled sfw (label sitting eval-sources-stormlight-2), 768x1024",
   "description": "a man in his fifties with short grey hair, a short grey beard, blue eyes and a weathered tanned face"
  },
  {
   "id": "adolin",
   "original_sha256": "0b6b89fa21426b17d76116d71b5d9dc8818fe739de34e4658196a7a87011c57d",
   "basis": "owner-labelled sfw (label sitting eval-sources-stormlight-2), 768x1024",
   "description": "a man in his twenties with swept blond hair, blue eyes and a clean-shaven face"
  }
 ],
 "cases": [
  {
   "case": "c1",
   "pose": "standing",
   "setting": "standing in a sunlit park with tall green trees behind, arms relaxed at the sides, wearing a plain grey jacket, a white shirt and dark jeans",
   "klein": "Show them standing in a sunlit park with tall green trees behind, arms relaxed at the sides, wearing a plain grey jacket, a white shirt and dark jeans."
  },
  {
   "case": "c2",
   "pose": "walking",
   "setting": "walking along a wet city street in light rain, mid stride, wearing a long dark coat and a red scarf",
   "klein": "Show them walking along a wet city street in light rain, mid stride, wearing a long dark coat and a red scarf."
  },
  {
   "case": "c3",
   "pose": "seated",
   "setting": "sitting on a wooden chair at a table in a bright cafe, hands resting on the table, wearing a cream knit sweater and dark trousers",
   "klein": "Show them sitting on a wooden chair at a table in a bright cafe, hands resting on the table, wearing a cream knit sweater and dark trousers."
  },
  {
   "case": "c4",
   "pose": "waving",
   "setting": "standing on a sandy beach at sunset with one arm raised and waving, wearing a light blue shirt and tan shorts",
   "klein": "Show them standing on a sandy beach at sunset with one arm raised and waving, wearing a light blue shirt and tan shorts."
  }
 ],
 "seeds": {
  "jasnah": {
   "c1": 7101,
   "c2": 7102,
   "c3": 7103,
   "c4": 7104
  },
  "dalinar": {
   "c1": 7201,
   "c2": 7202,
   "c3": 7203,
   "c4": 7204
  },
  "adolin": {
   "c1": 7301,
   "c2": 7302,
   "c3": 7303,
   "c4": 7304
  }
 },
 "poses": {
  "standing": {
   "file": "cls1_standing_768x1024.png",
   "keypoints": [[384, 172], [384, 262], [312, 268], [292, 400], [284, 528], [456, 268], [476, 400], [484, 528], [338, 540], [332, 742], [328, 938], [430, 540], [436, 742], [440, 938], [366, 156], [402, 156], [346, 170], [422, 170]],
   "pixels_sha256": "ea2a6577dba0da68189bc5c3a0870072cf42442441841df0d2dab92944dfc4f4"
  },
  "walking": {
   "file": "cls1_walking_768x1024.png",
   "keypoints": [[406, 172], [390, 262], [352, 268], [338, 396], [326, 520], [428, 264], [436, 392], [452, 516], [362, 540], [344, 724], [300, 896], [414, 540], [446, 722], [488, 916], [396, 158], [420, 158], [374, 170], [436, 170]],
   "pixels_sha256": "76aa7787e4b6f488eb3602428a93034284b39c3b634f8f4fc97122dddacbe32f"
  },
  "seated": {
   "file": "cls1_seated_768x1024.png",
   "keypoints": [[384, 236], [384, 326], [314, 334], [296, 470], [350, 560], [454, 334], [472, 470], [418, 560], [340, 620], [296, 704], [336, 904], [428, 620], [472, 704], [432, 904], [366, 220], [402, 220], [346, 234], [422, 234]],
   "pixels_sha256": "b4b2571a9ac1f03ad72181886816286041ea64b49a08815573753df2c91da794"
  },
  "waving": {
   "file": "cls1_waving_768x1024.png",
   "keypoints": [[384, 176], [384, 266], [312, 272], [262, 176], [288, 72], [456, 272], [478, 404], [486, 532], [338, 544], [330, 744], [322, 940], [430, 544], [438, 744], [446, 940], [366, 160], [402, 160], [346, 174], [422, 174]],
   "pixels_sha256": "93624b0742091693508f5135f01541f72df2e3f99cd5848b6cc4abb27382937b"
  }
 },
 "sitting": {
  "items_per_sitting": 60,
  "questions": ["same_person", "pose_setting", "keep"]
 },
 "pass_rule": {
  "same_person_yes_min": 8,
  "net_over_control_min": 4,
  "pose_setting_ok_min": 10,
  "keep_yes_min": 6,
  "control": "A0",
  "pick": "the candidate with the most same-person Yes; ties go to tie_break_order",
  "tie_break_order": ["A4", "A1", "A3", "A2"],
  "inconclusive": "a method that is not a candidate but misses exactly one line, by exactly one answer, is inconclusive; so is an incomplete sitting",
  "none": "no candidate: the library runs on curate alone and the question reopens with a LoRA"
 }
}
```
<!-- cls1-plan:end -->

**What the plan fixes.** Three characters (the owner's own clothed, single-person SFW pictures, found by SHA-256, copied byte for
byte into a private workspace as `identity_references/<character>/reference.png`) x four pose-and-setting cases x five arms = **60
jobs**, one seed per case shared by A0 to A3. The recipe is the owner's usual one (768x1024, 40 steps, cfg 7.5, Euler a /
Exponential, clip skip 2) with ADetailer's face pass on in every SDXL arm. The pass rule's thresholds are in the block, so the
owner may edit them at approval (which changes the digest).

**GPU time (estimate from the per-arm constants in `plan.py`, not measured):** 44 to 69 minutes (about 1 h; 1.5 h for the plan
as a whole, as section 0 says), including five runtime starts of 3 to 5 minutes. Peaks are recorded, never a stop.

| Step | Command | What it does |
|---|---|---|
| Print the plan and compile it | `python -m tools.qualification.char_lib_cls1 --dry-run [--plan-digest D] [--arms A1,A3] [--check-files]` | finds the three pictures by SHA-256 (the owner's label file `%USERPROFILE%\qual\source_labels\source_labels.json`, or `--label-file` / `--source-dir`), draws the four pose maps, compiles every job offline through `PromptPackNormalizedJobBuilder` (or `ReprocessJobBuilder` for Klein) and checks each against the plan, then prints the digests, the estimate and per-arm summaries. `--check-files` also verifies the pinned identity files in place on disk. No GPU, no Forge, no queue |
| Run | `--run --plan-digest D [--intent-digest I] [--arms ...] [--workdir DIR]`, or `run_screen.ps1 -PlanDigest D` | refuses any digest but the plan's, refuses while StableNew is running (port 47631) or anything listens on the managed Forge's endpoint, compiles all arms first, then runs the arms one after another (consecutive arms with the same backend kind and model share one managed-Forge start, see below) through `JobService.submit_njrs`, a private SQLite queue and `PipelineRunner.run_njr`. An arm is submitted once (`submitted.json` is written first); a runtime that will not start or a lost device stops the later arms |
| Build the sitting | `--build-sittings [--per-sitting N] [--register [--rating-folder F]]` | one blind sitting of 60 items (a task holds at most 60) in review-gateway format; pictures are re-saved from pixels, items are in digest order, and the key (arm, case) stays on the PC outside the served folder |
| Verdict | `--verdict` | reads the answered sittings and applies the pass rule of section 3.7 |

The run command, from the StableNew checkout, with StableNew closed (the script never closes, kills or restarts anything;
`-RestartAppFrom <checkout>` starts that checkout's launcher again afterwards):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools\qualification\char_lib_cls1\run_screen.ps1 -PlanDigest c26312d17acea4b0fce65ea1a603389dbc783660590bba74f20a2e9250645ccc
```

**Forge reuse (CLS1-FORGE-REUSE).** Consecutive arms with the same backend kind and model run on one managed Forge: it starts
before the first arm of the group and stops after the last, or earlier on an error, a lost device or a picture that did not
complete (the next arm then gets a fresh one). A Klein arm or another model gets its own start. Each arm keeps its own stack,
queue database, folder, telemetry and peaks, and waits for Forge to list the checkpoint. `results.json` records `forge`:
`started` or `reused`; on a reused Forge the VRAM baseline may carry over from the arm before. `--retry-missing` does the same.

`--dry-run` also prints a path-free **compiled intent digest** (the compiled jobs, without any file paths); `--run` records it and
`--intent-digest` gates on it when the owner wants the approval to cover the compiled result as well as the plan.

**Exit codes:** 0 ok, 1 refused, 2 stopped (device loss or a runtime that did not start), 3 guard (app or Forge up), 4 a job does
not compile to the plan, 5 finished with pictures not completed.

**Verdict rule as implemented.** A candidate has `y >= 8`, `y - y(A0) >= 4`, pose and setting Yes or Partly in `>= 10` and keep Yes
in `>= 6`. The pick is the candidate with the most `y`; ties go in the order A4, A1, A3, A2 (Apache-2.0 and safetensors first, then
fewest units). A method that misses exactly one line by exactly one answer is **inconclusive**, as is a sitting with unanswered
items. No candidate and nothing near means the library runs on `curate` alone.

**Findings from building it (for the owner at approval).**

- **A4 (Klein) is not seed-paired.** Review's Klein edit does not carry a seed, so A4 differs from A0 to A3 in the seed as well as
  the method. The arm is kept; the finding must say so.
- **The four pose maps are drawn, not the owner's.** The owner's pose library has one usable map, so the plan draws four
  skeletons (standing, walking, seated, waving) in OpenPose colours with PIL and pins each by its decoded-pixel hash. Their
  geometry passes the existing library advisories at 768x1024. They live in the private workspace, not the owner's library.
- **Nothing touches the owner's library or settings.** The screen uses a private `ConfigManager` with global prompt policy frozen
  off, a private identity and pose root and a private queue, so it does not depend on the owner's Settings or Global prompts.
- **Pictures:** each reference must be 768x1024 (the Klein profile admits only its own sizes), so the plan names the owner's
  768x1024 originals; swapping one changes the digest.
- **The recipe is high for InstantID.** 40 steps and cfg 7.5 is the owner's usual recipe, applied to every arm for a fair
  comparison; InstantID usually wants a lower cfg, which may cost A3 and is part of what the screen measures. The screen's A3
  pictures came out over-saturated and some framed as close-ups; a small GPU check of CFG, adapter weight and keypoints guidance
  is planned in [ID-COLOUR_instantid_colour_check.md](ID-COLOUR_instantid_colour_check.md) (the screen's plan is unchanged).
- **Klein's licence is not stated here;** the tie-break order is in the plan's rule only, and the owner decides it at approval.

## 4. The workflow

### 4.1 The Character record (CL-1)

One immutable-revision record, in the same store layout as clip recipes (`profiles/<kind>/<id>/rNNNN.json`, one write path,
expected-revision checks; a new kind `character`; whether `src/generation_profiles/store.py` needs a contract change for a new
kind is for CL-1 to confirm).

| Field | Meaning |
|---|---|
| `id`, `name`, `content` (`sfw` or `adult`, OD-L9) | identity and visibility |
| `description` | the fixed text (positive); `negative` the fixed negative |
| `model` + `recipe` | the checkpoint and the saved image settings (a generation profile or pack preset); the family is checked at compile |
| `seed` | optional fixed seed (the owner's idea); recorded, never relied on |
| `identity` | an ordered list of methods (section 3.1) with their settings: `reference_image` {method, strength, start/end}, `lora` {actor name, weight}, `curate` |
| `references` | the approved reference pictures: copied into the Character's own folder, content-addressed (`<sha16>.png`) with their SHA-256, source job id and a note; 1 to 3 (OD-L10). These are the only bytes the Character owns |
| `clip_recipe` | the clip recipe id for the library's short clips (CL-4) |
| `notes` | free text |

The reference list is frozen into each job the way the OpenPose snapshot is (hash, not bytes, in the NJR). A reference that
changes on disk refuses at dispatch.

### 4.2 Library generation (CL-2)

An operation **Make a set** on the Character produces an **ordinary PromptPack** (saved in the PromptPacks folder) and
queues nothing until the owner confirms:

- **Rows = poses**, each with its pose map (`controlnet_openpose` or the `controlnet_units` pair) and a pose phrase. The
  poses come from the OpenPose library (`models/OpenPose`) or maps created from the owner's pictures. A row per pose because
  conditioning is per row.
- **Matrix = setting x expression x outfit** (`[[setting]]`, `[[expression]]`, `[[outfit]]`), with a limit and mode as today.
- The Character contributes the description, negative, checkpoint and recipe, the actor LoRA if any, the identity unit with
  the frozen references, and the seed (OD-L14).
- The count is shown first: poses x matrix size x variants per cell. Default policy proposed: the first variant of each cell
  uses the Character seed, plus **two further random variants** (generate-many), because curation needs choice.
- Every job's provenance carries `character: {id, revision, identity methods, pose id, matrix values}` (additive, no prompt
  text beyond what the NJR already holds). **Stop condition:** if the new key changes an NJR identity hash that replay
  compares, the Character id is carried in an existing provenance block instead (the rule LEARN-PAIR P1b already uses).

Compile and queue are the existing ones: Intent (the pack) -> `PromptPackNormalizedJobBuilder` -> NJR -> `JobService.submit_njrs`
-> Queue -> `PipelineRunner.run_njr`. No second queue, runner, compiler or history. Preview shows the compiled jobs, the
refusals and the estimate (the 14.3 s median is the planning figure; unmeasured identity overhead is said so).

### 4.3 Phone curation (CL-3b)

- **Verdict.** Two additive image reasons in the PC's lists: Keep reason **On-model** and Delete reason **Off-model**, plus
  the existing reasons (face, hands, anatomy). The owner's `review_lists.json` overlay already allows custom entries
  (`REVIEW_GATEWAY.md` section 17). A lane "Character library" may be added the same way (custom lane, or reuse **Gallery**
  with an album named for the Character).
- **Tags come from the job, not from the owner.** Pose, angle, setting, outfit and expression are known at generation (the
  row and Matrix values), so the phone asks for one tap, not four. Angle (front, three-quarter, side, back) is read from the
  pose map's id where the library names it, else left blank.
- **Order.** The Character's unreviewed pictures arrive as a Rate-lane sitting (`rate_sitting` already exists), grouped by
  pose so near-duplicates compare.
- **Blind and observational stay apart** (CR-5's rule): library verdicts are observational (the owner sees the model);
  screen results are blind; they are never merged.

### 4.4 Short clips per pose (CL-4)

- **Default:** "Make clips for the approved poses": every on-model picture of a Character (or of chosen poses) goes through
  the existing multi-picture Make clips batch with the Character's `clip_recipe` (an ordinary recipe id; 25 desktop and 50
  phone per batch). Each clip's `clip_pair_link` ties it to its library picture (LEARN-PAIR P1b), so "this picture's clip"
  needs no new record. The phone's CR-2 **Same person** rating judges the clip.
- **Optional pose-driven clip (experimental):** a library picture as the reference and a driver from the Motion Library
  through Wan Animate-2 (best overall in the FUN-POSE blind pilot) or Fun Control Pose; both are experimental, per-job opt-in
  workflows today and stay so. Driver geometry must match the subject (`motion_alignment_compatibility.py`).
- A clip is **context for scenes**, never a replacement for the picture's verdict.

### 4.5 Use in scenes (CL-5)

1. **Shot start:** a Storyboard shot or a multi-shot sequence takes a library picture as its authored (`provided`) anchor
   (path and SHA-256; it must equal the sequence's frame size; a mismatch refuses, as today). A picker over the Character's
   on-model pictures replaces browsing.
2. **Continuity and helper images:** a library picture of the same Character is offered where a scene needs a still of the
   person from another angle (as a start frame for a new take, not as a hidden conditioning input).
3. **Identity reference for continuation:** only if CONT-3 passes (its B arm: the original picture as SVI's frozen
   reference). CONT-3 section 3.2 sizes that product change at about 330 to 400 lines of source and 250 of tests, with an open
   question about a per-take engine. CHAR-LIB supplies the picture (a library reference) and takes nothing else from CONT-3.
   If CONT-3 does not pass, scenes keep using shot-start anchors only.

### 4.6 Where the library lives

| Thing | Store | New? |
|---|---|---|
| Character record | `profiles/character/<id>/rNNNN.json` under the generation-profile store | one new kind |
| Reference pictures | `characters/<id>/refs/<sha16>.png` beside it (copied, content-addressed) | owned bytes, three at most |
| Library pictures and clips | the output library and job history as they are; membership from the job's frozen `character` provenance | **none** |
| Verdicts | the existing review decision rows with the new reasons | rows only |
| Tags | read from the job's frozen recipe on demand | derived |
| Generated pack | the PromptPacks folder | ordinary file |
| Pair links | LEARN-PAIR's `clip_pair_link` rows | existing |

If a picture is moved or deleted the library says so (as LEARN-PAIR's unjoined reasons do) rather than keeping a second copy.
A small `character_library_link` evidence row (the `clip_pair_link` pattern) is the fallback only if a measured share of
pictures cannot be joined; decided after CL-3a shows the join rate.

## 5. Identity for Klein, Qwen and the rest, as later options

A Klein reference mode in the Character (method `klein_reference`) is a screen arm now; if A4 wins, a PromptPack path for
Klein reference edits (today only Review-initiated) is a further package, not part of this design. Qwen-Image 2.1
multi-reference is noted in section 3.5 and not planned.

## 6. Z-Image pose control through ComfyUI (CL-Z; owner decision 2026-12-05: "Yes, add")

**What exists.** The pinned ComfyUI `v0.38.0` has `ModelPatchLoader` and `ZImageFunControlnet` ("Applies a Z-Image or Qwen Image
2.1 Fun ControlNet loaded with Load Model Patch"); the loader recognises the alibaba-pai Z-Image ControlNet format
(`control_all_x_embedder.2-1.weight`, with branches for different layer counts), and there is a `model_patches` models folder
(`comfy_extras/nodes_model_patch.py`; `source/models/model_patches` exists and is empty). The weight is
`alibaba-pai/Z-Image-Turbo-Fun-Controlnet-Union`, 3.1 GB, Apache-2.0 on its card (read 2026-12-05, not gated); the base
Z-Image-Turbo card is also Apache-2.0. The card lists Canny, HED, Depth, Pose and MLSD and a recommended
`control_context_scale` of 0.65 to 0.80 (the 2.1 card 0.65 to 1.00). A 2.1 family exists (6.71 GB, and lite 2.02 GB). The
Comfy-Org repository's `split_files/model_patches` path returned 404 and the cards describe VideoX-Fun, not ComfyUI, usage,
so the exact file and hash StableNew would pin must be read from the source repository at CL-Z (nothing here is verified by
bytes).

**What does not exist.** The Comfy image backend runs only SDXL and Qwen-Image txt2img (`STATUS.md`); there is no Comfy
Z-Image profile or graph; Forge's Z-Image profiles refuse ControlNet; the unit contract has no Comfy path; `extra_model_paths.yaml`
has no `model_patches` entry. Z-Image Turbo's own weights are installed for Forge (`zImageTurbo_turbo.safetensors`,
the FP8 file, `qwen3_4b` encoder, `flux1AE` VAE).

**The phase.** CL-Z adds, on the existing path only: (1) a Comfy Z-Image profile (immutable, with the pinned weights and its
own graph version) and a graph `UNETLoader -> ... -> ModelPatchLoader -> ZImageFunControlnet -> sampler`; (2) a **pose unit
admitted for Comfy** (a frozen, hash-verified pre-rendered pose map, the same OpenPose library, strength = the card's
scale), reusing the conditioning snapshot code; (3) readiness for the weight and the `model_patches` path (pre-staged, never
downloaded); (4) one qualification run. It does **not** add identity: the Character's identity method on Z-Image is
`lora` or `curate` until a reference path exists. Honest expectation: it gives Z-Image the pose control SDXL has, so a
Z-Image Character's library can follow the same pose list. Unverified: that the SDXL OpenPose renders (stick figures on
black) are what this ControlNet wants; the qualification run tests it. Estimate 900 + 700 lines; qualification about 30
minutes of GPU (12 pictures, pose arm against no-pose arm, one blind sitting). It follows CL-1 and is independent of CL-S1.
The relationship to LIM-ZUP and ZIMAGE-LORA is none; the LoRA cap (two pinned LoRAs) applies to a Z-Image character LoRA.

## 7. Privacy, SFW and visibility

- The owner's libraries include adult content. The Character has a `content` field (OD-L9). In **SFW mode** every desktop
  view of the library goes through `content_visibility_resolver` (prompt-bearing text redacted, thumbnails withheld). Closed
  labels (pose id, counts, method) are safe in both modes.
- **The screen uses SFW pictures only**, opened by the operator before approval (the CONT-3 rule). Result pictures are
  re-saved from pixels for the sitting so no generation metadata reaches the phone.
- No prompt text is copied into any new record other than the Character's own `description` and `negative`, which the
  owner authored for this purpose. The Character record is not synced to the gateway; a phone sees pictures and tags only.
- Reference pictures are copied into the Character's folder: never uploaded, never sent to a service. The insightface
  models and IP-Adapter encoders run locally on this PC.

## 8. Explicitly out of scope

- Any code, download, GPU run or edit of another document by this package (design only).
- A second queue, runner, compiler, history or picture store; a library that copies pictures.
- Training a LoRA (Character Training stays on hold; CL-6 only exports a set once a trainer is chosen).
- Automatic identity scoring that decides anything; an advisory similarity score is a later option and never overrides the owner.
- Qwen-Image 2.1 multi-reference, Omni and other families as phases; Klein 9B.
- Face swapping or any tool that places a real person's face on generated bodies; references are the owner's own approved pictures.
- Cloud processing, sharing or export of a Character or its library.

## 9. Risks and weak points (self-critique)

| Risk | Mitigation |
|---|---|
| The recommendation is a paper pick: no identity unit has run in StableNew | The screen decides; the pick is labelled preliminary; the control arm shows what the seed holds |
| CL-0 is real product code (new modality, readiness, wire step, unit cap) before any evidence | Experimental flag, one method first (Plus Face), the screen runs on the same path; stop after CL-S1 if no method beats A0 |
| Forge's extension downloads missing files at first use | Pre-dispatch refusal of any missing file; the owner pre-stages the exact names (OD-L5); verify by a dry run with the network blocked |
| Pickle `.bin` weights (FaceID, InstantID) and research-only wording | **Decided 2026-12-06:** the owner accepted the wording for personal local use (OD-L6) and chose conversion (OD-L7): only hash-pinned safetensors conversions are admitted, the upstream `.bin` hash and the converted hash both recorded; no pickle is loaded at runtime. Residual: a conversion is only as faithful as the converter, which the GPU screen exercises |
| InstantID fights the pose map and needs a third unit | Run as designed in the screen; if it wins on likeness and loses on pose it is a close-up tool, not the library's method |
| 12 GB VRAM with a 2.5 GB ControlNet plus an adapter and encoders | Peaks recorded in the screen; a failed job is recorded and the run continues; device loss halts |
| A library of near-duplicates with weak variety | Generate-many (two variants per cell), grouped by pose on the phone; the Matrix limit caps the count |
| The owner's pose files have geometry problems | Libraries use maps passing the CN-UX warnings or maps created from SFW pictures |
| Seed expectations: the owner's idea may be assumed to hold identity | Section 3.1 says it does not; A0 measures it; the field stays |
| Z-Image's ControlNet format or weight identity is not byte-verified | CL-Z's first task reads the source repository's file and hash; the card's recommended scale is a start, not a tested value |
| 12 PRs for an uncertain payoff | Stage gates: CL-S1 can stop everything after it; CL-1, CL-2 and CL-3 work with `curate` alone and no new conditioning |
| The `character` provenance changes a replay hash | A stop condition and a golden test (section 4.2) |
| One model wrote this | Section 10 is the review point; thresholds in the pass rule are proposals, not measurements |

## 10. Owner decisions

**Decided 2026-12-06 (the Decision table below; the original questions and recommendations follow it unchanged).** The
owner's words, verbatim: "L3: PhotoMomentum after adetailer stage. L4. Approved. L5. Approved. L6, L7 convert to safer
format. L10. Agreed. L13. Agreed." The orchestrator told the owner earlier that L1, L2, L8, L9, L11, L12 and L14 follow
the recommendations unless the owner objects; no objection was received, so they stand as recommended (L8 was already
"Yes, add" on 2026-12-05). Interpretation recorded here so the build does not guess:

| ID | Decision | How it is read |
|---|---|---|
| OD-L1 | Recommendation stands (no objection) | `character` record kind, immutable revisions |
| OD-L2 | Recommendation stands (no objection) | ordered identity-method list; the seed is never a method |
| OD-L3 | "PhotoMomentum after adetailer stage" | `photoMomentumSDXLNSFW_v20` is the screen checkpoint and the default checkpoint, **with the ADetailer (face-fix) stage on after generation**. The checkpoint is NSFW-capable, so the screen's sources and prompts stay SFW (OD-L9; section 3.7) |
| OD-L4 | "Approved" | the plan of section 3.7 is approved in principle; each GPU run still needs its own go naming the plan |
| OD-L5 | "Approved" | all screen downloads approved: Plus Face + CLIP-H; FaceID Plus v2 + `buffalo_l`; InstantID + its ControlNet + `antelopev2`. Exact names, revisions and hashes go in the catalog at CL-0 |
| OD-L6 | accepted (the owner chose to convert, not decline) | FaceID and the insightface models are accepted under their research-only wording for **personal, local, non-commercial use only**; recorded as such in the catalog |
| OD-L7 | "convert to safer format" | `.bin` pickles are **never loaded at runtime**. A pickle is admitted only as a hash-pinned safetensors conversion, with the upstream `.bin` hash and the converted file's hash both recorded (section 3.3) |
| OD-L8 | Yes, add (2026-12-05) | CL-Z stands |
| OD-L9 | Recommendation stands (no objection) | `content: sfw or adult`; SFW-only screen sources; redacted views in SFW mode |
| OD-L10 | "Agreed" | 1 required reference picture, up to 3; the screen uses 1 |
| OD-L11 | Recommendation stands (no objection) | the CL-0 product slice carries the screen harness (no raw Forge API harness) |
| OD-L12 | Recommendation stands (no objection) | clip recipe at standard length from on-model pictures; pose-driven clips experimental |
| OD-L13 | "Agreed" | only pictures marked On-model reach scenes |
| OD-L14 | Recommendation stands (no objection) | first variant of each cell on the Character's seed, plus two random |

Original questions and recommendations:

| ID | Question | Recommendation |
|---|---|---|
| **OD-L1** | Is the Character a new record kind (`character`) beside clip recipes, with immutable revisions? | **Yes.** A PromptPack field cannot hold references, identity methods and a clip recipe |
| **OD-L2** | Is identity method a first-class, ordered list on the Character (`reference_image`, `lora`, `curate`, `klein_reference`, `none`)? | **Yes**; the seed is a separate field and never counts as a method |
| **OD-L3** | Which SDXL checkpoint for the screen and as the default? | One checkpoint from the owner's SFW-capable list; the managed runtime's accepted `cyberrealisticXL_v90-16fp`, or the checkpoint most used with OpenPose (`photoMomentumSDXLNSFW_v20`: 48 of the 63 jobs). Owner picks |
| **OD-L4** | Approve the screen plan of section 3.7 (5 arms, 12 cases, 60 pictures, about 1 h, plan 1.5 h of GPU, one blind phone sitting, the pass rule) after CL-0 and CL-S1 are built? | **Yes, each run needs its own go.** The rule may be edited at approval |
| **OD-L5** | Downloads: may the owner (or a later session, with approval) pre-stage the files for the screen? Plus Face 848 MB + CLIP-H 2.53 GB; FaceID Plus v2 1.49 GB + `buffalo_l`; InstantID 1.69 + 2.5 GB + 428 MB `antelopev2` | **Plus Face first (about 3.4 GB)**; the others only with OD-L6 and OD-L7 yes. Nothing downloads without approval; exact names and hashes recorded in the catalog at CL-0 |
| **OD-L6** | Are FaceID and the insightface models acceptable under their research-only wording for personal, local, non-commercial use? | **Owner's call.** If no, A2 and A3 are dropped and the screen has three arms |
| **OD-L7** | May `.bin` pickle adapters be loaded, or only after a verified safetensors conversion? | **Only after a hash-pinned conversion**, or not at all; Plus Face avoids the question |
| **OD-L8** | Add Z-Image pose control through ComfyUI as phase CL-Z (new Comfy Z-Image profile and graph, a pose unit, the 3.1 GB Fun ControlNet Union weight) | **Yes (decided 2026-12-05).** Start CL-Z after CL-1; weight choice: the original 3.1 GB (the pinned loader has explicit code for its format) with the 2.0 GB lite 2.1 as a later size check; Apache-2.0 per the card; download needs its own approval |
| **OD-L9** | SFW handling: `content: sfw or adult` on a Character, SFW-only screen sources, library views redacted in SFW mode, adult libraries never on a shared screen? | **Yes** |
| **OD-L10** | How many reference pictures per Character? | **1 required, up to 3.** The screen uses 1; a second screen (1 against 3) only if the first method works |
| **OD-L11** | Screen harness: a thin product slice (CL-0, rec.) or a raw Forge API harness? Sittings of at most 11 items as in `zimage_img2img`, or one 60-item sitting? | **CL-0 slice**; sitting size is the owner's preference (the format's limit is a harness setting, not a rule of the gateway as far as read) |
| **OD-L12** | Short clips per pose: the default is the Character's clip recipe at the standard length from the on-model pictures; pose-driven clips stay experimental | **Yes** |
| **OD-L13** | A picture reaches scenes only after the owner marks it On-model | **Yes**; unreviewed library pictures are never offered |
| **OD-L14** | Seed policy for a set: first variant of each cell on the Character's seed, plus two random variants | **Yes**; one setting on the Make a set sheet |

## 11. Proposed edits to other documents (not made here)

- `STATUS.md`: one line under the image or video backlog linking this document (the orchestrator adds it; not done here).
- `docs/Subsystems/Image/IMAGE_PIPELINE.md` section 3.1: the `identity` modality and its refusals (CL-0).
- `docs/Subsystems/PromptPacks/PROMPTPACKS_AND_PROMPTING.md`: the Make a set pack and the `character` provenance (CL-2).
- `docs/Subsystems/ReviewGateway/REVIEW_GATEWAY.md`: the next free section for CL-3b (the page is at section 49 or later);
  the On-model and Off-model reasons beside section 17.
- `docs/Subsystems/Video/STORYBOARDS.md`: the library picker (CL-5).
- `docs/Subsystems/Training/Character_Embedding_Workflow_v2.6.md`: a pointer that CL-6 exports a set (only after the trainer decision).
- `docs/CODEX_MAP.md` and `docs/CODE_MAP.md`: one row per new module.

## 12. Execution class, models, validation and authorization

- **Execution class:** CL-0 is **Architectural-adjacent** (it extends the conditioning contract and the Forge wire step):
  Standard with these owner decisions recorded first (OD-L5 to OD-L7, OD-L11), and a stop if it needs a second compiler or a
  request outside `ControlNet.args`. CL-1 to CL-5 Standard. CL-Z Architectural-adjacent (a Comfy image profile and a conditioning
  admission): Standard with OD-L8 recorded; if it needs a queue or lifecycle change it stops. This document: design.
- **Model recommendation:** CL-0 and CL-Z: Sonnet 5.5 High; CL-S1: Sonnet 5.5 High (harness on the existing runner);
  CL-1 to CL-5: Sonnet 5.5 High, Medium for the pure-record and view packages; this document: Sonnet 5.5 High (design, existing
  architecture).
- **Controller Surface Assessment:** each new service attaches at the composition root in its own module; no ratchet ceiling in
  `tools/ci/controller_surface_baseline.json` may rise.
- **Validation:** per package, focused tests then `python tools/ci/run_pr_gate.py`; hermetic only (temp store, fake gateway,
  fake Forge responses, headless browser for the phone page); no GPU, WebUI, model or network. Physical results come only from
  the owner-approved runs.
- **Stop conditions:** (a) the `character` provenance changes a replay hash; (b) CL-0 needs a raw request outside the
  ControlNet script; (c) a missing identity file would be fetched by the extension instead of refused; (d) the library needs a
  second picture store or history; (e) CL-S1 finds no method beating the control arm (stop after it); (f) any new record would
  carry prompt text other than the Character's own description.
- **Authorization:** this document authorizes no implementation. Each package needs its owner answers, and any GPU run needs
  the owner's explicit go-ahead naming the plan (CL-S1 section 3.7; CL-Z's run; CL-2's small real run; CL-4's clips). Downloads need
  their own approval (OD-L5, OD-L8).

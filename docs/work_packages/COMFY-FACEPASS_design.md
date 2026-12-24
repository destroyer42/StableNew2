# COMFY-FACEPASS: how ComfyUI repairs faces and hands on SDXL pictures

Status: open

Design against main `58c22c4b5` (2026-12-21) for the build row COMFY-FACEPASS-BUILD. It changes no code, no default and
no engine choice. SDXL here includes Pony and Illustrious.

**V** means read in code, or in an installed file on the PC, at the place cited. **I** means inferred, not verified.
Nothing was run or converted. Paths are relative to the repository. `[forge]` is the managed Forge install
(`%LOCALAPPDATA%/StableNew/Forge/neo-d70373eb`), `[ext]` its `data/extensions/adetailer-neo` at the pinned revision,
`[comfy]` the managed ComfyUI 0.48.2 install.

## 1. The decision

1. **The app does everything except the redraw.** It finds the faces, builds the masks, cuts the crop and pastes the
   result back. ComfyUI only receives a crop and a mask, and redraws the crop.
2. **ComfyUI needs no new node.** The redraw is a masked img2img from nodes in ComfyUI's own `nodes.py`. The existing
   face nodes stay for clips: they follow one face through frames, cut a square and cover no hands
   (`stablenew_face_detail.py:40-60,97-108`). V. If the redraw later needs something the stock nodes lack, it becomes a
   file of our own in `comfy_nodes/stablenew/`, never an outside node pack.
3. **Detection uses the same two detector files as Forge**, converted once to ONNX and run on the CPU by the
   onnxruntime the app already has. Nothing is installed.
4. **The pass follows the contract that exists.** Forge already runs new jobs in the `localized_only` mode: only the
   masks are redrawn, the masks come back as evidence, and the app itself composites and proves that every other pixel
   is unchanged (`adetailer_localized.py:1-24,200-330`). V. ComfyUI returns the same evidence, schema
   `stablenew.adetailer-localized.v1`, so `verify_and_composite` and all records stay as they are.

Why not one graph that does it all: the hand pass must look for hands on the picture the face pass produced
(`[ext]/scripts/adetailer.py:687-771`), the number of masks is unknown until detection has run, and ComfyUI's
environment has no onnxruntime, OpenCV or ultralytics (section 2). In the app the same arithmetic runs in plain CPU tests.

## 2. Detection

| Fact | State |
| --- | --- |
| Both files are plain YOLOv8n box detectors: one class (`face` / `hand`), trained at 640, no mask output. Read from the files' own metadata without loading them | V |
| They are pickles that need ultralytics classes, so neither the app nor ComfyUI can open them as they are | V |
| App environment: onnxruntime 1.31.0 (`requirements.txt:6`), OpenCV 5.0.0.93, NumPy, torch 2.14.0; no `onnx`, no ultralytics | V |
| ComfyUI environment: torch, torchvision, SciPy, safetensors; none of onnxruntime, OpenCV, ultralytics | V |
| Forge's environment holds ultralytics 8.3.253 **and** `onnx` 1.23.1, all its ONNX export asks for without graph simplification (`exporter.py:668`); it uses torch's older exporter (`utils/export/engine.py:37`), so the absent `onnxscript` is not needed | V files, I that the export succeeds |
| The app already runs ONNX detectors on the CPU for pose (`src/conditioning/reference_map/worker.py:80-107`) | V |
| Converted files give the same boxes as Forge | **I**; build step 1 proves or refutes it |

**Conversion**, once, on the CPU, with Forge's Python: dynamic input size, opset 17, no simplification, no built-in
box suppression. Only accepted if the source matches the SHA-256 in `config/managed_forge_runtime.json:102-106`. The two
results get pinned SHA-256 values in a new contract file and live outside the repository. The app never converts by
itself. A missing or wrong file makes ComfyUI refuse the pass with that reason.

**Same behaviour as Forge's call** (`[ext]/lib_adetailer/detection/ultralytics.py`, V; library defaults I):

- Resize so the long side is 640, pad to the next multiple of 32 with grey 114 (not to a full 640 square: that shifts
  scores), RGB, 0 to 1. Forge's 1024 option is off in the live settings.
- Keep scores at or above the recipe's confidence; box suppression at overlap 0.7; at most 300; best score first.
- Map back to picture pixels. The mask is the **filled box**, not a face outline.

**If conversion fails:** write the YOLOv8n network in plain torch in the app and store its weights as safetensors,
again made with Forge's Python. Larger than PR 1, still no install. **Not chosen:** ComfyUI's core MediaPipe
face detector (other boxes, no hands), RT-DETR and SAM 3 (new model files, other boxes), Impact Pack (outside node).

**Licence:** both files state AGPL-3.0, and so does the extension. The repository is public, so neither the files nor
converted copies are committed, and the build writes its code from sections 2 and 3, not from the extension's source.

## 3. One pass, step by step

For each requested pass (face, then hands, on the face pass's result):

1. **Detect** on the current picture.
2. **Filter** by box area over picture area, then keep the `k` best by area or confidence, largest (or surest) first.
   0 keeps all. Forge's own extra sort is off.
3. **Mask** = filled box, grown by a square kernel of `ad_dilate_erode` pixels (4 adds about 2 on each side); negative
   shrinks; empty masks drop out. `Merge` joins all masks into one.
4. **Redraw size.** The live Forge has `ad_match_inpaint_bbox_size: "Strict"` (`[forge]/data/config.json:23`): the size
   is about one megapixel in the shape of the **detected box**, `w = sqrt(1024 * 1024 * aspect)`, `h = w / aspect`,
   each rounded to 64. So the usual `ad_inpaint_width` 1024 in recipes is not what runs. V. This setting is not in our
   contract today; without it ComfyUI would redraw at the picture's size and look different.
5. **Crop.** Blur the mask (Gaussian, sigma `ad_mask_blur`, half-width `int(2.5 * blur + 0.5)`), take its bounding box,
   add the padding, widen it to the redraw shape and shift it back inside the picture
   (`[forge]/source/modules/masking.py`, `expand_crop_region`). Resize crop and mask to the redraw size, Lanczos.
6. **Redraw** in ComfyUI (section 4), with seed `s + j` for mask `j`. Both passes start again at `s`.
7. **Paste** the result, resized to the crop box, through the blurred mask. Mask `j + 1` works on that picture; its box
   is not detected again.

After both passes `verify_and_composite` runs on the original picture. No mask in either pass means nothing is sent to
ComfyUI and the input is the result, as on Forge (`executor.py:2240-2275`).

### Settings

The argument dictionaries stay the ones built at `executor.py:1865-1984`; `schema_issues` still guards them. The counts
are from the owner's stored recipe files, about 38 of which hold pass settings.

| Setting (face / hands alike) | On ComfyUI |
| --- | --- |
| `ad_model` | `face_yolov8n.pt`, `hand_yolov8n.pt`. Others refused: `mediapipe_face_full` and `hand_yolov8s.pt`, 2 files each |
| `ad_tab_enable`, `ad_confidence` | as is |
| `ad_mask_filter_method`, `ad_mask_k`, `ad_mask_min_ratio`, `ad_mask_max_ratio` | step 2 |
| `ad_dilate_erode`, `ad_mask_merge_invert` | step 3; `Merge and Invert` is refused as today (`adetailer_localized.py:88`) |
| `ad_mask_blur`, `ad_inpaint_only_masked_padding` | step 5 |
| `ad_inpaint_only_masked` true | step 5. False (2 files) is refused: Forge then squeezes the whole picture into the box's shape |
| `ad_use_inpaint_width_height`, `ad_inpaint_width`, `ad_inpaint_height` | when on (2 files), that size replaces step 4; must be a multiple of 8 |
| `ad_steps`, `ad_cfg_scale`, `ad_denoising_strength` | section 4 |
| `ad_sampler`, `ad_scheduler` | `map_sampling` (`comfy_sdxl_mapping.py:71`); "Use same scheduler" takes the stage's; unmapped is refused |
| `ad_prompt`, `ad_negative_prompt` | per pass; blank takes the stage prompt; `[PROMPT]` is filled in; `[SEP]` and `[SKIP]` are refused |
| `ad_x_offset`, `ad_y_offset` | always 0 today; anything else refused |
| pass checkpoint (`resolve_adetailer_checkpoint`) | the job's checkpoint, or a named SDXL one; empty in every recipe |
| `max_detections`, `*_mask_feather` | no effect on Forge either (`adetailer_contract.py:80`); ignored, never shown as active |
| pass VAE, ControlNet, noise multiplier, restore face, model classes | not sent by our app; refused if present |

**Refused** means the whole job goes to Forge, decided before it starts, never a silent change. Only new
`localized_only` jobs run on ComfyUI; an old `legacy_whole_image` job stays on Forge (`adetailer_localized.py:58-69`).

## 4. The redraw graph

`sdxl_i2i@1.0.0`, beside `sdxl_t2i` in `comfy_image_graphs.py`: checkpoint, LoRA chain, CLIP skip and prompts as at
`:276-341`, then `LoadImage` -> `VAEEncode` -> `SetLatentNoiseMask` -> `KSamplerAdvanced` -> `VAEDecode` -> `SaveImage`.
Without the mask nodes it is plain img2img, so the img2img stage and the pass share it.

- **Steps.** Forge runs only the end of the full schedule: `t = int(min(denoise, 0.999) * steps)`, then `t + 1` steps
  from `steps - t - 1` (`[forge]/source/modules/sd_samplers_common.py:43-52`, `sd_samplers_kdiffusion.py:145-148`). V.
  `KSampler` with `denoise` runs all the steps on a stretched schedule, which is another picture. So use
  `KSamplerAdvanced` with `steps`, `start_at_step = steps - t - 1`, noise on, leftover noise off.
- **Mask.** Forge's latent mask is hard-edged (`mask_round`, `processing.py:1664,1867`). The app sends it already at
  latent size (redraw size / 8), only black and white, so ComfyUI's bilinear resize has nothing to change. The soft edge
  exists only in the paste.
- **Noise.** Forge draws it on the CPU from the seed (`shared_options.py:229`) and so does ComfyUI, so equal seeds
  should give near-equal results. I. Variation seeds use the COMFY-SDXL-SEED node once it is merged; until then a job
  with one goes to Forge.
- **CLIP skip and VAE.** The values of the job's txt2img stage; for an existing picture those of the new job. What Forge
  uses inside the pass is I: record it in the comparison run before trusting a difference.

One ComfyUI prompt per mask. The model stays loaded in between, so the cost is an upload and a VAE round trip. I.

## 5. The character LoRA

LORA-ID-08 is merged (#1099). The rule is in `src/pipeline/adetailer_character_lora.py`: default off; when on, the main
prompt's `<lora:name:weight>` tags are added to the **face** prompt with the same weight, and face denoise becomes 0.3
unless the job names one. It runs before the arguments are built (`executor.py:1828`), so ComfyUI gets a face prompt that
already holds the tags. V. The build therefore must:

- call the same function, never a second copy of the rule;
- read the tags of **each pass prompt** with `translate_prompt` (`comfy_sdxl_mapping.py:160`) and load exactly those for
  that pass. The hand pass gets none from this rule, as on Forge. With the option off and no tag, no LoRA is loaded;
- apply the shared SDXL LoRA fit check and the limit of 8 to the pass prompt too.

## 6. One job, and an existing picture

**New picture.** The job keeps its stages, txt2img then adetailer, run by `PipelineRunner` through
`PerImageStageHandler` (`run_stage_handlers.py:186-204,500`). No second queue or runner, and the first picture is saved
as today. Two changes make it one run:

- **One engine for the whole job**, chosen before it starts from all its stages. ComfyUI takes txt2img, img2img and
  adetailer in this build; a job with an upscale, hires or ControlNet part stays on Forge.
- **ComfyUI stays up between the stages.** Today the backend releases or briefly holds it after every stage
  (`comfy_image_backend.py:494-550`), and the hold only matches the same graph (`_warm_key`, `:552`). Build: hold it
  until the job's last ComfyUI stage whatever the keep-warm setting says, and key the hold on the SDXL leg, not the graph.
  Every error or cancel still releases it.

**Existing picture.** The normal reprocess job (`reprocess_builder.py`): input picture, adetailer stage only. It enters
at the same stage code, so nothing separate is built. The ComfyUI refusal of input images (`comfy_sdxl_profile.py`,
`validate_sdxl_comfy_njr`) is lifted for img2img and adetailer jobs only.

**Cancel** is checked before each detection and each mask. A cancelled or failed pass publishes nothing; the picture
from the stage before stays.

## 7. What is recorded

The existing `adetailer_localized` and `adetailer_effectiveness` records, unchanged in form, plus a `comfy_facepass` block:

- detector: source and converted SHA-256, onnxruntime version, network input size;
- per pass: every box with its score, kept or dropped and why. Forge cannot report this today
  (`adetailer_effectiveness.py`, `FORGE_DETECTION_REASON`), so detection moves from `unknown` to known;
- per mask: crop box, redraw size, seed, steps run and start step, sampler and scheduler used, prompt id, graph hash;
- per pass: LoRA files with hash and weight; whether the character rule was on;
- the runtime, memory floors and release evidence that txt2img already records;
- `companion_version: "comfy-facepass/<n>"`, which `verify_and_composite` requires.

No prompt text goes into this block; prompts stay in the fields that already hold them.

## 8. The build, in pull requests

Times are agent work with tests, not GPU time. Lines are rough and include tests. Each leaves main working and
nothing on by default. Suggested: Opus 5.6 medium for 3 and 5, Sonnet 5.6 medium for the rest.

| # | Pull request | Files | Lines | Done when |
| --- | --- | --- | --- | --- |
| 1 | **Detector.** Conversion tool, pinned contract, CPU detection | new `src/pipeline/face_pass_detector.py`, `config/face_pass_detectors.json`, `tools/runtime/convert_face_detectors.py` | 450 | tests with a fake session cover resize, padding, suppression and refusals; **the check below passes on the PC** |
| 2 | **Regions.** Steps 2 to 5 and 7 as pure functions | new `src/pipeline/face_pass_regions.py` | 450 | fixed examples worked out by hand: edge faces, merge, shrink, `k`, Strict sizes; pixels outside untouched |
| 3 | **SDXL img2img on ComfyUI** | `comfy_image_graphs.py`, `comfy_sdxl_profile.py`, `comfy_image_backend.py`, `image_admission.py` | 500 | graph pinned by hash; start step equals the Forge formula for a table of steps and denoise; fake-client run |
| 4 | **Split, no behaviour change.** Pass arguments out of `run_adetailer` | new `src/pipeline/adetailer_request.py`, `executor.py` | 350 | the Forge request is byte-equal before and after for all test configurations |
| 5 | **The pass.** Loop over masks, warm hold per job, admission, records, reprocess | new `src/image_backends/comfy_face_pass.py`, `comfy_image_backend.py`, `image_admission.py`, `model_policy.py` | 600 | fake-client runs for 0, 1 and 3 masks, both passes, cancel, failure, LoRA rule on and off, existing picture |
| 6 | **Comparison harness** (no product code) | new `tools/qualification/comfy_facepass/` | 350 | plan, run, collect, sitting and score commands; dry run |

**Order:** 1, 2 and 4 can run side by side. 3 comes after COMFY-SDXL-SEED (same files). 5 needs 1 to 4. 6 can start with
5. Engine choice (COMFY-CHOOSER) may list the pass as proven only after section 9.

**Detector check in PR 1** (CPU, no GPU, no app): at least 60 stored pictures, with small, several and no faces. The
reference is ultralytics in Forge's Python; the candidate is the app's code. Pass: the same number of kept boxes at the
recipes' confidences on at least 59 of 60, matched boxes overlap at least 0.95, scores within 0.02. If it fails, find
the cause (usually padding or resize) or take the torch route of section 2. Do not loosen the numbers.

## 9. Proof against Forge

Written before any result exists; not to be changed after the first picture is made.

**Inputs.** 24 stored SDXL pictures made without a pass, chosen by a script: 6 with one large face, 6 with one small face,
6 with two or more faces, 6 with hands in clear view; at least 6 across the groups use the character LoRA rule. Both
engines get the **same input file**, settings and seed, so only the pass differs.

**Runs.** Two blocks per engine in the order Forge, ComfyUI, ComfyUI, Forge, each after a discarded warm-up. 48 passes.
About 1 to 2 GPU hours. I. Then 4 whole jobs, picture plus pass, on ComfyUI only.

**Checks by machine, all required before the sitting:**

1. all 48 passes and 4 whole jobs complete, and ComfyUI starts once per whole job;
2. both engines kept the same number of masks on at least 23 of 24, each pair of masks overlapping at least 0.95;
3. no pixel outside the authorized region changed (already enforced);
4. the start step, redraw size and LoRA list recorded by ComfyUI match what the settings ask for;
5. time per pass and peak memory are reported per engine. They decide nothing.

**Changed after the first run, by the owner (2026-12-24),** when the count was equal on 21 of 24:

- in check 2, a hand that ComfyUI found with a score less than 0.05 above the detection line, and that Forge did not find,
  is left out of the count. The report lists it under `hands_left_out`. It applied to one picture.
- 22 of 24 is enough. On the other two pictures Forge kept two boxes on one hand and ComfyUI one.

The sitting and its pass rule are unchanged.

**Blind sitting.** 24 pairs, sides mixed, in the phone's To Rate section, question: which face or hand looks better, A, B
or same; plus a tick for "one of them is broken" (seam, wrong face, extra fingers).

**Pass rule:** count a "same" as half a win for each. ComfyUI passes if Forge has **at most 14 of 24** points and ComfyUI
has at most one more broken picture than Forge. With no "same" answers, an equal ComfyUI passes about 85% of the time and
one that loses three pairs in four passes about 5%. "Same" answers make a wrong verdict on an equal engine rarer.
On a fail: compare masks and start steps, fix, then a new sitting with new pictures; Forge keeps the pass meanwhile.

A pass qualifies this for SDXL only. It does not change the default engine; that is a separate owner decision.

## 10. Questions for the owner

| # | Question | Recommendation |
| --- | --- | --- |
| 1 | May a session convert the two detector files once, on this PC, with Forge's Python? It installs and downloads nothing and writes two files of roughly 12 MB (I) outside the repository | **Yes.** Without it the longer torch route is needed |
| 2 | Is it fine to keep using the AGPL-licensed detector files privately, never putting them in the public repository? | **Yes**, it is what Forge does now. Ask again if the app is ever given to others |
| 3 | Four settings go to Forge instead of being built: MediaPipe face, the larger hand detector, "whole picture" redraw, inverted masks | **Yes.** At most a handful of recipes use them |
| 4 | Keep Forge's hidden "Strict" redraw size in ComfyUI? | **Yes**, for a fair comparison. Whether another size is better is a later test |
| 5 | Should the character LoRA also be kept in the hand pass? | **No, not now.** Stay equal to Forge; hands carry little identity |

## 11. Not verified

Whether the export runs and matches; library defaults for overlap 0.7, the 300 limit and grey 114; how Forge fills a crop
that cannot reach the redraw shape at a picture edge, and its exact paste rounding; the CLIP skip inside Forge's pass; ComfyUI's
noise being equal to Forge's; time per mask; whether COMFY-SDXL-SEED changes the files of PR 3. The recipe
counts cover stored files, not past jobs: the job database was not opened.

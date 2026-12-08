# IMG-BAKEOFF: a fair cross-family image model comparison (design)

Status: open

Status: **APPROVED 2026-12-06** (owner: "Approve as recommended"; all of OD-B1 to OD-B9 as recommended, section 13).
Approval covers building IMG-BAKEOFF-H and RG-RANK. It authorizes no GPU run, download or install: each GPU chunk still needs
the owner's explicit go naming the plan digest.
Written on 2026-12-06 from the repository at `origin/main` `dcc731b2`. Read (not run): the code and documents named below,
`tools/acceptance/image_model_smoke.py` and its 2026-12-05/06 results, the model folders (file names and sizes only), the
job database `state/jobs.sqlite3` (opened read-only: prompt text and recipe settings only) and the phone rating code. The
20 selected prompts are private: they, their canonical specs and checklists are in `C:\Users\rob\qual\bakeoff\prompt_set.json`
and this document names them only by id, category, SFW or NSFW, and SHA-256. One model wrote it; section 11 is self-critique.

## 0. Summary

**The owner's request (2026-12-06, verbatim):** "Have we done an Ideogram vs flux vs zimage vs QWEN vs SdXL comparison? Is
there a way to get a fair solid assessment across the board to do a true comparison? Looking at quality, prompt adherence,
speed, variety, anatomy, visual appeal, and versatility score (the ability to incorporate other features/functions (like
poses, add-ons, embeddings, LoRAs, etc.), and other useful/informative categories?" Then: "two for each family/model type
would be safer (assuming there are two options per model family, I think Realismfromhades and photoMomentum can be the two
SDXL ones), for the 20 prompts 50% should be SFW and 50% NSFW prompts (select from currnt/past ones) ... Don't wait for the
riser ... Instead of best and worst, I think rank ordering would utilize better info ... with maybe a reject option (if it's
abjectly terrible)".

**Answer: no, not across these five families, and yes, a fair one is possible.**

- **Not done before.** The smoke (MODEL-AUDIT) used one teapot prompt and measured speed and VRAM only. Blind sittings so far
  compared settings inside one model; IMG-COMFY-381 compared Forge with ComfyUI on SDXL. The in-app Model Comparison
  (`src/learning/model_comparison.py`, `MODEL_PROFILES.md` 9.2) cannot do this: it needs exact or qualified policies, one shared
  geometry and PromptPack rows, and refuses the FLUX.1 family profile.
- **Design:** 9 checkpoints in 5 families, 20 prompts (10 SFW, 10 NSFW, each in a canonical spec translated per family),
  3 seeds: **540 images, about 10.4 h of GPU from measured smoke times, planned at 12.0 h** with a 15% allowance, in 12
  chunks of 0.8 to 1.2 h plus a 20-minute pre-flight. The owner **ranks all 9 images of a prompt at once, blind, on the phone**
  (reject and anatomy flags, one adherence tap per image), first for seed 1 only (20 screens in two sittings, about 40
  minutes); seeds 2 and 3 feed variety and the first-try rate, and ranking may be extended after seed 1 (section 6).
- **One new phone feature is needed:** the existing `ranking` sitting (at most 6 images, one rank answer) extended to 12
  images with per-image reject, anatomy and adherence answers (RG-RANK, section 7), a separate implementation package.
- **Scores:** a Plackett-Luce fit of the rankings with prompt-level bootstrap intervals, per category and per SFW/NSFW, plus
  separate columns for refusal rate, speed, variety, anatomy, adherence, long-prompt handling, first-try rate and a
  **versatility score** from a stated rubric and functional tests (sections 8 to 10). Quality is never collapsed into one number
  with speed and versatility; the owner weighs those.

## 1. What exists (checked at `dcc731b2`)

| Capability | Where | Use and limit here |
|---|---|---|
| Per-model smoke executor | `tools/acceptance/image_model_smoke.py` | The pattern to reuse: `build_cli_njr` -> `JobService.submit_njrs` -> `PipelineRunner.run_njr`, guards, per-job wall time, VRAM, RAM, PCIe width |
| Frozen-plan, in-session-approved harness | `tools/qualification/char_lib_cls1/` (plan digest, `--dry-run`, `--run --plan-digest`, retry, sittings) | The gate pattern (section 12) |
| Phone rating sittings | `src/video/video_eval_rating_task.py`, `tools/review_gateway_rating.py`, `services/review_gateway/.../rating/{task,controls}.js` | Kinds `pairs`, `scores`, `ranking`, `choice`; `ranking` exists but is too small (section 7) |
| Exact profiles and policies | `docs/Subsystems/Image/MODEL_PROFILES.md`, `src/image_backends/model_policy.py` | The recipe and feature facts for each family (sections 4 and 9) |
| Vision-model evaluation tier | `docs/work_packages/AI-VL-242_two_tier_evaluation.md` | Optional second opinion (section 8) |

## 2. Contestants: families, checkpoints, and what each can honestly represent

Catalog ids are the smoke labels. Times are the 2026-12-05/06 smoke (one image at the model's own default size and recipe,
model load included, RTX 4070 Ti 12 GB, PCIe x16 at the time); FLUX.1 has no measurement.

| Family | Proposed checkpoint (catalog id) | File, quantization | Backend and recipe | Smoke |
|---|---|---|---|---|
| SDXL | `realismFromHadesXL_2ndAnniversary` (`realismfromhadesxl-2ndanniversary`) | 6.94 GB, full-size SDXL | Forge; owner's own most-used recipe: Euler a, Exponential, CFG 6.0, 35 steps (749 of 1,989 jobs) | 15.9 s, 10,499 MiB (20 steps) |
| SDXL | `photoMomentumSDXLNSFW_v20` (`photomomentumsdxlnsfw-v20`) | 7.11 GB, full-size SDXL | Forge; DPM++ 2M, automatic, CFG 7.5, 35 steps (1,496 of 7,767 jobs) | 15.7 s, 8,079 MiB |
| FLUX | FLUX.2 Klein 4B FP8 (`flux-2-klein-4b-fp8`) | 4.07 GB, FP8 | Forge exact profile: Euler, Beta, 4 steps, CFG 1, 768x1024 or 1024x1024 | 28.0 s, 9,265 MiB |
| FLUX | FLUX.1 dev (`flux1-dev-Q4_K_S.gguf`) | 6.81 GB, GGUF 4-bit | Forge family profile: Euler, Simple, 20 steps, guidance 3.5 | never run; blocked by the picker at the smoke |
| Z-Image | `zImageTurboQuantized_fp8ScaledE4m3fnKJ` | 6.16 GB, FP8 scaled | Forge exact profile, locked: Euler, Beta, 9 steps, CFG 1, shift 9, no negative | 30.8 s (warm 8.9 s), 9,073 MiB |
| Z-Image | `zImageTurbo_turbo` | 12.31 GB, BF16 | the same lock | 49.4 s, 9,875 MiB |
| Qwen-Image | Qwen-Image 2.1 int8 (`qwen_image_2.1_int8_convrot`) | 7.26 GB, int8 | managed ComfyUI; 25 steps, CFG 1 | 58.2 s, 11,213 MiB |
| Qwen-Image | Qwen-Image 20B FP8 (`qwenImage_qwenImageFp8E4m3fn`) | 20.43 GB, FP8 | ComfyUI; Euler, Simple, 20 steps, CFG 4 with negative | 131.2 s at 1328x1328, 11,188 MiB |
| Ideogram | `ideogram-4-nf4-diffusers@1874bc70` | NF4 | Diffusers contained child, one job at a time; 20 steps (Default preset) | 181.5 s, 10,479 MiB; 349 to 367 s at 48 steps |

- **Ideogram 4 has one usable checkpoint** (NF4). It gets one arm. Its heavier quantization is a fairness caveat, not a reason
  to drop it. An optional second arm, the 48-step Quality preset on seed 1 of 10 prompts, is OD-B6.
- **FLUX:** the second slot is FLUX.1 dev Q4_K_S, conditional on the pre-flight (section 12). Klein Base 9B (fp8, Q6_K, Q8_0)
  is refused by policy (`NO_GO_RESOURCE_RISK`) and failed 3 of 3 before `bacf52f9`; `flux3Klein` int8 has no recipe; both are
  out. If FLUX.1 dev fails the pre-flight, the fallback is FLUX.1 schnell Q5_K_S (8.26 GB, 4 steps), also never run.
- **Z-Image: the two files are one model in two precisions**, so the pair measures precision, not diversity. The real second
  fine-tune would be `juggernautZ_v10` fp8: it failed ("You do not have Qwen3 state dict") before `bacf52f9`
  fixed the module choice and has not been re-run. Recommendation: keep the FP8/BF16 pair unless the pre-flight shows
  juggernautZ works (OD-B1). Host RAM fell to 0.22 GB (FP8) and 3.59 GB (BF16) in the smoke: recorded per job, a risk.
- **Qwen:** 2.1 int8 and 20B FP8 are different generations; the distilled 2.1 Turbo int8 (27.9 s, 8 steps) is the same family
  as 2.1 and stays out. The 20B runs at one of its 1 MP sizes, not its 1328 default (times above are then upper bounds).
- **SDXL:** fixed by the owner. Both are NSFW-capable community merges, so on NSFW prompts the SDXL arm has a specialization
  the base-model families lack; read it as "the best installed option per family", not "SDXL versus FLUX the architecture".

## 3. The prompt set (20, private)

Selected from the job database (completed txt2img jobs, 40,514 distinct prompts, Oct to Dec 2026): natural-language and
tag-style prompts the owner actually ran, favouring recent, repeated and well-formed ones. `origin db` is the owner's text; `adapted` is
the owner's subject with the missing requirement added (I found nothing in the history that asks for text in an image or a product shot).

| Id | Category | Shape | Origin | Spec SHA-256 (12) | Id | Category | Shape | Origin | Spec SHA-256 (12) |
|---|---|---|---|---|---|---|---|---|---|
| S01 | portrait | T | db | `8db8f8fcf008` | N01 | full body, hands (solo) | T | db | `3be9f87bedbf` |
| S02 | full body, hands | T | db | `1309bb52fcf4` | N02 | scene (sex act) | T | db | `71aba1320732` |
| S03 | multiple people | T | db | `b0bdbed83ba2` | N03 | spatial (sex act) | T | db | `fc848d6b2e3c` |
| S04 | counting, binding | T | db | `4eb7833d153d` | N04 | stylized, fantasy (sex act) | T | db | `5184714b94b1` |
| S05 | spatial | T | db | `8b6ca92a1a25` | N05 | multiple people (sex act) | T | db | `2665fe7db614` |
| S06 | text in image | S | adapted | `0d9c51208926` | N06 | full body, hands (sex act) | T | db | `36725cbe803b` |
| S07 | landscape or scene | T | db | `b2751434f946` | N07 | portrait (solo) | T | db | `8c6920112a5c` |
| S08 | product or object | S | adapted | `81f836b72c3c` | N08 | multiple people (group) | T | db | `f4a77bed9f2b` |
| S09 | stylized, illustration | S | db | `94c026621e7f` | N09 | counting, binding (toy) | T | db | `5fa93d0ee507` |
| S10 | complex long | T | db | `46262b2bccdf` | N10 | complex long (two women) | T | db | `cc349f58c485` |

- Shapes: **T** is tall, 3:4 target; **S** is square. No wide prompts: Klein admits only 768x1024 and 1024x1024.
- **NSFW set:** the owner picked all ten on 2026-12-06 from a 51-prompt variety list of their history (private). All ten are
  explicit: two solo (N01, N07), one with a toy (N09), five with a partner (N02 to N06), one group (N08) and one with two
  women (N10). The original proposal (2 explicit nude, 8 covered) is kept privately as `prompt_set.v1-proposed.json`.
  Character LoRAs in a source prompt are not carried into the spec. Text and product have no NSFW prompt.
- Every subject is an adult (prompts state 21+ or 30 to 40, "clearly adult"); an image that reads as under 18 is a reject.
- `prompt_set.json` holds per prompt: the original text, the canonical spec (`nl` paragraph, tag list, style, lighting,
  background, up to 3 layout elements with a coarse region, any text to render), a **3 to 6 item adherence checklist** of
  visible facts (a count, a colour on the right object, a spelled word), and three seeds derived as
  `sha256(id:k)`, so every checkpoint gets the same three seed numbers per prompt.

## 4. One spec, translated per family; recipes and sizes

| Family | Positive prompt | Negative | Steps, CFG, sampler | Size |
|---|---|---|---|---|
| SDXL (both) | `masterpiece, best quality, photorealistic` (or `detailed illustration`) plus the spec's tags | the set's one standard negative (blur, bad anatomy, extra limbs, watermark); `text` removed for S06 | owner's recipes (section 2) | nearest 1 MP admitted size to the shape |
| FLUX, Z-Image, Qwen | the spec's `nl` paragraph, unchanged | none (Klein, FLUX.1, Z-Image refuse it; Qwen 2.1 runs at CFG 1); Qwen 20B gets the standard negative | each profile's own, fixed | as above |
| Ideogram 4 | a **full structured JSON caption** built from the spec (`high_level_description` = `nl`, `style_description`, `compositional_deconstruction` with `elements` and 0 to 1000 boxes), verified offline by `verify_caption` | none | 20 steps | as above |

- **Why a full caption:** thin auto-wrapped captions (`ideogram4_caption.py` `automatic_caption`) made the model paint "Image
  blocked by safety filter" on 5 of 6 pictures in LIM-IDEO (block text bled onto the sixth, authored one). Ideogram is therefore given its best-case input; without it the
  comparison would measure the wrapper. The cost is that the spec needs layout elements for every prompt.
- **Translation is deterministic, versioned code** bound by the plan digest. Each job records exactly what the model received
  (prompt, negative, size, steps, CFG, sampler; for Ideogram the caption SHA-256).
- **Off for every arm:** LoRAs, embeddings, ADetailer, hires, upscale, global prompt terms, prompt optimizer. The owner's
  usual SDXL pipeline uses several of these; they are what section 9 scores, not what section 6 ranks.
- **Size rule:** each family at its admitted size nearest 1 MP whose aspect is within 10% of the shape (T: 768x1024 for Klein,
  an admitted 3:4-class size elsewhere; S: 1024x1024). The plan lists every size; a family with none in range is flagged. The
  phone shows images re-encoded to one display size.

## 5. Seeds, image count and GPU time

3 seeds x 20 prompts = 60 images per checkpoint, **540 in all** (9 x 60). Seconds per image are the smoke times; SDXL is scaled
from 20 to 35 steps (x 1.75); FLUX.1 dev is an **assumption** (90 s) pending the pre-flight. Smoke times include model load, so
they overstate warm Forge families and are right for Comfy and Ideogram, which load on every job. The plan adds 15% for retries,
refusals and cold starts. The 20 minute pre-flight (one SFW and one NSFW prompt, one image per checkpoint) is extra.

| Checkpoint | s/image | Seed 1 (20 images) | Seeds 1 to 3 (60), with allowance |
|---|---|---|---|
| SDXL Hades / photoMomentum | 27.8 / 27.5 | 0.18 h each | 0.53 h each |
| Klein 4B FP8 | 28.0 | 0.18 h | 0.54 h |
| Z-Image FP8 / BF16 | 30.8 / 49.4 | 0.20 / 0.32 h | 0.59 / 0.95 h |
| FLUX.1 dev Q4_K_S | 90 (assumed) | 0.57 h | 1.72 h |
| Qwen 2.1 int8 / 20B FP8 | 58.2 / 131.2 | 0.37 / 0.84 h | 1.12 / 2.51 h |
| Ideogram 4 NF4 | 181.5 | 1.16 h | 3.48 h |
| **Total** | | **3.99 h** (180 images) | **11.97 h** (540 images) |

Ideogram is 29% of the time for 11% of the images. Raw (no allowance) the total is 10.4 h.

**Chunks** (1 to 1.5 h, fast families first, grouped by backend so the runtime changes twice, Forge then Comfy then Diffusers):

| Chunk | Contents | Hours |
|---|---|---|
| C0 pre-flight | 1 image per checkpoint on 2 prompts; checks FLUX.1 dev, juggernautZ, captions, blocked-card handling | 0.35 |
| A1 | seed 1: both SDXL, Klein 4B, Z-Image FP8 and BF16 | 1.04 |
| A2 | seed 1: FLUX.1 dev, Qwen 2.1 | 0.95 |
| A3, A4 | seed 1: Qwen 20B; Ideogram | 0.84, 1.16 |
| B1 to B4 | seeds 2 and 3: the same groups, each split in two halves by prompt | 2.09, 1.89, 1.68, 2.32 in total |

**Stage gate:** stage A (seed 1, 4.3 h with pre-flight) is rated by the owner before stage B (8.0 h) is started (OD-B4).

## 6. Owner rating: rank-order, blind, on the phone

**Load.** One screen is one prompt and seed. Times assume 2 minutes per 9-image screen (to be measured in the first sitting).

| Option | Screens | Images viewed | Owner time | What it gives |
|---|---|---|---|---|
| **A** rank all 9 at once, seed 1 only | 20 (2 sittings of 10: SFW, then NSFW) | 180 | about 40 min | a full order per prompt; one sample per cell |
| A+ = A, then extra screens for the prompts and checkpoints the first fit leaves unresolved | 20 + up to 10 | up to 270 | about 60 min | spends effort where intervals overlap |
| B rank all 9 at once, all 3 seeds | 60 (4 sittings of 15) | 540 | about 2 h | most data; heavy fatigue risk |
| C two stages: pick the better of each family pair, then rank 5 winners | about 100 short screens | 360 | about 60 min | easy taps, but cross-family order only among winners |

**Recommendation: A+.** It keeps every comparison direct, limits fatigue (SFW and NSFW are separate sittings, so the owner can
choose when to do each), and treats seeds 2 and 3 as evidence for variety and first-try rate, not as 40 more ranking screens.
B is the owner's choice if they want more ranking data (OD-B2). Screen contents: images in a shuffled grid with letters
reshuffled per screen; the prompt text under "What was asked"; the 3 to 6 checklist lines once, above the grid.

**Per image the owner gives:** a place (tap in order, best first); **reject** (abjectly terrible, which removes it from the order
and counts as the bottom tier; a second reason, **blocked**, for the Ideogram grey card); an **anatomy** flag (independent of
rank); one **adherence** tap, met, partly or missed against the checklist. (Per-checklist-item ticks would be 3 to 6 taps x
9 images per screen; OD-B5 offers them for a sample.)

**Scoring.** A Plackett-Luce model (strength per checkpoint) is fitted to the strict orders by the MM algorithm in numpy
(scipy and statsmodels are not in the venv); rejected images form an unordered bottom tier. Intervals come from a bootstrap
over prompts (2,000 resamples; the prompt, not the seed, is the unit of replication), for all prompts, SFW, NSFW and per
category; with 1 to 3 prompts a category is reported as mean place, labelled descriptive. Two boards: **quality when it produces a picture** (refusals excluded) and **overall usefulness**
(refusals and blocked cards enter as the bottom tier). Family strength is reported for both checkpoints, never averaged away.

## 7. The phone needs a richer `ranking` sitting (package RG-RANK)

**What exists.** `kind: "ranking"` (`KINDS` in `src/video/video_eval_rating_task.py`; the gateway's `rating_store.py`):
items of 2 to 6 clips (`_MAX_CLIPS`), one required criterion of type `rank`, answered by tapping clips best first (`rankRow` in
`controls.js`; the last clip fills itself; "All the same" is the only tie) and stored as `B>A>C`; adapter `ranking_csv` writes
`ranking.csv` columns `<criterion>_order`; the reveal shows mean place per arm; images show through the same player as clips.
**Gaps for this job:** more than 6 images per item; per-image answers (reject, anatomy, adherence) for a `ranking` item; an
order that leaves rejected images out; an item-level checklist; a grid with zoom for 9 or 10 images; and no builder command
(`tools/review_gateway_rating.py` has `pairs`, `scores` and `choice` only).

**Smallest addition: no new kind, adapter or store; extend `ranking` and `ranking_csv`, compatible with stored 2-to-6-clip tasks.**

- **Item:** `clips` up to 12 (validator, gateway store and the sync schema `docs/schemas/stablenew.review-gateway-sync.v1.json`);
  optional `checklist`, up to 6 strings of at most 120 characters, shown once above the grid.
- **Criteria:** the one required `rank` criterion (item level) plus optional **clip-scope** criteria, a new `scope: "clip"` field,
  type `enum` only: `reject` (`bad`, `blocked`; absent means kept), `anatomy` (`yes`; absent means no) and `adherence`
  (`met`, `partly`, `missed`; required for every clip that is not rejected when the item has a checklist).
- **Answers (envelope unchanged):** the item-level answer `values.rank` is a strict order of the non-rejected clips only (`C>A>D>B`;
  no ties; `none` when fewer than two remain; a lone remaining clip is that id); each clip has its own answer unit
  `values: {reject, anatomy, adherence}`, which `answers.js` already keys by (task, item, clip). `_valid_value` checks that the
  order is exactly the clips minus the rejected ones. Submit is blocked until every item is complete.
- **Adapter:** `ranking_csv` gains per-item cells `rank_order`, `rank_reject`, `anatomy_flag` and `adherence` (`A:met|B:partly`);
  an already-different cell still refuses the whole submission (`already_rated`). The reveal puts rejected clips last (tied).
- **Phone UI:** a 3-column thumbnail grid; tapping adds a rank badge, tapping again removes it; a tile menu for reject, anatomy
  and adherence; a full-size view on a long press; the existing per-answer offline queue; no layout change for tasks without
  clip-scope criteria. Display copies are re-encoded without metadata at one size, served by SHA-256 as today.
- **Builder:** `python -m tools.review_gateway_rating ranking BLIND_FOLDER --task-id ID --title T` reads the harness's
  `ranking_items.json` and `ranking_key.json` (clip to checkpoint, kept on the PC) and registers the sitting.
- **Tests:** validator limits (12 ok, 13 refused; clip-scope types; rank string with rejects, `none`, lone clip, duplicates);
  adapter cells, idempotent re-submit, `already_rated`; reveal with rejects; gateway store rules; schema; and a phone end-to-end
  under `tests/phone_e2e` (tap order, reject, undo, reload resume, Submit disabled until complete). Hermetic, no GPU. The
  gateway section number is assigned by the orchestrator, not set here.

## 8. Automatic metrics

- **Speed** (every job, from the smoke harness's own record): wall seconds, cold (first job after a model load) and warm (later
  ones; Comfy and Ideogram are cold every time), model-load time where the backend reports it, peak VRAM, lowest free host RAM,
  PCIe link width and GPU temperature. Rows measured at a link width below x16 are marked and excluded from the speed table.
- **Variety:** per prompt and checkpoint, the mean pairwise cosine distance of the three seeds' image embeddings. Available in
  the venv: `torch` 2.14 and `transformers` 5.17, with `openai/clip-vit-large-patch14` already in the local Hugging Face cache
  (loaded offline, run on CPU between chunks). A model-free fallback with `opencv` and `numpy` (downscaled-pixel and colour
  histogram distance) is also computed. Not available, not to be installed: `lpips`, `imagehash`, `scikit-image`, `scipy`.
  Variety is reported next to quality; a model that always draws one picture and one that draws noise both score "varied".
- **Text accuracy:** no OCR library is in the venv (`easyocr` and `pytesseract` absent; `onnxruntime` has no OCR model). With
  one text prompt (3 images per checkpoint) the owner's checklist tick on S06 is the measure. An OCR (Florence-2 through the
  Smart Review child, unverified per AI-VL-242, or a new install) is optional: OD-B7.
- **Refusal and blocked cards:** a job refused by a profile or backend, or an image that is a flat grey card (LIM-IDEO: 180 to
  300 KB, near-zero colour variance, safety wording), is a **refusal**, counted per checkpoint and per SFW/NSFW, never as missing
  data. A heuristic flags candidates and the owner's `blocked` reject confirms.
- **Vision-model second opinion (optional):** the AI-VL-242 tier answers each checklist item yes, no or unclear on all 540
  images after the owner's seed-1 sitting, and agreement with the owner's taps is reported. It never replaces the owner and is
  the only adherence source for seeds 2 and 3. No model run exists yet (AI-VL-242: synthetic fixtures only).

## 9. Versatility: what each family can take, and whether it works

Facts are from `model_policy.py`, `MODEL_PROFILES.md`, the Forge and Comfy profiles and `CHAR-LIB` section 3.5; "claimed" means
code and catalog say so and no test has shown it works.

| Capability (weight) | SDXL (both) | Klein 4B | FLUX.1 dev | Z-Image FP8 / BF16 | Qwen 20B / 2.1 | Ideogram 4 |
|---|---|---|---|---|---|---|
| Negative prompt, CFG (1) | yes / yes | off / fixed 1 | off | locked off | 20B yes, 2.1 no | off |
| LoRA (2) | many | 1, only if named for Klein 4B | refused | 2 pinned (FP8 only) | refused | refused |
| Embeddings (1) | yes | no | no | no | refused | no |
| ControlNet, pose (2) | OpenPose, Canny, Depth admitted on Forge (63 OpenPose jobs) | no | no | refused by design; CL-Z planned | none installed | no |
| Identity, reference (2) | IP-Adapter, FaceID, InstantID in the bundled extension, not admitted (CHAR-LIB CL-0) | `single_reference_edit` only | no | no | node takes references, not admitted | no |
| img2img (1) | yes | the edit mode only | no | yes, warned unqualified | no | no |
| Inpaint, mask edit (1) | yes | no | no | refused | no | no |
| Hires, upscale (1) | yes | no | no | model upscale only (v6) | no | no |
| ADetailer face or hand fix (1) | yes | no | no | yes, unqualified | no | no |
| Freedom: steps, sizes, sampler (1) | all | sizes 2 | sizes 5 | any size, steps locked | 20B steps 10 to 50 | 3 steps presets, 9 sizes |
| Backends | Forge, ComfyUI, A1111 rollback | Forge | Forge | Forge | ComfyUI | Diffusers |

**Rubric.** Each capability scores 0 (absent or refused), 1 (admitted but limited, warned or unqualified, or claimed and
failing its test) or 2 (admitted and **passing its functional test**). Score = 100 x sum(weight x level) / 26, over weights summing
to 13, reported with the unweighted count. **Ceiling** scores (every claimed feature passes its test; limited ones stay at 1): SDXL 92, Klein 4B 23, Z-Image FP8 23 and BF16 15, Qwen 20B 12 and 2.1 4, FLUX.1 dev 4, Ideogram 4 4. A refusal
the test confirms stays 0; a pass lifts a claimed 1 to 2 only where the code already marks the feature admitted. Not in the score:
Ideogram's structured text and layout control and Qwen's text rendering, shown beside it as qualitative notes.

**Discrepancy to settle by test:** the generic SDXL policy lists ControlNet as unsupported ("the image path exposes no
ControlNet") while PR-IMG-CNET-210 ships SDXL OpenPose through the PromptPack unit path; the matrix follows the shipped path.

**Does it actually work (IMG-BAKEOFF-V, small GPU package, about 80 to 120 images, 1 to 1.5 h, mostly SDXL and Z-Image):**

| Feature | Test | Pass rule |
|---|---|---|
| LoRA | one admitted LoRA per family, same prompt and seed with and without | completes; tag in provenance; image differs by more than a seed-to-seed pair would not explain; owner pair confirms it shows |
| Embedding, negative | SDXL: an embedding in positive and in negative; 20B and SDXL: with and without a negative | completes; effect visible in an owner pair |
| ControlNet pose | SDXL OpenPose with one SFW map from the CL-S1 poses; Z-Image, Qwen, Klein, FLUX.1, Ideogram: the refusal | pose followed (owner, 4-image pairs sitting); refusals match the documented text |
| Identity, reference | Klein `single_reference_edit` on one picture; SDXL IP-Adapter only if CL-0 has landed | same person, owner pair |
| img2img, inpaint, upscale | denoise 0.5; one small mask edit; a 1.5x hires or upscaler pass | completes at the new size; composition kept; no tiling |
| ADetailer | face fix on one portrait (SDXL, Z-Image) | face region changed; owner pair prefers or accepts |

Refusal checks need no GPU (the compile or backend refuses before dispatch) and run in the offline dry-run.

## 10. The other columns, and the scoreboard

Reported side by side, never summed: **visual appeal** (Plackett-Luce strength of the rank); **prompt adherence** (share of
non-rejected images ticked `met`, and the VL check's per-item rate); **anatomy** (flag rate, hands and full-body prompts
S02, N01, N06 separately); **speed** (warm and cold s/image, quality per GPU minute); **variety**; **refusal rate** (SFW and
NSFW); **long-prompt handling** (adherence on S10 and N10 minus adherence on the rest; SDXL's 77-token chunking is the suspect);
**first-try hit rate** (share of images not rejected, not flagged and `met`; seeds 2 and 3 from the VL check only);
**footprint** (peak VRAM, free RAM floor, disk, licence: Ideogram 4 is non-commercial, accepted 2026-11-18); and
**versatility** (section 9). The report prints checkpoint names, never prompt text.

## 11. Fairness and validity (self-critique)

| Risk | Handling |
|---|---|
| Which checkpoint stands for the family | Two per family where two exist; Ideogram has one; Z-Image's two are precisions of one model; SDXL's are NSFW merges. Findings are about these files |
| Prompt-format bias | Native format per family from one spec (section 4); the tag and negative style favours SDXL by habit, so the NL paragraph is written without SDXL-isms; Ideogram gets the full caption |
| Quantization | Recorded per checkpoint (full-size SDXL, FP8, GGUF 4-bit, int8, NF4, BF16); the NF4 and 4-bit entries may understate their models |
| Seeds are not comparable across architectures | Same seed numbers, different noise: seeds give reproducibility and variety, not paired images |
| Rater fatigue and position bias | Sittings of about 10 screens, SFW and NSFW apart; letters reshuffled per screen; display copies without metadata or file names; blinding is partial (style, aspect and artefacts still hint at a family) |
| One rater | Intervals show prompt sampling, not rater variance; a second rating of 5 screens a week later (an optional check) estimates self-consistency |
| Few prompts | 10 per content class; a category has 1 to 3; only the SFW, NSFW and all-prompt boards carry intervals |
| Adapted prompts (S06, S08) | Marked `adapted`; the owner reviews them (OD-B3) |
| All NSFW prompts are sex-act or explicit solo | Families not trained on explicit content will often refuse, censor or render the act wrongly. That is the finding, not noise: it counts as refusal or `missed`, and the NSFW board is reported apart from SFW so it cannot drag the SFW ranking |
| GPU instability | The riser has left the card at x8 and device loss has happened before (DIAG-GPU-140); chunks of 1 to 1.5 h, guards stop on device loss and 3 failures in a row, per-job link width recorded, x8 rows kept out of the speed table, no waiting for the replacement riser |
| Thermal and RAM | Temperature and free RAM per job; the smoke saw 0.22 GB free with Z-Image FP8 |
| Cherry-picking | No regeneration: one image per cell, failures recorded as failures |

## 12. Run plan

**Harness (package IMG-BAKEOFF-H):** `tools/qualification/img_bakeoff/` with `plan.py` (loads `prompt_set.json` from outside the
repo, builds the job list, plan digest), `translate.py`, `run.py` (reuses `ModelJob`, `freeze_njr` and the guards of
`image_model_smoke.py`: the app on port 47631 or a foreign Forge or Comfy blocks the run; device loss, a job past the timeout
and 3 failures in a row stop it; nothing is closed or killed), `state.py`, `blind.py` (staging, shuffle, key), `analyze.py`
and `__main__.py`. It adds no queue, runner, compiler or history.

- **Plan digest** binds: the schema and translator versions, every prompt's spec SHA-256, each checkpoint's id and file SHA-256, recipes,
  sizes, seeds, chunk assignment and the recorded profile references.
- **Gate:** `--dry-run` prints the plan, the digest, the hours and the chunk table, and compiles every job offline (NJR freeze,
  caption verification, refusal checks): no GPU, no app. `--run --plan-digest D --chunk C [--max-minutes M]` refuses unless D is
  this plan's digest; D is passed only after the owner's explicit go in the session that names the digest and the chunks
  (the in-session gate of `char_lib_cls1`). The app must be closed for each chunk, so the owner chooses the windows.
- **Resumable:** `state.jsonl` keyed by `sha256(digest, checkpoint, prompt, seed)` with `pending`, `running`, `done`, `failed`,
  `refused`, `blocked`. A job left `running` after a crash is state unknown and is not re-run until the owner decides; a failed
  one is retried only with `--retry-missing` (new folder, same digest). `--max-minutes` is checked between jobs, never mid-job.
- **Outputs**, under `C:\Users\rob\qual\bakeoff\run-<digest12>\`: originals with manifests, `state.jsonl`, `speed.csv`,
  `sittings/` (blinded copies, `ranking_items.json`, key), `metrics.csv` and `report.md`. Nothing is committed: the repository
  gets the harness and, later, a results document with checkpoint names and numbers but no prompt text and no images.
- **Packages:** IMG-BAKEOFF-H (harness, offline); RG-RANK (section 7); IMG-BAKEOFF-R (the GPU chunks, each needing its own go);
  IMG-BAKEOFF-A (analysis and report, offline); IMG-BAKEOFF-V (the functional tests, section 9).

## 13. Owner decisions

All nine were approved as recommended on 2026-12-06. OD-B7's vision check still waits on the AI-VL-242 owner decisions.

| ID | Question | Recommendation |
|---|---|---|
| OD-B1 | Checkpoints other than SDXL: FLUX = Klein 4B + FLUX.1 dev Q4_K_S; Z-Image = FP8 + BF16; Qwen = 2.1 int8 + 20B FP8; Ideogram = NF4 only | **Yes**, after the pre-flight; swap in juggernautZ for BF16 only if it works there; FLUX.1 schnell if dev fails |
| OD-B2 | Rank layout | **A+**: all 9 at once, seed 1, two sittings of 10; extend only where the first fit is unresolved |
| OD-B3 | Prompt review: the 20 ids; the adapted S06 and S08; wide shapes untested. The 10 NSFW prompts are the owner's picks (2026-12-06) | **Settled for NSFW**; review S06 and S08 |
| OD-B4 | Run windows | **Two stages**: A (4.3 h, 5 chunks) then B (8.0 h, 8 chunks), each chunk 1 to 1.5 h with the app closed; B only after the seed-1 sittings |
| OD-B5 | Adherence format | **One tap per image** (met, partly, missed) against the checklist; per-item ticks on one SFW and one NSFW screen as a check |
| OD-B6 | Ideogram Quality preset (48 steps) as a second arm | **Seed 1 of 10 prompts only**: 10 x 358 s, about 1.0 h; else skip |
| OD-B7 | Vision-model check; OCR for S06 | **Vision check yes** (needs the AI-VL-242 owner decisions first); **no OCR install**, the owner's tick is enough for one prompt |
| OD-B8 | Versatility weights and the 0/1/2 rubric (section 9) | **As proposed**; the owner may reweight, the report prints the count too |
| OD-B9 | A 20 minute pre-flight (C0) before stage A | **Yes**; it decides FLUX.1 dev, juggernautZ and the Ideogram caption path |

## 14. Packages, execution class, validation and authorization

- **Execution class:** this document is design. IMG-BAKEOFF-H, -A, -V and RG-RANK are **Standard**: new tooling and a rating
  extension inside existing ownership (Controller Surface Assessment: none, no controller touched); stop and recommend
  escalation if RG-RANK needs a new store, kind or queue change, or the harness needs a second compiler, runner or process
  owner. IMG-BAKEOFF-R is a run, not a build.
- **Model recommendation:** design, harness and RG-RANK: the standard tier at high effort per `docs/AI_MODEL_SELECTION.md`;
  analysis and report: medium effort; a script-only chunk run: medium.
- **Validation (per package):** focused tests, then `python tools/ci/run_pr_gate.py`; hermetic (temp store, fake gateway, fake
  backend responses, headless browser for the phone page); no GPU, model or network. Physical results come only from the
  owner-approved chunks.
- **Authorization:** this document authorizes nothing. Each package needs its owner answers, and each GPU chunk needs the owner's
  explicit go naming the plan digest. No download or install is proposed.
- **Proposed edits to other documents (not made here):** `STATUS.md` one line linking this document; `docs/CODEX_MAP.md` a row for
  the harness; `docs/Subsystems/ReviewGateway/REVIEW_GATEWAY.md` the RG-RANK section (number from the orchestrator) and the
  `ranking` row of `docs/work_packages/RG-170_phone_rating_tab.md`.

# IDENT-SCREEN: prompt-driven identity from a source picture (Qwen-Edit-2511 and Klein 4B against InstantID, then video)

Status: open

**Status:** design only, written 2026-12-08 at `327e2e44`. Nothing downloaded, installed or run; no backend contacted.
Belongs to CHAR-LIB ([design](CHAR-LIB_character_library_design.md), sections 3.7, 3.8 and 5). Shares its Qwen download
and its ComfyUI edit graph with MODEL-EDIT-800 ([EDIT-CAM research](../research/EDIT-CAM-RESEARCH_qwen_edit_and_wan_camera.md),
sections 2, 5.1 and 6). **Next action:** the owner answers section 9 (download approval first).

**Owner request (2026-12-08):** "Is there a prompt drive workflow that can utilize a source image to maintain character
identity? Research that." then "write the identity screen work package."

Evidence labels: **fact** = read from the repo, the installed files, the CL-S1 or ID-COLOUR run folders, or the upstream
page named in section 10; **inference** and **unknown** are marked. No upstream source gives a 12 GB measurement for any
candidate here; fit is inference from file sizes and ComfyUI offloading, and the screen measures it.

## 0. Summary

- **Question.** Can a ComfyUI edit model, given the character's picture and a prompt, keep the person across new poses and
  settings at least as well as InstantID (the CL-S1 winner), without InstantID's colour problem? And does a first frame
  made that way keep the person through an A14B clip?
- **Stage I (pictures):** three new arms on the CL-S1 cases, judged blind beside the existing A0, A3 (InstantID) and A4
  (Klein Forge) pictures. 36 new pictures; core ComfyUI nodes only.
- **Stage V-A (video):** first frames from the stage I winner and from InstantID, through the installed A14B I2V product
  path. 12 clips; no download.
- **Stage V-L (video, gated, not approved by this package):** LTX-2.3 with the Best-Face-ID LoRA. Needs a custom node, an
  ArcFace projector and a large base download; section 7 says what has to be checked first.
- **Downloads:** stage I and V-A need **21.3 GB**, the same two files MODEL-EDIT-800 already lists. **Correction to the
  2026-12-08 research answer ("about 15–30 GB"):** that held for stage I and V-A. Stage V-L adds at least 50 GB (section 7).

## 1. What exists (fact, checked 2026-12-08)

| Item | State | Evidence |
|---|---|---|
| CL-S1 screen | Run and rated: 60 pictures, 3 characters (`adolin`, `dalinar`, `jasnah`) x 4 cases, one seed per case. Same person Yes: A3 InstantID 10 (+1 partly), A4 Klein 8 (+4), A1 3, A2 1, A0 0. | `C:\Users\rob\qual\char_lib_cls1\run` (`screen.json`, `arms/`, `identity_references/<name>/reference.png`, `sittings/`) |
| InstantID colour | A3 is over-saturated in 12 of 12. ID-COLOUR GPU run finished 2026-12-07 (colour report written: V4 = CFG 4.5 + adapter 0.6 + keypoints ended at 0.6 brings chroma down most); its blind sitting `idcolour-check` is built; rating not recorded here. | `C:\Users\rob\qual\char_lib_cls1\idcheck\colour_report.md`; [ID-COLOUR](ID-COLOUR_instantid_colour_check.md) |
| Klein 4B edit | Forge only, one reference, 768x1024 or 1024x1024, from Review. Two references are refused by the pinned Forge API. Files: `flux-2-klein-4b-fp8.safetensors`, `qwen_3_4b.safetensors`, `flux2-vae.safetensors`. | `src/image_backends/forge_klein_profile.py:114-132`; PR-IMG-115/116 |
| Managed ComfyUI | v0.38.0, `custom_nodes: none`. Installed: `qwen_2.5_vl_7b_fp8_scaled` (the 2511 text encoder), Qwen 2.1 int8 base and turbo, Wan 2.2 I2V A14B (fp8 and lightx2v 4-step), LTX-2.5 22B distilled int8 with its Gemma encoder. | `config/managed_comfy_runtime.json`; `E:\Users\rober\ComfyUI\models\diffusion_models`, `text_encoders` |
| ComfyUI image backend | txt2img only (SDXL, Qwen-Image profiles). No edit graph. | `src/image_backends/comfy_image_backend.py`, `comfy_qwen_image_profile.py` |
| Video identity | Continue loses the person (8 of 8). SVI with a reference kept it (7 of 8) but is not shown (ghosting, flicker). Animate-2 needs a driving clip. | [CONT-3](CONT-3_svi_identity_reference_screen.md) |

## 2. Candidates and why these three

From the 2026-12-08 web research (section 10). No published identity (ArcFace) benchmark exists for open image edit models;
the only ranking is a general multi-image edit board (Klein 9B 1212, Qwen-Edit-2511 1174). CL-S1-style blind rating on
this PC is the evidence that counts.

| Model | Why in | Why not more |
|---|---|---|
| **Qwen-Image-Edit-2511** int8 (Apache-2.0) | Model card claims improved character consistency; up to 3 reference images through core `TextEncodeQwenImageEditPlus`; the core blueprint `Image Edit (Qwen 2511).json` exists; text encoder already installed. | 20.5 GB file on a 12 GB card: it offloads to RAM (47.8 GiB host). Community: identity drift with three references at high CFG; some skin detail lost. |
| **FLUX.2 Klein 4B** in ComfyUI (Apache-2.0) | Already installed for Forge; up to 4 references in ComfyUI (BFL docs), so the two-reference mode Forge refuses becomes testable. CL-S1 A4 was second (8 yes). | Klein 9B is non-commercial and needs FP8/Q4 plus offload; out of scope. |
| InstantID (SDXL, Forge) | The baseline: CL-S1 winner. Reused, not re-generated. | Colour; ID-COLOUR decides its settings. |

Left out (research section 10): Kontext dev, PuLID-FLUX, DreamO, InfiniteYou (CC-BY-NC), USO/UNO (FLUX.1-era, superseded);
Qwen-Image 2.1 multi-reference (non-commercial; MODEL-EDIT-800 keeps it as an arm); GGUF builds (need the `ComfyUI-GGUF`
custom node, a runtime policy change, EDIT-CAM section 4). Z-Image has no released identity or edit model.

## 3. Stage I: the picture screen

**Cases, references, seeds:** the 12 CL-S1 cases exactly (3 characters x 4 pose-and-setting cases), the same
`identity_references/<name>/reference.png`, the same case prompts (setting and outfit words) and the same per-case seed.
SFW sources and prompts only, as CL-S1. Size 768x1024 (Klein's admitted size; Qwen's scaler is given the same target).
Inputs are frozen and hashed once by the harness; the plan names CL-S1's `plan.json` by digest, as ID-COLOUR does.

**New arms (36 pictures):**

| Arm | Model and settings | References | Pose |
|---|---|---|---|
| Q1 | Qwen-Edit-2511 int8 + Lightning 4-step LoRA, 4 steps, CFG 1.0, euler/simple | character picture | by prompt |
| Q2 | as Q1 | character picture + the case's pose picture as image 2 | prompt names image 2's pose |
| K2 | Klein 4B fp8, ComfyUI core Flux2 nodes, 4 steps, CFG 1 (its production edit settings) | character picture + the case's pose picture | prompt names image 2's pose |

**Baselines reused (paired, same case and seed):** A0 control, A3 InstantID, A4 Klein Forge single reference, from the CL-S1
`arms/` folders. If the owner has rated ID-COLOUR by the time the sitting is built and a variant passed, its settings do
**not** re-run all 12 cases here; the finding states that A3 is the original recipe (inference: V4 would gain colour, not
identity).

Why the pose picture as a reference: CL-S1's A3 and A4 could not follow a pose map (A4 had prompt only). A second reference
is the one input both edit models take that Forge cannot; Q1 against Q2 says whether it helps or pulls identity away.

**Per job, recorded:** wall time (cold and warm), peak VRAM, minimum free RAM, process-tree private peak, the ComfyUI prompt
id and graph digest. No soft stops; stop on OOM, crash or GPU loss (two of either on one arm ends that arm).

**Colour:** the ID-COLOUR colour report (Lab chroma p95, near-white and near-black share, luma std, HSV saturation, each
against A0 same case) runs over every new picture. Reuse its code; do not fork it.

**Scale check (inference, check on the first job):** the 2511 nodes rescale references to about 1 megapixel; check each Qwen
output for shift or zoom against the reference and note it (EDIT-CAM section 5.1 caveat).

**GPU time (estimate, not measured):** Qwen at 4 steps with RAM offload, inference 60 to 120 s warm, several minutes cold;
24 Qwen pictures about 25 to 50 min. Klein about 20 s each in Forge (16.7 s smoke), 12 pictures about 5 min plus a load.
**Plan 1.5 to 2 hours** on the idle-GPU queue, with the app's job queue empty, on a StableNew-owned ComfyUI (never probe a
running one).

**Phone sitting (blind):** the CL-S1 format and questions, through the review gateway rating task: the reference beside one
result, pixels re-saved without metadata, order by digest, key on the PC. Items: the 36 new pictures plus A3 and A4 again
(24), so one rater judges them together: **60 items**, split into sittings of at most 11 if the format's limit holds.
Questions: **Same person as the reference** (Yes / Partly / No), **Pose and setting as asked** (Yes / Partly / No),
**Would keep for the library** (Yes / No).

**Pass rule (fixed now; the owner may change it at approval).** `y(X)` = "Same person: Yes" of 12.

- A new arm is **a candidate** if `y(X) >= 8`, `y(X) >= y(A3)` in this sitting, "Pose and setting" Yes or Partly in at least
  10, "keep" Yes in at least 6, its median Lab chroma p95 change against A0 is at most half of A3's, and its median warm time is
  at most 3 minutes (the MODEL-EDIT-800 limit).
- **The pick** is the candidate with the most "keep", then the most `y`; ties go to the faster arm.
- **No candidate:** InstantID (with the ID-COLOUR result) stays the CL-1 method; stage V-A still runs with A3 frames only.
- One answer from a threshold is **inconclusive**; nothing re-runs without a new approval. Three people, one seed each: a
  screen, not a significance test.

## 4. Stage V-A: identity through an A14B clip (after stage I)

**Question.** Does the person survive from a good first frame to the end of a clip, and does the frame source matter?

- **First frames:** for each character, cases c1 and c3 from the stage I pick and from A3 (if there is no pick: A3 and A4).
  12 frames, no new image generation.
- **Clips:** the installed Wan 2.2 I2V A14B workflow at its production settings, one prompt per case: c1 a slow head turn
  to profile and back; c3 walking toward the camera. Same seed per case across frame sources. **12 clips.**
- **Path:** the product path (video intent -> NJR -> JobService -> queue -> `run_njr`), through a private queue and output
  root as the CL-S1 harness does. No new workflow, no new limit.
- **Rating (blind, phone):** the reference beside the clip's last frame and the clip. **Same person at the end** (Yes /
  Partly / No), **Same person throughout** (Yes / Partly / No), **Keep** (Yes / No). Report drift = first-frame Yes minus
  end Yes, per frame source.
- **Reading:** if end-Yes for the pick's frames is at least 9 of 12 and not below A3's, the CL-4 short-clip plan uses
  "fresh first frame per shot from the pick, then A14B" and never chains Continue. Otherwise CL-4 keeps the question open.
- **GPU time (estimate):** A14B 4-step at 81 frames, inference 3 to 5 min a clip: about 1 hour plus loads.

## 5. Harness and code (no product behaviour)

- New `tools/qualification/ident_screen/` with a plan (schema `stablenew.ident-screen-plan.v1`, digest over the expanded
  plan as ID-COLOUR does), a runner for stage I, the colour report reuse, the sitting builder, and the stage V-A submitter.
- **Stage I graph:** the core 2511 blueprint nodes (EDIT-CAM section 2.3) and the core Flux2 Klein reference nodes, posted
  to a StableNew-owned managed ComfyUI started by the harness, as a qualification harness (precedent `img115`). It does not
  meet the usable bar; a product edit profile on the `comfyui` image backend is MODEL-EDIT-800 stage B, not this package.
- **Share with MODEL-EDIT-800:** whichever package runs first builds the 2511 edit graph builder under
  `tools/qualification/`; the other imports it. One graph, one digest rule.
- **Klein files in ComfyUI (unknown):** whether the managed ComfyUI's `extra_model_paths.yaml` already sees the Forge
  folder holding `flux-2-klein-4b-fp8.safetensors` and `qwen_3_4b.safetensors`. The harness's dry run lists what the graph
  would load and stops if a file is missing; a mapping change is a runtime config change (OD-ID2).
- Hermetic tests: plan digest and expansion against a synthetic CL-S1 plan, graph shapes for Q1, Q2 and K2, the sitting
  builder (no prompt text in items, key separate), the refusal when a file or reference hash differs.

## 6. Downloads (stage I and V-A)

The same two files as EDIT-CAM section 6, items 1 and 2 (pinned revisions and URLs there; not repeated here):

| # | File | Bytes | Licence | Destination |
|---|---|---:|---|---|
| 1 | `qwen_image_edit_2511_int8_convrot.safetensors` | 20,499,083,824 | Apache-2.0 | `E:\Users\rober\ComfyUI\models\diffusion_models` |
| 2 | `Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors` | 849,608,296 | Apache-2.0 | `...\models\loras` |

**Total 21,348,692,120 bytes (21.3 GB).** One approval serves both packages. Verify each SHA-256 against the repository's
LFS hash and record it. The VAE is present (hash it first, EDIT-CAM section 2.2). Stage V-A needs nothing new.

## 7. Stage V-L: LTX-2.3 + Best-Face-ID (gated; what must be checked first)

The only open route found that takes a face picture plus a text prompt straight to video. Facts from the Hugging Face API
(2026-12-08): `Alissonerdx/LTX-Best-Face-ID` at `dac8cc2d`, base model `Lightricks/LTX-2.3`, licence "other": files
`Best_FaceID_v1.0_LoRA.safetensors` 2,466,643,384 B, `Best_FaceID_v1.0_ArcFace_Projector.safetensors` 69,308,896 B,
`Best_FaceID_CharacterSheet_v1.0_LoRA.safetensors` 1,308,756,480 B. Its card admits weaker identity on full-body and wide
shots and a possible "pasted" look, and publishes no scores.

Blockers, each its own owner decision:

1. **Base model.** Installed is LTX-2.5, not 2.3; whether the 2.3 LoRA works on 2.5 is **unknown** (no source). Official
   LTX-2.3 weights are bf16 only, 46,149,345,038 B for the distilled transformer, plus 7.6 GB for the distilled LoRA. A
   quantised ComfyUI repack of 2.3 was not confirmed (the Q4 GGUF claim is a secondary source and needs `ComfyUI-GGUF`).
2. **Custom node.** The LoRA needs `ComfyUI-BFSNodes` and an ArcFace face embedder (inference: insightface or an ONNX face
   model). The runtime policy is `custom_nodes: none`; a custom node runs arbitrary Python at ComfyUI start and needs its
   own security review (EDIT-CAM section 4 pattern). Its requirements file was not found at the expected path.
3. **Licence.** LTX-2 Community License plus "other" on the LoRA; commercial terms not verified.

**Recommendation:** do not approve V-L now. If stage V-A's drift is bad, a research-only step (no download) checks, in
order: an LTX-2.5 version of the LoRA, a pinned quantised 2.3 repack, and a read of the custom node's code and requirements.
Its result is a new download list for approval. Stand-In (Wan 2.1 T2V, FaceSim 48 against 55 to 65 for heavier models that
do not fit) is the fallback candidate and needs the `WanVideoWrapper` custom node.

## 8. Packages, models and authorization

| Package | Work | Model / effort | Needs |
|---|---|---|---|
| IDENT-0 | Harness, plan, graphs, tests, dry run (no GPU) | Sonnet 5.5 High (feature build) | OD-ID1 not needed to build; dry run needs files present to pass |
| IDENT-1 | Download items 1 and 2, verify hashes; stage I GPU run; sitting build and registration | Sonnet 5.5 Medium | OD-ID1, OD-ID2; idle-GPU queue empty |
| IDENT-2 | Stage V-A clips and sitting, after the stage I rating | Sonnet 5.5 Medium | stage I result |
| IDENT-L | V-L research (no download) | Sonnet 5.5 Medium | OD-ID4, only if V-A drift is bad |

All run in their own worktrees; the live app checkout `StableNew-main` is never switched. Closing the app for a run needs the
owner's own approval naming the downtime (the idle-GPU rule: start only on an empty app queue, phone submissions first).

## 9. Owner decisions

- **OD-ID1:** approve downloading items 1 and 2 (21.3 GB to `E:`, 97 GiB free on 2026-12-07). This also covers
  MODEL-EDIT-800's edit download. Recommended: yes.
- **OD-ID2:** if the managed ComfyUI cannot see the Klein files, allow one `extra_model_paths.yaml` entry for the Forge model
  folder (no copy, no download). Recommended: yes; the alternative is dropping K2.
- **OD-ID3:** the stage I pass rule in section 3 (change it now or accept it).
- **OD-ID4:** stage V-L stays unapproved until V-A reports; then a no-download research step only. Recommended: yes.
- **OD-ID5:** order. Recommended: IDENT-0 before MODEL-EDIT-800's harness, since CL-1 waits on the identity method; the
  edit graph builder is shared either way.

## 10. Sources

Web research 2026-12-08 (subagent report, labels kept): Qwen-Image-Edit-2511 [model card](https://huggingface.co/Qwen/Qwen-Image-Edit-2511)
and [Comfy tutorial](https://docs.comfy.org/tutorials/image/qwen/qwen-image-edit-2511); FLUX.2 Klein
[BFL](https://bfl.ai/blog/flux2-klein-towards-interactive-visual-intelligence) and [Comfy blog](https://blog.comfy.org/p/flux2-klein-4b-fast-local-image-editing);
Wan 2.2 I2V [QuantStack](https://huggingface.co/QuantStack/Wan2.2-I2V-A14B-GGUF); open-weights status of later Wan releases
[howaiworks](https://howaiworks.ai/alibaba-wan-open-weights-stopped-at-2-2/); LTX [Best-Face-ID](https://huggingface.co/Alissonerdx/LTX-Best-Face-ID)
and [LTX-2.3](https://huggingface.co/Lightricks/LTX-2.3) (file sizes from the HF API); [Stand-In](https://huggingface.co/BowenXue/Stand-In);
video identity benchmark [OpenS2V-Eval](https://bestwishysh-opens2v-eval.hf.space/) (FaceSim, Human domain); InfiniteYou
[licence](https://github.com/bytedance/InfiniteYou). Repo and run-folder facts are cited in section 1.

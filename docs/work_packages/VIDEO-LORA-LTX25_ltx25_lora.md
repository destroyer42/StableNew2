# VIDEO-LORA-LTX25: one LoRA on the LTX-2.5 video workflows

Status: open

PC form and core built; phone left (see section 4). Nothing has run on a GPU. Owner request, 20 Dec 2026:
"Lora support yes".

## 1. What is built

- New immutable versions, each a copy of the newest published one with the same graph, files and limits:
  `ltx25_distilled_i2v_v1` 1.3.0, `ltx25_distilled_i2v_audio_v1` 1.3.0, `ltx25_distilled_flf_v1` 1.2.0
  (`src/video/workflow_catalog_ltx25_lora.py`). Older versions are unchanged and cannot take a LoRA.
- One slot (`src/video/ltx25_loras.py`): a stock `LoraLoaderModelOnly` (present in ComfyUI 0.48.2 `nodes.py`) between
  the `UNETLoader` and its users. The text encoder is not patched. Without a LoRA the compiled graph is byte-identical.
- Fit check: the LoRA's own metadata (embedded or `.civitai.info` sidecar, the image-LoRA rule `LoraFitRule`) must say
  LTX-2 / LTX-2.5. Other families, LTX 0.9.x and files that say nothing are refused with the reason. The choice is frozen
  with the file's SHA-256; the backend checks the file and its hash again before dispatch and refuses a file ComfyUI
  does not list.
- PC video form: an "LTX LoRA" row in the Advanced fold (`video_workflow_ltx_lora_v2.py`), fed by
  `available_ltx_loras()`; the licence note stays shown and is extended to LoRA output (in the version's warning, in
  the row and in `operator_projection`).
- Form key `ltx_loras`: `[{"name": "<file under a loras folder>", "strength": 0.8}]`; strength 0.1 to 2.0, default 1.0.

## 2. GPU check (orchestrator, after merge; needs a test LoRA the owner approves downloading)

Prompts without people. Same source image, seed, size and 121 frames for every step. Pause the app queue first and
resume it when done.
1. Pick an LTX-2 / LTX-2.5 LoRA (safetensors with LTX-2 metadata) and put it in a ComfyUI `loras` folder; restart the
   managed ComfyUI so it lists it. Record its name and SHA-256.
2. Source: an empty room (or a landscape, or a still life). Prompt: slow camera push-in, nothing moving.
3. Run `ltx25_distilled_i2v_v1` 1.3.0 with no LoRA. Confirm it queues and the job's compiled graph has no
   `LoraLoaderModelOnly`. Keep the clip.
4. Same job with the LoRA at strength 1.0. Confirm the compiled graph has one `LoraLoaderModelOnly` after the
   `UNETLoader` and that the job record carries `ltx_loras` with the file's hash. Keep the clip.
5. Repeat step 4 at 0.5. Compare the three clips side by side: the LoRA should change the look at 1.0, less at 0.5.
6. Refusal: choose a LoRA made for another family (a Wan or Flux one) and confirm the form refuses it with a plain
   reason and nothing is queued.
7. Start and end image workflow 1.2.0: one run with the LoRA, same checks as step 4.
8. Note peak VRAM and time against step 3; report both. Put the clips in To Rate.

## 3. Not changed

LTX defaults, the audio workflow's experimental status, every limit record other than the new versions', Wan LoRA.

## 4. Left (hand-over)

- Phone: `src/app/phone_control/clip_ltx_lora.py` (flat settings `ltx_lora`, `ltx_lora_strength`, catalog, checked) is
  written and untested and is NOT wired. Wiring needs: the `engines` section members `ltx_lora` (engine entry) and
  `ltx_lora` (body) in `docs/schemas/stablenew.review-gateway-sync.v1.json` (it is `additionalProperties: false`),
  a new gateway feature (like `clip_helpers`, in `sync_app.py`) so an older gateway is never sent them,
  `engines_section(...)`, `clips.py` `_make_clip` (`split`, `checked`, `form["ltx_loras"]`), the sheet control
  in `static/features/clips/` (modelled on `helpers.js`) and tests like `tests/review_gateway_service/test_clip_helpers.py`.
- Carry on Continue / Again / sequences and recipes (Wan's `carry_helper_loras` equivalent) is not built; the PC form
  and a single new clip are the first step.
- Tests for the PC panel and builder/compiler end to end with a fake resolver.

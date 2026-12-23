# IMG-IDEOGRAM46: Ideogram 4.6 dev (int8) text-to-image on the managed ComfyUI

Status: open

## What shipped
- Profile `ideogram_46_dev_int8_comfy` v1 (`src/image_backends/comfy_ideogram46_profile.py`), frozen graphs and install check
  (`comfy_ideogram46_graphs.py`), and the backend leg (`comfy_ideogram46_leg.py`, a mixin of `ComfyImageBackend`, branched
  on the frozen profile or the exact model file name the way the SDXL leg is).
- Files: `ideogram_4.6_int8_convrot.safetensors`, `qwen3vl_8b_int8_convrot.safetensors`, `flux2-vae.safetensors`, and for
  plain-text prompts the prompt writer LoRA `qwen3vl_8b_ideogram_4.6_magic_prompt_lora_bf16.safetensors`. Repo
  `ideogram-ai/Ideogram-4.6-dev-Comfy`, revision `d93b2476272e07ca999f8931ed950b7d8691c2ac`. Sizes and sha256 are pinned.
- Run: 12 steps, euler, `Ideogram4Scheduler`, no negative prompt, no CFG, one image, sizes 1024x1024, 896x1152, 1152x896,
  1536x1536. Plain text goes through the `Ideogram46MagicPrompt` request first; a JSON caption the user wrote skips it
  (checked with the 4.0 caption schema, `ideogram4_caption.resolve_caption`).
- Default: `model_backend_routing._OFFERS` lists 4.6 before 4.0, so the PC picker (`base_generation_panel_v2`) and the phone
  (`site_phone_preview_host._own_backend_models`) both offer it first among the Ideogram models. 4.0 stays selectable and
  every published 4.0 version is unchanged. The model is offered only when its files are visible to the managed ComfyUI.
- Licence note is in the policy note (`model_policy._ideogram46_policy`) beside 4.0's.

## Owner step: make ComfyUI see the files (not done by this package)
The managed ComfyUI reads `<ComfyUI folder>/extra_model_paths.yaml` (`workflow_asset_integrity.model_folders`). Add:

```yaml
ideogram46:
  base_path: C:/Users/rob/.cache/huggingface/hub/models--ideogram-ai--Ideogram-4.6-dev-Comfy/snapshots/d93b2476272e07ca999f8931ed950b7d8691c2ac
  diffusion_models: diffusion_models
  text_encoders: text_encoders
  vae: vae
  loras: loras
```
Until then 4.6 is not offered and a job that names it is refused with "Model missing". Nothing is moved or downloaded.

## GPU qualification (run after merge; `qualification_status` is `comfy_trial_20261220_not_product_run`)
1. Add the yaml section above, restart the app, open the model list on the PC and the phone: "Ideogram 4.6 dev int8 (Comfy)" is first of the Ideogram models.
2. Plain-text job, 1024x1024, seed 1: two ComfyUI requests (caption, then picture); manifest `comfy_ideogram46.caption.mode` is `magic_prompt`; picture is 1024x1024; time about 7-25 s.
3. Same at 896x1152, 1152x896, 1536x1536 (1536 about 18 s).
4. A job with a JSON caption: one request, `caption_mode` `authored`.
5. Free VRAM below the floor (12 GiB) only warns; the ComfyUI process is released after the job.
6. A 4.0 job still runs and is unchanged.
Then set `QUALIFICATION_STATUS` to the real result in a new profile version (never edit v1).

## Picture editing (IMG-IDEOGRAM46-EDIT)
- Profile v3 has the one mode `single_reference_edit`; v2 stays the version a model name gets, so text-to-image is unchanged.
- Review has a check box beside Klein's; the phone has a third way in Edit prompt. One picture, one job, frozen by name, SHA-256
  and size. Sides 256 to 1536 pixels and at most 1.18 megapixels; a missing, changed or too large picture is refused before the queue.
- The instruction always goes through the prompt writer with the picture attached, as in the trial's edits.
- The Snapback node (it puts unchanged parts of the source back) is used only when ComfyUI lists it; the manifest says `snapback`
  true or false. With it the output has the source's size, without it each side is rounded down to a multiple of 32.

## Left over
- GPU check of the picture edit (below): one edit with Snapback on. The trial's edits were all 1024x1024.
- LoRA for 4.6 (v2 has one slot): a GPU picture with an Ideogram 4 LoRA beside the same seed without it is still to be made.
- Sizes beyond the four tried (a `SizeRange` in a later version).

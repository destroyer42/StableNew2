# TURBO-NEGATIVE: a negative prompt for Qwen-Image 2.1 Turbo and Z-Image Turbo on the managed ComfyUI

Status: open

The node and the comparison harness are in the PR; nothing has run on a GPU, and the node has not been loaded by a real
ComfyUI yet. The app does not use the node: no profile, graph, default or picker changed.

Both models run at CFG 1, where a negative prompt has no effect. Klein 4B has one through ComfyUI's core `NAGuidance`
(KLEIN-COMFY-2), but that node hangs on a patch point (`attn1_output_patch`) that these two models never call, so there it
would do nothing and say nothing.

## The node

`comfy_nodes/stablenew/stablenew_attention_guidance.py`: `StableNewAttentionGuidance` (model, positive, negative, strength
4.0, alpha 0.5, tau 1.5) and `StableNewAttentionGuidanceReport`, which puts the counts into the prompt history. Strength 4.0
is what the core node calls scale 5.0. Same method (normalized attention guidance), another hook: `optimized_attention_override`,
which every attention call passes through.

Findings from the ComfyUI 0.48.2 source (read only):

- Qwen 2.1 (`comfy/ldm/qwen_image21/model.py`): text is drawn first in a causal call of its own, then the picture attends to
  text and picture. `QwenImage21Cache` keeps only text keys and values, one row per half in batch order, and text never sees
  the picture, so the cache cannot hand over the wrong half.
- Z-Image (`comfy/ldm/lumina/model.py`, `NextDiT`): text and picture are padded to a multiple of 32, refined apart and then
  drawn together; the node guides the picture tokens of the joint layers only.
- ComfyUI batches the two halves only when their texts are equally long. The node therefore takes both conditionings, pads the
  shorter one and hides the padding from every other token. A negative longer than the prompt pads the prompt, which moves the
  picture's position a little; the report says so (`positive_padded`).
- ComfyUI also draws the halves apart when free VRAM is too low for a batch of two. The node then stops the job with that
  reason. It does the same when it was not applied in every layer. It is never silent.

## The comparison (GPU; the application must be closed)

Three arms with the same prompt and seed in a set: `today`; `guided` (the node); `cfg` (true CFG 2.0 for the first four steps
through the core `CFGOverride`, then CFG 1). The first steps settle bodies and limbs, a high CFG later burns the colours of a
distilled model, and four extra evaluations cost half of doubling them all. Eight prompts of clothed adults (hands, crossed
limbs, two people, full body), one short anatomy negative, every order of the arms used, one warm-up thrown away.

Z-Image has no ComfyUI graph in the app; the harness draws it with the app's Forge recipe (Euler, Beta, 9 steps, CFG 1, shift 9).

```
python -m tools.qualification.turbo_negative plan --root DIR --model qwen-turbo
python -m tools.qualification.turbo_negative run --root DIR --model qwen-turbo --approved-plan-sha256 DIGEST
python -m tools.qualification.turbo_negative collect --root DIR --model qwen-turbo
python -m tools.qualification.turbo_negative build-sitting --root DIR --model qwen-turbo --register --prepared
python -m tools.qualification.turbo_negative verdict --root DIR --model qwen-turbo
```

The same with `--model zimage-turbo`. `--model qwen-20b` draws three pictures at CFG 4 to look at beside them; they are in no
sitting. A file named `stop` in `DIR/MODEL` ends a run. `collect` prints seconds (whole job, and sampling alone without the model
load), the VRAM peak per arm, and every picture a method did not change; the sitting is refused while there is one.

Pass, per model and arm, fixed before the run and part of the digest: a body fault in at least 3 fewer of the 8 pictures than
`today`; the picture rated at least as high as `today` in at least 6 of 8 sets; at most 15 s more a picture.
`too_few_faults_today` means the prompts showed too few faults to judge anything: the result is then "not shown", not "no gain".
"No gain" also needs a second value of the main setting; this plan has one (strength 4.0, CFG 2.0).

## After a pass

- Qwen: a new profile version with the node in its graph, the negative field opened, and the global negative words applied, as
  for Klein.
- Z-Image: goes with its ComfyUI leg.

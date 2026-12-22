# KLEIN-COMFY-2: negative prompts for FLUX.2 Klein 4B on the managed ComfyUI (NAG)

Status: open

Code is in the PR; the blind sitting has not run.

Klein runs at CFG 1, where a negative prompt has no effect, so profile version 1 refuses one. Version 2 applies it with
ComfyUI's core `NAGuidance` node. Version 1, its graph 1.0.0 and the graph's hash are unchanged, and selecting the model
still gives version 1. Forge stays the default.

## What is in it

- Profile version 2 (`KLEIN_COMFY_PROFILE_V2` in `src/image_backends/comfy_klein_profile.py`): same model identity, reached
  only by an explicit `model_profile` reference with `"version": 2` in the image options.
- Graph 1.1.0 (`comfy_klein_graphs.py`): used only when there is a negative text. It adds a second `CLIPTextEncode`,
  `NAGuidance` (scale 5.0, alpha 0.5, tau 1.5: the node's defaults) and `CFGGuider` at CFG 1 in place of `BasicGuider`.
  Without a negative text, version 2 sends the 1.0.0 graph.
- The receipt names the negative text, the graph that was sent and the NAG settings; the job record holds the profile
  version and the negative text. A ComfyUI without `NAGuidance` or `CFGGuider` stops the job with the missing node's name.

## Findings from the ComfyUI 0.48.2 source (read only)

- NAG compares the positive and the negative half of one batch. `BasicGuider` has no negative half, so NAG behind it does
  nothing and reports nothing. `CFGGuider` at CFG 1 works: the node turns off ComfyUI's skip of the negative half.
- NAG also does nothing when ComfyUI runs the halves apart. That happens when the texts differ in length (both are padded
  to 512 tokens, so version 2 limits each text to 1,800 characters when a negative is used) or when free VRAM is too low
  for a batch of two. The second case cannot be seen in a job; the harness compares the pictures of each pair.

## Sitting (GPU; the application must be closed)

One phase of 17 pictures, about 13 minutes: a warm-up that is thrown away, then 8 people-free pairs in ABBA order with the
same seed within a pair.

```
python -m tools.qualification.klein_comfy nag-plan --root DIR
python -m tools.qualification.klein_comfy nag-run --root DIR --approved-plan-sha256 DIGEST
python -m tools.qualification.klein_comfy nag-collect --root DIR
python -m tools.qualification.klein_comfy nag-build-sitting --root DIR --register
python -m tools.qualification.klein_comfy nag-verdict --root DIR
```

`nag-collect` prints seconds and VRAM peak per arm and names pairs where NAG changed nothing; the sitting is refused while
there is one. Each pair asks where the unwanted thing is seen and which picture is better. Pass: the unwanted thing shows in
at least 3 fewer of the 8 pictures with NAG, and the NAG picture is better or the same in at least 6 of 8.
`too_few_without_nag` in the verdict means the prompts showed the thing too rarely to judge NAG.

## Left over

Making version 2 the normal choice after a pass, with the negative prompt field opened in the forms.

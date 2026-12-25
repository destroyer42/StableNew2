# Face pass: ComfyUI against Forge (COMFY-FACEPASS part 6)

A test harness for section 9 of `docs/work_packages/COMFY-FACEPASS_design.md`. It changes nothing in the app.
The commands are in the docstring of `__main__.py`.

## Needed before a run

- The two converted detector files (the app's detector check must pass), and an SDXL model registry on this PC.
- A folder of stored pictures made by txt2img alone that record their sampler, steps and size, and a settings file with the pass settings as the adetailer stage takes them
  (`enable_face_pass`, `enable_hands_pass` and at least `adetailer_steps`, `adetailer_denoise`,
  `adetailer_hands_steps`, `adetailer_hands_denoise`).
- A Forge launch profile (`command`, `working_dir`, `env_overrides`, `endpoint`) of a Forge with the app's companion.
- The app closed and both engines stopped. The run refuses otherwise and leaves both stopped.

## The Klein trial (KLEIN-FACE-PASS)

`plan --klein-cases` takes a list of pictures to make (`id`, `prompt`, `seed`, `width`, `height`, perhaps
`negative_prompt`; a LoRA is a tag in the prompt). Each is made without the pass and once per arm (`klein.ARMS`) on ComfyUI;
all other commands are the same. It needs the two detector files and Klein's three files. `--forge-profile` is still asked for:
only its `endpoint` is read, to see that Forge is stopped.

## Choices made where the design is silent

- A face of 5% of the picture or more is large, a smaller one small. Two or more faces win over hands; hands "in clear
  view" are one hand with a score of 0.5 and 1% of the picture.
- A picture uses the character LoRA rule when its prompt has a tag named with `--character-lora`.
- Mask check: on at least 23 of 24 pictures the same number of masks, and there every mask has a partner overlapping
  0.95 or more (the stricter reading).
- Black check: no mask may have 30% more black pixels after the pass than before it (a NaN redraw is saved as black).
- "Broken" is asked as none, A, B or both, because the rule counts broken pictures per engine.
- The pictures of each group are split over the two halves; a pass that finds no mask keeps the input as its result.
- A job that does not complete stops the run; the same command carries on and tries it again.

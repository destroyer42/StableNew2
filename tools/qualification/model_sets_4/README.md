# Four model sets of 22 December 2026 (MODEL-SETS-4)

A test harness, not product work: nothing goes into the app, no default changes and nothing downloads. Roadmap rows:
QWEN21-TEXTURE-VAE, QWEN20-LIGHTNING-8, ZIMAGE-CONTROL-LITE, WAN-ORBIT-LORA.

| Test | Arms | Jobs | Rated as |
|---|---|---|---|
| `vae` | Qwen-Image 2.1: one sampled latent through the normal and the texture-fix VAE | 8 | 8 pairs |
| `lightning` | Qwen-Image 20B: 20 steps at CFG 4, or 8 steps at CFG 1 and shift 3 with the LoRA | 16 | 8 pairs |
| `control` | Z-Image Turbo, 8 steps: no control, strength 0.65, strength 1.0 | 24 | 24 pictures; the pose is measured |
| `orbit` | Wan 2.2 A14B, plain 2+2 steps, with or without the orbit LoRA pair | 8 | 8 clips |

The pass rule of each test is in `plan.py` (`RULES`), is printed by `plan` and is part of the plan's digest.

## Choices

- Arms of one case run one after the other with one seed, and the arm that goes first changes. After each start of ComfyUI one
  warm-up is made and discarded.
- Loading and sampling are told apart by the step messages of ComfyUI's progress socket. When steps are missed the row
  says `null`; it never guesses.
- The Lightning page gives CFG, shift and sampler only for V1.0 of the LoRA; they are used for V2.0. The LoRA's makers warn of a
  grid on a plainly converted fp8 base file, which the installed one is. So the sitting asks about a grid, and `score` measures one.
- The page of the control file gives 8 steps and a strength of 0.65 to 1.00. Sampler, scheduler, shift and CFG are the app's.
- The page of the orbit LoRA gives the trigger `orbit 360` and no direction, strength or step count. The prompt says "to the
  left", the strength is 1.0, and the sitting asks which way the camera went.
- `model_patches` is added to the harness's private copy of the model path config only.

## Use

See the docstring of `__main__.py`. Pause and close the app before `run`, start with `--canary`, and look at every picture before
`sitting`. A stopped run is started again with the same command. For one more control strength plan a new root with
`plan --test control --strengths 0.8`.

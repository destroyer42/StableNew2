# Gap experiments, 22 December 2026

Nineteen questions the records could not answer, ranked by how many jobs the answer affects, how cheap it is to run and what
it unblocks. Each was checked against main and the run reports on 22 December before it was planned. The rows are in
[the roadmap](../ROADMAP.md), section "Gap experiments". Tests on the older run list
([settings-only tests](settings_only_tests.md)) are not repeated here.

| # | Question | Found on 22 December | What is left | Row |
|---|---|---|---|---|
| 1 | SDXL: which sampler, scheduler and step count | No controlled comparison exists | Euler a against DPM++ 2M, Karras against Exponential, 24 against 35 steps, one factor at a time; then Pony and Illustrious | EXP-SDXL-SETTINGS |
| 2 | SDXL: does the upscale help | Nine presets name `4x-UltraSharpV2`, which is not installed; `4xUltrasharp_4xUltrasharpV10` is | An on/off pair with the installed one; the presets | EXP-SDXL-SETTINGS, PRESET-UPSCALER-NAME |
| 3 | SDXL: is `sdxl_vae` the fp16-fix build | Its SHA-256 starts `63aeecb90f`: it looks like the original build; a separate fp16-fix file is installed | Confirm both hashes; compare checkpoint VAE, `sdxl_vae` and the fix | EXP-SDXL-SETTINGS |
| 4 | SDXL: hires fix at 1.5x, Latent, 12 steps | Never run on the GPU | Denoise 0.3 against 0.5 | EXP-SDXL-SETTINGS |
| 5 | Wan A14B: which helper LoRA and strength | Both sittings are rated: every helper beat none (9 of 9); strength 0.90 came first in 5 of 9; order and pair against single inconclusive | 0.90 against 0.40 on new seeds | EXP-WAN-SETTINGS |
| 6 | Do ComfyUI pictures match Forge | The Klein parity sitting is rated; the first SDXL comparison ran on 22 December and its sitting is open (warm: Forge 11.6 s, ComfyUI 16.7 s) | Klein Beta against Flux2Scheduler, unless the rated sitting answers it; SDXL with a mapped sampler | EXP-COMFY-PARITY |
| 7 | Which finishing pass is worth its time | Rated 22 December, one clip: RelayVSR and SeedVR2 tie, FILM and RIFE tie, Deflicker on and off tie. SeedVR2 took 143 s, RelayVSR 21 s | RIFE against the native clip; the owner's choice of what to keep | EXP-WAN-SETTINGS, FINISH-PICK |
| 8 | Wan A14B: three-pass against the 4-step default; SVI at CFG 1.0 against 1.5 | Three-pass 1.6.0 and 1.13.0 never ran | Both comparisons | EXP-WAN-SETTINGS, MOTION-AB-TRIALS |
| 9 | Z-Image: the true 2048 upscale, and host RAM with bf16 | The 2048 output was never run again | One FP8 job, then one bf16 job with a free-RAM stop | EXP-ZIMAGE-RAM |
| 10 | Z-Image: does the face pass send shift 9.0 | Ten jobs with the face pass ran on 22 December | Read the shift from their request records; run a job only if it was not recorded | EXP-ZIMAGE-RAM |
| 11 | LTX-2.5: does the LoRA slot work | It loads and changes the clip; at 1.0 the rating found no gain | One pair at 0.5, measured only | EXP-LTX25-SETTINGS |
| 12 | SDXL: 5 to 8 LoRAs and negative weights on Forge | Only one LoRA was tried on its own | Load check, seconds and VRAM | EXP-SDXL-SETTINGS |
| 13 | Qwen-Image 20B: 40 steps against 20 | Only 20 has run | Pairs and seconds | EXP-QWEN20-STEPS |
| 14 | Z-Image with two LoRAs on 64 GB | Free RAM fell from 29 to 17 GB over ten jobs without LoRAs | Free RAM per job over five jobs | EXP-ZIMAGE-RAM |
| 15 | SDXL: the character LoRA in the face pass | LORA-ID-06 passed, so nothing blocks this now | In the pass against out of it | EXP-SDXL-SETTINGS |
| 16 | FLUX.1, Klein, Qwen-Image, Ideogram: Forge extras upscale | Their profiles allow txt2img only; the extras upscale loads no checkpoint | Code: new profile versions | FORGE-EXTRAS-FAMILIES |
| 17 | Animate-2 with SeedVR2, RelayVSR, FILM and Deflicker | Its workflows save a video, and the passes need frames | Code: a workflow version that saves frames | ANIMATE2-FRAMES-OUT |
| 18 | PC LoRA picker: full weight range | The slider stops at 1.5 (`src/gui/widgets/lora_picker_panel.py`) | Code: use the family's own limits | LORA-PICKER-RANGE |
| 19 | LTX-2.5: a fast recipe with the turbo distill LoRA | The files are on disk; no workflow version uses them | A trial with a test graph; code only if it wins | LTX25-TURBO-DISTILL, LTX25-TURBO-VERSION |

## Order on the GPU

Runs that end in a number come before runs that end in a sitting, and at most three sittings of this list are open at once:

1. EXP-ZIMAGE-RAM, then the LoRA load check of EXP-SDXL-SETTINGS.
2. The sittings of EXP-SDXL-SETTINGS: sampler, scheduler and steps first, because SDXL is the most used family.
3. EXP-QWEN20-STEPS.
4. LTX25-TURBO-DISTILL and EXP-LTX25-SETTINGS, once no LTX job asks for a licence confirmation.
5. EXP-WAN-SETTINGS.
6. EXP-COMFY-PARITY.

A comparison interleaves its arms, throws the warm-up run away, times load and sampling apart, and counts as a win only when the
difference is larger than the spread inside one arm. No run changes a default: that is its own pull request and waits for the
owner.

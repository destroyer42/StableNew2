# WAN-GHOST-CAUSE: our three-pass and SVI graphs against their references

Status: open
Date: 2026-12-23. Desk check, no GPU run. Next action: run the three pairs in section 4, then decide the 1.6.0 defaults.

## 0. Answer

- **No bug in the graphs.** In the graphs that were sent, noise is added once, every hand-over is at the same noise level
  and step number, and shift, sampler and scheduler agree between passes.
- **Three-pass (1.6.0, 1.8.0, 1.9.0, 1.13.0): two likely causes, both in the default step numbers.** The high-noise expert runs one
  step too long, so the low-noise expert starts at noise 0.715; every reference we found hands over at 0.833 to 0.893. And the pass without the speed LoRA covers in
  2 steps a stretch of noise that a normal 20-step run covers in about 7.
- **SVI (1.0.0 to 1.3.0): a different cause.** Its hand-over is right (0.833). The authors use 6 steps (3 + 3), shift 8 and
  another sampler with the half-strength speed LoRA; we use 4 steps, shift 5, Euler. Likely, not shown.
- The 4-step default matches its reference exactly and stays as it is.

## 1. Noise levels per step

ComfyUI `simple` scheduler at shift 5; 1 is pure noise. "H" is the high-noise expert, "L" the low-noise one, "+" with the speed LoRA.

| Setup | Evaluated at | H to L at |
|---|---|---|
| Ours, 4 steps (1.0.0) | H+ 1.0, 0.938; L+ 0.833, 0.625 | 0.833 |
| Ours, three-pass default (6 steps, 2/2/2) | H 1.0, 0.962 (CFG 3); H+ 0.909, **0.833**; L+ 0.715, 0.501 | **0.715** |
| Same, "Switch to low-noise at step" = 3 | H 1.0, 0.962; H+ 0.909; L+ 0.833, 0.715, 0.501 | 0.833 |
| Ours, SVI | H+ 1.0, 0.938; L+ 0.833, 0.625 | 0.833 |
| Speed LoRA reference [R1, R2] | H+ 1.0, 0.9375; L+ 0.8333, 0.625 | 0.833 |
| TripleKSampler example (8 steps, start 1) [R3] | H, 3 steps from 1.0 to 0.972 (CFG 3.5); H+ 0.972, 0.938; L+ 0.893 and below | 0.893 |
| Wan 2.2 without speed LoRA [R4] | H while noise is 0.900 or more, then L | 0.900 |

## 2. Side by side

"Ghosting?" says whether the difference can cause it. Marks: shown, likely, unlikely, not checked.

### Three-pass

| Setting | Ours | Reference | Same? | Ghosting? |
|---|---|---|---|---|
| Hand-over to the low-noise expert | step 4 of 6, noise 0.715 | 0.833 [R1, R2]; first step under 0.900 [R3, R4] | **different** | **likely**: the high expert works on noise it was not trained for, and the low expert, which settles outlines, skips the step where it would resolve two poses |
| First pass, resolution | 2 steps for 1.0 to 0.909 | 3 steps for 1.0 to 0.972 (schedule of at least 20 steps) [R3] | **different** | **likely**: large steps with an undistilled model average several positions; the later passes keep both |
| First pass, CFG | 3.0 | 3.5 [R3, R4]; "free to increase", 3 in one example [F1] | close | unlikely by itself; it adds to the row above |
| Later passes, CFG | 1.0 | 1.0 [R1, R2, R3] | same | no |
| Noise at hand-overs | added once, leftover passed on twice | same [R2, two-pass] | same | no |
| Sampler, scheduler, shift | euler, simple, 5.0 on all passes | same [R1 (shift), R2, R3] | same | no |
| Speed LoRAs | rank-64 1022, 1.0 on each expert, none on pass 1 | 1.0 on each [R1]; none on pass 1 [R3] | same | no |
| Seed | one seed; only pass 1 uses it | one seed [R3] | same | no |

F1 describes two such splits with more steps ("6+6": 2 without, 4 with, 6 low). It names no shift, sampler or boundary and
calls itself unfinished; it is a forum-level source and the origin of our 2/2/2 layout.

### SVI 2.0

| Setting | Ours | Reference [R5] | Same? | Ghosting? |
|---|---|---|---|---|
| Steps | 4 (2 + 2) | 6 (3 + 3) | **different** | **likely**: the high expert has its speed LoRA at half strength, so it is only partly distilled and needs smaller steps |
| Shift | 5 | 8 | **different** | not checked; at 6 steps it moves the hand-over to 0.889 |
| Sampler | euler | dpm++_sde (adds fresh noise each step) | **different** | not checked; fresh noise can repair an early double outline |
| Speed LoRA files | rank-64 1022 | Wan2.2-Lightning I2V (Seko V1) | **different** | unlikely; 1022 is clean in the 4-step default |
| Speed LoRA strength | 0.5 high, 1.0 low | 0.5 high, 1.0 low [R6] | same | no |
| SVI LoRA strength | 1.0 on each | 1.0 on each | same | no |
| CFG | 1.5 (1.2.0: 1.0) | 2 for clips 1 and 2, 1.5 for clips 3 and 4; 1 to 2 recommended | in range | unlikely: ghosting at both of our values |
| Picture shape | portrait was tested | 832x480; the authors warn that portrait shapes "snap back" to the reference picture [R7] | **different** | possible: a pull back to the start pose looks like a see-through limb; not checked |
| Reference picture | repeated in every padding frame, start frame marked as given | same | same | authors' known issue: "the reference frame reappearing" [R6] |
| Carry between clips | last frame; the 1 repeated frame is cut, no blend | last frame; 1 overlap frame, cut, no blend | same | no, and the rated clips were single clips |
| Previous latents | none | none (only SVI 2.0 Pro uses them) | same | no |

## 3. The from-behind clips

The GPU comparison had the fault in 3 of 3 clips with the three-pass default, 0 of 2 with 4 steps and 0 of 3 with 20 steps
without speed LoRAs. That fits both three-pass causes: only the faulty setup hands over at 0.715, and only it has the
coarse first pass. They changed together, so the test cannot say which one it is. A large turn is also the hardest case for both.
The same cause can therefore explain the ghosting and the from-behind fault. It cannot explain SVI, which hands over at 0.833.

Also checked: the log's "lora key not loaded" lines are 290 image-embedding keys in the low-noise speed LoRA, for layers
Wan 2.2 does not have, and 41 modulation keys (`diff_m`) in the high-noise one, which ComfyUI does not read. The 4-step
default has the same lines and is clean: unlikely as a cause.

## 4. Pairs to test

Each changes one thing, same seeds, 81 frames, rotated order, one warm-up thrown away.

| Pair | A | B | Clips |
|---|---|---|---|
| 1 | 1.6.0 defaults | "Switch to low-noise at step" 3 instead of 4 (an existing control) | 4 + 4 |
| 2 | 1.6.0 defaults (the same clips) | first pass 18-step schedule, steps 0 to 6 (same noise span, 6 steps instead of 2) | 4 |
| 3 | SVI 1.0.0 | 6 steps, 3 + 3 (hand-over stays at 0.833) | 4 + 4 |

If pair 1 is clean, only the default of 1.6.0's successor needs to change. If only pair 2 is clean, the graph needs a separate
step count for the first pass. If pair 3 still ghosts, try shift 8, then the sampler, then a landscape picture.

## 5. Sources (read 2026-12-23)

- **R1** LightX2V `configs/distill/wan22/wan_moe_i2v_distill_with_lora.json` (branch main): 4 steps, boundary step 2,
  timesteps 1000/750/500/250, shift 5, both 1022 LoRAs at 1.0.
  <https://github.com/ModelTC/LightX2V/blob/main/configs/distill/wan22/wan_moe_i2v_distill_with_lora.json>
- **R2** lightx2v workflows: `wan2.2_i2v_scale_fp8_comfyui_with_lora.json` (sigmas 1.0, 0.9375, 0.8333, 0.625, 0; split 2; CFG 1; euler)
  <https://huggingface.co/lightx2v/Wan2.2-Distill-Loras>, and the Seko V1 native ComfyUI workflow (shift 5, noise and step settings per
  pass) <https://huggingface.co/lightx2v/Wan2.2-Lightning>
- **R3** ComfyUI-TripleKSampler at `b35509c84` (2025-11-15), README, `example_workflows/i2v_simple.json`, `shared/alignment.py`,
  `shared/strategies.py`. A published node for this method, not by the LoRA authors, who publish no three-pass workflow that we found.
  <https://github.com/VraethrDalkr/ComfyUI-TripleKSampler>
- **R4** Wan 2.2 `wan/configs/wan_i2v_A14B.py`: 40 steps, shift 5, boundary 0.900, CFG 3.5.
  <https://github.com/Wan-Video/Wan2.2>
- **R5** Stable Video Infinity, branch `svi_wan22` at `bab066229` (2025-12-27), `comfyui_workflow/SVI-Wan22-1210-4-Clips.json`.
  <https://github.com/vita-epfl/Stable-Video-Infinity/tree/svi_wan22>
- **R6** same repository, `docs/svi/comfyui.md` (note of 10 December 2025).
- **R7** same repository, `docs/svi/tips.md` (items 1 and 3).
- **F1** (forum post) Civitai article 33809, August 2026, read through the civarchive.com copy.

## 6. Not checked

No clip was made for this check. The node defaults behind R3 were read from the source, not run. R5 uses another node pack (WanVideoWrapper), whose
sampler and scheduler are not identical to stock ComfyUI. That the SVI LoRA attaches fully was proven earlier on the
CPU (400 of 400 per expert), not read from the log of the rated run.

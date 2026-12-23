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
| 11 | LTX-2.5: does the LoRA slot work | It loads and changes the clip; one real pair at 0.8 (not 1.0, as first recorded) showed no gain | One pair at 0.5, measured only; a fair comparison | EXP-LTX25-SETTINGS, LTX25-LORA-FAIR |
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

## Second looks, 23 December 2026

A review of about 70 experiments, pilots and tests from 20 November to 23 December, asked for by the owner: where did we
stop too soon. About 30 were closed, parked or left unfinished before they had a fair test. The rows are in
[the roadmap](../ROADMAP.md), the two "Second looks" sections. The full report with the evidence is on the PC:
`qual/deep-dives/2026-12-23_gave-up-too-soon.md`. Questions that were never asked at all are the list above.

### Why tests stopped too soon

| # | Fault | Examples |
|---|---|---|
| 1 | The test cannot fail: today's way already scores full marks | LORA-ID-07 and 07b, CHAR-VIEWS-TEST (12 of 12 both arms), VIDEO-09B (4 of 4 both), PromptRelay, MAGREF identity |
| 2 | One try at the default setting | MAGREF, torch.compile, Wan-Move (only the grid arm judged), Time-to-Move, the LTX LoRA, camera words |
| 3 | Built, then not run or not rated | The hand follow-ups of 16 November, the Qwen downloads of 22 December, the camera tools of VIDEO-11 |
| 4 | A win was not used | InstantID and its colour fix (rated 7 December, never written up), single-point Wan-Move, stick-figure drivers, three-pass motion, SDXL on ComfyUI |
| 5 | The record says the wrong thing | "no gain at 1.0" (ran at 0.8), "none completed" (27 and 18 did) |

### The closing rule (row EXP-CLOSE-RULE)

An experiment is closed as "no gain" only when all three hold: today's way failed on at least a third of the test cases; the
main setting was tried at two values or more; the record lists what was not varied. Otherwise the verdict is "not shown",
the row stays open and names its next angle. The comparison rule of the gap experiments still applies, and no run changes a
default.

### What ran, and the next angle

| Row | What ran | Why it was not a fair test | Next angle |
|---|---|---|---|
| WAN-LORA-FAULT, -HARD-CASES, -RETRAIN | One training (720 steps, 28 clips at 384x512x17, low-noise expert only); ratings of 8 and 24 clips | The clips without the LoRA already kept the person. Seen 23 December: in the from-behind case the no-LoRA clips have the same box and flashing at the same seed, and a LoRA clip differs from its no-LoRA twin by only 1 to 2.5% of the pixel range | Find the fault with no LoRA; make the LoRA change the clip (both experts, higher strength); rate on hard cases; only then train again |
| CHAR-VIEWS-RETEST | 24 clips, 12 pairs | The rule needed 3 more "yes" than an arm with 12 of 12; preference was 4 for the pack, 0 for the front, 8 either | Hard cases and two-shot storyboards; a rule that can pass |
| FACEPASS-HARD-CASES | 4 pairs, denoise 0.3, one seed | All 8 clips were fine; the LoRA arm never ran | Clips with small or far faces and deleted clips; denoise 0.3, 0.45, 0.6; the LoRA arm |
| INSTANTID-USE | Won the identity screen, 12 of 12; colour too strong in 12 of 12 (measured) | Corrected 23 December: the colour check ran and was rated on 7 December. CFG 4.5, adapter 0.6, keypoints 0.7 ending at 0.6: colour natural 4 of 4, kept 4 of 4 (old settings 0 of 4 and 2 of 4); CFG is the cause. Never written up or used; no screen can start InstantID | Write it up, set those values, then the identity controls on PC and phone |
| MAGREF-TWO-PEOPLE | 4 cases against A14B, identity 4 of 4 both | Untuned (30 steps, about 1,390 s a clip), mask ignored, canvas unused; its two-person test passed on one clip | Only what A14B cannot do: two people, a person and an object |
| MOVE-SINGLE-POINT | MOVE-B and MOVE-B2, both failed | Only the grid arm was judged; single point followed in 9 of 12 and 9 of 11 and matched A14B on looks; VRAM over by 107 and 155 MiB | Judge single point; bring memory under the line; find why repeats differ |
| VIDEO-10B-BACKGROUND | 12 clips at default clocks; followed 12 of 12 | Backgrounds damaged; four named fixes not tried; the sitting was not registered | Inpaint fill, outpainted edges, background clock, a no-drag control |
| CAMERA-WORDS-A14B | Three prompts, one clip each, on Animate-2 | Animate-2 follows its driver; VIDEO-11 has the camera tools and never ran | VIDEO-11 with plain A14B and camera words as the control |
| PROMPT-RELAY-LONG | 12 pairs at 81 frames, 3.0 against 3.0 | Plain prompts already did every action | Three or more actions and 161 frames, with our own node |
| LONG-CLIP-WINDOWS | RIFLEx on and off alike: loop-free 3 of 6 at 161 frames, 1 of 6 at 241; full loops 0 against 1 and 3 against 4; one seed | The core context windows with `retain_first_frame` never ran | Run that arm |
| Z-IMAGE-TUNE | 803 jobs, 58% kept | The face pass ran at shift 3.5 instead of 9 (stale Forge extension); the 2048 upscale was never rerun after PR 724; Z-Detail-Slider is wrongly refused | A grid of steps, shift and sampler; the face pass again; the 2048 rerun |
| QWEN-FAST-AND-VAE | 20 against 40 steps; 135 to 175 s a picture | The Lightning 8-step LoRA and the texture-fix VAE of 22 December are untested | Test both |
| MODEL-RETRY-AFTER-FIX | Old failures of Klein 9B, Qwen, Z-Image and the Wan Animate prompt workflow | All were set-up faults, none after 26 November; Wan Animate failed 31 times on one launch flag | One job each from the queue |
| IDEOGRAM-FAIR-PAIR | 4.0 nf4 against 4.6 int8: 4.0 kept 4, 4.6 kept 1, ties 3 | Model, precision and engine all differ; 10 s against 214 s; no full-precision run on record | Rate 4.6 at full precision against 4.0 |
| ADETAILER-HANDS-SWEEP | 16 November: the hand pass "did not reliably repair" | Four named follow-ups never ran | Hands on against off, denoise 0.25 against 0.40, 640 against 768, fewer face steps |
| COMFY-SDXL-SPEED | 8 pairs: ComfyUI preferred 6, Forge 2; 16.7 s against 11.6 s | One checkpoint; the gap was not looked into | Find the 5 s, as PR 1200 did for Klein |
| BAKEOFF-CURRENT-RECIPES | 9 models, one recipe each, seed 1 | 15 of 16 neighbouring pairs overlap; recipes changed since (PRs 1196, 1198, 1243) | Rate the unsettled pairs with today's recipes |
| COMPILE-RECOMPILE-CAUSE | A14B, 5 warm clips per arm, 41% slower | The recompile limit was hit: a fault of the run. Its log names the causes: one function shared by layers of different sizes, a LoRA patch key per block, the head layer's type | One fix attempt: compile per block or without the LoRA patched in |
| FINISH-HARD-SOURCES | One clean 624x624 clip, three pairs, three ties, rated on the phone | A clean clip needs no repair | Soft, flickering and dark sources; the enlarged ones also on the PC |
| LTX25-LORA-FAIR | A motion LoRA at 0.8; two pairs with the same seed | One real pair, and the record says 1.0 | 0.5, 0.8 and 1.0, new seeds, a sitting |
| AI-ASSIST-VERDICT | About 23,000 lines; in the kept log of 18 to 23 December, 808 of 810 uses are picture reviews | No owner rating; no count of use; the real-picture test AI-VL-242 never ran | AI-LOOK-AGREEMENT first; 20 rated rewrites; count accepted suggestions |
| LEARNING-DAILY-TEN | 436 real star ratings, none since 15 December | The phone never asks for stars; it wrote 12,505 fixed scores, 4 for keep and 2 for delete | Ten pictures a day in To Rate, stars per category |
| FAVOURITES-FALL | Favourites 324 of 1,326, then 49 of 820, then 7 of 618 | The cause was not looked for | Check the button and the timing first |
| PROMPT-TOOLS-MEASURE | The prompt optimizer and the rewrites of 19 December | No before and after test exists | Ten prompts, old against new, one sitting |
| UNUSED-CAPS-PHONE-REACH | Canny, depth, reference maps, outpaint and InstantID have zero jobs | The phone has no control for most of them | Say per capability whether the phone can start it |

### Closed fairly

Rob agreed on 23 December that these stay closed, approved the closing rule and the order identity, then motion and camera, then picture models, and said yes to one torch.compile fix attempt.

HunyuanVideo (A14B won on motion 8 of 9 at half the time), the 720p distill pair (114 GB), pinned memory (the repeat was
done properly), Fun Pose (Animate-2 won 5 to 0), FaceID Plus v2 reference packs (the edit models replaced them), SVI 2.0
(SVI Pro follows it), the newer distill LoRA (rated: 1022 better 4, tie 2), Klein 9B as the normal model (rated 23
December: the 4B looked better in 4 of 6 and is ten times faster).

# Model catalogue: settings-only tests

Roadmap rows `CAT-RUN-1` to `CAT-RUN-6` point here. Rob gave this list on 21 December 2026. It holds 83 tests that outside
sources call possible or likely and whose cost is settings only, each checked against what the batch inbox could say at main
`fb1568426`: `image_recipe` takes a saved recipe, prompt, negative prompt, seed, size and an img2img source; `video_workflow`
takes prompt, negative, seed, frames, motion and camera presets, smooth, end and mid anchors, a pose video and driver length.
It refuses experimental workflows (they go through an eval suite, whose file carries the opt-in) and LTX-2.5 (the licence
question is Rob's).

Correction to the catalogue: 13 of the 83 are "settings only" for the model, but StableNew's own profile refuses them today, so each needs a new profile or workflow version first (group 6). They are not settings-only here.

Rules for whoever runs these: the idle-GPU rule and AGENTS.md section 5 (empty queue, phone first, one job at a time, tools/queue_control.py before and after), the STATUS.md hold list, no downloads (a missing file or LoRA is reported and waits for Rob's yes), safe-for-work probe inputs only, every result recorded with its job id, time, peak VRAM and RAM. A check proves a feature ran; anything that needs eyes goes to a blind To Rate sitting for Rob. Where MATRIX-M3 has merged, write these as matrix batches instead of one-offs, so results land in the matrix.

## Summary

| Group | Tests |
|---|---|
| Run now through the batch inbox (approved models and workflows) | 10 |
| Run now through an eval suite (experimental workflows; the suite file carries the opt-in) | 11 |
| Run now with a harness or script already in the repo | 14 |
| Rob runs or rates these in the app | 14 |
| Wait for MATRIX-M4 (new video job fields) | 15 |
| Need a profile or workflow version change first | 13 |
| No run needed | 6 |

## 1. Run now through the batch inbox (approved models and workflows)

| # | Model | Feature | Outside says | Test | How |
|---|---|---|---|---|---|
| 2 | SDXL | Negative prompt | possible | Same seed with and without a negative prompt at CFG 6; confirm the picture changes and the negated item disappears. | image_recipe on an SDXL recipe, same seed with and without negative_prompt |
| 4 | Klein 4B | ControlNet | likely | Make an OpenPose map with Forge's preprocessor, send it as the edit reference at 768x1024, 4 steps; check pose is followed on 4 seeds. | image_recipe on the Klein 4B recipe with source = a pose map from the app's OpenPose library (src/conditioning/openpose_library.py) |
| 6 | Klein 9B | Negative prompt | possible | Run base 9B at CFG 4, 20 steps, with and without a negative prompt. Also answers whether the 20 Dec 'no quality gain' trial used base-model settings; if it ran at 4 steps / CFG 1 the verdict should be redone. | needs a saved recipe for Klein Base 9B at CFG 4, 20 steps (unprofiled, runs with a warning) |
| 13 | FLUX.1 schnell | txt2img | possible | Run 5 pictures at 4 steps, 1024x1024; record warm time (should be roughly a fifth of dev's 32 s). | needs a saved FLUX.1 schnell recipe; 5 pictures at 1024 |
| 29 | Z-Image FP8 | Long prompts (1024 tokens) | possible | Send a ~700-token prompt and check whether the tail is honoured. | image_recipe on the Z-Image recipe with a long prompt |
| 30 | Qwen-Image 2.1 | Native 2K (about 4 MP) output | possible | One 2048x2048 picture at 25 steps; record time, VRAM and RAM. | image_recipe with width and height 2048 (warns above listed sizes) |
| 32 | Ideogram 4 | JSON layout control (bounding boxes, palettes, typed text) | possible | Send a caption with two bounding boxes and a 3-colour palette; check placement. | image_recipe with a JSON caption as the prompt (caption v2) |
| 51 | TI2V-5B 720p | RIFE smoothing | possible | Smooth one 720p clip x2 and record seconds (larger frames than any recorded run). | video_workflow on wan22_ti2v_5b_i2v_720p_v1 1.2.0 with smooth true |
| 53 | Animate-2 | RIFE smoothing | possible | Record one Animate-2 run with smoothing on and note smoothing seconds in the ledger. | video_workflow on Animate-2 drive 1.6.0 with smooth true; record the smoothing seconds |
| 78 | Animate-2 | Prompt-controlled camera and background | possible | Same driver and picture, three prompts (low angle, orbit, new location); check camera and background change while motion holds. | video_workflow on Animate-2 drive 1.6.0, one driver and picture, three prompts |

## 2. Run now through an eval suite (experimental workflows; the suite file carries the opt-in)

| # | Model | Feature | Outside says | Test | How |
|---|---|---|---|---|---|
| 39 | A14B default | Driving video | possible | Run the existing Time-to-Move 1.12.0 version once with a cut-and-drag video and mask at 49 frames; check that the dragged object follows. | eval suite arm on A14B 1.12.0 (Time-to-Move); check the suite can carry the drag video and mask, else it waits for MATRIX-M4 |
| 45 | A14B standard | Storyboard / sequence | possible | Run a 2-segment, 17-frame sequence on the standard id. | eval suite with a 2-segment, 17-frame sequence on the standard id |
| 47 | A14B start-end | RIFE smoothing | possible | Smooth one start-end clip x2 and record time. | eval suite arm on the A14B start-end workflow with smoothing on |
| 50 | TI2V-5B 720p | Storyboard / sequence | possible | 2-segment, 17-frame sequence at 720p. | eval suite with a 2-segment, 17-frame sequence on TI2V 720p |
| 56 | Fun Canny | RIFE smoothing | possible | Smooth one 33-frame clip x2. | eval suite arm on Fun Canny 1.1.0 with smoothing on |
| 58 | Fun Pose | RIFE smoothing | possible | Smooth one 33-frame clip x2. | eval suite arm on Fun Pose 1.0.0 with smoothing on |
| 69 | SVI 2.0 | RIFE smoothing | possible | Smooth one 161-frame SVI job x2. | eval suite arm on SVI 1.5.0 with smoothing on |
| 73 | MAGREF | RIFE smoothing | possible | Smooth one MAGREF clip x2. | eval suite arm on MAGREF 1.0.0 with smoothing on |
| 77 | A14B default | Newer lightx2v distill LoRAs (260412) | possible | Blind 6-pair sitting: 1022 vs 260412 LoRAs, motion and likeness. | eval suite arms on A14B 1.7.0 (260412 LoRAs) against the default, then a blind sitting for Rob |
| 80 | Fun Canny | Longer and larger clips (121 frames, 1280x704) | possible | 81 and 121 frames at 480p on 1.3.0: time, VRAM, driver bleed. | eval suite arms on Fun Canny 1.3.0 at 81 and 121 frames |
| 83 | MAGREF | Several reference subjects | possible | Two people from two pictures, 49 frames; check both identities hold. | eval suite arm on MAGREF with two reference pictures; check the suite takes two references |

## 3. Run now with a harness or script already in the repo

| # | Model | Feature | Outside says | Test | How |
|---|---|---|---|---|---|
| 10 | FLUX.1 dev | LoRA | possible | Run the waiting IMG-LORA-GPU-CHECKS script: 1 and 3 LoRAs at 0.8 on the Q4_K_S file, confirm load lines and time cost. | the waiting IMG-LORA-GPU-CHECKS script; needs Rob to name or approve a FLUX.1 LoRA file |
| 16 | FLUX.1 schnell | LoRA | likely | Load one FLUX.1 LoRA at 0.8 on schnell, same seed with/without. | same script on schnell (after row 13) |
| 18 | Qwen-Image 2.1 | LoRA | possible | GPU-check the built path with one 2.1 style LoRA at 0.8, then 3 chained; also fix the refusal of metadata 'base_model: Qwen/Qwen-Image-2.1'. | IMG-LORA-GPU-CHECKS on Qwen-Image 2.1; needs a 2.1 LoRA file Rob names or approves |
| 20 | Qwen-Image 2.1 Turbo | LoRA | possible | One 2.1 style LoRA at 0.8 on the Turbo file, 8 steps, with/without. | same on 2.1 Turbo |
| 21 | Qwen-Image 20B | LoRA | possible | GPU-check one 20B LoRA at 0.8; see the Lightning row for the speed-up. | same on Qwen-Image 20B |
| 22 | Ideogram 4 | LoRA | possible | Fix the Diffusers/ComfyUI ownership failure, then run the waiting GPU check with one Ideogram 4 LoRA at 0.8. | needs the Diffusers and ComfyUI ownership fix first (code), then the script |
| 23 | Ideogram 4.6 | txt2img | possible | Run IMG-IDEOGRAM46-CHECK: 5 pictures in the app at 1024 and one at 1536; confirm scheduler values match the published ones and record warm time. | IMG-IDEOGRAM46-CHECK in the app (files installed; needs the ComfyUI paths step) |
| 24 | Qwen-Edit 2511 | txt2img | likely | One prompt with no input image in the harness; see if the result is usable. | ident_screen harness, Q1 graph with no input picture |
| 25 | Qwen-Edit 2511 | ControlNet | likely | Q2 harness: image 1 = person, image 2 = OpenPose map, prompt 'pose the person as in image 2'; 4 steps with Lightning. | ident_screen harness, Q2 graph: person plus an OpenPose map |
| 26 | Qwen-Edit 2511 | Negative prompt | likely | One edit without Lightning at CFG 4 with a negative prompt; compare with Q1 and time it. | ident_screen harness without Lightning at CFG 4 with a negative |
| 27 | SDXL | ControlNet Canny / Depth (GPU run) | possible | Run one Canny and one Depth job with the installed models; close ledger IMG-Q2 canny/depth. | done 21 December: CNET-SDXL-QUAL run and rated, 0.5 worked best (default change: PR 1115); do not repeat |
| 35 | Qwen-Edit 2511 | Multi-image fusion and material/product edits | possible | Two people from separate photos into one scene at 4 steps. | ident_screen harness, Q2 graph with two people |
| 75 | A14B default | 720p output | possible | Three 81-frame 720x1280 clips: time, peak VRAM, RAM low, and a blind compare with 480p plus SeedVR2. | the GPU-BATCH-1208 batch-only 720x1280 candidate workflow, three clips, then a blind compare |
| 31 | Qwen-Image 2.1 | Forge Neo backend (warm runs) | likely | Load qwen_image_2.1_int8_convrot in Forge Neo by hand and time a second (warm) picture. | by hand in Forge Neo outside StableNew; only a timing question |

## 4. Rob runs or rates these in the app

| # | Model | Feature | Outside says | Test | How |
|---|---|---|---|---|---|
| 1 | SDXL | Inpaint / outpaint | possible | Run the existing masked-inpaint and outpaint paths once each on the GPU (face swap-in region, 256 px canvas extend) and rate seams. | Rob in Review (mask editing and outpaint are built there), or unattended once MATRIX-M6 lands |
| 7 | Z-Image FP8 | Inpaint / outpaint | possible | Run the built masked-edit and outpaint paths once each on GPU at denoise 0.6; rate seams. This is a never-run built feature. | as row 1, Z-Image FP8 |
| 8 | Z-Image BF16 | Inpaint / outpaint | possible | Run the built masked-edit and outpaint paths once each on GPU at denoise 0.6; rate seams. This is a never-run built feature. | as row 1, Z-Image BF16 |
| 36 | SVD XT | Image to video | possible | Run one 25-frame SVD XT clip at the default size with decode chunk 2, record wall time and peak VRAM in the ledger. | SVD is not a batch workflow: Make Video form on the PC |
| 37 | SVD XT | RIFE smoothing | possible | Smooth one 25-frame SVD clip x4 and record the smoothing seconds. | same clip, smoothing x4 |
| 38 | SVD XT | SeedVR2 upscale | possible | Upscale one 25-frame SVD clip 2x with the 3B int8 model and record time and peak VRAM. | same clip, SeedVR2 on |
| 64 | LTX-2.5 | Storyboard / sequence | possible | One 2-take storyboard on LTX-2.5; separately one prompt that asks for two shots in a single clip. | LTX-2.5 asks the licence question on every Queue, so Rob queues it; one 2-take storyboard |
| 65 | LTX-2.5 | RIFE smoothing | possible | Smooth one 121-frame clip x2; compare with a native 50 fps run if the workflow exposes frame rate. | Rob queues one LTX-2.5 clip with smoothing on |
| 66 | LTX-2.5 | SeedVR2 upscale | likely | Upscale a 49-frame 768x1344 clip with SeedVR2 3B; record peak VRAM and time. | Rob queues one LTX-2.5 clip with SeedVR2 on (watch VRAM) |
| 67 | LTX-2.5 start-end | RIFE smoothing | possible | Smooth one start-end clip x2. | Rob queues one LTX start-end clip with smoothing on |
| 68 | LTX-2.5 start-end | SeedVR2 upscale | likely | Covered by the LTX-2.5 upscale test. | covered by row 66 |
| 81 | LTX-2.5 | Audio with video | possible | Run the audio workflow once at 49 frames with a prompt that names a sound; confirm the file has an audio track. | Rob queues the audio workflow once at 49 frames |
| 82 | LTX-2.5 | Multishot in one generation | possible | One 121-frame clip whose prompt describes two shots; check for a clean cut and same person. | Rob queues one 121-frame clip whose prompt asks for two shots |
| 76 | A14B default | Long clips by context windows | likely | Rate the pending VIDEO-06B long-clip sitting. | Rob rates the waiting VIDEO-06B long-clip sitting |

## 5. Wait for MATRIX-M4 (new video job fields)

| # | Model | Feature | Outside says | Test | How |
|---|---|---|---|---|---|
| 43 | A14B standard | LoRA | possible | Run one 33-frame clip on the standard id with one pinned helper at 0.6 and compare with no helper, same seed. | needs the helper LoRA field (MATRIX-M4); Rob can also run it from the PC form now |
| 44 | A14B standard | Continue / extend | possible | One Continue hop on the standard picker version to close the cell. | needs continue_from (MATRIX-M4) |
| 46 | A14B standard | SeedVR2 upscale | possible | Upscale one 81-frame standard clip 2x. | needs the seedvr2 field (MATRIX-M4) |
| 48 | A14B start-end | SeedVR2 upscale | possible | Upscale one 81-frame start-end clip 2x. | needs the seedvr2 field (MATRIX-M4) |
| 49 | TI2V-5B 720p | Continue / extend | possible | One Continue hop at 704x1280, record time and RAM. | needs continue_from (MATRIX-M4) |
| 52 | TI2V-5B 720p | SeedVR2 upscale | likely | Upscale a 49-frame 704x1280 clip 2x; record peak VRAM and whether it completes on 12 GB. | needs the seedvr2 field (MATRIX-M4); watch VRAM at 720p |
| 54 | Animate-2 | SeedVR2 upscale | possible | Upscale one 81-frame Animate-2 clip 2x. | needs the seedvr2 field (MATRIX-M4) |
| 55 | Animate-2 | Align Motion | likely | Blind A/B of 5 pairs, aligned vs unaligned, with a driver whose subject is off-centre and at a different scale. | needs an Align Motion on or off field (not in MATRIX-M4 as written; add it there) |
| 57 | Fun Canny | SeedVR2 upscale | possible | Upscale one 49-frame clip 2x. | needs the seedvr2 field (MATRIX-M4) |
| 59 | Fun Pose | SeedVR2 upscale | possible | Upscale one 49-frame clip 2x. | needs the seedvr2 field (MATRIX-M4) |
| 60 | Fun Pose | Align Motion | likely | 33 frames with a driver at a different scale: aligned vs unaligned. | needs an Align Motion field, as row 55 |
| 61 | Wan-Move | RIFE smoothing | possible | Smooth one pilot clip x2. | Wan-Move is hidden and runs in its pilot harness; smoothing there, or MATRIX-M4 |
| 62 | Wan-Move | SeedVR2 upscale | possible | Upscale one pilot clip 2x. | needs the seedvr2 field (MATRIX-M4) |
| 70 | SVI 2.0 | SeedVR2 upscale | possible | Upscale a 161-frame SVI clip; confirm chunking keeps VRAM flat. | needs the seedvr2 field (MATRIX-M4) |
| 74 | MAGREF | SeedVR2 upscale | possible | Upscale one MAGREF clip 2x. | needs the seedvr2 field (MATRIX-M4) |

## 6. Need a profile or workflow version change first

| # | Model | Feature | Outside says | Test | How |
|---|---|---|---|---|---|
| 3 | Klein 4B | Inpaint / outpaint | possible | Lift the refusal in a test profile, send one masked inpaint (replace an object) and one outpaint through Forge; record whether Forge accepts it and whether seams/unwanted objects appear. | Klein 4B refuses masks in its profile: a new profile version first |
| 5 | Klein 4B | ADetailer | likely | After the inpaint test passes, run txt2img + ADetailer face at denoise 0.4 on 5 pictures (klein has the worst anatomy flags in the bake-off, so the gain could be large). | Klein 4B refuses ADetailer in its profile: a new profile version, then MATRIX-M1 |
| 9 | FLUX.1 dev | img2img / edit | likely | Flip the refusal in a test profile, run img2img at denoise 0.5 and 0.75 on one picture; confirm Forge accepts GGUF img2img and time it. | FLUX.1 dev refuses img2img in its profile: a new profile version first |
| 11 | FLUX.1 dev | ADetailer | likely | After the img2img test passes: one txt2img + ADetailer face job, record added seconds. | FLUX.1 refuses ADetailer: a new profile version, then MATRIX-M1 |
| 12 | FLUX.1 dev | Negative prompt | likely | Same seed at CFG 1 vs CFG 2 + negative prompt, 20 steps; record time (expect ~2x) and whether the negated item goes. | FLUX.1 dev fixes CFG at 1: a new profile version to allow CFG 2 and a negative |
| 14 | FLUX.1 schnell | img2img / edit | likely | After txt2img smoke: img2img at denoise 0.5/0.75. | schnell refuses img2img: a new profile version |
| 15 | FLUX.1 schnell | Inpaint / outpaint | likely | One masked job; low priority. | schnell refuses masks: a new profile version |
| 17 | FLUX.1 schnell | ADetailer | likely | Low priority. | schnell refuses ADetailer: a new profile version |
| 19 | Qwen-Image 2.1 | Negative prompt | possible | Same seed at cfg 1 vs cfg 2 with a negative prompt, 25 steps; record time and edge quality. | Qwen-Image 2.1 fixes CFG 1 with no negative: a new profile version |
| 28 | Klein 4B | Multi-reference edit | possible | Re-send the two-reference job to the current Forge Neo build; if it still fails keep the ComfyUI route. | Klein 4B on Forge takes one reference: a new profile version, then resend |
| 33 | Ideogram 4 | Guidance schedule and step control | possible | Turbo-12 preset at guidance 5 vs 7 on 3 seeds. | Ideogram 4 runs fixed presets: a new profile version to expose guidance |
| 34 | Ideogram 4.6 | Large sizes (up to 4096x4096) | possible | Try 2048x2048 once and record whether 12 GB holds. | Ideogram 4.6 v1 runs only four sizes: a new profile version |
| 79 | Animate-2 | Fragment length above 81 and native whole-driver loop | possible | The planned "Animate-2 past 121 frames" run: 161-frame fragment with pose cache, watch host RAM. | Animate-2 caps at 121 frames: a new workflow version with longer fragments |

## 7. No run needed

| # | Model | Feature | Outside says | Test | How |
|---|---|---|---|---|---|
| 40 | A14B default | Start and end frames | possible | None needed beyond the validated start-end engine; optionally add an end-image field that routes to the start-end workflow. | answered by the validated A14B start-end workflow |
| 41 | A14B standard | Driving video | possible | Covered by the A14B default Time-to-Move run. | answered by the A14B default Time-to-Move row (39) |
| 42 | A14B standard | Start and end frames | possible | Covered by the validated start-end engine. | answered by the validated A14B start-end workflow |
| 63 | LTX-2.5 | Start and end frames | possible | None beyond the validated start-end engine. | answered by the validated LTX-2.5 start-end workflow |
| 71 | Hunyuan 1.5 | RIFE smoothing | possible | None while retired. | Hunyuan is retired |
| 72 | Hunyuan 1.5 | SeedVR2 upscale | possible | None while retired. | Hunyuan is retired |

Suggested order: group 1 and group 2 first (no files, no code), then group 3 as Rob names LoRA files, group 4 when Rob is at the PC, group 5 once MATRIX-M4 merges. Group 6 are profile packages, each its own decision for Rob.

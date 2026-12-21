# CNET-POSE-QUAL: does the Pose / Body Position unit work on real OpenPose models?

Status: open

## Question

The owner asked for the same test the depth and canny models got, for Pose / Body Position: build a library of pose
maps, then test the whole workflow with the installed ControlNet OpenPose models and several pose references. Does the
person in the picture take the pose of the map, without the picture getting worse?

## Design (written before any run)

**Library.** The harness builds maps at the three SDXL sizes (832x1216, 1216x832, 1024x1024), saved in the app's OpenPose
library under the `poseset-qual-` prefix, with an index `poseset-qual-index.json` (map id, kind, size, library identity,
sha256, the skeleton). Two sources, as the owner asked:

- *Drawn*: the "Make pose set" renderer itself (`pose_draw.draw`, the function `add_pose_set` uses). Six bodies (stand,
  A-pose, wave, walk, seated, three-quarter) at each of the three sizes, plus four angled variants at 832x1216: 22 maps.
  The drawing is made for a 768x1024 canvas and is scaled per axis, so the 1216x832 maps stretch the figure; they stay
  in the library and are not used by the GPU run.
- *From pictures*: "Create map from image" (`ReferenceMapService`, modality `openpose`, saved with `save_map`) from the
  owner's existing output pictures. A picture is chosen only by its pixel size and by DWPose: exactly one confident person,
  whole body in the frame (neck, hips, knees and ankles confident and inside, at least 60% of the frame tall, at most
  85% wide). Nobody looks at the pictures and nothing about them is written down: the index records the library file,
  the skeleton and a 16-character hash of the source, never its name or path. Two maps at 832x1216 and one at 1024x1024.
  There are no 1216x832 pictures in the output folder, so no picture-made map has that size.

**GPU maps.** Ten: six drawn bodies at 832x1216, one drawn seated body at 1024x1024, three picture-made maps.

**Fixed.** Checkpoint `juggernautXL_ragnarokBy.safetensors`, DPM++ 2M Karras, 34 steps, CFG 6.1, clip skip 2, no hires,
no ADetailer, global prompts frozen off. Four full-body prompts rotate over the maps (a studio, a park, a library, a beach),
so the pose is the only thing the prompt does not say. Pose unit: modality `openpose`, preprocessor None, guidance 0.0 to
1.0, default control mode. Jobs are compiled by `PromptPackNormalizedJobBuilder` with `controlnet.v1` units, the path
the PC editor uses, then checked record by record against the plan (`verify_record`) before anything is submitted.

**Arms.** No ControlNet (control) and, for each installed SDXL OpenPose model, strengths 0.6, 0.8 and 1.0. Per map and
seed all arms share the seed and prompt and run next to each other, so drift in the run does not favour an arm. Two
seeds per map. One warm-up job (the strongest arm of the last model, on the first map) runs first and is left out of every
table. With one installed model that is 10 maps x 2 seeds x 4 arms + 1 = 81 jobs. Estimated GPU time 35 to 55 minutes
(no measured basis; one managed-Forge start).

**Installed models.** Only one SDXL OpenPose ControlNet model is installed: `thibaud_xl_openpose` (2.4 GB, fp16). The
table has therefore one model. A useful missing candidate, not downloaded (the owner decides): `xinsir_openpose_sdxl`
(about 2.5 GB, Hugging Face `xinsir/controlnet-openpose-sdxl-1.0`, saved under that name; the app already knows the
name). The harness runs any installed OpenPose model automatically, so a second model is one more `--plan`/`--submit`.

**Automatic score.** Each result is re-detected with the app's DWPose worker (CPU, contained). Of the reference
skeleton's 18 OpenPose points, `pck` is the share found within 10% of the figure's height of where the map put them
(the best-matching person counts); `mean_error` is the mean distance of the found points in the same unit. A picture
without a person scores 0. The score says how closely the skeleton was followed and nothing about quality, and it never
changes the verdict. It covers both seeds.

**Sitting.** Blind, in the phone's To Rate section: the first seed of every (map, arm), 40 pictures, 14 per sitting,
3 sittings, items in digest order. An item shows the pose map as its reference picture (the same map for every arm) and
one output. Questions: "Does the person take the pose shown?" (yes / partly / no) and "Is it a good picture?" (1 to 5).
The arm of each item is kept in `sittings/<task>.key.json` in the study folder, never in the sitting.

**Pass rule** (per model, judged at its best strength): the pose is "yes" on at least 70% of the rated maps, and the
mean quality is at most 1.0 below the no-ControlNet arm's. If the no-ControlNet arm is "yes" on more than 30% of its maps
the prompts say too much about the pose and the study is inconclusive.

## Harness

`python -m tools.qualification.cnet_pose --root DIR ...` (package `tools/qualification/cnet_pose/`):

| Step | Command | GPU |
|---|---|---|
| Build the library and its index | `--library` | no (DWPose on CPU) |
| Compile offline, print the digest | `--plan` | no |
| Run once on a managed Forge | `--submit [--held] --approved-plan-sha256 D` | yes |
| Read the run back | `--collect` | no |
| Re-detect and score each pose | `--score` | no (CPU) |
| Build and register the sittings | `--build-sitting --register` | no |
| Unblind into the table | `--verdict` | no |

`--submit` refuses without the digest `--plan` printed, runs once per study folder and keeps the cnet_sdxl harness's
guards. **Held mode.** The depth/canny harness needs the app closed. `--held` was meant to run the same managed Forge
as a process of the harness while the app's queue is paused (via `tools/queue_control.py hold`), without closing the app.
It **failed live on 21 Dec 2026**: the app's own Forge (port 7871) never stopped during the ten-minute wait, so the
harness stopped with "nothing was started" and the queue was resumed. The run was done without `--held`, with the app
closed and its ports free, and the app restarted and the queue resumed afterwards. Held mode needs a way for the app's
Forge to stop on its own before it can work.

The cnet_sdxl package is unchanged; this package reuses its workspace and result readers.

## Findings

- The "Standing With Arm Raised_<WxH>.png" entries from the owner's screenshot (three files, named 768x1024 and others,
  byte-identical, all 2521x1263) are not in the library folder on this machine (it holds `Waving.json`, `normal_...png`,
  `pose_...png`), so the claim could not be checked here; the screenshot is the evidence. The new maps all have the
  canvas their name says (`check_canvas` and a test).

## Result

Run of 21 Dec 2026, app closed, one managed Forge, model `juggernautXL_ragnarokBy`, plan digest
`125f85547615ec75556f6b8110d03b87b5a17454ff4d400f6349fd16aa45be96`.

- **Jobs:** 113 submitted (8 maps x 2 seeds x 7 arms + one warm-up), 113 of 113 completed, 112 collected and scored
  (the warm-up is not scored). Models: `thibaud_xl_openpose` and `xinsir_openpose_sdxl` (strengths 0.6, 0.8, 1.0), plus the
  no-ControlNet control.
- **Time:** about 28 min of GPU telemetry in all. Per picture 14.9 s on average (9.6 to 17.5 s); the warm-up took 28.9 s.
  VRAM peak 11.6 GiB (baseline 1.7 GiB), temperature peak 82 C, power peak 275 W, lowest RAM available 22.8 GB.
- **Pose scores** (16 pictures per arm, all with a detected person; PCK at radius 0.1 and mean keypoint error, both
  against the map's pose):

| Arm | PCK | Mean error |
|---|---|---|
| no ControlNet | 0.507 | 0.1330 |
| thibaud_xl_openpose 0.6 | 0.892 | 0.0305 |
| thibaud_xl_openpose 0.8 | 0.955 | 0.0281 |
| thibaud_xl_openpose 1.0 | 0.962 | 0.0265 |
| xinsir_openpose_sdxl 0.6 | 0.955 | 0.0329 |
| xinsir_openpose_sdxl 0.8 | 0.948 | 0.0307 |
| xinsir_openpose_sdxl 1.0 | 0.944 | 0.0280 |

- **Reading:** both models raise the pose match far above the control (0.51 to 0.89-0.96). The differences between the
  models and strengths are small next to that gap. These are measured scores only.
- **Sittings:** four blind sittings (`cnp-sdxl-openpose-01` to `-04`, 14 items each) are registered for the phone.
- **Verdict:** waits for the owner's ratings (`--verdict` has not been run).

# CNET-SDXL-QUAL: do SDXL ControlNet Canny and Depth work on real models?

Status: closed

## Design (written before any run)

**Question.** With the real SDXL checkpoint and the real Canny and Depth ControlNet weights, does the picture keep the
layout of the reference, without getting worse as a picture? OpenPose is out of scope.

**Fixed.** Checkpoint `juggernautXL_ragnarokBy.safetensors` (the app's saved default), 1024x1024, DPM++ 2M Karras,
34 steps, CFG 6.1, clip skip 2, no hires, no ADetailer, global prompts frozen off. Control models
`diffusers_xl_canny_full` and `diffusers_xl_depth_full` (the names the admission policy knows). Maps are pre-rendered
with the app's own providers (Canny: OpenCV adapter; Depth: Depth Anything V2 Small) and sent with preprocessor None.
Guidance 0.0 to 1.0, default control mode. Jobs are compiled by `PromptPackNormalizedJobBuilder` with `controlnet_units`
on each pack row, the path the PC ControlNet editor uses.

**References.** Four drawn scenes without people, made by the harness (no personal pictures): building front, room
interior, still life, street. Each gets a prompt that changes subject and style so that following the structure is
visible (for example "a stone town hall in winter at dusk").

**Arms.** Per reference and control: A0 no ControlNet, A5 weight 0.5, A9 weight 0.9, all with the same seed and prompt.
Each control has its own seed per reference, so the two no-ControlNet pictures differ. 4 x 2 x 3 = 24 jobs, one per item.

**Sitting.** Blind, items in digest order, 12 pictures in each of 2 sittings. An item shows the reference beside its
control map (same for every arm, so the no-ControlNet items look like the others) and one output. Questions: "Does the
picture keep the layout of the reference?" (yes / partly / no) and "Is it a good picture?" (1 to 5). The key
(`sittings/<task>.key.json`) holds the arm and stays in the study folder.

**Pass rule (per control).** Weight 0.9 is rated "yes" on at least 3 of the 4 references, and its mean quality is no
more than 1 point below the mean of the no-ControlNet arm. Weight 0.5 is reported, not judged. The no-ControlNet arm
should be mostly "no" or "partly"; if it is "yes" on 3 of 4 the prompts are too weak and the test says nothing.

**Failure reading.** Every ControlNet job errors: the path is broken, report the error. 0.9 looks like no-ControlNet:
the unit was not applied (check the unit record in the job result).

**Harness.** `tools/qualification/cnet_sdxl/` (`--plan`, `--submit`, `--collect`, `--build-sitting [--register]`, `--verdict`). One
PromptPack per arm (eight rows each), so no row of a pack lacks a unit; the jobs run interleaved across arms in the harness's own
queue (`<root>/run/state/jobs.sqlite3`) on a Forge it starts itself. `--plan` prints the one digest `--submit` must be given
(the plan and the compiled intent with the map hashes). `--collect` also flags a ControlNet job without evidence and a 0.9
picture identical to its no-ControlNet twin.

**Cost.** 24 jobs, about 22 to 32 minutes of GPU (an estimate, no measured basis) including one Forge start. The harness runs its own queue and Forge, so the
app must be closed. Nothing else is queued.

## Result and new default (2026-12-21)

A blind rating of the 24 pictures found that strength 0.5 kept the layout of the reference on 4 of 4 references for both
Canny and Depth, with a mean quality of 4.75 for both. Canny at 0.9 lost 1.5 quality points. The owner approved
the new default on 2026-12-21: **a new Canny or Depth unit starts at 0.5** (CNET-DEFAULT-WEIGHT). OpenPose stays at 1.0,
the face unit stays at 0.8, and a saved unit or pack with no weight keeps reading as 1.0, so old packs compile to the
same job. `DEFAULT_WEIGHT` keeps its meaning; the new-unit defaults live in `NEW_UNIT_WEIGHTS`
(`src/gui_v2/controlnet_guidance.py`).

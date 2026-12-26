# StableNew roadmap: work proposed and not yet built

Every piece of proposed work that is still open has one row here, so a compaction, a hand-over or an archived chat cannot
lose it. Session notes and chat summaries are not the plan; this file on `main` is. `STATUS.md` says what exists and holds
the standing decisions; open pull requests and the session list say what is being worked on now.

Reconciled with main at: d0b57de74

**States:** `ready` can start on a free slot. `waits` needs the named item or a PC run first. `rob` needs Rob's yes or answer.
`held` is parked; do not start it. "Prompt" means a paste-ready brief, whose shared rules and merge rule apply.

**How it stays true**

- **New proposal, or a step left over from finished work:** add a line to the inbox on the PC (`~/qual/roadmap-inbox.md`) in the
  same turn it comes up. The orchestrator turns inbox lines into rows here, at the latest before a hand-over.
- **Package merged, dropped or answered:** the orchestrator moves its row to Closed with the pull request or Rob's words, deletes
  its prompt, and sets "Reconciled with main at" to the commit it read. One docs pull request per batch of merges; package
  sessions do not edit this folder.
- **Unrated sets stay blind:** no row says what a session saw in a rating set before the owner has rated it.
- **A row never just disappears.** `python tools/ci/roadmap_check.py` (part of the PR gate and CI) fails when an open id is gone
  without a Closed row, or when a prompt and its row do not match. Closed rows may be deleted in a later pull request.
- `python tools/ci/roadmap_check.py --digest` prints what is merged but still listed, what waits on Rob and what is ready. A
  session-start hook on the PC shows it to every StableNew session, also after a compaction.

Research behind the rows: [video pathway](research/video_pathway.md), [64 GB video plan](research/video_64gb.md),
[repo audit](research/repo_audit.md), [phone redesign](research/phone_redesign.md), [token use](research/token_use.md),
[job database trim](research/job_database_trim.md), [gap experiments](research/gap_experiments.md),
[deep dives of December](research/deep_dives_2026-12.md), [review of 25 December](research/review_2026-12-25.md).

## Do first

Rob's order of 17 December 2026, after the review of 10 to 17 December. The orchestrator starts the first `ready` row in this
file's order, so this section comes before all the others and its rows are in priority order. A row leaves this section only
by closing. After it, the sections below keep their own order. On 25 December the
owner sent four rows from the [review](research/review_2026-12-25.md), now first; four rated wins follow them.

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| ASKED-EQUALS-REST | The same test (`tests/pipeline/test_asked_equals_sent.py`) for the rest: B, the face pass, picture to picture and edits; C, Z-Image and Qwen-Image; D, Wan clips. Also a leg for Forge's own Klein file sent to ComfyUI. Each slice adds a leg and rows to the tables | ready |  | [repo audit](research/repo_audit.md) |
| ORCH-HANDOVER-CHECK | After the next orchestrator's first wave: list what it still asked that the standing answers cover, then use `tools/orchestrator/` everywhere and drop the older copies | waits | The next orchestrator's first wave | [token use](research/token_use.md) |
| NIGHTLY-RUN-PROOF | Three nights in a row give a result for all six jobs, and a planted wrong LoRA name is caught | waits | PR 1569 in the app, then three nights. The first run (26 December) called every picture job failed: its lookup of the saved picture was wrong | [gap experiments](research/gap_experiments.md) |
| NIGHTLY-RUN-PHONE | The nightly check's line and on/off switch on the phone, with Help, and a way on PC and phone to choose the names it uses | ready |  | [phone redesign](research/phone_redesign.md) |
| COMPOSE-SCENE-LIVE | One clip with a setting picture from the PC and one from the phone, and one still that is cancelled and makes no clip | ready | The GPU | [video pathway](research/video_pathway.md) |
| COMPOSE-SCENE-LEFT | A clip is lost when the app closes between the finished still and its clip (the still is kept); running the still again from History makes the clip again; no variations with a setting picture | ready |  | [video pathway](research/video_pathway.md) |
| UNI3C-MORE-MOVES | Uni3C camera at strength 2.0 on both experts: dolly in, truck left and dolly out follow the request, same person (rated 24 and 25 December). Truck right works only by turning the picture round, running truck left and turning the clip back (6 of 6 by measurement; other words and a longer path failed); words in the picture must stay readable, so check one with a sign. At full strength a sideways move pushes a close-up person half out of the frame. Limits measured on two pictures: truck up to 0.65x, dolly out up to 2.5x; dolly in at 1x already cuts the top of the head on one, and less than 1x is not tested. Next: offer the four moves in the form, with how far and how fast | ready |  | [video pathway](research/video_pathway.md) |
| ZIMAGE-POSE-LITE-ON | Offer the lite pose guide for Z-Image Turbo at strength 1.0, which passed its rating on 24 December | ready | Draft PR 1558. The PC test of 26 December passed: 2 of 2 poses followed, 0 of 2 without the guide | [second looks](research/gap_experiments.md) |
| CHAR-STILLS-EDIT-FIRST | In the training walkthrough design, make stills with the edit model first: it kept the same person 12 of 12 against 8 of 12 for the SDXL LoRA arms | ready |  | [gap experiments](research/gap_experiments.md) |
| CSE-1 | A training picture starts from the approved picture nearest its head angle; new plans and their top-ups only | ready | PR 1566, its design | [design](../work_packages/CHAR-TRAIN-WALKTHROUGH_design.md) step 4 |
| CSE-2 | The second editor (Qwen) for one framing or one angle that keeps failing, on PC and phone; answers counted per editor | waits | CSE-1 (same files) | [design](../work_packages/CHAR-TRAIN-WALKTHROUGH_design.md) step 4 |
| CSE-3 | "Make a picture" of a character without training, on PC and phone. The owner chose it on 26 December, before CHAR-TRAIN-6 | waits | CSE-1 | [design](../work_packages/CHAR-TRAIN-WALKTHROUGH_design.md) step 4 |
| CSE-START-TRIAL | 24 Klein edits, blind: today's start picture against the nearest one, 12 plan rows over two characters; the rule is in the design (PR 1566, trial T3). First read the two older records it names | waits | CSE-1 and CTW-3-LIVE; an idle-GPU slot | [design](../work_packages/CHAR-TRAIN-WALKTHROUGH_design.md) step 4 |
| D-DRIVE-SPACE | Free space on D: (115 GB free of 1.9 TB on 17 December, against the planned downloads for VIDEO-11 and V64-CHAR-LORA): delete retired-engine models, duplicates and finished experiment output from a measured list, and set a floor below which no download starts. Done in part on 17 December (D: 115 to 211 GB free); left: `wan_move_pilot` (16 GB of models the movement pilots use, 4.8 GB run folder) and groups B and C in `~/qual/d-drive-delete-list-2026-12-17.md`. On 23 December about 131 GB of verified copies and empty test models was removed from C:. Left, approved: turn same-drive duplicates into links (about 82 GB), then a last-use count of the older SDXL checkpoints. | waits | StableNew, Forge and ComfyUI closed | [research](research/video_pathway.md) |
| WORKTREE-CLEANUP | Remove the worktrees and local branches of merged packages (120 worktrees, 548 local and 140 remote branches, 14 GB on 17 December); unmerged ones are listed, not deleted. Owner said yes 20 Dec to: (1) delete merged worktrees and local branches, unmerged ones listed in To Rate; (2) the qual/tmp scratch list and four image-LoRA worktrees; (3) the ~36 GB bf16 Ideogram 4.6 cache. A merged-and-clean list of local worktrees is in qual/tmp/worktree-cleanup/list.md (21 Dec) | ready | Someone applies it; remote branch deletes are blocked for agents, Rob's call | [research](research/repo_audit.md) |

## Second looks, first steps

From the review of 23 December (Rob: we give up on experiments too soon). These rows cost little and the retests in "Second looks, the retests" build on them, so they come before the other sections.

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| MODEL-RETRY-AFTER-FIX | One job each from the queue for Klein base 9B, Qwen-Image, Z-Image and the Wan Animate prompt workflow: all their old failures were set-up faults, none after 26 November; Wan Animate failed 31 times on one launch flag and left the picker as "motion is subtle" without a fair run | waits | An idle-GPU slot (under an hour); before HIDE-NOGO-MODELS and RETIRE-VIDEO-LOW-YIELD are decided | [second looks](research/gap_experiments.md) |

## ComfyUI first

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| COMFY-READY-LIVE-CHECK | One clip on the updated app and one as the first job after a PC restart, with no "did not become ready"; steps in PR 1173 | waits | An idle-GPU slot; a PC restart | Left by PR 1173; [research](research/repo_audit.md) |
| COMFY-POSE-FREEZE | Prompt packs set up ControlNet and pose for the engine that was picked; today that is fixed for Forge before Automatic picks | waits | Before any ControlNet entry on the proven list | Left by PR 1179; [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| COMFY-FACEPASS-BUILD | SDXL img2img and the face and hand pass on ComfyUI, as designed in PR 1152. The first 24 pairs, rated 24 December, went to Forge (19 to 5): eight ComfyUI pictures were black or faulty. The cause was one damaged text encoder layer and the Automatic schedule, both fixed (PR 1453); the new run is clean in 24 of 24. The owner found the second set equal on 25 December, and a repair of a ComfyUI picture now runs on ComfyUI (PR 1516). Left: check that the latent mask limits the redraw, compare SDXL img2img at several denoise values including 1.0, with and without variation seed, and check the variation node's real step count | ready | The GPU | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| COMFY-ZIMAGE-LEG | Z-Image on ComfyUI: text to picture with its pinned LoRAs (PR 1488), face pass and picture to picture (PR 1511) are in. Automatic picks ComfyUI for text to picture (PR 1542, owner's yes 25 December); the face pass and picture to picture stay by hand. Left: proof pictures beside Forge for both; an upscale with an upscaler model, then its matrix row; a Forge Z-Image picture goes to Forge for a re-work even when ComfyUI is fixed; variation seed with picture to picture and the face pass | ready |  | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| COMFY-SDXL-RARE | The SDXL features hardly used in a month: pose, canny, depth, upscale, mask and outpaint, face reference. Forge keeps them; split only when one is wanted | held | The owner wants one of them, or wants Forge gone | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| COMFY-FLUX1-LEG | FLUX.1 on ComfyUI, schnell first; dev needs the ComfyUI-GGUF node | held | Rob uses FLUX.1, and his yes for the node | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |

## Video pathway

Any change of a default is its own pull request and waits for Rob. Order and gates: [packages-video.md](packages-video.md).

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| VIDEO-05B | SVI Pro identity screen (gate 2). The screen with the hard cases as a separate group and the owner's ceiling rule is in (PR 1549): a challenger that ties gate-2 identity but has fewer bad joins passes. Left: the run, then the blind sitting, which is the verdict; ident_score (PR 1031) only sorts clips and never passes or fails | ready | The GPU | [prompt](packages-video.md) |
| VIDEO-05C | SVI Pro in Continue | waits | VIDEO-05B passing gate 2 and Rob's go-ahead; Rob reviews | [prompt](packages-video.md) |
| VIDEO-05D | SVI Pro in sequences and storyboards | waits | VIDEO-05C; Rob reviews | [prompt](packages-video.md) |
| VIDEO-09C | Face-detail pass as a job option on phone and PC together; colour-match the pasted square if seams show | rob | Build it or drop it: the hard cases of 25 December showed no gain | [research](research/video_pathway.md) |
| MOVE-EDITORS | The path editors MOVE-C to MOVE-F, PC and phone together; plan for Wan-Move's peak VRAM (11,883 MiB in MOVE-B, over the 11,776 limit) and for same-seed repeats that do not reproduce | waits | MOVE-SINGLE-POINT passing: the grid arm failed twice | [research](research/video_pathway.md) |
| MAGREF-CANVAS | Wire `magref_reference_canvas` into job preparation (no screen uses it yet), look for a Comfy-native MAGREF path that reads the mask (the stock nodes ignore it), tune the sampler values (left by PR 904). A14B won the rating of 22 December | waits | MAGREF-TWO-PEOPLE showing a use | [research](research/video_pathway.md) |
| JOIN-PICKER | Source for this and the next five rows: Codex clip brief of 18 December, `qual/research/clip-experiments-brief-1218.md` (not in the repo, as a new doc would need a CODEX_MAP link). Pick the handoff frame by body pose and motion (DWPose keypoints against the driver's opening frames, camera motion first); show 2 or 3 candidate frames and keep manual choice; extends `src/video/handoff_frame.py` | waits | Design first | [research](research/video_pathway.md) |
| WHOLE-DRIVER-SPLIT | Score candidate boundaries on CPU and allow uneven splits (for example 81+93+85 for 257 frames) in `src/video/whole_driver_plan.py` | waits | JOIN-PICKER's scorer | [research](research/video_pathway.md) |
| JOIN-REPAIR-TRIAL | Replace a bad join with an A14B start-and-end clip against a hard cut and a dissolve. The A14B half was made on 25 December and waits for the owner's rating; LTX first-and-last-frame of 25 frames for 24 fps cuts (SFW only) is not made | waits | His rating | [research](research/video_pathway.md) |
| MOTION-AB-TRIALS | A14B four-step against three-pass 1.6.0/1.13.0 at 81 frames with the same attention; the three-pass half is in EXP-WAN-SETTINGS. The Animate-2 half ran on 25 December: a filled Motion Prompt changed nothing a person can see in 4 of 4 pairs, one seed each | waits | An idle-GPU slot on the PC | [research](research/video_pathway.md) |
| VIDEO-ADAPT-150 | Named external ComfyUI, serial Mac pilot first. A through C merged. D binding, E readiness and transport, F integration, G acceptance. Steps 150A to F, H and I merged (PRs 1126, 1127, 1140); left: the owner's setup and 150G, the first test clip | waits | The owner's Mac setup (tools/mac_node/SETUP.md) | [handoff](../work_packages/MACBOOK_handoff.md) |
| MAC-AI | Assess Mac-hosted AI Assist, then add approved worker and verify one pinned model | rob | Worker and data policy decision after offline assessment | [handoff](../work_packages/MACBOOK_handoff.md) |
| COMPOSE-SCENE-B | Design arm (b): Wan VACE 1.3B with the skeleton drawn inside a masked background failed in 6 of 6 on 25 December. Not tried: the plain skeleton on black, a mask only, and an Animate-2 replacement-mode control | ready | The GPU | compose-scene-design.md; [research](research/video_pathway.md) |
| REFPACK-UI | PC and phone controls for pose and identity units (PC ControlNet editor has only openpose/canny/depth; IP-Adapter FaceID/InstantID only via pack JSON; phone has none; OpenPose library has 6 pictures) Built so far: PC identity unit PR 1019, PC pose set PR 1021, phone halves PR 1026 (open); the rest is the REFPACK-* rows below | waits | The REFPACK rows below | Packages proposed in ref-pack-design.md; PC and phone together; [research](research/video_pathway.md) |
| COMFY-0482-HOME-CLEANUP | The wording is done (PR 1455). Left: deleting the two old ComfyUI runtimes, the kept test folder and the old constraints file. First compare the model folders of the old runtimes with 0.48.2: the LTX-2.5 upscaler was left behind once | rob | The owner's yes to the deletions | PR 1012 session; [research](research/video_pathway.md) |
| RIFE-OVERLAP | Run RIFE/encode while ComfyUI samples the next job (8-18 s per clip); needs a GPU A/B of at least 8 jobs per arm (spread ~14 s), design per the GPU A/B rules | waits | An idle-GPU slot | From CLIP-ANALYSIS; [research](research/video_pathway.md) |
| VIDEO-NAG-EVAL | Evaluate a CFG-1 negative method such as NAG on the 4-step A14B against TI2V and SVI (owner: negatives are needed); design per the GPU A/B rules; an own node is allowed | waits | An idle-GPU slot | Owner decision; [research](research/video_pathway.md) |
| PROMPT-RELAY-OWN-NODE | Keep writing our own timed-prompt node on the table (Rob 19 Dec) beside the kijai PromptRelay trial | waits | PROMPT-RELAY-LONG: the 81-frame trial could not show a gain, plain prompts already did every action | [research](research/video_pathway.md) |
| COMFY-0482-CONT-SEGMENT | PR 1015 leaves the 0.48.2 Animate continuation segment experimental; long follows opt in without a warning. Validate and approve it, or add a warning line to the long-follow summary | waits | An idle-GPU slot for the validation | From PR 1015; [research](research/video_pathway.md) |
| CHAR-VIEWS-1 | Character view record and service (= first part of CHAR-LIB CL-1). Owner answers 20 Dec: the app keeps its own copies of up to 4 approved pictures per character; one look (clothes, hair) per pack | waits | CHAR-VIEWS-RETEST: the 24-clip test of 21 December could not pass (12 of 12 in both arms; preference 4 to 0 for the pack). Rob 22 Dec: look deeper | CHAR-VIEWS design; [research](research/video_pathway.md) |
| CHAR-VIEWS-2 | Start a clip from an approved view | waits | CHAR-VIEWS-RETEST: the 24-clip test of 21 December could not pass (12 of 12 in both arms; preference 4 to 0 for the pack). Rob 22 Dec: look deeper | CHAR-VIEWS design; [research](research/video_pathway.md) |
| CHAR-VIEWS-3 | Characters screen and To Rate approval of views, PC and phone | waits | CHAR-VIEWS-RETEST: the 24-clip test of 21 December could not pass (12 of 12 in both arms; preference 4 to 0 for the pack). Rob 22 Dec: look deeper | CHAR-VIEWS design; [research](research/video_pathway.md) |
| CHAR-VIEWS-4 | Storyboard shots from views | waits | CHAR-VIEWS-RETEST: the 24-clip test of 21 December could not pass (12 of 12 in both arms; preference 4 to 0 for the pack). Rob 22 Dec: look deeper | CHAR-VIEWS design; [research](research/video_pathway.md) |
| CHAR-VIEWS-SCENE | Put an approved view in a scene (edit a view into a setting, Rob approves) | waits | CHAR-VIEWS-RETEST: the 24-clip test of 21 December could not pass (12 of 12 in both arms; preference 4 to 0 for the pack). Rob 22 Dec: look deeper | CHAR-VIEWS design; [research](research/video_pathway.md) |
| VIDEO-10A-PICKER-REST | PC picker from the library for drag clips, and a REVIEW_GATEWAY "Clip forms" section | ready |  | Left by PR 1049; [research](research/video_pathway.md) |
| PHONE-DRAG-DRAW | Draw a cut-out and path on a picture on the phone; the PC makes the drag video and mask with src/video/drag_video_maker.py (no upload needed) | rob | Drop it? The drawn drag lost to the plain prompt in 6 of 6 on 25 December | docs/roadmap/research/phone_upload.md; [research](research/phone_redesign.md) |
| LTX25-TURBO-DISTILL | A trial of the LTX-2.5 turbo distill LoRAs (r128, r256). Both files say they are made for the int8-dev model, not the distilled one, and only the distilled one was found on the PC, so the trial cannot run. Answered on 23 December: download the int8-dev model and run the trial. | ready |  | Files are in the Lora folder; [research](research/video_pathway.md) |

## 64 GB plan and GPU runs

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| LIMITS-REPORT | After the trials and the inbox arms: run `--report` and decide the proposed limit changes (pinned memory, TI2V keep-warm 120, V34 LTX floor) | waits | The inbox arms | [plan](research/video_64gb.md) |
| V64-IMAGE-LIMITS | Figures for the I8 and Q8 image limits. Answered on 22 December: measure them with the test matrix. | ready |  | [plan](research/video_64gb.md) |
| V64-MOTION-V14 | A14B at 6 steps and one 161-frame clip, in one rating | waits | An idle-GPU slot on the PC | [plan](research/video_64gb.md) |
| GPU-ANIMATE-LONG | Animate-2 past 121 frames | waits | A package to build it; none is written | [record](../work_packages/ANIM-LONG_follow_whole_driver.md) |
| FACE-QUALITY-2 | FACE-QUALITY step 2 and 3 (step 1 is PR 1014, the sclera-colour screen, backtest at 0.35: 5 of 39 eye/face Deletes, 0.8% of Keeps): AI review on face crops for artifacts and bad faces (GPU worker), show the flag on phone and PC, hook into screen_clips.py and REF-PACK-SCREEN; plus a Rob-labelled coloured-sclera set to measure recall | waits | Rob's labelled set (run packs with ADetailer off and delete eye/face pictures with the reason) | docs/work_packages/FACE-QUALITY_check.md; [research](research/video_pathway.md) |
| FACE-ADETAILER-AUTO | Rob 19 Dec: the auto face fix identifies bad faces, selects them for an ADetailer run, scores them again, perhaps tells minimal/moderate/severe re-work and sets the ADetailer settings per image. Steps: (1) Rob's labelled set; (2) FACE-QUALITY-2 scored against it; (3) an opt-in "ADetailer only when the face check flags" stage with a re-score, phone and PC, default unchanged; (4) a GPU sweep of ADetailer denoise and steps per severity, Rob rates in To Rate; (5) severity tiers set ADetailer settings per image | waits | FACE-QUALITY-2 | [research](research/video_pathway.md) |
| CAT-RUN-1 | Settings-only model tests, group 1: 10 tests through the batch inbox on approved models (negative prompts, long prompt, native 2K, layout control, smoothing). Two need a saved recipe first (Klein Base 9B, FLUX.1 schnell). Run 22 December: tests 51, 53 and 78 (the asked camera and place changes did not show in any of the 3 Animate-2 clips). Left: 2, 4, 29, 30, 32 | waits | An idle-GPU slot; saved recipes for two of the tests | [run list](research/settings_only_tests.md) |
| CAT-RUN-3 | Group 3, partly done: Qwen-Edit ran 12 of 12 and did what was asked in 12 of 12 (rated 25 December); the FLUX realism LoRA failed its rating. Left: accept the on-disk Qwen-Image file name by hash and run the coloring arm; propose a LoRA for Qwen-Image 2.1 | ready |  | [run list](research/settings_only_tests.md) |
| CAT-RUN-4 | Group 4: 14 tests Rob starts or rates in the app (masked edits, SVD, LTX-2.5 clips with sound, smoothing or two shots, the VIDEO-06B sitting) | rob | Rob at the PC | [run list](research/settings_only_tests.md) |
| CAT-RUN-5 | Group 5: 15 video tests that need new job fields (SeedVR2, continue, helper LoRA); add an Align Motion field to that package. SeedVR2 2x ran 24 December: 7 of 7 up to 161 frames, worst 11,050 MiB | waits | A continue field in the batch inbox; a helper LoRA the owner names | [run list](research/settings_only_tests.md) |
| CAT-RUN-6 | Group 6: 13 tests the app's own model profile refuses today; each needs a new profile or workflow version. Klein with two references goes with COMFY-KLEIN-EDIT; the FLUX.1 tests and the Klein mask wait for their ComfyUI packages. Answered on 23 December: build all 13 profiles, FLUX.1 last. | ready |  | [run list](research/settings_only_tests.md) |

## Second looks, the retests

Tests that were closed before they could show a gain, in the order to run them. Each uses HARD-CASE-SET where it says so, follows the comparison rule of the gap experiments and ends in a blind sitting. No run changes a default. About 30 GPU hours in all.

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| WAN-LORA-RETRAIN | Train again with what the first run left out: both experts (was LORA-ID-09), full-size stills beside the 384x512 clips, two ranks; then the same hard-case rating | held | A reason to go on: the hard cases of 25 December showed no gain | [second looks](research/gap_experiments.md) |
| CHAR-VIEWS-RETEST | Approved views against the front picture on hard cases and across two shots of a storyboard; rule: the pack fails less often where the front picture fails, and is preferred more often (21 December: 12 of 12 in both arms, preference 4 to 0 for the pack) | waits | An idle-GPU slot (about 1.5 h) | [second looks](research/gap_experiments.md) |
| MOVE-SINGLE-POINT | Wan-Move with single-point paths as the judged arm (followed in 9 of 12 and 9 of 11, level with A14B on looks); bring peak VRAM under 11,776 MiB (over by 107 and 155 MiB) with fewer frames, a smaller size or block swap; find why a same-seed repeat differs. Ran 24 December, 16 of 16: only `--disable-dynamic-vram` kept all 4 clips under the limit, about 10 s slower; no flag made repeats identical | waits | A picture set for the judged arm | [second looks](research/gap_experiments.md) |
| CAMERA-WORDS-A14B | Camera words on plain A14B, three wordings each for low angle, orbit and a new place, as the control arm of VIDEO-11; the 22 December try used Animate-2, which follows its driver | waits | VIDEO-11-JUDGE, in the same sitting | [second looks](research/gap_experiments.md) |
| Z-IMAGE-TUNE | Better Z-Image settings: a grid of steps, shift and sampler, made on 24 December; the 2048 upscale rerun after PR 724; the Z-Detail-Slider refusal. The face pass at shift 9 was rated on 25 December: not shown | waits | His ratings of the grid in To Rate, then the score | [second looks](research/gap_experiments.md) |
| EYE-REPAIR-PASS | Eye repair by enlarging the whole face and redrawing the eyes with a short eye prompt at 0.5. Rated 25 December: fixed 5 of 6 and none worse; repairing only the eye strip fixed 3 and made 1 worse, so that way is not built. The app has none today, on phone or PC | ready |  | [gap experiments](research/gap_experiments.md) |
| EYE-REPAIR-GLASSES | "Repair eyes" breaks a glasses frame (1 picture, 2 runs), also without "glasses" in the not-this words, and changed the eye colour in 2 of 6. Done when a face with glasses is left alone or warned about, the colour follows the picture's own words when they name one, and Help says so | waits | PR 1574 | [gap experiments](research/gap_experiments.md) |
| ZIMAGE-FACE-PASS-PROMPT | Z-Image repairs faces at 0.3 to 0.5 but changes the person: try a short face prompt for the crop, on Z-Image's own pictures | ready | The GPU | [gap experiments](research/gap_experiments.md) |
| HAND-COUNT-REPAIR | No setting fixes a wrong finger count reliably (best 3 of 8): try many seeds and pick the best, or offer a new take. Candidate: "make 8 and show me all" for one hand | ready | The GPU | [gap experiments](research/gap_experiments.md) |
| REPAIR-COMFY-LIVE | One real repair of a ComfyUI picture from the PC and one from the phone with Forge off (PRs 1516 and 1517) | waits | An idle-GPU slot | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| COMFY-FOLLOWUP-LIVE | Check on the PC that a ComfyUI picture-to-picture job, and a new picture with a face pass, run with Forge off and do not start it | waits | An idle-GPU slot | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| FINISH-HARD-SOURCES | The finishing passes on sources that need them (a soft 480p clip, a flickering one, a dark one), the enlarged ones looked at on the PC as well (phone copies are encoded again; the tie of 22 December was three pairs on one clean clip) | waits | An idle-GPU slot (about 1 h) | [second looks](research/gap_experiments.md) |
| PROMPT-RELAY-LONG | Timed prompts where plain prompts fail: three or more actions in order, and 161 frames, with our own window-aware node (the kijai node mis-times under context windows) | waits | A design for the node | [second looks](research/gap_experiments.md) |
| MAGREF-TWO-PEOPLE | MAGREF only where A14B cannot go: two people, a person and an object, from reference pictures; mask and reference canvas wired in the test harness, a short step count | waits | MOVE-SINGLE-POINT first; an idle-GPU slot (about 3 h) | [second looks](research/gap_experiments.md) |
| LONG-CLIP-WINDOWS | The core context windows with `retain_first_frame` at 161 and 241 frames against RIFLEx (loop-free with it and without it alike: 3 of 6 at 161 frames, 1 of 6 at 241; one seed) | waits | An idle-GPU slot; goes with V64-MOTION-V14 | [second looks](research/gap_experiments.md) |
| BAKEOFF-CURRENT-RECIPES | Rate the unsettled pairs of the bake-off again with today's recipes (15 of 16 neighbouring pairs overlapped; PRs 1196, 1198 and 1243 changed recipes since) | waits | MODEL-RECIPE-CHECKS | [second looks](research/gap_experiments.md) |
| AI-ASSIST-VERDICT | A first quality verdict for AI Assist: Rob rates 20 rewrite suggestions blind, and the app counts accepted suggestions; then the real-picture test AI-VL-242 | ready |  | A stronger model on the Mac is the second arm once VIDEO-ADAPT-150 is set up; [second looks](research/gap_experiments.md) |
| PROMPT-TOOLS-MEASURE | A before and after sitting for the prompt optimizer and the prompt rewrites: ten prompts, old against new | waits | An idle-GPU slot | [second looks](research/gap_experiments.md) |

## Repository audit

Rules, lanes and overlaps: [packages-audit.md](packages-audit.md).

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| AUDIT-17 | Removal rule for phone feature flags. Make overdue flags a warning or a scheduled report first, so a date alone never turns main red. The parity study of 22 December lists the flags that are finished with | waits | 26 December, when the first flags turn 30 days old | [prompt](packages-audit.md) |
| AUDIT-26 | Two shared state modules move to a leaf package | ready | Runs with no other package open; Rob reviews | [prompt](packages-audit.md) |
| AUDIT-27 | One typed video intent for the PC tab, the phone and batches | held | Not picked on 13 December; AUDIT-28 helps it | [research](research/repo_audit.md) |
| AUDIT-30 | Untangle and retire the Operator Site | held | Not picked on 13 December | [research](research/repo_audit.md) |
| CODE-HEALTH-7 | The AppController sidebar contract (slice 7) | held | Approved for later on 28 November | [plan](../work_packages/CODE-HEALTH_appcontroller_executor_review.md) |
| AUDIT-20C-RECORD | After the first rated capability batch: run `python -m tools.qualification.system840 record-batch`, commit the ledger change, name the command in the batch inbox runbook (left by PR 886) | waits | A rated capability batch (the gateway was deployed on 16 December) | [research](research/repo_audit.md) |
| AUDIT-23C | Re-tune the 1.5 s / 0.75 s startup scan gaps; maybe defer the video-eval catalog and photo/OpenPose listing too | ready |  | From PR 998; [research](research/repo_audit.md) |

## Phone redesign

Shared rules, and the packages to split first: [packages-phone.md](packages-phone.md).

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| PHONE-UX-30 | An as-built page per screen | held | Parked by the owner on 21 December | [prompt](packages-phone.md) |
| PHONE-UX-16B | Move the remaining hard-coded phone strings (about 2,000 in 119 static files) into the labels file, splitting `labels.js` by feature first (300-line core cap); several feature-folder packages | held | Parked by the owner on 21 December | [research](research/phone_redesign.md) |
| PHONE-NOTIFY | Part 1, the gateway, is PR 1186; part 2, the events, is in review. Left: part 3, on and off switches on phone and PC, one real push to an Android and an Apple phone, and a notice for a running job that hangs. Whole plan: Web Push from the gateway (NOTIFY-BOUNDARY, NOTIFY-GATEWAY, NOTIFY-PHONE of the PHONE-UX-32 decision paper; move that paper into docs/roadmap/research). Owner chose design A on 20 Dec: the gateway sends, VAPID, fixed codes, no content. Events: Needs you, Run finished, Job failed or stalled, PC went offline, and the queue finished and quiet for over 5 minutes (not a stall or failure; tells him the GPU is free). Quiet hours 22:00 to 05:00 with a morning summary at 05:00. Part 3, the switches, is merged (PR 1245). Left: one real push to each kind of phone. | waits | A real Android and Apple phone | [research](research/phone_redesign.md) |
| LEARNED-LEFTOVERS | Left by LEARNED-1, 2 and 3-4 (PRs 1016, 1017, 1024): per-experiment Close as abandoned on the PC; reconcile the dry-run count 26 against the analysis 35; read-only check of find_starts on the live jobs DB and ledger (mode=ro); log gateway-side choice_unavailable refusals before the PC handler; PC 'Rate it' on finish_or_close; REVIEW_GATEWAY.md 'Learned' sections (close experiments, test start pictures, Restore, Got it, PC Test it). Add the missing Update on/off paragraph to REVIEW_GATEWAY.md | ready |  | [research](research/phone_redesign.md) |
| PHONE-UPLOAD-LIVE-CHECK | One picture and one MOV from a real phone through the live gateway; time the Motion Library import, which can hold decisions while it runs | rob | Sending one picture and one MOV from the phone | Left by PR 1174; [research](research/phone_redesign.md) |
| PHONE-UPLOAD-PC-CHECK-LEFT | Prove that ComfyUI reads the lossless mask. PR 1464 turns Display P3 into sRGB and refuses HDR clips, which would need tone mapping | ready | The GPU | Left by PR 1057; [research](research/phone_redesign.md) |
| CHAR-TRAIN-5 | Training-clips step. Rob 23 December: clips stay in the walkthrough beside pictures; the trainer takes its settings from WAN-LORA-RETRAIN | waits | CHAR-TRAIN-3B-LIVE | CHAR-TRAIN design section 7; [design](../work_packages/CHAR-TRAIN_character_training_in_the_app.md); [design](../work_packages/CHAR-TRAIN-WALKTHROUGH_design.md) section 8 |
| CHAR-TRAIN-6 | Memory measurement, trainer adapter, runner and training step | waits | CSE-3: the owner chose on 26 December "Button first, then training" | CHAR-TRAIN design section 7; [design](../work_packages/CHAR-TRAIN_character_training_in_the_app.md) |
| CHAR-TRAIN-7 | Checkpoint test, blind pick, six blind pairs of the trained LoRA against an edit (PR 1566), register and use in packs and clips | waits | CHAR-TRAIN-6 | CHAR-TRAIN design section 7; [design](../work_packages/CHAR-TRAIN_character_training_in_the_app.md) |
| CTW-4 | After the test: "what is wrong" checklist, fix table, one-tap fix rounds, versions | waits | CHAR-TRAIN-7 | [design](../work_packages/CHAR-TRAIN-WALKTHROUGH_design.md) section 6 |
| CTW-5 | Face only as the second type | waits | CHAR-TRAIN-3B-LIVE | [design](../work_packages/CHAR-TRAIN-WALKTHROUGH_design.md) section 6 |
| CTW-6 | Outfit, setting and style: one design note each, then build | waits | CTW-4 | [design](../work_packages/CHAR-TRAIN-WALKTHROUGH_design.md) section 6 |
| CTW-7 | Design note: where AI Assist advice fits the coach (reads the reference, names what the set lacks, proposes the fix after the test). Rob 23 December: "look for opportunities to utilize AI assist and plan for that eventuality" | waits | AI-LOOK-AGREEMENT | [design](../work_packages/CHAR-TRAIN-WALKTHROUGH_design.md) section 8 |
| PMF-4 | Full section editing on the PC | ready |  | Sonnet 5.5 High; PMF design section 11; [design](../work_packages/PACK-MODEL-FIRST_model_first_prompt_packs.md) |
| PMF-6 | Helper drafts: tags to sentences, side by side, yes per row | waits | PMF-4 | Opus 5.5 High; PMF design section 11; [design](../work_packages/PACK-MODEL-FIRST_model_first_prompt_packs.md) |

## Checks only Rob or his PC can do, and loose ends

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| PC-LOOK-REPORT | Keep or cut the automatic AI look, from its report (AUDIT-22B) | waits | 26 December, then Rob's choice | [research](research/repo_audit.md) |
| PC-FAULT-DRILLS | Fault drills, live-update rollback and a hung shutdown on the real PC (AUDIT-14, 20A) | rob | Rob running them | [runbook](../runbooks/fault_drills.md) |
| PC-WARM-FAMILY | GPU check of PR 876: a full-picture clip, then start-and-end within 120 s, is warm | ready | An idle-GPU slot; the PC app has carried PR 876 since the 16 December restart | [plan](research/video_64gb.md) |
| OLD-SESSIONS-ARCHIVE | Archive three sessions the app refused as live (CANNY-13-SQUARE-FIX, CI-OPENCV, RIFE-CONT-UNSMOOTHED; their PRs merged) | rob | Rob, from the sidebar | 19 Dec; [research](research/repo_audit.md) |

## Sound, LTX-2.5 and the Mac

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| AUDIO-A1 | First package of the sound phase: effects, ambience and music before dialogue, private use only | ready | A brief | Fable study of 21 December; [pipeline](../Subsystems/Video/VIDEO_PIPELINE.md) |
| AUDIO-A2-A9 | The other eight sound packages; split as they start | waits | AUDIO-A1; no downloads without Rob's yes | Fable study of 21 December; [pipeline](../Subsystems/Video/VIDEO_PIPELINE.md) |
| VIDEO-ADAPT-160A | Real clips on the MacBook, one at a time | waits | VIDEO-ADAPT-150 (step G) | [handoff](../work_packages/MACBOOK_handoff.md) |
| VIDEO-ADAPT-160B-G | The other six Mac packages; split when 160A merges | waits | VIDEO-ADAPT-160A; two need Rob's yes | [handoff](../work_packages/MACBOOK_handoff.md) |
| AUDIO-MODEL-TESTS | Test the sound models before building on them: effects, room sound, voices, lips, voice-first clips and music, with blind sittings. Answered on 23 December: test everything, voices and lips included, with the downloads and the small sound worker. List the total size and check free space first. | ready |  | [deep dives](research/deep_dives_2026-12.md) |

## Test matrix, catalogue and evidence

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| MATRIX-M8 | First full loop on the GPU. The smoke run of 24 December went through the app's own queue: SDXL, FLUX.1, Klein and Wan 5B were made; Animate-2 and Wan 2.1 are held in the app for the owner's yes. Left: read the times back from the next daily database copy; then Z-Image, Wan A14B and LTX (the owner's choice in the ledger), Qwen-Image (files) and Ideogram (no saved recipe) | waits | The next daily database copy; the owner's yes to the two held clips | tools/matrix; [research](research/repo_audit.md) |
| MATRIX-M9 | Retire the test harnesses the matrix replaces, one released family at a time | waits | Rob reads the MATRIX-M8 result | tools/matrix; [research](research/repo_audit.md) |
| MATRIX-VIDEO-CELLS | Video cells are queued since PR 1176. The 8 LTX-2.5 cells stay "needs owner" on purpose: which of them may the matrix run? | rob | The owner says which cells | Left by PR 1142; [research](research/repo_audit.md) |
| ANALYTICS-3 | Live figures from the app's own finished jobs | ready |  | PR 1124; [research](research/repo_audit.md) |
| EVIDENCE-NEXT-TESTS | The tests the ratings evidence asks for, about 6 GPU hours; choose from the 15 in the 21 December evidence study | waits | An idle GPU after CAT-RUN-1 | Fable study of 21 December; [research](research/repo_audit.md) |
| AI-LOOK-AGREEMENT | Scored on 25 December: the AI look flags 39% of the kept and 45% of the deleted pictures, so it does not tell them apart. Recommended: stop judging pictures by it | rob | Stop or go | Fable study of 21 December; see PC-LOOK-REPORT; [research](research/repo_audit.md) |
| CLIP-QWEN-EDIT-ROUTE | Start clips of a character from an approved still plus a Qwen edit | ready | A brief | [research](research/video_64gb.md) |
| EVIDENCE-FREE-SITTINGS | Two answers without the GPU: rate seeds 2 and 3 of the bake-off, and compare the SeedVR2 pairs at full size on the PC before it is removed | ready |  | [deep dives](research/deep_dives_2026-12.md) |

## Jobs, models and the PC app

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| IMG-LORA-CHECK-FINDINGS | Two test LoRAs were refused wrongly; Z-Image with a LoRA leaves almost no free RAM | ready |  | Runs of 20 and 21 December; [research](research/repo_audit.md) |
| JOB-OVERHEAD-TIMED | Time warm SDXL and ComfyUI jobs on the real app after PR 1522; about 0.5 s less per ComfyUI job is expected | waits | An idle-GPU slot | [repo audit](research/repo_audit.md) |
| MISSING-FILES-VIDEO-CHECK | One short MAGREF and one Wan-Move clip, to confirm the file check of PR 1122 (the batch inbox check is in, PR 1191; the two live clips have not run) | ready | An idle-GPU slot | PR 1122; [research](research/repo_audit.md) |
| HELD-BATCHES-CANCEL | Cancel the nine held `eval-catrun2-*` batches on the Queue panel; they already ran directly. Answered on 23 December: cancel all nine. | ready |  | GPU runs of 22 December; [research](research/repo_audit.md) |
| UNKNOWN-FAULTS-WATCH | What to note if the slow C: drive after a start or the hung phone tabs come back | held | A repeat | [research](research/repo_audit.md) |
| HOTSHOT-GIF | A short-GIF option with Hotshot-XL, maybe in the future (owner, 23 December: not now). Reopen only if a use for short GIFs turns up; if built, as our own ComfyUI node and never through the old web interface. Keep one copy of the model | held | A use case | Run of 21 December; [research](research/repo_audit.md) |
| RETIRE-VIDEO-LOW-YIELD | Hide the video engines that produced almost nothing kept (old A14B 4-step, Wan 5B, native SVD) from the pickers | rob | Rob's yes | Recount each before the change; Fable study of 21 December; [research](research/repo_audit.md) |
| HIDE-NOGO-MODELS | Hide image models already judged not worth it from the pickers | rob | Rob's choice per model | Fable study of 21 December; [research](research/repo_audit.md) |
| JOB-EVIDENCE-QUESTIONS | Five smaller questions: a one-tap delete reason, which rating path stays, favourites, the backlog from before December, and marking ledger rows proven by use | rob | Rob's answers | Fable study of 21 December; [research](research/repo_audit.md) |
| PC-LOOKS-1 | One look each on the PC: the Character Training tab, the "Words for a Model" window, the Analytics page, the status bar during a ComfyUI job, and the pack list with Ideogram chosen | rob | Rob at the PC, after the update | [research](research/repo_audit.md) |
| CNET-QUAL-CLOSE | Canny, Depth and OpenPose marked as tested in STATUS and the ledger; the ledger is also behind for Klein 9B, Qwen-Image and TI2V 720p. Not a docs-only close: the ledger says physical fidelity is not established, so the run evidence must be found first | ready |  | PRs 1115, 1120; [research](research/repo_audit.md) |
| MODEL-RECIPE-CHECKS | Two pictures per model, old settings against new, for the Dreamshaper Lightning, Klein base 9B and Juggernaut Z recipes | waits | Their pull requests (1196, 1198, one not opened) and an idle GPU | Model checks of 22 December; [research](research/repo_audit.md) |
| DISTILLED-SDXL | Fast SDXL files without metadata are listed and get a recipe or a warning; low-step recipes also reach the upscale and face passes; the old Dreamshaper preset is corrected or retired | waits | PR 1196 | Model checks of 22 December; [research](research/repo_audit.md) |
| BATCHCORE-ORIGINAL | Hide or delete the original of the repaired checkpoint. Answered on 23 December: delete the original, but only after that. | waits | The owner says the repaired copy is good | Model checks of 22 December; [research](research/repo_audit.md) |

## Phone, new on 22 December

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| PHONE-CHECKLIST-1 | One list for the owner, about 15 minutes on the phone: revoke the two phones unseen since November, press Queueing off and on once, try "pick the keepers", review a downloaded run with no signal, and the small looks collected in eight older rows | rob | The owner; the phone site was updated on 22 December | The eight rows are in Closed; [research](research/phone_redesign.md) |
| PHONE-KEEPERS-PC | Four-up "pick the keepers" in the desktop review, if the owner keeps the phone version | waits | PHONE-CHECKLIST-1 | Left by PR 1155; [research](research/phone_redesign.md) |
| PHONE-STORYBOARD-RUN | Open, edit and run a storyboard from the phone | ready |  | [deep dives](research/deep_dives_2026-12.md) |
| PHONE-FILM-JOIN | Join clips into a film from the phone | ready |  | [deep dives](research/deep_dives_2026-12.md) |

## Hosted checks and tests, from the 22 December study

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| CI-XDIST-MAIN | Tests in parallel processes on the main full run only, 20 runs compared for new flakes, then fewer shards. Follows the trial of PR 1246; read its result first | ready |  | [research](research/repo_audit.md) |
| CI-PLAN-PRO | GitHub Pro would run 40 jobs at once instead of 20 | held | The owner said not yet, 22 December | [research](research/repo_audit.md) |
| PHONE-E2E-PARALLEL | Phone tests in two processes (16 instead of 23 to 27 minutes); three tests then stop on a half-drawn page: find out whether the test or the app is wrong | waits | PHONE-E2E-UNSTEADY | Tried in PR 1131; [research](research/repo_audit.md) |
| TEST-PRUNE-2 | Mostly-mock files and constant-pin tests: keep the cases that run product logic | ready |  | [research](research/repo_audit.md) |
| FLAKE-WATCH | Four tests that failed once: process-tree kill, Klein temp folder, journey clean-up, preview cache | waits | A second sighting | The four rows are in Closed; [research](research/repo_audit.md) |
| SCORECARD-MONTHLY | The audit figures are measured again on 29 December, then monthly | waits | 29 December | [deep dives](research/deep_dives_2026-12.md) |
| SCAFFOLD-RATCHET | A size limit for tools and their tests; the complexity and exception checks record their scores; finished work packages are marked closed | waits | MATRIX-M9 | [deep dives](research/deep_dives_2026-12.md) |
| BRANCH-AUTO-DELETE | GitHub deletes merged branches by itself, and the old ones once. GitHub now deletes merged branches itself. Answered on 23 December: clear the old ones once, only those whose pull request is merged. | waits | The owner runs the clean-up script; agents may not delete remote branches | [deep dives](research/deep_dives_2026-12.md) |
| CI-PHONE-E2E-TIME | The phone browser tests run in parts, well under the 30 minute limit. After the first run: even out the parts, and mention them in the testing page | waits | PR 1194 | Run times of 22 December; [research](research/repo_audit.md) |
| CI-NIGHTLY-ALERT | A red nightly run is noticed the next morning, because tool tests no longer run on every push to main; decide whether the local gate and the Windows and FFmpeg lanes skip them too | ready |  | Left by PR 1193; [research](research/repo_audit.md) |

## Gap experiments, from the 22 December list

Nineteen questions, checked one by one and planned in [the experiment plan](research/gap_experiments.md). GPU runs go through the GPU line, one after another.

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| EXP-WAN-SETTINGS | Wan A14B settings. Rated 23 December: the 4-step default beat three-pass in 3 of 3 (three-pass moves more but ghosts or phases in 2 of 3); SVI at CFG 1.0 against 1.5 gave one each and a tie, with ghosting in both (WAN-GHOST-CAUSE). Rated 24 December: RIFE at 32 fps beat native in 3 of 3. Left: helper LoRA strength 0.90 against 0.40, not run because no suitable helper LoRA was available | waits | A suitable helper LoRA | Experiments 5, 7, 8; qual/reports/gpu-line-10/report.md; [research](research/gap_experiments.md) |
| EXP-COMFY-PARITY | ComfyUI against Forge, the rest: SDXL with a mapped sampler. Klein with Beta against Flux2Scheduler ran on 22 December: no difference in time; the sitting gpu-line-9-klein-sched-1222 waits for its rating. Klein with a LoRA, rated 24 December: ComfyUI better in 4 of 6, Forge in 2, near-identical pairs, no clear winner. The pack sets of 25 December are rated: see COMFY-PACKS-SDXL-RATE under Closed | ready | The GPU line | Experiment 6; [research](research/gap_experiments.md) |
| LTX25-TURBO-VERSION | A fast LTX-2.5 workflow version with the turbo distill LoRA | waits | LTX25-TURBO-DISTILL winning its trial | Experiment 19; [research](research/gap_experiments.md) |
| FINISH-PICK | Which finishing passes stay on the forms: RelayVSR took 21 s and SeedVR2 143 s with no visible difference. Smoothing, rated 24 December: the 32 fps clip beat the plain one 3 of 3, about 17 s extra | waits | FINISH-HARD-SOURCES, then Rob: keep or remove SeedVR2; the tie was on one clean clip seen at 1280 px | Experiment 7; [research](research/gap_experiments.md) |

## Left over from the 22 December packages

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|

## Left over from the 23 December packages

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| HELP-WIKI-REST | HW-6 is PR 1581. Left: the phone's help search finds a page by its other names, then the text steps T-1 to T-7 that are not in yet, and HW-7 after T-1 and T-2 | waits | PR 1581 | [design](../work_packages/HELP-WIKI_design.md) |
| MOTION-SCENE-ANGLES | Three or four views of the person made from one picture and checked for likeness; the best view is used for each part. Goes with CTW-3 | waits | MOTION-SCENE-RUN | [design](../work_packages/MOTION-SCENE_design.md) |
| MOTION-SCENE-RUN | GPU test: person put back once over the whole row, against after every clip; one picture, three lines, two seeds, about 100 to 140 minutes. It has no harness yet: build one first | waits | A harness package, then a free GPU line | [design](../work_packages/MOTION-SCENE_design.md) |
| VIDEO-ADAPT-130-RUN | GPU run of the Wan 2.2 5B graph that writes its own MP4 (1.9.0) against 1.7.0; decide whether StableNew must count the frames in it | waits | The packs x models batch | [video pathway](research/video_pathway.md) |
| VIDEO-11-JUDGE | Blind sitting of the 37 camera-control clips, then a short Uni3C diagnostic (about 4 clips, 10 minutes). The Uni3C follow-up ran (strength 2.0 on both experts clearly moves; one seed, 4-clip sitting built). Next: strength apart from experts, more seeds, orbit and low angle; a lower speed or other LoRA pair for the Fun Camera truck moves | waits | A free place in To Rate | [video pathway](research/video_pathway.md) |

## Video and motion, 24 December

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| WAN-THREE-PASS-CLEAN | PR 1580 adds version 1.16.0 with the 18-step first pass: 2 of 2 clips through the app's job path without a ghost, about 1.8 times the time; 1.8.0 ghosts in 4 of 4. Left: a blind sitting, if it is to become the usual three-pass | rob | The owner says if it may become the usual one | [video pathway](research/video_pathway.md) |
| WAN-SVI-GHOSTS | Tested 26 December, two pictures and two seeds: 6 steps with shift 8 and 6 steps with uni_pc ghost in 0 of 4 at no extra time (6 steps as before: 2 of 4), 10 steps still 1 of 4. Next: 6 steps with uni_pc as a new version, then a landscape picture and a continued clip. No default changes | ready | The GPU | [video pathway](research/video_pathway.md) |
| WAN-LORA-PROOF | The hard cases failed on 25 December (WAN-LORA-HARD-CASES). Left: any later run for the Wan character LoRA first proves by pixel difference that the LoRA changes the clip | ready |  | [gap experiments](research/gap_experiments.md) |
| WAN-HELPER-STRENGTH | The helper LoRA arm 0.90 against 0.40 of the Wan settings test | rob | A helper LoRA the owner can use for this | [gap experiments](research/gap_experiments.md) |
| TTM-CUTOUTS | Judge the 8 new drag clips; some still show a second figure, so check the cut-outs and make cleaner ones before drawing on the phone. Later: pan inside an enlarged crop and a camera-move mode | rob | Drop it? The drawn drag lost in 6 of 6; painted-in pan edges won 3 of 3 and stay | [video pathway](research/video_pathway.md) |
| ANIMATE2-FINISH-LEFT | Finishing after an Animate-2 clip is on the phone (PR 1510) and the PC (PR 1523). Left: one real clip with a prepared movement and a finishing pass | waits | An idle-GPU slot | [video pathway](research/video_pathway.md) |
| VIDEO-HELPERS-DEFAULT-LEFT | PR 1582 fills the usual pair in only when its files are there, and a PC recipe keeps "no helpers". The mixed-engine refusal cannot come from the forms. Left: one real clip from phone and PC with the untouched pair | waits | PR 1582 | [video pathway](research/video_pathway.md) |
| PHONE-CLIP-BATCH-1000 | The phone sends at most 50 clips per action, the PC 1,000; raising it needs protocol and gateway limits and a deploy | rob | Does the phone need more than 50 clips per action | [phone redesign](research/phone_redesign.md) |
| FRAMES-AND-PICTURE-LIVE | Live checks: one new clip and one Continue from the phone that end on a chosen picture | waits | The next deploy | [video pathway](research/video_pathway.md) |
| MOTION-SCENE-LEFT | Motion scene left-overs: a picture per part (needs each segment to freeze its own original), rename and delete saved scenes, start from a clip in one click, movement-from-words and saving library clips on the phone, scene runs under Create > Recent, one-click movement-first only if the GPU test favours it, and a real-screen check of the new Storyboard save | waits | MOTION-SCENE-RUN | [design](../work_packages/MOTION-SCENE_design.md) |
| VIDEO-ADAPT-130-LEFT | A phone screen to compare registered video graphs, and an FP16 text-encoder arm beside TI2V-5B 1.7.0 | waits | A phone contract change and the FP16 model file | [video pathway](research/video_pathway.md) |
| FINISH-DEFLICKER-WEAK | Deflicker removes only about 40% of a strong flicker and no pass brightens a dark clip: add a brightness pass and a stronger deflicker | ready |  | [video pathway](research/video_pathway.md) |
| REFPACK-MOTION-LIVE | Run and rate one Animate-2 job from a ready-made movement and a character's start picture | ready |  | [video pathway](research/video_pathway.md) |
| REFPACK-PHONE-START-PICTURE | A character's start picture works on the phone only if that exact file is among reviewed pictures; a picture from elsewhere would need a new upload path | ready |  | [phone redesign](research/phone_redesign.md) |

## Pictures, models and ComfyUI, 24 December

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| REALISMARK-CHECK | Run the realismarkPlus LCM recipe once through the app on Forge and confirm the sampler name; the recipe itself is merged | ready |  | [repo audit](research/repo_audit.md) |
| FEWSTEP-CHECK | Make one picture at each new few-step recipe (SDXL Turbo, DreamShaper Lightning, Realismark, the two realistic-vision files), with the face pass; a face-only re-work of a few-step picture still uses normal settings and phone and PC show no line for the change; LoRA weights on few-step models are unchanged | ready |  | [repo audit](research/repo_audit.md) |
| QUEUE-CANCEL-LATE-RESULT | A result that arrives just after a plain Cancel is not recorded | rob | Allow cancelled to completed | [repo audit](research/repo_audit.md) |
| COMFY-HOLD-MANUAL-START | With automatic start off, a hold does not notice a ComfyUI started by hand | rob | Release by read-only health check, or keep Try again | [repo audit](research/repo_audit.md) |
| GPU-FAULT-HOLD-RECHECK | Decide whether outage recovery also waits while a card fault has no probe answer | ready |  | [repo audit](research/repo_audit.md) |
| FORGE-REQUEST-GUARD-LEFT | At Forge's next start check that the add-on's request check is active and the older-add-on warning is gone, and make one picture; a Forge without the add-on now takes 30 s to fail a face or hand job | ready |  | [repo audit](research/repo_audit.md) |
| COMFY-REQUEST-GUARD-LIVE | At the next ComfyUI start check the request guard is reported active, open its page and run one job | ready |  | [repo audit](research/repo_audit.md) |
| SILENT-SETTINGS-LEFT | A Z-Image LoRA tag with other capitals or spaces is refused only as a token; a negative LoRA weight is handled by PR 1288, check it on Z-Image. The negative weight on Z-Image was checked in the code on 24 December and is fine | ready |  | [repo audit](research/repo_audit.md) |
| GLOBAL-NEGATIVE-FACE | The face pass's "global negative" switch does nothing: with no negative of its own the pass takes the job's negative, global words included, even when the switch is off (SDXL on both engines, Klein on ComfyUI). Done: off means the global words are left out, and the request test says so | ready | PR 1572 | [repo audit](research/repo_audit.md) |
| REDRAW-CARD-DEAD-SETTINGS | The picture to picture card saves a model and a mask mode that no pack job uses, and ComfyUI ignores its width and height. Done: each one works or is taken off the card, and Preview names what an engine does not use. Also: Preview says that Klein's face pass uses its own steps, CFG and sampler | ready | PR 1572 | [repo audit](research/repo_audit.md) |
| COMFY-IMG2IMG-FOLLOWUP | Open img2img, and img2img plus face pass, on an existing picture for ComfyUI, and update the image status line | waits | COMFY-FACEPASS-BUILD comparison | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| ZIMAGE-FACE-DENOISE | Face pass strength on Z-Image Turbo: 0.4 came first in 4 of 6 on 25 December, never worse than the original, but it is less like the same person | rob | 0.4 as the default, yes or no | [gap experiments](research/gap_experiments.md) |
| ZIMAGE-DETAIL-SLIDER | A slider LoRA is refused for Z-Image Turbo because its header says only Z-Image; decide on evidence | ready |  | [repo audit](research/repo_audit.md) |
| ADETAILER-DEFAULT-DENOISE | Face repair defaults on SDXL: the owner's blind set of 25 December has 0.5 first in 6 of 6 (against 0.3 and 0.4), never worse than the original; steps and CFG by severity are in the next set. The owner judges damage more strictly than the sweep did (same class in 4 of 12, stricter in 7), so read its mild cases as moderate | waits | His set repair-faces-1225, then his yes to the new default | [gap experiments](research/gap_experiments.md) |
| FACE-REFERENCE-DEFAULT | The face-reference panel defaults to FaceID Plus v2, which scored far below InstantID; decide the default | ready |  | [gap experiments](research/gap_experiments.md) |
| ID-COLOUR-RECIPE | The rated InstantID settings look natural but miss the numeric colour line | rob | Adopt the recipe or change the colour rule | [gap experiments](research/gap_experiments.md) |
| INSTANTID-CHECK | One picture with InstantID chosen in the app (PC or phone), offer only face-folder pictures for a face, refresh the catalogue | ready |  | [repo audit](research/repo_audit.md) |
| PONY-V65-FLAT | One Pony checkpoint gives flat pictures; look for the cause (clip skip or score tags first) | ready |  | [gap experiments](research/gap_experiments.md) |
| VAE-BLEND-MILD | Three checkpoints have a blended built-in VAE and come out a little washed | rob | Make repaired copies or let a recipe carry the VAE | [repo audit](research/repo_audit.md) |
| VAE-IDEAS-NOTGAIN | Keep the two-people and face-picture cases for hard-case tests better: only one good two-faces candidate and few non-face-deleted sources | ready |  | [gap experiments](research/gap_experiments.md) |
| FACE-MATCH-LEFT | Check the face match line on a real phone and real results and the strong and fair limits against the owner's judgement | ready |  | [repo audit](research/repo_audit.md) |
| EVIDENCE-WINDOW-WRONG | Model evidence: false "two files share this name" through folder links, family unknown for several models, one setting that blocks every row said once, verdict and family clashes shown, saved recipes and ratings read; misleading byte-identity next step for matched profiles | ready |  | [repo audit](research/repo_audit.md) |
| MODEL-PAGE-LEFT | Model page: read job history once, time and view both pages with real records after the next update, share the wording between phone and PC, offer a verdict filled from past runs; removing any old window needs the owner | ready |  | [repo audit](research/repo_audit.md) |
| NEXT-TEST-FIXED-LEFT | LoRA weight and more-seeds tests for models with fixed settings, and the phone takes its no-test reason from the PC | ready |  | [repo audit](research/repo_audit.md) |
| NEXT-TEST-SEEDS-ONLY | A model with fixed settings and no LoRA gets a reason, no test. A "same settings, six seeds, how often good" test would show how often it gives a good picture, but is a new kind of study. Wanted? | rob | The owner says yes or no | [repo audit](research/repo_audit.md) |
| EVIDENCE-AI-LOOK | Run the AI look agreement again: 11 of 14 days covered; so far it flags kept and deleted pictures about alike | waits | 26 December | [deep dives](research/deep_dives_2026-12.md) |
| QWEN20-STEPS-LEFT | Phone Variation and Run again keep number step fields, and the phone's fast or best choice follows only the stage cards' model | ready |  | [repo audit](research/repo_audit.md) |
| PMF-BATCH-SETTINGS | Only the settings sentence on the older phone page is left; the batch part and the phone's LoRA filter came with PR 1366. Close it with the phone part of UXM-05 | ready |  | [repo audit](research/repo_audit.md) |
| MODEL-RECIPE-EXTRAS-LEFT | A recipe whose LoRA name is a path or very long is left out of the phone list; show it read-only with the reason. The reason is shown by UXM-05 | ready |  | [repo audit](research/repo_audit.md) |
| MATRIX-LEFT-24DEC | Matrix: run a real continue cell and let it take the family's own result, a second picture for first-and-last-frame cells, an inbox LTX LoRA field, test one real sitting, a redo for a withdrawn sitting, source picture beside edit cells | ready |  | [repo audit](research/repo_audit.md) |
| MASK-TOLERANCE | Measure the mask tolerance on a real masked inpaint and write the sent ControlNet unit into the PNG metadata | ready |  | [repo audit](research/repo_audit.md) |
| PMF-5-PHONE | From the phone, change a model section's LoRAs and embeddings and a pack's basic wording | ready |  | [phone redesign](research/phone_redesign.md) |
| PHONE-LORA-PICKER-LEFT | The phone's picker shows only LoRAs in a row's words; those in the row's LoRA list cannot be changed for one run | ready |  | [phone redesign](research/phone_redesign.md) |
| PHONE-PICTURE-TOOLS-LEFT | Picture tools: the shared drawing part is in; add Change a part to the PC dialog and the same names in PC Review, then one real job per tool from the phone, including a turned photo, and look whether the start values change enough | ready |  | [design](../work_packages/PHONE-PICTURE-TOOLS_design.md) |
| COMFY-SDXL-RARE-SCOPE | Pose, canny, depth, inpaint, outpaint and face reference also on ComfyUI after the face pass; no hires pass (owner, 23 and 25 December), upscale later | waits | COMFY-FACEPASS-BUILD | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| COMFY-FLUX1-GGUF | FLUX.1 stays an option and comes last; the installed files need a GGUF node, an own loader or another download | held | Whether FLUX.1 is used | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| COMFY-DETECTOR-COPY | Make sure the two converted face and hand detector files are in the off-PC copy; converting again changes their hashes | ready |  | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |

## Phone and PC, 24 December

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| PC-HELD-COUNTDOWN | The PC saves decisions at once, so a countdown needs a hold; also check the strip with a long lane name and a real clip, and the missing Kept star | rob | Drop the countdown or build a PC hold | [phone redesign](research/phone_redesign.md) |
| PHONE-LIVE-CHECKS-24DEC | One list of real-phone and PC checks: idle batch Approve and Cancel, backend status and saved-list age, small picture copies, Recent after closing a sheet, remade take after restart, Deleted lane, daily ten, open original, LoRA picker, expired pairing text, uploads, gateway service filter, app-update button | waits | The next deploy | [phone redesign](research/phone_redesign.md) |
| DEPLOY-ORDER-NOTES | Deploy the gateway before the PC app for the To Rate flow, the Deleted lane, the daily ten and the Ideogram edit button; the old phone page shows the new button without a name | waits | The next deploy | [phone redesign](research/phone_redesign.md) |
| TO-RATE-FAILING-SET | A set whose phone copy keeps failing keeps one of the three open places while retried | rob | Should a set that keeps failing give up its place | [phone redesign](research/phone_redesign.md) |
| RATING-REDRAW-CHECK | After Submit the phone may jump to the list from another screen; confirm that answers survive a redraw from sync on a real phone | ready |  | [phone redesign](research/phone_redesign.md) |
| DELETED-LANE-LIVE | The PC Deleted lane misses a file that leaves the archive by itself until the next full read | ready |  | [phone redesign](research/phone_redesign.md) |
| DEFECT-OUTLINE | Circle or trace the fault on a picture beside the delete reason: true regions to score AI looks against, later a masked rework from the phone; uses the shared drawing part (merges DELETE-DEFECT-MARK) | rob | Build marking the faulty place | [phone redesign](research/phone_redesign.md) |
| DELETE-OWN-LANE-DOCS | The gateway document still says phone and desktop do not show the Deleted lane, and the Cancel or Approve buttons of an idle batch | ready |  | [phone redesign](research/phone_redesign.md) |
| DAILY-TEN-CLIPS | The daily ten offers pictures only; clips need rating categories first | ready |  | [phone redesign](research/phone_redesign.md) |
| DAILY-TEN-BUSY-QUEUE | The day's ten are made only while no job runs; check after some days and make them between two jobs if late | ready |  | [phone redesign](research/phone_redesign.md) |
| APPROVED-CLEANUP-LEFT | Approved deletes not yet done: old temp and test folders, two old ComfyUI versions and the two full Ideogram 4.6 files, after checking no model lives only there | ready |  | [repo audit](research/repo_audit.md) |
| WHY-ROWS-DROPPED | For character views, the clip face pass, the movement editors and the motion library, look once for what is missing before dropping anything | ready |  | [deep dives](research/deep_dives_2026-12.md) |
| RETIRE-AND-HIDE-FACTS | Before hiding engines or models, find what blocks Wan Animate, whether it has a use, and why the other models do not run | ready |  | [repo audit](research/repo_audit.md) |
| PC-DEAD-WIDGETS | Remove the uncalled pack-apply method, the unused window wrapper, the always-empty run button and two no-op test stubs | ready |  | [repo audit](research/repo_audit.md) |
| PHONE-CHARACTER-WALK | The walkthrough's Rate button opens To Rate, not the character's own task | ready |  | [phone redesign](research/phone_redesign.md) |
| ANALYTICS-DOC | Describe the analytics and face-model gateway features and the pending total in the gateway document, say Tap on the phone, and split the document (owner decision; 196,808 bytes against a 40,000 cap) | ready |  | [repo audit](research/repo_audit.md) |
| FROZEN-DOCS | Several frozen documents over their size limits need condensing so records can be added: testing, image pipeline, model profiles, eval kit, code map (add the experiment close rule) and the PC review runbook (H key). Also the queue document: it does not describe the failure brake, and with the architecture page it still says an interrupted job is never run again by itself; and the model profiles page still says Klein base 9B has no profile | ready |  | [repo audit](research/repo_audit.md) |
| ARCH-CRASH-TEXT | The architecture text describes crash recovery differently from the code | ready |  | [repo audit](research/repo_audit.md) |
| STATUS-DOCS-LEFT | The limit records still say some GPU runs are planned, the asset-store readme calls real folders junctions, and packages documents still say never auto-merge | ready |  | [repo audit](research/repo_audit.md) |
| PHONE-CONTRACT-ATTEST | Drop the unused attest fields; check whether the LTX limit arm can go through the batch inbox | waits | The next protocol version | [repo audit](research/repo_audit.md) |
| HELP-WIKI-LEFT | The draft pages are rewritten (PR 1378). Left: help ids for the PC screens without one, and pages for the 28 help ids the phone names that have none, so their info buttons stay empty (`help/gaps.json` lists the settings) | ready |  | [design](../work_packages/HELP-WIKI_design.md) |
| HELP-FACTS-GAPS | Never-measured values: latent upscale, joined films, SVD, face restore, outpaint, batch options, inpaint quality, SDXL sampler and denoise, video shift, camera words and smoothing | ready |  | [design](../work_packages/HELP-WIKI_design.md) |
| HELP-LOCAL-GATE-PHONE | The plain local gate leaves out the phone static-file rules, so a break shows only in CI | ready |  | [design](../work_packages/HELP-WIKI_design.md) |
| VIDEO-PROMPT-TOOLS-LEFT | Phone parts of the video prompt fixes stay open | ready |  | [video pathway](research/video_pathway.md) |
| DESKTOP-LANE-CHECK | Run the desktop video lane and narrow-window check when the desktop is free; the offline physical lane drives a workflow the picker no longer offers | ready |  | [repo audit](research/repo_audit.md) |

## Tests, CI and documents, 24 December

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| JOURNEY-PC-ONLY-FAILS | Golden-path journey tests that fail only on the PC (isolation guard counting an absent file, an engine seen from the live app) and why hosted CI passes | ready |  | [repo audit](research/repo_audit.md) |
| PACK-TESTS-STATE | Pack controller tests write UI state into the checkout and end with Tk menu errors on the PC | ready |  | [repo audit](research/repo_audit.md) |
| QUEUE-CONTROL-413 | The queue control API answers 413 with the body unread | ready |  | [repo audit](research/repo_audit.md) |
| FLAKES-24DEC | Unreliable tests to fix, not rerun: a serial pilot wait, the site output library preview, the queue control stop, the watcher that never exits, offline phone group download, a Mac desk timeout, a layout test and short waits in stand-ins | ready |  | [repo audit](research/repo_audit.md) |
| TEST-FAKE-MODELS-DISK | Finish upscale tests write about 11 GB of fake model files per temp folder; make them sparse | ready |  | [repo audit](research/repo_audit.md) |
| TEST-CACHE-MTIME | One Forge identity test rewrites a file without moving its time | ready |  | [repo audit](research/repo_audit.md) |
| TEST-LARGE-LOCAL | Tests that read the real library or time out on the PC: a ComfyUI SDXL end-to-end test and a long-frames test | ready |  | [repo audit](research/repo_audit.md) |
| PHONE-E2E-CLIPS-RACE | The open-clips helper can tap Review all before the Clips filter applies | ready |  | [repo audit](research/repo_audit.md) |
| CI-SKIP-CEILING-ON-PR | A pull request with only affected tests should check the skip ceiling per census kind, or name the tests added since main | ready |  | [repo audit](research/repo_audit.md) |
| CI-WINDOWS-LANE-SCOPE | Check which triggers of the Windows lane are still needed, and rebalance if a shard hits its time limit | ready |  | [repo audit](research/repo_audit.md) |
| CI-SHARD-ENV-LEFT | Selection follows whole helper files and could follow only borrowed names, if runs get too long; check the selection rules for cross-package breaks | ready |  | [repo audit](research/repo_audit.md) |
| CI-FAIL-CAUSES-LEFT | A late run answer can clear phone marks, a failed re-read after sending is not retried, and the fix proposals of the study | ready |  | [repo audit](research/repo_audit.md) |
| CI-XDIST-NEXT | Watch ordinary pull request times, then propose four processes for main's full runs too, drop the branch-name clause and balance shards | ready |  | [repo audit](research/repo_audit.md) |
| CI-XVFB-SECOND-SERVER | Coverage and FFmpeg jobs still let a second X server start, the same exit crash | ready |  | [repo audit](research/repo_audit.md) |
| PR-RUN-OLD-MAIN | Before reopening a pull request check its test merge is on the tip of main; the first CI job says how old the merge base is | ready |  | [repo audit](research/repo_audit.md) |
| COVERAGE-GUARD-SPEED | Measure both coverage guard sets at once and run the guard before pushing; make the selector rule tests cheaper | ready |  | [repo audit](research/repo_audit.md) |
| VERSION-IN-TESTS | Tests that copy a version from a shipped file should read it | ready |  | [repo audit](research/repo_audit.md) |
| TEST-SLOW-A-LEFT | Operator journey test still slowest; planner lane tests rebuild the import graph; dead timing entries; a few checks that no test fails on; a real window per test in one layout file | ready |  | [repo audit](research/repo_audit.md) |
| TEST-QUIET-STALL | Warn when the quiet test runner gets no CPU for minutes | ready |  | [repo audit](research/repo_audit.md) |
| CENSUS-TIMINGS-COMMIT | Read the refreshed timings and commit them by hand | waits | The first nightly report | [repo audit](research/repo_audit.md) |

## Mac and workers, 24 December

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| MAC-IMAGE-LIVE | The Mac picture route is merged and off by default (PRs 1354 to 1356, 1361, 1363); the picture pilot passed on 24 December: one SDXL picture made on the Mac, 11.7 s, file checked. Next: per-job routing (FARM-1A), then one job on each computer at the same time (not proven yet) | waits | The owner's yes to the pilot (FARM-2C-4) | [handoff](../work_packages/MACBOOK_handoff.md) |
| MAC-IMAGE-LEFT | Mac pictures: a metadata file, a held job that the second check refused could end plainly, renamed output between publish and history, and a helper that reports free memory and other AI programs | ready |  | [handoff](../work_packages/MACBOOK_handoff.md) |
| MAC-SETUP-AND-HELPER | Set up and use the Mac; hash models without filling the file cache; approve the new helper hash | waits | The owner's Mac set-up | [handoff](../work_packages/MACBOOK_handoff.md) |
| MAC-PILOT-CLEANUP | Clean the old pilot staging folders; repeat the pilot step after the next deploy | waits | No open Mac job | [handoff](../work_packages/MACBOOK_handoff.md) |
| MAC-STEADY-QUEUE | The Mac runs the steady validated queue while the PC runs experiments | waits | VIDEO-ADAPT-160A | [handoff](../work_packages/MACBOOK_handoff.md) |
| MAC-MODEL-SHELF | A model shelf on the network for the Mac; the first set is copied and checked; copy to local disk and verify, never load over the network | waits | Mac tests that need more models | [handoff](../work_packages/MACBOOK_handoff.md) |

## Home farm, staged

A study of 23 December. On 24 December the owner approved starting the first stages: a worker chosen per job, then the PC and
the Mac at the same time. The first stage and the design are done. Order now: FARM-2A-1 to 2A-5, 2B-1 to 2B-3, 2C-1 to 2C-3; then a
pilot that is off by default. Automatic 14B routing to the Mac stays off. Not covered: production use, more machines, purchases, private inputs on a worker.

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| FARM-0A | A monthly read-only report of job waits and GPU backlog | rob | The owner's yes | [handoff](../work_packages/MACBOOK_handoff.md) |
| FARM-15 | A price sheet for a larger or second GPU or a rented one | rob | The owner | [handoff](../work_packages/MACBOOK_handoff.md) |
| FARM-6 | Notice a stalled Mac job and alert after an age limit is built (PR 1400). Left: cancel a Mac job from phone and PC (the parts are in PR 1490), and a look at the first real alert | waits | The first real alert | [handoff](../work_packages/MACBOOK_handoff.md) |
| FARM-3 | Named worker profiles instead of one fixed Mac target, still one job at a time | waits | VIDEO-ADAPT-150 | [handoff](../work_packages/MACBOOK_handoff.md) |
| FARM-5 | A Workers section on PC and phone; overlaps the backend status line | waits | FARM-3 | [handoff](../work_packages/MACBOOK_handoff.md) |
| FARM-11 | Each output records its worker and device and learning keeps devices apart | waits | FARM-3 | [handoff](../work_packages/MACBOOK_handoff.md) |
| FARM-14 | Decode files returned by a worker in a limited process and harden workers | rob | The owner | [handoff](../work_packages/MACBOOK_handoff.md) |
| FARM-2C-4 | A watched pilot of one job on each computer, with a read-only report | rob | FARM-2C-3, then the owner's yes | [handoff](../work_packages/MACBOOK_handoff.md) |
| FARM-MAC-LIGHT | Qualify the Mac for lighter video (Wan 5B) and pictures against the PC, as input for choosing the worker by what it can do. A lighter 14B variant there needs the owner's yes first | waits | Mac runs by the Mac's operator | [handoff](../work_packages/MACBOOK_handoff.md) |
| FARM-MAC-REACHABLE | Check that the Mac answers before a job is claimed for it, and hold and try again if not; today an unreachable Mac fails the job although nothing was sent | ready |  | [handoff](../work_packages/MACBOOK_handoff.md) |
| FARM-MAC-HELD-VIDEO | A Mac video job caught by a restart between prepared and sent is held although nothing was sent; also offer release and queue again as a new job | ready |  | [handoff](../work_packages/MACBOOK_handoff.md) |
| FARM-7 | Automatic placement that never finishes later than the PC alone | held | Two months of records after FARM-2C-3; before that only a shadow mode that records its choice and moves nothing, checked with the six-job example from the 24 December measurements, load and transfer time included. 14B never goes to the Mac by itself | [handoff](../work_packages/MACBOOK_handoff.md) |
| FARM-8 | A verified model manifest and read-only shelf workers copy from | held | FARM-3 | [handoff](../work_packages/MACBOOK_handoff.md) |
| FARM-9 | A worker helper for Windows and Linux | held | A second machine that clears the enrolment line | [handoff](../work_packages/MACBOOK_handoff.md) |
| FARM-10 | Per-worker house rules | held | A worker someone else uses | [handoff](../work_packages/MACBOOK_handoff.md) |
| FARM-12 | A finishing lane on a second machine | held | A finishing stage of 15% of a job or more | [handoff](../work_packages/MACBOOK_handoff.md) |
| FARM-13 | Whole training jobs sent to a worker | held | CHAR-TRAIN-6 and FARM-2C-3 | [handoff](../work_packages/MACBOOK_handoff.md) |

## Housekeeping, 24 December

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| D-DRIVE-LINK | Disk clean-up, approved: turn same-drive duplicate models into links (about 82 GB), then count last use of the SDXL checkpoints for the owner to pick from; keep the scan folder until both are done. Also two large LTX files may be identical | waits | StableNew, Forge and ComfyUI closed | [repo audit](research/repo_audit.md) |
| WORKTREE-LEFT | Old temporary folders and branches left by packages; the merged delete-own-lane-2 branch came back and holds nothing | rob | The owner runs the deletes | [repo audit](research/repo_audit.md) |
| BACKEND-LOG-NOISE | Forge start logs an error for a list Forge does not have, the learned phone section takes 26 s to build, and one app start failed silently once | ready |  | [repo audit](research/repo_audit.md) |

## Smaller left-overs, 24 December

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| CLIP-ORIGINAL-UNPUBLISHED | A clip made from or continued from an unpublished picture cannot open its start picture on the phone; needs a PC to gateway picture route | ready |  | [phone redesign](research/phone_redesign.md) |
| SHUTDOWN-REQUEUE-LEFT | When the forced exit cannot close the job database, a hung job already re-queued runs again at next start; decide whether to record it as interrupted | ready |  | [repo audit](research/repo_audit.md) |
| ENGINE-ROWS-UNUSED | A conditioning helper with no caller shows the newest engine version, not the approved one; remove it or use the picker's rule | ready |  | [repo audit](research/repo_audit.md) |
| PHONE-NOTIFY-LEFT | A switch change is lost if the app closes before reaching the gateway, a replaced browser subscription is repaired only at app start, Firefox cannot subscribe, and a hung job sends nothing | ready |  | [phone redesign](research/phone_redesign.md) |
| CRASH-REQUEUE-LEFT | Fault drill with a job that has made nothing; native SVD, training and film assembly record no dispatch marks | waits | The next deploy | [repo audit](research/repo_audit.md) |
| V64-LORA-LIVE-CHECK | GPU check of an imported Wan LoRA: high, low, both, with built-in helpers, linked while ComfyUI runs and from the phone | ready |  | [video pathway](research/video_pathway.md) |
| V64-LORA-LIBRARY-PAIRS | One library entry holds a high and a low file so a paired LoRA takes one helper slot | ready |  | [video pathway](research/video_pathway.md) |
| KLEIN-OVERHEAD | Find the about 2.3 s per Klein picture spent outside ComfyUI's own run, and time both engines with a new prompt each picture | ready |  | [gap experiments](research/gap_experiments.md) |
| LIMITS-V34-LTX-BASELINE | The LTX V34 limit needs a RAM baseline before a new floor | ready |  | [video pathway](research/video_pathway.md) |
| FACE-LICENCE-RECORD | Record in the design decision table that the owner's face-model licence decision also covers the in-app face match | ready |  | [repo audit](research/repo_audit.md) |
| POSE-PORTRAIT-SIZES | Pose figures are stretched at portrait sizes other than 3:4; a fix changes the pixels of the drawn figures | rob | Whether portrait sizes other than 3:4 keep figure proportions | [repo audit](research/repo_audit.md) |
| PC-BUTTON-LOOK | Look once at the Remove old pose reference button in the running app | ready |  | [repo audit](research/repo_audit.md) |

## Left over from the 24 December day packages

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| BRAKE-ALTERNATING | A bad model whose jobs alternate with working ones is never held, because any success restarts the count; count per model | ready |  | [repo audit](research/repo_audit.md) |
| PC-MOTION-CONTINUE-HELPERS | Check whether the PC has its own motion-driven continue path that drops helper LoRAs without saying so | ready |  | [video pathway](research/video_pathway.md) |
| KLEIN-RECIPE-LISTS | A recipe bound to the Forge Klein name is also listed when ComfyUI's own Klein entry is the chosen model; say when Klein's locked settings replace a recipe's own. The say-so part is in UXM-05 | ready |  | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| PHONE-ENGINE-REFUSAL-REASON | Phone actions other than a pack run give the reason when an engine refuses | ready |  | [phone redesign](research/phone_redesign.md) |
| UPSCALER-FOLDERS-OFFLINE | The offline upscaler list also reads the DAT, HAT, SwinIR, ScuNET and RealESRGAN folders and Forge's own model folder | ready |  | [repo audit](research/repo_audit.md) |
| PC-RATE-CLIPS | Rate a clip from the PC Review list | ready |  | [repo audit](research/repo_audit.md) |
| RATING-RESULT-REFRESH | A set's "On its way" screen updates by itself when the PC confirms it | ready |  | [phone redesign](research/phone_redesign.md) |
| BACKUP-SHARE-HANGS | An off-PC share that hangs without an error is shown as a failure | ready |  | [repo audit](research/repo_audit.md) |
| LANE-UP-SWIPE | An up swipe on a lane item that is not held shows the Favorite hint and does nothing; no hint, or make it work | ready |  | [phone redesign](research/phone_redesign.md) |
| REPLAY-REFUSAL-NAMES | Phone retry and more-like-this name the missing upscaler, the phone contract text lists that refusal, and the LoRA slider's arrows stay in range | ready |  | [phone redesign](research/phone_redesign.md) |
| VIDEO-GAPS-FRESH | Fresh clips write their scratch pictures with fast compression, as Continue does (2 to 17 s per clip), and one is timed | ready |  | `video_export.py`; [video pathway](research/video_pathway.md) |
| CONT-UPSCALED-ROOT | A Continue from an upscaled and smoothed clip cannot mix frame sizes: use the whole cut when they differ, with a test | ready |  | [video pathway](research/video_pathway.md) |
| TEST-VL220-RUN | Record the swallowed memory-sampling error in the VL220 test, then run the file once on the PC | ready |  | [repo audit](research/repo_audit.md) |
| OUTPUT-INDEX-WITHOUT-GATEWAY | With the Site connection off by default (PR 1386), nothing refreshes the Output index until the phone gateway is reached, so the PC's daily ten can miss new pictures | ready |  | [repo audit](research/repo_audit.md) |
| FORGE-REQUEST-GUARD | Tighten the checks on requests sent to Forge, then one trial run | ready |  | Review of 24 December, kept on the PC; [deep dives](research/deep_dives_2026-12.md) |
| LOOPBACK-SMALL-HARDENING | Small hardening steps for the PC's local listeners | ready |  | Review of 24 December, kept on the PC; [deep dives](research/deep_dives_2026-12.md) |
| LOCAL-DATA-RIGHTS | Review the folder rights of StableNew's data folder on the PC | rob | The owner's yes to run it | Review of 24 December, kept on the PC; [deep dives](research/deep_dives_2026-12.md) |
| PC-AFTER-UPDATE-1224 | One list of looks after the next update. PC: "Model file catch-up" log lines, first real off-PC copy, Refresh with a new pack, the window for continuing several clips, a held clip, a model picked from a subfolder, opening the Site. Phone: To Rate refresh and Submit words, clip redo finishing and the helper question, the longer pack preview label. Also: one Forge manifest with its modules, a clean off-PC copy in the log, no made-up test errors in the live logs, the LoRAs labelled qwen_image_2 listed for Qwen-Image 2.1 on both sides, and the Help window (F1 on a control, search, Back, the guidance tick) Also: the lookup of one real LoRA and one label by hand, on both sides; the Preview's list of what will run (length, wrapping, the clip "Why?" list); a pack saved in Prompt shown in Generate; the pickers in alphabetical order; the recipe tabs | waits | The owner or a free screen | [repo audit](research/repo_audit.md) |
| CI-OWN-RUNNER | Own runners for the hosted checks: not for pull requests of a public repository; at most isolated, for our own nightly tests | held | The owner, if 40 hosted jobs at once are still too slow | [repo audit](research/repo_audit.md) |

## Left over from the 24 December second wave

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| COMFY-CUTOVER | ComfyUI becomes the engine Automatic picks, one kind of job at a time, by filling the proven list; Forge stays for what is not built. Done with the owner's yes of 25 December: text to picture for Klein 4B (PR 1537), SDXL and Z-Image (PR 1542). Left: see a real job of each run on ComfyUI under Automatic after the app update; then Klein with a LoRA, the face and hand passes, and picture to picture as each is proven | waits | A real job of each kind under Automatic | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| COMFY-FACEPASS-CHECKS | The checks the face pass comparison does not make: the latent mask limits the redraw, SDXL img2img at several denoise values with and without variation seed, and the variation node's real step count | waits | COMFY-FACEPASS-BUILD | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| LIVE-PICTURES-1224 | One real picture each through the app: a Qwen edit (768x1024, fixed seed, manifest checked), a Klein pack with its negative words, a pack whose recipe sets the LoRA strength, and a Qwen-Image 2.1 LoRA labelled qwen_image_2. Also one Klein edit queued from the phone, looking at its result page | waits | An idle-GPU slot | [second looks](research/gap_experiments.md) |
| CARD-SETTINGS-ONE-PICTURE | One real Forge picture each for tile size, batch mode, img2img upscale with face restore, and a kept-part mask | waits | An idle-GPU slot | [repo audit](research/repo_audit.md) |
| TURBO-NEGATIVE-APP | The winning method in the app: a new Qwen 2.1 Turbo profile version with its negative field open; Z-Image Turbo goes with COMFY-ZIMAGE-LEG | rob | Drop it or test again: both sets closed without showing a gain | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| QWEN21-CFG-NEGATIVE | Odd bodies on Qwen-Image 2.1: CFG above 1 with a negative prompt on the normal model, against today and against 20B at CFG 4, same prompts and seeds | rob | Drop it or test again: both sets closed without showing a gain | [second looks](research/gap_experiments.md) |
| TURBO-NEG-TESTS-SPLIT | Three of the guidance node's tests need torch and are skipped on hosted CI; split them so the rest runs there | ready |  | [repo audit](research/repo_audit.md) |
| PROFILES-RECOMMENDED-PROOF | Every model in the picker has a recommended Custom profile since 24 December, but none was tried with a picture; one uses a sampler only Forge has | ready |  | [second looks](research/gap_experiments.md) |
| KLEIN-PHONE-MARKS | The phone keeps pack marks per model family, so Klein on ComfyUI, on Forge and 9B share one set; keep them per model (display only) | ready |  | [phone redesign](research/phone_redesign.md) |
| KLEIN-NEGATIVE-SHOWN | The PC Prompt tab shows the added global negative words, and the pack marks refresh when only those words or their switch change | ready |  | [repo audit](research/repo_audit.md) |
| KLEIN9B-COMFY-PROFILE | Klein 9B on ComfyUI: no profile yet, so Automatic uses Forge; a trial fitted in 12 GB (peak 10.9 to 11.7) | ready |  | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| KLEIN9B-GGUF-SETTINGS | The two Klein 9B GGUF files finish normal jobs, but their settings were never compared | ready |  | [second looks](research/gap_experiments.md) |
| PHOTO-OPT-TILE-FACE | The Photo Optimize tab's own tile size and face restore still do nothing; count its saved values, then wire them | ready |  | [repo audit](research/repo_audit.md) |
| FORGE-FACE-MODELS | Forge has no face restore models, so the first use would download them; link the copies already on the PC first | ready |  | [repo audit](research/repo_audit.md) |
| OOM-FIRST-AID-LIVE | After the first real memory failure, read `MEMORY_FIRST_AID` in the log: did the unload free memory, and did the retry or the restart work? Proven with stand-ins only | waits | A real memory failure on the updated app | [repo audit](research/repo_audit.md) |
| CHAR-TRAIN-3B-LIVE | One real batch of 25 training pictures made, rated on the phone, topped up and exported; decide the from-behind and swim pictures (LORA-ID-04) | waits | An idle-GPU slot | [design](../work_packages/CHAR-TRAIN_character_training_in_the_app.md) |
| CHAR-TRAIN-PLAN-CHANGES | Change a picture plan's outfits and settings after its first batch, and add a group for hands with its own framing and wording | ready |  | [design](../work_packages/CHAR-TRAIN_character_training_in_the_app.md) |
| PHONE-LTX-LORA-SHEETS | The Again with changes and Continue sheets get the LTX LoRA field, and the phone says when a recipe's LoRA file changed, as the PC does | ready |  | [phone redesign](research/phone_redesign.md) |
| PHONE-E2E-UNSTEADY | PR 1450 steadied the phone tests and emptied the unsteady list. Left: the notifications tap, the recent continued clip and two rating tests, and one 30 s deadline failure of the sync test on Windows whose cause is unknown | ready |  | [repo audit](research/repo_audit.md) |
| CI-NEW-TESTS-UNRUN | Four pull requests of 24 December failed on their own new tests or the 800-line limit, because local tests were paused; such a session still runs the size check and its own new test files when no job runs | ready |  | [deep dives](research/deep_dives_2026-12.md) |
| LORA-SCAN-NEW | A new LoRA without a label: on a button press, look its hash up online and write the side file with base model and trigger words, as is done for checkpoints | ready |  | [repo audit](research/repo_audit.md) |
| RECIPES-TABS-PC-LEFT | On the PC: Use for an image recipe (no call picks a model and a recipe together yet), and a list of deleted image recipes, which the phone's text already promises | ready |  | [phone redesign](research/phone_redesign.md) |
| MODEL-FAMILY-PIN | A job keeps the model family it started with; today a registry refresh during a job that adds a file of the same name could change a later check | ready |  | [repo audit](research/repo_audit.md) |
| CTW-2-FACE-CHECKS | Face checks of a reference picture (one person, face width, head angle, unlike the rest); both screens say not checked yet | waits | A face score inside the app | [design](../work_packages/CHAR-TRAIN-WALKTHROUGH_design.md) |
| QUEUE-CHIP-ELAPSED | With one running job the PC's summary has no start time, so the queue chip probably shows no elapsed time; check in the app, then fill it in (`_build_running_job_summary`) | ready |  | [handoff](../work_packages/MACBOOK_handoff.md) |
| CTW-3-LIVE | One real set of 14 angle pictures of a character: does Klein edit turn the head as asked, and how alike are the faces; if not, the same with Qwen edit. Rated in To Rate | waits | An idle-GPU slot or the owner's tap | [design](../work_packages/CHAR-TRAIN-WALKTHROUGH_design.md) |
| USAGE-REPORT-DRYRUN | `tools/usage_report.py --pr N --dry-run` stops with an error on a Windows console when the pull request text has an emoji | ready |  | [repo audit](research/repo_audit.md) |
| TEST-REPO-CLOSE | Many tests never close their job database and leave it to the garbage collector; close it in the shared test environments | ready |  | [repo audit](research/repo_audit.md) |
| TEST-PRUNE-ALWAYS | 20 tests without a real assertion are on the always-run list | rob | Fix them, or leave them as they are | [repo audit](research/repo_audit.md) |
| HELP-BUTTONS | Buttons are not covered by the rule that a new control needs help | rob | Leave them out (recommended) or add them | [design](../work_packages/HELP-WIKI_design.md) |

## Left over from the 24 December evening wave

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| KLEIN-SIZE-512 | Klein 4B at 512x512 squashes the face of a full-length picture on both engines: warn at that size or leave it out | ready |  | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| KLEIN-FACE-TRIAL | The masked Klein face pass at 0.35 came first in 5 of 6 on 25 December (one tie, against 0.15 and 0.25), never worse than the original | rob | 0.35 as the default, and the not yet proven mark off | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| KLEIN-FACE-LORA-REVIEW | The pack builder's LoRA review reads the default Klein version and has no line for the face pass version. `prompt_pack_job_builder.py` is at 1,499 of 1,500 lines: split it first | ready | PR 1468 | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| COMFY-PACKS-LORA-MISSING | Three SDXL fantasy packs name a LoRA that is not on the PC: Forge leaves it out, ComfyUI refuses the job. Take it out of the packs or add the file | rob | Which of the two | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| COMFY-STALL-TRY | One try of the new stall rules on a really frozen, throwaway ComfyUI; and clips get the client id that pictures have, so that a prompt left by an earlier run is not taken for another program's | ready | The GPU for the try | [repo audit](research/repo_audit.md) |
| LEARNED-READERS-LEFT | Read the `parts` of the slow learned-list lines after the next update and take the largest; five more readers still parse the learning records themselves | ready |  | [repo audit](research/repo_audit.md) |
| FARM-PHONE-WORKER-ORIGIN | A job sent to the Mac from the phone is recorded as sent from the desktop; record the phone | ready | PR 1471 | [handoff](../work_packages/MACBOOK_handoff.md) |
| KLEIN-EDIT-SIZES | Klein edits of other picture sizes on PC and phone together; the Review edit takes only 768x1024 and 1024x1024, on Forge | ready |  | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| KLEIN-V8-PROOF | Make the Klein version that takes a LoRA and negative words the one a Klein job on ComfyUI uses. The comparison passed on 26 December (19 pictures, all 17 checks). Letting Automatic use ComfyUI for Klein with a LoRA is the owner's choice: the ratings of 24 December had ComfyUI better in 4 of 6, which missed the pass mark | ready |  | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| KLEIN-PACK-LORA-LIST | A pack whose LoRAs are in a separate list, not in the words, still loses them on ComfyUI with only a notice, and is refused when the Forge file is chosen with ComfyUI fixed | ready |  | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| QWEN-IDEOGRAM-DETAIL-PASS | Face and hand pass, and picture to picture, for Qwen-Image and Ideogram 4.6 on ComfyUI, reusing the SDXL pass | waits | COMFY-FACEPASS-BUILD | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| WAN-LARGER-SIZES | Offer 832x832 and 720x1280 for Wan A14B on PC and phone as a new workflow version; both ran on 8 December | waits | Test 75 of the run list, rated against 480p plus upscale | [video pathway](research/video_pathway.md) |
| COMFY-CLIP-RULE-RATINGS | The comparison harness keeps the old text encoder layer rule; correct it, and decide whether earlier ComfyUI against Forge ratings at CLIP skip 1 or schedule Automatic need a repeat | ready |  | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| QWEN20-LIGHTNING-PICTURES | Qwen-Image 20B at 8 steps with a LoRA and at four other sizes: six pictures on 25 December, no fault, 19 to 24 s each. Left: one picture made through the app | waits | An idle-GPU slot | [second looks](research/gap_experiments.md) |
| QWEN20-APP-DEFAULT-20 | The app's own defaults hold 20 steps, so a pack or run without its own steps can reach Qwen-Image 20B with 20 and stay there instead of 8. Decide whether a filled-in default counts as chosen | ready |  | [repo audit](research/repo_audit.md) |
| PACK-DEFAULTS-HIDE-PAGE | `ConfigManager.load_pack_config` fills what a pack does not say from the program's defaults, so without the override tick the Pipeline page's values never reach a job, while the batch dialog says they do. Correct the words; letting the page fill the gaps would change what runs and needs the owner | ready |  | [repo audit](research/repo_audit.md) |
| PHONE-HIRES-SWITCH | A switch for Hires fix on the phone's pack form; PR 1463 brought only the choice of its model | held | The owner said on 23 December: no hires fix on the phone | [phone redesign](research/phone_redesign.md) |
| TO-RATE-HISTORY-LEFT | Automatic verdicts of batch sets fill the rating history's outcome too; older answered sets get theirs once by hand | ready | PR 1448 | [phone redesign](research/phone_redesign.md) |
| RATING-FLOW-LEFT | Answered sets are noticed at once and not only at a compaction (24 sat unread); a set with a separate answer file can be saved as a learning outcome; the instructions name what disqualifies a picture | ready |  | [second looks](research/gap_experiments.md) |
| DAILY-TEN-FORM | The daily ten: not applicable for hands, the prompt shown, a question for eyes and anatomy, and no cards from the safety filter test | ready |  | [phone redesign](research/phone_redesign.md) |
| PHONE-SECTIONS-SLOW-LEFT | Count the slow section builds in the log again after the next update, lanes first. Known: lanes reads a job without outputs twice per build, the recipe extras walk the LoRA folder each time, and one status lookup lacks an index | ready |  | [phone redesign](research/phone_redesign.md) |
| PANEL-ETA-CLOCK | The running job's time left subtracts a UTC start from local time (`running_job_panel_v2.py`), so it is missing or wrong outside UTC | ready |  | [repo audit](research/repo_audit.md) |
| PACK-LIST-REFRESH | Refresh lists reads the whole pack folder on the screen thread, not timed with hundreds of packs; a named pack list on the Pipeline card still leaves a new pack out | ready |  | [repo audit](research/repo_audit.md) |
| WEBUI-WORDS-LEFT | Engine Settings and the readiness record still say WebUI where Forge is meant; the 14-frame text of SVD waits for the choice to keep or drop it | ready |  | [repo audit](research/repo_audit.md) |
| RECIPE-TITLE-STORED | Recipes the phone stored under an exact model's title before PR 1444 sit under an unknown model: read them as that model's, or leave them | ready |  | [phone redesign](research/phone_redesign.md) |
| BATCH-RECIPE-WORDS-LORAS | A recipe job from a batch file seems to use the recipe's settings but not its words and LoRAs (`src/app/batch_inbox/planning.py`; read, not run). Confirm, then apply them or say so in the report | ready |  | [repo audit](research/repo_audit.md) |
| FAVOURITE-WRITE-LOCK | `set_favorite` changes the favourites file without the store's lock, so PC and phone can overwrite each other | ready |  | [repo audit](research/repo_audit.md) |
| MATRIX-MISSING-CELLS | The matrix check calls six installed cells missing: three Qwen-Image 20B cells because it looks for one file name, three LoRA cells because no LoRA is named for the model | ready |  | [repo audit](research/repo_audit.md) |
| CATALOGUE-ROWS-LEFT | About 60 SDXL checkpoints of the 21 December batch have a time but no model entry, and five timings of 22 to 24 December are ranges without a run count | ready |  | [repo audit](research/repo_audit.md) |
| KLEIN-REWORK-LEFT | Klein in Review (PR 1435): the phone's greyed Rework line names ComfyUI (a new field in the phone contract), and the Klein edit from a batch file asks `picture_work_engine` like the others instead of picking its engine itself (`src/app/batch_inbox/image_edits.py`) | ready |  | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| PC-HOVER-LEFT | Hover help on the PC for the follow settings (line up, movement length, start frame), the recipe favourite and revision, and pack row variations; the phone has it (PR 1430) | ready |  | [design](../work_packages/HELP-WIKI_design.md) |

## Left over from the night of 24 to 25 December

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| AESTHETIC-SETTINGS-REMOVE | Remove the aesthetic settings: the Forge extension they need is not on the PC, so they do nothing and are now marked as not used | rob | Remove them, or install the extension | PR 1475; [repo audit](research/repo_audit.md) |
| SECOND-STAGE-NEGATIVE | A second SDXL stage (picture to picture) gets only its own negative words, never the job's, on both engines. Decide whether it should get the job's too; that changes what Forge makes | rob | Yes or no | PR 1474; [repo audit](research/repo_audit.md) |
| TWO-STAGE-PICTURE | One real SDXL picture with a second stage on Forge and on ComfyUI, the same seed, and compare them. The requests carry the same global words on both engines (checked 25 December, no picture made) | ready | The GPU | PR 1474; [repo audit](research/repo_audit.md) |
| TEST-PRUNE-1-LEFT | A learning completion callback that cannot be called logs an error instead of being skipped; the verified-file cache in `forge_klein_assets.py` cannot see a rewrite of the same size within one file-time step | ready |  | PR 1477; [repo audit](research/repo_audit.md) |
| UXM-05-LEFT | What will run, and why, for the other clip routes (clip again, continue, follow, motion scenes) and for a clip's finishing settings, on PC and phone. After the next update look once at the list in the running app | ready | Part of UXM-05 | PRs 1461 and 1476; [repo audit](research/repo_audit.md) |
| PHONE-CREATE-ASLEEP | The phone's Create feature loads at the start only because it listens for two events; load it when it is opened | ready |  | [phone redesign](research/phone_redesign.md) |
| PHONE-LOOKUP-OTHERS | Only clip requests are looked up by key after the phone app closed; the other kinds still are not | ready |  | [phone redesign](research/phone_redesign.md) |
| PHONE-CLIPS-STREAM | Clips of learning runs sit in the Learning section, so the Clips filter of Review home leaves them out and All can exceed Pictures plus Clips; a clips stream by kind would close it | ready | Low; PR 1483 | [phone redesign](research/phone_redesign.md) |
| CLIP-RATINGS-EDGE | A phone decision on a group of variants made before the PC's ratings have arrived can empty a PC rating; the phone gets ratings for about the 375 clips rated last, and none without the queue permission | ready | PR 1534 | [phone redesign](research/phone_redesign.md) |
| PC-RATINGS-LOOK | Look once on a real screen: Rate clip, Save frame, and one blind set to its end, then check that it is gone on the phone | waits | The owner or a free screen | PR 1478; [repo audit](research/repo_audit.md) |
| ANALYTICS-APPFILE | The app's own Analytics file is from 21 December, so the page misses the newer results. After the next update check that it renews itself from the catalogue folder in Engine Settings | waits | The folder setting in Engine Settings | PR 1479; [repo audit](research/repo_audit.md) |
| ANALYTICS-EXPERIMENTS-GPU | Of the 19 ranked experiments 6 are answered, 7 partly and 6 open; scripts for 1, 9, 12, 14 and 15 are written | ready | The GPU; 19 needs a model download | [repo audit](research/repo_audit.md) |
| CLIP-WORDS-LEFT | Check the words typed in the phone's Continue for picture-prompt syntax, as the PC does. The owner says how several text lines of one pack row are joined for a clip; today by a space | ready | PR 1482; the joining is his choice | [video pathway](research/video_pathway.md) |
| LORA-FITS-KLEIN | One Klein picture on ComfyUI, under Automatic, from a pack that names Forge's file, to see its negative words arrive | waits | An idle-GPU slot | [phone redesign](research/phone_redesign.md) |
| SOUND-LIVE-CHECK | Play one LTX take with the sound button on a real phone and see it in the library. The files are right (checked 25 December) | rob | Playing one take on the phone | PR 1484; [repo audit](research/repo_audit.md) |
| NOT-DECIDED-MARKS | Mark the old undecided learning pictures as not decided on the real data. Trial run done: 1,084 picture jobs from before 1 December; it can be undone. No screen shows the mark yet. Also measure how long the next tests take on each phone model page | rob | His yes to the marking | [repo audit](research/repo_audit.md) |
| LEDGER-PROVEN-BY-USE | Ledger rows proven by use: show a count of later real jobs beside a row, or let later kept results raise its status | rob | Which of the two | PR 1487; [repo audit](research/repo_audit.md) |
| COMFY-FOREIGN-WAIT | A job that waits behind another program's ComfyUI prompt gives up after 1,800 s or its share of the limit (PR 1469). Keep that, or let it wait on | rob | Keep it or not | PR 1469; [repo audit](research/repo_audit.md) |
| WATCHDOG-PROCESS-ID | The process id and exit code in the ComfyUI log line are those of its launcher, not of ComfyUI | ready | Low; PR 1480 | [repo audit](research/repo_audit.md) |
| MATRIX-PHONE-VALUES | The batch inbox refuses recipes with phone-only values such as the face pass; carry them. One live batch run is also still to do | ready | NIGHTLY-REAL-RUN, same files | [repo audit](research/repo_audit.md) |
| LEARNING-SCOPE-WORDS | The learning journal and its document say that phone pack runs use the Pipeline tab's current settings; check it, and correct the words if it is not true | ready | Low; see PACK-DEFAULTS-HIDE-PAGE | [repo audit](research/repo_audit.md) |
| CLOCK-TEST-FLAKE | A phone browser test of two running jobs fails now and then because a one-second clock moves on between two reads; accept the next second or stop the clock | ready | Low, test only | [phone redesign](research/phone_redesign.md) |
| SHEET-DRAFTS-SMALL | Boxes that still keep nothing when closed: album name, character forms, rating setup, learn builder name, variations wish, create from an item, follow-up seeds; the clip forms keep typed words but not the chips | ready |  | [phone redesign](research/phone_redesign.md) |
| RATING-SET-APP-CHECKS | App features that register a set themselves (lanes, learning, rating desk, picture step, daily ten, fix strength) skip the shared set checks, and most study builders say there is no prompt instead of showing each item's prompt | ready |  | [gap experiments](research/gap_experiments.md) |
| ZIMAGE-SAMPLER-CONFIRM | Ten new prompts, Euler/Simple and DPM++ 2M/Beta against today's Euler/Beta; the first set liked both better. A changed default goes to him only if one wins 7 of 10 | waits | His ratings | [gap experiments](research/gap_experiments.md) |
| BODY-FAULTS-PROMPT-KIND | Anatomy deletions follow full-body prompts across models, not one model or setting. Proposed: one rating set on that kind of prompt, comparing models and sizes | rob | Yes to the set | [gap experiments](research/gap_experiments.md) |
| CLIP-SKIP-OLD-RATINGS | Check which earlier Forge against ComfyUI ratings ran at CLIP skip 1 under the old rule, for COMFY-CLIP-RULE-RATINGS | ready |  | [gap experiments](research/gap_experiments.md) |
| PHONE-CONFIRM-LOST | A single-picture confirm whose answer is lost is only shown as maybe sent; reasons known only from the PC's lanes are not carried by a keep | ready |  | [phone redesign](research/phone_redesign.md) |

## Left over from the morning of 25 December

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| FARM-2C-2-LEFT | With one slot a Mac job closed before it was sent can still end as failed, and a prepared one stays open; kept so that one-job behaviour did not change | ready | Low; PR 1495 | [handoff](../work_packages/MACBOOK_handoff.md) |
| KLEIN-EDIT-PROOF | Proof pictures of Klein edits: 4 on Forge with one picture, 12 on ComfyUI with one and two pictures | waits | An idle-GPU slot | PR 1496; [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| PHONE-UPLOADS-CLEANUP | Pictures uploaded from the phone are never cleaned up, also when no job, picture or recipe names them. Decide whether old ones may go | rob | Yes or no, and after how long | PR 1496; [phone redesign](research/phone_redesign.md) |
| VARIATION-SEED-PROOF | Pictures with variation strength none, 0, 0.2, 0.2 again and 1, and the second seed alone, for Klein, Z-Image on both engines and Qwen-Image | waits | An idle-GPU slot | PR 1499; [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| VARIATION-SEED-LEFT | SDXL on ComfyUI mixes the second seed along the height, not per channel as Forge does; Klein edits ignore the variation; Automatic sends a variation job to Forge; Forge drops a seed resize without a notice; picture to picture reads another stage's value on each engine | ready |  | PR 1499; [repo audit](research/repo_audit.md) |
| PHONE-LEARNED-SLOW-LEFT | Read the slow-section lines of the first start with PR 1513. `learned` still over 10 s: the first read of rated jobs, the decision tables and the rest of the planner are next | ready |  | [phone redesign](research/phone_redesign.md) |
| FAVOURITES-RESTORE | Bring lost stars back: 74 of the 80 files are still kept. A dry run lists them first, because Keep was also the only way to take a star off; then one row per file, and the phone's own copy too | rob | The owner sees the list, then says yes | [repo audit](research/repo_audit.md) |
| STILL-DECISION-CREDIT | 504 picture decisions have no job id, many on stills saved by a clip job. Decide whether a Keep or Delete on such a still counts for that job's model and recipe | rob | Yes or no | [repo audit](research/repo_audit.md) |
| VAE-BLEND-MORE | Four more checkpoints have a built-in VAE unlike the usual one; test on pictures whether they look wrong | ready | The GPU; goes with VAE-BLEND-MILD | [repo audit](research/repo_audit.md) |
| CLIP-TAGS-DOUBLED | Container tags such as major_brand read back doubled in clips the app has tagged; small, and older than PR 1529 | ready |  | [video pathway](research/video_pathway.md) |
| PHONE-HELD-CANCEL-NOTE | A held cancel that worked while the phone app was hidden keeps its note until the next visit; with two pages open the second can say that it was not finished | ready | Low | [phone redesign](research/phone_redesign.md) |
| PHONE-MOVES-PC-OFF | With the PC off, moves and deletes look undone after 15 minutes. Count them from the first section the PC publishes afterwards; changes a rule in REVIEW_GATEWAY.md | ready |  | [phone redesign](research/phone_redesign.md) |
| REWORK-RETRY-LINK | A failed phone rework retried from Batches is a new job the phone does not know as a rework, so its result is not shown beside the original. Also name the route `POST /sync/v1/rework-ends` in the gateway document | ready |  | [phone redesign](research/phone_redesign.md) |
| PHONE-QUEUE-STOP-WAITING | One queue action the PC does not answer greys the other queue buttons for up to 10 minutes; after 15 s offer to stop waiting | ready | Low | [phone redesign](research/phone_redesign.md) |
| LOOKUP-JOB-DATABASE | The PC's lookup helper is told to open the live job database, while the package rules name the daily copy; use the copy in both | ready | Low; a file on the PC | [repo audit](research/repo_audit.md) |

## From the review and the afternoon of 25 December

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| CHAIN-3-RUN | Three clips in a row with the merged runner (PR 1289): does the person stay the same to the end | rob | Which people, and a yes | [video pathway](research/video_pathway.md) |
| OUTPUT-COPY-SWITCH | Switch on the copy of later marks in Engine Settings and see one new mark arrive. At about 18 GB a month the 300 GB limit lasts about 15 months | rob | The owner's tick (the app has it since 25 December) | [review](research/review_2026-12-25.md) |
| UXM-06 | A phone pack job reads the PC page's stage switches and randomizer (`src/app/site_phone_preview_host.py`), so the same request can give another job. Take them from the request, the pack and the defaults | rob | Decision D3; it changes some phone jobs | [design](../assessments/2026-12-24_ux_modernization/04_roadmap_and_work_packages.md) |
| TESTS-OWN-PYTHON | A separate Python for package sessions with the phone browser test tool, so those tests also run on the PC. Tests still wait while a job runs | rob | Yes to one install | [review](research/review_2026-12-25.md) |
| SECOND-READER-TRIAL | Two weeks: risky pull requests also get read by Codex and by a fresh Claude session, as advice; count the real faults each finds | rob | Yes to sending code to Codex | [review](research/review_2026-12-25.md) |
| MAC-ROUTE-WIDEN | Decide whether the Mac also gets pictures with a LoRA or a face pass; without that a second worker saves almost nothing | rob | The owner's choice, before FARM-2C-4 | [handoff](../work_packages/MACBOOK_handoff.md) |
| CONTROL-USE-REPORT | After 30 days of counting run `python -m tools.control_use report --days 30` and show the owner the list. Not counted: PC controls without a Help id, and keyboard use | waits | 24 January 2027, 30 days after the update of 25 December | [review](research/review_2026-12-25.md) |
| KLEIN-TWO-PICTURE-MOVE | Klein's two-picture edit "move the person into the other picture's place" on ComfyUI. 26 December, clothes named in the words: 6 of 8 on the first pair of people. On a second pair 4 of 4 into a full-length place; into a waist-up place 0 of 4, and 4 of 4 once the person picture was cut to the waist. Proposed build: an option that cuts the person picture to the place's framing first and names the clothes, with a Help line and no changed default. The cut is tested on one pair, one way | waits | The owner's ratings of the set move-person-1226 | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| QWEN20-FP8-REFUSED | Qwen-Image 20B fp8 was refused on ComfyUI as "not a registry-classified SDXL checkpoint"; find out why | ready |  | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| PHONE-QUEUE-RAW-NAMES | The phone's Queue shows raw stage names such as "video_workflow"; use the plain names | ready |  | [phone redesign](research/phone_redesign.md) |
| RECENT-RESTORED-SEEN | The restored state in Recent has no `seen` mark; small | ready |  | [phone redesign](research/phone_redesign.md) |
| DAILY-TEN-LOOK | Look at the daily ten window (PR 1515) on the PC's screen | waits | The owner or a free screen | [phone redesign](research/phone_redesign.md) |
| COMFY-PACKS-SDXL-FACE | Rated SDXL pack pairs, Forge against ComfyUI, with a face or hand pass; only 4 pairs had one so far and the proof asks for 8 | ready | The GPU | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| COMFY-ZIMAGE-COLD-START | The first Z-Image picture after a cold start took 238 s on ComfyUI against 41 s on Forge; later ones are faster on ComfyUI. Find out why | ready |  | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| VIDEO-SUBMIT-UNKNOWN | A video request with an unknown top-level field drops it without a word (a pose prompt was lost that way); refuse it or name it | ready |  | [repo audit](research/repo_audit.md) |
| SETTINGS-DEAD-REMOVE | Settings that reach no engine are named as not used since PR 1551. Proposed to remove: hypernetwork and its strength, styles, `lora_strengths`, `loop_type`, `variant_mode`, `refiner_compare_mode` and the old refiner section. Keep `randomization` and `max_variants` | rob | Which ones go | [repo audit](research/repo_audit.md) |
| PC-TABLES-REST | Give the most used other PC tables what Job History has since PR 1547: sideways scroll, narrow columns, remembered and lockable widths. Review, recipes and analytics first | ready |  | [phone redesign](research/phone_redesign.md) |
| PIPELINE-PANES-DRAG | Let the Pipeline tab's three columns be dragged and remembered | rob | Whether the owner wants it | [phone redesign](research/phone_redesign.md) |
| PHONE-HEADER-LOOK | The one-line header and the top buttons of long sheets (PR 1538) looked at on the phone; Submit in a rating and Save in the frame setup have no copy at the top | rob | The owner's look (the phone has it since 25 December) | [phone redesign](research/phone_redesign.md) |
| TEST-RACES-1225 | Four tests failed once each on 25 December in pull requests that do not touch them: a pack's ticked rows after a reload, a queue cancel while the page is left, a control without a name over a clip, and the live stream's closing message (0.1 s of slack in the test). Two storyboard tests ("under more") also fail in a plain Linux container but pass in CI. Fix the tests, or the page if a tick or a cancel can really be lost | ready |  | [repo audit](research/repo_audit.md) |
| UXM-08-REST | The rest of shorter forms: Continue and Again with changes on the phone, and the picture forms. Make a clip is done (PR 1560) | rob | The owner's yes | [phone redesign](research/phone_redesign.md) |

## Owner's UX package, 24 December

Approved by the owner on 24 December: these rows only.

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| UXM-17 | Three clickable layouts to compare on five tasks, PC and phone, with made-up data and no app code; built, checked for fairness and corrected on 24 December. The owner tries them and chooses | rob | Trying the three layouts | [phone redesign](research/phone_redesign.md) |
| UXM-T0-TESTS | The first round of usability tests on today's app; the results decide the layout and settings questions | rob | Send the test brief to the tester | [phone redesign](research/phone_redesign.md) |

## Forge only, last

ComfyUI is to become the main picture engine, so work that helps only Forge starts after everything above (owner, 22 December).

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| EXP-SDXL-SETTINGS | SDXL settings proven by blind pairs. Rated 25 December: Euler a lost 2 to 6 and Exponential 3 to 5, so today's sampler and scheduler stay; 35 steps and upscaling are still to rate. Then Pony and Illustrious, VAE choice, 5 to 8 LoRAs with negative weights, the character LoRA in the face pass. No hires test | ready | The GPU line | Experiments 1, 2, 3, 4, 12, 15; [research](research/gap_experiments.md) |
| EXP-ZIMAGE-RAM | Z-Image: free RAM with two LoRAs and over a long batch, the true 2048 upscale on FP8 and bf16. The face pass now gets shift 9.0 (checked 22 December). On 25 December the 2048 upscale on bf16 took free RAM to 4 GB and was stopped unfinished; the two-LoRA test needs a second verified Z-Image LoRA | ready | The GPU line | Experiments 9, 10, 14; [research](research/gap_experiments.md) |
| CNET-HELD-FORGE-WAIT | Fix or remove the test mode that waits for Forge to stop | ready |  | PR 1120; [research](research/repo_audit.md) |

## Closed

| Id | How it closed |
|---|---|
| MODEL-BOXES-EXTRA | The PC's ComfyUI path file names the patches folder since 26 December, and the app's own lookup finds the pose guide file there. ComfyUI itself is seen with the test picture of ZIMAGE-POSE-LITE-ON |
| CTW-ORDER | A record, not work: the order is kept by the rows CTW-3 to CTW-6 |
| ROADMAP-STALE-WAITS | Done 26 December in the pull request that adds this line; `roadmap_check.py --digest` names new ones |
| ASKED-EQUALS-SENT | PRs 1544 and 1551: slice A (SDXL and Klein 4B text to picture on both engines), and the settings nothing uses are named. Left: ASKED-EQUALS-REST, SETTINGS-DEAD-REMOVE |
| ORCH-HANDOVER-PACK | PR 1543. Left: ORCH-HANDOVER-CHECK |
| NIGHTLY-REAL-RUN | PRs 1540 and 1545: the run, the PC line and the switch. Left: NIGHTLY-RUN-PROOF, NIGHTLY-RUN-PHONE |
| RATING-SET-PILOT | PR 1541. Left: RATING-SET-APP-CHECKS |
| COMPOSE-SCENE-FORM | PRs 1552 and 1555: Follow a driver clip takes an optional setting picture on PC and phone. Left: COMPOSE-SCENE-LIVE, COMPOSE-SCENE-LEFT |
| COMFY-PACKS-SDXL-RATE | Rated 25 December, two sets: ComfyUI 14.5 points, Forge 9.5. Klein 4B packs 7.5 to 5.5 for ComfyUI; Z-Image 11 ties and 1 for ComfyUI. Left: COMFY-PACKS-SDXL-FACE |
| KLEIN-COMFY-NEG-LORA | PR 1550: version 8 takes a LoRA and negative words in one picture. Left: KLEIN-V8-PROOF, KLEIN-PACK-LORA-LIST |
| REWORK-LORA-WORDS | PR 1556 |
| WAN-GHOST-COUNT | Counted 25 December, four pictures: the three-pass 1.6.0 clip ghosts in 4 of 4, switching at step 3 also in 4 of 4, a finer first pass of 18 steps in 0 of 4 at about twice the time. No change of default. Left: WAN-THREE-PASS-CLEAN, WAN-SVI-GHOSTS |
| KLEIN-HAND-REPAIR | Not built. Rated 25 December: the Klein edit fixed 1 of the 4 soft or fused hands, and the rule set beforehand wanted 3; never worse than the original. The normal hand pass fixed 1 of 6 and made 1 worse. HAND-COUNT-REPAIR stays |
| PC-RATINGS-LEFT | PR 1534. Left: CLIP-RATINGS-EDGE |
| PHONE-KEPT-REASONS | PR 1536. Left: PHONE-CONFIRM-LOST |
| REFUSED-WORDS-LEFT | PR 1548. The readiness text for a transformer of unknown layout still says refused; check whether it runs before changing it |
| PIPE-QUEUE-WRAP | PR 1561. Preview text in a narrow window no longer wraps into a thin strip; still to be looked at in the real app |
| UXM-08-CLIP | PR 1560. Less used settings of Make a clip fold under More settings on the phone; the PC counts its changed ones |
| QUEUE-PAUSED-LINE | PR 1548 |
| SHEET-DRAFTS-REST | PR 1553. Left: SHEET-DRAFTS-SMALL |
| OUTPUT-COPY-RESTORE | PR 1559 and the first copy on 25 December: 8,279 kept or favourite files, 18.0 GB, and one test restore that matched. The copy never removes a file. Left: OUTPUT-COPY-SWITCH |
| MAC-JOB-COUNT | Counted 25 December: the Mac could take under one PC-hour a month with today's job kinds. Left: MAC-ROUTE-WIDEN |
| CONTROL-USE-COUNT | PR 1554. Left: CONTROL-USE-REPORT |
| COMFY-FOLLOWUP-HELD | PR 1528. Left: COMFY-FOLLOWUP-LIVE |
| VIDEO-DECISION-BACKFILL | PR 1530, then the run on 25 December with the owner's yes: 20 clips linked to their jobs; 8 stay unknown because nothing proves their job |
| FAVOURITES-LOST-STARS | PR 1530: a later Keep dropped the star; fixed. Left: FAVOURITES-RESTORE |
| CLIP-TAGS-LONG | PR 1529. Left: CLIP-TAGS-DOUBLED |
| REWORK-FAILED-STUCK | PR 1533. Left: REWORK-RETRY-LINK |
| PHONE-REQUEST-LOOKUP | PR 1532. Left: PHONE-LOOKUP-OTHERS |
| PHONE-EDIT-MODE-SETTINGS | PR 1532 |
| PHONE-TRY-AGAIN-FORM | PR 1532 |
| RATING-SET-BUILDERS | PR 1531. Left: RATING-SET-APP-CHECKS |
| COMFY-PACKS-PLAIN-LEAK | PRs 1512 and 1531 |
| MATRIX-EXACT-LEFT | PR 1535. Left: MATRIX-PHONE-VALUES |
| MODEL-CHECK-LIVE | The same work as MODEL-RETRY-AFTER-FIX, which stays |
| REPAIR-SETTINGS-SWEEP | Ran 25 December on new pictures; the results stay in the private report until the three repair sets are rated. Left: ADETAILER-DEFAULT-DENOISE, KLEIN-HAND-REPAIR, EYE-REPAIR-PASS, ZIMAGE-FACE-PASS-PROMPT, HAND-COUNT-REPAIR |
| REPAIR-ENLARGE-FIRST | The sweep of 25 December: enlarging alone did not hold up for hands. What works is in KLEIN-HAND-REPAIR and EYE-REPAIR-PASS |
| ADETAILER-HANDS-SWEEP | The sweep of 25 December confirms it: the normal hand pass repairs no wrong finger. See HAND-COUNT-REPAIR |
| COMFY-PACKS-RUN | Ran 24 December; the Klein 4B sets rated 25 December: ComfyUI better in 5, Forge in 3, same in 5, which passes the engine rule. SDXL is COMFY-PACKS-SDXL-RATE, the switch COMFY-CUTOVER |
| KLEIN-SIZES-GPU | Rated 25 December: 15 of 16 without a doubled body or border, which passes. One Ideogram picture at 768x1280 had a white bar. Left: KLEIN-SIZE-512 |
| IDEOGRAM-FAIR-PAIR | Rated 25 December: 4.6 looks better than 4.0 in 5 of 6, one tie; full precision shows no gain over 8-bit in 10 pairs. Keep 4.6 at 8-bit |
| COMPOSE-SCENE-RUN | Rated 25 December: the composed start was kept in 5 of 6, same person in 6 of 6, motion as good or better in 5. It passes. Left: COMPOSE-SCENE-FORM |
| QUEUE-PAUSED-WHO | PR 1526: phone and PC show who paused the queue and since when, with a notice after 30 minutes when jobs wait. Left: QUEUE-PAUSED-LINE |
| SHEET-TAP-OUTSIDE | PR 1525: Edit prompt and the three clip forms keep what was typed and show Start over. Left: SHEET-DRAFTS-REST |
| VIDEO-10B-BACKGROUND | Rated 25 December: the painted-in pan edge came first in 3 of 3, so camera pans pass; the drags lost (PHONE-DRAG-DRAW, TTM-CUTOUTS) |
| FACEMATCH-SHUTDOWN | PR 1507; the phone sync's part of the slow closings is PR 1498 |
| COMFY-PACKS-SDXL-AGAIN | Ran 25 December with plain prompts of our own: 40 of 43 pairs good, 3 name a LoRA that is not on the PC. Left: COMFY-PACKS-SDXL-RATE, COMFY-PACKS-PLAIN-LEAK, COMFY-PACKS-LORA-MISSING |
| WAN-LORA-HARD-CASES | Rated 25 December with both experts: the clip without the LoRA came first in 3 of 4, one tie. It fails |
| RATING-SET-PROMPTS | PRs 1512 and 1518: a set without the prompt or its inputs, or with near-identical pairs, is refused. Left: RATING-SET-BUILDERS |
| LORA-FITS-LEFT | PRs 1509 and 1521: LoRAs that do not fit or are not on the PC are named wherever they stand. Left: LORA-FITS-KLEIN |
| PACK-BUILDER-SPLIT | PR 1508 |
| PHONE-LEARNED-SLOW | PR 1513. Left: PHONE-LEARNED-SLOW-LEFT |
| FARM-2C-3 | PR 1514. Two slots can be switched on and are off; the pilot is FARM-2C-4 |
| MAC-RECEIPT-LONG-CLIP | PR 1514: with two slots the Mac's own thread waits up to 2 hours; with one slot unchanged |
| FAULT-TRIAL-GAPS | PR 1520 |
| MATRIX-EXACT-RECIPES | PR 1519. Left: MATRIX-EXACT-LEFT |
| JOB-OVERHEAD-SDXL | PR 1522. Left: JOB-OVERHEAD-TIMED |
| COMFY-SDXL-SPEED | Measured 25 December: 8.6 s on Forge, 8.9 s on ComfyUI. The rest went into PR 1522 |
| FARM-2C-2 | PR 1495. Left: FARM-2C-2-LEFT |
| FORGE-HIRES-MODULES | PR 1504; a real request without the field failed on 25 December. No live check: the owner no longer uses a hires pass (25 December) |
| KLEIN-EDIT-LEFT | PR 1496. Left: KLEIN-EDIT-PROOF, PHONE-UPLOADS-CLEANUP |
| VARIATION-SEED-OTHERS | PR 1499. Left: VARIATION-SEED-PROOF |
| VARIATION-SEED-REST | PR 1499. Left: VARIATION-SEED-LEFT |
| CI-FAULT-TRIAL-FIRST | Ran 25 December in 21 minutes; PR 1492 adds tests for faults it missed. Left: FAULT-TRIAL-GAPS |
| EXP-RIFE-SITTING | Rated 24 December: RIFE at 32 fps beat native in 3 of 3 (EXP-WAN-SETTINGS) |
| FAVOURITES-FALL | Studied 25 December: his habits changed around 7 December, not the pictures. Left: FAVOURITES-LOST-STARS |
| RESTORE-SOUND-TAGS | Checked 25 December: all 5 finished LTX files kept their sound and StableNew's tags; no code needed |
| FORGE-SILENT-SETTINGS | PR 1475. Left: AESTHETIC-SETTINGS-REMOVE, VARIATION-SEED-REST |
| TEST-PRUNE-1 | PRs 1370, 1428 and 1477. Left: TEST-PRUNE-1-LEFT |
| ZIMAGE-LORA-TEST-FLAKY | Fixed by PR 1416, checked in PR 1477 |
| UXM-05 | PC in PR 1461, phone in PR 1476. Left: UXM-05-LEFT |
| COMFY-SECOND-STAGE-WORDS | PR 1474. Left: TWO-STAGE-PICTURE, SECOND-STAGE-NEGATIVE |
| PHONE-START-SYNC-SPLIT | PR 1473. Left: PHONE-CREATE-ASLEEP |
| PHONE-UX-21 | PRs 968, 978 and 1473 |
| PHONE-SECTION-NEVER-ASKED | PR 1473; the phone's browser tests are part of the required full suite |
| PC-HIRES-ROWS-HIDE | PR 1489 |
| MATRIX-INBOX-SOURCE | PR 1489 |
| TEST-MACHINE-SETTINGS | PR 1489 |
| PC-CATCH-UP | PR 1478. Left: PC-RATINGS-LEFT, PC-RATINGS-LOOK |
| ANALYTICS-1-LEFT | PR 1479. Left: ANALYTICS-APPFILE |
| LEARNING-UNTESTED-MODELS | PR 1481. Left: REFUSED-WORDS-LEFT |
| ENGINE-SETTINGS-WINDOWS | PRs 1328 and 1481 |
| WAN-SPEED-LORA-KEYS | PR 1482: checked, the lines are harmless |
| CONTINUE-DIALOG-WORDS | PR 1482. Left: CLIP-WORDS-LEFT |
| VIDEO-11-HARNESS | PR 1482 |
| PC-REPORTS | Both reports made on 25 December from a daily copy |
| PHONE-UX-16-GUARD-2 | Already on main: the vocabulary test covers both cases |
| PHONE-UX-17A-PICTURES | PR 1483. Left: PHONE-CLIPS-STREAM |
| AUDIO-DO-NOW-LEFT | PR 1484. Left: SOUND-LIVE-CHECK, RESTORE-SOUND-TAGS |
| TURBO-RECORD-VETO | PR 1485 |
| WAN-THREE-STAGE-HELP | PR 1485 |
| IDEOGRAM40-BLOCKED-CARD | PR 1485. A structured caption counted objects no better than plain text (Ideogram 4.6, four scenes, 25 December) |
| PHONE-SINGLE-LORA-FILTER | PR 1486. Left: LORA-FITS-LEFT |
| KLEIN-FORGE-NAME-NEGATIVE | PR 1486. Left: LORA-FITS-LEFT |
| RECIPE-SAVE-EXACT-MODEL | PRs 1427 and 1444 |
| PHONE-PACK-EXTRAS-FIT | PRs 1366 and 1486 |
| AUDIT-22D-PHONE | PR 1487 |
| NEXT-TESTS-ON-ANALYTICS | PR 1487. Left: NOT-DECIDED-MARKS, LEDGER-PROVEN-BY-USE |
| MODEL-CATALOGUE-LEFT | PRs 1460, 1479 and 1487. Left: ANALYTICS-APPFILE |
| FARM-2C-1 | PR 1490. Left: the unsent Mac job of FARM-2C-2 |
| FACEPASS-HARD-CASES | Rated 25 December: not shown; the clip face pass stays as it is |
| TURBO-NEGATIVE-RUN | Both Turbo models rated, 24 and 25 December: not shown; the Turbo profiles stay without negative words |
| PHONE-LOADER-NARROW | PR 1465: 27 features instead of 32. Left: PHONE-START-SYNC-SPLIT |
| CI-FAULT-TRIAL | PR 1470: every month, 4 shares. Left: CI-FAULT-TRIAL-FIRST |
| COMFY-STALL-LEFT | PR 1469. Left: COMFY-STALL-TRY |
| STALL-BUNDLE-STILLS | PR 1458 |
| COMFY-RESTART-WATCHDOG-LINE | PR 1458 |
| PHONE-UPLOAD-REVIEW-SECTION | PR 1464, with the cancel fault |
| FARM-PHONE-WORKER-CHOICE | PR 1471: hidden while the Mac route is off. Left: FARM-PHONE-WORKER-ORIGIN |
| KLEIN-COMFY-3 | PR 1468: built with the masked method, offered and off by default. Left: KLEIN-FACE-TRIAL |
| PICKER-ORDER-LEFT | PR 1456 |
| PC-LEARNED-PARSE | PRs 1452 and 1467. Left: LEARNED-READERS-LEFT |
| KLEIN-COMFY-REVIEW-ENGINE | PR 1435 |
| UXM-01 | PR 1439 |
| UXM-02 | PR 1442. Left: WEBUI-WORDS-LEFT |
| UXM-03 | PR 1443 |
| UXM-04 | PR 1441. Left: PACK-LIST-REFRESH |
| UXM-10 | Design in PR 1445; the owner answered its three questions with yes on 24 December: he may publish a recipe on his own judgement before proof, favourites carry over as published and untested unless records show more, and qualified also needs a clean batch of 20 pictures or 5 clips on that computer. The packages that build it still need his yes |
| PHONE-SECTIONS-SLOW | PR 1437. Left: PHONE-SECTIONS-SLOW-LEFT |
| QUEUE-CANCEL-WAITING-ROW | PR 1440. Left: PANEL-ETA-CLOCK |
| FARM-2B-2 | PR 1436 |
| FARM-2B-3 | PR 1454: two slots behind a setting that stays off and is refused until FARM-2C-3. Left: MAC-RECEIPT-LONG-CLIP |
| KLEIN-COMFY-SIZES | PR 1451, wider than the row: Klein and Ideogram 4.6 take every size their makers name. Left: KLEIN-SIZES-GPU |
| PHONE-KLEIN-EDIT | PR 1457. Left: LIVE-PICTURES-1224 |
| PHONE-CARD-SETTINGS | PR 1463. Left: PHONE-HIRES-SWITCH |
| RATING-SET-CONTEXT | PR 1448 |
| LORA-LABEL-HELP | PRs 1444 and 1449: more spellings are read, and new LoRAs can be looked up and labelled by hand on PC and phone |
| QWEN20-LIGHTNING-8 | Rated 24 December, passed: 8 steps better in 3, 20 steps in 1, the same in 4, at 18.9 s against 90.7 s. The owner made it the default (PR 1462). Left: QWEN20-LIGHTNING-PICTURES, QWEN20-APP-DEFAULT-20 |
| VIDEO-05A | PR 1459, merged on the owner's yes; it never ran yet. Next: VIDEO-05B |
| CATALOGUE-REFRESH-PYTHON | Done with PR 1460 |
| CATALOGUE-VIDEO-RATINGS | PR 1460 |
| ZIMAGE-CONTROL-LITE | Rated 24 December: passed at strength 1.0 (pose share 0.85, looks 4.75 of 5), failed at 0.65. Left: ZIMAGE-POSE-LITE-ON |
| QWEN21-TEXTURE-VAE | Rated 24 December, the same in 8 of 8: the normal VAE showed no fault to repair |
| LTX25-LORA-SITTING | Rated 24 December, three ties (LTX25-LORA-FAIR) |
| KLEIN-COMFY-LORA-CHECK | Rated 24 December: ComfyUI better in 4, Forge in 2; the pass mark was missed. Left: KLEIN-COMFY-NEG-LORA |
| SITTINGS-REGISTER | Every built sitting was answered or registered on 24 December; open ones wait in their own rows |
| SDXL-BAKED-VAE-SCAN | The scan ran on 24 December. It also found 13 checkpoints whose last text encoder layer is damaged, which is harmless since PR 1453 |
| ANALYTICS-FEED | PR 1460, asked by the owner on 24 December: one command records a finished test, the export carries ratings and feature results, and package briefs require it |
| TO-RATE-HISTORY | PR 1448, asked by the owner on 24 December. Left: TO-RATE-HISTORY-LEFT |
| FEATURE-PARITY | Report of 24 December: of 155 closed picture features, 68 were never built, 69 were careful first settings and 18 are limits of the model. Its rows are in the section of the evening wave |
| KLEIN-LORA-LABELS | The same work as LORA-LABEL-HELP |
| FORGE-MODULES-IN-MANIFEST | PR 1382. Left: a look at one real Forge manifest (PC-AFTER-UPDATE-1224) |
| TEST-OUTAGE-171-TIMING | PR 1389 |
| BACKUP-PHONE-UPLOADS | PR 1391, after the owner's yes. The archive is empty today |
| PC-UNREAD-CARD-SETTINGS | PR 1392: the settings now reach the job, as the owner asked. Left: CARD-SETTINGS-ONE-PICTURE, PHONE-CARD-SETTINGS, PHOTO-OPT-TILE-FACE |
| BRAKE-OOM-ENGINE | PRs 1393 and 1399: unload and try once more, restart the engine once, and hold only as the last step. Left: OOM-FIRST-AID-LIVE |
| FARM-1A | PR 1390. Left: FARM-PHONE-WORKER-CHOICE |
| FARM-1B | The owner accepted the two-worker design on 24 December, with automatic 14B routing to the Mac off; the main Stop button stops only the PC's job. The pilot and live use are not approved. Its packages are FARM-2A-1 to FARM-2C-4 |
| FARM-2A | Split into FARM-2A-1 to FARM-2A-5 |
| FARM-2B | Split into FARM-2B-1 to FARM-2B-3 |
| FARM-2C | Split into FARM-2C-1 to FARM-2C-4 |
| FARM-0B | Measured on 24 December. Wan 5B: the Mac runs at 0.45 of the PC's speed at 49 frames and 0.38 at 81, 18 of 18 runs each. Wan 14B, 17 frames, cold: 152 s against 53 s, with memory pressure critical, so 14B stays on the PC. Left: FARM-MAC-LIGHT |
| QWEN-EDIT-APP | PR 1397, after the comparison was rated 24 December: same person 24 of 24 with Klein and 23 with Qwen, middle time 3.3 s and 11.0 s. Left: LIVE-PICTURES-1224, PHONE-KLEIN-EDIT |
| LIMITS-ONE-TABLE | PR 1267 |
| HELP-WIKI-CHOICES | Answered 24 December: help is required for new or changed controls, 250 KB is a budget and no limit, and Help Mode is now Help |
| KLEIN-GLOBAL-NEGATIVE | PR 1401, after the owner's yes. Left: KLEIN-NEGATIVE-SHOWN, KLEIN-FORGE-NAME-NEGATIVE, LIVE-PICTURES-1224 |
| KLEIN9B-STEPS-28 | PR 1403, after the owner's yes |
| PHONE-E2E-STEADY | PR 1404. Left: PHONE-E2E-UNSTEADY |
| MAC-HOLD-LEFT | PR 1400 |
| PHONE-LTX-LORA-RECIPE | PR 1410. Left: PHONE-LTX-LORA-SHEETS |
| COMFY-START-FAULTS | PR 1412 |
| CHAR-TRAIN-3B | PRs 1398 and 1409. Left: CHAR-TRAIN-3B-LIVE, CHAR-TRAIN-PLAN-CHANGES |
| FARM-2A-1 | PR 1414 |
| FARM-2A-2 | PR 1420 |
| FARM-2A-4 | PR 1422 |
| FARM-2A-5 | PR 1421 |
| RECIPES-TABS-PHONE | PR 1415, asked by the owner on 24 December |
| USAGE-LEDGER-COVERAGE | PR 1425; the owner chose figures at the opening of a pull request on 24 December |
| RECIPE-LORA-LIST | PR 1424, reported by the owner on 24 December |
| RECIPES-TABS-PC | PR 1418, asked by the owner on 24 December. Left: RECIPES-TABS-PC-LEFT |
| PHONE-CREATE-REDRAW | PR 1416 |
| MODEL-POLICY-SPLIT | PR 1417. Left: MODEL-FAMILY-PIN |
| CTW-2 | PR 1419. Left: CTW-2-FACE-CHECKS |
| CHAR-TRAIN-4 | Split: the start on the phone came with CTW-2 (PR 1419), the reference sheet is CTW-3 |
| AUDIT-25-DISPATCH | PR 1423: the test process ran out of open files. Left: TEST-REPO-CLOSE |
| AUDIT-25-WATCH | The weekly coverage run, started by hand after PR 1423, ended green on 24 December (run 51665014150) |
| RECIPE-LORA-SEARCH | PR 1427 |
| FARM-2A-3 | PR 1431. Left: QUEUE-CANCEL-WAITING-ROW, QUEUE-CHIP-ELAPSED |
| PICKER-ORDER | PR 1432, asked by the owner on 24 December. Left: PICKER-ORDER-LEFT |
| FARM-2B-1 | PR 1433. Its two open points are in FARM-2B-3 |
| CTW-3 | PR 1434. Left: CTW-3-LIVE |
| RECIPE-LORA-FIT-NAMES | PR 1427: these recipes are offered only LoRAs labelled for their model. Left: LORA-LABEL-HELP, RECIPE-SAVE-EXACT-MODEL |
| EXP-CLOSE-RULE | PR 1298 |
| HARD-CASE-SET | PR 1278 |
| SECOND-LOOK-RECORDS | PR 1278 |
| UNUSED-CAPS-PHONE-REACH | PR 1298. Pose, canny, depth and paint-a-part then reached the phone in PRs 1297 and 1316 |
| INSTANTID-USE | PR 1283. Left: one check picture on Forge |
| COMFY-NO-AUTOSTART-HOLD | PR 1248 |
| COMFY-KLEIN-EDIT | PRs 1233 and 1252 |
| COMFY-KLEIN-PROVEN-LEFT | PRs 1300 and 1321. Left: a real ComfyUI run of a re-used recipe |
| COMFY-WARM-LIES-FOLLOWUP | PR 1284 |
| VIDEO-PROMPT-FIXES-LEFT | PRs 1303 and 1311 |
| LTX25-LORA-BACKSLASH | PR 1209 |
| LIMITS-DIRECT-TRIALS | All three trials ran in December (GPU line 12) |
| REFPACK-FACE-SCREEN | PR 1258 |
| IDENT-SCREEN-VRAM-PROBE | PR 1259 |
| LORA-BASE-MODEL-CHECKPOINTS | The library survey found nothing left to change |
| WAN-LORA-FAULT | Cause found on 23 December: the fault comes with the three-stage schedule, not the LoRA; an extra CFG 3.0 first pass showed it in 3 of 3 clips, the other schedules in 0 of 5 |
| CHAIN-3-RUNNER | PR 1289. Left: the run itself, which needs the people and a yes |
| MODEL-SETS-HARNESS | PR 1290. The four test rows stay open |
| CI-CENSUS-TIMINGS-AUTO | PR 1286 |
| LOCAL-GATE-SPEED | PR 1286 |
| TEST-REFUSED-TOKEN-FLAKE | PR 1236 |
| DOC-CHAR-TRAIN-STATUS | PR 1259 |
| DIFFUSERS-WAIT-COMFY-SCRIPTS | PR 1259 |
| PMF-5 | PR 1261 |
| MATRIX-M6 | PR 1260. Left: one real masked inpaint |
| MATRIX-M7 | PR 1274 |
| RATING-LOOP-2 | PR 1245 |
| USER-DATA-BACKUP-LEFT | PR 1254. The copy to another machine goes on in PR 1293 |
| DELETE-UNUSED-CAPS | Answered on 22 December: nothing is deleted |
| CRASH-REQUEUE-RULE | PR 1257 |
| SHUTDOWN-CLOSE-BOUND | PR 1244 |
| PHONE-REDO-ENGINE | PRs 1227 and 1268 |
| PHONE-LORA-PICKER | PR 1247 |
| PHONE-IDLE-EXPIRY | PR 1256: 60 days |
| PHONE-VOLUME-BRAKE | Dropped: the owner said no on 22 December |
| PHONE-PAIRING-TIGHTEN | PR 1222 |
| GATEWAY-PHONE-SHARE | PR 1222 |
| GATEWAY-DEPLOY-TRUST | Answered on 22 December: remote deploy stays on by default |
| GATEWAY-UNIT-HARDEN | PR 1222 |
| CI-SELECTOR-RULES | PR 1231 |
| TEST-TOOLS-NIGHTLY | PR 1193 |
| PHONE-E2E-OFFLINE-FLAKE | PR 1206 |
| QWEN20-STEPS-CHOICE | PR 1302: 20 steps stays the default, 40 is the choice |
| PRESET-UPSCALER-NAME | PR 1221 |
| ANIMATE2-FRAMES-OUT | PR 1219 |
| LORA-PICKER-RANGE | PR 1221 |
| IDEOGRAM46-LORA-SLOT | PR 1220 |
| FORGE-EXTRAS-FAMILIES | Dropped: the owner chose none on 23 December |
| FORGE-COMPANION-WARN | PR 1221 |
| STARTUP-WEBUI-SKIP | PR 1253: Forge stays off at start when the next job does not need it |
| KLEIN-COMFY-OVERHEAD | PR 1200: remove StableNew's own wait around warm ComfyUI pictures |
| COMFY-VIDEO-STALL | PR 1203: a stuck ComfyUI clip fails in minutes; the first failed start returns its job |
| COMFY-BUSY-NOT-DOWN | PR 1284: do not treat a busy ComfyUI as a dead one |
| COMFY-SDXL-IGNORED-SETTINGS | PR 1214: refuse aesthetic and full-mode adaptive refinement on ComfyUI SDXL |
| VIDEO-11 | PR 1279: camera control trial harness (Fun Camera, Uni3C, camera words) |
| VIDEO-ADAPT-130 | PR 1322: compare registered video graphs as explicit experiments |
| V64-LORA-LIBRARY | PR 1255: import your own Wan 2.2 LoRAs into the clip helper slots |
| SKELETON-DRIVER-TRIAL | PR 1230: write stick-figure driver clips from keyframed movements |
| REFPACK-MOTION-LIB | PR 1285: ready-made movements and a character's start picture for Animate-2 |
| IMG-IDEOGRAM46-EDIT | PR 1271: change one picture with Ideogram 4.6 (PC and phone) |
| WAN-GHOST-CAUSE | PR 1295: compare three-pass and SVI schedules with their references |
| LEARNING-DAILY-TEN | PR 1277: about ten pictures a day to rate, on the phone and the PC |
| CI-CENSUS-XDIST | PR 1246: trial of four processes inside a pull request's test shard |
| REVIEW-GATEWAY-CONDENSE | PR 1282: shorten sections 15-65 of the review gateway document |
| PHONE-UPLOAD-PAGE | PR 1199: send pictures and clips from the phone to the PC |
| CTW-1 | PR 1291: a training walkthrough with a coach on the PC and the phone |
| ANALYTICS-2 | PR 1232: the PC's Analytics page on the phone |
| TO-RATE-FLOW | PR 1292: open the next prepared rating set by itself and say why To rate is empty |
| EVAL-SUITE-NESTED-KEYS | PR 1210: refuse unknown nested settings and misplaced model files |
| PMF-2-Q4 | PR 1276: another family's model runs a pack with its own recommended settings |
| QUEUE-CANCEL-AND-BRAKE | PR 1202: a cancel reaches only its job; three identical engine failures hold that engine |
| GPU-PROBE-SILENT-HOLD | PR 1217: a card fault with no probe answer holds GPU jobs |
| PC-DEAD-PANELS | PR 1208: remove PC panels that the live window never shows |
| PHONE-END-PICTURE | PR 1215: end a clip on a chosen picture from the phone |
| PHONE-PACK-STAGES | PR 1226: the phone's run sheet names every stage that will run |
| PHONE-LEARNING-MODEL | PR 1234: a phone Learning test can compare models or VAEs |
| INSTANTID-COLOUR-RUN | Not needed: the ID-COLOUR check ran and Rob rated it on 7 December (sitting `idcolour-check`); the row was opened on a stale status line. The result and its use are INSTANTID-USE |
| RELIABILITY-GENERIC-CODES | PR 1190. Not yet run on the real job data; that needs the owner's yes |
| DOC-COMFY-STALE | PRs 1185 and 1187 |
| COMFY-FOLLOWUP-ENGINE | PR 1183 |
| PROMPT-OPTIMIZER-COMFY | PR 1188. Left: COMFY-SDXL-IGNORED-SETTINGS |
| COMFY-KLEIN-WARM | PR 1195. Timed on 22 December, 16 warm pictures each: Forge 2.5 s, ComfyUI 5.0 s, so Forge stays the default. Left: KLEIN-COMFY-OVERHEAD, COMFY-KLEIN-PROVEN-LEFT |
| MAC-UNKNOWN-RELEASE | PR 1182. Left: MAC-HOLD-LEFT |
| PHONE-UX-26-LEFT | PR 1189. Left: PHONE-GRID-FULL-PICTURES |
| MATRIX-QWEN-FILES | PR 1191 |
| INBOX-VIDEO-MODEL-CHECK | PR 1191. Left: EVAL-SUITE-NESTED-KEYS |
| EVAL-SUITE-UNKNOWN-KEYS | PR 1191. Left: EVAL-SUITE-NESTED-KEYS |
| VIDEO-POSTPROCESS-FAIL | PR 1192. The old SVD export still deletes its clip when a record cannot be written; kept on purpose |
| CI-WINDOWS-POSTMERGE | PR 1184 |
| VIDEO-LORA-LTX25-CARRY | PR 1180: the LTX LoRA stays on through Continue, Again, sequences and recipes; no GPU run. Left: PHONE-LTX-LORA-RECIPE |
| PHONE-UX-24 | PR 1168: review a downloaded run with no signal; one look on the phone after the next deploy is in PHONE-CHECKLIST-1 |
| PHONE-UPLOAD-PC-PULL | PR 1174. Left: PHONE-UPLOAD-REVIEW-SECTION and PHONE-UPLOAD-LIVE-CHECK |
| COMFY-HANDOFF | PR 1167 |
| COMFY-LISTS | PR 1178; automated tests only. Left: COMFY-NO-AUTOSTART-HOLD |
| COMFY-CHOOSER | PR 1179: opt-in Automatic engine; the proven list ships empty. Left: COMFY-FOLLOWUP-ENGINE, PROMPT-OPTIMIZER-COMFY, COMFY-POSE-FREEZE |
| COMFY-SDXL-T2I-RUN | Rated 22 December: ComfyUI preferred in 6 of 8, Forge in 2; warm 16.7 s against 11.6 s. SDXL text-to-image is a candidate for the proven list; its speed is open |
| COMFY-READY-TIMEOUT | PR 1173. Left: COMFY-READY-LIVE-CHECK |
| LTX-CONFIRM-ONCE | PR 1164: the licence is accepted once. The owner decided on 22 December against a content filter for LTX-2.5. Left: LTX-CONFIRM-LEFT |
| MATRIX-M0-WRITE | PR 1176. Left: MATRIX-ADETAILER-KIND and MATRIX-QWEN-FILES |
| MATRIX-M3-LEFT | PR 1172 |
| MATRIX-M4-LEFT | PR 1176: `run` queues video cells. Left: MATRIX-CONTINUE-CLIP |
| VIDEO-DECISION-NO-JOB | PR 1171. Left: VIDEO-DECISION-BACKFILL and VIDEO-POSTPROCESS-FAIL |
| BATCH-FIXED-STEPS | PR 1166 (BATCH-MODEL-FIT); no GPU run |
| FLUX1-GGUF-NO-CLIP | PR 1166: the encoders in the profile are used, and a missing one is refused before queueing; no GPU run |
| FLUX3-KLEIN-PICKER | PR 1166: FLUX.3 is blocked in the Forge picker and refused before queueing; there is no ComfyUI route for it |
| RELIABILITY-REPORT-NAMES | PR 1165. Left: RELIABILITY-GENERIC-CODES |
| AUDIT-15B | Replaced by CI-PR-AFFECTED (PR 1169) |
| CI-PR-AFFECTED | PR 1169: pull requests run the always-run list and the affected tests; the first full run on main after it was green. Left: CI-SELECTOR-RULES |
| CI-MAIN-COALESCE | PR 1177 |
| EXP-LTX25-SETTINGS | Run 22 December: the LoRA at 0.5 changes the clip and costs about 9 s on 115 s, from one valid baseline; not rated |
| QUEUE-CONTROL-OWN-FILE | PR 1158 |
| ASSET-REGISTRY-LOCK | PR 1159; what is left is ASSET-REGISTRY-LOCK-LEFT and ASSET-REGISTRY-STALE |
| PHONE-UPLOAD-GATEWAY | PR 1163: the gateway half; it needs a gateway deploy before real use |
| VIDEO-07B | Rated 22 December, prompt only against prompt only, 4 pairs: same person 4 of 4 on both; motion natural 4 of 4 on A14B and only partly on all 4 of MAGREF. A14B stays |
| VIDEO-13B | Run and rated 22 December on one clip: RelayVSR and SeedVR2, FILM and RIFE, Deflicker on and off are all ties. The choice is FINISH-PICK |
| ZIMAGE-RETEST-64GB | Passed 22 December: 10 of 10, no device errors, clean shutdown. Free RAM fell from 29 to 17 GB: EXP-ZIMAGE-RAM |
| LORA-ID-10 | Rated 22 December: distill on the high-noise expert only 3.5 of 4 and holds the face; full distill 3.0 of 4 and does not; not clearly better |
| VIDEO-LORA-LTX25-GPU-CHECK | Run and rated 22 December: the LoRA loads and changes the clip; one real pair at strength 0.8 (not 1.0) showed no gain, so a gain is not ruled out: LTX25-LORA-FAIR |
| LTX-SOUND-SITTING | Rated 22 December: sound fits and is clean for rain and both voices; the birds clip sounds like static |
| IMG-IDEOGRAM46-LORA | Run 22 December: an Ideogram 4 LoRA loads on 4.6 with no unloaded keys and changes the picture. The slot is IDEOGRAM46-LORA-SLOT |
| KLEIN-COMFY-2 | PR 1160: Klein negative prompts on ComfyUI through NAG, as an explicit version 2 |
| AUDIT-29C | PR 1161: ADetailer in its own module, run_adetailer split into phases |
| PMF-2B | PR 1162: the PC shows only the settings and stages the chosen model uses |
| MFP-A | PR 1093 |
| MFP-B | PR 1094 |
| MFP-C | PR 1097 |
| PMF-3-PACK-SCHEMA-TEST | PR 1092 |
| RATING-LOOP-1 | PR 1151 |
| EXP-QWEN20-STEPS | Rated 23 December: 40 steps better in 4 of 4 pairs; the owner keeps 20 as the default and 40 as the choice (QWEN20-STEPS-CHOICE) |
| QWEN-FAST-AND-VAE | Split into QWEN21-TEXTURE-VAE and QWEN20-LIGHTNING-8 |
| AUDIO-DO-NOW | PR 1135 |
| CI-FAST-1 | PR 1131 |
| COMFY-SDXL-SEED | PR 1154 |
| COMFY-FACEPASS-DESIGN | PR 1152 |
| MODEL-LIST-OFFLINE | PR 1153 |
| USER-DATA-BACKUP | PR 1143 |
| MATRIX-M3 | PR 1128 |
| MATRIX-M4 | PR 1129 and PR 1142 |
| PHONE-UPDATE-RELOAD-STUCK | PR 1156 |
| DISK-FLOOR | PR 1141 |
| ROADMAP-AUTO-CLOSE | PR 1137 |
| MOVE-81 | PR 1111 |
| RECIPE-FINISHING-KEYS | PR 1116 |
| PHONE-NEG-NOTE | PR 1087 |
| RESOLVER-JOIN-CHECK | PR 1086: the old resolver was removed |
| VIDEO-LORA-LTX25-PHONE | PR 1090; carry-over is row VIDEO-LORA-LTX25-CARRY |
| LORA-ID-08 | PR 1099 |
| IMG-LORA-FAMILY-GAP | PR 1098 |
| AUDIT-18B | PR 1130 |
| AUDIT-16-ANSWERS | Answered; PR 1134 retired tools/qualification/gpu_batch_1208 |
| AUDIT-19B | PR 1149 |
| AUDIT-22C | PR 1145 |
| AUDIT-29B | PR 1147; AUDIT-29C is ready |
| EVENT-LOG-LOCK-POLICY | PR 1114 |
| CI-VIDEO-ADAPTER-FLAKE | PR 1086: fixed in the test file |
| CI-CENSUS-SLOW-TESTS | PR 1131 for the first files; the rest is TEST-SLOW-A and TEST-SLOW-B |
| PHONE-RECENT-CLIPS | PR 1103 and PR 1144 |
| PHONE-UX-31 | PR 1155, switched off by default; the owner's try is in PHONE-CHECKLIST-1 |
| PHONE-E2E-INSTALLABLE-FLAKE | PR 1156 fixed the cause: Reload always brings the new version |
| CHAR-TRAIN-2B | PR 1101; the step details arrive with CHAR-TRAIN-3B |
| PMF-1 | PR 1089 (phone) and PR 1139 (PC) |
| PMF-2 | PR 1132 for the phone; the PC half is PMF-2B |
| PMF-3B | PR 1146 |
| PHONE-ADMIN-GRANT-WHY | PR 1110 |
| COMFY-0482-HOME | The app runs the managed ComfyUI 0.48.2 since 20 December; the verifier passed. Deletes stay in COMFY-0482-HOME-CLEANUP |
| PROMPT-RELAY-TRIAL | Closed by the owner on 21 December, no rerun |
| LTX-LICENCE | Answered 21 December: LTX-2.5 for non-explicit clips only; the app side is LTX-CONFIRM-ONCE |
| LORA-ID-06 | The owner picked a step and weight on 21 December; gate passed |
| LORA-ID-07 | Trained and rated 21 December: no gain over the same clips without the LoRA |
| VIDEO-06B | Rated 21 December: loops stay rare at 81 frames and grow with length |
| VIDEO-09B | Rated 21 December: the clip face pass made no visible difference |
| MOVE-B2 | Rated 21 December: the second pilot failed; single-point paths were mostly followed |
| VIDEO-ADAPT-140 | Pair done and accepted for feasibility on 21 December |
| CHAR-VIEWS-TEST | Rated 21 December: failed its own rule. The owner decides about CHAR-VIEWS-1 to -4 |
| IMG-LORA-GPU-CHECKS | Run 20 and 21 December for FLUX.1, Z-Image and Qwen; findings are row IMG-LORA-CHECK-FINDINGS |
| IMG-IDEOGRAM46-CHECK | Run 22 December: 5 of 5 sizes completed up to 1536x1536, and a structured caption too; all look right |
| KLEIN-COMFY-PARITY | Rated 21 December: the same on 8 of 8. Forge stays the default |
| CNET-SDXL-QUAL-RUN | Rated 21 December; PR 1115 set the start strength to 0.5 |
| PHONE-UX-32 | Design done, the owner chose to build it: PHONE-NOTIFY |
| PHONE-E2E-LOCAL | The phone-test environment is installed on the PC |
| LEARNED-GATEWAY-DEPLOY | The gateway runs a version that has PR 1024 |
| BACKUP-RESTORE-DRILL | Done 21 December, the restore works |
| BACKUP-OFF-DISK-CHECK | Closed with the restore drill; daily copies are PR 1143 |
| PHONE-ADMIN-GRANT | Overtaken by an Update on/off button per phone, PR 1121 |
| VIDEO-03B | Dropped by the owner on 22 December: the official 720p pair is 114.4 GB, not about 30 GB |
| VIDEO-14 | Dropped by the owner on 21 December |
| VIDEO-15-FOLLOWUP | Dropped by the owner on 21 December |
| IMG-IDEOGRAM46-SIZES | Dropped by the owner on 21 December |
| IMG-KLEIN9B-GGUF | Dropped by the owner on 21 December |
| AUDIT-31 | Dropped by the owner on 21 December |
| TOKEN-STARTUP-3 | Dropped by the owner on 21 December |
| START-UP-COST-2 | Dropped by the owner on 21 December |
| PHONE-STALE-PAIRINGS | Merged into PHONE-CHECKLIST-1 |
| PHONE-UX-08-CHECK | Merged into PHONE-CHECKLIST-1 |
| PHONE-UX-09B-CHECK | Merged into PHONE-CHECKLIST-1 |
| PHONE-UX-23-CHECK | Merged into PHONE-CHECKLIST-1 |
| PHONE-UX-33-CHECK | Merged into PHONE-CHECKLIST-1 |
| PC-LEARNED-FIX | Merged into PHONE-CHECKLIST-1 |
| LIVE-UPDATE-CHECK | Merged into PHONE-CHECKLIST-1 |
| IMG-LORA-PHONE-LOOK | Merged into PHONE-CHECKLIST-1 |
| VIDEO-SEQ-WARM-CHECK | Merged into READ-ONLY-CHECKS-1 |
| STALL-BUNDLE-CHECK | Merged into READ-ONLY-CHECKS-1 |
| VIDEO-GAPS-CHECK | Merged into READ-ONLY-CHECKS-1 |
| TK-MENU-TEARDOWN-RECHECK | Merged into READ-ONLY-CHECKS-1 |
| TEST-PACKS-CACHE-FIXTURE | Merged into READ-ONLY-CHECKS-1 |
| TEST-VL220-MEMORY | Merged into READ-ONLY-CHECKS-1 |
| CI-FLAKE-TREE-KILL | Merged into FLAKE-WATCH |
| TEST-KLEIN-TEMPDIR | Merged into FLAKE-WATCH |
| TEST-JOURNEY-CLEANUP-FLAKE | Merged into FLAKE-WATCH |
| CI-FLAKY-PREVIEW-CACHE-2 | Merged into FLAKE-WATCH |
| REFPACK-ANGLE-EDIT | Merged into CHAR-TRAIN-4 |
| REFPACK-NEW-CHARACTER | Merged into CHAR-TRAIN-4 |
| REFPACK-PACK-TEMPLATE | Merged into CHAR-TRAIN-4 |
| REFPACK-EXPORT | Merged into CHAR-TRAIN-3B |
| LORA-ID-04-LEFT | Merged into CHAR-TRAIN-3B |
| CHAR-TRAIN-2A-LEFT | Merged into CHAR-TRAIN-6 |
| LORA-ID-05-SMOKE | Merged into CHAR-TRAIN-6 |
| V64-CHAR-LORA | Merged into LORA-ID-07 (closed) |
| V64-LORA-CLIPS | Merged into LORA-ID-07 (closed) |
| V64-LORA-VIDEO | Merged into LORA-ID-07 (closed) |
| REF-PACK-PILOT | Merged into REFPACK-PILOT-3 (closed) |
| REFPACK-PILOT-2 | Merged into REFPACK-PILOT-3 (closed) |
| REF-PACK-SCREEN | Merged into REFPACK-FACE-SCREEN |
| CLIP-SCORING | Merged into REFPACK-FACE-SCREEN |
| VIDEO-08 | Merged into LORA-ID-10 |
| VIDEO-09B-LORA-ARM | Merged into LORA-ID-10 |
| VIDEO-13-KNOBS-TRIAL | Merged into VIDEO-13B |
| LTX-AUDIO-KEEP | Merged into AUDIO-DO-NOW-LEFT |
| MAGREF-SITTING | Merged into VIDEO-07B |
| AUDIT-16B | Merged into MATRIX-M9 |
| CNET-SDXL-INBOX-INTENT | Merged into MATRIX-M6 |
| DOCS-PRUNE-TIMINGS | Merged into TESTING-DOC-NO-PC-LOAD |
| PHONE-UNDO-WORDS | Merged into PHONE-UX-09A-NITS |
| PMF-3-RESTORE-BUTTONS | Merged into PMF-4 |
| PC-STARTUP | Merged into PC-REPORTS |
| QUAL-TMP-CLEANUP-1221 | Merged into WORKTREE-CLEANUP |
| VIDEO-LORA-LTX25 | PR 1073: one LoRA slot in the LTX-2.5 workflows (i2v 1.3.0, audio 1.3.0, flf 1.2.0), PC form. Left over: VIDEO-LORA-LTX25-PHONE, VIDEO-LORA-LTX25-CARRY, VIDEO-LORA-LTX25-GPU-CHECK, LTX25-LORA-BACKSLASH, LTX25-TURBO-DISTILL |
| LORA-TEST-SET | 20 Dec: test LoRAs are in D:\StableNew-Assets\a1111-models\Lora, sha256-checked: Pony Dramatic Lighting Slider, flux_realism_lora (FLUX dev), RebelReal (Klein 4B); substitutes by header: fl4t (SDXL/Illustrious), coloring (Qwen-Image), mvmt_ltx_25_500 (LTX-2.5; the requested 3dsrx_1250 gave 401). Extras: ltx25_turbo_distill r128 and r256. Left over: IMG-LORA-GPU-CHECKS, VIDEO-LORA-LTX25-GPU-CHECK, LTX25-TURBO-DISTILL |
| CHAR-VIEWS | PR 1055 (24-clip blind test harness) and PR 1061 (face crop, clip read-back); design paper qual/reports/char-views/report.md. Left over: CHAR-VIEWS-TEST, CHAR-VIEWS-1 to -4, CHAR-VIEWS-SCENE |
| AUDIT-29A | PR 1038: generation dispatcher out of executor.py |
| PHONE-UX-13 | PRs 1042 (13A, 13C-E) and 1062 (13B); 13F cleanup folded into PHONE-UX-16B |
| PHONE-UX-23 | PR 1063: sturdier send list with background sending. Left over: PHONE-UX-23-CHECK |
| PHONE-UX-26 | PRs 1050 (26A) and 1056 (26B). Left over: PHONE-UX-26-LEFT |
| PHONE-UX-29 | PR 1065: one declared source for the phone contract |
| CHAR-TRAIN | PRs 1052 (design), 1058 (2A record, step runs, tab), 1054 (3A data-set planner). Left over: CHAR-TRAIN-2A-LEFT, -2B, -3B, -4 to -7 |
| LORA-ID-01A | PR 1031: face identity score tool (sorts only; the blind sitting is the verdict, Rob 20 Dec) |
| REFPACK-PILOT-3 | Rated 19 Dec: Qwen 6/8 and Klein 7/8 "same person", none "no": reference packs use these editors, not SDXL + FaceID. Left over: IDENT-SCREEN-VRAM-PROBE |
| AUDIT-25 | PR 1008: weekly non-gating coverage report on main. Left over: AUDIT-25-DISPATCH |
| LEARNED-1 | PR 1016: close any open Learned experiment as abandoned, phone and PC. Left over: LEARNED-LEFTOVERS, LEARNED-CLOSE-STALE-APPLY |
| RECIPE-PROMPT-REWRITES | Done by hand 19 Dec, no PR: 28 clip recipes got a new revision (old kept) and the SDXL texts were fixed (gorgeus, hair colours, cunnilingus slot, pack negatives deduped against the global one in 52 packs). Left over: RECIPE-PROMPT-REWRITES-LEFT, VIDEO-PROMPT-FIXES |
| VIDEO-05-GATE2-CEILING | Rob "yes" 19 Dec: a challenger that ties gate-2 identity but has fewer bad joins passes; the rule goes into the gate-2 screen before VIDEO-05B (noted on that row) |
| QUEUE-API | PR 1000: local pause/resume/re-order API, live since the 19 Dec deploy. Left over: QUEUE-API-RUNNERS, PHONE-QUEUE-REORDER |
| AUDIT-28A | PR 982: test driver for the video tab, first six files and a ceiling. Left over: AUDIT-28B now ready |
| KEEPWARM-TI2V | PR 957 (df87c910), 18 December: keep-warm for TI2V-5B merged after E1 passed (second job 19% faster). E1R rerun, 19 December: warm job 92.1 to 75.0 s (-18.6%, beyond spread) but peak commit 85.5% against the 85% limit (baseline about 84.5%); Rob 19 December: "Keep 957, yes." Evidence: `qual/gpu-experiments/` (E1R-result.json) |
| VIDEO-15 | 18 December, "not worth a version": torch.compile on A14B 1.6.0 was 41% slower on warm jobs, 0 of 5 faster, Dynamo recompile limit (`qual/gpu-experiments/E4-result.json`). Prompt removed. Left over: VIDEO-15-FOLLOWUP (held) |
| CANNY-13-SQUARE-FIX | PR 958 (6355bf1f), 18 December: exact-dispatch geometry check accepts the version's aspect_targets, so canny 1.3.0 takes square stills |
| AUDIT-15A | PR 939, 18 December: daily census on main and a shadow record of affected-test misses, no routing. Left over: AUDIT-15B after two weeks of reports (Rob) |
| VIDEO-10A | PR 944, 18 December: owned Time-to-Move node, drag-video maker, experimental A14B 1.12.0. Left over: VIDEO-10A-FORMS |
| CI-OPENCV | PRs 945 and 946, 18 December: hosted CI installs opencv-python-headless 5.0.0.93; optional-dependency skip ceiling 33 to 4 |
| RIFE-CONT-UNSMOOTHED | PR 928, 17 December: RIFE failures now name the exit code and output tails. The cause of the 13 December failure was not found; reopen if it recurs with the new message |
| VIDEO-09A | PR 920, 16 December: face-detail nodes (crop, detail, paste) and workflow; torch imported lazily so hosted CI loads them. The run is VIDEO-09B |
| VIDEO-02 | PR 917, 16 December: gate 1 passed and ComfyUI 0.48.2 was promoted live, with the 0.38.0 settings kept as the rollback; 13 workflow versions marked as run; pinned memory stays off. Left-overs: the COMFY-0482 rows |
| VIDEO-13A | PR 910; no screen controls yet (VIDEO-13-CONTROLS) |
| MOVE-B | Run and read 15 December, Rob rated 37 of 37: it fails its acceptance. The grid followed the path in 4 of 12 (9 needed), a single point 9 of 12, plain A14B with no path 10 of 12, and the strength-0 control also followed, so the paths matched motion the pictures already had. Rob chose a second pilot that he sets up (MOVE-B2) |
| VIDEO-07A | PR 904: MAGREF experimental 1.0.0, never run |
| VIDEO-06A | PR 901: 1.10.0 stock, 1.11.0 with RIFLEx |
| VIDEO-04 | PR 884 |
| VIDEO-03A | PR 878 |
| WARM-FAMILY-64 | PR 876 |
| POSE-CACHE-64 | PR 868 |
| BACKEND-STATUS-PHONE | PR 1352 |
| PC-LAST-DECISION-LOOKS | PR 1350; the countdown is left in PC-HELD-COUNTDOWN |
| PHONE-FLAG-NAMES | PR 1346 |
| TEST-SLOW-A | PR 1347; left-overs in TEST-SLOW-A-LEFT |
| VIDEO-DEFAULT-81-HELPERS | PR 1339 |
| PMF-2B-LEFT | PR 1342 |
| START-ROUTE-LOG | PR 1336 |
| PC-LEARNED-SLOW-LEFT | PR 1341, in part (reload 5.1 s to 1.9 s on a copy); the rest is PC-LEARNED-PARSE |
| POSE-UI-ONE-PICKER-CLEANUP | PR 1340 |
| PHONE-IDLE-BATCH-OK | PR 1337 |
| TEST-FLAKES-1222 | PR 1332 |
| OFF-PC-COPY-2 | PR 1293 |
| MODEL-PAGE-PC | PR 1326 |
| MODEL-PAGE-PHONE | PR 1329 |
| NEXT-TEST-FIXED | PR 1327 |
| PC-DIALOGS-FIT | PR 1328 |
| HELP-WIKI-3 | PR 1333 |
| HELP-WIKI-5 | PR 1331 |
| MOTION-SCENE-PHONE | PR 1338 |
| KLEIN-NAG-DEFAULT | PR 1334 |
| PHONE-GRID-FULL-PICTURES | PR 1343 |
| CNET-POSE-DRAW-LANDSCAPE | PR 1345 |
| DOCS-STALE-LEFT | PR 1344 |
| SONNET-56-DOCS | PRs 1344 and 1351 |
| TESTING-DOC-NO-PC-LOAD | PR 1349 |
| TEST-GAPS-DATA | PR 1223 |
| TEST-SLOW-B | PR 1263 |
| CAT-RUN-2 | All 11 tests ran on 22 December (GPU line report); unrated sittings are in SITTINGS-REGISTER |
| MATRIX-ADETAILER-KIND | PR 1191 |
| SKIP-REASON-PER-GROUP | PR 1351 |
| CENSUS-TIMINGS-PRUNE | PR 1351 |
| CLIP-LENGTH-COST | PR 1353 |
| PHONE-RECENT-EARLY-CLOSE | PR 1357 |
| PHONE-AGAIN-TAKES-LEFT | PR 1358 |
| MATRIX-CONTINUE-CLIP | PR 1359 |
| RECIPE-REGISTRY-GAPS | PR 1360 |
| LTX-CONFIRM-LEFT | PR 1362 |
| RATING-LOOP-GPU-CHECK | GPU run of 24 December: rating copies cause no slowdown |
| EDIT-TOOL-COMPARE | GPU run of 24 December (48 of 48); the sitting is in SITTINGS-REGISTER |
| BATCH-SETTINGS-WINNER | PR 1207 |
| BATCH-LORA-FAMILY | PR 1250 (inside 1225) for batches; the phone pack run is PHONE-PACK-EXTRAS-FIT |
| CI-FAIL-CAUSES | Causes sorted in the 22 December study; left-overs in CI-FAIL-CAUSES-LEFT |
| RECIPE-PROMPT-REWRITES-LEFT | Checked 23 December: the saved-recipe jobs were already done and the preset finding was a false match |
| VIDEO-10B | GPU run and rating of 23 December; what is left is VIDEO-10B-BACKGROUND |
| COMPILE-RECOMPILE-CAUSE | No-go on 24 December: per-block compile still times out on Wan A14B |
| BRAKE-PER-MODEL | PR 1365. Left: BRAKE-ALTERNATING and BRAKE-OOM-ENGINE |
| AGAIN-ENGINE-HELPERS | PR 1367: helpers are left out only after a tick on the phone or a yes on the PC (owner, 24 December) |
| REDO-FINISHING-KNOBS | PR 1367. Left: PC-MOTION-CONTINUE-HELPERS |
| OFF-PC-FOLDER | Set and checked by the owner side on 24 December |
| KLEIN-REUSE-OLD-RECIPES | PR 1369. Left: KLEIN-RECIPE-LISTS |
| KLEIN-RECIPE-PICKER | PR 1369. Left: KLEIN-RECIPE-LISTS |
| MODEL-SUBFOLDER-LISTS | PR 1376. Left: UPSCALER-FOLDERS-OFFLINE |
| PC-HOLD-CLIPS | PR 1380. Left: PC-RATE-CLIPS |
| DEPTH-MODEL-OFFLINE | PR 1373. Left: one real auto-depth run once a production workflow takes depth |
| TEST-RULES | PR 1370 |
| PHONE-LOADER-MANIFEST-FRAGILE | PR 1372 |
| VIDEO-FREE-RETURN-RESTART | PR 1371 |
| RATING-TO-RATE-REFRESH | PR 1374. Left: a single set's result screen does not update by itself (RATING-RESULT-REFRESH) |
| PHONE-RATING-STATE | PR 1374 |
| ASSET-REGISTRY-LOCK-LEFT | PR 1368 |
| ASSET-REGISTRY-STALE | PR 1368. Left: MODEL-POLICY-SPLIT and a look at the log (PC-AFTER-UPDATE-1224) |
| READ-ONLY-CHECKS-1 | Answered 24 December. Left: STALL-BUNDLE-STILLS, COMFY-RESTART-WATCHDOG-LINE, VIDEO-GAPS-FRESH, CONT-UPSCALED-ROOT and TEST-VL220-RUN |
| PC-CONTINUE-MANY-LEFT | PR 1383 |
| PHONE-UX-09A-NITS | PR 1381. Left: LANE-UP-SWIPE |
| OUTPUT-AND-BACKUP-GAPS | PRs 1375 and 1385. Left: BACKUP-PHONE-UPLOADS and BACKUP-SHARE-HANGS |
| UPSCALER-AND-LORA-VALUE-CHECKS | PR 1379. Left: REPLAY-REFUSAL-NAMES |
| SEC-PC-LOOPBACK-DIVE | Review done 24 December. Left: FORGE-REQUEST-GUARD, LOOPBACK-SMALL-HARDENING and LOCAL-DATA-RIGHTS |
| LTX25-LORA-FAIR | Rated 24 December: strengths 0, 0.5, 0.8 and 1.0 tied, 3 of 3. The slot works; this LoRA adds nothing visible |
| WAN-ORBIT-LORA | Rated 24 December, no-go: the camera circled in 2 of 4 with the LoRA and 1 of 4 without, never in the asked direction |
| MASK-EDIT-TURNED-PHOTO | PR 1328: the PC mask editor uses the upright copy |

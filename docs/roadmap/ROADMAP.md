# StableNew roadmap: work proposed and not yet built

Every piece of proposed work that is still open has one row here, so a compaction, a hand-over or an archived chat cannot
lose it. Session notes and chat summaries are not the plan; this file on `main` is. `STATUS.md` says what exists and holds
the standing decisions; open pull requests and the session list say what is being worked on now.

Reconciled with main at: c68e05d26

**States:** `ready` can start on a free slot. `waits` needs the named item or a PC run first. `rob` needs Rob's yes or answer.
`held` is parked; do not start it. "Prompt" means a paste-ready brief, whose shared rules and merge rule apply.

**How it stays true**

- **New proposal, or a step left over from finished work:** add a line to the inbox on the PC (`~/qual/roadmap-inbox.md`) in the
  same turn it comes up. The orchestrator turns inbox lines into rows here, at the latest before a hand-over.
- **Package merged, dropped or answered:** the orchestrator moves its row to Closed with the pull request or Rob's words, deletes
  its prompt, and sets "Reconciled with main at" to the commit it read. One docs pull request per batch of merges; package
  sessions do not edit this folder.
- **A row never just disappears.** `python tools/ci/roadmap_check.py` (part of the PR gate and CI) fails when an open id is gone
  without a Closed row, or when a prompt and its row do not match. Closed rows may be deleted in a later pull request.
- `python tools/ci/roadmap_check.py --digest` prints what is merged but still listed, what waits on Rob and what is ready. A
  session-start hook on the PC shows it to every StableNew session, also after a compaction.

Research behind the rows: [video pathway](research/video_pathway.md), [64 GB video plan](research/video_64gb.md),
[repo audit](research/repo_audit.md), [phone redesign](research/phone_redesign.md), [token use](research/token_use.md),
[job database trim](research/job_database_trim.md), [gap experiments](research/gap_experiments.md),
[deep dives of December](research/deep_dives_2026-12.md).

## Do first

Rob's order of 17 December 2026, after the review of 10 to 17 December. The orchestrator starts the first `ready` row in this
file's order, so this section comes before all the others and its rows are in priority order. A row leaves this section only
by closing. After it, the sections below keep their own order.

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| D-DRIVE-SPACE | Free space on D: (115 GB free of 1.9 TB on 17 December, against the planned downloads for VIDEO-11 and V64-CHAR-LORA): delete retired-engine models, duplicates and finished experiment output from a measured list, and set a floor below which no download starts. Done in part on 17 December (D: 115 to 211 GB free); left: `wan_move_pilot` (16 GB of models the movement pilots use, 4.8 GB run folder) and groups B and C in `~/qual/d-drive-delete-list-2026-12-17.md` | rob | Rob's yes to the rest of the delete list | [research](research/video_pathway.md) |
| WORKTREE-CLEANUP | Remove the worktrees and local branches of merged packages (120 worktrees, 548 local and 140 remote branches, 14 GB on 17 December); unmerged ones are listed, not deleted. Owner said yes 20 Dec to: (1) delete merged worktrees and local branches, unmerged ones listed in To Rate; (2) the qual/tmp scratch list and four image-LoRA worktrees; (3) the ~36 GB bf16 Ideogram 4.6 cache. A merged-and-clean list of local worktrees is in qual/tmp/worktree-cleanup/list.md (21 Dec) | ready | Someone applies it; remote branch deletes are blocked for agents, Rob's call | [research](research/repo_audit.md) |

## Second looks, first steps

From the review of 23 December (Rob: we give up on experiments too soon). These rows cost little and the retests in "Second looks, the retests" build on them, so they come before the other sections.

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| EXP-CLOSE-RULE | The test rules say when an experiment may be closed as "no gain": today's way failed on at least a third of the cases, the main setting was tried at two values or more, and the record lists what was not varied. Otherwise the verdict is "not shown" and the row stays open with its next angle. In the testing doc and the GPU line's rules. Rob approved the rule on 23 December | ready |  | [second looks](research/gap_experiments.md) |
| HARD-CASE-SET | One fixed set of hard cases for every identity, face and motion test: start from behind, profile turn, face hidden for a moment, small face in a wide shot, leaving the frame and coming back, two people, 161 frames; plus clips and pictures Rob deleted for a face or eye reason. Rob ranked the start pictures of all eight cases on 23 December (`hard-case-set-picks`); score the picks once the app has written them. His note on the from-behind case: say plainly whether a partial face is allowed | ready |  | Three retests wait on it; [second looks](research/gap_experiments.md) |
| SECOND-LOOK-RECORDS | Correct the records that still say the wrong thing: the skeleton driver report (rated 23 December, says not judged), the job evidence study (Klein 9B and Qwen completed 27 and 18 jobs), KLEIN-COMFY-OVERHEAD (the rerun exists, about 3.0 s against 4.1 s, with no write-up), the ID-COLOUR work package (says "no GPU run yet"; run and rated 7 December), EXP-WAN-SETTINGS (two sittings are open since 23 December) | ready |  | The LTX LoRA, CHAR-VIEWS and VIDEO-09C records were corrected with this section; [second looks](research/gap_experiments.md) |
| UNUSED-CAPS-PHONE-REACH | For each capability with zero jobs (canny, depth, reference maps, outpaint, InstantID) say whether the phone can start it; one it cannot start is "never offered", not "unused" | ready |  | Before DELETE-UNUSED-CAPS; [second looks](research/gap_experiments.md) |
| FAVOURITES-FALL | Why favourites fell from 324 of 1,326 jobs to 49 of 820 to 7 of 618 over three workflow versions while keeps stayed level: a moved button, less time, or taste | ready |  | Job evidence study of 21 December, finding 3; [second looks](research/gap_experiments.md) |
| INSTANTID-USE | InstantID on the identity controls of PC and phone, with the settings Rob rated best on 7 December (CFG 4.5, adapter 0.6, keypoints 0.7 ending at 0.6: colour natural 4 of 4, kept 4 of 4, same person 4 of 4; the old settings 0 of 4 and 2 of 4). First write that result into the work package. Today InstantID needs a hand-edited pack file (Rob 22 Dec: "How do we incorporate or utilize it?") | ready |  | Goes with REFPACK-UI; docs/work_packages/ID-COLOUR_instantid_colour_check.md; [second looks](research/gap_experiments.md) |
| MODEL-RETRY-AFTER-FIX | One job each from the queue for Klein base 9B, Qwen-Image, Z-Image and the Wan Animate prompt workflow: all their old failures were set-up faults, none after 26 November; Wan Animate failed 31 times on one launch flag and left the picker as "motion is subtle" without a fair run | waits | An idle-GPU slot (under an hour); before HIDE-NOGO-MODELS and RETIRE-VIDEO-LOW-YIELD are decided | [second looks](research/gap_experiments.md) |

## ComfyUI first

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| STARTUP-WEBUI-SKIP | At start, do not launch Forge when the next queued job does not need it; launch it on demand as today | rob | Rob's yes | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| COMFY-NO-AUTOSTART-HOLD | Decide whether queued ComfyUI jobs wait when ComfyUI's automatic start is switched off; today each fails one by one | ready |  | Left by PR 1178; [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| COMFY-READY-LIVE-CHECK | One clip on the updated app and one as the first job after a PC restart, with no "did not become ready"; steps in PR 1173 | waits | The app update; an idle-GPU slot | Left by PR 1173; [research](research/repo_audit.md) |
| COMFY-POSE-FREEZE | Prompt packs set up ControlNet and pose for the engine that was picked; today that is fixed for Forge before Automatic picks | waits | Before any ControlNet entry on the proven list | Left by PR 1179; [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| COMFY-FACEPASS-BUILD | SDXL img2img and the face and hand pass on ComfyUI in six pull requests, as designed in PR 1152; blind sitting against Forge | rob | Rob's yes to convert the two detector files once with Forge's Python | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| COMFY-KLEIN-EDIT | Klein on ComfyUI: one LoRA, and edits from one or two reference pictures | waits | KLEIN-COMFY-OVERHEAD (same files) | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| COMFY-ZIMAGE-LEG | Z-Image on ComfyUI: text-to-image and its pinned LoRAs, then its face pass | waits | COMFY-FACEPASS-BUILD | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| COMFY-SDXL-RARE | The SDXL features hardly used in a month: pose, canny, depth, hires, upscale, mask and outpaint, face reference. Forge keeps them; split only when one is wanted | held | Rob wants one of them, or wants Forge gone | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| COMFY-FLUX1-LEG | FLUX.1 on ComfyUI, schnell first; dev needs the ComfyUI-GGUF node | held | Rob uses FLUX.1, and his yes for the node | [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| KLEIN-COMFY-OVERHEAD | Klein on ComfyUI loses StableNew's own delay of about 3 s a picture; then time both engines again | ready |  | Timing of 22 December; [research](research/repo_audit.md) |
| COMFY-KLEIN-PROVEN-LEFT | Before Klein goes on the proven list: Automatic checks that ComfyUI has the Klein files, and re-using an old job's settings gives back the Forge model name | waits | KLEIN-COMFY-OVERHEAD | Left by PR 1195; [survey](../work_packages/COMFY-FIRST_gap_survey.md) |
| COMFY-VIDEO-STALL | A stuck ComfyUI clip fails in minutes, not after 40 to 90; the first failed start returns its job to the queue; the hold's re-check really checks, with one lock around start and stop | ready |  | [deep dives](research/deep_dives_2026-12.md) |
| COMFY-BUSY-NOT-DOWN | A ComfyUI that is busy with a job is waited for, not failed or restarted; confirm the fault first | waits | COMFY-VIDEO-STALL | [deep dives](research/deep_dives_2026-12.md) |
| COMFY-SDXL-IGNORED-SETTINGS | A hand-picked ComfyUI SDXL job refuses or supports adaptive-refinement prompt patches and aesthetic settings; today it ignores them silently | ready |  | Left by PR 1188; [survey](../work_packages/COMFY-FIRST_gap_survey.md) |

## Video pathway

Any change of a default is its own pull request and waits for Rob. Order and gates: [packages-video.md](packages-video.md).

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| VIDEO-05A | SVI 2.0 Pro node and a single-clip arm Method (clip brief 18 December): the EPFL Pro way, original image latent plus the previous final latent; reject a frozen subject or a pose reset. | waits | Rob reviews; must update CONT-5's test that expects exactly one owned node (PR 884) | [prompt](packages-video.md) |
| VIDEO-05B | SVI Pro identity screen (gate 2) Add hard cases (profile turn, brief occlusion, walking across the frame, return from a wide shot) and report them as a separate group; see VIDEO-05-GATE2-CEILING. Before the next SVI run write Rob's gate-2 ceiling rule (19 Dec "yes") into the screen: a challenger that ties gate-2 identity but has fewer bad joins passes. Identity verdict rule: the blind sitting is the verdict; ident_score (PR 1031) only sorts clips and never passes or fails | waits | VIDEO-05A (LoRA download approved 22 December) | [prompt](packages-video.md) |
| VIDEO-05C | SVI Pro in Continue | waits | VIDEO-05B passing gate 2 and Rob's go-ahead; Rob reviews | [prompt](packages-video.md) |
| VIDEO-05D | SVI Pro in sequences and storyboards | waits | VIDEO-05C; Rob reviews | [prompt](packages-video.md) |
| VIDEO-09C | Face-detail pass as a job option on phone and PC together; colour-match the pasted square if seams show | waits | FACEPASS-HARD-CASES: the first test had nothing to repair (4 of 4 both ways). Rob 22 Dec: look deeper | [research](research/video_pathway.md) |
| VIDEO-10B | Time-to-Move run | ready | An idle-GPU slot | [prompt](packages-video.md) |
| VIDEO-11 | CAM-343 with Fun Camera, plus a Uni3C arm | ready | Download answered yes (about 32 GB on D:); an idle GPU | [prompt](packages-video.md) |
| MOVE-EDITORS | The path editors MOVE-C to MOVE-F, PC and phone together; plan for Wan-Move's peak VRAM (11,883 MiB in MOVE-B, over the 11,776 limit) and for same-seed repeats that do not reproduce | waits | MOVE-SINGLE-POINT passing: only the grid arm failed in MOVE-B and MOVE-B2 | [research](research/video_pathway.md) |
| MAGREF-CANVAS | Wire `magref_reference_canvas` into job preparation (no screen uses it yet), look for a Comfy-native MAGREF path that reads the mask (the stock nodes ignore it), tune the sampler values (left by PR 904). A14B won the rating of 22 December | waits | MAGREF-TWO-PEOPLE showing a use | [research](research/video_pathway.md) |
| JOIN-PICKER | Source for this and the next five rows: Codex clip brief of 18 December, `qual/research/clip-experiments-brief-1218.md` (not in the repo, as a new doc would need a CODEX_MAP link). Pick the handoff frame by body pose and motion (DWPose keypoints against the driver's opening frames, camera motion first); show 2 or 3 candidate frames and keep manual choice; extends `src/video/handoff_frame.py` | waits | Design first | [research](research/video_pathway.md) |
| WHOLE-DRIVER-SPLIT | Score candidate boundaries on CPU and allow uneven splits (for example 81+93+85 for 257 frames) in `src/video/whole_driver_plan.py` | waits | JOIN-PICKER's scorer | [research](research/video_pathway.md) |
| JOIN-REPAIR-TRIAL | Replace a bad join with an A14B start-and-end clip of 17 frames (15 interior) against a hard cut and a dissolve; LTX first-and-last-frame of 25 frames for 24 fps cuts (SFW only) | waits | An idle-GPU slot on the PC | [research](research/video_pathway.md) |
| MOTION-AB-TRIALS | Animate-2 Motion Prompt empty against filled (everything else the same); A14B four-step against three-pass 1.6.0/1.13.0 at 81 frames with the same attention. The A14B three-pass half is in EXP-WAN-SETTINGS | waits | An idle-GPU slot on the PC | [research](research/video_pathway.md) |
| VIDEO-ADAPT-130 | Registered graph comparisons, independent of the matched test | ready | | [plan](../work_packages/VIDEO-ADAPT_unified_video.md) |
| VIDEO-ADAPT-150 | Named external ComfyUI, serial Mac pilot first. A through C merged. D binding, E readiness and transport, F integration, G acceptance. Steps 150A to F, H and I merged (PRs 1126, 1127, 1140); left: the owner's setup and 150G, the first test clip | waits | The app update, then the owner's Mac setup (tools/mac_node/SETUP.md) | [handoff](../work_packages/MACBOOK_handoff.md) |
| MAC-AI | Assess Mac-hosted AI Assist, then add approved worker and verify one pinned model | rob | Worker and data policy decision after offline assessment | [handoff](../work_packages/MACBOOK_handoff.md) |
| COMPOSE-SCENE-RUN | Arm (a) of the two-step trial: person into background picture, then Animate-2 with the motion video (Rob 19 Dec: "Yes, queue it") | waits | app idle and closed | Design `qual/research/compose-scene-design.md`, runner `qual/compose-scene --run`, ~2.7-3.8 h GPU; keep worktree compose-scene. Port-8191 fallback (app open) not built; runner could use QUEUE-API; [research](research/video_pathway.md) |
| COMPOSE-SCENE-B | Design arm (b) Wan VACE and an Animate-2 replacement-mode control | waits | COMPOSE-SCENE-RUN rating | compose-scene-design.md; [research](research/video_pathway.md) |
| REFPACK-UI | PC and phone controls for pose and identity units (PC ControlNet editor has only openpose/canny/depth; IP-Adapter FaceID/InstantID only via pack JSON; phone has none; OpenPose library has 6 pictures) Built so far: PC identity unit PR 1019, PC pose set PR 1021, phone halves PR 1026 (open); the rest is the REFPACK-* rows below | waits | The REFPACK rows below | Packages proposed in ref-pack-design.md; PC and phone together; [research](research/video_pathway.md) |
| COMFY-0482-HOME-CLEANUP | After the move: update the "pinned v0.38.0 runtime" messages in src/image_backends/comfy_image_readiness.py (~300, 350), seedvr2_upscale.py and the workflow_catalog.py comments; then Rob decides on deleting ManagedComfy v0.37.0 and v0.38.0, qual/video-01/kept and the 0.38.0 constraints file. First compare the model folders of the old runtimes with 0.48.2: the LTX-2.5 upscaler was left behind once | waits | Deleting is Rob's | PR 1012 session; [research](research/video_pathway.md) |
| COMFY-WARM-LIES-FOLLOWUP | Read why ComfyUI restarts while the warm claim says warm (18 Dec 04:54-08:03, ~215 full server starts, ~80 jobs x +85 s; the tracked pid is the venv launcher). After PR 1020 is deployed read the new "ComfyUI process exited", "serving process replaced" and "Warm hold ... is cold" lines in logs/stablenew.log.jsonl after the next long clip run; fix the cause if it is our code. Also wire the same serving-identity check into comfy_image_backend.py's claim/hold; check RAM headroom (23.5 GB free against the 20 GB floor on 18 Dec) and whether the readiness wait should extend while the owned tree is alive and loading (6 "did not become ready (process=alive, 180 s)" fails on 18 Dec) | ready | The PR it needs is live | From CLIP-ANALYSIS (qual/tmp/clip-analysis/report.md); [research](research/video_pathway.md) |
| RIFE-OVERLAP | Run RIFE/encode while ComfyUI samples the next job (8-18 s per clip); needs a GPU A/B of at least 8 jobs per arm (spread ~14 s), design per the GPU A/B rules | waits | An idle-GPU slot; after READ-ONLY-CHECKS-1 | From CLIP-ANALYSIS; [research](research/video_pathway.md) |
| VIDEO-PROMPT-FIXES-LEFT | Left by PR 1027: PC Make Video has no prompt-inheritance path (only the phone `_image_prompt` strips SDXL syntax), so check whether the PC needs one; phone Again and Continue sheets show no 'No effect on this engine' note because no engine is chosen there; per-picture `item_motion[].motion` is still capped at 300 by the gateway schema (a contract change); legacy `UnifiedPromptResolver` still joins SDXL pieces with spaces and does not dedupe the negative; `MAX_MOTION_IDEA_CHARS` stays 300 | ready |  | [research](research/video_pathway.md) |
| VIDEO-NAG-EVAL | Evaluate a CFG-1 negative method such as NAG on the 4-step A14B against TI2V and SVI (owner: negatives are needed); design per the GPU A/B rules; an own node is allowed | waits | An idle-GPU slot | Owner decision; [research](research/video_pathway.md) |
| PROMPT-RELAY-OWN-NODE | Keep writing our own timed-prompt node on the table (Rob 19 Dec) beside the kijai PromptRelay trial | waits | PROMPT-RELAY-LONG: the 81-frame trial could not show a gain, plain prompts already did every action | [research](research/video_pathway.md) |
| RECIPE-PROMPT-REWRITES-LEFT | Left of RECIPE-PROMPT-REWRITES (clip recipes and SDXL texts are done): the Heroe13 preset 'neg: ' text (repo presets/, needs a PR); Blowjob final split into two; the two empty recipes (Head, Striptease continue) and the duplicate 'Head' name; 'naked' in the global positive is kept (Rob's call). The recipe data is Rob's. The cyberrealistic preset has the same two stray 'neg:' prefixes PR 1136 removed from Heroe13 | rob | Rob's go on each | Backups qual/tmp/recipe-edit/ (before.json, after.json, backup-sdxl-20261219); [research](research/video_pathway.md) |
| COMFY-0482-CONT-SEGMENT | PR 1015 leaves the 0.48.2 Animate continuation segment experimental; long follows opt in without a warning. Validate and approve it, or add a warning line to the long-follow summary | waits | An idle-GPU slot for the validation | From PR 1015; [research](research/video_pathway.md) |
| CHAR-VIEWS-1 | Character view record and service (= first part of CHAR-LIB CL-1). Owner answers 20 Dec: the app keeps its own copies of up to 4 approved pictures per character; one look (clothes, hair) per pack | waits | CHAR-VIEWS-RETEST: the 24-clip test of 21 December could not pass (12 of 12 in both arms; preference 4 to 0 for the pack). Rob 22 Dec: look deeper | CHAR-VIEWS design; [research](research/video_pathway.md) |
| CHAR-VIEWS-2 | Start a clip from an approved view | waits | CHAR-VIEWS-RETEST: the 24-clip test of 21 December could not pass (12 of 12 in both arms; preference 4 to 0 for the pack). Rob 22 Dec: look deeper | CHAR-VIEWS design; [research](research/video_pathway.md) |
| CHAR-VIEWS-3 | Characters screen and To Rate approval of views, PC and phone | waits | CHAR-VIEWS-RETEST: the 24-clip test of 21 December could not pass (12 of 12 in both arms; preference 4 to 0 for the pack). Rob 22 Dec: look deeper | CHAR-VIEWS design; [research](research/video_pathway.md) |
| CHAR-VIEWS-4 | Storyboard shots from views | waits | CHAR-VIEWS-RETEST: the 24-clip test of 21 December could not pass (12 of 12 in both arms; preference 4 to 0 for the pack). Rob 22 Dec: look deeper | CHAR-VIEWS design; [research](research/video_pathway.md) |
| CHAR-VIEWS-SCENE | Put an approved view in a scene (edit a view into a setting, Rob approves) | waits | CHAR-VIEWS-RETEST: the 24-clip test of 21 December could not pass (12 of 12 in both arms; preference 4 to 0 for the pack). Rob 22 Dec: look deeper | CHAR-VIEWS design; [research](research/video_pathway.md) |
| VIDEO-10A-PICKER-REST | PC picker from the library for drag clips, and a REVIEW_GATEWAY "Clip forms" section | waits | REVIEW-GATEWAY-CONDENSE (doc room) | Left by PR 1049; [research](research/video_pathway.md) |
| PHONE-DRAG-DRAW | Draw a cut-out and path on a picture on the phone; the PC makes the drag video and mask with src/video/drag_video_maker.py (no upload needed) | ready |  | docs/roadmap/research/phone_upload.md; [research](research/phone_redesign.md) |
| LTX25-LORA-BACKSLASH | `unlisted_ltx_lora_files` (src/video/ltx25_loras.py ~368) compares names exactly: if Windows ComfyUI lists a subfolder LoRA as `sub\style.safetensors`, it is refused at dispatch (the helper-LoRA check too). Check on the first GPU run. The 22 December run had no LoRA in a subfolder, so the question is open | ready |  | PR 1073 review; [research](research/video_pathway.md) |
| LTX25-TURBO-DISTILL | A trial of the LTX-2.5 turbo distill LoRAs (r128, r256). Both files say they are made for the int8-dev model, not the distilled one, and only the distilled one was found on the PC, so the trial cannot run | rob | The owner: download the int8-dev model or drop this row | Files are in the Lora folder; [research](research/video_pathway.md) |

## 64 GB plan and GPU runs

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| LIMITS-DIRECT-TRIALS | The GPU trials PIN-A14B, KEEPWARM-TI2V and LTX-CW: `python -m tools.qualification.limits_item5 --run-direct --plan-digest D --bindings FILE --attest-ltx-licence` (code in PR 912). Owner said run all three on 20 Dec, with PIN-A14B re-measured on 64 GB. PIN-A14B and KEEPWARM-TI2V ran on 22 December (4 of 4); only LTX-CW is left | ready | The GPU line; LTX-CONFIRM-LEFT changes the same tool | [plan](research/video_64gb.md) |
| LIMITS-REPORT | After the trials and the inbox arms: run `--report` and decide the proposed limit changes (pinned memory, TI2V keep-warm 120, V34 LTX floor) | waits | LIMITS-DIRECT-TRIALS and the inbox arms | [plan](research/video_64gb.md) |
| V64-IMAGE-LIMITS | Figures for the I8 and Q8 image limits | rob | Rob saving Custom recipes for ideogram4, qwen20, qwen21 and qwen21_turbo | [plan](research/video_64gb.md) |
| V64-LORA-LIBRARY | Import your own LoRAs into the helper slots | ready |  | [plan](research/video_64gb.md) |
| V64-MOTION-V14 | A14B at 6 steps and one 161-frame clip, in one rating | waits | An idle-GPU slot on the PC | [plan](research/video_64gb.md) |
| GPU-ANIMATE-LONG | Animate-2 past 121 frames | waits | A package to build it; none is written | [record](../work_packages/ANIM-LONG_follow_whole_driver.md) |
| REFPACK-FACE-SCREEN | ArcFace identity score in Review and To Rate, flag only: the measuring stick for every identity option (SVI Pro gate 2, ref-pack, compose-scene, LoRA); do it first. Check the buffalo_l licence | ready | A free slot. LORA-ID-01A/01B do the scoring; this row is the in-app flag (Rob: "I do want it."). Flag only: the blind sitting is the identity verdict, ident_score never passes or fails | From CLIP-ANALYSIS; PC and phone together; [research](research/video_pathway.md) |
| SKELETON-DRIVER-TRIAL | Does Animate-2 follow a drawn stick-figure clip as well as a real one: code-made driver clips, then a short GPU trial with a blind sitting | ready | An idle GPU for the trial | ref-pack-design.md section 2; [research](research/video_pathway.md) |
| REFPACK-MOTION-LIB | A motion library for the character pack | ready | Nothing: the stick-figure trial was rated 23 December (movement good 3 of 4 yes, 1 partly; same person 4 of 4) | ref-pack-design.md section 4; PC and phone together; [research](research/video_pathway.md) |
| FACE-QUALITY-2 | FACE-QUALITY step 2 and 3 (step 1 is PR 1014, the sclera-colour screen, backtest at 0.35: 5 of 39 eye/face Deletes, 0.8% of Keeps): AI review on face crops for artifacts and bad faces (GPU worker), show the flag on phone and PC, hook into screen_clips.py and REF-PACK-SCREEN; plus a Rob-labelled coloured-sclera set to measure recall | waits | Rob's labelled set (run packs with ADetailer off and delete eye/face pictures with the reason) | docs/work_packages/FACE-QUALITY_check.md; [research](research/video_pathway.md) |
| FACE-ADETAILER-AUTO | Rob 19 Dec: the auto face fix identifies bad faces, selects them for an ADetailer run, scores them again, perhaps tells minimal/moderate/severe re-work and sets the ADetailer settings per image. Steps: (1) Rob's labelled set; (2) FACE-QUALITY-2 scored against it; (3) an opt-in "ADetailer only when the face check flags" stage with a re-score, phone and PC, default unchanged; (4) a GPU sweep of ADetailer denoise and steps per severity, Rob rates in To Rate; (5) severity tiers set ADetailer settings per image | waits | FACE-QUALITY-2 | [research](research/video_pathway.md) |
| IDENT-SCREEN-VRAM-PROBE | The ident_screen harness GPU-memory probe (Sampler) recorded 0 MiB in REFPACK-PILOT-3 | ready |  | REFPACK-PILOT-3; [plan](research/video_64gb.md) |
| IMG-IDEOGRAM46-EDIT | Single-reference picture edit with Ideogram 4.6 (graph `edit` in qual/reports/ideogram-46/trial.py, optional Ideogram46Snapback), PC and phone | ready | An idle-GPU slot | After PR 1071; [plan](research/video_64gb.md) |
| LORA-BASE-MODEL-CHECKPOINTS | After PR 1080 a checkpoint with an unrecognised base_model header shows 'unknown' instead of the filename hint: check the live library for any that changed | ready |  | PR 1080; [research](research/video_64gb.md) |
| KLEIN-COMFY-3 | Face pass on Comfy Klein via the core MediaPipe face nodes plus StableNewFaceTrackCrop and FacePaste (check single-picture use), blind on/off sitting | waits | The owner's yes to convert the two detector files; then COMFY-FACEPASS-BUILD | PR 1084 findings; [research](research/video_64gb.md) |
| CAT-RUN-1 | Settings-only model tests, group 1: 10 tests through the batch inbox on approved models (negative prompts, long prompt, native 2K, layout control, smoothing). Two need a saved recipe first (Klein Base 9B, FLUX.1 schnell). Run 22 December: tests 51, 53 and 78 (the asked camera and place changes did not show in any of the 3 Animate-2 clips). Left: 2, 4, 29, 30, 32 | waits | EXP-QWEN20-STEPS settles how image recipes run without a saved recipe | [run list](research/settings_only_tests.md) |
| CAT-RUN-2 | Group 2: 11 tests of experimental video workflows through an eval suite, ending in blind sittings where eyes are needed | ready | An idle-GPU slot | [run list](research/settings_only_tests.md) |
| CAT-RUN-3 | Group 3: 13 tests left with a harness already in the repo (LoRA checks, Ideogram 4.6, Qwen-Edit 2511, 720p clips); overlaps IMG-LORA-GPU-CHECKS, so run those together | rob | Rob names or approves LoRA files for FLUX.1, Qwen-Image and Qwen-Image 2.1 | [run list](research/settings_only_tests.md) |
| CAT-RUN-4 | Group 4: 14 tests Rob starts or rates in the app (masked edits, SVD, LTX-2.5 clips with sound, smoothing or two shots, the VIDEO-06B sitting) | rob | Rob at the PC | [run list](research/settings_only_tests.md) |
| CAT-RUN-5 | Group 5: 15 video tests that need new job fields (SeedVR2, continue, helper LoRA); add an Align Motion field to that package | ready | An idle-GPU slot for the SeedVR2 and helper LoRA tests; the continue tests still need a continue field in the batch inbox | [run list](research/settings_only_tests.md) |
| CAT-RUN-6 | Group 6: 13 tests the app's own model profile refuses today; each needs a new profile or workflow version. Klein with two references goes with COMFY-KLEIN-EDIT; the FLUX.1 tests and the Klein mask wait for their ComfyUI packages | rob | Rob chooses which profiles are worth it | [run list](research/settings_only_tests.md) |

## Second looks, the retests

Tests that were closed before they could show a gain, in the order to run them. Each uses HARD-CASE-SET where it says so, follows the comparison rule of the gap experiments and ends in a blind sitting. No run changes a default. About 30 GPU hours in all.

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| WAN-LORA-FAULT | Find the cause of the box-like and flashing clips in the from-behind case of LORA-ID-07b (all 8 clips). Seen 23 December: the clips with no LoRA show the same fault at the same seed, so test with no LoRA: the same picture and seeds with and without the distill LoRA, and one other from-behind picture, about 8 clips | waits | An idle-GPU slot (under 1 h) | Rob 22 Dec on the Wan LoRA: "It's doable, just needs more work"; [second looks](research/gap_experiments.md) |
| WAN-GHOST-CAUSE | Ghosting and phasing in Wan clips: Rob's ratings of 23 December name it in three-pass (2 of 3 clips) and in SVI at both CFG values ("some setting or config might be incorrect, please investigate"); the from-behind clips of WAN-LORA-FAULT show it too. First a desk check of the three-pass and SVI workflows against their reference workflows (step split, shift, LoRA strengths, the previous-latent input), then one pair each | ready |  | No GPU for the desk check; share clips with WAN-LORA-FAULT; qual/reports/gpu-line-10/report.md; [second looks](research/gap_experiments.md) |
| WAN-LORA-HARD-CASES | First make the Wan character LoRA change the clip: measured 23 December, a LoRA clip differs from its no-LoRA twin by 1 to 2.5% of the pixel range (low-noise expert only, strength 1.0), so try both experts and a higher strength. Then rate it on cases where the start picture does not show the face; both earlier ratings used clips that kept the person without it | waits | HARD-CASE-SET and WAN-LORA-FAULT | [second looks](research/gap_experiments.md) |
| CHAIN-3-RUNNER | Build a runner for the three-clip chain test: eight people, three joined clips, today's Continue against Continue with the Wan character LoRA; CONT-6's pass marks. Building only: the run needs its own yes, and so far one person has such a LoRA | ready |  | Owner 23 December; `tools/qualification/cont6_three_in_a_row`; [second looks](research/gap_experiments.md) |
| WAN-LORA-RETRAIN | Train again with what the first run left out: both experts (was LORA-ID-09), full-size stills beside the 384x512 clips, two ranks; then the same hard-case rating | waits | WAN-LORA-HARD-CASES showing room to gain | [second looks](research/gap_experiments.md) |
| CHAR-VIEWS-RETEST | Approved views against the front picture on hard cases and across two shots of a storyboard; rule: the pack fails less often where the front picture fails, and is preferred more often (21 December: 12 of 12 in both arms, preference 4 to 0 for the pack) | waits | HARD-CASE-SET; an idle-GPU slot (about 1.5 h) | [second looks](research/gap_experiments.md) |
| FACEPASS-HARD-CASES | The clip face pass on clips that need it (small or far faces, clips deleted for the face), denoise 0.3, 0.45 and 0.6, and the arm with the SDXL character LoRA inside the pass, which never ran | waits | HARD-CASE-SET; an idle-GPU slot (about 1 h) | [second looks](research/gap_experiments.md) |
| MOVE-SINGLE-POINT | Wan-Move with single-point paths as the judged arm (followed in 9 of 12 and 9 of 11, level with A14B on looks); bring peak VRAM under 11,776 MiB (over by 107 and 155 MiB) with fewer frames, a smaller size or block swap; find why a same-seed repeat differs | waits | An idle-GPU slot (about 2 h) | [second looks](research/gap_experiments.md) |
| CAMERA-WORDS-A14B | Camera words on plain A14B, three wordings each for low angle, orbit and a new place, as the control arm of VIDEO-11; the 22 December try used Animate-2, which follows its driver | waits | VIDEO-11, in the same run and sitting | [second looks](research/gap_experiments.md) |
| VIDEO-10B-BACKGROUND | Time-to-Move, rated 23 December: followed in 12 of 12; looks right 4.2 of 5 for the camera moves (4 of 6 scored 5; two pans smear) and 2.7 for the drags (lines or objects left behind in 5 of 6). A background clock was tried the same day and doubles the subject. Left: an inpaint fill of the hole, outpainted pan edges and a no-drag control. The push-in camera move is usable as it is | waits | An idle-GPU slot (about 1 h); before PHONE-DRAG-DRAW ships its drag | qual/reports/gpu-line-12/report.md and gpu-line-14/report.md; [second looks](research/gap_experiments.md) |
| Z-IMAGE-TUNE | Better Z-Image settings (Rob 22 Dec): a grid of steps, shift and sampler; the face pass rated again now that it runs at shift 9 and not 3.5; the 2048 upscale rerun after PR 724; the Z-Detail-Slider refusal | waits | An idle-GPU slot (about 1 h) | [second looks](research/gap_experiments.md) |
| MODEL-SETS-HARNESS | One test harness, no app change, for the four model sets downloaded on 22 December (the four rows below); `model_patches` is added only in the harness's private copy of the model path config | ready |  | Owner 23 December; pattern: `tools/qualification/camera_control`; [second looks](research/gap_experiments.md) |
| QWEN21-TEXTURE-VAE | Qwen-Image 2.1: the same 8 latents decoded with the normal VAE and with the texture-fix VAE | waits | MODEL-SETS-HARNESS, the owner's packs x models batch, then an idle-GPU slot (first of the four) | [second looks](research/gap_experiments.md) |
| QWEN20-LIGHTNING-8 | Qwen-Image 20B: 8 steps with the Lightning LoRA against 20 steps without, 8 prompts, same seeds, with times | waits | MODEL-SETS-HARNESS, the owner's packs x models batch, then an idle-GPU slot (second) | [second looks](research/gap_experiments.md) |
| ZIMAGE-CONTROL-LITE | Z-Image Turbo with ControlNet Union 2.1 lite (2602, 8 steps): 8 pose pictures at strength 0.65 and 1.0, and without control | waits | MODEL-SETS-HARNESS, the owner's packs x models batch, then an idle-GPU slot (third) | Owner 23 December; [second looks](research/gap_experiments.md) |
| WAN-ORBIT-LORA | Orbit LoRA pair on A14B image-to-video: 4 start pictures with and without it, 8 clips, same seeds, the direction in the prompt; passes if the camera circles and the person holds | waits | MODEL-SETS-HARNESS, the owner's packs x models batch, then an idle-GPU slot (fourth); VIDEO-11's run gives the plain-words comparison | Pass rule: CAM-343; [second looks](research/gap_experiments.md) |
| ADETAILER-HANDS-SWEEP | The hand follow-ups named on 16 November and never run, on pictures with missing or extra fingers: hands on against off, denoise 0.25 against 0.40, 640 against 768, fewer face steps | waits | An idle-GPU slot (about 1 h) | [second looks](research/gap_experiments.md) |
| COMFY-SDXL-SPEED | Find the 5 s between ComfyUI and Forge on a warm SDXL picture (16.7 s against 11.6 s); Rob preferred the ComfyUI picture in 6 of 8 pairs | waits | An idle-GPU slot; goes with JOB-OVERHEAD-SDXL | [second looks](research/gap_experiments.md) |
| IDEOGRAM-FAIR-PAIR | Ideogram 4.6 at full precision against 4.0: the rated pair differed in model, precision (4.0 4-bit, 4.6 8-bit) and engine, and 4.6 takes 10 s against 214 s; no record of a full-precision run was found | waits | An idle-GPU slot (under 1 h) | [second looks](research/gap_experiments.md) |
| FINISH-HARD-SOURCES | The finishing passes on sources that need them (a soft 480p clip, a flickering one, a dark one), the enlarged ones looked at on the PC as well (phone copies are encoded again; the tie of 22 December was three pairs on one clean clip) | waits | An idle-GPU slot (about 1 h) | [second looks](research/gap_experiments.md) |
| LTX25-LORA-FAIR | The LTX-2.5 LoRA slot at 0.5, 0.8 and 1.0 with different seeds and a sitting; the first check had one real pair at 0.8 | waits | An idle-GPU slot (about 1 h) | [second looks](research/gap_experiments.md) |
| PROMPT-RELAY-LONG | Timed prompts where plain prompts fail: three or more actions in order, and 161 frames, with our own window-aware node (the kijai node mis-times under context windows) | waits | A design for the node | [second looks](research/gap_experiments.md) |
| MAGREF-TWO-PEOPLE | MAGREF only where A14B cannot go: two people, a person and an object, from reference pictures; mask and reference canvas wired in the test harness, a short step count | waits | MOVE-SINGLE-POINT first; an idle-GPU slot (about 3 h) | [second looks](research/gap_experiments.md) |
| LONG-CLIP-WINDOWS | The core context windows with `retain_first_frame` at 161 and 241 frames against RIFLEx (loop-free with it and without it alike: 3 of 6 at 161 frames, 1 of 6 at 241; one seed) | waits | An idle-GPU slot; goes with V64-MOTION-V14 | [second looks](research/gap_experiments.md) |
| BAKEOFF-CURRENT-RECIPES | Rate the unsettled pairs of the bake-off again with today's recipes (15 of 16 neighbouring pairs overlapped; PRs 1196, 1198 and 1243 changed recipes since) | waits | MODEL-RECIPE-CHECKS | [second looks](research/gap_experiments.md) |
| COMPILE-RECOMPILE-CAUSE | One torch.compile fix attempt: the 41% slowdown came with the recompile limit hit, and the log of that run already names the causes (one compiled function shared by layers of different sizes, a LoRA patch key per block, the type of the head layer). Try compiling per block or without the LoRA patched in; stop there if it is still slower | waits | An idle-GPU slot (about 15 minutes); Rob said yes on 23 December | qual/gpu-experiments/E4/direct/E4-COMPILE/comfy.log; [second looks](research/gap_experiments.md) |
| AI-ASSIST-VERDICT | A first quality verdict for AI Assist: Rob rates 20 rewrite suggestions blind, and the app counts accepted suggestions; then the real-picture test AI-VL-242 | ready |  | A stronger model on the Mac is the second arm once VIDEO-ADAPT-150 is set up; [second looks](research/gap_experiments.md) |
| PROMPT-TOOLS-MEASURE | A before and after sitting for the prompt optimizer and the prompt rewrites: ten prompts, old against new | waits | An idle-GPU slot | [second looks](research/gap_experiments.md) |
| LEARNING-DAILY-TEN | Learning picks about ten pictures a day for To Rate with 1 to 5 stars per category (Rob 22 Dec); the last of 436 real star ratings is of 15 December because the phone never asks (it writes a fixed 4 or 2) | ready |  | PC and phone together; [second looks](research/gap_experiments.md) |

## Repository audit

Rules, lanes and overlaps: [packages-audit.md](packages-audit.md).

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| AUDIT-17 | Removal rule for phone feature flags. Make overdue flags a warning or a scheduled report first, so a date alone never turns main red. The parity study of 22 December lists the flags that are finished with | waits | 26 December, when the first flags turn 30 days old | [prompt](packages-audit.md) |
| AUDIT-22D-PHONE | The shared next-test list on the phone (the PC half is PR 865) | rob | Rob's OK of the phone table | [research](research/repo_audit.md) |
| AUDIT-26 | Two shared state modules move to a leaf package | ready | Runs with no other package open; Rob reviews | [prompt](packages-audit.md) |
| AUDIT-27 | One typed video intent for the PC tab, the phone and batches | held | Not picked on 13 December; AUDIT-28 helps it | [research](research/repo_audit.md) |
| AUDIT-30 | Untangle and retire the Operator Site | held | Not picked on 13 December | [research](research/repo_audit.md) |
| CODE-HEALTH-7 | The AppController sidebar contract (slice 7) | held | Approved for later on 28 November | [plan](../work_packages/CODE-HEALTH_appcontroller_executor_review.md) |
| AUDIT-20C-RECORD | After the first rated capability batch: run `python -m tools.qualification.system840 record-batch`, commit the ledger change, name the command in the batch inbox runbook (left by PR 886) | waits | A rated capability batch (the gateway was deployed on 16 December) | [research](research/repo_audit.md) |
| CI-CENSUS-XDIST | Trial `pytest-xdist -n 4 --dist loadfile` per census shard on the 4-vCPU runner; owner decision, because `run_pr_gate.py` documents shared ports, files and process state in this suite | rob | Rob's decision | PR 1077; [research](research/repo_audit.md) |
| CI-CENSUS-TIMINGS-AUTO | Re-run `census_shards.py refresh-timings` on a schedule (212 files had gone unmeasured) | ready |  | PR 1077; [research](research/repo_audit.md) |
| LOCAL-GATE-SPEED | `run_pr_gate --parity` runs affected tests serially in one process: on the PC beside other gates and GPU training it is about 6x slower than hosted (PR 1073: 205 files, about 926 s hosted, about 100 min local). Options: a time budget in affected_tests (direct tests only past N s), local xdist for non-GUI folders. Dropping --parity from the package rules is done (20 Dec) | ready |  | PRs 1073, 1081; [research](research/repo_audit.md) |
| TEST-REFUSED-TOKEN-FLAKE | tests/app/test_queue_control_api.py::test_refused_without_or_with_wrong_token hit WinError 10053 once under load. Seen a second time on 21 December | ready |  | PR 1079; [research](research/repo_audit.md) |
| TESTING-DOC-NO-PC-LOAD | Trim `TESTING_AND_CI.md` (over budget: 38,560 against 38,293), keep the cap, then add the no-PC-load line (owner chose this 20 Dec; PR 965 note) | ready |  | [research](research/repo_audit.md) |
| AUDIT-23C | Re-tune the 1.5 s / 0.75 s startup scan gaps; maybe defer the video-eval catalog and photo/OpenPose listing too | waits | The start-up numbers from PC-REPORTS | From PR 998; [research](research/repo_audit.md) |
| AUDIT-25-DISPATCH | Find out why the scheduled weekly coverage run of 21 December failed, and fix it; branch coverage and a trend or baseline are out of scope on purpose | ready |  | Left by AUDIT-25 (PR 1008); [research](research/repo_audit.md) |
| REVIEW-GATEWAY-CONDENSE | REVIEW_GATEWAY.md is frozen over its size cap (244,110 bytes after slice 1 against 40,000). Slice 1 (sections 1-14, PR 1075) is merged. Left: slices 2 to 5 (sections 15-27, 28-40, 41-50, 51-65), then step 5, an owner decision: split into per-feature docs (a total_budget change) or a pass that replaces facts with code pointers | ready | Step 5 waits on Rob's choice | Docs; PR 1075 body has the plan; [research](research/phone_redesign.md) |
| DOC-CHAR-TRAIN-STATUS | Section 0 of the character embedding workflow doc says what the Character Training tab does since PR 1058 | ready |  | Section 0 of docs/Subsystems/Training/Character_Embedding_Workflow_v2.6.md: tab lists characters and six steps, no HOLD label, Training says "not available yet", the old trainer form is gone; [research](research/repo_audit.md) |
| DIFFUSERS-WAIT-COMFY-SCRIPTS | Switch the Ideogram LoRA check script to `prepare_for_waiting` with wait_seconds about 180 and add the runbook line | ready |  | PR 1078; [research](research/video_64gb.md) |

## Phone redesign

Shared rules, and the packages to split first: [packages-phone.md](packages-phone.md).

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| PHONE-UX-21 | Open from saved lists with one start-up call | ready | Split plan `qual/phone-ux-split-plan.md`: 21A (PR 968) and 21B (PR 978) merged; 21C left (feature set-up calls behind the first paint; also drop the 13 repeated `/api/session` reads on a warm open, noted on PR 968) | [prompt](packages-phone.md) |
| PHONE-UX-30 | An as-built page per screen | held | Parked by the owner on 21 December | [prompt](packages-phone.md) |
| PHONE-UX-16B | Move the remaining hard-coded phone strings (about 2,000 in 119 static files) into the labels file, splitting `labels.js` by feature first (300-line core cap); several feature-folder packages | held | Parked by the owner on 21 December | [research](research/phone_redesign.md) |
| PHONE-UX-16-GUARD-2 | The vocabulary guard still misses multi-line `plural()` calls and the `countOf` / `countText` helpers (left by PR 961) | ready | No prompt written | [research](research/phone_redesign.md) |
| PHONE-UX-17A-PICTURES | A pictures-only review stream so Review home's Pictures filter can come back (needs `core/store.js` or triage) (left by PR 966) | ready | No prompt written | [research](research/phone_redesign.md) |
| PHONE-LOADER-NARROW | The phone's first screen still loads about 22 of 30 features: narrow the `form.tools` and `item.tools` slot asks so more stay on demand | ready |  | PR 1076; [research](research/phone_redesign.md) |
| PHONE-LOADER-MANIFEST-FRAGILE | `static_files.describe_features` reads fills and `on` from feature.js by regex only: a `bus.on` or `contribute` in a sub-module or through a variable is missed silently. Add a check test, or declare them explicitly | ready |  | PR 1076 review; [research](research/phone_redesign.md) |
| PHONE-UX-09A-NITS | No right swipe on non-held lane items (Mark done stays a button); the lane strip duplicate stays later (owner 20 Dec) (left by PR 980) | ready |  | [research](research/phone_redesign.md) |
| PHONE-NOTIFY | Part 1, the gateway, is PR 1186; part 2, the events, is in review. Left: part 3, on and off switches on phone and PC, one real push to an Android and an Apple phone, and a notice for a running job that hangs. Whole plan: Web Push from the gateway (NOTIFY-BOUNDARY, NOTIFY-GATEWAY, NOTIFY-PHONE of the PHONE-UX-32 decision paper; move that paper into docs/roadmap/research). Owner chose design A on 20 Dec: the gateway sends, VAPID, fixed codes, no content. Events: Needs you, Run finished, Job failed or stalled, PC went offline, and the queue finished and quiet for over 5 minutes (not a stall or failure; tells him the GPU is free). Quiet hours 22:00 to 05:00 with a morning summary at 05:00 | waits | Part 2, then PHONE-UPLOAD-PAGE (same files) | [research](research/phone_redesign.md) |
| PC-LAST-DECISION-LOOKS | PC strip matches the phone: lane word, clip-frame thumbnail and the held-decision countdown (owner said yes 20 Dec) | ready |  | [research](research/phone_redesign.md) |
| LEARNED-LEFTOVERS | Left by LEARNED-1, 2 and 3-4 (PRs 1016, 1017, 1024): per-experiment Close as abandoned on the PC; reconcile the dry-run count 26 against the analysis 35; read-only check of find_starts on the live jobs DB and ledger (mode=ro); log gateway-side choice_unavailable refusals before the PC handler; PC 'Rate it' on finish_or_close; REVIEW_GATEWAY.md 'Learned' sections (close experiments, test start pictures, Restore, Got it, PC Test it) once condensed. Add the missing Update on/off paragraph to REVIEW_GATEWAY.md | waits | REVIEW-GATEWAY-CONDENSE (running 20 Dec) for the doc part | [research](research/phone_redesign.md) |
| PHONE-UPLOAD-PAGE | The phone upload page (package 4). Also check that the clip forms refresh when an uploaded video reaches the Motion Library | ready |  | PR 1046; [research](research/phone_redesign.md) |
| PHONE-UPLOAD-REVIEW-SECTION | Pictures sent from the phone get their own section in Review instead of "other": a source value in the gateway protocol, the publisher, the schema and the page | ready | Can go with PHONE-UPLOAD-PAGE | Left by PR 1174; [research](research/phone_redesign.md) |
| PHONE-UPLOAD-LIVE-CHECK | One picture and one MOV from a real phone through the live gateway; time the Motion Library import, which can hold decisions while it runs | waits | A deploy and PHONE-UPLOAD-PAGE | Left by PR 1174; [research](research/phone_redesign.md) |
| PHONE-LTX-LORA-RECIPE | The phone's clip sheets fill the LTX LoRA from a recipe, and "save as recipe" from a finished clip keeps it | ready |  | Left by PR 1180; [research](research/phone_redesign.md) |
| PHONE-UPLOAD-PC-CHECK-LEFT | Prove ComfyUI reads the lossless mask; decide Display P3 to sRGB; 10-bit HDR to 8-bit without tone mapping; package 3 sends MOV as video/quicktime | ready |  | Left by PR 1057; [research](research/phone_redesign.md) |
| CHAR-TRAIN-3B | Training-stills step: render through the queue, score, To Rate, export, both screens; decide from-behind and swim pictures (LORA-ID-04). Writes the step details the phone's Characters page shows | ready | GPU runs in an idle slot | CHAR-TRAIN design section 7; [design](../work_packages/CHAR-TRAIN_character_training_in_the_app.md) |
| CHAR-TRAIN-4 | New-character start on the phone, and the reference-sheet step | waits | CHAR-TRAIN-3B | CHAR-TRAIN design section 7; [design](../work_packages/CHAR-TRAIN_character_training_in_the_app.md) |
| CHAR-TRAIN-5 | Training-clips step. Rob 23 December: clips stay in the walkthrough beside pictures; the trainer takes its settings from WAN-LORA-RETRAIN | waits | CHAR-TRAIN-3B | CHAR-TRAIN design section 7; [design](../work_packages/CHAR-TRAIN_character_training_in_the_app.md); [design](../work_packages/CHAR-TRAIN-WALKTHROUGH_design.md) section 8 |
| CHAR-TRAIN-6 | Memory measurement, trainer adapter, runner and training step | ready |  | CHAR-TRAIN design section 7; [design](../work_packages/CHAR-TRAIN_character_training_in_the_app.md) |
| CHAR-TRAIN-7 | Checkpoint test, blind pick, register and use in packs and clips | waits | CHAR-TRAIN-6 | CHAR-TRAIN design section 7; [design](../work_packages/CHAR-TRAIN_character_training_in_the_app.md) |
| CTW-1 | The training coach on PC and phone: step bar, coach text, gate checklist, next action; type, focus and use on the record; an empty advice field for AI Assist. No jobs. Rob answered the ten design decisions on 23 December | ready |  | [design](../work_packages/CHAR-TRAIN-WALKTHROUGH_design.md) sections 5, 6 and 8 |
| CTW-2 | Reference step on both screens: choose from kept pictures, upload, make one; picture checks without the face score. Takes the phone start of CHAR-TRAIN-4 | waits | CTW-1 | [design](../work_packages/CHAR-TRAIN-WALKTHROUGH_design.md) section 6 |
| CTW-3 | Angles step: angle edits as queue jobs with Klein edit, To Rate, approved angles stored and counted as the character's views | waits | CTW-2; GPU runs in an idle slot | [design](../work_packages/CHAR-TRAIN-WALKTHROUGH_design.md) section 6 |
| CTW-4 | After the test: "what is wrong" checklist, fix table, one-tap fix rounds, versions | waits | CHAR-TRAIN-7 | [design](../work_packages/CHAR-TRAIN-WALKTHROUGH_design.md) section 6 |
| CTW-5 | Face only as the second type | waits | CHAR-TRAIN-3B | [design](../work_packages/CHAR-TRAIN-WALKTHROUGH_design.md) section 6 |
| CTW-6 | Outfit, setting and style: one design note each, then build | waits | CTW-4 | [design](../work_packages/CHAR-TRAIN-WALKTHROUGH_design.md) section 6 |
| CTW-7 | Design note: where AI Assist advice fits the coach (reads the reference, names what the set lacks, proposes the fix after the test). Rob 23 December: "look for opportunities to utilize AI assist and plan for that eventuality" | waits | CTW-1 and AI-LOOK-AGREEMENT | [design](../work_packages/CHAR-TRAIN-WALKTHROUGH_design.md) section 8 |
| EDIT-TOOL-COMPARE | Klein edit against Qwen edit by kind of change (angle, outfit, setting, light, distance, from behind) on two characters, rated: same person, change made, quality, time. Says when the coach offers which (Rob 23 December: "more testing to see when and where one is better"). So far Klein 7 of 8 and Qwen 6 of 8, and a Qwen edit 12 of 12 in LORA-ID-10 | waits | An idle-GPU slot (about 2 h) | [design](../work_packages/CHAR-TRAIN-WALKTHROUGH_design.md) section 8 |
| QWEN-EDIT-APP | Qwen Image Edit as an app queue job on PC and phone, so the walkthrough can offer both tools; Klein edit has one, Qwen edit runs only in test scripts | waits | EDIT-TOOL-COMPARE showing where Qwen is better | [design](../work_packages/CHAR-TRAIN-WALKTHROUGH_design.md) section 6 |
| PMF-4 | Full section editing on the PC | waits | PMF-2B | Sonnet 5.5 High; PMF design section 11; [design](../work_packages/PACK-MODEL-FIRST_model_first_prompt_packs.md) |
| PMF-5 | Sections on the phone: read, use and save | ready |  | Opus 5.5 High; PMF design section 11; [design](../work_packages/PACK-MODEL-FIRST_model_first_prompt_packs.md) |
| PMF-6 | Helper drafts: tags to sentences, side by side, yes per row | waits | PMF-4, PMF-5 | Opus 5.5 High; PMF design section 11; [design](../work_packages/PACK-MODEL-FIRST_model_first_prompt_packs.md) |

## Checks only Rob or his PC can do, and loose ends

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| PC-LOOK-REPORT | Keep or cut the automatic AI look, from its report (AUDIT-22B) | waits | 26 December, then Rob's choice | [research](research/repo_audit.md) |
| PC-FAULT-DRILLS | Fault drills, live-update rollback and a hung shutdown on the real PC (AUDIT-14, 20A) | rob | Rob running them | [runbook](../runbooks/fault_drills.md) |
| PC-REPORTS | The reliability report on the real job database (AUDIT-10), and AUDIT-21A's expected saving of about 57 MB. Both report tools ran once on a copy on 21 December | rob | Rob running them | [research](research/repo_audit.md) |
| PC-WARM-FAMILY | GPU check of PR 876: a full-picture clip, then start-and-end within 120 s, is warm | ready | An idle-GPU slot; the PC app has carried PR 876 since the 16 December restart | [plan](research/video_64gb.md) |
| OLD-SESSIONS-ARCHIVE | Archive three sessions the app refused as live (CANNY-13-SQUARE-FIX, CI-OPENCV, RIFE-CONT-UNSMOOTHED; their PRs merged) | rob | Rob, from the sidebar | 19 Dec; [research](research/repo_audit.md) |

## Sound, LTX-2.5 and the Mac

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| AUDIO-DO-NOW-LEFT | Clip sound kept in joined films; a sound button on the other phone players; a volume setting for the music track | ready |  | Left by PR 1135; [pipeline](../Subsystems/Video/VIDEO_PIPELINE.md) |
| LTX-CONFIRM-LEFT | tools/qualification/limits_item5 no longer describes a confirmation per LTX-2.5 job; remove the unused attest setting and reason from the phone protocol | ready |  | Left by PR 1164; [research](research/repo_audit.md) |
| AUDIO-A1 | First package of the sound phase: effects, ambience and music before dialogue, private use only | ready | A brief | Fable study of 21 December; [pipeline](../Subsystems/Video/VIDEO_PIPELINE.md) |
| AUDIO-A2-A9 | The other eight sound packages; split as they start | waits | AUDIO-A1; no downloads without Rob's yes | Fable study of 21 December; [pipeline](../Subsystems/Video/VIDEO_PIPELINE.md) |
| VIDEO-ADAPT-160A | Real clips on the MacBook, one at a time | waits | VIDEO-ADAPT-150 (step G) | [handoff](../work_packages/MACBOOK_handoff.md) |
| VIDEO-ADAPT-160B-G | The other six Mac packages; split when 160A merges | waits | VIDEO-ADAPT-160A; two need Rob's yes | [handoff](../work_packages/MACBOOK_handoff.md) |
| AUDIO-MODEL-TESTS | Test the sound models before building on them: effects, room sound, voices, lips, voice-first clips and music, with blind sittings | rob | Yes to the downloads, and to a small sound worker for models ComfyUI cannot run | [deep dives](research/deep_dives_2026-12.md) |
| MAC-HOLD-LEFT | A Mac job never strands the queue: a forced release for an unreadable record, the hold shown on the phone with check and release, and an unreachable Mac waits instead of failing the job | waits | VIDEO-ADAPT-160A, decided together | Left by PR 1182; [handoff](../work_packages/MACBOOK_handoff.md) |

## Test matrix, catalogue and evidence

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| MATRIX-M6 | Mask and ControlNet tests in the matrix | ready |  | tools/matrix; [research](research/repo_audit.md) |
| MATRIX-M7 | Blind sittings and verdicts from the matrix | ready |  | tools/matrix; [research](research/repo_audit.md) |
| MATRIX-M8 | First full loop on the GPU | waits | MATRIX-M6, MATRIX-M7 | tools/matrix; [research](research/repo_audit.md) |
| MATRIX-M9 | Retire the test harnesses the matrix replaces, one released family at a time | waits | Rob reads the MATRIX-M8 result | tools/matrix; [research](research/repo_audit.md) |
| MATRIX-VIDEO-CELLS | The matrix can queue every video test, LTX included. PR 1176 queues video cells; check what LTX still needs | ready |  | Left by PR 1142; [research](research/repo_audit.md) |
| MATRIX-CONTINUE-CLIP | The batch inbox can continue a clip (`continue_from` in src/app/batch_inbox/schema.py), so the matrix can test Continue | ready |  | Left by PRs 1129 and 1176; [research](research/repo_audit.md) |
| MATRIX-ADETAILER-KIND | The matrix finds the face models; it reads the SDXL and Z-Image face pass as missing because the registry has no `adetailer` kind | ready |  | Left by PR 1176; [research](research/repo_audit.md) |
| VIDEO-DECISION-BACKFILL | Link the 20 old clip decisions the new rule can prove (append only); then find why about 507 picture decisions carry no job id | ready |  | Left by PR 1171; [research](research/repo_audit.md) |
| ANALYTICS-2 | The Analytics page on the phone | ready |  | PR 1124; [research](research/repo_audit.md) |
| ANALYTICS-3 | Live figures from the app's own finished jobs | waits | ANALYTICS-2 | PR 1124; [research](research/repo_audit.md) |
| ANALYTICS-1-LEFT | Hand-written aliases for the model names still unmatched after PR 1190 (short test names and quantised builds), or close it | ready |  | PR 1124; [research](research/repo_audit.md) |
| CATALOGUE-REFRESH-PYTHON | The catalogue refresh stops, instead of writing an empty file, when run with the wrong Python | ready |  | Private tool on the PC; [research](research/repo_audit.md) |
| EVIDENCE-NEXT-TESTS | The tests the ratings evidence asks for, about 6 GPU hours; choose from the 15 in the 21 December evidence study | waits | An idle GPU after CAT-RUN-1 | Fable study of 21 December; [research](research/repo_audit.md) |
| AI-LOOK-AGREEMENT | Score the saved AI looks against the owner's keeps and deletes; then he decides stop or go | ready |  | Fable study of 21 December; see PC-LOOK-REPORT; [research](research/repo_audit.md) |
| RATING-LOOP-2 | Phone and PC show "N sets on their way" and "sent, the PC has it" per set | ready |  | Follows PR 1151; [research](research/repo_audit.md) |
| TO-RATE-FLOW | The next prepared rating set opens by itself when one is finished; an empty To Rate page says why; measure how fast answers reach the PC | ready |  | Owner 23 December; builds on PRs 1245 and 1277; [research](research/repo_audit.md) |
| RATING-LOOP-GPU-CHECK | Measure whether copying a clip for a sitting slows a running GPU job | ready | An idle-GPU slot | PR 1151 assumes it does not; [research](research/repo_audit.md) |
| CLIP-QWEN-EDIT-ROUTE | Start clips of a character from an approved still plus a Qwen edit | ready | A brief | [research](research/video_64gb.md) |
| EVIDENCE-FREE-SITTINGS | Two answers without the GPU: rate seeds 2 and 3 of the bake-off, and compare the SeedVR2 pairs at full size on the PC before it is removed | ready |  | [deep dives](research/deep_dives_2026-12.md) |
| CATALOGUE-VIDEO-RATINGS | The owner's video ratings show in the Analytics data | ready |  | [deep dives](research/deep_dives_2026-12.md) |
| EVAL-SUITE-NESTED-KEYS | Unknown names inside nested settings (interpolation, ControlNet, camera) are refused too, and a model file in the wrong ComfyUI folder is noticed | ready |  | Left by PR 1191; [research](research/repo_audit.md) |

## Jobs, models and the PC app

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| IDEOGRAM40-BLOCKED-CARD | Ideogram 4.0's grey "blocked by safety filter" card counts as a failed job with the reason; try a structured caption, since harmless scenes trigger it | ready |  | Run of 22 December; [research](research/repo_audit.md) |
| IMG-LORA-CHECK-FINDINGS | Two test LoRAs were refused wrongly; Z-Image with a LoRA leaves almost no free RAM | ready |  | Runs of 20 and 21 December; [research](research/repo_audit.md) |
| JOB-OVERHEAD-SDXL | An SDXL picture takes 8.7 s and its whole job 15 s: find where the rest goes | ready | ASSET-REGISTRY-LOCK first | Batch of 21 December; [research](research/repo_audit.md) |
| MISSING-FILES-VIDEO-CHECK | One short MAGREF and one Wan-Move clip, to confirm the file check of PR 1122 | ready | An idle-GPU slot | PR 1122; [research](research/repo_audit.md) |
| DEPTH-MODEL-OFFLINE | Auto depth never downloads inside a queued job | ready |  | [research](research/video_64gb.md) |
| HELD-BATCHES-CANCEL | Cancel the nine held `eval-catrun2-*` batches on the Queue panel; they already ran directly | rob | The owner's yes | GPU runs of 22 December; [research](research/repo_audit.md) |
| USER-DATA-BACKUP-LEFT | Check the first daily copy after the update; fix the README and the runbook; the owner chooses photo sources and an off-PC copy. Also correct the assets README, which calls two real folders junctions | waits | The app update; Rob's answer | PR 1143; [research](research/repo_audit.md) |
| OFF-PC-COPY-2 | Also copy the motion library and the newest verified job database backup to the off-PC folder; never deletes a clip there | waits | PR 1285 | Owner 23 December; follows PR 1254; [research](research/repo_audit.md) |
| PC-LEARNED-SLOW-LEFT | A new rating no longer rebuilds the Learned list for 5 to 12 s | ready |  | Left by PR 1148; [research](research/repo_audit.md) |
| UNKNOWN-FAULTS-WATCH | What to note if the slow C: drive after a start or the hung phone tabs come back | held | A repeat | [research](research/repo_audit.md) |
| HOTSHOT-GIF | Decide whether the app gets a short-GIF option; Hotshot-XL was rated useful on 3 of 3 | rob | Rob's choice | Run of 21 December; [research](research/repo_audit.md) |
| VIDEO-DEFAULT-81-HELPERS | 81 frames with the helper LoRA pair as the default on phone and PC | rob | Rob's yes, it changes a default | Fable study of 21 December; [research](research/repo_audit.md) |
| RETIRE-VIDEO-LOW-YIELD | Hide the video engines that produced almost nothing kept (old A14B 4-step, Wan 5B, native SVD) from the pickers | rob | Rob's yes | Recount each before the change; Fable study of 21 December; [research](research/repo_audit.md) |
| DELETE-UNUSED-CAPS | Decide on capabilities nobody used. The ComfyUI picture path is not one of them: the section "ComfyUI first" builds on it | rob | Rob's choice per item | Recount each first; Fable study of 21 December; [research](research/repo_audit.md) |
| HIDE-NOGO-MODELS | Hide image models already judged not worth it from the pickers | rob | Rob's choice per model | Fable study of 21 December; [research](research/repo_audit.md) |
| JOB-EVIDENCE-QUESTIONS | Five smaller questions: a one-tap delete reason, which rating path stays, favourites, the backlog from before December, and marking ledger rows proven by use | rob | Rob's answers | Fable study of 21 December; [research](research/repo_audit.md) |
| PC-LOOKS-1 | One look each on the PC: the Character Training tab, the "Words for a Model" window, the Analytics page, the status bar during a ComfyUI job, and the pack list with Ideogram chosen | rob | Rob at the PC, after the update | [research](research/repo_audit.md) |
| PMF-2-Q4 | When a pack has no settings for the chosen model, use that model's recommended settings | rob | Rob's yes | [design](../work_packages/PACK-MODEL-FIRST_model_first_prompt_packs.md) |
| POSE-UI-ONE-PICKER-CLEANUP | Remove the unused old pose picker; a Remove button for an old value | ready |  | Left by PR 1104; [research](research/repo_audit.md) |
| CNET-POSE-DRAW-LANDSCAPE | "Make pose set" draws landscape poses without stretching | ready |  | Left by PR 1109; [research](research/repo_audit.md) |
| CNET-QUAL-CLOSE | Canny, Depth and OpenPose marked as tested in STATUS and the ledger; the ledger is also behind for Klein 9B, Qwen-Image and TI2V 720p | ready |  | PRs 1115, 1120; [research](research/repo_audit.md) |
| READ-ONLY-CHECKS-1 | One session answers six small questions from the logs, no GPU: sequence warm-up, stall bundle, clip gaps, menu teardown, packs cache fixture, VL220 test memory | ready |  | The six rows are in Closed; [research](research/repo_audit.md) |
| SONNET-56-DOCS | Current model names and effort levels in the session documents | ready |  | docs/ai/workflows/ORCHESTRATED_SESSIONS.md; [research](research/repo_audit.md) |
| DOCS-STALE-LEFT | Two documents that still say "never run" | ready |  | Left by PR 1150; [research](research/repo_audit.md) |
| QUEUE-CANCEL-AND-BRAKE | A cancel reaches only the job it names; three identical quick failures in a row hold that engine's jobs instead of failing the batch | ready |  | [deep dives](research/deep_dives_2026-12.md) |
| CRASH-REQUEUE-RULE | Which jobs run again by themselves after the app is killed; needs a saved mark that the request was sent | rob | The owner's choice | [deep dives](research/deep_dives_2026-12.md) |
| GPU-PROBE-SILENT-HOLD | A graphics card fault with no probe answer holds GPU jobs until one good probe; confirm the fault first | ready |  | [deep dives](research/deep_dives_2026-12.md) |
| SHUTDOWN-CLOSE-BOUND | Closing the app never waits without limit for the database | ready |  | [deep dives](research/deep_dives_2026-12.md) |
| PC-CATCH-UP | The PC continues many clips at once, holds an item undecided, rates any clip, shows rating tasks and saves a clip frame as a picture | ready |  | [deep dives](research/deep_dives_2026-12.md) |
| PC-DEAD-PANELS | Remove the panels nothing shows and the "Write with AI" button that is always disabled; check first that nothing uses them | ready |  | [deep dives](research/deep_dives_2026-12.md) |
| LIMITS-ONE-TABLE | One set of limits for the phone forms, the PC cards and the batch inbox | ready |  | [deep dives](research/deep_dives_2026-12.md) |
| CLIP-LENGTH-COST | The expected time shows beside each clip length on phone and PC | ready |  | [deep dives](research/deep_dives_2026-12.md) |
| BATCH-SETTINGS-WINNER | Packs x models: the Pipeline tab's SDXL settings apply only to SDXL models; every other family keeps its own | ready |  | Model checks of 22 December; [research](research/repo_audit.md) |
| BATCH-LORA-FAMILY | LoRAs, embeddings and variation seed made for SDXL are not sent to other model families | waits | BATCH-SETTINGS-WINNER, which may cover it | Model checks of 22 December; [research](research/repo_audit.md) |
| MODEL-RECIPE-CHECKS | Two pictures per model, old settings against new, for the Dreamshaper Lightning, Klein base 9B and Juggernaut Z recipes | waits | Their pull requests (1196, 1198, one not opened) and an idle GPU | Model checks of 22 December; [research](research/repo_audit.md) |
| DISTILLED-SDXL | Fast SDXL files without metadata are listed and get a recipe or a warning; low-step recipes also reach the upscale and face passes; the old Dreamshaper preset is corrected or retired | waits | PR 1196 | Model checks of 22 December; [research](research/repo_audit.md) |
| RECIPE-REGISTRY-GAPS | The Klein base 9B GGUF files and Z-Image base models are recognised, and a recipe can carry the flow shift | ready |  | Model checks of 22 December; [research](research/repo_audit.md) |
| SDXL-BAKED-VAE-SCAN | A read-only list of SDXL checkpoints with a faulty built-in VAE; one such file gave white dots and washed-out colour and has a repaired copy | ready |  | Model checks of 22 December; [research](research/repo_audit.md) |
| BATCHCORE-ORIGINAL | Hide or delete the original of the repaired checkpoint | rob | The owner, after the first picture with the copy | Model checks of 22 December; [research](research/repo_audit.md) |
| FORGE-MODULES-IN-MANIFEST | The job manifest records which text encoder and VAE Forge used | ready |  | Model checks of 22 December; [research](research/repo_audit.md) |

## Phone, new on 22 December

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| PHONE-CHECKLIST-1 | One list for the owner, about 15 minutes on the phone: revoke the two phones unseen since November, press Queueing off and on once, try "pick the keepers", review a downloaded run with no signal, and the small looks collected in eight older rows | rob | The owner; the phone site was updated on 22 December | The eight rows are in Closed; [research](research/phone_redesign.md) |
| PHONE-RECENT-EARLY-CLOSE | A clip request stays listed in Create > Recent when the sheet is closed while it is still sending | ready |  | core/flow.js; [research](research/phone_redesign.md) |
| PHONE-AGAIN-TAKES-LEFT | A remade take stays paired with its original after a PC restart | ready |  | Left by PR 1102; [research](research/phone_redesign.md) |
| BACKEND-STATUS-PHONE | The phone shows the Forge and ComfyUI state the PC shows, and that a model list is a saved one | ready |  | PRs 1106, 1153; [research](research/phone_redesign.md) |
| PHONE-KEEPERS-PC | Four-up "pick the keepers" in the desktop review, if the owner keeps the phone version | waits | PHONE-CHECKLIST-1 | Left by PR 1155; [research](research/phone_redesign.md) |
| PHONE-END-PICTURE | The phone can end a new or continued clip on a chosen picture | ready |  | [deep dives](research/deep_dives_2026-12.md) |
| PHONE-REDO-ENGINE | A redo on the phone can change the engine and the finishing | ready |  | [deep dives](research/deep_dives_2026-12.md) |
| PHONE-STORYBOARD-RUN | Open, edit and run a storyboard from the phone | waits | PHONE-END-PICTURE | [deep dives](research/deep_dives_2026-12.md) |
| PHONE-FILM-JOIN | Join clips into a film from the phone | waits | PHONE-END-PICTURE, PHONE-REDO-ENGINE | [deep dives](research/deep_dives_2026-12.md) |
| PHONE-PACK-STAGES | The run sheet names every stage that will run, including those that come from the PC | ready |  | [deep dives](research/deep_dives_2026-12.md) |
| PHONE-LORA-PICKER | Choose a LoRA and its weight for pictures from a list instead of typing the tag | ready |  | [deep dives](research/deep_dives_2026-12.md) |
| PHONE-LEARNING-MODEL | A Learning test from the phone can compare models or VAEs | ready |  | [deep dives](research/deep_dives_2026-12.md) |
| PHONE-IDLE-BATCH-OK | Approve or cancel an idle batch from the phone; left out on purpose so far | rob | The owner's choice | [deep dives](research/deep_dives_2026-12.md) |
| PHONE-FLAG-NAMES | The contract generator writes the feature flag names for the PC | ready |  | [deep dives](research/deep_dives_2026-12.md) |
| PHONE-GRID-FULL-PICTURES | Large probe sittings and a ranking item's source picture load small copies | ready |  | Left by PR 1189; [research](research/phone_redesign.md) |
| PHONE-IDLE-EXPIRY | A phone that was not used for a set number of days must be paired again; 60 proposed | rob | The owner's choice | [deep dives](research/deep_dives_2026-12.md) |
| PHONE-VOLUME-BRAKE | An unusual number of requests from one phone waits for a yes at the PC | rob | The owner's limits | [deep dives](research/deep_dives_2026-12.md) |
| PHONE-PAIRING-TIGHTEN | Stricter pairing checks on the PC side | ready |  | [deep dives](research/deep_dives_2026-12.md) |
| GATEWAY-PHONE-SHARE | Each phone gets its own share of the gateway's limits | ready |  | [deep dives](research/deep_dives_2026-12.md) |
| GATEWAY-DEPLOY-TRUST | Whether remote deploy stays on by default | rob | The owner's choice | [deep dives](research/deep_dives_2026-12.md) |
| GATEWAY-UNIT-HARDEN | The service restrictions that work in the unprivileged container | ready |  | [deep dives](research/deep_dives_2026-12.md) |
| SEC-PC-LOOPBACK-DIVE | A read-only security review of the PC's local listeners and of how prompts enter a ComfyUI workflow | ready |  | [deep dives](research/deep_dives_2026-12.md) |

## Hosted checks and tests, from the 22 December study

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| CI-SELECTOR-RULES | Fewer full runs on pull requests: selector rules for the phone contract schemas, comfy_nodes, tools/matrix/spec, .claude/hooks and the two limit_records.json files. After about 20 partial runs, compare red main runs with their pull requests and add any missed test to tools/ci/always_run.json. Also check that list by what the tests cover, not by name, and select the tool tests that compile a job when the compiler changes (missed once, PR 1188) | ready |  | Left by PR 1169; [research](research/repo_audit.md) |
| CENSUS-TIMINGS-PRUNE | Remove the deleted test file tests/gui_v2/test_ltx25_attestation_ui.py from census_timings.json (`census_shards.py prune-timings`) | ready |  | Seen in PR 1177; [research](research/repo_audit.md) |
| CI-XDIST-MAIN | Tests in parallel processes on the main full run only, 20 runs compared for new flakes, then fewer shards. Narrows CI-CENSUS-XDIST | waits | The CI-CENSUS-XDIST answer | [research](research/repo_audit.md) |
| CI-PLAN-PRO | GitHub Pro would run 40 jobs at once instead of 20 | held | The owner said not yet, 22 December | [research](research/repo_audit.md) |
| CI-FAULT-TRIAL | A monthly trial that breaks code on purpose and reports which faults the tests miss | ready |  | [research](research/repo_audit.md) |
| PHONE-E2E-STEADY | The screen-look and installable phone tests, which fail without a real fault, run nightly and on phone changes only, until fixed | ready |  | tests/phone_e2e; [research](research/repo_audit.md) |
| PHONE-E2E-PARALLEL | Phone tests in two processes (16 instead of 23 to 27 minutes); three tests then stop on a half-drawn page: find out whether the test or the app is wrong | waits | PHONE-E2E-STEADY | Tried in PR 1131; [research](research/repo_audit.md) |
| TEST-RULES | A rule and a warning-only check for new tests: no test without a real assertion, none that only pins a constant or label | ready |  | AGENTS.md; [research](research/repo_audit.md) |
| TEST-TOOLS-NIGHTLY | Tests of one-off experiment and report tools run nightly and when their tool changes | waits | PR 1193 | [research](research/repo_audit.md) |
| TEST-SLOW-A | Speed up the slowest tests/tools files that PR 1131 left | ready |  | [research](research/repo_audit.md) |
| TEST-SLOW-B | Speed up the slowest app, queue, pipeline and window test files | ready |  | [research](research/repo_audit.md) |
| TEST-PRUNE-1 | Tests without a real assertion and exact repeats: add the assertion or delete, each with proof; never on the always-run list | waits | TEST-RULES | [research](research/repo_audit.md) |
| TEST-PRUNE-2 | Mostly-mock files and constant-pin tests: keep the cases that run product logic | waits | TEST-PRUNE-1 | [research](research/repo_audit.md) |
| TEST-GAPS-DATA | Tests for three quiet faults the study found uncovered: interrupted-job recovery, history to job conversion, and the gateway's rating submit result | ready |  | [research](research/repo_audit.md) |
| SKIP-REASON-PER-GROUP | Each group in tools/ci/skip_baseline.json carries its own reason, so two pull requests no longer clash | ready |  | Started in PR 1135; [research](research/repo_audit.md) |
| FLAKE-WATCH | Four tests that failed once: process-tree kill, Klein temp folder, journey clean-up, preview cache | waits | A second sighting | The four rows are in Closed; [research](research/repo_audit.md) |
| CI-FAIL-CAUSES | Recent failed runs on main sorted into real break, flaky test or runner fault | ready |  | [deep dives](research/deep_dives_2026-12.md) |
| SCORECARD-MONTHLY | The audit figures are measured again on 29 December, then monthly | waits | 29 December | [deep dives](research/deep_dives_2026-12.md) |
| USAGE-LEDGER-COVERAGE | The token ledger covers most merged pull requests, from records instead of pull request text | ready |  | [deep dives](research/deep_dives_2026-12.md) |
| SCAFFOLD-RATCHET | A size limit for tools and their tests; the complexity and exception checks record their scores; finished work packages are marked closed | waits | MATRIX-M9 | [deep dives](research/deep_dives_2026-12.md) |
| BRANCH-AUTO-DELETE | GitHub deletes merged branches by itself, and the old ones once | rob | The owner's yes | [deep dives](research/deep_dives_2026-12.md) |
| CI-PHONE-E2E-TIME | The phone browser tests run in parts, well under the 30 minute limit. After the first run: even out the parts, and mention them in the testing page | waits | PR 1194 | Run times of 22 December; [research](research/repo_audit.md) |
| PHONE-E2E-OFFLINE-FLAKE | The offline run test stops timing out while it waits for the download, or the real fault is fixed | ready |  | Nightly run on 7c286fc0d; [research](research/repo_audit.md) |
| CI-NIGHTLY-ALERT | A red nightly run is noticed the next morning, because tool tests no longer run on every push to main; decide whether the local gate and the Windows and FFmpeg lanes skip them too | waits | TEST-TOOLS-NIGHTLY | Left by PR 1193; [research](research/repo_audit.md) |

## Gap experiments, from the 22 December list

Nineteen questions, checked one by one and planned in [the experiment plan](research/gap_experiments.md). GPU runs go through the GPU line, one after another.

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| QWEN20-STEPS-CHOICE | Qwen-Image 20B: a plain choice of 20 steps (default) or 40 steps (better in 4 of 4 blind pairs, about 1.8 times as long) on PC and phone | ready |  | Owner 23 December, after EXP-QWEN20-STEPS; [gap experiments](research/gap_experiments.md) |
| EXP-WAN-SETTINGS | Wan A14B settings. Rated 23 December: the 4-step default beat three-pass in 3 of 3 (three-pass moves more but ghosts or phases in 2 of 3); SVI at CFG 1.0 against 1.5 gave one each and a tie, with ghosting in both (WAN-GHOST-CAUSE). Left: the RIFE against native sitting (built, not registered) and helper LoRA strength 0.90 against 0.40, which was not run because no suitable helper LoRA was available | waits | The RIFE sitting in To Rate; a suitable helper for the last arm | Experiments 5, 7, 8; qual/reports/gpu-line-10/report.md; [research](research/gap_experiments.md) |
| EXP-COMFY-PARITY | ComfyUI against Forge, the rest: SDXL with a mapped sampler. Klein with Beta against Flux2Scheduler ran on 22 December: no difference in time; the sitting gpu-line-9-klein-sched-1222 waits for its rating | ready | The GPU line | Experiment 6; [research](research/gap_experiments.md) |
| PRESET-UPSCALER-NAME | A missing upscaler is named before queueing. PR 1175 gave the nine presets an installed one | ready |  | `presets/`; experiment 2; [research](research/gap_experiments.md) |
| ANIMATE2-FRAMES-OUT | An Animate-2 workflow version that saves frames, so SeedVR2, RelayVSR, FILM and Deflicker can follow it; until then the test list shows them as not possible | ready |  | `src/video/workflow_catalog_wan_animate2.py`, `comfy_finishing_stage.py`; experiment 17; [research](research/gap_experiments.md) |
| LORA-PICKER-RANGE | The PC LoRA picker reaches the full weight range the rules allow for the chosen family (up to 2, and down to -2 on SDXL), the same as the phone | ready |  | `src/gui/widgets/lora_picker_panel.py`; experiment 18; [research](research/gap_experiments.md) |
| LTX25-TURBO-VERSION | A fast LTX-2.5 workflow version with the turbo distill LoRA | waits | LTX25-TURBO-DISTILL winning its trial | Experiment 19; [research](research/gap_experiments.md) |
| FINISH-PICK | Which finishing passes stay on the forms: RelayVSR took 21 s and SeedVR2 143 s with no visible difference | waits | FINISH-HARD-SOURCES, then Rob: keep or remove SeedVR2; the tie was on one clean clip seen at 1280 px | Experiment 7; [research](research/gap_experiments.md) |

## Left over from the 22 December packages

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| ASSET-REGISTRY-LOCK-LEFT | A registry file that cannot be read for a moment no longer fails a job; a hard kill leaves no temporary file behind | ready |  | Left by PR 1159; [research](research/repo_audit.md) |
| ASSET-REGISTRY-STALE | The PC's asset registry is re-read when files are added or the row format changes (files of 5 December have no row) | ready |  | Found 22 December; [research](research/repo_audit.md) |
| KLEIN-NAG-DEFAULT | Klein negative prompts on ComfyUI become the normal choice, with the field open on phone and PC. Rated 22 December: the unwanted thing showed in 7 of 8 pictures without it and in 0 of 8 with it; 1.2 s slower | rob | The owner's yes to change the default | Left by PR 1160; [research](research/repo_audit.md) |
| IDEOGRAM46-LORA-SLOT | A LoRA slot for Ideogram 4.6 | ready |  | The loading check passed on 22 December; [plan](research/video_64gb.md) |
| PMF-2B-LEFT | The PC hides the global negative prompt and the img2img card for models that do not use them | ready |  | Left by PR 1162; [research](research/repo_audit.md) |
| TEST-FLAKES-1222 | Two tests that fail now and then without a fault: the Klein exact-bytes test and the phone clip review filter | ready |  | tests/image_backends, tests/phone_e2e; [research](research/repo_audit.md) |
| START-ROUTE-LOG | The app's log proves how it was started, also after an update | ready |  | src/utils/start_outside_job.py; [research](research/repo_audit.md) |

## Forge only, last

ComfyUI is to become the main picture engine, so work that helps only Forge starts after everything above (owner, 22 December).

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| EXP-SDXL-SETTINGS | SDXL settings proven by blind pairs: sampler, scheduler and steps (then Pony and Illustrious), upscale on and off, hires fix at denoise 0.3 against 0.5, VAE choice, 5 to 8 LoRAs with negative weights, the character LoRA in the face pass | ready | The GPU line | Experiments 1, 2, 3, 4, 12, 15; [research](research/gap_experiments.md) |
| EXP-ZIMAGE-RAM | Z-Image: free RAM with two LoRAs and over a long batch, the true 2048 upscale on FP8 and bf16. The face pass now gets shift 9.0 (checked 22 December) | ready | The GPU line | Experiments 9, 10, 14; [research](research/gap_experiments.md) |
| CNET-HELD-FORGE-WAIT | Fix or remove the test mode that waits for Forge to stop | ready |  | PR 1120; [research](research/repo_audit.md) |
| FORGE-EXTRAS-FAMILIES | FLUX.1, Klein, Qwen-Image and Ideogram pictures can use Forge's extras upscale | rob | The owner picks the families | New profile versions; experiment 16; [research](research/gap_experiments.md) |
| FORGE-COMPANION-WARN | The app warns when the installed Forge face-repair add-on is older than the one it ships. An old copy made it ignore the Z-Image shift setting from 4 to 22 December | ready |  | src/pipeline/adetailer_localized.py; [research](research/repo_audit.md) |

## Closed

| Id | How it closed |
|---|---|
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

# StableNew roadmap: work proposed and not yet built

Every piece of proposed work that is still open has one row here, so a compaction, a hand-over or an archived chat cannot
lose it. Session notes and chat summaries are not the plan; this file on `main` is. `STATUS.md` says what exists and holds
the standing decisions; open pull requests and the session list say what is being worked on now.

Reconciled with main at: 910be1f6e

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
[job database trim](research/job_database_trim.md).

## Do first

Rob's order of 17 December 2026, after the review of 10 to 17 December. The orchestrator starts the first `ready` row in this
file's order, so this section comes before all the others and its rows are in priority order. A row leaves this section only
by closing. After it, the sections below keep their own order: video, 64 GB plan, audit, phone, checks.

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| COMFY-0482-HOME | Move fully to ComfyUI 0.48.2 (Rob, 17 December: "transition fully to the new comfyui version, and retire/delete old or duplicate things"): move the live install out of `qual/video-01/kept` to `ManagedComfy\v0.48.2-py313`, repoint `comfy_command` / `comfy_workdir`, make `config/managed_comfy_runtime.json` and its constraints file 0.48.2, run the hold-frames and runtime verifier check on it (VIDEO-04-PC-CHECK passed on 0.38.0 only), then remove the 0.37.0 and 0.38.0 installs. A venv does not survive a folder move: rebuild it or keep the path | waits | PR 1012 (prep: contract is 0.48.2; full-suite shard 4 failed, merges with the move); the closed-app GPU window (Rob "Yes, both", 19 Dec). 19 Dec: move deferred because 0.48.2 failed readiness 3x in compose-scene; that fix merged (PR 1020, 1023), so it can go next | [research](research/video_pathway.md) |
| D-DRIVE-SPACE | Free space on D: (115 GB free of 1.9 TB on 17 December, against about 112 GB of planned downloads for VIDEO-03B, VIDEO-11 and V64-CHAR-LORA): delete retired-engine models, duplicates and finished experiment output from a measured list, and set a floor below which no download starts. Done in part on 17 December (D: 115 to 211 GB free); left: `wan_move_pilot` (16 GB of models the movement pilots use, 4.8 GB run folder) and groups B and C in `~/qual/d-drive-delete-list-2026-12-17.md` | rob | Rob's yes to the rest of the delete list | [research](research/video_pathway.md) |
| REPO-PUBLIC | `destroyer42/StableNew2` is public with secret scanning, push protection and Dependabot off, and the 120 prompt-pack files removed in PR 824 are still in its history. Decide: make it private, or turn the three on and accept the history | rob | Rob's decision | [research](research/repo_audit.md) |
| WORKTREE-CLEANUP | Remove the worktrees and local branches of merged packages (120 worktrees, 548 local and 140 remote branches, 14 GB on 17 December); unmerged ones are listed, not deleted | rob | Rob answers To Rate worktree-cleanup-2026-12-18 (121 worktrees 22.2 GB, 418 local and 126 remote branches); someone then applies it | [research](research/repo_audit.md) |
| PHONE-STALE-PAIRINGS | Two paired phones unseen since 26 and 27 November are still paired; revoke them, and show "last seen" beside each pairing | rob | Rob revokes | [research](research/phone_redesign.md) |

## Video pathway

Any change of a default is its own pull request and waits for Rob. Order and gates: [packages-video.md](packages-video.md).

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| VIDEO-03B | Rating of the 260412 720p motion experts | rob | Rob's yes to a download of about 30 GB | [prompt](packages-video.md) |
| VIDEO-05A | SVI 2.0 Pro node and a single-clip arm Method (clip brief 18 December): the EPFL Pro way, original image latent plus the previous final latent; reject a frozen subject or a pose reset. | waits | Rob reviews; must update CONT-5's test that expects exactly one owned node (PR 884) | [prompt](packages-video.md) |
| VIDEO-05B | SVI Pro identity screen (gate 2) Add hard cases (profile turn, brief occlusion, walking across the frame, return from a wide shot) and report them as a separate group; see VIDEO-05-GATE2-CEILING. Before the next SVI run write Rob's gate-2 ceiling rule (19 Dec "yes") into the screen: a challenger that ties gate-2 identity but has fewer bad joins passes | waits | VIDEO-05A; Rob's yes to the LoRA download | [prompt](packages-video.md) |
| VIDEO-05C | SVI Pro in Continue | waits | VIDEO-05B passing gate 2 and Rob's go-ahead; Rob reviews | [prompt](packages-video.md) |
| VIDEO-05D | SVI Pro in sequences and storyboards | waits | VIDEO-05C; Rob reviews | [prompt](packages-video.md) |
| VIDEO-06B | Long clip run, with the GPU check of RIFLEx (1.11.0) from PR 901. First a harness `tools/qualification/long_clip/` (the `wan_move` pattern, host-commit sampling, stop at 90%), which needs no GPU Rate run2 before any more long clips; the eval kit should also report wall minutes per kept second. | rob | Rob rates the run2 sitting (30 clips, riflex_k 6; run1 had VRAM 0 in its evidence, fix in PR 954) | [prompt](packages-video.md) |
| VIDEO-07B | MAGREF identity screen. Harness merged (PR 930) and the fp8 weights downloaded on Rob's yes of 17 December (`D:\StableNew-Assets\magref`, SHA-256 matches). The sitting `start-compare-07b` (4 items) is in To Rate; that day's comparison arm had a driver video and MAGREF none, so read the verdict with that in mind Treat as exploratory only: compare prompt-only against prompt-only before any identity conclusion. | rob | Rob's rating; a like-for-like rerun needs his yes for the GPU | [prompt](packages-video.md) |
| VIDEO-08 | Distill A/B in the character LoRA pilot | waits | V64-CHAR-LORA: the TRAIN-0 gate and a first trained LoRA | [prompt](packages-video.md) |
| VIDEO-09B | Face detailer run (gate 3); needs detector `mediapipe_face_fp32.safetensors` (5.4 MB, Comfy-Org/mediapipe) in the 0.48.2 `detection` folder | rob | Rob rates the To Rate sitting face-detail-09b (4 clips, 101-frame excerpts, run 18 December) | [prompt](packages-video.md) |
| VIDEO-09C | Face-detail pass as a job option on phone and PC together; colour-match the pasted square if seams show | waits | VIDEO-09B passes | [research](research/video_pathway.md) |
| VIDEO-10B | Time-to-Move run | waits | VIDEO-10A | [prompt](packages-video.md) |
| VIDEO-11 | CAM-343 with Fun Camera, plus a Uni3C arm | rob | Rob's yes to a download of about 32 GB | [prompt](packages-video.md) |
| VIDEO-13B | Finishing run. The RelayVSR DiT and decoder, FILM and RAFT files were downloaded and SHA-256 checked on 15 December (Rob's yes). VIDEO-02 ran each pass once on one 81-frame 624x624 clip (RelayVSR 2x: 26.1 s, 6.5 GB peak VRAM); no output has been looked at or rated. The 1080p fit test is still to do Order: smoothing off versus on first, then upscale on the winner. | ready | An idle-GPU slot on the PC | [prompt](packages-video.md) |
| VIDEO-14 | StoryMem for story continuity | held | VIDEO-05B failing gate 2; non-commercial licence, no prompt written | [research](research/video_pathway.md) |
| MOVE-81 | Wan-Move refuses more than 81 frames (as built in PR 896, the model is published for 5 s): keep, or warn like the other video limits | rob | Rob's answer | [research](research/video_pathway.md) |
| MOVE-EDITORS | The path editors MOVE-C to MOVE-F, PC and phone together; plan for Wan-Move's peak VRAM (11,883 MiB in MOVE-B, over the 11,776 limit) and for same-seed repeats that do not reproduce | held | A good pilot: MOVE-B failed, MOVE-B2 is next | [research](research/video_pathway.md) |
| MOVE-B2 | Pilot-2 run done 17 December: 38 clips on pilot 1's models from Rob's 11 setups (root `D:\StableNew-Assets\wan_move_pilot2b`), no neutral-prompt grid. The blind sitting `wan-move-pilot-2` (35 items) is in To Rate. The run went over its own memory limit (11,931 MiB against 11,776) and its repeats differ | rob | Rob's rating | [research](research/video_pathway.md) |
| MAGREF-CANVAS | Wire `magref_reference_canvas` into job preparation (no screen uses it yet), look for a Comfy-native MAGREF path that reads the mask (the stock nodes ignore it), tune the sampler values (left by PR 904) | waits | VIDEO-07B | [research](research/video_pathway.md) |
| VIDEO-15-FOLLOWUP | Optional retry of the torch.compile A/B with `torch._dynamo.config.cache_size_limit` raised, or the low-noise expert compiled alone | held | Only if Rob wants it; VIDEO-15 was "not worth a version" | [research](research/video_pathway.md) |
| COMFY-0482-APPROVE | The 0.48.2 default copies are still flagged experimental (`video_experimental_workflow`), so every job on the defaults warns and an idle batch is held as "needs OK". Validation passed 17 December (3 clips, no warnings). Clear the flag once Rob says the clips look right Rob 19 Dec: the clips "did fine", the clip they followed was wonky, so all three workflows passed (the 17 Dec ratings A14B 1.3.0 yes, 5B 1.7.0 and Animate-2 1.6.0 "partly" were about that driver). PR 1015 clears the flag on A14B 1.3.0, 5B 1.7.0 and Animate drive 1.6.0; its CI fails because follow/long jobs add an experimental continuation segment (fix in progress, hand-over qual/tmp/comfy-0482-approve-fix/handover.md). Left after it: Animate drive 1.7.0 and prompt 1.4.0 stay experimental; the drive engine's display name still says "(Experimental)" | waits | PR 1015 merge | [research](research/video_pathway.md) |
| RECIPE-FINISHING-KEYS | Should recipes store `smooth_method`, `smooth_factor`, `upscale` and `deflicker`? Today they are in `_NOT_SAVED` (`recipe_forms.py`); storing them needs apply code and host writes (from PR 951) | rob | Rob decides | [research](research/video_pathway.md) |
| JOIN-PICKER | Source for this and the next five rows: Codex clip brief of 18 December, `qual/research/clip-experiments-brief-1218.md` (not in the repo, as a new doc would need a CODEX_MAP link). Pick the handoff frame by body pose and motion (DWPose keypoints against the driver's opening frames, camera motion first); show 2 or 3 candidate frames and keep manual choice; extends `src/video/handoff_frame.py` | waits | Design first | [research](research/video_pathway.md) |
| WHOLE-DRIVER-SPLIT | Score candidate boundaries on CPU and allow uneven splits (for example 81+93+85 for 257 frames) in `src/video/whole_driver_plan.py` | waits | JOIN-PICKER's scorer | [research](research/video_pathway.md) |
| PROMPT-RELAY-TRIAL | Timed action prompts inside one shot (kijai ComfyUI-PromptRelay, work in progress): trial 81 frames with 6/9/6 positions against one prompt, then 161 frames; or our own node Rob 19 Dec: "yes" to the download and licence review first, trial 81 frames (6/9/6) then 161; his note: "But keep writing our own node on the table." (our own node stays a candidate, see PROMPT-RELAY-OWN-NODE) | ready | Licence review of the kijai ComfyUI-PromptRelay download, then a GPU slot | [research](research/video_pathway.md) |
| JOIN-REPAIR-TRIAL | Replace a bad join with an A14B start-and-end clip of 17 frames (15 interior) against a hard cut and a dissolve; LTX first-and-last-frame of 25 frames for 24 fps cuts (SFW only) | waits | An idle-GPU slot on the PC | [research](research/video_pathway.md) |
| MOTION-AB-TRIALS | Animate-2 Motion Prompt empty against filled (everything else the same); A14B four-step against three-pass 1.6.0/1.13.0 at 81 frames with the same attention | waits | An idle-GPU slot on the PC | [research](research/video_pathway.md) |
| CHAR-VIEWS | A continuity pack of approved front, three-quarter, profile and full-body stills used as explicit start images; links alone give the sampler nothing. Design first | ready | No prompt written | [research](research/video_pathway.md) |
| VIDEO-ADAPT-110 | Unified video job, next step; Rob 19 Dec: route phone Continue, Storyboard takes and sequences and standalone clips through the one unified video job ("you wouldn't have multiple paths that are doing essentially the same thing") | ready |  | [plan](../work_packages/VIDEO-ADAPT_unified_video.md). From PR 997: freeze the prepared-image sha256 into video_execution at admission; decide where finishing policy (mp4, CRF 16, BT.709) lives; make PR 991's `_reviewed_spec`/`_fixed_settings` public; PR 1006 open (freeze the 5B video request at admission) |
| VIDEO-ADAPT-120 | Unified video job, step 120 | waits | VIDEO-ADAPT-110 | [plan](../work_packages/VIDEO-ADAPT_unified_video.md); PR 1010 open (validate the Windows 5B graph translation before dispatch) |
| VIDEO-ADAPT-130 | Unified video job, step 130 | waits | VIDEO-ADAPT-120 | [plan](../work_packages/VIDEO-ADAPT_unified_video.md) |
| VIDEO-ADAPT-140 | Unified video job, step 140 | waits | VIDEO-ADAPT-130 | [plan](../work_packages/VIDEO-ADAPT_unified_video.md) |
| VIDEO-ADAPT-150 | Point the unified video job at any ComfyUI (Rob 19 Dec: "Approve package 150 ... ComfyUI local desktop, ComfyUI on Mac, or cloud, or any other ComfyUI instance") | waits | VIDEO-ADAPT-140 | [plan](../work_packages/VIDEO-ADAPT_unified_video.md); reword its 150 section and lines 5, 9, 11 (still say Mac only); PR 1028 open (VIDEO-ADAPT-150A: durable serial Mac pilot recovery foundation) |
| VIDEO-SEQ-WARM-CHECK | First Continue submitted after the 19 Dec deploy smooths only new frames (no "Continue smooths the whole cut" line, RIFE input ~81 + context) | waits | a new phone Continue | Smoothing scope is fixed at submission, so the 40 jobs queued before the deploy smooth the whole cut. Also check a trim or loop finishing pass cannot misalign the root-clip lead-in (count is not re-checked); [research](research/video_pathway.md) |
| VIDEO-13-RECIPE-FACTOR | A recipe without `smooth_factor` resets the Finish panel's factor instead of leaving it stale | ready |  | Same bug as smooth_method, fixed in PR 999; [research](research/video_pathway.md) |
| VIDEO-13-KNOBS-TRIAL | GPU trial of non-default detail and deflicker values, to see their effect | waits | idle GPU | From PR 988; saving them in recipes folds into RECIPE-FINISHING-KEYS; [research](research/video_pathway.md) |
| COMPOSE-SCENE-RUN | Arm (a) of the two-step trial: person into background picture, then Animate-2 with the motion video (Rob 19 Dec: "Yes, queue it") | waits | app idle and closed | Design `qual/research/compose-scene-design.md`, runner `qual/compose-scene --run`, ~2.7-3.8 h GPU; keep worktree compose-scene. Port-8191 fallback (app open) not built; runner could use QUEUE-API; [research](research/video_pathway.md) |
| COMPOSE-SCENE-B | Design arm (b) Wan VACE and an Animate-2 replacement-mode control | waits | COMPOSE-SCENE-RUN rating | compose-scene-design.md; [research](research/video_pathway.md) |
| REF-PACK-PILOT | 12-still pose-controlled reference pack pilot (reference picked 19 Dec: grey hair, blue eyes), stills to To Rate | waits | app idle and closed | `qual/ref-pack/run_ref_pack.py --run`, ~15 min GPU; design `qual/research/ref-pack-design.md`; [research](research/video_pathway.md) |
| REF-PACK-SCREEN | Reference pack validation: per-region similarity (face >90%, body >80%, hands >70%) and the face-screen step; Rob's clothing mix | waits | REF-PACK-PILOT | Rob 19 Dec; mix in ref-pack-design.md. Nude stills only for AI-generated characters; [research](research/video_pathway.md) |
| REFPACK-UI | PC and phone controls for pose and identity units (PC ControlNet editor has only openpose/canny/depth; IP-Adapter FaceID/InstantID only via pack JSON; phone has none; OpenPose library has 6 pictures) Built so far: PC identity unit PR 1019, PC pose set PR 1021, phone halves PR 1026 (open); the rest is the REFPACK-* rows below | waits | REF-PACK-PILOT | Packages proposed in ref-pack-design.md; PC and phone together; [research](research/video_pathway.md) |
| COMFY-INPUT-RETENTION | Delete staged ComfyUI input copies older than 7 days: the live ComfyRuntime/input held 3,025 staged files (3.3 GB, mostly `*_cover_resize_center_crop.png`) and ComfyUI 0.48.2 stats every one for each /object_info (2.1 s against 0.12 s empty). PR 1025 open. Deleting anything on the live PC is Rob's say; also check the output folder size | waits | PR 1025 merge; Rob's say before the first real deletion | From COMFY-0482-READY (PR 1023); [research](research/video_pathway.md) |
| CI-SHARD1-ENSURE-RUNNING-LEAK | In CI shard 1 (Linux/Xvfb) an earlier test leaks a thread that calls ComfyProcessManager.ensure_running, so `test_pr_vid_ux_340_comfy_setup.py::test_diagnosing_the_setup_never_starts_stops_queues_or_installs` sees ['run','run'] (PR 1025; passes on Windows). Find and stop the leak | ready |  | Seen on PR 1025; [research](research/repo_audit.md) |
| COMFY-0482-HOME-CLEANUP | After the move: update the "pinned v0.38.0 runtime" messages in src/image_backends/comfy_image_readiness.py (~300, 350), seedvr2_upscale.py and the workflow_catalog.py comments; then Rob decides on deleting ManagedComfy v0.37.0 and v0.38.0, qual/video-01/kept and the 0.38.0 constraints file | waits | COMFY-0482-HOME; deleting is Rob's | PR 1012 session; [research](research/video_pathway.md) |
| COMFY-WARM-LIES-FOLLOWUP | Read why ComfyUI restarts while the warm claim says warm (18 Dec 04:54-08:03, ~215 full server starts, ~80 jobs x +85 s; the tracked pid is the venv launcher). After PR 1020 is deployed read the new "ComfyUI process exited", "serving process replaced" and "Warm hold ... is cold" lines in logs/stablenew.log.jsonl after the next long clip run; fix the cause if it is our code. Also wire the same serving-identity check into comfy_image_backend.py's claim/hold; check RAM headroom (23.5 GB free against the 20 GB floor on 18 Dec) and whether the readiness wait should extend while the owned tree is alive and loading (6 "did not become ready (process=alive, 180 s)" fails on 18 Dec) | waits | PR 1020 deploy and the next long clip run | From CLIP-ANALYSIS (qual/tmp/clip-analysis/report.md); [research](research/video_pathway.md) |
| STALL-BUNDLE-CHECK | After the PR 1018 deploy: clip jobs write no queue_runner_stall bundle during ComfyUI start-up and real stalls still do; a watchdog log line when ComfyUI restarts mid-run; the 'learned' phone section takes ~15 s per build (937 of 2,021 slow builds, CPU on the app) | waits | PR 1018 deploy | [research](research/video_pathway.md) |
| VIDEO-GAPS-CHECK | Confirm PR 1013 also trims the ~9 s gap fresh (non-Continue) clips have after RIFE | waits | PR 1013 deployed and a fresh clip | [research](research/video_pathway.md) |
| RIFE-OVERLAP | Run RIFE/encode while ComfyUI samples the next job (8-18 s per clip); needs a GPU A/B of at least 8 jobs per arm (spread ~14 s), design per the GPU A/B rules | waits | An idle-GPU slot; after VIDEO-GAPS-CHECK | From CLIP-ANALYSIS; [research](research/video_pathway.md) |
| VIDEO-10A-PHONE-REST | Finish the drag-video forms after PR 1022 (phone and PC forms merged): phone engine key per version or a version choice (the phone engine list is keyed by workflow id, so 1.12.0 cannot be offered next to A14B); PC picker from the library; align the PC labels in workflow_catalog_wan_a14b_ttm.py ('Drag video') with the phone's 'Drag clip'; clip_batch.py:279 and clips.py:415 show the default engine label for a 1.12.0 clip; path and mask drawing UI for the drag-video maker; generic 'driving video changed' wording; long-path flake `test_output_names_name_info`; check phone e2e in CI; a REVIEW_GATEWAY 'Clip forms' section once it is condensed | ready |  | Branch claude/video-10a-phone bee5a797a, hand-over qual/tmp/video-10a-phone/handover.md; phone and PC in sync; [research](research/video_pathway.md) |
| PHONE-UPLOAD-DESIGN | Phone-to-PC file upload channel (today motion_store is PC-to-phone only, 1 MiB cap): a gateway route with phone-session auth, size and total caps, a content check, PC pull; lets the phone send its own drag videos, masks and start pictures. Design package first, with a security review | ready | A design slot | From VIDEO-10A-PHONE; [research](research/phone_redesign.md) |
| LTX-AUDIO-KEEP | LTX audio only exists in ltx25_distilled_i2v_audio_v1 (experimental, licence check, "Show experimental"); the default picker uses the silent ltx25_distilled_i2v_v1, and any finishing step drops audio (clip_finishing.py:276-278 `-an`, comfy_finishing_stage.py:245 re-encodes without audio). Fix: mux the native SaveVideo audio back after finishing (`-map 0:a? -c:a aac`), audio option on phone and PC; then a GPU check with ffprobe and volumedetect | rob | Rob's yes to the licence and the trial | Lookup 19 Dec; [research](research/video_pathway.md) |
| VIDEO-PROMPT-FIXES | Clip prompt fixes from RECIPE-PROMPT-ANALYSIS (qual/tmp/recipe-prompt-analysis/report.md), PR 1027 open (clip prompts, join, motion limit, doubled SDXL negative): the negative box has no effect on A14B 4-step, LTX 2.5 and Animate-2 (CFG 1), so show that or hide it (VIDEO-NEG-CFG1-NOTICE); Make Video with no recipe prompt sends the picture's SDXL prompt (<lora:>, weights, embedding names) to Wan (clips.py `_image_prompt`), so strip it (VIDEO-SCENE-FROM-PICTURE-STRIP); motion cut silently at 300 chars, 171 of the last 600 jobs cut mid-word (VIDEO-MOTION-300-CUT), and compose_prompt ", " after a full stop; camera preset accepted but no graph uses it (VIDEO-CAMERA-PRESET-DEAD); global negative added twice, pack positive joined with spaces, optimizer ignores semicolons, empty pack slots shift the saved row index (SDXL-GLOBAL-NEG-DUP) | waits | PR 1027 merge; then check each item above is covered | RECIPE-PROMPT-ANALYSIS; [research](research/video_pathway.md) |
| VIDEO-PROMPT-FIXES-LEFT | Left by PR 1027: PC Make Video has no prompt-inheritance path (only the phone `_image_prompt` strips SDXL syntax), so check whether the PC needs one; phone Again and Continue sheets show no 'No effect on this engine' note because no engine is chosen there; per-picture `item_motion[].motion` is still capped at 300 by the gateway schema (a contract change); legacy `UnifiedPromptResolver` still joins SDXL pieces with spaces and does not dedupe the negative; `MAX_MOTION_IDEA_CHARS` stays 300 | waits | PR 1027 merge | [research](research/video_pathway.md) |
| VIDEO-NAG-EVAL | If negatives are needed on the 4-step A14B (for example to keep men out of two-woman clips), evaluate a CFG-1 negative method such as NAG against TI2V and SVI; design per the GPU A/B rules | rob | Rob's decision that negatives are needed; then an idle-GPU slot | Owner decision; [research](research/video_pathway.md) |
| PROMPT-RELAY-OWN-NODE | Keep writing our own timed-prompt node on the table (Rob 19 Dec) beside the kijai PromptRelay trial | waits | PROMPT-RELAY-TRIAL result | [research](research/video_pathway.md) |
| RECIPE-PROMPT-REWRITES-LEFT | Left of RECIPE-PROMPT-REWRITES (clip recipes and SDXL texts are done): the Heroe13 preset 'neg: ' text (repo presets/, needs a PR); Blowjob final split into two; the two empty recipes (Head, Striptease continue) and the duplicate 'Head' name; 'naked' in the global positive is kept (Rob's call). The recipe data is Rob's | rob | Rob's go on each | Backups qual/tmp/recipe-edit/ (before.json, after.json, backup-sdxl-20261219); [research](research/video_pathway.md) |

## 64 GB plan and GPU runs

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| LIMITS-DIRECT-TRIALS | The GPU trials PIN-A14B, KEEPWARM-TI2V and LTX-CW: `python -m tools.qualification.limits_item5 --run-direct --plan-digest D --bindings FILE --attest-ltx-licence` (code in PR 912). VIDEO-02 already measured pinned memory on 0.48.2 (A14B cold run at 90.6% commit, stopped), so it stays off; say whether PIN-A14B still needs to run | rob | Rob's yes, and an idle GPU | [plan](research/video_64gb.md) |
| LTX-LICENCE | CANDIDATE, not legal advice, verify: LTX-2.5 is free under USD 10M revenue; its use policy bars sexually explicit content with no private-use exception; derivatives carry the same licence. The LTX-CW trial of LIMITS-DIRECT-TRIALS needs only Rob's confirmation that its still and prompt are not explicit (then `--attest-ltx-licence`) | held | Rob's confirmation | [plan](research/video_64gb.md) |
| LIMITS-REPORT | After the trials and the inbox arms: run `--report` and decide the proposed limit changes (pinned memory, TI2V keep-warm 120, V34 LTX floor) | waits | LIMITS-DIRECT-TRIALS and the inbox arms | [plan](research/video_64gb.md) |
| V64-IMAGE-LIMITS | Figures for the I8 and Q8 image limits | rob | Rob saving Custom recipes for ideogram4, qwen20, qwen21 and qwen21_turbo | [plan](research/video_64gb.md) |
| V64-CHAR-LORA | Character LoRA pilot (about 50 GB of downloads, 5 to 8 GPU hours) Retry note (19 December): 384x512x9 with block swap 25 and cpu-offload checkpointing trains (11.7 s/step, commit 99.7%); try 384x512x17 or 448x576x9 at swap 25 to 30 before a full run (`qual/v64-char-lora/retry-1219.md`). Rob 19 Dec: "Yes, both" -> train on the 28 clean clips only (dataset-a). The 20-step trial 384x512x17 passed with the app closed (20/20, ~17.0 s/step, `qual/v64-char-lora/train_test_1219b*`; script train_clips.ps1 plus `--gradient_checkpointing_cpu_offload`, swap 25). A full 720-step run is ~3.4 h GPU | waits | A quiet GPU window of ~3.4 h with the app closed | [plan](research/video_64gb.md) |
| V64-LORA-CLIPS | Train the character LoRA on about 40 short A14B clips of woman A, trigger `v64a`, with the "keep build" wording. Rob chose clips because I2V learns nothing from stills (musubi uses the still as both start picture and target). Same pilot as V64-CHAR-LORA, not a second one | rob | Rob decides on a local musubi patch and on the 10 face-screen-failed clips. The overnight clip LoRA trained nothing (musubi f8a1b037: block swap plus gradient checkpointing errors 'on cpu' at 384x512; 448x576 stalls at 99.5% commit); the GPU retry goes to the back of the queue (hand-over `qual/v64-char-lora/handover-clips-train.md`) | [plan](research/video_64gb.md) |
| V64-LORA-LIBRARY | Import your own LoRAs into the helper slots | rob | Rob's ratings of HELPER-SCREEN b and c | [plan](research/video_64gb.md) |
| V64-MOTION-V14 | A14B at 6 steps and one 161-frame clip, in one rating | waits | An idle-GPU slot on the PC | [plan](research/video_64gb.md) |
| GPU-ANIMATE-LONG | Animate-2 past 121 frames | waits | A package to build it; none is written | [record](../work_packages/ANIM-LONG_follow_whole_driver.md) |
| VIDEO-09B-LORA-ARM | The face detailer run's third arm: detailer on plus the character LoRA | waits | V64-CHAR-LORA trained | [research](research/video_64gb.md) |
| V64-LORA-VIDEO | Candidate, verify first: a Wan 2.2 character LoRA via musubi-tuner on the I2V low-noise expert, trained on 20 to 40 short clips (I2V cannot learn from stills); fp16 experts, about 50 GB | held | Verify; Rob | [research](research/video_64gb.md) |
| CLIP-SCORING | Candidate, verify first: backtest scorers on clips Rob rated; ArcFace face match (check the buffalo_l licence), DWPose pose checks on CPU | held | Verify | [research](research/video_pathway.md) |
| GPU-EXP-E4-ROWS | GPU experiment runner: `--refresh-summary` for stale summaries; E4 warm rows (5 per arm) all point at one clip (seed 381035); E3 has 2 cold rows with no saved clip | ready |  | Found 19 Dec while fixing GPU-EXP-RUNNER-E1R-COUNT; [research](research/video_64gb.md) |
| REFPACK-PILOT-2 | Rob dropped all 12 ref-pack stills (face lost). Causes: full-body framing gives a ~35x60 px head; ADetailer (denoise 0.4, no identity unit) repaints the face; FaceID Plus v2 sent without its LoRA; OpenPose 1.0 over the full schedule with all 18 face points at 60/90 degrees. Fix: head-and-shoulders or waist-up 1024x1024 for the angle set, FaceID LoRA at weight 0.9-1.0, ADetailer off or with a FaceID unit at denoise 0.25 or less, OpenPose strength 0.6 ending at 0.7 and drop the far-side face points, a face-size check before rating; make the app's ref-pack add the FaceID LoRA (grep finds none in src/) | waits | App idle and closed; supersedes REF-PACK-PILOT | Pilot result; [research](research/video_pathway.md) |
| REFPACK-FACE-SCREEN | ArcFace identity score in Review and To Rate, flag only: the measuring stick for every identity option (SVI Pro gate 2, ref-pack, compose-scene, LoRA); do it first. Check the buffalo_l licence | ready | A free slot | From CLIP-ANALYSIS; PC and phone together; [research](research/video_pathway.md) |
| REFPACK-PACK-TEMPLATE | A Reference pack template with captions from row data | waits | REFPACK-PILOT-2 validating the method | ref-pack-design.md section 4; PC and phone together; [research](research/video_pathway.md) |
| REFPACK-ANGLE-EDIT | A Qwen-Image-Edit turn-to-profile job | waits | REFPACK-PILOT-2 | ref-pack-design.md section 4; PC and phone together; [research](research/video_pathway.md) |
| REFPACK-EXPORT | Export kept pictures and captions as a LoRA dataset | waits | REFPACK-PILOT-2 | ref-pack-design.md section 4; PC and phone together; [research](research/video_pathway.md) |
| REFPACK-MOTION-LIB | A motion library for the character pack | waits | The skeleton-driver trial | ref-pack-design.md section 4; PC and phone together; [research](research/video_pathway.md) |
| REFPACK-NEW-CHARACTER | A "new character" start: text-to-image candidates, Rob picks the reference (Rob 19 Dec: experiment with several characters to train as character LoRAs without one-off setups) | waits | REFPACK-PILOT-2 | From CHARACTER-PACK in the ref-pack design; PC and phone together; [research](research/video_pathway.md) |
| REFPACK-PHONE-2 | Finish the phone halves of the identity unit and pose set: PR 1026 open (phone face reference unit and pose set; branch claude/refpack-phone, hand-over qual/tmp/refpack-phone/handover.md). Left over: tests/phone_e2e/test_pack_units.py and test_pose_set.py were not run locally (no Playwright), so the first run is CI; a Face unit picked from the OpenPose library (not identity_references) may fail the freeze at compile, on PC too, so decide whether to hide library pictures from the face picker; pose set is 6 poses x 15 head angles but the design doc says 13 (fix the doc; drawn skeletons keep all 18 points at yaw 90) | waits | PR 1026 merge | Rob: phone and PC in sync, never PC-only; [research](research/video_pathway.md) |
| FACE-QUALITY-2 | FACE-QUALITY step 2 and 3 (step 1 is PR 1014, the sclera-colour screen, backtest at 0.35: 5 of 39 eye/face Deletes, 0.8% of Keeps): AI review on face crops for artifacts and bad faces (GPU worker), show the flag on phone and PC, hook into screen_clips.py and REF-PACK-SCREEN; plus a Rob-labelled coloured-sclera set to measure recall | waits | Rob's labelled set (run packs with ADetailer off and delete eye/face pictures with the reason) | docs/work_packages/FACE-QUALITY_check.md; [research](research/video_pathway.md) |
| FACE-ADETAILER-AUTO | Rob 19 Dec: the auto face fix identifies bad faces, selects them for an ADetailer run, scores them again, perhaps tells minimal/moderate/severe re-work and sets the ADetailer settings per image. Steps: (1) Rob's labelled set; (2) FACE-QUALITY-2 scored against it; (3) an opt-in "ADetailer only when the face check flags" stage with a re-score, phone and PC, default unchanged; (4) a GPU sweep of ADetailer denoise and steps per severity, Rob rates in To Rate; (5) severity tiers set ADetailer settings per image | waits | FACE-QUALITY-2 | [research](research/video_pathway.md) |

## Repository audit

Rules, lanes and overlaps: [packages-audit.md](packages-audit.md).

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| AUDIT-15B | Pull requests run affected tests only | waits | AUDIT-15A, two weeks of its reports, then Rob's answers | [prompt](packages-audit.md) |
| AUDIT-16-ANSWERS | Close the LTX-2.5 evaluation? Retire gpu_batch_1208 on the STATUS.md record? | rob | LTX-2.5 stays open, still being evaluated (Rob, 14 December); gpu_batch_1208 not answered, so kept (left by AUDIT-16A) | [research](research/repo_audit.md) |
| AUDIT-16B | Retire one more test-harness family | rob | Rob releasing a family: Z-Image October, GUI port, or Animate-2 September | [prompt](packages-audit.md) |
| AUDIT-17 | Removal rule for phone feature flags | waits | PHONE-UX-29, and Rob's answer on flag age in days | [prompt](packages-audit.md) |
| AUDIT-18B | Status by area in small files | rob | Rob accepting or changing the design in the prompt | [prompt](packages-audit.md) |
| AUDIT-19B | Recipe skill for a phone control | waits | PHONE-UX-13 and 29 | [prompt](packages-audit.md) |
| AUDIT-22C | Accept a range of AI worker versions | rob | Rob's yes and the range | [prompt](packages-audit.md) |
| AUDIT-22D-PHONE | The shared next-test list on the phone (the PC half is PR 865) | rob | Rob's OK of the phone table | [research](research/repo_audit.md) |
| AUDIT-26 | Two shared state modules move to a leaf package | ready | Runs with no other package open; Rob reviews | [prompt](packages-audit.md) |
| AUDIT-28C | The remaining video tab test files; also decide whether the ceiling counts tests that reach other tabs (287 reaches left after PR 987) | ready |  | [prompt](packages-audit.md) |
| AUDIT-29A | The generation dispatcher out of the executor | ready | Not while AUDIT-26 is open; Rob reviews | [prompt](packages-audit.md) |
| AUDIT-29B | The txt2img, img2img, upscale and SVD stages in their own modules | waits | AUDIT-29A; Rob reviews | [prompt](packages-audit.md) |
| AUDIT-29C | ADetailer in its own module | waits | AUDIT-29B; Rob reviews | [prompt](packages-audit.md) |
| AUDIT-27 | One typed video intent for the PC tab, the phone and batches | held | Not picked on 13 December; AUDIT-28 helps it | [research](research/repo_audit.md) |
| AUDIT-30 | Untangle and retire the Operator Site | held | Not picked on 13 December | [research](research/repo_audit.md) |
| AUDIT-31 | The remote worker as the only AI provider | held | Not picked; reverses an earlier decision | [research](research/repo_audit.md) |
| CODE-HEALTH-7 | The AppController sidebar contract (slice 7) | held | Approved for later on 28 November | [plan](../work_packages/CODE-HEALTH_appcontroller_executor_review.md) |
| AUDIT-20C-RECORD | After the first rated capability batch: run `python -m tools.qualification.system840 record-batch`, commit the ledger change, name the command in the batch inbox runbook (left by PR 886) | waits | A rated capability batch (the gateway was deployed on 16 December) | [research](research/repo_audit.md) |
| CI-FLAKE-TREE-KILL | `test_managed_process.py::test_run_bounded_timeout_kills_the_whole_process_tree` flaked once on hosted windows-shard (2) (PR 921, "assert False is True") | waits | A second sighting | [research](research/repo_audit.md) |
| DOCS-PRUNE-TIMINGS | `TESTING_AND_CI.md` should mention `census_shards.py prune-timings` (PR 909) | waits | The doc being condensed below its size cap | [research](research/repo_audit.md) |
| TESTING-DOC-NO-PC-LOAD | `TESTING_AND_CI.md` is over budget (38,560 against 38,293) and has no room for the no-PC-load line; decide the budget or what to cut (PR 965 note) | rob | Rob decides the budget | [research](research/repo_audit.md) |
| AUDIT-19C-SUITES | Reword the 14 `docs/runbooks/examples/*.suite.json` descriptions that say a physical run needs owner authorization, with the test that pins them (tests/video/test_pr_vid_motion_430_campaign.py:69) | ready |  | From PR 994; [research](research/repo_audit.md) |
| AUDIT-23C | Re-tune the 1.5 s / 0.75 s startup scan gaps; maybe defer the video-eval catalog and photo/OpenPose listing too | waits | PC-STARTUP numbers | From PR 998; [research](research/repo_audit.md) |
| TEST-IDEOGRAM-LOCAL | `test_base_generation_refresh_updates_dropdowns` reads this PC's real model folders (extra Ideogram 4 NF4 entry) and fails locally; make it hermetic | ready |  | Found by the AUDIT-23B gate; [research](research/repo_audit.md) |
| CI-SPEED-3 | Map each tests/ helper to the lanes that import it; measure runner minutes saved by PR 993 on a scoped PR; decide whether tests/phone_e2e/requirements-e2e.txt runs all lanes | ready |  | From PR 993; [research](research/repo_audit.md) |
| CI-FLAKY-PREVIEW-CACHE-2 | Find which wait fails on Linux and check `now - ctime` in `_stable` (src/app/site_output_library.py) | waits | a repeat shard-4 failure | From PR 985; [research](research/repo_audit.md) |
| EVENT-LOG-LOCK-POLICY | Production event-log writer gives up after 2 s (`events._WRITER_LOCK_TIMEOUT_S`) and loses the record: wait longer or retry? | rob | Rob decides | From PR 986; [research](research/repo_audit.md) |
| BACKUP-NOTICE-NITS-2 | Log-only lines still say "C: only" (job_database_care.py, job_database_backup.py); old sample at tests/review_gateway_service/test_remote_update.py:280 | ready |  | From PR 1001; phone line needs the gateway deploy; [research](research/repo_audit.md) |
| AUDIT-25-DISPATCH | Dispatch coverage_weekly.yml once to confirm it runs on hosted CI (not run yet); branch coverage and a trend or baseline are out of scope on purpose | ready |  | Left by AUDIT-25 (PR 1008); [research](research/repo_audit.md) |
| REVIEW-GATEWAY-CONDENSE | REVIEW_GATEWAY.md is frozen over its size cap; condense it so LEARNED-1 to 3-4, VIDEO-10A and later packages can document there | ready |  | Docs; [research](research/phone_redesign.md) |
| RUFF-FORMAT-NOISE | `ruff format` rewrites whole unformatted files (pipeline_controller.py +41 lines) and trips the controller-surface ratchet: briefs must say format only the changed hunks or files, never directories; the repo-wide `ruff format --check` baseline has ~325 unformatted files | ready |  | From QUEUE-SUMMARY-UNIFY and REFPACK-PHONE-2; [research](research/repo_audit.md) |
| TEST-AUTO-LOOK-SR200-FLAKE | test_auto_look_sr200.py timing flake: a different parametrisation fails on some gate runs (keep-alive counts, 20.0 against 5.0) | ready |  | [research](research/repo_audit.md) |
| TK-MENU-TEARDOWN-RECHECK | Re-check the Tk 'No more menus can be allocated' error on a full-suite run (the panel-destroy fixture of PR 1011 is the probable fix, not shown) | waits | A full CI or suite run after PR 1011 | [research](research/repo_audit.md) |

## Phone redesign

Shared rules, and the packages to split first: [packages-phone.md](packages-phone.md).

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| PHONE-UX-08-CHECK | Try the last-decision bar on Rob's phone (room for the reason chips beside the note box at his width). Known from reading: a reason tapped after the hold has ended re-sends the decision, and its Undo takes back only that reason | rob | Rob on his phone; the gateway deploy of 7bd48cc5 (16 December) carries PR 907 | [research](research/phone_redesign.md) |
| PHONE-UX-13 | One request flow | ready | Split plan `qual/phone-ux-split-plan.md`: 13A to 13F, one flow module then adopters; 13A needs nothing now (LABELS-SPLIT merged, PR 979) | [prompt](packages-phone.md) |
| PHONE-UX-14 | Queue as one activity list with one status chip | ready | 14A merged (PR 996); 14B, 14C left. Split plan `qual/phone-ux-split-plan.md`: 14A to 14D; 14A needs 21B (merged, PR 978) | [prompt](packages-phone.md) |
| PHONE-UX-17 | Review home | ready | Split plan `qual/phone-ux-split-plan.md`: 17A merged (PR 966); 17B (Needs you strip) and 17C (Continue) left; 17A-PICTURES below | [prompt](packages-phone.md) |
| PHONE-UX-18 | Create as a launchpad | ready | Split plan `qual/phone-ux-split-plan.md`: 18A merged (PR 983); 18B (From a picture or clip card) and 18C (Recent, AI variations) left | [prompt](packages-phone.md) |
| PHONE-UX-19 | More groups and real settings | ready | Split plan `qual/phone-ux-split-plan.md`: 19A to 19D | [prompt](packages-phone.md) |
| PHONE-UX-21 | Open from saved lists with one start-up call | ready | Split plan `qual/phone-ux-split-plan.md`: 21A (PR 968) and 21B (PR 978) merged; 21C left (feature set-up calls behind the first paint; also drop the 13 repeated `/api/session` reads on a warm open, noted on PR 968) | [prompt](packages-phone.md) |
| PHONE-UX-23 | Sturdier send queue with background sending | ready | Rob reviews | [prompt](packages-phone.md) |
| PHONE-UX-24 | Offline review of a downloaded run | waits | PHONE-UX-23; Rob reviews | [prompt](packages-phone.md) |
| PHONE-UX-25 | Load screens on demand | ready | | [prompt](packages-phone.md) |
| PHONE-UX-26 | Phone-sized clips and a data saver | ready | Rob reviews | [prompt](packages-phone.md) |
| PHONE-UX-29 | Phone contract from one source | ready | Rob reviews; AUDIT-17 and 19B need it | [prompt](packages-phone.md) |
| PHONE-UX-30 | An as-built page per screen | waits | The other phone packages; Rob reviews | [prompt](packages-phone.md) |
| PHONE-UX-31 | Pick the keepers: a four-up screen | rob | Rob is asked first; off by default | [prompt](packages-phone.md) |
| PHONE-UX-32 | Notifications, design only | ready | | [prompt](packages-phone.md) |
| PHONE-UX-33 | Landscape on item screens | ready | | [prompt](packages-phone.md) |
| PHONE-UX-16B | Move the remaining hard-coded phone strings (about 2,000 in 119 static files) into the labels file, splitting `labels.js` by feature first (300-line core cap); several feature-folder packages | ready | No prompt written | [research](research/phone_redesign.md) |
| PHONE-UX-16-GUARD-2 | The vocabulary guard still misses multi-line `plural()` calls and the `countOf` / `countText` helpers (left by PR 961) | ready | No prompt written | [research](research/phone_redesign.md) |
| PHONE-UX-17A-PICTURES | A pictures-only review stream so Review home's Pictures filter can come back (needs `core/store.js` or triage) (left by PR 966) | ready | No prompt written | [research](research/phone_redesign.md) |
| PHONE-UX-21-SECTIONS | `static/core/start.js` repeats the gateway's `CONTROL_SECTIONS` list (15 names) by hand, and 21A lists 15 catalog sections as "controls": derive them or pin both together by a test (left by PRs 968 and 978) | ready | No prompt written | [research](research/phone_redesign.md) |
| PHONE-UX-09A-NITS | Right swipe is Mark done on non-held lane items (Rob may want none); the lane strip duplicates the triage strip (move it to the core later) (left by PR 980) | rob | Rob's choice | [research](research/phone_redesign.md) |
| PHONE-UNDO-WORDS | The PC strip now says "Undo rating" and "Undo decision" (PR 973); the phone decision bar has no Undo text yet: align the wording when the phone gets one | waits | The phone decision bar getting an Undo text | [research](research/phone_redesign.md) |
| PHONE-NOTIFY | Web Push from the gateway (PHONE-NOTIFY-1, 2 and 3 of the PHONE-UX-32 paper): content-free, off by default. Choose the events, quiet hours and whether a push service is acceptable | rob | Rob's answers (transcript local_2a6d1895) | [research](research/phone_redesign.md) |
| PHONE-E2E-LOCAL | Playwright is not in the venv, so package sessions cannot run phone e2e locally; install it or keep hosted CI as the check | rob | Rob's choice | [research](research/phone_redesign.md) |
| PC-LAST-DECISION-LOOKS | PC strip: lane name as the word, a clip frame as thumbnail and the phone's held-decision countdown, as on the phone | rob | Whether Rob wants them | [research](research/phone_redesign.md) |
| PHONE-UX-09B-CHECK | Refresh compare, stage-pair and clip-group screen pictures from PR 992's CI artifact; real-phone check of tray scroll, 44 px taps, swipe-to-flip, 75% picture share (To Rate) | rob | Rob's phone check | From PR 992; [research](research/phone_redesign.md) |
| PHONE-QUEUE-REORDER | Phone queue: re-order (PC and phone in sync), a queue chip with the PC wording, and per-job and queue time estimates | ready |  | From PRs 1000, 1002, 1003; [research](research/phone_redesign.md) |
| QUEUE-BATCH-ETA-DEFAULTS | pack_model_batch_service.estimate_seconds still adds default stage times for jobs with no history (batch plan ETA); show no estimate, like the chip does | ready |  | Left by QUEUE-SUMMARY-UNIFY (PR 1011); [research](research/phone_redesign.md) |
| LEARNED-5 | Expire stale Learned sittings | ready |  | LEARNED-ANALYSIS (qual/tmp/learned-analysis/report.md), LEARNED-1..5; [research](research/phone_redesign.md) |
| LEARNED-CLOSE-STALE-APPLY | Run `tools/learning_close_stale.py --apply` once, now that LEARNED-1 is merged (Rob's yes (b), 19 Dec) | ready | The app idle | [research](research/phone_redesign.md) |
| LEARNED-LEFTOVERS | Left by LEARNED-1, 2 and 3-4 (PRs 1016, 1017, 1024): per-experiment Close as abandoned on the PC; reconcile the dry-run count 26 against the analysis 35; read-only check of find_starts on the live jobs DB and ledger (mode=ro); log gateway-side choice_unavailable refusals before the PC handler; PC 'Rate it' on finish_or_close; REVIEW_GATEWAY.md 'Learned' sections (close experiments, test start pictures, Restore, Got it, PC Test it) once condensed | waits | REVIEW-GATEWAY-CONDENSE for the doc part | [research](research/phone_redesign.md) |
| LEARNED-GATEWAY-DEPLOY | Gateway deploy so the phone's Restore works (LEARNED-3-4, PR 1024) | rob | Rob's yes | [research](research/phone_redesign.md) |

## Checks only Rob or his PC can do, and loose ends

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| PC-STARTUP | Start-up numbers with `tools/startup_report.py` (AUDIT-23A) | rob | Rob running it | [research](research/repo_audit.md) |
| PC-LOOK-REPORT | Keep or cut the automatic AI look, from its report (AUDIT-22B) | waits | 26 December, then Rob's choice | [research](research/repo_audit.md) |
| PC-FAULT-DRILLS | Fault drills, live-update rollback and a hung shutdown on the real PC (AUDIT-14, 20A) | rob | Rob running them | [runbook](../runbooks/fault_drills.md) |
| PC-REPORTS | The reliability report on the real job database (AUDIT-10), and AUDIT-21A's expected saving of about 57 MB | rob | Rob running them | [research](research/repo_audit.md) |
| PC-LEARNED-FIX | Six checks of the Learned screens on the real phone (PR 871) | rob | Rob on his phone; the phone app has had it since the 13 December deploy of 91b7790d | [checklist](../runbooks/phone_real_device_checklist.md) |
| PC-WARM-FAMILY | GPU check of PR 876: a full-picture clip, then start-and-end within 120 s, is warm | ready | An idle-GPU slot; the PC app has carried PR 876 since the 16 December restart | [plan](research/video_64gb.md) |
| BACKUP-OFF-DISK-CHECK | After the PC app update that carries PR 933: the first daily copy lands in `D:\StableNew-Backups\daily` and `state/backups` holds one copy; optionally a restore drill on a real backup copy in a scratch folder (`integrity_check`) | rob | Rob updating the PC app | [runbook](../runbooks/job_database_backup_restore.md) |
| CI-BRANCH-PROTECT | Branch protection on main: `strict` and applied to admins (two direct pushes on 13 December) | rob | Rob's decision | [research](research/repo_audit.md) |
| AI-LOOK-PHONE-DECISION | With PR 934's flag rates, Rob decides whether the phone chip, the one-tap Delete reason and "What next?" (PRs 812, 816, 817) keep using the AI finding | rob | Rob's decision | [research](research/repo_audit.md) |
| PHONE-ADMIN-GRANT | Rob's phone lacks the "admin" pairing grant, so the phone's PC status view hides "Update" (`status.js` canUpdate); the grant is offered from the PC app's Update dialog. Pair it, or decide the phone should say why the button is missing | rob | Rob's choice | [design](../work_packages/LAUNCH-UPDATE_remote_restart.md) |
| BACKUP-RESTORE-DRILL | Optional: a restore drill on a real backup copy (copy to scratch, integrity_check) (left by PR 933) | rob | Rob | [runbook](../runbooks/job_database_backup_restore.md) |
| START-UP-COST-2 | Candidate, verify first: package sessions start at 72 to 74k tokens, mostly built-in and connector tools; the user-level connector blocks saved nothing (73.1k against 72.4k) and were removed 18 December | held | Verify | [research](research/token_use.md) |
| QUEUE-API-RUNNERS | ref-pack, compose-scene and gpu-experiment runners use `tools/queue_control.py` wait-idle/pause/resume instead of RESUME_APP_QUEUE.txt | ready |  | QUEUE-API live since 19 Dec; [research](research/repo_audit.md) |
| OLD-SESSIONS-ARCHIVE | Archive three sessions the app refused as live (CANNY-13-SQUARE-FIX, CI-OPENCV, RIFE-CONT-UNSMOOTHED; their PRs merged) | rob | Rob, from the sidebar | 19 Dec; [research](research/repo_audit.md) |
| LIVE-UPDATE-UPDATER-LOST | live_update_cli update (19 Dec 20:14) fast-forwarded main but the updater died before restarting the app; last_result.json kept an old 'updater_lost' record and no new result. Rob restarted by hand. Find why and make the CLI write a result | ready |  | Orchestrator, 19 Dec; [research](research/repo_audit.md) |

## Closed

| Id | How it closed |
|---|---|
| VIDEO-10A-FORMS | PR 1022 (VIDEO-10A-PHONE-2: phone and PC drag video and mask forms; PR 1009 was the PC-only half). Left over: VIDEO-10A-PHONE-REST, PHONE-UPLOAD-DESIGN |
| VIDEO-GAPS | PR 1013: idle time cut inside a Continue job. Left over: VIDEO-GAPS-CHECK, RIFE-OVERLAP |
| QUEUE-SUMMARY-UNIFY | PR 1011: one job summary contract. Left over: QUEUE-BATCH-ETA-DEFAULTS, TK-MENU-TEARDOWN-RECHECK, RUFF-FORMAT-NOISE |
| AUDIT-25 | PR 1008: weekly non-gating coverage report on main. Left over: AUDIT-25-DISPATCH |
| LEARNED-1 | PR 1016: close any open Learned experiment as abandoned, phone and PC. Left over: LEARNED-LEFTOVERS, LEARNED-CLOSE-STALE-APPLY |
| LEARNED-2 | PR 1017: Test it starts from a picture the PC has proven, with Pick another. Left over: LEARNED-LEFTOVERS |
| LEARNED-3-4 | PR 1024 (LEARNED-3+4): Learned cards act on PC and phone; Restore; tested cards leave. Left over: LEARNED-LEFTOVERS, LEARNED-GATEWAY-DEPLOY, LEARNED-5 |
| COMFY-WARM-LIES | PR 1020: ComfyUI exits are logged and the warm claim checks the serving process. Left over: COMFY-WARM-LIES-FOLLOWUP |
| COMFY-0482-READY | PRs 1020 and 1023: ComfyUI 0.48.2 readiness: the /object_info probe timeout is 60 s (it timed out at 5 s on every try in the 19 Dec compose-scene runs). Left over: COMFY-INPUT-RETENTION, COMFY-WARM-LIES-FOLLOWUP, COMFY-0482-HOME (unblocked) |
| STALL-BUNDLE-OFF-PATH | PR 1018: no stall alarm during a live ComfyUI start-up wait; small stall bundles. Left over: STALL-BUNDLE-CHECK |
| FACE-QUALITY-CHECK | PR 1014: advisory sclera-colour face screen and backtest (Rob 19 Dec: "I do want it."). Left over: FACE-QUALITY-2, FACE-ADETAILER-AUTO |
| REFPACK-IDENTITY-UNIT | PR 1019: face-reference unit in the PC units editor. Left over: REFPACK-PHONE-2 |
| REFPACK-POSE-SET | PR 1021: pinned OpenPose set and Make pose set dialog (PC half). Left over: REFPACK-PHONE-2 |
| RECIPE-PROMPT-REWRITES | Done by hand 19 Dec, no PR: 28 clip recipes got a new revision (old kept) and the SDXL texts were fixed (gorgeus, hair colours, cunnilingus slot, pack negatives deduped against the global one in 52 packs). Left over: RECIPE-PROMPT-REWRITES-LEFT, VIDEO-PROMPT-FIXES |
| VIDEO-06B-RUN1-DELETE | Rob "yes" (To Rate owner-decisions-2026-12-19); `qual/video06b/run` deleted 19 Dec, run2 kept |
| VIDEO-05-GATE2-CEILING | Rob "yes" 19 Dec: a challenger that ties gate-2 identity but has fewer bad joins passes; the rule goes into the gate-2 screen before VIDEO-05B (noted on that row) |
| VIDEO-13-JOB-INPUTS | PR 988. Left over: VIDEO-13-KNOBS-TRIAL |
| VIDEO-13-RECIPE-RESET | PR 999. Left over: VIDEO-13-RECIPE-FACTOR |
| GPU-EXP-RUNNER-E1R-COUNT | Fixed in the qual runner 19 Dec, no PR. Left over: GPU-EXP-E4-ROWS |
| AUDIT-23B | PR 998. Left over: AUDIT-23C, TEST-IDEOGRAM-LOCAL |
| AUDIT-24B | PR 995 |
| AUDIT-28B | PR 987. Left over: AUDIT-28C |
| DOCS-TESTING-REFS | PR 990 (the named stale comment was already gone) |
| AUDIT-19C-TEXTS | PR 994. Left over: AUDIT-19C-SUITES |
| EVENT-LOG-APPEND-FLAKY | PR 986. Left over: EVENT-LOG-LOCK-POLICY |
| CI-FLAKY-PREVIEW-CACHE | PR 985 (wait raised; root cause unproven). Left over: CI-FLAKY-PREVIEW-CACHE-2 |
| BACKUP-NOTICE-NITS | PR 1001. Left over: BACKUP-NOTICE-NITS-2 |
| PHONE-UX-09B | PR 992. Left over: PHONE-UX-09B-CHECK |
| PHONE-UX-14A | PR 996: one header status chip replaces the badges (PHONE-UX-14 keeps 14B and 14C) |
| PC-QUEUE-STATUS | PR 1002: queue status chip on the PC main tab row (Rob 19 Dec). Left over: QUEUE-SUMMARY-UNIFY |
| QUEUE-JOB-DETAILS | PR 1003: real job details and history estimates in Queue and Running Job. Left over: QUEUE-SUMMARY-UNIFY, PHONE-QUEUE-REORDER |
| JOB-HISTORY-REDESIGN | PR 1004: Job History and Batches redesigned (Rob 19 Dec). Left over: QUEUE-SUMMARY-UNIFY |
| QUEUE-API | PR 1000: local pause/resume/re-order API, live since the 19 Dec deploy. Left over: QUEUE-API-RUNNERS, PHONE-QUEUE-REORDER |
| VIDEO-SEQ-WARM | PR 1005, deployed 19 Dec 15:38: Continues keep ComfyUI warm (2m17s per job, was ~3m40s) and smooth only new frames. Left over: VIDEO-SEQ-WARM-CHECK, VIDEO-GAPS |
| CI-SPEED-2 | PR 993: path-scoped CI lanes. Left over: CI-SPEED-3 |
| VIDEO-ADAPT-100 | PR 997 (Codex plan taken over 19 Dec). Left over: VIDEO-ADAPT-110 |
| VIDEO-13-CONTROLS | PR 951: upscale method, FILM smoothing and Deflicker on the PC tab and the phone; its red CI (recipe TARGET_KEYS) was fixed on the PR (so VIDEO-13-CONTROLS-FIX closes with it). Left over: RECIPE-FINISHING-KEYS (Rob); VIDEO-13-JOB-INPUTS is now ready |
| VIDEO-13-CONTROLS-FIX | Fixed on PR 951 before it merged |
| VIDEO-13-RECIPE-METHOD | PR 972: clip recipes and "more like this" carry the interpolation method. Left over: VIDEO-13-RECIPE-RESET |
| VIDEO-04-NODE-CARE-B | PR 974 |
| VIDEO-BACKEND-HOLD-AUTO | PR 976: bounded automatic re-check releases the video-backend hold |
| AUDIT-18A | PR 975: the generated code map is no longer committed |
| AUDIT-19C | PR 970: AGENTS.md section 5 as one rule. Left over: AUDIT-19C-TEXTS |
| AUDIT-24A | PR 971: weekly usage totals from merged pull requests |
| AUDIT-28A | PR 982: test driver for the video tab, first six files and a ceiling. Left over: AUDIT-28B now ready |
| BACKUP-C-ONLY-NOTICE | PR 977: the C:-only backup notice on the PC and the phone (the phone line needs a gateway deploy). Left over: BACKUP-NOTICE-NITS |
| PC-LAST-DECISION-UNDO | PR 973: the PC strip says what Undo will take back. Left over: PHONE-UNDO-WORDS |
| PC-TEST-PICTURES | Checked 18 December, no PR: cannot happen on the PC, because no PC view picks a stage group's face (session local_05e81eff) |
| COMFY-0482-START-TIMEOUT | Closed without a PR, "cause not provable from logs" (VIDEO-02 harness logs; session local_eb7a9db2) |
| PHONE-UX-16-GUARD | PR 961: the vocabulary guard checks nouns passed to the plural helper. Left over: PHONE-UX-16-GUARD-2 |
| PHONE-ADD-WORDS-DOCS | PR 963: `REVIEW_GATEWAY.md` calls the Rework words action Add words |
| CI-GPU-HANG-RECURSION | PR 964: the rotate test passes in one process with the source-wide tests |
| DOCS-TESTING-BUDGET | PR 962: `TESTING_AND_CI.md` condensed under budget. Left over: DOCS-TESTING-REFS, TESTING-DOC-NO-PC-LOAD |
| USAGE-REPORT-MATCH | PR 960: `--match ""` works with `--since`, `--until` and `--session` |
| PKG-NO-PC-LOAD | PR 965: "no whole-PC load in tests" in the shared package rules. Left over: TESTING-DOC-NO-PC-LOAD |
| ORCH-CONNECTOR-RULE-DOC | PR 965: the connector rule is in the orchestrator skill and ORCHESTRATED_SESSIONS.md |
| PHONE-UX-09A | PRs 969 (09A-1, shared item screen module), 980 (09A-2, lane item) and 981 (09A-3, clip review, chips in words). Left over: PHONE-UX-09A-NITS; PHONE-UX-09B is ready |
| PHONE-UX-LABELS-SPLIT | PR 979: `labels.js` split into one file per area |
| ANIM-LONG-RECOVER | PR 967: the four joined whole-driver movies recovered for a blind blend sitting (0 against 4) |
| KEEPWARM-TI2V | PR 957 (df87c910), 18 December: keep-warm for TI2V-5B merged after E1 passed (second job 19% faster). E1R rerun, 19 December: warm job 92.1 to 75.0 s (-18.6%, beyond spread) but peak commit 85.5% against the 85% limit (baseline about 84.5%); Rob 19 December: "Keep 957, yes." Evidence: `qual/gpu-experiments/` (E1R-result.json) |
| LIMITS-PIN-TI2V | PR 953, 18 December: E2 passed (pinned memory on TI2V-5B 12% faster), but the E2R rerun on 19 December showed no win (94.1 against 93.7 s): the app keeps pinned memory off; PR 953's harness arm can stay (E2R-result.json) |
| LAUNCH-UPDATE-CLI | PR 950, 18 December: headless update command for a closed app |
| COMFY-0482-UNRUN | 18 December: E3 and E6 all five pass on 0.48.2 (`qual/gpu-experiments/E3-result.json`, `E6-result.json`); canny 1.3.0 needed PR 958 |
| COMFY-0482-TWOSHOT | 18 December: E5 pass, TI2V 1.7.0 valid at 81/101/121 frames, commit at or below 77.5% (`qual/gpu-experiments/E5-result.json`) |
| VIDEO-15 | 18 December, "not worth a version": torch.compile on A14B 1.6.0 was 41% slower on warm jobs, 0 of 5 faster, Dynamo recompile limit (`qual/gpu-experiments/E4-result.json`). Prompt removed. Left over: VIDEO-15-FOLLOWUP (held) |
| CANNY-13-SQUARE-FIX | PR 958 (6355bf1f), 18 December: exact-dispatch geometry check accepts the version's aspect_targets, so canny 1.3.0 takes square stills |
| A14B-19-LORA-DOWNLOAD | Rob's yes, 18 December: the HIGH and LOW 260412 rank-128 lightx2v LoRAs downloaded, SHA-256 verified, into the live ComfyUI `models\loras` on E: |
| VIDEO-15-TRITON | Rob's yes, 18 December: triton-windows 3.9.0.post30 installed in the 0.48.2 test venv only |
| AUDIT-15A | PR 939, 18 December: daily census on main and a shadow record of affected-test misses, no routing. Left over: AUDIT-15B after two weeks of reports (Rob) |
| LOG-NOISE | PR 938, 18 December: the learning_controller warning quietened |
| DOCS-VIDEO-BUDGET | PR 942, 18 December: video guidance condensed, face-detail note added |
| VIDEO-10A | PR 944, 18 December: owned Time-to-Move node, drag-video maker, experimental A14B 1.12.0. Left over: VIDEO-10A-FORMS |
| VIDEO-04-NODE-CARE | PR 947, 18 December: delisted owned nodes removed while their recorded SHA matches, verifier skips __pycache__, licence check. Left over: VIDEO-04-NODE-CARE-B |
| ALIGN-PART-CAP | PR 948, 18 December: the lined-up part cap that equalled the engine's 121 frames removed |
| VIDEO-LIMITS-A14B-OLD | PR 952, 18 December: A14B 1.6.0 and 1.7.0 get warn versions 1.13.0 and 1.14.0 |
| CI-FLAKY-OUTBOX | PR 949, 18 December: the outbox reader test waits on events, not a clock race |
| CI-OPENCV | PRs 945 and 946, 18 December: hosted CI installs opencv-python-headless 5.0.0.93; optional-dependency skip ceiling 33 to 4 |
| VIDEO-BACKEND-HOLD-RECHECK | PR 955, 18 December: the video-backend hold (two failed ComfyUI starts, first live case 18 December 13:00-13:15 UTC) is released by Try again on the PC and the phone; PC running row fixed. Phone button needs Rob's gateway deploy. Left over: VIDEO-BACKEND-HOLD-AUTO |
| JOBDB-COMPACT | Run by the review session on 17 December 19:34 EST with Rob's go: 5,692.6 MB to 4,504.8 MB, no job deleted; backup `D:\StableNew-Backups\jobs-before-compact-20261218T003056Z.sqlite3` (Rob deletes it after 16 January 2027) |
| BACKUP-OFF-DISK | PR 933, 17 December: daily copy to `D:\StableNew-Backups\daily` (7 kept, 1 on C:), C:-only fallback with a log line, restore drill test and runbook. Left over: BACKUP-OFF-DISK-CHECK, BACKUP-C-ONLY-NOTICE |
| CI-MAIN-PARITY | PR 935, 18 December: PR census parity and full-run evidence precedence. Left over: CI-BRANCH-PROTECT (Rob) |
| AI-LOOK-SCORING | PR 934, 18 December: scoring denominators corrected and flag rates reported. Left over: AI-LOOK-PHONE-DECISION (Rob) |
| EXPERIMENT-PRECHECK | PR 936, 18 December: experiment sittings are prechecked before registration |
| TOKEN-STARTUP | PR 932, 17 December: one 200k stop line, brief rules, smaller start-up |
| COMFY-0482-PICKER | PR 927, 17 December: the 0.48.2 versions are the picker default; validation passed (3 clips, no warnings). Left over: COMFY-0482-APPROVE, COMFY-0482-TWOSHOT |
| VIDEO-0482-CANNY-TIMING | PR 929, 17 December: the Canny copies 1.2.0 and 1.3.0 take a driving video on 0.48.2 |
| RIFE-CONT-UNSMOOTHED | PR 928, 17 December: RIFE failures now name the exit code and output tails. The cause of the 13 December failure was not found; reopen if it recurs with the new message |
| MOVE-POOL-VARIETY | PR 926, 17 December: varied movement setup pool |
| VIDEO-04-PC-CHECK | Passed on the PC 17 December on the repo contract 0.38.0 (hold-frames node installed and loaded, `verify_managed_comfy` exit 0; evidence `~/qual/video04check/`). The same check on 0.48.2 is part of COMFY-0482-HOME |
| VIDEO-09A | PR 920, 16 December: face-detail nodes (crop, detail, paste) and workflow; torch imported lazily so hosted CI loads them. The run is VIDEO-09B |
| PC-LAST-DECISION | PR 922, 16 December: last-decision strip under the PC review picture. Left over: PC-LAST-DECISION-UNDO, PC-LAST-DECISION-LOOKS |
| CI-GATE-WARN | PR 921, 16 December: the gate runs source-wide tests on any src change and warns on slow scans; main's opt-in skip ceiling raised to 17 in PR 920 |
| PHONE-UX-16 | PR 923, 17 December: one vocabulary on every phone screen with a guard test; Rework's words action renamed Add words. Not deployed. Left over: PHONE-UX-16B, PHONE-UX-16-GUARD, PHONE-ADD-WORDS-DOCS |
| CI-PHONE-START-WAIT | PR 924, 17 December: `start()` waits for the first status answer; triage's More sheet fills the PC line when it arrives. Not deployed |
| VIDEO-02 | PR 917, 16 December: gate 1 passed and ComfyUI 0.48.2 was promoted live, with the 0.38.0 settings kept as the rollback; 13 workflow versions marked as run; pinned memory stays off. Left-overs: the COMFY-0482 rows |
| VIDEO-02-PAIRS | 16 December: Rob rated the blind sitting `video-02-runtime-pairs`; all 5 pairs Same on every question, so nothing got worse from 0.38.0 to 0.48.2 |
| PHONE-UX-10 | PR 916; in the gateway deploy of 7bd48cc5 (staging and production, 16 December); not checked on a real phone |
| RATING-RECORDS | PR 915 |
| MOVE-B2-SETUP | PR 914; in the gateway deploy of 7bd48cc5 (16 December) |
| VIDEO-0482-DRIVE-TIMING | PR 913: by source comparison, not run; Canny is VIDEO-0482-CANNY-TIMING |
| V64-DIRECT-RUNNER | PR 912: code only, the trials are LIMITS-DIRECT-TRIALS |
| VIDEO-13A | PR 910; no screen controls yet (VIDEO-13-CONTROLS) |
| PHONE-UX-08 | PR 907; reaches the phone with the next gateway deploy |
| MOVE-B | Run and read 15 December, Rob rated 37 of 37: it fails its acceptance. The grid followed the path in 4 of 12 (9 needed), a single point 9 of 12, plain A14B with no path 10 of 12, and the strength-0 control also followed, so the paths matched motion the pictures already had. Rob chose a second pilot that he sets up (MOVE-B2) |
| CENSUS-TIMINGS | PR 909 |
| V64-A14B-SEED | PR 908 |
| CI-FLAKE-LIBRARY-LOCK | PR 906 |
| CI-FLAKE-PC-LINE | PR 905; seen again on PR 900, follow-up CI-PHONE-START-WAIT |
| VIDEO-07A | PR 904: MAGREF experimental 1.0.0, never run |
| PHONE-TEST-PICTURES | PR 903 |
| PHONE-ALBUM-BACK | PR 902: tests only, Back was already right |
| VIDEO-06A | PR 901: 1.10.0 stock, 1.11.0 with RIFLEx |
| QUEUE-STALL-1214 | PR 900 |
| MOVE-HARNESS | PR 898 |
| PC-UPDATE-1214 | Done 15 December: both gateways and the PC app (1.1.138) on 7630bd77 |
| VIDEO-01-HELPERS | PR 888 |
| VIDEO-LIMITS-WARN | PR 895, on Rob's "yes warn" (14 December) |
| VIDEO-04 | PR 884 |
| VIDEO-12 | Design done 14 December; Rob picked the pilot (MOVE-A merged, MOVE-B open) |
| AUDIT-20C | PR 886 |
| AUDIT-21C | PR 883; running it stays Rob's |
| TEST-FLAKY-JOURNEY | PR 887 |
| PHONE-UX-11 | PR 885 |
| PHONE-PICK-ALL | PR 894; reaches the phone with the gateway deploy (PC-UPDATE-1214) |
| ALIGN-121 | PR 890; also fixes the phone line-up bug Rob reported on 13 December (needs PC-UPDATE-1214) |
| CI-TEST-GAP | PR 891 |
| COMFY-KITCHEN-ATTENTION | PR 892, with Rob's option 1 for Continue and Storyboard motion rows |
| MOVE-A | PR 896: path compiler and hidden Wan-Move workflow, never run |
| VIDEO-01A | PR 877 |
| VIDEO-01B | PR 880, merged on Rob's yes |
| VIDEO-03A | PR 878 |
| PHONE-DEPLOY | 91b7790d deployed on 13 December, on Rob's yes |
| WARM-FAMILY-64 | PR 876 |
| POSE-CACHE-64 | PR 868 |
| VARY-HELPERS | PR 879 |
| AUDIT-13 | Dropped by Rob on 12 December: low memory only ever warns |
| AUDIT-21B | Design answered by Rob on 13 December; AUDIT-21C builds it |
| PHONE-UX-07 | PR 875; Rob rated all eight screens fine |
| GPU-IDENT-CLIPS | 12 clips run and rated by Rob on 13 December; RATING-RECORDS files the result |
| GPU-STORY-MIX-CAM | 4 mixed clips run and rated by Rob on 13 December; RATING-RECORDS files the result |

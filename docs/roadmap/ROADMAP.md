# StableNew roadmap: work proposed and not yet built

Every piece of proposed work that is still open has one row here, so a compaction, a hand-over or an archived chat cannot
lose it. Session notes and chat summaries are not the plan; this file on `main` is. `STATUS.md` says what exists and holds
the standing decisions; open pull requests and the session list say what is being worked on now.

Reconciled with main at: ffcffaa39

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
| COMFY-0482-HOME | Move fully to ComfyUI 0.48.2 (Rob, 17 December: "transition fully to the new comfyui version, and retire/delete old or duplicate things"): move the live install out of `qual/video-01/kept` to `ManagedComfy\v0.48.2-py313`, repoint `comfy_command` / `comfy_workdir`, make `config/managed_comfy_runtime.json` and its constraints file 0.48.2, run the hold-frames and runtime verifier check on it (VIDEO-04-PC-CHECK passed on 0.38.0 only), then remove the 0.37.0 and 0.38.0 installs. A venv does not survive a folder move: rebuild it or keep the path | waits | The closed-app GPU window (Rob "Yes, both", 19 Dec); prep PR 1012 merged | [research](research/video_pathway.md) |
| D-DRIVE-SPACE | Free space on D: (115 GB free of 1.9 TB on 17 December, against about 112 GB of planned downloads for VIDEO-03B, VIDEO-11 and V64-CHAR-LORA): delete retired-engine models, duplicates and finished experiment output from a measured list, and set a floor below which no download starts. Done in part on 17 December (D: 115 to 211 GB free); left: `wan_move_pilot` (16 GB of models the movement pilots use, 4.8 GB run folder) and groups B and C in `~/qual/d-drive-delete-list-2026-12-17.md` | rob | Rob's yes to the rest of the delete list | [research](research/video_pathway.md) |
| WORKTREE-CLEANUP | Remove the worktrees and local branches of merged packages (120 worktrees, 548 local and 140 remote branches, 14 GB on 17 December); unmerged ones are listed, not deleted. Owner said yes 20 Dec to: (1) delete merged worktrees and local branches, unmerged ones listed in To Rate; (2) the qual/tmp scratch list and four image-LoRA worktrees; (3) the ~36 GB bf16 Ideogram 4.6 cache. A merged-and-clean list of local worktrees is in qual/tmp/worktree-cleanup/list.md (21 Dec) | ready | Someone applies it; remote branch deletes are blocked for agents, Rob's call | [research](research/repo_audit.md) |
| PHONE-STALE-PAIRINGS | Two paired phones unseen since 26 and 27 November are still paired; revoke them, and show "last seen" beside each pairing | rob | Rob revokes | [research](research/phone_redesign.md) |

## Video pathway

Any change of a default is its own pull request and waits for Rob. Order and gates: [packages-video.md](packages-video.md).

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| VIDEO-03B | Rating of the 260412 720p motion experts | ready | Download answered yes (about 30 GB on D:); an idle GPU | [prompt](packages-video.md) |
| VIDEO-05A | SVI 2.0 Pro node and a single-clip arm Method (clip brief 18 December): the EPFL Pro way, original image latent plus the previous final latent; reject a frozen subject or a pose reset. | waits | Rob reviews; must update CONT-5's test that expects exactly one owned node (PR 884) | [prompt](packages-video.md) |
| VIDEO-05B | SVI Pro identity screen (gate 2) Add hard cases (profile turn, brief occlusion, walking across the frame, return from a wide shot) and report them as a separate group; see VIDEO-05-GATE2-CEILING. Before the next SVI run write Rob's gate-2 ceiling rule (19 Dec "yes") into the screen: a challenger that ties gate-2 identity but has fewer bad joins passes. Identity verdict rule: the blind sitting is the verdict; ident_score (PR 1031) only sorts clips and never passes or fails | waits | VIDEO-05A; Rob's yes to the LoRA download | [prompt](packages-video.md) |
| VIDEO-05C | SVI Pro in Continue | waits | VIDEO-05B passing gate 2 and Rob's go-ahead; Rob reviews | [prompt](packages-video.md) |
| VIDEO-05D | SVI Pro in sequences and storyboards | waits | VIDEO-05C; Rob reviews | [prompt](packages-video.md) |
| VIDEO-06B | Long clip run, with the GPU check of RIFLEx (1.11.0) from PR 901. First a harness `tools/qualification/long_clip/` (the `wan_move` pattern, host-commit sampling, stop at 90%), which needs no GPU Rate run2 before any more long clips; the eval kit should also report wall minutes per kept second. | rob | Rob rates the run2 sitting (30 clips, riflex_k 6; run1 had VRAM 0 in its evidence, fix in PR 954) | [prompt](packages-video.md) |
| VIDEO-07B | MAGREF identity screen. Harness merged (PR 930) and the fp8 weights downloaded on Rob's yes of 17 December (`D:\StableNew-Assets\magref`, SHA-256 matches). The sitting `start-compare-07b` (4 items) is in To Rate; that day's comparison arm had a driver video and MAGREF none, so read the verdict with that in mind Treat as exploratory only: compare prompt-only against prompt-only before any identity conclusion. | rob | Rated 17 Dec 18:58: same person 4/4 both arms, motion 4/4 yes, MAGREF 0 yes 3 partly 1 no. Next: Rob's yes for a like-for-like rerun. Identity verdict is the blind sitting; ident_score only sorts | [prompt](packages-video.md) |
| VIDEO-08 | Distill A/B in the character LoRA pilot | waits | V64-CHAR-LORA: the TRAIN-0 gate and a first trained LoRA | [prompt](packages-video.md) |
| VIDEO-09B | Face detailer run (gate 3); needs detector `mediapipe_face_fp32.safetensors` (5.4 MB, Comfy-Org/mediapipe) in the 0.48.2 `detection` folder | rob | Rob rates the To Rate sitting face-detail-09b (4 clips, 101-frame excerpts, run 18 December) | [prompt](packages-video.md) |
| VIDEO-09C | Face-detail pass as a job option on phone and PC together; colour-match the pasted square if seams show | waits | VIDEO-09B passes | [research](research/video_pathway.md) |
| VIDEO-10B | Time-to-Move run | waits | VIDEO-10A | [prompt](packages-video.md) |
| VIDEO-11 | CAM-343 with Fun Camera, plus a Uni3C arm | ready | Download answered yes (about 32 GB on D:); an idle GPU | [prompt](packages-video.md) |
| VIDEO-13B | Finishing run. The RelayVSR DiT and decoder, FILM and RAFT files were downloaded and SHA-256 checked on 15 December (Rob's yes). VIDEO-02 ran each pass once on one 81-frame 624x624 clip (RelayVSR 2x: 26.1 s, 6.5 GB peak VRAM); no output has been looked at or rated. The 1080p fit test is still to do Order: smoothing off versus on first, then upscale on the winner. | ready | An idle-GPU slot on the PC | [prompt](packages-video.md) |
| VIDEO-14 | StoryMem for story continuity | held | VIDEO-05B failing gate 2; non-commercial licence, no prompt written | [research](research/video_pathway.md) |
| MOVE-81 | Wan-Move beyond 81 frames: warn and allow, like the other video limits (owner chose this 20 Dec; PR 896 refuses today) | ready |  | [research](research/video_pathway.md) |
| MOVE-EDITORS | The path editors MOVE-C to MOVE-F, PC and phone together; plan for Wan-Move's peak VRAM (11,883 MiB in MOVE-B, over the 11,776 limit) and for same-seed repeats that do not reproduce | held | A good pilot: MOVE-B failed, MOVE-B2 is next | [research](research/video_pathway.md) |
| MOVE-B2 | Pilot-2 run done 17 December: 38 clips on pilot 1's models from Rob's 11 setups (root `D:\StableNew-Assets\wan_move_pilot2b`), no neutral-prompt grid. The blind sitting `wan-move-pilot-2` (35 items) is in To Rate. The run went over its own memory limit (11,931 MiB against 11,776) and its repeats differ | rob | Rob's rating | [research](research/video_pathway.md) |
| MAGREF-CANVAS | Wire `magref_reference_canvas` into job preparation (no screen uses it yet), look for a Comfy-native MAGREF path that reads the mask (the stock nodes ignore it), tune the sampler values (left by PR 904) | waits | VIDEO-07B | [research](research/video_pathway.md) |
| VIDEO-15-FOLLOWUP | Optional retry of the torch.compile A/B with `torch._dynamo.config.cache_size_limit` raised, or the low-noise expert compiled alone | held | Only if Rob wants it; VIDEO-15 was "not worth a version" | [research](research/video_pathway.md) |
| RECIPE-FINISHING-KEYS | Recipes store `smooth_method`, `smooth_factor`, `upscale` and `deflicker` (owner said yes 20 Dec; old recipes unchanged). Today they are in `_NOT_SAVED` (`recipe_forms.py`); storing them needs apply code and host writes (from PR 951) | ready |  | [research](research/video_pathway.md) |
| JOIN-PICKER | Source for this and the next five rows: Codex clip brief of 18 December, `qual/research/clip-experiments-brief-1218.md` (not in the repo, as a new doc would need a CODEX_MAP link). Pick the handoff frame by body pose and motion (DWPose keypoints against the driver's opening frames, camera motion first); show 2 or 3 candidate frames and keep manual choice; extends `src/video/handoff_frame.py` | waits | Design first | [research](research/video_pathway.md) |
| WHOLE-DRIVER-SPLIT | Score candidate boundaries on CPU and allow uneven splits (for example 81+93+85 for 257 frames) in `src/video/whole_driver_plan.py` | waits | JOIN-PICKER's scorer | [research](research/video_pathway.md) |
| PROMPT-RELAY-TRIAL | Timed action prompts inside one shot (kijai ComfyUI-PromptRelay, work in progress): trial 81 frames with 6/9/6 positions against one prompt, then 161 frames; or our own node Rob 19 Dec: "yes" to the download and licence review first, trial 81 frames (6/9/6) then 161; his note: "But keep writing our own node on the table." (our own node stays a candidate, see PROMPT-RELAY-OWN-NODE) | rob | Rob rates To Rate sitting prompt-relay-81 (26 clips, ran 20 Dec); then qual/tmp/prompt-relay/score.py. The kijai node has no licence and is throwaway; 161 frames need PROMPT-RELAY-OWN-NODE | [research](research/video_pathway.md) |
| JOIN-REPAIR-TRIAL | Replace a bad join with an A14B start-and-end clip of 17 frames (15 interior) against a hard cut and a dissolve; LTX first-and-last-frame of 25 frames for 24 fps cuts (SFW only) | waits | An idle-GPU slot on the PC | [research](research/video_pathway.md) |
| MOTION-AB-TRIALS | Animate-2 Motion Prompt empty against filled (everything else the same); A14B four-step against three-pass 1.6.0/1.13.0 at 81 frames with the same attention | waits | An idle-GPU slot on the PC | [research](research/video_pathway.md) |
| VIDEO-ADAPT-130 | Registered graph comparisons, independent of the matched test | ready | | [plan](../work_packages/VIDEO-ADAPT_unified_video.md) |
| VIDEO-ADAPT-140 | Matched 5B evidence, one Windows baseline and Rob's Mac run | waits | Idle PC and Mac FP8 evidence | [protocol](../work_packages/VIDEO-ADAPT_unified_video.md#matched-test) |
| VIDEO-ADAPT-150 | Named external ComfyUI, serial Mac pilot first. A through C merged. D binding, E readiness and transport, F integration, G acceptance | waits | 140 and owner decisions for live use | [handoff](../work_packages/MACBOOK_handoff.md) |
| MAC-AI | Assess Mac-hosted AI Assist, then add approved worker and verify one pinned model | rob | Worker and data policy decision after offline assessment | [handoff](../work_packages/MACBOOK_handoff.md) |
| VIDEO-SEQ-WARM-CHECK | First Continue submitted after the 19 Dec deploy smooths only new frames (no "Continue smooths the whole cut" line, RIFE input ~81 + context) | waits | a new phone Continue | Smoothing scope is fixed at submission, so the 40 jobs queued before the deploy smooth the whole cut. Also check a trim or loop finishing pass cannot misalign the root-clip lead-in (count is not re-checked); [research](research/video_pathway.md) |
| VIDEO-13-KNOBS-TRIAL | GPU trial of non-default detail and deflicker values, to see their effect | waits | idle GPU | From PR 988; saving them in recipes folds into RECIPE-FINISHING-KEYS; [research](research/video_pathway.md) |
| COMPOSE-SCENE-RUN | Arm (a) of the two-step trial: person into background picture, then Animate-2 with the motion video (Rob 19 Dec: "Yes, queue it") | waits | app idle and closed | Design `qual/research/compose-scene-design.md`, runner `qual/compose-scene --run`, ~2.7-3.8 h GPU; keep worktree compose-scene. Port-8191 fallback (app open) not built; runner could use QUEUE-API; [research](research/video_pathway.md) |
| COMPOSE-SCENE-B | Design arm (b) Wan VACE and an Animate-2 replacement-mode control | waits | COMPOSE-SCENE-RUN rating | compose-scene-design.md; [research](research/video_pathway.md) |
| REF-PACK-PILOT | 12-still pose-controlled reference pack pilot (reference picked 19 Dec: grey hair, blue eyes), stills to To Rate | waits | app idle and closed | `qual/ref-pack/run_ref_pack.py --run`, ~15 min GPU; design `qual/research/ref-pack-design.md`; [research](research/video_pathway.md) |
| REF-PACK-SCREEN | Reference pack validation: per-region similarity (face >90%, body >80%, hands >70%) and the face-screen step; Rob's clothing mix | waits | REF-PACK-PILOT | Rob 19 Dec; mix in ref-pack-design.md. Nude stills only for AI-generated characters; [research](research/video_pathway.md) |
| REFPACK-UI | PC and phone controls for pose and identity units (PC ControlNet editor has only openpose/canny/depth; IP-Adapter FaceID/InstantID only via pack JSON; phone has none; OpenPose library has 6 pictures) Built so far: PC identity unit PR 1019, PC pose set PR 1021, phone halves PR 1026 (open); the rest is the REFPACK-* rows below | waits | REF-PACK-PILOT | Packages proposed in ref-pack-design.md; PC and phone together; [research](research/video_pathway.md) |
| COMFY-0482-HOME-CLEANUP | After the move: update the "pinned v0.38.0 runtime" messages in src/image_backends/comfy_image_readiness.py (~300, 350), seedvr2_upscale.py and the workflow_catalog.py comments; then Rob decides on deleting ManagedComfy v0.37.0 and v0.38.0, qual/video-01/kept and the 0.38.0 constraints file | waits | COMFY-0482-HOME; deleting is Rob's | PR 1012 session; [research](research/video_pathway.md) |
| COMFY-WARM-LIES-FOLLOWUP | Read why ComfyUI restarts while the warm claim says warm (18 Dec 04:54-08:03, ~215 full server starts, ~80 jobs x +85 s; the tracked pid is the venv launcher). After PR 1020 is deployed read the new "ComfyUI process exited", "serving process replaced" and "Warm hold ... is cold" lines in logs/stablenew.log.jsonl after the next long clip run; fix the cause if it is our code. Also wire the same serving-identity check into comfy_image_backend.py's claim/hold; check RAM headroom (23.5 GB free against the 20 GB floor on 18 Dec) and whether the readiness wait should extend while the owned tree is alive and loading (6 "did not become ready (process=alive, 180 s)" fails on 18 Dec) | waits | PR 1020 deploy and the next long clip run | From CLIP-ANALYSIS (qual/tmp/clip-analysis/report.md); [research](research/video_pathway.md) |
| STALL-BUNDLE-CHECK | After the PR 1018 deploy: clip jobs write no queue_runner_stall bundle during ComfyUI start-up and real stalls still do; a watchdog log line when ComfyUI restarts mid-run; the 'learned' phone section takes ~15 s per build (937 of 2,021 slow builds, CPU on the app) | waits | PR 1018 deploy | [research](research/video_pathway.md) |
| VIDEO-GAPS-CHECK | Confirm PR 1013 also trims the ~9 s gap fresh (non-Continue) clips have after RIFE | waits | PR 1013 deployed and a fresh clip | [research](research/video_pathway.md) |
| RIFE-OVERLAP | Run RIFE/encode while ComfyUI samples the next job (8-18 s per clip); needs a GPU A/B of at least 8 jobs per arm (spread ~14 s), design per the GPU A/B rules | waits | An idle-GPU slot; after VIDEO-GAPS-CHECK | From CLIP-ANALYSIS; [research](research/video_pathway.md) |
| LTX-AUDIO-KEEP | LTX audio only exists in ltx25_distilled_i2v_audio_v1 (experimental, licence check, "Show experimental"); the default picker uses the silent ltx25_distilled_i2v_v1, and any finishing step drops audio (clip_finishing.py:276-278 `-an`, comfy_finishing_stage.py:245 re-encodes without audio). Fix: mux the native SaveVideo audio back after finishing (`-map 0:a? -c:a aac`), audio option on phone and PC; then a GPU check with ffprobe and volumedetect | rob | Rob's yes to the licence and the trial | Lookup 19 Dec; [research](research/video_pathway.md) |
| VIDEO-PROMPT-FIXES-LEFT | Left by PR 1027: PC Make Video has no prompt-inheritance path (only the phone `_image_prompt` strips SDXL syntax), so check whether the PC needs one; phone Again and Continue sheets show no 'No effect on this engine' note because no engine is chosen there; per-picture `item_motion[].motion` is still capped at 300 by the gateway schema (a contract change); legacy `UnifiedPromptResolver` still joins SDXL pieces with spaces and does not dedupe the negative; `MAX_MOTION_IDEA_CHARS` stays 300 | ready |  | [research](research/video_pathway.md) |
| VIDEO-NAG-EVAL | Evaluate a CFG-1 negative method such as NAG on the 4-step A14B against TI2V and SVI (owner: negatives are needed); design per the GPU A/B rules; an own node is allowed | waits | An idle-GPU slot | Owner decision; [research](research/video_pathway.md) |
| PROMPT-RELAY-OWN-NODE | Keep writing our own timed-prompt node on the table (Rob 19 Dec) beside the kijai PromptRelay trial | waits | PROMPT-RELAY-TRIAL result | [research](research/video_pathway.md) |
| RECIPE-PROMPT-REWRITES-LEFT | Left of RECIPE-PROMPT-REWRITES (clip recipes and SDXL texts are done): the Heroe13 preset 'neg: ' text (repo presets/, needs a PR); Blowjob final split into two; the two empty recipes (Head, Striptease continue) and the duplicate 'Head' name; 'naked' in the global positive is kept (Rob's call). The recipe data is Rob's | rob | Rob's go on each | Backups qual/tmp/recipe-edit/ (before.json, after.json, backup-sdxl-20261219); [research](research/video_pathway.md) |
| COMFY-0482-CONT-SEGMENT | PR 1015 leaves the 0.48.2 Animate continuation segment experimental; long follows opt in without a warning. Validate and approve it, or add a warning line to the long-follow summary | waits | An idle-GPU slot for the validation | From PR 1015; [research](research/video_pathway.md) |
| CHAR-VIEWS-TEST | 24-clip blind test of start-from-view clips: collect (`tools.qualification.char_views.clips --collect`), look at every clip, build and register the blind sitting | waits | Batch charviews-a7c23dd223cb in the app's idle inbox runs when the queue is empty | Harness PR 1055, read-back PR 1061; qual/reports/char-views/report.md; [research](research/video_pathway.md) |
| CHAR-VIEWS-1 | Character view record and service (= first part of CHAR-LIB CL-1). Owner answers 20 Dec: the app keeps its own copies of up to 4 approved pictures per character; one look (clothes, hair) per pack | waits | CHAR-VIEWS-TEST (run the 24-clip test first, queue paused, after LORA-ID-07 training) | CHAR-VIEWS design; [research](research/video_pathway.md) |
| CHAR-VIEWS-2 | Start a clip from an approved view | waits | CHAR-VIEWS-1 | CHAR-VIEWS design; [research](research/video_pathway.md) |
| CHAR-VIEWS-3 | Characters screen and To Rate approval of views, PC and phone | waits | CHAR-VIEWS-1 | CHAR-VIEWS design; [research](research/video_pathway.md) |
| CHAR-VIEWS-4 | Storyboard shots from views | waits | CHAR-VIEWS-TEST passing | CHAR-VIEWS design; [research](research/video_pathway.md) |
| CHAR-VIEWS-SCENE | Put an approved view in a scene (edit a view into a setting, Rob approves) | waits | COMPOSE-SCENE-RUN rating | CHAR-VIEWS design; [research](research/video_pathway.md) |
| VIDEO-10A-PICKER-REST | PC picker from the library for drag clips, and a REVIEW_GATEWAY "Clip forms" section | waits | REVIEW-GATEWAY-CONDENSE (doc room) | Left by PR 1049; [research](research/video_pathway.md) |
| PHONE-DRAG-DRAW | Draw a cut-out and path on a picture on the phone; the PC makes the drag video and mask with src/video/drag_video_maker.py (no upload needed) | waits | PHONE-UPLOAD-GATEWAY | docs/roadmap/research/phone_upload.md; [research](research/phone_redesign.md) |
| PHONE-NEG-NOTE | The phone's Again and Continue sheets say "No effect on this engine" beside the negative box for CFG 1 engines, as Make Video does | ready |  | Left by PR 1027; [research](research/video_pathway.md) |
| RESOLVER-JOIN-CHECK | UnifiedPromptResolver.resolve (src/pipeline/resolution_layer.py:569) joins positive parts with spaces while pack prompts use commas: find its callers, align or retire it | ready |  | Left by PR 1027; [research](research/video_pathway.md) |
| VIDEO-LORA-LTX25-PHONE | Phone picker for the LTX LoRA slot: schema members, gateway feature flag, engines_section, clips.py, JS control (clip_ltx_lora.py written, not wired) | ready | VIDEO-LORA-LTX25 merged (PR 1073) | Brief qual/tmp/briefs/video-lora-ltx25-phone.md; [research](research/video_pathway.md) |
| VIDEO-LORA-LTX25-CARRY | Keep the LTX LoRA across Continue, Again, sequences and recipes; one cached LoRA resolver so preview and build do not refresh the registry twice | waits | VIDEO-LORA-LTX25-PHONE | Left by VIDEO-LORA-LTX25; [research](research/video_pathway.md) |
| VIDEO-LORA-LTX25-GPU-CHECK | With and without one LTX-2.5 LoRA, same seed (steps in docs/work_packages/VIDEO-LORA-LTX25_ltx25_lora.md); test files are in the Lora folder (see LORA-TEST-SET in Closed); needs a GPU slot | ready | An idle-GPU slot | After PR 1073; [research](research/video_pathway.md) |
| LTX25-LORA-BACKSLASH | `unlisted_ltx_lora_files` (src/video/ltx25_loras.py ~368) compares names exactly: if Windows ComfyUI lists a subfolder LoRA as `sub\style.safetensors`, it is refused at dispatch (the helper-LoRA check too). Check on the first GPU run | waits | VIDEO-LORA-LTX25-GPU-CHECK | PR 1073 review; [research](research/video_pathway.md) |
| LTX25-TURBO-DISTILL | The LTX-2.5 turbo distill LoRAs (r128 2.6 GB, recommended start; r256 5.1 GB) change the recipe (few steps, CFG about 1): test r128 at its steps and CFG against the normal LTX recipe for time, VRAM and a blind sitting; r256 only if r128 looks weak and VRAM allows | waits | An idle-GPU slot (PR 1073 merged) | Files are in the Lora folder; [research](research/video_pathway.md) |

## 64 GB plan and GPU runs

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| LIMITS-DIRECT-TRIALS | The GPU trials PIN-A14B, KEEPWARM-TI2V and LTX-CW: `python -m tools.qualification.limits_item5 --run-direct --plan-digest D --bindings FILE --attest-ltx-licence` (code in PR 912). Owner said run all three on 20 Dec, with PIN-A14B re-measured on 64 GB | ready | An idle GPU | [plan](research/video_64gb.md) |
| LTX-LICENCE | CANDIDATE, not legal advice, verify: LTX-2.5 is free under USD 10M revenue; its use policy bars sexually explicit content with no private-use exception; derivatives carry the same licence. The LTX-CW trial of LIMITS-DIRECT-TRIALS needs only Rob's confirmation that its still and prompt are not explicit (then `--attest-ltx-licence`) | held | Rob's confirmation | [plan](research/video_64gb.md) |
| LIMITS-REPORT | After the trials and the inbox arms: run `--report` and decide the proposed limit changes (pinned memory, TI2V keep-warm 120, V34 LTX floor) | waits | LIMITS-DIRECT-TRIALS and the inbox arms | [plan](research/video_64gb.md) |
| V64-IMAGE-LIMITS | Figures for the I8 and Q8 image limits | rob | Rob saving Custom recipes for ideogram4, qwen20, qwen21 and qwen21_turbo | [plan](research/video_64gb.md) |
| V64-CHAR-LORA | Character LoRA pilot (about 50 GB of downloads, 5 to 8 GPU hours) Retry note (19 December): 384x512x9 with block swap 25 and cpu-offload checkpointing trains (11.7 s/step, commit 99.7%); try 384x512x17 or 448x576x9 at swap 25 to 30 before a full run (`qual/v64-char-lora/retry-1219.md`). Rob 19 Dec: "Yes, both" -> train on the 28 clean clips only (dataset-a). The 20-step trial 384x512x17 passed with the app closed (20/20, ~17.0 s/step, `qual/v64-char-lora/train_test_1219b*`; script train_clips.ps1 plus `--gradient_checkpointing_cpu_offload`, swap 25). A full 720-step run is ~3.4 h GPU | waits | A quiet GPU window of ~3.4 h with the app closed | [plan](research/video_64gb.md) |
| V64-LORA-CLIPS | Train the character LoRA on about 40 short A14B clips of woman A, trigger `v64a`, with the "keep build" wording. Rob chose clips because I2V learns nothing from stills (musubi uses the still as both start picture and target). Same pilot as V64-CHAR-LORA, not a second one | rob | Rob decides on a local musubi patch and on the 10 face-screen-failed clips. The overnight clip LoRA trained nothing (musubi f8a1b037: block swap plus gradient checkpointing errors 'on cpu' at 384x512; 448x576 stalls at 99.5% commit); the GPU retry goes to the back of the queue (hand-over `qual/v64-char-lora/handover-clips-train.md`). Check first whether LORA-ID-07 (training on the 28 screened clips) supersedes this row before asking Rob again | [plan](research/video_64gb.md) |
| V64-LORA-LIBRARY | Import your own LoRAs into the helper slots | rob | Rob's ratings of HELPER-SCREEN b and c | [plan](research/video_64gb.md) |
| V64-MOTION-V14 | A14B at 6 steps and one 161-frame clip, in one rating | waits | An idle-GPU slot on the PC | [plan](research/video_64gb.md) |
| GPU-ANIMATE-LONG | Animate-2 past 121 frames | waits | A package to build it; none is written | [record](../work_packages/ANIM-LONG_follow_whole_driver.md) |
| VIDEO-09B-LORA-ARM | The face detailer run's third arm: detailer on plus the character LoRA | waits | V64-CHAR-LORA trained | [research](research/video_64gb.md) |
| V64-LORA-VIDEO | Candidate, verify first: a Wan 2.2 character LoRA via musubi-tuner on the I2V low-noise expert, trained on 20 to 40 short clips (I2V cannot learn from stills); fp16 experts, about 50 GB | held | Verify; Rob | [research](research/video_64gb.md) |
| CLIP-SCORING | Candidate, verify first: backtest scorers on clips Rob rated; ArcFace face match (check the buffalo_l licence), DWPose pose checks on CPU | held | Verify | [research](research/video_pathway.md) |
| REFPACK-PILOT-2 | Rob dropped all 12 ref-pack stills (face lost). Causes: full-body framing gives a ~35x60 px head; ADetailer (denoise 0.4, no identity unit) repaints the face; FaceID Plus v2 sent without its LoRA; OpenPose 1.0 over the full schedule with all 18 face points at 60/90 degrees. Fix: head-and-shoulders or waist-up 1024x1024 for the angle set, FaceID LoRA at weight 0.9-1.0, ADetailer off or with a FaceID unit at denoise 0.25 or less, OpenPose strength 0.6 ending at 0.7 and drop the far-side face points, a face-size check before rating; make the app's ref-pack add the FaceID LoRA (grep finds none in src/) | waits | App idle and closed; supersedes REF-PACK-PILOT | Pilot result; [research](research/video_pathway.md) |
| REFPACK-FACE-SCREEN | ArcFace identity score in Review and To Rate, flag only: the measuring stick for every identity option (SVI Pro gate 2, ref-pack, compose-scene, LoRA); do it first. Check the buffalo_l licence | ready | A free slot. LORA-ID-01A/01B do the scoring; this row is the in-app flag (Rob: "I do want it."). Flag only: the blind sitting is the identity verdict, ident_score never passes or fails | From CLIP-ANALYSIS; PC and phone together; [research](research/video_pathway.md) |
| REFPACK-PACK-TEMPLATE | A Reference pack template with captions from row data | waits | REFPACK-PILOT-2 validating the method | ref-pack-design.md section 4; PC and phone together; [research](research/video_pathway.md) |
| REFPACK-ANGLE-EDIT | A Qwen-Image-Edit turn-to-profile job | waits | REFPACK-PILOT-2 | ref-pack-design.md section 4; PC and phone together; [research](research/video_pathway.md) |
| REFPACK-EXPORT | Export kept pictures and captions as a LoRA dataset | waits | REFPACK-PILOT-2 | ref-pack-design.md section 4; PC and phone together; [research](research/video_pathway.md) |
| REFPACK-MOTION-LIB | A motion library for the character pack | waits | The skeleton-driver trial | ref-pack-design.md section 4; PC and phone together; [research](research/video_pathway.md) |
| REFPACK-NEW-CHARACTER | A "new character" start: text-to-image candidates, Rob picks the reference (Rob 19 Dec: experiment with several characters to train as character LoRAs without one-off setups) | waits | REFPACK-PILOT-2 | From CHARACTER-PACK in the ref-pack design; PC and phone together; [research](research/video_pathway.md) |
| FACE-QUALITY-2 | FACE-QUALITY step 2 and 3 (step 1 is PR 1014, the sclera-colour screen, backtest at 0.35: 5 of 39 eye/face Deletes, 0.8% of Keeps): AI review on face crops for artifacts and bad faces (GPU worker), show the flag on phone and PC, hook into screen_clips.py and REF-PACK-SCREEN; plus a Rob-labelled coloured-sclera set to measure recall | waits | Rob's labelled set (run packs with ADetailer off and delete eye/face pictures with the reason) | docs/work_packages/FACE-QUALITY_check.md; [research](research/video_pathway.md) |
| FACE-ADETAILER-AUTO | Rob 19 Dec: the auto face fix identifies bad faces, selects them for an ADetailer run, scores them again, perhaps tells minimal/moderate/severe re-work and sets the ADetailer settings per image. Steps: (1) Rob's labelled set; (2) FACE-QUALITY-2 scored against it; (3) an opt-in "ADetailer only when the face check flags" stage with a re-score, phone and PC, default unchanged; (4) a GPU sweep of ADetailer denoise and steps per severity, Rob rates in To Rate; (5) severity tiers set ADetailer settings per image | waits | FACE-QUALITY-2 | [research](research/video_pathway.md) |
| LORA-ID-06 | SDXL character LoRA trained; blind checkpoint pick | rob | Sitting lora-id-06-woman-a answered: unblind with reports/lora-id-06/sitting/lora-id-06-woman-a.key.json; gate 10 of 12 Yes for an arm | qual/tmp/lora-id-work-packages.md; [plan](research/video_64gb.md) |
| LORA-ID-07 | Wan clip pilot: train the character LoRA on the 28 screened clips (~4 h GPU, app closed) | waits | A GPU window after CHAR-VIEWS-TEST stills, no gates running, queue paused, app closed (session lora-id-07 ready) | qual/tmp/lora-id-work-packages.md; [plan](research/video_64gb.md) |
| LORA-ID-05-SMOKE | Trainer GPU smoke test (20 steps, 8 pictures) | waits | App closed; superseded if LORA-ID-06 ran on the same trainer | qual/reports/lora-id-05/README.md; [plan](research/video_64gb.md) |
| LORA-ID-04-LEFT | Re-render short swim shots with closer framing; a "behind" bucket in the data-set export (src/characters/dataset); 19 borderline stills kept for a second sitting | waits | CHAR-TRAIN-3B decides the planner side | Left by LORA-ID-04; [plan](research/video_64gb.md) |
| LORA-ID-08 | The character LoRA follows the face pass (wave 4: 08, 09 held, 10) | rob | Rob approves wave 4; LORA-ID-06 gate | qual/tmp/lora-id-work-packages.md; [plan](research/video_64gb.md) |
| IDENT-SCREEN-VRAM-PROBE | The ident_screen harness GPU-memory probe (Sampler) recorded 0 MiB in REFPACK-PILOT-3 | ready |  | REFPACK-PILOT-3; [plan](research/video_64gb.md) |
| IMG-IDEOGRAM46-CHECK | GPU check of Ideogram 4.6 dev int8 in the app (steps 2-6 of docs/work_packages/IMG-IDEOGRAM46_comfy_text_to_image.md), and see it in the phone's model list | waits | A GPU slot with real app jobs | PR 1071 deployed 20 Dec; [plan](research/video_64gb.md) |
| IMG-IDEOGRAM46-EDIT | Single-reference picture edit with Ideogram 4.6 (graph `edit` in qual/reports/ideogram-46/trial.py, optional Ideogram46Snapback), PC and phone | waits | IMG-IDEOGRAM46-CHECK | After PR 1071; [plan](research/video_64gb.md) |
| IMG-IDEOGRAM46-LORA | Check whether Ideogram 4 LoRAs load on 4.6; add a LoRA slot if they do | waits | IMG-IDEOGRAM46-CHECK | After PRs 1068, 1071; [plan](research/video_64gb.md) |
| IMG-IDEOGRAM46-SIZES | More output sizes for 4.6 (offers 1024², 896x1152, 1152x896, 1536² now) | held | Only if Rob wants more | After PR 1071; [plan](research/video_64gb.md) |
| IMG-LORA-GPU-CHECKS | Same seed with and without one LoRA per newly enabled model: Z-Image FP8 and full, FLUX.1 dev and schnell, Qwen 20B / 2.1 / 2.1 Turbo, Ideogram 4 (script qual/reports/img-lora-ideogram4/gpu_check.py, never run) | ready | An idle-GPU slot (test files landed 20 Dec, see LORA-TEST-SET in Closed; no Z-Image or Ideogram 4 file among them) | PRs 1064, 1067, 1068; [plan](research/video_64gb.md) |
| IMG-LORA-PHONE-LOOK | Look at the phone's Create screen for LoRAs (menus, hidden ones with the reason) | ready |  | Left by IMG-LORA-FAMILIES; [plan](research/video_64gb.md) |
| IMG-LORA-FAMILY-GAP | With a hand-set FLUX.1 or Z-Image profile and a checkpoint whose family cannot be read, a pack's unfitting LoRA is not caught before queueing; skip the check only when the pack's adaptation record says the target was adapted | ready |  | Left by IMG-LORA-FAMILIES; [plan](research/video_64gb.md) |
| LORA-BASE-MODEL-CHECKPOINTS | After PR 1080 a checkpoint with an unrecognised base_model header shows 'unknown' instead of the filename hint: check the live library for any that changed | ready |  | PR 1080; [research](research/video_64gb.md) |
| IMG-KLEIN9B-GGUF | Klein 9B GGUF Q8/Q6 trial (fp8 was ~80 s/picture vs 4B ~4 s with no quality gain, no profile) | held | Needs the ComfyUI-GGUF node install (Rob) | qual/reports/klein-9b/REPORT.md; [plan](research/video_64gb.md) |
| ZIMAGE-RETEST-64GB | About 10 Z-Image plus face ADetailer jobs back to back and a clean-shutdown check on 64 GB; a pass closes the October qualification (STATUS hold line) and frees AUDIT-16B option B (owner said yes 20 Dec) | waits | LORA-ID-07 | Owner 20 Dec; [research](research/video_64gb.md) |
| KLEIN-COMFY-PARITY | Run the Klein parity harness (tools/qualification/klein_comfy/: 8 people-free prompts, same seeds, blind A/B; pass: Comfy not worse on 6 of 8); then the NAG and face-pass arms. Forge stays the fallback | waits | An idle-GPU slot | PR 1084; [research](research/video_64gb.md) |
| KLEIN-COMFY-2 | NAG negatives arm on Comfy Klein (`NAGuidance` is native in Comfy 0.48.2, no install), blind on/off sitting | waits | KLEIN-COMFY-PARITY | PR 1084 findings; [research](research/video_64gb.md) |
| KLEIN-COMFY-3 | Face pass on Comfy Klein via the core MediaPipe face nodes plus StableNewFaceTrackCrop and FacePaste (check single-picture use), blind on/off sitting | waits | KLEIN-COMFY-PARITY | PR 1084 findings; [research](research/video_64gb.md) |
| CNET-SDXL-QUAL-RUN | Run the SDXL Canny and Depth harness: `--plan`, then `--submit` (24 jobs in its own managed Forge, app closed), `--collect`, `--build-sitting --register`, `--verdict` | waits | An idle-GPU slot, app closed | PR 1083; docs/work_packages/CNET-SDXL-QUAL_canny_depth.md; [research](research/video_64gb.md) |
| CNET-SDXL-INBOX-INTENT | Optional: the batch inbox has no ControlNet intent, so outside tools cannot queue ControlNet jobs to the live app | held | Only if Rob wants it | PR 1083; [research](research/video_64gb.md) |
| CAT-RUN-1 | Settings-only model tests, group 1: 10 tests through the batch inbox on approved models (negative prompts, long prompt, native 2K, layout control, smoothing). Two need a saved recipe first (Klein Base 9B, FLUX.1 schnell) | waits | MATRIX-M3, so results land in the matrix; then an idle GPU slot | [run list](research/settings_only_tests.md) |
| CAT-RUN-2 | Group 2: 11 tests of experimental video workflows through an eval suite, ending in blind sittings where eyes are needed | waits | MATRIX-M3, as CAT-RUN-1; then an idle GPU slot | [run list](research/settings_only_tests.md) |
| CAT-RUN-3 | Group 3: 13 tests left with a harness already in the repo (LoRA checks, Ideogram 4.6, Qwen-Edit 2511, 720p clips); overlaps IMG-LORA-GPU-CHECKS, so run those together | rob | Rob names or approves LoRA files for FLUX.1, Qwen-Image and Qwen-Image 2.1 | [run list](research/settings_only_tests.md) |
| CAT-RUN-4 | Group 4: 14 tests Rob starts or rates in the app (masked edits, SVD, LTX-2.5 clips with sound, smoothing or two shots, the VIDEO-06B sitting) | rob | Rob at the PC | [run list](research/settings_only_tests.md) |
| CAT-RUN-5 | Group 5: 15 video tests that need new job fields (SeedVR2, continue, helper LoRA); add an Align Motion field to that package | waits | MATRIX-M4 | [run list](research/settings_only_tests.md) |
| CAT-RUN-6 | Group 6: 13 tests the app's own model profile refuses today; each needs a new profile or workflow version | rob | Rob chooses which profiles are worth it | [run list](research/settings_only_tests.md) |

## Repository audit

Rules, lanes and overlaps: [packages-audit.md](packages-audit.md).

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| AUDIT-15B | Pull requests run affected tests only | waits | AUDIT-15A, two weeks of its reports, then Rob's answers | [prompt](packages-audit.md) |
| AUDIT-16-ANSWERS | Close the LTX-2.5 evaluation? Retire gpu_batch_1208 on the STATUS.md record? | rob | LTX-2.5 stays open, still being evaluated (Rob, 14 December); gpu_batch_1208 not answered, so kept (left by AUDIT-16A) | [research](research/repo_audit.md) |
| AUDIT-16B | Retire one more test-harness family | rob | Rob releasing a family: Z-Image October, GUI port, or Animate-2 September. Owner on 20 Dec: none yet. ZIMAGE-RETEST-64GB would free option B | [prompt](packages-audit.md) |
| AUDIT-17 | Removal rule for phone feature flags | ready | Owner answers recorded under the prompt (PHONE-UX-29 merged) | [prompt](packages-audit.md) |
| AUDIT-18B | Status by area in small files | ready | Owner answers recorded under the prompt | [prompt](packages-audit.md) |
| AUDIT-19B | Recipe skill for a phone control | ready | PHONE-UX-13 and 29 merged | [prompt](packages-audit.md) |
| AUDIT-22C | Accept a range of AI worker versions | ready | Owner answers recorded under the prompt | [prompt](packages-audit.md) |
| AUDIT-22D-PHONE | The shared next-test list on the phone (the PC half is PR 865) | rob | Rob's OK of the phone table | [research](research/repo_audit.md) |
| AUDIT-26 | Two shared state modules move to a leaf package | ready | Runs with no other package open; Rob reviews | [prompt](packages-audit.md) |
| AUDIT-29B | The txt2img, img2img, upscale and SVD stages in their own modules | ready | Rob reviews (may merge when green, 13 Dec) | [prompt](packages-audit.md) |
| AUDIT-29C | ADetailer in its own module | waits | AUDIT-29B; Rob reviews | [prompt](packages-audit.md) |
| AUDIT-27 | One typed video intent for the PC tab, the phone and batches | held | Not picked on 13 December; AUDIT-28 helps it | [research](research/repo_audit.md) |
| AUDIT-30 | Untangle and retire the Operator Site | held | Not picked on 13 December | [research](research/repo_audit.md) |
| AUDIT-31 | The remote worker as the only AI provider | held | Not picked; reverses an earlier decision | [research](research/repo_audit.md) |
| CODE-HEALTH-7 | The AppController sidebar contract (slice 7) | held | Approved for later on 28 November | [plan](../work_packages/CODE-HEALTH_appcontroller_executor_review.md) |
| AUDIT-20C-RECORD | After the first rated capability batch: run `python -m tools.qualification.system840 record-batch`, commit the ledger change, name the command in the batch inbox runbook (left by PR 886) | waits | A rated capability batch (the gateway was deployed on 16 December) | [research](research/repo_audit.md) |
| CI-FLAKE-TREE-KILL | `test_managed_process.py::test_run_bounded_timeout_kills_the_whole_process_tree` flaked once on hosted windows-shard (2) (PR 921, "assert False is True") | waits | A second sighting | [research](research/repo_audit.md) |
| CI-CENSUS-XDIST | Trial `pytest-xdist -n 4 --dist loadfile` per census shard on the 4-vCPU runner; owner decision, because `run_pr_gate.py` documents shared ports, files and process state in this suite | rob | Rob's decision | PR 1077; [research](research/repo_audit.md) |
| CI-CENSUS-SLOW-TESTS | Speed up test_operator_journey_gui (153 s), test_cont3_svi_ref (83 s) and test_char_lib_cls1 (70 s) without dropping coverage | ready |  | PR 1077; [research](research/repo_audit.md) |
| CI-CENSUS-TIMINGS-AUTO | Re-run `census_shards.py refresh-timings` on a schedule (212 files had gone unmeasured) | ready |  | PR 1077; [research](research/repo_audit.md) |
| LOCAL-GATE-SPEED | `run_pr_gate --parity` runs affected tests serially in one process: on the PC beside other gates and GPU training it is about 6x slower than hosted (PR 1073: 205 files, about 926 s hosted, about 100 min local). Options: a time budget in affected_tests (direct tests only past N s), local xdist for non-GUI folders. Dropping --parity from the package rules is done (20 Dec) | ready |  | PRs 1073, 1081; [research](research/repo_audit.md) |
| TEST-REFUSED-TOKEN-FLAKE | tests/app/test_queue_control_api.py::test_refused_without_or_with_wrong_token hit WinError 10053 once under load | waits | A second sighting | PR 1079; [research](research/repo_audit.md) |
| PHONE-E2E-INSTALLABLE-FLAKE | tests/phone_e2e/test_installable.py::test_a_new_version_is_offered_never_forced_and_reload_activates_it failed on PRs 1083, 1084 and 1076 (non-phone PRs too): a version-attribute assertion; fix or stabilise (21 Dec) | ready |  | Hosted CI; [research](research/repo_audit.md) |
| DOCS-PRUNE-TIMINGS | `TESTING_AND_CI.md` should mention `census_shards.py prune-timings` (PR 909) | waits | The doc being condensed below its size cap | [research](research/repo_audit.md) |
| TESTING-DOC-NO-PC-LOAD | Trim `TESTING_AND_CI.md` (over budget: 38,560 against 38,293), keep the cap, then add the no-PC-load line (owner chose this 20 Dec; PR 965 note) | ready |  | [research](research/repo_audit.md) |
| AUDIT-23C | Re-tune the 1.5 s / 0.75 s startup scan gaps; maybe defer the video-eval catalog and photo/OpenPose listing too | waits | PC-STARTUP numbers | From PR 998; [research](research/repo_audit.md) |
| CI-FLAKY-PREVIEW-CACHE-2 | Find which wait fails on Linux and check `now - ctime` in `_stable` (src/app/site_output_library.py) | waits | a repeat shard-4 failure | From PR 985; [research](research/repo_audit.md) |
| EVENT-LOG-LOCK-POLICY | The production event-log writer gives up after 2 s (`events._WRITER_LOCK_TIMEOUT_S`) and loses the record. Owner chose: retry 3 times (about 6 s in all), then keep the record in memory and write it with the next one | ready |  | From PR 986; [research](research/repo_audit.md) |
| AUDIT-25-DISPATCH | Dispatch coverage_weekly.yml once to confirm it runs on hosted CI (not run yet); branch coverage and a trend or baseline are out of scope on purpose | ready |  | Left by AUDIT-25 (PR 1008); [research](research/repo_audit.md) |
| REVIEW-GATEWAY-CONDENSE | REVIEW_GATEWAY.md is frozen over its size cap (244,110 bytes after slice 1 against 40,000). Slice 1 (sections 1-14, PR 1075) is merged. Left: slices 2 to 5 (sections 15-27, 28-40, 41-50, 51-65), then step 5, an owner decision: split into per-feature docs (a total_budget change) or a pass that replaces facts with code pointers | ready | Step 5 waits on Rob's choice | Docs; PR 1075 body has the plan; [research](research/phone_redesign.md) |
| TK-MENU-TEARDOWN-RECHECK | Re-check the Tk 'No more menus can be allocated' error on a full-suite run (the panel-destroy fixture of PR 1011 is the probable fix, not shown) | waits | A full CI or suite run after PR 1011 | [research](research/repo_audit.md) |
| TEST-PACKS-CACHE-FIXTURE | test_app_controller_packs.py::test_find_pack_by_id_falls_back_to_disk_when_visible_cache_is_stale errors at fixture setup on the PC (older than PR 1027) | waits | Whether hosted CI passes it | Orchestrator check 19 Dec; [research](research/repo_audit.md) |
| TEST-VL220-MEMORY | tests/tools/test_ai_vl220_invocation.py: 1-2 tests fail locally with process_memory_unreadable | waits | A check on main | Seen in PRs 1015, 1054; [research](research/repo_audit.md) |
| TEST-KLEIN-TEMPDIR | test_sdxl_reprocess_receives_no_klein_profile_and_still_runs failed once in the gate (WinError 145, temp dir not empty at njr_queue_harness cleanup) | waits | A second sighting | PR 1032; [research](research/repo_audit.md) |
| TEST-JOURNEY-CLEANUP-FLAKE | test_operator_journey_harness.py::test_cleanup_only_stops_journey_owned_resources timed out once (unrelated.wait 5 s after kill) | waits | A second sighting | ci-speed-3 gate, 20 Dec; [research](research/repo_audit.md) |
| CI-VIDEO-ADAPTER-FLAKE | test_video_adapter_contract.py::test_validation_is_deterministic_read_only_and_share_independent patches builtins.open, os.stat and Path.exists until teardown, so a failure crashes pytest (INTERNAL) and the whole shard; patch inside `monkeypatch.context()` | waits | Codex (owns VIDEO-ADAPT): tell Codex | PR 1063 shard 1; [research](research/repo_audit.md) |
| TOKEN-STARTUP-3 | After a few packages, compare context at first edit with 97k-155k to see whether the lookup read-list line saves; outline script later | waits | A few packages on the new briefs | qual/reports/token-startup-3/report.md; [research](research/repo_audit.md) |
| DOC-CHAR-TRAIN-STATUS | Section 0 of the character embedding workflow doc says what the Character Training tab does since PR 1058 | ready |  | Section 0 of docs/Subsystems/Training/Character_Embedding_Workflow_v2.6.md: tab lists characters and six steps, no HOLD label, Training says "not available yet", the old trainer form is gone; [research](research/repo_audit.md) |
| DIFFUSERS-WAIT-COMFY-SCRIPTS | Switch the Ideogram LoRA check script to `prepare_for_waiting` with wait_seconds about 180 and add the runbook line | ready |  | PR 1078; [research](research/video_64gb.md) |

## Phone redesign

Shared rules, and the packages to split first: [packages-phone.md](packages-phone.md).

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| PHONE-UX-08-CHECK | Try the last-decision bar on Rob's phone (room for the reason chips beside the note box at his width). Known from reading: a reason tapped after the hold has ended re-sends the decision, and its Undo takes back only that reason | rob | Rob on his phone; the gateway deploy of 7bd48cc5 (16 December) carries PR 907 | [research](research/phone_redesign.md) |
| PHONE-UX-21 | Open from saved lists with one start-up call | ready | Split plan `qual/phone-ux-split-plan.md`: 21A (PR 968) and 21B (PR 978) merged; 21C left (feature set-up calls behind the first paint; also drop the 13 repeated `/api/session` reads on a warm open, noted on PR 968) | [prompt](packages-phone.md) |
| PHONE-UX-24 | Offline review of a downloaded run | ready | Rob reviews (PHONE-UX-23 merged, PR 1063) | [prompt](packages-phone.md) |
| PHONE-UX-30 | An as-built page per screen | waits | The other phone packages; Rob reviews | [prompt](packages-phone.md) |
| PHONE-UX-31 | Pick the keepers: a four-up screen | ready | Built off by default (owner said build it) | [prompt](packages-phone.md) |
| PHONE-UX-32 | Notifications, design only | ready | | [prompt](packages-phone.md) |
| PHONE-UX-16B | Move the remaining hard-coded phone strings (about 2,000 in 119 static files) into the labels file, splitting `labels.js` by feature first (300-line core cap); several feature-folder packages | ready | No prompt written | [research](research/phone_redesign.md) |
| PHONE-UX-16-GUARD-2 | The vocabulary guard still misses multi-line `plural()` calls and the `countOf` / `countText` helpers (left by PR 961) | ready | No prompt written | [research](research/phone_redesign.md) |
| MAGREF-SITTING | No rating task was ever made for the MAGREF clips; find out whether one should exist (VIDEO-07B notes a 17 Dec sitting) | ready |  | Lookup; [research](research/video_pathway.md) |
| PHONE-UX-17A-PICTURES | A pictures-only review stream so Review home's Pictures filter can come back (needs `core/store.js` or triage) (left by PR 966) | ready | No prompt written | [research](research/phone_redesign.md) |
| PHONE-LOADER-NARROW | The phone's first screen still loads about 22 of 30 features: narrow the `form.tools` and `item.tools` slot asks so more stay on demand | ready |  | PR 1076; [research](research/phone_redesign.md) |
| PHONE-LOADER-MANIFEST-FRAGILE | `static_files.describe_features` reads fills and `on` from feature.js by regex only: a `bus.on` or `contribute` in a sub-module or through a variable is missed silently. Add a check test, or declare them explicitly | ready |  | PR 1076 review; [research](research/phone_redesign.md) |
| PHONE-UX-09A-NITS | No right swipe on non-held lane items (Mark done stays a button); the lane strip duplicate stays later (owner 20 Dec) (left by PR 980) | ready |  | [research](research/phone_redesign.md) |
| PHONE-UNDO-WORDS | The PC strip now says "Undo rating" and "Undo decision" (PR 973); the phone decision bar has no Undo text yet: align the wording when the phone gets one | waits | The phone decision bar getting an Undo text | [research](research/phone_redesign.md) |
| PHONE-NOTIFY | Web Push from the gateway (NOTIFY-BOUNDARY, NOTIFY-GATEWAY, NOTIFY-PHONE of the PHONE-UX-32 decision paper; move that paper into docs/roadmap/research). Owner chose design A on 20 Dec: the gateway sends, VAPID, fixed codes, no content. Events: Needs you, Run finished, Job failed or stalled, PC went offline, and the queue finished and quiet for over 5 minutes (not a stall or failure; tells him the GPU is free). Quiet hours 22:00 to 05:00 with a morning summary at 05:00 | ready |  | [research](research/phone_redesign.md) |
| PHONE-E2E-LOCAL | A separate test-only venv with Playwright and Chromium (about 300 MB), not the app venv, so package sessions can run phone e2e locally; then the brief rules name it | rob | Rob installs it at the PC (owner chose this 20 Dec) | [research](research/phone_redesign.md) |
| PC-LAST-DECISION-LOOKS | PC strip matches the phone: lane word, clip-frame thumbnail and the held-decision countdown (owner said yes 20 Dec) | ready |  | [research](research/phone_redesign.md) |
| PHONE-UX-09B-CHECK | Refresh compare, stage-pair and clip-group screen pictures from PR 992's CI artifact; real-phone check of tray scroll, 44 px taps, swipe-to-flip, 75% picture share (To Rate) | rob | Rob's phone check | From PR 992; [research](research/phone_redesign.md) |
| LEARNED-LEFTOVERS | Left by LEARNED-1, 2 and 3-4 (PRs 1016, 1017, 1024): per-experiment Close as abandoned on the PC; reconcile the dry-run count 26 against the analysis 35; read-only check of find_starts on the live jobs DB and ledger (mode=ro); log gateway-side choice_unavailable refusals before the PC handler; PC 'Rate it' on finish_or_close; REVIEW_GATEWAY.md 'Learned' sections (close experiments, test start pictures, Restore, Got it, PC Test it) once condensed | waits | REVIEW-GATEWAY-CONDENSE (running 20 Dec) for the doc part | [research](research/phone_redesign.md) |
| LEARNED-GATEWAY-DEPLOY | Gateway deploy so the phone's Restore works (LEARNED-3-4, PR 1024) | rob | Rob's yes | [research](research/phone_redesign.md) |
| PHONE-UPLOAD-GATEWAY | Phone-to-PC upload: the gateway route with phone-session auth and caps (package 1 of docs/roadmap/research/phone_upload.md section 8). Owner answers 20 Dec: uploads kept 7 days unencrypted on the gateway; shown in Review in their own phone_uploads section; the upload channel first, PHONE-DRAG-DRAW next as its own package | ready |  | PR 1046; [research](research/phone_redesign.md) |
| PHONE-UPLOAD-PC-PULL | The PC pulls uploads and checks them (package 3) | waits | PHONE-UPLOAD-GATEWAY | PR 1046; [research](research/phone_redesign.md) |
| PHONE-UPLOAD-PAGE | The phone upload page (package 4) | waits | PHONE-UPLOAD-GATEWAY | PR 1046; [research](research/phone_redesign.md) |
| PHONE-UPLOAD-PC-CHECK-LEFT | Prove ComfyUI reads the lossless mask; decide Display P3 to sRGB; 10-bit HDR to 8-bit without tone mapping; package 3 sends MOV as video/quicktime | waits | PHONE-UPLOAD-PC-PULL | Left by PR 1057; [research](research/phone_redesign.md) |
| PHONE-RECENT-CLIPS | A clip request (make, continue, again) sent with the PC there is not listed in Create > Recent: a core bus topic for an admitted flow (core/flow.js, core/bus.js) | ready |  | Left by PR 1047; [research](research/phone_redesign.md) |
| PHONE-UX-26-LEFT | Data saver note in Settings should say clips do not start by themselves; rating-task grids still load full pictures; a clip without a phone version uses the original; the movement viewer preloads; changed-bytes clips get no phone version and some are converted twice | ready |  | Left by PRs 1050, 1056; [research](research/phone_redesign.md) |
| PHONE-UX-23-CHECK | On a real Android phone, Background Sync sends a waiting decision with the app closed | rob | Rob on his phone (deployed 20 Dec) | PR 1063; [research](research/phone_redesign.md) |
| PHONE-UX-33-CHECK | Turn the real phone on an item screen (the installed app may need a reopen or reinstall); a zoomed picture across a rotation | rob | Rob on his phone (deployed 20 Dec) | PR 1066; [research](research/phone_redesign.md) |
| CHAR-TRAIN-2A-LEFT | Look at the Character Training tab in the running app; build_character_training_defaults and submit_character_training_job have no GUI caller (remove or reuse in CHAR-TRAIN-6) | rob | Rob looks at the tab | Left by PR 1058; [design](../work_packages/CHAR-TRAIN_character_training_in_the_app.md) |
| CHAR-TRAIN-2B | The character list and steps on the phone, read-only | ready |  | docs/work_packages/CHAR-TRAIN_character_training_in_the_app.md section 7; [design](../work_packages/CHAR-TRAIN_character_training_in_the_app.md) |
| CHAR-TRAIN-3B | Training-stills step: render through the queue, score, To Rate, export, both screens; decide from-behind and swim pictures (LORA-ID-04) | waits | CHAR-TRAIN-2B; GPU runs need Rob's go | CHAR-TRAIN design section 7; [design](../work_packages/CHAR-TRAIN_character_training_in_the_app.md) |
| CHAR-TRAIN-4 | New-character start on the phone, and the reference-sheet step | waits | CHAR-TRAIN-3B | CHAR-TRAIN design section 7; [design](../work_packages/CHAR-TRAIN_character_training_in_the_app.md) |
| CHAR-TRAIN-5 | Training-clips step | waits | CHAR-TRAIN-3B | CHAR-TRAIN design section 7; [design](../work_packages/CHAR-TRAIN_character_training_in_the_app.md) |
| CHAR-TRAIN-6 | Memory measurement, trainer adapter, runner and training step | waits | A LORA-ID-06 or -07 pass | CHAR-TRAIN design section 7; [design](../work_packages/CHAR-TRAIN_character_training_in_the_app.md) |
| CHAR-TRAIN-7 | Checkpoint test, blind pick, register and use in packs and clips | waits | CHAR-TRAIN-6 | CHAR-TRAIN design section 7; [design](../work_packages/CHAR-TRAIN_character_training_in_the_app.md) |
| PMF-1 | Model first on the phone and PC pack lists: marks, and what is left out | ready |  | Opus 5.5 High; docs/work_packages/PACK-MODEL-FIRST_model_first_prompt_packs.md section 11; [design](../work_packages/PACK-MODEL-FIRST_model_first_prompt_packs.md) |
| PMF-2 | Settings that fit: only the model's settings and stages, hidden ones kept and counted | waits | PMF-1 | Opus 5.5 High; PMF design section 11; [design](../work_packages/PACK-MODEL-FIRST_model_first_prompt_packs.md) |
| PMF-3B | A simple PC editor for one model section: a new view file, hooked only in prompt_tab_frame_v2.py | ready |  | Left by PR 1081; Opus 5.5 High; not beside PMF-2 (same files); [design](../work_packages/PACK-MODEL-FIRST_model_first_prompt_packs.md) |
| PMF-4 | Full section editing on the PC | waits | PMF-3B | Sonnet 5.5 High; PMF design section 11; [design](../work_packages/PACK-MODEL-FIRST_model_first_prompt_packs.md) |
| PMF-3-RESTORE-BUTTONS | 'Restore the version from before sections' and 'Remove this model's section' buttons over `restore_before_sections()` | waits | PMF-4 | Left by PR 1081; [design](../work_packages/PACK-MODEL-FIRST_model_first_prompt_packs.md) |
| PMF-5 | Sections on the phone: read, use and save | waits | PMF-3 | Opus 5.5 High; PMF design section 11; [design](../work_packages/PACK-MODEL-FIRST_model_first_prompt_packs.md) |
| PMF-6 | Helper drafts: tags to sentences, side by side, yes per row | waits | PMF-4, PMF-5 | Opus 5.5 High; PMF design section 11; [design](../work_packages/PACK-MODEL-FIRST_model_first_prompt_packs.md) |

## Checks only Rob or his PC can do, and loose ends

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| PC-STARTUP | Start-up numbers with `tools/startup_report.py` (AUDIT-23A) | rob | Rob running it | [research](research/repo_audit.md) |
| PC-LOOK-REPORT | Keep or cut the automatic AI look, from its report (AUDIT-22B) | waits | 26 December, then Rob's choice | [research](research/repo_audit.md) |
| PC-FAULT-DRILLS | Fault drills, live-update rollback and a hung shutdown on the real PC (AUDIT-14, 20A) | rob | Rob running them | [runbook](../runbooks/fault_drills.md) |
| PC-REPORTS | The reliability report on the real job database (AUDIT-10), and AUDIT-21A's expected saving of about 57 MB | rob | Rob running them | [research](research/repo_audit.md) |
| PC-LEARNED-FIX | Six checks of the Learned screens on the real phone (PR 871) | rob | Rob on his phone; the phone app has had it since the 13 December deploy of 91b7790d | [checklist](../runbooks/phone_real_device_checklist.md) |
| PC-WARM-FAMILY | GPU check of PR 876: a full-picture clip, then start-and-end within 120 s, is warm | ready | An idle-GPU slot; the PC app has carried PR 876 since the 16 December restart | [plan](research/video_64gb.md) |
| QUAL-TMP-CLEANUP-1221 | Delete qual/tmp/pmf-3 and qual/tmp/ci-census-speed | rob | Rob's yes | Left by PRs 1081, 1077; [research](research/repo_audit.md) |
| BACKUP-OFF-DISK-CHECK | After the PC app update that carries PR 933: the first daily copy lands in `D:\StableNew-Backups\daily` and `state/backups` holds one copy; optionally a restore drill on a real backup copy in a scratch folder (`integrity_check`) | rob | Rob updating the PC app | [runbook](../runbooks/job_database_backup_restore.md) |
| PHONE-ADMIN-GRANT | Rob's phone lacks the "admin" pairing grant, so the phone's PC status view hides "Update" (`status.js` canUpdate); the grant is offered from the PC app's Update dialog. Pair it, or decide the phone should say why the button is missing | rob | Rob pairs the admin grant from the PC Update dialog at the PC (a check) | [design](../work_packages/LAUNCH-UPDATE_remote_restart.md) |
| PHONE-ADMIN-GRANT-WHY | The phone says why Update is missing when the admin grant is absent (`status.js` canUpdate); PC and phone stay in sync | ready |  | Owner 20 Dec; [design](../work_packages/LAUNCH-UPDATE_remote_restart.md) |
| BACKUP-RESTORE-DRILL | Optional: a restore drill on a real backup copy (copy to scratch, integrity_check) (left by PR 933) | rob | Rob | [runbook](../runbooks/job_database_backup_restore.md) |
| START-UP-COST-2 | Candidate, verify first: package sessions start at 72 to 74k tokens, mostly built-in and connector tools; the user-level connector blocks saved nothing (73.1k against 72.4k) and were removed 18 December | held | Verify | [research](research/token_use.md) |
| OLD-SESSIONS-ARCHIVE | Archive three sessions the app refused as live (CANNY-13-SQUARE-FIX, CI-OPENCV, RIFE-CONT-UNSMOOTHED; their PRs merged) | rob | Rob, from the sidebar | 19 Dec; [research](research/repo_audit.md) |
| LIVE-UPDATE-CHECK | Check one update from the PC button and one from the phone (neither launch path verified live since PR 1030) | rob | Rob at the PC and phone | Left by PR 1030; [research](research/repo_audit.md) |

## Closed

| Id | How it closed |
|---|---|
| PMF-3 | PR 1081: sections in the pack (file format, compiling, backup). Left over: PMF-3B, PMF-3-RESTORE-BUTTONS |
| PHONE-UX-25 | PR 1076: the phone loads screens on demand from a manifest. Left over: PHONE-LOADER-NARROW, PHONE-LOADER-MANIFEST-FRAGILE |
| CI-CENSUS-SPEED | PR 1077: census shard timings refreshed; finding: no runner-minute cut without dropping tests or changing how they run. Left over: CI-CENSUS-XDIST, CI-CENSUS-SLOW-TESTS, CI-CENSUS-TIMINGS-AUTO |
| DIFFUSERS-WAIT-COMFY-CLOSE | PR 1078: prepare_for_waiting for scripts beside the app (in-app queue jobs cannot hit the refusal). Left over: DIFFUSERS-WAIT-COMFY-SCRIPTS |
| RUFF-FORMAT-NOISE | PR 1074: tools/ci/format_changed.py formats only what a change touched |
| LORA-EMBEDDED-BASE-MODEL | PR 1080: a LoRA's own base_model key is read. Left over: LORA-BASE-MODEL-CHECKPOINTS |
| QUEUE-WAIT-IDLE-TRAP | PR 1079: queue_control.py wait-idle --running-only, documented after pause |
| TEST-LONG-CLIP-241-FLAKE | PR 1079: the test searches title, instructions, criteria and items only |
| TEST-CANCEL-PROCESS-SCAN | PR 1079: the cancel test stubs the process scan. Left over: TEST-REFUSED-TOKEN-FLAKE |
| VIDEO-LORA-LTX25 | PR 1073: one LoRA slot in the LTX-2.5 workflows (i2v 1.3.0, audio 1.3.0, flf 1.2.0), PC form. Left over: VIDEO-LORA-LTX25-PHONE, VIDEO-LORA-LTX25-CARRY, VIDEO-LORA-LTX25-GPU-CHECK, LTX25-LORA-BACKSLASH, LTX25-TURBO-DISTILL |
| CODEX-MAP-CONTRACT-LINK | PR 1075 (REVIEW-GATEWAY-CONDENSE slice 1): pointer to docs/schemas/phone_contract/ and tools/phone_contract.py in CODEX_MAP.md and REVIEW_GATEWAY.md |
| CNET-SDXL-QUAL | PR 1083: harness tools/qualification/cnet_sdxl/ for the SDXL Canny and Depth test (plan, submit, collect, blind sittings, verdict); no product code. Left over: CNET-SDXL-QUAL-RUN, CNET-SDXL-INBOX-INTENT |
| KLEIN-COMFY-1 | PR 1084: FLUX.2 Klein 4B text-to-image on the managed ComfyUI, opt-in beside Forge (Forge stays default and fallback), parity harness tools/qualification/klein_comfy/. Left over: KLEIN-COMFY-PARITY, KLEIN-COMFY-2, KLEIN-COMFY-3 |
| AI-LOOK-PHONE-DECISION | Owner 20 Dec: the phone chip, the one-tap Delete reason and What next keep using the AI finding |
| INSIGHTFACE-LICENCE | Owner noted 20 Dec: personal use; a one-line note stays in the docs |
| REPO-PUBLIC | Owner 20 Dec: stay public. Secret scanning, push protection and Dependabot alerts turned on 20 Dec (security-update PRs left off) |
| CI-BRANCH-PROTECT | Owner 20 Dec: rules apply to admins, the 1-review rule dropped, strict off; applied 20 Dec |
| LORA-TEST-SET | 20 Dec: test LoRAs are in D:\StableNew-Assets\a1111-models\Lora, sha256-checked: Pony Dramatic Lighting Slider, flux_realism_lora (FLUX dev), RebelReal (Klein 4B); substitutes by header: fl4t (SDXL/Illustrious), coloring (Qwen-Image), mvmt_ltx_25_500 (LTX-2.5; the requested 3dsrx_1250 gave 401). Extras: ltx25_turbo_distill r128 and r256. Left over: IMG-LORA-GPU-CHECKS, VIDEO-LORA-LTX25-GPU-CHECK, LTX25-TURBO-DISTILL |
| COMFY-0482-APPROVE | PR 1015: Animate drive 1.6.0 default approved. Left over: COMFY-0482-CONT-SEGMENT |
| CHAR-VIEWS | PR 1055 (24-clip blind test harness) and PR 1061 (face crop, clip read-back); design paper qual/reports/char-views/report.md. Left over: CHAR-VIEWS-TEST, CHAR-VIEWS-1 to -4, CHAR-VIEWS-SCENE |
| VIDEO-ADAPT-120 | PR 1010, Windows graph validation |
| VIDEO-ADAPT-150A | PR 1028, durable attempts |
| VIDEO-ADAPT-150B | PR 1059, frame collection |
| VIDEO-ADAPT-150C | PR 1070, injected startup and close |
| VIDEO-ADAPT-110 | PR 1006 (Codex): reviewed video semantics frozen at admission; VIDEO-ADAPT-120 followed in PR 1010. Codex keeps VIDEO-ADAPT ("Leave it to Codex") |
| VIDEO-13-RECIPE-FACTOR | PR 1036 (SMALL-FIXES-1): recipe smoothing factor reset |
| COMFY-INPUT-RETENTION | PR 1025: ComfyUI input copies older than 7 days are deleted |
| CI-SHARD1-ENSURE-RUNNING-LEAK | PR 1032: the video-backend hold cancels its re-check timers |
| VIDEO-10A-PHONE-REST | PR 1049: engine version named per clip, drag-clip wording. Left over: VIDEO-10A-PICKER-REST, PHONE-DRAG-DRAW |
| PHONE-UPLOAD-DESIGN | PR 1046: design and security review; PHONE-UPLOAD-PC-CHECK merged as PR 1057. Left over: PHONE-UPLOAD-GATEWAY, -PC-PULL, -PAGE, PHONE-UPLOAD-PC-CHECK-LEFT |
| VIDEO-PROMPT-FIXES | PR 1027: clip prompts, join, motion limit, doubled SDXL negative. Left over: VIDEO-PROMPT-FIXES-LEFT, PHONE-NEG-NOTE, RESOLVER-JOIN-CHECK |
| GPU-EXP-E4-ROWS | Done in the qual runner, no PR (20 Dec): E4 verdict unchanged (compile 41% slower); E1R refreshed: keep-warm 18.6% faster (92.1 s to 75.0 s), PASS false only on peak commit 85.5% vs 85%. Input for PC-WARM-FAMILY |
| REFPACK-PHONE-2 | PR 1026: phone face reference unit and pose set |
| AUDIT-28C | PR 1035: remaining video tab tests moved to the driver |
| AUDIT-29A | PR 1038: generation dispatcher out of executor.py |
| AUDIT-19C-SUITES | PR 1037: example suites point to the GPU rule in AGENTS.md section 5 |
| TEST-IDEOGRAM-LOCAL | PR 1040 (SMALL-FIXES-2): hermetic model-list test |
| CI-SPEED-3 | PR 1069: a tests/ helper runs only the lanes that import it. Measured: a helper-to-lane map changed none of the last 50 code PRs; path scoping of PR 993 skips the phone lane on 22 of 50 (~470 runner minutes), ffmpeg and Windows on 5 (~200). Left over: CI-CENSUS-SPEED |
| BACKUP-NOTICE-NITS-2 | PR 1040 (SMALL-FIXES-2): backup log wording |
| TEST-AUTO-LOOK-SR200-FLAKE | PR 1039 (TEST-FLAKES-1); 252 parallel runs and 10 of 10 gate runs clean |
| PHONE-UX-13 | PRs 1042 (13A, 13C-E) and 1062 (13B); 13F cleanup folded into PHONE-UX-16B |
| PHONE-UX-14 | PRs 996 (14A), 1034 (14B), 1043 (14C), 1048 (14D) |
| PHONE-UX-17 | PRs 966 (17A), 1043 (17B), 1048 (17C). Left over: PHONE-UX-17A-PICTURES |
| PHONE-UX-18 | PRs 983 (18A), 1044 (18B), 1047 (18C). Left over: PHONE-RECENT-CLIPS |
| PHONE-UX-19 | PRs 1043 (19A, 19B), 1048 (19C, 19D) |
| PHONE-UX-23 | PR 1063: sturdier send list with background sending. Left over: PHONE-UX-23-CHECK |
| PHONE-UX-26 | PRs 1050 (26A) and 1056 (26B). Left over: PHONE-UX-26-LEFT |
| PHONE-UX-29 | PR 1065: one declared source for the phone contract |
| PHONE-UX-33 | PR 1066: landscape on item screens. Left over: PHONE-UX-33-CHECK |
| PHONE-UX-21-SECTIONS | PR 1065: the start-section list is written from one source |
| PHONE-QUEUE-REORDER | PR 1048: re-order from the phone, undo Cancel, Continue on Review home |
| QUEUE-BATCH-ETA-DEFAULTS | PR 1036 (SMALL-FIXES-1): batch time estimate without made-up numbers |
| LEARNED-5 | No PR (20 Dec check): all 23 Learning sittings on the PC are done, none stale or open; Learning tests rows already offer Send to To rate |
| LEARNED-CLOSE-STALE-APPLY | Nothing to apply (20 Dec): the LEARNED-5 check found no stale or open sitting |
| QUEUE-API-RUNNERS | PR 1041: run a GPU command with the queue held (queue_control.py hold). Left over: QUEUE-WAIT-IDLE-TRAP |
| LIVE-UPDATE-UPDATER-LOST | PR 1030: the updater really starts and every attempt leaves a result. Left over: LIVE-UPDATE-CHECK |
| IMG-IDEOGRAM46 | PR 1071: Ideogram 4.6 dev int8 on the managed ComfyUI, the default Ideogram (Rob 20 Dec: "Yes."). Left over: IMG-IDEOGRAM46-CHECK, -EDIT, -LORA, -SIZES |
| IDEOGRAM-46-TRIAL | Became IMG-IDEOGRAM46 (PR 1071) |
| IMG-LORA-FAMILIES | PRs 1064 (FLUX.1, Z-Image), 1067 (Qwen-Image), 1068 (Ideogram 4, profile v5). Left over: IMG-LORA-GPU-CHECKS, IMG-LORA-PHONE-LOOK, IMG-LORA-FAMILY-GAP, LORA-EMBEDDED-BASE-MODEL |
| IMG-KLEIN9B-RECHECK | Trial 20 Dec: 9B fp8 ~80 s/picture vs 4B ~4 s, no quality gain; no profile (qual/reports/klein-9b/REPORT.md). Left over: IMG-KLEIN9B-GGUF |
| PACK-MODEL-FIRST | PR 1060: design; Rob 20 Dec "Yes" to all four questions. Builds: PMF-1 to PMF-6 |
| CHAR-TRAIN | PRs 1052 (design), 1058 (2A record, step runs, tab), 1054 (3A data-set planner). Left over: CHAR-TRAIN-2A-LEFT, -2B, -3B, -4 to -7 |
| LORA-ID-01A | PR 1031: face identity score tool (sorts only; the blind sitting is the verdict, Rob 20 Dec) |
| LORA-ID-03 | PR 1033: character LoRA dataset builder |
| LORA-ID-01B-05 | LORA-ID-01B, 02, 04 and 05 ran on the PC before LORA-ID-06 trained (qual/reports/lora-id-0*). Left over: LORA-ID-04-LEFT, LORA-ID-05-SMOKE |
| REFPACK-PILOT-3 | Rated 19 Dec: Qwen 6/8 and Klein 7/8 "same person", none "no": reference packs use these editors, not SDXL + FaceID. Left over: IDENT-SCREEN-VRAM-PROBE |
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

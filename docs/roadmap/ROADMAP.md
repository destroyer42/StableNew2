# StableNew roadmap: work proposed and not yet built

Every piece of proposed work that is still open has one row here, so a compaction, a hand-over or an archived chat cannot
lose it. Session notes and chat summaries are not the plan; this file on `main` is. `STATUS.md` says what exists and holds
the standing decisions; open pull requests and the session list say what is being worked on now.

Reconciled with main at: 6355bf1fe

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
| COMFY-0482-HOME | Move fully to ComfyUI 0.48.2 (Rob, 17 December: "transition fully to the new comfyui version, and retire/delete old or duplicate things"): move the live install out of `qual/video-01/kept` to `ManagedComfy\v0.48.2-py313`, repoint `comfy_command` / `comfy_workdir`, make `config/managed_comfy_runtime.json` and its constraints file 0.48.2, run the hold-frames and runtime verifier check on it (VIDEO-04-PC-CHECK passed on 0.38.0 only), then remove the 0.37.0 and 0.38.0 installs. A venv does not survive a folder move: rebuild it or keep the path | ready | After the overnight LoRA run (needs ComfyUI unused); keep every old install; deleting waits for Rob | [research](research/video_pathway.md) |
| D-DRIVE-SPACE | Free space on D: (115 GB free of 1.9 TB on 17 December, against about 112 GB of planned downloads for VIDEO-03B, VIDEO-11 and V64-CHAR-LORA): delete retired-engine models, duplicates and finished experiment output from a measured list, and set a floor below which no download starts. Done in part on 17 December (D: 115 to 211 GB free); left: `wan_move_pilot` (16 GB of models the movement pilots use, 4.8 GB run folder) and groups B and C in `~/qual/d-drive-delete-list-2026-12-17.md` | rob | Rob's yes to the rest of the delete list | [research](research/video_pathway.md) |
| REPO-PUBLIC | `destroyer42/StableNew2` is public with secret scanning, push protection and Dependabot off, and the 120 prompt-pack files removed in PR 824 are still in its history. Decide: make it private, or turn the three on and accept the history | rob | Rob's decision | [research](research/repo_audit.md) |
| COMFY-0482-START-TIMEOUT | Find why ComfyUI 0.48.2 twice in a row logged "Starting server" and did not answer HTTP within 180 s (16 December, 05:37 to 05:45; both retries and every later start were fine) | ready | No prompt written | [research](research/video_pathway.md) |
| WORKTREE-CLEANUP | Remove the worktrees and local branches of merged packages (120 worktrees, 548 local and 140 remote branches, 14 GB on 17 December); unmerged ones are listed, not deleted | rob | Rob answers To Rate worktree-cleanup-2026-12-18 (121 worktrees 22.2 GB, 418 local and 126 remote branches); someone then applies it | [research](research/repo_audit.md) |
| PHONE-STALE-PAIRINGS | Two paired phones unseen since 26 and 27 November are still paired; revoke them, and show "last seen" beside each pairing | rob | Rob revokes | [research](research/phone_redesign.md) |

## Video pathway

Any change of a default is its own pull request and waits for Rob. Order and gates: [packages-video.md](packages-video.md).

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| VIDEO-03B | Rating of the 260412 720p motion experts | rob | Rob's yes to a download of about 30 GB | [prompt](packages-video.md) |
| VIDEO-05A | SVI 2.0 Pro node and a single-clip arm | waits | Rob reviews; must update CONT-5's test that expects exactly one owned node (PR 884) | [prompt](packages-video.md) |
| VIDEO-05B | SVI Pro identity screen (gate 2) | waits | VIDEO-05A; Rob's yes to the LoRA download | [prompt](packages-video.md) |
| VIDEO-05C | SVI Pro in Continue | waits | VIDEO-05B passing gate 2 and Rob's go-ahead; Rob reviews | [prompt](packages-video.md) |
| VIDEO-05D | SVI Pro in sequences and storyboards | waits | VIDEO-05C; Rob reviews | [prompt](packages-video.md) |
| VIDEO-06B | Long clip run, with the GPU check of RIFLEx (1.11.0) from PR 901. First a harness `tools/qualification/long_clip/` (the `wan_move` pattern, host-commit sampling, stop at 90%), which needs no GPU | rob | Rob rates the run2 sitting (30 clips, riflex_k 6; run1 had VRAM 0 in its evidence, fix in PR 954) | [prompt](packages-video.md) |
| VIDEO-07B | MAGREF identity screen. Harness merged (PR 930) and the fp8 weights downloaded on Rob's yes of 17 December (`D:\StableNew-Assets\magref`, SHA-256 matches). The sitting `start-compare-07b` (4 items) is in To Rate; that day's comparison arm had a driver video and MAGREF none, so read the verdict with that in mind | rob | Rob's rating; a like-for-like rerun needs his yes for the GPU | [prompt](packages-video.md) |
| VIDEO-08 | Distill A/B in the character LoRA pilot | waits | V64-CHAR-LORA: the TRAIN-0 gate and a first trained LoRA | [prompt](packages-video.md) |
| VIDEO-09B | Face detailer run (gate 3); needs detector `mediapipe_face_fp32.safetensors` (5.4 MB, Comfy-Org/mediapipe) in the 0.48.2 `detection` folder | rob | Rob rates the To Rate sitting face-detail-09b (4 clips, 101-frame excerpts, run 18 December) | [prompt](packages-video.md) |
| VIDEO-09C | Face-detail pass as a job option on phone and PC together; colour-match the pasted square if seams show | waits | VIDEO-09B passes | [research](research/video_pathway.md) |
| VIDEO-10B | Time-to-Move run | waits | VIDEO-10A | [prompt](packages-video.md) |
| VIDEO-11 | CAM-343 with Fun Camera, plus a Uni3C arm | rob | Rob's yes to a download of about 32 GB | [prompt](packages-video.md) |
| VIDEO-13B | Finishing run. The RelayVSR DiT and decoder, FILM and RAFT files were downloaded and SHA-256 checked on 15 December (Rob's yes). VIDEO-02 ran each pass once on one 81-frame 624x624 clip (RelayVSR 2x: 26.1 s, 6.5 GB peak VRAM); no output has been looked at or rated. The 1080p fit test is still to do | ready | An idle-GPU slot on the PC | [prompt](packages-video.md) |
| VIDEO-14 | StoryMem for story continuity | held | VIDEO-05B failing gate 2; non-commercial licence, no prompt written | [research](research/video_pathway.md) |
| MOVE-81 | Wan-Move refuses more than 81 frames (as built in PR 896, the model is published for 5 s): keep, or warn like the other video limits | rob | Rob's answer | [research](research/video_pathway.md) |
| MOVE-EDITORS | The path editors MOVE-C to MOVE-F, PC and phone together; plan for Wan-Move's peak VRAM (11,883 MiB in MOVE-B, over the 11,776 limit) and for same-seed repeats that do not reproduce | held | A good pilot: MOVE-B failed, MOVE-B2 is next | [research](research/video_pathway.md) |
| MOVE-B2 | Pilot-2 run done 17 December: 38 clips on pilot 1's models from Rob's 11 setups (root `D:\StableNew-Assets\wan_move_pilot2b`), no neutral-prompt grid. The blind sitting `wan-move-pilot-2` (35 items) is in To Rate. The run went over its own memory limit (11,931 MiB against 11,776) and its repeats differ | rob | Rob's rating | [research](research/video_pathway.md) |
| MAGREF-CANVAS | Wire `magref_reference_canvas` into job preparation (no screen uses it yet), look for a Comfy-native MAGREF path that reads the mask (the stock nodes ignore it), tune the sampler values (left by PR 904) | waits | VIDEO-07B | [research](research/video_pathway.md) |
| VIDEO-13-CONTROLS | RelayVSR upscale, FILM and Deflicker settings on the phone and the PC screens together; today the job and form take them and both screens have only on/off | ready | No prompt written | [research](research/video_pathway.md) |
| VIDEO-13-CONTROLS-FIX | PR 951 (VIDEO-13-CONTROLS) is red on recipe TARGET_KEYS, which lacks deflicker, smooth_* and upscale; fix on that PR | ready | In progress in a session (hand-over `qual/tmp/video-13-controls-fix-handover.md`) | [research](research/video_pathway.md) |
| VIDEO-15-FOLLOWUP | Optional retry of the torch.compile A/B with `torch._dynamo.config.cache_size_limit` raised, or the low-noise expert compiled alone | held | Only if Rob wants it; VIDEO-15 was "not worth a version" | [research](research/video_pathway.md) |
| VIDEO-13-RECIPE-METHOD | Clip recipes and "more like this" carry the interpolation method, so a FILM clip is not remade with RIFE | ready | No prompt written | [research](research/video_pathway.md) |
| COMFY-0482-APPROVE | The 0.48.2 default copies are still flagged experimental (`video_experimental_workflow`), so every job on the defaults warns and an idle batch is held as "needs OK". Validation passed 17 December (3 clips, no warnings). Clear the flag once Rob says the clips look right | rob | Rob's word on the three validation clips | [research](research/video_pathway.md) |
| VIDEO-13-JOB-INPUTS | VSRDecode detail and VideoDeflicker strength, direction and threshold as job inputs on both screens, defaults as today (the RelayVSR scale is not a knob); our own code allowed (Rob, 18 December). Hand-over `qual/tmp/video-13-controls-handover.md` | waits | VIDEO-13-CONTROLS (PR 951) merged | [research](research/video_pathway.md) |
| VIDEO-10A-FORMS | Form and phone fields for the drag video and mask (only stage_config today), a path and mask drawing UI for the maker, hash checks on the two uploaded videos (left by PR 944) | ready | No prompt written | [research](research/video_pathway.md) |
| VIDEO-04-NODE-CARE-B | Delisting an owned node after a failed install is not handled (left by PR 947) | ready | No prompt written | [research](research/video_pathway.md) |
| VIDEO-BACKEND-HOLD-AUTO | A bounded automatic re-check that starts managed ComfyUI to release the video-backend hold, and the phone's possible second phantom running row (`running_job()` shows a QUEUED or CANCELLED current job as stopping) (left by PR 955) | ready | No prompt written | [research](research/video_pathway.md) |

## 64 GB plan and GPU runs

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| LIMITS-DIRECT-TRIALS | The GPU trials PIN-A14B, KEEPWARM-TI2V and LTX-CW: `python -m tools.qualification.limits_item5 --run-direct --plan-digest D --bindings FILE --attest-ltx-licence` (code in PR 912). VIDEO-02 already measured pinned memory on 0.48.2 (A14B cold run at 90.6% commit, stopped), so it stays off; say whether PIN-A14B still needs to run | rob | Rob's yes, and an idle GPU | [plan](research/video_64gb.md) |
| LTX-LICENCE | CANDIDATE, not legal advice, verify: LTX-2.5 is free under USD 10M revenue; its use policy bars sexually explicit content with no private-use exception; derivatives carry the same licence. The LTX-CW trial of LIMITS-DIRECT-TRIALS needs only Rob's confirmation that its still and prompt are not explicit (then `--attest-ltx-licence`) | held | Rob's confirmation | [plan](research/video_64gb.md) |
| LIMITS-REPORT | After the trials and the inbox arms: run `--report` and decide the proposed limit changes (pinned memory, TI2V keep-warm 120, V34 LTX floor) | waits | LIMITS-DIRECT-TRIALS and the inbox arms | [plan](research/video_64gb.md) |
| V64-IMAGE-LIMITS | Figures for the I8 and Q8 image limits | rob | Rob saving Custom recipes for ideogram4, qwen20, qwen21 and qwen21_turbo | [plan](research/video_64gb.md) |
| V64-CHAR-LORA | Character LoRA pilot (about 50 GB of downloads, 5 to 8 GPU hours) | rob | Rob's call: it was to run only if the continuity check scored under 6 of 8; CONT-4 was rejected and no CONT-6 method passed | [plan](research/video_64gb.md) |
| V64-LORA-CLIPS | Train the character LoRA on about 40 short A14B clips of woman A, trigger `v64a`, with the "keep build" wording. Rob chose clips because I2V learns nothing from stills (musubi uses the still as both start picture and target). Same pilot as V64-CHAR-LORA, not a second one | waits | The overnight clip run; Rob rating the faces | [plan](research/video_64gb.md) |
| V64-LORA-LIBRARY | Import your own LoRAs into the helper slots | rob | Rob's ratings of HELPER-SCREEN b and c | [plan](research/video_64gb.md) |
| V64-MOTION-V14 | A14B at 6 steps and one 161-frame clip, in one rating | waits | An idle-GPU slot on the PC | [plan](research/video_64gb.md) |
| GPU-ANIMATE-LONG | Animate-2 past 121 frames | waits | A package to build it; none is written | [record](../work_packages/ANIM-LONG_follow_whole_driver.md) |
| VIDEO-09B-LORA-ARM | The face detailer run's third arm: detailer on plus the character LoRA | waits | V64-CHAR-LORA trained | [research](research/video_64gb.md) |
| V64-LORA-VIDEO | Candidate, verify first: a Wan 2.2 character LoRA via musubi-tuner on the I2V low-noise expert, trained on 20 to 40 short clips (I2V cannot learn from stills); fp16 experts, about 50 GB | held | Verify; Rob | [research](research/video_64gb.md) |
| CLIP-SCORING | Candidate, verify first: backtest scorers on clips Rob rated; ArcFace face match (check the buffalo_l licence), DWPose pose checks on CPU | held | Verify | [research](research/video_pathway.md) |

## Repository audit

Rules, lanes and overlaps: [packages-audit.md](packages-audit.md).

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| AUDIT-15B | Pull requests run affected tests only | waits | AUDIT-15A, two weeks of its reports, then Rob's answers | [prompt](packages-audit.md) |
| AUDIT-16-ANSWERS | Close the LTX-2.5 evaluation? Retire gpu_batch_1208 on the STATUS.md record? | rob | LTX-2.5 stays open, still being evaluated (Rob, 14 December); gpu_batch_1208 not answered, so kept (left by AUDIT-16A) | [research](research/repo_audit.md) |
| AUDIT-16B | Retire one more test-harness family | rob | Rob releasing a family: Z-Image October, GUI port, or Animate-2 September | [prompt](packages-audit.md) |
| AUDIT-17 | Removal rule for phone feature flags | waits | PHONE-UX-29, and Rob's answer on flag age in days | [prompt](packages-audit.md) |
| AUDIT-18A | Stop committing the generated code map | ready | Rob reviews; not beside AUDIT-25 | [prompt](packages-audit.md) |
| AUDIT-18B | Status by area in small files | rob | Rob accepting or changing the design in the prompt | [prompt](packages-audit.md) |
| AUDIT-19B | Recipe skill for a phone control | waits | PHONE-UX-13 and 29 | [prompt](packages-audit.md) |
| AUDIT-19C | AGENTS.md section 5 as one rule, with one GPU-run rule | ready | Rob reviews the wording | [prompt](packages-audit.md) |
| AUDIT-22C | Accept a range of AI worker versions | rob | Rob's yes and the range | [prompt](packages-audit.md) |
| AUDIT-22D-PHONE | The shared next-test list on the phone (the PC half is PR 865) | rob | Rob's OK of the phone table | [research](research/repo_audit.md) |
| AUDIT-23B | Stagger background scans at start-up | ready | Better with Rob's start-up numbers (PC-STARTUP) | [prompt](packages-audit.md) |
| AUDIT-24A | Weekly usage totals from merged pull requests | ready | Rob reviews | [prompt](packages-audit.md) |
| AUDIT-24B | Narrow pull requests skip the token measurement | waits | AUDIT-24A; Rob reviews the wording | [prompt](packages-audit.md) |
| AUDIT-25 | Weekly coverage report on main | ready | Rob reviews; not beside AUDIT-18A | [prompt](packages-audit.md) |
| AUDIT-26 | Two shared state modules move to a leaf package | ready | Runs with no other package open; Rob reviews | [prompt](packages-audit.md) |
| AUDIT-28A | A test driver for the video tab, first six files | ready | | [prompt](packages-audit.md) |
| AUDIT-28B | The next twelve video tab test files | waits | AUDIT-28A | [prompt](packages-audit.md) |
| AUDIT-28C | The remaining video tab test files | waits | AUDIT-28B | [prompt](packages-audit.md) |
| AUDIT-29A | The generation dispatcher out of the executor | ready | Not while AUDIT-26 is open; Rob reviews | [prompt](packages-audit.md) |
| AUDIT-29B | The txt2img, img2img, upscale and SVD stages in their own modules | waits | AUDIT-29A; Rob reviews | [prompt](packages-audit.md) |
| AUDIT-29C | ADetailer in its own module | waits | AUDIT-29B; Rob reviews | [prompt](packages-audit.md) |
| AUDIT-27 | One typed video intent for the PC tab, the phone and batches | held | Not picked on 13 December; AUDIT-28 helps it | [research](research/repo_audit.md) |
| AUDIT-30 | Untangle and retire the Operator Site | held | Not picked on 13 December | [research](research/repo_audit.md) |
| AUDIT-31 | The remote worker as the only AI provider | held | Not picked; reverses an earlier decision | [research](research/repo_audit.md) |
| CODE-HEALTH-7 | The AppController sidebar contract (slice 7) | held | Approved for later on 28 November | [plan](../work_packages/CODE-HEALTH_appcontroller_executor_review.md) |
| AUDIT-20C-RECORD | After the first rated capability batch: run `python -m tools.qualification.system840 record-batch`, commit the ledger change, name the command in the batch inbox runbook (left by PR 886) | waits | A rated capability batch (the gateway was deployed on 16 December) | [research](research/repo_audit.md) |
| PKG-NO-PC-LOAD | Add "no whole-PC load in tests" to the shared package rules (busy loops at 100% CPU on 13 December) | ready | No prompt written | [research](research/repo_audit.md) |
| CI-GPU-HANG-RECURSION | `test_gpu_hang_recorder.py::test_files_rotate_and_old_ones_are_pruned` hits RecursionError in one process with the source-wide tests (passes alone); fix, then add it to the gate's `SOURCE_WIDE` list | ready | No prompt written | [research](research/repo_audit.md) |
| DOCS-TESTING-BUDGET | `TESTING_AND_CI.md` is frozen over its byte budget: condense it, then add the gate's source-wide selection and slow-test warning | ready | No prompt written | [research](research/repo_audit.md) |
| USAGE-REPORT-MATCH | `tools/usage_report.py --match ""` alone errors and needs `--since-commit`; fix it or the brief wording | ready | No prompt written | [research](research/repo_audit.md) |
| CI-FLAKE-TREE-KILL | `test_managed_process.py::test_run_bounded_timeout_kills_the_whole_process_tree` flaked once on hosted windows-shard (2) (PR 921, "assert False is True") | waits | A second sighting | [research](research/repo_audit.md) |
| DOCS-PRUNE-TIMINGS | `TESTING_AND_CI.md` should mention `census_shards.py prune-timings` (PR 909) | waits | The doc being condensed below its size cap | [research](research/repo_audit.md) |
| BACKUP-C-ONLY-NOTICE | When the daily backup stays on C: only for more than a day or two (D: missing or full), Rob sees it on the phone and PC, not only in the app log | ready | No prompt written | [runbook](../runbooks/job_database_backup_restore.md) |

## Phone redesign

Shared rules, and the packages to split first: [packages-phone.md](packages-phone.md).

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| PHONE-UX-08-CHECK | Try the last-decision bar on Rob's phone (room for the reason chips beside the note box at his width). Known from reading: a reason tapped after the hold has ended re-sends the decision, and its Undo takes back only that reason | rob | Rob on his phone; the gateway deploy of 7bd48cc5 (16 December) carries PR 907 | [research](research/phone_redesign.md) |
| PHONE-UX-09A | Lane items and clip review on the shared layout | ready | Split it first | [prompt](packages-phone.md) |
| PHONE-UX-09B | Compare, stage pairs and clip groups | waits | PHONE-UX-09A | [prompt](packages-phone.md) |
| PHONE-UX-13 | One request flow | ready | Split it first | [prompt](packages-phone.md) |
| PHONE-UX-14 | Queue as one activity list with one status chip | ready | Split it first | [prompt](packages-phone.md) |
| PHONE-UX-17 | Review home | ready | Split it first | [prompt](packages-phone.md) |
| PHONE-UX-18 | Create as a launchpad | ready | Split it first | [prompt](packages-phone.md) |
| PHONE-UX-19 | More groups and real settings | ready | Split it first | [prompt](packages-phone.md) |
| PHONE-UX-21 | Open from saved lists with one start-up call | ready | Split it first | [prompt](packages-phone.md) |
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
| PHONE-UX-16-GUARD | The vocabulary guard misses a bare one-word noun passed to a plural helper; extend it | ready | No prompt written | [research](research/phone_redesign.md) |
| PHONE-ADD-WORDS-DOCS | Rework's words action is now Add words: check `REVIEW_GATEWAY.md` and PC docs no longer call it Tweak or Edit prompt | ready | No prompt written | [research](research/phone_redesign.md) |
| PHONE-E2E-LOCAL | Playwright is not in the venv, so package sessions cannot run phone e2e locally; install it or keep hosted CI as the check | rob | Rob's choice | [research](research/phone_redesign.md) |
| PC-TEST-PICTURES | Check the PC app for a "test pictures" view that could show a deleted stage version as a group's face (the phone was fixed in PR 903) | ready | No prompt written | [research](research/phone_redesign.md) |
| PC-LAST-DECISION-UNDO | After a rating is saved, PC Undo takes back the rating first while the strip still shows the decision; make the strip say what Undo will take back | ready | No prompt written | [research](research/phone_redesign.md) |
| PC-LAST-DECISION-LOOKS | PC strip: lane name as the word, a clip frame as thumbnail and the phone's held-decision countdown, as on the phone | rob | Whether Rob wants them | [research](research/phone_redesign.md) |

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
| VIDEO-06B-RUN1-DELETE | Delete the first VIDEO-06B run folder `qual/video06b/run` (30 clips whose evidence has VRAM 0, refused by the sitting precheck; rerun in `run2`) | rob | Rob, after the run2 sitting | [research](research/video_pathway.md) |
| START-UP-COST-2 | Candidate, verify first: package sessions start at 72 to 74k tokens, mostly built-in and connector tools; the user-level connector blocks saved nothing (73.1k against 72.4k) and were removed 18 December | held | Verify | [research](research/token_use.md) |
| ORCH-CONNECTOR-RULE-DOC | Write Rob's 18 December connector rule (name a needed connector at wave proposal; lift a deny only for that task; Chrome and computer use need a fresh yes) into the orchestrator skill and ORCHESTRATED_SESSIONS.md, for if blocks return | ready | No prompt written | [research](research/token_use.md) |

## Closed

| Id | How it closed |
|---|---|
| KEEPWARM-TI2V | PR 957 (df87c910), 18 December: keep-warm for TI2V-5B merged after E1 passed (second job 19% faster). Evidence: `qual/gpu-experiments/` |
| LIMITS-PIN-TI2V | PR 953, 18 December: E2 passed (pinned memory on TI2V-5B 12% faster); the pinned-memory arm is in the harness |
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

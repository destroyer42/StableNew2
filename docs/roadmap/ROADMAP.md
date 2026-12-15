# StableNew roadmap: work proposed and not yet built

Every piece of proposed work that is still open has one row here, so a compaction, a hand-over or an archived chat cannot
lose it. Session notes and chat summaries are not the plan; this file on `main` is. `STATUS.md` says what exists and holds
the standing decisions; open pull requests and the session list say what is being worked on now.

Reconciled with main at: a8063229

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

## Video pathway

Any change of a default is its own pull request and waits for Rob. Order and gates: [packages-video.md](packages-video.md).

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| VIDEO-02 | Canaries, promotion to the new runtime, new baseline, pinned memory (gate 1) | waits | VIDEO-01-HELPERS, then Rob's yes to repoint his Comfy settings; check whether saved clips change with the new re-encode default | [prompt](packages-video.md) |
| VIDEO-03B | Rating of the 260412 720p motion experts | waits | VIDEO-02; Rob's yes to a download of about 30 GB | [prompt](packages-video.md) |
| VIDEO-05A | SVI 2.0 Pro node and a single-clip arm | waits | Rob reviews; must update CONT-5's test that expects exactly one owned node (PR 884) | [prompt](packages-video.md) |
| VIDEO-05B | SVI Pro identity screen (gate 2) | waits | VIDEO-02 and 05A; Rob's yes to the LoRA download | [prompt](packages-video.md) |
| VIDEO-05C | SVI Pro in Continue | waits | VIDEO-05B passing gate 2 and Rob's go-ahead; Rob reviews | [prompt](packages-video.md) |
| VIDEO-05D | SVI Pro in sequences and storyboards | waits | VIDEO-05C; Rob reviews | [prompt](packages-video.md) |
| VIDEO-06A | Longer single clips with core context windows | ready | Its RIFLEx part waits for VIDEO-04 | [prompt](packages-video.md) |
| VIDEO-06B | Long clip run | waits | VIDEO-02 and 06A | [prompt](packages-video.md) |
| VIDEO-07A | MAGREF licence check, then an identity arm | ready | The licence check comes first | [prompt](packages-video.md) |
| VIDEO-07B | MAGREF identity screen | waits | VIDEO-02 and 07A; Rob accepting the licence and a download of about 16 GB | [prompt](packages-video.md) |
| VIDEO-08 | Distill A/B in the character LoRA pilot | waits | V64-CHAR-LORA: the TRAIN-0 gate and a first trained LoRA | [prompt](packages-video.md) |
| VIDEO-09A | Video face detailer nodes and workflow | waits | VIDEO-04; Rob reviews | [prompt](packages-video.md) |
| VIDEO-09B | Face detailer run (gate 3) | waits | VIDEO-02 and 09A | [prompt](packages-video.md) |
| VIDEO-10A | Time-to-Move node and a drag-video maker | waits | VIDEO-04; Rob reviews | [prompt](packages-video.md) |
| VIDEO-10B | Time-to-Move run | waits | VIDEO-02 and 10A | [prompt](packages-video.md) |
| VIDEO-11 | CAM-343 with Fun Camera, plus a Uni3C arm | waits | VIDEO-02; Rob's yes to a download of about 32 GB | [prompt](packages-video.md) |
| VIDEO-13A | Finishing arms: RelayVSR, FILM, Deflicker | ready | | [prompt](packages-video.md) |
| VIDEO-13B | Finishing run | waits | VIDEO-02 and 13A; Rob's yes to the RelayVSR weights | [prompt](packages-video.md) |
| VIDEO-14 | StoryMem for story continuity | held | VIDEO-05B failing gate 2; non-commercial licence, no prompt written | [research](research/video_pathway.md) |
| VIDEO-15 | torch.compile A/B | waits | VIDEO-02 | [prompt](packages-video.md) |
| MOVE-B | Wan-Move pilot run on the PC: a 17.14 GB download and about 2 hours of GPU | rob | Running since 15 December (Rob's yes 14 December; he let the session pick the six pictures); then Rob rates the blind sitting in To Rate | [research](research/video_pathway.md) |
| MOVE-81 | Wan-Move refuses more than 81 frames (as built in PR 896, the model is published for 5 s): keep, or warn like the other video limits | rob | Rob's answer | [research](research/video_pathway.md) |
| MOVE-EDITORS | The path editors MOVE-C to MOVE-F, PC and phone together | held | A good MOVE-B pilot | [research](research/video_pathway.md) |
| VIDEO-0482-DRIVE-TIMING | Verify driving-frame timing on ComfyUI v0.48.2 (`driving_frame_consumption.py`) so its driven and continuation versions can take a driving video (left by PR 892) | ready | Before VIDEO-02 moves the drive pin | [research](research/video_pathway.md) |
| VIDEO-04-NODE-CARE | Owned ComfyUI nodes: how a node taken off the list leaves the install, the verifier looking inside `__pycache__`, and a test that each node carries its licence note (left by PR 884) | ready | No prompt written | [research](research/video_pathway.md) |
| ALIGN-PART-CAP | The lined-up part cap now equals the engine's 121 frames and changes nothing: remove it, or keep it for longer engines (left by PR 890) | ready | No prompt written | [research](research/video_pathway.md) |
| VIDEO-LIMITS-A14B-OLD | A14B 4-step 1.6.0 and 1.7.0 still refuse past 121 frames, offer two sizes and have no limit record: warn like 1.9.0 (left by PR 895) | ready | No prompt written | [research](research/video_pathway.md) |

## 64 GB plan and GPU runs

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| V64-DIRECT-RUNNER | Wire the direct runner: pinned memory, TI2V keep-warm and LTX trials (rest of LIMITS item 5) | ready | | [plan](research/video_64gb.md) |
| V64-A14B-SEED | The batch's A14B warm run uses its own seed, so it times a real run | ready | | [plan](research/video_64gb.md) |
| V64-IMAGE-LIMITS | Figures for the I8 and Q8 image limits | rob | Rob saving Custom recipes for ideogram4, qwen20, qwen21 and qwen21_turbo | [plan](research/video_64gb.md) |
| V64-CHAR-LORA | Character LoRA pilot (about 50 GB of downloads, 5 to 8 GPU hours) | rob | Rob's call: it was to run only if the continuity check scored under 6 of 8; CONT-4 was rejected and no CONT-6 method passed | [plan](research/video_64gb.md) |
| V64-LORA-LIBRARY | Import your own LoRAs into the helper slots | rob | Rob's ratings of HELPER-SCREEN b and c | [plan](research/video_64gb.md) |
| V64-MOTION-V14 | A14B at 6 steps and one 161-frame clip, in one rating | waits | An idle-GPU slot on the PC | [plan](research/video_64gb.md) |
| GPU-ANIMATE-LONG | Animate-2 past 121 frames | waits | A package to build it; none is written | [record](../work_packages/ANIM-LONG_follow_whole_driver.md) |

## Repository audit

Rules, lanes and overlaps: [packages-audit.md](packages-audit.md).

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| AUDIT-15A | Daily full run on main and a shadow record of affected-test selection | ready | Rob reviews | [prompt](packages-audit.md) |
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
| CENSUS-TIMINGS | Drop the stale entries in census_timings.json | ready | | [research](research/repo_audit.md) |
| AUDIT-20C-RECORD | After the first rated capability batch: run `python -m tools.qualification.system840 record-batch`, commit the ledger change, name the command in the batch inbox runbook (left by PR 886) | waits | A deploy and a rated capability batch | [research](research/repo_audit.md) |
| CI-GATE-WARN | The local gate warns before a push when a source-wide test is about to fail (`affected_tests.py` does not use PR 891's list) | ready | No prompt written | [research](research/repo_audit.md) |
| CI-FLAKE-LIBRARY-LOCK | CI flake: the Output Library index (`src/app/site_library_index.py` `_connect`, timeout 2 s) gave "database is locked" in the setup of `test_a_job_that_is_still_stopping_is_not_cancelled_again` on a slow Windows runner; find the holder | ready | No prompt written | [research](research/repo_audit.md) |
| CI-FLAKE-PC-LINE | CI flake: `tests/phone_e2e/test_screens.py` decide-clip-384x750 found `core.pc-line` still empty (expected 'PC not seen yet') on PR 895, which touches no phone file | ready | No prompt written | [research](research/repo_audit.md) |
| PKG-NO-PC-LOAD | Add "no whole-PC load in tests" to the shared package rules (busy loops at 100% CPU on 13 December) | ready | No prompt written | [research](research/repo_audit.md) |

## Phone redesign

Shared rules, and the packages to split first: [packages-phone.md](packages-phone.md).

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| PHONE-UX-08 | Last-decision bar | ready | | [prompt](packages-phone.md) |
| PHONE-UX-09A | Lane items and clip review on the shared layout | ready | Split it first | [prompt](packages-phone.md) |
| PHONE-UX-09B | Compare, stage pairs and clip groups | waits | PHONE-UX-09A | [prompt](packages-phone.md) |
| PHONE-UX-10 | Small picture first, and a run-end summary | ready | | [prompt](packages-phone.md) |
| PHONE-UX-13 | One request flow | ready | Split it first | [prompt](packages-phone.md) |
| PHONE-UX-14 | Queue as one activity list with one status chip | ready | Split it first | [prompt](packages-phone.md) |
| PHONE-UX-16 | One vocabulary across screens | ready | | [prompt](packages-phone.md) |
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
| PHONE-ALBUM-BACK | Picking a gallery album on the decide screen leaves no extra Back entry (seen by reading `core/lists.js` pickAlbum, not run) | ready | No prompt written | [research](research/phone_redesign.md) |
| PHONE-TEST-PICTURES | "Test it" pictures (`/api/test-pictures`) never show a deleted stage version as a group's face (read in `by_model.py` pictures(), not reproduced; PR 894) | ready | No prompt written | [research](research/phone_redesign.md) |

## Checks only Rob or his PC can do, and loose ends

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| PC-STARTUP | Start-up numbers with `tools/startup_report.py` (AUDIT-23A) | rob | Rob running it | [research](research/repo_audit.md) |
| PC-LOOK-REPORT | Keep or cut the automatic AI look, from its report (AUDIT-22B) | waits | 26 December, then Rob's choice | [research](research/repo_audit.md) |
| PC-FAULT-DRILLS | Fault drills, live-update rollback and a hung shutdown on the real PC (AUDIT-14, 20A) | rob | Rob running them | [runbook](../runbooks/fault_drills.md) |
| PC-REPORTS | The reliability report on the real job database (AUDIT-10), and AUDIT-21A's expected saving of about 57 MB | rob | Rob running them | [research](research/repo_audit.md) |
| PC-LEARNED-FIX | Six checks of the Learned screens on the real phone (PR 871) | rob | Rob on his phone; the phone app has had it since the 13 December deploy of 91b7790d | [checklist](../runbooks/phone_real_device_checklist.md) |
| PC-WARM-FAMILY | GPU check of PR 876: a full-picture clip, then start-and-end within 120 s, is warm | waits | The PC app on a build with PR 876, then an idle-GPU slot | [plan](research/video_64gb.md) |
| RATING-RECORDS | Docs pull request recording the two rated runs of 13 December in their packages and STATUS.md: mixed prompt and motion clips (4 of 4 kept, 3 joins "partly"), A14B identity clips (Q1 and A3 tie, 6 of 6 each) | ready | | [mixed clips](../work_packages/STORY-MIX_prompt_and_motion_takes.md), [identity](../work_packages/IDENT-SCREEN_qwen_klein_identity_screen.md) |
| TOKEN-STARTUP | Shrink what a session loads at start (about 73k tokens) | rob | Rob choosing among the proposals made on the PC | [research](research/token_use.md) |
| VIDEO-04-PC-CHECK | On the PC, a managed ComfyUI start installs and loads `stablenew_hold_frames.py` and the full runtime verifier passes (left by PR 884) | rob | PC-UPDATE-1214; Rob's yes for the run | [research](research/video_pathway.md) |
| PHONE-ADMIN-GRANT | Rob's phone lacks the "admin" pairing grant, so the phone's PC status view hides "Update" (`status.js` canUpdate); the grant is offered from the PC app's Update dialog. Pair it, or decide the phone should say why the button is missing | rob | Rob's choice | [design](../work_packages/LAUNCH-UPDATE_remote_restart.md) |
| QUEUE-STALL-1214 | The PC app wrote a `queue_runner_stall` diagnostic about 100 s into an A14B video job (21:26 EST, 14 December); check whether the stall detector misfires on long video jobs | ready | | No prompt written; [research](research/video_pathway.md) |

## Closed

| Id | How it closed |
|---|---|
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

# StableNew roadmap: work proposed and not yet built

Every piece of proposed work that is still open has one row here, so a compaction, a hand-over or an archived chat cannot
lose it. Session notes and chat summaries are not the plan; this file on `main` is. `STATUS.md` says what exists and holds
the standing decisions; open pull requests and the session list say what is being worked on now.

Reconciled with main at: c92f30d3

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
| VIDEO-01-HELPERS | Helper LoRAs, the pose cache and long-clip continuation on the v0.48.2 workflow versions, so the runtime switch does not lose them (left by PR 880) | ready | Before or in VIDEO-02's promotion; no prompt written | [video pathway](research/video_pathway.md) |
| VIDEO-LIMITS-WARN | Turn the copied video limits that still refuse a job into warnings (`src/video/limit_records.json`, `refusal_reason`; PR 880) | rob | Rob's yes | [video pathway](research/video_pathway.md) |
| VIDEO-02 | Canaries, promotion to the new runtime, new baseline, pinned memory (gate 1) | waits | VIDEO-01-HELPERS, then Rob's yes to repoint his Comfy settings; check whether saved clips change with the new re-encode default | [prompt](packages-video.md) |
| VIDEO-03B | Rating of the 260412 720p motion experts | waits | VIDEO-02; Rob's yes to a download of about 30 GB | [prompt](packages-video.md) |
| VIDEO-04 | Allow-list for StableNew's own ComfyUI nodes | ready | Rob reviews | [prompt](packages-video.md) |
| VIDEO-05A | SVI 2.0 Pro node and a single-clip arm | waits | VIDEO-04; Rob reviews | [prompt](packages-video.md) |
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
| VIDEO-12 | Wan-Move design, no code | ready | | [prompt](packages-video.md) |
| VIDEO-13A | Finishing arms: RelayVSR, FILM, Deflicker | ready | | [prompt](packages-video.md) |
| VIDEO-13B | Finishing run | waits | VIDEO-02 and 13A; Rob's yes to the RelayVSR weights | [prompt](packages-video.md) |
| VIDEO-14 | StoryMem for story continuity | held | VIDEO-05B failing gate 2; non-commercial licence, no prompt written | [research](research/video_pathway.md) |
| VIDEO-15 | torch.compile A/B | waits | VIDEO-02 | [prompt](packages-video.md) |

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
| AUDIT-16-ANSWERS | Close the LTX-2.5 evaluation? Retire gpu_batch_1208 on the STATUS.md record? | rob | Rob's two answers (left by AUDIT-16A) | [research](research/repo_audit.md) |
| AUDIT-16B | Retire one more test-harness family | rob | Rob releasing a family: Z-Image October, GUI port, or Animate-2 September | [prompt](packages-audit.md) |
| AUDIT-17 | Removal rule for phone feature flags | waits | PHONE-UX-29, and Rob's answer on flag age in days | [prompt](packages-audit.md) |
| AUDIT-18A | Stop committing the generated code map | ready | Rob reviews; not beside AUDIT-25 | [prompt](packages-audit.md) |
| AUDIT-18B | Status by area in small files | rob | Rob accepting or changing the design in the prompt | [prompt](packages-audit.md) |
| AUDIT-19B | Recipe skill for a phone control | waits | PHONE-UX-13 and 29 | [prompt](packages-audit.md) |
| AUDIT-19C | AGENTS.md section 5 as one rule, with one GPU-run rule | ready | Rob reviews the wording | [prompt](packages-audit.md) |
| AUDIT-20C | Rated batches write their outcome to the ledger | ready | | [prompt](packages-audit.md) |
| AUDIT-21C | Offline tool that stores repeated job records once and compacts (saves about 1,170 of 5,543 MB) | ready | Approved by Rob on 13 December for option B only; Rob reviews and runs it | [prompt](packages-audit.md), [approved design](research/job_database_trim.md) |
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
| TEST-FLAKY-JOURNEY | Fix the test that fails now and then: `test_discovered_outputs_journey_passes_on_an_isolated_output_tree` (seen on main at dce9f6a9 and in PR 880) | ready | No prompt written | [research](research/repo_audit.md) |

## Phone redesign

Shared rules, and the packages to split first: [packages-phone.md](packages-phone.md).

| Id | Outcome | State | Waits on | Detail |
|---|---|---|---|---|
| PHONE-UX-08 | Last-decision bar | ready | | [prompt](packages-phone.md) |
| PHONE-UX-09A | Lane items and clip review on the shared layout | ready | Split it first | [prompt](packages-phone.md) |
| PHONE-UX-09B | Compare, stage pairs and clip groups | waits | PHONE-UX-09A | [prompt](packages-phone.md) |
| PHONE-UX-10 | Small picture first, and a run-end summary | ready | | [prompt](packages-phone.md) |
| PHONE-UX-11 | Info sheet and zoom in place | ready | | [prompt](packages-phone.md) |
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
| PHONE-PICK-ALL | The clip and follow pickers search every group, not the newest 8 (left by LEARNED-FIX-1) | ready | No prompt written | [research](research/phone_redesign.md) |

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

## Closed

| Id | How it closed |
|---|---|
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

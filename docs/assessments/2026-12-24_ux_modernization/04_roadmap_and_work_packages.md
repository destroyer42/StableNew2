# 04 — Re-prioritized roadmap and work-package backlog

StableNew UX modernization assessment, 24 December 2026. Part 4 of 7.
**Nothing here is started.** Every package is a proposal waiting for Rob's yes. Evidence is in part 2, the design in
part 3, the owner decisions in part 7.

**This is a plan to consolidate the roadmap, not 28 new commitments.** Eleven open rows fold into these cards
(section 3.3), fourteen look delivered already (section 3.6), and each card is approved one at a time. Of the 28,
22 are the first proposal. Three are parts of those moved earlier (UXM-08, 09, 26). One has no app code (UXM-17).
One answers Rob's question about ratings (UXM-18). One is an unscheduled placeholder (UXM-32). Nothing becomes a
roadmap row before Rob says so.

Revised on 24 December after a second review (part 7 section 4.1): order, the identity tests, evidence levels, the
lock, optional proof runs, earlier simplification, and the Codex model for each card.

## 1. Rules for the order

1. **Truth before layout.** A screen that says the wrong thing is fixed before any screen is moved.
2. **Contracts before screens.** The pin and the stamp come before the pages that show them.
3. **Small and reversible.** Each package is one PR, or one for the PC and one for the phone. Each can be backed out.
4. **PC and phone together.** A package that changes what a user sees names both sides.
5. **Fold in, don't add.** Where an open roadmap row already covers part of a package, the package absorbs or joins it.
6. **Old data keeps working.** Every package says what happens to existing packs, recipes, jobs and records.
7. **No package waits for the farm.** The farm's back-end work carries on beside this plan.
8. **Simpler early, but never before truthful.** The short form and the readiness line follow the summary (UXM-05),
   not the recipe lifecycle. Controls are folded away only once the summary shows every value they set.
9. **Job identity is left alone.** No package rewrites a stored job record. New metadata is written before a job is
   frozen. "Nothing changed" is proven on what runs, not on job hashes (part 3 section 5.4).
10. **Layout is decided by trying it.** No regroup before three clickable mockups are tried on real tasks.

## 2. The order at a glance

```
 TRANCHE 0  test, check, reconcile, decide (no app code)
   The tester's essential tests RT-01..07, RT-09 (part 6)     which build the phone really runs (RT-10, first half)
   roadmap reconciled with main and the open PRs           why 389 picture jobs were cancelled (a read of records)
   Rob's decisions D1, D5, D9, D11, D13 (part 7)

 TRANCHE 1a  truth  (= course A)                        alongside, no app code:
   UXM-01 video status + summary  --+                     UXM-10 design of the recipe lifecycle
   UXM-02 labels and messages     --+-- four small PRs    UXM-17 three clickable layout mockups
   UXM-03 counts and empty states --+                     UXM-18 scored ratings, and one model sweep
   UXM-04 one pack list           --+                            (design note, then one run)
   UXM-05 what will run, and why (PC, then phone)

 TRANCHE 1b  one rule, then a simpler normal run        all after UXM-05
   UXM-06 phone jobs independent of the PC's page       (needs D3)
   UXM-07 one settings rule for Generate and Pipeline   (needs D4)
   UXM-08 short form for routine runs                   UXM-09 one readiness line per job
   UXM-26 why work is cancelled (the report first; a reason tap only if the records cannot tell)
   UXM-20 one Queue and History page      <-- as soon as no FARM-2 package holds the same files; after RT-08

 TRANCHE 2  recipe lifecycle  (core of course D)        after UXM-10 is approved
   UXM-11 pin and lock --+--> UXM-13 states and levels on PC and phone --+
   UXM-12 stamp ---------+--> UXM-15 evidence levels and checks ---------+--> UXM-14 badge and recipe-led form
                         +--> UXM-16 results per recipe revision
   RT-05 part B on the UXM-17 mockups  -->  decision D2: which layout

 TRANCHE 3  one spine
   UXM-21 regroup (needs D2)          UXM-22 one word, one meaning     UXM-23 Engine Settings in sections
   UXM-24 sequences in three steps    UXM-25 action bars grouped

 TRANCHE 4  production at scale
   UXM-30 batch from a published recipe, no proof run         (after UXM-14)
   UXM-31 runs and exceptions                                 (after UXM-20)
   UXM-32 design of a production plan                         (not scheduled; part 3 section 8.2)
```

**First to approve:** tranche 0, then UXM-01 to UXM-05, with the UXM-10 design and the UXM-17 mockups alongside. Four
of the five are small and visible within days of starting. UXM-05 is the first large one and the most valuable.

**The layout decision (D2)** is taken after Rob has tried the three mockups, not at a fixed tranche. If that trial is
not clear-cut, it waits for real use of tranche 2.

**AUDIT-26** must run with no other package open (about 160 files). Place it between tranches, not inside one.

## 3. Reconciling with the existing roadmap

`docs/roadmap/ROADMAP.md` says it was reconciled at `d9e455e52`, 36 commits behind `main` when read and 40 by the
evening. Row states below come from that file as read on 24 December (`evidence/S7_roadmap_extraction.md`). They are
re-checked against `main` and the open PRs in tranche 0, before any card becomes a row.

### 3.1 Continue unchanged

| Rows | Why |
|---|---|
| HELP-WIKI-REST, -LEFT, -CHOICES | Help is the base for any relabelling. UXM-22 must follow their titles, not fight them |
| CHAR-TRAIN-3B to 7, CTW-2 to 7 | The character journey is in flight and this plan does not redesign it |
| VIDEO-05A to D | Sequence engine work. UXM-24 waits for 05D or joins it |
| The FARM order as written | Part 3 section 8: the UI follows the farm, never leads it |
| COMFY-* rows | Engine work; independent |
| PC-CATCH-UP, PC-RATE-CLIPS, PHONE-KEEPERS-PC | They close PC and phone gaps this plan also wants closed |
| MATRIX-M8 | Its loop is the natural runner for the GPU checks in UXM-15 |

### 3.2 Accelerate

| Row | Why now |
|---|---|
| ENGINE-SETTINGS-WINDOWS (ready) | Pairs with test RT-01, which settles the tester's UX-03 |
| FAVOURITES-FALL (ready) | Explains how favourites behave today; input to the pin (UXM-11) |
| LIMITS-ONE-TABLE (ready) | Ends limits written twice (S-11) before more summary work lands on them |
| PHONE-STORYBOARD-RUN, PHONE-FILM-JOIN | Both wait on rows that are already closed. Largest accidental phone gap (S-18) |
| FARM-11 record the worker per output | `worker_id` is empty on every job. Cheap, and it gives the WHERE line something true to show |
| RETIRE-VIDEO-LOW-YIELD (Rob) | One answer unblocks or removes three findings about native SVD |
| PC-LEARNED-PARSE (ready) | A 26.9 s median list load sits in the middle of the Improve area |
| A roadmap reconcile, and the phone deploy checks | 14 rows look delivered but open; the live phone build is unknown (S-17) |

### 3.3 Combine

| Existing row | Goes into | Reason |
|---|---|---|
| PMF-BATCH-SETTINGS, KLEIN-RECIPE-LISTS, MODEL-RECIPE-EXTRAS-LEFT | UXM-05 | Each asks for one sentence saying which setting won. UXM-05 is that, for every value |
| FORGE-SILENT-SETTINGS (the "show it" half), PC-UNREAD-CARD-SETTINGS | UXM-05 | A dropped or ignored setting is a source line: "not used" |
| PHONE-UX-16-GUARD-2 | UXM-22 | One vocabulary guard for both surfaces |
| ANALYTICS-3, CATALOGUE-VIDEO-RATINGS | UXM-16 | Same figures, keyed by recipe revision once the stamp exists |
| PC-DEAD-WIDGETS | UXM-25 | Same bars |
| HELD-BATCHES-CANCEL | UXM-30, UXM-31 | Same held-batch surface |
| CONTINUE-DIALOG-WORDS | UXM-24 | Same dialogs and words |

### 3.4 Defer

| Row or work | Until |
|---|---|
| FARM-5 Workers section | After UXM-23, so it lands in the new Settings section once |
| MODEL-PAGE-LEFT verdict prefill | After UXM-16 supplies figures per recipe |
| LEARNED-LEFTOVERS, other Learning page work | Only the parts that feed the recipe lifecycle. Learning use is low and falling |
| Fixes to native SVD (UX-04 text, UX-17 timing) | After the RETIRE-VIDEO-LOW-YIELD answer |
| New work on the Photo Optimize page | No jobs in 30 days. Label fix only (UXM-02) |
| AUDIT-30, CODE-HEALTH-7, FARM-7, PHONE-UX-30 | Stay held, for their recorded reasons |

### 3.5 Superseded

No open roadmap row is superseded. The tester's proposed packages are replaced as follows.

| The tester's package | Replaced by | Difference |
|---|---|---|
| UX-000 truth fixes | UXM-01 to 04 | Same content, four small PRs |
| UX-010 empty states, labels, scope badges, settings categories | UXM-02, 03, 05, 09, 23 | Split by file area |
| UX-020 workflow-release contract | UXM-10, 11, 12, 15 | Extends the recipe store; no new registry |
| UX-030 Workshop shell and promotion | UXM-13, 14, 15, 17, 21 | Promotion first. The room question is tried on mockups, not assumed |
| UX-040 Production projects and batches | UXM-30, 31; UXM-32 later | No Project record now. A production plan is kept for later |
| UX-050 unified timeline | UXM-24 | Wording and entry points; the two record types stay |
| UX-060 workers | FARM rows | No UX package; a label only |
| UX-070 rollout and retirement | Each package's migration line | Nothing is retired by this plan |

### 3.6 Close as stale (housekeeping for the orchestrator)

These rows show open but later commits appear to deliver them, judged from commit subjects only: HELP-WIKI-REST
(part), PHONE-LTX-LORA-RECIPE, CHAR-TRAIN-3B (part), QWEN-EDIT-APP, KLEIN9B-STEPS-28, KLEIN-GLOBAL-NEGATIVE,
PC-UNREAD-CARD-SETTINGS, FORGE-MODULES-IN-MANIFEST, MODEL-POLICY-SPLIT, COMFY-START-FAULTS, PHONE-E2E-STEADY,
AUDIT-25-DISPATCH, BACKUP-PHONE-UPLOADS, FARM-1A. Check each before closing.

## 4. Work packages

Each card is a proposal in short form. When Rob accepts one, its session writes it out in
`docs/CODEX_WORK_PACKAGE_TEMPLATE.md` form. **Models:** first Claude Code, following `docs/AI_MODEL_SELECTION.md`;
then Codex, where every card names GPT-6.2 Sol Medium or lower. Anything above Sol Medium on Codex needs Rob's
explicit approval first, and no card asks for it. That document's table still lists GPT-6.3 Astra for some kinds of
work; part 5 lists the correction (decision D11). **Size** is small (one short session), medium (one full session) or
large (two sessions or two PRs). **Evidence class** uses the template's words: implementation, demonstration,
qualification.

Common to every card: no change to the job path, job schema, queue or runner unless the card says so; no deploy and
no change to live data by the package itself; help for any new or changed setting, tab or phone screen in the same PR
(rule HW-2; labels and moves do not count); stop and report if the work needs a file another open package is changing.

---

### Tranche 1 — truth, then a simpler normal run

#### UXM-01 Video status and summary tell the truth
**P1 · Narrow · Sonnet 5.6 Medium / GPT-6.2 Sol Medium · small**
- **Outcome:** the clip page never says "ready" while Queue is off, and its summary always matches the shots that
  will be queued.
- **Evidence:** UX-01, UX-02 (part 2 section 3). No test pins either.
- **Scope:** one status source for the run bar; the shot panel tells the tab about add, remove, reorder, duplicate and
  length edits; "Queue 1 take" singular on Storyboard. **Not:** layout, engines, new controls.
- **Reuse and change:** `video_workflow_tab_frame_v2.py` (`_refresh_queue_gate`, `_run_summary_parts`),
  `video_workflow_run_summary_v2.py`, `video_workflow_sequence_panel_v2.py`, `storyboard_panel_actions.py`.
- **Collides with:** VIDEO-05C/D, CONTINUE-DIALOG-WORDS, PC-MOTION-CONTINUE-HELPERS (same tab file).
- **Risk / value:** low / high.
- **Docs and help:** correct any help text that quotes the old status line.
- **Tests and acceptance:** blocked gate shows only the block reason; after each shot edit the summary's shot count
  and seconds equal the draft's. Implementation, then demonstration by the tester (RT-09 repeated on the updated app).
- **Migration:** none. **Done:** tests green, RT-09 repeat passes. Normal review; merge when green.

#### UXM-02 Labels and messages that say what they mean
**P2 · Narrow · Sonnet 5.6 Low / GPT-6.2 Sol Low · small**
- **Outcome:** no raw config keys, no command-line instructions where a setting exists, no "WebUI" where Forge is meant.
- **Evidence:** UX-08, UX-10, UX-07 (the parts that are true), UX-04.
- **Scope:** Photo Optimize batch-edit labels; the Analytics empty message names Engine Settings, Paths, "Model
  catalogue folder" and opens it; Engine Settings status and image-backend help wording; Readiness labels and the
  stale support list in `operator_readiness_service.py`; SVD's "14 frames" text only if SVD stays. **Not:** behaviour.
- **Reuse and change:** `photo_optimize_editors.py:62-65, 222-224`; `analytics/model_catalogue.py:168-175`;
  `engine_settings_dialog.py:72, 193`; `operator_readiness_service.py:96, 428, 475, 757`.
- **Collides with:** HELP-WIKI-LEFT (wrong help text), ENGINE-SETTINGS-WINDOWS (same dialog).
- **Risk / value:** low / medium. **Docs and help:** help pages that repeat the corrected text.
- **Tests and acceptance:** label tests assert no visible caption contains a dotted config key; message tests.
  Implementation. **Migration:** none. **Done:** tests green.

#### UXM-03 Counts and empty states
**P2 · Narrow · Sonnet 5.6 Low-Medium / GPT-6.2 Sol Medium · small**
- **Outcome:** a count always equals what is listed, and a button that cannot work is off and says why.
- **Evidence:** UX-16 (a real bug), UX-11.
- **Scope:** Motion Library total and hidden count; Movie Clips Build, Storyboard preview, Review Compare and Make
  Video disabled with a reason until they can act. **Not:** removing actions.
- **Reuse and change:** `motion_library_contract.py:479-516`; `movie_clips_tab_frame_v2.py:513, 724`;
  `storyboard_tab_frame_v2.py:783`; the block-reason pattern already used by the clip page.
- **Collides with:** PC-RATE-CLIPS, PC-CATCH-UP (Review).
- **Risk / value:** low / medium.
- **Tests and acceptance:** contract test: total equals rows shown plus rows hidden, for ready-made and library items
  together; each listed button is disabled on an empty page and enabled once valid. Implementation.
- **Migration:** none. **Done:** tests green.

#### UXM-04 One pack list
**P1 · Narrow · Sonnet 5.6 Medium / GPT-6.2 Sol Medium · small**
- **Outcome:** a pack saved in Prompt can be chosen in Generate at once, with no trip to another page.
- **Evidence:** UX-06 (not a harness artefact).
- **Scope:** Generate's "Refresh lists" rescans the folder with the same function the Pipeline card uses (#1384);
  saving in Prompt updates the shared list. **Not:** the pack format; the Pipeline sidebar contract.
- **Reuse and change:** `batch_builder_dialog.py:357`; `prompt_tab_frame_v2.py:1701, 1979-2008`;
  `sidebar_panel_v2.py:1082`.
- **Collides with:** PMF-4, PMF-6 (pack editing on the PC); CODE-HEALTH-7 (held).
- **Risk / value:** low / high for first-run experience.
- **Tests and acceptance:** in the GUI harness, save a new pack in Prompt, open Generate, the pack is listed.
  Implementation, then the tester's repeat. **Migration:** none. **Done:** tests green.

#### UXM-05 What will run, and why
**P0 · Standard, design note first · Sonnet 5.6 High or Opus 5.6 High / GPT-6.2 Sol Medium · large (PC, then phone)**
- **Outcome:** before queueing, on PC and phone, every value that will run is shown with the layer that supplied it.
  A value replaced by a model's rules, or sent but not used, says so.
- **Evidence:** UX-05, S-03, part 2 section 5. Preview names three layers; the code has ten; no source is recorded.
- **Scope:** record the winning layer per field while settings are resolved; Preview shows "changed here", "replaced
  by rules" and "from the PC's page" by default, with "show all"; the phone summary groups values by source; the
  three-layer sentence and the PromptPack precedence doc are corrected. **Not:** changing which layer wins.
- **Acceptance case, from 23 December** (`evidence/L3_cancelled_jobs.md`): with "Override pack configs with current
  stages" ticked and a batch over several models, the summary says so in words before queueing: the page's values
  will run on every model, not each model's recipe. 328 jobs were queued that way and removed 40 minutes later.
- **Reuse and change:** `src/gui_v2/effective_settings.py`; `preview_panel_v2.py:261-270`; `pack_run_settings.py`
  (`decide_run_settings`, `RunSettings.over_pack`); `pack_model_batch_settings.py` (`decide_settings`);
  `apply_site_settings`; `compile_model_policy`; the phone summary and `docs/schemas/phone_contract/`.
- **Open design point:** whether the source map is kept in the job's record (so History can show it) or only shown
  at preview. Start with preview only. A job's identity is a hash of its whole record (part 3 section 5.4), so
  anything kept is written before the job is frozen and costs bytes on every job. Decide in the design note.
- **Absorbs:** PMF-BATCH-SETTINGS, KLEIN-RECIPE-LISTS, MODEL-RECIPE-EXTRAS-LEFT, the "show" half of
  FORGE-SILENT-SETTINGS, PC-UNREAD-CARD-SETTINGS.
- **Collides with:** LIMITS-ONE-TABLE (same summary), PMF rows, AUDIT-26.
- **Risk / value:** medium (it touches the resolve path on three routes) / highest.
- **Docs and help:** Preview help; phone summary help; `PROMPTPACKS_AND_PROMPTING.md` precedence section.
- **Tests and acceptance:** one test per layer proves it is named when it wins. A guard proves that what runs is
  unchanged for a fixed set of packs: the same inputs give the same execution values before and after, compared
  without job ids, seeds drawn afresh, times and any new block. Job hashes cannot be used for this: each contains
  its own job id. The phone's existing comparison is the model (`src/app/phone_control/run_pack.py:328`). A second
  guard proves stored old records still load and hash to their stored identity. A parity test proves PC and phone
  name the same sources for the same request, and that the jobs queued are the plan the summary showed.
  Implementation, then demonstration (RT-03 and RT-04 repeated).
- **Migration:** none. No stored record is touched. Old jobs show "source not recorded". **Done:** tests green; RT-04
  repeat shows better predictions than the baseline. **Gate:** Rob reviews the design note before code.

#### UXM-06 Phone jobs do not depend on how the PC's page was left
**P0 if RT-02 confirms · Standard · Sonnet 5.6 High / GPT-6.2 Sol Medium · medium · needs decision D3**
- **Outcome:** the same phone request gives the same job, whatever is on the PC's screen.
- **Evidence:** S-01, read in `src/app/site_phone_preview_host.py:141-177`.
- **Scope:** the phone pack compile takes stage switches, the override state and randomizer settings from the request,
  the pack, the recipe and application defaults, not from the live window. **Not:** the PC's own behaviour.
- **Depends on:** UXM-05 (the change must be visible), RT-02, D3. **Collides with:** AUDIT-27 (held), LIMITS-ONE-TABLE.
- **Risk / value:** medium, it changes results for some phone pack jobs / high for a phone-first owner.
- **Tests and acceptance:** compile one request under two different window states; the two sets of jobs run the same
  values (compared as in UXM-05, without ids and times). The jobs queued after the phone's "Queue" run what the
  summary showed.
- **Migration:** requests waiting for the PC compile under the new rule; the first summary after the update says what
  changed. **Done:** tests green; RT-02 repeat shows identical summaries. **Gate:** Rob's approval (behaviour change).

#### UXM-07 One settings rule for Generate and Pipeline
**P1 · Standard · Sonnet 5.6 High / GPT-6.2 Sol Medium · medium · needs decision D4**
- **Outcome:** the same pack and model give the same settings on both pages, and the "override" box means one thing.
- **Evidence:** S-02. Four named differences.
- **Scope:** both pages call one decision function; one label for the override box; any difference that remains is a
  line in the summary. **Not:** removing either page.
- **Depends on:** UXM-05, RT-03, D4. **Absorbs:** the rest of PMF-BATCH-SETTINGS.
- **Risk / value:** medium, some Generate batches will resolve differently / high.
- **Tests and acceptance:** a table test over pack and model cases: both pages produce equal values; a written list
  of every case whose result changed, for the release note. Implementation.
- **Migration:** saved packs unchanged. **Done:** tests green; RT-03 repeat shows no difference. **Gate:** Rob's approval.

#### UXM-08 Short form for routine runs
**P1 · Standard · Sonnet 5.6 Medium / GPT-6.2 Sol Medium · medium (PC), small (phone check)**
- **Outcome:** a normal picture or clip run shows the few choices it needs: what, how, how many, and where when
  there is a choice. Everything else is one click away. Nothing is removed.
- **Evidence:** a standard pack run faces 114 controls on Pipeline and 41 on Generate (part 2); UX-18; journey J1.
- **Scope:** on Generate and on the clip form, controls outside a short list fold under "More settings", in place,
  and stay as they are in Advanced. A folded control that is not at its default shows as a count on the fold
  ("3 changed"). The short list is fixed per form at first, chosen from the tester's register and RT-04. UXM-14 later
  takes it from the recipe's allowed changes. The phone's forms are checked against the same list.
  **Not:** removing or renaming a control, moving one to another page, or changing a default.
- **Depends on:** UXM-05, because a folded value must be visible in the summary. Pictures are best done after
  UXM-07; the clip form can go first. **Collides with:** PMF rows, VIDEO-05C/D, PC-LOOKS-1.
- **Risk / value:** low to medium (a control someone needs daily gets folded) / high: the first change a routine run
  feels.
- **Docs and help:** help for "More settings" on both forms.
- **Tests and acceptance:** every control in the tester's register for the two forms is still reachable; the fold state
  is remembered; the count on the fold equals the changed controls. Implementation, then demonstration: clicks and
  choices for a standard run, counted against the RT-03 and RT-04 baselines.
- **Migration:** none. **Rollback:** a setting shows everything unfolded.

#### UXM-09 One readiness line per job
**P1 · Standard · Sonnet 5.6 Medium / GPT-6.2 Sol Medium · medium**
- **Outcome:** each form and each summary says in one line whether this job can run now and, if not, the one thing
  to do about it.
- **Evidence:** S-08, UX-07, UX-20. Four places answer readiness today, about engines and not about the job.
- **Scope:** one function answers readiness for a draft job by calling the existing checks (engine up, model and
  LoRA files present, workflow nodes present); shown on the picture form, the clip form and the phone summary.
  **Not:** a new readiness store; new checks; blocking. It warns.
- **Reuse and change:** `operator_readiness_service.py`; the block-reason pattern on the clip page; the phone summary.
- **Depends on:** UXM-02 (wording). **Collides with:** COMFY-START-FAULTS, MISSING-FILES-VIDEO-CHECK, FARM-5.
- **Tests and acceptance:** readiness fixtures per engine and job kind; PC and phone give the same line for the same
  draft. Implementation. **Migration:** none.

#### UXM-20 One Queue and History page on the PC
**P1 · Standard · Sonnet 5.6 High / GPT-6.2 Sol Medium · large · brought forward from tranche 3**
- **Outcome:** one place for what is running, what needs the owner, what is next and what is done. The chip opens it.
- **Evidence:** S-06; about 30 identical controls on two pages; the chip opens a page hidden in Simple mode.
- **Scope:** move the embedded panels into one page; Generate and Pipeline keep a short "latest results" strip and a
  link; a "Needs you" section like the phone's; "Now" is built as a short list from the start, so a second running
  job needs no redesign. **Not:** any change to queue behaviour.
- **Reuse and change:** the existing panels and their single state; `QueueStatusChip`; `task_navigation_contract.py`
  (a new id appended; `LEGACY_TAB_ORDER` is not reordered); lazy tabs.
- **When:** it needs nothing from the recipe lifecycle, so it starts as soon as the files are free. **Before it:** RT-08.
- **Collides with:** the farm packages that turn the running row into a list and give cancel a job id (FARM-2A-3,
  2B, 2C; roadmap inbox, 24 December); AUDIT-26, PC-CATCH-UP, PC-RATE-CLIPS, HELD-BATCHES-CANCEL. Start in a gap
  between them, never beside them.
- **Risk / value:** medium (many tests reach into these panels) / high.
- **Docs and help:** a help page for the new tab; `GUI_Ownership_Map_v2.6.md`.
- **Tests and acceptance:** every queue and history action that exists today is reachable from the new page, checked
  against the tester's register; the two old pages no longer build the panels. Implementation, then demonstration.
- **Rollback:** a setting restores the embedded panels for one release.

#### UXM-26 Why work is cancelled
**P1 · Narrow · Sonnet 5.6 Low-Medium / GPT-6.2 Sol Low · small**
- **Outcome:** the reasons behind cancelled work are known before anything is built to prevent it.
- **Evidence:** S-15. 389 picture jobs (5.1%) were cancelled in 30 days; the cause is not recorded.
- **Scope:** step 1, in tranche 0, no code: read the records of those jobs (which batch, how long after queueing,
  from the PC or the phone, whether the same pack was queued again with other settings) and report. Step 2, only if
  the records cannot tell: when a batch is cancelled, one optional tap from a short list. Never a required box, and
  only reasons that something will act on. **Not:** a question on every cancel.
- **Collides with:** HELD-BATCHES-CANCEL, QUEUE-CANCEL-LATE-RESULT (Rob), the farm's cancel work.
- **Tests and acceptance:** step 1 is a report with counts. Step 2: a cancel stores its reason; skipping costs nothing.
- **Migration:** old cancels show "no reason recorded".
- **Step 1 result, 24 December** (`evidence/L3_cancelled_jobs.md`): all 389 were removed by hand, in seven episodes
  on five days. One evening, 23 December, holds 328 of them: a batch over many models, removed after 183 results
  from other models and queued again five minutes later with new numbers. Rob, the same day: a wrong setting for
  the batch, he thinks the "Override pack configs" box left ticked, noticed later. So the fix is the summary before
  queueing (UXM-05), not a question afterwards.
  **Step 2 is not recommended:** seven episodes a month is too few to learn from, and UXM-31 can report "removed
  and queued again with other settings" from the records, with no question asked.

---

### Tranche 2 — recipe lifecycle

#### UXM-10 Design: recipe lifecycle, evidence levels, pin, lock, stamp, allowed changes
**P0 for this tranche · Architectural, design only · Opus 5.6 High (Fable 5.2 High optional) / GPT-6.2 Sol Medium as a second reader · medium**
- **Outcome:** an approved design in `docs/work_packages/`, with acceptance contracts for UXM-11 to 16.
- **Must decide, contracts:** where decision rows live (recommended: the existing append-only Learning record log,
  as `learning_proposal_decision` does); the pin's format in `favorites.json` and what an older app version does
  with it; the lock's contents and how each file's identity is taken cheaply (digest, or name, size and date);
  the stamp's fields, and proof that it is written before the job is frozen on every submit path; what a replay's
  stamp says; whether the summary's source list goes into the record at all.
- **Must decide, rules:** the bar for each evidence level and what lowers one (decision D10), including whether an
  engine update does; the starting list of allowed changes per kind; whether a recipe's fixed value beats a pack's
  saved setting or the run becomes a trial; which revision a waiting phone request uses; the move of 73 favourites
  and their levels; how a result of a designed test (UXM-18) raises a level.
- **Must decide, words:** the vocabulary table that UXM-22 later applies: the names of the four states, the four
  levels and the three run labels (Trial, recipe run, Production), on PC and phone.
- **Must list:** every test or fixture that pins a job record's bytes or hash, since new jobs gain a block.
- **Not:** code. **Depends on:** D1, D5, D6, D10. **Collides with:** #1418, #1424 (recipes work in flight).
- **Tests and acceptance:** the design names its tests, including the two identity tests of part 3 section 5.4.
  **Done:** Rob approves the document. Design budget 30 KB.

#### UXM-11 Pin and lock the published revision
**P0 · Standard · Sonnet 5.6 High / GPT-6.2 Sol Medium · medium**
- **Outcome:** editing a recipe never changes later runs until the owner publishes the new revision, and the app
  knows what that revision ran on when it was published.
- **Evidence:** S-04. 0 of 73 favourites pin a revision. S-13 for the workflow digest.
- **Scope:** favourites carry a revision; the loader honours it (`ProfileRef` already can); an edit makes a Draft; the
  save dialog has two buttons, "Save" and "Save and use from now on", with nothing ticked beforehand; the lock is
  recorded at Candidate and at Publish (part 3 section 5.2); a note shows when a newer revision exists; one decision
  row per change; undo. **Not:** comparing the lock at queue time (UXM-15).
- **Reuse and change:** `src/generation_profiles/store.py`; `src/learning/proposal_decisions.py`; the profile strip;
  the phone recipe controls.
- **Depends on:** UXM-10; FAVOURITES-FALL first. **Collides with:** #1418, #1424.
- **Risk / value:** medium (a persistent file) / high.
- **Docs and help:** recipe help on PC and phone; `LEARNING.md` favourite wording.
- **Tests and acceptance:** edit a published recipe, queue a job, the job uses the pinned revision; publish, the next
  job uses the new one; undo restores; the move of old favourites is safe to run twice. Implementation.
- **Migration:** each favourite is pinned at the revision it resolves to today, with a "carried over" row. Behaviour
  on day one is unchanged. Each carries the evidence level its records support: the 73 "Recommended" favourites
  written on 24 December are Published and Untested (decision D6). **Rollback:** an older app reads a pinned
  reference correctly; verify in UXM-10.
- **Done:** tests green; RT-07 repeat passes.

#### UXM-12 One method stamp on every new job
**P0 · Standard · Sonnet 5.6 High / GPT-6.2 Sol Medium · medium**
- **Outcome:** every new job says which recipe revision it used or that it used none, the recipe's state and level
  at that moment, what it runs, and what was changed.
- **Evidence:** S-05. Four partial stamps; ordinary PC pack jobs and batch-file recipe jobs carry none.
- **Scope:** the builder writes the `method` block before the job is frozen, on every submit path; readers accept
  old and new stamps and treat a missing one as "not recorded". **Not:** adding the block to a stored job; rewriting
  or back-filling old jobs; a change to the record's top-level shape.
- **Why the care:** a job's identity is a hash of its whole record and is checked before follow-up jobs
  (`src/utils/njr_identity.py`, `src/app/site_phone_followup.py:134-171`). A block added later would break that.
- **Reuse and change:** `provenance.metadata`; `with_provenance_metadata`; `video_workflow_njr_builder.py:1180-1184`;
  `pack_model_batch_service.py:530-567`; `pipeline/recipe_extras.py`; the phone action references; the batch planner.
- **Depends on:** UXM-10. **Collides with:** AUDIT-26, AUDIT-27 (held).
- **Risk / value:** medium / high. It is what makes every later figure possible.
- **Tests and acceptance:** one test per job source proves the stamp. Identity: a fixture set of stored old records
  loads and hashes to its stored identity, and a follow-up from an old picture still verifies. Execution: the same
  inputs give the same execution values before and after, compared without ids, times and the new block. Tests
  that pin a record's bytes are updated on purpose, from the list UXM-10 makes. Implementation.
- **Migration:** none. No stored record changes. Old jobs lack the key.
- **Done:** tests green; a count query shows the stamped share of new jobs reaching all of them.

#### UXM-13 Recipe states and evidence levels on PC and phone
**P1 · Standard · Sonnet 5.6 Medium-High / GPT-6.2 Sol Medium · large (PC PR, phone PR)**
- **Outcome:** Draft, Candidate, Published and Retired are visible and changeable on both surfaces, each with its
  evidence level beside it, and every result card has one "Use these settings" action.
- **Evidence:** UX-15, S-16, journey J7.
- **Scope:** states and levels on the PC Recipes page (on top of #1418) and the phone Recipes section; an "Accept"
  act that records its basis; the promotion action on PC Review, Recent outputs and History and on phone Review;
  Learning's publish and "Accept a Learned card" make Candidates. **Not:** a new page; changes to Learning's evidence
  rules; the word Production on a recipe that is not Qualified.
- **Depends on:** UXM-10, 11. **Collides with:** #1418, #1424, MODEL-PAGE-LEFT, LEARNED-LEFTOVERS.
- **Risk / value:** medium / high.
- **Docs and help:** new controls need help in the same PRs; phone contract entry (the add-phone-control steps).
- **Tests and acceptance:** each transition writes one row and can be undone; PC and phone show the same state for
  the same recipe; the phone contract test passes. Implementation, then RT-06 repeat.
- **Migration:** existing recipes are Drafts, except the pinned ones, which are Published. Each shows the level its
  records support; none is raised by the move.

#### UXM-14 Trial, recipe run or Production
**P1 · Standard · Sonnet 5.6 Medium / GPT-6.2 Sol Medium · medium**
- **Outcome:** every summary, queue row and history row says Trial, or names the recipe with its level, or says
  Production. A form opened on a published recipe shows only what may vary, with "Change more settings…" for the rest.
- **Scope:** the badge, derived from the stamp; a filter by it; the short form of UXM-08 takes its list from the
  recipe's allowed changes. **Not:** hiding any control for good; Production for anything but a recipe qualified on
  the worker that runs the job.
- **Depends on:** UXM-08, 12, 13, 15. **Collides with:** UXM-20 (queue rows).
- **Risk / value:** low / high.
- **Docs and help:** badge and form help on both surfaces.
- **Tests and acceptance:** a job inside the allowed changes of a qualified recipe is Production; the same job on an
  untested recipe is a recipe run marked untested; one field outside makes it a Trial and the summary names the
  field; Advanced mode still reaches every control. Implementation.
- **Migration:** old jobs show no badge.

#### UXM-15 Evidence levels and checks
**P1 · Standard · Sonnet 5.6 Medium-High / GPT-6.2 Sol Medium · medium**
- **Outcome:** the owner sees how far each recipe revision is proven, and is told when something under a published
  recipe has changed.
- **Scope:** the level worked out from records (part 3 section 5.1); four checks without the GPU (same request
  twice, inside the limits, files present, nothing changed underneath); counts for proof batch, ratings and "ran
  on" from the stamp; at queue time the lock is compared with what is on the PC, and a difference is a named warning
  in the summary, a "to re-check" level and a line on the job; a rating set for a candidate goes to the phone's To
  Rate. Everything advises and nothing blocks. **Not:** a new test harness; reading the qualification ledger at run
  time; raising a level because a recipe was published.
- **Reuse:** the compile path; `learning/decision_rates.py`; rating tasks; the MATRIX-M8 loop for GPU runs; the
  existing notice that a clip recipe's LoRA file changed (#1410).
- **Depends on:** UXM-11, 12, 13. **Risk / value:** medium (a false "changed" warning teaches people to ignore it) /
  high: this is what stops a trusted method changing unseen.
- **Tests and acceptance:** each check and each level has a passing and a failing fixture; swapping a model or LoRA
  file under a published recipe gives the warning and lowers the level; publishing with a failed check records a
  warning and proceeds. Implementation; the first real candidate is the demonstration.

#### UXM-16 Results per recipe revision
**P2 · Narrow-Standard · Sonnet 5.6 Medium / GPT-6.2 Sol Medium · medium**
- **Outcome:** Analytics on PC and phone shows, per recipe revision: jobs, failures, keep rate, median time.
- **Scope:** figures from the stamp joined to ratings by job id. **Absorbs:** ANALYTICS-3, CATALOGUE-VIDEO-RATINGS.
- **Depends on:** UXM-12. **Collides with:** NEXT-TESTS-ON-ANALYTICS, PC-LEARNED-PARSE.
- **Tests and acceptance:** fixture jobs and ratings give the expected table; unstamped jobs are counted as "no recipe".

#### UXM-17 Three layouts to try
**P1 · Narrow, no app code · Sonnet 5.6 Medium / GPT-6.2 Sol Low · small to medium · can start in tranche 1**
- **Outcome:** Rob can click through today's layout, two rooms (course B) and one product (course D) on the same five
  tasks, on a PC screen and a phone screen, and say which he would rather work in.
- **Evidence:** the room question is not settled by usage figures (part 3 section 3.2); paper labels test where
  people look, not what the work feels like.
- **Scope:** three static click-through mockups with made-up data, kept outside `src/`. Each covers the same tasks:
  start an overnight run of 300 pictures, start a batch of clips, compare two models, promote a good trial, and
  recover a failed job. Each task shows the form, the summary, the queue and the result. Layout B is built over
  batches, without a project record. **Not:** app code; real prompts, pictures or job data; a fourth layout.
- **Depends on:** the draft words of part 3; better once UXM-10 has fixed them. **Feeds:** RT-05 part B, decision D2.
- **Risk / value:** low / high: it replaces an argument with a trial.
- **Tests and acceptance:** each of the five tasks can be finished in each mockup; the tester checks they are fair to
  all three before Rob sees them. Demonstration.
- **Done:** RT-05 part B is run and written up.

#### UXM-18 Scored ratings and a model sweep: design and a first run
**P1 · Standard, design note first · Opus 5.6 High (design), Sonnet 5.6 Medium (run) / GPT-6.2 Sol Medium · medium · can start in tranche 1**
- **Outcome:** per model, a table of what the ratings so far say and where they are silent; and one finished sweep
  on one model that shows whether a designed test finds a better recipe than today's, and what it costs to rate.
- **Evidence:** part 3 section 5.7. 12,308 ratings; five models hold 39% of them; 29 of 77 models have fewer than 20.
- **Scope:** (1) the observed table, read-only, from the Learning log and the job records. (2) A design note: the
  factors and their classes per model family, the balanced plan, the prompt panel (private, kept outside the repo),
  the blind rating set grouped by prompt, the paired comparison, the confirmation round, and how a result becomes a
  Candidate; the rule that narrows the next sweep, the share of wide settings it keeps, and the list of hypotheses
  with the bar a pattern must pass to join it. (3) One sweep on the most-used model, as a batch file through the
  idle-batch inbox, rated in To Rate.
  **Not:** a new runner, queue or rating store; a daily schedule before the first sweep is read; any recipe
  published by the app itself; a reason asked for a delete.
- **Reuse:** `learning/decision_rates.py`, `profile_publication.py`, `evidence_autopilot.py`, `two_axis_grid.py`,
  `prompt_model_matrix.py`; `src/app/batch_inbox/`; blind sittings; the bake-off's prompt-set pattern
  (`tools/qualification/img_bakeoff/plan.py:29`).
- **Joins or follows:** EVIDENCE-NEXT-TESTS, NEXT-TESTS-ON-ANALYTICS, MATRIX-M8 and M9, JOB-EVIDENCE-QUESTIONS (Rob),
  DEFECT-OUTLINE (Rob), AI-LOOK-AGREEMENT. **Collides with:** Learning page work in LEARNED-LEFTOVERS.
- **Depends on:** decisions D12 and D13. It needs no recipe lifecycle code; its result is more useful once UXM-13
  exists.
- **Risk / value:** medium (the rating load; a winner fitted to twelve prompts) / high: it is how a recipe becomes
  researched and not only liked.
- **Tests and acceptance:** the plan is balanced (each value of each factor appears equally often) and stays inside
  the model's rules; every setting uses the same seed per prompt; the rating set hides the settings.
  Demonstration: the first sweep's report with counts, the minutes Rob spent rating, and the confirmation result.
  The sweep runs as ordinary low-priority jobs; the app stays open.
- **Done:** Rob reads the first report and sets the pace, or stops it.

---

### Tranche 3 — one spine

UXM-20, the Queue and History page, was brought forward and is listed under tranche 1.

#### UXM-21 Regroup the PC navigation
**P2 · Narrow, then Standard · Sonnet 5.6 Medium / GPT-6.2 Sol Medium · medium · needs RT-05 (both parts) and decision D2**
- **Outcome:** the PC's areas follow the layout Rob chose in D2. If that is course D: Create, Review, Queue, Improve,
  Library, in the phone's words. If it is course B, this card is rewritten for two rooms over the same pages.
- **Scope:** step 1, handoffs report a failure instead of swallowing it, with tests. Step 2, regroup `TASK_GROUPS`
  and labels. Page ids and help ids do not change. **Not:** removing or merging pages.
- **Depends on:** UXM-20; PC-LOOKS-1 done first, since Rob is to look at the current layout there.
- **Collides with:** HELP-WIKI rows, CHAR-TRAIN and CTW (Character page), DESKTOP-LANE-CHECK.
- **Risk / value:** low if the single notebook stays / medium, to be proven by RT-05.
- **Tests and acceptance:** the "each page in exactly one group" test still passes; a failed handoff shows a message.
- **Rollback:** the old grouping stays selectable for one release.

#### UXM-22 One word, one meaning
**P2 · Narrow, mostly labels and docs · Sonnet 5.6 Low-Medium / GPT-6.2 Sol Low · medium**
- **Outcome:** "recipe" means a saved method and nothing else; "Parallel" is gone; Simple and Advanced are called views.
- **Evidence:** S-07, UX-09, UX-14.
- **Scope:** a short vocabulary table in the docs; labels on PC and phone follow it; the phone's vocabulary guard
  also checks PC labels. **Absorbs:** PHONE-UX-16-GUARD-2. **Not:** renaming stored keys or ids.
- **Collides with:** HELP-WIKI-LEFT (titles), PHONE-UX-16B (held).
- **Tests and acceptance:** the guard fails on a banned word in a label. Implementation. RT-13 before and after.

#### UXM-23 Engine Settings in sections
**P2 · Standard · Sonnet 5.6 Medium / GPT-6.2 Sol Medium · medium · after RT-01**
- **Outcome:** Engine Settings is five sections in place of one long dialog. The readiness line moved to UXM-09.
- **Evidence:** UX-20, and UX-03 once RT-01 reports.
- **Scope:** a section list (Engines, Paths, Review, Privacy, Workers) with the same keys and file; Escape closes
  the dialog; any scaling fix RT-01 calls for. **Not:** new settings.
- **Absorbs or follows:** ENGINE-SETTINGS-WINDOWS. **Later:** FARM-5 lands in the Workers section.
- **Tests and acceptance:** every setting key present before is present after. Implementation, then RT-01 repeat.
- **Migration:** settings file unchanged.

#### UXM-24 Sequences in three steps
**P2 · Standard · Sonnet 5.6 Medium / GPT-6.2 Sol Medium · medium**
- **Outcome:** planning shots, growing takes and joining clips read as three steps of one job, on PC and phone.
- **Evidence:** UX-13, UX-14, S-18.
- **Scope:** wording and entry points; a "pick a clip" button on Continue that opens Recent outputs filtered; the
  phone gains run and join through the existing rows PHONE-STORYBOARD-RUN and PHONE-FILM-JOIN. **Not:** merging the
  two record types.
- **Depends on:** VIDEO-05D, or join it. **Absorbs:** CONTINUE-DIALOG-WORDS. **Collides with:** MOVE-EDITORS, REFPACK-UI.
- **Tests and acceptance:** RT-13 comprehension improves against its baseline; existing storyboard tests pass.

#### UXM-25 Action bars grouped, not thinned
**P3 · Narrow · Sonnet 5.6 Low-Medium / GPT-6.2 Sol Low · small**
- **Outcome:** the few actions used most are in view; the rest are one click away under "More". None is removed.
- **Evidence:** UX-18. **Absorbs:** PC-DEAD-WIDGETS.
- **Scope:** Recent outputs and the Review picture row. **Not:** removal without use data.
- **Tests and acceptance:** every action in the tester's register for those bars is still reachable.

---

### Tranche 4 — production at scale

#### UXM-30 Batch from a published recipe
**P1 · Standard · Sonnet 5.6 High / GPT-6.2 Sol Medium · large**
- **Outcome:** the owner starts a large run from a published recipe and comes back to results and a short list of
  exceptions.
- **Evidence:** S-15 (5% of picture jobs cancelled). UXM-26 read those jobs (`evidence/L3_cancelled_jobs.md`): 328
  of the 389 were one batch queued with a wrong setting and removed when Rob noticed. No run was found wrong from
  its first results. **So no proof run is built.** A proof that passes on "all finished, no failure" would have let
  that batch continue; the fix is the summary before queueing (UXM-05) and the Trial label (UXM-14).
- **Scope:** a batch started from a published recipe on Create, PC and phone; counts come from the PC only. A batch
  that finishes clean on a named worker counts towards Qualified (UXM-15, decision D10). **Not:** a proof run
  before the batch; a release by hand; a Project record; a new queue.
- **Reuse:** `pack_model_batch_service.py`; `queue/batch_membership.py`; held batches; the phone's idle-batch
  approval; `ImageRecipeIntent`.
- **Depends on:** UXM-11, 12, 14. **Related:** PHONE-CLIP-BATCH-1000 (Rob), HELD-BATCHES-CANCEL.
- **Tests and acceptance:** a 36-item batch from a published recipe queues 36 with one batch id and the recipe's
  stamp on each; a failed item is in "Needs you" and the rest run on. Implementation, then qualification by RT-14
  with Rob's authorization.

#### UXM-31 Runs and exceptions
**P1 · Narrow-Standard · Sonnet 5.6 Medium / GPT-6.2 Sol Medium · medium**
- **Outcome:** after an unattended run the owner sees results and what needs him, per batch, in one place.
- **Scope:** "Needs you" on the Queue page lists failed and held items per batch with the existing retry; a batch
  line says made, kept, failed and waiting; a monthly figure of cancelled and failed work, by reason where UXM-26
  recorded one. **Not:** a reason question (UXM-26 owns that).
- **Depends on:** UXM-20, 26. **Tests and acceptance:** the list and the figures match fixture jobs.
- **Migration:** old cancels show "no reason recorded".

#### UXM-32 Design: a production plan (not scheduled)
**P3 · Architectural, design only · model chosen when it is scheduled · medium**
- **Outcome:** a design for a durable plan of what to deliver (characters, inputs, shots, counts, order, review
  gates, finishing steps) built on batch, Storyboard and lineage records. Part 3 section 8.2.
- **Not:** a second queue, compiler, job table or runner; a folder every quick job must be filed in; any code.
- **Depends on:** UXM-12 and UXM-30 in real use, and a measure of how sequences are really made by then.
- **Until then:** the earlier cards keep batch ids stable and the stamp naming the recipe revision, so a plan can
  be added without rework.

## 5. How success is measured

### 5.1 Six outcomes the plan is judged by

These come from the second review. Each is a pass or fail that a person can check.

| Outcome | How it is checked | Cards |
|---|---|---|
| Every queued job matches the plan that was approved, also when it was sent from the phone | The jobs queued run what the summary showed; RT-02 and RT-03 repeated show no difference | UXM-05, 06, 07 |
| Editing a recipe cannot change a trusted run unseen | RT-07 repeated; swapping a model or LoRA file under a published recipe gives a named warning | UXM-11, 15 |
| A routine job takes clearly fewer clicks and choices | Clicks and choices for a standard run, against the RT-03 and RT-04 baselines | UXM-08, 14 |
| A good trial becomes a reusable recipe in under two minutes | RT-06 repeated, on PC and phone | UXM-13 |
| An unattended batch is started, and the owner returns to results and a short list of exceptions | RT-14, with Rob's written yes | UXM-20, 30, 31 |
| The same approved method can be given to a qualified PC or Mac without knowing the worker's internals | Level shown per named worker; a job sent to a worker the recipe is not qualified on says so | UXM-15, then the FARM rows |

### 5.2 Measures and baselines

Baselines are given only where this assessment measured them. Targets are proposals for Rob to change.

| Measure | Baseline today | How to measure | Proposed target |
|---|---|---|---|
| First click lands on the right area, 8 tasks | Not measured | RT-05, before any regroup | Decided after the baseline |
| Time to a first valid queued picture from a new pack | Not measured | RT-04 walk, harness, stopwatch | Under 3 minutes (the tester's figure) |
| Controls touched to queue a standard pack run | Not measured. Pipeline shows 114 controls, Generate 41 | Count during RT-03 | Fewer than the baseline, with no control removed |
| Settings transparency | 0 values name their source; Preview states 3 of 10 layers | Summary inspection; RT-04 predictions | Every value names its source; predictions mostly right |
| Favourites that pin a revision | 0 of 73 | Read `favorites.json` | All |
| Jobs that record their recipe revision | Clips mostly; ordinary PC pack jobs none | Count jobs with the `method` key | All new jobs carry the block |
| Share of jobs that are recipe runs, and of those Production | Cannot be measured; proxy: 87% of sampled clips use one workflow | Count from the stamp | A majority are recipe runs, after tranche 2. No target for Production yet |
| Published recipes by evidence level | 73 of 75 picture recipes are untested (written by a script) | Count by level, monthly | Falling share of Published and Untested |
| Keep rate per recipe revision | Not measured here | UXM-16 | Reported monthly; no target yet |
| Owner actions per unattended batch | Not measured; proxy: 7 cancel episodes in 30 days, one of them 328 jobs (`evidence/L3_cancelled_jobs.md`) | RT-14; episodes a month, from the job records | Reported monthly; one month's data sets no target |
| Error recovery | 1.4% and 1.6% fail; share retried unknown | Query: failed jobs with a child job within a day | Reported; no target yet |
| Experiment to candidate | Not measured | RT-06 | Under 2 minutes, on PC and phone (the tester's figure) |
| PC and phone in step | 9 of 17 tasks complete on both; 4 limits written twice | Parity table, repeated per quarter | 13 of 17; no limit written twice without a tying test |
| Queue wait | Median about 1.8 hours | Job table | Reported only. It is capacity, not UX |

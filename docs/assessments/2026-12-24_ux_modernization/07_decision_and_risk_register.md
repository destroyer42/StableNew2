# 07 — Decision and risk register

StableNew UX modernization assessment, 24 December 2026. Part 7 of 7.

## 1. Decisions for Rob

Each has a recommendation. D1, D5, D9, D11 and D13 can be answered now. The others wait for a named test or result,
so that the answer rests on evidence. Revised on 24 December after a second review (section 4.1).

| Id | Decision | Recommendation | Evidence first | Unblocks |
|---|---|---|---|---|
| D1 | Direction: the recipe leads, with its state and its evidence level kept apart; the truth fixes come first; the layout is not decided now | Yes | None for the truth fixes | Everything |
| D2 | The PC's layout: today's, two rooms over batches (B), or one product in the phone's words (D) | D, unless Rob prefers another after trying all three | RT-05 parts A and B, on the UXM-17 mockups | UXM-21 |
| D3 | Phone pack jobs stop reading the PC's open page (stage cards, stage switches, randomizer) | Yes, cut the dependency. Second best: keep it and show it. Third: let the phone see and flip those switches | RT-02 | UXM-06 |
| D4 | One settings rule for Generate and Pipeline: which one wins on the four points where they differ | Pipeline's rule, with "apply the saved recipe" as an explicit choice on both | RT-03 | UXM-07 |
| D5 | Publishing a recipe on your own judgment is allowed. It changes the state, never the evidence level, which is shown beside it | Yes. It is what "Favorite for this model" does today, made visible. Automatic defaults from observed data stay forbidden | None | UXM-10, 13, 15 |
| D6 | How today's favourites carry over, including the 73 "Recommended" picture recipes set by a script on 24 December | Pinned and Published, each at the level its records support: the 73 are Untested. Rob may accept the ones he trusts in one act, recorded as "carried over, my judgment" | FAVOURITES-FALL result | UXM-11 |
| D7 | Native SVD: keep or hide (the open row RETIRE-VIDEO-LOW-YIELD) | No view. It decides whether the SVD findings are worth fixing | Use count for SVD, which this assessment could not get | UX-04 text, UX-17, RT-11 |
| D8 | Which PC-only things are meant to stay PC-only: grid and matrix experiments, engine settings, writing packs | Engine settings and pack writing stay PC-only; the one-variable test becomes the shared experiment on both | RT-10 | Parity target in part 4 |
| D9 | Go-ahead for tranche 0 (the tester's essential tests, the phone build check, the roadmap reconcile, the read of the cancelled jobs), then UXM-01 to 05 with the UXM-10 design and the UXM-17 mockups alongside; and whether this package goes to the repository as a docs-only PR | Yes to both | None | Start |
| D10 | The bar for each evidence level, what lowers one, and the words shown | Rendered: one finished job. Accepted: one act by Rob. Qualified: Accepted plus a clean proof batch on the named worker. A changed model, LoRA or workflow file lowers it to "to re-check"; an engine update shows a note only | The UXM-10 design | UXM-13, 14, 15 |
| D11 | Codex model rule: GPT-6.2 Sol Medium or lower in every card and brief; above that only with Rob's explicit approval; correct the table in `docs/AI_MODEL_SELECTION.md` | Yes. Every card here follows it. The rule was not found written in the repository | None | Every card; part 5 |
| D12 | Designed sweeps: the pace, the prompt panel, the score, and when a pattern becomes a hypothesis | One sweep first, on the most-used model, 150 to 200 pictures. Then two or three a week, not daily. Weights -1, +1, +2 with delete and favourite rates beside. A pattern needs 20 ratings a side over 5 prompt rows and 3 days | The first sweep's report | UXM-18 |
| D13 | Delete reasons: keep only those that start an action (face or eyes, hands, anatomy, artifacts) | Yes. Each action opt-in and at low priority. The typed note stays, unasked; the other chips go | A count of what each action would have queued last month | UXM-18; JOB-EVIDENCE-QUESTIONS |

**Answered, 24 December.** Rob was asked: "Do you approve the direction and the first steps, so that I hand them to
the orchestrator as roadmap inbox lines: [the tester]'s essential tests, the phone build check, the roadmap reconcile and
the read of the cancelled jobs, then cards UXM-01 to 05 with the lifecycle design and the layout mockups alongside?"
He answered: "Yes, I approve."

- **D1: yes.**
- **D9: yes for the go-ahead** (tranche 0, UXM-01 to 05, the UXM-10 design, the UXM-17 mockups). The other half of
  D9 was asked afterwards: "Should this package also go into the StableNew repository as a docs-only pull
  request?" Rob: "Yes." Part 5 section 6 says how it went in.
- **Still open:** D5, D11, D13 (can be answered now), and UXM-18, which is not among the approved steps.

If D1 is "no, I want the two rooms now": tranches 0, 1 and 2 are unchanged, because B needs them too. What changes
is tranche 3: UXM-21 becomes the two-room shell over batches. A Project record, if wanted, needs its own design
review first (UXM-32).

## 2. Risks

Likelihood and impact are words, not scores.

| Id | Risk | Likelihood | Impact | What reduces it |
|---|---|---|---|---|
| R1 | The lifecycle adds ceremony and gets bypassed | Medium | High | Publish is one tap from the save dialog; four states, not five; checks advise and never block; no ranges at first |
| R2 | Picture settings keep two homes, the pack and the recipe, and the confusion stays | High | Medium | UXM-05 shows both as named sources; UXM-10 must decide how they relate. The risk does not go away in tranche 1 |
| R3 | UXM-05 or UXM-12 changes what a job runs, or breaks the identity of stored jobs | Low | High | Two separate guards: execution values before and after, compared without ids, seeds and times; stored old records still match their stored identity. No stored record is rewritten. Any difference stops the package |
| R4 | UXM-06 or UXM-07 changes results Rob relies on | Medium | Medium | Owner decision first; the summary names what changed; a written list of changed cases |
| R5 | The pin makes rolling back to an older app version unsafe | Low | High | Verify in UXM-10 that the older reader honours a pinned reference; back up the favourites file before the move |
| R6 | Collisions with work in flight: #1418 and #1424 (recipes), VIDEO-05, HELP-WIKI, CHAR-TRAIN, AUDIT-26 | High | Medium | Each card lists its collisions; AUDIT-26 runs between tranches; stop if a file is already being changed |
| R7 | 28 cards on a roadmap with 368 open rows | High | Medium | It is a consolidation: eleven rows fold in, fourteen look delivered, each card is approved alone, and tranche 0 reconciles the roadmap first |
| R8 | The evidence is thinner than it reads: nothing was run, samples are the newest 300 jobs, live counts came from one read | Medium | Medium | The tester's tests; part 2 labels every claim; repeat the queries before acting on a number |
| R9 | The phone is on an older build than the code that was read | Medium | Medium | RT-10 records the build first; deploy before any phone acceptance |
| R10 | Regrouping breaks habit and about 37 test files | Medium | Medium | Gated on RT-05 and D2; page ids unchanged; old grouping selectable for one release; after PC-LOOKS-1 |
| R11 | "Production" on a badge promises more than a recipe has earned | Low | Medium | The word shows only for a recipe qualified on the worker that runs the job. Everything else is a recipe run with its level |
| R12 | The stamp and the source map grow the job table (66,727 jobs today) | Low | Medium | Measure in the design; keep the stamp compact; the source map may be preview-only |
| R13 | The farm arrives and recipes say nothing about workers | Low | Medium | "Ran on" is recorded from the start; FARM-11 accelerated |
| R14 | The first draft was one model's work, and nothing in it was run | Certain | Medium | A second review on 24 December changed it (section 4.1). The tester's tests and the mockups are the next outside checks |
| R15 | The PC matters more than assumed: picture jobs are mostly not from the phone | Medium | Medium | Every package covers both surfaces; RT-05 and RT-14 include the PC |
| R16 | A proof run does not cut cancelled work, because the cancels have another cause | Medium | Low | Settled 24 December: UXM-26 read the cancelled jobs and found no case for it. No proof run is built (UXM-30) |
| R17 | Tests on the live system disturb Rob's queue or expose private content | Low | High | Part 6's rules: read-only, Rob present, no queueing, no restart, labels and numbers only |
| R18 | A state and a level are two things to learn, and the words confuse | Medium | Medium | One line on screen ("Published, untested"); the words are fixed in UXM-10 and tried in the mockups |
| R19 | The lock warns too often, for a file that was only copied or re-saved, and gets ignored | Medium | Medium | Identity by content where that is cheap; the warning names what changed; one act accepts it; false warnings are counted in UXM-15 |
| R20 | The short form folds a setting that matters, and a run goes out with a value nobody saw | Medium | High | The summary comes first and shows every value; the fold shows a count of changed settings; nothing is removed |
| R21 | A sweep's winner is fitted to twelve prompts, or rating the sweeps is more work than Rob wants | Medium | Medium | A confirmation on new prompts and seeds before anything counts as researched; the first sweep measures the minutes; the pace is Rob's (D12) |
| R22 | Automatic actions on a delete reason fill the queue with jobs nobody wanted | Medium | Low | Opt-in per reason, low priority, a daily cap, and a count shown before one is switched on (D13) |

## 3. What is still unknown

| Unknown | Why it matters | Who settles it |
|---|---|---|
| Whether the Engine Settings window is cut off on real, scaled screens | The tester's UX-03 against the code | RT-01 |
| Whether picture jobs record the model file's hash, and what engine facts a job records | How exact "the same method" can be | UXM-10 |
| How many picture jobs start on the PC's Generate page, on Pipeline, or from batch files | Where picture work really happens | A query on job provenance |
| Keep rate by recipe | The output acceptance baseline | UXM-16. Ratings were counted per model on 24 December (part 3 section 5.7), not per recipe |
| Why 328 queued jobs were removed on 23 December and queued again with other numbers | Whether a proof run would ever help | Answered by Rob, 24 December: a wrong setting for the batch, he thinks the "Override pack configs" box left ticked (`evidence/L3_cancelled_jobs.md` section 4) |
| How long a blind set of 150 to 200 pictures takes Rob to rate | Whether sweeps can run weekly or daily | The first sweep (UXM-18) |
| Which tests and fixtures pin a job record's bytes or hash | New jobs gain a block, so those tests change on purpose | UXM-10 |
| How much Storyboard, Movie Clips and native SVD are used | Sequence work and D7 | A query; assembly has no source name in the job table |
| Which revision a waiting phone request uses | Whether "queue when the PC is back" is safe under a pin | UXM-10 |
| Which build the phone runs | Every phone result | RT-10 |
| Whether clip recipes are hand-made, as their 133 revisions suggest | The claim that clip recipes are the working promotion path | A look at their provenance |
| Whether the Operator Site is still used | S-10; the held row AUDIT-30 | Rob |

## 4. Critique, and what it changed

**What this is.** One model (Claude Fable 5.2) drafted the assessment and then argued against it from five positions.
That is self-critique. It is not an independent review by a second model or a person, and should not be read as one.
An outside review followed the same day and overturned parts of it. Section 4.1, at the end of this section, says
which. The rest is left as written, as the record of the first pass.

**Ranking before the critique.** 1 unpinned favourites; 2 settings truth; 3 phone reads the PC's page; 4 regroup the
navigation; 5 a Queue page; 6 lifecycle states; 7 truth fixes; 8 proof run.

**Ranking after.** 1 what will run, and why (UXM-05); 2 phone reads the PC's page; 3 the pin; 4 the stamp; 5 the
small truth fixes; 6 a Queue page; 7 lifecycle states; 8 proof run; 9 regroup the navigation.

| Position | Strongest objection | What changed |
|---|---|---|
| Skeptical product manager | "One user, 368 open rows, and you add a lifecycle and 22 packages. Where is the proof anyone needs more than tidy screens?" | The first tranche is course A and stands alone. Eleven rows are folded in. A decision point after tranche 2. "Validated" and number ranges were cut |
| Experienced operator | "I change a recipe from my phone at midnight. Do not make me fill in a form to use it." | Publishing became the existing Favourite plus a pin. "Use from now on" is one tick in the save dialog. Checks advise only |
| UX designer | "A badge is the weakest signal there is. And you are adding states to a word that already means six things." | The badge is paired with a form that changes shape. The vocabulary is decided in the design (UXM-10), before any state label ships. The layout question goes to a first-click test instead of being asserted |
| Software architect | "Free-form metadata is where contracts go to die. You have four stamps and propose a fifth. And decision rows in the Learning log tie recipes to Learning." | The stamp replaces the four; readers accept both during the change; one test per job source. Where the rows live stays open for the design. (The first draft said fingerprints stay as they are. Wrong; see 4.1) |
| Maintainer | "About 37 test files pin the page registry, and the queue panels are reached into from everywhere." | The regroup dropped from fourth to last and is gated. The Queue page has a rollback setting and a prior inventory test (RT-08). AUDIT-26 is placed between tranches |

**Assumptions I challenged and kept, with their weak points.**

- *Rob is phone-first.* True for clips (242 of the newest 300). Not shown for pictures (14 of 300). Risk R15.
- *The gap is trust, not navigation.* Rests on use shares and on the 73 favourites set in one day. RT-05 could still
  show navigation matters more than I think.
- *D is most of B.* True for the lifecycle, summary and Queue page. Not true for a Project record or pages listed
  twice, which only B needs.

**A correction made while writing.** A first draft said people save recipes by hand, citing 111 saved recipes. The
roadmap inbox shows 73 of the 75 picture recipes were written by a script on 24 December. The claim now covers clip
recipes only and is marked as an inference.

### 4.1 Second review, 24 December, and what it changed

A second reviewer read the package and Rob passed the review on. Each claim of fact in it was checked before it was
used. The review read documents; like the first draft, it ran nothing.

| Point of the review | Verdict | What changed |
|---|---|---|
| Little use of Learning does not show that Rob does not experiment; figures cannot settle the room question | Agreed | Part 3 section 3.2 reworded. The layout goes to three clickable mockups (UXM-17, RT-05 part B, D2) |
| Published is not proven | Agreed | State and evidence level are two things (part 3 section 5.1). "Production" only for a recipe qualified on the worker. The 73 favourites carry over as Published and Untested. Two save buttons, nothing pre-set |
| A job's identity is a hash of its whole record, so added metadata changes it | Agreed, and confirmed in `src/utils/njr_identity.py` | My guard "fingerprints equal before and after" could never have passed: the job id is inside the hash. UXM-05 and UXM-12 now have two tests, one for what runs and one for stored identity. Nothing is back-filled |
| A published method must not change when a pack, workflow or model file changes under it | Agreed | The lock (part 3 section 5.2), recorded in UXM-11 and compared at queue time in UXM-15 |
| Keep a production plan as a later capability | Agreed in part | Part 3 section 8.2 and UXM-32, unscheduled. No Project record now: none exists, and two rooms over batches need none |
| Proof runs optional, continuing by themselves; first find out why jobs were cancelled | Agreed | UXM-30 rewritten; UXM-26 reads the 389 cancelled jobs first. It did, on 24 December, and no proof run is built |
| Simplify earlier | Agreed in part | UXM-08, 09 and 20 moved forward. The short form still comes after the summary, because a folded value that no summary shows is hidden, not simplified |
| The Codex models named break Rob's rule | Applied | Every card names GPT-6.2 Sol Medium or lower. The rule is not written in `AGENTS.md` or `docs/AI_MODEL_SELECTION.md`, whose table still lists GPT-6.3 Astra: D11, and a row in part 5 |
| The order: tests, phone build and roadmap first | Agreed | Tranche 0, then 1a, 1b, 2, 3, 4 (part 4 section 2) |
| Six outcomes to judge the plan by | Adopted | Part 4 section 5.1 |
| Treat the cards as a consolidation of the roadmap | Agreed | Part 4's opening; R7 |

**Rob's question on ratings, the same day.** Scoring every past rating, a designed sweep per model, each sweep
narrowing the next, patterns as hypotheses, and reasons only where something acts on them: part 3 section 5.7,
card UXM-18, decisions D12 and D13. The counts there come from a read-only look at the rating log and job records.

**Ranking now.** 1 what will run, and why; 2 phone reads the PC's page; 3 the pin and the lock; 4 the stamp, with
its identity tests; 5 the small truth fixes; 6 the short form and the Queue page; 7 states and evidence levels;
8 the layout, by trial; 9 batches from a published recipe (no proof run, after the read of the cancelled jobs).

## 5. Stop conditions

| If | Then |
|---|---|
| RT-02 shows the phone summary does not change with the PC's page | Drop UXM-06 |
| RT-05 shows today's layout does as well as B and D | Drop UXM-21 |
| RT-03 shows Generate and Pipeline already agree | Drop UXM-07; correct part 2 |
| UXM-05's or UXM-12's guard finds a changed execution value, or a stored job whose identity no longer matches | Stop the package and report |
| UXM-26 shows the cancels were not about settings found late | Build UXM-30 without the proof run. **Met, 24 December:** the one large episode was a setting left on at queue time, so UXM-30 has no proof run |
| The first sweep costs Rob more rating time than he wants, or its winner fails the confirmation | Stop UXM-18 at the observed table |
| RT-05 part B shows Rob prefers two rooms | Rewrite UXM-21 for course B over batches; tranches 0 to 2 stand |
| UXM-10 finds an older app version cannot read a pinned favourite safely | Stop before UXM-11; design the rollback first |
| Any package turns out to need a second queue, job store, compiler or registry | Stop. That is a NO-GO under AGENTS.md; return for a design review |
| A package's files are being changed by another open package | Stop and re-sequence |
| A month after tranche 2, new work is not using published recipes | Stop tranche 4 and find out why |
| A test on the live system would need a restart, a queue hold or a saved setting | Do not run it; ask Rob |

## 6. What was not done

- No code, test, app, engine or phone was run. The rating log and the job table were read, read-only, for counts.
- No repository, branch, worktree or roadmap file was changed. Two lines were added to the roadmap inbox pointing
  at this package. The assistant's own notes gained two entries: the Codex model rule and Rob's view on delete
  reasons.
- No mockup was built. UXM-17 is a card, like the others.
- Nothing was deployed, retired or migrated.
- After Rob's approval on 24 December: ten more lines went to the roadmap inbox for the approved steps, and the
  cancelled jobs were read, read-only (UXM-26 step 1, `evidence/L3_cancelled_jobs.md`). A docs-only PR, from a
  worktree of its own, put a copy of the parts in the repository (part 5 section 6). Nothing else was started.
- CI, process ownership and security were not assessed (part 2 section 1.3).

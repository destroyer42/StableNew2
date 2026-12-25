# 03 — Target UX and product architecture

StableNew UX modernization assessment, 24 December 2026. Part 3 of 7. Evidence for every claim is in part 2.
All screens below are sketches. Names and numbers in them are examples, not data.

## 1. The decision

**Question.** What shape should StableNew take so that an idea can be tried, the result learned once, and then
produced reliably at scale without solving the same problem again?

**Answer in short.** Do not split the product into two rooms yet. Make the *recipe* the thing that carries the
difference between trying and producing, on the PC and the phone alike. Give recipes a small lifecycle, an evidence
level kept apart from it, a pin, a lock on what they run, a stamp on every job and a list of what may vary. Show,
before every queue, what will run and where each value came from. Then decide about rooms by trying three clickable
layouts on real tasks, because most of what a Production room needs is built by then.

**Two things this answer does not claim.** The usage figures do not settle the room question (section 3.2). And a
recipe says *how* to make something, not *what* to deliver: a production plan is kept as a named later capability
(section 8.2), not dropped.

## 2. What any design must keep

These are existing rules, not proposals. A course that breaks one is out.

| Rule | Source |
|---|---|
| One path: intent, compiler, job record (NJR), job service, queue, runner, artifacts and history. No second queue, runner, compiler or job store | AGENTS.md; `ARCHITECTURE_v2.6.md` |
| A job record is frozen. Replay makes a new record with a parent link | Same |
| Warn, don't block. A status is a warning; Queue on the summary is the recorded opt-in | Owner decision, 25 Nov; `src/pipeline/policy_warnings.py` |
| The PC is the authority. The phone gateway never is. The PC starts every sync | `docs/roadmap` phone decisions |
| The phone keeps five tabs in their order | Owner decision, 12 Dec |
| PC and phone stay in step. No PC-only feature, and the PC side is never dropped | Owner preference |
| A recipe can never widen what a model's rules allow | `src/generation_profiles/contract.py` |
| A job names its worker. No fallback to another worker | `ARCHITECTURE_v2.6.md` section 5.1 |
| Saved packs, recipes, media, old jobs and learning records stay usable | The brief |

## 3. The Workshop and Production idea, tested

### 3.1 What is right about it

The tension is real. Trying needs many controls and side-by-side comparison. Producing needs few controls and no
surprises. Today every page offers everything, so production work pays the price of experiment controls. The tester's
shared areas (Assets, Review, Catalog, Queue and History, Settings) and his handoff rule are right and are kept below.

### 3.2 Where it does not fit the evidence

1. **The split in real use is not by place.** 97% of jobs in 30 days are ordinary pack and clip jobs; formal
   experiments are 1.2%. Trials and routine work are made on the same pages, and no job records which it was.
   87% of sampled clips use one workflow. What separates a trial from production is whether a trusted recipe is in
   use, not which page is open. A caution: job counts overweight big batches. One overnight run is hundreds of jobs;
   an afternoon of trying is a few dozen. The figures do not show how Rob's time divides.
2. **A room is a choice made too early.** People find out a trial was good after it ran. Promotion is the valuable
   moment, and a room boundary puts a move across rooms exactly there.
3. **Formal experiments are little used, and the tool may be the reason.** Learning has 281 controls and 1.2% of
   jobs, falling, and has produced 3 profiles in total. That does not show that Rob seldom experiments: ordinary
   jobs may be trials, and Learning may simply cost too much effort. Working methods arrive another way: clip recipes
   are saved and revised by hand (36 recipes, 133 revisions), and on 24 December a script set a "Recommended" recipe
   as the favourite of all 73 picture models. The lesson is narrow: a Workshop built around today's formal
   experiment design would likely repeat its low use. A lighter way to try and compare is needed under any course.
4. **Clips are made on the phone.** 242 of the newest 300 clip jobs came from it. The phone has five fixed tabs. Rooms
   on the PC only would break "keep both in step"; rooms on the phone would undo an owner decision.
5. **The same form would live twice.** "Make Video" in Workshop and "New Batch" in Production both need the clip
   form. The navigation contract allows a page in one group only, handoffs fail silently when a page is not where
   they expect (S-09), and about 37 test files pin the registry.
6. **A project-shaped Production room needs a record that does not exist.** No project, order or campaign class is in
   the code, and a new store now is what the brief asks to avoid. This counts against course C, and against B only if
   B is built around projects. A Production room over batches needs no such record. What to deliver is a real later
   need and is kept (section 8.2).
7. **A third mode on top of two.** The app already has Simple and Advanced (stored as `workspace.mode`) and an
   "Advanced" group. Workshop and Production would be a third axis with similar words.

**What these points do not settle.** Points 1 and 3 rest on job counts and on one tool's low use. Points 4, 5 and 7
are about cost, not about what Rob would find easier. None of them shows that two rooms would work worse for him. So
the room question stays open until three layouts are tried on real tasks (section 6 and RT-05).

### 3.3 What replaces it

**Trial or production is a fact about a run, worked out by the app.**

- A run that follows a *published* recipe revision, changing only what that recipe allows, is a **recipe run**.
- Any other run is a **Trial**.
- A recipe run is called **Production** only when that recipe is *qualified* on the worker that runs it
  (section 5.1). Published says which method is in use. It does not say the method is proven.

The user never picks a room. They pick a recipe, or none. With a published recipe chosen, the form shows only what
may vary. "Change more settings…" opens everything, and the run becomes a trial, said in one line. Every result card
carries one promotion action. The same rule works on the phone with no new tab.

This aims to keep the calm of a production room and the freedom of a workshop without a choice between them. Whether
it does is what the layout test is for.

## 4. One mental model

Every job answers four questions. Each has one owner in the code today.

| Question | Thing | Owner (unchanged) |
|---|---|---|
| **What** to make | PromptPack rows, or a source picture or clip | Pack files; asset registry |
| **How** to make it | Recipe at a revision, pointing to a model profile or a video workflow version | `GenerationProfileStore`; workflow catalog; model profiles |
| **Where** it runs | The named worker | Job provenance (`worker_choice`) |
| **How many** | Rows by seeds by variations; a batch | Batch descriptor in job provenance |

The form, the summary, the queue and history all show these four in the same order.

## 5. From experiment to production

### 5.1 The lifecycle

Four states, held per recipe revision. The tester's "Validated" is not a state here. It is the evidence level, a second
fact shown beside the state (below).

```
            Save as recipe          Propose             Publish
  result  ---------------->  DRAFT  ------->  CANDIDATE  ------->  PUBLISHED  --->  RETIRED
                               ^                  |  checks run        |  pinned        ^
                               |   withdraw       |  and recorded      |  in use        |
                               +------------------+                    +-- replaced by a newer
                                                                           published revision
  Every arrow is one explicit act by the owner, recorded, and can be undone.
```

| State | Meaning | Who can run it |
|---|---|---|
| Draft | Saved, no promise. Today's "Save as Custom" and "Save as recipe…" make these | Anyone; runs are trials |
| Candidate | Proposed for production. Its fixed parts and allowed changes are recorded; checks can run | Anyone; runs are trials and count as evidence |
| Published | The revision new work uses. One per recipe (for pictures, one per model, as favourites are today). Says nothing about proof | Runs inside its allowed changes are recipe runs |
| Retired | Not offered for new work. Old jobs still replay | Replay only |

**Publishing is today's Favourite, with a pin and a record.** That keeps the change small: the favourites file
already says which recipe a model uses. It gains the revision number, and a decision row says who decided, when, and
on what basis.

**Published is not proven.** The state says which revision new work uses. How far to trust it is a second, separate
fact: the **evidence level**. It is worked out from records wherever it can be, and publishing never raises it.

| Evidence level | Meaning | How it is reached |
|---|---|---|
| Untested | No finished job is recorded for this revision | The start |
| Rendered | At least one job with this revision finished without failure | From the stamp on jobs. No act needed |
| Accepted | The owner looked at results and accepted the method | One explicit act, recorded with its basis: "my judgment", "observed ratings" or "controlled evidence" (a designed sweep, section 5.7) |
| Qualified on a named worker | Fit for repeat, unattended runs on that worker | A proof batch passed there with the lock of section 5.2 unchanged, and the owner accepted it. The exact bar is decision D10 |

- **Any state can have any level.** A recipe can be Published and Untested, and the screen says so in those words.
- **Publishing on judgment stays allowed** (warn, don't block). It sets the state and records the basis. It leaves
  the level where the records put it.
- **The word Production is earned.** A recipe run shows its recipe's level beside the recipe. Only a recipe that is
  Qualified on the worker running the job shows Production.
- **Levels can fall.** If something locked under the recipe changes (section 5.2), the level shows "to re-check"
  until the owner accepts again or a new proof batch passes.
- **Carry-over.** Today's favourites become Published at the revision they resolve to, with the level their records
  support. Old clip jobs carry an older recipe stamp and count; old picture jobs carry none. So the 73 picture
  favourites written by a script on 24 December carry over as Published and Untested. Rob can accept recipes he
  already trusts in one act, recorded as "carried over, my judgment" (decision D6).

Ran, liked and proven stay three different facts, as the tester's audit asks.

### 5.2 What is fixed, and what may vary

When a revision becomes a candidate, the app records its **lock**: everything that must stay the same for the method
to be the same method.

- a digest of the recipe's own content;
- what it executes: for clips, workflow id, version **and spec digest** (S-13); for pictures, model profile id and
  version;
- the identity of each file it loads: the model and every LoRA, by file digest where one is known, and by name, size
  and date where not;
- where it came from: the job or result it was saved from, a script, or typed by hand;
- **what may change** without leaving the recipe. The starting list is the one the batch file already uses for
  recipe jobs (`ImageRecipeIntent`): prompt, negative prompt, seed, size, source, mask and edit blocks. For clips:
  source, prompt, seed, and length within the workflow's limits. The owner can shorten or extend the list per recipe.
  Number ranges can come later; a list is enough to start.

Recorded on each job but not locked: the engine, its version and the worker. Locking them would flag every recipe at
each engine update. Whether an engine change should lower the evidence level is part of decision D10.

**A published method must not change silently because something under it changed.** Before queueing, the app compares
the lock with what is on this PC now. A difference is a warning in the summary that names what changed. It sets the
level to "to re-check" and is written on the job. It does not block (warn, don't block). The PC already says when a
clip recipe's LoRA file changed since it was saved (#1410, per the roadmap inbox); this is that check, widened and
recorded.

**A pack cannot change a recipe run silently either.** Where a pack's saved settings differ from a value the recipe
fixes, either the recipe's value wins or the run is a Trial and the summary names the field. Which of the two is for
the design package (UXM-10). Neither is silent.

### 5.3 Checks on a candidate

All checks advise. None blocks publishing (warn, don't block). The publish dialog lists each as done, failed or not
run, and records the basis: "my judgment", "ratings", or "controlled evidence". Checks and records move the evidence
level. Publishing does not.

| Check | What it does | Needs the GPU? |
|---|---|---|
| Same request twice | Compile the same inputs twice; the frozen values must match | No |
| Inside the limits | Compile at each end of the allowed changes; the model's rules and workflow limits must pass | No |
| Files present | Model, LoRAs and workflow nodes are on this PC | No |
| Nothing changed underneath | Compare the lock with the workflow and files on this PC now | No |
| Proof batch | A small batch finishes with no failure on a named worker. Qualified rests on this | Yes |
| Rated | Count and keep rate of ratings on jobs stamped with this revision | Rating only |
| Ran on | Which worker labels it has run on. Recorded, never required | No |

"Same request twice" is about the request, not the pixels. Identical pictures across engine or driver changes are not
promised and should not be claimed.

### 5.4 The stamp on every job

One block in `provenance.metadata`, replacing four partial stamps over time. The record's top-level shape does not
change, and old jobs simply lack the key.

**The stamp is not free, because a job's identity is a hash of its whole record**, this block and the job id
included (`src/utils/njr_identity.py`; `src/pipeline/njr_core_v26.py:1068-1076`). That hash is stored with the job,
written into each picture and manifest, and checked before a follow-up job is allowed
(`src/app/site_phone_followup.py:134-171`). So the stamp follows four rules:

1. **Written before the job is frozen**, by the builder, on every submit path. Never added to a stored job.
2. **Never back-filled.** No old record is rewritten. Its identity and its files stay as they are. Readers treat a
   missing stamp as "not recorded".
3. **Small and fixed in shape.** The per-field source list of the summary (UXM-05) is shown at preview. It goes into
   the record only if the design package shows it is worth its bytes on every job.
4. **Proven by two separate tests.** One shows that old records still load and still hash to their stored identity.
   The other shows that what runs is unchanged: the same inputs give the same execution values before and after,
   compared without ids, times and the new block. Two jobs never share an identity, so identities cannot be compared
   for this. The phone already compares "what the jobs run" without ids and seeds before it queues a pack
   (`src/app/phone_control/run_pack.py:328`); the second test can build on that.

```
method:
  kind:        picture | clip | sequence | edit
  recipe:      id, revision, digest          (absent when no recipe was used)
  state:       draft | candidate | published (as it was when queued)
  level:       untested | rendered | accepted | qualified   (as it was when queued, for this worker)
  runs:        workflow id + version + spec digest, or profile id + version
  lock:        unchanged, or the names of what differed from the lock
  changed:     only the fields that differ from the recipe
  outside:     changed fields that are not in the allowed list   (empty = recipe run)
```

This is a sketch for the design package (UXM-10), not a contract. The badge and every per-recipe figure are derived
from it. Nothing else stores "trial" or "production". What a replay's stamp says, the old state or today's, is for
UXM-10.

### 5.5 Improving without changing the past

| Case | Behaviour | Status |
|---|---|---|
| Finished jobs | Frozen record; replay uses frozen values | Exists |
| Queued jobs | Frozen when queued | Exists |
| A recipe is edited | New revision is a Draft. The published pin does not move | **New** (today the newest revision wins) |
| Batch files | Must name recipe and revision | Exists |
| Storyboards | Pin the workflow version; should also pin the recipe revision | Part exists |
| Phone requests waiting for the PC | Must compile against the revision named in the request | To verify in UXM-10 |
| A workflow graph, model file or LoRA file changes under a published recipe | Warning in the summary and on the recipe, naming what changed; level shows "to re-check"; offer to re-run checks | **New** (the LoRA case exists for clips) |
| A pack's saved settings differ from a value the recipe fixes | Never silent: the recipe wins, or the run is a Trial with the field named | **New**; which one is for UXM-10 |
| A newer revision exists | A note beside the recipe: "r5 is newer than the published r4" | **New** |

Saving costs no extra step for small work, and never publishes by default. The save dialog has two buttons: **Save**
(a Draft; nothing else changes) and **Save and use from now on** (publishes, after one line that says which revision
it replaces). No tick box is set beforehand. Publishing this way records the basis "my judgment" and leaves the
evidence level as the records have it.

### 5.6 What is canonical and what is a view

| Thing | Role after this design | Canonical? |
|---|---|---|
| PromptPack | What: words, rows, per-model sections. Its saved settings stay as a named layer and keep working | Yes, for content |
| Recipe revision | How | Yes. `GenerationProfileStore`, extended, not copied |
| Recipe state and pin | Append-only decision rows, plus the favourites pointer for fast reads | Rows yes; the pointer can be rebuilt from them |
| Favourite | The published pin for a model | A view of the pin |
| Startup defaults, last run, presets | Conveniences. Shown as an origin, never as a method | No |
| Video workflow catalog | The graph and its limits. Recipes point to it | Yes |
| Model profiles and rules | What is legal. Always win | Yes |
| Learning | The evidence log and the experiment designer. Its publish becomes one route to a Candidate | Yes, for ratings and evidence |
| Review | Where decisions are made. Feeds keep rate per recipe revision | Decisions live in the Learning log |
| Model choice | Offers that model's published recipe | A view |
| History, queue, batch summaries | Views of the job repository | No |
| Asset lineage | Parent job ids and file digests | Yes, in the job record and asset registry |
| Characters | Revisions in the same store. A recipe names one by id and revision | Yes |
| Motion assets | Motion Library. A job names one by id and digest | Yes |
| Job record (NJR) | What ran | Yes, frozen |
| Qualification ledger | Cited as evidence on a recipe. Never read at run time | Evidence only |

Nothing new is canonical. No new registry, compiler, job table or runner.

### 5.7 Evidence from ratings: observed and researched

Rob's question of 24 December: score every rating (delete -1, keep +1, favourite +2), average over all history, and
call the best settings per model "Researched". His own objection is right: what was tried most gets rated most, and
what was never tried can never win. The records show it. Of 12,308 rated pictures and clips since 18 November, the
five most-rated models hold 39% of those that name a model, and 29 of 77 models have fewer than 20 ratings.

So ratings give two kinds of evidence, and a recipe says which it has.

**Observed** (history). Useful as a map, not as proof.

- Score rated work only. An unrated picture is missing, not zero: 26% of last month's picture jobs have no rating.
- Compare inside the same model and the same prompt row, then average the differences. Otherwise a setting used on
  easy prompts looks good. The job record holds what is needed: model, steps, CFG, sampler, scheduler, size, seed,
  pack and row. 93% of ratings still have their job.
- Pull thin results towards the model's average, and always show the count. Three ratings must not outrank 300.
- Show the gaps. A table per model of which settings have ratings and which have none says what to test next.
- It raises no level above Rendered. `src/learning/decision_rates.py:12` already says this data is not controlled,
  and `src/learning/profile_publication.py` already builds advisory profiles from saved ratings. Build on both.

**Researched** (a designed sweep). This is what breaks the bias, because the app chooses what is tried.

| Rule | Why |
|---|---|
| The same prompts, and the same seed per prompt, for every setting in a sweep | Every comparison is like with like. Seed luck cancels, so a delete needs no reason |
| A balanced sample of the matrix, not all of it | 4 x 4 x 3 x 4 x 3 settings on 12 prompts is 6,912 pictures. About 16 to 24 settings, chosen so each value appears equally often, show which values help |
| Today's recipe is always one of the settings | The question becomes "is anything better than what I use?", and it steadies a strict or a generous day |
| Rated blind and shuffled, one prompt at a time | All versions of one prompt side by side, settings hidden. Faster and fairer. Keep, delete, favourite or undecided; undecided is missing |
| Jumps sized to the model | Ten steps is a large jump for a 30-step model and meaningless for a 6-step one. A sweep stays inside the model's rules |
| The shape follows the prompt; the pixel count varies | Otherwise the size factor measures cropping, not quality |
| Coarse first, then finer around the winners, then a confirmation on new prompts and seeds | Among 20 candidates the best always looks better than it is. Only what wins the confirmation is Researched |

- **Which model next** is chosen by use and by how thin its evidence is, not in turn. A model with fewer than 20
  ratings gets a short "does it work" pass first.
- **A sweep is ordinary jobs.** A plan becomes a batch file for the idle-batch inbox (`src/app/batch_inbox/`), runs
  at low priority through the one path, and is rated as a blind set in To Rate. No new runner or store.
- **What is new is small:** a plan with more than two factors (today's grids stop at two factors and 36 pictures);
  a table of sampler and scheduler classes and of step and CFG ranges per model family (none exists); a private
  prompt panel; the paired comparison.
- **The result** is a Candidate with the basis "controlled evidence". It reaches Accepted when Rob accepts it, and
  Qualified by the same proof batch as any other recipe. The app publishes nothing by itself.
- **The score.** The proposed weights are fine to rank by. A study of 21 December found keep to be a weak signal,
  so the delete rate and the favourite rate are shown beside the score, and the weights are tuned after one sweep.
- **Cost, plainly.** About 330 pictures and clips a day were rated since 18 November. A daily sweep of 288
  pictures would nearly double that. Start with two or three sweeps a week of 150 to 200 pictures, and
  set the pace after the first one (decision D12).

**From one sweep to the next** (Rob's follow-up, same day). Each sweep sets the ranges of the next.

- **Narrow where it mattered.** If steps did best between 20 and 40, the next sweep keeps the number of values and
  spreads them over 20 to 40, about three steps apart.
- **Only when the difference is real.** Today's recipe and two or three repeated settings in every sweep show how
  much ratings wander by themselves. A factor is narrowed when its best and worst values differ by more than that.
  A factor that makes no difference is fixed at its cheapest value and leaves the sweep.
- **Move, don't narrow, at an edge.** If the best value is the highest or lowest tried, the range shifts that way.
- **Narrow pairs together.** Steps with CFG, and sampler with scheduler, depend on each other.
- **Keep some wide settings.** About one setting in five stays far from the current best, so the search cannot
  settle on the first good region it met. This is the answer to the bias inside the sweeps themselves.
- **Stop.** When a finer sweep does not beat the last winner by more than the wander, that model is done and the
  confirmation runs. The model comes back when a new sampler, LoRA or engine version gives a reason.

**Patterns from ordinary ratings become hypotheses, not findings.** A sampler that keeps being favourited, or one
that keeps being deleted, earns a place in the next sweep. It does not change a recipe by itself.

- **A bar, because chance is busy.** With dozens of samplers, schedulers and models there are hundreds of pairs to
  look at, and after two or three sightings some will look perfect by luck. Proposed bar: at least 20 ratings on
  each side, over at least 5 prompt rows and 3 days, with the difference holding inside the same prompt rows
  (decision D12).
- **One list.** Each hypothesis is a line: what, on which model, how often seen, tested or not, and the result. One
  that failed a designed test stays on the list as rejected, so it is not raised again each week.
- **Already half built.** `src/learning/evidence_autopilot.py` proposes one-factor tests from the evidence
  catalogue. The list feeds it and the sweep. No second proposer.

**Reasons for a delete.** In a sweep none is needed. Elsewhere a reason earns its tap only if something acts on it.
Today nothing does: a reason only names a suggested rescue (`src/review/review_lists.py:47-74`), and since 12
December 11% of deletes carry one. So the list shrinks to reasons with an action. Face or eyes starts a face pass.
Hands starts a hand pass. Anatomy, the most used reason, runs the same settings with a new seed. Artifacts are
counted per setting, VAE and LoRA, and raise a flag when they cluster. Each action is opt-in and runs at low
priority (decision D13).

## 6. Four courses of action

### A. Tidy what exists

- **The user sees** the same 14 pages and 5 groups, with the wrong statements fixed and plainer labels.
- **Architecture:** one addition, a per-field origin at compile time.
- **Migration:** none. **Reversible:** fully.
- **Good:** lowest risk; every item is needed under any course.
- **Bad:** leaves silent recipe changes (S-04), unstamped jobs (S-05) and the missing lifecycle. "Learn once" is not met.

### B. Workshop and Production workspaces (the hypothesis; the tester's choice)

- **The user sees** a switch between two rooms plus shared areas: about 15 areas in place of 14 pages.
- **Mapping:** Generate becomes Quick Image and New Batch; Pipeline becomes a shared expert editor; Video Workflow
  becomes Make Video and a production form; Storyboard, Multi-shot and Movie Clips become Sequence Lab and Timeline;
  Learning becomes Experiments; Recipes becomes the Workflow Catalog.
- **Architecture:** the release contract (same as D), pages listed in two rooms, a second mode key. A project record
  is not required: the room can sit over batches, and a production plan (section 8.2) can follow later.
- **Migration:** medium. **Reversible:** yes, as long as no new record is added.
- **Good:** a clear story; a calm production room; matches how Rob framed the problem.
- **Bad:** section 3.2, points 2, 4, 5 and 7. Also touches almost every surface that other work is changing now.

### C. Rebuild around projects

- **The user sees** a project list; each project holds its plan, assets, shots, runs, review and deliverables.
- **Architecture:** a Project record, membership for jobs and assets, changes to queue grouping, review and the phone.
- **Migration:** high. 66,727 old jobs have no project. **Reversible:** least.
- **Good:** best for long multi-stage films and tracking deliverables.
- **Bad:** no evidence of project-shaped work today (15 pack groups in 30 days, no order record, assembly use unknown).
  It forces filing on quick work and is the largest new store.
- **Verdict:** not now. Revisit if sequence and assembly work becomes a main activity; measure it first.

### D. One product, led by the recipe (recommended)

- **The user sees** the same areas on PC and phone: Create, Review, Queue, Improve, Library. Forms open on a recipe
  and show only what may vary. A summary shows what will run and why. Results carry one promotion action. A badge
  says Trial, or names the recipe and its evidence level, or says Production.
- **Mapping:** every page stays reachable; section 7.4 gives the table.
- **Architecture:** extend the recipe store (state rows, pin, lock, allowed changes, evidence level); one stamp;
  per-field origin; one Queue page built from the two embedded panels; a navigation regroup that is a registry edit.
- **Migration:** low to medium, all additive. 73 favourites become pins at their current revision. No old job
  record is rewritten.
- **Reversible:** yes. The states are additive; the regroup is one file. A stamp, once written on a job, stays on it.
- **Good:** fixes the gap where the data says it is; identical on the phone; expert control kept; ships in small steps.
- **Bad:** less dramatic; depends on recipes being used for pictures, where packs also carry settings; adds a publish
  act and two words to learn (state and evidence level); does not yet track multi-stage deliverables (section 8.2).

### Comparison

Words, not scores. "Today" is the baseline.

| Criterion | A | B | C | D |
|---|---|---|---|---|
| Usability | A little better | Better for production, worse at promotion | Better for films, worse for quick work | Better |
| Finding things | Same | Unknown; needs RT-05 | Unknown | Better if RT-05 agrees |
| Owner steps per production run | Same | Fewer | Fewer once filed | Fewer |
| Repeatable results | Same | Better | Better | Better |
| Features kept | All | All, with care | At risk | All |
| Delivery risk | Low | High | Highest | Low to medium |
| Fit with the architecture | Fits | Dual pages; a new record only if built around projects | New record, wide change | Fits |
| PC and phone in step | Same | Worse, or reopens the five tabs | Worse | Better |
| Upkeep | Same | Higher | Highest | Lower (one queue page, one stamp) |
| Speed of the app | Same | Same | Unknown | Same |
| Fit with the roadmap | Fits | Collides widely | Collides widely | Folds into existing rows |

### Recommendation

**Course D, delivered as A first.** The first steps are course A in full, with a short form and one readiness line
brought forward so that routine work gets simpler early. The rest is D.

**D is also most of B.** The lifecycle, evidence levels, lock, allowed changes, stamp, summary and Queue page are
what a Production room would need. So the choice between D and B does not have to be made now, and should not be
made on paper labels. Three clickable mockups (today's layout, B and D; package UXM-17) are tried by Rob on five real
tasks: an overnight run of 300 pictures, a batch of clips, a model comparison, promoting a good trial, and
recovering a failed job (RT-05). Navigation is decided after that (decision D2). If a calm production room wins, it
is a view over what exists, not a rebuild.

## 7. The target experience

### 7.1 Areas

```
 PC today                                   PC target                         Phone (unchanged tabs)
 Create   Generate Prompt Pipeline Recipes  Create   Pictures Clips Sequences  Create
 Edit     Review  Photo Optimize                     Packs  [Pipeline] [SVD]
 Motion   Video Workflow  Library           Review   Review  [Photo Optimize]  Review, Lanes
          Storyboard  SVD  Movie Clips      Queue    Queue and History         Queue
 Learn    Learning  Analytics               Improve  Recipes  Tests  Analytics More > Improve
 Advanced Character Training                Library  Motion  Characters        More > PC
                                            (header) Settings  Help  Readiness More > This phone
 [ ] = shown in Advanced mode only
```

- Page ids do not change. Groups and labels do. Nothing is removed.
- "Sequences" holds Multi-shot, Storyboard and Movie Clips as three steps of one job: plan, grow, join.
- Simple and Advanced stay. Simple shows the recipe-led forms; Advanced adds the full editors.
- The regroup is package UXM-21 and waits for RT-05 and Rob's yes. Until then this column is one of three layouts
  to be tried, not the chosen one.

### 7.2 Screens

**Create, pictures (PC).** The four questions, then the truth, then one button.

```
 Create > Pictures
 +------------------------------------------------------------------------+
 | WHAT    Pack  [ Winter portraits      v ]   rows 1-12     [Edit pack]  |
 | HOW     Recipe [ Portrait XL   r4   PUBLISHED   v ] Qualified: This PC |
 |         You may change:  prompt  negative  seed  size                  |
 |         [ Change more settings... ]      (this run becomes a trial)    |
 | WHERE   This PC                                                        |
 | COUNT   12 rows x 4 seeds = 48 pictures     [ ] Proof run first (4)    |
 +------------------------------------------------------------------------+
 | WHAT WILL RUN                                 PRODUCTION  recipe r4    |
 |  Model     portraitXL_v9          from the recipe                      |
 |  Steps     30                     from the recipe                      |
 |  Size      832 x 1216             changed here   (recipe: 1024 x 1024) |
 |  Face fix  on                     from the pack                        |
 |  Sampler   set by the model's rules               (recipe asked: euler)|
 |  [ Show all 31 values ]                                                |
 |  About 48 x 18 s = 15 min of work, after 212 jobs ahead                |
 +------------------------------------------------------------------------+
 | Ready: engine up, model on this PC.                     [ Queue 48 ]   |
 +------------------------------------------------------------------------+
```

- One readiness line, about this job, replaces global engine words (UX-07, S-08).
- Each value names its source. A value the model's rules replaced says so.
- With an Untested recipe the same corner reads "RECIPE RUN  r4  untested", never "PRODUCTION".
- A normal run shows these few choices. Every other control stays, one click away under "Change more settings…"
  and in Advanced (UXM-08).
- "Proof run first" in the sketches is not built. Why 5% of picture jobs were cancelled (S-15) was read on 24
  December (UXM-26): 328 of the 389 were one batch queued with a wrong setting, and no run was found wrong from its
  first results. The summary before queueing (UXM-05) and the Trial label (UXM-14) are the fix. The proof batch
  that makes a recipe Qualified (section 5.1) is a different thing and stays.

**A result, anywhere (PC and phone).** One action replaces "Apply to Pipeline", "Save as Custom" and the rest.

```
 [Keep] [Delete] [Rework]                [ Use these settings v ]
                                           Make more like this now
                                           Save as a recipe (Draft)
                                           Propose as the next "Portrait XL"
```

**Improve, recipes (PC).**

```
 Improve > Recipes                               [Pictures] [Clips] [Characters]
 +-----------------------------+------------------------------------------------+
 | PUBLISHED                   | Portrait XL                                    |
 |   Portrait XL          r4   |  r4  PUBLISHED 12 Dec   QUALIFIED on This PC   |
 |   Full picture clip    r9   |  r5  CANDIDATE          RENDERED  (30 -> 24)   |
 | CANDIDATES                  |  r3  retired                                   |
 |   Portrait XL          r5   | Checks for r5                                  |
 | DRAFTS (41)                 |  [x] Same request twice                        |
 | RETIRED (12)                |  [x] Inside the limits                         |
 |                             |  [x] Nothing changed underneath                |
 |                             |  [ ] Proof batch            not run   [Run]    |
 |                             |  [ ] Rated     6 of 8 rated, 5 kept            |
 |                             | Used by   r4: 3,040 jobs    r5: 12 jobs        |
 |                             | Locked   workflow  model  2 LoRAs: unchanged   |
 |                             | May change   prompt  negative  seed  size      |
 |                             | [Accept r5] [Publish r5] [Withdraw] [Undo]     |
 +-----------------------------+------------------------------------------------+
```

**Queue (PC).** One page. The chip on the bar opens it.

```
 Queue                                                    [Hold all]  [Stop job]
  NOW        clip   Full picture r9   PRODUCTION   1:12 of about 2:30   This PC
  NEEDS YOU (2)
     Winter portraits: 3 of 48 failed            [Retry failed]  [See why]
     Proof run: 1 of 4 failed, 44 held           [Release 44]    [Cancel rest]
  NEXT (212)                                group by  [batch]  recipe  source
     Winter portraits   44 pictures   r4   PRODUCTION   starts about 01:40
     Try: 24 steps       8 pictures   r5   TRIAL
  DONE TODAY (431)   kept 212   deleted 96   not rated 123        [History >]
```

**Phone.** Same order, same words, inside the existing tabs.

```
 Create                            After "Check with the PC"
 +----------------------------+    +----------------------------+
 | Pack   Winter portraits  > |    | 48 pictures    PRODUCTION  |
 | Recipe Portrait XL r4      |    | Recipe  Portrait XL r4     |
 |   Qualified on This PC   > |    | Changed by you             |
 | You may change             |    |   Size 832x1216 (was 1024) |
 |   Prompt   Seed   Size     |    | From the recipe  (28)    > |
 | Change more...             |    | From the PC's page  (0)    |
 | [ ] Proof run first        |    | Warnings   none            |
 | [ Check with the PC ]      |    | [ Queue 48 ]     [ Back ]  |
 +----------------------------+    +----------------------------+
```

"From the PC's page" makes finding S-01 visible first. Whether to cut that dependency is Rob's decision (part 7).

### 7.3 Handoffs

The tester's rule is kept: an action that sends work to another page names where it went and lands there filled in.
Before any regroup, handoffs must stop failing silently (UXM-21 step 1).

### 7.4 The ten journeys, today and target

| Journey | Today | Target | Packages |
|---|---|---|---|
| J1 Pictures from a pack | Two pages, two rules, hidden layers | One short form, one rule, a summary with sources | UXM-04, 05, 07, 08 |
| J2 Try a change and compare | Learning page, or History tweaks of five fields | "Change more" on any form makes a trial; the phone's one-variable test on both; full designer stays in Advanced | UXM-14, 15 |
| J3 Edit a picture | Review, Photo Optimize, History | Review actions; lineage shown as a chain; Photo Optimize kept in Advanced | UXM-02, 25 |
| J4 Clips | Truth defects; four overlapping words | Fixed summary; recipe-led form; "Sequences" as plan, grow, join | UXM-01, 22, 24 |
| J5 Assemble | PC only | Join step in Sequences; phone join (existing row) | UXM-24 |
| J6 Characters | Ends at an export | Unchanged here; in-flight CTW and CHAR-TRAIN work continues | None |
| J7 Experiment to method | Five informal exits, no state | One promotion action; four states; an evidence level beside them; a lock; checks | UXM-10 to 16 |
| J8 Large unattended run | Cancel reasons unknown; failures spread over pages | Start a batch from a published recipe and come back to results and a short "Needs you" list. The summary before queueing says what will run | UXM-05, 20, 30, 31 |
| J9 Phone review | Strongest today | Adds the badge, recipe states and levels, summary sources | UXM-05, 13, 14 |
| J10 Setup | One mixed dialog; four readiness answers | One answer per job; sections; worker label | UXM-09, 23 |

## 8. Later capabilities the design leaves room for

### 8.1 A generation farm

The design must not make Rob the scheduler, and must not wait for the farm.

- **WHERE is a label, not a topology.** The form shows the worker the job names. It is editable only when the Mac
  pilot is on, as today.
- **A recipe records where it has run.** It never says "requires worker X" until named worker profiles exist (FARM-3).
- **Qualified is per named worker.** "Qualified on This PC" does not carry to the Mac. A job sent there shows the
  level the recipe has earned there. Once named worker profiles exist, "any worker this recipe is qualified on"
  becomes a choice the app can make, so the owner assigns approved work without learning a worker's internals.
- **COUNT is creative, never capacity.** Rows, seeds and variations. Workers never appear in a count.
- **"Parallel" goes.** On Storyboard it becomes "Alternatives (each from the same start)" and "Chain (each from the
  last)". Those are creative shapes; nothing runs at the same time today.
- **The Queue page already fits a second slot.** NOW becomes a short list. No redesign.
- **Not built here:** a worker picker, automatic placement, a fleet view, cancel of a sent job, fallback. Those stay
  with the FARM rows and their own qualification.
- **No package in part 4 waits for FARM-1B or FARM-2.** The farm's back-end work carries on beside this plan.

### 8.2 A production plan

A recipe says how to make something. It does not say what to deliver. For a film or a series that is a second thing:
which character, which inputs, which shots, how many, in what order, with which review gates and finishing steps.
This is kept as a named capability. It is not dropped, and it is not built now.

- **What it is.** A durable plan: a list of wanted items, each naming its inputs, its recipe revision, its count,
  what it depends on, and where a person must look before the next step runs.
- **What it is built from.** Batch descriptors, Storyboard plans and shots, lineage (parent job ids and file
  digests) and held batches. All exist. The plan compiles to ordinary jobs through the one path.
- **What it is not.** A second queue, compiler, job table or runner. Nor a folder every quick job must be filed in.
- **When.** After recipes are pinned and stamped, and batches run from them (UXM-30). A plan made of unpinned
  methods would repeat today's problem at a larger size.
- **What must stay open until then.** Batch ids stay stable and visible. The stamp names the recipe revision, so a
  plan can ask for one. Storyboard keeps its own records. The Queue page groups by batch.
- **First step when its time comes.** A design package (UXM-32, not scheduled) that starts from how sequences are
  really made by then, measured and not assumed. A Production room, if the layout test favours one, can sit over
  batches first and gain the plan later.

## 9. What not to build

| Not this | Why |
|---|---|
| A Project, Order or Campaign record, now | No evidence of need yet, and a new store. Kept as a later capability on existing records (section 8.2) |
| "Production" shown on an untested recipe | Published is not proven (section 5.1) |
| A proof run before a batch | No cancelled run in 30 days was found wrong from its first results (UXM-26). One released by hand would also break unattended runs |
| A second copy of any create page | Double upkeep; silent handoff failures |
| A new workflow registry, compiler, job table or runner | The existing ones extend; the brief and AGENTS.md forbid it |
| The qualification ledger as a run-time gate | Conflicts with warn, don't block |
| A Workers dashboard or automatic placement | Not qualified; FARM rows own it |
| A rewrite of the Learning page | Low and falling use. Route its exits into the recipe lifecycle instead |
| Merging or restyling native SVD | Its retire decision is open |
| A Qt port | Parked by an earlier decision; nothing here needs it |
| A "Validated" state | The evidence level says it, apart from the state, so neither blocks the other |
| Old job records rewritten to add the stamp | It would change their identity and break follow-ups (section 5.4) |
| Number ranges on allowed changes, at first | A list is enough to start |
| Fewer buttons as a goal | Group and order them (UXM-25); remove none without use data |

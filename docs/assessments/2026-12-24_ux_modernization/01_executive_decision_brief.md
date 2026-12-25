# 01 — Executive decision brief

StableNew UX modernization assessment, 24 December 2026. Part 1 of 7. Revised the same day after a second review
and Rob's question on ratings.
Label: **PARTIAL**. Code, documents and the job table were read at commit `a3d868eb1` (app 1.1.643). Nothing was run.
You approved D1 and the first steps of D9 on 24 December (part 7 section 1). Everything else below is still a
proposal waiting for your yes.

## The answer

**Do not split StableNew into Workshop and Production yet.** Make the recipe carry the difference, and decide the
layout by trying it.

- A run that follows a **published** recipe, changing only what that recipe allows, is a **recipe run**.
- Any other run is a **Trial**.
- **Published is not proven.** Beside its state, each recipe shows how far it is proven: Untested, Rendered,
  Accepted, or Qualified on a named worker. Only a run of a recipe qualified on the worker that runs it is called
  **Production**.

The app works this out. You never choose a room. You choose a recipe, or none. With a published recipe the form
shows only what may vary; "Change more settings…" opens everything and the run becomes a trial. Every result carries
one action to promote the settings that made it. The same rule works on the phone with no new tab.

Your tension is real and the plan is built around it. Whether it also needs two rooms is a question the figures
cannot settle. You settle it by clicking through three layouts on five real tasks.

## What the evidence showed

| Fact | Source |
|---|---|
| 11,224 jobs in 30 days. 97% are ordinary pack pictures and clips. Learning is 1.2% and falling | Job table |
| No job records whether it was a trial. Ordinary PC pack jobs do not record which recipe they used | Code |
| A model's favourite recipe follows the newest revision. 0 of 73 favourites pin one. Saving a recipe changes what the next job uses, with no publish step | Code; live recipe folder |
| On 24 December a script set a "Recommended" recipe as the favourite of all 73 picture models. The product has no place to record why, or that none has been run | Roadmap inbox |
| A pack job's settings pass through ten layers. The summary names three. No value shows where it came from | Code |
| A pack job sent from the phone is compiled with the PC window's stage cards, stage switches and randomizer as they were last left | Code; RT-02 confirms it live |
| Generate and Pipeline resolve the same pack differently on four points | Code; RT-03 confirms it |
| A job's identity is a hash of its whole record, checked before follow-up jobs. Stored jobs must never be rewritten | Code |
| 242 of the newest 300 clip jobs came from the phone, but only 14 of 300 picture jobs | Job table |
| A job waits about 1.8 hours and runs for seconds. About 1 picture job in 20 is cancelled; the reason is not recorded | Job table |
| 12,308 rated pictures and clips since 18 November. Five models hold 39% of those that name a model; 29 of 77 models have fewer than 20 | Rating log |
| The tester's 20 findings: 12 confirmed, 6 partly, 2 need a test, none already fixed | Part 2 section 3 |

So the gap is not that trial and production share a screen. It is that the product cannot say which is which, cannot
say why a value is what it is, and lets a method become the default without a record.

## Why not two rooms now

1. Trials and routine work differ by whether a trusted recipe is in use, not by which page is open.
2. You find out a trial was good after it ran. A room boundary puts a move across rooms at exactly that moment.
3. The formal experiment tools are little used. That may be the tools and not you, so a lighter way to try and
   compare is needed under any layout.
4. Clips are made on the phone, which keeps five tabs. Rooms on the PC only would break "keep both in step".
5. A room built around projects needs a record that does not exist. A room over batches does not, and stays open.

Everything a Production room would need (the pin, the lock, the stamp, states and levels, the summary, one Queue
page) is built by the recommended course anyway. So the layout is decided apart from it: three clickable mockups
(today's, two rooms, one product) tried on an overnight run of 300 pictures, a batch of clips, a model comparison,
promoting a good trial, and recovering a failed job. Nothing is lost by waiting.

## The four courses

| Course | In one line | Verdict |
|---|---|---|
| A. Tidy what exists | Fix what is untrue; change no structure | Do first. Not enough alone |
| B. Workshop and Production | Two rooms over shared parts (your hypothesis; the tester's choice) | Decide by trying it |
| C. Rebuild around projects | A project record owns packs, runs and results | Not now. A production plan stays a later design |
| **D. One product, led by the recipe** | States, an evidence level, a pin and a lock, a stamp, a summary that names sources | **Recommended, delivered as A first** |

## What you would see, in order

| Tranche | Result |
|---|---|
| 0. Ground | The tester's essential tests. Which build the phone runs. The roadmap brought level with main. Why 389 picture jobs were cancelled (read on 24 December: one evening holds 328 of them, a batch queued with a wrong setting; `evidence/L3_cancelled_jobs.md`) |
| 1a. Truth | Screens stop saying wrong things. Before you queue, on PC and phone, each value shows where it came from |
| 1b. A simpler normal run | Phone jobs stop depending on the PC's open page. One settings rule. A short form, the rest one click away. One readiness line. One Queue and History page, as soon as its files are free |
| 2. Recipe lifecycle | States and evidence levels. Favourites pinned and locked: a changed model, LoRA or workflow file under a published recipe is named before you queue. Every new job records its method. Keep rates per recipe revision |
| 3. One spine | The layout you chose. One word, one meaning. Engine Settings in sections |
| 4. Production at scale | A batch from a published recipe. One list of what needs you. Later, by its own design: a production plan |

28 cards in all, each one PR or a PC and phone pair. They consolidate the roadmap: eleven existing rows fold in,
and each card is approved alone. No card waits for the farm, adds a queue, store or compiler, rewrites a stored job,
removes a control, or retires a feature.

## Ratings as research

Your question of 24 December. Scoring every past rating shows what was tried, not what is best, as you suspected.
It still makes a useful map: per model, what the ratings say and where they are silent.

What makes a recipe **researched** is a designed sweep. One model. The same prompts and seeds for every setting. A
balanced sample of the matrix, not all of it. Today's recipe as the control. Rated blind. Each sweep narrows the
next and keeps some wide settings, so the search cannot close in on what was already tried. A pattern in everyday
ratings joins the test list after a set number of sightings. A winner must win again on new prompts. A delete
reason is kept only where something acts on it. Part 3 section 5.7; card UXM-18.

## What not to build

A second queue, job store, compiler or registry. A project record, now. Rooms, before the trial. A rewrite of
Learning. A new GUI framework. Number ranges on recipes. A proof run before a batch. Any screen that depends
on unqualified farm work.

## What I need from you

| Now | Later, after a named test |
|---|---|
| **D1** the direction: recipe-led, truth first, layout by trial | **D2** the layout (after you tried the three mockups) |
| **D9** go-ahead for tranche 0, then UXM-01 to 05, with the lifecycle design (UXM-10) and the mockups (UXM-17) alongside | **D3** cut phone jobs loose from the PC's open page (after RT-02) |
| **D5** publishing on your own judgment is allowed; it does not raise the evidence level | **D4** which settings rule wins for Generate and Pipeline (after RT-03) |
| **D11** Codex: Sol Medium or lower, written into the repository's model table | **D6** how today's favourites carry over · **D7** native SVD · **D8** what stays PC-only |
| **D13** delete reasons only where something acts on them | **D10** the bar for each evidence level · **D12** the pace of sweeps (after the first) |

## What could be wrong

- Nothing was run. Every "confirmed" means the code agrees with the tester, not that I saw it happen.
- The tester reports the Engine Settings window is cut off; the code and its tests say it fits. RT-01 settles it.
- The phone may be on an older build than the code I read. The build is recorded in tranche 0.
- The first draft was one model's work. A second review the same day found a real error in it (a test that could
  never pass, and a stamp that would have changed job identity unnoticed) and several overclaims. Part 7 section
  4.1 lists what changed. Neither review ran anything.
- A state and an evidence level are more to learn than one badge. The words are fixed in the design and tried in the
  mockups.
- A recipe lifecycle can become ceremony. Publishing is one button in the save dialog, and checks never block.

## Where to read more

| Part | What |
|---|---|
| 2 | Evidence, the 20 findings, 18 structural findings, where a setting comes from, ten journeys |
| 3 | The target design, the four courses compared, screens, ratings as evidence |
| 4 | Roadmap reconciliation and the 28 cards |
| 5 | Documents that are stale and how they get fixed |
| 6 | The tester's test brief (stands alone; 15 tests) |
| 7 | Decisions D1 to D13, risks, both reviews, stop conditions |

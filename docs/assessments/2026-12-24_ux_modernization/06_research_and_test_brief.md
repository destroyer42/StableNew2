# 06 — Research and test brief for the tester

StableNew UX modernization, 24 December 2026. This brief stands alone. You do not need the other parts to run it.

## 1. Why these tests

Your audit of 24 December gave 20 findings and recommended two workspaces, Workshop and Production. A code read of
the same build agreed with most findings, could not reproduce one, and found four structural problems behind them.
A decision is now needed between two shapes for the product:

- **B, two workspaces** (your recommendation), and
- **D, one product led by the recipe**: the same areas on PC and phone, where a run is a recipe run when it follows
  a published recipe and changes only what that recipe allows, and each recipe shows how far it is proven.

The tests below are the ones whose results would change that decision, or set the order of the work. **Please do not
repeat the audit.** Each test is narrow.

**Wanted first.** Before anything else: the essential tests, and the first line of RT-10, which build the phone is
on. That takes a minute and every phone result depends on it.

## 2. Rules for every test

| Rule | Detail |
|---|---|
| Build | Test the commit `main` is at when you start, and write it down. The assessment read `a3d868eb1` (app version 1.1.643). Record what the app's About or Update screen shows |
| Isolated first | Use your isolated harness unless a test says "live". The repository's own GUI harness is `GuiV2Harness` in `tests/helpers/gui_harness_v2.py` (fake runner, no live engine status) |
| The live app | Rob's running app and its folder (`StableNew-main`) are his working system with a queue that is usually busy. Touch it only in tests marked **Live**, only with Rob's agreement for that test, and never restart it |
| Never on live | Queue a job, hold or pause the queue, press Save or Restore defaults in a settings dialog, edit or delete a pack or recipe. The one exception is RT-14, which needs Rob's written yes |
| Data | Use made-up packs and recipes with names that start `RT-`. Remove them afterwards in the harness |
| Privacy | Report labels, counts, sizes and setting values. No prompt text, pictures, file names of Rob's work or people's names |
| Attempts | Run a step at most twice. If it still surprises you, stop that test and report |
| Do not fix | Report only |

**How to report.** One block per test:

```
Test id:            Date and time:          Build (About text and commit):
Surface:  harness / live PC / live phone     Screen size and Windows scale:
Result:   PASS / FAIL / BLOCKED / PARTLY
Numbers:  (the figures the test asks for)
Evidence: (file names of screenshots or notes)
Surprises: (see below)
```

**Surprises.** Anything this brief did not predict gets its own line: `SUR-<test id>-<n>`, the exact steps, what you
expected, what happened, and whether you saw it twice. A surprise is a result, not a failure of the test.

## 3. The tests at a glance

| Id | Resolves | Where | GPU | Needs Rob | Priority | Decision depends on it |
|---|---|---|---|---|---|---|
| RT-01 | Is the Engine Settings window really cut off? (your UX-03 against the passing tests) | Live, read-only, and harness | No | Yes, 10 min | Essential | Order of work |
| RT-02 | Does the PC's page state change what a phone request makes? | Live or phone test setup | No | Yes, 15 min | Essential | Yes |
| RT-03 | Do Generate and Pipeline give different settings for the same pack and model? | Harness | No | No | Essential | Yes |
| RT-04 | Can a person predict what will run? | Harness | No | 5 min, optional | Essential | Baseline |
| RT-05 | Which layout: today's, B, or D? Part A, where people look first. Part B, which one Rob would rather work in | A: paper. B: clickable mockups | No | A: 15 min. B: about an hour | A: essential. B: when the mockups exist | **Yes, the main one** |
| RT-06 | How hard is it today to make a good result the normal method? | Harness; phone part live | No | Phone part | Essential | Yes |
| RT-07 | Does editing a recipe change the next job without a publish step? | Harness | No | No | Essential | Yes |
| RT-09 | Before-pictures for the two clip page defects (UX-01, UX-02) | Harness | No | No | Essential | No |
| RT-08 | Are the two embedded queue panels truly the same? | Harness | No | No | Follow-up | No |
| RT-10 | What can the phone really do today, and which build is it on? | Live phone, read-only | No | Yes | Build number: first. The rest: follow-up | No |
| RT-11 | How long does the SVD page freeze on first open? | Non-live copy | Touches GPU memory | Yes | Follow-up | No |
| RT-12 | Which buttons are live on empty pages? | Harness | No | No | Follow-up | No |
| RT-13 | Do people understand the four sequence words? | Paper | No | Optional | Follow-up | No |
| RT-14 | How many owner actions does a 36-item run take? | **Live, real jobs** | **Yes** | **Written yes** | Follow-up | No |
| RT-15 | Contrast, small targets and hidden sections at Rob's real window size | Live, read-only | No | Yes | Follow-up | No |

Essential tests come before the decision. Follow-up tests set baselines or accept finished work.

## 4. Essential tests

### RT-01 Engine Settings: does it fit the screen?

**Decides:** whether your finding UX-03 is a defect on real screens or a measurement in the harness.

**The contradiction.** You measured about 1,376 px of dialog on a 1,032 px screen. The code gives this dialog a
scrolling body and a pinned button row, and caps its height at the monitor's work area minus 48
(`src/gui/engine_settings_dialog.py`, `pack_fitted`; `src/gui/screen_fit.py`). That was already in the build you
tested. The test that proves the cap fakes the screen size, and nothing tests Windows display scaling. So both can be
true. Two explanations fit: the 1,376 was the content's natural height, not the window's; or the cap is computed in
different pixel units from the window when Windows scaling is above 100%.

**Part A, live, read-only (with Rob, 10 minutes).**
1. Write down: monitor resolution, Windows scale (Settings, System, Display, Scale), which monitor the app is on,
   where the taskbar is.
2. Open Engine Settings from the main window. Do not change anything.
3. Without moving the window, answer:
   - Are Restore defaults, Cancel and Save fully on screen?
   - Does the mouse wheel scroll the body? Can you reach the last section?
   - Take a screenshot of the whole screen. From it, measure the window's outer height and the screen's height.
4. Close with **Cancel**. Then reopen and try the title bar X, then reopen and try Escape. Record which close it.

**Part B, scaling (not on the live app).** On a second monitor or another Windows machine, start a non-live copy and
repeat Part A at 100%, 125% and 150%. Windows scale is set per monitor; start the copy after setting it.
If the only machine available is Rob's, ask first and use a second monitor.

**Part C, harness.** Reproduce your 1,376 figure and report three numbers for the dialog: the window's actual height,
the window's requested height, and the inner content's requested height. Say whether the dialog was opened the way
the app opens it or built directly.

**Expected from the code:** buttons visible in Part A at 100%.

| Outcome | Meaning |
|---|---|
| A and B pass everywhere; C shows 1,376 was a requested height | UX-03 is a measurement. Close it; add a scaling test |
| A or B fails only above 100% | A pixel-unit fault at scaled displays. Fix with the settings work |
| A fails at 100% | The cap is not applied on the live path. A plain bug, high priority |
| Escape does nothing | Small separate defect; report it |

**Evidence:** the numbers; screenshots cropped to the window frame (the dialog shows folder paths; crop or blur them).

### RT-02 Does the PC's page change a phone request?

**Decides:** whether phone jobs must be cut loose from the PC's on-screen state. This is the largest open question
for an owner who works mainly from the phone.

**Why.** The code that prepares a phone PromptPack request reads three things from the PC's open window: the stage
cards, the stage on/off switches, and the randomizer (`src/app/site_phone_preview_host.py`, `compile_pack`).

**Where.** Either the repository's phone end-to-end test setup with a local gateway, if you can run it, or the live
phone and PC with Rob present. **No job is queued:** you stop at the summary every time.

**Start state.** Write down, on the PC's Pipeline page: whether "Override pack configs with current stages" is ticked;
which stages are on; whether the randomizer is on. You will put all three back.

**Steps.** For each state below, on the phone: Create, Prompt packs, the same pack, rows 1 and 2, nothing else
changed, "Check with the PC". Copy the summary: job count, every setting line, every "was / now" line, warnings.
Tap Back. Never tap Queue.

| State | On the PC |
|---|---|
| 1 | Override box off |
| 2 | Override box on, and Steps on the first stage card set to an odd value such as 17 |
| 3 | Override box off again; switch one stage (for example the upscale stage) the other way |
| 4 | As state 1, with the randomizer switched the other way |

Restore the start state. Confirm it matches your notes.

**Expected from the code:** states 2 to 4 can change the summary.

**PASS** (no hazard): all four summaries are the same. **FAIL** (hazard confirmed): any difference. Report the state
and the setting that moved. Setting values only; no prompt text.

### RT-03 Generate against Pipeline

**Decides:** whether the two pages must be given one settings rule, and which one.

**Where.** Harness. Preview only; do not queue. If your harness lists no models, say so and stop; the test then needs
a non-live copy with real model lists.

**Fixture.** A pack `RT-03-pack` with saved settings Steps 21 and CFG 6.5. A second model that has a saved recipe with
Steps 33.

**Steps.** For each case, set it up on Pipeline, tick "Show effective settings" in Preview and record Steps, CFG,
sampler, scheduler, size and job count. Then do the same on Generate.

| Case | Setup |
|---|---|
| 1 | The pack's own model. On Generate, the recipe box ticked, then unticked |
| 2 | The second model, the one with a saved recipe |
| 3 | A model with no saved settings of any kind |
| 4 | Case 1 with Pipeline's override box on and a stage card set to Steps 17 |

**Expected from the code:** the pages differ in some of the cases.

**PASS:** identical values on both pages in every case. **FAIL:** a table of the cases that differ. Also count, for
case 1, how many controls you touched on each page from choosing the pack to a valid Preview.

### RT-04 Can a person predict what will run?

**Decides:** nothing alone. It gives the baseline that the "what will run, and why" work must beat.

**Who.** You; one person who has not used StableNew, if you can; Rob for five minutes if he is willing.

**Steps.** Harness, Pipeline page, the `RT-03-pack` fixture, the second model. Start a stopwatch.
1. Before pressing Preview, the person writes down: Steps, CFG, sampler, size, which stages will run, and for each
   one where they think the value comes from (the pack, the recipe, the page, a default).
2. Press Preview, tick "Show effective settings", compare.
3. Stop the stopwatch when a valid Preview is on screen.

**Record:** how many of the six predictions were right; how many sources were right; the time; anything said aloud.
There is no pass or fail.

### RT-05 Which layout do people find things in?

**Decides:** the main choice. If B clearly wins, two workspaces go back on the table. If today's layout does as well
as either, regrouping is not worth doing. It has two parts. Part A can run now. Part B needs three clickable
mockups, which a later package builds; it is described at the end of this test.

**Part A. Where.** Paper or a static picture. No app. Draw each layout below as a simple row of headings with the page names
under them. Show one layout at a time. Change the order of the layouts between people.

**Layout T (today).**

| Create | Edit | Motion | Learn | Advanced |
|---|---|---|---|---|
| Generate, Prompt, Pipeline, Recipes | Review, Photo Optimize | Video Workflow, Library, Storyboard, SVD, Movie Clips | Learning, Analytics | Character Training |

**Layout B (two workspaces).**

| Workshop | Production | Shared |
|---|---|---|
| Quick Image, Edit Image, Make Video, Sequence Lab, Character Lab, Experiments | Projects, New Batch or Product, Timeline and Assembly, Runs and Exceptions | Assets, Review, Workflow Catalog, Queue and History, Settings and Workers |

**Layout D (one product).**

| Create | Review | Queue | Improve | Library | (header) |
|---|---|---|---|---|---|
| Pictures, Clips, Sequences, Packs | Review | Queue and History | Recipes, Tests, Analytics | Motion, Characters | Settings, Help |

**Tasks.** Read each aloud. Ask: "Where would you click first?" Record the first answer only, then a confidence from
1 to 5.

| # | Task | Right in T | Right in B | Right in D |
|---|---|---|---|---|
| 1 | Make 40 pictures from a pack you already trust | Generate or Pipeline | New Batch or Product | Pictures |
| 2 | Try that pack with a different model to see if it is better | Generate, Pipeline or Learning | Quick Image or Experiments | Pictures or Tests |
| 3 | Make the better result your normal way from now on | Recipes or Learning | Workflow Catalog or Experiments | Recipes, or the result itself |
| 4 | Turn one picture into a five-second clip | Video Workflow | Make Video | Clips |
| 5 | Add a second shot after a clip you just made | Video Workflow or Storyboard | Sequence Lab or Timeline and Assembly | Sequences |
| 6 | See why three jobs failed last night and run them again | Generate or Pipeline | Runs and Exceptions, or Queue and History | Queue and History |
| 7 | Check which engine is running and where models are stored | none of the pages (a header button) | Settings and Workers | Settings |
| 8 | Find a movement you saved last week and use it | Library | Assets | Motion |

**Who.** Rob matters most. Then you, and up to three others. With so few people this shows a direction, not a proof;
say how many took part.

**Record:** per person and layout, right first clicks out of 8, mean confidence, and comments.

**Reading the result.**

| Result | Meaning |
|---|---|
| D at least as good as B, and better than T | Go on with D |
| B better than D by two tasks or more for Rob | Reopen B |
| T as good as both | Do not regroup; keep the truth and recipe work |
| Task 3 or task 6 wrong in every layout | The problem is the missing feature, not the layout |

Part A shows where people look. It cannot show what a layout is like to work in. Part B does, and the layout is not
decided before it.

**Part B. Working in each layout.** Three click-through mockups with made-up data, one per layout, each for a PC
screen and a phone screen. Before Rob sees them, please check that they are fair: the same tasks, the same data, the
same amount of polish, and no layout given a shortcut the others lack. Then Rob does each task in each layout, in a
different order of layouts per task.

| # | Task |
|---|---|
| 1 | Start an overnight run of 300 pictures from a method he trusts |
| 2 | Start a batch of clips |
| 3 | Compare two models on the same prompts |
| 4 | Make a good trial the normal method |
| 5 | Find a failed job, see why, and run it again |

**Record,** per task and layout: clicks and screens to finish; wrong turns; anything Rob says aloud; and at the end
his ranking of the three, with the reason in his words. Ask him two more things: in which layout he knew at each
moment whether a run was a trial or a trusted method, and which he would want on the phone.

**Reading the result.** Rob's ranking decides. The counts explain it. If he ranks B first, two workspaces are built,
over batches. If he ranks today's layout first, nothing is regrouped.

### RT-06 Making a good result the normal method

**Decides:** how much the recipe lifecycle is needed, and gives the baseline for "experiment to candidate".

**PC part, harness.** Fixture: one finished picture and one finished clip in Recent outputs (made with the fake
runner). Goal read to the person: "You like this result. Make this the way you produce this kind of thing from now
on." Do not help.

**Record:** the route taken (pages and buttons, in order); clicks; seconds; dead ends. Then ask three questions and
record whether the person can answer from the screen:
1. Which settings will the next job with this model use?
2. Where does the app show that this is now the normal method?
3. How would you undo it?

**Phone part, live, with Rob.** Same goal from a kept picture in Review. It saves one recipe named `RT-06 test`. Ask
Rob first, and archive the recipe afterwards. If Rob prefers, he does the steps and you observe.

There is no pass or fail. A route that needs more than two minutes, or a "cannot tell" to any of the three questions,
supports the lifecycle work.

### RT-07 Does an edit change the next job?

**Decides:** whether pinning recipe revisions is urgent.

**Why.** The store returns "the latest valid" revision when a reference names none, and favourites name none.

**Where.** Harness only, with its own recipe folder. Never the live store.

**Steps.**
1. Save a recipe `RT-07` for a model with Steps 20. Mark it "Favorite for this model".
2. Choose the model, Preview, record Steps. Expect 20.
3. Change Steps to 35 and choose "Update Custom". Do not touch the favourite.
4. Choose another model, then the first model again. Preview. Record Steps.
5. Restart the harness. Choose the model. Preview. Record Steps.
6. Open the favourites file in the harness data folder. Record whether the entry has a revision number or none.

**Expected from the code:** Steps 35 in steps 4 and 5, and no revision in step 6.

**PASS** (no hazard): Steps stays 20 until something is explicitly published. **FAIL** (hazard confirmed): 35.

### RT-09 Before-pictures for the clip page

**Decides:** nothing. It records the two defects on the current build so the fix can be shown to work.

**Where.** Harness.

1. **Status.** Open Video Workflow in a state where Queue is off (no source picture). Record both texts in the footer
   word for word. Then supply a source so Queue turns on and record both texts again.
2. **Shots.** Choose the multi-shot task. Record the summary (shots, seconds). Add a shot; record. Duplicate a shot;
   record. Remove one; record. Change a shot's length; record. Each time also count the rows in the shot list.
3. In the harness only, where the runner is fake, queue once and record how many shots the queued job holds.

**Expected:** two texts that disagree in step 1; a summary that does not follow the list in step 2; a job that follows
the list in step 3.

## 5. Follow-up tests

### RT-08 The two queue panels
**Harness only.** For each queue and history control on Generate and on Pipeline in your register, confirm it does the
same thing on both pages. List any control that exists on one page only, and any that behaves differently. This list
becomes the acceptance check for a single Queue page. Never test this on the live queue.

### RT-10 The phone as it is
**Live phone, read-only, with Rob.** First record the build shown under More, Update or About. Then, for each task
below, record: reachable or not, taps to reach the last screen before Queue, and anything missing. Stop before Queue.

Pictures from a pack; a clip from a picture; continue a clip; several clips at once; a movement from the library;
make a storyboard; open and run a storyboard; join clips into a film; edit a picture; rework a picture; a one-variable
test; rate a set; accept a Learned card; save and reuse a recipe; see a job's settings; see older history; engine
state and settings.

### RT-11 SVD first open
**Only if native SVD is kept; ask Rob.** On a non-live copy with the real video libraries, measure from clicking SVD to
the page responding, three times from a cold start. The page probes the graphics card on first open, which takes some
graphics memory, so run it when Rob's queue is idle or with his agreement.

### RT-12 Empty pages
**Harness, empty data.** On each of the 14 pages, list the main action buttons that are enabled, press each, and
record what happens: an error box, a message, or nothing.

### RT-13 Four words
**Paper.** Show the names Multi-shot, Storyboard, Motion Library and Movie Clips, and the pair Parallel and
Sequential. Ask each person to say what each one does. Then give six small tasks on cards (plan three shots from one
picture; try three versions of the next shot; save a camera move; join five clips; continue yesterday's clip; make
the same move on a new picture) and ask which name each belongs to. Record right answers out of six, and what people
say "Parallel" means.

### RT-14 A real production run
**Live, real jobs, graphics card time. Needs Rob's written yes, a time he chooses, and his presence.**
A 36-picture run from a pack and recipe Rob already trusts. Count every action Rob takes from opening the app or
phone to the last output reviewed: taps, checks of the queue, cancels, retries. Record cancels with the reason in
Rob's words, total elapsed time, and how many outputs he keeps. Repeat after the batch work is built. The aim then is that Rob starts the run, leaves, and comes back to results and a
short list of what needs him.

### RT-15 Seeing and reaching
**Live, read-only, with Rob, at his usual window size and scale.** Per page, screenshot and list: light fields on the
dark theme; the smallest click targets; clipped text. On Pipeline, is Base Generation visible without scrolling? On
Learning, is the baseline visible without scrolling? Crop or blur private content.

## 6. What to send back

1. The report blocks for RT-01 to RT-07 and RT-09, in that order.
2. The RT-05 part A table: one row per person and layout. Part B follows later, when the mockups exist.
3. Every surprise line.
4. A short note on anything in this brief that was wrong or could not be done as written. That is useful too.

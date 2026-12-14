# Phone redesign packages (PHONE-UX)

Open prompts only, kept word for word. State and what each one waits on: [ROADMAP.md](ROADMAP.md). A prompt leaves this
file when its row closes; git history keeps it. Every child's token line is 200,000; where a prompt says less, this wins.
Check paths and line numbers against current `main` before sending.


## Shared rules (append to every package prompt, word for word)

```
Rules for this session (shared by every PHONE-UX package):
- Paths: static/ means services/review_gateway/review_gateway/static/ and gateway/ means services/review_gateway/review_gateway/.
- AGENTS.md governs. Make your own fresh worktree from current origin/main, on a branch named claude/<package id in lower case>. Never work in or touch the owner's running checkout.
- Record the start time and session id before any discovery, as docs/AI_MODEL_SELECTION.md asks. End with the Model / usage line from python tools/usage_report.py.
- Open the files named under "Open first" before anything else. Line numbers are from 12 December 2026 and may have moved. Search REVIEW_GATEWAY.md and CODE_MAP.md for what you need. Never read them whole.
- The phone app keeps its build: plain ES modules, no build step, no framework, no outside scripts or fonts, no innerHTML. Keep tests/review_gateway_service/test_static_rules.py green (300 lines per core file, 400 per feature file, the core imports no feature). Split a file before it reaches its cap. Never raise a cap or add an exception unless this prompt says so.
- Labels and hooks: once PHONE-UX-01 is merged, every label you add or change lives in the labels file, and every test you add or touch finds elements by hook, not by wording.
- Look and size: once PHONE-UX-02 and 03 are merged, use the tokens and the kit. No new colour, text size or component inside a feature folder. Nothing tappable under 44 px.
- Kept decisions: five tabs in their order, the picture gets at least 75% of the height on item screens, one tap or swipe decides, warn and do not block, PC away is one tap, the gateway is a cache and outbox and never the authority, the PC starts every sync. If your work would change one of these beyond what this prompt says, stop and report.
- Docs: docs/doc_budget.json lists frozen docs, among them docs/Subsystems/ReviewGateway/REVIEW_GATEWAY.md and the two gateway runbooks. They may shrink and never grow. Put as-built notes in the PR body under a heading "As built" (PHONE-UX-30 turns them into pages). No new work-package document. STATUS.md is at its line cap: add no line, and edit a line only if this package changes what it states.
- Validation: focused tests first (the ones named here, plus the tests/phone_e2e and tests/review_gateway_service files for what you touched), then one run of python tools/ci/run_pr_gate.py with its output sent to a file. Read only the verdict and the failures. Hosted CI is the full-suite verdict. No local full suite.
- Nothing here was checked on a real phone. Say in the PR what only a real phone can confirm. Deploy nothing. Deployment is the owner's.
- If the work needs a decision this prompt did not settle, or a third repair pass, stop and report.
- Push the branch and open a PR from the repository template. Merge only if this prompt says the standing rule applies, and then only as AGENTS.md section 5 allows.
- End with a report of at most 150 words: PR number, gate verdict, what only a real phone can confirm, any decision you need, and files you changed that were not named here.
```

Split before they start, if "Open first" names more than about six files or two subsystems: 09A, 13, 14, 17, 18, 19, 21.

## Work packages

### PHONE-UX-08. Last decision bar (change 8)

```
Work package PHONE-UX-08: last decision bar. Class: Standard. Model recommendation: Claude Code Sonnet 5.5, high effort.
Outcome: the bottom zone of the decide screen shows the previous picture's decision, its reasons and a full-size Undo. The middle band no longer mixes two pictures.
Open first: static/features/triage/chips.js (chipRow, showChips, aiOffers, send, rescue), the triage zone modules from PHONE-UX-07, static/core/outbox.js (Undo and hold), static/core/core.css (#undo), tests/phone_e2e/test_triage.py, tests/phone_e2e/test_triage_space.py.
Design:
- The 48 px zone holds, for the previous picture only: its thumbnail, what was chosen in a word and its colour, reason chips, and an Undo button with a countdown for the hold period.
- Reasons stay optional and after the fact. The likeliest show first, with the AI's guess in front, and the rest scroll sideways. Each is a 44 px target. Keep today's rules for how long a reason can still be added.
- This zone replaces the second chip row and the thin Undo strip on this screen. Its space is always reserved, so no button moves when it fills or empties.
- The tray above it acts on the current picture only. A lane tap gets the same feedback and Undo as a decision.
Tests: Undo from the bar restores the previous picture; reasons attach to the previous decision; the stage keeps 75% with the bar full and empty.
Merge: standing rule applies.
```

### PHONE-UX-09A. Lane items and clip review on the shared layout (change 9, part 1)

```
Work package PHONE-UX-09A: lane items and clip review on the shared layout. Class: Standard. Model recommendation: Claude Code Sonnet 5.5, high effort.
Outcome: the five-zone layout is a shared piece of the core, and lane items and clip review use it with the same sides and swipes as the decide screen.
Open first: the triage zone modules from PHONE-UX-07 and 08, static/features/lanes/item.js, static/features/lanes/lanes.css, static/features/clipreview/ (screen.js, frame.js, swipe.js), static/core/clipchips.js, static/core/clipratings.js, tests/phone_e2e/test_clip_review.py, the tests/phone_e2e/test_review_lanes_*.py files.
Design:
- Move the layout into the core as an item screen module that a feature fills in: stage content, tray chips, the buttons for left, middle and right, and which swipes decide. The core imports no feature, so the decide screen becomes its first user.
- Lane item: Delete moves from the right to the left, with Favorite in the middle and Keep on the right. The screen gains swipes, previous, next and Info.
- Clip review: Delete, Favorite, Keep. Rating chips say their state in words and are 44 px targets. Chips stay; no 1 to 5 scores.
- One rule for swipes on every item screen: a swipe decides only when one item is on screen.
Tests: sides and swipes on both screens; the stage keeps 75%; the lane and clip review tests stay green with positions updated.
Merge: standing rule applies.
```

### PHONE-UX-09B. Compare, stage pairs and clip groups (change 9, part 2)

```
Work package PHONE-UX-09B: compare, stage pairs and clip groups on the shared layout. Class: Standard. Model recommendation: Claude Code Sonnet 5.5, high effort.
Outcome: the three screens that show more than one item use the shared item layout, with reject on the left and keep on the right.
Open first: the core item screen module from PHONE-UX-09A, static/features/compare/compare.js, static/features/compare/stage.js, static/features/clipgroup/group.js, static/core/clipgroup.js, static/core/groups.js, tests/phone_e2e/test_compare_and_actions.py, tests/phone_e2e/test_stage_pairs.py, tests/phone_e2e/test_clip_groups.py.
Design, left | middle | right:
- Rework compare: Neither | Original, Both | Rework. Neither moves from the right to the left. A swipe still flips between the two pictures and does not decide.
- Stage pair: Neither | This, Both | Final. Seven buttons become four. Favorite becomes a tray chip. Swipes flip between the two and no longer decide, which the owner accepted with the redesign.
- Clip group: Delete | Best; Best, delete rest | Keep, with the arrows in the strip. One Best per group stays.
Tests: button order and count on each screen; a swipe flips and sends no decision on compare and stage pairs; the three test files stay green with positions updated.
Merge: standing rule applies.
```

### PHONE-UX-10. Small picture first, and a run-end summary (changes 10 and 12)

```
Work package PHONE-UX-10: small picture first, and a run-end summary. Class: Narrow. Model recommendation: Claude Code Sonnet 5.5, medium effort.
Outcome: a picture is never blank while the large file loads, and a run ends on a summary instead of a toast and a jump.
Open first: the triage modules that render an item and advance (renderItem, advance, step), static/core/media-cache.js, static/sw-media.js, static/features/inbox/inbox.js, tests/phone_e2e/test_triage.py, tests/phone_e2e/test_rendition_cache.py.
Design:
- Change 10: the stage shows the small version at once, scaled up, and swaps in the large one when it has loaded. The decision buttons stay off until the large one is in, as today.
- Change 12: after the last item of a run, a summary card takes the stage: how many kept, favorited and deleted, anything not yet sent, and one button for the next run to review, or back to Review when there is none.
Tests: the small version shows before the large one arrives; buttons stay off until then; the summary shows the right counts and its button opens the next run.
Merge: standing rule applies.
```

### PHONE-UX-11. Info sheet and zoom in place (change 11)

```
Work package PHONE-UX-11: Info sheet and zoom in place. Class: Standard. Model recommendation: Claude Code Sonnet 5.5, high effort.
Outcome: Info opens as a half-height sheet from its own button, a single tap on the picture does nothing, and zoom happens on the stage.
Open first: static/features/triage/viewer.js (doubleTaps, openViewer, attachZoom, DOUBLE_TAP_MS), static/features/info/moreinfo.js, the item screen module in the core, tests/phone_e2e/test_more_info*.py, tests/phone_e2e/test_triage.py.
Design:
- The strip's Info button opens a half-height kit sheet with what the info screen shows today, and the info slots keep working.
- A single tap on the picture does nothing, so the 300 ms wait that told one tap from two goes away.
- Double tap or pinch zooms in place, and drag pans while zoomed. The full-size file loads only then. A second double tap resets. No swipe decides while zoomed.
Tests: one tap leaves the stage uncovered; the sheet opens from the button and closes on Back; double tap zooms and loads the original once; a swipe while zoomed sends no decision.
Merge: standing rule applies.
```

### PHONE-UX-13. One request flow (change 13)

```
Work package PHONE-UX-13: one request flow. Class: Standard. Model recommendation: Claude Code Sonnet 5.5, high effort.
Outcome: every request to the PC goes through the same three steps under the same names.
Open first: static/features/actions/actions.js, static/features/queued/request.js, static/features/recipes/ (list.js, tools.js, editor.js), static/features/clips/ (batch.js, sheets.js), static/features/follow/ (screen.js, ask.js), static/features/assist/assist.js, static/features/prompt/prompt.js, static/features/create/ (packs.js, run.js), static/features/learn/builder.js, static/features/batch/ (tweak.js, sheet.js, loop.js), static/core/ask.js, tests/phone_e2e/test_pc_away.py, tests/phone_e2e/test_compare_and_actions.py.
Design:
- Step 1, "Set up": the options, collapsed to a one-line summary of what differs from last time.
- Step 2, "Check with the PC": the PC answers with what will run, how many jobs and any warnings.
- Step 3, one button named for the outcome: "Queue", "Queue 12", "Save" or "Update".
- PC away: step 2 is replaced by "Queue for later", one tap. The PC's warnings show when it is back, in today's place until PHONE-UX-14 adds "Needs you".
- Build the flow once in the core and have each feature above use it. Retire today's other names for these steps, among them "Ask the PC", "Check and queue", "Check the changes", "Check on the PC" and "Queue when the PC is back".
- No change to what the PC checks, to the sync contract, or to batches of up to 50 with no Undo after Queue.
Tests: each feature's request shows the three names in order; PC away is one tap; the phone tests for the features you touched stay green with names updated.
Merge: standing rule applies.
```

### PHONE-UX-14. Queue as one activity list, one status chip (changes 14 and 15)

```
Work package PHONE-UX-14: Queue as one activity list, and one status chip. Class: Standard. Model recommendation: Claude Code Sonnet 5.5, high effort.
Outcome: Queue is one list in the order the owner would act on it, one header chip replaces the badges, and Cancel job is safer.
Open first: static/features/queue/ (queue.js, ops.js, batch.js), static/features/queued/ (queued.js, waiting.js, request.js), static/features/status/status.js, static/core/outbox.js (the badges near lines 72 to 76), static/core/main.js (near lines 51 to 60), static/core/nav.js (showQueue), static/index.html, tests/phone_e2e/test_queue_tab.py, tests/phone_e2e/test_shell.py.
Design:
- Queue, top to bottom: "The PC" (on, away or busy, the running job and its Stop, which still asks first); "Needs you" (refused or unsaved items and PC warnings, each with its reason and Try again or Dismiss); "From this phone" (requests the PC has not picked up); "Up next on the PC" (waiting jobs with Run next and Cancel job); "Done today" (finished jobs with Retry). The "coming soon" line goes.
- Header: one status chip replaces the unsent badge, the rejected badge and what features add through the header.badges slot. It shows the most pressing of "Needs you (N)", "Saved on this phone (N)" and "Sent (N)", shows nothing when all is done, and opens Queue at that section. The PC line and the Staging label stay. The separate rejected screen folds into "Needs you".
- Change 15: Cancel job stays one tap, sits away from Run next, and is held under a short Undo before it is sent.
- core/outbox.js is near its line cap: split before adding.
Tests: section order; the chip's words and target for each state; Cancel job undone within the hold sends nothing; Stop still asks.
Merge: standing rule applies.
```

### PHONE-UX-16. One vocabulary (change 16)

```
Work package PHONE-UX-16: one vocabulary. Class: Standard. Model recommendation: Claude Code Sonnet 5.5, medium effort.
Outcome: three status words plus "Needs you", and one word per thing, on every screen. Runs alone, after the other UI packages of its wave.
Open first: static/core/labels.js, then each feature folder not yet on the labels file, tests/phone_e2e/harness.py.
Design:
- Move every remaining feature's labels into the labels file, with hooks for the tests you touch.
- Status: unsent and sending become "Saved on this phone"; waiting for PC becomes "Sent"; applied becomes "Done"; refused and not saved become "Needs you", with the reason and Try again or Dismiss.
- Things: picture, not image. Clip, not video. "The PC", not desktop, StableNew or gateway. "Edit prompt", not Tweak prompt. "Variations", not variants or values. A request until the PC takes it, then a job. "Recipe" for a saved preset and "settings used" for a picture's own. "Close" for sheets and "Cancel job" for jobs. "Settings" for this phone and "Options" for one request.
- Change only what the phone shows. Names the PC supplies (lanes, reasons), API fields and contract keys stay.
- Guard: a service test fails when a label value holds a retired word, with a short allow list for real exceptions.
Tests: the guard, and the phone tests stay green through hooks.
Merge: standing rule applies.
```

### PHONE-UX-17. Review home (change 17)

```
Work package PHONE-UX-17: Review home. Class: Standard. Model recommendation: Claude Code Sonnet 5.5, high effort.
Outcome: home answers one question, what to look at now.
Open first: static/features/inbox/inbox.js (showHome, the buttons near lines 97 to 131 and 293), static/features/clipreview/feature.js (the "Review clips" button near line 26), static/core/lists.js, static/core/catalog.js, the features that fill the review.home, home.top and home.bottom slots, tests/phone_e2e/test_shell.py, tests/phone_e2e/test_run_grid.py, tests/phone_e2e/test_gallery_view.py.
Design:
- One start button, "Review all (N)", with a segmented filter for All, Pictures and Clips that is remembered. The separate clips button goes.
- A "Needs you" strip shows only when something does: decisions not saved, warnings from the PC, tests to rate, an update. Each entry opens its place.
- "Continue" reopens the run the owner left, at the picture they left.
- Folder rows stay. The Lanes row, Settings and Update leave home, since each has its own tab or group.
- Home draws at once from the last saved lists and then refreshes.
Tests: one primary button; the filter changes the count and the stream; the strip appears only with something in it; Continue lands on the same picture; the removed rows are gone.
Merge: standing rule applies.
```

### PHONE-UX-18. Create as a launchpad (change 18)

```
Work package PHONE-UX-18: Create as a launchpad. Class: Standard. Model recommendation: Claude Code Sonnet 5.5, high effort.
Outcome: Create is the one place to start any work.
Open first: static/core/nav.js (showCreate, the "coming soon" lines near 21 to 30), static/features/create/ (packs.js, run.js, variations.js), static/features/clips/picker.js, static/features/lanes/fix.js, static/features/prompt/prompt.js, static/features/replay/, static/features/queued/queued.js, static/core/controls.js (what can run and why not), the features that fill the create.cards slot.
Design:
- Short cards that expand. "From a picture or clip": pick an item, then fix face or hands, edit the prompt, make or continue a clip, or run it again with changes. Each opens the feature's existing flow.
- The cards that exist today stay: Prompt packs, Movements, Learning tests, Recipes.
- "Recent": the last few requests from this phone, each ready to run again with changes.
- A card that cannot run is greyed with the reason. It is never hidden and never says "coming soon".
- "Ask the AI for variations" moves onto the pack row. Today it sits at the bottom of the Edit words sheet.
- The core imports no feature, so cards keep arriving through the create.cards slot. Widen what a card declares (title, one-line summary, reason when it cannot run, order) rather than importing.
Tests: each way in reaches its flow; a card that cannot run shows its reason; the variations entry is on the pack row.
Merge: standing rule applies.
```

### PHONE-UX-19. More groups and real settings (change 19)

```
Work package PHONE-UX-19: More groups and real settings. Class: Standard. Model recommendation: Claude Code Sonnet 5.5, high effort.
Outcome: More is grouped by purpose and Settings holds settings for this phone.
Open first: static/core/nav.js (showMore), static/core/settings.js, static/core/about.js, static/core/outbox.js (UNDO_MS, HOLD_MAX_MS), static/core/sw-client.js (persist, repair), the features that fill the more.rows slot, the core item screen module.
Design:
- More, in three groups. Improve: Tests to rate, Learned. PC: Update the PC, About this engine. This phone: Settings.
- Settings, stored on this phone: left-handed layout (mirrors where buttons sit on item screens; swipe directions do not change); vibration on a decision; Undo length of 5, 8, 15 or 30 seconds with 8 as the default; data saver and clip autoplay (store both now; PHONE-UX-26 gives data saver its full effect); text size in three steps that scale the root size; storage used, with a way to clear cached pictures; pairing and device details; About and Repair.
- The Undo setting feeds the send queue's hold. Its upper bound stays.
Tests: each setting is kept across a reload and does what it says; mirrored layout keeps swipes; the stage keeps 75% at the largest text size.
Merge: standing rule applies.
```

### PHONE-UX-21. Open from saved lists with one start-up call (change 21)

```
Work package PHONE-UX-21: open from saved lists with one start-up call. Class: Standard. Model recommendation: Claude Code Sonnet 5.5, high effort.
Outcome: home draws at once from what the phone already holds, then makes one call, then listens.
Open first: static/core/main.js, static/core/lists.js, static/core/store.js, static/core/catalog.js, static/core/session.js, static/core/status.js, static/core/api.js, gateway/phone_app.py, tests/review_gateway_service/test_phone_api.py, tests/phone_e2e/test_shell.py, tests/phone_e2e/test_installable.py.
Design:
- First count the calls the app makes between opening and a drawn home. The redesign's "about 15 to 20" was inferred. Put the real number before and after in the PR.
- One endpoint, such as GET /api/start, answers with what home needs: the session, the sections, the first page of runs, the PC's status and the versions of the catalog and controls, so unchanged ones are not fetched again.
- Home draws from the saved lists before any answer arrives and marks itself as refreshing. Feature set-up calls move behind the first paint or into the start answer.
- Keep the performance marks for time to the first picture that About shows.
Tests: home draws with the network held back; one start-up call on a warm open; the count of calls is pinned by a test so it cannot creep up.
Merge: standing rule applies.
```

### PHONE-UX-23. Sturdier send queue with background sending (change 23)

```
Work package PHONE-UX-23: sturdier send queue with background sending. Class: Architectural. Model recommendation: Claude Code Opus 5.5, high effort.
Outcome: decisions waiting to send live in sturdier storage and go out when signal returns, even with the app closed where the browser allows it. No decision is ever lost or sent twice.
Open first: static/core/outbox.js (rg.unsent and rg.rejected in the browser's small key-value store, UNDO_MS, HOLD_MAX_MS), static/core/applied.js, static/sw.js, static/core/sw-client.js, tests/review_gateway_service/test_offline_queue*.py, tests/phone_e2e/test_resilience_and_tabs.py, tests/phone_e2e/test_pc_away.py, docs/work_packages/RG-160_offline_phone_queue.md (search it, do not read it whole).
Design:
- Storage moves to IndexedDB. The one-time move never drops an entry: read the old entries, write the new, verify, and only then clear the old. If any step fails, keep using the old store and say so under "Needs you".
- The keys that make a repeat send harmless stay the same, and so does the Undo hold.
- Background sending through the service worker's Background Sync where the browser has it. Sending in the open app stays as the fallback and as the only path elsewhere.
- One sender at a time across the app, its other tabs and the worker. Prove with a test that a repeat send is harmless on the gateway.
- outbox.js is at its line cap and sw.js has a 300-line cap: split storage, sending and Undo into modules.
Tests: the move with entries waiting, with a failure halfway, and run twice; two tabs and the worker never double-send; the queue survives a restart; the offline queue tests stay green.
Merge: wait for the owner's review.
```

### PHONE-UX-24. Offline review of a downloaded run (change 24)

```
Work package PHONE-UX-24: offline review of a downloaded run. Class: Architectural. Model recommendation: Claude Code Opus 5.5, high effort.
Outcome: the owner can download a run, review it with no signal, and have the decisions send when the phone is back.
Open first: static/core/media-cache.js, static/sw-media.js, static/sw.js, static/core/sw-client.js (persist), static/core/lists.js, the send queue modules from PHONE-UX-23, the core item screen module, docs/work_packages/PHONE-CORE_installable_offline_phone_app.md and RG-160_offline_phone_queue.md (search both for what was planned).
Design:
- A "Download" action on a run row shows the size before it starts, then progress, then a "Downloaded" mark. It stores the run's item list and each item's large version. Clips use the phone-sized version (PHONE-UX-26). If that is not merged, skip clips and say so on the row.
- With no signal, home lists downloaded runs, and the decide screen works from the stored list with the last saved lanes and reasons. Decisions go to the send queue.
- Storage: ask the browser to keep the data, show the space used in Settings, and remove a download once its run is fully decided and sent, or by hand.
- Follow the earlier plan in the two docs where it fits this prompt, and say in the PR where it does not.
Tests: download, cut the network, decide a whole run, restore the network, and every decision arrives once; storage is freed afterwards; a download that stops halfway resumes.
Merge: wait for the owner's review.
```

### PHONE-UX-25. Load screens on demand (change 25)

```
Work package PHONE-UX-25: load screens on demand. Class: Standard. Model recommendation: Claude Code Sonnet 5.5, high effort.
Outcome: the app starts with the core and the current tab, and loads each other feature when it is first used.
Open first: static/core/main.js (the one dynamic import), static/core/slots.js, static/core/router.js, gateway/static_files.py (feature_ids and how the shell lists features), static/sw.js (precache), tests/review_gateway_service/test_static_rules.py (the loader rule and the feature entry rule), tests/review_gateway_service/test_static_serving.py, tests/phone_e2e/test_core_registry.py.
Design:
- Each feature declares cheaply what the core needs before its code loads: id, order, its routes, its tab if any, and the slots it fills. The core imports the feature's code on the first use of a route, tab or slot.
- A feature that shows a count on home or in the header at start gets it from the start-up answer (PHONE-UX-21), so home imports no feature for it.
- This prompt allows one static rule to change: the loader and feature entry rules in test_static_rules.py are rewritten to fit the new loader. Keep one loader in the core, and do not delete the rules.
- The service worker still precaches every file, so loading on demand works with no signal.
- Put the number of script files requested before the first paint, before and after, in the PR. On 12 December all 28 features loaded at start.
Tests: a cold open requests only the core and the current tab's features; every route still opens directly from a link; everything works offline after install.
Merge: standing rule applies.
```

### PHONE-UX-26. Phone-sized clips and data saver (change 26)

```
Work package PHONE-UX-26: phone-sized clips and data saver. Class: Standard. Model recommendation: Claude Code Sonnet 5.5, high effort.
Outcome: every clip has a phone-sized version that the phone plays by default, and data saver does what it says.
Open first: src/app/review_gateway_publish.py (ffmpeg_mobile_transcode near line 261, _add_renditions near 1030), src/app/review_gateway_store.py (set_rendition, without_rendition near 635), gateway/phone_app.py (the media route and its variants), gateway/media.py, static/core/clipframe.js, static/features/clipreview/frame.js, the settings from PHONE-UX-19, tests/app/test_review_gateway_*.py for publishing.
Design:
- PC side: today only large or unusual clips get a phone-sized version. Make one for every new clip. Fill in older clips in the background through the existing without_rendition path, a bounded number per pass, and never while the PC is generating. Use the busy test the code already has.
- Phone: play the phone-sized version by default and fetch the original only on zoom or an explicit "Open original".
- Data saver: no autoplay, a still picture first, small pictures in grids, and no original unless asked.
- Expect no change to the sync contract, since versions exist already. If one is needed, stop and report.
- You cannot measure the owner's PC. Report the time and disk cost per clip on fixtures only, and say so.
Tests: a new clip gets its version; the background fill is bounded and yields when busy; the phone asks for the phone-sized version; data saver blocks autoplay and originals.
Merge: wait for the owner's review. This spends PC time and disk.
```

### PHONE-UX-29. Phone contract from one source (change 29)

```
Work package PHONE-UX-29: phone contract from one source. Class: Architectural. Model recommendation: Claude Code Opus 5.5, high effort.
Outcome: a new phone feature is declared once, and the other places are generated from that or checked against it.
Open first: gateway/contract.py and the schema file it loads (docs/schemas/stablenew.review-gateway-sync.v1.json), src/app/review_gateway_protocol.py, src/app/phone_control/ (registry.py, descriptors.py, the sections files), gateway/static_files.py, tests/review_gateway_service/test_sync_contract.py, tests/review_gateway_service/test_phone_e2e_contract.py, tests/review_gateway_service/test_static_serving.py.
Design:
- First list every place a new phone feature has to be declared today. The redesign counted at least nine. Put the list in the PR.
- Write the design in the PR description before you build: one declared source, most likely the place that already holds the most, from which the schema part, the gateway's validation and the phone's control descriptions are generated or checked.
- Generation is a tool whose output is committed, with a CI check that the committed output is current. The phone gets no build step.
- The wire format does not change: the generated schema must equal today's, and a test proves it. If the design needs a new contract version, stop after the design and report.
- The repository audit listed this and the owner did not pick it then. Check that no other open PR is on the same files.
Tests: the equality test; adding a sample feature touches the one source and the generated files only; the contract tests stay green.
Merge: wait for the owner's review.
```

### PHONE-UX-30. As-built page per screen (change 30)

```
Work package PHONE-UX-30: a short as-built page per screen. Class: Standard. Model recommendation: Claude Code Sonnet 5.5, high effort.
Outcome: the 251 KB gateway document becomes a short index with one as-built page per screen, inside the doc budget.
Open first: docs/DOC_BUDGET.md, docs/doc_budget.json, tools/ci/doc_budget.py (the --record flag and the frozen rule), the headings of docs/Subsystems/ReviewGateway/REVIEW_GATEWAY.md (list them with a search; read one section at a time and never the whole file), the "As built" sections of the merged PHONE-UX PRs.
Design:
- One page per screen under docs/Subsystems/ReviewGateway/screens/, each about 4 KB or less: what the screen is for, its zones and controls, the rules that hold with the test files that pin them, and what is still unverified on a real phone.
- One decisions page that keeps every dated owner decision the big document records. None may be lost.
- REVIEW_GATEWAY.md shrinks to an index plus the rules that still hold, under its 40 KB cap. Superseded wireframes and stale status lines are deleted, and git history keeps them. Moving text to another live doc does not count: the total has to fall.
- Record each new file in the doc budget and link it from the index. Bring the STATUS.md lines about the phone app up to date in place, without adding a line.
Tests: python tools/ci/doc_budget.py passes; links resolve.
Merge: wait for the owner's review. This removes most of a frozen document.
```

### PHONE-UX-31. Pick the keepers (change 31)

```
Work package PHONE-UX-31: pick the keepers, switched off by default. Class: Standard. Model recommendation: Claude Code Sonnet 5.5, high effort.
Outcome: for a batch of variations, a four-up screen where the owner taps the ones to keep, to try on real runs behind a switch.
Open first: the core item screen module, gateway/stage_groups.py and static/core/groups.js (what marks items as variations of one request), static/features/clipgroup/group.js (the nearest existing pattern), static/core/settings.js, the send queue's batch Undo from PHONE-UX-06.
Design:
- A switch in Settings, off by default: "Try: pick the keepers".
- When on, a group of variations opens four to a screen on the stage. A tap marks a keeper with a tick and a word. Left: "Delete all". Middle: "One by one", which opens the usual decide screen. Right: "Keep N, delete the rest".
- The whole choice sits under one Undo. No swipe decides here, since more than one item is on screen.
- Groups larger than four page sideways, and the count stays in the strip.
Tests: off by default; marks, counts and the three buttons; one Undo restores every item; the decide screen is unchanged when the switch is off.
Merge: standing rule applies.
```

### PHONE-UX-32. Notifications, design only (change 32)

```
Work package PHONE-UX-32: notifications, design only. Class: Architectural. Model recommendation: Claude Code Opus 5.5, high effort.
Outcome: a decision paper for the owner in your final report. Build nothing, change no file, open no PR. This overrides the shared rules on branches, validation, PRs and the 150-word report.
Open first: static/sw.js, static/manifest.webmanifest, gateway/server.py, gateway/config.py, docs/runbooks/proxmox_review_gateway_setup.md (search for the firewall's outbound rules), AGENTS.md (the security boundary rules).
Write, in at most 400 words:
- What a notification when a run finishes or something needs the owner would take here: a push subscription held by the service worker, keys held on the gateway or the PC, and a call out to the browser maker's push service over the internet.
- What that changes: today the gateway's outbound traffic is narrow and the PC starts every sync. Say who would make the outside call, what leaves the private network (keep the message free of content, such as "Run finished" or "Needs you"), and what the firewall would have to allow.
- Two or three options, including one with no outside service and its limits, with cost and risk for each, and the differences between phone systems.
- Your recommendation and the packages it would become.
The orchestrator takes your paper to the owner. Nothing is built without his yes.
```

### PHONE-UX-33. Landscape on item screens (change 33)

```
Work package PHONE-UX-33: landscape on item screens. Class: Narrow. Model recommendation: Claude Code Sonnet 5.5, medium effort.
Outcome: turning the phone on an item screen gives a wide clip the whole height. This ends "portrait only", which the owner confirmed before this wave.
Open first: static/manifest.webmanifest (orientation is "portrait" on line 8), the core item screen module and its styles, static/core/core.css, tests/phone_e2e/test_installable.py, tests/phone_e2e/test_triage_space.py, tests/phone_e2e/sizes.py.
Design:
- The manifest stops locking to portrait. An installed app cannot lock one screen and free another without full screen, so every other screen keeps its portrait layout as a centred column when turned.
- Item screens in landscape: the strip on top, the stage filling the rest of the height and at least 75% of the width, and the tray, decision bar and last decision stacked in a side column, on the right, or on the left with the left-handed setting.
- Swipes keep their meaning.
Tests: landscape sizes in the sizes file; the stage share in landscape; the other screens stay usable when turned; the install test with the new manifest.
Merge: standing rule applies.
```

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

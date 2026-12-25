# 05 — Documentation reconciliation plan

StableNew UX modernization assessment, 24 December 2026. Part 5 of 7.
**Nothing here is done.** These are proposed corrections. Each row was found by reading at commit `a3d868eb1`; the
package that fixes a row reads the line again first.

## 1. Rules

- Documents follow the code. Where the two differ, the document is corrected unless the code is the bug.
- A correction to a document is a docs-only change: it runs the docs check only, never the full CI.
- `STATUS.md`, `docs/status/*` and `docs/roadmap/ROADMAP.md` belong to the orchestrator. The rows below for them are
  notes for the orchestrator, not separate packages.
- The byte limits in `docs/DOC_BUDGET.md` apply to anything that goes into the repository (section 6).
- A new or changed setting, page or phone screen needs its help page in the same PR (rule HW-2). Renamed labels and
  moved controls do not.

## 2. Documents that are stale now

### 2.1 Authority and architecture

| Where | What it says | What is true | Fix | When |
|---|---|---|---|---|
| `STATUS.md` header | "Updated: 2026-12-08" | Main has moved on by more than two weeks | Orchestrator updates the date with the next status change | Now |
| `docs/roadmap/ROADMAP.md` | Reconciled at `d9e455e52` | Main was 36 commits ahead when read and 40 by the evening; at least seven merged PRs still show as open rows | Reconcile (part 4 section 3.6 lists the rows) | Tranche 0 |
| `docs/AI_MODEL_SELECTION.md:45-49`, `:66` | GPT-6.3 Astra Medium or High is the Codex choice for four kinds of work | Rob's rule, as the second review passed it on: GPT-6.2 Sol Medium or lower; above that only with his explicit approval. The rule is not written in the repository | Write the rule in and correct the table | On Rob's yes to D11, docs-only |
| `docs/status/phone.md:7` | Deployed `1127ce623`, 22 December | Main is 212 commits ahead. Either the record or the phone is behind | Read the live build (RT-10), then correct the record or deploy | Before any phone acceptance |
| `docs/status/image.md` | ComfyUI default list | Klein is missing from it | Add it | With the next image change |
| `docs/ARCHITECTURE_v2.6.md:135-138` | The P4-2G issue is open | P4-2 is closed; OD-4 was not adopted | Correct the paragraph | Tranche 1, docs-only |
| `docs/ARCHITECTURE_v2.6.md:476` | "two durable image backends" | The table beside it has four rows | Correct the count, here and in `IMAGE_PIPELINE.md` section 2.1 | Tranche 1, docs-only |
| `docs/ARCHITECTURE_v2.6.md:524` | Only Wan2.2 TI2V-5B 1.2.0 is approved | `VIDEO_PIPELINE.md` section 1.1 lists six approved ids | Point to that section instead of repeating the list | Tranche 1, docs-only |

### 2.2 Subsystem documents

| Where | What it says | What is true | Fix | When |
|---|---|---|---|---|
| `docs/Subsystems/PromptPacks/PROMPTPACKS_AND_PROMPTING.md:80-86` | Settings come from three layers | The code applies ten (part 2 section 5) | Replace with the full order, written once | With UXM-05 |
| `docs/Subsystems/ReviewGateway/REVIEW_GATEWAY.md` section 9 | To rate sits above the review folders | It moved under More (`nav.js:13-14`) | Correct | With UXM-06 or the next phone change |
| Same, section 10 | Offline requests are "not deployed" | `docs/status/phone.md` says they are | Correct after RT-10 confirms the build | After RT-10 |
| Same, section 15 | The queue operations table | Move up, down, back and the batch operations are missing | Add them | Same PR |
| Same, section 61 | Idle batches have no Cancel or Approve | `queue_ops.py` has both | Correct | Same PR |
| `docs/Subsystems/GUI/GUI_Ownership_Map_v2.6.md:68` | The page groups | Recipes, Motion Library and Analytics are missing | Add them | With UXM-21, or now as docs-only |
| Same, `:76-78` | Simple mode's page list; "every tab is still built" | Recipes and Library are missing; five pages are built on first open | Correct | Same |
| `docs/Subsystems/Video/STORYBOARDS.md:3` | "Advanced → Multi-shot sequence" | The panel is titled "Multi-shot" in a shots card | Correct | With UXM-24 |
| Same, `:34-36` | Two meanings of "Storyboard" are "a known wording overlap" | Still true; it is finding UX-11 | Remove when UXM-22 settles the word | With UXM-22 |
| `docs/Subsystems/Image/MODEL_PROFILES.md` section 2.3 | No profile for Klein 9B | Three exact 9B files have one | Already noted in the roadmap inbox | Orchestrator |

### 2.3 Text inside the product that acts as documentation

These are code changes, small ones. They belong in the packages named.

| Where | What it says | What is true | Package |
|---|---|---|---|
| `src/services/operator_readiness_service.py:96` | "A1111 still-image" is the supported picture journey | Forge and ComfyUI are | UXM-02 |
| Same, `:428`, `:475` | The record is labelled "A1111 / WebUI" | It shows Forge | UXM-02 |
| Same, `product_support_surfaces()` | Video Workflow is "unverified" | Six workflow ids are approved | UXM-02 |
| `src/gui/engine_settings_dialog.py:193` | "WebUI status:" | It is Forge's status | UXM-02 |
| Same, `:72` | ComfyUI makes SDXL and Qwen-Image | Klein, Qwen-Edit and Ideogram legs exist too. Not checked: which this setting selects | UXM-02 |
| `src/gui/views/svd_tab_frame_v2.py:375`; `src/gui/panels_v2/operator_readiness_panel_v2.py:138` | The baseline is 14 frames | The preset is 25 frames (finding UX-04) | UXM-02, if SVD stays (decision D7) |
| `src/gui/view_contracts/workspace_mode_contract.py:4-6`, `:45` | Simple mode's page list | Recipes and Library are missing | UXM-21 |
| `src/gui/lazy_tabs_v2.py` | "four" pages are built on first open | Five are | UXM-21 |
| `src/learning/learning_journal.py:1-12` | Only packs × models jobs record their recipe | Phone and extras jobs record one too | UXM-12 |

### 2.4 Work-package files

| Where | What it says | What is true | Fix |
|---|---|---|---|
| `docs/work_packages/` RECIPES-2, RECIPES-3, LEARN-LOOP, LEARN-PAIR | "Status: open" | Largely built and merged | Close each, or say what is left. A closed file must fit 4 KB |
| PR-RUNTIME-READINESS-140 | "awaiting integration" | Not checked | Orchestrator checks and closes or corrects |
| Roadmap rows COMFY-SDXL-RARE and COMFY-SDXL-RARE-SCOPE | One says Forge keeps the rare SDXL features; the other plans them on ComfyUI | They cannot both hold | Rob or the orchestrator picks one and closes the other |
| Roadmap rows PHONE-STORYBOARD-RUN, PHONE-FILM-JOIN, ANALYTICS-3 | Waiting on other rows | Those rows are closed | Mark ready |
| Roadmap rows FARM-1A, FARM-6, MAC-HOLD-LEFT | "ready", "waits 1A", "waits" | 1A merged (#1390) | Reconcile |

## 3. Documents each package must update

| Package | Documents |
|---|---|
| UXM-01, 02, 03 | None beyond the tests; labels and counts need no help page |
| UXM-04 | `PROMPTPACKS_AND_PROMPTING.md`: where the pack list comes from |
| UXM-05 | `PROMPTPACKS_AND_PROMPTING.md` (the full order); a help page "Where a setting comes from"; `REVIEW_GATEWAY.md` for the phone summary |
| UXM-06 | `REVIEW_GATEWAY.md`; `docs/status/phone.md`; the help page above |
| UXM-07 | `PROMPTPACKS_AND_PROMPTING.md`; help for the override box |
| UXM-08 | Help for "More settings" on the picture and clip forms |
| UXM-09 | `docs/status/image.md`, `docs/status/video.md`; help for the readiness line |
| UXM-10 | One new design file (section 4) |
| UXM-11 to 16 | `MODEL_PROFILES.md` (favourites, pins, the lock); `VIDEO_PIPELINE.md` (clip recipes); `ARCHITECTURE_v2.6.md` (the stamp and job identity, one paragraph); help pages for states, evidence levels and the badge |
| UXM-17 | None. The mockups stay outside the repository |
| UXM-18 | `docs/Subsystems/Learning/LEARNING.md` (observed and researched evidence, sweeps, the hypothesis list); help for rating a blind set; `REVIEW_GATEWAY.md` if the delete reasons change |
| UXM-20, 21 | `GUI_Ownership_Map_v2.6.md`; help entries that name a page (`covers: tab:`) |
| UXM-22 | The vocabulary table becomes the source for the wording guards on both surfaces |
| UXM-23 | Help for Engine Settings |
| UXM-24, 25 | `STORYBOARDS.md` |
| UXM-26 | A report, kept with the qualification reports. Help only if a reason tap is added |
| UXM-30, 31 | Help for the batch page and the exceptions list; `REVIEW_GATEWAY.md` |
| UXM-32 | One design file, when it is scheduled |

## 4. New documents

| Document | Why | Made by |
|---|---|---|
| Recipe lifecycle design (states, evidence levels, pin, lock, stamp, allowed changes, decision rows) | The contract tranche 2 builds on. One file under `docs/work_packages/`, at most 30 KB | UXM-10 |
| Sweep design note (factors and classes per model family, the balanced plan, the narrowing rule, the hypothesis list) | Part 3 section 5.7 is a sketch. A sweep needs exact rules before it spends GPU and rating time | UXM-18 |
| Vocabulary table: one word, one meaning, on both surfaces | Findings UX-11 and S-12; the phone already has a wording guard to extend | UXM-10 drafts it, UXM-22 applies it |
| "Where a setting comes from", as a help page | The order is written in three places today and wrong in one | UXM-05 |
| The PC and phone parity table (17 tasks) | Repeated each quarter as the measure in part 4 section 5 | Kept with `docs/status/phone.md` or as a small runbook |

No other new documents. The assessment itself is not a living document: once the packages exist, they carry the work.

## 5. What not to document

- No second roadmap. The packages go into `docs/roadmap/ROADMAP.md` through the inbox, as rows.
- No copy of the settings order in more than one place. Other documents link to it.
- No wireframes or mockups in the repository. They stay in this package until a package builds the screen.
- No prompt panel in the repository. Like the bake-off's prompt set, it is private and kept outside.

## 6. Publishing this package to the repository

The package was written outside the repository. Rob said yes to keeping a copy there on 24 December (decision D9).
What the docs-only PR does:

1. The seven parts and the README go to `docs/assessments/2026-12-24_ux_modernization/` under their own names, so
   the links between them hold.
2. `docs/DOC_BUDGET.md` sets no cap for a single assessment, but the package counts towards the total for all live
   documents. That total had room for 33,460 bytes, and the package is about 195 KB. Asked how it should go in, Rob
   chose "Whole package, raise the total". The total rises by exactly the bytes added, so the room for other work
   stays as it was.
3. The files are linked from `docs/Subsystems/GUI/GUI_Ownership_Map_v2.6.md`, because the budget check wants every
   new document linked from the task map or a subsystem document. They are also named in
   `docs/assessments/README.md`.
4. The `evidence/` folder stays out. It holds raw reports that quote local paths and counts, and it is not needed to
   read the parts. Where a part names a file in it, that file is in the package folder on the PC.
5. The repository is public. Its copy names no third person and says "the tester" instead; part 6 is
   `06_research_and_test_brief.md` there. Inside quoted words the replacement stands in square brackets. The copy
   on the PC is the one that is sent out.
6. The tester's brief (part 6) can be sent to him as it stands; it needs nothing from the other parts.

## 7. Order and size

| Step | What | Size | Model row |
|---|---|---|---|
| 1 | Orchestrator: reconcile the roadmap, close the stale rows, fix the status date | Small | Housekeeping |
| 2 | One docs-only PR for section 2.1 (architecture) and section 2.4 (work-package headers) | Small | Docs and mechanical: Haiku 5.5 Medium or Sonnet 5.6 Low |
| 3 | The phone document corrections (section 2.2), after RT-10 confirms the build | Small | Same |
| 4 | Everything else travels with its package | — | The package's own row |

# RECIPES-3: one clip recipe library, on the desktop and the phone (design)

Status: open

Status: design written 2026-12-03 by Claude Code (Sonnet 5.5) from `main` at `48ede440`. **Accepted 2026-12-03:** the
owner accepted every recommendation in section 13 ("Accept all"). **RC-0, RC-1, RC-2 and RC-3 are built** (2026-12-04) **and RC-5** (2026-12-05; see
"Slice status" below); RC-4 and RC-6 are not.

Execution class: **Standard** per slice (a view and a service over the existing store; no queue, runner, compiler or
store authority changes). Model recommendation, per slice: Claude Code Sonnet 5.5 High, Codex GPT-6.1 Sol High; for RC-0
(persistence and concurrency) Sonnet 5.5 XHigh or Opus 5.5 High, GPT-6.1 Sol XHigh.

## 1. The owner's request (2026-12-03)

> In the create tab, there should be a recipes section where you can see the clip recipes, and modify/edit them, delete
> them, etc. and then that "recipe" library is available both in for any of the motion clip prompting work, either in
> the app or on the phone.

Operator outcome: one list of clip recipes, managed on the desktop or the phone, usable from every place a clip's words
and settings are chosen.

## 2. Evidence and its limits

Read from source at `48ede440` (equal to `origin/main` when read). Nothing was run against the app, a phone, the
gateway, ComfyUI or the GPU. The one measurement (section 6.7) used a throwaway store. The owner's store was only
counted (2026-12-03: 11 clip recipes, one revision each; no Custom profiles); no recipe was read. The phone page claims
(sections 4 and 5) were first gathered by a read-only subagent; the ones this design depends on were checked again in
source.

`static/` below is `services/review_gateway/review_gateway/static/`.

## 3. What exists today

### 3.1 The store

- A clip recipe is a `video` record beside the Custom profiles, `profiles/video/<id>/rNNNN.json`, immutable per
  revision (`src/generation_profiles/video_recipes.py:6`, `:179-220`). Targets: `make_video`, `rerun_clip`,
  `continue_clip` (`:41`). Fields: id, revision, name, target, values, `settings_version`, provenance, `created_at`
  (`:89-101`). `created_at` is per revision, so it already means "last edited".
- Values are at most 40 plain keys; text is **one line** of at most 4,000 characters (newlines are control characters
  and are refused: `src/generation_profiles/contract.py:78-122`).
- The order of all recipes (pictures and clips) is one file, `recipe_order.json`, `{revision, order, receipt}`, at most
  200 ids (`src/generation_profiles/recipe_order.py:21-83`). Never-ordered recipes come first, newest first (`:86-99`).
- Delete removes the recipe's directory with every revision (`video_recipes.py:222-230`; Custom profiles the same,
  `src/generation_profiles/store.py:265-275`).

### 3.2 The forms

`recipe_forms.clip_form(target)` is the one descriptor set per clip form: what `recipe_save` checks against and what the
phone editor draws (`src/app/phone_control/recipe_forms.py:77-103`).

| Target | Keys (descriptor order) | Text limits |
|---|---|---|
| `make_video` | `workflow_id`, `duration_seconds`, `preset`, `motion`, `prompt`, `negative`, `seed`, `smooth` (`clip_sets.py:95-120`) | motion 300, prompt and negative 2,000 |
| `rerun_clip` | `preset`, `duration_seconds`, `motion`, `prompt`, `negative`, `seed`, `more_motion`, `less_motion` (`clip_sets.py:123-133`) | as above |
| `continue_clip` | `prompt`, `negative`, `motion`, `frame` (`sharpest` or `last`), `duration_seconds` (`recipe_forms.py:67-74`; `continue_sets.py:24-33`) | prompt and negative 4,000, motion 1,000 |
| all three | `helper_1`, `helper_1_high`, `helper_1_low`, `helper_2`, … (`recipe_forms.py:40-64`) | |

A recipe holds everything its sheet held when saved; empty text is not stored; a confirmation tick and the picked moment
are never saved ([RECIPES-2](RECIPES-2_phone_recipe_editor_design.md) section 3; `recipes.py:76`). Keys are only added
within a `settings_version`; removing or changing one raises it (`clip_sets.py:23-24`).

The `make_video` engine choices are the phone's engines: prompt-only motion engines the PC can fill from an image, words,
a seed, a size and a length (`sections_engines.py:117-141`). Driving-video and end-image engines are not among them.

### 3.3 The phone controls and sections

- `recipe_save` (new, next revision, rename, `revision`, `copy_of`), `recipe_delete` and `recipe_order` are applied by
  `RecipeHandler` (`src/app/phone_control/recipes.py:289-640`). Saving under a name already used for that form is that
  recipe's next revision (`:128-149`, `:509-516`).
- `settings_stale` is refused when the editor's `revision` (`:466-471`) or the sender's `order_revision` (`:409-411`) is
  not the latest.
- Sections `recipes`, `recipes/<n>` and `recipe_forms` are built on the sync thread: recipes every 30 s or at once after
  a **phone** write (`recipes.py:296-328`, `sections.py:143-152`), forms every 60 s. An unchanged body is not resent.
  Bounds: 200 recipes, 40 pages of 60 KiB (`sections_recipes.py:25-28`).
- The gateway's recipe entry and body are closed schemas (`additionalProperties: false`,
  `docs/schemas/stablenew.review-gateway-sync.v1.json`, `$defs/section_body_recipes`). A **new entry member needs a
  schema change, a gateway deploy and a feature flag.** A descriptor entry is open, so a new descriptor member does not.

### 3.4 Motion words already share the store

The Video Workflow tab's **Motion ideas ▾** window and its ☆ button read and write clip recipes
(`src/video/motion_prompt_ideas.py:124-190`, `src/gui/views/video_workflow_motion_ideas_v2.py:221-241`, wiring
`src/app/motion_prompts.py`). So the desktop already writes this store, and ☆ makes `make_video` recipes holding only
`motion` (`provenance.made_as: motion_prompt`). Nothing on the desktop lists, edits, deletes or applies a whole recipe.

## 4. Every place a clip's words and settings are chosen

| Surface | Values come from today | Apply a recipe today | Save one today | After RECIPES-3 |
|---|---|---|---|---|
| Desktop Video Workflow, Prompt-only motion (one image, Several images, Try variants, Preview plan share the form) | Form, suggestions, presets, Motion ideas, AI suggest, saved form state (`video_workflow_tab_frame_v2.py:1388-1507`) | No (motion words only) | Motion words only | Apply and Save (RC-2) |
| Desktop Continue a clip | The clip's own words, hand-off and helpers (`video_workflow_continue_v2.py:226-267`) | No | No | Apply and Save (RC-2) |
| Desktop Re-run with tweaks | The finished job, restored into the form (`video_workflow_tab_frame_v2.py:2915-2955`) | No | No | Apply and Save (RC-2) |
| Desktop Follow a driving video; Start & end image | Form, driver preset, engine controls | No | No | Apply the settings that fit (RC-2); no new recipe kind (RD-8) |
| Desktop Multi-shot sequence | Shared words plus a prompt per shot (`video_workflow_sequence_panel_v2.py:36-53`, `:269`) | No | No | Apply to shared words or one shot (RC-3) |
| Desktop Storyboard tab, Continue rows | A prompt, negative and seed per row (`storyboard_tab_frame_v2.py:813-857`) | No | No | Apply per row; Save a row (RC-3) |
| Desktop Make Video from Review, History, Pipeline preview, Recent outputs; Continue and Re-run entries | Route into the Video Workflow tab (`video_workspace_handoff.py:69-126`, `:194-212`, `:296-320`) | (the tab's) | (the tab's) | Covered by the tab |
| Phone Make a clip (also from Lanes ▸ Make video and the clip lab) | Sheet; `static/features/clips/sheets.js` | Yes | Yes | Other forms' recipes too; says what did not apply (RC-4) |
| Phone Again with changes | Sheet over the clip's own | Yes | Yes | Same (RC-4) |
| Phone Continue sheet | The clip's own words, read from the PC | Yes | Yes | Same (RC-4) |
| Phone Make video with the PC away | The offline settings set (`clip_sets.py:135-167`) | Yes | Yes | Same (RC-4) |
| Phone Motion ideas, AI help | Saved motion words; suggestions | Motion words only | ☆ | Saved follows the library's order (RC-3) |
| Phone batch Make clips ([PHONE-BATCH](PHONE-BATCH_batch_clips_and_fixes_design.md) PB-2) | Not built; it reuses the Make a clip sheet | — | — | Gets the picker with the sheet; no extra work here |
| Phone Follow a movement ([PHONE-MOTION](PHONE-MOTION_harvest_and_follow_design.md) PM-3) | Not built | — | — | Reuse the apply rules for a driven form (section 6.2) |
| SVD, Movie Clips, Motion Library, Harvest Motion, motion conversion batch | No clip prompt | — | — | Nothing |
| Video Eval suites | Hash-pinned evidence | — | — | Deliberately excluded |

## 5. Gaps found that the design must close

Existing defects or hazards. Desktop editing makes several of them reachable far more often.

| # | Gap | Evidence | Closed in |
|---|---|---|---|
| G1 | A save checks the revision when it compiles, not when it applies. Two writers (Tk worker, phone outbox thread) have no lock: a recipe edit can be silently superseded and an order lost. | `recipes.py:466-471` vs `:587-640`; `recipe_order.py:66-83` | RC-0 |
| G2 | Saving the next revision of a recipe whose directory is gone recreates it at revision 1. | `video_recipes.py:191-204` | RC-0 |
| G3 | Delete destroys every revision; no undo. | `video_recipes.py:222-230` | RC-0 |
| G4 | A replayed receipt is looked for only in each recipe's latest revision, so after a later edit a replayed save that carries no `revision` (a by-name save) can be applied again; a replayed delete is answered "not available" although it was done. | `recipes.py:271-277`, `:331-339`, `:365-368` | RC-0 |
| G5 | A desktop write reaches the phone only at the 30 s rebuild. | `recipes.py:296-312` | RC-0 |
| G6 | Every list read parses every revision of every recipe. | `video_recipes.py:135-177` | RC-0 |
| G7 | A recipe naming a retired engine or preset cannot be saved or even renamed; a key that left the form is dropped on rename and refused from the phone editor. | `recipes.py:517-526`; `static/features/recipes/editor.js:124-127` | RC-0 |
| G8 | Phone apply: absent `smooth` switches smoothing **on**; an unavailable engine, helper, preset or length is silently ignored while the request still names the recipe; Again and Continue accept only 2, 3 or 5 s. | `static/features/clips/sheets.js:232-252`, `:336-352`; `continue.js:185-196` | RC-4 |
| G9 | A stale phone editor can only fail again ("ask again" resends the old revision); phone Rename sends no revision. | `static/features/recipes/editor.js:150-157`; `list.js:75-97` | RC-4 |
| G10 | Outside this design, noted for the picture phase: the desktop's **Update Custom** on a profile saved from the phone writes a revision without `phone_values` or phone provenance, so its denoise or ADetailer values are dropped and its form becomes "New pictures". | `generation_profile_controller.py:283-285` → `generation_profiles/service.py:439-447`; `sections_recipes.py:104-107` | Follow-up |
| G11 | The desktop's Continue mode shows **Smooth playback**, but the continuation call takes no such value and the joined clip is always smoothed. Read from source; not run. | `video_workflow_sections_v2.py:73-79`; `video_workflow_continue_v2.py:379-392`; `storyboard_submission_service.py:384-385` | RC-2 (resolved: PR #661 made the box real, so apply honours `smooth` in Continue) |

## 6. Design

### 6.1 Placement and the tab (RD-1)

"The Create tab" is ambiguous in the current app:

- **Create** is the first task group in the navigation, holding Generate, Prompt and Pipeline
  (`task_navigation_contract.py:81-90`).
- The Video Workflow tab has its own **Create | Evaluate** switch (`video_workflow_layout_v2.py:24-26`).
- The phone also has a Create tab; its recipes are under More.

**Recommended:** a new destination **Create ▸ Recipes**: stable tab id `recipes`, appended to `LEGACY_TAB_ORDER`, shown
in both workspaces (`workspace_mode_contract.py:26-28`). It matches the words literally, gives the editor a full page,
and is where picture recipes would join later. Because clip work happens under **Motion**, every picker has **Manage
recipes…**, which opens this tab on that recipe. **Alternative:** a third view on the Video Workflow switch (Create |
Recipes | Evaluate): closer to clip work, but under Motion, and the 3,800-line tab grows again.

```
Create:  Generate · Prompt · Pipeline · [Recipes]
┌ Recipes ─────────────────────────────┬───────────────────────────────────────────────┐
│ [New ▾] [Find…                     ] │ Name [ Slow turn, golden light             ]  │
│ Show: [All forms ▾]                  │ Make a clip · revision 4 · edited on the      │
│ ▾ Make a clip (6)                    │ phone, 2 Dec 14:05           [History…]       │
│    Slow turn, golden light 5.1 s phone│ ⚠ Helper 2 "…" is not installed              │
│    Street walk             3.4 s PC  │ Engine        [ Wan2.2 A14B full picture ▾ ]  │
│ ▸ Again with changes (1)             │ Length (s)    [ 5.1   ]                       │
│ ▸ Continue clip (3)                  │ Motion preset [ Gentle ▾ ]                    │
│ ▸ Saved motion words (4)             │ Motion words  [ …wrapped text…             ]  │
│                                      │ Prompt        [ …                          ]  │
│ [▲] [▼] [Copy] [Delete]              │ Negative      [ …                          ]  │
│ Deleted (2)…                         │ Seed [ Not set ▾ ]   Smooth [ Not set ▾ ]     │
│ Order saved · Undo                   │ ▸ Advanced: helper LoRAs                      │
│                                      │ [Save]  [Check]  [Revert]   [Use in Video ▾]  │
└──────────────────────────────────────┴───────────────────────────────────────────────┘
```

**List.** Grouped by clip form, each group in the owner's order. **Saved motion words** (recipes holding only `motion`
and optionally `preset`) are their own group, closed by default, so ☆ does not bury real recipes (RD-9). Columns: name,
a short summary (length or hand-off), last edited (phone or desktop, time), ⚠ when something it names is unavailable.
**Find** matches name and words; the form filter narrows the groups. The two-pane layout stacks on a narrow window as
the Video Workflow tab does. Content visibility: in SFW mode a recipe the resolver classifies as not safe shows
"Hidden" for its name and words, as other prompt surfaces do (`prompt_tab_frame_v2.py:1783`).

**Editor.** Built **only** from `recipe_forms.clip_form(target)`: one widget per descriptor kind (choice, number, text,
seed, toggle), grouped by the descriptor's `group`, labelled by its `label`. No field list is written in the GUI, so a
new descriptor appears on desktop and phone together; a test fails if a published kind or key has no desktop widget.
Every field has a **Not set** state (empty box, "Not set" choice), meaning "the recipe leaves this alone". Text boxes
wrap and grow; a pasted line break becomes a space, with a note (RD-6). Helper slots are the same flat descriptors,
laid out one row per `helper_N`.

**Actions.**

| Action | Behaviour |
|---|---|
| New ▾ | Pick a clip form; an empty editor. |
| Save | Writes the next revision. Problems are shown beside the field; warnings do not block (N1). A name already used on this form asks: **Update that one** / **Choose another name**. |
| Check | The PC's own validation, with no job built: what will be saved, values moved to a bound or cut, unavailable engine, preset or helper, keys no longer used. |
| Copy | A new recipe from the revision on screen, name "… copy". |
| Rename | The name box; saving writes a revision. |
| Delete | Moves the recipe to the recipe archive (6.5), with **Undo** in place; **Deleted…** lists and restores. No question box. |
| Move up / down, drag | Within a group. Saved at once, with **Undo**. |
| History… | The revisions, newest first, with the changed fields; **Restore this version** writes it as a new revision. |
| Use in Video ▾ | Applies it to the Video Workflow tab's matching mode and goes there. Queues nothing. |

### 6.2 One library, one picker, one apply rule

**Service.** New `src/app/clip_recipe_library.py` (toolkit-free, no Tk; same layer as `src/app/motion_prompts.py`), one
per app. It is the **only** write path for clip recipes and the order; the phone handler, Motion ideas and the desktop
call it. It adds no store: it wraps `GenerationProfileService.video_recipes` and `recipe_order`.

```
snapshot()                      ordered entries, order revision, change token, skipped-file notes
forms()                         recipe_forms.clip_form per target
check(target, values, previous) cleaned values, clamped, warnings, errors
save(name, target, values, expected_revision, recipe_id=None, surface, receipt="")
delete(recipe_id, expected_revision, surface, receipt="")   -> archive entry
deleted() / restore(entry)
history(recipe_id)
reorder(ids, expected_order_revision, surface, receipt="")
add_listener(callback)          called after any write, on the writer's thread
```

**Picker.** One widget, `ClipRecipeBar`, used by every desktop clip form: **Recipes ▾** (this form's first, then **Other
clip recipes**, then **Manage recipes…**), **Save as recipe…**, and a line saying what was filled from. A form gives it
three callables: `current_values()`, `apply(plan)` and `form_id`. It holds no rule.

**Apply.** A pure planner, `src/video/clip_recipe_apply.py`: `plan(recipe, form, context) -> (sets, skipped)`, where
`sets` are form writes and `skipped` is `[(label, value, reason)]`. The rule, as RECIPES-2: **set what the recipe holds
and the form can use; leave everything else; say what was not applied.** Never block, never queue, never record consent
(experimental and licence consent stay at Queue). Applied fields are pinned, so suggestions do not overwrite them.
Order of writes: engine, preset (which fills its suggestions), then explicit values over it.

| Recipe key | Prompt-only motion / Re-run | Continue a clip | Follow a driving video | Start & end | One Multi-shot shot or Storyboard row |
|---|---|---|---|---|---|
| `prompt` | prompt | scene prompt | scene and look | prompt | the row's prompt |
| `negative` | Avoid, if the engine reads it | same | same | same | Storyboard row's negative; a shot has none |
| `motion` | Motion words | what happens next | skipped: this mode's words box is the driver engine's own (`video_workflow_tab_frame_v2.py:2366-2373`) | skipped: no field | added to the row's prompt as `compose_prompt` does |
| `preset` | preset | Movement | Movement chip; here it sets driver controls, and edited ones stay (`:2650-2671`) | skipped: no chip | skipped |
| `duration_seconds` | nearest legal length, said if moved | same | the asked length; the driver decides how much fits | nearest legal length | shot: nearest length; Storyboard row: skipped |
| `seed` | number; "new" empties; "keep" = the parent's on a re-run, else skipped | number | number | number | the row's seed |
| `smooth` | toggle | skipped: a joined clip is always smoothed (`storyboard_submission_service.py:384-385`) | toggle | toggle | skipped: not per row |
| `workflow_id` | select it (turns **Show experimental** on if needed) | skipped: keeps the clip's engine | skipped: not a driving-video engine | skipped: not an end-image engine | skipped: not per row |
| `frame` | skipped | moves the frame slider (sharpest or last) | skipped | skipped | skipped |
| helpers | any helper key replaces both slots, if the engine takes them | same | if the engine takes them | if the engine takes them | skipped: not per row |
| `more_motion` / `less_motion` | one step from the current preset (`apply_tweaks`' ladder) | skipped | skipped | skipped | skipped |

Applying to Multi-shot's **shared words** fills the shared words and Avoid only.

A recipe made for another form is therefore usable everywhere (RD-4): a Continue recipe in Make a clip fills prompt,
negative, motion, length and helpers, and says the hand-off was skipped. Text longer than the receiving form's limit is
cut and said. The summary line, for example: *Filled from "Rain walk": prompt, motion words, length (5.1 s). Not
applied: start frame (this form has none).* The bar keeps it with a **Details** expander.

**Save as recipe** takes what the form holds, in RECIPES-2's terms: engine (Prompt-only motion only), length when the
operator chose it, preset, motion words, scene prompt (not the composed prompt), negative, seed when a number, smooth,
helpers; for Continue: scene, negative, motion, length, hand-off when it is `sharpest` or `last`, helpers. The target is
`continue_clip` in Continue, `rerun_clip` during a re-run, else `make_video`. Settings with no recipe key (shape, loop,
trim, upscale, driver, alignment, engine strengths) are listed as "not saved in recipes" (RD-7). From a driven or
start-and-end form, an engine outside the `make_video` list and the motion field are left out and said.

**Same words, same job.** Applying a `make_video` recipe on the desktop and on the phone, on one picture, with the same
seed, must give the same NJR apart from ids and surface provenance. This extends `tests/gui_v2/test_phone_clip_parity.py`
and is the acceptance test for the planner. One fixture table of apply cases (`tests/data/clip_recipe_apply_cases.json`)
is run against the Python planner and the phone page, so the two cannot drift.

**Provenance.** A job queued from a form that applied a recipe records `video_workflow.recipe {id, revision, edited:
[keys]}` in its frozen metadata, normalised like `motion_intent` and never a reason to refuse (RD-11). The phone already
records its reference (`recipes.py:643-676`).

### 6.3 Concurrent edits

One re-entrant lock per store directory, held in the store module (the controller creates its service lazily from either
thread, `generation_profile_controller.py:106-114`, so a lock on an object is not enough). Every write happens under it
with its expected revision checked **inside** the lock:

- `save` with `expected_revision` refuses `RecipeChanged` if the latest differs and `RecipeGone` if it was deleted. It
  never recreates a deleted recipe.
- `delete` and `reorder` check the same way.
- Receipts are found in **any** revision, in the archive marker and in the last 20 order receipts, so a replay is
  answered, not re-applied.

| Case | Desktop shows | Phone shows |
|---|---|---|
| Changed elsewhere while the editor is open and clean | The editor reloads, with "Updated from the phone, 14:05" | Same, on the next sync (RC-4) |
| Changed elsewhere, unsaved edits here | Banner naming the changed fields: **Load theirs** / **Keep editing** | Banner: **Load theirs** / **Keep editing** (RC-4) |
| Save meets a newer revision | **Load theirs** (mine dropped) / **Save mine as the newest** (theirs stays in History) / **Save mine as a copy** (RD-5) | Refusal `settings_stale` as today, plus **Load theirs** and **Save as a copy** (RC-4) |
| Deleted elsewhere | **Save as a new recipe** / **Close** | "No longer on the PC" and the same two |
| Both reorder | "The order changed on the phone." List reloads; the move is not applied | `settings_stale`, list reloads |

### 6.4 Live refresh

- The library tells listeners after each write. GUI listeners hop to Tk through `TkUiDispatcher`, then reread on a
  worker, newest wins, one read at a time (the pattern of `generation_profile_strip.py:164-198`). The tab also rereads
  when shown. No polling timer.
- A form that applied a recipe **keeps its values**: fields are copies, never links (RD-10). Its line changes to
  "“Rain walk” was changed on the phone · **Apply again**", or "was deleted". Nothing overwrites what is on screen.
- An open picker is filled when opened, so it is always current.
- The phone section source's `due` compares the library's change token, so a desktop write is built on the next sync
  cycle (about 5 s). The phone page still reads `recipes` at most once a minute unless a Recipes screen asks
  (`static/features/recipes/book.js:51-56`); RC-4 makes opening a picker ask when its copy is older than 10 s.

### 6.5 Delete, archive and undo (RD-3)

Delete **moves** the recipe's directory to `<profile dir>/archive/video/<id>__<UTC time>/` and adds one marker file
(`{deleted_at, surface, receipt}`, atomic publish). Restore moves it back with every revision. One archive, for desktop
and phone deletes; nothing is rewritten and nothing is purged. A restored recipe keeps its place if no order was saved in
between, else it goes to the top. The same rule covers Custom profiles deleted from the phone (a `store.py` change);
a favorite pointing at an archived profile is already handled as missing (`generation_profiles/service.py:223-234`). This is a separate folder from the output discard archive
(`<output root>/_archive`, `src/review/archive.py`), which holds generated files.

### 6.6 Availability, versions and migration

| Situation | List and editor | Apply | Save |
|---|---|---|---|
| Engine not installed, retired or not offered | ⚠; the stored value stays selected as "(not available)" | Engine skipped; the rest applies | An **unchanged** stored value is accepted with a warning; choosing an unavailable one anew is not offered |
| Preset removed | Same | Skipped | Same |
| Helper unknown, file missing, or engine takes none | ⚠ with the validator's words | Skipped | Same |
| Key no longer in the form | Shown read-only under "No longer used", with **Remove** | Ignored, listed | Carried into the next revision unless removed |
| Value outside a narrowed bound | ⚠ | Clamped, said | Clamped, said |
| Unreadable or newer-schema file | The last readable revision is used; the tab says what was skipped | — | Never overwritten (as today) |

A real block at Queue stays a block there; the library only warns. **No migration:** existing recipes (including
motion-only ones and those saved before RECIPES-2) are valid; absent keys mean "leave alone". Files are never rewritten.
A future renamed key is handled by a read-time alias in the library.

### 6.7 Performance

- Every library call runs on a `ThreadRegistry` worker; nothing in it is called on the Tk thread, including the first
  `forms()` (it builds the engine catalog).
- **Measured** (this PC, throwaway store, about 1 KB per revision, median of 7 runs, `main` code):

| Recipes × revisions | `list_latest` | recipe section build | names-only directory scan |
|---|---|---|---|
| 12 × 1 (about today) | 2.5 ms | 2.9 ms | 0.5 ms |
| 50 × 1 | 11 ms | 15 ms | 2 ms |
| 200 × 1 | 42 ms | 66 ms (4 pages) | 9 ms |
| 100 × 5 | 64 ms | 72 ms | 6 ms |
| 200 × 10 | 227 ms | 265 ms (4 pages) | 13 ms |

  Harmless today, but it grows with every edit and holds the GIL on the sync thread every 30 s.
- **Fix:** scan names, read only the newest valid revision, and cache parsed revisions by path (a revision file is
  immutable). Estimate for 200 × 10 with nothing changed: the scan (about 13 ms) plus page packing (about 25 to 40 ms).
  Page packing re-encodes a growing page for each entry (`sections_recipes.py:170-180`); cache the built pages by change
  token and order revision, and an unchanged library then costs the scan only. Acceptance: under 30 ms at 200 × 10.
- Bounds: the desktop lists at most 500 clip recipes and says when there are more. The phone keeps 200 recipes and the
  PC says on the desktop when it is truncated. The stored order's bound rises to 1,000 ids so that a desktop order never
  drops entries; the phone's `recipe_order` keeps 200, and its order is merged into the stored one, leaving unsent ids
  in place.
- Reordering a desktop group permutes only the slots that group occupies in the global order, so pictures and other
  groups keep their places.

### 6.8 Wire changes

**None required for RC-0 to RC-4.** Entries, params, controls and the `recipe_editor` feature are unchanged. Phone Rename
sends the recipe's whole values with `revision` (already in the wire). Cross-form picking is page-side: entries already
carry `kind` and `target`, and the page keeps `applies` as "made for these forms". A new page with an old PC and an old
page with a new PC both behave as today. Gateway before PC for the page changes, as usual.

Deliberately **not** added, because the entry schema is closed: a device name, notes or tags on a recipe. "Last edited"
is the existing `source` and `updated_at` (RD-12). If one is wanted later: a new optional member, gateway feature
`recipe_meta`, sent only to a gateway that lists it.

### 6.9 Picture recipes (RD-2)

Recommended **later**. They are Custom profiles bound to one model, already selectable on the desktop, with forms from
other packages, and desktop-saved ones cannot be edited on the phone (RECIPES-2 OD-R4). Joining them needs G10 fixed, a
model column, and rules for "desktop settings" profiles. The tab is built so a **Clips | Pictures** switch can be added
without moving anything.

## 7. Alternatives considered

| Alternative | Why not |
|---|---|
| **Minimal:** a desktop list with Rename and Delete over the shelf | Does not meet "modify/edit" or "available for any motion clip work"; leaves G1 to G7 live. |
| A hand-built desktop editor with its own field list | Simpler widgets, but desktop and phone drift at the first new setting. |
| Desktop sends itself phone control requests (`recipe_save`) | Reuses validation, but makes the GUI depend on the gateway request shape, receipts and prepare/confirm. A service both call is the same reuse without that. |
| A new desktop recipe store or database table | A second authority; forbidden by owner decision Q4 and `AGENTS.md` section 2. |
| Linked recipes (a form follows later edits) | A job's words would change without the operator touching the form. |
| Recipes applied by the compiler from an id | Hides what runs, and a deleted recipe would change replay. Values are copied into the form and frozen in the NJR. |

## 8. Invariants and ownership

`Intent -> Compiler -> NJR -> JobService -> Queue/Repository -> PipelineRunner.run_njr -> Handler -> Artifacts/History`
is untouched: applying a recipe only writes form fields; Queue is the form's own. One store (the generation profile
directory), one order file, one write path (the library). No second queue, runner, compiler, history or recipe authority.
The GUI renders and captures; the service validates and persists; the pipeline never reads a recipe.

Controller Surface Assessment: no ratcheted controller changes. The Video Workflow tab gains one bar and one adapter
module (`src/gui/views/video_workflow_recipe_host.py`); no rule is added to the tab file itself beyond wiring.

## 9. Self-critique (one model; not an independent review)

- **Weakest assumption: the apply table equals what each form really does.** The form applies suggestions, presets and
  pins in a particular order; a planner that writes fields in the wrong order would silently lose a value. The parity
  test and a "values read back equal values planned" test per mode are what would falsify it. RC-2 should write the
  Prompt-only parity test first.
- **Create ▸ Recipes may not be where the owner meant.** RD-1 asks. The tab is one frame; moving it into the Video
  Workflow switch later is cheap.
- **Cross-form apply can surprise:** a Continue scene prompt describes a continuation, not a first clip. The form's own
  recipes are listed first and the summary says where each came from; nothing queues by itself.
- **The descriptor-built editor will be plainer** than a hand-built one (helpers especially).
- **Not verified:** real-phone behaviour, the live app, Tk performance with a large Treeview, deployed gateway features.

## 10. Slices

Estimates are rough lines, product + tests. Each ships alone.

| Slice | What the owner gets | Contents | Estimate | Needs |
|---|---|---|---|---|
| **RC-0** Safe library | Deleted recipes are kept (restore screen in RC-1); no silently lost edits | `clip_recipe_library.py`; lock and expected revision; no resurrection; archive and restore; receipts; newest-revision read and cache; change token → `due`; carry unused keys and unchanged unavailable values; handler and Motion ideas use the library | 450 + 450 | — |
| **RC-1** Recipes tab | See, edit, create, copy, rename, delete, restore, reorder, check, history | Tab, list, descriptor editor, conflicts, live refresh, content visibility, navigation | 1,000 + 600 | RC-0 |
| **RC-2** Use them in Video | Apply and Save as recipe in every Video Workflow mode | Planner, `ClipRecipeBar`, tab adapter, Use in Video, parity, provenance, G11 | 650 + 550 | RC-0 (RC-1 for Manage and Use in) |
| **RC-3** The other desktop forms | Storyboard rows, Multi-shot shots, Motion ideas in library order | Row-level bar, planner cases | 300 + 250 | RC-2 |
| **RC-4** Phone catches up | Every clip recipe on every clip sheet, honest "not applied", usable conflicts, Recipes card on the phone's Create tab | Page changes, G8 and G9, shared apply cases | 350 + 350 | RC-0; gateway deploy |
| **RC-5** (optional) | Export and import recipes as one file | `stablenew.clip_recipes.v1` JSON; import makes new recipes, checked, never overwrites. **Built 2026-12-05** (section 14) | 200 + 150 | RC-1 |
| **RC-6** (optional) | Picture recipes in the same tab | Fix G10 first; own design note | not sized | RC-1 |

RC-2 and RC-1 touch different files apart from navigation and can run one after another or, with care, in parallel after
RC-0. RC-4 shares `static/features/clips/*` with PHONE-BATCH PB-2 and PHONE-MOTION PM-3: do not run them in parallel.
Documentation per slice: a `REVIEW_GATEWAY.md` section where the phone changes (RC-0, RC-4),
`docs/Subsystems/Video/VIDEO_PIPELINE.md` section 4 for the desktop (RC-1 to RC-3), the `docs/CODEX_MAP.md` video row.

### Slice status

| Slice | Status |
|---|---|
| RC-0 | **Built, 2026-12-04**: `clip_recipe_library.py`; store lock, expected revision, no resurrection, archive and restore (clip recipes and Custom profiles), receipts in any revision, archive marker and the last 20 order receipts, newest-revision read and parse cache, change count to `due`, carried unused keys and unchanged unavailable values, `recipes` pages cached by what they were built from; phone handler and the motion-prompt star call the library. Phone side in `REVIEW_GATEWAY.md` section 37. Also fixed: the order file's second save always failed (it was published no-replace). G8 pulled forward from RC-4: a recipe that names no smoothing leaves the phone's toggle as it was. **Not in RC-0:** the order bound of 1,000 and the merge of a phone order into a longer stored one (6.7, with the desktop reorder in RC-1). |
| RC-1 | **Built, 2026-12-04**: Create > Recipes (`recipes_tab_v2.py`, `recipes_tab_dialogs_v2.py`, `recipe_library_contract.py`): list grouped by clip form with a closed Saved motion words group, Find, form filter, warning marks, SFW "Hidden", 500-row cap; descriptor-built editor with *Not set*, Save, Check, Revert, Copy, rename, name-clash question, No longer used / Remove, History with Restore, Delete with Undo, Deleted..., group-only Up/Down with Undo, every conflict row of 6.3, live refresh from the library's listener (a phone write reloads a clean editor, banners an edited one). Also the two RC-0 deferrals: the stored order's bound is 1,000 and the phone's 200 are merged into it (`merge_order`, `ClipRecipeLibrary.reorder_slots`; the phone result `count` stays within its wire bound of 200). Tab id `recipes` appended; shown in Simple and Advanced. **Not in RC-1:** drag-to-reorder (Up/Down buttons only), **Use in Video** and **Manage recipes...** (they need RC-2's Video Workflow bar). |
| RC-2 | **Built, 2026-12-04**: `src/video/clip_recipe_apply.py` (pure planner: `plan`, `values_to_save`, the provenance record), `ClipRecipeBar` + `VideoRecipeHost` in `video_workflow_recipe_host.py` (header row 1, every mode, hidden in Evaluate), Apply and Save as recipe through `clip_recipe_library.py` on workers, "Apply again"/"was deleted" notice, Use in Video (Recipes tab button, `MainWindowV2.use_recipe_in_video`) and Manage recipes... (`MainWindowV2.show_recipe`), `ContinueClipPanel.pick`/`choose_pick`, `video_workflow.recipe` provenance in the NJR (also through the Continue request). **G11 resolved differently from the design:** PR #661 made the Smooth playback box control smoothing, so `smooth` is a real recipe field in Continue (apply honours it; not "always on"). **Follow-up:** the `continue_clip` recipe form has no `smooth` key (`phone_control/recipe_forms.py`, PM-3's area), so Save in Continue names Smooth playback as not kept. Parity with the phone job: `test_recipe_apply_parity_rc2.py`. |
| RC-3 | **Built, 2026-12-04**: the same compact `ClipRecipeBar` under each Storyboard Continue row and each Multi-shot shot (`clip_row_recipes_v2.py`: `StoryboardRowRecipeHost`, `ShotRecipeHost`, `ShotRecipeSupport`; `ContinueRowsV2` takes an optional bar factory and gives each row two grid rows), RC-2's planner extended with two row forms (`MODE_ROW`, `MODE_SHOT`: prompt with the motion words added as `compose_prompt` does, Avoid for a Storyboard row, seed, a shot's nearest legal length; everything else named as not applied, smoothing "not per row: a joined clip's cut smoothing is the take's") and `values_to_save` (a Storyboard row saves as Continue clip: prompt and Avoid, seed named as not kept; a shot as Make a clip: prompt, seed, length, keyframe named). Per-row apply fills only that row and queues nothing. Motion ideas' Saved list (and the phone's) follows the library's order (`saved_ideas` reads `snapshot()`). **Not in RC-3:** `video_workflow.recipe` provenance for a row (the Continue request carries one record, not one per row; no `storyboard_submission_service` change), Multi-shot's shared-words apply is RC-2's header bar. |
| RC-5 | **Built, 2026-12-05**: `src/app/clip_recipe_transfer.py` (one `stablenew.clip_recipes.v1` file; export all or the selected recipe, import with a per-entry report) and Export all... / Export selected... / Import... on Create > Recipes (`recipes_tab_v2.py`, `recipes_tab_transfer_v2.py`). Choices the design left open are in section 14. No wire, schema, store or phone change. |
| RC-4, RC-6 | Not started. |

## 11. Acceptance criteria and tests

All tests hermetic: temporary profile directory, no network, GPU or live app; Tk tests inject confirm callables (no
modal boxes).

| Slice | Accepted when |
|---|---|
| RC-0 | Two threads saving one revision: one succeeds, one gets `RecipeChanged`; a save between a phone's compile and apply refuses `settings_stale`; a save after delete never recreates; delete then restore returns every revision byte-identical; replayed save, delete and order receipts are answered once, including after a later desktop edit; a desktop write makes the recipes source due; a recipe naming a removed engine can be renamed and keeps the value; an unused key survives a save; section build under 30 ms at 200 × 10 unchanged; existing recipe tests pass; wire bodies unchanged against the schema |
| RC-1 | Every key and kind of the three forms has a widget (test fails on a new one); create, edit, copy, rename, delete, undo, restore, reorder within a group without moving others, history restore; each conflict row of 6.3; a phone write updates an open clean editor and only banners a dirty one; no library call on the Tk thread (a test double that fails on the Tk thread); SFW mode hides; tab id appended and stored tab restores; Simple and Advanced both show it; 500-entry list |
| RC-2 | Apply case table for every cell of 6.2; values read back equal the plan in each mode; unknown engine, preset, helper applies the rest and says so; Save as recipe then apply is identity on the same form; desktop NJR equals phone NJR for a `make_video` recipe; applying queues nothing and records no consent; a changed recipe never rewrites fields; recipe provenance survives replay |
| RC-3 | Row apply and save; shared-words apply; Motion ideas Saved follows library order; Storyboard queue unchanged without a recipe |
| RC-5 | Round trip (export, then import into an empty store, gives equal recipes: name, form, version, values); a file of another version, kind or shape is refused whole with nothing written; an entry with an unknown setting, an unavailable value, a file path or tag, a bad name or a newer form version is skipped alone and named; a name already used is renamed, never overwritten, and an identical recipe is a duplicate (importing a file twice adds nothing); the file carries no id, revision, provenance or time |
| RC-4 | Phone e2e: other forms' recipes listed under a second heading; the shared apply cases; absent `smooth` leaves the toggle; any length applies on Again and Continue (nearest, said); not-applied line; stale editor loads theirs; rename after a change refuses; older PC and older gateway unchanged; picture at least 75% of the screen and at most two chip rows wherever a sheet changes |

Validation per slice: focused tests, then `python tools/ci/run_pr_gate.py --parity`; the hosted `full-suite` and
`windows` checks are the verdict. Owner acceptance in the live app and on the phone is separate and not claimed by tests.

## 12. Expected usage, authorization and stop conditions

Usage, order of magnitude per slice: RC-0 8M cache-read / 60k output; RC-1 15M / 120k; RC-2 14M / 110k; RC-3 6M / 40k;
RC-4 10M / 70k. One fresh session per slice (`AGENTS.md` section 7).

This document authorizes nothing. Implementation needs the owner's go; pushing, merging, deploying the gateway and
updating the running app each need their own. Stop and ask if a slice needs a gateway schema member, a change to the
recipe file schema, any rewrite or purge of stored recipes, a new queue, runner or store, or a change to what a queued
job contains beyond the provenance in 6.2.

Exclusions: GPU runs, picture recipes (RC-6), Video Eval suites, new clip recipe targets, tags or notes on recipes,
recipe sharing between PCs beyond RC-5.

## 13. Owner decisions

Accepted 2026-12-03: every recommendation below, as written ("Accept all").

| RD | Question | Recommendation |
|---|---|---|
| RD-1 | Where is "the Create tab"? | **A new desktop Create ▸ Recipes destination** (both workspaces), with Manage recipes… from every picker, plus a card on the phone's Create tab that opens its recipes. Alternative: a Recipes view on the Video Workflow tab's Create \| Evaluate switch. |
| RD-2 | Picture recipes in the same section? | **Later** (RC-6). Clips now. |
| RD-3 | What does Delete do? | **Move to a recipe archive** with Undo and Restore, never purged; also for phone deletes, pictures included. |
| RD-4 | Can a recipe made for one clip form be applied on another? | **Yes**, on desktop and phone: apply what fits, list the rest. |
| RD-5 | Desktop save meets a newer phone edit? | Offer **Load theirs / Save mine as the newest / Save as a copy**. No saved version is lost with any of them. |
| RD-6 | Line breaks in recipe prompts? | **Keep one line** (the store's rule and what the phone sends). |
| RD-7 | Should recipes also hold shape, loop, trim, upscale, driver or strengths? | **Not now.** Say what was not saved. |
| RD-8 | New recipe kinds for Follow a driving video, Start & end, Multi-shot? | **No:** apply the fields that fit; revisit with Follow a movement on the phone (PM-3). |
| RD-9 | Show ☆ motion words among recipes? | **Yes, as their own closed group.** |
| RD-10 | Should a form follow later edits to the recipe it applied? | **No:** copy values; offer **Apply again**. |
| RD-11 | Record on a desktop-made job which recipe filled it? | **Yes**, as provenance only. |
| RD-12 | Is "phone or desktop, and when" enough for "where it was edited"? | **Yes** (no wire change). A device name would need a gateway change. |

## 14. RC-5 as built: export and import (choices the design left open)

The design (section 10) gave RC-5 one row: `stablenew.clip_recipes.v1` JSON, import makes new recipes, checked, never
overwrites. Choosing the conservative option each time:

- **File.** `{"schema": "stablenew.clip_recipes.v1", "exported_at": ..., "recipes": [{name, target, settings_version, values}]}`,
  in the owner's order. Ids, revisions, history, provenance, receipts and times are not exported and are never read on import.
  A newer schema (`...v2`) is refused whole, with the version named. At most 4 MiB and 500 recipes.
- **Import never writes a revision of an existing recipe.** Every accepted entry is a new recipe (a new id, revision 1,
  `surface: desktop`, `made_as: import`). Same form and name (any case or spacing) with different values: imported as
  "name copy" / "name copy 2" and said. Same form, same values and the same name or an earlier import's copy of it:
  a duplicate, skipped and said, so a second import of one file adds nothing. No "replace" or "update" choice is offered.
- **Safety is the library's own check**, not a second rule set: the form's descriptors (unknown keys refused), the PC's
  offered engines, presets and helpers, words that name a file (path separators, `..`, drive letters, file tags), one-line
  text, bounds. A refusal skips that entry only. Because a choice not offered on this PC cannot be saved anywhere (6.6), a
  recipe naming an engine, preset or helper that is not installed here is skipped on import (and named) rather than imported
  with a warning; a library moved to a PC that lacks the engine loses those entries from the import, not from the file.
- **Versions.** An entry's `settings_version` above this build's form version is skipped; an older one is imported as it
  was (the values were checked against the current form). An unknown form target is skipped by name.
- **Not carried:** order (imported recipes list first in their groups, newest first), the archive, history, and recipes of
  forms this build lacks. Export in SFW mode leaves out the recipes the resolver hides and says how many.
- **Phone:** nothing changes. Imported recipes reach the phone through the ordinary 30 s `recipes` section, as any desktop
  write does.

# RECIPES-2: recipes hold every prompt and setting, and are edited and ordered on the phone

Status: open

Status: design written 2026-12-02; built on `claude/cont-edit-844e03` with the recommended defaults. Not deployed, not
tried on a phone. Extends PHONE-CONTROL P5 ([REVIEW_GATEWAY](../Subsystems/ReviewGateway/REVIEW_GATEWAY.md) section 23)
and uses the Continue fields of [CONT-EDIT](CONT-EDIT_continue_sheet_design.md).

Execution class: Standard. Model recommendation: Claude Code Sonnet 5.5 High; Codex GPT-6.1 Sol High.

## 1. The owner's request (2026-12-02)

> The "recipe" should include all prompts and the settings. I'd also like the ability to create, edit, delete, and
> re-order "recipes" in the phone app.

## 2. What exists and what is missing

| Today | Missing |
|---|---|
| A clip recipe stores what a sheet's `values()` sends: only what differs from the default. | The negative prompt (no clip form has one but Continue after CONT-EDIT), helper LoRAs, Continue's scene, motion and hand-off, and the settings left at their default. |
| More › Recipes: view, **Rename**, **Delete**. Create is **Save as recipe** under a form. | Editing any value, creating from nothing, copying, ordering. |
| The `recipes` section is one 60 KiB document, newest first. | Room for long prompts (about six full recipes would fill it), and an order. |

## 3. What a recipe holds

A clip recipe holds **everything the form holds when it is saved**, defaults included:

| Form | Keys |
|---|---|
| Make a clip | `workflow_id`, `duration_seconds` (when a length is chosen), `preset`, `motion`, `prompt`, `negative`, `seed` (when a number), `smooth`, helpers |
| Again with changes | `preset`, `duration_seconds`, `more_motion` / `less_motion`, `motion`, `prompt`, `negative`, `seed`, helpers |
| Continue clip | `prompt` (scene), `negative`, `motion`, `duration_seconds` (when chosen), `frame` (`sharpest` or `last`), helpers |

Helpers are the sheet's own keys (`helper_1`, `helper_1_high`, `helper_1_low`, `helper_2`…; `helper_1: "none"`
for none). Never saved: a confirmation tick, `frame_s` and `frame: at` (they belong to one clip). An empty text is not
stored. Image recipes keep today's keys.

**New clip settings** (added to the sets; no version bump): `negative` on Make a clip and Again with changes (empty:
as before), and `helper_*` on Continue clip (absent: the source clip's own, CONT-1). A negative the engine does not
read is shown "not applied".

**Applying** a recipe sets every field it holds and leaves the others. A Continue recipe's scene and negative replace
the pre-filled ones: that is what a recipe with them means; the owner can edit before asking.

## 4. The phone

**More › Recipes** lists Pictures and Clips in the owner's order. Each row has a drag handle **≡** (touch drag; Arrow
Up and Down on the focused handle). After a move, **Save order** and **Cancel** appear. **New recipe** asks which clip
form and opens an empty editor.

**A recipe's screen** is its editor: the name, then every field of its form (multi-line boxes that grow, selects and
number boxes, helper rows), filled from the recipe. Buttons: **Check on the PC** (the PC's summary, then **Save**), **Copy**
(a new recipe from this one, editable), **Delete**. Leaving a field empty removes it from the recipe. A profile saved
in the desktop's model picker can only be renamed or deleted, as today.

## 5. Wire contract

Gateway feature **`recipe_editor`**. A PC sends the new members only to a gateway that lists it; an older gateway gets
today's section.

**`recipe_save`** gains, on prepare or queue:

| Param | Meaning |
|---|---|
| `revision` | The revision the editor opened. `values` are then the **whole** recipe (absent keys are removed). A different latest revision refuses `settings_stale`. |
| `copy_of` | With `target {recipe: null}`: the recipe a new one copies its form and model from. |

Without them a save behaves as in section 23. A new save under an existing name stays that recipe's next revision.

**`recipe_order`** (new control, target `{recipe: null}`; prepare, confirm or queue): `order` (1 to 200 recipe ids)
and `order_revision` (the one the phone ordered; 0 when never ordered). A different current one refuses
`settings_stale`. Ids no longer present are dropped. The phone sends one `queue` step on **Save order**: nothing runs,
and moving rows needs no second tap. `result.recipe_order` is `{order_revision, count}`.

**Sections.**

- `recipes`: today's body plus `order_revision` and `pages` (how many pages in all). Entries in the owner's order;
  recipes never ordered come first, newest first.
- `recipes/<n>` (n from 1): `{recipes}`, the following entries, each page within 60 KiB. The phone reads exactly
  `pages - 1` of them.
- `recipe_forms` (new): `{forms}`, one descriptor set per recipe form the PC can check (the same sets `recipe_save`
  checks against), without values. Helper choices and strengths are in them as ordinary settings.

**Compatibility.** Gateway first, then the PC. A newer page with an older PC sees no `order_revision`: it shows today's
list and Rename / Delete. An older page ignores the new members.

## 6. Ordering and conflicts on the PC

The order is one small file beside the profiles, `<profile dir>/recipe_order.json`
`{schema_version, revision, order, receipt}`, written atomically (`src/generation_profiles/recipe_order.py`). It spans
image and clip recipes. A new revision of a recipe keeps its place (the id is the place). Deleting leaves a stale id,
ignored and dropped at the next save. Applying is idempotent by receipt id. The desktop model picker keeps its own
order (OD-R2).

Edits follow the existing immutable-revision rule: a save writes `r000N+1.json`; nothing is overwritten. The new
`revision` check stops an editor opened before a desktop or second-phone change from silently replacing it.

## 7. Files

| Area | Change |
|---|---|
| `src/generation_profiles/recipe_order.py` (new) | The order store. |
| `src/app/phone_control/recipes.py`, `sections_recipes.py`, `recipe_forms.py` (new), `registry.py` | Whole-value save, copy, order, pages, forms. |
| `clip_sets.py`, `continue_sets.py`, `clips.py` | `negative` on Make a clip and Again; helpers on Continue. |
| protocol, schema, gateway `store.py`, `catalog_sections.py`, `sync_app.py` | `recipe_order`, params, section names, feature. |
| `static/features/recipes/*` (`editor.js`, `order.js` new), `features/clips/*`, `core/catalog.js` | Editor, order, sheets' whole values, negative and Continue helpers. |

Controller Surface Assessment: no controller change. No queue, runner or second store: the existing profile store, one
order file beside it, and the existing control layer.

## 8. Tests and validation plan

PC: save with every key per form, helper validation, never-saved keys, replace and conflict, copy (image keeps model),
order apply / stale / idempotent / unknown ids, pages and forms within bounds against the gateway schema, older-gateway
body unchanged; Continue helper request reaches the take; negative on make and rerun. Phone e2e: editor round trip,
new, copy, delete, drag and keyboard reorder, long recipe apply, older PC. Late gate as for CONT-EDIT.

## 9. Open owner decisions (built with the recommendation)

| OD | Question | Recommendation (built) |
|---|---|---|
| OD-R1 | Does a new recipe go to the top or the bottom? | **Top** (as the list is today), until it is moved. |
| OD-R2 | Does the phone's order change the desktop model picker? | **No.** |
| OD-R3 | Create image recipes from nothing on the phone? | **No:** an image recipe belongs to a model. **Copy** one, or **Save as recipe** from a picture. |
| OD-R4 | Edit the values of a desktop-saved profile from the phone? | **No:** rename and delete only, as today. |
| OD-R5 | A negative box on Make a clip and Again with changes? | **Yes**, so recipes can hold all prompts. |
| OD-R6 | Do image recipes also store prompts? | **No:** prompts belong to PromptPacks and Edit prompt; image recipes stay settings. |
| OD-R7 | A confirm step for reordering? | **No** (one tap, `queue` step). Save, copy and delete keep the summary. |

## 10. Not covered

Real-phone drag behaviour; GPU runs of Continue with helpers (CONT-1 ran takes with helpers against a fake ComfyUI
only); a desktop clip-recipe manager.

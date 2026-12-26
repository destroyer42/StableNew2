// More › Recipes: the PC's recipes, one screen each (PHONE-CONTROL 6, screen S7). A recipe is used from a settings
// form ("Recipes" under it). RECIPES-2: with a PC that keeps their order, they are made, edited, copied, deleted and
// moved here; with an older one, and for a profile saved on the desktop, a screen has Rename and Delete.

import { helped } from "../../core/controls.js";
import { el, show } from "../../core/dom.js";
import { dropDraft, keepText } from "../../core/drafts.js";
import { checkButton } from "../../core/flow.js";
import { segmented } from "../../core/kit/segmented.js";
import { route } from "../../core/router.js";
import { canQueue, loadScopes } from "../../core/session.js";
import { FORMS, allRecipes, askPc, editable, forLine, formFor, keepTab, keptTab, recipeById, saveable, sync, tabOf, valuesLine } from "./book.js";
import { editRecipe } from "./editor.js";
import { extrasPart } from "./extras.js";
import { ordering } from "./order.js";

const NEW_FORMS = ["make_video", "rerun_clip", "continue_clip"]; // an image recipe belongs to a model
const DESKTOP = "txt2img";

export function moreRow() {
  if (!canQueue()) return null;
  const count = allRecipes().length;
  return el("button", {
    type: "button",
    class: "wide",
    text: count ? `Recipes (${count})` : "Recipes",
    onclick: () => (location.hash = "#/recipes"),
  });
}

const row = (recipe) =>
  el("button", { type: "button", class: "run recipe-row", onclick: () => (location.hash = `#/recipes/${encodeURIComponent(recipe.id)}`) }, [
    el("h2", { text: recipe.name }),
    el("p", { class: "muted", text: forLine(recipe) }),
    el("p", { class: "recipe-values", text: valuesLine(recipe.target, recipe.values) || "No settings" }),
  ]);

const TABS = { images: "Pictures", clips: "Clips" };

// What an empty tab says: how such a recipe is made. ``may``: this phone makes new clip recipes itself.
const emptyText = (tab, may) =>
  tab === "images"
    ? "No picture recipes yet. Under a picture's request form, Save as recipe keeps those options on the PC."
    : may
      ? "No clip recipes yet. Tap New recipe, or use Save as recipe under a clip's request form."
      : "No clip recipes yet. Under a clip's request form, Save as recipe keeps those options on the PC.";

export async function showList(params, view) {
  await loadScopes();
  await sync();
  if (!view.alive()) return;
  const found = allRecipes();
  const of = Object.fromEntries(Object.keys(TABS).map((tab) => [tab, found.filter((recipe) => tabOf(recipe) === tab)]));
  const kept = keptTab();
  const first = Object.hasOwn(TABS, kept) ? kept : of.images.length ? "images" : "clips";
  if (found.length) keepTab(first); // an empty list may be one the PC has not sent yet: nothing to remember
  const may = canQueue() && editable();
  const order = may ? ordering(row, found.map((recipe) => recipe.id)) : null;
  // Both lists are built once and swapped, so that moves not yet saved are still there after a look at the other tab.
  const lists = Object.fromEntries(Object.entries(of).map(([tab, list]) => [tab, order ? [order.list(list)] : list.map(row)]));
  const hint = el("p", { class: "muted", hook: "recipes.hint" });
  const make = may ? starter() : null;
  const panel = el("div", { hook: "recipes.list" });
  const open = (tab) => {
    hint.textContent = of[tab].length ? "Use one from a request form: open Adjust options, then Recipes." : emptyText(tab, may);
    if (make) make.hidden = tab !== "clips"; // a new recipe made here is a clip's
    panel.replaceChildren(...lists[tab]);
  };
  const tabs = segmented({
    label: "Kind of recipe",
    options: Object.entries(TABS).map(([id, text]) => ({ id, text: `${text} (${of[id].length})` })),
    chosen: first,
    onPick: (tab) => {
      keepTab(tab);
      open(tab);
    },
    hook: "recipes.tabs",
  });
  open(first);
  show("Recipes", true, helped(tabs, "recipes.tabs"), hint, make, order?.bar, panel);
}

// "New recipe" asks which clip form, then opens its empty editor.
function starter() {
  const forms = el("div", { class: "tools", role: "group", "aria-label": "New recipe for" }, NEW_FORMS.map((target) =>
    el("button", { type: "button", class: "grow", text: FORMS[target], onclick: () => (location.hash = `#/recipes/new/${target}`) }),
  ));
  forms.hidden = true;
  const open = el("button", { type: "button", class: "wide", "aria-expanded": "false", text: "New recipe", onclick: () => {
    forms.hidden = !forms.hidden;
    open.setAttribute("aria-expanded", String(!forms.hidden));
  } });
  return el("div", { class: "recipe-new" }, [open, forms]);
}

function renamer(recipe, place) {
  const name = el("input", { type: "text", "aria-label": "New name", maxlength: "60", value: recipe.name, autocomplete: "off" });
  const ask = el("div", {});
  const draft = `recipe-rename:${recipe.id}`;
  const typed = keepText(draft, { name });
  const send = () => {
    const named = name.value.replace(/[\u0000-\u001f\u007f]+/g, " ").replace(/\s+/g, " ").trim();
    if (!named || /[\\/]/.test(named) || named === recipe.name) return;
    // RC-4 (G9): with a PC that keeps revisions the rename names the one it was made from, so it is refused if the
    // recipe changed since ("Load theirs" then shows the PC's copy). A clip recipe sends its whole values and a
    // profile saved on the desktop none (the PC keeps its own). A picture recipe saved on the phone, and an older
    // PC, are sent what they always were: that PC reads a revision as "the whole recipe is here".
    const guard = editable() && (recipe.kind === "clip" || recipe.target === DESKTOP);
    const values = guard && recipe.kind === "clip" ? saveable(recipe.values) : {};
    askPc(ask, {
      control: "recipe_save",
      target: { recipe: recipe.id },
      params: { name: named, for: recipe.target, values, ...(guard ? { revision: recipe.revision } : {}) },
      confirmText: "Rename",
      refused: (code) =>
        code === "settings_stale"
          ? [el("button", { type: "button", class: "grow", text: "Load theirs", onclick: async () => { await sync(true); route(); } })]
          : null,
      done: () => (dropDraft(draft), route()), // the screen again, with the PC's new name
    });
  };
  place.replaceChildren(...(typed.line ? [typed.line] : []), name, el("div", { class: "sheet-actions" }, [checkButton(send)]), ask);
}

function deleter(recipe, place) {
  askPc(place, {
    control: "recipe_delete",
    target: { recipe: recipe.id },
    params: {},
    confirmText: "Delete",
    done: () => (location.hash = "#/recipes"),
  });
}

const gone = (text) => show("Recipe", true, el("p", { class: "muted", text }));
const NO_FORM = "The PC has not sent this recipe's form yet. Try again when it is on.";

// The editor of a recipe, when this phone may queue and the PC publishes its form; else null.
const formOf = (recipe) => (canQueue() && editable() && recipe.target !== DESKTOP ? formFor(recipe.target) : null);

export async function showNew(params, view) {
  await loadScopes();
  await sync();
  if (!view.alive()) return;
  const descriptors = canQueue() && editable() && NEW_FORMS.includes(params.target) ? formFor(params.target) : null;
  if (!descriptors) return gone(NO_FORM);
  keepTab("clips");
  editRecipe({ recipe: null, target: params.target, title: `New recipe · ${FORMS[params.target]}`, descriptors, remove: deleter });
}

export async function showCopy(params, view) {
  await loadScopes();
  await sync();
  if (!view.alive()) return;
  const recipe = recipeById(params.id);
  if (!recipe) return gone("This recipe is no longer on the PC.");
  const descriptors = formOf(recipe);
  if (!descriptors) return gone(NO_FORM);
  keepTab(tabOf(recipe));
  editRecipe({ recipe, target: recipe.target, title: "Copy recipe", descriptors, copy: true, remove: deleter });
}

export async function showRecipe(params, view) {
  await loadScopes();
  await sync();
  if (!view.alive()) return;
  const recipe = recipeById(params.id);
  if (!recipe) return gone("This recipe is no longer on the PC.");
  keepTab(tabOf(recipe)); // back, and after a delete, the list shows this recipe's tab
  const descriptors = formOf(recipe);
  if (descriptors) return editRecipe({ recipe, target: recipe.target, title: recipe.name, descriptors, remove: deleter });
  const place = el("div", { class: "recipe-ask" });
  const values = Object.entries(recipe.values || {});
  const may = canQueue();
  show(
    recipe.name,
    true,
    el("p", { class: "muted", text: forLine(recipe) }),
    el("p", { text: `Fills: ${recipe.applies.map((target) => FORMS[target] || target).join(", ")}.` }),
    ...values.map(([key]) => el("p", { class: "recipe-value", text: valuesLine(recipe.target, { [key]: recipe.values[key] }) })),
    values.length ? null : el("p", { class: "muted", text: "It holds no settings." }),
    may ? extrasPart(recipe)?.node : null,
    helped(el("p", { class: "muted", hook: "recipes.revision", text: `Revision ${recipe.revision}${recipe.updated_at ? `, saved ${recipe.updated_at.slice(0, 10)}` : ""}.` }), "prompts.recipe.revision"),
    may
      ? el("div", { class: "tools" }, [
          el("button", { type: "button", class: "grow", text: "Rename", onclick: () => renamer(recipe, place) }),
          el("button", { type: "button", class: "grow", text: "Delete", onclick: () => deleter(recipe, place) }),
        ])
      : null,
    place,
  );
}

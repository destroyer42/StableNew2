// "Recipes" and "Save as recipe" under any settings form (the "form.tools" slot, PHONE-CONTROL 4.2 and 6). Both open
// in place, inside the form, so the sheet the form is in stays as it is: nothing covers or shrinks a picture.

import { bus } from "../../core/bus.js";
import { settingsFor } from "../../core/catalog.js";
import { draftId, dropDraft, keepText } from "../../core/drafts.js";
import { canQueue } from "../../core/session.js";
import { el, toast } from "../../core/dom.js";
import { checkButton } from "../../core/flow.js";
import { FORMS, allRecipes, askPc, editable, isClipForm, isRecipeList, otherClipRecipes, recipeForm, recipesFor, sameName, saveable, sync, valuesLine } from "./book.js";
import { details, summary } from "../../core/applied.js";

const MAX_NAME = 60;
const OLD_MS = 10000; // opening the list asks the PC again when this phone's copy is older than this
const cleanName = (value) => value.replace(/[\u0000-\u001f\u007f]+/g, " ").replace(/\s+/g, " ").trim();

// Fill the form from one recipe; the form marks what it filled and names the recipe when it is sent. A clip sheet
// answers with "form:applied" (what it set and what it could not), which ``note`` and ``why`` then show.
function useRecipe(sheet, recipe, note) {
  note.textContent = `Filled from “${recipe.name}”. Check the options, then ask the PC as usual.`;
  bus.emit("form:apply", {
    target: sheet,
    values: saveable(recipe.values),
    note: "from_recipe",
    name: recipe.name,
    recipe: { id: recipe.id, revision: recipe.revision },
  });
  toast(`Filled from “${recipe.name}”`);
}

const pick = (sheet, target, descriptors, note) => (recipe) =>
  el("button", { type: "button", class: "recipe-pick", onclick: () => useRecipe(sheet, recipe, note) }, [
    el("span", { class: "recipe-name", text: recipe.name }),
    el("span", { class: "muted recipe-values", text: valuesLine(target, recipe.values, descriptors) || "No settings" }),
  ]);

// ``shown``: the list starts open (it was open when it was drawn again). A clip form also lists the other clip
// recipes under a second heading (RECIPES-3 RC-4): what fits is filled and the rest is said.
function picker(sheet, item, descriptors, note, shown = false) {
  const target = recipeForm(sheet);
  const found = recipesFor(target, item);
  const others = otherClipRecipes(target, found);
  if (!found.length && !others.length) return null;
  const list = el("div", { class: "recipe-picks", role: "group", "aria-label": "Recipes" });
  list.hidden = !shown;
  const draw = pick(sheet, target, descriptors, note);
  list.append(
    ...found.map(draw),
    ...(others.length ? [el("h3", { class: "recipe-heading", text: "Other clip recipes" }), ...others.map(draw)] : []),
  );
  const open = el("button", {
    type: "button",
    "aria-expanded": String(shown),
    text: `Recipes (${found.length + others.length}) ▾`,
    onclick: () => {
      list.hidden = !list.hidden;
      open.setAttribute("aria-expanded", String(!list.hidden));
      if (!list.hidden) void sync(false, 0, OLD_MS);
    },
  });
  return { open, list };
}

// The item the PC reads the rest of the settings from: the picture for an image form, the clip for a clip's own.
function sourceOf(target, item) {
  if (!item || !item.library_id) return null;
  if (target === "continue_clip" && editable()) return null; // its sheet holds all of it
  const video = item.kind === "video";
  if (isClipForm(target) ? !video || target === "make_video" : video) return null;
  return { library_id: item.library_id, sha256: item.sha256 };
}

// "Save as recipe" opens a new form unless a form is open and nothing was sent from it yet: after a save or a refusal
// the same tap starts the next recipe, never a tap that only closes what is shown (owner report, 2026-11-29).
function saver(target, item, descriptors, read) {
  const place = el("div", { class: "recipe-save", hidden: "" });
  let editing = false;
  const close = () => {
    place.hidden = true;
    editing = false;
  };
  const saves = (what) => (what ? `Saves: ${what}` : "Saves this picture's settings used.");
  const draw = () => {
    editing = true;
    const name = el("input", { type: "text", "data-hook": "recipes.save-name", "aria-label": "Recipe name", maxlength: String(MAX_NAME), placeholder: "Name, such as Soft skin", autocomplete: "off" });
    const draft = item?.library_id ? draftId(item, `recipe-save-${target}`) : `recipe-save-${target}`;
    const typed = keepText(draft, { name });
    const source = sourceOf(target, item);
    const what = valuesLine(target, saveable(read()), descriptors);
    const line = el("p", { class: "muted", text: saves(what) });
    const error = el("p", { class: "error", role: "alert" });
    const ask = el("div", {});
    const send = () => {
      const named = cleanName(name.value);
      if (!named || /[\\/]/.test(named)) {
        error.textContent = "Give it a name (no / or \\).";
        return;
      }
      error.textContent = "";
      // What the sheet holds now: a setting changed after the form was opened is saved too.
      const values = saveable(read());
      line.textContent = saves(valuesLine(target, values, descriptors));
      editing = false;
      // RECIPES-2: a clip recipe saved again under its name becomes what the sheet holds now, nothing more.
      const same = editable() && isClipForm(target) ? allRecipes().find((r) => r.target === target && sameName(r.name, named)) : null;
      const params = {
        name: named,
        for: target,
        values,
        ...(descriptors?.settings_version ? { settings_version: descriptors.settings_version } : {}),
        ...(source ? { item: source } : {}),
        ...(same ? { revision: same.revision } : {}),
      };
      askPc(ask, {
        control: "recipe_save",
        target: { recipe: same ? same.id : null },
        params,
        confirmText: "Save",
        done: (result) => {
          dropDraft(draft);
          place.replaceChildren(el("p", { class: "muted", text: `Saved “${result.name}”. It is under More › Recipes.` }));
        },
      });
    };
    place.replaceChildren(
      el("p", { class: "recipe-for", text: `For ${FORMS[target] || target}${item?.display?.model && !isClipForm(target) ? ` · ${item.display.model}` : ""}` }),
      ...(typed.line ? [typed.line] : []),
      name,
      line,
      source && what ? el("p", { class: "muted", text: "The rest comes from this picture's settings used." }) : null,
      error,
      el("div", { class: "sheet-actions" }, [
        el("button", { type: "button", text: "Cancel", onclick: close }),
        checkButton(send),
      ]),
      ask,
    );
  };
  const open = el("button", {
    type: "button",
    "data-hook": "recipes.save",
    text: "Save as recipe",
    onclick: () => {
      if (!place.hidden && editing) return close();
      place.hidden = false;
      draw();
    },
  });
  return { open, place };
}

// The slot's contribution: {target, descriptors, read, item?, action?}. Nothing for a phone that may not queue. The
// Recipes list is drawn again whenever the PC's recipes change on this phone, so a recipe just saved is listed without
// leaving the sheet; a list that was open stays open.
export function formTools({ target: sheet, descriptors: drawn, read, item }) {
  const target = recipeForm(sheet);
  if (!target || !FORMS[target] || !canQueue()) return null;
  const descriptors = target === sheet ? drawn : settingsFor(target) || { target };
  const note = el("p", { class: "muted recipe-note" });
  let pick = picker(sheet, item, descriptors, note);
  const save = target === "txt2img" ? null : saver(target, item, descriptors, read);
  const row = el("div", { class: "recipe-tools" }, [pick?.open, save?.open]);
  const why = el("ul", { class: "recipe-lines" });
  // A button, not a <details>: a picture form's tools sit inside its "Adjust settings" <details>, and a second summary
  // there would be ambiguous to everything that opens that one.
  why.hidden = true;
  const toggle = el("button", { type: "button", class: "link recipe-more", "aria-expanded": "false", text: "What was filled" });
  toggle.onclick = () => {
    why.hidden = !why.hidden;
    toggle.setAttribute("aria-expanded", String(!why.hidden));
  };
  const more = el("div", { class: "recipe-details", hidden: "" }, [toggle, why]);
  const node = el("div", { class: "recipes-tool" }, [row, pick?.list, save?.place, note, more]);
  // RC-4: the sheet's answer to a recipe: one line, and one line per value for Details.
  const said = (report) => {
    if (!node.isConnected) return bus.off("form:applied", said);
    if (report.target !== sheet) return;
    note.textContent = summary(report);
    why.replaceChildren(
      ...details(report).map((line) => el("li", { text: line.text, "data-key": line.key, "data-state": line.state })),
    );
    more.hidden = !why.children.length;
  };
  bus.on("form:applied", said);
  let seen = false;
  const changed = (name) => {
    if (!isRecipeList(name)) return;
    if (!node.isConnected) {
      if (seen) bus.off("catalog:changed", changed); // its sheet or form is gone
      return;
    }
    seen = true;
    const shown = Boolean(pick && !pick.list.hidden);
    pick?.open.remove();
    pick?.list.remove();
    pick = picker(sheet, item, descriptors, note, shown);
    if (pick) {
      row.prepend(pick.open);
      row.after(pick.list);
    }
  };
  bus.on("catalog:changed", changed);
  return node;
}

// MORE-INFO-2: "Save as recipe" under the settings More info read from the PC ("info.recipe"). The values are the
// PC's own, already checked against the form; the owner names the recipe and confirms, as under any form.
export function infoRecipe({ item, target, values }) {
  if (!FORMS[target] || !canQueue() || !values) return null;
  const save = saver(target, item, settingsFor(target) || { target }, () => values);
  return el("div", { class: "recipes-tool" }, [el("div", { class: "recipe-tools" }, [save.open]), save.place]);
}

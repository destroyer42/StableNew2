// "Recipes" and "Save as recipe" under any settings form (the "form.tools" slot, PHONE-CONTROL 4.2 and 6). Both open
// in place, inside the form, so the sheet the form is in stays as it is: nothing covers or shrinks a picture.

import { bus } from "../../core/bus.js";
import { canQueue } from "../../core/session.js";
import { el, toast } from "../../core/dom.js";
import { FORMS, allRecipes, askPc, editable, isClipForm, isRecipeList, recipesFor, sameName, saveable, valuesLine } from "./book.js";

const MAX_NAME = 60;
const cleanName = (value) => value.replace(/[\u0000-\u001f\u007f]+/g, " ").replace(/\s+/g, " ").trim();

// Fill the form from one recipe; the form marks what it filled and names the recipe when it is sent.
function useRecipe(target, recipe, note) {
  bus.emit("form:apply", {
    target,
    values: saveable(recipe.values),
    note: "from_recipe",
    recipe: { id: recipe.id, revision: recipe.revision },
  });
  note.textContent = `Filled from “${recipe.name}”. Check the values, then ask the PC as usual.`;
  toast(`Filled from “${recipe.name}”`);
}

// ``shown``: the list starts open (it was open when it was drawn again).
function picker(target, item, descriptors, note, shown = false) {
  const found = recipesFor(target, item);
  if (!found.length) return null;
  const list = el("div", { class: "recipe-picks", role: "group", "aria-label": "Recipes" });
  list.hidden = !shown;
  list.append(
    ...found.map((recipe) =>
      el("button", { type: "button", class: "recipe-pick", onclick: () => useRecipe(target, recipe, note) }, [
        el("span", { class: "recipe-name", text: recipe.name }),
        el("span", { class: "muted recipe-values", text: valuesLine(target, recipe.values, descriptors) || "No values" }),
      ]),
    ),
  );
  const open = el("button", {
    type: "button",
    "aria-expanded": String(shown),
    text: `Recipes (${found.length}) ▾`,
    onclick: () => {
      list.hidden = !list.hidden;
      open.setAttribute("aria-expanded", String(!list.hidden));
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
  const saves = (what) => (what ? `Saves: ${what}` : "Saves this picture's own settings.");
  const draw = () => {
    editing = true;
    const name = el("input", { type: "text", "aria-label": "Recipe name", maxlength: String(MAX_NAME), placeholder: "Name, such as Soft skin", autocomplete: "off" });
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
          place.replaceChildren(el("p", { class: "muted", text: `Saved “${result.name}”. It is under More › Recipes.` }));
        },
      });
    };
    place.replaceChildren(
      el("p", { class: "recipe-for", text: `For ${FORMS[target] || target}${item?.display?.model && !isClipForm(target) ? ` · ${item.display.model}` : ""}` }),
      name,
      line,
      source && what ? el("p", { class: "muted", text: "The rest comes from this picture's own settings." }) : null,
      error,
      el("div", { class: "sheet-actions" }, [
        el("button", { type: "button", text: "Cancel", onclick: close }),
        el("button", { type: "button", class: "primary", text: "Check on the PC", onclick: send }),
      ]),
      ask,
    );
  };
  const open = el("button", {
    type: "button",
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
export function formTools({ target, descriptors, read, item }) {
  if (!target || !FORMS[target] || !canQueue()) return null;
  const note = el("p", { class: "muted recipe-note" });
  let pick = picker(target, item, descriptors, note);
  const save = target === "txt2img" ? null : saver(target, item, descriptors, read);
  const row = el("div", { class: "recipe-tools" }, [pick?.open, save?.open]);
  const node = el("div", { class: "recipes-tool" }, [row, pick?.list, save?.place, note]);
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
    pick = picker(target, item, descriptors, note, shown);
    if (pick) {
      row.prepend(pick.open);
      row.after(pick.list);
    }
  };
  bus.on("catalog:changed", changed);
  return node;
}

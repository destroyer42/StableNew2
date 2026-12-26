// One recipe as its editor (RECIPES-2): the name and every field of its form, filled from the recipe. "Check on the
// PC" shows the PC's summary, then Save; the whole recipe is sent, so a field left empty is no longer in it. The
// fields are the PC's "recipe_forms" section, and the PC checks every value again.

import { bus } from "../../core/bus.js";
import { helped, helpedKey } from "../../core/controls.js";
import { el, show } from "../../core/dom.js";
import { dropDraft, keepText } from "../../core/drafts.js";
import { checkButton } from "../../core/flow.js";
import { route } from "../../core/router.js";
import { allRecipes, askPc, forLine, isRecipeList, recipeById, saveable, sameName, sync } from "./book.js";
import { extrasPart } from "./extras.js";
import { changedFields, copyName, updatedLine } from "./conflict.js";

const MAX_NAME = 60;
const LOADS = 8; // "Load theirs" asks the PC's list up to this many times,
const LOAD_MS = 2500; // this far apart
const LONG = 400;
const NOT_SET = "Not set";
const LOOK_MS = 500;
const LOOKS = 90; // 45 s: an older PC sends its recipes at most every 30 s
const plain = (value) => value.replace(/[\u0000-\u001f\u007f]+/g, " ").trim();
const tidy = (value) => plain(value).replace(/\s+/g, " ");

// A multi-line box that grows with its words, so all of them are on screen and the page scrolls.
function words(spec, value) {
  const input = el("textarea", {
    "aria-label": spec.label,
    class: "recipe-words",
    maxlength: String(spec.max_length || LONG),
    rows: "2",
    placeholder: "Not in this recipe",
    autocomplete: "off",
  });
  input.value = typeof value === "string" ? value : "";
  const fit = () => {
    if (!input.isConnected) return;
    input.style.height = "auto";
    input.style.height = `${input.scrollHeight + 2}px`;
  };
  input.addEventListener("input", fit);
  return { inputs: [input], read: () => plain(input.value) || undefined, fit };
}

function select(label, options, value) {
  const listed = options.some(([id]) => id === value) || value === "" ? options : [...options, [value, value]];
  const node = el("select", { "aria-label": label }, [["", NOT_SET], ...listed].map(([id, text]) => el("option", { value: id, text })));
  node.value = value;
  return node;
}

function choice(spec, value) {
  const options = (spec.choices || []).map((each) => (typeof each === "string" ? [each, each] : [each.id, each.label]));
  const input = select(spec.label, options, value === undefined ? "" : String(value));
  return { inputs: [input], read: () => input.value || undefined };
}

function toggle(spec, value) {
  const input = select(spec.label, [["on", "On"], ["off", "Off"]], typeof value === "boolean" ? (value ? "on" : "off") : "");
  return { inputs: [input], read: () => (input.value ? input.value === "on" : undefined) };
}

function numberBox(label, spec, value) {
  const input = el("input", { type: "number", inputmode: "decimal", step: String(spec.step || (spec.kind === "integer" ? 1 : "any")), placeholder: NOT_SET, "aria-label": label });
  if (spec.min !== undefined) input.min = String(spec.min);
  if (spec.max !== undefined) input.max = String(spec.max);
  input.value = typeof value === "number" ? String(value) : "";
  return input;
}

const typed = (input) => (input.value.trim() === "" || !Number.isFinite(Number(input.value)) ? undefined : Number(input.value));

function number(spec, value) {
  const input = numberBox(spec.label, spec, value);
  return { inputs: [input], read: () => typed(input) };
}

// Not set, "the same as the clip" (a clip made again), or a number.
function seed(spec, value, target) {
  const same = target === "rerun_clip" ? [["keep", "Same as the clip"]] : [];
  const mode = select(spec.label, [...same, ["number", "Number"]], typeof value === "number" ? "number" : value === "keep" ? "keep" : "");
  const box = numberBox(`${spec.label} number`, { kind: "integer", min: 0 }, value);
  box.hidden = mode.value !== "number";
  mode.addEventListener("change", () => (box.hidden = mode.value !== "number"));
  return { inputs: [mode, box], read: () => (mode.value === "number" ? typed(box) : mode.value || undefined) };
}

const KINDS = { text: words, choice, toggle, number, integer: number, seed };

function fieldsOf(descriptors, values, target) {
  return (descriptors.settings || [])
    .filter((spec) => Object.hasOwn(KINDS, spec.kind)) // never a tick, a fixed value or a kind from a newer PC
    .map((spec) => {
      const field = KINDS[spec.kind](spec, values[spec.key], target);
      const label = spec.unit ? `${spec.label} (${spec.unit})` : spec.label;
      const node = el("div", { class: "setting" }, [el("span", { class: "setting-name", text: label }), ...field.inputs]);
      return { key: spec.key, node: helpedKey(node, spec.key, target), ...field };
    });
}

// After a save, the recipe's screen once the PC's list shows what was written (it comes on a later sync cycle).
async function arrive(node, { name, recipe }) {
  const address = `#/recipes/${encodeURIComponent(recipe.id)}`;
  node.replaceChildren(el("p", { class: "muted", role: "status", text: `Saved “${name}”. The PC's list updates shortly.` }));
  for (let looked = 0; looked < LOOKS && node.isConnected; looked += 1) {
    if ((recipeById(recipe.id)?.revision || 0) >= recipe.revision) {
      if (location.hash === address) route();
      else location.hash = address;
      return;
    }
    await new Promise((resolve) => setTimeout(resolve, LOOK_MS));
  }
  if (node.isConnected) node.replaceChildren(el("p", { class: "muted", text: `Saved “${name}”. It is listed once the PC sends it.` }));
}

const button = (text, onclick) => el("button", { type: "button", class: "grow", text, onclick });
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// ``recipe``: the one being edited or copied, null for a new one. ``remove(recipe, place)`` asks to delete it.
// ``notice``: a line above the editor ("Updated from the desktop, 14:05" after it was reloaded from a newer copy).
export function editRecipe({ recipe, target, title, descriptors, copy = false, remove, notice = "" }) {
  const editing = Boolean(recipe && !copy);
  const held = recipe?.values || {};
  const fields = fieldsOf(descriptors, held, target);
  const name = el("input", {
    type: "text",
    "aria-label": "Recipe name",
    maxlength: String(MAX_NAME),
    autocomplete: "off",
    placeholder: "Name, such as Slow turn",
    value: recipe ? (copy ? `${recipe.name} copy`.slice(0, MAX_NAME) : recipe.name) : "",
  });
  const error = el("p", { class: "error", role: "alert" });
  const place = el("div", { class: "recipe-ask" });
  const banner = el("div", { class: "recipe-banner", role: "status", hidden: "" });
  let settled = false; // saved: this screen is about to be replaced

  // What the recipe would hold: each field that says something, and anything it held that this form does not draw.
  const read = () => {
    const drawn = new Set(fields.map((field) => field.key));
    const kept = Object.entries(saveable(held)).filter(([key]) => !drawn.has(key));
    const now = fields.map((field) => [field.key, field.read()]).filter(([, value]) => value !== undefined);
    return Object.fromEntries([...kept, ...now]);
  };
  const opened = JSON.stringify(read());
  // Words typed here are kept until saved (core/drafts.js), for the revision they were typed over: a recipe the PC
  // changed since starts from the PC's words.
  const draft = recipe ? `recipe-${copy ? "copy" : "edit"}:${recipe.id}@${recipe.revision}` : `recipe-new:${target}`;
  const boxes = [name, ...fields.flatMap((field) => field.inputs || [])].filter((box) => box.tagName === "TEXTAREA" || box.type === "text");
  const typed = keepText(draft, Object.fromEntries(boxes.map((box) => [box.getAttribute("aria-label"), box])));
  const formChanged = () => tidy(name.value) !== recipe?.name || JSON.stringify(read()) !== opened;
  const dirty = () => formChanged() || place.childNodes.length > 0 || Boolean(extras?.changed());
  const taken = (named, except) =>
    allRecipes().some(
      (other) =>
        other.id !== except &&
        other.target === target &&
        (other.kind === "clip" || other.model_label === recipe?.model_label) &&
        sameName(other.name, named),
    );

  const submit = (into, { id, named, confirmText = "Save", extra = {} }) =>
    askPc(into, {
      control: "recipe_save",
      target: { recipe: id },
      params: { name: named, for: target, values: read(), settings_version: descriptors.settings_version, ...extra },
      confirmText,
      confirming: () => (settled = true),
      refused: (code) => {
        settled = false;
        return editing ? conflict(code) : null;
      },
      done: (result) => (dropDraft(draft), void arrive(body, result)),
    });

  const send = () => {
    const named = tidy(name.value);
    const values = read();
    if (!named || /[\\/]/.test(named)) error.textContent = "Give it a name (no / or \\).";
    else if (taken(named, editing ? recipe.id : undefined)) error.textContent = "A recipe of that name exists. Open it to edit it, or choose another name.";
    else if (!Object.keys(values).length) error.textContent = "Fill at least one field.";
    else if (extras?.changed()) error.textContent = "Save the added text and LoRAs below first, or put them back.";
    else error.textContent = "";
    if (error.textContent) return;
    submit(place, {
      id: editing ? recipe.id : null,
      named,
      extra: { ...(editing ? { revision: recipe.revision } : {}), ...(copy ? { copy_of: recipe.id } : {}) },
    });
  };

  // RC-4 (G9): the PC's copy changed after this was opened, or the recipe is gone. Nothing is lost: theirs can be
  // loaded, mine saved as a copy (or, once it is gone, as a new recipe).
  const saveCopy = () =>
    submit(place, {
      id: null,
      named: copyName(recipe.name, (named) => taken(named)),
      confirmText: "Save as a copy",
      extra: { copy_of: recipe.id },
    });
  const saveNew = () => submit(place, { id: null, named: tidy(name.value) || recipe.name, confirmText: "Save as a new recipe" });
  const goneButtons = () => [button("Save as a new recipe", saveNew), button("Close", () => (location.hash = "#/recipes"))];
  const conflict = (code) => {
    if (code === "settings_stale") {
      return [
        el("p", { text: "This recipe changed on the PC after you opened it." }),
        el("div", { class: "tools" }, [button("Load theirs", () => void loadTheirs(place)), button("Save as a copy", saveCopy)]),
      ];
    }
    if (code === "choice_unavailable") {
      return [el("p", { text: "This recipe is no longer on the PC." }), el("div", { class: "tools" }, goneButtons())];
    }
    return null;
  };
  // The PC's newer copy, asked for until this phone has it (the PC sends its list on a later sync cycle).
  async function loadTheirs(into) {
    into.replaceChildren(el("p", { class: "muted", role: "status", text: "Loading the PC's copy…" }));
    for (let tried = 0; tried < LOADS && body.isConnected; tried += 1) {
      await sync(true);
      const theirs = recipeById(recipe.id);
      if (!theirs) return into.replaceChildren(el("p", { text: "This recipe is no longer on the PC." }), el("div", { class: "tools" }, goneButtons()));
      if (theirs.revision > recipe.revision) return reload(theirs);
      await wait(LOAD_MS);
    }
    if (body.isConnected) into.replaceChildren(el("p", { class: "error", text: "The PC's newer copy has not reached this phone yet. Try again in a moment." }));
  }
  const reload = (theirs) => editRecipe({ recipe: theirs, target, title: theirs.name, descriptors, remove, notice: updatedLine(theirs) });

  // While this is open the PC's list may change (the desktop or another phone saved): a clean editor reloads, one
  // with unsaved edits says what changed and keeps them until told.
  let dismissed = recipe?.revision || 0;
  const watch = (changed) => {
    if (!body.isConnected) return bus.off("catalog:changed", watch);
    if (!editing || settled || !isRecipeList(changed)) return;
    const theirs = recipeById(recipe.id);
    if (!theirs) {
      banner.hidden = false;
      return banner.replaceChildren(el("p", { text: "This recipe is no longer on the PC." }), el("div", { class: "tools" }, goneButtons()));
    }
    if (theirs.revision <= dismissed) return;
    if (!dirty()) return reload(theirs);
    const fieldsChanged = changedFields(recipe, theirs, descriptors);
    banner.hidden = false;
    banner.replaceChildren(
      el("p", { text: `${updatedLine(theirs)}${fieldsChanged.length ? `: ${fieldsChanged.join(", ")}` : ""}.` }),
      el("div", { class: "tools" }, [
        button("Load theirs", () => reload(theirs)),
        button("Keep editing", () => {
          dismissed = theirs.revision;
          banner.hidden = true;
        }),
      ]),
    );
  };

  // Either save draws this screen again, so the one waits for the other's unsaved changes.
  const extras = editing
    ? extrasPart(recipe, {
        blocked: () => (formChanged() ? "Save the recipe's changes above first, or put them back." : ""),
        saving: (now) => (settled = now),
      })
    : null;

  const body = el("div", { class: "recipe-editor" });
  body.append(
    ...[
      notice ? el("p", { class: "recipe-notice", role: "status", text: notice }) : null,
      banner,
      typed.line,
      recipe ? el("p", { class: "muted", text: forLine(recipe) }) : null,
      el("div", { class: "setting" }, [el("span", { class: "setting-name", text: "Name" }), name]),
      ...fields.map((field) => field.node),
      descriptors.hint ? el("p", { class: "muted", text: descriptors.hint }) : null,
      error,
      el("div", { class: "sheet-actions", "data-top": "" }, [
        checkButton(send),
      ]),
      editing
        ? el("div", { class: "tools" }, [
            button("Copy", () => (location.hash = `#/recipes/${encodeURIComponent(recipe.id)}/copy`)),
            button("Delete", () => remove(recipe, place)),
          ])
        : null,
      place,
      extras?.node,
      editing ? helped(el("p", { class: "muted", hook: "recipes.revision", text: `Revision ${recipe.revision}${recipe.updated_at ? `, saved ${recipe.updated_at.slice(0, 10)}` : ""}.` }), "prompts.recipe.revision") : null,
    ].filter(Boolean),
  );
  show(title, true, body);
  for (const field of fields) field.fit?.();
  if (editing) bus.on("catalog:changed", watch);
}


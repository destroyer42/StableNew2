// One recipe as its editor (RECIPES-2): the name and every field of its form, filled from the recipe. "Check on the
// PC" shows the PC's summary, then Save; the whole recipe is sent, so a field left empty is no longer in it. The
// fields are the PC's "recipe_forms" section, and the PC checks every value again.

import { el, show } from "../../core/dom.js";
import { route } from "../../core/router.js";
import { allRecipes, askPc, forLine, recipeById, saveable, sameName } from "./book.js";

const MAX_NAME = 60;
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
      return { key: spec.key, node, ...field };
    });
}

// After a save, the recipe's screen once the PC's list shows what was written (it comes on a later sync cycle).
async function arrive(node, { name, recipe }) {
  const address = `#/recipes/${encodeURIComponent(recipe.id)}`;
  node.replaceChildren(el("p", { class: "muted", role: "status", text: `Saved “${name}”. Waiting for the PC's list…` }));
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

// ``recipe``: the one being edited or copied, null for a new one. ``remove(recipe, place)`` asks to delete it.
export function editRecipe({ recipe, target, title, descriptors, copy = false, remove }) {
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

  // What the recipe would hold: each field that says something, and anything it held that this form does not draw.
  const read = () => {
    const drawn = new Set(fields.map((field) => field.key));
    const kept = Object.entries(saveable(held)).filter(([key]) => !drawn.has(key));
    const now = fields.map((field) => [field.key, field.read()]).filter(([, value]) => value !== undefined);
    return Object.fromEntries([...kept, ...now]);
  };

  const send = () => {
    const named = tidy(name.value);
    const values = read();
    const taken = allRecipes().find(
      (other) =>
        !(editing && other.id === recipe.id) &&
        other.target === target &&
        (other.kind === "clip" || other.model_label === recipe?.model_label) &&
        sameName(other.name, named),
    );
    if (!named || /[\\/]/.test(named)) error.textContent = "Give it a name (no / or \\).";
    else if (taken) error.textContent = "A recipe of that name exists. Open it to edit it, or choose another name.";
    else if (!Object.keys(values).length) error.textContent = "Fill at least one field.";
    else error.textContent = "";
    if (error.textContent) return;
    askPc(place, {
      control: "recipe_save",
      target: { recipe: editing ? recipe.id : null },
      params: {
        name: named,
        for: target,
        values,
        settings_version: descriptors.settings_version,
        ...(editing ? { revision: recipe.revision } : {}),
        ...(copy ? { copy_of: recipe.id } : {}),
      },
      confirmText: "Save",
      done: (result) => void arrive(body, result),
    });
  };

  const button = (text, onclick) => el("button", { type: "button", class: "grow", text, onclick });
  const body = el("div", { class: "recipe-editor" });
  body.append(
    ...[
      recipe ? el("p", { class: "muted", text: forLine(recipe) }) : null,
      el("div", { class: "setting" }, [el("span", { class: "setting-name", text: "Name" }), name]),
      ...fields.map((field) => field.node),
      descriptors.hint ? el("p", { class: "muted", text: descriptors.hint }) : null,
      error,
      el("div", { class: "sheet-actions" }, [
        el("button", { type: "button", class: "primary", text: "Check on the PC", onclick: send }),
      ]),
      editing
        ? el("div", { class: "tools" }, [
            button("Copy", () => (location.hash = `#/recipes/${encodeURIComponent(recipe.id)}/copy`)),
            button("Delete", () => remove(recipe, place)),
          ])
        : null,
      place,
      editing ? el("p", { class: "muted", text: `Revision ${recipe.revision}${recipe.updated_at ? `, saved ${recipe.updated_at.slice(0, 10)}` : ""}.` }) : null,
    ].filter(Boolean),
  );
  show(title, true, body);
  for (const field of fields) field.fit?.();
}

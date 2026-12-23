// One control for each kind of setting descriptor (PHONE-CONTROL 5.2), for core/controls.js. A field is
// {inputs, read(), reset(), set(value)}: read() is undefined while it is left as the PC has it, so nothing is sent.
// The page knows kinds, never keys: a kind it does not know has no field, so a new control needs no phone change.

import { el } from "./dom.js";

const NUMBERS = new Set(["number", "integer"]);
const LONG_TEXT = 400; // a longer one gets room for several lines

export const known = (value) => value !== undefined && value !== null && value !== "";
const plain = (text) => text.replace(/[\u0000-\u001f\u007f]+/g, " ").trim();
const UNSET = "As the picture has it"; // the PC states no value of its own for this field

// A choice is {id, label, warnings}; a plain string is its own id and label.
const choiceOf = (entry) => (typeof entry === "string" ? { id: entry, label: entry } : entry);

const option = (value, text) => el("option", { value, text });

function numberField(spec, chosen, unset) {
  const input = el("input", {
    type: "number",
    inputmode: spec.kind === "integer" ? "numeric" : "decimal",
    step: String(spec.step || (spec.kind === "integer" ? 1 : "any")),
    placeholder: known(spec.default) ? String(spec.default) : unset,
  });
  if (spec.min !== undefined) input.min = String(spec.min);
  if (spec.max !== undefined) input.max = String(spec.max);
  const set = (value) => (input.value = known(value) ? String(value) : "");
  set(known(chosen) ? chosen : spec.default);
  return {
    inputs: [input],
    read: () => {
      const value = input.value.trim() === "" ? NaN : Number(input.value);
      return Number.isFinite(value) && value !== spec.default ? value : undefined;
    },
    reset: () => set(spec.default),
    set,
  };
}

function choiceField(spec, chosen, unset) {
  const choices = (Array.isArray(spec.choices) ? spec.choices : []).map(choiceOf);
  const named = choices.find((choice) => choice.id === spec.default);
  const current = known(spec.default) ? `${named ? named.label : spec.default} (current)` : unset;
  const text = (choice) => (choice.warnings && choice.warnings.length ? `${choice.label} ⚠` : choice.label);
  const input = el("select", {}, [option("", current), ...choices.map((choice) => option(choice.id, text(choice)))]);
  const set = (value) => (input.value = choices.some((choice) => choice.id === value) ? value : "");
  set(chosen);
  return {
    inputs: [input],
    read: () => (input.value && input.value !== spec.default ? choices.find((choice) => String(choice.id) === input.value)?.id : undefined),
    reset: () => set(""),
    set,
  };
}

// Keep (as the PC has it), a new random seed, or a number.
function seedField(spec, chosen) {
  const kept = spec.default_label ? `Keep (${spec.default_label})` : "Keep";
  const fresh = spec.default === "random"; // nothing to keep: a new picture
  const mode = el("select", {}, [option("", fresh ? "Random" : kept), ...(fresh ? [] : [option("random", "Random")]), option("number", "Number")]);
  const number = el("input", { type: "number", inputmode: "numeric", step: "1", min: "0", "aria-label": `${spec.label} number` });
  const set = (value) => {
    mode.value = value === "random" && !fresh ? "random" : typeof value === "number" ? "number" : "";
    number.value = typeof value === "number" ? String(value) : "";
    number.hidden = mode.value !== "number";
  };
  set(chosen);
  mode.addEventListener("change", () => (number.hidden = mode.value !== "number"));
  return {
    inputs: [mode, number],
    read: () => {
      if (mode.value === "random") return "random";
      const value = Number(number.value);
      return mode.value === "number" && number.value.trim() !== "" && Number.isInteger(value) ? value : undefined;
    },
    reset: () => set(""),
    set,
  };
}

function textField(spec, chosen) {
  const length = spec.max_length || LONG_TEXT;
  const input = el(length > LONG_TEXT ? "textarea" : "input", { maxlength: String(length), autocomplete: "off" });
  if (length > LONG_TEXT) input.rows = 4;
  if (known(spec.default)) input.placeholder = String(spec.default); // what the PC has now, shown until you type
  const set = (value) => (input.value = typeof value === "string" ? value : "");
  set(chosen);
  return {
    inputs: [input],
    read: () => plain(input.value) || undefined,
    reset: () => set(""),
    set,
  };
}

// On or off. Without a value from the PC there is a third answer: leave it as the image has it.
function toggleField(spec, chosen, unset) {
  if (typeof spec.default !== "boolean") {
    const input = el("select", {}, [option("", unset), option("on", "On"), option("off", "Off")]);
    const set = (value) => (input.value = typeof value === "boolean" ? (value ? "on" : "off") : "");
    set(chosen);
    return {
      inputs: [input],
      read: () => (input.value ? input.value === "on" : undefined),
      reset: () => set(""),
      set,
    };
  }
  const input = el("input", { type: "checkbox" });
  const set = (value) => (input.checked = typeof value === "boolean" ? value : spec.default);
  set(chosen);
  return {
    inputs: [input],
    read: () => (input.checked === spec.default ? undefined : input.checked),
    reset: () => set(spec.default),
    set,
  };
}

// A tick that must be on to queue; its label is the PC's text. Only the owner ticks it: never what was used last,
// never a recipe, never a suggestion.
function attestField() {
  const input = el("input", { type: "checkbox" });
  return {
    inputs: [input],
    read: () => (input.checked ? true : undefined),
    reset: () => (input.checked = false),
    set: null,
    unticked: () => !input.checked,
  };
}

// A value the model locks: shown, never edited or sent.
function fixedField(spec) {
  const input = el("input", { type: "text", value: known(spec.default) ? String(spec.default) : "", disabled: "" });
  return { inputs: [input], read: () => undefined, reset: () => {}, set: null };
}

const KINDS = {
  choice: choiceField, seed: seedField, text: textField, toggle: toggleField, attest: attestField, fixed: fixedField,
};

export function buildField(spec, chosen, unset = UNSET) {
  if (NUMBERS.has(spec.kind)) return numberField(spec, chosen, unset);
  return Object.hasOwn(KINDS, spec.kind) ? KINDS[spec.kind](spec, chosen, unset) : null; // null: a kind from a newer PC
}

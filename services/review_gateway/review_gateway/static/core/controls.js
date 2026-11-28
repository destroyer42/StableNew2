// The controls drawn from the PC's setting descriptors (PHONE-REWORK-KNOBS: a rework's "Adjust settings"), shared
// by the actions sheet and the offline (queued) sheet. The page knows kinds, never keys: a kind it does not know is
// left out, so a new control needs no phone change. A field left as it is sends nothing, which is the PC's behaviour
// without it. The PC checks every value; nothing here is a rule.

import { el } from "./dom.js";

const STORE = "rg.rework"; // { action: { key: value } }: what the owner last used
const memory = new Map(); // used when storage is unusable
const NUMBERS = new Set(["number", "integer"]);

function stored() {
  try {
    const found = JSON.parse(localStorage.getItem(STORE) || "{}");
    if (found && typeof found === "object") return found;
  } catch {
    // private browsing: only what this page remembers
  }
  return Object.fromEntries(memory);
}

export const remembered = (action) => stored()[action] || {};

export function remember(action, values) {
  const all = stored();
  if (Object.keys(values).length) all[action] = values;
  else delete all[action];
  memory.set(action, values);
  try {
    localStorage.setItem(STORE, JSON.stringify(all));
  } catch {
    // the page's memory has it
  }
}

const plain = (text) => text.replace(/[\u0000-\u001f\u007f]+/g, " ").trim();
const known = (value) => value !== undefined && value !== null && value !== "";

// A choice is {id, label, warnings}; a plain string is its own id and label.
const choiceOf = (entry) => (typeof entry === "string" ? { id: entry, label: entry } : entry);

function option(value, text) {
  return el("option", { value, text });
}

function numberField(spec, chosen) {
  const input = el("input", {
    type: "number",
    inputmode: spec.kind === "integer" ? "numeric" : "decimal",
    step: String(spec.step || (spec.kind === "integer" ? 1 : "any")),
    placeholder: known(spec.default) ? String(spec.default) : "As the image has it",
  });
  if (spec.min !== undefined) input.min = String(spec.min);
  if (spec.max !== undefined) input.max = String(spec.max);
  input.value = known(chosen) ? String(chosen) : known(spec.default) ? String(spec.default) : "";
  return {
    inputs: [input],
    read: () => {
      const value = input.value.trim() === "" ? NaN : Number(input.value);
      return Number.isFinite(value) && value !== spec.default ? value : undefined;
    },
    reset: () => (input.value = known(spec.default) ? String(spec.default) : ""),
  };
}

function choiceField(spec, chosen) {
  const choices = (Array.isArray(spec.choices) ? spec.choices : []).map(choiceOf);
  const named = choices.find((choice) => choice.id === spec.default);
  const current = known(spec.default) ? `${named ? named.label : spec.default} (current)` : "As the image has it";
  const text = (choice) => (choice.warnings && choice.warnings.length ? `${choice.label} ⚠` : choice.label);
  const input = el("select", {}, [option("", current), ...choices.map((choice) => option(choice.id, text(choice)))]);
  input.value = choices.some((choice) => choice.id === chosen) ? chosen : "";
  return {
    inputs: [input],
    read: () => (input.value && input.value !== spec.default ? input.value : undefined),
    reset: () => (input.value = ""),
  };
}

// Keep (as the PC has it), a new random seed, or a number.
function seedField(spec, chosen) {
  const kept = spec.default_label ? `Keep (${spec.default_label})` : "Keep";
  const mode = el("select", {}, [option("", kept), option("random", "Random"), option("number", "Number")]);
  const number = el("input", { type: "number", inputmode: "numeric", step: "1", min: "0", "aria-label": `${spec.label} number` });
  const show = () => (number.hidden = mode.value !== "number");
  mode.value = chosen === "random" ? "random" : typeof chosen === "number" ? "number" : "";
  if (typeof chosen === "number") number.value = String(chosen);
  mode.addEventListener("change", show);
  show();
  return {
    inputs: [mode, number],
    read: () => {
      if (mode.value === "random") return "random";
      const value = Number(number.value);
      return mode.value === "number" && number.value.trim() !== "" && Number.isInteger(value) ? value : undefined;
    },
    reset: () => {
      mode.value = "";
      number.value = "";
      show();
    },
  };
}

function textField(spec, chosen) {
  const input = el("input", { maxlength: String(spec.max_length || 400), autocomplete: "off" });
  input.value = typeof chosen === "string" ? chosen : "";
  return {
    inputs: [input],
    read: () => plain(input.value) || undefined,
    reset: () => (input.value = ""),
  };
}

function build(spec, chosen) {
  if (NUMBERS.has(spec.kind)) return numberField(spec, chosen);
  if (spec.kind === "choice") return choiceField(spec, chosen);
  if (spec.kind === "seed") return seedField(spec, chosen);
  if (spec.kind === "text") return textField(spec, chosen);
  return null; // a kind from a newer PC
}

// This picture's own value (only what the picture recorded), the value the PC will use, and what the field does.
function hintLine(spec, resolved) {
  const found = resolved && resolved[spec.key];
  const picture = found && found.source === "recorded" ? `This picture ${found.value}` : "";
  const was = spec.kind === "seed" ? "Default: keep" : known(spec.default) ? `Default ${spec.default}` : "";
  return [picture, was, spec.help].filter(Boolean).join(". ");
}

// The collapsed section for one action's descriptors, filled with ``values``; ``null`` when there is nothing to draw.
// ``read()`` is what differs from the PC's own: {key: value}. ``changed`` is called after every edit or reset, and
// ``resolved`` is the summary's settings_resolved: what the picture was made with.
export function settingFields(descriptors, values = {}, { changed = () => {}, reset = () => {}, resolved } = {}) {
  const fields = [];
  const rows = [];
  for (const spec of (descriptors && descriptors.settings) || []) {
    const field = build(spec, values[spec.key]);
    if (!field) continue;
    fields.push([spec.key, field]);
    field.inputs[0].setAttribute("aria-label", spec.label);
    rows.push(
      el("div", { class: "setting" }, [
        el("span", { class: "setting-name", text: spec.label }),
        ...field.inputs,
        el("p", { class: "muted", text: hintLine(spec, resolved) }),
      ]),
    );
  }
  if (!fields.length) return null;
  const read = () =>
    Object.fromEntries(fields.map(([key, field]) => [key, field.read()]).filter(([, value]) => value !== undefined));
  const summary = el("summary", {});
  const count = () => {
    const used = Object.keys(read()).length;
    summary.textContent = used ? `Adjust settings (${used} changed)` : "Adjust settings";
  };
  const clear = () => {
    for (const [, field] of fields) field.reset();
    count();
    reset();
    changed();
  };
  const node = el("details", { class: "adjust" }, [
    summary,
    ...rows,
    descriptors.hint ? el("p", { class: "setting-hint", text: descriptors.hint }) : null,
    el("button", { type: "button", class: "link", text: "Reset to defaults", onclick: clear }),
  ]);
  const edited = () => {
    count();
    changed();
  };
  node.addEventListener("input", edited);
  node.addEventListener("change", edited);
  count();
  return { node, read };
}

const NOTES = {
  clamped: "clamped",
  policy_owned: "set by this model",
  not_applied: "not applied",
  from_recipe: "from recipe",
  from_ai: "suggested",
};

// A summary's change {key, label, from, to, note} as one line; added words have no "from".
export function changeLine({ label, from, to, note }) {
  const changed = from ? `${label} ${from} → ${to}` : `${label}: + ${to}`;
  return NOTES[note] ? `${changed} (${NOTES[note]})` : changed;
}

// "Denoise 0.55 · Seed random", for a request that has no summary yet.
export function describeSettings(descriptors, values) {
  const labels = Object.fromEntries(((descriptors && descriptors.settings) || []).map((s) => [s.key, s.label]));
  return Object.entries(values || {})
    .map(([key, value]) => `${labels[key] || key} ${value}`)
    .join(" · ");
}

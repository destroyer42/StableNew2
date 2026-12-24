// The settings form drawn from the PC's setting descriptors (PHONE-REWORK-KNOBS, generalised by PHONE-CONTROL 4 and
// 5.2), shared by every screen that shows settings. core/fields.js has a control per kind. A field left as it is
// sends nothing, which is the PC's behaviour without it. The PC checks every value; nothing here is a rule.

import { bus } from "./bus.js";
import { el } from "./dom.js";
import { buildField, known } from "./fields.js";
import { idForKey, withInfo } from "./helpinfo.js";
import { slots } from "./slots.js";

// HELP-WIKI: ``node`` with the info button of help id ``help`` beside it; ``node`` itself while no page has that id.
export const helped = (node, help) => node && withInfo(node, help);

const CLIP_TARGET = /clip|video|follow|movement|harvest/;

// The same for a setting the PC describes: its key finds the page, among those of the form's own kind.
export const helpedKey = (node, key, target) =>
  helped(node, idForKey(key, CLIP_TARGET.test(target || "") ? ["video", "motion"] : ["image", "faces", "prompts"]));

const STORE = "rg.rework"; // { action: { key: value } }: what the owner last used
const memory = new Map(); // used when storage is unusable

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

// Keys of the ticks drawn so far. A tick is given for one ask: it is never kept, or the next ask would carry it.
const ticks = new Set();

export function remember(action, read) {
  const values = Object.fromEntries(Object.entries(read).filter(([key]) => !ticks.has(key)));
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

// This picture's own value (only what the picture recorded), the value the PC will use, and what the field does.
function hintLine(spec, resolved) {
  const found = resolved && resolved[spec.key];
  const picture = found && found.source === "recorded" ? `This picture ${found.value}` : "";
  const was = spec.kind === "seed" ? `Default: ${spec.default === "random" ? "random" : "keep"}` : known(spec.default) ? `Default ${spec.default}` : "";
  const shown = spec.kind === "toggle" || spec.kind === "attest" || spec.kind === "fixed" ? "" : was;
  return [picture, shown, spec.help].filter(Boolean).join(". ");
}

function row(spec, field, resolved) {
  field.inputs[0].setAttribute("aria-label", spec.label);
  const name = spec.unit ? `${spec.label} (${spec.unit})` : spec.label;
  const hint = hintLine(spec, resolved);
  const tick = field.inputs[0].type === "checkbox"; // a label, so that its words tick it too
  return el(tick ? "label" : "div", { class: "setting", hook: `core.setting.${spec.key}` }, [
    el("span", { class: "setting-name", text: name }),
    ...field.inputs,
    hint ? el("p", { class: "muted", text: hint }) : null,
  ]);
}

const NOTES = {
  clamped: "clamped",
  policy_owned: "set by this model",
  not_applied: "left out",
  from_recipe: "from recipe",
  from_ai: "suggested",
};

// The forms on screen, so that "form:apply" can fill them: {target, values: {key: value}, note?: a NOTES name,
// recipe?: {id, revision} of the recipe the values are from, which the form then names (PHONE-CONTROL 6),
// suggestion?: the AI suggestion's id, sent with the request as its provenance (PHONE-CONTROL 5.6)}.
const forms = new WeakMap(); // a form's node -> how to fill it
bus.on("form:apply", (wanted) => {
  for (const node of document.querySelectorAll(".adjust")) forms.get(node)?.(wanted);
});

// The collapsed section for one target's descriptors, filled with ``values``; ``null`` when there is nothing to draw.
// ``read()`` is what differs from the PC's own: {key: value}. ``unticked()`` names the ticks still needed to queue,
// ``version`` is the set's settings_version, ``assist()`` the {suggestion_id} that filled it last, or null. ``changed`` is called after every edit, reset or apply, ``resolved`` is
// the summary's settings_resolved (what the picture was made with), and ``context`` ({item, action}) is handed to the
// "form.tools" buttons with {target, descriptors, read}. ``recipe()`` is the recipe last applied, until a reset. ``unset`` words a field
// left alone where the PC states no value of its own (the batch sheet: "As each picture has it").
export function settingFields(descriptors, values = {}, { changed = () => {}, reset = () => {}, resolved, context = {}, unset } = {}) {
  const fields = [];
  const rows = { basic: [], advanced: [] };
  for (const spec of (descriptors && descriptors.settings) || []) {
    const field = buildField(spec, values[spec.key], unset);
    if (!field) continue;
    if (field.unticked) ticks.add(spec.key);
    const node = row(spec, field, resolved);
    fields.push({ spec, field, node });
    const shown = helpedKey(node, spec.key, descriptors.target || descriptors.action);
    rows[spec.group === "advanced" ? "advanced" : "basic"].push(shown);
  }
  if (!fields.length) return null;
  let suggestion = "";
  const read = () =>
    Object.fromEntries(
      fields.map(({ spec, field }) => [spec.key, field.read()]).filter(([, value]) => value !== undefined),
    );
  const unticked = () => fields.filter(({ field }) => field.unticked?.()).map(({ spec }) => spec.label);
  const summary = el("summary", { hook: "core.adjust" });
  const count = () => {
    const used = Object.keys(read()).length;
    summary.textContent = used ? `Adjust options (${used} changed)` : "Adjust options";
  };
  const edited = () => {
    count();
    changed();
  };
  const unmark = (node) => node.querySelector(".setting-from")?.remove();
  let recipe = null;
  const clear = () => {
    recipe = null;
    for (const { field, node } of fields) {
      field.reset();
      unmark(node);
    }
    suggestion = "";
    count();
    reset();
    changed();
  };
  const apply = ({ target, values: wanted = {}, note, recipe: named, suggestion: from }) => {
    if (target && target !== (descriptors.target || descriptors.action)) return;
    if (named) recipe = { id: named.id, revision: named.revision };
    suggestion = typeof from === "string" ? from : "";
    for (const { spec, field, node } of fields) {
      if (!field.set || !Object.hasOwn(wanted, spec.key)) continue;
      field.set(wanted[spec.key]);
      unmark(node);
      if (NOTES[note]) node.append(el("p", { class: "muted setting-from", text: NOTES[note] }));
    }
    edited();
  };
  const target = descriptors.target || descriptors.action || context.action;
  const tools = slots.render("form.tools", { ...context, target, descriptors, read });
  const node = el("details", { class: "adjust" }, [
    summary,
    ...rows.basic,
    rows.advanced.length
      ? el("details", { class: "more-settings" }, [el("summary", { text: "More" }), ...rows.advanced])
      : null,
    descriptors.hint ? el("p", { class: "setting-hint", text: descriptors.hint }) : null,
    tools.length ? el("div", { class: "form-tools" }, tools) : null,
    el("button", { type: "button", class: "link", text: "Reset to defaults", onclick: clear }),
  ]);
  node.open = unticked().length > 0; // a tick that is required must be seen
  node.addEventListener("input", edited);
  node.addEventListener("change", edited);
  forms.set(node, apply);
  count();
  const assist = () => (suggestion ? { suggestion_id: suggestion } : null);
  return { node, read, unticked, assist, version: descriptors.settings_version, recipe: () => recipe };
}

// A summary's change {key, label, from, to, note} as one line; added words have no "from".
export function changeLine({ label, from, to, note }) {
  const changed = from === to ? `${label}: ${to}` : from ? `${label} ${from} → ${to}` : `${label}: + ${to}`;
  return NOTES[note] ? `${changed} (${NOTES[note]})` : changed;
}

// "Denoise 0.55 · Seed random", for a request that has no summary yet.
export function describeSettings(descriptors, values) {
  const labels = Object.fromEntries(((descriptors && descriptors.settings) || []).map((s) => [s.key, s.label]));
  const shown = (value) => (value === true ? "on" : value === false ? "off" : value);
  return Object.entries(values || {})
    .map(([key, value]) => `${labels[key] || key} ${shown(value)}`)
    .join(" · ");
}

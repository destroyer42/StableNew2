// What was typed into a form and not sent yet. A tap beside the sheet, Back, another screen or a reload of the page
// closes the form; opening it again for the same thing brings the words back, with a line that says so and a way to
// start over. The words are kept on this phone for this pairing, for 7 days, the newest few; a phone with full or
// blocked storage keeps the form working and only forgets. A form that needs more than its words (chips, lists) also
// holds itself in memory until the page is reloaded.

import { bus } from "./bus.js";
import { el } from "./dom.js";
import { t } from "./labels.js";
import { forgetSettings, readSetting, writeSetting } from "./settings.js";
import { key } from "./store.js";

const MAX = 20;
const KEEP_MS = 7 * 24 * 60 * 60 * 1000;
const STORE = "rg.section.drafts"; // wiped with the PC's sections when the pairing ends (core/api.js)
const held = new Map(); // id -> what the form gave, oldest first

export const draftId = (item, action) => `${action}:${key(item)}`;

// The same for a form about many pictures: one short name for the selection, whatever its order.
export function batchId(action, items) {
  let hash = 5381;
  for (const one of items.map(key).sort().join(",")) hash = ((hash * 33) ^ one.charCodeAt(0)) >>> 0;
  return `${action}:batch-${items.length}-${hash.toString(36)}`;
}

function stored() {
  const found = readSetting(STORE, []);
  return Array.isArray(found) ? found.filter((one) => one?.text && Date.now() - one.at < KEEP_MS) : [];
}

// ``id`` and its parts ("<id>#<part>") are forgotten on this phone.
const others = (id) => stored().filter((one) => one.id !== id && !one.id.startsWith(`${id}#`));

export const heldDraft = (id) => held.get(id);
export const savedText = (id) => stored().find((one) => one.id === id)?.text;

export function dropDraft(id) {
  held.delete(id);
  const left = others(id);
  if (left.length !== stored().length) writeSetting(STORE, left);
}

// ``text``: {name: words}, or null to forget them.
export function saveText(id, text) {
  const rest = stored().filter((one) => one.id !== id);
  if (text) writeSetting(STORE, [...rest, { id, at: Date.now(), text }].slice(-MAX));
  else if (rest.length !== stored().length) writeSetting(STORE, rest);
}

// The PC says the item is gone: everything typed about it goes.
export function dropItemDrafts(item) {
  const mark = `:${key(item)}`;
  for (const id of held.keys()) if (id.endsWith(mark)) held.delete(id);
  const left = stored().filter((one) => !one.id.split("#")[0].endsWith(mark));
  if (left.length !== stored().length) writeSetting(STORE, left);
}

export function keepDraft(id, value) {
  held.delete(id); // the newest goes last
  held.set(id, value);
  if (held.size > MAX) held.delete(held.keys().next().value);
}

// The line a reopened form shows above its fields. ``reset`` drops the draft and draws the form new.
export function draftLine(reset) {
  return el("p", { class: "setting-from draft-back", role: "status", hook: "core.draft-back" }, [
    el("span", { text: t("core.draft_back") }),
    el("button", { type: "button", hook: "core.draft-reset", text: t("core.draft_reset"), onclick: reset }),
  ]);
}

// Keeps what is typed into ``inputs`` ({name: input or textarea}) under ``id``, and puts back what was kept: each box
// gets an "input" event, so whatever listens to it hears the words. ``base``: what each box holds when nothing is kept
// (as they are now). ``line`` is the "kept" line for the form, or null when nothing came back; "Start over" puts the
// base words back. ``save()`` is for words set without typing.
export function keepText(id, inputs, { base } = {}) {
  const names = Object.keys(inputs);
  const first = base || Object.fromEntries(names.map((name) => [name, inputs[name].value]));
  const save = () => {
    const now = Object.fromEntries(names.map((name) => [name, inputs[name].value]));
    saveText(id, names.some((name) => now[name] !== first[name]) ? now : null);
  };
  const put = (words) => {
    for (const name of names) {
      if (typeof words[name] !== "string" || inputs[name].value === words[name]) continue;
      inputs[name].value = words[name];
      inputs[name].dispatchEvent(new Event("input"));
    }
  };
  const kept = savedText(id);
  for (const name of names) inputs[name].addEventListener("input", save);
  const result = { line: null, save };
  if (kept && names.some((name) => typeof kept[name] === "string" && kept[name] !== first[name])) {
    put(kept);
    result.line = draftLine(() => {
      put(first);
      dropDraft(id);
      result.line.remove();
      result.line = null;
    });
  }
  return result;
}

bus.on("session:lost", () => {
  held.clear();
  forgetSettings(STORE);
});
// The PC took the request (also when the sheet had been closed meanwhile): what was typed for it is used up.
bus.on("flow:admitted", ({ items = [], action }) => {
  items.forEach((item) => dropDraft(draftId(item, action)));
  if (items.length > 1) dropDraft(batchId(action, items));
});

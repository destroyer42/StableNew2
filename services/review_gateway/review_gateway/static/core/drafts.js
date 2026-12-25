// What was typed into a form about one picture or clip and not sent yet. A tap beside the sheet, Back or another
// screen closes the form; opening it again for the same item brings the words back, with a line that says so and a
// way to start over. Kept in memory only: a reloaded page starts clean. The newest few are kept.

import { bus } from "./bus.js";
import { el } from "./dom.js";
import { t } from "./labels.js";
import { key } from "./store.js";

const MAX = 20;
const held = new Map(); // id -> what the form gave, oldest first

export const draftId = (item, action) => `${action}:${key(item)}`;
export const heldDraft = (id) => held.get(id);
export const dropDraft = (id) => held.delete(id);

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

bus.on("session:lost", () => held.clear());
// The PC took the request (also when the sheet had been closed meanwhile): what was typed for it is used up.
bus.on("flow:admitted", ({ items = [], action }) => items.forEach((item) => dropDraft(draftId(item, action))));

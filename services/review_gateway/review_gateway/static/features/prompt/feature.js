// PHONE-CONTROL P2: "Edit prompt" under a picture, or on the triage's Rework sheet (owner, 2026-11-29).

import { el } from "../../core/dom.js";
import { canQueue } from "../../core/session.js";
import { openEditor } from "./prompt.js";
import { ACTION } from "./store.js";

const button = (item, place) =>
  item.kind === "image" && canQueue() && (!place || place === "rework")
    ? el("div", { class: "prompt-open" }, [
        el("button", { type: "button", text: "Edit prompt", onclick: () => openEditor(item) }),
      ])
    : null;

// Any screen may ask for the editor of a picture ("item:suggest"). It is taken before the "queued" feature: the editor
// has its own way to keep an edit while the PC is away.
function takeAction({ why, item, action }) {
  if (why !== "ask" || action !== ACTION || item.kind !== "image") return false;
  openEditor(item);
  return true;
}

export default {
  id: "prompt",
  order: 45,
  serves: ["item.tools@rework", "item.tools@whole"],
  shows: ["form.tools@item"],
  start({ slots }) {
    slots.contribute("item.tools", ({ item, place }) => button(item, place));
    slots.contribute("action.open", takeAction);
  },
};

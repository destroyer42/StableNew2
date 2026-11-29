// PHONE-CONTROL P2: "Edit prompt" under a picture, or on the triage's Rework sheet (owner, 2026-11-29).

import { el } from "../../core/dom.js";
import { canQueue } from "../../core/session.js";
import { openEditor } from "./prompt.js";

const button = (item, place) =>
  item.kind === "image" && canQueue() && (!place || place === "rework")
    ? el("div", { class: "prompt-open" }, [
        el("button", { type: "button", text: "Edit prompt", onclick: () => openEditor(item) }),
      ])
    : null;

export default {
  id: "prompt",
  order: 45,
  start({ slots }) {
    slots.contribute("item.tools", ({ item, place }) => button(item, place));
  },
};

// PHONE-CONTROL P2: "Edit prompt" under a picture.

import { el } from "../../core/dom.js";
import { canQueue } from "../../core/session.js";
import { openEditor } from "./prompt.js";

const button = (item) =>
  item.kind === "image" && canQueue()
    ? el("div", { class: "prompt-open" }, [
        el("button", { type: "button", text: "Edit prompt", onclick: () => openEditor(item) }),
      ])
    : null;

export default {
  id: "prompt",
  order: 45,
  start({ slots }) {
    slots.contribute("item.tools", ({ item }) => button(item));
  },
};

// PHONE-UX-03: the kit's empty state: what is not here, why, and the one thing to do about it.

import { el } from "../dom.js";
import { icon } from "./icons.js";

export function emptyState({ title, text, iconName = "info", action, hook }) {
  return el("div", { class: "kit-empty", hook }, [
    icon(iconName),
    el("h3", { text: title }),
    text ? el("p", { class: "muted", text }) : null,
    action || null,
  ]);
}

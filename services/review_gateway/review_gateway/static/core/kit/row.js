// PHONE-UX-03: the kit's row: a title, a second line and an icon. A row with ``onClick`` is one button and shows that
// it opens something.

import { el } from "../dom.js";
import { icon } from "./icons.js";

export function row({ title, detail, iconName, onClick, hook }) {
  const parts = [
    iconName ? icon(iconName) : null,
    el("span", { class: "kit-row-words" }, [
      el("span", { text: title }),
      detail ? el("span", { class: "muted", text: detail }) : null,
    ]),
    onClick ? icon("open") : null,
  ];
  if (!onClick) return el("div", { class: "kit-row", hook }, parts);
  return el("button", { type: "button", class: "kit-row", onclick: onClick, hook }, parts);
}

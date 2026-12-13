// PHONE-UX-03: the kit's button. ``kind`` is plain, primary, quiet, or one of the decisions (keep, delete, favorite).

import { el } from "../dom.js";
import { icon } from "./icons.js";

// ``label`` names a button that shows only its icon.
export function button({ text, label, kind = "plain", iconName, large, disabled, onClick, hook }) {
  const node = el("button", { type: "button", class: `kit-button kit-${kind}`, hook }, [
    iconName ? icon(iconName) : null,
    text ? el("span", { text }) : null,
  ]);
  if (large) node.classList.add("kit-large");
  if (label) node.setAttribute("aria-label", label);
  if (onClick) node.addEventListener("click", onClick);
  node.disabled = Boolean(disabled);
  return node;
}

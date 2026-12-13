// PHONE-UX-03: the kit's tile: a square picture with a line under it. ``selected`` (true or false) makes it a choice.

import { el } from "../dom.js";
import { icon } from "./icons.js";

// ``picture`` is the node to show; without one the square stays empty.
export function tile({ text, picture, badge, selected, onClick, hook }) {
  const node = el("button", { type: "button", class: "kit-tile", hook }, [
    el("span", { class: "kit-tile-picture" }, [picture || null]),
    badge ? el("span", { class: "kit-tile-badge", text: badge }) : null,
    el("span", { class: "kit-tile-words", text }),
  ]);
  if (selected !== undefined) node.setAttribute("aria-pressed", String(selected));
  if (selected) node.append(el("span", { class: "kit-tile-tick" }, [icon("done")]));
  if (onClick) node.addEventListener("click", onClick);
  return node;
}

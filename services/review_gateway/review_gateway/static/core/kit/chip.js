// PHONE-UX-03: the kit's chip. With ``pressed`` it is a choice that turns on and off: a tick shows it and
// aria-pressed says it. With ``opens`` it leads to a picker.

import { el } from "../dom.js";
import { icon } from "./icons.js";

export function chip({ text, pressed, opens, disabled, onToggle, onClick, hook }) {
  const node = el("button", { type: "button", class: "kit-chip", hook }, [el("span", { text }), opens ? icon("open") : null]);
  node.disabled = Boolean(disabled);
  if (onClick) node.addEventListener("click", onClick);
  if (pressed === undefined) return node;
  const set = (on) => {
    node.setAttribute("aria-pressed", String(on));
    node.querySelector("[data-icon='done']")?.remove();
    if (on) node.prepend(icon("done"));
  };
  set(pressed);
  node.addEventListener("click", () => {
    const on = node.getAttribute("aria-pressed") !== "true";
    set(on);
    onToggle?.(on);
  });
  return node;
}

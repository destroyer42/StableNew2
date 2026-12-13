// PHONE-UX-03: the kit's segmented control: a few views of one thing, one of them pressed.

import { el } from "../dom.js";

// ``options``: {id, text}
export function segmented({ label, options, chosen, onPick, hook }) {
  const buttons = options.map(({ id, text }) =>
    el("button", { type: "button", text, "data-segment": id, "aria-pressed": String(id === chosen), hook: "kit.segment" }),
  );
  for (const one of buttons) {
    one.addEventListener("click", () => {
      for (const other of buttons) other.setAttribute("aria-pressed", String(other === one));
      onPick?.(one.dataset.segment);
    });
  }
  return el("div", { class: "kit-segmented", role: "group", "aria-label": label, hook }, buttons);
}

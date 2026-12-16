// PHONE-UX-08: the seconds a held decision has left, on the Undo button; only the decide screen shows them (triage.css).

import { el } from "./dom.js";

let counting = 0;

export function countBox() {
  return el("span", { class: "undo-left", "aria-hidden": "true", hook: "core.undo-left" });
}

// ``until`` says when the hold ends and is asked each time, as a chip moves it; without it the count stops.
export function countDown(box, until) {
  clearInterval(counting);
  if (!until) return;
  const count = () => (box.textContent = ` ${Math.max(1, Math.ceil((until() - Date.now()) / 1000))}`);
  count();
  counting = setInterval(count, 250);
}

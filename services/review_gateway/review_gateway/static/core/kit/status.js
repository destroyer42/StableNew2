// PHONE-UX-03: the kit's status chip: a state said in a word, with its icon; colour only repeats it.

import { el } from "../dom.js";
import { LABELS } from "../labels.js";
import { icon } from "./icons.js";

export const STATES = { waiting: "queue", running: "retry", done: "done", failed: "warning" };

export function statusChip(state, text = LABELS.kit.state[state]) {
  return el("span", { class: `kit-status kit-status-${state}`, "data-state": state, hook: "kit.status" }, [
    icon(STATES[state]),
    el("span", { text }),
  ]);
}

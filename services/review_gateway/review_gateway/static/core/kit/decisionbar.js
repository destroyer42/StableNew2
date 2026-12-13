// PHONE-UX-03: the kit's decision bar: the decisions side by side, each as tall as a thumb needs, one tap decides.

import { el } from "../dom.js";
import { button } from "./button.js";

// ``choices``: {id: keep | delete | favorite, text, disabled?, onClick}
export function decisionBar({ label, choices, hook }) {
  return el(
    "div",
    { class: "kit-decisions", role: "group", "aria-label": label, hook },
    choices.map(({ id, text, disabled, onClick }) =>
      button({ text, kind: id, iconName: id, disabled, onClick, hook: `kit.decide-${id}` }),
    ),
  );
}

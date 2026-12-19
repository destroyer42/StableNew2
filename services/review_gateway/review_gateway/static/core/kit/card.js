// PHONE-UX-03: the kit's card: things that belong together, with a heading when it has one.

import { el } from "../dom.js";

export function card({ title, hook }, ...children) {
  return el("section", { class: "kit-card", hook }, [title ? el("h3", { text: title }) : null, ...children]);
}

// PHONE-UX-18A: a card that opens a screen. It declares a title, one line saying what it does, and, when it cannot run
// now, the reason: such a card is greyed, is not a button and says why instead of its summary.
export function actionCard({ title, summary, reason, count, hook, open }) {
  const head = el("span", { class: "create-head" }, [
    el("span", { class: "create-title", text: title }),
    count ? el("span", { class: "muted", text: String(count) }) : null,
  ]);
  const line = el("span", { class: "muted create-line", text: reason || summary });
  if (reason) {
    return el("div", { class: "wide create-card off", role: "group", "aria-disabled": "true", hook }, [head, line]);
  }
  return el("button", { type: "button", class: "wide create-card", hook, onclick: open }, [head, line]);
}

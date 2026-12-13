// PHONE-UX-03: the kit's card: things that belong together, with a heading when it has one.

import { el } from "../dom.js";

export function card({ title, hook }, ...children) {
  return el("section", { class: "kit-card", hook }, [title ? el("h3", { text: title }) : null, ...children]);
}

// The small labelled parts the clip sheets, Follow a movement and the finishing choices (finishing.js) share.

import { el } from "./dom.js";

export const field = (label, ...parts) =>
  el("div", { class: "setting" }, [el("span", { class: "setting-name", text: label }), ...parts]);

export const selectBox = (label, options) =>
  el("select", { "aria-label": label }, options.map(([value, text]) => el("option", { value, text })));

export function tickBox(text) {
  const input = el("input", { type: "checkbox", "aria-label": text });
  const node = el("label", { class: "setting clip-tick" }, [input, el("span", { text })]);
  return { node, input };
}

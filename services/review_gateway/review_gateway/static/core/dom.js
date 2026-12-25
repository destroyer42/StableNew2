// The header, the view, the toast and the sheet. Text only: nothing here takes markup.

import { t } from "./labels.js";
import { watchScreen, watchSheet } from "./toprow.js";

export const view = document.getElementById("view");
const title = document.getElementById("title");
export const back = document.getElementById("back");
watchScreen(view);

export function el(tag, options = {}, children = []) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(options)) {
    if (name === "text") node.textContent = value;
    else if (name === "class") node.className = value;
    else if (name === "hook") value && (node.dataset.hook = value); // data-hook: how the tests find it
    else if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else node.setAttribute(name, value);
  }
  node.append(...children.filter(Boolean));
  return node;
}

let toastTimer = 0;
export function toast(message) {
  const node = document.getElementById("toast");
  node.textContent = message;
  node.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (node.hidden = true), 2500);
}

export function show(heading, canGoBack, ...nodes) {
  title.textContent = heading;
  document.title = heading ? t("core.page_title", { screen: heading }) : t("core.app_title");
  back.hidden = !canGoBack;
  view.replaceChildren(...nodes.filter(Boolean)); // as in el(): a part that is not there is null, never text
}

// A notice under the header with one button. It stays until the page is loaded again.
export function banner(text, label, onclick) {
  const node = document.getElementById("update");
  node.replaceChildren(el("span", { text }), el("button", { type: "button", class: "primary", text: label, onclick, hook: "core.banner-action" }));
  node.hidden = false;
  document.body.classList.add("updating");
}

export function closeSheet() {
  const sheet = document.getElementById("sheet");
  if (!sheet) return;
  sheet.remove();
  sheet.dispatchEvent(new Event("sheetclosed")); // the kit's sheet puts the focus and Back right (kit/sheet.js)
}

export function sheet(...nodes) {
  closeSheet();
  const node = el("div", { id: "sheet", class: "sheet", role: "dialog", "aria-modal": "true", hook: "core.sheet" }, [
    el("div", { class: "sheet-body" }, nodes),
  ]);
  node.addEventListener("click", (event) => {
    if (event.target === node) closeSheet(); // a tap outside the sheet closes it
  });
  document.body.append(node);
  watchSheet(node.firstElementChild);
  return node;
}

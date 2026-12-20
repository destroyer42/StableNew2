// PHONE-UX-03: the kit's snackbar with Undo, one at a time, counting down the seconds Undo is still there. The #snackbar
// region in index.html is always on the page, so what is put in it is announced, politely.

import { el } from "../dom.js";
import { t } from "../labels.js";
import { button } from "./button.js";

const SECONDS = 6;
let timer = 0;
let ending = null;

export function dismissSnackbar() {
  const ended = ending;
  ending = null;
  clearInterval(timer);
  document.getElementById("snackbar").replaceChildren();
  ended?.();
}

// onEnd: Undo was not used, and no longer can be: the time is over, or another snackbar took its place.
export function snackbar({ text, onUndo, onEnd = null, seconds = SECONDS }) {
  dismissSnackbar();
  ending = onEnd;
  let left = seconds;
  // The number is for the eye: announcing it every second would bury the words.
  const count = el("span", { class: "kit-count", "aria-hidden": "true", text: String(left), hook: "kit.snackbar-count" });
  const undo = button({
    text: t("kit.undo"),
    iconName: "undo",
    hook: "kit.snackbar-undo",
    onClick: () => {
      ending = null;
      dismissSnackbar();
      onUndo();
    },
  });
  undo.append(count);
  document
    .getElementById("snackbar")
    .append(el("div", { class: "kit-snackbar", hook: "kit.snackbar" }, [el("span", { text }), undo]));
  timer = setInterval(() => {
    left -= 1;
    if (left <= 0) return dismissSnackbar();
    count.textContent = String(left);
  }, 1000);
}

// PHONE-UX-03: the kit's bottom sheet: as tall as its words ("fit"), half the screen or all of it. Its heading names
// it. It takes focus when it opens and gives it back when it closes; Back, Escape and a tap outside close it. A sheet
// opened over a sheet replaces it: still one history entry for Back and one place to return the focus to.
// ``closeSheet()`` in dom.js closes it, as it closes any sheet.

import { closeSheet, el, sheet } from "../dom.js";

const REACHABLE = "button:not(:disabled), input:not(:disabled), select, textarea, summary, a[href]";
let opener = null; // where the focus goes back to
let leaving = false; // our own history.back() is on its way
let listening = false;

const current = () => document.querySelector("#sheet.kit-sheet");
const marked = () => Boolean(history.state?.rgSheet);
const mark = () => history.pushState({ rgSheet: true }, "");

// Takes back the entry a sheet added, if it is the one we are on.
function unmark() {
  if (leaving || !marked()) return;
  leaving = true;
  history.back();
}

function popped() {
  const ours = leaving;
  leaving = false;
  if (!current()) return unmark(); // an entry left behind by a sheet that went to another screen: step over it
  if (marked()) return;
  if (ours) mark(); // a sheet opened while we were going back
  else closeSheet(); // the phone's Back
}

// Tab stays among the sheet's own controls.
function hold(node, event) {
  const found = [...node.querySelectorAll(REACHABLE)].filter((control) => control.tabIndex >= 0);
  if (!found.length) return event.preventDefault();
  const [from, to] = event.shiftKey ? [found[0], found.at(-1)] : [found.at(-1), found[0]];
  if (document.activeElement !== from && found.includes(document.activeElement)) return;
  event.preventDefault();
  to.focus();
}

// Heard before any screen's own keys, so Escape closes the sheet and nothing under it.
function keys(event) {
  const node = current();
  if (!node) return;
  if (event.key === "Tab") return hold(node, event);
  if (event.key !== "Escape") return;
  event.preventDefault();
  event.stopPropagation();
  closeSheet();
}

// After whatever closed it has finished: another sheet may have taken its place.
function closed() {
  queueMicrotask(() => {
    if (current()) return;
    unmark();
    if (!document.getElementById("sheet") && opener?.isConnected) opener.focus({ preventScroll: true });
    opener = null;
  });
}

function listen() {
  if (listening) return;
  listening = true;
  window.addEventListener("popstate", popped);
  document.addEventListener("keydown", keys, true);
}

// Closes the sheet and calls ``then`` once its history entry is gone, so that the screen may rewrite its own entry
// (``history.replaceState``) without leaving one behind for Back.
export function closeSheetThen(then) {
  const held = marked();
  closeSheet();
  if (held) window.addEventListener("popstate", () => then(), { once: true });
  else then();
}

export function openSheet({ title, size = "fit" }, ...nodes) {
  listen();
  const replacing = Boolean(current());
  if (!opener) opener = document.activeElement;
  const node = sheet(el("h2", { id: "sheet-title", text: title }), ...nodes);
  node.classList.add("kit-sheet", `kit-sheet-${size}`);
  if (!replacing) node.classList.add("kit-sheet-rise");
  node.setAttribute("aria-labelledby", "sheet-title");
  node.addEventListener("sheetclosed", closed);
  const body = node.firstElementChild;
  body.tabIndex = -1;
  if (!marked() && !leaving) mark();
  body.focus({ preventScroll: true });
  return node;
}

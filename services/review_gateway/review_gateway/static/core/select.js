// PHONE-BATCH PB-1 (design 3.1): select many, the same way on every screen that has a list of pictures. One selection
// at a time. A long press starts it, a tap adds or takes away, the close button, Escape and the header's back button end it, and so
// does taking the last one away. It ends with its screen (route:start). A screen supplies the scope it selects in and
// draws itself again when asked; "Do ▾" is whatever the features contribute to the select.actions slot, so with no
// contribution there is no button.

import { bus } from "./bus.js";
import { closeSheet, el, toast } from "./dom.js";
import { icon } from "./kit/icons.js";
import { openSheet } from "./kit/sheet.js";
import { buzz } from "./haptic.js";
import { t } from "./labels.js";
import { canQueue } from "./session.js";
import { slots } from "./slots.js";

const LONG_PRESS_MS = 500;
const MOVE_PX = 10; // a finger that moves this far is scrolling, not pressing
export const MAX_ACTION = 50; // OD-B1: one action takes this many at a time; Keep and Delete have their own bound

let current = null; // { scope, keys: Set, redraw }
let pressed = false; // the gesture was a long press, so its tap (if any) is not also a choice
let listening = false;

export const selecting = (scope) => current?.scope === scope;
export const isChosen = (key) => Boolean(current?.keys.has(key));
export const chosenCount = () => current?.keys.size || 0;
// BATCH-CONTINUE: every one of ``items`` is a clip, so the actions only a picture takes are left out of Do ▾ (not greyed).
export const allClips = (items) => items.length > 0 && items.every((item) => item.kind === "video");

// The selection is drawn again where it stands; an item that was in focus keeps it.
function draw() {
  const at = document.activeElement?.getAttribute?.("data-anchor");
  current.redraw();
  if (at) document.querySelector(`#view [data-anchor="${CSS.escape(at)}"]`)?.focus({ preventScroll: true });
}

// A screen draws the bar, so a selection whose screen has gone has nothing to leave.
const shown = () => Boolean(document.querySelector("#view .select-tools"));

// Starts selecting in ``scope`` (or goes on in it), with ``key`` chosen.
export function begin(scope, key, redraw) {
  if (current?.scope !== scope) current = { scope, keys: new Set(), redraw };
  current.redraw = redraw;
  if (key !== undefined) current.keys.add(key);
  if (!listening) {
    listening = true;
    document.addEventListener("keydown", escape);
  }
  draw();
}

// Ends it and draws the screen without it. False when there was nothing on screen to leave.
export function leave() {
  if (!current) return false;
  const { redraw } = current;
  current = null;
  if (!shown()) return false;
  redraw();
  return true;
}

// Ends it without drawing: a decision, a move or a new screen has drawn the screen itself.
export const stop = () => {
  current = null;
};

export function toggle(key) {
  if (!current) return;
  if (!current.keys.delete(key)) current.keys.add(key);
  if (current.keys.size) draw();
  else leave(); // nothing is selected: that is not selecting
}

// Select all / Select undecided / Select waiting. Nothing to choose leaves what is chosen as it is.
export function choose(keys) {
  if (!current) return;
  if (!keys.length) return toast(t("core.nothing_to_select"));
  current.keys = new Set(keys);
  draw();
}

// A filter changed what the screen shows: what is no longer shown is no longer chosen, so nothing hidden is acted on.
// ``shown`` is the keys on screen now; the screen is drawn again, and the selection ends if none of it is left.
export function narrow(shown) {
  if (!current) return;
  const keep = new Set(shown);
  current.keys = new Set([...current.keys].filter((one) => keep.has(one)));
  if (current.keys.size) draw();
  else leave();
}

function escape(event) {
  if (event.key !== "Escape" || !current) return;
  if (document.getElementById("sheet")) closeSheet(); // a sheet closes first; the selection stays
  else leave();
}

// The header's back button: ends selecting first and stays on the screen; true when it did.
export const goBack = () => leave();

// A node's taps and its long press. ``open`` is the tap when nothing is being selected; ``skip(target)`` is true for a
// press that begins on a control of its own inside the node.
export function pressable(node, { scope, key, open, redraw, skip }) {
  let timer = 0;
  let start = null;
  const cancel = () => clearTimeout(timer);
  node.addEventListener("pointerdown", (event) => {
    if (skip?.(event.target)) return;
    start = { x: event.clientX, y: event.clientY };
    pressed = false;
    cancel();
    timer = setTimeout(() => {
      pressed = true;
      buzz();
      begin(scope, key, redraw);
    }, LONG_PRESS_MS);
  });
  node.addEventListener("pointermove", (event) => {
    if (start && Math.hypot(event.clientX - start.x, event.clientY - start.y) > MOVE_PX) cancel();
  });
  for (const name of ["pointerup", "pointercancel", "pointerleave"]) node.addEventListener(name, cancel);
  // A long press opens no image menu. The same event is what a right click and the menu key give: they select too.
  node.addEventListener("contextmenu", (event) => {
    event.preventDefault();
    if (!selecting(scope)) begin(scope, key, redraw);
  });
  node.addEventListener("click", () => {
    if (pressed) return (pressed = false);
    if (!selecting(scope)) return open();
    toggle(key);
  });
  if (node.tagName !== "BUTTON") {
    node.addEventListener("keydown", (event) => {
      if (event.target === node && (event.key === "Enter" || event.key === " ")) {
        event.preventDefault();
        node.click();
      }
    });
  }
}

// The header over a list in select mode: the count (or ``note``), the screen's own choosers as [text, () => keys], and close.
export function selectTools(choosers, note = "") {
  return el("div", { class: "tools select-tools" }, [
    el("span", { class: "grow", role: "status", text: note || t("core.selected", { n: chosenCount() }), hook: "core.selected-count" }),
    ...choosers.map(([text, keys, hook]) => el("button", { type: "button", text, hook, onclick: () => choose(keys()) })),
    el("button", { type: "button", "aria-label": t("core.stop_selecting"), onclick: () => leave(), hook: "core.stop-selecting" }, [icon("close")]),
  ]);
}

// --- Do ▾ ------------------------------------------------------------------------------------------------------------
// A contribution to select.actions is given {items, total, place} (``items``: the selection in screen order, a stage
// group as its final, the first MAX_ACTION of them) and returns entries {label, applies?, note?, run({items, done})}.
// ``applies`` is how many of the items it can do (0 turns the entry off), ``note`` says why not all; ``done`` ends the
// selection once something has been queued. A phone without the queue grant never sees the button.

export function doButton(ordered, place) {
  if (!canQueue() || !ordered.length) return null;
  const context = { items: ordered.slice(0, MAX_ACTION), total: ordered.length, place };
  const entries = slots.render("select.actions", context);
  if (!entries.length) return null;
  // ``queued``, when the action says it: the items it queued. With none of them queued the selection stays.
  // ``late``: its sheet was closed before the answers came; what is on screen by now is left alone.
  const done = (queued, _not, late) => {
    if (late || (queued && !queued.length)) return;
    closeSheet();
    leave();
  };
  const open = () =>
    openSheet(
      { title: t("core.do_with", { n: context.total }) },
      context.total > MAX_ACTION
        ? el("p", { class: "muted", text: t("core.do_limit", { max: MAX_ACTION }) })
        : null,
      ...entries.map((entry) => {
        const applies = entry.applies ?? context.items.length;
        const node = el("button", { type: "button", class: "do-entry", hook: "core.do-entry", onclick: () => entry.run({ items: context.items, done }) }, [
          el("span", { text: entry.label }),
          el("span", { class: "muted", text: t("core.applies", { n: applies, total: context.items.length }) }),
          entry.note ? el("span", { class: "muted do-note", text: entry.note }) : null,
        ]);
        node.disabled = applies === 0;
        return node;
      }),
      el("div", { class: "sheet-actions" }, [el("button", { type: "button", text: t("core.cancel"), onclick: closeSheet, hook: "core.sheet-cancel" })]),
    );
  return el("button", { type: "button", class: "do", text: t("core.do"), onclick: open, hook: "core.do" }, [icon("open")]);
}

// PB-4: "Step through ›" on a screen with nothing selected: the first MAX_ACTION of ``ordered`` in screen order. It is the
// select.actions entry that says ``step: true``, so a phone sees it only when the PC offers something to do.
export function stepButton(ordered, place) {
  if (!canQueue() || !ordered.length) return null;
  const items = ordered.slice(0, MAX_ACTION);
  const entry = slots.render("select.actions", { items, total: ordered.length, place }).find((one) => one.step);
  if (!entry || !(entry.applies ?? items.length)) return null;
  return el("button", { type: "button", class: "step-open", hook: "core.step", text: entry.label, onclick: () => entry.run({ items, done: () => {} }) });
}

bus.on("route:start", stop); // a selection ends with its screen

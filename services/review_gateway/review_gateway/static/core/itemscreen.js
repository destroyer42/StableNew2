// PHONE-UX-09A-1: the item screen, shared by every screen that shows one item to decide: five zones, top to bottom, the
// context strip, the stage, the tray (this item only), the buttons for left, middle and right, and the last decision.
// A feature fills the zones in; the module lays them out (styles: kit.css, ".item-screen") and owns the swipe rule:
// a swipe decides only when one item is on screen. The core imports no feature: the decide screen is the first user.

import { el } from "./dom.js";
import { LABELS } from "./labels.js";

// ``top`` the context strip, ``stage`` the picture or clip, ``tray`` the chips of the item on screen (``trayKind`` adds
// a class), ``choices`` the buttons left, middle, right, ``last`` the chip row of the item before.
export function itemScreen({ kind = "", top, stage, tray, trayKind = "", choices, last, hooks = {} }) {
  if (hooks.stage) stage.dataset.hook = hooks.stage;
  return el("div", { class: `item-screen ${kind}`.trim() }, [
    top,
    stage,
    el("div", { class: `tray ${trayKind}`.trim(), hook: hooks.tray }, tray),
    el("div", { class: "actions item-bar", hook: hooks.choices }, choices),
    el("div", { class: "last", hook: hooks.last }, last),
  ]);
}

// The buttons of a screen with more than one item: left, the two in the middle (they share a cell), right. Give the
// item screen ``kind`` "multi" so the cells are 1 : 2 : 1.
export const layoutChoices = (left, [first, second], right) => [left, el("div", { class: "middle" }, [first, second]), right];

// What a swipe says: right keeps, left deletes, up is the favourite.
export function swipeChoice(dx, dy) {
  if (Math.abs(dx) > 70 && Math.abs(dx) > Math.abs(dy) * 1.3) return dx > 0 ? "keep" : "delete";
  if (dy < -90 && Math.abs(dy) > Math.abs(dx) * 1.3) return "favorite";
  return null;
}

// Swipes on the stage. ``items`` is how many items are on screen: with more than one (a compare, a group) a swipe
// decides nothing, whoever asks. ``media`` follows the finger; ``zoomed()`` and ``blocked(event)`` say when a gesture
// is not a swipe (a zoomed picture, a video's scrub bar); a choice ``allows(choice)`` refuses shows no hint and decides
// nothing; ``onDecide(choice)`` takes keep | delete | favorite.
export function swipeStage(stage, { media, items = 1, zoomed = () => false, blocked = () => false, allows = () => true, onDecide, hook }) {
  if (items !== 1) return;
  const hint = el("div", { class: "hint", hidden: "", hook });
  stage.append(hint);
  let start = null;
  let pointers = 0;
  const choiceAt = (dx, dy) => {
    const choice = swipeChoice(dx, dy);
    return choice && allows(choice) ? choice : null;
  };
  const reset = () => {
    start = null;
    if (!zoomed()) media.style.transform = "";
    hint.hidden = true;
  };
  stage.addEventListener("pointerdown", (event) => {
    pointers += 1;
    const zoom = zoomed() || window.visualViewport?.scale > 1.05; // a zoomed picture or page takes no swipe
    if (pointers > 1 || zoom || blocked(event)) return reset();
    start = { x: event.clientX, y: event.clientY };
  });
  stage.addEventListener("pointermove", (event) => {
    if (!start) return;
    const dx = event.clientX - start.x;
    const dy = event.clientY - start.y;
    media.style.transform = `translate(${dx}px, ${Math.min(dy, 0)}px)`;
    const choice = choiceAt(dx, dy);
    hint.hidden = !choice;
    if (choice) {
      hint.className = `hint ${choice}`;
      hint.textContent = LABELS.triage.swipe[choice];
    }
  });
  stage.addEventListener("pointerup", (event) => {
    pointers = Math.max(0, pointers - 1);
    if (!start) return;
    const choice = choiceAt(event.clientX - start.x, event.clientY - start.y);
    reset();
    if (choice) onDecide(choice);
  });
  stage.addEventListener("pointercancel", () => {
    pointers = Math.max(0, pointers - 1);
    reset();
  });
}

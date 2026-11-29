// REVIEW-LANES 3.3: batch select in a run's grid. A long press starts it and taps add or take away; Delete ▾ and
// Keep ▾ open the same chips as one decision has, and "Apply to N" makes N ordinary decisions that one Undo takes back.

import { el, toast } from "../../core/dom.js";
import { groupChoices, isStageGroup, membersOf } from "../../core/groups.js";
import { decisionSheet, mediaOf } from "../../core/lists.js";
import { decideUndoably } from "../../core/outbox.js";
import { slots } from "../../core/slots.js";
import { key, needsReview } from "../../core/store.js";

const LONG_PRESS_MS = 500;
const MOVE_PX = 10; // a finger that moves this far is scrolling, not pressing
const MAX_APPLY = 500; // an input bound per apply, not a quota (design 3.3)
let selection = null; // { runId, keys: Set }
let pressed = false; // the gesture was a long press, so its tap (if any) is not also a choice

export const selecting = (runId) => selection?.runId === runId;
export const isSelected = (item) => Boolean(selection?.keys.has(key(item)));
export function stopSelecting() {
  selection = null;
}

// A tile's taps: in select mode they choose; a long press starts select mode. ``redraw`` draws the grid again.
export function selectable(node, runId, item, open, redraw) {
  let timer = 0;
  let start = null;
  const cancel = () => clearTimeout(timer);
  node.addEventListener("pointerdown", (event) => {
    start = { x: event.clientX, y: event.clientY };
    pressed = false;
    cancel();
    timer = setTimeout(() => {
      pressed = true;
      if (!selecting(runId)) selection = { runId, keys: new Set() };
      selection.keys.add(key(item));
      if (navigator.vibrate) navigator.vibrate(15);
      redraw();
    }, LONG_PRESS_MS);
  });
  node.addEventListener("pointermove", (event) => {
    if (start && Math.hypot(event.clientX - start.x, event.clientY - start.y) > MOVE_PX) cancel();
  });
  for (const name of ["pointerup", "pointercancel", "pointerleave"]) node.addEventListener(name, cancel);
  node.addEventListener("contextmenu", (event) => event.preventDefault()); // a long press opens no image menu
  node.addEventListener("click", () => {
    if (pressed) return (pressed = false);
    if (!selecting(runId)) return open();
    if (!selection.keys.delete(key(item))) selection.keys.add(key(item));
    redraw();
  });
}

// The header over a grid in select mode.
export function selectHeader(runId, items, redraw) {
  const choose = (wanted) => {
    selection.keys = new Set(wanted.map(key));
    redraw();
  };
  return el("div", { class: "tools select-tools" }, [
    el("span", { class: "grow", role: "status", text: `${selection.keys.size} selected` }),
    el("button", { type: "button", text: "Select all", onclick: () => choose(items) }),
    el("button", { type: "button", text: "Select undecided", onclick: () => choose(items.filter(needsReview)) }),
    el("button", {
      type: "button",
      text: "✕",
      "aria-label": "Stop selecting",
      onclick: () => {
        stopSelecting();
        redraw();
      },
    }),
  ]);
}

// The bar under it: what to do with the selection. An item sent for rework is left as it is.
export function selectBar(items, redraw) {
  const open = (verdict) => {
    const chosen = items.filter((item) => isSelected(item) && item.state !== "rework");
    if (!chosen.length) return toast("Nothing selected");
    const warnings = verdict === "delete" ? slots.ask("delete.warn", { items: chosen.flatMap(membersOf) }).filter(Boolean) : [];
    decisionSheet({
      verdict,
      media: [...new Set(chosen.map(mediaOf))],
      count: chosen.length,
      max: MAX_APPLY,
      warnings: warnings.map((warning) => warning.text),
      apply: ({ tags, members }) => {
        // LANES-I: a stage group's Keep keeps its final (in the chosen lane) and sets the others aside; its Delete
        // deletes every member with the chosen reasons.
        const choices = chosen.flatMap((item) => {
          const favorite = verdict === "keep" && Boolean(item.decision?.favorite);
          if (!isStageGroup(item)) return [[item, verdict, favorite, tags, members]];
          const how = verdict === "keep" ? "final" : "neither";
          return groupChoices(item, how, { favorite, keep: members, drop: verdict === "delete" ? members : {} }).map(
            (choice) => [...choice.slice(0, 3), choice[1] === verdict ? tags : [], choice[4]], // set aside: no tags
          );
        });
        decideUndoably(choices, "batch");
        toast(`${chosen.length} ${verdict === "keep" ? "kept" : "deleted"}`);
        stopSelecting();
        redraw();
      },
    });
  };
  return el("div", { class: "selectbar" }, [
    el("button", { type: "button", class: "delete", text: "Delete ▾", onclick: () => open("delete") }),
    el("button", { type: "button", class: "keep", text: "Keep ▾", onclick: () => open("keep") }),
  ]);
}

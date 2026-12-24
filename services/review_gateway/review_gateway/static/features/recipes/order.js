// The order of the recipes (RECIPES-2): drag a row by its handle ≡, or use Arrow Up and Down on the focused handle.
// After a move, "Save order" sends one queue step: nothing runs, so there is no second tap. The PC keeps the order.

import { idempotencyKey } from "../../core/api.js";
import { sendRequest, waitFor } from "../../core/ask.js";
import { refusalText } from "../../core/catalog.js";
import { el } from "../../core/dom.js";
import { QUEUE_KEY, changeList, flush } from "../../core/outbox.js";
import { route } from "../../core/router.js";
import { orderRevision, sync } from "./book.js";

const EDGE = 80; // near the top or bottom the page scrolls under a dragged row
const SCROLL = 14;
const LOOK_MS = 2500;
const TRIES = 16; // 40 s: an older PC sends its recipes at most every 30 s

// Reads until the PC's list is the order it saved (it comes on a later sync cycle).
async function shown(revision, alive) {
  await sync(true, revision);
  for (let tried = 0; tried < TRIES && alive() && orderRevision() < revision; tried += 1) {
    await new Promise((resolve) => setTimeout(resolve, LOOK_MS));
    await sync(true, revision);
  }
}

const middle = (node) => {
  const box = node.getBoundingClientRect();
  return box.top + box.height / 2;
};

// The dragged row stays in the document (moving it would end the drag): its neighbours are moved past it.
function up(row) {
  const other = row.previousElementSibling;
  if (other) row.after(other);
  return Boolean(other);
}
function down(row) {
  const other = row.nextElementSibling;
  if (other) row.before(other);
  return Boolean(other);
}

function movable(row, handle, moved) {
  handle.addEventListener("keydown", (event) => {
    if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
    event.preventDefault();
    if (event.key === "ArrowUp" ? up(row) : down(row)) {
      handle.scrollIntoView({ block: "nearest" });
      moved();
    }
  });
  handle.addEventListener("pointerdown", (event) => {
    event.preventDefault();
    handle.focus();
    handle.setPointerCapture(event.pointerId);
    row.classList.add("dragging");
    const drag = ({ clientY: y }) => {
      let changed = false;
      while (row.previousElementSibling && y < middle(row.previousElementSibling)) changed = up(row);
      while (row.nextElementSibling && y > middle(row.nextElementSibling)) changed = down(row) || changed;
      if (changed) moved();
      if (y < EDGE) window.scrollBy(0, -SCROLL);
      else if (y > window.innerHeight - EDGE) window.scrollBy(0, SCROLL);
    };
    const drop = () => {
      row.classList.remove("dragging");
      handle.removeEventListener("pointermove", drag);
      handle.removeEventListener("pointerup", drop);
      handle.removeEventListener("pointercancel", drop);
    };
    handle.addEventListener("pointermove", drag);
    handle.addEventListener("pointerup", drop);
    handle.addEventListener("pointercancel", drop);
  });
}

// Lists of recipes as rows that can be moved within their list, and the bar that saves the order. ``card(recipe)``
// draws one. ``everything`` is every recipe id in the PC's order: a list's recipes keep the places they held among
// them, so a move in one list never moves a recipe of another.
export function ordering(card, everything) {
  const lists = [];
  const status = el("p", { class: "muted", role: "status" });
  const save = el("button", { type: "button", class: "primary", text: "Save order" });
  const buttons = el("div", { class: "sheet-actions recipe-order-save" }, [
    el("button", { type: "button", text: "Cancel", onclick: () => route() }),
    save,
  ]);
  buttons.hidden = true;
  const bar = el("div", { class: "recipe-order-bar" }, [status, buttons]);
  const moved = () => {
    buttons.hidden = false;
    save.disabled = false;
    status.textContent = "";
  };
  const list = (recipes) => {
    const node = el("div", { class: "recipe-order" });
    for (const recipe of recipes) {
      const handle = el("button", { type: "button", class: "recipe-handle", "aria-label": `Move ${recipe.name}`, text: "≡" });
      const row = el("div", { class: "recipe-line", "data-recipe": recipe.id }, [handle, card(recipe)]);
      movable(row, handle, moved);
      node.append(row);
    }
    lists.push(node);
    return node;
  };
  const order = () => {
    const queues = lists.map((node) => [...node.children].map((row) => row.getAttribute("data-recipe")));
    const owner = new Map(queues.flatMap((ids, at) => ids.map((id) => [id, at])));
    return everything.map((id) => queues[owner.get(id)].shift());
  };

  save.addEventListener("click", async () => {
    save.disabled = true;
    status.textContent = "Saving the order…";
    const body = {
      control: "recipe_order",
      target: { recipe: null },
      params: { step: "queue", order: order(), order_revision: orderRevision() },
      idempotency_key: idempotencyKey(),
    };
    const alive = () => document.body.contains(bar);
    const later = (text) => {
      buttons.hidden = true;
      status.textContent = text;
    };
    try {
      const { record_id: recordId } = await sendRequest(body);
      const answer = await waitFor(recordId, alive);
      if (!answer) return;
      if (answer.state === "pending") return later("Sent; the PC saves the order when it is back.");
      const result = answer.receipt?.result?.recipe_order;
      if (answer.state !== "applied" || !result) {
        status.textContent = `Needs you: ${refusalText(answer)} Cancel to see the PC's order.`;
        return;
      }
      later("Order saved.");
      await shown(result.order_revision, alive);
      if (alive() && orderRevision() >= result.order_revision) route();
    } catch (error) {
      if (error.status) {
        status.textContent = `Not sent: ${error.code || "refused"}.`;
        save.disabled = false;
        return;
      }
      changeList(QUEUE_KEY, (waiting) => [...waiting, body]);
      flush();
      later("Saved here; the PC saves the order when it is back.");
    }
  });
  return { list, bar };
}

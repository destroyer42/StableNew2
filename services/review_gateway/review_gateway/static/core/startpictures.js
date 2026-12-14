// PHONE-PICK-ALL: what a picker offers to start from: the newest pictures (or pictures and clips) of every group, and
// "Show older" for the ones before them.

import { api } from "./api.js";
import { el, toast } from "./dom.js";

// ``kinds``: "image" or "image,video". ``null``: the gateway could not say (an older gateway, or no answer), and the
// picker looks through the newest groups as it did before.
export async function startPage(kinds, after) {
  try {
    const found = await api(`/api/start-pictures?${new URLSearchParams(after ? { kinds, after } : { kinds })}`);
    return Array.isArray(found.items) ? found : null;
  } catch {
    return null;
  }
}

// The grid of ``page`` ({items, next}) and, while there are older ones, the button that adds the next page to it.
// ``tile(item, index)`` draws one.
export function startGrid(kinds, page, tile) {
  const grid = el("div", { class: "clip-grid" }, page.items.map(tile));
  let { next } = page;
  let count = page.items.length;
  if (!next) return [grid];
  const older = el("button", { type: "button", class: "wide", text: "Show older", "data-hook": "start.older" });
  older.addEventListener("click", async () => {
    older.disabled = true;
    const more = await startPage(kinds, next);
    older.disabled = false;
    if (!more) return toast("The gateway is not reachable from this phone.");
    grid.append(...more.items.map((item, index) => tile(item, count + index)));
    count += more.items.length;
    next = more.next;
    if (!next) older.remove();
  });
  return [grid, older];
}

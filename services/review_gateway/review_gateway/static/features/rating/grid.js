// RG-RANK: a ranking item's pictures as a three-column grid. A tap gives a picture the next place, a second tap takes it
// back; a menu on each tile rejects it, flags its anatomy or marks it against the item's checklist; holding a tile shows
// it full size. The item's answer ``rank`` is the order of the pictures not rejected, best first (``none`` when none is
// left, the picture's own id when one is). Only a ranking with per-picture criteria comes here: every other ranking
// keeps its row of buttons (controls.js).

import { closeSheet, el, sheet } from "../../core/dom.js";

const HOLD_MS = 500;
const MOVE_PX = 10;
const DRAFTS_KEY = "rg.rating.order"; // a half-made order, so a reload does not lose the taps so far

export const isGrid = (task) => task.kind === "ranking" && task.criteria.some((c) => c.scope === "clip");

const criterionOf = (task, name) => task.criteria.find((c) => c.criterion_id === name);
const labelOf = (task, name, value) => (criterionOf(task, name)?.options || []).find((o) => o.value === value)?.label || value;

// --- the order being made, kept on this phone until it is whole -----------------------------------------------------

function drafts() {
  try {
    const value = JSON.parse(localStorage.getItem(DRAFTS_KEY) || "{}");
    return value && typeof value === "object" ? value : {};
  } catch {
    return {};
  }
}

function keepDraft(name, order) {
  const all = drafts();
  if (order.length) all[name] = order;
  else delete all[name];
  try {
    localStorage.setItem(DRAFTS_KEY, JSON.stringify(all));
  } catch {
    // private browsing: the taps so far last until this page is left
  }
}

// --- the same rules as the PC's: when is an item whole -----------------------------------------------------------------

function parts(item, answerFor) {
  const ids = item.clips.map((clip) => clip.clip_id);
  const rejected = ids.filter((id) => answerFor(item.item_id, id).values.reject);
  return { ids, rejected, kept: ids.filter((id) => !rejected.includes(id)) };
}

function orderIsKept(rank, kept) {
  if (!kept.length) return rank === "none";
  return typeof rank === "string" && [...rank.split(">")].sort().join() === [...kept].sort().join();
}

// An item is whole when its order is exactly the pictures not rejected and every one of those has its checklist mark.
export function gridComplete(item, answerFor) {
  const { ids, rejected, kept } = parts(item, answerFor);
  if (!orderIsKept(answerFor(item.item_id, "").values.rank, kept)) return false;
  return ids.every((id) => {
    const marked = "adherence" in answerFor(item.item_id, id).values;
    return rejected.includes(id) ? !marked : !item.checklist?.length || marked;
  });
}

// --- the pieces -----------------------------------------------------------------------------------------------------

// Calls ``onHold`` when a pointer stays on the node; ``held()`` says whether the tap that follows was that hold.
function holdable(node, onHold) {
  let timer = 0;
  let start = { x: 0, y: 0 };
  let was = false;
  const stop = () => {
    clearTimeout(timer);
    timer = 0;
  };
  node.addEventListener("pointerdown", (event) => {
    was = false;
    start = { x: event.clientX, y: event.clientY };
    stop();
    timer = setTimeout(() => {
      timer = 0;
      was = true;
      onHold();
    }, HOLD_MS);
  });
  node.addEventListener("pointermove", (event) => {
    if (timer && Math.hypot(event.clientX - start.x, event.clientY - start.y) > MOVE_PX) stop();
  });
  for (const type of ["pointerup", "pointercancel", "pointerleave"]) node.addEventListener(type, stop);
  node.addEventListener("contextmenu", (event) => event.preventDefault()); // a long press must not open the browser's menu
  return () => {
    const result = was;
    was = false;
    return result;
  };
}

export function zoom(alt, label, source) {
  const close = () => overlay.remove();
  const overlay = el("div", { class: "rt-zoom", role: "dialog", "aria-modal": "true", onclick: close }, [
    el("img", { src: source, alt }),
    el("button", { type: "button", class: "rt-zoom-close", text: label, onclick: close }),
  ]);
  document.body.append(overlay);
}

export function gridNodes(task, item, { answerFor, save, source, notes }) {
  const { ids } = parts(item, answerFor);
  const draftName = `${task.task_id}|${item.item_id}`;
  const itemAnswer = () => answerFor(item.item_id, "");
  const clipAnswer = (id) => answerFor(item.item_id, id);
  const kept = () => parts(item, answerFor).kept;
  const checked = item.checklist?.length && criterionOf(task, "adherence");
  const cells = new Map();

  let order = [];
  const saved = itemAnswer().values.rank;
  if (saved && saved !== "none") order = saved.split(">");
  else if (Array.isArray(drafts()[draftName])) order = drafts()[draftName];
  order = order.filter((id, at) => kept().includes(id) && order.indexOf(id) === at);

  const status = el("p", { class: "rt-gridstatus" });

  // Writes the item's order: a whole one, or none at all while the owner is still tapping.
  function settle() {
    const keep = kept();
    order = order.filter((id) => keep.includes(id));
    let value = "";
    if (!keep.length) value = "none";
    else if (keep.length === 1) {
      order = [...keep];
      value = keep[0];
    } else if (order.length === keep.length) value = order.join(">");
    const answer = itemAnswer();
    const before = answer.values.rank;
    if (value) answer.values.rank = value;
    else delete answer.values.rank;
    if (before !== answer.values.rank) save(answer);
    keepDraft(draftName, order);
    paint();
  }

  function paint() {
    const { rejected } = parts(item, answerFor);
    for (const id of ids) {
      const { cell, tile, badge, flags } = cells.get(id);
      const values = clipAnswer(id).values;
      const place = order.indexOf(id);
      const out = rejected.includes(id);
      cell.classList.toggle("rt-out", out);
      tile.setAttribute("aria-pressed", String(place >= 0));
      tile.setAttribute(
        "aria-label",
        out ? `Picture ${id}, rejected` : place >= 0 ? `Picture ${id}, place ${place + 1}` : `Picture ${id}, not ranked`,
      );
      badge.textContent = place >= 0 ? String(place + 1) : "";
      const words = [];
      if (values.reject) words.push(labelOf(task, "reject", values.reject));
      if (values.anatomy) words.push("Anatomy");
      if (values.adherence) words.push(labelOf(task, "adherence", values.adherence));
      else if (checked && !out) words.push("mark?");
      flags.textContent = words.join(" · ");
    }
    const left = ids.length - rejected.length - order.length;
    const unmarked = checked ? kept().filter((id) => !("adherence" in clipAnswer(id).values)).length : 0;
    const bits = [`Ranked ${order.length} of ${ids.length - rejected.length}`];
    if (rejected.length) bits.push(`${rejected.length} rejected`);
    if (left > 0 && order.length) bits.push(`${left} left to place`);
    if (unmarked) bits.push(`${unmarked} to mark against the checklist`);
    status.textContent = bits.join(" · ");
  }

  function tap(id) {
    if (clipAnswer(id).values.reject) return menu(id); // a rejected picture is not ranked: its menu undoes the reject
    const at = order.indexOf(id);
    if (at >= 0) order.splice(at, 1);
    else {
      order.push(id);
      const left = kept().filter((other) => !order.includes(other));
      if (left.length === 1) order.push(left[0]); // the last picture takes the last place
    }
    settle();
  }

  // One value of a per-picture criterion, tapped again to clear.
  function mark(id, name, value) {
    const answer = clipAnswer(id);
    if (answer.values[name] === value) delete answer.values[name];
    else answer.values[name] = value;
    if (name === "reject" && answer.values.reject) delete answer.values.adherence; // a rejected picture has no mark
    save(answer);
    settle();
  }

  function menu(id) {
    const clip = item.clips.find((c) => c.clip_id === id);
    const buttons = [];
    const choice = (name, option) => {
      const button = el("button", {
        type: "button",
        "data-act": `${name}:${option.value}`,
        text: option.label,
        onclick: () => {
          mark(id, name, option.value);
          openMenu();
        },
      });
      buttons.push([button, name, option.value]);
      return button;
    };
    const group = (name, heading) => {
      const criterion = criterionOf(task, name);
      if (!criterion) return [];
      return [el("p", { text: heading }), el("div", { class: "choices" }, criterion.options.map((o) => choice(name, o)))];
    };
    const body = () => [
      el("h2", { text: `Picture ${clip.label}` }),
      ...group("reject", "Leave out of the order"),
      ...group("anatomy", "Flag"),
      ...(checked && !clipAnswer(id).values.reject ? group("adherence", "Against the checklist") : []),
      el("div", { class: "sheet-actions" }, [el("button", { type: "button", class: "primary", text: "Done", onclick: closeSheet })]),
    ];
    function openMenu() {
      buttons.length = 0;
      sheet(...body());
      for (const [button, name, value] of buttons) {
        button.setAttribute("aria-pressed", String(clipAnswer(id).values[name] === value));
      }
    }
    openMenu();
  }

  for (const clip of item.clips) {
    const badge = el("span", { class: "rt-badge" });
    const flags = el("span", { class: "rt-flags" });
    const tile = el("button", { type: "button", class: "rt-tile", "data-clip": clip.clip_id }, [
      el("img", { src: source(clip.thumb || clip.media), alt: "", draggable: "false" }),
      badge,
      el("span", { class: "rt-letter", text: clip.label }),
      flags,
    ]);
    const held = holdable(tile, () => zoom(`Picture ${clip.label}, full size`, `Close ${clip.label}`, source(clip.media)));
    tile.addEventListener("click", () => (held() ? null : tap(clip.clip_id)));
    const more = el("button", {
      type: "button",
      class: "rt-more",
      "data-menu": clip.clip_id,
      "aria-label": `Options for picture ${clip.label}`,
      text: "⋯",
      onclick: () => menu(clip.clip_id),
    });
    const cell = el("div", { class: "rt-cell" }, [tile, more]);
    cells.set(clip.clip_id, { cell, tile, badge, flags });
  }
  settle();

  const lines = item.checklist || [];
  return [
    lines.length
      ? el("div", { class: "rt-checklist" }, [el("p", { text: "Check each picture against:" }), el("ol", {}, lines.map((line) => el("li", { text: line })))])
      : null,
    el("div", { class: "rt-grid" }, [...cells.values()].map(({ cell }) => cell)),
    status,
    notes,
  ];
}

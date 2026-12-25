// CLIP-REVIEW CR-2 and CR-3: the rating chips of a clip and the ratings tapped for a clip not decided yet. Two screens
// (the clip screen and the group of variants) show the same chips, and a feature may import only core/, so they are here.

import { bus } from "./bus.js";
import { section } from "./catalog.js";
import { WIRE_VERSION, chipText, cycle, sameRatings, standing, wireOf } from "./clipratings.js";
import { el } from "./dom.js";
import { reviewLists } from "./lists.js";
import { key } from "./store.js";

// The PC's list of what stands for each clip, whichever side rated it (PC-RATINGS-LEFT).
const RATED = "clip_rated";
const ratedOnPc = (item) => section(RATED)?.body?.items?.find((entry) => entry.sha256 === item.sha256);

// The ratings of a clip not decided yet, by item: ``ratings`` as tapped, ``was`` as they stood before a tap. A decision
// empties its entry; until a tap it follows what the clip's decision (a refused one included) or the PC says.
const pending = new Map();

function fill(held) {
  if (!sameRatings(held.ratings, held.was)) return; // tapped: the owner's
  const { own, ratings } = standing(held.item, ratedOnPc(held.item));
  for (const id of Object.keys(held.ratings)) delete held.ratings[id];
  Object.assign(held.ratings, ratings); // in place: the chips on screen hold this object
  held.was = ratings;
  held.own = own;
}

function heldFor(item) {
  if (!pending.has(key(item))) pending.set(key(item), { ratings: {}, was: {} });
  const held = pending.get(key(item));
  held.item = item;
  fill(held);
  return held;
}

export const ratingsOf = (item) => heldFor(item).ratings;

// The ``clip_review`` a decision of this clip carries, or undefined: a rating that only shows what the PC has is not
// sent back to it, and one that was emptied is sent as such. A clip of a group always says its group.
export function reviewOf(item, group) {
  const { ratings, was, own } = heldFor(item);
  if (group) return wireOf(ratings, item, group);
  const tapped = !sameRatings(ratings, was);
  if (!tapped && !own) return undefined;
  return wireOf(ratings, item) ?? (tapped ? { v: WIRE_VERSION } : undefined);
}

export const forgetRatings = (item) => pending.delete(key(item));

// Whether the PC takes ratings (the lists' ``clip_ratings``): the clip screens are shown only then.
export const ratingsClaimed = () => reviewLists()?.body.clip_ratings === true;

const drawn = new WeakMap(); // chip -> how it is drawn again

bus.on("catalog:changed", (name) => {
  if (name !== RATED) return;
  for (const held of pending.values()) fill(held);
  for (const node of document.querySelectorAll("button[data-category]")) drawn.get(node)?.();
});

// One rating chip: a tap goes round unset, each value, unset.
export function ratingChip(category, ratings) {
  const node = el("button", { type: "button", "data-category": category.id });
  const draw = () => {
    node.textContent = chipText(category, ratings[category.id]);
    node.dataset.value = ratings[category.id] ?? "";
    node.setAttribute("aria-pressed", String(ratings[category.id] !== undefined));
  };
  node.addEventListener("click", () => {
    const next = cycle(category, ratings[category.id]);
    if (next === undefined) delete ratings[category.id];
    else ratings[category.id] = next;
    draw();
  });
  draw();
  drawn.set(node, draw);
  return node;
}

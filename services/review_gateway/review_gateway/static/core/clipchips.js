// CLIP-REVIEW CR-2 and CR-3: the rating chips of a clip and the ratings tapped for a clip not decided yet. Two screens
// (the clip screen and the group of variants) show the same chips, and a feature may import only core/, so they are here.

import { chipText, cycle, ratingsFrom } from "./clipratings.js";
import { el } from "./dom.js";
import { reviewLists } from "./lists.js";
import { key } from "./store.js";

// The ratings tapped for a clip not decided yet, by item. A decision empties its entry; a screen that finds none reads
// what the clip's decision (a refused one included) carried.
const pending = new Map();

export const ratingsOf = (item) => {
  if (!pending.has(key(item))) pending.set(key(item), ratingsFrom(item.decision?.clip_review, item));
  return pending.get(key(item));
};

export const forgetRatings = (item) => pending.delete(key(item));

// Whether the PC takes ratings (the lists' ``clip_ratings``): the clip screens are shown only then.
export const ratingsClaimed = () => reviewLists()?.body.clip_ratings === true;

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
  return node;
}

// CLIP-REVIEW CR-2 (REVIEW_GATEWAY section 46): what the phone knows about rating a clip. Pure: no page, no storage, so
// the same code runs under Node. The PC checks every value again (``src/review/clip_review.py``); this only builds the
// closed sets it takes.

import { LABELS, t } from "./labels.js";

export const WIRE_VERSION = 1;

// The four categories, in the order the chips are drawn. ``values`` is the cycle after "not set"; ``label`` is what a
// chip says for each value. Same person is asked only of a clip made from a source image.
export const CATEGORIES = Object.freeze([
  { id: "motion", name: "Motion", values: ["good", "bad"] },
  { id: "action", name: "Action", values: ["yes", "partly", "no"] },
  { id: "prompt", name: "Prompt", values: ["good", "bad"] },
  { id: "identity", name: "Same person", values: ["good", "bad"], needsSource: true },
]);

const TEXT = { good: "good", bad: "bad", yes: "yes", partly: "partly", no: "no" };

// A clip is "made from a source image" when the PC said so in its info (``info.source_image``).
export const hasSource = (item) => item?.info?.source_image === true;

// The categories this clip is asked.
export const categoriesFor = (item) => CATEGORIES.filter((category) => !category.needsSource || hasSource(item));

// The next value of a category after a tap: unset, then each value, then unset again.
export function cycle(category, value) {
  const at = value === undefined ? -1 : category.values.indexOf(value);
  return at + 1 < category.values.length ? category.values[at + 1] : undefined;
}

// The chip says its state in words: "Motion: not set", "Motion: good", "Action: partly".
export const chipText = (category, value) =>
  t("clips.rating_chip", { name: category.name, state: value === undefined ? LABELS.clips.rating_unset : TEXT[value] });

// The ratings the clip's last decision carried (the member as stored on the gateway), as a plain {category: value}.
export function ratingsFrom(review, item) {
  const found = {};
  if (!review || typeof review !== "object") return found;
  for (const category of categoriesFor(item)) {
    if (category.values.includes(review[category.id])) found[category.id] = review[category.id];
  }
  return found;
}

// PC-RATINGS-LEFT: a clip can also be rated on the PC. ``rated`` is what the PC's ``clip_rated`` section says of the
// clip, if anything; the later answer stands. ``own``: it is this decision's, not yet known to be the PC's too.
export function standing(item, rated) {
  const review = item?.decision?.clip_review;
  const later = !["unsent", "rejected"].includes(item?.state) && Date.parse(rated?.rated_at) >= Date.parse(item?.decided_at);
  const own = Boolean(review) && !later;
  return { own, ratings: ratingsFrom(own ? review : rated?.ratings, item) };
}

export const sameRatings = (one, other) => CATEGORIES.every(({ id }) => one[id] === other[id]);

// The decision's ``clip_review`` member, or undefined when nothing was rated (a plain keep sends nothing new).
// CLIP-REVIEW CR-3: a clip of a group of variants (``group``: {id, size, best?}, see clipgroup.js) always says which
// group it was decided in, and whether it was the Best.
export function wireOf(ratings, item, group) {
  const set = categoriesFor(item).filter((category) => category.values.includes(ratings?.[category.id]));
  if (!set.length && !group) return undefined;
  const wire = { v: WIRE_VERSION, ...Object.fromEntries(set.map((category) => [category.id, ratings[category.id]])) };
  if (group) {
    wire.group = group.id;
    wire.group_size = group.size;
    if (typeof group.best === "boolean") wire.best = group.best;
  }
  return wire;
}

// A Delete with a category marked bad that stands for a reason (Motion, Prompt, Same person) needs no reason row: the PC
// adds it. Action "no" has none. Anything else, and the reasons are asked.
export const derivesReason = (ratings, item) =>
  categoriesFor(item).some((category) => category.id !== "action" && ratings?.[category.id] === "bad");

// "Motion good · Action partly", for the not-saved list.
export function ratingsText(review) {
  if (!review || typeof review !== "object") return "";
  return CATEGORIES.filter((category) => category.values.includes(review[category.id]))
    .map((category) => `${category.name} ${TEXT[review[category.id]]}`)
    .join(" · ");
}

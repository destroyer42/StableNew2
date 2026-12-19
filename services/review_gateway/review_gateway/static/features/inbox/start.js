// PHONE-UX-17A: Review home's one start button, "Review all (N)", and the All / Pictures / Clips filter kept on this phone.

import { el } from "../../core/dom.js";
import { t } from "../../core/labels.js";
import { route } from "../../core/router.js";
import { segmented } from "../../core/kit/segmented.js";
import { readSetting, writeSetting } from "../../core/settings.js";
import { setFilter } from "../../core/store.js";

const FILTER_KEY = "rg.review.filter";
const FILTERS = ["all", "image", "clip"];
const CLIPS = "video"; // the section that holds the clips

export const reviewFilter = () => {
  const value = readSetting(FILTER_KEY, "all");
  return FILTERS.includes(value) ? value : "all";
};

// What each filter would review: the clips are the Movie clips section, the pictures the rest.
export function filterCounts(sections, totals) {
  const clips = (sections || []).find((entry) => entry.id === CLIPS)?.unreviewed || 0;
  return { all: totals.unreviewed, clip: clips, image: Math.max(0, totals.unreviewed - clips) };
}

// The stream a filter opens. Clips are their own section's stream; pictures and "all" are the whole stream.
const STREAM = { all: "all", image: "all", clip: `all:${CLIPS}` };

export function reviewStart(sections, totals) {
  if (!totals.unreviewed) return [];
  const counts = filterCounts(sections, totals);
  const chosen = reviewFilter();
  const filter = segmented({
    label: t("inbox.filter_label"),
    options: [
      { id: "all", text: t("core.all") },
      { id: "image", text: t("core.pictures") },
      { id: "clip", text: t("core.clips") },
    ],
    chosen,
    hook: "inbox.review-filter",
    onPick: (id) => {
      writeSetting(FILTER_KEY, id);
      route();
    },
  });
  const count = counts[chosen];
  const open = () => {
    setFilter("todo");
    location.hash = `#/triage/${STREAM[chosen]}`;
  };
  return [
    filter,
    count ? el("button", { type: "button", class: "primary wide", text: t("inbox.review_all", { n: count }), onclick: open, hook: "inbox.review-all" }) : null,
  ];
}

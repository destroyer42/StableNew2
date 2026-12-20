// PHONE-UX-17A: Review home's one start button, "Review all (N)", and the All / Pictures / Clips filter kept on this phone.

import { ratingsClaimed } from "../../core/clipchips.js";
import { el } from "../../core/dom.js";
import { t } from "../../core/labels.js";
import { route } from "../../core/router.js";
import { row } from "../../core/kit/row.js";
import { segmented } from "../../core/kit/segmented.js";
import { lastPlace, openPlace } from "../../core/place.js";
import { readSetting, writeSetting } from "../../core/settings.js";
import { setFilter } from "../../core/store.js";

const FILTER_KEY = "rg.review.filter";
// Pictures comes back with a pictures-only stream (the gateway has none yet); a stored "image" is "all".
const FILTERS = ["all", "clip"];
const CLIPS = "video"; // the section that holds the clips

// Clips is offered only where the PC claims clip ratings, as the old "Review clips" button was.
export const reviewFilter = () => {
  const value = readSetting(FILTER_KEY, "all");
  return FILTERS.includes(value) && (value === "all" || ratingsClaimed()) ? value : "all";
};

// What each filter would review: the clips are the Movie clips section.
export function filterCounts(sections, totals) {
  const clips = (sections || []).find((entry) => entry.id === CLIPS)?.unreviewed || 0;
  return { all: totals.unreviewed, clip: clips };
}

// The stream a filter opens. Clips are their own section's stream.
const STREAM = { all: "all", clip: `all:${CLIPS}` };

// PHONE-UX-17C: back to the run and the picture the owner left.
function continueRow() {
  const place = lastPlace();
  if (!place) return null;
  return row({ title: t("inbox.continue"), detail: place.name, iconName: "next", hook: "inbox.continue", onClick: () => openPlace(place) });
}

export function reviewStart(sections, totals) {
  if (!totals.unreviewed) return [];
  const counts = filterCounts(sections, totals);
  const chosen = reviewFilter();
  const clips = ratingsClaimed() && counts.clip > 0;
  const filter = clips
    ? segmented({
        label: t("inbox.filter_label"),
        options: [
          { id: "all", text: t("core.all") },
          { id: "clip", text: t("core.clips") },
        ],
        chosen,
        hook: "inbox.review-filter",
        onPick: (id) => {
          writeSetting(FILTER_KEY, id);
          route();
        },
      })
    : null;
  const count = counts[clips ? chosen : "all"];
  const open = () => {
    setFilter("todo");
    location.hash = `#/triage/${STREAM[clips ? chosen : "all"]}`;
  };
  return [
    filter,
    count ? el("button", { type: "button", class: "primary wide", text: t("inbox.review_all", { n: count }), onclick: open, hook: "inbox.review-all" }) : null,
    continueRow(),
  ];
}

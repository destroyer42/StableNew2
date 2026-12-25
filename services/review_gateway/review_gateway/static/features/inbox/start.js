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
import { PICTURES_STREAM } from "../../core/text.js";

const FILTER_KEY = "rg.review.filter";
const CLIPS = "video"; // the section that holds the clips
// The stream each filter opens. Clips are their own section's stream.
const STREAM = { all: "all", image: PICTURES_STREAM, clip: `all:${CLIPS}` };

// What each filter would review: the clips are the Movie clips section, the pictures are counted by section. A gateway
// from before the pictures stream counts none, so Pictures is not offered there.
export function filterCounts(sections, totals) {
  const list = sections || [];
  const clip = list.find((entry) => entry.id === CLIPS)?.unreviewed || 0;
  const image = list.reduce((sum, entry) => sum + (entry.pictures || 0), 0);
  return { all: totals.unreviewed, image, clip };
}

// The filters that would list something of their own. Clips only where the PC claims clip ratings, as the old
// "Review clips" button was; Pictures only where something else is left too.
function offered(counts) {
  const found = ["all"];
  if (counts.image > 0 && counts.image < counts.all) found.push("image");
  if (counts.clip > 0 && ratingsClaimed()) found.push("clip");
  return found;
}

// PHONE-UX-17C: back to the run and the picture the owner left.
function continueRow() {
  const place = lastPlace();
  if (!place) return null;
  return row({ title: t("inbox.continue"), detail: place.name, iconName: "next", hook: "inbox.continue", onClick: () => openPlace(place) });
}

export function reviewStart(sections, totals) {
  if (!totals.unreviewed) return [];
  const counts = filterCounts(sections, totals);
  const filters = offered(counts);
  const stored = readSetting(FILTER_KEY, "all");
  const chosen = filters.includes(stored) ? stored : "all"; // the stored choice stays for when it is offered again
  const texts = { all: t("core.all"), image: t("core.pictures"), clip: t("core.clips") };
  const filter = filters.length > 1
    ? segmented({
        label: t("inbox.filter_label"),
        options: filters.map((id) => ({ id, text: texts[id] })),
        chosen,
        hook: "inbox.review-filter",
        onPick: (id) => {
          writeSetting(FILTER_KEY, id);
          route();
        },
      })
    : null;
  const count = counts[chosen];
  const open = () => {
    setFilter("todo");
    location.hash = `#/triage/${STREAM[chosen]}`;
  };
  return [
    filter,
    count ? el("button", { type: "button", class: "primary wide", text: t("inbox.review_all", { n: count }), onclick: open, hook: "inbox.review-all" }) : null,
    continueRow(),
  ];
}

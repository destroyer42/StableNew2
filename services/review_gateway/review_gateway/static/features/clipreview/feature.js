// CLIP-REVIEW CR-2 (REVIEW_GATEWAY section 46): the clip screen, and "Review clips (N)" on Review home. It shows a clip
// only when the PC's lists say it takes ratings, so an older PC or gateway is answered as before.

import { ratingsClaimed } from "../../core/clipchips.js";
import { el } from "../../core/dom.js";
import { isStageGroup } from "../../core/groups.js";
import { setFilter } from "../../core/store.js";
import { renderClip } from "./screen.js";

// The review stream of the Movie clips section: the undecided clips, newest activity first, as the ordinary stream.
const STREAM = "#/triage/all:video";

function claimClip(context) {
  if (context.item.kind !== "video" || isStageGroup(context.item) || !ratingsClaimed()) return false;
  renderClip(context);
  return true;
}

function reviewClips({ sections }) {
  const count = (sections || []).find((entry) => entry.id === "video")?.unreviewed || 0;
  if (!count || !ratingsClaimed()) return [];
  const open = () => {
    setFilter("todo");
    location.hash = STREAM;
  };
  return [el("button", { type: "button", class: "primary wide", text: `Review clips (${count})`, onclick: open })];
}

export default {
  id: "clipreview",
  order: 67, // after the variants compare (clips, 65), which takes a group of variants first
  start({ slots }) {
    slots.contribute("item.view", claimClip);
    slots.contribute("review.home", reviewClips);
  },
};

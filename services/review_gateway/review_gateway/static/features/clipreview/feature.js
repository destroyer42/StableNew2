// CLIP-REVIEW CR-2 (REVIEW_GATEWAY section 46): the clip screen. (Review home's Clips filter, PHONE-UX-17A, opens the stream.) It shows a clip
// only when the PC's lists say it takes ratings, so an older PC or gateway is answered as before.

import { ratingsClaimed } from "../../core/clipchips.js";
import { isStageGroup } from "../../core/groups.js";
import { renderClip } from "./screen.js";

function claimClip(context) {
  if (context.item.kind !== "video" || isStageGroup(context.item) || !ratingsClaimed()) return false;
  renderClip(context);
  return true;
}

export default {
  id: "clipreview",
  order: 67, // after the variants compare (clips, 65), which takes a group of variants first
  sections: ["clip_rated"],
  shows: ["item.tools@continue", "item.tools@again", "item.tools@storyboard"],
  start({ slots }) {
    slots.contribute("item.view", claimClip);
  },
};

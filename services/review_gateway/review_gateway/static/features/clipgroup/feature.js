// CLIP-REVIEW CR-3 (REVIEW_GATEWAY section 48): a group of clip variants on the clip-review screen, with Best and
// "Best, delete rest". It takes a clip the PC put in a group before the older variants compare does (clips, 65) and
// before the single clip screen (clipreview, 67); for a clip with no group it takes nothing, so those are as they were.

import { claimGroup } from "./group.js";

export default {
  id: "clipgroup",
  order: 64,
  start({ slots }) {
    slots.contribute("item.view", claimGroup);
  },
};

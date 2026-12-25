// A rework or reprocess result against its original, and (REVIEW-LANES LANES-I) a job's stage versions of one picture:
// shown inside the triage in place of the single item.

import { isStageGroup } from "../../core/groups.js";
import { needsReview } from "../../core/store.js";
import { renderCompare } from "./compare.js";
import { renderStageGroup } from "./stage.js";

export default {
  id: "compare",
  order: 30,
  shows: ["item.tools@whole"],
  start({ slots }) {
    slots.contribute("item.view", (context) => {
      if (isStageGroup(context.item)) {
        renderStageGroup(context);
        return true;
      }
      if (!(context.item.compare && needsReview(context.item))) return false;
      renderCompare(context);
      return true;
    });
  },
};

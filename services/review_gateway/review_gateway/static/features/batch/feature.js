// PHONE-BATCH PB-3a and PB-3b: Fix face, Fix hands, Fix both and Tweak prompt for many pictures. Do ▾ on a selection gets one entry for each
// fix once the PC's settings section says it takes a batch (an older PC or gateway has none, so the screens are as
// before), and the lane's Fix all N hands its pictures to the same ask / summary / confirm loop over "fixes:run".

import { runFixes } from "./loop.js";
import { fixEntries } from "./sheet.js";
import { leave as leaveStep, stepEntries } from "./step.js";
import { tweakEntries } from "./tweak.js";

export default {
  id: "batch",
  order: 66, // after Make clips (clips, 65): its entry is first in Do ▾
  sections: ["settings"],
  shows: ["form.tools@batch"],
  start({ bus, slots }) {
    slots.contribute("select.actions", fixEntries);
    slots.contribute("select.actions", tweakEntries); // PB-3b: after the fixes
    slots.contribute("select.actions", stepEntries); // PB-4: last in Do ▾
    bus.on("route:start", leaveStep);
    bus.on("fixes:run", (job) => void runFixes(job));
  },
};

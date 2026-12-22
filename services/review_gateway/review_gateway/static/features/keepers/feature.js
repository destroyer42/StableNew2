// PHONE-UX-31: with the Settings switch on, the variations of one prompt are picked from together. It asks before the
// compare (30), so a variation that has stage versions is one of the set. With the switch off it takes nothing.

import { claimKeepers } from "./keepers.js";

export default {
  id: "keepers",
  order: 25,
  start({ slots }) {
    slots.contribute("item.view", claimKeepers);
  },
};

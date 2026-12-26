// NIGHTLY-RUN-PHONE: in the Queue tab, the PC's nightly check: its line, its switch and the models it uses. The PC does
// all of it and sends the words and the choices in its "nightly_check" section; without one (an older PC or gateway)
// nothing is drawn.

import { rows } from "./nightly.js";

export default {
  id: "nightly",
  order: 92,
  sections: ["nightly_check@30"],
  routes: [],
  start({ slots }) {
    slots.contribute("queue.rows", rows);
  },
};

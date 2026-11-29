// PHONE-CONTROL P8 (CTL-QUEUE): the Queue tab takes over the core's stand-in screen.

import { changed, leave, render } from "./queue.js";

export default {
  id: "queue",
  order: 65,
  routes: [{ pattern: "#/queue", tab: "queue", render, refresh: () => false }],
  start({ bus }) {
    bus.on("route:start", leave);
    bus.on("catalog:changed", changed);
  },
};

// To rate (RG-170): a row under More since PHONE-NAV (owner, 2026-11-29), and on the home screen's "Needs you"
// strip while something waits. Its addresses are as they were, so links into a set still open it.

import { flush } from "./answers.js";
import { showHistory } from "./history.js";
import { entry, liveTopics, refresh, route, toRate } from "./rating.js";

export default {
  id: "rating",
  order: 70,
  routes: [
    {
      pattern: "#/rate/:task?/:item?",
      tab: "more",
      render: ({ task, item }, view) => route(task, item, view),
      refresh: ({ task }, view) => refresh(task, view),
      live: ({ task }) => liveTopics(task),
      back: ({ task }) => (task ? "#/rate" : ""), // the list goes back where it was opened from
    },
    { pattern: "#/rate-history", tab: "more", render: (_params, view) => showHistory(view), back: () => "#/rate" },
  ],
  start({ slots }) {
    window.addEventListener("online", () => flush()); // answers saved while the gateway was unreachable
    const shown = () => {
      const button = entry(() => button.remove());
      return button;
    };
    slots.contribute("more.rows", () => ({ group: "improve", row: shown() }));
    slots.contribute("home.needs", toRate);
  },
};

// PHONE-CONTROL P3: run a pack from the Create tab, through its Prompt packs card (PHONE-NAV). The PC publishes its packs ("packs", then "pack/<id>" pages with
// each row in full) and the run's settings; the pack screen picks rows, edits a row's words for this run only and asks
// the PC, which compiles and queues. Until the PC has published its packs, Create is as before.

import { route } from "../../core/router.js";
import { itemCard, showFromItem } from "./fromitem.js";
import { noteAction, recentCard, showRecent } from "./recent.js";
import { packsCard, showPack, showPacks } from "./packs.js";

export default {
  id: "create",
  order: 69, // its card declares order 69 itself: after Clip lab (65) and Learning tests (68)
  // The run's settings are kept for the screen with the PC away; "face_models" are what those pictures may be read with,
  // "refpack" the pictures a row's run-only units may use (none from an older PC).
  sections: ["packs", "settings", "face_models", "refpack"],
  shows: ["form.tools@pack"],
  routes: [
    { pattern: "#/create/recent", tab: "create", render: (params, view) => showRecent(view), back: () => "#/create" },
    { pattern: "#/create/item", tab: "create", render: (params, view) => showFromItem(view), back: () => "#/create" },
    { pattern: "#/create/packs", tab: "create", render: (params, view) => showPacks(view), back: () => "#/create" },
    {
      pattern: "#/create/pack/:id",
      tab: "create",
      accepts: ({ id }) => /^[0-9a-f]{16}$/.test(id),
      render: (params, view) => showPack(params.id, view),
      back: () => "#/create/packs",
    },
  ],
  start({ bus, slots }) {
    slots.contribute("create.cards", recentCard);
    slots.contribute("create.cards", itemCard);
    slots.contribute("create.cards", packsCard);
    // PHONE-UX-18C: what Create > Recent lists besides pack runs (run.js notes those).
    bus.on("action:asked", ({ item, action, step }) => step === "confirm" && noteAction(item, action));
    const noted = (items, action, more) => {
      items.forEach((item) => noteAction(item, action, more));
      if (location.hash === "#/create/recent" && !document.getElementById("sheet")) route();
    };
    bus.on("flow:admitted", ({ items, action }) => noted(items, action));
    bus.on("flow:waiting", ({ items, action, record, reason, request }) =>
      noted(items, action, { ...(reason ? { reason } : { sending: true, record }), ...(request && { request }) }));
    bus.on("outbox:sent", (entry, state) => entry.action && state !== "refused" && noteAction(entry, entry.action));
    bus.on("catalog:changed", (name) => {
      if (name === "packs" && ["#/create", "#/create/packs"].includes(location.hash)) route();
    });
  },
};

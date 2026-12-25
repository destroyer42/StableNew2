// MOTION-SCENE on the phone: "Save this movement" on a clip (under More, and on its Continue sheet) keeps the movement
// of the clip's whole row on the PC; Create > "Use a movement" runs a saved one with a new picture. Everything waits for
// the PC's "motion_scenes" section: with none (an older PC or gateway) nothing is offered and the screens are as before.

import { refreshSection } from "../../core/catalog.js";
import { route } from "../../core/router.js";
import { canQueue, loadScopes } from "../../core/session.js";
import { ID, NAME } from "./model.js";
import { saveButton } from "./save.js";
import { showPictures, showScenes, useCard } from "./use.js";

async function sync() {
  await loadScopes();
  if (canQueue()) await refreshSection(NAME);
}

export default {
  id: "motionscene",
  order: 85, // after Models (79) and the rows up to 84; its Create card has its own place
  serves: ["item.tools@continue", "item.tools@storyboard"],
  routes: [
    { pattern: "#/create/scenes", tab: "create", render: (params, view) => showScenes(view), back: () => "#/create" },
    {
      pattern: "#/create/scene/:id",
      tab: "create",
      accepts: ({ id }) => ID.test(id),
      render: ({ id }, view) => showPictures(id, view),
      refresh: () => false, // the pictures on screen stay as they are
      back: () => "#/create/scenes",
    },
  ],
  start({ bus, slots }) {
    slots.contribute("item.tools", saveButton);
    slots.contribute("create.cards", useCard);
    slots.contribute("home.prepare", () => void sync());
    bus.on("app:started", sync);
    bus.on("app:refresh", sync);
    bus.on("catalog:changed", (name) => {
      if (name === NAME && ["#/create", "#/create/scenes"].includes(location.hash)) route();
    });
  },
};

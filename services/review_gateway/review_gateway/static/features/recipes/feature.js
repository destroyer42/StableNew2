// PHONE-CONTROL P5 (CTL-RECIPES): save a form's settings under a name and use them again. More › Recipes lists,
// renames and deletes them; every settings form gets "Recipes" and "Save as recipe" ("form.tools"). The recipes are
// the PC's ("recipes" catalog section); until the PC has published them a form shows Save as recipe only.

import { route } from "../../core/router.js";
import { canQueue, loadScopes } from "../../core/session.js";
import { sync } from "./book.js";
import { moreRow, showList, showRecipe } from "./list.js";
import { formTools } from "./tools.js";

// More › Recipes is drawn again when the PC's recipes change (a rename or delete there lists the PC's answer once the
// PC sends it), unless a rename or delete is being asked on it.
function changed(name) {
  if (name !== "recipes" || !location.hash.startsWith("#/recipes")) return;
  if (document.querySelector(".recipe-ask > *")) return;
  route();
}

async function refresh() {
  await loadScopes();
  if (canQueue()) await sync();
}

export default {
  id: "recipes",
  order: 72,
  routes: [
    { pattern: "#/recipes", tab: "more", render: showList, back: () => "#/more" },
    { pattern: "#/recipes/:id", tab: "more", render: showRecipe, back: () => "#/recipes" },
  ],
  start({ bus, slots }) {
    slots.contribute("more.rows", moreRow);
    slots.contribute("form.tools", formTools);
    // Home is the first screen after pairing, when app:started has already passed. Nothing waits for the answer.
    slots.contribute("home.prepare", () => void refresh());
    bus.on("app:started", refresh);
    bus.on("app:refresh", refresh);
    bus.on("catalog:changed", changed);
  },
};

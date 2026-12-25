// PHONE-CONTROL P5 (CTL-RECIPES): save a form's settings under a name and use them again. More › Recipes lists them,
// and (RECIPES-2) makes, edits, copies, deletes and orders them; every settings form gets "Recipes" and "Save as recipe" ("form.tools"). The recipes are
// the PC's ("recipes" catalog section); until the PC has published them a form shows Save as recipe only.

import { route } from "../../core/router.js";
import { t } from "../../core/labels.js";
import { canQueue } from "../../core/session.js";
import { allRecipes, editable, isRecipeList } from "./book.js";
import { moreRow, showCopy, showList, showNew, showRecipe } from "./list.js";
import { formTools, infoRecipe } from "./tools.js";

// A recipe opened before its added text and LoRAs were on this phone: its page has no such part yet.
const lacksExtras = (name) =>
  name === "recipe_extras" && /^#\/recipes\/[^/]+$/.test(location.hash) && !document.querySelector(".recipe-extras textarea");

// More › Recipes is drawn again when the PC's recipes change (a save or delete there lists the PC's answer once the
// PC sends it), unless that would lose what the owner is doing: an editor, a question to the PC, an unsaved order.
function changed(name) {
  if (!isRecipeList(name) && !lacksExtras(name)) return;
  if (!location.hash.startsWith("#/recipes")) return;
  if (document.querySelector(".recipe-editor, .recipe-ask > *, .recipe-order-save:not([hidden])")) return;
  route();
}

function createCard() {
  return {
    id: "recipes",
    order: 72,
    hook: "create.recipes",
    title: editable() && allRecipes().length ? `${t("create.recipes.title")} (${allRecipes().length})` : t("create.recipes.title"),
    summary: t("create.recipes.summary"),
    reason: !canQueue() ? t("create.needs_queue") : editable() ? "" : t("create.recipes.off"),
    open: () => (location.hash = "#/recipes"),
  };
}

export default {
  id: "recipes",
  order: 72,
  sections: ["recipes/*", "recipe_forms", "recipe_extras"],
  serves: ["form.tools@item", "form.tools@batch", "form.tools@pack"],
  routes: [
    // Opened from More or from Create: the tab and the list's Back stay with the one it was opened from.
    { pattern: "#/recipes", tab: "more", follows: true, returns: true, render: showList, back: () => "#/more" },
    { pattern: "#/recipes/:id", tab: "more", follows: true, render: showRecipe, back: () => "#/recipes" },
    { pattern: "#/recipes/new/:target", tab: "more", follows: true, render: showNew, back: () => "#/recipes" },
    { pattern: "#/recipes/:id/copy", tab: "more", follows: true, render: showCopy, back: (p) => `#/recipes/${encodeURIComponent(p.id)}` },
  ],
  start({ bus, slots }) {
    slots.contribute("more.rows", () => ({ group: "improve", row: moreRow() }));
    // RECIPES-3 RC-4: the Create tab opens the same list, once the PC has sent its recipes (an older PC sends none).
    slots.contribute("create.cards", createCard);
    slots.contribute("form.tools", formTools);
    slots.contribute("info.recipe", infoRecipe); // MORE-INFO-2
    bus.on("catalog:changed", changed);
  },
};

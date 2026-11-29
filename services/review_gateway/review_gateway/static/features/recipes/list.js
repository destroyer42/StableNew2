// More › Recipes: the PC's recipes, one screen each, with Rename and Delete (PHONE-CONTROL 6, screen S7). A recipe is
// used from a settings form ("Recipes" under it); this screen says where.

import { el, show } from "../../core/dom.js";
import { route } from "../../core/router.js";
import { canQueue, loadScopes } from "../../core/session.js";
import { FORMS, allRecipes, askPc, forLine, recipeById, sync, valuesLine } from "./book.js";

export function moreRow() {
  if (!canQueue()) return null;
  const count = allRecipes().length;
  return el("button", {
    type: "button",
    class: "wide",
    text: count ? `Recipes (${count})` : "Recipes",
    onclick: () => (location.hash = "#/recipes"),
  });
}

const row = (recipe) =>
  el("button", { type: "button", class: "run recipe-row", onclick: () => (location.hash = `#/recipes/${encodeURIComponent(recipe.id)}`) }, [
    el("h2", { text: recipe.name }),
    el("p", { class: "muted", text: forLine(recipe) }),
    el("p", { class: "recipe-values", text: valuesLine(recipe.target, recipe.values) || "No values" }),
  ]);

export async function showList(params, view) {
  await loadScopes();
  await sync();
  if (!view.alive()) return;
  const found = allRecipes();
  const images = found.filter((recipe) => recipe.kind !== "clip");
  const clips = found.filter((recipe) => recipe.kind === "clip");
  const group = (title, list) =>
    list.length ? [el("h2", { class: "recipe-heading", text: title }), ...list.map(row)] : [];
  show(
    "Recipes",
    true,
    found.length
      ? el("p", { class: "muted", text: "Use one from a settings form: open Adjust settings, then Recipes." })
      : el("p", {
          class: "muted",
          text: "No recipes yet. Under any settings form, Save as recipe keeps those settings on the PC.",
        }),
    ...group("Pictures", images),
    ...group("Clips", clips),
  );
}

function renamer(recipe, place) {
  const name = el("input", { type: "text", "aria-label": "New name", maxlength: "60", value: recipe.name, autocomplete: "off" });
  const ask = el("div", {});
  const send = () => {
    const named = name.value.replace(/[\u0000-\u001f\u007f]+/g, " ").replace(/\s+/g, " ").trim();
    if (!named || /[\\/]/.test(named) || named === recipe.name) return;
    askPc(ask, {
      control: "recipe_save",
      target: { recipe: recipe.id },
      params: { name: named, for: recipe.target, values: {} },
      confirmText: "Rename",
      done: () => route(), // the screen again, with the PC's new name
    });
  };
  place.replaceChildren(name, el("div", { class: "sheet-actions" }, [el("button", { type: "button", class: "primary", text: "Check on the PC", onclick: send })]), ask);
}

function deleter(recipe, place) {
  askPc(place, {
    control: "recipe_delete",
    target: { recipe: recipe.id },
    params: {},
    confirmText: "Delete",
    done: () => (location.hash = "#/recipes"),
  });
}

export async function showRecipe(params, view) {
  await loadScopes();
  await sync();
  if (!view.alive()) return;
  const recipe = recipeById(params.id);
  if (!recipe) {
    show("Recipe", true, el("p", { class: "muted", text: "This recipe is no longer on the PC." }));
    return;
  }
  const place = el("div", { class: "recipe-ask" });
  const values = Object.entries(recipe.values || {});
  const may = canQueue();
  show(
    recipe.name,
    true,
    el("p", { class: "muted", text: forLine(recipe) }),
    el("p", { text: `Fills: ${recipe.applies.map((target) => FORMS[target] || target).join(", ")}.` }),
    ...values.map(([key]) => el("p", { class: "recipe-value", text: valuesLine(recipe.target, { [key]: recipe.values[key] }) })),
    values.length ? null : el("p", { class: "muted", text: "It holds no values." }),
    el("p", { class: "muted", text: `Revision ${recipe.revision}${recipe.updated_at ? `, saved ${recipe.updated_at.slice(0, 10)}` : ""}.` }),
    may
      ? el("div", { class: "tools" }, [
          el("button", { type: "button", class: "grow", text: "Rename", onclick: () => renamer(recipe, place) }),
          el("button", { type: "button", class: "grow", text: "Delete", onclick: () => deleter(recipe, place) }),
        ])
      : null,
    place,
  );
}

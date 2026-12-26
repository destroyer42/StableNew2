// What a picture recipe adds whenever its model runs (MODEL-RECIPE-EXTRAS-PHONE): text for the prompt and the negative
// prompt, and LoRAs with a strength; and whether it is its model's favorite, the only recipe that adds them. They come
// from the PC's "recipe_extras" section; an older PC or gateway has none, and then this part is not drawn.

import { section } from "../../core/catalog.js";
import { helped } from "../../core/controls.js";
import { el } from "../../core/dom.js";
import { dropDraft, keepText } from "../../core/drafts.js";
import { checkButton } from "../../core/flow.js";
import { searchBox, showNames } from "../../core/lorapicker.js";
import { route } from "../../core/router.js";
import { askPc, extrasShown, sync } from "./book.js";

const MAX_LORAS = 10;
const MAX_TEXT = 4000;
const LOOK_MS = 500;
const LOOKS = 90; // 45 s
const tidy = (value) => value.replace(/[\u0000-\u001f\u007f]+/g, " ").replace(/\s+/g, " ").trim();

function words(label, value, hook) {
  const input = el("textarea", { "aria-label": label, hook, class: "recipe-words", rows: "2", maxlength: String(MAX_TEXT), placeholder: "Nothing added", autocomplete: "off" });
  input.value = value;
  return { input, node: el("div", { class: "setting" }, [el("span", { class: "setting-name", text: label }), input]) };
}

// After a save, the recipe's screen again once the PC's list shows what was written (book.js asks for it).
async function redraw(place, result) {
  place.replaceChildren(el("p", { class: "muted", role: "status", text: "Saved. The PC's list updates shortly." }));
  for (let looked = 0; looked < LOOKS && place.isConnected; looked += 1) {
    if (extrasShown(result)) return route();
    await new Promise((resolve) => setTimeout(resolve, LOOK_MS));
  }
}

// ``blocked()`` says why nothing can be saved now ("" when it can); ``saving(now)`` is told when a save is on its way.
// The part's ``node``, and ``changed()``: whether it holds unsaved edits. Null when there is nothing to show.
export function extrasPart(recipe, { blocked = () => "", saving = () => {} } = {}) {
  const body = section("recipe_extras")?.body;
  if (!body || recipe.kind !== "image") return null;
  const title = el("h3", { text: "Added text and LoRAs" });
  const held = body.recipes[recipe.id];
  if (!held) {
    const text = "Not on this phone. Change these on the PC.";
    return { node: el("section", { class: "recipe-extras" }, [title, el("p", { class: "muted", text })]), changed: () => false };
  }
  const model = body.models[held.model];
  const place = el("div", { class: "recipe-ask", hook: "recipes.extras_ask" });
  const problem = el("p", { class: "error", role: "alert", hook: "recipes.extras_problem" });
  const positive = words("Added to the prompt", held.positive, "recipes.extras_positive");
  const negative = words("Added to the negative prompt", held.negative, "recipes.extras_negative");
  const rows = el("div", { class: "recipe-loras" });
  const picked = held.loras.map((lora) => ({ ...lora }));
  let choosing = null; // the LoRA whose list of names is open
  const more = el("button", {
    type: "button",
    text: "Add a LoRA",
    hook: "recipes.extras_add",
    onclick: () => {
      choosing = { name: "", strength: 1 };
      picked.push(choosing);
      draw();
    },
  });

  // The names a LoRA can be changed to: what fits the model and is not in the recipe yet.
  function chooser(lora) {
    const taken = new Set(picked.map((other) => other.name.toLowerCase()));
    const names = model.loras.filter((name) => !taken.has(name.toLowerCase()));
    if (!names.length) return el("p", { class: "muted", text: "There is no other LoRA to pick for this model." });
    const list = el("div", { class: "lora-list", hook: "lora.list" });
    const show = () =>
      showNames(list, names, find.value, (name) => {
        lora.name = name;
        choosing = null;
        draw();
      });
    const find = searchBox(show);
    show();
    return el("div", { class: "lora-picker" }, [find, list]);
  }
  function row(lora, at) {
    const open = lora === choosing;
    const name = el("button", {
      type: "button",
      class: "recipe-lora-name",
      text: lora.name || "Pick a LoRA",
      "aria-label": `LoRA ${at + 1}: ${lora.name || "pick one"}`,
      "aria-expanded": String(open),
      hook: "recipes.extras_lora",
      onclick: () => {
        choosing = open ? null : lora;
        draw();
      },
    });
    const strength = el("input", { type: "number", inputmode: "decimal", step: "0.05", min: "-5", max: "5", "aria-label": `Strength of LoRA ${at + 1}`, hook: "recipes.extras_strength", value: String(lora.strength) });
    strength.addEventListener("input", () => (lora.strength = strength.value.trim() === "" ? NaN : Number(strength.value)));
    const drop = el("button", {
      type: "button",
      text: "Remove",
      "aria-label": `Remove LoRA ${at + 1}`,
      hook: "recipes.extras_remove",
      onclick: () => {
        picked.splice(at, 1);
        draw();
      },
    });
    const help = (node, id) => (at ? node : helped(node, id)); // one button for the list, not one a row
    return el("div", {}, [
      el("div", { class: "tools" }, [help(name, "prompts.recipe.extra_lora")]),
      open ? chooser(lora) : null,
      el("div", { class: "tools" }, [help(strength, "prompts.lora_strength"), drop]),
    ].filter(Boolean));
  }
  function draw() {
    rows.replaceChildren(...picked.map(row));
    more.hidden = picked.length >= MAX_LORAS || !model.takes_loras;
  }
  draw();

  const read = () => ({ positive: tidy(positive.input.value), negative: tidy(negative.input.value), loras: picked.filter((lora) => lora.name) });
  const opened = JSON.stringify(read());
  const draft = `recipe-extras:${recipe.id}@${held.revision}`;
  const typed = keepText(draft, { positive: positive.input, negative: negative.input });
  const changed = () => JSON.stringify(read()) !== opened;
  const ask = (params, confirmText) => {
    problem.textContent = blocked();
    if (problem.textContent) return;
    askPc(place, {
      control: "recipe_extras",
      target: { recipe: recipe.id },
      params: { revision: held.revision, ...params },
      confirmText,
      confirming: () => saving(true),
      refused: (code) => {
        saving(false);
        if (code !== "settings_stale") return null;
        const load = async () => {
          await sync(true);
          route();
        };
        return [el("button", { type: "button", class: "grow", text: "Load theirs", onclick: load })];
      },
      done: (result) => (dropDraft(draft), void redraw(place, result)),
    });
  };
  const send = () => {
    const found = read();
    problem.textContent = found.loras.some((lora) => !Number.isFinite(lora.strength) || Math.abs(lora.strength) > 5) ? "A LoRA's strength is a number from -5 to 5." : "";
    if (problem.textContent) return;
    ask(found, "Save text and LoRAs");
  };
  const favorite = el("button", {
    type: "button",
    text: held.favorite ? "Stop using as favorite" : "Make it the favorite",
    hook: "recipes.extras_favorite",
    onclick: () => {
      if (changed()) problem.textContent = "Save the text and LoRAs first, or put them back.";
      else ask({ favorite: !held.favorite }, held.favorite ? "Stop using as favorite" : "Make it the favorite");
    },
  });
  const node = el(
    "section",
    { class: "recipe-extras" },
    [
      title,
      el("p", {
        class: "muted",
        hook: "recipes.extras_about",
        text: held.favorite
          ? "This is the model's favorite recipe: what is here is added whenever the model runs."
          : "Not the model's favorite. Only the favorite recipe adds its text and LoRAs.",
      }),
      el("div", { class: "tools" }, [helped(favorite, "prompts.recipe.favorite")]),
      ...model.notes.map((text) => el("p", { class: "muted", text })),
      typed.line,
      positive.node,
      model.takes_negative || held.negative ? negative.node : null,
      rows,
      more,
      model.takes_loras && model.not_listed ? el("p", { class: "muted", text: `${model.not_listed} more not shown: they do not fit this model, or there was no room.` }) : null,
      problem,
      checkButton(send),
      place,
    ].filter(Boolean),
  );
  return { node, changed };
}

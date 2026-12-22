// What a picture recipe adds whenever its model runs (MODEL-RECIPE-EXTRAS-PHONE): text for the prompt and the negative
// prompt, and LoRAs with a strength; and whether it is its model's favorite, the only recipe that adds them. They come
// from the PC's "recipe_extras" section; an older PC or gateway has none, and then this part is not drawn.

import { section } from "../../core/catalog.js";
import { el } from "../../core/dom.js";
import { checkButton } from "../../core/flow.js";
import { askPc } from "./book.js";

const MAX_LORAS = 10;
const MAX_TEXT = 4000;
const tidy = (value) => value.replace(/[\u0000-\u001f\u007f]+/g, " ").replace(/\s+/g, " ").trim();

function words(label, value) {
  const input = el("textarea", { "aria-label": label, class: "recipe-words", rows: "2", maxlength: String(MAX_TEXT), placeholder: "Nothing added", autocomplete: "off" });
  input.value = value;
  return { input, node: el("div", { class: "setting" }, [el("span", { class: "setting-name", text: label }), input]) };
}

// ``saved(recipe)`` is called with the recipe's id and new revision once the PC has it. Null when there is nothing to show.
export function extrasPart(recipe, saved) {
  const body = section("recipe_extras")?.body;
  if (!body || recipe.kind !== "image") return null;
  const title = el("h3", { text: "Added text and LoRAs" });
  const held = body.recipes[recipe.id];
  if (!held) return el("section", { class: "recipe-extras" }, [title, el("p", { class: "muted", text: "Not on this phone. Change these on the PC." })]);
  const model = body.models[held.model];
  const place = el("div", { class: "recipe-ask" });
  const problem = el("p", { class: "error", role: "alert" });
  const positive = words("Added to the prompt", held.positive);
  const negative = words("Added to the negative prompt", held.negative);
  const rows = el("div", { class: "recipe-loras" });
  const picked = held.loras.map((lora) => ({ ...lora }));
  const more = el("button", {
    type: "button",
    text: "Add a LoRA",
    onclick: () => {
      picked.push({ name: "", strength: 1 });
      draw();
    },
  });

  function row(lora, at) {
    const names = lora.name && !model.loras.includes(lora.name) ? [lora.name, ...model.loras] : model.loras;
    const name = el("select", { "aria-label": `LoRA ${at + 1}` }, ["", ...names].map((value) => el("option", { value, text: value || "Pick a LoRA" })));
    name.value = lora.name;
    name.addEventListener("change", () => (lora.name = name.value));
    const strength = el("input", { type: "number", inputmode: "decimal", step: "0.05", min: "-5", max: "5", "aria-label": `Strength of LoRA ${at + 1}`, value: String(lora.strength) });
    strength.addEventListener("input", () => (lora.strength = strength.value.trim() === "" ? NaN : Number(strength.value)));
    const drop = el("button", {
      type: "button",
      text: "Remove",
      "aria-label": `Remove LoRA ${at + 1}`,
      onclick: () => {
        picked.splice(at, 1);
        draw();
      },
    });
    return el("div", { class: "tools" }, [name, strength, drop]);
  }
  function draw() {
    rows.replaceChildren(...picked.map(row));
    more.hidden = picked.length >= MAX_LORAS || !model.takes_loras;
  }
  draw();

  const ask = (params, confirmText) =>
    askPc(place, {
      control: "recipe_extras",
      target: { recipe: recipe.id },
      params: { revision: held.revision, ...params },
      confirmText,
      done: (result) => {
        place.replaceChildren(el("p", { class: "muted", role: "status", text: "Saved. The PC's list updates shortly." }));
        saved(result.recipe);
      },
    });
  const send = () => {
    const loras = picked.filter((lora) => lora.name);
    problem.textContent = loras.some((lora) => !Number.isFinite(lora.strength) || Math.abs(lora.strength) > 5) ? "A LoRA's strength is a number from -5 to 5." : "";
    if (problem.textContent) return;
    ask({ positive: tidy(positive.input.value), negative: tidy(negative.input.value), loras }, "Save text and LoRAs");
  };
  const favorite = el("button", {
    type: "button",
    text: held.favorite ? "Stop using as favorite" : "Make it the favorite",
    onclick: () => ask({ favorite: !held.favorite }, held.favorite ? "Stop using as favorite" : "Make it the favorite"),
  });
  return el(
    "section",
    { class: "recipe-extras" },
    [
      title,
      el("p", {
        class: "muted",
        text: held.favorite
          ? "This is the model's favorite recipe: what is here is added whenever the model runs."
          : "Not the model's favorite. Only the favorite recipe adds its text and LoRAs.",
      }),
      el("div", { class: "tools" }, [favorite]),
      ...model.notes.map((text) => el("p", { class: "muted", text })),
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
}

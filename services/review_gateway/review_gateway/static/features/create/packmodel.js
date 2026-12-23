// PMF-2: a pack run's settings as the chosen model uses them, and the lines that say which it does not.

import { section } from "../../core/catalog.js";
import { el } from "../../core/dom.js";

const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;

// PMF-2: the run settings the chosen model uses (section pack_settings, from the PC's model policy). Hidden ones stay
// in the screen's values and are never sent; switching model and back shows them again as they were. No section, an
// older one or "Not identified": the whole list, as before.
export function modelSettings(descriptors, body, model) {
  const entry = descriptors && body?.settings_version === descriptors.settings_version ? body.models?.[model] : null;
  if (!entry) return { descriptors, entry: null, hidden: new Set() };
  const hidden = new Set(entry.hidden);
  const ids = new Set(entry.checkpoints || []);
  const settings = descriptors.settings
    .filter((spec) => !hidden.has(spec.key))
    .map((spec) => (spec.key === "model" && ids.size ? { ...spec, choices: (spec.choices || []).filter((choice) => ids.has(choice.id ?? choice)) } : spec));
  return { descriptors: { ...descriptors, settings }, entry, hidden, ids };
}
// QWEN20-STEPS-CHOICE: for a checkpoint that offers them, Steps is a choice (fast or best) instead of a number. The run's
// checkpoint is the one picked here, else the PC's own. A count that is neither (a recipe's) stays listed and kept.
export const stepsApply = (known, values) => {
  return Boolean(known && (values?.model ? known.checkpoints.includes(values.model) : known.current) && known.options.length);
};
export function withStepChoices(fit, all, known, values) {
  if (!stepsApply(known, values)) return fit;
  const choices = known.options.map(({ value, label }) => ({ id: value, label }));
  const own = values?.steps;
  if (own !== undefined && !choices.some((choice) => choice.id === own)) choices.push({ id: own, label: `${own} steps` });
  const spec = { key: "steps", label: "Steps", kind: "choice", choices };
  const keys = new Set([...(fit.descriptors?.settings || []).map((item) => item.key), "steps"]);
  const settings = (all?.settings || [])
    .filter((item) => keys.has(item.key))
    .map((item) => (item.key === "steps" ? spec : fit.descriptors.settings.find((shown) => shown.key === item.key)));
  const hidden = new Set([...fit.hidden].filter((key) => key !== "steps"));
  const entry = fit.entry && { ...fit.entry, fixed: fit.entry.fixed.filter((item) => item.key !== "steps") };
  return { ...fit, entry, hidden, descriptors: { ...fit.descriptors, settings } };
}
// The run screen's settings for the picked model and checkpoint; ``stepsChanged`` says Steps must be drawn anew.
export function runFit(all, model, values) {
  const body = section("pack_settings")?.body;
  const known = section("step_choices")?.body;
  const family = modelSettings(all, body, model);
  const drawn = stepsApply(known, values);
  return { fit: all ? withStepChoices(family, all, known, values) : family, stepsChanged: (now) => stepsApply(known, now) !== drawn };
}
// Saved values the chosen model does not use: hidden settings, and a checkpoint of another family.
export function keptValues(values, fit) {
  const kept = {};
  for (const [key, value] of Object.entries(values || {})) {
    if (fit.hidden.has(key) || (key === "model" && fit.ids?.size && !fit.ids.has(value))) kept[key] = value;
  }
  return kept;
}
const shownValue = (all, key, value) => {
  const choice = (all?.settings || []).find((spec) => spec.key === key)?.choices?.find((found) => (found.id ?? found) === value);
  return String(choice?.label ?? choice ?? value);
};
export function modelLines(all, fit, kept) {
  if (!fit.entry) return [];
  const labels = Object.fromEntries((all?.settings || []).map((spec) => [spec.key, spec.label]));
  const fixed = fit.entry.fixed.map((item) => `${item.label} ${item.value}`).join(", ");
  const unused = [...new Set([...fit.hidden, ...Object.keys(kept)])];
  const count = unused.length;
  return [
    el("p", { class: "muted", hook: "create.pack_model" }, [
      el("span", { text: `Model ${fit.entry.label} ` }),
      el("a", { href: "#/create/packs", text: "(change)" }),
    ]),
    fixed ? el("p", { class: "muted", hook: "create.pack_fixed", text: `Fixed: ${fixed}` }) : null,
    count
      ? el("details", { class: "pack-unused", hook: "create.pack_unused" }, [
          el("summary", { text: `${plural(count, "setting")} do${count === 1 ? "es" : ""} not apply to this model` }),
          ...unused.map((key) => el("p", { class: "muted", text: key in kept ? `${labels[key] || key}: ${shownValue(all, key, kept[key])}, kept for another model` : labels[key] || key })),
        ])
      : null,
  ];
}

// MODEL-RECIPE-EXTRAS-PHONE: the run's own on/off for what the model's favorite recipe adds (it starts as the PC's).
export function extrasSwitch(state) {
  const known = section("recipe_extras")?.body;
  if (!known) return null;
  const box = el("input", { type: "checkbox", hook: "create.extras" });
  box.checked = state.extrasShown = state.extras ?? known.on; // what is on screen is what is sent
  box.addEventListener("change", () => (state.extras = state.extrasShown = box.checked));
  return el("label", { class: "setting" }, [el("span", { class: "setting-name", text: "Add the model recipe's text and LoRAs" }), box]);
}

// The pack's slots as the PC published them on its first page; none from an older PC or gateway.
export const metaOf = (pack) => {
  const body = section(`pack/${pack.id}`)?.body;
  return body?.digest === pack.digest && body.slots ? body : null;
};

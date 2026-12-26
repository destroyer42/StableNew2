// RECIPES-3 RC-4: what applying a recipe to a clip sheet did, said in the desktop's words (src/video/clip_recipe_apply.py).
// The rule is the desktop's: set what the recipe holds and this form can use, leave everything else, and name what was
// not applied. Pure: no page, so the rule can be run under Node.

const LABELS = {
  workflow_id: "Engine",
  duration_seconds: "Length",
  preset: "Motion preset",
  motion: "Motion words",
  prompt: "Prompt",
  negative: "Negative prompt",
  seed: "Seed",
  smooth: "Smooth playback",
  frame: "Start from",
  more_motion: "More motion",
  less_motion: "Less motion",
  helpers: "Helper LoRAs",
  ltx_lora: "LTX LoRA",
  ltx_lora_strength: "LTX LoRA strength",
  camera_move: "Camera move",
  camera_distance: "How far",
  camera_speed: "How fast",
};
const HELPER = /^helper_(\d+)(?:_(?:high|low))?$/;
export const NO_FIELD = "this form has no such setting";

export const isHelperKey = (key) => HELPER.test(key);
const labelOf = (key) => LABELS[key] || key.replace(/_/g, " ");

export const seconds = (value) => `${Number(value).toFixed(1)} s`;
export const cut = (text, limit) => (text.length > limit ? [text.slice(0, limit).trimEnd(), `cut to ${limit} characters`] : [text, ""]);

// The index of the value nearest ``wanted`` among ``values`` (-1 when there are none).
export function nearest(values, wanted) {
  let best = -1;
  values.forEach((value, index) => {
    if (best < 0 || Math.abs(value - wanted) < Math.abs(values[best] - wanted)) best = index;
  });
  return best;
}

// One report per apply. ``fill`` and ``skip`` take the recipe key; a key neither named is "no such setting".
export function applyReport(name = "") {
  const filled = [];
  const skipped = [];
  const handled = new Set();
  const report = {
    name,
    filled,
    skipped,
    fill(key, shown = "", note = "") {
      handled.add(key);
      filled.push({ key, label: labelOf(key), detail: [shown, note].filter(Boolean).join("; ") });
    },
    skip(key, reason) {
      handled.add(key);
      skipped.push({ key, label: labelOf(key), reason });
    },
    // A recipe key the form never looked at (one that left the form, or has no control here); helpers are the picker's.
    rest(wanted) {
      for (const key of Object.keys(wanted)) if (!handled.has(key) && !isHelperKey(key)) report.skip(key, NO_FIELD);
    },
    // The helper picker's answer: {filled, skipped: [{key, label, reason}]}.
    helpers(found) {
      if (found.filled) report.fill("helpers", "");
      for (const item of found.skipped) {
        handled.add(item.key);
        skipped.push({ key: item.key, label: item.label, reason: item.reason });
      }
    },
  };
  return report;
}

// *Filled from “Rain walk”: prompt, motion words, length (5.1 s). Left out: start from (this form has none).*
export function summary({ name, filled, skipped }) {
  const parts = filled.map((item) => item.label.toLowerCase() + (item.detail ? ` (${item.detail})` : ""));
  let text = parts.length ? `Filled from “${name}”: ${parts.join(", ")}.` : `Nothing was filled from “${name}”.`;
  if (skipped.length) text += ` Left out: ${skipped.map((item) => `${item.label.toLowerCase()} (${item.reason})`).join("; ")}.`;
  return text;
}

// One line per value, for the Details: [{key, state: "filled" | "skipped", text}].
export function details({ filled, skipped }) {
  return [
    ...filled.map((item) => ({ key: item.key, state: "filled", text: item.detail ? `${item.label}: ${item.detail}` : `${item.label}: filled.` })),
    ...skipped.map((item) => ({ key: item.key, state: "skipped", text: `Left out, ${item.label}: ${item.reason}` })),
  ];
}

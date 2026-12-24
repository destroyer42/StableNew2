// The clip sheets' controls. Each reads as the PC's setting keys; a control left alone reads as nothing.

import { recipesEditable, section } from "../../core/catalog.js";
import { helped } from "../../core/controls.js";
import { el } from "../../core/dom.js";

export const NOTHING = ""; // "as the PC has it"
// The oldest version of the clip sets these keys are from (the PC is at 2 since RECIPES-3 RC-4, which only added a
// recipe key): a PC accepts a phone's older set, so every request keeps saying 1 and an older PC is not told more.
export const SETTINGS_VERSION = 1;
export const SHORT = [["2", "2 s"], ["3", "3 s"], ["5", "5 s"]]; // lengths offered without the PC's engine

export const field = (label, ...parts) =>
  el("div", { class: "setting" }, [el("span", { class: "setting-name", text: label }), ...parts]);

export const selectBox = (label, options) =>
  el("select", { "aria-label": label }, options.map(([value, text]) => el("option", { value, text })));

// One line of plain text: the PC refuses control characters, so they never leave the phone.
export const cleanLine = (value) => value.replace(/[\u0000-\u001f\u007f]+/g, " ").trim();

// The longest motion words Make Video, Again and Continue take (the PC's MOTION_PHRASE_MAX).
export const MOTION_MAX = 1000;

// Counted the way the PC counts it: one line of plain text.
export const wordCount = (input) => cleanLine(input.value).length;

// ``warn``: no silent cut at the limit. A text over it is said, with its length, under the box; ``problem()`` names it.
export const wordsInput = (label, placeholder, max, long = false, warn = false) => {
  const input = el(long ? "textarea" : "input", { "aria-label": label, placeholder, autocomplete: "off" });
  if (!warn) input.maxLength = max;
  if (long) input.rows = 3;
  if (warn) {
    const note = el("p", { class: "muted", role: "status", hook: "clips.too-long" });
    note.hidden = true;
    const show = () => {
      const size = wordCount(input);
      note.hidden = size <= max;
      note.textContent = size > max ? `${label}: ${size} characters, ${size - max} over the ${max} limit. Shorten it; nothing is cut for you.` : "";
      if (!note.parentNode && input.parentNode) input.after(note);
    };
    input.addEventListener("input", show);
    input.problem = () => (wordCount(input) > max ? `${label} is ${wordCount(input)} characters; the limit is ${max}. Shorten it.` : "");
    input.recount = show;
  }
  return input;
};

// A form's settings with any text over its limit left out, so a recipe never keeps cut text.
export const withoutOver = (settings, ...boxes) => {
  const kept = { ...settings };
  for (const [key, box] of boxes) if (box.problem?.()) delete kept[key];
  return kept;
};

// One of several, as buttons: [[value, text]]. ``value()`` is the chosen one.
export function chipRow(label, changed) {
  const node = el("div", { class: "clip-chips", role: "group", "aria-label": label });
  let chosen = NOTHING;
  let buttons = [];
  let drawn = [];
  const mark = () => {
    for (const [value, button] of buttons) button.setAttribute("aria-pressed", String(value === chosen));
  };
  const fill = (options) => {
    drawn = [...options];
    buttons = options.map(([value, text]) => [
      value,
      el("button", {
        type: "button",
        text,
        onclick: () => {
          chosen = value;
          mark();
          changed();
        },
      }),
    ]);
    if (!options.some(([value]) => value === chosen)) chosen = options.length ? options[0][0] : NOTHING;
    node.replaceChildren(...buttons.map(([, button]) => button));
    mark();
  };
  // P5: a recipe chooses one of the options drawn (a value not among them is left alone); true when it was.
  const set = (value) => {
    if (!buttons.some(([option]) => option === value)) return false;
    chosen = value;
    mark();
    return true;
  };
  // RC-4: a length the recipe holds that is not one of the chips becomes one more chip, chosen.
  const add = (value, text) => {
    if (set(value)) return;
    fill([...drawn, [value, text]]);
    set(value);
  };
  return { node, fill, value: () => chosen, set, add };
}

export function tickBox(text) {
  const input = el("input", { type: "checkbox", "aria-label": text });
  const node = el("label", { class: "setting clip-tick" }, [input, el("span", { text })]);
  return { node, input };
}

// New, the same (``same``), or a number. Reads undefined for New, which is what the PC does anyway.
export function seedControl(label, same, changed) {
  const mode = selectBox(label, [["new", "New"], ...(same ? [["same", "Same as this clip"]] : []), ["number", "Number"]]);
  const number = el("input", { type: "number", inputmode: "numeric", min: "0", step: "1", "aria-label": `${label} number` });
  number.hidden = true;
  mode.addEventListener("change", () => {
    number.hidden = mode.value !== "number";
    changed();
  });
  const read = () => {
    if (mode.value === "same") return "keep";
    const value = Number(number.value);
    return mode.value === "number" && number.value.trim() !== "" && Number.isInteger(value) && value >= 0 ? value : undefined;
  };
  // P5: a recipe's seed: "keep" where the sheet offers it, else a number. RC-4: the answer is ``{shown}`` when it was
  // set and ``{why}`` when it could not be; ``undefined`` when the recipe says nothing.
  const set = (value) => {
    if (value === undefined) return undefined;
    if (value === "keep" && same) mode.value = "same";
    else if (value === "keep") return { why: "there is no earlier clip whose seed to keep" };
    else if (value === "random" || value === -1) mode.value = "new";
    else if (Number.isInteger(value) && value >= 0) {
      mode.value = "number";
      number.value = String(value);
    } else return { why: "not a seed this form can read" };
    number.hidden = mode.value !== "number";
    return { shown: mode.value === "number" ? String(value) : mode.value === "same" ? "the clip's own" : "new" };
  };
  return { nodes: [mode, number], read, set };
}

const randomSeed = () => crypto.getRandomValues(new Uint32Array(1))[0] % 2147483648;

// "Try variations": one setting and its 2 to 4 values. ``choices(key)`` lists [value, text] for a setting with a list;
// "motion" and "prompt" take typed values and "seed" a number of new seeds. ``extra`` (VARY-HELPERS) adds choices of
// its own, listed only while ``offer(true)``.
export function variantPicker(keys, choices, changed, extra = null) {
  const vary = selectBox("Vary", [[NOTHING, "Nothing"], ...keys]);
  const area = el("div", { class: "clip-values", role: "group", "aria-label": "Variations to try" });
  let reader = () => [];
  let sent = null; // the key an extra choice sends
  let offered = false;
  let seen = "";
  const build = () => {
    const key = vary.value;
    const own = extra?.build(key);
    sent = own?.key || null;
    seen = extra?.stamp() || "";
    if (own) {
      area.replaceChildren(...own.nodes);
      reader = own.read;
    } else if (!key) {
      area.replaceChildren();
      reader = () => [];
    } else if (key === "motion" || key === "prompt") {
      const inputs = [1, 2, 3, 4].map((n) => wordsInput(`Variation ${n}`, `Variation ${n}`, 300));
      area.replaceChildren(...inputs);
      reader = () => inputs.map((input) => cleanLine(input.value)).filter(Boolean);
    } else if (key === "seed") {
      const count = selectBox("How many seeds", [["2", "2 seeds"], ["3", "3 seeds"], ["4", "4 seeds"]]);
      area.replaceChildren(count);
      reader = () => Array.from({ length: Number(count.value) }, randomSeed);
    } else {
      const boxes = choices(key).map(([value, text]) => [value, tickBox(text)]);
      area.replaceChildren(...boxes.map(([, box]) => box.node));
      reader = () => boxes.filter(([, box]) => box.input.checked).map(([value]) => value);
    }
    changed();
  };
  vary.addEventListener("change", build);
  vary.dataset.hook = "clips.vary";
  area.addEventListener("input", changed);
  area.addEventListener("change", changed);
  const node = el("details", { class: "clip-variants" }, [el("summary", { text: "Try variations", hook: "clips.variants" }), helped(field("Vary", vary), "video.vary"), area]);
  const offer = (on) => {
    if (!extra || on === offered) return;
    offered = on;
    const kept = vary.value;
    vary.replaceChildren(
      ...[[NOTHING, "Nothing"], ...keys, ...(on ? extra.keys : [])].map(([value, text]) => el("option", { value, text })),
    );
    vary.value = kept;
    if (vary.value !== kept) {
      vary.value = NOTHING;
      build();
    }
  };
  // Draws an extra choice's values again when what they depend on changed.
  const sync = () => {
    if (extra && vary.value === extra.watches && extra.stamp() !== seen) build();
  };
  return { node, key: () => (sent ? sent() : vary.value), values: () => reader(), rebuild: build, offer, sync };
}

// The owner's confirmation (LTX-2.5): the PC's sentence, ticked for this one ask and never remembered. For a batch
// (``count`` > 1) the one tick covers every clip, and the sheet says so beside the sentence (PB-2, OD-B8).
export function confirmation(count = 1) {
  const node = el("div", {});
  let wanted = null; // {version, text}
  let box = null;
  const need = (attest) => {
    if (attest?.version === wanted?.version) return;
    wanted = attest || null;
    box = wanted ? tickBox(wanted.text) : null;
    const all = count > 1 ? [el("p", { class: "muted", text: `One tick for all ${count} clips.` })] : [];
    node.replaceChildren(...(box ? [box.node, ...all] : []));
  };
  return {
    node,
    need,
    // After a refusal that names the sentence (the sheet could not know it), and always unticked again.
    reset: (refused) => {
      if (refused) need({ version: refused.version, text: refused.help });
      if (box) box.input.checked = false;
    },
    settings: () => {
      if (!wanted) return { settings: {} };
      if (!box.input.checked) return { problem: "Tick the confirmation first." };
      return { settings: { licence_attestation: true, attestation_version: wanted.version } };
    },
  };
}

// -- shared by the Make a clip and Again with changes sheets ---------------------------------------------------------

export const MAX_VARIANTS = 4;
// CLIP-LENGTH-COST: about how long the PC takes, when its section says so.
export const withTime = (text, time) => (time ? `${text} · ${time}` : text);
export const engines = () => section("engines")?.body?.engines || [];
// PHONE-HELPERS: absent from an older PC or gateway, and then no sheet offers helpers.
export const helperCatalog = () => section("engines")?.body?.helper_loras;
// VIDEO-LORA-LTX25-PHONE: absent from an older PC or gateway, and then no sheet offers an LTX LoRA.
export const ltxLoraCatalog = () => section("engines")?.body?.ltx_lora;
// VARY-HELPERS: said by the PC on an engine whose helpers it can vary; absent from an older PC.
export const variesHelpers = (engine) => Boolean(engine?.supports?.includes("vary_helpers"));
export const presets = (engine) => [["none", "None"], ...(engine?.motion_presets || []).map((p) => [p.id, p.label])];
export const count = (n) => `${n} clip${n === 1 ? "" : "s"}${n > 1 ? " · one group" : ""} · runs after queued work`;

export const put = (settings, key, value) => {
  if (value !== undefined && value !== "" && value !== false) settings[key] = value;
};

// RECIPES-2: the negative prompt, where the PC takes one; else no box.
// PHONE-NEG-NOTE: the Again and Continue sheets keep each clip's own engine; when every clip runs one that samples at CFG 1
// (the PC says "no_negative" in its supports, as for Make Video) the negative prompt is ignored: said, and nothing else changes.
export const NEGATIVE_NO_EFFECT = "No effect on this engine";
// A clip's ``info.model_name`` is "<workflow id> <version>"; a clip that names no engine is not claimed to ignore it.
const engineOf = (item) => {
  const id = String(item.info?.model_name || "").split(" ")[0];
  return engines().find((engine) => engine.id === id);
};
export const negativeIgnored = (items) =>
  items.length > 0 && items.every((item) => engineOf(item)?.supports?.includes("no_negative"));
// ``chosen``: the engine picked on the sheet ("" keeps each clip's own), which then decides.
export const negativeNote = (items, chosen = "") =>
  (chosen ? engines().find((engine) => engine.id === chosen)?.supports?.includes("no_negative") : negativeIgnored(items)) ? el("p", { class: "muted", role: "status", hook: "clips.negative-no-effect", text: NEGATIVE_NO_EFFECT }) : null;
export const negativeBox = (placeholder) => {
  if (!recipesEditable()) return null;
  const box = wordsInput("Negative prompt", placeholder, 2000, true);
  box.dataset.hook = "clips.negative";
  return box;
};

// A sheet's request: its settings, the confirmation, and the variants asked for (or a problem to say first).
export function ready(settings, tries, attest, ...boxes) {
  const over = boxes.map((box) => box.problem?.()).find(Boolean);
  if (over) return { problem: over };
  const confirmed = attest.settings();
  if (confirmed.problem) return confirmed;
  const key = tries.key();
  const values = tries.values();
  if (key) {
    if (values.length < 2 || values.length > MAX_VARIANTS) return { problem: `Choose 2 to ${MAX_VARIANTS} variations to try.` };
    // VARY-HELPERS: the helper stays when it is the varied one. It says the phone chose the helpers, even "none".
    if (key !== "helper_1") delete settings[key];
  }
  const all = { ...settings, ...confirmed.settings };
  const used = Object.keys(all).length;
  return {
    params: {
      ...(used ? { settings: all, settings_version: SETTINGS_VERSION } : {}),
      ...(key ? { variants: { key, values } } : {}),
    },
  };
}

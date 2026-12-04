// The clip sheets' controls. Each reads as the PC's setting keys; a control left alone reads as nothing.

import { el } from "../../core/dom.js";

export const NOTHING = ""; // "as the PC has it"
export const SETTINGS_VERSION = 1; // the version of the clip sets these keys are from
export const SHORT = [["2", "2 s"], ["3", "3 s"], ["5", "5 s"]]; // lengths offered without the PC's engine

export const field = (label, ...parts) =>
  el("div", { class: "setting" }, [el("span", { class: "setting-name", text: label }), ...parts]);

export const selectBox = (label, options) =>
  el("select", { "aria-label": label }, options.map(([value, text]) => el("option", { value, text })));

// One line of plain text: the PC refuses control characters, so they never leave the phone.
export const cleanLine = (value) => value.replace(/[\u0000-\u001f\u007f]+/g, " ").trim();

export const wordsInput = (label, placeholder, max, long = false) => {
  const input = el(long ? "textarea" : "input", { "aria-label": label, placeholder, maxlength: String(max), autocomplete: "off" });
  if (long) input.rows = 3;
  return input;
};

// One of several, as buttons: [[value, text]]. ``value()`` is the chosen one.
export function chipRow(label, changed) {
  const node = el("div", { class: "clip-chips", role: "group", "aria-label": label });
  let chosen = NOTHING;
  let buttons = [];
  const mark = () => {
    for (const [value, button] of buttons) button.setAttribute("aria-pressed", String(value === chosen));
  };
  const fill = (options) => {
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
  // P5: a recipe chooses one of the options drawn (a value not among them is left alone).
  const set = (value) => {
    if (!buttons.some(([option]) => option === value)) return;
    chosen = value;
    mark();
  };
  return { node, fill, value: () => chosen, set };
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
  // P5: a recipe's seed: "keep" where the sheet offers it, else a number.
  const set = (value) => {
    if (value === "keep" && same) mode.value = "same";
    else if (Number.isInteger(value) && value >= 0) {
      mode.value = "number";
      number.value = String(value);
    } else return;
    number.hidden = mode.value !== "number";
  };
  return { nodes: [mode, number], read, set };
}

const randomSeed = () => crypto.getRandomValues(new Uint32Array(1))[0] % 2147483648;

// "Try variants": one setting and its 2 to 4 values. ``choices(key)`` lists [value, text] for a setting with a list;
// "motion" and "prompt" take typed values and "seed" a number of new seeds.
export function variantPicker(keys, choices, changed) {
  const vary = selectBox("Vary", [[NOTHING, "Nothing"], ...keys]);
  const area = el("div", { class: "clip-values", role: "group", "aria-label": "Values to try" });
  let reader = () => [];
  const build = () => {
    const key = vary.value;
    if (!key) {
      area.replaceChildren();
      reader = () => [];
    } else if (key === "motion" || key === "prompt") {
      const inputs = [1, 2, 3, 4].map((n) => wordsInput(`Value ${n}`, `Value ${n}`, 300));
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
  area.addEventListener("input", changed);
  area.addEventListener("change", changed);
  const node = el("details", { class: "clip-variants" }, [el("summary", { text: "Try variants" }), field("Vary", vary), area]);
  return { node, key: () => vary.value, values: () => reader(), rebuild: build };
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

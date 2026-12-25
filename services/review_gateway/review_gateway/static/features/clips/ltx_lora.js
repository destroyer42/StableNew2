// The Make clip sheet's LTX LoRA choice (VIDEO-LORA-LTX25-PHONE): one LoRA file for the LTX-2.5 engines that take it.
// The names, strength bounds and licence note are the "engines" section's ltx_lora; the PC checks every value again.

import { el } from "../../core/dom.js";
import { field, selectBox } from "../../core/parts.js";

const NONE = "none";
const named = (value) => typeof value === "string" && value !== "" && value !== NONE;
const skip = (wanted, report, why) => {
  report.skip("ltx_lora", why);
  if (wanted.ltx_lora_strength !== undefined) report.skip("ltx_lora_strength", "it goes with the LoRA");
};

export function ltxLoraPicker(catalog) {
  if (!catalog?.loras) {
    const apply = (wanted, report) => named(wanted.ltx_lora) && skip(wanted, report, "this PC offers no LTX LoRA here");
    return { node: null, note: null, show: () => {}, settings: () => ({}), all: () => ({}), apply };
  }
  const names = [[NONE, "None"], ...catalog.loras.map((name) => [name, name])];
  const select = selectBox("LTX LoRA", names);
  const levels = [];
  const step = catalog.step || 0.1;
  for (let n = 0; catalog.minimum + n * step <= catalog.maximum + 1e-9; n += 1) levels.push(Math.round((catalog.minimum + n * step) * 100) / 100);
  const strength = selectBox("LTX LoRA strength", levels.map((value) => [String(value), String(value)]));
  select.dataset.hook = "clips.ltx-lora";
  strength.dataset.hook = "clips.ltx-lora-strength";
  strength.value = String(catalog.default);
  select.value = NONE;
  const tune = el("label", { class: "clip-helper-strengths" }, [el("span", { text: "Strength" }), strength]);
  const notes = [
    el("p", { class: "muted", text: catalog.licence_note }),
    ...(catalog.loras.length ? [] : [el("p", { class: "muted", role: "status", text: "No LoRA for LTX-2 is installed on this PC." })]),
    ...(catalog.not_listed ? [el("p", { class: "muted", text: `${catalog.not_listed} more not shown: they do not say they are for LTX-2.` })] : []),
  ];
  const node = field("LTX LoRA", select, tune, ...notes);
  // A chosen LoRA an engine does not take is not sent: the sheet says so.
  const note = el("p", { class: "muted", role: "status", hidden: "" });
  const tell = () => {
    note.hidden = !node.hidden || select.value === NONE;
    note.textContent = note.hidden ? "" : `The LTX LoRA “${select.value}” is not used: this engine takes no LTX LoRA.`;
  };
  const draw = () => {
    tune.hidden = select.value === NONE;
    tell();
  };
  // A recipe without a LoRA empties the field (an AI suggestion that names none leaves it); one that cannot be used
  // here is said in ``report``.
  const apply = (wanted, report, suggested) => {
    const name = wanted.ltx_lora;
    if (suggested && name === undefined) return;
    const usable = named(name) && !node.hidden && catalog.loras.includes(name);
    select.value = usable ? name : NONE;
    const level = String(usable && typeof wanted.ltx_lora_strength === "number" ? wanted.ltx_lora_strength : catalog.default);
    if (![...strength.options].some((option) => option.value === level)) strength.append(el("option", { value: level, text: level }));
    strength.value = level;
    draw();
    if (usable) {
      report.fill("ltx_lora", name);
      report.fill("ltx_lora_strength", level);
    } else if (named(name)) skip(wanted, report, node.hidden ? "this engine takes no LTX LoRA" : `“${name}” is not among this PC's LoRAs for LTX-2`);
    else if (name !== undefined) report.fill("ltx_lora", "none");
  };
  select.addEventListener("change", () => {
    strength.value = String(catalog.default);
    draw();
  });
  draw();
  // Unchanged says nothing: a clip without a LoRA is as before.
  const all = () => (node.hidden || select.value === NONE ? {} : { ltx_lora: select.value, ltx_lora_strength: Number(strength.value) });
  const show = (visible) => {
    node.hidden = !visible;
    tell();
  };
  return { node, note, show, settings: all, all, apply };
}

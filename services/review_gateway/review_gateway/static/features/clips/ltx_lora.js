// The Make clip sheet's LTX LoRA choice (VIDEO-LORA-LTX25-PHONE): one LoRA file for the LTX-2.5 engines that take it.
// The names, strength bounds and licence note are the "engines" section's ltx_lora; the PC checks every value again.

import { el } from "../../core/dom.js";
import { field, selectBox } from "./form.js";

const NONE = "none";

export function ltxLoraPicker(catalog) {
  if (!catalog?.loras) return { node: null, show: () => {}, settings: () => ({}), all: () => ({}) };
  const names = [[NONE, "None"], ...catalog.loras.map((name) => [name, name])];
  const select = selectBox("LTX LoRA", names);
  const levels = [];
  const step = catalog.step || 0.1;
  for (let n = 0; catalog.minimum + n * step <= catalog.maximum + 1e-9; n += 1) levels.push(Math.round((catalog.minimum + n * step) * 100) / 100);
  const strength = selectBox("LTX LoRA strength", levels.map((value) => [String(value), String(value)]));
  strength.value = String(catalog.default);
  select.value = NONE;
  const tune = el("label", { class: "clip-helper-strengths" }, [el("span", { text: "Strength" }), strength]);
  const notes = [
    el("p", { class: "muted", text: catalog.licence_note }),
    ...(catalog.loras.length ? [] : [el("p", { class: "muted", role: "status", text: "No LoRA for LTX-2 is installed on this PC." })]),
    ...(catalog.not_listed ? [el("p", { class: "muted", text: `${catalog.not_listed} more not shown: they do not say they are for LTX-2.` })] : []),
  ];
  const node = field("LTX LoRA", select, tune, ...notes);
  const draw = () => (tune.hidden = select.value === NONE);
  select.addEventListener("change", () => {
    strength.value = String(catalog.default);
    draw();
  });
  draw();
  // Unchanged says nothing: a clip without a LoRA is as before.
  const all = () => (node.hidden || select.value === NONE ? {} : { ltx_lora: select.value, ltx_lora_strength: Number(strength.value) });
  return { node, show: (visible) => (node.hidden = !visible), settings: all, all };
}

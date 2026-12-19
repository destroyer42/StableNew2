// VIDEO-13-CONTROLS: smoothing method and factor, upscale and Deflicker on the Make a clip sheet. The PC's Finish fold
// shows the same four with the same names and defaults, and builds the job fields with the same function; a test keeps
// these lists equal to ``src/video/finishing_controls.py``. Only a changed choice is sent, so a clip that does not touch
// them is asked for exactly as before.

import { el } from "../../core/dom.js";
import { field, selectBox, tickBox } from "./form.js";

export const SMOOTH_METHODS = [["rife", "RIFE"], ["film", "FILM (experimental)"]];
export const SMOOTH_FACTORS = [["auto", "Automatic"], ["2", "×2"], ["4", "×4"]];
export const UPSCALES = [["off", "Off"], ["seedvr2", "SeedVR2 ×2"], ["relayvsr", "RelayVSR ×2 (experimental)"]];

export const DIRECTIONS = [["auto", "Automatic (both ways)"], ["forward", "Forward only (faster)"], ["bidirectional", "Both ways"]];
// [key, label, min, max, step, node default]: blank sends nothing, so the pass keeps its own value. Ranges are the
// nodes' own (VSRDecode, VideoDeflicker); the PC checks them again and a test keeps this list equal to Python's.
export const NUMBER_KNOBS = [
  ["upscale_detail", "RelayVSR detail", 0, 1, 0.01, 1],
  ["deflicker_strength", "Deflicker strength", 0, 100, 0.1, 1],
  ["deflicker_threshold", "Deflicker threshold", 0, 1, 0.01, 0.1],
];

export function finishingControls() {
  const method = selectBox("Smoothing method", SMOOTH_METHODS);
  const factor = selectBox("Smoothing factor", SMOOTH_FACTORS);
  const upscale = selectBox("Upscale", UPSCALES);
  const deflicker = tickBox("Deflicker (experimental)");
  method.dataset.hook = "clips.smooth-method";
  factor.dataset.hook = "clips.smooth-factor";
  upscale.dataset.hook = "clips.upscale";
  deflicker.input.dataset.hook = "clips.deflicker";
  const direction = selectBox("Deflicker direction", DIRECTIONS);
  direction.dataset.hook = "clips.deflicker-direction";
  const knobs = NUMBER_KNOBS.map(([key, label, min, max, step, dflt]) => {
    const input = el("input", { type: "number", inputmode: "decimal", min: String(min), max: String(max), step: String(step), placeholder: String(dflt), "aria-label": label });
    input.dataset.hook = `clips.${key.replace("_", "-")}`;
    return [key, label, input];
  });
  const nodes = [
    field("Smoothing method", method),
    field("Smoothing factor", factor),
    field("Upscale", upscale),
    deflicker.node,
    field("Deflicker direction", direction),
    ...knobs.map(([, label, input]) => field(label, input)),
  ];
  // Only what differs from the default; "off" smoothing makes the method and factor moot, so they are not sent then.
  const settings = (smoothing) => {
    const found = {};
    if (smoothing && method.value !== SMOOTH_METHODS[0][0]) found.smooth_method = method.value;
    if (smoothing && factor.value !== SMOOTH_FACTORS[0][0]) found.smooth_factor = factor.value;
    if (upscale.value !== UPSCALES[0][0]) found.upscale = upscale.value;
    if (deflicker.input.checked) found.deflicker = true;
    if (deflicker.input.checked && direction.value !== DIRECTIONS[0][0]) found.deflicker_direction = direction.value;
    for (const [key, , input] of knobs) {
      const number = Number(input.value);
      if (input.value.trim() === "" || !Number.isFinite(number)) continue;
      if (key === "upscale_detail" && upscale.value !== "relayvsr") continue;
      if (key.startsWith("deflicker_") && !deflicker.input.checked) continue;
      found[key] = number;
    }
    return found;
  };
  return { nodes, settings };
}

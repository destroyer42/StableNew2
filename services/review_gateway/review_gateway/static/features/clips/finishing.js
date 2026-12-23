// VIDEO-13-CONTROLS: smoothing method and factor, upscale and Deflicker on the Make a clip sheet. The PC's Finish fold
// shows the same four with the same names and defaults, and builds the job fields with the same function; a test keeps
// these lists equal to ``src/video/finishing_controls.py``. Only a changed choice is sent, so a clip that does not touch
// them is asked for exactly as before.

import { el } from "../../core/dom.js";
import { withInfo } from "../../core/helpinfo.js";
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

const KNOB_HELP = {
  upscale_detail: "video.clip_upscale.detail",
  deflicker_strength: "video.deflicker.strength",
  deflicker_threshold: "video.deflicker.threshold",
};

// ``own``: the finishing of a clip that is made again (PHONE-REDO-ENGINE). The boxes then start at it and only what differs
// from it is sent, "Off" included; without it they start at, and are compared with, the defaults.
export function finishingControls(own = null) {
  const base = {
    smooth_method: SMOOTH_METHODS[0][0],
    smooth_factor: SMOOTH_FACTORS[0][0],
    upscale: UPSCALES[0][0],
    deflicker: false,
    deflicker_direction: DIRECTIONS[0][0],
    ...own,
  };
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
  method.value = base.smooth_method;
  factor.value = base.smooth_factor;
  upscale.value = base.upscale;
  deflicker.input.checked = base.deflicker;
  direction.value = base.deflicker_direction;
  for (const [key, , input] of knobs) if (base[key] !== undefined) input.value = String(base[key]);
  const nodes = [
    withInfo(field("Smoothing method", method), "video.smoothing.method"),
    withInfo(field("Smoothing factor", factor), "video.smoothing.factor"),
    withInfo(field("Upscale", upscale), "video.clip_upscale"),
    withInfo(deflicker.node, "video.deflicker"),
    withInfo(field("Deflicker direction", direction), "video.deflicker.direction"),
    ...knobs.map(([key, label, input]) => withInfo(field(label, input), KNOB_HELP[key])),
  ];
  // Only what differs from ``base``; "off" smoothing makes the method and factor moot, so they are not sent then.
  const settings = (smoothing) => {
    const found = {};
    if (smoothing && method.value !== base.smooth_method) found.smooth_method = method.value;
    if (smoothing && factor.value !== base.smooth_factor) found.smooth_factor = factor.value;
    if (upscale.value !== base.upscale) found.upscale = upscale.value;
    if (deflicker.input.checked !== base.deflicker) found.deflicker = deflicker.input.checked;
    if (deflicker.input.checked && direction.value !== base.deflicker_direction) found.deflicker_direction = direction.value;
    for (const [key, , input] of knobs) {
      // Cleared where the clip had a value: the pass's own value, said as a number.
      const cleared = input.value.trim() === "" && base[key] !== undefined;
      const number = Number(cleared ? input.placeholder : input.value);
      if ((input.value.trim() === "" && !cleared) || !Number.isFinite(number) || number === base[key]) continue;
      if (key === "upscale_detail" && upscale.value !== "relayvsr") continue;
      if (key.startsWith("deflicker_") && !deflicker.input.checked) continue;
      found[key] = number;
    }
    return found;
  };
  // Every pass but RIFE reads the frames the engine saved.
  const needsFrames = (smoothing) => upscale.value !== UPSCALES[0][0] || deflicker.input.checked || (smoothing && method.value === "film");
  return { nodes, settings, needsFrames };
}

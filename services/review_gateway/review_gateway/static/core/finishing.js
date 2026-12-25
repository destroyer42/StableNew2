// VIDEO-13-CONTROLS: smoothing method and factor, upscale and Deflicker on the Make a clip sheet. The PC's Finish fold
// shows the same four with the same names and defaults, and builds the job fields with the same function; a test keeps
// these lists equal to ``src/video/finishing_controls.py``. Only a changed choice is sent, so a clip that does not touch
// them is asked for exactly as before.

import { el } from "./dom.js";
import { field, selectBox, tickBox } from "./parts.js";
import { withInfo } from "./helpinfo.js";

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
// ``each``: many clips made again, each with finishing of its own. The label of "no change" is then every box's first
// choice, Deflicker is a choice of three, and a pass's own boxes open only when that pass is chosen.
// ``chosen`` (Follow a movement): choices made earlier on this phone. The boxes start at them and are still compared
// with the defaults, so they are sent again.
export function finishingControls(own = null, { each = "", chosen = {} } = {}) {
  const base = {
    smooth_method: SMOOTH_METHODS[0][0],
    smooth_factor: SMOOTH_FACTORS[0][0],
    upscale: UPSCALES[0][0],
    deflicker: false,
    deflicker_direction: DIRECTIONS[0][0],
    ...own,
    ...(each ? { smooth_method: "", smooth_factor: "", upscale: "", deflicker: "", deflicker_direction: "" } : {}),
  };
  const choices = (list) => (each ? [["", each], ...list] : list);
  const method = selectBox("Smoothing method", choices(SMOOTH_METHODS));
  const factor = selectBox("Smoothing factor", choices(SMOOTH_FACTORS));
  const upscale = selectBox("Upscale", choices(UPSCALES));
  const deflicker = each ? null : tickBox("Deflicker (experimental)");
  const flicker = each ? selectBox("Deflicker (experimental)", choices([["on", "On"], ["off", "Off"]])) : deflicker.input;
  const deflickerOn = () => (each ? flicker.value === "on" : flicker.checked);
  method.dataset.hook = "clips.smooth-method";
  factor.dataset.hook = "clips.smooth-factor";
  upscale.dataset.hook = "clips.upscale";
  flicker.dataset.hook = "clips.deflicker";
  const direction = selectBox("Deflicker direction", choices(DIRECTIONS));
  direction.dataset.hook = "clips.deflicker-direction";
  const knobs = NUMBER_KNOBS.map(([key, label, min, max, step, dflt]) => {
    const input = el("input", { type: "number", inputmode: "decimal", min: String(min), max: String(max), step: String(step), placeholder: each || String(dflt), "aria-label": label });
    input.dataset.hook = `clips.${key.replace("_", "-")}`;
    return [key, label, input];
  });
  method.value = base.smooth_method;
  factor.value = base.smooth_factor;
  upscale.value = base.upscale;
  if (each) flicker.value = base.deflicker;
  else flicker.checked = base.deflicker;
  direction.value = base.deflicker_direction;
  for (const [key, , input] of knobs) if (base[key] !== undefined) input.value = String(base[key]);
  const nodes = [
    withInfo(field("Smoothing method", method), "video.smoothing.method"),
    withInfo(field("Smoothing factor", factor), "video.smoothing.factor"),
    withInfo(field("Upscale", upscale), "video.clip_upscale"),
    withInfo(each ? field("Deflicker (experimental)", flicker) : deflicker.node, "video.deflicker"),
    withInfo(field("Deflicker direction", direction), "video.deflicker.direction"),
    ...knobs.map(([key, label, input]) => withInfo(field(label, input), KNOB_HELP[key])),
  ];
  const boxes = { smooth_method: method, smooth_factor: factor, upscale, deflicker_direction: direction, ...Object.fromEntries(knobs.map(([key, , input]) => [key, input])) };
  // Sets the boxes ``wanted`` names, and gives back the keys that were its own.
  const restore = (wanted) =>
    Object.keys(wanted).filter((key) => {
      if (key === "deflicker") flicker.checked = wanted[key];
      else if (boxes[key]) boxes[key].value = String(wanted[key]);
      else return false;
      return true;
    });
  restore(chosen);
  // Only what differs from ``base``; "off" smoothing makes the method and factor moot, so they are not sent then.
  const settings = (smoothing) => {
    const found = {};
    if (smoothing && method.value !== base.smooth_method) found.smooth_method = method.value;
    if (smoothing && factor.value !== base.smooth_factor) found.smooth_factor = factor.value;
    if (upscale.value !== base.upscale) found.upscale = upscale.value;
    if (each) {
      if (flicker.value) found.deflicker = deflickerOn();
    } else if (deflickerOn() !== base.deflicker) found.deflicker = deflickerOn();
    if (deflickerOn() && direction.value !== base.deflicker_direction) found.deflicker_direction = direction.value;
    for (const [key, , input] of knobs) {
      // Cleared where the clip had a value: the pass's own value, said as a number.
      const cleared = input.value.trim() === "" && base[key] !== undefined;
      const number = Number(cleared ? input.placeholder : input.value);
      if ((input.value.trim() === "" && !cleared) || !Number.isFinite(number) || number === base[key]) continue;
      if (key === "upscale_detail" && upscale.value !== "relayvsr") continue;
      if (key.startsWith("deflicker_") && !deflickerOn()) continue;
      found[key] = number;
    }
    return found;
  };
  // Every pass but RIFE reads the frames the engine saved.
  const needsFrames = (smoothing) => upscale.value !== UPSCALES[0][0] || deflickerOn() || (smoothing && method.value === "film");
  // Many clips: a box whose pass is not chosen is shut, so nothing typed there is left out unsaid.
  const open = (smoothing) => {
    method.disabled = factor.disabled = !smoothing;
    direction.disabled = !deflickerOn();
    for (const [key, , input] of knobs) input.disabled = key === "upscale_detail" ? upscale.value !== "relayvsr" : !deflickerOn();
  };
  return { nodes, settings, needsFrames, open, restore };
}

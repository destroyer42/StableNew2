// VIDEO-13-CONTROLS: smoothing method and factor, upscale and Deflicker on the Make a clip sheet. The PC's Finish fold
// shows the same four with the same names and defaults, and builds the job fields with the same function; a test keeps
// these lists equal to ``src/video/finishing_controls.py``. Only a changed choice is sent, so a clip that does not touch
// them is asked for exactly as before.

import { field, selectBox, tickBox } from "./form.js";

export const SMOOTH_METHODS = [["rife", "RIFE"], ["film", "FILM (experimental)"]];
export const SMOOTH_FACTORS = [["auto", "Automatic"], ["2", "×2"], ["4", "×4"]];
export const UPSCALES = [["off", "Off"], ["seedvr2", "SeedVR2 ×2"], ["relayvsr", "RelayVSR ×2 (experimental)"]];

export function finishingControls() {
  const method = selectBox("Smoothing method", SMOOTH_METHODS);
  const factor = selectBox("Smoothing factor", SMOOTH_FACTORS);
  const upscale = selectBox("Upscale", UPSCALES);
  const deflicker = tickBox("Deflicker (experimental)");
  method.dataset.hook = "clips.smooth-method";
  factor.dataset.hook = "clips.smooth-factor";
  upscale.dataset.hook = "clips.upscale";
  deflicker.input.dataset.hook = "clips.deflicker";
  const nodes = [field("Smoothing method", method), field("Smoothing factor", factor), field("Upscale", upscale), deflicker.node];
  // Only what differs from the default; "off" smoothing makes the method and factor moot, so they are not sent then.
  const settings = (smoothing) => {
    const found = {};
    if (smoothing && method.value !== SMOOTH_METHODS[0][0]) found.smooth_method = method.value;
    if (smoothing && factor.value !== SMOOTH_FACTORS[0][0]) found.smooth_factor = factor.value;
    if (upscale.value !== UPSCALES[0][0]) found.upscale = upscale.value;
    if (deflicker.input.checked) found.deflicker = true;
    return found;
  };
  return { nodes, settings };
}

// PMF-1: a pack's mark for the chosen model family, and the model the owner chose.

import { savedListNote } from "../../core/backends.js";
import { section } from "../../core/catalog.js";
import { el } from "../../core/dom.js";
import { byLabel } from "../../core/pickerorder.js";

// PMF-1: the marks the PC worked out for each model family (section pack_fit), in the design's order. None from an
// older PC or gateway: the list is then names only, as before.
export const MARKS = ["written_for_it", "converted", "not_checked", "cannot_run"];
export const MARK_TITLES = { written_for_it: "Written for it", converted: "Converted", not_checked: "Not checked", cannot_run: "Cannot run" };
const LEFT_OUT = { negative: ["negative prompt", "negative prompts"], loras: ["LoRA", "LoRAs"], embeddings: ["embedding", "embeddings"], weights: ["word weights", "word weights"] };
export const MODEL_KEY = "stablenew.packs.model";
export const fitBody = () => section("pack_fit")?.body || null;
export function leftOutText(items) {
  return (items || []).map(({ what, count }) => {
    const [one, many] = LEFT_OUT[what] || [what, what];
    return what === "negative" || what === "weights" ? one : `${count} ${count === 1 ? one : many}`;
  }).join(", ");
}
export function fitLine(fit) {
  if (!fit) return "";
  if (fit.mark === "cannot_run") return fit.reasons?.length ? fit.reasons[0] : "";
  return fit.left_out?.length ? `leaves out ${leftOutText(fit.left_out)}` : "";
}
// KLEIN-NAG-DEFAULT: FLUX.2 Klein on ComfyUI takes a negative prompt, which costs about a second a picture. Nothing for
// Klein on Forge. Without a picked checkpoint, the PC names the family "(Comfy)".
export function negativeCostLine(settings, values) {
  const choices = settings?.settings?.find((entry) => entry.key === "model")?.choices || [];
  const checkpoint = values.model ? choices.find((choice) => choice.id === values.model)?.label || values.model : "";
  const models = fitBody()?.models || [];
  const family = chosenModel(models);
  if (family !== "flux2_klein") return null;
  const label = models.find((model) => model.id === family)?.label || "";
  const comfy = checkpoint ? checkpoint.toLowerCase().includes("klein-4b-fp8-comfy") : label.endsWith("(Comfy)");
  const text = "A negative prompt adds about a second a picture. Leave it empty to switch it off.";
  return comfy ? el("p", { class: "muted", text, hook: "create.negative_cost" }) : null;
}
// The pack list's model picker and, while its list is a saved one, the line that says so.
export const modelRows = (picker) =>
  picker ? [el("label", { class: "pack-model" }, [el("span", { text: "Model " }), picker]), savedListNote()] : [];
// Drawn by name; ``chosenModel`` starts on the PC's first one.
export const shownModels = byLabel;
export function chosenModel(models) {
  let saved = "";
  try { saved = localStorage.getItem(MODEL_KEY) || ""; } catch { saved = ""; }
  return models.some((model) => model.id === saved) || saved === "none" ? saved : models[0]?.id || "none";
}
// The pack's mark for the model, when the PC worked one out for this version of the pack.
export function fitOf(body, pack, model) {
  const found = body?.packs?.find((entry) => entry.id === pack.id);
  return found && found.digest === pack.digest ? found.fits?.[model] || null : null;
}

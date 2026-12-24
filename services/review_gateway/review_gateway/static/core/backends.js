// BACKEND-STATUS-PHONE: what the PC said about Forge and ComfyUI (the "backend_status" section). With an older PC or
// gateway there is none, and every screen is as before.

import { section } from "./catalog.js";
import { el } from "./dom.js";
import { t } from "./labels.js";
import { since } from "./text.js";

export const SECTION = "backend_status";
export const backends = () => section(SECTION)?.body;

export const ageOf = (at) => (at ? since(Date.now() - Date.parse(at)) : "");

// The line beside a model list while that list is a saved one, else null.
export function savedListNote() {
  const saved = backends()?.saved_model_list;
  if (!saved) return null;
  const age = ageOf(saved.seen_at);
  return el("p", { class: "muted", hook: "backends.saved-list", text: age ? t("core.saved_list_age", { age }) : t("core.saved_list") });
}

// What the editor needs while the PC is away: the prompts last read from it, and the waiting
// request itself, saved in the same list as every other one (RG-160).

import { bus } from "../../core/bus.js";
import { queueForLater } from "../../core/flow.js";
import { readSetting, writeSetting } from "../../core/settings.js";
import { findItem, key } from "../../core/store.js";

export const ACTION = "prompt_edit";
// Under the catalog sections' prefix, so a revoked phone loses these prompts with them (core/api.js).
const KEPT = "rg.section.prompt-cache";
const KEPT_ITEMS = 30;

export function keepPrompts(item, { base, editable }) {
  const others = readSetting(KEPT, []).filter((entry) => entry.id !== key(item));
  writeSetting(KEPT, [{ id: key(item), base, editable }, ...others].slice(0, KEPT_ITEMS));
}

export const keptPrompts = (item) => readSetting(KEPT, []).find((entry) => entry.id === key(item));

export const alreadyWaiting = (item) => (item.waiting || []).includes(ACTION);

export function queueLater(item, settings) {
  for (const copy of [item, ...findItem(key(item))]) {
    copy.waiting = [...(copy.waiting || []).filter((other) => other !== ACTION), ACTION];
  }
  queueForLater({ action: ACTION, library_id: item.library_id, sha256: item.sha256 }, { settings });
  bus.emit("items:changed");
}

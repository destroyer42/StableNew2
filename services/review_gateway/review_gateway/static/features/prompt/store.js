// What the editor needs while the PC is away: whether it is there, the prompts last read from it, and the waiting
// request itself, saved in the same list as every other one (RG-160).

import { api, idempotencyKey } from "../../core/api.js";
import { bus } from "../../core/bus.js";
import { closeSheet, toast } from "../../core/dom.js";
import { QUEUE_KEY, changeList, flush } from "../../core/outbox.js";
import { readSetting, writeSetting } from "../../core/settings.js";
import { STATUS_STALE_MS } from "../../core/status.js";
import { findItem, key } from "../../core/store.js";

export const ACTION = "prompt_edit";
// Under the catalog sections' prefix, so a revoked phone loses these prompts with them (core/api.js).
const KEPT = "rg.section.prompt-cache";
const KEPT_ITEMS = 30;

export async function pcAway() {
  try {
    const { pc_seen_at: seen, now } = await api("/api/requests");
    return !seen || Date.parse(now) - Date.parse(seen) > STATUS_STALE_MS;
  } catch (error) {
    return !error.status; // anything the gateway answered is not "away"
  }
}

export function keepPrompts(item, { base, editable }) {
  const others = readSetting(KEPT, []).filter((entry) => entry.id !== key(item));
  writeSetting(KEPT, [{ id: key(item), base, editable }, ...others].slice(0, KEPT_ITEMS));
}

export const keptPrompts = (item) => readSetting(KEPT, []).find((entry) => entry.id === key(item));

export const alreadyWaiting = (item) => (item.waiting || []).includes(ACTION);

// "queue": the PC compiles and admits it when it arrives, and shows any warnings then.
export function queueLater(item, settings) {
  const entry = {
    action: ACTION,
    library_id: item.library_id,
    sha256: item.sha256,
    params: { step: "queue", settings },
    idempotency_key: idempotencyKey(),
  };
  changeList(QUEUE_KEY, (list) => [...list, entry]);
  for (const copy of [item, ...findItem(key(item))]) {
    copy.waiting = [...(copy.waiting || []).filter((other) => other !== ACTION), ACTION];
  }
  flush();
  toast("Saved; the PC runs it when it can");
  closeSheet();
  bus.emit("items:changed");
}

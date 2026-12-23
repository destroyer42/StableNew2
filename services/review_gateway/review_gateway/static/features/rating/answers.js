// RG-170: the answers given on this phone, kept until the gateway has them.

import { api } from "../../core/api.js";
import { toast } from "../../core/dom.js";

const UNSENT_KEY = "rg.rating.unsent";
let sending = null;

// One entry per (task, item, clip): the latest value wins, so resending is harmless.
let memory = {};

export function unsent() {
  try {
    const value = JSON.parse(localStorage.getItem(UNSENT_KEY) || "{}");
    if (value && typeof value === "object") memory = value;
  } catch {
    // private browsing: the map then lives only as long as this page
  }
  return memory;
}

export function keep(map) {
  memory = map;
  try {
    localStorage.setItem(UNSENT_KEY, JSON.stringify(map));
  } catch {
    // as above
  }
}

export const unitKey = (taskId, itemId, clipId) => `${taskId}|${itemId}|${clipId}`;
export const waitingFor = (taskId) => Object.keys(unsent()).filter((k) => k.startsWith(`${taskId}|`));
// How many sets have answers that are on this phone and nowhere else (RATING-LOOP-2).
export const setsOnPhone = () => new Set(Object.keys(unsent()).map((name) => name.split("|")[0])).size;

// A flush asked for while one is under way runs another pass after it: the running pass read its list when it began,
// so an answer kept since (the last tap before Submit) would otherwise be reported as sent when it was not.
let again = false;
export function flush() {
  if (sending) {
    again = true;
    return sending;
  }
  sending = (async () => {
    do {
      again = false;
      await sendAll();
    } while (again);
  })().finally(() => (sending = null));
  return sending;
}

async function sendAll() {
  for (const [name, body] of Object.entries(unsent())) {
    const taskId = name.split("|")[0];
    try {
      await api(`/api/rating/tasks/${encodeURIComponent(taskId)}/answers`, body);
    } catch (error) {
      if (![404, 409, 422].includes(error.status)) return; // offline or signed out: try again later
      toast(error.status === 409 ? "Already submitted; that change needs you" : "Needs you: that answer");
    }
    const latest = unsent();
    if (JSON.stringify(latest[name]) === JSON.stringify(body)) {
      delete latest[name];
      keep(latest);
    }
  }
}

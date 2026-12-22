// PHONE-UX-23: sending what waits, one entry at a time, in order, by one sender at a time: this page, another tab, or
// the service worker when the app is closed (sw-outbox.js, the same lock). An entry leaves the list only once the gateway
// has answered it, and a resend has the same idempotency key, which the gateway records once.

import { ApiError, api } from "./api.js";
import { judge, requestFor } from "./outbox-rules.js";
import { QUEUE_KEY, REJECTED_KEY, alone, changeList, inTime, latest, tellOthers, without } from "./outbox-store.js";
import { sendInBackground } from "./sw-client.js";

const LOCK = "rg.outbox.send";
// The page that holds a decision for Undo lets it go itself. Anyone else waits this much longer, so that an Undo in the
// last moment is in the list before it is read. sw-outbox.js has the same number.
const GRACE_MS = 1500;
const ANSWER_MS = 60000; // a request with no answer must not keep the other tabs and the worker from sending

let sending = null, again = false; // sending: ends when the list has been gone through
let retryTimer = 0, retryDelay = 2000;
let listener = { answered() {}, unpaired() {} };

// {answered(entry, state, reason), unpaired()}
export const onSending = (given) => (listener = given);

async function ask(entry) {
  try {
    return judge(entry, 200, await inTime(api(...requestFor(entry)), ANSWER_MS));
  } catch (error) {
    return judge(entry, error instanceof ApiError ? error.status : 0, { error: error.code });
  }
}

// Why it stopped: "empty", "held", "retry" or "unpaired".
async function sendAll() {
  let entry;
  while ((entry = (await latest(QUEUE_KEY))[0])) {
    const wait = entry.held_until ? entry.held_until + GRACE_MS - Date.now() : 0;
    if (wait > 0) {
      retryTimer = setTimeout(flush, wait); // still undoable; what follows it waits too, to keep the order
      return "held";
    }
    const { next, state, reason } = await ask(entry);
    if (next === "retry") {
      retryTimer = setTimeout(flush, retryDelay);
      retryDelay = Math.min(retryDelay * 2, 30000);
      sendInBackground(); // should the app be closed before then
      return next;
    }
    if (next === "unpaired") {
      listener.unpaired();
      return next;
    }
    const refused = { ...entry, reason };
    if (state === "rejected") changeList(REJECTED_KEY, (list) => [...without(entry.idempotency_key)(list), refused]);
    changeList(QUEUE_KEY, without(entry.idempotency_key));
    retryDelay = 2000;
    listener.answered(entry, state, reason);
    await latest(QUEUE_KEY); // off the stored list before the others are told
    tellOthers(entry, state, reason);
  }
  return "empty";
}

export function flush() {
  again = true;
  sending ||= goThrough(); // one under way looks once more before it ends
  return sending;
}

async function goThrough() {
  try {
    while (again) {
      again = false;
      clearTimeout(retryTimer);
      const why = await alone(LOCK, sendAll);
      if (why === "retry" || why === "unpaired") return;
    }
  } finally {
    sending = null;
  }
}

// CONTROL-USE-COUNT: how often each control is used. Only the control's hook name and a count a day are kept and sent,
// never what was typed, chosen or shown. The gateway drops any name that is not written in the app's own code.

import { api, idempotencyKey } from "./api.js";
import { bus } from "./bus.js";

const KEY = "rg-control-use"; // {now: {"day name": n}, sending: {id, counts} | null}
const EVERY_MS = 5 * 60 * 1000;
const MOST_NAMES = 600; // the gateway's bound on one batch
const CONTROL = "button, a, input, select, textarea, summary";

let sentAt = 0;
let busy = false;
let leaving = false; // the page is closing or reloading

function held() {
  try {
    const found = JSON.parse(localStorage.getItem(KEY));
    if (found?.now) return found;
  } catch {
    // a broken or unreadable value is started again
  }
  return { now: {}, sending: null };
}

function keep(state) {
  try {
    localStorage.setItem(KEY, JSON.stringify(state));
  } catch {
    // a count that cannot be written is dropped; a click is never held up for it
  }
}

const today = () => {
  const now = new Date();
  const two = (value) => String(value).padStart(2, "0");
  return `${now.getFullYear()}-${two(now.getMonth() + 1)}-${two(now.getDate())}`;
};

function count(event) {
  if (!event.isTrusted) return; // a click made by code is not a use
  const name = event.target.closest?.(CONTROL)?.closest("[data-hook]")?.dataset.hook;
  if (!name) return;
  const state = held();
  const key = `${today()} ${name}`;
  if (!(key in state.now) && Object.keys(state.now).length >= MOST_NAMES) return;
  state.now[key] = (state.now[key] || 0) + 1;
  keep(state);
}

async function send() {
  if (busy) return;
  const state = held();
  if (!state.sending) {
    const counts = Object.entries(state.now).map(([key, n]) => {
      const [day, ...name] = key.split(" ");
      return { day, name: name.join(" "), count: n };
    });
    if (!counts.length) return;
    // A batch keeps its key until the gateway has it, so sending it again counts it once.
    state.sending = { id: idempotencyKey(), counts };
    state.now = {};
    keep(state);
  }
  busy = true;
  sentAt = Date.now();
  const { id, counts } = state.sending;
  const done = () => keep({ ...held(), sending: null });
  try {
    await api("/api/control-use", { idempotency_key: id, counts });
    done();
  } catch (error) {
    if (error?.status === 422) done(); // refused as it is: sending it again cannot help
  } finally {
    busy = false;
  }
}

// Sent with the app's own refresh, at most every few minutes, and when the page is put away. A page on its way out sends
// nothing: the answer could renew the sign-in cookie and be lost. Its counts wait on the phone for the next opening.
export function countControls() {
  document.addEventListener("click", count, true);
  window.addEventListener("pagehide", () => (leaving = true));
  window.addEventListener("pageshow", () => (leaving = false));
  document.addEventListener("visibilitychange", () => document.hidden && !leaving && send());
  bus.on("app:refresh", () => Date.now() - sentAt > EVERY_MS && send());
}

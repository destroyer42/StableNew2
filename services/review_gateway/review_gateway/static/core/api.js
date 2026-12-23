// The gateway's JSON API, and the key that makes a resent request the same request.

import { wipeMedia } from "./media-cache.js";
import { take } from "./prime.js";
import { forgetSettings } from "./settings.js";

export class ApiError extends Error {
  constructor(status, code) {
    super(code);
    this.status = status;
    this.code = code;
  }
}

// PHONE-IDLE-EXPIRY: the pairing screen says why, when the gateway says the pairing ran out.
let expired = false;
export const pairingExpired = () => expired;

// PHONE-START-HANG: a read that has not answered by now is as good as no connection (error.offline), so a screen shows
// "Try again" and the next one asks again instead of waiting for ever. The slowest legitimate read is the held one,
// /api/actions/<id>?wait=N, which the gateway keeps for N seconds: it is given N seconds and the same patience on top.
// Every other read the gateway answers in well under a second; a phone on a poor link needs seconds, not a minute.
// A POST has no limit: resending one is only safe by its idempotency key, which is the sender's to decide (ask.js).
export const READ_MS = 15000;
const HELD = /[?&]wait=(\d+)/;
const limitOf = (path) => READ_MS + Number(HELD.exec(path)?.[1] ?? 0) * 1000;

export async function api(path, body, { limit, method = body ? "POST" : "GET" } = {}) {
  if (!body) {
    // PHONE-UX-21B: what the one start-up call brought is used once, before asking again.
    const held = await take(path);
    if (held?.$missing) throw new ApiError(held.$missing, "none");
    if (held !== undefined) return structuredClone(held);
  }
  const guard = body && !limit ? null : new AbortController();
  const timer = guard && setTimeout(() => guard.abort(), limit ?? limitOf(path));
  const unanswered = (error) => {
    error.offline = true; // no answer at all; still the same error to whoever retries
    return error;
  };
  let response;
  let data;
  try {
    response = await fetch(path, {
      method,
      credentials: "same-origin",
      cache: "no-store",
      headers: { "X-Review-Gateway": "1", "Content-Type": "application/json" },
      body: body ? JSON.stringify(body) : undefined,
      signal: guard?.signal,
    }).catch((error) => {
      throw unanswered(error);
    });
    // The limit holds until the answer is read: a body that stalls is no answer either.
    data = await response.json().catch((error) => {
      if (guard?.signal.aborted) throw unanswered(error);
      return {};
    });
  } finally {
    clearTimeout(timer);
  }
  if (response.ok || response.status === 401) expired = data.error === "pairing_expired";
  // Only the gateway says this, so it is authoritative: the saved pictures go (PHONE-CORE 4.3), and the PC's catalog
  // sections with them. No answer wipes nothing.
  if (response.status === 401) {
    wipeMedia().catch((error) => console.warn("saved pictures", error));
    forgetSettings("rg.section.");
    forgetSettings("rg.start"); // the saved home lists are this pairing's too
    forgetSettings("rg.step."); // Step through's marks (PB-4) are this phone's, for this pairing
  }
  if (!response.ok) throw Object.assign(new ApiError(response.status, data.error || "failed"), { reason: data.reason });
  return data;
}

export function idempotencyKey() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

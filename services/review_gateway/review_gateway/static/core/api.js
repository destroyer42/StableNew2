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

export async function api(path, body) {
  if (!body) {
    // PHONE-UX-21B: what the one start-up call brought is used once, before asking again.
    const held = await take(path);
    if (held?.$missing) throw new ApiError(held.$missing, "none");
    if (held !== undefined) return structuredClone(held);
  }
  const response = await fetch(path, {
    method: body ? "POST" : "GET",
    credentials: "same-origin",
    cache: "no-store",
    headers: { "X-Review-Gateway": "1", "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  }).catch((error) => {
    error.offline = true; // no answer at all; still the same error to whoever retries
    throw error;
  });
  const data = await response.json().catch(() => ({}));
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

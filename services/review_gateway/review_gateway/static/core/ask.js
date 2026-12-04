// Asking the PC (RG-140), for every screen that does: send a request, wait for its answer, show its summary. Two
// steps, both outbox requests: "prepare" asks the PC for a summary of exactly what it would queue; "Queue" sends
// "confirm" naming that summary. Nothing is queued until the PC admits it, and its receipt is shown.

import { api } from "./api.js";
import { warningBlock } from "./catalog.js";
import { changeLine } from "./controls.js";
import { el } from "./dom.js";
import { STATUS_STALE_MS } from "./status.js";

const POLL_MS = 1000;
const WAIT_MS = 10 * 60 * 1000;
// PHONE-LATENCY: the gateway holds a pending answer's read up to this long and answers the moment the PC does. An
// older gateway answers at once, and the read is then repeated every POLL_MS as before.
const HELD_S = 20;

// One request at a time per sheet; the same idempotency key is resent until the gateway answers. A control request
// (PHONE-CONTROL 5.3) has its own route; its answer is read back as an action's is.
export async function sendRequest(body) {
  for (let attempt = 0; ; attempt += 1) {
    try {
      return await api(body.control ? "/api/controls" : "/api/actions", body);
    } catch (error) {
      if (error.status || attempt >= 2) throw error;
      await new Promise((resolve) => setTimeout(resolve, 1500));
    }
  }
}

// The answer once there is one; {state: "pending"} after the wait; null once ``alive`` says nobody is looking.
export function waitFor(recordId, alive) {
  const started = Date.now();
  return new Promise((resolve, reject) => {
    const tick = async () => {
      if (!alive()) return resolve(null);
      const asked = Date.now();
      try {
        const answer = await api(`/api/actions/${recordId}?wait=${HELD_S}`);
        if (answer.state !== "pending") return resolve(answer);
      } catch (error) {
        if (error.status === 401 || error.status === 403 || error.status === 404) return reject(error);
      }
      if (Date.now() - started > WAIT_MS) return resolve({ state: "pending" });
      // A read the gateway held has already waited: the next one follows at once.
      setTimeout(tick, Date.now() - asked >= POLL_MS ? 0 : POLL_MS);
    };
    tick();
  });
}

// True when the PC has not been seen lately (or the gateway cannot be reached): asking it would only wait.
export async function pcAway() {
  try {
    const { pc_seen_at: seen, now } = await api("/api/requests");
    return !seen || Date.parse(now) - Date.parse(seen) > STATUS_STALE_MS;
  } catch (error) {
    return !error.status; // anything the gateway answered is not "away"
  }
}

// The PC's action_summary as it is read before "Queue"; its null parts are left for the sheet to drop.
export function summaryView(summary) {
  const where = summary.queue_position === "next" ? "runs next" : "joins the end of the queue";
  const jobs = `${summary.job_count} job${summary.job_count === 1 ? "" : "s"}, ${where}`;
  return [
    el("h2", { text: summary.title }),
    ...summary.lines.map((line) => el("p", { text: line })),
    // PHONE-REWORK-KNOBS: every changed setting as "original → new".
    summary.changes ? el("p", { class: "muted", text: "Changed settings:" }) : null,
    ...(summary.changes || []).map((change) => el("p", { class: "change", text: changeLine(change) })),
    // "none": something that queues no job, such as saving a recipe (PHONE-CONTROL 5.5).
    summary.queue_position === "none" ? null : el("p", { class: "muted", text: jobs }),
    ...summary.warnings.map(warningBlock),
  ];
}

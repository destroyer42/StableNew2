// PHONE-UX-14D: "Cancel job" of a waiting job is one tap, and stays on the phone for a few seconds with an Undo. Nothing
// is sent until they are over, or the next job is cancelled. (The running job's cancel asks first instead: ops.js.)
// When the app is hidden or left, the Undo is over and the cancel is asked at once. A cancel is a question and then a
// confirmation, which a page that is closed meanwhile never gets to: so what was asked is noted on the phone until its
// end was shown on a page the owner could see, and a note left over from an earlier visit is shown, never sent again by
// itself (the queue may have moved).

import { el } from "../../core/dom.js";
import { dismissSnackbar, snackbar } from "../../core/kit/snackbar.js";
import { t } from "../../core/labels.js";

const KEY = "rg.queue.cancel-held";
const NOTES = 20; // the newest are kept
const held = new Set(); // ids of the waiting jobs being held

function noted() {
  try {
    const found = JSON.parse(localStorage.getItem(KEY) || "[]");
    return Array.isArray(found) ? found.filter((entry) => entry && typeof entry.job === "string") : [];
  } catch {
    return [];
  }
}

function note(list) {
  try {
    if (list.length) localStorage.setItem(KEY, JSON.stringify(list.slice(-NOTES)));
    else localStorage.removeItem(KEY);
  } catch {
    // no storage: the cancel still goes out when the app is hidden
  }
}

const forget = (job) => note(noted().filter((entry) => entry.job !== job));

let left = noted(); // cancels an earlier visit did not see through

export const isHeld = (job) => held.has(job);
export const heldJobs = () => [...held, ...left.map((entry) => `left:${entry.job}`)];

// send(done) asks the PC and calls done() once that has ended, whichever way; redraw() shows the row as it is now. An
// end on a hidden page (not sent, no answer, a question nobody confirmed) was seen by nobody: its note stays.
export function holdCancel(job, { send, redraw }) {
  const over = (then) => () => {
    held.delete(job.job);
    then();
    redraw();
  };
  held.add(job.job);
  left = left.filter((entry) => entry.job !== job.job);
  note([...noted().filter((entry) => entry.job !== job.job), { job: job.job, label: job.label }]);
  snackbar({
    text: t("queue.cancel.held", { job: job.label }),
    onUndo: over(() => forget(job.job)),
    onEnd: over(() => send(() => document.hidden || forget(job.job))),
  });
  redraw();
}

// What an earlier visit left unfinished, for the jobs that still wait: ``cancel(job)`` holds the cancel again, and is
// not offered while ``off`` (the PC is away, or is being asked something).
export function leftCancels(queue, { cancel, redraw, off = false }) {
  const listed = queue.queued || [];
  const waiting = new Map(listed.map((job) => [job.job, job]));
  // Only a list that holds every waiting job says that one of them waits no longer.
  const whole = !(queue.queued_total > listed.length);
  const gone = whole ? left.filter((entry) => !waiting.has(entry.job)) : [];
  if (gone.length) {
    left = left.filter((entry) => waiting.has(entry.job));
    for (const entry of gone) forget(entry.job); // cancelled after all, started or finished: the list says which
  }
  const drop = (entry) => {
    left = left.filter((other) => other !== entry);
    forget(entry.job);
  };
  return left
    .filter((entry) => waiting.has(entry.job))
    .map((entry) =>
    el("section", { class: "run queue-left", role: "status", hook: "queue.cancel-left" }, [
      el("p", { class: "warning-title", text: t("queue.cancel.left", { job: waiting.get(entry.job).label }) }),
      el("div", { class: "tools" }, [
        el("button", {
          type: "button",
          text: t("queue.cancel.keep"),
          hook: "queue.cancel-keep",
          onclick: () => {
            drop(entry);
            redraw();
          },
        }),
        el("button", {
          type: "button",
          text: t("queue.cancel.again"),
          hook: "queue.cancel-again",
          ...(off ? { disabled: "" } : {}),
          onclick: () => cancel(waiting.get(entry.job)),
        }),
      ]),
    ]),
  );
}

// The app is hidden or left: Undo cannot be reached any more, so the held cancel is asked now.
const hidden = () => held.size && dismissSnackbar();
document.addEventListener("visibilitychange", () => document.hidden && hidden());
window.addEventListener("pagehide", hidden);

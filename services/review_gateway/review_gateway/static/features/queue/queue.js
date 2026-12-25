// PHONE-CONTROL P8 (design 4.3, S4): the Queue tab. What the PC runs and holds, from its "queue" catalog section, with
// the buttons that ask it to change that (ops.js). PHONE-UX-14B: in sections, "The PC", what the other features put in
// the tab ("Needs you" and "From this phone"), "Up next on the PC" and "Done today".
// While the tab is open it looks every few seconds. Everything from the server is put on screen as text.

import { api } from "../../core/api.js";
import { refreshSection, section } from "../../core/catalog.js";
import { el, show } from "../../core/dom.js";
import { bus } from "../../core/bus.js";
import { pace } from "../../core/live.js";
import { canQueue, loadScopes } from "../../core/session.js";
import { t } from "../../core/labels.js";
import { slots } from "../../core/slots.js";
import { STATUS_STALE_MS } from "../../core/status.js";
import { ago, clock, since } from "../../core/text.js";
import { showWanted } from "../../core/unsent.js";
import { heldJobs, holdCancel, isHeld, leftCancels } from "./hold.js";
import { moveButton } from "./moves.js";
import { run } from "./ops.js";
import { twoSlots } from "./twoslots.js";

const LOOK_MS = 5000;
const PAGE = 20; // waiting jobs a page; the section holds the first 50
const HELD = {
  backend: "Picture jobs are waiting for Forge on the PC. Clip jobs still run.",
  gpu: "The PC has stopped GPU work after a fault. Look at it there.",
  update: "Held until the PC updates.",
  video: "Jobs are waiting because Forge or ComfyUI keeps failing on the PC. Try again, or look at it there.",
  closing: "The app on the PC is closing.",
  runtime: "The PC's picture runtime is not healthy, so jobs are waiting for a check on the PC to pass. With auto-run off, press Send Job there.",
};

let open = null; // the view the tab is drawn for
let timer = 0;
let pages = 1;
let known = false; // the gateway has said what this phone may do
let busy = false; // one operation is asked at a time
let pc = { now: null, age: undefined, offline: false }; // the gateway's last word on the PC; undefined: not yet asked
let asked = -Infinity; // when the gateway was last asked about the PC
let drawn = ""; // what is on screen, so an unchanged queue is not redrawn under a finger
let drawnRows = []; // and the other features' part of it

export function leave() {
  clearInterval(timer);
  open = null;
  busy = false;
}

export function changed(name) {
  if (name !== "queue") return;
  bus.emit("queue:changed");
  draw();
}

async function readPresence() {
  try {
    const status = await api("/api/status");
    const seen = status.pc_seen_at;
    pc = {
      now: Date.parse(status.now),
      read: Date.now(),
      age: seen ? Date.parse(status.now) - Date.parse(seen) : null,
      offline: false,
    };
  } catch (error) {
    if (error.status === 401) bus.emit("session:lost");
    pc = { ...pc, offline: !error.status };
  }
}

const away = () => pc.offline || pc.age === undefined || pc.age === null || pc.age > STATUS_STALE_MS;

function presence() {
  if (pc.offline) return "The PC is not reachable from this phone.";
  if (pc.age === undefined) return "Looking for the PC…";
  if (pc.age === null) return "The PC has not been seen.";
  if (pc.age > STATUS_STALE_MS) return `PC last seen ${since(pc.age)} ago. This is the queue as it was then.`;
  return "The PC is there.";
}

// The time by the gateway's clock, which the section's times are close to; the phone's own may be anything.
const nowAtPc = () => (pc.now ? pc.now + (Date.now() - pc.read) : Date.now());

function elapsed(startedAt) {
  const seconds = Math.max(0, Math.floor((nowAtPc() - Date.parse(startedAt)) / 1000));
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor(seconds / 60) % 60;
  const two = (value) => String(value).padStart(2, "0");
  return hours ? `${hours}:${two(minutes)}:${two(seconds % 60)}` : `${minutes}:${two(seconds % 60)}`;
}

async function look(now = false) {
  const due = now || Date.now() - asked >= pace(LOOK_MS - 1000, asked);
  if (due) asked = Date.now();
  await Promise.all([refreshSection("queue", now ? 0 : LOOK_MS - 1000), due && readPresence()]);
  if (!open || !open.alive()) return;
  draw();
  tick();
}

// PHONE-UX-20: the gateway says the PC is back, or that its state is another.
export function presenceChanged() {
  if (!open) return;
  asked = -Infinity;
  look();
}

// The running jobs' times move on without the rest being redrawn.
function tick() {
  for (const clock of document.querySelectorAll(".queue-clock")) clock.textContent = elapsed(clock.dataset.since);
}

// staying: the answer is waited for only while the tab is open. A cancel that was held goes through anyway: its time may
// be over after the owner has gone to another tab.
function ask(op, job, batch, staying = true, then = undefined, mac = undefined, answered = undefined) {
  const view = open;
  const mark = (value) => {
    if (open !== view) return;
    busy = value;
    draw();
    if (!value) refreshSection("queue", 0);
  };
  mark(true);
  run({
    op,
    then,
    mac,
    job,
    batch,
    alive: () => !staying || (open === view && view.alive()),
    asking: () => mark(true),
    settled: () => {
      answered?.(); // the held cancel: the PC has had its say, whatever it was
      mark(false);
    },
  });
}

const button = (text, op, job, options = {}) =>
  el("button", {
    type: "button",
    text,
    ...(busy || away() ? { disabled: "" } : {}),
    onclick: () => ask(op, job),
    ...options,
  });

// IG-5: Hold, Resume, Approve or Cancel of one idle-GPU inbox batch; ``id`` is the inbox's batch id.
const batchButton = (text, op, id, hook) =>
  el("button", {
    type: "button",
    text,
    ...(busy || away() ? { disabled: "" } : {}),
    onclick: () => ask(op, null, id),
    hook,
  });

const heading = (text, hook, tag = "h2") => el(tag, { class: "queue-heading", text, hook });

const note = (parts) => el("p", { class: "muted", text: parts.filter(Boolean).join(" · ") });

function row(job, extra, buttons) {
  return el("section", { class: "run queue-row" }, [
    el("h2", { text: job.label }),
    note([...extra, job.detail, job.phone ? "from the phone" : ""]),
    buttons.length ? el("div", { class: "tools" }, buttons) : null,
  ]);
}

// FARM-2A-4: one row per running job. An older PC sends only ``running``. The computer is named once there are two.
function runningRows(queue) {
  const jobs = queue.running_jobs ?? [queue.running].filter(Boolean);
  if (!jobs.length) return [el("p", { class: "muted", text: "Nothing is running." })];
  return jobs.map((job, at) => runningRow(job, at, jobs.length > 1, queue.mac_hold, queue.two_slots?.on));
}

function runningRow(job, at, named, hold, two) {
  // Its Cancel offers what this phone can do about it. "leave": the PC can stop waiting for it (FARM-2C-1).
  const mac = hold?.job === job.job ? { ...hold, leave: Boolean(named || two) } : undefined;
  const clock = job.started_at
    ? el("span", {
        class: "queue-clock",
        ...(at ? {} : { id: "queue-elapsed" }),
        "data-since": job.started_at,
        text: elapsed(job.started_at),
      })
    : null;
  const rest = [job.stage, job.detail, job.phone ? "from the phone" : ""].filter(Boolean).join(" · ");
  return el("section", { class: "run queue-row queue-running", hook: "queue.running" }, [
    el("h2", { text: `${job.stopping ? "Stopping..." : "▶ Running"} ${job.label}` }),
    named ? el("p", { hook: "queue.running-on", text: t(`queue.running_on.${job.worker}`) }) : null,
    el("p", { class: "muted" }, [clock, el("span", { text: `${clock && rest ? " · " : ""}${rest}` })]),
    job.stopping ? null : el("div", { class: "tools" }, [button("Cancel job", "cancel", job.job, { hook: "queue.running-cancel", onclick: () => ask("cancel", job.job, undefined, true, undefined, mac) })]),
  ]);
}

// FARM-6A: the job that is open on the Mac, in the PC's words. Absent from an older PC: nothing is drawn. Check again only
// reads; the release asks first, and once more when the PC cannot read the job's record.
function macHold(hold) {
  if (!hold) return null;
  const then = hold.unreadable ? "mac_release_unreadable" : undefined;
  return el("section", { class: "run queue-row", hook: "queue.mac-hold" }, [
    el("h2", { text: "Job on the Mac" }),
    el("p", { class: hold.late ? "warning-title" : "muted", text: `${hold.reason}.` }),
    note([`open for ${since(Math.max(0, nowAtPc() - Date.parse(hold.since)))}`]),
    el("div", { class: "tools" }, [
      button("Check again", "mac_check", hold.job, { hook: "queue.mac-check" }),
      button("I checked the Mac: release this job", "mac_release", hold.job, {
        hook: "queue.mac-release",
        onclick: () => ask("mac_release", hold.job, undefined, true, then),
      }),
    ]),
  ]);
}

// One tap, with an Undo (hold.js); ``done`` runs once the cancel has ended, whichever way.
const cancelHeld = (job) =>
  holdCancel(job, { send: (done) => ask("cancel", job.job, undefined, false, undefined, undefined, done), redraw: draw });

// "Run next" is offered where it would move something: not for the first of its priority, which the list shows.
function waitingRows(jobs, queue) {
  const seen = new Set();
  return jobs.map((job) => {
    const first = !seen.has(job.priority);
    seen.add(job.priority);
    if (isHeld(job.job)) return row(job, [t("queue.cancel.row")], []);
    return row(job, [job.time, job.priority === "high" ? "high priority" : ""], [
      first ? null : button("Run next", "run_next", job.job, { hook: "queue.run-next" }),
      moveButton(job, queue, { off: busy || away(), ask }),
      button("Cancel job", "cancel", job.job, {
        class: "queue-cancel",
        hook: "queue.cancel",
        onclick: () => cancelHeld(job),
      }),
    ].filter(Boolean));
  });
}

// IG-5: the PC's idle-GPU inbox batches (queue.batches, from the same rows its Queue panel draws). Absent from an older
// PC or while its inbox is off: nothing is drawn. Approve and Cancel only where the PC says so (an older one does not).
function countsLine(counts) {
  if (!counts) return "";
  const parts = [`${counts.waiting} waiting`, `${counts.running} running`, `${counts.done} done`];
  if (counts.failed) parts.push(`${counts.failed} failed`);
  if (counts.cancelled) parts.push(`${counts.cancelled} cancelled`);
  if (counts.not_admitted) parts.push(`${counts.not_admitted} not yet queued`);
  return parts.join(", ");
}

function batchRow(batch) {
  const state = batch.detail ? `${batch.state}: ${batch.detail}` : batch.state;
  const buttons = [
    batch.can_hold ? batchButton("Hold", "hold", batch.id) : null,
    batch.can_resume ? batchButton("Resume", "resume", batch.id) : null,
    batch.can_approve ? batchButton("Approve", "inbox_approve", batch.id, "queue.batch-approve") : null,
    batch.can_cancel ? batchButton("Cancel batch", "inbox_cancel", batch.id, "queue.batch-cancel") : null,
  ].filter(Boolean);
  return el("section", { class: "run queue-row queue-batch", "data-batch": batch.id }, [
    el("h2", { text: batch.label }),
    batch.reason ? el("p", { class: "muted", text: `Why: ${batch.reason}` }) : null,
    note([state, countsLine(batch.counts)]),
    buttons.length ? el("div", { class: "tools" }, buttons) : null,
  ]);
}

function inboxBatches(queue) {
  const batches = queue.batches;
  if (!Array.isArray(batches) || !batches.length) return [];
  return [
    heading(`Idle-GPU batches (${batches.length})`, "queue.batches", "h3"),
    queue.hold_all_batches
      ? el("p", { class: "warning-title", text: "Hold all batches is on at the PC. They wait until it is turned off there." })
      : null,
    ...batches.map(batchRow),
  ];
}

function waiting(queue) {
  const total = queue.queued_total;
  const title = total ? t("queue.section.next_count", { n: total.toLocaleString("en") }) : t("queue.section.next");
  if (!total) return [heading(title, "queue.section-next"), el("p", { class: "muted", text: "Nothing is waiting." })];
  const shown = queue.queued.slice(0, pages * PAGE);
  const more = queue.queued.length - shown.length;
  const beyond = total - queue.queued.length;
  return [
    heading(title, "queue.section-next"),
    ...waitingRows(shown, queue),
    more
      ? el("button", {
          type: "button",
          class: "wide",
          text: `Show ${Math.min(more, PAGE)} more`,
          onclick: () => {
            pages += 1;
            draw();
          },
        })
      : null,
    !more && beyond > 0
      ? el("p", { class: "muted", text: `${beyond.toLocaleString("en")} more are waiting. They show here as the queue moves.` })
      : null,
  ];
}

// "Today" is the phone's calendar day at the gateway's time. The PC sends its last 20 finished jobs, so older ones
// stay reachable (Retry) under "Earlier".
function finished(jobs) {
  const when = new Date(nowAtPc());
  const today = (job) => new Date(job.at).toDateString() === when.toDateString();
  const finishedRow = (job) => {
    const failed = job.status === "failed";
    return row(
      { ...job, label: `${failed ? "!" : "✓"} ${job.label}` },
      [failed ? "failed" : "", ago(job.at, when.toISOString())],
      failed ? [button("Retry", "retry", job.job)] : [],
    );
  };
  const done = jobs.filter(today);
  const earlier = jobs.filter((job) => !today(job));
  return [
    heading(t("queue.section.done"), "queue.section-done"),
    ...(done.length ? done.map(finishedRow) : [el("p", { class: "muted", text: t("queue.none_today") })]),
    ...(earlier.length ? [heading(t("queue.section.earlier"), "queue.earlier", "h3"), ...earlier.map(finishedRow)] : []),
  ];
}

// ``note``: who paused it and since when; a PC that does not say it gets the plain sentence.
const pausedLine = (note) => (note ? t("queue.paused_by", { who: note.by, when: clock(note.since) }) : t("queue.paused"));

// ``rows``: what the other features put in the tab; it belongs between the PC and what waits on it.
function queueNodes(kept, line, rows) {
  const queue = kept.body;
  const pause = queue.paused
    ? button("Resume queue", "resume", null, { class: "wide primary" })
    : button("Pause queue", "pause", null, { class: "wide" });
  return [
    heading(t("queue.section.pc"), "queue.section-pc"),
    el("p", { class: "muted", id: "queue-pc", text: line }),
    queue.chip ? el("p", { hook: "queue.chip", text: [queue.chip.state, queue.chip.left].filter(Boolean).join(" · ") }) : null,
    queue.paused ? el("p", { class: "warning-title", hook: "queue.paused", text: pausedLine(queue.pause_note) }) : null,
    HELD[queue.held] ? el("p", { class: "warning-title", text: HELD[queue.held] }) : null,
    queue.held_reason ? el("p", { class: "muted", text: `Reason: ${queue.held_reason}.` }) : null,
    queue.held === "video" ? button("Try again", "try_again", null, { class: "wide primary" }) : null,
    queue.stray ? el("p", { class: "muted", hook: "queue.stray", text: `${queue.stray}.` }) : null,
    queue.stray ? button("Stop it", "stop_stray", null, { class: "wide", hook: "queue.stray-stop" }) : null,
    ...runningRows(queue),
    macHold(queue.mac_hold),
    pause,
    twoSlots(queue.two_slots, button),
    ...rows,
    ...leftCancels(queue, { cancel: cancelHeld, redraw: draw, off: busy || away() }),
    ...waiting(queue),
    ...inboxBatches(queue),
    ...finished(queue.finished),
  ];
}

function draw() {
  if (!open || !open.alive()) return;
  const kept = section("queue");
  const allowed = canQueue();
  const line = busy ? "Asking the PC…" : presence();
  const minute = Math.floor(nowAtPc() / 60000); // "2 min ago" moves on
  const signature = JSON.stringify([kept?.revision, known, allowed, line, away(), busy, pages, minute, heldJobs()]);
  const rows = slots.render("queue.rows");
  const same = rows.length === drawnRows.length && rows.every((node, at) => node.isEqualNode(drawnRows[at]));
  if (signature === drawn && same) return;
  [drawn, drawnRows] = [signature, rows];
  let body;
  if (!known) body = [el("p", { class: "muted", text: "The PC is not reachable from this phone." })];
  else if (!allowed) body = [el("p", { class: "muted", text: "This phone is not allowed to queue, so it is not shown the PC's queue." })];
  else if (!kept) body = [el("p", { class: "muted", text: "The PC has not sent its queue yet. It does once the app there is up to date and on." })];
  else body = queueNodes(kept, line, rows);
  show("Queue", false, ...body, ...(known && allowed && kept ? [] : rows));
  showWanted();
}

// What this phone saved or sent changed.
export const redraw = () => draw();

export async function render(params, view) {
  const scopes = await loadScopes(); // what this phone may see depends on it; none: nobody answered
  if (!view.alive()) return;
  known = scopes.length > 0;
  open = view;
  pages = 1;
  busy = false;
  drawn = "";
  draw(); // what is kept, at once
  if (!canQueue()) return;
  timer = setInterval(() => {
    tick();
    if (!document.hidden) look();
  }, LOOK_MS);
  look(true); // not waited for: the screen does not hang on a slow PC; opening it asks again at once
}

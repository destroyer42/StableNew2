// StableNew phone review: the "To rate" tab (RG-170). Everything from the server is put on screen as text, never as
// markup.

import { api } from "../../core/api.js";
import { el, show, toast } from "../../core/dom.js";
import { button } from "../../core/kit/button.js";
import { snackbar } from "../../core/kit/snackbar.js";
import { t } from "../../core/labels.js";
import { route as openRoute } from "../../core/router.js";
import { flush, setsOnPhone, waitingFor } from "./answers.js";
import { REFUSALS, closeTask, showTask } from "./task.js";

const KINDS = { pairs: "A or B", scores: "Scores", ranking: "Ranking", choice: "Question" };
const STATES = {
  open: "to rate",
  partly: "partly done",
  refused: "not accepted",
  submitted: t("rating.on_way"),
  done: "done",
};

// --- the entries under More and on home -------------------------------------------------------------------------------------

// A full-width "To rate" button with the open count as its badge, for More. On a
// gateway without rating tasks it hides itself and calls ``unavailable``.
export function entry(unavailable = () => {}) {
  const count = el("span", { class: "rt-count", hidden: "" });
  const open = el("button", { type: "button", class: "wide", hook: "rating.to-rate", onclick: () => (location.hash = "#/rate") }, [
    document.createTextNode("To rate"),
    count,
  ]);
  api("/api/rating/tasks").then(
    ({ waiting }) => {
      count.textContent = String(waiting);
      count.hidden = waiting === 0;
    },
    (error) => {
      if (error.status !== 404) return;
      open.hidden = true;
      unavailable();
    },
  );
  return open;
}

// The entry on home's "Needs you" strip: only while something waits, and never on a gateway without rating tasks.
export const toRate = () =>
  api("/api/rating/tasks").then(
    ({ waiting }) =>
      waiting ? { title: t("rating.waiting", { n: waiting }), iconName: "select", hook: "rating.needs", to: "#/rate" } : null,
    (error) => {
      if (error.status !== 404) throw error;
      return null;
    },
  );

// --- the list -------------------------------------------------------------------------------------------------

const groups = [
  ["To rate", ["refused", "partly", "open"]],
  [t("rating.on_way_heading"), ["submitted"]],
];
let doneOpen = false; // the list is drawn again when something changes: "Done" stays as it was left

// Where the set is (RATING-LOOP-2). "The PC has it" needs the gateway's own word for it: a set that is only ``done``
// (rated on the PC, or from a gateway that does not say) keeps the plain wording.
function stateText(task) {
  if (task.received === true) return t("rating.received");
  // Every answer given but not sent yet is the one thing left to do.
  if (task.state === "partly" && task.answered === task.total) return "ready to submit";
  return STATES[task.state] || task.state;
}

const counted = (name, n) => t(`rating.${name}_${n === 1 ? "one" : "many"}`, { n });

function card(task) {
  const progress =
    task.state === "open"
      ? `${task.total} to answer`
      : task.state === "partly" || task.state === "refused"
        ? `${task.answered} of ${task.total}`
        : `${task.total} item${task.total === 1 ? "" : "s"}`;
  const open = () => (location.hash = `#/rate/${encodeURIComponent(task.task_id)}`);
  const onPhone = !["submitted", "done"].includes(task.state) && waitingFor(task.task_id).length > 0;
  return el("section", { class: "run", tabindex: "0", onclick: open, hook: "rating.set", "data-task": task.task_id }, [
    el("h2", { text: task.title }),
    el("div", { class: "counts" }, [
      el("span", { class: "chip", text: KINDS[task.kind] || task.kind }),
      el("span", {
        class: `chip ${task.state === "refused" ? "refused" : task.state === "open" ? "todo" : ""}`,
        hook: "rating.state",
        text: stateText(task),
      }),
      onPhone ? el("span", { class: "chip", hook: "rating.phone-only", text: t("rating.phone_only") }) : null,
      el("span", { class: "chip", text: progress }),
    ]),
    task.state === "refused" ? el("p", { class: "error", text: REFUSALS[task.reason_code] || "not accepted" }) : null,
    task.note ? el("p", { class: "muted", text: task.note }) : null,
  ]);
}

// TO-RATE-HISTORY: a finished set can be put away by hand. The History keeps it.
async function putAway(task, archived, view) {
  try {
    await api(`/api/rating/tasks/${encodeURIComponent(task.task_id)}/archive`, { archived });
  } catch (error) {
    toast(t(error.offline ? "core.offline" : "rating.archive_failed"));
    return;
  }
  if (archived) snackbar({ text: t("rating.archived"), onUndo: () => putAway(task, false, view) });
  if (view.alive()) await showList(view, true).catch(() => {}); // the list on screen stays when it cannot be read
}

// Folded, with its count; opened, the sets of the last few days (the gateway says which those are).
function doneGroup(tasks, view) {
  const recent = tasks.filter((task) => task.recent !== false);
  const older = tasks.length - recent.length;
  const node = el("details", { hook: "rating.done" }, [
    el("summary", { text: t("rating.done", { n: tasks.length }) }),
    ...recent.flatMap((task) => [
      card(task),
      button({ text: t("rating.archive"), kind: "quiet", hook: "rating.archive", onClick: () => putAway(task, true, view) }),
    ]),
    older ? el("p", { class: "muted", text: counted("older", older), hook: "rating.older" }) : null,
  ]);
  node.open = doneOpen;
  node.addEventListener("toggle", () => (doneOpen = node.open));
  return node;
}

// TO-RATE-FLOW: the PC's own reason why nothing is there, or that a set is on its way beside the open ones.
function preparingText({ files_left: left }) {
  if (!left) return t("rating.why_preparing");
  return counted("why_preparing", left);
}

function emptyText(outlook) {
  if (!outlook) return t("rating.nothing_plain"); // an older gateway or PC does not say
  let why;
  if (outlook.away_since) {
    const when = new Date(outlook.away_since).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
    why = t("rating.why_away", { when });
  } else if (outlook.reason === "preparing") why = preparingText(outlook);
  else why = t(`rating.why_${outlook.reason}`, { why: outlook.detail ? t(`rating.detail_${outlook.detail}`) : "" });
  return `${t("rating.nothing")} ${why}`;
}

// ``again``: the list is already on screen and is being read again, so a failure leaves it as it is.
async function showList(view, again = false) {
  await flush();
  let tasks;
  let outlook;
  try {
    ({ tasks, outlook } = await api("/api/rating/tasks"));
  } catch (error) {
    // No connection: the list cannot be read, but what this phone still holds can be said.
    const held = setsOnPhone();
    if (again || !error.offline || !held) throw error;
    if (!view.alive()) return;
    show(
      "To rate",
      true,
      el("p", { class: "error", text: t("core.offline"), hook: "core.unreachable" }),
      el("p", { text: counted("offline", held), hook: "rating.offline-held" }),
      el("button", { type: "button", text: t("core.try_again"), onclick: openRoute, hook: "core.try-again" }),
    );
    return;
  }
  if (!view.alive()) return;
  const nodes = [];
  const onWay = tasks.filter((task) => task.state === "submitted").length;
  if (onWay) nodes.push(el("p", { class: "muted", text: counted("on_way", onWay), hook: "rating.on-way" }));
  for (const [heading, states] of groups) {
    const found = tasks.filter((task) => states.includes(task.state));
    if (!found.length) continue;
    nodes.push(el("h2", { class: "section-title", text: heading }), ...found.map(card));
  }
  const done = tasks.filter((task) => task.state === "done");
  if (done.length) nodes.push(doneGroup(done, view));
  // "Done" and "on their way" sets stay listed below, but there is nothing to rate then either.
  const left = tasks.some((task) => ["refused", "partly", "open"].includes(task.state));
  if (!left && (outlook || !nodes.length)) nodes.unshift(el("p", { class: "muted", text: emptyText(outlook), hook: "rating.empty" }));
  else if (left && outlook && outlook.preparing && !outlook.away_since)
    nodes.unshift(el("p", { class: "muted", text: preparingText(outlook), hook: "rating.preparing" }));
  const toHistory = () => (location.hash = "#/rate-history");
  nodes.push(el("button", { type: "button", class: "wide", text: t("rating.history"), onclick: toHistory, hook: "rating.history" }));
  show("To rate", true, ...nodes);
}

// RATING-TO-RATE-REFRESH: only the list is ever read again; a set being answered is never redrawn.
export const refresh = (taskId, view) => (taskId ? false : showList(view, true));
export const liveTopics = (taskId) => (taskId ? [] : ["lists"]);

// --- the route --------------------------------------------------------------------------------------------------

export async function route(taskId, wanted, view) {
  if (!taskId) {
    closeTask();
    await showList(view);
  } else {
    await showTask(decodeURIComponent(taskId), wanted, view);
  }
}

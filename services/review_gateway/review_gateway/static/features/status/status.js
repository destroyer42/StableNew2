// The PC's status lines and the admin "Update the PC" screen.

import { ApiError, api, idempotencyKey } from "../../core/api.js";
import { el, show, toast } from "../../core/dom.js";
import { confirmSheet } from "../../core/confirm.js";
import { t } from "../../core/labels.js";
import { pace } from "../../core/live.js";
import { refresh, route } from "../../core/router.js";
import { canUpdate, forgetScopes, lacksUpdateGrant, loadScopes } from "../../core/session.js";
import { STATUS_STALE_MS } from "../../core/status.js";
import { REASONS, ago, since } from "../../core/text.js";

// --- remote update (LAUNCH-UPDATE-2) ------------------------------------------------------------------------------
// Only on a phone paired from the desktop's "Pair for remote update" offer. The phone sends the origin/main commit
// it shows; the PC checks it against its own fetch, waits for the running job, updates, restarts and answers.

const UPDATE_REASONS = {
  remote_update_disabled: "remote update is switched off on the PC (Update dialog, Allow remote update)",
  update_unavailable: "remote update is not available on the PC",
  update_in_progress: "an update is already in progress",
  rate_limited: "the PC updated less than 10 minutes ago",
  request_expired: "the PC saw the request more than an hour after the tap",
  invalid_request: "the request did not name a valid commit",
  wrong_branch: "the PC's checkout is not on main",
  wrong_upstream: "the PC's main does not track origin/main",
  origin_mismatch: "the PC's origin is not the expected repository",
  dirty_checkout: "the PC's checkout has uncommitted changes",
  fetch_failed: "the PC could not fetch origin",
  git_failed: "Git failed on the PC",
  target_moved: "origin/main moved since this screen; check again",
  already_current: "the PC is already up to date",
  not_fast_forward: "origin/main is not a fast-forward of the PC's main",
  not_github_signed:
    "the newest commit on main is not a merge GitHub signed, so the PC did not install it; " +
    "merge the change through a pull request on GitHub, then check again",
  github_unavailable:
    "the PC could not ask GitHub whether it signed the new commit; nothing was changed, try again in a few minutes",
  environment_drift: "the update needs packages the PC does not have; nothing was installed",
  queue_unavailable: "the PC's queue could not be reached",
  busy_timeout: "the running job did not finish within an hour; the queue continues",
  updater_failed: "the updater could not be started",
  updater_lost: "the updater stopped without a result; check the PC at the desk",
  old_app_did_not_exit: "The app on the PC did not exit, so nothing was changed",
  checkout_changed: "the checkout changed after the check; it was left as it was",
  merge_failed: "the fast-forward failed; the checkout was left as it was",
  rolled_back: "the new version did not start; the PC went back to the previous version",
  rollback_failed: "the new version did not start and going back failed; fix it at the desk",
};
const NOT_SENT = {
  status_changed: "the PC reported a different origin/main; check again",
  update_pending: "the PC is already handling an update request",
  not_granted: "this phone is not allowed to update the PC",
};
const UPDATE_POLL_MS = 5000;

const shortSha = (sha) => (sha ? sha.slice(0, 10) : "unknown");

function queueText(queue) {
  const waits = queue.state === "idle" && queue.queued; // the PC's chip calls jobs that wait while nothing runs "Waiting"
  const state = t(`status.queue_state.${waits ? "waiting" : queue.state}`);
  const line = t("status.queue_line", { state });
  return queue.queued ? `${line} · ${t("status.queue_left", { n: queue.queued })}` : line;
}

// PHONE-TOP-SPACE: the line stays beside the title. Where the full one would not fit there, its short form is drawn.
function fitLine(node) {
  const beside = () => node.offsetTop < document.getElementById("title").offsetTop + document.getElementById("title").offsetHeight / 2;
  node.classList.remove("short");
  if (!node.hidden && !(beside() && node.scrollWidth <= node.clientWidth)) node.classList.add("short");
}

let fitting = false;
function keepFitted(node) {
  if (fitting) return;
  fitting = true;
  const watch = new ResizeObserver(() => fitLine(node)); // another title, a status chip, a turned phone, larger text
  for (const id of ["heading", "title"]) watch.observe(document.getElementById(id));
}

// PHONE-FAST: every phone sees whether the PC is there and its queue. PHONE-NAV (owner, 2026-11-29): that is one small
// line in the header, on every screen, so it takes nothing from the body or the picture.
export function headerLine(status) {
  const node = document.getElementById("pc-line");
  if (!node || !status) return;
  const pc = status.pc;
  const stamps = [pc?.received_at, status.pc_seen_at].filter(Boolean); // its status, or any other request of the PC's
  const seenAt = stamps.sort((a, b) => Date.parse(b) - Date.parse(a))[0];
  const age = seenAt ? Date.parse(status.now) - Date.parse(seenAt) : Infinity;
  const when = age < 60000 ? "just now" : `${since(age)} ago`;
  const seen = seenAt ? `PC last seen ${when}` : "PC not seen yet";
  node.replaceChildren(el("span", { text: pc ? `${seen} · ${queueText(pc)}` : seen }));
  const brief = seenAt ? t("status.short_line", { when }) : t("status.short_never");
  const state = pc && t(`status.queue_state.${pc.state === "idle" && pc.queued ? "waiting" : pc.state}`);
  node.dataset.short = state ? `${brief} · ${state}` : brief;
  node.classList.toggle("stale", age > STATUS_STALE_MS);
  node.hidden = false;
  keepFitted(node);
  fitLine(node);
}

// What home's "Needs you" strip says of the PC and the gateway: warnings, never a block. Only a phone that may update the
// PC has a screen about it to open.
export function statusNeeds(status) {
  headerLine(status);
  // BACKUP-C-ONLY-NOTICE: lines the PC asks every owner to see.
  const notices = (status?.pc?.notices || []).map((detail) => ({
    title: t("status.pc_warning"),
    detail,
    iconName: "warning",
    hook: "status.pc-notice",
    to: canUpdate() ? "#/update" : null,
  }));
  if (!status?.cache.over) return notices;
  const gb = (bytes) => Math.round(bytes / 1024 ** 3);
  const detail = t("status.cache_over", { gb: gb(status.cache.bytes), warn: gb(status.cache.warn_bytes) });
  return [...notices, { title: t("status.cache_warning"), detail, iconName: "warning", hook: "status.cache-notice" }];
}

// The update the PC could take, for a phone that may start it. It is a hint: the Update screen says why when it cannot run.
export const updateNeed = () =>
  canUpdate()
    ? api("/api/admin").then(
        ({ pc_status: status, requests }) => {
          const n = status?.checkout?.commits_behind || 0;
          const waiting = status?.update.state === "in_progress" || requests.some((request) => request.state === "pending");
          return n && status.remote_update_enabled && !waiting
            ? { title: t("status.update_ready"), detail: t("status.update_changes", { n }), iconName: "retry", hook: "status.update-ready", to: "#/update" }
            : null;
        },
        () => null,
      )
    : null;

function receiptText(update, reasonCode) {
  if (update && update.status === "applied") {
    const health =
      update.health === "confirmed"
        ? "The app on the PC started."
        : "The app on the PC was started but did not confirm it is running (health unconfirmed); check it when you can.";
    return `Updated ${shortSha(update.old_sha)} → ${shortSha(update.new_sha)}. ${health}`;
  }
  const reason = (update && update.reason_code) || reasonCode;
  const text = UPDATE_REASONS[reason] || REASONS[reason] || reason || "no reason given";
  return reason === "already_current" ? "Already up to date." : `Not updated: ${text}.`;
}

function requestRow(request) {
  const when = new Date(request.created_at).toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
  const text =
    request.state === "pending"
      ? "Sent. It waits for the running job, then updates and restarts."
      : request.state === "superseded"
        ? "Replaced by a newer request."
        : receiptText(request.update, request.reason_code);
  const kind = request.state === "refused" ? "error" : request.state === "pending" ? "muted" : "";
  return el("li", {}, [
    el("p", { text: `${when} · update to ${shortSha(request.expected_sha)}` }),
    el("p", { class: kind, text }),
  ]);
}

async function sendUpdate(sha) {
  const body = { action: "update_and_restart", expected_sha: sha, idempotency_key: idempotencyKey() };
  for (let attempt = 0; ; attempt += 1) {
    try {
      return await api("/api/admin/updates", body);
    } catch (error) {
      if (error.status || attempt >= 2) throw error;
      await new Promise((resolve) => setTimeout(resolve, 1500));
    }
  }
}

let updateTimer = 0;

export async function showUpdate(view) {
  forgetScopes(); // PHONE-UPDATE-TOGGLE: the PC can turn this phone's Update on or off at any time; read it afresh
  await loadScopes();
  if (!view.alive()) return; // the user has moved on
  if (!canUpdate()) {
    if (lacksUpdateGrant()) return show(t("status.update_title"), true, notGranted()); // says why and where to get it
    throw new ApiError(403, "not_granted");
  }
  const data = await api("/api/admin");
  if (!view.alive()) return;
  const status = data.pc_status;
  const nodes = [];
  const pending = data.requests.some((request) => request.state === "pending");
  if (!status) {
    nodes.push(el("p", { class: "muted", text: "The PC has not reported yet. It reports while its app runs." }));
  } else {
    const checkout = status.checkout || {};
    const stale = Date.parse(data.now) - Date.parse(data.received_at) > STATUS_STALE_MS;
    const behind = checkout.commits_behind || 0;
    nodes.push(
      el("section", { class: "run pc", hook: "status.pc" }, [
        el("p", { class: stale ? "error" : "muted", text: `PC last reported ${ago(data.received_at, data.now)}.` }),
        el("p", { text: `Running main at ${shortSha(checkout.head_sha)}` }),
        el("p", {
          text: checkout.origin_main_sha
            ? `origin/main is ${shortSha(checkout.origin_main_sha)} (${behind} new commit${behind === 1 ? "" : "s"})`
            : "origin/main is not known yet",
        }),
        checkout.fetched_at
          ? el("p", { class: "muted", text: `Checked ${ago(checkout.fetched_at, data.now)}.` })
          : null,
        el("p", { text: queueText(status.queue) }),
        status.update.state === "in_progress"
          ? el("p", { text: "An update is in progress on the PC." })
          : null,
        status.remote_update_enabled
          ? null
          : el("p", { class: "error", text: "Remote update is switched off on the PC (Update dialog)." }),
        status.last_result
          ? el("p", { class: "muted", text: `Last update: ${receiptText(status.last_result)}` })
          : null,
      ]),
    );
    const ready =
      status.remote_update_enabled &&
      status.update.state === "idle" &&
      !pending &&
      checkout.origin_main_sha &&
      checkout.origin_main_sha !== checkout.head_sha &&
      behind > 0;
    if (ready) {
      const sha = checkout.origin_main_sha;
      const where = t(status.queue.state === "running" ? "status.after_job" : "status.now");
      nodes.push(
        el("button", {
          type: "button",
          class: "primary",
          hook: "status.update-run",
          text: `Update to ${shortSha(sha)} (${behind} commit${behind === 1 ? "" : "s"})`,
          onclick: async (event) => {
            const control = event.currentTarget; // gone from the event once the question has been answered
            const text = t("status.update_confirm", { sha: shortSha(sha), where });
            const ask = { title: t("status.update_title"), text, confirm: t("status.update"), hook: "status.update" };
            if (!(await confirmSheet(ask))) return;
            control.disabled = true;
            try {
              await sendUpdate(sha);
              toast("Sent to the PC");
            } catch (error) {
              toast(`Not sent: ${NOT_SENT[error.code] || error.code || "no connection"}`);
            }
            route();
          },
        }),
      );
    } else if (!pending && checkout.origin_main_sha && behind === 0) {
      nodes.push(el("p", { class: "muted", text: "The PC is up to date with origin/main." }));
    }
  }
  if (data.requests.length) {
    nodes.push(el("h2", { class: "section-title", text: "Requests from this phone" }), el("ul", { class: "updates" }, data.requests.map(requestRow)));
  }
  show("Update the PC", true, ...nodes);
  clearTimeout(updateTimer);
  if (pending || (status && status.update.state === "in_progress")) {
    updateTimer = setTimeout(() => {
      if (view.alive() && !document.hidden) refresh();
    }, pace(UPDATE_POLL_MS, Date.now()));
  }
}

const notGranted = () => el("p", { class: "muted", hook: "status.update-why", text: t("status.update_not_granted") });

// Only a phone paired for remote update is offered it; one known to lack the grant is told why it is not.
export const updateLink = () =>
  canUpdate()
    ? el("button", { type: "button", class: "pc-link", hook: "status.update-pc", text: "Update the PC…", onclick: () => (location.hash = "#/update") })
    : lacksUpdateGrant()
      ? notGranted()
      : null;

// RG-170: one rating task, its items and clips, Submit, and the reveal afterwards.

import { soundButton } from "../../core/media.js";
import { api, idempotencyKey } from "../../core/api.js";
import { el, show, toast } from "../../core/dom.js";
import { confirmSheet } from "../../core/confirm.js";
import { t } from "../../core/labels.js";
import { slots } from "../../core/slots.js";
import { isSetup, setupAsk, setupFooter, setupNodes, skipRest } from "./setup.js";
import { flush, keep, unitKey, unsent, waitingFor } from "./answers.js";
import { answerControls, notesBox } from "./controls.js";
import { gridComplete, gridNodes, isGrid, zoom } from "./grid.js";

const LAYOUT_KEY = "rg.rating.layout"; // "side" or "stacked", once the owner has chosen

export const REFUSALS = {
  already_rated: "the PC already holds a different rating for this; nothing was written",
  clip_changed: "a clip on the PC is not the one you rated; nothing was written",
  unknown_task: "the PC no longer has this rating set",
  revoked_device: "this phone was revoked",
  not_granted: "this phone is not allowed to review",
  invalid_record: "the PC rejected the answers",
  write_failed: "the PC could not write the ratings file",
};
let current = null; // the task being rated
let index = 0;
let submitKey = null;

export function closeTask() {
  current = null;
}

const editable = () => ["open", "partly", "refused"].includes(current.state);
const isScores = () => current.kind === "scores";

function answerFor(task, itemId, clipId) {
  let found = task.answers.find((a) => a.item_id === itemId && a.clip_id === clipId);
  if (!found) {
    found = { item_id: itemId, clip_id: clipId, values: {}, notes: "" };
    task.answers.push(found);
  }
  return found;
}

const clipsOf = (item) => (isScores() ? item.clips.map((clip) => clip.clip_id) : [""]);
const required = () => current.criteria.filter((c) => c.required).map((c) => c.criterion_id);

function complete(item) {
  if (item.rated) return true; // LEARNING-DAILY-TEN: rated on the PC
  const answerOf = (itemId, clipId) => answerFor(current, itemId, clipId);
  if (isGrid(current)) return gridComplete(item, answerOf); // RG-RANK: reject, anatomy and adherence as well as the order
  return clipsOf(item).every((clipId) => {
    const { values } = answerOf(item.item_id, clipId);
    return required().every((criterion) => criterion in values);
  });
}

// RATING-ANSWERS-KEPT: ``task`` is the sitting whose screen was tapped. That screen can still be up after ``current``
// has moved on (the list or another sitting is loading, a note is written late).
function save(task, answer) {
  const body = {
    item_id: answer.item_id,
    clip_id: answer.clip_id,
    values: { ...answer.values },
    notes: answer.notes,
  };
  keep({ ...unsent(), [unitKey(task.task_id, answer.item_id, answer.clip_id)]: body });
  updateFooter();
  flush();
}

// MOVE-B2: a setup the gateway has taken.
function keepSetup(task, itemId, answer) {
  answerFor(task, itemId, "").values = { setup: answer };
  updateFooter();
}

const ratingMedia = (media) => `/rating-media/${encodeURIComponent(current.task_id)}/${media.sha256}`;

// PHONE-GRID-FULL-PICTURES: the small copy, with a tap for the full picture; without one the full picture, as before.
function smallPicture(small, full, open, attrs) {
  if (!small) return el("img", { ...attrs, src: ratingMedia(full) });
  const source = ratingMedia(full);
  return el("img", { ...attrs, src: ratingMedia(small), onclick: () => zoom(...open, source) });
}

function player(clip) {
  if (clip.media.content_type.startsWith("image/")) {
    const open = [`Picture ${clip.label}, full size`, `Close ${clip.label}`];
    return smallPicture(clip.thumb, clip.media, open, { alt: clip.label });
  }
  const video = el("video", { src: ratingMedia(clip.media), loop: "", playsinline: "", controls: "", preload: "metadata" });
  video.muted = true;
  return video;
}

function figure(clip) {
  const media = player(clip);
  return el("figure", {}, [el("figcaption", { text: clip.label }), media, clip.has_sound ? soundButton(media) : null]);
}

function playAll(videos, fromStart) {
  for (const video of videos) {
    if (fromStart) video.currentTime = 0;
    video.play().catch(() => {});
  }
}

function chosenLayout() {
  try {
    return localStorage.getItem(LAYOUT_KEY);
  } catch {
    return null;
  }
}

// Two or three clips sit side by side when they are portrait (they then fit one screen), until the owner says otherwise.
function arrange(stage, button) {
  const paint = (side) => {
    stage.classList.toggle("side", side);
    button.textContent = side ? "Stacked" : "Side by side";
  };
  const saved = chosenLayout();
  paint(saved === "side");
  const first = stage.querySelector("video");
  if (!saved && first) {
    first.addEventListener("loadedmetadata", () => paint(first.videoHeight > first.videoWidth), { once: true });
  }
  button.addEventListener("click", () => {
    const side = !stage.classList.contains("side");
    paint(side);
    try {
      localStorage.setItem(LAYOUT_KEY, side ? "side" : "stacked");
    } catch {
      // private browsing: the choice lasts for this screen
    }
  });
}

function itemNodes(item) {
  const task = current;
  const answerOf = (itemId, clipId) => answerFor(task, itemId, clipId);
  const saveHere = (answer) => save(task, answer);
  const controls = (clipId) => answerControls(task, item, answerOf(item.item_id, clipId), saveHere);
  const clips = item.clips || [];
  const nodes = [];
  if (item.title) nodes.push(el("h2", { class: "section-title", text: item.title }));
  if (isSetup(current)) {
    const keep = (answer) => keepSetup(task, item.item_id, answer);
    return [...nodes, ...setupNodes(current, item, { source: ratingMedia(item.reference), keep })];
  }
  if (item.context) {
    const text = el("p", { class: "rt-context", text: item.context });
    nodes.push(current.kind === "choice" ? text : el("details", {}, [el("summary", { text: "What was asked" }), text]));
  }
  if (item.reference) {
    nodes.push(
      el("details", { open: "" }, [
        el("summary", { text: "Source picture" }),
        smallPicture(item.reference_thumb, item.reference, ["Source picture, full size", "Close"], {
          class: "rt-reference",
          alt: "Source picture",
        }),
      ]),
    );
  }
  if (isGrid(current)) {
    const notes = notesBox(answerOf(item.item_id, ""), task.task_id, saveHere);
    nodes.push(...gridNodes(task, item, { answerFor: answerOf, save: saveHere, source: ratingMedia, notes }));
    return nodes.filter(Boolean);
  }
  const many = current.kind === "choice" && clips.length > 6; // only a probe review holds this many: two columns
  const stage = el("div", { class: many ? "rt-clips many" : "rt-clips" });
  const layout = !many && !isScores() && clips.length > 1 ? el("button", { type: "button" }) : null;
  if (!many && clips.length > 1) {
    nodes.push(
      el("div", { class: "tools" }, [
        el("button", { type: "button", class: "grow", text: "Play all from the start", onclick: () => playAll(stage.querySelectorAll("video"), true) }),
        el("button", { type: "button", text: "Pause", onclick: () => stage.querySelectorAll("video").forEach((v) => v.pause()) }),
        layout,
      ]),
    );
  }
  if (item.rated) {
    stage.append(...clips.map(figure));
    nodes.push(stage, el("p", { text: t("rating.rated_on_pc"), hook: "rating.rated_on_pc" }));
  } else if (isScores()) {
    stage.append(...clips.map((clip) => el("div", { class: "rt-scored" }, [figure(clip), controls(clip.clip_id)])));
    nodes.push(stage);
  } else {
    stage.append(...clips.map(figure));
    if (layout) arrange(stage, layout);
    if (clips.length) nodes.push(stage);
    nodes.push(controls(""));
  }
  return nodes;
}

function updateFooter() {
  const button = document.getElementById("rt-submit");
  if (!button || !current) return; // no sitting: the list is loading over this one
  if (isSetup(current)) return setupFooter(button, current);
  const done = current.items.filter(complete).length;
  if (current.partial) {
    button.disabled = !current.items.some((item) => !item.rated && complete(item));
    button.textContent = done < current.items.length ? `Submit (${done} of ${current.items.length} rated)` : "Submit ratings";
    return;
  }
  button.disabled = done < current.items.length;
  button.textContent =
    done < current.items.length ? `${done} of ${current.items.length} answered` : "Submit ratings";
}

function go(next) {
  location.hash = `#/rate/${encodeURIComponent(current.task_id)}/${next}`;
}

// PHONE-RATING-STATE: what Submit says is what the gateway's reply says, not only that something was sent.
const REPLIES = { submitted: "reply_submitted", applied: "reply_applied", refused: "reply_refused" };

// The gateway takes no more for this set (409 already_submitted, or 404 once the PC withdrew it): ask where it stands.
async function takenNoMore(taskId, error) {
  if (error.status === 404) return t("rating.reply_closed");
  const set = await api(`/api/rating/tasks/${encodeURIComponent(taskId)}`).catch((failed) =>
    failed.status === 404 ? { state: "done" } : null,
  );
  if (set?.state === "submitted") return t("rating.reply_already_sent");
  if (set?.state === "done") return t(set.received ? "rating.reply_already_applied" : "rating.reply_closed");
  return t("rating.reply_not_taken");
}

// Only from this sitting's own screen: one opened while the answers were being sent stays.
function leave(taskId) {
  const [, page, shown] = location.hash.split("/");
  if (page === "rate" && shown && decodeURIComponent(shown) === taskId) location.hash = "#/rate";
}

async function submit(button) {
  const task = current;
  const ask = isSetup(task)
    ? setupAsk(task)
    : { title: t("rating.submit_title"), text: t(task.partial && !task.items.every(complete) ? "rating.submit_partial" : "rating.submit_confirm"), confirm: t("rating.submit"), hook: "rating.submit" };
  if (!ask || !(await confirmSheet(ask))) return;
  button.disabled = true;
  try {
    if (isSetup(task)) await skipRest(task, (itemId, answer) => keepSetup(task, itemId, answer));
    document.querySelectorAll(".rt-notes").forEach((box) => box.dispatchEvent(new Event("change")));
    await flush();
    if (waitingFor(task.task_id).length) {
      toast("Not everything is saved yet. Check the connection and try again.");
      return;
    }
    submitKey = submitKey || idempotencyKey();
    const path = `/api/rating/tasks/${encodeURIComponent(task.task_id)}/submit`;
    const { state } = await api(path, { idempotency_key: submitKey });
    submitKey = null;
    leave(task.task_id);
    toast(t(`rating.${REPLIES[state] || "reply_not_taken"}`));
  } catch (error) {
    if (error.status === 404 || error.code === "already_submitted") {
      submitKey = null;
      const words = await takenNoMore(task.task_id, error);
      leave(task.task_id);
      toast(words);
    } else {
      toast(error.reason || (error.code === "incomplete" ? "Something is still unanswered." : "Could not submit; try again."));
    }
  } finally {
    button.disabled = false;
    updateFooter();
  }
}

function revealTable(table) {
  return el("div", { class: "rt-reveal" }, [
    el("h2", { class: "section-title", text: table.title }),
    el("div", { class: "rt-scroll" }, [
      el("table", {}, [
        el("tr", {}, table.columns.map((column) => el("th", { text: column }))),
        ...table.rows.map((row) => el("tr", {}, row.map((cell) => el("td", { text: cell })))),
      ]),
    ]),
  ]);
}

function showResult() {
  const message =
    current.state === "submitted"
      ? t("rating.on_way_result")
      : current.received === true
        ? [t("rating.received_result"), current.note].filter(Boolean).join(" ")
        : current.note || "Done. The PC recorded your answers.";
  show(
    current.title,
    true,
    el("p", { text: message, hook: "rating.result" }),
    ...(current.reveal || []).map(revealTable),
    ...(current.state === "done" ? slots.render("rating.done", { task: current }) : []),
    el("button", { type: "button", text: "Back to the list", onclick: () => (location.hash = "#/rate") }),
  );
}

function renderTask() {
  if (!editable()) return showResult();
  index = Math.min(Math.max(index, 0), current.items.length - 1);
  const item = current.items[index];
  const last = current.items.length - 1;
  const several = last > 0;
  const submitButton = el("button", { type: "button", id: "rt-submit", class: "primary", onclick: (event) => submit(event.currentTarget) });
  const nodes = [
    el("div", { class: "rt-head" }, [
      several ? el("span", { hook: "rating.position", text: `${index + 1} of ${current.items.length}` }) : null,
      current.state === "refused"
        ? el("span", { class: "error", text: REFUSALS[current.reason_code] || "not accepted" })
        : null,
    ]),
    current.instructions
      ? el("details", {}, [el("summary", { text: isSetup(current) ? "How it works" : "How to rate" }), el("p", { class: "rt-context", text: current.instructions })])
      : null,
    ...itemNodes(item),
    several
      ? el("div", { class: "rt-nav" }, [
          el("button", { type: "button", text: "Previous", hook: "rating.previous", ...(index === 0 ? { disabled: "" } : {}), onclick: () => go(index - 1) }),
          el("button", { type: "button", text: "Next", hook: "rating.next", ...(index === last ? { disabled: "" } : {}), onclick: () => go(index + 1) }),
        ])
      : null,
    submitButton,
  ];
  show(current.title, true, ...nodes.filter(Boolean));
  updateFooter();
  window.scrollTo(0, 0);
}

export async function showTask(taskId, wanted, view) {
  // RATING-ANSWERS-KEPT: a sitting already held is drawn at once. Waiting for the sends first left the old pair on
  // screen, where the next taps changed its answers.
  if (current?.task_id === taskId && editable()) flush();
  else {
    await flush();
    const task = await api(`/api/rating/tasks/${encodeURIComponent(taskId)}`);
    if (!view.alive()) return;
    current = task;
    submitKey = null;
    // Answers still waiting on this phone are newer than the gateway's.
    for (const name of waitingFor(taskId)) {
      const body = unsent()[name];
      Object.assign(answerFor(current, body.item_id, body.clip_id), body, { values: { ...body.values } });
    }
    const first = current.items.findIndex((item) => !complete(item));
    index = first < 0 ? 0 : first;
  }
  if (wanted !== undefined && wanted !== "") index = Number.parseInt(wanted, 10) || 0;
  renderTask();
}

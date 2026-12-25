// The harvest screen (design 3.1): the clip takes at least three quarters of the height under the header, then a scrub
// bar with the chosen part, then ‹ frame · Start · End · frame ›, then Harvest…. Opening it asks the PC for the clip's
// facts, so a clip that cannot be harvested is said before anything is marked. Start and End take the frame on screen,
// both included; the chosen part loops; a tap on the clip plays or pauses. Marks are kept on the phone until saved.

import { idempotencyKey } from "../../core/api.js";
import { sendRequest, waitFor } from "../../core/ask.js";
import { harvestRefusal, refreshSection, refusalText, section } from "../../core/catalog.js";
import { el, show } from "../../core/dom.js";
import { notSent } from "../../core/flow.js";
import { t } from "../../core/labels.js";
import { reviewLists } from "../../core/lists.js";
import { mediaElement, mediaUrl, soundButtonFor } from "../../core/media.js";
import { canQueue, loadScopes } from "../../core/session.js";
import { readSetting, writeSetting } from "../../core/settings.js";
import { key } from "../../core/store.js";
import { FPS_UNTIL_KNOWN, scrubBar, seenTime, stepFrame } from "./scrub.js";
import { harvestSheet } from "./sheet.js";

const LANE = "harvest";
const MARKS_KEY = "rg.harvest-marks";
const MARKS_MAX = 50;
// Refusals that no marking can mend; a missing library folder can be chosen on the PC while the marks wait.
const BLOCKS = new Set(["variable_frame_rate", "frame_rate_unknown", "source_changed", "probe_failed"]);

let opened = null; // the item "Harvest ▸" was tapped on
let from = `#/lanes/${LANE}`; // and where that was

export const offersHarvest = (item) => canQueue() && item.kind === "video" && reviewLists()?.body.motion_harvest === true;

export const returnTo = () => from;

export function openHarvest(item) {
  opened = item;
  if (!location.hash.startsWith("#/harvest/")) from = location.hash || from;
  location.hash = `#/harvest/${encodeURIComponent(item.library_id)}`;
}

// The lanes the PC published, their later pages included: what a reload of this screen finds its clip in.
function listed() {
  const found = [];
  for (const lane of section("lanes")?.body?.lanes || []) {
    const pages = Array.from({ length: Math.max(0, (lane.pages || 1) - 1) }, (_, at) => section(`lanes/${lane.id}/${at + 2}`)?.body);
    const items = [...lane.items, ...pages.filter((body) => body?.lane === lane.id).flatMap((body) => body.items)];
    found.push(...items.filter((item) => item.media === "clip").map((item) => ({ ...item, kind: "video", lane: lane.id })));
  }
  return found;
}

// "Harvest · clip 2/3": where this clip stands among those waiting in the Harvest lane.
function heading(item) {
  const waiting = listed().filter((one) => one.lane === LANE && one.state !== "done");
  const at = waiting.findIndex((one) => key(one) === key(item));
  return at < 0 ? "Harvest" : `Harvest · clip ${at + 1}/${waiting.length}`;
}

const readMarks = () => readSetting(MARKS_KEY, []).filter((entry) => entry?.item);

function marksOf(item) {
  const found = readMarks().find((entry) => entry.item === key(item));
  return { first: found?.first ?? null, last: found?.last ?? null };
}

function keepMarks(item, { first, last }) {
  const others = readMarks().filter((entry) => entry.item !== key(item));
  const mine = first === null && last === null ? [] : [{ item: key(item), first, last }];
  writeSetting(MARKS_KEY, [...mine, ...others].slice(0, MARKS_MAX));
}

function player(item) {
  const video = mediaElement({ ...item, variants: ["video"] });
  video.removeAttribute("controls");
  video.addEventListener("error", () => video.getAttribute("src").endsWith("/original") || video.setAttribute("src", mediaUrl(item, "original")));
  video.addEventListener("seeking", () => (video.shownAt = Number.NaN));
  video.addEventListener("click", () => (video.paused ? video.play().catch(() => {}) : video.pause()));
  return video;
}

function screen(item, view) {
  const marks = marksOf(item);
  let facts = null; // the PC's {fps, rate, existing, frame_count?, seconds?, follow_max_s?}
  let blocked = ""; // the code of a refusal of this clip
  const video = player(item);
  const note = el("div", { class: "harvest-note", role: "alert", hidden: "" });
  const fps = () => facts?.fps || FPS_UNTIL_KNOWN;
  const duration = () => facts?.seconds || (Number.isFinite(video.duration) ? video.duration : 0) || item.duration_s || 0;
  const chosen = () => marks.first !== null && marks.last !== null && marks.last >= marks.first;
  const bar = scrubBar((at) => {
    video.pause();
    video.currentTime = at;
  });
  const act = (text, label, onclick) => el("button", { type: "button", text, "aria-label": label, onclick });
  const mark = (member) => () => {
    marks[member] = Math.round(seenTime(video, fps()) * 1e6) / 1e6;
    keepMarks(item, marks);
    draw();
  };
  const step = (by) => () => stepFrame(video, by, fps(), duration());
  const buttons = [
    act("‹ frame", "Back one frame", step(-1)),
    act("Start", "Start on this frame", mark("first")),
    act("End", "End on this frame", mark("last")),
    act("frame ›", "Forward one frame", step(1)),
  ];
  const harvest = el("button", {
    type: "button",
    class: "primary",
    text: "Harvest…",
    onclick: () => {
      video.pause();
      harvestSheet(
        { item, first: marks.first, last: marks.last, seconds: marks.last + 1 / fps() - marks.first, followMax: facts?.follow_max_s },
        {
          saved: () => {
            Object.assign(marks, { first: null, last: null });
            keepMarks(item, marks);
            draw();
            refreshSection("lanes", 0);
          },
          again: () => ask(),
          // The saved clip has left the Harvest lane, so its own screen there has nothing more to show.
          done: () => (location.hash = from.startsWith(`#/lanes/${LANE}/`) ? `#/lanes/${LANE}` : from),
        },
      );
    },
  });
  const node = el("div", { class: "triage harvest" }, [
    el("div", { class: "stage" }, [video, note, soundButtonFor(item, video)]),
    bar.node,
    el("div", { class: "harvest-marks", role: "group", "aria-label": "Marks" }, buttons),
    el("div", { class: "actions harvest-actions" }, [harvest]),
  ]);
  const alive = () => view.alive() && node.isConnected;

  function draw() {
    bar.draw({ marks, at: video.currentTime || 0, duration: duration(), fps: fps() });
    buttons[1].setAttribute("aria-pressed", String(marks.first !== null));
    buttons[2].setAttribute("aria-pressed", String(marks.last !== null));
    for (const one of buttons) one.disabled = BLOCKS.has(blocked);
    harvest.disabled = Boolean(blocked) || !chosen();
  }

  function tell(text, retry = false) {
    note.replaceChildren(el("span", { text }), ...(retry ? [el("button", { type: "button", text: "Try again", onclick: () => ask() })] : []));
    note.hidden = !text;
  }

  // The facts prepare: an untouched request, answered with the clip's rate or why it cannot be harvested.
  async function ask() {
    blocked = "";
    tell(t("flow.asking"));
    draw();
    try {
      const { record_id: recordId } = await sendRequest({
        control: "motion_harvest",
        target: { item: { library_id: item.library_id, sha256: item.sha256 } },
        params: { step: "prepare" },
        idempotency_key: idempotencyKey(),
      });
      const answer = await waitFor(recordId, alive);
      if (!answer || !alive()) return;
      if (answer.state === "pending") return tell(`${t("flow.silent")} Your marks are kept.`, true);
      const result = answer.receipt?.result?.motion_harvest;
      if (answer.state === "applied" && result?.fps) {
        facts = result;
        tell("");
      } else {
        blocked = result?.code || (["digest_mismatch", "unknown_item"].includes(answer.reason_code) ? "source_changed" : "refused");
        tell(harvestRefusal(answer) || `Not possible: ${refusalText(answer)}`, !BLOCKS.has(blocked));
      }
      draw();
    } catch (error) {
      if (alive()) tell(error.status ? notSent(error) : `${t("flow.gone")} Your marks are kept.`, true);
    }
  }

  // The chosen part loops while the clip plays.
  function follow() {
    if (!node.isConnected) return;
    if (!video.paused) {
      const at = video.currentTime;
      const frame = 1 / fps();
      if (chosen() && !video.seeking && (at >= marks.last + 0.75 * frame || at < marks.first - frame)) video.currentTime = marks.first + 0.25 * frame;
      draw();
    }
    requestAnimationFrame(follow);
  }

  for (const event of ["loadedmetadata", "timeupdate", "seeked", "pause"]) video.addEventListener(event, draw);
  show(heading(item), true, node);
  draw();
  requestAnimationFrame(follow);
  ask();
}

export async function showHarvest(libraryId, view) {
  await loadScopes();
  await Promise.all([refreshSection("review_lists"), refreshSection("lanes")]);
  if (!view.alive()) return;
  const item = opened?.library_id === libraryId ? opened : listed().find((one) => one.library_id === libraryId);
  const nothing = (text) => show("Harvest", true, el("p", { class: "muted", text }));
  if (!item) return nothing("This clip is not on the phone any more.");
  if (!offersHarvest(item)) return nothing("Harvest this clip on the desk.");
  screen(item, view);
}

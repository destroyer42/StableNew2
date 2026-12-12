// AI-LOOK (SR200-7): what the PC's AI saw in the picture on screen: one small chip at the front of its lane line, a
// sheet with the findings and one line in "More info". It only shows: nothing here decides, tags, orders or preselects.
// The PC's "ai_looks" section says what may be shown; a picture the owner has yet to rate is "held_back" and nothing is
// said of its answer. Only the normal single-picture triage draws the chip and keeps the line, so compares, stage pairs
// and ratings, where an answer could lead a blind choice, show neither. A Delete of a picture with findings is offered
// them as reasons (SR200-8): the triage asks once, when the Delete is made, so a look revealed later is never offered.

import { refreshSection, section } from "../../core/catalog.js";
import { closeSheet, el, sheet } from "../../core/dom.js";
import { canQueue, loadScopes } from "../../core/session.js";

const NAME = "ai_looks";
const SHORT = {
  Face: "face",
  Hands: "hands",
  Anatomy: "anatomy",
  Composition: "composition",
  "Rendering artifact": "artifact",
  "General / local issue": "issue",
};
// SMART-REVIEW-200 5.3: the Delete reason a finding stands for; a "General / local issue" matches none.
const REASON = {
  Face: "face",
  Hands: "hands",
  Anatomy: "anatomy",
  Composition: "composition",
  "Rendering artifact": "artifacts",
};
const PLACE = {
  top_left: "top left",
  top: "top",
  top_right: "top right",
  left: "left",
  center: "center",
  right: "right",
  bottom_left: "bottom left",
  bottom: "bottom",
  bottom_right: "bottom right",
  whole_image: "whole picture",
};
const WHY = {
  declined: "the model declined",
  image_unreadable: "the model could not read it",
  timeout: "the model took too long",
  malformed: "the model failed",
  failed: "the model failed",
};

const lookFor = (item) =>
  item.kind === "image" ? (section(NAME)?.body?.items || []).find((entry) => entry.sha256 === item.sha256) : undefined;

const found = (look) => look.findings.map((one) => `${one.category} (${PLACE[one.region] || one.region})`);

// "clean" only for an answer that says so: never for a refusal, an error or a hidden one.
function chipText(look) {
  if (look?.status !== "suggestion") return "";
  if (look.verdict === "clean") return "AI: clean";
  const kinds = [...new Set(look.findings.map((one) => SHORT[one.category] || "issue"))];
  if (!kinds.length) return "";
  return `AI: ${kinds[0]}?${kinds.length > 1 ? ` +${kinds.length - 1}` : ""}`;
}

function lineText(look) {
  if (look?.status === "held_back") return "AI look: hidden until you rate this one";
  if (look?.status === "no_suggestion") return `AI look: ${WHY[look.reason] || WHY.failed}`;
  if (look?.status !== "suggestion") return "";
  const said = look.verdict === "clean" ? "no defect found" : found(look).join(", ");
  return said ? `AI look: ${said} (unverified)` : "";
}

function open(look) {
  const when = new Date(look.looked_at);
  const people = (look.subject_count || "").replace("5_or_more", "5 or more");
  sheet(
    el("h2", { text: "Preview: unverified AI suggestion" }),
    look.verdict === "clean"
      ? el("p", { text: "No defect found." })
      : el("ul", { class: "ailook-findings" }, found(look).map((text) => el("li", { text }))),
    people ? el("p", { text: `People seen: ${people}` }) : null,
    Number.isNaN(when.getTime()) ? null : el("p", { class: "muted", text: `Looked: ${when.toLocaleString()}` }),
    el("p", { class: "muted", text: "It changes nothing: you decide." }),
    el("div", { class: "sheet-actions" }, [el("button", { type: "button", text: "Close", onclick: closeSheet })]),
  );
}

function chip({ item }) {
  const look = lookFor(item);
  const text = chipText(look);
  return text ? el("button", { type: "button", class: "ailook-chip", text, onclick: () => open(look) }) : null;
}

function reasons({ item }) {
  const look = lookFor(item);
  if (look?.status !== "suggestion") return [];
  return [...new Set(look.findings.map((one) => REASON[one.category]).filter(Boolean))];
}

function write(node, look) {
  node.textContent = lineText(look);
  node.hidden = !node.textContent;
}

// The line of the picture's "More info"; hidden while there is nothing to say, and rewritten when the section moves.
function line({ item, other }) {
  if (other || item.kind !== "image") return null;
  const node = el("p", { class: "ailook-line", "data-sha": item.sha256 });
  write(node, lookFor(item));
  return node;
}

async function sync() {
  await loadScopes();
  if (canQueue()) await refreshSection(NAME);
}

export default {
  id: "ailook",
  order: 82, // after More info (80): the triage keeps the first panel and puts this line in it
  start({ bus, slots }) {
    slots.contribute("lane.front", chip);
    slots.contribute("delete.suggest", reasons);
    slots.contribute("item.info", line);
    slots.contribute("home.prepare", () => void sync());
    bus.on("app:started", sync);
    bus.on("app:refresh", sync);
    bus.on("catalog:changed", (name) => {
      if (name !== NAME) return;
      for (const node of document.querySelectorAll(".ailook-line")) {
        write(node, lookFor({ kind: "image", sha256: node.dataset.sha }));
      }
      bus.emit("items:changed"); // the triage draws the lane line, and its chip, again
    });
  },
};

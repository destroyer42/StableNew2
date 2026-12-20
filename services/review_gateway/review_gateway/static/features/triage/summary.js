// PHONE-UX-10: the card that fills the screen after a run's last item: what was kept, favorited and deleted, what has
// not been sent yet, and one button on to the next run that waits, else back to Review.

import { el, show } from "../../core/dom.js";
import { unitDecision } from "../../core/groups.js";
import { t } from "../../core/labels.js";
import { QUEUE_KEY, readList, REJECTED_KEY } from "../../core/outbox.js";
import { readPages } from "../../core/pages.js";
import { forgetPlace } from "../../core/place.js";
import { leaving } from "../../core/router.js";
import { currentTriage, itemsOf, setFilter } from "../../core/store.js";
import { isStream, runName } from "../../core/text.js";
import { chipRow } from "./chips.js";

const RUNS_PAGE = 30;

// The first other run with something to review, newest first: the section this one was opened from, then the rest.
// A stream has no next run: it has just been through everything it holds.
async function nextRun(runId) {
  if (isStream(runId)) return null;
  const { sections } = await readPages("/api/sections", { groups: "1" }, "sections", Infinity);
  const here = leaving(runId, false).split("/")[2];
  const waiting = sections.filter((section) => section.unreviewed).sort((a, b) => (b.id === here) - (a.id === here));
  for (const section of waiting) {
    let after = null;
    do {
      const page = await readPages("/api/runs", { source: section.id, groups: "1" }, "runs", RUNS_PAGE, after);
      const found = page.runs.find((run) => run.run_id !== runId && run.undecided + run.refused > 0);
      if (found) return found.run_id;
      after = page.next;
    } while (after);
  }
  return null;
}

function lines(runId) {
  const decisions = (itemsOf(runId) || []).map(unitDecision);
  const kept = decisions.filter((decision) => decision?.verdict === "keep");
  const favorites = kept.filter((decision) => decision.favorite).length;
  const count = (key, n) => el("p", { text: t(key, { n }), hook: key.replace("triage.summary_", "triage.summary-") });
  const unsent = readList(QUEUE_KEY).length;
  const refused = readList(REJECTED_KEY).length;
  return [
    count("triage.summary_kept", kept.length - favorites),
    count("triage.summary_favorited", favorites),
    count("triage.summary_deleted", decisions.filter((decision) => decision?.verdict === "delete").length),
    unsent ? count("triage.summary_unsent", unsent) : null,
    refused ? count("triage.summary_refused", refused) : null,
  ].filter(Boolean);
}

// The counts again, after something was sent or changed (the chip row, a refusal).
export function updateSummary() {
  const node = document.querySelector(".summary-counts");
  const triage = currentTriage();
  if (node && triage) node.replaceChildren(...lines(triage.runId));
}

export function showSummary(triage) {
  const { runId } = triage;
  forgetPlace();
  let target = "#/";
  const go = () => {
    setFilter("todo");
    location.replace(target); // Back does not return to a finished review
  };
  const button = el("button", { type: "button", class: "primary wide", text: t("triage.summary_looking"), onclick: go, hook: "triage.summary-go" });
  button.disabled = true;
  const card = el("div", { class: "summary-card", hook: "triage.summary" }, [
    el("h2", { text: t(isStream(runId) ? "triage.nothing_more" : "triage.end_of_run") }),
    el("div", { class: "summary-counts" }, lines(runId)),
    button,
  ]);
  show(runName(runId), true, el("div", { class: "triage summary" }, [card, el("div", { class: "last" }, [chipRow()])]));
  nextRun(runId)
    .catch((error) => console.warn("the next run", error))
    .then((found) => {
      if (found) target = `#/triage/${encodeURIComponent(found)}`;
      button.textContent = t(found ? "triage.summary_next" : "triage.summary_back");
      button.disabled = false;
    });
}

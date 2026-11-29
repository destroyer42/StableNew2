// Create > Learning tests: start one on a picture, the PC's proposed next tests (EvidenceProposalPlanner, for the
// Learning baseline's checkpoint) with their "why", and the recent experiments with what Learning makes of them.
// Everything shown is the PC's "learning" section, as text.

import { api } from "../../core/api.js";
import { refreshSection, section } from "../../core/catalog.js";
import { el, show } from "../../core/dom.js";
import { mediaUrl } from "../../core/media.js";
import { canQueue, loadScopes } from "../../core/session.js";
import { loadRun } from "../../core/store.js";
import { askTest } from "./ask.js";
import { openTest } from "./builder.js";

const TITLE = "Learning tests";
const PICTURES = 30;
const GROUPS = 8; // the newest groups looked through
const STATES = {
  draft: "Not queued",
  queued: "Queued",
  running: "Running",
  review: "Ready to rate",
  complete: "Rated",
  failed: "Failed",
  attention: "Needs a look on the PC",
};

const note = (text) => el("p", { class: "muted", text });

async function ready(view, title) {
  show(title, true, note("Asking the PC…"));
  await loadScopes();
  if (!canQueue()) {
    view.alive() && show(title, true, note("This phone may not queue work on the PC."));
    return null;
  }
  await refreshSection("learning");
  if (!view.alive()) return null;
  const body = section("learning")?.body;
  if (!body || !body.variables.length) {
    show(title, true, note("StableNew on the PC has not offered Learning tests yet."));
    return null;
  }
  return body;
}

function proposalCard(proposal) {
  const go = () =>
    askTest("Suggested test", { control: "learning_proposal", target: { proposal: proposal.id }, params: {} }, () => {});
  return el("article", { class: "learn-card" }, [
    el("h3", { text: proposal.title }),
    proposal.why ? el("p", { class: "muted", text: proposal.why }) : null,
    el("div", { class: "learn-card-foot" }, [
      el("span", { text: `${proposal.images} pictures · ${proposal.job_count} jobs` }),
      el("button", { type: "button", text: "Queue…", onclick: go }),
    ]),
  ]);
}

function experimentRow(experiment) {
  const state = STATES[experiment.state] || experiment.state;
  const rated = experiment.images ? ` · ${experiment.rated} of ${experiment.images} rated` : "";
  const rate =
    experiment.rate && experiment.rated < experiment.images
      ? el("button", { type: "button", text: "Rate", onclick: () => (location.hash = `#/rate/${experiment.rate}`) })
      : null;
  return el("article", { class: "learn-row" }, [
    el("div", { class: "learn-row-text" }, [
      el("strong", { text: experiment.title }),
      el("span", { class: "muted", text: `${state}${rated}${experiment.outcome ? ` · ${experiment.outcome}` : ""}` }),
    ]),
    rate,
  ]);
}

export async function showTests(view) {
  const body = await ready(view, TITLE);
  if (!body) return;
  const start = el("button", {
    type: "button",
    class: "wide primary",
    text: "Test a setting on a picture",
    onclick: () => (location.hash = "#/create/tests/picture"),
  });
  show(
    TITLE,
    true,
    start,
    el("h2", { text: "Suggested tests" }),
    note(body.model ? `For ${body.model}, the checkpoint of the Learning baseline on the PC.` : "No checkpoint is set on the PC."),
    ...(body.proposals.length ? body.proposals.map(proposalCard) : [note("Nothing is proposed for it now.")]),
    el("h2", { text: "Recent tests" }),
    ...(body.experiments.length ? body.experiments.map(experimentRow) : [note("No tests yet.")]),
  );
}

async function recentPictures() {
  const found = [];
  const { runs } = await api("/api/runs");
  for (const run of runs.slice(0, GROUPS)) {
    found.push(...(await loadRun(run.run_id)).filter((item) => item.kind === "image"));
    if (found.length >= PICTURES) break;
  }
  return found.slice(0, PICTURES);
}

// Create > Learning tests > Test a setting on a picture: one of the recent pictures.
export async function showPicker(view) {
  const title = "Test a setting";
  if (!(await ready(view, title))) return;
  let pictures = [];
  try {
    pictures = await recentPictures();
  } catch {
    return view.alive() && show(title, true, note("The gateway is not reachable from this phone."));
  }
  if (!view.alive()) return;
  const tiles = pictures.map((item, index) =>
    el(
      "button",
      { type: "button", class: "learn-pick", "aria-label": `Test a setting on picture ${index + 1}`, onclick: () => openTest(item) },
      [el("img", { src: mediaUrl(item, "thumb"), alt: "", loading: "lazy" })],
    ),
  );
  show(
    title,
    true,
    note(pictures.length ? "Pick the picture whose recipe to test." : "There are no pictures to start from yet."),
    el("div", { class: "learn-grid" }, tiles),
  );
}

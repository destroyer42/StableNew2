// Create > Learning tests: start one on a picture, the PC's proposed next tests (EvidenceProposalPlanner, for the
// Learning baseline's checkpoint) with their "why", and the recent experiments with what Learning makes of them.
// Everything shown is the PC's "learning" section, as text.

import { api } from "../../core/api.js";
import { refreshSection, section } from "../../core/catalog.js";
import { closeSheet, el, show, toast } from "../../core/dom.js";
import { canQueue, loadScopes } from "../../core/session.js";
import { slots } from "../../core/slots.js";
import { loadRun } from "../../core/store.js";
import { askTest } from "./ask.js";
import { openTest, pictureGrid, testSources } from "./builder.js";
import { act, storedPictures } from "./learned.js";
import { listedTasks } from "./open.js";

const TITLE = "Learning tests";
const PICTURES = 30;
const GROUPS = 8; // the newest groups looked through, where the gateway cannot list recent pictures
const STATES = {
  draft: "Not queued",
  queued: "Queued",
  running: "Running",
  review: "Ready to rate",
  complete: "Rated",
  closed: "Closed",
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
    show(title, true, note("The PC has not offered Learning tests yet."));
    return null;
  }
  return body;
}

function proposalCard(proposal) {
  const go = () =>
    askTest("Suggested test", { control: "learning_proposal", target: { proposal: proposal.id }, params: {} }, (refusal) => {
      closeSheet(); // there is no form to go back to: the list is under the sheet
      if (refusal) toast(refusal);
    });
  return el("article", { class: "learn-card" }, [
    el("h3", { text: proposal.title }),
    proposal.why ? el("p", { class: "muted", text: proposal.why }) : null,
    el("div", { class: "learn-card-foot" }, [
      el("span", { text: `${proposal.images} pictures · ${proposal.job_count} jobs` }),
      el("button", { type: "button", text: "Queue…", onclick: go }),
    ]),
  ]);
}

// ``send`` (LEARN-PHONE-RATE): a finished experiment with no sitting is sent to To rate with the "learned" control's
// own ``rate`` act, as the Learned screen's "Finish or close" card does.
function experimentRow(experiment, finish) {
  const state = STATES[experiment.state] || experiment.state;
  const rated = experiment.images ? ` · ${experiment.rated} of ${experiment.images} rated` : "";
  const status = el("span", { class: "muted learn-row-rate", text: experiment.pc || "" });
  const acts = el("div", { class: "learned-acts learn-row-acts" });
  const rate = () =>
    el("button", { type: "button", text: "Rate", onclick: () => (location.hash = `#/rate/${experiment.rate}`) });
  const waiting = experiment.rate && experiment.rated < experiment.images;
  if (finish && experiment.send) {
    const request = { target: { proposal: finish }, params: { act: "rate", experiment: experiment.id, revision: experiment.send } };
    const send = () => act("Send to To rate", request, true, true, "learning");
    acts.append(el("button", { type: "button", class: "primary", text: "Send to To rate", onclick: send }));
  } else if (waiting && !finish) {
    acts.append(rate()); // an older PC: its sitting is offered as before
  }
  const node = el("article", { class: "learn-row", "data-experiment": experiment.id }, [
    el("div", { class: "learn-row-text" }, [
      el("strong", { text: experiment.title }),
      el("span", { class: "muted", text: `${state}${rated}${experiment.outcome ? ` · ${experiment.outcome}` : ""}` }),
      status,
    ]),
    acts,
  ]);
  // The PC prepares a sitting's pictures for a few minutes before To rate has it.
  const listed = (tasks) => {
    if (!finish || !waiting) return;
    const ready = tasks === null || tasks.has(experiment.rate);
    status.textContent = ready ? "" : "Preparing the pictures for the phone…";
    acts.replaceChildren(...(ready ? [rate()] : []));
  };
  return { node, listed };
}

export async function showTests(view) {
  if (await ready(view, TITLE)) draw();
}

// The PC's section moved while the list is open (a sitting was made or answered).
export const redrawTests = () => {
  if (location.hash === "#/create/tests" && section("learning")?.body?.variables?.length) draw();
};

function draw() {
  const body = section("learning").body;
  const rows = body.experiments.map((experiment) => experimentRow(experiment, body.finish));
  if (body.finish && body.experiments.some((experiment) => experiment.rate)) {
    listedTasks().then((tasks) => rows.forEach((row) => row.listed(tasks)));
  }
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
    ...slots.render("model.links", { hook: "learn.models" }),
    el("h2", { text: "Suggested tests" }),
    note(body.model ? `For ${body.model}, the checkpoint of the Learning baseline on the PC.` : "No checkpoint is set on the PC."),
    ...(body.proposals.length ? body.proposals.map(proposalCard) : [note("Nothing is proposed for it now.")]),
    el("h2", { text: "Recent tests" }),
    ...(rows.length ? rows.map((row) => row.node) : [note("No tests yet.")]),
  );
}

// LEARNED-FIX-1: the gateway's recent pictures are there even when the newest groups are all clips.
async function recentPictures() {
  const stored = await storedPictures({ limit: PICTURES });
  if (stored) return testSources(stored);
  const found = [];
  const { runs } = await api("/api/runs");
  for (const run of runs.slice(0, GROUPS)) {
    found.push(...testSources(await loadRun(run.run_id)));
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
    return view.alive() && show(title, true, note("The PC is not reachable from this phone."));
  }
  if (!view.alive()) return;
  show(
    title,
    true,
    note(pictures.length ? "Pick the picture whose settings to test." : "There are no pictures to start from yet."),
    pictureGrid(pictures, "Test a setting on picture", (item) => openTest(item)),
  );
}

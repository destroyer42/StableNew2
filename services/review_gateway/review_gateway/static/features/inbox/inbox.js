// The home screen, a section's runs, a run's grid and batch select.

import { api } from "../../core/api.js";
import { el, show } from "../../core/dom.js";
import { downloadControl, downloadsBlock } from "../../core/downloads-view.js";
import { downloads, whenKnown } from "../../core/downloads.js";
import { isStageGroup, unitDecision } from "../../core/groups.js";
import { LABELS, t } from "../../core/labels.js";
import { refreshLists } from "../../core/lists.js";
import { mediaUrl } from "../../core/media.js";
import { moreButton, readPages } from "../../core/pages.js";
import { route, setSection } from "../../core/router.js";
import { narrow } from "../../core/select.js";
import { loadScopes } from "../../core/session.js";
import { readSetting, writeSetting } from "../../core/settings.js";
import { slots } from "../../core/slots.js";
import { currentFilter, firstPage, itemsOf, key, loadRun, moreOfRun, needsReview, runCounts, setFilter, setGroupName } from "../../core/store.js";
import { SECTIONS, runName } from "../../core/text.js";
import { gallery, noMatch, thumbUrl, typed, viewBar, viewState } from "../../core/view.js";
import { cancelBatchButton } from "../../core/batchcancel.js";
import { bulkBar } from "./bulk.js";
import { needsStrip } from "./needs.js";
import { reviewStart } from "./start.js";
import { isSelected, selectBar, selectHeader, selectable, selecting, startSelecting, stepThrough } from "./select.js";

const SEEN_KEY = "rg.seen"; // section -> the gateway's time when this phone last opened it
const COUNT_KEY = "rg.count"; // "new" shows what arrived since then; otherwise what is left to review
const RUNS_PAGE = 30;
const runsRead = new Map(); // section -> how many of its runs have been read, so it comes back as long

function countChip(count, label, kind = "") {
  return count ? el("span", { class: `chip ${kind}`, text: `${count} ${label}` }) : null;
}

function runCard(run) {
  const covers = el(
    "div",
    { class: "covers" },
    run.covers.map((cover) =>
      el("img", { src: mediaUrl(cover, "thumb"), loading: "lazy", decoding: "async", alt: "" }),
    ),
  );
  const open = () => (location.hash = `#/run/${encodeURIComponent(run.run_id)}`);
  const waiting = run.undecided + run.refused; // a refused decision has to be made again
  const review = waiting
    ? el("button", {
        type: "button",
        class: "open primary",
        text: t("inbox.review_n", { n: waiting }),
        hook: "inbox.run-review",
        onclick: (event) => {
          event.stopPropagation();
          setFilter("todo");
          location.hash = `#/triage/${encodeURIComponent(run.run_id)}`;
        },
      })
    : null;
  if (run.kind === "batch" && run.name) setGroupName(run.run_id, run.name);
  return el("section", { class: "run", tabindex: "0", "data-anchor": run.run_id, onclick: open, hook: "inbox.run" }, [
    el("h2", { text: runName(run.run_id) }),
    run.kind === "batch" ? el("p", { class: "muted", text: t("core.batch") }) : null,
    el("div", { class: "counts" }, [
      countChip(waiting, LABELS.inbox.chip.to_review, "todo"),
      countChip(run.keep, LABELS.inbox.chip.kept),
      countChip(run.favorite, LABELS.inbox.chip.favorite),
      countChip(run.delete, LABELS.inbox.chip.deleted),
      countChip(run.rework, LABELS.inbox.chip.rework),
      countChip(run.held, LABELS.inbox.chip.lanes),
      countChip(run.pending, LABELS.inbox.chip.pending),
      countChip(run.applied, LABELS.inbox.chip.applied),
      countChip(run.refused, LABELS.inbox.chip.refused, "refused"),
    ]),
    covers,
    review,
    downloadControl(run.run_id, waiting),
  ]);
}

function reviewAllButton(count, runId) {
  if (!count) return null;
  const open = () => {
    setFilter("todo");
    location.hash = `#/triage/${runId}`;
  };
  return el("button", { type: "button", class: "primary wide", text: t("inbox.review_all", { n: count }), onclick: open, hook: "inbox.review-all" });
}

function sectionRow(entry, countNew) {
  const count = countNew ? entry.new : entry.unreviewed;
  const label = SECTIONS[entry.id] || SECTIONS.other;
  return el(
    "button",
    {
      type: "button",
      class: "folder",
      "data-anchor": entry.id,
      "aria-label": t(countNew ? "inbox.section_new" : "inbox.section_todo", { section: label, n: count }),
      hook: `inbox.section-${entry.id}`,
      onclick: () => (location.hash = `#/section/${entry.id}`),
    },
    [
      el("span", { class: "folder-icon", "aria-hidden": "true", text: "📁" }),
      el("span", { class: "folder-name", text: label }),
      count ? el("span", { class: "chip todo", text: String(count) }) : null,
    ],
  );
}

// PHONE-UX-24: no answer from the gateway, but there are downloaded runs to go on with.
async function showOffline(view, error) {
  await whenKnown();
  if (!(error.offline || error.status >= 500) || !downloads().length) throw error;
  if (!view.alive()) return;
  show(
    t("core.review"),
    false,
    el("p", { class: "muted", text: t("download.offline_home"), hook: "inbox.offline" }),
    downloadsBlock(),
    el("button", { type: "button", class: "wide", text: t("core.try_again"), onclick: route, hook: "core.try-again" }),
  );
}

// The home screen: one row per source of outputs. The top row is where other review tabs sit.
export async function showHome(view) {
  const seen = readSetting(SEEN_KEY, {});
  const query = { ...seen, groups: "1" }; // LANES-I: a stage group counts once
  const read = await readPages("/api/sections", query, "sections", Infinity).catch((error) => showOffline(view, error));
  if (!read) return;
  const { sections, totals } = read;
  await loadScopes();
  refreshLists(); // REVIEW-LANES: kept for the chips; nothing waits for it
  const status = await api("/api/status").catch(() => null); // extra: the home screen shows without it
  await Promise.all(slots.ask("home.prepare"));
  if (!view.alive()) return;
  const countNew = readSetting(COUNT_KEY, "todo") === "new";
  const counting = (value, text) =>
    el("button", {
      type: "button",
      text,
      hook: `inbox.count-${value}`,
      "aria-pressed": String((value === "new") === countNew),
      onclick: () => {
        writeSetting(COUNT_KEY, value);
        route();
      },
    });
  const content = sections.length
    ? [
        el("div", { class: "tools counting" }, [counting("todo", t("inbox.count_todo")), counting("new", t("inbox.count_new"))]),
        ...sections.map((entry) => sectionRow(entry, countNew)),
      ]
    : [el("p", { class: "muted", text: t("inbox.nothing_yet"), hook: "inbox.nothing-yet" })];
  // Above the folders. Eval clips are rated under To rate, never a folder here.
  const needs = needsStrip({ status });
  const below = slots.render("review.home", { status, sections }); // after the folders
  show(t("core.review"), false, ...[needs, downloadsBlock(), ...reviewStart(sections, totals), ...content, ...below].filter(Boolean));
}

export async function showSection(name, view) {
  const clock = await api("/api/status").catch(() => null); // asked first: nothing arriving meanwhile counts as seen
  const read = (want, after) => readPages("/api/runs", { source: name, groups: "1" }, "runs", want, after); // a stage group counts once
  let { runs, next, totals } = await read(Math.max(RUNS_PAGE, runsRead.get(name) || 0));
  if (!view.alive()) return;
  runsRead.set(name, runs.length);
  setSection(name);
  if (clock) writeSetting(SEEN_KEY, { ...readSetting(SEEN_KEY, {}), [name]: clock.now });
  const waiting = totals.undecided + totals.refused;
  const content = runs.length ? runs.map(runCard) : [el("p", { class: "muted", text: t("inbox.nothing_here"), hook: "inbox.nothing-here" })];
  if (next) {
    content.push(
      moreButton(async (node) => {
        const page = await read(RUNS_PAGE, next);
        if (!node.isConnected) return;
        next = page.next;
        runsRead.set(name, runsRead.get(name) + page.runs.length);
        node.before(...page.runs.map(runCard));
        if (!next) node.remove();
      }),
    );
  }
  show(SECTIONS[name], true, ...[reviewAllButton(waiting, `all:${name}`), ...content].filter(Boolean));
}

const STATE_BADGES = { unsent: "…", pending: "⏳", applied: "✓", refused: "!", rejected: "!", rework: "↻" };

function tile(runId, item, look) {
  const decision = unitDecision(item);
  const classes = ["tile"];
  if (decision) classes.push(decision.favorite ? "favorite" : decision.verdict);
  const chosen = isSelected(item);
  if (chosen) classes.push("selected");
  const label =
    (decision?.verdict === "hold"
      ? t("inbox.held_state", { state: item.state })
      : item.state === "rework" ? t("inbox.rework_state") : decision ? `${decision.verdict}, ${item.state}` : t("inbox.undecided_state")) +
    (isStageGroup(item) ? t("inbox.versions", { n: item.group.members.length }) : "");
  const node = el(
    "button",
    {
      type: "button",
      class: classes.join(" "),
      "data-anchor": item.library_id,
      "aria-label": `${item.kind}, ${label}${chosen ? t("inbox.selected_state") : ""}`,
      hook: "inbox.tile",
      ...(selecting(runId) ? { "aria-pressed": String(chosen) } : {}),
    },
    [
      chosen ? el("span", { class: "badge chosen", text: "✓" }) : null,
      el("img", { src: thumbUrl(item, look), loading: "lazy", decoding: "async", alt: "" }),
      item.kind === "video" ? el("span", { class: "badge play", text: "▶" }) : null,
      // LANES-I: a job's stage versions are one tile, its final, with the number of versions.
      isStageGroup(item) ? el("span", { class: "badge versions", text: String(item.group.members.length) }) : null,
      STATE_BADGES[item.state]
        ? el("span", { class: `badge state ${item.state}`, text: STATE_BADGES[item.state] })
        : null,
      ...slots.render("tile.marks", { item }),
    ],
  );
  const open = () => (location.hash = `#/triage/${encodeURIComponent(runId)}/${item.library_id}`);
  selectable(node, runId, item, open, () => renderGrid(runId));
  return node;
}

let gridRun = null; // the run whose grid is on screen

// Undo took decisions back: a grid on screen shows them as they were.
export function gridUndone() {
  if (gridRun !== null && document.querySelector("#view .grid, #view .view-none")) renderGrid(gridRun);
}

export function leaveGrid() {
  gridRun = null; // a selection ends with its screen (core/select.js)
}

function batchRow(batchId) {
  const cancel = cancelBatchButton(batchId);
  return cancel ? el("div", { class: "tools" }, [el("span", { class: "grow" }), cancel]) : null;
}

export function renderGrid(runId) {
  gridRun = runId;
  const items = itemsOf(runId) || [];
  const counts = runCounts(runId);
  const choosing = selecting(runId);
  const todo = items.filter(needsReview);
  const base = currentFilter() === "todo" && counts.todo ? todo : items;
  const look = viewState();
  const shown = typed(base, items, look); // GALLERY-VIEW: what the type filter leaves; the buttons act on this, Delete this run on all
  const keepable = typed(todo, items, look);
  const toggle = (value, text) =>
    el("button", {
      type: "button",
      text,
      hook: `inbox.grid-${value}`,
      "aria-pressed": String(value === (base === todo ? "todo" : "all")),
      onclick: () => {
        setFilter(value);
        renderGrid(runId);
      },
    });
  const y = window.scrollY; // drawn again for each tap in select mode: the grid stays where it was
  const change = () => {
    if (choosing) narrow(typed(base, items, viewState()).map(key)); // nothing hidden stays chosen
    else renderGrid(runId);
    window.scrollTo(0, y);
  };
  // Drawn again with what has arrived since, where the reader stands.
  const redrawHere = () => {
    const at = window.scrollY;
    renderGrid(runId);
    window.scrollTo(0, at);
  };
  const redrawMore = async (node) => {
    await moreOfRun(runId);
    if (node.isConnected) redrawHere();
  };
  show(
    runName(runId),
    true,
    choosing ? selectHeader(shown) : null,
    choosing ? null : el("div", { class: "tools" }, [
      toggle("todo", t("inbox.grid_todo", { n: counts.todo })),
      toggle("all", t("inbox.grid_all", { n: counts.all })),
      el("span", { class: "grow" }),
      items.length ? stepThrough(shown) : null,
      items.length
        ? el("button", { type: "button", text: t("inbox.select"), hook: "inbox.grid-select", onclick: () => startSelecting(runId, () => renderGrid(runId)) })
        : null,
      items.length
        ? el("button", {
            type: "button",
            class: "primary",
            text: t("core.review"),
            hook: "inbox.grid-review",
            onclick: () => (location.hash = `#/triage/${encodeURIComponent(runId)}`),
          })
        : null,
    ]),
    // PB-5: a batch's group can have its waiting jobs cancelled (when the PC takes that).
    !choosing && runId.startsWith("batch:") ? batchRow(runId.slice("batch:".length)) : null,
    choosing ? null : bulkBar(runId, { items, keepable, counts, here: () => gridRun === runId, redraw: () => renderGrid(runId), filtered: look.type !== "all" }),
    items.length ? viewBar(items, { list: false, change }) : null,
    !items.length
      ? el("p", { class: "muted", text: t("inbox.nothing_here"), hook: "inbox.nothing-here" })
      : shown.length
        ? gallery(shown.map((item) => tile(runId, item, look)), look, "grid")
        : counts.more ? null : noMatch(look, change),
    counts.more ? moreButton(redrawMore) : null,
    items.length && !choosing ? el("p", { class: "muted select-hint", text: t("inbox.hold_hint"), hook: "inbox.select-hint" }) : null,
    choosing ? selectBar(items, () => renderGrid(runId), shown) : null,
  );
  if (choosing) window.scrollTo(0, y);
  // A type filter and a selection look at every entry: the rest is read and the grid drawn again.
  if (counts.more && (choosing || look.type !== "all")) {
    loadRun(runId).then(
      () => gridRun === runId && redrawHere(),
      (error) => console.warn("the whole run", error), // "Show more" is there to try again
    );
  }
}

export async function showRun(runId, view) {
  await (viewState().type === "all" ? firstPage(runId) : loadRun(runId));
  if (view.alive()) renderGrid(runId);
}

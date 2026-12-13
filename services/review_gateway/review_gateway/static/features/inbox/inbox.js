// The home screen, a section's runs, a run's grid, "Keep the rest", "Delete this run" and batch select.

import { api } from "../../core/api.js";
import { closeSheet, el, sheet, show, toast } from "../../core/dom.js";
import { groupChoices, isHeld, isStageGroup, memberNeedsReview, membersOf, unitDecision } from "../../core/groups.js";
import { LABELS, t } from "../../core/labels.js";
import { refreshLists } from "../../core/lists.js";
import { mediaUrl } from "../../core/media.js";
import { queueDecision, releaseHeld } from "../../core/outbox.js";
import { route, setSection } from "../../core/router.js";
import { narrow } from "../../core/select.js";
import { loadScopes } from "../../core/session.js";
import { readSetting, writeSetting } from "../../core/settings.js";
import { slots } from "../../core/slots.js";
import { currentFilter, itemsOf, key, loadRun, needsReview, setFilter, setGroupName } from "../../core/store.js";
import { SECTIONS, runName } from "../../core/text.js";
import { gallery, noMatch, thumbUrl, typed, viewBar, viewState } from "../../core/view.js";
import { cancelBatchButton } from "../../core/batchcancel.js";
import { isSelected, selectBar, selectHeader, selectable, selecting, stepThrough } from "./select.js";

const SEEN_KEY = "rg.seen"; // section -> the gateway's time when this phone last opened it
const COUNT_KEY = "rg.count"; // "new" shows what arrived since then; otherwise what is left to review

// "Keep the rest" and "Delete this run": one ordinary decision per item, never for one already sent for rework. A stage
// group (LANES-I) is one of them: Keep keeps its final and sets the others aside, Delete deletes every member; only
// members still to review are decided.
function decideAll(runId, items, verdict) {
  releaseHeld();
  for (const item of items) {
    if (isStageGroup(item)) {
      const choices = groupChoices(item, verdict === "keep" ? "final" : "neither");
      for (const [member, chosen, favorite, tags, extra] of choices.filter(([member]) => memberNeedsReview(member))) {
        queueDecision(member, chosen, favorite, tags, 0, extra);
      }
      continue;
    }
    const tags = item.decision ? item.decision.tags : [];
    queueDecision(item, verdict, false, verdict === "keep" ? tags : tags.filter((tag) => tag !== "needs_fix"));
  }
  toast(t(verdict === "keep" ? "inbox.kept" : "inbox.deleted", { n: items.length }));
  renderGrid(runId);
}

// A stage group by its unit decision (LANES-I): kept when any member is.
const isKept = (item) => unitDecision(item)?.verdict === "keep" && item.state !== "refused";
const isDeleted = (item) => unitDecision(item)?.verdict === "delete" && item.state !== "refused";
// LANE-FREE: an item waiting in a lane is not swept up with the rest of its run.
const deletable = (item) => !isKept(item) && !isDeleted(item) && !isHeld(item) && item.state !== "rework";

function confirmDeleteRun(runId, items) {
  const kept = items.filter(isKept).length;
  const reworked = items.filter((item) => item.state === "rework").length;
  const held = items.filter(isHeld).length;
  const stay = [
    kept ? t("inbox.kept", { n: kept }) : "",
    reworked ? t("inbox.in_rework", { n: reworked }) : "",
    held ? t("inbox.in_lanes", { n: held }) : "",
  ]
    .filter(Boolean)
    .join(t("core.and"));
  const targets = items.filter(deletable);
  const hidden = targets.length - typed(targets, items, viewState()).length; // GALLERY-VIEW: the whole run goes, so say it
  const warnings = slots.ask("delete.warn", { items: targets.flatMap(membersOf) }).filter(Boolean);
  sheet(
    el("h2", { text: t("inbox.delete_question", { n: targets.length }), hook: "inbox.delete-title" }),
    el("p", { text: `${t("inbox.delete_archive")}${stay ? t("inbox.stay", { list: stay }) : ""}`, hook: "inbox.delete-text" }),
    ...(hidden ? [el("p", { class: "hidden-too", hook: "inbox.hidden-too", text: t(hidden === 1 ? "inbox.hidden_one" : "inbox.hidden_many", { n: hidden }) })] : []),
    ...warnings.map((warning) => el("p", { text: warning.text })),
    el("div", { class: "sheet-actions" }, [
      el("button", { type: "button", text: t("core.cancel"), onclick: closeSheet, hook: "inbox.delete-cancel" }),
      el("button", {
        type: "button",
        class: "primary",
        text: t("inbox.delete_button", { n: targets.length }),
        hook: "inbox.delete-confirm",
        onclick: () => {
          closeSheet();
          decideAll(runId, targets, "delete");
        },
      }),
    ]),
  );
}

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

// The home screen: one row per source of outputs. The top row is where other review tabs sit.
export async function showHome(view) {
  const seen = readSetting(SEEN_KEY, {});
  const query = new URLSearchParams({ ...seen, groups: "1" }).toString(); // LANES-I: a stage group counts once
  const { sections } = await api(`/api/sections?${query}`);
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
  const waiting = sections.reduce((sum, entry) => sum + entry.unreviewed, 0);
  const content = sections.length
    ? [
        el("div", { class: "tools counting" }, [counting("todo", t("inbox.count_todo")), counting("new", t("inbox.count_new"))]),
        ...sections.map((entry) => sectionRow(entry, countNew)),
      ]
    : [el("p", { class: "muted", text: t("inbox.nothing_yet"), hook: "inbox.nothing-yet" })];
  // Above the folders: the PC's state, what waits for it, and To rate. Eval clips are rated there, never a folder here.
  const above = slots.render("home.top", { status });
  const lanes = slots.render("review.home", { status, sections }); // REVIEW-LANES: the Lanes row, after the folders (and CR-2's clips row)
  const below = slots.render("home.bottom");
  show(t("core.review"), false, ...[...above, reviewAllButton(waiting, "all"), ...content, ...lanes, ...below].filter(Boolean));
}

export async function showSection(name, view) {
  const clock = await api("/api/status").catch(() => null); // asked first: nothing arriving meanwhile counts as seen
  const { runs } = await api(`/api/runs?source=${encodeURIComponent(name)}&groups=1`); // a stage group counts once
  if (!view.alive()) return;
  setSection(name);
  if (clock) writeSetting(SEEN_KEY, { ...readSetting(SEEN_KEY, {}), [name]: clock.now });
  const waiting = runs.reduce((sum, run) => sum + run.undecided + run.refused, 0);
  const content = runs.length ? runs.map(runCard) : [el("p", { class: "muted", text: t("inbox.nothing_here"), hook: "inbox.nothing-here" })];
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
  const choosing = selecting(runId);
  const todo = items.filter(needsReview);
  const base = currentFilter() === "todo" && todo.length ? todo : items;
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
  show(
    runName(runId),
    true,
    choosing ? selectHeader(shown) : null,
    choosing ? null : el("div", { class: "tools" }, [
      toggle("todo", t("inbox.grid_todo", { n: todo.length })),
      toggle("all", t("inbox.grid_all", { n: items.length })),
      el("span", { class: "grow" }),
      items.length ? stepThrough(shown) : null,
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
    !choosing && (items.some(needsReview) || items.some(deletable))
      ? el("div", { class: "tools bulk" }, [
          keepable.length
            ? el("button", { type: "button", text: t("inbox.keep_rest", { n: keepable.length }), onclick: () => decideAll(runId, keepable, "keep"), hook: "inbox.keep-rest" })
            : null,
          el("span", { class: "grow" }),
          items.some(deletable)
            ? el("button", { type: "button", text: t("inbox.delete_run"), onclick: () => confirmDeleteRun(runId, items), hook: "inbox.delete-run" })
            : null,
        ])
      : null,
    items.length ? viewBar(items, { list: false, change }) : null,
    !items.length
      ? el("p", { class: "muted", text: t("inbox.nothing_here"), hook: "inbox.nothing-here" })
      : shown.length
        ? gallery(shown.map((item) => tile(runId, item, look)), look, "grid")
        : noMatch(look, change),
    items.length && !choosing ? el("p", { class: "muted select-hint", text: t("inbox.hold_hint"), hook: "inbox.select-hint" }) : null,
    choosing ? selectBar(items, () => renderGrid(runId), shown) : null,
  );
  if (choosing) window.scrollTo(0, y);
}

export async function showRun(runId, view) {
  await loadRun(runId);
  if (view.alive()) renderGrid(runId);
}

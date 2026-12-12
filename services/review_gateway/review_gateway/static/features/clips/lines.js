// PHONE-BATCH-MOTION: a motion line for each picture (Make clips) or clip (Continue, Again with changes) of a
// selection, as the "Each picture" list of Motion ideas: a thumbnail, a one-line box, the AI's ideas for it and a way to
// ask again. "Suggest" asks for the items without a line one at a time (the PC's AI is single-flight). The first idea
// fills an empty box and never one the owner wrote in. A line only fills the form: the PC's summary and Queue come after
// it, and an empty box leaves the sheet's own motion words. The lines are kept on this phone for the same selection, so
// closing the sheet or coming Back from the summary loses none.

import { askOnce, stopAsk } from "../../core/aiask.js";
import { el } from "../../core/dom.js";
import { mediaUrl } from "../../core/media.js";
import { readSetting, writeSetting } from "../../core/settings.js";

const LINE_MAX = 300; // the PC's limit on motion words
const IDEAS = 3;
const KEPT = "rg.section.motion-lines"; // wiped with the PC's sections when the pairing ends
const KEEP_MS = 24 * 60 * 60 * 1000;
const KEEP_MAX = 5; // selections

const idOf = (item) => `${item.library_id}/${item.sha256}`;
const plain = (text) => String(text || "").replace(/[\u0000-\u001f\u007f]+/g, " ").replace(/\s+/g, " ").trim();
const many = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;
const button = (text, onclick, extra = {}) => el("button", { type: "button", text, onclick, ...extra });

function drafts() {
  const found = readSetting(KEPT, []);
  return Array.isArray(found) ? found.filter((draft) => Date.now() - draft?.at < KEEP_MS) : [];
}

// ``form``: the clip form the lines are for (the AI is asked for it); ``noun``: "picture" or "clip".
export function motionLines(items, form, noun) {
  const key = [form, ...items.map(idOf).sort()].join("|");
  const stored = drafts().find((draft) => draft.key === key)?.lines || {};
  // Said outside the list, so that lines are never used unseen; it is on the page whenever the form is.
  const note = el("p", { class: "muted motion-own", role: "status" });
  const progress = el("p", { class: "muted", role: "status" });
  let run = null; // the asking that is going on: {stopped, record}
  let rows = [];

  const save = () => {
    const lines = {};
    for (const row of rows) {
      if (row.input.value || row.ideas.length) lines[idOf(row.item)] = { words: row.input.value, ideas: row.ideas };
    }
    const others = drafts().filter((draft) => draft.key !== key);
    writeSetting(KEPT, Object.keys(lines).length ? [{ key, at: Date.now(), lines }, ...others].slice(0, KEEP_MAX) : others);
  };
  const written = () => rows.filter((row) => plain(row.input.value));
  const empty = () => rows.length - written().length;

  const suggest = button("", () => void ask(rows.filter((row) => !plain(row.input.value)), true), { class: "primary line-suggest" });
  const stop = button("Stop", () => halt("Stopped."), { hidden: "" });
  const clear = button("Clear all", () => {
    for (const row of rows) {
      row.input.value = "";
      row.status.textContent = "";
    }
    progress.textContent = "";
    changed();
  });

  const draw = () => {
    const count = written().length;
    note.textContent = count
      ? `${many(count, noun)} ${count === 1 ? "has its" : "have their"} own motion line (Motion ideas ▸ Each ${noun}).`
      : "";
    suggest.textContent = empty() ? `Suggest ${many(empty(), "line")} ✦` : `Every ${noun} has a line`;
    suggest.disabled = Boolean(run) || !empty();
    stop.hidden = !run;
    clear.hidden = Boolean(run) || !count;
    for (const row of rows) row.again.disabled = Boolean(run);
  };
  const changed = () => {
    save();
    draw();
  };

  rows = items.map((item, index) => {
    const number = index + 1;
    const line = stored[idOf(item)] || {};
    const row = { item, number, ideas: [] };
    row.input = el("input", { type: "text", maxlength: String(LINE_MAX), placeholder: "Empty: the Motion words", "aria-label": `Motion line for ${noun} ${number}` });
    row.input.value = typeof line.words === "string" ? line.words : "";
    row.input.addEventListener("input", changed);
    row.picks = el("div", { class: "line-ideas" });
    row.status = el("p", { class: "muted line-status", role: "status" });
    row.again = button("✦", () => void ask([row], false), { "aria-label": `Ask the AI about ${noun} ${number}`, class: "line-again" });
    row.show = (ideas) => {
      row.ideas = ideas.filter((idea) => typeof idea === "string" && idea).slice(0, IDEAS);
      row.picks.replaceChildren(
        ...row.ideas.map((idea) =>
          button(idea, () => {
            row.input.value = idea.slice(0, LINE_MAX);
            changed();
          }, { class: "line-idea" }),
        ),
      );
    };
    row.show(Array.isArray(line.ideas) ? line.ideas : []);
    row.node = el("div", { class: "line-row" }, [
      el("img", { src: mediaUrl(item, "thumb"), alt: `${noun} ${number}`, loading: "lazy" }),
      el("div", { class: "line-words" }, [el("div", { class: "line-box" }, [row.input, row.again]), row.picks, row.status]),
    ]);
    return row;
  });

  function halt(said) {
    if (!run) return;
    run.stopped = true;
    if (run.record) stopAsk(run.record);
    run = null;
    progress.textContent = said;
    for (const row of rows) if (row.status.textContent === "Asking the AI…") row.status.textContent = "";
    draw();
  }

  // ``targets`` one after another. ``onlyEmpty``: one the owner has written in meanwhile is passed over.
  async function ask(targets, onlyEmpty) {
    if (run || !targets.length) return;
    const mine = (run = { stopped: false, record: "" });
    const going = () => !mine.stopped && note.isConnected; // the sheet was closed, or shows the PC's summary
    const failed = [];
    let halted = "";
    draw();
    for (const [at, row] of targets.entries()) {
      if (!going()) break;
      if (onlyEmpty && plain(row.input.value)) continue;
      progress.textContent = targets.length > 1 ? `Asking the AI… ${at + 1} of ${targets.length}` : `Asking the AI about ${noun} ${row.number}…`;
      row.status.textContent = "Asking the AI…";
      mine.record = "";
      const request = { item: row.item, form, kind: "motion_ideas", params: () => ({}), words: { nothing_usable: "The AI's ideas could not be used." } };
      const answer = await askOnce(request, going, (record) => (mine.record = record));
      if (!answer || !going()) break;
      row.status.textContent = answer.why || "";
      if (answer.result) {
        row.show(answer.result.suggestions.map((found) => plain(found.values?.motion)));
        if (!row.input.value && row.ideas[0]) row.input.value = row.ideas[0].slice(0, LINE_MAX);
        changed();
        continue;
      }
      failed.push(row.number);
      if (answer.stop) {
        halted = answer.why;
        break;
      }
    }
    if (run !== mine) return; // stopped: what it said stays
    if (!note.isConnected) return halt("Stopped when the form was left.");
    run = null;
    for (const row of rows) if (row.status.textContent === "Asking the AI…") row.status.textContent = "";
    const named = `${noun}${failed.length === 1 ? "" : "s"} ${failed.join(", ")}`;
    if (halted) progress.textContent = `Stopped: ${halted}`;
    else progress.textContent = failed.length ? `Done. No line for ${named}: the reason is under each.` : "Done.";
    draw();
  }

  const list = el("div", { class: "motion-lines" }, [
    el("div", { class: "line-tools" }, [suggest, stop, clear]),
    progress,
    ...rows.map((row) => row.node),
  ]);
  draw();

  return {
    label: `Each ${noun}`,
    note,
    node: () => list,
    count: () => written().length,
    // What is written now, in the selection's order.
    entries: () => written().map((row) => ({ item: row.item, words: plain(row.input.value) })),
    clear: () => writeSetting(KEPT, drafts().filter((draft) => draft.key !== key)),
  };
}

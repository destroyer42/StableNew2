// TO-RATE-HISTORY: every set the PC ever sent and what came of it, a page at a time, with a search. The rows are the
// PC's own records, so they stay after a finished set is cleaned up here.

import { api } from "../../core/api.js";
import { el, show } from "../../core/dom.js";
import { t } from "../../core/labels.js";

const TYPING_MS = 300;

const day = (value) => new Date(value).toLocaleDateString([], { dateStyle: "medium" });

function row(set) {
  const dates = [t("rating.history_sent", { when: day(set.sent_at) })];
  if (set.answered_at) dates.push(t("rating.history_answered", { when: day(set.answered_at) }));
  dates.push(t(`rating.history_items_${set.items === 1 ? "one" : "many"}`, { n: set.items }));
  return el("section", { class: "rt-past", hook: "rating.history-row", "data-task": set.task_id }, [
    el("h2", { text: set.title }),
    el("p", { class: "muted", text: dates.join(" · ") }),
    el("p", { text: set.outcome || t(`rating.history_${set.status}`), hook: "rating.history-outcome", "data-status": set.status }),
  ]);
}

export async function showHistory(view) {
  const list = el("div", {});
  const note = el("p", { class: "muted", hook: "rating.history-note", role: "status" });
  const more = el("button", { type: "button", class: "wide", text: t("rating.history_more"), hidden: "", hook: "rating.history-more" });
  let words = "";
  let asked = 0; // only the newest question may answer
  let shown = 0;

  async function load(offset) {
    const mine = ++asked;
    const found = await api(`/api/rating/history?q=${encodeURIComponent(words)}&offset=${offset}`);
    if (mine !== asked || !view.alive()) return;
    if (!offset) list.replaceChildren();
    list.append(...found.rows.map(row));
    shown = offset + found.rows.length;
    more.hidden = !found.rows.length || shown >= found.total;
    if (found.total) note.textContent = t("rating.history_count", { shown, total: found.total });
    else note.textContent = t(words ? "rating.history_no_match" : "rating.history_none");
  }

  const again = (offset) =>
    load(offset).catch((error) => {
      if (view.alive()) note.textContent = error.offline ? t("core.offline") : t("rating.history_failed");
    });
  let typing = 0;
  const find = el("input", {
    type: "search",
    maxlength: "100",
    placeholder: t("rating.history_find"),
    "aria-label": t("rating.history_find"),
    hook: "rating.history-find",
    oninput: () => {
      clearTimeout(typing);
      typing = setTimeout(() => {
        words = find.value.trim();
        again(0);
      }, TYPING_MS);
    },
  });
  more.addEventListener("click", () => again(shown));
  await load(0); // a failure on opening is the page's own error, with its Try again
  if (view.alive()) show(t("rating.history"), true, el("p", { class: "muted", text: t("rating.history_about") }), find, note, list, more);
}

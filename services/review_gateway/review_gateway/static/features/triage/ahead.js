// PHONE-UX-22: a review reads its run a page at a time, and reads on as it goes.

import { toast } from "../../core/dom.js";
import { t } from "../../core/labels.js";
import { PREFETCH, prefetch } from "../../core/media.js";
import { currentFilter, currentTriage, firstPage, isLast, itemsOf, key, moreOfRun, needsReview, nextOfRun, reviewTotal, runCounts } from "../../core/store.js";

export const AHEAD = 12; // the next page is read when this few are left

// The run's entries from its start, on through the item asked for and, to review, at least one that waits.
export async function readTo(runId, libraryId, view) {
  let items = await firstPage(runId);
  const short = () =>
    (libraryId && !items.some((item) => item.library_id === libraryId)) ||
    (currentFilter() === "todo" && !items.some(needsReview) && runCounts(runId).todo > 0);
  while (view.alive() && nextOfRun(runId) && short()) {
    await moreOfRun(runId);
    items = itemsOf(runId);
  }
  return items;
}

// The review goes on past the pages read: what follows is added at its end, so its order never changes.
export function readAhead(triage) {
  if (!triage.next) return Promise.resolve();
  triage.reading ||= (async () => {
    const have = new Set(triage.list.map(key));
    let added = [];
    while (triage.next && !added.length) {
      const page = await moreOfRun(triage.runId, triage.next);
      triage.next = page.next;
      added = page.items.filter((item) => !have.has(key(item)) && (!triage.todoOnly || needsReview(item)));
      triage.list.push(...added);
      triage.rest = Math.max(0, triage.rest - added.length);
    }
  })().finally(() => (triage.reading = null));
  return triage.reading;
}

// The end of what is read, with more to come: nothing is decided until the next page is here.
export function awaitMore(triage, then) {
  triage.lockedUntil = Infinity;
  readAhead(triage).then(
    () => {
      triage.lockedUntil = 0;
      if (currentTriage() === triage) then();
    },
    () => {
      triage.lockedUntil = 0;
      toast(t("core.unreachable"));
    },
  );
}

// The position and ›, of the screen triage.js draws, once a page arrived under it.
function showPosition(triage) {
  const position = document.querySelector('[data-hook="triage.position"]');
  if (position) position.textContent = t("triage.more_info", { n: triage.index + 1, total: reviewTotal() });
  const next = document.querySelector('[data-hook="triage.next"]');
  if (next) next.disabled = isLast(triage.index);
  prefetch(triage.list.slice(triage.index + 1, triage.index + 1 + PREFETCH));
}

// Near the end of what is read, the next page is asked for while the review goes on.
export function keepAhead(triage) {
  if (!triage.next || triage.list.length - triage.index > AHEAD) return;
  readAhead(triage).then(
    () => currentTriage() === triage && showPosition(triage),
    (error) => console.warn("the next page", error),
  );
}

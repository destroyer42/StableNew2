// LEARN-PHONE-OPEN: the "Finish or close" card's open experiments. Each can be sent to To rate (the PC makes an
// ordinary blind rating sitting of its unrated pictures) or closed as it stands; "Send all" and "Close all finished"
// are one confirm each, and a close made from the phone is listed under "Closed from the phone" with Undo. Everything
// shown is the PC's "learned" section, as text. Every act is the existing "learned" control, asked of the PC with the
// evidence the phone was shown, so a list that changed since is refused in the PC's words. A close is always shown
// to the PC's summary first and never waits for an away PC.

import { api } from "../../core/api.js";
import { el } from "../../core/dom.js";

const button = (text, onclick, primary) => el("button", { type: "button", class: primary ? "primary" : "", text, onclick });
const note = (text) => el("p", { class: "muted", text });

// ``act(title, request, oneTap, canWait)`` is the Learned screen's own way of asking the PC.
export function openView(card, act) {
  const open = card.open;
  const target = { proposal: card.id };
  const ask = (title, params, oneTap) => act(title, { target, params }, oneTap, oneTap);
  const total = open.awaiting + open.finished;
  const counts = note(`${open.awaiting} await ratings · ${open.finished} finished and left open.`);
  const bulk = el("div", { class: "learned-acts open-bulk" }, [
    open.offer
      ? button(`Send all ${open.offer} to To rate`, () => ask("Send to To rate", { act: "rate_all", revision: open.rate_revision }, false), true)
      : null,
    open.finished
      ? button(`Close all ${open.finished} finished`, () => ask("Close the finished", { act: "close_all", revision: open.close_revision }, false))
      : null,
  ]);
  const rows = open.items.map((item) => itemRow(item, ask));
  const list = el("details", { class: "open-list" }, [
    el("summary", { text: `The ${total} experiment${total === 1 ? "" : "s"}` }),
    ...rows.map((row) => row.node),
    open.more ? note(`${open.more} more are on the PC.`) : null,
  ]);
  listedTasks().then((listed) => rows.forEach((row) => row.listed(listed)));
  return el("div", { class: "learned-open", "data-open": card.id }, [counts, bulk, list]);
}

// The tasks the gateway already has (the PC prepares a sitting's pictures in a few minutes before it can).
export async function listedTasks() {
  try {
    const { tasks } = await api("/api/rating/tasks");
    return new Set(tasks.map((task) => task.task_id));
  } catch {
    return null; // unknown: offer it anyway
  }
}

function itemRow(item, ask) {
  const about = { experiment: item.id, revision: item.revision };
  const status = el("span", { class: "muted open-rate" });
  const rate = el("div", { class: "learned-acts" });
  const draw = (listed) => {
    rate.replaceChildren();
    if (item.rate === "offer") {
      rate.append(button("Rate on phone", () => ask("Rate on the phone", { act: "rate", ...about }, true), true));
    } else if (item.rate === "sent") {
      // ``undefined``: the gateway's list has not come yet; ``null``: it could not be read (offer it anyway).
      const ready = listed === null || (listed !== undefined && listed.has(item.task));
      status.textContent = listed === undefined || ready ? "In To rate" : "Preparing the pictures for the phone…";
      if (ready) rate.append(button("Open in To rate", () => (location.hash = `#/rate/${item.task}`), true));
    } else if (item.rate === "pc") {
      status.textContent = "Rated only on the PC, in the Learning tab.";
    }
    if (item.abandon) {
      // LEARNED-1: it never finished (or is still generating); the one way out is to give it up, recorded as a decision.
      status.textContent = item.state === "running" ? "Still generating on the PC." : "Its generation never finished.";
      rate.append(button("Close as abandoned…", () => ask("Close as abandoned", { act: "abandon", ...about }, false)));
      return;
    }
    const unrated = item.state === "awaiting";
    rate.append(button(unrated ? "Close without rating…" : "Close…", () => ask(unrated ? "Close without rating" : "Close this experiment", { act: "close", ...about }, false)));
  };
  draw(undefined);
  const node = el("article", { class: "learn-row open-row", "data-experiment": item.id }, [
    el("div", { class: "learn-row-text" }, [el("strong", { text: item.name }), el("span", { class: "muted", text: item.label }), status]),
    rate,
  ]);
  return { node, listed: draw };
}

// "Closed from the phone": each close made here, with Undo (one tap, the PC reopens it).
export function closedView(closed, act) {
  return closed.map((entry) =>
    el("article", { class: "learn-card learned-closed", "data-closed": entry.id }, [
      el("p", { text: `${entry.name} · closed ${entry.date}` }),
      el("div", { class: "learned-acts" }, [
        button("Undo", () => act("Undo the close", { target: { proposal: entry.proposal }, params: { act: "reopen", experiment: entry.id } }, true, true)),
      ]),
    ]),
  );
}

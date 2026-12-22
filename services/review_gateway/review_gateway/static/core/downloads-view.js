// PHONE-UX-24: what the owner sees of the downloads (downloads.js): the control on a run's row, the list on the home
// screen and the part of Settings. Each draws itself again when a download changes.

import { bus } from "./bus.js";
import { confirmSheet } from "./confirm.js";
import { canDownload, downloads, planOf, removeDownload, resume, startDownload, stateOf } from "./downloads.js";
import { el, toast } from "./dom.js";
import { button } from "./kit/button.js";
import { t } from "./labels.js";
import { setFilter } from "./store.js";
import { runName } from "./text.js";

const mb = (bytes) => (bytes / 1e6).toFixed(bytes < 1e7 ? 1 : 0);

// A block that is drawn again on every change while it is on screen.
const drawings = new WeakMap(); // node -> its drawing
function live(options, draw) {
  const node = el("div", { ...options, "data-downloads": "" });
  const paint = () => node.replaceChildren(...draw(node).filter(Boolean));
  drawings.set(node, paint);
  paint();
  return node;
}
bus.on("downloads:changed", () => document.querySelectorAll("[data-downloads]").forEach((node) => drawings.get(node)?.()));

const leftOut = ({ clips, pictures }) => [
  clips ? t("download.clips_left_out", { n: clips }) : "",
  pictures ? t("download.pictures_left_out", { n: pictures }) : "",
];

async function askToDownload(id) {
  const here = location.hash;
  let plan;
  try {
    plan = await planOf(id);
  } catch (error) {
    console.warn("the size of a run", error);
    return toast(t("download.no_answer"));
  }
  if (location.hash !== here) return; // moved on meanwhile: no question about a run no longer on screen
  if (!plan.entries.length) return toast(t("download.nothing"));
  const text = [
    t("download.size", { n: plan.entries.length, mb: mb(plan.bytes) }),
    ...leftOut(plan.skipped),
    plan.short ? t("download.short") : "",
  ];
  const ask = { title: t("download.question"), text: text.filter(Boolean).join(" "), confirm: t("download.start"), hook: "download.ask" };
  if (!(await confirmSheet(ask))) return;
  if (!(await startDownload(id, runName(id), plan))) toast(t("download.not_started"));
}

async function askToRemove(id) {
  const ask = { title: t("download.remove_question"), text: t("download.remove_note"), confirm: t("download.remove"), hook: "download.remove" };
  if (await confirmSheet(ask)) await removeDownload(id);
}

function words({ state, download, why }) {
  if (state === "done") return t("download.done", { n: download.count, mb: mb(download.bytes) });
  const progress = { done: download.saved.length, all: download.files.length };
  if (state === "saving") return t("download.saving", progress);
  return `${t("download.stopped", progress)}${why === "room" ? ` ${t("download.no_room")}` : ""}`;
}

// Where a download stands, with what can be done about it.
function standing(id, ...more) {
  const now = stateOf(id);
  return [
    el("p", { class: "muted", role: "status", text: words(now), hook: `download.state-${now.state}` }),
    ...leftOut(now.download.skipped).map((text) => text && el("p", { class: "muted", text, hook: "download.left-out" })),
    el("div", { class: "tools" }, [
      ...more,
      now.state === "stopped" ? button({ text: t("download.resume"), onClick: () => resume(id), hook: "download.resume" }) : null,
      button({ text: t("download.remove"), onClick: () => askToRemove(id), hook: "download.remove" }),
    ]),
  ];
}

// On a run's row. Offered only when something waits and the app can keep it.
export function downloadControl(id, waiting) {
  return live({ hook: "download.control", onclick: (event) => event.stopPropagation() }, () => {
    const { state } = stateOf(id);
    if (state === "checking") return [button({ text: t("download.checking"), disabled: true, hook: "download.checking" })];
    if (state !== "none") return standing(id);
    if (!waiting || !canDownload()) return [];
    return [button({ text: t("download.download"), onClick: () => askToDownload(id), hook: "download.download" })];
  });
}

const titleOf = ({ id, title }) => (id.startsWith("batch:") ? title : runName(id));

function review(id) {
  const open = () => {
    setFilter("todo");
    location.hash = `#/triage/${encodeURIComponent(id)}`;
  };
  return button({ text: t("core.review"), kind: "primary", onClick: open, hook: "download.review" });
}

const card = (download, ...more) =>
  el("section", { class: "run", hook: "download.run" }, [el("h2", { text: titleOf(download) }), ...standing(download.id, ...more)]);

// On the home screen; not there while nothing is downloaded.
export const downloadsBlock = () =>
  live({ hook: "download.home" }, (node) => {
    node.hidden = !downloads().length;
    if (node.hidden) return [];
    return [el("h2", { class: "section-title", text: t("download.title") }), ...downloads().map((one) => card(one, review(one.id)))];
  });

export const downloadsSettings = () =>
  live({ hook: "download.settings" }, () => {
    const bytes = downloads().reduce((sum, one) => sum + one.bytes, 0);
    const total = downloads().length ? t("download.space", { n: downloads().length, mb: mb(bytes) }) : t("download.none");
    return [
      el("h2", { class: "section-title", text: t("download.title") }),
      el("p", { class: "muted", text: total, hook: "download.space" }),
      ...downloads().map((one) => card(one)),
    ];
  });

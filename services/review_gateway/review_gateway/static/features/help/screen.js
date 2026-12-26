// HELP-WIKI HW-6: the list with its search, and one page. The words and the blocks of a page are the info sheet's own
// (core/helpinfo.js), so both say the same. Search follows the PC's: every word in the name or the first line, a match
// in the name first.

import { el, show } from "../../core/dom.js";
import { lookup, whole } from "../../core/helpinfo.js";
import { row } from "../../core/kit/row.js";
import { t } from "../../core/labels.js";
import { HELP } from "../../help/index.js";

let words = ""; // what was searched for, so Back from a page finds the same list
let trail = []; // the pages walked from the list, for the header's Back

export function startOver() {
  words = "";
}

export const backFrom = () => trail.at(-2) || "#/help";

const address = (id) => `#/help/${encodeURIComponent(id)}`;
const byName = (one, other) => one.name.localeCompare(other.name);
const areaName = (area) => area.charAt(0).toUpperCase() + area.slice(1);

const link = (entry, detail) => {
  const node = row({ title: entry.name, detail, hook: "help.entry", onClick: () => (location.hash = address(entry.id)) });
  node.dataset.help = entry.id;
  return node;
};

function areas() {
  const found = new Map();
  for (const page of Object.values(HELP).sort(byName)) {
    const area = page.id.split(".")[0];
    if (!found.has(area)) found.set(area, []);
    found.get(area).push(page);
  }
  return [...found.keys()].sort().map((area) =>
    el("section", { "aria-label": areaName(area), hook: "help.area" }, [
      el("h2", { class: "group-heading", text: areaName(area) }),
      ...found.get(area).map((page) => link(page, page.lines[0])),
    ]),
  );
}

function find(text) {
  const wanted = text.toLowerCase().split(/\s+/).filter(Boolean);
  const has = (value) => wanted.every((word) => value.toLowerCase().includes(word));
  return Object.values(HELP)
    .flatMap((page) => [page, ...page.settings].map((entry) => ({ entry, page })))
    .filter(({ entry }) => has(`${entry.name} ${entry.lines[0]}`))
    .sort((one, other) => !has(one.entry.name) - !has(other.entry.name) || byName(one.entry, other.entry));
}

function results() {
  if (!words.trim()) return areas();
  const found = find(words);
  if (!found.length) return [el("p", { class: "muted", text: t("help.none"), hook: "help.none" })];
  // A setting says which page it is on.
  return found.map(({ entry, page }) => link(entry, entry === page ? entry.lines[0] : page.name));
}

export function showList() {
  trail = [];
  const list = el("div", { hook: "help.list" }, results());
  const search = el("input", { type: "search", "aria-label": t("help.search"), placeholder: t("help.search"), autocomplete: "off", hook: "help.search" });
  search.value = words;
  search.addEventListener("input", () => {
    words = search.value;
    list.replaceChildren(...results());
  });
  show(t("help.title"), true, el("div", { class: "help-search" }, [search]), list);
}

function walk(hash) {
  const at = trail.lastIndexOf(hash);
  if (at >= 0) trail.length = at + 1;
  else trail.push(hash);
}

export function showPage(id) {
  const found = lookup(decodeURIComponent(id));
  if (!found) {
    const all = el("button", { type: "button", class: "wide", text: t("help.all"), hook: "help.all", onclick: () => (location.hash = "#/help") });
    return show(t("help.title"), true, el("p", { text: t("help.unknown"), hook: "help.unknown" }), all);
  }
  const { entry, page } = found;
  walk(location.hash);
  const open = (next) => (location.hash = address(next));
  const short = page.lines.map((text) => el("p", { text }));
  const article = el("article", { class: "help-page", hook: "help.page" }, [...short, ...whole(page, page, open)]);
  show(page.name, true, article);
  window.scrollTo(0, 0);
  // A setting's address shows its page at that setting.
  if (entry !== page) article.querySelector(`p[data-help="${CSS.escape(entry.id)}"]`)?.scrollIntoView();
}

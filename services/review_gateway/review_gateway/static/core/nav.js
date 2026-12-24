// The bottom tab bar (PHONE-CONTROL 4.1), and the screens of the tabs whose own packages have not landed. A package
// takes a screen over by registering the same pattern, or adds to it through the screen's slot.

import { settingsLink } from "./about.js";
import { bus } from "./bus.js";
import { el, show, view } from "./dom.js";
import { actionCard } from "./kit/card.js";
import { LABELS, t } from "./labels.js";
import { register, route, tabOf } from "./router.js";
import { loadScopes } from "./session.js";
import { slots } from "./slots.js";

// The tabs the core holds; Review and Lanes are contributed by their own features. Rate is a row under More (owner,
// 2026-11-29: Lanes took its place).
const OWN = [
  { id: "create", label: LABELS.core.tab.create, order: 20, hash: "#/create" },
  { id: "queue", label: LABELS.core.tab.queue, order: 30, hash: "#/queue" },
  { id: "more", label: LABELS.core.tab.more, order: 50, hash: "#/more" },
];

// PHONE-UX-18A: a card is a {title, summary, reason?, order, ...} the kit draws; one that is already an element keeps
// its place after them. A card that cannot run is greyed with its reason.
export function createCards(contributed) {
  const declared = contributed.filter((card) => !(card instanceof Node)).sort((a, b) => (a.order ?? 0) - (b.order ?? 0));
  return [...declared.map(actionCard), ...contributed.filter((card) => card instanceof Node)];
}

function showCreate() {
  const cards = createCards(slots.render("create.cards"));
  const none = el("p", { class: "muted", text: t("create.none"), hook: "core.create-none" });
  show(t("core.tab.create"), false, ...(cards.length ? cards : [none]));
}

async function showQueue(params, view) {
  await loadScopes(); // what a row offers depends on what this phone may do
  if (!view.alive()) return;
  show(t("core.tab.queue"), false, ...slots.render("queue.rows")); // the queue feature's screen replaces this one
}

// PHONE-UX-19A: what More holds, by purpose. A row says its group; a group with nothing in it is not drawn (nor is one
// whose only row takes itself away later: core.css).
const GROUPS = ["improve", "pc", "phone"];

function moreGroups(rows) {
  const groups = GROUPS.map((group) => [group, rows.filter((found) => found.group === group).map((found) => found.row)]);
  return groups
    .filter(([, own]) => own.length)
    .map(([group, own]) => {
      const name = t(`core.more_group.${group}`);
      const heading = el("h2", { class: "group-heading", text: name });
      return el("section", { class: "more-group", "aria-label": name, hook: `core.more-${group}` }, [heading, ...own]);
    });
}

async function showMore(params, view) {
  await loadScopes();
  if (!view.alive()) return;
  const settings = settingsLink();
  settings.className = "wide";
  const rows = slots.render("more.rows").filter((found) => found.row);
  show(t("core.tab.more"), false, ...moreGroups([...rows, { group: "phone", row: settings }])); // Settings stays last
}

// PHONE-CREATE-REDRAW: the Create screens that are drawn without waiting for the grants (the others wait for them).
const DRAWN_AT_ONCE = ["#/create", "#/create/scenes"];

// Never under the owner's hands: not with a sheet open, a field filled in or the list scrolled down.
function redrawForGrants() {
  if (!DRAWN_AT_ONCE.includes(location.hash) || document.getElementById("sheet") || window.scrollY > 0) return;
  if ([...view.querySelectorAll("input:not([type=checkbox], [type=radio]), textarea")].some((field) => field.value)) return;
  route();
}

// Before the features register, so that a feature's own screen replaces the one here.
export function registerTabScreens() {
  register({ pattern: "#/create", tab: "create", render: showCreate });
  register({ pattern: "#/queue", tab: "queue", render: showQueue });
  register({ pattern: "#/more", tab: "more", render: showMore });
}

function mark(name) {
  for (const link of document.querySelectorAll("#tabs a")) {
    if (link.dataset.tab === name) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
}

// A count on a tab (the Lanes total), or none for 0. Before the bar is built there is nothing to mark.
export function setTabCount(id, count) {
  const link = document.querySelector(`#tabs a[data-tab="${id}"]`);
  if (!link) return;
  let badge = link.querySelector(".tab-count");
  if (!count) return badge?.remove();
  if (!badge) link.append((badge = el("span", { class: "tab-count" })));
  badge.textContent = count > 999 ? "999+" : String(count);
}

// After the features have started, so that theirs are there. Links, not buttons: a tab is an address.
export function buildTabs() {
  slots.contribute("nav.tabs", () => OWN);
  const tabs = slots.render("nav.tabs").sort((a, b) => a.order - b.order);
  const links = tabs.map(({ id, label, hash }) => el("a", { href: hash, "data-tab": id, text: label, hook: `tabs.${id}` }));
  document.body.append(el("nav", { id: "tabs", "aria-label": t("core.tabs"), hook: "core.tabs" }, links));
  bus.on("route:start", () => mark(tabOf(location.hash)));
  bus.on("session:grants", redrawForGrants);
}

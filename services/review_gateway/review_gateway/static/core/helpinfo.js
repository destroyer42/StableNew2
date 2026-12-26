// HELP-WIKI: the info button beside a control and the sheet it opens. The words are the PC hover's own: both come from
// help/ in the repository, built into ../help/ (python tools/help_wiki.py build). They are files of the page, so they are
// there offline. The sheet lies over the form and never touches it; Close, a tap outside, Escape and Back close it alone.

import { el } from "./dom.js";
import { icon } from "./kit/icons.js";
import { t } from "./labels.js";
import { HELP } from "../help/index.js";

const PANEL = "help-info";
const entries = new Map();
const keyed = new Map(); // "area:key" -> help id, for the settings the PC describes to the phone (phone_keys)
for (const page of Object.values(HELP)) {
  for (const entry of [page, ...page.settings]) {
    entries.set(entry.id, { entry, page });
    for (const key of entry.keys || []) keyed.set(`${entry.id.split(".")[0]}:${key}`, entry.id);
  }
}

// The id of a described setting, looked up in these areas only: an image and a clip may use one key for two things.
export const idForKey = (key, areas) => areas.map((area) => keyed.get(`${area}:${key}`)).find(Boolean) || "";

let opener = null; // where the focus goes back to
const panel = () => document.getElementById(PANEL);
const marked = () => Boolean(history.state?.rgHelp);

function drop() {
  panel()?.remove();
  window.removeEventListener("popstate", drop);
  window.removeEventListener("keydown", keys, true);
  if (opener?.isConnected) opener.focus({ preventScroll: true });
  opener = null;
}

function close() {
  const held = marked();
  drop();
  if (held) history.back(); // takes back the entry the sheet added
}

// On the window, so it is heard before the form's own keys: Escape closes this sheet only, and Tab stays in it.
function keys(event) {
  if (event.key !== "Escape" && event.key !== "Tab") return;
  event.stopPropagation();
  if (event.key === "Escape") {
    event.preventDefault();
    return close();
  }
  const found = [...panel().querySelectorAll("button, a[href]")];
  const [from, to] = event.shiftKey ? [found[0], found.at(-1)] : [found.at(-1), found[0]];
  if (document.activeElement !== from && found.includes(document.activeElement)) return;
  event.preventDefault();
  to.focus();
}

const outside = (text, url) => el("a", { href: url, target: "_blank", rel: "noopener noreferrer", text });
const inline = ([kind, words, url]) => {
  if (kind === "link") return outside(words, url);
  return el(kind === "bold" ? "strong" : "span", { text: words });
};
const heading = (text) => el("h3", { text });
const list = (rows) => el("ul", {}, rows.map((row) => el("li", {}, row)));

// Paragraphs, headings and lists as they come; items that follow each other are one list.
function longer(blocks) {
  const nodes = [];
  let items = null;
  for (const [kind, spans] of blocks) {
    if (kind === "item") {
      if (!items) nodes.push((items = list([])));
      items.append(el("li", {}, spans.map(inline)));
      continue;
    }
    items = null;
    nodes.push(el(kind === "heading" ? "h3" : "p", {}, spans.map(inline)));
  }
  return nodes;
}

const paragraphs = (lines) => lines.map((text) => el("p", { text }));
const named = (one) => {
  const node = el("p", {}, [el("strong", { text: one.name })]);
  node.dataset.help = one.id; // where the Help place scrolls to for a setting's address
  return node;
};

// The entry and its page behind a help id; undefined for one this phone's help does not know.
export const lookup = (id) => entries.get(id);

// The rest of a page, after its short words. ``open`` shows a related page: in the sheet, or at its address.
export function whole(entry, page, open = fill) {
  const related = page.related.filter((id) => entries.has(id));
  const about = entry === page ? [] : [heading(page.name), ...paragraphs(page.lines)];
  const settings = page.settings.filter((one) => one !== entry);
  return [
    ...(page.draft ? [el("p", { class: "muted", text: t("core.help.draft"), hook: "core.help-draft" })] : []),
    ...about,
    ...longer(page.blocks),
    ...(settings.length ? [heading(t("core.help.settings"))] : []),
    ...settings.flatMap((one) => [named(one), ...paragraphs(one.lines)]),
    ...(page.measured.length ? [heading(t("core.help.measured")), list(page.measured.map((text) => [el("span", { text })]))] : []),
    heading(t("core.help.where")),
    el("p", { text: page.where }),
    ...(related.length ? [heading(t("core.help.related"))] : []),
    ...related.map((id) => {
      const node = el("button", { type: "button", text: entries.get(id).entry.name, hook: "core.help-related", onclick: () => open(id) });
      node.dataset.help = id;
      return node;
    }),
    ...(page.links.length ? [heading(t("core.help.links")), list(page.links.map(([title, url]) => [outside(title, url)]))] : []),
    el("p", { class: "muted", text: t("core.help.checked", { date: page.checked }) }),
  ];
}

function fill(id) {
  const { entry, page } = entries.get(id);
  const more = el("button", { type: "button", text: t("core.help.read_more"), hook: "core.help-more" });
  const rest = el("div", { hook: "core.help-page" });
  more.addEventListener("click", () => {
    more.remove();
    rest.replaceChildren(...whole(entry, page));
    rest.tabIndex = -1;
    rest.focus({ preventScroll: true });
  });
  const title = el("h2", { id: "help-title", text: entry.name });
  const words = el("div", { hook: "core.help-short" }, paragraphs(entry.lines));
  const body = panel().firstElementChild;
  body.replaceChildren(
    title,
    words,
    more,
    rest,
    el("div", { class: "sheet-actions" }, [el("button", { type: "button", text: t("core.close"), hook: "core.help-close", onclick: close })]),
  );
  body.scrollTop = 0;
  body.focus({ preventScroll: true });
}

export function openHelp(id) {
  if (!entries.has(id) || panel()) return;
  opener = document.activeElement;
  const body = el("div", { class: "sheet-body" });
  body.tabIndex = -1;
  const node = el("div", { id: PANEL, class: "sheet", role: "dialog", "aria-modal": "true", "aria-labelledby": "help-title" }, [body]);
  node.addEventListener("click", (event) => {
    if (event.target === node) close();
  });
  document.body.append(node);
  // The form's own mark is kept, so its sheet knows Back came to it and stays.
  history.pushState({ ...history.state, rgHelp: true }, "");
  window.addEventListener("popstate", drop);
  window.addEventListener("keydown", keys, true);
  fill(id);
}

// The button, or null for an id this phone's help does not know.
export function info(id) {
  const known = entries.get(id);
  if (!known) return null;
  const node = el("button", { type: "button", class: "help-info", "aria-label": t("core.help.about", { name: known.entry.name }), hook: "core.help-info", onclick: () => openHelp(id) }, [icon("info")]);
  node.dataset.help = id;
  return node;
}

// The control with its button beside it, never inside its label: there a tap would also change the control.
export function withInfo(node, id) {
  const button = info(id);
  return button ? el("div", { class: "help-row" }, [node, button]) : node;
}

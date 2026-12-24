// The seven sections of the PC's Analytics tab, in its order and words. The rows come ready made from the PC; here they
// are only filtered, sorted and drawn, by the rules of src/analytics/catalogue_view.py.

import { el, show } from "../../core/dom.js";
import { t } from "../../core/labels.js";
import { slots } from "../../core/slots.js";
import { head, kept, newest } from "./copy.js";

const STEP = 40; // rows drawn at a time
const NAMED = 12; // models named under the bars
let open = "Overview";

const button = (text, hook, onclick, options = {}) => el("button", { type: "button", text, hook, onclick, ...options });
const note = (text, hook) => el("p", { class: "muted", text, hook });

function picker(label, hook, options, onchange) {
  const node = el("select", { "aria-label": label, hook, onchange }, options.map(([value, text]) => el("option", { value, text })));
  return node;
}

const finder = (hook, oninput) => el("input", { type: "search", placeholder: t("analytics.find"), "aria-label": t("analytics.find"), hook, oninput });

// ``rows`` a part at a time, so a long table opens at once.
function parts(rows, draw) {
  const box = el("div", {});
  const add = (from) => {
    box.append(...rows.slice(from, from + STEP).map(draw));
    if (from + STEP >= rows.length) return;
    const more = button(t("analytics.more"), "analytics.more", () => (more.remove(), add(from + STEP)), { class: "wide" });
    box.append(more);
  };
  add(0);
  return box;
}

// A table as cards: the first column is the heading, the others "Label: value". Sorting puts missing figures last.
function table(columns, rows, hook, filters = [], more = () => []) {
  const numeric = columns.filter((column) => column[2]);
  const at = (key) => columns.findIndex((column) => column[0] === key);
  const result = el("div", {});
  const count = note("", `${hook}.count`);
  const find = finder(`${hook}.find`, draw);
  const chosen = filters.map((key) => {
    const [, label] = columns[at(key)];
    const values = [...new Set(rows.map((row) => row[at(key)]).filter(Boolean))].sort();
    return [at(key), picker(label, `${hook}.${key}`, [["", t("analytics.all", { name: label })], ...values.map((value) => [value, value])], draw)];
  });
  const sort = picker(t("analytics.sort"), `${hook}.sort`, [["", t("analytics.order")], ...columns.map(([key, label]) => [key, label])], draw);
  let down = false;
  const way = button(t("analytics.up"), `${hook}.way`, () => {
    down = !down;
    way.textContent = t(down ? "analytics.down" : "analytics.up");
    draw();
  });

  function sorted(found) {
    const column = columns[at(sort.value)];
    if (!column) return found;
    const raw = columns.length + numeric.indexOf(column);
    const value = (row) => (column[2] ? row[raw] : String(row[at(column[0])]).toLowerCase());
    const order = (a, b) => (value(a) < value(b) ? -1 : value(a) > value(b) ? 1 : 0) * (down ? -1 : 1);
    return [...found.filter((row) => value(row) !== null).sort(order), ...found.filter((row) => value(row) === null)];
  }

  function draw() {
    const needle = find.value.trim().toLowerCase();
    const found = rows.filter(
      (row) =>
        chosen.every(([index, select]) => !select.value || row[index] === select.value) &&
        (!needle || row.slice(0, columns.length).join(" ").toLowerCase().includes(needle)),
    );
    count.textContent = t("analytics.count", { shown: found.length, all: rows.length });
    way.hidden = !sort.value;
    result.replaceChildren(
      parts(sorted(found), (row) =>
        el("div", { class: "an-card", hook: `${hook}.row` }, [
          el("strong", { text: row[0] || "-" }),
          ...columns.slice(1).map(([, label], index) => row[index + 1] && el("p", { text: `${label}: ${row[index + 1]}` })),
          ...more(row),
        ]),
      ),
    );
  }
  draw();
  return el("div", {}, [el("div", { class: "an-bar" }, [find, ...chosen.map(([, select]) => select), sort, way]), count, result]);
}

function bars(lists, words, area) {
  // MODEL-PAGE: the page of the model file this catalogue entry is about; the PC says which one that is.
  const modelLink = ([name]) => {
    const [id] = (lists[`names/${area}`] || []).find((entry) => entry[1] === name) || [];
    return id ? slots.render("model.links", { entry: id, hook: "analytics.model-page" }) : [];
  };
  const all = lists[`bars/${area}`] || [];
  const result = el("div", {});
  const host = picker(t("analytics.host"), "analytics.host", [["", t("analytics.hosts")], ...(lists[`hosts/${area}`] || []).map(([name]) => [name, name])], draw);
  const warm = picker(t("analytics.warm"), "analytics.warm", [["", t("analytics.any")], ...lists.warm_cold.map(([name]) => [name, name])], draw);
  const find = finder("analytics.bars.find", draw);

  function draw() {
    const needle = find.value.trim().toLowerCase();
    const found = all.filter((bar) => (!host.value || bar[5] === host.value) && (!warm.value || bar[4] === warm.value) && bar[9].includes(needle));
    const top = Math.max(1e-9, ...found.map((bar) => Math.max(bar[1], bar[3] || 0)));
    const measured = new Set(found.map((bar) => bar[8]));
    const missing = (lists[`names/${area}`] || []).filter(([id]) => !measured.has(id)).map(([, name]) => name);
    const share = (value) => `${(100 * value) / top}%`;
    const line = ([label, seconds, low, high, kind, , figure, details]) => {
      const fill = el("span", { class: "an-fill", "data-kind": kind });
      fill.style.width = share(seconds);
      const range = low !== null && high !== null && el("span", { class: "an-range" });
      if (range) {
        range.style.left = share(low);
        range.style.width = share(high - low);
      }
      return el("details", { class: "an-card", hook: "analytics.bar" }, [
        el("summary", {}, [el("span", { text: label }), el("span", { class: "an-track" }, [fill, range]), el("span", { class: "muted", text: figure })]),
        el("p", { class: "an-lines", text: details }),
      ]);
    };
    result.replaceChildren(
      found.length ? parts(found, line) : note(words.no_bars),
      ...(missing.length ? [note(t("analytics.missing", { names: missing.slice(0, NAMED).join(", ") + (missing.length > NAMED ? " ..." : "") }), "analytics.missing")] : []),
    );
  }
  draw();
  const tables = [["models", []], ["ratings", ["measure"]], ["timings", ["warm_cold", "host"]]];
  return [
    note(words.bars),
    el("div", { class: "an-bar" }, [host, warm, find]),
    result,
    ...tables.map(([name, filters]) =>
      el("details", { class: "an-table", hook: `analytics.${name}` }, [
        el("summary", { text: t(`analytics.${name}`) }),
        table(lists[`columns/${name}`], lists[`${name}/${area}`] || [], `analytics.${name}`, filters, name === "models" && area === "image" ? modelLink : undefined),
      ]),
    ),
  ];
}

// Models down, features across, as on the PC: the model names stay in place while the features scroll sideways.
function matrix(lists, words) {
  const result = el("div", {});
  const detail = el("p", { class: "an-lines an-detail", hook: "analytics.cell-detail", hidden: "" });
  const area = picker(t("analytics.area"), "analytics.area", lists.areas, draw);
  const find = finder("analytics.cells.find", draw);

  function draw() {
    const needle = find.value.trim().toLowerCase();
    const cells = (lists[`cells/${area.value}`] || []).filter((cell) => cell[5].includes(needle));
    detail.hidden = true;
    if (!cells.length) return result.replaceChildren(note(words.no_cells));
    const features = [...new Set(cells.map((cell) => cell[1]))];
    const models = new Map();
    for (const cell of cells) {
      if (!models.has(cell[0])) models.set(cell[0], new Map());
      models.get(cell[0]).set(cell[1], cell);
    }
    const one = (cell) =>
      el("td", {}, [
        cell &&
          button(cell[3], "analytics.cell", () => {
            detail.textContent = cell[4];
            detail.hidden = false;
          }, { "data-state": cell[2], "aria-label": `${cell[0]}, ${cell[1]}: ${cell[2]}` }),
      ]);
    result.replaceChildren(
      el("div", { class: "an-scroll" }, [
        el("table", {}, [
          el("tr", {}, [el("th", {}), ...features.map((name) => el("th", { class: "an-feature" }, [el("span", { text: name })]))]),
          ...[...models].map(([name, row]) => el("tr", {}, [el("th", { text: name }), ...features.map((feature) => one(row.get(feature)))])),
        ]),
      ]),
    );
  }
  draw();
  return [el("div", { class: "an-bar" }, [area, find]), note(words.key), detail, result];
}

function content(lists, words, name) {
  const area = new Map(lists.sections).get(name);
  if (area) return bars(lists, words, area);
  const rows = (key, filters) => table(lists[`columns/${key}`], lists[key] || [], `analytics.${key}`, filters);
  if (name === "Feature matrix") return matrix(lists, words);
  if (name === "Things to test") return [note(words.tests), rows("tests", ["outside", "test_cost"])];
  if (name === "Gaps") return [rows("gaps", ["kind"]), note(words.unmatched), rows("unmatched", ["kind"])];
  return [el("p", { class: "an-lines", hook: "analytics.overview", text: lists.overview.map(([line]) => line).join("\n") })];
}

function draw(copy, offline) {
  const { lists } = copy;
  const words = Object.fromEntries(lists.words);
  const body = el("div", {});
  const tabs = el("div", { class: "chips", role: "group", "aria-label": t("analytics.title") });
  const choose = (name) => {
    open = name;
    for (const tab of tabs.children) tab.setAttribute("aria-pressed", String(tab.textContent === name));
    body.replaceChildren(...content(lists, words, name).filter(Boolean));
  };
  tabs.append(...lists.sections.map(([name]) => button(name, "analytics.section", () => choose(name))));
  const when = new Date(copy.at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  const message = head()?.body.message; // the PC's file is gone or broken: the last good copy stays, below why
  show(
    t("analytics.title"),
    true,
    message ? note(message, "analytics.message") : null,
    note(words.status, "analytics.status"),
    offline || message ? note(t("analytics.kept", { when }), "analytics.kept") : null,
    tabs,
    body,
  );
  choose(lists.sections.some(([name]) => name === open) ? open : lists.sections[0][0]);
}

export async function render(view) {
  const before = kept();
  if (before) draw(before, !navigator.onLine);
  else show(t("analytics.title"), true, note(t("analytics.loading")));
  let found = before;
  let offline = false;
  try {
    found = await newest();
  } catch {
    offline = true; // no connection: the copy on this phone stays
  }
  if (!view.alive()) return;
  if (!found) show(t("analytics.title"), true, note(head()?.body.message || t("analytics.none"), "analytics.message"));
  else if (offline || found.copy !== before?.copy) draw(found, offline);
}

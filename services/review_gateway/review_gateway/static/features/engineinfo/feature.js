// PHONE-ENGINE: "About this engine ▸" under the engine picker of Make a clip. A sheet says what the PC knows about an
// engine: approved or experimental, its warnings and length, its last ten finished clips with how many were rated and
// how those ratings came out (good out of rated for each thing rated, never one score), or "No ratings yet". Where the
// engine takes Align Motion, "Align to my picture ▸" opens the existing Follow a movement screen on it, where Align
// Motion is on already; nothing here lines a movement up. Everything waits for the PC's "engine_info" section: with
// none (an older PC, or the gateway's feature off) nothing is offered and Make a clip is as before. Read only.

import { refreshSection, section } from "../../core/catalog.js";
import { el } from "../../core/dom.js";
import { t } from "../../core/labels.js";
import { canQueue, loadScopes } from "../../core/session.js";

const NAME = "engine_info";
const PANEL = "engine-info";
const engines = () => section(NAME)?.body?.engines || [];
const offered = () => canQueue() && engines().length > 0;

const STATE = (engine) => (engine.approved ? "Approved" : engine.experimental ? "Experimental" : "Not approved");
const trim = (value) => String(Number(Number(value).toFixed(1)));

const when = (at) => {
  const date = new Date(at);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
};

const close = () => document.getElementById(PANEL)?.remove();

// One rated thing: "Motion: 2 of 3 good", and for Action the ones that were partly achieved.
const tally = (found) => `${found.label}: ${found.good} of ${found.rated} good${found.partly ? `, ${found.partly} partly` : ""}`;

function results(engine) {
  const found = engine.results;
  if (!found.count) return [el("p", { class: "muted", text: "No clips made on this engine yet." })];
  const lines = [
    el("p", {
      text: `Last ${found.count} ${found.count === 1 ? "clip" : "clips"}: ${found.ok} finished${found.failed ? `, ${found.failed} failed` : ""}`,
    }),
    el(
      "ul",
      { class: "engine-results" },
      found.recent.map((one) =>
        el("li", { class: one.ok ? "" : "engine-failed" }, [
          el("span", { text: when(one.at) }),
          el("span", { text: `${one.ok ? "finished" : "failed"}${one.rated ? " · rated" : ""}` }),
        ]),
      ),
    ),
  ];
  if (!found.rated || !found.ratings.length) return [...lines, el("p", { class: "muted", text: "No ratings yet." })];
  return [
    ...lines,
    el("p", { class: "setting-name", text: `Rated: ${found.rated} of these ${found.count}` }),
    ...found.ratings.map((one) => el("p", { text: tally(one) })),
  ];
}

function describe(engine, { bus, item, pick }) {
  const others = engines();
  const length = engine.length;
  const notes = [
    el("p", {}, [
      el("span", { class: `badge engine-${engine.approved ? "approved" : "experimental"}`, text: STATE(engine) }),
      el("span", {
        class: "muted",
        text: ` Clips of ${trim(length.min_s)} to ${trim(length.max_s)} s, usually ${trim(length.default_s)} s, at ${length.fps} fps`,
      }),
    ]),
    ...engine.warnings.map((text) => el("div", { class: "warning" }, [el("p", { text })])),
  ];
  const align = [];
  if (engine.align.offer) {
    align.push(
      item
        ? el("button", {
            type: "button",
            class: "primary",
            text: "Align to my picture ▸",
            onclick: () => (close(), bus.emit("follow:open", { item })),
          })
        : el("p", { class: "muted", text: "Open Make a clip from a picture to line a movement up to it." }),
    );
    align.push(el("p", { class: "muted", text: "Follow a movement runs on this engine, with Align Motion on: the movement is fitted to your picture." }));
  } else if (engine.align.supported) {
    align.push(el("p", { class: "muted", text: "Takes Align Motion in Follow a movement." }));
  }
  return [
    el("h2", { text: engine.label }),
    others.length > 1 &&
      el(
        "div",
        { class: "chips", role: "group", "aria-label": "Engine" },
        others.map((one) =>
          el("button", {
            type: "button",
            text: one.follow ? `${one.label} (follows a movement)` : one.label,
            "aria-pressed": String(one.id === engine.id),
            onclick: () => pick(one.id),
          }),
        ),
      ),
    ...notes,
    ...results(engine),
    ...align,
    el("div", { class: "sheet-actions" }, [el("button", { type: "button", text: "Close", onclick: close })]),
  ];
}

// Over the Make a clip sheet, not in place of it: that sheet is still open, with everything typed into it, behind this.
function open(context, id) {
  const engine = engines().find((one) => one.id === id) || engines()[0];
  if (!engine) return;
  close();
  const node = el("div", { id: PANEL, class: "sheet", role: "dialog", "aria-modal": "true" }, [
    el("div", { class: "sheet-body" }, describe(engine, { ...context, pick: (next) => open(context, next) }).filter(Boolean)),
  ]);
  node.addEventListener("click", (event) => {
    if (event.target === node) close();
  });
  document.body.append(node);
}

// PHONE-UX-19A: the same sheet from More, about no picture in particular; its chips go from engine to engine.
const moreRow = (bus) =>
  el("button", {
    type: "button",
    class: "wide",
    hook: "engineinfo.row",
    text: t("clips.about_engine"),
    onclick: () => open({ bus, item: null }),
  });

async function sync() {
  await loadScopes();
  if (canQueue()) await refreshSection(NAME);
}

export default {
  id: "engineinfo",
  order: 74, // after Follow a movement (73), whose screen the Align offer opens
  start({ bus, slots }) {
    slots.contribute("clip.engine", ({ item, engineId }) =>
      offered()
        ? el("div", { class: "engine-about" }, [
            el("button", { type: "button", text: "About this engine ▸", onclick: () => open({ bus, item }, engineId()) }),
          ])
        : null,
    );
    slots.contribute("more.rows", () => ({ group: "pc", row: offered() ? moreRow(bus) : null }));
    slots.contribute("home.prepare", () => void sync());
    bus.on("app:started", sync);
    bus.on("app:refresh", sync);
  },
};

// PHONE-UX-07: the decide screen's five zones, top to bottom, the same for a picture and for a clip: the context strip
// (Close, previous, the position over its progress line, next, what is unsent, Info, More), the stage, the tray (this
// item only), the decision bar, and the last decision (the chip row of the item before, with Undo over its end). The
// app header is not shown here (triage.css): the strip says what is unsent and More says the rest of what it said.

import { back, closeSheet, el, sheet } from "../../core/dom.js";
import { itemScreen } from "../../core/itemscreen.js";
import { icon } from "../../core/kit/icons.js";
import { openSheet } from "../../core/kit/sheet.js";
import { statusChip } from "../../core/kit/status.js";
import { t } from "../../core/labels.js";
import { mediaOf } from "../../core/lists.js";

const control = (name, label, onclick, hook) => el("button", { type: "button", "aria-label": label, onclick, hook }, [icon(name)]);

// The header's one status chip (core/unsent.js) says the state that matters most; the strip repeats "Needs you" and
// "Saved on this phone" (the chip's "Sent" is under More).
function showUnsent(slot = document.querySelector(".strip-status")) {
  if (!slot) return;
  const chip = document.getElementById("status-chip");
  const state = chip && !chip.hidden ? chip.dataset.state : "";
  const says = state === "needs" || state === "saved" ? `${state} ${chip.textContent}` : "";
  if (slot.dataset.says === says) return;
  slot.dataset.says = says;
  if (!says) return slot.replaceChildren();
  if (state === "saved") return slot.replaceChildren(statusChip("waiting", chip.textContent));
  const button = el("button", { type: "button", hook: "triage.not-saved", onclick: () => chip.click() }, [statusChip("failed", chip.textContent)]);
  slot.replaceChildren(button);
}

let watching = null;

function watchHeader() {
  if (watching) return;
  watching = new MutationObserver(() => showUnsent());
  watching.observe(document.getElementById("bar"), { subtree: true, childList: true, characterData: true, attributes: true });
}

// What the header said and the strip has no room for, and the picture at full size.
function openMore(item, title, openViewer) {
  const shownNode = (id) => {
    const node = document.getElementById(id);
    return node && !node.hidden && node.textContent ? node : null;
  };
  const chip = document.getElementById("status-chip");
  const waiting = chip && !chip.hidden && chip.dataset.state === "sent" ? chip : null;
  // The PC's line may not have arrived yet (the first status answer is still on its way): fill it when it does.
  const source = document.getElementById("pc-line");
  const pcLine = el("p", { class: "muted", hook: "triage.more-pc-line", hidden: "" });
  const copy = () => {
    pcLine.textContent = source && !source.hidden ? source.textContent : "";
    pcLine.hidden = !pcLine.textContent;
  };
  copy();
  if (source) {
    const watch = new MutationObserver(() => (pcLine.isConnected ? copy() : watch.disconnect()));
    watch.observe(source, { childList: true, characterData: true, subtree: true, attributes: true, attributeFilter: ["hidden"] });
  }
  const action = (text, hook, run) => el("button", { type: "button", text, hook, onclick: () => (closeSheet(), run?.()) });
  sheet(
    el("h2", { text: title }),
    ...[shownNode("environment")].filter(Boolean).map((node) => el("p", { class: "muted", text: node.textContent })),
    pcLine,
    el(
      "div",
      { class: "sheet-actions" },
      [
        waiting && action(waiting.textContent, "triage.more-waiting", () => waiting.click()),
        mediaOf(item) === "image" && action(t("triage.full_size"), "triage.full-size", () => openViewer(item)),
        action(t("core.close"), "triage.more-close"),
      ].filter(Boolean),
    ),
  );
}

// PHONE-UX-11: Info, in a half sheet: the item's panel (info/moreinfo.js, with what other features add to it). The
// panel waits hidden in the stage and is lent to the sheet, so what it has read from the PC is there the next time.
function openInfo(info) {
  const home = info.parentNode;
  info.hidden = false;
  const close = el("button", { type: "button", text: t("core.close"), onclick: closeSheet, hook: "triage.info-close" });
  const node = openSheet({ title: t("triage.info"), size: "half" }, info, el("div", { class: "sheet-actions" }, [close]));
  node.classList.add("info-sheet");
  node.dataset.hook = "triage.info-sheet";
  node.addEventListener("sheetclosed", () => {
    info.hidden = true;
    home.append(info);
  });
}

// Where the item is in its list: the words and the line under them. Again once a page arrives (ahead.js).
export function showPlace(node, index, total) {
  node.firstChild.textContent = t("triage.position", { n: index + 1, total });
  node.lastChild.firstChild.style.width = `${Math.min(100, (100 * (index + 1)) / total)}%`;
}

function strip({ item, title, index, total, atStart, atEnd, step, info, openViewer }) {
  const previous = control("previous", t("triage.previous_item"), () => step(-1), "triage.previous");
  previous.disabled = atStart;
  const next = control("next", t("triage.next_item"), () => step(1), "triage.next");
  next.disabled = atEnd;
  const position = el("div", { class: "strip-position" }, [
    el("span", { hook: "triage.position" }),
    el("span", { class: "strip-progress", "aria-hidden": "true" }, [el("span")]),
  ]);
  showPlace(position, index, total);
  return el("div", { class: "strip", hook: "triage.strip" }, [
    control("close", t("core.close"), () => back.click(), "triage.close"),
    previous,
    position,
    next,
    el("div", { class: "strip-status" }),
    control("info", t("triage.info"), () => openInfo(info), "triage.info"),
    control("more", t("triage.more"), () => openMore(item, title, openViewer), "triage.more"),
  ]);
}

// ``about`` is what the strip needs (the item, its place in the list, how to step); the rest fills the zones below it.
export function decideScreen(about, { kind = "", info, stage, tray, trayKind = "", choices, last }) {
  const top = strip({ ...about, info });
  const node = itemScreen({
    kind: `triage decide ${kind}`,
    top,
    stage,
    tray,
    trayKind,
    choices,
    last,
    hooks: { stage: "triage.stage", tray: "triage.tray", choices: "triage.decisions", last: "triage.last" },
  });
  watchHeader();
  showUnsent(top.querySelector(".strip-status"));
  return node;
}

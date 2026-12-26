// PHONE-AI-SAY: the owner says what they want done with one picture or clip. The PC's AI picks one of the actions the PC
// lists for it and suggests that action's settings. The action opens the way its own button opens it, with its form
// unfilled: each suggestion is a card, and only a press on it puts its value into the form ("form:apply"). Nothing
// here queues.

import { aiState, askAi, keptAge, keptAsk, resumeAi, whyNot } from "../../core/aiask.js";
import { bus } from "../../core/bus.js";
import { actionLabel, section } from "../../core/catalog.js";
import { closeSheet, el, sheet, toast } from "../../core/dom.js";
import { draftId, dropDraft, keepText } from "../../core/drafts.js";
import { t } from "../../core/labels.js";
import { laneOffered } from "../../core/lists.js";
import { canQueue } from "../../core/session.js";

const MAX_WORDS = 300;
// The action sheets and the item screen's More panel ("storyboard"). Never a row of its own on the review screen.
const PLACES = new Set(["rework", "clip", "continue", "again", "storyboard"]);
// The words boxes that take a description of the picture or of what moves (not a Storyboard's name).
const DESCRIBES = new Set(["prompt_tweak", "branch_take"]);

const plain = (text) => text.replace(/[\u0000-\u001f\u007f]+/g, " ").replace(/\s+/g, " ").trim().slice(0, MAX_WORDS);
const muted = (text) => el("p", { class: "muted", text });
// Why the question about the settings gave none, in What next?'s words; nothing where no such question was asked.
const noSettings = ({ unavailable }) => (unavailable ? t("say.no_settings_why", { why: whyNot(unavailable) }) : "");

// The action just opened from what was said, and what was suggested for its form. It lasts as long as that
// action's sheets do: once they are closed, the same action opens as it always does.
let pending = null;
const closed = new MutationObserver(() => {
  if (!document.getElementById("sheet")) drop();
});
function drop() {
  pending = null;
  closed.disconnect();
}
const meant = (item, target) => pending && pending.action === target && item?.sha256 === pending.sha256;

function openChosen(item, answer) {
  drop();
  pending = {
    action: answer.action,
    sha256: item.sha256,
    suggestions: answer.suggestions || [], // one setting each
    used: new Set(), // which of them the owner has pressed, kept for a form that is drawn again
    suggestion: answer.suggestion_id,
    said: answer.said || "",
    why: noSettings(answer),
  };
  closeSheet();
  bus.emit("item:suggest", { item, action: answer.action, open: true });
  if (!document.getElementById("sheet")) return drop();
  closed.observe(document.body, { childList: true });
  toast(t("say.opened", { action: actionLabel(answer.action) }));
}

// What was suggested is seen first: above the folded settings where a form has them, and under the sheet's title
// on a form whose fields are all open (the clip form). A words box keeps the line where it was drawn.
function unfolded(node) {
  setTimeout(() => {
    const folded = node.closest("details");
    if (folded) folded.before(node);
    else if (node.closest(".form-tools")) node.closest(".sheet-body")?.querySelector("h2")?.after(node);
  }, 0);
  return node;
}

// A form with nothing to offer says why, so that it is not read as a finished answer.
const emptyNote = () =>
  pending.why
    ? unfolded(el("p", { class: "muted setting-from", role: "status", hook: "say.why", text: pending.why }))
    : null;

// One suggestion, drawn to look as "What next?" draws one. Its button stays used while this action's sheets live.
function card(target, found, index) {
  const { suggestion, used } = pending;
  const press = el("button", {
    type: "button",
    hook: "say.use",
    text: t(used.has(index) ? "say.used" : "say.use"),
    onclick: () => {
      used.add(index);
      press.disabled = true;
      press.textContent = t("say.used");
      bus.emit("form:apply", { target, values: found.values, note: "from_ai", suggestion });
      const adjust = document.querySelector("#sheet .adjust");
      if (adjust) adjust.open = true; // what changed must be seen
    },
  });
  press.disabled = used.has(index);
  const kept = found.note === "clamped" ? t("say.kept") : "";
  return el("div", { class: "say-card", hook: "say.suggestion" }, [
    el("p", { class: "say-change", text: `✦ ${found.label}${kept}` }),
    el("p", { class: "muted", text: found.why }),
    el("div", { class: "say-use" }, [press]),
  ]);
}

// "form.tools": the action's form is being drawn. Nothing is filled: what was suggested waits to be pressed.
export function fillForm({ item, target }) {
  if (!meant(item, target)) return null;
  if (!pending.suggestions.length) return emptyNote();
  const cards = pending.suggestions.map((found, index) => card(target, found, index));
  return unfolded(el("div", { class: "say-cards" }, [muted(t("say.suggested")), ...cards]));
}

// "words.tools": a words box opened this way can take the owner's own sentence. Nothing is filled without the press.
export function ownWords({ item, target }) {
  if (!meant(item, target)) return null;
  const { said } = pending;
  const use =
    said && DESCRIBES.has(target)
      ? el("div", { class: "assist-row" }, [
          muted(t("say.you_said", { said })),
          el("button", {
            type: "button",
            hook: "say.use-words",
            text: t("say.use_words"),
            onclick: () => bus.emit("form:apply", { target, values: { motion: said } }),
          }),
        ])
      : null;
  const why = emptyNote();
  return use || why ? el("div", {}, [why, use].filter(Boolean)) : null;
}

function answerNodes(item, answer, retry) {
  const said = answer.said ? muted(t("say.you_said", { said: answer.said })) : null;
  const by = muted(
    t("say.by", {
      by: t(answer.by === "remote" ? "say.remote" : "say.local"),
      preview: answer.preview ? t("say.preview") : "",
    }),
  );
  if (answer.action === "none") {
    return [
      said,
      el("p", { hook: "say.none", text: t("say.none") }),
      muted(t("say.can")),
      el("ul", { hook: "say.offered" }, (answer.offered || []).map((id) => el("li", { text: actionLabel(id) || id }))),
      by,
    ];
  }
  const label = actionLabel(answer.action);
  return [
    said,
    noSettings(answer) ? el("p", { hook: "say.why", text: noSettings(answer) }) : null,
    el("div", { class: "assist-row" }, [
      retry ? el("button", { type: "button", hook: "say.retry", text: t("say.retry"), onclick: retry }) : null,
      el("button", {
        type: "button",
        class: "primary",
        hook: "say.open-action",
        text: t("say.open_action", { action: label }),
        onclick: () => openChosen(item, answer),
      }),
    ]),
    by,
  ];
}

export function openSay(item) {
  drop();
  const input = el("textarea", {
    rows: "2",
    maxlength: String(MAX_WORDS),
    placeholder: t("say.placeholder"),
    "aria-label": t("say.box"),
    hook: "say.words",
  });
  const error = el("p", { class: "error", role: "alert" });
  const panel = el("div", { class: "assist-panel", "aria-live": "polite", hook: "say.panel" });
  let unseen = false; // the next answer drawn has not been shown before: it opens its form by itself
  const ask = {
    item,
    form: "say",
    kind: "phone_action",
    panel,
    params: () => ({ text: plain(input.value) }),
    draw: (answer) => {
      // Where the settings were refused and may be asked of the uncensored model, the owner chooses before it opens.
      const retry =
        answer.retry === "uncensored" && answer.action !== "none"
          ? () => {
              unseen = true;
              void askAi({ ...ask, retry: { words: keptAsk(ask)?.words } });
            }
          : null;
      if (unseen && !retry && answer.action !== "none") setTimeout(() => panel.isConnected && openChosen(item, answer), 0);
      unseen = false;
      return answerNodes(item, answer, retry);
    },
    again: () => go(),
    idle: () => panel.replaceChildren(),
  };
  const go = () => {
    error.textContent = plain(input.value) ? "" : t("say.empty");
    if (error.textContent) return input.focus();
    unseen = true;
    void askAi(ask);
    dropDraft(draftId(item, "say")); // what was asked is kept with the answer
  };
  sheet(
    el("h2", { text: t("say.title") }),
    el("label", { class: "assist-words" }, [el("span", { text: t("say.box") }), input]),
    muted(t(item.kind === "video" ? "say.about_clip" : "say.about_picture")),
    error,
    el("div", { class: "sheet-actions" }, [
      el("button", { type: "button", text: t("core.cancel"), onclick: closeSheet }),
      el("button", { type: "button", class: "primary", hook: "say.ask", text: t("say.ask"), onclick: go }),
    ]),
    aiState(),
    panel,
  );
  // What was last asked about this item: an answer not seen yet is drawn at once, a seen one waits behind one button.
  const last = keptAsk(ask);
  if (last) input.value = last.words || "";
  const typed = keepText(draftId(item, "say"), { words: input });
  if (typed.line) input.closest("label").before(typed.line);
  if (!last) return input.focus();
  const resume = () => {
    unseen = !last.result;
    resumeAi(ask, last);
  };
  if (!last.result) return resume();
  panel.replaceChildren(
    el("div", { class: "assist-row" }, [
      el("button", { type: "button", hook: "say.last", text: t("say.last", { age: keptAge(last) }), onclick: resume }),
    ]),
  );
}

// "item.tools": one button, where the PC says it takes a sentence (an older PC or gateway says nothing).
export function sayButton({ item, place }) {
  if (!PLACES.has(place) || !canQueue() || section("assist")?.body?.say !== true) return null;
  if (!item?.library_id || (item.kind !== "image" && item.kind !== "video")) return null;
  // A PC without an Again lane has no Again sheet, and this button must not make one.
  if (place === "again" && !laneOffered("again", "clip")) return null;
  return el("div", { class: "assist-row" }, [
    el("button", { type: "button", hook: "say.open", text: t("say.open"), onclick: () => openSay(item) }),
  ]);
}

// The sheet "Harvest…" opens in place: a name, an optional movement label, the PC's own summary of the cut, and Save.
// A harvest is permanent, so it is always a summary first and then Save. With the PC away or slow the request can wait
// on the phone (RG-160): the PC harvests when it is back.

import { idempotencyKey } from "../../core/api.js";
import { sendRequest, waitFor } from "../../core/ask.js";
import { harvestRefusal, refusalText } from "../../core/catalog.js";
import { closeSheet, el, sheet } from "../../core/dom.js";
import { draftId, dropDraft, keepText } from "../../core/drafts.js";
import { goButton, laterButton, notSent, queueForLater, stepLine } from "../../core/flow.js";
import { t } from "../../core/labels.js";

const MOTIONS = ["wave", "turn", "dance", "walk"];
const MAX_NAME = 120;
const MAX_LABEL = 40;
const SHOWN = 3; // movements already cut that are named

const clean = (value, max) => value.replace(/[\u0000-\u001f\u007f]+/g, " ").trim().slice(0, max);
const button = (text, onclick, className = "") => el("button", { type: "button", class: className, text, onclick });
const plural = (count) => `${count} frame${count === 1 ? "" : "s"}`;

function dated(now = new Date()) {
  const two = (value) => String(value).padStart(2, "0");
  return `Movement, ${now.getFullYear()}-${two(now.getMonth() + 1)}-${two(now.getDate())} ${two(now.getHours())}:${two(now.getMinutes())}`;
}

function existingLine(result) {
  if (result.reuse) return "Already harvested from these frames; nothing will be re-encoded.";
  const found = result.existing || [];
  if (!found.length) return "";
  const named = found.slice(0, SHOWN).map((one) => `${one.name} (frames ${one.start}–${one.end - 1})`);
  return `Already cut from this clip: ${named.join(", ")}${found.length > SHOWN ? ` and ${found.length - SHOWN} more` : ""}.`;
}

function showSaved(result, typed, { again, done }) {
  const made = result.status === "harvested";
  const dropped = (result.not_applied || []).filter((member) => member === "label" || typed);
  sheet(
    el("h2", { text: made ? `Saved as ${result.name}` : `Already harvested as ${result.name}` }),
    el("p", { text: made ? `${plural(result.frames)}, ${result.seconds.toFixed(1)} s, in the Motion Library on the PC.` : "Nothing was re-encoded." }),
    dropped.length ? el("p", { class: "muted", text: `Your ${dropped.join(" and ")} was left out: the saved movement keeps its own.` }) : null,
    result.lane === "failed" ? el("p", { class: "error", text: "The movement is saved, but the lane was not updated. Use Mark done." }) : null,
    el("div", { class: "sheet-actions" }, [
      button("Cut another", () => (closeSheet(), again())),
      button("Done", () => (closeSheet(), done()), "primary"),
    ]),
  );
}

// ``cut``: {item, first, last, seconds, followMax}; ``after``: {saved(), again(), done()}.
export function harvestSheet(cut, after) {
  const target = { item: { library_id: cut.item.library_id, sha256: cut.item.sha256 } };
  let label = "";
  let typed = false; // the owner wrote the name
  let prepared = null; // {recordId, revision, name, label}: the PC's summary of what is on the sheet
  let asking = null; // the prepare on its way
  const name = el("input", { type: "text", maxlength: String(MAX_NAME), "aria-label": "Name", autocomplete: "off" });
  name.value = dated();
  const other = el("input", { type: "text", maxlength: String(MAX_LABEL), "aria-label": "Movement", placeholder: "Which movement?", autocomplete: "off" });
  other.hidden = true;
  const chips = el("div", { class: "chips harvest-motions", role: "group", "aria-label": "Movement (optional)" });
  const said = el("div", { class: "harvest-said", "aria-live": "polite" });
  const save = goButton(t("flow.save"), () => confirm());
  const away = laterButton(() => later());
  away.className = ""; // Save stays the main button

  const members = () => {
    const found = { first_s: cut.first, last_s: cut.last };
    const named = clean(name.value, MAX_NAME);
    const moved = clean(label === "other" ? other.value : label, MAX_LABEL);
    if (named) found.name = named;
    if (moved) found.label = moved;
    return found;
  };
  const same = (found) => (found.name || "") === (prepared.name || "") && (found.label || "") === (prepared.label || "");

  const drawChips = () =>
    chips.replaceChildren(
      ...[...MOTIONS, "other"].map((id) =>
        el("button", {
          type: "button",
          text: id === "other" ? "other…" : id,
          "aria-pressed": String(label === id),
          onclick: () => {
            label = label === id ? "" : id;
            other.hidden = label !== "other";
            if (!typed) name.value = label && label !== "other" ? label : dated();
            if (label === "other") other.focus();
            drawChips();
          },
        }),
      ),
    );

  const follow = (seconds) =>
    cut.followMax && seconds > cut.followMax + 1e-3
      ? el("p", { class: "muted", text: `Follow a movement uses the first ${cut.followMax.toFixed(1)} s.` })
      : null;
  const say = (text, kind = "muted") => said.replaceChildren(el("p", { class: kind, text }), ...[follow(cut.seconds)].filter(Boolean));
  const summarise = (summary, result, note) =>
    said.replaceChildren(
      ...[
        note ? el("p", { class: "error", text: note }) : null,
        ...summary.lines.map((line) => el("p", { text: line })),
        result && existingLine(result) ? el("p", { class: "muted", text: existingLine(result) }) : null,
        follow(result?.seconds ?? cut.seconds),
      ].filter(Boolean),
    );

  const node = sheet(
    el("h2", { text: "Harvest movement" }),
    stepLine(1, { outcome: t("flow.save") }),
    name,
    chips,
    other,
    said,
    el("div", { class: "sheet-actions harvest-confirm" }, [button("Close", closeSheet), away, save]),
  );
  const alive = () => document.getElementById("sheet") === node;
  name.addEventListener("input", () => (typed = true));
  const draft = draftId(cut.item, `harvest-${cut.first}-${cut.last}`);
  const kept = keepText(draft, { name, movement: other }, { base: { name: name.value, movement: "" } });
  if (other.value) {
    label = "other";
    other.hidden = false;
  }
  if (kept.line) name.before(kept.line);
  drawChips();

  async function exchange(params) {
    const { record_id: recordId } = await sendRequest({ control: "motion_harvest", target, params, idempotency_key: idempotencyKey() });
    const answer = await waitFor(recordId, alive);
    return answer && { recordId, answer };
  }

  const failed = (error) => {
    if (!alive()) return;
    away.hidden = Boolean(error.status);
    say(error.status ? notSent(error) : t("flow.gone"), "error");
  };

  const notPossible = (answer) => {
    away.hidden = true; // asked again later it would be refused again
    say(harvestRefusal(answer) || `Not possible: ${refusalText(answer)}`, "error");
  };

  // The PC's summary of the cut with this name and label.
  async function prepare() {
    const params = { step: "prepare", ...members() };
    prepared = null;
    away.hidden = false;
    say(t("flow.asking"));
    try {
      const found = await exchange(params);
      if (!found || !alive()) return;
      const { recordId, answer } = found;
      const summary = answer.receipt?.action_summary;
      if (answer.state === "pending") return say(t("flow.silent"), "error");
      if (answer.state !== "applied" || !summary) return notPossible(answer);
      prepared = { recordId, revision: summary.revision, name: params.name, label: params.label };
      away.hidden = true;
      summarise(summary, answer.receipt.result?.motion_harvest);
    } catch (error) {
      failed(error);
    }
  }

  async function confirm() {
    save.disabled = true;
    try {
      await asking;
      if (!alive()) return;
      if (!prepared || !same(members())) await (asking = prepare());
      if (!alive() || !prepared) return;
      const params = { step: "confirm", prepared_record: prepared.recordId, summary_revision: prepared.revision };
      const kept = prepared;
      say("The PC is saving the movement…");
      const found = await exchange(params);
      if (!found || !alive()) return;
      const { recordId, answer } = found;
      const summary = answer.receipt?.action_summary;
      if (answer.state === "applied") {
        dropDraft(draft);
        after.saved();
        return showSaved(answer.receipt.result.motion_harvest, typed, after);
      }
      if (answer.state === "pending") return say("Still working. The PC finishes it on its own.");
      if (answer.reason_code === "summary_changed" && summary) {
        prepared = { ...kept, recordId, revision: summary.revision };
        return summarise(summary, answer.receipt.result?.motion_harvest, t("flow.changed"));
      }
      prepared = null;
      notPossible(answer);
    } catch (error) {
      failed(error);
    } finally {
      save.disabled = false;
    }
  }

  // "queue": the PC checks and harvests it when the request arrives. The marks stay until it is saved.
  function later() {
    dropDraft(draft);
    queueForLater({ control: "motion_harvest", target }, members());
  }

  asking = prepare();
}

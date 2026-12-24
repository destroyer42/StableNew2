// PHONE-REDO-ENGINE: another engine and other finishing for a clip that is made again. The PC says which engines can take
// the clip and what its own finishing is (``item_settings`` asked with ``again``); only what differs from the clip's own is
// sent, so an untouched sheet asks for the job it always asked for. A PC without it gets the sheet as it was.

import { helped } from "../../core/controls.js";
import { el } from "../../core/dom.js";
import { askSettings } from "../../core/itemsettings.js";
import { reviewLists } from "../../core/lists.js";
import { t } from "../../core/labels.js";
import { finishingControls } from "./finishing.js";
import { engines, field, NEGATIVE_NO_EFFECT, selectBox, tickBox } from "./form.js";

export const againEngineClaimed = () => reviewLists()?.body?.again_engine === true;

const known = (id) => engines().find((engine) => engine.id === id);

// The engine box over ``rows`` ([{id, label, why?}]), with "Show experimental" where that hides one. "" is the clip's own.
function engineBox(own, changed) {
  const picker = selectBox(t("clips.again_engine"), [["", own]]);
  picker.dataset.hook = "clips.again-engine";
  const showAll = tickBox(t("clips.show_experimental"));
  showAll.input.dataset.hook = "clips.again-show-experimental";
  let rows = [];
  const hidden = (row) => Boolean(known(row.id)?.needs_show_experimental);
  const draw = () => {
    const kept = picker.value;
    const listed = rows.filter((row) => showAll.input.checked || row.id === kept || !hidden(row));
    picker.replaceChildren(
      el("option", { value: "", text: own }),
      ...listed.map((row) => {
        const option = el("option", { value: row.id, text: row.label });
        option.disabled = Boolean(row.why);
        return option;
      }),
    );
    picker.value = kept;
    showAll.node.hidden = !rows.some(hidden);
  };
  const redraw = () => {
    draw();
    changed();
  };
  showAll.input.addEventListener("change", redraw);
  picker.addEventListener("change", redraw);
  return {
    nodes: [helped(field(t("clips.again_engine"), picker), "video.engine"), helped(showAll.node, "video.engine.experimental")],
    value: () => picker.value,
    fill: (found, first) => {
      rows = found;
      if (first) own = first;
      draw();
    },
    // A recipe's engine is shown even when it is experimental.
    set: (id) => {
      if (id && ![...picker.options].some((option) => option.value === id)) picker.append(el("option", { value: id, text: id }));
      picker.value = id;
      redraw();
    },
  };
}

// The no-effect line of the negative box, for the engine that will run.
export function negativeLine(ignoredByOwn) {
  const line = el("p", { class: "muted", role: "status", hook: "clips.negative-no-effect", text: NEGATIVE_NO_EFFECT });
  const show = (id) => (line.hidden = !(id ? known(id)?.supports?.includes("no_negative") : ignoredByOwn));
  show("");
  return { line, show };
}

// One clip. ``changed(id)`` runs when the engine changes ("" is its own).
export function againEngine(item, changed) {
  if (!againEngineClaimed()) return null;
  const status = el("p", { class: "muted", role: "status", hook: "clips.again-status", text: t("clips.again_asking") });
  const node = el("div", { hook: "clips.again-choices" }, [status]);
  let answer = null; // the PC's ``again``
  let asking = false;
  let over = false; // it said this clip keeps its own
  let wish = null; // what a recipe asked for before the PC answered
  let box = null;
  let smooth = null;
  let finishing = null;
  const note = el("p", { class: "muted", role: "status", hook: "clips.again-length" });
  const row = (id) => answer?.engines.find((each) => each.id === id);

  const refresh = () => {
    const chosen = row(box.value());
    note.textContent = chosen?.seconds ? t("clips.again_seconds", { seconds: chosen.seconds.toFixed(1) }) : "";
    note.hidden = !note.textContent;
    changed(box.value());
  };
  const build = () => {
    const own = row(answer.engine)?.label;
    box = engineBox(t("clips.as_it_was"), refresh);
    const others = answer.engines.filter((each) => each.id !== answer.engine);
    box.fill(others, own ? t("clips.again_own", { label: own }) : "");
    smooth = tickBox(t("clips.again_smooth"));
    smooth.input.checked = answer.finishing.smooth;
    smooth.input.dataset.hook = "clips.again-smooth";
    finishing = finishingControls(answer.finishing);
    const refused = others.filter((each) => each.why);
    const reasons = el("details", { hook: "clips.again-reasons" }, [
      el("summary", { text: t("clips.again_refused", { count: refused.length }) }),
      ...refused.map((each) => el("p", { class: "muted", text: each.why })),
    ]);
    reasons.hidden = !refused.length;
    node.replaceChildren(...box.nodes, note, reasons, helped(smooth.node, "video.smoothing"), ...finishing.nodes, status);
    status.textContent = "";
    status.hidden = true;
    refresh();
  };
  const say = (text) => {
    status.hidden = !text;
    status.textContent = text;
  };
  // Why the engine cannot be set, or "" when it was.
  const choose = (id) => {
    if (id === answer.engine) box.set("");
    else if (!row(id)) return t("clips.again_unknown");
    else if (row(id).why) return row(id).why;
    else box.set(id);
    return "";
  };
  const settle = () => {
    const asked = wish;
    wish = null;
    if (!asked) return;
    if (!answer) return say(`${status.textContent} ${t("clips.again_wish_lost")}`);
    if (asked.smooth !== undefined) smooth.input.checked = asked.smooth;
    say(asked.workflow_id === undefined ? "" : choose(asked.workflow_id));
  };
  // Runs each time the sheet is drawn; asks once, and again only when the answer never came.
  const start = async () => {
    if (answer || asking || over) return;
    asking = true;
    say(t("clips.again_asking"));
    const told = await askSettings(item, () => node.isConnected).catch(() => null);
    asking = false;
    if (!told && !node.isConnected) return; // the sheet is away; it asks again when it is back
    answer = told?.found?.again || null;
    over = Boolean(told?.found) && !answer;
    if (answer) build();
    else say(t(over ? "clips.again_keeps" : "clips.again_away"));
    settle();
  };
  const settings = () => {
    if (!answer) return {};
    const found = {};
    if (box.value()) found.workflow_id = box.value();
    if (smooth.input.checked !== answer.finishing.smooth) found.smooth = smooth.input.checked;
    return { ...found, ...finishing.settings(smooth.input.checked) };
  };
  const problem = () => {
    if (wish) return t("clips.again_wait");
    if (!answer) return "";
    const chosen = row(box.value());
    if (chosen?.why) return chosen.why;
    // An untouched clip is the PC's to judge, as before.
    if (!Object.keys(settings()).length || (chosen || answer).frames) return "";
    return finishing.needsFrames(smooth.input.checked) ? t("clips.again_no_frames") : "";
  };
  const apply = (wanted, report) => {
    const id = wanted.workflow_id;
    const asked = {};
    if (typeof id === "string") {
      const label = row(id)?.label || known(id)?.label || id;
      if (over) report.skip("workflow_id", t("clips.again_keeps"));
      else if (!answer) {
        asked.workflow_id = id;
        report.fill("workflow_id", label, t("clips.again_when_answered"));
      } else {
        const why = choose(id);
        if (why) report.skip("workflow_id", why);
        else report.fill("workflow_id", label);
      }
    }
    if (typeof wanted.smooth === "boolean") {
      if (over) report.skip("smooth", t("clips.again_keeps"));
      else {
        if (answer) smooth.input.checked = wanted.smooth;
        else asked.smooth = wanted.smooth;
        report.fill("smooth", wanted.smooth ? "on" : "off");
      }
    }
    if (Object.keys(asked).length) wish = { ...wish, ...asked };
    if (wish && !asking) start();
  };
  // What a recipe holds: the engine and the smoothing, as Make a clip keeps them.
  const held = () => {
    const { workflow_id, smooth: smoothed } = settings();
    return { ...(workflow_id ? { workflow_id } : {}), ...(smoothed === undefined ? {} : { smooth: smoothed }) };
  };
  return { node, start, settings, problem, apply, held, value: () => box?.value() || "" };
}

// Many clips: the PC checks each one, names what the engine cannot take, and goes on with the others.
export function againBatchEngine(changed) {
  if (!againEngineClaimed()) return null;
  const one = engines().filter((engine) => !["end_picture", "clip_files"].some((token) => engine.supports?.includes(token)));
  const box = engineBox(t("clips.again_each_own"), () => changed(box.value()));
  box.fill(one.map(({ id, label }) => ({ id, label })));
  return {
    nodes: [...box.nodes, el("p", { class: "muted", text: t("clips.again_batch_checks") })],
    value: box.value,
    settings: () => (box.value() ? { workflow_id: box.value() } : {}),
    apply: (wanted, report) => {
      if (typeof wanted.workflow_id !== "string") return;
      const found = one.find((engine) => engine.id === wanted.workflow_id);
      if (!found) return report.skip("workflow_id", t("clips.again_unknown"));
      box.set(found.id);
      report.fill("workflow_id", found.label);
    },
  };
}

// Whether the helper box is offered: by the chosen engine, else by the clip's own.
export const takesOn = (id, own) => (id ? Boolean(known(id)?.helpers) : own);

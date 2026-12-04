// Motion words to pick from in the clip sheets (MOTION-PROMPTS). "Motion ideas ▸" opens a list inside the sheet:
// Saved (the owner's motion prompts, P5 clip recipes), Suggested (asked of the PC's AI for this picture, or the clip's
// last frame) and From kept clips (motion words of clips kept or rated 4 or 5, best first). The lists are the PC's
// "motion_prompts" section. Picking one fills the motion field ("form:apply"); nothing is queued. "☆" saves the
// field's words through the PC's recipe_save. Everything opens in place: no picture is covered or shrunk.

import { api, idempotencyKey } from "../../core/api.js";
import { sendRequest, waitFor } from "../../core/ask.js";
import { bus } from "../../core/bus.js";
import { refreshSection, refusalText, section } from "../../core/catalog.js";
import { el, toast } from "../../core/dom.js";
import { STATUS_STALE_MS } from "../../core/status.js";

export const FORMS = new Set(["make_video", "rerun_clip", "continue_clip"]);
const SETTINGS_VERSION = 1; // the clip sets' version (features/clips)
const MAX_NAME = 60;
const TABS = [
  ["saved", "Saved"],
  ["suggested", "Suggested"],
  ["kept", "From kept clips"],
];
const EMPTY = {
  saved: "Nothing saved yet. Type motion words and press ☆ to keep them.",
  kept: "No kept or highly rated clip has motion words recorded yet.",
};
const UNAVAILABLE = {
  not_set_up: "The AI on the PC is not set up for pictures (it needs the remote worker with a vision model).",
  cannot_load: "The AI on the PC could not load: not enough free memory right now. Ask again later.",
  generating: "The PC is making pictures or clips; its AI runs when nothing is generating. Ask again later.",
  busy: "The AI on the PC is answering another request. Ask again in a minute.",
  timed_out: "The AI on the PC took too long and was stopped. Ask again later.",
  no_answer: "The AI on the PC gave no answer it could use. Ask again.",
  refused: "The AI on the PC would not answer this.",
  nothing_usable: "The AI's ideas could not be used. Ask again.",
};

const button = (text, onclick, extra = {}) => el("button", { type: "button", text, onclick, ...extra });
const plain = (text) => String(text || "").replace(/[\u0000-\u001f\u007f]+/g, " ").replace(/\s+/g, " ").trim();
export const listed = () => section("motion_prompts")?.body || null;
export const sync = (now = false) => refreshSection("motion_prompts", now ? 0 : 60000);

// A name for saved words: the words, cut at a word near 60 characters (the PC's rule).
export function nameOf(words) {
  const text = plain(words).replace(/[\\/]/g, " ");
  if (text.length <= MAX_NAME) return text;
  const cut = text.slice(0, MAX_NAME - 1).replace(/\s+\S*$/, "") || text.slice(0, MAX_NAME - 1);
  return `${cut.replace(/[ ,.;]+$/, "")}…`;
}

const keptLine = (idea) =>
  `Worked in ${idea.kept} of ${idea.tried} clip${idea.tried === 1 ? "" : "s"}${idea.rating ? ` · rated ${idea.rating}` : ""}`;

// Fill the form's motion words. A suggestion carries its id, as P7's Apply does.
function pick(target, words, note, suggestion) {
  bus.emit("form:apply", { target, values: { motion: words }, ...(suggestion ? { note: "from_ai", suggestion } : {}) });
  note.textContent = `Motion words filled: “${words}”.`;
  toast("Motion words filled. Nothing is queued until you ask.");
}

function choices(target, ideas, note, detail, suggestion) {
  return el(
    "div",
    { class: "motion-picks", role: "list" },
    ideas.map((idea) =>
      el("button", { type: "button", class: "motion-pick", role: "listitem", onclick: () => pick(target, idea.text, note, suggestion) }, [
        el("span", { class: "motion-text", text: idea.text }),
        el("span", { class: "muted motion-detail", text: detail(idea) }),
      ]),
    ),
  );
}

async function pcAway() {
  try {
    const { pc_seen_at: seen, now } = await api("/api/requests");
    return !seen || Date.parse(now) - Date.parse(seen) > STATUS_STALE_MS;
  } catch (error) {
    return !error.status;
  }
}

// One AI ask for this item, drawn into ``place``.
async function suggest(context, place, note) {
  const token = {};
  place.ask = token;
  const alive = () => place.isConnected && place.ask === token;
  const show = (...nodes) => alive() && place.replaceChildren(...nodes.filter(Boolean));
  const again = button("Ask again", () => suggest(context, place, note));
  const done = (text) => show(el("p", { class: "muted", text }), again);
  show(el("p", { class: "muted", text: "Checking that the PC is there…" }));
  if (await pcAway()) return done("The PC is away. Ask again when it is back.");
  let recordId = "";
  show(
    el("p", { class: "muted", text: "Asking the AI on the PC for motion ideas… This can take a minute." }),
    button("Stop waiting", async () => {
      place.ask = null;
      place.replaceChildren(button("Suggest ✦", () => suggest(context, place, note)));
      if (recordId) await api(`/api/actions/${recordId}/cancel`, {}).catch(() => null);
    }),
  );
  try {
    ({ record_id: recordId } = await sendRequest({
      control: "assist",
      target: { item: { library_id: context.item.library_id, sha256: context.item.sha256 } },
      params: { step: "prepare", ask: "motion_ideas", for: context.target },
      idempotency_key: idempotencyKey(),
    }));
    const answer = await waitFor(recordId, alive);
    if (!answer) return;
    if (answer.state === "pending") return done("The PC has not answered. It may be off or busy; ask again later.");
    const result = answer.receipt?.result?.assist;
    if (answer.state === "applied" && result?.suggestions?.length) {
      const ideas = result.suggestions.map((found) => ({ text: found.values.motion, why: found.why })).filter((idea) => idea.text);
      return show(
        choices(context.target, ideas, note, (idea) => idea.why, result.suggestion_id),
        el("p", { class: "muted", text: "Ideas from the PC's AI. Pick one to fill the motion words." }),
        again,
      );
    }
    const reason = answer.receipt?.result?.assist?.unavailable;
    const control = answer.receipt?.detail === "control_unavailable";
    done(UNAVAILABLE[reason] || (control ? "StableNew on the PC does not offer this yet." : `Not possible: ${refusalText({ ...answer, control: "assist" })}`));
  } catch (error) {
    done(error.status ? `Not sent: ${error.code}.` : "Not sent: no connection.");
  }
}

function list(context, note, batch = false) {
  const panel = el("div", { class: "motion-panel", hidden: "" });
  const body = el("div", { class: "motion-body", "aria-live": "polite" });
  const suggested = el("div", {}, [button("Suggest ✦", () => suggest(context, suggested, note))]);
  const tabsShown = batch ? TABS.filter(([key]) => key !== "suggested") : TABS;
  const tabs = new Map();
  const draw = (name) => {
    for (const [key, tab] of tabs) tab.setAttribute("aria-selected", String(key === name));
    const found = listed();
    if (name === "suggested") return body.replaceChildren(suggested);
    const ideas = (found && Array.isArray(found[name]) && found[name]) || [];
    if (!found) return body.replaceChildren(el("p", { class: "muted", text: "The PC has not sent its motion prompts yet." }));
    body.replaceChildren(
      ideas.length
        ? choices(context.target, ideas, note, name === "kept" ? keptLine : (idea) => (idea.name !== idea.text ? `Saved as ${idea.name}` : "Saved"))
        : el("p", { class: "muted", text: EMPTY[name] }),
    );
  };
  let current = "saved";
  const row = el(
    "div",
    { class: "motion-tabs", role: "tablist" },
    tabsShown.map(([key, label]) => {
      const tab = button(label, () => draw((current = key)), { role: "tab", "aria-selected": "false" });
      tabs.set(key, tab);
      return tab;
    }),
  );
  panel.append(row, body);
  const changed = (name) => {
    if (!panel.isConnected) return bus.off("catalog:changed", changed);
    if (name === "motion_prompts" && !panel.hidden) draw(current);
  };
  bus.on("catalog:changed", changed);
  const open = button("Motion ideas ▸", () => {
    panel.hidden = !panel.hidden;
    open.setAttribute("aria-expanded", String(!panel.hidden));
    open.textContent = panel.hidden ? "Motion ideas ▸" : "Motion ideas ▾";
    if (!panel.hidden) {
      draw(current);
      void sync();
    }
  }, { "aria-expanded": "false" });
  return { open, panel };
}

// "☆": save the form's motion words as a motion prompt, after the PC's summary.
function star(context, note) {
  const place = el("div", { class: "motion-save" });
  const save = async () => {
    const words = plain(context.read?.().motion);
    if (!words) return place.replaceChildren(el("p", { class: "muted", text: "Type motion words first, then press ☆." }));
    if (listed() && listed().can_save === false) {
      return place.replaceChildren(el("p", { class: "muted", text: "StableNew on the PC cannot save motion prompts yet." }));
    }
    const params = { name: nameOf(words), for: "make_video", values: { motion: words }, settings_version: SETTINGS_VERSION };
    const alive = () => place.isConnected;
    const exchange = async (body) => {
      const { record_id: recordId } = await sendRequest({ control: "recipe_save", target: { recipe: null }, params: body, idempotency_key: idempotencyKey() });
      return { recordId, answer: await waitFor(recordId, alive) };
    };
    place.replaceChildren(el("p", { class: "muted", text: "Asking the PC…" }));
    try {
      const { recordId, answer } = await exchange({ step: "prepare", ...params });
      if (!answer || !alive()) return;
      const summary = answer.receipt?.action_summary;
      if (answer.state !== "applied" || !summary) {
        return place.replaceChildren(el("p", { class: "error", text: `Not saved: ${refusalText({ ...answer, control: "recipe_save" })}` }));
      }
      const confirm = button("Save", async (event) => {
        event.currentTarget.disabled = true;
        const confirmed = await exchange({ step: "confirm", prepared_record: recordId, summary_revision: summary.revision });
        if (!alive() || !confirmed.answer) return;
        if (confirmed.answer.state !== "applied") {
          return place.replaceChildren(el("p", { class: "error", text: `Not saved: ${refusalText(confirmed.answer)}` }));
        }
        place.replaceChildren();
        note.textContent = `Saved “${params.name}” to your motion prompts.`;
        toast("Saved to your motion prompts");
        void sync(true);
      }, { class: "primary" });
      place.replaceChildren(
        el("p", { class: "muted", text: `Save “${words}” to your motion prompts?` }),
        el("div", { class: "sheet-actions" }, [button("Cancel", () => place.replaceChildren()), confirm]),
      );
    } catch (error) {
      if (alive()) place.replaceChildren(el("p", { class: "error", text: `Not sent: ${error.code || "no connection"}.` }));
    }
  };
  return { open: button("☆", save, { "aria-label": "Save to my motion prompts", class: "motion-star" }), place };
}

// The slot's contribution under a clip form: {item, target, read}. Continue has no motion words to save, so no star.
export function motionTools(context) {
  // PB-2: Make clips has no one picture, so no AI Suggested list and no ☆ (which saves for ``make_video``).
  const batch = context.target === "clip_batch" && context.batch > 0;
  if (!batch && (!FORMS.has(context.target) || !context.item?.library_id)) return null;
  const note = el("p", { class: "muted motion-note" });
  const ideas = list(context, note, batch);
  const save = batch || context.target === "continue_clip" ? null : star(context, note);
  return el("div", { class: "motion-tool" }, [
    el("div", { class: "motion-row" }, [ideas.open, save?.open]),
    ideas.panel,
    save?.place,
    note,
  ]);
}

// Notifications between the core and the features: never a return value. Adding a topic is a core change.

const TOPICS = Object.freeze([
  "app:started", // the first screen is on its way
  "app:refresh", // the periodic, or back-on-the-page, refresh
  "route:start", // a new screen is about to be drawn
  // PHONE-UX-20.
  "live:changed", // (topics) the gateway says these changed: "lists", "run/<list id>", "catalog/<section>", ...
  "live:state", // (on) live updates started or stopped
  "session:lost", // the gateway no longer knows this phone
  "session:grants", // () what this phone may do became known, or changed
  "items:changed", // item rows changed under the screen
  "item:restored", // Undo put the triage back on an item
  "grid:wanted", // (runId) there is nothing to triage: show the run's grid
  "outbox:sent", // (entry, state) the gateway answered a saved action request
  "unsent:changed", // () a list of unsent or refused entries changed: the header chip redraws
  "downloads:changed", // () a downloaded run on this phone changed: its controls redraw (PHONE-UX-24)
  "requests:changed", // () what this phone asked the PC for, or its answers, changed: the Queue redraws its rows
  "tags:wanted", // (item, tags) an action says what is wrong with the item
  "rework:closed", // (item) the sheet of a rework was closed: review moves on
  "flow:admitted", // ({items, action}) the PC admitted a clip request (core/flow.js, the batch loop): Create > Recent lists it
  "flow:waiting", // ({items, action, record?, reason?}) such a request was sent and is not admitted: out, or refused (core/flow.js)
  "action:asked", // ({node, item, action, recordId, step}) the PC was asked and has not answered
  // PHONE-CONTROL 4.2.
  "catalog:changed", // (name) a catalog section the PC publishes changed on this phone
  "form:apply", // ({target, values, note}) fill a settings form, from a recipe or a suggestion
  "form:applied", // ({target, name, filled, skipped}) a clip sheet applied a recipe: what it set and what it could not
  "queue:changed", // the PC's queue as this phone knows it changed
  // REVIEW-LANES.
  "decision:held", // (keys, by) new decisions are held for Undo; ``by`` is whoever made them
  "decision:undone", // (keys) Undo took those decisions back
  "item:tools", // ({item, place}) open a workflow's sheet for the item (a lane's Rework ▸)
  "clip:reopen", // ({item, action, asked}) a refused clip request's form, filled with what was asked (features/clips)
  "item:suggest", // ({item, action, open?}) the action an item's lane suggests; open: ask it now (Fix ▸)
  // PHONE-BATCH.
  "fixes:run", // ({name, heading, entries, settings, finished, ...}) fix many pictures: ask, one summary, confirm
  "batch:cancel", // ({batch}) cancel the waiting jobs of a batch: the PC's summary first (PB-5)
  // PHONE-ENGINE.
  // PHONE-UPLOAD.
  "upload:wanted", // ({purpose, host, use}) a form's "Send from this phone" was tapped: fill ``host`` with the panel
  "follow:open", // ({item}) open Follow a movement on this picture (Align to my picture, from the engine sheet)
]);

export function createBus() {
  const listeners = new Map(TOPICS.map((topic) => [topic, []]));
  const of = (topic) => {
    const found = listeners.get(topic);
    if (!found) throw new Error(`no topic named ${topic}`);
    return found;
  };
  return {
    on(topic, fn) {
      of(topic).push(fn);
    },
    off(topic, fn) {
      const found = of(topic);
      const at = found.indexOf(fn);
      if (at >= 0) found.splice(at, 1);
    },
    // At once and in the order subscribed: a listener has run when emit returns.
    emit(topic, ...values) {
      for (const fn of [...of(topic)]) fn(...values);
    },
  };
}

export const bus = createBus();

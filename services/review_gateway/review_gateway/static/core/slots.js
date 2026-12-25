// Named extension points (PHONE-CORE 2.2). A feature contributes; the host renders, asks or claims without knowing
// who answers. Contributions run in the order the features started, which is each feature's "order". Adding a name
// is a core change.

const NAMES = Object.freeze([
  "home.needs", // render ({status}): the "Needs you" strip's entries, each {title, detail?, iconName, hook, to?} or a
  // promise of one or null (PHONE-UX-17B); "to" is the address a tap opens
  "home.prepare", // ask: promises to wait for before the home screen is drawn
  "tile.marks", // render ({item}): marks on a grid tile
  "item.status", // render ({item}): text added to the item's status line
  "item.info", // render ({item, other}): the "More info" panel; the triage puts later results in it
  "info.recipe", // render ({item, target, values}): "Save as recipe" for the settings More info read (MORE-INFO-2)
  "item.tools", // render ({item, place?}): controls under the item; the triage asks for one place's ("rework", "clip"
  // or "continue") on that workflow's sheet, and a contribution with nothing for that place gives nothing
  "item.view", // claim ({item, ...triage controls}): show this item another way
  "action.open", // claim ({why, item, action, extra, answer}): take over a phone action
  "delete.warn", // ask or claim ({items}): {text, confirm(proceed)} when a delete needs a warning
  "items.overlay", // ask ({items}): lay work not yet sent over rows just read
  // PHONE-CONTROL 4.2: what the control packages plug into.
  "nav.tabs", // render: {id, label, order, hash} of a tab in the bottom bar
  "create.cards", // render: the Create tab's cards, each {id, title, summary, reason (when it cannot run), order, hook, open, count?}
  "more.rows", // render: the More tab's rows, each {group: "improve", "pc" or "phone", row: the element, or null}
  "queue.rows", // render: the Queue tab's sections between "The PC" and "Up next" (a contribution may give a list)
  "form.tools", // render ({target, descriptors, read, item?, action?}): buttons under a settings form
  "item.result", // render ({item}): lines under a result, beside its original
  "words.tools", // render ({item, target, max}): under an action's one-line words box; fills it by "form:apply"
  // PHONE-MOTION.
  "movement.tools", // render ({movement}): buttons in the row under a movement's preview (Follow this ▸)
  "clip.modes", // render ({item}): the chips at the top of the Make a clip sheet (From words, Follow a movement; PM-3)
  "clip.engine", // render ({item, engineId()}): under the Make a clip engine picker (About this engine); item is null for a batch
  // REVIEW-LANES.
  "lane.front", // render ({item}): chips before the lanes on the triage's lane line, for the item on screen
  "review.home", // render ({status, sections}): the Review home's rows after the folders (Learned)
  "delete.suggest", // ask ({item}): reason ids to offer on a Delete's chip row, asked once when it is made
  "rating.done", // render ({task}): lines under the result of a sitting the PC has recorded, never before
  // MODEL-PAGE.
  "model.links", // render ({key?, entry?, hook}): a button to that model's own page (or to the list of models)
  "model.next", // ask ({key, tested}): the next test there is for a model: {title?, hash} or {reason, text?}; without a key: a promise
  // of what the answer needs from the PC
  // PHONE-BATCH.
  "select.actions", // render ({items, total, place}): entries {label, applies?, note?, run({items, done})} of the Do ▾ sheet
]);

// PHONE-LOADER-NARROW: what a slot is asked for, so the loader brings in only who serves that. In its feature.js a feature
// says "slot@place" for what it contributes to (``serves``) and for what its own code asks (``shows``), and in ``via`` what
// it asks when it comes for one slot only. All three are plain text the server reads; one left out costs speed, not a button.
export const PLACES = Object.freeze({
  "item.tools": ["rework", "clip", "continue", "again", "harvest", "storyboard", "whole"], // whole: asked with no place
  "form.tools": ["item", "batch", "pack"], // a form about one picture or clip, about a selection, about a prompt pack
});

export function createSlots() {
  const contributions = new Map(NAMES.map((name) => [name, []]));
  const of = (name) => {
    const found = contributions.get(name);
    if (!found) throw new Error(`no slot named ${name}`);
    return found;
  };
  return {
    // A feature loaded later takes its place by its order, so what the slots give does not depend on what came first. One
    // that gives no order (a page's own script) comes after every feature, as when it was pushed on the end.
    contribute(name, fn, order = Infinity) {
      const found = of(name);
      fn.order = order;
      const at = found.findIndex((one) => one.order > order);
      found.splice(at < 0 ? found.length : at, 0, fn);
    },
    // Everything every contribution gave, in order; what is not there is left out.
    render: (name, context) => of(name).flatMap((fn) => fn(context)).filter(Boolean),
    // Every contribution's answer, in order.
    ask: (name, context) => of(name).map((fn) => fn(context)),
    // The first contribution that takes it; the later ones are not asked.
    claim(name, context) {
      for (const fn of of(name)) {
        const taken = fn(context);
        if (taken) return taken;
      }
      return false;
    },
  };
}

export const slots = createSlots();

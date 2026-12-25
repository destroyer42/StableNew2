// CTW-2: step 2, the character and its reference pictures: the details both screens keep, each picture with what the PC
// checked (a tick or a plain reason), and the ways to add one. The same as the PC's Character Training tab. Everything
// goes through "Check with the PC". A picture is named by its id and digest; the PC finds its own file.

import { idempotencyKey } from "../../core/api.js";
import { sendRequest } from "../../core/ask.js";
import { refusalText, section } from "../../core/catalog.js";
import { characterPicture } from "../../core/characterstarts.js";
import { closeSheet, el } from "../../core/dom.js";
import { checkButton, checkWithPc } from "../../core/flow.js";
import { withInfo } from "../../core/helpinfo.js";
import { mediaUrl } from "../../core/media.js";
import { uploadSpot } from "../../core/uploads.js";
import { picturePicker } from "./referencepicker.js";

export const REFERENCE = "character_reference";
const WORDS = [["", "Choose"], ["man", "Man"], ["woman", "Woman"]];

const body = () => section(REFERENCE)?.body || null;
// Whether this PC and gateway take the step from the phone; without it the page says what to do on the PC, as before.
export const takesReference = () => Boolean(body());
export const referenceOf = (id) => body()?.characters.find((one) => one.id === id) || null;

const muted = (text) => el("p", { class: "muted", text });

function ask({ title, params, close, back, saved, text }) {
  const leave = (message = "") => {
    closeSheet();
    back(message);
  };
  close();
  checkWithPc({
    title,
    params,
    send: (sent) => sendRequest({ control: REFERENCE, target: {}, params: sent, idempotency_key: idempotencyKey() }),
    back: leave,
    refused: (answer) => leave(refusalText(answer)),
    done: (_summary, receipt) => {
      saved(receipt?.result?.[REFERENCE] || {});
      return {
        title,
        text,
        buttons: [el("button", { type: "button", hook: "characters.again", text: "Back to the character", onclick: () => leave() })],
      };
    },
  });
}

// The words and the two confirmations. ``send(values)`` gets them all; the PC says what it cannot use.
function detailsForm(one, send) {
  const field = (name, label, help) => {
    const input = el("input", { type: "text", hook: `characters.reference.${name}`, autocomplete: "off", autocapitalize: "none" });
    input.value = one?.[name] || "";
    return [input, withInfo(el("label", {}, [el("span", { text: label }), input]), help)];
  };
  const tick = (name, label) => {
    const input = el("input", { type: "checkbox", hook: `characters.reference.${name}` });
    input.checked = Boolean(one?.[name]);
    return [input, withInfo(el("label", { class: "character-row" }, [input, el("span", { text: label })]), "characters.reference.confirmed")];
  };
  const [name, nameRow] = field("name", "Name", "characters.reference");
  const [trigger, triggerRow] = field("trigger", "Trigger word", "characters.reference.trigger");
  const [build, buildRow] = field("build_phrase", "Build phrase", "characters.reference.build_phrase");
  const [adult, adultRow] = tick("confirmed_adult", "I confirm this character is an adult");
  const [made, madeRow] = tick("confirmed_ai_generated", "I confirm this character is AI-generated, not a real person");
  const word = el("select", { hook: "characters.reference.class_word" }, WORDS.map(([value, text]) => el("option", { value, text })));
  word.value = one?.class_word || "";
  const values = () => ({
    name: name.value.trim(),
    trigger: trigger.value.trim(),
    class_word: word.value,
    build_phrase: build.value.trim(),
    confirmed_adult: adult.checked,
    confirmed_ai_generated: made.checked,
  });
  const check = checkButton(() => send(values()));
  const drawn = () => {
    const now = values();
    check.disabled = !now.name || (Boolean(one) && Object.keys(now).every((key) => now[key] === one[key]));
  };
  name.maxLength = 60;
  trigger.maxLength = 40;
  build.maxLength = 2000;
  const node = el("div", { class: "character-lists", hook: "characters.reference.form", oninput: drawn, onchange: drawn }, [
    nameRow,
    triggerRow,
    withInfo(el("label", {}, [el("span", { text: "Woman or man" }), word]), "characters.reference.class_word"),
    buildRow,
    adultRow,
    madeRow,
    el("div", { class: "sheet-actions", "data-top": "" }, [check]),
  ]);
  drawn();
  return node;
}

// The form of a new character. ``again(message)`` draws it once more; ``list`` goes back to the list.
export function newCharacterNodes({ close, again, list, saved, draft = null }) {
  const send = (values) =>
    ask({
      title: "New character",
      params: { act: "create", ...values },
      close,
      back: (message) => (message ? again(message, values) : list()),
      saved,
      text: "The character is made. Add its reference pictures next.",
    });
  // A draft is not a saved character: the button stays on for the same words.
  const form = detailsForm(null, send);
  if (draft) {
    for (const [name, value] of Object.entries(draft)) {
      const input = form.querySelector(`[data-hook="characters.reference.${name}"]`);
      if (typeof value === "boolean") input.checked = value;
      else input.value = value;
    }
    form.dispatchEvent(new Event("input"));
  }
  return [form];
}

function thumb(sha256, number) {
  const host = el("span", { class: "character-thumb" });
  // The gateway holds the picture only when it is among the reviewed ones; without it the words stand alone.
  characterPicture({ sha256 })
    .then((item) => item && host.replaceChildren(el("img", { src: mediaUrl(item, "thumb"), alt: `Picture ${number}`, loading: "lazy" })))
    .catch(() => null);
  return host;
}

function pictureRow(picture, index, remove) {
  return el("li", { hook: `characters.reference.picture.${index + 1}`, class: "character-reference" }, [
    thumb(picture.sha256, index + 1),
    el("div", {}, [
      el("strong", { text: `Picture ${index + 1}${index ? "" : " (start picture)"}` }),
      ...picture.checks.map((line) => el("span", { class: line.ok ? "ok" : "warn", text: `${line.ok ? "✓" : "!"} ${line.text}` })),
    ]),
    el("button", {
      type: "button",
      hook: `characters.reference.remove.${index + 1}`,
      "aria-label": `Remove picture ${index + 1}`,
      text: "Remove",
      onclick: () => remove(picture.sha256),
    }),
  ]);
}

// Step 2 of ``one``. Nothing from an older PC; said in words when this character did not fit in the PC's list.
export function referenceNodes(one, { close, again, saved }) {
  const known = referenceOf(one.id);
  if (!known) return takesReference() ? [muted("This character is too long to show here. Look at it on the PC.")] : [];
  const send = (act, more, text) =>
    ask({
      title: known.name,
      params: { act, character: one.id, revision: known.revision, ...more },
      close,
      back: again,
      saved: (result) => saved(result.revision),
      text,
    });
  const add = (items) =>
    send("add", { pictures: items.map(({ library_id, sha256 }) => ({ library_id, sha256 })) }, "The pictures are added.");
  const remove = (reference) => send("remove", { reference }, "The picture is taken off. Its file is not deleted.");
  const room = body().max_pictures - known.pictures.length;
  const spot = el("div", { hook: "characters.reference.picker" });
  const choose = el("button", {
    type: "button",
    class: "wide",
    hook: "characters.reference.choose",
    text: "Choose from kept pictures",
    onclick: () => spot.replaceChildren(picturePicker(room, add)),
  });
  const make = el("button", {
    type: "button",
    class: "wide",
    hook: "characters.reference.make",
    text: "Make one",
    onclick: () => {
      close();
      location.hash = "#/create/packs";
    },
  });
  return [
    el("h3", { text: `Reference pictures · ${known.pictures.length} of ${body().max_pictures}` }),
    known.pictures.length
      ? el("ul", { class: "character-references", hook: "characters.reference.pictures" }, known.pictures.map((picture, index) => pictureRow(picture, index, remove)))
      : muted("No reference picture yet."),
    known.pictures.length ? el("p", { class: "muted", hook: "characters.reference.not_checked", text: body().not_checked }) : null,
    ...(room > 0 ? [choose, spot, uploadSpot("start_picture", (item) => add([item]))] : [muted("All places are used. Remove one to add another.")]),
    make,
    muted("Make one: run a pack of about 8 pictures, keep the good ones, then choose them here."),
    el("details", { hook: "characters.reference.details", ...(one.walk?.steps[1].state === "done" ? {} : { open: "" }) }, [
      el("summary", { text: "The character" }),
      detailsForm(known, (values) => send("details", values, "Saved.")),
    ]),
  ];
}

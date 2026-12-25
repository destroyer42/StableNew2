// PHONE-AI-SAY: "Say what you want" on a picture's or clip's action sheets and in the item screen's More panel.

import { fillForm, ownWords, sayButton } from "./say.js";

export default {
  id: "say",
  order: 88,
  // The sheets are drawn from the kept copy, so it is fetched before one is opened.
  sections: ["assist"],
  serves: ["item.tools@rework", "item.tools@clip", "item.tools@continue", "item.tools@again", "item.tools@storyboard", "form.tools@item"],
  start({ slots: hooks }) {
    hooks.contribute("item.tools", sayButton);
    hooks.contribute("form.tools", fillForm);
    hooks.contribute("words.tools", ownWords);
  },
};

// PHONE-MOTION PM-2: the movements as this phone knows them: the PC's last "motions" section, and the addresses of
// their previews. The PC lists its harvested clips, and the ones it marks good for motion driving, newest first; the
// previews are small silent clips and posters it keeps on the gateway apart from review pictures.

import { section } from "../../core/catalog.js";

export const NAME = "motions";
export const ID = /^[A-Za-z0-9_.-]{1,120}$/;
const DIGEST = /^[0-9a-f]{64}$/;

export const listed = () => section(NAME)?.body?.motions || [];
export const published = () => section(NAME) !== null;
export const total = () => section(NAME)?.body?.total ?? 0;
export const find = (id) => listed().find((movement) => movement.id === id);

// The address of a preview or poster; nothing for a digest that is not one (it is never put into an address).
export const mediaUrl = (digest) => (DIGEST.test(digest || "") ? `/motion-media/${digest}` : "");

const trim = (value, places) => String(Number(value.toFixed(places)));

export const lengthText = (movement) => (movement.seconds ? `${trim(movement.seconds, 1)} s` : "");
export const rateText = (movement) => (movement.fps ? `${trim(movement.fps, 2)} fps` : "");
// A ready-made movement is a stick figure the PC draws for the job; it has no clip in the library until then.
export const readyMade = (movement) => movement.id.startsWith("ready_");
export const originText = (movement) => (readyMade(movement) ? "Ready-made" : movement.harvested ? "Harvested" : "Marked good for motion");

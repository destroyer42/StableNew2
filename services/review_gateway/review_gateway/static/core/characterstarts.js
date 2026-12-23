// REFPACK-MOTION-LIB: a character's start picture, as the PC names it (by digest) and the gateway holds it: the reviewed
// picture that is the same file. A clip then starts from it like from any other picture.

import { api } from "./api.js";
import { section } from "./catalog.js";

export const NAME = "character_starts";
export const characterStarts = () => section(NAME)?.body?.starts || [];

export const MISSING = "This start picture is not among the reviewed pictures. On the PC, make one of the character's StableNew pictures its start picture.";

// The picture, ``null`` when the gateway does not hold it; throws when it cannot be asked.
export async function characterPicture(start) {
  const found = await api(`/api/start-pictures?${new URLSearchParams({ kinds: "image", sha256: start.sha256 })}`);
  return found.items?.find((item) => item.sha256 === start.sha256) || null;
}

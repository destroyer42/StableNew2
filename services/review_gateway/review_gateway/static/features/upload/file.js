// PHONE-UPLOAD: the file as it is sent. A picture is redrawn on a canvas, so nothing but its pixels leaves the phone
// (no location, no name). A clip goes as it is. Read with createImageBitmap, which the page's content policy allows.

import { ApiError } from "../../core/api.js";

const refuse = (code) => {
  throw new ApiError(0, code);
};
const JPEG = "image/jpeg";
const PNG = "image/png";

const encode = (canvas, type, quality) => new Promise((done) => canvas.toBlob(done, type, quality));

async function redraw(file, entry) {
  const bitmap = await createImageBitmap(file, { imageOrientation: "from-image" }).catch(() => refuse("unreadable"));
  const scale = Math.min(1, entry.max_side / Math.max(bitmap.width, bitmap.height));
  const width = Math.round(bitmap.width * scale);
  const height = Math.round(bitmap.height * scale);
  if (Math.min(width, height) < entry.min_side) refuse("picture_size");
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const pen = canvas.getContext("2d");
  if (!pen) refuse("unreadable");
  pen.fillStyle = "white"; // behind a see-through picture; a JPEG would have black
  pen.fillRect(0, 0, width, height);
  pen.drawImage(bitmap, 0, 0, width, height);
  bitmap.close();
  const tries = [[JPEG, 0.95], [JPEG, 0.85]];
  if (file.type === PNG) tries.unshift([PNG]);
  for (const [type, quality] of tries) {
    const blob = await encode(canvas, type, quality);
    if (!blob) refuse("unreadable");
    if (blob.size <= entry.max_bytes) return blob;
  }
  return refuse("too_large");
}

// {blob, media_type, size, sha256} of what is sent, or an ApiError whose code says why this file cannot be.
export async function prepare(file, entry) {
  let blob = file;
  if (entry.purpose === "start_picture") blob = await redraw(file, entry);
  if (!entry.media_types.includes(blob.type)) refuse("not_allowed");
  if (blob.size > entry.max_bytes) refuse("too_large");
  if (!blob.size) refuse("unreadable");
  const bytes = await blob.arrayBuffer().catch(() => refuse("unreadable"));
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
  const sha256 = Array.from(digest, (byte) => byte.toString(16).padStart(2, "0")).join("");
  // The bytes that were hashed are the bytes that are sent, also when the file changes on the phone meanwhile.
  return { blob: new Blob([bytes], { type: blob.type }), media_type: blob.type, size: blob.size, sha256 };
}

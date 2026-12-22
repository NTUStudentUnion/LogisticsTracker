// Equipment photos: the limits the server enforces, the checks that spare people a wasted upload, and the
// small pure helpers the gallery uses. The server is the authority (it decodes every upload by its
// content and refuses anything unsafe); these checks only give a quicker, friendlier answer.

import { plural } from "./format";

/** Mirrors MAX_IMAGES_PER_ITEM in backend/apps/inventory/images.py. */
export const MAX_IMAGES_PER_ITEM = 8;
/** Mirrors MAX_UPLOAD_BYTES (10 MB) and CAPTION_MAX_LENGTH in backend/apps/inventory/images.py. */
export const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;
export const CAPTION_MAX_LENGTH = 120;

/** What the server accepts (it never accepts SVG, GIF or HEIC). */
export const ACCEPTED_IMAGE_TYPES = ["image/jpeg", "image/png", "image/webp"] as const;
const EXTENSION_TYPES: Record<string, string> = {
  jpg: "image/jpeg",
  jpeg: "image/jpeg",
  png: "image/png",
  webp: "image/webp",
};
/** For `<input accept>`: the types and their extensions, so every file picker filters the same way. */
export const ACCEPT_ATTRIBUTE = [
  ...ACCEPTED_IMAGE_TYPES,
  ...Object.keys(EXTENSION_TYPES).map((extension) => `.${extension}`),
].join(",");

/** The parts of a `File` the checks need, so they can be tested without a browser. */
export interface FileInfo {
  name: string;
  type: string;
  size: number;
}

/** "850 KB", "2.4 MB", "10 MB". Uses 1024 as the base, the same as the 10 MB limit. */
export function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} ${bytes === 1 ? "byte" : "bytes"}`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  const megabytes = Math.round((bytes / (1024 * 1024)) * 10) / 10;
  return `${megabytes} MB`;
}

const LIMIT_TEXT = formatFileSize(MAX_UPLOAD_BYTES);

/** The photo's type: what the browser reported, or (when it reported nothing) what the extension says. */
function typeOf(file: FileInfo): string {
  if (file.type) return file.type.toLowerCase();
  const extension = file.name.split(".").pop()?.toLowerCase() ?? "";
  // HEIC is recognised only to explain itself; it is not accepted.
  return EXTENSION_TYPES[extension] ?? (extension === "heic" || extension === "heif" ? "image/heic" : "");
}

/**
 * Why this file cannot be uploaded, in plain words (without its name, which the caller shows next to
 * it), or null when it looks fine.
 */
export function photoProblem(file: FileInfo): string | null {
  const type = typeOf(file);
  if (type === "image/heic" || type === "image/heif") {
    return "iPhone HEIC photos cannot be added. Share or export the photo as a JPEG instead.";
  }
  if (!(ACCEPTED_IMAGE_TYPES as readonly string[]).includes(type)) {
    return "Only JPEG, PNG or WebP photos can be added.";
  }
  if (file.size === 0) return "The file is empty.";
  if (file.size > MAX_UPLOAD_BYTES) {
    return `The file is ${formatFileSize(file.size)}. Photos can be up to ${LIMIT_TEXT} each.`;
  }
  return null;
}

/**
 * Why a photo was skipped for want of room, shown beside that file. `free` is how many places the item
 * had for this batch (its limit less the photos it has or is about to have), `chosen` how many files
 * were chosen. It says what happened and what to do about it.
 */
export function noRoomReason(free: number, chosen: number, max = MAX_IMAGES_PER_ITEM): string {
  const remedy = "Delete a photo to make room, then add this one again.";
  if (free === 0) {
    return `Skipped: this item has no free places left (an item can have at most ${max} photos). ${remedy}`;
  }
  return (
    `Skipped: you chose ${plural(chosen, "file")} but this item had only ${plural(free, "free place")}. ` +
    `Photos are added in the order chosen, so this one did not fit. ${remedy}`
  );
}

/** Why a file was turned away: it is not a usable photo (`unsuitable`) or the item has no room for it. */
export type RejectionCause = "unsuitable" | "no_room";

export interface UploadPlan<T extends FileInfo> {
  /** In the order they were chosen. */
  accepted: T[];
  rejected: { file: T; reason: string; cause: RejectionCause }[];
  /** How many files were chosen. */
  chosen: number;
  /** How many places the item had free for this batch, before any of it was accepted. */
  free: number;
}

/**
 * Sort a batch of chosen files into those worth uploading and those that are not (with the reason).
 * `used` is how many photos the item has or is about to have (including uploads still waiting), so
 * only `max - used` files are accepted, the earliest ones first.
 */
export function planUploads<T extends FileInfo>(
  files: T[],
  used: number,
  max = MAX_IMAGES_PER_ITEM,
): UploadPlan<T> {
  const free = Math.max(0, max - used);
  const plan: UploadPlan<T> = { accepted: [], rejected: [], chosen: files.length, free };
  for (const file of files) {
    const problem = photoProblem(file);
    if (problem) plan.rejected.push({ file, reason: problem, cause: "unsuitable" });
    else if (plan.accepted.length >= free) {
      plan.rejected.push({ file, reason: noRoomReason(free, files.length, max), cause: "no_room" });
    } else plan.accepted.push(file);
  }
  return plan;
}

/**
 * The ids with `id` moved one place earlier (`by` = -1) or later (`by` = 1). A new array is always
 * returned; it is unchanged when the photo is already at that end or is not in the list.
 */
export function moveId(ids: number[], id: number, by: -1 | 1): number[] {
  const from = ids.indexOf(id);
  const to = from + by;
  const next = [...ids];
  if (from === -1 || to < 0 || to >= ids.length) return next;
  [next[from], next[to]] = [next[to]!, next[from]!];
  return next;
}

/** Whether `moveId` would change anything. */
export function canMove(ids: number[], id: number, by: -1 | 1): boolean {
  const from = ids.indexOf(id);
  return from !== -1 && from + by >= 0 && from + by < ids.length;
}

/** The parts of a keyboard event `lightboxStep` reads, so it can be tested without a browser. */
export interface KeyInfo {
  key: string;
  altKey: boolean;
  ctrlKey: boolean;
  metaKey: boolean;
  shiftKey: boolean;
}

/**
 * Which way a key press moves the lightbox: -1 (earlier), 1 (later) or 0 (not ours). Only a plain arrow
 * key counts. With Alt, Ctrl, Meta or Shift held it belongs to the browser or the system (Alt+Left and
 * Alt+Right are Back and Forward, Ctrl+Left moves by word, Shift+Arrow selects), so it is left alone and
 * the caller must not `preventDefault` it.
 */
export function lightboxStep(event: KeyInfo): -1 | 0 | 1 {
  if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return 0;
  if (event.key === "ArrowLeft") return -1;
  if (event.key === "ArrowRight") return 1;
  return 0;
}

/** Alt text for a photo of an item. The caption is shown beside the photo, so it is not repeated here. */
export function photoAlt(itemName: string, index: number, total: number): string {
  return `${itemName}, photo ${index + 1} of ${total}`;
}

/**
 * What a screen reader hears when a batch of files has been checked: how many will go, how many were
 * skipped because the item is full (and what to do), and how many are not usable photos. It says the same
 * things as the reasons shown beside each file, in the same words where it can.
 */
export function batchAnnouncement(
  plan: Pick<UploadPlan<FileInfo>, "accepted" | "rejected" | "chosen" | "free">,
): string {
  const { chosen, free } = plan;
  const added = plan.accepted.length;
  const noRoom = plan.rejected.filter((entry) => entry.cause === "no_room").length;
  const unsuitable = plan.rejected.length - noRoom;
  if (plan.rejected.length === 0) return `Adding ${plural(added, "photo")}.`;

  const parts: string[] = [];
  if (noRoom > 0) {
    parts.push(
      free === 0
        ? "This item has no free places left."
        : `You chose ${plural(chosen, "file")} but this item has only ${plural(free, "free place")}.`,
    );
  }
  if (added > 0) {
    parts.push(`Adding ${plural(added, "photo")}${noRoom > 0 ? ", in the order chosen" : ""}.`);
    if (noRoom > 0) parts.push(`${plural(noRoom, "more photo")} did not fit.`);
  } else if (noRoom > 0) {
    parts.push("Nothing was added.");
  }
  if (noRoom > 0) parts.push(`Delete a photo to make room for ${noRoom === 1 ? "it" : "them"}.`);
  if (unsuitable > 0) {
    if (added === 0 && noRoom === 0) {
      parts.push(
        chosen === 1 ? "The file could not be added." : `None of the ${chosen} files could be added.`,
      );
    } else {
      parts.push(`${plural(unsuitable, "file")} cannot be added.`);
    }
    parts.push("The Uploads list says why.");
  }
  return parts.join(" ");
}

/** What a screen reader hears when photos are chosen for a new item, or one is taken out. */
export function chosenAnnouncement(total: number, skipped: number): string {
  const chosen = total === 0 ? "No photos chosen." : `${plural(total, "photo")} chosen.`;
  return skipped === 0 ? chosen : `${chosen} ${plural(skipped, "file")} not added: the list says why.`;
}

/**
 * How much of an upload has gone, as a whole percent from 0 to 100. It rounds down, so it is 100 only
 * once every byte has been sent. A size that is not known (zero, not a number) counts as 0.
 */
export function uploadPercent(loaded: number, total: number): number {
  if (!Number.isFinite(loaded) || !Number.isFinite(total) || total <= 0) return 0;
  return Math.min(100, Math.max(0, Math.floor((loaded / total) * 100)));
}

/**
 * The percent a progress bar hands to assistive technology: in steps of `step` (ten by default), so a
 * screen reader that reads out every change in a progress bar says something about once in ten, not at
 * every per cent. The bar's width, and the words beside it, use the exact figure.
 */
export function coarsePercent(percent: number, step = 10): number {
  return Math.min(100, Math.floor(Math.max(0, percent) / step) * step);
}

/**
 * The words for a file on its way, beside its bar. `percent` is how much has gone (`undefined` before the
 * browser has said). At 100 every byte has been sent but the server is still reading the photo and
 * making its two sizes, which can take a moment, so it says so instead of leaving a full bar unexplained.
 */
export function uploadProgressText(percent: number | undefined): string {
  if (percent === undefined) return "Uploading";
  return percent >= 100 ? "Processing the photo" : `Uploading ${percent}%`;
}

/** What a screen reader hears when a file starts uploading, finishes, or is refused by the server. */
export const uploadingAnnouncement = (name: string) => `Uploading ${name}.`;
export const uploadedAnnouncement = (name: string) => `${name} added.`;
export const uploadFailedAnnouncement = (name: string, reason: string) =>
  `${name} could not be added. ${reason}`;

/**
 * Says things aloud through a live region without losing any. A live region speaks the text it ends
 * up holding, so when two messages are set in the same synchronous run (the summary of a batch and
 * then the first "Uploading ...", or "a.jpg added." and then "Uploading b.jpg.") React renders only the
 * last and the first is never heard. This collects the messages of one run, in order, and delivers
 * them as ONE message, joined with a space, once the run has ended.
 *
 * `schedule` says when the run has ended: the end of the current microtask by default.
 */
export function createAnnouncer(
  deliver: (message: string) => void,
  schedule: (flush: () => void) => void = queueMicrotask,
): (message: string) => void {
  let pending: string[] = [];
  return (message) => {
    if (pending.length === 0) {
      schedule(() => {
        const text = pending.join(" ");
        pending = [];
        deliver(text);
      });
    }
    pending.push(message);
  };
}

/** What a screen reader hears after a photo is moved. `place` counts from one. */
export function moveAnnouncement(by: -1 | 1, place: number, total: number): string {
  return `Photo moved ${by < 0 ? "earlier" : "later"}. It is now photo ${place} of ${total}${place === 1 ? ", the cover" : ""}.`;
}

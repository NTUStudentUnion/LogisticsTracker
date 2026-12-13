// Equipment photos: the limits the server enforces, the checks that spare people a wasted upload, and the
// small pure helpers the gallery uses. The server is the authority (it decodes every upload by its
// content and refuses anything unsafe); these checks only give a quicker, friendlier answer.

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

/** Why a photo is turned away when the item already has (or is about to have) as many as it can hold. */
export function noRoomReason(max = MAX_IMAGES_PER_ITEM): string {
  return `There is no room for it. An item can have at most ${max} photos.`;
}

export interface UploadPlan<T extends FileInfo> {
  /** In the order they were chosen. */
  accepted: T[];
  rejected: { file: T; reason: string }[];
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
  const plan: UploadPlan<T> = { accepted: [], rejected: [] };
  for (const file of files) {
    const problem = photoProblem(file);
    if (problem) plan.rejected.push({ file, reason: problem });
    else if (used + plan.accepted.length >= max) plan.rejected.push({ file, reason: noRoomReason(max) });
    else plan.accepted.push(file);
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

/** What a screen reader hears when a batch of files has been checked: how many will go and how many will not. */
export function batchAnnouncement(chosen: number, accepted: number): string {
  const rejected = chosen - accepted;
  if (rejected === 0) return `Adding ${accepted === 1 ? "1 photo" : `${accepted} photos`}.`;
  if (accepted === 0)
    return chosen === 1 ? "The file could not be added." : `None of the ${chosen} files could be added.`;
  return `${accepted} of ${chosen} photos will be added. ${rejected} could not be.`;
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

import { ImageOff, ImagePlus, X } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import { cn } from "@/components/ui";
import {
  ACCEPT_ATTRIBUTE,
  MAX_IMAGES_PER_ITEM,
  MAX_UPLOAD_BYTES,
  chosenAnnouncement,
  formatFileSize,
  planUploads,
} from "@/lib/images";
import { useFileDrop } from "./useFileDrop";

/** A photo picked for an item that does not exist yet. */
export interface ChosenPhoto {
  id: number;
  file: File;
}

/** How wide a preview is decoded, in pixels: enough for a tile on a sharp screen. */
const PREVIEW_PX = 320;

/**
 * A square preview of a file that has not been uploaded. It is drawn on a canvas rather than shown through a
 * `blob:` address, because the site's Content-Security-Policy only lets images come from itself.
 */
function Preview({ file }: { file: File }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    createImageBitmap(file, { resizeWidth: PREVIEW_PX, resizeQuality: "medium" })
      .then((bitmap) => {
        const element = canvas.current;
        if (!cancelled && element) {
          const side = Math.min(bitmap.width, bitmap.height);
          element.width = side;
          element.height = side;
          element
            .getContext("2d")
            ?.drawImage(
              bitmap,
              (bitmap.width - side) / 2,
              (bitmap.height - side) / 2,
              side,
              side,
              0,
              0,
              side,
              side,
            );
        }
        bitmap.close();
      })
      .catch(() => {
        if (!cancelled) setFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, [file]);

  // A file the browser cannot read is still listed; the server says what is wrong with it when it is sent.
  return failed ? (
    <span className="grid size-full place-items-center text-ink-muted">
      <ImageOff className="size-6" aria-hidden />
    </span>
  ) : (
    <canvas ref={canvas} aria-hidden className="size-full" />
  );
}

/**
 * The photos for a new item: chosen or dragged in here, shown as tiles (the first is the cover), and sent once
 * the item has been saved. The same checks as the item page's uploader apply.
 */
export function NewItemPhotos({
  photos,
  onChange,
}: {
  photos: ChosenPhoto[];
  onChange: (photos: ChosenPhoto[]) => void;
}) {
  const labelId = useId();
  const hintId = useId();
  const input = useRef<HTMLInputElement>(null);
  const root = useRef<HTMLDivElement>(null);
  const nextId = useRef(1);
  /** Where focus goes after a tile is removed: the tile now in its place. */
  const focusTile = useRef<number | null>(null);
  const [skipped, setSkipped] = useState<{ name: string; reason: string }[]>([]);
  const [announcement, setAnnouncement] = useState("");

  const add = (files: File[]) => {
    if (files.length === 0) return;
    const plan = planUploads(files, photos.length);
    const next = [...photos, ...plan.accepted.map((file) => ({ id: nextId.current++, file }))];
    onChange(next);
    setSkipped(
      plan.rejected.map(({ file, reason, cause }) => ({
        name: file.name,
        reason: cause === "no_room" ? `An item can have at most ${MAX_IMAGES_PER_ITEM} photos.` : reason,
      })),
    );
    setAnnouncement(chosenAnnouncement(next.length, plan.rejected.length));
  };
  const { dragging, handlers } = useFileDrop(add);

  const remove = (index: number) => {
    const next = photos.filter((_, at) => at !== index);
    focusTile.current = Math.min(index, next.length - 1);
    onChange(next);
    setSkipped([]);
    setAnnouncement(chosenAnnouncement(next.length, 0));
  };

  useEffect(() => {
    const index = focusTile.current;
    if (index === null) return;
    focusTile.current = null;
    const buttons = root.current?.querySelectorAll<HTMLButtonElement>("[data-remove-photo]");
    const target = buttons?.[index] ?? root.current?.querySelector<HTMLButtonElement>("[data-add-photos]");
    target?.focus();
  });

  const choose = () => input.current?.click();
  const addClass = cn(
    "rounded-lg border-2 border-dashed font-medium transition-colors hover:border-brand hover:text-brand",
    dragging ? "border-brand bg-tone-blue" : "border-line-strong bg-surface-sunken",
  );

  return (
    <div ref={root} role="group" aria-labelledby={labelId} aria-describedby={hintId} {...handlers}>
      <span id={labelId} className="mb-1 block text-sm font-medium">
        Photos
      </span>
      {photos.length === 0 ? (
        <button
          type="button"
          data-add-photos
          onClick={choose}
          className={cn(addClass, "flex w-full items-center justify-center gap-2 px-4 py-5")}
        >
          <ImagePlus className="size-5 shrink-0" aria-hidden />
          {dragging ? "Drop the photos to add them" : "Choose or drag photos"}
        </button>
      ) : (
        <ul aria-label="Chosen photos" className="grid grid-cols-3 gap-2 sm:grid-cols-5">
          {photos.map((photo, index) => (
            <li
              key={photo.id}
              className="relative aspect-square animate-rise-in overflow-hidden rounded-lg border border-line bg-surface-sunken"
            >
              <Preview file={photo.file} />
              <span className="sr-only">{photo.file.name}</span>
              {index === 0 && (
                <span className="absolute bottom-1 left-1 rounded-full bg-surface px-2 py-0.5 text-xs font-medium shadow-card">
                  Cover
                </span>
              )}
              <button
                type="button"
                data-remove-photo
                aria-label={`Remove ${photo.file.name}`}
                onClick={() => remove(index)}
                className="absolute top-1 right-1 grid size-7 place-items-center rounded-full border border-line bg-surface text-ink shadow-card hover:text-danger pointer-coarse:size-9"
              >
                <X className="size-4" aria-hidden />
              </button>
            </li>
          ))}
          {photos.length < MAX_IMAGES_PER_ITEM && (
            <li className="aspect-square">
              <button
                type="button"
                data-add-photos
                onClick={choose}
                className={cn(addClass, "grid size-full place-content-center justify-items-center gap-1")}
              >
                <ImagePlus className="size-5" aria-hidden />
                <span className="text-sm">Add</span>
                <span className="sr-only">more photos</span>
              </button>
            </li>
          )}
        </ul>
      )}
      <p id={hintId} className="mt-1 text-xs text-ink-muted">
        Optional. Up to {MAX_IMAGES_PER_ITEM} JPEG, PNG or WebP photos, {formatFileSize(MAX_UPLOAD_BYTES)}{" "}
        each. The first is the cover.
      </p>
      {skipped.length > 0 && (
        <ul aria-label="Files not added" className="mt-1 space-y-1 text-xs text-danger">
          {skipped.map((file, index) => (
            <li key={index} className="break-words">
              {file.name}: {file.reason}
            </li>
          ))}
        </ul>
      )}
      <p role="status" className="sr-only">
        {announcement}
      </p>
      {/* The buttons above are the keyboard and screen-reader way in; this input only opens the picker. */}
      <input
        ref={input}
        type="file"
        multiple
        accept={ACCEPT_ATTRIBUTE}
        className="hidden"
        onChange={(event) => {
          add(Array.from(event.target.files ?? []));
          event.target.value = ""; // so choosing the same file again still counts
        }}
      />
    </div>
  );
}

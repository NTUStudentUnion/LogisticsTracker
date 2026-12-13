import { CircleCheck, Clock, ImagePlus, LoaderCircle, TriangleAlert, X } from "lucide-react";
import { useRef, useState, type DragEvent } from "react";
import type { ItemDetail } from "@/api/types";
import { Button, cn } from "@/components/ui";
import {
  ACCEPT_ATTRIBUTE,
  MAX_IMAGES_PER_ITEM,
  MAX_UPLOAD_BYTES,
  coarsePercent,
  formatFileSize,
  uploadProgressText,
} from "@/lib/images";
import { plural } from "@/lib/format";
import { usePhotoUploads, type UploadEntry } from "./usePhotoUploads";

function EntryRow({ entry, onDismiss }: { entry: UploadEntry; onDismiss: () => void }) {
  const icon = {
    waiting: <Clock className="size-4 text-ink-muted" aria-hidden />,
    uploading: <LoaderCircle className="size-4 animate-spin text-brand" aria-hidden />,
    done: <CircleCheck className="size-4 text-tone-teal-ink" aria-hidden />,
    error: <TriangleAlert className="size-4 text-danger" aria-hidden />,
  }[entry.status];
  const sent = entry.progress; // how much has gone, or undefined until the browser says
  const status = {
    waiting: "Waiting",
    uploading: uploadProgressText(sent),
    done: "Added",
    error: entry.message ?? "It could not be added.",
  }[entry.status];

  return (
    <li
      className={cn(
        "flex items-start gap-3 rounded-lg border px-3 py-2",
        entry.status === "error" ? "border-danger-line bg-danger-tint" : "border-line bg-surface",
      )}
    >
      <span className="mt-0.5 shrink-0">{icon}</span>
      <div className="min-w-0 flex-1">
        <p className="truncate font-medium" title={entry.name}>
          {entry.name}{" "}
          <span className="text-[13px] font-normal text-ink-muted">({formatFileSize(entry.size)})</span>
        </p>
        <p className={cn("text-[13px]", entry.status === "error" ? "text-danger" : "text-ink-muted")}>
          {status}
        </p>
        {entry.status === "uploading" && (
          // A determinate bar once the browser reports progress. A screen reader is told in steps of ten
          // per cent (`coarsePercent`), not at every one, and the bar is a pulse while the server is
          // reading the photo (every byte sent) or before the first report.
          <div
            role="progressbar"
            aria-label={`Uploading ${entry.name}`}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={sent === undefined ? undefined : coarsePercent(sent)}
            aria-valuetext={sent === undefined ? "Uploading" : uploadProgressText(coarsePercent(sent))}
            className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-surface-hover"
          >
            <div
              style={{ width: `${sent ?? 100}%` }}
              className={cn(
                "h-full rounded-full bg-brand-solid transition-[width] duration-200 ease-out",
                (sent === undefined || sent >= 100) && "animate-pulse",
              )}
            />
          </div>
        )}
      </div>
      {entry.status === "error" && (
        <button
          type="button"
          aria-label={`Dismiss the message about ${entry.name}`}
          onClick={onDismiss}
          className="shrink-0 rounded-lg p-1 text-ink-muted hover:bg-surface-hover hover:text-brand"
        >
          <X className="size-4" aria-hidden />
        </button>
      )}
    </li>
  );
}

/**
 * Where a manager adds photos: a button that opens the file picker (several files at once), and a drop
 * zone for dragging them in. Files are checked in the browser first, sent one at a time, and each one
 * shows its own progress and, if it fails, its own reason. Progress is announced to screen readers.
 */
export function PhotoUploader({ item }: { item: ItemDetail }) {
  const uploads = usePhotoUploads(item.id, item.images.length);
  const inputRef = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const full = uploads.remaining === 0;

  const carriesFiles = (event: DragEvent) => Array.from(event.dataTransfer.types).includes("Files");
  const onDragOver = (event: DragEvent) => {
    if (!carriesFiles(event)) return;
    event.preventDefault(); // allows the drop
    event.dataTransfer.dropEffect = "copy";
    setDragging(true);
  };
  const onDragLeave = (event: DragEvent) => {
    // Moving between the zone's own children also fires dragleave; only leaving the zone counts.
    if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setDragging(false);
  };
  const onDrop = (event: DragEvent) => {
    if (!carriesFiles(event)) return;
    event.preventDefault();
    setDragging(false);
    uploads.add(Array.from(event.dataTransfer.files));
  };

  return (
    <div className="space-y-3">
      <div
        onDragEnter={onDragOver}
        onDragOver={onDragOver}
        onDragLeave={onDragLeave}
        onDrop={onDrop}
        className={cn(
          "rounded-lg border-2 border-dashed px-4 py-6 text-center transition-colors",
          dragging ? "border-brand bg-tone-blue" : "border-line-strong bg-surface-sunken",
        )}
      >
        <ImagePlus className="mx-auto size-7 text-ink-muted" aria-hidden />
        <p className="mt-2 font-medium">
          {full
            ? `This item has ${MAX_IMAGES_PER_ITEM} photos, the most it can have`
            : dragging
              ? "Drop the photos to add them"
              : item.images.length === 0
                ? "No photos yet. Drag photos here to add them"
                : "Drag photos here to add them"}
        </p>
        <p className="mt-1 text-[13px] text-ink-muted">
          {full
            ? "Delete a photo to make room for another."
            : `You can add ${plural(uploads.remaining, "more photo")}. JPEG, PNG or WebP, up to ${formatFileSize(MAX_UPLOAD_BYTES)} each.`}
        </p>
        <Button
          className="mt-3"
          variant="secondary"
          disabled={full}
          onClick={() => inputRef.current?.click()}
        >
          Choose photos
        </Button>
        {/* The button above is the keyboard and screen-reader way in; this input only opens the picker. */}
        <input
          ref={inputRef}
          type="file"
          multiple
          accept={ACCEPT_ATTRIBUTE}
          className="hidden"
          onChange={(event) => {
            uploads.add(Array.from(event.target.files ?? []));
            event.target.value = ""; // so choosing the same file again still counts
          }}
        />
      </div>

      <p role="status" className="sr-only">
        {uploads.announcement}
      </p>

      {uploads.entries.length > 0 && (
        <div>
          <ul aria-label="Uploads" className="space-y-2">
            {uploads.entries.map((entry) => (
              <EntryRow key={entry.id} entry={entry} onDismiss={() => uploads.dismiss(entry.id)} />
            ))}
          </ul>
          {uploads.hasFinished && (
            <Button variant="ghost" size="sm" className="mt-2" onClick={uploads.clearFinished}>
              Clear finished
            </Button>
          )}
        </div>
      )}
    </div>
  );
}

import * as Dialog from "@radix-ui/react-dialog";
import { ChevronLeft, ChevronRight, X } from "lucide-react";
import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import type { ItemImage } from "@/api/types";
import { cn, overlayClass, useRestoreFocus } from "@/components/ui";
import { lightboxStep, photoAlt } from "@/lib/images";

const arrowButton =
  "absolute top-1/2 z-10 -translate-y-1/2 rounded-full border border-line-strong bg-surface-raised p-2.5 " +
  "text-ink shadow-card hover:bg-surface-hover";

/** How far a finger must travel sideways to count as a swipe, in pixels. */
const SWIPE_DISTANCE = 50;

/**
 * One photo at a time, as large as the window allows. Plain arrow keys (not with Alt, Ctrl, Meta or Shift,
 * which the browser keeps), the on-screen buttons and a sideways
 * swipe move between photos (wrapping round at the ends), Escape closes, and focus stays inside until it
 * closes (Radix Dialog). The caption is always visible, and changing photo is announced to screen
 * readers. Mount it only while open. `currentId` names the photo shown; if it is deleted meanwhile the
 * lightbox simply closes.
 */
export function PhotoLightbox({
  itemName,
  images,
  currentId,
  onChange,
  onClose,
}: {
  itemName: string;
  images: ItemImage[];
  currentId: number;
  onChange: (id: number) => void;
  onClose: () => void;
}) {
  const index = images.findIndex((image) => image.id === currentId);
  const image = images[index];
  const total = images.length;
  const touchStart = useRef<{ x: number; y: number } | null>(null);
  const restoreFocus = useRestoreFocus();
  // Which full-size photo has finished loading. Until then the thumbnail, already in the cache from the
  // gallery, is shown stretched underneath, so opening a photo is never blank.
  const [loadedId, setLoadedId] = useState<number | null>(null);
  const [failedId, setFailedId] = useState<number | null>(null);

  // Fetch the neighbours ahead of time (they are cached by the browser) so the arrows feel instant.
  const previous = images[(index - 1 + total) % total];
  const next = images[(index + 1) % total];
  useEffect(() => {
    for (const neighbour of [previous, next]) {
      if (neighbour) new Image().src = neighbour.urls.full;
    }
  }, [previous, next]);

  if (!image) return null;

  const go = (by: -1 | 1) => {
    if (total < 2) return;
    onChange(images[(index + by + total) % total]!.id);
  };

  const onKeyDown = (event: KeyboardEvent) => {
    // Only a plain arrow key is ours: Alt+Left and Alt+Right (Back and Forward) and the like pass through.
    const by = lightboxStep(event);
    if (by === 0) return;
    event.preventDefault();
    go(by);
  };
  const onPointerDown = (event: PointerEvent) => {
    touchStart.current = { x: event.clientX, y: event.clientY };
  };
  const onPointerUp = (event: PointerEvent) => {
    const start = touchStart.current;
    touchStart.current = null;
    if (!start) return;
    const dx = event.clientX - start.x;
    if (Math.abs(dx) >= SWIPE_DISTANCE && Math.abs(dx) > Math.abs(event.clientY - start.y))
      go(dx < 0 ? 1 : -1);
  };

  const alt = photoAlt(itemName, index, total);
  const loaded = loadedId === image.id;

  return (
    <Dialog.Root open onOpenChange={(open) => !open && onClose()}>
      <Dialog.Portal>
        <Dialog.Overlay className={overlayClass} />
        <Dialog.Content
          {...restoreFocus}
          onKeyDown={onKeyDown}
          className={cn(
            "fixed top-1/2 left-1/2 z-50 flex -translate-x-1/2 -translate-y-1/2 flex-col overflow-hidden",
            "h-[calc(100dvh-1.5rem)] max-h-[56rem] w-[calc(100vw-1.5rem)] max-w-6xl",
            "rounded-card border border-line bg-surface-raised text-ink shadow-xl",
            "data-[state=closed]:animate-dialog-out data-[state=open]:animate-dialog-in",
          )}
        >
          <div className="flex items-start justify-between gap-4 border-b border-line px-4 py-3">
            <Dialog.Title className="section-title min-w-0 break-words">{itemName}</Dialog.Title>
            <Dialog.Close
              aria-label="Close"
              className="shrink-0 rounded-lg p-1 text-ink-muted hover:bg-surface-hover hover:text-brand"
            >
              <X className="size-5" aria-hidden />
            </Dialog.Close>
          </div>

          <div
            className="relative min-h-0 flex-1 touch-pan-y bg-surface-sunken"
            onPointerDown={onPointerDown}
            onPointerUp={onPointerUp}
            onPointerCancel={() => (touchStart.current = null)}
          >
            {/* The thumbnail underneath is only a stand-in while the full-size photo loads. */}
            <img
              src={image.urls.thumb}
              alt=""
              aria-hidden
              draggable={false}
              className="absolute inset-0 size-full object-contain"
            />
            <img
              key={image.id}
              src={image.urls.full}
              alt={alt}
              width={image.width}
              height={image.height}
              draggable={false}
              onLoad={() => setLoadedId(image.id)}
              onError={() => setFailedId(image.id)}
              className={cn(
                "absolute inset-0 size-full object-contain transition-opacity duration-200",
                loaded ? "opacity-100" : "opacity-0",
              )}
            />
            {failedId === image.id && (
              <p
                role="alert"
                className="absolute inset-x-4 bottom-4 rounded-lg bg-danger-tint px-3 py-2 text-danger"
              >
                This photo could not be loaded. Close it and try again.
              </p>
            )}
            {total > 1 && (
              <>
                <button
                  type="button"
                  aria-label="Previous photo"
                  onClick={() => go(-1)}
                  className={cn(arrowButton, "left-3")}
                >
                  <ChevronLeft className="size-6" aria-hidden />
                </button>
                <button
                  type="button"
                  aria-label="Next photo"
                  onClick={() => go(1)}
                  className={cn(arrowButton, "right-3")}
                >
                  <ChevronRight className="size-6" aria-hidden />
                </button>
              </>
            )}
          </div>

          {/* Also the live region: moving to another photo is read out, with its caption. */}
          <Dialog.Description
            aria-live="polite"
            aria-atomic
            className="min-h-16 border-t border-line px-4 py-3"
          >
            <span className="block text-sm font-medium text-ink-muted">
              Photo {index + 1} of {total}
              {index === 0 && total > 1 ? " (cover)" : ""}
            </span>{" "}
            <span className={cn("block", !image.caption && "text-ink-muted italic")}>
              {image.caption || "No caption"}
            </span>
          </Dialog.Description>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

import { useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, ArrowRight, Pencil, Trash2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api, call } from "@/api/client";
import { useApiMutation } from "@/api/hooks";
import type { ItemDetail, ItemImage } from "@/api/types";
import { Badge, Button, Card, ConfirmDialog, EmptyState, cn } from "@/components/ui";
import { MAX_IMAGES_PER_ITEM, canMove, moveAnnouncement, moveId, photoAlt } from "@/lib/images";
import { CaptionDialog } from "./CaptionDialog";
import { PhotoLightbox } from "./PhotoLightbox";
import { PhotoUploader } from "./PhotoUploader";

/** Appended to a manager button's visible words so a list of buttons says which photo each is for. */
const Which = ({ n }: { n: number }) => <span className="sr-only">(photo {n})</span>;

/**
 * The item's photos in order, the first being the cover that lists show. Clicking one opens it large in
 * a lightbox. Every photo has a fixed-shape box, so the page does not jump as they load. Managers
 * (`manage`) also get the upload area and, under each photo, buttons to move it earlier or later, edit its
 * caption and delete it. Reordering is by explicit buttons, never drag only.
 */
export function ItemGallery({ item, manage }: { item: ItemDetail; manage: boolean }) {
  const queryClient = useQueryClient();
  const images = item.images;
  const ids = images.map((image) => image.id);
  const [viewing, setViewing] = useState<number | null>(null);
  const [captioning, setCaptioning] = useState<ItemImage | null>(null);
  const [deleting, setDeleting] = useState<ItemImage | null>(null);
  const [announcement, setAnnouncement] = useState("");

  // After a move or a delete the photo's button may be re-created or gone, so focus is put back by hand,
  // once the new order is on screen. The buttons are found by data attributes rather than held as refs.
  const card = useRef<HTMLDivElement>(null);
  const find = (what: string) => card.current?.querySelector<HTMLButtonElement>(`[data-photo-${what}]`);
  const heading = useRef<HTMLHeadingElement>(null);
  const focusAfter = useRef<{ move: { id: number; by: -1 | 1 } } | { tile: number | null } | null>(null);

  const invalidate = [["item", item.id], ["items"]];
  const reorder = useApiMutation(
    (order: number[]) =>
      call(
        api.POST("/api/v1/items/{item_id}/images/reorder/", {
          params: { path: { item_id: item.id } },
          body: { ids: order },
        }),
      ),
    {
      invalidate,
      // Someone else changed the photos: show the current set instead of leaving a stale one up.
      onError: () => void queryClient.invalidateQueries({ queryKey: ["item", item.id] }),
    },
  );
  const remove = useApiMutation(
    (image: ItemImage) =>
      call(
        api.DELETE("/api/v1/items/{item_id}/images/{image_id}/", {
          params: { path: { item_id: item.id, image_id: image.id } },
        }),
      ),
    {
      invalidate,
      toastError: false,
      success: "Photo deleted.",
      onSuccess: () => setDeleting(null),
      onError: () => {
        focusAfter.current = null; // the dialog stays open to show the error
      },
    },
  );

  const move = (image: ItemImage, by: -1 | 1) => {
    const order = moveId(ids, image.id, by);
    focusAfter.current = { move: { id: image.id, by } };
    reorder.mutate(order, {
      onSuccess: () => {
        setAnnouncement(moveAnnouncement(by, order.indexOf(image.id) + 1, order.length));
      },
    });
  };

  // The mutation outlives the dialog (the focus effect below reads it), so a failed delete's error would
  // still be on it the next time a Delete dialog opens, even for another photo. Clear it on the way in,
  // so every dialog starts afresh, as the other dialogs do by being mounted only while open.
  const askToDelete = (image: ItemImage) => {
    remove.reset();
    setDeleting(image);
  };

  const confirmDelete = (image: ItemImage) => {
    const index = ids.indexOf(image.id);
    // Focus goes to the photo that takes its place (or the one before, or the heading if none are left).
    focusAfter.current = { tile: images[index + 1]?.id ?? images[index - 1]?.id ?? null };
    remove.mutate(image);
  };

  // Runs after every render and does something only once an action has finished and the page shows the
  // result. (`reorder.isPending` is still true while the data is being refreshed, and the buttons are
  // disabled until then.)
  useEffect(() => {
    const target = focusAfter.current;
    if (!target || reorder.isPending || remove.isPending) return;
    focusAfter.current = null;
    if ("move" in target) {
      const { id, by } = target.move;
      // At the end of the row the button that was pressed is now disabled: use its opposite instead.
      const same = find(`move="${id}:${by < 0 ? "earlier" : "later"}"`);
      const opposite = find(`move="${id}:${by < 0 ? "later" : "earlier"}"`);
      (same && !same.disabled ? same : opposite)?.focus();
    } else if (target.tile !== null) {
      find(`tile="${target.tile}"`)?.focus();
    } else {
      heading.current?.focus();
    }
  });

  const busy = reorder.isPending;

  return (
    <Card padded={false}>
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 border-b border-line px-5 py-3">
        <h2 ref={heading} tabIndex={-1} className="section-title">
          Photos
        </h2>
        <p className="text-[13px] text-ink-muted">
          {images.length} of {MAX_IMAGES_PER_ITEM}
        </p>
      </div>

      <div ref={card} className="space-y-5 p-5">
        {manage && images.length > 1 && (
          <p className="text-[13px] text-ink-muted">
            The first photo is the cover, shown in lists. To change it, move another photo to the front.
          </p>
        )}

        {images.length === 0 && !manage ? (
          <EmptyState title="No photos yet">Nobody has added a photo of this item.</EmptyState>
        ) : (
          images.length > 0 && (
            <ul
              className={cn(
                "grid gap-4",
                // Managers get two columns at most: each card also holds four buttons, which need room.
                manage ? "grid-cols-1 sm:grid-cols-2" : "grid-cols-2 sm:grid-cols-3",
              )}
            >
              {images.map((image, index) => (
                // A column of its own (so the buttons below can follow the card's width, not the window's),
                // stretched to the height of its row, with the buttons pinned to the bottom: a caption that
                // wraps to more lines in one card no longer pushes its buttons out of line with the next card's.
                <li key={image.id} className="@container flex flex-col">
                  <figure className="flex-1">
                    <button
                      type="button"
                      aria-haspopup="dialog"
                      data-photo-tile={image.id}
                      onClick={() => setViewing(image.id)}
                      className="relative block aspect-[4/3] w-full overflow-hidden rounded-lg border border-line bg-surface-sunken"
                    >
                      <img
                        src={image.urls.thumb}
                        alt={photoAlt(item.name, index, images.length)}
                        width={image.width}
                        height={image.height}
                        loading="lazy"
                        decoding="async"
                        className="size-full object-contain"
                      />
                      {index === 0 && (
                        <span className="absolute top-2 left-2">
                          <Badge tone="blue">Cover</Badge>
                        </span>
                      )}
                    </button>
                    {(image.caption || manage) && (
                      <figcaption
                        className={cn(
                          "mt-1.5 text-[13px] break-words",
                          image.caption ? "text-ink-muted" : "text-ink-subtle italic",
                        )}
                      >
                        {image.caption || "No caption"}
                      </figcaption>
                    )}
                  </figure>
                  {manage && (
                    // Two buttons a row when the card is wide enough for the longest label ("Move earlier",
                    // about 124 px) twice over; one a row (never clipped) when it is not.
                    <div className="mt-2 grid grid-cols-1 gap-1.5 @min-[17rem]:grid-cols-2">
                      <Button
                        variant="secondary"
                        size="sm"
                        disabled={busy || !canMove(ids, image.id, -1)}
                        onClick={() => move(image, -1)}
                        data-photo-move={`${image.id}:earlier`}
                      >
                        <ArrowLeft className="size-4" aria-hidden />
                        Move earlier
                        <Which n={index + 1} />
                      </Button>
                      <Button
                        variant="secondary"
                        size="sm"
                        disabled={busy || !canMove(ids, image.id, 1)}
                        onClick={() => move(image, 1)}
                        data-photo-move={`${image.id}:later`}
                      >
                        Move later
                        <Which n={index + 1} />
                        <ArrowRight className="size-4" aria-hidden />
                      </Button>
                      <Button variant="secondary" size="sm" onClick={() => setCaptioning(image)}>
                        <Pencil className="size-4" aria-hidden />
                        {image.caption ? "Edit caption" : "Add caption"}
                        <Which n={index + 1} />
                      </Button>
                      <Button
                        variant="secondary"
                        size="sm"
                        className="text-danger"
                        onClick={() => askToDelete(image)}
                      >
                        <Trash2 className="size-4" aria-hidden />
                        Delete
                        <Which n={index + 1} />
                      </Button>
                    </div>
                  )}
                </li>
              ))}
            </ul>
          )
        )}

        {manage && <PhotoUploader item={item} />}
      </div>

      <p role="status" className="sr-only">
        {announcement}
      </p>

      {viewing !== null && (
        <PhotoLightbox
          itemName={item.name}
          images={images}
          currentId={viewing}
          onChange={setViewing}
          onClose={() => setViewing(null)}
        />
      )}
      {captioning && (
        <CaptionDialog
          itemId={item.id}
          image={captioning}
          position={ids.indexOf(captioning.id) + 1}
          onClose={() => setCaptioning(null)}
        />
      )}
      {deleting && (
        <ConfirmDialog
          title={`Delete photo ${ids.indexOf(deleting.id) + 1}?`}
          description={`${deleting.caption ? `“${deleting.caption}”` : `Photo ${ids.indexOf(deleting.id) + 1} of ${ids.length}`} is removed for everyone and cannot be got back.${ids.indexOf(deleting.id) === 0 && ids.length > 1 ? " The next photo becomes the cover." : ""}`}
          confirmLabel="Delete photo"
          loading={remove.isPending}
          error={remove.error}
          onConfirm={() => confirmDelete(deleting)}
          onClose={() => setDeleting(null)}
        />
      )}
    </Card>
  );
}

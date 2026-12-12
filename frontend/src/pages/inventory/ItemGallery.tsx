import { useState } from "react";
import type { ItemDetail } from "@/api/types";
import { Badge, Card, EmptyState } from "@/components/ui";
import { MAX_IMAGES_PER_ITEM, photoAlt } from "@/lib/images";
import { PhotoLightbox } from "./PhotoLightbox";

/**
 * The item's photos in order, the first being the cover that lists show. Clicking one opens it large in
 * a lightbox. Every photo has a fixed-shape box, so the page does not jump as they load.
 */
export function ItemGallery({ item }: { item: ItemDetail }) {
  const images = item.images;
  const [viewing, setViewing] = useState<number | null>(null);

  return (
    <Card padded={false}>
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 border-b border-line px-5 py-3">
        <h2 className="section-title">Photos</h2>
        <p className="text-[13px] text-ink-muted">
          {images.length} of {MAX_IMAGES_PER_ITEM}
        </p>
      </div>

      {images.length === 0 ? (
        <EmptyState title="No photos yet">Nobody has added a photo of this item.</EmptyState>
      ) : (
        <ul className="grid grid-cols-2 gap-4 p-5 sm:grid-cols-3">
          {images.map((image, index) => (
            <li key={image.id}>
              <figure>
                <button
                  type="button"
                  aria-haspopup="dialog"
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
                {image.caption && (
                  <figcaption className="mt-1.5 text-[13px] break-words text-ink-muted">
                    {image.caption}
                  </figcaption>
                )}
              </figure>
            </li>
          ))}
        </ul>
      )}

      {viewing !== null && (
        <PhotoLightbox
          itemName={item.name}
          images={images}
          currentId={viewing}
          onChange={setViewing}
          onClose={() => setViewing(null)}
        />
      )}
    </Card>
  );
}

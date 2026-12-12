import { ImageIcon } from "lucide-react";
import { useState } from "react";
import { cn } from "@/components/ui";

const SIZES = { sm: "size-10", md: "size-12", lg: "size-16" };

/**
 * An item's cover photo as a small square. The box has a fixed size, so a list does not jump as photos
 * load, and the picture loads lazily. With no photo (or one that fails to load) it shows a quiet
 * placeholder icon, which carries no text because the item's name is always written beside it.
 * `src` is the `cover` URL from the API (an authenticated endpoint, so it only works for signed-in people).
 */
export function ItemThumb({
  src,
  name,
  size = "md",
  className,
}: {
  src: string | null | undefined;
  /** The item's name, used as the picture's alt text. */
  name: string;
  size?: keyof typeof SIZES;
  className?: string;
}) {
  // Remember which URL failed rather than a plain flag, so a new cover gets a fresh try.
  const [failed, setFailed] = useState<string | null>(null);
  const showPhoto = src && failed !== src;
  return (
    <span
      className={cn(
        "inline-flex shrink-0 items-center justify-center overflow-hidden rounded-lg border border-line bg-surface-sunken text-ink-subtle",
        SIZES[size],
        className,
      )}
    >
      {showPhoto ? (
        <img
          src={src}
          alt={name}
          loading="lazy"
          decoding="async"
          onError={() => setFailed(src)}
          className="size-full object-cover"
        />
      ) : (
        <ImageIcon className="size-1/2" aria-hidden />
      )}
    </span>
  );
}

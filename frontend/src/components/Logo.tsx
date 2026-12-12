import { cn } from "./ui";

/**
 * The NTUSU lockup. The files in public/brand are used exactly as supplied (never recoloured, cropped
 * or restyled); this only chooses which one is legible on the surface it sits on:
 *
 *  - `on="sidebar"`: the white lockup, on the always-dark blue sidebar and top bar.
 *  - `on="surface"`: the full-colour lockup on a light surface, and the white lockup when the dark
 *    theme is on (the colour one's navy lettering would vanish on a dark card).
 *
 * Both are rendered for a surface, and the `dark` class on <html> shows one of them, so the swap needs
 * no JavaScript and no re-render when the theme changes. The hidden one is not read out by screen readers.
 */
export function Logo({
  lockup = 2,
  on,
  alt,
  className,
}: {
  lockup?: 1 | 2;
  on: "sidebar" | "surface";
  alt: string;
  className?: string;
}) {
  const light = `/brand/ntusu-lockup-${lockup}-light.png`;
  if (on === "sidebar") return <img src={light} alt={alt} className={className} />;

  return (
    <>
      <img
        src={`/brand/ntusu-lockup-${lockup}-colour.png`}
        alt={alt}
        className={cn(className, "dark:hidden")}
      />
      <img src={light} alt={alt} className={cn(className, "hidden dark:block")} />
    </>
  );
}

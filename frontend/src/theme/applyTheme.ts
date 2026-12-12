import { THEME_COLOURS, type ResolvedTheme } from "./theme";

/**
 * Make the page show `resolved`: set the `dark` class on <html> (which swaps every semantic colour
 * token, including inside Radix portals), the native `color-scheme` (form controls, scrollbars) and
 * the browser's theme colour.
 *
 * The change is instant, never animated. Colours with a hover transition would otherwise fade
 * between themes, so transitions are switched off for the moment it takes the browser to restyle.
 */
export function applyTheme(
  resolved: ResolvedTheme,
  root: HTMLElement = document.documentElement,
  doc: Document = document,
): void {
  const dark = resolved === "dark";

  if (root.classList.contains("dark") !== dark) {
    root.classList.add("theme-switching");
    root.classList.toggle("dark", dark);
    root.style.colorScheme = resolved;
    // Restyle now, while transitions are off, so nothing starts to fade once they are back on.
    void doc.defaultView?.getComputedStyle(root).color;
    setTimeout(() => root.classList.remove("theme-switching"), 1);
  } else {
    root.style.colorScheme = resolved;
  }

  doc.querySelector('meta[name="theme-color"]')?.setAttribute("content", THEME_COLOURS[resolved]);
}

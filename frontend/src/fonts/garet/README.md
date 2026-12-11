# Garet (headings)

The NTUSU brand pairs **Garet** headings with **Poppins** body text. Garet is a licensed font, so
its files are not in the repository. Until you add them, headings fall back to Poppins (which the
brand uses for body text and which is already bundled via `@fontsource/poppins`).

To switch Garet on, drop a stylesheet and the font files in this folder; every `*.css` file here
is loaded automatically (see `src/fonts/index.ts`):

```css
/* src/fonts/garet/garet.css */
@font-face {
  font-family: "Garet";
  src: url("./Garet-Heavy.woff2") format("woff2");
  font-weight: 900;
  font-display: swap;
}
@font-face {
  font-family: "Garet";
  src: url("./Garet-Book.woff2") format("woff2");
  font-weight: 400;
  font-display: swap;
}
```

The heading font stack is `Garet, Poppins, sans-serif` (`--font-heading` in `src/index.css`), so no
other change is needed.

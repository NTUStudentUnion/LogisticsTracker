import { readdirSync, readFileSync } from "node:fs";
import { sep } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

/**
 * `autoFocus` inside a dialog loses the person's place: React runs it before the dialog records which
 * element opened it, so closing drops focus to the top of the page. A dialog names the field to start on
 * with `initialFocus` instead (see `useRestoreFocus` in `ui.tsx` and frontend/AGENTS.md).
 */
const SRC = fileURLToPath(new URL("..", import.meta.url));

const dialogFiles = readdirSync(SRC, { recursive: true, encoding: "utf8" })
  .filter((path) => path.endsWith(".tsx"))
  .map((path) => path.split(sep).join("/"))
  .filter((path) => /<(?:Modal|FormDialog|Dialog\.Content)\b/.test(readFileSync(SRC + path, "utf8")));

describe("dialogs never use autoFocus", () => {
  it("finds the files that draw a dialog", () => {
    expect(dialogFiles).toContain("pages/loans/LoanDialogs.tsx");
    expect(dialogFiles).toContain("pages/admin/ListsPage.tsx");
  });

  it("names the field to start on with initialFocus instead", () => {
    const found = dialogFiles.filter((path) =>
      /\bautoFocus\b(?!\w)/.test(readFileSync(SRC + path, "utf8").replace(/\/\*[\s\S]*?\*\/|\/\/.*$/gm, "")),
    );
    expect(found).toEqual([]);
  });
});

import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { TUTORIAL_PATH } from "./assistantAccess";
import {
  CONNECTOR_NAME,
  STEP_PARAM,
  TUTORIAL_STEPS,
  TUTORIAL_TROUBLESHOOTING,
  screenshotUrl,
  stepIndex,
  stepValue,
} from "./tutorial";

describe("the tutorial's steps", () => {
  it("has a heading, a progress name, some words and something to look at in every step", () => {
    for (const step of TUTORIAL_STEPS) {
      expect(step.title.trim().length).toBeGreaterThan(0);
      expect(step.short.trim().length).toBeGreaterThan(0);
      expect(step.short.length).toBeLessThanOrEqual(16);
      expect(step.body.length).toBeGreaterThan(0);
      for (const paragraph of step.body) expect(paragraph.trim().length).toBeGreaterThan(0);
      expect(step.visuals.length).toBeGreaterThan(0);
    }
  });

  it("keeps each step short enough to read at a glance", () => {
    for (const step of TUTORIAL_STEPS) {
      expect(step.body.length).toBeLessThanOrEqual(3);
      expect(step.body.join(" ").length).toBeLessThan(450);
    }
  });

  it("never repeats a heading or a progress name", () => {
    expect(new Set(TUTORIAL_STEPS.map((step) => step.title)).size).toBe(TUTORIAL_STEPS.length);
    expect(new Set(TUTORIAL_STEPS.map((step) => step.short)).size).toBe(TUTORIAL_STEPS.length);
  });

  it("shows the address to copy in exactly one step, and never types the address into the words", () => {
    const withAddress = TUTORIAL_STEPS.filter((step) =>
      step.visuals.some((visual) => visual.kind === "address"),
    );
    expect(withAddress).toHaveLength(1);
    // The address is this site's own, and only the page knows it.
    for (const step of TUTORIAL_STEPS) {
      for (const paragraph of step.body) expect(paragraph).not.toMatch(/https?:\/\/\S*\/api\/mcp/);
    }
  });

  it("gives the path to click as at least two things, the last being the goal", () => {
    for (const step of TUTORIAL_STEPS) {
      for (const visual of step.visuals) {
        if (visual.kind === "trail") expect(visual.items.length).toBeGreaterThanOrEqual(2);
      }
    }
  });

  it("describes every screenshot for a screen reader and gives it a caption", () => {
    for (const step of TUTORIAL_STEPS) {
      for (const visual of step.visuals) {
        if (visual.kind !== "screenshot") continue;
        expect(visual.file).toMatch(/^[a-z0-9-]+\.png$/);
        expect(visual.alt.length).toBeGreaterThan(20);
        expect(visual.caption.length).toBeGreaterThan(10);
      }
    }
  });

  it("never gives two steps the same screenshot", () => {
    const files = TUTORIAL_STEPS.flatMap((step) =>
      step.visuals.flatMap((visual) => (visual.kind === "screenshot" ? [visual.file] : [])),
    );
    expect(new Set(files).size).toBe(files.length);
  });

  it("tells people the truth about the default: read only is chosen for them", () => {
    const text = TUTORIAL_STEPS.flatMap((step) => step.body).join(" ");
    expect(text).toMatch(/Read only is chosen for you/);
    expect(text).toMatch(/Read and act/);
  });

  it("is where the server's discovery document says the documentation is", () => {
    expect(TUTORIAL_PATH).toBe("/settings/assistant-tutorial");
  });
});

// Claude fills the connector's name in from the server's OAuth metadata, and step 3 says what it will be. The
// backend is plain text in the repository, so it is read and compared (skipped where `backend/` is not
// mounted, as in the frontend container).
describe("the connector's name", () => {
  let source: string | null = null;
  try {
    source = readFileSync(
      fileURLToPath(new URL("../../../backend/apps/accounts/oauth.py", import.meta.url)),
      "utf8",
    );
  } catch {
    source = null;
  }

  it.skipIf(source === null)("is the server's resource_name", () => {
    expect(source!.match(/"resource_name": "([^"]+)"/)?.[1]).toBe(CONNECTOR_NAME);
  });
});

describe("the troubleshooting list", () => {
  it("has a question and an answer each, and the questions are different", () => {
    for (const item of TUTORIAL_TROUBLESHOOTING) {
      expect(item.question.trim()).not.toBe("");
      expect(item.answer.trim()).not.toBe("");
    }
    expect(new Set(TUTORIAL_TROUBLESHOOTING.map((item) => item.question)).size).toBe(
      TUTORIAL_TROUBLESHOOTING.length,
    );
  });
});

describe("stepIndex and stepValue", () => {
  it("uses the step parameter, counted from 1", () => {
    expect(STEP_PARAM).toBe("step");
    expect(stepIndex("1", 4)).toBe(0);
    expect(stepIndex("3", 4)).toBe(2);
    expect(stepIndex("4", 4)).toBe(3);
  });

  it("starts at the first step when there is none, or it is not a step", () => {
    for (const value of [null, "", "0", "5", "-1", "2.5", "two", "1e1", " 2", "99999"]) {
      expect(stepIndex(value, 4)).toBe(0);
    }
  });

  it("writes the first step without a parameter, so its address stays clean", () => {
    expect(stepValue(0)).toBeUndefined();
    expect(stepValue(-1)).toBeUndefined();
    expect(stepValue(1)).toBe("2");
    expect(stepValue(3)).toBe("4");
  });

  it("round-trips every step", () => {
    for (let index = 0; index < TUTORIAL_STEPS.length; index += 1) {
      expect(stepIndex(stepValue(index) ?? null)).toBe(index);
    }
  });
});

describe("screenshotUrl", () => {
  const images = {
    "../assets/tutorial/consent-screen.png": "/assets/consent-screen-abc123.png",
    "../assets/tutorial/other.png": "/assets/other.png",
  };

  it("finds a screenshot by its file name", () => {
    expect(screenshotUrl("consent-screen.png", images)).toBe("/assets/consent-screen-abc123.png");
  });

  it("is null while the file is not there, so the step shows without it", () => {
    expect(screenshotUrl("claude-connect.png", images)).toBeNull();
  });

  it("does not match the end of a longer name", () => {
    expect(screenshotUrl("screen.png", images)).toBeNull();
  });

  it("finds the screenshots that are really in the repository", () => {
    // Every screenshot a step names is committed, so none is silently left out of the page.
    const files = TUTORIAL_STEPS.flatMap((step) =>
      step.visuals.flatMap((visual) => (visual.kind === "screenshot" ? [visual.file] : [])),
    );
    expect(files.length).toBeGreaterThan(0);
    for (const file of files) expect(screenshotUrl(file), file).not.toBeNull();
  });
});

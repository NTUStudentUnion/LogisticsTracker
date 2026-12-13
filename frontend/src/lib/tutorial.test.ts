import { describe, expect, it } from "vitest";
import { TUTORIAL_PATH } from "./assistantAccess";
import { TUTORIAL_STEPS, TUTORIAL_TROUBLESHOOTING, screenshotUrl } from "./tutorial";

describe("the tutorial's steps", () => {
  it("has a heading and some words for every step, and no two steps share a heading", () => {
    for (const step of TUTORIAL_STEPS) {
      expect(step.title.trim().length).toBeGreaterThan(0);
      expect(step.body.length).toBeGreaterThan(0);
      for (const paragraph of step.body) expect(paragraph.trim().length).toBeGreaterThan(0);
    }
    expect(new Set(TUTORIAL_STEPS.map((step) => step.title)).size).toBe(TUTORIAL_STEPS.length);
  });

  it("puts the connector address in exactly one step, as a placeholder the page fills", () => {
    const withAddress = TUTORIAL_STEPS.filter((step) => step.body.includes("{address}"));
    expect(withAddress).toHaveLength(1);
    // The address is never typed into the words: it is this site's own, and only the page knows it.
    for (const step of TUTORIAL_STEPS) {
      for (const paragraph of step.body) expect(paragraph).not.toMatch(/https?:\/\/[^\s]*\/api\/mcp/);
    }
  });

  it("describes every screenshot for a screen reader and gives it a caption", () => {
    for (const step of TUTORIAL_STEPS) {
      if (!step.screenshot) continue;
      expect(step.screenshot.file).toMatch(/^[a-z0-9-]+\.png$/);
      expect(step.screenshot.alt.length).toBeGreaterThan(20);
      expect(step.screenshot.caption.length).toBeGreaterThan(10);
    }
  });

  it("never gives two steps the same screenshot", () => {
    const files = TUTORIAL_STEPS.flatMap((step) => (step.screenshot ? [step.screenshot.file] : []));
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

describe("screenshotUrl", () => {
  const images = {
    "../assets/tutorial/consent-screen.png": "/assets/consent-screen-abc123.png",
    "../assets/tutorial/other.png": "/assets/other.png",
  };

  it("finds a screenshot by its file name", () => {
    expect(screenshotUrl("consent-screen.png", images)).toBe("/assets/consent-screen-abc123.png");
  });

  it("is null while the file is not there, so the step shows its words alone", () => {
    expect(screenshotUrl("claude-add-connector.png", images)).toBeNull();
  });

  it("does not match the end of a longer name", () => {
    expect(screenshotUrl("screen.png", images)).toBeNull();
  });

  it("finds the screenshots that are really in the repository", () => {
    // The two screenshots of this site's own screens are committed with the tutorial.
    expect(screenshotUrl("consent-screen.png")).not.toBeNull();
    expect(screenshotUrl("connected-assistants.png")).not.toBeNull();
  });
});

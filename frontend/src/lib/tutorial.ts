// The tutorial for connecting Claude, one step at a time: the steps as data, so the page stays layout only
// and a test can hold the wording to the rules (every step has words and a visual, every screenshot is named
// and described, the connector address is never typed into a step). Screenshots live in src/assets/tutorial/
// and are found by file name; a screenshot that is not there yet simply is not shown.

/** What a step shows beside its words. */
export type TutorialVisual =
  /** Where to click in someone else's app, as a path: "Settings > Plugins > Add > Add custom connector". */
  | { kind: "trail"; items: readonly string[] }
  /** The one thing Claude's form asks for, ready to copy: this site's connector address. */
  | { kind: "address" }
  /** A screenshot in src/assets/tutorial/, and what it shows. */
  | { kind: "screenshot"; file: string; alt: string; caption: string };

export interface TutorialStep {
  /** What the person does, as a short instruction: the step's heading. */
  title: string;
  /** The same step in two or three words, for the progress bar. */
  short: string;
  /** Plain sentences, a few at most. */
  body: readonly string[];
  /** Shown beside the words, in this order. */
  visuals: readonly TutorialVisual[];
}

/**
 * The name Claude gives the connector. Claude fills it in from the server's OAuth metadata, so keep it equal
 * to `resource_name` in `backend/apps/accounts/oauth.py`.
 */
export const CONNECTOR_NAME = "NTUSU Logistics Tracker";

export const TUTORIAL_STEPS: readonly TutorialStep[] = [
  {
    title: "Open Claude’s connector settings",
    short: "Open settings",
    body: [
      "In Claude, open Settings, then Plugins. Choose Add, then Add custom connector.",
      "If you use Claude through an organisation, only an owner can add a connector. Once one has, it is already in your list of plugins: go straight to step 4.",
    ],
    visuals: [
      { kind: "trail", items: ["Settings", "Plugins", "Add", "Add custom connector"] },
      {
        kind: "screenshot",
        file: "claude-add-menu.png",
        alt: "Claude’s Add menu open on the plugins page, with the pointer on Add custom connector.",
        caption: "The Add menu on Claude’s plugins page.",
      },
    ],
  },
  {
    title: "Paste the connector address",
    short: "Paste address",
    body: [
      "Copy the address below into Server URL, then choose Continue.",
      "Claude says Anthropic has not verified this connector. That is true of every custom connector, this one included.",
    ],
    visuals: [
      { kind: "address" },
      {
        kind: "screenshot",
        file: "claude-add-connector.png",
        alt: "Claude’s Add custom connector box, with this site’s address in Server URL, and Cancel and Continue buttons.",
        caption: "Claude’s Add custom connector box. Its layout may change; the Server URL field stays.",
      },
    ],
  },
  {
    title: "Check the name, then add it",
    short: "Add it",
    body: [
      `Claude fills in the name, ${CONNECTOR_NAME}, and finds out by itself how to sign in (OAuth).`,
      "Leave the other options as they are, and choose Add.",
    ],
    visuals: [
      {
        kind: "screenshot",
        file: "claude-connector-details.png",
        alt: `Claude’s second box, with the name ${CONNECTOR_NAME}, the sign-in method OAuth marked Detected, and an Add button.`,
        caption: "What Claude fills in by itself. Nothing here needs changing.",
      },
    ],
  },
  {
    title: "Connect, then choose what Claude may do",
    short: "Connect",
    body: [
      `Choose Connect beside ${CONNECTOR_NAME}. Claude opens this site, and asks you to sign in with Microsoft if you are not already.`,
      "Then you decide. Read only is chosen for you: Claude can look things up and cannot change anything. Read and act lets it do what your role allows, and every change is real. Choose Allow when you are happy.",
    ],
    visuals: [
      {
        kind: "screenshot",
        file: "claude-connect.png",
        alt: `The connector’s page in Claude, showing ${CONNECTOR_NAME} as not connected, with a Connect button.`,
        caption: "The connector in Claude, before it is connected.",
      },
      {
        kind: "screenshot",
        file: "consent-screen.png",
        alt: "The sign-in screen for an assistant, with Read only chosen, and Cancel and Allow buttons.",
        caption: "What you see when Claude asks to connect. Read only is chosen for you.",
      },
    ],
  },
  {
    title: "Try it",
    short: "Try it",
    body: [
      "Back in Claude, ask something such as “What equipment is available this week?”. Changes Claude makes in the tracker are recorded under your name and marked “via MCP”.",
      "Your profile page lists what is connected, when it was last used, and a Disconnect button. A connection ends after 90 days, or when you disconnect it. Sign in again to carry on.",
    ],
    visuals: [
      {
        kind: "screenshot",
        file: "connected-assistants.png",
        alt: "The profile page's list of connected assistants, showing Claude with Read only access.",
        caption: "Your profile page, with Claude connected.",
      },
    ],
  },
];

/** What to try when it does not work. Each is a question and its answer. */
export const TUTORIAL_TROUBLESHOOTING: readonly { question: string; answer: string }[] = [
  {
    question: "Claude says it could not connect",
    answer:
      "Check that the address is exactly the one in step 2, including the /api/mcp at the end, and that it begins with https. A development copy of the tracker that only runs on one computer cannot be reached by Claude.",
  },
  {
    question: "The sign-in screen says the request cannot go ahead",
    answer:
      "The link Claude sent was incomplete or out of date. Nothing has been connected. Close the window and choose Connect again in Claude.",
  },
  {
    question: "I chose Read only and now want Claude to make changes",
    answer:
      "Disconnect Claude on your profile page, then connect it again and choose Read and act. Your role still decides what it can do.",
  },
  {
    question: "My assistant cannot sign in at all",
    answer:
      "Claude Code, editors and scripts use an access key instead. Make one under “Use an access key instead” on the AI assistants tab of your profile.",
  },
];

// --- Which step is showing -----------------------------------------------------------------------------

/** The query parameter that holds the step (counted from 1). The first step has none, so its address is clean. */
export const STEP_PARAM = "step";

/** The 0-based index for the `step` in the address: the first step for anything that is not a step. */
export function stepIndex(value: string | null, count: number = TUTORIAL_STEPS.length): number {
  if (value === null || !/^\d{1,3}$/.test(value)) return 0;
  const number = Number(value);
  return number >= 1 && number <= count ? number - 1 : 0;
}

/** The value for the address: undefined for the first step, otherwise its number counted from 1. */
export function stepValue(index: number): string | undefined {
  return index <= 0 ? undefined : String(index + 1);
}

// --- Screenshots ---------------------------------------------------------------------------------------

const IMAGES = import.meta.glob("../assets/tutorial/*.png", {
  eager: true,
  import: "default",
  query: "?url",
}) as Record<string, string>;

/** The address of a screenshot in src/assets/tutorial/, or null while the file is not there. */
export function screenshotUrl(file: string, images: Record<string, string> = IMAGES): string | null {
  const key = Object.keys(images).find((path) => path.endsWith(`/${file}`));
  return key ? (images[key] ?? null) : null;
}

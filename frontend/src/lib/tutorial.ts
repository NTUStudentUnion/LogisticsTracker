// The tutorial for connecting Claude: its steps as data, so the page stays layout only and a test can hold
// the wording to the rules (no step without words, every screenshot named and described, the connector
// address never typed into a step). Screenshots live in src/assets/tutorial/ and are found by file name; a
// step whose screenshot is not there yet simply shows its words.

export interface TutorialStep {
  /** A short heading, in the imperative: what the person does. */
  title: string;
  /** Plain words; may use the `{address}` placeholder, which the page fills with this site's own address. */
  body: string[];
  /** The screenshot for the step, if there is one: the file in src/assets/tutorial/ and what it shows. */
  screenshot?: { file: string; alt: string; caption: string };
}

export const TUTORIAL_STEPS: readonly TutorialStep[] = [
  {
    title: "Open Claude’s connector settings",
    body: [
      "In Claude, open Settings, then Connectors. Choose Add custom connector. (If you use Claude through an organisation, an owner of that organisation may need to add it for you.)",
    ],
    screenshot: {
      file: "claude-add-connector.png",
      alt: "Claude’s Add custom connector box, with a name and an address filled in.",
      caption: "Claude’s Add custom connector box. Its layout may change; the idea stays the same.",
    },
  },
  {
    title: "Paste the connector address",
    body: [
      "Give it a name you will recognise, such as Store Room Logistics, and paste this address into the address box:",
      "{address}",
      "Then choose Add. You do not need to open Advanced settings: leave the client ID and secret empty.",
    ],
  },
  {
    title: "Connect, and sign in here",
    body: [
      "Back on the connector, choose Connect. Claude opens this site in a new window. If you are not signed in, sign in with your Microsoft account as you normally do.",
    ],
  },
  {
    title: "Choose what Claude may do",
    body: [
      "This is the one decision that matters. Read only is chosen for you: Claude can look things up, and cannot change anything. Read and act lets it do what your role allows, such as requesting loans and storage, and every change is real.",
      "Choose Allow. Claude takes you back, and the connector now says it is connected.",
    ],
    screenshot: {
      file: "consent-screen.png",
      alt: "The sign-in screen for an assistant, with Read only chosen, and Cancel and Allow buttons.",
      caption: "The screen you see when Claude asks to connect. Read only is chosen for you.",
    },
  },
  {
    title: "Try it, and see who is connected",
    body: [
      "Ask Claude something such as “What equipment is available this week?” or “Who am I in the tracker?”. Changes it makes in the tracker are recorded under your name and marked “via MCP”.",
      "Your profile page lists the assistants that are connected, when each was last used, and a Disconnect button. A connection ends after 90 days or when you disconnect it; sign in again to carry on.",
    ],
    screenshot: {
      file: "connected-assistants.png",
      alt: "The AI assistant access card on the profile page, listing Claude as connected with Read only access.",
      caption: "Your profile page, with Claude connected. Disconnect it here at any time.",
    },
  },
];

/** Where the tutorial's help ends: what to try when it does not work. Each is a question and its answer. */
export const TUTORIAL_TROUBLESHOOTING: readonly { question: string; answer: string }[] = [
  {
    question: "Claude says it could not connect",
    answer:
      "Check that the address is exactly the one above, including the /api/mcp at the end, and that it begins with https. A development copy of the tracker that only runs on one computer cannot be reached by Claude.",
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
      "Claude Code, editors and scripts use an access key instead. Make one under “Use an access key instead” on your profile page.",
  },
];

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

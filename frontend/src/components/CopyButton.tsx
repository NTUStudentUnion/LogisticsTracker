import { Check, Copy } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Button, cn } from "./ui";

/** Puts `text` on the clipboard. False when the browser refuses (no permission, or not a secure page). */
export async function copyToClipboard(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

/** How long the "copied" message stays on screen. */
const MESSAGE_MS = 4000;
/** Written as its code so an editor or formatter cannot turn it into an invisible character. */
const NO_BREAK_SPACE = String.fromCharCode(160);

/**
 * A button that copies `text`, and says so in words next to it, in a polite live region that stays on the
 * page, so a screen reader announces "Key copied." without moving focus. If the browser refuses, it says
 * that instead and calls `onFailed` so the caller can select the text for the person to copy by hand.
 *
 * `what` is the noun for the message ("Key" gives "Key copied."); the message never contains `text`, which
 * may be a secret. `label` is what the button shows and `accessibleName` says which copy button it is when
 * a page has several (it should start with `label`). `onCopied` runs after a successful copy, for a caller
 * that needs to know it happened.
 */
export function CopyButton({
  text,
  label,
  what,
  accessibleName,
  variant = "secondary",
  size = "sm",
  onCopied,
  onFailed,
}: {
  text: string;
  label: string;
  what: string;
  accessibleName?: string;
  variant?: "primary" | "secondary";
  size?: "sm" | "md";
  onCopied?: () => void;
  onFailed?: () => void;
}) {
  const [message, setMessage] = useState<{ text: string; failed: boolean; count: number } | null>(null);
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);

  const copy = async () => {
    window.clearTimeout(timer.current);
    const ok = await copyToClipboard(text);
    if (ok) onCopied?.();
    else onFailed?.();
    setMessage((previous) => ({
      text: ok ? `${what} copied.` : "Could not copy automatically. Select the text and copy it yourself.",
      failed: !ok,
      count: (previous?.count ?? 0) + 1,
    }));
    timer.current = window.setTimeout(() => setMessage(null), MESSAGE_MS);
  };

  const showCopied = message !== null && !message.failed;
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <Button variant={variant} size={size} onClick={copy} aria-label={accessibleName}>
        {showCopied ? <Check className="size-4" aria-hidden /> : <Copy className="size-4" aria-hidden />}
        {label}
      </Button>
      {/* Always in the page, so the change of text is announced. A second press repeats the same words, so
          the text alternates with a trailing non-breaking space to count as a change. */}
      <span role="status" className={cn("text-[13px]", message?.failed ? "text-danger" : "text-ink-muted")}>
        {message ? `${message.text}${message.count % 2 === 0 ? NO_BREAK_SPACE : ""}` : ""}
      </span>
    </span>
  );
}

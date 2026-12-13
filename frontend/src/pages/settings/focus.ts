import { useEffect, useState, type RefObject } from "react";

/** True when nothing useful has focus: the page body, or a button that has been switched off. */
export function focusIsLost(): boolean {
  const active = document.activeElement;
  if (!active || active === document.body || active === document.documentElement) return true;
  return active instanceof HTMLButtonElement && active.disabled;
}

/**
 * A dialog hands focus back to the button that opened it, but that button can be gone by then (a revoked key
 * or a disconnected assistant has no button any more) or switched off (a limit was reached), and focus would
 * fall to the top of the page. Call the returned function when a dialog closes: once no dialog is `busy`, and
 * after the dialog's own focus handling (which runs in a timer of its own), focus goes to `heading` if it has
 * been lost. A dialog that was cancelled leaves focus where the dialog put it.
 */
export function useFocusRescue(heading: RefObject<HTMLElement | null>, busy: boolean): () => void {
  const [check, setCheck] = useState(false);
  useEffect(() => {
    if (!check || busy) return;
    const timer = window.setTimeout(() => {
      if (focusIsLost()) heading.current?.focus();
      setCheck(false);
    }, 0);
    return () => window.clearTimeout(timer);
  }, [check, busy, heading]);
  return () => setCheck(true);
}

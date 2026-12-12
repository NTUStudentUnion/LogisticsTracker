/**
 * What the audit log's `via` text says, split for display. The backend writes `via` as
 * `"MCP: <key name> (<key prefix>)"` when someone's AI assistant did the work on their behalf (see
 * `audit.via` in apps/audit/services.py), and leaves it blank when the person acted directly. The prefix is
 * the eight characters the key list shows after `lt_pat_`, there because two keys can share a name. It stays
 * part of `name` here: it is what a person matches against their key list. The key's name is text the person
 * typed, so it is only ever shown as text.
 *
 * Returns null for a blank `via`. A label with no colon is kept whole as the channel, so a future way of
 * acting for someone still shows up instead of vanishing.
 */
export function parseVia(via: string | null | undefined): { channel: string; name: string } | null {
  const text = (via ?? "").trim();
  if (!text) return null;
  const colon = text.indexOf(":");
  if (colon === -1) return { channel: text, name: "" };
  return { channel: text.slice(0, colon).trim(), name: text.slice(colon + 1).trim() };
}

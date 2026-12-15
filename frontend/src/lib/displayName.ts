/**
 * Choosing a display name. An account can be invited by email alone: until its person picks a name, the
 * account carries one guessed from the email (then from Microsoft at sign-in), and `display_name_confirmed`
 * is false. The first page they see after signing in asks them to keep it or change it.
 */

/** Keep equal to `MAX_LENGTH` in `backend/apps/accounts/names.py` (the `User.display_name` column). */
export const DISPLAY_NAME_MAX_LENGTH = 120;

/** True while the signed-in person has not chosen their name yet, so the app asks before anything else. */
export function needsDisplayName(user: { display_name_confirmed?: boolean } | null | undefined): boolean {
  return !!user && user.display_name_confirmed === false;
}

/** What is wrong with a name typed into the box, in plain words, or null when it can be saved. */
export function displayNameProblem(value: string): string | null {
  const name = value.trim();
  if (!name) return "Enter the name people should see.";
  if (name.length > DISPLAY_NAME_MAX_LENGTH) {
    return `Keep your name to ${DISPLAY_NAME_MAX_LENGTH} characters or fewer.`;
  }
  return null;
}

/** The hint under the Name box when an administrator invites someone, or edits a name not chosen yet. */
export function inviteNameHint(editing: { display_name_confirmed?: boolean } | null): string {
  if (editing && editing.display_name_confirmed === false) {
    return "Suggested from their email. They choose their own name when they first sign in.";
  }
  if (editing) return "Leave blank to let them choose their own name at their next visit.";
  return "Optional. Left blank, it is guessed from their email and they choose their own when they first sign in.";
}

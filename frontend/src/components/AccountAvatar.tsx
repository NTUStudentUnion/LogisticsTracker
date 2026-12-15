import { useCommittees } from "@/api/hooks";
import { cn } from "@/components/ui";
import { avatarLabel, committeePart, type AvatarCommittee } from "@/lib/avatar";

interface AccountAvatarProps {
  user: { display_name: string; email?: string | null; committees?: readonly AvatarCommittee[] };
  className?: string;
}

/**
 * The round badge for an account: a committee account's code ("ITC"), or the first letter of a person's
 * name without the "#" of NTU accounts (`lib/avatar.ts`). A code longer than three letters widens it to a
 * pill. Decorative: the control it sits in carries the person's name.
 */
export function AccountAvatar({ user, className }: AccountAvatarProps) {
  // The committee list is fetched only for a committee account, to find its code ("NTUFEST" rather
  // than the acronym "NFC"); the person's own committees are known already.
  const isCommittee = committeePart(user.display_name) !== null;
  const list = useCommittees({ enabled: isCommittee });
  const committees = [...(list.data ?? []), ...(user.committees ?? [])];
  const { label } = avatarLabel(user.display_name, { email: user.email, committees });
  return (
    <span
      aria-hidden
      className={cn(
        "grid h-8 min-w-8 place-items-center rounded-full border border-sidebar-ink-muted bg-sidebar-active leading-none font-semibold whitespace-nowrap",
        label.length > 1 && "text-[11px] tracking-tight",
        label.length > 3 && "px-1.5",
        className,
      )}
    >
      {label}
    </span>
  );
}

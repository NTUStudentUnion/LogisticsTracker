import { Monitor, Moon, Sun, type LucideIcon } from "lucide-react";
import { useId } from "react";
import { api, call } from "@/api/client";
import { useApiMutation } from "@/api/hooks";
import { ME_KEY, useAuth } from "@/auth/AuthContext";
import { Card } from "@/components/ui";
import { THEME_MUTATION_KEY, useTheme, type ResolvedTheme, type ThemePreference } from "@/theme";

const CHOICES: {
  value: ThemePreference;
  label: string;
  icon: LucideIcon;
  describe: (device: ResolvedTheme) => string;
}[] = [
  {
    value: "system",
    label: "System",
    icon: Monitor,
    describe: (device) => `Match this device. It is using the ${device} theme right now.`,
  },
  {
    value: "light",
    label: "Light",
    icon: Sun,
    describe: () => "Dark text on a light background. Easiest to read in a bright room.",
  },
  {
    value: "dark",
    label: "Dark",
    icon: Moon,
    describe: () => "Light text on a dark background. Easier on the eyes in a dim room.",
  },
];

/**
 * Light, dark, or follow the device. The choice applies at once, then is saved on the account (so it
 * follows the person to other devices) and mirrored in this browser. If saving fails, the page goes
 * back to the saved choice and says so.
 */
export function AppearanceCard() {
  const { user } = useAuth();
  const { preference, setPreference, systemTheme } = useTheme();
  const headingId = useId();
  const hintId = useId();

  const save = useApiMutation(
    (theme: ThemePreference) => call(api.PATCH("/api/v1/me/", { body: { theme } })),
    {
      mutationKey: THEME_MUTATION_KEY,
      invalidate: [ME_KEY],
      onError: () => {
        if (user) setPreference(user.theme);
      },
    },
  );

  const choose = (next: ThemePreference) => {
    if (next === preference) return;
    setPreference(next);
    save.mutate(next);
  };

  return (
    <Card>
      <section aria-labelledby={headingId}>
        <h2 id={headingId} className="section-title">
          Appearance
        </h2>
        <p id={hintId} className="mt-1 text-ink-muted">
          Choose how the tracker looks. Your choice is saved to your account, so it follows you to other
          devices.
        </p>
        <div
          role="radiogroup"
          aria-labelledby={headingId}
          aria-describedby={hintId}
          className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-3"
        >
          {CHOICES.map(({ value, label, icon: Icon, describe }) => (
            <label
              key={value}
              className="flex cursor-pointer items-start gap-3 rounded-lg border border-line-strong bg-surface p-3 hover:bg-surface-hover has-[:checked]:border-brand has-[:checked]:bg-surface-hover"
            >
              <input
                type="radio"
                name="theme"
                value={value}
                checked={preference === value}
                onChange={() => choose(value)}
                className="mt-1 size-4 shrink-0 accent-brand"
              />
              <span className="min-w-0">
                <span className="flex items-center gap-2 font-medium">
                  <Icon className="size-4 shrink-0" aria-hidden />
                  {label}
                  {value === "system" && <span className="text-xs font-normal text-ink-muted">Default</span>}
                </span>
                <span className="mt-0.5 block text-sm text-ink-muted">{describe(systemTheme)}</span>
              </span>
            </label>
          ))}
        </div>
      </section>
    </Card>
  );
}

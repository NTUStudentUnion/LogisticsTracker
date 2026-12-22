import { Monitor, Moon, Sun, type LucideIcon } from "lucide-react";
import { useId } from "react";
import { api, call } from "@/api/client";
import { useApiMutation } from "@/api/hooks";
import { ME_KEY, useAuth } from "@/auth/AuthContext";
import { Card, cn } from "@/components/ui";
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
    describe: (device) => `Matches this device, which is using the ${device} theme.`,
  },
  {
    value: "light",
    label: "Light",
    icon: Sun,
    describe: () => "Dark text on a light background.",
  },
  {
    value: "dark",
    label: "Dark",
    icon: Moon,
    describe: () => "Light text on a dark background.",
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

  const index = CHOICES.findIndex((choice) => choice.value === preference);
  return (
    <Card>
      <section aria-labelledby={headingId} className="space-y-3">
        <h2 id={headingId} className="section-title">
          Appearance
        </h2>
        <div
          role="radiogroup"
          aria-labelledby={headingId}
          aria-describedby={hintId}
          className="relative grid max-w-md grid-cols-3 rounded-lg bg-surface-sunken p-1"
        >
          {/* The chosen one's marker slides to it. It is drawn under the labels and says nothing itself. */}
          <span
            aria-hidden
            className="absolute inset-y-1 left-1 w-[calc((100%-0.5rem)/3)] rounded-md border border-brand bg-surface shadow-card transition-transform duration-300 ease-settle"
            style={{ transform: `translateX(${index * 100}%)` }}
          />
          {CHOICES.map(({ value, label, icon: Icon }) => (
            <label
              key={value}
              className={cn(
                "relative flex cursor-pointer flex-col items-center justify-center gap-1 rounded-md px-1 py-2 font-medium sm:flex-row sm:gap-2 pointer-coarse:min-h-[44px]",
                "has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-focus",
                preference === value ? "text-brand" : "text-ink-muted hover:text-brand",
              )}
            >
              <input
                type="radio"
                name="theme"
                value={value}
                checked={preference === value}
                onChange={() => choose(value)}
                className="sr-only"
              />
              <Icon className="size-4 shrink-0" aria-hidden />
              {label}
            </label>
          ))}
        </div>
        <p id={hintId} className="text-sm text-ink-muted">
          {CHOICES[index]?.describe(systemTheme)} Your choice follows you to your other devices.
        </p>
      </section>
    </Card>
  );
}

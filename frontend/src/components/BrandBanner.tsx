import { cn } from "./ui";

/*
 * The geometry of the banner, in the lockup file's own pixels: the lockup (871 by 324), a gap, a rule,
 * a gap, then "LOGISTICS TRACKER" with its capitals centred on the rule. The words follow the lockup's
 * own "NTU STUDENTS' UNION": Poppins Bold, capitals as tall (63), and the same extra spacing between
 * letters, which `textLength` with `lengthAdjust="spacing"` gives (the glyphs keep their shape). It is
 * the email banner (backend/apps/notifications/assets/make_banner.py, which prints these numbers)
 * without its blue backdrop and margin; keep the two alike.
 */
const LOCKUP = { width: 871, height: 324 };
const RULE = { x: 935, width: 5 };
const TEXT = { x: 1004, baseline: 194, size: 88.7, width: 943 };
const VIEW_WIDTH = TEXT.x + TEXT.width;

/**
 * The union's lockup beside the product's name, as one banner that scales with its width: put the size
 * on `className` (`w-full max-w-sm`). The lockup file is used exactly as supplied, and chosen as `Logo`
 * chooses it for a surface: the colour one on a light card, the white one when the dark theme is on.
 * The rule and the words take the `brand` colour, so they follow the theme. It is one image to a screen
 * reader, named "NTU Students' Union, Logistics Tracker", so it can be a page's heading.
 */
export function BrandBanner({ className }: { className?: string }) {
  return (
    <svg
      viewBox={`0 0 ${VIEW_WIDTH} ${LOCKUP.height}`}
      role="img"
      aria-label="NTU Students' Union, Logistics Tracker"
      className={cn("block h-auto text-brand", className)}
    >
      <image
        href="/brand/ntusu-lockup-1-colour.png"
        width={LOCKUP.width}
        height={LOCKUP.height}
        className="dark:hidden"
      />
      <image
        href="/brand/ntusu-lockup-1-light.png"
        width={LOCKUP.width}
        height={LOCKUP.height}
        className="hidden dark:block"
      />
      <rect x={RULE.x} width={RULE.width} height={LOCKUP.height} fill="currentColor" />
      <text
        x={TEXT.x}
        y={TEXT.baseline}
        fill="currentColor"
        fontFamily="Poppins, sans-serif"
        fontWeight={700}
        fontSize={TEXT.size}
        textLength={TEXT.width}
        lengthAdjust="spacing"
      >
        LOGISTICS TRACKER
      </text>
    </svg>
  );
}

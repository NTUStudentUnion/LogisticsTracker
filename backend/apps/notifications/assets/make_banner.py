"""Draw the banner at the top of every email (`email-banner.png` beside this file).

The NTU Students' Union lockup (the white one, untouched), a white divider, then "LOGISTICS
TRACKER" on one line in capitals, as the university's own co-brand banners are laid out (the owner
chose this from three versions on 15 Dec 2026). The background is transparent (the owner's
request): the email's header cell is the brand blue, and a mail program that darkens it for its
own dark mode shows the white banner on its dark colour instead of a blue box.

The words follow the lockup's own "NTU STUDENTS' UNION" (the owner's instruction): the same face,
Poppins; capitals the same height (63 of the lockup's 324 pixels); the same spacing between letters
(about 3.5 of those pixels more than Poppins' own); and Bold, the nearest weight (measured by the
ink the lockup's lines cover, the lettering sits between Poppins SemiBold and Bold, and Poppins has
no weight in between). It is drawn at three times the size the email shows it, so it stays sharp
on a high-density screen, and the email's `<img>` must say that size divided by three (a test
checks).

The site draws the same banner as an SVG (`frontend/src/components/BrandBanner.tsx`): the numbers
this script prints at the end are that file's constants. Keep the two alike.

Run it from the repository root after `yarn install` in `frontend/` (the font comes from there):

    MSYS_NO_PATHCONV=1 docker run --rm -v "$PWD:/repo" -w /repo logistics-tracker-api \\
        python backend/apps/notifications/assets/make_banner.py

The banner shows the union's proprietary marks: `LICENSE.md` beside it says what may be done
with it.
"""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[4]
LOCKUP = ROOT / "frontend/public/brand/ntusu-lockup-1-light.png"
FONT = ROOT / "frontend/node_modules/@fontsource/poppins/files/poppins-latin-700-normal.woff"
OUT = Path(__file__).with_name("email-banner.png")

CLEAR, WHITE = (0, 0, 0, 0), (255, 255, 255, 255)
TEXT = "LOGISTICS TRACKER"
CAP_HEIGHT = 63  # the lockup's capitals, in its own pixels
TRACKING = 3.5  # added between letters, in the lockup's pixels
PAD, GAP, RULE = 40, 64, 5  # margin on the blue; lockup to rule and rule to words; rule width
SHOWN_HEIGHT, SCALE = 64, 3


def main() -> None:
    lockup = Image.open(LOCKUP).convert("RGBA")
    probe = ImageFont.truetype(str(FONT), 100)
    size = 100 * CAP_HEIGHT / -probe.getbbox("H", anchor="ls")[1]
    font = ImageFont.truetype(str(FONT), size)
    # Each letter is placed where the text up to it ends (so Poppins' kerning is kept), plus the
    # tracking for the letters before it.
    starts = [font.getlength(TEXT[:i]) + i * TRACKING for i in range(len(TEXT))]
    text_width = round(starts[-1] + font.getbbox(TEXT[-1], anchor="ls")[2])

    x_rule = lockup.width + GAP
    x_text = x_rule + RULE + GAP
    view_width = x_text + text_width
    baseline = round((lockup.height - CAP_HEIGHT) / 2 + CAP_HEIGHT)  # capitals centred on the rule

    image = Image.new("RGBA", (view_width + 2 * PAD, lockup.height + 2 * PAD), CLEAR)
    image.alpha_composite(lockup, (PAD, PAD))
    draw = ImageDraw.Draw(image)
    left, top = PAD + x_rule, PAD
    draw.rectangle([left, top, left + RULE - 1, top + lockup.height - 1], fill=WHITE)
    for start, letter in zip(starts, TEXT, strict=True):
        position = (PAD + x_text + start, PAD + baseline)
        draw.text(position, letter, font=font, fill=WHITE, anchor="ls")

    shown = (round(SHOWN_HEIGHT * image.width / image.height), SHOWN_HEIGHT)
    drawn = (shown[0] * SCALE, shown[1] * SCALE)
    # Scaled with premultiplied alpha ("RGBa"), so the soft edges do not pick up the colour of
    # the transparent pixels around them.
    scaled = image.convert("RGBa").resize(drawn, Image.Resampling.LANCZOS).convert("RGBA")
    scaled.save(OUT, optimize=True)
    print(f"{OUT.name}: {drawn[0]} by {drawn[1]}, {OUT.stat().st_size} bytes")
    print(f"the email's <img>: width {shown[0]}, height {shown[1]}")
    print(
        f"BrandBanner.tsx: RULE.x {x_rule}, TEXT.x {x_text}, baseline {baseline}, "
        f"size {size:.1f}, width {text_width}"
    )


if __name__ == "__main__":
    main()

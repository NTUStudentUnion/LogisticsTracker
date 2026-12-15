import { forwardRef, type InputHTMLAttributes } from "react";
import { Input } from "@/components/ui";
import { TELEGRAM_EXAMPLE, shapeTelegramInput } from "@/lib/profile";

type TelegramInputProps = Omit<InputHTMLAttributes<HTMLInputElement>, "value" | "onChange"> & {
  value: string;
  /** Called with what the box now holds, already shaped (see `shapeTelegramInput`). */
  onValueChange: (value: string) => void;
};

/**
 * A box for a Telegram username. It shows the `@` as soon as it has focus, puts it in front of whatever is
 * typed, and does not let a second `@` be typed or pasted. Clicking away from a lone `@` empties the box, so
 * the optional field stays optional. The tidying is only for typing: the form still runs the value through
 * `normaliseTelegram` and `telegramProblem` when it is saved, and the server checks it all again.
 */
export const TelegramInput = forwardRef<HTMLInputElement, TelegramInputProps>(function TelegramInput(
  { value, onValueChange, onFocus, onBlur, ...rest },
  ref,
) {
  /** Rewrites the box and puts the cursor where the person was typing, so a paste in the middle does not jump it. */
  const shape = (input: HTMLInputElement) => {
    const shaped = shapeTelegramInput(input.value, input.selectionStart ?? input.value.length);
    if (shaped.value !== input.value) {
      input.value = shaped.value;
      input.setSelectionRange(shaped.caret, shaped.caret);
    }
    onValueChange(shaped.value);
  };

  return (
    <Input
      ref={ref}
      type="text"
      placeholder={TELEGRAM_EXAMPLE}
      autoComplete="off"
      autoCapitalize="none"
      spellCheck={false}
      {...rest}
      value={value}
      // While an input method (a Chinese or Japanese keyboard, say) is composing, the box is left alone:
      // rewriting it would cancel the composition. It is shaped when the composition ends.
      onChange={(event) =>
        event.nativeEvent instanceof InputEvent && event.nativeEvent.isComposing
          ? onValueChange(event.currentTarget.value)
          : shape(event.currentTarget)
      }
      onCompositionEnd={(event) => shape(event.currentTarget)}
      onFocus={(event) => {
        if (value === "") onValueChange("@");
        onFocus?.(event);
      }}
      onBlur={(event) => {
        if (value === "@") onValueChange("");
        onBlur?.(event);
      }}
    />
  );
});

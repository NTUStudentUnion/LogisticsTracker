import { useRef, useState, type FormEvent } from "react";
import { ApiError, api, call } from "@/api/client";
import { useApiMutation } from "@/api/hooks";
import type { ItemImage } from "@/api/types";
import { Button, ErrorNote, Field, Input, Modal } from "@/components/ui";
import { CAPTION_MAX_LENGTH } from "@/lib/images";

/** Change one photo's caption. Mount it only while open, so it starts from the current caption each time. */
export function CaptionDialog({
  itemId,
  image,
  position,
  onClose,
}: {
  itemId: number;
  image: ItemImage;
  /** Where the photo sits in the set, counting from one, so the dialog can say which photo it is. */
  position: number;
  onClose: () => void;
}) {
  const [caption, setCaption] = useState(image.caption);
  // Focus starts in the field, with its text selected (not on the Close button, which comes first in the
  // dialog), and comes back to it if the save fails, because the Save button the person pressed is
  // disabled while it saves and focus would otherwise be lost to the page behind the dialog. When the
  // dialog closes, focus goes back to the "Edit caption" button that opened it (`useRestoreFocus`).
  const field = useRef<HTMLInputElement>(null);
  const save = useApiMutation(
    () =>
      call(
        api.PATCH("/api/v1/items/{item_id}/images/{image_id}/", {
          params: { path: { item_id: itemId, image_id: image.id } },
          body: { caption },
        }),
      ),
    {
      invalidate: [["item", itemId]],
      toastError: false,
      success: "Caption saved.",
      onSuccess: onClose,
      onError: () => field.current?.focus(),
    },
  );
  const error = save.error instanceof ApiError ? save.error.fields.caption : undefined;

  return (
    <Modal
      open
      onOpenChange={(next) => !next && onClose()}
      initialFocus={field}
      title={`Caption for photo ${position}`}
      description="Shown under the photo and when it is opened large. Leave it empty for no caption."
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" form="caption-form" loading={save.isPending}>
            Save caption
          </Button>
        </>
      }
    >
      <form
        id="caption-form"
        onSubmit={(event: FormEvent) => {
          event.preventDefault();
          save.mutate();
        }}
      >
        <Field label="Caption" hint={`${caption.length} of ${CAPTION_MAX_LENGTH} characters`} error={error}>
          <Input
            ref={field}
            value={caption}
            maxLength={CAPTION_MAX_LENGTH}
            onChange={(event) => setCaption(event.target.value)}
          />
        </Field>
        <ErrorNote error={error ? undefined : save.error} className="mt-4" />
      </form>
    </Modal>
  );
}

import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { ApiError, api, call } from "@/api/client";
import { useApiMutation, useCommittees, useLocations } from "@/api/hooks";
import type { Item } from "@/api/types";
import { CommitteeCombobox } from "@/components/pickers";
import {
  Button,
  Checkbox,
  ErrorNote,
  Field,
  Input,
  Modal,
  Notice,
  Select,
  Textarea,
  useToast,
} from "@/components/ui";
import { NewItemPhotos, type ChosenPhoto } from "./NewItemPhotos";
import { EntryRow } from "./PhotoUploader";
import { usePhotoUploads } from "./usePhotoUploads";

/** Everything an equipment change can make stale. */
export const INVENTORY_KEYS = [["items"], ["item"], ["item-options"], ["dashboard"]];

/**
 * Add a new item (`item` is null) or edit an existing one. Mount it only while it is open.
 *
 * A new item's photos are chosen in the same form. The item is saved first, then the photos are sent one at a
 * time while the dialog shows their progress; it closes when they are all there. If one fails, the item
 * already exists, so the dialog says so and offers to send the failed ones again, never the form.
 */
export function ItemDialog({ item, onClose }: { item: Item | null; onClose: () => void }) {
  const committees = useCommittees();
  const locations = useLocations();
  // A committee that has been switched off stays on the item that belongs to it, but cannot be picked for another.
  const ownerChoices = useMemo(
    () => committees.data?.filter((committee) => committee.is_active || committee.id === item?.owner),
    [committees.data, item?.owner],
  );
  const [fields, setFields] = useState({
    name: item?.name ?? "",
    owner: item ? String(item.owner) : "",
    location: item ? String(item.location) : "",
    owned_qty: String(item?.owned_qty ?? 1),
    damaged_qty: String(item?.damaged_qty ?? 0),
    remarks: item?.remarks ?? "",
    is_active: item?.is_active ?? true,
  });
  const set = <K extends keyof typeof fields>(key: K, value: (typeof fields)[K]) =>
    setFields({ ...fields, [key]: value });

  const toast = useToast();
  const [photos, setPhotos] = useState<ChosenPhoto[]>([]);
  /** The item just added, while its photos are still to be sent. */
  const [added, setAdded] = useState<Item | null>(null);
  const uploads = usePhotoUploads(added?.id ?? 0, 0);
  const sending = useRef(false);
  useEffect(() => {
    if (!added || sending.current) return;
    sending.current = true;
    uploads.add(photos.map((photo) => photo.file));
  });
  const busy =
    added !== null &&
    (uploads.entries.length === 0 ||
      uploads.entries.some((entry) => entry.status === "waiting" || entry.status === "uploading"));
  const allSent = uploads.entries.length > 0 && uploads.entries.every((entry) => entry.status === "done");
  // Said once the dialog is going: a toast over an open dialog can cover its buttons on a phone.
  useEffect(() => {
    if (!allSent) return;
    toast.success("Item added.");
    onClose();
  }, [allSent, onClose, toast]);

  const save = useApiMutation(
    () => {
      const body = {
        name: fields.name,
        owner: Number(fields.owner),
        location: Number(fields.location),
        owned_qty: Number(fields.owned_qty),
        damaged_qty: Number(fields.damaged_qty),
        remarks: fields.remarks,
        is_active: fields.is_active,
      };
      return item
        ? call(api.PATCH("/api/v1/items/{id}/", { params: { path: { id: item.id } }, body }))
        : call(api.POST("/api/v1/items/", { body }));
    },
    {
      invalidate: INVENTORY_KEYS,
      toastError: false,
      onSuccess: (saved) => {
        if (!item && photos.length > 0) return setAdded(saved);
        toast.success(item ? "Item updated." : "Item added.");
        onClose();
      },
    },
  );
  const fieldError = (name: string) => (save.error instanceof ApiError ? save.error.fields[name] : undefined);

  if (added) {
    return (
      <Modal
        wide
        open
        // Closing now would leave the photos not yet sent behind without a word.
        onOpenChange={(next) => !next && !busy && onClose()}
        closeOnOutsideClick={false}
        title="Add equipment"
        footer={
          busy ? (
            <Button loading>Adding photos</Button>
          ) : (
            <>
              <Button variant="secondary" onClick={onClose}>
                Close
              </Button>
              <Button onClick={uploads.retry}>Try again</Button>
            </>
          )
        }
      >
        {busy || allSent ? (
          <p>{added.name} is added. Its photos are going up.</p>
        ) : (
          <Notice tone="warning" role="alert">
            {added.name} is added, but not all of its photos. Try again, or add them later on its page.
          </Notice>
        )}
        <ul aria-label="Uploads" className="space-y-2">
          {uploads.entries.map((entry) => (
            <EntryRow key={entry.id} entry={entry} />
          ))}
        </ul>
        <p role="status" className="sr-only">
          {uploads.announcement}
        </p>
      </Modal>
    );
  }

  return (
    <Modal
      wide
      open
      onOpenChange={(next) => !next && onClose()}
      title={item ? `Edit ${item.name}` : "Add equipment"}
      description={
        item && (item.on_loan > 0 || item.reserved > 0)
          ? `${item.on_loan} out on loan and ${item.reserved} reserved, so the owned count cannot go below what is committed.`
          : undefined
      }
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" form="item-form" loading={save.isPending}>
            {item ? "Save changes" : "Add item"}
          </Button>
        </>
      }
    >
      <form
        id="item-form"
        className="space-y-4"
        onSubmit={(event: FormEvent) => {
          event.preventDefault();
          save.mutate();
        }}
      >
        <Field label="Name" required error={fieldError("name")}>
          <Input
            value={fields.name}
            onChange={(event) => set("name", event.target.value)}
            required
            maxLength={120}
          />
        </Field>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <Field label="Belongs to" required error={fieldError("owner")}>
            <CommitteeCombobox
              committees={ownerChoices}
              value={fields.owner}
              onChange={(owner) => set("owner", owner)}
              placeholder="Choose a committee"
              required
            />
          </Field>
          <Field label="Kept in" required error={fieldError("location")}>
            <Select
              value={fields.location}
              onChange={(event) => set("location", event.target.value)}
              required
            >
              <option value="">Choose a location…</option>
              {locations.data
                ?.filter((location) => location.is_active || location.id === item?.location)
                .map((location) => (
                  <option key={location.id} value={location.id}>
                    {location.name}
                  </option>
                ))}
            </Select>
          </Field>
          <Field label="How many we own" required error={fieldError("owned_qty")}>
            <Input
              type="number"
              min={0}
              value={fields.owned_qty}
              onChange={(event) => set("owned_qty", event.target.value)}
              required
            />
          </Field>
          <Field
            label="How many are damaged"
            hint="Damaged items cannot be lent."
            error={fieldError("damaged_qty")}
          >
            <Input
              type="number"
              min={0}
              value={fields.damaged_qty}
              onChange={(event) => set("damaged_qty", event.target.value)}
            />
          </Field>
        </div>
        <Field label="Remarks" error={fieldError("remarks")}>
          <Textarea
            value={fields.remarks}
            onChange={(event) => set("remarks", event.target.value)}
            rows={2}
          />
        </Field>
        {!item && <NewItemPhotos photos={photos} onChange={setPhotos} />}
        {item && (
          <Checkbox
            label="Available to borrow"
            description="Untick to retire an item. It stays on past loans but cannot be requested."
            checked={fields.is_active}
            onChange={(event) => set("is_active", event.target.checked)}
          />
        )}
        <ErrorNote error={save.error} />
      </form>
    </Modal>
  );
}

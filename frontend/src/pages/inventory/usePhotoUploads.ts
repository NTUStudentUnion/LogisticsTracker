import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { errorMessage, postForm } from "@/api/client";
import type { ItemImage } from "@/api/types";
import { MAX_IMAGES_PER_ITEM, planUploads } from "@/lib/images";

export type UploadStatus = "waiting" | "uploading" | "done" | "error";

/** One chosen file, as the upload list shows it. */
export interface UploadEntry {
  id: number;
  name: string;
  size: number;
  status: UploadStatus;
  /** Why it failed (for `error`). */
  message?: string;
}

/** How long a finished upload stays in the list before it tidies itself away. */
const DONE_VISIBLE_MS = 4000;

const isActive = (entry: UploadEntry) => entry.status === "waiting" || entry.status === "uploading";

/**
 * The upload queue for one item's photos. Files are checked in the browser first (type, size, how many
 * more fit) and the ones that pass are sent one at a time, in the order they were chosen, so photos land
 * in that order and the server never has to lock the item for two uploads at once. Each file has its own
 * status and error. The queue stops if the page is left; the upload already in flight finishes.
 *
 * `announcement` is the latest thing worth saying out loud, for a screen-reader live region.
 */
export function usePhotoUploads(itemId: number, photoCount: number) {
  const queryClient = useQueryClient();
  const [entries, setEntries] = useState<UploadEntry[]>([]);
  const [announcement, setAnnouncement] = useState("");
  const queue = useRef<{ id: number; file: File }[]>([]);
  const running = useRef(false);
  const mounted = useRef(true);
  const nextId = useRef(1);
  const timers = useRef(new Set<number>());

  useEffect(() => {
    mounted.current = true;
    const pending = timers.current;
    return () => {
      mounted.current = false;
      queue.current = [];
      pending.forEach((timer) => window.clearTimeout(timer));
      pending.clear();
    };
  }, []);

  const patch = (id: number, change: Partial<UploadEntry>) =>
    setEntries((current) => current.map((entry) => (entry.id === id ? { ...entry, ...change } : entry)));
  const remove = (id: number) => setEntries((current) => current.filter((entry) => entry.id !== id));

  const run = async () => {
    if (running.current) return;
    running.current = true;
    try {
      for (let job = queue.current.shift(); job && mounted.current; job = queue.current.shift()) {
        const { id, file } = job;
        patch(id, { status: "uploading" });
        setAnnouncement(`Uploading ${file.name}.`);
        try {
          const body = new FormData();
          body.append("file", file);
          await postForm<ItemImage>(`/api/v1/items/${itemId}/images/`, body);
          // Wait for the page's data to catch up, so the new photo is there when this row says "Added"
          // and the number of free places is right for the next batch.
          await Promise.all([
            queryClient.invalidateQueries({ queryKey: ["item", itemId] }),
            queryClient.invalidateQueries({ queryKey: ["items"] }),
          ]);
          patch(id, { status: "done" });
          setAnnouncement(`${file.name} added.`);
          const timer = window.setTimeout(() => {
            timers.current.delete(timer);
            remove(id);
          }, DONE_VISIBLE_MS);
          timers.current.add(timer);
        } catch (error) {
          const message = errorMessage(error);
          patch(id, { status: "error", message });
          setAnnouncement(`${file.name} could not be added. ${message}`);
          // A "full" or "changed" answer means the page's count is out of date.
          void queryClient.invalidateQueries({ queryKey: ["item", itemId] });
        }
      }
    } finally {
      running.current = false;
    }
  };

  /** Check the chosen files and queue the ones that pass. Those that do not are listed with the reason. */
  const add = (files: File[]) => {
    if (files.length === 0) return;
    const { accepted, rejected } = planUploads(files, photoCount + entries.filter(isActive).length);
    const make = (file: File, extra: Partial<UploadEntry>): UploadEntry => ({
      id: nextId.current++,
      name: file.name,
      size: file.size,
      status: "waiting",
      ...extra,
    });
    const rejectedEntries = rejected.map(({ file, reason }) =>
      make(file, { status: "error", message: reason }),
    );
    const acceptedEntries = accepted.map((file) => make(file, {}));
    setEntries((current) => [...current, ...acceptedEntries, ...rejectedEntries]);
    queue.current.push(...acceptedEntries.map((entry, index) => ({ id: entry.id, file: accepted[index]! })));

    if (rejected.length > 0) {
      setAnnouncement(
        accepted.length > 0
          ? `${accepted.length} of ${files.length} photos will be added. ${rejected.length} could not be.`
          : files.length === 1
            ? "The file could not be added."
            : `None of the ${files.length} files could be added.`,
      );
    } else {
      setAnnouncement(`Adding ${accepted.length === 1 ? "1 photo" : `${accepted.length} photos`}.`);
    }
    void run();
  };

  const finished = entries.filter((entry) => !isActive(entry));

  return {
    entries,
    announcement,
    add,
    dismiss: remove,
    clearFinished: () => setEntries((current) => current.filter(isActive)),
    hasFinished: finished.length > 0,
    /** How many more photos fit, counting the ones still waiting to upload. */
    remaining: Math.max(0, MAX_IMAGES_PER_ITEM - photoCount - entries.filter(isActive).length),
  };
}

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { errorMessage, postForm } from "@/api/client";
import type { ItemImage } from "@/api/types";
import {
  MAX_IMAGES_PER_ITEM,
  batchAnnouncement,
  createAnnouncer,
  planUploads,
  uploadFailedAnnouncement,
  uploadPercent,
  uploadedAnnouncement,
  uploadingAnnouncement,
} from "@/lib/images";

export type UploadStatus = "waiting" | "uploading" | "done" | "error";

/** One chosen file, as the upload list shows it. */
export interface UploadEntry {
  id: number;
  name: string;
  size: number;
  status: UploadStatus;
  /** How much of it has been sent, 0 to 100, while it uploads; undefined until the browser says. */
  progress?: number;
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
 * `announcement` is the latest thing worth saying out loud, for a screen-reader live region. What is
 * said in one go is joined (see `createAnnouncer`), so the summary of a batch is not lost to the
 * "Uploading ..." that follows it in the same breath, nor "a.jpg added." to the next file's.
 */
export function usePhotoUploads(itemId: number, photoCount: number) {
  const queryClient = useQueryClient();
  const [entries, setEntries] = useState<UploadEntry[]>([]);
  const [announcement, setAnnouncement] = useState("");
  const [announce] = useState(() => createAnnouncer(setAnnouncement));
  const queue = useRef<{ id: number; file: File }[]>([]);
  /** The file behind each row not yet uploaded, so that one which failed can be sent again. */
  const files = useRef(new Map<number, File>());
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
        announce(uploadingAnnouncement(file.name));
        try {
          const body = new FormData();
          body.append("file", file);
          // The browser reports progress many times a second; the row only needs to change when the
          // whole percent does. It is never said aloud: only the start and the end are (see `announce`).
          let shown: number | undefined;
          await postForm<ItemImage>(`/api/v1/items/${itemId}/images/`, body, {
            onProgress: ({ loaded, total }) => {
              const percent = uploadPercent(loaded, total);
              if (percent === shown) return;
              shown = percent;
              patch(id, { progress: percent });
            },
          });
          // Wait for the page's data to catch up, so the new photo is there when this row says "Added"
          // and the number of free places is right for the next batch.
          await Promise.all([
            queryClient.invalidateQueries({ queryKey: ["item", itemId] }),
            queryClient.invalidateQueries({ queryKey: ["items"] }),
          ]);
          files.current.delete(id);
          patch(id, { status: "done" });
          announce(uploadedAnnouncement(file.name));
          const timer = window.setTimeout(() => {
            timers.current.delete(timer);
            remove(id);
          }, DONE_VISIBLE_MS);
          timers.current.add(timer);
        } catch (error) {
          const message = errorMessage(error);
          patch(id, { status: "error", message });
          announce(uploadFailedAnnouncement(file.name, message));
          // A "full" or "changed" answer means the page's count is out of date.
          void queryClient.invalidateQueries({ queryKey: ["item", itemId] });
        }
      }
    } finally {
      running.current = false;
    }
  };

  /** Check the chosen files and queue the ones that pass. Those that do not are listed with the reason. */
  const add = (chosen: File[]) => {
    if (chosen.length === 0) return;
    const plan = planUploads(chosen, photoCount + entries.filter(isActive).length);
    const { accepted, rejected } = plan;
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
    const jobs = acceptedEntries.map((entry, index) => ({ id: entry.id, file: accepted[index]! }));
    jobs.forEach(({ id, file }) => files.current.set(id, file));
    queue.current.push(...jobs);

    // `run` starts the first upload (and announces it) before this returns, so the two are joined.
    announce(batchAnnouncement(plan));
    void run();
  };

  /** Send the uploads that failed again. Files refused before being sent are not among them. */
  const retry = () => {
    const failed = entries.flatMap((entry) => {
      const file = entry.status === "error" ? files.current.get(entry.id) : undefined;
      return file ? [{ id: entry.id, file }] : [];
    });
    if (failed.length === 0) return;
    failed.forEach(({ id }) => patch(id, { status: "waiting", message: undefined, progress: undefined }));
    queue.current.push(...failed);
    void run();
  };

  const finished = entries.filter((entry) => !isActive(entry));

  return {
    entries,
    announcement,
    add,
    retry,
    dismiss: remove,
    clearFinished: () => setEntries((current) => current.filter(isActive)),
    hasFinished: finished.length > 0,
    /** How many more photos fit, counting the ones still waiting to upload. */
    remaining: Math.max(0, MAX_IMAGES_PER_ITEM - photoCount - entries.filter(isActive).length),
  };
}

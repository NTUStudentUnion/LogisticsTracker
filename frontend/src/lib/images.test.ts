import { describe, expect, it } from "vitest";
import {
  ACCEPT_ATTRIBUTE,
  MAX_IMAGES_PER_ITEM,
  MAX_UPLOAD_BYTES,
  batchAnnouncement,
  canMove,
  chosenAnnouncement,
  coarsePercent,
  createAnnouncer,
  formatFileSize,
  lightboxStep,
  moveAnnouncement,
  moveId,
  photoAlt,
  photoProblem,
  planUploads,
  uploadFailedAnnouncement,
  uploadPercent,
  uploadProgressText,
  uploadedAnnouncement,
  uploadingAnnouncement,
} from "./images";

const photo = (name: string, size = 1_000_000, type = "image/jpeg") => ({ name, type, size });

describe("formatFileSize", () => {
  it("uses bytes, KB and MB with one decimal at most", () => {
    expect(formatFileSize(0)).toBe("0 bytes");
    expect(formatFileSize(1)).toBe("1 byte");
    expect(formatFileSize(850 * 1024)).toBe("850 KB");
    expect(formatFileSize(2.44 * 1024 * 1024)).toBe("2.4 MB");
    expect(formatFileSize(MAX_UPLOAD_BYTES)).toBe("10 MB");
  });
});

describe("photoProblem", () => {
  it("accepts JPEG, PNG and WebP", () => {
    expect(photoProblem(photo("a.jpg"))).toBeNull();
    expect(photoProblem(photo("a.png", 10, "image/png"))).toBeNull();
    expect(photoProblem(photo("a.webp", 10, "image/webp"))).toBeNull();
  });

  it("refuses other types, however the file is named", () => {
    const only = "Only JPEG, PNG or WebP photos can be added.";
    expect(photoProblem(photo("logo.svg", 10, "image/svg+xml"))).toBe(only);
    expect(photoProblem(photo("move.gif", 10, "image/gif"))).toBe(only);
    expect(photoProblem(photo("notes.jpg", 10, "text/plain"))).toBe(only);
    expect(photoProblem(photo("notes.pdf", 10, "application/pdf"))).toBe(only);
  });

  it("explains HEIC separately, because iPhones produce it", () => {
    expect(photoProblem(photo("IMG_1.heic", 10, "image/heic"))).toMatch(/HEIC/);
    expect(photoProblem(photo("IMG_1.HEIC", 10, ""))).toMatch(/HEIC/);
  });

  it("falls back to the extension when the browser reports no type", () => {
    expect(photoProblem(photo("a.JPG", 10, ""))).toBeNull();
    expect(photoProblem(photo("a.jpeg", 10, ""))).toBeNull();
    expect(photoProblem(photo("a.gif", 10, ""))).not.toBeNull();
    expect(photoProblem(photo("a", 10, ""))).not.toBeNull();
  });

  it("limits the size to 10 MB, inclusive", () => {
    expect(photoProblem(photo("a.jpg", MAX_UPLOAD_BYTES))).toBeNull();
    expect(photoProblem(photo("a.jpg", MAX_UPLOAD_BYTES + 1))).toBe(
      "The file is 10 MB. Photos can be up to 10 MB each.",
    );
    expect(photoProblem(photo("a.jpg", 12.34 * 1024 * 1024))).toBe(
      "The file is 12.3 MB. Photos can be up to 10 MB each.",
    );
  });

  it("refuses an empty file", () => {
    expect(photoProblem(photo("a.jpg", 0))).toBe("The file is empty.");
  });
});

describe("planUploads", () => {
  it("accepts everything that is valid and fits", () => {
    const files = [photo("a.jpg"), photo("b.jpg")];
    const plan = planUploads(files, 0);
    expect(plan.accepted).toEqual(files);
    expect(plan.rejected).toEqual([]);
  });

  it("keeps the earliest files when there is not room for all of them", () => {
    const files = ["a", "b", "c", "d"].map((name) => photo(`${name}.jpg`));
    const plan = planUploads(files, MAX_IMAGES_PER_ITEM - 2);
    expect(plan.accepted.map((file) => file.name)).toEqual(["a.jpg", "b.jpg"]);
    expect(plan.rejected.map((entry) => entry.file.name)).toEqual(["c.jpg", "d.jpg"]);
    expect(plan.rejected.map((entry) => entry.cause)).toEqual(["no_room", "no_room"]);
    expect(plan.free).toBe(2);
    expect(plan.chosen).toBe(4);
  });

  it("tells a file that did not fit how many were chosen, how many places there were and what to do", () => {
    const files = ["a", "b", "c", "d"].map((name) => photo(`${name}.jpg`));
    const plan = planUploads(files, MAX_IMAGES_PER_ITEM - 2);
    expect(plan.rejected[0]?.reason).toBe(
      "Skipped: you chose 4 files but this item had only 2 free places. " +
        "Photos are added in the order chosen, so this one did not fit. " +
        "Delete a photo to make room, then add this one again.",
    );
    expect(planUploads(files, MAX_IMAGES_PER_ITEM - 1).rejected[0]?.reason).toMatch(/only 1 free place\. /);
  });

  it("accepts nothing when the item is full, and says so without counting places", () => {
    const plan = planUploads([photo("a.jpg")], MAX_IMAGES_PER_ITEM);
    expect(plan.accepted).toEqual([]);
    expect(plan.rejected).toHaveLength(1);
    expect(plan.free).toBe(0);
    expect(plan.rejected[0]?.reason).toBe(
      "Skipped: this item has no free places left (an item can have at most 8 photos). " +
        "Delete a photo to make room, then add this one again.",
    );
  });

  it("never reports a negative number of free places", () => {
    expect(planUploads([photo("a.jpg")], MAX_IMAGES_PER_ITEM + 3).free).toBe(0);
  });

  it("marks files that are not usable photos apart from files that did not fit", () => {
    const plan = planUploads(
      [photo("a.gif", 10, "image/gif"), photo("b.jpg"), photo("c.jpg")],
      MAX_IMAGES_PER_ITEM - 1,
    );
    expect(plan.rejected.map((entry) => [entry.file.name, entry.cause])).toEqual([
      ["a.gif", "unsuitable"],
      ["c.jpg", "no_room"],
    ]);
  });

  it("does not spend a slot on a file that is refused anyway", () => {
    const files = [photo("a.gif", 10, "image/gif"), photo("b.jpg"), photo("c.jpg")];
    const plan = planUploads(files, MAX_IMAGES_PER_ITEM - 2);
    expect(plan.accepted.map((file) => file.name)).toEqual(["b.jpg", "c.jpg"]);
    expect(plan.rejected.map((entry) => entry.file.name)).toEqual(["a.gif"]);
  });

  it("gives each refused file its own reason", () => {
    const plan = planUploads(
      [photo("big.jpg", MAX_UPLOAD_BYTES + 1), photo("a.svg", 10, "image/svg+xml")],
      0,
    );
    expect(plan.rejected.map((entry) => entry.reason)).toEqual([
      "The file is 10 MB. Photos can be up to 10 MB each.",
      "Only JPEG, PNG or WebP photos can be added.",
    ]);
  });
});

describe("moveId", () => {
  const ids = [10, 20, 30];

  it("swaps a photo with its neighbour", () => {
    expect(moveId(ids, 20, -1)).toEqual([20, 10, 30]);
    expect(moveId(ids, 20, 1)).toEqual([10, 30, 20]);
  });

  it("makes the cover by moving a photo to the front", () => {
    expect(moveId(moveId(ids, 30, -1), 30, -1)).toEqual([30, 10, 20]);
  });

  it("leaves the order alone at either end, or for an unknown id", () => {
    expect(moveId(ids, 10, -1)).toEqual(ids);
    expect(moveId(ids, 30, 1)).toEqual(ids);
    expect(moveId(ids, 99, 1)).toEqual(ids);
  });

  it("never changes the array it was given", () => {
    const original = [1, 2, 3];
    const moved = moveId(original, 1, 1);
    expect(original).toEqual([1, 2, 3]);
    expect(moved).not.toBe(original);
  });
});

describe("canMove", () => {
  it("is false at the ends and for an unknown id", () => {
    const ids = [10, 20, 30];
    expect(canMove(ids, 10, -1)).toBe(false);
    expect(canMove(ids, 10, 1)).toBe(true);
    expect(canMove(ids, 30, 1)).toBe(false);
    expect(canMove(ids, 30, -1)).toBe(true);
    expect(canMove(ids, 99, 1)).toBe(false);
    expect(canMove([10], 10, 1)).toBe(false);
  });
});

describe("photoAlt", () => {
  it("names the item and the place in the set, counting from one", () => {
    expect(photoAlt("Folding table", 0, 3)).toBe("Folding table, photo 1 of 3");
    expect(photoAlt("Folding table", 2, 3)).toBe("Folding table, photo 3 of 3");
  });
});

describe("lightboxStep", () => {
  const press = (
    key: string,
    held: Partial<Record<"altKey" | "ctrlKey" | "metaKey" | "shiftKey", boolean>> = {},
  ) => lightboxStep({ key, altKey: false, ctrlKey: false, metaKey: false, shiftKey: false, ...held });

  it("moves earlier on the left arrow and later on the right arrow", () => {
    expect(press("ArrowLeft")).toBe(-1);
    expect(press("ArrowRight")).toBe(1);
  });

  it("leaves every other key alone", () => {
    for (const key of ["ArrowUp", "ArrowDown", "Home", "End", "Tab", "Enter", " ", "a", "Escape"]) {
      expect(press(key)).toBe(0);
    }
  });

  // Alt+Left and Alt+Right are Back and Forward in the browser, Ctrl+Left moves by word, Shift+Arrow
  // selects, and Meta+Arrow is Back and Forward on a Mac: none may be swallowed.
  it.each(["altKey", "ctrlKey", "metaKey", "shiftKey"] as const)(
    "ignores an arrow key pressed with %s",
    (modifier) => {
      expect(press("ArrowLeft", { [modifier]: true })).toBe(0);
      expect(press("ArrowRight", { [modifier]: true })).toBe(0);
    },
  );

  it("ignores any combination of modifiers", () => {
    expect(press("ArrowRight", { altKey: true, shiftKey: true })).toBe(0);
  });
});

describe("ACCEPT_ATTRIBUTE", () => {
  it("lists the three types and their extensions, and nothing else", () => {
    const parts = ACCEPT_ATTRIBUTE.split(",");
    expect(parts).toEqual(
      expect.arrayContaining(["image/jpeg", "image/png", "image/webp", ".jpg", ".jpeg", ".png", ".webp"]),
    );
    expect(parts.join(",")).not.toMatch(/svg|gif|heic/);
  });
});

describe("batchAnnouncement", () => {
  const files = (count: number, name = "p") =>
    Array.from({ length: count }, (_, index) => photo(`${name}${index}.jpg`));
  const gif = (name: string) => photo(name, 10, "image/gif");
  const say = (batch: ReturnType<typeof photo>[], used = 0) => batchAnnouncement(planUploads(batch, used));

  it("says how many photos are going when nothing was refused", () => {
    expect(say(files(1))).toBe("Adding 1 photo.");
    expect(say(files(3))).toBe("Adding 3 photos.");
  });

  it("says how many fit, how many did not, and what to do, when the item has too little room", () => {
    expect(say(files(5), MAX_IMAGES_PER_ITEM - 2)).toBe(
      "You chose 5 files but this item has only 2 free places. Adding 2 photos, in the order chosen. " +
        "3 more photos did not fit. Delete a photo to make room for them.",
    );
  });

  it("uses the singular for one free place and one photo left over", () => {
    expect(say(files(2), MAX_IMAGES_PER_ITEM - 1)).toBe(
      "You chose 2 files but this item has only 1 free place. Adding 1 photo, in the order chosen. " +
        "1 more photo did not fit. Delete a photo to make room for it.",
    );
  });

  it("says so plainly when the item is already full", () => {
    expect(say(files(3), MAX_IMAGES_PER_ITEM)).toBe(
      "This item has no free places left. Nothing was added. Delete a photo to make room for them.",
    );
    expect(say(files(1), MAX_IMAGES_PER_ITEM)).toBe(
      "This item has no free places left. Nothing was added. Delete a photo to make room for it.",
    );
  });

  it("says how many files are not usable photos, and where to find out why", () => {
    expect(say([...files(2), gif("a.gif"), gif("b.gif"), gif("c.gif")])).toBe(
      "Adding 2 photos. 3 files cannot be added. The Uploads list says why.",
    );
    expect(say([...files(1), gif("a.gif")])).toBe(
      "Adding 1 photo. 1 file cannot be added. The Uploads list says why.",
    );
  });

  it("says so when none can be added, in the singular or plural", () => {
    expect(say([gif("a.gif")])).toBe("The file could not be added. The Uploads list says why.");
    expect(say([gif("a.gif"), gif("b.gif"), gif("c.gif"), gif("d.gif")])).toBe(
      "None of the 4 files could be added. The Uploads list says why.",
    );
  });

  it("keeps the two problems apart when a batch has both", () => {
    expect(say([gif("a.gif"), ...files(3)], MAX_IMAGES_PER_ITEM - 1)).toBe(
      "You chose 4 files but this item has only 1 free place. Adding 1 photo, in the order chosen. " +
        "2 more photos did not fit. Delete a photo to make room for them. " +
        "1 file cannot be added. The Uploads list says why.",
    );
  });
});

describe("uploadPercent", () => {
  it("is the whole percent that has been sent", () => {
    expect(uploadPercent(0, 1000)).toBe(0);
    expect(uploadPercent(250, 1000)).toBe(25);
    expect(uploadPercent(500, 1000)).toBe(50);
    expect(uploadPercent(1000, 1000)).toBe(100);
  });

  it("rounds down, so 100 means every byte has gone", () => {
    expect(uploadPercent(999, 1000)).toBe(99);
    expect(uploadPercent(9999, 10000)).toBe(99);
    expect(uploadPercent(1, 1000)).toBe(0);
  });

  it("stays between 0 and 100 whatever the browser reports", () => {
    expect(uploadPercent(1200, 1000)).toBe(100);
    expect(uploadPercent(-5, 1000)).toBe(0);
  });

  it("counts an unknown size as nothing sent", () => {
    expect(uploadPercent(10, 0)).toBe(0);
    expect(uploadPercent(10, Number.NaN)).toBe(0);
    expect(uploadPercent(Number.NaN, 10)).toBe(0);
    expect(uploadPercent(10, Number.POSITIVE_INFINITY)).toBe(0);
  });
});

describe("coarsePercent", () => {
  it("moves in steps of ten by default, so a screen reader is not told every per cent", () => {
    expect(coarsePercent(0)).toBe(0);
    expect(coarsePercent(9)).toBe(0);
    expect(coarsePercent(10)).toBe(10);
    expect(coarsePercent(57)).toBe(50);
    expect(coarsePercent(99)).toBe(90);
    expect(coarsePercent(100)).toBe(100);
  });

  it("changes only once every ten per cent over a whole upload", () => {
    const seen = new Set<number>();
    for (let percent = 0; percent <= 100; percent += 1) seen.add(coarsePercent(percent));
    expect([...seen]).toEqual([0, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100]);
  });

  it("takes another step, and never goes outside 0 to 100", () => {
    expect(coarsePercent(57, 25)).toBe(50);
    expect(coarsePercent(150)).toBe(100);
    expect(coarsePercent(-4)).toBe(0);
  });
});

describe("uploadProgressText", () => {
  it("shows the per cent while the file is being sent", () => {
    expect(uploadProgressText(0)).toBe("Uploading 0%");
    expect(uploadProgressText(42)).toBe("Uploading 42%");
    expect(uploadProgressText(99)).toBe("Uploading 99%");
  });

  it("says the server is working once every byte has gone", () => {
    expect(uploadProgressText(100)).toBe("Processing the photo");
  });

  it("says only that it is uploading until the browser has reported anything", () => {
    expect(uploadProgressText(undefined)).toBe("Uploading");
  });
});

describe("the upload announcements", () => {
  it("name the file", () => {
    expect(uploadingAnnouncement("a.jpg")).toBe("Uploading a.jpg.");
    expect(uploadedAnnouncement("a.jpg")).toBe("a.jpg added.");
    expect(uploadFailedAnnouncement("a.jpg", "That file is too big.")).toBe(
      "a.jpg could not be added. That file is too big.",
    );
  });
});

describe("createAnnouncer", () => {
  /** A scheduler the test drives by hand: `endRun()` is the end of one synchronous run. */
  const manual = () => {
    const delivered: string[] = [];
    let flush: (() => void) | null = null;
    const announce = createAnnouncer(
      (message) => delivered.push(message),
      (callback) => {
        flush = callback;
      },
    );
    const endRun = () => {
      const callback = flush;
      flush = null;
      callback?.();
    };
    return { announce, endRun, delivered };
  };

  it("delivers nothing until the run has ended", () => {
    const { announce, delivered } = manual();
    announce("One.");
    expect(delivered).toEqual([]);
  });

  it("joins what is said in one run, in order, so none of it is lost", () => {
    const { announce, endRun, delivered } = manual();
    announce("One.");
    announce("Two.");
    announce("Three.");
    endRun();
    expect(delivered).toEqual(["One. Two. Three."]);
  });

  it("delivers a later run on its own, without repeating the earlier one", () => {
    const { announce, endRun, delivered } = manual();
    announce("One.");
    endRun();
    announce("Two.");
    endRun();
    expect(delivered).toEqual(["One.", "Two."]);
  });

  it("asks to be flushed once per run, however many messages there are", () => {
    let scheduled = 0;
    const announce = createAnnouncer(
      () => {},
      () => {
        scheduled += 1;
      },
    );
    announce("One.");
    announce("Two.");
    announce("Three.");
    expect(scheduled).toBe(1);
  });

  it("ends a run at the end of the current microtask by default", async () => {
    const delivered: string[] = [];
    const announce = createAnnouncer((message) => delivered.push(message));
    announce("One.");
    announce("Two.");
    expect(delivered).toEqual([]);
    await Promise.resolve();
    expect(delivered).toEqual(["One. Two."]);
  });

  // The calls usePhotoUploads makes: it sets the batch summary and then, in the same run, starts the
  // first upload. Before they were joined, only "Uploading a.jpg." was ever heard.
  it("keeps the summary of a partly refused batch when the first upload starts", () => {
    const { announce, endRun, delivered } = manual();
    const files = ["a", "b", "c", "d", "e"].map((name) => photo(`${name}.jpg`));
    const plan = planUploads(files, MAX_IMAGES_PER_ITEM - 3);
    announce(batchAnnouncement(plan));
    announce(uploadingAnnouncement(plan.accepted[0]!.name));
    endRun();
    expect(delivered).toEqual([
      "You chose 5 files but this item has only 3 free places. Adding 3 photos, in the order chosen. " +
        "2 more photos did not fit. Delete a photo to make room for them. Uploading a.jpg.",
    ]);
  });

  it("keeps a file's result when the next file starts in the same breath", () => {
    const { announce, endRun, delivered } = manual();
    // a.jpg finished and the loop moves straight on to b.jpg, with no wait in between...
    announce(uploadedAnnouncement("a.jpg"));
    announce(uploadingAnnouncement("b.jpg"));
    endRun();
    // ...and so does a refusal, which has no row in a live region of its own.
    announce(uploadFailedAnnouncement("b.jpg", "That image could not be read."));
    announce(uploadingAnnouncement("c.jpg"));
    endRun();
    expect(delivered).toEqual([
      "a.jpg added. Uploading b.jpg.",
      "b.jpg could not be added. That image could not be read. Uploading c.jpg.",
    ]);
  });
});

describe("moveAnnouncement", () => {
  it("gives the new place, and says when the photo became the cover", () => {
    expect(moveAnnouncement(1, 3, 6)).toBe("Photo moved later. It is now photo 3 of 6.");
    expect(moveAnnouncement(-1, 2, 6)).toBe("Photo moved earlier. It is now photo 2 of 6.");
    expect(moveAnnouncement(-1, 1, 6)).toBe("Photo moved earlier. It is now photo 1 of 6, the cover.");
  });
});

describe("choosing photos for a new item", () => {
  it("says how many are chosen", () => {
    expect(chosenAnnouncement(0, 0)).toBe("No photos chosen.");
    expect(chosenAnnouncement(1, 0)).toBe("1 photo chosen.");
    expect(chosenAnnouncement(3, 0)).toBe("3 photos chosen.");
  });

  it("says when files were left out", () => {
    expect(chosenAnnouncement(8, 2)).toBe("8 photos chosen. 2 files not added: the list says why.");
    expect(chosenAnnouncement(0, 1)).toBe("No photos chosen. 1 file not added: the list says why.");
  });
});

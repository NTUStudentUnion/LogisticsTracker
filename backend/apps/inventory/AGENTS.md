# Inventory app (`backend/apps/inventory`)

Equipment photos. The conventions every backend app follows are in `backend/AGENTS.md`; what the photo screens look like is in `frontend/AGENTS.md`.

## Equipment photos (`apps/inventory`)

| File | Role |
|---|---|
| `images.py` | The limits (`MAX_IMAGES_PER_ITEM = 8`, 10 MB, 40 megapixels, `FULL_EDGE` 2048, `THUMB_EDGE` 400) and `process_upload(bytes)`, the whole pipeline. No Django models in it. |
| `media.py` | The thin storage layer over `storages["default"]`: server-generated keys, `save`, `open_for_reading`, `delete`. |
| `services.py` | `add_image`, `set_caption`, `delete_image`, `reorder_images`: locking, limit, positions, audit. |
| `signals.py` | `post_delete` on `ItemImage` removes its files once the deleting transaction commits. |
| `api.py` | `ItemImageViewSet` (nested under `items/{item_id}/images/`), plus `cover` and `image_count` on item payloads. |
| `management/commands/prune_item_images.py` | Deletes stray files that no row refers to (see below). |

**Processing (never trust the client).** The upload is decoded by Pillow by its *content*
(`Image.open(..., formats=["JPEG", "PNG", "WEBP"])`; the file name and declared type are never
read), so a text file renamed `.jpg`, an SVG, a GIF or a HEIC is refused whatever it claims. The
pixel count is checked from the header before anything is decoded (over 40 megapixels is refused;
Pillow's own `DecompressionBombError` and warning are caught too). EXIF orientation is applied,
an embedded colour profile is applied (converting to sRGB, so phone photos keep their colours) and
dropped, and then the image is **rebuilt from its pixels alone** and re-encoded, so every piece of
metadata (GPS, camera, XMP, ICC) is gone by construction rather than by stripping known tags. The
original bytes are never stored or served. Two WebP derivatives come out: `full` (longest edge at
most 2048 px) and `thumb` (at most 400 px). Multi-frame images use their first frame; phone "MPO"
JPEGs count as JPEG. A 16-bit greyscale PNG (Pillow's `I;16`, from a scanner or RAW export) is scaled
to 8 bits by dividing by 256 *before* it is converted, because Pillow's `convert` clips values above 255
and the photo would come out solid white (its single 16-bit "transparent colour" cannot be kept at 8 bits,
so it is ignored and the picture stays opaque). The decoded picture is transposed and shrunk in place, and
big JPEGs are decoded at a reduced size, to keep the peak memory of one upload low. It is still large for a
big PNG, because memory follows the *pixels*, not the file size (the knob is `MAX_PIXELS`). Measured on the
API image, over the roughly 75 MB a process already uses: a 12 megapixel phone photo about 80 MB, a
40 megapixel PNG about 200 MB, and a 40 megapixel PNG with transparency about 350 MB (Pillow copies an RGBA
picture to premultiply it for the resize). A process decodes **one photo at a time** (a lock in `images.py`),
so threads add nothing to that figure. Cloud Run's default 512 MiB is too small: the Cloud Run image
runs 2 workers with threads, which the same arithmetic puts at about 850 MB in the worst case
(`deploy/gcp/gunicorn.conf.py`), so give it at least 1 GiB (2 GiB covers every worker at the cap; Terraform
defaults to 2 GiB and refuses less than the workers can need). The figures and the advice to lower
`MAX_PIXELS` are in `deploy/gcp/README.md`, section 7.

**Storage.** `STORAGES["default"]` is chosen by `MEDIA_BACKEND` (`config/media.py`): `filesystem`
(default; the directory is `MEDIA_ROOT`) or `gcs` (`GS_BUCKET_NAME`; credentials are Application
Default Credentials, so the Cloud Run service account; no key in settings). Objects are private: no
ACL is ever set, there is no `MEDIA_URL` and no `/media/` route. Keys are
`items/<item_id>/<uuid4>-full.webp` and `-thumb.webp`, derived from `ItemImage.token`; a
client-supplied file name never becomes part of a key. `media.save` treats a renamed file as an
error rather than leave a file that nothing refers to.

**Rules (all in `services.py`).**

- The **item row is the lock** (`select_for_update`) for add, delete and reorder, taken before any
  photo row, so concurrent uploads cannot exceed the limit or repeat a position. Decoding happens
  before the lock is taken. Positions are 0, 1, 2, ... without gaps (deleting renumbers), backed by a
  deferred unique constraint on `(item, position)`.
- **No orphaned files.** A deleted row's files are removed after the transaction commits
  (`transaction.on_commit` in the `post_delete` receiver, so deleting an item cascades correctly and a
  rolled-back delete keeps its files). Files written for an upload whose row then fails to save (or
  whose audit entry fails) are removed immediately, as the upload runs in its own savepoint. A photo is
  two files, and `add_image` keeps a list (`written`) of those whose `media.save` has **returned**;
  a storage can fail *after* it has created its file (the filesystem opens it and then writes it, so a
  full disk leaves a whole or half-written file; a bucket can keep the object and lose the reply), and
  that file was never on the list. So **`media.save` removes its own file when it raises** (first
  checking that the key is free, and refusing, untouched, a key already in use, so it can only ever
  remove what it created), and `add_image` removes the ones that did return: on any failure at any
  step, every file the attempt created is gone. `test_media_storage.py` makes a real filesystem
  storage and the GCS class fail after creating the first and the second file, whole or half
  written, and checks nothing is left. Django has no "on rollback" hook, so a failure after
  `add_image` has returned that rolls the whole request
  back (a connection lost at commit, say) cannot clean up. Nor can a worker killed mid-request or a
  storage outage during a delete. That is the job of `prune_item_images`, which only touches files
  named like ours and, by default, only those older than a day. It is not scheduled; run it by hand
  or from the host's cron.
- Adding past the limit is a `409` (`image_limit`); a reorder whose ids are not exactly the item's
  current set is a `409` (`images_changed`); an unreadable, wrong-type or too-large file is a `400`
  (`unsupported_image_type`, `unreadable_image`, `image_too_many_pixels`, `empty_file`) or `413`
  (`file_too_large`).
- Every change is audited against the item: `item.image_added`, `item.image_updated` (caption),
  `item.image_removed`, `item.images_reordered`.

**Serving.** Bytes leave only through `GET /api/v1/items/{item_id}/images/{image_id}/file/?size=thumb|full`
(default `thumb`), which needs `inventory.view` on every request and streams from whichever storage
is configured. It sends `Content-Type: image/webp`, `X-Content-Type-Options: nosniff`,
`Content-Disposition: inline`, `Cache-Control: private, max-age=86400`, and an exact `ETag` and
`Last-Modified` (a photo's bytes never change, a new upload is a new row) with `304` support. It
ignores the `Accept` header, so a browser never gets a `406`. URLs in payloads are these relative
paths (`urls.thumb`, `urls.full`, and `cover` on items).

## Testing

- Media in tests: the root `conftest.py` pins `STORAGES["default"]` to the filesystem and
  `MEDIA_ROOT` to a throwaway directory for every test, whatever `MEDIA_BACKEND` says, so a test can
  never reach a real bucket or write into the repository. `apps/inventory/tests/conftest.py` has
  `make_image` (build JPEG/PNG/WebP bytes), `post_image` (multipart upload as a user), `add_photos`
  and `stored_files`, and `browser_session(user)`, which returns `(client, csrf_token)` for a real
  signed-in session **with CSRF enforcement on** (`api_client` uses `force_authenticate`, which skips
  authentication and the CSRF check with it, and Django's test client skips CSRF by default, so only
  this fixture proves that a write without the `X-CSRFToken` header is a `403`; `test_image_api.py`
  does it for the upload, the caption, reorder and delete, and for the oversized declared body, which
  must be refused before the CSRF check reads it). Deletions remove files in `transaction.on_commit`,
  so wrap the call in `django_capture_on_commit_callbacks(execute=True)`. The concurrency test needs
  `django_db(transaction=True)`. **Real Google Cloud Storage is not exercised by any test**: the
  settings path (`apps/core/tests/test_media_config.py`), the real `GoogleCloudStorage` class
  against an in-memory bucket, and Django's `InMemoryStorage`
  (`apps/inventory/tests/test_media_storage.py`) are.

## Gotchas

- **Session auth reads a POST body before the view runs.** DRF's CSRF check looks at `request.POST`,
  which parses a multipart body (spooling a large file to disk) before permissions are checked.
  `ItemImageViewSet.perform_authentication` therefore refuses an oversized declared
  `Content-Length` first. Keep that if the upload view is refactored; a request-body limit at the
  reverse proxy is the first line of defence, not the only one. It is tested with CSRF enforcement on:
  `test_a_huge_declared_body_is_refused_before_the_csrf_check_can_read_it` fails if the body is read at
  all (removing the guard fails it), and `test_an_upload_without_the_csrf_token_is_refused` fails if the
  CSRF check is removed.
- **Pillow limits are process-wide.** `images.py` sets `Image.MAX_IMAGE_PIXELS` at import so Pillow's
  own bomb guard agrees with the 40 megapixel cap; it is the header check that actually enforces it.
  A pixel bomb is a few kilobytes on the wire, so the byte limit alone is not enough.
- **Delete photos through the ORM.** Photo files are removed by a `post_delete` receiver, which
  is only called when Django loads the rows (it does, because a receiver is connected). Never delete
  photos with `_raw_delete`, raw SQL or a database-level cascade: the files would be orphaned.
- **Storage may rename.** `Storage.save()` can return a different name when one is taken (the
  filesystem does; GCS overwrites by default). Keys are random, so it should never happen, and
  `media.save` asks `exists()` first and refuses a taken key before writing (a bucket would otherwise
  overwrite the other object without a word), and treats a rename that still happens (a race) as an
  error and undoes it; call it rather than `save()` directly, because it is also what removes a
  half-written file when the storage fails part-way.
- **Empty directories stay.** Deleting a photo's files leaves `items/<id>/` behind on the
  filesystem backend. That is harmless and invisible on GCS.
- **The filesystem backend is for development.** The dev stack's `api` runs as root on the named volume
  `media`, so nothing needs setting up there. The Cloud Run image has no `/data/media` and runs as uid 10001
  on a read-only application directory, so with `MEDIA_BACKEND=filesystem` left on by mistake an upload fails
  with `Permission denied` (Terraform sets `gcs`; `deploy/gcp/AGENTS.md`). Production never keeps photos on a
  volume, which is why there are no photo backup scripts: the bucket is versioned.

"""The photo endpoints, through the API: permissions, uploads, reordering, serving and payloads."""

import io
import re
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test.utils import CaptureQueriesContext
from PIL import Image

from apps.audit.models import AuditEntry
from apps.inventory import images
from apps.inventory.models import Item, ItemImage

MAX = images.MAX_IMAGES_PER_ITEM


def base(item) -> str:
    return f"/api/v1/items/{item.id}/images/"


def file_url(photo, size=None) -> str:
    url = f"/api/v1/items/{photo.item_id}/images/{photo.id}/file/"
    return f"{url}?size={size}" if size else url


OPERATIONS = ("list", "file", "create", "patch", "reorder", "delete")
MANAGER = {"list": 200, "file": 200, "create": 201, "patch": 200, "reorder": 200, "delete": 204}
READ_ONLY = {**MANAGER, "create": 403, "patch": 403, "reorder": 403, "delete": 403}
FORBIDDEN = dict.fromkeys(OPERATIONS, 403)
UNAUTHENTICATED = dict.fromkeys(OPERATIONS, 401)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("who", "expected"),
    [
        ("staff", MANAGER),  # inventory.manage
        ("viewer", READ_ONLY),  # inventory.view only
        ("member", READ_ONLY),
        ("nobody", FORBIDDEN),  # signed in, no inventory permission
        ("anonymous", UNAUTHENTICATED),
    ],
)
def test_permission_matrix(who, expected, request, item, api_client, add_photos, post_image):
    fixture = {"nobody": "make_user_without_inventory", "anonymous": None}.get(who, who)
    user = request.getfixturevalue(fixture) if fixture else None
    (photo,) = add_photos(item)
    client = api_client(user)

    def current_ids():
        return list(ItemImage.objects.filter(item=item).values_list("id", flat=True))

    got = {
        "list": client.get(base(item)).status_code,
        "file": client.get(file_url(photo)).status_code,
        "create": post_image(user, item).status_code,
        "patch": client.patch(f"{base(item)}{photo.id}/", {"caption": "x"}).status_code,
        "reorder": client.post(f"{base(item)}reorder/", {"ids": current_ids()}).status_code,
        "delete": client.delete(f"{base(item)}{photo.id}/").status_code,
    }
    assert got == expected
    if who != "staff":  # a refusal changes nothing
        assert current_ids() == [photo.id]


@pytest.mark.django_db
def test_verbs_that_are_not_mapped_are_denied(item, staff, api_client, add_photos):
    (photo,) = add_photos(item)
    client = api_client(staff)
    assert client.put(f"{base(item)}{photo.id}/", {"caption": "x"}).status_code == 403
    assert client.get(f"{base(item)}{photo.id}/").status_code == 403  # no single-photo GET


# --- Uploading ----------------------------------------------------------------------------------
@pytest.mark.django_db
@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP"])
def test_staff_can_upload_each_allowed_format(item, staff, make_image, post_image, fmt):
    response = post_image(
        staff, item, make_image(fmt), name=f"p.{fmt.lower()}", caption="Front", content_type="x/y"
    )
    assert response.status_code == 201, response.json()
    body = response.json()
    assert (body["caption"], body["position"], body["width"], body["height"]) == (
        "Front",
        0,
        64,
        48,
    )
    assert body["urls"] == {
        "thumb": f"/api/v1/items/{item.id}/images/{body['id']}/file/?size=thumb",
        "full": f"/api/v1/items/{item.id}/images/{body['id']}/file/?size=full",
    }
    assert AuditEntry.objects.filter(action="item.image_added", entity_id=item.id).exists()


@pytest.mark.django_db
def test_the_declared_type_and_extension_are_ignored(item, staff, make_image, post_image):
    # A PNG called .txt with a text content type is still a perfectly good PNG...
    ok = post_image(staff, item, make_image("PNG"), name="notes.txt", content_type="text/plain")
    assert ok.status_code == 201
    # ...and a text file called .jpg with an image content type is not an image.
    bad = post_image(
        staff, item, b"plain text " * 50, name="holiday.jpg", content_type="image/jpeg"
    )
    assert bad.status_code == 400
    assert bad.json()["code"] == "unsupported_image_type"


@pytest.mark.django_db
def test_uploads_are_appended_at_the_end(item, staff, post_image, make_image):
    for index in range(3):
        response = post_image(staff, item, make_image(size=(30 + index, 20)))
        assert response.json()["position"] == index


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("data_name", "code"),
    [
        ("text", "unsupported_image_type"),
        ("svg", "unsupported_image_type"),
        ("gif", "unsupported_image_type"),
        ("truncated", "unreadable_image"),
        ("bomb", "image_too_many_pixels"),
    ],
)
def test_bad_uploads_are_refused_with_a_plain_message(
    item, staff, post_image, make_image, stored_files, data_name, code
):
    bomb = io.BytesIO()
    Image.new("1", (8000, 6000)).save(bomb, "PNG")
    jpeg = make_image("JPEG", size=(800, 600), quality=95)
    data = {
        "text": b"hello world\n" * 100,
        "svg": b'<svg xmlns="http://www.w3.org/2000/svg" width="5" height="5"></svg>',
        "gif": make_image("GIF", size=(20, 20)),
        "truncated": jpeg[: len(jpeg) // 2],
        "bomb": bomb.getvalue(),
    }[data_name]
    response = post_image(staff, item, data)
    assert response.status_code == 400
    body = response.json()
    assert body["code"] == code
    assert body["detail"].endswith(".") and body["detail"][0].isupper()
    assert stored_files() == [] and not ItemImage.objects.exists()


@pytest.mark.django_db
def test_an_oversize_file_is_refused_with_413(item, staff, post_image, stored_files):
    # Far over the limit: the request is refused on its declared size, before it is parsed.
    padded = b"\xff\xd8\xff" + b"\x00" * (images.MAX_UPLOAD_BYTES * 2)
    response = post_image(staff, item, padded)
    assert response.status_code == 413
    assert response.json()["code"] == "file_too_large"
    assert stored_files() == []


@pytest.mark.django_db
def test_a_file_just_over_the_limit_is_refused_after_parsing(item, staff, post_image):
    over = b"\x00" * (images.MAX_UPLOAD_BYTES + 1)  # the whole request is under the early cut-off
    response = post_image(staff, item, over)
    assert response.status_code == 413


@pytest.mark.django_db
def test_a_huge_declared_body_is_refused_before_it_is_read(item, staff, api_client, monkeypatch):
    def never(*args, **kwargs):
        raise AssertionError("the body must not be parsed")

    monkeypatch.setattr("rest_framework.parsers.MultiPartParser.parse", never)
    client = api_client(staff)
    response = client.post(
        base(item),
        {"file": SimpleUploadedFile("a.jpg", b"tiny", content_type="image/jpeg")},
        format="multipart",
        CONTENT_LENGTH=str(images.MAX_REQUEST_BYTES + 1),
    )
    assert response.status_code == 413
    assert response.json()["code"] == "file_too_large"


# --- CSRF -----------------------------------------------------------------------------------------
# The SPA signs in with a session cookie, so every write must carry the CSRF token. Every test above
# uses `force_authenticate` (which skips authentication, and the CSRF check with it); these run
# against a real session with the check switched on (`browser_session` in conftest.py).
def upload_as(client, item, make_image, **extra):
    photo = SimpleUploadedFile("photo.jpg", make_image(), content_type="image/jpeg")
    return client.post(base(item), {"file": photo}, format="multipart", **extra)


@pytest.mark.django_db
def test_an_upload_without_the_csrf_token_is_refused(
    item, staff, browser_session, make_image, stored_files
):
    client, _token = browser_session(staff)
    response = upload_as(client, item, make_image)
    assert response.status_code == 403
    assert "CSRF" in response.json()["detail"]
    assert not ItemImage.objects.exists() and stored_files() == []
    assert not AuditEntry.objects.filter(action="item.image_added").exists()


@pytest.mark.django_db
def test_an_upload_with_a_wrong_csrf_token_is_refused(
    item, staff, browser_session, make_image, stored_files
):
    client, token = browser_session(staff)
    wrong = ("a" if token[0] != "a" else "b") + token[1:]
    response = upload_as(client, item, make_image, HTTP_X_CSRFTOKEN=wrong)
    assert response.status_code == 403
    assert not ItemImage.objects.exists() and stored_files() == []


@pytest.mark.django_db
def test_an_upload_with_the_csrf_token_header_is_accepted(
    item, staff, browser_session, make_image, stored_files
):
    client, token = browser_session(staff)
    response = upload_as(client, item, make_image, HTTP_X_CSRFTOKEN=token)
    assert response.status_code == 201
    assert ItemImage.objects.filter(item=item).count() == 1
    assert len(stored_files()) == 2
    assert AuditEntry.objects.filter(action="item.image_added", actor=staff).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("write", ["caption", "reorder", "delete"])
def test_the_other_photo_writes_need_the_csrf_token_too(
    write, item, staff, browser_session, add_photos, stored_files
):
    (photo,) = add_photos(item)
    before = stored_files()
    client, token = browser_session(staff)
    send = {
        "caption": lambda **extra: client.patch(
            f"{base(item)}{photo.id}/", {"caption": "Changed"}, format="json", **extra
        ),
        "reorder": lambda **extra: client.post(
            f"{base(item)}reorder/", {"ids": [photo.id]}, format="json", **extra
        ),
        "delete": lambda **extra: client.delete(f"{base(item)}{photo.id}/", **extra),
    }[write]

    assert send().status_code == 403
    photo.refresh_from_db()
    assert photo.caption == "#0" and stored_files() == before  # nothing happened

    assert send(HTTP_X_CSRFTOKEN=token).status_code in (200, 204)


@pytest.mark.django_db
@pytest.mark.parametrize("with_token", [True, False], ids=["with_token", "without_token"])
def test_a_huge_declared_body_is_refused_before_the_csrf_check_can_read_it(
    with_token, item, staff, browser_session, make_image, monkeypatch
):
    # Without the token in a header, Django's CSRF check looks for it in the form, which parses (and
    # spools to disk) the whole multipart body. A session upload must therefore be refused on its
    # declared size first. Reading the body at all fails this test.
    def never(*args, **kwargs):
        raise AssertionError("the body must not be read")

    monkeypatch.setattr("django.http.request.HttpRequest._load_post_and_files", never)
    client, token = browser_session(staff)
    extra = {"HTTP_X_CSRFTOKEN": token} if with_token else {}
    response = upload_as(
        client, item, make_image, CONTENT_LENGTH=str(images.MAX_REQUEST_BYTES + 1), **extra
    )
    assert response.status_code == 413
    assert response.json()["code"] == "file_too_large"
    assert not ItemImage.objects.exists()


@pytest.mark.django_db
def test_the_ninth_photo_is_refused_with_409(item, staff, add_photos, post_image, stored_files):
    add_photos(item, MAX)
    response = post_image(staff, item)
    assert response.status_code == 409
    assert response.json()["code"] == "image_limit"
    assert len(stored_files()) == MAX * 2


@pytest.mark.django_db
def test_upload_validation_errors(item, staff, api_client, post_image):
    client = api_client(staff)
    no_file = client.post(base(item), {"caption": "x"}, format="multipart")
    assert no_file.status_code == 400 and "file" in no_file.json()
    as_json = client.post(base(item), {"file": "x"}, format="json")
    assert as_json.status_code == 415  # uploads are multipart only
    empty = post_image(staff, item, b"")
    assert empty.status_code == 400 and "file" in empty.json()
    long_caption = post_image(staff, item, caption="x" * (images.CAPTION_MAX_LENGTH + 1))
    assert long_caption.status_code == 400 and "caption" in long_caption.json()
    nul = post_image(staff, item, caption="bad\x00caption")
    assert nul.status_code == 400 and "caption" in nul.json()
    exactly = post_image(staff, item, caption="x" * images.CAPTION_MAX_LENGTH)
    assert exactly.status_code == 201


@pytest.mark.django_db
def test_uploading_to_a_missing_item_is_404(staff, post_image, make_image, api_client):
    missing = Item(id=987654)
    assert post_image(staff, missing).status_code == 404
    assert api_client(staff).get(base(missing)).status_code == 404


@pytest.mark.django_db
def test_hostile_file_names_never_reach_storage(item, staff, post_image, make_image, stored_files):
    names = [
        "../../../../etc/cron.d/evil.jpg",
        "..\\..\\windows\\system32\\evil.jpg",
        "/absolute/path.jpg",
        "evil‮gpj.exe",
        "a" * 400 + ".jpg",
        "<script>alert(1)</script>.jpg",
    ]
    for name in names:
        assert post_image(staff, item, make_image(), name=name).status_code in {201, 409}
    files = stored_files()
    assert files
    assert all(re.fullmatch(r"items/\d+/[0-9a-f-]{36}-(full|thumb)\.webp", path) for path in files)
    assert not any("evil" in path or "etc" in path.split("/") for path in files)


# --- Captions, reordering, deleting ---------------------------------------------------------------
@pytest.mark.django_db
def test_caption_can_be_edited_and_nothing_else(item, staff, api_client, add_photos):
    (photo,) = add_photos(item)
    client = api_client(staff)
    response = client.patch(
        f"{base(item)}{photo.id}/", {"caption": "Side view", "position": 5, "width": 1}
    )
    assert response.status_code == 200
    assert response.json()["caption"] == "Side view"
    photo.refresh_from_db()
    assert (photo.position, photo.width) == (0, 30)
    assert client.patch(f"{base(item)}{photo.id}/", {"caption": "y" * 121}).status_code == 400
    assert client.patch(f"{base(item)}{photo.id}/", {}).status_code == 200  # nothing to change


@pytest.mark.django_db
def test_a_photo_cannot_be_edited_through_another_item(item, staff, api_client, add_photos):
    other = Item.objects.create(name="Barrier", owner=item.owner, location=item.location)
    (photo,) = add_photos(item)
    client = api_client(staff)
    assert client.patch(f"{base(other)}{photo.id}/", {"caption": "x"}).status_code == 404
    assert client.delete(f"{base(other)}{photo.id}/").status_code == 404
    assert (
        client.get(file_url(photo).replace(f"/items/{item.id}/", f"/items/{other.id}/")).status_code
        == 404
    )


@pytest.mark.django_db
def test_reorder_through_the_api(item, staff, api_client, add_photos):
    a, b, c = add_photos(item, 3)
    client = api_client(staff)
    response = client.post(f"{base(item)}reorder/", {"ids": [c.id, a.id, b.id]})
    assert response.status_code == 200
    assert [p["id"] for p in response.json()] == [c.id, a.id, b.id]
    assert [p["position"] for p in response.json()] == [0, 1, 2]
    listed = client.get(base(item)).json()
    assert [p["id"] for p in listed] == [c.id, a.id, b.id]
    assert (
        client.get(f"/api/v1/items/{item.id}/")
        .json()["cover"]
        .startswith(f"/api/v1/items/{item.id}/images/{c.id}/file/")
    )


@pytest.mark.django_db
def test_reorder_validation_errors(item, staff, api_client, add_photos):
    a, b = (p.id for p in add_photos(item, 2))
    client = api_client(staff)
    stale = client.post(f"{base(item)}reorder/", {"ids": [a]})
    assert stale.status_code == 409 and stale.json()["code"] == "images_changed"
    unknown = client.post(f"{base(item)}reorder/", {"ids": [a, b, 99999]})
    assert unknown.status_code == 409
    duplicate = client.post(f"{base(item)}reorder/", {"ids": [a, a]})
    assert duplicate.status_code == 400 and "ids" in duplicate.json()
    assert client.post(f"{base(item)}reorder/", {"ids": "nope"}).status_code == 400
    assert client.post(f"{base(item)}reorder/", {}).status_code == 400
    too_many = client.post(f"{base(item)}reorder/", {"ids": list(range(1, MAX + 2))})
    assert too_many.status_code == 400
    assert [p.id for p in ItemImage.objects.filter(item=item)] == [a, b]


@pytest.mark.django_db
def test_delete_removes_the_row_and_both_files(
    item, staff, api_client, add_photos, stored_files, django_capture_on_commit_callbacks
):
    a, b = add_photos(item, 2)
    with django_capture_on_commit_callbacks(execute=True):
        response = api_client(staff).delete(f"{base(item)}{a.id}/")
    assert response.status_code == 204
    assert sorted(stored_files()) == sorted([b.full_key, b.thumb_key])
    assert ItemImage.objects.get(pk=b.id).position == 0
    assert AuditEntry.objects.filter(action="item.image_removed", entity_id=item.id).exists()


@pytest.mark.django_db
def test_deleting_an_item_through_the_api_removes_its_photos_files(
    item, staff, api_client, add_photos, stored_files, django_capture_on_commit_callbacks
):
    add_photos(item, 2)
    with django_capture_on_commit_callbacks(execute=True):
        assert api_client(staff).delete(f"/api/v1/items/{item.id}/").status_code == 204
    assert stored_files() == []


# --- Serving --------------------------------------------------------------------------------------
@pytest.mark.django_db
def test_the_file_endpoint_streams_webp_with_the_required_headers(
    item, viewer, api_client, add_photos
):
    (photo,) = add_photos(item)
    client = api_client(viewer)
    response = client.get(file_url(photo, "full"))
    assert response.status_code == 200
    assert response["Content-Type"] == "image/webp"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["Content-Disposition"] == "inline"
    assert response["Cache-Control"] == "private, max-age=86400"
    assert response["ETag"] and response["Last-Modified"]
    body = b"".join(response.streaming_content)
    assert body[:4] == b"RIFF" and body[8:12] == b"WEBP"
    assert Image.open(io.BytesIO(body)).size == (photo.width, photo.height)


@pytest.mark.django_db
def test_thumb_is_the_default_and_is_smaller(item, staff, api_client, post_image, make_image):
    big = post_image(staff, item, make_image(size=(3000, 2000)))
    photo = ItemImage.objects.get(pk=big.json()["id"])
    client = api_client(staff)
    default = b"".join(client.get(file_url(photo)).streaming_content)
    thumb = b"".join(client.get(file_url(photo, "thumb")).streaming_content)
    full = b"".join(client.get(file_url(photo, "full")).streaming_content)
    assert default == thumb
    assert Image.open(io.BytesIO(thumb)).size == (400, 267)
    assert Image.open(io.BytesIO(full)).size == (2048, 1365)
    assert client.get(file_url(photo, "huge")).status_code == 400
    assert client.get(file_url(photo) + "?size=").status_code == 400


@pytest.mark.django_db
def test_etag_and_last_modified_give_304s(item, viewer, api_client, add_photos):
    (photo,) = add_photos(item)
    client = api_client(viewer)
    first = client.get(file_url(photo, "thumb"))
    etag, modified = first["ETag"], first["Last-Modified"]
    assert etag.startswith('"') and etag.endswith('"')

    by_etag = client.get(file_url(photo, "thumb"), HTTP_IF_NONE_MATCH=etag)
    assert by_etag.status_code == 304
    assert by_etag.content == b""
    assert by_etag["ETag"] == etag and by_etag["Cache-Control"] == "private, max-age=86400"

    by_date = client.get(file_url(photo, "thumb"), HTTP_IF_MODIFIED_SINCE=modified)
    assert by_date.status_code == 304

    assert client.get(file_url(photo, "thumb"), HTTP_IF_NONE_MATCH='"other"').status_code == 200
    # The two sizes are different representations, so they do not share a validator.
    assert client.get(file_url(photo, "full"), HTTP_IF_NONE_MATCH=etag).status_code == 200
    assert client.get(file_url(photo, "full"))["ETag"] != etag


@pytest.mark.django_db
def test_a_304_is_never_given_to_someone_who_may_not_see_the_photo(
    item, make_user_without_inventory, api_client, add_photos, viewer
):
    (photo,) = add_photos(item)
    etag = api_client(viewer).get(file_url(photo))["ETag"]
    denied = api_client(make_user_without_inventory).get(file_url(photo), HTTP_IF_NONE_MATCH=etag)
    assert denied.status_code == 403
    assert api_client().get(file_url(photo), HTTP_IF_NONE_MATCH=etag).status_code == 401


@pytest.mark.django_db
def test_the_file_endpoint_ignores_the_accept_header(item, viewer, api_client, add_photos):
    (photo,) = add_photos(item)
    response = api_client(viewer).get(file_url(photo), HTTP_ACCEPT="image/avif,image/webp")
    assert response.status_code == 200
    # Not even an explicit ?format= or a hostile Accept header can make it a 406.
    odd = api_client(viewer).get(file_url(photo, "thumb") + "&format=json", HTTP_ACCEPT="text/html")
    assert odd.status_code == 200


@pytest.mark.django_db
def test_a_missing_file_is_a_404_not_a_crash(item, viewer, api_client, add_photos, settings):
    (photo,) = add_photos(item)
    Path(settings.MEDIA_ROOT, photo.thumb_key).unlink()
    response = api_client(viewer).get(file_url(photo))
    assert response.status_code == 404
    assert response.json()["code"] == "file_missing"


def test_there_is_no_public_media_route(item, add_photos, api_client):
    (photo,) = add_photos(item)
    anonymous = api_client()
    for path in (f"/media/{photo.full_key}", f"/media/{photo.thumb_key}", "/media/"):
        assert anonymous.get(path).status_code == 404


# --- Item payloads --------------------------------------------------------------------------------
@pytest.mark.django_db
def test_items_without_photos_have_no_cover(item, member, api_client):
    row = api_client(member).get("/api/v1/items/").json()["results"][0]
    assert row["cover"] is None and row["image_count"] == 0
    detail = api_client(member).get(f"/api/v1/items/{item.id}/").json()
    assert detail["cover"] is None and detail["image_count"] == 0 and detail["images"] == []


@pytest.mark.django_db
def test_item_list_and_detail_carry_the_cover_and_count(item, member, api_client, add_photos):
    first, second = add_photos(item, 2)
    row = api_client(member).get("/api/v1/items/").json()["results"][0]
    assert row["cover"] == f"/api/v1/items/{item.id}/images/{first.id}/file/?size=thumb"
    assert row["image_count"] == 2
    assert "images" not in row  # the list stays light
    detail = api_client(member).get(f"/api/v1/items/{item.id}/").json()
    assert [(i["id"], i["position"], i["caption"]) for i in detail["images"]] == [
        (first.id, 0, "#0"),
        (second.id, 1, "#1"),
    ]
    assert detail["images"][0]["width"] == 30 and detail["images"][0]["height"] == 20
    assert detail["images"][0]["urls"]["full"].endswith("/file/?size=full")


@pytest.mark.django_db
def test_stock_numbers_are_not_multiplied_by_photos(item, member, api_client, add_photos, staff):
    from datetime import timedelta

    from django.utils import timezone

    from apps.catalog.models import Committee
    from apps.loans import services as loan_services

    add_photos(item, 3)
    today = timezone.localdate()
    loan = loan_services.create_loan(
        user=staff,
        committee=Committee.objects.get(name="WIC"),
        contact_name="W",
        needed_from=today,
        due_date=today + timedelta(days=3),
        lines=[{"item": item, "qty": 4}],
        manager=True,
        issue_now=True,
    )
    assert loan.pk
    row = api_client(member).get("/api/v1/items/").json()["results"][0]
    assert (row["owned_qty"], row["on_loan"], row["in_room"], row["image_count"]) == (20, 4, 16, 3)


@pytest.mark.django_db
def test_the_item_list_does_not_query_per_item(item, member, api_client, add_photos):
    def query_count() -> int:
        with CaptureQueriesContext(connection) as queries:
            assert api_client(member).get("/api/v1/items/").status_code == 200
        return len(queries)

    add_photos(item, 2)
    baseline = query_count()
    for number in range(8):
        extra = Item.objects.create(
            name=f"Extra {number}", owner=item.owner, location=item.location, owned_qty=1
        )
        add_photos(extra, 3)
    assert query_count() == baseline


@pytest.mark.django_db
def test_editing_an_item_returns_its_cover_and_does_not_disturb_photos(
    item, staff, api_client, add_photos
):
    (photo,) = add_photos(item)
    response = api_client(staff).patch(f"/api/v1/items/{item.id}/", {"remarks": "Heavy"})
    assert response.status_code == 200
    assert response.json()["image_count"] == 1
    assert response.json()["cover"].startswith(f"/api/v1/items/{item.id}/images/{photo.id}/")


@pytest.mark.django_db
def test_the_image_list_is_a_plain_array_in_order(item, member, api_client, add_photos):
    a, b = add_photos(item, 2)
    response = api_client(member).get(base(item))
    assert response.status_code == 200
    assert [p["id"] for p in response.json()] == [a.id, b.id]

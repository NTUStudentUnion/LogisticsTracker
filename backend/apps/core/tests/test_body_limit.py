import json

import pytest

from apps.core.limits import MAX_REQUEST_BODY


@pytest.mark.django_db
def test_a_declared_body_over_1_mib_is_refused_in_the_api_shape(api_client, staff):
    api_client = api_client(staff)
    big = json.dumps({"purpose": "x" * (MAX_REQUEST_BODY + 10)})
    response = api_client.post("/api/v1/loans/", big, content_type="application/json")
    assert response.status_code == 413
    assert response.json()["code"] == "request_too_large"
    assert "detail" in response.json()


def test_the_check_comes_before_the_session_and_host_checks(client, settings):
    settings.ALLOWED_HOSTS = ["logistics.example.test"]
    response = client.post(
        "/api/v1/loans/",
        data="x",
        content_type="application/json",
        CONTENT_LENGTH=str(MAX_REQUEST_BODY + 1),
        HTTP_HOST="evil.example",
    )
    assert response.status_code == 413


@pytest.mark.django_db
def test_exactly_1_mib_is_not_refused_here(client):
    response = client.post(
        "/api/v1/loans/",
        data="{}",
        content_type="application/json",
        CONTENT_LENGTH=str(MAX_REQUEST_BODY),
    )
    assert response.status_code == 401  # reached the API (not signed in), not stopped by the limit


@pytest.mark.django_db
def test_a_body_with_no_declared_length_is_read_as_empty(api_client, staff):
    # Chunked uploads declare no length. Django's WSGI request reads nothing without one, so the
    # view sees an empty body: a validation error for a write, never megabytes in memory.
    response = api_client(staff).post(
        "/api/v1/loans/", data=b"x" * 2_000_000, content_type="application/json", CONTENT_LENGTH=""
    )
    assert response.status_code != 413
    assert response.status_code == 400


@pytest.mark.django_db
def test_a_length_that_is_not_a_number_is_ignored(client):
    response = client.post(
        "/api/v1/loans/", data="{}", content_type="application/json", CONTENT_LENGTH="lots"
    )
    assert response.status_code == 401


@pytest.mark.django_db
@pytest.mark.parametrize(
    "path", ["/api/mcp", "/api/mcp/", "/api/oauth/token", "/api/oauth/register"]
)
def test_routes_with_their_own_limit_keep_their_own_answer(client, path):
    response = client.post(
        path, data="{}", content_type="application/json", CONTENT_LENGTH=str(2 * MAX_REQUEST_BODY)
    )
    assert (
        response.status_code != 413
        or "code" not in response.json()
        or (response.json().get("code") != "request_too_large")
    )
    assert response.json().get("code") != "request_too_large"


@pytest.mark.django_db
def test_the_photo_upload_keeps_its_larger_allowance(client):
    response = client.post(
        "/api/v1/items/1/images/",
        data="x",
        content_type="multipart/form-data; boundary=b",
        CONTENT_LENGTH=str(5 * MAX_REQUEST_BODY),
    )
    assert response.json().get("code") != "request_too_large"


def test_health_paths_are_unaffected(client):
    assert client.get("/api/live").status_code == 200

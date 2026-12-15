"""The URLs of the gunicorn that `test_db_pool.py` starts: the application's own, plus two routes
that exist only to hold a database connection or to fail while holding one (see `pool_settings.py`).
Both are plain Django views, so `ATOMIC_REQUESTS` wraps them like any other."""

from django.db import connection
from django.http import JsonResponse
from django.urls import include, path


def sleep(request):
    """Hold this request's connection, inside the request's transaction, for `?seconds=`."""
    seconds = min(float(request.GET.get("seconds", "1")), 30.0)
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_sleep(%s)", [seconds])
    return JsonResponse({"slept": seconds})


def boom(request):
    """Use the connection, then fail with an error nothing handles: Django's own 500."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    raise RuntimeError("a view failed on purpose, holding its connection")


urlpatterns = [
    path("api/_test/sleep", sleep),
    path("api/_test/boom", boom),
    path("", include("config.urls")),
]

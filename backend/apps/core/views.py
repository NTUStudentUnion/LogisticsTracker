from django.db import connection
from django.http import JsonResponse
from django.views.decorators.http import require_GET


@require_GET
def health(request):
    """Liveness and readiness: the process is up and the database answers."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Exception:
        return JsonResponse({"status": "unavailable"}, status=503)
    return JsonResponse({"status": "ok"})


@require_GET
def live(request):
    """Liveness only: the process answers. It never touches the database.

    Cloud Run's liveness probe restarts an instance that stops answering. If it asked the database
    too, a database outage would make Cloud Run restart every healthy instance at once, so it asks
    this instead (the startup probe asks `health`, which is the check that a revision can reach its
    database before it takes traffic).
    """
    return JsonResponse({"status": "ok"})

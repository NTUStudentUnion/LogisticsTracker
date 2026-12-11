"""Aggregates the versioned REST API. Each app contributes viewsets registered on the router."""

from django.urls import include, path
from rest_framework.routers import DefaultRouter

from apps.audit.api import AuditViewSet

router = DefaultRouter()
router.include_root_view = False

router.register("audit", AuditViewSet, basename="audit")

urlpatterns = [
    path("", include(router.urls)),
]

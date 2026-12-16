"""Aggregates the versioned REST API. Each app contributes viewsets registered on the router."""

from django.urls import include, path
from rest_framework.routers import DefaultRouter

from apps.accounts.api import (
    AccessTokenViewSet,
    PermissionCatalogueView,
    ProfileView,
    RoleViewSet,
    UserViewSet,
)
from apps.accounts.oauth_api import OAuthAuthorizationView, OAuthConnectionViewSet
from apps.audit.api import AuditViewSet
from apps.catalog.api import CommitteeViewSet, ConditionViewSet, LocationViewSet
from apps.core.api import PublicSettingsView, SiteSettingsView
from apps.dashboard.api import DashboardView
from apps.inventory.api import ItemImageViewSet, ItemViewSet
from apps.loans.api import LoanViewSet
from apps.notifications.api import EmailMessageViewSet, NotificationPreferencesView
from apps.storage.api import StorageEntryViewSet, StoredItemsView
from apps.telegram import api as telegram_api

router = DefaultRouter()
router.include_root_view = False

router.register("audit", AuditViewSet, basename="audit")
router.register("users", UserViewSet, basename="user")
router.register("roles", RoleViewSet, basename="role")
router.register("committees", CommitteeViewSet, basename="committee")
router.register("locations", LocationViewSet, basename="location")
router.register("conditions", ConditionViewSet, basename="condition")
router.register("items", ItemViewSet, basename="item")
router.register(r"items/(?P<item_id>[0-9]+)/images", ItemImageViewSet, basename="item-image")
router.register("loans", LoanViewSet, basename="loan")
router.register("storage/entries", StorageEntryViewSet, basename="storage-entry")
router.register("emails", EmailMessageViewSet, basename="email")
router.register("me/tokens", AccessTokenViewSet, basename="my-token")
router.register("me/connections", OAuthConnectionViewSet, basename="my-connection")

urlpatterns = [
    path("me/", ProfileView.as_view(), name="profile"),
    path("me/notifications/", NotificationPreferencesView.as_view(), name="my-notifications"),
    path(
        "me/notifications/telegram/",
        telegram_api.TelegramNotificationsView.as_view(),
        name="my-telegram-notifications",
    ),
    path("me/telegram/", telegram_api.TelegramStatusView.as_view(), name="my-telegram"),
    path("me/telegram/link/", telegram_api.TelegramLinkView.as_view(), name="my-telegram-link"),
    path(
        "me/telegram/link/verify/",
        telegram_api.TelegramVerifyView.as_view(),
        name="my-telegram-verify",
    ),
    path(
        "me/telegram/link/confirm/",
        telegram_api.TelegramConfirmView.as_view(),
        name="my-telegram-confirm",
    ),
    path(
        "me/telegram/handle/", telegram_api.TelegramHandleView.as_view(), name="my-telegram-handle"
    ),
    path(
        "me/telegram/oidc/", telegram_api.TelegramOidcStartView.as_view(), name="my-telegram-oidc"
    ),
    path("oauth/authorization/", OAuthAuthorizationView.as_view(), name="oauth-authorization"),
    path("permissions/", PermissionCatalogueView.as_view(), name="permissions"),
    path("settings/", SiteSettingsView.as_view(), name="settings"),
    path("settings/public/", PublicSettingsView.as_view(), name="settings-public"),
    path("dashboard/", DashboardView.as_view(), name="dashboard"),
    path("storage/items/", StoredItemsView.as_view(), name="storage-items"),
    path("", include(router.urls)),
]

"""The signed-in person's Telegram settings (`/api/v1/me/telegram/`), for the Profile page.

Session sign-in only, like the access keys: a key or an assistant's token can never link, unlink or
change what the bot may do, and the bot itself has no way here either.

**A refusal here is answered, not raised.** The project's exception handler rolls the request's
transaction back for a domain error, and a rejected code must keep its count of wrong guesses (and
a refused request its charge against the rate limit). So `TelegramBase.handle_exception` turns a
`DomainError` into the same `{detail, code}` response itself, and the transaction commits. The
services have already undone, in their own savepoints, anything the refusal should not keep.
"""

from django.conf import settings
from django.db import transaction
from django.utils.cache import add_never_cache_headers
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.authentication import SessionAuthentication401
from apps.core.exceptions import DomainError
from apps.core.permissions import RolePermission
from apps.notifications.api import PreferenceSerializer, PreferenceUpdateSerializer
from apps.notifications.service import (
    categories_for,
    unavailable_categories,
    unavailable_categories_message,
)

from . import linking, notify, oidc
from .models import TelegramAccount


class TelegramAccountSerializer(serializers.ModelSerializer):
    username = serializers.CharField(help_text="Without the @. Blank if the account has none.")

    class Meta:
        model = TelegramAccount
        fields = ["username", "access", "can_message", "method", "linked_at"]
        read_only_fields = fields


class TelegramStatusSerializer(serializers.Serializer):
    available = serializers.BooleanField(
        help_text="Whether linking Telegram is switched on and the bot is named."
    )
    bot_username = serializers.CharField(help_text="The bot's username, without the @.")
    oidc_available = serializers.BooleanField(help_text="Whether Telegram login can be used.")
    linked = serializers.BooleanField()
    account = TelegramAccountSerializer(allow_null=True)
    handle = serializers.CharField(help_text="The Telegram handle on the person's profile.")
    handle_state = serializers.ChoiceField(
        choices=["none", "unverified", "verified", "mismatch"],
        help_text=(
            "`verified` while the handle equals the linked account's username; `mismatch` when "
            "both exist and differ (the person is asked which to keep); `unverified` when a "
            "handle is typed and there is no username to check it against; `none` when blank."
        ),
    )


def status_payload(user) -> dict:
    account = linking.account_for(user)
    return {
        "available": bool(settings.TELEGRAM_ENABLED and settings.TELEGRAM_BOT_USERNAME),
        "bot_username": settings.TELEGRAM_BOT_USERNAME,
        "oidc_available": oidc.available(),
        "linked": account is not None,
        "account": TelegramAccountSerializer(account).data if account else None,
        "handle": user.telegram,
        "handle_state": linking.handle_state(user, account),
    }


class TelegramBase(APIView):
    authentication_classes = [SessionAuthentication401]
    permission_classes = [RolePermission]

    def handle_exception(self, exc):
        if isinstance(exc, DomainError):
            return Response({"detail": exc.message, "code": exc.code}, status=exc.status_code)
        return super().handle_exception(exc)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        add_never_cache_headers(response)  # codes and links must not be kept by a cache
        return response


class TelegramStatusView(TelegramBase):
    """Where the person's Telegram link stands, and the two things they may change on it."""

    permission_map = {"get": (), "patch": (), "delete": ()}

    @extend_schema(responses=TelegramStatusSerializer)
    def get(self, request):
        return Response(status_payload(request.user))

    class AccessSerializer(serializers.Serializer):
        access = serializers.ChoiceField(
            choices=["read", "read_write"],
            help_text=(
                "`read`: the bot can only look things up. `read_write`: it may also change things "
                "for the person, each change confirmed with a tap, as far as their role allows."
            ),
        )

    @extend_schema(request=AccessSerializer, responses=TelegramStatusSerializer)
    def patch(self, request):
        form = self.AccessSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        linking.set_access(request.user, form.validated_data["access"])
        return Response(status_payload(request.user))

    @extend_schema(request=None, responses={204: None})
    def delete(self, request):
        account = linking.account_for(request.user)
        if account is not None:
            linking.unlink(account, request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)


class LinkStartedSerializer(serializers.Serializer):
    deep_link = serializers.CharField(help_text="The t.me address to open and press Start in.")
    expires_at = serializers.DateTimeField()


class TelegramLinkView(TelegramBase):
    """Start linking with a code the bot sends."""

    permission_map = {"post": ()}

    @extend_schema(request=None, responses={201: LinkStartedSerializer})
    def post(self, request):
        started = linking.start_site_link(request.user)
        body = {"deep_link": started.deep_link, "expires_at": started.expires_at}
        return Response(body, status=status.HTTP_201_CREATED)


class CodeSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=40, trim_whitespace=True)


class PreviewSerializer(serializers.Serializer):
    username = serializers.CharField(help_text="Blank if the Telegram account has no username.")
    origin = serializers.ChoiceField(choices=["site", "bot"])


class TelegramVerifyView(TelegramBase):
    """Check a code the person typed and say which Telegram account it belongs to. Nothing is
    linked yet: the person confirms next."""

    permission_map = {"post": ()}

    @extend_schema(request=CodeSerializer, responses=PreviewSerializer)
    def post(self, request):
        form = CodeSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        preview = linking.verify_code(request.user, form.validated_data["code"])
        return Response({"username": preview.username, "origin": preview.origin})


class LinkedSerializer(serializers.Serializer):
    handle = serializers.ChoiceField(
        choices=["filled", "matches", "mismatch", "none"],
        help_text=(
            "What happened to the typed handle: `filled` (it was blank and now holds the "
            "account's username), `matches`, `mismatch` (the person is asked which to keep) or "
            "`none` (the account has no username)."
        ),
    )
    status = TelegramStatusSerializer()


class TelegramConfirmView(TelegramBase):
    """Link the account a verified code belongs to."""

    permission_map = {"post": ()}

    @extend_schema(request=None, responses={201: LinkedSerializer})
    def post(self, request):
        linked = linking.confirm_link(request.user)
        request.user.refresh_from_db()  # the link may have filled in the handle
        body = {"handle": linked.handle, "status": status_payload(request.user)}
        return Response(body, status=status.HTTP_201_CREATED)


class HandleChoiceSerializer(serializers.Serializer):
    choice = serializers.ChoiceField(
        choices=["telegram", "keep"],
        help_text="`telegram`: use the account's username. `keep`: leave the handle as typed.",
    )


class TelegramHandleView(TelegramBase):
    """Settle a handle that differs from the linked account's username."""

    permission_map = {"post": ()}

    @extend_schema(request=HandleChoiceSerializer, responses=TelegramStatusSerializer)
    def post(self, request):
        form = HandleChoiceSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        linking.choose_handle(request.user, form.validated_data["choice"])
        request.user.refresh_from_db()
        return Response(status_payload(request.user))


class OidcStartSerializer(serializers.Serializer):
    url = serializers.CharField(help_text="Where to send the browser to log in with Telegram.")


class TelegramOidcStartView(TelegramBase):
    """Start linking with Telegram login."""

    permission_map = {"post": ()}

    @extend_schema(request=None, responses={201: OidcStartSerializer})
    def post(self, request):
        url = oidc.start(request, request.user)
        return Response({"url": url}, status=status.HTTP_201_CREATED)


class TelegramNotificationsView(TelegramBase):
    """Which notification categories the person wants on Telegram (email is chosen on its own)."""

    permission_map = {"get": (), "put": ()}

    @staticmethod
    def _payload(user) -> list[dict]:
        effective = notify.preference_map(user)
        return [
            {
                "key": c.key,
                "label": c.label,
                "description": c.description,
                "enabled": effective[c.key],
                "default_enabled": True,
            }
            for c in categories_for(user)
        ]

    @extend_schema(responses=PreferenceSerializer(many=True))
    def get(self, request):
        return Response(self._payload(request.user))

    @extend_schema(request=PreferenceUpdateSerializer, responses=PreferenceSerializer(many=True))
    def put(self, request):
        body = PreferenceUpdateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        choices = body.validated_data["preferences"]
        # Checked here, before saving, as the email choices are: the error people see is built
        # from their own keys and never from an exception's text.
        unknown = unavailable_categories(request.user, choices)
        if unknown:
            raise serializers.ValidationError(
                {"preferences": unavailable_categories_message(unknown)}
            )
        with transaction.atomic():
            notify.set_preferences(request.user, choices)
        return Response(self._payload(request.user))

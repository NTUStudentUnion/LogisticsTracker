from django.db import transaction
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps import audit
from apps.core.exceptions import Conflict
from apps.core.permissions import RolePermission

from . import service
from .models import EmailMessage


# --- My notification preferences -----------------------------------------------------------------
class PreferenceSerializer(serializers.Serializer):
    key = serializers.CharField()
    label = serializers.CharField()
    description = serializers.CharField()
    enabled = serializers.BooleanField()
    default_enabled = serializers.BooleanField()


class PreferenceUpdateSerializer(serializers.Serializer):
    preferences = serializers.DictField(child=serializers.BooleanField())


def _preferences_payload(user) -> list[dict]:
    effective = service.preference_map(user)
    return [
        {
            "key": c.key,
            "label": c.label,
            "description": c.description,
            "enabled": effective[c.key],
            "default_enabled": c.default_enabled,
        }
        for c in service.categories_for(user)
    ]


class NotificationPreferencesView(APIView):
    """Which emails the signed-in user wants. Only categories they are entitled to appear."""

    permission_classes = [RolePermission]
    permission_map = {"get": (), "put": ()}

    @extend_schema(responses=PreferenceSerializer(many=True))
    def get(self, request):
        return Response(_preferences_payload(request.user))

    @extend_schema(request=PreferenceUpdateSerializer, responses=PreferenceSerializer(many=True))
    def put(self, request):
        body = PreferenceUpdateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        choices = body.validated_data["preferences"]
        # Checked here, before saving, so the error people see is built from their own keys and
        # never from an exception's text (which could carry internal detail).
        unknown = service.unavailable_categories(request.user, choices)
        if unknown:
            raise serializers.ValidationError(
                {"preferences": service.unavailable_categories_message(unknown)}
            )
        service.set_preferences(request.user, choices)
        return Response(_preferences_payload(request.user))


# --- Outbox (administrators) ---------------------------------------------------------------------
class EmailMessageSerializer(serializers.ModelSerializer):
    class Meta:
        model = EmailMessage
        fields = [
            "id",
            "to_email",
            "to_name",
            "subject",
            "category",
            "event",
            "status",
            "attempts",
            "next_attempt_at",
            "last_error",
            "sent_at",
            "created_at",
        ]
        read_only_fields = fields


class EmailMessageDetailSerializer(EmailMessageSerializer):
    class Meta(EmailMessageSerializer.Meta):
        fields = [*EmailMessageSerializer.Meta.fields, "body_text"]
        read_only_fields = fields


class EmailMessageViewSet(
    mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    """The email outbox and log. Failed messages can be retried; pending ones cancelled."""

    queryset = EmailMessage.objects.all()
    permission_classes = [RolePermission]
    permission_map = {
        "list": "settings.manage",
        "retrieve": "settings.manage",
        "retry": "settings.manage",
        "cancel": "settings.manage",
    }
    filterset_fields = ["status", "category", "event"]
    search_fields = ["to_email", "subject"]
    ordering_fields = ["created_at", "sent_at"]

    def get_serializer_class(self):
        return EmailMessageDetailSerializer if self.action == "retrieve" else EmailMessageSerializer

    @extend_schema(request=None, responses=EmailMessageSerializer)
    @action(detail=True, methods=["post"])
    @transaction.atomic
    def retry(self, request, pk=None):
        message = self.get_object()
        if message.status not in (EmailMessage.Status.FAILED, EmailMessage.Status.CANCELLED):
            raise Conflict("Only failed or cancelled emails can be retried.", code="not_retryable")
        message.status = EmailMessage.Status.PENDING
        message.attempts = 0
        message.next_attempt_at = timezone.now()
        message.save()
        audit.record(request.user, "email.retried", message, f"Retried email to {message.to_email}")
        return Response(EmailMessageSerializer(message).data, status=status.HTTP_200_OK)

    @extend_schema(request=None, responses=EmailMessageSerializer)
    @action(detail=True, methods=["post"])
    @transaction.atomic
    def cancel(self, request, pk=None):
        message = self.get_object()
        if message.status != EmailMessage.Status.PENDING:
            raise Conflict("Only pending emails can be cancelled.", code="not_cancellable")
        message.status = EmailMessage.Status.CANCELLED
        message.save()
        audit.record(
            request.user, "email.cancelled", message, f"Cancelled email to {message.to_email}"
        )
        return Response(EmailMessageSerializer(message).data)

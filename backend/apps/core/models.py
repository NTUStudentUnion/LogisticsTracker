from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class TimeStampedModel(models.Model):
    """Abstract base that records when a row was created and last changed."""

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class SiteSettings(models.Model):
    """Singleton (pk=1) holding values administrators can tune without a deploy."""

    organisation_name = models.CharField(max_length=120, default="NTU Students' Union")
    operations_email = models.EmailField(
        blank=True,
        help_text="Shown to borrowers and used as the reply-to address on emails.",
    )

    loan_default_days = models.PositiveSmallIntegerField(
        default=7, validators=[MinValueValidator(1), MaxValueValidator(365)]
    )
    due_soon_days = models.PositiveSmallIntegerField(
        default=2,
        validators=[MaxValueValidator(60)],
        help_text="Send a reminder this many days before a loan is due.",
    )
    overdue_repeat_days = models.PositiveSmallIntegerField(
        default=3,
        validators=[MinValueValidator(1), MaxValueValidator(60)],
        help_text="Repeat the overdue reminder every this many days until the items are back.",
    )
    storage_reminder_days = models.PositiveSmallIntegerField(
        default=7,
        validators=[MaxValueValidator(90)],
        help_text="Remind a committee this many days before its expected removal date.",
    )
    low_stock_threshold = models.PositiveSmallIntegerField(
        default=0,
        help_text="Alert OSC when the usable quantity in the room drops to this level or below.",
    )
    reminder_hour = models.PositiveSmallIntegerField(
        default=9,
        validators=[MaxValueValidator(23)],
        help_text="Local hour (Asia/Singapore) after which daily reminders are sent.",
    )
    digest_weekday = models.PositiveSmallIntegerField(
        default=0,
        validators=[MaxValueValidator(6)],
        help_text="Weekday for the OSC digest email (0 = Monday).",
    )

    class Meta:
        verbose_name = "site settings"
        verbose_name_plural = "site settings"

    def __str__(self) -> str:
        return "Site settings"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls) -> "SiteSettings":
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

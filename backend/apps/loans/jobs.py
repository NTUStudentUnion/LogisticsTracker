"""Scheduled loan reminders (run by the worker, see apps.notifications.jobs)."""

from datetime import datetime, timedelta

from django.utils import timezone

from apps.core.models import SiteSettings
from apps.notifications.jobs import job

from . import emails
from .models import OUT_STATUSES, Loan


@job("loan-reminders", every=timedelta(hours=1))
def send_loan_reminders(now: datetime) -> None:
    """Due-soon, due-today and overdue emails for loans that are out.

    Runs hourly but only acts after the configured local hour. Every email carries a dedupe key,
    so running more than once a day (or catching up after downtime) never double-sends:

        due soon   once per due date, when it first falls inside the due-soon window
        due today  once, on the due date
        overdue    once per `overdue_repeat_days` period, starting the day after the due date
    """
    site = SiteSettings.load()
    local_now = timezone.localtime(now)
    if local_now.hour < site.reminder_hour:
        return
    today = local_now.date()

    loans = (
        Loan.objects.filter(status__in=OUT_STATUSES)
        .select_related("committee", "requested_by")
        .prefetch_related("lines__item")
    )
    for loan in loans:
        days_left = (loan.due_date - today).days
        if days_left < 0:
            days_over = -days_left
            period = (days_over - 1) // site.overdue_repeat_days
            emails.overdue(
                loan, days_over, dedupe_key=f"loan-overdue:{loan.pk}:{loan.due_date}:{period}"
            )
        elif days_left == 0:
            emails.due_today(loan, dedupe_key=f"loan-due-today:{loan.pk}:{loan.due_date}")
        elif site.due_soon_days and days_left <= site.due_soon_days:
            emails.due_soon(loan, days_left, dedupe_key=f"loan-due-soon:{loan.pk}:{loan.due_date}")

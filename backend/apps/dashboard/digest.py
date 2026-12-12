"""The weekly OSC digest: one email summarising what needs the Operations Support Committee."""

from datetime import datetime, timedelta

from django.utils import timezone

from apps.core.models import SiteSettings
from apps.loans.models import Loan
from apps.notifications.content import EmailContent, fmt_date, link
from apps.notifications.jobs import job
from apps.notifications.service import ops_recipients, send
from apps.storage.models import StorageEntry

from . import summary


@job("ops-digest", every=timedelta(hours=1))
def send_ops_digest(now: datetime) -> None:
    """Send the digest on the configured weekday, after the configured hour.

    The dedupe key holds the ISO week, so the hourly runs send it once a week. A week with nothing
    waiting, out, overdue, past removal or low on stock sends nothing.
    """
    site = SiteSettings.load()
    local_now = timezone.localtime(now)
    if local_now.weekday() != site.digest_weekday or local_now.hour < site.reminder_hour:
        return
    today = local_now.date()

    loans = summary.loan_summary(Loan.objects.all(), today, site.due_soon_days)
    storage = summary.storage_summary(StorageEntry.objects.all(), today)
    inventory = summary.inventory_summary(site.low_stock_threshold)

    counts = [
        loans["waiting"],
        storage["waiting"],
        loans["out"],
        loans["overdue"],
        storage["past_removal"],
        inventory["low_stock_count"],
    ]
    if not any(counts):
        return

    details = [
        ("Loan requests waiting", str(loans["waiting"])),
        ("Storage requests waiting", str(storage["waiting"])),
        ("Approved, to hand over", str(loans["to_hand_over"])),
        ("Loans currently out", str(loans["out"])),
        (f"Due back in the next {site.due_soon_days} days", str(loans["due_soon"])),
        ("Overdue loans", str(loans["overdue"])),
        ("Stored past removal date", str(storage["past_removal"])),
        ("Items low on stock", str(inventory["low_stock_count"])),
    ]
    notes = []
    if loans["overdue_list"]:
        lines = "\n".join(
            f"{b['reference']} {b['committee_name']}: due {fmt_date(b['due_date'])}, "
            f"{b['days_overdue']} day(s) late"
            for b in loans["overdue_list"]
        )
        notes.append(f"Longest overdue:\n{lines}")
    if inventory["low_stock"]:
        lines = "\n".join(
            f"{i['name']} ({i['location_name']}): {i['in_room']} usable"
            for i in inventory["low_stock"]
        )
        notes.append(f"Low on stock:\n{lines}")

    iso = today.isocalendar()
    send(
        "ops_digest",
        ops_recipients(),
        EmailContent(
            subject=f"Store room digest for the week of {fmt_date(today)}",
            heading="Your weekly store room summary",
            paragraphs=["Here is what needs the Operations Support Committee this week."],
            details=details,
            notes=notes,
            action_label="Open the dashboard",
            action_url=link("/"),
        ),
        event="ops.digest",
        dedupe_key=f"ops-digest:{iso.year}-W{iso.week:02d}",
    )

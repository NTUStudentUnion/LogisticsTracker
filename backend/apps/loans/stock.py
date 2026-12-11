"""Derived stock numbers, computed in the database so they can never drift from the loans.

owned      what we have (typed in)
damaged    owned but unusable (typed in, and raised by returns that come back damaged)
on_loan    away right now: lines of loans that are on loan or partly returned, less what is back
reserved   promised: lines of approved loans that have not been handed over yet
in_room    owned - on_loan - damaged                 (the sheet's "In Room (usable)")
available  in_room - reserved                        (what can still be promised to someone)
"""

from django.db.models import F, IntegerField, Q, QuerySet, Sum
from django.db.models.functions import Coalesce

from .models import OUT_STATUSES, LoanStatus


def with_stock(queryset: QuerySet) -> QuerySet:
    """Annotate an Item queryset with on_loan, reserved, in_room and available."""
    zero = IntegerField()
    on_loan = Coalesce(
        Sum(
            F("loan_lines__qty") - F("loan_lines__returned_qty"),
            filter=Q(loan_lines__loan__status__in=OUT_STATUSES),
            output_field=zero,
        ),
        0,
    )
    reserved = Coalesce(
        Sum(
            "loan_lines__qty",
            filter=Q(loan_lines__loan__status=LoanStatus.APPROVED),
            output_field=zero,
        ),
        0,
    )
    return queryset.annotate(on_loan=on_loan, reserved=reserved).annotate(
        in_room=F("owned_qty") - F("on_loan") - F("damaged_qty"),
        available=F("owned_qty") - F("on_loan") - F("damaged_qty") - F("reserved"),
    )

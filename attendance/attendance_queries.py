"""
The one place a "which attendance rows am I looking at?" question is answered.

The records list and the analytics that sit above it on the same page must select the
same rows, or the dashboard describes a different population than the table beneath
it. They used to build their filters independently, and the department chart was not
even built from a queryset - it was assembled in the browser from whichever twenty
rows happened to be on the current page, then labelled as company-wide.
"""

from __future__ import annotations

import datetime as dt

from django.core.exceptions import ValidationError
from django.db.models import Count, Q

from .models import AttendanceRecord

#: Employment statuses whose attendance still belongs on a company's daily sheet.
#: A resigned or terminated employee's past days are real and must keep counting;
#: excluding them would silently rewrite history every time someone left.
REPORTABLE_EMPLOYEE_STATUSES = ('Active', 'On Leave', 'Resigned', 'Terminated', 'Retired')


def parse_date(value, field='date'):
    """``YYYY-MM-DD`` to a ``date``, with an error a user can act on."""
    if not value:
        raise ValidationError(f"{field} is required")
    if isinstance(value, dt.date):
        return value
    try:
        return dt.datetime.strptime(str(value), '%Y-%m-%d').date()
    except ValueError:
        raise ValidationError(f"Invalid {field} format. Use YYYY-MM-DD.")


def attendance_scope(*, company_id, location_id=None, department_id=None,
                     employee_status=None, search=None):
    """
    The company/location/department/search filters, without any date or status.

    Returned unbound from a date so the same scope can be applied to one day for the
    KPI row and to a range for the trend line - the alternative being two filter
    chains that drift apart.
    """
    if not company_id:
        raise ValidationError("Company ID is required")

    queryset = AttendanceRecord.objects.filter(
        employee__employee_company__id=company_id,
        employee__employee_status__in=REPORTABLE_EMPLOYEE_STATUSES,
    )

    if location_id:
        queryset = queryset.filter(employee__employee_working_location__id=location_id)
    if department_id:
        queryset = queryset.filter(employee__employee_department__id=department_id)
    if employee_status:
        queryset = queryset.filter(employee__employee_status=employee_status)
    if search:
        queryset = queryset.filter(
            Q(employee__employee_first_name__icontains=search) |
            Q(employee__employee_middle_name__icontains=search) |
            Q(employee__employee_last_name__icontains=search) |
            Q(employee__employee_id__icontains=search)
        )

    return queryset


def count_by_status(queryset):
    """
    ``{status: count}`` for a queryset, as one grouped aggregate.

    ``.order_by()`` is the entire point of this helper existing. Django folds every
    field named in a queryset's ordering into the GROUP BY, so aggregating the
    employee-ordered list queryset grouped by (status, employee) and returned a 1 for
    each status instead of the company's totals - which is what the page's KPI cards
    have been displaying.
    """
    return dict(
        queryset.order_by()
        .values_list('status')
        .annotate(n=Count('status'))
        .values_list('status', 'n')
    )


def resolve_holiday(company, date, location=None):
    """
    Whether a date is a day off for this company/location, and which holiday it is.

    Lifted out of ``AttendanceRecordUtil`` so the analytics endpoint answers the
    question the same way the records list does rather than carrying a second copy.
    """
    from business_company.models import Holiday

    is_holiday = Holiday.is_date_off(company, date, location)
    if not is_holiday:
        return {'is_holiday': False, 'holiday_name': None, 'holiday_info': None}

    location_filter = Q(location=location) if location else Q(location__isnull=True)
    holiday = Holiday.objects.filter(
        Q(company=company) & location_filter &
        (Q(date=date, end_date__isnull=True) |
         Q(date__lte=date, end_date__gte=date) |
         Q(is_recurring_monthly=True, date__day=date.day) |
         Q(is_recurring_yearly=True, date__day=date.day, date__month=date.month))
    ).first()
    if not holiday:
        holiday = Holiday.objects.filter(
            company=company, is_recurring_weekly=True,
        ).filter(location_filter).first()

    if not holiday:
        return {'is_holiday': True, 'holiday_name': None, 'holiday_info': None}

    holiday_type = (
        'weekly' if holiday.is_recurring_weekly else
        'monthly' if holiday.is_recurring_monthly else
        'yearly' if holiday.is_recurring_yearly else 'one-time'
    )
    return {
        'is_holiday': True,
        'holiday_name': holiday.name,
        'holiday_info': {
            'name': holiday.name,
            'type': holiday_type,
            'description': holiday.description or '',
        },
    }

"""
Which payroll records the Payroll Records menu may show, and what they add up to.

The menu, its downloads and the Employee Payroll History report all read records through
:func:`visible_records`, so a record hidden on screen cannot turn up in a file. Two rules:

* **Status** - Calculated onwards. A draft has no figures worth reading and a cancelled run
  is not money that moved.
* **Location** - only records *paid against* a location the user has been given, which is the
  location frozen on the record. A transferred employee's old payslips stay with the site
  that paid them. Superusers are not location-limited: records from before the location was
  frozen carry none, and would otherwise be visible to nobody.
"""

from django.core.exceptions import ValidationError
from django.db.models import Case, Count, DecimalField, F, Q, Sum, Value, When
from django.db.models.functions import Coalesce, Greatest

from business_company.models import CompanyDepartment, CompanyLocation
from manage_permissions.manage_permission_decorators import check_user_permission
from system_manager.utils.private_user_data import PrivateUserData

from ...models import PayrollRecord
from .payroll_location import payroll_location, record_location_q
from .utils_payroll_search import PayrollSearch

FEATURE = 'payroll-record-management'
RUN_FEATURE = 'payroll-run-management'

VISIBLE_RUN_STATUSES = ('CALCULATED', 'FINALIZED', 'APPROVED', 'PAID')

#: A run in one of these can still be recalculated, so its figures may change.
NOT_FINAL_RUN_STATUSES = ('CALCULATED',)

_MONEY = DecimalField(max_digits=18, decimal_places=2)
_ZERO = Value(0, output_field=_MONEY)


def allowed_location_ids(request):
    """The locations the user may read payroll for, or ``None`` for no limit."""
    if request.user.is_superuser:
        return None
    _companies, locations = PrivateUserData._get_user_company_and_location(request, only_id=True)
    return list(locations)


def location_scope_q(request):
    """``Q`` keeping only records paid against a location the user has been given."""
    locations = allowed_location_ids(request)
    return Q() if locations is None else record_location_q(locations)


def visible_records(request, company_id=None):
    """The payroll records this user may read, optionally for one company they have access to."""
    if company_id:
        PrivateUserData.can_action(
            request, company_id, message='You do not have access to this company.')
        scope = Q(payroll_run__company_id=company_id)
    else:
        companies, _ = PrivateUserData._get_user_company_and_location(request, only_id=True)
        scope = Q(payroll_run__company_id__in=companies)
    return PayrollRecord.objects.filter(
        scope, location_scope_q(request), payroll_run__status__in=VISIBLE_RUN_STATUSES)


def readable_run_employees(request, payroll_run, full_access_features):
    """``Q`` on ``employee`` for the run warnings the payroll screens share.

    Holding any of ``full_access_features`` shows the whole run, as it always has. Reaching the
    warning on the Payroll Records permission alone shows only people whose record is readable.
    """
    if any(holds_permission(request.user, feature, ['view']) for feature in full_access_features):
        return Q()
    return Q(employee__in=visible_records(request, payroll_run.company_id)
             .filter(payroll_run=payroll_run).values('employee'))


def can_see_employee_now(request, employee):
    """May the user read this employee's *current* pay (a forecast, not a record)?"""
    locations = allowed_location_ids(request)
    return locations is None or getattr(payroll_location(employee), 'pk', None) in locations


def holds_permission(user, feature, actions):
    """Does ``user`` hold any of ``actions`` on ``feature``? As ``require_permission`` decides."""
    if user.is_superuser:
        return True
    company = getattr(getattr(user, 'employee_profile', None), 'employee_company', None)
    return any(check_user_permission(user, feature, action, getattr(company, 'id', None))
               for action in actions)


#: The employee is owed what the sheet prints as Net Payable, which is never negative.
NET_PAYABLE = Greatest(Coalesce(F('net_salary'), _ZERO), _ZERO, output_field=_MONEY)
PAID_TO_DATE = Case(
    When(is_paid=True, then=NET_PAYABLE),
    default=Coalesce(F('amount_paid'), _ZERO), output_field=_MONEY)
MONTHLY_TOTAL = Coalesce(F('base_salary'), _ZERO) + Coalesce(F('total_allowances'), _ZERO)
#: What attendance kept out of an earned-basis gross, plus everything taken off the gross. Not
#: "monthly less net": deductions larger than the salary are printed whole beside a zero net.
DEDUCTIONS_TOTAL = (MONTHLY_TOTAL - Coalesce(F('gross_salary'), _ZERO)
                    + Coalesce(F('total_deductions'), _ZERO))

TOTALS = {
    'records': Count('pk'),
    'employees': Count('employee', distinct=True),
    'monthly_total': Coalesce(Sum(MONTHLY_TOTAL, output_field=_MONEY), _ZERO),
    'deductions_total': Coalesce(Sum(DEDUCTIONS_TOTAL, output_field=_MONEY), _ZERO),
    'net_payable': Coalesce(Sum(NET_PAYABLE, output_field=_MONEY), _ZERO),
    'paid': Coalesce(Sum(PAID_TO_DATE, output_field=_MONEY), _ZERO),
    'outstanding': Coalesce(
        Sum(Greatest(NET_PAYABLE - PAID_TO_DATE, _ZERO, output_field=_MONEY)), _ZERO),
    'not_final_records': Count('pk', filter=Q(payroll_run__status__in=NOT_FINAL_RUN_STATUSES)),
    'not_final_net': Coalesce(
        Sum(NET_PAYABLE, filter=Q(payroll_run__status__in=NOT_FINAL_RUN_STATUSES),
            output_field=_MONEY), _ZERO),
}


def totals_of(queryset):
    """The payroll sheet's headline figures over *every* record of ``queryset``."""
    return queryset.order_by().aggregate(**TOTALS)


# ---------------------------------------------------------------------------
# The page's filters
# ---------------------------------------------------------------------------
#
# The list and every file downloaded from it are narrowed here, so a file always holds the
# rows, and adds up to the totals, that were on screen.

PAYMENT_STATUS_Q = {
    'PAID': Q(is_paid=True),
    'PARTIAL': Q(is_paid=False, amount_paid__gt=0),
    'UNPAID': Q(is_paid=False) & (Q(amount_paid__lte=0) | Q(amount_paid__isnull=True)),
}

PAYMENT_STATUS_LABELS = {'PAID': 'Paid', 'PARTIAL': 'Partly paid', 'UNPAID': 'Unpaid'}


def int_param(params, key):
    value = str(params.get(key) or '').strip()
    if not value:
        return None
    if not value.isdigit():
        raise ValidationError(f"'{key}' must be a whole number.")
    return int(value)


def choice_param(params, key, choices):
    value = str(params.get(key) or '').strip().upper()
    if value and value not in choices:
        raise ValidationError(f"'{key}' must be one of: {', '.join(choices)}.")
    return value


def filter_records(records, params):
    """``records`` narrowed to every filter of the page except its search."""
    # Imported late: the reports package imports this module.
    from ...reports.base import payroll_records as pr
    from ...reports.base.context import PayrollReportContext

    for key, field in (('pay_period_id', 'payroll_run__pay_period_id'),
                       ('payroll_run_id', 'payroll_run_id'),
                       ('location_id', 'payroll_location_id'),
                       ('department_id', 'department_id')):
        value = int_param(params, key)
        if value:
            records = records.filter(**{field: value})
    employee_id = (params.get('employee_id') or '').strip()
    if employee_id:
        records = records.filter(employee_id=employee_id)
    run_status = choice_param(params, 'run_status', VISIBLE_RUN_STATUSES)
    if run_status:
        records = records.filter(payroll_run__status=run_status)
    payment_status = choice_param(params, 'payment_status', PAYMENT_STATUS_Q)
    if payment_status:
        records = records.filter(PAYMENT_STATUS_Q[payment_status])
    return pr.in_date_range(records, *PayrollReportContext.resolve_period(params))


def matching_records(records, params):
    """:func:`filter_records` and the search too: every row the page lists, in no set order."""
    return PayrollSearch.matches(
        filter_records(records, params), PayrollSearch.record(), params.get('search', ''))


def comparison_filters(params):
    """``params`` for one side of a comparison: they apply to both periods, so neither is one."""
    return {key: value for key, value in params.items()
            if key not in ('pay_period_id', 'payroll_run_id')}


def filter_labels(params):
    """``{name: text}`` for a file to print, one entry per filter that narrows it."""
    labels = {}
    for key, name, model in (('location_id', 'location', CompanyLocation),
                             ('department_id', 'department', CompanyDepartment)):
        value = int_param(params, key)
        if value:
            match = model.objects.filter(pk=value).first()
            labels[name] = match.name if match else f'Unknown ({value})'
    run_status = choice_param(params, 'run_status', VISIBLE_RUN_STATUSES)
    if run_status:
        labels['only_runs'] = run_status.title()
    payment_status = choice_param(params, 'payment_status', PAYMENT_STATUS_Q)
    if payment_status:
        labels['payment_status'] = PAYMENT_STATUS_LABELS[payment_status]
    search = (params.get('search') or '').strip()
    if search:
        labels['search'] = search
    return labels

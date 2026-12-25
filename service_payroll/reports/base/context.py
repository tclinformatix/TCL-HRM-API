"""
Request-scoped context every loan / salary-advance report shares.

A report's ``build(params)`` gets raw query-string values. This class turns them
into model instances, enforces that the caller may actually see the company they
asked for, and produces the label strings the ``info`` section prints — so no
report re-implements company resolution or date parsing, and every report
rejects an out-of-scope company the same way.
"""

from django.core.exceptions import ValidationError
from django.db.models import Q

from business_company.models import Company
from employee.models import EmployeeBasicInformation
from system_manager.utils.private_user_data import PrivateUserData

from report_engine.formatting import fmt_date, parse_date, truthy

from ...models import LoanType, PayPeriod
from .domain import scope_to_companies


class PayrollReportContext:
    """Resolves filters for one report request."""

    #: Set by a ViewSet that serves payroll reports from the Payroll Records menu: limited to
    #: the reader's locations, and to the filters on their screen. The Payroll Reports menu
    #: leaves it off: company-wide, with its own department and employee filters.
    restrict_records = False

    def __init__(self, request):
        self.request = request

    @property
    def record_scope(self):
        """``Q`` a payroll report must narrow its records by, or ``None`` for the whole company."""
        if not self.restrict_records:
            return None
        from ...utils.utils_payroll import record_browser
        return (record_browser.location_scope_q(self.request)
                & Q(payroll_run__status__in=record_browser.VISIBLE_RUN_STATUSES))

    def narrow_records(self, records, params):
        """``records`` as the Payroll Records page has them filtered; untouched elsewhere."""
        if not self.restrict_records:
            return records
        from ...utils.utils_payroll import record_browser
        return record_browser.matching_records(records, params, self.request)

    def record_filter_labels(self, params):
        """What :meth:`narrow_records` applied, for the info section."""
        if not self.restrict_records:
            return {}
        from ...utils.utils_payroll import record_browser
        return record_browser.filter_labels(params)

    # ── company ─────────────────────────────────────────────────────────────
    @property
    def allowed_companies(self):
        """Companies this user may report on, as model instances."""
        companies, _ = PrivateUserData._get_user_company_and_location(self.request)
        return list(companies)

    def resolve_company(self, params, required=False):
        """
        The company for this report, or ``None`` for an all-companies view.

        ``company_id`` is checked against the caller's own scope via
        ``PrivateUserData.can_action`` — a report is a bulk data export, so an
        unchecked id here would hand any authenticated user another company's
        entire payroll book.
        """
        company_id = (params.get('company_id') or '').strip() if params.get('company_id') else None
        if not company_id:
            if required:
                raise ValidationError("'company_id' is required for this report.")
            return None
        PrivateUserData.can_action(
            self.request, company_id,
            message='You do not have permission to report on this company.')
        company = Company.objects.filter(pk=company_id).first()
        if company is None:
            raise ValidationError(f"Company '{company_id}' does not exist.")
        return company

    def scope(self, queryset, company):
        """Company-scope ``queryset``: to one company, or to everything the user may see."""
        if company is not None:
            from .domain import scope_to_company
            return scope_to_company(queryset, company)
        return scope_to_companies(queryset, self.allowed_companies)

    # ── other filters ───────────────────────────────────────────────────────
    def resolve_employee(self, params, key='employee_id', required=False):
        value = (params.get(key) or '').strip() if params.get(key) else None
        if not value:
            if required:
                raise ValidationError(f"'{key}' is required for this report.")
            return None
        employee = EmployeeBasicInformation.objects.filter(pk=value).first()
        if employee is None:
            raise ValidationError(f"Employee '{value}' does not exist.")
        if employee.employee_company_id:
            PrivateUserData.can_action(
                self.request, employee.employee_company_id,
                message="You do not have permission to report on this employee's company.")
        return employee

    def resolve_pay_period(self, params, key='pay_period_id', required=False):
        value = (params.get(key) or '').strip() if params.get(key) else None
        if not value:
            if required:
                raise ValidationError(f"'{key}' is required for this report.")
            return None
        period = PayPeriod.objects.select_related('company').filter(pk=value).first()
        if period is None:
            raise ValidationError(f"Pay period '{value}' does not exist.")
        PrivateUserData.can_action(
            self.request, period.company_id,
            message="You do not have permission to report on this pay period's company.")
        return period

    def resolve_payroll_run(self, params, key='payroll_run_id', required=False):
        """One payroll run, permission-checked against its company.

        A pay period legitimately holds several runs, so the payroll reports scope to a run
        where the figure belongs to a run (a register, a disbursement batch) and to a period
        where it belongs to the period (the consolidated period report).
        """
        from ...models import PayrollRun

        value = (params.get(key) or '').strip() if params.get(key) else None
        if not value:
            if required:
                raise ValidationError(f"'{key}' is required for this report.")
            return None
        run = (PayrollRun.objects
               .select_related('company', 'pay_period')
               .prefetch_related('location')
               .filter(pk=value)
               .first())
        if run is None:
            raise ValidationError(f"Payroll run '{value}' does not exist.")
        PrivateUserData.can_action(
            self.request, run.company_id,
            message="You do not have permission to report on this payroll run's company.")
        return run

    def resolve_loan_type(self, params, key='loan_type_id'):
        value = (params.get(key) or '').strip() if params.get(key) else None
        if not value:
            return None
        loan_type = LoanType.objects.filter(pk=value).first()
        if loan_type is None:
            raise ValidationError(f"Loan type '{value}' does not exist.")
        return loan_type

    @staticmethod
    def resolve_status(params, key='status', valid=None):
        value = (params.get(key) or '').strip().upper() if params.get(key) else None
        if not value or value == 'ALL':
            return None
        if valid and value not in valid:
            raise ValidationError(
                f"'{key}' must be one of: {', '.join(sorted(valid))}.")
        return value

    @staticmethod
    def resolve_period(params):
        """``(date_from, date_to)``, either possibly ``None``, validated as an interval."""
        date_from = parse_date(params.get('date_from'), 'date_from')
        date_to = parse_date(params.get('date_to'), 'date_to')
        if date_from and date_to and date_from > date_to:
            raise ValidationError("'date_from' must not be later than 'date_to'.")
        return date_from, date_to

    @staticmethod
    def resolve_flag(params, key):
        return truthy(params.get(key))

    @staticmethod
    def resolve_int(params, key, default=None, minimum=None, maximum=None):
        raw = params.get(key)
        if raw in (None, ''):
            return default
        try:
            value = int(raw)
        except (TypeError, ValueError):
            raise ValidationError(f"'{key}' must be a whole number.")
        if minimum is not None and value < minimum:
            raise ValidationError(f"'{key}' must be at least {minimum}.")
        if maximum is not None and value > maximum:
            raise ValidationError(f"'{key}' must be at most {maximum}.")
        return value

    # ── labels for the info section ─────────────────────────────────────────
    @staticmethod
    def company_label(company):
        return getattr(company, 'name', '') or 'All Companies'

    @staticmethod
    def employee_label(employee):
        if not employee:
            return 'All Employees'
        return f'{employee.employee_full_name()} ({employee.employee_id})'

    @staticmethod
    def period_label(date_from, date_to):
        if date_from and date_to:
            return f'{fmt_date(date_from)} to {fmt_date(date_to)}'
        if date_from:
            return f'From {fmt_date(date_from)}'
        if date_to:
            return f'Up to {fmt_date(date_to)}'
        return 'All Time'

    def generated_by(self):
        user = getattr(self.request, 'user', None)
        profile = getattr(user, 'employee_profile', None)
        if profile is not None:
            return self.employee_label(profile)
        return getattr(user, 'username', '') or 'System'

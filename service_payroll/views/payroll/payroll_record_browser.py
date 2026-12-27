"""
The Payroll Records menu: calculated payroll by pay period, by run, or for one employee.

Read-only. Every query starts from ``record_browser.visible_records``, which holds the one
rule about who may see which record.
"""

import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Case, IntegerField, Value, When
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from employee.models import EmployeeBasicInformation
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.pagination import Pagination

from ...models import PayPeriod, PayrollRecordHold, PayrollRecordPayment, PayrollRun
from ...reports.base import payroll_records as pr
from ...utils.utils_payroll import (
    net_pay_projection, period_comparison as comparison, record_browser as browser,
)
from ...utils.utils_payroll.utils_payroll_search import PayrollSearch

logger = logging.getLogger(__name__)


class NotFound(Exception):
    """Missing, or not the caller's to see - deliberately the same answer."""


def _flag(params, key):
    return (params.get(key) or '').strip().lower() == 'true'


def _run_brief(run):
    return {
        'id': run.pk,
        'run_name': run.run_name,
        'status': run.status,
        'status_display': run.get_status_display(),
        'is_final': run.status not in browser.NOT_FINAL_RUN_STATUSES,
        'company_id': run.company_id,
        'pay_period': _period_brief(run.pay_period),
    }


def _period_brief(period):
    return {
        'id': period.pk, 'period_name': period.period_name,
        'start_date': period.start_date, 'end_date': period.end_date,
        'payment_date': period.payment_date,
    }


def _employee_brief(employee):
    return {
        'employee_id': employee.employee_id,
        'name': employee.employee_full_name(),
        'status': employee.employee_status,
        'department': getattr(employee.employee_department, 'name', None),
        'designation': getattr(employee.employee_designation, 'title', None),
    }


def record_rows(records):
    """The list row for each record, with the payroll sheet's own figures."""
    records = list(records)
    sheets = pr.sheets_for(records)
    held = set(PayrollRecordHold.objects.filter(
        payroll_run__in={record.payroll_run_id for record in records},
        employee__in={record.employee_id for record in records},
        status=PayrollRecordHold.STATUS_ACTIVE,
    ).values_list('payroll_run_id', 'employee_id'))

    rows = []
    for record in records:
        sheet, run = sheets[record.pk], record.payroll_run
        rows.append({
            'id': record.pk,
            'employee_id': record.employee_id,
            'employee_name': record.employee.employee_full_name(),
            'department': pr.record_department_name(record, None),
            'designation': pr.record_designation_title(record, None),
            'location': pr.record_location_name(record, None),
            'run': _run_brief(run),
            'monthly_total': pr.money(pr.monthly_total(sheet)),
            'deductions_total': pr.money(pr.deductions_total(sheet)),
            'net_payable': pr.money(pr.net_payable(sheet)),
            'paid': pr.money(record.paid_to_date),
            'outstanding': pr.money(record.outstanding),
            'payment_status': record.payment_status,
            'payment_date': record.payment_date,
            'payment_method': record.payment_method,
            'on_hold': (record.payroll_run_id, record.employee_id) in held,
        })
    return rows


def flagged_rows(records):
    """:func:`record_rows` for records from ``browser.with_flags``."""
    records = list(records)
    periods = dict(PayPeriod.objects.filter(
        pk__in={record.earlier_period for record in records}).values_list('pk', 'period_name'))
    return [{
        **row,
        'flags': browser.flags_of(record),
        'earlier': None if record.earlier_net is None else {
            'period_name': periods.get(record.earlier_period),
            'net': record.earlier_net,
            'period_net': record.period_net,
            'change_percent': (
                round(float((record.period_net - record.earlier_net)
                            / record.earlier_net * 100), 1) if record.earlier_net else None),
        },
    } for row, record in zip(record_rows(records), records)]


def payslip_of(record):
    """One record in full: its row, attendance, breakdown, payments and any hold."""
    from service_payroll.serializers import payroll_record_breakdown

    # By run and employee, not by record: the ledger outlives a recalculated record.
    payments = PayrollRecordPayment.objects.filter(
        payroll_run=record.payroll_run_id, employee=record.employee_id,
    ).order_by('payment_date', 'pk')
    hold = PayrollRecordHold.objects.filter(
        payroll_run=record.payroll_run_id, employee=record.employee_id,
        status=PayrollRecordHold.STATUS_ACTIVE,
    ).select_related('held_by').first()
    return {
        'record': record_rows([record])[0],
        'attendance': {
            'working_days': record.total_working_days, 'present': record.days_present,
            'late': record.days_late, 'half_day': record.days_half_day,
            'absent': record.days_absent, 'on_leave': record.days_on_leave,
            'unrecorded': record.days_unrecorded,
        },
        'remarks': record.remarks or '',
        'breakdown': payroll_record_breakdown(record),
        'payments': [{
            'id': payment.pk, 'amount': payment.amount,
            'payment_date': payment.payment_date, 'payment_method': payment.payment_method,
            'status': payment.status, 'is_final': payment.is_final,
        } for payment in payments],
        'hold': None if hold is None else {
            'category': hold.get_category_display(), 'reason': hold.reason,
            'held_at': hold.held_at,
            'held_by': hold.held_by.employee_full_name() if hold.held_by else None,
        },
    }


class BrowserResponses:

    def _respond(self, label, handler):
        try:
            return Response(handler(), status=status.HTTP_200_OK)
        except NotFound as e:
            return Response({'error': str(e)}, status=status.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.exception('Failed to load %s', label)
            return Response({'error': f'Failed to load {label}: {flatten_error(e)}'},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class PayrollRecordBrowserViewSet(BrowserResponses, AuditLogMixin, viewsets.ViewSet):
    permission_classes = [IsAuthenticated]

    @staticmethod
    def _company_records(request):
        company_id = browser.int_param(request.query_params, 'company_id')
        if company_id is None:
            raise ValidationError("'company_id' is required.")
        return company_id, browser.visible_records(request, company_id)

    # ── dropdowns ───────────────────────────────────────────────────────────

    @require_permission([browser.FEATURE], ['view'])
    def utils(self, request):
        return self._respond('payroll record filters', lambda: self._utils(request))

    def _utils(self, request):
        """Each list only offers what leads to a record the user may open."""
        params = request.query_params
        builder = MetadataBuilder(request)
        if _flag(params, 'company'):
            # A plain, complete list: the page's company picker does not page. The oldest first,
            # because the page opens on the first one.
            builder.data['companies'] = [
                {'id': company.pk, 'name': company.name, 'short_name': company.short_name}
                for company in sorted(builder.user_companies, key=lambda company: company.pk)]
        if _flag(params, 'location'):
            builder.add_location()
        if _flag(params, 'department'):
            builder.add_department()

        wanted = [key for key in ('pay_period', 'payroll_run', 'employee') if _flag(params, key)]
        if not wanted:
            return builder.build()

        _company_id, records = self._company_records(request)
        if 'pay_period' in wanted:
            builder.add_queryset(
                'payperiods',
                PayPeriod.objects.filter(pk__in=records.values('payroll_run__pay_period'))
                .order_by('-start_date', '-pk'),
                ['id', 'period_name', 'start_date', 'end_date'],
                search=params.get('pay_period_search'), search_fields=['period_name'])
        if 'payroll_run' in wanted:
            runs = PayrollRun.objects.filter(pk__in=records.values('payroll_run'))
            period_id = browser.int_param(params, 'pay_period_id')
            if period_id:
                runs = runs.filter(pay_period_id=period_id)
            builder.add_queryset(
                'payroll_run', runs.order_by('-pay_period__start_date', '-pk'),
                ['id', 'pay_period__period_name', 'run_name'],
                search=params.get('payroll_run_search'),
                search_fields=['run_name', 'pay_period__period_name'])
        if 'employee' in wanted:
            # Everyone with a record, not everyone employed: a leaver's history is looked up too.
            employees = EmployeeBasicInformation.objects.filter(
                pk__in=records.values('employee'))
            selected = (params.get('selected_employee') or '').strip()
            if selected and not params.get('employee_search'):
                # A shared link names someone who may be far down the list; put them on page one
                # so the picker can show who is selected.
                employees = employees.annotate(_selected=Case(
                    When(pk=selected, then=Value(0)), default=Value(1),
                    output_field=IntegerField())).order_by('_selected', 'employee_id')
            else:
                employees = employees.order_by('employee_id')
            builder.add_queryset(
                'employees', employees,
                ['employee_id', 'employee_first_name', 'employee_middle_name',
                 'employee_last_name', 'employee_department__name',
                 'employee_designation__title', 'employee_status'],
                search=params.get('employee_search'),
                search_fields=['employee_id', 'employee_first_name', 'employee_middle_name',
                               'employee_last_name'])
        return builder.build()

    # ── runs ────────────────────────────────────────────────────────────────

    @require_permission([browser.FEATURE], ['view'])
    def runs(self, request):
        return self._respond('payroll runs', lambda: self._runs(request))

    def _runs(self, request):
        """Runs holding a visible record, totalled over the visible records only."""
        params = request.query_params
        _company_id, records = self._company_records(request)
        queryset = (PayrollRun.objects
                    .filter(pk__in=records.values('payroll_run'))
                    .select_related('pay_period')
                    .order_by('-pay_period__start_date', '-pk'))
        period_id = browser.int_param(params, 'pay_period_id')
        if period_id:
            queryset = queryset.filter(pay_period_id=period_id)
        run_status = browser.choice_param(params, 'run_status', browser.VISIBLE_RUN_STATUSES)
        if run_status:
            queryset = queryset.filter(status=run_status)

        page, paginator = PayrollSearch.paginate(
            request, queryset, PayrollSearch.run(), params.get('search', ''),
            tiebreak=('-pay_period__start_date', '-pk'))
        page = list(page)
        totals = {
            row['payroll_run']: row
            for row in records.filter(payroll_run__in=page).order_by()
            .values('payroll_run').annotate(**browser.TOTALS)
        }
        sites = {}
        for run_id, name in (records.filter(payroll_run__in=page).order_by('payroll_location__name')
                             .values_list('payroll_run', 'payroll_location__name').distinct()):
            sites.setdefault(run_id, []).append(name or 'Unassigned')
        return paginator.get_paginated_response([
            {**_run_brief(run), 'locations': sites.get(run.pk, []),
             'totals': {key: totals[run.pk][key] for key in browser.TOTALS}}
            for run in page
        ])

    # ── records ─────────────────────────────────────────────────────────────

    @require_permission([browser.FEATURE], ['view'])
    def browse(self, request):
        return self._respond('payroll records', lambda: self._browse(request))

    def _browse(self, request):
        params = request.query_params
        _company_id, records = self._company_records(request)
        period_id = browser.int_param(params, 'pay_period_id')
        run_id = browser.int_param(params, 'payroll_run_id')
        employee_id = (params.get('employee_id') or '').strip()
        if not (period_id or run_id or employee_id):
            raise ValidationError('Choose a pay period, a payroll run or an employee.')

        subject = {}
        if period_id:
            records = records.filter(payroll_run__pay_period_id=period_id)
        if run_id:
            records = records.filter(payroll_run_id=run_id)
            run = (PayrollRun.objects.select_related('pay_period')
                   .filter(pk__in=records.values('payroll_run')).first())
            if run is None:
                raise NotFound('Payroll run not found.')
            subject['run'] = _run_brief(run)
        if employee_id:
            records = records.filter(employee_id=employee_id)
            employee = (EmployeeBasicInformation.objects
                        .select_related('employee_department', 'employee_designation')
                        .filter(pk__in=records.values('employee')).first())
            if employee is None:
                raise NotFound('No payroll records found for this employee.')
            subject['employee'] = _employee_brief(employee)

        limit = browser.change_limit(params)
        # Counted before the flag filter itself, so choosing one does not empty the others.
        unflagged = browser.matching_records(
            records, {key: value for key, value in params.items() if key != 'flag'}, request)
        records = browser.with_flags(
            browser.filter_records(records, params, request), request, limit)
        order = (('-payroll_run__pay_period__start_date', '-pk') if employee_id
                 else ('employee__employee_id', '-pk'))
        queryset = (records.select_related(*pr.SELECT_RELATED)
                    .prefetch_related('line_items').order_by(*order))
        page, paginator = PayrollSearch.paginate(
            request, queryset, PayrollSearch.record(), params.get('search', ''), tiebreak=order)
        return {
            **paginator.get_paginated_response(flagged_rows(page)),
            'totals': browser.totals_of(paginator.matched),
            'flags': browser.flag_counts(unflagged, request, limit),
            'subject': subject,
        }

    # ── two periods ─────────────────────────────────────────────────────────

    @require_permission([browser.FEATURE], ['view'])
    def compare(self, request):
        return self._respond('the comparison', lambda: self._compare(request))

    def _compare(self, request):
        """Everyone paid in either of two periods, the biggest change first."""
        params = request.query_params
        _company_id, records = self._company_records(request)
        periods = PayPeriod.objects.filter(pk__in=records.values('payroll_run__pay_period'))

        def period_of(key):
            period_id = browser.int_param(params, key)
            if period_id is None:
                return None
            period = periods.filter(pk=period_id).first()
            if period is None:
                raise NotFound('Pay period not found.')
            return period

        period = period_of('pay_period_id')
        if period is None:
            raise ValidationError("'pay_period_id' is required.")
        earlier = period_of('compare_period_id') or comparison.previous_period(records, period)
        subject = {'period': _period_brief(period),
                   'earlier': _period_brief(earlier) if earlier else None}
        if earlier is None:
            return {'count': 0, 'results': [], 'summary': None, 'subject': subject}
        if earlier.pk == period.pk:
            raise ValidationError('Choose two different pay periods.')

        # Matched first and grouped after: a search ranks single records.
        records = records.filter(payroll_run__pay_period__in=(period, earlier))
        matched = browser.matching_records(records, browser.comparison_filters(params), request)
        records = records.filter(pk__in=matched.order_by().values('pk'))
        rows = comparison.by_employee(records, period, earlier)
        summary = comparison.summary(rows)
        group = browser.choice_param(params, 'group', comparison.GROUP_LABELS)
        rows = rows.filter(group=group) if group else rows.exclude(group=comparison.SAME)

        paginator = Pagination()
        page = paginator.paginate_queryset(rows.order_by('-size', 'employee'), request)
        return {
            **paginator.get_paginated_response(
                self._comparison_rows(page, records, period, earlier)),
            'summary': summary,
            'subject': subject,
        }

    @staticmethod
    def _comparison_rows(page, records, period, earlier):
        people = {}
        for record in (records.filter(employee__in=[row['employee'] for row in page],
                                      payroll_run__pay_period__in=(period, earlier))
                       .select_related(*pr.SELECT_RELATED)
                       .order_by('payroll_run__pay_period__start_date', 'pk')):
            people[record.employee_id] = record  # the newest one says where they are paid
        results = []
        for row in page:
            record = people[row['employee']]
            results.append({
                'id': row['employee'],
                'employee_id': row['employee'],
                'employee_name': record.employee.employee_full_name(),
                'department': pr.record_department_name(record, None),
                'designation': pr.record_designation_title(record, None),
                'location': pr.record_location_name(record, None),
                'group': row['group'],
                'movement': comparison.movement(
                    record.employee, row['group'], period, earlier),
                'net': row['net_now'], 'earlier_net': row['net_then'], 'change': row['change'],
                'change_percent': (round(float(row['change'] / row['net_then'] * 100), 1)
                                   if row['net_then'] else None),
                'monthly_change': row['monthly_now'] - row['monthly_then'],
                'deductions_change': row['deductions_now'] - row['deductions_then'],
            })
        return results

    # ── one payslip ─────────────────────────────────────────────────────────

    @require_permission([browser.FEATURE], ['view'])
    def payslip(self, request, pk=None):
        return self._respond('payroll record', lambda: self._payslip(request, pk))

    def _payslip(self, request, pk):
        record = (browser.visible_records(request)
                  .select_related(*pr.SELECT_RELATED).prefetch_related('line_items')
                  .filter(pk=pk).first())
        if record is None:
            raise NotFound('Payroll record not found.')

        self.log_action(request=request, action='READ', model_name='PayrollRecord',
                        record_id=str(record.pk))
        return payslip_of(record)

    # ── estimate ────────────────────────────────────────────────────────────

    @require_permission([browser.FEATURE], ['view'])
    def forecast(self, request):
        return self._respond('the estimate', lambda: self._forecast(request))

    def _forecast(self, request):
        """What the current period would pay if calculated now. Never stored, never a record."""
        company_id, _records = self._company_records(request)
        employee = (EmployeeBasicInformation.objects
                    .select_related('employee_company', 'employee_salary_location',
                                    'employee_working_location')
                    .filter(pk=(request.query_params.get('employee_id') or '').strip(),
                            employee_company_id=company_id).first())
        if employee is None or not browser.can_see_employee_now(request, employee):
            raise NotFound('No estimate is available for this employee.')

        today = timezone.localdate()
        period = (PayPeriod.objects
                  .filter(company_id=company_id, start_date__lte=today, end_date__gte=today)
                  .order_by('-start_date').first())
        result = net_pay_projection.NetPayProjection(employee, period, today=today).run()
        # Points at the employee's own self-service page, not at anything this reader can open.
        result.pop('early_payout_link', None)
        return {
            **result,
            'has_forecast': result.get('scenario') in net_pay_projection.FORECAST_SCENARIOS,
        }

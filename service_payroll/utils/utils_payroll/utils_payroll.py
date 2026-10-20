import logging
import html
from collections import Counter
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Dict, List, Tuple
from django.db.models import Sum, Q, Count
from django.db import transaction
from django.utils import timezone
from rest_framework import status
from employee.models import EmployeeBasicInformation,EmployeeInvestments,EmployeeBankInformation
from report_engine.formatting import to_decimal
from service_payroll.models import (
    PayrollRun, PayrollRecord, PayrollLineItem, PaymentMethod,
    PayPeriod, EmployeeLoan, SalaryAdvance, TaxBracket,EmployeeSalaryStructure,EmployeeAllowance,
    EmployeeDeduction,OvertimeRecord,BonusRecord,PayrollSettings,
    OutstandingDeductions,
    PayrollRecordSystemGenerated,PayrollLineItemSystemGenerated,OutstandingDeductionsSystemGenerated,
    TaxDetails,AdvanceRecovery,PayrollSignatoryLayer,EmployeeTax
)
from django.http import HttpResponse
from openpyxl.utils import get_column_letter
import pandas as pd
from datetime import timedelta
from dateutil.relativedelta import relativedelta
from service_payroll.utils.utils_salary_structure import PayrollCalculationUtils
from attendance.models import AttendanceRecord, AttendanceStatus
from ..utils_tax import TaxCalculationService
from ..utils_workhours import get_employee_salary_for_the_month
from datetime import date
import copy
from rest_framework.response import Response
from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
from reportlab.lib import colors
from openpyxl.cell.cell import MergedCell
from reportlab.platypus import Image
import os
from business_company.models import Company,CompanyLocation
import io
from reportlab.lib import colors
from reportlab.lib.pagesizes import landscape, A4,A3,legal
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from django.http import HttpResponse
from io import BytesIO
from django.shortcuts import get_object_or_404
from openpyxl.styles import Font, PatternFill, Border, Side, Alignment, Protection
from rest_framework import serializers
from service_payroll.utils.utils_workhours import get_employee_salary_for_the_month
from system_manager.utils.audit_log import AuditLogMixin
from service_payroll.utils.utils_payroll.deductions import mess_fooding
from service_payroll import payroll_sync
from service_payroll.utils.utils_payroll import attendance_rules
from service_payroll.utils.utils_payroll.payroll_location import (
    RECORD_SNAPSHOT_SELECT, annotate_payroll_location, payroll_location, payroll_location_name,
    record_department_name, record_designation_title, record_location, snapshot_fields,
    uncovered_employees, uncovered_message,
)
from service_payroll.utils.utils_payroll.calculation import outstanding as outstanding_recovery
from service_payroll.utils.utils_payroll.calculation import persistence, waterfall
from service_payroll.utils.utils_payroll.money import round_amounts, round_taka
from reportlab.lib.units import inch
from django.core.serializers.json import DjangoJSONEncoder
import json
from ...tasks import send_payroll_email, send_payroll_email_chunk
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.private_user_data import PrivateUserData
from business_company.serializers import CompanyListSerializer,CompanyLocationListSerializer
from rest_framework.exceptions import ValidationError
from rest_framework.exceptions import ValidationError as DRFValidationError
from django.core.exceptions import ValidationError as DjangoValidationError
from service_payroll.utils._utils_erp_accounting.utils_erp_accounting_client import (
    ERPAccountingError,
)
from system_manager.utils.pagination import Pagination
from django.db.models.functions import Coalesce
from service_payroll.utils.utils_payroll.employment_period import (
    annotate_exit_date,
    employment_overlap_filter,
    get_exit_date,
    get_paid_window,
    get_salary_structure_for_period,
    is_employed_during,
    validate_employees_for_pay_period,
)
from service_payroll.serializers import PayrollRunListSerializer,PayrollRunSerializer
from service_payroll.models import LoanRepayment
from signatory_bridge.client import ERPSignatoryClient
from django.utils.timezone import localtime, now
from django.conf import settings

logger = logging.getLogger(__name__)

CHUNK_SIZE = 50
CHUNK_STAGGER_SECONDS = 30

class PayrollUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        pay_period = self.request.query_params.get("pay_period","false")
        employee = self.request.query_params.get("employee","false")
        payroll_run = self.request.query_params.get("payroll_run","false")
        location = self.request.query_params.get("location","false")

        if static == "true":
            builder.add_choices("export_type",{'payroll_report':"Payroll Report",'disbursement_report':"Disbursement Report",
                                               'location_wise_report':"Location Breakdown Report",'tax_breakdown':"Tax Breakdown",
                                               'compare_payroll':"Compare Payrolls"})
            builder.add_choices("status",PayrollRun.STATUS_CHOICES)
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
        if location == "true":
            builder.add_location()
        if pay_period == "true":
            builder.add_pay_period()
        if employee == "true":
            builder.add_employee()
        if payroll_run == "true":
            builder.add_payroll_run()

        return builder.build()

    def _filtered_runs(self, *, with_status=True):
        """The company's runs under the list page's filters. ``with_status=False`` ignores
        the status filter, for the status strip that counts every status at once."""
        company_id = self.request.query_params.get("company_id")
        location_id = self.request.query_params.get('location_id')
        status_filter = self.request.query_params.get('status')
        pay_period = self.request.query_params.get('pay_period_id')
        start_date = self.request.query_params.get('start_date')
        end_date = self.request.query_params.get('end_date')

        if not company_id:
            raise ValidationError("Company ID is required")

        if location_id:
            PrivateUserData.can_action(self.request,company_id,location_id)
        else:
            PrivateUserData.can_action(self.request,company_id)

        queryset = PayrollRun.objects.filter(company__id=company_id,location__in=self.locations).distinct()
        if location_id:
            queryset = queryset.filter(location__id=location_id)
        if status_filter and with_status:
            queryset = queryset.filter(status=status_filter)
        if pay_period:
            queryset = queryset.filter(pay_period__id=pay_period)
        if start_date:
            queryset = queryset.filter(pay_period__start_date__gte=start_date)
        if end_date:
            queryset = queryset.filter(pay_period__end_date__lte=end_date)
        return queryset

    def _run_search(self):
        return (self.request.query_params.get('search') or '').strip()

    def fetch_all(self):
        try:
            from service_payroll.utils.utils_payroll.utils_payroll_disbursement import (
                PayrollDisbursementUtils,
            )

            from service_payroll.utils.utils_payroll.utils_payroll_search import PayrollSearch

            # Fuzzy, as the employee list searches: a misspelt run name still finds it.
            queryset = self._filtered_runs().order_by('-created_at')
            page, paginator = PayrollSearch.paginate(
                self.request, queryset, PayrollSearch.run(), self._run_search(),
                tiebreak=('-created_at', 'pk'))
            # How far each approved or paid run's money has gone out, for the list's
            # progress column. Two grouped queries for the page, not one per row.
            progress = PayrollDisbursementUtils.run_progress(
                [run.pk for run in page if run.status in ('APPROVED', 'PAID')])
            serializer = PayrollRunListSerializer(page, many=True, context={'progress': progress})
            data = paginator.get_paginated_response(serializer.data)

            return data
        except Exception:
            raise

    def status_summary(self):
        """
        ``{status: {count, net}}`` across the list page's filters, status aside, plus totals.

        What the run list's pipeline strip shows: how many runs sit at each stage and what
        they are worth, so a click on a stage filters the table to it.
        """
        # Aggregated over the distinct run ids, not the filtered queryset itself: the
        # location filter joins a run once per location it covers, and summing across that
        # join counted a four-location run's net pay four times.
        from service_payroll.utils.utils_payroll.utils_payroll_search import PayrollSearch

        run_ids = PayrollSearch.filter(
            self._filtered_runs(with_status=False), PayrollSearch.run(), self._run_search(),
        ).order_by().values('pk')
        rows = (PayrollRun.objects.filter(pk__in=run_ids).order_by()
                .values('status').annotate(count=Count('pk'), net=Sum('total_net_pay')))
        by_status = {
            code: {'count': 0, 'net': '0.00', 'label': label}
            for code, label in PayrollRun.STATUS_CHOICES
        }
        total_count, total_net = 0, Decimal('0.00')
        for row in rows:
            net = Decimal(str(row['net'] or 0)).quantize(Decimal('0.01'))
            entry = by_status.setdefault(
                row['status'], {'count': 0, 'net': '0.00', 'label': row['status']})
            entry['count'] = row['count']
            entry['net'] = str(net)
            total_count += row['count']
            total_net += net
        return {
            'statuses': by_status,
            'total_count': total_count,
            'total_net': str(total_net),
        }

    def details(self,pk):
        try:
            payroll = PayrollRun.objects.select_related('company').get(pk=pk)
            PrivateUserData.can_action(self.request,payroll.company.pk)
            return PayrollRunSerializer(payroll,context={'request':self.request}).data
        except Exception:
            raise

    #: Employment statuses payroll will pay. Anything else — a candidate, a draft record —
    #: is not an employment relationship this period can owe money to.
    PAYROLL_ELIGIBLE_EMPLOYEE_STATUSES = [
        'Active',
        'Resigned',
        'On Leave',
        'Retired',
        'Terminated',
        'Inactive',
    ]

    @staticmethod
    def _exclusion_reason(employee, pay_period, already_paid_by_run):
        """Why this employee is not in the run — the specific rule that left them out.

        Returned per employee rather than as one banner over the whole list. The list is
        built by subtracting the eligible set from everyone at the selected locations, and
        four different rules do that subtracting; labelling every row with the last of
        them told an operator that someone was missing a salary structure when they were
        really sitting in another run, or had left before the period began.

        Checked in the order an operator would want to hear it. Someone who both resigned
        and was already paid is reported as already paid, because that is the fact that
        decides whether anything is wrong.
        """
        def _on(value):
            return value.strftime('%d %b %Y') if value else None

        run_name = already_paid_by_run.get(employee.pk)
        if run_name:
            return f'Already paid in this pay period by "{run_name}"'

        if not employee.employee_joining_date:
            return 'No joining date on record'

        if employee.employee_joining_date > pay_period.end_date:
            return f'Joined {_on(employee.employee_joining_date)}, after this pay period ended'

        exit_date = get_exit_date(employee)
        if exit_date and exit_date < pay_period.start_date:
            return f'Left {_on(exit_date)}, before this pay period began'

        status = employee.employee_status
        if status not in PayrollUtils.PAYROLL_ELIGIBLE_EMPLOYEE_STATUSES:
            return f'Employee status is "{status}"'

        return 'No salary structure covering this pay period'

    def _resolve_payroll_verification_context(self):
        company_id = self.request.query_params.get('company_id')
        pay_period_id = self.request.query_params.get('pay_period_id')
        search = self.request.query_params.get('employee_search')
        PrivateUserData.can_action(self.request,company_id)

        location_ids_raw = self.request.query_params.getlist('location_ids') or self.request.query_params.getlist('location_ids[]')
        if not location_ids_raw:
            single_val = self.request.query_params.get('location_ids') or self.request.query_params.get('location_ids[]')
            if single_val:
                location_ids_raw = [single_val]

        location_ids = []
        for val in location_ids_raw:
            if val:
                parts = str(val).split(',')
                for p in parts:
                    p_stripped = p.strip()
                    if p_stripped:
                        location_ids.append(p_stripped)

        company = Company.objects.get(id=company_id)
        pay_period = PayPeriod.objects.get(id=pay_period_id)
        locations = CompanyLocation.objects.filter(id__in=location_ids)

        if not company or not pay_period or not locations.exists():
            raise ValidationError("Invalid data provided for verification")

        # Employee -> the run that already paid them in this period. A name, not just a
        # set, because "already in run X" is the one exclusion an operator is most likely
        # to want to go and look at.
        already_paid_by_run = {}
        for employee_id, run_name in (
            PayrollRecord.objects
            .filter(payroll_run__pay_period=pay_period)
            .exclude(payroll_run__status='CANCELLED')
            .values_list('employee_id', 'payroll_run__run_name')
        ):
            already_paid_by_run.setdefault(employee_id, run_name)

        # Everyone at the selected locations, before any eligibility rule is applied.
        # `base_queryset` narrows this down and the difference is what the excluded list
        # reports on, so each rule below can be named as the reason one person is out.
        population = (
            annotate_payroll_location(annotate_exit_date(EmployeeBasicInformation.objects))
            .filter(
                employee_company=company,
                effective_location__in=locations,
            )
            .select_related(
                'employee_department',
                'employee_designation',
                'employee_working_location',
                'employee_salary_location'
            )
            .distinct()
        )
        if search:
            population = population.filter(
                Q(employee_id__icontains=search) |
                Q(employee_first_name__icontains=search) |
                Q(employee_middle_name__icontains=search) |
                Q(employee_last_name__icontains=search)
            )

        base_queryset = (
            population
            .filter(employee_status__in=self.PAYROLL_ELIGIBLE_EMPLOYEE_STATUSES)
            .filter(employment_overlap_filter(pay_period))
            .exclude(pk__in=list(already_paid_by_run.keys()))
        )

        # `is_active` is deliberately not a hard filter here - it must match
        # get_salary_structure_for_period(), which the calculation path uses.
        # Filtering on it would drop leavers whose assignment HR deactivated.
        company_employees_with_salary_structure = (
            base_queryset
            .filter(
                salary_assignments__isnull=False,
                salary_assignments__effective_from__lte=pay_period.end_date,
            )
            .filter(
                Q(salary_assignments__effective_to__isnull=True)
                |
                Q(salary_assignments__effective_to__gte=pay_period.start_date)
            )
            .distinct()
        )

        return (
            company,
            pay_period,
            population,
            already_paid_by_run,
            base_queryset,
            company_employees_with_salary_structure,
        )

    @staticmethod
    def _serialize_verification_employee(emp):
        return {
            "employee_id": emp.employee_id,
            "employee_full_name": emp.employee_full_name(),
            "department": (
                emp.employee_department.name
                if emp.employee_department else "No Department"
            ),
            "designation": (
                emp.employee_designation.title
                if emp.employee_designation else "No Designation"
            ),
            "working_location": (
                emp.employee_working_location.name
                if emp.employee_working_location else "No working location"
            ),
            # What the run actually selected this employee by, which is what the
            # verification table shows under "Location".
            "payroll_location": payroll_location_name(emp, "No payroll location"),
        }

    def verify_payroll(self):
        try:
            *_, company_employees_with_salary_structure = self._resolve_payroll_verification_context()

            employees_with_salary_structure = [
                self._serialize_verification_employee(emp)
                for emp in company_employees_with_salary_structure
            ]
            return employees_with_salary_structure
        except Exception:
            raise

    def verify_payroll_excluded(self):
        try:
            (
                company,
                pay_period,
                population,
                already_paid_by_run,
                base_queryset,
                company_employees_with_salary_structure,
            ) = self._resolve_payroll_verification_context()

            employee_ids_with_salary_structure = set(
                company_employees_with_salary_structure.values_list('pk', flat=True)
            )

            # The complement of the included set against *everyone* at the selected
            # locations — not against base_queryset, which has already dropped the people
            # who were paid by another run, left before the period, or are not in a
            # payable status. Subtracting from the narrowed set made those three
            # disappear from the screen entirely: an operator saw 283 included out of an
            # apparent 301 and no sign of the other 46.
            company_employees_excluded = (
                population
                .exclude(pk__in=employee_ids_with_salary_structure)
                .order_by('employee_id')
            )

            paginator = Pagination()
            page = paginator.paginate_queryset(company_employees_excluded, self.request)
            excluded_employees = []
            for emp in page:
                row = self._serialize_verification_employee(emp)
                row["excluded_reason"] = self._exclusion_reason(
                    emp, pay_period, already_paid_by_run,
                )
                excluded_employees.append(row)
            return paginator.get_paginated_response(excluded_employees)
        except Exception:
            raise

    @transaction.atomic
    def create_payroll_run(self):
        try:
            PrivateUserData.can_action(self.request,self.request.data.get('company'))
            serializer = PayrollRunSerializer(data=self.request.data,context={'request':self.request})
            # raise_exception, because falling through an invalid serializer returned None,
            # and the view then read .id off it - so every rejected field (a missing
            # location, an unknown pay period) surfaced as a 500 with an AttributeError
            # instead of the 400 naming the field the operator has to fix.
            serializer.is_valid(raise_exception=True)
            self._assert_employees_eligible(
                serializer.validated_data.get('pay_period'),
                serializer.validated_data.get('employees') or [],
            )
            locations = serializer.validated_data.pop('location', [])
            payroll_run = serializer.save(created_by_id=self.request.user.username)
            if locations:
                payroll_run.location.set(locations)
            return payroll_run
        except Exception:
            raise

    @staticmethod
    def _assert_employees_eligible(pay_period, employees, exclude_run_pk=None):
        """Reject employees who cannot be paid for this pay period.

        The verify endpoints are only a preview - the client POSTs an arbitrary
        employee list, so eligibility has to be enforced here too.
        """
        if not pay_period or not employees:
            return

        ineligible = validate_employees_for_pay_period(pay_period, employees)

        # Being paid twice for one period is the costly mistake here, and until now
        # nothing refused it: the excluded list simply never offered such an employee, so
        # the only protection was that the screen did not show them. It shows them now —
        # with "already paid by <run>" against their name — and anyone can still drag one
        # across, so the rule has to be enforced where the run is actually written.
        already_paid = {}
        for employee_id, run_name in (
            PayrollRecord.objects
            .filter(payroll_run__pay_period=pay_period)
            .exclude(payroll_run__status='CANCELLED')
            .exclude(payroll_run__pk=exclude_run_pk)
            .values_list('employee_id', 'payroll_run__run_name')
        ):
            already_paid.setdefault(employee_id, run_name)

        for employee in employees:
            run_name = already_paid.get(employee.pk)
            if run_name:
                ineligible.append((
                    employee,
                    f'has already been paid for this pay period by "{run_name}"',
                ))

        if ineligible:
            raise ValidationError({
                'employees': [
                    f"{employee.employee_id} ({employee.employee_full_name()}) {reason}."
                    for employee, reason in ineligible
                ]
            })

    @transaction.atomic
    def update_payroll_run(self,pk):
        try:
            payroll_run = get_object_or_404(PayrollRun, pk=pk)
            PrivateUserData.can_action(self.request,payroll_run.company.pk)
            if payroll_run.status not in ['DRAFT', 'CALCULATED']:
                raise ValidationError("Cannot update Approved or Paid payroll run")
            old_data = PayrollRunSerializer(payroll_run,context={'request':self.request}).data
            serializer = PayrollRunSerializer(payroll_run, data=self.request.data, partial=True,context={'request':self.request})

            # As in create_payroll_run: an invalid payload used to return None here, and the
            # view unpacked it into two names - so a rejected field came back as a 500
            # "cannot unpack non-sequence NoneType" rather than the field error.
            serializer.is_valid(raise_exception=True)
            self._assert_employees_eligible(
                serializer.validated_data.get('pay_period', payroll_run.pay_period),
                serializer.validated_data.get('employees') or [],
                # This run's own records are not a double payment — an update re-sends the
                # employees it already has, and counting them would make every edit of a
                # calculated run fail.
                exclude_run_pk=payroll_run.pk,
            )
            locations = serializer.validated_data.get('location', None)
            updated_payroll_run = serializer.save(updated_by_id=self.request.user.username)
            if locations is not None:
                updated_payroll_run.location.set(locations)
            new_data = PayrollRunSerializer(updated_payroll_run,context={'request':self.request}).data
            changes = self._get_changes(old_data, new_data)

            return updated_payroll_run,changes
        except Exception:
            raise

    @transaction.atomic
    def delete_payroll_run(self,pk):
        try:
            payroll_run = get_object_or_404(PayrollRun, pk=pk)
            PrivateUserData.can_action(self.request,payroll_run.company.pk)
            if payroll_run.status not in ['DRAFT']:
                raise ValidationError("Cannot delete Approved or Paid payroll run")

            payroll_run_data = PayrollRunSerializer(payroll_run,context={'request':self.request}).data
            payroll_run.delete()
            return payroll_run_data
        except Exception:
            raise

    def fetch_employee_with_loans(self):
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request,company_id) 
            # Employees payroll will actually deduct from — the same gate the deduction
            # itself uses. It listed APPROVED loans too, which since disbursement gating
            # means loans that are not being recovered: the skip-loan picker would offer a
            # deduction that was never going to happen.
            # One row per employee, not per loan: skipping is decided per employee (the
            # calculation checks employee_id against skip_loans_for_employees), and querying
            # the loans listed anyone with two recoverable loans twice in the picker.
            employees_with_loans_remaining = (
                EmployeeBasicInformation.objects
                .filter(
                    employee_company__id=company_id,
                    loans__remaining_balance__gt=0,
                    loans__status__in=EmployeeLoan.RECOVERABLE_STATUSES,
                )
                .select_related(
                    'employee_company', 'employee_designation',
                    'employee_department', 'employee_working_location',
                )
                .distinct()
                .order_by('employee_id')
            )
            # The Calculate modal passes its run, so the skip-loan picker only offers
            # people that run will actually pay; skipping anyone else changes nothing.
            payroll_run_id = self.request.query_params.get('payroll_run_id')
            if payroll_run_id:
                employees_with_loans_remaining = employees_with_loans_remaining.filter(
                    payroll_runs__id=payroll_run_id,
                    payroll_runs__company__id=company_id,
                )
            employee_with_loans = {}
            for i,employee in enumerate(employees_with_loans_remaining):
                employee_with_loans[i] = {
                    'emloyee_id':employee.employee_id,
                    'employee_full_name':employee.employee_full_name(),
                    'employee_company_name':employee.employee_company.name,
                    'employee_designation_name':employee.employee_designation.title if employee.employee_designation else '',
                    'employee_department_name':employee.employee_department.name if employee.employee_department else '',
                    'employee_working_location_name':employee.employee_working_location.name if employee.employee_working_location else '',
                }
            return employee_with_loans
        except Exception:
            raise

    def fetch_payroll_run_employees(self):
        params = self.request.query_params
        payroll_run_id = params.get('payroll_run_id') or params.get('id')
        if not payroll_run_id:
            raise ValidationError("Payroll Run ID is required")

        payroll_run = PayrollRun.objects.select_related(
            'company', 'pay_period').get(pk=payroll_run_id)
        PrivateUserData.can_action(self.request, payroll_run.company.pk)

        employees = payroll_run.employees.all()

        # What each employee is owed and whether they have been paid. The roster alone
        # cannot say either, and every screen reading this — the disbursement modal
        # especially — needs both to tell who is still awaiting payment. Employees added
        # to the run but not yet calculated simply have no record, and read as 0.00.
        records = {
            record.employee_id: record
            for record in PayrollRecord.objects.filter(payroll_run=payroll_run)
            .select_related(*RECORD_SNAPSHOT_SELECT)
        }
        # Held salaries, so the modal can show them and refuse to tick them.
        from service_payroll.utils.utils_payroll.utils_payroll_hold import PayrollHoldUtils
        holds = PayrollHoldUtils.active_holds(payroll_run)

        payroll_employee_data = {}
        for employee in employees:
            record = records.get(employee.pk)
            # What the record was calculated against; the employee's current values only for
            # someone on the run who has not been calculated yet.
            if record:
                location = record_location(record)
                department, designation = record.department, record.designation
            else:
                location = payroll_location(employee)
                department = employee.employee_department
                designation = employee.employee_designation
            hold = holds.get(employee.pk)
            payroll_employee_data[employee.employee_id] = {
                'net_salary': str(to_decimal(getattr(record, 'net_salary', 0))
                                  .quantize(Decimal('0.01'))),
                'is_paid': bool(getattr(record, 'is_paid', False)),
                # Partial disbursement: what has been paid, and what is still owed.
                'amount_paid': str(to_decimal(getattr(record, 'amount_paid', 0))
                                   .quantize(Decimal('0.01'))),
                'outstanding': str(to_decimal(record.outstanding if record else 0)
                                   .quantize(Decimal('0.01'))),
                'payment_status': record.payment_status if record else 'UNPAID',
                'on_hold': hold is not None,
                'hold_id': hold.pk if hold else None,
                'hold_category': hold.get_category_display() if hold else '',
                'hold_reason': hold.reason if hold else '',
                'payment_method': getattr(record, 'payment_method', '') or '',
                'payroll_run': payroll_run.run_name,
                'pay_period': payroll_run.pay_period.period_name,
                'employee_full_name': employee.employee_full_name(),
                'employee_designation': getattr(designation, 'title', None),
                'employee_department': getattr(department, 'name', None),
                'location_id': getattr(location, 'id', None),
                'location_name': getattr(location, 'name', '') or 'Unassigned',
                'location_short_name': getattr(location, 'short_name', '') or ''
            }
        return payroll_employee_data

    @transaction.atomic
    def add_employees_to_run(self, pk):
        """
        Add employees to a run that has already been calculated, and calculate just them.

        Before this, the only way in was to edit the run's employee list and press Calculate,
        which deletes and rebuilds every record — losing every manual edit on the sheet, and
        re-running the whole payroll to add one person.

        Employees can be named directly (``employee_ids``) or taken wholesale from locations
        (``location_ids``). Both go through the same eligibility gate the create-time
        verification uses, so a late addition is held to exactly the rules everyone else was.

        The new records are calculated with the run's own stored settings — the ``include_*``
        flags, the rebate overrides and the skip-loan list it was calculated with — so a
        latecomer is paid by the same rules as the rest of the run rather than by whatever
        the defaults happen to be today.
        """
        payroll_run = get_object_or_404(PayrollRun, pk=pk)
        PrivateUserData.can_action(self.request, payroll_run.company.pk)

        if payroll_run.status not in ['DRAFT', 'CALCULATED']:
            raise ValidationError(
                f"Employees can only be added while a payroll run is in DRAFT or CALCULATED "
                f"status; this run is {payroll_run.status}."
            )

        employee_ids = self.request.data.get('employee_ids') or []
        location_ids = self.request.data.get('location_ids') or []
        if not employee_ids and not location_ids:
            raise ValidationError("Provide employee_ids or location_ids to add.")

        candidates = self._resolve_addable_employees(payroll_run, employee_ids, location_ids)
        if not candidates:
            raise ValidationError(
                "No eligible employee was found to add. They may already be in this pay "
                "period, have no salary structure covering it, or not be employed during it."
            )

        # The verification queryset is a preview; eligibility is enforced here too.
        self._assert_employees_eligible(
            payroll_run.pay_period, candidates, exclude_run_pk=payroll_run.pk,
        )

        payroll_run.employees.add(*candidates)
        # Taking people from a site the run did not cover makes it cover that site, so their
        # records — which snapshot that location — fall inside the run's own location set,
        # and its location filter, bank advice and reports all find them.
        payroll_run.location.add(*{
            location for location in map(payroll_location, candidates) if location
        })

        # A candidate has no live record in this run, but may still have leftovers from one
        # that was removed before the delete cleaned up after itself - a system generated
        # mirror, tax details, arrears this run consumed. The mirror alone fails the
        # (payroll_run, employee) unique key, so clear them before calculating.
        PayrollUtils._reset_calculation_state(payroll_run, employees=candidates)

        added, errors = PayrollUtils.calculate_employees_on_run(payroll_run, candidates)

        self._recalculate_payroll_run_totals(payroll_run)

        self.log_action(
            request=self.request, action='UPDATE', model_name='PayrollRun',
            record_id=str(payroll_run.pk),
            changes={'action': 'ADD_EMPLOYEES',
                     'added': [record.employee_id for record in added],
                     'errors': errors},
        )
        return payroll_run, added, errors

    @staticmethod
    def calculate_employees_on_run(payroll_run, employees):
        """
        Calculate ``employees`` against ``payroll_run``, using the run's own settings.

        Returns ``(records, errors)``. One employee failing does not abort the rest — the
        reason is collected and reported, because a batch that stops at the first bad
        salary structure leaves the operator with a half-calculated run and no list of what
        went wrong.

        The ``include_*`` flags, the rebate overrides and the skip-loan list are read from
        the run rather than from today's defaults, so an employee calculated later is paid
        by the same rules as everyone calculated at the same time as the run.

        No ``request`` is involved. That is deliberate: this is also the entry point for
        the Django admin, which has no DRF request to hand.
        """
        employees = list(employees)
        if not employees:
            return [], []

        settings_by_company = {
            settings.company_id: settings
            for settings in PayrollSettings.objects.filter(
                company_id__in={employee.employee_company_id for employee in employees
                                if employee.employee_company_id}
            )
        }
        rebate_ids = set(
            payroll_run.apply_rebate_for_employees.values_list('pk', flat=True)
        ) if payroll_run.override_rebate_requirement else set()
        skip_loan_ids = set(
            payroll_run.skip_loan_for_employees.values_list('pk', flat=True)
        )

        uncovered = {
            employee.pk: uncovered_message(employee, location)
            for employee, location in uncovered_employees(payroll_run, employees)
        }

        records, errors = [], []
        for employee in employees:
            if employee.pk in uncovered:
                errors.append(uncovered[employee.pk])
                continue
            payroll_settings = settings_by_company.get(employee.employee_company_id)
            if payroll_settings is None:
                errors.append(
                    f"Skipped {employee.employee_id}: no payroll settings configured for "
                    f"their company."
                )
                continue
            try:
                record = PayrollUtils._calculate_employee_payroll(
                    payroll_settings, payroll_run, employee,
                    payroll_run.include_overtime, payroll_run.include_bonuses,
                    payroll_run.include_loans, payroll_run.include_advances,
                    override_rebate=employee.pk in rebate_ids,
                    skip_loan=employee.pk in skip_loan_ids,
                )
                if record:
                    records.append(record)
                else:
                    errors.append(
                        f"Skipped {employee.employee_id}: no active salary structure for "
                        f"this pay period."
                    )
            except Exception as e:
                errors.append(f"Failed to calculate {employee.employee_id}: {e}")

        return records, errors

    @staticmethod
    def recalculate_run_totals(payroll_run):
        """``_recalculate_payroll_run_totals`` without needing a PayrollUtils instance.

        Constructing one is not an option here: ``__init__`` resolves the caller's companies
        and locations off the request, and this runs for the admin and for subset
        recalculations that have no request to give it.
        """
        PayrollUtils._recalculate_payroll_run_totals(payroll_run)

    @staticmethod
    def _reset_calculation_state(payroll_run, employees=None):
        """
        Wipe everything a previous calculation of this run wrote, so it can be rebuilt.

        ``employees`` narrows every step to a subset — that is the whole reason this is a
        function rather than five lines inside ``calculate_payroll_run``. Each of the five
        is run-scoped by default, and a subset recalculation that forgot to narrow even one
        of them would corrupt the employees it was not asked to touch: it would rewind their
        loan and advance balances, hand back arrears they are still holding, or delete their
        records outright.

        ``TaxDetails`` has no unique constraint, so skipping its delete duplicates rows
        rather than failing loudly.
        """
        # Reset what THIS run recorded — never what another run did. Rows are reached
        # through payroll_record, which binds them to this run; pay_period does not,
        # because several runs share one, and manual repayments carry no payroll_record
        # at all and are none of payroll's business.
        PayrollUtils._reverse_run_recoveries(payroll_run, employees=employees)

        # Give back the carried-forward arrears this run collected last time. Payroll
        # records are rebuilt from scratch below, but these rows belong to *earlier* runs
        # and are not — so without this a recalculation collected the same arrears twice.
        outstanding_recovery.reverse_consumption(payroll_run, employees=employees)

        records = payroll_run.payroll_records.all()
        system_generated = payroll_run.payroll_records_system_generated.all()
        tax_details = TaxDetails.objects.filter(payroll_run=payroll_run)
        if employees is not None:
            records = records.filter(employee__in=employees)
            system_generated = system_generated.filter(employee__in=employees)
            tax_details = tax_details.filter(employee__in=employees)

        # Deleting the records cascades their line items and the outstanding rows this
        # run raised.
        records.delete()
        system_generated.delete()
        tax_details.delete()

    @staticmethod
    @payroll_sync.suppress_tracking
    @transaction.atomic
    def recalculate_employees_on_run(payroll_run, employees):
        """
        Rebuild ``employees``' payroll from source, leaving the rest of the run untouched.

        This is what ``calculate_payroll_run`` does, minus the run-wide tail: the status
        flip, the ``include_*`` flags, the fiscal year, and the two per-employee override
        M2Ms all stay exactly as the full calculation left them. Only the named employees'
        records, mirrors, tax details, line items and arrears are torn down and rebuilt,
        and the run totals are re-derived from what survives.

        Manual edits made on the sheet for these employees are discarded — that is the
        point of a recalculation, and the same thing the full Calculate does.

        Returns ``(records, errors)``.
        """
        employees = list(employees)
        if not employees:
            return [], []

        PayrollUtils._reset_calculation_state(payroll_run, employees=employees)
        records, errors = PayrollUtils.calculate_employees_on_run(payroll_run, employees)
        PayrollUtils.recalculate_run_totals(payroll_run)
        payroll_sync.resolve_issues(payroll_run, employees)
        return records, errors

    def addable_employees(self, pk):
        """The employees the picker may offer for this run, already filtered by eligibility."""
        payroll_run = get_object_or_404(PayrollRun, pk=pk)
        PrivateUserData.can_action(self.request, payroll_run.company.pk)

        location_ids = self.request.query_params.getlist('location_ids') or []
        search = self.request.query_params.get('search')

        employees = self._resolve_addable_employees(payroll_run, [], location_ids)
        if search:
            needle = search.lower()
            employees = [
                employee for employee in employees
                if needle in str(employee.employee_id).lower()
                or needle in employee.employee_full_name().lower()
            ]
        return [self._serialize_verification_employee(employee) for employee in employees]

    def _resolve_addable_employees(self, payroll_run, employee_ids, location_ids):
        """Employees who may still be added to this run.

        Reuses the create-time verification rules rather than restating them: the effective
        location is ``employee_salary_location`` falling back to ``employee_working_location``,
        employment must overlap the pay period, a salary structure must cover it, and anyone
        already carried by another run in this pay period is excluded.
        """
        locations = (CompanyLocation.objects.filter(
            id__in=location_ids, company=payroll_run.company,
        ) if location_ids else payroll_run.location.all())

        already_in_period = (
            PayrollRecord.objects
            .filter(payroll_run__pay_period=payroll_run.pay_period)
            .exclude(payroll_run__status='CANCELLED')
            .values_list('employee_id', flat=True)
        )

        queryset = (
            annotate_exit_date(EmployeeBasicInformation.objects)
            .annotate(effective_location=Coalesce(
                'employee_salary_location', 'employee_working_location'))
            .filter(
                employee_company=payroll_run.company,
                effective_location__in=locations,
                employee_status__in=[
                    'Active', 'Resigned', 'On Leave', 'Retired', 'Terminated',
                ],
            )
            .filter(employment_overlap_filter(payroll_run.pay_period))
            .exclude(pk__in=already_in_period)
            .filter(
                salary_assignments__isnull=False,
                salary_assignments__effective_from__lte=payroll_run.pay_period.end_date,
            )
            .filter(
                Q(salary_assignments__effective_to__isnull=True)
                | Q(salary_assignments__effective_to__gte=payroll_run.pay_period.start_date)
            )
            .distinct()
        )

        if employee_ids:
            queryset = queryset.filter(pk__in=employee_ids)
        return list(queryset)

    @staticmethod
    def _reverse_run_recoveries(payroll_run, employees=None):
        """
        Undo the loan repayments and advance recoveries this payroll run recorded.

        Called before a recalculation, so the run can be rebuilt from a clean slate without
        touching any other run's history. Rows are found through ``payroll_record``, which
        binds them to this run; ``pay_period`` does not, because several runs share one.

        ``employees`` narrows the reversal to a subset, which is what the single-record
        recalculation needs: rebuilding one row must not hand back the loan and advance
        balances the other rows in the same run are still holding.

        Statuses are restored to what the record actually supports, not to what it was
        before the status vocabulary grew. A recovered loan reopens to ACTIVE when other
        repayments survive and DISBURSED when none do — reopening it to APPROVED, as this
        used to, would put it outside EmployeeLoan.RECOVERABLE_STATUSES and payroll would
        silently never deduct from it again. Same reasoning for the advance: DISBURSED, not
        the retired PAID.
        """
        if payroll_run.status in ('APPROVED', 'PAID'):
            raise ValidationError(
                "Cannot reverse recoveries for a payroll run that is already "
                f"{payroll_run.status}."
            )

        loan_repayments = LoanRepayment.objects.filter(
            payroll_record__payroll_run=payroll_run
        ).select_related('loan')
        if employees is not None:
            loan_repayments = loan_repayments.filter(
                payroll_record__employee__in=employees
            )
        reversed_loan_ids = set()
        for repayment in loan_repayments:
            loan = repayment.loan
            loan.total_paid -= repayment.amount_paid
            loan.remaining_balance += repayment.amount_paid
            loan.interest_outstanding = (
                (loan.interest_outstanding or Decimal('0.00')) + repayment.interest_amount
            )
            reversed_loan_ids.add(loan.pk)
            loan.save()
        loan_repayments.delete()

        for loan in EmployeeLoan.objects.filter(pk__in=reversed_loan_ids):
            if loan.status == 'COMPLETED' and loan.remaining_balance > 0:
                loan.status = 'ACTIVE' if loan.repayments.exists() else 'DISBURSED'
                loan.save(update_fields=['status'])

        advance_recoveries = AdvanceRecovery.objects.filter(
            payroll_record__payroll_run=payroll_run
        ).select_related('advance')
        if employees is not None:
            advance_recoveries = advance_recoveries.filter(
                payroll_record__employee__in=employees
            )
        for recovery in advance_recoveries:
            advance = recovery.advance
            advance.total_recovered -= recovery.amount_recovered
            # remaining_balance is recalculated by SalaryAdvance.save()
            if (advance.status == 'RECOVERED'
                    and advance.advance_amount - advance.total_recovered > 0):
                advance.status = 'DISBURSED'
            advance.save()
        advance_recoveries.delete()

    @payroll_sync.suppress_tracking
    @transaction.atomic
    def calculate_payroll_run(self,pk):
        try:
            payroll_run = get_object_or_404(PayrollRun, pk=pk)
            PrivateUserData.can_action(self.request,payroll_run.company.pk)
            if payroll_run.status not in ['DRAFT','CALCULATED']:
                raise ValidationError("Payroll run must be in DRAFT/CALCULATED status to calculate")
            errors = []
            # Update status to processing
            payroll_run.calculation_started_at = timezone.now() 
            payroll_run.save()

            payroll_locations = payroll_run.location.all()

            # Get calculation parameters
            calc_data = self.request.data
            include_overtime = calc_data.get('include_overtime', True)
            include_bonuses = calc_data.get('include_bonuses', True)
            include_loans = calc_data.get('include_loans', True)
            include_advances = calc_data.get('include_advances', True)
            allowance_taxable = calc_data.get('allowance_taxable', True)
            overtime_taxable = calc_data.get('overtime_taxable', True)
            bonus_taxable = calc_data.get('bonus_taxable', True)
            override_rebate_requirement = calc_data.get('override_rebate_requirement',False)
            skip_loan_for_employee = calc_data.get('skip_loan_for_employee',False)

            selected_employee_ids_for_rebate = []
            skip_loans_for_employees = []

            if override_rebate_requirement:
                override_rebate_requirement = True
                selected_employee_ids_for_rebate = calc_data.get('apply_rebate_for_employees',[])
            else:
                override_rebate_requirement = False

            if skip_loan_for_employee:
                skip_loan_for_employee = True
                skip_loans_for_employees = calc_data.get('skip_loans_for_employees',[])
            else:
                skip_loan_for_employee = False

            employees = payroll_run.employees.all()

            # Employment can change between create and calculate, so re-check
            # here rather than trusting the create-time validation.
            ineligible_employees = validate_employees_for_pay_period(
                payroll_run.pay_period, employees
            )
            ineligible_employee_ids = {
                employee.pk for employee, _ in ineligible_employees
            }

            # Refused rather than skipped: skipping would delete the employee's record in the
            # reset below and quietly drop them off the sheet. See uncovered_employees.
            uncovered = uncovered_employees(payroll_run, [
                employee for employee in employees if employee.pk not in ineligible_employee_ids
            ])
            if uncovered:
                raise ValidationError({
                    'error': 'Some employees are no longer paid against a location this run '
                             'covers.',
                    'details': [uncovered_message(employee, location)
                                for employee, location in uncovered],
                })

            # Clear everything a previous calculation of this run wrote — never what
            # another run did.
            #
            # A pay period legitimately holds more than one payroll run (see
            # _validate_no_duplicate_employees_in_pay_period below). Scoping this reset by
            # pay_period meant recalculating run #2 unwound and deleted run #1's repayments
            # even when run #1 was already APPROVED and its accrual voucher posted: balances
            # inflated, COMPLETED loans reopened, and the ledger pointed at rows that no
            # longer existed.
            #
            # No `employees` filter: this is the whole-run calculate. The subset variant is
            # recalculate_employees_on_run, which shares this teardown.
            self._reset_calculation_state(payroll_run)



            # Initialize totals
            calculation_summary = {
                'total_employees': 0,
                'total_gross_pay': Decimal('0.00'),
                'total_earned_gross': Decimal('0.00'),
                'total_deductions': Decimal('0.00'),
                'total_net_pay': Decimal('0.00'),
                # Per-employee failures: one entry means one person has no payroll record.
                'calculation_errors': [],
                # Whole-run conditions that cost money but skip nobody. Kept apart because
                # the screen counts `calculation_errors` and says "N employee(s) were
                # skipped" — which read as one skipped employee when what had actually
                # happened was that thirteen sites went without their mess fooding.
                'calculation_warnings': [],
            }

            for employee, reason in ineligible_employees:
                message = f"Skipped employee {employee.employee_id}: {reason}"
                calculation_summary['calculation_errors'].append(message)
                errors.append(message)

            # A mess fooding sheet still in DRAFT means nobody at that location is charged
            # for their meals, and nothing anywhere used to say so.
            mess_fooding_warning = mess_fooding.unready_header_warning(payroll_run)
            if mess_fooding_warning:
                calculation_summary['calculation_warnings'].append(mess_fooding_warning)
                errors.append(mess_fooding_warning)

            fiscal_start_year = ""
            fiscal_end_year = ""
            # Read each company's settings once rather than per employee. The lookup used to
            # sit inside the loop, which is a query per employee and an unhandled DoesNotExist
            # that aborted the whole run for one misconfigured company.
            settings_by_company = {
                settings.company_id: settings
                for settings in PayrollSettings.objects.filter(
                    company_id__in={
                        employee.employee_company_id for employee in employees
                        if employee.employee_company_id
                    }
                )
            }
            # Calculate payroll for each employee
            for employee in employees:
                if employee.pk in ineligible_employee_ids:
                    continue
                override_rebate=False
                skip_loan = False
                payroll_settings = settings_by_company.get(employee.employee_company_id)
                if payroll_settings is None:
                    message = (
                        f"Skipped employee {employee.employee_id}: no payroll settings "
                        f"configured for their company."
                    )
                    calculation_summary['calculation_errors'].append(message)
                    errors.append(message)
                    continue
                fiscal_start_year = payroll_settings.fiscal_start
                fiscal_end_year = payroll_settings.fiscal_end
                if override_rebate_requirement and employee.employee_id in selected_employee_ids_for_rebate:
                    override_rebate = True
                if skip_loan_for_employee and str(employee.employee_id) in skip_loans_for_employees:
                    skip_loan = True
                try:
                    payroll_record= PayrollUtils._calculate_employee_payroll(
                        payroll_settings,payroll_run, employee, include_overtime, include_bonuses,
                        include_loans, include_advances,allowance_taxable,overtime_taxable,
                        bonus_taxable,override_rebate,skip_loan
                    )

                    if payroll_record:
                        calculation_summary['total_employees'] += 1
                        calculation_summary['total_gross_pay'] += payroll_record.gross_salary
                        calculation_summary['total_earned_gross'] += payroll_record.earned_gross
                        calculation_summary['total_deductions'] += payroll_record.total_deductions
                        calculation_summary['total_net_pay'] += payroll_record.net_salary

                    else:
                        calculation_summary['calculation_errors'].append(
                            f"Failed to calculate payroll for employee {employee.employee_id}: No active salary structure"
                        )
                        errors.append(f"No salary Structure for employee : {employee.employee_id}")
                except Exception as e:
                    message = f"Error calculating payroll for employee {employee.employee_id}: {str(e)}"
                    calculation_summary['calculation_errors'].append(message)
                    # Also surface it in `errors`, which is what the response shows the user.
                    # A per-employee failure used to be recorded only in calculation_summary
                    # and so never reached the screen.
                    errors.append(message)

            # A run that produced nothing is not calculated. Leaving the status at CALCULATED
            # would let it be finalized and approved with no records behind it.
            if calculation_summary['total_employees'] == 0:
                raise ValidationError({
                    'error': 'No payroll records could be calculated for this run.',
                    'details': (
                        calculation_summary['calculation_errors']
                        + calculation_summary['calculation_warnings']
                    ) or ['No eligible employees were found for this payroll run.'],
                })

            #rebate checking
            if override_rebate_requirement:
                payroll_run.override_rebate_requirement = True
                payroll_run.apply_rebate_for_employees.set(EmployeeBasicInformation.objects.filter(employee_id__in=selected_employee_ids_for_rebate))
            else:
                payroll_run.override_rebate_requirement = False

            if skip_loan_for_employee:
                payroll_run.skip_loan_for_employee = True
                payroll_run.skip_loan_for_employees.set(EmployeeBasicInformation.objects.filter(employee_id__in=skip_loans_for_employees))
            else:
                payroll_run.skip_loan_for_employee = False
                
            #fiscal year
            payroll_run.fiscal_start_year = fiscal_start_year
            payroll_run.fiscal_end_year = fiscal_end_year
            # Update payroll run totals
            payroll_run.total_employees = calculation_summary['total_employees']
            payroll_run.total_gross_pay = calculation_summary['total_gross_pay']
            payroll_run.total_earned_gross = calculation_summary['total_earned_gross']
            payroll_run.total_deductions = calculation_summary['total_deductions']
            payroll_run.total_net_pay = calculation_summary['total_net_pay']
            #storing system generated copy
            payroll_run.total_employees_system_generated = calculation_summary['total_employees']
            payroll_run.total_gross_pay_system_generated = calculation_summary['total_gross_pay']
            payroll_run.total_earned_gross_system_generated = calculation_summary['total_earned_gross']
            payroll_run.total_deductions_system_generated = calculation_summary['total_deductions']
            payroll_run.total_net_pay_system_generated = calculation_summary['total_net_pay']

            payroll_run.status = 'CALCULATED'
            payroll_run.calculation_completed_at = timezone.now()
            payroll_run.include_overtime = include_overtime
            payroll_run.include_bonuses = include_bonuses
            payroll_run.include_loans = include_loans
            payroll_run.include_advances = include_advances
            payroll_run.save()
            # Every record now reflects its inputs as they stand.
            payroll_sync.resolve_issues(payroll_run)

            return payroll_run,calculation_summary,calc_data,errors

        except Exception:
            raise

    def _validate_no_duplicate_employees_in_pay_period(self, payroll_run):
        """
        A pay period can have more than one payroll run. Ensure no employee
        in this payroll run already exists in another (non-cancelled) payroll
        run for the same pay period before it gets finalized.
        """
        employee_ids = list(
            PayrollRecord.objects.filter(payroll_run=payroll_run)
            .values_list('employee_id', flat=True)
        )
        if not employee_ids:
            return

        conflicting_records = PayrollRecord.objects.filter(
            payroll_run__pay_period=payroll_run.pay_period,
            employee_id__in=employee_ids
        ).exclude(payroll_run=payroll_run).exclude(payroll_run__status='CANCELLED').select_related('employee', 'payroll_run')

        if conflicting_records.exists():
            conflicts = [
                f"{record.employee.employee_id} ({record.employee.employee_full_name()}) "
                f"is already in payroll run '{record.payroll_run.run_name}' (ID: {record.payroll_run.pk})"
                for record in conflicting_records
            ]
            raise ValidationError(
                {"error": "Duplicate employees found across payroll runs for this pay period", "details": conflicts}
            )

    def finalize(self,pk):
        with transaction.atomic():
            payroll_run = get_object_or_404(PayrollRun, pk=pk)
            PrivateUserData.can_action(self.request,payroll_run.company.pk)
            if payroll_run.status != 'CALCULATED':
                raise ValidationError("Payroll run must be calculated before finalization")

            self._validate_no_duplicate_employees_in_pay_period(payroll_run)

            payroll_run.status = 'FINALIZED'
            payroll_run.finalized_at = timezone.now()
            payroll_run.save()

        # ERP calls are made outside the DB transaction so the connection
        # isn't held open across a slow/blocking external HTTP call. On
        # failure, explicitly revert the status in its own transaction.
        try:
            exists = ERPSignatoryClient().check_existing_layers(
                task_type='payroll_run',
                hrm_object_id=payroll_run.pk,
            )
            if exists:
                ERPSignatoryClient().reset_approvals(
                    task_type='payroll_run',
                    hrm_object_id=payroll_run.pk,
                )
            else:
                self._push_erp_signatory(payroll_run.id)
        except Exception:
            with transaction.atomic():
                payroll_run.refresh_from_db()
                payroll_run.status = 'CALCULATED'
                payroll_run.finalized_at = None
                payroll_run.save()
            raise

        return payroll_run

    def _push_erp_signatory(self, payroll_id):
        payroll = PayrollRun.objects.select_related('company').get(pk=payroll_id)
        if payroll.status != 'FINALIZED':
            return
        company = payroll.company
        if not company:
            raise ValueError(
                f"Cannot route payroll run {payroll_id} to ERP signatory engine: "
                f"has no company."
            )
        employee_id = self.request.user.username

        ERPSignatoryClient().create_approvals(
            task_type='payroll_run',
            hrm_object_id=payroll.pk,
            company_id=company.id,
            submitter_employee_id=employee_id,
            status='pending'
        )
    
    
    @payroll_sync.suppress_tracking
    @transaction.atomic
    def mark_as_paid(self, request, payroll_run, employee_ids, payment_date, send_emails,
                     disbursement=None, amounts=None):
        """
        Pay some or all of an approved payroll run, and record the money movement in ERP.

        Atomic, and the ERP voucher is posted *before* anything is marked paid. That order is
        the entire guarantee: if ERP refuses or cannot be reached, the exception leaves the
        atomic block, every is_paid write rolls back, and the run stays unpaid. A payroll
        marked paid with no voucher would be money out of the business with no accounting
        record, and nothing downstream would ever notice.

        Blocking on purpose. The accrual posts from a Celery task because it runs inside a
        call ERP itself made; this one runs in an ordinary user request, where waiting for
        the answer is exactly what should happen.

        ``disbursement`` is the payment instruction — method, accounts, cheque details,
        per-employee overrides — as described in
        :func:`~service_payroll.utils._utils_erp_accounting.utils_disbursement_instruction.build_instruction`.
        It replaces the lone ``erp_bank_account_id`` this used to take, which was the only
        choice there was back when an employee with bank details was paid by bank and that
        was the whole of the decision. Omitting it falls back to the company's disbursement
        settings, so an old caller still works and pays the way that company configured.

        ``amounts`` (``{employee_id: amount}``) pays part of what someone is owed; anyone
        not named is paid their whole outstanding balance, which is all an older caller
        ever asks for. A part-payment is recorded in ``PayrollRecordPayment`` and added to
        ``amount_paid``; the record only becomes ``is_paid`` — and only then are its
        overtime and bonus marked paid, its payslip emailed — once the whole net salary is
        covered. See ``utils_payroll_disbursement``.

        Held salaries are never paid. Naming a held employee refuses the batch; "pay
        everyone" simply leaves them out, and says so in the returned summary.

        Returns ``{'paid': [...], 'part_paid': [...], 'skipped_on_hold': [...]}`` of
        employee ids, or ``None`` when nobody in the request was left to pay.
        """
        from service_payroll.utils.utils_payroll.utils_payroll_disbursement import (
            PayrollDisbursementUtils,
        )
        from service_payroll.utils.utils_payroll.utils_payroll_hold import PayrollHoldUtils

        try:
            PrivateUserData.can_action(self.request,payroll_run.company.pk)
            payroll_employees = EmployeeBasicInformation.objects.filter(
                employee_id__in=PayrollRecord.objects.filter(payroll_run=payroll_run).values_list('employee_id', flat=True)
            )

            if employee_ids:
                requested_employees = EmployeeBasicInformation.objects.filter(employee_id__in=employee_ids)
            else:
                requested_employees = payroll_employees

            # Settle who is actually being paid before doing anything, so the voucher covers
            # exactly the records this call will mark paid — and so an all-already-paid call
            # returns instead of falling through the loop.
            #
            # Locked for the transaction, in primary-key order so two batches over the same
            # people queue rather than deadlock. Amounts are checked against what each
            # record still owes, and two disbursers part-paying the same salary at once
            # would otherwise both read the same balance and pay it twice between them.
            records_to_pay = sorted(
                PayrollRecord.objects
                .select_for_update(of=('self',))
                .filter(payroll_run=payroll_run, employee__in=requested_employees, is_paid=False)
                .select_related('employee')
                .order_by('pk'),
                key=lambda record: record.employee.employee_id,
            )

            # A held salary is never paid. Asking for someone by name who is held is a
            # mistake worth stopping on; "pay everyone" means everyone who may be paid.
            held = PayrollHoldUtils.active_hold_employee_ids(payroll_run)
            skipped_on_hold = sorted(r.employee_id for r in records_to_pay if r.employee_id in held)
            if skipped_on_hold and employee_ids:
                PayrollHoldUtils.assert_not_held(payroll_run, skipped_on_hold)
            records_to_pay = [r for r in records_to_pay if r.employee_id not in held]
            if not records_to_pay:
                return None

            # Resolved and checked *before* the voucher is posted, never after. A refusal
            # raised below this point rolls back every HRM write, but ERP's voucher is an
            # HTTP call to another service and is already committed — and the remedy for
            # every check in here ("take these people off the batch", "use another
            # advice") changes the employee set, which changes `build_batch_seq`. So the
            # corrected retry is a *different* batch: ERP posts a second voucher and the
            # first is orphaned, committed there with no ERPVoucherReference row here to
            # reconcile it against. A check whose remedy changes the batch cannot live
            # after the batch has been posted.
            advice = self._resolve_bank_advice(
                payroll_run, records_to_pay, disbursement)
            # Checked here for the same reason: a refused amount changes the batch.
            pay_amounts = PayrollDisbursementUtils.clean_amounts(
                records_to_pay, amounts, advice)

            self._post_disbursement_to_erp(
                payroll_run, records_to_pay, payment_date, disbursement,
                amounts=pay_amounts,
            )
            paid_by = EmployeeBasicInformation.objects.filter(
                employee_id=self._acting_employee_id()).first()

            # Read once, outside the loop. It used to be bound inside it, so a call where
            # every record was already paid raised NameError at the send-emails check below.
            environment = os.environ.get('PROJECT_ENVIRONMENT')

            email_payloads = []
            fully_paid, part_paid = [], []
            for email_index, payroll_record in enumerate(records_to_pay):
                employee = payroll_record.employee
                amount = pay_amounts[str(employee.employee_id)]
                is_final = PayrollDisbursementUtils.apply_payment(payroll_record, amount)
                payroll_record.payment_date = payment_date
                # skip_recalculate: the payment must not re-derive the net salary it is
                # paying. The record was approved; its figures are settled.
                payroll_record.save(
                    update_fields=['is_paid', 'payment_date', 'amount_paid', 'updated_at'],
                    skip_recalculate=True,
                )
                PayrollDisbursementUtils.record_payment(
                    payroll_record, amount, payment_date,
                    advice=advice, paid_by=paid_by, is_final=is_final,
                )
                if not is_final:
                    # Part of the salary. Overtime and bonus stay unpaid, the mirror record
                    # stays unpaid and no payslip goes out until the last part is paid.
                    part_paid.append(employee.employee_id)
                    AuditLogMixin().log_action(
                        request=request,
                        action='UPDATE',
                        model_name='PayrollRun',
                        record_id=str(payroll_record.pk),
                        changes={
                            'action': 'PARTIAL_PAYMENT',
                            'payment_date': str(payment_date),
                            'employee_id': employee.employee_id,
                            'amount': str(amount),
                            'amount_paid': str(payroll_record.amount_paid),
                            'outstanding': str(payroll_record.outstanding),
                        },
                    )
                    continue
                fully_paid.append(employee.employee_id)
                payroll_record_system_generated = PayrollRecordSystemGenerated.objects.filter(payroll_run=payroll_run,employee=employee).first()
                overtime_line_items = PayrollLineItem.objects.filter(
                    payroll_record=payroll_record,
                    line_item_type=f'MONTHLY-OVERTIME-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
                    overtime_record__isnull=False
                ).select_related('overtime_record')
                overtime_records = []
                for item in overtime_line_items:
                    if item.overtime_record and item.overtime_record.status != 'PAID':
                        item.overtime_record.status = 'PAID'
                        overtime_records.append(item.overtime_record)
                if overtime_records:
                    OvertimeRecord.objects.bulk_update(overtime_records, ['status'])
                
                bonus_line_items = PayrollLineItem.objects.filter(
                    payroll_record=payroll_record,
                    line_item_type=f'MONTHLY-BONUS-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
                    bonus_record__isnull=False
                ).select_related('bonus_record')
                
                bonus_records = []
                for item in bonus_line_items:
                    if item.bonus_record and item.bonus_record.status != 'PAID':
                        item.bonus_record.status = 'PAID'
                        bonus_records.append(item.bonus_record)
                
                if bonus_records:
                    BonusRecord.objects.bulk_update(bonus_records, ['status'])
                # Guarded: this record is a parallel copy that may not exist for every
                # employee, and an AttributeError here would now roll back a voucher ERP has
                # already posted.
                if payroll_record_system_generated:
                    payroll_record_system_generated.is_paid = True
                    payroll_record_system_generated.payment_date = payment_date
                    payroll_record_system_generated.save()
                    
                if send_emails and environment == 'production':
                    payload = PayrollUtils._build_payroll_email_payload(
                        self.request, payroll_record.employee, payroll_record
                    )
                    if payload:
                        email_payloads.append(payload)

                payment_method_results = {'created': 0, 'failed':0,'errors': []}
                try:
                    employee = payroll_record.employee
                    if not PaymentMethod.objects.filter(employee=employee).exists():

                        if EmployeeBankInformation.objects.filter(employee_id=employee).exists():
                            bank_info = EmployeeBankInformation.objects.get(employee_id=employee)
                            payment_method,created = PaymentMethod.objects.update_or_create(
                                employee=employee,
                                method_type = PaymentMethod.MethodType.BANK,
                                is_primary = True
                            )
                            payment_method.credentials = {
                                'bank_name':bank_info.bank_name,
                                'branch_name':bank_info.branch_name,
                                'bank_address':bank_info.bank_address,
                                'account_holder_name':bank_info.account_holder_name,
                                'account_number':bank_info.account_number,
                                'account_type':bank_info.account_type
                            }
                            payment_method.save()
                        else:
                            payment_method,created = PaymentMethod.objects.update_or_create(
                                employee=employee,
                                method_type = PaymentMethod.MethodType.CASH,
                                is_primary = False
                            )

                        if created:
                            payment_method_results['created'] += 1

                except Exception as e:
                    payment_method_results['failed'] += 1
                    payment_method_results['errors'].append(f"{payroll_record.employee.employee_id}: {str(e)}")   
                audit_logs = AuditLogMixin()
                audit_logs.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='PayrollRun',
                    record_id=str(payroll_record.pk),
                    changes={
                        'action': 'MARK_AS_PAID',
                        'payment_date': str(payment_date),
                        'employee_id':payroll_record.employee.employee_id,
                        'employee_full_name':payroll_record.employee.employee_full_name(),
                        'overtime_records_updated': len(overtime_records),
                        'bonus_records_updated': len(bonus_records),
                        'payment_method_created': payment_method_results['created'],
                        'payment_method_failed':payment_method_results['failed']
                    }
                )
            if email_payloads and environment == 'production':
                for chunk_index, chunk_start in enumerate(range(0, len(email_payloads), CHUNK_SIZE)):
                    chunk = email_payloads[chunk_start:chunk_start + CHUNK_SIZE]
                    send_payroll_email_chunk.apply_async(
                        args=[chunk],
                        countdown=chunk_index * CHUNK_STAGGER_SECONDS,
                    )

            self._settle_bank_advice(advice, payroll_run, records_to_pay)

            payroll_records_paid = PayrollRecord.objects.filter(payroll_run=payroll_run,is_paid=True)
            payroll_employee_counts = payroll_employees.count()
            payroll_records_paid_counts = payroll_records_paid.count()

            # PAID only once every record is paid in full — so never while a salary is on
            # hold, or only part of one has been paid.
            if payroll_employee_counts == payroll_records_paid_counts:
                payroll_run.status = 'PAID'
                payroll_run.save()

            return {
                'paid': fully_paid,
                'part_paid': part_paid,
                'skipped_on_hold': skipped_on_hold,
            }

        except (ERPAccountingError, DjangoValidationError, DRFValidationError):
            # Let these through with their message intact. ERP's text names the account to
            # set or the employees to assign; wrapping it in "Error marking payroll as paid:"
            # buries the only part anyone can act on.
            raise
        except Exception as e:
            raise Exception(f"Error marking payroll as paid: {str(e)}")

    def _acting_employee_id(self):
        """
        The employee id of whoever is making this request.

        ERP records them as the voucher's submitter, and its approval chain notifies them
        when the voucher is posted. Best-effort: an unresolvable user means ERP falls back
        to naming someone else, which is a cosmetic problem, not a reason to refuse a
        payment.
        """
        username = getattr(getattr(self.request, 'user', None), 'username', None)
        return str(username) if username else ''

    def _post_disbursement_to_erp(self, payroll_run, records_to_pay, payment_date,
                                  disbursement=None, amounts=None):
        """
        Post one voucher per payment method in this batch, and record each result.

        Called before any is_paid write, inside mark_as_paid's transaction, so a refusal
        here leaves the payroll untouched.

        Reference rows are written in the same transaction as the payment. If a later
        failure rolls HRM back after ERP committed one or more vouchers, the retry uses
        the same batch key for each method and ERP returns those vouchers instead of
        posting them again.

        No FAILED reference row is written on the way out, unlike the accrual task. Nothing
        would survive to read it — the write would be inside the transaction that is about to
        roll back — and nothing needs to: this call is synchronous, so the error reaches the
        person who pressed pay, in their own response, immediately. The FAILED row exists for
        the accrual precisely because no one is watching that one.
        """
        from service_payroll.models import ERPVoucherReference
        from service_payroll.utils._utils_erp_accounting.utils_disbursement_instruction import (
            build_instruction,
        )
        from service_payroll.utils._utils_erp_accounting.utils_erp_accounting_client import (
            ERPAccountingClient,
        )
        from service_payroll.utils._utils_erp_accounting.utils_payroll_accounting import (
            build_disbursement_payload,
        )
        from service_payroll.utils._utils_erp_accounting.utils_voucher_reference import (
            disbursement_source_id, record_posted,
        )

        instruction = build_instruction(
            payroll_run, disbursement,
            employees=[record.employee for record in records_to_pay],
        )
        # A part-payment carries its own amounts and batch key; a full payment passes
        # neither and is built exactly as it always was.
        batch_seq = None
        if amounts is not None:
            from service_payroll.utils.utils_payroll.utils_payroll_disbursement import (
                PayrollDisbursementUtils,
            )
            batch_seq = PayrollDisbursementUtils.batch_seq_for(
                payment_date, records_to_pay, amounts)
        payload = build_disbursement_payload(
            payroll_run, records_to_pay, instruction, payment_date,
            submitted_by_employee_id=self._acting_employee_id(),
            amounts=amounts, batch_seq=batch_seq,
        )
        # One journal entry has one voucher type. Split mixed batches by payment method,
        # retaining the original batch key for a single-method payment. The method suffix
        # gives each voucher in a mixed batch its own stable ERP idempotency key.
        rows_by_method = {}
        records_by_id = {str(record.employee.employee_id): record for record in records_to_pay}
        for row in payload['employees']:
            if Decimal(str(row['net_salary'])) == 0:
                # ERP writes no line for zero pay. It must not produce an otherwise
                # empty method voucher just because another method has a real payment.
                records_by_id[str(row['employee_id'])].payment_method = row['payment_method']
                continue
            rows_by_method.setdefault(row['payment_method'], []).append(row)
        if not rows_by_method:
            raise DjangoValidationError(
                'Every employee in this batch has a net salary of zero, '
                'so there is nothing to disburse.'
            )
        responses = []
        for method in ('BANK', 'CASH', 'CHEQUE'):
            rows = rows_by_method.get(method)
            if not rows:
                continue
            method_payload = dict(payload)
            method_payload['employees'] = rows
            if len(rows_by_method) > 1:
                method_payload['batch_seq'] = f"{payload['batch_seq']}-{method.lower()}"
            method_records = [records_by_id[str(row['employee_id'])] for row in rows]
            response = ERPAccountingClient().post_disbursement(method_payload)
            record_posted(
                source_type=ERPVoucherReference.SOURCE_PAYROLL_DISB,
                source_id=disbursement_source_id(payroll_run.pk, method_payload['batch_seq']),
                response=response, company=payroll_run.company,
            )
            # Each record points at the voucher that actually paid it.
            self._stamp_payment_method(method_records, method_payload)
            responses.append(response)
        return responses[0] if len(responses) == 1 else responses

    @staticmethod
    def _resolve_bank_advice(payroll_run, records_to_pay, disbursement):
        """
        The advice this batch is being paid against, once it is known to be payable.

        Pure: it validates and returns, and writes nothing. That split is the point —
        see the call site in :meth:`mark_as_paid`, which runs this *before* the ERP
        voucher is posted because the remedy for every refusal below changes the
        employee set, and a changed employee set is a different batch to ERP.

        Optional in the sense that an advice is not required to pay a payroll — a
        company may pay by cash, or hand the bank a letter it wrote itself. But when one
        *was* used, the link is what lets the run page show
        "advice TCL/TBL/SALARY/2025-26/0007 → batch a91f… → voucher JV-00412" as one
        chain.

        Raises rather than warns throughout: every condition here means somebody picked
        the wrong letter or the wrong people, and paying against the wrong advice is
        precisely the mistake this exists to catch.
        """
        from service_payroll.models import BankAdvice

        advice_id = (disbursement or {}).get('bank_advice_id')
        if not advice_id:
            return None

        # Locked for the caller's transaction. Two disbursers paying the same advice at
        # once would otherwise both read it as still payable and both settle it, and the
        # second would overwrite the first's batch. The lock is held across the blocking
        # ERP call, which is the cost; the contended row is one advice, which is why it
        # is affordable.
        advice = (BankAdvice.objects.select_for_update()
                  .filter(pk=advice_id).first())
        if advice is None:
            raise DjangoValidationError(f"Bank advice '{advice_id}' does not exist.")
        if advice.payroll_run_id != payroll_run.pk:
            raise DjangoValidationError(
                f"Bank advice {advice.reference_no} was raised for a different "
                f"payroll run.")
        if advice.status == BankAdvice.STATUS_CANCELLED:
            raise DjangoValidationError(
                f'Bank advice {advice.reference_no} has been cancelled.')
        if advice.status == BankAdvice.STATUS_DISBURSED:
            # An advice carries one `disbursement_batch_seq`, and the disbursement
            # report keys its letter column on (run, batch_seq). Paying a second batch
            # against a settled advice would overwrite that one value, so the first
            # batch's rows would quietly lose the letter they were paid under.
            raise DjangoValidationError(
                f'Bank advice {advice.reference_no} has already been disbursed under '
                f'batch {advice.disbursement_batch_seq or "an earlier batch"}. Raise a '
                f'new advice for anyone still to be paid, or reverse the payroll run.')

        # `employee_id` is the employee *code* on both sides — EmployeeBasicInformation
        # uses a CharField primary key — so these compare directly, and reading the
        # advice side with values_list loads no employee rows.
        advised = set(advice.lines.values_list('employee_id', flat=True))
        strangers = sorted({record.employee_id for record in records_to_pay} - advised)
        if strangers:
            shown = ', '.join(strangers[:5])
            if len(strangers) > 5:
                shown += f' and {len(strangers) - 5} more'
            raise DjangoValidationError(
                f'{len(strangers)} employee(s) in this batch are not on bank advice '
                f'{advice.reference_no}: {shown}. The bank was never instructed to pay '
                f'them under this letter, so the advice and the payment would disagree '
                f'about who was paid. Take them out of the batch, or pay them against '
                f'the advice that lists them.')

        return advice

    @staticmethod
    def _settle_bank_advice(advice, payroll_run, records_to_pay):
        """
        Retire the advice — but only once the batch has actually finished it.

        A batch is allowed to be a *subset* of the letter. ``records_to_pay`` excludes
        anyone already paid, so a retry after a partial payment is a subset by
        construction, and ERP drops zero-net employees from the voucher anyway. Refusing
        a subset would make an advice permanently unpayable the moment one person on it
        was paid by any route.

        But an advice may only be retired *once*, because it carries a single
        ``disbursement_batch_seq``. So the flip to DISBURSED waits until no line on this
        letter has an unpaid record left: a partial batch leaves the advice ISSUED and
        the next batch finishes it. Without that wait, the first half of a deliberately
        split payment would settle the advice and the guard in
        :meth:`_resolve_bank_advice` would then refuse the second half.

        Known limitation: when a letter is settled across two batches, this records only
        the last one. The per-record ``PayrollRecord.disbursement_batch_seq`` carries the
        full truth; a join table to say it twice on the advice is not worth the weight.
        """
        if advice is None:
            return

        from service_payroll.models import BankAdvice, PayrollRecord

        # Runs after the loop above has saved is_paid, so this sees the current batch.
        outstanding = PayrollRecord.objects.filter(
            payroll_run=payroll_run,
            employee_id__in=advice.lines.values_list('employee_id', flat=True),
            is_paid=False,
        ).exists()
        if outstanding:
            return

        # The batch seq is on the records `_stamp_payment_method` has just stamped,
        # which is the same value ERP keyed the voucher on.
        batch_seq = next((record.disbursement_batch_seq for record in records_to_pay
                          if record.disbursement_batch_seq), '')
        advice.status = BankAdvice.STATUS_DISBURSED
        advice.disbursement_batch_seq = batch_seq
        advice.save(update_fields=['status', 'disbursement_batch_seq', 'updated_at'])

    @staticmethod
    def _stamp_payment_method(records_to_pay, payload):
        """Record the method, funding account and batch on each record being paid."""
        from service_payroll.models import PayrollRecord

        batch_seq = payload['batch_seq']
        batch_bank = payload.get('erp_bank_account_id') or ''
        batch_cash = payload.get('erp_cash_account_id') or ''
        by_employee = {row['employee_id']: row for row in payload['employees']}

        for record in records_to_pay:
            row = by_employee.get(record.employee.employee_id)
            if not row:
                # Zero net salary: ERP drops these from the voucher, so there is no funding
                # account to name. The record is still being marked paid — nothing is owed.
                continue
            method = row['payment_method']
            record.payment_method = method
            record.paid_from_account_id = (
                (row.get('erp_cash_account_id') or batch_cash) if method == 'CASH'
                else (row.get('erp_bank_account_id') or batch_bank)
            )
            record.disbursement_batch_seq = batch_seq

        PayrollRecord.objects.bulk_update(
            records_to_pay,
            ['payment_method', 'paid_from_account_id', 'disbursement_batch_seq'],
        )

    @staticmethod
    def _recalculate_payroll_run_totals(payroll_run):

        records = payroll_run.payroll_records.all()

        payroll_run.total_employees = records.count()
        payroll_run.total_gross_pay = Decimal(sum(record.gross_salary for record in records)).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        payroll_run.total_earned_gross = Decimal(sum(record.earned_gross for record in records)).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        payroll_run.total_deductions = Decimal(sum(record.total_deductions for record in records)).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        payroll_run.total_net_pay = Decimal(sum(record.net_salary for record in records)).quantize(Decimal('1'), rounding=ROUND_HALF_UP)

        # Re-derive the "as calculated" mirror totals too. Only calculate_payroll_run used
        # to write these, from its own running sum, so every partial change since — adding
        # an employee, deleting a record, recalculating one row — left them describing a
        # set of mirror rows that no longer existed.
        system_records = payroll_run.payroll_records_system_generated.all()
        payroll_run.total_employees_system_generated = system_records.count()
        payroll_run.total_gross_pay_system_generated = Decimal(sum(record.gross_salary for record in system_records)).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        payroll_run.total_earned_gross_system_generated = Decimal(sum(record.earned_gross for record in system_records)).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        payroll_run.total_deductions_system_generated = Decimal(sum(record.total_deductions for record in system_records)).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        payroll_run.total_net_pay_system_generated = Decimal(sum(record.net_salary for record in system_records)).quantize(Decimal('1'), rounding=ROUND_HALF_UP)

        # Validate payroll run totals
        calculated_net_total = payroll_run.total_gross_pay - payroll_run.total_deductions
        if abs(calculated_net_total - payroll_run.total_net_pay) > Decimal('0.50'):  # Allow small rounding differences
            print(f"WARNING: Payroll run total mismatch - "
                f"Gross ({payroll_run.total_gross_pay}) - Deductions ({payroll_run.total_deductions}) = {calculated_net_total} "
                f"but Total Net Pay is {payroll_run.total_net_pay}")
        
        payroll_run.save()
        
        print(f"Payroll run totals recalculated: {payroll_run.total_employees} employees, "
            f"Gross: {payroll_run.total_gross_pay}, Net: {payroll_run.total_net_pay}")
        
    def _export_hierarchical_excel(self, hierarchical_data, filename_base, payroll_run=None,
                                   extra_non_editable_columns=None):
        """
        Export payroll data to Excel with single header row for bulk update compatibility

        extra_non_editable_columns carries the dynamic columns the caller knows are
        system owned (tax and regular deductions and their carry forward), which the
        bulk update recalculates and therefore refuses to take from the sheet.

        payroll_run, when the export is scoped to a single run, orders the deduction
        columns the way the engine applied them instead of alphabetically. The sheet is
        re-uploaded through bulk_update_from_excel, so this order has to match the record
        sheet's column for column.
        """

        # Define non-editable columns for bulk update
        non_editable_columns = {
            'S/N', 'Employee ID', 'Name', 'Designation', 'Joining Date',
            'Work Days',
            'Gross Salary', 'Total Days', 'Holiday', 'Overtime Hours',
            'Total Benefits', 'Gross Pay', 'Total Income', 'Adjust',
            'Total Deductions', 'Net Wages', 'Total Leave', 'Total Outstanding'
        }
        non_editable_columns.update(extra_non_editable_columns or set())

        # Add non-editable patterns. The arrears-owed prefix covers every dynamic name the
        # snapshot can produce - it is a balance carried in from an earlier period, not
        # something this sheet may change.
        non_editable_patterns = [
            'Paid Outstanding', 'Leave', outstanding_recovery.ARREARS_OWED_PREFIX,
        ]
        
        if not hierarchical_data:
            return Response({"error": "No data to export"}, status=status.HTTP_400_BAD_REQUEST)
        
        sample_row = hierarchical_data[0]
        all_columns = list(sample_row.keys())
        
        # Build ordered column list based on logical grouping (same order as hierarchical but flat)
        ordered_columns = []
        
        # 1. General Information
        general_info_cols = ['S/N', 'Employee ID', 'Name', 'Designation', 'Joining Date']
        for col in general_info_cols:
            if col in all_columns:
                ordered_columns.append(col)
        
        # 2. Base Salary
        if 'Gross Salary' in all_columns:
            ordered_columns.append('Gross Salary')
        
        # 3. Attendance
        attendance_cols = ['Total Days', 'Work Days', 'Present', 'Half Day', 'Late', 'Absent', 'Holiday']
        if 'Overtime Hours' in all_columns:
            attendance_cols.append('Overtime Hours')
        for col in attendance_cols:
            if col in all_columns:
                ordered_columns.append(col)
        
        # 4. Leave (dynamic)
        leave_cols = []
        for col in all_columns:
            if (col.endswith('Leave') and col != 'Total Leave') or col in ['Annual Leave', 'Casual Leave', 'Sick Leave']:
                leave_cols.append(col)
        leave_cols = sorted(leave_cols)
        if 'Total Leave' in all_columns:
            leave_cols.append('Total Leave')
        ordered_columns.extend(leave_cols)
        
        # 5. Allowances and Benefits (dynamic)
        allowance_cols = []
        for col in all_columns:
            if col in ['Mobile Allowance', 'Non-Paid Overtime', 'Happy Bonus']:
                allowance_cols.append(col)
            elif any(keyword in col.lower() for keyword in ['allowance', 'bonus']) and \
                col not in ['Total Benefits', 'Overtime Hours'] and \
                col not in ordered_columns:
                allowance_cols.append(col)
            elif 'Overtime' in col and col not in ['Overtime Hours'] and col != 'Non-Paid Overtime' and col not in ordered_columns:
                allowance_cols.append(col)
        
        allowance_cols = sorted(allowance_cols)
        if 'Total Benefits' in all_columns:
            allowance_cols.append('Total Benefits')
        ordered_columns.extend(allowance_cols)
        
        # 6. Gross Pay
        if 'Gross Pay' in all_columns:
            ordered_columns.append('Gross Pay')
        
        # The order the engine actually applied the deductions in, when this export is
        # scoped to one run. Alphabetical order made the downloaded sheet disagree with the
        # on-screen one column for column — and this file is re-uploaded through
        # bulk_update_from_excel, so the operator is reconciling the two by eye.
        from service_payroll.utils.utils_payroll.deductions import ordering as deduction_ordering
        engine_order = (deduction_ordering.deduction_column_order(payroll_run)
                        if payroll_run else {})
        flat_deduction_order = deduction_ordering.flatten(engine_order)
        carried_forward_order = [
            f'{deduction_ordering.CARRIED_FORWARD_PREFIX}{key}'
            for key in flat_deduction_order
        ]

        # 7. Attendance Deductions
        # Read from the rule engine's registry rather than a hand-written pair, so a
        # company that prices half days or unpaid leave gets those columns too - a
        # description missing from here falls through to "other deductions" and lands
        # in a different section of every export.
        attendance_ded_cols = []
        for col in all_columns:
            if col in attendance_rules.ALL_ATTENDANCE_DESCRIPTIONS:
                attendance_ded_cols.append(col)
        ordered_columns.extend(deduction_ordering.order_within_family(
            attendance_ded_cols,
            engine_order.get(deduction_ordering.ATTENDANCE_FAMILY, []),
        ))
        
        # 8. Total Income
        if 'Total Income' in all_columns:
            ordered_columns.append('Total Income')

        # 8b. Arrears already owed when the period opened. Placed here, between Total Income
        # and the deductions, so the row reads "you owed this much coming in, here is what we
        # could take" - and deliberately *outside* the Adv..Adjust span the other builders
        # sum, because this is a balance and not a deduction.
        ordered_columns.extend(sorted(
            col for col in all_columns
            if col.startswith(outstanding_recovery.ARREARS_OWED_PREFIX)
        ))

        # 9. Other Deductions (dynamic)
        other_deductions_cols = []
        for col in all_columns:
            # Balances, not deductions, and both are placed by their own section — the
            # owed snapshot at 8b above and the carried-forward columns at 12 below.
            #
            # The keyword branch at the end of this loop matches on substrings, so it
            # claimed 'Owed: Personal Loan' and 'Outstanding Personal Loan' ("loan"),
            # 'Owed: Outstanding Mess Fooding' ("mess"), and anything ending in
            # "Deduction". Its `col not in ordered_columns` guard could not stop the
            # carried-forward ones because section 12 has not run yet — so a carried
            # 737,000 was listed inside the deduction block as though it had been
            # deducted, and then again in its own section, which `reindex` renders as a
            # duplicated column.
            if (col.startswith(outstanding_recovery.ARREARS_OWED_PREFIX)
                    or (col.startswith('Outstanding') and col != 'Total Outstanding')):
                continue
            if col in ['Monthly Tax', 'Personal Loan', 'Mess Fooding']:
                other_deductions_cols.append(col)
            elif col.startswith('Paid Outstanding'):
                other_deductions_cols.append(col)
            elif any(keyword in col.lower() for keyword in ['tax', 'loan', 'mess', 'deduction']) and \
                col not in attendance_ded_cols and col not in ['Total Deductions'] and col not in ordered_columns:
                other_deductions_cols.append(col)
        
        other_deductions_cols = deduction_ordering.order_within_family(
            other_deductions_cols, flat_deduction_order,
        )
        if 'Adjust' in all_columns:
            other_deductions_cols.append('Adjust')
        ordered_columns.extend(other_deductions_cols)
        
        # 10. Total Deductions
        if 'Total Deductions' in all_columns:
            ordered_columns.append('Total Deductions')
        
        # 11. Net Wages
        if 'Net Wages' in all_columns:
            ordered_columns.append('Net Wages')
        
        # 12. Outstanding This Month (dynamic)
        outstanding_cols = []
        for col in all_columns:
            if col.startswith('Outstanding') and col != 'Total Outstanding':
                outstanding_cols.append(col)
        # Carried-forward columns follow their source deduction's position: "Outstanding X"
        # is the unpaid remainder of X, so it belongs beside where X sits.
        outstanding_cols = deduction_ordering.order_within_family(
            outstanding_cols, carried_forward_order,
        )
        if 'Total Outstanding' in all_columns:
            outstanding_cols.append('Total Outstanding')
        ordered_columns.extend(outstanding_cols)
        
        # 13. Additional Info
        if 'Remarks' in all_columns:
            ordered_columns.append('Remarks')
        if 'Payroll Record ID (!Do Not Delete This Column!)' in all_columns:
            ordered_columns.append('Payroll Record ID (!Do Not Delete This Column!)')
        
        # Reorder DataFrame columns
        df = pd.DataFrame(hierarchical_data)
        df = df.reindex(columns=ordered_columns)
        
        # Create Excel file with simple single header
        output = BytesIO()
        with pd.ExcelWriter(output, engine='openpyxl') as writer:
            # Write to worksheet with single header row
            worksheet_name = 'Payroll Data'
            df.to_excel(writer, sheet_name=worksheet_name, index=False)
            
            workbook = writer.book
            worksheet = writer.sheets[worksheet_name]
            
            # Create styles
            header_font = Font(bold=True, color='FFFFFF')
            header_fill = PatternFill(start_color='00B050', end_color='00B050', fill_type='solid')
            non_editable_fill = PatternFill(start_color='F2F2F2', end_color='F2F2F2', fill_type='solid')
            editable_fill = PatternFill(start_color='FFFFFF', end_color='FFFFFF', fill_type='solid')
            border = Border(left=Side(style='thin'), right=Side(style='thin'), 
                        top=Side(style='thin'), bottom=Side(style='thin'))
            center_align = Alignment(horizontal='center', vertical='center')
            
            # Style header row (headers are always locked - not user-editable)
            for col_num in range(1, len(ordered_columns) + 1):
                cell = worksheet.cell(row=1, column=col_num)
                cell.font = header_font
                cell.fill = header_fill
                cell.border = border
                cell.alignment = center_align
                cell.protection = Protection(locked=True)

            # Style data cells, mark non-editable ones, and actually lock them
            for row_num in range(2, len(hierarchical_data) + 2):
                for col_num in range(1, len(ordered_columns) + 1):
                    cell = worksheet.cell(row=row_num, column=col_num)
                    col_name = ordered_columns[col_num - 1]

                    # Check if column is non-editable
                    is_non_editable = (col_name in non_editable_columns or
                                    any(pattern in col_name for pattern in non_editable_patterns))

                    if is_non_editable:
                        cell.fill = non_editable_fill
                    else:
                        cell.fill = editable_fill

                    cell.border = border
                    # Locking only takes effect once sheet protection is enabled below
                    cell.protection = Protection(locked=is_non_editable)

            # Enforce the lock: without enabling sheet protection, openpyxl's
            # default locked=True on every cell is purely cosmetic and Excel/
            # LibreOffice/Numbers on any OS will let users edit "read-only" cells.
            worksheet.protection.sheet = True
            worksheet.protection.enable()
            worksheet.protection.formatCells = False
            worksheet.protection.formatColumns = False
            worksheet.protection.formatRows = False
            worksheet.protection.sort = False
            worksheet.protection.autoFilter = False
            worksheet.protection.selectLockedCells = False
            worksheet.protection.selectUnlockedCells = False
            
            # Auto-adjust column widths
            for col_num in range(1, worksheet.max_column + 1):
                max_length = 0
                column_letter = get_column_letter(col_num)
                
                for row_num in range(1, worksheet.max_row + 1):
                    cell = worksheet.cell(row=row_num, column=col_num)
                    try:
                        if hasattr(cell, 'value') and cell.value is not None:
                            if len(str(cell.value)) > max_length:
                                max_length = len(str(cell.value))
                    except:
                        pass
                
                adjusted_width = min(max(max_length + 2, 10), 50)
                worksheet.column_dimensions[column_letter].width = adjusted_width
            
            # Freeze first row and first 5 columns for easier navigation
            worksheet.freeze_panes = 'F2'
        
        output.seek(0)
        
        # Create HTTP response
        response = HttpResponse(
            output.read(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.xlsx"'
        
        return response
 
    @staticmethod
    def _operator_edits_only(user_dict, stored_dict):
        """The keys of ``user_dict`` an operator actually changed.

        The record sheet posts the *whole row* back, so every deduction figure the record
        already held arrives in the request looking exactly like a deliberate override. It
        is not one, and taking it at face value re-bills a number that was never an amount
        anybody chose:

        * ``attendance_deductions`` comes back priced off the *old* day counts, and the
          override block below then overwrites the figures just re-derived from the new
          ones — so editing days_present moved the day count and nothing else, not Total
          Income and not Net Wages.
        * ``loan_deductions`` comes back holding what the waterfall *part-paid*, not the
          installment. A 20,000 installment short-paid at 13,338 is stored as 13,338, and
          echoing it makes 13,338 the new bill: the loan can never again recover more than
          the month it went short in, however much salary later months have.

        A figure identical to the one on the record is therefore read as an echo and
        dropped, leaving the caller on its freshly calculated system amount; a figure that
        differs is a real edit and is kept. Same reasoning as the
        ``outstanding_deductions_for_current_month`` filter in the caller, which has had to
        ignore the client's stale echo since carry-forward was added.

        The cost of reading it this way is that an override re-sent *unchanged* reverts to
        the system figure on the next save. That is the intended trade: an operator who
        still wants the override retypes it, whereas the alternative silently persists
        money nobody asked for.
        """
        edits = {}
        stored_dict = stored_dict or {}

        for key, value in (user_dict or {}).items():
            if key in stored_dict:
                try:
                    # Compared to the whole taka: the request is rounded on the way in (see
                    # `_round_record_input`), so a figure stored with decimals before that
                    # rule existed would otherwise never be recognised as its own echo.
                    if round_taka(value) == round_taka(stored_dict[key]):
                        continue
                except (InvalidOperation, TypeError, ValueError):
                    # Unparseable either side: not demonstrably an echo, so treat it as an
                    # edit and let the normal conversion below reject it.
                    pass
            edits[key] = value

        return edits

    #: The money fields of a payroll record sheet row: what an operator can type an amount
    #: into, on the sheet or through the Excel bulk update.
    RECORD_INPUT_AMOUNT_FIELDS = ('base_salary', 'gross_salary')
    RECORD_INPUT_AMOUNT_DICTS = (
        'allowances', 'overtime', 'bonuses', 'remaining_amount_after_company_tax_policy',
        'attendance_deductions', 'regular_deductions', 'tax_deductions', 'loan_deductions',
        'advance_deductions', 'outstanding_deductions',
    )

    @staticmethod
    def _earned_fields(earned):
        """The record fields that describe earned pay, or FULL basis when there is none."""
        if earned is None:
            return {'salary_basis': attendance_rules.SALARY_BASIS_FULL,
                    'unpaid_attendance': {}}
        unpaid = {}
        for item in earned['unpaid_items']:
            unpaid[item['description']] = float(
                Decimal(str(unpaid.get(item['description'], 0))) + Decimal(str(item['amount'])))
        return {
            'salary_basis': attendance_rules.SALARY_BASIS_EARNED,
            'earned_base_salary': earned['earned_base'],
            'per_day_rate': earned['per_day_rate'],
            'attendance_pay_rates': earned['pay_rates'],
            'unpaid_attendance': unpaid,
        }

    @staticmethod
    def _earned_base_line_items(earned, payroll_run):
        """The explanation lines for earned pay: the base it paid, then each unpaid day type.

        Typed `MONTHLY-EARNED-` / `MONTHLY-UNPAID-`, deliberately outside every deduction
        family prefix (deductions/ordering.py), so nothing ranks or sums them as deductions.
        """
        if earned is None:
            return []
        stamp = (f'{payroll_run.pay_period.start_date.strftime("%B")}-'
                 f'{payroll_run.pay_period.end_date.year}')
        now = timezone.now()
        items = [{
            'line_item_type': f'MONTHLY-EARNED-BASE-SALARY-{stamp}',
            'description': 'Earned Base Salary',
            'amount': earned['earned_base'],
            'calculation_type': 'EARNED_BASE_SALARY',
            'explanation': earned['explanation'],
            'formula': earned['formula'],
            'created_at': now,
        }]
        for item in earned['unpaid_items']:
            items.append({
                **item,
                'line_item_type': item['line_item_type'].replace('MONTHLY-ATTENDANCE-', 'MONTHLY-UNPAID-', 1),
                'calculation_type': 'UNPAID_ATTENDANCE',
                'created_at': now,
            })
        return items

    @staticmethod
    def _round_record_input(record_data):
        """A copy of ``record_data`` with every amount rounded to the whole taka.

        Typed amounts follow the same rule as calculated ones (see ``utils_payroll.money``),
        so a payroll record never stores a fraction. Done on the way in rather than in
        ``PayrollRecord.save()``: saves also happen on approved and paid records (payment
        status, holds), and rounding there would quietly rewrite historical amounts.
        """
        rounded = dict(record_data)
        for field in PayrollUtils.RECORD_INPUT_AMOUNT_FIELDS:
            if rounded.get(field) not in (None, ''):
                try:
                    rounded[field] = round_taka(rounded[field])
                except (InvalidOperation, TypeError, ValueError):
                    pass  # left for the normal conversion below to reject
        for field in PayrollUtils.RECORD_INPUT_AMOUNT_DICTS:
            if isinstance(rounded.get(field), dict):
                rounded[field] = round_amounts(rounded[field])
        return rounded

    @staticmethod
    def update_payroll_record_calculation(record_data):

        try:
            with transaction.atomic():
                record_data = PayrollUtils._round_record_input(record_data)
                pk = record_data.get('id')
                if not pk:
                    raise serializers.ValidationError(f"Missing 'id' in record: {record_data}")
                
                skip_loan = False
                    
                payroll_record = get_object_or_404(PayrollRecord, pk=pk)
                base_salary = Decimal(str(record_data['base_salary'])) if record_data.get('base_salary') is not None else payroll_record.base_salary

                # What the record holds *before* this update touches it, which is what the
                # client was shown and is therefore what it echoes back. Snapshotted here
                # because everything below eventually overwrites these fields, and an echo
                # can only be recognised against the value it echoed.
                # See `_operator_edits_only`.
                stored_loan_deductions = payroll_record.loan_deductions or {}
                stored_advance_deductions = payroll_record.advance_deductions or {}
                stored_attendance_deductions = payroll_record.attendance_deductions or {}

                if payroll_record.payroll_run.status not in ['DRAFT','CALCULATED','FINALIZED']:
                    return Response({"error": "You cannot update payroll records as already approved"}, status=status.HTTP_400_BAD_REQUEST)
                
                # Get payroll run and employee
                payroll_run = payroll_record.payroll_run
                employee = payroll_record.employee
                payroll_settings = PayrollSettings.objects.filter(company=employee.employee_company).first()

                if payroll_run.skip_loan_for_employee and payroll_run.skip_loan_for_employees.filter(pk=employee.pk).exists():
                    skip_loan = True

                original_loan_references = {}
                original_advance_references = {}
                original_allowance_references = {}
                original_deduction_references = {}
                original_overtime_references = {}
                original_bonus_references = {}
                
                existing_line_items = PayrollLineItem.objects.filter(payroll_record=payroll_record)
                for item in existing_line_items:
                    if item.loan:
                        original_loan_references[item.description] = item.loan
                    if item.advance:
                        original_advance_references[item.description] = item.advance
                    if item.allowance_type:
                        original_allowance_references[item.description] = item.allowance_type
                    if item.deduction_type:
                        original_deduction_references[item.description] = item.deduction_type
                    if item.overtime_record:
                        original_overtime_references[item.description] = item.overtime_record
                    if item.bonus_record:
                        original_bonus_references[item.description] = item.bonus_record

                # Delete existing line items and outstanding deductions for this record
                PayrollLineItem.objects.filter(payroll_record=payroll_record).delete()
                OutstandingDeductions.objects.filter(payroll_record=payroll_record).delete()

                # Restore the carried-forward arrears this run collected from this employee,
                # so the recalculation below starts from the same position the first
                # calculation saw. Shared with the full-run recalculation, which had no
                # restore at all — see calculation.outstanding.
                outstanding_recovery.reverse_consumption(payroll_run, employees=[employee])

                # The calendar-derived half of the record - working days, holidays, the
                # unpaid tail - is recomputed, never taken from the request and never
                # carried over from the stored row. It is read-only in the UI precisely
                # because an operator cannot be asked to maintain it by hand, so freezing
                # it meant a record generated before the holiday resolver was fixed kept
                # its wrong `weekly_holidays = 0` through every subsequent save, and the
                # record sheet went on rejecting the row as a day-sum mismatch forever.
                calculated = PayrollUtils._calculate_working_data(
                    employee, payroll_run.pay_period
                )

                # Only the four attendance counts are the operator's to set.
                working_data = {
                    **calculated,
                    'days_present': int(record_data.get('days_present', calculated['days_present'])),
                    'days_absent': int(record_data.get('days_absent', calculated['days_absent'])),
                    'days_late': int(record_data.get('days_late', calculated['days_late'])),
                    'days_half_day': int(record_data.get('days_half_day', calculated['days_half_day'])),
                    'days_on_leave': int(record_data.get('days_on_leave', calculated['days_on_leave'])),
                }
                working_data['days_worked'] = (
                    working_data['days_present']
                    + working_data['days_late']
                    + working_data['days_half_day']
                )
                # The breakdown that came out of `calculated` splits the *calculated*
                # leave days. An operator who edited `days_on_leave` has moved the total
                # out from under it, and a breakdown that no longer sums to the leave
                # count is exactly the day-sum mismatch this identity exists to prevent.
                working_data['leave_breakdown'] = PayrollUtils._reconcile_leave_breakdown(
                    working_data['leave_breakdown'], working_data['days_on_leave'],
                )

                # The identity the payroll record sheet validates a row against. Checking
                # it here too keeps a direct API call from writing a record the UI would
                # then refuse to save. It replaces a check that compared the same sum
                # against `record_data.get('total_working_days', 0)` - defaulting to zero,
                # so any client that did not echo the field back failed for any non-zero
                # attendance, and since the stored `total_working_days` was itself
                # present+late+half, a freshly generated record sat exactly on the
                # boundary and *any* upward edit to days_present was rejected.
                day_total = (
                    working_data['days_worked']
                    + working_data['days_on_leave']
                    + working_data['days_absent']
                )
                if day_total > working_data['total_working_days']:
                    raise serializers.ValidationError(
                        f"Present ({working_data['days_present']}), late ({working_data['days_late']}), "
                        f"half day ({working_data['days_half_day']}), leave ({working_data['days_on_leave']}) "
                        f"and absent ({working_data['days_absent']}) add up to {day_total}, which is more "
                        f"than the {working_data['total_working_days']} working days in this pay period."
                    )

                # The sixth bucket is derived, never edited: an operator accounting for more
                # of the period by hand is exactly an operator recording days the sync never
                # covered, so the unrecorded count has to move down as they do. Taking it
                # from the calculated dict instead would leave the identity broken the moment
                # anyone touched a day count.
                working_data['days_unrecorded'] = max(
                    0, working_data['total_working_days'] - day_total,
                )

                # ============================================================================
                # STEP 1: RECALCULATE ORIGINAL DEDUCTION AMOUNTS FROM FRESH DATA
                # ============================================================================
                
                # Get fiscal year details
                fiscal_year_details = TaxCalculationService.calculate_fiscal_year_amount(
                    payroll_run.company, base_salary, employee, payroll_run.pay_period)
                annual_salary = fiscal_year_details['fiscal_year_amount']
                fiscal_start_year = fiscal_year_details['fiscal_year_start']
                fiscal_end_year = fiscal_year_details['fiscal_year_end']
                months_in_fiscal_year = fiscal_year_details['months_in_fiscal_year']

                # Calculate original deductions (what should be deducted)
                original_deduction_data = PayrollUtils._calculate_deductions(
                    employee=employee, annual_salary=annual_salary, monthly_salary=base_salary,
                    company=payroll_run.company, pay_period=payroll_run.pay_period,
                    fiscal_year_start=fiscal_start_year, fiscal_year_end=fiscal_end_year,
                    months_in_fiscal_year=months_in_fiscal_year, annual=False,
                    payroll_run=payroll_run)

                original_loan_data = PayrollUtils._calculate_loan_deductions(
                    employee=employee, pay_period=payroll_run.pay_period,
                    fiscal_year_start=fiscal_start_year, fiscal_year_end=fiscal_end_year,
                    months_in_fiscal_year=months_in_fiscal_year, annual=False) if payroll_run.include_loans and not skip_loan else {
                    'loan_deductions': Decimal('0.00'),
                    'line_items': []
                }

                original_advance_data = PayrollUtils._calculate_advance_deductions(
                    employee=employee, pay_period=payroll_run.pay_period,
                    fiscal_year_start=fiscal_start_year, fiscal_year_end=fiscal_end_year,
                    months_in_fiscal_year=months_in_fiscal_year, annual=False) if payroll_run.include_advances else {
                    'advance_deductions': Decimal('0.00'),
                    'line_items': []
                }

                # Calculate attendance. A salaried record is priced as earned pay - rate x
                # paid days, at the base salary on the sheet so an edited salary moves the
                # rate - exactly as `_calculate_employee_payroll` does. Hourly stays FULL.
                salary_structure = get_salary_structure_for_period(employee, payroll_run.pay_period)
                is_hourly = bool(salary_structure) and salary_structure.salary_type[0] == 'HOURLY_RATE'
                absent_and_late_data = get_employee_salary_for_the_month(
                    employee, working_data, payroll_settings.allow_late_penalty, payroll_record.payroll_run,
                    salary_override=None if is_hourly else base_salary,
                )
                earned = None if is_hourly else absent_and_late_data.get('earned')
                if earned is not None:
                    # Only the penalties are deductions; unpaid days were never earned.
                    monthly_salary_line_items = earned['penalty_items']
                else:
                    monthly_salary_line_items = absent_and_late_data['line_items']['line_items']

                # CAPTURE ORIGINAL DEDUCTION AMOUNTS
                original_regular_deduction_dict = {}
                for item in original_deduction_data['line_items']:
                    if item['description'] not in original_regular_deduction_dict:
                        original_regular_deduction_dict[item['description']] = float(0)
                    original_regular_deduction_dict[item['description']] += float(item['amount'])

                original_loan_dict = {}
                for item in original_loan_data['line_items']:
                    if item['description'] not in original_loan_dict:
                        original_loan_dict[item['description']] = float(0)
                    original_loan_dict[item['description']] += float(item['amount'])

                original_advance_dict = {}
                for item in original_advance_data['line_items']:
                    if 'Advance Recovery' not in original_advance_dict:
                        original_advance_dict['Advance Recovery'] = float(0)
                    original_advance_dict['Advance Recovery'] += float(item['amount'])

                original_attendance_dict = {}
                for item in monthly_salary_line_items:
                    if item['description'] not in original_attendance_dict:
                        original_attendance_dict[item['description']] = float(0)
                    original_attendance_dict[item['description']] += float(item['amount'])


                # ============================================================================
                # STEP 2: GET USER-MODIFIED AMOUNTS FROM REQUEST DATA
                # ============================================================================

                # Extract user-modified amounts
                allowances_dict = record_data.get('allowances', {})
                overtime_dict = record_data.get('overtime', {}) if payroll_run.include_overtime else {}
                bonuses_dict = record_data.get('bonuses', {}) if payroll_run.include_bonuses else {}
                
                # User-modified deduction amounts (these are the DESIRED amounts, not necessarily payable).
                # Tax and regular (dynamic) deductions are deliberately NOT taken from the request:
                # they are statutory/system-owned amounts, so the freshly calculated figures above
                # (tax_data and original_deduction_data) are the only ones used, and whatever the
                # salary cannot cover is carried forward by the normal deduction waterfall.
                #
                # The three families the operator *does* own are filtered down to the figures
                # that differ from the ones on the record: a client posting the whole row back
                # echoes the rest, and an echoed figure is last month's arithmetic, not an
                # instruction. See `_operator_edits_only` for what that costs and why.
                user_loan_deductions = PayrollUtils._operator_edits_only(
                    record_data.get('loan_deductions', {}), stored_loan_deductions,
                ) if payroll_run.include_loans and not skip_loan else {}
                user_advance_deductions = PayrollUtils._operator_edits_only(
                    record_data.get('advance_deductions', {}), stored_advance_deductions,
                ) if payroll_run.include_advances else {}
                user_outstanding_deduction_for_current_month = record_data.get('outstanding_deductions_for_current_month',{})
                user_absent_late_deductions = PayrollUtils._operator_edits_only(
                    record_data.get('attendance_deductions', {}), stored_attendance_deductions,
                )
                if earned is not None:
                    # Under earned pay an operator can override a penalty (late) and nothing
                    # else: an unpaid day is derived from the day counts, and accepting an
                    # "Absent Deduction" here would deduct pay that was never paid.
                    overridable = ({item['description'] for item in earned['penalty_items']}
                                   | set(attendance_rules.PENALTY_DESCRIPTIONS))
                    user_absent_late_deductions = {
                        key: value for key, value in user_absent_late_deductions.items()
                        if key in overridable
                    }

                overtime_hours = Decimal(str(record_data.get('overtime_hours', '0.00')))

                remarks = record_data.get('remarks','')

                # ============================================================================
                # STEP 3: CALCULATE ALLOWANCES AND GROSS SALARY
                # ============================================================================

                monthly_salary = Decimal(base_salary)
                total_allowances = Decimal('0.00')
                
                # Calculate total allowances
                for amount in allowances_dict.values():
                    total_allowances += Decimal(str(amount))
                
                for amount in overtime_dict.values():
                    total_allowances += Decimal(str(amount))
                    
                for amount in bonuses_dict.values():
                    total_allowances += Decimal(str(amount))

                # Tax is not part of gross salary: it is withheld through the deduction
                # waterfall in STEP 4, exactly as calculate_payroll_run does it.
                if earned is not None:
                    # The server prices the gross; a client's gross (the sheet's live figure,
                    # an old export) is never taken over it.
                    monthly_gross_salary = earned['earned_base'] + total_allowances
                else:
                    monthly_gross_salary = monthly_salary + total_allowances

                    if 'gross_salary' in record_data and record_data['gross_salary'] is not None:
                        monthly_gross_salary = Decimal(str(record_data['gross_salary']))

                print(f"Monthly Gross Salary: {monthly_gross_salary}")

                # ============================================================================
                # STEP 3.5: CALCULATE TAX (computed here, before the deduction waterfall,
                # so it can be applied in priority order - after attendance and the dynamic
                # deductions, before loan repayment and advance recovery)
                # ============================================================================

                if payroll_settings.tax_calculation_enabled:
                    # Delete existing tax details for this employee/payroll_run
                    TaxDetails.objects.filter(
                        payroll_run=payroll_run,
                        employee=employee
                    ).delete()

                    if payroll_settings.auto_calculate_tax:
                        override_rebate=False
                        if payroll_run.apply_rebate_for_employees.filter(employee_id=employee).exists():
                            override_rebate=True

                        # Recalculate full tax breakdown
                        tax_data = PayrollUtils._calculate_tax(
                            annual_salary=annual_salary,
                            company=payroll_run.company,
                            employee=employee,
                            monthly_salary=monthly_salary,
                            payroll_run=payroll_run,
                            taxable=True,
                            fiscal_start_year=fiscal_start_year,
                            fiscal_end_year=fiscal_end_year,
                            months_in_fiscal_year=months_in_fiscal_year,
                            annual=True,
                            override_rebate=override_rebate
                        )

                        original_tax_dict = {}
                        original_tax_dict['Monthly Tax'] = float(tax_data['monthly_tax'])

                        # Tax is system owned - user supplied tax amounts are ignored.
                        monthly_tax = tax_data['monthly_tax']
                        remaining_tax = tax_data['monthly_remaining_tax']
                    else:
                        # Auto tax calculation disabled: use the fixed amount configured for this employee
                        fixed_tax_record = EmployeeTax.objects.filter(company=payroll_run.company, employee=employee).first()
                        fixed_tax_amount = fixed_tax_record.amount if fixed_tax_record else Decimal('0.00')

                        monthly_tax = fixed_tax_amount
                        remaining_tax = Decimal('0.00')

                        tax_data = {
                            'total_tax': fixed_tax_amount,
                            'monthly_tax': fixed_tax_amount,
                            'monthly_remaining_tax': Decimal('0.00'),
                            'line_items': [{
                                'line_item_type': f'MONTHLY-TAX-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
                                'description': 'Monthly Tax Deduction From Salary',
                                'amount': fixed_tax_amount,
                                'explanation': 'Fixed monthly tax amount configured for this employee (auto tax calculation disabled).',
                                'formula': f'Fixed amount = {fixed_tax_amount:,.2f}',
                                'created_at': timezone.now()
                            }]
                        }

                        original_tax_dict = {'Monthly Tax': float(fixed_tax_amount)}

                    # Create new tax details record
                    temp_line_items = copy.deepcopy(tax_data['line_items'])
                    for item in temp_line_items:
                        item['amount'] = str(item['amount'])
                        item['created_at'] = str(item['created_at'])
                        if 'allowance_type' in item:
                            item['allowance_type'] = str(item['allowance_type'].allowance_name)
                        if 'deduction_type' in item:
                            item['deduction_type'] = str(item['deduction_type'].deduction_name)
                        if 'overtime_record' in item:
                            item['overtime_record'] = str(item['overtime_record'].overtime_type.overtime_name)
                        if 'bonus_record' in item and item['bonus_record']:
                            item['bonus_record'] = str(item['bonus_record'].bonus_type.bonus_name)
                        if 'loan' in item:
                            item['loan'] = str(item['loan'].loan_type.loan_name)
                        if 'advance' in item:
                            item['advance'] = str(f"Recovered advance for Advance Amount Taken: {item['advance'].advance_amount}")
                    TaxDetails.objects.create(
                        payroll_run=payroll_run,
                        employee=employee,
                        tax_details=temp_line_items
                    )
                else:
                    tax_data = {'monthly_tax': Decimal('0.00'), 'monthly_remaining_tax': Decimal('0.00'), 'line_items': []}
                    monthly_tax = Decimal('0.00')
                    remaining_tax = Decimal('0.00')
                    original_tax_dict = {}

                # ============================================================================
                # STEP 4: APPLY DEDUCTION LOGIC WITH NET SALARY LIMITATIONS
                # ============================================================================

                # Deduction priority: attendance -> dynamic (regular) deductions -> tax
                # -> loan -> advance, so net salary starts at the full gross salary and
                # every deduction is taken from what the previous ones left.
                net_salary = monthly_gross_salary
                total_deductions = Decimal('0.00')
                carry_forward = False
                total_outstanding = Decimal('0.00')
                outstanding_dict = {}

                print(f"Net salary before deductions: {net_salary}")

                # Convert user deduction amounts to line items format for processing
                def convert_dict_to_line_items(deduction_dict, line_item_type_prefix, 
                                                        ref_dict=None, ref_field_name=None):

                    line_items = []
                    for desc, amount in deduction_dict.items():
                        if Decimal(str(amount)) > 0:
                            item_data = {
                                'description': desc,
                                'amount': Decimal(str(amount)),
                                'line_item_type': f'{line_item_type_prefix}-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
                                'created_at': timezone.now()
                            }
                            
                            # Add foreign key reference if available
                            if ref_dict and ref_field_name and desc in ref_dict:
                                item_data[ref_field_name] = ref_dict[desc]
                            
                            line_items.append(item_data)
                    return line_items
                
                # Process attendance deductions. `monthly_salary_line_items` is priced off the
                # day counts settled above, so a request that only echoes the stored figures
                # leaves this stage on the re-derived amounts - which is the whole point of
                # editing days_present, and what the echo used to undo.
                attendance_line_items = monthly_salary_line_items.copy()
                if user_absent_late_deductions:
                    # An identity map over every attendance deduction the rule engine can
                    # emit. It used to name absence and lateness only, so an override on
                    # any other attendance deduction was silently discarded - and once
                    # half days and unpaid leave are priced, those are exactly the ones
                    # an operator most often needs to correct.
                    user_to_system_mapping = {
                        description: description
                        for description in attendance_rules.ALL_ATTENDANCE_DESCRIPTIONS
                    }
                    for i, item in enumerate(attendance_line_items):
                        description = item['description']
                        
                        # Check if this item has a user override
                        user_override_amount = None
                        for user_key, system_desc in user_to_system_mapping.items():
                            if description == system_desc and user_key in user_absent_late_deductions:
                                user_override_amount = Decimal(str(user_absent_late_deductions[user_key]))
                                break
                        
                        if user_override_amount is not None:
                            # Update the line item with user-provided amount
                            original_amount = item['amount']
                            attendance_line_items[i] = {
                                **item,  # Keep all existing properties
                                'amount': user_override_amount,
                                'explanation': f'Manually updated by user. Original system calculated amount: {original_amount}',
                                'formula': f'User specified amount: {user_override_amount}'
                            }
                    existing_descriptions = [item['description'] for item in attendance_line_items]
                    for user_key, amount in user_absent_late_deductions.items():
                        if amount > 0:  # Only process positive amounts
                            system_desc = user_to_system_mapping.get(user_key)
                            if system_desc and system_desc not in existing_descriptions:
                                # Add new line item for user-provided deduction that wasn't system-calculated
                                new_line_item = {
                                    'line_item_type': f'MONTHLY-ATTENDANCE-USER-OVERRIDE-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
                                    'description': system_desc,
                                    'amount': Decimal(str(amount)),
                                    'calculation_type': 'USER_OVERRIDE',
                                    'explanation': 'Manually specified by user (no system calculation applied)',
                                    'formula': f'User specified amount: {amount}',
                                    'created_at': timezone.now()
                                }
                                attendance_line_items.append(new_line_item)

                # The same waterfall the full calculation runs, over the user's amounts
                # rather than the engine's. Four more copies of the loop used to live here,
                # which is how the two paths drifted apart in the first place.
                state = waterfall.WaterfallState(
                    net_salary=net_salary,
                    total_deductions=total_deductions,
                    total_outstanding=total_outstanding,
                    outstanding=outstanding_dict,
                    carry_forward=carry_forward,
                )

                attendance_line_items = waterfall.apply_stage(attendance_line_items, state)

                # Process regular (dynamic) deductions first of the money deductions:
                # Mess Fooding and friends outrank tax, loan repayment and advance recovery.
                # Amounts come from the fresh system calculation, never from the request, so a
                # user cannot lower (or raise) a statutory deduction by editing the record.
                deduction_line_items = [dict(item) for item in original_deduction_data['line_items']]
                for item in deduction_line_items:
                    if 'deduction_type' not in item and item['description'] in original_deduction_references:
                        item['deduction_type'] = original_deduction_references[item['description']]
                deduction_line_items = waterfall.apply_stage(deduction_line_items, state)

                tax_waterfall = PayrollUtils._apply_monthly_tax_deduction(
                    tax_data['line_items'] if payroll_settings.tax_calculation_enabled else [],
                    state.net_salary, state.total_deductions, state.total_outstanding,
                    state.outstanding, state.carry_forward,
                )
                tax_line_items = tax_waterfall['line_items']
                state.net_salary = tax_waterfall['net_salary']
                state.total_deductions = tax_waterfall['total_deductions']
                state.total_outstanding = tax_waterfall['total_outstanding']
                state.carry_forward = tax_waterfall['carry_forward']
                # Carry-forward of the system owned deductions (tax and the dynamic
                # deductions) is system owned as well and must not be overridden below.
                carried_forward_tax_keys = tax_waterfall['outstanding_keys']
                system_owned_outstanding_keys = set(carried_forward_tax_keys) | {
                    f"Outstanding {item['description']}" for item in original_deduction_data['line_items']
                }

                # Loans start from this period's scheduled installments and take the operator's
                # overrides on top - the same shape as the attendance stage above, and for the
                # same reason. Building the stage out of the request alone meant the amount
                # billed was whatever the record last held, which after a shortfall is the
                # part-payment rather than the installment: a loan short-paid once stayed
                # capped at that figure for the rest of its life.
                #
                # `original_loan_data` is the fresh calculation from further up - real `loan`
                # FKs, and already netted against `live_arrears_by_source`, so an installment
                # sitting in arrears is not billed twice.
                loan_stage_items = [dict(item) for item in original_loan_data['line_items']]

                # The sheet shows one column per loan *name* and the record stores the sum
                # under it, so an override is an instruction about that total - and two loans
                # of the same type share it (`LoanType.allow_multiple`). Spread it over them
                # oldest first, each taking up to its own installment and the last absorbing
                # anything left over, so every loan keeps its own line item and FK. Building
                # one item straight from the dict key, as this used to, attributed the whole
                # combined figure to whichever loan the description happened to resolve to
                # and left the other uncredited at approval - the same defect
                # `_split_advance_amount` exists to prevent on the advance side.
                remaining_override = {
                    description: Decimal(str(amount))
                    for description, amount in user_loan_deductions.items()
                }
                last_index_of = {
                    item['description']: index
                    for index, item in enumerate(loan_stage_items)
                }
                for index, item in enumerate(loan_stage_items):
                    description = item['description']
                    if description not in remaining_override:
                        continue
                    original_amount = Decimal(str(item['amount']))
                    if index == last_index_of[description]:
                        override_amount = remaining_override[description]
                    else:
                        override_amount = min(remaining_override[description], original_amount)
                    remaining_override[description] -= override_amount
                    loan_stage_items[index] = {
                        **item,
                        'amount': override_amount,
                        'explanation': f'Manually updated by user. Original system calculated amount: {original_amount}',
                        'formula': f'User specified amount: {override_amount}',
                    }

                # A description the schedule did not produce is the operator adding a recovery
                # by hand; it keeps the old conversion so the loan FK is still resolved from
                # the record's previous line items.
                #
                # The record's previous line items are not always enough: a loan whose
                # `repayment_start_date` is after this period is never scheduled, so the record
                # never held an item for it, and the hand-entered amount used to be saved with
                # no `loan` at all. Approval only settles items that carry a loan, so the
                # deduction left net salary but no repayment was written and the balance never
                # moved. Fall back to the employee's oldest open loan of that type, ignoring
                # the start date - the operator deducting it is the instruction to recover it.
                scheduled_descriptions = {item['description'] for item in loan_stage_items}
                manual_loan_deductions = {
                    description: amount
                    for description, amount in user_loan_deductions.items()
                    if description not in scheduled_descriptions
                }
                manual_loan_references = dict(original_loan_references)
                for description in manual_loan_deductions:
                    if description in manual_loan_references:
                        continue
                    fallback_loan = EmployeeLoan.objects.filter(
                        employee=employee,
                        status__in=EmployeeLoan.RECOVERABLE_STATUSES,
                        remaining_balance__gt=0,
                        loan_type__loan_name=description,
                    ).order_by('loan_date', 'pk').first()
                    if fallback_loan:
                        manual_loan_references[description] = fallback_loan
                    else:
                        logger.warning(
                            "Payroll record %s: manual loan deduction '%s' matches no open loan "
                            "for employee %s; it will be deducted but no repayment will be "
                            "recorded at approval.",
                            payroll_record.pk, description, employee.pk,
                        )
                loan_stage_items.extend(convert_dict_to_line_items(
                    manual_loan_deductions,
                    'MONTHLY-LOAN', manual_loan_references, 'loan',
                ))

                # Nothing to deduct is not a line item: a zeroed override, or a loan wholly in
                # arrears, must not reach the waterfall as a 0.00 row.
                loan_line_items = waterfall.apply_stage(
                    [item for item in loan_stage_items
                     if Decimal(str(item['amount'])) > Decimal('0.00')],
                    state,
                )

                # The user edits one combined "Advance Recovery" amount; split it across the
                # employee's advances oldest-first so each SalaryAdvance gets its own line
                # item and FK (approval settles per advance). Falls back to the freshly
                # calculated system total when the request omits an override - which now
                # includes the request merely echoing the stored figure back, so a recovery
                # the waterfall part-paid is re-derived instead of re-billed at what it paid.
                advance_total = Decimal(str(
                    user_advance_deductions.get(
                        'Advance Recovery',
                        original_advance_dict.get('Advance Recovery', 0),
                    )
                ))
                advance_line_items = waterfall.apply_stage(
                    PayrollUtils._split_advance_amount(
                        employee, payroll_run.pay_period, advance_total,
                        f'MONTHLY-ADVANCE-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
                    ) if (payroll_run.include_advances and advance_total > Decimal('0.00')) else [],
                    state,
                )

                net_salary, total_deductions, total_outstanding, carry_forward = state.as_tuple()
                outstanding_dict = state.outstanding



                # ============================================================================
                # STEP 5: BUILD PAID DEDUCTION DICTIONARIES
                # ============================================================================

                # Build actually paid deduction dictionaries
                paid_tax_dict = {}
                if payroll_settings.tax_calculation_enabled:
                    paid_tax_dict['Monthly Tax'] = float(tax_waterfall['tax_paid'])

                paid_regular_deduction_dict = {}
                for item in deduction_line_items:
                    if item['description'] not in paid_regular_deduction_dict:
                        paid_regular_deduction_dict[item['description']] = float(0)
                    paid_regular_deduction_dict[item['description']] += float(item['amount'])

                paid_loan_dict = {}
                for item in loan_line_items:
                    if item['description'] not in paid_loan_dict:
                        paid_loan_dict[item['description']] = float(0)
                    paid_loan_dict[item['description']] += float(item['amount'])

                paid_advance_dict = {}
                for item in advance_line_items:
                    if 'Advance Recovery' not in paid_advance_dict:
                        paid_advance_dict['Advance Recovery'] = float(0)
                    paid_advance_dict['Advance Recovery'] += float(item['amount'])

                paid_attendance_dict = {}
                for item in attendance_line_items:
                    if item['description'] not in paid_attendance_dict:
                        paid_attendance_dict[item['description']] = float(0)
                    paid_attendance_dict[item['description']] += float(item['amount'])

                # ============================================================================
                # STEP 6: HANDLE PREVIOUSLY OUTSTANDING DEDUCTIONS
                # ============================================================================

                outstanding_line_item_type = (
                    f'MONTHLY-OUTSTANDING-DEDUCTIONS-FROM-PREVIOUS-PAYROLLS-FOR-'
                    f'{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}'
                )
                # Before consuming, or the opening balance is already spent. Only the live
                # copy: this path does not touch the mirror, so the mirror keeps the figure
                # the original calculation gave it — which is the point of the mirror.
                arrears_owed = outstanding_recovery.arrears_owed(
                    OutstandingDeductions, employee, payroll_run.company,
                    payroll_run.pay_period,
                )

                recovered = outstanding_recovery.consume(
                    OutstandingDeductions, employee, payroll_run,
                    net_salary, total_deductions, outstanding_line_item_type,
                )
                line_items = recovered['line_items']
                net_salary = recovered['net_salary']
                total_deductions = recovered['total_deductions']

                # Keyed on the prefixed name, not the raw description — see the equivalent
                # loop in `_calculate_employee_payroll` for what the mismatched guard cost.
                outstanding_deduction_dict = {}
                for item in line_items:
                    key = f"Paid {item['description']}"
                    outstanding_deduction_dict.setdefault(key, float(0))
                    outstanding_deduction_dict[key] += float(item['amount'])

                # ============================================================================
                # STEP 7: VALIDATE CALCULATION AND UPDATE RECORD
                # ============================================================================

                # Verify the equation holds
                calculated_net = monthly_gross_salary - total_deductions
                if abs(calculated_net - net_salary) > Decimal('0.01'):  # Allow for minor rounding differences
                    raise serializers.ValidationError(
                        f'Calculation error for employee {employee.employee_id}: '
                        f'Gross ({monthly_gross_salary}) - Deductions ({total_deductions}) = {calculated_net} '
                        f'but Net Salary is {net_salary}'
                    )

                # Convert allowance and other dictionaries for line items
                allowance_data = {'line_items': []}
                for desc, amount in allowances_dict.items():
                    if Decimal(str(amount)) > 0:
                        item_data = {
                            'description': desc,
                            'amount': Decimal(str(amount)),
                            'line_item_type': f'MONTHLY-ALLOWANCE-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
                            'created_at': timezone.now()
                        }
                        # Preserve allowance type reference
                        if desc in original_allowance_references:
                            item_data['allowance_type'] = original_allowance_references[desc]
                        
                        allowance_data['line_items'].append(item_data)

                overtime_data = {'line_items': [], 'overtime_hours': overtime_hours}
                for desc, amount in overtime_dict.items():
                    if Decimal(str(amount)) > 0:
                        item_data = {
                            'description': desc,
                            'amount': Decimal(str(amount)),
                            'line_item_type': f'MONTHLY-OVERTIME-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
                            'created_at': timezone.now()
                        }
                        # Preserve overtime record reference
                        if desc in original_overtime_references:
                            item_data['overtime_record'] = original_overtime_references[desc]
                        
                        overtime_data['line_items'].append(item_data)

                bonus_data = {'line_items': []}
                for desc, amount in bonuses_dict.items():
                    if Decimal(str(amount)) > 0:
                        item_data = {
                            'description': desc,
                            'amount': Decimal(str(amount)),
                            'line_item_type': f'MONTHLY-BONUS-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
                            'created_at': timezone.now()
                        }
                        # Preserve bonus record reference
                        if desc in original_bonus_references:
                            item_data['bonus_record'] = original_bonus_references[desc]
                        
                        bonus_data['line_items'].append(item_data)


                # Update payroll record with both original and paid amounts
                payroll_record.allowances = allowances_dict
                if payroll_run.include_overtime:
                    payroll_record.overtime = overtime_dict
                if payroll_run.include_bonuses:
                    payroll_record.bonuses = bonuses_dict
                if payroll_settings.tax_calculation_enabled:
                    # Kept empty exactly like calculate_payroll_run does: the remaining tax
                    # after the company policy is informational and never user supplied.
                    payroll_record.remaining_amount_after_company_tax_policy = {}
                    payroll_record.tax_deductions = paid_tax_dict
                
                payroll_record.base_salary = base_salary
                for field, value in PayrollUtils._earned_fields(earned).items():
                    setattr(payroll_record, field, value)
                payroll_record.total_allowances = Decimal(total_allowances).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
                payroll_record.gross_salary = max(0, Decimal(monthly_gross_salary).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
                
                # PAID amounts (what was actually deducted)
                payroll_record.regular_deductions = paid_regular_deduction_dict
                if payroll_run.include_loans and not skip_loan:
                    payroll_record.loan_deductions = paid_loan_dict
                if payroll_run.include_advances:
                    payroll_record.advance_deductions = paid_advance_dict
                payroll_record.outstanding_deductions = outstanding_deduction_dict
                payroll_record.attendance_deductions = paid_attendance_dict
                payroll_record.outstanding_deductions_for_current_month = outstanding_dict
                payroll_record.arrears_owed_at_period_start = arrears_owed

                # ORIGINAL amounts (what should have been deducted) - Add these fields to your model if not present
                payroll_record.original_regular_deductions = original_regular_deduction_dict
                payroll_record.original_loan_deductions = original_loan_dict
                payroll_record.original_advance_deductions = original_advance_dict
                payroll_record.original_attendance_deductions = original_attendance_dict
                payroll_record.original_tax_deductions = original_tax_dict
                payroll_record.original_outstanding_deductions_for_current_month = outstanding_dict
                
                #overriding with user_outstanding deductions for current month
                if outstanding_dict and user_outstanding_deduction_for_current_month:
                    # Only honour overrides for deductions that actually fell short this run.
                    # The client echoes back the previously persisted outstanding values, so
                    # stale keys (settled, or no longer carried forward after a user edit)
                    # must be ignored instead of being re-added on top of the fresh amounts.
                    # A carried-forward tax is all-or-nothing as well, so a stale
                    # partial tax figure echoed by the client must not replace the
                    # full amount computed above.
                    filtered_user_outstanding = {
                        key: float(value)
                        for key, value in user_outstanding_deduction_for_current_month.items()
                        if key in outstanding_dict and key not in system_owned_outstanding_keys
                    }

                    if filtered_user_outstanding:
                        outstanding_dict.update(filtered_user_outstanding)
                        total_outstanding = Decimal('0.00')
                        for value in outstanding_dict.values():
                            total_outstanding += Decimal(str(value))

                        payroll_record.outstanding_deductions_for_current_month = outstanding_dict

                payroll_record.total_deductions = Decimal(total_deductions).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
                payroll_record.net_salary = max(0, Decimal(net_salary).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
                
                # Working data. The holiday and unpaid-day counts were missing here, so an
                # update accepted them and silently dropped them - a record could never
                # shed a stale holiday count once written.
                payroll_record.total_days_in_the_month = working_data['total_days_in_the_month']
                payroll_record.total_working_days = working_data['total_working_days']
                payroll_record.weekly_holidays = working_data['weekly_holidays']
                payroll_record.special_holidays = working_data['special_holidays']
                payroll_record.unpaid_days = working_data['unpaid_days']
                payroll_record.days_worked = working_data['days_worked']
                payroll_record.days_absent = working_data['days_absent']
                payroll_record.days_on_leave = working_data['days_on_leave']
                payroll_record.leave_breakdown = working_data['leave_breakdown']
                payroll_record.days_present = working_data['days_present']
                payroll_record.days_unrecorded = working_data['days_unrecorded']
                payroll_record.days_late = working_data['days_late']
                payroll_record.days_half_day = working_data['days_half_day']
                payroll_record.overtime_hours = overtime_hours
                payroll_record.remarks = remarks

                payroll_record.save(skip_recalculate=True)

        
                # Create new outstanding deductions record if needed
                if total_outstanding > Decimal('0.00'):
                    OutstandingDeductions.objects.create(
                        employee=employee,
                        payroll_run=payroll_run,
                        payroll_record=payroll_record,
                        total_outstanding=total_outstanding,
                        outstanding=outstanding_dict,
                        # Which advance or loan each carried amount belongs to, so next
                        # month collects the arrear instead of re-billing the balance.
                        outstanding_sources=state.outstanding_sources,
                    )
                
                # Create all line items
                all_line_items = (PayrollUtils._earned_base_line_items(earned, payroll_run)
                                + attendance_line_items + allowance_data['line_items'] + overtime_data['line_items'] +
                                bonus_data['line_items'] + deduction_line_items +
                                tax_line_items + loan_line_items +
                                advance_line_items + line_items)

                PayrollLineItem.objects.bulk_create([
                    PayrollLineItem(
                        payroll_record=payroll_record,
                        **{k: v for k, v in item_data.items() if k not in ['calculation_type', 'overtime_paid']}
                    )
                    for item_data in all_line_items
                ])

                return payroll_record

        except Exception as e:
            raise serializers.ValidationError(f"Error occurred when updating payroll record for employee - {record_data.get('employee_id_display', 'Unknown')} - {record_data.get('employee_name', 'Unknown')}: {str(e)}")
        
    # Rows of the tax breakdown that represent what is actually withheld from
    # this month's salary. Everything else in tax_data['line_items'] is annual
    # working (exemption, rebate, bracket breakdown) kept for the audit trail
    # and must never be deducted from net salary.
    MONTHLY_TAX_LINE_ITEM_PREFIX = 'MONTHLY-TAX-'

    @staticmethod
    def _apply_monthly_tax_deduction(tax_line_items, net_salary, total_deductions,
                                     total_outstanding, outstanding_dict, carry_forward):
        """Deduct the monthly tax, carrying forward whatever the salary cannot cover.

        Deduction priority, identical in both payroll paths:

            attendance -> dynamic (regular) deductions -> TAX -> loan -> advance

        so tax outranks loan repayment and advance recovery but yields to the
        dynamic deductions (Mess Fooding and friends). Like every other step of
        the waterfall it pays what fits and carries the shortfall to next month.

        Only the MONTHLY-TAX-* rows are withheld; the rest of tax_data['line_items']
        is annual working (exemption, rebate, bracket breakdown) kept for the audit
        trail and never deducted.

        Shared by calculate_payroll_run (via _calculate_employee_payroll) and
        update_payroll_record_calculation so both agree on the rule.
        """
        monthly_tax_items = []
        informational_items = []
        for item in tax_line_items:
            if str(item.get('line_item_type', '')).startswith(PayrollUtils.MONTHLY_TAX_LINE_ITEM_PREFIX):
                monthly_tax_items.append(item)
            else:
                informational_items.append(item)

        tax_due = sum((Decimal(str(item['amount'])) for item in monthly_tax_items), Decimal('0.00'))
        tax_paid = Decimal('0.00')
        outstanding_keys = []
        kept_items = []

        for item in monthly_tax_items:
            amount = Decimal(str(item['amount']))

            if not carry_forward and net_salary > Decimal('0.00'):
                paid = min(amount, net_salary)
            else:
                paid = Decimal('0.00')
            carried = amount - paid

            if carried > Decimal('0.00'):
                key = f"Outstanding {item['description']}"
                outstanding_dict[key] = float(Decimal(str(outstanding_dict.get(key, 0))) + carried)
                outstanding_keys.append(key)
                total_outstanding += carried
                carry_forward = True
                item['explanation'] = (
                    f"Actual deduction amount - {amount}. Deduction - {item['description']} is more than "
                    f"net monthly salary remaining this month. Amount to be paid this month for this "
                    f"deduction - {paid}/-. Remaining amount of, {carried} for this deduction is carried "
                    f"forward for next month"
                )
                item['formula'] = None

            if paid > Decimal('0.00'):
                net_salary -= paid
                total_deductions += paid
                tax_paid += paid

            # A zero tax row is kept as-is; only a row whose whole amount was
            # carried forward disappears from this month's line items.
            if paid > Decimal('0.00') or amount == Decimal('0.00'):
                item['amount'] = paid
                kept_items.append(item)

        return {
            'line_items': informational_items + kept_items,
            'net_salary': net_salary,
            'total_deductions': total_deductions,
            'total_outstanding': total_outstanding,
            'carry_forward': carry_forward,
            'tax_due': tax_due,
            'tax_paid': tax_paid,
            'outstanding_keys': outstanding_keys,
        }

    @staticmethod
    def _calculate_employee_payroll(payroll_settings, payroll_run, employee, include_overtime=True,
                                include_bonuses=True, include_loans=True, include_advances=True,
                                allowance_taxable=True, overtime_taxable=True, bonus_taxable=True,
                                override_rebate=False,skip_loan=False):
        """Calculate payroll for a single employee with original deduction tracking"""
        try:
            # Get employee's active salary structure
            with transaction.atomic():
                # Period-relative, not wall-clock relative: a leaver whose
                # assignment was closed on their exit date must still calculate,
                # and historical pay periods must be re-runnable.
                salary_structure = get_salary_structure_for_period(
                    employee, payroll_run.pay_period
                )

                if not salary_structure:
                    return None
                
                # Get salary details
                salary_type, base_salary = salary_structure.salary_type
                
                # Calculate working days and hours
                working_data = PayrollUtils._calculate_working_data(employee, payroll_run.pay_period)

                monthly_salary_line_items = None
                total_salary_deduction_due_to_late_and_absent = Decimal('0.00')
                # Earned pay (salaried): what the gross is built from, the unpaid days shown
                # beside it, and the rules it was priced with. Hourly stays on FULL.
                earned = None
                
                # Calculate actual base salary based on working hours/days
                if salary_type == "HOURLY_RATE":
                    monthly_salary = Decimal(base_salary * working_data['total_workhours']).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
                    ground_truth_salary = Decimal(salary_structure.salary_amount).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
                    total_salary_deduction_due_to_late_and_absent = max(0, ground_truth_salary - monthly_salary)
                    # A flat list of line-item dicts, exactly what the salaried branch
                    # below produces and what the attendance stage of the waterfall
                    # iterates. It used to be assigned as
                    # `monthly_salary_line_items['line_items']['line_items'] = ...` on a
                    # fresh `{}`, which raised KeyError before an hourly employee could
                    # ever be calculated.
                    _line_items = []
                    if total_salary_deduction_due_to_late_and_absent > 0:
                        _line_items.append({
                            'line_item_type': f'MONTHLY-ATTENDANCE-DEDUCTION-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
                            'description': f'Attendance Deduction',
                            'amount': total_salary_deduction_due_to_late_and_absent,
                            'calculation_type': 'ATTENDANCE PENALTY',
                            'explanation': f'Actual monthly salary - monthly salary calculated based on working hours',
                            'formula': f'{ground_truth_salary:.2f} - {monthly_salary:.2f} = {total_salary_deduction_due_to_late_and_absent:.2f}'
                        })
                    monthly_salary_line_items = _line_items
                else:
                    ground_truth_salary = Decimal(base_salary).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
                    monthly_salary_data = get_employee_salary_for_the_month(employee, working_data, payroll_settings.allow_late_penalty, payroll_run)
                    earned = monthly_salary_data.get('earned')
                    if earned is not None:
                        # Gross pays rate x paid days; only the penalties (late) are
                        # deducted. Absence and the rest were never earned - they are
                        # reported in `unpaid_attendance`, not deducted a second time.
                        monthly_salary_line_items = earned['penalty_items']
                    else:
                        monthly_salary_line_items = monthly_salary_data['line_items']['line_items']
                    total_salary_deduction_due_to_late_and_absent = monthly_salary_data['line_items']['total_salary_deduction_due_to_late_and_absent']

                # Fiscal year details
                fiscal_year_details = TaxCalculationService.calculate_fiscal_year_amount(payroll_run.company, ground_truth_salary, employee, payroll_run.pay_period)
                annual_salary = fiscal_year_details['fiscal_year_amount']
                fiscal_start_year = fiscal_year_details['fiscal_year_start']
                fiscal_end_year = fiscal_year_details['fiscal_year_end']
                months_in_fiscal_year = fiscal_year_details['months_in_fiscal_year']

                monthly_salary = ground_truth_salary
                # The salary the gross is built from. `monthly_salary` stays the full
                # contract salary: percentage allowances and deductions and the tax
                # projection are priced on the contract, not on the days worked.
                gross_base_salary = earned['earned_base'] if earned is not None else monthly_salary

                # Calculate allowances, overtime, bonuses (these don't change)
                allowance_data = PayrollUtils._calculate_allowances(
                    employee=employee, annual_salary=annual_salary, monthly_salary=monthly_salary,
                    company=payroll_run.company, pay_period=payroll_run.pay_period, allowance_taxable=allowance_taxable,
                    fiscal_year_start=fiscal_start_year, fiscal_year_end=fiscal_end_year, 
                    months_in_fiscal_year=months_in_fiscal_year, annual=False)

                overtime_data = PayrollUtils._calculate_overtime(employee, payroll_run.pay_period, fiscal_start_year, fiscal_end_year,
                                                                annual=False, overtime_taxable=overtime_taxable) if include_overtime else {
                    'total_overtime': Decimal('0.00'),
                    'overtime_hours': Decimal('0.00'),
                    'line_items': []
                }

                bonus_data = PayrollUtils._calculate_bonuses(employee, payroll_run.pay_period, fiscal_start_year, fiscal_end_year,
                                                            annual=False, bonus_taxable=bonus_taxable) if include_bonuses else {
                    'total_bonuses': Decimal('0.00'),
                    'line_items': []
                }


                # Calculate gross salary
                monthly_gross_salary = (gross_base_salary + allowance_data['total_allowances'] + bonus_data['total_bonuses'] + overtime_data['total_overtime'])
                

                # ============================================================================
                # STEP 1: CALCULATE ALL ORIGINAL DEDUCTION AMOUNTS (BEFORE NET SALARY LIMITS)
                # ============================================================================

                # Calculate original deductions
                deduction_data = PayrollUtils._calculate_deductions(
                    employee=employee, annual_salary=annual_salary, monthly_salary=monthly_salary,
                    company=payroll_run.company, pay_period=payroll_run.pay_period,
                    fiscal_year_start=fiscal_start_year, fiscal_year_end=fiscal_end_year,
                    months_in_fiscal_year=months_in_fiscal_year, annual=False,
                    payroll_run=payroll_run)

                # Calculate original loan deductions
                loan_data = PayrollUtils._calculate_loan_deductions(
                    employee=employee, pay_period=payroll_run.pay_period,
                    fiscal_year_start=fiscal_start_year, fiscal_year_end=fiscal_end_year,
                    months_in_fiscal_year=months_in_fiscal_year, annual=False) if include_loans and not skip_loan else {
                    'loan_deductions': Decimal('0.00'),
                    'line_items': []
                }

                # Calculate original advance deductions
                advance_data = PayrollUtils._calculate_advance_deductions(
                    employee=employee, pay_period=payroll_run.pay_period,
                    fiscal_year_start=fiscal_start_year, fiscal_year_end=fiscal_end_year,
                    months_in_fiscal_year=months_in_fiscal_year, annual=False) if include_advances else {
                    'advance_deductions': Decimal('0.00'),
                    'line_items': []
                }

                # CAPTURE ORIGINAL DEDUCTION AMOUNTS BEFORE ANY MODIFICATIONS
                
                # Original regular deductions
                original_regular_deduction_dict = {}
                for item in deduction_data['line_items']:
                    if item['description'] not in original_regular_deduction_dict:
                        original_regular_deduction_dict[item['description']] = float(0)
                    original_regular_deduction_dict[item['description']] += float(item['amount'])

                # Original loan deductions
                original_loan_dict = {}
                if include_loans:
                    original_loan_dict = {}
                    for item in loan_data['line_items']:
                        if item['description'] not in original_loan_dict:
                            original_loan_dict[item['description']] = float(0)
                        original_loan_dict[item['description']] += float(item['amount'])

                # Original advance deductions
                original_advance_dict = {}
                if include_advances:
                    original_advance_dict = {}
                    for item in advance_data['line_items']:
                        if 'Advance Recovery' not in original_advance_dict:
                            original_advance_dict['Advance Recovery'] = float(0)
                        original_advance_dict['Advance Recovery'] += float(item['amount'])

                # Original attendance deductions
                original_attendance_dict = {}
                if monthly_salary_line_items:
                    for item in monthly_salary_line_items:
                        if item['description'] == 'Attendance Deduction':
                            if 'Attendance Deduction' not in original_attendance_dict:
                                original_attendance_dict['Attendance Deduction'] = float(0)
                            original_attendance_dict['Attendance Deduction'] += float(item['amount'])

                # ============================================================================
                # STEP 2: CALCULATE TAX AND PROCEED 
                # ============================================================================

                if payroll_settings.tax_calculation_enabled:
                    if payroll_settings.auto_calculate_tax:
                        tax_data = PayrollUtils._calculate_tax(
                            annual_salary=annual_salary, company=payroll_run.company, employee=employee,
                            monthly_salary=monthly_salary, payroll_run=payroll_run, taxable=True, 
                            fiscal_start_year=fiscal_start_year, fiscal_end_year=fiscal_end_year, 
                            months_in_fiscal_year=months_in_fiscal_year, annual=True,
                            override_rebate=override_rebate)

                        temp_line_items = copy.deepcopy(tax_data['line_items'])
                        for item in temp_line_items:
                            item['amount'] = str(item['amount'])
                            item['created_at'] = str(item['created_at'])
                            if 'allowance_type' in item:
                                item['allowance_type'] = str(item['allowance_type'].allowance_name)
                            if 'deduction_type' in item:
                                item['deduction_type'] = str(item['deduction_type'].deduction_name)
                            if 'overtime_record' in item:
                                item['overtime_record'] = str(item['overtime_record'].overtime_type.overtime_name)
                            if 'bonus_record' in item and item['bonus_record']:
                                item['bonus_record'] = str(item['bonus_record'].bonus_type.bonus_name)
                            if 'loan' in item:
                                item['loan'] = str(item['loan'].loan_type.loan_name)
                            if 'advance' in item:
                                item['advance'] = str(f"Recovered advance for Advance Amount Taken: {item['advance'].advance_amount}")
                        TaxDetails.objects.create(
                            payroll_run = payroll_run,
                            employee = employee,
                            tax_details = temp_line_items
                        )
                    else:
                        fixed_tax_record = EmployeeTax.objects.filter(company=payroll_run.company, employee=employee).first()
                        fixed_tax_amount = fixed_tax_record.amount if fixed_tax_record else Decimal('0.00')

                        tax_data = {
                            'total_tax': fixed_tax_amount,
                            'monthly_tax': fixed_tax_amount,
                            'monthly_remaining_tax': Decimal('0.00'),
                            'line_items': [{
                                'line_item_type': f'MONTHLY-TAX-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
                                'description': 'Monthly Tax Deduction From Salary',
                                'amount': fixed_tax_amount,
                                'explanation': 'Fixed monthly tax amount configured for this employee (auto tax calculation disabled).',
                                'formula': f'Fixed amount = {fixed_tax_amount:,.2f}',
                                'created_at': timezone.now()
                            }]
                        }

                        temp_line_items = copy.deepcopy(tax_data['line_items'])
                        for item in temp_line_items:
                            item['amount'] = str(item['amount'])
                            item['created_at'] = str(item['created_at'])
                        TaxDetails.objects.create(
                            payroll_run = payroll_run,
                            employee = employee,
                            tax_details = temp_line_items
                        )
                else:
                    tax_data = {'monthly_tax': Decimal('0.00'), 'monthly_remaining_tax': Decimal('0.00'), 'line_items': []}


                # Initialize variables
                monthly_gross_salary = Decimal('0.00')
                net_salary = Decimal('0.00')
                total_deductions = Decimal('0.00')
                total_allowances = Decimal('0.00')

                allowance = Decimal('0.00')
                overtime = Decimal('0.00')
                bonuses = Decimal('0.00')
                remaining_tax = Decimal('0.00')

                regular_deduction = Decimal('0.00')
                loan_deduction = Decimal('0.00')
                advance_deduction = Decimal('0.00')
                attendance_deduction = Decimal('0.00')
                outstanding_deduction = Decimal('0.00')
                outstanding_deduction_system_generated = Decimal('0.00')

                # Build allowance, overtime, bonus dictionaries
                allowance_dict = {}
                for item in allowance_data['line_items']:
                    if item['description'] not in allowance_dict:
                        allowance_dict[item['description']] = float(0)
                    allowance_dict[item['description']] += float(item['amount'])
                    allowance += item['amount']
                    total_allowances += item['amount']

                overtime_dict = {}
                if include_overtime:
                    overtime_dict = {}
                    for item in overtime_data['line_items']:
                        if item['description'] not in overtime_dict:
                            overtime_dict[item['description']] = float(0)
                        overtime_dict[item['description']] += float(item['amount'])
                        overtime += item['amount']
                        total_allowances += item['amount']

                bonus_dict = {}
                if include_bonuses:
                    bonus_dict = {}
                    for item in bonus_data['line_items']:
                        if item['description'] not in bonus_dict:
                            bonus_dict[item['description']] = float(0)
                        bonus_dict[item['description']] += float(item['amount'])
                        bonuses += item['amount']
                        total_allowances += item['amount']

                # Calculate gross salary
                monthly_gross_salary = (gross_base_salary + allowance_data['total_allowances'] + bonus_data['total_bonuses'] + overtime_data['total_overtime'])

                tax_dict = {}
                original_tax_dict = {}
                remaining_tax_amount_dict = {}
                if payroll_settings.tax_calculation_enabled:
                    original_tax_dict['Monthly Tax'] = float(tax_data['monthly_tax'])

                # Deduction priority: attendance -> dynamic (regular) deductions -> tax
                # -> loan -> advance. Tax goes through the same net-salary waterfall below
                # instead of being subtracted from gross salary up front.
                net_salary = monthly_gross_salary

                total_outstanding = Decimal('0.00')
                outstanding_dict = {}

                # ============================================================================
                # STEP 3: APPLY THE DEDUCTION WATERFALL
                # ============================================================================
                #
                # One rule, applied to each family in turn. It used to be five copies of the
                # same 28-line loop here and four more in update_payroll_record_calculation;
                # see calculation/waterfall.py for the rule and why the order matters.

                state = waterfall.WaterfallState(
                    net_salary=net_salary,
                    total_deductions=total_deductions,
                    total_outstanding=total_outstanding,
                    outstanding=outstanding_dict,
                )

                attendance_line_items = waterfall.apply_stage(monthly_salary_line_items, state)
                deduction_line_items = waterfall.apply_stage(deduction_data['line_items'], state)

                # Tax keeps its own helper: it has to separate the deductible MONTHLY-TAX-*
                # rows from the annual working (exemption, rebate, bracket breakdown) that is
                # kept for the audit trail and never deducted.
                tax_waterfall = PayrollUtils._apply_monthly_tax_deduction(
                    tax_data['line_items'] if payroll_settings.tax_calculation_enabled else [],
                    state.net_salary, state.total_deductions, state.total_outstanding,
                    state.outstanding, state.carry_forward,
                )
                tax_line_items = tax_waterfall['line_items']
                state.net_salary = tax_waterfall['net_salary']
                state.total_deductions = tax_waterfall['total_deductions']
                state.total_outstanding = tax_waterfall['total_outstanding']
                state.carry_forward = tax_waterfall['carry_forward']

                loan_line_items = []
                if include_loans and not skip_loan:
                    loan_line_items = waterfall.apply_stage(loan_data['line_items'], state)

                # Advance recovery runs last of the recoveries: it is the most flexible
                # deduction, so it is the one that gets short-paid and carried forward.
                advance_line_items = []
                if include_advances:
                    advance_line_items = waterfall.apply_stage(advance_data['line_items'], state)

                net_salary, total_deductions, total_outstanding, carry_forward = state.as_tuple()
                outstanding_dict = state.outstanding


                # Build PAID deduction dictionaries (what was actually deducted)
                tax_dict = {}
                if payroll_settings.tax_calculation_enabled:
                    tax_dict['Monthly Tax'] = float(tax_waterfall['tax_paid'])

                regular_deduction_dict = {}
                for item in deduction_line_items:
                    if item['description'] not in regular_deduction_dict:
                        regular_deduction_dict[item['description']] = float(0)
                    regular_deduction_dict[item['description']] += float(item['amount'])
                    regular_deduction += item['amount']

                loan_dict = {}
                if include_loans and not skip_loan:
                    loan_dict = {}
                    for item in loan_line_items:
                        if item['description'] not in loan_dict:
                            loan_dict[item['description']] = float(0)
                        loan_dict[item['description']] += float(item['amount'])
                        loan_deduction += item['amount']

                advance_dict = {}
                if include_advances:
                    advance_dict = {}
                    for item in advance_line_items: 
                        if 'Advance Recovery' not in advance_dict:
                            advance_dict['Advance Recovery'] = float(0)
                        advance_dict['Advance Recovery'] += float(item['amount'])
                        advance_deduction += item['amount']

                attendance_dict = {}
                for item in attendance_line_items:
                    if item['description'] not in attendance_dict:
                        attendance_dict[item['description']] = float(0)
                    attendance_dict[item['description']] += float(item['amount'])
                    attendance_deduction += item['amount']
                
                net_salary_copy = net_salary
                total_deductions_copy = total_deductions

                # Recover what earlier pay periods carried forward, against whatever salary
                # this month's own deductions left behind. Two calls rather than two 50-line
                # copies of the same loop; the mirror consumes its own rows so the "as
                # calculated" record stays a faithful original.
                outstanding_line_item_type = (
                    f'MONTHLY-OUTSTANDING-DEDUCTIONS-FROM-PREVIOUS-PAYROLLS-FOR-'
                    f'{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}'
                )
                # Read what is owed *before* consuming: consume draws the same rows down in
                # place, so afterwards the opening balance is gone. One snapshot per copy,
                # because each consumes its own rows.
                arrears_owed = outstanding_recovery.arrears_owed(
                    OutstandingDeductions, employee, payroll_run.company,
                    payroll_run.pay_period,
                )
                arrears_owed_copy = outstanding_recovery.arrears_owed(
                    OutstandingDeductionsSystemGenerated, employee, payroll_run.company,
                    payroll_run.pay_period,
                )

                recovered = outstanding_recovery.consume(
                    OutstandingDeductions, employee, payroll_run,
                    net_salary, total_deductions, outstanding_line_item_type,
                )
                line_items = recovered['line_items']
                net_salary = recovered['net_salary']
                total_deductions = recovered['total_deductions']

                recovered_system_generated = outstanding_recovery.consume(
                    OutstandingDeductionsSystemGenerated, employee, payroll_run,
                    net_salary_copy, total_deductions_copy, outstanding_line_item_type,
                )
                line_items_system_generated = recovered_system_generated['line_items']
                net_salary_copy = recovered_system_generated['net_salary']
                total_deductions_copy = recovered_system_generated['total_deductions']

                # The guard has to test the *prefixed* key, which is the one being written.
                # Testing `item['description']` against a dict keyed 'Paid <description>'
                # never matched, so the accumulator was reset to zero on every repeat and
                # only the last item of a repeated key survived: `total_deductions` counted
                # them all while the 'Paid Outstanding ...' column and the sheet's Adjust
                # total showed one. Repeats are now the normal case rather than the corner
                # one - arrears against several advances share a description, and each
                # arrives as its own line item so approval can settle its own balance.
                outstanding_deduction_system_generated_dict = {}
                for item in line_items_system_generated:
                    key = f"Paid {item['description']}"
                    outstanding_deduction_system_generated_dict.setdefault(key, float(0))
                    outstanding_deduction_system_generated_dict[key] += float(item['amount'])
                    outstanding_deduction_system_generated += item['amount']

                outstanding_deduction_dict = {}
                for item in line_items:
                    key = f"Paid {item['description']}"
                    outstanding_deduction_dict.setdefault(key, float(0))
                    outstanding_deduction_dict[key] += float(item['amount'])
                    outstanding_deduction += item['amount']

                # ============================================================================
                # STEP 4: PERSIST — the record, its untouched mirror, and their line items
                # ============================================================================
                #
                # Both copies share every value except the two the arrears recovery moved.
                # Written from one payload rather than two field-by-field constructors; see
                # calculation/persistence.py.

                shared = {
                    'payroll_run': payroll_run,
                    'employee': employee,
                    # Frozen here, so a later change to the employee does not rewrite this
                    # run. Recalculating the record is what picks up a new value.
                    **snapshot_fields(employee),
                    'base_salary': Decimal(max(0, monthly_salary)).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
                    'allowances': allowance_dict,
                    'overtime': overtime_dict,
                    'bonuses': bonus_dict,
                    'remaining_amount_after_company_tax_policy': remaining_tax_amount_dict,
                    'total_allowances': Decimal(total_allowances).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
                    'gross_salary': max(0, Decimal(monthly_gross_salary).quantize(Decimal('1'), rounding=ROUND_HALF_UP)),
                    **PayrollUtils._earned_fields(earned),
                    'regular_deductions': regular_deduction_dict,
                    'tax_deductions': tax_dict,
                    'loan_deductions': loan_dict,
                    'advance_deductions': advance_dict,
                    'outstanding_deductions_for_current_month': outstanding_dict,
                    'attendance_deductions': attendance_dict,
                    'total_days_in_the_month': working_data['total_days_in_the_month'],
                    'total_working_days': working_data['total_working_days'],
                    'weekly_holidays': working_data['weekly_holidays'],
                    'special_holidays': working_data['special_holidays'],
                    'unpaid_days': working_data['unpaid_days'],
                    'days_worked': working_data['days_worked'],
                    'days_absent': working_data['days_absent'],
                    'days_on_leave': working_data['days_on_leave'],
                    'leave_breakdown': working_data['leave_breakdown'],
                    'days_present': working_data['days_present'],
                    'days_unrecorded': working_data['days_unrecorded'],
                    'days_late': working_data['days_late'],
                    'days_half_day': working_data['days_half_day'],
                    'overtime_hours': overtime_data['overtime_hours'],
                }
                originals = {
                    'original_regular_deductions': original_regular_deduction_dict,
                    'original_loan_deductions': original_loan_dict,
                    'original_advance_deductions': original_advance_dict,
                    'original_attendance_deductions': original_attendance_dict,
                    'original_tax_deductions': original_tax_dict,
                    'original_outstanding_deductions_for_current_month': outstanding_dict,
                }

                payroll_record = persistence.write_record(
                    PayrollRecord,
                    {**shared, 'outstanding_deductions': outstanding_deduction_dict},
                    {
                        'total_deductions': Decimal(total_deductions).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
                        'net_salary': max(0, Decimal(net_salary).quantize(Decimal('1'), rounding=ROUND_HALF_UP)),
                        'arrears_owed_at_period_start': arrears_owed,
                    },
                    originals,
                )
                payroll_record_system_generated = persistence.write_record(
                    PayrollRecordSystemGenerated,
                    {**shared, 'outstanding_deductions': outstanding_deduction_system_generated_dict},
                    {
                        'total_deductions': Decimal(total_deductions_copy).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
                        'net_salary': max(0, Decimal(net_salary_copy).quantize(Decimal('1'), rounding=ROUND_HALF_UP)),
                        'arrears_owed_at_period_start': arrears_owed_copy,
                    },
                    originals,
                )

                if total_outstanding > Decimal('0.00'):
                    persistence.write_outstanding(
                        OutstandingDeductions, employee, payroll_run, payroll_record,
                        total_outstanding, outstanding_dict, state.outstanding_sources,
                    )
                    persistence.write_outstanding(
                        OutstandingDeductionsSystemGenerated, employee, payroll_run,
                        payroll_record_system_generated, total_outstanding, outstanding_dict,
                        state.outstanding_sources,
                    )

                # Line items, in the order the engine produced them — which is the order the
                # record sheet and the reports show the deductions in. See deductions/ordering.
                earned_line_items = PayrollUtils._earned_base_line_items(earned, payroll_run)
                earned_line_items += list(allowance_data['line_items'])
                if include_bonuses:
                    earned_line_items += bonus_data['line_items']
                if include_overtime:
                    earned_line_items += overtime_data['line_items']

                deducted_line_items = list(attendance_line_items) + list(deduction_line_items)
                if payroll_settings.tax_calculation_enabled:
                    deducted_line_items += tax_line_items
                if include_loans:
                    deducted_line_items += loan_line_items
                if include_advances:
                    deducted_line_items += advance_line_items

                persistence.write_line_items(
                    PayrollLineItem, payroll_record,
                    earned_line_items + deducted_line_items + line_items,
                )
                persistence.write_line_items(
                    PayrollLineItemSystemGenerated, payroll_record_system_generated,
                    earned_line_items + deducted_line_items + line_items_system_generated,
                )

                return payroll_record

        except Exception as e:
            raise Exception(f"Error calculating payroll for employee {employee.employee_id}: {str(e)}")

    @staticmethod
    def _calculate_working_data(employee, pay_period):
        """Working days, holidays, attendance counts and hours for one pay period.

        Everything is derived from a single pass over the period's dates, so the parts
        always reconcile - which is what the payroll record sheet validates a row
        against before it will save:

            total_working_days + weekly_holidays + special_holidays + unpaid_days
                == total_days_in_the_month
            days_present + days_late + days_half_day + days_on_leave + days_absent
                + days_unrecorded == total_working_days
            sum(leave_breakdown.values()) == days_on_leave

        Absent, late, half day and leave are counted from actual attendance records;
        present is the remainder *of the days that have a record*, and ``days_unrecorded``
        is everything else. See the comment at the counting step for why deriving *absent*
        as the remainder instead would zero the salary of anyone with no attendance data.
        What ``days_unrecorded`` changes first is the *claim*: a month nobody recorded
        attendance for used to report every employee present for every working day, and now
        reports what it actually knows, which is nothing.

        What those days *cost* is a company policy, priced by the ``unrecorded`` attendance
        rule (``attendance_rules.STATUS_UNRECORDED``). It is seeded at full pay, so the
        default is what it has always been - a working day the sync never covered is still
        paid rather than penalised - and a company that requires attendance to be recorded
        before it will pay for a day can set the rule below 100% instead.

        The previous implementation summed four independent terms - stored 'absent'
        records, a loop over days not yet reached, days before joining and days after
        termination - counting raw calendar days for two of them and
        ``settings.working_days`` for another, and it could exceed the length of the
        period entirely: the "not yet reached" loop started at ``today + 1`` rather than
        at the period start, so a pay period ending in the future accrued one absent day
        for every working day between *now* and the period end, including every day
        before the period began.

        Holidays come from ``attendance.holiday_calendar.HolidayCalendar``, the same
        resolver the attendance module uses, so the two modules agree. Payroll's own
        copy (``get_pay_period_holidays_count`` / ``get_other_holidays_count``) matched
        ``location`` exactly and so never saw a company-wide holiday - weekly_holidays
        was structurally 0 on every payslip, and those days fell through to absent.
        """
        from attendance.holiday_calendar import HolidayCalendar

        total_days_in_the_month = (pay_period.end_date - pay_period.start_date).days + 1

        # The paid window is the employment period clamped to the pay period.
        # Both bounds inclusive; the exit date is the employee's last paid day.
        paid_start, paid_end = get_paid_window(employee, pay_period)

        if paid_start > paid_end:
            # Not employed during this period at all. Eligibility should have
            # caught this upstream; do not emit a nonsensical absent count.
            return PayrollUtils._empty_working_data(total_days_in_the_month)

        # Payroll resolves an employee's location as salary-then-working - the rule every
        # eligibility filter uses to decide which run someone belongs to - so the holiday
        # calendar has to be built against the same one.
        location = payroll_location(employee)

        calendar = HolidayCalendar(
            employee.employee_company,
            pay_period.start_date,
            pay_period.end_date,
            locations=[location] if location else None,
        ).load_employee_specific([employee])

        # HolidayCalendar reads weekly offs from Holiday rows only. A company that
        # configured AttendanceSettings.working_days but never got the matching weekly
        # Holiday row - Holiday.save() auto-populates it, but inside a bare `except: pass` -
        # would otherwise have all seven days counted as working days, and the weekend
        # deducted as absence. Take the union of the two sources.
        settings = getattr(employee.employee_company, 'attendance_settings', None)
        configured_working_days = set()
        if settings and settings.working_days:
            configured_working_days = {str(day).strip().lower() for day in settings.working_days}

        weekly_holidays = 0
        special_holidays = 0
        unpaid_days = 0
        working_dates = set()

        for offset in range(total_days_in_the_month):
            date = pay_period.start_date + timedelta(days=offset)

            if not (paid_start <= date <= paid_end):
                # Before joining or after exit. Not worked, but not absenteeism either:
                # these are prorated away rather than deducted as a penalty. A holiday
                # outside the paid window is not a paid holiday, so it lands here too.
                unpaid_days += 1
                continue

            if calendar.is_off_for(employee, date, location):
                # An employee-specific weekly off has no Holiday row behind it, so a
                # missing row means a per-employee weekly off, not a one-off holiday.
                holiday = calendar.holiday_for(date, location)
                if holiday is None or holiday.is_recurring_weekly:
                    weekly_holidays += 1
                else:
                    special_holidays += 1
                continue

            if (configured_working_days
                    and date.strftime('%A').lower() not in configured_working_days):
                weekly_holidays += 1
                continue

            working_dates.add(date)

        total_working_days = len(working_dates)

        # One query, counted in Python. This used to be five separate querysets plus an
        # aggregate - six round trips per employee, per run.
        counts = Counter()
        total_workhours = Decimal('0.00')
        total_overtime = Decimal('0.00')
        # The dates behind `counts[ON_LEAVE]`, not just how many there are. The leave
        # breakdown has to name the *same* days this counts, or the two disagree and the
        # record sheet reports a day-sum mismatch on a row whose counts are correct.
        on_leave_dates = set()

        rows = AttendanceRecord.objects.filter(
            employee=employee, date__range=[paid_start, paid_end],
        ).values_list('date', 'status', 'workhours', 'overtime_hours')

        for date, status, workhours, overtime_hours in rows:
            # A record on a holiday, or outside the paid window, says nothing about
            # attendance on a working day.
            if date not in working_dates:
                continue
            counts[status] += 1
            if status == AttendanceStatus.ON_LEAVE:
                on_leave_dates.add(date)
            total_workhours += workhours or Decimal('0.00')
            total_overtime += overtime_hours or Decimal('0.00')

        # Everything that costs the employee money is counted from an actual record:
        # deducting pay needs positive evidence, and a working day with no record at all
        # is not evidence of anything. The sync writes an explicit 'absent' row for every
        # working day nobody punched in on, so a properly synced period has a record for
        # every day and this is exact; on a period the sync never covered it errs towards
        # paying people rather than towards zeroing their salary.
        #
        # Deriving *absent* as the remainder instead - which is what a naive reading of
        # the day-sum identity suggests - looks equivalent and is not: an employee with
        # no attendance data would be marked absent for every working day of the month
        # and, with the cap in get_employee_salary_for_the_month, paid nothing at all.
        days_absent = counts[AttendanceStatus.ABSENT]
        days_late = counts[AttendanceStatus.LATE]
        days_half_day = counts[AttendanceStatus.HALF_DAY]
        days_on_leave = counts[AttendanceStatus.ON_LEAVE]

        # Paid and unpaid leave are the same attendance status - only the leave policy
        # behind the request tells them apart, and nothing used to look. So a company
        # granting unpaid leave paid full salary for it. The split is reported here and
        # priced by the attendance rules; `days_on_leave` stays their sum, so the
        # day-sum identity this method guarantees is untouched.
        days_on_leave_unpaid = PayrollUtils._count_unpaid_leave_days(
            employee, paid_start, paid_end, working_dates,
        )
        days_on_leave_unpaid = min(days_on_leave_unpaid, days_on_leave)
        days_on_leave_paid = days_on_leave - days_on_leave_unpaid

        # One record per employee per date (a unique constraint), and only dates inside
        # `working_dates` were counted above, so this is exactly the working days the
        # attendance module has an opinion about.
        recorded_days = sum(counts.values())

        # Present is the remainder *of the recorded days*, not of the period. It still
        # absorbs the statuses with no counter of their own (holiday, exchanged leave),
        # which is what `counts_for_rules` subtracts back out.
        #
        # It used to be the remainder of `total_working_days`, which made every working
        # day nobody had recorded anything for read as present: a month the attendance
        # sync never covered reported all 63 employees present for all 22 working days,
        # on no evidence whatsoever.
        days_present = max(
            0,
            recorded_days - days_absent - days_late - days_half_day - days_on_leave,
        )

        # The working days no attendance record covers. Not present - nobody has said
        # anybody was there - and deliberately not absent either: absence is a recorded
        # judgement and this bucket has no record behind it at all. Splitting these out of
        # `days_present` is what stops an unrecorded month from claiming attendance.
        #
        # Priced by the `unrecorded` attendance rule, which is seeded at full pay: a period
        # the sync missed pays in full exactly as it did before unless the company says
        # otherwise. See `attendance_rules.counts_for_rules`.
        days_unrecorded = total_working_days - recorded_days
        days_worked = days_present + days_late + days_half_day

        # Built from `on_leave_dates`, so it sums to `days_on_leave` by construction. It is
        # produced here rather than by a caller because this is the only place that knows
        # which dates were working days and which fell inside the paid window.
        leave_breakdown = PayrollUtils._calculate_leave_breakdown(
            employee, paid_start, paid_end, on_leave_dates,
        )

        return {
            'total_working_days': total_working_days,
            'total_days_in_the_month': total_days_in_the_month,
            'weekly_holidays': weekly_holidays,
            'special_holidays': special_holidays,
            'unpaid_days': unpaid_days,
            'days_worked': days_worked,
            'days_absent': days_absent,
            'days_on_leave': days_on_leave,
            'days_present': days_present,
            'days_unrecorded': days_unrecorded,
            'days_half_day': days_half_day,
            'days_late': days_late,
            'days_on_leave_paid': days_on_leave_paid,
            'days_on_leave_unpaid': days_on_leave_unpaid,
            'leave_breakdown': leave_breakdown,
            # Every status that has a record on a working day, including the ones with
            # no counter of their own (holiday, exchanged leave). The attendance rules
            # price statuses this method has no dedicated key for, and deriving them
            # from `days_present` - which is a remainder and contains them - would
            # count the same day twice. Free: the Counter above is already built.
            'status_counts': {str(status): count for status, count in counts.items()},
            'total_workhours': total_workhours,
            'total_overtime_hours': total_overtime,
            'note': 'Total overtime hours here is retrieved from AttendanceRecord. Requests for this overtimes are made, in OverTimeRecord but those which are approved and finally marked as paid, those overtimes are taxable. So this total overtime may be more than that found in overtime record.'
        }

    @staticmethod
    def _count_unpaid_leave_days(employee, paid_start, paid_end, working_dates):
        """Working days covered by an approved leave request against an *unpaid* policy.

        One query. Requests are matched by overlap rather than by containment: the
        leave breakdown next door uses ``start >= period_start AND end <= period_end``,
        which silently drops any leave that straddles a period boundary — and a leave
        that straddles a boundary is precisely the one whose days fall in two runs.

        Counted by expanding to dates and intersecting with ``working_dates``, not from
        ``LeaveRequest.leave_days``: that field counts the whole request, including its
        days in other months and its weekends.
        """
        from service_leave_management.models import LeaveRequest

        leave_dates = set()
        requests = LeaveRequest.objects.filter(
            employee=employee,
            status='Approved',
            leave_policy__is_paid=False,
            leave_start_date__lte=paid_end,
            leave_end_date__gte=paid_start,
        ).values_list('leave_start_date', 'leave_end_date')

        for start, end in requests:
            cursor = max(start, paid_start)
            last = min(end, paid_end)
            while cursor <= last:
                if cursor in working_dates:
                    leave_dates.add(cursor)
                cursor += timedelta(days=1)

        return len(leave_dates)

    # The bucket for leave days no approved request accounts for. Named rather than
    # anonymous so a reader of the payslip can see that the days are real and only their
    # classification is missing.
    UNSPECIFIED_LEAVE = 'Unspecified Leave'

    @staticmethod
    def _reconcile_leave_breakdown(leave_breakdown, days_on_leave):
        """Force ``sum(breakdown) == days_on_leave`` after an operator edits the leave count.

        The record sheet lets someone set ``days_on_leave`` by hand; the breakdown behind it
        is derived from attendance and cannot follow. Rather than let the two drift - which
        is what the sheet reports as a day-sum mismatch - the difference is carried in
        :attr:`UNSPECIFIED_LEAVE`, and taken back out of it first when the edit goes the
        other way. Only when that bucket is exhausted are the classified types trimmed, in a
        deterministic order, so the same edit always produces the same breakdown.
        """
        breakdown = dict(leave_breakdown or {})
        delta = int(days_on_leave) - sum(breakdown.values())

        if delta > 0:
            breakdown[PayrollUtils.UNSPECIFIED_LEAVE] = (
                breakdown.get(PayrollUtils.UNSPECIFIED_LEAVE, 0) + delta
            )
            return breakdown

        shortfall = -delta
        if shortfall <= 0:
            return breakdown

        # Unspecified days are the least informative, so they are given up first.
        order = [PayrollUtils.UNSPECIFIED_LEAVE] + sorted(
            key for key in breakdown if key != PayrollUtils.UNSPECIFIED_LEAVE
        )
        for key in order:
            if shortfall <= 0:
                break
            taken = min(breakdown.get(key, 0), shortfall)
            if taken:
                breakdown[key] -= taken
                shortfall -= taken

        return breakdown

    @staticmethod
    def _empty_working_data(total_days_in_the_month):
        """Zeroed working data for an employee not employed during the period.

        Every day of the period is unpaid, so the day-sum identity still holds.
        """
        return {
            'total_working_days': 0,
            'total_days_in_the_month': total_days_in_the_month,
            'weekly_holidays': 0,
            'special_holidays': 0,
            'unpaid_days': total_days_in_the_month,
            'days_worked': 0,
            'days_absent': 0,
            'days_on_leave': 0,
            'days_present': 0,
            'days_unrecorded': 0,
            'days_half_day': 0,
            'days_late': 0,
            'days_on_leave_paid': 0,
            'days_on_leave_unpaid': 0,
            'leave_breakdown': {},
            'status_counts': {},
            'total_workhours': Decimal('0.00'),
            'total_overtime_hours': Decimal('0.00'),
        }

    @staticmethod
    def _calculate_leave_breakdown(employee, paid_start, paid_end, on_leave_dates):
        """Split ``days_on_leave`` by leave type, over the dates that produced it.

        ``on_leave_dates`` is the set of *working* days inside the paid window that carry an
        ON_LEAVE attendance record — exactly the days ``days_on_leave`` counts. This method
        only ever labels those days, so::

            sum(leave_breakdown.values()) == days_on_leave

        holds by construction rather than by coincidence. That identity is what the payroll
        record sheet validates a row against, and it used not to hold, for four reasons this
        signature and body remove:

        * **Containment.** The filter was ``leave_start_date >= period_start AND
          leave_end_date <= period_end``, so a request straddling a month boundary was
          dropped from *both* months - the August day of a 31 Jul → 1 Aug leave was counted
          as ON_LEAVE by attendance and appeared in no leave column at all. Requests are
          matched by overlap now, the same way :meth:`_count_unpaid_leave_days` always did.
        * **``leave_days``.** The whole request was added to the total, including its days in
          other months and its weekends. Days are counted here, from the intersection.
        * **Holidays.** Nothing intersected with the working days, so leave falling on a
          weekly off was counted both as leave and as a holiday.
        * **The paid window.** Nothing clamped to joining / exit.

        A day no approved request explains - attendance says ON_LEAVE but the request was
        deleted, or was recorded straight onto the attendance sheet - lands in
        :attr:`UNSPECIFIED_LEAVE` rather than being silently dropped, because dropping it is
        what broke the identity in the first place.

        Every active ``CompanyLeavePolicy`` type is seeded at zero so the sheet's dynamic
        leave columns stay stable across employees and months.

        Frozen onto the payroll record by the caller, so it stays accurate for that pay
        period even if a CompanyLeavePolicy is later deactivated, renamed or deleted.
        """
        from service_leave_management.models import CompanyLeavePolicy, LeaveRequest

        leave = {
            category.leave_type: 0
            for category in CompanyLeavePolicy.objects.filter(
                company=employee.employee_company, is_active=True,
            )
        }

        if not on_leave_dates:
            return leave

        # Overlap, not containment: a leave that straddles a period boundary is precisely
        # the one whose days fall in two runs, and each run needs its own half.
        requests = LeaveRequest.objects.filter(
            employee=employee,
            status='Approved',
            leave_start_date__lte=paid_end,
            leave_end_date__gte=paid_start,
        ).select_related('leave_policy').order_by('leave_start_date', 'id')

        # One label per date. Requests can overlap - a cancelled-and-reraised pair, or two
        # types across one span - and counting a day under both would put the total above
        # `days_on_leave` again. First request by start date wins, deterministically.
        labelled = {}
        for request in requests:
            policy = request.leave_policy
            if policy is None:
                continue
            cursor = max(request.leave_start_date, paid_start)
            last = min(request.leave_end_date, paid_end)
            while cursor <= last:
                if cursor in on_leave_dates and cursor not in labelled:
                    labelled[cursor] = policy.leave_type
                cursor += timedelta(days=1)

        for leave_type in labelled.values():
            leave[leave_type] = leave.get(leave_type, 0) + 1

        unexplained = len(on_leave_dates) - len(labelled)
        if unexplained > 0:
            leave[PayrollUtils.UNSPECIFIED_LEAVE] = (
                leave.get(PayrollUtils.UNSPECIFIED_LEAVE, 0) + unexplained
            )

        return leave

    @staticmethod
    def _calculate_allowances(employee,annual_salary,monthly_salary,company,pay_period,
                              allowance_taxable,fiscal_year_start,fiscal_year_end,
                              months_in_fiscal_year,annual=False):
        
        """Calculate employee allowances"""

        total_allowances = Decimal('0.00')
        line_items = []

        if allowance_taxable:
            tax_filter = Q(allowance_type__is_taxable=True) | Q(allowance_type__is_taxable=False)
        else:
            # Include only non-taxable allowances
            tax_filter = Q(allowance_type__is_taxable=False)

        if allowance_taxable:
            tax_filter_2 = Q(is_taxable=True) | Q(is_taxable=False)
        else:
            # Include only non-taxable allowances
            tax_filter_2 = Q(is_taxable=False)
            
        employee_allowances = EmployeeAllowance.objects.filter(
            employee=employee,
            allowance_type__company=company,
            is_active=True
        )
        try:
            # Inactive allowance types are switched off and are not paid.
            structure_allowances = EmployeeSalaryStructure.objects.get(employee=employee).salary_structure.allowances.filter(is_active=True)
            if annual:
                salary_structure_allowances = list(structure_allowances.filter(is_taxable=True))
            else:
                salary_structure_allowances = list(structure_allowances.filter(tax_filter_2))
        except:
            return {
            'total_allowances': Decimal('0.00'),
            'line_items': line_items
        }

        if annual:
            employee_allowances = employee_allowances.filter(effective_from__lte = fiscal_year_end,allowance_type__is_taxable=True).filter(Q(effective_to__isnull=True) | Q(effective_to__gte=fiscal_year_start))
            for allowance in employee_allowances:
                amount = PayrollCalculationUtils.calculate_annual_allowance_amount(allowance,monthly_salary,months_in_fiscal_year)
                if allowance.allowance_type in salary_structure_allowances:
                    salary_structure_allowances.remove(allowance.allowance_type)
                if amount > Decimal('0.00'):
                    total_allowances += amount
                    line_items.append({
                        'line_item_type': f'YEARLY-ALLOWANCE-{fiscal_year_start.year}-{fiscal_year_end.year}',
                        'description': allowance.allowance_type.allowance_name,
                        'amount': amount,
                        'allowance_type': allowance.allowance_type,
                        'calculation_type':allowance.allowance_type.calculation_type,
                        'explanation':f"Annual Allowance of Categpry - {allowance.allowance_type.allowance_name}, Calculated For Tax",
                        'created_at':timezone.now()
                    })

            for allowance in salary_structure_allowances:
                amount = PayrollCalculationUtils.calculate_annual_structure_allowance_amount(
                    allowance, monthly_salary, months_in_fiscal_year
                )
                if amount > Decimal('0.00'):
                    total_allowances += amount
                    line_items.append({
                        'line_item_type': f'YEARLY-ALLOWANCE-{fiscal_year_start.year}-{fiscal_year_end.year}',
                        'description': allowance.allowance_name,
                        'amount': amount,
                        'calculation_type':allowance.calculation_type,
                        'explanation':f"Annual Allowance of Categpry - {allowance.allowance_name}, Calculated For Tax",
                        'created_at':timezone.now()
                    })
        else:
            employee_allowances = employee_allowances.filter(effective_from__lte = pay_period.end_date).filter(Q(effective_to__isnull=True) | Q(effective_to__gte=pay_period.start_date)).filter(tax_filter)
            for allowance in employee_allowances:
                amount = PayrollCalculationUtils.calculate_allowance_amount(allowance,monthly_salary)
                if allowance.allowance_type in salary_structure_allowances:
                    salary_structure_allowances.remove(allowance.allowance_type)
                if amount > Decimal('0.00'):
                    total_allowances += amount
                    line_items.append({
                        'line_item_type': f'MONTHLY-ALLOWANCE-{pay_period.start_date.strftime("%B")}-{pay_period.end_date.year}',
                        'description': allowance.allowance_type.allowance_name,
                        'amount': amount,
                        'allowance_type': allowance.allowance_type,
                        'calculation_type':allowance.allowance_type.calculation_type,
                        'created_at':timezone.now()
                    })

            for allowance in salary_structure_allowances:
                amount = PayrollCalculationUtils.calculate_structure_type_amount(allowance, monthly_salary)
                if amount > Decimal('0.00'):
                    total_allowances += amount
                    line_items.append({
                        'line_item_type': f'MONTHLY-ALLOWANCE-{pay_period.start_date.strftime("%B")}-{pay_period.end_date.year}',
                        'description': allowance.allowance_name,
                        'amount': amount,
                        'calculation_type':allowance.calculation_type,
                        'created_at':timezone.now()
                    })

        return {
            'total_allowances': Decimal(total_allowances).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
            'line_items': line_items
        }

    @staticmethod
    def _calculate_deductions(employee,annual_salary,monthly_salary,company,pay_period,
                              fiscal_year_start,fiscal_year_end,
                              months_in_fiscal_year,annual=False,payroll_run=None):
        """The dynamic ("regular") deductions: the employee's own, their salary structure's,
        and mess fooding.

        Emission order is the order they are deducted, and therefore the order the record
        sheet and every report show them in — see
        :mod:`service_payroll.utils.utils_payroll.deductions.ordering`. Mess fooding is
        deliberately last: it replaces a configured deduction rather than adding to one.

        The monthly and annual branches were two near-identical 55-line copies. They differ
        only in the line-item type, the date window and how an amount is annualised, so
        those three are parameters now and the rule they share is written once.
        """
        total_deduction = Decimal('0.00')
        line_items = []

        employee_deductions = EmployeeDeduction.objects.filter(
            employee=employee,
            deduction_type__company=company,
            is_active=True,
        )
        # Deductions defined on the assigned salary structure. A missing or
        # unresolvable structure only means there are no structure-level
        # deductions - the employee's own deductions and mess fooding below
        # must still be applied, so this must not short-circuit the function.
        # Inactive deduction types are switched off and are not charged.
        salary_structure_assignment = get_salary_structure_for_period(employee, pay_period)
        salary_structure_deduction = []
        if salary_structure_assignment and salary_structure_assignment.salary_structure:
            salary_structure_deduction = list(
                salary_structure_assignment.salary_structure.deductions.filter(is_active=True)
            )

        if annual:
            line_item_type = f'YEARLY-DEDUCTION-{fiscal_year_start.year}-{fiscal_year_end.year}'
            window_start, window_end = fiscal_year_start, fiscal_year_end
            mess_fooding_amount = round_taka(mess_fooding.amount_for_fiscal_year(
                employee, fiscal_year_start, fiscal_year_end, payroll_run
            ))

            def employee_deduction_amount(deduction):
                return PayrollCalculationUtils.calculate_annual_deduction_amount(
                    deduction, monthly_salary, months_in_fiscal_year
                )

            def structure_deduction_amount(deduction):
                return PayrollCalculationUtils.calculate_annual_structure_deduction_amount(
                    deduction, monthly_salary, months_in_fiscal_year
                )
        else:
            line_item_type = f'MONTHLY-DEDUCTION-{pay_period.start_date.strftime("%B")}-{pay_period.end_date.year}'
            window_start, window_end = pay_period.start_date, pay_period.end_date
            mess_fooding_amount = round_taka(mess_fooding.amount_for_period(
                employee, pay_period, payroll_run
            ))

            def employee_deduction_amount(deduction):
                return PayrollCalculationUtils.calculate_deduction_amount(
                    deduction, monthly_salary
                )

            def structure_deduction_amount(deduction):
                return PayrollCalculationUtils.calculate_structure_type_amount(deduction, monthly_salary)

        has_mess_fooding = mess_fooding_amount > Decimal('0.00')

        employee_deductions = employee_deductions.filter(
            effective_from__lte=window_end
        ).filter(Q(effective_to__isnull=True) | Q(effective_to__gte=window_start))

        for deduction in employee_deductions:
            # A configured "Mess Fooding" deduction is a standing estimate. Once the real
            # charge is known it is replaced, not added to — charging both would bill the
            # employee twice for the same meals.
            if has_mess_fooding and mess_fooding.is_mess_fooding_deduction(
                deduction.deduction_type.deduction_name
            ):
                if deduction.deduction_type in salary_structure_deduction:
                    salary_structure_deduction.remove(deduction.deduction_type)
                continue
            amount = employee_deduction_amount(deduction)
            # An employee-level deduction overrides the structure's default for the same
            # type, so the structure copy is dropped whether or not it produced an amount.
            if deduction.deduction_type in salary_structure_deduction:
                salary_structure_deduction.remove(deduction.deduction_type)
            if amount > Decimal('0.00'):
                total_deduction += amount
                line_items.append({
                    'line_item_type': line_item_type,
                    'description': deduction.deduction_type.deduction_name,
                    'amount': amount,
                    'deduction_type': deduction.deduction_type,
                    'calculation_type': deduction.deduction_type.calculation_type,
                    'created_at': timezone.now()
                })

        for deduction in salary_structure_deduction:
            if has_mess_fooding and mess_fooding.is_mess_fooding_deduction(
                deduction.deduction_name
            ):
                continue
            amount = structure_deduction_amount(deduction)
            if amount > Decimal('0.00'):
                total_deduction += amount
                line_items.append({
                    'line_item_type': line_item_type,
                    'description': deduction.deduction_name,
                    'amount': amount,
                    'calculation_type': deduction.calculation_type,
                    'created_at': timezone.now()
                })

        if has_mess_fooding:
            total_deduction += mess_fooding_amount
            line_items.append({
                'line_item_type': line_item_type,
                'description': mess_fooding.DEDUCTION_NAME,
                'amount': mess_fooding_amount,
                'calculation_type': 'FIXED',
                'created_at': timezone.now()
            })

        return {
            'total_deductions': Decimal(total_deduction).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
            'line_items': line_items
        }

    @staticmethod
    def _calculate_tax(annual_salary,company,employee,monthly_salary,
                       payroll_run,taxable,fiscal_start_year,fiscal_end_year,
                       months_in_fiscal_year,annual,override_rebate):
        """Calculate tax deductions"""
        allowance_data = PayrollUtils._calculate_allowances(employee=employee,annual_salary=annual_salary,monthly_salary=monthly_salary,
                                                        company=company,pay_period=payroll_run.pay_period,
                                                        allowance_taxable=taxable,fiscal_year_start=fiscal_start_year,
                                                        fiscal_year_end=fiscal_end_year,months_in_fiscal_year=months_in_fiscal_year,annual=annual)
        

    
        overtime_data = PayrollUtils._calculate_overtime(employee, payroll_run.pay_period,fiscal_start_year,fiscal_end_year,
                                                             annual=annual,overtime_taxable=taxable)
        

        
        bonus_data = PayrollUtils._calculate_bonuses(employee, payroll_run.pay_period,fiscal_start_year,fiscal_end_year,
                                                         annual=annual,bonus_taxable=taxable)
        
        
        
        annual_gross_salary = (annual_salary + allowance_data['total_allowances'] + overtime_data['total_overtime'] + bonus_data['total_bonuses'])



        annual_net_salary = annual_gross_salary


        line_items = []
        line_items = line_items + allowance_data['line_items'] + overtime_data['line_items'] + bonus_data['line_items']
        exemption_amount = TaxCalculationService.calculate_exemption_amount(company=payroll_run.company,net_salary=annual_net_salary)

        line_items.append({
                'line_item_type': 'EXEMPTION AMOUNT',
                'description': f"Starting Exemption amount calculation. Initially considering Exemption amount as {exemption_amount}.Exemption amount: Min({Decimal(annual_net_salary/3).quantize(Decimal('1'), rounding=ROUND_HALF_UP)}, {exemption_amount}) i.e Min ((annual_net_salary/3) ,{exemption_amount})",
                'amount': Decimal(exemption_amount),
                'explanation':"For Tax Calculation",
                'created_at':timezone.now()
            })
        exemption_amount = min(Decimal(annual_net_salary/3).quantize(Decimal('1'), rounding=ROUND_HALF_UP),exemption_amount)

        line_items.append({
                'line_item_type': 'EXEMPTION AMOUNT',
                'description': 'Exemption amount calculated',
                'amount': exemption_amount,
                'explanation':"For Tax Calculation",
                'created_at':timezone.now()
            })
        
        annual_net_salary = annual_net_salary - exemption_amount

        line_items.append({
                'line_item_type': 'EXEMPTION AMOUNT',
                'description': 'Exemption amount deducted from annual net salary',
                'amount': exemption_amount,
                'explanation':"For Tax Calculation",
                'created_at':timezone.now()
            })
        
        line_items.append({
                'line_item_type': 'EXEMPTION AMOUNT',
                'description': 'Annual net salary after exemption amount deducted',
                'amount': annual_net_salary,
                'explanation':"For Tax Calculation",
                'created_at':timezone.now()
            })
        
        if annual_net_salary <= 0:
            line_items.append({
                'line_item_type': 'EXEMPTION AMOUNT MORE',
                'description': 'Net Annual Salary After Exemption Amount Deducted is 0 or less. Tax Amount = 0',
                'amount': exemption_amount,
                'created_at':timezone.now()
            })
            return {
                'total_tax':0,
                'monthly_tax':0,
                'line_items': line_items
            }
        
        progressive_tax_calculations = TaxCalculationService.calculate_progressive_tax(employee,annual_net_salary, payroll_run.company)
        total_tax = progressive_tax_calculations.get('total_tax', Decimal('0.00'))
        bracket_breakdowns = progressive_tax_calculations.get('bracket_breakdown',[])
        line_items.append({
                'line_item_type': 'PROGRESSIVE TAX',
                'description': f'Calculated Total Tax\nTotal breakdown : {bracket_breakdowns}',
                'amount': total_tax,
                'explanation':"For Tax Calculation",
                'created_at':timezone.now()
            })

        payroll_settings = PayrollSettings.objects.filter(company=payroll_run.company).first()
        #x% rebate amount
        if override_rebate:
            rebate_amount = Decimal('0.00')
            rebate_amount = Decimal((payroll_settings.rebate_percentage * annual_net_salary)/100).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
            line_items.append({
                'line_item_type': 'INVESTMENT REBATE',
                'description': 'Investment Rebate Applied',
                'amount': rebate_amount,
                'explanation': f'Tax Rebate of {payroll_settings.rebate_percentage}% applied on Annual Net Salary.',
                'formula': f'({payroll_settings.rebate_percentage}% × {annual_net_salary:,.2f}) ÷ 100 = {rebate_amount:,.2f}',
                'created_at':timezone.now()
            })
        else:
            investments = False
            employee_investments = EmployeeInvestments.objects.filter(employee=employee)
            for _ in employee_investments:
                if int(_.fiscal_year) <= int(fiscal_start_year) and _.declaration_status == 'Approved':
                    investments = True
                    break
        
            rebate_amount = Decimal('0.00')
            if investments:
                rebate_amount = Decimal((payroll_settings.rebate_percentage * annual_net_salary)/100).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
                line_items.append({
                    'line_item_type': 'INVESTMENT REBATE',
                    'description': 'Investment Rebate Applied',
                    'amount': rebate_amount,
                    'explanation': f'Tax Rebate of {payroll_settings.rebate_percentage}% applied on Annual Net Salary due to qualifying investment activities',
                    'formula': f'({payroll_settings.rebate_percentage}% × {annual_net_salary:,.2f}) ÷ 100 = {rebate_amount:,.2f}',
                    'created_at':timezone.now()
                })
            else:
                line_items.append({
                    'line_item_type': 'NO INVESTMENT REBATE',
                    'description': 'No Investment Rebate Available',
                    'amount': Decimal('0.00'),
                    'explanation': f'Employee {employee.employee_id} does not have any qualifying approved investments for this fiscal year',
                    'formula': 'No calculation applicable - Rebate amount: 0.00',
                    'created_at':timezone.now()
                })

        minimum_tax_payable = max(0,total_tax - rebate_amount)

        line_items.append({
            'line_item_type': 'MINIMUM TAX PAYABLE',
            'description': 'Minimum Tax Payable (Before Company Policy)',
            'amount': minimum_tax_payable,
            'explanation': 'Net tax liability after applying investment rebate, ensuring minimum value cannot be negative',
            'formula': f'max({total_tax:,.2f} - {rebate_amount:,.2f}, 0.00) = {minimum_tax_payable:,.2f}',
            'created_at':timezone.now()
        })
        
        company_tax_percentage = payroll_settings.company_tax_percentage

        full_tax_amount = minimum_tax_payable
        company_tax_amount = Decimal(company_tax_percentage * minimum_tax_payable / 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        line_items.append({
            'line_item_type': 'COMPANY TAX CONTRIBUTION',
            'description': 'Employee Tax Payable as per Company Policy (Annual)',
            'amount': company_tax_amount,
            'explanation': f"Employee is responsible for paying {company_tax_percentage}% of the total annual tax liability according to company policy.",
            'formula': f'({company_tax_percentage} × {minimum_tax_payable:,.2f}) ÷ 100 = {company_tax_amount:,.2f}',
            'created_at':timezone.now()
        })
        remaining_tax_amount = (full_tax_amount - company_tax_amount).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        line_items.append({
            'line_item_type': 'EMPLOYEE REMAINING TAX',
            'description': 'Company Tax Contribution (Annual)',
            'amount': remaining_tax_amount,
            'explanation': f"Company bears the remaining {100 - company_tax_percentage}% of the employee's annual tax liability as per company policy.",
            'formula': f'{full_tax_amount:,.2f} - {company_tax_amount:,.2f} = {remaining_tax_amount:,.2f}',
            'created_at':timezone.now()
        })

        monthly_remaining_tax = Decimal(remaining_tax_amount / 12).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        monthly_payable_tax = Decimal(company_tax_amount / 12).quantize(Decimal('1'), rounding=ROUND_HALF_UP)

        #rounding
        if payroll_settings.round_tax:
            monthly_remaining_tax = PayrollUtils.round_with_threshold(monthly_remaining_tax)
            monthly_payable_tax = PayrollUtils.round_with_threshold(monthly_payable_tax)
        
        line_items.append({
            'line_item_type': f'MONTHLY-TAX-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
            'description': 'Monthly Tax Deduction From Salary',
            'amount': monthly_payable_tax,
            'explanation': 'Net monthly tax to be paid',
            'formula': f'({company_tax_amount:,.2f} ÷ 12)  = {monthly_payable_tax:,.2f}',
            'created_at':timezone.now()
        })

        # line_items.append({
        #     'line_item_type': f'MONTHLY-REMAINING-TAX-ADDITION-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
        #     'description': 'Monthly Remaining Tax Addition to Net Salary',
        #     'amount': monthly_remaining_tax,
        #     'explanation': 'Net monthly remaining tax to be added to employee\'s salary',
        #     'formula': f'({remaining_tax_amount:,.2f} ÷ 12)  = {monthly_remaining_tax:,.2f}',
        #     'created_at':timezone.now()
        # })

        return {
            'total_tax': total_tax,
            'monthly_tax':monthly_payable_tax,
            'monthly_remaining_tax': monthly_remaining_tax,
            'line_items':line_items
        }

    @staticmethod
    def _calculate_overtime(employee, pay_period,fiscal_year_start,fiscal_year_end,annual,overtime_taxable):
        """Calculate overtime payments"""

        if overtime_taxable:
            tax_filter = Q(overtime_type__is_taxable=True) | Q(overtime_type__is_taxable=False)
        else:
            # Include only non-taxable allowances
            tax_filter = Q(overtime_type__is_taxable=False)

        total_overtime = Decimal('0.00')
        overtime_hours = Decimal('0.00')
        line_items = []

        if annual:
            overtime_records = OvertimeRecord.objects.filter(
                employee=employee,
                overtime_date__range=[fiscal_year_start, fiscal_year_end],
                status__in=['APPROVED','PAID'],
                overtime_type__is_taxable = True
            ).select_related('overtime_type')
            
            for overtime in overtime_records:
                if overtime.total_amount > Decimal('0.00'):
                    # The claim keeps its exact amount; payroll pays it to the whole taka.
                    overtime_amount = round_taka(overtime.total_amount)
                    total_overtime += overtime_amount
                    overtime_hours += overtime.hours_worked
                    line_items.append({
                        'line_item_type': f'YEARLY-OVERTIME-{fiscal_year_start.year}-{fiscal_year_end.year}',
                        'description': f"{overtime.overtime_type.overtime_name}",
                        'amount': overtime_amount,
                        'overtime_record': overtime,
                        'overtime_paid':True,
                        'explanation':f"Annual Overtime of Category - {overtime.overtime_type.overtime_name}, Calculated For Tax",
                        'created_at':timezone.now()
                    })
        else:
            overtime_records = OvertimeRecord.objects.filter(
                employee=employee,
                overtime_date__range=[pay_period.start_date, pay_period.end_date],
                status__in=['APPROVED','PAID']
            ).filter(tax_filter).select_related('overtime_type')

            for overtime in overtime_records:
                if overtime.total_amount > Decimal('0.00'):
                    # The claim keeps its exact amount; payroll pays it to the whole taka.
                    overtime_amount = round_taka(overtime.total_amount)
                    total_overtime += overtime_amount
                    overtime_hours += overtime.hours_worked
                    line_items.append({
                        'line_item_type': f'MONTHLY-OVERTIME-{pay_period.start_date.strftime("%B")}-{pay_period.end_date.year}',
                        'description': f"{overtime.overtime_type.overtime_name}",
                        'amount': overtime_amount,
                        'overtime_record': overtime,
                        'overtime_paid':True,
                        'created_at':timezone.now()
                    })

        return {
            'total_overtime': Decimal(total_overtime).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
            'overtime_hours': overtime_hours,
            'line_items': line_items
        }

    @staticmethod
    def _calculate_bonuses(employee, pay_period,fiscal_start_year,fiscal_end_year,
                           annual,bonus_taxable):
        """Calculate bonus payments"""

        if bonus_taxable:
            tax_filter = Q(bonus_type__is_taxable=True) | Q(bonus_type__is_taxable=False)
        else:
            # Include only non-taxable allowances
            # tax_filter = Q(bonus_type__is_taxable=False) 
            tax_filter = Q(bonus_type__is_taxable=True) | Q(bonus_type__is_taxable=False)

        total_bonuses = Decimal('0.00')
        line_items = []
        
        if annual:
            regular_bonus_records = BonusRecord.objects.filter(
                employee=employee,
                bonus_date__range=[fiscal_start_year,fiscal_end_year],
                status__in=['APPROVED','PAID'],
                bonus_type__is_taxable = True
            ).exclude(bonus_type__bonus_name__icontains='eid').select_related('bonus_type')
                
            for bonus in regular_bonus_records:
                if bonus.get_bonus_amount() > Decimal('0.00'):
                    total_bonuses += bonus.get_bonus_amount()
                    line_items.append({
                        'line_item_type': f'YEARLY-BONUS-{fiscal_start_year.year}-{fiscal_end_year.year}',
                        'description': f"{bonus.bonus_type.bonus_name}",
                        'amount': bonus.get_bonus_amount(),
                        'bonus_record': bonus,
                        'explanation':f"Annual Bonus of Category - {bonus.bonus_type.bonus_name}, Calculated For Tax",
                        'created_at':timezone.now()
                    })

            employee_salary = EmployeeSalaryStructure.objects.filter(employee=employee).first().salary_amount
            # Each Eid bonus is half a month's salary, to the whole taka (.5 rounds up). It was
            # `salary // 2`, which always rounded down.
            eid_bonus = round_taka(Decimal(str(employee_salary)) / 2)
            #two annual bonuses getting added to the tax calculation bonus
            line_items.append({
                        'line_item_type': f'YEARLY-BONUS-{fiscal_start_year.year}-{fiscal_end_year.year}',
                        'description': "Eid-Ul-Fitr",
                        'amount': eid_bonus,
                        'bonus_record': None,
                        'explanation':f"Annual Bonus of Category - Eid-Ul-Fitr, Calculated For Tax",
                        'created_at':timezone.now()
                    })
            line_items.append({
                        'line_item_type': f'YEARLY-BONUS-{fiscal_start_year.year}-{fiscal_end_year.year}',
                        'description': "Eid-Ul-Adha",
                        'amount': eid_bonus,
                        'bonus_record': None,
                        'explanation':f"Annual Bonus of Category - Eid-Ul-Adha, Calculated For Tax",
                        'created_at':timezone.now()
                    })
            
            # The two line items, so the total always equals what they add up to.
            total_bonuses += eid_bonus * 2
        else:
            bonus_records = BonusRecord.objects.filter(
                employee=employee,
                status__in=['APPROVED','PAID'],
                bonus_date__range=[pay_period.start_date,pay_period.end_date]
            ).filter(tax_filter).select_related('bonus_type')

            for bonus in bonus_records:
                if bonus.get_bonus_amount() > Decimal('0.00'):
                    total_bonuses += bonus.get_bonus_amount()
                    line_items.append({
                        'line_item_type': f'MONTHLY-BONUS-{pay_period.start_date.strftime("%B")}-{pay_period.end_date.year}',
                        'description': f"{bonus.bonus_type.bonus_name}",
                        'amount': bonus.get_bonus_amount(),
                        'bonus_record': bonus,
                        'created_at':timezone.now()
                    })
        

        return {
            'total_bonuses': Decimal(total_bonuses).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
            'line_items': line_items
        }

    @staticmethod
    def _calculate_loan_deductions(employee, pay_period, fiscal_year_start=None, 
                               fiscal_year_end=None, months_in_fiscal_year=None, 
                               annual=False):
        """Calculate loan repayment deductions"""
        
        # Set up date range based on calculation type
        if annual and fiscal_year_start and fiscal_year_end:
            start_date = fiscal_year_start
            end_date = fiscal_year_end
        else:
            start_date = pay_period.start_date
            end_date = pay_period.end_date
        
        # Get disbursed loans for the employee, oldest loan recovered first.
        # RECOVERABLE_STATUSES excludes APPROVED: a loan that was authorised but never paid
        # out must not be recovered. See the constant for the full reasoning.
        active_loans = EmployeeLoan.objects.filter(
            employee=employee,
            status__in=EmployeeLoan.RECOVERABLE_STATUSES,
            remaining_balance__gt=0,
            repayment_start_date__lte=end_date
        ).select_related('loan_type').order_by('loan_date')

        # Every recoverable loan contributes its installment each run, oldest loan first.
        # The net-salary waterfall then satisfies the oldest loan before the next and
        # carries any shortfall forward. This is independent of loan_type.allow_multiple,
        # which only governs whether a second loan of a type can be created.
        loans_to_process = list(active_loans)

        # Same rule as advances: an installment already carried into arrears is money this
        # run's `consume` will collect, so re-deriving it from `remaining_balance` — which
        # the shortfall never left — bills it twice. See `_calculate_advance_deductions`.
        carried = outstanding_recovery.live_arrears_by_source(
            OutstandingDeductions, employee, employee.employee_company, pay_period,
        )

        loan_deductions = Decimal('0.00')
        line_items = []

        # Installments HR skipped or reduced for this period when approving a salary advance
        # repaid from it. Monthly only: the annual working is a tax projection, not a recovery.
        adjustments = {}
        if not annual:
            from service_payroll.utils.utils_salary_advance.loan_adjustments import (
                effective_adjustments,
            )
            adjustments = effective_adjustments(employee, pay_period)

        for loan in loans_to_process:
            if annual:
                # Calculate annual loan deductions
                deduction_amount = PayrollUtils._calculate_annual_loan_deduction(
                    loan, fiscal_year_start, fiscal_year_end, months_in_fiscal_year
                )

                if deduction_amount > Decimal('0.00'):
                    loan_deductions += deduction_amount
                    line_items.append({
                        'line_item_type': f'YEARLY-LOAN-{fiscal_year_start.year}-{fiscal_year_end.year}',
                        'description': f"{loan.loan_type.loan_name}",
                        'amount': deduction_amount,
                        'loan': loan,
                        'created_at':timezone.now()
                    })
            else:
                # Calculate monthly loan deduction
                deduction_amount = PayrollUtils._calculate_monthly_loan_deduction(
                    loan, pay_period
                )
                deduction_amount = max(
                    Decimal('0.00'),
                    deduction_amount - carried.get(
                        (waterfall.SOURCE_LOAN, loan.pk), Decimal('0.00'),
                    ),
                )
                description = f"{loan.loan_type.loan_name}"
                if loan.pk in adjustments:
                    adjusted, advance_pk = adjustments[loan.pk]
                    deduction_amount = min(adjusted, loan.remaining_balance).quantize(
                        Decimal('1'), rounding=ROUND_HALF_UP)
                    if advance_pk:
                        description = f"{description} (adjusted for salary advance #{advance_pk})"

                if deduction_amount > Decimal('0.00'):
                    loan_deductions += deduction_amount
                    line_items.append({
                        'line_item_type': f'MONTHLY-LOAN-{pay_period.start_date.strftime("%B")}-{pay_period.end_date.year}',
                        'description': description,
                        'amount': deduction_amount,
                        'loan': loan,
                        'created_at':timezone.now()
                    })

        return {
            'loan_deductions': Decimal(loan_deductions).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
            'line_items': line_items
        }
    
    @staticmethod
    def _create_loan_repayment_record(loan, pay_period, deduction_amount):
        """Create a loan repayment record and update loan totals"""
        from service_payroll.models import LoanRepayment
        
        try:
            # Create loan repayment record
            loan_repayment = LoanRepayment.objects.create(
                loan=loan,
                pay_period=pay_period,
                repayment_date=pay_period.payment_date,
                amount_paid=deduction_amount,
                principal_amount=deduction_amount,
                interest_amount=Decimal('0.00'),   
                remarks=f"Payroll deduction for {pay_period.period_name}"
            )
            
            # Update loan totals
            loan.total_paid += deduction_amount
            loan.remaining_balance -= deduction_amount
            
            # Check if loan is fully paid
            if loan.remaining_balance <= 0:
                loan.status = 'COMPLETED'
                loan.remaining_balance = Decimal('0.00')
            
            loan.save()
            
            return loan_repayment
            
        except Exception as e:
            print(f"Error creating loan repayment record: {str(e)}")
            return None

    @staticmethod
    def _scheduled_loan_installment(loan, payroll_frequency):
        """
        This period's installment from the loan's amortization schedule, or None.

        None means "there is no schedule to use" — interest is off, the loan predates it, or
        every installment is already settled — and the caller falls back to the original
        calculation. Keeping the fallback here rather than at the call site means the two
        paths cannot drift apart on the frequency rule below.

        The same halving and quartering the original path applies is applied to the
        scheduled installment, so a bi-weekly payroll still takes half an installment per
        period whichever path produced it.
        """
        from service_payroll.utils._utils_loan.utils_loan_schedule import scheduled_deduction

        fraction = Decimal('1')
        if payroll_frequency == 'BI_WEEKLY':
            fraction = Decimal('0.5')
        elif payroll_frequency == 'WEEKLY':
            fraction = Decimal('0.25')

        result = scheduled_deduction(loan, fraction=fraction)
        if result is None:
            return None
        return Decimal(result['total']).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

    @staticmethod
    def _calculate_monthly_loan_deduction(loan, pay_period):
        """
        Calculate loan deduction for a single month/pay period.

        Two paths. When the company has loan interest enabled and the loan carries a
        schedule, the installment comes from that schedule, so principal and interest are
        decided by the amortization rather than re-derived every month. Otherwise the
        original calculation runs untouched — which is what the feature flag buys: with it
        off, this function returns exactly what it returned before interest existed.
        """

        # Check if repayment should happen during this pay period
        # if loan.repayment_start_date > pay_period.end_date:
        #     return Decimal('0.00')

        # Check if loan is already fully paid
        if loan.remaining_balance <= 0:
            return Decimal('0.00')

        # Determine repayment frequency based on loan type and company payroll settings
        payroll_frequency = loan.employee.employee_company.payroll_settings.payroll_frequency

        scheduled = PayrollUtils._scheduled_loan_installment(loan, payroll_frequency)
        if scheduled is not None:
            return scheduled

        # Calculate installment based on repayment type and frequency
        if loan.loan_type.repayment_type == 'MONTHLY':
            # Monthly repayment - check if this pay period aligns with monthly schedule
            if payroll_frequency == 'MONTHLY':
                installment = min(loan.installment_amount, loan.remaining_balance)
            elif payroll_frequency == 'BI_WEEKLY':
                # For bi-weekly payroll, divide monthly installment by 2
                installment = min(loan.installment_amount / 2, loan.remaining_balance)
            elif payroll_frequency == 'WEEKLY':
                # For weekly payroll, divide monthly installment by 4
                installment = min(loan.installment_amount / 4, loan.remaining_balance)
            else:
                installment = min(loan.installment_amount, loan.remaining_balance)
                
        elif loan.loan_type.repayment_type == 'QUARTERLY':
            # Quarterly repayment - check if this is a quarter-end month
            if pay_period.end_date.month % 3 == 0:  # March, June, September, December
                installment = min(loan.installment_amount, loan.remaining_balance)
            else:
                installment = Decimal('0.00')
                
        elif loan.loan_type.repayment_type == 'DEDUCTION':
            # Regular salary deduction
            installment = min(loan.installment_amount, loan.remaining_balance)
            
        elif loan.loan_type.repayment_type == 'LUMP_SUM':
            # Lump sum payment - typically not processed through regular payroll
            installment = Decimal('0.00')
        else:
            # Default to regular installment
            installment = min(loan.installment_amount, loan.remaining_balance)
        
        return installment.quantize(Decimal('1'), rounding=ROUND_HALF_UP)

    @staticmethod
    def _calculate_annual_loan_deduction(loan, fiscal_year_start, fiscal_year_end, months_in_fiscal_year):
        """Calculate total loan deductions for the entire fiscal year"""
        
        # Check if loan is active during the fiscal year
        if loan.repayment_start_date > fiscal_year_end:
            return Decimal('0.00')
        
        # Calculate effective start date for deductions within fiscal year
        effective_start = max(loan.repayment_start_date, fiscal_year_start)
        
        # Calculate number of payment periods within the fiscal year
        if loan.loan_type.repayment_type == 'MONTHLY':
            # Calculate months from effective start to fiscal year end
            months_diff = relativedelta(fiscal_year_end, effective_start)
            payment_periods = months_diff.months + (months_diff.years * 12) + 1
            
        elif loan.loan_type.repayment_type == 'QUARTERLY':
            # Calculate quarters within fiscal year
            total_months = months_in_fiscal_year
            payment_periods = (total_months // 3) + (1 if total_months % 3 > 0 else 0)
            
        elif loan.loan_type.repayment_type == 'DEDUCTION':
            # Regular salary deduction - same as monthly
            payment_periods = months_in_fiscal_year
            
        else:
            # Default to monthly
            payment_periods = months_in_fiscal_year
        
        # Calculate total deduction amount
        total_installments = loan.installment_amount * payment_periods
        annual_deduction = min(total_installments, loan.remaining_balance)
        
        return annual_deduction.quantize(Decimal('1'), rounding=ROUND_HALF_UP)

    @staticmethod
    def _split_advance_amount(employee, pay_period, total_amount, line_item_type):
        """Allocate a single 'Advance Recovery' figure across the employee's recoverable
        advances, oldest first, producing one line item per advance.

        Used by update_payroll_record: the user edits one combined amount, but each
        SalaryAdvance must get its own line item (carrying the advance FK) so approval can
        decrement the right record and write a per-advance AdvanceRecovery row.
        """
        remaining = Decimal(str(total_amount))
        advances = SalaryAdvance.objects.filter(
            employee=employee,
            status__in=SalaryAdvance.RECOVERABLE_STATUSES,
            remaining_balance__gt=0,
            recovery_start_period__start_date__lte=pay_period.end_date,
        ).order_by('advance_date')

        # An advance's balance still contains whatever an earlier run short-paid and carried
        # into arrears, so allocating against the raw balance would let a manual edit
        # re-introduce exactly the double-bill `_calculate_advance_deductions` avoids.
        carried = outstanding_recovery.live_arrears_by_source(
            OutstandingDeductions, employee, employee.employee_company, pay_period,
        )

        items = []
        for advance in advances:
            if remaining <= Decimal('0.00'):
                break
            billable = max(
                Decimal('0.00'),
                advance.remaining_balance - carried.get(
                    (waterfall.SOURCE_ADVANCE, advance.pk), Decimal('0.00'),
                ),
            )
            if billable <= Decimal('0.00'):
                continue
            alloc = min(remaining, billable).quantize(
                Decimal('1'), rounding=ROUND_HALF_UP
            )
            if alloc > Decimal('0.00'):
                items.append({
                    'line_item_type': line_item_type,
                    'description': 'Advance Recovery',
                    'amount': alloc,
                    'advance': advance,
                    'created_at': timezone.now(),
                })
                remaining -= alloc
        return items

    @staticmethod
    def _calculate_advance_deductions(employee, pay_period, fiscal_year_start=None,
                                    fiscal_year_end=None, months_in_fiscal_year=None,
                                    annual=False):
        """Calculate salary advance recovery deductions"""
        
        # Set up date range based on calculation type
        if annual and fiscal_year_start and fiscal_year_end:
            start_date = fiscal_year_start
            end_date = fiscal_year_end
        else:
            start_date = pay_period.start_date
            end_date = pay_period.end_date
        
        # Get disbursed salary advances for the employee. As with loans, an advance that was
        # approved but never handed over must not be recovered — see RECOVERABLE_STATUSES.
        # Oldest advance recovered first, mirroring loans. Every recoverable advance
        # contributes its installment each run; the net-salary waterfall satisfies the
        # oldest before the next and carries any shortfall forward.
        active_advances = SalaryAdvance.objects.filter(
            employee=employee,
            status__in=SalaryAdvance.RECOVERABLE_STATUSES,
            remaining_balance__gt=0,
            recovery_start_period__start_date__lte=end_date
        ).select_related('recovery_start_period').order_by('advance_date')

        # What is already owed as arrears must not be billed a second time.
        #
        # `remaining_balance` only moves at approval, and only for an installment that was
        # actually collected — so an installment the waterfall short-paid and carried
        # forward is still sitting in it. Re-deriving the installment from that balance
        # bills money the arrears row is about to collect: the same taka in this month's
        # "Advance Recovery" column and in the "Paid Outstanding Advance Recovery" column
        # at once, taken twice whenever the salary could cover both. It also made an
        # earlier month's shortfall look like a fresh advance, which is what somebody
        # reading the sheet actually noticed.
        carried = outstanding_recovery.live_arrears_by_source(
            OutstandingDeductions, employee, employee.employee_company, pay_period,
        )

        advance_deductions = Decimal('0.00')
        line_items = []

        for advance in active_advances:
            if annual:
                # Calculate annual advance deductions
                deduction_amount = PayrollUtils._calculate_annual_advance_deduction(
                    advance, fiscal_year_start, fiscal_year_end, months_in_fiscal_year
                )

                if deduction_amount > Decimal('0.00'):
                    advance_deductions += deduction_amount
                    line_items.append({
                        'line_item_type': f'YEARLY-ADVANCE-{fiscal_year_start.year}-{fiscal_year_end.year}',
                        'description': f"Advance Recovery",
                        'amount': deduction_amount,
                        'advance': advance,
                        'created_at':timezone.now()
                    })
            else:
                # Calculate monthly advance deduction
                deduction_amount = PayrollUtils._calculate_monthly_advance_deduction(
                    advance, pay_period
                )
                deduction_amount = max(
                    Decimal('0.00'),
                    deduction_amount - carried.get(
                        (waterfall.SOURCE_ADVANCE, advance.pk), Decimal('0.00'),
                    ),
                )

                if deduction_amount > Decimal('0.00'):
                    advance_deductions += deduction_amount
                    line_items.append({
                        'line_item_type': f'MONTHLY-ADVANCE-{pay_period.start_date.strftime("%B")}-{pay_period.end_date.year}',
                        'description': f"Advance Recovery",
                        'amount': deduction_amount,
                        'advance': advance,
                        'created_at':timezone.now()
                    })
                    
                    # Update advance recovery for monthly calculation
                    #PayrollUtils._update_advance_recovery(advance, pay_period, deduction_amount)

        return {
            'advance_deductions': Decimal(advance_deductions).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
            'line_items': line_items
        }
    
    @staticmethod
    def _update_advance_recovery(advance, pay_period, deduction_amount):
        try:
            # Update advance totals
            advance.total_recovered += deduction_amount
            advance.remaining_balance -= deduction_amount

            advance_recovery = AdvanceRecovery.objects.create(
                advance=advance,
                pay_period=pay_period,
                payroll_record = None,
                recovery_date = timezone.localdate(),
                amount_recovered = deduction_amount
            )
            advance_recovery.save()
            # Check if advance is fully recovered
            if advance.remaining_balance <= 0:
                advance.status = 'RECOVERED'
                advance.remaining_balance = Decimal('0.00')
            
            advance.save()
            
            return True
            
        except Exception as e:
            print(f"Error updating advance recovery: {str(e)}")
            return False

    @staticmethod
    def _calculate_monthly_advance_deduction(advance, pay_period):
        """Calculate advance recovery deduction for a single month/pay period"""
        
        # Check if recovery should start during this pay period
        if advance.recovery_start_period.start_date > pay_period.end_date:
            return Decimal('0.00')
        
        # Check if advance is already fully recovered
        if advance.remaining_balance <= 0:
            return Decimal('0.00')
        
        # Check if advance status allows recovery.
        # A second gate, after the queryset filter in _calculate_advance_deductions. It has
        # to read the same constant: while it said ['PAID', 'APPROVED'] and the queryset said
        # DISBURSED, the two disagreed and every advance silently recovered nothing.
        if advance.status not in SalaryAdvance.RECOVERABLE_STATUSES:
            return Decimal('0.00')
        
        # A single-period advance is repaid in full from the first period it may recover
        # from, whatever the payroll frequency. For monthly payroll this is what the branch
        # below already returns (installment_amount == advance_amount); the frequency
        # rules below would split it across, or defer it past, other periods. Advances
        # from before the cutover keep the rules they were approved under.
        from service_payroll.utils.utils_salary_advance.utils_advance_headroom import (
            is_capped_advance,
        )
        if is_capped_advance(advance):
            return advance.remaining_balance.quantize(Decimal('1'), rounding=ROUND_HALF_UP)

        # Get company payroll frequency
        payroll_frequency = advance.employee.employee_company.payroll_settings.payroll_frequency
        
        # Calculate installment based on payroll frequency
        # Since advance recovery is typically aligned with salary payments
        if payroll_frequency == 'MONTHLY':
            installment = min(advance.installment_amount, advance.remaining_balance)
        elif payroll_frequency == 'BI_WEEKLY':
            # For bi-weekly payroll, check if this period is designated for advance recovery
            # Typically recover on first or second pay period of month
            period_number = PayrollUtils._get_pay_period_number_in_month(pay_period)
            if period_number <= 2:  # Recover in first two pay periods of month
                installment = min(advance.installment_amount / 2, advance.remaining_balance)
            else:
                installment = Decimal('0.00')
        elif payroll_frequency == 'WEEKLY':
            # For weekly payroll, recover in first week of month
            period_number = PayrollUtils._get_pay_period_number_in_month(pay_period)
            if period_number == 1:  # Recover in first week of month
                installment = min(advance.installment_amount, advance.remaining_balance)
            else:
                installment = Decimal('0.00')
        elif payroll_frequency == 'SEMI_MONTHLY':
            # Semi-monthly: recover in first pay period of month
            period_number = PayrollUtils._get_pay_period_number_in_month(pay_period)
            if period_number == 1:
                installment = min(advance.installment_amount, advance.remaining_balance)
            else:
                installment = Decimal('0.00')
        else:
            # Default to regular installment for other frequencies
            installment = min(advance.installment_amount, advance.remaining_balance)
        
        return installment.quantize(Decimal('1'), rounding=ROUND_HALF_UP)
    
    @staticmethod
    def _get_pay_period_number_in_month(pay_period):
        """Get the sequence number of pay period within the month"""
        try:
            # Get the start of the month for the pay period
            month_start = pay_period.start_date.replace(day=1)
            
            # Count how many pay periods have started before this one in the same month
            from service_payroll.models import PayPeriod
            
            earlier_periods = PayPeriod.objects.filter(
                company=pay_period.company,
                start_date__gte=month_start,
                start_date__lt=pay_period.start_date,
                start_date__month=pay_period.start_date.month,
                start_date__year=pay_period.start_date.year
            ).count()
            
            # Return 1-based index
            return earlier_periods + 1
            
        except Exception as e:
            print(f"Error getting pay period number: {str(e)}")
            return 1

    @staticmethod
    def _calculate_annual_advance_deduction(advance, fiscal_year_start, fiscal_year_end, months_in_fiscal_year):
        """Calculate total advance recovery deductions for the entire fiscal year"""
        
        # Check if advance recovery starts within the fiscal year
        if advance.recovery_start_period.start_date > fiscal_year_end:
            return Decimal('0.00')
        
        # Calculate effective start date for recovery within fiscal year
        effective_start = max(advance.recovery_start_period.start_date, fiscal_year_start)
        
        # Calculate number of recovery periods within the fiscal year
        months_diff = relativedelta(fiscal_year_end, effective_start)
        recovery_months = months_diff.months + (months_diff.years * 12) + 1
        
        # Ensure we don't exceed the planned recovery installments
        remaining_installments = advance.recovery_installments - (advance.total_recovered / advance.installment_amount)
        recovery_periods = min(recovery_months, int(remaining_installments))
        
        if recovery_periods <= 0:
            return Decimal('0.00')
        
        # Calculate total recovery amount for the fiscal year
        total_recovery = advance.installment_amount * recovery_periods
        annual_deduction = min(total_recovery, advance.remaining_balance)
        
        return annual_deduction.quantize(Decimal('1'), rounding=ROUND_HALF_UP)


    @staticmethod
    def _build_payroll_email_payload(request, employee, payroll_record):
        """
        Build the email payload dict for a single employee payroll record.
        Returns a dict ready for AutomatedEmailService.send_bulk_emails, or None if the
        employee has no reachable email address.
        """
        try:
            employee_email = employee.employeecontactinformation.employee_personal_email
            if not employee_email:
                employee_email = employee.employeecontactinformation.employee_office_email
        except Exception:
            return None

        if not employee_email:
            return None

        company = employee.employee_company
        try:
            bank_info = employee.employeebankinformation
            bank_name = bank_info.bank_name or "Not Available"
            account_number = bank_info.account_number or "Not Available"
        except Exception:
            bank_name = "Not Available"
            account_number = "Not Available"

        def extract_json_items(json_field):
            if not json_field:
                return []
            return [{'description': k, 'amount': v} for k, v in json_field.items()]

        context = {
            'company_name': company.name,
            'company_logo': request.build_absolute_uri(company.logo.url) if company.logo else '',
            'logo': request.build_absolute_uri(
                settings.STATIC_URL + 'images/nexora.png'
            ) if os.path.exists(
                os.path.join(
                    settings.STATIC_ROOT or settings.STATICFILES_DIRS[0],
                    'images',
                    'nexora.png'
                )
            ) else '',
            'footer_text': (
                f"© This report was auto generated by NEXORA at "
                f"{localtime(now()).strftime('%Y-%m-%d %H:%M:%S')}"
            ),
            'footer_text2': 'Developed by TCL Informatix.',
            'month_year': payroll_record.payroll_run.pay_period.period_name,
            'employee_id': employee.employee_id,
            'employee_name': employee.employee_full_name(),
            'designation': record_designation_title(payroll_record),
            'department': record_department_name(payroll_record),
            'bank_name': bank_name,
            'account_number': account_number,
            'attendance': {
                'present_days': payroll_record.days_present or 0,
                'late_days': payroll_record.days_late or 0,
                'half_days': payroll_record.days_half_day or 0,
                'absent_days': payroll_record.days_absent or 0,
                'leave_days': payroll_record.days_on_leave or 0,
            },
            'base_salary': payroll_record.base_salary,
            'allowances': extract_json_items(payroll_record.allowances),
            'overtime': extract_json_items(payroll_record.overtime),
            'bonuses': extract_json_items(payroll_record.bonuses),
            'gross_salary': payroll_record.gross_salary,
            'deductions': extract_json_items(payroll_record.regular_deductions),
            'loan_deductions': extract_json_items(payroll_record.loan_deductions),
            'advance_deductions': extract_json_items(payroll_record.advance_deductions),
            'tax_deductions': sum(payroll_record.tax_deductions.values()) if payroll_record.tax_deductions else 0,
            'attendance_deductions': extract_json_items(payroll_record.attendance_deductions),
            'total_deductions': payroll_record.total_deductions,
            'net_salary': payroll_record.net_salary,
            'total_working_days': payroll_record.total_working_days,
            'days_worked': payroll_record.days_worked,
            'days_absent': payroll_record.days_absent,
            'days_on_leave': payroll_record.days_on_leave,
            'leave_breakdown':payroll_record.leave_breakdown
        }

        return {
            'to_emails': [employee_email],
            'subject': f"Payroll Slip for {context['month_year']}",
            'template_name': 'payroll_statement',
            'context_data': json.loads(json.dumps(context, cls=DjangoJSONEncoder)),
            'purpose': 'auth',
        }

    @staticmethod
    def send_payroll_email(request, employee, payroll_record, employee_calc_data, email_countdown=0):
        """Send a payroll slip to a single employee (used outside bulk mark-as-paid flows)."""
        try:
            payload = PayrollUtils._build_payroll_email_payload(request, employee, payroll_record)
            if not payload:
                return False, "No email address found"
            send_payroll_email.apply_async(
                kwargs={
                    'to_emails': payload['to_emails'],
                    'subject': payload['subject'],
                    'template_name': payload['template_name'],
                    'context_data': payload['context_data'],
                    'purpose': payload['purpose'],
                },
                countdown=email_countdown,
            )
        except Exception as e:
            print(f"Error sending payroll email: {str(e)}")
            return False, str(e)

    @staticmethod 
    def round_with_threshold(amount):

        if amount == 0:
            return Decimal('0')
        
        amount_decimal = Decimal(str(amount))
        
        if amount_decimal < 100:
            rounded = (amount_decimal / 50).quantize(Decimal('1'), rounding=ROUND_HALF_UP) * 50
            return rounded
        
        elif amount_decimal < 1000:
            rounded = (amount_decimal / 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP) * 100
            return rounded
        
        else:
            rounded = (amount_decimal / 500).quantize(Decimal('1'), rounding=ROUND_HALF_UP) * 500
            return rounded

class PayrollRunExportUtils:

    def __init__(self,request):
        self.request = request

    def _export_tax_report(self, data, export_format, company_name,name_of_locations,system_generated=False,include_zero_tax=False):
        try:
            timestamp = timezone.now().strftime('%Y%m%d_%H%M%S')
            locations_str = "_".join(loc.replace(" ", "_") for loc in name_of_locations)
            if system_generated:
                filename_base = f"{company_name.replace(' ', '_')}_Tax_Report_System_Generated_{locations_str}_{timestamp}"
            else:
                filename_base = f"{company_name.replace(' ', '_')}_Tax_Report_{locations_str}_{timestamp}"

            
            if export_format == 'excel':
                return self._export_tax_report_excel(data, filename_base[:50], include_zero_tax)
            elif export_format == 'pdf':
                return self._export_tax_report_pdf(data, filename_base[:50], include_zero_tax)
                
        except Exception as e:
            return Response(
                {"error": f"Export failed: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    def _export_tax_report_pdf(self, data, filename_base, include_zero_tax=False):
        """Export tax report as PDF focused on tax details only"""
        
        from system_manager.utils.numbered_canvas import NumberedCanvas
        buffer = io.BytesIO()
        doc = SimpleDocTemplate(
            buffer, 
            pagesize=landscape(A4), 
            rightMargin=20, 
            leftMargin=20, 
            topMargin=30, 
            bottomMargin=50
        )
        
        elements = []
        styles = getSampleStyleSheet()
        
        # Custom styles
        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Heading1'],
            fontSize=20,
            spaceAfter=20,
            alignment=TA_CENTER,
            textColor=colors.black,
            fontName='Helvetica-Bold'
        )
        
        section_header_style = ParagraphStyle(
            'SectionHeader',
            parent=styles['Heading2'],
            fontSize=16,
            spaceAfter=15,
            alignment=TA_CENTER,
            textColor=colors.black,
            fontName='Helvetica-Bold'
        )

        subtitle_style = ParagraphStyle(
            'CustomSubtitle',
            parent=styles['Normal'],
            fontSize=12,
            leading=14,
            alignment=TA_CENTER,
            textColor=colors.grey,
            fontName='Helvetica'
        )
        
        # Title
        company_name = data['metadata']['company']['name']
        company = Company.objects.get(name=company_name)
        if company.logo and os.path.exists(company.logo.path):
            logo = Image(company.logo.path, width=150, height=150)
            logo.hAlign = 'LEFT'
        else:
            logo = Spacer(1, 60)
        
        title = Paragraph(f"{company_name.upper()}", title_style)
        sub_heading = Paragraph("Tax Deduction Report by Location", subtitle_style)
        info = Paragraph(str(data['payroll_name']), subtitle_style)

        nexora_logo = NumberedCanvas.get_nexora_logo(width=80,height=80)

        header_table = Table(
            [[logo, title, nexora_logo]],
            colWidths=[90, doc.width - 180, 90] 
        )

        header_table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('ALIGN', (0, 0), (0, 0), 'LEFT'),      # Left align first column (company logo)
            ('ALIGN', (1, 0), (1, 0), 'CENTER'),    # Center align middle column (company name)
            ('ALIGN', (2, 0), (2, 0), 'RIGHT'),
            ('LEFTPADDING', (0, 0), (-1, -1), 0),
            ('RIGHTPADDING', (0, 0), (-1, -1), 0),
            ('TOPPADDING', (0, 0), (-1, -1), 0),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
        ]))

        elements.append(header_table)
        elements.append(Spacer(1, 5))
        elements.append(sub_heading)
        elements.append(info)
        elements.append(Spacer(1, 10))

        # Report metadata
        metadata_text = f"""
        <b>Generated:</b> {data['metadata']['generated_at']}<br/>
        <b>Report Type:</b> {data['metadata']['report_type']}<br/>
        <b>Company:</b> {company_name}<br/>
        """
        metadata = Paragraph(metadata_text, styles['Normal'])
        elements.append(metadata)
        elements.append(Spacer(1, 20))
        
        available_width = landscape(A4)[0] - 40
        
        # ===== COMPANY TAX SUMMARY =====
        section_title = Paragraph("Company Tax Summary", section_header_style)
        elements.append(section_title)
        elements.append(Spacer(1, 10))

        employee_count_label = 'Total Employees' if include_zero_tax else 'Total Employees with Tax Deductions'
        location_summary_label = 'Total Employees' if include_zero_tax else 'Total Employees with Tax'
        
        company_summary_data = [
            ['Tax Summary', 'Value'],
            [employee_count_label, f"{data['company_totals']['total_employees_with_tax']:,}"],
            ['Total Tax Deducted', f"{data['company_totals']['total_tax_deducted']:,.0f}"],
            ['Total Payroll Runs Analyzed', f"{data['company_totals']['total_payroll_runs']:,}"],
            ['Total Locations Analyzed', f"{data['company_totals']['total_locations']:,}"],
            ['Total Records Processed', f"{data['company_totals']['total_records']:,}"],
        ]
        
        company_summary_table = Table(company_summary_data, colWidths=[available_width * 0.7, available_width * 0.3])
        company_summary_table.setStyle(TableStyle([
            # Header
            ('BACKGROUND', (0, 0), (-1, 0), colors.seagreen),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 14),
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
            
            # Data
            ('FONTNAME', (0, 1), (-1, -1), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 1), (-1, -1), 11),
            ('ALIGN', (0, 1), (0, -1), 'LEFT'),
            ('ALIGN', (1, 1), (1, -1), 'RIGHT'),
            
            # Borders
            ('GRID', (0, 0), (-1, -1), 1, colors.black),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('TOPPADDING', (0, 0), (-1, -1), 10),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 10),
            ('LEFTPADDING', (0, 0), (-1, -1), 10),
            ('RIGHTPADDING', (0, 0), (-1, -1), 10),
        ]))
        
        elements.append(company_summary_table)
        elements.append(Spacer(1, 20))
        
        # ===== LOCATION TAX SUMMARY =====
        section_title = Paragraph("Tax Summary by Location", section_header_style)
        elements.append(section_title)
        elements.append(Spacer(1, 10))
        
        # Calculate summary data for each location
        location_summary_data = [['Location', location_summary_label, 'Total Tax Deducted']]
        
        for location in data['locations']:
            location_total_tax = location['location_totals']['total_tax_deducted']
            location_employee_count = location['location_totals']['total_employees_with_tax']
            
            location_summary_data.append([
                location['location_info']['name'],
                f"{location_employee_count:,}",
                f"{location_total_tax:,.0f}"
            ])
        
        # Add company totals row
        company_totals = data['company_totals']
        location_summary_data.append([
            'COMPANY TOTAL',
            f"{company_totals['total_employees_with_tax']:,}",
            f"{company_totals['total_tax_deducted']:,.0f}"
        ])
        
        # Create summary table
        location_col_widths = [
            available_width * 0.5,   # Location
            available_width * 0.25,  # Employees  
            available_width * 0.25   # Tax
        ]
        
        location_summary_table = Table(location_summary_data, colWidths=location_col_widths, repeatRows=1)
        location_summary_table.setStyle(TableStyle([
            # Header row
            ('BACKGROUND', (0, 0), (-1, 0), colors.seagreen),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 10),
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
            
            # Data rows
            ('FONTNAME', (0, 1), (-1, -2), 'Helvetica'),
            ('FONTSIZE', (0, 1), (-1, -2), 9),
            ('ALIGN', (0, 1), (0, -2), 'LEFT'),  # Location names left-aligned
            ('ALIGN', (1, 1), (-1, -2), 'RIGHT'),  # Numbers right-aligned
            
            # Total row (last row)
            ('BACKGROUND', (0, -1), (-1, -1), colors.Color(0.9, 0.95, 1.0)),
            ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
            ('FONTSIZE', (0, -1), (-1, -1), 10),
            ('ALIGN', (0, -1), (0, -1), 'CENTER'),
            ('ALIGN', (1, -1), (-1, -1), 'RIGHT'),
            
            # Borders and padding
            ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('TOPPADDING', (0, 0), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
            ('LEFTPADDING', (0, 0), (-1, -1), 6),
            ('RIGHTPADDING', (0, 0), (-1, -1), 6),
        ]))
        
        elements.append(location_summary_table)
        elements.append(PageBreak())
        
        # ===== DETAILED EMPLOYEE TAX LIST =====
        section_title = Paragraph("Employee Tax Details by Location", section_header_style)
        elements.append(section_title)
        elements.append(Spacer(1, 10))
        
        for location in data['locations']:
            location_name = location['location_info']['name']
            location_subtitle = Paragraph(f"Location: {location_name}", ParagraphStyle(
                'LocationSubtitle',
                parent=styles['Heading3'],
                fontSize=14,
                spaceAfter=10,
                alignment=TA_LEFT,
                textColor=colors.Color(0.2, 0.2, 0.6),
                fontName='Helvetica-Bold'
            ))
            elements.append(location_subtitle)
            
            # Collect all employees for this location
            all_employees = []
            for run in location['payroll_runs']:
                all_employees.extend(run['employees'])
            
            if not all_employees:
                elements.append(Paragraph("No tax data available for this location.", styles['Normal']))
                elements.append(Spacer(1, 20))
                continue
            
            # Employee details table
            emp_data = [['Employee ID', 'Employee Name', 'Department', 'Designation', 'Total Tax']]
            
            for emp in all_employees:
                emp_data.append([
                    str(emp['employee_id']),
                    emp['employee_name'][:25] + "..." if len(emp['employee_name']) > 25 else emp['employee_name'],
                    emp['department']['name'][:20] + "..." if emp['department']['name'] and len(emp['department']['name']) > 20 else (emp['department']['name'] or ''),
                    emp['designation']['title'][:20] + "..." if emp['designation']['title'] and len(emp['designation']['title']) > 20 else (emp['designation']['title'] or ''),
                    f"{emp['tax_details']['total_tax_deducted']:,.0f}"
                ])
            
            # Column widths for employee table
            emp_col_widths = [
                available_width * 0.15,  # Employee ID
                available_width * 0.30,  # Name  
                available_width * 0.20,  # Department
                available_width * 0.20,  # Designation
                available_width * 0.15   # Tax
            ]
            
            emp_table = Table(emp_data, colWidths=emp_col_widths, repeatRows=1)
            emp_table.setStyle(TableStyle([
                # Header
                ('BACKGROUND', (0, 0), (-1, 0), colors.seagreen),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, 0), 9),
                ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
                
                # Data
                ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
                ('FONTSIZE', (0, 1), (-1, -1), 8),
                ('ALIGN', (0, 1), (3, -1), 'LEFT'),  # First 4 columns left-aligned
                ('ALIGN', (4, 1), (-1, -1), 'RIGHT'),  # Last column right-aligned
                
                # Borders and formatting
                ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('TOPPADDING', (0, 0), (-1, -1), 4),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                ('LEFTPADDING', (0, 0), (-1, -1), 3),
                ('RIGHTPADDING', (0, 0), (-1, -1), 3),
            ]))
            
            elements.append(emp_table)
            elements.append(Spacer(1, 15))
            
            # Location totals
            location_totals = location['location_totals']
            totals_text = f"""
            <b>Location Summary:</b><br/>
            {location_summary_label}: {location_totals['total_employees_with_tax']:,}<br/>
            Total Tax Deducted: {location_totals['total_tax_deducted']:,.0f}<br/>
            """
            totals_para = Paragraph(totals_text, styles['Normal'])
            elements.append(totals_para)
            elements.append(Spacer(1, 20))
        
        # Footer
        elements.append(Spacer(1, 30))
        
        # Build PDF
        try:
            doc.build(elements,canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, request=self.request, **kwargs))
        except Exception as e:
            print(f"PDF build failed: {e}")
            import traceback
            traceback.print_exc()
            return None
        
        # Create response
        buffer.seek(0)
        response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.pdf"'
        response['Access-Control-Expose-Headers'] = 'Content-Disposition'
        
        return response
        
    def _export_tax_report_excel(self, data, filename_base,include_zero_tax=False):
        """Export tax report as Excel with matrix view for employee tax breakdown by location"""
        response = HttpResponse(
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.xlsx"'

        number_format = '#,##0.00'
        
        with pd.ExcelWriter(response, engine='openpyxl') as writer:
            # -------------------- TAX SUMMARY SHEET --------------------
            employee_count_label = 'Total Employees' if include_zero_tax else 'Total Employees with Tax'
            summary_data = []
            for location in data['locations']:
                location_total_tax = location['location_totals']['total_tax_deducted']
                location_employee_count = location['location_totals']['total_employees_with_tax']
                
                summary_data.append({
                    'Location': location['location_info']['name'],
                    employee_count_label: location_employee_count,
                    'Total Tax Deducted': location_total_tax
                })
            
            # Add company total row
            company_totals = data['company_totals']
            summary_data.append({
                'Location': 'COMPANY TOTAL',
                employee_count_label: company_totals['total_employees_with_tax'],
                'Total Tax Deducted': company_totals['total_tax_deducted']
            })
            
            df_summary = pd.DataFrame(summary_data)
            df_summary.to_excel(writer, sheet_name='Tax Summary', index=False)
            
            # Formatting the Tax Summary sheet
            workbook = writer.book
            worksheet = writer.sheets['Tax Summary']

            # Styles
            header_font = Font(bold=True)
            header_fill = PatternFill(start_color='00B050', end_color='00B050', fill_type='solid')
            total_fill = PatternFill(start_color='FFE6CC', end_color='FFE6CC', fill_type='solid')
            center_align = Alignment(horizontal='center', vertical='center', wrap_text=True)
            thin_border = Border(
                left=Side(style="thin"), right=Side(style="thin"),
                top=Side(style="thin"), bottom=Side(style="thin")
            )
            
            # Format header row
            for cell in worksheet[1]:
                cell.font = Font(color='FFFFFF', bold=True)
                cell.fill = header_fill
                cell.alignment = center_align
                cell.border = thin_border

            # Format data cells
            for row in worksheet.iter_rows(min_row=2, max_row=worksheet.max_row-1, max_col=worksheet.max_column):
                for idx, cell in enumerate(row, start=1):
                    cell.alignment = center_align
                    cell.border = thin_border
                    # Apply number format to Total Tax Deducted column (3rd column)
                    if idx == 3 and cell.value is not None and isinstance(cell.value, (int, float)):
                        cell.number_format = number_format

            # Format total row (last row)
            for idx, cell in enumerate(worksheet[worksheet.max_row], start=1):
                cell.font = Font(bold=True)
                cell.fill = total_fill
                cell.alignment = center_align
                cell.border = thin_border
                # Apply number format to Total Tax Deducted column (3rd column)
                if idx == 3 and cell.value is not None and isinstance(cell.value, (int, float)):
                    cell.number_format = number_format

            # Auto adjust column widths
            for col in worksheet.columns:
                max_length = max(len(str(cell.value)) if cell.value is not None else 0 for cell in col)
                worksheet.column_dimensions[get_column_letter(col[0].column)].width = max_length + 2
            
            # -------------------- LOCATION SHEETS --------------------
            for location in data['locations']:
                location_name = location['location_info']['name'][:25]  # Excel sheet name limit
                all_employees = []
                for run in location['payroll_runs']:
                    all_employees.extend(run['employees'])
                
                if not all_employees:
                    continue
                
                # Collect all tax types for matrix
                tax_types = set()
                for emp in all_employees:
                    for tax_detail in emp['tax_details']['tax_breakdown']:
                        tax_types.add(tax_detail['description'])
                
                # Build matrix data
                matrix_data = {}
                
                # First column - Tax Details
                tax_list = list(tax_types) + ['Total Tax']
                matrix_data['Tax Details'] = tax_list
                
                # Employee columns
                for emp in all_employees:
                    emp_column = f"{emp['employee_id']}\n{emp['employee_name']}\nDept: {emp['department']['name']}\nDesig: {emp['designation']['title']}"
                    emp_data = []
                    emp_tax_dict = {tax['description']: tax['amount'] for tax in emp['tax_details']['tax_breakdown']}
                    
                    # Fill tax amounts
                    for tax_type in tax_types:
                        emp_data.append(emp_tax_dict.get(tax_type, 0))
                    
                    # Add total
                    emp_data.append(emp['tax_details']['total_tax_deducted'])
                    matrix_data[emp_column] = emp_data
                
                df_location = pd.DataFrame(matrix_data)
                df_location.to_excel(writer, sheet_name=location_name, index=False)
                
                # Formatting the location sheet
                worksheet = writer.sheets[location_name]
                
                # Header row styling
                for cell in worksheet[1]:
                    cell.font = Font(color='FFFFFF', bold=True)
                    cell.fill = header_fill
                    cell.alignment = center_align
                    cell.border = thin_border
                
                # Data cells
                for row in worksheet.iter_rows(min_row=2, max_row=worksheet.max_row, max_col=worksheet.max_column):
                    for cell in row:
                        cell.border = thin_border
                        cell.alignment = center_align
                        # Apply number format to all numeric cells (except first column which is Tax Details)
                        if cell.column > 1 and cell.value is not None and isinstance(cell.value, (int, float)):
                            cell.number_format = number_format
                
                # Adjust column widths
                worksheet.column_dimensions['A'].width = 25  # Tax details column
                for col in range(2, len(all_employees) + 2):
                    worksheet.column_dimensions[get_column_letter(col)].width = 18
                
                # Add location totals section
                last_row = len(tax_types) + 5
                total_tax = sum(emp['tax_details']['total_tax_deducted'] for emp in all_employees)
                worksheet.cell(row=last_row, column=1, value='LOCATION TAX TOTAL').font = Font(bold=True)
                total_cell = worksheet.cell(row=last_row, column=2, value=total_tax)
                total_cell.number_format = number_format
                
                # Apply borders to totals section
                for row in worksheet.iter_rows(min_row=last_row, max_row=last_row, max_col=2):
                    for cell in row:
                        cell.border = thin_border
                        cell.alignment = center_align
                        cell.fill = total_fill
        
        return response
    
    def _export_comparison_report(self, data, export_format, company_name, system_generated=False):
        """Export payroll comparison report in specified format"""
        try:
            timestamp = timezone.now().strftime('%Y%m%d_%H%M%S')
            base_run_name = data['comparison_analysis']['base_run']['name'].replace(' ', '_')
            
            if system_generated:
                filename_base = f"{company_name.replace(' ', '_')}_Comparison_Base_{base_run_name}_System_Generated_{timestamp}"
            else:
                filename_base = f"{company_name.replace(' ', '_')}_Comparison_Base_{base_run_name}_{timestamp}"

            if export_format == 'excel':
                return self._export_comparison_excel(data, filename_base)
            elif export_format == 'pdf':
                return self._export_comparison_pdf(data, filename_base)
                
        except Exception as e:
            import traceback
            traceback.print_exc()
            return Response(
                {"error": f"Export failed: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    def _export_comparison_excel(self, data, filename_base):
        """Export comprehensive comparison report to Excel - shows changes FROM base TO comparison runs"""
        response = HttpResponse(
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.xlsx"'
        
        export_settings = data.get('export_settings', {})
        base_run = data['comparison_analysis']['base_run']
        comparisons = data['comparison_analysis']['comparisons']
        
        with pd.ExcelWriter(response, engine='openpyxl') as writer:
            from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
            from openpyxl.utils import get_column_letter
            from openpyxl.drawing.image import Image as XLImage
            
            # Define consistent styling
            header_fill = PatternFill(start_color='00B050', end_color='00B050', fill_type='solid')
            base_fill = PatternFill(start_color='4472C4', end_color='4472C4', fill_type='solid')
            increase_fill = PatternFill(start_color='C6EFCE', end_color='C6EFCE', fill_type='solid')
            decrease_fill = PatternFill(start_color='FFC7CE', end_color='FFC7CE', fill_type='solid')
            no_change_fill = PatternFill(start_color='F8F9FA', end_color='F8F9FA', fill_type='solid')
            header_font = Font(color='FFFFFF', bold=True, size=11)
            base_font = Font(color='FFFFFF', bold=True, size=11)
            bold_font = Font(bold=True, size=10)
            center_align = Alignment(horizontal='center', vertical='center', wrap_text=True)
            right_align = Alignment(horizontal='right', vertical='center')
            thin_border = Border(
                left=Side(style="thin"), right=Side(style="thin"),
                top=Side(style="thin"), bottom=Side(style="thin")
            )
            
            # ===== SHEET 1: SUMMARY COMPARISON =====
            summary_data = []
            
            # Build column headers
            summary_columns = ['Metric', 'Base Run']
            for comp in comparisons:
                summary_columns.append(f"{comp['comparison_run']['name']}")
                summary_columns.append('Change')
                summary_columns.append('Change %')
            
            # Define metrics based on export settings
            metrics = [
                ('Total Employees', 'total_employees'),
                ('Total Base Salary', 'total_base_salary'),
                ('Total Allowances', 'total_allowances'),
            ]
            
            if export_settings.get('include_overtime', True):
                metrics.append(('Total Overtime', 'total_overtime'))
            if export_settings.get('include_bonuses', True):
                metrics.append(('Total Bonuses', 'total_bonuses'))
            
            metrics.append(('Total Gross Salary', 'total_gross_salary'))
            metrics.append(('Total Regular Deductions', 'total_regular_deductions'))
            
            if export_settings.get('tax_calculation_enabled', True):
                metrics.append(('Total Tax Deductions', 'total_tax_deductions'))
            if export_settings.get('include_loans', True):
                metrics.append(('Total Loan Deductions', 'total_loan_deductions'))
            if export_settings.get('include_advances', True):
                metrics.append(('Total Advance Deductions', 'total_advance_deductions'))
            
            metrics.extend([
                ('Total Deductions', 'total_deductions'),
                ('Total Net Salary', 'total_net_salary')
            ])
            
            # Add data rows
            for metric_name, metric_key in metrics:
                row = [metric_name, base_run['totals'][metric_key]]
                
                for comp in comparisons:
                    comp_value = comp['comparison_run']['totals'][metric_key]
                    base_value = base_run['totals'][metric_key]
                    change = comp_value - base_value
                    pct_change = (change / base_value * 100) if base_value != 0 else 0
                    
                    row.extend([comp_value, change, f"{pct_change:.2f}%"])
                
                summary_data.append(row)
            
            df_summary = pd.DataFrame(summary_data, columns=summary_columns)
            df_summary.to_excel(writer, sheet_name='Summary Comparison', index=False, startrow=4)
            
            # Format summary sheet
            workbook = writer.book
            ws = writer.sheets['Summary Comparison']
            
            # Add title
            company_name = data['metadata']['company']['name']
            ws['A1'] = f"{company_name.upper()} - PAYROLL COMPARISON ANALYSIS"
            ws['A1'].font = Font(size=14, bold=True)
            ws['A1'].alignment = center_align
            ws.merge_cells(f'A1:{get_column_letter(len(summary_columns))}1')
            
            ws['A2'] = f"Base Run: {base_run['name']} ({base_run['pay_period']})"
            ws['A2'].font = Font(size=11, italic=True)
            ws['A2'].alignment = center_align
            ws.merge_cells(f'A2:{get_column_letter(len(summary_columns))}2')
            
            ws['A3'] = f"Generated: {data['metadata']['generated_at']}"
            ws['A3'].font = Font(size=10)
            ws['A3'].alignment = center_align
            ws.merge_cells(f'A3:{get_column_letter(len(summary_columns))}3')
            
            # Format headers (row 5)
            for col_idx, cell in enumerate(ws[5], 1):
                cell.fill = header_fill if col_idx == 1 else (base_fill if col_idx == 2 else header_fill)
                cell.font = header_font if col_idx == 1 else (base_font if col_idx == 2 else header_font)
                cell.alignment = center_align
                cell.border = thin_border
            
            # Format data rows
            for row_idx in range(6, 6 + len(summary_data)):
                for col_idx in range(1, len(summary_columns) + 1):
                    cell = ws.cell(row=row_idx, column=col_idx)
                    cell.border = thin_border
                    
                    if col_idx == 1:  # Metric name
                        cell.alignment = Alignment(horizontal='left', vertical='center')
                        cell.font = bold_font
                    elif col_idx == 2:  # Base run value
                        cell.fill = PatternFill(start_color='E7E6E6', end_color='E7E6E6', fill_type='solid')
                        cell.alignment = right_align
                        if row_idx > 6:  # Not employee count
                            cell.number_format = '#,##0'
                    else:
                        # Comparison values and changes
                        col_type = (col_idx - 3) % 3  # 0=value, 1=change, 2=change%
                        
                        if col_type == 1:  # Change column
                            if isinstance(cell.value, (int, float)):
                                if cell.value > 0:
                                    cell.fill = increase_fill
                                elif cell.value < 0:
                                    cell.fill = decrease_fill
                                else:
                                    cell.fill = no_change_fill
                            cell.number_format = '+#,##0;-#,##0;0'
                        elif col_type == 2:  # Percentage column
                            cell.alignment = center_align
                        else:  # Value column
                            if row_idx > 6:
                                cell.number_format = '#,##0'
                        
                        cell.alignment = right_align if col_type != 2 else center_align
            
            # Auto-adjust column widths
            for column in ws.columns:
                max_length = max(len(str(cell.value)) if cell.value is not None else 0 for cell in column)
                ws.column_dimensions[get_column_letter(column[0].column)].width = min(max_length + 2, 20)
            
            # ===== SHEET 2: EMPLOYEE MOVEMENTS FOR EACH COMPARISON =====
            for idx, comp in enumerate(comparisons):
                sheet_name = f"Movements - {comp['comparison_run']['name'][:20]}"
                
                movements_data = []
                movement_columns = [
                    'Movement Type', 'Employee ID', 'Employee Name', 'Department', 
                    'Designation', 'Location', 'Base Salary', 'Allowances'
                ]
                
                if export_settings.get('include_overtime', True):
                    movement_columns.append('Overtime')
                if export_settings.get('include_bonuses', True):
                    movement_columns.append('Bonuses')
                if export_settings.get('tax_calculation_enabled', True):
                    movement_columns.append('Tax Ded.')
                
                movement_columns.extend(['Net Salary', 'Bank Name', 'Account Number'])
                
                # Employees who left (were in base, not in comparison)
                for emp in comp['employee_movements']['employees_left']:
                    row = {
                        'Movement Type': 'LEFT (was in base)',
                        'Employee ID': emp['employee_id'],
                        'Employee Name': emp['employee_name'],
                        'Department': emp['department'],
                        'Designation': emp['designation'],
                        'Location': emp['location'],
                        'Base Salary': emp['salary_breakdown']['base_salary'],
                        'Allowances': sum(emp['salary_breakdown']['allowances'].values()) if emp['salary_breakdown']['allowances'] else 0,
                        'Net Salary': emp['base_run_salary']['net_salary'],
                        'Bank Name': emp['bank_name'],
                        'Account Number': emp['account_number']
                    }
                    
                    if export_settings.get('include_overtime', True):
                        row['Overtime'] = sum(emp['salary_breakdown']['overtime'].values()) if emp['salary_breakdown']['overtime'] else 0
                    if export_settings.get('include_bonuses', True):
                        row['Bonuses'] = sum(emp['salary_breakdown']['bonuses'].values()) if emp['salary_breakdown']['bonuses'] else 0
                    if export_settings.get('tax_calculation_enabled', True):
                        row['Tax Ded.'] = sum(emp['salary_breakdown']['tax_deductions'].values()) if emp['salary_breakdown']['tax_deductions'] else 0
                    
                    movements_data.append(row)
                
                # Employees who joined (in comparison, not in base)
                for emp in comp['employee_movements']['employees_joined']:
                    row = {
                        'Movement Type': 'JOINED (new in comparison)',
                        'Employee ID': emp['employee_id'],
                        'Employee Name': emp['employee_name'],
                        'Department': emp['department'],
                        'Designation': emp['designation'],
                        'Location': emp['location'],
                        'Base Salary': emp['salary_breakdown']['base_salary'],
                        'Allowances': sum(emp['salary_breakdown']['allowances'].values()) if emp['salary_breakdown']['allowances'] else 0,
                        'Net Salary': emp['comparison_run_salary']['net_salary'],
                        'Bank Name': emp['bank_name'],
                        'Account Number': emp['account_number']
                    }
                    
                    if export_settings.get('include_overtime', True):
                        row['Overtime'] = sum(emp['salary_breakdown']['overtime'].values()) if emp['salary_breakdown']['overtime'] else 0
                    if export_settings.get('include_bonuses', True):
                        row['Bonuses'] = sum(emp['salary_breakdown']['bonuses'].values()) if emp['salary_breakdown']['bonuses'] else 0
                    if export_settings.get('tax_calculation_enabled', True):
                        row['Tax Ded.'] = sum(emp['salary_breakdown']['tax_deductions'].values()) if emp['salary_breakdown']['tax_deductions'] else 0
                    
                    movements_data.append(row)
                
                if movements_data:
                    df_movements = pd.DataFrame(movements_data)
                    df_movements.to_excel(writer, sheet_name=sheet_name, index=False, startrow=4)
                    
                    movements_ws = writer.sheets[sheet_name]
                    
                    # Add title
                    movements_ws['A1'] = f"Employee Movements: {comp['comparison_run']['name']}"
                    movements_ws['A1'].font = Font(size=12, bold=True)
                    movements_ws['A1'].alignment = center_align
                    movements_ws.merge_cells(f'A1:{get_column_letter(len(movement_columns))}1')
                    
                    movements_ws['A2'] = f"Base: {base_run['name']} → Comparison: {comp['comparison_run']['name']}"
                    movements_ws['A2'].font = Font(size=10, italic=True)
                    movements_ws['A2'].alignment = center_align
                    movements_ws.merge_cells(f'A2:{get_column_letter(len(movement_columns))}2')
                    
                    # Summary row
                    summary = comp['employee_movements']['summary']
                    movements_ws['A3'] = f"Left: {summary['employees_left_count']} | Joined: {summary['employees_joined_count']} | Turnover: {summary['turnover_rate']}%"
                    movements_ws['A3'].font = Font(size=10, bold=True)
                    movements_ws['A3'].alignment = center_align
                    movements_ws.merge_cells(f'A3:{get_column_letter(len(movement_columns))}3')
                    
                    # Format headers
                    for cell in movements_ws[5]:
                        cell.fill = header_fill
                        cell.font = header_font
                        cell.alignment = center_align
                        cell.border = thin_border
                    
                    # Format data with color coding
                    for row_idx in range(6, 6 + len(movements_data)):
                        movement_type = movements_ws[f'A{row_idx}'].value
                        for col_idx in range(1, len(movement_columns) + 1):
                            cell = movements_ws.cell(row=row_idx, column=col_idx)
                            cell.border = thin_border
                            
                            if 'LEFT' in movement_type:
                                cell.fill = decrease_fill
                            elif 'JOINED' in movement_type:
                                cell.fill = increase_fill
                            
                            if col_idx >= 7 and col_idx <= len(movement_columns) - 2:  # Salary columns
                                cell.number_format = '#,##0'
                                cell.alignment = right_align
                    
                    # Auto-adjust columns
                    for column in movements_ws.columns:
                        max_length = max(len(str(cell.value)) if cell.value is not None else 0 for cell in column)
                        movements_ws.column_dimensions[get_column_letter(column[0].column)].width = min(max_length + 2, 25)
            
            # ===== SHEET 3: SALARY CHANGES FOR EACH COMPARISON =====
            for idx, comp in enumerate(comparisons):
                sheet_name = f"Salary Changes - {comp['comparison_run']['name'][:20]}"
                
                salary_data = []
                salary_columns = [
                    'Employee ID', 'Employee Name', 'Department', 'Designation',
                    'Base Net Salary', 'Comparison Net Salary', 'Net Change', 'Net Change %',
                    'Base Gross', 'Comp Gross', 'Gross Change'
                ]
                
                for emp in comp['salary_changes']['employee_details']:
                    row = {
                        'Employee ID': emp['employee_id'],
                        'Employee Name': emp['employee_name'],
                        'Department': emp['department'],
                        'Designation': emp['designation'],
                        'Base Net Salary': emp['base_run_salary']['net_salary'],
                        'Comparison Net Salary': emp['comparison_run_salary']['net_salary'],
                        'Net Change': emp['changes']['net_salary_change'],
                        'Net Change %': emp['changes']['net_salary_pct_change'],
                        'Base Gross': emp['base_run_salary']['gross_salary'],
                        'Comp Gross': emp['comparison_run_salary']['gross_salary'],
                        'Gross Change': emp['changes']['gross_salary_change']
                    }
                    salary_data.append(row)
                
                if salary_data:
                    df_salary = pd.DataFrame(salary_data)
                    # Sort by net change descending
                    df_salary = df_salary.sort_values('Net Change', ascending=False)
                    df_salary.to_excel(writer, sheet_name=sheet_name, index=False, startrow=4)
                    
                    salary_ws = writer.sheets[sheet_name]
                    
                    # Add title
                    salary_ws['A1'] = f"Salary Changes: {comp['comparison_run']['name']}"
                    salary_ws['A1'].font = Font(size=12, bold=True)
                    salary_ws['A1'].alignment = center_align
                    salary_ws.merge_cells(f'A1:{get_column_letter(len(salary_columns))}1')
                    
                    salary_ws['A2'] = f"Base: {base_run['name']} → Comparison: {comp['comparison_run']['name']}"
                    salary_ws['A2'].font = Font(size=10, italic=True)
                    salary_ws['A2'].alignment = center_align
                    salary_ws.merge_cells(f'A2:{get_column_letter(len(salary_columns))}2')
                    
                    # Summary
                    summary = comp['salary_changes']['summary']
                    salary_ws['A3'] = f"Increases: {summary['employees_with_increases']} | Decreases: {summary['employees_with_decreases']} | No Change: {summary['employees_no_change']}"
                    salary_ws['A3'].font = Font(size=10, bold=True)
                    salary_ws['A3'].alignment = center_align
                    salary_ws.merge_cells(f'A3:{get_column_letter(len(salary_columns))}3')
                    
                    # Format headers
                    for cell in salary_ws[5]:
                        cell.fill = header_fill
                        cell.font = header_font
                        cell.alignment = center_align
                        cell.border = thin_border
                    
                    # Format data with conditional coloring
                    for row_idx in range(6, 6 + len(salary_data)):
                        net_change_value = salary_ws[f'G{row_idx}'].value
                        
                        for col_idx in range(1, len(salary_columns) + 1):
                            cell = salary_ws.cell(row=row_idx, column=col_idx)
                            cell.border = thin_border
                            
                            # Color code change columns
                            if col_idx in [7, 11]:  # Net Change, Gross Change
                                if isinstance(net_change_value, (int, float)):
                                    if net_change_value > 0:
                                        cell.fill = increase_fill
                                    elif net_change_value < 0:
                                        cell.fill = decrease_fill
                                    else:
                                        cell.fill = no_change_fill
                                cell.number_format = '+#,##0;-#,##0;0'
                                cell.alignment = right_align
                            elif col_idx == 8:  # Net Change %
                                cell.number_format = '+0.00%;-0.00%;0.00%'
                                cell.alignment = center_align
                            elif col_idx >= 5:  # Salary columns
                                cell.number_format = '#,##0'
                                cell.alignment = right_align
                    
                    # Auto-adjust columns
                    for column in salary_ws.columns:
                        max_length = max(len(str(cell.value)) if cell.value is not None else 0 for cell in column)
                        salary_ws.column_dimensions[get_column_letter(column[0].column)].width = min(max_length + 2, 20)
        
        return response

    def _export_comparison_pdf(self, data, filename_base):
        """Export comparison report as PDF - shows changes FROM base TO comparison runs"""
        
        from system_manager.utils.numbered_canvas import NumberedCanvas
        export_settings = data.get('export_settings', {})
        base_run = data['comparison_analysis']['base_run']
        comparisons = data['comparison_analysis']['comparisons']
        
        buffer = io.BytesIO()
        doc = SimpleDocTemplate(
            buffer, 
            pagesize=landscape(legal), 
            rightMargin=15, 
            leftMargin=15, 
            topMargin=20, 
            bottomMargin=50
        )
        
        elements = []
        styles = getSampleStyleSheet()
        
        cell_style = ParagraphStyle(
            'CellText',
            parent=styles['Normal'],
            fontSize=7,
            leading=9,
            wordWrap='CJK'
        )
        
        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Heading1'],
            fontSize=16,
            spaceAfter=10,
            alignment=TA_CENTER,
            textColor=colors.black,
            fontName='Helvetica-Bold'
        )
        
        section_header_style = ParagraphStyle(
            'SectionHeader',
            parent=styles['Heading2'],
            fontSize=12,
            spaceAfter=8,
            alignment=TA_CENTER,
            textColor=colors.black,
            fontName='Helvetica-Bold'
        )
        
        subtitle_style = ParagraphStyle(
            'CustomSubtitle',
            parent=styles['Normal'],
            fontSize=10,
            leading=12,
            alignment=TA_CENTER,
            textColor=colors.grey,
            fontName='Helvetica'
        )
        
        # Company header
        company_name = data['metadata']['company']['name']
        company = Company.objects.get(name=company_name)
        
        if company.logo and os.path.exists(company.logo.path):
            logo = Image(company.logo.path, width=100, height=100)
            logo.hAlign = 'LEFT'
        else:
            logo = Spacer(1, 40)
        
        title = Paragraph(f"{company_name.upper()}", title_style)
        sub_heading = Paragraph(f"Payroll Comparison Analysis", subtitle_style)
        base_info = Paragraph(f"<b>Base Run:</b> {base_run['name']} ({base_run['pay_period']})", subtitle_style)
        
        nexora_logo = NumberedCanvas.get_nexora_logo(width=60, height=60)
        
        header_table = Table(
            [[logo, title, nexora_logo]],
            colWidths=[80, doc.width - 160, 80]
        )
        
        header_table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('ALIGN', (0, 0), (0, 0), 'LEFT'),
            ('ALIGN', (1, 0), (1, 0), 'CENTER'),
            ('ALIGN', (2, 0), (2, 0), 'RIGHT'),
            ('LEFTPADDING', (0, 0), (-1, -1), 0),
            ('RIGHTPADDING', (0, 0), (-1, -1), 0),
            ('TOPPADDING', (0, 0), (-1, -1), 0),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
        ]))
        
        elements.append(header_table)
        elements.append(Spacer(1, 3))
        elements.append(sub_heading)
        elements.append(base_info)
        elements.append(Spacer(1, 10))
        
        available_width = landscape(legal)[0] - 30
        
        # Process each comparison run
        for comp_idx, comp in enumerate(comparisons):
            if comp_idx > 0:
                elements.append(PageBreak())
            
            # Comparison header
            comp_title = Paragraph(
                f"Comparison: {comp['comparison_run']['name']} ({comp['comparison_run']['pay_period']})",
                section_header_style
            )
            elements.append(comp_title)
            elements.append(Spacer(1, 8))
            
            # ===== SUMMARY METRICS =====
            summary_headers = ['Metric', 'Base Run', 'Comparison Run', 'Change', 'Change %']
            summary_data = [summary_headers]
            
            # Define metrics
            metrics = [
                ('Total Employees', 'total_employees', False),
                ('Total Base Salary', 'total_base_salary', True),
                ('Total Allowances', 'total_allowances', True),
            ]
            
            if export_settings.get('include_overtime', True):
                metrics.append(('Total Overtime', 'total_overtime', True))
            if export_settings.get('include_bonuses', True):
                metrics.append(('Total Bonuses', 'total_bonuses', True))
            
            metrics.extend([
                ('Total Gross Salary', 'total_gross_salary', True),
                ('Total Deductions', 'total_deductions', True),
                ('Total Net Salary', 'total_net_salary', True)
            ])
            
            for metric_name, metric_key, is_currency in metrics:
                base_value = base_run['totals'][metric_key]
                comp_value = comp['comparison_run']['totals'][metric_key]
                change = comp_value - base_value
                pct_change = (change / base_value * 100) if base_value != 0 else 0
                
                summary_data.append([
                    Paragraph(metric_name, cell_style),
                    Paragraph(f"{base_value:,.0f}" if is_currency else str(int(base_value)), cell_style),
                    Paragraph(f"{comp_value:,.0f}" if is_currency else str(int(comp_value)), cell_style),
                    Paragraph(f"{change:+,.0f}" if is_currency else f"{change:+d}", cell_style),
                    Paragraph(f"{pct_change:+.1f}%", cell_style)
                ])
            
            col_widths = [available_width * 0.30, available_width * 0.20, available_width * 0.20, 
                        available_width * 0.15, available_width * 0.15]
            
            summary_table = Table(summary_data, colWidths=col_widths, repeatRows=1)
            summary_table.setStyle(TableStyle([
                # Header
                ('BACKGROUND', (0, 0), (-1, 0), colors.green),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, 0), 8),
                ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
                
                # Base run column
                ('BACKGROUND', (1, 1), (1, -1), colors.Color(0.9, 0.9, 0.9)),
                
                # Data
                ('FONTSIZE', (0, 1), (-1, -1), 7),
                ('ALIGN', (0, 1), (0, -1), 'LEFT'),
                ('ALIGN', (1, 1), (-1, -1), 'CENTER'),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('TOPPADDING', (0, 0), (-1, -1), 3),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
            ]))
            
            elements.append(summary_table)
            elements.append(Spacer(1, 12))
            
            # ===== EMPLOYEE MOVEMENTS =====
            movements = comp['employee_movements']
            movement_title = Paragraph("Employee Movements", section_header_style)
            elements.append(movement_title)
            
            movement_summary_text = f"""
            <b>Employees Left (from base):</b> {movements['summary']['employees_left_count']} 
            (Cost: {movements['summary']['employees_left_cost']:,.0f})<br/>
            <b>Employees Joined (new in comparison):</b> {movements['summary']['employees_joined_count']} 
            (Cost: {movements['summary']['employees_joined_cost']:,.0f})<br/>
            <b>Net Cost Impact:</b> {movements['summary']['net_movement_cost_impact']:+,.0f}<br/>
            <b>Turnover Rate:</b> {movements['summary']['turnover_rate']:.1f}%
            """
            movement_summary = Paragraph(movement_summary_text, styles['Normal'])
            elements.append(movement_summary)
            elements.append(Spacer(1, 8))
            
            # Show sample of employees who left and joined (top 5 each)
            if movements['employees_left'] or movements['employees_joined']:
                movement_headers = ['Employee ID', 'Name', 'Dept', 'Net Salary', 'Status']
                movement_data = [movement_headers]
                
                # Employees who left (top 5)
                for emp in movements['employees_left'][:5]:
                    movement_data.append([
                        Paragraph(emp['employee_id'], cell_style),
                        Paragraph(emp['employee_name'][:15], cell_style),
                        Paragraph(emp['department'][:10], cell_style),
                        Paragraph(f"{emp['base_run_salary']['net_salary']:,.0f}", cell_style),
                        Paragraph('LEFT', cell_style)
                    ])
                
                # Employees who joined (top 5)
                for emp in movements['employees_joined'][:5]:
                    movement_data.append([
                        Paragraph(emp['employee_id'], cell_style),
                        Paragraph(emp['employee_name'][:15], cell_style),
                        Paragraph(emp['department'][:10], cell_style),
                        Paragraph(f"{emp['comparison_run_salary']['net_salary']:,.0f}", cell_style),
                        Paragraph('JOINED', cell_style)
                    ])
                
                movement_col_widths = [available_width * 0.15, available_width * 0.30, available_width * 0.20,
                                    available_width * 0.20, available_width * 0.15]
                
                movement_table = Table(movement_data, colWidths=movement_col_widths, repeatRows=1)
                movement_table.setStyle(TableStyle([
                    ('BACKGROUND', (0, 0), (-1, 0), colors.green),
                    ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                    ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, 0), 8),
                    ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
                    ('FONTSIZE', (0, 1), (-1, -1), 7),
                    ('ALIGN', (0, 1), (-1, -1), 'CENTER'),
                    ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('TOPPADDING', (0, 0), (-1, -1), 3),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
                ]))
                
                # Color code by status
                left_count = min(len(movements['employees_left']), 5)
                for i in range(1, left_count + 1):
                    movement_table.setStyle(TableStyle([
                        ('BACKGROUND', (0, i), (-1, i), colors.Color(1.0, 0.9, 0.9))
                    ]))
                
                for i in range(left_count + 1, len(movement_data)):
                    movement_table.setStyle(TableStyle([
                        ('BACKGROUND', (0, i), (-1, i), colors.Color(0.9, 1.0, 0.9))
                    ]))
                
                elements.append(movement_table)
            
            elements.append(Spacer(1, 10))
        
        # Footer
        footer_text = f"""
        <i>Comparison report generated on {data['metadata']['generated_at']}. 
        Shows changes from base run to comparison runs.</i>
        """
        footer = Paragraph(footer_text, ParagraphStyle(
            'Footer',
            parent=styles['Normal'],
            fontSize=7,
            alignment=TA_CENTER,
            textColor=colors.Color(0.5, 0.5, 0.5)
        ))
        elements.append(footer)
        
        # Build PDF
        try:
            doc.build(elements, canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, request=self.request, **kwargs))
        except Exception as e:
            print(f"Comparison PDF build failed: {e}")
            import traceback
            traceback.print_exc()
            return None
        
        buffer.seek(0)
        response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.pdf"'
        response['Access-Control-Expose-Headers'] = 'Content-Disposition'
        
        return response
    
    @staticmethod
    def _shorten_location_name(name, max_length=10):
        """Best-effort short code for a location name (no dedicated short-name field exists)."""
        import re as _re
        if not name:
            return ''
        if len(name) <= max_length:
            return name
        words = [w for w in _re.split(r'[\s_/]+', name) if w]
        if len(words) == 1:
            return name[:max_length]
        initials = ''.join(w[0].upper() for w in words)
        return initials[:max_length] if initials else name[:max_length]

    @staticmethod
    def _export_pdf(request,data, filename_base, totals_data=None):

        from system_manager.utils.numbered_canvas import NumberedCanvas
        from collections import defaultdict
        buffer = io.BytesIO()

        # Use A3 landscape for more space
        page_size = landscape(legal)

        doc = SimpleDocTemplate(
            buffer,
            pagesize=page_size,
            rightMargin=20,
            leftMargin=20,
            topMargin=10,
            bottomMargin=50
        )

        elements = []
        styles = getSampleStyleSheet()

        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Heading1'],
            fontSize=16,
            spaceAfter=0,
            alignment=TA_CENTER,
            textColor=colors.black,
            fontName='Helvetica-Bold'
        )

        subtitle_style = ParagraphStyle(
            'CustomSubtitle',
            parent=styles['Normal'],
            fontSize=12,
            leading=14,
            alignment=TA_CENTER,
            textColor=colors.grey,
            fontName='Helvetica'
        )

        section_header_style = ParagraphStyle(
            'SectionHeader',
            fontSize=13,
            leading=16,
            alignment=TA_CENTER,
            textColor=colors.black,
            fontName='Helvetica-Bold',
            spaceAfter=2
        )

        section_subheader_style = ParagraphStyle(
            'SectionSubHeader',
            fontSize=10,
            leading=12,
            alignment=TA_CENTER,
            textColor=colors.grey,
            fontName='Helvetica',
            spaceAfter=10
        )

        location_title_style = ParagraphStyle(
            'LocationTitle',
            fontSize=13,
            leading=16,
            alignment=TA_CENTER,
            textColor=colors.black,
            fontName='Helvetica-Bold',
            spaceAfter=8
        )

        # Company logo and header
        company = Company.objects.get(name=totals_data['company'])
        if company.logo and os.path.exists(company.logo.path):
            logo = Image(company.logo.path, width=60, height=60)
            logo.hAlign = 'LEFT'
        else:
            logo = Spacer(1, 30)

        # Title and metadata
        title = Paragraph(f"{totals_data['company'].upper()}", title_style)
        nexora_logo = NumberedCanvas.get_nexora_logo(width=35,height=35)
        header_table = Table(
            [[logo, title, nexora_logo]],
            colWidths=[90, doc.width - 180, 90]
        )

        header_table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('ALIGN', (0, 0), (0, 0), 'LEFT'),      # Left align first column (company logo)
            ('ALIGN', (1, 0), (1, 0), 'CENTER'),    # Center align middle column (company name)
            ('ALIGN', (2, 0), (2, 0), 'RIGHT'),
            ('LEFTPADDING', (0, 0), (-1, -1), 0),
            ('RIGHTPADDING', (0, 0), (-1, -1), 0),
            ('TOPPADDING', (0, 0), (-1, -1), 0),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
        ]))

        elements.append(header_table)
        elements.append(Spacer(1, 6))

        # ================= Page 1: Salary summary tables =================
        if data:
            month_label = totals_data.get('pay_period_month_year', '')

            data_locations = sorted({str(row.get('Location') or 'Unknown') for row in data})
            payroll_locations = totals_data.get('payroll_locations') or []
            if payroll_locations:
                location_names = [loc for loc in payroll_locations if loc in data_locations]
                for loc in data_locations:
                    if loc not in location_names:
                        location_names.append(loc)
            else:
                location_names = data_locations

            stored_short_names = totals_data.get('payroll_location_short_names') or {}

            used_short_names = {}
            short_name_map = {}
            for loc in location_names:
                short = stored_short_names.get(loc) or PayrollRunExportUtils._shorten_location_name(loc)
                if short in used_short_names:
                    used_short_names[short] += 1
                    short = f"{short}{used_short_names[short]}"
                else:
                    used_short_names[short] = 1
                short_name_map[loc] = short

            # ---- Per-location aggregates for the summary tables ----
            loc_gross = defaultdict(lambda: Decimal('0.00'))
            loc_net_payable = defaultdict(lambda: Decimal('0.00'))

            CASH_KEY = 'Cash Payment'
            # location -> payment key (bank name, or 'Cash Payment') -> amount
            loc_payment_breakdown = defaultdict(lambda: defaultdict(lambda: Decimal('0.00')))
            loc_paid_breakdown = defaultdict(lambda: defaultdict(lambda: Decimal('0.00')))
            loc_due_breakdown = defaultdict(lambda: defaultdict(lambda: Decimal('0.00')))

            for record_data in data:
                loc = str(record_data.get('Location') or 'Unknown')
                gross = Decimal(str(record_data.get('Gross Pay', 0) or 0))
                net = Decimal(str(record_data.get('Net Wages', 0) or 0))
                is_bank = record_data.get('Payment Method') == 'BANK'
                is_paid = record_data.get('Is Paid') == 'Yes'

                if is_bank:
                    bank_name = str(record_data.get('Bank Name') or '').strip()
                    payment_key = bank_name if bank_name and bank_name not in ('Not Available', '-', 'Cash') else CASH_KEY
                else:
                    payment_key = CASH_KEY

                loc_gross[loc] += gross
                loc_net_payable[loc] += net
                loc_payment_breakdown[loc][payment_key] += net

                if is_paid:
                    loc_paid_breakdown[loc][payment_key] += net
                else:
                    loc_due_breakdown[loc][payment_key] += net

            def payment_keys_from(*breakdowns):
                keys = set()
                for breakdown in breakdowns:
                    for loc_map in breakdown.values():
                        keys.update(loc_map.keys())
                bank_keys = sorted(k for k in keys if k != CASH_KEY)
                return bank_keys + ([CASH_KEY] if CASH_KEY in keys else [])

            def payment_rows_from(breakdown, total_values, total_label):
                keys = payment_keys_from(breakdown)
                rows = [
                    (key, {loc: breakdown.get(loc, {}).get(key, Decimal('0.00')) for loc in location_names}, False, False)
                    for key in keys
                ]
                rows.append((total_label, total_values, True, False))
                return rows

            category_map = totals_data.get('location_wise_deduction_categories', {}) or {}

            # Deductions that get their own named row (mess fooding, etc.) - everything
            # that is not absent/late/advance/loan/tax.
            other_descs = set()
            for loc_categories in category_map.values():
                other_descs.update((loc_categories.get('other') or {}).keys())
            other_descs = sorted(other_descs)

            def category_value(category, loc):
                return Decimal(str((category_map.get(loc) or {}).get(category, 0) or 0))

            def other_deduction_value(desc, loc):
                return Decimal(str(((category_map.get(loc) or {}).get('other') or {}).get(desc, 0) or 0))

            def category_row(category, loc_names):
                return {loc: category_value(category, loc) for loc in loc_names}

            def build_matrix_table(rows, particulars_label='Particulars'):
                """rows: list of (label, values_by_location, is_total_row, is_text_row)"""
                header_style = ParagraphStyle(
                    'MatrixHeader', fontSize=7, leading=8,
                    fontName='Helvetica-Bold', alignment=TA_CENTER, textColor=colors.black, wordWrap='CJK'
                )
                label_style = ParagraphStyle(
                    'MatrixLabel', fontSize=7, leading=8, fontName='Helvetica-Bold', alignment=TA_LEFT
                )
                value_style = ParagraphStyle(
                    'MatrixValue', fontSize=7, leading=8, fontName='Helvetica', alignment=TA_CENTER
                )
                total_value_style = ParagraphStyle(
                    'MatrixTotalValue', fontSize=7, leading=8, fontName='Helvetica-Bold', alignment=TA_CENTER
                )

                header_row = [Paragraph(particulars_label, header_style)]
                header_row += [Paragraph(short_name_map[loc], header_style) for loc in location_names]
                header_row.append(Paragraph('Total', header_style))

                table_data = [header_row]
                total_row_indices = []

                for row_idx, (label, values, is_total_row, is_text_row) in enumerate(rows, start=1):
                    v_style = total_value_style if is_total_row else value_style
                    row_cells = [Paragraph(label, label_style)]

                    if is_text_row:
                        for loc in location_names:
                            row_cells.append(Paragraph(str(values.get(loc, '')), v_style))
                        row_cells.append(Paragraph(str(values.get('__total__', '')), v_style))
                    else:
                        row_total = Decimal('0.00')
                        for loc in location_names:
                            v = values.get(loc, Decimal('0.00'))
                            row_total += v
                            row_cells.append(Paragraph(f"{v:,.0f}" if v else '-', v_style))
                        row_cells.append(Paragraph(f"{row_total:,.0f}" if row_total else '-', v_style))

                    table_data.append(row_cells)
                    if is_total_row:
                        total_row_indices.append(row_idx)

                particulars_width = 105
                available = doc.width - particulars_width
                per_col = available / (len(location_names) + 1)
                col_widths = [particulars_width] + [per_col] * (len(location_names) + 1)

                table = Table(table_data, colWidths=col_widths, repeatRows=1)
                table_style = [
                    ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#D9D9D9')),
                    ('TEXTCOLOR', (0, 0), (-1, 0), colors.black),
                    ('GRID', (0, 0), (-1, -1), 0.4, colors.grey),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('TOPPADDING', (0, 0), (-1, -1), 3),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
                    ('LEFTPADDING', (0, 0), (-1, -1), 3),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 3),
                ]
                for idx in total_row_indices:
                    table_style.append(('BACKGROUND', (0, idx), (-1, idx), colors.HexColor('#D9D9D9')))
                for i in range(1, len(table_data)):
                    if i % 2 == 0 and i not in total_row_indices:
                        table_style.append(('BACKGROUND', (0, i), (-1, i), colors.Color(0.97, 0.98, 0.97)))
                table.setStyle(TableStyle(table_style))
                return table

            # Name the locations stored on the payroll run rather than claiming
            # "All Locations"; fall back to whatever the summary actually covers.
            run_locations = totals_data.get('payroll_locations') or location_names or []
            run_location_shorts = [
                short_name_map.get(loc)
                or stored_short_names.get(loc)
                or PayrollRunExportUtils._shorten_location_name(loc)
                for loc in run_locations
            ]
            locations_label = ', '.join(run_location_shorts) if run_location_shorts else 'All Locations'

            elements.append(Paragraph("Summary of Salary", section_header_style))
            elements.append(Paragraph(f"{locations_label} for {totals_data.get('payroll_name', '')}", section_subheader_style))

            month_values = {loc: month_label for loc in location_names}
            month_values['__total__'] = month_label

            absent_values = category_row('absent', location_names)
            late_values = category_row('late', location_names)
            total_income_values = {
                loc: loc_gross.get(loc, Decimal('0.00')) - absent_values.get(loc, Decimal('0.00')) - late_values.get(loc, Decimal('0.00'))
                for loc in location_names
            }

            summary_rows = [('Month', month_values, False, True)]
            summary_rows.append(('Monthly Salary', dict(loc_gross), False, False))
            summary_rows.append(('Less: Absent Deduction', absent_values, False, False))
            summary_rows.append(('Less: Late Deduction', late_values, False, False))
            summary_rows.append(('Total Gross Salary', total_income_values, True, False))
            summary_rows.append(('Less: Advance', category_row('advance', location_names), False, False))
            summary_rows.append(('Less: Loan', category_row('loan', location_names), False, False))
            for desc in other_descs:
                summary_rows.append((f'Less: {desc}', {loc: other_deduction_value(desc, loc) for loc in location_names}, False, False))
            summary_rows.append(('Less: Tax', category_row('tax', location_names), False, False))
            summary_rows.append(('Total Salary Payable', dict(loc_net_payable), True, False))

            elements.append(build_matrix_table(summary_rows))
            elements.append(Spacer(1, 8))

            elements.append(build_matrix_table(
                payment_rows_from(loc_payment_breakdown, dict(loc_net_payable), 'Grand Total'),
                particulars_label='Salary Payment'
            ))
            elements.append(Spacer(1, 8))

            loc_total_paid = {
                loc: sum(loc_paid_breakdown.get(loc, {}).values(), Decimal('0.00'))
                for loc in location_names
            }
            elements.append(build_matrix_table(
                payment_rows_from(loc_paid_breakdown, loc_total_paid, 'Total Payment'),
                particulars_label='Salary Already Paid'
            ))
            elements.append(Spacer(1, 8))

            loc_total_due = {
                loc: sum(loc_due_breakdown.get(loc, {}).values(), Decimal('0.00'))
                for loc in location_names
            }
            elements.append(build_matrix_table(
                payment_rows_from(loc_due_breakdown, loc_total_due, 'Total Payment'),
                particulars_label='Due Salary'
            ))
            elements.append(Spacer(1, 10))

            # ---- Signatories (from the ERP signatory-details endpoint, same source PayrollRunSerializer.signatory_details uses) ----
            try:
                from signatory_bridge.client import ERPSignatoryClient

                payroll_run_id = totals_data.get('payroll_run_id')
                erp_employee_id = getattr(getattr(request, 'user', None), 'username', None)
                signatory_payload = ERPSignatoryClient().get_signatory_details(
                    'payroll_run', payroll_run_id, erp_employee_id, True
                )

                # Collect all signatories (across every approval layer) with their details
                signatory_details = []
                if signatory_payload and signatory_payload.get('success') and signatory_payload.get('data'):
                    layer_map = signatory_payload['data']
                    try:
                        layer_keys = sorted(layer_map.keys(), key=lambda k: int(k))
                    except (TypeError, ValueError):
                        layer_keys = sorted(layer_map.keys())

                    for layer_key in layer_keys:
                        for entry in layer_map.get(layer_key) or []:
                            approver_info = entry.get('sequence_approver_informtion') or {}
                            employee_name = approver_info.get('full_name', '')
                            if not employee_name:
                                continue
                            signatory_details.append({
                                'name': employee_name,
                                'designation': approver_info.get('designation_title') or '',
                                'department': approver_info.get('department_name') or '',
                            })

                if signatory_details:

                    total_signatories = len(signatory_details)

                    # DYNAMIC LAYOUT LOGIC - Simple rule: 5+ moves to second line
                    if total_signatories >= 10:
                        signatures_per_row = 10  # 4 signatures per row when 4+
                    else:
                        signatures_per_row = total_signatories  # All in one row when 1-4

                    signatory_table_data = []

                    # Create rows
                    for i in range(0, total_signatories, signatures_per_row):
                        row_details = signatory_details[i:i+signatures_per_row]
                        signature_row = []

                        for details in row_details:
                            name = details['name']
                            designation = details['designation']
                            department = details['department']

                            # Create the complete signature text
                            signature_text_parts = [name]
                            if designation.strip():  # Only add if not empty
                                signature_text_parts.append(designation)
                            if department.strip():  # Only add if not empty
                                signature_text_parts.append(department)

                            # Join with line breaks for multi-line format
                            complete_signature_text = "<br/>".join(signature_text_parts)

                            # Calculate underline length based on longest line
                            max_length = 25
                            underline_length = max(max_length + 5, 25)
                            underline = "_" * underline_length

                            signature_block = f"""
                            <br/>
                            {underline}
                            <br/>
                            {complete_signature_text}
                            """

                            signature_cell = Paragraph(
                                signature_block,
                                ParagraphStyle(
                                    'ProfessionalSignature',
                                    fontSize=5,
                                    alignment=TA_CENTER,
                                    fontName='Helvetica',
                                    leading=12,
                                    spaceAfter=0,
                                    spaceBefore=0
                                )
                            )

                            signature_row.append(signature_cell)

                        signatory_table_data.append(signature_row)

                    # Calculate column widths based on the longest row
                    max_columns_in_any_row = max(len(row) for row in signatory_table_data)
                    available_width = doc.width
                    signature_width = available_width / max_columns_in_any_row

                    # Pad shorter rows to match the longest row for consistent table structure
                    for row in signatory_table_data:
                        while len(row) < max_columns_in_any_row:
                            row.append("")

                    col_widths = [signature_width] * max_columns_in_any_row

                    # Create table
                    signatory_table = Table(signatory_table_data, colWidths=col_widths)
                    signatory_table.setStyle(TableStyle([
                        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                        ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
                        ('TOPPADDING', (0, 0), (-1, -1), 8),
                        ('LEFTPADDING', (0, 0), (-1, -1), 8),
                        ('RIGHTPADDING', (0, 0), (-1, -1), 8),
                    ]))

                    elements.append(signatory_table)

            except Exception as e:
                import traceback
                traceback.print_exc()

            # ================= Per-location detail pages =================
            # *** DYNAMIC COLUMN EXTRACTION *** (computed once across all locations so columns stay consistent)
            all_leave_types = set()
            all_deduction_types = set()

            for record_data in data:
                # Extract leave types from 'Leave Types' field
                leave_types_data = record_data.get('Leave Types', {})
                if isinstance(leave_types_data, dict):
                    all_leave_types.update(leave_types_data.keys())

                # Extract deduction types (exclude known fields)
                exclude_fields = {
                    'EMP.ID', 'Name', 'Loc', 'Designation', 'J.Date', 'Gross Salary', 'Work Days',
                    'Absent', 'Holidays', 'Late', 'Leave Types', 'Benefits', 'Gross Pay',
                    'Total Income', 'Adv', 'Loan', 'Adjust', 'Total', 'Net Wages', 'Remarks',
                    'Absent Days','Late Days','AIT','S/N',
                    # Attendance, already netted off into Total Income.
                    'Other Att.',
                    # A dict, so the isinstance test below skips it; named for the day it
                    # is not.
                    'Arrears Owed',
                }
                for key in record_data.keys():
                    if key not in exclude_fields and isinstance(record_data.get(key), (int, float, Decimal)):
                        # Check if this looks like a deduction (you may need to adjust this logic)
                        if key not in ['Gross Salary', 'Benefits', 'Gross Pay', 'Total Income', 'Net Wages']:
                            all_deduction_types.add(key)

            # Convert to sorted lists for consistent ordering
            leave_cols = sorted(list(all_leave_types))
            dynamic_deduction_cols = sorted(list(all_deduction_types))

            leave_cols_abbreviated = [PayrollRunExportUtils.abbreviate_column_name(col, 4) for col in leave_cols]
            dynamic_deduction_cols_abbreviated = [PayrollRunExportUtils.abbreviate_column_name(col, 5) for col in dynamic_deduction_cols]
            temp = []
            for col in dynamic_deduction_cols:
                wrapped_text = "<br/>".join(col.split(" "))

                _style = ParagraphStyle(
                    'deduction_header',
                    fontSize=7,             # match header size
                    leading=7,              # slightly > fontSize
                    fontName='Helvetica-Bold',  # match bold font
                    alignment=TA_CENTER,
                    wordWrap='CJK',
                )

                temp.append(Paragraph(wrapped_text, _style))
            dynamic_deduction_cols_abbreviated = temp


            # Calculate available width more accurately - use almost full page width
            available_width = page_size[0] - 40  # Account for minimal left/right margins

            # Define column structure with dynamic columns
            general_info_cols = ['S/N', 'EMP.ID', 'Name', 'Designation', 'J.Date']
            gross_salary = ['Gross Salary']  # Independent column
            attendance_cols = ['Work Days', 'Absent', 'Holidays', 'Late']
            attendance_cols_abbreviated = []
            for col in attendance_cols:
                wrapped_text = "<br/>".join(col.split(" "))  # wrap on spaces

                _style = ParagraphStyle(
                    'attendance_header',
                    fontSize=7,           # match your table header font size
                    leading=7,            # slightly > font size
                    fontName='Helvetica-Bold',
                    alignment=TA_CENTER,
                    wordWrap='CJK',       # enable wrapping
                )

                attendance_cols_abbreviated.append(Paragraph(wrapped_text, _style))

            total_number_style = ParagraphStyle(
                'total_number_style',
                fontSize=6,        # smaller font to fit narrow columns
                leading=6,
                fontName='Helvetica-Bold',
                alignment=TA_CENTER,
                wordWrap='CJK',    # allows wrapping if needed
            )
            # leave_cols is now dynamic
            benefit_cols = ['Benefits']
            gross_pay_cols = ['Gross Pay']
            absent_deduction_cols = ['Absent', 'Late', 'Other Att.']  # These are attendance deductions
            total_income_cols = ['Total Income']
            # Other Deductions run in this order: Adv, Loan, every dynamic deduction
            # type, then AIT as the final column before Adjustments/Total.
            leading_other_deduction_cols = ['Adv', 'Loan']
            trailing_other_deduction_cols = ['AIT']
            fixed_other_deduction_cols = leading_other_deduction_cols + trailing_other_deduction_cols
            # dynamic_deduction_cols is now dynamic
            adjust_total_cols = ['Adjustments', 'Total']
            final_cols = ['Net Wages', 'Remarks']

            header_wrap_style = ParagraphStyle(
                'header_wrap',
                fontSize=7,
                leading=7,
                fontName='Helvetica-Bold',
                alignment=TA_CENTER,
                wordWrap='CJK',
            )


            benefit_cols_wrapped = []
            for col in benefit_cols:
                wrapped_text = "<br/>".join(col.split(" "))
                benefit_cols_wrapped.append(Paragraph(wrapped_text, header_wrap_style))

            gross_pay_cols_wrapped = []
            for col in gross_pay_cols:
                wrapped_text = "<br/>".join(col.split(" "))
                gross_pay_cols_wrapped.append(Paragraph(wrapped_text, header_wrap_style))

            total_income_cols_wrapped = []
            for col in total_income_cols:
                wrapped_text = "<br/>".join(col.split(" "))
                total_income_cols_wrapped.append(Paragraph(wrapped_text, header_wrap_style))

            adjust_total_cols_wrapped = []
            for col in adjust_total_cols:
                wrapped_text = "<br/>".join(col.split(" "))
                adjust_total_cols_wrapped.append(Paragraph(wrapped_text, header_wrap_style))



            # Create header rows with dynamic columns
            header_row_1 = (
                ['General Information'] * len(general_info_cols) +
                [''] * len(gross_salary) +  # Independent column - no group header
                ['Attendance'] * len(attendance_cols) +
                ['Leave'] * len(leave_cols) +  # Dynamic leave columns
                [''] * len(benefit_cols) +
                [''] * len(gross_pay_cols) +
                ['Deductions'] * len(absent_deduction_cols) +
                [''] * len(total_income_cols) +
                ['Other Deductions'] * (len(fixed_other_deduction_cols) + len(dynamic_deduction_cols) + len(adjust_total_cols)) +
                [''] * len(final_cols)
            )

            header_row_2 = (
                general_info_cols +
                gross_salary +
                attendance_cols_abbreviated +
                leave_cols_abbreviated +  # Dynamic leave columns
                benefit_cols_wrapped +
                gross_pay_cols_wrapped +
                absent_deduction_cols +
                total_income_cols_wrapped +
                leading_other_deduction_cols +
                dynamic_deduction_cols_abbreviated +  # Dynamic deduction columns
                trailing_other_deduction_cols +       # AIT sits last
                adjust_total_cols_wrapped +
                final_cols
            )

            # Calculate optimal column widths with dynamic columns
            total_cols = len(header_row_2)

            # Define minimum and preferred widths for different column types
            width_config = {
            'S/N': {'min': 12, 'pref': 12},
            'EMP.ID': {'min': 30, 'pref': 35},
            'Name': {'min': 40, 'pref': 50},                   # Significantly reduced for wrapping
            'Designation': {'min': 35, 'pref': 45},
            'J.Date': {'min': 35, 'pref': 42},
            'Gross Salary': {'min': 35, 'pref': 40},
            'Work Days': {'min': 25, 'pref': 35},
            'Absent': {'min': 25, 'pref': 30},
            'Holidays': {'min': 25, 'pref': 35},
            'Late': {'min': 25, 'pref': 30},
            'Other Att.': {'min': 30, 'pref': 38},
            'Benefits': {'min': 45, 'pref': 60},               # Increased more for large totals
            'Gross Pay': {'min': 50, 'pref': 60},              # Increased more for large totals
            'Total Income': {'min': 50, 'pref': 65},
            'Adv': {'min': 25, 'pref': 30},
            'Loan': {'min': 25, 'pref': 30},
            'AIT':{'min':25,'pref':30},
            'Adjust': {'min': 25, 'pref': 30},
            'Total': {'min': 40, 'pref': 50},
            'Net Wages': {'min': 30, 'pref': 35},
            'Remarks': {'min': 35, 'pref': 35}
        }

            # Add default widths for dynamic columns
            default_leave_width = {'min': 10, 'pref': 12}
            default_deduction_width = {'min': 45, 'pref': 50}

            # Calculate column widths
            col_widths = []
            total_min_width = 0
            total_pref_width = 0

            for col in header_row_2:
                if col in width_config:
                    config = width_config[col]
                elif col in leave_cols:
                    config = default_leave_width
                elif col in dynamic_deduction_cols:
                    config = default_deduction_width
                else:
                    config = {'min': 20, 'pref': 25}

                col_widths.append(config)
                total_min_width += config['min']
                total_pref_width += config['pref']

            # Determine if we can use preferred widths or need to scale down
            if total_pref_width <= available_width:
                # Use preferred widths
                final_widths = [config['pref'] for config in col_widths]
            elif total_min_width <= available_width:
                # Scale between min and preferred based on available space
                scale_factor = (available_width - total_min_width) / (total_pref_width - total_min_width)
                final_widths = [
                    config['min'] + (config['pref'] - config['min']) * scale_factor
                    for config in col_widths
                ]
            else:
                # Use minimum widths and scale proportionally
                scale_factor = available_width / total_min_width
                final_widths = [config['min'] * scale_factor for config in col_widths]

            # Ensure final widths use the full available width
            current_total = sum(final_widths)
            if current_total < available_width:
                # Distribute extra space proportionally
                extra_space = available_width - current_total
                final_widths = [w + (w / current_total) * extra_space for w in final_widths]

            def build_employee_table(location_records):
                # Prepare table data with dynamic columns
                table_data = [header_row_1, header_row_2]

                # Initialize totals dictionary with dynamic columns
                totals = {
                    'gross_salary': 0,
                    'benefits': 0,
                    'gross_pay': 0,
                    'absent_deduction': 0,
                    'late_deduction': 0,
                    'other_attendance': 0,
                    'total_income': 0,
                    'adv': 0,
                    'loan': 0,
                    'ait':0,
                    'adjust': 0,
                    'total_deduction': 0,
                    'net_wages': 0
                }

                # Add dynamic deduction totals
                for deduction_type in dynamic_deduction_cols:
                    totals[f'dynamic_{deduction_type}'] = 0

                for idx, record_data in enumerate(location_records, 1):
                    employee_id = str(record_data.get('EMP.ID', ''))

                    employee_name_style = ParagraphStyle(
                        'EmployeeNameStyle',
                        fontSize=6,         # Match your table font size
                        leading=7,          # Slightly larger than font size for line spacing
                        fontName='Helvetica',
                        alignment=TA_LEFT,  # Keep left-aligned
                        wordWrap='CJK'      # Enables wrapping for long words
                    )

                    # Inside loop:
                    employee_text = str(record_data.get('Name', ''))
                    employee = Paragraph(employee_text, employee_name_style)

                    designation_style = ParagraphStyle(
                        'DesignationWrap',
                        fontSize=6,         # Match your table font size
                        leading=7,          # Slightly larger than font size for line spacing
                        fontName='Helvetica',
                        alignment=TA_LEFT,  # Keep left-aligned
                        wordWrap='CJK'      # Enables wrapping for long words
                    )

                    # Inside loop:
                    designation_text = str(record_data.get('Designation', ''))
                    designation = Paragraph(designation_text, designation_style)

                    joining_date_style = ParagraphStyle(
                        'JoiningDateStyle',
                        fontSize=6,
                        leading=7,
                        fontName='Helvetica-Oblique',  # Oblique is the italic variant
                        alignment=TA_CENTER,
                        wordWrap='CJK'
                    )

                    joining_date_text = str(record_data.get('J.Date', ''))[:10]  # Date format
                    joining_date = Paragraph(joining_date_text, joining_date_style)

                    # Add Gross Salary data
                    gross_salary_value = f"{record_data.get('Gross Salary', 0):,.0f}"

                    working_days = str(record_data.get('Work Days', 0))
                    absent_days = str(record_data.get('Absent Days', 0))
                    holidays = str(record_data.get('Holidays', 0))
                    late_days = str(record_data.get('Late Days', 0))

                    # Dynamic leave columns
                    leave_values = []
                    leave_types_data = record_data.get('Leave Types', {})
                    for leave_type in leave_cols:
                        leave_value = leave_types_data.get(leave_type, 0) if isinstance(leave_types_data, dict) else 0
                        leave_values.append(str(leave_value))

                    benefits = f"{record_data.get('Benefits', 0):,.0f}"
                    gross_pay = f"{record_data.get('Gross Pay', 0):,.0f}"

                    absent_deduction = f"{record_data.get('Absent', 0):,.0f}"
                    late_deduction = f"{record_data.get('Late', 0):,.0f}"
                    # Every other priced attendance rule, in one column - the header block
                    # is built from absent_deduction_cols, so it expects a value here.
                    other_attendance = f"{record_data.get('Other Att.', 0):,.0f}"

                    total_income = f"{record_data.get('Total Income', 0):,.0f}"

                    adv = f"{record_data.get('Adv', 0):,.0f}"
                    loan = f"{record_data.get('Loan', 0):,.0f}"
                    ait = f"{record_data.get('AIT', 0):,.0f}"

                    # Dynamic deduction columns
                    dynamic_deduction_values = []
                    for deduction_type in dynamic_deduction_cols:
                        deduction_value = record_data.get(deduction_type, 0)
                        dynamic_deduction_values.append(f"{deduction_value:,.0f}")
                        # Add to totals
                        totals[f'dynamic_{deduction_type}'] += float(deduction_value)

                    adjust = f"{record_data.get('Adjust', 0):,.0f}"
                    total_deduction = f"{record_data.get('Total', 0):,.0f}"

                    net_wages = f"{record_data.get('Net Wages', 0):,.0f}"
                    remarks_style = ParagraphStyle(
                        'RemarksWrap',
                        fontSize=6,
                        leading=7,
                        fontName='Helvetica',
                        alignment=TA_LEFT,
                        wordWrap='CJK'      # Wrap inside the cell instead of overflowing
                    )

                    # Paragraph parses markup, so escape &, < and > typed into remarks
                    remarks = Paragraph(html.escape(str(record_data.get('Remarks', '') or ''), quote=False), remarks_style)

                    # Build row data dynamically
                    row_data = [
                        str(idx), employee_id, employee, designation, joining_date,
                        gross_salary_value,  # Gross salary data
                        working_days, absent_days, holidays, late_days,
                    ]

                    # Add dynamic leave columns
                    row_data.extend(leave_values)

                    # Continue with remaining columns
                    row_data.extend([
                        benefits, gross_pay,
                        absent_deduction, late_deduction, other_attendance,
                        total_income,
                        adv, loan
                    ])

                    # Add dynamic deduction columns
                    row_data.extend(dynamic_deduction_values)

                    # AIT closes out the Other Deductions block
                    row_data.append(ait)

                    # Add final columns
                    row_data.extend([
                        adjust, total_deduction,
                        net_wages, remarks
                    ])

                    table_data.append(row_data)

                    # Update totals
                    totals['gross_salary'] += record_data.get('Gross Salary', 0)
                    totals['benefits'] += record_data.get('Benefits', 0)
                    totals['gross_pay'] += record_data.get('Gross Pay', 0)
                    totals['absent_deduction'] += record_data.get('Absent', 0)
                    totals['late_deduction'] += record_data.get('Late', 0)
                    totals['other_attendance'] += record_data.get('Other Att.', 0)
                    totals['total_income'] += record_data.get('Total Income', 0)
                    totals['adv'] += record_data.get('Adv', 0)
                    totals['loan'] += record_data.get('Loan', 0)
                    totals['ait'] += record_data.get('AIT',0)
                    totals['adjust'] += record_data.get('Adjust', 0)
                    totals['total_deduction'] += record_data.get('Total', 0)
                    totals['net_wages'] += record_data.get('Net Wages', 0)

                def wrap_total(value):
                    return Paragraph(f"{value:,.0f}", total_number_style)

                # Create total row with dynamic columns
                total_row = [
                    'TOTAL',  # S/N column
                    '',       # EMP.ID
                    '',       # Name
                    '',       # Designation
                    '',       # J.Date
                    wrap_total(totals['gross_salary']),     # Gross Salary
                    '',       # Work Days
                    '',       # Absent
                    '',       # Holidays
                    '',       # Late
                ]

                # Add empty cells for dynamic leave columns
                total_row.extend([''] * len(leave_cols))

                # Continue with benefit and gross pay totals
                total_row.extend([
                    wrap_total(totals['benefits']),
                    wrap_total(totals['gross_pay']),
                    wrap_total(totals['absent_deduction']),
                    wrap_total(totals['late_deduction']),
                    wrap_total(totals['other_attendance']),
                    wrap_total(totals['total_income']),
                    wrap_total(totals['adv']),
                    wrap_total(totals['loan']),
                ])

                # Add dynamic deduction totals
                for deduction_type in dynamic_deduction_cols:
                    total_row.append(wrap_total(totals[f'dynamic_{deduction_type}']))

                # AIT closes out the Other Deductions block
                total_row.append(wrap_total(totals['ait']))

                # Add final totals
                total_row.extend([
                    wrap_total(totals['adjust']),
                    wrap_total(totals['total_deduction']),
                    wrap_total(totals['net_wages']),
                    '',  # Remarks
                ])

                # Add the total row to table data
                table_data.append(total_row)

                # Create the main table
                main_table = Table(table_data, colWidths=final_widths, repeatRows=2)

                # Style the table
                table_style = [
                    # Header row 1 (group headers)
                    ('BACKGROUND', (0, 0), (-1, 0), colors.seagreen),
                    ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                    ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, 0), 8),
                    ('ALIGN', (0, 0), (-1, 0), 'CENTER'),

                    # Header row 2 (column headers)
                    ('BACKGROUND', (0, 1), (-1, 1), colors.lightgreen),
                    ('TEXTCOLOR', (0, 1), (-1, 1), colors.black),
                    ('FONTNAME', (0, 1), (-1, 1), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 1), (-1, 1), 7),
                    ('ALIGN', (0, 1), (-1, 1), 'CENTER'),

                    # Data rows
                    ('FONTNAME', (0, 2), (-1, -2), 'Helvetica'),  # Exclude total row
                    ('FONTSIZE', (0, 2), (-1, -2), 6),            # Exclude total row
                    ('ALIGN', (0, 2), (4, -2), 'LEFT'),           # General info columns left-aligned (exclude total)
                    ('ALIGN', (5, 2), (-1, -2), 'CENTER'),        # All other columns center-aligned (exclude total)

                    # Total row styling
                    ('BACKGROUND', (0, -1), (-1, -1), colors.lightblue),
                    ('TEXTCOLOR', (0, -1), (-1, -1), colors.black),
                    ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, -1), (-1, -1), 7),                   # Smaller font for totals to fit
                    ('ALIGN', (0, -1), (-1, -1), 'CENTER'),

                    ('SPAN', (0, -1), (4, -1)),

                    # Grid lines
                    ('GRID', (0, 0), (-1, -1), 0.25, colors.black),

                    # Padding - optimized for full width usage
                    ('TOPPADDING', (0, 0), (-1, -1), 2),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
                    ('LEFTPADDING', (0, 0), (-1, -1), 2),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 2),

                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ]

                # Add group header spans with dynamic columns
                col_idx = 0

                # General Information span
                if len(general_info_cols) > 1:
                    table_style.append(('SPAN', (col_idx, 0), (col_idx + len(general_info_cols) - 1, 0)))
                col_idx += len(general_info_cols)

                # Skip Gross Salary (independent column - no spanning)
                col_idx += len(gross_salary)

                # Attendance span
                if len(attendance_cols) > 1:
                    table_style.append(('SPAN', (col_idx, 0), (col_idx + len(attendance_cols) - 1, 0)))
                col_idx += len(attendance_cols)

                # Leave span (dynamic)
                if len(leave_cols) > 1:
                    table_style.append(('SPAN', (col_idx, 0), (col_idx + len(leave_cols) - 1, 0)))
                col_idx += len(leave_cols)

                # Skip Benefits and Gross Pay (independent columns)
                col_idx += len(benefit_cols) + len(gross_pay_cols)

                # Deductions span (attendance deductions)
                if len(absent_deduction_cols) > 1:
                    table_style.append(('SPAN', (col_idx, 0), (col_idx + len(absent_deduction_cols) - 1, 0)))
                col_idx += len(absent_deduction_cols)

                # Skip Total Income (independent column)
                col_idx += len(total_income_cols)

                # Other Deductions span (includes fixed + dynamic + adjust/total)
                other_deductions_span_length = len(fixed_other_deduction_cols) + len(dynamic_deduction_cols) + len(adjust_total_cols)
                if other_deductions_span_length > 1:
                    table_style.append(('SPAN', (col_idx, 0), (col_idx + other_deductions_span_length - 1, 0)))

                # Add alternating row colors for data rows only (exclude headers and total)
                for i in range(2, len(table_data) - 1):  # Exclude total row from alternating colors
                    if i % 2 == 0:
                        table_style.append(('BACKGROUND', (0, i), (-1, i), colors.Color(0.98, 0.98, 0.98)))

                main_table.setStyle(TableStyle(table_style))
                return main_table

            elements.append(PageBreak())
            for loc_idx, location_name in enumerate(location_names):
                location_records = [row for row in data if str(row.get('Location') or 'Unknown') == location_name]
                if not location_records:
                    continue
                if loc_idx > 0:
                    elements.append(PageBreak())
                elements.append(Paragraph(location_name, location_title_style))
                elements.append(Spacer(1, 6))
                elements.append(build_employee_table(location_records))

            def append_balance_table(source_key, title):
                """One appendix page per per-employee balance dict carried on the row.

                Built once and called twice. Two of these are needed now - what is carried
                out of this period, and what was already owed coming into it - and they
                differ only in which key they read and what they are called. The second
                exists because a debt the salary could not reach appeared on no page of this
                report at all.
                """
                headers = set()
                for record_data in data:
                    balances = record_data.get(source_key, {})
                    if isinstance(balances, dict):
                        headers.update(balances.keys())
                headers = sorted(headers)
                if not headers:
                    return

                elements.append(PageBreak())

                table_data = [[Paragraph(f'<b>{title}</b>',
                    ParagraphStyle('BalanceMainHeader', fontSize=12, alignment=TA_CENTER,
                                fontName='Helvetica-Bold', textColor=colors.white))]]

                sub_header_style = ParagraphStyle('BalanceSubHeader', fontSize=9,
                                                alignment=TA_CENTER, fontName='Helvetica-Bold',
                                                textColor=colors.black)
                sub_headers = [
                    Paragraph('S/N', sub_header_style),
                    Paragraph('Employee ID', sub_header_style),
                    Paragraph('Name', sub_header_style),
                    Paragraph('Designation', sub_header_style),
                    Paragraph('Joining Date', sub_header_style)
                ]
                for header in headers:
                    sub_headers.append(Paragraph(header, sub_header_style))
                table_data.append(sub_headers)

                totals = {header: 0 for header in headers}

                for idx, record_data in enumerate(data, 1):
                    balances = record_data.get(source_key, {}) or {}

                    # Only employees who actually carry one of these balances.
                    if not any(float(balances.get(header, 0) or 0) > 0 for header in headers):
                        continue

                    row_style = ParagraphStyle('BalanceData', fontSize=8, alignment=TA_CENTER)
                    row = [
                        Paragraph(str(idx), row_style),
                        Paragraph(str(record_data.get('EMP.ID', '')), row_style),
                        Paragraph(str(record_data.get('Name', '')), row_style),
                        Paragraph(str(record_data.get('Designation', '')), row_style),
                        Paragraph(str(record_data.get('J.Date', '')), row_style)
                    ]

                    for header in headers:
                        value = balances.get(header, 0)
                        totals[header] += float(value) if value else 0
                        row.append(Paragraph(
                            f"{float(value):,.2f}" if value else "0.00", row_style))

                    table_data.append(row)

                total_row_style = ParagraphStyle('BalanceTotal', fontSize=9,
                                                alignment=TA_CENTER, fontName='Helvetica-Bold')
                total_row = [
                    Paragraph('', total_row_style),
                    Paragraph('', total_row_style),
                    Paragraph('', total_row_style),
                    Paragraph('', total_row_style),
                    Paragraph('<b>Total:</b>', total_row_style)
                ]
                for header in headers:
                    total_row.append(Paragraph(f'<b>{totals[header]:,.2f}</b>', total_row_style))
                table_data.append(total_row)

                col_widths = [30, 80, 120, 100, 80] + [100] * len(headers)
                table = Table(table_data, colWidths=col_widths, repeatRows=2)

                table_styles = [
                    ('SPAN', (0, 0), (-1, 0)),
                    ('BACKGROUND', (0, 0), (-1, 0), colors.seagreen),
                    ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
                    ('BOTTOMPADDING', (0, 0), (-1, 0), 10),
                    ('TOPPADDING', (0, 0), (-1, 0), 10),

                    ('BACKGROUND', (0, 1), (-1, 1), colors.lightgreen),
                    ('BOTTOMPADDING', (0, 1), (-1, 1), 8),
                    ('TOPPADDING', (0, 1), (-1, 1), 8),

                    ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 5),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 5),

                    ('BACKGROUND', (0, -1), (-1, -1), colors.lightblue),
                    ('TOPPADDING', (0, -1), (-1, -1), 10),
                    ('BOTTOMPADDING', (0, -1), (-1, -1), 10),
                    ('LINEABOVE', (0, -1), (-1, -1), 2, colors.black),
                ]

                for i in range(2, len(table_data) - 1, 2):
                    table_styles.append(('BACKGROUND', (0, i), (-1, i), colors.HexColor('#f0f0f0')))

                table.setStyle(TableStyle(table_styles))

                elements.append(Spacer(1, 0.3*inch))
                elements.append(table)
                elements.append(PageBreak())

            append_balance_table(
                'Arrears Owed',
                'Outstanding Brought Forward from Earlier Periods',
            )
            append_balance_table(
                'Outstanding for Current Month',
                'Outstandings to be Adjusted Next Month',
            )

        try:
            doc.build(elements,canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, request=request, **kwargs))
        except Exception as e:
            import traceback
            traceback.print_exc()
            return None

        # Create response
        buffer.seek(0)
        response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.pdf"'
        response['Access-Control-Expose-Headers'] = 'Content-Disposition'

        return response
    
    @staticmethod
    def add_section_headers(worksheet, df_columns, start_col=1):
        from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
        from openpyxl.utils import get_column_letter
        
        general_info = ['S/N', 'EMP.ID', 'Location', 'Name', 'Designation', 'J.Date']
        gross_salary_section = ['Gross Salary']
        attendance = ['Work Days', 'Absent Days', 'Holidays', 'Late Days']
        leave_cols = [c for c in df_columns if 'Leave' in c and c not in ['Leave Types']]
        
        benefit_cols = [c for c in df_columns if c not in general_info + gross_salary_section + attendance + leave_cols + 
                        ['Location', 'Benefits', 'Gross Pay', 'Absent', 'Late', 'Total Income', 'Adv', 'Loan', 'AIT', 
                        'Adjust', 'Total', 'Net Wages', 'Remarks'] 
                        and not c.startswith('Outstanding')]
        
        benefits_gross_pay = ['Benefits', 'Gross Pay']
        deductions_standard = ['Absent', 'Late']
        total_income_section = ['Total Income']
        
        outstanding_cols = [c for c in df_columns if c.startswith('Outstanding') and c != 'Outstanding for Current Month']
        
        other_deductions = [c for c in df_columns if c not in general_info + gross_salary_section + attendance + 
                            leave_cols + benefit_cols + benefits_gross_pay + deductions_standard + total_income_section +
                            ['Adv', 'Loan', 'AIT', 'Adjust', 'Total', 'Net Wages', 'Remarks', 'Location','Outstanding Total'] and
                            not c.startswith('Outstanding')]
        
        other_deductions_full = ['Adv', 'Loan', 'AIT'] + other_deductions + ['Adjust', 'Total']
        net_wages_section = ['Net Wages']
        remarks_section = ['Remarks']
        
        sections = [
            ('General Information', general_info),
            ('', gross_salary_section),
            ('Attendance', attendance),
            ('Leave', leave_cols),
            ('', benefit_cols),
            ('', benefits_gross_pay),
            ('Deductions', deductions_standard),
            ('', total_income_section),
            ('Other Deductions', other_deductions_full),
            ('', net_wages_section),
            ('Outstanding For This Month', outstanding_cols),
            ('', remarks_section)
        ]
        
        worksheet.row_dimensions[1].height = 20
        
        section_fill = PatternFill(start_color='2E8B57', end_color='2E8B57', fill_type='solid')
        section_font = Font(bold=True, size=10,color='FFFFFFFF')
        section_alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        border = Border(left=Side(style='thin'), right=Side(style='thin'), top=Side(style='thin'), bottom=Side(style='thin'))
        
        col_idx = start_col
        for section_name, section_cols in sections:
            section_cols_in_df = [c for c in section_cols if c in df_columns]
            if not section_cols_in_df:
                continue
            
            start_col_letter = get_column_letter(col_idx)
            end_col_letter = get_column_letter(col_idx + len(section_cols_in_df) - 1)
            
            if len(section_cols_in_df) > 1 and section_name:
                worksheet.merge_cells(f'{start_col_letter}1:{end_col_letter}1')
            
            for c in range(col_idx, col_idx + len(section_cols_in_df)):
                cell = worksheet[f'{get_column_letter(c)}1']
                if c == col_idx and section_name:
                    cell.value = section_name
                cell.fill = section_fill
                cell.font = section_font
                cell.alignment = section_alignment
                cell.border = border
            
            col_idx += len(section_cols_in_df)

    @staticmethod
    def _export_pay_period_summary_pdf(request, filename_base, totals_data):
        """
        Pay-period-wide summary export: the same four matrix tables as the
        per-payroll-run summary page in `_export_pdf` (Particulars, Salary
        Payment, Salary Already Paid, Due Salary), but with an extra header
        row grouping location columns under their payroll run - since the
        same location can appear in more than one payroll run for a pay
        period. No signatories, no per-location employee detail tables.
        """
        from system_manager.utils.numbered_canvas import NumberedCanvas

        buffer = io.BytesIO()
        page_size = landscape(legal)

        doc = SimpleDocTemplate(
            buffer,
            pagesize=page_size,
            rightMargin=20,
            leftMargin=20,
            topMargin=10,
            bottomMargin=50
        )

        elements = []
        styles = getSampleStyleSheet()

        title_style = ParagraphStyle(
            'CustomTitle', parent=styles['Heading1'], fontSize=16, spaceAfter=0,
            alignment=TA_CENTER, textColor=colors.black, fontName='Helvetica-Bold'
        )
        section_header_style = ParagraphStyle(
            'SectionHeader', fontSize=13, leading=16, alignment=TA_CENTER,
            textColor=colors.black, fontName='Helvetica-Bold', spaceAfter=2
        )
        section_subheader_style = ParagraphStyle(
            'SectionSubHeader', fontSize=10, leading=12, alignment=TA_CENTER,
            textColor=colors.grey, fontName='Helvetica', spaceAfter=10
        )

        company = Company.objects.get(name=totals_data['company'])
        if company.logo and os.path.exists(company.logo.path):
            logo = Image(company.logo.path, width=150, height=150)
            logo.hAlign = 'LEFT'
        else:
            logo = Spacer(1, 60)

        title = Paragraph(f"{totals_data['company'].upper()}", title_style)
        nexora_logo = NumberedCanvas.get_nexora_logo(width=80, height=80)
        header_table = Table([[logo, title, nexora_logo]], colWidths=[90, doc.width - 180, 90])
        header_table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('ALIGN', (0, 0), (0, 0), 'LEFT'),
            ('ALIGN', (1, 0), (1, 0), 'CENTER'),
            ('ALIGN', (2, 0), (2, 0), 'RIGHT'),
            ('LEFTPADDING', (0, 0), (-1, -1), 0),
            ('RIGHTPADDING', (0, 0), (-1, -1), 0),
            ('TOPPADDING', (0, 0), (-1, -1), 0),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
        ]))
        elements.append(header_table)
        elements.append(Spacer(1, 6))

        month_label = totals_data.get('pay_period_month_year', '')
        runs = totals_data.get('runs') or []
        columns = [(run['id'], loc) for run in runs for loc in run['locations']]

        if columns:
            CASH_KEY = 'Cash Payment'
            loc_gross = totals_data.get('loc_gross', {})
            loc_net_payable = totals_data.get('loc_net_payable', {})
            loc_payment_breakdown = totals_data.get('loc_payment_breakdown', {})
            loc_paid_breakdown = totals_data.get('loc_paid_breakdown', {})
            loc_due_breakdown = totals_data.get('loc_due_breakdown', {})
            category_map = totals_data.get('location_wise_deduction_categories', {})

            stored_short_names = totals_data.get('payroll_location_short_names') or {}
            short_name_map = {
                loc: stored_short_names.get(loc) or PayrollRunExportUtils._shorten_location_name(loc)
                for _, loc in columns
            }

            # Deductions that get their own named row (mess fooding, etc.) - everything
            # that is not absent/late/advance/loan/tax.
            other_descs = set()
            for key_categories in category_map.values():
                other_descs.update((key_categories.get('other') or {}).keys())
            other_descs = sorted(other_descs)

            def category_value(category, key):
                return Decimal(str((category_map.get(key) or {}).get(category, 0) or 0))

            def other_deduction_value(desc, key):
                return Decimal(str(((category_map.get(key) or {}).get('other') or {}).get(desc, 0) or 0))

            def category_row(category, keys):
                return {key: category_value(category, key) for key in keys}

            def payment_keys_from(*breakdowns):
                keys = set()
                for breakdown in breakdowns:
                    for key_map in breakdown.values():
                        keys.update(key_map.keys())
                bank_keys = sorted(k for k in keys if k != CASH_KEY)
                return bank_keys + ([CASH_KEY] if CASH_KEY in keys else [])

            def payment_rows_from(breakdown, total_values, total_label):
                keys = payment_keys_from(breakdown)
                rows = [
                    (key, {col: breakdown.get(col, {}).get(key, Decimal('0.00')) for col in columns}, False, False)
                    for key in keys
                ]
                rows.append((total_label, total_values, True, False))
                return rows

            def build_matrix_table(rows, particulars_label='Particulars'):
                """rows: list of (label, values_by_column, is_total_row, is_text_row)"""
                header_style = ParagraphStyle(
                    'MatrixHeader', fontSize=7, leading=8, fontName='Helvetica-Bold',
                    alignment=TA_CENTER, textColor=colors.black, wordWrap='CJK'
                )
                label_style = ParagraphStyle(
                    'MatrixLabel', fontSize=7, leading=8, fontName='Helvetica-Bold', alignment=TA_LEFT
                )
                value_style = ParagraphStyle(
                    'MatrixValue', fontSize=7, leading=8, fontName='Helvetica', alignment=TA_CENTER
                )
                total_value_style = ParagraphStyle(
                    'MatrixTotalValue', fontSize=7, leading=8, fontName='Helvetica-Bold', alignment=TA_CENTER
                )

                header_row_1 = [Paragraph(particulars_label, header_style)]
                header_row_2 = ['']
                for run in runs:
                    header_row_1.append(Paragraph(run['name'], header_style))
                    header_row_1.extend([''] * (len(run['locations']) - 1))
                    header_row_2.extend([Paragraph(short_name_map[loc], header_style) for loc in run['locations']])
                header_row_1.append(Paragraph('Total', header_style))
                header_row_2.append('')

                table_data = [header_row_1, header_row_2]
                total_row_indices = []

                for row_idx, (label, values, is_total_row, is_text_row) in enumerate(rows, start=2):
                    v_style = total_value_style if is_total_row else value_style
                    row_cells = [Paragraph(label, label_style)]

                    if is_text_row:
                        for col in columns:
                            row_cells.append(Paragraph(str(values.get(col, '')), v_style))
                        row_cells.append(Paragraph(str(values.get('__total__', '')), v_style))
                    else:
                        row_total = Decimal('0.00')
                        for col in columns:
                            v = values.get(col, Decimal('0.00'))
                            row_total += v
                            row_cells.append(Paragraph(f"{v:,.0f}" if v else '-', v_style))
                        row_cells.append(Paragraph(f"{row_total:,.0f}" if row_total else '-', v_style))

                    table_data.append(row_cells)
                    if is_total_row:
                        total_row_indices.append(row_idx)

                particulars_width = 105
                available = doc.width - particulars_width
                per_col = available / (len(columns) + 1)
                col_widths = [particulars_width] + [per_col] * (len(columns) + 1)

                table = Table(table_data, colWidths=col_widths, repeatRows=2)
                table_style = [
                    ('SPAN', (0, 0), (0, 1)),
                    ('SPAN', (-1, 0), (-1, 1)),
                    ('BACKGROUND', (0, 0), (-1, 1), colors.HexColor('#D9D9D9')),
                    ('TEXTCOLOR', (0, 0), (-1, 1), colors.black),
                    ('GRID', (0, 0), (-1, -1), 0.4, colors.grey),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('TOPPADDING', (0, 0), (-1, -1), 3),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
                    ('LEFTPADDING', (0, 0), (-1, -1), 3),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 3),
                ]
                col_idx = 1
                for run in runs:
                    if len(run['locations']) > 1:
                        table_style.append(('SPAN', (col_idx, 0), (col_idx + len(run['locations']) - 1, 0)))
                    col_idx += len(run['locations'])
                for idx in total_row_indices:
                    table_style.append(('BACKGROUND', (0, idx), (-1, idx), colors.HexColor('#D9D9D9')))
                for i in range(2, len(table_data)):
                    if i % 2 == 0 and i not in total_row_indices:
                        table_style.append(('BACKGROUND', (0, i), (-1, i), colors.Color(0.97, 0.98, 0.97)))
                table.setStyle(TableStyle(table_style))
                return table

            elements.append(Paragraph("Summary of Salary", section_header_style))
            elements.append(Paragraph(f"Pay Period Summary for {totals_data.get('payroll_name', '')}", section_subheader_style))

            month_values = {col: month_label for col in columns}
            month_values['__total__'] = month_label

            absent_values = category_row('absent', columns)
            late_values = category_row('late', columns)
            total_income_values = {
                col: loc_gross.get(col, Decimal('0.00')) - absent_values.get(col, Decimal('0.00')) - late_values.get(col, Decimal('0.00'))
                for col in columns
            }

            summary_rows = [('Month', month_values, False, True)]
            summary_rows.append(('Monthly Salary', {col: loc_gross.get(col, Decimal('0.00')) for col in columns}, False, False))
            summary_rows.append(('Less: Absent Deduction', absent_values, False, False))
            summary_rows.append(('Less: Late Deduction', late_values, False, False))
            summary_rows.append(('Total Gross Salary', total_income_values, True, False))
            summary_rows.append(('Less: Advance', category_row('advance', columns), False, False))
            summary_rows.append(('Less: Loan', category_row('loan', columns), False, False))
            for desc in other_descs:
                summary_rows.append((f'Less: {desc}', {col: other_deduction_value(desc, col) for col in columns}, False, False))
            summary_rows.append(('Less: Tax', category_row('tax', columns), False, False))
            summary_rows.append(('Total Salary Payable', {col: loc_net_payable.get(col, Decimal('0.00')) for col in columns}, True, False))

            elements.append(build_matrix_table(summary_rows))
            elements.append(Spacer(1, 8))

            loc_net_payable_map = {col: loc_net_payable.get(col, Decimal('0.00')) for col in columns}
            elements.append(build_matrix_table(
                payment_rows_from(loc_payment_breakdown, loc_net_payable_map, 'Grand Total'),
                particulars_label='Salary Payment'
            ))
            elements.append(Spacer(1, 8))

            loc_total_paid = {
                col: sum(loc_paid_breakdown.get(col, {}).values(), Decimal('0.00'))
                for col in columns
            }
            elements.append(build_matrix_table(
                payment_rows_from(loc_paid_breakdown, loc_total_paid, 'Total Payment'),
                particulars_label='Salary Already Paid'
            ))
            elements.append(Spacer(1, 8))

            loc_total_due = {
                col: sum(loc_due_breakdown.get(col, {}).values(), Decimal('0.00'))
                for col in columns
            }
            elements.append(build_matrix_table(
                payment_rows_from(loc_due_breakdown, loc_total_due, 'Total Payment'),
                particulars_label='Due Salary'
            ))

        try:
            doc.build(elements, canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, request=request, **kwargs))
        except Exception:
            import traceback
            traceback.print_exc()
            return None

        buffer.seek(0)
        response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.pdf"'
        response['Access-Control-Expose-Headers'] = 'Content-Disposition'
        return response

    @staticmethod
    def _export_pay_period_summary_excel(filename_base, totals_data):
        """
        Pay-period-wide summary export as Excel, built directly with
        openpyxl (not pandas) to mirror the PDF matrix-table layout: a
        payroll-run header row spanning its location columns, a location
        row beneath it, then the same four summary tables as
        `_export_pay_period_summary_pdf`.
        """
        from openpyxl import Workbook

        wb = Workbook()
        ws = wb.active
        ws.title = 'Summary'

        runs = totals_data.get('runs') or []
        columns = [(run['id'], loc) for run in runs for loc in run['locations']]

        header_fill = PatternFill(start_color='D9D9D9', end_color='D9D9D9', fill_type='solid')
        total_fill = PatternFill(start_color='D9D9D9', end_color='D9D9D9', fill_type='solid')
        header_font = Font(bold=True, size=9)
        label_font = Font(bold=True, size=9)
        total_font = Font(bold=True, size=9)
        border = Border(left=Side(style='thin'), right=Side(style='thin'), top=Side(style='thin'), bottom=Side(style='thin'))
        center = Alignment(horizontal='center', vertical='center', wrap_text=True)
        left = Alignment(horizontal='left', vertical='center')

        stored_short_names = totals_data.get('payroll_location_short_names') or {}
        short_name_map = {
            loc: stored_short_names.get(loc) or PayrollRunExportUtils._shorten_location_name(loc)
            for _, loc in columns
        }

        row_cursor = [1]

        def write_title():
            cell = ws.cell(row=row_cursor[0], column=1, value=totals_data.get('company', ''))
            cell.font = Font(bold=True, size=13)
            row_cursor[0] += 1
            cell = ws.cell(row=row_cursor[0], column=1, value=f"Pay Period Summary - {totals_data.get('payroll_name', '')}")
            cell.font = Font(italic=True, size=10)
            row_cursor[0] += 2

        def write_table(rows, particulars_label, formulas=None):
            """
            rows: list of (label, values_by_column, is_total_row, is_text_row)
            formulas: optional {label: fn(col_letter, row_lookup) -> formula string}
                      for rows whose per-column cells should be Excel formulas
                      referencing earlier rows of this same table instead of a
                      static value. Returns {label: row_number} for this table.
            """
            formulas = formulas or {}
            if not columns:
                return {}

            header_row_1 = row_cursor[0]
            header_row_2 = row_cursor[0] + 1

            ws.merge_cells(start_row=header_row_1, start_column=1, end_row=header_row_2, end_column=1)
            c = ws.cell(row=header_row_1, column=1, value=particulars_label)
            c.font = header_font; c.fill = header_fill; c.alignment = center; c.border = border
            ws.cell(row=header_row_2, column=1).border = border
            ws.cell(row=header_row_2, column=1).fill = header_fill

            col_idx = 2
            for run in runs:
                span = len(run['locations'])
                if span > 1:
                    ws.merge_cells(start_row=header_row_1, start_column=col_idx, end_row=header_row_1, end_column=col_idx + span - 1)
                c = ws.cell(row=header_row_1, column=col_idx, value=run['name'])
                c.font = header_font; c.fill = header_fill; c.alignment = center; c.border = border
                for offset in range(span):
                    hc = ws.cell(row=header_row_1, column=col_idx + offset)
                    hc.border = border; hc.fill = header_fill
                    loc = run['locations'][offset]
                    lc = ws.cell(row=header_row_2, column=col_idx + offset, value=short_name_map[loc])
                    lc.font = header_font; lc.fill = header_fill; lc.alignment = center; lc.border = border
                col_idx += span

            total_col = col_idx
            ws.merge_cells(start_row=header_row_1, start_column=total_col, end_row=header_row_2, end_column=total_col)
            c = ws.cell(row=header_row_1, column=total_col, value='Total')
            c.font = header_font; c.fill = header_fill; c.alignment = center; c.border = border
            ws.cell(row=header_row_2, column=total_col).border = border
            ws.cell(row=header_row_2, column=total_col).fill = header_fill

            data_row = header_row_2 + 1
            row_lookup = {}
            for label, values, is_total_row, is_text_row in rows:
                lc = ws.cell(row=data_row, column=1, value=label)
                lc.font = label_font; lc.alignment = left; lc.border = border
                if is_total_row:
                    lc.fill = total_fill

                formula_fn = formulas.get(label) if not is_text_row else None
                col_idx = 2
                col_letters = []
                for col in columns:
                    col_letter = get_column_letter(col_idx)
                    col_letters.append(col_letter)
                    if formula_fn:
                        cell_value = formula_fn(col_letter, row_lookup)
                    else:
                        v = values.get(col, '' if is_text_row else Decimal('0.00'))
                        cell_value = str(v) if is_text_row else float(v)
                    vc = ws.cell(row=data_row, column=col_idx, value=cell_value)
                    vc.alignment = center; vc.border = border
                    if not is_text_row:
                        vc.number_format = '#,##0'
                    if is_total_row:
                        vc.fill = total_fill; vc.font = total_font
                    col_idx += 1

                if is_text_row:
                    tc = ws.cell(row=data_row, column=total_col, value='')
                else:
                    tc = ws.cell(
                        row=data_row, column=total_col,
                        value=f"=SUM({col_letters[0]}{data_row}:{col_letters[-1]}{data_row})"
                    )
                    tc.number_format = '#,##0'
                tc.alignment = center; tc.border = border
                if is_total_row:
                    tc.fill = total_fill; tc.font = total_font

                row_lookup[label] = data_row
                data_row += 1

            row_cursor[0] = data_row + 1
            return row_lookup

        write_title()

        CASH_KEY = 'Cash Payment'
        loc_gross = totals_data.get('loc_gross', {})
        loc_net_payable = totals_data.get('loc_net_payable', {})
        loc_payment_breakdown = totals_data.get('loc_payment_breakdown', {})
        loc_paid_breakdown = totals_data.get('loc_paid_breakdown', {})
        loc_due_breakdown = totals_data.get('loc_due_breakdown', {})
        category_map = totals_data.get('location_wise_deduction_categories', {})
        month_label = totals_data.get('pay_period_month_year', '')

        other_descs = set()
        for key_categories in category_map.values():
            other_descs.update((key_categories.get('other') or {}).keys())
        other_descs = sorted(other_descs)

        def category_value(category, key):
            return Decimal(str((category_map.get(key) or {}).get(category, 0) or 0))

        def other_deduction_value(desc, key):
            return Decimal(str(((category_map.get(key) or {}).get('other') or {}).get(desc, 0) or 0))

        def category_row(category, keys):
            return {key: category_value(category, key) for key in keys}

        def payment_keys_from(*breakdowns):
            keys = set()
            for breakdown in breakdowns:
                for key_map in breakdown.values():
                    keys.update(key_map.keys())
            bank_keys = sorted(k for k in keys if k != CASH_KEY)
            return bank_keys + ([CASH_KEY] if CASH_KEY in keys else [])

        def payment_rows_from(breakdown, total_values, total_label):
            keys = payment_keys_from(breakdown)
            rows = [
                (key, {col: breakdown.get(col, {}).get(key, Decimal('0.00')) for col in columns}, False, False)
                for key in keys
            ]
            rows.append((total_label, total_values, True, False))
            return rows, keys

        def sum_formula_builder(component_labels):
            def builder(col_letter, row_lookup):
                rows_present = [row_lookup[label] for label in component_labels if label in row_lookup]
                if not rows_present:
                    return 0
                return f"=SUM({col_letter}{min(rows_present)}:{col_letter}{max(rows_present)})"
            return builder

        month_values = {col: month_label for col in columns}
        absent_values = category_row('absent', columns)
        late_values = category_row('late', columns)

        summary_rows = [('Month', month_values, False, True)]
        summary_rows.append(('Monthly Salary', {col: loc_gross.get(col, Decimal('0.00')) for col in columns}, False, False))
        summary_rows.append(('Less: Absent Deduction', absent_values, False, False))
        summary_rows.append(('Less: Late Deduction', late_values, False, False))
        summary_rows.append(('Total Gross Salary', {}, True, False))
        summary_rows.append(('Less: Advance', category_row('advance', columns), False, False))
        summary_rows.append(('Less: Loan', category_row('loan', columns), False, False))
        for desc in other_descs:
            summary_rows.append((f'Less: {desc}', {col: other_deduction_value(desc, col) for col in columns}, False, False))
        summary_rows.append(('Less: Tax', category_row('tax', columns), False, False))
        summary_rows.append(('Total Salary Payable', {}, True, False))

        def total_income_formula(col_letter, row_lookup):
            return (
                f"={col_letter}{row_lookup['Monthly Salary']}"
                f"-{col_letter}{row_lookup['Less: Absent Deduction']}"
                f"-{col_letter}{row_lookup['Less: Late Deduction']}"
            )

        def total_payable_formula(col_letter, row_lookup):
            terms = [f"{col_letter}{row_lookup['Total Gross Salary']}"]
            for label in ['Less: Advance', 'Less: Loan'] + [f'Less: {desc}' for desc in other_descs] + ['Less: Tax']:
                terms.append(f"{col_letter}{row_lookup[label]}")
            return "=" + "-".join(terms)

        write_table(summary_rows, 'Particulars', formulas={
            'Total Gross Salary': total_income_formula,
            'Total Salary Payable': total_payable_formula,
        })

        loc_net_payable_map = {col: loc_net_payable.get(col, Decimal('0.00')) for col in columns}
        payment_rows, payment_keys = payment_rows_from(loc_payment_breakdown, loc_net_payable_map, 'Grand Total')
        write_table(payment_rows, 'Salary Payment', formulas={
            'Grand Total': sum_formula_builder(payment_keys),
        })

        loc_total_paid = {col: sum(loc_paid_breakdown.get(col, {}).values(), Decimal('0.00')) for col in columns}
        paid_rows, paid_keys = payment_rows_from(loc_paid_breakdown, loc_total_paid, 'Total Payment')
        write_table(paid_rows, 'Salary Already Paid', formulas={
            'Total Payment': sum_formula_builder(paid_keys),
        })

        loc_total_due = {col: sum(loc_due_breakdown.get(col, {}).values(), Decimal('0.00')) for col in columns}
        due_rows, due_keys = payment_rows_from(loc_due_breakdown, loc_total_due, 'Total Payment')
        write_table(due_rows, 'Due Salary', formulas={
            'Total Payment': sum_formula_builder(due_keys),
        })

        ws.column_dimensions['A'].width = 24
        for col_idx in range(2, len(columns) + 3):
            ws.column_dimensions[get_column_letter(col_idx)].width = 16

        response = HttpResponse(
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.xlsx"'
        wb.save(response)
        return response

    @staticmethod
    def _export_excel(excel_data,data, filename_base, totals_data=None, location_wise_summary=False):
        export_settings = totals_data.get('export_settings', {}) if totals_data else {}

        if location_wise_summary:
            return PayrollRunExportUtils._export_payroll_run_excel(excel_data, filename_base, totals_data or {})

        exclude_fields = []
        if not export_settings.get('include_overtime', True):
            exclude_fields.extend(['Overtime Hours', 'Overtime Amount Dictionary'])
        else:
            exclude_fields.append('Overtime Amount Dictionary')
        
        if not export_settings.get('tax_calculation_enabled', True):
            exclude_fields.append('Tax Deduction Dictionary')
        else:
            exclude_fields.append('Tax Deduction Dictionary')
        
        df = pd.json_normalize(excel_data)
        df.rename(columns=lambda x: x.replace("Leave Types.", ""), inplace=True)

        df.rename(columns=lambda x: x.replace("Outstanding to be Adjusted Next Month.", ""), inplace=True)

        # `Arrears Owed` arrives as a dict and json_normalize has flattened it into
        # "Arrears Owed.<key>" columns. Renamed to the shared prefix so the placement below
        # and every other export agree on one name; without being placed explicitly these
        # would fall through to benefit_cols and print under Benefits.
        df.rename(
            columns=lambda x: x.replace('Arrears Owed.', outstanding_recovery.ARREARS_OWED_PREFIX),
            inplace=True,
        )

        base_order = [
            'S/N', 'EMP.ID', 'Location', 'Name', 'Designation', 'J.Date',
            'Gross Salary', 'Work Days', 'Absent Days', 'Holidays', 'Late Days'
        ]

        all_columns = df.columns.tolist()

        leave_cols = [c for c in all_columns if c in ['Annual Leave', 'Casual Leave', 'Sick Leave'] or 
              ('Leave' in c and c not in base_order and c not in ['Leave Types'])]
        
        outstanding_cols = [c for c in all_columns if c.startswith('Outstanding') and 'Outstanding for Current Month' not in c]

        owed_cols = sorted(c for c in all_columns
                           if c.startswith(outstanding_recovery.ARREARS_OWED_PREFIX))
        
        if outstanding_cols:
            df['Outstanding Total'] = df[outstanding_cols].sum(axis=1)
            outstanding_cols_with_total = outstanding_cols + ['Outstanding Total']
        else:
            outstanding_cols_with_total = outstanding_cols
        
        exclude_from_benefits = base_order + leave_cols + owed_cols + [
            'Benefits', 'Gross Pay', 'Absent', 'Late', 'Other Att.', 'Total Income',
            'Adv', 'Loan', 'AIT', 'Adjust', 'Total', 'Net Wages', 'Remarks',
            'Payment Method', 'Bank Name', 'Account Number', 'Leave Types'
        ]
        benefit_cols = [c for c in all_columns if c not in exclude_from_benefits and 
                        not c.startswith('Outstanding')]
        
        standard_fields = base_order + leave_cols + benefit_cols + owed_cols + [
            'Benefits', 'Gross Pay', 'Absent', 'Late', 'Other Att.', 'Total Income',
            'Adv', 'Loan', 'AIT', 'Adjust', 'Total', 'Net Wages', 'Remarks',
            'Payment Method', 'Bank Name', 'Account Number', 'Leave Types'
        ]
        deduction_cols = [c for c in all_columns if c not in standard_fields and not c.startswith('Outstanding')]

        desired_order = (
            base_order[:11] +
            leave_cols +
            benefit_cols +
            ['Benefits', 'Gross Pay', 'Absent', 'Late', 'Other Att.', 'Total Income'] +
            # Owed coming in, between Total Income and the deductions - a balance, so it sits
            # outside the block that makes up Total.
            owed_cols +
            ['Adv', 'Loan', 'AIT'] +
            deduction_cols +
            ['Adjust', 'Total', 'Net Wages'] +
            outstanding_cols_with_total
        )

        if 'Remarks' in all_columns:
            desired_order.append('Remarks')

        df = df.reindex(columns=[c for c in desired_order if c in df.columns])

        for col in df.columns:
            try:
                df[col] = pd.to_numeric(df[col])
            except (ValueError, TypeError):
                pass
        
        response = HttpResponse(
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.xlsx"'
        with pd.ExcelWriter(response, engine='openpyxl') as writer:
            
            # Original single sheet logic remains the same
            df.to_excel(writer, sheet_name='Payroll Data', index=False)
            workbook = writer.book
            worksheet = writer.sheets['Payroll Data']

            for col_idx, col_name in enumerate(df.columns, start=1):
                if df[col_name].dtype in ['int64', 'float64']:
                    column_letter = get_column_letter(col_idx)
                    number_format = '#,##0.00' if col_name != 'S/N' else '#,##0'
                    for row_idx in range(3, len(df) + 3):
                        cell = worksheet[f'{column_letter}{row_idx}']
                        cell.number_format = number_format
            
            header_fill = PatternFill(start_color='00B050', end_color='00B050', fill_type='solid')
            header_font = Font(color='FFFFFF', bold=True)
            
            for cell in worksheet[1]:
                cell.fill = header_fill
                cell.font = header_font
            
            if totals_data:
                start_row = len(df) + 3
                
                worksheet[f'A{start_row}'] = 'SUMMARY TOTALS'
                worksheet[f'A{start_row}'].font = Font(bold=True, size=12)
                start_row += 1
                
                totals_data_rows = [
                    ('Total Employees:', totals_data['total_employees']),
                    ('Total Allowances', totals_data['total_allowances']),
                    ('Total Gross Salary:', totals_data['total_gross_salary']),
                    ('Total Deductions:', totals_data['total_deductions']),
                    ('Total Net Payable Salary:', totals_data['total_net_salary']),
                ]

                if export_settings.get('tax_calculation_enabled', True):
                    totals_data_rows.append(('Total Tax Deductions:', totals_data['total_tax_deductions']))
                
                if export_settings.get('include_overtime', True):
                    totals_data_rows.extend([
                        ('Total Overtime Hours:', PayrollRunExportUtils.format_hours_minutes(totals_data['total_overtime_hours'])),
                        ('Total Overtime Amount:', totals_data['total_overtime_amount']),
                    ])
                
                for label, value in totals_data_rows:
                    worksheet[f'A{start_row}'] = label
                    worksheet[f'B{start_row}'] = value
                    worksheet[f'A{start_row}'].font = Font(bold=True)
                    start_row += 1
                
                if totals_data.get('deduction_totals'):
                    start_row += 1
                    worksheet[f'A{start_row}'] = 'DEDUCTION TYPE TOTALS'
                    worksheet[f'A{start_row}'].font = Font(bold=True, size=12)
                    start_row += 1
                    
                    for deduction_type, amount in totals_data['deduction_totals'].items():
                        worksheet[f'A{start_row}'] = f'{deduction_type}:'
                        worksheet[f'B{start_row}'] = amount
                        worksheet[f'A{start_row}'].font = Font(bold=True)
                        start_row += 1
            
            # Auto-adjust column widths
            for col_idx in range(1, worksheet.max_column + 1):
                max_length = 0
                column_letter = get_column_letter(col_idx)
                for row in worksheet.iter_rows(min_col=col_idx, max_col=col_idx):
                    for cell in row:
                        if not isinstance(cell, MergedCell) and cell.value is not None:
                            try:
                                if len(str(cell.value)) > max_length:
                                    max_length = len(str(cell.value))
                            except:
                                pass
                adjusted_width = min(max_length + 2, 50)
                worksheet.column_dimensions[column_letter].width = adjusted_width
        
        return response

    @staticmethod
    def _export_payroll_run_excel(excel_data, filename_base, totals_data):
        """
        Payroll-run Excel export mirroring `_export_pdf`'s layout: a
        'Summary' sheet holding the same location-wise matrix tables as the
        PDF's summary page (no signatories), followed by one sheet per
        location holding the same employee-detail table as the PDF's
        per-location pages. Computed cells (Gross Pay, Total Income, Total,
        Net Wages and every row/column total) are Excel formulas, so editing
        a source figure recalculates everything that depends on it.
        """
        from openpyxl import Workbook
        from collections import defaultdict, OrderedDict

        wb = Workbook()
        ws_summary = wb.active
        ws_summary.title = 'Summary'

        header_fill = PatternFill(start_color='00B050', end_color='00B050', fill_type='solid')
        header_font = Font(color='FFFFFF', bold=True, size=9)
        group_fill = PatternFill(start_color='2E8B57', end_color='2E8B57', fill_type='solid')
        group_font = Font(color='FFFFFF', bold=True, size=9)
        col_fill = PatternFill(start_color='90EE90', end_color='90EE90', fill_type='solid')
        col_font = Font(color='000000', bold=True, size=8)
        total_fill = PatternFill(start_color='ADD8E6', end_color='ADD8E6', fill_type='solid')
        total_font = Font(bold=True, size=8)
        border = Border(left=Side(style='thin'), right=Side(style='thin'), top=Side(style='thin'), bottom=Side(style='thin'))
        center = Alignment(horizontal='center', vertical='center', wrap_text=True)
        left = Alignment(horizontal='left', vertical='center', wrap_text=True)

        # ---- Location order & short names (mirrors _export_pdf) ----
        data_locations = sorted({str(row.get('Location') or 'Unknown') for row in excel_data})
        payroll_locations = totals_data.get('payroll_locations') or []
        if payroll_locations:
            location_names = [loc for loc in payroll_locations if loc in data_locations]
            for loc in data_locations:
                if loc not in location_names:
                    location_names.append(loc)
        else:
            location_names = data_locations

        stored_short_names = totals_data.get('payroll_location_short_names') or {}
        used_short_names = {}
        short_name_map = {}
        for loc in location_names:
            short = stored_short_names.get(loc) or PayrollRunExportUtils._shorten_location_name(loc)
            if short in used_short_names:
                used_short_names[short] += 1
                short = f"{short}{used_short_names[short]}"
            else:
                used_short_names[short] = 1
            short_name_map[loc] = short

        # ---- Per-location aggregates (mirrors _export_pdf) ----
        CASH_KEY = 'Cash Payment'
        loc_gross = defaultdict(lambda: Decimal('0.00'))
        loc_net_payable = defaultdict(lambda: Decimal('0.00'))
        loc_payment_breakdown = defaultdict(lambda: defaultdict(lambda: Decimal('0.00')))
        loc_paid_breakdown = defaultdict(lambda: defaultdict(lambda: Decimal('0.00')))
        loc_due_breakdown = defaultdict(lambda: defaultdict(lambda: Decimal('0.00')))

        for record_data in excel_data:
            loc = str(record_data.get('Location') or 'Unknown')
            gross = Decimal(str(record_data.get('Gross Pay', 0) or 0))
            net = Decimal(str(record_data.get('Net Wages', 0) or 0))
            is_bank = record_data.get('Payment Method') == 'BANK'
            is_paid = record_data.get('Is Paid') == 'Yes'

            if is_bank:
                bank_name = str(record_data.get('Bank Name') or '').strip()
                payment_key = bank_name if bank_name and bank_name not in ('Not Available', '-', 'Cash') else CASH_KEY
            else:
                payment_key = CASH_KEY

            loc_gross[loc] += gross
            loc_net_payable[loc] += net
            loc_payment_breakdown[loc][payment_key] += net

            if is_paid:
                loc_paid_breakdown[loc][payment_key] += net
            else:
                loc_due_breakdown[loc][payment_key] += net

        category_map = totals_data.get('location_wise_deduction_categories', {}) or {}
        other_descs = set()
        for loc_categories in category_map.values():
            other_descs.update((loc_categories.get('other') or {}).keys())
        other_descs = sorted(other_descs)

        def category_value(category, loc):
            return Decimal(str((category_map.get(loc) or {}).get(category, 0) or 0))

        def other_deduction_value(desc, loc):
            return Decimal(str(((category_map.get(loc) or {}).get('other') or {}).get(desc, 0) or 0))

        def category_row(category):
            return {loc: category_value(category, loc) for loc in location_names}

        def payment_keys_from(*breakdowns):
            keys = set()
            for breakdown in breakdowns:
                for loc_map in breakdown.values():
                    keys.update(loc_map.keys())
            bank_keys = sorted(k for k in keys if k != CASH_KEY)
            return bank_keys + ([CASH_KEY] if CASH_KEY in keys else [])

        def payment_rows_from(breakdown, total_values, total_label):
            keys = payment_keys_from(breakdown)
            rows = [
                (key, {loc: breakdown.get(loc, {}).get(key, Decimal('0.00')) for loc in location_names}, False, False)
                for key in keys
            ]
            rows.append((total_label, total_values, True, False))
            return rows, keys

        def sum_formula_builder(component_labels):
            def builder(col_letter, row_lookup):
                rows_present = [row_lookup[label] for label in component_labels if label in row_lookup]
                if not rows_present:
                    return 0
                return f"=SUM({col_letter}{min(rows_present)}:{col_letter}{max(rows_present)})"
            return builder

        # ---- Header row: company logo (left) | company name (center) | Nexora logo (right) ----
        from openpyxl.drawing.image import Image as XLImage

        total_col_count = max(len(location_names) + 2, 3)
        last_header_col_letter = get_column_letter(total_col_count)

        ws_summary.row_dimensions[1].height = 46

        title_col_start = 2
        title_col_end = max(title_col_start, total_col_count - 1)
        if title_col_end > title_col_start:
            ws_summary.merge_cells(start_row=1, start_column=title_col_start, end_row=1, end_column=title_col_end)
        title_cell = ws_summary.cell(row=1, column=title_col_start, value=(totals_data.get('company', '') or '').upper())
        title_cell.font = Font(bold=True, size=14)
        title_cell.alignment = center

        company_name = totals_data.get('company')
        company_obj = Company.objects.filter(name=company_name).first() if company_name else None
        if company_obj and company_obj.logo and os.path.exists(company_obj.logo.path):
            try:
                logo_img = XLImage(company_obj.logo.path)
                logo_img.width = 55
                logo_img.height = 55
                ws_summary.add_image(logo_img, 'A1')
            except Exception:
                pass

        nexora_logo_path = os.path.join(
            settings.STATIC_ROOT or settings.STATICFILES_DIRS[0], 'images', 'nexora.png'
        )
        if os.path.exists(nexora_logo_path):
            try:
                nexora_img = XLImage(nexora_logo_path)
                nexora_img.width = 35
                nexora_img.height = 35
                ws_summary.add_image(nexora_img, f'{last_header_col_letter}1')
            except Exception:
                pass

        row_cursor = [3]

        run_location_shorts = [
            short_name_map.get(loc) or PayrollRunExportUtils._shorten_location_name(loc)
            for loc in (payroll_locations or location_names)
        ]
        locations_label = ', '.join(run_location_shorts) if run_location_shorts else 'All Locations'
        subtitle_cell = ws_summary.cell(
            row=row_cursor[0], column=1,
            value=f"Summary of Salary - {locations_label} for {totals_data.get('payroll_name', '')}"
        )
        subtitle_cell.font = Font(italic=True, size=10)
        row_cursor[0] += 2

        def write_matrix_table(rows, particulars_label, formulas=None):
            formulas = formulas or {}
            if not location_names:
                return {}

            header_row = row_cursor[0]
            c = ws_summary.cell(row=header_row, column=1, value=particulars_label)
            c.font = header_font; c.fill = header_fill; c.alignment = center; c.border = border

            col_idx = 2
            for loc in location_names:
                c = ws_summary.cell(row=header_row, column=col_idx, value=short_name_map[loc])
                c.font = header_font; c.fill = header_fill; c.alignment = center; c.border = border
                col_idx += 1
            total_col = col_idx
            c = ws_summary.cell(row=header_row, column=total_col, value='Total')
            c.font = header_font; c.fill = header_fill; c.alignment = center; c.border = border

            data_row = header_row + 1
            row_lookup = {}
            for label, values, is_total_row, is_text_row in rows:
                lc = ws_summary.cell(row=data_row, column=1, value=label)
                lc.font = Font(bold=True, size=9); lc.alignment = left; lc.border = border
                if is_total_row:
                    lc.fill = total_fill

                formula_fn = formulas.get(label) if not is_text_row else None
                col_idx = 2
                col_letters = []
                for loc in location_names:
                    col_letter = get_column_letter(col_idx)
                    col_letters.append(col_letter)
                    if formula_fn:
                        cell_value = formula_fn(col_letter, row_lookup)
                    else:
                        v = values.get(loc, '' if is_text_row else Decimal('0.00'))
                        cell_value = str(v) if is_text_row else float(v)
                    vc = ws_summary.cell(row=data_row, column=col_idx, value=cell_value)
                    vc.alignment = center; vc.border = border
                    if not is_text_row:
                        vc.number_format = '#,##0'
                    if is_total_row:
                        vc.fill = total_fill; vc.font = total_font
                    col_idx += 1

                if is_text_row:
                    tc = ws_summary.cell(row=data_row, column=total_col, value='')
                else:
                    tc = ws_summary.cell(
                        row=data_row, column=total_col,
                        value=f"=SUM({col_letters[0]}{data_row}:{col_letters[-1]}{data_row})"
                    )
                    tc.number_format = '#,##0'
                tc.alignment = center; tc.border = border
                if is_total_row:
                    tc.fill = total_fill; tc.font = total_font

                row_lookup[label] = data_row
                data_row += 1

            row_cursor[0] = data_row + 1
            return row_lookup

        month_label = totals_data.get('pay_period_month_year', '')
        month_values = {loc: month_label for loc in location_names}
        absent_values = category_row('absent')
        late_values = category_row('late')

        summary_rows = [('Month', month_values, False, True)]
        summary_rows.append(('Monthly Salary', dict(loc_gross), False, False))
        summary_rows.append(('Less: Absent Deduction', absent_values, False, False))
        summary_rows.append(('Less: Late Deduction', late_values, False, False))
        summary_rows.append(('Total Gross Salary', {}, True, False))
        summary_rows.append(('Less: Advance', category_row('advance'), False, False))
        summary_rows.append(('Less: Loan', category_row('loan'), False, False))
        for desc in other_descs:
            summary_rows.append((f'Less: {desc}', {loc: other_deduction_value(desc, loc) for loc in location_names}, False, False))
        summary_rows.append(('Less: Tax', category_row('tax'), False, False))
        summary_rows.append(('Total Salary Payable', {}, True, False))

        def total_gross_formula(col_letter, row_lookup):
            return (
                f"={col_letter}{row_lookup['Monthly Salary']}"
                f"-{col_letter}{row_lookup['Less: Absent Deduction']}"
                f"-{col_letter}{row_lookup['Less: Late Deduction']}"
            )

        def total_payable_formula(col_letter, row_lookup):
            terms = [f"{col_letter}{row_lookup['Total Gross Salary']}"]
            for label in ['Less: Advance', 'Less: Loan'] + [f'Less: {desc}' for desc in other_descs] + ['Less: Tax']:
                terms.append(f"{col_letter}{row_lookup[label]}")
            return "=" + "-".join(terms)

        write_matrix_table(summary_rows, 'Particulars', formulas={
            'Total Gross Salary': total_gross_formula,
            'Total Salary Payable': total_payable_formula,
        })

        loc_net_payable_map = {loc: loc_net_payable.get(loc, Decimal('0.00')) for loc in location_names}
        payment_rows, payment_keys = payment_rows_from(loc_payment_breakdown, loc_net_payable_map, 'Grand Total')
        write_matrix_table(payment_rows, 'Salary Payment', formulas={
            'Grand Total': sum_formula_builder(payment_keys),
        })

        loc_total_paid = {loc: sum(loc_paid_breakdown.get(loc, {}).values(), Decimal('0.00')) for loc in location_names}
        paid_rows, paid_keys = payment_rows_from(loc_paid_breakdown, loc_total_paid, 'Total Payment')
        write_matrix_table(paid_rows, 'Salary Already Paid', formulas={
            'Total Payment': sum_formula_builder(paid_keys),
        })

        loc_total_due = {loc: sum(loc_due_breakdown.get(loc, {}).values(), Decimal('0.00')) for loc in location_names}
        due_rows, due_keys = payment_rows_from(loc_due_breakdown, loc_total_due, 'Total Payment')
        write_matrix_table(due_rows, 'Due Salary', formulas={
            'Total Payment': sum_formula_builder(due_keys),
        })

        ws_summary.column_dimensions['A'].width = 26
        for col_idx in range(2, len(location_names) + 3):
            ws_summary.column_dimensions[get_column_letter(col_idx)].width = 16
        ws_summary.freeze_panes = 'B4'

        # ================= Per-location employee-detail sheets =================
        # Dynamic leave/deduction columns computed once across all locations so
        # every location sheet keeps the same column structure (mirrors _export_pdf).
        pdf_exclude_fields = {
            'EMP.ID', 'Name', 'Loc', 'Designation', 'J.Date', 'Gross Salary', 'Work Days',
            'Absent', 'Holidays', 'Late', 'Leave Types', 'Benefits', 'Gross Pay',
            'Total Income', 'Adv', 'Loan', 'Adjust', 'Total', 'Net Wages', 'Remarks',
            'Absent Days', 'Late Days', 'AIT', 'S/N',
            # Attendance, netted off into Total Income - not a deduction column.
            'Other Att.',
            # A dict, so the isinstance test below already skips it. Named anyway, because
            # the day it becomes a number it must not turn into a deduction column.
            'Arrears Owed',
        }
        all_leave_types = set()
        all_deduction_types = set()
        for record_data in excel_data:
            leave_types_data = record_data.get('Leave Types', {})
            if isinstance(leave_types_data, dict):
                all_leave_types.update(leave_types_data.keys())
            for key, value in record_data.items():
                if key not in pdf_exclude_fields and isinstance(value, (int, float, Decimal)):
                    if key not in ['Gross Salary', 'Benefits', 'Gross Pay', 'Total Income', 'Net Wages']:
                        all_deduction_types.add(key)

        leave_cols = sorted(all_leave_types)
        dynamic_deduction_cols = sorted(all_deduction_types)

        general_info_cols = ['S/N', 'EMP.ID', 'Name', 'Designation', 'J.Date']
        gross_salary_cols = ['Gross Salary']
        attendance_cols = ['Work Days', 'Absent Days', 'Holidays', 'Late Days']
        benefit_cols = ['Benefits']
        gross_pay_cols = ['Gross Pay']
        absent_deduction_cols = ['Absent', 'Late', 'Other Att.']
        total_income_cols = ['Total Income']
        leading_other_deduction_cols = ['Adv', 'Loan']
        trailing_other_deduction_cols = ['AIT']
        fixed_other_deduction_cols = leading_other_deduction_cols + trailing_other_deduction_cols
        adjust_total_cols = ['Adjust', 'Total']
        final_cols = ['Net Wages', 'Remarks']

        header_row_1 = (
            ['General Information'] * len(general_info_cols) +
            [''] * len(gross_salary_cols) +
            ['Attendance'] * len(attendance_cols) +
            ['Leave'] * len(leave_cols) +
            [''] * len(benefit_cols) +
            [''] * len(gross_pay_cols) +
            ['Deductions'] * len(absent_deduction_cols) +
            [''] * len(total_income_cols) +
            ['Other Deductions'] * (len(fixed_other_deduction_cols) + len(dynamic_deduction_cols) + len(adjust_total_cols)) +
            [''] * len(final_cols)
        )
        header_row_2 = (
            general_info_cols + gross_salary_cols + attendance_cols + leave_cols + benefit_cols + gross_pay_cols +
            absent_deduction_cols + total_income_cols + leading_other_deduction_cols + dynamic_deduction_cols +
            trailing_other_deduction_cols + adjust_total_cols + final_cols
        )
        n_cols = len(header_row_2)
        col_index = {name: i + 1 for i, name in enumerate(header_row_2)}
        col_letter = {name: get_column_letter(i) for name, i in col_index.items()}

        sum_cols = (
            gross_salary_cols + benefit_cols + gross_pay_cols + absent_deduction_cols + total_income_cols +
            leading_other_deduction_cols + dynamic_deduction_cols + trailing_other_deduction_cols +
            ['Adjust', 'Total', 'Net Wages']
        )
        currency_cols = set(sum_cols) | set(leave_cols)

        def write_location_sheet(ws, records):
            # Row 1: merged group headers
            idx = 0
            while idx < n_cols:
                label = header_row_1[idx]
                span_end = idx
                while span_end + 1 < n_cols and header_row_1[span_end + 1] == label:
                    span_end += 1
                c = ws.cell(row=1, column=idx + 1, value=label if label else None)
                c.fill = group_fill; c.font = group_font; c.alignment = center; c.border = border
                for k in range(idx + 1, span_end + 1):
                    cc = ws.cell(row=1, column=k + 1)
                    cc.fill = group_fill; cc.border = border
                if span_end > idx:
                    ws.merge_cells(start_row=1, start_column=idx + 1, end_row=1, end_column=span_end + 1)
                idx = span_end + 1

            # Row 2: real column headers (the autofilter header row)
            for name in header_row_2:
                c = ws.cell(row=2, column=col_index[name], value=name)
                c.fill = col_fill; c.font = col_font; c.alignment = center; c.border = border

            data_start_row = 3
            row_num = data_start_row
            for s_n_idx, record_data in enumerate(records, start=1):
                leave_types_data = record_data.get('Leave Types', {}) or {}
                row_values = {
                    'S/N': s_n_idx,
                    'EMP.ID': record_data.get('EMP.ID', ''),
                    'Name': record_data.get('Name', ''),
                    'Designation': record_data.get('Designation', ''),
                    'J.Date': str(record_data.get('J.Date', ''))[:10],
                    'Gross Salary': float(record_data.get('Gross Salary', 0) or 0),
                    'Work Days': record_data.get('Work Days', 0) or 0,
                    'Absent Days': record_data.get('Absent Days', 0) or 0,
                    'Holidays': record_data.get('Holidays', 0) or 0,
                    'Late Days': record_data.get('Late Days', 0) or 0,
                    'Benefits': float(record_data.get('Benefits', 0) or 0),
                    'Absent': float(record_data.get('Absent', 0) or 0),
                    'Late': float(record_data.get('Late', 0) or 0),
                    'Adv': float(record_data.get('Adv', 0) or 0),
                    'Loan': float(record_data.get('Loan', 0) or 0),
                    'AIT': float(record_data.get('AIT', 0) or 0),
                    'Adjust': float(record_data.get('Adjust', 0) or 0),
                    'Other Att.': float(record_data.get('Other Att.', 0) or 0),
                    'Remarks': record_data.get('Remarks', '') or '',
                }
                for leave_type in leave_cols:
                    row_values[leave_type] = leave_types_data.get(leave_type, 0) if isinstance(leave_types_data, dict) else 0
                for deduction_type in dynamic_deduction_cols:
                    row_values[deduction_type] = float(record_data.get(deduction_type, 0) or 0)

                # Earned pay rows (see `_earned_basis` in the run export): Gross Pay is rate x
                # paid days, not Gross Salary + Benefits, and Absent is display-only, so it is
                # left out of the Total Income subtraction - Late and Other Att. only.
                earned_row = bool(record_data.get('_earned_basis'))
                for name in header_row_2:
                    if name == 'Gross Pay' and earned_row:
                        value = float(record_data.get('Gross Pay', 0) or 0)
                    elif name == 'Gross Pay':
                        value = f"={col_letter['Gross Salary']}{row_num}+{col_letter['Benefits']}{row_num}"
                    elif name == 'Total Income' and earned_row:
                        value = (
                            f"=MAX(0,{col_letter['Gross Pay']}{row_num}"
                            f"-SUM({col_letter[absent_deduction_cols[1]]}{row_num}:"
                            f"{col_letter[absent_deduction_cols[-1]]}{row_num}))"
                        )
                    elif name == 'Total Income':
                        # The whole attendance block, as a range rather than two named
                        # columns. Naming Absent and Late individually meant any other
                        # priced attendance rule - unrecorded days especially - was simply
                        # not subtracted, so this sheet's Total Income disagreed with the
                        # web sheet and the PDF by exactly that amount.
                        value = (
                            f"=MAX(0,{col_letter['Gross Pay']}{row_num}"
                            f"-SUM({col_letter[absent_deduction_cols[0]]}{row_num}:"
                            f"{col_letter[absent_deduction_cols[-1]]}{row_num}))"
                        )
                    elif name == 'Total':
                        value = f"=SUM({col_letter['Adv']}{row_num}:{col_letter['Adjust']}{row_num})"
                    elif name == 'Net Wages':
                        value = f"=MAX(0,{col_letter['Total Income']}{row_num}-{col_letter['Total']}{row_num})"
                    else:
                        value = row_values.get(name, '')
                    c = ws.cell(row=row_num, column=col_index[name], value=value)
                    c.border = border
                    c.alignment = left if name in ('Name', 'Designation') else center
                    if name in currency_cols or name in ('Work Days', 'Absent Days', 'Holidays', 'Late Days'):
                        c.number_format = '#,##0'
                row_num += 1

            last_data_row = row_num - 1

            # Totals row
            total_row_num = row_num
            tc = ws.cell(row=total_row_num, column=1, value='TOTAL')
            tc.font = total_font; tc.fill = total_fill; tc.border = border; tc.alignment = center
            ws.merge_cells(start_row=total_row_num, start_column=1, end_row=total_row_num, end_column=len(general_info_cols))
            for k in range(2, len(general_info_cols) + 1):
                cc = ws.cell(row=total_row_num, column=k)
                cc.fill = total_fill; cc.border = border

            for name in header_row_2:
                if name in general_info_cols:
                    continue
                cell = ws.cell(row=total_row_num, column=col_index[name])
                cell.fill = total_fill; cell.border = border; cell.alignment = center
                if name in sum_cols:
                    letter = col_letter[name]
                    cell.value = f"=SUM({letter}{data_start_row}:{letter}{last_data_row})"
                    cell.number_format = '#,##0'
                    cell.font = total_font
                else:
                    cell.value = ''

            for name in header_row_2:
                letter = col_letter[name]
                if name == 'Name':
                    width = 24
                elif name == 'Designation':
                    width = 20
                elif name == 'Remarks':
                    width = 26
                else:
                    width = max(10, min(20, len(name) + 4))
                ws.column_dimensions[letter].width = width

            ws.freeze_panes = 'A3'
            last_col_letter = get_column_letter(n_cols)
            ws.auto_filter.ref = f"A2:{last_col_letter}{last_data_row}"

        location_groups = OrderedDict()
        for row in excel_data:
            loc = str(row.get('Location') or 'Unknown')
            location_groups.setdefault(loc, []).append(row)

        used_sheet_names = {'Summary'}
        for loc in location_names:
            records = location_groups.get(loc)
            if not records:
                continue
            base_name = loc.replace('/', '_').replace('\\', '_').replace('*', '_').replace('?', '_')\
                .replace('[', '_').replace(']', '_').replace(':', '_')[:31] or 'Location'
            safe_name = base_name
            suffix = 1
            while safe_name in used_sheet_names:
                suffix += 1
                safe_name = f"{base_name[:28]}_{suffix}"
            used_sheet_names.add(safe_name)

            ws = wb.create_sheet(title=safe_name)
            write_location_sheet(ws, records)

        response = HttpResponse(
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.xlsx"'
        wb.save(response)
        return response

    @staticmethod
    def _export_location_excel(data, filename_base, totals_data):
        """Export location-wise report as Excel with enhanced formatting"""
        
        buffer = io.BytesIO()
        
        with pd.ExcelWriter(buffer, engine='openpyxl') as writer:
            from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
            from openpyxl.utils import get_column_letter
            from openpyxl.drawing.image import Image as XLImage
            
            workbook = writer.book
            export_settings = totals_data.get('export_settings', {})
            
            # ===== LOCATION SUMMARY SHEET =====
            summary_data = []
            
            # Build header row based on export settings
            header_row = [
                'Location Name',
                'Total Employees',
                'Total Base Salary',
                'Total Allowances',
            ]
            
            # Add dynamic allowance columns
            all_allowance_types = totals_data.get('all_allowance_types', [])
            header_row.extend(all_allowance_types)
            
            if export_settings.get('include_bonuses', True):
                header_row.append('Total Bonuses')
            if export_settings.get('include_overtime', True):
                header_row.extend(['Total Overtime Hours', 'Total Overtime Amount'])
            
            header_row.append('Total Gross Salary')
            
            # Add dynamic deduction columns
            all_deduction_types = totals_data.get('all_deduction_types', [])
            header_row.extend(all_deduction_types)
            
            header_row.append('Total Regular Deductions')
            header_row.append('Total Attendance Deductions')
            
            if export_settings.get('tax_calculation_enabled', True):
                header_row.append('Total Tax Deductions')
            if export_settings.get('include_loans', True):
                header_row.append('Total Loan Deductions')
            if export_settings.get('include_advances', True):
                header_row.append('Total Advance Deductions')
            
            header_row.extend([
                'Total Outstanding Deductions',
                'Total Deductions',
                'Net Payable Salary'
            ])
            
            summary_data.append(header_row)
            
            # Add data rows
            for location in data:
                row = [
                    location['location_name'],
                    location['total_employees'],
                    float(location['total_base_salary']),
                    float(location['total_allowances']),
                ]
                
                # Add dynamic allowance values
                for allowance_type in all_allowance_types:
                    value = location.get('allowance_breakdown', {}).get(allowance_type, 0)
                    row.append(float(value))
                
                if export_settings.get('include_bonuses', True):
                    row.append(float(location['total_bonuses']))
                if export_settings.get('include_overtime', True):
                    row.extend([
                        float(location['total_overtime_hours']),
                        float(location['total_overtime'])
                    ])
                
                row.append(float(location['total_gross_salary']))
                
                # Add dynamic deduction values
                for deduction_type in all_deduction_types:
                    value = location.get('deduction_breakdown', {}).get(deduction_type, 0)
                    row.append(float(value))
                
                row.append(float(location['total_regular_deductions']))
                row.append(float(location['total_attendance_deductions']))
                
                if export_settings.get('tax_calculation_enabled', True):
                    row.append(float(location['total_tax_deductions']))
                if export_settings.get('include_loans', True):
                    row.append(float(location['total_loan_deductions']))
                if export_settings.get('include_advances', True):
                    row.append(float(location['total_advance_deductions']))
                
                row.extend([
                    float(location['total_outstanding_deductions']),
                    float(location['total_deductions']),
                    float(location['net_payable_salary'])
                ])
                
                summary_data.append(row)
            
            # Create DataFrame and write to Excel
            df = pd.DataFrame(summary_data[1:], columns=summary_data[0])
            df.to_excel(writer, sheet_name='Location Summary', index=False, startrow=4)
            
            worksheet = writer.sheets['Location Summary']
            
            # Add company header
            company_name = totals_data.get('company', '')
            payroll_name = totals_data.get('payroll_name', '')
            
            worksheet['A1'] = company_name.upper()
            worksheet['A1'].font = Font(size=16, bold=True)
            worksheet['A1'].alignment = Alignment(horizontal='center')
            worksheet.merge_cells('A1:E1')
            
            worksheet['A2'] = f'Location-wise Payroll Report - {payroll_name}'
            worksheet['A2'].font = Font(size=12, color='666666')
            worksheet['A2'].alignment = Alignment(horizontal='center')
            worksheet.merge_cells('A2:E2')
            
            worksheet['A3'] = f'Generated: {timezone.now().strftime("%Y-%m-%d %H:%M:%S")}'
            worksheet['A3'].font = Font(size=10, italic=True)
            worksheet['A3'].alignment = Alignment(horizontal='center')
            worksheet.merge_cells('A3:E3')
            
            # Try to add company logo
            try:
                company_obj = Company.objects.get(name=company_name)
                if company_obj.logo and os.path.exists(company_obj.logo.path):
                    img = XLImage(company_obj.logo.path)
                    img.width = 80
                    img.height = 80
                    worksheet.add_image(img, 'A1')
            except:
                pass
            
            # Styling
            header_fill = PatternFill(start_color='2E8B57', end_color='2E8B57', fill_type='solid')
            header_font = Font(color='FFFFFF', bold=True, size=11)
            center_align = Alignment(horizontal='center', vertical='center', wrap_text=True)
            right_align = Alignment(horizontal='right', vertical='center')
            thin_border = Border(
                left=Side(style="thin"), right=Side(style="thin"),
                top=Side(style="thin"), bottom=Side(style="thin")
            )
            
            # Apply header formatting (row 5 after the title rows)
            for cell in worksheet[5]:
                cell.fill = header_fill
                cell.font = header_font
                cell.alignment = center_align
                cell.border = thin_border
            
            # Apply data formatting
            for row_idx in range(6, 6 + len(data)):
                for col_idx in range(1, len(header_row) + 1):
                    cell = worksheet.cell(row=row_idx, column=col_idx)
                    cell.border = thin_border
                    
                    # Align numbers to right, text to center
                    if col_idx == 1:  # Location name
                        cell.alignment = Alignment(horizontal='left', vertical='center')
                    elif col_idx > 2:  # Numeric columns
                        cell.alignment = right_align
                        if col_idx > 3:  # Format as number with commas
                            cell.number_format = '#,##0'
                    else:
                        cell.alignment = center_align
                    
                    # Alternate row colors
                    if row_idx % 2 == 0:
                        cell.fill = PatternFill(start_color='F8F9FA', end_color='F8F9FA', fill_type='solid')
            
            # Add totals row
            totals_row_idx = 6 + len(data)
            worksheet.cell(row=totals_row_idx, column=1, value='TOTAL')
            worksheet.cell(row=totals_row_idx, column=1).font = Font(bold=True, size=12)
            worksheet.cell(row=totals_row_idx, column=1).fill = PatternFill(start_color='E8F1FF', end_color='E8F1FF', fill_type='solid')
            
            # Calculate and add column totals
            col_idx = 2
            worksheet.cell(row=totals_row_idx, column=col_idx, value=totals_data['total_employees'])
            worksheet.cell(row=totals_row_idx, column=col_idx).font = Font(bold=True)
            worksheet.cell(row=totals_row_idx, column=col_idx).fill = PatternFill(start_color='E8F1FF', end_color='E8F1FF', fill_type='solid')
            col_idx += 1
            
            worksheet.cell(row=totals_row_idx, column=col_idx, value=float(totals_data['total_base_salary']))
            worksheet.cell(row=totals_row_idx, column=col_idx).font = Font(bold=True)
            worksheet.cell(row=totals_row_idx, column=col_idx).fill = PatternFill(start_color='E8F1FF', end_color='E8F1FF', fill_type='solid')
            worksheet.cell(row=totals_row_idx, column=col_idx).number_format = '#,##0'
            col_idx += 1
            
            worksheet.cell(row=totals_row_idx, column=col_idx, value=float(totals_data['total_allowances']))
            worksheet.cell(row=totals_row_idx, column=col_idx).font = Font(bold=True)
            worksheet.cell(row=totals_row_idx, column=col_idx).fill = PatternFill(start_color='E8F1FF', end_color='E8F1FF', fill_type='solid')
            worksheet.cell(row=totals_row_idx, column=col_idx).number_format = '#,##0'
            col_idx += 1
            
            # Skip allowance columns (just add empty cells)
            for _ in all_allowance_types:
                worksheet.cell(row=totals_row_idx, column=col_idx, value='')
                worksheet.cell(row=totals_row_idx, column=col_idx).fill = PatternFill(start_color='E8F1FF', end_color='E8F1FF', fill_type='solid')
                col_idx += 1
            
            if export_settings.get('include_bonuses', True):
                worksheet.cell(row=totals_row_idx, column=col_idx, value=float(totals_data['total_bonuses']))
                worksheet.cell(row=totals_row_idx, column=col_idx).font = Font(bold=True)
                worksheet.cell(row=totals_row_idx, column=col_idx).fill = PatternFill(start_color='E8F1FF', end_color='E8F1FF', fill_type='solid')
                worksheet.cell(row=totals_row_idx, column=col_idx).number_format = '#,##0'
                col_idx += 1
            
            if export_settings.get('include_overtime', True):
                worksheet.cell(row=totals_row_idx, column=col_idx, value=float(totals_data['total_overtime_hours']))
                worksheet.cell(row=totals_row_idx, column=col_idx).font = Font(bold=True)
                worksheet.cell(row=totals_row_idx, column=col_idx).fill = PatternFill(start_color='E8F1FF', end_color='E8F1FF', fill_type='solid')
                worksheet.cell(row=totals_row_idx, column=col_idx).number_format = '#,##0.00'
                col_idx += 1
                
                worksheet.cell(row=totals_row_idx, column=col_idx, value=float(totals_data['total_overtime']))
                worksheet.cell(row=totals_row_idx, column=col_idx).font = Font(bold=True)
                worksheet.cell(row=totals_row_idx, column=col_idx).fill = PatternFill(start_color='E8F1FF', end_color='E8F1FF', fill_type='solid')
                worksheet.cell(row=totals_row_idx, column=col_idx).number_format = '#,##0'
                col_idx += 1
            
            worksheet.cell(row=totals_row_idx, column=col_idx, value=float(totals_data['total_gross_salary']))
            worksheet.cell(row=totals_row_idx, column=col_idx).font = Font(bold=True)
            worksheet.cell(row=totals_row_idx, column=col_idx).fill = PatternFill(start_color='E8F1FF', end_color='E8F1FF', fill_type='solid')
            worksheet.cell(row=totals_row_idx, column=col_idx).number_format = '#,##0'
            col_idx += 1
            
            # Continue with remaining totals...
            for _ in all_deduction_types:
                worksheet.cell(row=totals_row_idx, column=col_idx, value='')
                worksheet.cell(row=totals_row_idx, column=col_idx).fill = PatternFill(start_color='E8F1FF', end_color='E8F1FF', fill_type='solid')
                col_idx += 1
            
            # Add remaining total columns
            remaining_totals = [
                totals_data['total_regular_deductions'],
                totals_data['total_attendance_deductions']
            ]
            
            if export_settings.get('tax_calculation_enabled', True):
                remaining_totals.append(totals_data['total_tax_deductions'])
            if export_settings.get('include_loans', True):
                remaining_totals.append(totals_data['total_loan_deductions'])
            if export_settings.get('include_advances', True):
                remaining_totals.append(totals_data['total_advance_deductions'])
            
            remaining_totals.extend([
                totals_data['total_outstanding_deductions'],
                totals_data['total_deductions'],
                totals_data['net_payable_salary']
            ])
            
            for value in remaining_totals:
                worksheet.cell(row=totals_row_idx, column=col_idx, value=float(value))
                worksheet.cell(row=totals_row_idx, column=col_idx).font = Font(bold=True)
                worksheet.cell(row=totals_row_idx, column=col_idx).fill = PatternFill(start_color='E8F1FF', end_color='E8F1FF', fill_type='solid')
                worksheet.cell(row=totals_row_idx, column=col_idx).number_format = '#,##0'
                col_idx += 1
            
            # Auto-adjust column widths
            for column in worksheet.columns:
                max_length = 0
                column_letter = get_column_letter(column[0].column)
                for cell in column:
                    try:
                        if cell.value:
                            max_length = max(max_length, len(str(cell.value)))
                    except:
                        pass
                adjusted_width = min(max_length + 3, 40)
                worksheet.column_dimensions[column_letter].width = adjusted_width
            
            # Freeze panes
            worksheet.freeze_panes = 'B6'
        
        buffer.seek(0)
        response = HttpResponse(
            buffer.getvalue(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.xlsx"'
        response['Access-Control-Expose-Headers'] = 'Content-Disposition'
        
        return response

    @staticmethod
    def _export_location_pdf(request,data, filename_base, totals_data):
        """Export location-wise report as PDF with professional formatting"""
        
        from system_manager.utils.numbered_canvas import NumberedCanvas
        
        buffer = io.BytesIO()
        page_size = landscape(legal)
        
        doc = SimpleDocTemplate(
            buffer, 
            pagesize=page_size, 
            rightMargin=20, 
            leftMargin=20, 
            topMargin=10, 
            bottomMargin=50
        )
        
        elements = []
        styles = getSampleStyleSheet()
        export_settings = totals_data.get('export_settings', {})
        
        # Custom styles
        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Heading1'],
            fontSize=16,
            spaceAfter=0,
            alignment=TA_CENTER,
            textColor=colors.black,
            fontName='Helvetica-Bold'
        )
        
        subtitle_style = ParagraphStyle(
            'CustomSubtitle',
            parent=styles['Normal'],
            fontSize=12,
            leading=14,
            alignment=TA_CENTER,
            textColor=colors.grey,
            fontName='Helvetica'
        )
        
        # Company header
        company_name = totals_data.get('company', '')
        company = Company.objects.get(name=company_name)
        
        if company.logo and os.path.exists(company.logo.path):
            logo = Image(company.logo.path, width=150, height=150)
            logo.hAlign = 'LEFT'
        else:
            logo = Spacer(1, 60)
        
        title = Paragraph(f"{company_name.upper()}", title_style)
        sub_heading = Paragraph(f"Location-wise Payroll Report - {totals_data.get('payroll_name', '')}", subtitle_style)
        info = Paragraph(f"Generated on: {timezone.now().strftime('%Y-%m-%d %H:%M:%S')}", subtitle_style)
        
        nexora_logo = NumberedCanvas.get_nexora_logo(width=80, height=80)
        
        header_table = Table(
            [[logo, title, nexora_logo]],
            colWidths=[90, doc.width - 180, 90]
        )
        
        header_table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('ALIGN', (0, 0), (0, 0), 'LEFT'),
            ('ALIGN', (1, 0), (1, 0), 'CENTER'),
            ('ALIGN', (2, 0), (2, 0), 'RIGHT'),
            ('LEFTPADDING', (0, 0), (-1, -1), 0),
            ('RIGHTPADDING', (0, 0), (-1, -1), 0),
            ('TOPPADDING', (0, 0), (-1, -1), 0),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
        ]))
        
        elements.append(header_table)
        elements.append(Spacer(1, 2))
        elements.append(sub_heading)
        elements.append(info)
        elements.append(Spacer(1, 10))
        
        # Calculate available width
        available_width = page_size[0] - 40
        
        # Build table headers dynamically
        header_row_1 = ['General Information', '', '', 'Earnings', '', '', '', '', '', 'Deductions', '', '', '', '', '', 'Summary']
        header_row_2 = [
            'Location Name',
            'Employees',
            'Base Salary',
            'Allowances',
        ]
        
        # Track column spans for header row 1
        general_cols = 2  # Location, Employees, Records
        earnings_cols = 2  # Base Salary, Allowances
        
        if export_settings.get('include_bonuses', True):
            header_row_2.append('Bonuses')
            earnings_cols += 1
        
        if export_settings.get('include_overtime', True):
            header_row_2.append('Overtime')
            earnings_cols += 1
        
        header_row_2.append('Gross Salary')
        earnings_cols += 1
        
        # Deductions columns
        deduction_cols = 0
        header_row_2.append('Regular Ded.')
        deduction_cols += 1
        
        if export_settings.get('tax_calculation_enabled', True):
            header_row_2.append('Tax Ded.')
            deduction_cols += 1
        
        if export_settings.get('include_loans', True):
            header_row_2.append('Loan Ded.')
            deduction_cols += 1
        
        if export_settings.get('include_advances', True):
            header_row_2.append('Advance Ded.')
            deduction_cols += 1
        
        header_row_2.append('Total Ded.')
        deduction_cols += 1
        
        # Summary columns
        header_row_2.append('Net Salary')
        summary_cols = 1
        
        # Build proper header row 1 with correct spans
        header_row_1 = (
            ['General Information'] * general_cols +
            ['Earnings'] * earnings_cols +
            ['Deductions'] * deduction_cols +
            ['Summary'] * summary_cols
        )
        
        # Calculate column widths
        total_cols = len(header_row_2)
        base_width = available_width / total_cols
        
        # Adjust specific column widths
        col_widths = []
        for i, col in enumerate(header_row_2):
            if i == 0:  # Location name - wider
                col_widths.append(base_width * 1.5)
            elif 'Salary' in col:  # Salary columns - wider
                col_widths.append(base_width * 1.2)
            else:
                col_widths.append(base_width * 0.9)
        
        # Normalize to fit available width
        total_width = sum(col_widths)
        scale_factor = available_width / total_width
        col_widths = [w * scale_factor for w in col_widths]
        
        # Prepare table data
        table_data = [header_row_1, header_row_2]
        
        # Add data rows
        for location in data:
            row = [
                location['location_name'],
                str(location['total_employees']),
                f"{location['total_base_salary']:,.0f}",
                f"{location['total_allowances']:,.0f}",
            ]
            
            if export_settings.get('include_bonuses', True):
                row.append(f"{location['total_bonuses']:,.0f}")
            
            if export_settings.get('include_overtime', True):
                row.append(f"{location['total_overtime']:,.0f}")
            
            row.append(f"{location['total_gross_salary']:,.0f}")
            row.append(f"{location['total_regular_deductions']:,.0f}")
            
            if export_settings.get('tax_calculation_enabled', True):
                row.append(f"{location['total_tax_deductions']:,.0f}")
            
            if export_settings.get('include_loans', True):
                row.append(f"{location['total_loan_deductions']:,.0f}")
            
            if export_settings.get('include_advances', True):
                row.append(f"{location['total_advance_deductions']:,.0f}")
            
            row.extend([
                f"{location['total_deductions']:,.0f}",
                f"{location['net_payable_salary']:,.0f}"
            ])
            
            table_data.append(row)
        
        # Add totals row
        totals_row = [
            'TOTAL',
            str(totals_data['total_employees']),
            f"{totals_data['total_base_salary']:,.0f}",
            f"{totals_data['total_allowances']:,.0f}",
        ]
        
        if export_settings.get('include_bonuses', True):
            totals_row.append(f"{totals_data['total_bonuses']:,.0f}")
        
        if export_settings.get('include_overtime', True):
            totals_row.append(f"{totals_data['total_overtime']:,.0f}")
        
        totals_row.append(f"{totals_data['total_gross_salary']:,.0f}")
        totals_row.append(f"{totals_data['total_regular_deductions']:,.0f}")
        
        if export_settings.get('tax_calculation_enabled', True):
            totals_row.append(f"{totals_data['total_tax_deductions']:,.0f}")
        
        if export_settings.get('include_loans', True):
            totals_row.append(f"{totals_data['total_loan_deductions']:,.0f}")
        
        if export_settings.get('include_advances', True):
            totals_row.append(f"{totals_data['total_advance_deductions']:,.0f}")
        
        totals_row.extend([
            f"{totals_data['total_deductions']:,.0f}",
            f"{totals_data['net_payable_salary']:,.0f}"
        ])
        
        table_data.append(totals_row)
        
        # Create table
        main_table = Table(table_data, colWidths=col_widths, repeatRows=2)
        
        # Style the table
        table_style = [
            # Header row 1 (group headers)
            ('BACKGROUND', (0, 0), (-1, 0), colors.seagreen),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 9),
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
            
            # Header row 2 (column headers)
            ('BACKGROUND', (0, 1), (-1, 1), colors.lightgreen),
            ('TEXTCOLOR', (0, 1), (-1, 1), colors.black),
            ('FONTNAME', (0, 1), (-1, 1), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 1), (-1, 1), 7),
            ('ALIGN', (0, 1), (-1, 1), 'CENTER'),
            
            # Data rows
            ('FONTNAME', (0, 2), (-1, -2), 'Helvetica'),
            ('FONTSIZE', (0, 2), (-1, -2), 6),
            ('ALIGN', (0, 2), (0, -2), 'LEFT'),  # Location name left-aligned
            ('ALIGN', (1, 2), (-1, -2), 'CENTER'),  # Rest center-aligned
            
            # Total row
            ('BACKGROUND', (0, -1), (-1, -1), colors.lightblue),
            ('TEXTCOLOR', (0, -1), (-1, -1), colors.black),
            ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
            ('FONTSIZE', (0, -1), (-1, -1), 7),
            ('ALIGN', (0, -1), (-1, -1), 'CENTER'),
            
            # Grid lines
            ('GRID', (0, 0), (-1, -1), 0.25, colors.black),
            
            # Padding
            ('TOPPADDING', (0, 0), (-1, -1), 3),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
            ('LEFTPADDING', (0, 0), (-1, -1), 2),
            ('RIGHTPADDING', (0, 0), (-1, -1), 2),
            
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ]
        
        # Add group header spans
        col_idx = 0
        if general_cols > 1:
            table_style.append(('SPAN', (col_idx, 0), (col_idx + general_cols - 1, 0)))
        col_idx += general_cols
        
        if earnings_cols > 1:
            table_style.append(('SPAN', (col_idx, 0), (col_idx + earnings_cols - 1, 0)))
        col_idx += earnings_cols
        
        if deduction_cols > 1:
            table_style.append(('SPAN', (col_idx, 0), (col_idx + deduction_cols - 1, 0)))
        col_idx += deduction_cols
        
        # Add alternating row colors
        for i in range(2, len(table_data) - 1):
            if i % 2 == 0:
                table_style.append(('BACKGROUND', (0, i), (-1, i), colors.Color(0.98, 0.98, 0.98)))
        
        main_table.setStyle(TableStyle(table_style))
        elements.append(main_table)
        
        # Build PDF
        try:
            doc.build(elements, canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, request=request, **kwargs))
        except Exception as e:
            print(f"Location PDF build failed: {e}")
            import traceback
            traceback.print_exc()
            return None
        
        buffer.seek(0)
        response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.pdf"'
        response['Access-Control-Expose-Headers'] = 'Content-Disposition'
        
        return response
     
    @staticmethod
    def _export_main_report_excel(comprehensive_data, filename_base):
        """Export comprehensive main report as Excel with separate sheets for bank and cash disbursements"""
        export_settings = comprehensive_data.get('export_settings', {})
        
        response = HttpResponse(
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.xlsx"'
        
        # Categorize employees by payment method
        bank_employees = []
        cash_employees = []
        bank_totals = {}  # {bank_name: total_amount}
        cash_total = 0
        
        for record in comprehensive_data['employee_records']:
            bank_name = record['bank_name']
            net_salary = record['salary_breakdown']['net_salary']
            
            # Determine payment method
            if bank_name and bank_name.lower() not in ['not available', 'n/a', '', 'cash']:
                payment_method = 'BANK'
                bank_employees.append(record)
                if bank_name not in bank_totals:
                    bank_totals[bank_name] = 0
                bank_totals[bank_name] += net_salary
            else:
                payment_method = 'CASH'
                cash_employees.append(record)
                cash_total += net_salary
        
        grand_total = sum(bank_totals.values()) + cash_total
        
        with pd.ExcelWriter(response, engine='openpyxl') as writer:
            from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
            from openpyxl.utils import get_column_letter
            
            # Define colors matching PDF
            green_fill = PatternFill(start_color='2E8B57', end_color='2E8B57', fill_type='solid')  # seagreen
            light_blue_fill = PatternFill(start_color='ADD8E6', end_color='ADD8E6', fill_type='solid')  # lightblue
            alice_blue_fill = PatternFill(start_color='F0F8FF', end_color='F0F8FF', fill_type='solid')  # aliceblue
            white_font = Font(color='FFFFFF', bold=True, size=11)
            bold_font = Font(bold=True, size=11)
            normal_font = Font(size=10)
            
            # ===== SUMMARY SHEET =====
            summary_data = []
            
            # Add company header info
            summary_data.append(['PAYROLL DISBURSEMENT SUMMARY'])
            summary_data.append([f"Company: {comprehensive_data['company']}"])
            summary_data.append([f"Period: {comprehensive_data['payroll_name']}"])
            summary_data.append([f"Generated: {comprehensive_data['metadata']['generated_at']}"])
            summary_data.append([''])
            
            # Employee statistics
            summary_data.append([f"Total Employees: {len(comprehensive_data['employee_records'])}", f"Bank Payments: {len(bank_employees)}", f"Cash Payments: {len(cash_employees)}"])
            summary_data.append([''])
            
            # Summary table header
            summary_data.append(['Payment Method', 'Amount (BDT)'])
            
            # Bank entries
            for bank_name, amount in sorted(bank_totals.items()):
                summary_data.append([bank_name, amount])
            
            # Net Bank Payment
            summary_data.append(['Net Bank Payment', sum(bank_totals.values())])
            
            # Cash entry
            summary_data.append(['Cash', cash_total])
            summary_data.append(['Net Cash Payment', cash_total])
            
            # Grand total
            summary_data.append(['TOTAL PAYMENT', grand_total])
            
            # Write summary sheet
            df_summary = pd.DataFrame(summary_data)
            df_summary.to_excel(writer, sheet_name='Summary', index=False, header=False)
            
            # Format summary sheet
            ws_summary = writer.sheets['Summary']
            
            # Format title row
            ws_summary['A1'].font = Font(bold=True, size=14, color='FFFFFF')
            ws_summary['A1'].fill = green_fill
            ws_summary['A1'].alignment = Alignment(horizontal='center', vertical='center')
            ws_summary.merge_cells('A1:B1')
            
            # Format company info
            for row in range(2, 5):
                ws_summary[f'A{row}'].font = normal_font
                ws_summary[f'A{row}'].alignment = Alignment(horizontal='left', vertical='center')
            
            # Format employee stats (row 6)
            ws_summary['A6'].font = normal_font
            ws_summary['B6'].font = normal_font
            ws_summary['C6'].font = normal_font
            
            # Format table header (row 8)
            ws_summary['A8'].font = white_font
            ws_summary['A8'].fill = green_fill
            ws_summary['A8'].alignment = Alignment(horizontal='center', vertical='center')
            ws_summary['B8'].font = white_font
            ws_summary['B8'].fill = green_fill
            ws_summary['B8'].alignment = Alignment(horizontal='center', vertical='center')
            
            # Calculate row numbers
            net_bank_row = 8 + len(bank_totals) + 1
            cash_row = net_bank_row + 1
            net_cash_row = net_bank_row + 2
            total_payment_row = net_bank_row + 3
            
            # Format data rows (bank entries)
            for row in range(9, net_bank_row):
                ws_summary[f'A{row}'].font = normal_font
                ws_summary[f'A{row}'].alignment = Alignment(horizontal='left', vertical='center')
                ws_summary[f'B{row}'].font = normal_font
                ws_summary[f'B{row}'].alignment = Alignment(horizontal='right', vertical='center')
                ws_summary[f'B{row}'].number_format = '#,##0.00'
            
            # Format Net Bank Payment
            ws_summary[f'A{net_bank_row}'].font = bold_font
            ws_summary[f'B{net_bank_row}'].font = bold_font
            ws_summary[f'A{net_bank_row}'].fill = alice_blue_fill
            ws_summary[f'B{net_bank_row}'].fill = alice_blue_fill
            ws_summary[f'A{net_bank_row}'].alignment = Alignment(horizontal='left', vertical='center')
            ws_summary[f'B{net_bank_row}'].alignment = Alignment(horizontal='right', vertical='center')
            ws_summary[f'B{net_bank_row}'].number_format = '#,##0.00'
            
            # Format Cash row
            ws_summary[f'A{cash_row}'].font = normal_font
            ws_summary[f'A{cash_row}'].alignment = Alignment(horizontal='left', vertical='center')
            ws_summary[f'B{cash_row}'].font = normal_font
            ws_summary[f'B{cash_row}'].alignment = Alignment(horizontal='right', vertical='center')
            ws_summary[f'B{cash_row}'].number_format = '#,##0.00'
            
            # Format Net Cash Payment
            ws_summary[f'A{net_cash_row}'].font = bold_font
            ws_summary[f'B{net_cash_row}'].font = bold_font
            ws_summary[f'A{net_cash_row}'].fill = alice_blue_fill
            ws_summary[f'B{net_cash_row}'].fill = alice_blue_fill
            ws_summary[f'A{net_cash_row}'].alignment = Alignment(horizontal='left', vertical='center')
            ws_summary[f'B{net_cash_row}'].alignment = Alignment(horizontal='right', vertical='center')
            ws_summary[f'B{net_cash_row}'].number_format = '#,##0.00'
            
            # Format TOTAL PAYMENT
            ws_summary[f'A{total_payment_row}'].font = Font(bold=True, size=12)
            ws_summary[f'B{total_payment_row}'].font = Font(bold=True, size=12)
            ws_summary[f'A{total_payment_row}'].fill = light_blue_fill
            ws_summary[f'B{total_payment_row}'].fill = light_blue_fill
            ws_summary[f'A{total_payment_row}'].alignment = Alignment(horizontal='left', vertical='center')
            ws_summary[f'B{total_payment_row}'].alignment = Alignment(horizontal='right', vertical='center')
            ws_summary[f'B{total_payment_row}'].number_format = '#,##0.00'
            
            # Add borders to summary table
            thin_border = Border(
                left=Side(style='thin'),
                right=Side(style='thin'),
                top=Side(style='thin'),
                bottom=Side(style='thin')
            )

            # ===== DISBURSEMENT SUMMARY TABLE =====
            disbursement_amount = sum(
                r['salary_breakdown']['net_salary']
                for r in comprehensive_data['employee_records']
                if r['payment_info']['is_paid']
            )
            total_disbursed_count = sum(
                1 for r in comprehensive_data['employee_records']
                if r['payment_info']['is_paid']
            )
            due_amount = grand_total - disbursement_amount
            total_employees = len(comprehensive_data['employee_records'])

            # Start disbursement table 2 rows below the summary table
            disb_start_row = total_payment_row + 2

            # Disbursement section label
            ws_summary[f'A{disb_start_row}'] = 'Disbursement Summary'
            ws_summary[f'A{disb_start_row}'].font = Font(bold=True, size=13)
            ws_summary[f'A{disb_start_row}'].alignment = Alignment(horizontal='left', vertical='center')
            ws_summary.merge_cells(f'A{disb_start_row}:C{disb_start_row}')

            disb_header_row = disb_start_row + 1

            # Header row
            for col_letter, col_value in [('A', 'Description'), ('B', 'Employees'), ('C', 'Amount (BDT)')]:
                cell = ws_summary[f'{col_letter}{disb_header_row}']
                cell.value = col_value
                cell.font = white_font
                cell.fill = green_fill
                cell.alignment = Alignment(horizontal='center', vertical='center')
                cell.border = thin_border

            # Data rows
            disb_rows = [
                ('Total Disbursed', total_disbursed_count, disbursement_amount),
                ('Due', total_employees - total_disbursed_count, due_amount),
            ]

            for i, (label, count, amount) in enumerate(disb_rows):
                row_num = disb_header_row + 1 + i
                ws_summary[f'A{row_num}'] = label
                ws_summary[f'A{row_num}'].font = normal_font
                ws_summary[f'A{row_num}'].alignment = Alignment(horizontal='left', vertical='center')
                ws_summary[f'A{row_num}'].border = thin_border

                ws_summary[f'B{row_num}'] = count
                ws_summary[f'B{row_num}'].font = normal_font
                ws_summary[f'B{row_num}'].alignment = Alignment(horizontal='center', vertical='center')
                ws_summary[f'B{row_num}'].border = thin_border

                ws_summary[f'C{row_num}'] = amount
                ws_summary[f'C{row_num}'].font = normal_font
                ws_summary[f'C{row_num}'].alignment = Alignment(horizontal='right', vertical='center')
                ws_summary[f'C{row_num}'].number_format = '#,##0.00'
                ws_summary[f'C{row_num}'].border = thin_border

            # Total row
            disb_total_row = disb_header_row + len(disb_rows) + 1
            ws_summary[f'A{disb_total_row}'] = 'TOTAL PAYMENT'
            ws_summary[f'A{disb_total_row}'].font = Font(bold=True, size=12)
            ws_summary[f'A{disb_total_row}'].fill = light_blue_fill
            ws_summary[f'A{disb_total_row}'].alignment = Alignment(horizontal='left', vertical='center')
            ws_summary[f'A{disb_total_row}'].border = thin_border

            ws_summary[f'B{disb_total_row}'] = total_employees
            ws_summary[f'B{disb_total_row}'].font = Font(bold=True, size=12)
            ws_summary[f'B{disb_total_row}'].fill = light_blue_fill
            ws_summary[f'B{disb_total_row}'].alignment = Alignment(horizontal='center', vertical='center')
            ws_summary[f'B{disb_total_row}'].border = thin_border

            ws_summary[f'C{disb_total_row}'] = grand_total
            ws_summary[f'C{disb_total_row}'].font = Font(bold=True, size=12)
            ws_summary[f'C{disb_total_row}'].fill = light_blue_fill
            ws_summary[f'C{disb_total_row}'].alignment = Alignment(horizontal='right', vertical='center')
            ws_summary[f'C{disb_total_row}'].number_format = '#,##0.00'
            ws_summary[f'C{disb_total_row}'].border = thin_border
            
            for row in range(8, total_payment_row + 1):
                for col in ['A', 'B']:
                    ws_summary[f'{col}{row}'].border = thin_border
            
            # Column widths
            ws_summary.column_dimensions['A'].width = 40
            ws_summary.column_dimensions['B'].width = 25
            ws_summary.column_dimensions['C'].width = 25
            
            # ===== BANK DISBURSEMENT SHEET =====
            if bank_employees:
                bank_headers = ['S/N', 'Employee ID', 'Employee Name', 'Location', 'Designation', 'Department', 
                            'Net Salary', 'Bank Name', 'Account Number', 'Disbursement','Remarks']
                
                bank_data = []
                row_id = 1
                for record in bank_employees:
                    bank_data.append([
                        row_id,
                        record['employee_id'],
                        record['employee_name'],
                        record['location']['name'],
                        record['designation']['title'],
                        record['department']['name'],
                        record['salary_breakdown']['net_salary'],
                        record['bank_name'],
                        str(record['account_number']),
                        'Yes' if record['payment_info']['is_paid'] else '',
                        ''
                    ])
                    row_id += 1
                
                df_bank = pd.DataFrame(bank_data, columns=bank_headers)
                df_bank.to_excel(writer, sheet_name='Bank Disbursement', index=False)
                
                # Format bank sheet
                ws_bank = writer.sheets['Bank Disbursement']
                
                # Header formatting
                for col in range(1, len(bank_headers) + 1):
                    cell = ws_bank[f'{get_column_letter(col)}1']
                    cell.font = white_font
                    cell.fill = green_fill
                    cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
                
                # Data formatting with text wrapping
                for row in range(2, len(bank_data) + 2):
                    for col in range(1, len(bank_headers) + 1):
                        cell = ws_bank[f'{get_column_letter(col)}{row}']
                        # S/N (col 1) - center aligned
                        if col == 1:
                            cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
                        # Net Salary (col 7) - right aligned
                        elif col == 7:
                            cell.alignment = Alignment(horizontal='right', vertical='center', wrap_text=True)
                            cell.number_format = '#,##0.00'
                        # All others - left aligned
                        else:
                            cell.alignment = Alignment(horizontal='left', vertical='center', wrap_text=True)
                        cell.font = normal_font
                
                # Add total row
                total_row = len(bank_data) + 2
                ws_bank.merge_cells(f'A{total_row}:F{total_row}')
                ws_bank[f'A{total_row}'] = 'TOTAL'
                ws_bank[f'A{total_row}'].font = bold_font
                ws_bank[f'A{total_row}'].alignment = Alignment(horizontal='left', vertical='center')
                ws_bank[f'A{total_row}'].fill = light_blue_fill
                
                ws_bank[f'G{total_row}'] = sum(bank_totals.values())
                ws_bank[f'G{total_row}'].font = bold_font
                ws_bank[f'G{total_row}'].number_format = '#,##0.00'
                ws_bank[f'G{total_row}'].fill = light_blue_fill
                ws_bank[f'G{total_row}'].alignment = Alignment(horizontal='right', vertical='center')
                
                # Merge remaining columns in total row
                ws_bank.merge_cells(f'H{total_row}:K{total_row}')
                ws_bank[f'H{total_row}'].fill = light_blue_fill
                
                # Column widths
                ws_bank.column_dimensions['A'].width = 8   # S/N
                ws_bank.column_dimensions['B'].width = 15  # Employee ID
                ws_bank.column_dimensions['C'].width = 25  # Employee Name
                ws_bank.column_dimensions['D'].width = 18  # Location
                ws_bank.column_dimensions['E'].width = 20  # Designation
                ws_bank.column_dimensions['F'].width = 20  # Department
                ws_bank.column_dimensions['G'].width = 15  # Net Salary
                ws_bank.column_dimensions['H'].width = 20  # Bank Name
                ws_bank.column_dimensions['I'].width = 20  # Account Number
                ws_bank.column_dimensions['J'].width = 12 
                ws_bank.column_dimensions['K'].width = 15  # Remarks
            
            # ===== CASH DISBURSEMENT SHEET =====
            if cash_employees:
                cash_headers = ['S/N', 'Employee ID', 'Employee Name', 'Location', 'Designation', 'Department', 
                            'Net Salary','Disbursement','Remarks']
                
                cash_data = []
                row_id = 1
                for record in cash_employees:
                    cash_data.append([
                        row_id,
                        record['employee_id'],
                        record['employee_name'],
                        record['location']['name'],
                        record['designation']['title'],
                        record['department']['name'],
                        record['salary_breakdown']['net_salary'],
                        'Yes' if record['payment_info']['is_paid'] else '',
                        ''
                    ])
                    row_id += 1
                
                df_cash = pd.DataFrame(cash_data, columns=cash_headers)
                df_cash.to_excel(writer, sheet_name='Cash Disbursement', index=False)
                
                # Format cash sheet
                ws_cash = writer.sheets['Cash Disbursement']
                
                # Header formatting
                for col in range(1, len(cash_headers) + 1):
                    cell = ws_cash[f'{get_column_letter(col)}1']
                    cell.font = white_font
                    cell.fill = green_fill
                    cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
                
                # Data formatting with text wrapping
                for row in range(2, len(cash_data) + 2):
                    for col in range(1, len(cash_headers) + 1):
                        cell = ws_cash[f'{get_column_letter(col)}{row}']
                        # S/N (col 1) - center aligned
                        if col == 1:
                            cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
                        # Net Salary (col 7) - right aligned
                        elif col == 7:
                            cell.alignment = Alignment(horizontal='right', vertical='center', wrap_text=True)
                            cell.number_format = '#,##0.00'
                        # All others - left aligned
                        else:
                            cell.alignment = Alignment(horizontal='left', vertical='center', wrap_text=True)
                        cell.font = normal_font
                
                # Add total row
                total_row = len(cash_data) + 2
                ws_cash.merge_cells(f'A{total_row}:F{total_row}')
                ws_cash[f'A{total_row}'] = 'TOTAL'
                ws_cash[f'A{total_row}'].font = bold_font
                ws_cash[f'A{total_row}'].alignment = Alignment(horizontal='left', vertical='center')
                ws_cash[f'A{total_row}'].fill = light_blue_fill
                
                ws_cash[f'G{total_row}'] = cash_total
                ws_cash[f'G{total_row}'].font = bold_font
                ws_cash[f'G{total_row}'].number_format = '#,##0.00'
                ws_cash[f'G{total_row}'].fill = light_blue_fill
                ws_cash[f'G{total_row}'].alignment = Alignment(horizontal='right', vertical='center')
                
                # Merge remaining columns in total row
                ws_cash.merge_cells(f'H{total_row}:I{total_row}')
                ws_cash[f'H{total_row}'].fill = light_blue_fill
                
                # Column widths
                ws_cash.column_dimensions['A'].width = 8   # S/N
                ws_cash.column_dimensions['B'].width = 15  # Employee ID
                ws_cash.column_dimensions['C'].width = 25  # Employee Name
                ws_cash.column_dimensions['D'].width = 18  # Location
                ws_cash.column_dimensions['E'].width = 20  # Designation
                ws_cash.column_dimensions['F'].width = 20  # Department
                ws_cash.column_dimensions['G'].width = 15  # Net Salary
                ws_cash.column_dimensions['H'].width = 12  # Disbursement
                ws_cash.column_dimensions['I'].width = 15  # Remarks
        
        return response
    
    @staticmethod
    def _export_main_report_pdf(request,comprehensive_data, filename_base):
        """Export comprehensive main report as PDF with separate pages for bank and cash disbursements"""

        from system_manager.utils.numbered_canvas import NumberedCanvas
        export_settings = comprehensive_data.get('export_settings', {})
        
        # Categorize employees by payment method
        bank_employees = []
        cash_employees = []
        bank_totals = {}  # {bank_name: total_amount}
        cash_total = 0
        
        for record in comprehensive_data['employee_records']:
            bank_name = record['bank_name']
            net_salary = record['salary_breakdown']['net_salary']
            
            # Determine payment method
            if bank_name and bank_name.lower() not in ['not available', 'n/a', '', 'cash']:
                payment_method = 'BANK'
                bank_employees.append(record)
                if bank_name not in bank_totals:
                    bank_totals[bank_name] = 0
                bank_totals[bank_name] += net_salary
            else:
                payment_method = 'CASH'
                cash_employees.append(record)
                cash_total += net_salary
        
        grand_total = sum(bank_totals.values()) + cash_total
        
        buffer = io.BytesIO()
        doc = SimpleDocTemplate(
            buffer, 
            pagesize=landscape(A4), 
            rightMargin=15, 
            leftMargin=15, 
            topMargin=20, 
            bottomMargin=50
        )
        
        elements = []
        styles = getSampleStyleSheet()
        
        # Custom styles
        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Heading1'],
            fontSize=18,
            spaceAfter=15,
            alignment=TA_CENTER,
            textColor=colors.black,
            fontName='Helvetica-Bold'
        )
        
        subtitle_style = ParagraphStyle(
            'CustomSubtitle',
            parent=styles['Normal'],
            fontSize=12,
            leading=14,
            alignment=TA_CENTER,
            textColor=colors.grey,
            fontName='Helvetica'
        )
        
        section_title_style = ParagraphStyle(
            'SectionTitle',
            parent=styles['Heading2'],
            fontSize=14,
            spaceAfter=10,
            alignment=TA_LEFT,
            textColor=colors.black,
            fontName='Helvetica-Bold'
        )
        
        # Helper function to create header
        def create_header():
            company = Company.objects.get(name=comprehensive_data['company'])
            
            # Company logo
            if company.logo and os.path.exists(company.logo.path):
                logo = Image(company.logo.path, width=80, height=80)
                logo.hAlign = 'LEFT'
            else:
                logo = Spacer(1, 80)
            
            # Company name
            title = Paragraph(f"{comprehensive_data['company'].upper()}", title_style)
            
            # Nexora logo
            nexora_logo = NumberedCanvas.get_nexora_logo(width=80,height=80)
            
            # Header table
            header_table = Table(
                [[logo, title, nexora_logo]],
                colWidths=[100, doc.width - 200, 100]
            )
            
            header_table.setStyle(TableStyle([
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('ALIGN', (0, 0), (0, 0), 'LEFT'),
                ('ALIGN', (1, 0), (1, 0), 'CENTER'),
                ('ALIGN', (2, 0), (2, 0), 'RIGHT'),
                ('LEFTPADDING', (0, 0), (-1, -1), 0),
                ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                ('TOPPADDING', (0, 0), (-1, -1), 0),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
            ]))
            
            return header_table
        
        # ===== PAGE 1: SUMMARY =====
        elements.append(create_header())
        elements.append(Spacer(1, 5))
        elements.append(Paragraph("Payroll Disbursement Summary", subtitle_style))
        elements.append(Paragraph(f"Period: {comprehensive_data['payroll_name']}", subtitle_style))
        elements.append(Spacer(1, 20))
        
        # Summary text (not in table format)
        summary_style = ParagraphStyle(
            'Summary',
            parent=styles['Normal'],
            fontSize=11,
            leading=16,
            fontName='Helvetica'
        )
        
        summary_bold_style = ParagraphStyle(
            'SummaryBold',
            parent=summary_style,
            fontName='Helvetica-Bold',
            fontSize=12
        )
        
        elements.append(Paragraph(f"Total Employees: <b>{len(comprehensive_data['employee_records'])}</b> | Bank Payments: <b>{len(bank_employees)}</b> | Cash Payments: <b>{len(cash_employees)}</b>", summary_style))
        elements.append(Spacer(1, 20))

        # Create summary table
        summary_table_data = [
            ['Payment Method', 'Amount (BDT)']
        ]

        # Add bank entries
        for bank_name, amount in sorted(bank_totals.items()):
            summary_table_data.append([bank_name, f"{amount:,.2f}"])

        # Add bank subtotal
        summary_table_data.append(['Net Bank Payment', f"{sum(bank_totals.values()):,.2f}"])


        # Add cash entry
        summary_table_data.append(['Cash', f"{cash_total:,.2f}"])
        summary_table_data.append(['Net Cash Payment', f"{cash_total:,.2f}"])


        # Add grand total
        summary_table_data.append(['TOTAL PAYMENT', f"{grand_total:,.2f}"])

        available_width = landscape(A4)[0] - 30
        summary_table = Table(summary_table_data, colWidths=[available_width * 0.5, available_width * 0.5])
        summary_table.setStyle(TableStyle([
            # Header row
            ('BACKGROUND', (0, 0), (-1, 0), colors.seagreen),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 12),
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
            
            # Data rows
            ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 1), (-1, -1), 10),
            ('ALIGN', (0, 1), (0, -1), 'LEFT'),
            ('ALIGN', (1, 1), (1, -1), 'RIGHT'),
            
            # Subtotal rows (Net Bank Payment and Net Cash Payment)
            ('FONTNAME', (0, len(bank_totals) + 1), (-1, len(bank_totals) + 1), 'Helvetica-Bold'),
            ('BACKGROUND', (0, len(bank_totals) + 1), (-1, len(bank_totals) + 1), colors.aliceblue),

            ('FONTNAME', (0, len(bank_totals) + 3), (-1, len(bank_totals) + 3), 'Helvetica-Bold'),
            ('BACKGROUND', (0, len(bank_totals) + 3), (-1, len(bank_totals) + 3), colors.aliceblue),
            
            # Total row
            ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
            ('FONTSIZE', (0, -1), (-1, -1), 12),
            ('BACKGROUND', (0, -1), (-1, -1), colors.lightblue),
            
            ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('TOPPADDING', (0, 0), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
            ('LEFTPADDING', (0, 0), (-1, -1), 10),
            ('RIGHTPADDING', (0, 0), (-1, -1), 10),
        ]))

        elements.append(summary_table)

        # ===== DISBURSEMENT SUMMARY TABLE =====
        elements.append(Spacer(1, 10))
        elements.append(Paragraph("Disbursement Summary", section_title_style))
        elements.append(Spacer(1, 5))

        disbursement_amount = sum(
            r['salary_breakdown']['net_salary']
            for r in comprehensive_data['employee_records']
            if r['payment_info']['is_paid']
        )
        total_disbursed = sum(
            1 for r in comprehensive_data['employee_records']
            if r['payment_info']['is_paid']
        )
        due_amount = grand_total - disbursement_amount

        disbursement_table_data = [
            ['Description', 'Employees', 'Amount (BDT)'],
            ['Total Disbursed', str(total_disbursed), f"{disbursement_amount:,.2f}"],
            ['Due', str(len(comprehensive_data['employee_records']) - total_disbursed), f"{due_amount:,.2f}"],
            ['TOTAL PAYMENT', str(len(comprehensive_data['employee_records'])), f"{grand_total:,.2f}"],
        ]

        disbursement_table = Table(
            disbursement_table_data,
            colWidths=[available_width * 0.4, available_width * 0.2, available_width * 0.4]
        )
        disbursement_table.setStyle(TableStyle([
            # Header row
            ('BACKGROUND', (0, 0), (-1, 0), colors.seagreen),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 12),
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),

            # Data rows
            ('FONTNAME', (0, 1), (-1, -2), 'Helvetica'),
            ('FONTSIZE', (0, 1), (-1, -2), 10),
            ('ALIGN', (0, 1), (0, -2), 'LEFT'),
            ('ALIGN', (1, 1), (1, -2), 'CENTER'),
            ('ALIGN', (2, 1), (2, -2), 'RIGHT'),

            # Total row
            ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
            ('FONTSIZE', (0, -1), (-1, -1), 12),
            ('BACKGROUND', (0, -1), (-1, -1), colors.lightblue),
            ('ALIGN', (0, -1), (0, -1), 'LEFT'),
            ('ALIGN', (1, -1), (1, -1), 'CENTER'),
            ('ALIGN', (2, -1), (2, -1), 'RIGHT'),

            ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('TOPPADDING', (0, 0), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
            ('LEFTPADDING', (0, 0), (-1, -1), 10),
            ('RIGHTPADDING', (0, 0), (-1, -1), 10),
        ]))

        elements.append(disbursement_table)
        
        # ===== PAGE 2: BANK DISBURSEMENT =====
        if bank_employees:
            elements.append(PageBreak())
            elements.append(create_header())
            elements.append(Spacer(1, 10))
            elements.append(Paragraph("Bank Disbursement Summary", section_title_style))
            elements.append(Spacer(1, 10))
            
            available_width = landscape(A4)[0] - 30
            
            header_style = ParagraphStyle(
                'HeaderStyle',
                fontSize=9,
                leading=11,
                alignment=TA_CENTER,
                fontName='Helvetica-Bold',
                textColor=colors.white
            )

            bank_headers = [
                Paragraph('S/N', header_style),
                Paragraph('Employee ID', header_style),
                Paragraph('Employee Name', header_style),
                Paragraph('Location', header_style),
                Paragraph('Designation', header_style),
                Paragraph('Department', header_style),
                Paragraph('Net Salary', header_style),
                Paragraph('Disbursement', header_style),
                Paragraph('Bank Name', header_style),
                Paragraph('Account Number', header_style),
                Paragraph('Remarks', header_style)
            ]
            
            bank_data = [bank_headers]
            
            row_id = 1
            for record in bank_employees:
                bank_data.append([
                    f"{row_id}",
                    Paragraph(str(record['employee_id']), ParagraphStyle('Normal', fontSize=8, leading=10)),
                    Paragraph(record['employee_name'], ParagraphStyle('Normal', fontSize=8, leading=10)),
                    Paragraph(record['location']['name'], ParagraphStyle('Normal', fontSize=8, leading=10)),
                    Paragraph(record['designation']['title'], ParagraphStyle('Normal', fontSize=8, leading=10)),
                    Paragraph(record['department']['name'], ParagraphStyle('Normal', fontSize=8, leading=10)),
                    f"{record['salary_breakdown']['net_salary']:,.0f}",
                    '✓' if record['payment_info']['is_paid'] else '',  # ✅ Position 7 - CORRECT! After Net Salary
                    Paragraph(record['bank_name'], ParagraphStyle('Normal', fontSize=8, leading=10)),
                    Paragraph(str(record['account_number']), ParagraphStyle('Normal', fontSize=8, leading=10)),
                    f""
                ])
                row_id += 1
            
            # Add total row
            bank_data.append([
                'TOTAL','', 
                '', '', '', '', 
                f"{sum(bank_totals.values()):,.0f}",
                '', '', '', ''
            ])

            bank_col_widths = [
                available_width * 0.05,  # S/N
                available_width * 0.08,  # Employee ID
                available_width * 0.13,  # Employee Name
                available_width * 0.11,  # Location
                available_width * 0.11,  # Designation
                available_width * 0.11,  # Department
                available_width * 0.09,  # Net Salary
                available_width * 0.06,  # Disbursement (position 7)
                available_width * 0.09,  # Bank Name
                available_width * 0.10,  # Account Number
                available_width * 0.07   # Remarks
            ]
            
            bank_table = Table(bank_data, colWidths=bank_col_widths, repeatRows=1)
            bank_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.seagreen),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('FONTNAME', (0, 1), (-1, -2), 'Helvetica'),
                ('FONTSIZE', (0, 1), (-1, -2), 8),
                
                # Column alignments for data rows
                ('ALIGN', (0, 1), (0, -2), 'CENTER'),  # S/N - center
                ('ALIGN', (1, 1), (5, -2), 'LEFT'),    # Employee ID to Department - left
                ('ALIGN', (6, 1), (6, -2), 'RIGHT'),   # Net Salary - right
                ('ALIGN', (7, 1), (7, -2), 'CENTER'),  # Disbursement ✓ - CENTER
                ('ALIGN', (8, 1), (-1, -2), 'LEFT'),   # Bank Name, Account, Remarks - left
                
                ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                ('TOPPADDING', (0, 0), (-1, -1), 6),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
                ('LEFTPADDING', (0, 0), (-1, -1), 4),
                ('RIGHTPADDING', (0, 0), (-1, -1), 4),
                
                # Total row formatting
                ('SPAN', (0, -1), (5, -1)),   # Span TOTAL across first 6 columns
                ('SPAN', (7, -1), (10, -1)),  # Span amount across remaining columns
                ('BACKGROUND', (0, -1), (-1, -1), colors.lightblue),
                ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
                ('FONTSIZE', (0, -1), (-1, -1), 9),
                ('ALIGN', (0, -1), (0, -1), 'LEFT'),   # Left align TOTAL text
                ('ALIGN', (6, -1), (6, -1), 'RIGHT'),  # Right align total amount
            ]))
            
            elements.append(bank_table)
        
        # ===== PAGE 3: CASH DISBURSEMENT =====
        if cash_employees:
            elements.append(PageBreak())
            elements.append(create_header())
            elements.append(Spacer(1, 10))
            elements.append(Paragraph("Cash Disbursement Summary", section_title_style))
            elements.append(Spacer(1, 10))
            
            available_width = landscape(A4)[0] - 30
            
            header_style = ParagraphStyle(
                'HeaderStyle',
                fontSize=9,
                leading=11,
                alignment=TA_CENTER,
                fontName='Helvetica-Bold',
                textColor=colors.white
            )

            cash_headers = [
                Paragraph('S/N', header_style),
                Paragraph('Employee ID', header_style),
                Paragraph('Employee Name', header_style),
                Paragraph('Location', header_style),
                Paragraph('Designation', header_style),
                Paragraph('Department', header_style),
                Paragraph('Net Salary', header_style),
                Paragraph('Disbursement', header_style),
                Paragraph('Remarks', header_style)
            ]
            
            cash_data = [cash_headers]
            row_id = 1
            for record in cash_employees:
                cash_data.append([
                    f"{row_id}",
                    Paragraph(str(record['employee_id']), ParagraphStyle('Normal', fontSize=8, leading=10)),
                    Paragraph(record['employee_name'], ParagraphStyle('Normal', fontSize=8, leading=10)),
                    Paragraph(record['location']['name'], ParagraphStyle('Normal', fontSize=8, leading=10)),
                    Paragraph(record['designation']['title'], ParagraphStyle('Normal', fontSize=8, leading=10)),
                    Paragraph(record['department']['name'], ParagraphStyle('Normal', fontSize=8, leading=10)),
                    f"{record['salary_breakdown']['net_salary']:,.0f}",
                    '✓' if record['payment_info']['is_paid'] else '',
                    f""
                ])
                row_id += 1
            
            # Add total row
            cash_data.append([
                'TOTAL','', 
                '', '', '', '', 
                f"{cash_total:,.0f}",
                '',''
            ])
                        
            cash_col_widths = [
                available_width * 0.05,  # S/N
                available_width * 0.10,  # Employee ID
                available_width * 0.18,  # Employee Name
                available_width * 0.12,  # Location
                available_width * 0.12,  # Designation
                available_width * 0.12,  # Department
                available_width * 0.15,  # Net Salary
                available_width * 0.06,
                available_width * 0.11   # Remarks
            ]

            cash_table = Table(cash_data, colWidths=cash_col_widths, repeatRows=1)
            cash_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.seagreen),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('FONTNAME', (0, 1), (-1, -2), 'Helvetica'),
                ('FONTSIZE', (0, 1), (-1, -2), 8),
                
                # Column alignments for data rows
                ('ALIGN', (0, 1), (0, -2), 'CENTER'),  # S/N - center
                ('ALIGN', (1, 1), (5, -2), 'LEFT'),    # Employee ID to Department - left
                ('ALIGN', (6, 1), (6, -2), 'RIGHT'),   # Net Salary - right
                ('ALIGN', (7, 1), (7, -2), 'CENTER'),  # Disbursement ✓ - CENTER
                ('ALIGN', (8, 1), (8, -2), 'LEFT'),    # Remarks - left
                
                ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                ('TOPPADDING', (0, 0), (-1, -1), 6),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
                ('LEFTPADDING', (0, 0), (-1, -1), 4),
                ('RIGHTPADDING', (0, 0), (-1, -1), 4),
                
                # Total row formatting
                ('SPAN', (0, -1), (5, -1)),  # Span TOTAL across first 6 columns
                ('SPAN', (7, -1), (8, -1)),  # Span amount across remaining columns
                ('BACKGROUND', (0, -1), (-1, -1), colors.lightblue),
                ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
                ('FONTSIZE', (0, -1), (-1, -1), 9),
                ('ALIGN', (0, -1), (0, -1), 'LEFT'),   # Left align TOTAL text
                ('ALIGN', (6, -1), (6, -1), 'RIGHT'),  # Right align total amount
            ]))
            
            elements.append(cash_table)
        
        # Build PDF
        try:
            doc.build(elements, canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, request=request, **kwargs))
        except Exception as e:
            print(f"Main report PDF build failed: {e}")
            return None
        
        buffer.seek(0)
        response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.pdf"'
        response['Access-Control-Expose-Headers'] = 'Content-Disposition'
        
        return response
    
    @staticmethod
    def generate_total(record):
        
        amount = Decimal('0.00')
        for k,v in record.items():
            amount += Decimal(v)
        return amount
    
    @staticmethod
    def format_hours_minutes(decimal_hours):

        if not decimal_hours or decimal_hours == 0:
            return "0 hr 0 mint"
        
        hours = int(decimal_hours)
        minutes = int((decimal_hours - hours) * 60)
        
        # Handle singular/plural
        hour_text = "hr" if hours == 1 else "hrs"
        minute_text = "min" if minutes == 1 else "mints"
        
        if hours == 0:
            return f"{minutes} {minute_text}"
        elif minutes == 0:
            return f"{hours} {hour_text}"
        else:
            return f"{hours} {hour_text} {minutes} {minute_text}"
        
    @staticmethod   
    def abbreviate_column_name(name, max_length=4):

        if len(name) <= max_length:
            return name
        
        # Common abbreviations
        abbreviations = {
            'Casual Leave': 'CL',
            'Sick Leave': 'SL',
            'Annual Leave':'AL',
        }
        
        # Check if we have a predefined abbreviation
        if name in abbreviations:
            return abbreviations[name]
        
        # Remove common words and abbreviate
        remove_words = ['allowance', 'deduction', 'leave', 'tax', 'fund', 'insurance']
        name_clean = name.lower()
        
        for word in remove_words:
            name_clean = name_clean.replace(word, '')
        
        # Clean up spaces and get meaningful parts
        words = [w.strip() for w in name_clean.split() if w.strip()]
        
        if not words:
            # Fallback: take first few characters of original name
            return name[:max_length].upper()
        
        if len(words) == 1:
            # Single word: take first characters
            return words[0][:max_length].upper()
        
        # Multiple words: take first letter of each word
        abbreviation = ''.join([w[0] for w in words])
        
        # If still too long, truncate
        if len(abbreviation) > max_length:
            abbreviation = abbreviation[:max_length]
        
        return abbreviation.upper()
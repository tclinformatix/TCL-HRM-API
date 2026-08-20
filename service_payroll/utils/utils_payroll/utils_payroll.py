from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
from typing import Dict, List, Tuple
from django.db.models import Sum, Q, Count
from django.db import transaction
from django.utils import timezone
from rest_framework import status
from employee.models import EmployeeBasicInformation,EmployeeInvestments,EmployeeBankInformation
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
from attendance.models import AttendanceRecord
from ..utils_tax import TaxCalculationService
from ..utils_workhours import get_employee_salary_for_the_month,get_pay_period_holidays_count,get_other_holidays_count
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
from mess_fooding.models import MessFoodingDebited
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
    get_paid_window,
    get_salary_structure_for_period,
    validate_employees_for_pay_period,
)
from service_payroll.serializers import PayrollRunListSerializer,PayrollRunSerializer
from service_payroll.models import LoanRepayment
from signatory_bridge.client import ERPSignatoryClient
from django.utils.timezone import localtime, now
from django.conf import settings

CHUNK_SIZE = 50
CHUNK_STAGGER_SECONDS = 30

class PayrollUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request

    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        pay_period = self.request.query_params.get("pay_period","false")
        employee = self.request.query_params.get("employee","false")
        payroll_run = self.request.query_params.get("payroll_run","false")

        if static == "true":
            companies,locations = PrivateUserData._get_user_company_and_location(self.request)
            builder.add_choices("export_type",{'payroll_report':"Payroll Report",'disbursement_report':"Disbursement Report",
                                               'location_wise_report':"Location Breakdown Report",'tax_breakdown':"Tax Breakdown",
                                               'compare_payroll':"Compare Payrolls"})
            builder.add_choices("status",PayrollRun.STATUS_CHOICES)
            builder.add_serializer("locations",locations,CompanyLocationListSerializer)
            builder.add_serializer("companies",companies,CompanyListSerializer)
        if pay_period == "true":
            builder.add_pay_period()
        if employee == "true":
            builder.add_employee()
        if payroll_run == "true":
            builder.add_payroll_run()

        return builder.build()

    def fetch_all(self):
        try:
            company_id = self.request.query_params.get("company_id")
            location_id = self.request.query_params.get('location_id')
            status_filter = self.request.query_params.get('status')
            pay_period = self.request.query_params.get('pay_period_id')
            start_date = self.request.query_params.get('start_date')
            end_date = self.request.query_params.get('end_date')
            search = self.request.query_params.get('search')

            if not company_id:
                raise ValidationError("Company ID is required")

            if location_id:
                PrivateUserData.can_action(self.request,company_id,location_id)
            else:
                PrivateUserData.can_action(self.request,company_id)

            queryset = PayrollRun.objects.filter(company__id=company_id)
            if location_id:
                queryset = queryset.filter(location__id=location_id)
            if status_filter:
                queryset = queryset.filter(status=status_filter)
            if pay_period:
                queryset = queryset.filter(pay_period__id=pay_period)
            if start_date:
                queryset = queryset.filter(pay_period__start_date__gte=start_date)
            if end_date:
                queryset = queryset.filter(pay_period__end_date__lte=end_date)
            if search:
                queryset = queryset.filter(
                    Q(run_name__icontains=search) |
                    Q(pay_period__period_name__icontains=search)
                )

            queryset = queryset.order_by('-created_at')
            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = PayrollRunListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
    
            return data
        except Exception:
            raise

    def details(self,pk):
        try:
            payroll = PayrollRun.objects.select_related('company').get(pk=pk)
            PrivateUserData.can_action(self.request,payroll.company.pk)
            return PayrollRunSerializer(payroll,context={'request':self.request}).data
        except Exception:
            raise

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

        employee_ids_already_in_pay_period = (
            PayrollRecord.objects
            .filter(payroll_run__pay_period=pay_period)
            .exclude(payroll_run__status='CANCELLED')
            .values_list('employee_id', flat=True)
        )

        base_queryset = (
            annotate_exit_date(EmployeeBasicInformation.objects)
            .annotate(
                effective_location=Coalesce(
                    'employee_salary_location',
                    'employee_working_location'
                )
            )
            .filter(
                employee_company=company,
                effective_location__in=locations,
                employee_status__in=[
                    'Active',
                    'Resigned',
                    'On Leave',
                    'Retired',
                    'Terminated'
                ]
            )
            .filter(employment_overlap_filter(pay_period))
            .exclude(pk__in=employee_ids_already_in_pay_period)
            .select_related(
                'employee_department',
                'employee_designation',
                'employee_working_location',
                'employee_salary_location'
            )
            .distinct()
        )
        if search:
            base_queryset = base_queryset.filter(
                Q(employee_id__icontains=search) |
                Q(employee_first_name__icontains=search) |
                Q(employee_middle_name__icontains=search) |
                Q(employee_last_name__icontains=search)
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

        return company, pay_period, base_queryset, company_employees_with_salary_structure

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
            )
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
                base_queryset,
                company_employees_with_salary_structure,
            ) = self._resolve_payroll_verification_context()

            employee_ids_with_salary_structure = set(
                company_employees_with_salary_structure.values_list('pk', flat=True)
            )

            # The complement of the included set: same company, locations,
            # status and employment-period eligibility as base_queryset, minus
            # everyone who has a salary structure covering the pay period.
            # Search and the already-in-pay-period exclusion are already applied
            # by _resolve_payroll_verification_context.
            company_employees_excluded = (
                base_queryset
                .exclude(pk__in=employee_ids_with_salary_structure)
                .order_by('employee_id')
            )

            paginator = Pagination()
            page = paginator.paginate_queryset(company_employees_excluded, self.request)
            excluded_employees = [
                self._serialize_verification_employee(emp)
                for emp in page
            ]
            return paginator.get_paginated_response(excluded_employees)
        except Exception:
            raise

    @transaction.atomic
    def create_payroll_run(self):
        try:
            PrivateUserData.can_action(self.request,self.request.data.get('company'))
            serializer = PayrollRunSerializer(data=self.request.data,context={'request':self.request})
            if serializer.is_valid():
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
    def _assert_employees_eligible(pay_period, employees):
        """Reject employees who cannot be paid for this pay period.

        The verify endpoints are only a preview - the client POSTs an arbitrary
        employee list, so eligibility has to be enforced here too.
        """
        if not pay_period or not employees:
            return

        ineligible = validate_employees_for_pay_period(pay_period, employees)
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

            if serializer.is_valid():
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
            employees_with_loans_remaining = EmployeeLoan.objects.filter(employee__employee_company__id=company_id,
                                                                         remaining_balance__gt=0,status__in=EmployeeLoan.RECOVERABLE_STATUSES).select_related('employee','employee__employee_company','employee__employee_designation').distinct()
            employee_with_loans = {}
            for i,v in enumerate(employees_with_loans_remaining):
                employee_with_loans[i] = {
                    'emloyee_id':v.employee.employee_id,
                    'employee_full_name':v.employee.employee_full_name(),
                    'employee_company_name':v.employee.employee_company.name,
                    'employee_designation_name':v.employee.employee_designation.title,
                    'employee_department_name':v.employee.employee_department.name,
                    'employee_working_location_name':v.employee.employee_working_location.name,
                }
            return employee_with_loans
        except Exception:
            raise

    def fetch_payroll_run_employees(self):
        try:
            payroll_run_id = self.request.query_params.get('payroll_run_id')
            if not payroll_run_id:
                raise ValidationError("Payroll Run ID is required")
            
            payroll_run = PayrollRun.objects.select_related('company').get(pk=payroll_run_id)
            PrivateUserData.can_action(self.request,payroll_run.company.pk)  
            payroll_employees = payroll_run.employees.select_related('employee_designation','employee_department').all()
            payroll_employee_data = {}
            for _ in payroll_employees:
                record = PayrollRecord.objects.filter(payroll_run=payroll_run,employee=_).first()
                payroll_employee_data[_.employee_id] = {
                    'payroll_run': payroll_run.run_name,
                    'pay_period':payroll_run.pay_period.period_name,
                    'employee_full_name': _.employee_full_name(),
                    'employee_designation':_.employee_designation.title if _.employee_designation else None,
                    'employee_department':_.employee_department.name if _.employee_department else None,
                    'is_paid': record.is_paid if record else False
                    }
            return payroll_employee_data
        except Exception:
            raise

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

            # Reset loans
            loan_repayments = LoanRepayment.objects.filter(
                pay_period = payroll_run.pay_period
            )
            for repayment in loan_repayments:
                loan = repayment.loan
                loan.total_paid -= repayment.amount_paid
                loan.remaining_balance += repayment.amount_paid
                if loan.status == 'COMPLETED' and loan.remaining_balance > 0:
                    loan.status = 'APPROVED'
                loan.save()
            loan_repayments.delete()

            advance_recoveries = AdvanceRecovery.objects.filter(
                pay_period = payroll_run.pay_period
            )
            for recovery in advance_recoveries:
                advance = recovery.advance
                advance.total_recovered -= recovery.amount_recovered
                # remaining_balance will be recalculated by save()
                new_remaining = advance.advance_amount - advance.total_recovered
                if advance.status == 'RECOVERED' and new_remaining > 0:
                    advance.status = 'PAID'
                advance.save()
            advance_recoveries.delete()

            # Clear existing payroll records if recalculating or from scratch
            payroll_run.payroll_records.all().delete()
            payroll_run.payroll_records_system_generated.all().delete()
            if TaxDetails.objects.filter(payroll_run=payroll_run).exists():
                TaxDetails.objects.filter(payroll_run=payroll_run).delete()
            

            # Initialize totals
            calculation_summary = {
                'total_employees': 0,
                'total_gross_pay': Decimal('0.00'),
                'total_deductions': Decimal('0.00'),
                'total_net_pay': Decimal('0.00'),
                'calculation_errors': []
            }

            for employee, reason in ineligible_employees:
                message = f"Skipped employee {employee.employee_id}: {reason}"
                calculation_summary['calculation_errors'].append(message)
                errors.append(message)

            fiscal_start_year = ""
            fiscal_end_year = ""
            # Calculate payroll for each employee
            for employee in employees:
                if employee.pk in ineligible_employee_ids:
                    continue
                override_rebate=False
                skip_loan = False
                payroll_settings = PayrollSettings.objects.get(company=employee.employee_company)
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
                        calculation_summary['total_deductions'] += payroll_record.total_deductions
                        calculation_summary['total_net_pay'] += payroll_record.net_salary

                    else:
                        calculation_summary['calculation_errors'].append(
                            f"Failed to calculate payroll for employee {employee.employee_id}: No active salary structure"
                        )
                        errors.append(f"No salary Structure for employee : {employee.employee_id}")
                except Exception as e:
                    calculation_summary['calculation_errors'].append(
                        f"Error calculating payroll for employee {employee.employee_id}: {str(e)}"
                    )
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
            payroll_run.total_deductions = calculation_summary['total_deductions']
            payroll_run.total_net_pay = calculation_summary['total_net_pay']
            #storing system generated copy
            payroll_run.total_employees_system_generated = calculation_summary['total_employees']
            payroll_run.total_gross_pay_system_generated = calculation_summary['total_gross_pay']
            payroll_run.total_deductions_system_generated = calculation_summary['total_deductions']
            payroll_run.total_net_pay_system_generated = calculation_summary['total_net_pay']

            payroll_run.status = 'CALCULATED'
            payroll_run.calculation_completed_at = timezone.now()
            payroll_run.include_overtime = include_overtime
            payroll_run.include_bonuses = include_bonuses
            payroll_run.include_loans = include_loans
            payroll_run.include_advances = include_advances
            payroll_run.save()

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
    
    
    @transaction.atomic
    def mark_as_paid(self,request,payroll_run,employee_ids,payment_date,send_emails,
                     erp_bank_account_id=None):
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
        """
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
            records_to_pay = list(
                PayrollRecord.objects
                .filter(payroll_run=payroll_run, employee__in=requested_employees, is_paid=False)
                .select_related('employee')
                .order_by('employee__employee_id')
            )
            if not records_to_pay:
                return

            self._post_disbursement_to_erp(
                payroll_run, records_to_pay, payment_date, erp_bank_account_id,
            )

            # Read once, outside the loop. It used to be bound inside it, so a call where
            # every record was already paid raised NameError at the send-emails check below.
            environment = os.environ.get('PROJECT_ENVIRONMENT')

            email_payloads = []
            for email_index, payroll_record in enumerate(records_to_pay):
                employee = payroll_record.employee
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
                payroll_record.is_paid = True
                payroll_record.payment_date = payment_date
                payroll_record.save()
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

            payroll_records_paid = PayrollRecord.objects.filter(payroll_run=payroll_run,is_paid=True)
            payroll_employee_counts = payroll_employees.count()
            payroll_records_paid_counts = payroll_records_paid.count()

            if payroll_employee_counts == payroll_records_paid_counts:
                payroll_run.status = 'PAID'
                payroll_run.save()

        except (ERPAccountingError, DjangoValidationError, DRFValidationError):
            # Let these through with their message intact. ERP's text names the account to
            # set or the employees to assign; wrapping it in "Error marking payroll as paid:"
            # buries the only part anyone can act on.
            raise
        except Exception as e:
            raise Exception(f"Error marking payroll as paid: {str(e)}")

    def _post_disbursement_to_erp(self, payroll_run, records_to_pay, payment_date,
                                  erp_bank_account_id=None):
        """
        Post the disbursement voucher for this batch, and record what came back.

        Called before any is_paid write, inside mark_as_paid's transaction, so a refusal
        here leaves the payroll untouched.

        The reference row is written in the same transaction as the payment. If a later
        failure rolls both back while ERP has already committed the voucher, the retry sends
        an identical payload — same employees, same date, therefore the same batch_seq — and
        ERP returns the voucher it already has rather than posting a second one.

        No FAILED reference row is written on the way out, unlike the accrual task. Nothing
        would survive to read it — the write would be inside the transaction that is about to
        roll back — and nothing needs to: this call is synchronous, so the error reaches the
        person who pressed pay, in their own response, immediately. The FAILED row exists for
        the accrual precisely because no one is watching that one.
        """
        from service_payroll.models import ERPVoucherReference
        from service_payroll.utils._utils_erp_accounting.utils_erp_accounting_client import (
            ERPAccountingClient,
        )
        from service_payroll.utils._utils_erp_accounting.utils_payroll_accounting import (
            build_disbursement_payload,
        )
        from service_payroll.utils._utils_erp_accounting.utils_voucher_reference import (
            disbursement_source_id, record_posted,
        )

        payload = build_disbursement_payload(
            payroll_run, records_to_pay, payment_date, erp_bank_account_id,
        )
        response = ERPAccountingClient().post_disbursement(payload)

        record_posted(
            source_type=ERPVoucherReference.SOURCE_PAYROLL_DISB,
            source_id=disbursement_source_id(payroll_run.pk, payload['batch_seq']),
            response=response, company=payroll_run.company,
        )
        return response

    def _recalculate_payroll_run_totals(self, payroll_run):

        records = payroll_run.payroll_records.all()
        
        payroll_run.total_employees = records.count()
        payroll_run.total_gross_pay = Decimal(sum(record.gross_salary for record in records)).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        payroll_run.total_deductions = Decimal(sum(record.total_deductions for record in records)).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        payroll_run.total_net_pay = Decimal(sum(record.net_salary for record in records)).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        
        # Validate payroll run totals
        calculated_net_total = payroll_run.total_gross_pay - payroll_run.total_deductions
        if abs(calculated_net_total - payroll_run.total_net_pay) > Decimal('0.50'):  # Allow small rounding differences
            print(f"WARNING: Payroll run total mismatch - "
                f"Gross ({payroll_run.total_gross_pay}) - Deductions ({payroll_run.total_deductions}) = {calculated_net_total} "
                f"but Total Net Pay is {payroll_run.total_net_pay}")
        
        payroll_run.save()
        
        print(f"Payroll run totals recalculated: {payroll_run.total_employees} employees, "
            f"Gross: {payroll_run.total_gross_pay}, Net: {payroll_run.total_net_pay}")
        
    def _export_hierarchical_excel(self, hierarchical_data, filename_base):
        """
        Export payroll data to Excel with single header row for bulk update compatibility
        """
        
        # Define non-editable columns for bulk update
        non_editable_columns = {
            'S/N', 'Employee ID', 'Name', 'Designation', 'Joining Date',
            'Work Days',
            'Gross Salary', 'Total Days', 'Holiday', 'Overtime Hours',
            'Total Benefits', 'Gross Pay', 'Total Income', 'Adjust',
            'Total Deductions', 'Net Wages', 'Total Leave', 'Total Outstanding'
        }
        
        # Add non-editable patterns
        non_editable_patterns = ['Paid Outstanding','Leave']
        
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
        
        # 7. Attendance Deductions
        attendance_ded_cols = []
        for col in all_columns:
            if col in ['Absent Deduction', 'Late Deduction']:
                attendance_ded_cols.append(col)
        ordered_columns.extend(sorted(attendance_ded_cols))
        
        # 8. Total Income
        if 'Total Income' in all_columns:
            ordered_columns.append('Total Income')
        
        # 9. Other Deductions (dynamic)
        other_deductions_cols = []
        for col in all_columns:
            if col in ['Monthly Tax', 'Personal Loan', 'Mess Fooding']:
                other_deductions_cols.append(col)
            elif col.startswith('Paid Outstanding'):
                other_deductions_cols.append(col)
            elif any(keyword in col.lower() for keyword in ['tax', 'loan', 'mess', 'deduction']) and \
                col not in attendance_ded_cols and col not in ['Total Deductions'] and col not in ordered_columns:
                other_deductions_cols.append(col)
        
        other_deductions_cols = sorted(other_deductions_cols)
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
        outstanding_cols = sorted(outstanding_cols)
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
    def update_payroll_record_calculation(record_data):
        
        try:
            with transaction.atomic():
                pk = record_data.get('id')
                if not pk:
                    raise serializers.ValidationError(f"Missing 'id' in record: {record_data}")
                
                skip_loan = False
                    
                payroll_record = get_object_or_404(PayrollRecord, pk=pk)
                base_salary = Decimal(str(record_data['base_salary'])) if record_data.get('base_salary') is not None else payroll_record.base_salary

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

                # Restore previously paid outstanding amounts
                previously_paid_outstanding = OutstandingDeductions.objects.filter(
                    employee=employee, 
                    total_outstanding__gte=0
                ).exclude(payroll_run=payroll_run)

                for outstanding_record in previously_paid_outstanding:
                    updated_payment_history = []
                    amount_to_restore = Decimal('0.00')
                    
                    for payment in outstanding_record.payment_history:
                        if payment.get('payroll_run_id') == payroll_run.pk:
                            # Restore the amount that was paid in this payroll run
                            amount_paid = Decimal(str(payment.get('amount_paid', 0)))
                            amount_to_restore += amount_paid
                            
                            # Restore outstanding amounts for each item
                            for key, value in payment.items():
                                if key not in ['payroll_run_id', 'amount_paid', 'remaining_amount']:
                                    # Extract the outstanding key and restore amount
                                    if 'old amount:' in str(value) and 'new amount:' in str(value):
                                        old_amount = float(str(value).split('old amount: ')[1].split(',')[0])
                                        outstanding_record.outstanding[key] = old_amount 
                        else:
                            # Keep payment history for other payroll runs
                            updated_payment_history.append(payment)
                    
                    if amount_to_restore > 0:
                        outstanding_record.total_outstanding = Decimal(float(outstanding_record.total_outstanding) + float(amount_to_restore))
                        outstanding_record.payment_history = updated_payment_history
                        outstanding_record.save()

                # Extract working data from input
                working_data = {
                    'total_days_in_the_month': payroll_record.total_days_in_the_month,
                    'total_working_days': record_data.get('total_working_days', 0),
                    'weekly_holidays': payroll_record.weekly_holidays,
                    'special_holidays': payroll_record.special_holidays,
                    'days_worked': payroll_record.days_worked,
                    'days_present': record_data.get('days_present', 0),
                    'days_absent': record_data.get('days_absent', 0),
                    'days_on_leave': record_data.get('days_on_leave', 0),
                    'days_late': record_data.get('days_late', 0),
                    'days_half_day': record_data.get('days_half_day', 0),
                }
                
                # Validate working days
                if (working_data['days_present'] + working_data['days_late'] + 
                    working_data['days_half_day']) > working_data['total_working_days']:
                    raise serializers.ValidationError(
                        "Sum of all present, late and half days cannot exceed total working days."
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
                    months_in_fiscal_year=months_in_fiscal_year, annual=False)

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

                # Calculate attendance deductions
                absent_and_late_data = get_employee_salary_for_the_month(
                    employee, working_data, payroll_settings.allow_late_penalty, payroll_record.payroll_run
                )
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
                
                # User-modified deduction amounts (these are the DESIRED amounts, not necessarily payable)
                user_regular_deductions = record_data.get('regular_deductions', {})
                user_loan_deductions = record_data.get('loan_deductions', {}) if payroll_run.include_loans and not skip_loan else {}
                user_advance_deductions = record_data.get('advance_deductions', {}) if payroll_run.include_advances else {}
                user_outstanding_deduction_for_current_month = record_data.get('outstanding_deductions_for_current_month',{})
                user_absent_late_deductions = record_data.get('attendance_deductions',{})

                # The client echoes back the amounts persisted on the record, and what is
                # persisted is what the salary could actually cover - not what was asked
                # for. A deduction that was short-paid on the previous run therefore comes
                # back as the capped figure and would silently become the new "desired"
                # amount, so the shortfall could never be recovered even once the salary
                # grew enough (e.g. Mess Fooding capped at 18,336 with 59 carried forward
                # stayed at 18,336 after the attendance correction freed up money).
                # Add the carried-forward remainder back so the originally requested
                # amount is the one put through the waterfall again. A figure the user
                # genuinely edited differs from the persisted one and is left untouched.
                user_regular_deductions = PayrollUtils._restore_carried_forward_deductions(
                    user_amounts=user_regular_deductions,
                    persisted_amounts=payroll_record.regular_deductions or {},
                    persisted_outstanding=payroll_record.outstanding_deductions_for_current_month or {},
                    calculated_amounts=original_regular_deduction_dict,
                )

                tax_restored_from_carry_forward = False
                if payroll_settings.tax_calculation_enabled and not payroll_settings.auto_calculate_tax:
                    fixed_tax_record = EmployeeTax.objects.filter(company=payroll_run.company, employee=employee).first()
                    fixed_tax_amount = fixed_tax_record.amount if fixed_tax_record else Decimal('0.00')
                    tax_deductions_dict = {'Monthly Tax': float(fixed_tax_amount)}
                    remaining_tax_dict = {}
                else:
                    tax_deductions_dict = record_data.get('tax_deductions', {}) if payroll_settings.tax_calculation_enabled else {}
                    remaining_tax_dict = record_data.get('remaining_amount_after_company_tax_policy', {}) if payroll_settings.tax_calculation_enabled else {}

                    # Only the tax that fitted into the salary is persisted on the record,
                    # so a run that carried tax forward leaves behind a smaller figure than
                    # was actually due - and that is what the client echoes back here. Add
                    # the carried-forward remainder back so the full amount goes through
                    # the waterfall again; whatever still cannot be deducted is carried
                    # forward afresh. A figure the user genuinely edited differs from the
                    # persisted one and is left untouched. Loan and advance deliberately
                    # keep the echoed (client modified) amount instead.
                    restored_tax_deductions_dict = PayrollUtils._restore_carried_forward_tax(
                        user_tax=tax_deductions_dict,
                        persisted_tax=payroll_record.tax_deductions or {},
                        persisted_outstanding=payroll_record.outstanding_deductions_for_current_month or {},
                    )
                    tax_restored_from_carry_forward = restored_tax_deductions_dict != tax_deductions_dict
                    tax_deductions_dict = restored_tax_deductions_dict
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

                # Tax components
                monthly_tax = Decimal(str(tax_deductions_dict.get('Monthly Tax', 0)))
                remaining_tax = Decimal(str(remaining_tax_dict.get('Remaining Tax After Company Policy', 0)))
                
                total_allowances += remaining_tax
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

                        # Override with user-specified amounts if provided
                        if tax_deductions_dict:
                            monthly_tax = Decimal(str(tax_deductions_dict.get('Monthly Tax')))
                            remaining_tax = Decimal(str(remaining_tax_dict.get('Remaining Tax After Company Policy', tax_data['monthly_remaining_tax'])))

                            # Update the final tax line items with user amounts
                            for item in tax_data['line_items']:
                                if item['line_item_type'].startswith('MONTHLY-TAX-'):
                                    item['amount'] = monthly_tax
                                    item['explanation'] += (
                                        ' (Carried Forward Tax Restored)'
                                        if tax_restored_from_carry_forward
                                        else ' (User Modified)'
                                    )
                                elif item['line_item_type'].startswith('MONTHLY-REMAINING-TAX-'):
                                    item['amount'] = remaining_tax
                                    item['explanation'] += ' (User Modified)'
                        else:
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
                                'description': PayrollUtils.MONTHLY_TAX_DESCRIPTION,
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
                
                # Process attendance deductions
                attendance_line_items = monthly_salary_line_items.copy()
                if user_absent_late_deductions:
                    user_to_system_mapping = {
                        'Absent Deduction': 'Absent Deduction',
                        'Late Deduction': 'Late Deduction'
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

                items_to_remove = []
                for item in attendance_line_items:
                    if not carry_forward and net_salary > Decimal('0.00'):
                        if net_salary - item['amount'] < Decimal('0.00'):
                            actual_amount = item['amount']
                            amount_paid = net_salary
                            item['amount'] = amount_paid
                            item['explanation'] = f"Actual deduction amount - {actual_amount}. Deduction - {item['description']} is more than net monthly salary remaining this month. Amount to be paid this month for this deduction - {amount_paid}/-. Remaining amount of, {actual_amount - amount_paid} for this deduction is carried forward for next month"
                            item['formula'] = None
                            carry_forward = True
                            total_deductions += amount_paid
                            net_salary -= amount_paid
                            
                            outstanding_dict[f"Outstanding {item['description']}"] = float(actual_amount - amount_paid)
                            total_outstanding += Decimal(actual_amount - amount_paid)
                        else:
                            net_salary -= item['amount']
                            total_deductions += item['amount']
                    else:
                        outstanding_dict[f"Outstanding {item['description']}"] = float(item['amount'])
                        total_outstanding += item['amount']
                        items_to_remove.append(item)

                attendance_line_items = [i for i in attendance_line_items if i not in items_to_remove]

                # Process regular (dynamic) deductions first of the money deductions:
                # Mess Fooding and friends outrank tax, loan repayment and advance recovery.
                deduction_line_items = convert_dict_to_line_items(user_regular_deductions,'MONTHLY-DEDUCTION',original_deduction_references,'deduction_type')
                items_to_remove = []
                for item in deduction_line_items:
                    if not carry_forward and net_salary > Decimal('0.00'):
                        if net_salary - item['amount'] < Decimal('0.00'):
                            actual_amount = item['amount']
                            amount_paid = net_salary
                            item['amount'] = amount_paid
                            item['explanation'] = f"Actual deduction amount - {actual_amount}. Deduction - {item['description']} is more than net monthly salary remaining this month. Amount to be paid this month for this deduction - {amount_paid}/-. Remaining amount of, {actual_amount - amount_paid} for this deduction is carried forward for next month"
                            item['formula'] = None
                            carry_forward = True
                            total_deductions += amount_paid
                            net_salary -= amount_paid
                            
                            outstanding_dict[f"Outstanding {item['description']}"] = float(actual_amount - amount_paid)
                            total_outstanding += Decimal(actual_amount - amount_paid)
                        else:
                            net_salary -= item['amount']
                            total_deductions += item['amount']
                    else:
                        outstanding_dict[f"Outstanding {item['description']}"] = float(item['amount'])
                        total_outstanding += item['amount']
                        items_to_remove.append(item)

                deduction_line_items = [i for i in deduction_line_items if i not in items_to_remove]

                # Process tax after the dynamic deductions and before loan/advance recovery.
                tax_waterfall = PayrollUtils._apply_monthly_tax_deduction(
                    tax_data['line_items'] if payroll_settings.tax_calculation_enabled else [],
                    net_salary, total_deductions, total_outstanding, outstanding_dict, carry_forward
                )
                tax_line_items = tax_waterfall['line_items']
                net_salary = tax_waterfall['net_salary']
                total_deductions = tax_waterfall['total_deductions']
                total_outstanding = tax_waterfall['total_outstanding']
                carry_forward = tax_waterfall['carry_forward']
                carried_forward_tax_keys = tax_waterfall['outstanding_keys']

                # Process loan deductions
                loan_line_items = convert_dict_to_line_items(user_loan_deductions, 'MONTHLY-LOAN',original_loan_references,'loan')
                items_to_remove = []
                for item in loan_line_items:
                    if not carry_forward and net_salary > Decimal('0.00'):
                        if net_salary - item['amount'] < Decimal('0.00'):
                            actual_amount = item['amount']
                            amount_paid = net_salary
                            item['amount'] = amount_paid
                            item['explanation'] = f"Actual deduction amount - {actual_amount}. Deduction - {item['description']} is more than net monthly salary remaining this month. Amount to be paid this month for this deduction - {amount_paid}/-. Remaining amount of, {actual_amount - amount_paid} for this deduction is carried forward for next month"
                            item['formula'] = None
                            carry_forward = True
                            total_deductions += amount_paid
                            net_salary -= amount_paid

                            outstanding_dict[f"Outstanding {item['description']}"] = float(actual_amount - amount_paid)
                            total_outstanding += Decimal(actual_amount - amount_paid)
                        else:
                            net_salary -= item['amount']
                            total_deductions += item['amount']
                    else:
                        outstanding_dict[f"Outstanding {item['description']}"] = float(item['amount'])
                        total_outstanding += item['amount']
                        items_to_remove.append(item)

                loan_line_items = [i for i in loan_line_items if i not in items_to_remove]

                # Process advance deductions LAST of the recoveries: advance recovery is
                # the most flexible deduction, so it is the one that gets short-paid and
                # carried forward when the salary cannot cover everything.
                advance_line_items = convert_dict_to_line_items(user_advance_deductions,'MONTHLY-ADVANCE',original_advance_references,'advance')
                items_to_remove = []
                for item in advance_line_items:
                    if not carry_forward and net_salary > Decimal('0.00'):
                        if net_salary - item['amount'] < Decimal('0.00'):
                            actual_amount = item['amount']
                            amount_paid = net_salary
                            item['amount'] = amount_paid
                            item['explanation'] = f"Actual deduction amount - {actual_amount}. Deduction - {item['description']} is more than net monthly salary remaining this month. Amount to be paid this month for this deduction - {amount_paid}/-. Remaining amount of, {actual_amount - amount_paid} for this deduction is carried forward for next month"
                            item['formula'] = None
                            carry_forward = True
                            total_deductions += amount_paid
                            net_salary -= amount_paid

                            outstanding_dict[f"Outstanding {item['description']}"] = float(actual_amount - amount_paid)
                            total_outstanding += Decimal(actual_amount - amount_paid)
                        else:
                            net_salary -= item['amount']
                            total_deductions += item['amount']
                    else:
                        outstanding_dict[f"Outstanding {item['description']}"] = float(item['amount'])
                        total_outstanding += item['amount']
                        items_to_remove.append(item)

                advance_line_items = [i for i in advance_line_items if i not in items_to_remove]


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

                line_items = []
                previously_outstanding_deductions = OutstandingDeductions.objects.filter(employee=employee, total_outstanding__gt=0)
                if previously_outstanding_deductions and net_salary > Decimal('0.00'):
                    flag = False
                    for outstanding_record in previously_outstanding_deductions:
                        outstanding_d = outstanding_record.outstanding
                        if not flag:
                            for key, value in outstanding_d.items():
                                if not flag and value > float(0):
                                    if net_salary - Decimal(value) < 0:
                                        flag = True
                                        amount_paid = net_salary
                                        outstanding_d[key] = float(value - float(amount_paid))
                                        net_salary = max(0, net_salary - amount_paid)
                                        total_deductions += amount_paid
                                        outstanding_record.total_outstanding -= amount_paid
                                        line_items.append({
                                            'line_item_type': f'MONTHLY-OUTSTANDING-DEDUCTIONS-FROM-PREVIOUS-PAYROLLS-FOR-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
                                            'description': key,
                                            'amount': amount_paid,
                                            'explanation': f'Paid: {amount_paid} for the outstanding deduction: {key}. Remaining: {Decimal(value - float(amount_paid))}',
                                            'created_at':timezone.now()
                                        })
                                        outstanding_record.payment_history.append({
                                            'payroll_run_id': payroll_run.pk,
                                            f'{key}': f'old amount: {float(value)}, new amount: {float(value - float(amount_paid))}',
                                            'amount_paid': float(amount_paid),
                                            'remaining_amount': float(value - float(amount_paid))
                                        })
                                    else:
                                        amount_paid = Decimal(value)
                                        outstanding_d[key] = float(value - float(amount_paid))
                                        net_salary -= amount_paid
                                        total_deductions += amount_paid
                                        outstanding_record.total_outstanding -= amount_paid
                                        line_items.append({
                                            'line_item_type': f'MONTHLY-OUTSTANDING-DEDUCTIONS-FROM-PREVIOUS-PAYROLLS-FOR-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
                                            'description': key,
                                            'amount': amount_paid,
                                            'explanation': f'Paid: {amount_paid} for the outstanding deduction: {key}. Remaining: {Decimal(float(value - float(amount_paid)))}',
                                            'created_at':timezone.now()
                                        })
                                        outstanding_record.payment_history.append({
                                            'payroll_run_id': payroll_run.pk,
                                            f'{key}': f'old amount: {float(value)}, new amount: {float(value - float(amount_paid))}',
                                            'amount_paid': float(amount_paid),
                                            'remaining_amount': float(value - float(amount_paid))
                                        })
                        outstanding_record.save()

                outstanding_deduction_dict = {}
                for item in line_items:
                    if item['description'] not in outstanding_deduction_dict:
                        outstanding_deduction_dict[f"Paid {item['description']}"] = float(0)
                    outstanding_deduction_dict[f"Paid {item['description']}"] += float(item['amount'])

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
                    payroll_record.remaining_amount_after_company_tax_policy = remaining_tax_dict
                    payroll_record.tax_deductions = paid_tax_dict
                
                payroll_record.base_salary = base_salary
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
                        if key in outstanding_dict and key not in carried_forward_tax_keys
                    }

                    if filtered_user_outstanding:
                        outstanding_dict.update(filtered_user_outstanding)
                        total_outstanding = Decimal('0.00')
                        for value in outstanding_dict.values():
                            total_outstanding += Decimal(str(value))

                        payroll_record.outstanding_deductions_for_current_month = outstanding_dict

                payroll_record.total_deductions = Decimal(total_deductions).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
                payroll_record.net_salary = max(0, Decimal(net_salary).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
                
                # Working data
                payroll_record.total_days_in_the_month = working_data['total_days_in_the_month']
                payroll_record.total_working_days = working_data['total_working_days']
                payroll_record.days_worked = working_data['days_worked']
                payroll_record.days_absent = working_data['days_absent']
                payroll_record.days_on_leave = working_data['days_on_leave']
                payroll_record.leave_breakdown = PayrollUtils._calculate_leave_breakdown(employee, payroll_run)
                payroll_record.days_present = working_data['days_present']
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
                        outstanding=outstanding_dict
                    )
                
                # Create all line items
                all_line_items = (attendance_line_items + allowance_data['line_items'] + overtime_data['line_items'] +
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

    # The monthly tax is keyed two different ways: the line item (and therefore the
    # 'Outstanding <description>' key it carries forward under) uses the description,
    # while the payroll record's tax_deductions dict uses the short key. Both are
    # needed to match a carried-forward tax back to the amount echoed by the client.
    MONTHLY_TAX_DESCRIPTION = 'Monthly Tax Deduction From Salary'
    MONTHLY_TAX_DICT_KEY = 'Monthly Tax'

    @staticmethod
    def _restore_carried_forward_tax(user_tax, persisted_tax, persisted_outstanding):
        """Undo the capping a previous short-paid run baked into the monthly tax.

        Only the tax that the net salary could cover is persisted on the payroll
        record, so the value the client echoes back after a run that carried tax
        forward is smaller than the tax that was actually due. Adding the
        carried-forward remainder back restores the amount that was due, so a
        recalculation that frees up salary withholds it in full and only the part
        that still does not fit is carried forward again.

        An amount that differs from the persisted one was edited by the user and is
        honoured as-is.
        """
        restored = dict(user_tax or {})

        echoed_amount = restored.get(PayrollUtils.MONTHLY_TAX_DICT_KEY)
        persisted_amount = (persisted_tax or {}).get(PayrollUtils.MONTHLY_TAX_DICT_KEY)
        if echoed_amount is None or persisted_amount is None:
            return restored

        carried_amount = (persisted_outstanding or {}).get(
            f'Outstanding {PayrollUtils.MONTHLY_TAX_DESCRIPTION}'
        )

        try:
            carried_amount = Decimal(str(carried_amount or 0))
            if carried_amount <= Decimal('0.00'):
                return restored
            if Decimal(str(echoed_amount)) != Decimal(str(persisted_amount)):
                # User modified the amount - their value is the desired one.
                return restored
            restored[PayrollUtils.MONTHLY_TAX_DICT_KEY] = float(
                Decimal(str(persisted_amount)) + carried_amount
            )
        except (InvalidOperation, ValueError, TypeError):
            return restored

        return restored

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
                
                # Calculate actual base salary based on working hours/days
                if salary_type == "HOURLY_RATE":
                    monthly_salary = Decimal(base_salary * working_data['total_workhours']).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
                    ground_truth_salary = Decimal(salary_structure.salary_amount).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
                    total_salary_deduction_due_to_late_and_absent = max(0, ground_truth_salary - monthly_salary)
                    monthly_salary_line_items = {}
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
                    monthly_salary_line_items['line_items']['line_items'] = _line_items
                else:
                    ground_truth_salary = Decimal(base_salary).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
                    monthly_salary_data = get_employee_salary_for_the_month(employee, working_data, payroll_settings.allow_late_penalty, payroll_run)
                    monthly_salary_line_items = monthly_salary_data['line_items']['line_items']
                    total_salary_deduction_due_to_late_and_absent = monthly_salary_data['line_items']['total_salary_deduction_due_to_late_and_absent']

                # Fiscal year details
                fiscal_year_details = TaxCalculationService.calculate_fiscal_year_amount(payroll_run.company, ground_truth_salary, employee, payroll_run.pay_period)
                annual_salary = fiscal_year_details['fiscal_year_amount']
                fiscal_start_year = fiscal_year_details['fiscal_year_start']
                fiscal_end_year = fiscal_year_details['fiscal_year_end']
                months_in_fiscal_year = fiscal_year_details['months_in_fiscal_year']

                monthly_salary = ground_truth_salary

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
                monthly_gross_salary = (monthly_salary + allowance_data['total_allowances'] + bonus_data['total_bonuses'] + overtime_data['total_overtime'])
                

                # ============================================================================
                # STEP 1: CALCULATE ALL ORIGINAL DEDUCTION AMOUNTS (BEFORE NET SALARY LIMITS)
                # ============================================================================

                # Calculate original deductions
                deduction_data = PayrollUtils._calculate_deductions(
                    employee=employee, annual_salary=annual_salary, monthly_salary=monthly_salary,
                    company=payroll_run.company, pay_period=payroll_run.pay_period,
                    fiscal_year_start=fiscal_start_year, fiscal_year_end=fiscal_end_year,
                    months_in_fiscal_year=months_in_fiscal_year, annual=False)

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
                                'description': PayrollUtils.MONTHLY_TAX_DESCRIPTION,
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
                monthly_gross_salary = (monthly_salary + allowance_data['total_allowances'] + bonus_data['total_bonuses'] + overtime_data['total_overtime'])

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
                # STEP 3: PROCESS DEDUCTIONS WITH NET SALARY LIMITATIONS (EXISTING LOGIC)
                # ============================================================================

                carry_forward = False

                # Process attendance deductions (existing logic)
                attendance_line_items = monthly_salary_line_items
                items_to_remove = []
                for item in attendance_line_items:
                    if not carry_forward and net_salary > Decimal('0.00'):
                        if net_salary - item['amount'] < Decimal('0.00'):
                            actual_amount = item['amount']
                            item['amount'] = net_salary
                            amount_paid = net_salary
                            item['explanation'] = f"Actual deduction amount - {actual_amount}. Deduction - {item['description']} is more than net monthly salary remaining this month. Amount to be paid this month for this deduction - {amount_paid}/-. Remaining amount of, {actual_amount - amount_paid} for this deduction is carried forward for next month"
                            item['formula'] = None
                            carry_forward = True
                            total_deductions += amount_paid
                            net_salary -= amount_paid
                            
                            outstanding_dict[f"Outstanding {item['description']}"] = float(actual_amount - amount_paid)
                            total_outstanding += Decimal(actual_amount - amount_paid)
                        else:
                            net_salary = net_salary - item['amount']
                            total_deductions = total_deductions + item['amount']

                    else:
                        outstanding_dict[f"Outstanding {item['description']}"] = float(item['amount'])
                        total_outstanding += item['amount']
                        items_to_remove.append(item)

                attendance_line_items = [i for i in attendance_line_items if i not in items_to_remove]

                advance_line_items = []
                loan_line_items = []

                # Process regular (dynamic) deductions first of the money deductions:
                # Mess Fooding and friends outrank tax, loan repayment and advance recovery.
                deduction_line_items = deduction_data['line_items']
                items_to_remove = []
                for item in deduction_line_items:
                    if not carry_forward and net_salary > Decimal('0.00'):
                        if net_salary - item['amount'] < Decimal('0.00'):
                            actual_amount = item['amount']
                            item['amount'] = net_salary
                            amount_paid = net_salary
                            item['explanation'] = f"Actual deduction amount - {actual_amount}. Deduction - {item['description']} is more than net monthly salary remaining this month. Amount to be paid this month for this deduction - {amount_paid}/-. Remaining amount of, {actual_amount - amount_paid} for this deduction is carried forward for next month"
                            item['formula'] = None
                            carry_forward = True
                            total_deductions += amount_paid
                            net_salary -= amount_paid
                            
                            outstanding_dict[f"Outstanding {item['description']}"] = float(actual_amount - amount_paid)
                            total_outstanding += Decimal(actual_amount - amount_paid)
                        else:
                            net_salary = net_salary - item['amount']
                            total_deductions = total_deductions + item['amount']
                    else:
                        outstanding_dict[f"Outstanding {item['description']}"] = float(item['amount'])
                        total_outstanding += item['amount']
                        items_to_remove.append(item)
                
                deduction_line_items = [i for i in deduction_line_items if i not in items_to_remove]

                # Process tax after the dynamic deductions and before loan/advance recovery.
                tax_waterfall = PayrollUtils._apply_monthly_tax_deduction(
                    tax_data['line_items'] if payroll_settings.tax_calculation_enabled else [],
                    net_salary, total_deductions, total_outstanding, outstanding_dict, carry_forward
                )
                tax_line_items = tax_waterfall['line_items']
                net_salary = tax_waterfall['net_salary']
                total_deductions = tax_waterfall['total_deductions']
                total_outstanding = tax_waterfall['total_outstanding']
                carry_forward = tax_waterfall['carry_forward']

                # Process loan deductions (existing logic)
                if include_loans and not skip_loan:
                    loan_line_items = loan_data['line_items']
                    items_to_remove = []
                    for item in loan_line_items:
                        if not carry_forward and net_salary > Decimal('0.00'):
                            if net_salary - item['amount'] < Decimal('0.00'):
                                actual_amount = item['amount']
                                item['amount'] = net_salary
                                amount_paid = net_salary
                                item['explanation'] = f"Actual deduction amount - {actual_amount}. Deduction - {item['description']} is more than net monthly salary remaining this month. Amount to be paid this month for this deduction - {amount_paid}/-. Remaining amount of, {actual_amount - amount_paid} for this deduction is carried forward for next month"
                                item['formula'] = None
                                carry_forward = True
                                total_deductions += amount_paid
                                net_salary -= amount_paid

                                outstanding_dict[f"Outstanding {item['description']}"] = float(actual_amount - amount_paid)
                                total_outstanding += Decimal(actual_amount - amount_paid)
                            else:
                                net_salary = net_salary - item['amount']
                                total_deductions = total_deductions + item['amount']
                        else:
                            outstanding_dict[f"Outstanding {item['description']}"] = float(item['amount'])
                            total_outstanding += item['amount']
                            items_to_remove.append(item)

                    loan_line_items = [i for i in loan_line_items if i not in items_to_remove]

                # Process advance deductions LAST of the recoveries: advance recovery is
                # the most flexible deduction, so it is the one that gets short-paid and
                # carried forward when the salary cannot cover everything.
                if include_advances:
                    advance_line_items = advance_data['line_items']
                    items_to_remove = []
                    for item in advance_line_items:
                        if not carry_forward and net_salary > Decimal('0.00'):
                            if net_salary - item['amount'] < Decimal('0.00'):
                                actual_amount = item['amount']
                                item['amount'] = net_salary
                                amount_paid = net_salary
                                item['explanation'] = f"Actual deduction amount - {actual_amount}. Deduction - {item['description']} is more than net monthly salary remaining this month. Amount to be paid this month for this deduction - {amount_paid}/-. Remaining amount of, {actual_amount - amount_paid} for this deduction is carried forward for next month"
                                item['formula'] = None
                                carry_forward = True
                                total_deductions += amount_paid
                                net_salary -= amount_paid

                                outstanding_dict[f"Outstanding {item['description']}"] = float(actual_amount - amount_paid)
                                total_outstanding += Decimal(actual_amount - amount_paid)
                            else:
                                net_salary = net_salary - item['amount']
                                total_deductions = total_deductions + item['amount']
                        else:
                            outstanding_dict[f"Outstanding {item['description']}"] = float(item['amount'])
                            total_outstanding += item['amount']
                            items_to_remove.append(item)

                    advance_line_items = [i for i in advance_line_items if i not in items_to_remove]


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
                # Process previously outstanding deductions (existing logic)
                line_items = []
                previously_outstanding_deductions = OutstandingDeductions.objects.filter(employee=employee, total_outstanding__gt=0)
                if previously_outstanding_deductions and net_salary > Decimal('0.00'):
                    flag = False
                    for outstanding_record in previously_outstanding_deductions:
                        outstanding_d = outstanding_record.outstanding
                        if not flag:
                            for key, value in outstanding_d.items():
                                if not flag and value > float(0):
                                    if net_salary - Decimal(value) < 0:
                                        flag = True
                                        amount_paid = net_salary
                                        outstanding_d[key] = float(value - float(amount_paid))
                                        net_salary = max(0, net_salary - amount_paid)
                                        total_deductions += amount_paid
                                        outstanding_record.total_outstanding -= amount_paid
                                        line_items.append({
                                            'line_item_type': f'MONTHLY-OUTSTANDING-DEDUCTIONS-FROM-PREVIOUS-PAYROLLS-FOR-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
                                            'description': key,
                                            'amount': amount_paid,
                                            'explanation': f'Paid: {amount_paid} for the outstanding deduction: {key}. Remaining: {Decimal(value - float(amount_paid))}',
                                            'created_at':timezone.now()
                                        })
                                        outstanding_record.payment_history.append({
                                            'payroll_run_id': payroll_run.pk,
                                            f'{key}': f'old amount: {float(value)}, new amount: {float(value - float(amount_paid))}',
                                            'amount_paid': float(amount_paid),
                                            'remaining_amount': float(value - float(amount_paid))
                                        })
                                    else:
                                        amount_paid = Decimal(value)
                                        outstanding_d[key] = float(value - float(amount_paid))
                                        net_salary -= amount_paid
                                        total_deductions += amount_paid
                                        outstanding_record.total_outstanding -= amount_paid
                                        line_items.append({
                                            'line_item_type': f'MONTHLY-OUTSTANDING-DEDUCTIONS-FROM-PREVIOUS-PAYROLLS-FOR-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
                                            'description': key,
                                            'amount': amount_paid,
                                            'explanation': f'Paid: {amount_paid} for the outstanding deduction: {key}. Remaining: {Decimal(float(value - float(amount_paid)))}',
                                            'created_at':timezone.now()
                                        })
                                        outstanding_record.payment_history.append({
                                            'payroll_run_id': payroll_run.pk,
                                            f'{key}': f'old amount: {float(value)}, new amount: {float(value - float(amount_paid))}',
                                            'amount_paid': float(amount_paid),
                                            'remaining_amount': float(value - float(amount_paid))
                                        })
                        outstanding_record.save()

                line_items_system_generated = []
                previously_outstanding_deductions_system_generated = OutstandingDeductionsSystemGenerated.objects.filter(employee=employee, total_outstanding__gt=0)
                if previously_outstanding_deductions_system_generated and net_salary_copy > Decimal('0.00'):
                    flag = False
                    for outstanding_record in previously_outstanding_deductions_system_generated:
                        outstanding_d = outstanding_record.outstanding
                        if not flag:
                            for key, value in outstanding_d.items():
                                if not flag and value > float(0):
                                    if net_salary_copy - Decimal(value) < 0:
                                        flag = True
                                        amount_paid = net_salary_copy
                                        outstanding_d[key] = float(value - float(amount_paid))
                                        net_salary_copy = max(0, net_salary_copy - amount_paid)
                                        total_deductions_copy += amount_paid
                                        outstanding_record.total_outstanding -= amount_paid
                                        line_items_system_generated.append({
                                            'line_item_type': f'MONTHLY-OUTSTANDING-DEDUCTIONS-FROM-PREVIOUS-PAYROLLS-FOR-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
                                            'description': key,
                                            'amount': amount_paid,
                                            'explanation': f'Paid: {amount_paid} for the outstanding deduction: {key}. Remaining: {Decimal(value - float(amount_paid))}',
                                            'created_at':timezone.now()
                                        })
                                        outstanding_record.payment_history.append({
                                            'payroll_run_id': payroll_run.pk,
                                            f'{key}': f'old amount: {float(value)}, new amount: {float(value - float(amount_paid))}',
                                            'amount_paid': float(amount_paid),
                                            'remaining_amount': float(value - float(amount_paid))
                                        })
                                    else:
                                        amount_paid = Decimal(value)
                                        outstanding_d[key] = float(value - float(amount_paid))
                                        net_salary_copy -= amount_paid
                                        total_deductions_copy += amount_paid
                                        outstanding_record.total_outstanding -= amount_paid
                                        line_items_system_generated.append({
                                            'line_item_type': f'MONTHLY-OUTSTANDING-DEDUCTIONS-FROM-PREVIOUS-PAYROLLS-FOR-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
                                            'description': key,
                                            'amount': amount_paid,
                                            'explanation': f'Paid: {amount_paid} for the outstanding deduction: {key}. Remaining: {Decimal(float(value - float(amount_paid)))}',
                                            'created_at':timezone.now()
                                        })
                                        outstanding_record.payment_history.append({
                                            'payroll_run_id': payroll_run.pk,
                                            f'{key}': f'old amount: {float(value)}, new amount: {float(value - float(amount_paid))}',
                                            'amount_paid': float(amount_paid),
                                            'remaining_amount': float(value - float(amount_paid))
                                        })
                        outstanding_record.save()

                outstanding_deduction_system_generated_dict = {}
                for item in line_items_system_generated:
                    if item['description'] not in outstanding_deduction_system_generated_dict:
                        outstanding_deduction_system_generated_dict[f"Paid {item['description']}"] = float(0)
                    outstanding_deduction_system_generated_dict[f"Paid {item['description']}"] += float(item['amount'])
                    outstanding_deduction_system_generated += item['amount']

                outstanding_deduction_dict = {}
                for item in line_items:
                    if item['description'] not in outstanding_deduction_dict:
                        outstanding_deduction_dict[f"Paid {item['description']}"] = float(0)
                    outstanding_deduction_dict[f"Paid {item['description']}"] += float(item['amount'])
                    outstanding_deduction += item['amount']

                # ============================================================================
                # STEP 4: CREATE PAYROLL RECORD WITH BOTH ORIGINAL AND PAID AMOUNTS
                # ============================================================================

                leave_breakdown = PayrollUtils._calculate_leave_breakdown(employee, payroll_run)

                # Create payroll record with both original and paid deduction tracking
                payroll_record = PayrollRecord(
                    payroll_run=payroll_run,
                    employee=employee,
                    base_salary=Decimal(max(0, monthly_salary)).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
                    allowances=allowance_dict,
                    overtime=overtime_dict,
                    bonuses=bonus_dict,
                    remaining_amount_after_company_tax_policy=remaining_tax_amount_dict,
                    total_allowances=Decimal(total_allowances).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
                    gross_salary=max(0, Decimal(monthly_gross_salary).quantize(Decimal('1'), rounding=ROUND_HALF_UP)),

                    # EXISTING FIELDS (what was actually paid/deducted)
                    regular_deductions=regular_deduction_dict,
                    tax_deductions=tax_dict,
                    loan_deductions=loan_dict,
                    advance_deductions=advance_dict,
                    outstanding_deductions=outstanding_deduction_dict,
                    outstanding_deductions_for_current_month=outstanding_dict,
                    attendance_deductions=attendance_dict,

                    total_deductions=Decimal(total_deductions).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
                    net_salary=max(0, Decimal(net_salary).quantize(Decimal('1'), rounding=ROUND_HALF_UP)),
                    total_days_in_the_month=working_data['total_days_in_the_month'],
                    total_working_days=working_data['total_working_days'],
                    weekly_holidays=working_data['weekly_holidays'],
                    special_holidays = working_data['special_holidays'],
                    days_worked=working_data['days_worked'],
                    days_absent=working_data['days_absent'],
                    days_on_leave=working_data['days_on_leave'],
                    leave_breakdown=leave_breakdown,
                    days_present=working_data['days_present'],
                    days_late=working_data['days_late'],
                    days_half_day=working_data['days_half_day'],
                    overtime_hours=overtime_data['overtime_hours']
                )

                
                payroll_record.original_regular_deductions = original_regular_deduction_dict
                payroll_record.original_loan_deductions = original_loan_dict
                payroll_record.original_advance_deductions = original_advance_dict
                payroll_record.original_attendance_deductions = original_attendance_dict
                payroll_record.original_tax_deductions = original_tax_dict
                payroll_record.original_outstanding_deductions_for_current_month = outstanding_dict

                payroll_record.save(skip_recalculate=True)


                payroll_record_system_generated = PayrollRecordSystemGenerated(
                    payroll_run=payroll_run,
                    employee=employee,
                    base_salary=Decimal(max(0, monthly_salary)).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
                    allowances=allowance_dict,
                    overtime=overtime_dict,
                    bonuses=bonus_dict,
                    remaining_amount_after_company_tax_policy=remaining_tax_amount_dict,
                    total_allowances=Decimal(total_allowances).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
                    gross_salary=max(0, Decimal(monthly_gross_salary).quantize(Decimal('1'), rounding=ROUND_HALF_UP)),
                    
                    # EXISTING FIELDS (what was actually paid/deducted)
                    regular_deductions=regular_deduction_dict,
                    tax_deductions=tax_dict,
                    loan_deductions=loan_dict,
                    advance_deductions=advance_dict,
                    outstanding_deductions=outstanding_deduction_system_generated_dict,
                    outstanding_deductions_for_current_month = outstanding_dict,
                    attendance_deductions=attendance_dict,
                    
                    total_deductions=Decimal(total_deductions_copy).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
                    net_salary=max(0, Decimal(net_salary_copy).quantize(Decimal('1'), rounding=ROUND_HALF_UP)),
                    total_days_in_the_month=working_data['total_days_in_the_month'],
                    total_working_days=working_data['total_working_days'],
                    weekly_holidays=working_data['weekly_holidays'],
                    special_holidays = working_data['special_holidays'],
                    days_worked=working_data['days_worked'],
                    days_absent=working_data['days_absent'],
                    days_on_leave=working_data['days_on_leave'],
                    leave_breakdown=leave_breakdown,
                    days_present=working_data['days_present'],
                    days_late=working_data['days_late'],
                    days_half_day=working_data['days_half_day'],
                    overtime_hours=overtime_data['overtime_hours']
                )


                payroll_record_system_generated.original_regular_deductions = original_regular_deduction_dict
                payroll_record_system_generated.original_loan_deductions = original_loan_dict
                payroll_record_system_generated.original_advance_deductions = original_advance_dict
                payroll_record_system_generated.original_attendance_deductions = original_attendance_dict
                payroll_record_system_generated.original_tax_deductions = original_tax_dict
                payroll_record_system_generated.original_outstanding_deductions_for_current_month = outstanding_dict

                payroll_record_system_generated.save(skip_recalculate=True)

                if total_outstanding > Decimal('0.00'):
                    OutstandingDeductions.objects.create(
                        employee=employee,
                        payroll_run=payroll_run,
                        payroll_record=payroll_record,
                        total_outstanding=total_outstanding,
                        outstanding=outstanding_dict
                    )

                    OutstandingDeductionsSystemGenerated.objects.create(
                        employee=employee,
                        payroll_run=payroll_run,
                        payroll_record=payroll_record_system_generated,
                        total_outstanding=total_outstanding,
                        outstanding=outstanding_dict
                    )

                # Create all line items
                all_line_items = (attendance_line_items + allowance_data['line_items']  + deduction_line_items +  line_items)
                
                if payroll_settings.tax_calculation_enabled:
                    all_line_items = all_line_items + tax_line_items
                if include_advances:
                    all_line_items = all_line_items + advance_line_items
                if include_bonuses:
                    all_line_items = all_line_items + bonus_data['line_items']
                if include_loans:
                    all_line_items = all_line_items + loan_line_items
                if include_overtime:
                    all_line_items = all_line_items +  overtime_data['line_items']

                copy_line_items = (attendance_line_items + allowance_data['line_items']  + deduction_line_items +  line_items_system_generated)
                if payroll_settings.tax_calculation_enabled:
                    copy_line_items = copy_line_items + tax_line_items
                if include_advances:
                    copy_line_items = copy_line_items + advance_line_items
                if include_bonuses:
                    copy_line_items = copy_line_items + bonus_data['line_items']
                if include_loans:
                    copy_line_items = copy_line_items + loan_line_items
                if include_overtime:
                    copy_line_items = copy_line_items +  overtime_data['line_items']

                PayrollLineItem.objects.bulk_create([
                    PayrollLineItem(
                        payroll_record=payroll_record,
                        **{k: v for k, v in item_data.items() if k not in ['calculation_type', 'overtime_paid']}
                    )
                    for item_data in all_line_items
                ])

                PayrollLineItemSystemGenerated.objects.bulk_create([
                    PayrollLineItemSystemGenerated(
                        payroll_record=payroll_record_system_generated,
                        **{k: v for k, v in item_data.items() if k not in ['calculation_type', 'overtime_paid']}
                    )
                    for item_data in copy_line_items
                ])


                return payroll_record

        except Exception as e:
            raise Exception(f"Error calculating payroll for employee {employee.employee_id}: {str(e)}")

    @staticmethod
    def _calculate_working_data(employee, pay_period):
        """Calculate working days, hours, and leave data"""

        weekly_holidays = 0
        special_holidays = 0
        settings = employee.employee_company.attendance_settings
        total_days_in_the_month = (pay_period.end_date - pay_period.start_date).days + 1

        todays_date = timezone.now().date()

        # The paid window is the employment period clamped to the pay period.
        # Both bounds inclusive; the exit date is the employee's last paid day.
        attendance_start_date, paid_end_date = get_paid_window(employee, pay_period)

        if attendance_start_date > paid_end_date:
            # Not employed during this period at all. Eligibility should have
            # caught this upstream; do not emit a nonsensical absent count.
            return PayrollUtils._empty_working_data(total_days_in_the_month)

        # Unpaid days are always measured against the pay period bounds, never
        # against today, so the result does not drift with when it is run.
        days_before_joining = (attendance_start_date - pay_period.start_date).days
        days_after_termination = (pay_period.end_date - paid_end_date).days

        # Days not yet reached (open pay period) are marked absent, but only up
        # to the paid window's end, otherwise they double-count the post-exit
        # tail already covered by days_after_termination.
        number_of_days_to_be_marked_absent = 0
        if todays_date < paid_end_date:
            working_days = settings.working_days
            working_days_lower = [day.lower() for day in working_days] if working_days else []
            next_day = todays_date + timedelta(days=1)
            while next_day <= paid_end_date:
                day_name = next_day.strftime('%A').lower()

                if day_name in working_days_lower:
                    number_of_days_to_be_marked_absent += 1

                next_day += timedelta(days=1)

        # Attendance is only read up to today; there are no records beyond it.
        end_date = min(paid_end_date, todays_date)
        if end_date < attendance_start_date:
            end_date = attendance_start_date


        on_leave_records = AttendanceRecord.objects.filter(
            employee=employee,
            date__range=[attendance_start_date, end_date],
            status__in=['on_leave']
        )

        absent_records = AttendanceRecord.objects.filter(
            employee=employee,
            date__range=[attendance_start_date, end_date],
            status__in=['absent']
        )

        # Get attendance records
        attendance_records = AttendanceRecord.objects.filter(
            employee=employee,
            date__range=[attendance_start_date, end_date],
            status__in=['present', 'late', 'half_day']
        )

        absent_days = len(absent_records) + number_of_days_to_be_marked_absent + days_before_joining + days_after_termination
        on_leave_days = len(on_leave_records)
        worked_days = len(attendance_records)

        days_present = len(attendance_records.filter(status__in=['present']))
        days_half_day = len(attendance_records.filter(status__in=['half_day']))
        days_late = len(attendance_records.filter(status__in=['late']))
        
        # Calculate totals
        totals = attendance_records.aggregate(
            total_workhours=Sum('workhours'),
            total_overtime=Sum('overtime_hours')
        )

        weekly_holidays = get_pay_period_holidays_count(employee,settings,pay_period.start_date,pay_period.end_date)
        special_holidays = get_other_holidays_count(employee,employee.employee_company,pay_period.start_date,pay_period.end_date)

        return {
            'total_working_days': len(attendance_records),
            'total_days_in_the_month':total_days_in_the_month,
            'weekly_holidays':weekly_holidays,
            'special_holidays':special_holidays,
            'days_late': AttendanceRecord.objects.filter(employee=employee,date__range=[pay_period.start_date, pay_period.end_date],status='late').count(),
            'days_worked':worked_days,
            'days_absent': absent_days,
            'days_on_leave': on_leave_days,
            'days_present': days_present,
            'days_half_day':days_half_day,
            'days_late':days_late,
            'total_workhours': totals['total_workhours'] or Decimal('0.00'),
            'total_overtime_hours': totals['total_overtime'] or Decimal('0.00'),
            'note':'Total overtime hours here is retrieved from AttendanceRecord. Requests for this overtimes are made, in OverTimeRecord but those which are approved and finally marked as paid, those overtimes are taxable. So this total overtime may be more than that found in overtime record.'
        }

    @staticmethod
    def _empty_working_data(total_days_in_the_month):
        """Zeroed working data for an employee not employed during the period."""
        return {
            'total_working_days': 0,
            'total_days_in_the_month': total_days_in_the_month,
            'weekly_holidays': 0,
            'special_holidays': 0,
            'days_worked': 0,
            'days_absent': 0,
            'days_on_leave': 0,
            'days_present': 0,
            'days_half_day': 0,
            'days_late': 0,
            'total_workhours': Decimal('0.00'),
            'total_overtime_hours': Decimal('0.00'),
        }

    @staticmethod
    def _calculate_leave_breakdown(employee, payroll_run):
        """Calculate approved leave days per leave type for a payroll run's pay period.

        Computed once at record generation/update time and frozen onto the
        payroll record, so it stays accurate for that pay period even if a
        CompanyLeavePolicy is later deactivated, renamed, or deleted.
        """
        from service_leave_management.models import CompanyLeavePolicy, LeaveRequest

        leave = {}

        all_leave_categories = CompanyLeavePolicy.objects.filter(company=employee.employee_company,
                                                                 is_active=True)
        for category in all_leave_categories:
            leave.setdefault(category.leave_type, 0)

        employee_leaves = LeaveRequest.objects.filter(
            employee=employee,
            leave_start_date__gte=payroll_run.pay_period.start_date,
            leave_end_date__lte=payroll_run.pay_period.end_date,
            status='Approved'
        ).select_related('leave_policy')

        for leave_request in employee_leaves:
            leave_type = leave_request.leave_policy.leave_type
            leave[leave_type] = leave.get(leave_type, 0) + leave_request.leave_days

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
            if annual:
                salary_structure_allowances = list(EmployeeSalaryStructure.objects.get(employee=employee).salary_structure.allowances.filter(is_taxable=True).all())
            else:
                salary_structure_allowances = list(EmployeeSalaryStructure.objects.get(employee=employee).salary_structure.allowances.filter(tax_filter_2).all())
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
                amount = Decimal(allowance.default_amount * months_in_fiscal_year)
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
                amount = allowance.default_amount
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
    def _restore_carried_forward_deductions(user_amounts, persisted_amounts,
                                            persisted_outstanding, calculated_amounts):
        """Undo the capping a previous short-paid run baked into the record.

        Only the amount that could be paid is persisted on the payroll record, so
        the value the client echoes back for a deduction that hit the net salary
        ceiling is smaller than the amount that was actually due. Adding the
        carried-forward remainder back restores the requested amount (the system
        amount, or the user's own override if that is what fell short), which lets
        the deduction be taken in full when a recalculation frees up salary.

        An amount that differs from the persisted one was edited by the user and is
        honoured as-is. A deduction that was carried forward in full leaves nothing
        on the record for the client to echo, so it falls back to the freshly
        calculated amount.
        """
        restored = dict(user_amounts or {})
        persisted_amounts = persisted_amounts or {}
        calculated_amounts = calculated_amounts or {}

        for outstanding_key, carried_amount in (persisted_outstanding or {}).items():
            if not str(outstanding_key).startswith('Outstanding '):
                continue
            description = str(outstanding_key)[len('Outstanding '):]

            try:
                carried_amount = Decimal(str(carried_amount or 0))
            except (InvalidOperation, ValueError, TypeError):
                continue
            if carried_amount <= Decimal('0.00'):
                continue

            if description in restored:
                if description not in persisted_amounts:
                    continue
                try:
                    if Decimal(str(restored[description])) != Decimal(str(persisted_amounts[description])):
                        # User modified the amount - their value is the desired one.
                        continue
                    restored[description] = float(
                        Decimal(str(persisted_amounts[description])) + carried_amount
                    )
                except (InvalidOperation, ValueError, TypeError):
                    continue
            elif description in calculated_amounts and description not in persisted_amounts:
                # Nothing was paid last run, so the client has no amount to echo.
                restored[description] = float(calculated_amounts[description])

        return restored

    @staticmethod
    def _calculate_deductions(employee,annual_salary,monthly_salary,company,pay_period,
                              fiscal_year_start,fiscal_year_end,
                              months_in_fiscal_year,annual=False):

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
        salary_structure_assignment = get_salary_structure_for_period(employee, pay_period)
        salary_structure_deduction = []
        if salary_structure_assignment and salary_structure_assignment.salary_structure:
            salary_structure_deduction = list(
                salary_structure_assignment.salary_structure.deductions.all()
            )
        if annual:
            mess_fooding_amount = Decimal(
                MessFoodingDebited.objects.filter(
                    employee=employee,
                    mess_fooding_header__status='FINALIZED',
                    mess_fooding_header__pay_period__start_date__gte=fiscal_year_start,
                    mess_fooding_header__pay_period__end_date__lte=fiscal_year_end,
                ).aggregate(total=Sum('amount'))['total'] or Decimal('0.00')
            )

            employee_deductions = employee_deductions.filter(effective_from__lte = fiscal_year_end).filter(Q(effective_to__isnull=True) | Q(effective_to__gte=fiscal_year_start))
            for deduction in employee_deductions:
                if mess_fooding_amount > Decimal('0.00') and deduction.deduction_type.deduction_name == 'Mess Fooding':
                    if deduction.deduction_type in salary_structure_deduction:
                        salary_structure_deduction.remove(deduction.deduction_type)
                    continue
                amount = PayrollCalculationUtils.calculate_annual_deduction_amount(deduction,monthly_salary,months_in_fiscal_year)
                if deduction.deduction_type in salary_structure_deduction:
                    salary_structure_deduction.remove(deduction.deduction_type)
                if amount > Decimal('0.00'):
                    total_deduction += amount
                    line_items.append({
                        'line_item_type': f'YEARLY-DEDUCTION-{fiscal_year_start.year}-{fiscal_year_end.year}',
                        'description': deduction.deduction_type.deduction_name,
                        'amount': amount,
                        'deduction_type': deduction.deduction_type,
                        'calculation_type':deduction.deduction_type.calculation_type,
                        'created_at':timezone.now()
                    })

            for deduction in salary_structure_deduction:
                if mess_fooding_amount > Decimal('0.00') and deduction.deduction_name == 'Mess Fooding':
                    continue
                amount = Decimal(deduction.default_amount * months_in_fiscal_year)
                if amount > Decimal('0.00'):
                    total_deduction += amount
                    line_items.append({
                        'line_item_type': f'YEARLY-DEDUCTION-{fiscal_year_start.year}-{fiscal_year_end.year}',
                        'description': deduction.deduction_name,
                        'amount': amount,
                        'calculation_type':deduction.calculation_type,
                        'created_at':timezone.now()
                    })

            if mess_fooding_amount > Decimal('0.00'):
                total_deduction += mess_fooding_amount
                line_items.append({
                    'line_item_type': f'YEARLY-DEDUCTION-{fiscal_year_start.year}-{fiscal_year_end.year}',
                    'description': 'Mess Fooding',
                    'amount': mess_fooding_amount,
                    'calculation_type': 'FIXED',
                    'created_at': timezone.now()
                })
        else:
            mess_fooding_amount = Decimal(
                MessFoodingDebited.objects.filter(
                    employee=employee,
                    mess_fooding_header__status='FINALIZED',
                    mess_fooding_header__pay_period=pay_period,
                ).aggregate(total=Sum('amount'))['total'] or Decimal('0.00')
            )

            employee_deductions = employee_deductions.filter(effective_from__lte = pay_period.end_date).filter(Q(effective_to__isnull=True) | Q(effective_to__gte=pay_period.start_date))
            for deduction in employee_deductions:
                if mess_fooding_amount > Decimal('0.00') and deduction.deduction_type.deduction_name == 'Mess Fooding':
                    if deduction.deduction_type in salary_structure_deduction:
                        salary_structure_deduction.remove(deduction.deduction_type)
                    continue
                amount = PayrollCalculationUtils.calculate_deduction_amount(deduction,monthly_salary)
                if deduction.deduction_type in salary_structure_deduction:
                    salary_structure_deduction.remove(deduction.deduction_type)
                if amount > Decimal('0.00'):
                    total_deduction += amount
                    line_items.append({
                        'line_item_type': f'MONTHLY-DEDUCTION-{pay_period.start_date.strftime("%B")}-{pay_period.end_date.year}',
                        'description': deduction.deduction_type.deduction_name,
                        'amount': amount,
                        'deduction_type': deduction.deduction_type,
                        'calculation_type':deduction.deduction_type.calculation_type,
                        'created_at':timezone.now()
                    })

            for deduction in salary_structure_deduction:
                if mess_fooding_amount > Decimal('0.00') and deduction.deduction_name == 'Mess Fooding':
                    continue
                amount = Decimal(deduction.default_amount)
                if amount > Decimal('0.00'):
                    total_deduction += amount
                    line_items.append({
                        'line_item_type': f'MONTHLY-DEDUCTION-{pay_period.start_date.strftime("%B")}-{pay_period.end_date.year}',
                        'description': deduction.deduction_name,
                        'amount': amount,
                        'calculation_type':deduction.calculation_type,
                        'created_at':timezone.now()
                    })

            if mess_fooding_amount > Decimal('0.00'):
                total_deduction += mess_fooding_amount
                line_items.append({
                    'line_item_type': f'MONTHLY-DEDUCTION-{pay_period.start_date.strftime("%B")}-{pay_period.end_date.year}',
                    'description': 'Mess Fooding',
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
            'description': PayrollUtils.MONTHLY_TAX_DESCRIPTION,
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
                    total_overtime += overtime.total_amount
                    overtime_hours += overtime.hours_worked
                    line_items.append({
                        'line_item_type': f'YEARLY-OVERTIME-{fiscal_year_start.year}-{fiscal_year_end.year}',
                        'description': f"{overtime.overtime_type.overtime_name}",
                        'amount': overtime.total_amount,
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
                    total_overtime += overtime.total_amount
                    overtime_hours += overtime.hours_worked
                    line_items.append({
                        'line_item_type': f'MONTHLY-OVERTIME-{pay_period.start_date.strftime("%B")}-{pay_period.end_date.year}',
                        'description': f"{overtime.overtime_type.overtime_name}",
                        'amount': overtime.total_amount,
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
            #two annual bonuses getting added to the tax calculation bonus
            line_items.append({
                        'line_item_type': f'YEARLY-BONUS-{fiscal_start_year.year}-{fiscal_end_year.year}',
                        'description': "Eid-Ul-Fitr",
                        'amount': employee_salary//2,
                        'bonus_record': None,
                        'explanation':f"Annual Bonus of Category - Eid-Ul-Fitr, Calculated For Tax",
                        'created_at':timezone.now()
                    })
            line_items.append({
                        'line_item_type': f'YEARLY-BONUS-{fiscal_start_year.year}-{fiscal_end_year.year}',
                        'description': "Eid-Ul-Adha",
                        'amount': employee_salary//2,
                        'bonus_record': None,
                        'explanation':f"Annual Bonus of Category - Eid-Ul-Adha, Calculated For Tax",
                        'created_at':timezone.now()
                    })
            
            total_bonuses += employee_salary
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

        # For loan types that don't allow multiple concurrent loans, only the
        # oldest unrecovered loan of that type is deducted until it is fully paid
        single_loan_types_seen = set()
        loans_to_process = []
        for loan in active_loans:
            if not loan.loan_type.allow_multiple:
                if loan.loan_type_id in single_loan_types_seen:
                    continue
                single_loan_types_seen.add(loan.loan_type_id)
            loans_to_process.append(loan)

        loan_deductions = Decimal('0.00')
        line_items = []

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
                
                if deduction_amount > Decimal('0.00'):
                    loan_deductions += deduction_amount
                    line_items.append({
                        'line_item_type': f'MONTHLY-LOAN-{pay_period.start_date.strftime("%B")}-{pay_period.end_date.year}',
                        'description': f"{loan.loan_type.loan_name}",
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
        active_advances = SalaryAdvance.objects.filter(
            employee=employee,
            status__in=SalaryAdvance.RECOVERABLE_STATUSES,
            remaining_balance__gt=0,
            recovery_start_period__start_date__lte=end_date
        ).select_related('recovery_start_period')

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
                recovery_date = timezone.now().date(),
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
            'designation': employee.employee_designation.title if employee.employee_designation else '',
            'department': employee.employee_department.name if employee.employee_department else '',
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

class AdvancedPayrollCalculationUtils:
    """Advanced utility class for complex payroll calculations"""

    @staticmethod
    def calculate_tax_deduction(gross_salary: Decimal,
                                company_id: int) -> Tuple[Decimal, List[Dict]]:
        """
        Calculate tax deductions based on tax brackets and employee details.

        Args:
            gross_salary: Employee's gross salary for the period
            employee: Employee instance
            company_id: Company ID for tax bracket lookup

        Returns:
            Tuple of (total_tax_amount, tax_breakdown_list)
        """
        try:
            # Get applicable tax brackets for the company
            tax_brackets = TaxBracket.objects.filter(
                company=company_id,
                is_active=True,
                effective_from__lte=timezone.now().date()
            ).order_by('min_amount')

            if not tax_brackets.exists():
                return Decimal('0.00'), []

            # Calculate annual salary for tax bracket application
            annual_salary = gross_salary * 12  # Assuming monthly payroll

            total_tax = Decimal('0.00')
            tax_breakdown = []
            remaining_income = annual_salary

            for bracket in tax_brackets:
                if remaining_income <= 0:
                    break

                # Calculate taxable amount for this bracket
                if bracket.max_amount:
                    bracket_range = min(remaining_income, bracket.max_amount - bracket.min_amount)
                else:
                    bracket_range = remaining_income

                if bracket_range > 0:
                    bracket_tax = (bracket_range * bracket.tax_rate) / 100
                    total_tax += bracket_tax

                    tax_breakdown.append({
                        'bracket_name': bracket.bracket_name,
                        'min_income': bracket.min_amount,
                        'max_income': bracket.max_amount,
                        'tax_rate': bracket.tax_rate,
                        'taxable_amount': bracket_range,
                        'tax_amount': bracket_tax
                    })

                    remaining_income -= bracket_range

            # Convert annual tax to monthly
            monthly_tax = total_tax / 12

            return monthly_tax.quantize(Decimal('1'), rounding=ROUND_HALF_UP), tax_breakdown

        except Exception as e:
            print(f"Error calculating tax deduction: {str(e)}")
            return Decimal('0.00'), []

    @staticmethod
    def calculate_prorated_salary(base_salary: Decimal, start_date: datetime.date,
                                  end_date: datetime.date, joining_date: datetime.date = None,
                                  leaving_date: datetime.date = None) -> Decimal:
        """
        Calculate prorated salary for employees who joined or left during the pay period.

        Args:
            base_salary: Employee's base salary
            start_date: Pay period start date
            end_date: Pay period end date
            joining_date: Employee's joining date (if applicable)
            leaving_date: Employee's leaving date (if applicable)

        Returns:
            Prorated salary amount
        """
        try:
            # Calculate total days in pay period
            total_days = (end_date - start_date).days + 1

            # Calculate actual working days
            actual_start = max(start_date, joining_date) if joining_date else start_date
            actual_end = min(end_date, leaving_date) if leaving_date else end_date

            if actual_start > actual_end:
                return Decimal('0.00')

            working_days = (actual_end - actual_start).days + 1

            # Calculate prorated salary
            prorated_salary = (base_salary * working_days) / total_days

            return prorated_salary.quantize(Decimal('1'), rounding=ROUND_HALF_UP)

        except Exception as e:
            print(f"Error calculating prorated salary: {str(e)}")
            return base_salary

    @staticmethod
    def calculate_overtime_amount(employee: 'EmployeeBasicInformation', overtime_hours: Decimal,
                                  base_salary: Decimal, overtime_rate: Decimal = None) -> Decimal:
        """
        Calculate overtime amount based on various overtime calculation methods.

        Args:
            employee: Employee instance
            overtime_hours: Number of overtime hours
            base_salary: Employee's base salary
            overtime_rate: Override overtime rate (optional)

        Returns:
            Calculated overtime amount
        """
        try:
            if overtime_hours <= 0:
                return Decimal('0.00')

            # Get company's payroll settings for overtime calculation
            company = employee.employee_company

            # Default overtime rate is 1.5x (150%)
            if overtime_rate is None:
                overtime_rate = Decimal('1.5')

            # Calculate hourly rate from monthly salary
            # Assuming 8 hours per day, 22 working days per month
            standard_hours_per_month = Decimal('176')  # 8 * 22
            hourly_rate = base_salary / standard_hours_per_month

            # Calculate overtime amount
            overtime_amount = overtime_hours * hourly_rate * overtime_rate

            return overtime_amount.quantize(Decimal('1'), rounding=ROUND_HALF_UP)

        except Exception as e:
            print(f"Error calculating overtime amount: {str(e)}")
            return Decimal('0.00')

    @staticmethod
    def calculate_loan_installment_deduction(employee: 'EmployeeBasicInformation',
                                             pay_period: 'PayPeriod') -> Tuple[Decimal, List[Dict]]:
        """
        Calculate loan installment deductions for the pay period.

        Args:
            employee: Employee instance
            pay_period: Pay period instance

        Returns:
            Tuple of (total_loan_deductions, loan_details_list)
        """
        try:
            # Get disbursed loans for the employee, oldest loan recovered first.
            # This used to read status='ACTIVE' alone, which excluded DISBURSED — a loan
            # would be paid out and then never recovered through this path.
            active_loans = EmployeeLoan.objects.filter(
                employee=employee,
                status__in=EmployeeLoan.RECOVERABLE_STATUSES,
                remaining_balance__gt=0
            ).select_related('loan_type').order_by('loan_date')

            # For loan types that don't allow multiple concurrent loans, only the
            # oldest unrecovered loan of that type is deducted until it is fully paid
            single_loan_types_seen = set()
            loans_to_process = []
            for loan in active_loans:
                if not loan.loan_type.allow_multiple:
                    if loan.loan_type_id in single_loan_types_seen:
                        continue
                    single_loan_types_seen.add(loan.loan_type_id)
                loans_to_process.append(loan)

            total_deductions = Decimal('0.00')
            loan_details = []

            for loan in loans_to_process:
                # Check if installment is due in this pay period
                if loan.repayment_start_date <= pay_period.end_date:
                    installment_amount = min(loan.installment_amount, loan.remaining_balance)

                    if installment_amount > 0:
                        total_deductions += installment_amount

                        loan_details.append({
                            'loan_id': loan.id,
                            'loan_type': loan.loan_type.loan_name,
                            'installment_amount': installment_amount,
                            'remaining_balance': loan.remaining_balance,
                            'due_date': loan.repayment_start_date
                        })

            return total_deductions, loan_details

        except Exception as e:
            print(f"Error calculating loan deductions: {str(e)}")
            return Decimal('0.00'), []

    @staticmethod
    def calculate_advance_recovery(employee: 'EmployeeBasicInformation',
                                   pay_period: 'PayPeriod') -> Tuple[Decimal, List[Dict]]:
        """
        Calculate salary advance recovery for the pay period.

        Args:
            employee: Employee instance
            pay_period: Pay period instance

        Returns:
            Tuple of (total_advance_recovery, advance_details_list)
        """
        try:
            # Get disbursed advances with remaining balance. This used to read
            # status='APPROVED', which recovered money that had not been handed over.
            active_advances = SalaryAdvance.objects.filter(
                employee=employee,
                status__in=SalaryAdvance.RECOVERABLE_STATUSES,
                remaining_balance__gt=0
            )

            total_recovery = Decimal('0.00')
            advance_details = []

            for advance in active_advances:
                recovery_amount = min(advance.installment_amount, advance.remaining_balance)

                if recovery_amount > 0:
                    total_recovery += recovery_amount

                    advance_details.append({
                        'advance_id': advance.id,
                        'advance_date': advance.advance_date,
                        'recovery_amount': recovery_amount,
                        'remaining_balance': advance.remaining_balance,
                        'installment_amount': advance.installment_amount
                    })

            return total_recovery, advance_details

        except Exception as e:
            print(f"Error calculating advance recovery: {str(e)}")
            return Decimal('0.00'), []

    @staticmethod
    def validate_payroll_calculation(payroll_record: 'PayrollRecord') -> Dict:
        """
        Validate payroll calculation for accuracy and completeness.

        Args:
            payroll_record: PayrollRecord instance to validate

        Returns:
            Dictionary with validation results
        """
        validation_results = {
            'is_valid': True,
            'warnings': [],
            'errors': []
        }

        try:
            # Validate gross salary calculation
            calculated_gross = (
                    payroll_record.base_salary +
                    payroll_record.total_allowances +
                    payroll_record.total_overtime +
                    payroll_record.total_bonuses
            )

            if abs(calculated_gross - payroll_record.gross_salary) > Decimal('0.01'):
                validation_results['errors'].append(
                    f"Gross salary mismatch: calculated {calculated_gross}, recorded {payroll_record.gross_salary}"
                )
                validation_results['is_valid'] = False

            # Validate net salary calculation
            calculated_net = payroll_record.gross_salary - payroll_record.total_deductions

            if abs(calculated_net - payroll_record.net_salary) > Decimal('0.01'):
                validation_results['errors'].append(
                    f"Net salary mismatch: calculated {calculated_net}, recorded {payroll_record.net_salary}"
                )
                validation_results['is_valid'] = False

            # Validate total deductions
            calculated_deductions = (
                    payroll_record.tax_deductions +
                    payroll_record.loan_deductions +
                    payroll_record.advance_deductions
            )

            # Add other deductions from line items
            other_deductions = payroll_record.line_items.filter(
                line_item_type__in=['DEDUCTION', 'OTHER']
            ).aggregate(total=Sum('amount'))['total'] or Decimal('0.00')

            calculated_deductions += other_deductions

            if abs(calculated_deductions - payroll_record.total_deductions) > Decimal('0.01'):
                validation_results['warnings'].append(
                    f"Deductions total mismatch: calculated {calculated_deductions}, recorded {payroll_record.total_deductions}"
                )

            # Check for negative net salary
            if payroll_record.net_salary < 0:
                validation_results['warnings'].append(
                    f"Negative net salary: {payroll_record.net_salary}"
                )

            # Check working days logic
            if payroll_record.days_worked + payroll_record.days_absent + payroll_record.days_on_leave > payroll_record.total_working_days:
                validation_results['errors'].append(
                    "Working days calculation error: sum of worked, absent, and leave days exceeds total working days"
                )
                validation_results['is_valid'] = False

        except Exception as e:
            validation_results['errors'].append(f"Validation error: {str(e)}")
            validation_results['is_valid'] = False

        return validation_results

    @staticmethod
    def generate_payroll_report_data(payroll_run: 'PayrollRun') -> Dict:
        """
        Generate comprehensive payroll report data.

        Args:
            payroll_run: PayrollRun instance

        Returns:
            Dictionary with comprehensive payroll report data
        """
        try:
            records = payroll_run.payroll_records.all()

            # Basic summary
            summary = {
                'payroll_run_id': payroll_run.id,
                'payroll_run_name': payroll_run.run_name,
                'company': payroll_run.company.name,
                'pay_period': payroll_run.pay_period.period_name,
                'status': payroll_run.status,
                'total_employees': records.count(),
                'calculation_date': payroll_run.calculation_completed_at,
                'approval_date': payroll_run.approved_at,
                'finalization_date': payroll_run.finalized_at,
            }

            # Financial summary
            financial_summary = {
                'total_base_salary': records.aggregate(Sum('base_salary'))['base_salary__sum'] or 0,
                'total_allowances': records.aggregate(Sum('total_allowances'))['total_allowances__sum'] or 0,
                'total_overtime': records.aggregate(Sum('total_overtime'))['total_overtime__sum'] or 0,
                'total_bonuses': records.aggregate(Sum('total_bonuses'))['total_bonuses__sum'] or 0,
                'total_gross_pay': records.aggregate(Sum('gross_salary'))['gross_salary__sum'] or 0,
                'total_tax_deductions': records.aggregate(Sum('tax_deductions'))['tax_deductions__sum'] or 0,
                'total_loan_deductions': records.aggregate(Sum('loan_deductions'))['loan_deductions__sum'] or 0,
                'total_advance_deductions': records.aggregate(Sum('advance_deductions'))[
                                                'advance_deductions__sum'] or 0,
                'total_deductions': records.aggregate(Sum('total_deductions'))['total_deductions__sum'] or 0,
                'total_net_pay': records.aggregate(Sum('net_salary'))['net_salary__sum'] or 0,
            }

            # Department-wise breakdown
            department_breakdown = []
            departments = records.values('employee__employee_department__name').distinct()

            for dept in departments:
                dept_name = dept['employee__employee_department__name'] or 'No Department'
                dept_records = records.filter(employee__employee_department__name=dept_name)

                department_breakdown.append({
                    'department': dept_name,
                    'employee_count': dept_records.count(),
                    'total_gross': dept_records.aggregate(Sum('gross_salary'))['gross_salary__sum'] or 0,
                    'total_net': dept_records.aggregate(Sum('net_salary'))['net_salary__sum'] or 0,
                })

            # Line item breakdown
            line_items = PayrollLineItem.objects.filter(
                payroll_record__payroll_run=payroll_run
            ).values('line_item_type').annotate(
                total_amount=Sum('amount'),
                count=Count('id')
            )

            line_item_breakdown = list(line_items)

            # Payment method summary
            payment_methods = PaymentMethod.objects.filter(
                employee__in=[record.employee for record in records],
                is_primary=True
            ).values('method_type').annotate(
                employee_count=Count('employee'),
                total_amount=Sum('employee__payroll_records__net_salary',
                                 filter=Q(employee__payroll_records__payroll_run=payroll_run))
            )

            payment_method_summary = list(payment_methods)

            return {
                'summary': summary,
                'financial_summary': financial_summary,
                'department_breakdown': department_breakdown,
                'line_item_breakdown': line_item_breakdown,
                'payment_method_summary': payment_method_summary,
                'generated_at': timezone.now()
            }

        except Exception as e:
            print(f"Error generating payroll report: {str(e)}")
            return {}

class PayrollIntegrationUtils:
    """Utility class for integrating payroll with other systems"""

    @staticmethod
    def prepare_bank_transfer_file(payroll_run: 'PayrollRun', file_format: str = 'csv') -> Dict:
        """
        Prepare bank transfer file data for salary payments.

        Args:
            payroll_run: PayrollRun instance
            file_format: Format for the file ('csv', 'excel', 'txt')

        Returns:
            Dictionary with file data and metadata
        """
        try:
            records = payroll_run.payroll_records.filter(
                is_paid=False,
                net_salary__gt=0
            ).select_related('employee').prefetch_related(
                'employee__payment_methods'
            )

            transfer_data = []

            for record in records:
                # Get primary payment method
                payment_method = record.employee.payment_methods.filter(
                    is_primary=True,
                    is_active=True,
                    method_type='BANK'
                ).first()

                if payment_method:
                    credentials = payment_method.credentials

                    transfer_data.append({
                        'employee_id': record.employee.employee_id,
                        'employee_name': f"{record.employee.employee_first_name} {record.employee.employee_last_name}",
                        'account_number': credentials.get('account_number'),
                        'bank_name': credentials.get('bank_name'),
                        'branch_name': credentials.get('branch_name'),
                        'routing_number': credentials.get('routing_number'),
                        'swift_code': credentials.get('swift_code'),
                        'amount': str(record.net_salary),
                        'currency': 'USD',  # Can be made configurable
                        'reference': f"Salary-{payroll_run.pay_period.period_name}-{record.employee.employee_id}"
                    })

            return {
                'transfer_data': transfer_data,
                'total_amount': sum(Decimal(item['amount']) for item in transfer_data),
                'total_records': len(transfer_data),
                'payroll_run_id': payroll_run.id,
                'company': payroll_run.company.name,
                'pay_period': payroll_run.pay_period.period_name,
                'generated_at': timezone.now()
            }

        except Exception as e:
            print(f"Error preparing bank transfer file: {str(e)}")
            return {}

    @staticmethod
    def update_loan_balances_after_payroll(payroll_run: 'PayrollRun') -> Dict:
        """
        Update loan balances after payroll finalization.

        Args:
            payroll_run: PayrollRun instance

        Returns:
            Dictionary with update results
        """
        try:
            updated_loans = []

            # Get all loan line items from this payroll run
            loan_line_items = PayrollLineItem.objects.filter(
                payroll_record__payroll_run=payroll_run,
                line_item_type='LOAN',
                loan__isnull=False
            ).select_related('loan')

            for line_item in loan_line_items:
                loan = line_item.loan
                old_balance = loan.remaining_balance

                # Update loan balance
                loan.remaining_balance -= line_item.amount
                loan.total_paid += line_item.amount

                # Check if loan is fully paid
                if loan.remaining_balance <= 0:
                    loan.status = 'COMPLETED'
                    loan.remaining_balance = Decimal('0.00')

                loan.save()

                updated_loans.append({
                    'loan_id': loan.id,
                    'employee_id': loan.employee.employee_id,
                    'payment_amount': line_item.amount,
                    'old_balance': old_balance,
                    'new_balance': loan.remaining_balance,
                    'status': loan.status
                })

            return {
                'updated_loans': updated_loans,
                'total_updated': len(updated_loans),
                'total_amount_paid': sum(item['payment_amount'] for item in updated_loans)
            }

        except Exception as e:
            print(f"Error updating loan balances: {str(e)}")
            return {}

    @staticmethod
    def update_advance_balances_after_payroll(payroll_run: 'PayrollRun') -> Dict:
        """
        Update salary advance balances after payroll finalization.

        Args:
            payroll_run: PayrollRun instance

        Returns:
            Dictionary with update results
        """
        try:
            updated_advances = []

            # Get all advance line items from this payroll run
            advance_line_items = PayrollLineItem.objects.filter(
                payroll_record__payroll_run=payroll_run,
                line_item_type='ADVANCE',
                advance__isnull=False
            ).select_related('advance')

            for line_item in advance_line_items:
                advance = line_item.advance
                old_balance = advance.remaining_balance

                # Update advance balance
                advance.remaining_balance -= line_item.amount
                advance.total_recovered += line_item.amount

                # Check if advance is fully recovered
                if advance.remaining_balance <= 0:
                    advance.status = 'COMPLETED'
                    advance.remaining_balance = Decimal('0.00')

                advance.save()

                updated_advances.append({
                    'advance_id': advance.id,
                    'employee_id': advance.employee.employee_id,
                    'recovery_amount': line_item.amount,
                    'old_balance': old_balance,
                    'new_balance': advance.remaining_balance,
                    'status': advance.status
                })

            return {
                'updated_advances': updated_advances,
                'total_updated': len(updated_advances),
                'total_amount_recovered': sum(item['recovery_amount'] for item in updated_advances)
            }

        except Exception as e:
            print(f"Error updating advance balances: {str(e)}")
            return {}
        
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
                    'Absent Days','Late Days','AIT','S/N'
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
            absent_deduction_cols = ['Absent', 'Late']  # These are attendance deductions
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
                    remarks = str(record_data.get('Remarks', ''))  # Show full remarks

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
                        absent_deduction, late_deduction,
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

            def get_all_outstanding_headers(records):
                """Get all unique outstanding deduction types across all employees"""
                headers = set()
                for record_data in records:
                    outstanding = record_data.get('Outstanding for Current Month', {})
                    if isinstance(outstanding, dict):
                        headers.update(outstanding.keys())
                return sorted(list(headers))

            outstanding_headers = get_all_outstanding_headers(data)
            if outstanding_headers:
                elements.append(PageBreak())

                # Outstanding deductions table
                outstanding_table_data = []

                # Main header row
                outstanding_table_data.append([Paragraph('<b>Outstandings to be Adjusted Next Month</b>',
                    ParagraphStyle('OutstandingMainHeader', fontSize=12, alignment=TA_CENTER,
                                fontName='Helvetica-Bold', textColor=colors.white))])

                # Sub-header row
                sub_header_style = ParagraphStyle('OutstandingSubHeader', fontSize=9,
                                                alignment=TA_CENTER, fontName='Helvetica-Bold',
                                                textColor=colors.black)
                sub_headers = [
                    Paragraph('S/N', sub_header_style),
                    Paragraph('Employee ID', sub_header_style),
                    Paragraph('Name', sub_header_style),
                    Paragraph('Designation', sub_header_style),
                    Paragraph('Joining Date', sub_header_style)
                ]
                for header in outstanding_headers:
                    sub_headers.append(Paragraph(header, sub_header_style))
                outstanding_table_data.append(sub_headers)

                # Initialize totals dictionary
                totals = {header: 0 for header in outstanding_headers}

                # Data rows
                for idx, record_data in enumerate(data, 1):
                    outstanding_dict = record_data.get('Outstanding for Current Month', {})

                    # Check if any outstanding value is greater than 0
                    has_outstanding = any(float(outstanding_dict.get(header, 0) or 0) > 0 for header in outstanding_headers)

                    if has_outstanding:
                        row_style = ParagraphStyle('OutstandingData', fontSize=8, alignment=TA_CENTER)
                        row = [
                            Paragraph(str(idx), row_style),
                            Paragraph(str(record_data.get('EMP.ID', '')), row_style),
                            Paragraph(str(record_data.get('Name', '')), row_style),
                            Paragraph(str(record_data.get('Designation', '')), row_style),
                            Paragraph(str(record_data.get('J.Date', '')), row_style)
                        ]

                        for header in outstanding_headers:
                            value = outstanding_dict.get(header, 0)
                            # Add to totals
                            totals[header] += float(value) if value else 0
                            formatted_value = f"{float(value):,.2f}" if value else "0.00"
                            row.append(Paragraph(formatted_value, row_style))

                        outstanding_table_data.append(row)

                # Add totals row
                total_row_style = ParagraphStyle('OutstandingTotal', fontSize=9,
                                                alignment=TA_CENTER, fontName='Helvetica-Bold')
                total_row = [
                    Paragraph('', total_row_style),  # S/N
                    Paragraph('', total_row_style),  # Employee ID
                    Paragraph('', total_row_style),  # Name
                    Paragraph('', total_row_style),  # Designation
                    Paragraph('<b>Total:</b>', total_row_style)  # Joining Date column shows "Total:"
                ]
                for header in outstanding_headers:
                    total_value = totals[header]
                    formatted_total = f"{total_value:,.2f}"
                    total_row.append(Paragraph(f'<b>{formatted_total}</b>', total_row_style))
                outstanding_table_data.append(total_row)

                # Calculate column widths
                num_cols = 5 + len(outstanding_headers)
                col_widths = [30, 80, 120, 100, 80] + [100] * len(outstanding_headers)

                # Create table
                outstanding_table = Table(outstanding_table_data, colWidths=col_widths, repeatRows=2)

                # Style the table
                table_styles = [
                    # Main header styling
                    ('SPAN', (0, 0), (-1, 0)),
                    ('BACKGROUND', (0, 0), (-1, 0), colors.seagreen),
                    ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
                    ('BOTTOMPADDING', (0, 0), (-1, 0), 10),
                    ('TOPPADDING', (0, 0), (-1, 0), 10),

                    # Sub-header styling
                    ('BACKGROUND', (0, 1), (-1, 1), colors.lightgreen),
                    ('BOTTOMPADDING', (0, 1), (-1, 1), 8),
                    ('TOPPADDING', (0, 1), (-1, 1), 8),

                    # Data rows styling
                    ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 5),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 5),

                    # Totals row styling
                    ('BACKGROUND', (0, -1), (-1, -1), colors.lightblue),
                    ('TOPPADDING', (0, -1), (-1, -1), 10),
                    ('BOTTOMPADDING', (0, -1), (-1, -1), 10),
                    ('LINEABOVE', (0, -1), (-1, -1), 2, colors.black),
                ]

                # Add alternating row colors for data (excluding header and total rows)
                for i in range(2, len(outstanding_table_data) - 1, 2):
                    table_styles.append(('BACKGROUND', (0, i), (-1, i), colors.HexColor('#f0f0f0')))

                outstanding_table.setStyle(TableStyle(table_styles))

                elements.append(Spacer(1, 0.3*inch))
                elements.append(outstanding_table)
                elements.append(PageBreak())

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

        base_order = [
            'S/N', 'EMP.ID', 'Location', 'Name', 'Designation', 'J.Date',
            'Gross Salary', 'Work Days', 'Absent Days', 'Holidays', 'Late Days'
        ]

        all_columns = df.columns.tolist()

        leave_cols = [c for c in all_columns if c in ['Annual Leave', 'Casual Leave', 'Sick Leave'] or 
              ('Leave' in c and c not in base_order and c not in ['Leave Types'])]
        
        outstanding_cols = [c for c in all_columns if c.startswith('Outstanding') and 'Outstanding for Current Month' not in c]
        
        if outstanding_cols:
            df['Outstanding Total'] = df[outstanding_cols].sum(axis=1)
            outstanding_cols_with_total = outstanding_cols + ['Outstanding Total']
        else:
            outstanding_cols_with_total = outstanding_cols
        
        exclude_from_benefits = base_order + leave_cols + [
            'Benefits', 'Gross Pay', 'Absent', 'Late', 'Total Income', 
            'Adv', 'Loan', 'AIT', 'Adjust', 'Total', 'Net Wages', 'Remarks',
            'Payment Method', 'Bank Name', 'Account Number', 'Leave Types'
        ]
        benefit_cols = [c for c in all_columns if c not in exclude_from_benefits and 
                        not c.startswith('Outstanding')]
        
        standard_fields = base_order + leave_cols + benefit_cols + [
            'Benefits', 'Gross Pay', 'Absent', 'Late', 'Total Income', 
            'Adv', 'Loan', 'AIT', 'Adjust', 'Total', 'Net Wages', 'Remarks',
            'Payment Method', 'Bank Name', 'Account Number', 'Leave Types'
        ]
        deduction_cols = [c for c in all_columns if c not in standard_fields and not c.startswith('Outstanding')]

        desired_order = (
            base_order[:11] +
            leave_cols +
            benefit_cols +
            ['Benefits', 'Gross Pay', 'Absent', 'Late', 'Total Income', 'Adv', 'Loan', 'AIT'] +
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
            'Absent Days', 'Late Days', 'AIT', 'S/N'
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
        absent_deduction_cols = ['Absent', 'Late']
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
                    'Remarks': record_data.get('Remarks', '') or '',
                }
                for leave_type in leave_cols:
                    row_values[leave_type] = leave_types_data.get(leave_type, 0) if isinstance(leave_types_data, dict) else 0
                for deduction_type in dynamic_deduction_cols:
                    row_values[deduction_type] = float(record_data.get(deduction_type, 0) or 0)

                for name in header_row_2:
                    if name == 'Gross Pay':
                        value = f"={col_letter['Gross Salary']}{row_num}+{col_letter['Benefits']}{row_num}"
                    elif name == 'Total Income':
                        value = f"=MAX(0,{col_letter['Gross Pay']}{row_num}-{col_letter['Absent']}{row_num}-{col_letter['Late']}{row_num})"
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
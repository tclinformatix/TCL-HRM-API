import traceback
from decimal import Decimal
from django.db import transaction
from django.db.models import Sum, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.response import Response
from datetime import timedelta

from service_payroll.audit_utils import AuditLogMixin
from service_payroll.serializers import *
from service_payroll.utils.utils_salary_structure import PayrollCalculationUtils
from attendance.models import AttendanceRecord
from service_leave_management.models import LeaveRequest
from ...utils.utils_tax import TaxCalculationService


def get_queryset():
    return PayrollRun.objects.all().select_related(
        'company', 'pay_period', 'approved_by'
    ).prefetch_related('payroll_records')


class PayrollRunViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing payroll runs with full CRUD operations and audit logging.
    """
    permission_classes = [AllowAny]

    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all payroll runs"""
        try:
            queryset = get_queryset()

            # Filter by company if provided
            company_id = request.query_params.get('company_id')
            if company_id:
                queryset = queryset.filter(company_id=company_id)

            # Filter by status if provided
            status_filter = request.query_params.get('status')
            if status_filter:
                queryset = queryset.filter(status=status_filter)

            serializer = PayrollRunListSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollRun',
                record_id='all'
            )

            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch payroll runs: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=True, methods=['get'])
    def fetch_payroll_run(self, request, pk=None):
        """Fetch a single payroll run with details"""
        try:
            payroll_run = get_object_or_404(PayrollRun, pk=pk)
            serializer = PayrollRunSerializer(payroll_run)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollRun',
                record_id=str(pk)
            )

            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Payroll run not found: {str(e)}"},
                status=status.HTTP_404_NOT_FOUND
            )

    @action(detail=False, methods=['post'])
    def create_payroll_run(self, request):
        """Create a new payroll run"""
        try:
            serializer = PayrollRunSerializer(data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    payroll_run = serializer.save()

                    # Log the create action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='PayrollRun',
                        record_id=str(payroll_run.id),
                        changes=serializer.data
                    )

                    return Response(serializer.data, status=status.HTTP_201_CREATED)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response(
                {"error": f"Failed to create payroll run: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=True, methods=['put'])
    def update_payroll_run(self, request, pk=None):
        """Update a payroll run"""
        try:
            payroll_run = get_object_or_404(PayrollRun, pk=pk)

            # Check if payroll run can be updated
            if payroll_run.status in ['FINALIZED', 'PAID']:
                return Response(
                    {"error": "Cannot update finalized or paid payroll run"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            old_data = PayrollRunSerializer(payroll_run).data
            serializer = PayrollRunSerializer(payroll_run, data=request.data)

            if serializer.is_valid():
                with transaction.atomic():
                    serializer.save()

                    # Get new data and compare for changes
                    new_data = serializer.data
                    changes = self._get_changes(old_data, new_data)

                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='PayrollRun',
                        record_id=str(pk),
                        changes=changes
                    )

                    return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response(
                {"error": f"Failed to update payroll run: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=True, methods=['delete'])
    def delete_payroll_run(self, request, pk=None):
        """Delete a payroll run"""
        try:
            payroll_run = get_object_or_404(PayrollRun, pk=pk)

            # Check if payroll run can be deleted
            if payroll_run.status in ['FINALIZED', 'PAID']:
                return Response(
                    {"error": "Cannot delete finalized or paid payroll run"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            payroll_run_data = PayrollRunSerializer(payroll_run).data

            with transaction.atomic():
                payroll_run.delete()

                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='PayrollRun',
                    record_id=str(pk),
                    changes=payroll_run_data
                )

                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response(
                {"error": f"Failed to delete payroll run: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=True, methods=['post'])
    def calculate_payroll(self, request, pk=None):
        """Calculate payroll for all employees in the payroll run"""
        try:
            payroll_run = get_object_or_404(PayrollRun, pk=pk)

            # Check if payroll run can be calculated
            if payroll_run.status not in ['DRAFT', 'PROCESSING']:
                return Response(
                    {"error": "Payroll run must be in DRAFT or PROCESSING status to calculate"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            with transaction.atomic():
                # Update status to processing
                payroll_run.status = 'PROCESSING'
                payroll_run.calculation_started_at = timezone.now()
                payroll_run.save()

                # Get calculation parameters
                calc_data = request.data
                include_overtime = calc_data.get('include_overtime', True)
                include_bonuses = calc_data.get('include_bonuses', True)
                include_loans = calc_data.get('include_loans', True)
                include_advances = calc_data.get('include_advances', True)
                employee_ids = calc_data.get('employee_ids', [])

                # Get employees to calculate
                employee_filter = Q(
                    employee_company=payroll_run.company,
                    employee_status='Active'
                )
                
                if employee_ids:
                    employee_filter &= Q(employee_id__in=employee_ids)

                employees = EmployeeBasicInformation.objects.filter(employee_filter).select_related(
                    'employee_company'
                ).prefetch_related(
                    'salary_assignments',
                    'allowances__allowance_type',
                    'deductions__deduction_type',
                    'loans',
                    'salary_advances'
                )

                # Clear existing payroll records
                payroll_run.payroll_records.all().delete()

                # Initialize totals
                calculation_summary = {
                    'total_employees': 0,
                    'total_gross_pay': Decimal('0.00'),
                    'total_deductions': Decimal('0.00'),
                    'total_net_pay': Decimal('0.00'),
                    'calculation_errors': []
                }

                # Calculate payroll for each employee
                for employee in employees:
                    try:
                        payroll_record = self._calculate_employee_payroll(
                            payroll_run, employee, include_overtime, include_bonuses,
                            include_loans, include_advances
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
                    except Exception as e:
                        calculation_summary['calculation_errors'].append(
                            f"Error calculating payroll for employee {employee.employee_id}: {str(e)}"
                        )

                # Update payroll run totals
                payroll_run.total_employees = calculation_summary['total_employees']
                payroll_run.total_gross_pay = calculation_summary['total_gross_pay']
                payroll_run.total_deductions = calculation_summary['total_deductions']
                payroll_run.total_net_pay = calculation_summary['total_net_pay']
                payroll_run.status = 'CALCULATED'
                payroll_run.calculation_completed_at = timezone.now()
                payroll_run.save()

                # Log the action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='PayrollRun',
                    record_id=str(pk),
                    changes={
                        'action': 'CALCULATE_PAYROLL',
                        **calculation_summary,
                        'calculation_parameters': calc_data
                    }
                )

                return Response({
                    'message': 'Payroll calculated successfully',
                    **calculation_summary
                }, status=status.HTTP_200_OK)

        except Exception as e:
            # Rollback status if calculation fails
            if 'payroll_run' in locals():
                payroll_run.status = 'DRAFT'
                payroll_run.save()
            
            return Response(
                {"error": f"Failed to calculate payroll: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    def _calculate_employee_payroll(self, payroll_run, employee, include_overtime=True,
                                   include_bonuses=True, include_loans=True, include_advances=True):
        """Calculate payroll for a single employee"""
        try:
            # Get employee's active salary structure
            salary_structure = EmployeeSalaryStructure.objects.filter(
                employee=employee,
                is_active=True,
                effective_from__lte=payroll_run.pay_period.end_date
            ).order_by('-effective_from').first()

            if not salary_structure:
                return None

            # Get salary details
            salary_type, base_salary = salary_structure.salary_type
            
            # Calculate working days and hours
            working_data = self._calculate_working_data(employee, payroll_run.pay_period)
            print("working data")
            print(working_data)
            print()
            
            # Calculate actual base salary based on working hours/days
            if salary_type == "HOURLY_RATE":
                actual_base_salary = base_salary * working_data['total_workhours']
            else:
                # For fixed salary, could be pro-rated based on working days
                actual_base_salary = base_salary

            print("base salary")
            print(actual_base_salary)
            print()

            # Calculate allowances
            allowance_data = self._calculate_allowances(employee, actual_base_salary, payroll_run.company)

            print("allowance_data")
            print(allowance_data)
            print()
            
            # Calculate overtime
            overtime_data = self._calculate_overtime(employee, payroll_run.pay_period) if include_overtime else {
                'total_overtime': Decimal('0.00'),
                'overtime_hours': Decimal('0.00'),
                'line_items': []
            }

            print("overtime_data")
            print(overtime_data)
            print()
            
            # Calculate bonuses
            bonus_data = self._calculate_bonuses(employee, payroll_run.pay_period) if include_bonuses else {
                'total_bonuses': Decimal('0.00'),
                'line_items': []
            }

            print("bonus_data")
            print(bonus_data)
            print()

            # Calculate gross salary
            gross_salary = (actual_base_salary + allowance_data['total_allowances'] + 
                          overtime_data['total_overtime'] + bonus_data['total_bonuses'])
            print("gross_salary")
            print(gross_salary)
            print()

            # Calculate deductions
            deduction_data = self._calculate_deductions(employee, gross_salary, payroll_run.company)

            print("deduction_data")
            print(deduction_data)
            print()
            
            # Calculate tax
            tax_data = self._calculate_tax(gross_salary, payroll_run.company)

            print("tax_data")
            print(tax_data)
            print()
            
            # Calculate loan deductions
            loan_data = self._calculate_loan_deductions(employee,payroll_run.pay_period) if include_loans else {
                'loan_deductions': Decimal('0.00'),
                'line_items': []
            }

            print("loan_data")
            print(loan_data)
            print()
            
            # Calculate advance deductions
            advance_data = self._calculate_advance_deductions(employee,payroll_run.pay_period) if include_advances else {
                'advance_deductions': Decimal('0.00'),
                'line_items': []
            }

            print("advance_data")
            print(advance_data)
            print()

            # Calculate total deductions
            total_deductions = (deduction_data['total_deductions'] + tax_data['total_tax'] + 
                              loan_data['loan_deductions'] + advance_data['advance_deductions'])

            # Calculate net salary
            net_salary = gross_salary - total_deductions

            print("net_salary")
            print(net_salary)
            print()

            # Create payroll record
            payroll_record = PayrollRecord.objects.create(
                payroll_run=payroll_run,
                employee=employee,
                base_salary=actual_base_salary,
                total_allowances=allowance_data['total_allowances'],
                total_overtime=overtime_data['total_overtime'],
                total_bonuses=bonus_data['total_bonuses'],
                gross_salary=gross_salary,
                total_deductions=total_deductions,
                tax_deductions=tax_data['total_tax'],
                loan_deductions=loan_data['loan_deductions'],
                advance_deductions=advance_data['advance_deductions'],
                net_salary=net_salary,
                total_working_days=working_data['total_working_days'],
                days_worked=working_data['days_worked'],
                days_absent=working_data['days_absent'],
                days_on_leave=working_data['days_on_leave'],
                overtime_hours=overtime_data['overtime_hours']
            )

            # Create all line items
            all_line_items = (allowance_data['line_items'] + overtime_data['line_items'] + 
                            bonus_data['line_items'] + deduction_data['line_items'] + 
                            tax_data['line_items'] + loan_data['line_items'] + 
                            advance_data['line_items'])

            PayrollLineItem.objects.bulk_create([
                PayrollLineItem(payroll_record=payroll_record, **item_data)
                for item_data in all_line_items
            ])

            return payroll_record

        except Exception as e:
            raise Exception(f"Error calculating payroll for employee {employee.employee_id}: {str(e)}")

    def _calculate_working_data(self, employee, pay_period):
        """Calculate working days, hours, and leave data"""
        # Get approved leaves
        approved_leaves = LeaveRequest.objects.filter(
            employee=employee,
            status='Approved',
            leave_start_date__lte=pay_period.end_date,
            leave_end_date__gte=pay_period.start_date
        )
        
        leave_dates = set()
        for leave in approved_leaves:
            current = max(leave.leave_start_date, pay_period.start_date)
            end = min(leave.leave_end_date, pay_period.end_date)
            while current <= end:
                leave_dates.add(current)
                current += timedelta(days=1)

        # Get attendance records
        attendance_records = AttendanceRecord.objects.filter(
            employee=employee,
            date__range=[pay_period.start_date, pay_period.end_date],
            status__in=['present', 'late', 'half day']
        ).exclude(date__in=leave_dates)

        # Calculate totals
        totals = attendance_records.aggregate(
            total_workhours=Sum('workhours'),
            total_overtime=Sum('overtime_hours')
        )

        # Calculate working days in period (excluding weekends)
        current_date = pay_period.start_date
        total_working_days = 0
        while current_date <= pay_period.end_date:
            if current_date.weekday() < 5:  # Monday = 0, Friday = 4
                total_working_days += 1
            current_date += timedelta(days=1)

        return {
            'total_working_days': total_working_days,
            'days_worked': attendance_records.count(),
            'days_absent': total_working_days - attendance_records.count() - len(leave_dates),
            'days_on_leave': len(leave_dates),
            'total_workhours': totals['total_workhours'] or Decimal('0.00'),
            'total_overtime_hours': totals['total_overtime'] or Decimal('0.00')
        }

    def _calculate_allowances(self, employee, base_salary, company):
        """Calculate employee allowances"""
        allowances = EmployeeAllowance.objects.filter(
            employee=employee,
            allowance_type__company=company,
            is_active=True
        ).select_related('allowance_type')

        total_allowances = Decimal('0.00')
        line_items = []

        for allowance in allowances:
            amount = PayrollCalculationUtils.calculate_allowance_amount(allowance, base_salary)
            total_allowances += amount
            line_items.append({
                'line_item_type': 'ALLOWANCE',
                'description': allowance.allowance_type.allowance_name,
                'amount': amount,
                'allowance_type': allowance.allowance_type
            })

        return {
            'total_allowances': total_allowances,
            'line_items': line_items
        }

    def _calculate_deductions(self, employee, gross_salary, company):
        """Calculate employee deductions (excluding tax, loans, advances)"""
        deductions = EmployeeDeduction.objects.filter(
            employee=employee,
            deduction_type__company=company,
            is_active=True
        ).select_related('deduction_type')

        total_deductions = Decimal('0.00')
        line_items = []

        for deduction in deductions:
            amount = PayrollCalculationUtils.calculate_deduction_amount(deduction, gross_salary)
            total_deductions += amount
            line_items.append({
                'line_item_type': 'DEDUCTION',
                'description': deduction.deduction_type.deduction_name,
                'amount': amount,
                'deduction_type': deduction.deduction_type
            })

        return {
            'total_deductions': total_deductions,
            'line_items': line_items
        }

    def _calculate_tax(self, gross_salary, company):
        """Calculate tax deductions"""
        tax_calculation = TaxCalculationService.calculate_progressive_tax(gross_salary, company)
        total_tax = tax_calculation.get('total_tax', Decimal('0.00'))
        
        line_items = []
        if total_tax > 0:
            line_items.append({
                'line_item_type': 'TAX',
                'description': 'Income Tax',
                'amount': total_tax
            })

        return {
            'total_tax': total_tax,
            'line_items': line_items,
            'tax_breakdown': tax_calculation
        }

    def _calculate_overtime(self, employee, pay_period):
        """Calculate overtime payments"""
        overtime_records = OvertimeRecord.objects.filter(
            employee=employee,
            overtime_date__range=[pay_period.start_date, pay_period.end_date],
            status='APPROVED'
        ).select_related('overtime_type')

        total_overtime = Decimal('0.00')
        overtime_hours = Decimal('0.00')
        line_items = []

        for overtime in overtime_records:
            total_overtime += overtime.total_amount
            overtime_hours += overtime.hours_worked
            line_items.append({
                'line_item_type': 'OVERTIME',
                'description': f"Overtime - {overtime.overtime_date}",
                'amount': overtime.total_amount,
                'overtime_record': overtime
            })

        return {
            'total_overtime': total_overtime,
            'overtime_hours': overtime_hours,
            'line_items': line_items
        }

    def _calculate_bonuses(self, employee, pay_period):
        """Calculate bonus payments"""
        bonus_records = BonusRecord.objects.filter(
            employee=employee,
            bonus_date__range=[pay_period.start_date, pay_period.end_date],
            status='APPROVED'
        ).select_related('bonus_type')

        total_bonuses = Decimal('0.00')
        line_items = []

        for bonus in bonus_records:
            total_bonuses += bonus.bonus_amount
            line_items.append({
                'line_item_type': 'BONUS',
                'description': f"Bonus - {bonus.bonus_type.bonus_name}",
                'amount': bonus.bonus_amount,
                'bonus_record': bonus
            })

        return {
            'total_bonuses': total_bonuses,
            'line_items': line_items
        }

    def _calculate_loan_deductions(self, employee,pay_period):
        """Calculate loan repayment deductions"""
        # Fixed: Use ACTIVE status instead of APPROVED for loans being repaid
        active_loans = EmployeeLoan.objects.filter(
            employee=employee,
            status='ACTIVE',  
            remaining_balance__gte=0,
            repayment_start_date__lte = pay_period.start_date
        ).select_related('loan_type')

        loan_deductions = Decimal('0.00')
        line_items = []

        for loan in active_loans:
            installment = min(loan.installment_amount, loan.remaining_balance)
            loan_deductions += installment
            line_items.append({
                'line_item_type': 'LOAN',
                'description': f"Loan Repayment - {loan.loan_type.loan_name}",
                'amount': installment,
                'loan': loan
            })

        return {
            'loan_deductions': loan_deductions,
            'line_items': line_items
        }

    def _calculate_advance_deductions(self, employee,pay_period):
        """Calculate salary advance recovery deductions"""
        # Fixed: Use PAID status instead of APPROVED for advances being recovered
        active_advances = SalaryAdvance.objects.filter(
            employee=employee,
            status='PAID',  
            remaining_balance__gte=0,
            recovery_start_period__start_date__lte = pay_period.start_date
        )

        advance_deductions = Decimal('0.00')
        line_items = []

        for advance in active_advances:
            installment = min(advance.installment_amount, advance.remaining_balance)
            advance_deductions += installment
            line_items.append({
                'line_item_type': 'ADVANCE',
                'description': f"Advance Recovery - {advance.advance_date}",
                'amount': installment,
                'advance': advance
            })

        return {
            'advance_deductions': advance_deductions,
            'line_items': line_items
        }

    @action(detail=True, methods=['post'])
    def approve_payroll(self, request, pk=None):
        """Approve a calculated payroll run"""
        try:
            payroll_run = get_object_or_404(PayrollRun, pk=pk)

            if payroll_run.status != 'CALCULATED':
                return Response(
                    {"error": "Payroll run must be calculated before approval"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            serializer = PayrollApprovalSerializer(data=request.data)
            if serializer.is_valid():
                approved_by_id = serializer.validated_data['approved_by']
                approval_notes = serializer.validated_data.get('approval_notes', '')

                approved_by = get_object_or_404(EmployeeBasicInformation, employee_id=approved_by_id)

                with transaction.atomic():
                    payroll_run.status = 'APPROVED'
                    payroll_run.approved_by = approved_by
                    payroll_run.approved_at = timezone.now()
                    payroll_run.notes = approval_notes
                    payroll_run.save()

                    # Log the action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='PayrollRun',
                        record_id=str(pk),
                        changes={
                            'action': 'APPROVE_PAYROLL',
                            'approved_by': approved_by_id,
                            'approval_notes': approval_notes,
                            'approved_at': str(payroll_run.approved_at)
                        }
                    )

                    return Response({
                        'message': 'Payroll run approved successfully',
                        'status': payroll_run.status,
                        'approved_by': approved_by_id,
                        'approved_at': payroll_run.approved_at
                    }, status=status.HTTP_200_OK)

            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        except Exception as e:
            return Response(
                {"error": f"Failed to approve payroll: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=True, methods=['post'])
    def finalize_payroll(self, request, pk=None):
        """Finalize an approved payroll run"""
        try:
            payroll_run = get_object_or_404(PayrollRun, pk=pk)

            if payroll_run.status != 'APPROVED':
                return Response(
                    {"error": "Payroll run must be approved before finalization"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            with transaction.atomic():
                # Update payroll run status
                payroll_run.status = 'FINALIZED'
                payroll_run.finalized_at = timezone.now()
                payroll_run.save()

                # Process loan and advance updates
                loan_updates = []
                advance_updates = []
                repayment_records = []

                for record in payroll_run.payroll_records.all():
                    # Process loan deductions
                    loan_line_items = record.line_items.filter(line_item_type='LOAN')
                    for item in loan_line_items:
                        if item.loan:
                            # Update loan balance
                            item.loan.remaining_balance -= item.amount
                            item.loan.total_paid += item.amount
                            
                            # Check if loan is fully paid
                            if item.loan.remaining_balance <= 0:
                                item.loan.status = 'COMPLETED'
                            
                            loan_updates.append(item.loan)
                            
                            # Create repayment record
                            repayment_records.append(LoanRepayment(
                                loan=item.loan,
                                pay_period=payroll_run.pay_period,
                                repayment_date=payroll_run.pay_period.payment_date,
                                amount_paid=item.amount,
                                principal_amount=item.amount,  # Simplified - could calculate interest separately
                                interest_amount=Decimal('0.00')
                            ))

                    # Process advance deductions
                    advance_line_items = record.line_items.filter(line_item_type='ADVANCE')
                    for item in advance_line_items:
                        if item.advance:
                            # Update advance balance
                            item.advance.remaining_balance -= item.amount
                            item.advance.total_recovered += item.amount
                            
                            # Check if advance is fully recovered
                            if item.advance.remaining_balance <= 0:
                                item.advance.status = 'RECOVERED'
                            
                            advance_updates.append(item.advance)

                # Bulk update loans and advances
                if loan_updates:
                    EmployeeLoan.objects.bulk_update(loan_updates, ['remaining_balance', 'total_paid', 'status'])
                
                if advance_updates:
                    SalaryAdvance.objects.bulk_update(advance_updates, ['remaining_balance', 'total_recovered', 'status'])
                
                if repayment_records:
                    LoanRepayment.objects.bulk_create(repayment_records)

                # Update overtime and bonus records status
                overtime_line_items = PayrollLineItem.objects.filter(
                    payroll_record__payroll_run=payroll_run,
                    line_item_type='OVERTIME',
                    overtime_record__isnull=False
                ).select_related('overtime_record')
                
                overtime_records = []
                for item in overtime_line_items:
                    if item.overtime_record:
                        item.overtime_record.status = 'PAID'
                        overtime_records.append(item.overtime_record)
                
                if overtime_records:
                    OvertimeRecord.objects.bulk_update(overtime_records, ['status'])
                
                bonus_line_items = PayrollLineItem.objects.filter(
                    payroll_record__payroll_run=payroll_run,
                    line_item_type='BONUS',
                    bonus_record__isnull=False
                ).select_related('bonus_record')
                
                bonus_records = []
                for item in bonus_line_items:
                    if item.bonus_record:
                        item.bonus_record.status = 'PAID'
                        bonus_records.append(item.bonus_record)
                
                if bonus_records:
                    BonusRecord.objects.bulk_update(bonus_records, ['status'])

                # Log the action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='PayrollRun',
                    record_id=str(pk),
                    changes={
                        'action': 'FINALIZE_PAYROLL',
                        'finalized_at': str(payroll_run.finalized_at),
                        'loans_updated': len(loan_updates),
                        'advances_updated': len(advance_updates)
                    }
                )

                return Response({
                    'message': 'Payroll run finalized successfully',
                    'status': payroll_run.status,
                    'finalized_at': payroll_run.finalized_at
                }, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {"error": f"Failed to finalize payroll: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=True, methods=['post'])
    def mark_as_paid(self, request, pk=None):
        """Mark a finalized payroll run as paid"""
        try:
            payroll_run = get_object_or_404(PayrollRun, pk=pk)

            if payroll_run.status != 'FINALIZED':
                return Response(
                    {"error": "Payroll run must be finalized before marking as paid"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            payment_date = request.data.get('payment_date', timezone.now().date())

            with transaction.atomic():
                payroll_run.status = 'PAID'
                payroll_run.save()

                # Mark all payroll records as paid
                payroll_run.payroll_records.update(
                    is_paid=True,
                    payment_date=payment_date
                )

                # Log the action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='PayrollRun',
                    record_id=str(pk),
                    changes={
                        'action': 'MARK_AS_PAID',
                        'payment_date': str(payment_date)
                    }
                )

                return Response({
                    'message': 'Payroll run marked as paid successfully',
                    'status': payroll_run.status,
                    'payment_date': payment_date
                }, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {"error": f"Failed to mark payroll as paid: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=True, methods=['get'])
    def get_payroll_summary(self, request, pk=None):
        """Get summary of a payroll run"""
        try:
            payroll_run = get_object_or_404(PayrollRun, pk=pk)

            # Calculate summary data
            records = payroll_run.payroll_records.all()

            summary_data = {
                'total_employees': records.count(),
                'total_gross_pay': records.aggregate(Sum('gross_salary'))['gross_salary__sum'] or 0,
                'total_deductions': records.aggregate(Sum('total_deductions'))['total_deductions__sum'] or 0,
                'total_net_pay': records.aggregate(Sum('net_salary'))['net_salary__sum'] or 0,
                'total_allowances': records.aggregate(Sum('total_allowances'))['total_allowances__sum'] or 0,
                'total_overtime': records.aggregate(Sum('total_overtime'))['total_overtime__sum'] or 0,
                'total_bonuses': records.aggregate(Sum('total_bonuses'))['total_bonuses__sum'] or 0,
                'total_loan_deductions': records.aggregate(Sum('loan_deductions'))['loan_deductions__sum'] or 0,
                'total_advance_deductions': records.aggregate(Sum('advance_deductions'))['advance_deductions__sum'] or 0,
                'total_tax_deductions': records.aggregate(Sum('tax_deductions'))['tax_deductions__sum'] or 0,
            }

            serializer = PayrollSummarySerializer(summary_data)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollRun',
                record_id=f'{pk}_summary'
            )

            return Response(serializer.data, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {"error": f"Failed to get payroll summary: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=False, methods=['post'])
    def bulk_action(self, request):
        """Perform bulk actions on multiple payroll runs"""
        try:
            serializer = BulkPayrollActionSerializer(data=request.data)
            if serializer.is_valid():
                payroll_run_ids = serializer.validated_data['payroll_run_ids']
                action = serializer.validated_data['action']
                notes = serializer.validated_data.get('notes', '')
                approved_by_id = serializer.validated_data.get('approved_by')

                payroll_runs = PayrollRun.objects.filter(id__in=payroll_run_ids)
                updated_count = 0
                errors = []

                with transaction.atomic():
                    for payroll_run in payroll_runs:
                        try:
                            if action == 'APPROVE':
                                if payroll_run.status == 'CALCULATED':
                                    approved_by = get_object_or_404(EmployeeBasicInformation, employee_id=approved_by_id)
                                    payroll_run.status = 'APPROVED'
                                    payroll_run.approved_by = approved_by
                                    payroll_run.approved_at = timezone.now()
                                    payroll_run.notes = notes
                                    payroll_run.save()
                                    updated_count += 1
                                else:
                                    errors.append(f"Payroll run {payroll_run.id} is not in CALCULATED status")

                            elif action == 'FINALIZE':
                                if payroll_run.status == 'APPROVED':
                                    payroll_run.status = 'FINALIZED'
                                    payroll_run.finalized_at = timezone.now()
                                    payroll_run.save()
                                    updated_count += 1
                                else:
                                    errors.append(f"Payroll run {payroll_run.id} is not in APPROVED status")

                            elif action == 'CANCEL':
                                if payroll_run.status not in ['FINALIZED', 'PAID']:
                                    payroll_run.status = 'CANCELLED'
                                    payroll_run.save()
                                    updated_count += 1
                                else:
                                    errors.append(f"Cannot cancel finalized or paid payroll run {payroll_run.id}")

                        except Exception as e:
                            errors.append(f"Error processing payroll run {payroll_run.id}: {str(e)}")

                # Log the bulk action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='PayrollRun',
                    record_id='bulk_action',
                    changes={
                        'action': f'BULK_{action}',
                        'payroll_run_ids': payroll_run_ids,
                        'updated_count': updated_count,
                        'errors': errors
                    }
                )

                return Response({
                    'message': f'Bulk {action.lower()} completed',
                    'updated_count': updated_count,
                    'errors': errors
                }, status=status.HTTP_200_OK)

            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        except Exception as e:
            return Response(
                {"error": f"Failed to perform bulk action: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
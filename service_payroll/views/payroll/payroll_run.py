import traceback

from django.db import transaction
from django.db.models import Sum
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated,AllowAny
from rest_framework.response import Response

from service_payroll.audit_utils import AuditLogMixin
from service_payroll.serializers import *
from service_payroll.utils.utils_salary_structure import PayrollCalculationUtils
from attendance.models import AttendanceRecord
from service_leave_management.models import LeaveRequest
from datetime import timedelta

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
                if employee_ids:
                    employees = EmployeeBasicInformation.objects.filter(
                        employee_id__in=employee_ids,
                        employee_company=payroll_run.company,
                        employee_status='Active'
                    )
                else:
                    employees = EmployeeBasicInformation.objects.filter(
                        employee_company=payroll_run.company,
                        employee_status='Active'
                    )

                # Clear existing payroll records
                payroll_run.payroll_records.all().delete()

                total_employees = 0
                total_gross_pay = Decimal('0.00')
                total_deductions = Decimal('0.00')
                total_net_pay = Decimal('0.00')
                # Calculate payroll for each employee
                for employee in employees:
                    payroll_record = PayrollRunViewSet._calculate_employee_payroll(
                        payroll_run, employee, include_overtime, include_bonuses,
                        include_loans, include_advances
                    )

                    if payroll_record:
                        total_employees += 1
                        total_gross_pay += payroll_record.gross_salary
                        total_deductions += payroll_record.total_deductions
                        total_net_pay += payroll_record.net_salary

                # Update payroll run totals
                payroll_run.total_employees = total_employees
                payroll_run.total_gross_pay = total_gross_pay
                payroll_run.total_deductions = total_deductions
                payroll_run.total_net_pay = total_net_pay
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
                        'total_employees': total_employees,
                        'total_gross_pay': str(total_gross_pay),
                        'total_deductions': str(total_deductions),
                        'total_net_pay': str(str(total_net_pay)),
                        'calculation_parameters': calc_data
                    }
                )

                return Response({
                    'message': 'Payroll calculated successfully',
                    'total_employees': total_employees,
                    'total_gross_pay': total_gross_pay,
                    'total_deductions': total_deductions,
                    'total_net_pay': total_net_pay
                }, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {"error": f"Failed to calculate payroll: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @staticmethod
    def _calculate_employee_payroll(payroll_run, employee, include_overtime=True,
                                    include_bonuses=True, include_loans=True, include_advances=True):
        """Calculate payroll for a single employee"""
        try:
            # Get employee's salary structure
            salary_structure = EmployeeSalaryStructure.objects.filter(
                employee=employee,
                is_active=True
            ).first()

            if not salary_structure:
                return None

            # Calculate base salary (pro-rated if needed)
            salary_type,base_salary = salary_structure.salary_type
            hourly_rate = None

            approved_leaves = LeaveRequest.objects.filter(
                    employee=employee,
                    status='Approved',
                    leave_start_date__lte=payroll_run.pay_period.start_date,
                    leave_end_date__gte=payroll_run.pay_period.end_date
                )
            leave_dates = set()
            for leave in approved_leaves:
                current = leave.leave_start_date
                while current <= leave.leave_end_date:
                    leave_dates.add(current)
                    current += timedelta(days=1)
            attendance_records = AttendanceRecord.objects.filter(employee = employee,
                                date__range = [payroll_run.pay_period.start_date, payroll_run.pay_period.end_date],
                                status__in=['present', 'late', 'half day']).exclude(date__in=leave_dates)
            
            records = attendance_records.values('date', 'workhours', 'overtime_hours').order_by('date')

            total_working_days = records.count()
            totals = attendance_records.aggregate(
                total_workhours=Sum('workhours'),
                total_overtime=Sum('overtime_hours')
            )
            print("total working days")
            print(total_working_days)
            total_workhours = totals['total_workhours']
            total_overtime_hours = totals['total_overtime']

            if salary_type == "HOURLY_RATE":
                hourly_rate = base_salary
                base_salary = hourly_rate * total_workhours
            print("base salary")
            print(base_salary)
            # Get allowances
            allowances = EmployeeAllowance.objects.filter(
                employee=employee,
                allowance_type__company=payroll_run.company,
                is_active=True
            )

            total_allowances = Decimal('0.00')
            allowance_line_items = []

            for allowance in allowances:
                amount = PayrollCalculationUtils.calculate_allowance_amount(
                    allowance, base_salary
                )
                print("allowance")
                print(amount)
                total_allowances += amount
                allowance_line_items.append({
                    'line_item_type': 'ALLOWANCE',
                    'description': allowance.allowance_type.allowance_name,
                    'amount': amount,
                    'allowance_type': allowance.allowance_type
                })

            # Get overtime
            total_overtime = Decimal('0.00')
            overtime_hours = Decimal('0.00')
            overtime_line_items = []

            if include_overtime:
                overtime_records = OvertimeRecord.objects.filter(
                    employee=employee,
                    overtime_date__range=[payroll_run.pay_period.start_date, payroll_run.pay_period.end_date],
                    status='APPROVED'
                )

                for overtime in overtime_records:
                    total_overtime += overtime.total_amount
                    overtime_hours += overtime.hours_worked
                    overtime_line_items.append({
                        'line_item_type': 'OVERTIME',
                        'description': f"Overtime - {overtime.overtime_date}",
                        'amount': overtime.total_amount,
                        'overtime_record': overtime
                    })

            # Get bonuses
            total_bonuses = Decimal('0.00')
            bonus_line_items = []

            if include_bonuses:
                bonus_records = BonusRecord.objects.filter(
                    employee=employee,
                    bonus_date__range=[payroll_run.pay_period.start_date, payroll_run.pay_period.end_date],
                    status='APPROVED'
                )

                for bonus in bonus_records:
                    total_bonuses += bonus.bonus_amount
                    bonus_line_items.append({
                        'line_item_type': 'BONUS',
                        'description': f"Bonus - {bonus.bonus_type.bonus_name}",
                        'amount': bonus.bonus_amount,
                        'bonus_record': bonus
                    })

            # Calculate gross salary
            gross_salary = base_salary + total_allowances + total_overtime + total_bonuses

            # Get deductions
            deductions = EmployeeDeduction.objects.filter(
                employee=employee,
                deduction_type__company=payroll_run.company,
                is_active=True
            )

            total_deductions = Decimal('0.00')
            tax_deductions = Decimal('0.00')
            loan_deductions = Decimal('0.00')
            advance_deductions = Decimal('0.00')
            deduction_line_items = []

            for deduction in deductions:
                amount = PayrollCalculationUtils.calculate_deduction_amount(
                    deduction, gross_salary
                )
                total_deductions += amount
                print("deduction")
                print(amount)
                if deduction.deduction_type.category == 'TAX':
                    tax_deductions += amount

                deduction_line_items.append({
                    'line_item_type': 'DEDUCTION',
                    'description': deduction.deduction_type.deduction_name,
                    'amount': amount,
                    'deduction_type': deduction.deduction_type
                })

            # Get loan deductions
            if include_loans:
                active_loans = EmployeeLoan.objects.filter(
                    employee=employee,
                    status='APPROVED'
                )

                for loan in active_loans:
                    if loan.remaining_balance >= 0:
                        installment = min(loan.installment_amount, loan.remaining_balance)
                        print("loan")
                        print(installment)
                        loan_deductions += installment
                        total_deductions += installment

                        deduction_line_items.append({
                            'line_item_type': 'LOAN',
                            'description': f"Loan Repayment - {loan.loan_type.loan_name}",
                            'amount': installment,
                            'loan': loan
                        })

            # Get advance deductions
            if include_advances:
                active_advances = SalaryAdvance.objects.filter(
                    employee=employee,
                    status='APPROVED'
                )

                for advance in active_advances:
                    if advance.remaining_balance > 0:
                        installment = min(advance.installment_amount, advance.remaining_balance)
                        advance_deductions += installment
                        total_deductions += installment

                        deduction_line_items.append({
                            'line_item_type': 'ADVANCE',
                            'description': f"Advance Recovery - {advance.advance_date}",
                            'amount': installment,
                            'advance': advance
                        })

            # Calculate net salary
            net_salary = gross_salary - total_deductions


            # Create payroll record
            payroll_record = PayrollRecord.objects.create(
                payroll_run=payroll_run,
                employee=employee,
                base_salary=base_salary,
                total_allowances=total_allowances,
                total_overtime=total_overtime,
                total_bonuses=total_bonuses,
                gross_salary=gross_salary,
                total_deductions=total_deductions,
                tax_deductions=tax_deductions,
                loan_deductions=loan_deductions,
                advance_deductions=advance_deductions,
                net_salary=net_salary,
                total_working_days=total_working_days,
                days_worked=total_working_days,  # Simplified
                overtime_hours=overtime_hours
            )

            # Create line items
            all_line_items = allowance_line_items + overtime_line_items + bonus_line_items + deduction_line_items

            for item_data in all_line_items:
                PayrollLineItem.objects.create(
                    payroll_record=payroll_record,
                    **item_data
                )

            return payroll_record

        except Exception as e:
            print(traceback.print_exc())
            print(f"Error calculating payroll for employee {employee.employee_id}: {str(e)}")
            return None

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
                payroll_run.status = 'FINALIZED'
                payroll_run.finalized_at = timezone.now()
                payroll_run.save()

                # Update related loan and advance balances
                for record in payroll_run.payroll_records.all():
                    # Update loan balances
                    loan_line_items = record.line_items.filter(line_item_type='LOAN')
                    for item in loan_line_items:
                        if item.loan:
                            item.loan.remaining_balance -= item.amount
                            item.loan.total_paid += item.amount
                            item.loan.save()

                    # Update advance balances
                    advance_line_items = record.line_items.filter(line_item_type='ADVANCE')
                    for item in advance_line_items:
                        if item.advance:
                            item.advance.remaining_balance -= item.amount
                            item.advance.total_recovered += item.amount
                            item.advance.save()

                # Log the action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='PayrollRun',
                    record_id=str(pk),
                    changes={
                        'action': 'FINALIZE_PAYROLL',
                        'finalized_at': str(payroll_run.finalized_at)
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
                'total_advance_deductions': records.aggregate(Sum('advance_deductions'))[
                                                'advance_deductions__sum'] or 0,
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
                                    approved_by = get_object_or_404(EmployeeBasicInformation,
                                                                    employee_id=approved_by_id)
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

                            elif action == 'RECALCULATE':
                                if payroll_run.status in ['DRAFT', 'CALCULATED']:
                                    # Trigger recalculation logic here
                                    updated_count += 1
                                else:
                                    errors.append(f"Cannot recalculate payroll run {payroll_run.id} in current status")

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
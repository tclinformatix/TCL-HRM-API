from datetime import timedelta

from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from system_manager.utils.audit_log import AuditLogMixin
from service_payroll.serializers import *
from manage_permissions.manage_permission_decorators import require_permission


class LoanReportingViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for loan reporting and exports.
    """
    permission_classes = [IsAuthenticated]

    @require_permission(['loan-reports'],['view'])
    @action(detail=False, methods=['get'])
    def detailed_loan_report(self, request):
        """Generate detailed loan report"""
        try:
            # Filter parameters
            company_id = request.query_params.get('company_id')
            status_filter = request.query_params.get('status')
            loan_type_id = request.query_params.get('loan_type_id')
            date_from = request.query_params.get('date_from')
            date_to = request.query_params.get('date_to')

            # Build queryset
            queryset = EmployeeLoan.objects.select_related(
                'employee', 'loan_type', 'employee__employee_company'
            ).prefetch_related('repayments')

            if company_id:
                queryset = queryset.filter(loan_type__company_id=company_id)

            if status_filter:
                queryset = queryset.filter(status=status_filter)

            if loan_type_id:
                queryset = queryset.filter(loan_type_id=loan_type_id)

            if date_from:
                queryset = queryset.filter(loan_date__gte=date.fromisoformat(date_from))

            if date_to:
                queryset = queryset.filter(loan_date__lte=date.fromisoformat(date_to))

            # Generate report data
            report_data = []
            for loan in queryset:
                repayments_made = loan.repayments.count()
                last_payment_date = loan.repayments.order_by('-repayment_date').first()

                report_data.append({
                    'loan_id': loan.id,
                    'employee_id': loan.employee.employee_id,
                    'employee_name': f"{loan.employee.employee_first_name} {loan.employee.employee_last_name}",
                    'company': loan.employee.employee_company.name if loan.employee.employee_company else 'N/A',
                    'loan_type': loan.loan_type.loan_name,
                    'loan_amount': loan.loan_amount,
                    'interest_rate': loan.interest_rate,
                    'loan_date': loan.loan_date,
                    'repayment_start_date': loan.repayment_start_date,
                    'total_installments': loan.total_installments,
                    'installment_amount': loan.installment_amount,
                    'total_paid': loan.total_paid,
                    'remaining_balance': loan.remaining_balance,
                    'status': loan.status,
                    'repayments_made': repayments_made,
                    'last_payment_date': last_payment_date.repayment_date if last_payment_date else None,
                    'progress_percentage': (loan.total_paid / loan.loan_amount * 100) if loan.loan_amount > 0 else 0,
                    'approved_by': loan.approved_by.employee_id if loan.approved_by else None,
                    'approved_at': loan.approved_at
                })

            # Summary statistics
            total_loans = len(report_data)
            total_amount = sum(item['loan_amount'] for item in report_data)
            total_outstanding = sum(item['remaining_balance'] for item in report_data)
            total_collected = sum(item['total_paid'] for item in report_data)

            # Log the action
            self.log_action(
                request=request,
                action='READ',
                model_name='LoanReporting',
                record_id='detailed_report'
            )

            return Response({
                'filters_applied': {
                    'company_id': company_id,
                    'status': status_filter,
                    'loan_type_id': loan_type_id,
                    'date_from': date_from,
                    'date_to': date_to
                },
                'summary': {
                    'total_loans': total_loans,
                    'total_amount': total_amount,
                    'total_outstanding': total_outstanding,
                    'total_collected': total_collected,
                    'collection_rate': (total_collected / total_amount * 100) if total_amount > 0 else 0
                },
                'loans': report_data
            })
        except Exception as e:
            return Response(
                {"error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['loan-reports'],['view'])
    @action(detail=False, methods=['get'])
    def repayment_schedule_report(self, request):
        """Generate repayment schedule report for all active loans"""
        try:
            company_id = request.query_params.get('company_id')
            months_ahead = int(request.query_params.get('months_ahead', 6))

            # Get active loans
            queryset = EmployeeLoan.objects.filter(status='ACTIVE', remaining_balance__gt=0)
            if company_id:
                queryset = queryset.filter(loan_type__company_id=company_id)

            schedule_data = []

            for loan in queryset:
                # Generate remaining schedule for this loan
                remaining_installments = loan.total_installments - loan.repayments.count()

                if remaining_installments > 0:
                    last_payment = loan.repayments.order_by('-repayment_date').first()
                    if last_payment:
                        next_due_date = last_payment.repayment_date + timedelta(days=30)
                    else:
                        next_due_date = loan.repayment_start_date

                    # Generate schedule for specified months
                    monthly_installment = loan.remaining_balance / remaining_installments
                    current_balance = loan.remaining_balance

                    for i in range(min(remaining_installments, months_ahead)):
                        due_date = next_due_date + timedelta(days=30 * i)

                        # Calculate interest and principal
                        monthly_interest_rate = loan.interest_rate / 100 / 12
                        interest_amount = current_balance * monthly_interest_rate
                        principal_amount = monthly_installment - interest_amount

                        if i == remaining_installments - 1:  # Last installment
                            principal_amount = current_balance
                            monthly_installment = principal_amount + interest_amount

                        schedule_data.append({
                            'loan_id': loan.id,
                            'employee_id': loan.employee.employee_id,
                            'employee_name': f"{loan.employee.employee_first_name} {loan.employee.employee_last_name}",
                            'loan_type': loan.loan_type.loan_name,
                            'due_date': due_date,
                            'installment_number': loan.repayments.count() + i + 1,
                            'installment_amount': round(monthly_installment, 2),
                            'principal_amount': round(principal_amount, 2),
                            'interest_amount': round(interest_amount, 2),
                            'balance_before': round(current_balance, 2),
                            'balance_after': round(current_balance - principal_amount, 2)
                        })

                        current_balance -= principal_amount

            # Sort by due date
            schedule_data.sort(key=lambda x: x['due_date'])

            # Monthly summary
            monthly_summary = {}
            for item in schedule_data:
                month_key = item['due_date'].strftime('%Y-%m')
                if month_key not in monthly_summary:
                    monthly_summary[month_key] = {
                        'month': month_key,
                        'total_collections': 0,
                        'loan_count': 0,
                        'total_principal': 0,
                        'total_interest': 0
                    }

                monthly_summary[month_key]['total_collections'] += item['installment_amount']
                monthly_summary[month_key]['loan_count'] += 1
                monthly_summary[month_key]['total_principal'] += item['principal_amount']
                monthly_summary[month_key]['total_interest'] += item['interest_amount']

            # Log the action
            self.log_action(
                request=request,
                action='READ',
                model_name='LoanReporting',
                record_id='schedule_report'
            )

            return Response({
                'months_ahead': months_ahead,
                'total_schedules': len(schedule_data),
                'monthly_summary': list(monthly_summary.values()),
                'schedule_details': schedule_data
            })
        except Exception as e:
            return Response(
                {"error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR)
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from system_manager.utils.audit_log import AuditLogMixin
from service_payroll.serializers import *
from service_payroll.utils.utils_loan import LoanEligibilityChecker, LoanCalculator
from manage_permissions.manage_permission_decorators import require_permission


class LoanCalculatorViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for loan calculations and utilities.
    """
    permission_classes = [IsAuthenticated]

    @require_permission(['loan-calculator'],['calculate'])
    @action(detail=False, methods=['post'])
    def calculate_installment(self, request):
        """Calculate loan installment amount"""
        try:
            loan_amount = Decimal(str(request.data.get('loan_amount', 0)))
            interest_rate = Decimal(str(request.data.get('interest_rate', 0)))
            total_installments = int(request.data.get('total_installments', 1))
            calculation_method = request.data.get('calculation_method', 'simple')

            installment_amount = LoanCalculator.calculate_installment_amount(
                loan_amount, interest_rate, total_installments, calculation_method
            )

            # From the shared definition rather than back-derived from the
            # rounded installment, so this agrees with the amortization schedule
            # to the cent instead of drifting by the rounding residue.
            total_interest = LoanCalculator.total_interest_for(
                loan_amount, interest_rate, total_installments, calculation_method
            )
            total_payable = loan_amount + total_interest

            # Log the action
            self.log_action(
                request=request,
                action='READ',
                model_name='LoanCalculator',
                record_id='calculate_installment'
            )

            return Response({
                'loan_amount': loan_amount,
                'interest_rate': interest_rate,
                'total_installments': total_installments,
                'calculation_method': calculation_method,
                'installment_amount': installment_amount,
                'total_interest': total_interest,
                'total_payable': total_payable,
                'effective_rate': (total_interest / loan_amount * 100) if loan_amount > 0 else 0
            })
        except (ValueError, TypeError) as e:
            return Response(
                {"error": f"Invalid input data: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            return Response(
                {"error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['loan-calculator'],['calculate'])
    @action(detail=False, methods=['post'])
    def generate_amortization_schedule(self, request):
        """Generate complete amortization schedule"""
        try:
            loan_amount = Decimal(str(request.data.get('loan_amount', 0)))
            interest_rate = Decimal(str(request.data.get('interest_rate', 0)))
            total_installments = int(request.data.get('total_installments', 1))
            start_date_str = request.data.get('start_date')
            calculation_method = request.data.get('calculation_method', 'simple')

            if not start_date_str:
                start_date = date.today()
            else:
                start_date = date.fromisoformat(start_date_str)

            schedule = LoanCalculator.generate_amortization_schedule(
                loan_amount, interest_rate, total_installments, start_date, calculation_method
            )

            # Calculate summary
            total_interest = sum(
                (item['interest_amount'] for item in schedule), Decimal('0.00')
            )
            total_payable = loan_amount + total_interest

            # Log the action
            self.log_action(
                request=request,
                action='READ',
                model_name='LoanCalculator',
                record_id='generate_schedule'
            )

            return Response({
                'loan_details': {
                    'loan_amount': loan_amount,
                    'interest_rate': interest_rate,
                    'total_installments': total_installments,
                    'start_date': start_date,
                    'calculation_method': calculation_method
                },
                'summary': {
                    'total_interest': total_interest,
                    'total_payable': total_payable,
                    'monthly_installment': schedule[0]['installment_amount'] if schedule else 0
                },
                'schedule': schedule
            })
        except (ValueError, TypeError) as e:
            return Response(
                {"error": f"Invalid input data: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            return Response(
                {"error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['loan-calculator'],['calculate'])
    @action(detail=True, methods=['post'])
    def calculate_early_settlement(self, request, pk=None):
        """Calculate early settlement amount for a loan"""
        try:
            loan = EmployeeLoan.objects.get(pk=pk)
            settlement_date_str = request.data.get('settlement_date')
            penalty_rate = Decimal(str(request.data.get('penalty_rate', 0)))

            if settlement_date_str:
                settlement_date = date.fromisoformat(settlement_date_str)
            else:
                settlement_date = date.today()

            settlement_details = LoanCalculator.calculate_early_settlement_amount(
                loan, settlement_date, penalty_rate
            )

            # Log the action
            self.log_action(
                request=request,
                action='READ',
                model_name='LoanCalculator',
                record_id=f'early_settlement_{pk}'
            )

            return Response(settlement_details)
        except EmployeeLoan.DoesNotExist:
            return Response(
                {"error": "Loan not found"},
                status=status.HTTP_404_NOT_FOUND
            )
        except (ValueError, TypeError) as e:
            return Response(
                {"error": f"Invalid input data: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            return Response(
                {"error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['loan-calculator','employee-loans'],['calculate','approve','reject'])
    @action(detail=False, methods=['post'])
    def check_eligibility(self, request):
        """Check loan eligibility for an employee"""
        try:
            employee_id = request.data.get('employee_id')
            raw_loan_type_id = request.data.get('loan_type_id')
            requested_amount = Decimal(str(request.data.get('requested_amount', 0)))
            # Optional: the tenure the applicant actually asked for. Without it
            # the estimate falls back to the loan type's maximum.
            raw_installments = request.data.get('total_installments')
            total_installments = int(raw_installments) if raw_installments else None

            if not employee_id or not raw_loan_type_id or requested_amount <= 0:
                return Response(
                    {"error": "Employee ID, loan type ID, and requested amount are required"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            eligibility_result = LoanEligibilityChecker.check_eligibility(
                employee_id, int(raw_loan_type_id), requested_amount,
                total_installments=total_installments,
            )

            # Log the action
            self.log_action(
                request=request,
                action='READ',
                model_name='LoanEligibilityChecker',
                record_id=f'eligibility_{employee_id}_{raw_loan_type_id}'
            )

            return Response(eligibility_result)
        except (ValueError, TypeError) as e:
            return Response(
                {"error": f"Invalid input data: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            return Response(
                {"error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
from decimal import Decimal
from rest_framework.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.private_user_data import PrivateUserData
from business_company.serializers import CompanyListSerializer
from employee.models import EmployeeBasicInformation
from ...models import EmployeeLoan, LoanType
from ...serializers import (
    LOAN_CALCULATION_METHOD_CHOICES,
    LoanCalculationInputSerializer,
    LoanScheduleInputSerializer,
    LoanEligibilityInputSerializer,
    LoanSettlementInputSerializer,
)
from ..utils_loan import LoanCalculator, LoanEligibilityChecker


def add_open_loans(builder):
    """The company's loans that still have a balance to settle, for a picker."""
    builder.require_company()
    builder.add_queryset(
        key="loans",
        queryset=EmployeeLoan.objects.filter(
            employee__employee_company_id=builder.company_id,
            employee__employee_working_location__in=builder.user_locations,
            status__in=EmployeeLoan.RECOVERABLE_STATUSES,
            remaining_balance__gt=0,
        ).order_by('-loan_date', '-pk'),
        values=[
            "id", "employee__employee_id", "employee__employee_first_name",
            "employee__employee_middle_name", "employee__employee_last_name",
            "loan_type__loan_name", "remaining_balance", "status",
        ],
        search=builder.request.query_params.get("loan_search"),
        search_fields=[
            "employee__employee_id", "employee__employee_first_name",
            "employee__employee_last_name", "loan_type__loan_name",
        ],
    )


class LoanCalculatorUtils:

    def __init__(self, request):
        self.request = request
        self.companies, self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def _validated(self, serializer_class):
        # Blank form fields arrive as "", which the typed fields would reject as invalid
        # rather than treat as "not given" - so they are dropped and defaults apply.
        data = {k: v for k, v in self.request.data.items() if v not in ('', None)}
        serializer = serializer_class(data=data)
        serializer.is_valid(raise_exception=True)
        return serializer.validated_data

    def utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static", "false")
        employee = self.request.query_params.get("employee", "false")
        loan_type = self.request.query_params.get("loan_type", "false")
        loan = self.request.query_params.get("loan", "false")

        if static == "true":
            builder.add_serializer("companies", self.companies, CompanyListSerializer)
            builder.add_choices("calculation_methods", LOAN_CALCULATION_METHOD_CHOICES)
        if employee == "true":
            builder.add_employee(status=['Active'])
        if loan_type == "true":
            builder.add_loan_type(active_only=True)
        if loan == "true":
            add_open_loans(builder)
        return builder.build()

    def calculate_installment(self):
        data = self._validated(LoanCalculationInputSerializer)
        loan_amount = data['loan_amount']
        interest_rate = data['interest_rate']
        total_installments = data['total_installments']
        calculation_method = data['calculation_method']

        installment_amount = LoanCalculator.calculate_installment_amount(
            loan_amount, interest_rate, total_installments, calculation_method
        )
        # From the shared definition rather than back-derived from the rounded
        # installment, so this agrees with the amortization schedule to the cent.
        total_interest = LoanCalculator.total_interest_for(
            loan_amount, interest_rate, total_installments, calculation_method
        )
        return {
            'loan_amount': loan_amount,
            'interest_rate': interest_rate,
            'total_installments': total_installments,
            'calculation_method': calculation_method,
            'installment_amount': installment_amount,
            'total_interest': total_interest,
            'total_payable': loan_amount + total_interest,
            'effective_rate': total_interest / loan_amount * 100,
        }

    def generate_schedule(self):
        data = self._validated(LoanScheduleInputSerializer)
        loan_amount = data['loan_amount']

        schedule = LoanCalculator.generate_amortization_schedule(
            loan_amount, data['interest_rate'], data['total_installments'],
            data['start_date'], data['calculation_method']
        )
        total_interest = sum((item['interest_amount'] for item in schedule), Decimal('0.00'))
        return {
            'loan_details': {
                'loan_amount': loan_amount,
                'interest_rate': data['interest_rate'],
                'total_installments': data['total_installments'],
                'start_date': data['start_date'],
                'calculation_method': data['calculation_method'],
            },
            'summary': {
                'total_interest': total_interest,
                'total_payable': loan_amount + total_interest,
                'monthly_installment': schedule[0]['installment_amount'] if schedule else 0,
            },
            'schedule': schedule,
        }

    def check_eligibility(self):
        data = self._validated(LoanEligibilityInputSerializer)
        employee = get_object_or_404(EmployeeBasicInformation, employee_id=data['employee_id'])
        PrivateUserData.can_action(self.request, employee.employee_company_id)

        loan_type = get_object_or_404(LoanType, pk=data['loan_type_id'])
        if loan_type.company_id != employee.employee_company_id:
            raise ValidationError("This loan type does not belong to the employee's company.")
        if not loan_type.is_active:
            raise ValidationError("This loan type is inactive.")

        return LoanEligibilityChecker.check_eligibility(
            employee.employee_id, loan_type.pk, data['requested_amount'],
            total_installments=data.get('total_installments'),
        )

    def early_settlement(self, pk):
        data = self._validated(LoanSettlementInputSerializer)
        loan = get_object_or_404(EmployeeLoan.objects.select_related('employee'), pk=pk)
        PrivateUserData.can_action(self.request, loan.employee.employee_company_id)
        if loan.status not in EmployeeLoan.RECOVERABLE_STATUSES:
            raise ValidationError("Only a disbursed or active loan can be settled early.")

        from service_payroll.utils._utils_loan.settlement.quote import build_quote
        return {
            **LoanCalculator.calculate_early_settlement_amount(
                loan, data['settlement_date'], data['penalty_rate']
            ),
            # What a settlement request would actually be for, under the company's policy.
            'settlement_quote': build_quote(loan, data['settlement_date']).as_dict(),
        }

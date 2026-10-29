from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from ...utils._utils_loan.utils_loan_calculator import LoanCalculatorUtils
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error


class LoanCalculatorViewSet(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    permission_name = "loan-calculator"

    @property
    def calculator_utils(self):
        return LoanCalculatorUtils(self.request)

    @require_permission([permission_name],['view'])
    @action(detail=False, methods=["GET"], url_path="utils")
    def utils(self, request):
        try:
            return Response(self.calculator_utils.utils(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['calculate'])
    @action(detail=False, methods=["POST"], url_path="calculate-installment")
    def calculate_installment(self, request):
        try:
            return Response(self.calculator_utils.calculate_installment(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['calculate'])
    @action(detail=False, methods=["POST"], url_path="generate-schedule")
    def generate_amortization_schedule(self, request):
        try:
            return Response(self.calculator_utils.generate_schedule(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['calculate'])
    @action(detail=True, methods=["POST"], url_path="early-settlement")
    def calculate_early_settlement(self, request, pk=None):
        try:
            return Response(self.calculator_utils.early_settlement(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['calculate','approve','reject'])
    @action(detail=False, methods=["POST"], url_path="check-eligibility")
    def check_eligibility(self, request):
        try:
            return Response(self.calculator_utils.check_eligibility(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

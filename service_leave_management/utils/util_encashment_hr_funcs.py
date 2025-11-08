from ..models import (EncashmentRequest,CompanyLeavePolicy,EmployeeLeaveBalance,
                      EncashmentSignatoryLayer,EncashmentSignatoryApprovalLayer)
from employee.models import EmployeeBasicInformation
from decimal import Decimal,ROUND_HALF_UP
from rest_framework.response import Response
from rest_framework import status
from ..serializers import EncashmentRequestSerializer,EncashmentSignatoryApprovalLayerSerializer
from django.utils import timezone
from notification.utils.service import notification_service
from service_payroll.models import EmployeeSalaryStructure,PayrollSettings
import calendar

class EncashmentHRUtils:

    def __init__(self,request):
        self.request = request

    def fetch_all_encashments():
        pass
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
from .utils_encashment_funcs import EncashmentUtils

class EncashmentHRUtils:

    def __init__(self,request):
        self.request = request

    def fetch_encashments(self,year):
        try:
            
            encashments = EncashmentRequest.objects.all().order_by('-pk','-created_at__year')
            if year:
                encashments = encashments.filter(created_at__year = year).order_by('-pk')
            encashment_serializer = EncashmentRequestSerializer(encashments,many=True)
            return encashment_serializer.data
        
        except Exception as e:
            return Response({'error':f'Error fetching encashments: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    def create_encashment(self):
        try:
            data = self.request.data
            serializer = EncashmentRequestSerializer(data,context={'request': self.request})
            if serializer.is_valid():
                encashment = serializer.save()
                encashment.status='Approved'

                encashment_utils = EncashmentUtils(self.request)
                employee_salary_per_day = encashment_utils.fetch_employee_salary_per_day(encashment.employee)
                encashment.total_amount_encashed = Decimal( employee_salary_per_day * encashment.number_of_days_requested )
                encashment.save()
                return serializer.data

        except Exception as e:
            return Response({'error':f'Error creating encashments: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    def update_encashment(self,pk):
        try:
            data = self.request.data
            instance = EncashmentRequest.objects.get(pk=pk)
            old_number_of_days = instance.number_of_days_requested
            serializer = EncashmentRequestSerializer(instance=instance,data=data,partial=True)
            if serializer.is_valid():
                updated_encashment = serializer.save()
                new_days = data.get('number_of_days_requested')
                updated_encashment.number_of_days_requested = new_days

                encashment_policy = CompanyLeavePolicy.objects.get(include_earned_leave=True)
                employee_leave_balance = EmployeeLeaveBalance.objects.get(employee=updated_encashment.employee,
                                                                          year=timezone.now().year,
                                                                          leave_policy=encashment_policy)

                employee_leave_balance.leave_balance += int(old_number_of_days)
                employee_leave_balance.leave_balance -= int(new_days)
                employee_leave_balance.save()
                
                encashment_utils = EncashmentUtils(self.request)
                employee_salary_per_day = encashment_utils.fetch_employee_salary_per_day(updated_encashment.employee)

                updated_encashment.total_amount_encashed = Decimal(employee_salary_per_day * new_days)
                updated_encashment.save()


                serializer = EncashmentRequestSerializer(updated_encashment)
                return serializer.data

        except Exception as e:
            return Response({'error':f'Error updating encashments: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    def delete_encashment(self,pk):
        try:
            instance = EncashmentRequest.objects.get(pk=pk)
            encashment_policy = CompanyLeavePolicy.objects.get(include_earned_leave=True)
            employee_leave_balance = EmployeeLeaveBalance.objects.get(employee=instance.employee,
                                                                        year=timezone.now().year,
                                                                        leave_policy=encashment_policy)
            employee_leave_balance.leave_balance += int(instance.number_of_days_requested)
            employee_leave_balance.save()
            instance.delete()
            return True
        except Exception as e:
            return Response({'error':f'Error deleting encashments: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
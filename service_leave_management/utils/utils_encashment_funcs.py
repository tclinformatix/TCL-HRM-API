from ..models import (EncashmentRequest,CompanyLeavePolicy,EmployeeLeaveBalance)
from employee.models import EmployeeBasicInformation
from django.core.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework import status
from ..serializers import EncashmentRequestSerializer
from django.utils import timezone

class EncashmentUtils:

    def __init__(self,request):
        self.request = request

    def fetch_my_earned_leave_balance(self):

        try:
            employee_username = self.request.user.username
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=employee_username)
            except:
                return 0
            earned_leave  = CompanyLeavePolicy.objects.filter(include_earned_leave=True).first()
            my_balance = EmployeeLeaveBalance.objects.filter(employee=employee,year=timezone.now().year,leave_policy=earned_leave).first()
            if my_balance:
                return my_balance.leave_balance
            else:
                return 0
        except Exception as e:
            return Response({'error':f'Error fetching my earned leave balance: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)

    def fetch_my_encashment_requests(self):

        try:
            employee_username = self.request.user.username
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=employee_username)
            except:
                return {}
            employee_encashment_requests = EncashmentRequest.objects.filter(employee=employee).order_by('-pk')
            encashment_serializer = EncashmentRequestSerializer(employee_encashment_requests,many=True)
            return encashment_serializer.data

        except Exception as e:
            return Response({'error':f'Error fetching my encashment requests: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)

    def create_encashment_request(self):

        try:
            data = self.request.data
            serializer = EncashmentRequestSerializer(data=data)
            if serializer.is_valid():
                serializer.save()
                encashment_data = serializer.data
                return encashment_data
            else:
                return serializer.errors

        except Exception as e:
            return Response({'error':f'Error creating encashment request: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    def update_encashment_request(self,encashment_pk):
        try:
            data = self.request.data
            instance = EncashmentRequest.objects.get(pk=encashment_pk)
            if instance.status != 'Pending':
                return {'error':'Cannot update, as not in pending status'}
            serializer = EncashmentRequestSerializer(instance=instance,data=data,partial=True)
            if serializer.is_valid():
                serializer.save()
                updated_data = serializer.data
                return updated_data
            else:
                return serializer.errors
        except Exception as e:
            return Response({'error':f'Error updating encashment request: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    def cancel_encashment_request(self,encashment_pk):
        try:
            instance = EncashmentRequest.objects.get(pk=encashment_pk)
            if instance.status=='Cancelled':
                return {'error':'Already in cancelled status'}
            if instance.status != 'Pending':
                return {'error':'Cannot cancel, as not in pending status'}
            instance.status = 'Cancelled'
            instance.save()
            return EncashmentRequestSerializer(instance).data
        except Exception as e:
            return Response({'error':f'Error cancelling encashment request: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
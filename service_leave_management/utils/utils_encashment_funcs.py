from ..models import (EncashmentRequest)
from employee.models import EmployeeBasicInformation
from django.core.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework import status
from ..serializers import EncashmentRequestSerializer

class EncashmentUtils:

    def __init__(self,request):
        self.request = request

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
            return Response({'error':'Error fetching my encashment requests'},status=status.HTTP_400_BAD_REQUEST)

    def create_encashment_request(self,data):

        try:

            serializer = EncashmentRequestSerializer(data)
            if serializer.is_valid():
                serializer.save()
                encashment_data = serializer.data
                return encashment_data
            else:
                return Response({'error':'Error in serializer validation for creating encashment request'},status=status.HTTP_400_BAD_REQUEST)

        except Exception as e:
            return Response({'error':'Error requesting encashment request'},status=status.HTTP_400_BAD_REQUEST)
from django.forms import ValidationError
from django.shortcuts import get_object_or_404
from django.db import transaction
from django.http import Http404,HttpResponse
from django.utils import timezone
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated,AllowAny
from django.db.models import Q,Max
from service_leave_management.audit_utils import AuditLogMixin
from system_manager.utils import PrivateUserData
from notification.service import notification_service
import os,io
from employee.models import EmployeeBasicInformation
from datetime import datetime
from ..models import (SalaryIncrementRequest,SalaryIncrementSignatoryLayer,SalaryIncrementSignatoryApprovalLayer)
from ..serializer import (SalaryIncrementRequestSerializer)
from service_payroll.models import EmployeeSalaryStructure
from decimal import Decimal
from notification.service import notification_service

class EmployeeSalaryIncrementViewSet(AuditLogMixin, viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    
    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return SalaryIncrementRequest.objects.filter(company__in=companies,employee=request.user.employee_profile)
    
    @action(detail=False, methods=['get'],url_name='my-salary-increment-requests',url_path='my-salary-increment-requests')
    def my_salary_increment_requests(self, request):
        """Fetch all salary increment requests for the current employee"""
        queryset = self.get_queryset(request)
        
        # Status filter
        status_filter = request.query_params.get('status', None)
        if status_filter:
            queryset = queryset.filter(status=status_filter)
        
        serializer = SalaryIncrementRequestSerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='SalaryIncrementRequest',
            record_id='my-salary-increment-requests'
        )
        
        return Response(serializer.data,status=status.HTTP_200_OK)
    
    @action(detail=True, methods=['get'],url_name='fetch-salary-increment-request',url_path='fetch-salary-increment-request')
    def fetch_request(self, request, pk=None):
        """Fetch a single salary increment request with detailed information for the employee"""
        try:
            # Ensure the request belongs to the current employee
            employee = request.user.employee_profile
            salary_increment_request = get_object_or_404(SalaryIncrementRequest, pk=pk, employee=employee)
            
            serializer = SalaryIncrementRequestSerializer(salary_increment_request)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryIncrementRequest',
                record_id=pk
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        
    @action(detail=False,methods=['POST'],url_name='create-salary-increment',url_path='create-salary-increment')
    def create_salary_increment(self,request):

        try:
            
            increment_amount = Decimal(request.data.get('increment_amount'))

            if not increment_amount:
                return Response({'error':'Increment amount is required'},status=status.HTTP_400_BAD_REQUEST)
            
            logged_in_employee= request.user
            try:
                employee = EmployeeBasicInformation.objects.select_related('employee_company').get(employee_id=logged_in_employee.username)
            except:
                return Response({'error':'Logged in employee must be Employee'},status=status.HTTP_400_BAD_REQUEST)
            
            with transaction.atomic():

                #send notification to first signatory layer
                signatory_layers = SalaryIncrementSignatoryLayer.objects.filter(company=employee.employee_company).order_by('signatory_layer')
                if not signatory_layers.exists():
                    return Response({'error':"No Salary Increment Signatory records found."},status=status.HTTP_400_BAD_REQUEST)
                
                salary_increment_request = SalaryIncrementRequest.objects.create(
                    company=employee.employee_company,
                    employee = employee,
                    status = 'Pending',
                    current_salary = EmployeeSalaryStructure.objects.get(employee=employee).salary_amount,
                    increment_by = increment_amount
                )
                salary_increment_request.save()


                for layer in signatory_layers:
                    salary_increment, created = SalaryIncrementSignatoryApprovalLayer.objects.get_or_create(
                        salary_increment_request=salary_increment_request,
                        signatory=layer
                    )
                        
                    #notify all people in lowest layer
                    if layer._get_lowest_layer() == layer:
                        if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                            link = f'?id={layer.pk}'
                        else:
                            link = f'?id={layer.pk}'
                        
                        people_in_current_signatory_layer = layer.signatory.all()
                        for people in people_in_current_signatory_layer:
                            title = f"Salary Increment Approval Required"
                            notification = notification_service.create_notification(
                                title=title,
                                link=link,
                                description=f"Employee - {employee.employee_full_name()}({employee.employee_id}) requested for an increment of amount: {increment_amount}",
                                company=employee.employee_company
                            )
                            notification_service.send_to_user(notification, people.employee_id)

                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='SalaryIncrementApprovalRecord',
                        record_id=layer.pk
                    )

                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='SalaryIncrementRequest',
                    record_id=salary_increment_request.pk
                )

            return Response({'success':'Created'},status=status.HTTP_201_CREATED)


        except Exception as e:
            return Response(
                {"error": f"Failed to create salary increment: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @action(detail=True,methods=['PUT'],url_name='update-salary-increment',url_path='update-salary-increment')
    def update_salary_increment(self,request,pk=None):

        try:
            
            increment_amount = Decimal(request.data.get('increment_amount'))

            if not increment_amount:
                return Response({'error':'Increment amount is required'},status=status.HTTP_400_BAD_REQUEST)
            
            logged_in_employee= request.user
            try:
                employee = EmployeeBasicInformation.objects.select_related('employee_company').get(employee_id=logged_in_employee.username)
            except:
                return Response({'error':'Logged in employee must be Employee'},status=status.HTTP_400_BAD_REQUEST)
            
            salary_increment_request = SalaryIncrementRequest.objects.get(pk=pk)
            if salary_increment_request.status != 'Pending':
                return Response({'error':'Cannot edit, as request not in Pending state'},status=status.HTTP_400_BAD_REQUEST)
            
            with transaction.atomic():
                
                old_increment_amount = salary_increment_request.increment_by
                salary_increment_request.increment_by = increment_amount
                salary_increment_request.save()

                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='SalaryIncrementApprovalRecord',
                    record_id=salary_increment_request.pk,
                    changes={
                        'old_increment_amount':float(old_increment_amount),
                        'new_increment_amount':float(increment_amount)
                    }
                )

            return Response({'success':'Updated'},status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {"error": f"Failed to update salary increment: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=True,methods=['DELETE'],url_name='delete-salary-increment',url_path='delete-salary-increment')
    def delete_salary_increment(self,request,pk=None):

        try:
            salary_increment_request = SalaryIncrementRequest.objects.get(pk=pk)
            if salary_increment_request.status != 'Pending':
                return Response({'error':'Cannot delete, as request not in Pending state'},status=status.HTTP_400_BAD_REQUEST)
            
            with transaction.atomic():
                
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='SalaryIncrementRequest',
                    record_id=salary_increment_request.pk
                )
                salary_increment_request.delete()

            return Response({'success':'Deleted'},status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to delete increment: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    

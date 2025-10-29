from django.shortcuts import get_object_or_404
from django.db import transaction
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from service_leave_management.audit_utils import AuditLogMixin
from system_manager.utils import PrivateUserData
from notification.utils.service import notification_service
import os
from employee.models import EmployeeBasicInformation
from ..models import (SalaryIncrementRequest,SalaryIncrementSignatoryLayer,SalaryIncrementSignatoryApprovalLayer,
                      CompanySalaryAppraisalSettings)
from ..serializer import (SalaryIncrementRequestSerializer,SalaryIncrementSignatoryApprovalLayerSerializer)
from service_payroll.models import EmployeeSalaryStructure
from service_payroll.serializers import EmployeeSalaryStructureDetailSerializer
from decimal import Decimal
from notification.utils.service import notification_service
from datetime import timezone
from django.db.models import Q
from manage_permissions.manage_permission_decorators import require_permission

class EmployeeSalaryIncrementViewSet(AuditLogMixin, viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    
    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return SalaryIncrementRequest.objects.filter(company__in=companies,employee=request.user.employee_profile)
    
    @require_permission(['employee-salary-increment-request'],['view'])
    @action(detail=False,methods=['get'],url_path='fetch-utils')
    def fetch_utils(self,request):
        try:
            employee_id = request.query_params.get('employee_id')
            salary_increment_request_id = request.query_params.get('salary_increment_request_id')
            
            if not employee_id:
                return Response({"error": "employee_id parameter is required"},
                                status=status.HTTP_400_BAD_REQUEST)

            if not salary_increment_request_id:
                return Response({"error": "salary_increment_request_id is required"}, status=status.HTTP_400_BAD_REQUEST)
            
            today = timezone.now().date()
            assignment = self.get_queryset(request).filter(
                employee_id=employee_id,
                effective_from__lte=today,
                is_active=True
            ).filter(
                Q(effective_to__isnull=True) | Q(effective_to__gte=today)
            ).first()

            if not assignment:
                return Response({"error": "No active salary structure assignment found"},
                                status=status.HTTP_404_NOT_FOUND)

            salary_strucutre_detials = EmployeeSalaryStructureDetailSerializer(assignment).data


            
            salary_increment_request = get_object_or_404(SalaryIncrementRequest, pk=salary_increment_request_id)
            approvals = self.get_queryset(request).filter(salary_increment_request=salary_increment_request)
            salary_increment_appproval_details = SalaryIncrementSignatoryApprovalLayerSerializer(approvals, many=True).data
            
            
            data = {
                'salary_structure_details':salary_strucutre_detials,
                'salary_increment_approval_details':salary_increment_appproval_details
            }

            return Response(data,status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['employee-salary-increment-request'],['view'])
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
    
    @require_permission(['employee-salary-increment-request'],['view'])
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
        
    @require_permission(['employee-salary-increment-request'],['create'])
    @action(detail=False,methods=['POST'],url_name='create-salary-increment',url_path='create-salary-increment')
    def create_salary_increment(self,request):

        try:
            
            increment_percentage = Decimal(request.data.get('increment_percentage'))

            if not increment_percentage:
                return Response({'error':'Increment percentage is required'},status=status.HTTP_400_BAD_REQUEST)
            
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
                
                try:
                    company_salary_appraisal_settings = CompanySalaryAppraisalSettings.objects.get(company=employee.employee_company)
                except:
                    return Response({'error':'No salary increment settings found'},status=status.HTTP_400_BAD_REQUEST)
                
                salary_increment_request = SalaryIncrementRequest.objects.create(
                    salary_increment_settings = company_salary_appraisal_settings,
                    company=employee.employee_company,
                    employee = employee,
                    status = 'Pending',
                    current_salary = EmployeeSalaryStructure.objects.get(employee=employee).salary_amount,
                    increment_percentage = increment_percentage
                )


                if company_salary_appraisal_settings.is_department_lead_first_signatory:
                    # Get all eligible department leads
                    department_leads = SalaryIncrementSignatoryApprovalLayer.get_department_leads_for_employee(employee)
                    
                    if not department_leads.exists():
                        return Response(
                            {'error':'No eligible department leads found. Department leads must have highest designation weight and be marked as management.'},
                            status=status.HTTP_400_BAD_REQUEST
                        )
                    if employee not in department_leads:
                        # Create ONE department lead approval layer with all department leads
                        department_lead_layer = SalaryIncrementSignatoryApprovalLayer.objects.create(
                            salary_increment_request=salary_increment_request,
                            signatory=None  # No signatory for department lead layer
                        )
                        # Add all department leads to the ManyToMany field
                        department_lead_layer.department_lead.set(department_leads)
                        department_lead_layer.save()
                        
                        self.log_action(
                            request=request,
                            action='CREATE',
                            model_name='SalaryIncrementApprovalRecord',
                            record_id=department_lead_layer.pk
                        )
                        
                        # Notify ALL department leads
                        if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                            link = f'?request_id={salary_increment_request.pk}'
                        else:
                            link = f'?request_id={salary_increment_request.pk}'
                        
                        for dept_lead in department_leads:
                            title = f"Salary Increment Approval Required"
                            notification = notification_service.create_notification(
                                title=title,
                                link=link,
                                description=f"Employee - {employee.employee_full_name()}({employee.employee_id}) from your department requested for an increment percentage of: {increment_percentage}%.",
                                company=employee.employee_company
                            )
                            notification_service.send_to_user(notification, dept_lead.employee_id)

                for layer in signatory_layers:
                    salary_increment_approval = SalaryIncrementSignatoryApprovalLayer.objects.create(
                        salary_increment_request=salary_increment_request,
                        signatory=layer
                    )
                
                    if not company_salary_appraisal_settings.is_department_lead_first_signatory and layer._get_lowest_layer() == layer:
                        if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                            link = f'?request_id={salary_increment_request.pk}'
                        else:
                            link = f'?request_id={salary_increment_request.pk}'
                        
                        people_in_current_signatory_layer = layer.signatory.all()
                        for people in people_in_current_signatory_layer:
                            title = f"Salary Increment Approval Required"
                            notification = notification_service.create_notification(
                                title=title,
                                link=link,
                                description=f"Employee - {employee.employee_full_name()}({employee.employee_id}) requested for an increment percentage of: {increment_percentage}%",
                                company=employee.employee_company
                            )
                            notification_service.send_to_user(notification, people.employee_id)

                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='SalaryIncrementApprovalRecord',
                        record_id=salary_increment_approval.pk
                    )

                salary_increment_request.save()
                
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
        
    @require_permission(['employee-salary-increment-request'],['update'])
    @action(detail=True,methods=['PUT'],url_name='update-salary-increment',url_path='update-salary-increment')
    def update_salary_increment(self,request,pk=None):

        try:
            
            increment_percentage = Decimal(request.data.get('increment_percentage'))

            if not increment_percentage:
                return Response({'error':'Increment percentage is required'},status=status.HTTP_400_BAD_REQUEST)
            
            logged_in_employee= request.user
            try:
                employee = EmployeeBasicInformation.objects.select_related('employee_company').get(employee_id=logged_in_employee.username)
            except:
                return Response({'error':'Logged in employee must be Employee'},status=status.HTTP_400_BAD_REQUEST)
            
            
            salary_increment_request = SalaryIncrementRequest.objects.get(pk=pk)
            if salary_increment_request.status != 'Pending':
                return Response({'error':'Cannot edit, as request not in Pending state'},status=status.HTTP_400_BAD_REQUEST)
            
            has_processed_layers = SalaryIncrementSignatoryApprovalLayer.objects.filter(
                salary_increment_request=salary_increment_request,
                status__in=['Approved', 'Rejected']
            ).exists()

            if has_processed_layers:
                return Response(
                    {'error':'Cannot edit, as one or more approval layers have already been processed.'},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            with transaction.atomic():
                
                old_increment_percentage = salary_increment_request.increment_percentage
                salary_increment_request.increment_percentage = increment_percentage
                salary_increment_request.save()

                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='SalaryIncrementApprovalRecord',
                    record_id=salary_increment_request.pk,
                    changes={
                        'old_increment_percentage':float(old_increment_percentage),
                        'new_increment_percentage':float(increment_percentage)
                    }
                )

            return Response({'success':'Updated'},status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {"error": f"Failed to update salary increment: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['employee-salary-increment-request'],['delete'])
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
    

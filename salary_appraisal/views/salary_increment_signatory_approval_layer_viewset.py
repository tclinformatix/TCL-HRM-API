from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from service_leave_management.audit_utils import AuditLogMixin
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from system_manager.utils.private_user_data import PrivateUserData
from notification.utils.service import notification_service
import os
from django.db.models import Q,Max
from ..models import (SalaryIncrementSignatoryApprovalLayer,SalaryIncrementRequest,SalaryIncrementSignatoryLayer,
                      SalaryChangeHistory)
from employee.models import EmployeeBasicInformation
from ..serializer import (SalaryIncrementSignatoryApprovalLayerSerializer)
from decimal import Decimal
from django.db import transaction
from manage_permissions.models import Permission
from manage_permissions.utils.util_manage_permission import ManagePermission
from django.utils import timezone
from business_company.models import Designation,CompanyDepartment,CompanyLocation
from business_company.serializers import (CompanyLocationSerializer,CompanyDepartmentSerializer,DesignationSerializer,
                                          )
from service_payroll.models import SalaryStructure,EmployeeSalaryStructure
from service_payroll.serializers import EmployeeSalaryStructureDetailSerializer,SalaryStructureSerializer
from manage_permissions.manage_permission_decorators import require_permission

SALARY_INCREMENT_SIGNATORY_APPROVAL_LAYER = 'SalaryIncrementSignatoryApprovalLayer'

class SalaryIncrementSignatoryApprovalLayerViewSet(AuditLogMixin, viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    
    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return SalaryIncrementSignatoryApprovalLayer.objects.filter(signatory__company__in = companies,status__in = ['Pending','Approved','Rejected'])
    
    @require_permission(['salary-increment-approval'],['view'])
    @action(detail=False,methods=['get'],url_path='fetch-utils')
    def fetch_utils(self,request):
        try:
            companies, locations = PrivateUserData._get_user_company_and_location(request)
            departments = CompanyDepartment.objects.filter(company__in=companies,location__in=locations)
            designation = Designation.objects.filter(company__in=companies)
            salary_structures = SalaryStructure.objects.filter(company__in=companies)
            
            location_data = CompanyLocationSerializer(locations,many=True).data
            department_data = CompanyDepartmentSerializer(departments,many=True).data
            designation_data = DesignationSerializer(designation,many=True).data
            salary_structure_data = SalaryStructureSerializer(salary_structures,many=True).data

            data = {
                'locationies':location_data,
                'departments':department_data,
                'designations':designation_data,
                'salary_structures':salary_structure_data
            }
            
            return Response(data,status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'],url_path='fetch-all-by-salary-request-id')
    def fetch_all_salary_increment_approval_status(self,request):
        try:
            salary_increment_request_id = request.query_params.get('salary_increment_request_id')
            if not salary_increment_request_id:
                return Response({"error": "salary_increment_request_id is required"}, status=status.HTTP_400_BAD_REQUEST)
            
            salary_increment_request = get_object_or_404(SalaryIncrementRequest, pk=salary_increment_request_id)
            approvals = self.get_queryset(request).filter(salary_increment_request=salary_increment_request)
            serializer = SalaryIncrementSignatoryApprovalLayerSerializer(approvals, many=True)

            self.log_action(
                request=request,
                action='READ',
                model_name=SALARY_INCREMENT_SIGNATORY_APPROVAL_LAYER,
                record_id='all '
            )

            return Response(serializer.data,status=status.HTTP_200_OK)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['salary-increment-approval'],['view'])
    @action(detail=False, methods=['get'],url_path='fetch-current-salary-structure')
    def fetch_current_assignment(self, request):
        """Fetch current active salary structure assignment for an employee"""
        employee_id = request.query_params.get('employee_id')
        if not employee_id:
            return Response({"error": "employee_id parameter is required"},
                            status=status.HTTP_400_BAD_REQUEST)

        try:
            today = timezone.now().date()
            assignment = EmployeeSalaryStructure.objects.filter(
                employee_id=employee_id,
                effective_from__lte=today,
                is_active=True
            ).filter(
                Q(effective_to__isnull=True) | Q(effective_to__gte=today)
            ).first()

            if not assignment:
                return Response({"error": "No active salary structure assignment found"},
                                status=status.HTTP_404_NOT_FOUND)

            serializer = EmployeeSalaryStructureDetailSerializer(assignment)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeSalaryStructure',
                record_id=f'current_employee_{employee_id}'
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['salary-increment-approval'],['view'])
    @action(detail=False, methods=['get'],url_path='fetch-all')
    def fetch_all(self, request):
        user = request.user
        try:
            employee = EmployeeBasicInformation.objects.get(employee_id=user.username)
        except EmployeeBasicInformation.DoesNotExist:
            employee = None
        
        if not employee:
            return Response({"error": "Employee profile not found"}, status=status.HTTP_400_BAD_REQUEST)
        
        queryset = self.get_queryset(request).filter(
            Q(signatory__signatory__in=[employee]) |  
            Q(department_lead__in=[employee]) 
        )
        
        if user.is_superuser:
            queryset = self.get_queryset(request)
        
        serializer = SalaryIncrementSignatoryApprovalLayerSerializer(queryset, many=True)
        
        self.log_action(
            request=request,
            action='READ',
            model_name=SALARY_INCREMENT_SIGNATORY_APPROVAL_LAYER,
            record_id='all'
        )
        
        return Response(serializer.data,status=status.HTTP_200_OK)
    
    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['get'],url_path='fetch-a-approval')
    def fetch_approval(self, request, pk=None):
        """Fetch a single approval record"""
        try:
            approval = get_object_or_404(SalaryIncrementSignatoryApprovalLayer, pk=pk)
            serializer = SalaryIncrementSignatoryApprovalLayerSerializer(approval)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name=SALARY_INCREMENT_SIGNATORY_APPROVAL_LAYER,
                record_id=pk
            )
            
            return Response(serializer.data,status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['salary-increment-approval'],['approve'])
    @action(detail=True, methods=['post'], url_name='approve')
    def approve(self, request, pk=None):
        try:
            approval = get_object_or_404(SalaryIncrementSignatoryApprovalLayer, pk=pk)
            recommended_salary_structure_id = request.data.get('recommended_salary_structure_id', None)
            recommended_salary_increment_percentage = request.data.get('recommended_salary_increment_percentage', None)
            recommended_designation_id = request.data.get('recommended_designation_id', None)
            recommended_working_location_id = request.data.get('recommended_working_location_id', None)
            recommended_department_id = request.data.get('recommended_department_id', None)
            comments = request.data.get('comments', '')

            if approval.status != 'Pending':
                return Response(
                    {"error": "Cannot approve as not in Pending status"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Get current employee
            try:
                current_employee = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
            except EmployeeBasicInformation.DoesNotExist:
                return Response(
                    {"error": "Employee profile not found"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            is_authorized = False
            
            if approval.department_lead.exists() and not approval.signatory:
                is_authorized = approval.department_lead.filter(employee_id=current_employee.employee_id).exists()
            elif approval.signatory:
                is_authorized = approval.signatory.signatory.filter(employee_id=current_employee.employee_id).exists()
            
            if not is_authorized:
                return Response(
                    {"error": "You are not authorized to approve this salary increment approval layer."}, 
                    status=status.HTTP_403_FORBIDDEN
                )
            if not approval.is_previous_layer_approved():
                return Response(
                    {"error": "Previous layer approval is still pending. You cannot approve now."}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # For department leads, check if another department lead already approved
            if approval.department_lead.exists() and not approval.signatory:
                # This is a department lead layer, check if already approved by someone else
                if approval.status == 'Approved':
                    return Response(
                        {"error": "This request has already been approved by another department lead."}, 
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            # Check if top layer already approved (for signatory layers)
            if approval.signatory:
                top_most_layer = SalaryIncrementSignatoryApprovalLayer.objects.filter(
                    salary_increment_request=approval.salary_increment_request,
                    signatory__isnull=False
                ).order_by('-signatory__signatory_layer').first()
                
                if top_most_layer and top_most_layer.pk != approval.pk and top_most_layer.status == 'Approved':
                    return Response(
                        {"error": "Cannot approve now, top layer has already approved the request"}, 
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            with transaction.atomic():
                # Lock the approval record
                approval = SalaryIncrementSignatoryApprovalLayer.objects.select_for_update().get(pk=pk)
                
                if approval.status != 'Pending':
                    return Response(
                        {"error": "This layer has already been processed"}, 
                        status=status.HTTP_400_BAD_REQUEST
                    )
                
                # Approve this layer
                approval.status = 'Approved'
                
                # Handle comments
                if approval.comments is None:
                    approval.comments = {}
                elif not isinstance(approval.comments, dict):
                    approval.comments = {}
                
                timestamp = timezone.now().strftime("%Y-%m-%d %I:%M %p")
                approval.comments[timestamp] = comments
                approval.action_by = current_employee

                # Save recommendations
                if recommended_salary_increment_percentage is not None and recommended_salary_increment_percentage != '':
                    approval.recommended_salary_increment_percentage = int(recommended_salary_increment_percentage)
                
                if recommended_designation_id:
                    try:
                        designation = Designation.objects.get(pk=recommended_designation_id)
                        approval.recommended_designation = designation
                    except Designation.DoesNotExist:
                        return Response({'error':"No designation found"},status=status.HTTP_400_BAD_REQUEST)
                
                if recommended_salary_structure_id:
                    try:
                        salary_structure = SalaryStructure.objects.get(pk=recommended_salary_structure_id)
                        approval.recommended_salary_structure = salary_structure
                    except SalaryStructure.DoesNotExist:
                        return Response({'error':"No Salary Structure found"},status=status.HTTP_400_BAD_REQUEST)
                
                if recommended_working_location_id:
                    try:
                        working_location = CompanyLocation.objects.get(pk=recommended_working_location_id)
                        approval.recommended_working_location = working_location
                    except CompanyLocation.DoesNotExist:
                        return Response({'error':"No Working Location found"},status=status.HTTP_400_BAD_REQUEST)
                
                if recommended_department_id:
                    try:
                        department = CompanyDepartment.objects.get(pk=recommended_department_id)
                        approval.recommended_department = department
                    except CompanyDepartment.DoesNotExist:
                        return Response({'error':"No Department found"},status=status.HTTP_400_BAD_REQUEST)

                approval.save()

                # UPDATED: Check if this is the highest/final layer
                is_final_approval = False
                
                # If this is a signatory layer, check if it's the highest signatory layer
                if approval.signatory:
                    highest_signatory_layer = approval.signatory._get_highest_layer()
                    is_final_approval = (approval.signatory.signatory_layer == highest_signatory_layer.signatory_layer)
                # If this is a department lead layer, it's not the final approval
                else:
                    is_final_approval = False

                if is_final_approval:
                    # Final approval logic
                    final_recommendations = SalaryIncrementSignatoryApprovalLayer.get_final_effective_recommendations(
                        approval.salary_increment_request
                    )
                    
                    salary_request = approval.salary_increment_request
                    salary_request.status = 'Approved'
                    
                    # Apply cascading logic
                    if final_recommendations['use_original_request']:
                        salary_request.final_increment = salary_request.current_salary * (salary_request.increment_percentage / 100)
                        salary_request.final_salary = salary_request.employee_requested_final_salary
                    else:
                        # Apply values from layers (cascading)
                        if final_recommendations['final_salary_increment_percentage'] and final_recommendations['final_salary_increment_percentage']['value']:
                            increment_percentage = final_recommendations['final_salary_increment_percentage']['value']
                            salary_request.final_increment = salary_request.current_salary * (increment_percentage / 100)
                            salary_request.final_salary = salary_request.current_salary + salary_request.final_increment
                        else:
                            salary_request.final_increment = salary_request.current_salary * (salary_request.increment_percentage / 100)
                            salary_request.final_salary = salary_request.employee_requested_final_salary
                        
                        if final_recommendations['final_salary_structure'] and final_recommendations['final_salary_structure']['value']:
                            salary_request.final_salary_structure = final_recommendations['final_salary_structure']['value']
                        
                        if final_recommendations['final_designation'] and final_recommendations['final_designation']['value']:
                            salary_request.final_designation = final_recommendations['final_designation']['value']
                        
                        if final_recommendations['final_working_location'] and final_recommendations['final_working_location']['value']:
                            salary_request.final_working_location = final_recommendations['final_working_location']['value']
                        
                        if final_recommendations['final_department'] and final_recommendations['final_department']['value']:
                            salary_request.final_department = final_recommendations['final_department']['value']
                    
                    salary_request.save()
                    self._notify_hr(salary_request, final_recommendations)
                else:
                    # Not final - notify next layer
                    self._notify_next_approval_layer(approval.salary_increment_request)


            layer_description = "department lead" if (approval.department_lead.exists() and not approval.signatory) else f"layer {approval.signatory.signatory_layer}"
            self.log_action(
                request=request,
                action='APPROVE',
                model_name=SALARY_INCREMENT_SIGNATORY_APPROVAL_LAYER,
                record_id=pk,
                changes={
                    'action': f"{current_employee.employee_full_name()} approved salary increment {layer_description}",
                    'is_final': is_final_approval
                }
            )

            serializer = SalaryIncrementSignatoryApprovalLayerSerializer(approval)

            response_data = {
                "message": "Approval granted successfully",
                "data": serializer.data,
                "is_final_approval": is_final_approval
            }
            
            if is_final_approval:
                response_data["final_recommendations"] = final_recommendations

            return Response(response_data, status=status.HTTP_200_OK)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['salary-increment-approval'],['reject'])
    @action(detail=True, methods=['post'],url_path='reject')
    def reject(self, request, pk=None):
        try:
            reject_layer = get_object_or_404(SalaryIncrementSignatoryApprovalLayer, pk=pk)
            comments = request.data.get('comments', '')

            if reject_layer.status != 'Pending':
                return Response({"error": "Cannot reject as not in Pending status"}, status=status.HTTP_400_BAD_REQUEST)
            
            if reject_layer.salary_increment_request.status not in ['Pending']:
                return Response({"error": "Cannot reject as salary increment request is not in pending status"}, status=status.HTTP_400_BAD_REQUEST)
            
            try:
                current_employee = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
            except EmployeeBasicInformation.DoesNotExist:
                return Response({"error": "Employee profile not found"}, status=status.HTTP_400_BAD_REQUEST)

            # UPDATED: Check authorization based on layer type
            is_authorized = False
            
            # If this is a department lead layer
            if reject_layer.department_lead.exists() and not reject_layer.signatory:
                is_authorized = reject_layer.department_lead.filter(employee_id=current_employee.employee_id).exists()
            # If this is a signatory layer
            elif reject_layer.signatory:
                is_authorized = reject_layer.signatory.signatory.filter(employee_id=current_employee.employee_id).exists()
            
            if not is_authorized:
                return Response(
                    {"error": "You are not authorized to reject this salary increment layer."}, 
                    status=status.HTTP_403_FORBIDDEN
                )
            
            # Check if previous layer is approved
            if not reject_layer.is_previous_layer_approved():
                return Response(
                    {"error": "Previous layer approval is still pending. You cannot reject now."}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Check if top layer already rejected (for signatory layers only)
            if reject_layer.signatory:
                top_most_layer = SalaryIncrementSignatoryApprovalLayer.objects.filter(
                    salary_increment_request=reject_layer.salary_increment_request,
                    signatory__isnull=False
                ).order_by('-signatory__signatory_layer').first()
                if top_most_layer and top_most_layer.status == 'Rejected':
                    return Response({"error": "Cannot reject now, top layer has already rejected the request"}, status=status.HTTP_400_BAD_REQUEST)
            
            with transaction.atomic():
                reject_layer = SalaryIncrementSignatoryApprovalLayer.objects.select_for_update().get(pk=pk)

                if reject_layer.status != 'Pending':
                    return Response({"error": "This layer has already been processed"}, status=status.HTTP_400_BAD_REQUEST)
                
                # Reject this layer
                reject_layer.status = 'Rejected'
                if reject_layer.comments is None:
                    reject_layer.comments = {}
                elif not isinstance(reject_layer.comments, dict):
                    reject_layer.comments = {}
                timestamp = timezone.now().strftime("%Y-%m-%d %I:%M %p")
                reject_layer.comments[timestamp] = comments
                reject_layer.action_by = current_employee
                reject_layer.save()

                # Mark request as rejected
                salary_increment_request = reject_layer.salary_increment_request
                salary_increment_request.status = 'Rejected'
                salary_increment_request.save()

                # Notify employee
                if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                    link = '?'
                else:
                    link = '?'

                # UPDATED: Dynamic layer description
                layer_description = "department lead" if (reject_layer.department_lead.exists() and not reject_layer.signatory) else f"approval layer {reject_layer.signatory.signatory_layer}"
                
                notification = notification_service.create_notification(
                    title=f"Salary Increment Request Rejected",
                    description=f"Your salary increment request has been rejected at {layer_description} by {current_employee.employee_full_name()}.",
                    link=link,
                    company=current_employee.employee_company
                )
                notification_service.send_to_user(notification, salary_increment_request.employee)

                self.log_action(
                    request=request,
                    action='REJECT',
                    model_name=SALARY_INCREMENT_SIGNATORY_APPROVAL_LAYER,
                    record_id=pk
                )

                serializer = SalaryIncrementSignatoryApprovalLayerSerializer(reject_layer)

                return Response({
                    "message": "Salary Increment rejected successfully",
                    "data": serializer.data
                }, status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['get'], url_path='effective-recommendations')
    def get_effective_recommendations(self, request, pk=None):
        """Get effective recommendations for the current layer"""
        try:
            approval = get_object_or_404(SalaryIncrementSignatoryApprovalLayer, pk=pk)
            
            try:
                current_employee = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
            except EmployeeBasicInformation.DoesNotExist:
                return Response(
                    {"error": "Employee profile not found"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # UPDATED: Check authorization for both layer types
            if not request.user.is_superuser:
                is_authorized = False
                if approval.department_lead.exists() and not approval.signatory:
                    is_authorized = approval.department_lead.filter(employee_id=current_employee.employee_id).exists()
                elif approval.signatory:
                    is_authorized = approval.signatory.signatory.filter(employee_id=current_employee.employee_id).exists()
                
                if not is_authorized:
                    return Response(
                        {"error": "You are not authorized to view this approval layer's information."}, 
                        status=status.HTTP_403_FORBIDDEN
                    )
            
            # Get effective recommendations
            if approval.signatory:
                effective = approval.get_effective_recommendations_for_current_layer()
                layer_info = approval.signatory.signatory_layer
            else:
                # Department lead layer - no previous recommendations
                effective = None
                layer_info = "Department Lead"
            
            self.log_action(
                request=request,
                action='READ',
                model_name=SALARY_INCREMENT_SIGNATORY_APPROVAL_LAYER,
                record_id=pk,
                changes={'action': 'Fetched effective recommendations'}
            )
            
            return Response({
                'current_layer': layer_info,
                'approval_status': approval.status,
                'effective_recommendations': effective
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    
    def _notify_hr(self, salary_request, final_recommendations):
        """Send notifications when final approval is granted"""
        try:
            if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                link = f'?'
            else:
                link = f'?'

            permissions = Permission.objects.filter(feature__name='salary-appraisal',actions__name__in=['approve'])
            users = ManagePermission.get_users_with_permission(permissions)

            for user in users:
                title = f"Salary Increment Approved"
                notification = notification_service.create_notification(
                    title=title,
                    link=link,
                    description=f"Review to finalize the increment. New salary: {salary_request.final_salary}",
                    company=salary_request.company
                )
                notification_service.send_to_user(notification, user.employee_profile)
            
        except Exception as e:
            # Log error but don't fail the approval
            print(f"Notification error: {str(e)}")
    
    def _notify_next_approval_layer(self, salary_increment_request):
        """Send notifications to the next approval layer"""
        current_approval_layer = SalaryIncrementSignatoryApprovalLayer.get_current_approval_layer_people(salary_increment_request)
        
        if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
            link = f'?'
        else:
            link = f'?'
        
        for person in current_approval_layer:
            title = f"Salary Increment Approval Required"
            notification = notification_service.create_notification(
                title=title,
                link=link,
                description=f"A salary increment request for {salary_increment_request.employee.employee_full_name()} requires your approval.",
                company=salary_increment_request.company
            )
            notification_service.send_to_user(notification, person.employee_id)
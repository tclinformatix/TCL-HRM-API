from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from service_leave_management.audit_utils import AuditLogMixin
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from system_manager.utils import PrivateUserData
from notification.service import notification_service
import os
from django.db.models import Q,Max
from ..models import (SalaryIncrementSignatoryApprovalLayer,SalaryIncrementRequest,SalaryIncrementSignatoryLayer,
                      SalaryChangeHistory)
from employee.models import EmployeeBasicInformation
from ..serializer import (SalaryIncrementSignatoryApprovalLayerSerializer)
from decimal import Decimal,ROUND_HALF_UP
from django.db import transaction
from manage_permissions.models import Permission
from manage_permissions.utils import ManagePermission
from django.utils import timezone
from business_company.models import Designation
from service_payroll.models import SalaryStructure

SALARY_INCREMENT_SIGNATORY_APPROVAL_LAYER = 'SalaryIncrementSignatoryApprovalLayer'

class SalaryIncrementSignatoryApprovalLayerViewSet(AuditLogMixin, viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    
    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return SalaryIncrementSignatoryApprovalLayer.objects.filter(signatory__company__in = companies,status__in = ['Pending','Approved','Rejected'])
    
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
            signatory__signatory__in=[employee]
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
        
    @action(detail=True, methods=['post'], url_name='approve')
    def approve(self, request, pk=None):
        try:
            approval = get_object_or_404(SalaryIncrementSignatoryApprovalLayer, pk=pk)
            recommended_salary_structure_id = request.data.get('recommended_salary_structure_id', None)
            recommended_salary_increment = request.data.get('recommended_salary_increment', None)
            recommended_designation_id = request.data.get('recommended_designation_id', None)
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

            # Check authorization
            if not approval.signatory.signatory.filter(employee_id=current_employee.employee_id).exists():
                return Response(
                    {"error": "You are not authorized to approve this salary increment approval layer."}, 
                    status=status.HTTP_403_FORBIDDEN
                )

            # Check if previous layer is approved
            if not SalaryIncrementSignatoryLayer.is_employee_in_highest_layer(
                current_employee, 
                current_employee.employee_company
            ) and not approval.is_previous_layer_approved():
                return Response(
                    {"error": "Previous layer approval is still pending. You cannot approve now."}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Check if top layer already approved
            top_most_layer = SalaryIncrementSignatoryApprovalLayer.objects.filter(
                salary_increment_request=approval.salary_increment_request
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

                # Save recommendations provided by this layer
                if recommended_salary_increment is not None and recommended_salary_increment != '':
                    approval.recommended_salary_increment = Decimal(str(recommended_salary_increment))
                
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

                approval.save()

                # Check if this is the highest/final layer
                highest_layer = approval.signatory._get_highest_layer()
                is_final_approval = (approval.signatory.signatory_layer == highest_layer.signatory_layer)

                if is_final_approval:
                    # Final approval - get cascading recommendations from all layers
                    final_recommendations = SalaryIncrementSignatoryApprovalLayer.get_final_effective_recommendations(
                        approval.salary_increment_request
                    )
                    
                    # Update salary increment request with final cascaded values
                    salary_request = approval.salary_increment_request
                    salary_request.status = 'Approved'
                    
                    # Apply cascading logic
                    if final_recommendations['use_original_request']:
                        # No layers provided any recommendations, use employee's original request
                        salary_request.final_increment = salary_request.increment_by
                        salary_request.final_salary = salary_request.employee_requested_final_salary
                    else:
                        # Apply values from layers (cascading)
                        
                        # Salary Increment: Use layer's value if provided, else use original request
                        if final_recommendations['final_salary_increment'] and final_recommendations['final_salary_increment']['value']:
                            salary_request.final_increment = final_recommendations['final_salary_increment']['value']
                            salary_request.final_salary = salary_request.current_salary + final_recommendations['final_salary_increment']['value']
                        else:
                            # No layer provided increment, use employee's original request
                            salary_request.final_increment = salary_request.increment_by
                            salary_request.final_salary = salary_request.employee_requested_final_salary
                        
                        # Salary Structure: Use layer's value if provided
                        if final_recommendations['final_salary_structure'] and final_recommendations['final_salary_structure']['value']:
                            salary_request.final_salary_structure = final_recommendations['final_salary_structure']['value']
                        # else: remains None if no layer provided it
                        
                        # Designation: Use layer's value if provided
                        if final_recommendations['final_designation'] and final_recommendations['final_designation']['value']:
                            salary_request.final_designation = final_recommendations['final_designation']['value']
                        # else: remains None if no layer provided it
                    
                    salary_request.save()
                    
                    # Send notifications
                    self._notify_hr(salary_request, final_recommendations)
                else:
                    # Not final - notify next layer
                    self._notify_next_approval_layer(approval.salary_increment_request)

            # Log the approval action
            self.log_action(
                request=request,
                action='APPROVE',
                model_name=SALARY_INCREMENT_SIGNATORY_APPROVAL_LAYER,
                record_id=pk,
                changes={
                    'action': f"{current_employee.employee_full_name()} approved salary increment layer {approval.signatory.signatory_layer}",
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

            # Check authorization - is user a signatory for THIS specific approval layer?
            if not reject_layer.signatory.signatory.filter(employee_id=current_employee.employee_id).exists():
                return Response({"error": "You are not authorized to reject this salary increment layer."}, status=status.HTTP_403_FORBIDDEN)
            
            if not SalaryIncrementSignatoryLayer.is_employee_in_highest_layer(current_employee,current_employee.employee_company) and not reject_layer.is_previous_layer_approved():
                return Response({"error": "Previous layer approval is still pending. You cannot reject now."}, status=status.HTTP_400_BAD_REQUEST)
            
            top_most_layer = SalaryIncrementSignatoryApprovalLayer.objects.filter(salary_increment_request=reject_layer.salary_increment_request).order_by('-signatory__signatory_layer').first()
            if top_most_layer.status == 'Rejected':
                return Response({"error": "Cannot approve now, top layer has rejected the request"}, status=status.HTTP_400_BAD_REQUEST)
            
            with transaction.atomic():

                reject_layer = SalaryIncrementSignatoryApprovalLayer.objects.select_for_update().get(pk=pk)

                if reject_layer.status != 'Pending':
                    return Response({"error": "This layer has already been processed"}, status=status.HTTP_400_BAD_REQUEST)
                
                # Reject this layer, and mark all layers and pending and notify
                reject_layer.status = 'Rejected'
                if reject_layer.comments is None:
                    reject_layer.comments = {}
                elif not isinstance(reject_layer.comments, dict):
                    reject_layer.comments = {}
                timestamp = timezone.now().strftime("%Y-%m-%d %I:%M %p")  
                reject_layer.comments[timestamp] = comments
                reject_layer.action_by = current_employee
                reject_layer.save()

                salary_increment_request = reject_layer.salary_increment_request
                salary_increment_request.status = 'Rejected'
                salary_increment_request.save()

                if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                    link = ''
                else:
                    link = ''

                notification = notification_service.create_notification(
                    title=f"Salary Increment Request Rejected",
                    description=f"Your salary increment request has been rejected at approval layer {reject_layer.signatory.signatory_layer} by {current_employee.employee_full_name()}.",
                    link=link,
                    company=current_employee.employee_company
                )
                notification_service.send_to_user(notification,salary_increment_request.employee)


                self.log_action(
                    request=request,
                    action='REJECT',
                    model_name=SALARY_INCREMENT_SIGNATORY_APPROVAL_LAYER,
                    record_id=pk
                )

                serializer = SalaryIncrementSignatoryApprovalLayerSerializer(reject_layer)

                return Response({"message": "Salary Increment rejected successfully",
                                "data": serializer.data}, status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        

    @action(detail=True, methods=['get'], url_path='effective-recommendations')
    def get_effective_recommendations(self, request, pk=None):
        """
        Get effective recommendations for the current layer by cascading through approved layers.
        Shows what values are currently effective for this layer to see.
        """
        try:
            approval = get_object_or_404(SalaryIncrementSignatoryApprovalLayer, pk=pk)
            
            # Get current employee
            try:
                current_employee = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
            except EmployeeBasicInformation.DoesNotExist:
                return Response(
                    {"error": "Employee profile not found"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Check authorization
            if not request.user.is_superuser:
                if not approval.signatory.signatory.filter(employee_id=current_employee.employee_id).exists():
                    return Response(
                        {"error": "You are not authorized to view this approval layer's information."}, 
                        status=status.HTTP_403_FORBIDDEN
                    )
            
            # Get effective recommendations
            effective = approval.get_effective_recommendations_for_current_layer()
            
            self.log_action(
                request=request,
                action='READ',
                model_name=SALARY_INCREMENT_SIGNATORY_APPROVAL_LAYER,
                record_id=pk,
                changes={'action': 'Fetched effective recommendations'}
            )
            
            return Response({
                'current_layer': approval.signatory.signatory_layer,
                'approval_status': approval.status,
                'effective_recommendations': effective
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    def _create_salary_change_history(self, salary_request, final_recommendations):
        """Create salary change history record with final cascaded values"""
        try:
            history = SalaryChangeHistory(
                employee=salary_request.employee,
                current_salary=salary_request.current_salary,
                current_designation=salary_request.employee.employee_designation,
                current_salary_structure=getattr(salary_request.employee, 'salary_structure', None),
                final_salary=salary_request.final_salary,
                final_designation=salary_request.final_designation,
                final_salary_structure=salary_request.final_salary_structure,
                effective_from=timezone.now().date()
            )
            history.save()
            return history
        except Exception as e:
            # Log error but don't fail the approval
            print(f"Salary change history creation error: {str(e)}")
            return None
    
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
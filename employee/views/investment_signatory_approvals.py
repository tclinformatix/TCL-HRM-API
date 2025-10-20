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
from employee.models import (InvestmentSignatoryLayer,InvestmentSignatoryApproval,
                            EmployeeBasicInformation, EmployeeInvestments)
from employee.serializers import InvestmentSignatoryApprovalSerializer
from django.db import transaction

DEVELOPEMENT_BASE_LINK = os.environ.get('DEVELOPMENT_BASE_LINK')
PRODUCTION_BASE_LINK = os.environ.get('PRODUCTION_BASE_LINK')

class InvestmentSignatoryApprovalViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing investment approval viewsets.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return InvestmentSignatoryApproval.objects.filter(signatory_layer__company__in = companies,approval_status__in = ['Pending','Approved','Rejected'])
    
    @action(detail=False, methods=['get'])
    def fetch_all_investment_approval_status(self,request):

        try:

            employee_investment_id = request.query_params.get('employee_investment_id')
            employee_investment = get_object_or_404(EmployeeInvestments, pk=employee_investment_id)

            if not employee_investment_id:
                return Response({"error": "employee_investment_id is required"}, status=status.HTTP_400_BAD_REQUEST)

            approvals = self.get_queryset(request).filter(investment=employee_investment)
            serializer = InvestmentSignatoryApprovalSerializer(approvals, many=True)

            self.log_action(
                request=request,
                action='READ',
                model_name='InvestmentSignatoryApprovalLayer',
                record_id='all '
            )

            return Response(serializer.data,status=status.HTTP_200_OK)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    

    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all investment approvals"""
        user = request.user
        try:
            employee = EmployeeBasicInformation.objects.get(employee_id=user.username)
        except EmployeeBasicInformation.DoesNotExist:
            employee = None
        
        if not employee:
            return Response({"error": "Employee profile not found"}, status=status.HTTP_400_BAD_REQUEST)
        
        # Check if user is in any signatory layers
        employee_signatory_layer = InvestmentSignatoryLayer.get_employee_signatory_layers(employee, employee.employee_company)

        # Get approvals where user is signatory
        queryset = self.get_queryset(request).filter(
            signatory_layer__signatory_employee__in=[employee]
        )
        
        # If user is highest layer or superuser, show all approvals
        if user.is_superuser:
            queryset = self.get_queryset(request)
                
        serializer = InvestmentSignatoryApprovalSerializer(queryset, many=True)
        
        self.log_action(
            request=request,
            action='READ',
            model_name='InvestmentSignatoryApprovalLayer',
            record_id='all'
        )
        
        return Response(serializer.data,status=status.HTTP_200_OK)
    
    @action(detail=True, methods=['get'])
    def fetch_approval(self, request, pk=None):
        """Fetch a single approval record"""
        try:
            approval = get_object_or_404(InvestmentSignatoryApproval, pk=pk)
            serializer = InvestmentSignatoryApprovalSerializer(approval)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='InvestmentSignatoryApprovalLayer',
                record_id=pk
            )
            
            return Response(serializer.data,status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @action(detail=True, methods=['post'])
    def approve(self, request, pk=None):
        try:
            approval = get_object_or_404(InvestmentSignatoryApproval, pk=pk)
            comments = request.data.get('comments', '')


            if approval.approval_status != 'Pending':
                return Response({"error": "Cannot approve as not in Pending status"}, status=status.HTTP_400_BAD_REQUEST)

            # Get current employee
            try:
                current_employee = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
            except EmployeeBasicInformation.DoesNotExist:
                return Response({"error": "Employee profile not found"}, status=status.HTTP_400_BAD_REQUEST)

            # Check authorization - is user a signatory for THIS specific approval layer?
            if not approval.signatory_layer.signatory_employee.filter(employee_id=current_employee.employee_id).exists():
                return Response({"error": "You are not authorized to approve this investment layer."}, status=status.HTTP_403_FORBIDDEN)

            # Check if previous layer is approved
            if not InvestmentSignatoryLayer.is_employee_in_highest_layer(current_employee,current_employee.employee_company) and not approval.is_previous_layer_approved():
                return Response({"error": "Previous layer approval is still pending. You cannot approve now."}, status=status.HTTP_400_BAD_REQUEST)
            
            top_most_layer = InvestmentSignatoryApproval.objects.filter(investment = approval.investment).order_by('-signatory_layer__signatory_layer').first()
            if top_most_layer.approval_status == 'Approved':
                return Response({"error": "Cannot approve now, top layer has approved the request"}, status=status.HTTP_400_BAD_REQUEST)
            
            with transaction.atomic():

                approval = InvestmentSignatoryApproval.objects.select_for_update().get(pk=pk)
                
                if approval.approval_status != 'Pending':
                    return Response({"error": "This layer has already been processed"}, status=status.HTTP_400_BAD_REQUEST)
                
                # Approve this layer
                approval.approval_status = 'Approved'
                if comments:
                    approval.comments = comments
                approval.action_by = current_employee
                approval.save()

                # Check if this is the highest/final layer
                highest_layer = approval.signatory_layer._get_highest_layer()
                is_final_approval = (approval.signatory_layer.signatory_layer == highest_layer.signatory_layer)

                if is_final_approval:
                    # Final approval - update investment status
                    approval.investment.declaration_status = 'Approved'
                    approval.investment.save()

                    #override logic
                    layers = InvestmentSignatoryApproval.objects.filter(investment = approval.investment).exclude(id=approval.pk)
                    for lay in layers:
                        lay.approval_status= 'Approved'
                        lay.save()
                    if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                        link = f'{DEVELOPEMENT_BASE_LINK}employees/employee-investment?id={approval.investment.pk}'
                    else:
                        link = f'{PRODUCTION_BASE_LINK}employees/employee-investment?id={approval.investment.pk}'
                    title = f"Investments Approved"
                    notification = notification_service.create_notification(
                        title=title,
                        link=link,
                        description=f"Your declaration for the investment - {approval.investment.investment_type} has been approved.",
                        company=approval.investment.employee.employee_company
                    )
                    notification_service.send_to_user(notification, approval.investment.employee.employee_id)
                    
                else:
                    # Not final - notify next layer
                    self._notify_next_approval_layer(approval.investment)

            # Log the approval action
            self.log_action(
                request=request,
                action='APPROVE',
                model_name='InvestmentSignatoryApprovalLayer',
                record_id=pk,
                changes={
                    'action': f"{current_employee.employee_full_name()} approved investment signatory layer for the employee {approval.investment.employee.employee_full_name()}- investment type:{approval.investment.investment_type}"
                }
            )

            serializer = InvestmentSignatoryApprovalSerializer(approval)

            return Response({"message": "Approval granted successfully",
                             "data":serializer.data}, status=status.HTTP_200_OK)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @action(detail=True, methods=['post'])
    def reject(self, request, pk=None):

        try:

            reject_layer = get_object_or_404(InvestmentSignatoryApproval, pk=pk)
            comments = request.data.get('comments', '')

            if reject_layer.approval_status != 'Pending':
                return Response({"error": "Cannot reject as not in Pending status"}, status=status.HTTP_400_BAD_REQUEST)
            
            try:
                current_employee = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
            except EmployeeBasicInformation.DoesNotExist:
                return Response({"error": "Employee profile not found"}, status=status.HTTP_400_BAD_REQUEST)

            # Check authorization - is user a signatory for THIS specific approval layer?
            if not reject_layer.signatory_layer.signatory_employee.filter(employee_id=current_employee.employee_id).exists():
                return Response({"error": "You are not authorized to reject this investment layer."}, status=status.HTTP_403_FORBIDDEN)
            
            if not InvestmentSignatoryLayer.is_employee_in_highest_layer(current_employee,current_employee.employee_company) and not reject_layer.is_previous_layer_approved():
                return Response({"error": "Previous layer approval is still pending. You cannot reject now."}, status=status.HTTP_400_BAD_REQUEST)
            
            top_most_layer = InvestmentSignatoryApproval.objects.filter(investment=reject_layer.investment).order_by('-signatory_layer__signatory_layer').first()
            if top_most_layer.approval_status == 'Rejected':
                return Response({"error": "Cannot approve now, top layer has rejected the request"}, status=status.HTTP_400_BAD_REQUEST)
            
            with transaction.atomic():

                reject_layer = InvestmentSignatoryApproval.objects.select_for_update().get(pk=pk)

                if reject_layer.approval_status != 'Pending':
                    return Response({"error": "This layer has already been processed"}, status=status.HTTP_400_BAD_REQUEST)
                
                # Reject this layer, and mark all layers and pending and notify
                reject_layer.approval_status = 'Rejected'
                if comments:
                    reject_layer.comments = comments
                reject_layer.action_by = current_employee
                reject_layer.save()

                #marking investment as rejected
                reject_layer.investment.declaration_status = 'Rejected'
                reject_layer.investment.save()

                #notify employee
                employee = reject_layer.investment.employee
                if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                    link = f'{DEVELOPEMENT_BASE_LINK}employees/employee-investment?id={reject_layer.investment.pk}'
                else:
                    link = f'{PRODUCTION_BASE_LINK}employees/employee-investment?id={reject_layer.investment.pk}'

                notification = notification_service.create_notification(title=f"Your request for the investment has been rejected",description=f"Signatory layer - {current_employee.employee_full_name()} has rejected your investment request - {reject_layer.investment.investment_type}.",
                                                                    link=link,company=current_employee.employee_company)
                notification_service.send_to_user(notification,employee.employee_id)


                self.log_action(
                    request=request,
                    action='REJECT',
                    model_name='InvestmentSignatoryApprovalLayer',
                    record_id=pk,
                    changes={
                        'action': f"{current_employee.employee_full_name()} rejected investment signatory layer for the employee {employee.employee_full_name()} of type - {reject_layer.investment.investment_type}"
                    }
                )

                serializer = InvestmentSignatoryApprovalSerializer(reject_layer)

                return Response({"message": "Investment rejected successfully",
                                "data": serializer.data}, status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def _notify_next_approval_layer(self, investment):
        """Send notifications to the next approval layer"""
        current_approval_layer = InvestmentSignatoryApproval.get_current_approval_layer_people(investment)
        current_layer = InvestmentSignatoryApproval.get_current_approval_layer(investment)
        
        if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
            link = f'{DEVELOPEMENT_BASE_LINK}investment/investment-approval?id={current_layer.pk}'
        else:
            link = f'{PRODUCTION_BASE_LINK}investment/investment-approvalid={current_layer.pk}'
        
        for person in current_approval_layer:
            title = f"Investment Approval Required - Employee: {investment.employee.employee_full_name()}"
            notification = notification_service.create_notification(
                title=title,
                link=link,
                description=f"Investment Request of type- {investment.investment_type} for employee - {investment.employee.employee_full_name()}, requires your approval.",
                company=investment.employee.employee_company
            )
            notification_service.send_to_user(notification, person.employee_id)
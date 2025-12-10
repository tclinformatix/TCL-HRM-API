from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from service_leave_management.audit_utils import AuditLogMixin
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from system_manager.utils import PrivateUserData
from notification.utils.service import notification_service
import os
from django.db.models import Q,Max
from service_payroll.models import (PayrollSignatoryApprovalLayer,PayrollSignatoryLayer,
                                    PayrollRun)
from employee.models import EmployeeBasicInformation
from service_payroll.serializers import PayrollSignatoryApprovalLayerSerializer
from decimal import Decimal,ROUND_HALF_UP
from django.db import transaction
from manage_permissions.models import Permission
from manage_permissions.utils.util_manage_permission import ManagePermission
from django.utils import timezone
from manage_permissions.manage_permission_decorators import require_permission
from service_payroll.utils.utils_payroll_approval import PayrollApprovalUtil

class PayrollApprovalViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing payroll approval viewsets.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return PayrollSignatoryApprovalLayer.objects.filter(signatory__company__in = companies,status__in = ['Pending','Approved','Rejected'])
    
    @require_permission(['payroll-approval','payroll-run-management'],['view','finalize'])
    @action(detail=False, methods=['get'])
    def fetch_all_payroll_approval_status(self,request):

        try:

            payroll_run_id = request.query_params.get('payroll_run_id')
            payroll_run = get_object_or_404(PayrollRun, pk=payroll_run_id)

            if not payroll_run_id:
                return Response({"error": "payroll_run_id is required"}, status=status.HTTP_400_BAD_REQUEST)

            approvals = self.get_queryset(request).filter(payroll_run=payroll_run)
            serializer = PayrollSignatoryApprovalLayerSerializer(approvals, many=True)

            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollSignatoryApprovalLayer',
                record_id='all '
            )

            return Response(serializer.data,status=status.HTTP_200_OK)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    

    @require_permission(['payroll-approval'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all payroll approvals"""
        user = request.user
        try:
            employee = EmployeeBasicInformation.objects.get(employee_id=user.username)
        except EmployeeBasicInformation.DoesNotExist:
            employee = None
        
        if not employee:
            return Response({"error": "Employee profile not found"}, status=status.HTTP_400_BAD_REQUEST)
        
        # Check if user is in any signatory layers
        employee_signatory_layer = PayrollSignatoryLayer.get_employee_signatory_layers(employee, employee.employee_company)

        # Get approvals where user is signatory
        queryset = self.get_queryset(request).filter(
            signatory__signatory__in=[employee]
        )
        
        # If user is highest layer or superuser, show all approvals
        if user.is_superuser:
            queryset = self.get_queryset(request)
        # elif employee_signatory_layer.exists():
        #     # Check if user is highest layer
        #     is_user_highest_layer = PayrollSignatoryLayer.is_employee_in_highest_layer(employee, employee.employee_company)
        #     if is_user_highest_layer:
        #         queryset = self.get_queryset(request)
        
            
        serializer = PayrollSignatoryApprovalLayerSerializer(queryset, many=True)
        
        self.log_action(
            request=request,
            action='READ',
            model_name='PayrollSignatoryApprovalLayer',
            record_id='all'
        )
        
        return Response(serializer.data,status=status.HTTP_200_OK)
    
    @require_permission(['payroll-approval'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_approval(self, request, pk=None):
        """Fetch a single approval record"""
        try:
            approval = get_object_or_404(PayrollSignatoryApprovalLayer, pk=pk)
            serializer = PayrollSignatoryApprovalLayerSerializer(approval)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollSignatoryApprovalLayer',
                record_id=pk
            )
            
            return Response(serializer.data,status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_permission(['payroll-approval'],['approve'])
    @action(detail=True, methods=['post'])
    def approve(self, request, pk=None):
        try:
            approval = get_object_or_404(PayrollSignatoryApprovalLayer, pk=pk)
            comment = request.data.get('comment', '')


            if approval.status != 'Pending':
                return Response({"error": "Cannot approve as not in Pending status"}, status=status.HTTP_400_BAD_REQUEST)
            
            if approval.payroll_run.status not in ['FINALIZED']:
                return Response({"error": "Cannot approve as payroll run is not finalized"}, status=status.HTTP_400_BAD_REQUEST)

            # Get current employee
            try:
                current_employee = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
            except EmployeeBasicInformation.DoesNotExist:
                return Response({"error": "Employee profile not found"}, status=status.HTTP_400_BAD_REQUEST)

            # Check authorization - is user a signatory for THIS specific approval layer?
            if not approval.signatory.signatory.filter(employee_id=current_employee.employee_id).exists():
                return Response({"error": "You are not authorized to approve this payroll layer."}, status=status.HTTP_403_FORBIDDEN)

            # Check if previous layer is approved
            if not PayrollSignatoryLayer.is_employee_in_highest_layer(current_employee,current_employee.employee_company) and not approval.is_previous_layer_approved():
                return Response({"error": "Previous layer approval is still pending. You cannot approve now."}, status=status.HTTP_400_BAD_REQUEST)
            
            top_most_layer = PayrollSignatoryApprovalLayer.objects.filter(payroll_run=approval.payroll_run).order_by('-signatory__signatory_layer').first()
            if top_most_layer.status == 'Approved':
                return Response({"error": "Cannot approve now, top layer has approved the request"}, status=status.HTTP_400_BAD_REQUEST)
            
            with transaction.atomic():

                approval = PayrollSignatoryApprovalLayer.objects.select_for_update().get(pk=pk)
                
                if approval.status != 'Pending':
                    return Response({"error": "This layer has already been processed"}, status=status.HTTP_400_BAD_REQUEST)
                
                # Approve this layer
                approval.status = 'Approved'
                if approval.comments is None:
                    approval.comments = {}
                elif not isinstance(approval.comments, dict):
                    approval.comments = {}
                timestamp = timezone.now().strftime("%Y-%m-%d %I:%M %p")  
                approval.comments[timestamp] = comment
                approval.action_by = current_employee
                approval.save()

                # Check if this is the highest/final layer
                highest_layer = approval.signatory._get_highest_layer()
                is_final_approval = (approval.signatory.signatory_layer == highest_layer.signatory_layer)

                if is_final_approval:
                    # Final approval - update payroll status
                    approval.payroll_run.status = 'APPROVED'
                    approval.payroll_run.save()

                    #override logic
                    layers = PayrollSignatoryApprovalLayer.objects.filter(payroll_run=approval.payroll_run).exclude(id=approval.pk)
                    for lay in layers:
                        if lay.status == 'Pending':
                            lay.status = 'Bypassed'
                            lay.save()
                    
                    # Process financial updates
                    payroll_util = PayrollApprovalUtil()
                    payroll_util._process_financial_updates(approval.payroll_run)
                else:
                    # Not final - notify next layer
                    PayrollApprovalUtil._notify_next_approval_layer(approval.payroll_run)

            # Log the approval action
            self.log_action(
                request=request,
                action='APPROVE',
                model_name='PayrollSignatoryApprovalLayer',
                record_id=pk,
                changes={
                    'action': f"{current_employee.employee_full_name()} approved payroll signatory layer for the month {approval.payroll_run.pay_period.start_date.strftime('%B')} {approval.payroll_run.pay_period.start_date.year}"
                }
            )

            serializer = PayrollSignatoryApprovalLayerSerializer(approval)

            return Response({"message": "Approval granted successfully",
                             "data":serializer.data}, status=status.HTTP_200_OK)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['payroll-approval'],['reject'])
    @action(detail=True, methods=['post'])
    def reject(self, request, pk=None):

        try:

            reject_layer = get_object_or_404(PayrollSignatoryApprovalLayer, pk=pk)
            comment = request.data.get('comment', '')

            if reject_layer.status != 'Pending':
                return Response({"error": "Cannot reject as not in Pending status"}, status=status.HTTP_400_BAD_REQUEST)
            
            if reject_layer.payroll_run.status not in ['FINALIZED']:
                return Response({"error": "Cannot reject as payroll run is not finalized"}, status=status.HTTP_400_BAD_REQUEST)
            
            try:
                current_employee = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
            except EmployeeBasicInformation.DoesNotExist:
                return Response({"error": "Employee profile not found"}, status=status.HTTP_400_BAD_REQUEST)

            # Check authorization - is user a signatory for THIS specific approval layer?
            if not reject_layer.signatory.signatory.filter(employee_id=current_employee.employee_id).exists():
                return Response({"error": "You are not authorized to reject this payroll layer."}, status=status.HTTP_403_FORBIDDEN)
            
            if not PayrollSignatoryLayer.is_employee_in_highest_layer(current_employee,current_employee.employee_company) and not reject_layer.is_previous_layer_approved():
                return Response({"error": "Previous layer approval is still pending. You cannot reject now."}, status=status.HTTP_400_BAD_REQUEST)
            
            top_most_layer = PayrollSignatoryApprovalLayer.objects.filter(payroll_run=reject_layer.payroll_run).order_by('-signatory__signatory_layer').first()
            if top_most_layer.status == 'Rejected':
                return Response({"error": "Cannot approve now, top layer has rejected the request"}, status=status.HTTP_400_BAD_REQUEST)
            
            with transaction.atomic():

                reject_layer = PayrollSignatoryApprovalLayer.objects.select_for_update().get(pk=pk)

                if reject_layer.status != 'Pending':
                    return Response({"error": "This layer has already been processed"}, status=status.HTTP_400_BAD_REQUEST)
                
                # Reject this layer, and mark all layers and pending and notify
                reject_layer.status = 'Rejected'
                if reject_layer.comments is None:
                    reject_layer.comments = {}
                elif not isinstance(reject_layer.comments, dict):
                    reject_layer.comments = {}
                timestamp = timezone.now().strftime("%Y-%m-%d %I:%M %p")  
                reject_layer.comments[timestamp] = comment
                reject_layer.action_by = current_employee
                reject_layer.save()

                #marking payroll run as calculated again.
                payroll_run_instance = reject_layer.payroll_run
                payroll_run_instance.status = 'CALCULATED'
                payroll_run_instance.save()

                #notify those who have permission to calculate and finalize
                permissions = Permission.objects.filter(feature__name='payroll-run-management',actions__name__in=['calculate', 'finalize'])
                users = ManagePermission.get_users_with_permission(permissions)

                link = notification_service.generate_link(f'payroll/payroll-run-management?id={reject_layer.payroll_run.pk}')

                notification = notification_service.create_notification(title=f"Payroll Rejected for the Month {payroll_run_instance.pay_period.start_date.strftime('%B')}",description=f"Signatory layer - {current_employee.employee_full_name()} has rejected the payroll for the month {payroll_run_instance.pay_period.start_date.strftime('%B')}.",
                                                                    link=link,company=current_employee.employee_company)
                notification_service.send_to_multiple_users(notification=notification,users=users)


                self.log_action(
                    request=request,
                    action='REJECT',
                    model_name='PayrollSignatoryApprovalLayer',
                    record_id=pk,
                    changes={
                        'action': f"{current_employee.employee_full_name()} rejected payroll signatory layer for the month {payroll_run_instance.pay_period.start_date.strftime('%B')}"
                    }
                )

                serializer = PayrollSignatoryApprovalLayerSerializer(reject_layer)

                return Response({"message": "Payroll rejected successfully",
                                "data": serializer.data}, status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


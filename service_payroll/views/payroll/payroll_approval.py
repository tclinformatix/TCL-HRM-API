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
from service_payroll.models import (PayrollSignatoryApprovalLayer,PayrollSignatoryLayer,
                                    PayrollRun,LoanRepayment,EmployeeLoan,SalaryAdvance,
                                    PayrollLineItem,OvertimeRecord,BonusRecord)
from employee.models import EmployeeBasicInformation
from service_payroll.serializers import PayrollSignatoryApprovalLayerSerializer
from decimal import Decimal,ROUND_HALF_UP
from django.db import transaction
from manage_permissions.models import Permission
from manage_permissions.utils import ManagePermission
from django.utils import timezone

DEVELOPEMENT_BASE_LINK = os.environ.get('DEVELOPMENT_BASE_LINK')
PRODUCTION_BASE_LINK = os.environ.get('PRODUCTION_BASE_LINK')

class PayrollApprovalViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing payroll approval viewsets.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return PayrollSignatoryApprovalLayer.objects.filter(signatory__company__in = companies,status__in = ['Pending','Approved','Rejected'])
    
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
                        lay.status = 'Approved'
                        lay.save()
                    
                    # Process financial updates
                    self._process_financial_updates(approval.payroll_run)
                else:
                    # Not final - notify next layer
                    self._notify_next_approval_layer(approval.payroll_run)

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

                if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                    link = f'{DEVELOPEMENT_BASE_LINK}payroll/payroll-approval/'
                else:
                    link = f'{PRODUCTION_BASE_LINK}payroll/payroll-approval/'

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

    def _process_financial_updates(self, payroll_run):
        """Handle loan, advance, overtime and bonus updates after final approval"""
        loan_updates = []
        advance_updates = []
        repayment_records = []

        for record in payroll_run.payroll_records.all():
            # Process loan deductions
            loan_line_items = record.line_items.filter(line_item_type=f'MONTHLY-LOAN-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}')
            for item in loan_line_items:
                if item.loan:
                    item.loan.remaining_balance -= item.amount
                    item.loan.total_paid += item.amount
                    
                    if item.loan.remaining_balance <= 0:
                        item.loan.status = 'COMPLETED'
                    
                    loan_updates.append(item.loan)
                    
                    repayment_records.append(LoanRepayment(
                        loan=item.loan,
                        pay_period=payroll_run.pay_period,
                        repayment_date=payroll_run.pay_period.payment_date,
                        amount_paid=item.amount,
                        principal_amount=item.amount,
                        interest_amount=Decimal('0.00'),
                        payroll_record = record
                    ))

            # Process advance deductions
            advance_line_items = record.line_items.filter(line_item_type=f'MONTHLY-ADVANCE-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}')
            for item in advance_line_items:
                if item.advance:
                    item.advance.remaining_balance -= item.amount
                    item.advance.total_recovered += item.amount
                    
                    if item.advance.remaining_balance <= 0:
                        item.advance.status = 'RECOVERED'
                    
                    advance_updates.append(item.advance)

        # Bulk updates
        if loan_updates:
            EmployeeLoan.objects.bulk_update(loan_updates, ['remaining_balance', 'total_paid', 'status'])
        
        if advance_updates:
            SalaryAdvance.objects.bulk_update(advance_updates, ['remaining_balance', 'total_recovered', 'status'])
        
        if repayment_records:
            LoanRepayment.objects.bulk_create(repayment_records)

        # Update overtime and bonus records
        self._update_overtime_bonus_status(payroll_run)

    def _update_overtime_bonus_status(self, payroll_run):
        """Update overtime and bonus records to PAID status"""
        # Update overtime records
        overtime_line_items = PayrollLineItem.objects.filter(
            payroll_record__payroll_run=payroll_run,
            line_item_type=f'MONTHLY-OVERTIME-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
            overtime_record__isnull=False
        ).select_related('overtime_record')
        
        overtime_records = [item.overtime_record for item in overtime_line_items if item.overtime_record]
        for record in overtime_records:
            record.status = 'PAID'
        
        if overtime_records:
            OvertimeRecord.objects.bulk_update(overtime_records, ['status'])
        
        # Update bonus records
        bonus_line_items = PayrollLineItem.objects.filter(
            payroll_record__payroll_run=payroll_run,
            line_item_type=f'MONTHLY-BONUS-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
            bonus_record__isnull=False
        ).select_related('bonus_record')
        
        bonus_records = [item.bonus_record for item in bonus_line_items if item.bonus_record]
        for record in bonus_records:
            record.status = 'PAID'
        
        if bonus_records:
            BonusRecord.objects.bulk_update(bonus_records, ['status'])

    def _notify_next_approval_layer(self, payroll_run):
        """Send notifications to the next approval layer"""
        current_approval_layer = PayrollSignatoryApprovalLayer.get_current_approval_layer_people(payroll_run)
        current_layer = PayrollSignatoryApprovalLayer.get_current_approval_layer(payroll_run)
        
        if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
            link = f'{DEVELOPEMENT_BASE_LINK}payroll/payroll-approval?id={current_layer.pk}'
        else:
            link = f'{PRODUCTION_BASE_LINK}payroll/payroll-approval?id={current_layer.pk}'
        
        for person in current_approval_layer:
            title = f"Payroll Approval Required - Month: {payroll_run.pay_period.start_date.strftime('%B')}"
            notification = notification_service.create_notification(
                title=title,
                link=link,
                description=f"Payroll run for {payroll_run.pay_period.period_name} requires your approval.",
                company=payroll_run.company
            )
            notification_service.send_to_user(notification, person.employee_id)
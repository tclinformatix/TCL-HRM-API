from django.db import transaction
from django.db.models import Sum, Q, Count
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from decimal import Decimal

from service_payroll.audit_utils import AuditLogMixin
from service_payroll.serializers import *
from system_manager.utils.private_user_data import PrivateUserData
from manage_permissions.manage_permission_decorators import require_permission


class LoanApprovalViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for loan approval and rejection by managers/HR.
    """
    permission_classes = [IsAuthenticated]

    def get_queryset(self, request):
        companies, locations = PrivateUserData._get_user_company_and_location(request)
        return EmployeeLoan.objects.filter(
            employee__employee_company__in=companies,
            employee__employee_working_location__in=locations
        ).select_related('employee', 'loan_type', 'approved_by')

    def get_pending_queryset(self, request):
        """Get only pending loan requests"""
        return self.get_queryset(request).filter(status='PENDING')

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'])
    def pending_requests(self, request):
        """Get all pending loan requests for approval"""
        try:
            queryset = self.get_pending_queryset(request).order_by('created_at')
            
            # Filter by department/location if needed
            department_id = request.query_params.get('department_id')
            location_id = request.query_params.get('location_id')
            
            if department_id:
                queryset = queryset.filter(employee__employee_department_id=department_id)
            
            if location_id:
                queryset = queryset.filter(employee__employee_working_location_id=location_id)
            
            serializer = EmployeeLoanSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='LoanApproval',
                record_id='pending_requests'
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['post'])
    def approve_loan(self, request, pk=None):
        """Approve a pending loan request"""
        try:
            loan = get_object_or_404(self.get_pending_queryset(request), pk=pk)

            # Get old data for change tracking
            old_data = EmployeeLoanSerializer(loan).data

            # Get approval data
            approval_data = {
                'remarks': request.data.get('remarks', ''),
                'approved_by': request.data.get('approved_by'),
                'custom_terms': request.data.get('custom_terms', {})
            }

            with transaction.atomic():
                loan.status = 'APPROVED'
                
                # Set approver - try to get from employee profile or use provided ID
                try:
                    if hasattr(request.user, 'employee_profile') and request.user.employee_profile:
                        loan.approved_by = request.user.employee_profile
                    elif approval_data['approved_by']:
                        approved_by = EmployeeBasicInformation.objects.get(
                            employee_id=approval_data['approved_by']
                        )
                        loan.approved_by = approved_by
                except (AttributeError, EmployeeBasicInformation.DoesNotExist):
                    pass
                
                loan.approved_at = timezone.now()
                
                # Update remarks if provided
                if approval_data['remarks']:
                    loan.remarks = approval_data['remarks']
                
                # Apply custom terms if provided
                custom_terms = approval_data.get('custom_terms', {})
                if custom_terms.get('custom_interest_rate'):
                    loan.interest_rate = Decimal(str(custom_terms['custom_interest_rate']))
                if custom_terms.get('custom_installments'):
                    loan.total_installments = int(custom_terms['custom_installments'])
                    # Recalculate installment amount
                    loan.installment_amount = loan.loan_amount / loan.total_installments

                loan.save()

                # Get new data
                new_data = EmployeeLoanSerializer(loan).data
                changes = self._get_changes(old_data, new_data)

                # Log the approval action
                self.log_action(
                    request=request,
                    action='APPROVE',
                    model_name='EmployeeLoan',
                    record_id=pk,
                    changes=changes
                )

                return Response({
                    'message': 'Loan approved successfully',
                    'loan': new_data
                })
        except EmployeeLoan.DoesNotExist:
            return Response(
                {"error": "Pending loan request not found"},
                status=status.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['post'])
    def reject_loan(self, request, pk=None):
        """Reject a pending loan request"""
        try:
            loan = get_object_or_404(self.get_pending_queryset(request), pk=pk)

            # Get old data for change tracking
            old_data = EmployeeLoanSerializer(loan).data

            # Rejection reason is required
            rejection_reason = request.data.get('rejection_reason', '').strip()
            if not rejection_reason:
                return Response(
                    {"error": "Rejection reason is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            with transaction.atomic():
                loan.status = 'REJECTED'
                loan.remarks = rejection_reason
                
                # Set reviewer info
                try:
                    if hasattr(request.user, 'employee_profile') and request.user.employee_profile:
                        # Store reviewer info in remarks for tracking
                        reviewer_info = f"Rejected by: {request.user.employee_profile.employee_full_name()}"
                        loan.remarks = f"{rejection_reason}\n\n{reviewer_info}"
                except AttributeError:
                    pass
                
                loan.save()

                # Get new data
                new_data = EmployeeLoanSerializer(loan).data
                changes = self._get_changes(old_data, new_data)

                # Log the rejection action
                self.log_action(
                    request=request,
                    action='REJECT',
                    model_name='EmployeeLoan',
                    record_id=pk,
                    changes=changes
                )

                return Response({
                    'message': 'Loan rejected successfully',
                    'loan': new_data
                })
        except EmployeeLoan.DoesNotExist:
            return Response(
                {"error": "Pending loan request not found"},
                status=status.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['post'])
    def request_more_info(self, request, pk=None):
        """Request more information from employee for a loan"""
        try:
            loan = get_object_or_404(self.get_pending_queryset(request), pk=pk)

            info_request = request.data.get('info_request', '').strip()
            if not info_request:
                return Response(
                    {"error": "Information request message is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Get old data for change tracking
            old_data = EmployeeLoanSerializer(loan).data

            with transaction.atomic():
                # Update remarks with info request
                current_remarks = loan.remarks or ""
                timestamp = timezone.now().strftime("%Y-%m-%d %H:%M")
                
                try:
                    reviewer_name = request.user.employee_profile.employee_full_name() if hasattr(request.user, 'employee_profile') else "Reviewer"
                except AttributeError:
                    reviewer_name = "Reviewer"
                
                new_remark = f"[{timestamp}] {reviewer_name} requested more info: {info_request}"
                
                if current_remarks:
                    loan.remarks = f"{current_remarks}\n\n{new_remark}"
                else:
                    loan.remarks = new_remark
                
                loan.save()

                # Get new data
                new_data = EmployeeLoanSerializer(loan).data
                changes = self._get_changes(old_data, new_data)

                # Log the action
                self.log_action(
                    request=request,
                    action='REQUEST_INFO',
                    model_name='EmployeeLoan',
                    record_id=pk,
                    changes=changes
                )

                return Response({
                    'message': 'Information request sent to employee',
                    'loan': new_data
                })
        except EmployeeLoan.DoesNotExist:
            return Response(
                {"error": "Pending loan request not found"},
                status=status.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['post'])
    def bulk_approve(self, request):
        """Bulk approve multiple loan requests"""
        try:
            loan_ids = request.data.get('loan_ids', [])
            remarks = request.data.get('remarks', 'Bulk approved')
            
            if not loan_ids:
                return Response(
                    {"error": "loan_ids list is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            loans = self.get_pending_queryset(request).filter(id__in=loan_ids)
            
            if loans.count() != len(loan_ids):
                return Response(
                    {"error": "Some loan requests not found or not pending"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            approved_loans = []
            failed_loans = []

            with transaction.atomic():
                for loan in loans:
                    try:
                        loan.status = 'APPROVED'
                        
                        # Set approver
                        if hasattr(request.user, 'employee_profile') and request.user.employee_profile:
                            loan.approved_by = request.user.employee_profile
                        
                        loan.approved_at = timezone.now()
                        loan.remarks = remarks
                        loan.save()
                        
                        approved_loans.append(loan.id)
                        
                        # Log individual approval
                        self.log_action(
                            request=request,
                            action='BULK_APPROVE',
                            model_name='EmployeeLoan',
                            record_id=str(loan.id),
                            changes={'status': 'APPROVED', 'remarks': remarks}
                        )
                        
                    except Exception as e:
                        failed_loans.append({'loan_id': loan.id, 'error': str(e)})

            return Response({
                'message': f'Bulk approval completed',
                'approved_count': len(approved_loans),
                'approved_loans': approved_loans,
                'failed_count': len(failed_loans),
                'failed_loans': failed_loans
            })
            
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['post'])
    def bulk_reject(self, request):
        """Bulk reject multiple loan requests"""
        try:
            loan_ids = request.data.get('loan_ids', [])
            rejection_reason = request.data.get('rejection_reason', '').strip()
            
            if not loan_ids:
                return Response(
                    {"error": "loan_ids list is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            if not rejection_reason:
                return Response(
                    {"error": "rejection_reason is required for bulk rejection"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            loans = self.get_pending_queryset(request).filter(id__in=loan_ids)
            
            if loans.count() != len(loan_ids):
                return Response(
                    {"error": "Some loan requests not found or not pending"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            rejected_loans = []
            failed_loans = []

            with transaction.atomic():
                for loan in loans:
                    try:
                        loan.status = 'REJECTED'
                        loan.remarks = rejection_reason
                        loan.save()
                        
                        rejected_loans.append(loan.id)
                        
                        # Log individual rejection
                        self.log_action(
                            request=request,
                            action='BULK_REJECT',
                            model_name='EmployeeLoan',
                            record_id=str(loan.id),
                            changes={'status': 'REJECTED', 'remarks': rejection_reason}
                        )
                        
                    except Exception as e:
                        failed_loans.append({'loan_id': loan.id, 'error': str(e)})

            return Response({
                'message': f'Bulk rejection completed',
                'rejected_count': len(rejected_loans),
                'rejected_loans': rejected_loans,
                'failed_count': len(failed_loans),
                'failed_loans': failed_loans
            })
            
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'])
    def approval_dashboard(self, request):
        """Get dashboard data for loan approvals"""
        try:
            queryset = self.get_queryset(request)
            
            # Get statistics
            stats = {
                'total_requests': queryset.count(),
                'pending_requests': queryset.filter(status='PENDING').count(),
                'approved_today': queryset.filter(
                    status='APPROVED',
                    approved_at__date=timezone.now().date()
                ).count(),
                'rejected_today': queryset.filter(
                    status='REJECTED',
                    updated_at__date=timezone.now().date()
                ).count(),
                'pending_by_type': queryset.filter(status='PENDING').values(
                    'loan_type__loan_name'
                ).annotate(count=Count('id')),
                'pending_by_amount': queryset.filter(status='PENDING').aggregate(
                    total_amount=Sum('loan_amount')
                )['total_amount'] or Decimal('0'),
                'oldest_pending': queryset.filter(status='PENDING').order_by('created_at').first()
            }
            
            # Get recent activities
            recent_activities = queryset.filter(
                status__in=['APPROVED', 'REJECTED'],
                updated_at__gte=timezone.now() - timezone.timedelta(days=7)
            ).order_by('-updated_at')[:10]
            
            activities_serializer = EmployeeLoanSerializer(recent_activities, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='LoanApproval',
                record_id='dashboard'
            )

            return Response({
                'stats': stats,
                'recent_activities': activities_serializer.data
            })
            
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'])
    def my_approvals(self, request):
        """Get loans approved/rejected by the current user"""
        try:
            if not hasattr(request.user, 'employee_profile') or not request.user.employee_profile:
                return Response(
                    {"error": "User does not have an employee profile"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            employee = request.user.employee_profile
            queryset = self.get_queryset(request).filter(approved_by=employee)
            
            # Filter by date range if provided
            date_from = request.query_params.get('date_from')
            date_to = request.query_params.get('date_to')
            
            if date_from:
                queryset = queryset.filter(approved_at__date__gte=date_from)
            if date_to:
                queryset = queryset.filter(approved_at__date__lte=date_to)
            
            queryset = queryset.order_by('-approved_at')
            serializer = EmployeeLoanSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='LoanApproval',
                record_id='my_approvals'
            )

            return Response(serializer.data)
            
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['post'])
    def delegate_approval(self, request, pk=None):
        """Delegate loan approval to another user"""
        try:
            loan = get_object_or_404(self.get_pending_queryset(request), pk=pk)
            
            delegate_to_id = request.data.get('delegate_to')
            delegation_reason = request.data.get('reason', '').strip()
            
            if not delegate_to_id:
                return Response(
                    {"error": "delegate_to employee ID is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            try:
                delegate_to = EmployeeBasicInformation.objects.get(employee_id=delegate_to_id)
            except EmployeeBasicInformation.DoesNotExist:
                return Response(
                    {"error": "Delegate employee not found"},
                    status=status.HTTP_404_NOT_FOUND
                )

            # Get old data for change tracking
            old_data = EmployeeLoanSerializer(loan).data

            with transaction.atomic():
                # Add delegation info to remarks
                current_remarks = loan.remarks or ""
                timestamp = timezone.now().strftime("%Y-%m-%d %H:%M")
                
                try:
                    delegator_name = request.user.employee_profile.employee_full_name() if hasattr(request.user, 'employee_profile') else "User"
                except AttributeError:
                    delegator_name = "User"
                
                delegation_note = f"[{timestamp}] Delegated by {delegator_name} to {delegate_to.employee_full_name()}"
                if delegation_reason:
                    delegation_note += f" - Reason: {delegation_reason}"
                
                if current_remarks:
                    loan.remarks = f"{current_remarks}\n\n{delegation_note}"
                else:
                    loan.remarks = delegation_note
                
                loan.save()

                # Get new data
                new_data = EmployeeLoanSerializer(loan).data
                changes = self._get_changes(old_data, new_data)

                # Log the delegation
                self.log_action(
                    request=request,
                    action='DELEGATE',
                    model_name='EmployeeLoan',
                    record_id=pk,
                    changes=changes
                )

                return Response({
                    'message': f'Loan delegated to {delegate_to.employee_full_name()}',
                    'loan': new_data
                })
                
        except EmployeeLoan.DoesNotExist:
            return Response(
                {"error": "Pending loan request not found"},
                status=status.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
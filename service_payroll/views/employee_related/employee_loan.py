from django.db import transaction
from django.db.models import Sum
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from service_payroll.audit_utils import AuditLogMixin
from service_payroll.serializers import *
from system_manager.utils import PrivateUserData


class EmployeeLoanViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing employee loans - Reviewer/Admin functionality.
    """
    permission_classes = [IsAuthenticated]

    def get_queryset(self, request):
        companies, locations = PrivateUserData._get_user_company_and_location(request)
        return EmployeeLoan.objects.filter(
            employee__employee_company__in=companies,
            employee__employee_working_location__in=locations
        ).select_related('employee', 'loan_type', 'approved_by')

    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all employee loans in reviewer's scope"""
        queryset = self.get_queryset(request)
        
        # Optional filters
        status_filter = request.query_params.get('status')
        employee_id = request.query_params.get('employee_id')
        loan_type_id = request.query_params.get('loan_type_id')
        
        if status_filter:
            queryset = queryset.filter(status=status_filter)
        if employee_id:
            queryset = queryset.filter(employee__employee_id=employee_id)
        if loan_type_id:
            queryset = queryset.filter(loan_type_id=loan_type_id)
            
        queryset = queryset.order_by('-created_at')
        serializer = EmployeeLoanSerializer(queryset, many=True)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeLoan',
            record_id='all'
        )

        return Response(serializer.data)

    @action(detail=False, methods=['get'])
    def pending_for_review(self, request):
        """Fetch all pending loan requests for review"""
        queryset = self.get_queryset(request).filter(status='PENDING').order_by('created_at')
        serializer = EmployeeLoanSerializer(queryset, many=True)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeLoan',
            record_id='pending_for_review'
        )

        return Response(serializer.data)

    @action(detail=True, methods=['get'])
    def fetch_loan(self, request, pk=None):
        """Fetch a single employee loan"""
        try:
            loan = get_object_or_404(self.get_queryset(request), pk=pk)
            serializer = EmployeeLoanSerializer(loan)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeLoan',
                record_id=pk
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=['get'])
    def fetch_loan_detail(self, request, pk=None):
        """Fetch detailed employee loan with repayment history"""
        try:
            loan = get_object_or_404(
                self.get_queryset(request).prefetch_related('repayments'),
                pk=pk
            )
            serializer = EmployeeLoanDetailSerializer(loan)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeLoan',
                record_id=f'{pk}_detail'
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=['post'])
    def approve_loan(self, request, pk=None):
        """Approve a pending loan request"""
        try:
            loan = get_object_or_404(
                self.get_queryset(request).filter(status='PENDING'), 
                pk=pk
            )

            # Get old data for change tracking
            old_data = EmployeeLoanSerializer(loan).data

            # Get approval data
            remarks = request.data.get('remarks', '')
            repayment_start_date = request.data.get('repayment_start_date')
            custom_interest_rate = request.data.get('custom_interest_rate')
            custom_installments = request.data.get('custom_installments')

            with transaction.atomic():
                loan.status = 'APPROVED'
                
                # Set approver
                try:
                    if hasattr(request.user, 'employee_profile') and request.user.employee_profile:
                        loan.approved_by = request.user.employee_profile
                    else:
                        # Fallback: try to find employee by username
                        employee = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
                        loan.approved_by = employee
                except EmployeeBasicInformation.DoesNotExist:
                    pass
                
                loan.approved_at = timezone.now()
                
                # Update remarks
                if remarks:
                    current_remarks = loan.remarks or ""
                    timestamp = timezone.now().strftime("%Y-%m-%d %H:%M")
                    approver_name = loan.approved_by.employee_first_name if loan.approved_by else "Reviewer"
                    new_remark = f"[{timestamp}] Approved by {approver_name}: {remarks}"
                    
                    if current_remarks:
                        loan.remarks = f"{current_remarks}\n\n{new_remark}"
                    else:
                        loan.remarks = new_remark
                
                # Set repayment start date if provided
                if repayment_start_date:
                    loan.repayment_start_date = repayment_start_date
                
                # Handle interest rate - use custom if provided, else use loan type's default
                if custom_interest_rate:
                    try:
                        custom_rate = Decimal(str(custom_interest_rate))
                        if custom_rate < 0 or custom_rate > 100:
                            return Response(
                                {"error": "Custom interest rate must be between 0 and 100"},
                                status=status.HTTP_400_BAD_REQUEST
                            )
                        loan.interest_rate = custom_rate
                    except (ValueError, TypeError):
                        return Response(
                            {"error": "Invalid custom interest rate format"},
                            status=status.HTTP_400_BAD_REQUEST
                        )
                else:
                    # Use loan type's default interest rate
                    loan.interest_rate = loan.loan_type.interest_rate
                
                # Handle custom installments
                if custom_installments:
                    try:
                        installments = int(custom_installments)
                        if installments <= 0 or installments > loan.loan_type.max_repayment_period_months:
                            return Response(
                                {"error": f"Installments must be between 1 and {loan.loan_type.max_repayment_period_months}"},
                                status=status.HTTP_400_BAD_REQUEST
                            )
                        loan.total_installments = installments
                    except (ValueError, TypeError):
                        return Response(
                            {"error": "Invalid installments format"},
                            status=status.HTTP_400_BAD_REQUEST
                        )
                
                # Always recalculate installment amount based on final interest rate and installments
                if loan.interest_rate > 0:
                    # Simple interest calculation
                    total_with_interest = loan.loan_amount * (1 + (loan.interest_rate / 100))
                else:
                    total_with_interest = loan.loan_amount
                
                loan.installment_amount = total_with_interest / loan.total_installments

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

    @action(detail=True, methods=['post'])
    def reject_loan(self, request, pk=None):
        """Reject a pending loan request"""
        try:
            loan = get_object_or_404(
                self.get_queryset(request).filter(status='PENDING'), 
                pk=pk
            )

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
                
                # Set reviewer info
                try:
                    if hasattr(request.user, 'employee_profile') and request.user.employee_profile:
                        reviewer = request.user.employee_profile
                    else:
                        reviewer = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
                except EmployeeBasicInformation.DoesNotExist:
                    reviewer = None
                
                # Update remarks with rejection reason
                current_remarks = loan.remarks or ""
                timestamp = timezone.now().strftime("%Y-%m-%d %H:%M")
                reviewer_name = reviewer.employee_first_name if reviewer else "Reviewer"
                rejection_note = f"[{timestamp}] Rejected by {reviewer_name}: {rejection_reason}"
                
                if current_remarks:
                    loan.remarks = f"{current_remarks}\n\n{rejection_note}"
                else:
                    loan.remarks = rejection_note
                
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

    @action(detail=True, methods=['post'])
    def activate_loan(self, request, pk=None):
        """Activate an approved loan"""
        try:
            loan = get_object_or_404(
                self.get_queryset(request).filter(status='APPROVED'), 
                pk=pk
            )

            # Get old data for change tracking
            old_data = EmployeeLoanSerializer(loan).data

            with transaction.atomic():
                loan.status = 'ACTIVE'
                
                # Add activation note to remarks
                current_remarks = loan.remarks or ""
                timestamp = timezone.now().strftime("%Y-%m-%d %H:%M")
                
                try:
                    if hasattr(request.user, 'employee_profile') and request.user.employee_profile:
                        activator = request.user.employee_profile.employee_first_name
                    else:
                        activator = request.user.username
                except:
                    activator = "System"
                
                activation_note = f"[{timestamp}] Loan activated by {activator}"
                
                if current_remarks:
                    loan.remarks = f"{current_remarks}\n\n{activation_note}"
                else:
                    loan.remarks = activation_note
                
                loan.save()

                # Get new data
                new_data = EmployeeLoanSerializer(loan).data
                changes = self._get_changes(old_data, new_data)

                # Log the activation action
                self.log_action(
                    request=request,
                    action='ACTIVATE',
                    model_name='EmployeeLoan',
                    record_id=pk,
                    changes=changes
                )

                return Response({
                    'message': 'Loan activated successfully',
                    'loan': new_data
                })
        except EmployeeLoan.DoesNotExist:
            return Response(
                {"error": "Approved loan not found"},
                status=status.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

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

            loans = self.get_queryset(request).filter(id__in=loan_ids, status='PENDING')
            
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
                        try:
                            if hasattr(request.user, 'employee_profile') and request.user.employee_profile:
                                loan.approved_by = request.user.employee_profile
                            else:
                                employee = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
                                loan.approved_by = employee
                        except EmployeeBasicInformation.DoesNotExist:
                            pass
                        
                        loan.approved_at = timezone.now()
                        
                        # Update remarks
                        current_remarks = loan.remarks or ""
                        timestamp = timezone.now().strftime("%Y-%m-%d %H:%M")
                        approver_name = loan.approved_by.employee_first_name if loan.approved_by else "Reviewer"
                        new_remark = f"[{timestamp}] Bulk approved by {approver_name}: {remarks}"
                        
                        if current_remarks:
                            loan.remarks = f"{current_remarks}\n\n{new_remark}"
                        else:
                            loan.remarks = new_remark
                        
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

            loans = self.get_queryset(request).filter(id__in=loan_ids, status='PENDING')
            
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
                        
                        # Update remarks
                        current_remarks = loan.remarks or ""
                        timestamp = timezone.now().strftime("%Y-%m-%d %H:%M")
                        
                        try:
                            if hasattr(request.user, 'employee_profile') and request.user.employee_profile:
                                reviewer_name = request.user.employee_profile.employee_first_name
                            else:
                                reviewer_name = request.user.username
                        except:
                            reviewer_name = "Reviewer"
                        
                        rejection_note = f"[{timestamp}] Bulk rejected by {reviewer_name}: {rejection_reason}"
                        
                        if current_remarks:
                            loan.remarks = f"{current_remarks}\n\n{rejection_note}"
                        else:
                            loan.remarks = rejection_note
                        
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

    @action(detail=False, methods=['get'])
    def review_dashboard(self, request):
        """Get dashboard data for loan reviews"""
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
                'active_loans': queryset.filter(status='ACTIVE').count(),
                'total_loan_amount': queryset.aggregate(
                    total=Sum('loan_amount'))['total'] or Decimal('0'),
                'total_outstanding': queryset.filter(
                    status__in=['APPROVED', 'ACTIVE']
                ).aggregate(
                    total=Sum('remaining_balance'))['total'] or Decimal('0'),
            }
            
            # Get recent activities
            recent_activities = queryset.filter(
                status__in=['APPROVED', 'REJECTED', 'ACTIVE'],
                updated_at__gte=timezone.now() - timezone.timedelta(days=7)
            ).order_by('-updated_at')[:10]
            
            activities_serializer = EmployeeLoanSerializer(recent_activities, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeLoan',
                record_id='review_dashboard'
            )

            return Response({
                'stats': stats,
                'recent_activities': activities_serializer.data
            })
            
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'])
    def loan_summary(self, request):
        """Get loan summary statistics for reviewer scope"""
        try:
            queryset = self.get_queryset(request)
            
            summary_data = {
                'total_loans': queryset.count(),
                'pending_loans': queryset.filter(status='PENDING').count(),
                'approved_loans': queryset.filter(status='APPROVED').count(),
                'active_loans': queryset.filter(status='ACTIVE').count(),
                'completed_loans': queryset.filter(status='COMPLETED').count(),
                'rejected_loans': queryset.filter(status='REJECTED').count(),
                'total_loan_amount': queryset.aggregate(
                    total=Sum('loan_amount'))['total'] or Decimal('0'),
                'total_outstanding': queryset.filter(
                    status__in=['APPROVED', 'ACTIVE']
                ).aggregate(
                    total=Sum('remaining_balance'))['total'] or Decimal('0'),
                'total_paid': queryset.aggregate(
                    total=Sum('total_paid'))['total'] or Decimal('0'),
            }

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeLoan',
                record_id='summary'
            )

            return Response(summary_data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
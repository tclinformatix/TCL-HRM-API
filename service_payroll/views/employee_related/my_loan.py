
from django.db import transaction
from django.db.models import Sum, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from decimal import Decimal

from service_payroll.audit_utils import AuditLogMixin
from service_payroll.serializers import *
from system_manager.utils import PrivateUserData


class MyLoanViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing employee loans with employee functionality.
    """
    permission_classes = [IsAuthenticated]

    def get_employee_queryset(self, request):
        """Get loans for the current employee only"""
        try:
            employee_username = request.user.username
            employee = EmployeeBasicInformation.objects.get(employee_id=employee_username)
            return EmployeeLoan.objects.filter(employee=employee).select_related('loan_type', 'approved_by')
        except AttributeError:
            # If user doesn't have employee profile, return empty queryset
            if request.user.is_superuser:
                return EmployeeLoan.objects.all()
            else:
                return EmployeeLoan.objects.none()
        
    @action(detail=False, methods=['GET'])
    def my_loans(self, request):
        """Fetch loans for the current employee"""
        try:
            queryset = self.get_employee_queryset(request)
            serializer = EmployeeLoanSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeLoan',
                record_id='my_loans'
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        
    @action(detail=False, methods=['GET'])
    def my_pending_requests(self, request):
        """Fetch pending loan requests for the current employee"""
        try:
            queryset = self.get_employee_queryset(request).filter(status='PENDING')
            serializer = EmployeeLoanSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeLoan',
                record_id='my_pending_requests'
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        
    @action(detail=False, methods=['POST'])
    def request_loan(self, request):

        try:
            employee_username = request.user.username
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=employee_username)
            except:
                return Response({'error':"No employee found with this Employee ID"},status=status.HTTP_400_BAD_REQUEST)

            request_data = request.data.copy()
            request_data['employee'] = employee.employee_id
            request_data['status'] = 'PENDING' 
            
            # Validate that employee doesn't have too many pending requests
            pending_count = EmployeeLoan.objects.filter(
                employee=employee, 
                status='PENDING'
            ).count()
            
            if pending_count >= 3:  # Configurable limit
                return Response(
                    {"error": "You cannot have more than 3 pending loan requests"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Check if employee has active loans of the same type
            loan_type_id = request_data.get('loan_type')
            if loan_type_id:
                existing_active = EmployeeLoan.objects.filter(
                    employee=employee,
                    loan_type_id=loan_type_id,
                    status__in=['APPROVED', 'ACTIVE']
                ).exists()
                
                if existing_active:
                    return Response(
                        {"error": "You already have an active loan of this type"},
                        status=status.HTTP_400_BAD_REQUEST
                    )

            serializer = EmployeeLoanSerializer(data=request_data)

            if serializer.is_valid():
                with transaction.atomic():
                    loan = serializer.save()

                    # Log the create action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='EmployeeLoan',
                        record_id=str(loan.id),
                        changes=serializer.data
                    )

                    return Response(serializer.data, status=status.HTTP_201_CREATED)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
            
        except AttributeError:
            return Response(
                {"error": "User does not have an employee profile"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @action(detail=True, methods=['PUT'])
    def update_loan_request(self, request, pk=None):
        try:
            employee_username = request.user.username
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=employee_username)
            except:
                return Response({'error':"No employee found with this Employee ID"},status=status.HTTP_400_BAD_REQUEST)
            
            loan = get_object_or_404(
                EmployeeLoan, 
                pk=pk, 
                employee=employee, 
                status='PENDING'
            )

            # Get old data for change tracking
            old_data = EmployeeLoanSerializer(loan).data

            # Ensure employee cannot change certain fields
            restricted_fields = ['employee', 'status', 'approved_by', 'approved_at']
            request_data = request.data.copy()
            for field in restricted_fields:
                if field in request_data:
                    del request_data[field]

            serializer = EmployeeLoanSerializer(loan, data=request_data, partial=True)
            if serializer.is_valid():
                with transaction.atomic():
                    serializer.save()

                    # Get new data and compare for changes
                    new_data = serializer.data
                    changes = self._get_changes(old_data, new_data)

                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='EmployeeLoan',
                        record_id=pk,
                        changes=changes
                    )

                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
            
        except AttributeError:
            return Response(
                {"error": "User does not have an employee profile"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except EmployeeLoan.DoesNotExist:
            return Response(
                {"error": "Loan request not found or cannot be modified"},
                status=status.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        
    @action(detail=True, methods=['DELETE'])
    def cancel_loan_request(self, request, pk=None):

        try:
            employee_username = request.user.username
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=employee_username)
            except:
                return Response({'error':"No employee found with this Employee ID"},status=status.HTTP_400_BAD_REQUEST)
            loan = get_object_or_404(
                EmployeeLoan, 
                pk=pk, 
                employee=employee, 
                status='PENDING'
            )

            # Get data for logging before deleting
            loan_data = EmployeeLoanSerializer(loan).data

            with transaction.atomic():
                loan.delete()

                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='EmployeeLoan',
                    record_id=pk,
                    changes=loan_data
                )

                return Response(
                    {"message": "Loan request cancelled successfully"},
                    status=status.HTTP_204_NO_CONTENT
                )
                
        except AttributeError:
            return Response(
                {"error": "User does not have an employee profile"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except EmployeeLoan.DoesNotExist:
            return Response(
                {"error": "Loan request not found or cannot be cancelled"},
                status=status.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

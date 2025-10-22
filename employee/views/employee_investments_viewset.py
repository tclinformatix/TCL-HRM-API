from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from service_leave_management.audit_utils import AuditLogMixin
from employee.models import EmployeeBasicInformation, EmployeeInvestments, InvestmentSignatoryLayer,InvestmentSignatoryApproval
from system_manager.utils import PrivateUserData
from employee.serializers import EmployeeInvestmentsSerializer
from django.db import transaction
from notification.utils.service import notification_service
from manage_permissions.manage_permission_decorators import require_permission


class EmployeeInvestmentsViewSet(AuditLogMixin, viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    
    def get_queryset(self, request):
        companies, locations = PrivateUserData._get_user_company_and_location(request)
        return EmployeeInvestments.objects.filter(employee__employee_company__in=companies).order_by('-declaration_date')
    
    @require_permission(['employee-investment'],['view'])
    @action(detail=False, methods=['get'])
    def get_my_investments(self, request):
        """Fetch investments for the current logged-in employee"""
        try:
            
            user = request.user
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=user.username)
            except EmployeeBasicInformation.DoesNotExist:
                employee = None
            if not employee:
                return Response(
                    {'error': 'Employee profile not found for current user'}, 
                    status=status.HTTP_404_NOT_FOUND
                )
            
            queryset = EmployeeInvestments.objects.filter(
                employee=employee
            ).order_by('-declaration_date')
            
            serializer = EmployeeInvestmentsSerializer(
                queryset,
                many=True,
                context={'request': request}
            )
            
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeInvestments',
                record_id=f'my_investments_{employee.employee_id}'
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['employee-investment'],['admin'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        queryset = self.get_queryset(request)

        user = request.user
        try:
            employee = EmployeeBasicInformation.objects.get(employee_id=user.username)
        except EmployeeBasicInformation.DoesNotExist:
            employee = None
        
        if not user.is_superuser:
            queryset = queryset.filter(employee=employee)

        serializer = EmployeeInvestmentsSerializer(queryset, many=True,context={'request': request})

        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeInvestments',
            record_id='all'
        )

        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_investment(self, request, pk=None):
        try:
            investment = get_object_or_404(EmployeeInvestments,pk=pk)
            
            serializer = EmployeeInvestmentsSerializer(investment,context={'request': request})
            
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeInvestments',
                record_id=pk
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['employee-investment'],['create'])
    @action(detail=False, methods=['post'])
    def create_employee_investment(self, request):
        try:
            employee_id = request.data.get('employee_id')
            if not employee_id:
                return Response(
                    {'error': 'Employee ID is required'}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            companies, locations = PrivateUserData._get_user_company_and_location(request)
            try:
                employee = EmployeeBasicInformation.objects.get(
                    employee_id=employee_id,
                    employee_company__in=companies
                )
            except EmployeeBasicInformation.DoesNotExist:
                return Response(
                    {'error': 'Employee not found or not authorized'}, 
                    status=status.HTTP_404_NOT_FOUND
                )
            
            signatory_layers = InvestmentSignatoryLayer.objects.filter(
                company=employee.employee_company
            ).order_by('signatory_layer')
            
            if not signatory_layers.exists():
                return Response(
                    {'error': "No Investment signatory records found."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Prepare data for serializer
            investment_data = request.data.copy()
            investment_data['employee'] = employee.employee_id
            
            serializer = EmployeeInvestmentsSerializer(data=investment_data, context={'request': request})
            
            if serializer.is_valid():
                investment = serializer.save()

                with transaction.atomic():
                    for layer in signatory_layers:
                        investment_approval_layer = InvestmentSignatoryApproval.objects.create(
                            investment=investment,
                            signatory_layer=layer
                        )
                        investment_approval_layer.approval_status = 'Pending'
                        investment_approval_layer.save()
                            
                        # Notify all people in lowest layer
                        if layer._get_lowest_layer() == layer:
                            link = notification_service.generate_link(f'investment/investment-approval?id={investment_approval_layer.pk}')
                            
                            people_in_current_signatory_layer = layer.signatory_employee.all()
                            for people in people_in_current_signatory_layer:
                                title = f"Investment Approval Required - Employee: {investment.employee.employee_full_name()}"
                                notification = notification_service.create_notification(
                                    title=title,
                                    link=link,
                                    description=f"Investment Approval required for employee {investment.employee.employee_full_name()} for investment type - {investment.investment_type}",
                                    company=investment.employee.employee_company
                                )
                                notification_service.send_to_user(notification, people.employee_id)

                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='EmployeeInvestments',
                        record_id=investment.pk
                    )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
            else:
                return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['employee-investment'],['update'])
    @action(detail=True, methods=['put'])
    def update_employee_investment(self, request, pk=None):
        """Update employee investment"""
        try:
            companies, locations = PrivateUserData._get_user_company_and_location(request)
            investment = get_object_or_404(EmployeeInvestments,pk=pk)

            if InvestmentSignatoryApproval.objects.filter(investment=investment,approval_status__in=['Approved','Rejected']).exists():
                return Response({'error':'Cannot edit as already approved/rejected by signatory layers'},status=status.HTTP_400_BAD_REQUEST)
            
            # If employee_id is being changed, validate the new employee
            employee_id = request.data.get('employee_id')
            if employee_id and employee_id != investment.employee.employee_id:
                try:
                    new_employee = EmployeeBasicInformation.objects.get(
                        employee_id=employee_id,
                        employee_company__in=companies
                    )
                    request.data['employee'] = new_employee.id
                except EmployeeBasicInformation.DoesNotExist:
                    return Response(
                        {'error': 'New employee not found or not authorized'}, 
                        status=status.HTTP_404_NOT_FOUND
                    )
            else:
                request.data['employee'] = investment.employee.employee_id
            
            serializer = EmployeeInvestmentsSerializer(investment,data=request.data,partial=True,context={'request': request})
            
            if serializer.is_valid():
                updated_investment = serializer.save()
                
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='EmployeeInvestments',
                    record_id=updated_investment.pk
                )
                
                return Response(serializer.data, status=status.HTTP_200_OK)
            else:
                return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['employee-investment'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_employee_investment(self, request, pk=None):
        """Delete employee investment"""
        try:
            investment = get_object_or_404(EmployeeInvestments,pk=pk)
            
            # Check if investment can be deleted (business rule)
            if investment.declaration_status in ['Approved','Rejected']:
                return Response(
                    {'error': 'Cannot delete approved/rejected investments'}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            self.log_action(
                request=request,
                action='DELETE',
                model_name='EmployeeInvestments',
                record_id=investment.pk
            )
            
            investment.delete()
            
            return Response(
                {"message": "Employee investment deleted successfully"}, 
                status=status.HTTP_200_OK
            )
        
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
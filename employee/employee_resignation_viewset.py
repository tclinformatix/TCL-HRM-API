from .models import *
from .serializers import *
from business_company.models import CompanyDepartment,CompanyLocation
from rest_framework import viewsets,status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated,AllowAny
from .audit_utils import AuditLogMixin
from rest_framework.response import Response
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.db import transaction
from django.utils import timezone
from system_manager.utils import PrivateUserData
from notification.utils.service import notification_service
from .celery_beat import setup_employee_termination_schedule, disable_employee_termination_schedule
from manage_permissions.manage_permission_decorators import require_permission


class EmployeeResignationViewset(AuditLogMixin, viewsets.ViewSet):
    """
    CRUD operation for employee resignation viewset
    """
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return EmployeeResignation.objects.all()
    
    def get_serializer(self, *args, **kwargs):
        return EmployeeResignationSerializer(*args, **kwargs)
    
    def get_current_employee(self, request):
        """
        Get the current employee based on the logged-in user
        Assumes username = employee_id
        """
        try:
            from .models import EmployeeBasicInformation
            # Assuming username corresponds to employee_id
            employee = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
            return employee
        except EmployeeBasicInformation.DoesNotExist:
            return None
    
    @require_permission(['employee-resignation'],['create'])
    @action(detail=False, methods=['post'], url_path='create')
    def create_resignation_request(self, request):
        """Creates a new resignation request with notifications to signatory layers"""
        try:
            data = request.data.copy()
            
            # Get the current employee
            employee = self.get_current_employee(request)
            if not employee:
                return Response({
                    'success': False,
                    'message': f'Employee record not found for user {request.user.username}'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            # Set the employee for the resignation
            data['employee'] = employee.employee_id
            
            serializer = EmployeeResignationSerializer(data=data)
            
            if serializer.is_valid():
                try:
                    with transaction.atomic():
                        resignation = serializer.save()
                        
                        # Create approval records for signatory layers
                        signatory_layers = TerminationSignatoryLayer.objects.all().order_by('signatory_layer')
                        
                        for layer in signatory_layers:
                            approval_type = 'hr' if layer.is_hr else 'management'
                            
                            TerminationApproval.objects.create(
                                employee_resignation=resignation,
                                approval_type=approval_type,
                                approval_status='pending',
                                is_required=True,
                                sequence_order=layer.signatory_layer
                            )
                        
                        # Send confirmation notification to employee
                        link = notification_service.generate_link('employees/employee-resignation')
                        
                        employee_title = "Resignation Request Submitted"
                        employee_notification = notification_service.create_notification(
                            title=employee_title,
                            description=f"Your resignation request has been submitted successfully and is pending approval. Reason: {resignation.get_resignation_reason_display()}.",
                            link=link,
                            company=employee.employee_company  
                        )
                        notification_service.send_to_user(employee_notification, employee.employee_id)
                        
                        first_layer = signatory_layers.order_by('signatory_layer').first()
                        if first_layer:
                            # Create notification for first signatory layer only
                            if first_layer.is_hr:
                                signatory_title = "Employee Resignation Request - HR Approval"
                                signatory_description = f"Resignation request from {employee.employee_id} ({employee.employee_first_name} {employee.employee_last_name}) requires HR approval. Reason: {resignation.get_resignation_reason_display()}, Notice Period: {resignation.standard_notice_period_days} days."
                                
                            elif first_layer.is_management:
                                signatory_title = "Employee Resignation Request - Management Approval"
                                signatory_description = f"Resignation request from {employee.employee_id} ({employee.employee_first_name} {employee.employee_last_name}) requires management approval at layer {first_layer.signatory_layer}. Reason: {resignation.get_resignation_reason_display()}."
                                
                            else:
                                signatory_title = "Employee Resignation Request for Approval"
                                signatory_description = f"Resignation request from {employee.employee_id} ({employee.employee_first_name} {employee.employee_last_name}) requires approval at signatory layer {first_layer.signatory_layer}."
                            
                            link = notification_service.generate_link('employees/termination-approval')
                            
                            signatory_notification = notification_service.create_notification(
                                title=signatory_title,
                                link=link,
                                description=signatory_description,
                                company=employee.employee_company
                            )
                            
                            # Send notification to first layer signatory
                            if first_layer.signatory:
                                notification_service.send_to_user(signatory_notification, first_layer.signatory.employee_id)
                            elif first_layer.signatory_department:
                                department_employees = first_layer.signatory_department.employees.all()
                                for dept_employee in department_employees:
                                    notification_service.send_to_user(signatory_notification, dept_employee.employee_id)
                        
                        # Log the action
                        self.log_action(
                            request,
                            'CREATE',
                            'EmployeeResignation',
                            resignation.id,
                            request.data
                        )
                        
                        return Response({
                            'success': True,
                            'message': 'Resignation request created successfully and notifications sent to approvers',
                            'data': EmployeeResignationSerializer(resignation).data
                        }, status=status.HTTP_201_CREATED)
                        
                except ValidationError as e:
                    return Response({
                        'success': False,
                        'message': f'Validation error: {str(e)}'
                    }, status=status.HTTP_400_BAD_REQUEST)
            
            else:
                return Response({
                    'success': False,
                    'message': 'Validation failed',
                    'errors': serializer.errors
                }, status=status.HTTP_400_BAD_REQUEST)
                
        except Exception as e:
            return Response({
                'success': False,
                'message': f'An error occurred: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_permission(['employee-resignation'],['update'])
    @action(detail=True, methods=['patch'], url_path='update')
    def update_resignation_request(self, request, pk=None):
        """Updates an existing resignation request"""
        try:
            try:
                resignation = EmployeeResignation.objects.get(pk=pk)
            except EmployeeResignation.DoesNotExist:
                return Response({
                    'success': False,
                    'message': 'Resignation request not found'
                }, status=status.HTTP_404_NOT_FOUND)
            
            # Check if this resignation belongs to the current user
            current_employee = self.get_current_employee(request)
            if not current_employee or resignation.employee.employee_id != current_employee.employee_id:
                return Response({
                    'success': False,
                    'message': 'You do not have permission to update this resignation request'
                }, status=status.HTTP_403_FORBIDDEN)
            
            if resignation.status in ['completed', 'cancelled', 'approved']:
                return Response({
                    'success': False,
                    'message': f'Cannot update resignation in {resignation.status} status'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            serializer = EmployeeResignationSerializer(
                resignation, 
                data=request.data, 
                partial=True
            )
            
            if serializer.is_valid():
                updated_resignation = serializer.save()
                
                self.log_action(
                    request,
                    'UPDATE',
                    'EmployeeResignation',
                    resignation.id,
                    request.data
                )
                
                return Response({
                    'success': True,
                    'message': 'Resignation request updated successfully',
                    'data': EmployeeResignationSerializer(updated_resignation).data
                }, status=status.HTTP_200_OK)
            
            else:
                return Response({
                    'success': False,
                    'message': 'Validation failed',
                    'errors': serializer.errors
                }, status=status.HTTP_400_BAD_REQUEST)
                
        except Exception as e:
            return Response({
                'success': False,
                'message': f'An error occurred: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['employee-resignation'],['delete'])
    @action(detail=True, methods=['delete'], url_path='delete')
    def delete_resignation_request(self, request, pk=None):
        """Deletes/Cancels an existing resignation request"""
        try:
            try:
                resignation = EmployeeResignation.objects.get(pk=pk)
            except EmployeeResignation.DoesNotExist:
                return Response({
                    'success': False,
                    'message': 'Resignation request not found'
                }, status=status.HTTP_404_NOT_FOUND)
            
            # Check if this resignation belongs to the current user
            current_employee = self.get_current_employee(request)
            if not current_employee or resignation.employee.employee_id != current_employee.employee_id:
                return Response({
                    'success': False,
                    'message': 'You do not have permission to delete this resignation request'
                }, status=status.HTTP_403_FORBIDDEN)
            
            if resignation.status in ['completed']:
                return Response({
                    'success': False,
                    'message': f'Cannot delete resignation in {resignation.status} status'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            if resignation.status in ['initiated', 'pending_approval']:
                resignation.status = 'cancelled'
                resignation.save()
                
                self.log_action(
                    request,
                    'DELETE',
                    'EmployeeResignation',
                    resignation.id,
                    request.data,
                )
                
                return Response({
                    'success': True,
                    'message': 'Resignation request cancelled successfully'
                }, status=status.HTTP_200_OK)
            
            elif resignation.status in ['rejected', 'cancelled']:
                disable_employee_termination_schedule(resignation, 'resignation')
                self.log_action(
                    request,
                    'DELETE',
                    'EmployeeResignation',
                    resignation.id,
                    request.data
                )
                
                resignation.delete()
                
                return Response({
                    'success': True,
                    'message': 'Resignation request deleted successfully'
                }, status=status.HTTP_204_NO_CONTENT)
            
            else:
                return Response({
                    'success': False,
                    'message': f'Cannot delete resignation in {resignation.status} status. Please contact administrator.'
                }, status=status.HTTP_400_BAD_REQUEST)
                
        except Exception as e:
            return Response({
                'success': False,
                'message': f'An error occurred: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['employee-resignation'],['view'])
    @action(detail=True, methods=['get'], url_path='detail')
    def fetch_individual_resignation_request(self, request, pk=None):
        """Fetches a single resignation request by ID"""
        try:
            try:
                resignation = EmployeeResignation.objects.select_related('employee').get(pk=pk)
            except EmployeeResignation.DoesNotExist:
                return Response({
                    'success': False,
                    'message': 'Resignation request not found'
                }, status=status.HTTP_404_NOT_FOUND)
            
            # Check if this resignation belongs to the current user
            current_employee = self.get_current_employee(request)
            if not current_employee or resignation.employee.employee_id != current_employee.employee_id:
                return Response({
                    'success': False,
                    'message': 'You do not have permission to view this resignation request'
                }, status=status.HTTP_403_FORBIDDEN)
            
            serializer = EmployeeResignationSerializer(resignation)
            
            self.log_action(
                request,
                'VIEW',
                'EmployeeResignation',
                resignation.id,
                request.data
            )
            
            return Response({
                'success': True,
                'message': 'Resignation request retrieved successfully',
                'data': serializer.data
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response({
                'success': False,
                'message': f'An error occurred: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['employee-resignation'],['view'])
    @action(detail=False, methods=['get'], url_path='all-resignation-requests')
    def fetch_all_resignation_requests(self, request):
        """Fetches current user's resignation requests with filtering"""
        try:
            # Get current employee
            current_employee = self.get_current_employee(request)
            if not current_employee:
                return Response({
                    'success': False,
                    'message': f'Employee record not found for user {request.user.username}'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            # Get base queryset filtered by current user's employee
            queryset = EmployeeResignation.objects.select_related('employee').filter(
                employee=current_employee
            )
            
            # Apply additional filters based on query parameters
            status_filter = request.query_params.get('status')
            if status_filter:
                queryset = queryset.filter(status=status_filter)
            
            resignation_reason = request.query_params.get('resignation_reason')
            if resignation_reason:
                queryset = queryset.filter(resignation_reason=resignation_reason)
            
            # Ordering
            ordering = request.query_params.get('ordering', '-created_at')
            queryset = queryset.order_by(ordering)
            
            serializer = EmployeeResignationSerializer(queryset, many=True)
            
            self.log_action(
                request,
                'LIST',
                'EmployeeResignation',
                None,
                {'total_count': queryset.count()}
            )
            
            return Response({
                'success': True,
                'message': 'Resignation requests retrieved successfully',
                'data': serializer.data,
                'total_count': queryset.count()
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response({
                'success': False,
                'message': f'An error occurred: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class CompanyTerminationViewset(AuditLogMixin, viewsets.ViewSet):
    """Company Termination Viewset"""
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return CompanyTermination.objects.filter(employee__employee_company__in=companies,employee__employee_working_location__in=locations)
    
    def get_serializer(self, *args, **kwargs):
        return CompanyTerminationSerializer(*args, **kwargs)
    
    @require_permission(['company-termination'],['create'])
    @action(detail=False, methods=['post'], url_path='create-company-resignation-request')
    def create_company_resignation_request(self, request):
        """Creates a new company termination request with notifications to signatory layers"""
        try:
            data = request.data.copy()
            
            # Validate required fields
            if 'employee' not in data:
                return Response({
                    'success': False,
                    'message': 'Employee ID is required'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            if 'termination_type' not in data:
                return Response({
                    'success': False,
                    'message': 'Termination type is required'
                }, status=status.HTTP_400_BAD_REQUEST)
                
            if 'termination_reason' not in data:
                return Response({
                    'success': False,
                    'message': 'Termination reason is required'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            # Verify employee exists
            try:
                from .models import EmployeeBasicInformation
                employee = EmployeeBasicInformation.objects.get(employee_id=data['employee'])
            except EmployeeBasicInformation.DoesNotExist:
                return Response({
                    'success': False,
                    'message': f'Employee with ID {data["employee"]} not found'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            # Set the user who initiated the termination
            data['initiated_by_user'] = request.user.id
            
            # Set default values if not provided
            if 'status' not in data:
                data['status'] = 'initiated'
                
            if 'initiated_by' not in data:
                data['initiated_by'] = 'hr_department'  # Default to HR
            
            serializer = CompanyTerminationSerializer(data=data)

            if serializer.is_valid():
                try:
                    with transaction.atomic():
                        termination = serializer.save()
                        
                        # Create approval records for signatory layers
                        signatory_layers = TerminationSignatoryLayer.objects.all().order_by('signatory_layer')
                        
                        for layer in signatory_layers:
                            approval_type = 'hr' if layer.is_hr else 'management'
                            
                            TerminationApproval.objects.create(
                                company_termination=termination,
                                approval_type=approval_type,
                                approval_status='pending',
                                is_required=True,
                                sequence_order=layer.signatory_layer
                            )
                        
                        first_layer = signatory_layers.order_by('signatory_layer').first()
                        if first_layer:
                            # Create notification for first signatory layer only
                            if first_layer.is_hr:
                                signatory_title = "Company Termination Request - HR Approval Required"
                                signatory_description = f"Company termination request for {employee.employee_id} ({employee.employee_first_name} {employee.employee_last_name}) requires HR approval. Type: {termination.get_termination_type_display()}, Reason: {termination.get_termination_reason_display()}."
                                
                            elif first_layer.is_management:
                                signatory_title = "Company Termination Request - Management Approval Required"
                                signatory_description = f"Company termination request for {employee.employee_id} ({employee.employee_first_name} {employee.employee_last_name}) requires management approval at layer {first_layer.signatory_layer}. Type: {termination.get_termination_type_display()}."
                                
                            else:
                                signatory_title = "Company Termination Request - Approval Required"
                                signatory_description = f"Company termination request for {employee.employee_id} ({employee.employee_first_name} {employee.employee_last_name}) requires approval at signatory layer {first_layer.signatory_layer}."
                            
                            link = notification_service.generate_link('employees/termination-approval')
                            
                            signatory_notification = notification_service.create_notification(
                                title=signatory_title,
                                link=link,
                                description=signatory_description,
                                company=employee.employee_company
                            )
                            
                            # Send notification to first layer signatory
                            if first_layer.signatory:
                                notification_service.send_to_user(signatory_notification, first_layer.signatory.employee_id)
                            elif first_layer.signatory_department:
                                department_employees = first_layer.signatory_department.employees.all()
                                for dept_employee in department_employees:
                                    notification_service.send_to_user(signatory_notification, dept_employee.employee_id)

                        # Log the action
                        self.log_action(
                            request,
                            'CREATE',
                            'CompanyTermination',
                            termination.id,
                            request.data
                        )

                        return Response({
                            'success': True,
                            'message': 'Company termination request created successfully and notifications sent to approvers',
                            'data': CompanyTerminationSerializer(termination).data
                        }, status=status.HTTP_201_CREATED)
                        
                except ValidationError as e:
                    return Response({
                        'success': False,
                        'message': f'Validation error: {str(e)}'
                    }, status=status.HTTP_400_BAD_REQUEST)
                    
            else:
                return Response({
                    'success': False,
                    'message': 'Validation failed',
                    'errors': serializer.errors
                }, status=status.HTTP_400_BAD_REQUEST)
                
        except Exception as e:
            return Response({
                'success': False,
                'message': f'An error occurred: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_permission(['company-termination'],['update'])
    @action(detail=True, methods=['patch'], url_path='update-company-resignation-request')
    def update_company_resignation_request(self, request, pk=None):
        """Updates an existing company termination request"""
        try:
            try:
                termination = CompanyTermination.objects.get(pk=pk)
            except CompanyTermination.DoesNotExist:
                return Response({
                    'success': False,
                    'message': 'Company termination request not found'
                }, status=status.HTTP_404_NOT_FOUND)

            # Check if termination is still modifiable
            if termination.status not in ['initiated', 'pending_approval']:
                return Response({
                    'success': False,
                    'message': f'Cannot modify termination in {termination.status} status'
                }, status=status.HTTP_400_BAD_REQUEST)

            # Preserve old data for audit logging
            old_data = self.get_serializer(termination).data    

            serializer = CompanyTerminationSerializer(termination, data=request.data, partial=True)
            if serializer.is_valid():
                updated_termination = serializer.save()

                # # Compare changes
                # changes = {
                #     'old_data': old_data,
                #     'new_data': request.data
                # }
                # Audit log
                self.log_action(
                    request,
                    'UPDATE',
                    'CompanyTermination',
                    pk,
                )
                return Response({
                    'success': True,
                    'message': 'Company termination request updated successfully',
                    'data': CompanyTerminationSerializer(updated_termination).data
                }, status=status.HTTP_200_OK)
            else:
                return Response({
                    'success': False,
                    'message': 'Validation failed',
                    'errors': serializer.errors
                }, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({
                'success': False,
                'message': f'An error occurred: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['get'], url_path='fetch-individual-resignation-request')
    def fetch_individual_company_resignation_request(self, request, pk=None):
        """Fetches a single company termination request by ID"""
        try:
            try:
                termination = CompanyTermination.objects.select_related('employee', 'initiated_by_user').get(pk=pk)
            except CompanyTermination.DoesNotExist:
                return Response({
                    'success': False,
                    'message': 'Company termination request not found'
                }, status=status.HTTP_404_NOT_FOUND)
            
            serializer = CompanyTerminationSerializer(termination)
            
            self.log_action(
                request,
                'VIEW',
                'CompanyTermination',
                termination.id,
                request.data
            )
            
            return Response({
                'success': True,
                'message': 'Company termination request retrieved successfully',
                'data': serializer.data
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response({
                'success': False,
                'message': f'An error occurred: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_permission(['company-termination'],['view'])
    @action(detail=False, methods=['get'], url_path='fetch-all-company-resignation-requests')
    def fetch_all_company_resignation_requests(self, request):
        """Fetches company termination requests with filtering"""
        try:
            companies,locations = PrivateUserData._get_user_company_and_location(request)
            queryset = CompanyTermination.objects.filter(employee__employee_company__in=companies,employee__employee_working_location__in=locations).select_related('employee', 'initiated_by_user').all()

            # Apply filters
            status_filter = request.query_params.get('status')
            if status_filter:
                queryset = queryset.filter(status=status_filter)

            employee_id = request.query_params.get('employee_id')
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)

            termination_reason = request.query_params.get('termination_reason')
            if termination_reason:
                queryset = queryset.filter(termination_reason=termination_reason)

            initiated_by = request.query_params.get('initiated_by')
            if initiated_by:
                queryset = queryset.filter(initiated_by=initiated_by)

            # Date range filter
            from_date = request.query_params.get('from_date')
            to_date = request.query_params.get('to_date')
            if from_date:
                queryset = queryset.filter(initiation_date__gte=from_date)
            if to_date:
                queryset = queryset.filter(initiation_date__lte=to_date)

            # Search
            search = request.query_params.get('search')
            if search:
                queryset = queryset.filter(
                    Q(employee__employee_first_name__icontains=search) |
                    Q(employee__employee_last_name__icontains=search) |
                    Q(employee__employee_id__icontains=search)
                )

            # Ordering
            ordering = request.query_params.get('ordering', '-created_at')
            queryset = queryset.order_by(ordering)

            # Pagination
            page_size = int(request.query_params.get('page_size', 50))
            page = int(request.query_params.get('page', 1))

            total_count = queryset.count()
            if page_size > 0:
                start = (page - 1) * page_size
                end = start + page_size
                paginated_queryset = queryset[start:end]
            else:
                paginated_queryset = queryset

            serializer = CompanyTerminationSerializer(paginated_queryset, many=True)

            # Pagination flags
            has_next = (page * page_size) < total_count
            has_previous = page > 1

            self.log_action(
                request,
                'LIST',
                'CompanyTermination',
                None,
                {
                    'filters': request.query_params.dict(),
                    'total_count': total_count
                }
            )

            return Response({
                'success': True,
                'message': 'Company termination requests retrieved successfully',
                'data': serializer.data,
                'pagination': {
                    'current_page': page,
                    'page_size': page_size,
                    'total_count': total_count,
                    'total_pages': (total_count + page_size - 1) // page_size,
                    'has_next': has_next,
                    'has_previous': has_previous
                }
            }, status=status.HTTP_200_OK)

        except Exception as e:
            return Response({
                'success': False,
                'message': f'An error occurred: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['company-termination'],['delete'])
    @action(detail=True, methods=['delete'], url_path='delete-company-resignation-request')
    def delete_company_resignation_request(self, request, pk=None):
        """Deletes an existing company termination request"""
        try:
            try:
                termination = CompanyTermination.objects.get(pk=pk)
            except CompanyTermination.DoesNotExist:
                return Response({
                    'success': False,
                    'message': 'Company termination request not found'
                }, status=status.HTTP_404_NOT_FOUND)

            # Check if termination is still deletable
            if termination.status not in ['initiated', 'pending_approval']:
                return Response({
                    'success': False,
                    'message': f'Cannot delete termination in {termination.status} status'
                }, status=status.HTTP_400_BAD_REQUEST)

            # Store data for audit logging before deletion
            termination_data = {
                'id': termination.id,
                'employee_id': termination.employee.employee_id if termination.employee else None,
                'status': termination.status,
                'termination_reason': termination.termination_reason,
                'initiated_by': termination.initiated_by,
                'initiated_by_user': termination.initiated_by_user.username if termination.initiated_by_user else None,
                'initiation_date': str(termination.initiation_date) if termination.initiation_date else None,
            }

            termination_id = termination.id
            disable_employee_termination_schedule(termination, 'company_termination')
            termination.delete()

            self.log_action(
                request,
                'DELETE',
                'CompanyTermination',
                termination_id,
                termination_data
            )

            return Response({
                'success': True,
                'message': 'Company termination request deleted successfully'
            }, status=status.HTTP_200_OK)

        except Exception as e:
            return Response({
                'success': False,
                'message': f'An error occurred: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class TerminationSignatoryLayerViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing termination signatory layers.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return TerminationSignatoryLayer.objects.filter(signatory__employee_company__in=companies,signatory__employee_working_location__in=locations).select_related('signatory', 'signatory_department').all()
    
    @require_permission(['termination-signatory'],['view'])
    @action(detail=False, methods=['get'], url_path='fetch-all-signatory-layer')
    def fetch_all(self, request):
        """Fetch all termination signatory layers with filtering"""
        try:
            queryset = self.get_queryset(request)
            
            # Apply filters based on query parameters
            signatory_layer = request.query_params.get('signatory_layer')
            if signatory_layer:
                queryset = queryset.filter(signatory_layer=signatory_layer)
            
            signatory_department_id = request.query_params.get('signatory_department_id')
            if signatory_department_id:
                queryset = queryset.filter(signatory_department_id=signatory_department_id)
            
            signatory_id = request.query_params.get('signatory_id')
            if signatory_id:
                queryset = queryset.filter(signatory__employee_id=signatory_id)
            
            approval_status = request.query_params.get('approval_status')
            if approval_status:
                queryset = queryset.filter(approval_status=approval_status)
            
            # Role filters
            is_dept_head = request.query_params.get('is_dept_head')
            if is_dept_head and is_dept_head.lower() == 'true':
                queryset = queryset.filter(is_dept_head=True)
            
            is_hr = request.query_params.get('is_hr')
            if is_hr and is_hr.lower() == 'true':
                queryset = queryset.filter(is_hr=True)
            
            is_management = request.query_params.get('is_management')
            if is_management and is_management.lower() == 'true':
                queryset = queryset.filter(is_management=True)
            
            # Ordering
            ordering = request.query_params.get('ordering', 'signatory_layer')
            queryset = queryset.order_by(ordering)
            
            serializer = TerminationSignatoryLayerSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='TerminationSignatoryLayer',
                record_id='all',
                changes={'filters': request.query_params.dict()}
            )
            
            return Response({
                'success': True,
                'message': 'Termination signatory layers retrieved successfully',
                'data': serializer.data,
                'total_count': queryset.count()
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response({
                'success': False,
                'message': f'An error occurred: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['get'], url_path='fetch-individual-layer')
    def fetch_layer(self, request, pk=None):
        """Fetch a single termination signatory layer"""
        try:
            layer = get_object_or_404(TerminationSignatoryLayer, pk=pk)
            serializer = TerminationSignatoryLayerSerializer(layer)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='TerminationSignatoryLayer',
                record_id=pk
            )
            
            return Response({
                'success': True,
                'message': 'Termination signatory layer retrieved successfully',
                'data': serializer.data
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response({
                'success': False,
                'message': f'Termination signatory layer not found: {str(e)}'
            }, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['termination-signatory'],['create'])
    @action(detail=False, methods=['post'], url_path='create-layer')
    def create_layer(self, request):
        """Create a new termination signatory layer"""
        try:
            serializer = TerminationSignatoryLayerSerializer(data=request.data)
            
            if serializer.is_valid():
                with transaction.atomic():
                    layer = serializer.save()
                    
                    # Log the create action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='TerminationSignatoryLayer',
                        record_id=str(layer.id),
                        changes=serializer.data
                    )
                    
                    return Response({
                        'success': True,
                        'message': 'Termination signatory layer created successfully',
                        'data': serializer.data
                    }, status=status.HTTP_201_CREATED)
            
            return Response({
                'success': False,
                'message': 'Validation failed',
                'errors': serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)
            
        except Exception as e:
            return Response({
                'success': False,
                'message': f'An error occurred: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_permission(['termination-signatory'],['update'])
    @action(detail=True, methods=['patch'], url_path='update-layer')
    def update_layer(self, request, pk=None):
        """Partially update an existing termination signatory layer"""
        try:
            layer = get_object_or_404(TerminationSignatoryLayer, pk=pk)
            
            # Get old data for change tracking
            old_data = TerminationSignatoryLayerSerializer(layer).data
            
            serializer = TerminationSignatoryLayerSerializer(layer, data=request.data, partial=True)
            if serializer.is_valid():
                with transaction.atomic():
                    updated_layer = serializer.save()
                    
                    # Get new data and compare for changes
                    new_data = TerminationSignatoryLayerSerializer(updated_layer).data
                    changes = {
                        'before': old_data,
                        'after': request.data
                    }
                    
                    # Log the update action
                    self.log_action(
                        request=request,
                        action='PATCH',
                        model_name='TerminationSignatoryLayer',
                        record_id=pk,
                        changes=changes
                    )
                    
                    return Response({
                        'success': True,
                        'message': 'Termination signatory layer updated successfully',
                        'data': serializer.data
                    }, status=status.HTTP_200_OK)
            
            return Response({
                'success': False,
                'message': 'Validation failed',
                'errors': serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)
            
        except Exception as e:
            return Response({
                'success': False,
                'message': f'Termination signatory layer not found: {str(e)}'
            }, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['termination-signatory'],['delete'])
    @action(detail=True, methods=['delete'], url_path='delete-layer')
    def delete_layer(self, request, pk=None):
        """Delete a termination signatory layer"""
        try:
            layer = get_object_or_404(TerminationSignatoryLayer, pk=pk)
            
            # Get data for logging before deleting
            layer_data = TerminationSignatoryLayerSerializer(layer).data
            
            with transaction.atomic():
                layer.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='TerminationSignatoryLayer',
                    record_id=pk,
                    changes=layer_data
                )
                
                return Response({
                    'success': True,
                    'message': 'Termination signatory layer deleted successfully'
                }, status=status.HTTP_204_NO_CONTENT)
                
        except Exception as e:
            return Response({
                'success': False,
                'message': f'Termination signatory layer not found: {str(e)}'
            }, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'], url_path='layers-by-department')
    def get_layers_by_department(self, request):
        """Get signatory layers filtered by department"""
        try:
            department_id = request.query_params.get('department_id')
            if not department_id:
                return Response({
                    'success': False,
                    'message': 'Department ID is required'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            queryset = self.get_queryset(request).filter(signatory_department_id=department_id)
            serializer = TerminationSignatoryLayerSerializer(queryset, many=True)
            
            return Response({
                'success': True,
                'message': 'Department signatory layers retrieved successfully',
                'data': serializer.data
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response({
                'success': False,
                'message': f'An error occurred: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        

class TerminationApprovalViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing termination approvals (employee resignations & company terminations)
    """
    permission_classes = [IsAuthenticated]

    def _can_user_approve_at_layer(self, user, approval, allow_override=True):
        """Check if user can approve at this layer or override from higher layer"""
        from authentication.models import HRMUser
        
        try:
            # Get current user's employee profile
            hrm_user = HRMUser.objects.get(username=user.username)
            current_employee = hrm_user.employee_profile
            
            if not current_employee:
                return False, "User has no employee profile"
            
            # Check if user is the designated signatory for this layer
            signatory_layer = TerminationSignatoryLayer.objects.filter(
                signatory_layer=approval.sequence_order,
                signatory=current_employee
            ).first()
            
            if signatory_layer:
                return True, "User is designated signatory for this layer"
            
            # Check if user can override from higher layer
            if allow_override:
                higher_layers = TerminationSignatoryLayer.objects.filter(
                    signatory_layer__gt=approval.sequence_order,
                    signatory=current_employee
                )
                
                if higher_layers.exists():
                    return True, "User can override from higher layer"
            
            return False, "User is not authorized to approve at this layer"
            
        except Exception as e:
            return False, f"Error checking authorization: {str(e)}"
    
    def get_queryset(self,request):
        companies, locations = PrivateUserData._get_user_company_and_location(request)
        
        if not companies:
            return TerminationApproval.objects.none()
        
        # Build base filter: if either resignation or termination employee belongs to user's companies
        base_filter = Q(
            employee_resignation__employee__employee_company__in=companies
        ) | Q(
            company_termination__employee__employee_company__in=companies
        )
        
        # Add location filter if locations are specified
        if locations:
            location_filter = Q(
                employee_resignation__employee__employee_working_location__in=locations
            ) | Q(
                company_termination__employee__employee_working_location__in=locations
            )
            base_filter &= location_filter
        
        return TerminationApproval.objects.filter(base_filter).select_related(
            'employee_resignation__employee',
            'company_termination__employee',
            'approved_by'
        ).distinct()
        
    @require_permission(['termination-approval'],['create'])
    @action(detail=False, methods=['post'], url_path='create-approval-workflow')
    def create_approval_workflow(self, request):
        """Create approval workflow for termination"""
        try:
            employee_resignation_id = request.data.get('employee_resignation_id')
            company_termination_id = request.data.get('company_termination_id')
            
            if not employee_resignation_id and not company_termination_id:
                return Response({
                    'success': False,
                    'message': 'Either employee_resignation_id or company_termination_id is required'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            if employee_resignation_id and company_termination_id:
                return Response({
                    'success': False,
                    'message': 'Cannot specify both employee_resignation_id and company_termination_id'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            with transaction.atomic():
                approvals_created = []
                
                if employee_resignation_id:
                    # Handle employee resignation workflow
                    try:
                        resignation = EmployeeResignation.objects.select_related('employee').get(id=employee_resignation_id)
                    except EmployeeResignation.DoesNotExist:
                        return Response({
                            'success': False,
                            'message': 'Employee resignation not found'
                        }, status=status.HTTP_404_NOT_FOUND)
                    
                    # Check if workflow already exists
                    existing_approvals = TerminationApproval.objects.filter(employee_resignation=resignation)
                    if existing_approvals.exists():
                        return Response({
                            'success': False,
                            'message': 'Approval workflow already exists for this resignation'
                        }, status=status.HTTP_400_BAD_REQUEST)
                    
                    # Get configured signatory layers for workflow creation
                    employee = resignation.employee
                    signatory_layers = self._get_approval_layers(employee, 'resignation')
                    
                    if not signatory_layers:
                        return Response({
                            'success': False,
                            'message': 'No signatory layers configured for this employee resignation'
                        }, status=status.HTTP_400_BAD_REQUEST)
                    
                    # Create approvals based on signatory layers
                    for layer in signatory_layers:
                        approval_type = self._get_approval_type_from_layer(layer)
                        approval = TerminationApproval.objects.create(
                            employee_resignation=resignation,
                            approval_type=approval_type,
                            sequence_order=layer.signatory_layer
                        )
                        approvals_created.append(approval)
                    
                    # Update resignation status to pending_approval
                    resignation.status = 'pending_approval'
                    resignation.save()
                
                elif company_termination_id:
                    # Handle company termination workflow
                    try:
                        termination = CompanyTermination.objects.select_related('employee').get(id=company_termination_id)
                    except CompanyTermination.DoesNotExist:
                        return Response({
                            'success': False,
                            'message': 'Company termination not found'
                        }, status=status.HTTP_404_NOT_FOUND)
                    
                    # Check if workflow already exists
                    existing_approvals = TerminationApproval.objects.filter(company_termination=termination)
                    if existing_approvals.exists():
                        return Response({
                            'success': False,
                            'message': 'Approval workflow already exists for this company termination'
                        }, status=status.HTTP_400_BAD_REQUEST)
                    
                    # Get configured signatory layers for company termination
                    signatory_layers = self._get_approval_layers(termination.employee, 'company_termination')
                    
                    if not signatory_layers:
                        return Response({
                            'success': False,
                            'message': 'No signatory layers configured for company termination'
                        }, status=status.HTTP_400_BAD_REQUEST)
                    
                    # Create approvals based on signatory layers
                    for layer in signatory_layers:
                        approval_type = self._get_approval_type_from_layer(layer)
                        approval = TerminationApproval.objects.create(
                            company_termination=termination,
                            approval_type=approval_type,
                            sequence_order=layer.signatory_layer
                        )
                        approvals_created.append(approval)
                    
                    # Update termination status to pending_approval
                    termination.status = 'pending_approval'
                    termination.save()
                
                # Serialize created approvals
                serializer = TerminationApprovalSerializer(approvals_created, many=True)
                
                # Log the action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='TerminationApproval',
                    record_id='workflow',
                    changes={'approvals_created': len(approvals_created)}
                )
                
                return Response({
                    'success': True,
                    'message': 'Approval workflow created successfully',
                    'data': serializer.data
                }, status=status.HTTP_201_CREATED)
                
        except Exception as e:
            return Response({
                'success': False,
                'message': f'An error occurred: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_permission(['termination-approval'],['approve'])
    @action(detail=True, methods=['patch'], url_path='approve-termination-request')
    def approve_termination_request(self, request, pk=None):
        """Approve a termination approval"""
        try:
            approval = get_object_or_404(TerminationApproval, pk=pk)
            
            # Check if user can approve at this layer
            can_approve, message = self._can_user_approve_at_layer(request.user, approval)
            if not can_approve:
                return Response({
                    'success': False,
                    'message': f'Not authorized: {message}'
                }, status=status.HTTP_403_FORBIDDEN)
            
            comments = request.data.get('comments', '')
            
            if approval.approval_status != 'pending':
                return Response({
                    'success': False,
                    'message': f'Cannot approve approval that is already {approval.approval_status}'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            # Check sequence order - can only approve in order
            previous_approvals = TerminationApproval.objects.filter(
                Q(employee_resignation=approval.employee_resignation) |
                Q(company_termination=approval.company_termination),
                sequence_order__lt=approval.sequence_order
            ).exclude(id=approval.id)

            # Check if any previous approvals are pending
            if previous_approvals.filter(approval_status='pending').exists():
                return Response({
                    'success': False,
                    'message': 'Previous approvals must be completed first'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            if previous_approvals.filter(approval_status='rejected').exists():
                return Response({
                    'success': False,
                    'message': 'Cannot approve as previous approval was rejected'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            if previous_approvals.exists() and not previous_approvals.filter(approval_status='approved').count() == previous_approvals.count():
                return Response({
                    'success': False,
                    'message': 'All previous approvals must be approved before this layer can approve'
                }, status=status.HTTP_400_BAD_REQUEST)
                
            with transaction.atomic():
                # Update approval
                approval.approval_status = 'approved'
                approval.comments = comments
                approval.approved_by = request.user if request.user.is_authenticated else None
                approval.approval_date = timezone.now()
                approval.save()
                
                # Get termination instance and employee
                termination_instance = approval.employee_resignation or approval.company_termination
                employee = termination_instance.employee
                
                # Check if all approvals are completed
                all_approvals = TerminationApproval.objects.filter(
                    Q(employee_resignation=approval.employee_resignation) |
                    Q(company_termination=approval.company_termination)
                ).order_by('sequence_order')
                
                pending_approvals = all_approvals.filter(approval_status='pending')
                
                if not pending_approvals.exists():
                    # All approvals completed
                    if all_approvals.filter(approval_status='approved').count() == all_approvals.count():
                        # All approved - send final approval notification to employee
                        termination_instance.status = 'approved'
                        termination_instance.save()
                        
                        link = notification_service.generate_link('employees/employee-resignation')
                        
                        final_approval_title = "Resignation Request Approved"
                        final_approval_notification = notification_service.create_notification(
                            title=final_approval_title,
                            link=link,
                            description=f"Your resignation request has been fully approved by all signatory layers. Your last working day is scheduled for {termination_instance.last_working_day}.",
                            company=employee.employee_company
                        )
                        notification_service.send_to_user(final_approval_notification, employee.employee_id)

                        if isinstance(termination_instance, EmployeeResignation):
                            setup_employee_termination_schedule(termination_instance, 'resignation')
                        elif isinstance(termination_instance, CompanyTermination):
                            setup_employee_termination_schedule(termination_instance, 'company_termination')
                        
                    else:
                        # At least one rejected
                        termination_instance.status = 'rejected'
                        termination_instance.save()

                        if isinstance(termination_instance, EmployeeResignation):
                            disable_employee_termination_schedule(termination_instance, 'resignation')
                        elif isinstance(termination_instance, CompanyTermination):
                            disable_employee_termination_schedule(termination_instance, 'company_termination')
                else:
                    # Send notification to next layer
                    next_pending_approval = pending_approvals.first()
                    if next_pending_approval:
                        # Get the next signatory layer
                        next_layer = TerminationSignatoryLayer.objects.filter(
                            signatory_layer=next_pending_approval.sequence_order
                        ).first()
                        
                        if next_layer:
                            # Create notification for next layer
                            if next_layer.is_hr:
                                next_signatory_title = "Employee Resignation Request - HR Approval Required"
                                next_signatory_description = f"Resignation request from {employee.employee_id} ({employee.employee_first_name} {employee.employee_last_name}) has been approved by previous layer and now requires HR approval."
                                
                            elif next_layer.is_management:
                                next_signatory_title = "Employee Resignation Request - Management Approval Required"
                                next_signatory_description = f"Resignation request from {employee.employee_id} ({employee.employee_first_name} {employee.employee_last_name}) has been approved by HR and now requires final management approval."
                                
                            else:
                                next_signatory_title = "Employee Resignation Request - Approval Required"
                                next_signatory_description = f"Resignation request from {employee.employee_id} ({employee.employee_first_name} {employee.employee_last_name}) requires approval at layer {next_layer.signatory_layer}."
                            
                            link = notification_service.generate_link('employees/termination-approval')
                            
                            next_signatory_notification = notification_service.create_notification(
                                title=next_signatory_title,
                                link=link,
                                description=next_signatory_description,
                                company=employee.employee_company
                            )
                            
                            # Send notification to next layer signatory
                            if next_layer.signatory:
                                notification_service.send_to_user(next_signatory_notification, next_layer.signatory.employee_id)
                            elif next_layer.signatory_department:
                                department_employees = next_layer.signatory_department.employees.all()
                                for dept_employee in department_employees:
                                    notification_service.send_to_user(next_signatory_notification, dept_employee.employee_id)
                
                # Log the action
                self.log_action(
                    request=request,
                    action='APPROVE',
                    model_name='TerminationApproval',
                    record_id=pk,
                    changes={'comments': comments}
                )
                
                serializer = TerminationApprovalSerializer(approval)
                return Response({
                    'success': True,
                    'message': 'Approval approved successfully',
                    'data': serializer.data
                }, status=status.HTTP_200_OK)
                
        except Exception as e:
            return Response({
                'success': False,
                'message': f'An error occurred: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_permission(['termination-approval'],['reject'])
    @action(detail=True, methods=['patch'], url_path='reject-termination-request')
    def reject_termination_request(self, request, pk=None):
        """Reject a termination approval"""
        try:
            approval = get_object_or_404(TerminationApproval, pk=pk)
            
            # Check if user can approve at this layer
            can_approve, message = self._can_user_approve_at_layer(request.user, approval)
            if not can_approve:
                return Response({
                    'success': False,
                    'message': f'Not authorized: {message}'
                }, status=status.HTTP_403_FORBIDDEN)
            
            comments = request.data.get('comments', '')
            
            with transaction.atomic():
                # Update approval
                approval.approval_status = 'rejected'
                approval.comments = comments
                approval.approved_by = request.user if request.user.is_authenticated else None
                approval.approval_date = timezone.now()
                approval.save()
                
                # Reject all subsequent approvals
                subsequent_approvals = TerminationApproval.objects.filter(
                    Q(employee_resignation=approval.employee_resignation) |
                    Q(company_termination=approval.company_termination),
                    sequence_order__gt=approval.sequence_order,
                    approval_status='pending'
                )
                subsequent_approvals.update(approval_status='rejected')
                
                # Update termination status to rejected
                termination_instance = approval.employee_resignation or approval.company_termination
                termination_instance.status = 'rejected'
                termination_instance.save()
                
                # Send rejection notification to employee
                employee = termination_instance.employee
                
                rejection_title = "Resignation Request Rejected"
                rejection_description = f"Your resignation request has been rejected. Reason: {comments if comments else 'No specific reason provided'}."

                link = notification_service.generate_link('employees/employee-resignation')
                
                rejection_notification = notification_service.create_notification(
                    title=rejection_title,
                    description=rejection_description,
                    company=employee.employee_company,
                    link=link
                )
                notification_service.send_to_user(rejection_notification, employee.employee_id)
                
                # Log the action
                self.log_action(
                    request=request,
                    action='REJECT',
                    model_name='TerminationApproval',
                    record_id=pk,
                    changes={'comments': comments}
                )
                
                serializer = TerminationApprovalSerializer(approval)
                return Response({
                    'success': True,
                    'message': 'Approval rejected successfully',
                    'data': serializer.data
                }, status=status.HTTP_200_OK)
                
        except Exception as e:
            return Response({
                'success': False,
                'message': f'An error occurred: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_permission(['termination-approval'],['reverse'])
    @action(detail=True, methods=['patch'], url_path='reverse-termination-request')
    def reverse_termination_request(self, request, pk=None):
        """Reverse a termination approval (back to pending) - Only for highest layer"""
        try:
            approval = get_object_or_404(TerminationApproval, pk=pk)
            
            # Check if this is the highest layer (only highest layer can reverse)
            highest_layer_approval = TerminationApproval.objects.filter(
                Q(employee_resignation=approval.employee_resignation) |
                Q(company_termination=approval.company_termination)
            ).order_by('-sequence_order').first()
            
            if approval.id != highest_layer_approval.id:
                return Response({
                    'success': False,
                    'message': 'Only the highest signatory layer can reverse decisions'
                }, status=status.HTTP_403_FORBIDDEN)
            
            comments = request.data.get('comments', '')
            
            if approval.approval_status == 'pending':
                return Response({
                    'success': False,
                    'message': 'Approval is already pending'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            # Check if subsequent approvals are still pending/approved
            subsequent_approvals = TerminationApproval.objects.filter(
                Q(employee_resignation=approval.employee_resignation) |
                Q(company_termination=approval.company_termination),
                sequence_order__gt=approval.sequence_order
            ).exclude(approval_status='pending')
            
            with transaction.atomic():
                # Reverse this approval
                approval.approval_status = 'pending'
                approval.comments = comments
                approval.approved_by = None
                approval.approval_date = None
                approval.save()
                
                # Reset subsequent approvals to pending if they were auto-rejected
                if subsequent_approvals.exists():
                    subsequent_approvals.update(
                        approval_status='pending',
                        approved_by=None,
                        approval_date=None
                    )
                
                # Update termination status back to pending_approval
                termination_instance = approval.employee_resignation or approval.company_termination
                termination_instance.status = 'pending_approval'
                termination_instance.save()
                
                # Send reversal notification to employee
                employee = termination_instance.employee
                
                reversal_title = "Resignation Request Status Reversed"
                reversal_description = f"The status of your resignation request has been reversed and is now pending review again. Reason: {comments if comments else 'Decision under review'}."

                link = notification_service.generate_link('employees/employee-resignation')
                
                reversal_notification = notification_service.create_notification(
                    title=reversal_title,
                    description=reversal_description,
                    company=employee.employee_company,
                    link=link
                )
                notification_service.send_to_user(reversal_notification, employee.employee_id)
                
                # Log the action
                self.log_action(
                    request=request,
                    action='REVERSE',
                    model_name='TerminationApproval',
                    record_id=pk,
                    changes={'comments': comments}
                )
                
                serializer = TerminationApprovalSerializer(approval)
                return Response({
                    'success': True,
                    'message': 'Approval reversed successfully',
                    'data': serializer.data
                }, status=status.HTTP_200_OK)
                
        except Exception as e:
            return Response({
                'success': False,
                'message': f'An error occurred: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_permission(['termination-approval'],['view'])
    @action(detail=False, methods=['get'], url_path='fetch-all-approvals')
    def fetch_all_approvals(self, request):
        """Fetch all termination approvals with filtering"""
        try:
            queryset = self.get_queryset(request)
            # Filter to only show approvals user can actually act on
            if not request.user.is_superuser:
                from authentication.models import HRMUser
                try:
                    hrm_user = HRMUser.objects.get(username=request.user.username)
                    current_employee = hrm_user.employee_profile
                    if current_employee:
                        # Get layers where user is signatory
                        user_layers = TerminationSignatoryLayer.objects.filter(
                            signatory=current_employee
                        ).values_list('signatory_layer', flat=True)
                        
                        if user_layers:
                            actionable_approval_ids = []
                            
                            for approval in queryset:
                                if approval:
                                    can_act, _ = self._can_user_approve_at_layer(request.user, approval)
                                    
                                    # Only include if user can act AND it's their turn or they can override
                                    if can_act:
                                        # Check if it's their turn (all previous layers completed)
                                        if approval.sequence_order in user_layers:
                                            # Check if all previous approvals are completed
                                            previous_pending = TerminationApproval.objects.filter(
                                                Q(employee_resignation=approval.employee_resignation) |
                                                Q(company_termination=approval.company_termination),
                                                sequence_order__lt=approval.sequence_order,
                                                approval_status='pending'
                                            ).exists()
                                            
                                            # Include if no previous pending approvals (it's their turn)
                                            if not previous_pending:
                                                actionable_approval_ids.append(approval.id)
                                        
                                        # OR if they can override from higher layer
                                        elif any(layer > approval.sequence_order for layer in user_layers):
                                            actionable_approval_ids.append(approval.id)
                            
                            # Filter queryset to only actionable approvals
                            queryset = queryset.filter(id__in=actionable_approval_ids)
                        else:
                            # User has no signatory layers, show nothing
                            queryset = queryset.none()
                    else:
                        # User has no employee profile, show nothing
                        queryset = queryset.none()
                except:
                    # Error getting user info, show nothing
                    queryset = queryset.none()
            
            # Apply additional filters
            approval_status = request.query_params.get('approval_status')
            if approval_status:
                queryset = queryset.filter(approval_status=approval_status)
            
            approval_type = request.query_params.get('approval_type')
            if approval_type:
                queryset = queryset.filter(approval_type=approval_type)
            
            employee_id = request.query_params.get('employee_id')
            if employee_id:
                queryset = queryset.filter(
                    Q(employee_resignation__employee__employee_id=employee_id) |
                    Q(company_termination__employee__employee_id=employee_id)
                )
            
            # Filter by termination type
            termination_type = request.query_params.get('termination_type')
            if termination_type == 'resignation':
                queryset = queryset.filter(employee_resignation__isnull=False)
            elif termination_type == 'company_termination':
                queryset = queryset.filter(company_termination__isnull=False)
            
            # Ordering
            ordering = request.query_params.get('ordering', '-created_at')
            queryset = queryset.order_by(ordering)
            serializer = TerminationApprovalSerializer(queryset, many=True)
            
            return Response({
                'success': True,
                'message': 'Termination approvals retrieved successfully',
                'data': serializer.data,
                'highest_layer': TerminationApproval.objects.order_by('-sequence_order').first().sequence_order if TerminationApproval.objects.order_by('-sequence_order').exists() else 0,
                'total_count': queryset.count()
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response({
                'success': False,
                'message': f'An error occurred: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['get'], url_path='fetch-individual-approval')
    def fetch_individual_approval(self, request, pk=None):
        """Fetch a single termination approval"""
        try:
            approval = get_object_or_404(TerminationApproval, pk=pk)
            serializer = TerminationApprovalSerializer(approval)
            
            return Response({
                'success': True,
                'message': 'Termination approval retrieved successfully',
                'data': serializer.data
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response({
                'success': False,
                'message': f'Termination approval not found: {str(e)}'
            }, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'], url_path='pending-approvals')
    def get_pending_approvals(self, request):
        """Get pending approvals"""
        try:
            queryset = self.get_queryset(request).filter(approval_status='pending')
            
            # Apply additional filters
            approval_type = request.query_params.get('approval_type')
            if approval_type:
                queryset = queryset.filter(approval_type=approval_type)
            
            employee_id = request.query_params.get('employee_id')
            if employee_id:
                queryset = queryset.filter(
                    Q(employee_resignation__employee__employee_id=employee_id) |
                    Q(company_termination__employee__employee_id=employee_id)
                )
            
            # Filter by termination type
            termination_type = request.query_params.get('termination_type')
            if termination_type == 'resignation':
                queryset = queryset.filter(employee_resignation__isnull=False)
            elif termination_type == 'company_termination':
                queryset = queryset.filter(company_termination__isnull=False)
            
            # Ordering by sequence for workflow clarity
            ordering = request.query_params.get('ordering', 'sequence_order')
            queryset = queryset.order_by(ordering)
            
            serializer = TerminationApprovalSerializer(queryset, many=True)
            
            return Response({
                'success': True,
                'message': 'Pending approvals retrieved successfully',
                'data': serializer.data
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response({
                'success': False,
                'message': f'An error occurred: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_permission(['termination-approval'],['view'])
    @action(detail=False, methods=['get'], url_path='pending-resignation-requests')
    def get_pending_resignation_requests(self, request):
        """Get all pending employee resignation requests"""
        try:
            # Get all resignation requests that are pending approval
            companies,locations = PrivateUserData._get_user_company_and_location(request)
            queryset = EmployeeResignation.objects.filter(employee__employee_company__in=companies,employee__employee_working_location__in=locations).select_related('employee').filter(
                status__in=['initiated', 'pending_approval']
            )
            
            # Apply filters
            employee_id = request.query_params.get('employee_id')
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)
            
            resignation_reason = request.query_params.get('resignation_reason')
            if resignation_reason:
                queryset = queryset.filter(resignation_reason=resignation_reason)
            
            status_filter = request.query_params.get('status')
            if status_filter:
                queryset = queryset.filter(status=status_filter)
            
            # Ordering
            ordering = request.query_params.get('ordering', '-created_at')
            queryset = queryset.order_by(ordering)
            
            serializer = EmployeeResignationSerializer(queryset, many=True)
            
            self.log_action(
                request=request,
                action='LIST',
                model_name='EmployeeResignation',
                record_id=None,
                changes={'total_pending': queryset.count()}
            )
            
            return Response({
                'success': True,
                'message': 'Pending resignation requests retrieved successfully',
                'data': serializer.data,
                'total_count': queryset.count()
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response({
                'success': False,
                'message': f'An error occurred: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_permission(['termination-approval'],['view'])
    @action(detail=False, methods=['get'], url_path='pending-company-terminations')
    def get_pending_company_terminations(self, request):
        """Get all pending company termination requests"""
        try:
            # Get all company termination requests that are pending approval
            companies,locations = PrivateUserData._get_user_company_and_location(request)
            queryset = CompanyTermination.objects.filter(employee__employee_company__in=companies,employee__employee_working_location__in=locations).select_related('employee').filter(
                status__in=['initiated', 'pending_approval']
            )
            
            # Apply filters
            employee_id = request.query_params.get('employee_id')
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)
            
            termination_reason = request.query_params.get('termination_reason')
            if termination_reason:
                queryset = queryset.filter(termination_reason=termination_reason)
            
            status_filter = request.query_params.get('status')
            if status_filter:
                queryset = queryset.filter(status=status_filter)
            
            # Ordering
            ordering = request.query_params.get('ordering', '-created_at')
            queryset = queryset.order_by(ordering)
            
            serializer = CompanyTerminationSerializer(queryset, many=True)
            
            self.log_action(
                request=request,
                action='LIST',
                model_name='CompanyTermination',
                record_id=None,
                changes={'total_pending': queryset.count()}
            )
            
            return Response({
                'success': True,
                'message': 'Pending company termination requests retrieved successfully',
                'data': serializer.data,
                'total_count': queryset.count()
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response({
                'success': False,
                'message': f'An error occurred: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_permission(['termination-approval'],['view'])
    @action(detail=False, methods=['get'], url_path='approval-statistics')
    def get_approval_statistics(self, request):
        """Get statistics for termination approvals"""
        try:
            # Get companies and locations for filtering
            companies, locations = PrivateUserData._get_user_company_and_location(request)
            
            if not companies:
                # Return zero statistics if no companies
                statistics = {
                    'resignations': {
                        'total': 0,
                        'pending_approval': 0,
                        'approved': 0,
                        'rejected': 0
                    },
                    'company_terminations': {
                        'total': 0,
                        'pending_approval': 0,
                        'approved': 0,
                        'rejected': 0
                    },
                    'approvals': {
                        'total': 0,
                        'pending': 0,
                        'approved': 0,
                        'rejected': 0
                    }
                }
                return Response({
                    'success': True,
                    'message': 'Approval statistics retrieved successfully',
                    'data': statistics
                }, status=status.HTTP_200_OK)
            
            # Build base filter for resignations
            resignation_filter = Q(employee__employee_company__in=companies)
            if locations:
                resignation_filter &= Q(employee__employee_working_location__in=locations)
            
            # Build base filter for company terminations
            termination_filter = Q(employee__employee_company__in=companies)
            if locations:
                termination_filter &= Q(employee__employee_working_location__in=locations)
            
            # Build base filter for approval workflow statistics
            approval_base_filter = Q(
                employee_resignation__employee__employee_company__in=companies
            ) | Q(
                company_termination__employee__employee_company__in=companies
            )
            
            if locations:
                approval_location_filter = Q(
                    employee_resignation__employee__employee_working_location__in=locations
                ) | Q(
                    company_termination__employee__employee_working_location__in=locations
                )
                approval_base_filter &= approval_location_filter
            
            # Get resignation statistics
            total_resignations = EmployeeResignation.objects.filter(resignation_filter).count()
            pending_resignations = EmployeeResignation.objects.filter(
                resignation_filter, status__in=['initiated', 'pending_approval']
            ).count()
            approved_resignations = EmployeeResignation.objects.filter(
                resignation_filter, status='approved'
            ).count()
            rejected_resignations = EmployeeResignation.objects.filter(
                resignation_filter, status='rejected'
            ).count()
            
            # Get company termination statistics
            total_terminations = CompanyTermination.objects.filter(termination_filter).count()
            pending_terminations = CompanyTermination.objects.filter(
                termination_filter, status__in=['initiated', 'pending_approval']
            ).count()
            approved_terminations = CompanyTermination.objects.filter(
                termination_filter, status='approved'
            ).count()
            rejected_terminations = CompanyTermination.objects.filter(
                termination_filter, status='rejected'
            ).count()
            
            # Get approval workflow statistics
            total_approvals = TerminationApproval.objects.filter(approval_base_filter).count()
            pending_approvals = TerminationApproval.objects.filter(
                approval_base_filter, approval_status='pending'
            ).count()
            approved_approvals = TerminationApproval.objects.filter(
                approval_base_filter, approval_status='approved'
            ).count()
            rejected_approvals = TerminationApproval.objects.filter(
                approval_base_filter, approval_status='rejected'
            ).count()
            
            statistics = {
                'resignations': {
                    'total': total_resignations,
                    'pending_approval': pending_resignations,
                    'approved': approved_resignations,
                    'rejected': rejected_resignations
                },
                'company_terminations': {
                    'total': total_terminations,
                    'pending_approval': pending_terminations,
                    'approved': approved_terminations,
                    'rejected': rejected_terminations
                },
                'approvals': {
                    'total': total_approvals,
                    'pending': pending_approvals,
                    'approved': approved_approvals,
                    'rejected': rejected_approvals
                }
            }
            
            return Response({
                'success': True,
                'message': 'Approval statistics retrieved successfully',
                'data': statistics
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response({
                'success': False,
                'message': f'An error occurred: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    def _get_approval_layers(self, employee, termination_type):
        """Get signatory layers for approval workflow - deduplicated by approval type"""
        # Get all configured signatory layers
        layers = TerminationSignatoryLayer.objects.filter(
            Q(is_dept_head=True) | Q(is_hr=True) | Q(is_management=True)
        ).order_by('signatory_layer')
        
        # Deduplicate by approval type, keeping the first occurrence (lowest sequence)
        seen_approval_types = set()
        unique_layers = []
        
        for layer in layers:
            approval_type = self._get_approval_type_from_layer(layer)
            if approval_type not in seen_approval_types:
                seen_approval_types.add(approval_type)
                unique_layers.append(layer)
        
        return unique_layers
    
    def _get_approval_type_from_layer(self, layer):
        """Convert signatory layer to approval type"""
        if layer.is_dept_head:
            return 'department_head'
        elif layer.is_hr:
            return 'hr'
        elif layer.is_management:
            return 'management'
        else:
            return 'hr'  # default fallback
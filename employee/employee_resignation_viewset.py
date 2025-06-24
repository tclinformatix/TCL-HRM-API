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
    
    @action(detail=False, methods=['post'], url_path='create')
    def create_resignation_request(self, request):
        """Creates a new resignation request"""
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
                resignation = serializer.save()
                
                self.log_action(
                    request,
                    'CREATE',
                    'EmployeeResignation',
                    resignation.id,
                    request.data
                )
                
                return Response({
                    'success': True,
                    'message': 'Resignation request created successfully',
                    'data': EmployeeResignationSerializer(resignation).data
                }, status=status.HTTP_201_CREATED)
            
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
    """Company Termination Viewset with Role-Based Auto-Assignment"""
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        return CompanyTermination.objects.all()
    
    def get_serializer(self, *args, **kwargs):
        return CompanyTerminationSerializer(*args, **kwargs)
    
    def get_user_roles(self, user):
        """
        Get user's signatory roles from TerminationSignatoryLayer
        """
        try:
            from .models import TerminationSignatoryLayer
            signatory_layers = TerminationSignatoryLayer.objects.filter(
                signatory__employee_id=user.username
            )
            
            roles = []
            for layer in signatory_layers:
                if layer.is_dept_head:
                    roles.append('department_head')
                if layer.is_hr:
                    roles.append('hr_department')
                if layer.is_management:
                    roles.append('management')
            
            return roles
        except Exception:
            return []
    
    def is_admin_user(self, user):
        """
        Check if user is admin
        """
        if user.username == 'admin':
            return True
        if hasattr(user, 'is_superuser') and user.is_superuser:
            return True
        if hasattr(user, 'is_staff') and user.is_staff:
            return True
        return False
    
    def can_user_create_termination(self, user):
        """
        Check if user has permission to create company terminations
        """
        if self.is_admin_user(user):
            return True, ['department_head', 'hr_department', 'management']
        
        # Check user's signatory roles
        roles = self.get_user_roles(user)
        if roles:
            return True, roles
        
        return False, []
    
    @action(detail=False, methods=['post'], url_path='create-company-resignation-request')
    def create_company_resignation_request(self, request):
        """Creates a new company termination request with auto role assignment"""
        try:
            # Check if user can create terminations
            can_create, user_roles = self.can_user_create_termination(request.user)
            if not can_create:
                return Response({
                    'success': False,
                    'message': 'You do not have permission to create company termination requests'
                }, status=status.HTTP_403_FORBIDDEN)
            
            data = request.data.copy()
            
            # Auto-assign initiated_by based on user's role
            if self.is_admin_user(request.user):
                # Admin can specify initiated_by or it defaults to first available role
                if 'initiated_by' not in data:
                    data['initiated_by'] = 'hr_department'  # Default for admin
            else:
                # Non-admin users: auto-set based on their primary role
                if len(user_roles) == 1:
                    data['initiated_by'] = user_roles[0]
                else:
                    # If user has multiple roles, check if initiated_by is specified and valid
                    requested_role = data.get('initiated_by')
                    if requested_role and requested_role in user_roles:
                        data['initiated_by'] = requested_role
                    else:
                        # Default to first role
                        data['initiated_by'] = user_roles[0]
            
            # Set the user who initiated
            data['initiated_by_user'] = request.user.id
            
            serializer = CompanyTerminationSerializer(data=data)

            if serializer.is_valid():
                termination = serializer.save()

                self.log_action(
                    request,
                    'CREATE',
                    'CompanyTermination',
                    termination.id,
                    request.data
                )

                return Response({
                    'success': True,
                    'message': 'Company termination request created successfully',
                    'data': CompanyTerminationSerializer(termination).data
                }, status=status.HTTP_201_CREATED)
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

            # Check if user can modify this termination
            if not self.is_admin_user(request.user):
                # Non-admin can only modify terminations they initiated
                if termination.initiated_by_user != request.user:
                    return Response({
                        'success': False,
                        'message': 'You can only modify termination requests you initiated'
                    }, status=status.HTTP_403_FORBIDDEN)
                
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

                # Compare changes
                changes = {
                    'old_data': old_data,
                    'new_data': request.data
                }

                # Audit log
                self.log_action(
                    request,
                    'UPDATE',
                    'CompanyTermination',
                    updated_termination.id,
                    changes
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
            
            # Check if user can view this termination
            if not self.is_admin_user(request.user):
                # Non-admin can only view terminations they initiated or are involved in approval
                user_roles = self.get_user_roles(request.user)
                if (termination.initiated_by_user != request.user and 
                    termination.initiated_by not in user_roles):
                    return Response({
                        'success': False,
                        'message': 'You do not have permission to view this termination request'
                    }, status=status.HTTP_403_FORBIDDEN)
            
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
    
    @action(detail=False, methods=['get'], url_path='fetch-all-company-resignation-requests')
    def fetch_all_company_resignation_requests(self, request):
        """Fetches company termination requests with role-based filtering"""
        try:
            queryset = CompanyTermination.objects.select_related('employee', 'initiated_by_user').all()

            # Role-based filtering
            if not self.is_admin_user(request.user):
                user_roles = self.get_user_roles(request.user)
                if user_roles:
                    # Show terminations user initiated or terminations for their role
                    queryset = queryset.filter(
                        Q(initiated_by_user=request.user) |
                        Q(initiated_by__in=user_roles)
                    )
                else:
                    # No roles, no access
                    queryset = queryset.none()

            # Apply additional filters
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
                    'total_count': total_count,
                    'user_roles': self.get_user_roles(request.user)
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
                },
                'user_info': {
                    'is_admin': self.is_admin_user(request.user),
                    'roles': self.get_user_roles(request.user)
                }
            }, status=status.HTTP_200_OK)

        except Exception as e:
            return Response({
                'success': False,
                'message': f'An error occurred: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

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

            # Check if user can delete this termination
            if not self.is_admin_user(request.user):
                # Non-admin can only delete terminations they initiated
                if termination.initiated_by_user != request.user:
                    return Response({
                        'success': False,
                        'message': 'You can only delete termination requests you initiated'
                    }, status=status.HTTP_403_FORBIDDEN)
                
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
    
    @action(detail=False, methods=['get'], url_path='user-role-info')
    def get_user_role_info(self, request):
        """Get current user's role information"""
        try:
            user_roles = self.get_user_roles(request.user)
            is_admin = self.is_admin_user(request.user)
            
            return Response({
                'success': True,
                'message': 'User role information retrieved successfully',
                'data': {
                    'username': request.user.username,
                    'is_admin': is_admin,
                    'roles': user_roles,
                    'can_create_termination': len(user_roles) > 0 or is_admin,
                    'available_initiated_by_options': user_roles if not is_admin else ['department_head', 'hr_department', 'management']
                }
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response({
                'success': False,
                'message': f'An error occurred: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

class TerminationSignatoryLayerViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for HR/Admin to manage termination signatory layers.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        return TerminationSignatoryLayer.objects.select_related('signatory', 'signatory_department').all()
    
    @action(detail=False, methods=['get'], url_path='fetch-all-signatory-layer')
    def fetch_all(self, request):
        """Fetch all termination signatory layers with filtering"""
        try:
            queryset = self.get_queryset()
            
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
            
            queryset = self.get_queryset().filter(signatory_department_id=department_id)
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
    ViewSet for admin to manage termination approvals (employee resignations & company terminations)
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        return TerminationApproval.objects.select_related(
            'employee_resignation__employee',
            'company_termination__employee',
            'approved_by'
        ).all()
    
    def is_admin_user(self, user):
        """
        Check if user is admin
        """
        # Check if username is 'admin' or if user is superuser/staff
        if user.username == 'admin':
            return True
        if hasattr(user, 'is_superuser') and user.is_superuser:
            return True
        if hasattr(user, 'is_staff') and user.is_staff:
            return True
        return False
    
    def check_admin_permission(self, request):
        """
        Check if user has admin permission
        """
        if not self.is_admin_user(request.user):
            return Response({
                'success': False,
                'message': 'Admin access required'
            }, status=status.HTTP_403_FORBIDDEN)
        return None
    
    def check_signatory_permission(self, request, approval):
        """
        Check if user is authorized to act on this specific approval
        """
        # Admin can always act
        if self.is_admin_user(request.user):
            return None
            
        # Check if user is the assigned signatory for this approval
        try:
            from .models import TerminationSignatoryLayer
            # Find signatory layer that matches this approval type and user
            signatory_layer = TerminationSignatoryLayer.objects.filter(
                signatory__employee_id=request.user.username,
                **{
                    'is_dept_head': approval.approval_type == 'department_head',
                    'is_hr': approval.approval_type == 'hr', 
                    'is_management': approval.approval_type == 'management'
                }
            ).first()
            
            if not signatory_layer:
                return Response({
                    'success': False,
                    'message': 'You are not authorized to act on this approval'
                }, status=status.HTTP_403_FORBIDDEN)
                
        except Exception:
            return Response({
                'success': False,
                'message': 'Authorization check failed'
            }, status=status.HTTP_403_FORBIDDEN)
            
        return None
    
    @action(detail=False, methods=['post'], url_path='create-approval-workflow')
    def create_approval_workflow(self, request):
        """Create approval workflow for termination"""
        try:
            # Check admin permission
            permission_check = self.check_admin_permission(request)
            if permission_check:
                return permission_check
            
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
    
    @action(detail=True, methods=['patch'], url_path='approve-termination-request')
    def approve_termination_request(self, request, pk=None):
        """Approve a termination approval"""
        try:
            approval = get_object_or_404(TerminationApproval, pk=pk)
            
            # Check if user is authorized for this specific approval
            permission_check = self.check_signatory_permission(request, approval)
            if permission_check:
                return permission_check
            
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
            
            if previous_approvals.filter(approval_status='pending').exists():
                return Response({
                    'success': False,
                    'message': 'Previous approvals must be completed first'
                }, status=status.HTTP_400_BAD_REQUEST)
                
            with transaction.atomic():
                # Update approval
                approval.approval_status = 'approved'
                approval.comments = comments
                approval.approved_by = request.user if request.user.is_authenticated else None
                approval.approval_date = timezone.now()
                approval.save()
                
                # Check if all approvals are completed
                termination_instance = approval.employee_resignation or approval.company_termination
                all_approvals = TerminationApproval.objects.filter(
                    Q(employee_resignation=approval.employee_resignation) |
                    Q(company_termination=approval.company_termination)
                )
                
                if not all_approvals.filter(approval_status='pending').exists():
                    # All approvals completed
                    if all_approvals.filter(approval_status='approved').count() == all_approvals.count():
                        # All approved
                        termination_instance.status = 'approved'
                    else:
                        # At least one rejected
                        termination_instance.status = 'rejected'
                    termination_instance.save()
                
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
    
    @action(detail=True, methods=['patch'], url_path='reject-termination-request')
    def reject_termination_request(self, request, pk=None):
        """Reject a termination approval"""
        try:
            approval = get_object_or_404(TerminationApproval, pk=pk)
            
            # Check if user is authorized for this specific approval
            permission_check = self.check_signatory_permission(request, approval)
            if permission_check:
                return permission_check
            
            comments = request.data.get('comments', '')
            
            if approval.approval_status != 'pending':
                return Response({
                    'success': False,
                    'message': f'Cannot reject approval that is already {approval.approval_status}'
                }, status=status.HTTP_400_BAD_REQUEST)
            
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
    
    @action(detail=True, methods=['patch'], url_path='reverse-termination-request')
    def reverse_termination_request(self, request, pk=None):
        """Reverse a termination approval (back to pending)"""
        try:
            approval = get_object_or_404(TerminationApproval, pk=pk)
            
            # Check if user is authorized for this specific approval
            permission_check = self.check_signatory_permission(request, approval)
            if permission_check:
                return permission_check
            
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
    
    @action(detail=False, methods=['get'], url_path='fetch-all-approvals')
    def fetch_all_approvals(self, request):
        """Fetch all termination approvals with filtering"""
        try:
            # Check admin permission
            permission_check = self.check_admin_permission(request)
            if permission_check:
                return permission_check
            
            queryset = self.get_queryset()
            
            # Apply filters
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
                'total_count': queryset.count()
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response({
                'success': False,
                'message': f'An error occurred: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @action(detail=True, methods=['get'], url_path='fetch-individual-approval')
    def fetch_individual_approval(self, request, pk=None):
        """Fetch a single termination approval"""
        try:
            # Check admin permission
            permission_check = self.check_admin_permission(request)
            if permission_check:
                return permission_check
            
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
    
    @action(detail=False, methods=['get'], url_path='pending-approvals')
    def get_pending_approvals(self, request):
        """Get pending approvals for current user"""
        try:
            queryset = self.get_queryset().filter(approval_status='pending')
            
            # Role-based filtering: signatories see only their approvals, admin sees all
            if not self.is_admin_user(request.user):
                from .models import TerminationSignatoryLayer
                # Filter to approvals where user is the signatory
                user_signatory_layers = TerminationSignatoryLayer.objects.filter(
                    signatory__employee_id=request.user.username
                )
                
                # Build Q objects for each role the user has
                role_filters = Q()
                for layer in user_signatory_layers:
                    if layer.is_dept_head:
                        role_filters |= Q(approval_type='department_head')
                    if layer.is_hr:
                        role_filters |= Q(approval_type='hr')
                    if layer.is_management:
                        role_filters |= Q(approval_type='management')
                
                queryset = queryset.filter(role_filters)
            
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
    
    @action(detail=False, methods=['get'], url_path='pending-resignation-requests')
    def get_pending_resignation_requests(self, request):
        """Get all pending employee resignation requests for admin approval"""
        try:
            # Check admin permission
            permission_check = self.check_admin_permission(request)
            if permission_check:
                return permission_check
            
            # Get all resignation requests that are pending approval
            queryset = EmployeeResignation.objects.select_related('employee').filter(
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
    
    @action(detail=False, methods=['get'], url_path='pending-company-terminations')
    def get_pending_company_terminations(self, request):
        """Get all pending company termination requests for admin approval"""
        try:
            # Check admin permission
            permission_check = self.check_admin_permission(request)
            if permission_check:
                return permission_check
            
            # Get all company termination requests that are pending approval
            queryset = CompanyTermination.objects.select_related('employee').filter(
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
    
    @action(detail=False, methods=['get'], url_path='approval-statistics')
    def get_approval_statistics(self, request):
        """Get statistics for termination approvals"""
        try:
            # Check admin permission
            permission_check = self.check_admin_permission(request)
            if permission_check:
                return permission_check
            
            # Get resignation statistics
            total_resignations = EmployeeResignation.objects.count()
            pending_resignations = EmployeeResignation.objects.filter(status__in=['initiated', 'pending_approval']).count()
            approved_resignations = EmployeeResignation.objects.filter(status='approved').count()
            rejected_resignations = EmployeeResignation.objects.filter(status='rejected').count()
            
            # Get company termination statistics
            total_terminations = CompanyTermination.objects.count()
            pending_terminations = CompanyTermination.objects.filter(status__in=['initiated', 'pending_approval']).count()
            approved_terminations = CompanyTermination.objects.filter(status='approved').count()
            rejected_terminations = CompanyTermination.objects.filter(status='rejected').count()
            
            # Get approval workflow statistics
            total_approvals = TerminationApproval.objects.count()
            pending_approvals = TerminationApproval.objects.filter(approval_status='pending').count()
            approved_approvals = TerminationApproval.objects.filter(approval_status='approved').count()
            rejected_approvals = TerminationApproval.objects.filter(approval_status='rejected').count()
            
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
        """Get signatory layers for approval workflow"""
        # Check if employee is dept_head
        is_dept_head = self._check_if_dept_head(employee)
        
        if termination_type == 'resignation':
            if is_dept_head:
                # Dept head resignation: skip dept_head layer, get hr and management
                layers = TerminationSignatoryLayer.objects.filter(
                    Q(is_hr=True) | Q(is_management=True)
                ).order_by('signatory_layer')
            else:
                # Regular employee: get all layers (dept_head, hr, management)
                layers = TerminationSignatoryLayer.objects.filter(
                    Q(is_dept_head=True) | Q(is_hr=True) | Q(is_management=True)
                ).order_by('signatory_layer')
        else:
            # Company termination: typically hr and management
            layers = TerminationSignatoryLayer.objects.filter(
                Q(is_hr=True) | Q(is_management=True)
            ).order_by('signatory_layer')
        
        return layers
    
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
    
    def _check_if_dept_head(self, employee):
        """Check if employee is a department head"""
        # Check if employee exists in TerminationSignatoryLayer as dept_head
        return TerminationSignatoryLayer.objects.filter(
            signatory=employee,
            is_dept_head=True
        ).exists()
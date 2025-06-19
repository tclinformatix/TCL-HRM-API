from .models import *
from .serializers import *
from business_company.models import CompanyDepartment,CompanyLocation
from rest_framework import viewsets,status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated,AllowAny
from audit_utils import AuditLogMixin
from rest_framework.response import Response
from django.db.models import Q

class EmployeeResignationViewset(AuditLogMixin,viewsets.ViewSet):

    """
    CRUD operation for employee termination viewset
    """
    permission_classes=[AllowAny]

    def get_queryset(self):
        return EmployeeResignation.objects.all()
    
    def get_serializer(self,*args,**kwargs):
        return EmployeeResignationSerializer(*args, **kwargs)
    
    @action(detail=False, methods=['post'], url_path='create-resignation-request')
    def create_resignation_request(self, request):
        """Creates a new resignation request"""
        try:
            serializer = EmployeeResignationSerializer(data=request.data)
            
            if serializer.is_valid():
                # Save the resignation request
                resignation = serializer.save()
                
                # Log the action for audit trail
                self.log_action(
                    action='CREATE',
                    model_name='EmployeeResignation',
                    object_id=resignation.id,
                    object_repr=str(resignation),
                    changes=request.data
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
    
    @action(detail=True, methods=['patch'], url_path='update-resignation-request')
    def update_resignation_request(self, request, pk=None):
        """Updates an existing resignation request"""
        try:
            # Get the resignation instance
            try:
                resignation = EmployeeResignation.objects.get(pk=pk)
            except EmployeeResignation.DoesNotExist:
                return Response({
                    'success': False,
                    'message': 'Resignation request not found'
                }, status=status.HTTP_404_NOT_FOUND)
            
            # Check if resignation can be updated (business logic)
            if resignation.status in ['completed', 'cancelled','approved']:
                return Response({
                    'success': False,
                    'message': f'Cannot update resignation in {resignation.status} status'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            # Store original data for audit log
            original_data = EmployeeResignationSerializer(resignation).data
            
            # Update with new data (partial=True allows PATCH)
            serializer = EmployeeResignationSerializer(
                resignation, 
                data=request.data, 
                partial=True
            )
            
            if serializer.is_valid():
                # Save the updated resignation
                updated_resignation = serializer.save()
                
                # Log the action for audit trail
                self.log_action(
                    action='UPDATE',
                    model_name='EmployeeResignation',
                    object_id=updated_resignation.id,
                    object_repr=str(updated_resignation),
                    changes={
                        'before': original_data,
                        'after': request.data
                    }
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
        
    @action(detail=True, methods=['delete'], url_path='delete-resignation-request')
    def delete_resignation_request(self, request, pk=None):
        """Deletes/Cancels an existing resignation request"""
        try:
            # Get the resignation instance
            try:
                resignation = EmployeeResignation.objects.get(pk=pk)
            except EmployeeResignation.DoesNotExist:
                return Response({
                    'success': False,
                    'message': 'Resignation request not found'
                }, status=status.HTTP_404_NOT_FOUND)
            
            # Check if resignation can be deleted (business logic)
            if resignation.status in ['completed']:
                return Response({
                    'success': False,
                    'message': f'Cannot delete resignation in {resignation.status} status'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            # Store data for audit log before deletion
            resignation_data = EmployeeResignationSerializer(resignation).data
            resignation_repr = str(resignation)
            resignation_id = resignation.id
            
            # Option 1: Soft delete - Change status to cancelled
            if resignation.status in ['initiated', 'pending_approval']:
                resignation.status = 'cancelled'
                resignation.save()
                
                # Log the action for audit trail
                self.log_action(
                    action='CANCEL',
                    model_name='EmployeeResignation',
                    object_id=resignation_id,
                    object_repr=resignation_repr,
                    changes={'status': 'cancelled', 'reason': 'User requested cancellation'}
                )
                
                return Response({
                    'success': True,
                    'message': 'Resignation request cancelled successfully'
                }, status=status.HTTP_200_OK)
            
            # Option 2: Hard delete for rejected or cancelled status
            elif resignation.status in ['rejected', 'cancelled']:
                # Log the action before deletion
                self.log_action(
                    action='DELETE',
                    model_name='EmployeeResignation',
                    object_id=resignation_id,
                    object_repr=resignation_repr,
                    changes=resignation_data
                )
                
                # Hard delete the record
                resignation.delete()
                
                return Response({
                    'success': True,
                    'message': 'Resignation request deleted successfully'
                }, status=status.HTTP_204_NO_CONTENT)
            
            # For approved status - require special handling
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
        
    @action(detail=True, methods=['get'], url_path='fetch-individual-resignation-request')
    def fetch_individual_resignation_request(self, request, pk=None):
        """Fetches a single resignation request by ID"""
        try:
            # Get the resignation instance
            try:
                resignation = EmployeeResignation.objects.select_related('employee').get(pk=pk)
            except EmployeeResignation.DoesNotExist:
                return Response({
                    'success': False,
                    'message': 'Resignation request not found'
                }, status=status.HTTP_404_NOT_FOUND)
            
            # Serialize the resignation data
            serializer = EmployeeResignationSerializer(resignation)
            
            # Log the action for audit trail
            self.log_action(
                action='VIEW',
                model_name='EmployeeResignation',
                object_id=resignation.id,
                object_repr=str(resignation),
                changes={'action': 'Individual resignation request viewed'}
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


    @action(detail=False, methods=['get'], url_path='fetch-all-resignation-requests')
    def fetch_all_resignation_requests(self, request):
        """Fetches all resignation requests with filtering and pagination"""
        try:
            # Get base queryset
            queryset = EmployeeResignation.objects.select_related('employee').all()
            
            # Apply filters based on query parameters
            status_filter = request.query_params.get('status')
            if status_filter:
                queryset = queryset.filter(status=status_filter)
            
            employee_id = request.query_params.get('employee_id')
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)
            
            resignation_reason = request.query_params.get('resignation_reason')
            if resignation_reason:
                queryset = queryset.filter(resignation_reason=resignation_reason)
            
            notice_period_type = request.query_params.get('notice_period_type')
            if notice_period_type:
                queryset = queryset.filter(notice_period_type=notice_period_type)
            
            # Date range filters
            from_date = request.query_params.get('from_date')
            to_date = request.query_params.get('to_date')
            if from_date:
                queryset = queryset.filter(submission_date__gte=from_date)
            if to_date:
                queryset = queryset.filter(submission_date__lte=to_date)
            
            # Search by employee name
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
            
            # Use main serializer for all requests
            serializer = EmployeeResignationSerializer(queryset, many=True)
            
            # Simple pagination
            page_size = int(request.query_params.get('page_size', 50))
            page = int(request.query_params.get('page', 1))
            
            if page_size > 0:
                start = (page - 1) * page_size
                end = start + page_size
                paginated_queryset = queryset[start:end]
                
                serializer = EmployeeResignationSerializer(paginated_queryset, many=True)
                
                total_count = queryset.count()
                has_next = end < total_count
                has_previous = page > 1
                
                # Log the action for audit trail
                self.log_action(
                    action='LIST',
                    model_name='EmployeeResignation',
                    object_id=None,
                    object_repr='Multiple resignations',
                    changes={
                        'filters': request.query_params.dict(),
                        'page': page,
                        'page_size': page_size,
                        'total_count': total_count
                    }
                )
                
                return Response({
                    'success': True,
                    'message': 'Resignation requests retrieved successfully',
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
            
            else:
                # No pagination
                self.log_action(
                    action='LIST',
                    model_name='EmployeeResignation',
                    object_id=None,
                    object_repr='All resignations',
                    changes={
                        'filters': request.query_params.dict(),
                        'total_count': queryset.count()
                    }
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